import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'
import sys, shutil, threading, asyncio, json, logging, io, contextlib, hashlib, sqlite3
from pathlib import Path
from datetime import date, timedelta
CORE = Path(__file__).resolve().parents[1]
W = Path(os.environ.get('TRACKER_WORKSPACE', str(CORE.parents[1]))).resolve()
sys.path[:0] = [str(W/'output/test_vendor'), str(W/'output/pylib')]
OUT = Path(os.environ.get('TRACKER_TEST_OUTPUT_DIR', str(W/'output/patch_dec16/shared_editor'))).expanduser().resolve()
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
td = date.today()
start, nxt, end = [(td+timedelta(days=n)).isoformat() for n in (-7,14,35)]
bank = db.query_one('SELECT id FROM departments ORDER BY id LIMIT 1')['id']
for tid, status in [('reg_shared_active','active'), ('reg_shared_planning','planning')]:
    db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,lead_department,start_date,deadline,stage_подготовка_start,stage_проверка_нжя_start,curator,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', (tid,'[REGRESSION SHARED] '+status,status,'audit','розничная',bank,start,end,start,nxt,'Куратор1',td.isoformat()))
    db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,?)',(tid,bank,100))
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

res = {'checks':{},'screenshots':[],'errors':[], 'source_sha256':initial, 'fixture':{'copy_only':True,'start':start,'next':nxt,'end':end}}
def ck(key, value, info=None):
    res['checks'][key] = {'ok':bool(value),'info':info}
    print(('PASS ' if value else 'FAIL ')+key, flush=True)
def snapshot():
    with sqlite3.connect(C/'task_tracker.db') as con:
        return hashlib.sha256('\n'.join(con.iterdump()).encode()).hexdigest()
