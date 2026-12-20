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
    # Three transactions, each from 0x11.. to 0x22..; one of them also lists
    # 0x22.. as an output. That is still one transaction received, not two.
    by_address = {row["address"]: row for row in top}
    assert by_address["0x" + "22" * 20]["received_count"] == 3
    assert by_address["0x" + "11" * 20]["sent_count"] == 3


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

# -- reorg handling -------------------------------------------------------


def test_verify_tip_is_quiet_when_the_chain_has_not_moved(db: Database, adapter: FakeAdapter) -> None:
    indexer = Indexer(db, adapter)
    indexer.index_range()
    assert indexer.verify_tip() == []


def test_reorg_is_detected_and_the_index_corrects_itself(db: Database, adapter: FakeAdapter) -> None:
    indexer = Indexer(db, adapter)
    indexer.index_range()
    orphaned_txids = {
        row["txid"] for row in db.query("SELECT txid FROM transactions WHERE height >= 1")
    }
    kept_hash = db.query("SELECT hash FROM blocks WHERE height = 0")[0]["hash"]

    # The node abandons blocks 1 and 2 and builds three new ones on block 0.
    adapter.fork(1, new_height=3)
    report = indexer.index_range()

    assert report.reorgs == 1
    assert db.scalar("SELECT hash FROM blocks WHERE height = 0") == kept_hash  # below the fork
    assert db.scalar("SELECT COUNT(*) FROM blocks") == 4
    live_txids = {row["txid"] for row in db.query("SELECT txid FROM transactions")}
    assert orphaned_txids.isdisjoint(live_txids)
    assert db.scalar("SELECT last_height FROM index_state WHERE chain = 'ethereum'") == 3


def test_reorg_event_records_both_hashes(db: Database, adapter: FakeAdapter) -> None:
    indexer = Indexer(db, adapter)
    indexer.index_range()
    before = db.query("SELECT hash FROM blocks WHERE height = 2")[0]["hash"]
    adapter.fork(2, new_height=2)
    indexer.index_range()
    events = indexer.reorgs()
    assert len(events) == 1
    assert events[0]["height"] == 2
    assert events[0]["old_hash"] == before
    assert events[0]["new_hash"] != before
    assert events[0]["depth"] >= 1


def test_reorg_from_genesis_replaces_everything(db: Database, adapter: FakeAdapter) -> None:
    indexer = Indexer(db, adapter)
    indexer.index_range()
    adapter.fork(0, new_height=2)
    report = indexer.index_range()
    assert report.reorgs == 1
    assert db.scalar("SELECT COUNT(*) FROM blocks") == 3
    assert db.scalar("SELECT COUNT(*) FROM transactions") == 3


def test_the_window_sets_how_precisely_the_fork_point_is_found(
    db: Database, adapter: FakeAdapter
) -> None:
    """A narrow window still corrects; it just rewinds less precisely.

    Block hashes commit to their parents, so a changed tip means a changed
    chain. Scanning from the bottom of the window upward finds the earliest
    divergence, which is the fork point; a one-block window finds the tip and
    rewinds there, and the pass that follows corrects the rest.
    """
    indexer = Indexer(db, adapter)
    indexer.index_range()
    adapter.fork(0, new_height=2)
    events = indexer.verify_tip(window=1)
    assert len(events) == 1
    assert events[0].height == 2  # the tip is all a one-block window looked at
    # The next pass, with the default window, finds the real fork point.
    assert indexer.verify_tip()[0].height == 0


def test_finality_is_recorded_from_the_adapter(db: Database, adapter: FakeAdapter) -> None:
    report = Indexer(db, adapter).index_range()
    # FakeAdapter claims a finality depth of 2, so height 2 leaves height 1 final.
    assert report.finalized_height == 1
    state = db.query("SELECT finalized_height FROM index_state WHERE chain = 'ethereum'")[0]
    assert state["finalized_height"] == 1


def test_overview_reports_reorgs(db: Database, adapter: FakeAdapter) -> None:
    indexer = Indexer(db, adapter)
    indexer.index_range()
    adapter.fork(2, new_height=2)
    indexer.index_range()
    overview = analytics.index_overview(db, "ethereum")
    assert overview["reorgs_total"] == 1
    assert overview["reorgs_recent"][0]["height"] == 2
