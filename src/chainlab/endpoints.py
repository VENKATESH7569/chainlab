"""Several endpoints per chain: sequential fallback, provenance, and quorum.

A chain can be configured with more than one endpoint (``"endpoints": [...]``
in the config, or ``CHAINLAB_<CHAIN>_ENDPOINTS``). This module is what turns
that list into behaviour:

* :class:`FallbackClient` tries each endpoint in the configured order and
  records which one answered, how long it took and why the others did not.
  The provenance travels with the answer, so a caller can show it.
* :func:`quorum_call` asks every endpoint the same read-only question in
  parallel and compares the answers, which is how a node that is behind or
  censoring stops being invisible.
* :func:`build_clients` applies the endpoint policy to every URL in the list
  before a socket opens, exactly as the single-endpoint path does.

Nothing here can send a transaction: the quorum allowlist is read-only by
construction, and fallback keeps the same read/write split the client had.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from chainlab.config import ChainConfig
from chainlab.errors import ConfigError, PolicyError, RpcError, TransportError
from chainlab.rpc import Endpoint, HttpJsonClient, JsonRpcClient

#: Methods quorum mode may ask. Everything here reads; anything that could
#: change the chain (eth_sendRawTransaction, sendrawtransaction, sendTransaction)
#: is refused before a socket opens, so an explorer built on this cannot be
#: turned into a broadcaster.
READ_ONLY_METHODS: frozenset[str] = frozenset(
    {
        # EVM
        "web3_clientVersion",
        "net_version",
        "eth_chainId",
        "eth_blockNumber",
        "eth_getBlockByNumber",
        "eth_getBlockByHash",
        "eth_getBlockTransactionCountByNumber",
        "eth_getTransactionByHash",
        "eth_getTransactionReceipt",
        "eth_getBalance",
        "eth_getCode",
        "eth_getStorageAt",
        "eth_getTransactionCount",
        "eth_getLogs",
        "eth_call",
        "eth_gasPrice",
        "eth_feeHistory",
        # Bitcoin Core
        "getblockchaininfo",
        "getnetworkinfo",
        "getblockcount",
        "getbestblockhash",
        "getblockhash",
        "getblock",
        "getblockheader",
        "getblockstats",
        "getrawtransaction",
        "gettxout",
        "getmempoolinfo",
        "scantxoutset",
        "decoderawtransaction",
        # Solana
        "getVersion",
        "getHealth",
        "getSlot",
        "getBlockHeight",
        "getEpochInfo",
        "getBlock",
        "getTransaction",
        "getBalance",
        "getAccountInfo",
        "getSignaturesForAddress",
        "getFeeForMessage",
        "getLatestBlockhash",
        "getSupply",
        "getTokenAccountBalance",
    }
)


@dataclass(frozen=True)
class Attempt:
    """One endpoint's turn at a call."""

    endpoint: str
    ok: bool
    ms: int
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"endpoint": self.endpoint, "ok": self.ok, "ms": self.ms}
        if self.error is not None:
            payload["error"] = self.error
        return payload


class AllEndpointsFailed(TransportError):
    """Every configured endpoint refused or failed; the message lists each."""

    def __init__(self, chain: str, attempts: Sequence[Attempt]) -> None:
        self.chain = chain
        self.attempts = tuple(attempts)
        detail = "; ".join(
            f"{attempt.endpoint}: {attempt.error or 'no answer'}" for attempt in self.attempts
        )
        super().__init__(
            f"every endpoint configured for {chain or 'this chain'} failed ({detail})"
        )


def _labels(clients: Sequence[Any]) -> list[str]:
    labels: list[str] = []
    for client in clients:
        endpoint = getattr(client, "endpoint", None)
        labels.append(str(getattr(endpoint, "label", endpoint)))
    return labels


def build_clients(config: ChainConfig, *, timeout: float = 30.0) -> list[JsonRpcClient]:
    """One JSON-RPC client per configured endpoint, each policy-checked."""
    endpoints = config.endpoints or (config.endpoint,)
    return [
        JsonRpcClient(
            url,
            username=config.username,
            password=config.password,
            cookie_file=config.cookie_file,
            allow_nonlocal=config.allow_nonlocal,
            timeout=timeout,
        )
        for url in endpoints
    ]


def build_http_clients(config: ChainConfig, *, timeout: float = 20.0) -> list[HttpJsonClient]:
    """One REST client per configured endpoint, for a node with a REST gateway."""
    endpoints = config.endpoints or (config.endpoint,)
    return [
        HttpJsonClient(
            url,
            username=config.username,
            password=config.password,
            allow_nonlocal=config.allow_nonlocal,
            timeout=timeout,
        )
        for url in endpoints
    ]


