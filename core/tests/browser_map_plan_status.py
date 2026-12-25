"""Real browser check (desktop 1440, classic light + new dark) of backlog item 3 v1.25 and the bell fixes.

1. «Статус АП» in the audit map follows the plan stages: План / Подготовка / Проверка / Реализация / Оценка ТБ (stages
   «Запас» and «Оценка ТБ»), colours of the status table; a task without stage dates keeps its file status. Users and
   guests do not see «План» tasks.
2. Status «Оценка» (stage «Оценка ТБ») stays in the map (rating eval bar, rating_eval notification to admins); the task becomes «Завершено» and
   leaves the map only when the superadmin approves its row of the rating project table.
3. The status editor offers every status except «Завершено» («Отмена» from the UI cancels the task). A status change
   edits the plan: forward — the first stage of the chosen status starts today, the skipped stages become 0 days;
   back — the last stage of the chosen status is extended, the next stages move after it. The editor previews the
   changes (dry_run); extending a stage requires a reason and is written to task_extensions.
   Explicit stage ends persist independently; the baseline deadline never moves.
4. «Оконч. этапа» = end of the current stage (the date cell opens the same editor); an overdue date is red.
5. Bell: no «Сбросить всем» button, the notification date is DD.MM.YYYY HH:MM.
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
        'Оценка':(34,197,94),'Завершено':(21,128,61),'Отмена':(75,85,99)}
KEYS={'План':'plan','Подготовка':'prep','Проверка':'check','Реализация':'real','Оценка':'eval','Завершено':'done','Отмена':'cancel'}
def day(n):
 try:
  from zoneinfo import ZoneInfo;from datetime import datetime;t=datetime.now(ZoneInfo('Europe/Samara')).date()
 except Exception:t=date.today()
 return (t+timedelta(days=n)).isoformat()
def fmt(iso): return '.'.join(reversed(iso.split('-')))
PLANS={'plan':{'подготовка':5,'проверка_нжя':20},'prep':{'подготовка':-3,'проверка_нжя':10},
 'check':{'подготовка':-20,'проверка_соглЦА':-2,'ос_проф':10},'real':{'ос_проф':-1,'реализация_возражения':10},
 'eval':{'реализация_согласования':-10,'запас':-2,'оценка_тб':5},            # этап «Запас» -> «Оценка ТБ»
 'back':{'реализация_согласования':-10,'запас':-4,'оценка_тб':-1},           # сдвиг назад в «Реализацию» из окна статуса
 'cancel':{'подготовка':-3,'проверка_нжя':10},
 'fwd':{'подготовка':-20,'проверка_нжя':-5,'проверка_соглЦА':3,'ос_проф':12,'реализация_возражения':20},  # вперёд
 'ext':{'ос_проф':-5,'реализация_возражения':-1,'реализация_согласования':10}}  # продление этапа -> причина, baseline неизменен
EXPECT={'plan':'План','prep':'Подготовка','check':'Проверка','real':'Реализация','eval':'Оценка','back':'Оценка',
        'cancel':'Подготовка','fwd':'Проверка','ext':'Реализация'}
REASON_EXT='Тест v1.25: перенос по просьбе ТБ';REASON_BACK='Тест v1.25: застряли на реализации'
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
  # Legacy source databases get stage ends only at runtime. Reset only existing columns
  # in the disposable copy: NULL preserves legacy inference, '' would explicitly clear ends.
  cols={r['name'] for r in d.execute('PRAGMA table_info(tasks)')}
  end_cols=sorted(c for c in cols if c.startswith('stage_') and c.endswith('_end'))
  start_cols=sorted(c for c in cols if c.startswith('stage_') and c.endswith('_start'))
  # SQLite LOWER() меняет только ASCII, поэтому кириллический статус сравниваем в Python
  rows=[r for r in d.execute("SELECT id,name,map_status FROM tasks WHERE status='active' AND COALESCE(task_kind,'audit')<>'other' "
                 "AND TRIM(COALESCE(name,''))<>'' ORDER BY id").fetchall()
        if str(r['map_status'] or '').strip().lower() in ('проверка','реализация','подготовка')]
  n=len(PLANS);assert len(rows)>n,len(rows)
  # проверки «Оценка ТБ» ищутся по названию (колокольчик, плашка рейтинга) — им достаются названия с уникальным началом
  heads=[str(x[0] or '').strip()[:30] for x in d.execute('SELECT name FROM tasks').fetchall()]
  uniq=lambda r:heads.count(str(r['name']).strip()[:30])==1
  rows=sorted(rows,key=lambda r:(not uniq(r),r['id']))
  order=['eval','back']+[k for k in PLANS if k not in ('eval','back')]
  assert uniq(rows[0]) and uniq(rows[1]),[r['name'] for r in rows[:2]]
  for k,r in zip(order,rows):
   pl=PLANS[k];T[k]={'id':r['id'],'name':r['name']}
   reset=[ '"%s"=NULL'%c for c in start_cols+end_cols ]
   if 'map_plan_end' in cols:reset.append("map_plan_end=''")
   if reset:d.execute('UPDATE tasks SET '+', '.join(reset)+' WHERE id=?',(r['id'],))
   d.execute('UPDATE tasks SET '+', '.join('"stage_%s_start"=?'%s for s in pl)+', map_points_json=?, deadline=? WHERE id=?',
             [day(v) for v in pl.values()]+['',day(60),r['id']])
  r=rows[n]  # без дат этапов: статус из файла, дата окончания этапа из карты прошла -> просрочка
  reset=['"%s"=NULL'%c for c in start_cols+end_cols]
  if reset:d.execute('UPDATE tasks SET '+', '.join(reset)+' WHERE id=?',(r['id'],))
  d.execute('UPDATE tasks SET map_plan_end=? WHERE id=?',(fmt(day(-3)),r['id']))
  T['noplan']={'id':r['id'],'name':r['name'],'status':d.execute('SELECT map_status FROM tasks WHERE id=?',(r['id'],)).fetchone()[0]}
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
 if os.environ.get('TRACKER_TEST_NOSHOT','').lower() in ('1','true','yes'):return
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
END_JS="""(ids)=>{const out={};for(const id of ids){const tr=document.querySelector('.kp-row[data-id="'+CSS.escape(id)+'"]');
 const td=tr&&tr.querySelector('td.kp-planend');out[id]=td?{text:td.textContent.trim(),od:td.classList.contains('kp-planend-od'),
 color:getComputedStyle(td.querySelector('.kp-end')||td).color,red:!!td.querySelector('.kp-end.kp-overdue'),soon:!!td.querySelector('.kp-end.kp-soon'),bg:getComputedStyle(td.querySelector('.kp-end')||td).backgroundColor,btn:!!td.querySelector('[data-kp-edit="mapst"]')}:null}return out}"""
ED_JS="""(()=>{const e=document.getElementById('kpEdPop');if(!e)return null;const en=e.querySelector('#kpEdEnd'),rr=e.querySelector('#kpEdReasonRow'),
 on=e.querySelector('.kp-ed-opt.on');return {v:[...e.querySelectorAll('.kp-ed-opt')].map(o=>o.getAttribute('data-v')),on:on?on.getAttribute('data-v'):null,
 note:(e.querySelector('.kp-ed-plan')||{}).textContent||'',end:en?en.value:null,end_disabled:en?en.disabled:null,reason:rr?!rr.hidden:null,
 prev:(e.querySelector('#kpEdPrev')||{}).textContent||'',msg:(e.querySelector('.kp-ed-msg')||{}).textContent||''}})()"""
STATE_JS="id=>{const t=window.__trkState.tasks.find(x=>x.id===id);return t&&{status:t.status,map_status:t.map_status,map_end:t.map_end,deadline:t.deadline}}"
ALL_MANUAL=['План','Подготовка','Проверка','Реализация','Оценка','Отмена']
def row(tid):
 return db.query_one('SELECT * FROM tasks WHERE id=?',(tid,))
def exts(tid):
 return db.query('SELECT * FROM task_extensions WHERE task_id=? ORDER BY id',(tid,))
def stg(r,k): return str(r['stage_%s_start'%k] or '')[:10]
async def map_ids(pg):
 return await pg.evaluate("[...document.querySelectorAll('.kp-row')].map(t=>t.getAttribute('data-id'))")
async def bar_text(pg):
 await pg.locator('.tracker-tab[data-tab="rating"]').first.click();await pg.wait_for_selector('#panel-rating',state='visible');await pg.wait_for_timeout(1500)
 return await pg.evaluate("(()=>{const b=document.getElementById('rpEvalBar');return b?{hidden:b.hidden,text:b.textContent}:null})()")
async def map_admin(br,skin,theme):
 tag=skin+'_'+theme;ctx,pg=await login(br,'admin',skin,theme)
 try:
  await open_map(pg)
  keys=list(EXPECT)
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
  ids=await map_ids(pg)
  ck(tag+'_eval_stays_in_map',T['eval']['id'] in ids and T['back']['id'] in ids,{'n':len(ids)})
  e=await pg.evaluate(END_JS,[T['noplan']['id'],T['prep']['id'],T['ext']['id'],T['fwd']['id']]);report.setdefault('ends',{})[tag]=e
  n,pr,x=e.get(T['noplan']['id']),e.get(T['prep']['id']),e.get(T['ext']['id'])
  fw=e.get(T['fwd']['id'])
  # бэклог п.3: 0–7 дн. до «Дата план. заверш.» — жёлто-бежевый; просрочка только красная; >7 дн. без подсветки
  ck(tag+'_end_soon_yellow',bool(fw) and fw['soon'] and not fw['red'] and fw['text']==fmt(day(2)) and fw['bg'] not in ('rgba(0, 0, 0, 0)','transparent'),fw)
  ck(tag+'_end_soon_only_0_7',bool(n) and not n['soon'] and bool(pr) and not pr['soon'] and not pr['red'],{'noplan':n,'prep':pr})
  ck(tag+'_end_overdue_red',bool(n) and n['od'] and n['red'] and n['text']==fmt(day(-3)) and _rgb(n['color'])[0]-max(_rgb(n['color'])[1:])>=60,n)
  ck(tag+'_end_is_stage_end',bool(pr) and pr['text']==fmt(day(9)) and not pr['od'] and pr['btn'] and bool(x) and x['text']==fmt(day(9)),{'prep':pr,'ext':x})
  await show_row(pg,T['check']['id']);await snap(pg,'map_'+tag)
 finally:await ctx.close()
async def editor_and_bell(br):
 ctx,pg=await login(br,'admin','classic','light')
 dry=lambda r:'/api/tracker/map/task' in r.url and r.request.method=='POST' and '"dry_run"' in (r.request.post_data or '')
 real=lambda r:'/api/tracker/map/task' in r.url and r.request.method=='POST' and '"dry_run"' not in (r.request.post_data or '')
 async def open_ed(tid,cell='.kp-mapst-td'):
  await show_row(pg,tid);await pg.locator('.kp-row[data-id="%s"] %s [data-kp-edit="mapst"]'%(tid,cell)).click()
  await pg.wait_for_selector('#kpEdPop .kp-ed-act');return await pg.evaluate(ED_JS)
 async def close_ed():
  if await pg.locator('#kpEdPop').count():await pg.locator('#kpEdPop [data-ed="cancel"]').click()
  await pg.wait_for_timeout(200)
 async def pick(v):
  async with pg.expect_response(dry) as rs:await pg.locator('#kpEdPop .kp-ed-opt[data-v="%s"]'%v).click()
  j=await (await rs.value).json();await pg.wait_for_timeout(300);return j
 async def save():
  async with pg.expect_response(real) as rs:await pg.locator('#kpEdPop [data-ed="save"]').click()
  j=await (await rs.value).json();await pg.wait_for_timeout(800);return j
 def changes(p): return {c['key']:(c['old'],c['new']) for c in (p or {}).get('changes',[])}
 try:
  await open_map(pg)
  # 1. no plan: every manual status, no «Завершено», no plan note
  o=await open_ed(T['noplan']['id']);report['editor_noplan']=o
  ck('editor_noplan_list_without_done',bool(o) and o['v']==ALL_MANUAL and not o['note'],o)
  await close_ed()
  # 2. planned task: the same list, plan note; «Отмена» from the UI cancels the task
  o=await open_ed(T['cancel']['id']);report['editor_plan']=o
  ck('editor_plan_list_without_done',bool(o) and o['v']==ALL_MANUAL and o['on']=='Подготовка' and 'по плану' in o['note'].lower(),o)
  await pg.wait_for_timeout(600);await snap(pg,'editor_plan_classic_light')
  await pg.locator('#kpEdPop .kp-ed-opt[data-v="Отмена"]').click();await pg.wait_for_timeout(150)
  ck('cancel_disables_end_date',(await pg.evaluate(ED_JS))['end_disabled'] is True)
  j=await save();ck('ui_cancel_saved',j.get('success') and j.get('status')=='cancelled',j)
  ck('ui_cancel_leaves_map',not await pg.locator('.kp-row[data-id="%s"]'%T['cancel']['id']).count())
  # 3. forward: Проверка НЖЯ -> Реализация; ОС проф. starts today, skipped Проверка согл. ЦА = 0 days on the joint
  tid=T['fwd']['id'];n0=len(exts(tid));o=await open_ed(tid)
  ck('fwd_editor_default_end',o['on']=='Проверка' and o['end']==day(2),o)
  j=await pick('Реализация');o=await pg.evaluate(ED_JS);report['fwd_preview']=j.get('preview')
  ck('fwd_preview_zero_day_stage',changes(j.get('preview'))=={'проверка_соглЦА':(day(3),day(0)),'ос_проф':(day(12),day(0))}
     and not j.get('need_reason') and not o['reason'] and 'Изменится в плане' in o['prev'] and 'Срок проверки' not in o['prev'],
     {'ch':changes(j.get('preview')),'need':j.get('need_reason'),'prev':o['prev'][:300]})
  await snap(pg,'editor_preview_classic_light')
  j=await save();r=row(tid)
  ck('fwd_saved',j.get('success') and j.get('map_status')=='Реализация',{k:j.get(k) for k in ('success','map_status','error')})
  ck('fwd_plan_written',(stg(r,'проверка_нжя'),stg(r,'проверка_соглЦА'),stg(r,'ос_проф'),stg(r,'реализация_возражения'),r['deadline'])
     ==(day(-5),day(0),day(0),day(20),day(60)) and len(exts(tid))==n0,{k:r[k] for k in r.keys() if k.startswith('stage_') and r[k]})
  t=await pg.evaluate(STATE_JS,tid);v=await pg.evaluate(PILL_JS,[tid])
  ck('fwd_map_row_updated',bool(t) and t['map_end']==day(19) and (v.get(tid) or {}).get('text')=='Реализация',{'state':t,'pill':v.get(tid)})
  # 4. the date cell: explicit end and next stages move, baseline stays fixed; extension needs a reason
  tid=T['ext']['id'];n0=len(exts(tid));o=await open_ed(tid,'td.kp-planend')
  ck('ext_editor_from_date_cell',o['on']=='Реализация' and o['end']==day(9),o)
  async with pg.expect_response(dry) as rs:
   await pg.locator('#kpEdEnd').fill(day(20));await pg.locator('#kpEdEnd').dispatch_event('change')
  j=await (await rs.value).json();await pg.wait_for_timeout(500);o=await pg.evaluate(ED_JS);p=j.get('preview') or {}
  extension=p.get('stage_extension') or {}
  ck('ext_preview_needs_reason',j.get('success') and j.get('need_reason') and o['reason']
     and p.get('deadline')==p.get('old_deadline')==day(60) and p.get('deadline_days')==0
     and extension.get('key')=='реализация_возражения' and extension.get('old')==day(9)
     and extension.get('new')==day(20) and extension.get('days')==11
     and (p.get('ends') or {}).get('реализация_возражения')==day(20)
     and changes(p)=={'реализация_согласования':(day(10),day(21))}
     and 'Изменится в плане' in o['prev'] and 'Срок проверки' not in o['prev'],
     {'need':j.get('need_reason'),'p':{k:p.get(k) for k in ('deadline','deadline_days','stage_extension','ends','changes')},'prev':o['prev'][:300]})
  fit=await pg.evaluate("""()=>{const p=document.getElementById('kpEdPop'),s=p&&p.querySelector('[data-ed="save"]');if(!s)return null;
   const a=p.getBoundingClientRect(),b=s.getBoundingClientRect();return {top:a.top,bottom:a.bottom,save_bottom:b.bottom,vh:innerHeight}}""")
  ck('ext_popup_fits_viewport',bool(fit) and fit['top']>=0 and fit['bottom']<=fit['vh'] and fit['save_bottom']<=fit['vh'],fit)  # окно выросло после предпросмотра — «Сохранить» на экране
  await pg.locator('#kpEdPop [data-ed="save"]').click();await pg.wait_for_timeout(400);o=await pg.evaluate(ED_JS)
  ck('ext_reason_required',bool(o) and 'причину' in o['msg'] and row(tid)['deadline']==day(60),o and o['msg'])
  await pg.locator('#kpEdReason').fill(REASON_EXT);await pg.wait_for_timeout(150);o=await pg.evaluate(ED_JS)
  ck('ext_reason_msg_clears_on_input',bool(o) and not o['msg'].strip(),o and o['msg'])  # бэклог п.2: ошибка уходит сразу после ввода причины
  await snap(pg,'editor_reason_classic_light')
  j=await save();r=row(tid);x=exts(tid)
  ck('ext_saved',j.get('success') and r['deadline']==day(60) and stg(r,'реализация_согласования')==day(21)
     and stg(r,'реализация_возражения')==day(-1) and r['stage_реализация_возражения_end']==r['map_plan_end']==day(20),
     {'j':{k:j.get(k) for k in ('success','error')},'deadline':r['deadline']})
  e=x[-1] if len(x)>n0 else None
  ck('ext_extension_recorded',bool(e) and len(x)==n0+1 and e['comment']==REASON_EXT and e['days_added']==extension.get('days')==11 and e['prev_deadline']==day(60)
     and e['new_deadline']==day(60) and bool(e['created_by'])
     and json.loads(e['prev_stages_json'])['реализация_возражения']['end']==day(9)
     and json.loads(e['new_stages_json'])['реализация_возражения']['end']==day(20)
     and json.loads(e['new_stages_json'])['реализация_согласования']['start']==day(21),e and dict(e))
  t=await pg.evaluate(STATE_JS,tid);v=await pg.evaluate(END_JS,[tid])
  ck('ext_map_row_updated',bool(t) and t['map_end']==day(20) and t['deadline']==day(60) and (v.get(tid) or {}).get('text')==fmt(day(20)),{'state':t,'end':v.get(tid)})
  # One stage-date column, no baseline deadline column. Extension history remains in the API.
  q=await pg.evaluate("""id=>{const tr=document.querySelector('.kp-row[data-id="'+id+'"]');if(!tr)return null;
   const table=tr.closest('table'),dd=tr.querySelector('td.kp-days');
   return {headers:[...table.querySelectorAll('thead th')].map(h=>h.textContent.split(String.fromCharCode(173)).join('').trim()),
    dates:tr.querySelectorAll('td.kp-planend').length,deadline:!!tr.querySelector('td.kp-term'),days:dd?dd.textContent.trim():''}}""",tid)
  headers=(q or {}).get('headers',[])
  ck('map_one_date_header_no_deadline',bool(q) and q['dates']==1 and not q['deadline']
     and sum('план. заверш.' in h.replace('\xa0',' ') for h in headers)==1 and not any('Дедлайн' in h or 'Срок проверки' in h for h in headers),q)
  ck('days_left_column_removed',bool(q) and q['days']=='' and not any('До конца этапа' in h for h in q['headers']),q)
  api_response=await pg.request.get(BASE+'/api/tracker/state')
  state_data=await api_response.json()
  api_task=next((t for t in state_data.get('tasks',[]) if t['id']==tid),{})
  history=api_task.get('extensions') or []
  entry=next((e for e in history if e.get('reason')==REASON_EXT),None)
  ck('ext_history_via_api',api_response.status==200 and len(history)==n0+1 and bool(entry)
     and entry.get('days')==extension.get('days')==11 and entry.get('prev')==entry.get('new')==day(60)
     and history==(j.get('task') or {}).get('extensions'),history)
  # 5. back: Оценка ТБ -> Реализация; the last Реализация stage runs until today, Запас/Оценка ТБ move after it
  tid=T['back']['id'];n0=len(exts(tid));o=await open_ed(tid)
  ck('back_editor_current',o['on']=='Оценка',o)
  j=await pick('Реализация');p=j.get('preview') or {};o=await pg.evaluate(ED_JS);report['back_preview']=p
  ck('back_preview',changes(p)=={'запас':(day(-4),day(1)),'оценка_тб':(day(-1),day(4))} and p.get('deadline')==p.get('old_deadline')==day(60) and p.get('deadline_days')==0
     and (p.get('stage_extension') or {}).get('days')==5 and j.get('need_reason') and o['reason'],
     {'ch':changes(p),'deadline':p.get('deadline'),'stage_extension':p.get('stage_extension'),'need':j.get('need_reason')})
  await pg.locator('#kpEdReason').fill(REASON_BACK);j=await save();r=row(tid);x=exts(tid)
  ck('back_saved',j.get('success') and j.get('map_status')=='Реализация' and j.get('status')=='active'
     and (stg(r,'реализация_согласования'),stg(r,'запас'),stg(r,'оценка_тб'),r['deadline'])==(day(-10),day(1),day(4),day(60))
     and r['stage_реализация_согласования_end']==r['map_plan_end']==day(0),
     {'j':{k:j.get(k) for k in ('success','map_status','status','error')},'r':{k:r[k] for k in r.keys() if k.startswith('stage_') and r[k]}})
  ck('back_extension_recorded',len(x)==n0+1 and x[-1]['comment']==REASON_BACK
     and x[-1]['days_added']==(p.get('stage_extension') or {}).get('days')==5
     and x[-1]['prev_deadline']==x[-1]['new_deadline']==day(60)
     and json.loads(x[-1]['prev_stages_json'])['реализация_согласования']['end']==day(-5)
     and json.loads(x[-1]['new_stages_json'])['реализация_согласования']['end']==day(0),x and dict(x[-1]))
  t=await pg.evaluate(STATE_JS,tid);v=await pg.evaluate(PILL_JS,[tid])
  ck('back_map_row_updated',bool(t) and t['map_end']==day(0) and (v.get(tid) or {}).get('text')=='Реализация',{'state':t,'pill':v.get(tid)})
  await show_row(pg,tid);await snap(pg,'moved_back_classic_light')
  # 6. bell
  await pg.wait_for_function("(()=>{const d=document.getElementById('trkBellDrop');return d&&d.querySelector('.trk-bell-item[data-nid]')})()")
  await pg.locator('#trkBell').click();await pg.wait_for_timeout(300)
  b=await pg.evaluate("""(n)=>{const d=document.getElementById('trkBellDrop');const it=[...d.querySelectorAll('.trk-bell-item[data-kind="rating_eval"]')].find(e=>e.textContent.includes(n));
   return {global:!!document.getElementById('trkBellMarkAllGlobal'),readall:!!document.getElementById('trkBellMarkAll'),
   heads:d.querySelector('.trk-bell-head').textContent,metas:[...d.querySelectorAll('.trk-bell-item[data-nid] .trk-bell-meta')].slice(0,6).map(m=>m.textContent.trim()),
   eval:it?{text:it.querySelector('.trk-bell-name').textContent.trim(),link:!!it.querySelector('[data-bell-rating]'),stripe:getComputedStyle(it).borderLeftColor}:null}}""",T['eval']['name'].strip()[:40])
  report['bell']=b
  ck('bell_no_reset_all',not b['global'] and b['readall'] and 'Сбросить' not in b['heads'],b['heads'])
  ck('bell_date_format',bool(b['metas']) and all(re.match(r'^\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}',m) for m in b['metas']),b['metas'])
  ck('bell_eval_notification',bool(b['eval']) and '«Оценка»' in b['eval']['text'] and 'Завершено' not in b['eval']['text'] and b['eval']['link'],b['eval'])
  await snap(pg,'bell_classic_light')
  await pg.evaluate('document.body.click()');await pg.wait_for_timeout(200)  # окно колокольчика закрывается кликом вне его
  # 7. rating tab: «Оценка ТБ» waits for the evaluation, the task moved back does not
  bar=await bar_text(pg);txt=(bar or {}).get('text') or ''
  ck('rating_eval_bar_has_eval',bool(bar) and not bar['hidden'] and T['eval']['name'].strip()[:30] in txt,txt[:300])
  ck('rating_eval_bar_without_moved_back',T['back']['name'].strip()[:30] not in (txt if bar and not bar['hidden'] else ''),txt[:300])
  if bar and not bar['hidden']:await pg.locator('#rpEvalBar').scroll_into_view_if_needed()
  await pg.wait_for_timeout(2500);await snap(pg,'rating_eval_classic_light')  # тосты «Сохранено» успевают закрыться
  # 8. the superadmin approves the rating row of the task -> «Завершено», the task leaves the map
  tid=T['eval']['id'];r=row(tid)
  ck('eval_open_before_approval',(r['status'],r['map_status'])==('active','Оценка'),{'status':r['status'],'map_status':r['map_status']})
  ca=client(users['admin']['id']);cs=client(users['superadmin']['id'])
  D=ca.get('/api/plugins/rating/data').get_json();cols=D['projects']['columns']
  pos=lambda name:str(next(i for i,c in enumerate(cols) if c.strip().lower().startswith(name)))
  q=((D['projects'].get('choices') or {}).get('quarter') or D.get('quarters') or ['Зима 2027'])[0]
  new={pos('название'):T['eval']['name'].strip(),pos('квартал'):q,pos('направление'):'К',pos('вид проекта'):'Аудиторский',pos('бб'):3,pos('мб'):2}
  r1=ca.post('/api/plugins/rating/edit/projects',json={'version':D['version'],'cells':[],'deleted_rows':[],'new_rows':[new]},headers=H).get_json()
  ck('approval_row_saved',r1.get('success'),r1)
  r=row(tid);ck('pending_row_keeps_eval',(r['status'],r['map_status'])==('active','Оценка'),{'status':r['status'],'map_status':r['map_status']})
  D=cs.get('/api/plugins/rating/data').get_json();key=T['eval']['name'].strip()
  aid=[x['id'] for x in (D.get('approvals') or {}).get('pending',[]) if x.get('row_pos') is not None
       and any(str(v).strip()==key for v in (x.get('after') or {}).values())]
  res=cs.post('/api/plugins/rating/approvals/decide',json={'version':D['version'],'ids':aid,'decision':'approve'},headers=H).get_json()
  ck('superadmin_approved',res.get('success') and len(aid)==1,{'ids':aid,'res':res.get('error')})
  r=row(tid);ck('approval_completes_task',(r['status'],r['map_status'])==('done','Завершено') and bool(r['completed_at']),
                {'status':r['status'],'map_status':r['map_status'],'completed_at':r['completed_at']})
  await pg.reload(wait_until='domcontentloaded');await pg.wait_for_function('window.__trkState && (window.__trkState.tasks||[]).length')
  t=await pg.evaluate(STATE_JS,tid);ck('approved_state_done',bool(t) and t['status']=='done' and t['map_status']=='Завершено',t)
  await open_map(pg);ck('approved_leaves_map',tid not in await map_ids(pg))
  await snap(pg,'map_after_approval_classic_light')
  bar=await bar_text(pg);ck('approved_leaves_eval_bar',T['eval']['name'].strip()[:30] not in ((bar or {}).get('text') or '' if bar and not bar['hidden'] else ''),bar and bar['text'][:200])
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
