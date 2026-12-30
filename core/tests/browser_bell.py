"""Real browser check of the header bell (desktop 1440, classic/new x light/dark).

Bug: notifications (task_card.js) and the reminders plugin painted the same #trkBellDrop. The reminders fetch
finishes later and replaced the list, so right after start the bell showed «Напоминания» instead of the user's
notifications until the 30 s refresh; reminders were built from every audit, so a user/guest saw other people's
audits. Expected now: one dropdown, notifications on top, reminders in their own #trkBellRemind section;
admin/superadmin get every reminder, a user only audits he works on, a guest none.
BELL_CORE=<dir> runs the same checks against another core tree (negative control on the old commit).
Uses a disposable copy of TRACKER_TEST_SOURCE_DB; the source DB is never written. Run with PYTHONPATH=output/pylib.
"""
import os,sys,json,shutil,sqlite3,secrets,hashlib,threading,asyncio,traceback,time
from pathlib import Path
os.environ['OPENBLAS_NUM_THREADS']='1'
CORE=Path(__file__).resolve().parents[1]
SRC=Path(os.environ.get('BELL_CORE') or CORE).resolve()
W=Path(os.environ.get('TRACKER_WORKSPACE',str(CORE.parents[2]))).resolve()
OUT=Path(os.environ.get('TRACKER_TEST_OUTPUT_DIR') or W/'output/bell/ui');OUT.mkdir(parents=True,exist_ok=True)
C=OUT/'live_app';source=Path(os.environ.get('TRACKER_TEST_SOURCE_DB') or W/'output/task_tracker.db')
report={'checks':{},'screenshots':[],'core':str(SRC),'status':'RUNNING','js_errors':[],'console_errors':[]}
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
SHA0=sha(source);report['source_db_sha256_before']=SHA0
def ck(name,ok,info=None):
 report['checks'][name]={'ok':bool(ok),'info':info}
 if not ok: raise AssertionError((name,info))
srv=None
def client(uid):
 c=app.test_client()
 with c.session_transaction() as s:s['uid']=uid;s['csrf']='bell-csrf'
 return c
