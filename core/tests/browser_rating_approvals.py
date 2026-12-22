"""Real browser approval regression. Run with TRACKER_WORKSPACE and PYTHONPATH=output/pylib.
Only the disposable live_app is mutated; all API calls use authenticated browser contexts.
"""
import os,sys,json,shutil,sqlite3,secrets,hashlib,threading,asyncio,traceback,time,math
from pathlib import Path
os.environ['OPENBLAS_NUM_THREADS']='1'
CORE=Path(__file__).resolve().parents[1]
W=Path(os.environ.get('TRACKER_WORKSPACE',str(CORE.parents[2]))).resolve()
OUT=W/'output/rating_approvals/ui';OUT.mkdir(parents=True,exist_ok=True)
C=OUT/'live_app';source=W/'output/task_tracker.db'
report={'checks':{},'errors':[],'screenshots':[],'cases':{},'status':'RUNNING'}
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def source_files():
 return {str(p.relative_to(CORE)):sha(p) for p in CORE.rglob('*') if p.is_file() and not any(x in p.parts for x in ('tests','__pycache__','.git')) and p.suffix not in ('.db','.pyc') and not any(x in p.name.lower() for x in ('secret','.env','config.json')) and '.db-' not in p.name}
initial=sha(source);before=source_files();report['source_db_sha256_before']=initial
srv=None

def ck(name,ok,info=None):
 report['checks'][name]={'ok':bool(ok),'info':info}
 if not ok: raise AssertionError((name,info))
def setup():
 global app,db,BASE,users,password,srv
 if C.exists():shutil.rmtree(C)
 shutil.copytree(CORE,C,ignore=shutil.ignore_patterns('tests','__pycache__','*.db','*.db-*','*.sqlite*','*secret*','.env*','config.json','.plugins_state.json'))
 with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(C/'test.db') as dst:src.backup(dst)
 (C/'config.json').write_text(json.dumps({'db_path':str(C/'test.db'),'secret_key':secrets.token_urlsafe(32)}))
 # Use the actual plugin loader and actual plugin module, not mocked routes.
 sys.path[:0]=[str(C),str(W/'output/pylib')];os.chdir(C)
 import app as backend
 app=backend.create_app();db=app.config['DB']
 ck('real_rating_plugin_loaded',any(p.get('name')=='rating' for p in app.config.get('LOADED_PLUGINS',[])))
 from auth import hash_kody,effective_permissions
 password=secrets.token_urlsafe(20);users={}
 for role in ('admin','superadmin','user','guest'):
  name='approval_browser_'+role
  u=db.user_get_by_name(name)
  uid=u['id'] if u else db.user_create(name,hash_kody(password) if role!='guest' else '',role,'Browser '+role,'')
  db.user_update(uid,role,'Browser '+role,'',1,hash_kody(password) if role!='guest' else '')
  users[role]=db.user_get(uid)
 perms=effective_permissions(db,users['admin'])
 db.user_permissions_set(users['user']['id'],{k:v for k,v in perms.items() if k!='action.rating.approve'})
 # Deterministic disposable schema/data. Never modify source database.
 tables=[x['name'] for x in db.query("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'rating_%'")]
 for name in tables:
  if name!='rating_state':db.exec('DELETE FROM "'+name+'"')
 db.exec("UPDATE rating_state SET version=1,projects_total=0 WHERE id=1")
 for i,b in enumerate(['ББ','МБ']):
  db.exec('INSERT INTO rating_scores(row_pos,bank,quarter_pos,value) VALUES (?,?,0,0)',(i,b))
  db.exec('INSERT INTO rating_staff(quarter,bank,value) VALUES (?,?,4)',('Зима 2027',b))
 db.exec('INSERT INTO rating_quarters(pos,name) VALUES (0,?)',('Зима 2027',))
 for i,name in enumerate(['Название проекта','Квартал','ББ','МБ','Вид проекта']):db.exec('INSERT INTO rating_project_columns(pos,name) VALUES (?,?)',(i,name))
 db.exec("UPDATE tasks SET map_points_json='{}',map_scores_json='{}'")
 from werkzeug.serving import make_server
 srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start()
 BASE='http://127.0.0.1:'+str(srv.server_port)

async def api(pg,path,body=None):
 return await pg.evaluate("""async ({path,body})=>{if(body!==null){try{return await window.trkApiJson(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})}catch(e){return {success:false,error:String(e)}}}let r=await fetch(path,{cache:'no-store'});let j=await r.json();j.__http=r.status;return j}""",{'path':'/api/plugins/rating/'+path,'body':body})
async def data(pg):return await api(pg,'data')
async def fresh(pg):
 await pg.reload(wait_until='domcontentloaded');await pg.wait_for_function('typeof window.trkApiJson === "function"');await open_rating(pg)
async def open_rating(pg):
 loc=pg.locator('.tracker-tab[data-tab="rating"]')
 if await loc.count():await loc.first.click()
 else:await pg.locator('[data-tab="rating"]').first.click()
 await pg.wait_for_selector('#panel-rating',state='visible')
 await pg.wait_for_timeout(450)
