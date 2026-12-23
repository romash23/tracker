"""Real browser check (desktop 1440, classic light + new dark) of backlog item 3 and the bell fixes (v1.24).

1. «Статус АП» in the audit map follows the plan stages: План / Подготовка / Проверка / Реализация, colours of the
   status table; a task without stage dates keeps its file status. Users and guests do not see «План» tasks.
2. The status editor of a planned task offers only «По плану: …» and «Отмена»; «Отмена» from the UI cancels the task.
3. A task whose plan reached «Запас»/«Оценка ТБ» is «Завершено» (Completed tab, rating eval bar, rating_eval
   notification to admins). Moving the stages back returns it to «Реализация» and out of the eval bar.
4. Bell: no «Сбросить всем» button, the notification date is DD.MM.YYYY HH:MM.
MAP_CORE=<dir> runs the same checks against another core tree (negative control on the old commit).
Uses a disposable copy of TRACKER_TEST_SOURCE_DB; the source DB is never written. PYTHONPATH=output/pylib.
"""
import os,re,sys,json,shutil,sqlite3,secrets,hashlib,threading,asyncio,traceback
from datetime import date,timedelta
from pathlib import Path
os.environ['OPENBLAS_NUM_THREADS']='1'
CORE=Path(__file__).resolve().parents[1]
SRC=Path(os.environ.get('MAP_CORE') or CORE).resolve()
W=Path(os.environ.get('TRACKER_WORKSPACE',str(CORE.parents[2]))).resolve()
OUT=Path(os.environ.get('TRACKER_TEST_OUTPUT_DIR') or W/'output/map_plan/ui');OUT.mkdir(parents=True,exist_ok=True)
C=OUT/'live_app';source=Path(os.environ.get('TRACKER_TEST_SOURCE_DB') or W/'output/task_tracker.db')
report={'checks':{},'screenshots':[],'core':str(SRC),'status':'RUNNING','js_errors':[],'console_errors':[],'stage_errors':[]}
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
SHA0=sha(source);report['source_db_sha256_before']=SHA0
def ck(name,ok,info=None):
 report['checks'][name]={'ok':bool(ok),'info':info}
 print(('PASS ' if ok else 'FAIL ')+name,json.dumps(info,ensure_ascii=False,default=str)[:300] if not ok else '',flush=True)
 return bool(ok)
srv=None;H={'X-CSRF-Token':'map-csrf'}
COLORS={'План':(229,231,235),'Подготовка':(219,231,243),'Проверка':(253,230,138),'Реализация':(198,239,206),
        'Завершено':(34,197,94),'Отмена':(75,85,99)}
KEYS={'План':'plan','Подготовка':'prep','Проверка':'check','Реализация':'real','Завершено':'done','Отмена':'cancel'}
def day(n):
 try:
  from zoneinfo import ZoneInfo;from datetime import datetime;t=datetime.now(ZoneInfo('Europe/Samara')).date()
 except Exception:t=date.today()
 return (t+timedelta(days=n)).isoformat()
PLANS={'plan':{'подготовка':5,'проверка_нжя':20},'prep':{'подготовка':-3,'проверка_нжя':10},
 'check':{'подготовка':-20,'проверка_соглЦА':-2,'ос_проф':10},'real':{'ос_проф':-1,'реализация_возражения':10},
 'done':{'реализация_согласования':-10,'запас':-4,'оценка_тб':-1},'cancel':{'подготовка':-3,'проверка_нжя':10}}
EXPECT={'plan':'План','prep':'Подготовка','check':'Проверка','real':'Реализация','done':'Завершено','cancel':'Подготовка'}
T={}
def client(uid):
 c=app.test_client()
 with c.session_transaction() as s:s['uid']=uid;s['csrf']='map-csrf'
 return c
