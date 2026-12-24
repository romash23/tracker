"""П.6 live Flask/Chromium: Гант и окно «Карманы» видят проверки карты.
Сценарии: проверка карты без дат -> строка Ганта с пометкой «нет даты»; этап кончился до окна -> строка
«просрочено: этап до …» и красная точка; baseline deadline в прошлом при идущем этапе -> НЕ просрочено;
карман «P6 тест» без дат начала: год из названия (P6 тест_2026) и из окончания этапа (p6_late, до понедельника
текущей недели, всегда в году TODAY за 4+ дня до конца года — RUN=TODAY+14 может уйти в следующий год) -> «факт 2».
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
TODAY=amap.samara_today();DAY=TODAY.isoformat();MON=(TODAY-timedelta(days=TODAY.weekday()))
FROM=MON.isoformat();TO=(TODAY+timedelta(days=27)).isoformat()
LATE=(MON-timedelta(days=4)).isoformat();RUN=(TODAY+timedelta(days=14)).isoformat()
YEAR=TODAY.year
bank=db.query('SELECT * FROM departments ORDER BY id LIMIT 1')[0]['id']
db.exec("UPDATE tasks SET status='cancelled',map_status='Отмена'")
PK='P6 тест'
rows=[('p6_nodate','P6 без даты этапа','Реализация',None,None,PK+'_%d'%YEAR),
      ('p6_late','P6 этап просрочен','Проверка',LATE,(TODAY+timedelta(days=300)).isoformat(),PK),
      ('p6_base','P6 baseline в прошлом','Проверка',RUN,(TODAY-timedelta(days=5)).isoformat(),''),
      ('p6_closed','P6 закрыта без даты','Завершено',None,None,'')]
for tid,name,st,en,dl,pk in rows:
 db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,deadline,map_status,map_plan_end,lead_department,created_at,pocket) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
         (tid,name,'done' if st=='Завершено' else 'active','audit','корпоративная',dl,st,en,bank,DAY,pk))
 db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,100)',(tid,bank))
db.exec('INSERT INTO pockets (name, direction, year, is_active, sort, plan_count) VALUES (?,?,?,?,?,?)',(PK,'корпоративная',YEAR,1,0,3))
from auth import hash_kody
db.user_create('p6_ui',hash_kody('test-only'),'admin','P6 UI','')
@app.route('/__test_login')
def login():
 from flask import session
 session['uid']=db.query_one("SELECT id FROM users WHERE username='p6_ui'")['id'];return 'ok'
from werkzeug.serving import make_server
srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start();BASE='http://127.0.0.1:'+str(srv.server_port)
from playwright.async_api import async_playwright
report={'checks':{},'screenshots':[],'errors':[],'console_errors':[],'source_sha256':sha,'dates':{'today':DAY,'from':FROM,'to':TO,'late':LATE}}
def ck(k,ok,info=None):
 report['checks'][k]={'ok':bool(ok),'info':info}
 if not ok:print('FAIL',k,str(info)[:400],flush=True)
async def ready(pg):
 await pg.wait_for_load_state('networkidle');await pg.evaluate('document.fonts.ready');await pg.wait_for_timeout(250)
async def shot(pg,name,el=None):
 await ready(pg)
 if 'noshot' in sys.argv:return
 p=OUT/(name+'.png')
 if el is not None:await el.screenshot(path=str(p))
 else:await pg.screenshot(path=str(p))
 report['screenshots'].append(str(p.relative_to(W)))
ROW_JS="""ids=>Object.fromEntries(ids.map(id=>{const r=document.querySelector('#ganttBox .gg-task-row[data-tid="'+id+'"]');
 if(!r)return [id,null];const n=r.querySelector('.gg-nodate'),d=r.querySelector('.gg-dot'),s=r.querySelectorAll('.gg-sau').length;
 let nb=null,tr=null;if(n){const a=n.getBoundingClientRect();nb={w:a.width,h:a.height,x:a.x};const t=n.parentElement.getBoundingClientRect();tr={x:t.x,w:t.width}}
 return [id,{nodate:n?n.textContent.trim():'',late:n?n.classList.contains('gg-nodate-late'):false,dot:d?d.className:'',dotTitle:d?(d.getAttribute('title')||''):'',bars:s,nb:nb,tr:tr}]}))"""
IDS=['p6_nodate','p6_late','p6_base','p6_closed']
async def main():
 async with async_playwright() as pw:
  br=await pw.chromium.launch(headless=True,args=['--no-sandbox'])
  for skin,theme in [('classic','light'),('new','dark')]:
   tag=skin+'_'+theme
   ctx=await br.new_context(viewport={'width':1440,'height':1000},timezone_id='Europe/Samara')
   await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+')')
   pg=await ctx.new_page();pg.set_default_timeout(15000);pg.on('dialog',lambda d:d.accept())
   pg.on('pageerror',lambda e:report['errors'].append(str(e)));pg.on('console',lambda m:report['console_errors'].append(m.text) if m.type=='error' else None)
   await pg.goto(BASE+'/__test_login')
   await pg.goto(BASE+'/plugins/gantt/',wait_until='networkidle')
   await pg.locator('#fFrom').fill(FROM);await pg.locator('#fTo').fill(TO);await pg.locator('#fApply').click()
   await pg.locator('#ggShowSeg [data-v="tasks"]').click();await ready(pg)
   for view in ('day','week'):
    await pg.locator('#ggViewSeg [data-v="'+view+'"]').click();await ready(pg)
    rs=await pg.evaluate(ROW_JS,IDS)
    nd,lt,bs,cl=(rs[i] for i in IDS)
    ck(f'{tag}_{view}_nodate_row',nd and nd['nodate']=='нет даты' and nd['bars']==0 and not nd['late'],nd)
    ck(f'{tag}_{view}_nodate_inside_track',nd and nd['nb'] and nd['nb']['h']>=14 and nd['nb']['x']>=nd['tr']['x'] and nd['nb']['w']<nd['tr']['w'],nd)
    ck(f'{tag}_{view}_late_row',lt and lt['late'] and lt['nodate'].startswith('просрочено: этап до') and 'overdue' in lt['dot'] and 'Просрочено' in lt['dotTitle'],lt)
    ck(f'{tag}_{view}_baseline_not_overdue',bs and bs['bars']>0 and 'overdue' not in bs['dot'] and not bs['nodate'],bs)
    ck(f'{tag}_{view}_closed_hidden',cl is None,cl)
    zi=await pg.evaluate("""()=>{const n=document.querySelector('#ganttBox .gg-nodate'),l=document.querySelector('#ganttBox .gg-today-line');
     if(!n)return null;const c=getComputedStyle(n);return {chip:parseInt(c.zIndex)||0,line:l?(parseInt(getComputedStyle(l).zIndex)||0):0,bg:c.backgroundColor}}""")
    ck(f'{tag}_{view}_chip_above_today',zi and zi['chip']>zi['line'] and zi['bg'] not in ('rgba(0, 0, 0, 0)','transparent'),zi)
    await shot(pg,f'gantt_{view}_{tag}')
   await ctx.close()
   # окно «Карманы»
   ctx=await br.new_context(viewport={'width':1440,'height':1000},timezone_id='Europe/Samara')
   await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+')')
   pg=await ctx.new_page();pg.set_default_timeout(15000)
   pg.on('pageerror',lambda e:report['errors'].append(str(e)));pg.on('console',lambda m:report['console_errors'].append(m.text) if m.type=='error' else None)
   await pg.goto(BASE+'/__test_login');await pg.goto(BASE+'/',wait_until='networkidle')
   tab=await pg.evaluate("""()=>{const b=document.getElementById('openPocketsBtn');if(!b)return null;const p=b.closest('[data-panel],[id^="panel"],.tab-panel,section');return p?(p.dataset.panel||p.id):''}""")
   for t in await pg.locator('[data-tab]').all():
    if await pg.locator('#openPocketsBtn').is_visible():break
    try:await t.click();await ready(pg)
    except Exception:pass
   ck(f'{tag}_pockets_btn_visible',await pg.locator('#openPocketsBtn').is_visible(),tab)
   await pg.locator('#openPocketsBtn').click()
   # «факт N» показывается в строках справочника (кнопка «📋 Справочник и планы»), название кармана — значение input
   await pg.wait_for_selector('#pkHead [data-act="edopen"]',timeout=15000)
   d=pg.locator('#pkDirSeg button[data-dir="корпоративная"]')
   if await d.count():await d.first.click();await ready(pg)
   await pg.locator('#pkHead [data-act="edopen"]').click()
   await pg.wait_for_selector('#pkBody .pk-edrow .pk-cnt',timeout=15000)
   info=await pg.evaluate("""pk=>{for(const r of document.querySelectorAll('#pkBody .pk-edrow')){const i=r.querySelector('input[data-edname]'),c=r.querySelector('.pk-cnt');if(i&&c&&i.value.trim()===pk)return {cnt:c.textContent.trim(),dir:r.dataset.dir}}return {cnt:null,names:[...document.querySelectorAll('#pkBody .pk-edrow input[data-edname]')].map(x=>x.value).slice(0,30)}}""",PK)
   ck(f'{tag}_pocket_fact_2',info.get('cnt')=='факт 2',info)
   api=await pg.evaluate("y=>fetch('/api/plugins/pockets/data?year='+y,{cache:'no-store'}).then(r=>r.json())",YEAR)
   fact={p['name']:p.get('fact') for p in api.get('pockets',[]) if p.get('direction')=='корпоративная'}
   ck(f'{tag}_pocket_api_fact',fact.get(PK)==2,fact.get(PK))
   box=pg.locator('.pk-box').first
   await shot(pg,f'pockets_{tag}',box if await box.count() else None)
   await ctx.close()
  await br.close()
 report['source_unchanged']=hashlib.sha256(SOURCE.read_bytes()).hexdigest()==sha
 ck('source_unchanged',report['source_unchanged'])
 ck('no_js_errors',not report['errors'],report['errors'][:5])
 ck('no_console_errors',not report['console_errors'],report['console_errors'][:5])
try:asyncio.run(main())
finally:srv.shutdown()
(OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=1))
fails=[k for k,v in report['checks'].items() if not v['ok']]
print('CHECKS',len(report['checks']),'FAIL',fails,flush=True)
sys.exit(1 if fails else 0)
