"""Recursive Length Prefix encoding, used by Ethereum transactions."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from chainlab.errors import ValidationError


def encode(item: Any) -> bytes:
    if isinstance(item, (bytes, bytearray)):
        return _encode_bytes(bytes(item))
    if isinstance(item, int):
        if item < 0:
            raise ValidationError("RLP cannot encode a negative integer")
        return _encode_bytes(_int_to_bytes(item))
    if isinstance(item, str):
        raise ValidationError("RLP encodes bytes, not str; encode the text first")
    if isinstance(item, Sequence):
        payload = b"".join(encode(element) for element in item)
        return _length_prefix(len(payload), 0xC0) + payload
    raise ValidationError(f"RLP cannot encode {type(item).__name__}")


def _int_to_bytes(value: int) -> bytes:
    if value == 0:
        return b""
    return value.to_bytes((value.bit_length() + 7) // 8, "big")


def _encode_bytes(payload: bytes) -> bytes:
    if len(payload) == 1 and payload[0] < 0x80:
        return payload
    return _length_prefix(len(payload), 0x80) + payload


def _length_prefix(length: int, offset: int) -> bytes:
    if length < 56:
        return bytes([offset + length])
    encoded = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([offset + 55 + len(encoded)]) + encoded


def _long_length(data: bytes, length_of_length: int, what: str) -> int:
    if len(data) < 1 + length_of_length:
        raise ValidationError(f"RLP {what} length prefix is truncated")
    raw = data[1 : 1 + length_of_length]
    if raw[0] == 0:
        raise ValidationError(f"RLP {what} length has a leading zero byte (non-canonical)")
    length = int.from_bytes(raw, "big")
    if length < 56:
        raise ValidationError(f"RLP {what} of {length} bytes must use the short form (non-canonical)")
    return length


def decode(data: bytes) -> tuple[Any, int]:
    """Decode one item; returns (item, bytes_consumed).

    Only the canonical encoding is accepted: a single byte below 0x80 must be
    itself, short items must use the short form, and lengths carry no leading
    zero bytes. Accepting the other spellings would let two different byte
    strings decode to the same transaction.
    """
    if not data:
        raise ValidationError("RLP input is empty")
    prefix = data[0]
    if prefix < 0x80:
        return data[:1], 1
    if prefix < 0xB8:
        length = prefix - 0x80
        if len(data) < 1 + length:
            raise ValidationError("RLP string is truncated")
        if length == 1 and data[1] < 0x80:
            raise ValidationError("RLP single byte below 0x80 must not carry a prefix (non-canonical)")
        return data[1 : 1 + length], 1 + length
    if prefix < 0xC0:
        length = _long_length(data, prefix - 0xB7, "string")
        start = 1 + prefix - 0xB7
        if len(data) < start + length:
            raise ValidationError("RLP string is truncated")
        return data[start : start + length], start + length
    if prefix < 0xF8:
        length = prefix - 0xC0
        start = 1
    else:
        length = _long_length(data, prefix - 0xF7, "list")
        start = 1 + prefix - 0xF7
    if len(data) < start + length:
        raise ValidationError("RLP list is truncated")
    items = []
    offset = start
    end = start + length
    while offset < end:
        item, consumed = decode(data[offset:end])
        items.append(item)
        offset += consumed
    return items, end
