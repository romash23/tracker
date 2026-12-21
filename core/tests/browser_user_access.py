"""Real-login regression on disposable Flask/SQLite. No mocked application routes.
TRACKER_WORKSPACE required; TRACKER_TEST_SOURCE_DB optional read-only backup.
Run python core/tests/browser_user_access.py; artifacts output/user_access/ui.
"""
import os,sys,json,shutil,sqlite3,secrets,hashlib,threading,asyncio,logging,contextlib,io
from pathlib import Path
os.environ['OPENBLAS_NUM_THREADS']='1'
CORE=Path(__file__).resolve().parents[1]
W=Path(os.environ['TRACKER_WORKSPACE']).resolve()
OUT=Path(os.environ.get('TRACKER_ACCESS_OUTPUT',str(W/'output/user_access/ui'))).resolve()
OUT.mkdir(parents=True,exist_ok=True)
C=OUT/'live_app'
if C.exists(): shutil.rmtree(C)
shutil.copytree(CORE,C,ignore=shutil.ignore_patterns('__pycache__','*.db','*.db-*','.plugins_state.json','.env','.env.*'))
source=Path(os.environ.get('TRACKER_TEST_SOURCE_DB',str(W/'output/task_tracker.db')))
initial=hashlib.sha256(source.read_bytes()).hexdigest() if source.is_file() else None
if initial:
 with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(C/'test.db') as dst: src.backup(dst)
(C/'config.json').write_text(json.dumps({'db_path':str(C/'test.db'),'secret_key':secrets.token_urlsafe(32)}))
sys.path[:0]=[str(C),str(W/'output/pylib'),str(W/'output/test_vendor')]
os.chdir(C)
logging.disable(logging.CRITICAL)
with contextlib.redirect_stdout(io.StringIO()):
 import app as backend
 backend.load_plugins=lambda *a,**k:[]
 app=backend.create_app()
db=app.config['DB']
from auth import hash_kody
password=secrets.token_urlsafe(24)
a=db.query_one("SELECT * FROM users WHERE role='admin' AND is_active=1 ORDER BY id LIMIT 1")
if not a:
 aid=db.user_create('test_admin',hash_kody(password),'admin','Администратор тестового стенда','')
 a=db.user_get(aid)
db.exec('UPDATE users SET kody_hash=? WHERE id=?',(hash_kody(password),a['id']))
guest=db.query_one("SELECT * FROM users WHERE role='guest' AND is_active=1")
_pv=[r['id'] for r in db.query("SELECT id FROM tasks WHERE status='active' AND COALESCE(task_kind,'audit')!='other' ORDER BY id LIMIT 4")]
RETAIL=dict(zip(_pv,['ПВР_2027','ПВР_розн','Применение ПВР 2026','Кредитование ММБ']))
for _tid,_pk in RETAIL.items(): db.exec("UPDATE tasks SET task_type='розничная',pocket=? WHERE id=?",(_pk,_tid))
from werkzeug.serving import make_server
srv=make_server('127.0.0.1',0,app,threaded=True)
threading.Thread(target=srv.serve_forever,daemon=True).start()
B='http://127.0.0.1:'+str(srv.server_port)
from playwright.async_api import async_playwright
report={'checks':{},'cases':{},'errors':[],'screenshots':[],'source_sha256':initial}
def ck(name,ok,info=None):
 report['checks'][name]={'ok':bool(ok),'info':info}
 assert ok,(name,info)
async def wait(pg):
 await pg.wait_for_function("!document.querySelector('#globalLoader.active')")
 await pg.wait_for_load_state('networkidle')
async def login(pg,name,pwd=''):
 await pg.goto(B+'/login',wait_until='domcontentloaded')
 await pg.locator('select[name=username]').select_option(name)
 if pwd: await pg.locator('#loginPwd').fill(pwd)
 async with pg.expect_navigation(wait_until='domcontentloaded'):
  await pg.locator('.login-btn').click()
 await pg.wait_for_function("window.__trkState && window.__trkState.currentUser")
 await wait(pg)
async def logout(pg):
 await pg.evaluate("document.querySelector('form[action=\"/logout\"]').requestSubmit()")
 await pg.wait_for_url('**/login')
async def settings(pg):
 await pg.goto(B+'/settings',wait_until='domcontentloaded')
 await pg.wait_for_selector('#usersList .settings-user')
 await wait(pg)
