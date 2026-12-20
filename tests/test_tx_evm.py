"""Ethereum and BNB Chain transaction encoding, against EIP-155 itself."""

from __future__ import annotations

import pytest

from chainlab.crypto import rlp
from chainlab.crypto.keccak import keccak_256
from chainlab.errors import ValidationError
from chainlab.tx.evm_tx import (
    AccessListEntry,
    DynamicFeeTransaction,
    LegacyTransaction,
    address_to_bytes,
    bytes_to_address,
    transaction_hash,
    transaction_type,
)

EIP155_KEY = int("46" * 32, 16)
EIP155_SIGNED = (
    "f86c098504a817c800825208943535353535353535353535353535353535353535880de0b6b3a7640000"
    "8025a028ef61340bd939bc2195fe537567866003e1a15d3c71ff63e1590620aa636276a067cbe9d8997f"
    "761aecb703304b3800ccf555c9f3dc64214b297fb1966a3b6d83"
)


def make_eip155_tx() -> LegacyTransaction:
    return LegacyTransaction(
        nonce=9,
        gas_price=20 * 10**9,
        gas=21000,
        to=address_to_bytes("0x3535353535353535353535353535353535353535"),
        value=10**18,
        chain_id=1,
    )


def test_eip155_vector_matches_byte_for_byte() -> None:
    assert make_eip155_tx().sign(EIP155_KEY).hex() == EIP155_SIGNED


def test_eip155_signing_hash_is_keccak_of_the_nine_field_payload() -> None:
    tx = make_eip155_tx()
    payload = rlp.encode([tx.nonce, tx.gas_price, tx.gas, tx.to, tx.value, tx.data, 1, 0, 0])
    assert tx.signing_hash() == keccak_256(payload)


def test_txid_is_keccak_of_the_signed_bytes() -> None:
    tx = make_eip155_tx()
    assert tx.txid(EIP155_KEY) == "0x" + keccak_256(tx.sign(EIP155_KEY)).hex()


def test_legacy_without_chain_id_uses_27_and_28() -> None:
    tx = LegacyTransaction(nonce=0, gas_price=1, gas=21000, to=address_to_bytes("0x" + "11" * 20), value=1)
    fields, _ = rlp.decode(tx.sign(EIP155_KEY))
    assert int.from_bytes(fields[6], "big") in (27, 28)


def test_eip155_v_carries_the_chain_id() -> None:
    fields, _ = rlp.decode(make_eip155_tx().sign(EIP155_KEY))
    assert int.from_bytes(fields[6], "big") == 37


def test_dynamic_fee_transaction_starts_with_type_two() -> None:
    tx = DynamicFeeTransaction(
        chain_id=31337,
        nonce=0,
        max_priority_fee_per_gas=10**9,
        max_fee_per_gas=3 * 10**9,
        gas=21000,
        to=address_to_bytes("0x" + "22" * 20),
        value=1,
    )
    raw = tx.sign(EIP155_KEY)
    assert raw[0] == 2
    fields, _ = rlp.decode(raw[1:])
    assert len(fields) == 12
    assert int.from_bytes(fields[0], "big") == 31337


def test_dynamic_fee_with_access_list() -> None:
    tx = DynamicFeeTransaction(
        chain_id=1,
        nonce=1,
        max_priority_fee_per_gas=1,
        max_fee_per_gas=2,
        gas=50000,
        to=address_to_bytes("0x" + "33" * 20),
        access_list=[AccessListEntry(address_to_bytes("0x" + "44" * 20), (b"\x01" * 32,))],
    )
    fields, _ = rlp.decode(tx.sign(EIP155_KEY)[1:])
    assert len(fields) == 12
    assert fields[8]


def test_transaction_type_detection() -> None:
    assert transaction_type(make_eip155_tx().sign(EIP155_KEY)) == "legacy"
    dynamic = DynamicFeeTransaction(
        chain_id=1,
        nonce=0,
        max_priority_fee_per_gas=1,
        max_fee_per_gas=2,
        gas=21000,
        to=address_to_bytes("0x" + "11" * 20),
    )
    assert transaction_type(dynamic.sign(EIP155_KEY)) == "dynamic-fee"


def test_transaction_hash_helper() -> None:
    raw = make_eip155_tx().sign(EIP155_KEY)
    assert transaction_hash(raw) == "0x" + keccak_256(raw).hex()


def test_address_conversion_round_trip() -> None:
    address = "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed"
    assert bytes_to_address(address_to_bytes(address)) == address


def test_contract_creation_has_empty_to() -> None:
    assert address_to_bytes("") == b""


def test_address_rejects_garbage() -> None:
    with pytest.raises(ValidationError):
        address_to_bytes("0xnot-an-address")


def test_empty_transaction_is_rejected() -> None:
    with pytest.raises(ValidationError):
        transaction_type(b"")
