"""Plain data structures returned by adapters.

Amounts are integers in the chain's smallest unit (wei, satoshi, lamport).
Nothing in this package uses floats for money.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from chainlab.errors import ValidationError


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
            "txids": list(self.txids),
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


def parse_block_id(text: str) -> int | str:
    """A block height (ASCII digits) or a block hash; anything else is refused here."""
    value = text.strip()
    if value.isascii() and value.isdigit():
        return int(value)
    if value.startswith("-") and value[1:].isascii() and value[1:].isdigit():
        raise ValidationError(f"block height {value} is negative")
    body = value[2:] if value.lower().startswith("0x") else value
    if not body or not all(char in "0123456789abcdefABCDEF" for char in body) or not body.isascii():
        raise ValidationError(
            f"{text!r} is neither a block height (digits) nor a block hash (hex)"
        )
    return value
