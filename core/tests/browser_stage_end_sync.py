"""v1.26 live Flask/Chromium: shared load, virtual stage, manual edits and no score writes.
Run with TRACKER_WORKSPACE, TRACKER_TEST_SOURCE_DB, TRACKER_TEST_OUTPUT; noshot skips PNG.
Only a disposable copy of real application/database is changed. No tested API mocking.
"""
import os
os.environ['OPENBLAS_NUM_THREADS']='1'
import sys,shutil,threading,asyncio,json,logging,io,contextlib,hashlib,sqlite3,re
from pathlib import Path
from datetime import date,timedelta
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
import audit_map_import as amap,tb_banks
TODAY=amap.samara_today();DAY=TODAY.isoformat();MON=(TODAY-timedelta(days=TODAY.weekday())).isoformat();END=(TODAY+timedelta(days=20)).isoformat()
deps=db.query('SELECT * FROM departments ORDER BY id LIMIT 1');bank=deps[0]['id']
db.exec("UPDATE tasks SET status='cancelled',map_status='Отмена'")
ORIGINAL=(TODAY-timedelta(days=21)).isoformat(); E0=(TODAY+timedelta(days=7)).isoformat(); E1=(TODAY+timedelta(days=20)).isoformat()
for tid,name,st,en in [('s_historical','АП идентификации модельного риска на этапе мониторинга и эксплуатации моделей','Проверка',E0),('s_blank','Без даты этапа','Проверка',''),('s_prep','Подготовка','Подготовка',E1),('s_real','Реализация','Реализация',E1),('s_eval','Оценка ТБ','Оценка',E1)]:
 db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,deadline,map_status,map_plan_end,lead_department,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)',(tid,name,'active','audit','розничная',ORIGINAL,st,en,bank,DAY))
 db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,100)',(tid,bank))
