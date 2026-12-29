from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO
from numbers import Real
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from datetime import timezone, timedelta

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter as letter
from zipfile import ZipFile

# Header row and physical columns are intentional, including blank and repeated headings.
LAYOUT = {
    "PPGL STOCK": (1, 16, 15, 0, ("COIL NO.", "IN DATE", "SIZE", "QTY.", "BATCH CODE", "RMP/SMP", "GARD FILM", "RMP/SMP", "MPA", "GSM", "COLOUR", "PPGL/PPGI", "COLOUR CODE ", "PARTY NAME", "NILL DATE/", "NILL")),
    "GL": (2, 10, 9, 0, ("COIL NO.", "DATE", "SIZE", "TON", "BACH COAD", "MPA", "COTTING", "GL", "OUT DATE", "NILL")),
    "GP COIL": (2, 15, 12, 0, ("COIL NO", "IN DATE", "SIZE", "WEIGHT", "BATCH CODE", "", "MPA", "GSM", "ITEM", "OUT DATE", "PARTY NAME/ HOLD ", "E PACK PO NUMBER", "BALANCE", "EPACK PO NP.", "JSW PO NO.")),
    "PPGI STOCK": (1, 15, 13, 0, ("COIL NO.", "IN DATE", "SIZE", "QTY.", "BATCH CODE", "GARD FILM", "RMP/SMP", "MPA", "GSM", "COLOUR", "COIL", "COLOUR CODE ", "PARTY NAME", "NILL", " ")),
    "E PACK RETURN": (2, 7, 5, 0, ("COIL NO", "SIZE", "WAIGHT", "MPA", "GSM", "DISPATCH", "DATE")),
    "SLIT COIL": (1, 7, None, 0, ("COIL NO", "SIZE", "SLIT SIZE", "WAIGHT", "BATCH CODE", "MPA", "GSM")),
    "REJECT COIL": (2, 11, None, 0, ("COIL NO", "SIZE", "QTY.", "BATCH CODE", "", "GAURD FILM", "MPA", "GSM", "COLOUR", "COIL TYPE", "COLOUR CODE ")),
    "CR COIL": (3, 8, 5, 1, ("DATE", "COIL NO", "SIZE", "WEIGHT", "COMPNAY NAME", "BALANCE/NILL", "SIZE", "CUTTING DATE")),
}
NUMERIC = {"QTY.", "TON", "WEIGHT", "WAIGHT", "MPA", "GSM", "COTTING", "SLIT SIZE", "BALANCE", "BALANCE/NILL"}
NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")
IDENT = re.compile(r"CODE|COAD|COIL NO|PO NO|PO NUMBER|PO NP", re.I)
BAD_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
BILL_FIELDS = ("Client Name", "Sale Bill Number", "Sale Bill Date", "Sale Bill Price",
               "Purchase Bill Number", "Purchase Bill Date", "Purchase Bill Price")
# Isolated cells at the end of the inspected workbook sections need human classification.
ORPHAN_QUANTITIES = {("PPGL STOCK", 304): 5.364, ("GL", 147): 31.782, ("SLIT COIL", 11): 24.02}


def bill_field(name):
    key = re.sub(r"[^a-z0-9]", "", name.casefold().replace("#", " number"))
    key = key.replace("salesbill", "salebill").replace("salesinvoice", "salebill")
    key = key.replace("saleinvoice", "salebill").replace("purchaseinvoice", "purchasebill")
    if key in {"salebillno", "purchasebillno"}:
        key = key[:-2] + "number"
    return next((label for label in BILL_FIELDS if label.replace(" ", "").casefold() == key), None)


def field_type(name):
    canonical = bill_field(name)
    if name in {"SIZE", "SLIT SIZE"}:
        return "size"
    if canonical and canonical.endswith("Price"):
        return "price"
    if "DATE" in name.upper():
        return "date"
    return "number" if name in NUMERIC else "text"


def price_decimal(text):
    if len(text) > 128 or not NUMBER.fullmatch(text):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def recognized_date(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}(?:$|[T ])", value):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    match = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", value)
    if match:
        first, second, year = map(int, match.groups())
        if first > 12 or second > 12 or first == second:
            month, day = sorted((first, second))
            try:
                return datetime(year, month, day)
            except ValueError:
                pass
    return None


def display(value):
    if value is None:
        return ""
    if isinstance(value, dict):
        return value["value"].replace("T00:00:00", "")
    return str(value)


def sold(register, values):
    index = LAYOUT[register][2]
    if index is None:
        return values.get("_status") == "NILL"
    return display(values.get(str(index))).strip().upper() == "NILL"


def import_value(cell, name):
    value = cell.value
    if isinstance(value, datetime):
        return {"value": value.isoformat(), "format": cell.number_format}
    if isinstance(value, date):
        return {"value": value.isoformat(), "format": cell.number_format}
    if isinstance(value, Real) and not isinstance(value, bool) and IDENT.search(name):
        if float(value).is_integer():
            digits = str(int(value))
            return digits.zfill(len(cell.number_format)) if re.fullmatch("0+", cell.number_format) else digits
        return str(value)
    return value


