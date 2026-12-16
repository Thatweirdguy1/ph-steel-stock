# PH Steels staff pilot guide

## Open the app

For rehearsal, use the pilot address your owner provides. On the host computer the standard app uses http://127.0.0.1:8765/. Choose your assigned role and enter its password privately. View can browse and export. Create can also add entries. Edit can also update saved entries, and can delete only when Master allows it. Master manages access settings.

## Find and sort stock

Use **Home** to search all registers by coil number, bill number, or another stock detail. Each match links to its entry. You can also open any register from **Browse registers**. Use **☰** to collapse or expand the desktop sidebar.

1. Open the register. Use **Search all fields** for a coil or bill number, or search above the specific column to narrow it down. Type bill numbers with their leading zeros and punctuation. Begin a column search with `=` for an exact match. On a phone, open **Field filters**.
2. Combine column searches and **Stock status** to narrow results. Apply the filters, remove an individual filter using its remove control, or choose **Clear filters and sort** to reset the register.
3. Click a column heading to sort, then click again to reverse it. You can also use **Sort by**, **Direction** and **Apply**.
4. Registers open on available stock, newest In Date first. Choose **NILL entries** to see completely sold-out coils, or **Full screen table** to expand the current register. Confirm availability before promising any stock.

Choose **Stock summary** to see totals for the current search and filters. Use **Show entire register** to include every non-deleted entry. The summary shows weight, tonnage or quantity, plus a colour chart and NILL count where tracked.

## Save and edit stock

Edit and Master can select **Hold** at the start of a register row, enter a customer and quantity, and save. Open **On hold** to complete the order or cancel it. If an editor completes a hold that would reduce stock to zero, Master reviews it under **NILL approvals** before the deduction and NILL status take effect. Cancelling releases the hold without a stock deduction.

To start from Home, choose a register under **New entry** and select **Continue**. On a saved entry, choose **Coil history** to review recorded changes, their times, and the access roles that made them.

With Create, Edit or Master, choose **New entry** and fill the In Date, stock details and purchase bill fields you have. Open **Out Date / NILL and sale details** when you have an outbound date or sale information. Choose **Save entry**. All business fields are optional. A saved entry without a coil number opens from **No coil number**.

Use the calendar control on date fields to pick a date. Start typing in repeat-use fields such as **Colour**, **Size** and **Party Name** to see suggestions from that register. You can also type a new value. Sale and purchase bill prices are rough estimates in INR excluding GST.

With Edit or Master, open a saved entry, choose **Edit entry**, update the fields you are permitted to change and save. If a coil number is already in the register, you can open each match in a new tab. Edit and Master can also open the edit form. Choose **Save anyway** only for an intentional duplicate.

## Export and sign out

1. Apply the search, filters and sort you need. Choose **Export Excel** and select the option for the current search and filters.
2. Select the columns the client needs, then choose **Download Excel**. Client Name and the purchase bill fields start unchecked. Open the workbook and review all included client and purchase information before sharing. Confirm the sold-out legend explains NILL.
3. Choose **Sign out** when finished.

## Owner setup for local rehearsal

In a new PowerShell window opened in the project folder, use a fresh database under `instance\staff-pilot`. Use only synthetic entries. The isolated pilot starts empty.

```powershell
$Host.UI.RawUI.WindowTitle = 'PH Steels PILOT | synthetic stock only'
$env:PH_DB = Join-Path (Get-Location).Path 'instance\staff-pilot\stock.sqlite3'
$env:PH_LOCAL_PROXY = '0'
$env:PH_SECURE_COOKIE = '0'
```

For first-time setup, run `python app.py setup` in that same window and enter separate temporary passwords privately. If setup reports an error, correct it and complete setup before serving. On later visits, skip setup and use the existing pilot credentials.

Start with `python app.py serve --port 8769` in the pilot window. Once the console reports startup, open http://localhost:8769/ in a separate browser profile. Label the bookmark **PH Steels PILOT** and confirm port **8769** before any practice save or deletion. Leave the pilot console open during rehearsal. Stop it with Ctrl+C in that window when finished.