def setup():
 global app,db,BASE,users,password,srv
 if C.exists():shutil.rmtree(C)
 shutil.copytree(SRC,C,ignore=shutil.ignore_patterns('tests','__pycache__','*.db','*.db-*','*.sqlite*','*secret*','.env*','config.json','.plugins_state.json'))
 with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(C/'test.db') as dst:src.backup(dst)
 with sqlite3.connect(C/'test.db') as d:  # planned stages for six real active audits, one more keeps its file status
  d.row_factory=sqlite3.Row
  # SQLite LOWER() меняет только ASCII, поэтому кириллический статус сравниваем в Python
  rows=[r for r in d.execute("SELECT id,name,map_status FROM tasks WHERE status='active' AND COALESCE(task_kind,'audit')<>'other' "
                 "AND TRIM(COALESCE(name,''))<>'' ORDER BY id").fetchall()
        if str(r['map_status'] or '').strip().lower() in ('проверка','реализация','подготовка')]
  assert len(rows)>=7,len(rows)
  for (k,pl),r in zip(PLANS.items(),rows):
   T[k]={'id':r['id'],'name':r['name']}
   d.execute('UPDATE tasks SET '+', '.join('"stage_%s_start"=?'%s for s in pl)+', map_points_json=? WHERE id=?',[day(v) for v in pl.values()]+['',r['id']])
  T['noplan']={'id':rows[6]['id'],'name':rows[6]['name'],'status':d.execute('SELECT map_status FROM tasks WHERE id=?',(rows[6]['id'],)).fetchone()[0]}
 report['tasks']=T
 (C/'config.json').write_text(json.dumps({'db_path':str(C/'test.db'),'secret_key':secrets.token_urlsafe(32)}))
 sys.path[:0]=[str(C),str(W/'output/pylib')];os.chdir(C)
 import app as backend
 app=backend.create_app();db=app.config['DB']
 from auth import hash_kody
 password=secrets.token_urlsafe(20);users={}
 for role in ('admin','superadmin','user','guest'):
  name='map_'+role;u=db.user_get_by_name(name)
  uid=u['id'] if u else db.user_create(name,hash_kody(password) if role!='guest' else '',role,'Map '+role,'')
  db.user_update(uid,role,'Map '+role,'',1,hash_kody(password) if role!='guest' else '')
  users[role]=db.user_get(uid)
 db.user_permissions_set(users['user']['id'],{'tab.tasks':True})  # с п.4 вкладка карты у user выдаётся правом
 st=client(users['admin']['id']).get('/api/tracker/state').get_json()  # the first read recomputes statuses
 report['state_statuses']={k:next((x.get('map_status') for x in st.get('tasks',[]) if x['id']==v['id']),None) for k,v in T.items()}
 from werkzeug.serving import make_server
 srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start()
 BASE='http://127.0.0.1:'+str(srv.server_port)
CONTRAST_JS=r"""function contrast(el){const P=s=>{const m=s.match(/[\d.]+/g)||[0,0,0,0];return [+m[0],+m[1],+m[2],m[3]==null?1:+m[3]]};
 const L=c=>{const f=v=>{v/=255;return v<=.03928?v/12.92:Math.pow((v+.055)/1.055,2.4)};return .2126*f(c[0])+.7152*f(c[1])+.0722*f(c[2])};
 let bg=[255,255,255],stack=[];for(let e=el;e;e=e.parentElement){const c=P(getComputedStyle(e).backgroundColor);if(c[3]>0)stack.push(c);if(c[3]>=1)break}
 if(stack.length&&stack[stack.length-1][3]>=1)bg=stack.pop().slice(0,3);
 for(let i=stack.length-1;i>=0;i--){const c=stack[i];bg=[0,1,2].map(k=>c[k]*c[3]+bg[k]*(1-c[3]))}
 const fg=P(getComputedStyle(el).color),a=fg[3],f=[0,1,2].map(k=>fg[k]*a+bg[k]*(1-a));
 const l1=L(f),l2=L(bg);return Math.round((Math.max(l1,l2)+.05)/(Math.min(l1,l2)+.05)*100)/100}"""
PILL_JS="""(ids)=>{"""+CONTRAST_JS+""";const out={};for(const id of ids){const tr=document.querySelector('.kp-row[data-id="'+CSS.escape(id)+'"]');
 const b=tr&&tr.querySelector('.kp-mapst-td .task-card-badge');out[id]=b?{text:b.textContent.trim(),cls:b.className,bg:getComputedStyle(b).backgroundColor,
 title:b.getAttribute('title')||'',contrast:contrast(b)}:null}return out}"""
