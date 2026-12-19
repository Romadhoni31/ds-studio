from __future__ import annotations

import io
import sqlite3
import unittest

from modules.stock_audit.ingest import ingest_csv_stream
from modules.stock_audit.init_db import SCHEMA_SQL
from modules.stock_audit.reconcile import parse_mutations_csv, reconcile_snapshots


class StockAuditReconcileTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.close()

    def test_reconcile_in_out_and_unexplained_diff(self) -> None:
        base_csv = (
            "sku,nama,qty,harga\n"
            "SKU-01,Kursi,20,100000\n"
            "SKU-02,Meja,10,200000\n"
            "SKU-03,Lampu,5,50000\n"
        ).encode("utf-8")
        target_csv = (
            "sku,nama,qty,harga\n"
            "SKU-01,Kursi,23,100000\n"   # +5 masuk, -2 keluar => net +3 (cocok)
            "SKU-02,Meja,6,200000\n"     # -4 keluar, tapi mutasi cuma -2 => sisa -2
            "SKU-03,Lampu,2,50000\n"     # -3, tanpa log mutasi
        ).encode("utf-8")
        mut_csv = (
            "sku,arah,qty,ref\n"
            "SKU-01,masuk,5,IN-1\n"
            "SKU-01,keluar,2,OUT-1\n"
            "SKU-02,keluar,2,OUT-2\n"
        ).encode("utf-8")

        base = ingest_csv_stream(self.conn, io.BytesIO(base_csv), source_name="gudang")
        target = ingest_csv_stream(self.conn, io.BytesIO(target_csv), source_name="gudang")
        mutations = parse_mutations_csv(mut_csv)

        res = reconcile_snapshots(self.conn, base.snapshot_id, target.snapshot_id, mutations)
        by_sku = {row["sku"]: row for row in res["items"]}

        self.assertEqual(by_sku["SKU-01"]["status"], "reconciled")
        self.assertEqual(by_sku["SKU-01"]["unexplained_delta"], 0.0)
        self.assertEqual(by_sku["SKU-02"]["status"], "partial_match")
        self.assertEqual(by_sku["SKU-02"]["unexplained_delta"], -2.0)
        self.assertEqual(by_sku["SKU-03"]["status"], "no_mutation_log")
        self.assertEqual(by_sku["SKU-03"]["unexplained_delta"], -3.0)
        self.assertEqual(res["summary"]["reconciled"], 1)
        self.assertEqual(res["summary"]["partial_match"], 1)
        self.assertEqual(res["summary"]["no_mutation_log"], 1)

    def test_parse_mutations_csv_missing_required_cols(self) -> None:
        with self.assertRaises(ValueError):
            parse_mutations_csv("catatan\ntanpa sku dan qty\n")


if __name__ == "__main__":
    unittest.main()
