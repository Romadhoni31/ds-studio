from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import html
import json
from pathlib import Path
import sqlite3

from flask import Blueprint, Response, current_app, jsonify, request
from werkzeug.utils import secure_filename

from .diff_engine import find_near_duplicate_names, run_stock_diff
from .ingest import IngestError, ingest_csv_stream
from .init_db import get_db_path, init_sqlite

stock_audit_bp = Blueprint("stock_audit", __name__)

MAX_UPLOAD_BYTES = 25 * 1024 * 1024


def _connect() -> sqlite3.Connection:
    db_cfg = current_app.config.get("STOCK_AUDIT_DB_PATH")
    db_path = get_db_path(db_cfg)
    if not db_path.exists():
        init_sqlite(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.row_factory = sqlite3.Row
    return conn


def _archive_dir() -> Path:
    custom = current_app.config.get("STOCK_AUDIT_ARCHIVE_DIR")
    if custom:
        return Path(custom)
    return Path(__file__).resolve().parents[2] / "data" / "stock_snapshots"


def _render_markdown(run_row: sqlite3.Row, summary: dict, findings: list[dict]) -> str:
    lines = [
        f"# Audit Stok Run #{run_row['id']}",
        f"- Base Snapshot: `{run_row['base_snapshot_id']}`",
        f"- Target Snapshot: `{run_row['target_snapshot_id']}`",
        f"- Dibuat: `{run_row['created_at']}`",
        "",
        "## Ringkasan",
        f"- Total SKU: **{summary.get('total_skus', 0)}**",
        f"- Added: {summary.get('added', 0)} | Removed: {summary.get('removed', 0)} | "
        f"Changed: {summary.get('changed', 0)} | Unchanged: {summary.get('unchanged', 0)}",
        f"- Total Temuan: **{summary.get('findings_total', 0)}**",
        "",
        "## Temuan Anomali",
    ]
    if not findings:
        lines.append("_Tidak ada anomali terdeteksi._")
        return "\n".join(lines)

    lines.append("| SKU | Jenis | Severity | Base | Target | Delta | Detail |")
    lines.append("| --- | --- | --- | ---: | ---: | ---: | --- |")
    for f in findings:
        b_qty = "" if f.get("base_qty") is None else f"{f['base_qty']:.2f}"
        t_qty = "" if f.get("target_qty") is None else f"{f['target_qty']:.2f}"
        d_qty = "" if f.get("delta_qty") is None else f"{f['delta_qty']:+.2f}"
        lines.append(
            f"| `{f['sku']}` | {f['kind']} | {f['severity']} | {b_qty} | {t_qty} | {d_qty} | {f['detail']} |"
        )
    return "\n".join(lines)


def _render_single_file_html(run_row: sqlite3.Row, summary: dict, findings: list[dict]) -> str:
    rows_html = []
    for f in findings:
        b_qty = "" if f.get("base_qty") is None else f"{f['base_qty']:.2f}"
        t_qty = "" if f.get("target_qty") is None else f"{f['target_qty']:.2f}"
        d_qty = "" if f.get("delta_qty") is None else f"{f['delta_qty']:+.2f}"
        rows_html.append(
            "<tr>"
            f"<td><code>{html.escape(str(f['sku']))}</code></td>"
            f"<td>{html.escape(str(f['kind']))}</td>"
            f"<td>{html.escape(str(f['severity']))}</td>"
            f"<td>{b_qty}</td>"
            f"<td>{t_qty}</td>"
            f"<td>{d_qty}</td>"
            f"<td>{html.escape(str(f['detail']))}</td>"
            "</tr>"
        )
    body_rows = "\n".join(rows_html) or "<tr><td colspan='7'>Tidak ada anomali.</td></tr>"
    return f"""<!doctype html>
<html lang="id">
<head>
  <meta charset="utf-8">
  <title>Audit Stok Run #{run_row['id']}</title>
  <style>
    body {{ font-family: system-ui, sans-serif; margin: 24px; color: #111; }}
    table {{ border-collapse: collapse; width: 100%; font-size: 14px; }}
    th, td {{ border: 1px solid #ddd; padding: 8px; text-align: left; }}
    th {{ background: #f4f4f5; }}
  </style>
</head>
<body>
  <h1>Audit Stok Run #{run_row['id']}</h1>
  <p>Base: <strong>{run_row['base_snapshot_id']}</strong> &rarr; Target: <strong>{run_row['target_snapshot_id']}</strong> ({html.escape(run_row['created_at'])})</p>
  <p>Total SKU: {summary.get('total_skus', 0)} | Temuan: {summary.get('findings_total', 0)}</p>
  <table>
    <thead>
      <tr><th>SKU</th><th>Jenis</th><th>Severity</th><th>Base</th><th>Target</th><th>Delta</th><th>Detail</th></tr>
    </thead>
    <tbody>{body_rows}</tbody>
  </table>
</body>
</html>"""


@stock_audit_bp.post("/snapshots")
def create_snapshot():
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return jsonify({"error": "Field multipart 'file' wajib diisi."}), 400

    safe_name = secure_filename(upload.filename)
    if not safe_name.lower().endswith(".csv"):
        return jsonify({"error": "Hanya file .csv yang didukung."}), 400

    upload.stream.seek(0, 2)
    size = upload.stream.tell()
    upload.stream.seek(0)
    if size > MAX_UPLOAD_BYTES:
        return jsonify({"error": "Ukuran file melebihi batas 25 MB."}), 413

    source_name = request.form.get("source_name") or "default_source"

    try:
        with _connect() as conn:
            result = ingest_csv_stream(
                conn=conn,
                stream=upload.stream,
                source_name=source_name,
                archive_dir=_archive_dir(),
                filename=safe_name,
            )
    except IngestError as exc:
        return jsonify({"error": str(exc)}), 400

    status_code = 200 if result.deduplicated else 201
    return jsonify(asdict(result)), status_code


@stock_audit_bp.get("/snapshots")
def list_snapshots():
    source_name = request.args.get("source_name")
    try:
        limit = min(max(int(request.args.get("limit", 50)), 1), 200)
    except ValueError:
        return jsonify({"error": "Parameter limit harus berupa integer."}), 400

    sql = """
        SELECT id, source_name, captured_at, file_sha256, row_count, total_qty
        FROM stock_snapshots
    """
    params: list[object] = []
    if source_name:
        sql += " WHERE source_name = ?"
        params.append(source_name.strip())
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)

    with _connect() as conn:
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

    return jsonify({"items": rows})