async def snap(pg,case,name):
 await wait(pg);await pg.evaluate('document.fonts.ready')
 # A save resolves before modal/card transitions; screenshots must wait for them.
 await pg.evaluate("Promise.all(document.getAnimations().filter(a => a.effect && a.effect.getComputedTiming().iterations !== Infinity).map(a => a.finished.catch(()=>{})))")
 path=OUT/(case+'_'+name+'.png')
 await pg.screenshot(path=str(path),full_page=False)
 report['screenshots'].append(str(path.relative_to(W)))
async def state(pg):
 return await pg.evaluate("fetch('/api/tracker/state',{cache:'no-store'}).then(r=>r.json())")
async def save(pg):
 async with pg.expect_response(lambda x:'/api/settings/users/save' in x.url and x.request.method=='POST') as rr:
  await pg.locator('#saveUserBtn').click()
 resp=await rr.value;j=await resp.json()
 ck('save_'+str(len(report['checks'])),resp.status==200 and j.get('success'),j)
 await pg.wait_for_selector('#userModal.active',state='hidden')
 await wait(pg)
 return j
async def main():
 async with async_playwright() as pw:
  browser=await pw.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
  for skin in ['classic','new']:
   for theme in ['light','dark']:
    for width in [1440,390]:
     case=f'{skin}_{theme}_{width}'
     print('CASE',case,flush=True)
     # Reset fixture role only, to exercise first-super bootstrap in each isolated browser.
     db.exec("UPDATE users SET role='admin',is_active=1 WHERE id=?",(a['id'],))
     ctx=await browser.new_context(viewport={'width':width,'height':980},is_mobile=width<600,has_touch=width<600)
     await ctx.add_init_script(f"localStorage.setItem('reestr_ui_skin',{json.dumps(skin)});localStorage.setItem('reestr_tracker_theme',{json.dumps(theme)})")
     pg=await ctx.new_page();errs=[]
     pg.on('pageerror',lambda e:errs.append(str(e)))
     for n in range(2):
      await login(pg,guest['username'])
      j=await state(pg)
      ck(case+'_guest_'+str(n),j['current_user']['role']=='guest' and not j['permissions']['action.task.edit'])
      await logout(pg)
      label=await pg.locator('select[name=username] option').filter(has_text=a['display_name']).first.text_content()
      ck(case+'_admin_login_label_'+str(n),'только просмотр' not in label,label.strip())
      await login(pg,a['username'],password)
      j=await state(pg)
      ck(case+'_admin_'+str(n),j['current_user']['role']=='admin' and j['permissions']['action.task.edit'] and not j['permissions']['action.rating.approve'])
      if n==0: await logout(pg)
     await settings(pg)
     await pg.locator(f'#usersList .settings-user[data-id="{a["id"]}"]').click()
     await pg.wait_for_selector('#userModal.active')
     ck(case+'_admin_auto',await pg.locator('#permsTree input').count()==0 and not await pg.locator('#permsWrap').is_visible())
     ck(case+'_self_guest_disabled',await pg.locator('#user_role option[value=guest]').is_disabled())
     ck(case+'_self_active_disabled',await pg.locator('#user_is_active').is_disabled())
     ck(case+'_bootstrap_enabled',not await pg.locator('#user_role option[value=superadmin]').is_disabled())
     await snap(pg,case,'admin')
     await pg.locator('#user_role').select_option('superadmin')
     await save(pg)
     await pg.locator(f'#usersList .settings-user[data-id="{a["id"]}"]').click()
     ck(case+'_super_auto',not await pg.locator('#permsWrap').is_visible() and await pg.locator('#permsTree input').count()==0)
     ck(case+'_super_hint','согласование' in await pg.locator('#userRoleHint').inner_text())
     await snap(pg,case,'superadmin')
     await pg.locator('#userModal [data-close=userModal]').click()
     j=await state(pg);ck(case+'_super_approval',j['current_user']['role']=='superadmin' and j['permissions']['action.rating.approve'])
     # Супер-администратор создаёт задачи как admin; фильтр «без ПВР» понимает любые карманы с «ПВР».
     await pg.goto(B+'/',wait_until='domcontentloaded');await wait(pg)
     await pg.locator('.tracker-tab[data-tab=tasks]').first.click()
     await pg.wait_for_selector('#kpDirSeg')
     await pg.locator('#tskViewSeg [data-view=list]').click();await pg.wait_for_timeout(300)
     async def dir_ids(d):
      await pg.locator(f'#kpDirSeg [data-dir={d}]').click();await pg.wait_for_timeout(250)
      return set(await pg.eval_on_selector_all('#tasksFullList tr.kp-row','els=>els.map(e=>e.dataset.id)'))
     all_ids=await dir_ids('all')
     ck(case+'_pvr_fixture_visible',set(RETAIL)<=all_ids,sorted(set(RETAIL)-all_ids))
     ck(case+'_retail_with_pvr',await dir_ids('retail_pvr')==set(RETAIL))
     ck(case+'_retail_without_pvr',await dir_ids('retail_no_pvr')=={k for k,v in RETAIL.items() if 'ПВР' not in v.upper()})
     await snap(pg,case,'map_no_pvr')
     await dir_ids('retail_no_pvr')
     ck(case+'_corp_excludes_retail',not (await dir_ids('corp'))&set(RETAIL))
     await dir_ids('all')
     # «➕ Новая» в тулбаре скрыт стилем PATCH 33 для всех ролей; создание задачи идёт через FAB #tskFabBtn.
     await pg.wait_for_selector('#tskFabBtn',state='attached',timeout=5000)
     ck(case+'_super_new_task_btn',await pg.locator('#tskFabBtn').is_visible())
     ck(case+'_super_import_btn',await pg.locator('#mapImportBtn').count()==1)
     await pg.locator('#tskFabBtn').click()
     await pg.wait_for_selector('#taskKindModal.active',timeout=5000)
     ck(case+'_super_kind_chooser',await pg.locator('#taskKindModal.active').count()==1)
     await snap(pg,case,'super_new_task')
     await settings(pg)
     await pg.locator('#addUserBtn').click()
     await pg.locator('#user_role').select_option('user')
     ck(case+'_approval_not_configurable',await pg.locator('#permsTree [data-perm="action.rating.approve"]').count()==0)
     name='test_'+case
     await pg.locator('#user_username').fill(name)
     await pg.locator('#user_display_name').fill('Сотрудник '+case)
     await pg.locator('#user_kody').fill(password)
     await snap(pg,case,'employee_permissions')
     created=await save(pg)
     db.exec('INSERT OR REPLACE INTO user_permissions (user_id,perm_key,allowed) VALUES (?,?,?)',(created['id'],'plugin.capacity.use',0))
     await settings(pg)
     await pg.locator(f'#usersList .settings-user[data-id="{created["id"]}"]').click()
     ck(case+'_edit_id',await pg.locator('#user_id').input_value()==str(created['id']))
     await pg.locator('#user_display_name').fill('Сотрудник: обновлено')
     await save(pg)
     updated=db.user_get(created['id']);ck(case+'_edited',updated['display_name']=='Сотрудник: обновлено' and updated['role']=='user')
     ck(case+'_hidden_permission_preserved',not db.user_permissions(created['id'])['plugin.capacity.use'])
     await pg.locator(f'#usersList .settings-user[data-id="{guest["id"]}"]').click()
     ck(case+'_guest_pwd_hidden',not await pg.locator('#userPwdGroup').is_visible())
     ck(case+'_guest_actions_disabled',await pg.locator('#permsTree input[data-perm^="action."]:not(:disabled)').count()==0)
     await snap(pg,case,'guest_permissions')
     await pg.locator('#userModal [data-close=userModal]').click()
     await pg.locator('.settings-tab[data-tab=audit]').click()
     await pg.wait_for_selector('#auditList .audit-row')
     ck(case+'_audit_actor',a['username'] in await pg.locator('#auditList').inner_text())
     ck(case+'_audit_metadata',bool(db.query_one("SELECT details FROM audit_log WHERE entity='user' AND entity_id=? AND kind='update'",(str(created['id']),))))
     ck(case+'_no_js_errors',not errs,errs)
     report['cases'][case]={'js_errors':errs,'admin_tabs':len((await pg.locator('.settings-tab').all()))}
     report['errors'].extend(errs)
     await ctx.close()
  await browser.close()
try:
 asyncio.run(main())
finally:
 srv.shutdown()
 report['source_unchanged']=initial is None or hashlib.sha256(source.read_bytes()).hexdigest()==initial
 (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
print('PASS',len(report['checks']),'checks; source unchanged',report['source_unchanged'],flush=True)
assert report['source_unchanged'] and not report['errors']
