import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'
import sys, shutil, threading, asyncio, json, logging, io, contextlib, hashlib, sqlite3
from pathlib import Path
from datetime import date, timedelta
CORE = Path(__file__).resolve().parents[1]
W = Path(os.environ.get('TRACKER_WORKSPACE', str(CORE.parents[1]))).resolve()
sys.path[:0] = [str(W/'output/test_vendor'), str(W/'output/pylib')]
OUT = Path(os.environ.get('TRACKER_TEST_OUTPUT', str(W/'output/patch_dec17/palette/ui'))).expanduser()
if not OUT.is_absolute():
    OUT = W/OUT
OUT = OUT.resolve()
OUT.mkdir(parents=True, exist_ok=True)
C = OUT/'batch_app'
shutil.rmtree(C, ignore_errors=True)
shutil.copytree(CORE, C, ignore=shutil.ignore_patterns('__pycache__', '*.db', '*.db-*', '.plugins_state.json', '.env', '.env.*'))
# Expose the original closure function ONLY in the disposable app's JS.
# No duplicate implementation, request mocking, or production instrumentation.
test_js = C/'static/tracker/core.js'
production_js_sha256 = hashlib.sha256((CORE/'static/tracker/core.js').read_bytes()).hexdigest()
js = test_js.read_text()
marker = 'function kpLdHeat(total, capacity) {'
if js.count(marker) != 1:
    raise RuntimeError('Expected exactly one real kpLdHeat function')
test_js.write_text(js.replace(marker, 'window.__testKpLdHeat = kpLdHeat;\n' + marker, 1))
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
    res['screenshots'].append(os.path.relpath(path, W))

TID = 'browser_batch_active'
# v1.26: этап из карты идёт с сегодня до срока; без даты окончания нагрузки нет
NEAR = (amap.samara_today() + timedelta(days=20)).isoformat()
SECOND = 'browser_batch_second'
CLOSED = ['browser_batch_done', 'browser_batch_cancelled', 'browser_batch_map_closed']
for tid, name, status, map_status, scores in [
    (TID, 'ZZ Batch acceptance active audit', 'active', 'Проверка', {'МБ': 1.5}),
    (SECOND, 'AA Batch acceptance second audit', 'active', 'Проверка', {'ПБ': 2}),   # v1.26: вес «Проверки» 1 — нагрузка = балл
    (CLOSED[0], 'Batch acceptance done audit', 'done', 'Завершено', {'МБ': 3}),
    (CLOSED[1], 'Batch acceptance cancelled stale audit', 'cancelled', 'Проверка', {'ББ': 4}),
    (CLOSED[2], 'Batch acceptance map completed audit', 'active', 'Завершено', {'ВВБ': 5}),
]:
    db.exec('INSERT INTO tasks(id,name,status,task_kind,map_status,map_scores_json,lead_department,map_lead_tb,created_at,map_plan_end) VALUES (?,?,?,?,?,?,?,?,?,?)',
            (tid, name, status, 'audit', map_status, json.dumps(scores, ensure_ascii=False), '', 'МБ', '2026-12-17', NEAR))
res['fixtures'] = {'active': [TID, SECOND], 'closed': CLOSED}
res['requests'] = []
res['responses'] = []
res['contrast'] = {}
res['case_errors'] = {}
BASE = {TID: {'МБ': 1.5}, SECOND: {'ПБ': 2}}

def raw_scores(tid=TID):
    return amap.scores_of(db.query_one('SELECT map_scores_json FROM tasks WHERE id=?', (tid,))['map_scores_json'])

# v1.26: режим «Нагрузка ТБ» показывает и правит НАГРУЗКУ недели (баллы × вес этапа + ручные правки текущего этапа).
# Сохранение пишет правку в общую с Гантом таблицу gantt_task_load_overrides; баллы карты меняет только импорт.
def scores(tid=TID):
    d = amap.map_load(db)
    ab = {b['id']: b['abbr'] for b in d['banks']}
    banks = ((d.get('tasks') or {}).get(tid) or {}).get('banks') or {}
    return {ab.get(k, k): round(v['load'], 2) for k, v in banks.items() if round(v['load'], 2)}

