from __future__ import annotations

import sqlite3
import unittest

from modules.sql_guard import QueryGuardError, guard_sql


class SqlGuardTestCase(unittest.TestCase):
    def test_allows_select_and_applies_limit_on_sqlite(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE items (sku TEXT, qty INTEGER)")
        conn.executemany("INSERT INTO items VALUES (?, ?)", [(f"S{i}", i) for i in range(10)])

        guarded = guard_sql("SELECT sku, qty FROM items ORDER BY qty DESC", default_limit=3)
        rows = conn.execute(guarded).fetchall()
        conn.close()
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0], ("S9", 9))

    def test_allows_literal_containing_forbidden_word(self) -> None:
        guarded = guard_sql("SELECT * FROM audit_log WHERE note = 'DELETE check'", default_limit=50)
        self.assertIn("LIMIT 50", guarded)

    def test_blocks_mutations_and_multi_statement(self) -> None:
        for bad in [
            "DROP TABLE items",
            "SELECT 1; DELETE FROM items",
            "/* comment */ UPDATE items SET qty = 0",
            "PRAGMA table_info(items)",
            "",
        ]:
            with self.subTest(sql=bad):
                with self.assertRaises(QueryGuardError):
                    guard_sql(bad)


if __name__ == "__main__":
    unittest.main()