from auth import hash_kody
u=db.user_create('stage_ui',hash_kody('test-only'),'admin','Stage UI','')
@app.route('/__test_login')
def login():
 from flask import session
 session['uid']=db.query_one("SELECT id FROM users WHERE username='stage_ui'")['id'];return 'ok'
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
async def main():
 async with async_playwright() as pw:
  br=await pw.chromium.launch(headless=True,args=['--no-sandbox'])
  for skin,theme in [('classic','light'),('new','dark')]:
   tag=skin+'_'+theme
   if "stage_проверка_нжя_end" in {r["name"] for r in db.query("PRAGMA table_info(tasks)")}:
    db.exec("UPDATE tasks SET map_plan_end=?,\"stage_проверка_нжя_end\"=NULL WHERE id='s_historical'",(E0,))
   else:db.exec("UPDATE tasks SET map_plan_end=? WHERE id='s_historical'",(E0,))
   ctx=await br.new_context(viewport={'width':1440,'height':1000},timezone_id='Europe/Samara')
   await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+')')
   pg=await ctx.new_page();pg.set_default_timeout(12000);pg.on('dialog',lambda d:d.accept())
   pg.on('pageerror',lambda e:report['errors'].append(str(e)));pg.on('console',lambda m:report['console_errors'].append(m.text) if m.type=='error' else None)
   await pg.goto(BASE+'/__test_login');await pg.goto(BASE+'/',wait_until='networkidle');await pg.locator('[data-tab="tasks"]').first.click();await ready(pg)
   headers=(await pg.locator('.kp-table thead').inner_text()).replace('\u00ad','')
   ck(tag+'_one_date_column','ДЕДЛАЙН' not in headers.upper() and 'ДАТА ПЛАН. ЗАВЕРШ.' in headers.upper().replace('\xa0',' '),headers)
   row=pg.locator('.kp-row[data-id="s_historical"]');await row.wait_for()
   ck(tag+'_blank_end',not (await pg.locator('.kp-row[data-id="s_blank"] .kp-planend').inner_text()).strip().replace('—',''))
   await pg.evaluate("window.__trkRequestTaskEdit(window.__trkState.tasks.find(t=>t.id==='s_historical'))")
   await pg.locator('#tsumConfirmYes').click();await pg.wait_for_selector('#taskModal.active')
   er=pg.locator('.task-stage-row').filter(has=pg.locator('[data-stage="проверка_нжя"]'))
   raw=db.query_one("SELECT * FROM tasks WHERE id='s_historical'");expected=amap.map_end(raw)
   ck(tag+'_card_end',await er.locator('.task-stage-end').input_value()==expected,expected)
   ck(tag+'_card_endonly_enabled',await er.locator('.task-stage-active').is_checked() and await er.locator('.task-stage-end').is_enabled())
   ck(tag+'_card_no_start',await er.locator('.task-stage-start').input_value()=='')
   await pg.locator('.task-stage-active[data-stage="оценка_тб"]').check();ck(tag+'_final_end_editable',await pg.locator('.task-stage-end[data-stage-idx="7"]').is_enabled())
   ck(tag+'_original_deadline',await pg.locator('#task_deadline').input_value()==ORIGINAL)
   await er.scroll_into_view_if_needed();await shot(pg,'card_before_'+tag);await pg.keyboard.press('Escape')
   await row.locator('[data-kp-edit="mapst"]').last.click();await pg.wait_for_selector('#kpEdPop')
   await pg.locator('#kpEdEnd').fill(E1);await pg.locator('#kpEdEnd').dispatch_event('change')
   await pg.wait_for_timeout(200)
   if await pg.locator('#kpEdReason').is_visible():await pg.locator('#kpEdReason').fill('Регрессия: перенос этапа без изменения исходного дедлайна')
   await pg.locator('#kpEdPop [data-ed="save"]').click();await pg.wait_for_function("!document.querySelector('#kpEdPop')")
   await ready(pg);await pg.reload(wait_until='networkidle');await pg.locator('[data-tab="tasks"]').first.click();await ready(pg)
   st=await api(pg,'/api/tracker/state');t=next(x for x in st['tasks'] if x['id']=='s_historical');endstage=next(x for x in t['stages'] if x['key']=='проверка_нжя')
   ck(tag+'_map_sync',t['map_end']==E1 and endstage['end']==E1 and endstage['start']=='',t)
   ck(tag+'_baseline_unchanged',t['deadline']==ORIGINAL)
   await shot(pg,'map_after_'+tag)
   await pg.evaluate("window.__trkRequestTaskEdit(window.__trkState.tasks.find(t=>t.id==='s_historical'))");await pg.locator('#tsumConfirmYes').click();await pg.wait_for_selector('#taskModal.active')
   er=pg.locator('.task-stage-row').filter(has=pg.locator('[data-stage="проверка_нжя"]'));ck(tag+'_reload_card_sync',await er.locator('.task-stage-end').input_value()==E1)
   await er.locator('.task-stage-end').fill(E1);await er.locator('.task-stage-end').dispatch_event('change');ck(tag+'_no_deadline_clamp',await er.locator('.task-stage-end').input_value()==E1)
   await er.scroll_into_view_if_needed();await shot(pg,'card_after_'+tag);await pg.keyboard.press('Escape')
   gp=await ctx.new_page();gp.on('pageerror',lambda e:report['errors'].append('gantt:'+str(e)))
   await gp.goto(BASE+'/plugins/gantt/',wait_until='networkidle');await gp.locator('#fFrom').fill(MON);await gp.locator('#fTo').fill(E1);await gp.locator('#fApply').click();await gp.locator('#ggShowSeg [data-v="tasks"]').click()
   gd=await api(gp,'/api/plugins/gantt/data?from='+MON+'&to='+E1); gt=next(x for x in gd['tasks'] if x['id']=='s_historical');ck(tag+'_gantt_end_sync',any(x['end']==E1 for x in gt['stages']),gt['stages'])
   for mode in ['week','day','month']:
    await gp.locator('#ggViewSeg [data-v="'+mode+'"]').click();await gp.wait_for_selector('.gg-task-row[data-tid="s_historical"] .gg-sau')
    data=await gp.evaluate("""()=>{let ids=['s_historical','s_prep','s_real','s_eval'];return ids.map(id=>{let r=document.querySelector('.gg-task-row[data-tid="'+id+'"]'),t=r?.querySelector('.gg-track'),s=r?.querySelector('.gg-sau'),i=r?.querySelector('.gg-sau-col>i'),c=i?.parentElement;if(!i||!t||!s)return {id,missing:true};let cols=Array.from(s.querySelectorAll(':scope>.gg-sau-col')),a=s.getBoundingClientRect(),b=c.getBoundingClientRect(),h=t.getBoundingClientRect(),cs=getComputedStyle(s),cell=(a.width+2)/cols.length,seps=[];for(let k=1;k<cols.length;k++)seps.push(cols[k].getBoundingClientRect().left-cols[k-1].getBoundingClientRect().right);let off=r.querySelector('.gg-sau-col>i.gg-sau-off'),offd=null;if(off){let oc=getComputedStyle(off),ob=getComputedStyle(off,'::before');offd={bg:oc.backgroundColor,opacity:oc.opacity,hatch:ob.backgroundImage,inset:[ob.top,ob.left,ob.right,ob.bottom]}}return {id,color:getComputedStyle(i).backgroundColor,fill:(Array.from(c.children).reduce((sum,x)=>sum+(getComputedStyle(x).backgroundColor==='rgba(0, 0, 0, 0)'?0:x.getBoundingClientRect().width),0)+Math.max(0,c.children.length-1)*(parseFloat(getComputedStyle(c).columnGap)||0))/b.width,kids:c.children.length,colw:Math.min(...cols.map(x=>x.getBoundingClientRect().width))/cell,height:a.height/h.height,inner:i.getBoundingClientRect().height/h.height,pad:cs.paddingTop,gap:cs.columnGap,sub:cols.length,substrate:cs.backgroundColor,minsep:seps.length?Math.min(...seps):null,cell,sh:a.height,th:h.height,off:offd}})}""")
    ck(tag+'_'+mode+'_geometry',all(not x.get('missing') and x['fill']>=.99 and x['colw']>=.9 and .78<=x['height']<=.82 for x in data),data)
    ck(tag+'_'+mode+'_contour_separators',all(x.get('pad')=='1px' and x.get('gap')=='2px' and x.get('substrate') not in ('rgba(0, 0, 0, 0)','') and (x['minsep'] is None or x['minsep']>=1.5) for x in data) and any(x.get('sub',0)>1 for x in data),data)
    if mode=='day':
     offs=[x for x in data if x.get('off')]
     ck(tag+'_day_offday_hatch',bool(offs) and all(x['off']['bg']==x['color'] and x['off']['opacity']=='1' and 'repeating-linear-gradient' in x['off']['hatch'] and x['off']['inset']==['0px']*4 for x in offs),data)
    colors={'s_historical':'rgb(253, 230, 138)','s_prep':'rgb(219, 231, 243)','s_real':'rgb(198, 239, 206)','s_eval':'rgb(22, 163, 74)'}
    ck(tag+'_'+mode+'_palette',all(x.get('color')==colors[x['id']] for x in data),data)
    if mode in ('week','day'):await shot(gp,'gantt_'+mode+'_'+tag)
   await gp.close()
   row=pg.locator('.kp-row[data-id="s_historical"]');await row.locator('[data-kp-edit="mapst"]').last.click();await pg.wait_for_selector('#kpEdPop')
   await pg.locator('#kpEdEnd').fill('');await pg.locator('#kpEdEnd').dispatch_event('change');await pg.wait_for_timeout(250)
   await pg.locator('#kpEdPop [data-ed="save"]').click();await pg.wait_for_function("!document.querySelector('#kpEdPop')");await ready(pg)
   st=await api(pg,'/api/tracker/state');t=next(x for x in st['tasks'] if x['id']=='s_historical');ck(tag+'_clear_end',t['map_end']=='' and next(x for x in t['stages'] if x['key']=='проверка_нжя')['end']=='',t)
   ck(tag+'_clear_keeps_baseline',t['deadline']==ORIGINAL)
   await ctx.close()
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
