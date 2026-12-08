"""SQLite: research cache, daily usage caps, suppression list and an event log."""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import date
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS usage (day TEXT PRIMARY KEY, runs INTEGER NOT NULL DEFAULT 0, spend REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS suppression (email TEXT PRIMARY KEY, reason TEXT, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, payload TEXT, created_at REAL);
"""


class BudgetExceeded(RuntimeError):
    pass


class Store:
    def __init__(self, path: Path | str):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.executescript(SCHEMA)

    # ---- cache ----
    def cache_get(self, key: str, ttl_hours: float | None = None):
        row = self.conn.execute("SELECT value, created_at FROM cache WHERE key=?", (key,)).fetchone()
        if not row:
            return None
        if ttl_hours is not None and time.time() - row[1] > ttl_hours * 3600:
            return None
        return json.loads(row[0])

    def cache_set(self, key: str, value) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO cache VALUES (?, ?, ?)", (key, json.dumps(value), time.time())
        )
        self.conn.commit()

    def cache_keys(self, prefix: str) -> list[str]:
        rows = self.conn.execute("SELECT key FROM cache WHERE key LIKE ? ORDER BY key", (prefix + "%",))
        return [r[0] for r in rows]

    # ---- usage caps ----
    def usage_today(self) -> tuple[int, float]:
        row = self.conn.execute("SELECT runs, spend FROM usage WHERE day=?", (date.today().isoformat(),)).fetchone()
        return (row[0], row[1]) if row else (0, 0.0)

    def check_budget(self, run_cap: int, spend_limit: float) -> None:
        runs, spend = self.usage_today()
        if runs >= run_cap:
            raise BudgetExceeded(f"Daily run cap reached ({run_cap}). Try a pre-run example or come back tomorrow.")
        if spend >= spend_limit:
            raise BudgetExceeded(f"Daily LLM spending limit reached (${spend_limit:.2f}).")

    def record_usage(self, cost_usd: float, runs: int = 1) -> None:
        self.conn.execute(
            "INSERT INTO usage (day, runs, spend) VALUES (?, ?, ?) "
            "ON CONFLICT(day) DO UPDATE SET runs = runs + excluded.runs, spend = spend + excluded.spend",
            (date.today().isoformat(), runs, cost_usd),
        )
        self.conn.commit()

    # ---- suppression ----
    def suppress(self, email: str, reason: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO suppression VALUES (?, ?, ?)", (email.lower(), reason, time.time())
        )
        self.conn.commit()

    def is_suppressed(self, email: str) -> bool:
        return bool(self.conn.execute("SELECT 1 FROM suppression WHERE email=?", (email.lower(),)).fetchone())

    # ---- events ----
    def log(self, kind: str, payload: dict) -> None:
        self.conn.execute(
            "INSERT INTO events (kind, payload, created_at) VALUES (?, ?, ?)",
            (kind, json.dumps(payload, default=str), time.time()),
        )
        self.conn.commit()

    def events(self, kind: str | None = None, limit: int = 50) -> list[dict]:
        q = "SELECT kind, payload, created_at FROM events"
        args: tuple = ()
        if kind:
            q += " WHERE kind=?"
            args = (kind,)
        q += " ORDER BY id DESC LIMIT ?"
        rows = self.conn.execute(q, args + (limit,)).fetchall()
        return [{"kind": k, "payload": json.loads(p), "created_at": t} for k, p, t in rows]
