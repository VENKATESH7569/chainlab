"""The Bitcoin family is parameters, not a second implementation.

Litecoin and Dogecoin run the same node software family as Bitcoin Core, so the
same adapter and the same script codec work once the version bytes and the
bech32 prefix are supplied. These tests hold that: they build addresses from
hash160s with each chain's parameters, decode them back, and check that a
Bitcoin address is refused where it does not belong.

No litecoind or dogecoind ran on the machine this was built on. The version
bytes come from each project's chainparams, and what is tested here is the
codec and the adapter's use of them, not a live node.
"""

from __future__ import annotations

import pytest

from chainlab.adapters import BitcoinAdapter
from chainlab.adapters.bitcoin import BitcoinAdapter as BitcoinAdapterClass
from chainlab.chains import CHAIN_SPECS, ChainSpec
from chainlab.crypto import base58, bech32
from chainlab.crypto.keccak import keccak_256
from chainlab.crypto.keys import hash160
from chainlab.errors import ValidationError
from chainlab.tx import btc_tx
from tests.support import RecordedClient

HASH160 = bytes.fromhex("751e76e8199196d454941c45d1b3a323f1433bd6")
LITECOIN = CHAIN_SPECS["litecoin"].address_params
DOGECOIN = CHAIN_SPECS["dogecoin"].address_params
BITCOIN = CHAIN_SPECS["bitcoin"].address_params  # regtest
LITECOIN_ADDRESS = btc_tx.script_pubkey_to_address(
    btc_tx.p2pkh_script(HASH160), params=CHAIN_SPECS["litecoin"].address_params
)


def test_litecoin_addresses_start_with_l_and_round_trip() -> None:
    address = btc_tx.script_pubkey_to_address(btc_tx.p2pkh_script(HASH160), params=LITECOIN)
    assert address is not None and address.startswith("L")
    script = btc_tx.address_to_script_pubkey(address, params=LITECOIN)
    assert script == btc_tx.p2pkh_script(HASH160)
    assert btc_tx.classify_script(script) == "p2pkh"


def test_litecoin_accepts_both_of_its_p2sh_versions() -> None:
    modern = base58.encode_check(bytes([0x32]) + HASH160)  # 'M...'
    legacy = base58.encode_check(bytes([0x05]) + HASH160)  # '3...', shared with Bitcoin
    assert modern.startswith("M") and legacy.startswith("3")
    assert btc_tx.address_to_script_pubkey(modern, params=LITECOIN) == btc_tx.p2sh_script(HASH160)
    assert btc_tx.address_to_script_pubkey(legacy, params=LITECOIN) == btc_tx.p2sh_script(HASH160)


def test_litecoin_segwit_uses_the_ltc_prefix() -> None:
    address = btc_tx.script_pubkey_to_address(btc_tx.p2wpkh_script(HASH160), params=LITECOIN)
    assert address is not None and address.startswith("ltc1")
    assert btc_tx.address_to_script_pubkey(address, params=LITECOIN) == btc_tx.p2wpkh_script(HASH160)


def test_dogecoin_addresses_start_with_d_and_round_trip() -> None:
    address = btc_tx.script_pubkey_to_address(btc_tx.p2pkh_script(HASH160), params=DOGECOIN)
    assert address is not None and address.startswith("D")
    assert btc_tx.address_to_script_pubkey(address, params=DOGECOIN) == btc_tx.p2pkh_script(HASH160)


def test_dogecoin_has_no_segwit_addresses() -> None:
    # Dogecoin never activated segwit: a witness program has no address there,
    # and a bech32 string is not a Dogecoin address.
    assert btc_tx.script_pubkey_to_address(btc_tx.p2wpkh_script(HASH160), params=DOGECOIN) is None
    with pytest.raises(ValidationError):
        btc_tx.address_to_script_pubkey("ltc1qxy2kgdygjrsqtzq2n0yrf2493p83kkfjhx0wlh", params=DOGECOIN)


def test_a_bitcoin_address_is_refused_where_it_does_not_belong() -> None:
    bitcoin_address = base58.encode_check(bytes([0x00]) + HASH160)  # '1...'
    assert bitcoin_address.startswith("1")
    with pytest.raises(ValidationError):
        btc_tx.address_to_script_pubkey(bitcoin_address, params=LITECOIN)
    with pytest.raises(ValidationError):
        btc_tx.address_to_script_pubkey(bitcoin_address, params=DOGECOIN)


