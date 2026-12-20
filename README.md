# ds-studio

Aplikasi Flask untuk analisis data lokal, audit mutasi stok (rekonsiliasi snapshot & ekspor CSV/JSON), serta kueri SQLite read-only yang dijaga SQL Guard.

## Fitur Utama
- Audit Mutasi Stok (modules/stock_audit): rekonsiliasi snapshot stok dengan mutasi masuk/keluar, validasi eksistensi snapshot (HTTP 404 jika tidak ada), dan ekspor CSV/JSON dengan sanitasi formula injection.
- SQL Guard (modules/sql_guard): eksekusi kueri SELECT / WITH ... SELECT read-only dengan pemblokiran multi-statement, keyword berbahaya (termasuk EXPLAIN), pembatasan LIMIT otomatis, koneksi URI mode=ro, dan progress handler timeout.
- Hardening Flask (app.py): pembatasan ukuran payload (MAX_CONTENT_LENGTH, default 2 MB) dan proteksi token opsional via DS_STUDIO_API_TOKEN (header X-API-Key) untuk rute /audit dan /sql.

## Struktur Singkat
- app.py: inisialisasi Flask, registrasi blueprint (/audit, /sql), batas payload, dan guard token.
- modules/stock_audit/: skema DB, ingest, rekonsiliasi, ekspor, dan rute /audit.
- modules/sql_guard/: validasi query, limit enforcement, dan rute /sql.
- tests/: unit test modul dan endpoint.

## Konfigurasi Environment
- STOCK_AUDIT_DB_PATH: path file SQLite untuk audit stok (default: data/stock_audit.db)
- SQL_GUARD_DB_PATH: path file SQLite untuk SQL Guard (default: fallback ke STOCK_AUDIT_DB_PATH / data/stock_audit.db)
- SQL_GUARD_MAX_LIMIT: batas maksimum baris hasil kueri (default: 1000)
- SQL_GUARD_QUERY_TIMEOUT_SEC: batas waktu eksekusi kueri SQLite dalam detik (default: 5.0)
- DS_STUDIO_API_TOKEN: jika diisi, wajibkan header X-API-Key pada /audit dan /sql (default: kosong / nonaktif)

## Menjalankan & Pengujian (Termux)
python -m unittest discover -s tests -v

mkdir -p "$PREFIX/tmp"
export STOCK_AUDIT_DB_PATH="$PREFIX/tmp/e2e_stock_audit.db"
export SQL_GUARD_DB_PATH="$PREFIX/tmp/e2e_stock_audit.db"
python app.py

## Catatan Keamanan
- Jangan mengekspos endpoint /sql/query ke jaringan publik tanpa autentikasi dan pembatasan jaringan yang memadai.
- Bersihkan file uji di $PREFIX/tmp setelah selesai smoke test.
# catatan