async def main():
    print('##STAGE Chromium regression', flush=True)
    async with async_playwright() as pw:
        br = await pw.chromium.launch(headless=True,args=['--no-sandbox'])
        ctx = await br.new_context(viewport={'width':1440,'height':1000})
        pg = await ctx.new_page()
        writes=[]
        pg.on('pageerror',lambda e:res['errors'].append(str(e)))
        pg.on('console',lambda m:res['errors'].append(m.text) if m.type=='error' else None)
        pg.on('request',lambda r:writes.append({'url':r.url,'method':r.method}) if r.method in ('POST','PUT','DELETE','PATCH') else None)
        pg.on('dialog',lambda d:d.accept())
        await pg.goto(B+'/__test_login')
        for path, expected in [('/', 'DENY'), ('/?theme=light', 'DENY'), ('/?task_editor=', 'DENY'), ('/plugins/gantt/?task_editor=reg_shared_planning', 'DENY'), ('/api/tracker/state?task_editor=reg_shared_planning', 'DENY'), ('/?task_editor=reg_shared_planning&theme=light', 'SAMEORIGIN')]:
            response = await ctx.request.get(B+path)
            ck('security_frame_header_'+path, response.status == 200 and response.headers.get('x-frame-options') == expected, {'status': response.status, 'header': response.headers.get('x-frame-options'), 'expected': expected})
        await pg.goto(B+'/plugins/gantt/',wait_until='networkidle')
        await pg.evaluate("""args=>{for(const [id,v] of [['fFrom',args[0]],['fTo',args[1]],['fView','week']]){let e=document.getElementById(id);e.value=v;e.dispatchEvent(new Event('change',{bubbles:true}))}}""",[start,end])
        await pg.click('#ggShowSeg [data-v="tasks"]')
        active='reg_shared_active'; planning='reg_shared_planning'
        def pencil(tid): return pg.locator('.gg-edit[data-edit-tid="'+tid+'"]:visible').first
        await pencil(active).wait_for()
        await pg.wait_for_load_state('networkidle')
        ck('real_gantt_pencils',await pencil(active).is_visible() and await pencil(planning).is_visible())
        async def open_editor(tid,theme='dark'):
            await pg.evaluate("t=>document.body.classList.toggle('trk-theme-light',t==='light')",theme)
            await pencil(tid).click()
            await pg.locator('.gg-shared-editor iframe').wait_for()
            fr = await pg.locator('.gg-shared-editor iframe').element_handle()
            frame = await fr.content_frame()
            try:
                await frame.wait_for_selector('#taskModal.active, #tsumConfirm.active')
            except Exception:
                res['failure_dom'] = await frame.evaluate('''() => ({url: location.href, mode: window.__trkTaskEditor, ready: document.readyState, state: !!window.__trkState, requestEdit: typeof window.__trkRequestTaskEdit, dialogs: [...document.querySelectorAll('#taskModal,#tsumConfirm,#taskEditorStatus')].map(e => ({id:e.id, className:e.className, display:getComputedStyle(e).display, text:e.innerText.slice(0,600)})), head:document.head.innerHTML})''')
                (OUT/'failure_frame.html').write_text(await frame.content())
                await pg.screenshot(path=str(OUT/'failure.png'))
                raise
            ck('iframe_url_'+tid+'_'+theme,'task_editor='+tid in frame.url and 'theme='+theme in frame.url,frame.url)
            ck('iframe_theme_'+tid+'_'+theme, await frame.locator('body').evaluate('(e)=>e.classList.contains("trk-theme-light")') == (theme=='light'))
            return frame
        async def closed(tid,key):
            await pg.locator('.gg-shared-editor').wait_for(state='detached')
            ck(key+'_parent_focus',await pencil(tid).evaluate('(e)=>document.activeElement===e'))
            ck(key+'_inert_restored',await pg.locator('body > [inert]').count()==0)
        async def shot(name,frame,leaders=False):
            await frame.wait_for_load_state('networkidle')
            await frame.wait_for_function("()=>!document.querySelector('#globalLoader.active') && !document.querySelector('#trackerNotif.show')")
            await frame.evaluate('()=>document.fonts.ready')
            if leaders: await frame.locator('#task_lead_department').scroll_into_view_if_needed()
            else: await frame.locator('#task_name').scroll_into_view_if_needed()
            await pg.screenshot(path=str(OUT/(name+'.png')))
            res['screenshots'].append(str((OUT/(name+'.png')).relative_to(W)))
        async def trap(frame,selector,key):
            result=await frame.evaluate("""s=>{let d=document.querySelector(s), a=[...d.querySelectorAll('button,input,select,textarea,a[href],[tabindex]')].filter(e=>!e.disabled&&e.tabIndex>=0&&e.getClientRects().length);a.at(-1).focus();return {first:a[0].id,last:a.at(-1).id}}""",selector)
            await pg.keyboard.press('Tab')
            ck(key+'_Tab',await frame.evaluate('(id)=>document.activeElement.id===id',result['first']))
            await pg.keyboard.press('Shift+Tab')
            ck(key+'_ShiftTab',await frame.evaluate('(id)=>document.activeElement.id===id',result['last']))
        baseline=snapshot(); n=len(writes)
        fr=await open_editor(active)
        ck('active_warning',await fr.locator('#tsumConfirm.active').is_visible() and not await fr.locator('#taskModal').is_visible())
        await trap(fr,'#tsumConfirm','warning_trap')
        await pg.screenshot(path=str(OUT/'active_warning.png'));res['screenshots'].append(str((OUT/'active_warning.png').relative_to(W)))
        await fr.click('#tsumConfirmNo')
        await closed(active,'warning_cancel')
        ck('warning_cancel_no_DB_changes',snapshot()==baseline and len(writes)==n)
        fr=await open_editor(active)
        await fr.click('#tsumConfirmYes')
        await fr.wait_for_selector('#taskModal.active')
        ck('active_confirm_editable',await fr.locator('#task_name').is_editable() and await fr.locator('#task_curator').is_enabled())
        ck('active_override',await fr.evaluate('()=>window.__trkTaskEditOverride')==active)
        fields=['task_name','task_km','task_icon','task_folder','task_status','task_start_date','task_deadline','task_curator','task_completed_at','task_final_doc_no','task_audit_type','task_type','task_pocket','task_lead_department','task_lead_employee','taskStagesList','taskDepartmentsList','taskAssigneesList','taskLinksList','taskOrdersList']
        ck('shared_full_form',all([await fr.locator('#'+x).count()==1 for x in fields]),fields)
        ck('old_gantt_form_removed',await pg.locator('#ggTaskMask,#ggFName').count()==0)
        await trap(fr,'#taskModal','form_trap')
        newname='[REGRESSION SHARED] saved active'
        await fr.fill('#task_name',newname)
        await fr.select_option('#task_curator','Куратор2')
        await fr.fill('#task_final_doc_no','REG-SHARED-001')
        await fr.check('#task_is_urgent')
        async with pg.expect_response(lambda r:'/api/tracker/task/save' in r.url and r.request.method=='POST') as response:
            await fr.click('#saveTaskBtn')
        rr=await response.value
        saved=await rr.json()
        ck('actual_save_API',rr.status==200 and saved.get('success'),saved)
        await pg.locator('.gg-shared-editor').wait_for(state='detached')
        await pg.wait_for_function('(args)=>[...document.querySelectorAll("[data-tid=\\""+args[0]+"\\"] .gg-task-name")].some(e=>e.textContent.includes(args[1]))',arg=[active,newname])
        ck('visible_gantt_refreshed',newname in await pg.locator('[data-tid="'+active+'"]:visible').first.inner_text())
        api=await (await ctx.request.get(B+'/api/tracker/state?log_days=0')).json()
        task=next(t for t in api['tasks'] if t['id']==active)
        ck('saved_API_fields',task['name']==newname and task['curator']=='Куратор2' and task['final_doc_no']=='REG-SHARED-001' and bool(task['is_urgent']),{k:task.get(k) for k in ['name','curator','final_doc_no','is_urgent']})
        row=db.query_one('SELECT name,curator,final_doc_no,is_urgent FROM tasks WHERE id=?',(active,))
        ck('saved_disposable_DB',row['name']==newname and row['curator']=='Куратор2' and row['final_doc_no']=='REG-SHARED-001' and row['is_urgent']==1)
        await pg.screenshot(path=str(OUT/'gantt_after_save.png'));res['screenshots'].append(str((OUT/'gantt_after_save.png').relative_to(W)))
        print('##STAGE Theme and viewport matrix',flush=True)
        for width in (1440,390):
            await pg.set_viewport_size({'width':width,'height':1000 if width==1440 else 844})
            for theme in ('light','dark'):
                key=f'{width}_{theme}'; before=snapshot(); n=len(writes)
                fr=await open_editor(planning,theme)
                ck('planning_immediate_'+key,await fr.locator('#taskModal.active').is_visible() and not await fr.locator('#tsumConfirm').is_visible())
                ck('theme_'+key,await fr.evaluate("()=>document.body.classList.contains('trk-theme-light')")== (theme=='light'))
                await shot('form_'+key,fr)
                await shot('leaders_'+key,fr,True)
                geom=await fr.locator('#taskModal .lead-inline').evaluate_all("es=>es.map(e=>{let s=e.querySelector('select'),r=s.getBoundingClientRect(),p=e.getBoundingClientRect();return {selectWidth:r.width,inlineWidth:p.width,x:r.x,right:r.right,viewport:innerWidth}})")
                ck('compact_leaders_'+key,len(geom)==2 and all(g['selectWidth']<=200.5 for g in geom),geom)
                fit=await fr.locator('#taskModal .modal-content').evaluate('(e)=>{let r=e.getBoundingClientRect();return {x:r.x,right:r.right,bottom:r.bottom,width:innerWidth,height:innerHeight}}')
                ck('dialog_fit_'+key,fit['x']>=0 and fit['right']<=fit['width']+1 and fit['bottom']<=fit['height']+1,fit)
                await trap(fr,'#taskModal','trap_'+key)
                await fr.fill('#task_name','THIS MUST NOT BE SAVED')
                await fr.select_option('#task_curator','Куратор3')
                if theme=='light': await fr.locator('[data-close="taskModal"]').click()
                else: await pg.keyboard.press('Escape')
                await closed(planning,'cancel_'+key)
                ck('cancel_no_DB_changes_'+key,snapshot()==before and len(writes)==n)
                print(f'##PROGRESS {25 if width==1440 else 75} {key}',flush=True)
        await pg.set_viewport_size({'width':1440,'height':1000})
        fr=await open_editor(planning)
        before=snapshot(); n=len(writes)
        for case in ['origin', 'source', 'type', 'id', 'action']:
            await pg.evaluate("""args=>{let frame=document.querySelector('.gg-shared-editor iframe'),d={type:'tracker:task-editor',action:'cancel',id:args[0]};if(args[1]==='type')d.type='invalid';if(args[1]==='id')d.id='invalid';if(args[1]==='action')d.action='invalid';window.dispatchEvent(new MessageEvent('message',{origin:args[1]==='origin'?'https://untrusted.invalid':location.origin,source:args[1]==='source'?window:frame.contentWindow,data:d}))}""", [planning,case])
            ck('security_parent_reject_'+case,await pg.locator('.gg-shared-editor iframe').count()==1 and await fr.locator('#taskModal.active').is_visible())
        for case in ['origin', 'source', 'type', 'id']:
            await fr.evaluate("""args=>{let d={type:'tracker:task-editor-close',id:args[0]};if(args[1]==='type')d.type='invalid';if(args[1]==='id')d.id='invalid';window.dispatchEvent(new MessageEvent('message',{origin:args[1]==='origin'?'https://untrusted.invalid':location.origin,source:args[1]==='source'?window:window.parent,data:d}))}""", [planning,case])
            await pg.wait_for_timeout(100)
            ck('security_child_reject_'+case,await pg.locator('.gg-shared-editor iframe').count()==1 and await fr.locator('#taskModal.active').is_visible())
        await fr.locator('#taskModal').click(position={'x':2,'y':2})
        await closed(planning,'backdrop')
        ck('backdrop_no_DB_changes',snapshot()==before and len(writes)==n)
        fr=await open_editor(planning)
        await pg.evaluate("""id=>document.querySelector('.gg-shared-editor iframe').contentWindow.postMessage({type:'tracker:task-editor-close',id:id},location.origin)""", planning)
        await closed(planning,'security_valid_parent_close')
        ck('security_messages_no_DB_changes',snapshot()==before and len(writes)==n)
        print('##STAGE Loading and error accessibility',flush=True)
        before=snapshot(); n=len(writes)
        gate=asyncio.Event()
        async def hold_editor(route):
            await gate.wait()
            await route.fulfill(status=200,content_type='text/html',body='<html><title>Loading fixture</title></html>')
        await pg.route('**/?task_editor=*',hold_editor)
        await pencil(planning).click()
        close_button=pg.get_by_role('button',name='Закрыть редактор проверки')
        await close_button.wait_for()
        ck('loading_external_close_accessible',await close_button.evaluate('(e)=>document.activeElement===e && e.getBoundingClientRect().width>=44 && e.getBoundingClientRect().height>=44'))
        await pg.keyboard.press('Tab')
        ck('loading_parent_trap_Tab',await close_button.evaluate('(e)=>document.activeElement===e'))
        await pg.keyboard.press('Shift+Tab')
        ck('loading_parent_trap_ShiftTab',await close_button.evaluate('(e)=>document.activeElement===e'))
        await pg.screenshot(path=str(OUT/'loading_external_close.png')); res['screenshots'].append(str((OUT/'loading_external_close.png').relative_to(W)))
        await close_button.click()
        gate.set()
        await closed(planning,'loading_cancel')
        await pg.unroute('**/?task_editor=*',hold_editor)
        async def missing_task(route):
            response=await route.fetch()
            body=await response.json()
            body['tasks']=[t for t in body['tasks'] if t['id']!=planning]
            await route.fulfill(response=response,json=body)
        await pg.route('**/api/tracker/state*',missing_task)
        await pencil(planning).click()
        handle=await pg.locator('.gg-shared-editor iframe').element_handle()
        error_frame=await handle.content_frame()
        await error_frame.locator('#taskEditorStatus').filter(has_text='Не удалось открыть').wait_for(timeout=25000)
        ck('error_external_close_accessible',await close_button.is_visible())
        await pg.screenshot(path=str(OUT/'error_external_close.png')); res['screenshots'].append(str((OUT/'error_external_close.png').relative_to(W)))
        await error_frame.locator('body').evaluate('(e)=>{e.tabIndex=-1;e.focus()}')
        await pg.keyboard.press('Tab')
        await pg.wait_for_function("()=>document.activeElement.matches('.gg-editor-close')")
        ck('error_child_Tab_to_external_close',await close_button.evaluate('(e)=>document.activeElement===e'))
        await error_frame.locator('body').focus()
        await pg.keyboard.press('Escape')
        await closed(planning,'error_child_escape')
        await pg.unroute('**/api/tracker/state*',missing_task)
        ck('loading_error_no_DB_changes',snapshot()==before and len(writes)==n)
        print('##STAGE Map parity and report',flush=True)
        mp=await ctx.new_page()
        mp.on('pageerror',lambda e:res['errors'].append('map:'+str(e)))
        mp.on('console',lambda m:res['errors'].append('map:'+m.text) if m.type=='error' else None)
        await mp.goto(B+'/',wait_until='networkidle')
        await mp.locator('[data-tab="tasks"]').first.click()
        await mp.locator('.kp-row[data-id="'+planning+'"] .kp-name .dict-item-name').click()
        await mp.wait_for_selector('#taskModal.active')
        ck('map_same_form',all([await mp.locator('#'+x).count()==1 for x in fields]) and await mp.locator('#task_name').input_value()=='[REGRESSION SHARED] planning')
        await mp.screenshot(path=str(OUT/'map_shared_form.png'));res['screenshots'].append(str((OUT/'map_shared_form.png').relative_to(W)))
        await mp.locator('[data-close="taskModal"]').click()
        await mp.locator('.kp-row[data-id="'+active+'"] .kp-name .dict-item-name').click()
        await mp.wait_for_selector('#taskSummaryModal.active')
        ck('map_active_summary',await mp.locator('#tsumTitle').inner_text()==newname)
        await mp.click('#tsumEditBtn')
        await mp.wait_for_selector('#tsumConfirm.active')
        ck('map_active_warning',not await mp.locator('#taskModal').is_visible())
        await mp.click('#tsumConfirmYes')
        await mp.wait_for_selector('#taskModal.active')
        ck('map_active_same_form',all([await mp.locator('#'+x).count()==1 for x in fields]) and await mp.locator('#task_name').input_value()==newname)
        ck('console_pageerror_clean',not res['errors'],res['errors'])
        await br.close()
try:
    asyncio.run(main())
except Exception:
    import traceback
    res['exception']=traceback.format_exc()
    print(res['exception'],flush=True)
finally:
    srv.shutdown()
    ck('source_db_unchanged',hashlib.sha256(source.read_bytes()).hexdigest()==initial)
    res['status']='passed' if not res.get('exception') and all(x['ok'] for x in res['checks'].values()) else 'failed'
    res['limitations']=['Fixture rows and all save operations are confined to disposable live_app/task_tracker.db.','Source database opened read-only for backup and hashed before/after.']
    (OUT/'report.json').write_text(json.dumps(res,ensure_ascii=False,indent=2,default=str))
    print(res['status'].upper(),len(res['checks']),'checks; failures:',[k for k,v in res['checks'].items() if not v['ok']],flush=True)
if res['status']!='passed': raise SystemExit(1)