@stock_audit_bp.post("/diff")
def create_diff_run():
    payload = request.get_json(silent=True) or {}
    base_id = payload.get("base_id")
    target_id = payload.get("target_id")
    thresholds = payload.get("thresholds") or {}

    if not isinstance(base_id, int) or not isinstance(target_id, int):
        return jsonify({"error": "base_id dan target_id wajib berupa integer."}), 400
    if base_id == target_id:
        return jsonify({"error": "base_id dan target_id tidak boleh sama."}), 400

    with _connect() as conn:
        exists_base = conn.execute("SELECT 1 FROM stock_snapshots WHERE id = ?", (base_id,)).fetchone()
        exists_target = conn.execute("SELECT 1 FROM stock_snapshots WHERE id = ?", (target_id,)).fetchone()
        if not exists_base or not exists_target:
            return jsonify({"error": "Snapshot base atau target tidak ditemukan."}), 404

        diff_result = run_stock_diff(conn, base_id, target_id, thresholds)
        created_at = datetime.now(timezone.utc).isoformat()
        summary_json = json.dumps(diff_result["summary"], ensure_ascii=False)
        findings_json = json.dumps(diff_result["findings"], ensure_ascii=False)

        with conn:
            cur = conn.execute(
                """
                INSERT INTO stock_audit_runs
                    (base_snapshot_id, target_snapshot_id, created_at, summary_json, findings_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (base_id, target_id, created_at, summary_json, findings_json),
            )
            run_id = int(cur.lastrowid)

    return jsonify(
        {
            "run_id": run_id,
            "created_at": created_at,
            "summary": diff_result["summary"],
            "anomalies": diff_result["findings"],
        }
    ), 201


@stock_audit_bp.get("/runs/<int:run_id>")
def get_audit_run(run_id: int):
    fmt = (request.args.get("format") or "json").lower()

    with _connect() as conn:
        row = conn.execute("SELECT * FROM stock_audit_runs WHERE id = ?", (run_id,)).fetchone()

    if row is None:
        return jsonify({"error": "Audit run tidak ditemukan."}), 404

    summary = json.loads(row["summary_json"])
    findings = json.loads(row["findings_json"])

    if fmt == "json":
        return jsonify(
            {
                "run_id": row["id"],
                "base_snapshot_id": row["base_snapshot_id"],
                "target_snapshot_id": row["target_snapshot_id"],
                "created_at": row["created_at"],
                "summary": summary,
                "anomalies": findings,
            }
        )
    if fmt == "md":
        return Response(_render_markdown(row, summary, findings), mimetype="text/markdown; charset=utf-8")
    if fmt == "html":
        return Response(_render_single_file_html(row, summary, findings), mimetype="text/html; charset=utf-8")

    return jsonify({"error": "Format tidak didukung. Gunakan json, md, atau html."}), 400


@stock_audit_bp.get("/near-duplicates")
def near_duplicates():
    snapshot_id = request.args.get("snapshot_id", type=int)
    if snapshot_id is None:
        return jsonify({"error": "Query parameter snapshot_id wajib diisi."}), 400

    try:
        threshold = float(request.args.get("threshold", 0.86))
    except ValueError:
        return jsonify({"error": "Parameter threshold harus berupa float."}), 400

    threshold = min(max(threshold, 0.0), 1.0)

    with _connect() as conn:
        snap = conn.execute("SELECT 1 FROM stock_snapshots WHERE id = ?", (snapshot_id,)).fetchone()
        if snap is None:
            return jsonify({"error": "Snapshot tidak ditemukan."}), 404

        rows = [
            (r["sku"], r["item_name"])
            for r in conn.execute(
                "SELECT sku, item_name FROM stock_snapshot_rows WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchall()
        ]

    pairs = find_near_duplicate_names(rows, threshold=threshold)
    return jsonify({"snapshot_id": snapshot_id, "threshold": threshold, "pairs": pairs})


def _load_mutations_from_request(req):
    from modules.stock_audit.reconcile import MutationRow, parse_mutations_csv

    if "mutations_file" in req.files and req.files["mutations_file"].filename:
        raw = req.files["mutations_file"].read()
        return parse_mutations_csv(raw)

    payload = req.get_json(silent=True) or {}
    if isinstance(payload.get("mutations_csv"), str) and payload["mutations_csv"].strip():
        return parse_mutations_csv(payload["mutations_csv"])

    mutations = []
    for item in payload.get("mutations") or []:
        sku = str(item.get("sku", "")).strip().upper()
        if not sku:
            continue
        qty = float(item.get("qty", 0))
        direction = str(item.get("direction", "")).strip().lower()
        if direction in {"out", "keluar", "outbound", "issue", "kirim", "sale", "jual", "waste", "rusak"}:
            signed_qty = -abs(qty)
            norm_dir = "out"
        else:
            signed_qty = abs(qty) if direction in {"in", "masuk", "inbound", "return", "retur", "restock"} else qty
            norm_dir = "in" if signed_qty >= 0 else "out"
        mutations.append(
            MutationRow(
                sku=sku,
                signed_qty=signed_qty,
                direction=norm_dir,
                ref=str(item.get("ref", "")).strip(),
                note=str(item.get("note", "")).strip(),
            )
        )
    return mutations


@stock_audit_bp.post("/reconcile")
def audit_reconcile():
    from flask import current_app, jsonify, request
    from modules.stock_audit.reconcile import reconcile_snapshots

    req_json = request.get_json(silent=True) or {}
    form = request.form or {}

    try:
        base_id = int(form.get("base_snapshot_id") or req_json.get("base_snapshot_id"))
        target_id = int(form.get("target_snapshot_id") or req_json.get("target_snapshot_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "base_snapshot_id dan target_snapshot_id wajib berupa integer."}), 400

    tolerance_raw = form.get("tolerance") or req_json.get("tolerance") or 1e-6
    try:
        tolerance = float(tolerance_raw)
    except (TypeError, ValueError):
        return jsonify({"error": "tolerance harus berupa angka."}), 400

    try:
        mutations = _load_mutations_from_request(request)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    conn = current_app.config.get("STOCK_AUDIT_DB_CONN")
    own_conn = False
    if conn is None:
        import sqlite3
        db_path = current_app.config.get("STOCK_AUDIT_DB_PATH", "data/stock_audit.db")
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path)
        own_conn = True

    try:
        report = reconcile_snapshots(conn, base_id, target_id, mutations, tolerance=tolerance)
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
        fmt = (
            request.args.get("format")
            or form.get("format")
            or req_json.get("format")
            or ""
        ).strip().lower()
        if not fmt and "text/csv" in (request.headers.get("Accept") or "").lower():
            fmt = "csv"

        if fmt == "csv":
            from flask import Response
            from modules.stock_audit.reconcile import reconcile_to_csv

            csv_body = reconcile_to_csv(report)
            filename = f"reconcile_{base_id}_to_{target_id}.csv"
            return Response(
                csv_body,
                status=200,
                mimetype="text/csv; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="{filename}"'},
            )
        return jsonify(report), 200
    finally:
        if own_conn:
            conn.close()