def overrides():
    try:
        return [dict(r) for r in db.query('SELECT task_id,bank_id,week,value FROM gantt_task_load_overrides ORDER BY 1,2,3')]
    except Exception:
        return []

def snapshot():
    snap = {tid: scores(tid) for tid in (TID, SECOND)}
    snap['_raw'] = {tid: raw_scores(tid) for tid in (TID, SECOND)}
    snap['_ovr'] = overrides()
    return snap

def nz(d):
    return {k: round(float(v), 2) for k, v in (d or {}).items() if v not in (None, '') and round(float(v), 2)}

def writes():
    return len(res['requests'])

async def case(name, fn):
    try:
        await fn()
    except Exception:
        import traceback
        res['case_errors'][name] = traceback.format_exc()
        ck(name, False, res['case_errors'][name][-1500:])
        try:
            await shot('failure_' + name)
        except Exception:
            pass

CONTRAST = r"""e => {
    const rgba = s => { const m=s.match(/[\d.]+/g); return m ? [+m[0],+m[1],+m[2],m.length>3 ? +m[3] : 1] : [0,0,0,0]; };
    const over = (a,b) => [0,1,2].map(i=>a[i]*a[3]+b[i]*(1-a[3])).concat(1);
    let chain=[], n=e; while(n){chain.unshift(n);n=n.parentElement;}
    let bg=[255,255,255,1], opacity=1;
    for (const n of chain) { const s=getComputedStyle(n); bg=over(rgba(s.backgroundColor),bg); opacity*=+s.opacity; }
    const s=getComputedStyle(e), fg=rgba(s.webkitTextFillColor || s.color); fg[3]*=opacity;
    const effective=over(fg,bg);
    const lum=c=>c.slice(0,3).map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4}).reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0);
    const l1=lum(effective),l2=lum(bg), r=e.getBoundingClientRect();
    return {value:e.value,color:s.color,textFill:s.webkitTextFillColor,background:s.backgroundColor,effectiveBackground:bg,
        effectiveText:effective,opacity,contrast:(Math.max(l1,l2)+.05)/(Math.min(l1,l2)+.05),
        visible:r.width>0&&r.height>0&&s.visibility==='visible'&&s.display!=='none',
        box:{x:r.x,y:r.y,width:r.width,height:r.height}};
}"""

