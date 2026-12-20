"""Queries over the local index.

These are plain SQL against the tables the indexer fills, with the sums done
in Python so large integers stay exact. Nothing here reaches a network: if a
number is not in the index, the answer says so instead of going to fetch it.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from chainlab.indexer.db import Database


def _amounts(rows: Sequence[Any], column: str = "value") -> int:
    return sum(int(row[column] or 0) for row in rows)


def address_summary(db: Database, chain: str, address: str, *, limit: int = 10) -> dict[str, Any]:
    sent = db.query(
        "SELECT txid, height, block_time, to_address AS counterparty, value, status "
        "FROM transactions WHERE chain = ? AND from_address = ? ORDER BY height DESC LIMIT ?",
        (chain, address, limit),
    )
    received = db.query(
        "SELECT txid, height, block_time, from_address AS counterparty, value, status "
        "FROM transactions WHERE chain = ? AND to_address = ? ORDER BY height DESC LIMIT ?",
        (chain, address, limit),
    )
    activity = db.query("SELECT * FROM v_address_activity WHERE chain = ? AND address = ?", (chain, address))
    outputs = db.query(
        "SELECT COUNT(*) AS n FROM transaction_outputs WHERE chain = ? AND address = ?",
        (chain, address),
    )
    return {
        "chain": chain,
        "address": address,
        "indexed_activity": dict(activity[0]) if activity else None,
        "sent": [dict(row) for row in sent],
        "received": [dict(row) for row in received],
        "sent_total": str(_amounts(sent)),
        "received_total": str(_amounts(received)),
        "outputs": dict(outputs[0]) if outputs else {"n": 0},
        "note": "counts come from the local index; run the indexer for full history",
    }


def balance_history(db: Database, chain: str, address: str) -> list[dict[str, Any]]:
    rows = db.query(
        "SELECT height, balance, observed_at FROM balance_snapshots "
        "WHERE chain = ? AND address = ? ORDER BY height",
        (chain, address),
    )
    return [dict(row) for row in rows]


def transaction_counts(db: Database, chain: str, *, limit: int = 30) -> list[dict[str, Any]]:
    rows = db.query(
        "SELECT day, tx_count FROM v_daily_transaction_counts WHERE chain = ? ORDER BY day DESC LIMIT ?",
        (chain, limit),
    )
    return [dict(row) for row in rows]


def token_transfer_summary(
    db: Database, chain: str, token: str | None = None, *, limit: int = 10
) -> dict[str, Any]:
    if token:
        rows = db.query(
            "SELECT * FROM token_transfers WHERE chain = ? AND token = ? ORDER BY height DESC",
            (chain, token),
        )
    else:
        rows = db.query("SELECT * FROM token_transfers WHERE chain = ? ORDER BY height DESC", (chain,))
    by_token: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = by_token.setdefault(
            row["token"], {"token": row["token"], "transfers": 0, "amount": 0, "holders": set()}
        )
        entry["transfers"] += 1
        entry["amount"] += int(row["amount"] or 0)
        for side in (row["from_address"], row["to_address"]):
            if side:
                entry["holders"].add(side)
    summary = [
        {
            "token": entry["token"],
            "transfers": entry["transfers"],
            "amount": str(entry["amount"]),
            "addresses": len(entry["holders"]),
        }
        for entry in by_token.values()
    ]
    summary.sort(key=lambda item: item["transfers"], reverse=True)
    return {
        "chain": chain,
        "tokens": summary[:limit],
        "total_transfers": len(rows),
        "note": "ERC-20 style Transfer events seen by the local indexer",
    }


def contract_events(
    db: Database,
    chain: str,
    *,
    address: str | None = None,
    topic0: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM contract_logs WHERE chain = ?"
    params: list[Any] = [chain]
    if address:
        sql += " AND address = ?"
        params.append(address)
    if topic0:
        sql += " AND topic0 = ?"
        params.append(topic0)
    sql += " ORDER BY height DESC, log_index DESC LIMIT ?"
    params.append(limit)
    return [dict(row) for row in db.query(sql, params)]


def top_addresses(db: Database, chain: str, *, limit: int = 10) -> list[dict[str, Any]]:
    rows = db.query(
        "SELECT address, sent_count, received_count, first_height, last_height "
        "FROM v_address_activity WHERE chain = ? "
        "ORDER BY (sent_count + received_count) DESC LIMIT ?",
        (chain, limit),
    )
    return [dict(row) for row in rows]


def index_overview(db: Database, chain: str) -> dict[str, Any]:
    state_rows = db.query("SELECT * FROM index_state WHERE chain = ?", (chain,))
    reorg_rows = db.query(
        "SELECT height, old_hash, new_hash, depth, detected_at FROM reorg_events "
        "WHERE chain = ? ORDER BY id DESC LIMIT 5",
        (chain,),
    )
    return {
        "chain": chain,
        "blocks": db.scalar("SELECT COUNT(*) FROM blocks WHERE chain = ?", (chain,)),
        "transactions": db.scalar("SELECT COUNT(*) FROM transactions WHERE chain = ?", (chain,)),
        "contract_logs": db.scalar("SELECT COUNT(*) FROM contract_logs WHERE chain = ?", (chain,)),
        "token_transfers": db.scalar("SELECT COUNT(*) FROM token_transfers WHERE chain = ?", (chain,)),
        "reorgs_total": db.scalar("SELECT COUNT(*) FROM reorg_events WHERE chain = ?", (chain,)),
        "reorgs_recent": [dict(row) for row in reorg_rows],
        "state": dict(state_rows[0]) if state_rows else None,
    }
