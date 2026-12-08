"""SQLite storage for links and per-day click counts (stdlib ``sqlite3``)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS links (
    code        TEXT PRIMARY KEY,
    target_url  TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    expires_at  TEXT,
    clicks      INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS daily_clicks (
    code   TEXT NOT NULL REFERENCES links(code) ON DELETE CASCADE,
    day    TEXT NOT NULL,
    clicks INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (code, day)
);
"""


class AliasTakenError(Exception):
    """Raised when a short code already exists."""


@dataclass(frozen=True)
class Link:
    code: str
    target_url: str
    created_at: datetime
    expires_at: datetime | None
    clicks: int

    def is_expired(self, now: datetime) -> bool:
        return self.expires_at is not None and now >= self.expires_at


def _row_to_link(row: sqlite3.Row) -> Link:
    return Link(
        code=row["code"],
        target_url=row["target_url"],
        created_at=datetime.fromisoformat(row["created_at"]),
        expires_at=datetime.fromisoformat(row["expires_at"]) if row["expires_at"] else None,
        clicks=row["clicks"],
    )


class LinkRepository:
    """Data access for links. Opens a short-lived connection per operation,
    which keeps it safe to use from FastAPI's thread pool."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:  # commits on success, rolls back on error
                yield conn
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def create(
        self, code: str, target_url: str, created_at: datetime, expires_at: datetime | None
    ) -> Link:
        try:
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO links (code, target_url, created_at, expires_at) "
                    "VALUES (?, ?, ?, ?)",
                    (
                        code,
                        target_url,
                        created_at.isoformat(),
                        expires_at.isoformat() if expires_at else None,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise AliasTakenError(code) from exc
        return Link(code, target_url, created_at, expires_at, 0)

    def get(self, code: str) -> Link | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM links WHERE code = ?", (code,)).fetchone()
        return _row_to_link(row) if row else None

    def record_click(self, code: str, day: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE links SET clicks = clicks + 1 WHERE code = ?", (code,))
            conn.execute(
                "INSERT INTO daily_clicks (code, day, clicks) VALUES (?, ?, 1) "
                "ON CONFLICT(code, day) DO UPDATE SET clicks = clicks + 1",
                (code, day),
            )

    def daily_clicks(self, code: str) -> list[tuple[str, int]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT day, clicks FROM daily_clicks WHERE code = ? ORDER BY day",
                (code,),
            ).fetchall()
        return [(row["day"], row["clicks"]) for row in rows]