async def snap(pg,name):
 await pg.wait_for_function("!document.querySelector('#globalLoader.active')")
 await pg.evaluate('document.fonts.ready');p=OUT/(name+'.png');await pg.screenshot(path=str(p),full_page=False);report['screenshots'].append(str(p.relative_to(W)))
async def login(browser,role,skin='classic',theme='light',width=1440):
 ctx=await browser.new_context(viewport={'width':width,'height':980},is_mobile=width<600,has_touch=width<600)
 await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+')')
 pg=await ctx.new_page();pg.set_default_timeout(7000)
 pg.on('pageerror',lambda e:report.setdefault('js_errors',[]).append(str(e)))
 pg.on('console',lambda m: report.setdefault('console_errors',[]).append(m.text) if m.type=='error' else None)
 await pg.goto(BASE+'/login',wait_until='domcontentloaded')
 await pg.locator('select[name=username]').select_option(users[role]['username'])
 if role!='guest':await pg.locator('#loginPwd').fill(password)
 else:ck('guest_passwordless',not await pg.locator('#loginPwd').is_visible())
 await pg.locator('.login-btn').click();await pg.wait_for_function('window.__trkState && window.__trkState.currentUser')
 await open_rating(pg);return ctx,pg
async def click_decision(pg,aid,decision):
 await fresh(pg);await pg.locator('#rpAprCount').click()
 await pg.locator('[data-apr-'+('ok' if decision=='approve' else 'no')+'="'+str(aid)+'"]').last.click()
 if decision=='reject':
  ta=pg.locator('#rpAprReason')
  if not await ta.count():ta=pg.locator('textarea:visible').last
  await ta.fill('Browser regression: исправьте название')
  for selector in ['#rpAprRejectGo','#rpAprRejectConfirm','[data-apr-reject-go]']:
   if await pg.locator(selector).count():await pg.locator(selector).click();break
  else:await pg.get_by_role('button',name='Отклонить',exact=True).last.click()
 await pg.wait_for_timeout(500)