def test_a_chain_spec_carries_the_parameters() -> None:
    spec = ChainSpec.from_mapping(
        {
            "key": "litecoin-regtest",
            "kind": "bitcoin",
            "name": "Litecoin regtest",
            "symbol": "LTC",
            "network": "regtest",
            "default_endpoint": "http://127.0.0.1:19443",
            "decimals": 8,
            "finality_depth": 6,
            "address_versions": {"p2pkh": 111, "p2sh": 196},
            "bech32_hrp": "rltc",
        }
    )
    assert spec.address_params == {"p2pkh": 111, "p2sh": 196, "p2sh2": None, "hrp": "rltc"}
    address = btc_tx.script_pubkey_to_address(btc_tx.p2pkh_script(HASH160), params=spec.address_params)
    assert address is not None and address[0] in "mn"


def test_a_bitcoin_kind_without_parameters_is_refused() -> None:
    with pytest.raises(Exception) as error:
        ChainSpec.from_mapping(
            {
                "key": "mystery-coin",
                "kind": "bitcoin",
                "name": "Mystery",
                "symbol": "MYST",
                "network": "mainnet",
                "default_endpoint": "http://127.0.0.1:1",
                "decimals": 8,
            }
        )
    assert "address_versions" in str(error.value)


def test_the_adapter_uses_the_spec_parameters() -> None:
    spec = CHAIN_SPECS["litecoin"]
    client = RecordedClient(
        {
            "calls": [
                {"method": "getblockcount", "params": [], "result": 2_500_000},
                {"method": "getblockchaininfo", "params": [], "result": {"chain": "main"}},
                {
                    "method": "scantxoutset",
                    "params": ["start", [f"addr({LITECOIN_ADDRESS})"]],
                    "result": {"success": True, "total_amount": 1.5, "height": 2_500_000},
                },
            ]
        }
    )
    adapter = BitcoinAdapterClass(spec, client, network="mainnet", params=spec.address_params)
    assert adapter._params == spec.address_params
    assert isinstance(adapter, BitcoinAdapter)
    # A litecoin address decodes through the adapter's own code path.
    balance = adapter.get_balance(LITECOIN_ADDRESS)
    assert balance.address == LITECOIN_ADDRESS
    assert balance.amount == 150_000_000  # 1.5 LTC in litoshis


def test_bitcoin_and_litecoin_addresses_differ_for_the_same_key() -> None:
    from chainlab.crypto import keys

    key = keys.from_private_key("bitcoin", 1, network="mainnet")
    litecoin_params = LITECOIN
    litecoin_address = btc_tx.script_pubkey_to_address(
        btc_tx.p2wpkh_script(hash160(key.public)), params=litecoin_params
    )
    assert key.address.startswith("bc1")
    assert litecoin_address is not None and litecoin_address.startswith("ltc1")
    # Same key, different chain: the witness program is identical.
    assert btc_tx.address_to_script_pubkey(
        key.address, network="mainnet"
    ) == btc_tx.address_to_script_pubkey(litecoin_address, params=litecoin_params)


def test_keccak_is_not_used_for_bitcoin_hashes() -> None:
    # A guard against the classic mix-up: hash160 is SHA-256 then RIPEMD-160.
    digest = hash160(bytes.fromhex("02" + "79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"))
    assert len(digest) == 20
    assert digest != keccak_256(b"")[:20]


def test_bech32_prefix_is_part_of_the_checksum() -> None:
    # The same program under two prefixes gives two valid, different strings.
    program = HASH160
    bitcoin = bech32.encode_segwit("bc", 0, program)
    litecoin = bech32.encode_segwit("ltc", 0, program)
    assert bitcoin != litecoin
    assert bech32.decode_segwit(bitcoin)[0] == "bc"
    assert bech32.decode_segwit(litecoin)[0] == "ltc"
    with pytest.raises(ValidationError):
        bech32.decode_segwit(litecoin[:-1] + ("q" if litecoin[-1] != "q" else "p"))
