# Termux Data Science Studio

Aplikasi web lokal berbasis **Python (Flask)** dan **SQLite** untuk EDA, audit kualitas data, *cleaning* 1-klik, SQL *query*, dan *export* CSV langsung di Android via **Termux** tanpa `pandas` dan tanpa *virtual environment*.

## Fitur Utama

- **Import CSV dari Path Lokal:** Import file CSV dari `~/ds-app`, `~`, dan `/sdcard` ke tabel SQLite.
- **Daftar Tabel, Statistik & Export Cepat:** Lihat jumlah baris/kolom, buka statistik kolom (`/stats/<table>`), dan unduh tabel utuh ke CSV (`/export-table/<table>`).
- **Visual Query Builder & Preset 1-Klik:** Agregasi (`COUNT`, `SUM`, `AVG`, `MIN`, `MAX`), `GROUP BY`, filter, *sort*, serta preset `Preview 20`, `Total Baris`, `Cek Kosong`, `Cek Duplikat`, `Duplikat Kunci`, `Top Kategori`, `Sampel Acak`, `Angka <= 0`, dan `Cek Spasi/Case`.
- **Cleaning 1-Klik ke Tabel Baru:** *Trim* spasi, hapus baris kosong total, hapus duplikat (penuh atau berdasarkan kolom kunci), dan isi *missing value* (`none`, `custom`, `mean`, `median`, `mode`) tanpa menimpa tabel asli.
- **SQL Playground & Export Hasil:** Jalankan *query* SQL manual dan *export* hasil *query* baca (`SELECT`, `WITH`, `PRAGMA`) ke CSV.

## Struktur Folder

```text
~/ds-app/
├── app.py                 # Aplikasi utama Flask
├── notes.txt              # Catatan setup, Git, backup & restore
├── README.md              # Dokumentasi repositori
├── .gitignore             # Mengecualikan DB & CSV besar dari Git
└── data/
    ├── workspace.db       # Database SQLite lokal (di-ignore)
    └── test_penjualan.csv # Contoh data uji
```

## Menjalankan di Termux

```bash
pkg update -y && pkg install -y python python-pip sqlite git
termux-setup-storage
pip install --break-system-packages flask || pip install flask

cd ~/ds-app
python app.py
```

Buka di browser: `http://127.0.0.1:8000` (hentikan server dengan `Ctrl + C`).

## Backup & Restore

- **Kode:** Simpan dan *push* ke `https://github.com/Romadhoni31/ds-studio.git`.
- **Data lokal (`workspace.db` & CSV):** Salin ke `/sdcard/Backup/ds-studio/` agar riwayat Git tetap ringan:

```bash
mkdir -p /sdcard/Backup/ds-studio
cp ~/ds-app/data/workspace.db /sdcard/Backup/ds-studio/ 2>/dev/null || true
cp ~/ds-app/data/*.csv /sdcard/Backup/ds-studio/ 2>/dev/null || true
```

Detail lengkap *workflow*, arsip `.tar.gz`, dan *troubleshooting* ada di `notes.txt`.