def parse_workbook(raw):
    with ZipFile(BytesIO(raw)) as archive:
        if sum(part.file_size for part in archive.infolist()) > 64*1024*1024:
            raise ValueError("The expanded workbook exceeds 64 MB.")
    book = load_workbook(BytesIO(raw))
    result = {"hash": sha256(raw).hexdigest(), "sheets": [], "rows": [], "issues": []}
    seen = set()
    for sheet in book:
        name = sheet.title.strip()
        if name not in LAYOUT:
            visible = sum(c.value is not None for row in sheet for c in row)
            if not visible and sheet._pivots:
                report = f"{len(sheet._pivots)} pivot definition(s), no visible report cells"
            else:
                report = f"Outside the register layout; {visible} populated cells"
            result["sheets"].append({"name": sheet.title, "report": report})
            continue
        if name in seen:
            raise ValueError(f"Duplicate sheet mapping for {name}")
        seen.add(name)
        header, width, status, _, headings = LAYOUT[name]
        if tuple(sheet.cell(header, i).value or "" for i in range(1, width + 1)) != headings:
            raise ValueError(f"{name} headers differ from the inspected workbook")
        stats = {"name": name, "headers": headings, "title": [display(c.value) for row in sheet.iter_rows(max_row=header-1) for c in row if c.value is not None] if header>1 else [], "accepted": 0, "held": 0, "sold": 0, "warnings": 0}
        result["sheets"].append(stats)
        summary = False
        for cells in sheet.iter_rows(min_row=header+1):
            active = [c for c in cells if c.value is not None and str(c.value).strip()]
            if not active:
                continue
            data = {str(i): import_value(c, headings[i]) for i,c in enumerate(cells[:width]) if c.value is not None}
            extras = {c.coordinate: import_value(c, "") for c in active if c.column > width}
            invalid = [c.coordinate for c in active if c.column <= width and c.data_type in {"e","f"}]
            notes = []
            if name in {"PPGL STOCK", "GL", "GP COIL", "PPGI STOCK"}:
                first = display(data.get("0")).strip()
                if first == "SIZE" or (name == "GP COIL" and first.startswith("GP  STOCK")):
                    summary = True
            if extras:
                notes.append("Unmapped cells: " + ", ".join(extras))
            if invalid:
                notes.append("Formula or Excel error: " + ", ".join(invalid))
            for i, heading in enumerate(headings):
                value = data.get(str(i))
                if value is None or not display(value).strip():
                    continue
                if field_type(heading) == "date" and not isinstance(value, dict) and not recognized_date(value):
                    notes.append(f"{letter(i+1)} date is ambiguous or irregular; original retained")
                if heading in {"QTY.", "TON", "WEIGHT", "WAIGHT"} and not NUMBER.fullmatch(display(value).strip()):
                    notes.append(f"{letter(i+1)} quantity is irregular; original retained")
                if not heading.strip():
                    notes.append(f"{letter(i+1)} has a blank source heading")
            if summary:
                notes.insert(0, "Held: separate stock summary layout")
            elif invalid:
                notes.insert(0, "Held: formula or Excel error in a mapped cell")
            elif not any(display(value).strip() for value in data.values()):
                notes.insert(0, "Held: side data without mapped stock values")
            elif name == "CR COIL" and display(data.get("0")).strip() == "BALANCE COIL" and len(data) == 1:
                notes.insert(0, "Held: section title")
            elif (name, cells[0].row) in ORPHAN_QUANTITIES and data == {
                "3": ORPHAN_QUANTITIES[(name, cells[0].row)]
            }:
                notes.insert(0, "Held: isolated quantity may be a subtotal or an incomplete record")
            held = bool(notes and notes[0].startswith("Held:"))
            is_sold = sold(name, data)
            if is_sold:
                fill = cells[status].fill.fgColor
                if fill.type != "rgb" or not str(fill.rgb).endswith("FFFF00"):
                    notes.append("Source NILL fill is not standard yellow; NILL text determines status")
            row_no = cells[0].row
            if notes:
                result["issues"].append({"sheet": sheet.title,"row": row_no,"notes": notes,"values": data if held else {}, "unmapped": extras})
            if held:
                stats["held"] += 1
                continue
            result["rows"].append((name, sheet.title, row_no, data))
            stats["accepted"] += 1
            stats["sold"] += is_sold
            stats["warnings"] += bool(notes)
    if seen != set(LAYOUT):
        raise ValueError("Missing required register sheets: " + ", ".join(sorted(set(LAYOUT)-seen)))
    return result


