"""2.0.3 Карта проверок: выделенные галочками задачи удаляются вместе — 🗑 в выделенной строке и «🗑 Удалить выбранные»
на панели выбора; «☑ Выбрать все»; одно подтверждение со списком; отметки выполнения; отмена ничего не удаляет;
🗑 в невыделенной строке удаляет одну задачу; гость кнопок не видит. Live app, disposable source DB,
classic_light + new_dark 1440. STAGE_CORE=<старый core> — негатив. noshot supported."""
import os
os.environ['OPENBLAS_NUM_THREADS']='1'
import sys,shutil,threading,asyncio,json,logging,io,contextlib,hashlib,sqlite3
from pathlib import Path
CORE=Path(os.environ.get('STAGE_CORE', str(Path(__file__).resolve().parents[1])))
W=Path(os.environ['TRACKER_WORKSPACE'])
sys.path[:0]=[str(W/'output/pylib')]
OUT=Path(os.environ['TRACKER_TEST_OUTPUT']);OUT.mkdir(parents=True,exist_ok=True)
C=OUT/'live_app';shutil.rmtree(C,ignore_errors=True)
shutil.copytree(CORE,C,ignore=shutil.ignore_patterns('__pycache__','*.db','*.db-*','.env','.env.*'))
SOURCE=Path(os.environ['TRACKER_TEST_SOURCE_DB']);sha=hashlib.sha256(SOURCE.read_bytes()).hexdigest()
with sqlite3.connect(f'file:{SOURCE}?mode=ro',uri=True) as src,sqlite3.connect(C/'task_tracker.db') as dst:src.backup(dst)
os.chdir(C);sys.path.insert(0,str(C));logging.disable(logging.CRITICAL)
with contextlib.redirect_stdout(io.StringIO()):
 from app import create_app
 app=create_app()
db=app.config['DB']
import audit_map_import as amap
DAY=amap.samara_today().isoformat()
DAY=amap.samara_today().isoformat()
N=8
def seed():
 db.exec("DELETE FROM work_logs WHERE task_id LIKE 'bdel_%'")
 db.exec("DELETE FROM task_departments WHERE task_id LIKE 'bdel_%'");db.exec("DELETE FROM tasks WHERE id LIKE 'bdel_%'")
 bank=db.query('SELECT * FROM departments ORDER BY id LIMIT 1')[0]['id']
 for i in range(N):
  db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,start_date,deadline,pocket,lead_department,curator,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
   ('bdel_%d'%i,'BDEL Проверка %d'%i,'active','audit','корпоративная',DAY,DAY[:4]+'-12-31','BDEL карман',bank,'нет',DAY))
  db.exec('INSERT INTO task_departments(task_id,department_id) VALUES (?,?)',('bdel_%d'%i,bank))
 db.upsert_log(None,{'employee_id':'','task_id':'bdel_6','date':DAY,'hours':1,'comment':'','status':'done','link':''})
from auth import hash_kody
db.user_create('bd_sa',hash_kody('test-only'),'superadmin','BD Super','')
db.user_create('bd_g',hash_kody('test-only'),'guest','BD Guest','')
@app.route('/__test_login')
def login():
 from flask import session,request
 session['uid']=db.query_one('SELECT id FROM users WHERE username=?',(request.args.get('u','bd_sa'),))['id'];return 'ok'
from werkzeug.serving import make_server
srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start();BASE='http://127.0.0.1:'+str(srv.server_port)
from playwright.async_api import async_playwright
report={'checks':{},'screenshots':[],'errors':[],'console_errors':[],'bad_responses':[],'measure':{},'dialogs':[],'source_sha256':sha}
def ck(k,ok,info=None):
 report['checks'][k]={'ok':bool(ok),'info':info}
 if not ok:print('FAIL',k,str(info)[:400],flush=True)
async def ready(pg):
 await pg.wait_for_load_state('networkidle');await pg.evaluate('document.fonts.ready');await pg.wait_for_timeout(300)
