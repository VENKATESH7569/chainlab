"""Solana message compilation and signing."""

from __future__ import annotations

import base64

import pytest

from chainlab.crypto import ed25519
from chainlab.errors import ValidationError
from chainlab.tx import sol_tx

SEED = bytes(range(32))
DESTINATION = bytes.fromhex("22" * 32)
BLOCKHASH = bytes.fromhex("11" * 32)


def test_compact_u16_round_trip() -> None:
    for value in (0, 1, 127, 128, 255, 256, 16383, 16384):
        encoded = sol_tx.compact_u16(value)
        assert sol_tx.read_compact_u16(encoded, 0) == (value, len(encoded))


def test_compact_u16_encoding() -> None:
    assert sol_tx.compact_u16(5) == b"\x05"
    assert sol_tx.compact_u16(128) == b"\x80\x01"


def test_pubkey_accepts_32_bytes_and_base58() -> None:
    key = ed25519.public_key(SEED)
    assert sol_tx.pubkey(sol_tx.address_of(key)) == key
    with pytest.raises(ValidationError):
        sol_tx.pubkey("not-a-solana-address")


def test_transfer_instruction_layout() -> None:
    instruction = sol_tx.transfer_instruction(ed25519.public_key(SEED), DESTINATION, 1_000_000)
    assert instruction.program_id == sol_tx.SYSTEM_PROGRAM
    assert instruction.data[:4] == (2).to_bytes(4, "little")
    assert int.from_bytes(instruction.data[4:], "little") == 1_000_000
    assert instruction.accounts[0].is_signer and instruction.accounts[0].is_writable
    assert instruction.accounts[1].is_writable and not instruction.accounts[1].is_signer


def test_transfer_refuses_zero() -> None:
    with pytest.raises(ValidationError):
        sol_tx.transfer_instruction(ed25519.public_key(SEED), DESTINATION, 0)


def test_compiled_message_header_and_keys() -> None:
    instruction = sol_tx.transfer_instruction(ed25519.public_key(SEED), DESTINATION, 1)
    message = sol_tx.compile_message(ed25519.public_key(SEED), [instruction], BLOCKHASH)
    assert message.num_required_signatures == 1
    assert message.num_readonly_signed == 0
    assert message.num_readonly_unsigned == 1
    assert message.account_keys[0] == ed25519.public_key(SEED)
    assert sol_tx.SYSTEM_PROGRAM in message.account_keys


def test_signed_transaction_matches_the_cross_checked_vector() -> None:
    from chainlab.selftest import SOLANA_TRANSACTION

    instruction = sol_tx.transfer_instruction(ed25519.public_key(SEED), DESTINATION, 1_000_000)
    message = sol_tx.compile_message(ed25519.public_key(SEED), [instruction], BLOCKHASH)
    assert sol_tx.sign_message(message, [SEED]).serialize().hex() == SOLANA_TRANSACTION


def test_signature_verifies_against_the_message() -> None:
    instruction = sol_tx.transfer_instruction(ed25519.public_key(SEED), DESTINATION, 5)
    message = sol_tx.compile_message(ed25519.public_key(SEED), [instruction], BLOCKHASH)
    transaction = sol_tx.sign_message(message, [SEED])
    assert ed25519.verify(ed25519.public_key(SEED), message.serialize(), transaction.signatures[0])


def test_signing_requires_one_seed_per_signer() -> None:
    instruction = sol_tx.transfer_instruction(ed25519.public_key(SEED), DESTINATION, 5)
    message = sol_tx.compile_message(ed25519.public_key(SEED), [instruction], BLOCKHASH)
    with pytest.raises(ValidationError):
        sol_tx.sign_message(message, [])


def test_signing_refuses_a_seed_that_does_not_match_the_message() -> None:
    instruction = sol_tx.transfer_instruction(ed25519.public_key(SEED), DESTINATION, 5)
    message = sol_tx.compile_message(ed25519.public_key(SEED), [instruction], BLOCKHASH)
    with pytest.raises(ValidationError):
        sol_tx.sign_message(message, [bytes(range(1, 33))])


def test_base64_form_is_what_the_node_expects() -> None:
    instruction = sol_tx.transfer_instruction(ed25519.public_key(SEED), DESTINATION, 5)
    message = sol_tx.compile_message(ed25519.public_key(SEED), [instruction], BLOCKHASH)
    transaction = sol_tx.sign_message(message, [SEED])
    assert base64.b64decode(transaction.to_base64()) == transaction.serialize()


def test_simulation_form_has_blank_signatures() -> None:
    instruction = sol_tx.transfer_instruction(ed25519.public_key(SEED), DESTINATION, 5)
    message = sol_tx.compile_message(ed25519.public_key(SEED), [instruction], BLOCKHASH)
    unsigned = sol_tx.unsigned_for_simulation(message)
    assert unsigned.signatures == (bytes(64),)
    assert len(unsigned.serialize()) == len(sol_tx.sign_message(message, [SEED]).serialize())


def test_oversized_transaction_is_refused() -> None:
    big = sol_tx.Instruction(
        program_id=bytes(32),
        accounts=tuple(
            sol_tx.AccountMeta(pubkey=bytes([index]) * 32, is_signer=False, is_writable=True)
            for index in range(1, 40)
        ),
        data=b"\x00" * 100,
    )
    message = sol_tx.compile_message(ed25519.public_key(SEED), [big], BLOCKHASH)
    with pytest.raises(ValidationError):
        sol_tx.sign_message(message, [SEED])
