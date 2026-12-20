"""Amount formatting and development keys."""

from __future__ import annotations

import pytest

from chainlab.crypto import keys as devkeys
from chainlab.crypto.secp256k1 import parse_private_key
from chainlab.errors import SigningError, ValidationError
from chainlab.units import format_units, gwei_to_wei, parse_units


def test_format_units_exact() -> None:
    assert format_units(1, 18) == "0.000000000000000001"
    assert format_units(10**18, 18) == "1"
    assert format_units(1_500_000_000_000_000_000, 18) == "1.5"
    assert format_units(0, 8) == "0"
    assert format_units(-1_000_000_000, 9) == "-1"


def test_parse_units_exact() -> None:
    assert parse_units("1.5", 18) == 1_500_000_000_000_000_000
    assert parse_units("0.00000001", 8) == 1
    assert gwei_to_wei("1.5") == 1_500_000_000


def test_parse_units_refuses_excess_precision() -> None:
    with pytest.raises(ValidationError):
        parse_units("0.0000000000000000001", 18)


def test_parse_units_refuses_nonsense() -> None:
    with pytest.raises(ValidationError):
        parse_units("one", 18)


def test_format_refuses_non_integer() -> None:
    with pytest.raises(ValidationError):
        format_units(1.5, 18)  # type: ignore[arg-type]


def test_generate_each_kind() -> None:
    for kind in ("evm", "bitcoin", "solana"):
        key = devkeys.generate(kind)
        assert key.kind == kind
        assert key.address
        assert key.warning == devkeys.DEV_KEY_WARNING
        assert key.as_dict()["secret"]


def test_generated_evm_key_address_matches_its_public_key() -> None:
    key = devkeys.generate("evm")
    public = devkeys.secp256k1.private_key_to_public(int.from_bytes(key.secret, "big"))
    assert key.public == public


def test_deterministic_from_secret() -> None:
    first = devkeys.from_secret("bitcoin", "11" * 32)
    second = devkeys.from_secret("bitcoin", "11" * 32)
    assert first.address == second.address
    assert first.address.startswith("bcrt1q")


def test_mainnet_bitcoin_address_prefix() -> None:
    key = devkeys.from_secret("bitcoin", "11" * 32, network="mainnet")
    assert key.address.startswith("bc1q")


def test_wif_round_trip() -> None:
    secret = parse_private_key("11" * 32)
    wif = devkeys.wif_encode(secret)
    decoded, compressed = devkeys.wif_decode(wif)
    assert decoded == secret
    assert compressed


def test_wif_network_is_checked() -> None:
    wif = devkeys.wif_encode(parse_private_key("11" * 32), network="mainnet")
    with pytest.raises(SigningError):
        devkeys.wif_decode(wif, network="regtest")


def test_bad_secret_is_refused() -> None:
    with pytest.raises(SigningError):
        devkeys.from_secret("evm", "zz")
    with pytest.raises(SigningError):
        devkeys.from_secret("solana", "11")


def test_unknown_kind_is_refused() -> None:
    with pytest.raises(SigningError):
        devkeys.generate("dogecoin")