class FallbackClient:
    """The first endpoint that answers wins; the ones before it are recorded.

    It exposes the same surface a single client does (``call``, ``batch``,
    ``endpoint``, ``close``) so an adapter does not know how many endpoints it
    was given. A refused endpoint (a hosted provider, a non-local address
    without ``allow_nonlocal``) is not a failover case: it is a configuration
    error and is raised at once instead of quietly trying the next one.
    """

    def __init__(self, clients: Sequence[Any], *, chain: str = "", timeout: float = 30.0) -> None:
        if not clients:
            raise ConfigError(f"chain {chain or '(unnamed)'} has no endpoint configured")
        self.clients = list(clients)
        self.chain = chain
        self.timeout = timeout
        self._lock = threading.Lock()
        self._attempts: tuple[Attempt, ...] = ()
        self._answered_by: str | None = None

    # -- identity ---------------------------------------------------------
    @property
    def endpoint(self) -> Endpoint:
        return self.clients[0].endpoint

    def labels(self) -> list[str]:
        return _labels(self.clients)

    @property
    def answered_by(self) -> str | None:
        """The endpoint that answered the most recent call, if any did."""
        return self._answered_by

    @property
    def attempts(self) -> tuple[Attempt, ...]:
        """Every endpoint's turn at the most recent call, in order."""
        return self._attempts

    def provenance(self) -> dict[str, Any]:
        return {
            "chain": self.chain,
            "endpoints": self.labels(),
            "answered_by": self._answered_by,
            "attempts": [attempt.as_dict() for attempt in self._attempts],
        }

    # -- plumbing ---------------------------------------------------------
    def _record(self, attempts: list[Attempt], answered_by: str | None) -> None:
        with self._lock:
            self._attempts = tuple(attempts)
            self._answered_by = answered_by

    def _run(self, action: str, method: str, work: Any) -> Any:
        attempts: list[Attempt] = []
        answered_with: RpcError | None = None
        for client in self.clients:
            label = str(getattr(client.endpoint, "label", client.endpoint))
            started = time.monotonic()
            try:
                value = work(client)
            except PolicyError:
                # A refused endpoint is a configuration error, not a node that
                # is down: stop here and let the caller see which URL it was.
                attempts.append(
                    Attempt(label, False, int((time.monotonic() - started) * 1000), "refused by policy")
                )
                self._record(attempts, None)
                raise
            except RpcError as exc:
                # The node answered, and said no: a revert, a block it does not
                # have, a method it does not serve. Try the next endpoint, but
                # remember that every endpoint so far was alive.
                answered_with = exc
                attempts.append(
                    Attempt(label, False, int((time.monotonic() - started) * 1000), str(exc))
                )
                continue
            except TransportError as exc:
                answered_with = None
                attempts.append(
                    Attempt(label, False, int((time.monotonic() - started) * 1000), str(exc))
                )
                continue
            attempts.append(Attempt(label, True, int((time.monotonic() - started) * 1000)))
            self._record(attempts, label)
            return value
        self._record(attempts, None)
        if answered_with is not None:
            # Nothing was down: every endpoint answered and refused. That answer
            # is the call's result, so a caller expecting a revert still sees it.
            raise answered_with
        raise AllEndpointsFailed(self.chain, attempts)

    # -- public API -------------------------------------------------------
    def call(self, method: str, *params: Any) -> Any:
        return self._run("call", method, lambda client: client.call(method, *params))

    def batch(self, calls: Sequence[tuple[str, Sequence[Any]]]) -> list[Any]:
        """One endpoint answers the whole batch, so the rows stay consistent."""
        return self._run("batch", "batch", lambda client: client.batch(calls))

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """For a node whose API is REST rather than JSON-RPC."""
        return self._run("get", path, lambda client: client.get(path, params))

    def close(self) -> None:
        for client in self.clients:
            close = getattr(client, "close", None)
            if callable(close):
                close()

    def __repr__(self) -> str:
        return f"FallbackClient({self.chain or 'chain'}, {self.labels()})"


def client_for(config: ChainConfig, *, chain: str = "", timeout: float = 30.0) -> FallbackClient:
    """The fallback client for a JSON-RPC chain, whatever the endpoint count."""
    return FallbackClient(build_clients(config, timeout=timeout), chain=chain or config.key, timeout=timeout)


