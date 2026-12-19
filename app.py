import csv
import html
import io
import sqlite3
import statistics
from pathlib import Path
from flask import Flask, Response, jsonify, redirect, request, url_for

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "workspace.db"

ALLOWED_ROOTS = [
    BASE_DIR.resolve(),
    Path.home().resolve(),
    Path("/sdcard").resolve(),
]

AGG_FUNCS = {"NONE", "COUNT", "SUM", "AVG", "MIN", "MAX"}
OPS = {"=", "!=", ">", ">=", "<", "<=", "CONTAINS", "IS_EMPTY", "NOT_EMPTY"}

app = Flask(__name__)

from modules.stock_audit.routes import stock_audit_bp
app.register_blueprint(stock_audit_bp, url_prefix="/audit")

from modules.sql_guard.routes import sql_guard_bp
app.register_blueprint(sql_guard_bp, url_prefix="/sql")

app.config.setdefault("MAX_CONTENT_LENGTH", 2 * 1024 * 1024)


@app.before_request
def _api_token_guard():
    from flask import jsonify, request

    token = app.config.get("DS_STUDIO_API_TOKEN") or __import__("os").getenv("DS_STUDIO_API_TOKEN", "").strip()
    if not token:
        return None
    if request.path.startswith(("/audit", "/sql")):
        provided = request.headers.get("X-API-Key", "")
        if provided != token:
            return jsonify({"error": "Unauthorized"}), 401
    return None



STYLE = """
<style>
  body { font-family: system-ui, sans-serif; background:#0f172a; color:#e2e8f0; margin:0; padding:16px; }
  .card { background:#1e293b; border-radius:12px; padding:14px; margin-bottom:14px; }
  .grid2 { display:grid; grid-template-columns:repeat(auto-fit, minmax(150px, 1fr)); gap:8px; }
  label { display:block; font-size:12px; color:#94a3b8; margin-top:8px; }
  input, select, textarea, button { width:100%; box-sizing:border-box; margin-top:4px; padding:10px; border-radius:8px; border:1px solid #334155; background:#0f172a; color:#f8fafc; }
  button { background:#2563eb; border:none; font-weight:600; cursor:pointer; }
  button.secondary { background:#0f766e; }
  .row-actions { display:flex; flex-wrap:wrap; gap:8px; margin-top:10px; }
  .chips { display:flex; flex-wrap:wrap; gap:8px; margin-top:10px; }
  .chip { width:auto; margin:0; padding:6px 10px; font-size:12px; background:#334155; border-radius:999px; color:#e2e8f0; text-decoration:none; }
  .table-item { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px; background:#0f172a; border:1px solid #334155; border-radius:10px; padding:10px 12px; margin-top:8px; }
  .table-meta { font-size:12px; color:#94a3b8; }
  .mini-actions { display:flex; flex-wrap:wrap; gap:6px; }
  .btn-link { padding:6px 10px; border-radius:8px; font-size:12px; font-weight:600; text-decoration:none; color:#f8fafc; background:#2563eb; }
  .btn-link.export { background:#0f766e; }
  .wrap { overflow-x:auto; }
  table { border-collapse:collapse; width:100%; font-size:13px; }
  th, td { border:1px solid #334155; padding:6px 8px; white-space:nowrap; }
  a { color:#60a5fa; }
  code { color:#93c5fd; }
  .check { display:flex; align-items:center; gap:8px; margin-top:10px; font-size:13px; color:#e2e8f0; }
  .check input { width:auto; margin:0; }
</style>
"""

def get_conn():
    return sqlite3.connect(DB_PATH)

def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'

def list_tables() -> list[str]:
    if not DB_PATH.exists():
        return []
    with get_conn() as conn:
        cur = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
        return [r[0] for r in cur.fetchall()]

def get_table_columns(table_name: str) -> list[str]:
    if table_name not in set(list_tables()):
        return []
    with get_conn() as conn:
        rows = conn.execute(f"PRAGMA table_info({quote_ident(table_name)})").fetchall()
        return [r[1] for r in rows]

def get_tables_summary() -> list[dict]:
    tables = list_tables()
    if not tables:
        return []
    items = []
    with get_conn() as conn:
        for t in tables:
            row_count = conn.execute(f"SELECT COUNT(*) FROM {quote_ident(t)}").fetchone()[0]
            col_count = len(conn.execute(f"PRAGMA table_info({quote_ident(t)})").fetchall())
            items.append({"name": t, "rows": row_count, "cols": col_count})
    return items

