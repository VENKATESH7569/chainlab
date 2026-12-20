"""Adding a chain is a config change, not a Python change.

The EVM family is one adapter: Polygon, Arbitrum, Base, Optimism and your own
fork differ in a chain id, a symbol, a finality depth and an endpoint. These
tests hold that line: a chain declared only in JSON gets an adapter, and its
name appears nowhere in the package.
"""

from __future__ import annotations

import json
import pathlib

import pytest

from chainlab.adapters import BitcoinAdapter, EvmAdapter, create_adapter
from chainlab.api.server import ApiApp
from chainlab.chains import CHAIN_SPECS, ChainSpec, merge_specs
from chainlab.config import Config, load_config
from chainlab.errors import ConfigError
from tests.support import FakeAdapter

ROOT = pathlib.Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "chains.evm.json"

#: A name that must not appear anywhere in the source tree.
NEW_KEY = "zkevm-demo"


def write_config(tmp_path: pathlib.Path, payload: dict) -> pathlib.Path:
    path = tmp_path / "chainlab.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_a_chain_declared_in_json_gets_an_adapter(tmp_path: pathlib.Path) -> None:
    config_path = write_config(
        tmp_path,
        {
            "chains": {NEW_KEY: {"endpoint": "http://127.0.0.1:8547"}},
            "chain_specs": [
                {
                    "key": NEW_KEY,
                    "kind": "evm",
                    "name": "zkEVM Demo",
                    "symbol": "ZK",
                    "network": "mainnet",
                    "default_endpoint": "http://127.0.0.1:8547",
                    "decimals": 18,
                    "chain_id": 1101,
                    "finality_depth": 64,
                }
            ],
        },
    )
    config = load_config(config_path)
    spec = config.spec(NEW_KEY)
    assert spec.kind == "evm"
    assert spec.chain_id == 1101
    assert spec.finality_depth == 64
    assert config.chain(NEW_KEY).endpoint == "http://127.0.0.1:8547"

    adapter = create_adapter(NEW_KEY, config.chain(NEW_KEY), config.specs)
    assert isinstance(adapter, EvmAdapter)
    assert adapter.spec.key == NEW_KEY
    assert adapter.finality_depth == 64


def test_nothing_in_the_package_names_the_new_chain() -> None:
    offenders = [
        str(path.relative_to(ROOT))
        for path in (ROOT / "src").rglob("*.py")
        if NEW_KEY in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


def test_the_api_lists_a_chain_it_was_configured_with(tmp_path: pathlib.Path) -> None:
    config_path = write_config(
        tmp_path,
        {
            "chain_specs": [
                {
                    "key": NEW_KEY,
                    "kind": "evm",
                    "name": "zkEVM Demo",
                    "symbol": "ZK",
                    "network": "mainnet",
                    "default_endpoint": "http://127.0.0.1:8547",
                    "decimals": 18,
                    "chain_id": 1101,
                }
            ]
        },
    )
    config = load_config(config_path)
    # The fake adapter needs a built-in chain name for its own spec; the app
    # reads the chain list and its metadata from the config, which is the
    # thing under test here.
    adapters = {key: FakeAdapter(chain="ethereum") for key in config.specs}
    app = ApiApp(config, adapters=adapters)
    status, payload = app.handle("GET", "/api/chains")
    assert status == 200
    assert NEW_KEY in {entry["chain"] for entry in payload["chains"]}
    entry = next(item for item in payload["chains"] if item["chain"] == NEW_KEY)
    assert entry["kind"] == "evm" and entry["symbol"] == "ZK"


def test_a_config_entry_can_override_a_builtin(tmp_path: pathlib.Path) -> None:
    config = load_config(
        write_config(
            tmp_path,
            {
                "chains": {"ethereum": {"endpoint": "http://127.0.0.1:9555"}},
                "chain_specs": [
                    {
                        "key": "ethereum",
                        "kind": "evm",
                        "name": "Ethereum",
                        "symbol": "ETH",
                        "network": "devnet",
                        "default_endpoint": "http://127.0.0.1:9555",
                        "decimals": 18,
                        "chain_id": 31337,
                    }
                ],
            },
        )
    )
    assert config.spec("ethereum").default_endpoint == "http://127.0.0.1:9555"
    assert config.chain("ethereum").endpoint == "http://127.0.0.1:9555"


@pytest.mark.parametrize(
    "entry",
    [
        {"kind": "evm"},  # nothing else
        {
            "key": "x",
            "kind": "cardano",
            "name": "X",
            "symbol": "X",
            "network": "test",
            "default_endpoint": "http://127.0.0.1:1",
            "decimals": 6,
        },
        {
            "key": "x",
            "kind": "evm",
            "name": "X",
            "symbol": "X",
            "network": "test",
            "default_endpoint": "http://127.0.0.1:1",
            "decimals": 18,
            "chain_id": "not a number",
        },
    ],
)
def test_a_bad_chain_entry_is_refused(entry: dict) -> None:
    with pytest.raises(ConfigError):
        ChainSpec.from_mapping(entry)


def test_the_shipped_example_config_resolves_every_chain() -> None:
    config = load_config(EXAMPLE)
    expected = {
        "polygon": 137,
        "arbitrum": 42161,
        "base": 8453,
        "optimism": 10,
    }
    for key, chain_id in expected.items():
        spec = config.spec(key)
        assert spec.chain_id == chain_id, key
        adapter = create_adapter(key, config.chain(key), config.specs)
        assert isinstance(adapter, EvmAdapter), key
        assert adapter.finality_depth == spec.finality_depth


def test_a_bitcoin_family_chain_is_also_configuration(tmp_path: pathlib.Path) -> None:
    config = load_config(
        write_config(
            tmp_path,
            {
                "chain_specs": [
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
                        "notes": "litecoind regtest, same adapter as bitcoind",
                    }
                ]
            },
        )
    )
    adapter = create_adapter("litecoin-regtest", config.chain("litecoin-regtest"), config.specs)
    assert isinstance(adapter, BitcoinAdapter)
    assert adapter.spec.symbol == "LTC"


def test_merging_keeps_the_builtins() -> None:
    specs = merge_specs(CHAIN_SPECS, [])
    assert set(specs) == set(CHAIN_SPECS)
    assert specs["ethereum"].chain_id == 31337


def test_config_specs_default_to_the_builtins() -> None:
    config = Config(chains={})
    assert set(config.specs) == set(CHAIN_SPECS)
    with pytest.raises(ConfigError):
        config.spec("no-such-chain")
