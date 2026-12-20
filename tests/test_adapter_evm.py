"""The EVM adapter against responses recorded from a real anvil devnet."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from chainlab.adapters.evm import EvmAdapter
from chainlab.chains import get_chain_spec
from chainlab.errors import CapabilityError, ValidationError
from chainlab.units import format_units
from tests.support import RecordedClient

FIXTURE = Path(__file__).parent / "fixtures" / "ethereum" / "devnet.json"
PAYER = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"


@pytest.fixture(scope="module")
def payload() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture
def adapter(payload: dict) -> EvmAdapter:
    return EvmAdapter(get_chain_spec("ethereum"), RecordedClient(payload))


def full_blocks(payload: dict) -> list[dict]:
    return [
        call["result"]
        for call in payload["calls"]
        if call["method"] == "eth_getBlockByNumber" and call["params"][1] is True
    ]


def contract_address() -> str:
    return (FIXTURE.parent / "address.txt").read_text(encoding="utf-8").strip()


def test_status_reports_the_devnet_chain_id(adapter: EvmAdapter) -> None:
    status = adapter.status()
    assert status["chain_id"] == 31337
    assert status["chain_id_matches"] is True
    assert status["height"] >= 0


def test_block(adapter: EvmAdapter, payload: dict) -> None:
    block = full_blocks(payload)[-1]
    height = int(block["number"], 16)
    parsed = adapter.get_block(height)
    assert parsed.height == height
    assert parsed.hash == block["hash"]
    assert parsed.tx_count == len(block["transactions"])


def test_balance(adapter: EvmAdapter) -> None:
    # anvil funds this account with 10000 ETH; the recording was taken after a
    # deployment and a call, so the balance is 10000 minus gas.
    balance = adapter.get_balance(PAYER)
    assert 9_999 * 10**18 < balance.amount < 10_000 * 10**18
    assert balance.note.endswith("ETH")


def test_transaction_includes_status_and_fee(adapter: EvmAdapter, payload: dict) -> None:
    block = full_blocks(payload)[-1]
    txid = block["transactions"][0]["hash"]
    transaction = adapter.get_transaction(txid)
    assert transaction.txid == txid
    assert transaction.status in {"confirmed", "failed"}
    assert transaction.fee is not None
    assert transaction.from_address == PAYER


def test_contract_code_is_present(adapter: EvmAdapter) -> None:
    code = adapter.get_code(contract_address())
    assert code.startswith("0x") and len(code) > 2


def test_read_only_call_returns_the_counter(adapter: EvmAdapter) -> None:
    from chainlab.contracts.evm import decode, encode_call

    result = adapter.call_readonly(contract_address(), encode_call("count()"))
    assert decode(["uint256"], result.output) == [6]


def test_logs_from_the_contract(adapter: EvmAdapter) -> None:
    logs = adapter.get_logs(address=contract_address())
    assert logs
    assert logs[0].txid.startswith("0x")
    assert len(logs[0].topics) >= 1


def test_block_bundle_carries_receipts(adapter: EvmAdapter, payload: dict) -> None:
    block = full_blocks(payload)[-1]
    height = int(block["number"], 16)
    bundle = adapter.block_bundle(height)
    assert bundle.block.height == height
    assert len(bundle.transactions) == len(block["transactions"])
    for transaction in bundle.transactions:
        assert transaction.status in {"confirmed", "failed"}
        assert transaction.block_height == height


def test_history_points_at_the_indexer(adapter: EvmAdapter) -> None:
    with pytest.raises(CapabilityError) as error:
        adapter.get_history(PAYER)
    assert "indexer" in str(error.value)


def test_bad_address_is_refused(adapter: EvmAdapter) -> None:
    with pytest.raises(ValidationError):
        adapter.get_balance("0x1234")


def test_unknown_block_is_reported(adapter: EvmAdapter) -> None:
    from chainlab.errors import RpcError

    with pytest.raises((ValidationError, RpcError)):
        adapter.get_block(999999)


def test_capabilities_name_the_limits(adapter: EvmAdapter) -> None:
    capabilities = adapter.capabilities()
    assert "no address index" in capabilities["history"]
    assert capabilities["broadcast"].startswith("node")


def test_units_formatting_is_exact(adapter: EvmAdapter) -> None:
    balance = adapter.get_balance(PAYER)
    assert format_units(balance.amount, 18) == balance.note.split(" ")[0]
