from __future__ import annotations

import csv
import io
import sqlite3
from dataclasses import dataclass
from typing import Any

IN_ALIASES = {"in", "masuk", "inbound", "receipt", "terima", "return", "retur", "restock"}
OUT_ALIASES = {"out", "keluar", "outbound", "issue", "kirim", "sale", "jual", "waste", "rusak"}


@dataclass
class MutationRow:
    sku: str
    signed_qty: float
    direction: str
    ref: str = ""
    note: str = ""


def parse_mutations_csv(data: bytes | str) -> list[MutationRow]:
    text = data.decode("utf-8-sig", errors="replace") if isinstance(data, bytes) else data
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV mutasi kosong atau tidak memiliki header.")

    headers = {h.strip().lower(): h for h in reader.fieldnames if h}
    sku_col = next((headers[k] for k in ("sku", "kode", "kode_barang", "item_code") if k in headers), None)
    qty_col = next((headers[k] for k in ("qty", "jumlah", "mutasi", "stok") if k in headers), None)
    dir_col = next((headers[k] for k in ("direction", "arah", "tipe", "type", "jenis") if k in headers), None)

    if not sku_col or not qty_col:
        raise ValueError("CSV mutasi wajib punya kolom sku/kode dan qty/jumlah.")

    rows: list[MutationRow] = []
    for raw in reader:
        sku = (raw.get(sku_col) or "").strip().upper()
        if not sku:
            continue
        raw_qty = (raw.get(qty_col) or "0").strip().replace(",", ".")
        qty = float(raw_qty)

        direction = (raw.get(dir_col) or "").strip().lower() if dir_col else ""
        if direction in IN_ALIASES:
            signed = abs(qty)
            norm_dir = "in"
        elif direction in OUT_ALIASES:
            signed = -abs(qty)
            norm_dir = "out"
        else:
            signed = qty
            norm_dir = "in" if qty >= 0 else "out"

        ref = (raw.get("ref") or raw.get("no_bukti") or "").strip()
        note = (raw.get("note") or raw.get("catatan") or "").strip()
        rows.append(MutationRow(sku=sku, signed_qty=signed, direction=norm_dir, ref=ref, note=note))

    return rows


def _load_snapshot_map(conn: sqlite3.Connection, snapshot_id: int) -> dict[str, dict[str, Any]]:
    conn.row_factory = sqlite3.Row
    cur = conn.execute(
        "SELECT sku, item_name AS name, qty, unit_cost AS unit_cost, location AS location FROM stock_snapshot_rows WHERE snapshot_id = ?",
        (snapshot_id,),
    )
    out: dict[str, dict[str, Any]] = {}
    for r in cur.fetchall():
        out[r["sku"]] = {
            "sku": r["sku"],
            "name": r["name"],
            "qty": float(r["qty"] or 0.0),
            "unit_cost": float(r["unit_cost"] or 0.0),
            "location": r["location"] or "",
        }
    return out




def _assert_snapshot_exists(conn: Any, snapshot_id: int, label: str) -> None:
    row = conn.execute(
        "SELECT 1 FROM stock_snapshots WHERE id = ? LIMIT 1",
        (snapshot_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"{label} snapshot_id={snapshot_id} tidak ditemukan.")

def reconcile_snapshots(
    conn: sqlite3.Connection,
    base_snapshot_id: int,
    target_snapshot_id: int,
    mutations: list[MutationRow],
    tolerance: float = 1e-6,
) -> dict[str, Any]:
    _assert_snapshot_exists(conn, base_snapshot_id, 'Base')
    _assert_snapshot_exists(conn, target_snapshot_id, 'Target')
    base_map = _load_snapshot_map(conn, base_snapshot_id)
    target_map = _load_snapshot_map(conn, target_snapshot_id)

    mut_by_sku: dict[str, dict[str, Any]] = {}
    for m in mutations:
        entry = mut_by_sku.setdefault(
            m.sku,
            {"in_qty": 0.0, "out_qty": 0.0, "net_qty": 0.0, "count": 0, "refs": []},
        )
        if m.signed_qty >= 0:
            entry["in_qty"] += m.signed_qty
        else:
            entry["out_qty"] += abs(m.signed_qty)
        entry["net_qty"] += m.signed_qty
        entry["count"] += 1
        if m.ref and m.ref not in entry["refs"]:
            entry["refs"].append(m.ref)

    all_skus = sorted(set(base_map) | set(target_map) | set(mut_by_sku))
    items: list[dict[str, Any]] = []
    counts = {"reconciled": 0, "partial_match": 0, "no_mutation_log": 0, "orphan_mutation": 0}

    for sku in all_skus:
        b = base_map.get(sku)
        t = target_map.get(sku)
        mut = mut_by_sku.get(sku, {"in_qty": 0.0, "out_qty": 0.0, "net_qty": 0.0, "count": 0, "refs": []})

        base_qty = b["qty"] if b else 0.0
        target_qty = t["qty"] if t else 0.0
        actual_delta = target_qty - base_qty
        expected_target_qty = base_qty + mut["net_qty"]
        unexplained_delta = target_qty - expected_target_qty

        if abs(unexplained_delta) <= tolerance:
            if b is None and t is None and mut["count"] > 0:
                status = "orphan_mutation"
            else:
                status = "reconciled"
        elif mut["count"] == 0:
            status = "no_mutation_log"
        else:
            status = "partial_match"

        counts[status] += 1
        items.append(
            {
                "sku": sku,
                "name": (t or b or {}).get("name", ""),
                "base_qty": base_qty,
                "target_qty": target_qty,
                "actual_delta": actual_delta,
                "in_qty": mut["in_qty"],
                "out_qty": mut["out_qty"],
                "net_mutation": mut["net_qty"],
                "expected_target_qty": expected_target_qty,
                "unexplained_delta": unexplained_delta,
                "mutation_count": mut["count"],
                "refs": mut["refs"],
                "status": status,
            }
        )

    return {
        "base_snapshot_id": base_snapshot_id,
        "target_snapshot_id": target_snapshot_id,
        "summary": {
            "total_skus": len(items),
            **counts,
            "total_unexplained_abs": sum(abs(x["unexplained_delta"]) for x in items),
        },
        "items": items,
    }


def reconcile_to_json(report: dict[str, Any], indent: int = 2) -> str:
    import json

    return json.dumps(report, ensure_ascii=False, indent=indent)




def _sanitize_csv_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text

def reconcile_to_csv(report: dict[str, Any]) -> str:
    buf = io.StringIO()
    fieldnames = [
        "sku",
        "name",
        "base_qty",
        "target_qty",
        "actual_delta",
        "in_qty",
        "out_qty",
        "net_mutation",
        "expected_target_qty",
        "unexplained_delta",
        "mutation_count",
        "refs",
        "status",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for row in report.get("items", []):
        out_row = {k: row.get(k, "") for k in fieldnames}
        refs = out_row["refs"]
        if isinstance(refs, list):
            out_row["refs"] = "|".join(str(x) for x in refs)
        writer.writerow({k: _sanitize_csv_cell(v) for k, v in out_row.items()})
    return buf.getvalue()
