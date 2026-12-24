"""v1.26 live Flask/Chromium: shared load, virtual stage, manual edits and no score writes.
Run with TRACKER_WORKSPACE, TRACKER_TEST_SOURCE_DB, TRACKER_TEST_OUTPUT; noshot skips PNG.
Only a disposable copy of real application/database is changed. No tested API mocking.
"""
import os
os.environ['OPENBLAS_NUM_THREADS']='1'
import sys,shutil,threading,asyncio,json,logging,io,contextlib,hashlib,sqlite3,re
from pathlib import Path
from datetime import date,timedelta
CORE=Path(__file__).resolve().parents[1]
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
import audit_map_import as amap,tb_banks
TODAY=amap.samara_today();DAY=TODAY.isoformat();MON=(TODAY-timedelta(days=TODAY.weekday())).isoformat();END=(TODAY+timedelta(days=20)).isoformat()
deps=db.query('SELECT * FROM departments ORDER BY id LIMIT 2');b0,b1=[d['id'] for d in deps];a0,a1=[tb_banks.dep_abbr(d) for d in deps]
# Eliminate stale real tasks from our numerical fixture only in this disposable database.
db.exec("UPDATE tasks SET status='cancelled',map_status='Отмена'")
for tid,name,kind,status,end,scores in [
 ('ui_scores','Единая нагрузка: Excel','розничная','Проверка',END,{a0:2,a1:1}),
 ('ui_parts','Единая нагрузка: участники','корпоративная','Подготовка',END,{}),
 ('ui_over','Просроченный этап','розничная','Проверка',(TODAY-timedelta(days=3)).isoformat(),{a0:8}),
 ('ui_nodate','Без окончания этапа','розничная','Проверка','tbt',{a0:9})]:
 db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,lead_department,deadline,map_status,map_plan_end,map_scores_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)',(tid,name,'active','audit',kind,b0,END if tid!='ui_nodate' else '',status,end,json.dumps(scores,ensure_ascii=False),DAY+' 09:00:00'))
 for did,share in [(b0,100),(b1,50)]:db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,?)',(tid,did,share))
u=db.query_one("SELECT * FROM users WHERE role='admin' LIMIT 1")
@app.route('/__test_login')
def login():
 from flask import session
 session['uid']=u['id'];return 'ok'
from werkzeug.serving import make_server
srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start();BASE='http://127.0.0.1:'+str(srv.server_port)
from playwright.async_api import async_playwright
report={'checks':{},'screenshots':[],'errors':[],'console_errors':[],'source_sha256':sha}
def ck(k,ok,info=None):
 report['checks'][k]={'ok':bool(ok),'info':info}
 if not ok:print('FAIL',k,str(info)[:500],flush=True)
def close(x,y):return abs(float(x)-float(y))<.011
async def api(pg,path,body=None):
 return await pg.evaluate("""async ({path,body})=>{if(body!==null){try{return await window.trkApiJson(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})}catch(e){return {error:String(e)}}}const r=await fetch(path,{cache:'no-store'});return await r.json()}""",{'path':path,'body':body})
async def ready(pg):
 await pg.wait_for_load_state('networkidle');await pg.wait_for_function("!document.querySelector('#globalLoader.active')");await pg.evaluate('document.fonts.ready')
async def shot(pg,name):
 await ready(pg)
 if 'noshot' in sys.argv:return
 p=OUT/(name+'.png');await pg.screenshot(path=str(p));report['screenshots'].append(str(p.relative_to(W)))