SWATCH_JS="""(k)=>{"""+CONTRAST_JS+""";const s=document.createElement('span');s.className='task-card-badge status-done kp-mapst kp-ms-'+k;s.textContent='x';
 (document.querySelector('.kp-mapst-td')||document.body).appendChild(s);const r={bg:getComputedStyle(s).backgroundColor,contrast:contrast(s)};s.remove();return r}"""
def _rgb(s):
 m=re.findall(r'[\d.]+',s or '');return tuple(round(float(x)) for x in m[:3]) if len(m)>=3 else None
def near(a,b,tol=6): return bool(a) and all(abs(x-y)<=tol for x,y in zip(a,b))
async def snap(pg,name):
 await pg.evaluate('document.fonts.ready');p=OUT/(name+'.png');await pg.screenshot(path=str(p));report['screenshots'].append(str(p.relative_to(W)))
async def login(br,role,skin,theme):
 ctx=await br.new_context(viewport={'width':1440,'height':900})
 await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+')')
 pg=await ctx.new_page();pg.set_default_timeout(15000)
 pg.on('pageerror',lambda e:report['js_errors'].append(role+': '+str(e)))
 pg.on('console',lambda m: report['console_errors'].append(role+': '+m.text) if m.type=='error' and 'status of 400' not in m.text else None)
 pg.on('dialog',lambda d: asyncio.ensure_future(d.accept()))
 await pg.goto(BASE+'/login',wait_until='domcontentloaded')
 await pg.locator('select[name=username]').select_option(users[role]['username'])
 if role!='guest':await pg.locator('#loginPwd').fill(password)
 await pg.locator('.login-btn').click();await pg.wait_for_url(BASE+'/**')
 await pg.wait_for_function('window.__trkState && window.__trkState.currentUser && (window.__trkState.tasks||[]).length')
 return ctx,pg
async def open_map(pg):
 await pg.locator('.tracker-tab[data-tab="tasks"]').first.click();await pg.wait_for_timeout(500)
 if not await pg.locator('.kp-row').count():
  b=pg.locator('#tskViewSeg button').first
  if await b.count():await b.click();await pg.wait_for_timeout(500)
 await pg.wait_for_selector('.kp-row',timeout=10000)
async def stage(name,coro):
 try:await coro
 except Exception:report['stage_errors'].append({'stage':name,'trace':traceback.format_exc()[-1500:]});ck('stage_'+name,False,traceback.format_exc()[-300:])
async def show_row(pg,tid):
 loc=pg.locator('.kp-row[data-id="%s"]'%tid)
 if await loc.count():await loc.first.scroll_into_view_if_needed();await pg.wait_for_timeout(150)
async def map_admin(br,skin,theme):
 tag=skin+'_'+theme;ctx,pg=await login(br,'admin',skin,theme)
 try:
  await open_map(pg)
  keys=['plan','prep','check','real','cancel']
  v=await pg.evaluate(PILL_JS,[T[k]['id'] for k in keys]+[T['noplan']['id']]);report.setdefault('pills',{})[tag]=v
  for k in keys:
   p=v.get(T[k]['id']);exp=EXPECT[k]
   ck(tag+'_status_'+k,bool(p) and p['text']==exp,p and p['text'])
   ck(tag+'_colour_'+k,bool(p) and ('kp-ms-'+KEYS[exp]) in p['cls'] and near(_rgb(p['bg']),COLORS[exp]),p and {'bg':p['bg'],'cls':p['cls']})
   ck(tag+'_contrast_'+k,bool(p) and (p['contrast'] or 0)>=4.5,p and p['contrast'])
  p=v.get(T['noplan']['id']);ck(tag+'_noplan_keeps_file_status',bool(p) and p['text'].lower()==str(T['noplan']['status']).strip().lower(),p and p['text'])
  for st,k in KEYS.items():
   if st in ('Завершено','Отмена'):
    s=await pg.evaluate(SWATCH_JS,k);ck(tag+'_colour_'+k+'_css',near(_rgb(s['bg']),COLORS[st]) and s['contrast']>=4.5,s)
  ck(tag+'_done_not_in_map',T['done']['id'] not in [x for x in await pg.evaluate("[...document.querySelectorAll('.kp-row')].map(t=>t.getAttribute('data-id'))")])
  await show_row(pg,T['check']['id']);await snap(pg,'map_'+tag)
 finally:await ctx.close()