H={'X-CSRF-Token':'bell-csrf'}
def setup():
 global app,db,BASE,users,password,srv,marker,assigned,all_names
 if C.exists():shutil.rmtree(C)
 shutil.copytree(SRC,C,ignore=shutil.ignore_patterns('tests','__pycache__','*.db','*.db-*','*.sqlite*','*secret*','.env*','config.json','.plugins_state.json'))
 with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(C/'test.db') as dst:src.backup(dst)
 (C/'config.json').write_text(json.dumps({'db_path':str(C/'test.db'),'secret_key':secrets.token_urlsafe(32)}))
 sys.path[:0]=[str(C),str(W/'output/pylib')];os.chdir(C)
 import app as backend
 app=backend.create_app();db=app.config['DB']
 names=[p.get('name') for p in app.config.get('LOADED_PLUGINS',[])]
 ck('real_plugins_loaded','reminders' in names and 'rating' in names,names)
 from auth import hash_kody
 password=secrets.token_urlsafe(20);users={}
 emp=db.query_one('SELECT id,name FROM employees WHERE COALESCE(fired,0)=0 ORDER BY id LIMIT 1')
 for role,real,eid in (('admin','admin',''),('superadmin','superadmin',''),('user','user',''),('linked','user',emp['id']),('guest','guest','')):
  name='bell_'+role;u=db.user_get_by_name(name)
  uid=u['id'] if u else db.user_create(name,hash_kody(password) if real!='guest' else '',real,'Bell '+role,eid)
  db.user_update(uid,real,'Bell '+role,eid,1,hash_kody(password) if real!='guest' else '')
  users[role]=db.user_get(uid)
 ck('linked_user_has_employee',users['linked'].get('employee_id')==emp['id'],users['linked'].get('employee_id'))
 # real overdue audits of the DB; the linked user works on exactly one of them
 rem=client(users['admin']['id']).get('/api/plugins/reminders/me').get_json()['items']
 all_names=sorted({x['task_name'] for x in rem})
 ck('real_reminders_present',len(rem)>=2,len(rem))
 assigned=rem[0]
 db.exec('INSERT OR IGNORE INTO task_assignees (task_id,employee_id) VALUES (?,?)',(assigned['task_id'],emp['id']))
 report['reminders_admin']=len(rem);report['assigned']=assigned['task_name']
 # admin's rating record rejected by the superadmin -> notification to the admin only
 marker='BELL_REASON_'+secrets.token_hex(3)
 ca=client(users['admin']['id']);cs=client(users['superadmin']['id'])
 ver=ca.get('/api/plugins/rating/data').get_json()['version']
 r1=ca.post('/api/plugins/rating/edit/projects',json={'version':ver,'new_rows':[{'0':'BELL_ROW','1':'Зима 2027','2':3}]},headers=H).get_json()
 ck('admin_record_saved',r1.get('success'),r1)
 D=cs.get('/api/plugins/rating/data').get_json()
 aid=[x['id'] for x in (D.get('approvals') or {}).get('pending',[]) if 'BELL_ROW' in json.dumps(x,ensure_ascii=False)]
 res=cs.post('/api/plugins/rating/approvals/decide',json={'version':D['version'],'ids':aid,'decision':'reject','reason':marker},headers=H).get_json()
 ck('superadmin_rejected',res.get('success') and len(aid)==1,{'ids':aid,'res':res.get('error')})
 for role in ('user','linked'):
  db.exec("INSERT INTO notifications (ts,to_user_id,from_user_id,from_username,kind,message,status,read_at) VALUES (datetime('now'),?,?,?,?,?,?,'')",
          (users[role]['id'],users['admin']['id'],'bell_admin','info','BELL_FOR_'+role.upper(),'info'))
 from werkzeug.serving import make_server
 srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start()
 BASE='http://127.0.0.1:'+str(srv.server_port)
BELL_JS="""()=>{const d=document.getElementById('trkBellDrop'),r=document.getElementById('trkBellRemind');
 const items=r?[...r.querySelectorAll('.trk-bell-item')].map(e=>(e.querySelector('.trk-bell-name')||e).textContent.trim()):[];
 const notif=d?[...d.querySelectorAll('.trk-bell-item[data-nid]')].map(e=>(e.querySelector('.trk-bell-name')||e).textContent.trim()):[];
 const heads=d?[...d.querySelectorAll('.trk-bell-head')].map(e=>e.textContent.replace(/\\s+/g,' ').trim()):[];
 const cnt=document.getElementById('trkBellCount');
 return {open:!!d&&d.style.display!=='none',text:d?d.innerText:'',heads,notif,remind:items,remindSection:!!r,
  first:heads[0]||'',count:cnt&&cnt.style.display!=='none'?cnt.textContent:''}}"""
async def snap(pg,name):
 await pg.evaluate('document.fonts.ready');p=OUT/(name+'.png');await pg.screenshot(path=str(p));report['screenshots'].append(str(p.relative_to(W)))
