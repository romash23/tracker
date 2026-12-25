"""П.6 (критерий Романа 25.12.2026) live Flask/Chromium: правка срока ТЕКУЩЕГО этапа из Ганта.
Сценарий: Гант → ✏️ → общая карточка (iframe) → «Окончание» текущего этапа → Сохранить. Проверяется:
1) колбаска этапа в Ганте меняет длину (число дневных колонок = дни этапа в окне, ширина растёт/падает);
2) дата появляется в карте проверок («Оконч. этапа», «До конца этапа») и в карточке проверки (поле окончания этапа);
3) просрочка пересчитывается: было просрочено → продлили → не просрочено; сократили в прошлое → снова просрочено
   (красная точка Ганта, gantt API overdue, красная дата карты). Исходный дедлайн (baseline) не меняется.
Run with TRACKER_WORKSPACE, TRACKER_TEST_SOURCE_DB, TRACKER_TEST_OUTPUT; noshot без PNG. Меняется только одноразовая копия БД.
"""
import os
os.environ['OPENBLAS_NUM_THREADS']='1'
import sys,shutil,threading,asyncio,json,logging,io,contextlib,hashlib,sqlite3
from pathlib import Path
from datetime import timedelta,date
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
FROM=(MON-timedelta(days=14)).isoformat();TO=(TODAY+timedelta(days=41)).isoformat()
START=TODAY-timedelta(days=14)
E_LATE=TODAY-timedelta(days=3);E_EXT=TODAY+timedelta(days=20);E_BACK=TODAY-timedelta(days=1)
BASE_DL=(TODAY+timedelta(days=60)).isoformat()
TID='p6e_cur';NAME='P6 правка этапа из Ганта'
def fmt(d):return d.strftime('%d.%m.%Y')
def days(a,b):return (b-a).days+1
bank=db.query('SELECT * FROM departments ORDER BY id LIMIT 1')[0]['id']
db.exec("UPDATE tasks SET status='cancelled',map_status='Отмена'")
db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,deadline,map_status,map_plan_end,lead_department,created_at,curator) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
        (TID,NAME,'active','audit','корпоративная',BASE_DL,'Проверка',None,bank,DAY,'Богуш И.'))  # куратор обязателен в карточке
db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,100)',(TID,bank))
def reset():
 db.exec('UPDATE tasks SET deadline=?,map_status=?,map_plan_end=NULL,"stage_проверка_нжя_start"=?,"stage_проверка_нжя_end"=? WHERE id=?',
         (BASE_DL,'Проверка',START.isoformat(),E_LATE.isoformat(),TID))
reset()
from auth import hash_kody
db.user_create('p6e_ui',hash_kody('test-only'),'admin','P6E UI','')
@app.route('/__test_login')
def login():
 from flask import session
 session['uid']=db.query_one("SELECT id FROM users WHERE username='p6e_ui'")['id'];return 'ok'
from werkzeug.serving import make_server
srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start();BASE='http://127.0.0.1:'+str(srv.server_port)
from playwright.async_api import async_playwright
report={'checks':{},'screenshots':[],'errors':[],'console_errors':[],'dialogs':[],'source_sha256':sha,
        'dates':{'today':DAY,'from':FROM,'to':TO,'start':START.isoformat(),'late':E_LATE.isoformat(),'ext':E_EXT.isoformat(),'back':E_BACK.isoformat()}}
def ck(k,ok,info=None):
 report['checks'][k]={'ok':bool(ok),'info':info}
 if not ok:print('FAIL',k,str(info)[:500],flush=True)
async def ready(pg):
 await pg.wait_for_load_state('networkidle');await pg.evaluate('document.fonts.ready');await pg.wait_for_timeout(300)
async def shot(pg,name):
 if 'noshot' in sys.argv:return
 await ready(pg);p=OUT/(name+'.png');await pg.screenshot(path=str(p));report['screenshots'].append(str(p.relative_to(W)))
