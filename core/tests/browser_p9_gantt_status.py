"""Фильтр статусов Ганта по «Статусу АП» и период недельного режима по умолчанию (решение Романа 24.12.2026), live Flask/Chromium.
Проверяет: кнопки фильтра = План, Подготовка, Проверка, Реализация, Оценка, Отмена (без «Завершено»); по умолчанию
выбраны все, кроме «Отмены»; отменённая и завершённая проверки скрыты; клик «Отмена» показывает отменённую (строка
«отменена»), выбор сохраняется после перезагрузки; снятие «Проверки» скрывает проверку в этом статусе; период по умолчанию —
понедельник текущей недели … +180 дней с округлением вверх до воскресенья (26 недель), шапка недель = 26 колонок.
Run with TRACKER_WORKSPACE, TRACKER_TEST_SOURCE_DB, TRACKER_TEST_OUTPUT (STAGE_CORE — негатив); noshot без PNG.
Меняется только одноразовая копия БД.
"""
import os
os.environ['OPENBLAS_NUM_THREADS']='1'
import sys,shutil,threading,asyncio,json,logging,io,contextlib,hashlib,sqlite3
from pathlib import Path
from datetime import timedelta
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
TODAY=amap.samara_today();DAY=TODAY.isoformat();MON=TODAY-timedelta(days=TODAY.weekday())
END=MON+timedelta(days=179)
while END.weekday()!=6:END+=timedelta(days=1)
ru=lambda d:d.strftime('%d.%m.%Y')
D=lambda n:(TODAY+timedelta(days=n)).isoformat()
bank=db.query('SELECT * FROM departments ORDER BY id LIMIT 1')[0]['id']
db.exec("UPDATE tasks SET status='cancelled',map_status='Отмена'")
db.exec("UPDATE tasks SET status='done',map_status='Завершено'")      # исходные задачи не мешают: все «Завершено»
def add(tid,name,st,status='active',**kw):
 db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,map_status,lead_department,created_at) VALUES (?,?,?,?,?,?,?,?)',(tid,name,status,'audit','корпоративная',st,bank,DAY))
 db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,100)',(tid,bank))
 for k,v in kw.items():db.exec('UPDATE tasks SET "%s"=? WHERE id=?'%k,(v,tid))
add('p9_plan','P9 план','',map_plan_end=D(20))
add('p9_prep','P9 подготовка','Подготовка',**{'stage_подготовка_start':D(-3),'stage_подготовка_end':D(20)})
add('p9_check','P9 проверка','Проверка',**{'stage_проверка_нжя_start':D(-3),'stage_проверка_нжя_end':D(20)})
add('p9_real','P9 реализация','Реализация',map_plan_end=D(20))
add('p9_eval','P9 оценка','Оценка',**{'stage_оценка_тб_start':D(-3),'stage_оценка_тб_end':D(20)})
add('p9_cancel','P9 отменена','Отмена',status='cancelled')
add('p9_done','P9 завершена','Завершено',status='done',map_plan_end=D(20))
OPEN=['p9_plan','p9_prep','p9_check','p9_real','p9_eval'];IDS=OPEN+['p9_cancel','p9_done']
from auth import hash_kody
db.user_create('p9_ui',hash_kody('test-only'),'admin','P9 UI','')
@app.route('/__test_login')
def login():
 from flask import session
 session['uid']=db.query_one("SELECT id FROM users WHERE username='p9_ui'")['id'];return 'ok'
from werkzeug.serving import make_server
srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start();BASE='http://127.0.0.1:'+str(srv.server_port)
from playwright.async_api import async_playwright
report={'checks':{},'screenshots':[],'errors':[],'console_errors':[],'source_sha256':sha,'dates':{'today':DAY,'from':MON.isoformat(),'to':END.isoformat()}}
def ck(k,ok,info=None):
 report['checks'][k]={'ok':bool(ok),'info':info}
 if not ok:print('FAIL',k,str(info)[:400],flush=True)
async def ready(pg):
 await pg.wait_for_load_state('networkidle');await pg.evaluate('document.fonts.ready');await pg.wait_for_timeout(300)
async def shot(pg,name,el=None):
 await ready(pg)
 if 'noshot' in sys.argv:return
 p=OUT/(name+'.png')
 if el is not None:await el.screenshot(path=str(p))
 else:await pg.screenshot(path=str(p))
 report['screenshots'].append(str(p.relative_to(W)))