async def bell(br,role,skin,theme,shot=None):
 ctx=await br.new_context(viewport={'width':1440,'height':900})
 await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+')')
 pg=await ctx.new_page();pg.set_default_timeout(20000)
 pg.on('pageerror',lambda e:report['js_errors'].append(role+': '+str(e)))
 pg.on('console',lambda m: report['console_errors'].append(role+': '+m.text) if m.type=='error' else None)
 await pg.goto(BASE+'/login',wait_until='domcontentloaded')
 await pg.locator('select[name=username]').select_option(users[role]['username'])
 if role!='guest':await pg.locator('#loginPwd').fill(password)
 t0=time.time()
 await pg.locator('.login-btn').click();await pg.wait_for_url(BASE+'/')
 await pg.wait_for_function("(()=>{const d=document.getElementById('trkBellDrop');return d&&d.querySelector('.trk-bell-head')})()")
 try:  # the reminders plugin boots only with tab.tasks/tab.calendar; the old code has no __trkRemindItems at all
  await pg.wait_for_function('window.__trkRemindItems!==undefined',timeout=10000);loaded=True
 except Exception:
  loaded=False
 await pg.wait_for_timeout(500)
 ready=round(time.time()-t0,2)
 api=await pg.evaluate("fetch('/api/plugins/reminders/me',{credentials:'same-origin'}).then(r=>r.json())")
 await pg.locator('#trkBell').click();await pg.wait_for_timeout(300)
 v=await pg.evaluate(BELL_JS);v['ready_s']=ready;v['reminders_loaded']=loaded;v['api_scope']=api.get('scope');v['api_items']=len(api.get('items') or [])
 if shot:await snap(pg,shot)
 # both sources refresh again (focus -> notifications, plugin repaint -> reminders): neither may wipe the other
 await pg.evaluate("window.dispatchEvent(new Event('focus'))");await pg.wait_for_timeout(900)
 await pg.evaluate("window.__trkRemindRender && window.__trkRemindRender()");await pg.wait_for_timeout(200)
 v['after']=await pg.evaluate(BELL_JS)
 await ctx.close();report.setdefault('cases',{})['%s_%s_%s'%(role,skin,theme)]=v;return v
async def main():
 from playwright.async_api import async_playwright
 async with async_playwright() as p:
  br=await p.chromium.launch(args=['--no-sandbox'])
  for skin,theme in (('classic','light'),('new','dark')):
   v=await bell(br,'admin',skin,theme,'bell_admin_%s_%s'%(skin,theme))
   tag='admin_%s_%s'%(skin,theme)
   ck(tag+'_notification_in_bell',v['open'] and marker in v['text'] and v['first'].startswith('Уведомления'),{'heads':v['heads'],'notif':v['notif'][:3]})
   ck(tag+'_reminders_section',sorted(set(v['remind']))==all_names and any(h.startswith('Напоминания') for h in v['heads']),{'remind':v['remind'],'expected':all_names})
   ck(tag+'_ready_fast',v['ready_s']<8,v['ready_s'])
   ck(tag+'_both_after_refresh',marker in v['after']['text'] and sorted(set(v['after']['remind']))==all_names,{'heads':v['after']['heads'],'remind':len(v['after']['remind'])})
  v=await bell(br,'superadmin','classic','light')
  ck('superadmin_all_reminders',sorted(set(v['remind']))==all_names and marker not in v['text'],{'remind':v['remind']})
  v=await bell(br,'user','classic','light','bell_user_classic_light')
  ck('user_own_notification_only','BELL_FOR_USER' in v['text'] and marker not in v['text'] and 'BELL_FOR_LINKED' not in v['text'],v['notif'])
  ck('user_no_foreign_reminders',v['remind']==[] and not any(n in v['text'] for n in all_names),{'remind':v['remind'],'scope':v['api_scope']})
  v=await bell(br,'linked','new','dark','bell_linked_new_dark')
  ck('linked_user_own_reminder_only',v['remind']==[assigned['task_name']] and v['api_scope']=='own',{'remind':v['remind'],'scope':v['api_scope']})
  ck('linked_user_notification','BELL_FOR_LINKED' in v['text'] and marker not in v['text'] and v['first'].startswith('Уведомления'),v['heads'])
  v=await bell(br,'guest','classic','dark','bell_guest_classic_dark')
  ck('guest_nothing_foreign',v['remind']==[] and marker not in v['text'] and not any(n in v['text'] for n in all_names),{'remind':v['remind'],'scope':v['api_scope']})
  await br.close()
 ck('no_js_errors',not report['js_errors'] and not report['console_errors'],{'js':report['js_errors'],'console':report['console_errors']})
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
