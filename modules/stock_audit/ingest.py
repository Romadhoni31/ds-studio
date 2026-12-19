from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import io
from pathlib import Path
import sqlite3
from typing import BinaryIO

from .diff_engine import compute_row_hash, normalize_sku

HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "sku": ("sku", "kode", "kode_barang", "code", "item_code", "part_no"),
    "item_name": ("nama", "item_name", "name", "nama_barang", "deskripsi", "product"),
    "qty": ("qty", "stok", "stock", "jumlah", "quantity", "saldo"),
    "unit_cost": ("unit_cost", "hpp", "harga", "cost", "harga_satuan", "price"),
    "location": ("location", "lokasi", "rak", "gudang", "bin", "area"),
}


class IngestError(ValueError):
    """Error validasi format atau isi CSV."""


@dataclass
class IngestResult:
    snapshot_id: int
    source_name: str
    row_count: int
    total_qty: float
    file_sha256: str
    deduplicated: bool
    skipped_rows: int


def _normalize_headers(fieldnames: list[str] | None) -> dict[str, str]:
    if not fieldnames:
        raise IngestError("Header CSV kosong atau tidak terbaca.")

    cleaned = {h.strip().lstrip("\ufeff").lower(): h for h in fieldnames if h}
    mapping: dict[str, str] = {}

    for canonical, aliases in HEADER_ALIASES.items():
        for alias in aliases:
            if alias in cleaned:
                mapping[canonical] = cleaned[alias]
                break

    missing = [col for col in ("sku", "item_name", "qty") if col not in mapping]
    if missing:
        raise IngestError(f"Kolom wajib tidak ditemukan: {', '.join(missing)}")

    return mapping


def _parse_float(raw: str | None, default: float | None = None) -> float | None:
    if raw is None:
        return default
    text = raw.strip().replace(",", ".")
    if text == "" or text.lower() in {"na", "n/a", "null", "-"}:
        return default
    try:
        return float(text)
    except ValueError as exc:
        raise IngestError(f"Nilai numerik tidak valid: '{raw}'") from exc


def ingest_csv_stream(
    conn: sqlite3.Connection,
    stream: BinaryIO,
    source_name: str,
    archive_dir: Path | None = None,
    filename: str | None = None,
    batch_size: int = 500,
) -> IngestResult:
    source_clean = (source_name or "default_source").strip()[:100]
    if not source_clean:
        raise IngestError("source_name tidak boleh kosong.")

    raw_bytes = stream.read()
    if not raw_bytes:
        raise IngestError("File CSV kosong.")

    file_sha256 = hashlib.sha256(raw_bytes).hexdigest()

    existing = conn.execute(
        "SELECT id, source_name, row_count, total_qty FROM stock_snapshots WHERE file_sha256 = ?",
        (file_sha256,),
    ).fetchone()
    if existing:
        return IngestResult(
            snapshot_id=existing[0],
            source_name=existing[1],
            row_count=existing[2],
            total_qty=float(existing[3]),
            file_sha256=file_sha256,
            deduplicated=True,
            skipped_rows=0,
        )

    text_data = None
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            text_data = raw_bytes.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text_data is None:
        raise IngestError("Encoding file CSV tidak didukung.")

    sample = text_data[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel

    reader = csv.DictReader(io.StringIO(text_data), dialect=dialect)
    header_map = _normalize_headers(reader.fieldnames)

    aggregated: dict[str, dict] = {}
    skipped_rows = 0

    for row in reader:
        raw_sku = row.get(header_map["sku"], "")
        sku = normalize_sku(raw_sku)
        if not sku:
            skipped_rows += 1
            continue

        item_name = (row.get(header_map["item_name"]) or "").strip() or sku
        qty = _parse_float(row.get(header_map["qty"]), default=None)
        if qty is None:
            skipped_rows += 1
            continue

        cost_col = header_map.get("unit_cost")
        unit_cost = _parse_float(row.get(cost_col), default=None) if cost_col else None

        loc_col = header_map.get("location")
        location = (row.get(loc_col) or "").strip() or None if loc_col else None

        if sku in aggregated:
            entry = aggregated[sku]
            entry["qty"] += qty
            if unit_cost is not None:
                entry["unit_cost"] = unit_cost
            if location:
                entry["location"] = location
            if item_name != sku:
                entry["item_name"] = item_name
        else:
            aggregated[sku] = {
                "sku": sku,
                "item_name": item_name,
                "qty": qty,
                "unit_cost": unit_cost,
                "location": location,
            }

    if not aggregated:
        raise IngestError("Tidak ada baris stok valid yang berhasil diproses.")

    captured_at = datetime.now(timezone.utc).isoformat()
    total_qty = sum(item["qty"] for item in aggregated.values())

    if archive_dir is not None:
        archive_dir.mkdir(parents=True, exist_ok=True)
        safe_suffix = Path(filename or "snapshot.csv").suffix or ".csv"
        archive_path = archive_dir / f"{file_sha256[:16]}{safe_suffix}"
        if not archive_path.exists():
            archive_path.write_bytes(raw_bytes)

    with conn:
        cur = conn.execute(
            """
            INSERT INTO stock_snapshots (source_name, captured_at, file_sha256, row_count, total_qty)
            VALUES (?, ?, ?, ?, ?)
            """,
            (source_clean, captured_at, file_sha256, len(aggregated), total_qty),
        )
        snapshot_id = int(cur.lastrowid)

        rows_payload = []
        for item in aggregated.values():
            row_hash = compute_row_hash(
                item["sku"],
                item["item_name"],
                item["qty"],
                item["unit_cost"],
                item["location"],
            )
            rows_payload.append(
                (
                    snapshot_id,
                    item["sku"],
                    item["item_name"],
                    item["qty"],
                    item["unit_cost"],
                    item["location"],
                    row_hash,
                )
            )
            if len(rows_payload) >= batch_size:
                conn.executemany(
                    """
                    INSERT INTO stock_snapshot_rows
                        (snapshot_id, sku, item_name, qty, unit_cost, location, row_hash)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows_payload,
                )
                rows_payload.clear()

        if rows_payload:
            conn.executemany(
                """
                INSERT INTO stock_snapshot_rows
                    (snapshot_id, sku, item_name, qty, unit_cost, location, row_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                rows_payload,
            )

    return IngestResult(
        snapshot_id=snapshot_id,
        source_name=source_clean,
        row_count=len(aggregated),
        total_qty=total_qty,
        file_sha256=file_sha256,
        deduplicated=False,
        skipped_rows=skipped_rows,
    )
