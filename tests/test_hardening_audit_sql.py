from __future__ import annotations

import io
import sqlite3
import unittest

from flask import Flask

from modules.sql_guard.guard import QueryGuardError, guard_sql
from modules.sql_guard.routes import sql_guard_bp
from modules.stock_audit.ingest import ingest_csv_stream
from modules.stock_audit.init_db import SCHEMA_SQL
from modules.stock_audit.reconcile import reconcile_to_csv
from modules.stock_audit.routes import stock_audit_bp


class HardeningAuditSqlTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

        self.app = Flask(__name__)
        self.app.config["TESTING"] = True
        self.app.config["STOCK_AUDIT_DB_CONN"] = self.conn
        self.app.config["SQL_GUARD_DB_CONN"] = self.conn
        self.app.register_blueprint(stock_audit_bp, url_prefix="/audit")
        self.app.register_blueprint(sql_guard_bp, url_prefix="/sql")
        self.client = self.app.test_client()

        base = ingest_csv_stream(self.conn, io.BytesIO(b"sku,nama,qty,harga\n=SKU,Kursi,10,100000\n"), "g")
        target = ingest_csv_stream(self.conn, io.BytesIO(b"sku,nama,qty,harga\n=SKU,Kursi,10,100000\n"), "g")
        self.base_id = base.snapshot_id
        self.target_id = target.snapshot_id

    def tearDown(self) -> None:
        self.conn.close()

    def test_snapshot_not_found_returns_404(self) -> None:
        resp = self.client.post(
            "/audit/reconcile",
            json={"base_snapshot_id": 999, "target_snapshot_id": self.target_id, "mutations": []},
        )
        self.assertEqual(resp.status_code, 404)

    def test_csv_formula_injection_is_escaped(self) -> None:
        csv_out = reconcile_to_csv(
            {
                "items": [
                    {"sku": "=CMD()", "name": "+SUM(1)", "base_qty": 1, "target_qty": 1, "refs": ["@ref"]}
                ]
            }
        )
        self.assertIn("'=CMD()", csv_out)
        self.assertIn("'+SUM(1)", csv_out)
        self.assertIn("'@ref", csv_out)

    def test_explain_blocked_by_sql_guard(self) -> None:
        with self.assertRaises(QueryGuardError):
            guard_sql("EXPLAIN QUERY PLAN SELECT 1")

        resp = self.client.post("/sql/query", json={"sql": "EXPLAIN SELECT 1"})
        self.assertEqual(resp.status_code, 400)


if __name__ == "__main__":
    unittest.main()
