from __future__ import annotations

import argparse
import os
from pathlib import Path
import sqlite3

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;

CREATE TABLE IF NOT EXISTS stock_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_name TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    file_sha256 TEXT NOT NULL UNIQUE,
    row_count INTEGER NOT NULL,
    total_qty REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS stock_snapshot_rows (
    snapshot_id INTEGER NOT NULL,
    sku TEXT NOT NULL,
    item_name TEXT NOT NULL,
    qty REAL NOT NULL,
    unit_cost REAL,
    location TEXT,
    row_hash TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, sku),
    FOREIGN KEY (snapshot_id) REFERENCES stock_snapshots(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS stock_audit_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    base_snapshot_id INTEGER NOT NULL,
    target_snapshot_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    findings_json TEXT NOT NULL,
    FOREIGN KEY (base_snapshot_id) REFERENCES stock_snapshots(id),
    FOREIGN KEY (target_snapshot_id) REFERENCES stock_snapshots(id)
);

CREATE INDEX IF NOT EXISTS idx_snapshot_rows_name
    ON stock_snapshot_rows(snapshot_id, item_name);

CREATE INDEX IF NOT EXISTS idx_snapshots_source_time
    ON stock_snapshots(source_name, captured_at DESC);
"""


def get_db_path(explicit_path: str | Path | None = None) -> Path:
    if explicit_path:
        return Path(explicit_path)
    env_path = os.environ.get("STOCK_AUDIT_DB") or os.environ.get("SQLITE_DB_PATH")
    if env_path:
        return Path(env_path)
    return Path(__file__).resolve().parents[2] / "data" / "stock_audit.db"


def init_sqlite(db_path: str | Path | None = None) -> Path:
    path = get_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="Inisialisasi skema SQLite untuk stock_audit.")
    parser.add_argument("--db", dest="db_path", default=None, help="Path file SQLite target")
    args = parser.parse_args()
    path = init_sqlite(args.db_path)
    print(f"SQLite stock_audit siap: {path}")


if __name__ == "__main__":
    main()
