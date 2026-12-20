"""The Cosmos adapter, against the documented REST shapes.

No gaiad ran on the machine this was built on, so these are recorded shapes
written from the Cosmos SDK's REST gateway documentation, not captured from a
node. That is the same standard the Solana fixtures are held to, and
docs/cosmos-cardano.md repeats it.
"""

from __future__ import annotations

import pytest

from chainlab.adapters import CosmosAdapter, create_adapter
from chainlab.chains import get_chain_spec
from chainlab.config import ChainConfig
from chainlab.errors import CapabilityError

NODE_INFO = {
    "default_node_info": {
        "protocol_version": {"p2p": "8", "block": "11", "app": "0"},
        "default_node_id": "abc123",
        "listen_addr": "tcp://0.0.0.0:26656",
        "network": "cosmoshub-4",
        "version": "0.38.0",
        "moniker": "chainlab-node",
    },
    "application_version": {"name": "gaia", "app_name": "gaiad", "version": "v18.1.0"},
}

LATEST_BLOCK = {
    "block_id": {"hash": "ABC", "part_set_header": {"total": 1, "hash": "DEF"}},
    "block": {
        "header": {
            "version": {"block": "11"},
            "chain_id": "cosmoshub-4",
            "height": "12345",
            "time": "2026-12-20T05:00:00.000000000Z",
            "app_hash": "APP_HASH_12345",
        },
        "data": {"txs": []},
    },
}

BLOCK_100 = {
    "block": {
        "header": {
            "chain_id": "cosmoshub-4",
            "height": "100",
            "time": "2026-12-19T00:00:00.000000000Z",
            "app_hash": "APP_HASH_100",
        },
        "data": {
            "txs": [
                # two base64 blobs, as the REST gateway returns them
                "CpMBChwvY29zbW9zLmJhbmsudjFiZXRhMS5Nc2dTZW5k",
                "CqIBChwvY29zbW9zLmJhbmsudjFiZXRhMS5Nc2dTZW5k",
            ]
        },
    }
}

BALANCES = {
    "balances": [
        {"denom": "uatom", "amount": "1234500"},
        {"denom": "ibc/27394FB092D2ECCD56123C74F36E4C1F926001CEADA9CA97EA622B25F41E5EB2", "amount": "9"},
    ],
    "pagination": {"next_key": None, "total": "2"},
}

TX = {
    "tx": {"body": {"messages": [{"@type": "/cosmos.bank.v1beta1.MsgSend", "from_address": "cosmos1sender"}]}},
    "tx_response": {
        "height": "100",
        "txhash": "A1B2C3",
        "codespace": "",
        "code": 0,
        "timestamp": "2026-12-19T00:00:06Z",
        "gas_used": "60000",
        "gas_wanted": "200000",
    },
}


class StubEndpoint:
    label = "recorded"


class RecordedRest:
    """Serves the shapes above by path, and records what was asked for."""

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.endpoint = StubEndpoint()

    def get(self, path: str, params: dict | None = None) -> object:
        self.asked.append(path)
        if path == "/cosmos/base/tendermint/v1beta1/node_info":
            return NODE_INFO
        if path == "/cosmos/base/tendermint/v1beta1/blocks/latest":
            return LATEST_BLOCK
        if path == "/cosmos/base/tendermint/v1beta1/blocks/100":
            return BLOCK_100
        if path.startswith("/cosmos/bank/v1beta1/balances/"):
            return BALANCES
        if path.startswith("/cosmos/tx/v1beta1/txs/"):
            return TX
        raise AssertionError(f"unexpected path {path}")

    def close(self) -> None:
        return None


@pytest.fixture
def adapter() -> CosmosAdapter:
    return CosmosAdapter(get_chain_spec("cosmos"), RecordedRest())


def test_height_comes_from_the_latest_block(adapter: CosmosAdapter) -> None:
    assert adapter.get_block_height() == 12345


def test_status_reports_the_node_and_the_network(adapter: CosmosAdapter) -> None:
    status = adapter.status()
    assert status["height"] == 12345
    assert status["network"] == "cosmoshub-4"
    assert status["moniker"] == "chainlab-node"


def test_a_block_carries_its_transaction_hashes(adapter: CosmosAdapter) -> None:
    block = adapter.get_block(100)
    assert block.height == 100
    assert block.tx_count == 2
    assert all(len(txid) == 64 for txid in block.txids)


def test_balance_is_the_chain_denom_only(adapter: CosmosAdapter) -> None:
    balance = adapter.get_balance("cosmos1someone")
    assert balance.amount == 1_234_500  # uatom, not the ibc denom alongside it
    assert "1.2345 ATOM" in balance.note
    assert "uatom" in balance.note


def test_a_transaction_reports_its_height_and_status(adapter: CosmosAdapter) -> None:
    transaction = adapter.get_transaction("A1B2C3")
    assert transaction.block_height == 100
    assert transaction.status == "confirmed"
    assert transaction.from_address == "cosmos1sender"
    assert transaction.raw["messages"] == 1


def test_a_block_by_hash_is_refused_with_a_reason(adapter: CosmosAdapter) -> None:
    with pytest.raises(CapabilityError):
        adapter.get_block("ABC123")


def test_history_says_where_it_lives(adapter: CosmosAdapter) -> None:
    with pytest.raises(CapabilityError) as error:
        adapter.get_history("cosmos1someone")
    assert "indexer" in str(error.value)


def test_broadcast_is_refused_and_says_why(adapter: CosmosAdapter) -> None:
    with pytest.raises(CapabilityError) as error:
        adapter.broadcast_transaction(b"\x00")
    assert "protobuf" in str(error.value)


def test_a_read_is_a_rest_path(adapter: CosmosAdapter) -> None:
    result = adapter.call_readonly("/cosmos/bank/v1beta1/balances/cosmos1someone")
    assert result.method == "GET"
    assert result.decoded["balances"][0]["denom"] == "uatom"
    with pytest.raises(CapabilityError):
        adapter.call_readonly("cosmos1someone")


def test_the_bundle_marks_transactions_as_undecoded(adapter: CosmosAdapter) -> None:
    bundle = adapter.block_bundle(100)
    assert bundle.block.height == 100
    assert len(bundle.transactions) == 2
    assert all(item.extra["decoded"] is False for item in bundle.transactions)


def test_the_adapter_is_chosen_by_kind() -> None:
    adapter = create_adapter("cosmos", ChainConfig(key="cosmos", endpoint="http://127.0.0.1:1317"))
    assert isinstance(adapter, CosmosAdapter)
    assert adapter.capabilities()["broadcast"].startswith("not implemented")


def test_a_hosted_rest_gateway_is_refused() -> None:
    from chainlab.errors import PolicyError
    from chainlab.rpc import HttpJsonClient

    with pytest.raises(PolicyError):
        HttpJsonClient("https://api.cosmos.network")
