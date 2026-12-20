"""Ethereum and BNB Chain transactions: legacy (EIP-155) and type-2 (EIP-1559).

Tested against the signed transaction in EIP-155 itself, so the encoding,
the RLP layout, the v value and the deterministic nonce are all checked
against the specification rather than against this implementation's habits.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from chainlab.crypto import rlp, secp256k1
from chainlab.crypto.keccak import keccak_256
from chainlab.errors import ValidationError

GWEI = 10**9


def address_to_bytes(address: str | bytes) -> bytes:
    if isinstance(address, bytes):
        if len(address) not in (0, 20):
            raise ValidationError("an EVM address is 20 bytes")
        return address
    text = address.strip()
    if text in {"", "0x", "0X"}:
        return b""
    checksummed = secp256k1.validate_address(text)
    return bytes.fromhex(checksummed[2:])


def bytes_to_address(raw: bytes) -> str:
    return secp256k1.to_checksum_address(raw) if raw else ""


@dataclass(frozen=True)
class LegacyTransaction:
    """A pre-EIP-1559 transaction, replay-protected with EIP-155."""

    nonce: int
    gas_price: int
    gas: int
    to: bytes = b""
    value: int = 0
    data: bytes = b""
    chain_id: int | None = None

    def fields(self) -> list[object]:
        return [self.nonce, self.gas_price, self.gas, self.to, self.value, self.data]

    def unsigned_payload(self) -> bytes:
        if self.chain_id is None:
            return rlp.encode(self.fields())
        return rlp.encode([*self.fields(), self.chain_id, 0, 0])

    def signing_hash(self) -> bytes:
        return keccak_256(self.unsigned_payload())

    def sign(self, private_key: int) -> bytes:
        signature = secp256k1.sign(private_key, self.signing_hash())
        if self.chain_id is None:
            v = 27 + signature.recovery_id
        else:
            v = self.chain_id * 2 + 35 + signature.recovery_id
        return rlp.encode([*self.fields(), v, signature.r, signature.s])

    def txid(self, private_key: int) -> str:
        return "0x" + keccak_256(self.sign(private_key)).hex()


@dataclass(frozen=True)
class AccessListEntry:
    address: bytes
    storage_keys: tuple[bytes, ...] = ()

    def encode(self) -> list[object]:
        return [self.address, list(self.storage_keys)]


@dataclass(frozen=True)
class DynamicFeeTransaction:
    """An EIP-1559 transaction (type 2)."""

    chain_id: int
    nonce: int
    max_priority_fee_per_gas: int
    max_fee_per_gas: int
    gas: int
    to: bytes = b""
    value: int = 0
    data: bytes = b""
    access_list: Sequence[AccessListEntry] = field(default_factory=tuple)

    def fields(self) -> list[object]:
        return [
            self.chain_id,
            self.nonce,
            self.max_priority_fee_per_gas,
            self.max_fee_per_gas,
            self.gas,
            self.to,
            self.value,
            self.data,
            [entry.encode() for entry in self.access_list],
        ]

    def unsigned_payload(self) -> bytes:
        return b"\x02" + rlp.encode(self.fields())

    def signing_hash(self) -> bytes:
        return keccak_256(self.unsigned_payload())

    def sign(self, private_key: int) -> bytes:
        signature = secp256k1.sign(private_key, self.signing_hash())
        payload = [*self.fields(), signature.recovery_id, signature.r, signature.s]
        return b"\x02" + rlp.encode(payload)

    def txid(self, private_key: int) -> str:
        return "0x" + keccak_256(self.sign(private_key)).hex()


def transaction_hash(raw: bytes) -> str:
    return "0x" + keccak_256(raw).hex()


def transaction_type(raw: bytes) -> str:
    if not raw:
        raise ValidationError("empty transaction")
    if raw[0] >= 0xC0:
        return "legacy"
    if raw[0] == 0x01:
        return "access-list"
    if raw[0] == 0x02:
        return "dynamic-fee"
    if raw[0] == 0x03:
        return "blob"
    raise ValidationError(f"unknown transaction type prefix 0x{raw[0]:02x}")
