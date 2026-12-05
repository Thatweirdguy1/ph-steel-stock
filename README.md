# PH Steels Stock Registers

A local-first inventory application for viewing, maintaining, and exporting steel stock registers. It uses Flask, SQLite, Jinja, and openpyxl. The desktop interface has searchable column headings and docked controls, and the phone layout uses record cards and an expandable field filter panel.

## Features

- Eight registers with global search, per-column filters, sorting, and filtered or full-register Excel export.
- Optional stock and billing fields, with keyboard navigation through new entries.
- Master, Edit, Create, and View access modes, each with its own password. The audit log records the role responsible for a change.
- Workbook preview for the initial migration, duplicate-import protection, and a report for rows that need review.
- Recoverable deletion, stale-edit checks, exact decimal storage for prices, and preservation of leading zeros in bill numbers.

## Run locally on Windows

Use Python 3.11 or later. From the checkout in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py setup
.\.venv\Scripts\python.exe app.py serve
```

Open [the local app](http://127.0.0.1:8765/). Run setup once per database. It prompts for four distinct shared passwords, each at least 12 characters long. On subsequent starts, run only the serve command. Restart the server after changing Python or templates. Use `--port` to change the local port.

## Register workflow

- Type above a desktop column heading and press Enter, or open **Field filters** on a phone. Prefix a value with `=` for an exact match. Click a desktop heading to toggle sorting.
- In **New entry**, Enter advances to the next field and then focuses **Save entry**. Dates use YYYY-MM-DD. Provide prices as decimals and use the same currency and pricing basis across entries.
- **NILL — Sold out** has an explicit label and a yellow highlight. A row without NILL can still need stock verification.
- Review the selected columns before downloading Excel. Client Name and Purchase Bill fields start unchecked for exports.

## Workbook import and backups

Sign in as Master and open **Import**. Preview a trusted workbook, review the source coordinates for held rows and warnings, then confirm accepted rows. Use the [workbook layout definitions](workbook.py) as the schema reference. The importer supports one initial workbook import per database. Keep the original workbook and any exception reports in restricted storage.

The default database path is `instance/stock.sqlite3`. Set `PH_DB` to select another location. For upgrades, back up first. Startup applies the schema and any pending field migration.

```powershell
.\.venv\Scripts\python.exe app.py backup --output 'C:\PrivateBackups\ph-steels-snapshot.sqlite3'
```

Use a new path for each snapshot. To check a restore, copy the snapshot to an isolated database path, point `PH_DB` there and validate register counts, audit history and role configuration before replacing any service database. A snapshot contains application data, password hashes and session records. Before putting a restored snapshot into service, clear its `sessions` and `previews` tables while the service is stopped to require staff to sign in again.

## Access and verification

Waitress binds to IPv4 loopback. For staff access, use a same-host HTTPS reverse proxy that preserves the public Host header and overwrites X-Forwarded-For and X-Forwarded-Proto. Set `PH_LOCAL_PROXY=1` and `PH_SECURE_COOKIE=1` in that service environment. Confirm HTTPS and staff roles on a second device before wider use.

Run `python verify.py` with dependencies installed and the authorized original workbook available locally under the filename expected by `verify.py`. Tests use a temporary SQLite database. Keep workbook data, database files, backups, credentials, and private operational notes outside Git.

## License

[PolyForm Noncommercial License 1.0.0](LICENSE). SPDX identifier `PolyForm-Noncommercial-1.0.0`.