BAR_JS="""tid=>{const r=document.querySelector('#ganttBox .gg-task-row[data-tid="'+tid+'"]');if(!r)return null;
 const s=[...r.querySelectorAll('.gg-sau')],d=r.querySelector('.gg-dot');
 return {bars:s.length,cols:s.reduce((n,x)=>n+x.querySelectorAll(':scope>.gg-sau-col').length,0),
  w:s.reduce((n,x)=>n+parseFloat(getComputedStyle(x).width),0),
  colors:s.map(x=>{const i=x.querySelector('.gg-sau-col>i');return i?getComputedStyle(i).backgroundColor:''}),
  dot:d?d.className:'',dotTitle:d?(d.getAttribute('title')||''):'',chip:(r.querySelector('.gg-nodate')||{}).textContent||''}}"""
async def gantt_state(pg,view):
 await pg.locator('#ggViewSeg [data-v="'+view+'"]').click();await ready(pg)
 await pg.wait_for_selector('#ganttBox .gg-task-row[data-tid="'+TID+'"]')
 return await pg.evaluate(BAR_JS,TID)
async def api_task(pg):
 d=await pg.evaluate("u=>fetch(u,{cache:'no-store'}).then(r=>r.json())",'/api/plugins/gantt/data?from='+FROM+'&to='+TO)
 return next((x for x in d.get('tasks',[]) if x.get('id')==TID),None)
async def edit_from_gantt(pg,new_end,tag,step):
 await pg.locator('#ggViewSeg [data-v="day"]').click();await ready(pg)
 pen=pg.locator('.gg-edit[data-edit-tid="'+TID+'"]:visible').first
 await pen.click()
 await pg.wait_for_selector('.gg-shared-editor iframe')
 fr=pg.frame_locator('.gg-shared-editor iframe')
 await fr.locator('#tsumConfirmYes').click()
 await fr.locator('#taskModal.active').wait_for()
 row=fr.locator('.task-stage-row').filter(has=fr.locator('[data-stage="проверка_нжя"]'))
 inp=row.locator('.task-stage-end')
 ck(f'{tag}_{step}_card_shows_old_end',await inp.input_value()!='' ,await inp.input_value())
 ck(f'{tag}_{step}_card_end_enabled',await inp.is_enabled())
 await inp.fill(new_end.isoformat());await inp.dispatch_event('change')
 await pg.wait_for_timeout(200)
 ck(f'{tag}_{step}_card_draft',await row.locator('.task-stage-end').input_value()==new_end.isoformat(),await row.locator('.task-stage-end').input_value())
 async with pg.expect_response(lambda r:'/api/tracker/task/save' in r.url and r.request.method=='POST') as resp:
  await fr.locator('#saveTaskBtn').click()
 rr=await resp.value;js=await rr.json()
 ck(f'{tag}_{step}_save_api',rr.status==200 and js.get('success'),js)
 await pg.locator('.gg-shared-editor').wait_for(state='detached')
 await ready(pg)
async def map_state(ctx):
 mp=await ctx.new_page();mp.set_default_timeout(15000);mp.on('dialog',lambda d:d.accept())
 mp.on('pageerror',lambda e:report['errors'].append('map:'+str(e)))
 await mp.goto(BASE+'/',wait_until='networkidle');await mp.locator('[data-tab="tasks"]').first.click();await ready(mp)
 row=mp.locator('.kp-row[data-id="'+TID+'"]');await row.wait_for()
 info=await row.evaluate("""r=>{const e=r.querySelector('td.kp-planend'),n=e?e.nextElementSibling:null;
  return {end:e?e.textContent.trim():'',od:e?e.classList.contains('kp-planend-od'):null,endRed:!!(e&&e.querySelector('.kp-overdue')),
  left:n?n.textContent.trim():'',leftRed:!!(n&&(n.querySelector('.kp-overdue')||n.classList.contains('kp-overdue')))}}""")
 st=await mp.evaluate("()=>fetch('/api/tracker/state',{cache:'no-store'}).then(r=>r.json())")
 t=next(x for x in st['tasks'] if x['id']==TID)
 info['api_map_end']=t.get('map_end');info['api_deadline']=t.get('deadline')
 info['api_stage_end']=next((x.get('end') for x in t.get('stages',[]) if x.get('key')=='проверка_нжя'),None)
 await mp.evaluate("id=>window.__trkRequestTaskEdit(window.__trkState.tasks.find(t=>t.id===id))",TID)
 await mp.locator('#tsumConfirmYes').click();await mp.wait_for_selector('#taskModal.active')
 er=mp.locator('.task-stage-row').filter(has=mp.locator('[data-stage="проверка_нжя"]'))
 info['card_end']=await er.locator('.task-stage-end').input_value()
 info['card_deadline']=await mp.locator('#task_deadline').input_value()
 return mp,er,info
