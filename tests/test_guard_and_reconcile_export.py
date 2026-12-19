from __future__ import annotations

import io
import sqlite3
import unittest

from flask import Flask

from modules.sql_guard.routes import sql_guard_bp
from modules.stock_audit.ingest import ingest_csv_stream
from modules.stock_audit.init_db import SCHEMA_SQL
from modules.stock_audit.routes import stock_audit_bp


class GuardAndReconcileExportTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

        app = Flask(__name__)
        app.config["TESTING"] = True
        app.config["STOCK_AUDIT_DB_CONN"] = self.conn
        app.config["SQL_GUARD_DB_CONN"] = self.conn
        app.register_blueprint(stock_audit_bp, url_prefix="/audit")
        app.register_blueprint(sql_guard_bp, url_prefix="/sql")
        self.client = app.test_client()

        base = ingest_csv_stream(self.conn, io.BytesIO(b"sku,nama,qty,harga\nSKU-01,Kursi,10,100000\n"), "g")
        target = ingest_csv_stream(self.conn, io.BytesIO(b"sku,nama,qty,harga\nSKU-01,Kursi,13,100000\n"), "g")
        self.base_id = base.snapshot_id
        self.target_id = target.snapshot_id

    def tearDown(self) -> None:
        self.conn.close()

    def test_reconcile_export_csv_and_json(self) -> None:
        body = {
            "base_snapshot_id": self.base_id,
            "target_snapshot_id": self.target_id,
            "mutations": [{"sku": "SKU-01", "direction": "masuk", "qty": 3, "ref": "IN-9"}],
        }
        r_json = self.client.post("/audit/reconcile?format=json", json=body)
        self.assertEqual(r_json.status_code, 200)
        self.assertEqual(r_json.get_json()["summary"]["reconciled"], 1)

        r_csv = self.client.post("/audit/reconcile?format=csv", json=body)
        self.assertEqual(r_csv.status_code, 200)
        self.assertIn("text/csv", r_csv.content_type)
        text = r_csv.get_data(as_text=True)
        self.assertIn("sku,name,base_qty,target_qty", text)
        self.assertIn("SKU-01", text)

    def test_sql_query_endpoint_allows_select_and_blocks_write(self) -> None:
        ok = self.client.post("/sql/query", json={"sql": "SELECT sku, qty FROM stock_snapshot_rows", "limit": 1})
        self.assertEqual(ok.status_code, 200)
        data = ok.get_json()
        self.assertEqual(data["row_count"], 1)
        self.assertIn("LIMIT 1", data["guarded_sql"])

        bad = self.client.post("/sql/query", json={"sql": "DROP TABLE stock_snapshot_rows"})
        self.assertEqual(bad.status_code, 400)


if __name__ == "__main__":
    unittest.main()
