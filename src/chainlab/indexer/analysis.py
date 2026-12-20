"""Queries over the local index.

These are plain SQL against the tables the indexer fills, with the sums done
in Python so large integers stay exact. Nothing here reaches a network: if a
number is not in the index, the answer says so instead of going to fetch it.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from chainlab.errors import ValidationError
from chainlab.indexer.db import Database


def _amounts(rows: Sequence[Any], column: str = "value") -> int:
    return sum(int(row[column] or 0) for row in rows)


def _norm(address: str | None) -> str | None:
    """Token addresses are stored lowercased (they come out of log topics);
    an EVM address typed in checksum case must still match."""
    if address and address.startswith("0x") and len(address) == 42:
        return address.lower()
    return address


def _is_evm_address(address: str | None) -> bool:
    return bool(address) and str(address).startswith("0x") and len(str(address)) == 42


def address_summary(db: Database, chain: str, address: str, *, limit: int = 10) -> dict[str, Any]:
    """Recent transactions for *address*, with totals over everything indexed.

    The lists hold the latest *limit* rows; the totals cover every confirmed
    transaction in the index, not just the rows shown. EVM addresses match in
    any letter case, since the index keeps them in checksum case and people
    paste them in lowercase.
    """
    if not address:
        raise ValidationError("an address is needed (pass --address)")
    column = "lower({col}) = lower(?)" if _is_evm_address(address) else "{col} = ?"
    sent_where = "chain = ? AND " + column.format(col="from_address")
    received_where = "chain = ? AND " + column.format(col="to_address")
    sent = db.query(
        "SELECT txid, height, block_time, to_address AS counterparty, value, status "
        f"FROM transactions WHERE {sent_where} ORDER BY height DESC LIMIT ?",
        (chain, address, limit),
    )
    received = db.query(
        "SELECT txid, height, block_time, from_address AS counterparty, value, status "
        f"FROM transactions WHERE {received_where} ORDER BY height DESC LIMIT ?",
        (chain, address, limit),
    )
    sent_all = db.query(
        f"SELECT value FROM transactions WHERE {sent_where} AND status = 'confirmed'",
        (chain, address),
    )
    received_all = db.query(
        f"SELECT value FROM transactions WHERE {received_where} AND status = 'confirmed'",
        (chain, address),
    )
    activity = db.query(
        "SELECT * FROM v_address_activity WHERE chain = ? AND "
        + column.format(col="address"),
        (chain, address),
    )
    outputs = db.query(
        "SELECT COUNT(*) AS n FROM transaction_outputs WHERE chain = ? AND "
        + column.format(col="address"),
        (chain, address),
    )
    return {
        "chain": chain,
        "address": address,
        "indexed_activity": dict(activity[0]) if activity else None,
        "sent": [dict(row) for row in sent],
        "received": [dict(row) for row in received],
        "sent_total": str(_amounts(sent_all)),
        "received_total": str(_amounts(received_all)),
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


def token_registry(db: Database, chain: str) -> list[dict[str, Any]]:
    """Every token the index has seen, with what its own contract said about it."""
    rows = db.query(
        "SELECT address, standard, symbol, name, decimals, total_supply, source, "
        "first_height, last_height FROM tokens WHERE chain = ? "
        "ORDER BY standard, COALESCE(symbol, address)",
        (chain,),
    )
    return [dict(row) for row in rows]


def token_transfer_summary(
    db: Database, chain: str, token: str | None = None, *, limit: int = 20
) -> dict[str, Any]:
    """Transfers per token, with the metadata that makes them readable."""
    sql = "SELECT * FROM v_token_transfers WHERE chain = ?"
    params: list[Any] = [chain]
    if token:
        sql += " AND token = ?"
        params.append(_norm(token))
    rows = db.query(sql + " ORDER BY height DESC", params)
    by_token: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = by_token.setdefault(
            row["token"],
            {
                "token": row["token"],
                "standard": row["standard"],
                "symbol": row["symbol"],
                "decimals": row["decimals"],
                "transfers": 0,
                "amount": 0,
                "addresses": set(),
                "token_ids": set(),
            },
        )
        entry["transfers"] += 1
        entry["amount"] += int(row["amount"] or 0)
        for side in (row["from_address"], row["to_address"]):
            if side:
                entry["addresses"].add(side)
        if row["token_id"] is not None:
            entry["token_ids"].add(row["token_id"])
    summary = [
        {
            "token": entry["token"],
            "standard": entry["standard"],
            "symbol": entry["symbol"],
            "decimals": entry["decimals"],
            "transfers": entry["transfers"],
            "amount": str(entry["amount"]),
            "addresses": len(entry["addresses"]),
            "token_ids": len(entry["token_ids"]),
        }
        for entry in by_token.values()
    ]
    summary.sort(key=lambda item: item["transfers"], reverse=True)
    return {
        "chain": chain,
        "tokens": summary[:limit],
        "total_transfers": len(rows),
        "note": (
            "transfers decoded from the chain's own logs and instructions; amounts are "
            "integers in the token's smallest unit, decimals come from the token registry"
        ),
    }


def token_transfers(
    db: Database,
    chain: str,
    *,
    token: str | None = None,
    address: str | None = None,
    token_id: str | None = None,
    standard: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Transfer history, newest first. Filter by token, holder or token id."""
    sql = "SELECT * FROM v_token_transfers WHERE chain = ?"
    params: list[Any] = [chain]
    if token:
        sql += " AND token = ?"
        params.append(_norm(token))
    if token_id is not None:
        sql += " AND token_id = ?"
        params.append(str(token_id))
    if standard:
        sql += " AND standard = ?"
        params.append(standard)
    if address:
        sql += " AND (from_address = ? OR to_address = ?)"
        params.extend([_norm(address), _norm(address)])
    sql += " ORDER BY height DESC, log_index DESC, sub_index DESC LIMIT ?"
    params.append(limit)
    return [dict(row) for row in db.query(sql, params)]


