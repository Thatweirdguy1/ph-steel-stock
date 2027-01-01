# PH Steels Stock Registers

Track steel coils from receipt through dispatch, review sold-out stock, and export register data to Excel. PH Steels Stock Registers uses Flask, SQLite, Jinja, and openpyxl.

![GP COIL register showing available coils, column filters, and the full-screen table control](docs/screenshots/available-stock.png)

Screenshots use fictional coil records and bill details.

## Stock workflow

1. **Receive stock.** Enter the coil, In Date, stock specifications, and purchase bill details in **New entry**. Open **Out Date / NILL and sale details** when dispatch or sale information is available.
2. **Find available coils.** Eight registers open on available stock with the newest In Date first. Search across registers or filter individual columns. **Full screen table** expands the register and keeps filtering within reach.
3. **Review stock changes.** Enter the quantity removed when requesting NILL. Master can approve or reject with remarks under **Approvals**. **NILL entries** opens the sold-out history. Deleting an entry requires the shared deletion password. Master can restore deleted entries.
4. **Set up your workspace.** On a trusted device, select **Remember me** to keep the browser signed in for 30 days. Master can change and reset the display order from **Column order** in each register.
4. **Export or review.** Choose columns for a filtered or complete Excel export. The audit history records changes by access role.

| New entry | Sold-out history |
| --- | --- |
| ![New-entry form with purchase details and an optional Out Date section](docs/screenshots/new-entry.png) | ![GP COIL NILL archive showing sold-out rows](docs/screenshots/nill-archive.png) |

The app supports Master, Edit, Create, and View access modes. Stock and billing fields are optional. Bill numbers preserve leading zeros, and prices are stored as entered decimal values.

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
- In **New entry**, Enter advances through the open fields and then focuses **Save entry**. Dates use YYYY-MM-DD. Enter prices as decimals and use the same currency and pricing basis across entries.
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

For a persistent cloud deployment, follow the [DigitalOcean deployment guide](docs/digitalocean.md), which includes the systemd service, private browser access, database transfer, backup and cutover procedure.

Run `python verify.py` with dependencies installed and the authorized original workbook available locally under the filename expected by `verify.py`. Tests use a temporary SQLite database. Keep workbook data, database files, backups, credentials, and private operational notes outside Git.

## License

[PolyForm Noncommercial License 1.0.0](LICENSE). SPDX identifier `PolyForm-Noncommercial-1.0.0`.
