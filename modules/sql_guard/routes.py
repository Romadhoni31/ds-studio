from __future__ import annotations

import sqlite3
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request

from modules.sql_guard.guard import QueryGuardError, guard_sql

sql_guard_bp = Blueprint("sql_guard", __name__)


def _open_readonly_conn():
    injected = current_app.config.get("SQL_GUARD_DB_CONN")
    if injected is not None:
        return injected, False

    db_path = (
        current_app.config.get("SQL_GUARD_DB_PATH")
        or current_app.config.get("STOCK_AUDIT_DB_PATH")
        or "data/stock_audit.db"
    )
    path_obj = Path(db_path)
    if not path_obj.exists():
        return None, False

    # Buka URI read-only jika didukung SQLite; fallback ke koneksi biasa bila gagal.
    try:
        uri = f"{path_obj.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        return conn, True
    except sqlite3.Error:
        conn = sqlite3.connect(str(path_obj))
        return conn, True


@sql_guard_bp.post("/query")
def run_guarded_query():
    payload = request.get_json(silent=True) or {}
    sql = (payload.get("sql") or request.form.get("sql") or "").strip()

    try:
        default_limit = int(payload.get("limit") or request.args.get("limit") or 200)
        max_limit = int(current_app.config.get("SQL_GUARD_MAX_LIMIT", 1000))
    except (TypeError, ValueError):
        return jsonify({"error": "limit harus berupa integer."}), 400

    try:
        guarded_sql = guard_sql(sql, default_limit=default_limit, max_limit=max_limit)
    except QueryGuardError as exc:
        return jsonify({"error": str(exc)}), 400

    conn, own_conn = _open_readonly_conn()
    if conn is None:
        return jsonify({"error": "Database SQLite belum tersedia.", "guarded_sql": guarded_sql}), 404

    try:
        cur = conn.execute(guarded_sql)
        columns = [d[0] for d in (cur.description or [])]
        rows = [dict(zip(columns, r)) for r in cur.fetchall()]
        return jsonify(
            {
                "columns": columns,
                "row_count": len(rows),
                "guarded_sql": guarded_sql,
                "rows": rows,
            }
        ), 200
    except sqlite3.Error as exc:
        return jsonify({"error": f"SQLite error: {exc}", "guarded_sql": guarded_sql}), 400
    finally:
        if own_conn:
            conn.close()