async def editor_and_bell(br):
 ctx,pg=await login(br,'admin','classic','light')
 try:
  await open_map(pg)
  async def opts(tid):
   await show_row(pg,tid);await pg.locator('.kp-row[data-id="%s"] [data-kp-edit="mapst"]'%tid).click();await pg.wait_for_selector('#kpEdPop .kp-ed-opt')
   return await pg.evaluate("(()=>{const e=document.getElementById('kpEdPop');return {v:[...e.querySelectorAll('.kp-ed-opt')].map(o=>o.getAttribute('data-v')),"
                            "t:[...e.querySelectorAll('.kp-ed-opt')].map(o=>o.firstChild.textContent.trim()),note:(e.querySelector('.kp-ed-plan')||{}).textContent||''}})()")
  o=await opts(T['noplan']['id']);report['editor_noplan']=o
  ck('editor_noplan_full_list',o['v']==['План','Подготовка','Проверка','Реализация','Завершено','Отмена'] and not o['note'],o)
  await pg.keyboard.press('Escape');await pg.mouse.click(5,5);await pg.wait_for_timeout(200)
  o=await opts(T['cancel']['id']);report['editor_plan']=o
  ck('editor_plan_only_cancel',o['v']==['Подготовка','Отмена'] and o['t'][0]=='По плану: Подготовка' and 'по плану' in o['note'].lower(),o)
  await snap(pg,'editor_plan_classic_light')
  async with pg.expect_response(lambda r:'/api/tracker/map/task' in r.url and r.request.method=='POST') as rs:
   await pg.locator('#kpEdPop .kp-ed-opt[data-v="Отмена"]').click()
  j=await (await rs.value).json();ck('ui_cancel_saved',j.get('success') and j.get('status')=='cancelled',j)
  await pg.wait_for_timeout(800)
  ck('ui_cancel_leaves_map',not await pg.locator('.kp-row[data-id="%s"]'%T['cancel']['id']).count())
  # bell
  await pg.wait_for_function("(()=>{const d=document.getElementById('trkBellDrop');return d&&d.querySelector('.trk-bell-item[data-nid]')})()")
  await pg.locator('#trkBell').click();await pg.wait_for_timeout(300)
  b=await pg.evaluate("""(n)=>{const d=document.getElementById('trkBellDrop');const it=[...d.querySelectorAll('.trk-bell-item[data-kind="rating_eval"]')].find(e=>e.textContent.includes(n));
   return {global:!!document.getElementById('trkBellMarkAllGlobal'),readall:!!document.getElementById('trkBellMarkAll'),
   heads:d.querySelector('.trk-bell-head').textContent,metas:[...d.querySelectorAll('.trk-bell-item[data-nid] .trk-bell-meta')].slice(0,6).map(m=>m.textContent.trim()),
   eval:it?{text:it.querySelector('.trk-bell-name').textContent.trim(),link:!!it.querySelector('[data-bell-rating]'),stripe:getComputedStyle(it).borderLeftColor}:null}}""",T['done']['name'].strip()[:40])
  report['bell']=b
  ck('bell_no_reset_all',not b['global'] and b['readall'] and 'Сбросить' not in b['heads'],b['heads'])
  ck('bell_date_format',bool(b['metas']) and all(re.match(r'^\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}',m) for m in b['metas']),b['metas'])
  ck('bell_eval_notification',bool(b['eval']) and 'Завершено' in b['eval']['text'] and b['eval']['link'],b['eval'])
  await snap(pg,'bell_classic_light')
  await pg.evaluate('document.body.click()');await pg.wait_for_timeout(200)  # окно колокольчика закрывается кликом вне его
  # rating tab: the finished-by-plan audit waits for the evaluation
  await pg.locator('.tracker-tab[data-tab="rating"]').first.click();await pg.wait_for_selector('#panel-rating',state='visible');await pg.wait_for_timeout(1500)
  bar=await pg.evaluate("(()=>{const b=document.getElementById('rpEvalBar');return b?{hidden:b.hidden,text:b.textContent}:null})()")
  ck('rating_eval_bar_has_done',bool(bar) and not bar['hidden'] and T['done']['name'].strip()[:30] in bar['text'],bar and bar['text'][:300])
  if bar and not bar['hidden']:await pg.locator('#rpEvalBar').scroll_into_view_if_needed()
  await snap(pg,'rating_eval_classic_light')
  # the admin moves the stages back («по плану оценка, но застряли на реализации»)
  db.exec('UPDATE tasks SET "stage_запас_start"=?, "stage_оценка_тб_start"=? WHERE id=?',(day(20),day(30),T['done']['id']))
  await pg.reload(wait_until='domcontentloaded');await pg.wait_for_function('window.__trkState && (window.__trkState.tasks||[]).length')
  t=await pg.evaluate("id=>{const t=window.__trkState.tasks.find(x=>x.id===id);return t&&{status:t.status,map_status:t.map_status,plan:t.plan}}",T['done']['id'])
  ck('moved_back_status',bool(t) and t['map_status']=='Реализация' and t['status']=='active',t)
  await open_map(pg);v=await pg.evaluate(PILL_JS,[T['done']['id']]);p=v.get(T['done']['id'])
  ck('moved_back_in_map',bool(p) and p['text']=='Реализация',p)
  await show_row(pg,T['done']['id']);await snap(pg,'moved_back_classic_light')
  await pg.locator('.tracker-tab[data-tab="rating"]').first.click();await pg.wait_for_selector('#panel-rating',state='visible');await pg.wait_for_timeout(1500)
  bar=await pg.evaluate("(()=>{const b=document.getElementById('rpEvalBar');return b?{hidden:b.hidden,text:b.textContent}:null})()")
  ck('moved_back_left_eval_bar',bool(bar) and T['done']['name'].strip()[:30] not in (bar['text'] if not bar['hidden'] else ''),bar and bar['text'][:200])
 finally:await ctx.close()