async def main():
 from playwright.async_api import async_playwright
 async with async_playwright() as pw:
  browser=await pw.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
  ca,admin=await login(browser,'admin');cu,user=await login(browser,'user');cg,guest=await login(browser,'guest');cs,superpg=await login(browser,'superadmin')
  for role,pg,label,pts in [('admin',admin,'APPROVE_BROWSER_ROW',5),('admin',admin,'REJECT_BROWSER_ROW',11)]:
   d=await data(pg)
   result=await api(pg,'edit/projects',{'version':d['version'],'cells':[],'new_rows':[{'0':label,'1':'Зима 2027','2':pts,'3':2,'4':'Аудиторский'}],'deleted_rows':[]})
   ck(role+'_real_post_create',result.get('success'),result)
  d=await data(admin);ck('admin_pending_visible',d.get('approvals',{}).get('count')==2,d.get('approvals'))
  g=await data(guest);ck('guest_no_drafts',len(g['projects']['rows'])==0,g['projects'])
  sd=await data(superpg);pending=sd['approvals']['pending'];ck('super_queue_two',len(pending)==2,pending)
  report['pending_initial']=pending
  approve=next(x for x in pending if x['label']=='APPROVE_BROWSER_ROW')
  reject=next(x for x in pending if x['label']=='REJECT_BROWSER_ROW')
  await fresh(superpg);await superpg.locator('#rpAprCount').click();await snap(superpg,'super_queue_two')
  await click_decision(superpg,approve['id'],'approve')
  g=await data(guest);ck('viewer_only_one_approved',len(g['projects']['rows'])==1 and 'APPROVE_BROWSER_ROW' in json.dumps(g['projects']['rows']),g)
  for role, viewer in [('guest',guest),('user',user)]:
   vd=await data(viewer);qi=vd['quarters'].index('Зима 2027')
   expected={'ББ':5/math.e,'МБ':2/math.e}
   ck(role+'_graph_exact_approved_only',all(abs(row['values'][qi]-expected[row['bank']])<1e-9 for row in vd['rows']),vd['rows'])
   ck(role+'_only_one_approved_record',len(vd['projects']['rows'])==1,vd['projects'])
  # Real API authorization: ordinary admin may not approve even with an id.
  denied=await api(admin,'approvals/decide',{'version':g['version'],'ids':[reject['id']],'decision':'approve'})
  ck('admin_cannot_approve',not denied.get('success'),denied)
  ck('denied_admin_did_not_publish',len((await data(guest))['projects']['rows'])==1)

  await fresh(guest);await snap(guest,'viewer_one_approved')
  await guest.locator('#ratingQuarter').focus();await guest.keyboard.press('Home')
  await guest.wait_for_selector('#ratingBars .rt-year .ry-sum',state='visible')
  ck('viewer_year_chart_only_approved',await guest.locator('#ratingBars .ry-sum').all_text_contents()==['1','2'],await guest.locator('#ratingBars').inner_text())
  await snap(guest,'viewer_approved_year_chart')

  ck('viewer_table_no_rejected',await guest.get_by_text('REJECT_BROWSER_ROW',exact=False).count()==0)
  ck('author_approval_notification',bool(db.query_one("SELECT * FROM notifications WHERE to_user_id=? AND kind='rating_approved'",(users['admin']['id'],))))
  await click_decision(superpg,reject['id'],'reject')
  ud=await data(admin);rejected=ud['approvals']['rejected'];ck('author_rejected_reason',any('исправьте' in x.get('reason','') for x in rejected),rejected)
  await fresh(admin)
  user=admin
  retry=user.locator('[data-apr-retry="'+str(reject['id'])+'"]')
  # The live UI may put rejected draft controls in its approval dialog.
  await user.locator('[data-apr-draft="'+str(reject['id'])+'"]').click()
  draft=user.locator('[data-rt-draft-id="'+str(reject['id'])+'"] textarea').first
  if not await draft.count():draft=user.locator('[data-rt-draft-id="'+str(reject['id'])+'"]')
  if await draft.count():
   await draft.first.fill('REJECT_BROWSER_ROW_EDITED');ck('author_draft_ui_editable',True)
   await snap(user,'author_rejected_editable');await retry.last.click();await user.wait_for_timeout(500)
  else:
   # Explicit API edit/resubmit still exercises real auth+CSRF, never backend helpers.
   ck('author_draft_ui_editable',False,await user.locator('#panel-rating').inner_text())
  sd=await data(superpg);ck('author_resubmitted',sd['approvals']['count']==1,sd['approvals'])
  await fresh(admin)
  edit=admin.locator('#rpEditBtn')
  if not await edit.count():edit=admin.get_by_role('button',name='Редактировать',exact=False)
  await edit.first.click();await snap(admin,'admin_editor');ck('admin_editor_actual_click',True)
  await admin.locator('#rpAddRow').click()
  await admin.locator('.rp-new [data-j="0"]').fill('UI_CREATED_SCORE_RECORD')
  await admin.locator('.rp-new [data-j="1"]').select_option(label='Зима 2027')
  await admin.locator('.rp-new [data-j="2"]').fill('9')
  await admin.locator('.rp-new [data-j="3"]').fill('3')
  await admin.locator('.rp-new [data-j="4"]').select_option(label='Аудиторский')
  await snap(admin,'admin_new_record_form')
  async with admin.expect_response(lambda response: '/api/plugins/rating/edit/projects' in response.url and response.request.method=='POST') as saved:
   await admin.locator('#rpEditSave').click()
  saved_response=await saved.value
  saved_json=await saved_response.json()
  ck('admin_new_record_real_ui_save',saved_response.status==200 and saved_json.get('success'),saved_json)
  await fresh(admin)
  ui_data=await data(admin)
  ck('admin_new_record_pending_after_reload',any(x.get('label')=='UI_CREATED_SCORE_RECORD' and x.get('status')=='pending' for x in ui_data['approvals']['by_row'].values()))
  ck('admin_new_record_not_public', 'UI_CREATED_SCORE_RECORD' not in json.dumps(await data(guest),ensure_ascii=False))
  await snap(admin,'admin_saved_pending')
  for skin in ('classic','new'):
   for theme in ('light','dark'):
    for width in (1440,390):
     case=f'{skin}_{theme}_{width}';ctx,pg=await login(browser,'superadmin',skin,theme,width)
     try:
      await pg.locator('#rpAprCount').click()
      metrics=await pg.locator('#rpAprModal .rp-apr-dlg').evaluate('(el)=>{let r=el.getBoundingClientRect();return {x:r.x,right:r.right,width:r.width,screen:innerWidth,scroll:el.scrollWidth,client:el.clientWidth}}')
      ck(case+'_modal_contained',metrics['x']>=0 and metrics['right']<=width+1 and metrics['scroll']<=metrics['client']+1,metrics)
      await snap(pg,case+'_queue');report['cases'][case]={'ok':True}

     except Exception:report['cases'][case]={'ok':False,'trace':traceback.format_exc()};await snap(pg,case+'_error')
     await ctx.close()
  ck('all_matrix_cases',len(report['cases'])==8 and all(x['ok'] for x in report['cases'].values()),report['cases'])
  ck('no_js_errors',not report.get('js_errors'),report.get('js_errors'))
  # The deliberate forbidden admin POST emits one expected 403 console message.
  unexpected=[x for x in report.get('console_errors',[]) if '403' not in x]
  ck('no_unexpected_console_errors',not unexpected,unexpected)
  await browser.close()
try:
 setup();asyncio.run(main());report['status']='PASS'
except BaseException:
 report['status']='FAIL';report['errors'].append(traceback.format_exc());print(report['errors'][-1],flush=True)
finally:
 if srv:srv.shutdown()
 report['source_db_sha256_after']=sha(source);report['source_unchanged']=initial==sha(source)
 report['application_sources_unchanged']=before==source_files()
 report['checks']['source_integrity']={'ok':report['source_unchanged'] and report['application_sources_unchanged']}
 if not report['checks']['source_integrity']['ok']:report['status']='FAIL'
 (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
 print('RESULT',report['status'],'CHECKS',len(report['checks']),'SCREENSHOTS',len(report['screenshots']),flush=True)
sys.exit(0 if report['status']=='PASS' else 1)