def sanitize_ident(name: str, fallback: str = "col") -> str:
    cleaned = "".join(c if c.isalnum() or c == "_" else "_" for c in name.strip().lower())
    cleaned = cleaned.strip("_") or fallback
    if cleaned[0].isdigit():
        cleaned = f"c_{cleaned}"
    return cleaned

def resolve_allowed_path(raw_path: str) -> Path:
    expanded = Path(raw_path.strip()).expanduser()
    resolved = expanded.resolve()
    for root in ALLOWED_ROOTS:
        if resolved == root or root in resolved.parents:
            return resolved
    raise ValueError(f"Path di luar direktori yang diizinkan: {resolved}")

def import_csv_text_to_sqlite(table_name: str, csv_text: str) -> tuple[int, int, list[str]]:
    reader = csv.reader(io.StringIO(csv_text))
    rows = list(reader)
    if not rows:
        raise ValueError("File CSV kosong.")

    headers = [sanitize_ident(h, f"col_{i}") for i, h in enumerate(rows[0])]
    data_rows = [
        r + [""] * (len(headers) - len(r)) if len(r) < len(headers) else r[:len(headers)]
        for r in rows[1:]
    ]

    col_defs = ", ".join(f"{quote_ident(h)} TEXT" for h in headers)
    placeholders = ", ".join("?" for _ in headers)
    quoted_cols = ", ".join(quote_ident(h) for h in headers)

    with get_conn() as conn:
        conn.execute(f"DROP TABLE IF EXISTS {quote_ident(table_name)}")
        conn.execute(f"CREATE TABLE {quote_ident(table_name)} ({col_defs})")
        if data_rows:
            conn.executemany(
                f"INSERT INTO {quote_ident(table_name)} ({quoted_cols}) VALUES ({placeholders})",
                data_rows,
            )
        conn.commit()

    return len(data_rows), len(headers), headers

def parse_float(val) -> float | None:
    if val is None:
        return None
    s = str(val).strip().replace(",", "")
    if not s:
        return None
    try:
        num = float(s)
        return num if num == num and abs(num) != float("inf") else None
    except ValueError:
        return None

def format_num(num: float | None) -> str:
    if num is None:
        return "-"
    if num.is_integer():
        return str(int(num))
    return f"{num:.4f}".rstrip("0").rstrip(".")

def is_readonly_sql(sql: str) -> bool:
    stripped = sql.strip().rstrip(";").lstrip()
    head = stripped.split(None, 1)[0].upper() if stripped else ""
    return head in {"SELECT", "WITH", "PRAGMA"}

def execute_sql_rows(sql: str):
    with get_conn() as conn:
        cur = conn.execute(sql)
        if cur.description:
            cols = [d[0] for d in cur.description]
            rows = cur.fetchall()
            return cols, rows, None
        conn.commit()
        return None, None, cur.rowcount

def render_table_result(title: str, sql_used: str | None, cols, rows, affected):
    if cols is not None:
        th = "".join(f"<th>{html.escape(c)}</th>" for c in cols)
        trs = "".join(
            "<tr>" + "".join(f"<td>{html.escape('' if v is None else str(v))}</td>" for v in r) + "</tr>"
            for r in rows
        )
        body = f"<p>Baris hasil: <b>{len(rows)}</b></p><table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table>"
    else:
        body = f"<p>Query sukses ({affected} baris terpengaruh).</p>"

    sql_block = f"<p>SQL: <code>{html.escape(sql_used)}</code></p>" if sql_used else ""
    return f"""<!doctype html><html lang="id"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">{STYLE}</head><body>
      <a href="/">← Kembali</a>
      <h3>{html.escape(title)}</h3>
      {sql_block}
      <div class="card wrap">{body}</div>
    </body></html>"""