async def main():
    async with async_playwright() as pw:
        br = await pw.chromium.launch(headless=True, args=['--no-sandbox'])
        ctx = await br.new_context(viewport={'width':1440,'height':1000})
        await ctx.add_init_script("""(() => {
            let p = {}; try { p = JSON.parse(localStorage.getItem('tracker_kp_prefs') || '{}'); } catch(e) {}
            p.capacityMode = 'under';
            localStorage.setItem('tracker_kp_prefs', JSON.stringify(p));
        })();""")
        pg = await ctx.new_page(); PG['pg'] = pg
        pg.set_default_timeout(7000)
        pg.on('pageerror', lambda e: res['errors'].append(str(e)))
        def request(req):
            if '/api/' in req.url and req.method not in ('GET', 'HEAD', 'OPTIONS'):
                res['requests'].append({'method':req.method, 'url':req.url.replace(B,''), 'body':req.post_data})
        def response(resp):
            if '/api/' in resp.url and resp.request.method not in ('GET', 'HEAD', 'OPTIONS'):
                res['responses'].append({'url':resp.url.replace(B,''), 'status':resp.status})
        pg.on('request', request)
        pg.on('response', response)
        pg.on('console', lambda m: res.setdefault('console_errors',[]).append(m.text) if m.type=='error' else None)
        await pg.goto(B+'/__test_login')
        await pg.goto(B+'/', wait_until='networkidle')
        await pg.locator('[data-tab="tasks"]').first.click()
        await ready(pg)
        await pg.wait_for_selector('#kpLoadBtn')
        if await pg.locator('td.kp-ld').count() == 0:
            await pg.click('#kpLoadBtn')
        await pg.wait_for_selector('td.kp-ld[data-ld-bank]')
        api = await (await ctx.request.get(B+'/api/tracker/map/load')).json()
        A = {b['abbr']: b['id'] for b in api['banks']}
        cell = lambda ab, tid=TID: f'.kp-row[data-id="{tid}"] td.kp-ld[data-ld-bank="{A[ab]}"]'
        async def edit(ab, value, key='Enter', tid=TID):
            loc=pg.locator(cell(ab, tid))
            await loc.dblclick()
            inp=loc.locator('input.kp-ld-inp')
            await inp.fill(value)
            if key=='blur':
                await inp.evaluate('e=>e.blur()')  # п.14: отдельного счётчика черновика нагрузки нет
            elif key:
                await inp.press(key)
            await pg.wait_for_timeout(80)
        async def cancel():
            if await pg.locator('.kp-ld-inp').count():
                await pg.locator('.kp-ld-inp').press('Escape')
            if await pg.locator('#kpFeCancelBtn').is_visible():
                await pg.click('#kpFeCancelBtn'); await ready(pg)
        async def begin():
            await cancel()
            await pg.click('#kpFeEditBtn')
        async def isolated():
            await pg.locator('#kpMapSearch').fill('Batch acceptance')
            await pg.select_option('#kpMapSort','name_desc')
        await isolated()
        ref_totals=amap.map_load(db)['totals']
        ck('real_load_matches_backend', api.get('source')=='card' and api['totals']==ref_totals, {'source':api.get('source'),'same':api['totals']==ref_totals})
        ck('eleven_bank_headers', await pg.locator('.kp-th-ld').count()==11)

        async def heat_boundaries():
            await pg.wait_for_function("typeof window.__testKpLdHeat === 'function'")
            values = [0, 69.99, 70, 89.99, 90, 100, 100.001, 101]
            expected = ['low', 'low', 'green', 'green', 'yellow', 'yellow', 'over', 'over']
            actual = await pg.evaluate('(vs) => vs.map(v => window.__testKpLdHeat(v, 100))', values)
            res['heat_boundaries'] = [dict(total=v, capacity=100, expected=e, actual=a)
                                      for v, e, a in zip(values, expected, actual)]
            for value, want, got in zip(values, expected, actual):
                ck(f'heat_exact_{value}', got == want, {'expected': want, 'actual': got})
            invalid = await pg.evaluate('''() => {
                const f = window.__testKpLdHeat;
                return [
                    ['capacity_unknown', f(5, undefined)], ['capacity_null', f(5, null)],
                    ['capacity_zero', f(5, 0)], ['zero_total_zero_capacity', f(0, 0)],
                    ['capacity_negative', f(5, -1)], ['capacity_nan', f(5, NaN)],
                    ['capacity_infinite', f(5, Infinity)], ['capacity_string', f(5, '100')],
                    ['total_unknown', f(undefined, 100)], ['total_null', f(null, 100)],
                    ['total_negative', f(-1, 100)], ['total_nan', f(NaN, 100)],
                    ['total_infinite', f(Infinity, 100)], ['total_string', f('70', 100)]
                ];
            }''')
            for name, got in invalid:
                ck('heat_neutral_' + name, got == 'neutral', got)
            # Stale browser preference must not affect the original function.
            repeated = await pg.evaluate('(vs) => vs.map(v => window.__testKpLdHeat(v, 100))', values)
            ck('heat_ignores_legacy_under_preference', repeated == expected, repeated)
        await case('heat_boundaries', heat_boundaries)

        async def locked():
            before=snapshot(); n=writes()
            await pg.locator(cell('ББ')).dblclick()
            await pg.keyboard.type('8'); await pg.keyboard.press('Enter')
            await pg.wait_for_timeout(150)
            ck('outside_mode_no_input', await pg.locator('.kp-ld-inp').count()==0)
            ck('outside_mode_no_writes', writes()==n and snapshot()==before, res['requests'][n:])
        await case('locked', locked)

        async def drafts():
            await begin(); n=writes(); before=snapshot()
            await edit('ББ','0,5','Enter')
            await edit('ВВБ','1,25','Tab',SECOND)
            await edit('ББ','0,75','blur')
            ck('enter_tab_blur_local_values', (await pg.locator(cell('ББ')).inner_text()).strip()=='0,75' and (await pg.locator(cell('ВВБ',SECOND)).inner_text()).strip()=='1,25')
            ck('drafts_no_mutation_before_save', writes()==n and snapshot()==before, {'before':before,'after':snapshot(),'requests':res['requests'][n:]})
            await cancel()
            ck('cancel_restores_both_cells', (await pg.locator(cell('ББ')).inner_text()).strip()=='' and (await pg.locator(cell('ВВБ',SECOND)).inner_text()).strip()=='')
            ck('cancel_no_writes', writes()==n and snapshot()==before)
        await case('draft_cancel', drafts)

        async def save():
            await begin(); before=snapshot(); n=writes()
            await edit('ББ','0,5')
            await edit('ВВБ','1,25','Tab',SECOND)
            ck('reedit_db_unchanged', snapshot()==before and writes()==n)
            await pg.click('#kpFeSaveBtn'); await ready(pg)
            await pg.wait_for_timeout(200)
            reqs=res['requests'][n:]
            ck('save_exactly_one_batch_request', len(reqs)==1 and reqs[0]['url']=='/api/tracker/map/edit/batch',reqs)
            body=json.loads(reqs[0]['body']) if reqs else {}
            items=body.get('loads',[])  # п.14: общий «Сохранить» режима «Редактировать»
            ck('save_payload_no_field_edits', body.get('fields')==[], body)
            ck('save_payload_atomic_two_rows', len(items)==2 and {i['task_id'] for i in items}=={TID,SECOND} and all(nz(i.get('expected_scores'))==before.get(i['task_id']) and isinstance(i.get('scores'),dict) for i in items),{'body':body,'before':before})
            after=snapshot()
            ck('save_db_persisted', after[TID].get('ББ')==.5 and after[SECOND].get('ВВБ')==1.25,after)
            ck('save_writes_shared_overrides', len(after['_ovr'])>len(before['_ovr']) and {o['task_id'] for o in after['_ovr']}>={TID,SECOND},after['_ovr'])
            ck('save_keeps_map_scores', after['_raw']==before['_raw'],after['_raw'])
            ck('save_leaves_edit_mode', await pg.locator('#kpFeEditBtn').is_visible() and not await pg.locator('#kpFeSaveBtn').is_visible())
        await case('atomic_save', save)

        async def stale():
            await begin(); await edit('ББ','2,5'); await edit('ВВБ','2,75','Tab',SECOND)
            # внешняя правка той же нагрузки (например, с Ганта) в общей таблице правок
            db.exec('UPDATE gantt_task_load_overrides SET value=? WHERE task_id=? AND bank_id=?',(.85,TID,A['ББ']))
            before=snapshot(); n=writes(); nr=len(res['responses'])
            await pg.click('#kpFeSaveBtn'); await ready(pg); await pg.wait_for_timeout(150)
            responses=res['responses'][nr:]
            ck('stale_real_409', any(r['status']==409 for r in responses),responses)
            ck('stale_no_partial_db_changes', snapshot()==before, snapshot())
            ck('stale_retains_two_drafts', await pg.locator('#kpFeSaveBtn').is_visible() and (await pg.locator(cell('ББ')).inner_text()).strip()=='2,5' and (await pg.locator(cell('ВВБ',SECOND)).inner_text()).strip()=='2,75')
            ck('stale_single_request', writes()==n+1)
            await cancel()
            ck('stale_cancel_refetches_server', (await pg.locator(cell('ББ')).inner_text()).strip()=='0,85')
        await case('stale_conflict', stale)

        async def invalid():
            await begin(); before=snapshot(); n=writes()
            for i,value in enumerate(('abc','-1','101','NaN')):
                await edit('ББ',value)
                await pg.click('#kpFeSaveBtn'); await pg.wait_for_timeout(120)
                ck('invalid_blocks_'+str(i), await pg.locator('.kp-ld-inp.bad').count()==1 and writes()==n and snapshot()==before,value)
                await pg.locator('.kp-ld-inp').press('Escape')
            await cancel()
        await case('invalid', invalid)

        async def zero_delete():
            await begin(); before=snapshot(); n=writes()
            await edit('МБ','0')
            await pg.locator(cell('ПБ',SECOND)).dblclick(); await pg.locator(cell('ПБ',SECOND)+' .kp-ld-inp').press('Delete'); await pg.locator(cell('ПБ',SECOND)+' .kp-ld-inp').press('Enter')
            # v1.26: 0/Delete = ручная правка «нагрузка 0 на текущий этап»; банк остаётся участником,
            # черновик показывает 0 (kp-ld-zero + kp-ld-man) — так же, как ячейка после сохранения
            zt = [(await pg.locator(c).inner_text()).replace('👑', '').strip() for c in (cell('МБ'), cell('ПБ', SECOND))]
            zc = [await pg.locator(c).get_attribute('class') or '' for c in (cell('МБ'), cell('ПБ', SECOND))]
            ck('zero_delete_draft_zero', zt == ['0', '0'] and all('kp-ld-zero' in c and 'kp-ld-man' in c for c in zc), {'text': zt, 'cls': zc})
            ck('zero_delete_no_writes', writes()==n and snapshot()==before)
            await cancel()
            ck('zero_delete_cancel_restores', (await pg.locator(cell('МБ')).inner_text()).strip().endswith('1,5') and (await pg.locator(cell('ПБ',SECOND)).inner_text()).strip().endswith('2'))
        await case('zero_delete',zero_delete)

        async def toolbar():
            await cancel()
            await pg.locator('#kpMapSearch').fill('ZZ Batch acceptance active audit')
            ck('search_filters_rows', await pg.locator('.kp-row').count()==1 and await pg.locator(f'.kp-row[data-id="{TID}"]').count()==1)
            await isolated()
            await pg.select_option('#kpMapSort','name_asc')
            asc=await pg.locator('.kp-row').evaluate_all('(es)=>es.map(e=>e.dataset.id)')
            await pg.select_option('#kpMapSort','name_desc')
            desc=await pg.locator('.kp-row').evaluate_all('(es)=>es.map(e=>e.dataset.id)')
            ck('toolbar_sort_functional', asc==[SECOND,TID] and desc==[TID,SECOND],{'asc':asc,'desc':desc})
            headers=await pg.locator('.kp-hbtn').evaluate_all('(es)=>es.map(e=>({id:e.dataset.kpCol,text:e.textContent.replace(/\u00ad/g,\'\')}))')
            res['headers']=headers
            header=pg.locator('.kp-hbtn[data-kp-col="name"]')
            await header.click(); await pg.wait_for_selector('#kpPop:not([hidden])')
            await pg.locator('#kpPop [data-act="selnone"]').click()
            ck('header_filter_none', await pg.locator('.kp-row').count()==0)
            await pg.locator('#kpPop .kp-search').fill('ZZ Batch acceptance active audit')
            option=pg.locator('#kpPop .kp-vals li').filter(has_text='ZZ Batch acceptance active audit').locator('input')
            await option.check()
            await pg.locator('#kpPop [data-act="close"]').click()
            ck('header_filter_specific_value', await pg.locator('.kp-row').count()==1 and await pg.locator(f'.kp-row[data-id="{TID}"]').count()==1)
            await pg.click('#kpResetBtn'); await isolated()
            # бэклог п.2: поиск в фильтре столбца как в Excel — «Готово» оставляет только найденное, без ручного «Снять все»
            ck('header_planend_label', any(h['id']=='planend' and 'план. заверш.' in h['text'].replace('\xa0',' ') for h in headers), headers)
            ck('header_deadline_absent', not any(h['id']=='term' or 'Дедлайн' in h['text'] for h in headers), headers)
            ck('header_days_left_removed', not any(h['id']=='days' or 'До конца этапа' in h['text'] for h in headers)
               and not any('Длит' in h['text'] for h in headers), headers)
            srt=await pg.locator('#kpMapSort option[value="deadline_asc"]').text_content()
            ck('sort_stage_end_label', 'Окончание этапа' in (srt or '') and 'Дедлайн' not in (srt or ''), srt)
            async def rows(): return sorted(await pg.locator('.kp-row').evaluate_all('(es)=>es.map(e=>e.dataset.id)'))
            async def open_name():
                await header.click(); await pg.wait_for_selector('#kpPop:not([hidden])')
            ck('excel_search_start_all', await rows()==sorted([TID,SECOND]), await rows())
            await open_name(); await pg.locator('#kpPop .kp-search').fill('ZZ Batch')
            ok_text=await pg.locator('#kpPop [data-act="close"]').text_content()
            ck('excel_search_hits_checked', await pg.locator('#kpPop .kp-vals li:not([hidden]) input[data-vi]:checked').count()==1 and '(1)' in ok_text, ok_text)
            ck('excel_search_is_draft', await rows()==sorted([TID,SECOND]), await rows())
            await pg.locator('#kpPop [data-act="close"]').click()
            ck('excel_search_done_applies', await rows()==[TID], await rows())
            await open_name(); await pg.locator('#kpPop .kp-search').fill('123zzz')
            nohit=pg.locator('#kpPop .kp-nohit:not([hidden])')
            ck('excel_search_empty_message', await nohit.count()==1 and 'Ничего не найдено' in (await nohit.text_content() or ''))
            await shot('map_filter_nohit_classic_light')
            await pg.locator('#kpPop [data-act="close"]').click()
            ck('excel_search_empty_keeps_filter', await rows()==[TID], await rows())
            await open_name(); await pg.locator('#kpPop .kp-search').fill('AA Batch'); await pg.locator('#kpPop .kp-search').press('Enter')
            ck('excel_search_enter_applies', await rows()==[SECOND] and await pg.locator('#kpPop:not([hidden])').count()==0, await rows())
            await open_name(); await pg.locator('#kpPop .kp-search').fill('Batch acceptance')
            await pg.locator('#kpPop .kp-vals li:not([hidden])').filter(has_text='ZZ Batch acceptance active audit').locator('input').uncheck()
            ck('excel_search_uncheck_is_draft', await rows()==[SECOND], await rows())
            await shot('map_filter_search_classic_light')
            await pg.locator('#kpPop [data-act="close"]').click()
            ck('excel_search_uncheck_applies', await rows()==[SECOND], await rows())
            await open_name(); await pg.locator('#kpPop .kp-search').fill('Batch acceptance'); await pg.locator('#kpPop [data-act="close"]').click()
            ck('excel_search_reselect_all_hits', await rows()==sorted([TID,SECOND]), await rows())
            await pg.click('#kpResetBtn'); await isolated()
        await case('toolbar', toolbar)

        async def closed():
            await cancel()
            await pg.locator('#kpMapSearch').fill('Batch acceptance')
            ck('closed_absent_from_map', all([await pg.locator(f'.kp-row[data-id="{tid}"]').count()==0 for tid in CLOSED]))
            await pg.locator('[data-tab="completed"]').first.click(); await ready(pg)
            res['completed_rows']=await pg.locator('#panel-completed [data-id]').evaluate_all('(es)=>es.map(e=>e.dataset.id)')
            for tid in CLOSED:
                ck('completed_present_'+tid, await pg.locator(f'#panel-completed [data-id="{tid}"]').count()>0)
            await pg.locator('[data-tab="tasks"]').first.click(); await ready(pg)
            await isolated()
        await case('closed_tasks',closed)

        async def final_screens():
            await pg.locator('[data-tab="tasks"]').first.click(); await ready(pg)
            await cancel()
            # All nonzero palette fixtures and normative edits are confined to C's DB.
            # Existing source rows are retained; choose each bank's own capacity from
            # its real aggregate so the four tiers are deterministic even on live data.
            palette_ids = ['browser_palette_lead', 'browser_palette_part']
            for tid, lead, value in zip(palette_ids, api['banks'][:2], (2, 3)):
                fixture_scores = {b['abbr']: value for b in api['banks']}
                db.exec('INSERT INTO tasks(id,name,status,task_kind,map_status,map_scores_json,lead_department,map_lead_tb,created_at,map_plan_end) VALUES (?,?,?,?,?,?,?,?,?,?)',
                        (tid, 'Palette acceptance ' + tid, 'active', 'audit', 'Проверка',
                         json.dumps(fixture_scores, ensure_ascii=False), lead['id'], lead['abbr'], '2026-12-17', NEAR))
            fixture_totals = amap.map_load(db)['totals']
            palette_expected = {}
            palette_fixture = []
            tiers = [(50, 'low'), (80, 'green'), (95, 'yellow'), (110, 'over'),
                     (None, 'neutral'), (0, 'neutral')]
            for i, bank in enumerate(api['banks']):
                percent, expected = tiers[i % len(tiers)]
                total = fixture_totals[bank['id']]['total']
                capacity = None if percent is None else 0 if percent == 0 else total / (percent / 100)
                db.exec('UPDATE departments SET headcount_retail=1,expert_coef_retail=?,headcount_corp=0,expert_coef_corp=0 WHERE id=?',
                        (capacity, bank['id']))
                palette_expected[bank['id']] = 'kp-cap-' + expected
                palette_fixture.append({'bank': bank['id'], 'abbr': bank['abbr'], 'total': total,
                                        'capacity': capacity, 'percent': percent, 'expected': expected})
            res['palette_fixtures'] = {'tasks': palette_ids, 'banks': palette_fixture,
                                       'db': str(C/'task_tracker.db')}
            ck('palette_fixtures_disposable_db', (C/'task_tracker.db').is_file()
               and (C/'task_tracker.db').resolve() != source)
            if await pg.locator('#kpResetBtn').is_visible():
                await pg.click('#kpResetBtn')
            await isolated()
            if await pg.locator('td.kp-ld').count()==0:
                await pg.click('#kpLoadBtn'); await ready(pg)
            original_classes=await pg.locator('body').get_attribute('class')
            res['original_body_classes']=original_classes
            for skin in ('classic','new'):
                await pg.evaluate("s=>document.documentElement.dataset.uiSkin=s",skin)
                for width in (1440,390):
                    await pg.set_viewport_size({'width':width,'height':1000 if width==1440 else 844})
                    for theme in ('light','dark'):
                        await pg.evaluate("t=>document.body.classList.toggle('trk-theme-light',t==='light')",theme)
                        await begin()
                        await pg.locator('#kpMapSearch').scroll_into_view_if_needed()
                        ck(f'toolbar_contained_{width}_{theme}_{skin}',await pg.locator('#kpTools').evaluate('(e)=>{let r=e.getBoundingClientRect(),p=e.closest(".tracker-panel").getBoundingClientRect();return r.left>=p.left-1&&r.right<=p.right+1}'))
                        await shot(f'toolbar_{width}_{theme}_{skin}')
                        await edit('ДВБ','1,25',None)
                        inp=pg.locator(cell('ДВБ')+' input')
                        await inp.scroll_into_view_if_needed()
                        style=await inp.evaluate(CONTRAST)
                        res['contrast'][f'{width}_{theme}_{skin}']=style
                        ck(f'input_visible_contrast_{width}_{theme}_{skin}',style['visible'] and style['opacity']>=.9 and style['contrast']>=4.5,style)
                        await shot(f'input_{width}_{theme}_{skin}')
                        await inp.press('Escape'); await cancel()
                        await pg.click('#kpLoadSumBtn'); await pg.wait_for_selector('#kpLdSumModal.active')
                        ck(f'summary_fit_{width}_{theme}_{skin}',await pg.locator('.kp-ldsum-box').evaluate('(e)=>{let b=e.getBoundingClientRect();return b.x>=0&&b.right<=innerWidth+1&&b.bottom<=innerHeight+1}'))
                        classes=await pg.locator('#kpLdSumModal tr[data-metric="total"] td').evaluate_all('(es)=>es.map(e=>e.className)')
                        ck(f'palette_relative_normative_{width}_{theme}_{skin}',classes==[palette_expected[b['id']] for b in api['banks']],classes)
                        percentages=await pg.locator('#kpLdSumModal tr[data-metric="utilization"] td').evaluate_all('(es)=>es.map(e=>e.className)')
                        ck(f'palette_percent_matches_total_{width}_{theme}_{skin}',percentages==classes,percentages)
                        ck(f'no_underload_switch_{width}_{theme}_{skin}',await pg.locator('#kpCapacityMode').count()==0)
                        secondary=await pg.locator('#kpLdSumModal tr:not([data-metric="total"]):not([data-metric="utilization"]) td').evaluate_all('(es)=>es.map(e=>e.className)')
                        ck(f'secondary_rows_never_red_{width}_{theme}_{skin}',all('kp-cap-over' not in c for c in secondary),secondary)
                        res.setdefault('summary_styles',{})[f'{width}_{theme}_{skin}']=await pg.locator('#kpLdSumModal .kp-ldsum tbody td').evaluate_all('(es)=>es.map(e=>({cls:e.className,fg:getComputedStyle(e).color,bg:getComputedStyle(e).backgroundColor}))')
                        await shot(f'summary_{width}_{theme}_{skin}')
                        access=await pg.locator('.kp-ldsum-box').evaluate('''e => {
                            const before=e.scrollTop, css=getComputedStyle(e);
                            e.scrollTop=e.scrollHeight;
                            const box=e.getBoundingClientRect(), hint=e.querySelector('.kp-ldsum-hint').getBoundingClientRect();
                            const result={overflow:css.overflowY,scrollHeight:e.scrollHeight,clientHeight:e.clientHeight,
                                hintBottom:hint.bottom,boxBottom:box.bottom,
                                accessible:hint.bottom<=box.bottom+1 && hint.bottom>box.top};
                            return result;
                        }''')
                        ck(f'summary_footer_scroll_accessible_{width}_{theme}_{skin}',access['accessible'],access)
                        if width==390:
                            await shot(f'summary_footer_{width}_{theme}_{skin}')
                        await pg.locator('.kp-ldsum-box').evaluate('(e)=>{e.scrollTop=0;}')
                        vals=await pg.locator('#kpLdSumModal tr[data-metric="total"] td').all_inner_texts()
                        ref=amap.map_load(db)
                        ck(f'summary_matches_db_{width}_{theme}_{skin}',[v.strip() for v in vals]==[fmt(ref['totals'][b['id']]['total']) for b in api['banks']],vals)
                        await pg.keyboard.press('Escape')
            res['limitations'].append('Both classic/new skins checked by actual data-ui-skin switch with real loaded styles, both light/dark and 1440/390.')
        await case('final_screenshots',final_screens)
        ck('no_browser_page_errors',not res['errors'],res['errors'])
        await br.close()