def http_client_for(config: ChainConfig, *, chain: str = "", timeout: float = 20.0) -> FallbackClient:
    return FallbackClient(
        build_http_clients(config, timeout=timeout), chain=chain or config.key, timeout=timeout
    )


def digest(value: Any) -> str:
    """A short, stable fingerprint of a node's answer, for comparing two of them."""
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class QuorumAnswer:
    endpoint: str
    ok: bool
    ms: int
    digest: str | None = None
    value: Any = None
    error: str | None = None

    def as_dict(self, *, include_value: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "endpoint": self.endpoint,
            "ok": self.ok,
            "ms": self.ms,
            "digest": self.digest,
        }
        if self.error is not None:
            payload["error"] = self.error
        if include_value:
            payload["value"] = self.value
        return payload


@dataclass(frozen=True)
class Quorum:
    """The same question asked of every endpoint, and whether they agreed."""

    chain: str
    method: str
    params: tuple[Any, ...]
    answers: tuple[QuorumAnswer, ...]

    @property
    def participants(self) -> int:
        return len(self.answers)

    @property
    def answered(self) -> int:
        return sum(1 for answer in self.answers if answer.ok)

    @property
    def agree(self) -> bool | None:
        """True when every endpoint that answered returned the same value.

        ``None`` means the comparison could not be made: fewer than two
        endpoints answered, so there is nothing to compare against.
        """
        digests = {answer.digest for answer in self.answers if answer.ok}
        if self.answered < 2:
            return None
        return len(digests) == 1

    @property
    def groups(self) -> dict[str, list[str]]:
        """Digest to the endpoints that returned it, so a split is visible."""
        grouped: dict[str, list[str]] = {}
        for answer in self.answers:
            if answer.ok and answer.digest:
                grouped.setdefault(answer.digest, []).append(answer.endpoint)
        return grouped

    def as_dict(self, *, include_values: bool = False) -> dict[str, Any]:
        return {
            "chain": self.chain,
            "method": self.method,
            "params": list(self.params),
            "participants": self.participants,
            "answered": self.answered,
            "agree": self.agree,
            "groups": self.groups,
            "answers": [answer.as_dict(include_value=include_values) for answer in self.answers],
        }


def quorum_call(
    chain: str,
    method: str,
    params: Sequence[Any] = (),
    *,
    clients: Sequence[Any] | None = None,
    timeout: float = 10.0,
    max_workers: int | None = None,
) -> Quorum:
    """Ask every endpoint the same read-only question, in parallel.

    ``clients`` is for tests and for a caller that already holds the clients;
    without it, the caller passes them in from :func:`build_clients`.
    """
    if method not in READ_ONLY_METHODS:
        raise PolicyError(
            f"quorum mode is read-only: {method!r} is not on the allowlist, so it is refused"
        )
    if not clients:
        raise ConfigError(f"quorum for {chain!r} needs at least one endpoint")
    ordered = list(clients)

    def ask(client: Any) -> QuorumAnswer:
        label = str(getattr(client.endpoint, "label", client.endpoint))
        started = time.monotonic()
        try:
            value = client.call(method, *params)
        except PolicyError:
            raise
        except (TransportError, RpcError) as exc:
            return QuorumAnswer(label, False, int((time.monotonic() - started) * 1000), error=str(exc))
        return QuorumAnswer(
            label,
            True,
            int((time.monotonic() - started) * 1000),
            digest=digest(value),
            value=value,
        )

    # One thread per endpoint, all started together: a slow node must not put
    # its latency in front of the others, which is the whole point of asking
    # several at once. Results keep the configured order regardless of which
    # node answers first.
    answers: list[QuorumAnswer | None] = [None] * len(ordered)

    def run(index: int, client: Any) -> None:
        answers[index] = ask(client)

    threads = [
        threading.Thread(target=run, args=(index, client), daemon=True)
        for index, client in enumerate(ordered)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout + 5)
    missing = [
        QuorumAnswer(
            str(getattr(client.endpoint, "label", client.endpoint)),
            False,
            int((timeout + 5) * 1000),
            error=f"no answer within {timeout + 5:.0f}s",
        )
        for client, answer in zip(ordered, answers, strict=True)
        if answer is None
    ]
    if missing:
        answers = [answer if answer is not None else missing.pop(0) for answer in answers]
    return Quorum(
        chain=chain, method=method, params=tuple(params), answers=tuple(a for a in answers if a)
    )
