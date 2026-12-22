"""Real browser check: every tracker tab obeys the access card (desktop 1440).

Flow is the user's one: admin unchecks boxes in the real access card (/settings) -> the user/guest logs in ->
only the allowed tabs are visible. Covers «Текущая загрузка» (JS-built, plugin.gantt.use), «Сотрудники ▾ Отсутствия»
(tab.vacations), «Рейтинг и загрузка ТБ» (tab.rating), the no-access panel and the 403 of the rating API.
TAB_ACCESS_CORE=<dir> runs the same checks against another core tree (negative control on the old commit).
Uses a disposable copy of TRACKER_TEST_SOURCE_DB; the source DB is never written. Run with PYTHONPATH=output/pylib.
"""
import os,sys,json,shutil,sqlite3,secrets,hashlib,threading,asyncio,traceback
from pathlib import Path
os.environ['OPENBLAS_NUM_THREADS']='1'
CORE=Path(__file__).resolve().parents[1]
SRC=Path(os.environ.get('TAB_ACCESS_CORE') or CORE).resolve()
W=Path(os.environ.get('TRACKER_WORKSPACE',str(CORE.parents[2]))).resolve()
OUT=Path(os.environ.get('TRACKER_TEST_OUTPUT_DIR') or W/'output/tab_access/ui');OUT.mkdir(parents=True,exist_ok=True)
C=OUT/'live_app';source=Path(os.environ.get('TRACKER_TEST_SOURCE_DB') or W/'output/task_tracker.db')
report={'checks':{},'screenshots':[],'core':str(SRC),'status':'RUNNING','js_errors':[],'console_errors':[]}
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
SHA0=sha(source);report['source_db_sha256_before']=SHA0
def ck(name,ok,info=None):
 report['checks'][name]={'ok':bool(ok),'info':info}
 if not ok: raise AssertionError((name,info))
srv=None
def setup():
 global app,db,BASE,users,password,srv
 if C.exists():shutil.rmtree(C)
 shutil.copytree(SRC,C,ignore=shutil.ignore_patterns('tests','__pycache__','*.db','*.db-*','*.sqlite*','*secret*','.env*','config.json','.plugins_state.json'))
 with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(C/'test.db') as dst:src.backup(dst)
 (C/'config.json').write_text(json.dumps({'db_path':str(C/'test.db'),'secret_key':secrets.token_urlsafe(32)}))
 sys.path[:0]=[str(C),str(W/'output/pylib')];os.chdir(C)
 import app as backend
 app=backend.create_app();db=app.config['DB']
 ck('real_rating_plugin_loaded',any(p.get('name')=='rating' for p in app.config.get('LOADED_PLUGINS',[])))
 from auth import hash_kody
 password=secrets.token_urlsafe(20);users={}
 for role in ('admin','superadmin','user','guest'):
  name='tabs_browser_'+role;u=db.user_get_by_name(name)
  uid=u['id'] if u else db.user_create(name,hash_kody(password) if role!='guest' else '',role,'Browser '+role,'')
  db.user_update(uid,role,'Browser '+role,'',1,hash_kody(password) if role!='guest' else '')
  users[role]=db.user_get(uid)
 from werkzeug.serving import make_server
 srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start()
 BASE='http://127.0.0.1:'+str(srv.server_port)
VIEW_JS="""()=>{const vis=e=>{if(!e)return false;const r=e.getBoundingClientRect(),cs=getComputedStyle(e);return r.width>0&&r.height>0&&cs.visibility!=='hidden'&&cs.display!=='none'};
 const top=[...document.querySelectorAll('.tracker-tabs > *')].filter(vis).map(e=>{const b=e.matches('.tracker-tab-menu')?e.querySelector('.tracker-tab'):e;return b.textContent.replace(/\\s+/g,'').trim()});
 const drop=[...document.querySelectorAll('#employeesTabDropdown [data-target-tab]')].map(e=>e.getAttribute('data-target-tab'));
 const panels=[...document.querySelectorAll('.tracker-panel')].filter(vis).map(p=>p.id);
 const na=document.getElementById('panel-noaccess');
 const S=window.__trkState||{};
 return {top,drop,panels,gantt_tabs:document.querySelectorAll('[data-tab-plugin="gantt"]').length,noaccess:vis(na)?na.innerText.trim():'',active:window.TRK_ACTIVE_TAB,
  tabs_bar_visible:vis(document.querySelector('.tracker-tabs')),vac_banks:document.querySelectorAll('#vacBanksList .vac-bank-item').length,state_deps:Object.keys(S.departments||{}).length}}"""
