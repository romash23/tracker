"""Real Flask/Playwright employee XLSX import acceptance; no import/DOM mocks.
Run with TRACKER_WORKSPACE, optionally TRACKER_TEST_SOURCE_DB/TRACKER_TEST_OUTPUT.
Artifacts default to output/v204/ui. Only the disposable live_app DB is written.
"""
import os
os.environ["OPENBLAS_NUM_THREADS"] = "1"
import asyncio
import contextlib
import hashlib
import io
import json
import logging
import re
import shutil
import sqlite3
import sys
import threading
import traceback
from pathlib import Path

CORE = Path(os.environ.get("STAGE_CORE", str(Path(__file__).resolve().parents[1])))
W = Path(os.environ["TRACKER_WORKSPACE"]).resolve()
sys.path.insert(0, str(W / "output/pylib"))
OUT = Path(os.environ.get("TRACKER_TEST_OUTPUT", str(W / "output/v204/ui"))).resolve()
OUT.mkdir(parents=True, exist_ok=True)
C = OUT / "live_app"
if C == CORE.resolve() or CORE.resolve().is_relative_to(C):
    raise RuntimeError("Unsafe disposable application destination")
shutil.rmtree(C, ignore_errors=True)
shutil.copytree(CORE, C, ignore=shutil.ignore_patterns("__pycache__", "*.db", "*.db-*", ".env", ".env.*"))
SOURCE = Path(os.environ.get("TRACKER_TEST_SOURCE_DB", str(W / "output/p7g/probe/task_tracker.db"))).resolve()
sha = hashlib.sha256(SOURCE.read_bytes()).hexdigest() if SOURCE.exists() else None
if sha:
    with sqlite3.connect(f"file:{SOURCE}?mode=ro", uri=True) as src, sqlite3.connect(C / "task_tracker.db") as dst:
        src.backup(dst)
os.chdir(C)
sys.path.insert(0, str(C))
logging.disable(logging.CRITICAL)
with contextlib.redirect_stdout(io.StringIO()):
    from app import create_app
    app = create_app()
db = app.config["DB"]
from auth import hash_kody
from openpyxl import Workbook
from playwright.async_api import async_playwright
from werkzeug.serving import make_server

# Seed real users; authentication goes through the existing login form.
for username, role in (("ei_sa", "superadmin"), ("ei_guest", "guest")):
    db.user_create(username, hash_kody("test-only"), role, "EI " + role, "")
if not db.query("SELECT id FROM departments"):
    db.upsert_department("ei_bank", "Приемочный банк", "#123456")
# Pick an unambiguous existing bank name from the actual disposable DB.
deps = db.query("SELECT * FROM departments ORDER BY id")
def norm(s):
    return " ".join(str(s or "").split()).casefold()
bank = next((d for d in deps if d.get("name") and sum(
    any(norm(v.get(k)) == norm(d["name"]) for k in ("name", "full_name", "short_name"))
    for v in deps) == 1), None)
if bank is None:
    raise RuntimeError("No unambiguous department in fixture")
