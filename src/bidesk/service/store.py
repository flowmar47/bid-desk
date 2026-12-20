"""SQLite store for the latest worksheet of each solicitation, shared by the HTTP service and the MCP server."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from bidesk.contracts.results import Worksheet

SCHEMA = """
CREATE TABLE IF NOT EXISTS worksheets (
    solicitation_id TEXT PRIMARY KEY,
    worksheet_hash TEXT NOT NULL,
    body TEXT NOT NULL
);
"""


class WorksheetStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        with self._transaction() as connection:
            connection.executescript(SCHEMA)

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._path, timeout=30)) as connection, connection:
            yield connection

    def save(self, worksheet: Worksheet) -> None:
        with self._transaction() as connection:
            connection.execute(
                "INSERT INTO worksheets (solicitation_id, worksheet_hash, body) VALUES (?, ?, ?)"
                " ON CONFLICT (solicitation_id) DO UPDATE SET worksheet_hash = excluded.worksheet_hash,"
                " body = excluded.body",
                (worksheet.solicitation_id, worksheet.worksheet_hash, worksheet.model_dump_json()),
            )

    def get(self, solicitation_id: str) -> Worksheet | None:
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT body FROM worksheets WHERE solicitation_id = ?", (solicitation_id,)
            ).fetchone()
        return Worksheet.model_validate_json(row[0]) if row else None

    def solicitation_ids(self) -> list[str]:
        with self._transaction() as connection:
            rows = connection.execute("SELECT solicitation_id FROM worksheets ORDER BY solicitation_id").fetchall()
        return [row[0] for row in rows]