async def gdata(pg):return await api(pg,'/api/plugins/gantt/data?from='+MON+'&to='+END+'&view=week')
async def parity(pg,tag,expected):
 m=await api(pg,'/api/tracker/map/load');g=await gdata(pg);r=await api(pg,'/api/plugins/rating/data?as_of='+DAY)
 report[tag+'_apis']={'map':m,'gantt':g,'rating':r}
 tasks={t['id']:t for t in g['tasks']};items={t['id']:t for t in amap.calc_load(db,DAY)['items']};ov={(x['task'],x['bank'],x['week']):x['value'] for x in g.get('task_overrides',[])}
 for tid,vals in expected.items():
  t=tasks[tid]
  for did,abbr,want in [(b0,a0,vals[0]),(b1,a1,vals[1])]:
   stages=[s for s in t['stages'] if s.get('start') and (s.get('week_start') or s['start'])<=MON<=(s.get('end') or s['start'])]
   value=float((stages[-1]['weight'] if stages else 0) or 0)*t['bank_coefs'].get(did,0)
   value=ov.get((tid,did,MON),value)
   got=[m['tasks'][tid]['banks'][did]['load'],items[tid]['loads'][abbr],value]
   ck(tag+'_'+tid+'_'+abbr,all(close(v,want) for v in got),{'values':got,'expected':want})
 sums={a0:sum(x[0] for x in expected.values()),a1:sum(x[1] for x in expected.values())}
 rows={row['bank']:row['lead']+row['member'] for row in r['load']['rows']}
 ck(tag+'_rating_API_totals',all(close(rows[k],v) for k,v in sums.items()),{'actual':rows,'expected':sums})
 for tid in ['ui_over','ui_nodate']:
  ck(tag+'_'+tid+'_zero',tid not in items and all(v['load']==0 for v in m['tasks'][tid]['banks'].values()) and (tid not in tasks or not any(s.get('start') for s in tasks[tid]['stages'])))
 ck(tag+'_overdue',m['tasks']['ui_over']['overdue'])
 ck(tag+'_virtual_stage',tasks['ui_parts']['stages'][0]['start']==DAY and tasks['ui_parts']['stages'][0]['week_start']==MON and tasks['ui_parts']['stages'][0]['end']==END,tasks['ui_parts']['stages'])
 raw=db.query_one("SELECT * FROM tasks WHERE id='ui_parts'")
 ck(tag+'_no_autofill',not raw.get('start_date') and not any(raw.get(k) for k in raw if k.startswith('stage_') and k.endswith('_start')))
 return m,g,r