BANK = bank["name"]
API = "/api/tracker/employees/import"
server = make_server("127.0.0.1", 0, app, threaded=True)
threading.Thread(target=server.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:" + str(server.server_port)
report = {"checks": {}, "screenshots": [], "pageerrors": [], "console": [],
          "responses": [], "dialogs": [], "geometry": {}, "source_sha256": sha, "bank": bank}

def ck(key, ok, info=None):
    report["checks"][key] = {"ok": bool(ok), "info": info}
    if not ok:
        print("FAIL", key, str(info)[:500], flush=True)

def snapshot():
    with sqlite3.connect(C / "task_tracker.db") as conn:
        return "\n".join(conn.iterdump())

def employee(name):
    return db.query_one("SELECT * FROM employees WHERE name=? AND department_id=?", (name, bank["id"]))

def book(name, rows):
    wb = Workbook()
    ws = wb.active
    ws.title = "Лист1"
    ws.append(["Лишний столбец", "Должность", "ФИО", "ТБ", "Отдел"])
    for fio, role, direction in rows:
        ws.append(["irrelevant", role, fio, BANK, direction])
    ws = wb.create_sheet("Игнорировать")
    ws.append(["ТБ", "Отдел", "ФИО", "Должность"])
    ws.append(["UNKNOWN", "UNKNOWN", "Не импортировать EI", "x"])
    path = OUT / (name + ".xlsx")
    wb.save(path)
    wb.close()
    return path

async def ready(pg):
    await pg.wait_for_load_state("networkidle")
    await pg.evaluate("document.fonts.ready")
    await pg.wait_for_function("!document.querySelector('#globalLoader.active')")

async def shot(pg, name):
    await ready(pg)
    await pg.evaluate("window.scrollTo(0, 0)")
    path = OUT / (name + ".png")
    await pg.screenshot(path=str(path))
    report["screenshots"].append(str(path))

async def open_dicts(browser, user, skin, theme, width=1440):
    pg = await browser.new_page(viewport={"width": width, "height": 900})
    pg.set_default_timeout(15000)
    pg.on("pageerror", lambda e: report["pageerrors"].append(str(e)))
    pg.on("console", lambda m: report["console"].append({"type": m.type, "text": m.text, "location": m.location}) if m.type in ("error", "warning") else None)
    pg.on("response", lambda r: report["responses"].append({"url": r.url, "status": r.status, "method": r.request.method}))
    await pg.add_init_script("""localStorage.setItem('reestr_ui_skin', %s);
        localStorage.setItem('reestr_tracker_theme', %s);
        localStorage.setItem('map.help.hide','1'); localStorage.setItem('dash.help.hide','1');""" % (json.dumps(skin), json.dumps(theme)))
    await pg.goto(BASE + "/login")
    if await pg.locator('select[name="username"]').count():
        await pg.locator('select[name="username"]').select_option(user)
    else:
        await pg.locator('input[name="username"]').fill(user)
    if user != "ei_guest":
        await pg.locator('input[name="kody"]').fill("test-only")
    await pg.locator('button[type="submit"]').click()
    await pg.wait_for_url(lambda u: "/login" not in u)
    await pg.goto(BASE + "/?tab=dicts", wait_until="networkidle")
    await pg.wait_for_selector("#panel-dicts.active")
    await ready(pg)
    return pg

async def upload(pg, path, key, accept=True, status=200, counts=None):
    start = len(report["responses"])
    dialogs = []
    async def answer(d):
        dialogs.append({"type": d.type, "message": d.message})
        report["dialogs"].append({"scenario": key, "type": d.type, "message": d.message})
        if accept:
            await d.accept()
        else:
            await d.dismiss()
    pg.on("dialog", answer)
    try:
        async with pg.expect_file_chooser() as picker:
            await pg.locator("#importEmployeesBtn").click()
        chooser = await picker.value
        ck(key + "_native_picker", await chooser.element.get_attribute("id") == "employeeImportFile")
        if accept:
            async with pg.expect_response(lambda r: r.url.endswith(API) and r.request.method == "POST") as pending:
                await chooser.set_files(str(path))
            response = await pending.value
            payload = await response.json()
            ck(key + "_http", response.status == status, payload)
            if counts is not None:
                ck(key + "_counts", payload == dict(success=True, **counts), payload)
                # Real loadState must fetch again and repaint the employee dictionary.
                await pg.wait_for_function("""() => !document.querySelector('#globalLoader.active')""")
                await ready(pg)
                fresh = report["responses"][start:]
                post_at = next((i for i, r in enumerate(fresh) if r["url"].endswith(API)), -1)
                ck(key + "_loadState", any("/api/tracker/state" in r["url"] and r["status"] == 200 for r in fresh[post_at+1:]), fresh)
                text = await pg.locator("#employeeImportStatus").inner_text()
                patterns = {"created": r"(?:создан\w*|добавлен\w*|created)", "updated": r"(?:обновлен\w*|обновлён\w*|updated)", "unchanged": r"(?:без изменений|не изменен\w*|не изменён\w*|unchanged)"}
                ck(key + "_visible_status", await pg.locator("#employeeImportStatus").is_visible() and all(
                    re.search(patterns[k] + r"\s*[:—–-]?\s*" + str(v) + r"(?!\d)", text, re.I) for k, v in counts.items()), text)
            else:
                await pg.wait_for_function("""error => document.querySelector('#employeeImportStatus').textContent.includes(error)""", arg=payload["error"])
                text = await pg.locator("#employeeImportStatus").inner_text()
                ck(key + "_error_status", await pg.locator("#employeeImportStatus").is_visible() and "Строка 3" in text and "отдел" in text.lower(), text)
        else:
            await chooser.set_files(str(path))
            await pg.wait_for_timeout(600)
            await ready(pg)
            ck(key + "_no_post", not any(r["method"] == "POST" and r["url"].endswith(API) for r in report["responses"][start:]))
        ck(key + "_native_confirm", len(dialogs) == 1 and dialogs[0]["type"] == "confirm", dialogs)
    finally:
        pg.remove_listener("dialog", answer)

GEOMETRY = """() => {
 const b=document.querySelector('#importEmployeesBtn'), a=document.querySelector('#addEmployeeBtn');
 const h=b.closest('.dict-section-head'), t=h.querySelector('.dict-section-title');
 const rect=e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height,right:r.right,bottom:r.bottom}};
 const elems=[...h.children].filter(e=>e.getBoundingClientRect().width&&e.getBoundingClientRect().height);
 const overlap=(p,q)=>p.x<q.right-1&&q.x<p.right-1&&p.y<q.bottom-1&&q.y<p.bottom-1;
 return {button:rect(b),add:rect(a),title:rect(t),head:rect(h),overlap:elems.some((e,i)=>elems.slice(i+1).some(f=>overlap(rect(e),rect(f)))),
 sameParent:b.parentElement===a.parentElement,overflow:document.documentElement.scrollWidth>innerWidth+1,
 hiddenInput:!document.querySelector('#employeeImportFile').getBoundingClientRect().width};
}"""

async def main():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(args=["--no-sandbox"])
        try:
            for skin, theme in (("classic", "light"), ("new", "dark")):
                key = skin + "_" + theme
                fio = "EI Приемка " + key
                retail = "EI Розница " + key
                pg = await open_dicts(browser, "ei_sa", skin, theme)
                try:
                    await pg.wait_for_selector("#importEmployeesBtn")
                    g = await pg.evaluate(GEOMETRY)
                    report["geometry"][key] = g
                    ck(key + "_heading_geometry", g["sameParent"] and not g["overlap"] and g["hiddenInput"] and abs(g["button"]["y"]-g["title"]["y"]) < 30 and g["button"]["w"] > 0, g)
                    initial = book(key + "_new", [(fio, "Аудитор", "ОАКБ"), (retail, "Специалист", "ОАРБ")])
                    users = db.query("SELECT * FROM users ORDER BY id")
                    await upload(pg, initial, key + "_new", counts=dict(created=2, updated=0, unchanged=0))
                    e = employee(fio)
                    r = employee(retail)
                    ck(key + "_new_db", e and r and (e["dir_corp"], e["dir_retail"]) == (1, 0) and (r["dir_corp"], r["dir_retail"]) == (0, 1) and e["role"] == "Аудитор", [e, r])
                    ck(key + "_ui_refresh", await pg.locator('#employeesList .dict-item[data-id="%s"]' % e["id"]).count() == 1)
                    ck(key + "_no_users_or_extra_sheet", users == db.query("SELECT * FROM users ORDER BY id") and not db.query("SELECT id FROM employees WHERE name='Не импортировать EI'"))
                    before = snapshot()
                    await upload(pg, initial, key + "_repeat", counts=dict(created=0, updated=0, unchanged=2))
                    ck(key + "_repeat_no_writes", before == snapshot())
                    db.exec("UPDATE employees SET color='#abcdef',hired_date='2020-01-02',fired_date='2025-03-04',fired=1 WHERE id=?", (e["id"],))
                    original = employee(fio)
                    update = book(key + "_update", [(fio, "Старший аудитор", "ОАРБ")])
                    await upload(pg, update, key + "_update", counts=dict(created=0, updated=1, unchanged=0))
                    ck(key + "_preserve_id_dates_color", employee(fio) == dict(original, role="Старший аудитор", dir_corp=0, dir_retail=1), employee(fio))
                    ck(key + "_updated_ui", "Старший аудитор" in await pg.locator('#employeesList .dict-item[data-id="%s"]' % e["id"]).inner_text())
                    invalid = book(key + "_invalid", [("EI Не записывать " + key, "Аудитор", "ОАКБ"), (fio, "Недопустимое изменение", "UNKNOWN")])
                    before = snapshot()
                    await upload(pg, invalid, key + "_invalid", status=400)
                    ck(key + "_atomic_no_partial_db", before == snapshot())
                    await shot(pg, "employees_error_" + key + "_1440")
                    cancel = book(key + "_cancel", [("EI Отмена " + key, "Аудитор", "ОАКБ")])
                    before = snapshot()
                    await upload(pg, cancel, key + "_cancel", accept=False)
                    ck(key + "_cancel_no_writes", before == snapshot())
                    await upload(pg, update, key + "_final_repeat", counts=dict(created=0, updated=0, unchanged=1))
                    await shot(pg, "employees_success_" + key + "_1440")
                finally:
                    await pg.close()
            pg = await open_dicts(browser, "ei_guest", "classic", "light")
            try:
                ck("guest_button_absent", await pg.locator("#importEmployeesBtn").count() == 0)
                await shot(pg, "employees_guest_1440")
            finally:
                await pg.close()
            pg = await open_dicts(browser, "ei_sa", "new", "dark", 390)
            try:
                g = await pg.evaluate(GEOMETRY)
                report["geometry"]["mobile_390"] = g
                ck("mobile_no_overflow_overlap", not g["overflow"] and not g["overlap"] and g["button"]["right"] <= 391, g)
                await shot(pg, "employees_new_dark_390")
            finally:
                await pg.close()
        finally:
            await browser.close()

try:
    asyncio.run(main())
except Exception:
    report["crash"] = traceback.format_exc()
    ck("stand_completed", False, report["crash"])
finally:
    server.shutdown()
bad = [r for r in report["responses"] if r["status"] >= 400 and not (r["status"] == 400 and r["url"].endswith(API))]
# Chromium emits a network console error for the intentionally rejected import.
unexpected = [m for m in report["console"] if not (m["type"] == "error" and
    m["text"] == "Failed to load resource: the server responded with a status of 400 (BAD REQUEST)" and m["location"].get("url", "").endswith(API))]
ck("no_unexpected_browser_errors", not report["pageerrors"] and not unexpected and not bad,
   {"pageerrors": report["pageerrors"], "console": unexpected, "responses": bad})
ck("source_db_unchanged", sha is None or hashlib.sha256(SOURCE.read_bytes()).hexdigest() == sha)
report["fail"] = [k for k, v in report["checks"].items() if not v["ok"]]
(OUT / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
print("CHECKS", len(report["checks"]), "FAIL", report["fail"], flush=True)
sys.exit(1 if report["fail"] else 0)