SEG_JS="()=>[...document.querySelectorAll('#ggStatusSeg button')].map(b=>({v:b.dataset.v,t:b.textContent.trim(),on:b.classList.contains('active'),vis:b.getBoundingClientRect().width>0}))"
ROWS_JS="ids=>Object.fromEntries(ids.map(id=>{const r=document.querySelector('#ganttBox .gg-task-row[data-tid=\"'+id+'\"]');return [id,r?r.textContent.replace(/\\s+/g,' ').trim().slice(0,120):null]}))"
async def main():
 async with async_playwright() as p:
  br=await p.chromium.launch(args=['--no-sandbox'])
  for skin,theme in (('classic','light'),('new','dark')):
   tag=skin+'_'+theme
   ctx=await br.new_context(viewport={'width':1440,'height':1000},timezone_id='Europe/Samara')
   await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+')')
   pg=await ctx.new_page();pg.set_default_timeout(15000);pg.on('dialog',lambda d:d.accept())
   pg.on('pageerror',lambda e:report['errors'].append(str(e)));pg.on('console',lambda m:report['console_errors'].append(m.text) if m.type=='error' else None)
   reqs=[];pg.on('request',lambda r:reqs.append(r.url) if '/api/plugins/gantt/data' in r.url else None)
   await pg.goto(BASE+'/__test_login')
   await pg.goto(BASE+'/plugins/gantt/',wait_until='networkidle');await ready(pg)
   seg=await pg.evaluate(SEG_JS)
   ck(f'{tag}_buttons',[b['v'] for b in seg]==['План','Подготовка','Проверка','Реализация','Оценка','Отмена'] and all(b['vis'] for b in seg),seg)
   ck(f'{tag}_no_done_button',not any('Заверш' in (b['t']+b['v']) for b in seg),seg)
   ck(f'{tag}_default_on',[b['on'] for b in seg]==[True]*5+[False],seg)
   from urllib.parse import unquote
   st=[unquote(u.split('status=')[1].split('&')[0]) for u in reqs if 'status=' in u]
   ck(f'{tag}_request_status',bool(st) and st[-1]=='План,Подготовка,Проверка,Реализация,Оценка',st[-1:])
   per=await pg.evaluate("()=>({f:document.getElementById('fFromTxt').value,t:document.getElementById('fToTxt').value,fi:document.getElementById('fFrom').value,ti:document.getElementById('fTo').value,view:document.getElementById('fView').value})")
   ck(f'{tag}_default_period',per['f']==ru(MON) and per['t']==ru(END) and per['view']=='week' and (END-MON).days+1>=180 and (END-MON).days+1<187,{'got':per,'want':[ru(MON),ru(END)]})
   await pg.locator('#ggShowSeg [data-v="tasks"]').click();await ready(pg)
   nweeks=await pg.evaluate("()=>document.querySelectorAll('#ganttBox .gg-wk-weeks .gg-wk-week').length")
   ck(f'{tag}_26_weeks',nweeks==26,nweeks)
   rows=await pg.evaluate(ROWS_JS,IDS)
   ck(f'{tag}_default_rows',all(rows[i] for i in OPEN) and rows['p9_cancel'] is None and rows['p9_done'] is None,rows)
   await shot(pg,f'gantt_status_default_{tag}')
   await shot(pg,f'gantt_status_bar_default_{tag}',pg.locator('#ggLoadBar'))
   await pg.locator('#ggStatusSeg [data-v="Отмена"]').click();await ready(pg)
   rows=await pg.evaluate(ROWS_JS,IDS);seg=await pg.evaluate(SEG_JS)
   ck(f'{tag}_cancel_on_shows',seg[-1]['on'] and rows['p9_cancel'] and 'отменена' in rows['p9_cancel'] and rows['p9_done'] is None and all(rows[i] for i in OPEN),rows)
   ls=await pg.evaluate("()=>localStorage.getItem('gg.status4')")
   ck(f'{tag}_saved',ls and 'Отмена' in json.loads(ls),ls)
   await shot(pg,f'gantt_status_bar_cancel_{tag}',pg.locator('#ggLoadBar'))
   await pg.reload(wait_until='networkidle');await ready(pg)
   seg=await pg.evaluate(SEG_JS);rows=await pg.evaluate(ROWS_JS,IDS)
   ck(f'{tag}_saved_after_reload',[b['on'] for b in seg]==[True]*6 and rows['p9_cancel'],{'seg':seg,'cancel':rows['p9_cancel']})
   await pg.locator('#ggStatusSeg [data-v="Проверка"]').click();await ready(pg)
   rows=await pg.evaluate(ROWS_JS,IDS)
   ck(f'{tag}_uncheck_check',rows['p9_check'] is None and rows['p9_prep'] and rows['p9_eval'],rows)
   await ctx.close()
  await br.close()
try:asyncio.run(main())
finally:
 srv.shutdown()
 report['source_unchanged']=hashlib.sha256(SOURCE.read_bytes()).hexdigest()==sha
 fails=[k for k,v in report['checks'].items() if not v['ok']]
 report['fails']=fails
 (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=1))
 print(json.dumps({'checks':len(report['checks']),'fails':fails,'errors':report['errors'],'console_errors':report['console_errors'][:5],'source_unchanged':report['source_unchanged']},ensure_ascii=False))
 sys.exit(1 if fails or report['errors'] or not report['source_unchanged'] else 0)
