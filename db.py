"""SQLite state & diagnostics store for TRACK EDGE."""
from __future__ import annotations

import json
import os
import sqlite3
import time
from typing import Any, Optional

DB_PATH = os.environ.get("TRACK_EDGE_DB", os.path.join(os.path.dirname(__file__), "track_edge.db"))


def now_ms() -> int:
    return int(time.time() * 1000)


def get_conn(db_path: Optional[str] = None) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path or DB_PATH, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db(db_path: Optional[str] = None) -> None:
    with get_conn(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS kv (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS diagnostics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                at INTEGER NOT NULL,
                source TEXT NOT NULL,
                label TEXT NOT NULL,
                status INTEGER,
                charset TEXT,
                count INTEGER,
                ok INTEGER NOT NULL DEFAULT 0,
                message TEXT
            );
            """
        )


def kv_get(key: str, default: Any = None, db_path: Optional[str] = None) -> Any:
    init_db(db_path)
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return default


def kv_set(key: str, value: Any, db_path: Optional[str] = None) -> None:
    init_db(db_path)
    payload = json.dumps(value, ensure_ascii=False)
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO kv (key, value, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (key, payload, now_ms()),
        )


def add_diagnostic(
    source: str,
    label: str,
    status: Optional[int] = None,
    charset: Optional[str] = None,
    count: Optional[int] = None,
    ok: bool = False,
    message: Optional[str] = None,
    db_path: Optional[str] = None,
) -> None:
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO diagnostics (at, source, label, status, charset, count, ok, message)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (now_ms(), source, label, status, charset, count, 1 if ok else 0, message),
        )


def get_recent_diagnostics(limit: int = 40, db_path: Optional[str] = None) -> list[dict[str, Any]]:
    init_db(db_path)
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT * FROM diagnostics ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


def get_source_summaries(db_path: Optional[str] = None) -> dict[str, dict[str, Any]]:
    init_db(db_path)
    sources = [
        "open_meteo",
        "nk_date_list",
        "nk_race_list",
        "nk_shutuba_past",
        "nk_odds",
        "nk_result",
        "jbis",
    ]
    out: dict[str, dict[str, Any]] = {}
    with get_conn(db_path) as conn:
        for src in sources:
            last = conn.execute(
                "SELECT at, status, ok, message FROM diagnostics WHERE source = ? ORDER BY id DESC LIMIT 1", (src,)
            ).fetchone()
            last_ok = conn.execute(
                "SELECT at FROM diagnostics WHERE source = ? AND ok = 1 ORDER BY id DESC LIMIT 1", (src,)
            ).fetchone()
            out[src] = {
                "lastAt": last["at"] if last else None,
                "lastStatus": last["status"] if last else None,
                "lastOk": bool(last["ok"]) if last else None,
                "lastMessage": last["message"] if last else None,
                "lastSuccessAt": last_ok["at"] if last_ok else None,
            }
    return out


def get_gate(db_path: Optional[str] = None) -> dict[str, Any]:
    g = kv_get("fetch_gate", default=None, db_path=db_path)
    if not isinstance(g, dict):
        return {"lastAt": 0, "backoffUntil": 0, "reason": ""}
    return {
        "lastAt": int(g.get("lastAt", 0) or 0),
        "backoffUntil": int(g.get("backoffUntil", 0) or 0),
        "reason": str(g.get("reason", "") or ""),
    }


def save_gate(gate: dict[str, Any], db_path: Optional[str] = None) -> None:
    kv_set("fetch_gate", gate, db_path=db_path)