async def login(br,role,skin='classic',theme='light'):
 ctx=await br.new_context(viewport={'width':1440,'height':900})
 await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+')')
 pg=await ctx.new_page();pg.set_default_timeout(20000)
 pg.on('pageerror',lambda e:report['js_errors'].append(role+': '+str(e)))
 pg.on('console',lambda m: report['console_errors'].append(role+': '+m.text) if m.type=='error' else None)
 await pg.goto(BASE+'/login',wait_until='domcontentloaded')
 await pg.locator('select[name=username]').select_option(users[role]['username'])
 if role!='guest':await pg.locator('#loginPwd').fill(password)
 await pg.locator('.login-btn').click();await pg.wait_for_url(BASE+'/')
 await pg.wait_for_function('window.__trkState && window.__trkState.currentUser')
 return ctx,pg
async def snap(pg,name):
 await pg.evaluate('document.fonts.ready');p=OUT/(name+'.png');await pg.screenshot(path=str(p));report['screenshots'].append(str(p.relative_to(W)))
async def card(br,target,keep,shot=None,skin='classic',theme='light'):
 ctx,pg=await login(br,'admin',skin,theme)
 await pg.goto(BASE+'/settings',wait_until='domcontentloaded');await pg.wait_for_selector('#usersList .settings-user')
 row=pg.locator('#usersList .settings-user[data-id="%s"]'%users[target]['id']);await row.click();await pg.wait_for_timeout(300)
 if not await pg.locator('#userModal.active').count():await row.locator('[data-act="edit"]').click()
 await pg.wait_for_selector('#userModal.active')
 items=await pg.evaluate("""(keep)=>{const g=[...document.querySelectorAll('#permsTree .perms-group')].find(g=>/Вкладки/.test(g.querySelector('.perms-group-title').textContent));
  const inp=[...g.querySelectorAll('input[data-perm]')];inp.forEach(i=>{const want=keep.includes(i.dataset.perm);if(i.checked!==want)i.click();});
  g.scrollIntoView({block:'start'});return inp.map(i=>[i.dataset.perm,i.parentElement.textContent.trim(),i.checked])}""",list(keep))
 if shot:await pg.wait_for_timeout(200);await snap(pg,shot)
 async with pg.expect_response(lambda x:'/api/settings/users/save' in x.url) as rr:await pg.locator('#saveUserBtn').click()
 resp=await (await rr.value).json();await ctx.close()
 stored={r['perm_key']:bool(r['allowed']) for r in db.query('SELECT perm_key,allowed FROM user_permissions WHERE user_id=?',(users[target]['id'],))}
 ck('card_saved_%s_%s'%(target,'+'.join(keep) or 'none'),resp.get('success') and all(stored.get(k)==(k in keep) for k,_,_ in items),{'resp':resp})
 return items
async def view(br,role,shot,skin='classic',theme='light'):
 ctx,pg=await login(br,role,skin,theme)
 await pg.wait_for_timeout(2600)  # buildGanttTab runs again at 600 and 1500 ms
 v=await pg.evaluate(VIEW_JS)
 v['rating_api']=await pg.evaluate("fetch('/api/plugins/rating/data',{credentials:'same-origin'}).then(r=>r.status)")
 if 'panel-rating' in v['panels']:
  await pg.wait_for_selector('#ratingProjectsScroll tbody tr',timeout=20000);await pg.wait_for_timeout(400)
  v['rating_rows']=await pg.locator('#ratingProjectsScroll tbody tr').count()
 await snap(pg,shot);await ctx.close();return v
def publish_all():
 # guest sees published rows only; the real DB starts with every row pending, so the superadmin approves them all
 c=app.test_client()
 with c.session_transaction() as s:s['uid']=users['superadmin']['id'];s['csrf']='tabs-csrf'
 D=c.get('/api/plugins/rating/data').get_json();ids=[x['id'] for x in (D.get('approvals') or {}).get('pending',[])]
 res=c.post('/api/plugins/rating/approvals/decide',json={'version':D['version'],'ids':ids,'decision':'approve','reason':''},headers={'X-CSRF-Token':'tabs-csrf'}).get_json()
 report['published']={'ids':len(ids),'success':res.get('success'),'error':res.get('error')}
 return len(ids) if res.get('success') else 0
