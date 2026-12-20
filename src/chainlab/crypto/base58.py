"""Base58 and Base58Check, as used by Bitcoin addresses and Solana keys."""

from __future__ import annotations

import hashlib

from chainlab.errors import ValidationError

ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
INDEX = {char: i for i, char in enumerate(ALPHABET)}


def encode(data: bytes) -> str:
    number = int.from_bytes(data, "big")
    out = ""
    while number:
        number, remainder = divmod(number, 58)
        out = ALPHABET[remainder] + out
    padding = len(data) - len(data.lstrip(b"\x00"))
    return "1" * padding + out


def decode(text: str) -> bytes:
    number = 0
    for char in text:
        try:
            number = number * 58 + INDEX[char]
        except KeyError:
            raise ValidationError(f"{char!r} is not a base58 character") from None
    padding = len(text) - len(text.lstrip("1"))
    body = number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b""
    return b"\x00" * padding + body


def _checksum(data: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(data).digest()).digest()[:4]


def encode_check(payload: bytes) -> str:
    return encode(payload + _checksum(payload))


def decode_check(text: str) -> bytes:
    raw = decode(text)
    if len(raw) < 5:
        raise ValidationError("base58check string is too short")
    payload, checksum = raw[:-4], raw[-4:]
    if _checksum(payload) != checksum:
        raise ValidationError("base58check checksum does not verify")
    return payload
