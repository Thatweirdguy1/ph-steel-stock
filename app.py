import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from functools import wraps
from getpass import getpass
from hashlib import sha256
import json
from pathlib import Path
import os
import secrets
import sqlite3
import time
import unicodedata

from flask import Flask, abort, g, redirect, render_template, request, send_file, url_for
from werkzeug.security import check_password_hash, generate_password_hash
from column_order import ordered_columns, save_column_order

from workbook import (BAD_TEXT, BILL_FIELDS, LAYOUT, NUMBER, bill_field, display, export,
                      field_type, parse_workbook, price_decimal, recognized_date, sold, sort_key)

app = Flask(__name__, instance_relative_config=True)
app.config.update(DB=os.getenv("PH_DB") or str(Path(app.instance_path) / "stock.sqlite3"),
                  MAX_CONTENT_LENGTH=8*1024*1024, SECURE_COOKIE=os.getenv("PH_SECURE_COOKIE") == "1")
app.jinja_env.tests["match_field"] = lambda key: key.startswith("f") and key[1:].removeprefix("c").isdigit()
ROLES = ("Master", "View", "Create", "Edit")
SESSION_AGE = 8*60*60
SUGGESTED_FIELDS = {
    "SIZE", "SLIT SIZE", "COLOUR", "COLOUR CODE", "RMP/SMP", "GARD FILM",
    "GAURD FILM", "MPA", "GSM", "COTTING", "GL", "ITEM", "PPGL/PPGI",
    "COIL TYPE", "PARTY NAME", "PARTY NAME/ HOLD", "COMPNAY NAME", "COMPANY NAME",
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS roles (name TEXT PRIMARY KEY, password TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, role TEXT NOT NULL, csrf TEXT NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS attempts (ip TEXT PRIMARY KEY, reset INTEGER NOT NULL, count INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS stock (
 id INTEGER PRIMARY KEY, register TEXT NOT NULL, data TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
 deleted INTEGER NOT NULL DEFAULT 0, source_sheet TEXT, source_row INTEGER, source_hash TEXT
);
CREATE INDEX IF NOT EXISTS stock_register ON stock(register, deleted);
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, time TEXT NOT NULL, role TEXT NOT NULL,
 action TEXT NOT NULL, target TEXT NOT NULL, before TEXT, after TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fields (id INTEGER PRIMARY KEY, register TEXT NOT NULL, name TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS imports (hash TEXT PRIMARY KEY, report TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS previews (session TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stock_holds (
 item INTEGER PRIMARY KEY REFERENCES stock(id), customer TEXT NOT NULL, quantity TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS nill_requests (
 item INTEGER PRIMARY KEY REFERENCES stock(id), version INTEGER NOT NULL, data TEXT NOT NULL,
 role TEXT NOT NULL, requested_at TEXT NOT NULL, complete_hold INTEGER NOT NULL DEFAULT 0, units_removed TEXT
);
CREATE TABLE IF NOT EXISTS deletion_requests (
 item INTEGER PRIMARY KEY REFERENCES stock(id), version INTEGER NOT NULL,
 role TEXT NOT NULL, requested_at TEXT NOT NULL
);
"""


def db():
    if "db" not in g:
        filename = app.config["DB"]
        Path(filename).parent.mkdir(parents=True, exist_ok=True)
        g.db = sqlite3.connect(filename, timeout=15)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_error):
    connection = g.pop("db", None)
    if connection:
        connection.close()


def migrate():
    db().execute("PRAGMA journal_mode=WAL")
    db().executescript(SCHEMA)
    with db():
        db().execute("BEGIN IMMEDIATE")
        if "units_removed" not in {row["name"] for row in db().execute("PRAGMA table_info(nill_requests)")}:
            db().execute("ALTER TABLE nill_requests ADD COLUMN units_removed TEXT")
        if not db().execute("SELECT 1 FROM settings WHERE key='intake_dates_v1'").fetchone():
            for register, (_, _, _, _, headings) in LAYOUT.items():
                if not {"IN DATE", "DATE"}.intersection(headings) and not db().execute(
                    "SELECT 1 FROM fields WHERE register=? AND upper(trim(name))='IN DATE'", (register,)
                ).fetchone():
                    db().execute("INSERT INTO fields(register,name) VALUES (?,?)", (register, "In Date"))
            db().execute("INSERT INTO settings VALUES ('intake_dates_v1','1')")
        if not db().execute("SELECT 1 FROM settings WHERE key='out_dates_v1'").fetchone():
            for register, (_, _, _, _, headings) in LAYOUT.items():
                if not {"OUT DATE", "NILL DATE/"}.intersection(headings) and not db().execute(
                    "SELECT 1 FROM fields WHERE register=? AND active=1 AND upper(trim(name)) IN "
                    "('OUT DATE','NILL DATE','NILL DATE/','OUT DATE / NILL DATE')", (register,)
                ).fetchone():
                    db().execute("INSERT INTO fields(register,name) VALUES (?,?)", (register, "Out Date"))
            db().execute("INSERT INTO settings VALUES ('out_dates_v1','1')")
        if db().execute("SELECT 1 FROM settings WHERE key='bill_fields_v1'").fetchone():
            return
        changes = []
        for register, (_, _, _, _, headings) in LAYOUT.items():
            custom = db().execute("SELECT id,name,active FROM fields WHERE register=? ORDER BY id",
                                  (register,)).fetchall()
            for label in BILL_FIELDS:
                built_in = [name for name in headings if bill_field(name) == label]
                matches = [row for row in custom if bill_field(row["name"]) == label]
                if len(built_in) + len(matches) > 1:
                    raise ValueError(f"{register}: resolve equivalent fields for {label} before migration.")
                if matches and not matches[0]["active"]:
                    db().execute("UPDATE fields SET active=1 WHERE id=?", (matches[0]["id"],))
                    changes.append([register, matches[0]["name"], "restored"])
                elif not matches and not built_in:
                    db().execute("INSERT INTO fields(register,name) VALUES (?,?)", (register, label))
                    changes.append([register, label, "added"])
        db().execute("INSERT INTO settings VALUES ('bill_fields_v1','1')")
        if db().execute("SELECT 1 FROM roles").fetchone():
            g.role = "System"
            audit("Migrate bill fields", "Bill fields", after=changes)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def india_time(value):
    return datetime.fromisoformat(value).astimezone(timezone(timedelta(hours=5, minutes=30), "IST"))


def encode(value):
    return json.dumps(value, ensure_ascii=False, default=str, allow_nan=False)


def audit(action, target, before=None, after=None):
    db().execute("INSERT INTO audit(time,role,action,target,before,after) VALUES (?,?,?,?,?,?)",
                 (now(), g.role, action, str(target), encode(before), encode(after)))


def password_valid(value):
    return 12 <= len(value) <= 256


def setup(passwords):
    if not all(password_valid(value) for value in passwords.values()) or len(set(passwords.values())) != 4:
        raise ValueError("Set four distinct passwords, each 12 to 256 characters long.")
    hashes = [(role, generate_password_hash(value)) for role, value in passwords.items()]
    with db():
        db().execute("BEGIN IMMEDIATE")
        if db().execute("SELECT 1 FROM roles").fetchone():
            raise ValueError("Setup is already complete.")
        db().executemany("INSERT INTO roles VALUES (?,?)", hashes)
        g.role = "Master"
        audit("Initial setup", "Role passwords")


def digest(value):
    return sha256(value.encode()).hexdigest()


@app.before_request
def authenticate():
    g.session = None
    g.role = None
    token = request.cookies.get("ph_session","")
    if token:
        g.session = db().execute("SELECT * FROM sessions WHERE id=? AND expires>?", (digest(token),int(time.time()))).fetchone()
        if g.session:
            g.role = g.session["role"]
    if request.method == "POST":
        expected = request.host_url.rstrip("/")
        origin = request.headers.get("Origin")
        if origin and origin != expected:
            abort(403)
        if request.endpoint != "login":
            if not g.session or not secrets.compare_digest(g.session["csrf"], request.form.get("csrf","")):
                abort(403)


@app.after_request
def secure_headers(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    return response


def begin_mutation():
    db().execute("BEGIN IMMEDIATE")
    if not db().execute("SELECT 1 FROM sessions WHERE id=? AND expires>?",
                        (g.session["id"],int(time.time()))).fetchone():
        abort(403, "Your session has ended. Sign in again.")


def require(*roles):
    def decorate(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            if not g.role:
                return redirect(url_for("login"))
            if roles and g.role not in roles:
                abort(403)
            return fn(*args, **kwargs)
        return wrapped
    return decorate


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(409)
@app.errorhandler(413)
@app.errorhandler(429)
def error(err):
    return page("error", "Request could not be completed", message=err.description), err.code


def page(view, title, **values):
    if g.get("role") == "Master":
        values["pending_approval_count"] = db().execute("""
            SELECT (SELECT COUNT(*) FROM deletion_requests) + (SELECT COUNT(*) FROM nill_requests)
        """).fetchone()[0]
    if view == "record":
        register, columns = values["register"], values["columns"]
        incoming, outgoing = entry_sections(register, columns)
        purchase = [column for column in incoming if (bill_field(column[1]) or "").startswith("Purchase ")]
        values.update(incoming=incoming, outgoing=outgoing, purchase=purchase)
        values["outgoing_open"] = any(
            display(values["values"].get(key)).strip() or request.form.get(f"v{key}", "").strip()
            or request.form.get(f"clear{key}") for key, _ in outgoing)
        if values["editing"]:
            values["entry_options"] = entry_options(register, columns)
    return render_template("page.html", view=view, title=title, roles=ROLES, registers=LAYOUT,
                           display=display, sold=sold, field_type=field_type, bill_field=bill_field,
                           calendar_value=calendar_value, **values)


def calendar_value(value):
    parsed = recognized_date(display(value))
    return parsed.date().isoformat() if parsed else ""


@app.route("/login", methods=["GET","POST"])
def login():
    if request.method == "GET":
        ready = bool(db().execute("SELECT 1 FROM roles").fetchone())
        return page("login", "Sign in", ready=ready)
    role = request.form.get("role","")
    password = request.form.get("password","")
    ip = request.remote_addr or "unknown"
    stamp = int(time.time())
    with db():
        db().execute("BEGIN IMMEDIATE")
        db().execute("DELETE FROM attempts WHERE reset<=?", (stamp,))
        attempt = db().execute("SELECT count FROM attempts WHERE ip=?", (ip,)).fetchone()
        if attempt and attempt["count"] >= 10:
            abort(429, "Too many sign-in attempts. Try again in 15 minutes.")
        db().execute("INSERT INTO attempts VALUES (?,?,1) ON CONFLICT(ip) DO UPDATE SET count=count+1", (ip,stamp+900))
        match = db().execute("SELECT password FROM roles WHERE name=?", (role,)).fetchone()
    if not match or not password_valid(password) or not check_password_hash(match["password"],password):
        return page("login", "Sign in", ready=True, message="Access mode or password is incorrect."), 401
    token = secrets.token_urlsafe(32)
    remembered = request.form.get("remember") == "1"
    session_age = 30*24*60*60 if remembered else SESSION_AGE
    with db():
        db().execute("BEGIN IMMEDIATE")
        if db().execute("SELECT password FROM roles WHERE name=?", (role,)).fetchone()["password"] != match["password"]:
            abort(409, "The password changed. Sign in again.")
        db().execute("DELETE FROM attempts WHERE ip=?", (ip,))
        db().execute("DELETE FROM sessions WHERE expires<=?", (stamp,))
        db().execute("DELETE FROM previews WHERE session NOT IN (SELECT id FROM sessions)")
        if g.session:
            db().execute("DELETE FROM sessions WHERE id=?", (g.session["id"],))
        db().execute("INSERT INTO sessions VALUES (?,?,?,?)", (digest(token),role,secrets.token_urlsafe(32),stamp+session_age))
    response = redirect(url_for("home"))
    response.set_cookie("ph_session",token,httponly=True,secure=app.config["SECURE_COOKIE"],samesite="Strict",
                        max_age=session_age if remembered else None)
    return response


@app.post("/logout")
@require()
def logout():
    with db():
        db().execute("DELETE FROM sessions WHERE id=?", (g.session["id"],))
        db().execute("DELETE FROM previews WHERE session=?", (g.session["id"],))
    response = redirect(url_for("login"))
    response.delete_cookie("ph_session",secure=app.config["SECURE_COOKIE"],httponly=True,samesite="Strict")
    return response


def fields(register):
    if register not in LAYOUT:
        abort(404)
    headings = list(LAYOUT[register][4])
    if register == "GP COIL":
        headings[5] = "Company"
    return [(str(i), "WEIGHT" if name == "WAIGHT" else name) for i,name in enumerate(headings)] + [
        (f"c{row['id']}",row["name"]) for row in db().execute(
            "SELECT id,name FROM fields WHERE register=? AND active=1 ORDER BY id",(register,))]


OUT_DATE_HEADINGS = {"OUT DATE", "NILL DATE", "NILL DATE/", "OUT DATE / NILL DATE"}


def entry_sections(register, columns):
    coil, status = str(LAYOUT[register][3]), str(LAYOUT[register][2])
    incoming, outgoing, purchase = [], [], []
    for column in columns:
        key, name = column
        heading = name.strip().upper()
        bill = bill_field(name) or ""
        if bill.startswith("Purchase "):
            purchase.append(column)
        elif (bill.startswith("Sale ") or bill == "Client Name" or key == status
              or heading in OUT_DATE_HEADINGS | {"PARTY NAME", "PARTY NAME/ HOLD", "DISPATCH", "CUTTING DATE"}):
            outgoing.append(column)
        else:
            incoming.append(column)
    incoming.sort(key=lambda column: 0 if column[0] == coil else
                  1 if column[1].strip().upper() in {"IN DATE", "DATE"} else 2)
    outgoing.sort(key=lambda column: column[1].strip().upper() not in OUT_DATE_HEADINGS)
    return incoming + purchase, outgoing


def labels(columns):
    names = [name for _,name in columns]
    from openpyxl.utils import get_column_letter
    return {key: (name if name.strip() else "Blank heading") +
            (f" · Column {get_column_letter(int(key)+1)}" if key.isdigit() and (names.count(name)>1 or not name.strip()) else "")
            for key,name in columns}


@app.get("/")
@require()
def home():
    query = request.args.get("q", "").strip()
    terms = search_text(query).split()
    matches = []
    if terms:
        columns = {register: fields(register) for register in LAYOUT}
        bill_keys = {register: {bill_field(name): key for key, name in register_fields}
                     for register, register_fields in columns.items()}
        for row in db().execute("SELECT id,register,data FROM stock WHERE deleted=0 ORDER BY register,id"):
            register = row["register"]
            data = json.loads(row["data"])
            if register in columns and matches_search(data, columns[register], terms):
                keys = bill_keys[register]
                matches.append((row["id"], register, display(data.get(str(LAYOUT[register][3]))),
                                display(data.get(keys.get("Sale Bill Number"))),
                                display(data.get(keys.get("Purchase Bill Number"))), sold(register, data)))
    pages = max(1, (len(matches)+49)//50)
    current = min(pages, max(1, request.args.get("page", 1, type=int)))
    return page("home", "Stock registers", query=query, matches=matches[(current-1)*50:current*50],
                count=len(matches), current=current, pages=pages)


@app.get("/new")
@require("Master", "Create", "Edit")
def choose_register():
    register = request.args.get("register")
    if register not in LAYOUT:
        abort(400, "Select a stock register.")
    return redirect(url_for("new", register=register))


@app.get("/find-stock")
@require()
def find_stock():
    criteria = {key: request.args.get(key, "").strip() for key in (
        "register", "thickness", "width", "quantity", "colour", "thickness_tolerance",
        "width_tolerance", "alternate_colours")}
    register = criteria["register"]
    exact, substitutes = [], []
    searched = bool(request.args)
    message = None
    if searched:
        required = [price_decimal(criteria[key]) for key in ("thickness", "width", "quantity")]
        tolerances = [price_decimal(criteria[key] or "0") for key in ("thickness_tolerance", "width_tolerance")]
        if register not in LAYOUT:
            message = "Select a stock register."
        elif any(value is None or value <= 0 for value in required):
            message = "Enter a positive thickness, width and minimum quantity."
        elif any(value is None or value < 0 for value in tolerances):
            message = "Enter nonnegative tolerances or leave them blank."
        else:
            thickness, width, quantity = required
            thickness_tolerance, width_tolerance = tolerances
            headings = LAYOUT[register][4]
            size_key = str(headings.index("SLIT SIZE" if register == "SLIT COIL" else "SIZE"))
            colour_key = str(headings.index("COLOUR")) if "COLOUR" in headings else None
            code_key = str(headings.index("COLOUR CODE ")) if "COLOUR CODE " in headings else None
            colour = search_text(criteria["colour"])
            alternatives = {search_text(value) for value in criteria["alternate_colours"].split(",")} - {""}
            for row in db().execute("""SELECT id,data FROM stock WHERE register=? AND deleted=0
                                       AND id NOT IN (SELECT item FROM stock_holds) ORDER BY id""", (register,)):
                data = json.loads(row["data"])
                if sold(register, data):
                    continue
                size = display(data.get(size_key)).strip()
                rank, dimensions = sort_key(size, "size")
                available_key, amount_heading = hold_quantity_field(register, data)
                amount = price_decimal(display(data.get(available_key)).strip())
                if rank != 0 or len(dimensions) != 2 or amount is None or amount < quantity:
                    continue
                actual_thickness, actual_width = dimensions
                if actual_thickness <= 0 or actual_width <= 0:
                    continue
                dt, dw = abs(actual_thickness-thickness), abs(actual_width-width)
                if dt > thickness_tolerance or dw > width_tolerance:
                    continue
                recorded_colour = display(data.get(colour_key))
                recorded_code = display(data.get(code_key))
                colours = {search_text(recorded_colour), search_text(recorded_code)}
                same_colour = not colour or colour in colours
                if not same_colour and not (colours & alternatives):
                    continue
                matches = exact if dt == dw == 0 and same_colour else substitutes
                matches.append((row["id"], display(data.get(str(LAYOUT[register][3]))), size, amount, amount_heading,
                                recorded_colour, recorded_code))
    return page("find_stock", "Find stock for an order", criteria=criteria, searched=searched and not message,
                message=message, exact=exact, substitutes=substitutes), 400 if message else 200


def query_arguments(columns):
    names = {"q", "status", "sort", "direction"} | {f"f{key}" for key,_ in columns}
    arguments = {key: value.strip() for key,value in request.args.items() if key in names and value.strip()}
    column, _, direction = request.args.get("column_order","").partition(":")
    if column in dict(columns) and direction in ("asc", "desc"):
        arguments.update(sort=column, direction=direction)
    return arguments


def search_text(value):
    return " ".join(unicodedata.normalize("NFKC", display(value)).casefold().split())


def entry_options(register, columns):
    keys = [key for key, name in columns
            if name.strip().upper() in SUGGESTED_FIELDS or bill_field(name) == "Client Name"]
    if not keys:
        return {}
    options = {key: {} for key in keys}
    for row in db().execute("SELECT data FROM stock WHERE register=? AND deleted=0 ORDER BY id", (register,)):
        data = json.loads(row["data"])
        for key in keys:
            value = " ".join(display(data.get(key)).split())
            if value:
                options[key].setdefault(search_text(value), value)
    return {key: sorted(choices.values(), key=search_text) for key, choices in options.items()}


def matches_field(value, term, kind):
    text = search_text(value)
    if not term.startswith("=") or len(term) == 1:
        return term in text
    expected = term[1:].lstrip()
    if kind in ("number", "price") and (number := price_decimal(expected)) is not None:
        return price_decimal(text) == number
    if kind == "date" and (date := recognized_date(expected)):
        actual = recognized_date(text)
        return actual is not None and actual.date() == date.date()
    return text == expected


def matches_column(data, key, term, kind, colour, colour_code):
    value = data.get(key)
    if matches_field(value, term, kind):
        return True
    return bool(key == colour_code and colour is not None and search_text(value)
                and not term.startswith("=") and term in search_text(data.get(colour)))


def matches_search(data, columns, terms):
    text = " ".join(search_text(data.get(key)) for key,_ in columns)
    return all(term in text for term in terms)


def nill_approvals_by_item(register):
    return {item: (time, event_id) for item, time, event_id in db().execute("""
        SELECT stock.id, audit.time, MAX(audit.id)
        FROM stock JOIN audit ON audit.target=CAST(stock.id AS TEXT)
        WHERE stock.register=? AND audit.action='Approve NILL' GROUP BY stock.id
    """, (register,))}


def selection(register, columns, full=False, arguments=None, approvals=None):
    newest_first = arguments is not None
    rows = [(row["id"],json.loads(row["data"])) for row in db().execute(
        "SELECT id,data FROM stock WHERE register=? AND deleted=0 ORDER BY id",(register,))]
    if arguments is None:
        arguments = query_arguments(columns)
    terms = search_text(arguments.get("q")).split()
    status = arguments.get("status")
    filters = [(key, search_text(arguments[f"f{key}"]), field_type(name))
               for key,name in columns if f"f{key}" in arguments]
    named_columns = {name.strip().upper(): key for key,name in columns}
    colour, colour_code = named_columns.get("COLOUR"), named_columns.get("COLOUR CODE")
    if not full:
        rows = [(key,data) for key,data in rows
                if (status not in {"sold","unmarked"} or sold(register,data)==(status=="sold"))
                and all(matches_column(data,k,term,kind,colour,colour_code) for k,term,kind in filters)
                and (not terms or matches_search(data,columns,terms))]
    order = arguments.get("sort")
    if order in dict(columns):
        kind = field_type(dict(columns)[order])
        ranked = [(sort_key(data.get(order),kind), key, data) for key,data in rows]
        ranked.sort(key=lambda row: row[0], reverse=arguments.get("direction")=="desc")
        ranked.sort(key=lambda row: row[0][0])
        rows = [(key,data) for _,key,data in ranked]
    elif not full and status == "sold":
        if approvals is None:
            approvals = nill_approvals_by_item(register)
        date_keys = [key for key, name in columns if name.strip().upper() in OUT_DATE_HEADINGS]
        def nill_order(row):
            item, data = row
            if item in approvals:
                return approvals[item]
            for key in date_keys:
                date = recognized_date(display(data.get(key)))
                if date:
                    return date.date().isoformat(), item
            return "", item
        rows.sort(key=nill_order, reverse=True)
    elif newest_first:
        date_key = named_columns.get("IN DATE", named_columns.get("DATE"))
        purchase_key = next((key for key, name in columns if bill_field(name) == "Purchase Bill Date"), None)
        def intake_order(row):
            item, data = row
            date = (recognized_date(display(data.get(date_key))) or
                    recognized_date(display(data.get(purchase_key))))
            return (date.date().toordinal() if date else 0, item)
        rows.sort(key=intake_order, reverse=True)
    return rows


@app.get("/register/<register>")
@require()
def register_view(register):
    columns = fields(register)
    arguments = query_arguments(columns)
    arguments.setdefault("status", "unmarked")
    archive = arguments["status"] == "sold"
    approvals = nill_approvals_by_item(register) if archive else {}
    rows = selection(register, columns, arguments=arguments, approvals=approvals)
    approved_at = {item: india_time(time) for item, (time, _) in approvals.items()}
    field_labels = labels(columns)
    filter_labels = {"q": "Search", "status": "Stock status", **{f"f{k}":field_labels[k] for k,_ in columns}}
    active = [(key, label, {"sold":"NILL — Sold out", "unmarked":"Not marked NILL"}.get(arguments[key], arguments[key])
               if key=="status" else arguments[key], {k:v for k,v in arguments.items() if k!=key})
              for key,label in filter_labels.items() if key in arguments]
    held = {row["item"] for row in db().execute(
        "SELECT item FROM stock_holds JOIN stock ON stock.id=item WHERE register=?", (register,))}
    pending = {row["item"] for row in db().execute(
        "SELECT item FROM nill_requests JOIN stock ON stock.id=item WHERE register=?", (register,))}
    pending_delete = {row["item"] for row in db().execute(
        "SELECT item FROM deletion_requests JOIN stock ON stock.id=item WHERE register=?", (register,))}
    coil_key = str(LAYOUT[register][3])
    bill_order = {name: index for index, name in enumerate(BILL_FIELDS)}
    purchase = sorted((column for column in columns if (bill_field(column[1]) or "").startswith("Purchase ")),
                      key=lambda column: bill_order[bill_field(column[1])])
    sales = sorted((column for column in columns if (bill_field(column[1]) or "") in BILL_FIELDS[:4]),
                   key=lambda column: bill_order[bill_field(column[1])])
    stock_columns = [(key, name) for key, name in columns if key != coil_key and not bill_field(name)]
    in_date = "DATE" if register in {"GL", "CR COIL"} else "IN DATE"
    split = next((index + 1 for index, (key, name) in enumerate(stock_columns)
                  if key.isdigit() and name == in_date), len(stock_columns))
    table_columns = [column for column in columns if column[0] == coil_key] + (
        stock_columns[:split] + purchase + stock_columns[split:] + sales)
    table_columns = ordered_columns(db(), register, table_columns)
    return page("register",register,register=register,columns=table_columns,labels=field_labels,rows=rows,held=held,
                count=len(rows),arguments=arguments,active=active,pending=pending,pending_delete=pending_delete,
                archive=archive,approved_at=approved_at,
                **quantity_summary(register, rows))


@app.post("/register/<register>/column-order")
@require("Master")
def change_column_order(register):
    columns = fields(register)
    with db():
        begin_mutation()
        try:
            order = save_column_order(db(), register, columns, request.form.getlist("column"))
        except ValueError as exc:
            abort(400, str(exc))
        audit("Change column order", register, after=[key for key, _ in order])
    return redirect(url_for("register_view", register=register))


@app.get("/register/<register>/export")
@require()
def export_view(register):
    columns = fields(register)
    if request.args.get("download") != "1":
        return page("export","Export Excel",register=register,columns=columns,labels=labels(columns),arguments=query_arguments(columns))
    chosen = set(request.args.getlist("column"))
    included = [(key,name) for key,name in columns if key in chosen]
    if not included:
        abort(400,"Select at least one export column.")
    full = request.args.get("scope") == "full"
    rows = selection(register, columns, full)
    quantity_key, _, total, _ = stock_quantity(register, rows)
    data, name = export(register,included,[row for _,row in rows],
                        "Complete register" if full else "Filtered selection", quantity_key, total)
    return send_file(data,as_attachment=True,download_name=name,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def stock_quantity(register, rows):
    key, heading = next((str(i), name) for i, name in enumerate(LAYOUT[register][4])
                        if name in {"QTY.", "TON", "WEIGHT", "WAIGHT"})
    total = Decimal(0)
    missing = 0
    for _, data in rows:
        value = data.get(key)
        amount = Decimal(str(value)) if type(value) in (int, float) else price_decimal(display(value).strip())
        if amount is None or not amount.is_finite():
            missing += 1
        else:
            total += amount
    return key, heading, total, missing


def quantity_summary(register, rows):
    _, heading, total, missing = stock_quantity(register, rows)
    return dict(quantity_label={"QTY.": "Total quantity", "TON": "Total tonnage"}.get(heading, "Total weight"),
                total=format(total.normalize(), "f"), missing_quantity=missing)


@app.get("/register/<register>/summary")
@require()
def register_summary(register):
    columns = fields(register)
    arguments = query_arguments(columns)
    has_filters = any(key == "q" or key.startswith("f") or
                      (key == "status" and value in {"sold", "unmarked"})
                      for key, value in arguments.items())
    filtered = has_filters and request.args.get("scope") != "full"
    headings = LAYOUT[register][4]
    colour_index = str(headings.index("COLOUR")) if "COLOUR" in headings else None
    colours = Counter()
    colour_labels = {}
    rows = selection(register, columns, full=not filtered)
    sold_count = 0
    for _, data in rows:
        sold_count += sold(register, data)
        if colour_index is not None:
            colour = data.get(colour_index)
            key = search_text(colour)
            colour_labels.setdefault(key, " ".join(display(colour).split()) or "Unspecified")
            colours[key] += 1
    chart = [(colour_labels[key], colours[key]) for key in sorted(colours, key=lambda key: (-colours[key], not key, key))]
    return page("summary", f"{register} summary", register=register, count=len(rows), sold_count=sold_count,
                arguments=arguments, columns=columns, labels=labels(columns), has_filters=has_filters, filtered=filtered,
                tracks_nill=True, tracks_colour=colour_index is not None,
                chart=chart, chart_max=max(colours.values(), default=1), **quantity_summary(register, rows))


def record(register, item):
    row = db().execute("SELECT * FROM stock WHERE register=? AND id=?",(register,item)).fetchone()
    if not row:
        abort(404)
    return row


@app.get("/register/<register>/entry/<int:item>/history")
@require()
def coil_history(register, item):
    columns = fields(register)
    row = record(register, item)
    if row["deleted"] and g.role != "Master":
        abort(404)
    names = labels(columns)
    events = []
    for event in db().execute(
        """SELECT time,role,action,before,after FROM audit
           WHERE target=? AND action IN ('Create','Import entry','Edit','Delete','Restore',
                                         'Hold stock','Cancel hold','Complete hold','Approve NILL','Reject NILL','Request NILL',
                                         'Request deletion','Reject deletion')
           ORDER BY id DESC""", (str(item),)
    ):
        changes = []
        if event["action"] == "Edit":
            before, after = json.loads(event["before"]), json.loads(event["after"])
            changes = [(names[key], display(before.get(key)), display(after.get(key)))
                       for key, _ in columns if before.get(key) != after.get(key)]
        elif event["action"] in {"Request NILL", "Approve NILL", "Reject NILL"}:
            details = json.loads(event["after"]) or {}
            changes = [(label, "", details[key]) for key, label in
                       (("units_removed", "Quantity removed"), ("remarks", "Master remarks")) if details.get(key)]
        events.append((event["time"], event["role"], event["action"], changes))
    return page("coil_history", "Coil history", register=register, item=item,
                coil=display(json.loads(row["data"]).get(str(LAYOUT[register][3]))), events=events)


def hold_quantity_field(register, data):
    headings = LAYOUT[register][4]
    for index, heading in enumerate(headings):
        if heading in {"BALANCE", "BALANCE/NILL"} and display(data.get(str(index))).strip():
            return str(index), heading
    return next((str(index), "WEIGHT" if heading == "WAIGHT" else heading)
                for index, heading in enumerate(headings) if heading in {"QTY.", "TON", "WEIGHT", "WAIGHT"})


def nill_key(register):
    index = LAYOUT[register][2]
    return str(index) if index is not None else "_status"


def nill_units():
    quantity = price_decimal(request.form.get("units_removed", ""))
    if quantity is None or quantity <= 0:
        abort(400, "Enter a positive quantity removed for the NILL request.")
    return format(quantity, "f")


def request_nill(item, version, data, complete_hold=False, units_removed=None):
    units_removed = units_removed if units_removed is not None else nill_units()
    db().execute(
        """INSERT INTO nill_requests(item,version,data,role,requested_at,complete_hold,units_removed)
           VALUES (?,?,?,?,?,?,?) ON CONFLICT(item) DO UPDATE SET version=excluded.version,
           data=excluded.data, role=excluded.role, requested_at=excluded.requested_at,
           complete_hold=excluded.complete_hold, units_removed=excluded.units_removed""",
        (item, version, encode(data), g.role, datetime.now(timezone.utc).isoformat(), complete_hold, units_removed))
    audit("Request NILL", item, after={"units_removed": units_removed})


@app.get("/nill/approvals")
@app.get("/approvals")
@require("Master")
def approvals():
    requests = db().execute(
        """SELECT nill_requests.*, stock.register, stock.data AS live_data, stock.deleted,
                  stock.version AS live_version,
                  EXISTS(SELECT 1 FROM stock_holds WHERE item=stock.id) AS held
           FROM nill_requests JOIN stock ON stock.id=nill_requests.item
           ORDER BY requested_at DESC, item DESC""").fetchall()
    entries = [(row, json.loads(row["live_data"]), india_time(row["requested_at"])) for row in requests]
    deletions = db().execute(
        """SELECT deletion_requests.*, stock.register, stock.data, stock.version AS live_version,
                  EXISTS(SELECT 1 FROM stock_holds WHERE item=stock.id) AS held
           FROM deletion_requests JOIN stock ON stock.id=deletion_requests.item
           ORDER BY requested_at DESC, item DESC""").fetchall()
    return page("approvals", "Approvals", entries=entries,
                deletions=[(row, json.loads(row["data"]), india_time(row["requested_at"])) for row in deletions])


@app.post("/register/<register>/entry/<int:item>/nill")
@require("Master", "Edit")
def mark_nill(register, item):
    with db():
        begin_mutation()
        row = record(register, item)
        before = json.loads(row["data"])
        action = request.form.get("action")
        pending = db().execute("SELECT * FROM nill_requests WHERE item=?", (item,)).fetchone()
        if action in {"approve", "reject"}:
            if g.role != "Master":
                abort(403)
            if not pending or request.form.get("version") != str(pending["version"]) or request.form.get("requested_at") != pending["requested_at"]:
                abort(409, "The request changed. Reload the approval queue.")
            remarks = request.form.get("remarks", "").strip()
            if len(remarks) > 500 or BAD_TEXT.search(remarks):
                abort(400, "Enter up to 500 characters for the remarks.")
            decision_details = {"units_removed": pending["units_removed"], "remarks": remarks}
            if action == "reject":
                db().execute("DELETE FROM nill_requests WHERE item=?", (item,))
                audit("Reject NILL", item, after=decision_details)
                return redirect(url_for("approvals", _anchor="nill-approvals"))
        elif action != "request":
            abort(400)
        reviewed_version = request.form.get("version")
        if action == "approve":
            reviewed_version = request.form.get("reviewed_version", reviewed_version)
        if row["deleted"] or sold(register, before) or reviewed_version != str(row["version"]):
            abort(409, "This entry changed. Review it before marking it NILL.")
        hold = db().execute("SELECT 1 FROM stock_holds WHERE item=?", (item,)).fetchone()
        complete_hold = action == "approve" and pending["complete_hold"]
        if complete_hold and (not hold or pending["version"] != row["version"]):
            abort(409, "The hold changed. Ask for a fresh hold completion request.")
        if hold and not complete_hold:
            abort(409, "Complete or cancel the hold before marking this entry NILL.")
        after = json.loads(pending["data"]) if complete_hold else {**before, nill_key(register): "NILL"}
        if g.role != "Master":
            request_nill(item, row["version"], after)
        else:
            db().execute("UPDATE stock SET data=?, version=version+1 WHERE id=?", (encode(after), item))
            if hold:
                db().execute("DELETE FROM stock_holds WHERE item=?", (item,))
            db().execute("DELETE FROM nill_requests WHERE item=?", (item,))
            audit("Approve NILL", item, before, {"data": after, **decision_details} if action == "approve" else after)
    return redirect(url_for("approvals", _anchor="nill-approvals") if action == "approve" else url_for("entry", register=register, item=item))


@app.route("/register/<register>/entry/<int:item>/hold", methods=["GET", "POST"])
@require("Master", "Edit")
def stock_hold(register, item):
    if register not in LAYOUT:
        abort(404)
    with db():
        if request.method == "POST":
            begin_mutation()
        row = record(register, item)
        data = json.loads(row["data"])
        if row["deleted"] or sold(register, data):
            abort(409, "This entry is no longer eligible for a hold.")
        hold = db().execute("SELECT customer,quantity FROM stock_holds WHERE item=?", (item,)).fetchone()
        quantity_key, heading = hold_quantity_field(register, data)
        available = price_decimal(display(data.get(quantity_key)).strip())
        if request.method == "POST":
            if request.form.get("version") != str(row["version"]):
                abort(409, "This entry changed. Reopen the hold before continuing.")
            action = request.form.get("action")
            if action == "hold" and not hold:
                customer = request.form.get("customer", "").strip()
                quantity = price_decimal(request.form.get("quantity", "").strip())
                if not customer or len(customer) > 200 or BAD_TEXT.search(customer):
                    abort(400, "Enter a customer name up to 200 characters.")
                if quantity is None or quantity <= 0 or available is None or quantity > available:
                    abort(400, "Enter a positive quantity up to the recorded balance.")
                db().execute("INSERT INTO stock_holds VALUES (?,?,?)", (item, customer, str(quantity)))
                audit("Hold stock", item, after={"customer": customer, "quantity": str(quantity)})
            elif action in {"complete", "cancel"} and hold:
                if action == "complete":
                    quantity = Decimal(hold["quantity"])
                    if available is None or quantity > available:
                        abort(409, "The recorded balance cannot cover this hold.")
                    remaining = available - quantity
                    data[quantity_key] = int(remaining) if remaining == remaining.to_integral_value() else float(remaining)
                    if remaining == 0:
                        data[nill_key(register)] = "NILL"
                        if g.role != "Master":
                            request_nill(item, row["version"], data, complete_hold=True, units_removed=hold["quantity"])
                            return redirect(url_for("entry", register=register, item=item))
                    db().execute("UPDATE stock SET data=? WHERE id=?", (encode(data), item))
                    audit("Complete hold", item, dict(hold), {"remaining": str(remaining)})
                    if remaining == 0:
                        audit("Approve NILL", item)
                else:
                    audit("Cancel hold", item, dict(hold))
                db().execute("DELETE FROM stock_holds WHERE item=?", (item,))
            else:
                abort(409, "The hold state changed. Reopen the entry before continuing.")
            db().execute("UPDATE stock SET version=version+1 WHERE id=?", (item,))
            return redirect(url_for("register_view", register=register))
    return page("hold", "Stock hold", register=register, row=row, hold=hold, available=available,
                heading=heading, coil=display(data.get(str(LAYOUT[register][3]))))


def read_record(columns, original):
    values = original.copy()
    for key, name in columns:
        if f"v{key}" not in request.form:
            continue
        text = request.form[f"v{key}"]
        if len(text)>32767 or BAD_TEXT.search(text):
            raise ValueError(f"Invalid text in {labels(columns)[key]}.")
        if text == display(original.get(key)):
            continue
        kind = field_type(name)
        if kind == "date":
            existing = calendar_value(original.get(key))
            if text and text == existing:
                continue
            if not text and not existing and not request.form.get(f"clear{key}"):
                continue
        if not text.strip():
            values.pop(key,None)
        elif kind == "price":
            if price_decimal(text.strip()) is None:
                raise ValueError(f"Enter a decimal number for {name}, or leave it blank.")
            values[key] = text.strip()
        elif kind == "number" and NUMBER.fullmatch(text.strip()) and len(text.strip())<25:
            values[key] = float(text) if "." in text else int(text)
        elif kind == "date":
            value = recognized_date(text)
            if value is None or value.tzinfo is not None or value.time() != datetime.min.time():
                raise ValueError(f"Enter a valid date for {name} as YYYY-MM-DD, or leave it blank.")
            values[key] = {"value":value.date().isoformat(),"format":"yyyy-mm-dd"}
        else:
            values[key] = text
    return values


def duplicate_warning(register, columns, values, row=None, before=None):
    coil_key = str(LAYOUT[register][3])
    coil = search_text(values.get(coil_key))
    if not coil or (before is not None and coil == search_text(before.get(coil_key))):
        return None
    matches = [(candidate["id"], display(data.get(coil_key))) for candidate in db().execute(
        "SELECT id,data FROM stock WHERE register=? AND deleted=0 ORDER BY id", (register,))
        if search_text((data := json.loads(candidate["data"])).get(coil_key)) == coil]
    if not matches:
        return None
    confirmation = digest(encode([coil, matches]))
    if request.form.get("confirm_duplicate") == confirmation:
        return None
    return page("record", f"Entry {row['id']}" if row else "New entry",
                register=register, columns=columns, labels=labels(columns), values=before or {},
                row=row, editing=True, coil_matches=matches, confirm_duplicate=confirmation), 409


@app.route("/register/<register>/new",methods=["GET","POST"])
@require("Master","Create","Edit")
def new(register):
    columns = fields(register)
    if request.method == "POST":
        try:
            values = read_record(columns,{})
        except ValueError as exc:
            return page("record","New entry",register=register,columns=columns,labels=labels(columns),values={},editing=True,message=str(exc)),400
        with db():
            begin_mutation()
            if warning := duplicate_warning(register, columns, values):
                return warning
            proposed = values.copy() if sold(register, values) and g.role != "Master" else None
            if proposed:
                values.pop(nill_key(register), None)
            cursor = db().execute("INSERT INTO stock(register,data) VALUES (?,?)",(register,encode(values)))
            audit("Create",cursor.lastrowid,after=values)
            if sold(register, values):
                audit("Approve NILL", cursor.lastrowid)
            if proposed:
                request_nill(cursor.lastrowid, 1, proposed)
        return redirect(url_for("entry",register=register,item=cursor.lastrowid))
    return page("record","New entry",register=register,columns=columns,labels=labels(columns),values={},editing=True)


@app.route("/register/<register>/entry/<int:item>",methods=["GET","POST"])
@require()
def entry(register,item):
    columns = fields(register)
    editing = request.args.get("edit") == "1"
    if (editing or request.method=="POST") and g.role not in ("Master","Edit"):
        abort(403)
    if request.method == "POST":
        with db():
            begin_mutation()
            row = record(register,item)
            if row["deleted"] or request.form.get("version") != str(row["version"]):
                abort(409,"This entry changed since you opened it. Reopen it before saving.")
            before = json.loads(row["data"])
            try:
                after = read_record(fields(register),before)
            except ValueError as exc:
                return page("record",f"Entry {item}",register=register,columns=columns,labels=labels(columns),
                            row=row,values=before,editing=True,message=str(exc)),400
            if warning := duplicate_warning(register, columns, after, row, before):
                return warning
            if db().execute("SELECT 1 FROM stock_holds WHERE item=?", (item,)).fetchone():
                key, _ = hold_quantity_field(register, before)
                if sold(register, after) or hold_quantity_field(register, after)[0] != key or before.get(key) != after.get(key):
                    abort(409, "Complete or cancel the hold before changing the recorded balance or marking this entry NILL.")
            proposed = None
            if sold(register, after) and not sold(register, before) and g.role != "Master":
                proposed = after.copy()
                status = nill_key(register)
                if status in before:
                    after[status] = before[status]
                else:
                    after.pop(status, None)
            db().execute("UPDATE stock SET data=?, version=version+1 WHERE id=?",(encode(after),item))
            audit("Edit",item,before,after)
            if sold(register, after) and not sold(register, before):
                audit("Approve NILL", item)
            if proposed:
                request_nill(item, row["version"] + 1, proposed)
        return redirect(url_for("entry",register=register,item=item))
    row = record(register,item)
    if row["deleted"] and g.role != "Master":
        abort(404)
    return page("record","Entry details",register=register,columns=columns,labels=labels(columns),
                values=json.loads(row["data"]),row=row,editing=editing and not row["deleted"],
                pending_delete=db().execute("SELECT 1 FROM deletion_requests WHERE item=?", (item,)).fetchone(),
                pending_nill=db().execute("SELECT version FROM nill_requests WHERE item=?", (item,)).fetchone())


@app.post("/register/<register>/entry/<int:item>/<action>")
@require("Master","Edit","Create")
def change_deleted(register,item,action):
    if action not in {"delete", "restore", "approve-delete", "reject-delete"}:
        abort(404)
    if action != "delete" and g.role != "Master":
        abort(403)
    if action in {"delete", "approve-delete"}:
        password_hash = os.getenv("PH_DELETE_PASSWORD_HASH")
        if not password_hash:
            abort(503, "The deletion password is not configured.")
        supplied = request.form.get("delete_password", "")
        stamp = int(time.time())
        with db():
            begin_mutation()
            attempt = db().execute("SELECT count FROM attempts WHERE ip='delete-password' AND reset>?", (stamp,)).fetchone()
            if attempt and attempt["count"] >= 10:
                abort(429, "Too many deletion password attempts. Try again in 15 minutes.")
            valid = len(supplied) == 4 and supplied.isascii() and supplied.isdecimal() and check_password_hash(password_hash, supplied)
            if valid:
                db().execute("DELETE FROM attempts WHERE ip='delete-password'")
            else:
                db().execute("""INSERT INTO attempts VALUES ('delete-password',?,1)
                    ON CONFLICT(ip) DO UPDATE SET count=CASE WHEN reset<=? THEN 1 ELSE count+1 END,
                    reset=CASE WHEN reset<=? THEN excluded.reset ELSE reset END""", (stamp+900, stamp, stamp))
        if not valid:
            abort(403, "The deletion password is incorrect.")
    decision = action in {"approve-delete", "reject-delete"}
    queue = url_for("approvals", _anchor="deletion-approvals")
    with db():
        begin_mutation()
        row = record(register,item)
        pending = db().execute("SELECT * FROM deletion_requests WHERE item=?", (item,)).fetchone()
        if decision:
            if not pending or request.form.get("requested_at") != pending["requested_at"]:
                abort(409, "The deletion request changed. Reload the approval queue.")
            if action == "reject-delete":
                db().execute("DELETE FROM deletion_requests WHERE item=?", (item,))
                audit("Reject deletion", item)
                return redirect(queue)
        deleted = action != "restore"
        if bool(row["deleted"])==deleted or str(row["version"])!=request.form.get("version"):
            abort(409,"This entry changed. Reopen it before continuing.")
        if deleted and db().execute("SELECT 1 FROM stock_holds WHERE item=?", (item,)).fetchone():
            abort(409, "Complete or cancel the hold before deleting this entry.")
        db().execute("UPDATE stock SET deleted=?, version=version+1 WHERE id=?",(deleted,item))
        data = json.loads(row["data"])
        audit("Delete" if deleted else "Restore",item,{"deleted":not deleted,"data":data},{"deleted":deleted,"data":data})
        if deleted:
            db().execute("DELETE FROM deletion_requests WHERE item=?", (item,))
            db().execute("DELETE FROM nill_requests WHERE item=?", (item,))
    return redirect(queue if decision else url_for("register_view",register=register))


@app.route("/admin",methods=["GET","POST"])
@require("Master")
def admin():
    if request.method == "POST":
        action = request.form.get("action")
        with db():
            begin_mutation()
            if action=="password":
                role,password = request.form.get("role"),request.form.get("password","")
                if role not in ROLES or not password_valid(password):
                    abort(400,"Choose a role and enter a password of 12 to 256 characters.")
                if any(check_password_hash(row["password"],password) for row in db().execute("SELECT password FROM roles WHERE name<>?",(role,))):
                    abort(400,"Use a different password for every role.")
                db().execute("UPDATE roles SET password=? WHERE name=?",(generate_password_hash(password),role))
                db().execute("DELETE FROM sessions WHERE role=?",(role,))
                audit("Change password",role)
            elif action=="add_field":
                register = request.form.get("register")
                name = request.form.get("name","").strip()
                existing = fields(register) + [(row["id"],row["name"]) for row in db().execute(
                    "SELECT id,name FROM fields WHERE register=? AND active=0",(register,))]
                equivalent = bill_field(name)
                if not name or len(name)>80 or BAD_TEXT.search(name) or any(
                    name.casefold()==n.strip().casefold() or (equivalent and bill_field(n)==equivalent)
                    for _,n in existing
                ):
                    abort(400,"Enter a new, unique field name of up to 80 characters.")
                cursor = db().execute("INSERT INTO fields(register,name) VALUES (?,?)",(register,name))
                audit("Add custom field",cursor.lastrowid,after={"register":register,"name":name})
            elif action in ("hide_field","restore_field"):
                item = request.form.get("field",type=int)
                field = db().execute("SELECT * FROM fields WHERE id=?",(item,)).fetchone()
                if not field:
                    abort(404)
                if action=="hide_field" and request.form.get("confirm")!="yes":
                    count = db().execute("SELECT count(*) FROM stock WHERE register=? AND json_type(data,?) IS NOT NULL",
                                         (field["register"],f"$.c{item}")).fetchone()[0]
                    return page("field_confirm","Review field change",field=field,count=count)
                active = int(action=="restore_field")
                db().execute("UPDATE fields SET active=? WHERE id=?",(active,item))
                audit("Change field visibility",item,dict(field),{**dict(field),"active":active})
            else:
                abort(400)
        return redirect(url_for("login" if action=="password" and role=="Master" else "admin"))
    return page("admin","Master settings",
                custom=db().execute("SELECT * FROM fields ORDER BY register,id").fetchall(),
                trash=db().execute("SELECT id,register,data FROM stock WHERE deleted=1 ORDER BY id DESC").fetchall())


@app.get("/audit")
@require("Master")
def history():
    start = max(0,request.args.get("offset",0,type=int))
    rows = db().execute("SELECT * FROM audit ORDER BY id DESC LIMIT 51 OFFSET ?",(start,)).fetchall()
    return page("audit","Change history",events=rows[:50],start=start,more=len(rows)>50)


@app.route("/import",methods=["GET","POST"])
@require("Master")
def import_view():
    session = g.session["id"]
    if request.method=="POST" and request.form.get("action")=="preview":
        upload = request.files.get("workbook")
        if not upload:
            abort(400,"Choose the workbook to inspect.")
        try:
            report = parse_workbook(upload.read())
            data = encode(report)
        except Exception as exc:
            app.logger.info("Workbook preview failed (%s)",type(exc).__name__)
            abort(400,str(exc) if type(exc) is ValueError else "The workbook could not be read.")
        with db():
            begin_mutation()
            db().execute("INSERT OR REPLACE INTO previews VALUES (?,?)",(session,data))
        return redirect(url_for("import_view"))
    if request.method=="POST":
        with db():
            begin_mutation()
            preview = db().execute("SELECT data FROM previews WHERE session=?",(session,)).fetchone()
            if not preview or request.form.get("action")!="confirm" or request.form.get("ack")!="yes":
                abort(409,"Review the preview and confirm the accepted rows.")
            report = json.loads(preview["data"])
            if report["hash"] != request.form.get("hash"):
                abort(409,"The preview changed. Review it again.")
            if db().execute("SELECT 1 FROM imports WHERE hash=?",(report["hash"],)).fetchone():
                abort(409,"This exact workbook was already imported.")
            if db().execute("SELECT 1 FROM imports").fetchone():
                abort(409,"The initial migration is already complete. A second workbook import requires reconciliation.")
            db().execute("INSERT INTO imports VALUES (?,?)",(report["hash"],encode({k:v for k,v in report.items() if k!="rows"})))
            for register,sheet,line,data in report["rows"]:
                cursor = db().execute("INSERT INTO stock(register,data,source_sheet,source_row,source_hash) VALUES (?,?,?,?,?)",
                                      (register,encode(data),sheet,line,report["hash"]))
                audit("Import entry",cursor.lastrowid,after=data)
            audit("Confirm workbook import",report["hash"],after={"accepted":len(report["rows"])})
            db().execute("DELETE FROM previews WHERE session=?",(session,))
        return redirect(url_for("import_view"))
    preview = db().execute("SELECT data FROM previews WHERE session=?",(session,)).fetchone()
    saved = db().execute("SELECT report FROM imports").fetchone()
    return page("import","Workbook migration",report=json.loads(preview["data"]) if preview else None,
                saved=json.loads(saved["report"]) if saved else None)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command",choices=("init","setup","serve","backup"))
    parser.add_argument("--port",type=int,default=8765)
    parser.add_argument("--output",type=Path)
    args = parser.parse_args()
    with app.app_context():
        if args.command!="backup":
            migrate()
        if args.command=="setup":
            passwords = {}
            for role in ROLES:
                password = getpass(f"{role} password: ")
                if password != getpass(f"Confirm {role} password: "):
                    parser.error(f"{role} passwords differ.")
                passwords[role] = password
            try:
                setup(passwords)
            except ValueError as exc:
                parser.error(str(exc))
        if args.command=="backup":
            if not args.output:
                parser.error("Supply --output with a new private backup filename.")
            source_path = Path(app.config["DB"]).resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(source_path, uri=True)) as source:
                with args.output.open("xb"):
                    pass
                with closing(sqlite3.connect(args.output)) as target:
                    source.backup(target)
            print(args.output)
    if args.command=="serve":
        from waitress import create_server
        proxy = {}
        if os.getenv("PH_LOCAL_PROXY") == "1":
            if not app.config["SECURE_COOKIE"]:
                parser.error("Set PH_SECURE_COOKIE=1 when enabling the HTTPS proxy.")
            proxy = {"trusted_proxy": "127.0.0.1", "trusted_proxy_count": 1,
                     "trusted_proxy_headers": "x-forwarded-for x-forwarded-proto"}
        server = create_server(app,host="127.0.0.1",port=args.port,**proxy)
        print(f"PH Steels is running at http://127.0.0.1:{server.effective_port}/", flush=True)
        print("Leave this window open. Press Ctrl+C to stop.", flush=True)
        server.run()


if __name__ == "__main__":
    main()