async def shot(pg,name,clip_sel=None):
 if 'noshot' in sys.argv:return
 await ready(pg);p=OUT/(name+'.png')
 if clip_sel:await pg.locator(clip_sel).first.screenshot(path=str(p))
 else:await pg.screenshot(path=str(p))
 report['screenshots'].append(str(p))
def left():return sorted(r['id'] for r in db.query("SELECT id FROM tasks WHERE id LIKE 'bdel_%'"))
ALL=['bdel_%d'%i for i in range(N)]
BAR="""()=>{const b=document.getElementById('taskMergeBar');const d=document.getElementById('taskBulkDelBtn'),a=document.getElementById('taskSelectAllBtn');
 const vis=e=>!!(e&&e.offsetParent);const r=e=>{if(!e)return null;const x=e.getBoundingClientRect();return [Math.round(x.left),Math.round(x.top),Math.round(x.width),Math.round(x.height)]};
 const btns=b?[...b.querySelectorAll('button')]:[];let ov=false;for(let i=0;i<btns.length;i++)for(let j=i+1;j<btns.length;j++){const p=btns[i].getBoundingClientRect(),q=btns[j].getBoundingClientRect();if(p.width&&q.width&&p.left<q.right&&q.left<p.right&&p.top<q.bottom&&q.top<p.bottom)ov=true}
 return {bar:vis(b),del:d?d.textContent:null,delVis:vis(d),all:a?a.textContent:null,allDis:a?a.disabled:null,
  checked:document.querySelectorAll('#tasksFullList .task-merge-cb:checked').length,cbs:document.querySelectorAll('#tasksFullList .task-merge-cb').length,
  btns:btns.map(x=>x.textContent.trim()),overlap:ov,barRect:r(b),delBg:d?getComputedStyle(d).backgroundImage.slice(0,60):null,
  wrap:btns.some(x=>x.scrollWidth>x.clientWidth+1)}}"""
CONTRAST="""()=>{const P=s=>{const m=s.match(/[\\d.]+/g);return m?m.map(Number):null};
 const L=c=>{const f=v=>{v/=255;return v<=.03928?v/12.92:Math.pow((v+.055)/1.055,2.4)};return .2126*f(c[0])+.7152*f(c[1])+.0722*f(c[2])};
 const cr=(a,b)=>{const x=L(a),y=L(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05)};
 const bgs=e=>{for(let n=e;n;n=n.parentElement){const cs=getComputedStyle(n);const g=cs.backgroundImage.match(/rgba?\\([^)]+\\)/g);if(g)return g.map(P);const c=P(cs.backgroundColor);if(c&&(c.length<4||c[3]>0.5))return [c]}return [[255,255,255]]};
 const b=document.getElementById('taskMergeBar');const els=[b.querySelector('span'),b.querySelector('#taskMergeCount'),...b.querySelectorAll('button')].filter(e=>e&&e.offsetParent);
 return els.map(e=>{const fg=P(getComputedStyle(e).color);const bg=bgs(e);return {t:(e.textContent||'').trim().slice(0,24),fg:fg,bg:bg[0],min:Math.round(Math.min(...bg.map(x=>cr(fg,x)))*100)/100}})}"""
async def tick(pg,tid):
 await pg.locator('#tasksFullList tr[data-id="%s"] .task-merge-cb'%tid).check();await pg.wait_for_timeout(80)
async def wait_rows(pg,ids):
 for _ in range(40):
  have=await pg.evaluate("()=>[...document.querySelectorAll('#tasksFullList tr.kp-row')].map(r=>r.getAttribute('data-id')).filter(x=>x&&x.startsWith('bdel_')).sort()")
  if have==sorted(ids):return have
  await pg.wait_for_timeout(250)
 return have
