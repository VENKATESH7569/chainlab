"""JSON-RPC over HTTP, restricted to nodes you run yourself.

Every adapter goes through :class:`JsonRpcClient`. Before a socket is opened
the endpoint is checked against :func:`check_endpoint`, which refuses:

* any scheme other than http or https;
* known hosted RPC providers and block explorers, even when someone sets
  ``allow_nonlocal``;
* any host that is not the local machine, unless that chain's config says
  ``allow_nonlocal`` (for a node on another box in your own network).

That check is the whole "no third-party services" rule in one place, and
``tests/test_config_and_rpc.py`` and ``tests/test_no_third_party.py`` exercise it.
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from chainlab import __version__
from chainlab.errors import PolicyError, RpcError, TransportError

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}

# Hosted blockchain APIs and explorers. A URL matching any of these is refused
# even if the user asks for non-local endpoints: the point of the project is
# that these are not used at all.
BLOCKED_HOST_PATTERNS: tuple[str, ...] = (
    # hosted RPC providers
    "infura.io",
    "alchemy.com",
    "alchemyapi.io",
    "quicknode.com",
    "quiknode.pro",
    "moralis.io",
    "chainstack.com",
    "ankr.com",
    "publicnode.com",
    "llamarpc.com",
    "blockpi.network",
    "getblock.io",
    "nodereal.io",
    "onfinality.io",
    "gateway.fm",
    "drpc.org",
    "blastapi.io",
    "nownodes.io",
    "cryptoapis.io",
    "helius.xyz",
    "genesysgo.net",
    "triton.one",
    "pokt.network",
    "chainnodes.org",
    "1rpc.io",
    "omniatech.io",
    "rpc.thirdweb.com",
    # explorers
    "etherscan.io",
    "bscscan.com",
    "solscan.io",
    "blockchair.com",
    "mempool.space",
    "blockstream.info",
    "blockchain.info",
    "blockscout.com",
    "polygonscan.com",
    "snowtrace.io",
    "arbiscan.io",
    "basescan.org",
    "solana.fm",
    "solanaexplorer.org",
    "explorer.solana.com",
    "blockexplorer.com",
    "btc.com",
)


@dataclass(frozen=True)
class Endpoint:
    url: str
    scheme: str
    host: str
    port: int | None
    path: str

    @property
    def label(self) -> str:
        """Host and port only, safe to print and to serve to the dashboard."""
        port = f":{self.port}" if self.port else ""
        return f"{self.host}{port}{self.path}".rstrip("/")


def parse_endpoint(url: str) -> Endpoint:
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError as exc:  # pragma: no cover - urlsplit rarely raises
        raise PolicyError(f"unparseable endpoint {url!r}: {exc}") from exc
    scheme = parsed.scheme.lower()
    # "infura.io." is the same name as "infura.io" to DNS; drop the trailing
    # dot so it can't step around the denylist.
    host = (parsed.hostname or "").lower().rstrip(".")
    if not scheme:
        raise PolicyError(f"endpoint {url!r} has no scheme; use http:// or https://")
    try:
        port = parsed.port
    except ValueError as exc:
        raise PolicyError(f"endpoint {url!r} has an invalid port: {exc}") from exc
    return Endpoint(url=url, scheme=scheme, host=host, port=port, path=parsed.path.rstrip("/"))


def check_endpoint(url: str, *, allow_nonlocal: bool = False) -> Endpoint:
    """Return the parsed endpoint or raise :class:`PolicyError`."""
    endpoint = parse_endpoint(url)
    if endpoint.scheme not in {"http", "https"}:
        raise PolicyError(f"endpoint {url!r} uses {endpoint.scheme!r}; only http and https are allowed")
    if not endpoint.host:
        raise PolicyError(f"endpoint {url!r} has no host")
    for pattern in BLOCKED_HOST_PATTERNS:
        if endpoint.host == pattern or endpoint.host.endswith("." + pattern):
            raise PolicyError(
                f"endpoint {url!r} is a hosted blockchain API or explorer ({pattern}). "
                "chainlab talks only to nodes you run yourself."
            )
    if endpoint.host not in LOCAL_HOSTS and not allow_nonlocal:
        raise PolicyError(
            f"endpoint {url!r} is not on this machine. Set allow_nonlocal for that chain in "
            "the config if it is a node you run on your own network."
        )
    return endpoint


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects instead of following them.

    The endpoint policy is checked on the URL you configured. Following a
    redirect would send the request, and the node's credentials with it, to a
    host that check never saw, so a 3xx is reported as an error.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        target = urllib.parse.urlsplit(newurl).hostname or newurl
        raise TransportError(
            f"the node answered HTTP {code}, a redirect to {target}; chainlab does not follow "
            "redirects, so point the config at the address the node really serves"
        )


# No proxies either: a request for a node on this machine or your own network
# must not be handed to whatever HTTP(S)_PROXY the environment names, which
# would carry the node's credentials to a third party.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _cookie_credentials(path: str) -> tuple[str, str]:
    cookie = Path(path).expanduser()
    try:
        text = cookie.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise TransportError(f"cannot read RPC cookie file {path}: {exc}") from exc
    if ":" not in text:
        raise TransportError(f"RPC cookie file {path} is not in user:password form")
    user, _, password = text.partition(":")
    return user, password


class JsonRpcClient:
    """Minimal JSON-RPC 2.0 client for Bitcoin Core, EVM nodes and Solana."""

    def __init__(
        self,
        url: str,
        *,
        username: str | None = None,
        password: str | None = None,
        cookie_file: str | None = None,
        allow_nonlocal: bool = False,
        timeout: float = 30.0,
    ) -> None:
        self.endpoint = check_endpoint(url, allow_nonlocal=allow_nonlocal)
        self._timeout = timeout
        if cookie_file:
            username, password = _cookie_credentials(cookie_file)
        self._auth = None
        if username is not None and password is not None:
            raw = f"{username}:{password}".encode()
            self._auth = "Basic " + base64.b64encode(raw).decode("ascii")
        self._id = 0

    # -- plumbing ---------------------------------------------------------
    def _post(self, payload: Any) -> Any:
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(self.endpoint.url, data=body, method="POST")
        request.add_header("Content-Type", "application/json")
        request.add_header("Accept", "application/json")
        request.add_header("User-Agent", f"chainlab/{__version__}")
        if self._auth:
            request.add_header("Authorization", self._auth)
        try:
            with _OPENER.open(request, timeout=self._timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            # Bitcoin Core returns 500 with a JSON-RPC error body for bad calls.
            raw = exc.read() if hasattr(exc, "read") else b""
            if not raw:
                raise TransportError(f"{self.endpoint.label}: HTTP {exc.code} {exc.reason}") from exc
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as parse_exc:
                raise TransportError(
                    f"{self.endpoint.label}: HTTP {exc.code} with a non-JSON body"
                ) from parse_exc
            return parsed
        except urllib.error.URLError as exc:
            raise TransportError(
                f"cannot reach {self.endpoint.label}: {exc.reason}. Is your node running?"
            ) from exc
        except TimeoutError as exc:
            raise TransportError(f"{self.endpoint.label} timed out") from exc
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise TransportError(f"{self.endpoint.label} returned non-JSON output") from exc

    @staticmethod
    def _unpack(parsed: Any, method: str | None) -> Any:
        if isinstance(parsed, dict) and parsed.get("error") is not None:
            error = parsed["error"]
            if isinstance(error, dict):
                raise RpcError(
                    method or "rpc",
                    error.get("code"),
                    str(error.get("message", "rpc error")),
                    error.get("data"),
                )
            raise RpcError(method or "rpc", None, str(error))
        if isinstance(parsed, dict) and "result" in parsed:
            return parsed["result"]
        return parsed

    # -- public API -------------------------------------------------------
    def call(self, method: str, *params: Any) -> Any:
        self._id += 1
        payload = {
            "jsonrpc": "2.0",
            "id": self._id,
            "method": method,
            "params": list(params),
        }
        return self._unpack(self._post(payload), method)

    def batch(self, calls: Sequence[tuple[str, Sequence[Any]]]) -> list[Any]:
        """Send several calls in one HTTP request; results come back in order."""
        if not calls:
            return []
        payload: list[dict[str, Any]] = []
        for method, params in calls:
            self._id += 1
            payload.append({"jsonrpc": "2.0", "id": self._id, "method": method, "params": list(params)})
        response = self._post(payload)
        if not isinstance(response, list):
            raise TransportError(f"{self.endpoint.label} did not answer the batch")
        by_id = {item.get("id"): item for item in response if isinstance(item, dict)}
        results: list[Any] = []
        for request in payload:
            item = by_id.get(request["id"], {})
            results.append(self._unpack(item, str(request["method"])))
        return results

    def close(self) -> None:  # pragma: no cover - urllib holds no pool
        return None

    def __repr__(self) -> str:
        return f"JsonRpcClient({self.endpoint.label!r})"


def batch_in_chunks(items: Iterable[Any], size: int) -> Iterable[list[Any]]:
    chunk: list[Any] = []
    for item in items:
        chunk.append(item)
        if len(chunk) >= size:
            yield chunk
            chunk = []
    if chunk:
        yield chunk


class HttpJsonClient:
    """Plain JSON over HTTP GET, for nodes whose API is REST rather than JSON-RPC.

    It lives here so that every outbound request in this project goes through
    one place, where the endpoint policy is applied: a Cosmos REST gateway is a
    node like any other, and pointing it at a hosted provider is refused exactly
    as a JSON-RPC endpoint would be.
    """

    def __init__(
        self,
        base_url: str,
        *,
        username: str | None = None,
        password: str | None = None,
        allow_nonlocal: bool = False,
        timeout: float = 20.0,
    ) -> None:
        self.endpoint = check_endpoint(base_url, allow_nonlocal=allow_nonlocal)
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        url = self.base_url + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(url, headers={"Accept": "application/json"})
        if self.username:
            credentials = base64.b64encode(
                f"{self.username}:{self.password or ''}".encode()
            ).decode()
            request.add_header("Authorization", "Basic " + credentials)
        try:
            with _OPENER.open(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:300]
            raise RpcError("GET " + path, error.code, detail or error.reason) from None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            raise RpcError("GET " + path, None, str(error)) from None

    def close(self) -> None:  # pragma: no cover - urllib holds no pool
        return None
