import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'
import sys, shutil, threading, asyncio, json, logging, io, contextlib, hashlib, sqlite3
from pathlib import Path
from datetime import date, timedelta
CORE = Path(__file__).resolve().parents[1]
W = Path(os.environ.get('TRACKER_WORKSPACE', str(CORE.parents[1]))).resolve()
sys.path[:0] = [str(W/'output/test_vendor'), str(W/'output/pylib')]
OUT = W/'output/patch_dec16/ui'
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
async def main():
    async with async_playwright() as pw:
        br = await pw.chromium.launch(headless=True, args=['--no-sandbox'])
        ctx = await br.new_context(viewport={'width':1440,'height':1000})
        pg = await ctx.new_page()
        pg.on('pageerror', lambda e: res['errors'].append(str(e)))
        pg.on('console', lambda m: res['errors'].append(m.text) if m.type == 'error' else None)
        await pg.goto(B+'/__test_login')
        await pg.goto(B+'/', wait_until='networkidle')
        await pg.wait_for_selector('#kpLoadBtn', state='attached', timeout=20000)
        # Use the real map tab, not a synthetic rendering.
        info = await pg.evaluate("""()=>({buttons:[...document.querySelectorAll('[data-tab]')].map(e=>[e.getAttribute('data-tab'),e.textContent.trim().slice(0,35)]), loadVisible:!!document.querySelector('#kpLoadBtn').offsetWidth})""")
        res['navigation'] = info
        if not info['loadVisible']:
            await pg.locator('[data-tab="tasks"]').first.click()
        ck('hidden_default', await pg.locator('td.kp-ld').count() == 0)
        real = await (await ctx.request.get(B+'/api/tracker/map/load')).json()
        ck('source_task_count', len(real['tasks']) == db.query_one('SELECT COUNT(*) AS n FROM tasks')['n'])
        private = os.environ.get('TRACKER_TEST_PRIVATE_SOURCE_DB', '')
        if private and Path(private).expanduser().resolve() == SOURCE:
            ck('real_42_tasks', len(real['tasks']) == 42)
        ck('real_zero_no_edit', all(not x['load'] and not x['can_edit'] for r in real['tasks'].values() for x in r['banks'].values()))
        ck('real_11_banks', len(real['banks']) == 11)
        await pg.click('#kpLoadBtn')
        await pg.wait_for_selector('td.kp-ld')
        ck('real_no_editors', await pg.locator('td[data-ld-bank]').count() == 0)
        ck('real_warning_visible', await pg.locator('.kp-ld-warning').first.is_visible())
        ck('12_load_columns', await pg.locator('.kp-table thead th.kp-th-ld').count() == 12, await pg.locator('.kp-table thead th').evaluate_all('(es)=>es.map(e=>e.className)'))
        async def ready(page):
            await page.wait_for_load_state('networkidle')
            await page.wait_for_function("""() => {
                const l = document.getElementById('globalLoader');
                const n = document.getElementById('trackerNotif');
                return !(l && l.classList.contains('active')) &&
                    !(n && n.classList.contains('show')) &&
                    (typeof _reqCount === 'undefined' || _reqCount === 0) &&
                    !document.getAnimations().some(a => a.playState === 'running' &&
                        a.effect && a.effect.getComputedTiming().iterations !== Infinity);
            }""", timeout=20000)
            await page.evaluate("() => document.fonts.ready")
            await page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        async def shot(name, page=None):
            page = page or pg
            await ready(page)
            state = await page.evaluate("""() => ({
                loader: !!document.querySelector('#globalLoader.active'),
                toast: !!document.querySelector('#trackerNotif.show'),
                animations: document.getAnimations().filter(a => a.playState === 'running' &&
                    a.effect && a.effect.getComputedTiming().iterations !== Infinity).length
            })""")
            assert not state['loader'] and not state['toast'] and state['animations'] == 0, state
            path = OUT/(name+'.png')
            await page.screenshot(path=str(path), full_page=False)
            res['screenshots'].append(str(path.relative_to(W)))
            res.setdefault('screenshot_readiness', {})[name] = state
        for w in (1440,390):
            await pg.set_viewport_size({'width':w,'height':1000 if w==1440 else 844})
            for theme in ('light','dark'):
                await pg.evaluate("t=>document.body.classList.toggle('trk-theme-light',t==='light')", theme)
                await pg.wait_for_function("()=>document.querySelectorAll('.kp-table .kp-th-ld').length===12 && !document.querySelector('#globalLoader.active')")
                await pg.locator('.kp-table .kp-th-ld').last.evaluate('(e)=>e.scrollIntoView({block:"nearest",inline:"end"})')
                await shot(f'real_map_{w}_{theme}')
                await pg.click('#kpLoadSumBtn')
                await pg.wait_for_selector('#kpLdSumModal.active')
                ck(f'summary_{w}_{theme}', await pg.locator('.kp-ldsum tbody tr').count() == 5 and await pg.locator('#kpLdSumModal .kp-ld-warning').is_visible())
                ck(f'modal_fit_{w}_{theme}', await pg.locator('.kp-ldsum-box').evaluate('(e)=>{let b=e.getBoundingClientRect();return b.x>=0&&b.right<=innerWidth+1&&b.bottom<=innerHeight+1}'))
                await shot(f'real_summary_{w}_{theme}')
                await pg.keyboard.press('Tab')
                ck(f'modal_focus_trap_{w}_{theme}', await pg.evaluate("()=>!!document.activeElement.closest('#kpLdSumModal')"))
                await pg.keyboard.press('Escape')
                ck(f'escape_focus_{w}_{theme}', await pg.evaluate("()=>!document.querySelector('#kpLdSumModal').classList.contains('active')&&document.activeElement.id==='kpLoadSumBtn'"))
        await pg.set_viewport_size({'width':1440,'height':1000})
        await pg.click('#kpLoadSumBtn')
        await pg.wait_for_selector('#kpLdSumModal.active')
        await pg.locator('#kpLdSumModal').click(position={'x':3,'y':3})
        ck('backdrop_focus', await pg.evaluate("()=>!document.querySelector('#kpLdSumModal').classList.contains('active')&&document.activeElement.id==='kpLoadSumBtn'"))
        # Add an explicitly named regression fixture to the disposable copy only, using live server date.
        td = date.fromisoformat(real['today'])
        banks = [b['id'] for b in real['banks'][:2]]
        start, nxt, end = [(td+timedelta(days=n)).isoformat() for n in (-14,14,35)]
        db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,lead_department,start_date,deadline,stage_подготовка_start,stage_проверка_нжя_start,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)', ('reg_ui_live','[REGRESSION FIXTURE ONLY] UI live load','active','audit','розничная',banks[0],start,end,start,nxt,real['today']))
        for bank, share in zip(banks,(50,25)):
            db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,?)',('reg_ui_live',bank,share))
        res['fixture']={'id':'reg_ui_live','banks':banks,'today':real['today'],'start':start,'next_stage':nxt,'shares':[50,25],'copy_only':True}
        await pg.reload(wait_until='networkidle')
        await pg.wait_for_selector('.kp-row[data-id="reg_ui_live"] td[data-ld-bank]')
        ck('toggle_persisted_F5', await pg.locator('#kpLoadBtn').get_attribute('aria-pressed') == 'true')
        sel='.kp-row[data-id="reg_ui_live"] td[data-ld-bank="'+banks[0]+'"]'
        async def data(): return await (await ctx.request.get(B+'/api/tracker/map/load')).json()
        async def cell(): return (await data())['tasks']['reg_ui_live']['banks'][banks[0]]
        base = await cell()
        ck('share_formula', abs(base['load']-.7)<.001 and abs((await data())['tasks']['reg_ui_live']['banks'][banks[1]]['load']-.175)<.011, base)
        ck('cell_shows_weighted_load', (await pg.locator(sel).inner_text()).replace('👑','').strip() == '0,7')
        await pg.locator(sel).focus()
        await pg.keyboard.press('Enter')
        inp=pg.locator(sel+' input')
        for invalid in ['abc','1abc','1.2.3','NaN','Infinity','-1','100.1','1e2']:
            await inp.fill(invalid)
            await inp.press('Enter')
            ck('reject_'+invalid, await inp.get_attribute('aria-invalid') == 'true' and not (await cell())['man'])
        await inp.fill('9')
        await inp.press('Escape')
        ck('cancel_escape', not (await cell())['man'] and await pg.locator(sel+' input').count()==0)
        await pg.keyboard.press('Enter')
        await inp.fill('3,25')
        await inp.press('Enter')
        await pg.wait_for_selector(sel+'.kp-ld-man')
        ck('absolute_enter_save', (await cell())['load']==3.25 and (await cell())['man'])
        await pg.reload(wait_until='networkidle')
        await ready(pg)
        await pg.wait_for_selector(sel+'.kp-ld-man')
        ck('override_persisted_F5', (await pg.locator(sel).inner_text()).replace('👑','').strip()=='3,25')
        gdata=await (await ctx.request.get(B+'/api/plugins/gantt/data?from='+real['week']+'&to='+end)).json()
        ovs=[r for r in gdata.get('task_overrides',[]) if r['task']=='reg_ui_live']
        ck('actual_gantt_API_shared', bool(ovs) and all(r['value']==3.25 and r['bank']==banks[0] for r in ovs), ovs)
        gp=await ctx.new_page()
        gp.on('pageerror', lambda e:res['errors'].append('gantt:'+str(e)))
        await gp.goto(B+'/plugins/gantt/',wait_until='networkidle')
        res['gantt_controls']=await gp.locator('select,input[type=date]').evaluate_all('(es)=>es.map(e=>({id:e.id,v:e.value,opts:e.options?[...e.options].map(o=>[o.value,o.text]):null}))')
        # Set the real date controls to the current fixture period, preserving the app event handlers.
        await gp.evaluate("""args=>{for(const [id,v] of [['fFrom',args[0]],['fTo',args[1]],['fView','week']]){let e=document.getElementById(id);if(e){e.value=v;e.dispatchEvent(new Event('change',{bubbles:true}))}}}""", [real['week'],end])
        await gp.click('#ggShowSeg [data-v="tasks"]')
        await gp.wait_for_selector('[data-tid="reg_ui_live"]:visible')
        await ready(gp)
        res['gantt_manual_count']=await gp.locator('[data-tid="reg_ui_live"] .gg-man').count()
        await ready(gp)
        marks=await gp.locator('[data-tid="reg_ui_live"] .gg-man:visible').evaluate_all("es=>es.map(e=>({title:e.title,mark:getComputedStyle(e,'::after').content}))")
        ck('gantt_actual_pencil',any('✎' in m['mark'] for m in marks),marks)
        visible_row = gp.locator('[data-tid="reg_ui_live"]:visible')
        if await visible_row.count():
            await visible_row.first.evaluate('(e)=>e.scrollIntoView({block:"center",inline:"nearest"})')
        ck('gantt_UI_manual_marks',res['gantt_manual_count']>0)
        await shot('fixture_gantt_manual', gp)
        await gp.close()
        await ready(pg)
        await pg.locator(sel).click()
        await inp.fill('4.5')
        await inp.press('Tab')
        sel2='.kp-row[data-id="reg_ui_live"] td[data-ld-bank="'+banks[1]+'"]'
        await pg.wait_for_selector(sel2+' input')
        res['Tab_behavior'] = await pg.locator(sel2+' input').evaluate('(e)=>({active:document.activeElement===e, bank:e.closest("td").dataset.ldBank, value:e.value})')
        ck('Tab_saves_and_moves',(await cell())['load']==4.5 and await pg.locator(sel2+' input').evaluate('(e)=>document.activeElement===e'))
        await pg.locator(sel2+' input').fill('2.5')
        await pg.locator(sel2+' input').press('Shift+Tab')
        await pg.wait_for_selector(sel+' input')
        res['ShiftTab_behavior'] = await inp.evaluate('(e)=>({active:document.activeElement===e, bank:e.closest("td").dataset.ldBank, value:e.value})')
        ck('ShiftTab_saves_and_moves',(await data())['tasks']['reg_ui_live']['banks'][banks[1]]['load']==2.5 and await inp.evaluate('(e)=>document.activeElement===e'))
        await inp.press('Escape')
        await pg.locator(sel2).click()
        await pg.locator(sel2+' input').fill('')
        await pg.locator(sel2+' input').press('Enter')
        await pg.wait_for_timeout(150)
        await pg.locator(sel).click()
        await inp.fill('0')
        await pg.click('#kpLoadBtn')
        await pg.wait_for_timeout(150)
        ck('blur_zero_manual',(await cell())['load']==0 and (await cell())['man'])
        if await pg.locator(sel).count()==0:
            await pg.click('#kpLoadBtn')
            await pg.wait_for_selector(sel)
        await pg.locator(sel).click()
        await inp.fill('')
        await inp.press('Enter')
        await pg.wait_for_timeout(200)
        ck('empty_reset_formula',not (await cell())['man'] and (await cell())['load']==base['load'])
        await pg.reload(wait_until='networkidle')
        await pg.wait_for_selector(sel)
        ck('reset_persisted_F5', not (await cell())['man'] and not await pg.locator(sel).evaluate("e=>e.classList.contains('kp-ld-man')"))
        ck('reset_actual_gantt_API',not [r for r in (await (await ctx.request.get(B+'/api/plugins/gantt/data?from='+real['week']+'&to='+end)).json()).get('task_overrides',[]) if r['task']=='reg_ui_live'])
        await pg.locator(sel).click()
        await inp.fill('3.25')
        await inp.press('Enter')
        await pg.wait_for_selector(sel+'.kp-ld-man')
        await pg.click('#kpLoadSumBtn')
        await pg.wait_for_selector('#kpLdSumModal.active')
        d=await data()
        for metric in ['lead','part','total','n_lead','n_all']:
            actual=await pg.locator(f'.kp-ldsum tr[data-metric="{metric}"] td').all_text_contents()
            expected=[str(d['totals'][b['id']][metric]).replace('.',',').removesuffix(',0') for b in d['banks']]
            ck('summary_'+metric,actual==expected,{'actual':actual,'expected':expected})
        await shot('fixture_summary_absolute')
        await pg.keyboard.press('Escape')
        await pg.locator(sel).scroll_into_view_if_needed()
        marker = await pg.locator(sel).evaluate("e=>({content:getComputedStyle(e,'::after').content,size:getComputedStyle(e,'::after').fontSize})")
        ck('map_visible_pencil', '✎' in marker['content'] and float(marker['size'].replace('px','')) >= 12, marker)
        await shot('fixture_manual_marker')
        await pg.locator(sel).click()
        await shot('fixture_inline_edit')
        await inp.press('Escape')
        ck('console_clean',not res['errors'],res['errors'])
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
    res['limitations']=['Fixture inserted only into disposable live_app/task_tracker.db after untouched 42-task acceptance.','Screenshots require visual review by parent; geometry and real Chromium behavior asserted here.']
    (OUT/'report.json').write_text(json.dumps(res,ensure_ascii=False,indent=2,default=str))
    print('CHECKS',len(res['checks']),'FAILURES',[k for k,v in res['checks'].items() if not v['ok']])

if res['status'] != 'passed':
    raise SystemExit(1)