res['limitations'] = ['Chromium only; all HTTP APIs are real Flask endpoints, never intercepted or mocked.',
                       'Fixture setup and conflict injection write only disposable batch_app/task_tracker.db; source opened read-only.']
try:
    asyncio.run(main())
except Exception:
    import traceback
    res['exception']=traceback.format_exc()
    print(res['exception'],flush=True)
finally:
    srv.shutdown()
    ck('source_db_unchanged',hashlib.sha256(source.read_bytes()).hexdigest()==initial)
    res['status']='passed' if not res.get('exception') and all(v['ok'] for v in res['checks'].values()) else 'failed'
    (OUT/'report.json').write_text(json.dumps(res,ensure_ascii=False,indent=2,default=str))
    failed=[k for k,v in res['checks'].items() if not v['ok']]
    lines=['# Browser batch acceptance', '', 'Status: '+res['status'],
           f"Checks: {len(res['checks'])}; failures: {len(failed)}", '', '## Failures']
    lines += ['- '+k+': '+str(res['checks'][k]['info']) for k in failed] or ['None']
    lines += ['', '## Screenshots'] + ['- '+s for s in res['screenshots']]
    lines += ['', '## Limitations'] + ['- '+s for s in res['limitations']]
    (OUT/'summary.md').write_text('\n'.join(lines)+'\n')
    print('CHECKS',len(res['checks']),'FAILURES',failed,flush=True)
if res['status'] != 'passed':
    raise SystemExit(1)
