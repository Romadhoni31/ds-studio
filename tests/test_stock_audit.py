from __future__ import annotations

import io
import sqlite3
import unittest

from modules.stock_audit.diff_engine import find_near_duplicate_names, run_stock_diff
from modules.stock_audit.ingest import IngestError, ingest_csv_stream
from modules.stock_audit.init_db import SCHEMA_SQL


class StockAuditTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.close()

    def test_ingest_aliases_and_aggregation(self) -> None:
        csv_data = (
            "kode,nama_barang,stok,hpp,lokasi\n"
            "sku-01,Kursi Kayu,10,250000,Rak A\n"
            "SKU-01 ,Kursi Kayu,5,250000,Rak A\n"
            "SKU-02,Meja Lipat,3,400000,Rak B\n"
        ).encode("utf-8")

        res = ingest_csv_stream(self.conn, io.BytesIO(csv_data), source_name="gudang_a")
        self.assertFalse(res.deduplicated)
        self.assertEqual(res.row_count, 2)
        self.assertEqual(res.total_qty, 18.0)

        row = self.conn.execute(
            "SELECT qty FROM stock_snapshot_rows WHERE snapshot_id = ? AND sku = ?",
            (res.snapshot_id, "SKU-01"),
        ).fetchone()
        self.assertEqual(row[0], 15.0)

    def test_ingest_deduplication_sha256(self) -> None:
        csv_data = b"sku,nama,qty\nSKU-01,Barang A,4\n"
        first = ingest_csv_stream(self.conn, io.BytesIO(csv_data), source_name="gudang_a")
        second = ingest_csv_stream(self.conn, io.BytesIO(csv_data), source_name="gudang_a")

        self.assertFalse(first.deduplicated)
        self.assertTrue(second.deduplicated)
        self.assertEqual(first.snapshot_id, second.snapshot_id)

    def test_ingest_missing_required_column(self) -> None:
        bad_csv = b"kode,nama\nSKU-01,Kursi\n"
        with self.assertRaises(IngestError):
            ingest_csv_stream(self.conn, io.BytesIO(bad_csv), source_name="gudang_a")

    def test_run_stock_diff_findings(self) -> None:
        base_csv = (
            "sku,nama,qty,harga,lokasi\n"
            "SKU-01,Kursi Kayu,10,250000,Rak A\n"
            "SKU-02,Meja Lipat,5,400000,Rak B\n"
            "SKU-04,Lampu Tidur,8,100000,Rak D\n"
        ).encode("utf-8")
        target_csv = (
            "sku,nama,qty,harga,lokasi\n"
            "SKU-01,Kursi Kayu,4,250000,Rak A\n"
            "SKU-03,Lemari Kecil,2,900000,Rak C\n"
            "SKU-04,Lampu Tidur,8,150000,Rak D\n"
        ).encode("utf-8")

        base = ingest_csv_stream(self.conn, io.BytesIO(base_csv), source_name="gudang_a")
        target = ingest_csv_stream(self.conn, io.BytesIO(target_csv), source_name="gudang_a")

        result = run_stock_diff(
            self.conn,
            base.snapshot_id,
            target.snapshot_id,
            {"abs_qty_delta_flag": 50.0, "pct_delta_flag": 0.35, "cost_drift_flag": 0.15},
        )
        summary = result["summary"]
        kinds_by_sku: dict[str, set[str]] = {}
        for f in result["findings"]:
            kinds_by_sku.setdefault(f["sku"], set()).add(f["kind"])

        self.assertEqual(summary["added"], 1)
        self.assertEqual(summary["removed"], 1)
        self.assertEqual(summary["changed"], 2)
        self.assertIn("qty_jump", kinds_by_sku["SKU-01"])
        self.assertIn("missing_in_target", kinds_by_sku["SKU-02"])
        self.assertIn("added_in_target", kinds_by_sku["SKU-03"])
        self.assertIn("cost_drift", kinds_by_sku["SKU-04"])

    def test_near_duplicate_names(self) -> None:
        rows = [
            ("SKU-01", "Kursi Kayu Jati"),
            ("SKU-02", "Kursi Kayu Jatti"),
            ("SKU-03", "Meja Besi"),
        ]
        pairs = find_near_duplicate_names(rows, threshold=0.86)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["sku_a"], "SKU-01")
        self.assertEqual(pairs[0]["sku_b"], "SKU-02")


if __name__ == "__main__":
    unittest.main()
