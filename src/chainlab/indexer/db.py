"""SQLite storage for the local index.

SQLite is the default because it needs no server, no daemon and no account:
one file next to the project. The schema is in schema.sql and is applied
idempotently, so an existing index keeps working after an upgrade that adds a
table.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.apply_schema()

    def apply_schema(self) -> None:
        self.connection.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        self._migrate()
        self.connection.commit()

    def _migrate(self) -> None:
        """Add columns a newer version needs to an index file made by an older one."""
        self._rebuild_old_token_transfers()
        wanted = {
            "chains": {"finality_depth": "INTEGER"},
            "index_state": {"finalized_height": "INTEGER"},
        }
        for table, columns in wanted.items():
            existing = {
                row["name"] for row in self.connection.execute(f"PRAGMA table_info({table})")
            }
            for column, sql_type in columns.items():
                if column not in existing:
                    self.connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}")

    def _rebuild_old_token_transfers(self) -> None:
        """An index made before token standards had its own primary key.

        The old table was keyed by (chain, txid, log_index), which cannot hold
        two rows from one ERC-1155 batch. Its rows are moved across, with the
        old rows labelled for what they were: an ERC-20 transfer.
        """
        columns = {
            row["name"] for row in self.connection.execute("PRAGMA table_info(token_transfers)")
        }
        if not columns or "sub_index" in columns:
            return
        self.connection.execute("ALTER TABLE token_transfers RENAME TO token_transfers_old")
        self.connection.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.connection.execute(
            "INSERT OR IGNORE INTO token_transfers "
            "(chain, txid, log_index, sub_index, token, standard, token_id, "
            " from_address, to_address, amount, height) "
            "SELECT chain, txid, log_index, 0, token, 'erc20', NULL, "
            "       from_address, to_address, amount, height FROM token_transfers_old"
        )
        self.connection.execute("DROP TABLE token_transfers_old")
        self.connection.commit()

    def execute(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Cursor:
        return self.connection.execute(sql, params)

    def executemany(self, sql: str, rows: Iterable[Sequence[Any]]) -> sqlite3.Cursor:
        return self.connection.executemany(sql, rows)

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        return list(self.connection.execute(sql, params))

    def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        row = self.connection.execute(sql, params).fetchone()
        return None if row is None else row[0]

    def commit(self) -> None:
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> Database:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.commit()
        self.close()
