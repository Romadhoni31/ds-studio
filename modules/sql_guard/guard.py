from __future__ import annotations

import re

FORBIDDEN_KEYWORDS = {
    "INSERT",
    "UPDATE",
    "DELETE",
    "DROP",
    "ALTER",
    "CREATE",
    "TRUNCATE",
    "REPLACE",
    "ATTACH",
    "DETACH",
    "PRAGMA",
    "VACUUM",
    "REINDEX",
    "BEGIN",
    "COMMIT",
    "ROLLBACK",
    "SAVEPOINT",
    "RELEASE",
    "GRANT",
    "REVOKE",
    "EXPLAIN",
}

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
MAX_SQL_LENGTH = 8192


class QueryGuardError(ValueError):
    """Raised when a SQL query violates read-only or safety rules."""


def strip_sql_comments(sql: str) -> str:
    """Remove -- line comments and /* block comments */ outside string literals."""
    out: list[str] = []
    i = 0
    n = len(sql)
    in_single = False
    in_double = False

    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""

        if in_single:
            out.append(ch)
            if ch == "'" and nxt == "'":
                out.append(nxt)
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue

        if in_double:
            out.append(ch)
            if ch == '"' and nxt == '"':
                out.append(nxt)
                i += 2
                continue
            if ch == '"':
                in_double = False
            i += 1
            continue

        if ch == "'":
            in_single = True
            out.append(ch)
            i += 1
        elif ch == '"':
            in_double = True
            out.append(ch)
            i += 1
        elif ch == "-" and nxt == "-":
            while i < n and sql[i] != "\n":
                i += 1
            out.append(" ")
        elif ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            i += 2
            out.append(" ")
        else:
            out.append(ch)
            i += 1

    return "".join(out)


def _validate_single_read_statement(cleaned: str) -> str:
    if len(cleaned) > MAX_SQL_LENGTH:
        raise QueryGuardError(f"Query SQL melebihi batas panjang ({MAX_SQL_LENGTH} karakter).")

    stripped = cleaned.strip().rstrip(";").strip()
    if not stripped:
        raise QueryGuardError("Query SQL kosong.")
    if ";" in stripped:
        raise QueryGuardError("Multi-statement SQL tidak diizinkan.")

    upper_head = re.sub(r"^\(+", "", stripped).lstrip().upper()
    if not (
        upper_head.startswith("SELECT ")
        or upper_head.startswith("SELECT\n")
        or upper_head.startswith("SELECT\t")
        or upper_head.startswith("WITH ")
        or upper_head.startswith("WITH\n")
        or upper_head.startswith("WITH\t")
    ):
        raise QueryGuardError("Hanya query SELECT atau WITH ... SELECT yang diizinkan.")

    no_literals = re.sub(r"'(?:''|[^'])*'", "''", stripped)
    for match in _TOKEN_RE.finditer(no_literals):
        token = match.group(0).upper()
        if token in FORBIDDEN_KEYWORDS:
            raise QueryGuardError(f"Keyword SQL terlarang terdeteksi: {token}.")

    return stripped


def enforce_limit(sql: str, default_limit: int = 200, max_limit: int = 1000) -> str:
    if default_limit <= 0 or max_limit <= 0:
        raise QueryGuardError("Batas LIMIT harus lebih besar dari 0.")
    effective_default = min(default_limit, max_limit)
    return f"SELECT * FROM ({sql}) AS _guarded_q LIMIT {effective_default}"


def guard_sql(sql: str, default_limit: int = 200, max_limit: int = 1000) -> str:
    cleaned = strip_sql_comments(sql)
    stmt = _validate_single_read_statement(cleaned)
    return enforce_limit(stmt, default_limit=default_limit, max_limit=max_limit)
