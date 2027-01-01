from datetime import datetime
from io import BytesIO
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import Workbook, load_workbook
from werkzeug.security import generate_password_hash

from app import ROLES, SCHEMA, app, db, digest, fields, migrate, setup
from workbook import BILL_FIELDS, LAYOUT, bill_field, parse_workbook

PASSWORDS = {role: f"Disposable fixture {role} 2026" for role in ROLES}
REGISTER = "/register/PPGL%20STOCK"


def login(role, password=None):
    client = app.test_client()
    assert client.post("/login",data={"role":role,"password":password or PASSWORDS[role]}).status_code == 302
    return client


def post(client, url, **values):
    with app.app_context():
        token = client.get_cookie("ph_session").value
        session = db().execute("SELECT csrf FROM sessions WHERE id=?",(digest(token),)).fetchone()
    return client.post(url,data={"csrf":session["csrf"] if session else "expired",**values})


def run():
    os.environ["PH_DELETE_PASSWORD_HASH"] = generate_password_hash("6061")
    with TemporaryDirectory(ignore_cleanup_errors=True) as work:
        app.config.update(DB=str(Path(work)/"check.sqlite3"),TESTING=True)
        with app.app_context():
            db().executescript(SCHEMA)
            with db():
                db().execute("INSERT INTO fields(register,name) VALUES (?,?)", ("GL"," Sales Bill No. "))
                db().execute("INSERT INTO stock(id,register,data) VALUES (99,'GL',?)",
                             (json.dumps({"1":"legacy date","c1":"000/LEG-2"}),))
            migrate()
            snapshot = [tuple(row) for row in db().execute("SELECT * FROM fields ORDER BY id")]
            migrate()
            assert snapshot == [tuple(row) for row in db().execute("SELECT * FROM fields ORDER BY id")]
            for register, layout in LAYOUT.items():
                names = [name for _,name in fields(register)]
                expected = ["WEIGHT" if name == "WAIGHT" else name for name in layout[4]]
                if register == "GP COIL":
                    expected[5] = "Company"
                assert names[:len(layout[4])] == expected
                assert sorted(filter(None,map(bill_field,names))) == sorted(BILL_FIELDS)
            assert fields("GL")[10] == ("c1"," Sales Bill No. ")
            assert len(fields("GL")) == len(LAYOUT["GL"][4]) + len(BILL_FIELDS)
            assert json.loads(db().execute("SELECT data FROM stock WHERE id=99").fetchone()[0])["c1"] == "000/LEG-2"
            bill = {bill_field(name):key for key,name in fields("PPGL STOCK") if bill_field(name)}
            setup(PASSWORDS)
        number, day, price, client_name = (bill[heading] for heading in
            ("Sale Bill Number","Sale Bill Date","Sale Bill Price","Client Name"))
        master,view,create,edit = [login(role) for role in ROLES]
        remembered = app.test_client()
        signed_in = remembered.post("/login", data={"role":"View","password":PASSWORDS["View"],"remember":"1"})
        assert "Max-Age=2592000" in signed_in.headers["Set-Cookie"]
        assert view.get_cookie("ph_session").max_age is None
        assert post(remembered, "/logout").status_code == 302
        assert remembered.get_cookie("ph_session") is None
        order_url = REGISTER+"/column-order"
        assert post(edit, order_url).status_code == 403
        with app.app_context():
            keys = [key for key,_ in fields("PPGL STOCK")]
        assert post(master, order_url, column=["0", "0"]).status_code == 400
        order = ["3", "0"] + [key for key in keys if key not in {"3","0"}]
        assert post(master, order_url, column=order).status_code == 302
        header = view.get(REGISTER).data.split(b"<thead>", 1)[1]
        assert header.index(b"Sort QTY.") < header.index(b"Sort COIL NO.")
        assert post(master, order_url).status_code == 302

        assert b"Search all registers" in view.get("/").data
        assert b"New entry" not in view.get("/").data
        assert all(name.encode() in view.get("/").data for name in LAYOUT)
        assert view.get("/new?register=GL").status_code == 403
        assert create.get("/new?register=GL").location == "/register/GL/new"
        assert create.get("/new?register=invalid").status_code == 400
        for path, column in (("/register/E%20PACK%20RETURN", 2), ("/register/SLIT%20COIL", 3)):
            page = view.get(path+"/export").data
            assert b"WEIGHT" in page and b"WAIGHT" not in page
            result = view.get(path+f"/export?download=1&column={column}")
            assert load_workbook(BytesIO(result.data)).active["A4"].value == "WEIGHT"
        assert view.get(REGISTER).status_code == 200
        assert b"Stock summary" in view.get(REGISTER).data
        for register in LAYOUT:
            assert view.get(f"/register/{register}/summary").status_code == 200
        form = create.get(REGISTER+"/new").data
        assert b'type="date" name="v1"' in form and f'type="date" name="v{day}"'.encode() in form
        assert b"(INR, excl. GST)" in form
        legacy_form = edit.get("/register/GL/entry/99?edit=1").data
        assert b'Clear saved value' in legacy_form and b'Saved value legacy date' in legacy_form
        assert view.get(REGISTER+"/new").status_code == 403
        assert post(view,REGISTER+"/new",v0="forbidden").status_code == 403
        assert post(edit,REGISTER+"/new",v1="2026-02-30").status_code == 400
        assert b"valid date" in post(edit,REGISTER+"/new",**{f"v{day}":"2026-02-30"}).data
        assert b"decimal number" in post(edit,REGISTER+"/new",**{f"v{price}":"1e99"}).data
        assert view.get("/admin").status_code == view.get("/import").status_code == 403
        assert post(master,REGISTER+"/new",v0="00042",v1="2026-02-10",v2="0.5x1220",v3="2",v4="=2+3",v10="Graphite Gray",v15="NILL").status_code == 302
        assert post(master,REGISTER+"/new",v0="00043",v1="2026-12-01",v3="10",v4="=2+4",v10="Graphite",v15="nill").status_code == 302
        assert post(create,REGISTER+"/new",v0="00044",v1="2026-01-01",v3="1",v14="2026-01-02").status_code == 302
        summary = view.get(REGISTER+"/summary?status=unmarked").data
        assert b"Total quantity</dt><dd>1</dd>" in summary
        assert b"NILL \xc2\xb7 Completely sold out</dt><dd>0</dd>" in summary
        assert b"Graphite" not in summary and b"Show entire register" in summary
        summary = view.get(REGISTER+"/summary?status=unmarked&scope=full").data
        assert b"Total quantity</dt><dd>13</dd>" in summary
        assert b"NILL \xc2\xb7 Completely sold out</dt><dd>2</dd>" in summary
        assert all(colour in summary for colour in (b"Graphite Gray", b"Graphite", b"Unspecified"))
        colour_form = edit.get(REGISTER+"/new").data
        assert b'list="suggestions-10"' in colour_form
        assert b'list="suggestions-2"' in colour_form
        assert b'<option value="0.5x1220"></option>' in colour_form
        assert b'id="suggestions-0"' not in colour_form
        assert b'<option value="Graphite Gray"></option>' in colour_form
        assert b'<option value="Graphite"></option>' in colour_form
        assert b"NILL \xc2\xb7 Completely sold out</dt><dd>0</dd>" in view.get("/register/SLIT%20COIL/summary").data
        filtered_register = view.get(REGISTER+"?f10=Graphite&status=sold").data
        assert b"/summary?f10=Graphite&amp;status=sold" in filtered_register
        combined = view.get(REGISTER+"/summary?f10=%3DGraphite&status=sold&page=2").data
        assert b"Total quantity</dt><dd>10</dd>" in combined
        assert b'Field filters (1)' in combined and b'name="f10" value="=Graphite"' in combined
        assert b'value="sold" selected' in combined and b'Clear filters' in combined
        assert b'name="q" type="search" value=""' in combined
        assert b"Total quantity</dt><dd>2</dd>" in view.get(REGISTER+"/summary?q=00042&status=sold").data
        assert b"Matching entries</dt><dd>1</dd>" in view.get(REGISTER+"?q=00042&f3=2&status=sold").data
        assert b"Matching entries</dt><dd>1</dd>" in view.get(REGISTER+"?status=unmarked").data
        assert b"NILL" in view.get(REGISTER+"?status=sold").data
        assert b"Matching entries</dt><dd>2</dd>" in view.get(REGISTER+"?f10=+gRaPhItE+&status=sold").data
        exact = view.get(REGISTER+"?status=all&f10=%3DGraphite&f3=%3D10.00&column_order=3:desc").data
        assert b"Matching entries</dt><dd>1</dd>" in exact and b'aria-sort="descending"' in exact
        assert b"Matching entries</dt><dd>0</dd>" in view.get(REGISTER+"?q=00042+GRAPHITE").data
        assert b"Matching entries</dt><dd>1</dd>" in view.get(REGISTER+"?status=sold&q=00042+GRAPHITE").data
        assert b"Search COLOUR column" in view.get(REGISTER+"?f10=no-such-colour").data
        assert b"Matching entries</dt><dd>0</dd>" in view.get(REGISTER+"?f10=no-such-colour").data
        descending = view.get(REGISTER+"/export?download=1&column=0&column_order=3:desc&status=sold").data
        sold_export = load_workbook(BytesIO(descending)).active
        assert [r[0] for r in list(sold_export.values)[4:-1]] == ["00043","00042"]
        assert sold_export["A3"].value == "Yellow rows: NILL — completely sold out, nothing remaining"
        assert tuple(cell.value for cell in sold_export[sold_export.max_row]) == ("Total weight", 12)
        item = REGISTER+"/entry/100"
        assert post(create,item,v0="refused",version="1").status_code == 403
        assert post(view,item+"/delete",version="1").status_code == 403
        assert post(create,item+"/delete",version="1").status_code == 403
        assert view.get(item).status_code == 200
        assert post(edit,item,v3="3",version="1").status_code == 302
        assert post(edit,item,v3="9",version="1").status_code == 409
        assert post(edit,item+"/delete",version="1",delete_password="6061").status_code == 409
        assert post(edit,item+"/delete",version="2",delete_password="6061").status_code == 302
        assert view.get(item).status_code == 404
        assert view.get(item+"/history").status_code == 404
        assert b"0 matching entries" in view.get("/?q=00042").data
        assert post(edit,item+"/restore",version="3").status_code == 403
        assert post(master,item+"/restore",version="3").status_code == 302
        assert view.get(item).status_code == 200
        assert b"Coil history" in view.get(item).data
        assert b"1 matching entry" in view.get("/?q=00042").data
        assert b"000/LEG-2" in view.get("/?q=000%2FLEG-2").data
        events = view.get(item+"/history").data
        assert all(action in events for action in (b"Create", b"Edit", b"Delete", b"Restore"))
        assert b'<th scope="row">QTY.</th><td>2</td><td>3</td>' in events
        assert view.get("/register/GL/entry/100/history").status_code == 404
        for client in (master,view,create,edit):
            assert client.get(REGISTER+"/export").status_code == 200
        columns = "".join(f"&column={i}" for i in range(16))
        for scope,sort,expected in [("filtered","3",["00042","00043"]),("full","1",["00044","00042","00043"])]:
            response = view.get(REGISTER+f"/export?download=1&scope={scope}&status=sold&sort={sort}"+columns)
            assert response.status_code == 200
            sheet = load_workbook(BytesIO(response.data)).active
            assert list(next(sheet.values))[0] == "PH Steels | PPGL STOCK"
            assert tuple(cell.value for cell in sheet[4]) == LAYOUT["PPGL STOCK"][4]
            assert [sheet.cell(i,1).value for i in range(5,sheet.max_row)] == expected
            assert sheet.cell(sheet.max_row,1).value == "Total weight"
            assert sheet.cell(sheet.max_row,4).value == sum(
                cell.value for cell in list(sheet.columns)[3][4:-1] if isinstance(cell.value, (int, float))
            )
            row = 5 if scope=="filtered" else 6
            assert sheet.cell(row,1).number_format == "@"
            assert isinstance(sheet.cell(row,2).value,datetime) and sheet.cell(row,4).value == 3
            assert sheet.cell(row,5).value == "=2+3" and sheet.cell(row,5).data_type == "s"
            assert sheet.cell(row,4).fill.fgColor.rgb.endswith("FFF1A8")
            assert sheet.freeze_panes == "A5" and sheet.auto_filter.ref.startswith("A4:P")
        assert post(master,"/admin",action="add_field",register="PPGL STOCK",name="Fixture note").status_code == 302
        with app.app_context():
            note = dict((name,key) for key,name in fields("PPGL STOCK"))["Fixture note"]
        assert post(edit,item,version="4",**{f"v{note}":"Retained"}).status_code == 302
        assert b"1 entries" in post(master,"/admin",action="hide_field",field=note[1:]).data
        assert post(master,"/admin",action="hide_field",field=note[1:],confirm="yes").status_code == 302
        assert b"Retained" not in view.get(item).data
        assert post(master,"/admin",action="restore_field",field=note[1:]).status_code == 302
        assert b"Retained" in view.get(item).data
        assert b"Open entry without coil number" in view.get("/register/GL").data
        assert post(edit,"/register/GL/entry/99",version="1",v1="",vc1="000/LEG-3").status_code == 302
        assert post(master,"/admin",action="add_field",register="GL",name="Sale Invoice Number").status_code == 400
        blank = post(create,REGISTER+"/new")
        assert blank.status_code == 302 and view.get(blank.location).status_code == 200
        assert post(edit,blank.location,version="1",**{f"v{client_name}":"Fixture buyer"}).status_code == 302
        assert post(create,REGISTER+"/new",**{f"v{number}":"000/AB-9",f"v{day}":"2026-02-01",f"v{price}":"0.00",
                                               f"v{client_name}":"Fixture buyer"}).status_code == 302
        assert post(create,REGISTER+"/new",**{f"v{number}":"000/AB-10",f"v{day}":"2026-01-01",f"v{price}":"10.25",
                                               f"v{client_name}":"Fixture buyer"}).status_code == 302
        assert post(create,REGISTER+"/new",**{f"v{number}":"000/AB-11",f"v{price}":"123456789012345.6789",
                                               f"v{client_name}":"Fixture buyer"}).status_code == 302
        assert b"Matching entries</dt><dd>1</dd>" in view.get(REGISTER+f"?q=000/AB-9&f{client_name}=buyer&f{price}=0.00").data
        download = view.get(REGISTER+f"/export?download=1&q=Fixture+buyer&sort={price}&direction=desc"
                            f"&column={number}&column={day}&column={price}")
        bill_sheet = load_workbook(BytesIO(download.data)).active
        assert tuple(cell.value for cell in bill_sheet[4]) == BILL_FIELDS[1:4]
        assert [bill_sheet.cell(i,1).value for i in range(5,9)] == ["000/AB-11","000/AB-10","000/AB-9",None]
        assert [bill_sheet.cell(i,3).value for i in range(5,9)] == ["123456789012345.6789",10.25,0,None]
        assert bill_sheet["A7"].number_format == "@" and bill_sheet["C7"].number_format == "0.00"
        assert bill_sheet["B7"].value == datetime(2026,2,1)
        ordered = view.get(REGISTER+f"/export?download=1&q=Fixture+buyer&sort={day}&column={number}")
        assert [r[0] for r in list(load_workbook(BytesIO(ordered.data)).active.values)[4:8]] == ["000/AB-10","000/AB-9",None,"000/AB-11"]
        assert post(master,"/admin",action="password",role="View",password="Replaced test credential").status_code == 302
        assert view.get(REGISTER).status_code == 302
        assert view.post("/login",data={"role":"View","password":PASSWORDS["View"]}).status_code == 401
        view = login("View","Replaced test credential")
        assert post(view,"/logout").status_code == 302 and view.get(REGISTER).status_code == 302
        with app.app_context():
            assert {r["role"] for r in db().execute("SELECT role FROM audit")} == {"Master","Edit","Create"}
        original = Path("_COIL STOCK_ PH STEEL IND.xlsx")
        raw = original.read_bytes()
        report = parse_workbook(raw)
        assert len(report["rows"]) == 2136 and sum(sheet.get("sold",0) for sheet in report["sheets"]) == 1728
        assert sum(sheet.get("held",0) for sheet in report["sheets"]) == 61
        fixture = Workbook()
        fixture.remove(fixture.active)
        for register,(header,_,_,_,names) in LAYOUT.items():
            sheet = fixture.create_sheet(register)
            for i,name in enumerate(names,1):
                sheet.cell(header,i,name)
        fixture["GL"]["C4"] = "0.45x1000"
        fixture["GL"]["D4"] = 2.5
        fixture["GL"]["D5"] = " "
        fixture["GL"]["D6"] = 1.25
        spreadsheet = BytesIO()
        fixture.save(spreadsheet)
        assert parse_workbook(spreadsheet.getvalue())["rows"] == [
            ("GL","GL",4,{"2":"0.45x1000","3":2.5}), ("GL","GL",6,{"3":1.25})
        ]
        for sheet in report["sheets"]:
            if "headers" in sheet:
                assert tuple(sheet["headers"]) == LAYOUT[sheet["name"]][4]
        assert post(master,"/import",action="preview",workbook=(BytesIO(raw),"original.xlsx")).status_code == 302
        result = master.get("/import")
        assert result.status_code == 200 and b"Accepted rows (2136)" in result.data
        with app.app_context():
            assert db().execute("SELECT count(*) FROM stock WHERE source_row IS NOT NULL").fetchone()[0] == 0
        payload = dict(action="confirm",ack="yes",hash=report["hash"])
        assert post(master,"/import",action="confirm",hash=report["hash"]).status_code == 409
        assert post(master,"/import",**payload).status_code == 302
        assert post(master,"/import",action="preview",workbook=(BytesIO(raw),"repeat.xlsx")).status_code == 302
        assert post(master,"/import",**payload).status_code == 409
        with app.app_context():
            assert db().execute("SELECT count(*) FROM stock WHERE source_row IS NOT NULL").fetchone()[0] == 2136
        warning = post(create, REGISTER+"/new", v0=" 00043 ", v3="250")
        assert warning.status_code == 409
        assert b"Coil number already exists" in warning.data
        assert b"Open coil 00043 (entry 101)" in warning.data and b"edit=1" not in warning.data
        assert b'value="250"' in warning.data
        assert b"Matching entries</dt><dd>1</dd>" in create.get(REGISTER+"?status=all&f0=%3D00043").data
        edit_warning = post(edit, REGISTER+"/entry/102", version="1", v0="00043")
        assert edit_warning.status_code == 409 and b"edit=1" in edit_warning.data
        confirm = re.search(rb'name="confirm_duplicate" value="([a-f0-9]+)"', warning.data)[1].decode()
        assert post(create, REGISTER+"/new", v0="00043", v3="250", confirm_duplicate=confirm).status_code == 302
        assert b"Matching entries</dt><dd>2</dd>" in create.get(REGISTER+"?status=all&f0=%3D00043").data
        assert create.get("/find-stock?register=INVALID").status_code == 400
        assert post(create,REGISTER+"/new",v0="ORDER-FIT",v2=".50x1220",v3="5",v10="Blue").status_code == 302
        assert post(create,REGISTER+"/new",v0="ORDER-ALT",v2=".51×1225",v3="6",v10="Graphite").status_code == 302
        assert post(master,REGISTER+"/new",v0="ORDER-NILL",v2=".50x1220",v3="5",v10="Blue",v15="NILL").status_code == 302
        order = "/find-stock?register=PPGL%20STOCK&thickness=0.5&width=1220&quantity=5&colour=blue"
        exact = create.get(order).data
        assert b"Exact matches (1)" in exact and b"ORDER-FIT" in exact
        assert b"ORDER-ALT" not in exact and b"ORDER-NILL" not in exact
        alternate = create.get(order+"&thickness_tolerance=0.01&width_tolerance=5&alternate_colours=Graphite").data
        assert b"Acceptable substitutes (1)" in alternate and b"ORDER-ALT" in alternate
        assert b"ORDER-FIT" not in create.get(order.replace("quantity=5","quantity=6")).data
        held_entry = post(edit,REGISTER+"/new",v0="HOLD-FIXTURE",v3="5").location
        hold = held_entry+"/hold"
        assert create.get(hold).status_code == 403
        assert create.get(REGISTER+"?q=HOLD-FIXTURE").status_code == 200
        assert post(edit,hold,version="1",action="hold",customer="Fixture Customer",quantity="6").status_code == 400
        assert post(edit,hold,version="1",action="hold",customer="Fixture Customer",quantity="2").status_code == 302
        assert b'class="held"' in edit.get(REGISTER+"?q=HOLD-FIXTURE").data
        header = edit.get(REGISTER).data.split(b"<thead>", 1)[1].split(b"</thead>", 1)[0]
        ordered = (b"Sort COIL NO.", b"Sort IN DATE", b"Sort Purchase Bill Number", b"Sort Purchase Bill Date",
                   b"Sort Purchase Bill Price", b"Sort SIZE", b"Sort NILL DATE/", b"Sort Client Name",
                   b"Sort Sale Bill Number", b"Sort Sale Bill Date", b"Sort Sale Bill Price")
        assert [header.index(label) for label in ordered] == sorted(header.index(label) for label in ordered)
        for register, prior, following in (("GL", b"Sort DATE", b"Sort SIZE"),
                                            ("SLIT COIL", b"Sort GSM", b"Sort Sale Bill Date")):
            header = edit.get(f"/register/{register}").data.split(b"<thead>", 1)[1].split(b"</thead>", 1)[0]
            assert header.index(prior) < header.index(b"Sort Purchase Bill Number") < header.index(following)
        assert post(edit,hold,version="1",action="complete").status_code == 409
        assert post(edit,held_entry,version="2",v3="1").status_code == 409
        assert post(edit,hold,version="2",action="cancel").status_code == 302
        assert b"<dd>5</dd>" in edit.get(held_entry).data
        assert post(edit,hold,version="3",action="hold",customer="Fixture Customer",quantity="2").status_code == 302
        assert post(edit,hold,version="4",action="complete").status_code == 302
        assert b"<dd>3</dd>" in edit.get(held_entry).data
        assert post(edit,hold,version="5",action="hold",customer="Fixture Customer",quantity="3").status_code == 302
        assert post(edit,hold,version="6",action="complete").status_code == 302
        assert b"awaiting Master approval" in edit.get(held_entry).data
        assert edit.get("/nill/approvals").status_code == 403
        assert post(edit,held_entry+"/nill",version="6",action="approve").status_code == 403
        queue = master.get("/nill/approvals").data
        token = re.search(rb'name="requested_at" value="([^"]+)"', queue)[1].decode()
        assert post(master,held_entry+"/nill",version="6",requested_at=token,action="approve").status_code == 302
        assert b"NILL \xe2\x80\x94 Sold out" in edit.get(held_entry).data
        pending_entry = post(edit, REGISTER+"/new", v0="NILL-FIXTURE", v3="7").location
        nill = pending_entry+"/nill"
        assert post(edit, nill, version="1", action="request").status_code == 400
        assert post(edit, nill, version="1", action="request", units_removed="7").status_code == 302
        filtered = REGISTER+"?q=NILL-FIXTURE"
        table = edit.get(filtered).data
        assert b'class="pending-nill"' in table and b"NILL pending" in table
        assert b"Matching entries</dt><dd>1</dd>" in table and b"<dd>7</dd>" in table
        with app.app_context(), db():
            db().execute("INSERT INTO deletion_requests VALUES (?,?,?,?)",
                         (int(pending_entry.rsplit("/",1)[1]), 1, "Create", "2026-12-01T00:00:00+00:00"))
        table = edit.get(filtered).data
        assert b'class="pending-delete"' in table and b"Deletion pending" in table and b"NILL pending" in table
        queue = master.get("/approvals").data
        deletion_token = re.search(rb'name="requested_at" value="([^"]+)"', queue)[1].decode()
        assert b"Approve deletion" in queue and b"Approve NILL" in queue
        assert b"Approvals, 2 pending" in queue
        assert queue.count(b'<th scope="col">Requested at</th>') == 2
        assert len(re.findall(rb'<time datetime="[^"]+\+05:30">[^<]+ IST</time>', queue)) == 2
        assert post(master, pending_entry+"/reject-delete", requested_at=deletion_token).status_code == 302
        assert b'class="pending-nill"' in edit.get(filtered).data
        assert b"Approvals, 1 pending" in master.get(filtered).data
        assert b"approval-count" not in edit.get(filtered).data
        queue = master.get("/nill/approvals").data
        token = re.search(rb'name="requested_at" value="([^"]+)"', queue)[1].decode()
        assert post(edit, pending_entry, version="1", v3="8").status_code == 302
        approval = dict(version="1", requested_at=token, action="approve", remarks="Verified against dispatch")
        assert post(master, nill, reviewed_version="1", **approval).status_code == 409
        assert b"Approve NILL on current entry" in master.get("/nill/approvals").data
        assert post(master, nill, reviewed_version="2", **approval).status_code == 302
        assert b"Matching entries</dt><dd>0</dd>" in edit.get(filtered).data
        archive = edit.get(filtered+"&status=sold").data
        assert b"Matching entries</dt><dd>1</dd>" in archive and b"<dd>8</dd>" in archive
        assert b"NILL pending" not in archive
        archive = edit.get(REGISTER+"?status=sold").data
        assert archive.index(b"NILL-FIXTURE") < archive.index(b"HOLD-FIXTURE")
        assert archive.count(b"NILL approved at") > 1
        assert re.search(rb'<time datetime="[^"]+\+05:30">\d{2} \w{3} \d{4}, \d{2}:\d{2}:\d{2} IST</time>', archive)
        assert b"Not recorded" in archive
        assert b"NILL approved at" not in edit.get(REGISTER).data
        history = edit.get(pending_entry+"/history").data
        assert b"Approve NILL" in history and b"Verified against dispatch" in history and b"Quantity removed" in history
        denied = post(edit, REGISTER+"/new", v0="NILL-DENIED", v3="5").location
        assert post(edit, denied+"/nill", version="1", action="request", units_removed="2").status_code == 302
        token = re.search(rb'name="requested_at" value="([^"]+)"', master.get("/approvals").data)[1].decode()
        assert post(master, denied+"/nill", version="1", requested_at=token, action="reject", remarks="Recount required").status_code == 302
        assert b"Recount required" in edit.get(denied+"/history").data
        assert b"NILL pending" not in edit.get(REGISTER+"?q=NILL-DENIED").data
        slit = post(edit,"/register/SLIT%20COIL/new",v0="SLIT-HOLD-FIXTURE",v3="1").location
        assert post(edit,slit+"/hold",version="1",action="hold",customer="Fixture Customer",quantity="1").status_code == 302
        assert post(master,slit+"/hold",version="2",action="complete").status_code == 302
        assert b"NILL \xe2\x80\x94 Sold out" in edit.get(slit).data
        rate_client = app.test_client()
        for _ in range(10):
            assert rate_client.post("/login",data={"role":"View","password":"bad fixture password"},
                                    environ_overrides={"REMOTE_ADDR":"192.0.2.3"}).status_code == 401
        assert rate_client.post("/login",data={"role":"View","password":"Replaced test credential"},
                                environ_overrides={"REMOTE_ADDR":"192.0.2.3"}).status_code == 429
        assert original.read_bytes() == raw
    print("PH Steels verification passed")


if __name__ == "__main__":
    run()
