import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'
import sys, shutil, threading, asyncio, json, logging, io, contextlib, hashlib, sqlite3
from pathlib import Path
from datetime import date, timedelta
CORE = Path(__file__).resolve().parents[1]
W = Path(os.environ.get('TRACKER_WORKSPACE', str(CORE.parents[1]))).resolve()
sys.path[:0] = [str(W/'output/test_vendor'), str(W/'output/pylib')]
OUT = W/'output/patch_dec17/no_pencil'
OUT.mkdir(parents=True, exist_ok=True)
C = OUT/'live_app'
shutil.rmtree(C, ignore_errors=True)
shutil.copytree(CORE, C, ignore=shutil.ignore_patterns('__pycache__', '*.db', '*.db-*', '.plugins_state.json'))
SOURCE = Path(os.environ.get('TRACKER_TEST_SOURCE_DB', str(CORE.parents[1] / 'patch_dec16/input/task_tracker_new.db'))).expanduser().resolve()
source = SOURCE
if not source.is_file():
    message = f'Optional source database unavailable: {source}; set TRACKER_TEST_SOURCE_DB to run live browser regression'
    (OUT/'report.json').write_text(json.dumps({'status':'skipped', 'reason':message}, ensure_ascii=False, indent=2))
    print('SKIP:', message, flush=True)
    raise SystemExit(0)
initial = hashlib.sha256(source.read_bytes()).hexdigest()
with sqlite3.connect(f'file:{source}?mode=ro', uri=True) as src, sqlite3.connect(C/'task_tracker.db') as dst:
    src.backup(dst)
os.chdir(C)
sys.path.insert(0, str(C))
logging.disable(logging.CRITICAL)
with contextlib.redirect_stdout(io.StringIO()):
    from app import create_app
    app = create_app()
db = app.config['DB']
u = db.query_one("SELECT id FROM users WHERE role='admin' LIMIT 1")
@app.route('/__test_login')
def login():
    from flask import session
    session['uid'] = u['id']
    return 'ok'
