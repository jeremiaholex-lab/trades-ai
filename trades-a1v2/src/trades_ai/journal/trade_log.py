"""SQLite trade journal: every signal, veto, rejection, order and error, with a reason."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    symbol TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    reason TEXT NOT NULL DEFAULT '',
    coid TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_events_kind ON events(kind);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
"""

EVENT_KINDS = (
    "signal",
    "veto",
    "risk_reject",
    "order_submitted",
    "order_failed",
    "order_filled",
    "stop_exit",
    "stop_unprotected",
    "heartbeat",
    "ai_decision",
    "error",
    "report",
)


class DuplicateOrderError(Exception):
    """A client order id was already journaled: never submit the same order twice."""


@dataclass
class Event:
    id: int
    ts: str
    kind: str
    symbol: str
    payload: dict
    reason: str


class Journal:
    def __init__(self, path: str | Path = "journal.sqlite") -> None:
        self.path = str(path)
        self._conn = sqlite3.connect(self.path)
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def record(self, kind: str, symbol: str, payload: dict | None = None, reason: str = "") -> int:
        payload = payload or {}
        # The unique client-order-id guard applies only to submissions: a fill or
        # an exit legitimately references the same id.
        coid = payload.get("client_order_id") if kind == "order_submitted" else None
        ts = datetime.now(timezone.utc).isoformat()
        try:
            cur = self._conn.execute(
                "INSERT INTO events (ts, kind, symbol, payload, reason, coid) VALUES (?, ?, ?, ?, ?, ?)",
                (ts, kind, symbol, json.dumps(payload, default=str), reason, coid),
            )
            self._conn.commit()
        except sqlite3.IntegrityError as exc:
            raise DuplicateOrderError(
                f"client_order_id {coid!r} already recorded - refusing to duplicate an order"
            ) from exc
        return int(cur.lastrowid)

    def events(
        self, since: str | None = None, kind: str | None = None, on_date: str | None = None
    ) -> list[Event]:
        query = "SELECT id, ts, kind, symbol, payload, reason FROM events"
        clauses = []
        params: list = []
        if since is not None:
            clauses.append("id > ?")
            params.append(int(since))
        if kind is not None:
            clauses.append("kind = ?")
            params.append(kind)
        if on_date is not None:
            # ts is an ISO-8601 UTC timestamp, so a prefix match is the day.
            clauses.append("ts LIKE ?")
            params.append(f"{on_date}%")
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY id ASC"

        rows = self._conn.execute(query, params).fetchall()
        out = []
        for row in rows:
            try:
                payload = json.loads(row[4])
            except (TypeError, json.JSONDecodeError):
                payload = {}
            out.append(Event(id=row[0], ts=row[1], kind=row[2], symbol=row[3], payload=payload, reason=row[5]))
        return out

    def has_client_order_id(self, coid: str) -> bool:
        row = self._conn.execute("SELECT 1 FROM events WHERE coid = ? LIMIT 1", (coid,)).fetchone()
        return row is not None

    def close(self) -> None:
        self._conn.close()
