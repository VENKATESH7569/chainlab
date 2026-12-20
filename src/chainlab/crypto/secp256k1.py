"""secp256k1: ECDSA with deterministic nonces, plus Ethereum address helpers.

Signing is RFC 6979 (deterministic, no random source), low-s normalised, with
a recovery id, which is what Ethereum and Bitcoin both need. Verification and
public-key recovery are included so a signature can be checked without a node.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass

from chainlab.crypto.keccak import keccak_256
from chainlab.errors import SigningError, ValidationError

P = 2**256 - 2**32 - 977
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
A = 0
B = 7
GX = 0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798
GY = 0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8

Point = tuple[int, int] | None


def is_on_curve(point: Point) -> bool:
    if point is None:
        return True
    x, y = point
    return (y * y - x * x * x - B) % P == 0


def point_add(p: Point, q: Point) -> Point:
    if p is None:
        return q
    if q is None:
        return p
    if p[0] == q[0] and (p[1] + q[1]) % P == 0:
        return None
    if p == q:
        slope = (3 * p[0] * p[0]) * pow(2 * p[1], -1, P) % P
    else:
        slope = (q[1] - p[1]) * pow(q[0] - p[0], -1, P) % P
    x = (slope * slope - p[0] - q[0]) % P
    y = (slope * (p[0] - x) - p[1]) % P
    return (x, y)


def point_mul(k: int, point: Point = (GX, GY)) -> Point:
    if k % N == 0 or point is None:
        return None
    result: Point = None
    addend: Point = point
    while k:
        if k & 1:
            result = point_add(result, addend)
        addend = point_add(addend, addend)
        k >>= 1
    return result


def _rfc6979_nonce(private_key: int, digest: bytes) -> int:
    """Deterministic nonce per RFC 6979 section 3.2 with HMAC-SHA256."""
    x = private_key.to_bytes(32, "big")
    h = (int.from_bytes(digest, "big") % N).to_bytes(32, "big")
    v = b"\x01" * 32
    k = b"\x00" * 32
    k = hmac.new(k, v + b"\x00" + x + h, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    k = hmac.new(k, v + b"\x01" + x + h, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    while True:
        v = hmac.new(k, v, hashlib.sha256).digest()
        candidate = int.from_bytes(v, "big")
        if 1 <= candidate < N:
            return candidate
        k = hmac.new(k, v + b"\x00", hashlib.sha256).digest()
        v = hmac.new(k, v, hashlib.sha256).digest()


@dataclass(frozen=True)
class Signature:
    r: int
    s: int
    recovery_id: int

    def to_bytes(self) -> bytes:
        return self.r.to_bytes(32, "big") + self.s.to_bytes(32, "big")

    def to_hex(self, *, v_byte: bool = False) -> str:
        suffix = bytes([self.recovery_id]) if v_byte else b""
        return (self.to_bytes() + suffix).hex()


def sign(private_key: int, digest: bytes) -> Signature:
    """Sign a 32-byte digest. Raises :class:`SigningError` on a bad key."""
    if not 1 <= private_key < N:
        raise SigningError("private key is outside the secp256k1 range")
    if len(digest) != 32:
        raise SigningError("secp256k1 signs 32-byte digests")
    z = int.from_bytes(digest, "big")
    k = _rfc6979_nonce(private_key, digest)
    while True:
        point = point_mul(k)
        if point is None:  # pragma: no cover - unreachable for 0 < k < N
            raise SigningError("degenerate nonce")
        r = point[0] % N
        if r == 0:
            k = (k + 1) % N
            continue
        s = pow(k, -1, N) * (z + r * private_key) % N
        if s == 0:
            k = (k + 1) % N
            continue
        recovery_id = (point[1] & 1) | (2 if point[0] >= N else 0)
        if s > N // 2:
            s = N - s
            recovery_id ^= 1
        return Signature(r=r, s=s, recovery_id=recovery_id)


def verify(public_point: Point, digest: bytes, r: int, s: int) -> bool:
    if public_point is None or not 1 <= r < N or not 1 <= s < N:
        return False
    z = int.from_bytes(digest, "big")
    w = pow(s, -1, N)
    u1 = z * w % N
    u2 = r * w % N
    point = point_add(point_mul(u1), point_mul(u2, public_point))
    if point is None:
        return False
    return point[0] % N == r


def recover(digest: bytes, r: int, s: int, recovery_id: int) -> Point:
    """Recover the public key from a signature and its recovery id."""
    if not 0 <= recovery_id <= 3:
        raise ValidationError("recovery id must be 0..3")
    x = r + (N if recovery_id >= 2 else 0)
    if x >= P:
        raise ValidationError("signature is not recoverable")
    alpha = (pow(x, 3, P) + B) % P
    beta = pow(alpha, (P + 1) // 4, P)
    if beta * beta % P != alpha:
        raise ValidationError("signature is not recoverable")
    y = beta if (beta & 1) == (recovery_id & 1) else P - beta
    z = int.from_bytes(digest, "big")
    r_inv = pow(r, -1, N)
    # Q = r^-1 (sR - zG)
    point = point_add(point_mul((-z * r_inv) % N, (GX, GY)), point_mul((s * r_inv) % N, (x, y)))
    return point


def private_key_to_public(private_key: int, *, compressed: bool = False) -> bytes:
    point = point_mul(private_key)
    if point is None:
        raise SigningError("private key produces the point at infinity")
    x, y = point
    if compressed:
        return bytes([2 + (y & 1)]) + x.to_bytes(32, "big")
    return b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big")


def public_key_to_address(public_key: bytes) -> bytes:
    """Ethereum address: last 20 bytes of keccak-256 of the uncompressed key."""
    if len(public_key) == 65 and public_key[0] == 4:
        body = public_key[1:]
    elif len(public_key) == 64:
        body = public_key
    else:
        raise ValidationError("expected a 64- or 65-byte uncompressed public key")
    return keccak_256(body)[-20:]


def to_checksum_address(address: bytes | str) -> str:
    """EIP-55 mixed-case address."""
    if isinstance(address, str):
        text = address.lower()
        if text.startswith("0x"):
            text = text[2:]
        raw = bytes.fromhex(text)
    else:
        raw = address
    if len(raw) != 20:
        raise ValidationError("an Ethereum address is 20 bytes")
    digest = keccak_256(raw.hex().encode("ascii")).hex()
    checksummed = "".join(
        char.upper() if char.isalpha() and int(digest[i], 16) >= 8 else char
        for i, char in enumerate(raw.hex())
    )
    return "0x" + checksummed


def validate_address(address: str) -> str:
    """Return the EIP-55 form, raising on anything malformed."""
    if not isinstance(address, str):
        raise ValidationError("address must be a string")
    text = address.strip()
    if text.lower().startswith("0x"):
        text = text[2:]
    if len(text) != 40:
        raise ValidationError(f"Ethereum address {address!r} must have 40 hex characters")
    try:
        raw = bytes.fromhex(text)
    except ValueError:
        raise ValidationError(f"Ethereum address {address!r} is not hex") from None
    checksummed = to_checksum_address(raw)
    if text != text.lower() and text != text.upper() and "0x" + text != checksummed:
        raise ValidationError(f"Ethereum address {address!r} has a bad EIP-55 checksum")
    return checksummed


def parse_private_key(value: str | bytes) -> int:
    if isinstance(value, str):
        text = value.strip()
        if text.lower().startswith("0x"):
            text = text[2:]
        try:
            raw = bytes.fromhex(text)
        except ValueError:
            raise SigningError("private key is not hex") from None
    else:
        raw = value
    if len(raw) != 32:
        raise SigningError("a secp256k1 private key is 32 bytes")
    key = int.from_bytes(raw, "big")
    if not 1 <= key < N:
        raise SigningError("private key is outside the secp256k1 range")
    return key