def sort_key(value, kind):
    text = display(value).strip()
    if not text:
        return (2, "")
    if kind in {"number", "price"} and (number := price_decimal(text)) is not None:
        return (0, number)
    if kind == "size":
        parts = re.split(r"\s*[xX×]\s*", text)
        dimensions = tuple(price_decimal(part) for part in parts)
        if all(part is not None for part in dimensions):
            return (0, dimensions)
    if kind == "date":
        recognized = recognized_date(text)
        if recognized:
            return (0, recognized.replace(tzinfo=None))
    return (1, tuple(int(part) if i % 2 else part for i,part in
                     enumerate(re.split(r"([0-9]{1,128})", text.casefold()))))


def export(register, fields, records, selection, quantity_key, total):
    try:
        local = ZoneInfo("Asia/Kolkata")
    except ZoneInfoNotFoundError:
        local = timezone(timedelta(hours=5, minutes=30))
    today = datetime.now(local).date()
    book = Workbook()
    sheet = book.active
    sheet.title = register
    sheet.append([f"PH Steels | {register}"])
    sheet.append([f"{selection} | {today:%d %b %Y} | {len(records):,} records"])
    navy, yellow = "172D3B", "FFF1A8"
    sold_flags = [sold(register,row) for row in records]
    if any(sold_flags):
        legend = sheet.cell(3,1,"Yellow rows: NILL — completely sold out, nothing remaining")
        legend.font = Font(name="Calibri",bold=True,color=navy)
        legend.fill = PatternFill("solid",fgColor=yellow)
        legend.alignment = Alignment(wrap_text=True,vertical="center")
        sheet.row_dimensions[3].height = 66 if len(fields)==1 else 32
    for i,(key, heading) in enumerate(fields,1):
        cell = sheet.cell(4,i,heading)
        cell.data_type = "s"
        cell.font = Font(name="Calibri",bold=True,color="FFFFFF")
        cell.fill = PatternFill("solid",fgColor=navy)
        cell.alignment = Alignment(wrap_text=True,vertical="center")
        sheet.column_dimensions[letter(i)].width = min(42,max(14,len(heading)+3,max((len(display(row.get(key)))+2 for row in records),default=0)))
    for j,(row,is_sold) in enumerate(zip(records,sold_flags),5):
        lines = 1
        for i,(key, heading) in enumerate(fields,1):
            value = row.get(key)
            cell = sheet.cell(j,i)
            price = price_decimal(display(value).strip()) if field_type(heading) == "price" else None
            # Excel keeps at most 15 significant digits. Use a text cell when a number would lose precision.
            if price is not None and len(price.as_tuple().digits) <= 15:
                cell.value = price
                places = max(0, -price.as_tuple().exponent)
                cell.number_format = "0" + ("." + "0" * places if places else "")
            elif isinstance(value,dict):
                cell.value = datetime.fromisoformat(value["value"])
                cell.number_format = value["format"]
            else:
                cell.value = value
                if isinstance(value,str):
                    cell.data_type = "s"
                    if IDENT.search(heading) or (bill_field(heading) or "").endswith("Number"):
                        cell.number_format = "@"
                elif isinstance(value,Real) and heading in {"QTY.","TON","WEIGHT","WAIGHT","BALANCE","BALANCE/NILL"}:
                    cell.number_format = "0.000"
            cell.alignment = Alignment(wrap_text=True,vertical="center")
            cell.fill = PatternFill("solid",fgColor=yellow if is_sold else ("F0F5F7" if j%2 else "FFFFFF"))
            width = int(sheet.column_dimensions[letter(i)].width) - 2
            lines = max(lines, sum(max(1,(len(line)+width-1)//width) for line in display(value).splitlines()))
        sheet.row_dimensions[j].height = min(409, 15*lines)
    sheet["A1"].font = Font(name="Calibri",bold=True,color=navy,size=20)
    for j in (1,2,3):
        if len(fields) > 1 and sheet.cell(j,1).value is not None:
            sheet.merge_cells(start_row=j, start_column=1, end_row=j, end_column=len(fields))
    sheet.row_dimensions[1].height = 30
    sheet.row_dimensions[4].height = 32
    sheet.freeze_panes = "A5"
    sheet.auto_filter.ref = f"A4:{letter(len(fields))}{max(4,sheet.max_row)}"
    footer = sheet.max_row + 1
    quantity_column = next((i for i, (key, _) in enumerate(fields, 1) if key == quantity_key), 2)
    label_column = 2 if quantity_column == 1 else 1
    sheet.cell(footer, label_column, "Total weight")
    sheet.cell(footer, quantity_column, total).number_format = "0.000#########"
    for cell in sheet[footer]:
        cell.font = Font(bold=True, color=navy)
        cell.fill = PatternFill("solid", fgColor="E4F4FF")
    sheet.print_title_rows = "1:4"
    sheet.print_options.horizontalCentered = True
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    output = BytesIO()
    book.save(output)
    output.seek(0)
    return output, f"PH-Steels-{register.replace(' ','-')}-{today.isoformat()}.xlsx"
