"""`chainlab selftest`: every published vector, checked offline.

This is the command to run when you want to know whether the crypto and the
transaction encoders in this package are correct on your machine, without a
node, without Docker and without a network. Each check names the specification
its expected value comes from.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from chainlab.crypto import base58, bech32, ed25519, rlp, secp256k1
from chainlab.crypto.keccak import keccak_256
from chainlab.crypto.ripemd160 import ripemd160
from chainlab.tx import btc_tx, sol_tx
from chainlab.tx.evm_tx import LegacyTransaction, address_to_bytes


@dataclass(frozen=True)
class CheckResult:
    name: str
    source: str
    ok: bool
    detail: str


BIP143_UNSIGNED = (
    "0100000002fff7f7881a8099afa6940d42d1e7f6362bec38171ea3edf433541db4e4ad969f00000000"
    "00eeffffffef51e1b804cc89d182d279655c3aa89e815b1b309fe287d9b2b55d57b90ec68a01000000"
    "00ffffffff02202cb206000000001976a9148280b37df378db99f66f85c95a783a76ac7a6d5988ac90"
    "93510d000000001976a9143bde42dbee7e4dbe6a21b2d50ce2f0167faa815988ac11000000"
)
BIP143_SIGNED = (
    "01000000000102fff7f7881a8099afa6940d42d1e7f6362bec38171ea3edf433541db4e4ad969f0000"
    "0000494830450221008b9d1dc26ba6a9cb62127b02742fa9d754cd3bebf337f7a55d114c8e5cdd30be02"
    "2040529b194ba3f9281a99f2b1c0a19c0489bc22ede944ccf4ecbab4cc618ef3ed01eeffffffef51e1b8"
    "04cc89d182d279655c3aa89e815b1b309fe287d9b2b55d57b90ec68a0100000000ffffffff02202cb206"
    "000000001976a9148280b37df378db99f66f85c95a783a76ac7a6d5988ac9093510d000000001976a914"
    "3bde42dbee7e4dbe6a21b2d50ce2f0167faa815988ac000247304402203609e17b84f6a7d30c80bfa610"
    "b5b4542f32a8a0d5447a12fb1366d7f01cc44a0220573a954c4518331561406f90300e8f3358f51928d4"
    "3c212a8caed02de67eebee0121025476c2e83188368da1ff3e292e7acafcdb3566bb0ad253f62fc70f07"
    "aeee635711000000"
)
EIP155_SIGNED = (
    "f86c098504a817c800825208943535353535353535353535353535353535353535880de0b6b3a7640000"
    "8025a028ef61340bd939bc2195fe537567866003e1a15d3c71ff63e1590620aa636276a067cbe9d8997f"
    "761aecb703304b3800ccf555c9f3dc64214b297fb1966a3b6d83"
)
SOLANA_MESSAGE = (
    "0100010303a107bff3ce10be1d70dd18e74bc09967e4d6309ba50d5f1ddc8664125531b8222222222222222222222222"
    "222222222222222222222222222222222222222200000000000000000000000000000000000000000000000000000000"
    "00000000111111111111111111111111111111111111111111111111111111111111111101020200010c020000004042"
    "0f0000000000"
)
SOLANA_TRANSACTION = (
    "01ea8e8c2a62e68698425c010203d2e96715ea525f002fe2d800794ed383d5a7d8b14ad822392267b3f9bd55a507dba1"
    "8483d248dc1320c71a419087e38e1733060100010303a107bff3ce10be1d70dd18e74bc09967e4d6309ba50d5f1ddc86"
    "64125531b822222222222222222222222222222222222222222222222222222222222222220000000000000000000000"
    "000000000000000000000000000000000000000000111111111111111111111111111111111111111111111111111111"
    "111111111101020200010c0200000040420f0000000000"
)


def _check_keccak() -> CheckResult:
    got = keccak_256(b"").hex()
    expected = "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    return CheckResult("keccak-256 of empty input", "Keccak reference vectors", got == expected, got)


def _check_keccak_abc() -> CheckResult:
    got = keccak_256(b"abc").hex()
    expected = "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45"
    return CheckResult("keccak-256 of 'abc'", "Keccak reference vectors", got == expected, got)


def _check_ripemd160() -> CheckResult:
    got = ripemd160(b"abc").hex()
    expected = "8eb208f7e05d987a9b044a8e98c6b087f15a0bfc"
    return CheckResult("ripemd160 of 'abc'", "RIPEMD-160 specification", got == expected, got)


def _check_address_from_one() -> CheckResult:
    key = secp256k1.parse_private_key("01".zfill(64))
    address = secp256k1.to_checksum_address(
        secp256k1.public_key_to_address(secp256k1.private_key_to_public(key))
    )
    expected = "0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf"
    return CheckResult(
        "address of private key 1", "well-known secp256k1 vector", address == expected, address
    )


def _check_eip155() -> CheckResult:
    key = int("46" * 32, 16)
    tx = LegacyTransaction(
        nonce=9,
        gas_price=20 * 10**9,
        gas=21000,
        to=address_to_bytes("0x3535353535353535353535353535353535353535"),
        value=10**18,
        chain_id=1,
    )
    got = tx.sign(key).hex()
    return CheckResult(
        "EIP-155 signed transaction", "EIP-155 specification", got == EIP155_SIGNED, got[:32] + "…"
    )


def _check_eip55() -> CheckResult:
    good = "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed"
    try:
        validated = secp256k1.validate_address(good)
        ok = validated == good
        detail = validated
    except Exception as exc:  # noqa: BLE001 - the report should say what happened
        ok = False
        detail = str(exc)
    return CheckResult("EIP-55 checksum address", "EIP-55 test vectors", ok, detail)


def _check_eip55_rejects() -> CheckResult:
    bad = "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAeD"
    try:
        secp256k1.validate_address(bad)
    except Exception:
        return CheckResult("EIP-55 rejects a bad checksum", "EIP-55 test vectors", True, "refused")
    return CheckResult(
        "EIP-55 rejects a bad checksum", "EIP-55 test vectors", False, "accepted a bad address"
    )


def _check_bip143() -> CheckResult:
    tx = btc_tx.BitcoinTransaction.deserialize(bytes.fromhex(BIP143_UNSIGNED))
    key_a = secp256k1.parse_private_key("bbc27228ddcb9209d7fd6f36b02f7dfa6252af40bb2f1cbc7a557da8027ff866")
    key_b = secp256k1.parse_private_key("619c335025c7f4012e556c2a58b2506e30b8511b53ade95ea316fd8c3286feb9")
    public_a = secp256k1.private_key_to_public(key_a, compressed=True)
    digest = btc_tx.legacy_sighash(tx, 0, btc_tx.p2pk_script(public_a))
    signature = secp256k1.sign(key_a, digest)
    tx.inputs[0].script_sig = btc_tx.push_data(btc_tx.der_encode(signature.r, signature.s) + b"\x01")
    tx = btc_tx.sign_p2wpkh(tx, 1, key_b, 600_000_000)
    got = tx.serialize().hex()
    return CheckResult(
        "BIP143 signed P2WPKH transaction",
        "BIP143 test vector",
        got == BIP143_SIGNED,
        got[:32] + "…",
    )


def _check_ed25519() -> CheckResult:
    seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    expected = (
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39"
        "701cf9b46bd25bf5f0595bbe24655141438e7a100b"
    )
    got = ed25519.sign(seed, b"").hex()
    return CheckResult("Ed25519 signature", "RFC 8032 section 7.1", got == expected, got[:32] + "…")


def _check_bech32() -> CheckResult:
    got = bech32.encode_segwit("bc", 0, bytes.fromhex("751e76e8199196d454941c45d1b3a323f1433bd6"))
    expected = "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"
    return CheckResult("segwit v0 address", "BIP-173 test vectors", got == expected, got)


def _check_bech32m() -> CheckResult:
    address = bech32.encode_segwit(
        "bc", 1, bytes.fromhex("79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")
    )
    hrp, version, program = bech32.decode_segwit(address)
    ok = hrp == "bc" and version == 1 and program.hex().startswith("79be667e")
    return CheckResult("segwit v1 (bech32m) round trip", "BIP-350", ok, address)


def _check_base58() -> CheckResult:
    got = base58.encode_check(bytes.fromhex("00010966776006953D5567439E5E39F86A0D273BEE"))
    expected = "16UwLL9Risc3QfPqBUvKofHmBQ7wMtjvM"
    return CheckResult("base58check address", "Bitcoin wiki test vector", got == expected, got)


def _check_rlp() -> CheckResult:
    got = rlp.encode([b"cat", b"dog"]).hex()
    expected = "c88363617483646f67"
    return CheckResult("RLP list encoding", "Ethereum RLP examples", got == expected, got)


def _check_solana_message() -> CheckResult:
    seed = bytes(range(32))
    destination = bytes.fromhex("22" * 32)
    blockhash = bytes.fromhex("11" * 32)
    instruction = sol_tx.transfer_instruction(ed25519.public_key(seed), destination, 1_000_000)
    message = sol_tx.compile_message(ed25519.public_key(seed), [instruction], blockhash)
    got = message.serialize().hex()
    return CheckResult(
        "Solana transfer message",
        "cross-checked against solders",
        got == SOLANA_MESSAGE,
        got[:32] + "…",
    )


def _check_solana_transaction() -> CheckResult:
    seed = bytes(range(32))
    destination = bytes.fromhex("22" * 32)
    blockhash = bytes.fromhex("11" * 32)
    instruction = sol_tx.transfer_instruction(ed25519.public_key(seed), destination, 1_000_000)
    message = sol_tx.compile_message(ed25519.public_key(seed), [instruction], blockhash)
    got = sol_tx.sign_message(message, [seed]).serialize().hex()
    return CheckResult(
        "Solana signed transaction",
        "cross-checked against solders",
        got == SOLANA_TRANSACTION,
        got[:32] + "…",
    )


def _check_units() -> CheckResult:
    from chainlab.units import format_units, parse_units

    ok = (
        format_units(1_500_000_000_000_000_000, 18) == "1.5"
        and parse_units("1.5", 18) == 1_500_000_000_000_000_000
    )
    return CheckResult("unit formatting is exact", "internal", ok, format_units(1, 18))


CHECKS: tuple[Callable[[], CheckResult], ...] = (
    _check_keccak,
    _check_keccak_abc,
    _check_ripemd160,
    _check_address_from_one,
    _check_eip55,
    _check_eip55_rejects,
    _check_eip155,
    _check_bip143,
    _check_ed25519,
    _check_bech32,
    _check_bech32m,
    _check_base58,
    _check_rlp,
    _check_solana_message,
    _check_solana_transaction,
    _check_units,
)


def run_selftest() -> list[CheckResult]:
    results = []
    for check in CHECKS:
        try:
            results.append(check())
        except Exception as exc:  # noqa: BLE001 - a failing check must not stop the rest
            results.append(CheckResult(check.__name__, "internal", False, f"{type(exc).__name__}: {exc}"))
    return results