async def main():
 async with async_playwright() as pw:
  br=await pw.chromium.launch(headless=True,args=['--no-sandbox'])
  for skin,theme in [('classic','light'),('new','dark')]:
   tag=skin+'_'+theme;ctx=await br.new_context(viewport={'width':1440,'height':1000},timezone_id='Europe/Samara')
   await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+')')
   pg=await ctx.new_page();pg.set_default_timeout(18000)
   pg.on('pageerror',lambda e:report['errors'].append(str(e)))
   pg.on('console',lambda m:report['console_errors'].append(m.text) if m.type=='error' else None)
   db.exec("DELETE FROM gantt_task_load_overrides WHERE task_id IN ('ui_scores','ui_parts')")
   await pg.goto(BASE+'/__test_login');await pg.goto(BASE+'/',wait_until='networkidle');await pg.locator('[data-tab="tasks"]').first.click();await ready(pg)
   if await pg.locator('td.kp-ld').count()==0:await pg.click('#kpLoadBtn')
   await pg.wait_for_selector('.kp-row[data-id="ui_scores"] td.kp-ld')
   # Reset fixtures via shared table (only disposable DB) before second matrix case.
   await parity(pg,tag+'_base',{'ui_scores':[2,1],'ui_parts':[1.05,.35]})
   ck(tag+'_overdue_UI',await pg.locator('.kp-row[data-id="ui_over"] .kp-overdue').count()>0)
   await pg.click('#kpLoadEditBtn');cell=pg.locator('.kp-row[data-id="ui_parts"] td.kp-ld[data-ld-bank="'+b0+'"]');await cell.dblclick();inp=cell.locator('input.kp-ld-inp');await inp.fill('3');await inp.press('Enter')
   await pg.click('#kpLoadSaveBtn');await pg.wait_for_function("!document.querySelector('#kpLoadSaveBtn') || getComputedStyle(document.querySelector('#kpLoadSaveBtn')).display==='none'")
   await parity(pg,tag+'_map_edit',{'ui_scores':[2,1],'ui_parts':[3,.35]})
   ck(tag+'_scores_unchanged',not amap.scores_of(db.query_one("SELECT map_scores_json FROM tasks WHERE id='ui_parts'")['map_scores_json']))
   await shot(pg,'map_shared_'+tag)
   post=await api(pg,'/api/plugins/gantt/task_override',{'task_id':'ui_scores','items':[{'bank':b0,'week':MON,'value':4}]})
   ck(tag+'_gantt_write',post.get('success'),post)
   _,g,r=await parity(pg,tag+'_gantt_edit',{'ui_scores':[4,1],'ui_parts':[3,.35]})
   await pg.locator('[data-tab="rating"]').first.click();await pg.wait_for_selector('#ratingLoadDate');await pg.locator('#ratingLoadDate').fill(DAY);await pg.locator('#ratingLoadDate').dispatch_event('change')
   await pg.wait_for_selector('#ratingLoadChart .rl-total');await ready(pg)
   titles=await pg.locator('#ratingLoadChart .rl-total').evaluate_all('(es)=>es.map(e=>e.title)')
   actual={x.rsplit(':',1)[0]:float(x.rsplit(':',1)[1].strip().replace(',','.').replace('\u00a0','').replace(' ','')) for x in titles}
   want={x['bank']:x['lead']+x['member'] for x in r['load']['rows'] if x['lead']+x['member']>0}
   ck(tag+'_rating_UI_numbers',actual.keys()==want.keys() and all(close(actual[k],v) for k,v in want.items()),{'actual':actual,'expected':want})
   await shot(pg,'rating_shared_'+tag)
   gp=await ctx.new_page();gp.on('pageerror',lambda e:report['errors'].append('gantt:'+str(e)));await gp.goto(BASE+'/plugins/gantt/',wait_until='networkidle')
   await gp.locator('#fFrom').fill(MON);await gp.locator('#fTo').fill(END);await gp.locator('#fApply').click();await gp.locator('#ggShowSeg [data-v="tasks"]').click();await gp.locator('#ggViewSeg [data-v="week"]').click();await gp.wait_for_selector('.gg-task-row[data-tid="ui_parts"]')
   for tid in ['ui_scores','ui_parts']:await gp.locator('.gg-task-row[data-tid="'+tid+'"] .gg-task-name').click()
   await gp.wait_for_selector('.gg-sub-row[data-tid="ui_parts"]')
   for tid,want in [('ui_scores',4),('ui_parts',3)]:
    text=await gp.locator('.gg-sub-row[data-tid="'+tid+'"][data-bank="'+b0+'"] .gg-bank-cell').first.inner_text()
    ck(tag+'_gantt_UI_'+tid,close(text.replace(',','.'),want),text)
   ck(tag+'_gantt_stage_UI',await gp.locator('.gg-task-row[data-tid="ui_parts"] .gg-sau').count()>0)
   await shot(gp,'gantt_shared_'+tag);await gp.close();await ctx.close()
  await br.close()
try:asyncio.run(main())
except Exception:
 import traceback
 report['exception']=traceback.format_exc();print(report['exception'],flush=True)
finally:
 srv.shutdown();ck('source_unchanged',hashlib.sha256(SOURCE.read_bytes()).hexdigest()==sha)
 ck('console_clean',not report['errors'] and not report['console_errors'],{'js':report['errors'],'console':report['console_errors']})
 (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str))
 shutil.rmtree(C,ignore_errors=True)
 bad=[k for k,v in report['checks'].items() if not v['ok']];print('CHECKS',len(report['checks']),'FAIL',bad,flush=True)
 if bad or report.get('exception'):raise SystemExit(1)
