"""Every primitive against the vectors its specification publishes."""

from __future__ import annotations

import pytest

from chainlab.crypto import base58, bech32, ed25519, rlp, secp256k1
from chainlab.crypto.keccak import keccak_256
from chainlab.crypto.ripemd160 import ripemd160
from chainlab.errors import ValidationError


def test_keccak_empty() -> None:
    assert keccak_256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"


def test_keccak_abc() -> None:
    assert keccak_256(b"abc").hex() == "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45"


def test_keccak_longer_than_one_block() -> None:
    digest = keccak_256(b"a" * 200)
    assert len(digest) == 32
    assert digest != keccak_256(b"a" * 199)


def test_ripemd160_vectors() -> None:
    assert ripemd160(b"").hex() == "9c1185a5c5e9fc54612808977ee8f548b2258d31"
    assert ripemd160(b"abc").hex() == "8eb208f7e05d987a9b044a8e98c6b087f15a0bfc"
    assert ripemd160(b"message digest").hex() == "5d0689ef49d2fae572b881b123a85ffa21595f36"


def test_secp256k1_public_key_of_one() -> None:
    key = secp256k1.parse_private_key("01".zfill(64))
    assert secp256k1.private_key_to_public(key, compressed=True).hex() == (
        "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"
    )


def test_secp256k1_address_of_one() -> None:
    key = secp256k1.parse_private_key("01".zfill(64))
    address = secp256k1.public_key_to_address(secp256k1.private_key_to_public(key))
    assert secp256k1.to_checksum_address(address) == "0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf"


def test_sign_and_verify_round_trip() -> None:
    key = secp256k1.parse_private_key("11" * 32)
    digest = keccak_256(b"chainlab")
    signature = secp256k1.sign(key, digest)
    assert secp256k1.verify(secp256k1.point_mul(key), digest, signature.r, signature.s)


def test_signature_is_deterministic() -> None:
    key = secp256k1.parse_private_key("22" * 32)
    digest = keccak_256(b"same message")
    assert secp256k1.sign(key, digest) == secp256k1.sign(key, digest)


def test_signature_recovers_the_signer() -> None:
    key = secp256k1.parse_private_key("33" * 32)
    digest = keccak_256(b"recover me")
    signature = secp256k1.sign(key, digest)
    recovered = secp256k1.recover(digest, signature.r, signature.s, signature.recovery_id)
    assert recovered == secp256k1.point_mul(key)


def test_verify_rejects_a_changed_digest() -> None:
    key = secp256k1.parse_private_key("44" * 32)
    digest = keccak_256(b"original")
    signature = secp256k1.sign(key, digest)
    assert not secp256k1.verify(secp256k1.point_mul(key), keccak_256(b"tampered"), signature.r, signature.s)


def test_signature_is_low_s() -> None:
    key = secp256k1.parse_private_key("55" * 32)
    signature = secp256k1.sign(key, keccak_256(b"low s"))
    assert signature.s <= secp256k1.N // 2


def test_eip55_vectors() -> None:
    for address in (
        "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed",
        "0xfB6916095ca1df60bB79Ce92cE3Ea74c37c5d359",
        "0xdbF03B407c01E7cD3CBea99509d93f8DDDC8C6FB",
        "0xD1220A0cf47c7B9Be7A2E6BA89F429762e7b9aDb",
    ):
        assert secp256k1.validate_address(address) == address


def test_eip55_rejects_bad_checksum() -> None:
    with pytest.raises(ValidationError):
        secp256k1.validate_address("0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAeD")


def test_eip55_accepts_all_lowercase() -> None:
    assert secp256k1.validate_address("0x5aaeb6053f3e94c9b9a09f33669435e7ef1beaed") == (
        "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed"
    )


def test_eip55_rejects_wrong_length() -> None:
    with pytest.raises(ValidationError):
        secp256k1.validate_address("0x1234")


def test_ed25519_rfc8032_vectors() -> None:
    vectors = [
        (
            "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
            b"",
            "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
            "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b",
        ),
        (
            "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
            b"\x72",
            "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
            "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
        ),
    ]
    for seed_hex, message, public_hex, signature_hex in vectors:
        seed = bytes.fromhex(seed_hex)
        assert ed25519.public_key(seed).hex() == public_hex
        signature = ed25519.sign(seed, message)
        assert signature.hex() == signature_hex
        assert ed25519.verify(bytes.fromhex(public_hex), message, signature)


def test_ed25519_rejects_tampering() -> None:
    seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    public = ed25519.public_key(seed)
    signature = ed25519.sign(seed, b"hello")
    assert not ed25519.verify(public, b"hello!", signature)
    broken = bytearray(signature)
    broken[0] ^= 0xFF
    assert not ed25519.verify(public, b"hello", bytes(broken))


def test_base58check_vector() -> None:
    payload = bytes.fromhex("00010966776006953D5567439E5E39F86A0D273BEE")
    encoded = base58.encode_check(payload)
    assert encoded == "16UwLL9Risc3QfPqBUvKofHmBQ7wMtjvM"
    assert base58.decode_check(encoded) == payload


def test_base58_rejects_foreign_characters() -> None:
    with pytest.raises(ValidationError):
        base58.decode("0OIl")


def test_base58check_rejects_bad_checksum() -> None:
    with pytest.raises(ValidationError):
        base58.decode_check("16UwLL9Risc3QfPqBUvKofHmBQ7wMtjvN")


def test_bech32_vectors() -> None:
    program = bytes.fromhex("751e76e8199196d454941c45d1b3a323f1433bd6")
    address = bech32.encode_segwit("bc", 0, program)
    assert address == "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"
    hrp, version, decoded = bech32.decode_segwit(address)
    assert (hrp, version, decoded) == ("bc", 0, program)


def test_bech32m_required_for_v1() -> None:
    program = bytes.fromhex("79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")
    address = bech32.encode_segwit("bc", 1, program)
    assert address.startswith("bc1p")
    assert bech32.decode_segwit(address)[1] == 1


def test_bech32_rejects_mixed_case() -> None:
    with pytest.raises(ValidationError):
        bech32.decode_segwit("bc1Qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4")


def test_bech32_rejects_v0_encoded_with_bech32m() -> None:
    program = bytes.fromhex("751e76e8199196d454941c45d1b3a323f1433bd6")
    wrong = bech32.encode("bc", [0] + bech32.convertbits(list(program), 8, 5), bech32m=True)
    with pytest.raises(ValidationError):
        bech32.decode_segwit(wrong)


def test_rlp_vectors() -> None:
    assert rlp.encode(b"dog").hex() == "83646f67"
    assert rlp.encode([b"cat", b"dog"]).hex() == "c88363617483646f67"
    assert rlp.encode(0).hex() == "80"
    assert rlp.encode(b"").hex() == "80"
    assert rlp.encode(15).hex() == "0f"
    assert rlp.encode(1024).hex() == "820400"


def test_rlp_round_trip() -> None:
    item = [b"cat", [b"puppy", b"coin"], 5]
    encoded = rlp.encode(item)
    decoded, consumed = rlp.decode(encoded)
    assert decoded == [b"cat", [b"puppy", b"coin"], b"\x05"]
    assert consumed == len(encoded)


def test_rlp_rejects_truncated_input() -> None:
    with pytest.raises(ValidationError):
        rlp.decode(b"\x83ca")


def test_rlp_refuses_text() -> None:
    with pytest.raises(ValidationError):
        rlp.encode("dog")
