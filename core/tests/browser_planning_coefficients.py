"""Real Flask/SQLite planning coefficient regression; private DB optional.
Set TRACKER_WORKSPACE and TRACKER_TEST_SOURCE_DB. Screenshots in coefficients/ui.
Run directly with Python; no production DB writes or API mocks.
"""
import os,sys,shutil,threading,asyncio,json,logging,io,contextlib,hashlib,sqlite3,subprocess,traceback
from pathlib import Path
os.environ['OPENBLAS_NUM_THREADS']='1'
CORE=Path(__file__).resolve().parents[1]
W=Path(os.environ['TRACKER_WORKSPACE'])
sys.path[:0]=[str(W/'output/test_vendor'),str(W/'output/pylib')]
OUT=Path(os.environ.get('TRACKER_COEF_TEST_OUTPUT',str(W/'output/patch_dec17/coefficients/ui'))).resolve();OUT.mkdir(parents=True,exist_ok=True)
C=OUT/'live_app';shutil.rmtree(C,ignore_errors=True)
shutil.copytree(CORE,C,ignore=shutil.ignore_patterns('__pycache__','*.db','*.db-*','.plugins_state.json','.env','.env.*'))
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

from flask import session
from playwright.async_api import async_playwright
report={'checks':{},'errors':[],'screenshots':[],'source_sha256':initial,'cases':{}}
def ck(name,ok,info=None):
 report['checks'][name]={'ok':bool(ok),'info':info}
 if not ok: print('FAIL',name,info,flush=True)
 assert ok,(name,info)
def bankrow(dep): return db.query_one('SELECT * FROM departments WHERE id=?',(dep,))
client=app.test_client()
with client.session_transaction() as ss: ss['uid']=u['id'];ss['csrf']='coefficient-csrf'
headers={'X-CSRF-Token':'coefficient-csrf'}
created=client.post('/api/tracker/department/save',json={'name':'НБ-Тест','full_name':'Новый банк проверки коэффициентов','color':'#abcdef','headcount_corp':6,'headcount_retail':4},headers=headers)
assert created.status_code==200,created.json
DEP=created.json['id'];before=dict(bankrow(DEP))
old_js=subprocess.run(['git','show',os.environ.get('TRACKER_BASELINE_REF','1543a8457b1bc636fd9c80fbb0c1a7b6ae6275c3')+':core/static/tracker/tabs.js'],cwd=CORE.parents[0],capture_output=True,text=True,check=True).stdout
BASEURL=B
async def ready(pg):
 try:
  await pg.wait_for_function("window.__trkState && window.__trkState.departments && window.__trkState.departments.length>0 && typeof window.__trkPlanRender === 'function'",timeout=12000)
 except Exception:
  report['debug']={'url':pg.url,'body':(await pg.locator('body').inner_text())[:2500],'globals':await pg.evaluate("({state:!!window.__trkState,plan:typeof window.__trkPlanRender})")}
  await pg.screenshot(path=str(OUT/'debug.png'));raise
 await pg.wait_for_load_state('networkidle')
 await pg.wait_for_function("!document.querySelector('#globalLoader.active') && (typeof _reqCount === 'undefined' || _reqCount === 0)",timeout=20000)
async def open_plan(pg):
 await pg.goto(B+'/__test_login');await pg.goto(B+'/',wait_until='networkidle');await ready(pg)
 await pg.locator('[data-tab="calendar"]').first.click()
 await pg.wait_for_selector('#planCorpTable .plan-coef-input')
 await pg.evaluate('document.fonts.ready')
