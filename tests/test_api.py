"""The API routes, exercised as a pure function (no socket needed)."""

from __future__ import annotations

import pytest

from chainlab.api.server import ApiApp
from chainlab.chains import CHAIN_SPECS
from chainlab.config import ChainConfig, Config
from chainlab.errors import CapabilityError, PolicyError
from tests.support import FakeAdapter


@pytest.fixture
def app(tmp_path) -> ApiApp:
    config = Config(
        chains={"ethereum": ChainConfig(key="ethereum", endpoint="http://127.0.0.1:8545")},
        database=str(tmp_path / "api.sqlite3"),
    )
    adapters = {key: FakeAdapter(chain=key) for key in CHAIN_SPECS}
    return ApiApp(config, adapters=adapters)


def test_version(app: ApiApp) -> None:
    status, payload = app.handle("GET", "/api/version")
    assert status == 200
    assert payload["mode"] == "self-hosted only"


def test_index_page_is_html(app: ApiApp) -> None:
    status, payload = app.handle("GET", "/")
    assert status == 200
    assert payload[0] == "html"
    assert "chainlab" in payload[1]


def test_static_files_are_served(app: ApiApp) -> None:
    status, payload = app.handle("GET", "/static/style.css")
    assert status == 200
    assert payload == ("file", "style.css")


def test_chains_lists_status(app: ApiApp) -> None:
    status, payload = app.handle("GET", "/api/chains")
    assert status == 200
    entry = payload["chains"][0]
    assert entry["chain"] == "ethereum"
    assert entry["reachable"] is True
    assert entry["status"]["height"] == 2


def test_status_route(app: ApiApp) -> None:
    status, payload = app.handle("GET", "/api/chains/ethereum/status")
    assert status == 200
    assert payload["chain"] == "ethereum"


def test_balance_route_returns_units(app: ApiApp) -> None:
    status, payload = app.handle("GET", "/api/chains/ethereum/balance", {"address": ["0x" + "11" * 20]})
    assert status == 200
    assert payload["units"]["formatted"] == "5"
    assert payload["units"]["symbol"] == "ETH"


def test_block_route(app: ApiApp) -> None:
    status, payload = app.handle("GET", "/api/chains/ethereum/block/1")
    assert status == 200
    assert payload["height"] == 1


def test_transaction_route(app: ApiApp) -> None:
    status, payload = app.handle("GET", "/api/chains/ethereum/tx/0xtx1")
    assert status == 200
    assert payload["txid"] == "0xtx1"


def test_capabilities_route(app: ApiApp) -> None:
    status, payload = app.handle("GET", "/api/chains/ethereum/capabilities")
    assert status == 200
    assert payload["capabilities"]["blocks"] == "fake"


def test_history_route_reports_the_capability_gap(app: ApiApp) -> None:
    status, payload = app.handle("GET", "/api/chains/ethereum/history", {"address": ["0x" + "11" * 20]})
    assert status == 409
    assert payload["error"]["type"] == "not_supported"


def test_missing_parameter_is_a_400(app: ApiApp) -> None:
    status, payload = app.handle("GET", "/api/chains/ethereum/balance")
    assert status == 400
    assert "address" in payload["error"]["message"]


def test_unknown_chain_is_a_404(app: ApiApp) -> None:
    status, _ = app.handle("GET", "/api/chains/no-such-chain/status")
    assert status == 404


def test_unknown_route_is_a_404(app: ApiApp) -> None:
    status, _ = app.handle("GET", "/api/nonsense")
    assert status == 404


def test_method_is_limited(app: ApiApp) -> None:
    status, _ = app.handle("DELETE", "/api/version")
    assert status == 405


def test_index_post_runs_the_indexer(app: ApiApp) -> None:
    status, payload = app.handle("POST", "/api/index/ethereum", {"limit": ["2"]})
    assert status == 200
    assert payload["blocks"] == 2
    status, overview = app.handle("GET", "/api/index/ethereum")
    assert status == 200
    assert overview["blocks"] == 2


def test_analysis_after_indexing(app: ApiApp) -> None:
    app.handle("POST", "/api/index/ethereum")
    status, payload = app.handle("GET", "/api/analysis/ethereum/address/0x" + "11" * 20)
    assert status == 200
    assert payload["indexed_activity"]["sent_count"] == 3
    status, tokens = app.handle("GET", "/api/analysis/ethereum/tokens")
    assert status == 200
    assert tokens["total_transfers"] == 1


def test_policy_error_maps_to_403(tmp_path) -> None:
    class Refusing(FakeAdapter):
        def get_balance(self, address: str):  # type: ignore[override]
            raise PolicyError("that endpoint is a hosted provider")

    config = Config(
        chains={"ethereum": ChainConfig(key="ethereum", endpoint="http://127.0.0.1:8545")},
        database=str(tmp_path / "policy.sqlite3"),
    )
    app = ApiApp(config, adapters={"ethereum": Refusing()})
    status, payload = app.handle("GET", "/api/chains/ethereum/balance", {"address": ["0x" + "11" * 20]})
    assert status == 403
    assert payload["error"]["type"] == "policy"