async def viewer(br,role):
 ctx,pg=await login(br,role,'classic','light')
 try:
  ids=await pg.evaluate("[...document.querySelectorAll('.kp-row')].map(t=>t.getAttribute('data-id'))") if False else None
  await open_map(pg);ids=await pg.evaluate("[...document.querySelectorAll('.kp-row')].map(t=>t.getAttribute('data-id'))")
  ck(role+'_no_plan_tasks',T['plan']['id'] not in ids and T['prep']['id'] in ids,{'n':len(ids)})
  if role=='user':await snap(pg,'map_user_classic_light')
 finally:await ctx.close()
async def main():
 from playwright.async_api import async_playwright
 async with async_playwright() as p:
  kw={'executable_path':'/usr/bin/chromium'} if Path('/usr/bin/chromium').exists() else {}
  br=await p.chromium.launch(args=['--no-sandbox'],**kw)
  await stage('classic_light',map_admin(br,'classic','light'))
  await stage('new_dark',map_admin(br,'new','dark'))
  await stage('viewer_user',viewer(br,'user'))
  await stage('viewer_guest',viewer(br,'guest'))
  await stage('editor_bell',editor_and_bell(br))
  await br.close()
 ck('no_js_errors',not report['js_errors'] and not report['console_errors'],{'js':report['js_errors'],'console':report['console_errors']})
try:
 setup();asyncio.run(main())
 report['status']='PASS' if all(v['ok'] for v in report['checks'].values()) else 'FAIL'
except Exception:
 report['status']='FAIL';report['error']=traceback.format_exc()[-3000:];print(report['error'],flush=True)
finally:
 try:srv and srv.shutdown()
 except Exception:pass
 report['source_db_sha256_after']=sha(source);report['source_db_unchanged']=report['source_db_sha256_after']==SHA0
 os.chdir(W);shutil.rmtree(C,ignore_errors=True)
 (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=1,default=str))
 print(json.dumps({'status':report['status'],'failed':[k for k,v in report['checks'].items() if not v['ok']],'n':len(report['checks']),'sha_same':report['source_db_unchanged']},ensure_ascii=False))
 sys.exit(0 if report['status']=='PASS' and report['source_db_unchanged'] else 1)
