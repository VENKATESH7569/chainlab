"""Development keys.

chainlab generates keys so a devnet has something to sign with. These keys are
for local development and are worthless by construction; the module says so in
every place a key can come out, and the CLI prints the warning too.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass

from chainlab.crypto import base58, bech32, ed25519, secp256k1
from chainlab.crypto.ripemd160 import ripemd160
from chainlab.errors import SigningError

DEV_KEY_WARNING = (
    "development key: fine for a local devnet, never send real funds to it, "
    "and never use it on a network where the funds matter"
)


def hash160(data: bytes) -> bytes:
    return ripemd160(hashlib.sha256(data).digest())


@dataclass(frozen=True)
class DevKey:
    kind: str
    secret: bytes
    public: bytes
    address: str

    @property
    def warning(self) -> str:
        return DEV_KEY_WARNING

    def as_dict(self, *, include_secret: bool = True) -> dict[str, str]:
        payload = {"kind": self.kind, "address": self.address, "warning": DEV_KEY_WARNING}
        payload["public"] = self.public.hex()
        if include_secret:
            payload["secret"] = self.secret.hex()
        return payload


def generate(kind: str, *, network: str = "regtest") -> DevKey:
    """Generate a fresh key for *kind* ("evm", "bitcoin" or "solana")."""
    if kind == "solana":
        secret = os.urandom(32)
        public = ed25519.public_key(secret)
        return DevKey(kind=kind, secret=secret, public=public, address=base58.encode(public))
    if kind in {"evm", "bitcoin"}:
        while True:
            candidate = int.from_bytes(os.urandom(32), "big")
            if 1 <= candidate < secp256k1.N:
                break
        return from_private_key(kind, candidate, network=network)
    raise SigningError(f"unknown key kind {kind!r}; expected evm, bitcoin or solana")


def from_private_key(kind: str, private_key: int, *, network: str = "regtest") -> DevKey:
    if kind == "evm":
        public = secp256k1.private_key_to_public(private_key)
        address = secp256k1.to_checksum_address(secp256k1.public_key_to_address(public))
        return DevKey(kind=kind, secret=private_key.to_bytes(32, "big"), public=public, address=address)
    if kind == "bitcoin":
        public = secp256k1.private_key_to_public(private_key, compressed=True)
        hrp = {"mainnet": "bc", "testnet": "tb", "regtest": "bcrt"}.get(network, "bcrt")
        address = bech32.encode_segwit(hrp, 0, hash160(public))
        return DevKey(kind=kind, secret=private_key.to_bytes(32, "big"), public=public, address=address)
    raise SigningError(f"private keys for {kind!r} are not secp256k1 keys")


def from_secret(kind: str, secret: bytes | str, *, network: str = "regtest") -> DevKey:
    if isinstance(secret, str):
        text = secret.strip()
        if text.lower().startswith("0x"):
            text = text[2:]
        try:
            raw = bytes.fromhex(text)
        except ValueError:
            raise SigningError("secret is not hex") from None
    else:
        raw = secret
    if kind == "solana":
        if len(raw) == 64:
            raw = raw[:32]
        if len(raw) != 32:
            raise SigningError("a Solana seed is 32 bytes")
        return DevKey(
            kind=kind,
            secret=raw,
            public=ed25519.public_key(raw),
            address=base58.encode(ed25519.public_key(raw)),
        )
    return from_private_key(kind, secp256k1.parse_private_key(raw), network=network)


def bitcoin_address_from_public(public: bytes, *, network: str = "regtest") -> str:
    hrp = {"mainnet": "bc", "testnet": "tb", "regtest": "bcrt"}.get(network, "bcrt")
    return bech32.encode_segwit(hrp, 0, hash160(public))


WIF_VERSIONS = {"mainnet": 0x80, "testnet": 0xEF, "regtest": 0xEF}


def wif_encode(private_key: int, *, network: str = "regtest", compressed: bool = True) -> str:
    """Wallet Import Format, which Bitcoin Core accepts in importdescriptors."""
    version = WIF_VERSIONS.get(network, 0xEF)
    payload = bytes([version]) + private_key.to_bytes(32, "big") + (b"\x01" if compressed else b"")
    return base58.encode_check(payload)


def wif_decode(text: str, *, network: str = "regtest") -> tuple[int, bool]:
    payload = base58.decode_check(text)
    if len(payload) not in (33, 34):
        raise SigningError("a WIF key is 33 or 34 bytes")
    version = payload[0]
    if version != WIF_VERSIONS.get(network, 0xEF):
        raise SigningError(f"WIF version {version} does not match network {network}")
    compressed = len(payload) == 34
    if compressed and payload[-1] != 0x01:
        raise SigningError("WIF compression flag is malformed")
    return int.from_bytes(payload[1:33], "big"), compressed


__all__ = [
    "DEV_KEY_WARNING",
    "DevKey",
    "bitcoin_address_from_public",
    "generate",
    "from_private_key",
    "from_secret",
    "hash160",
    "wif_decode",
    "wif_encode",
]