async def shot(pg,name):
 await ready(pg)
 await pg.evaluate("() => new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
 await pg.screenshot(path=str(OUT/(name+'.png')))
 report['screenshots'].append(str((OUT/(name+'.png')).relative_to(W)))
def inputsel(direction='corp'): return '.plan-coef-input[data-dir="'+direction+'"][data-dep="'+DEP+'"]'
def action(act,direction='corp'): return '[data-coef-dir="'+direction+'"][data-coef-act="'+act+'"]'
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
  browser=await pw.chromium.launch(headless=True,args=['--no-sandbox'])
  # Prove original autosave and stale opposite-field overwrite, on the same real new bank.
  # Pin baseline so the regression still reproduces after this patch is committed.
  ctx=await browser.new_context(viewport={'width':1440,'height':1000})
  await ctx.route('**/static/tracker/tabs.js*',lambda rt:rt.fulfill(status=200,content_type='application/javascript',body=old_js))
  pg=await ctx.new_page();posts=[]
  pg.on('pageerror',lambda e:report['errors'].append(str(e)))
  pg.on('request',lambda req:posts.append(req.url) if '/api/' in req.url and req.method=='POST' else None)
  await open_plan(pg)
  db.exec('UPDATE departments SET expert_coef_retail=3 WHERE id=?',(DEP,))
  await pg.locator(inputsel()).fill('1.2')
  async with pg.expect_response(lambda resp:'/department/save' in resp.url) as old_response:
   await pg.locator(inputsel()).press('Tab')
  old_resp=await old_response.value
  report['old_response']={'status':old_resp.status,'json':await old_resp.json()}
  await old_resp.finished()
  await pg.wait_for_load_state('networkidle')
  ck('old_blur_autosaves',any('/department/save' in u for u in posts),posts)
  ck('old_stale_payload_overwrites_other_direction',bankrow(DEP)['expert_coef_retail'] is None,bankrow(DEP))
  report['old_new_bank_persistence_reproduced']=False
  report['old_new_bank_note']='Original new-bank corp save works in this DB; reproduced autosave and stale full-bank overwrite, not unconditional new-bank failure.'
  await ctx.close()
  db.exec('UPDATE departments SET expert_coef_corp=NULL,expert_coef_retail=NULL WHERE id=?',(DEP,))
  for skin in ('classic','new'):
   for theme in ('light','dark'):
    for width in (1440,390):
     key=f'{skin}_{theme}_{width}'
     print('##PROGRESS 20 '+key,flush=True)
     ctx=await browser.new_context(viewport={'width':width,'height':1000},is_mobile=width==390,has_touch=width==390)
     await ctx.add_init_script("localStorage.setItem('reestr_tracker_theme',"+json.dumps(theme)+");localStorage.setItem('reestr_ui_skin',"+json.dumps(skin)+");")
     pg=await ctx.new_page();errors=[];posts=[]
     pg.on('pageerror',lambda e:errors.append(str(e)))
     pg.on('console',lambda m:errors.append(m.text) if m.type=='error' and '409' not in m.text else None)
     pg.on('request',lambda req:posts.append(req.url) if '/api/' in req.url and req.method=='POST' else None)
     await open_plan(pg)
     # Reset only the disposable DB and reload true state.
     db.exec('UPDATE departments SET expert_coef_corp=NULL,expert_coef_retail=NULL WHERE id=?',(DEP,))
     await pg.reload(wait_until='networkidle');await ready(pg);await pg.locator('[data-tab="calendar"]').first.click();await pg.wait_for_selector(inputsel())
     inp=pg.locator(inputsel());ck(key+'_readonly',await inp.get_attribute('readonly') is not None)
     layout = await pg.locator('#planCorpTable .plan-coef-label').evaluate("""e=>{const r=e.closest('tr').getBoundingClientRect(),t=e.querySelector('.plan-coef-title').getBoundingClientRect(),b=e.querySelector('button').getBoundingClientRect();return {height:r.height,dy:Math.abs((b.top+b.bottom-t.top-t.bottom)/2),gap:b.left-t.right}}""")
     ck(key+'_pencil_inline',layout['dy']<=2 and layout['gap']>=2,layout)
     await shot(pg,'read_'+key)
     await pg.click(action('edit'));inp=pg.locator(inputsel());await inp.scroll_into_view_if_needed()
     ck(key+'_editable',await inp.get_attribute('readonly') is None)
     await inp.fill('1,25');await inp.press('Enter')
     ck(key+'_no_autosave',not posts and bankrow(DEP)['expert_coef_corp'] is None,posts)
     await pg.evaluate('window.__trkPlanRender()');ck(key+'_rerender_draft',await pg.locator(inputsel()).input_value()=='1,25')
     await pg.locator(inputsel()).scroll_into_view_if_needed()
     await pg.locator(inputsel()).evaluate('''e=>{const sc=e.closest('.plan-table-scroll'),rh=e.closest('tr').querySelector('.plan-rowhead');if(sc&&rh){const x=e.getBoundingClientRect(),h=rh.getBoundingClientRect();if(x.left<h.right+4)sc.scrollLeft-=h.right-x.left+8;}}''')
     styles=await pg.locator(inputsel()).evaluate(CONTRAST)
     ck(key+'_input_visible',styles['visible'] and styles['contrast']>=4.5,styles)
     edit_height=await pg.locator('#planCorpTable .plan-coef-row').evaluate('e=>e.getBoundingClientRect().height')
     ck(key+'_row_height_unchanged',abs(edit_height-layout['height'])<=1,{'read':layout['height'],'edit':edit_height})
     await shot(pg,'edit_'+key)
     if width==390:
      await pg.locator(inputsel()).screenshot(path=str(OUT/('input_detail_'+key+'.png')))
      report['screenshots'].append(str((OUT/('input_detail_'+key+'.png')).relative_to(W)))
     await pg.click(action('cancel'));ck(key+'_cancel_no_write',not posts and bankrow(DEP)['expert_coef_corp'] is None)
     await pg.click(action('edit'));await pg.locator(inputsel()).fill('1,25')
     # Real opposite-direction external change must survive save; only selected field sent.
     db.exec('UPDATE departments SET expert_coef_retail=3 WHERE id=?',(DEP,))
     gate=asyncio.Event();started=asyncio.Event()
     async def hold(rt):
      started.set();await gate.wait();await rt.continue_()
     await ctx.route('**/api/tracker/departments/coefficients',hold)
     async with pg.expect_response(lambda resp:'/departments/coefficients' in resp.url) as response:
      await pg.click(action('save'))
      await started.wait()
      ck(key+'_inflight_locked',await pg.locator(action('save')).is_disabled() and await pg.locator(action('cancel')).is_disabled() and await pg.locator(inputsel()).get_attribute('readonly') is not None)
      gate.set()
     await ctx.unroute('**/api/tracker/departments/coefficients',hold)
     resp=await response.value;ck(key+'_save_http',resp.status==200,await resp.json())
     await pg.wait_for_selector(action('edit'))
     ck(key+'_one_batch',len(posts)==1 and '/departments/coefficients' in posts[0],posts)
     saved=bankrow(DEP);ck(key+'_persisted_and_isolated',saved['expert_coef_corp']==1.25 and saved['expert_coef_retail']==3 and all(saved[k]==before[k] for k in before if k not in ('expert_coef_corp','expert_coef_retail')),saved)
     await pg.reload(wait_until='networkidle');await ready(pg);await pg.locator('[data-tab="calendar"]').first.click();await pg.wait_for_selector(inputsel())
     ck(key+'_reload_persists',await pg.locator(inputsel()).input_value()=='1.25')
     await shot(pg,'saved_'+key)
     # Zero and blank clearing are tested through real UI + backend.
     for value,expected in [('0',0),('',None)]:
      await pg.click(action('edit'));await pg.locator(inputsel()).fill(value)
      async with pg.expect_response(lambda resp:'/departments/coefficients' in resp.url):await pg.click(action('save'))
      await pg.wait_for_selector(action('edit'));ck(key+'_value_'+str(expected),bankrow(DEP)['expert_coef_corp']==expected)
     # Conflict is real: backend changed current dir after draft snapshot.
     await pg.click(action('edit'));await pg.locator(inputsel()).fill('2.5');db.exec('UPDATE departments SET expert_coef_corp=4 WHERE id=?',(DEP,))
     async with pg.expect_response(lambda resp:'/departments/coefficients' in resp.url):await pg.click(action('save'))
     await pg.wait_for_function("document.querySelector('#planCorpTable .plan-coef-status').textContent.length>0")
     ck(key+'_conflict_draft',await pg.locator(inputsel()).input_value()=='2.5' and bankrow(DEP)['expert_coef_corp']==4)
     await pg.click(action('cancel'))
     # Independent retail session, invalid draft, no-op save and compact controls.
     baseline_writes=len(posts)
     await pg.click(action('edit','retail'));await pg.locator(inputsel('retail')).fill('-1');await pg.click(action('save','retail'))
     ck(key+'_invalid_no_write',len(posts)==baseline_writes and await pg.locator(inputsel('retail')).input_value()=='-1')
     await pg.click(action('cancel','retail'));await pg.click(action('edit','retail'));await pg.click(action('save','retail'))
     ck(key+'_noop_no_write',len(posts)==baseline_writes)
     await pg.click(action('edit','retail'));await pg.locator(inputsel('retail')).fill('1.75')
     async with pg.expect_response(lambda resp:'/departments/coefficients' in resp.url):await pg.click(action('save','retail'))
     await pg.wait_for_selector(action('edit','retail'));ck(key+'_retail_save_isolated',bankrow(DEP)['expert_coef_retail']==1.75 and bankrow(DEP)['expert_coef_corp']==4)
     await pg.click(action('edit'))
     geometry=await pg.locator('#planCorpTable .plan-coef-actions').evaluate('''e=>{let p=e.closest('td').getBoundingClientRect(),a=[...e.children].map(c=>{let b=c.getBoundingClientRect();return {x:b.x,y:b.y,right:b.right,bottom:b.bottom,width:b.width,height:b.height}});return {p:{x:p.x,y:p.y,right:p.right,bottom:p.bottom},a,contained:a.every(b=>b.x>=p.x&&b.right<=p.right+1&&b.y>=p.y&&b.bottom<=p.bottom+36),overlap:a.length>1&&a[0].right>a[1].x}}''')
     ck(key+'_controls_contained',geometry['contained'] and not geometry['overlap'],geometry)
     await pg.click(action('cancel'));ck(key+'_no_js_errors',not errors,errors)
     report['cases'][key]={'styles':styles,'errors':errors,'posts':len(posts)}
     await ctx.close()
  from flask import session as flask_session
  user_id=db.user_create('coef_readonly_test','','user','Readonly test','')
  db.user_permissions_set(user_id,{'action.department.edit':False})
  roctx=await browser.new_context(viewport={'width':1440,'height':1000})
  cookie=app.session_interface.get_signing_serializer(app).dumps({'uid':user_id,'csrf':'readonly-csrf'})
  await roctx.add_cookies([{'name':app.config.get('SESSION_COOKIE_NAME','session'),'value':cookie,'url':B}])
  ropg=await roctx.new_page();await ropg.goto(B+'/',wait_until='networkidle');await ready(ropg)
  await ropg.locator('[data-tab="calendar"]').first.click();await ropg.wait_for_selector(inputsel())
  ck('readonly_user_no_edit_buttons',await ropg.locator('[data-coef-act]').count()==0)
  ck('readonly_user_inputs_locked',await ropg.locator(inputsel()).get_attribute('readonly') is not None)
  denied=await roctx.request.post(B+'/api/tracker/departments/coefficients',data={'direction':'corp','items':[{'id':DEP,'value':1,'expected_value':4}]},headers={'X-CSRF-Token':'readonly-csrf'})
  ck('readonly_user_server_403',denied.status==403,await denied.text())
  await roctx.close()
  await browser.close()
try:
 asyncio.run(main());report['status']='passed'
except Exception:
 report['status']='failed';report['traceback']=traceback.format_exc();print(report['traceback'],flush=True)
finally:
 srv.shutdown();report['source_unchanged']=hashlib.sha256(source.read_bytes()).hexdigest()==initial
 (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2));print('RESULT',report['status'],'CHECKS',len(report['checks']),flush=True)
if report['status']!='passed' or not report['source_unchanged']: raise SystemExit(1)