async def open_map(pg,user,theme):
 skin,th=theme.split('_')
 await pg.add_init_script("try{localStorage.setItem('reestr_ui_skin',%s);localStorage.setItem('reestr_tracker_theme',%s);localStorage.setItem('map.help.hide','1')}catch(e){}"%(json.dumps(skin),json.dumps(th)))
 await pg.goto(BASE+'/__test_login?u='+user);await pg.goto(BASE+'/',wait_until='networkidle');await pg.wait_for_timeout(1200)
 if not await pg.evaluate("()=>!!document.querySelector('#panel-tasks.active')"):
  await pg.locator('.tracker-tab[data-tab="tasks"]').click();await pg.wait_for_selector('#panel-tasks.active');await pg.wait_for_timeout(900)
 await pg.wait_for_selector('#tasksFullList table.kp-table tbody tr[data-id="bdel_0"]')
 await pg.wait_for_timeout(700)
def page_hooks(pg,mode):
 pg.on('pageerror',lambda e:report['errors'].append(str(e)))
 pg.on('console',lambda m:m.type=='error' and report['console_errors'].append(m.text))
 pg.on('response',lambda r:r.status>=400 and report['bad_responses'].append([r.status,r.url.split('?')[0][-60:]]))
 async def on_dialog(d):
  report['dialogs'].append(d.message[:500])
  if mode['answer']:await d.accept()
  else:await d.dismiss()
 pg.on('dialog',lambda d:asyncio.ensure_future(on_dialog(d)))
