"""Plain data structures returned by adapters.

Amounts are integers in the chain's smallest unit (wei, satoshi, lamport).
Nothing in this package uses floats for money.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Block:
    chain: str
    height: int
    hash: str
    parent_hash: str | None
    timestamp: int | None
    tx_count: int
    txids: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "chain": self.chain,
            "height": self.height,
            "hash": self.hash,
            "parent_hash": self.parent_hash,
            "timestamp": self.timestamp,
            "tx_count": self.tx_count,
        }


@dataclass(frozen=True)
class Transaction:
    chain: str
    txid: str
    block_height: int | None
    block_time: int | None
    from_address: str | None
    to_address: str | None
    value: int
    fee: int | None
    status: str
    raw: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "chain": self.chain,
            "txid": self.txid,
            "block_height": self.block_height,
            "block_time": self.block_time,
            "from_address": self.from_address,
            "to_address": self.to_address,
            "value": self.value,
            "fee": self.fee,
            "status": self.status,
        }


@dataclass(frozen=True)
class Balance:
    chain: str
    address: str
    amount: int
    height: int | None = None
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "chain": self.chain,
            "address": self.address,
            "amount": self.amount,
            "height": self.height,
            "note": self.note,
        }


@dataclass(frozen=True)
class HistoryEntry:
    chain: str
    txid: str
    block_height: int | None
    block_time: int | None
    direction: str
    counterparty: str | None
    amount: int
    fee: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "chain": self.chain,
            "txid": self.txid,
            "block_height": self.block_height,
            "block_time": self.block_time,
            "direction": self.direction,
            "counterparty": self.counterparty,
            "amount": self.amount,
            "fee": self.fee,
        }


@dataclass(frozen=True)
class ReadOnlyResult:
    """Result of a read-only contract or program call."""

    chain: str
    target: str
    method: str
    output: str
    decoded: Any = None
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "chain": self.chain,
            "target": self.target,
            "method": self.method,
            "output": self.output,
            "decoded": self.decoded,
            "note": self.note,
        }