def render_csv_response(cols, rows, filename: str = "query_result.csv"):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(cols)
    writer.writerows(rows)
    csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
    return Response(
        csv_bytes,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

def build_sql_from_builder(
    table: str,
    columns: list[str],
    group_by: str = "",
    agg_func: str = "NONE",
    agg_col: str = "",
    filter_col: str = "",
    filter_op: str = "=",
    filter_val: str = "",
    order_col: str = "",
    order_dir: str = "ASC",
    limit: int = 50,
) -> str:
    valid_cols = set(get_table_columns(table))
    if not valid_cols:
        raise ValueError("Tabel tidak valid atau kosong.")

    selected = [c for c in columns if c in valid_cols]
    agg_func = (agg_func or "NONE").upper()
    if agg_func not in AGG_FUNCS:
        agg_func = "NONE"

    select_parts: list[str] = []
    if agg_func != "NONE" and agg_col in valid_cols:
        expr = "COUNT(*)" if agg_func == "COUNT" else f"{agg_func}(CAST({quote_ident(agg_col)} AS REAL))"
        alias = f"{agg_func.lower()}_{agg_col}"
        if group_by in valid_cols:
            select_parts.append(quote_ident(group_by))
        select_parts.append(f"{expr} AS {quote_ident(alias)}")
    elif selected:
        select_parts.extend(quote_ident(c) for c in selected)
    else:
        select_parts.append("*")

    where_parts: list[str] = []
    op = (filter_op or "=").upper()
    if filter_col in valid_cols and op in OPS:
        qcol = quote_ident(filter_col)
        if op == "IS_EMPTY":
            where_parts.append(f"({qcol} IS NULL OR TRIM({qcol}) = '')")
        elif op == "NOT_EMPTY":
            where_parts.append(f"({qcol} IS NOT NULL AND TRIM({qcol}) != '')")
        elif op == "CONTAINS":
            safe_val = filter_val.replace("'", "''")
            where_parts.append(f"{qcol} LIKE '%{safe_val}%'")
        else:
            safe_val = filter_val.replace("'", "''")
            if op in {">", ">=", "<", "<="} and parse_float(filter_val) is not None:
                where_parts.append(f"CAST({qcol} AS REAL) {op} {float(filter_val)}")
            else:
                where_parts.append(f"{qcol} {op} '{safe_val}'")

    sql = f"SELECT {', '.join(select_parts)} FROM {quote_ident(table)}"
    if where_parts:
        sql += " WHERE " + " AND ".join(where_parts)
    if agg_func != "NONE" and group_by in valid_cols:
        sql += f" GROUP BY {quote_ident(group_by)}"
    if order_col in valid_cols:
        direction = "DESC" if (order_dir or "").upper() == "DESC" else "ASC"
        sql += f" ORDER BY {quote_ident(order_col)} {direction}"

    safe_limit = max(1, min(int(limit or 50), 1000))
    sql += f" LIMIT {safe_limit}"
    return sql

@app.get("/api/columns/<table_name>")
def api_columns(table_name: str):
    return jsonify({"table": table_name, "columns": get_table_columns(table_name)})

@app.get("/export-table/<table_name>")
def export_table(table_name: str):
    cols = get_table_columns(table_name)
    if not cols:
        return f"<body>{STYLE}<a href='/'>← Kembali</a><p>Tabel tidak ditemukan: <code>{html.escape(table_name)}</code></p></body>", 404

    with get_conn() as conn:
        rows = conn.execute(f"SELECT * FROM {quote_ident(table_name)}").fetchall()

    safe_name = sanitize_ident(table_name, "table")
    return render_csv_response(cols, rows, f"{safe_name}.csv")

@app.get("/")
def index():
    summaries = get_tables_summary()
    tables = [s["name"] for s in summaries]
    options = "".join(f'<option value="{html.escape(t)}">{html.escape(t)}</option>' for t in tables) or '<option value="">Belum ada tabel</option>'

    if summaries:
        table_cards_html = "".join(
            f"""<div class="table-item">
              <div>
                <code>{html.escape(s["name"])}</code>
                <div class="table-meta">{s["rows"]} baris · {s["cols"]} kolom</div>
              </div>
              <div class="mini-actions">
                <a class="btn-link" href="{url_for('table_stats', table_name=s['name'])}">Stats</a>
                <a class="btn-link export" href="{url_for('export_table', table_name=s['name'])}">Export CSV</a>
              </div>
            </div>"""
            for s in summaries
        )
    else:
        table_cards_html = "<em>Belum ada tabel</em>"

    default_sample = str(DATA_DIR / "test_penjualan.csv")

    return f"""<!doctype html><html lang="id"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>DS Studio (Flask)</title>{STYLE}</head><body>
      <h2>Termux Data Science Studio</h2>

      <div class="card">
        <h3>Tabel Aktif, Statistik &amp; Export Cepat</h3>
        {table_cards_html}
      </div>

      <div class="card">
        <h3>1. Import CSV dari Path Lokal Termux</h3>
        <form action="/import-path" method="post">
          <input type="text" name="table_name" value="penjualan" placeholder="Nama tabel" required>
          <input id="csvPathInput" type="text" name="file_path" value="{html.escape(default_sample)}" required>
          <div class="chips">
            <button type="button" class="chip" onclick="setPath('~/ds-app/data/test_penjualan.csv')">data/test_penjualan.csv</button>
            <button type="button" class="chip" onclick="setPath('/sdcard/Download/test_penjualan.csv')">/sdcard/Download/test_penjualan.csv</button>
          </div>
          <button type="submit">Import dari Path</button>
        </form>
      </div>

      <div class="card">
        <h3>2. Visual Query Builder &amp; Preset</h3>
        <form method="post" action="/builder-run">
          <label>Tabel</label>
          <select id="bTable" name="table" onchange="syncAllTables(this.value)">{options}</select>

          <div class="grid2">
            <div>
              <label>Agregasi</label>
              <select name="agg_func">
                <option value="NONE">NONE (Preview)</option>
                <option value="COUNT">COUNT</option>
                <option value="SUM">SUM</option>
                <option value="AVG">AVG</option>
                <option value="MIN">MIN</option>
                <option value="MAX">MAX</option>
              </select>
            </div>
            <div>
              <label>Kolom Agregasi</label>
              <select id="bAggCol" name="agg_col"></select>
            </div>
            <div>
              <label>Group By</label>
              <select id="bGroupBy" name="group_by"></select>
            </div>
            <div>
              <label>Limit</label>
              <input type="number" name="limit" value="50" min="1" max="1000">
            </div>
          </div>

          <div class="grid2">
            <div>
              <label>Filter Kolom</label>
              <select id="bFilterCol" name="filter_col"></select>
            </div>
            <div>
              <label>Operator</label>
              <select name="filter_op">
                <option value="=">=</option>
                <option value="!=">!=</option>
                <option value=">">&gt;</option>
                <option value=">=">&gt;=</option>
                <option value="<">&lt;</option>
                <option value="<=">&lt;=</option>
                <option value="CONTAINS">CONTAINS</option>
                <option value="IS_EMPTY">IS_EMPTY</option>
                <option value="NOT_EMPTY">NOT_EMPTY</option>
              </select>
            </div>
            <div>
              <label>Nilai Filter</label>
              <input type="text" name="filter_val" placeholder="opsional">
            </div>
            <div>
              <label>Sort By</label>
              <select id="bOrderCol" name="order_col"></select>
            </div>
            <div>
              <label>Arah Sort</label>
              <select name="order_dir">
                <option value="ASC">ASC</option>
                <option value="DESC">DESC</option>
              </select>
            </div>
          </div>

          <div class="row-actions">
            <button type="submit" name="mode" value="query" style="flex:1;">Jalankan Builder</button>
            <button type="submit" name="mode" value="export" class="secondary" style="flex:1;">Export CSV</button>
          </div>
        </form>

        <div class="chips">
          <button type="button" class="chip" onclick="runPreset('preview')">Preview 20</button>
          <button type="button" class="chip" onclick="runPreset('count')">Total Baris</button>
          <button type="button" class="chip" onclick="runPreset('missing')">Cek Kosong</button>
          <button type="button" class="chip" onclick="runPreset('dupes')">Cek Duplikat</button>
          <button type="button" class="chip" onclick="runPreset('key_dupes')">Duplikat Kunci</button>
          <button type="button" class="chip" onclick="runPreset('freq')">Top Kategori</button>
          <button type="button" class="chip" onclick="runPreset('sample')">Sampel Acak</button>
          <button type="button" class="chip" onclick="runPreset('negative')">Angka &lt;= 0</button>
          <button type="button" class="chip" onclick="runPreset('whitespace')">Cek Spasi/Case</button>
        </div>
      </div>

      <div class="card">
        <h3>3. Cleaning 1-Klik &amp; Simpan ke Tabel Baru</h3>
        <form method="post" action="/clean-table">
          <div class="grid2">
            <div>
              <label>Tabel Sumber</label>
              <select id="cSourceTable" name="source_table" onchange="syncAllTables(this.value)">{options}</select>
            </div>
            <div>
              <label>Nama Tabel Baru</label>
              <input id="cTargetTable" type="text" name="target_table" value="penjualan_clean" required>
            </div>
          </div>

          <div class="grid2">
            <div>
              <label>Kolom Kunci Duplikat (opsional)</label>
              <select id="cKeyCol" name="dedupe_key"></select>
            </div>
            <div>
              <label>Strategi Isi Missing Value</label>
              <select name="fill_strategy">
                <option value="none">Jangan isi</option>
                <option value="custom">Nilai kustom</option>
                <option value="mean">Mean (kolom angka)</option>
                <option value="median">Median (kolom angka)</option>
                <option value="mode">Mode (nilai paling sering)</option>
              </select>
            </div>
            <div>
              <label>Nilai Kustom (jika pilih custom)</label>
              <input type="text" name="fill_custom" placeholder="contoh: UNKNOWN atau 0">
            </div>
          </div>

          <label class="check"><input type="checkbox" name="trim_text" value="1" checked> Trim spasi di semua kolom</label>
          <label class="check"><input type="checkbox" name="drop_empty_rows" value="1" checked> Hapus baris yang seluruhnya kosong</label>
          <label class="check"><input type="checkbox" name="dedupe" value="1" checked> Hapus baris duplikat</label>

          <button type="submit" class="secondary">Bersihkan &amp; Buat Tabel Baru</button>
        </form>
      </div>

      <div class="card">
        <h3>4. SQL Playground (Opsional)</h3>
        <form method="post">
          <textarea id="sqlBox" name="sql" rows="3" placeholder="SELECT * FROM penjualan LIMIT 20;"></textarea>
          <div class="row-actions">
            <button type="submit" formaction="/query" style="flex:1;">Jalankan SQL</button>
            <button type="submit" formaction="/export-query" class="secondary" style="flex:1;">Export Hasil ke CSV</button>
          </div>
        </form>
      </div>

      <form id="presetForm" method="post" action="/query" style="display:none;">
        <input id="presetSql" type="hidden" name="sql">
      </form>

      <script>
        let cachedCols = [];

        function setPath(p) {{ document.getElementById('csvPathInput').value = p; }}

        async function loadColumns(table) {{
          const ids = ['bAggCol', 'bGroupBy', 'bFilterCol', 'bOrderCol', 'cKeyCol'];
          if (!table) {{
            cachedCols = [];
            ids.forEach(id => document.getElementById(id).innerHTML = '<option value="">-</option>');
            return;
          }}
          const res = await fetch('/api/columns/' + encodeURIComponent(table));
          const data = await res.json();
          cachedCols = data.columns || [];
          ids.forEach((id, idx) => {{
            const sel = document.getElementById(id);
            const emptyLabel = idx === 3 ? '(tanpa sort)' : '(kosong)';
            sel.innerHTML = `<option value="">${{emptyLabel}}</option>` + cachedCols.map(c => `<option value="${{c}}">${{c}}</option>`).join('');
          }});
          const targetInput = document.getElementById('cTargetTable');
          if (targetInput && !targetInput.dataset.touched) {{
            targetInput.value = `${{table}}_clean`;
          }}
        }}

        function syncAllTables(table) {{
          const bSel = document.getElementById('bTable');
          const cSel = document.getElementById('cSourceTable');
          if (bSel.value !== table) bSel.value = table;
          if (cSel.value !== table) cSel.value = table;
          loadColumns(table);
        }}

        function runPreset(kind) {{
          const t = document.getElementById('bTable').value;
          if (!t) return;

          const col0 = cachedCols[0];
          const filterCol = document.getElementById('bFilterCol').value || cachedCols[1] || col0;
          const aggCol = document.getElementById('bAggCol').value || cachedCols[cachedCols.length - 1];

          let sql = `SELECT * FROM "${{t}}" LIMIT 20;`;
          if (kind === 'count') {{
            sql = `SELECT COUNT(*) AS total_baris FROM "${{t}}";`;
          }} else if (kind === 'missing' && cachedCols.length) {{
            const conds = cachedCols.map(c => `"${{c}}" IS NULL OR TRIM("${{c}}") = ''`).join(' OR ');
            sql = `SELECT * FROM "${{t}}" WHERE ${{conds}} LIMIT 100;`;
          }} else if (kind === 'dupes' && cachedCols.length) {{
            const cols = cachedCols.map(c => `"${{c}}"`).join(', ');
            sql = `SELECT ${{cols}}, COUNT(*) AS jml FROM "${{t}}" GROUP BY ${{cols}} HAVING COUNT(*) > 1;`;
          }} else if (kind === 'key_dupes' && col0) {{
            sql = `SELECT "${{col0}}", COUNT(*) AS jml FROM "${{t}}" GROUP BY "${{col0}}" HAVING COUNT(*) > 1;`;
          }} else if (kind === 'freq' && filterCol) {{
            sql = `SELECT "${{filterCol}}", COUNT(*) AS jml, ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM "${{t}}"), 2) AS pct FROM "${{t}}" GROUP BY "${{filterCol}}" ORDER BY jml DESC LIMIT 20;`;
          }} else if (kind === 'sample') {{
            sql = `SELECT * FROM "${{t}}" ORDER BY RANDOM() LIMIT 20;`;
          }} else if (kind === 'negative' && aggCol) {{
            sql = `SELECT * FROM "${{t}}" WHERE TRIM("${{aggCol}}") != '' AND CAST("${{aggCol}}" AS REAL) <= 0 LIMIT 100;`;
          }} else if (kind === 'whitespace' && filterCol) {{
            sql = `SELECT "${{filterCol}}" AS nilai_asli, TRIM("${{filterCol}}") AS nilai_trim, COUNT(*) AS jml FROM "${{t}}" WHERE "${{filterCol}}" != TRIM("${{filterCol}}") OR "${{filterCol}}" != LOWER("${{filterCol}}") GROUP BY "${{filterCol}}" LIMIT 50;`;
          }}

          document.getElementById('presetSql').value = sql;
          document.getElementById('presetForm').submit();
        }}

        document.getElementById('cTargetTable').addEventListener('input', function() {{
          this.dataset.touched = '1';
        }});

        const initTable = document.getElementById('bTable').value;
        if (initTable) syncAllTables(initTable);
      </script>
    </body></html>"""

@app.post("/clean-table")
def clean_table():
    source = request.form.get("source_table", "")
    target = sanitize_ident(request.form.get("target_table", ""), "")
    dedupe_key = request.form.get("dedupe_key", "")
    fill_strategy = request.form.get("fill_strategy", "none")
    fill_custom = request.form.get("fill_custom", "")
    trim_text = request.form.get("trim_text") == "1"
    drop_empty_rows = request.form.get("drop_empty_rows") == "1"
    dedupe = request.form.get("dedupe") == "1"

    cols = get_table_columns(source)
    if not cols:
        return f"<body>{STYLE}<a href='/'>← Kembali</a><p>Tabel sumber tidak ditemukan.</p></body>", 404
    if not target:
        return f"<body>{STYLE}<a href='/'>← Kembali</a><p>Nama tabel baru tidak valid.</p></body>", 400
    if target == source:
        return f"<body>{STYLE}<a href='/'>← Kembali</a><p>Nama tabel baru harus berbeda dari tabel sumber agar aman.</p></body>", 400

    with get_conn() as conn:
        rows = conn.execute(f"SELECT * FROM {quote_ident(source)}").fetchall()

    original_count = len(rows)
    cleaned_rows = []

    for r in rows:
        row_vals = ["" if v is None else str(v) for v in r]
        if trim_text:
            row_vals = [v.strip() for v in row_vals]
        if drop_empty_rows and all(v == "" for v in row_vals):
            continue
        cleaned_rows.append(row_vals)

    if fill_strategy != "none" and cleaned_rows:
        for idx, col in enumerate(cols):
            col_vals = [r[idx] for r in cleaned_rows]
            non_empty = [v for v in col_vals if v != ""]
            if not non_empty:
                continue

            replacement = None
            if fill_strategy == "custom":
                replacement = fill_custom
            elif fill_strategy == "mode":
                try:
                    replacement = statistics.mode(non_empty)
                except statistics.StatisticsError:
                    replacement = non_empty[0]
            elif fill_strategy in {"mean", "median"}:
                nums = [n for n in (parse_float(v) for v in non_empty) if n is not None]
                if nums:
                    val = statistics.mean(nums) if fill_strategy == "mean" else statistics.median(nums)
                    replacement = format_num(val)

            if replacement is not None:
                for r in cleaned_rows:
                    if r[idx] == "":
                        r[idx] = replacement

    if dedupe and cleaned_rows:
        seen = set()
        deduped_rows = []
        key_idx = cols.index(dedupe_key) if dedupe_key in cols else None
        for r in cleaned_rows:
            key = r[key_idx] if key_idx is not None else tuple(r)
            if key in seen:
                continue
            seen.add(key)
            deduped_rows.append(r)
        cleaned_rows = deduped_rows

    col_defs = ", ".join(f"{quote_ident(c)} TEXT" for c in cols)
    placeholders = ", ".join("?" for _ in cols)
    quoted_cols = ", ".join(quote_ident(c) for c in cols)

    with get_conn() as conn:
        conn.execute(f"DROP TABLE IF EXISTS {quote_ident(target)}")
        conn.execute(f"CREATE TABLE {quote_ident(target)} ({col_defs})")
        if cleaned_rows:
            conn.executemany(
                f"INSERT INTO {quote_ident(target)} ({quoted_cols}) VALUES ({placeholders})",
                cleaned_rows,
            )
        conn.commit()

    stats_url = url_for("table_stats", table_name=target)
    export_url = url_for("export_table", table_name=target)
    return f"""<!doctype html><html lang="id"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">{STYLE}</head><body>
      <a href="/">← Kembali</a> | <a href="{stats_url}">Statistik Tabel Baru</a> | <a href="{export_url}">Export CSV</a>
      <h3>Tabel Baru Siap: <code>{html.escape(target)}</code></h3>
      <p>Sumber: <code>{html.escape(source)}</code></p>
      <p>Baris awal: <b>{original_count}</b> → Baris bersih: <b>{len(cleaned_rows)}</b></p>
    </body></html>"""

@app.post("/import-path")
def import_path():
    raw_path = (request.form.get("file_path") or "").strip()
    table_name = sanitize_ident(request.form.get("table_name", "dataset"), "dataset")
    if not raw_path:
        return f"<body>{STYLE}<a href='/'>← Kembali</a><p>Path file wajib diisi.</p></body>", 400

    try:
        resolved = resolve_allowed_path(raw_path)
        if not resolved.exists() or not resolved.is_file():
            return f"<body>{STYLE}<a href='/'>← Kembali</a><p>File tidak ditemukan: <code>{html.escape(str(resolved))}</code></p></body>", 404

        csv_text = resolved.read_text(encoding="utf-8-sig", errors="replace")
        row_count, col_count, headers = import_csv_text_to_sqlite(table_name, csv_text)
        stats_url = url_for("table_stats", table_name=table_name)
        export_url = url_for("export_table", table_name=table_name)
        return f"""<!doctype html><html lang="id"><head><meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">{STYLE}</head><body>
          <a href="/">← Kembali</a> | <a href="{stats_url}">Statistik Kolom</a> | <a href="{export_url}">Export CSV</a>
          <h3>Berhasil import ke <code>{html.escape(table_name)}</code></h3>
          <p>Sumber: <code>{html.escape(str(resolved))}</code></p>
          <p>Baris data: <b>{row_count}</b> | Kolom: <b>{col_count}</b></p>
          <p>Kolom: <code>{html.escape(", ".join(headers))}</code></p>
        </body></html>"""
    except Exception as e:
        return f"<body>{STYLE}<a href='/'>← Kembali</a><pre style='color:#f87171;'>Error: {html.escape(str(e))}</pre></body>", 400

@app.get("/stats/<table_name>")
def table_stats(table_name: str):
    cols = get_table_columns(table_name)
    if not cols:
        return f"<body>{STYLE}<a href='/'>← Kembali</a><p>Tabel tidak ditemukan: <code>{html.escape(table_name)}</code></p></body>", 404

    with get_conn() as conn:
        rows = conn.execute(f"SELECT * FROM {quote_ident(table_name)}").fetchall()

    stat_rows_html = []
    for idx, col in enumerate(cols):
        missing = non_null = 0
        distinct_vals = set()
        nums = []

        for r in rows:
            val = r[idx]
            if val is None or str(val).strip() == "":
                missing += 1
            else:
                non_null += 1
                distinct_vals.add(str(val))
                num = parse_float(val)
                if num is not None:
                    nums.append(num)

        stat_rows_html.append(
            "<tr>"
            f"<td><code>{html.escape(col)}</code></td>"
            f"<td>{non_null}</td>"
            f"<td><b>{missing}</b></td>"
            f"<td>{len(distinct_vals)}</td>"
            f"<td>{len(nums)}</td>"
            f"<td>{format_num(min(nums) if nums else None)}</td>"
            f"<td>{format_num(max(nums) if nums else None)}</td>"
            f"<td>{format_num(sum(nums)/len(nums) if nums else None)}</td>"
            "</tr>"
        )

    export_url = url_for("export_table", table_name=table_name)
    return f"""<!doctype html><html lang="id"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Statistik {html.escape(table_name)}</title>{STYLE}</head><body>
      <a href="/">← Kembali</a> | <a href="{export_url}">Export CSV</a>
      <h3>Statistik Kolom: <code>{html.escape(table_name)}</code></h3>
      <p>Total baris: <b>{len(rows)}</b> | Total kolom: <b>{len(cols)}</b></p>
      <div class="card wrap">
        <table>
          <thead><tr><th>Kolom</th><th>Non-Null</th><th>Missing</th><th>Unique</th><th>Numeric</th><th>Min</th><th>Max</th><th>Rata-rata</th></tr></thead>
          <tbody>{''.join(stat_rows_html)}</tbody>
        </table>
      </div>
    </body></html>"""

@app.post("/builder-run")
def builder_run():
    mode = request.form.get("mode", "query")
    try:
        sql = build_sql_from_builder(
            table=request.form.get("table", ""),
            columns=request.form.getlist("columns"),
            group_by=request.form.get("group_by", ""),
            agg_func=request.form.get("agg_func", "NONE"),
            agg_col=request.form.get("agg_col", ""),
            filter_col=request.form.get("filter_col", ""),
            filter_op=request.form.get("filter_op", "="),
            filter_val=request.form.get("filter_val", ""),
            order_col=request.form.get("order_col", ""),
            order_dir=request.form.get("order_dir", "ASC"),
            limit=int(request.form.get("limit", "50") or 50),
        )
        cols, rows, affected = execute_sql_rows(sql)
        if mode == "export":
            if cols is None:
                return f"<body>{STYLE}<a href='/'>← Kembali</a><p>Tidak ada data untuk di-export.</p></body>", 400
            return render_csv_response(cols, rows, "builder_result.csv")
        return render_table_result("Hasil Query Builder", sql, cols, rows, affected)
    except Exception as e:
        return f"<body>{STYLE}<a href='/'>← Kembali</a><pre style='color:#f87171;'>Error: {html.escape(str(e))}</pre></body>", 400

@app.post("/query")
def query():
    sql = (request.form.get("sql") or "").strip()
    if not sql:
        return redirect(url_for("index"))
    try:
        cols, rows, affected = execute_sql_rows(sql)
        return render_table_result("Hasil Query", sql, cols, rows, affected)
    except Exception as e:
        return f"<body>{STYLE}<a href='/'>← Kembali</a><pre style='color:#f87171;'>Error: {html.escape(str(e))}</pre></body>", 400

@app.post("/export-query")
def export_query():
    sql = (request.form.get("sql") or "").strip()
    if not sql:
        return redirect(url_for("index"))
    if not is_readonly_sql(sql):
        return f"<body>{STYLE}<a href='/'>← Kembali</a><p>Export CSV hanya mendukung query baca.</p></body>", 400
    try:
        cols, rows, _ = execute_sql_rows(sql)
        if cols is None:
            return f"<body>{STYLE}<a href='/'>← Kembali</a><p>Query tidak menghasilkan tabel.</p></body>", 400
        return render_csv_response(cols, rows, "query_result.csv")
    except Exception as e:
        return f"<body>{STYLE}<a href='/'>← Kembali</a><pre style='color:#f87171;'>Error: {html.escape(str(e))}</pre></body>", 400

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8000, debug=True)