async def main():
 from playwright.async_api import async_playwright
 async with async_playwright() as p:
  br=await p.chromium.launch(args=['--no-sandbox'])
  items=await card(br,'user',(),shot='card_user_none_classic_light')
  labels=[x[1] for x in items]
  ck('card_lists_rating_and_vacations','🏆 Рейтинг и загрузка ТБ' in labels and '🌞 Сотрудники: отсутствия' in labels and len(items)==11,labels)
  v=await view(br,'user','noaccess_user_classic_light')
  ck('user_none_no_visible_tabs',v['top']==[] and v['gantt_tabs']==0,v)
  ck('user_none_noaccess_panel','Нет доступных вкладок' in v['noaccess'] and v['panels']==['panel-noaccess'] and not v['tabs_bar_visible'],v)
  ck('user_none_rating_api_403',v['rating_api']==403,v['rating_api'])
  await card(br,'guest',(),skin='new',theme='dark',shot='card_guest_none_new_dark')
  v=await view(br,'guest','noaccess_guest_new_dark','new','dark')
  ck('guest_none_no_visible_tabs',v['top']==[] and v['gantt_tabs']==0 and 'Нет доступных вкладок' in v['noaccess'] and not v['tabs_bar_visible'],v)
  ck('guest_none_rating_api_403',v['rating_api']==403,v['rating_api'])
  ck('published_rows_for_guest',publish_all()>0)
  await card(br,'guest',('tab.rating',))
  for skin,theme in (('new','light'),('classic','dark')):
   v=await view(br,'guest','rating_only_guest_%s_%s'%(skin,theme),skin,theme)
   ck('guest_rating_only_%s_%s'%(skin,theme),v['top']==['🏆Рейтинги загрузка ТБ'.replace(' ','')] and v['panels']==['panel-rating'] and v.get('rating_rows',0)>0 and v['rating_api']==200 and not v['noaccess'] and v['tabs_bar_visible'],v)
  await card(br,'user',('tab.vacations',))
  v=await view(br,'user','vacations_only_user_classic_light')
  ck('user_vacations_only',v['top']==['👥Сотрудники▾'] and v['drop']==['vacations'] and v['panels']==['panel-vacations'] and v['active']=='vacations' and v['rating_api']==403 and v['tabs_bar_visible'] and v['state_deps']>0 and v['vac_banks']==v['state_deps'],v)
  await card(br,'user',('tab.tasks','plugin.gantt.use'))
  v=await view(br,'user','tasks_gantt_user_new_dark','new','dark')
  ck('user_tasks_and_gantt',v['top']==['🗺️Картапроверок','📅Текущаязагрузка','✅Завершенные'] and v['gantt_tabs']==1 and v['panels']==['panel-tasks'],v)
  await card(br,'user',('tab.tasks',))
  v=await view(br,'user','tasks_only_user_classic_light')
  ck('user_tasks_without_gantt',v['top']==['🗺️Картапроверок','✅Завершенные'] and v['gantt_tabs']==0,v)
  await br.close()
 bad=[e for e in report['console_errors'] if '403' not in e]
 ck('no_js_errors',not report['js_errors'] and not bad,{'js':report['js_errors'],'console':bad})
try:
 setup();asyncio.run(main());report['status']='PASS'
except Exception:
 report['status']='FAIL';report['error']=traceback.format_exc()[-3000:]
finally:
 try:srv and srv.shutdown()
 except Exception:pass
 report['source_db_sha256_after']=sha(source);report['source_db_unchanged']=report['source_db_sha256_after']==SHA0
 os.chdir(W);shutil.rmtree(C,ignore_errors=True)
 (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=1,default=str))
 print(json.dumps({'status':report['status'],'checks':{k:v['ok'] for k,v in report['checks'].items()},'error':report.get('error','')[-1500:],'sha_same':report['source_db_unchanged']},ensure_ascii=False))
 sys.exit(0 if report['status']=='PASS' and report['source_db_unchanged'] else 1)
