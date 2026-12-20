"""Solana transactions: legacy message format, compiled and signed locally.

Solana has programs, not EVM contracts, so what this module builds is a
message with account metas and instructions. It covers the system transfer
and any program instruction you describe yourself, which is what deploying or
invoking a localnet program needs.

The compiled message and the signature are checked against the `solders`
implementation of the same transaction in `scripts/crosscheck_solana.py`;
solders is not a dependency of chainlab.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from dataclasses import dataclass, field

from chainlab.crypto import base58, ed25519
from chainlab.errors import ValidationError

SYSTEM_PROGRAM = bytes(32)
SYSTEM_TRANSFER_INSTRUCTION = 2
MAX_TRANSACTION_SIZE = 1232


def compact_u16(value: int) -> bytes:
    """Solana's shortvec length encoding."""
    if value < 0:
        raise ValidationError("compact-u16 cannot encode a negative value")
    out = bytearray()
    while True:
        chunk = value & 0x7F
        value >>= 7
        if value:
            out.append(chunk | 0x80)
        else:
            out.append(chunk)
            return bytes(out)


def read_compact_u16(data: bytes, offset: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        if offset >= len(data):
            raise ValidationError("compact-u16 is truncated")
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, offset
        shift += 7
        if shift > 14:
            raise ValidationError("compact-u16 is too long")


def pubkey(address: str | bytes) -> bytes:
    if isinstance(address, bytes):
        if len(address) != 32:
            raise ValidationError("a Solana public key is 32 bytes")
        return address
    try:
        raw = base58.decode(address)
    except ValidationError as exc:
        raise ValidationError(f"{address!r} is not a Solana address: {exc}") from None
    if len(raw) != 32:
        raise ValidationError(f"{address!r} decodes to {len(raw)} bytes, not 32")
    return raw


def address_of(key: bytes) -> str:
    return base58.encode(key)


@dataclass(frozen=True)
class AccountMeta:
    pubkey: bytes
    is_signer: bool = False
    is_writable: bool = False


@dataclass(frozen=True)
class Instruction:
    program_id: bytes
    accounts: tuple[AccountMeta, ...] = ()
    data: bytes = b""


def transfer_instruction(source: bytes, destination: bytes, lamports: int) -> Instruction:
    if lamports <= 0:
        raise ValidationError("a transfer must move a positive number of lamports")
    return Instruction(
        program_id=SYSTEM_PROGRAM,
        accounts=(
            AccountMeta(pubkey=source, is_signer=True, is_writable=True),
            AccountMeta(pubkey=destination, is_signer=False, is_writable=True),
        ),
        data=SYSTEM_TRANSFER_INSTRUCTION.to_bytes(4, "little") + lamports.to_bytes(8, "little"),
    )


@dataclass(frozen=True)
class CompiledInstruction:
    program_id_index: int
    accounts: tuple[int, ...]
    data: bytes

    def serialize(self) -> bytes:
        return (
            bytes([self.program_id_index])
            + compact_u16(len(self.accounts))
            + bytes(self.accounts)
            + compact_u16(len(self.data))
            + self.data
        )


@dataclass(frozen=True)
class Message:
    num_required_signatures: int
    num_readonly_signed: int
    num_readonly_unsigned: int
    account_keys: tuple[bytes, ...]
    recent_blockhash: bytes
    instructions: tuple[CompiledInstruction, ...] = field(default_factory=tuple)

    def header_bytes(self) -> bytes:
        return bytes([self.num_required_signatures, self.num_readonly_signed, self.num_readonly_unsigned])

    def serialize(self) -> bytes:
        parts = [self.header_bytes(), compact_u16(len(self.account_keys))]
        parts.extend(self.account_keys)
        if len(self.recent_blockhash) != 32:
            raise ValidationError("a recent blockhash is 32 bytes")
        parts.append(self.recent_blockhash)
        parts.append(compact_u16(len(self.instructions)))
        parts.extend(instruction.serialize() for instruction in self.instructions)
        return b"".join(parts)


def compile_message(
    payer: bytes,
    instructions: Sequence[Instruction],
    recent_blockhash: bytes,
    *,
    extra_signers: Sequence[bytes] = (),
) -> Message:
    """Compile instructions into a message, ordering keys the way Solana requires."""
    if len(payer) != 32:
        raise ValidationError("payer must be a 32-byte public key")
    signers_writable: list[bytes] = [payer]
    signers_readonly: list[bytes] = []
    writable: list[bytes] = []
    readonly: list[bytes] = [SYSTEM_PROGRAM]

    def add(bucket: list[bytes], key: bytes) -> None:
        if key not in bucket:
            bucket.append(key)

    for signer in extra_signers:
        add(signers_readonly, signer)
    for instruction in instructions:
        for meta in instruction.accounts:
            if meta.is_signer and meta.is_writable:
                add(signers_writable, meta.pubkey)
            elif meta.is_signer:
                add(signers_readonly, meta.pubkey)
            elif meta.is_writable:
                add(writable, meta.pubkey)
            else:
                add(readonly, meta.pubkey)
        add(readonly, instruction.program_id)

    ordered: list[bytes] = []
    for bucket in (signers_writable, signers_readonly, writable, readonly):
        for key in bucket:
            if key not in ordered:
                ordered.append(key)
    index_of = {key: position for position, key in enumerate(ordered)}

    compiled = []
    for instruction in instructions:
        if instruction.program_id not in index_of:
            raise ValidationError("program id missing from the compiled key list")
        compiled.append(
            CompiledInstruction(
                program_id_index=index_of[instruction.program_id],
                accounts=tuple(index_of[meta.pubkey] for meta in instruction.accounts),
                data=instruction.data,
            )
        )

    return Message(
        num_required_signatures=len(signers_writable) + len(signers_readonly),
        num_readonly_signed=len(signers_readonly),
        num_readonly_unsigned=len(readonly),
        account_keys=tuple(ordered),
        recent_blockhash=recent_blockhash,
        instructions=tuple(compiled),
    )


@dataclass(frozen=True)
class LegacyTransaction:
    signatures: tuple[bytes, ...]
    message: Message

    def serialize(self) -> bytes:
        parts = [compact_u16(len(self.signatures))]
        parts.extend(self.signatures)
        parts.append(self.message.serialize())
        return b"".join(parts)

    def to_base64(self) -> str:
        return base64.b64encode(self.serialize()).decode("ascii")

    def size(self) -> int:
        return len(self.serialize())


def sign_message(message: Message, seeds: Sequence[bytes]) -> LegacyTransaction:
    if len(seeds) != message.num_required_signatures:
        raise ValidationError(f"message needs {message.num_required_signatures} signatures, got {len(seeds)}")
    payload = message.serialize()
    signatures = []
    for position, seed in enumerate(seeds):
        expected = ed25519.public_key(seed)
        if expected != message.account_keys[position]:
            raise ValidationError(f"signer {position} does not match the key at that position in the message")
        signatures.append(ed25519.sign(seed, payload))
    transaction = LegacyTransaction(signatures=tuple(signatures), message=message)
    if transaction.size() > MAX_TRANSACTION_SIZE:
        raise ValidationError(
            f"transaction is {transaction.size()} bytes; Solana's limit is {MAX_TRANSACTION_SIZE}"
        )
    return transaction


def build_transfer(
    seed: bytes,
    destination: bytes,
    lamports: int,
    recent_blockhash: bytes,
) -> LegacyTransaction:
    source = ed25519.public_key(seed)
    instruction = transfer_instruction(source, destination, lamports)
    message = compile_message(source, [instruction], recent_blockhash)
    return sign_message(message, [seed])


def unsigned_for_simulation(message: Message) -> LegacyTransaction:
    """A transaction with blank signatures, for simulateTransaction with sigVerify off."""
    return LegacyTransaction(
        signatures=tuple(bytes(64) for _ in range(message.num_required_signatures)),
        message=message,
    )