from werkzeug.serving import make_server
srv = make_server('127.0.0.1', 0, app, threaded=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
B = 'http://127.0.0.1:' + str(srv.server_port)
from playwright.async_api import async_playwright
res = {'checks': {}, 'screenshots': [], 'errors': [], 'source_sha256': initial}
def ck(k, v, info=None):
    res['checks'][k] = {'ok':bool(v), 'info':info}
    if not v: print('FAIL', k, str(info)[:250], flush=True)

"""Регрессия «⚖ Нагрузка ТБ» по «Карте проверок» на копии реальной БД (Chromium):
  * столбца «Загрузка ТБ» нет; по кнопке — ✎ + 11 банков с баллами map_scores_json, без Σ;
  * Excel-ввод: клик выделяет, цифра начинает ввод, Enter сохраняет и идёт вниз, стрелки/Tab двигают выделение,
    Delete очищает, двойной щелчок + Escape — отмена; значения пишутся в БД и сразу меняют окно итогов;
  * окно «📊 Текущая нагрузка» = audit_map_import.map_load (балл × коэффициент «Статуса АП»);
  * ровно 11 банков без отдельного столбца карандаша; темы light/dark, ширина 1440/390, консоль чистая."""
import audit_map_import as amap
def abbr_ids():
    return {b['abbr']: b['id'] for b in amap.map_load(db)['banks']}
def score(tid, ab):
    r = db.query_one('SELECT map_scores_json FROM tasks WHERE id=?', (tid,))
    return amap.scores_of(r['map_scores_json']).get(ab)
def fmt(v):
    return ('%g' % round(v, 2)).replace('.', ',')
async def ready(page):
    await page.wait_for_load_state('networkidle')
    await page.wait_for_function("""() => {
        const l = document.getElementById('globalLoader');
        return !(l && l.classList.contains('active')) && (typeof _reqCount === 'undefined' || _reqCount === 0);
    }""", timeout=20000)
    await page.evaluate("() => document.fonts.ready")
    await page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
PG = {}
async def shot(name):
    page = PG['pg']
    await ready(page)
    await page.evaluate("()=>{const n=document.getElementById('trackerNotif'); if(n) n.classList.remove('show');}")
    path = OUT/(name+'.png')
    await page.screenshot(path=str(path), full_page=False)
    res['screenshots'].append(str(path.relative_to(W)))
async def main():
    async with async_playwright() as pw:
        br = await pw.chromium.launch(headless=True, args=['--no-sandbox'])
        ctx = await br.new_context(viewport={'width':1440,'height':1000})
        pg = await ctx.new_page(); PG['pg'] = pg
        pg.on('pageerror', lambda e: res['errors'].append(str(e)))
        pg.on('console', lambda m: res['errors'].append(m.text) if m.type == 'error' else None)
        await pg.goto(B+'/__test_login')
        await pg.goto(B+'/', wait_until='networkidle')
        await pg.wait_for_selector('#kpLoadBtn', state='attached', timeout=20000)
        if not await pg.locator('#kpLoadBtn').is_visible():
            await pg.locator('[data-tab="tasks"]').first.click()
        await pg.evaluate("()=>{ if (typeof kp!=='undefined' && kp.load) document.getElementById('kpLoadBtn').click(); }")
        heads = await pg.locator('.kp-table thead th').evaluate_all('(es)=>es.map(e=>e.textContent.trim())')
        ck('no_scores_column', not any('Загрузка ТБ' in h or 'Загр' in h for h in heads), heads)
        ck('hidden_default', await pg.locator('td.kp-ld').count() == 0)
        api = await (await ctx.request.get(B+'/api/tracker/map/load')).json()
        ref = amap.map_load(db)
        ck('api_source_map', api.get('source') == 'map' and api['totals'] == ref['totals'], api.get('source'))
        A = abbr_ids()
        # реальная проверка с баллами: «АП дефолтов по розничным…», руководитель МБ
        row = db.query_one("SELECT id FROM tasks WHERE map_scores_json LIKE '%МБ%' AND map_status='Проверка' AND name LIKE 'АП дефолтов по розничным%'")
        tid = row['id']
        await pg.click('#kpLoadBtn')
        await pg.wait_for_selector('td.kp-ld[data-ld-bank]')
        ths = await pg.locator('.kp-table thead th.kp-th-ld').evaluate_all('(es)=>es.map(e=>e.textContent.trim())')
        ck('bank_headers', len(ths) == 11 and 'Σ' not in ths and '✎' not in ths, ths)
        cell = lambda ab: f'.kp-row[data-id="{tid}"] td.kp-ld[data-ld-bank="{A[ab]}"]'
        ck('cell_values_from_map', (await pg.locator(cell('МБ')).inner_text()).strip().endswith('1,5') and (await pg.locator(cell('ББ')).inner_text()).strip() == '', [await pg.locator(cell(x)).inner_text() for x in ('МБ','ББ','ВВБ')])
        ck('lead_crown', await pg.locator(cell('МБ') + ' .kp-ld-crown').count() == 1)
        async def sum_cell(ab, metric='total'):
            await pg.click('#kpLoadSumBtn'); await pg.wait_for_selector('#kpLdSumModal.active')
            idx = [b['abbr'] for b in api['banks']].index(ab)
            v = await pg.locator(f'#kpLdSumModal tr[data-metric="{metric}"] td').nth(idx).inner_text()
            await pg.keyboard.press('Escape'); return v.strip()
        bb0 = ref['totals'][A['ББ']]['total']
        ck('summary_matches_backend', await sum_cell('ББ') == fmt(bb0), bb0)
        # Excel: клик выделяет, ввод цифры сразу начинает правку, Enter — сохранить и вниз
        await pg.locator(cell('ББ')).scroll_into_view_if_needed()
        await pg.locator(cell('ББ')).click()
        ck('click_selects', await pg.evaluate(f"()=>document.activeElement===document.querySelector('{cell('ББ')}') && !document.querySelector('.kp-ld-inp')"))
        await pg.keyboard.type('0,5')
        ck('type_starts_edit', await pg.locator(cell('ББ') + ' input').input_value() == '0,5')
        await pg.keyboard.press('Enter')
        await pg.wait_for_function(f"()=>!document.querySelector('.kp-ld-inp') && document.querySelector('{cell('ББ')}').textContent.trim()==='0,5'", timeout=10000)
        ck('saved_to_db', score(tid, 'ББ') == 0.5, score(tid, 'ББ'))
        moved = await pg.evaluate(f"""()=>{{const a=document.activeElement; const tr=a.closest&&a.closest('tr'); const rows=[...document.querySelectorAll('.kp-table tbody tr.kp-row')]; const me=document.querySelector('.kp-row[data-id="{tid}"]'); return {{down: rows.indexOf(tr)===rows.indexOf(me)+1, bank: a.getAttribute('data-ld-bank')}}}}""")
        ck('enter_moves_down', moved['down'] and moved['bank'] == A['ББ'], moved)
        ck('summary_live_update', await sum_cell('ББ') == fmt(bb0 + 0.5), bb0)
        # стрелки и Tab
        await pg.locator(cell('ББ')).click()
        await pg.keyboard.press('ArrowRight')
        ck('arrow_right', await pg.evaluate("()=>document.activeElement.getAttribute('data-ld-bank')") == A['ВВБ'])
        await pg.keyboard.press('Tab')
        ck('tab_right', await pg.evaluate("()=>document.activeElement.getAttribute('data-ld-bank')") == A['ДВБ'])
        # двойной щелчок + Escape — без изменений
        await pg.locator(cell('ВВБ')).dblclick()
        ck('dblclick_edit', await pg.locator(cell('ВВБ') + ' input').count() == 1)
        await pg.keyboard.type('9'); await pg.keyboard.press('Escape')
        ck('escape_cancel', score(tid, 'ВВБ') == 1.0 and await pg.locator('.kp-ld-inp').count() == 0)
        # ошибка ввода не сохраняется
        await pg.locator(cell('ВВБ')).click(); await pg.keyboard.press('F2')
        await pg.locator(cell('ВВБ') + ' input').fill('abc'); await pg.keyboard.press('Enter')
        ck('invalid_blocked', await pg.locator(cell('ВВБ') + ' input.bad').count() == 1 and score(tid, 'ВВБ') == 1.0)
        await pg.keyboard.press('Escape')
        # Delete очищает
        await pg.locator(cell('ББ')).click(); await pg.keyboard.press('Delete')
        await pg.wait_for_function(f"()=>document.querySelector('{cell('ББ')}').textContent.trim()===''", timeout=10000)
        ck('delete_clears', score(tid, 'ББ') is None)
        # Отдельный столбец карандаша удалён; ввод остаётся непосредственно в ячейках.
        ck('no_pencil_column', await pg.locator('.kp-table .kp-ld-popc, .kp-table .kp-ld-popbtn').count() == 0)
        ck('eleven_bank_cells_per_row', await pg.locator(f'.kp-row[data-id="{tid}"] td.kp-ld').count() == 11)
        ck('first_bank_separator', await pg.locator('.kp-table th.kp-th-ld.kp-ld-first').count() == 1 and await pg.locator(f'.kp-row[data-id="{tid}"] td.kp-ld-first').count() == 1)
        await pg.locator(cell('СРБ')).dblclick()
        await pg.locator(cell('СРБ') + ' input').fill('2')
        await pg.keyboard.press('Enter')
        await pg.wait_for_function(f"()=>!document.querySelector('.kp-ld-inp') && document.querySelector('{cell('СРБ')}').textContent.trim()==='2'", timeout=10000)
        ck('srb_inline_saved', score(tid, 'СРБ') == 2.0)
        ck('srb_summary_update', await sum_cell('СРБ') == fmt(ref['totals'][A['СРБ']]['total'] + 2), ref['totals'][A['СРБ']])
        # экраны
        await pg.locator(cell('МБ')).click()
        for w in (1440, 390):
            await pg.set_viewport_size({'width': w, 'height': 1000 if w == 1440 else 844})
            for theme in ('light', 'dark'):
                await pg.evaluate("t=>document.body.classList.toggle('trk-theme-light',t==='light')", theme)
                await pg.locator(cell('ЮЗБ')).scroll_into_view_if_needed()
                await pg.locator(cell('МБ')).focus()
                ck(f'no_pencil_{w}_{theme}', await pg.locator('.kp-table .kp-ld-popc, .kp-table .kp-ld-popbtn').count() == 0)
                ck(f'headers_11_{w}_{theme}', await pg.locator('.kp-table th.kp-th-ld').count() == 11)
                await shot(f'map_{w}_{theme}')
                await pg.click('#kpLoadSumBtn'); await pg.wait_for_selector('#kpLdSumModal.active')
                ck(f'modal_fit_{w}_{theme}', await pg.locator('.kp-ldsum-box').evaluate('(e)=>{let b=e.getBoundingClientRect();return b.x>=0&&b.right<=innerWidth+1&&b.bottom<=innerHeight+1}'))
                ck(f'no_stage_warning_{w}_{theme}', await pg.locator('#kpLdSumModal .kp-ld-warning').count() == 0)
                await shot(f'summary_{w}_{theme}')
                await pg.keyboard.press('Escape')
        ck('console_clean', not res['errors'], res['errors'])
        await br.close()
try:
    asyncio.run(main())
except Exception as e:
    import traceback
    res['exception']=traceback.format_exc()
    print(res['exception'][-2000:])
finally:
    srv.shutdown()
    ck('source_db_unchanged',hashlib.sha256(source.read_bytes()).hexdigest()==initial)
    (OUT/'report.json').write_text(json.dumps(res,ensure_ascii=False,indent=2,default=str))
    res['status']='passed' if not res.get('exception') and all(v['ok'] for v in res['checks'].values()) else 'failed'
    res['limitations']=['Edits are made only in disposable live_app/task_tracker.db; the source DB is opened read-only.','Chromium only.']
    (OUT/'report.json').write_text(json.dumps(res,ensure_ascii=False,indent=2,default=str))
    print('CHECKS',len(res['checks']),'FAILURES',[k for k,v in res['checks'].items() if not v['ok']])

if res['status'] != 'passed':
    raise SystemExit(1)
