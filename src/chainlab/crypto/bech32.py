"""Bech32 and Bech32m (BIP-173, BIP-350) plus segwit address encoding.

Bitcoin's native segwit addresses are bech32 (v0) or bech32m (v1+). The two
differ by one constant in the checksum, and mixing them up produces an
address that no node will accept, so both are implemented and both are tested
against the BIPs' own vectors.
"""

from __future__ import annotations

from chainlab.errors import ValidationError

CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
GENERATOR = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
BECH32_CONST = 1
BECH32M_CONST = 0x2BC830A3


def _polymod(values: list[int]) -> int:
    chk = 1
    for value in values:
        top = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ value
        for i in range(5):
            if (top >> i) & 1:
                chk ^= GENERATOR[i]
    return chk


def _hrp_expand(hrp: str) -> list[int]:
    return [ord(char) >> 5 for char in hrp] + [0] + [ord(char) & 31 for char in hrp]


def _create_checksum(hrp: str, data: list[int], constant: int) -> list[int]:
    values = _hrp_expand(hrp) + data
    polymod = _polymod(values + [0, 0, 0, 0, 0, 0]) ^ constant
    return [(polymod >> 5 * (5 - i)) & 31 for i in range(6)]


def encode(hrp: str, data: list[int], *, bech32m: bool = False) -> str:
    constant = BECH32M_CONST if bech32m else BECH32_CONST
    combined = data + _create_checksum(hrp, data, constant)
    return hrp + "1" + "".join(CHARSET[d] for d in combined)


def decode(address: str) -> tuple[str, list[int], bool]:
    """Return (hrp, data, is_bech32m). Raises :class:`ValidationError`."""
    if not isinstance(address, str):
        raise ValidationError("address must be a string")
    if address.lower() != address and address.upper() != address:
        raise ValidationError("bech32 strings must not mix case")
    text = address.lower()
    if len(text) > 90:
        raise ValidationError("bech32 strings are at most 90 characters")
    position = text.rfind("1")
    if position < 1 or position + 7 > len(text):
        raise ValidationError("bech32 separator is missing or misplaced")
    hrp = text[:position]
    if any(ord(char) < 33 or ord(char) > 126 for char in hrp):
        raise ValidationError("bech32 hrp has out-of-range characters")
    try:
        data = [CHARSET.index(char) for char in text[position + 1 :]]
    except ValueError:
        raise ValidationError("bech32 data has a character outside the charset") from None
    constant = _polymod(_hrp_expand(hrp) + data)
    if constant == BECH32_CONST:
        return hrp, data[:-6], False
    if constant == BECH32M_CONST:
        return hrp, data[:-6], True
    raise ValidationError("bech32 checksum does not verify")


def convertbits(data: list[int], from_bits: int, to_bits: int, pad: bool = True) -> list[int]:
    acc = 0
    bits = 0
    result: list[int] = []
    max_value = (1 << to_bits) - 1
    for value in data:
        if value < 0 or value >> from_bits:
            raise ValidationError("convertbits input out of range")
        acc = (acc << from_bits) | value
        bits += from_bits
        while bits >= to_bits:
            bits -= to_bits
            result.append((acc >> bits) & max_value)
    if pad:
        if bits:
            result.append((acc << (to_bits - bits)) & max_value)
    elif bits >= from_bits or ((acc << (to_bits - bits)) & max_value):
        raise ValidationError("convertbits padding is invalid")
    return result


def encode_segwit(hrp: str, version: int, program: bytes) -> str:
    if not 0 <= version <= 16:
        raise ValidationError("segwit version must be 0..16")
    if not 2 <= len(program) <= 40:
        raise ValidationError("segwit program must be 2..40 bytes")
    if version == 0 and len(program) not in (20, 32):
        raise ValidationError("segwit v0 programs are 20 or 32 bytes")
    data = [version] + convertbits(list(program), 8, 5)
    return encode(hrp, data, bech32m=version != 0)


def decode_segwit(address: str) -> tuple[str, int, bytes]:
    hrp, data, bech32m = decode(address)
    if not data:
        raise ValidationError("segwit address has no witness version")
    version = data[0]
    if version > 16:
        raise ValidationError("segwit version is out of range")
    if version == 0 and bech32m:
        raise ValidationError("segwit v0 addresses use bech32, not bech32m")
    if version != 0 and not bech32m:
        raise ValidationError("segwit v1+ addresses use bech32m, not bech32")
    program = bytes(convertbits(data[1:], 5, 8, pad=False))
    if not 2 <= len(program) <= 40:
        raise ValidationError("segwit program length is invalid")
    if version == 0 and len(program) not in (20, 32):
        raise ValidationError("segwit v0 programs are 20 or 32 bytes")
    return hrp, version, program
