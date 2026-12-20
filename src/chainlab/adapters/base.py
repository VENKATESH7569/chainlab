"""The adapter interface every chain implements.

The indexer, the API and the CLI all speak this interface, so adding a chain
means writing one adapter rather than touching five call sites. Capabilities
are declared per chain instead of pretending every chain can do everything:
an EVM node keeps no address index, so `history` says "indexer" rather than
returning an empty list that looks like "no transactions".
"""

from __future__ import annotations

import abc
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from chainlab.chains import ChainSpec
from chainlab.errors import CapabilityError
from chainlab.models import Balance, Block, HistoryEntry, ReadOnlyResult, Transaction
from chainlab.tokens import TokenInfo, TokenTransfer


@dataclass(frozen=True)
class NormalizedTransaction:
    txid: str
    from_address: str | None
    to_address: str | None
    value: int
    fee: int | None
    status: str
    block_height: int | None
    block_time: int | None
    outputs: tuple[tuple[str, int], ...] = ()
    extra: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class NormalizedLog:
    txid: str
    log_index: int
    address: str
    topics: tuple[str, ...]
    data: str


@dataclass(frozen=True)
class BlockBundle:
    block: Block
    transactions: tuple[NormalizedTransaction, ...] = ()
    logs: tuple[NormalizedLog, ...] = ()
    #: Token movements the adapter could decode from this block: ERC-20,
    #: ERC-721 and ERC-1155 events on an EVM chain, SPL instructions on Solana.
    token_transfers: tuple[TokenTransfer, ...] = ()


class ChainAdapter(abc.ABC):
    kind: str = "unknown"

    def __init__(self, spec: ChainSpec, client: Any) -> None:
        self.spec = spec
        self.client = client

    # -- identity ---------------------------------------------------------
    @property
    def chain(self) -> str:
        return self.spec.key

    @property
    def network(self) -> str:
        return self.spec.network

    @property
    def endpoint(self) -> str:
        """The endpoint that answered most recently, or the first configured."""
        answered_by = getattr(self.client, "answered_by", None)
        return str(answered_by or self.client.endpoint.label)

    @property
    def endpoints(self) -> list[str]:
        """Every endpoint configured for this chain, in the order tried."""
        labels = getattr(self.client, "labels", None)
        if callable(labels):
            return list(labels())
        return [str(self.client.endpoint.label)]

    def provenance(self) -> dict[str, Any]:
        """Where the last answer came from, and what happened to the others.

        An explorer shows this on every result: which endpoint answered, which
        were tried first, how long each took and why a fallback happened.
        """
        attempts = getattr(self.client, "attempts", ())
        return {
            "chain": self.chain,
            "endpoint": self.endpoint,
            "endpoints": self.endpoints,
            "attempts": [attempt.as_dict() for attempt in attempts],
        }

    def describe(self) -> dict[str, Any]:
        return {
            "chain": self.spec.key,
            "name": self.spec.name,
            "kind": self.kind,
            "symbol": self.spec.symbol,
            "decimals": self.spec.decimals,
            "network": self.spec.network,
            "endpoint": self.endpoint,
            "endpoints": self.endpoints,
            "finality_depth": self.finality_depth,
            "capabilities": self.capabilities(),
        }

    # -- interface --------------------------------------------------------
    @abc.abstractmethod
    def capabilities(self) -> dict[str, str]:
        """What this chain can do, and how. Free-form per chain."""

    @abc.abstractmethod
    def get_block_height(self) -> int: ...

    @abc.abstractmethod
    def get_block(self, identifier: int | str) -> Block: ...

    @abc.abstractmethod
    def get_transaction(self, txid: str) -> Transaction: ...

    @abc.abstractmethod
    def get_balance(self, address: str) -> Balance: ...

    @abc.abstractmethod
    def broadcast_transaction(self, raw: bytes | str) -> str: ...

    @abc.abstractmethod
    def block_bundle(self, height: int) -> BlockBundle:
        """A block plus what the indexer needs from it, normalised."""

    @property
    def finality_depth(self) -> int:
        """Blocks below the tip that this chain treats as settled.

        A reorg at or below this depth is not expected; above it, one is
        normal and the indexer corrects for it.
        """
        return self.spec.finality_depth

    def get_block_hash(self, height: int) -> str:
        """The node's hash for *height*, without fetching the whole block."""
        return self.get_block(height).hash

    def finalized_height(self) -> int | None:
        """The highest height the node itself calls final, if it says so."""
        height = self.get_block_height()
        if self.finality_depth <= 0:
            return height
        return max(0, height - self.finality_depth + 1)

    def get_history(self, address: str, limit: int = 25) -> list[HistoryEntry]:
        raise CapabilityError(
            f"{self.spec.name} history comes from the local indexer, not from the node: "
            "run `chainlab index run --chain " + self.spec.key + "` and query the index."
        )

    def call_readonly(self, target: str, data: str = "", **kwargs: Any) -> ReadOnlyResult:
        raise CapabilityError(f"{self.spec.name} does not support read-only calls here")

    def get_logs(
        self,
        *,
        address: str | None = None,
        from_height: int = 0,
        to_height: int | str = "latest",
        topics: Sequence[str] = (),
    ) -> list[NormalizedLog]:
        raise CapabilityError(f"{self.spec.name} has no contract logs")

    def token_metadata(self, address: str) -> TokenInfo | None:
        """What this contract or mint says about itself, or None.

        Returning None is an honest answer: it means the chain (or this node)
        could not tell us, so the index stores the transfers without inventing
        a symbol or a decimal count.
        """
        return None

    def validate_address(self, address: str) -> str:
        return address

    def status(self) -> dict[str, Any]:
        return {
            "chain": self.spec.key,
            "height": self.get_block_height(),
            "endpoint": self.endpoint,
            "network": self.spec.network,
        }

    def close(self) -> None:
        close = getattr(self.client, "close", None)
        if callable(close):
            close()

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.spec.key}, {self.endpoint})"