def test_capability_error_maps_to_409(tmp_path) -> None:
    class Refusing(FakeAdapter):
        def call_readonly(self, target: str, data: str = "", **kwargs):  # type: ignore[override]
            raise CapabilityError("Bitcoin has no contract calls")

    config = Config(
        chains={"ethereum": ChainConfig(key="ethereum", endpoint="http://127.0.0.1:8545")},
        database=str(tmp_path / "cap.sqlite3"),
    )
    app = ApiApp(config, adapters={"ethereum": Refusing()})
    status, payload = app.handle("GET", "/api/chains/ethereum/call", {"to": ["0x" + "11" * 20]})
    assert status == 409
    assert payload["error"]["type"] == "not_supported"


def test_call_route(app: ApiApp) -> None:
    status, payload = app.handle(
        "GET", "/api/chains/ethereum/call", {"to": ["0x" + "11" * 20], "data": ["0x1234"]}
    )
    assert status == 409 or status == 200  # FakeAdapter inherits the capability error


def test_logs_route(app: ApiApp) -> None:
    status, payload = app.handle("GET", "/api/chains/ethereum/logs")
    assert status in {200, 409}


def test_history_route_on_solana_style_adapter(tmp_path) -> None:
    from chainlab.models import HistoryEntry

    class WithHistory(FakeAdapter):
        def get_history(self, address: str, limit: int = 25):  # type: ignore[override]
            return [
                HistoryEntry(
                    chain="ethereum",
                    txid="0xabc",
                    block_height=1,
                    block_time=1,
                    direction="in",
                    counterparty=None,
                    amount=5,
                )
            ]

    config = Config(
        chains={"ethereum": ChainConfig(key="ethereum", endpoint="http://127.0.0.1:8545")},
        database=str(tmp_path / "hist.sqlite3"),
    )
    app = ApiApp(config, adapters={"ethereum": WithHistory()})
    status, payload = app.handle(
        "GET", "/api/chains/ethereum/history", {"address": ["0x" + "11" * 20]}
    )
    assert status == 200
    assert payload["history"][0]["direction"] == "in"


def test_analysis_topics_after_indexing(app: ApiApp) -> None:
    app.handle("POST", "/api/index/ethereum")
    for topic in ("overview", "tx-counts", "events", "top", "tokens"):
        status, _ = app.handle("GET", f"/api/analysis/ethereum/{topic}")
        assert status == 200, topic
    status, payload = app.handle(
        "GET", "/api/analysis/ethereum/balance-history", {"address": ["0x" + "11" * 20]}
    )
    assert status == 200
    assert payload["snapshots"] == []


def test_unknown_analysis_topic(app: ApiApp) -> None:
    status, _ = app.handle("GET", "/api/analysis/ethereum/nonsense")
    assert status == 404


def test_index_route_rejects_put(app: ApiApp) -> None:
    status, _ = app.handle("PUT", "/api/index/ethereum")
    assert status == 405


def test_index_on_unknown_chain(app: ApiApp) -> None:
    status, _ = app.handle("GET", "/api/index/no-such-chain")
    assert status == 404


def test_root_path_with_trailing_slash(app: ApiApp) -> None:
    status, payload = app.handle("GET", "/")
    assert status == 200
    assert payload[0] == "html"


def test_token_routes_read_the_index(app: ApiApp, tmp_path) -> None:
    from chainlab.indexer.db import Database
    from chainlab.indexer.indexer import Indexer
    from tests.test_tokens import COLLECTION, MULTI, TOKEN, TokenFakeAdapter

    # The app reads its own configured database, so index into that one.
    db = Database(app.config.database)
    Indexer(db, TokenFakeAdapter(blocks=3)).index_range()
    db.close()

    status, payload = app.handle("GET", "/api/analysis/ethereum/tokens")
    assert status == 200
    assert {item["standard"] for item in payload["tokens"]} == {"erc20", "erc721", "erc1155"}
    assert {item["address"] for item in payload["registry"]} == {TOKEN, COLLECTION, MULTI}

    status, payload = app.handle(
        "GET", "/api/analysis/ethereum/token-transfers", {"token": [COLLECTION]}
    )
    assert status == 200
    assert len(payload["transfers"]) == 2

    status, payload = app.handle(
        "GET", "/api/analysis/ethereum/token-balances", {"token": [TOKEN]}
    )
    assert status == 200
    assert {holder["balance"] for holder in payload["holders"]} == {"1000", "-1000"}

    status, payload = app.handle("GET", "/api/analysis/ethereum/nft", {"token": [COLLECTION]})
    assert status == 200
    assert [(item["token_id"], item["owner"]) for item in payload["tokens"]] == [
        ("1", "0x" + "33" * 20)
    ]


def test_token_route_reports_a_missing_token(app: ApiApp, tmp_path) -> None:
    status, payload = app.handle("GET", "/api/analysis/ethereum/token-balances")
    assert status == 400
    assert "token" in payload["error"]["message"]