def token_balances(db: Database, chain: str, token: str, *, limit: int = 50) -> dict[str, Any]:
    """Who holds how much, summed in Python so large integers stay exact.

    For ERC-1155 the answer is per (holder, token id); for a fungible token it
    is per holder. Burns to the zero address are counted as leaving circulation,
    which is what they are, rather than left with the previous holder.
    """
    token = _norm(token) or token
    rows = db.query("SELECT * FROM v_token_transfers WHERE chain = ? AND token = ?", (chain, token))
    registry = db.query("SELECT * FROM tokens WHERE chain = ? AND address = ?", (chain, token))
    standard = registry[0]["standard"] if registry else None
    decimals = registry[0]["decimals"] if registry else None
    totals: dict[tuple[str, str | None], int] = {}
    for row in rows:
        amount = int(row["amount"] or "0")
        key_in = (row["to_address"], row["token_id"])
        key_out = (row["from_address"], row["token_id"])
        if row["to_address"]:
            totals[key_in] = totals.get(key_in, 0) + amount
        if row["from_address"]:
            totals[key_out] = totals.get(key_out, 0) - amount
    holders = [
        {"address": address, "token_id": token_id, "balance": str(balance)}
        for (address, token_id), balance in totals.items()
        if balance != 0 and address.lower() != "0x" + "0" * 40
    ]
    holders.sort(key=lambda item: (-int(item["balance"] or 0), item["address"]))
    return {
        "chain": chain,
        "token": token,
        "standard": standard,
        "decimals": decimals,
        "holders": holders[:limit],
        "note": "summed from the index; an address that never received this token is not listed",
    }


def nft_owners(
    db: Database, chain: str, token: str, token_id: str | None = None
) -> dict[str, Any]:
    """Current owner of each token id, from the newest ERC-721 transfer."""
    token = _norm(token) or token
    sql = "SELECT * FROM v_nft_owners WHERE chain = ? AND token = ?"
    params: list[Any] = [chain, token]
    if token_id is not None:
        sql += " AND token_id = ?"
        params.append(str(token_id))
    rows = [dict(row) for row in db.query(sql + " ORDER BY CAST(token_id AS INTEGER)", params)]
    registry = db.query("SELECT * FROM tokens WHERE chain = ? AND address = ?", (chain, token))
    for row in rows:
        row["burned"] = row["owner"].lower() == "0x" + "0" * 40
    return {
        "chain": chain,
        "token": token,
        "symbol": registry[0]["symbol"] if registry else None,
        "tokens": rows,
        "note": "ownership comes from the newest transfer the index has seen for each id",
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
