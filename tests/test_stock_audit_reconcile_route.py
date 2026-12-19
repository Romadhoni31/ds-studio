from __future__ import annotations

import io
import sqlite3
import unittest

from flask import Flask

from modules.stock_audit.init_db import SCHEMA_SQL
from modules.stock_audit.ingest import ingest_csv_stream
from modules.stock_audit.routes import stock_audit_bp


class StockAuditReconcileRouteTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

        app = Flask(__name__)
        app.config["TESTING"] = True
        app.config["STOCK_AUDIT_DB_CONN"] = self.conn
        app.register_blueprint(stock_audit_bp, url_prefix="/audit")
        self.client = app.test_client()

        base_csv = b"sku,nama,qty,harga\nSKU-01,Kursi,10,100000\n"
        target_csv = b"sku,nama,qty,harga\nSKU-01,Kursi,13,100000\n"
        self.base = ingest_csv_stream(self.conn, io.BytesIO(base_csv), source_name="gudang")
        self.target = ingest_csv_stream(self.conn, io.BytesIO(target_csv), source_name="gudang")

    def tearDown(self) -> None:
        self.conn.close()

    def test_post_reconcile_json_mutations(self) -> None:
        resp = self.client.post(
            "/audit/reconcile",
            json={
                "base_snapshot_id": self.base.snapshot_id,
                "target_snapshot_id": self.target.snapshot_id,
                "mutations": [
                    {"sku": "SKU-01", "direction": "masuk", "qty": 5, "ref": "IN-1"},
                    {"sku": "SKU-01", "direction": "keluar", "qty": 2, "ref": "OUT-1"},
                ],
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["summary"]["reconciled"], 1)

    def test_post_reconcile_missing_ids(self) -> None:
        resp = self.client.post("/audit/reconcile", json={})
        self.assertEqual(resp.status_code, 400)


if __name__ == "__main__":
    unittest.main()