async def main():
 async with async_playwright() as p:
  b=await p.chromium.launch(args=['--no-sandbox'])
  for theme in ('classic_light','new_dark'):
   seed();T=theme;mode={'answer':True}
   pg=await b.new_page(viewport={'width':1440,'height':900});pg.set_default_timeout(15000);page_hooks(pg,mode)
   await open_map(pg,'bd_sa',theme)
   # 1) три галочки → панель с кнопками
   for t in ('bdel_0','bdel_1','bdel_2'):await tick(pg,t)
   bar=await pg.evaluate(BAR);report['measure'][T+'_bar3']=bar
   ck(T+'_bar_buttons',bar['bar'] and bar['delVis'] and bar['del']=='🗑 Удалить выбранные (3)' and (bar['all'] or '').startswith('☑ Выбрать все (') and bar['checked']==3,bar)
   ck(T+'_bar_layout',not bar['overlap'] and not bar['wrap'] and bar['barRect'] and bar['barRect'][3]<=60,bar)
   con=await pg.evaluate(CONTRAST);report['measure'][T+'_contrast']=con
   ck(T+'_bar_contrast',all(x['min']>=4.5 for x in con),con)
   await shot(pg,'bar_selected_'+T,'#taskMergeBar')
   await shot(pg,'map_selected_'+T)
   # 2) отмена — ничего не удаляется
   mode['answer']=False;n0=len(report['dialogs'])
   await pg.locator('#tasksFullList tr[data-id="bdel_1"] [data-act="delete"]').click();await pg.wait_for_timeout(900)
   dl=report['dialogs'][n0:]
   ck(T+'_cancel_keeps',left()==ALL and len(dl)==1,[left(),dl])
   ck(T+'_confirm_lists_all',dl and 'Удалить выбранные задачи: 3?' in dl[0] and all(('BDEL Проверка %d'%i) in dl[0] for i in (0,1,2)) and 'Проверка 3' not in dl[0],dl[:1])
   # 3) 🗑 в выделенной строке удаляет все три
   mode['answer']=True;n0=len(report['dialogs'])
   a0=db.query_one("SELECT COALESCE(MAX(id),0) m FROM audit_log")['m']
   await pg.locator('#tasksFullList tr[data-id="bdel_1"] [data-act="delete"]').click()
   rows=await wait_rows(pg,ALL[3:])
   ck(T+'_row_trash_deletes_selected',left()==ALL[3:] and rows==ALL[3:] and len(report['dialogs'])-n0==1,[left(),rows,report['dialogs'][n0:]])
   aud=db.query("SELECT entity_id FROM audit_log WHERE id>? AND kind='delete' AND entity='task' AND entity_id IN ('bdel_0','bdel_1','bdel_2')",(a0,))
   ck(T+'_audit_each',sorted(a['entity_id'] for a in aud)==ALL[:3],len(aud))
   bar=await pg.evaluate(BAR);ck(T+'_bar_hidden_after',not bar['bar'] and bar['checked']==0,bar)
   # 4) кнопка панели + задача с отметками → предупреждение в том же окне
   await tick(pg,'bdel_5');await tick(pg,'bdel_6');n0=len(report['dialogs'])
   await pg.locator('#taskBulkDelBtn').click()
   rows=await wait_rows(pg,['bdel_3','bdel_4','bdel_7'])
   dl=report['dialogs'][n0:]
   ck(T+'_bar_btn_deletes_with_logs',left()==['bdel_3','bdel_4','bdel_7'] and len(dl)==1 and 'отметки выполнения' in dl[0] and not db.query("SELECT 1 FROM work_logs WHERE task_id='bdel_6'"),[left(),dl])
   # 5) 🗑 в невыделенной строке при выделении других — удаляет только её
   await tick(pg,'bdel_3');await tick(pg,'bdel_4');n0=len(report['dialogs'])
   await pg.locator('#tasksFullList tr[data-id="bdel_7"] [data-act="delete"]').click()
   rows=await wait_rows(pg,['bdel_3','bdel_4'])
   dl=report['dialogs'][n0:]
   ck(T+'_unselected_row_single',left()==['bdel_3','bdel_4'] and len(dl)==1 and 'Удалить задачу «BDEL Проверка 7»' in dl[0],[left(),dl])
   # 6) «Выбрать все» и «Сбросить»
   await pg.evaluate("()=>document.querySelectorAll('#tasksFullList .task-merge-cb:checked').forEach(c=>{c.checked=false;c.dispatchEvent(new Event('change',{bubbles:true}))})")
   await tick(pg,'bdel_3')
   bar0=await pg.evaluate(BAR);mb=await pg.evaluate("()=>{const m=document.getElementById('taskMergeBtn');return !!(m&&m.offsetParent)}")
   ck(T+'_one_selected_bar',bar0['bar'] and bar0['delVis'] and bar0['allDis'] is False and bar0['checked']==1 and not mb,[bar0,mb])
   await pg.locator('#taskSelectAllBtn').click();await pg.wait_for_timeout(300)
   bar=await pg.evaluate(BAR)
   ck(T+'_select_all',bar['checked']==bar['cbs'] and bar['cbs']>=2 and bar['del']=='🗑 Удалить выбранные (%d)'%bar['cbs'] and bar['allDis'] is True,bar)
   await pg.locator('#taskMergeClear').click();await pg.wait_for_timeout(300)
   bar=await pg.evaluate(BAR);ck(T+'_reset',bar['checked']==0 and not bar['bar'],bar)
   await pg.close()
  # гость: ни 🗑, ни массового удаления
  seed();mode={'answer':False}
  pg=await b.new_page(viewport={'width':1440,'height':900});pg.set_default_timeout(15000);page_hooks(pg,mode)
  await open_map(pg,'bd_g','classic_light')
  cbs=await pg.evaluate("()=>[...document.querySelectorAll('#tasksFullList .task-merge-cb')].slice(0,2).map(c=>{c.checked=true;c.dispatchEvent(new Event('change',{bubbles:true}));return 1}).length")
  await pg.wait_for_timeout(300)
  g=await pg.evaluate("()=>({del:!!document.getElementById('taskBulkDelBtn'),trash:document.querySelectorAll('#tasksFullList [data-act=\"delete\"]').length})")
  ck('guest_no_delete',not g['del'] and g['trash']==0,[cbs,g])
  await pg.close();await b.close()
try:
 asyncio.run(main())
except Exception as e:
 import traceback;report['crash']=traceback.format_exc();ck('stand_completed',False,str(e)[:300])
finally:
 srv.shutdown()
ck('no_js_errors',not report['errors'] and not report['console_errors'] and not report['bad_responses'],[report['errors'][:3],report['console_errors'][:3],report['bad_responses'][:3]])
ck('source_db_unchanged',hashlib.sha256(SOURCE.read_bytes()).hexdigest()==sha,None)
report['fail']=[k for k,v in report['checks'].items() if not v['ok']]
(OUT/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=1))
print('CHECKS',len(report['checks']),'FAIL',report['fail'],flush=True)
