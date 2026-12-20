"""The indexer and the analysis queries, against a deterministic fake chain."""

from __future__ import annotations

import pytest

from chainlab.indexer import Database, Indexer
from chainlab.indexer import analysis as analytics
from tests.support import FakeAdapter


@pytest.fixture
def db(tmp_path) -> Database:
    database = Database(tmp_path / "index.sqlite3")
    yield database
    database.close()


@pytest.fixture
def adapter() -> FakeAdapter:
    return FakeAdapter(blocks=3)


def test_schema_is_applied_idempotently(tmp_path) -> None:
    path = tmp_path / "twice.sqlite3"
    first = Database(path)
    first.close()
    second = Database(path)
    tables = {row["name"] for row in second.query("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"blocks", "transactions", "contract_logs", "balance_snapshots"} <= tables
    second.close()


def test_index_range_walks_every_block(db: Database, adapter: FakeAdapter) -> None:
    report = Indexer(db, adapter).index_range()
    assert report.blocks == 3
    assert report.transactions == 3
    assert report.outputs == 1
    assert report.logs == 1
    assert report.token_transfers == 1
    assert report.elapsed_seconds >= 0


def test_state_advances_and_blocks_are_stored(db: Database, adapter: FakeAdapter) -> None:
    indexer = Indexer(db, adapter)
    indexer.index_range()
    assert indexer.state()["last_height"] == 2
    assert indexer.next_height() == 3
    blocks = db.query("SELECT height, hash FROM blocks ORDER BY height")
    assert [row["height"] for row in blocks] == [0, 1, 2]


def test_reindexing_is_idempotent(db: Database, adapter: FakeAdapter) -> None:
    indexer = Indexer(db, adapter)
    indexer.index_range()
    before = analytics.index_overview(db, "ethereum")
    indexer.index_range(start=0, end=2)
    after = analytics.index_overview(db, "ethereum")
    assert before["transactions"] == after["transactions"]
    assert before["blocks"] == after["blocks"]


def test_reorg_at_the_tip_replaces_the_block(db: Database, adapter: FakeAdapter) -> None:
    indexer = Indexer(db, adapter)
    indexer.index_range()
    original = db.query("SELECT hash FROM blocks WHERE height = 2")[0]["hash"]
    adapter.reorg_at = 2
    indexer.index_block(2)
    replaced = db.query("SELECT hash FROM blocks WHERE height = 2")[0]["hash"]
    assert replaced != original
    assert db.scalar("SELECT COUNT(*) FROM transactions WHERE height = 2") == 1


def test_limits_are_respected(db: Database, adapter: FakeAdapter) -> None:
    report = Indexer(db, adapter).index_range(limit=2)
    assert report.blocks == 2
    assert Indexer(db, adapter).state()["last_height"] == 1


def test_start_and_end_are_respected(db: Database, adapter: FakeAdapter) -> None:
    report = Indexer(db, adapter).index_range(start=1, end=1)
    assert report.blocks == 1
    assert db.scalar("SELECT COUNT(*) FROM blocks") == 1


def test_index_head_takes_the_last_blocks(db: Database, adapter: FakeAdapter) -> None:
    report = Indexer(db, adapter).index_head(2)
    assert report.blocks == 2
    assert db.scalar("SELECT MIN(height) FROM blocks") == 1


def test_address_summary_counts_both_directions(db: Database, adapter: FakeAdapter) -> None:
    Indexer(db, adapter).index_range()
    summary = analytics.address_summary(db, "ethereum", "0x" + "11" * 20)
    assert summary["indexed_activity"]["sent_count"] == 3
    assert summary["sent_total"] == str(3 * 10**18)
    assert len(summary["sent"]) == 3


def test_daily_counts(db: Database, adapter: FakeAdapter) -> None:
    Indexer(db, adapter).index_range()
    days = analytics.transaction_counts(db, "ethereum")
    assert days
    assert sum(day["tx_count"] for day in days) == 3


def test_token_transfer_summary(db: Database, adapter: FakeAdapter) -> None:
    Indexer(db, adapter).index_range()
    summary = analytics.token_transfer_summary(db, "ethereum")
    assert summary["total_transfers"] == 1
    assert summary["tokens"][0]["amount"] == "1000"
    assert summary["tokens"][0]["addresses"] == 2


def test_contract_events(db: Database, adapter: FakeAdapter) -> None:
    Indexer(db, adapter).index_range()
    events = analytics.contract_events(db, "ethereum", address="0x" + "33" * 20)
    assert len(events) == 1
    assert events[0]["topic0"].startswith("0xddf252ad")


def test_top_addresses(db: Database, adapter: FakeAdapter) -> None:
    Indexer(db, adapter).index_range()
    top = analytics.top_addresses(db, "ethereum")
    assert len(top) == 2
    # ordered by total activity: the receiving address has four events, the
    # sending address three
    assert top[0]["received_count"] == 4
    assert top[1]["sent_count"] == 3


def test_balance_snapshot_is_stored(db: Database, adapter: FakeAdapter) -> None:
    indexer = Indexer(db, adapter)
    indexer.index_range()
    snapshot = indexer.snapshot("0x" + "11" * 20)
    assert snapshot["balance"] == str(5 * 10**18)
    history = analytics.balance_history(db, "ethereum", "0x" + "11" * 20)
    assert len(history) == 1


def test_index_overview(db: Database, adapter: FakeAdapter) -> None:
    Indexer(db, adapter).index_range()
    overview = analytics.index_overview(db, "ethereum")
    assert overview["blocks"] == 3
    assert overview["transactions"] == 3
    assert overview["state"]["last_height"] == 2


def test_bitcoin_bundles_are_called_with_input_resolution(db: Database) -> None:
    calls: list[bool] = []

    class BitcoinLike(FakeAdapter):
        kind = "bitcoin"

        def block_bundle(self, height: int, *, resolve_inputs: bool = False):  # type: ignore[override]
            calls.append(resolve_inputs)
            return super().block_bundle(height)

    adapter = BitcoinLike(chain="bitcoin", blocks=2)
    Indexer(db, adapter, resolve_bitcoin_inputs=True).index_range()
    assert calls == [True, True]
