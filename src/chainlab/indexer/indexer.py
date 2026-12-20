"""Walk blocks from your own node into the local database.

The indexer is deliberately dull: fetch a block through the adapter, upsert
its rows in one transaction, record where it got to, move on. Re-running it is
safe (rows are keyed), and a reorg at the tip is handled by noticing that the
stored hash no longer matches the node's and replacing that block's rows.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from chainlab.adapters.base import ChainAdapter, NormalizedLog
from chainlab.indexer.db import Database, utc_now
from chainlab.tokens import TokenTransfer


@dataclass
class ReorgEvent:
    chain: str
    height: int
    old_hash: str
    new_hash: str
    depth: int
    detected_at: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "chain": self.chain,
            "height": self.height,
            "old_hash": self.old_hash,
            "new_hash": self.new_hash,
            "depth": self.depth,
            "detected_at": self.detected_at,
        }


@dataclass
class IndexReport:
    chain: str
    from_height: int
    to_height: int
    blocks: int = 0
    transactions: int = 0
    outputs: int = 0
    logs: int = 0
    token_transfers: int = 0
    reorgs: int = 0
    finalized_height: int | None = None
    elapsed_seconds: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "chain": self.chain,
            "from_height": self.from_height,
            "to_height": self.to_height,
            "blocks": self.blocks,
            "transactions": self.transactions,
            "outputs": self.outputs,
            "logs": self.logs,
            "token_transfers": self.token_transfers,
            "reorgs": self.reorgs,
            "finalized_height": self.finalized_height,
            "elapsed_seconds": round(self.elapsed_seconds, 3),
        }


class Indexer:
    def __init__(
        self,
        db: Database,
        adapter: ChainAdapter,
        *,
        resolve_bitcoin_inputs: bool = False,
    ) -> None:
        self.db = db
        self.adapter = adapter
        self.resolve_bitcoin_inputs = resolve_bitcoin_inputs
        self._token_cache: set[str] = set()

    # -- state ------------------------------------------------------------
    def state(self) -> dict[str, Any]:
        row = self.db.query("SELECT * FROM index_state WHERE chain = ?", (self.adapter.chain,))
        if not row:
            return {"chain": self.adapter.chain, "last_height": None, "last_hash": None}
        return dict(row[0])

    def node_height(self) -> int:
        return self.adapter.get_block_height()

    def next_height(self) -> int:
        state = self.state()
        return 0 if state["last_height"] is None else int(state["last_height"]) + 1

    # -- reorg handling ---------------------------------------------------
    def _stored_hash(self, height: int) -> str | None:
        row = self.db.query(
            "SELECT hash FROM blocks WHERE chain = ? AND height = ?", (self.adapter.chain, height)
        )
        return None if not row else str(row[0]["hash"])

    def _first_indexed_height(self) -> int:
        value = self.db.scalar(
            "SELECT MIN(height) FROM blocks WHERE chain = ?", (self.adapter.chain,)
        )
        return 0 if value is None else int(value)

    def verify_tip(self, window: int | None = None) -> list[ReorgEvent]:
        """Compare stored blocks near the tip with the node, and correct them.

        The node is the authority. If a stored hash no longer matches, every
        block at that height and above sits on an abandoned fork: those rows
        are deleted and the height is rewound, so the next pass rebuilds them
        from what the node actually has. Blocks at or below the chain's
        finality depth are not re-examined unless the window is widened.
        """
        state = self.state()
        if state["last_height"] is None:
            return []
        last = int(state["last_height"])
        depth = self.adapter.finality_depth
        span = window if window is not None else max(depth + 1, 12)
        first = max(self._first_indexed_height(), last - span + 1)
        # A reorg can leave the node's chain shorter than the index (a revert,
        # or an invalidated tip with nothing mined on top yet). Heights above
        # the node's tip are not asked for, because the node has no block
        # there to answer with; if everything below matches, the stored
        # blocks above the tip are the orphaned part.
        tip = self.node_height()
        for height in range(first, min(last, tip) + 1):
            stored = self._stored_hash(height)
            if stored is None:
                continue
            node_hash = self.adapter.get_block_hash(height)
            if node_hash == stored:
                continue
            return [self._correct_from(height, stored, node_hash, depth=last - height + 1)]
        if last > tip:
            orphan = max(tip + 1, first)
            stored = self._stored_hash(orphan)
            if stored is not None:
                return [self._correct_from(orphan, stored, "", depth=last - orphan + 1)]
        return []

    def _correct_from(self, height: int, old_hash: str, new_hash: str, depth: int) -> ReorgEvent:
        chain = self.adapter.chain
        self._delete_from(height)
        event = ReorgEvent(
            chain=chain,
            height=height,
            old_hash=old_hash,
            new_hash=new_hash,
            depth=depth,
            detected_at=utc_now(),
        )
        self.db.execute(
            "INSERT INTO reorg_events (chain, height, old_hash, new_hash, depth, detected_at) "
            "VALUES (?,?,?,?,?,?)",
            (chain, event.height, event.old_hash, event.new_hash, event.depth, event.detected_at),
        )
        self.db.execute(
            "UPDATE index_state SET last_height = ?, last_hash = ?, updated_at = ? WHERE chain = ?",
            (
                height - 1 if height > 0 else None,
                self._stored_hash(height - 1) if height > 0 else None,
                utc_now(),
                chain,
            ),
        )
        self.db.commit()
        return event

    def _delete_from(self, height: int) -> None:
        """Drop every row at or above *height* for this chain."""
        chain = self.adapter.chain
        txids = [
            row["txid"]
            for row in self.db.query(
                "SELECT txid FROM transactions WHERE chain = ? AND height >= ?", (chain, height)
            )
        ]
        for txid in txids:
            self.db.execute(
                "DELETE FROM transaction_outputs WHERE chain = ? AND txid = ?", (chain, txid)
            )
            self.db.execute("DELETE FROM contract_logs WHERE chain = ? AND txid = ?", (chain, txid))
            self.db.execute(
                "DELETE FROM token_transfers WHERE chain = ? AND txid = ?", (chain, txid)
            )
        self.db.execute("DELETE FROM transactions WHERE chain = ? AND height >= ?", (chain, height))
        self.db.execute("DELETE FROM blocks WHERE chain = ? AND height >= ?", (chain, height))
        self.db.execute(
            "DELETE FROM balance_snapshots WHERE chain = ? AND height >= ?", (chain, height)
        )

    def reorgs(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.db.query(
            "SELECT * FROM reorg_events WHERE chain = ? ORDER BY id DESC LIMIT ?",
            (self.adapter.chain, limit),
        )
        return [dict(row) for row in rows]

    # -- writing ----------------------------------------------------------
    def _register_chain(self) -> None:
        self.db.execute(
            "INSERT INTO chains (chain, kind, network, endpoint, updated_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT(chain) DO UPDATE SET endpoint=excluded.endpoint, updated_at=excluded.updated_at",
            (
                self.adapter.chain,
                self.adapter.kind,
                self.adapter.network,
                self.adapter.endpoint,
                utc_now(),
            ),
        )

    def _touch_address(self, address: str | None, height: int) -> None:
        if not address:
            return
        self.db.execute(
            "INSERT INTO addresses (chain, address, first_height, last_height) VALUES (?,?,?,?) "
            "ON CONFLICT(chain, address) DO UPDATE SET "
            "first_height = MIN(COALESCE(first_height, excluded.first_height), excluded.first_height), "
            "last_height = MAX(COALESCE(last_height, excluded.last_height), excluded.last_height)",
            (self.adapter.chain, address, height, height),
        )

    def _delete_block_rows(self, height: int) -> None:
        chain = self.adapter.chain
        txids = [
            row["txid"]
            for row in self.db.query(
                "SELECT txid FROM transactions WHERE chain = ? AND height = ?", (chain, height)
            )
        ]
        for txid in txids:
            self.db.execute("DELETE FROM transaction_outputs WHERE chain = ? AND txid = ?", (chain, txid))
            self.db.execute("DELETE FROM contract_logs WHERE chain = ? AND txid = ?", (chain, txid))
            self.db.execute("DELETE FROM token_transfers WHERE chain = ? AND txid = ?", (chain, txid))
        self.db.execute("DELETE FROM transactions WHERE chain = ? AND height = ?", (chain, height))
        self.db.execute("DELETE FROM blocks WHERE chain = ? AND height = ?", (chain, height))

    def _store_logs(self, logs: Sequence[NormalizedLog], height: int) -> int:
        chain = self.adapter.chain
        stored = 0
        for log in logs:
            topics = list(log.topics) + [None] * (4 - len(log.topics))
            self.db.execute(
                "INSERT OR REPLACE INTO contract_logs "
                "(chain, txid, log_index, address, topic0, topic1, topic2, topic3, data, height) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    chain,
                    log.txid,
                    log.log_index,
                    log.address,
                    topics[0],
                    topics[1],
                    topics[2],
                    topics[3],
                    log.data,
                    height,
                ),
            )
            stored += 1
        return stored

    def _register_token(self, address: str, height: int) -> None:
        """Ask the contract what it is, once per run, and remember the answer.

        The registry is what makes a transfer readable: without it a row says
        "0xabc moved 1000000000000000000 of something". When the node cannot
        answer, the token is stored with standard 'unknown' and no decimals
        rather than with a guess.
        """
        if address in self._token_cache:
            return
        self._token_cache.add(address)
        info = None
        try:
            info = self.adapter.token_metadata(address)
        except Exception:  # noqa: BLE001 - a token that will not talk must not stop the index
            info = None
        if info is None:
            self.db.execute(
                "INSERT INTO tokens "
                "(chain, address, standard, source, first_height, last_height, updated_at) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(chain, address) DO UPDATE SET "
                "last_height = excluded.last_height, updated_at = excluded.updated_at",
                (self.adapter.chain, address, "unknown", "node did not answer", height, height, utc_now()),
            )
            return
        self.db.execute(
            "INSERT INTO tokens "
            "(chain, address, standard, symbol, name, decimals, total_supply, source, "
            " first_height, last_height, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(chain, address) DO UPDATE SET "
            "standard = excluded.standard, symbol = excluded.symbol, name = excluded.name, "
            "decimals = excluded.decimals, total_supply = excluded.total_supply, "
            "source = excluded.source, last_height = excluded.last_height, "
            "updated_at = excluded.updated_at",
            (
                self.adapter.chain,
                # The address the transfers were stored under, not the one the
                # metadata call echoes back: an EVM token comes out of a log in
                # lowercase while the adapter returns checksum case, and the
                # registry is joined to the transfers on this column.
                address,
                info.standard,
                info.symbol,
                info.name,
                info.decimals,
                info.total_supply,
                info.source,
                height,
                height,
                utc_now(),
            ),
        )

    def _store_token_transfers(
        self, transfers: Sequence[TokenTransfer], height: int, block_time: int | None
    ) -> int:
        stored = 0
        for transfer in transfers:
            if not transfer.token:
                # An SPL `transfer` instruction carries no mint: the token is
                # the destination account's mint, which needs another call per
                # instruction. Storing it under an empty address would be a lie,
                # so it is skipped and the note in the README says why.
                continue
            self._register_token(transfer.token, height)
            self.db.execute(
                "INSERT OR REPLACE INTO token_transfers "
                "(chain, txid, log_index, sub_index, token, standard, token_id, "
                " from_address, to_address, amount, height, block_time) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    self.adapter.chain,
                    transfer.txid,
                    transfer.log_index,
                    transfer.sub_index,
                    transfer.token,
                    transfer.standard,
                    transfer.token_id,
                    transfer.from_address,
                    transfer.to_address,
                    transfer.amount,
                    height,
                    block_time,
                ),
            )
            stored += 1
        return stored

    def index_block(self, height: int) -> IndexReport:
        chain = self.adapter.chain
        if self.adapter.kind == "bitcoin":
            bundle = self.adapter.block_bundle(height, resolve_inputs=self.resolve_bitcoin_inputs)  # type: ignore[call-arg]
        else:
            bundle = self.adapter.block_bundle(height)
        block = bundle.block
        report = IndexReport(chain=chain, from_height=height, to_height=height, blocks=1)

        existing = self.db.query("SELECT hash FROM blocks WHERE chain = ? AND height = ?", (chain, height))
        if existing and existing[0]["hash"] != block.hash:
            self._delete_block_rows(height)

        self.db.execute(
            "INSERT OR REPLACE INTO blocks (chain, height, hash, parent_hash, timestamp, tx_count) "
            "VALUES (?,?,?,?,?,?)",
            (chain, block.height, block.hash, block.parent_hash, block.timestamp, block.tx_count),
        )
        for transaction in bundle.transactions:
            self.db.execute(
                "INSERT OR REPLACE INTO transactions "
                "(chain, txid, height, block_time, from_address, to_address, value, fee, status) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    chain,
                    transaction.txid,
                    transaction.block_height if transaction.block_height is not None else block.height,
                    transaction.block_time,
                    transaction.from_address,
                    transaction.to_address,
                    str(transaction.value),
                    None if transaction.fee is None else str(transaction.fee),
                    transaction.status,
                ),
            )
            report.transactions += 1
            self._touch_address(transaction.from_address, block.height)
            self._touch_address(transaction.to_address, block.height)
            for position, (address, value) in enumerate(transaction.outputs):
                self.db.execute(
                    "INSERT OR REPLACE INTO transaction_outputs (chain, txid, vout, address, value) "
                    "VALUES (?,?,?,?,?)",
                    (chain, transaction.txid, position, address, str(value)),
                )
                report.outputs += 1
                self._touch_address(address, block.height)
        if bundle.logs:
            report.logs = self._store_logs(bundle.logs, block.height)
        if bundle.token_transfers:
            report.token_transfers = self._store_token_transfers(
                bundle.token_transfers, block.height, block.timestamp
            )
        self.db.execute(
            "INSERT INTO index_state (chain, last_height, last_hash, updated_at) VALUES (?,?,?,?) "
            "ON CONFLICT(chain) DO UPDATE SET last_height=excluded.last_height, "
            "last_hash=excluded.last_hash, updated_at=excluded.updated_at",
            (chain, block.height, block.hash, utc_now()),
        )
        self.db.execute(
            "UPDATE chains SET first_height = COALESCE(first_height, ?), last_height = ?, updated_at = ? "
            "WHERE chain = ?",
            (block.height, block.height, utc_now(), chain),
        )
        return report

    def index_range(
        self,
        start: int | None = None,
        end: int | None = None,
        *,
        limit: int | None = None,
        verify: bool = True,
        progress: Callable[[IndexReport], None] | None = None,
    ) -> IndexReport:
        self._register_chain()
        events: list[ReorgEvent] = []
        if verify and start is None:
            events = self.verify_tip()
        first = self.next_height() if start is None else start
        last = self.node_height() if end is None else min(end, self.node_height())
        if limit is not None:
            last = min(last, first + limit - 1)
        total = IndexReport(chain=self.adapter.chain, from_height=first, to_height=last)
        started = time.monotonic()
        height = first
        while height <= last:
            report = self.index_block(height)
            total.blocks += report.blocks
            total.transactions += report.transactions
            total.outputs += report.outputs
            total.logs += report.logs
            total.token_transfers += report.token_transfers
            self.db.commit()
            if progress:
                progress(report)
            height += 1
        total.reorgs = len(events)
        total.finalized_height = self.record_finality()
        total.elapsed_seconds = time.monotonic() - started
        return total

    def record_finality(self) -> int | None:
        """Ask the node what it considers final, and store that with the index."""
        try:
            finalized = self.adapter.finalized_height()
        except Exception:  # noqa: BLE001 - a node that cannot say must not stop indexing
            return None
        self.db.execute(
            "UPDATE index_state SET finalized_height = ? WHERE chain = ?",
            (finalized, self.adapter.chain),
        )
        self.db.execute(
            "UPDATE chains SET finality_depth = ? WHERE chain = ?",
            (self.adapter.finality_depth, self.adapter.chain),
        )
        self.db.commit()
        return finalized

    def index_head(self, count: int = 1) -> IndexReport:
        head = self.node_height()
        start = max(0, head - count + 1)
        return self.index_range(start=start, end=head)

    # -- balances ---------------------------------------------------------
    def snapshot(self, address: str, height: int | None = None) -> dict[str, Any]:
        balance = self.adapter.get_balance(address)
        height = height if height is not None else (balance.height or self.node_height())
        self.db.execute(
            "INSERT OR REPLACE INTO balance_snapshots (chain, address, height, balance, observed_at) "
            "VALUES (?,?,?,?,?)",
            (self.adapter.chain, balance.address, height, str(balance.amount), utc_now()),
        )
        self._touch_address(balance.address, height)
        self.db.commit()
        return {
            "chain": self.adapter.chain,
            "address": balance.address,
            "height": height,
            "balance": str(balance.amount),
            "observed_at": utc_now(),
        }
