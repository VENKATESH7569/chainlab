"""The Bitcoin adapter against responses recorded from a real bitcoind regtest."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from chainlab.adapters.bitcoin import BitcoinAdapter
from chainlab.chains import get_chain_spec
from chainlab.errors import CapabilityError, ValidationError
from tests.support import RecordedClient

FIXTURE = Path(__file__).parent / "fixtures" / "bitcoin" / "regtest.json"


@pytest.fixture(scope="module")
def payload() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture
def adapter(payload: dict) -> BitcoinAdapter:
    return BitcoinAdapter(get_chain_spec("bitcoin"), RecordedClient(payload), network="regtest")


def scanned_address(payload: dict) -> str:
    for call in payload["calls"]:
        if call["method"] == "scantxoutset":
            descriptor = call["params"][1][0]
            return descriptor[len("addr(") : -1]
    raise AssertionError("the fixture has no scantxoutset call")


def first_transaction(payload: dict) -> dict:
    for call in payload["calls"]:
        if call["method"] == "getrawtransaction":
            return call["result"]
    raise AssertionError("the fixture has no getrawtransaction call")


def test_status(adapter: BitcoinAdapter) -> None:
    status = adapter.status()
    assert status["network"] == "regtest"
    assert status["height"] >= 100
    assert status["verification_progress"] == 1


def test_block(adapter: BitcoinAdapter) -> None:
    height = adapter.get_block_height()
    block = adapter.get_block(height)
    assert block.height == height
    assert block.tx_count >= 1


def test_transaction(adapter: BitcoinAdapter, payload: dict) -> None:
    recorded = first_transaction(payload)
    transaction = adapter.get_transaction(recorded["txid"])
    assert transaction.txid == recorded["txid"]
    assert transaction.block_height is not None
    assert transaction.value > 0
    assert transaction.status == "confirmed"


def test_balance_comes_from_scantxoutset(adapter: BitcoinAdapter, payload: dict) -> None:
    balance = adapter.get_balance(scanned_address(payload))
    assert balance.amount > 0
    assert "scantxoutset" in balance.note
    assert balance.height is not None


def test_utxos(adapter: BitcoinAdapter, payload: dict) -> None:
    utxos = adapter.get_utxos(scanned_address(payload))
    assert utxos
    assert all(item["value"] > 0 for item in utxos)


def test_script_read(adapter: BitcoinAdapter, payload: dict) -> None:
    result = adapter.call_readonly(scanned_address(payload))
    assert result.decoded["type"] == "p2wpkh"  # type: ignore[index]
    assert result.decoded["asm"][0] == "OP_0"  # type: ignore[index]


def test_script_read_of_raw_hex(adapter: BitcoinAdapter) -> None:
    result = adapter.call_readonly("76a914" + "11" * 20 + "88ac")
    assert result.decoded["type"] == "p2pkh"  # type: ignore[index]


def test_block_bundle(adapter: BitcoinAdapter) -> None:
    height = adapter.get_block_height()
    bundle = adapter.block_bundle(height)
    assert bundle.block.height == height
    assert bundle.transactions
    first = bundle.transactions[0]
    assert first.txid
    assert first.outputs


def test_history_points_at_the_indexer(adapter: BitcoinAdapter) -> None:
    with pytest.raises(CapabilityError):
        adapter.get_history("bcrt1ql3e9pgs3mmwuwrh95fecme0s0qtn2880hlwwpw")


def test_bad_address_is_refused(adapter: BitcoinAdapter) -> None:
    with pytest.raises(ValidationError):
        adapter.get_balance("bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4")


def test_capabilities_say_scripts_not_contracts(adapter: BitcoinAdapter) -> None:
    assert "No general smart contracts" in adapter.capabilities()["contracts"]


def test_network_property(adapter: BitcoinAdapter) -> None:
    assert adapter.network == "regtest"
