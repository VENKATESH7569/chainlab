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


def decode(data: bytes) -> tuple[Any, int]:
    """Decode one item; returns (item, bytes_consumed)."""
    if not data:
        raise ValidationError("RLP input is empty")
    prefix = data[0]
    if prefix < 0x80:
        return data[:1], 1
    if prefix < 0xB8:
        length = prefix - 0x80
        if len(data) < 1 + length:
            raise ValidationError("RLP string is truncated")
        return data[1 : 1 + length], 1 + length
    if prefix < 0xC0:
        length_of_length = prefix - 0xB7
        if len(data) < 1 + length_of_length:
            raise ValidationError("RLP length prefix is truncated")
        length = int.from_bytes(data[1 : 1 + length_of_length], "big")
        start = 1 + length_of_length
        if len(data) < start + length:
            raise ValidationError("RLP string is truncated")
        return data[start : start + length], start + length
    if prefix < 0xF8:
        length = prefix - 0xC0
        start = 1
    else:
        length_of_length = prefix - 0xF7
        if len(data) < 1 + length_of_length:
            raise ValidationError("RLP list length prefix is truncated")
        length = int.from_bytes(data[1 : 1 + length_of_length], "big")
        start = 1 + length_of_length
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