async def main():
 async with async_playwright() as pw:
  br=await pw.chromium.launch(headless=True,args=['--no-sandbox'])
  for skin,theme in [('classic','light'),('new','dark')]:
   tag=skin+'_'+theme;reset()
   ctx=await br.new_context(viewport={'width':1440,'height':1000},timezone_id='Europe/Samara')
   await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+')')
   pg=await ctx.new_page();pg.set_default_timeout(15000)
   pg.on('dialog',lambda d:(report['dialogs'].append(d.message[:120]),asyncio.ensure_future(d.accept())))
   pg.on('pageerror',lambda e:report['errors'].append(str(e)));pg.on('console',lambda m:report['console_errors'].append(m.text) if m.type=='error' else None)
   await pg.goto(BASE+'/__test_login')
   await pg.goto(BASE+'/plugins/gantt/',wait_until='networkidle')
   await pg.locator('#fFrom').fill(FROM);await pg.locator('#fTo').fill(TO);await pg.locator('#fApply').click()
   await pg.locator('#ggShowSeg [data-v="tasks"]').click();await ready(pg)
   # 0) исходно: этап кончился 3 дня назад -> просрочено
   b0=await gantt_state(pg,'day');a0=await api_task(pg)
   report.setdefault('states',{})[tag+'_0']={'bar':b0,'api_overdue':a0 and a0.get('overdue'),'api_stages':a0 and a0.get('stages')}
   ck(f'{tag}_0_cols',b0 and b0['cols']==days(START,E_LATE),b0)
   ck(f'{tag}_0_overdue',b0 and 'overdue' in b0['dot'] and a0 and a0.get('overdue'),{'bar':b0,'api':a0 and a0.get('overdue')})
   await shot(pg,f'gantt_0_late_{tag}')
   mp,er,m0=await map_state(ctx);report['states'][tag+'_0']['map']=m0
   ck(f'{tag}_0_map',m0['end']==fmt(E_LATE) and m0['od'] and m0['card_end']==E_LATE.isoformat(),m0)
   await mp.close()
   # 1) продлили текущий этап из Ганта -> колбаска длиннее, просрочки нет
   await edit_from_gantt(pg,E_EXT,tag,'1ext')
   b1=await gantt_state(pg,'day');a1=await api_task(pg)
   report['states'][tag+'_1']={'bar':b1,'api_overdue':a1 and a1.get('overdue')}
   ck(f'{tag}_1_cols',b1 and b1['cols']==days(START,E_EXT),{'got':b1,'want':days(START,E_EXT)})
   ck(f'{tag}_1_longer',b1 and b0 and b1['w']>b0['w']+1,{'before':b0 and b0['w'],'after':b1 and b1['w']})
   ck(f'{tag}_1_not_overdue',b1 and 'overdue' not in b1['dot'] and a1 and not a1.get('overdue'),{'bar':b1,'api':a1 and a1.get('overdue')})
   await shot(pg,f'gantt_1_extended_{tag}')
   w1=await gantt_state(pg,'week');ck(f'{tag}_1_week_bar',w1 and w1['bars']>=1 and 'overdue' not in w1['dot'],w1)
   await shot(pg,f'gantt_1_extended_week_{tag}')
   mp,er,m1=await map_state(ctx);report['states'][tag+'_1']['map']=m1
   ck(f'{tag}_1_map_end',m1['end']==fmt(E_EXT) and not m1['od'] and not m1['endRed'],m1)
   ck(f'{tag}_1_map_left',m1['left'].startswith(str((E_EXT-TODAY).days)) and 'просроч' not in m1['left'],m1['left'])
   ck(f'{tag}_1_api_sync',m1['api_map_end']==E_EXT.isoformat() and m1['api_stage_end']==E_EXT.isoformat(),m1)
   ck(f'{tag}_1_card_end',m1['card_end']==E_EXT.isoformat(),m1['card_end'])
   ck(f'{tag}_1_baseline_kept',m1['api_deadline']==BASE_DL and m1['card_deadline']==BASE_DL,m1)
   await er.scroll_into_view_if_needed();await shot(mp,f'card_1_extended_{tag}');await mp.keyboard.press('Escape')
   await mp.locator('[data-tab="tasks"]').first.click();await ready(mp)
   await mp.locator('.kp-row[data-id="'+TID+'"]').scroll_into_view_if_needed();await shot(mp,f'map_1_extended_{tag}')
   await mp.close()
   # 2) сократили этап в прошлое (вчера) -> колбаска короче, снова просрочено
   await pg.locator('#ggViewSeg [data-v="day"]').click();await ready(pg)
   await edit_from_gantt(pg,E_BACK,tag,'2back')
   b2=await gantt_state(pg,'day');a2=await api_task(pg)
   report['states'][tag+'_2']={'bar':b2,'api_overdue':a2 and a2.get('overdue')}
   ck(f'{tag}_2_cols',b2 and b2['cols']==days(START,E_BACK),{'got':b2,'want':days(START,E_BACK)})
   ck(f'{tag}_2_shorter',b2 and b1 and b2['w']<b1['w']-1,{'before':b1 and b1['w'],'after':b2 and b2['w']})
   ck(f'{tag}_2_overdue_again',b2 and 'overdue' in b2['dot'] and a2 and a2.get('overdue'),{'bar':b2,'api':a2 and a2.get('overdue')})
   await shot(pg,f'gantt_2_back_{tag}')
   mp,er,m2=await map_state(ctx);report['states'][tag+'_2']['map']=m2
   ck(f'{tag}_2_map_end',m2['end']==fmt(E_BACK) and m2['od'] and m2['endRed'],m2)
   ck(f'{tag}_2_map_left',('просроч' in m2['left']) and m2['left'].count('1')>=1,m2['left'])
   ck(f'{tag}_2_card_end',m2['card_end']==E_BACK.isoformat() and m2['api_stage_end']==E_BACK.isoformat() and m2['api_map_end']==E_BACK.isoformat(),m2)
   ck(f'{tag}_2_baseline_kept',m2['api_deadline']==BASE_DL,m2)
   await mp.keyboard.press('Escape');await mp.locator('[data-tab="tasks"]').first.click();await ready(mp)
   await mp.locator('.kp-row[data-id="'+TID+'"]').scroll_into_view_if_needed();await shot(mp,f'map_2_back_{tag}')
   await mp.close()
   raw=db.query_one('SELECT * FROM tasks WHERE id=?',(TID,))
   ck(f'{tag}_db_stage_end',raw['stage_проверка_нжя_end']==E_BACK.isoformat() and raw['stage_проверка_нжя_start']==START.isoformat() and raw['deadline']==BASE_DL,
      {k:raw[k] for k in ('stage_проверка_нжя_start','stage_проверка_нжя_end','deadline','map_plan_end','map_status')})
   await ctx.close()
  await br.close()
try:asyncio.run(main())
except Exception:
 import traceback
 report['exception']=traceback.format_exc();print(report['exception'],flush=True)
finally:
 srv.shutdown()
 ck('source_unchanged',hashlib.sha256(SOURCE.read_bytes()).hexdigest()==sha)
 ck('no_js_errors',not report['errors'],report['errors'][:5])
 ck('no_console_errors',not report['console_errors'],report['console_errors'][:5])
 (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=1,default=str))
 shutil.rmtree(C,ignore_errors=True)
 bad=[k for k,v in report['checks'].items() if not v['ok']];print('CHECKS',len(report['checks']),'FAIL',bad,flush=True)
 if bad or report.get('exception'):raise SystemExit(1)
