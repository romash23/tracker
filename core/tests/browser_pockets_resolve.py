"""P5+8 live app, disposable source DB; pockets UI resolve + manual choice. noshot supported."""
import os
os.environ['OPENBLAS_NUM_THREADS']='1'
import sys,shutil,threading,asyncio,json,logging,io,contextlib,hashlib,sqlite3,re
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
TODAY=amap.samara_today();DAY=TODAY.isoformat()
TID='p15_t';NAME='P15 экспорт карты корпоративная';TID2='p15_r';NAME2='P15 экспорт карты розничная'
bank=db.query('SELECT * FROM departments ORDER BY id LIMIT 1')[0]['id']
for tid,nm,tt in ((TID,NAME,'корпоративная'),(TID2,NAME2,'розничная')):
 db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,start_date,deadline,map_status,map_plan_end,lead_department,created_at,curator,folder,km) '
         'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(tid,nm,'active','audit',tt,DAY,(TODAY+timedelta(days=60)).isoformat(),'Проверка',
         (TODAY+timedelta(days=20)).isoformat(),bank,DAY,'Куратор1','P15 скрытый комментарий '+tid,''))
 db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,100)',(tid,bank))
from auth import hash_kody
db.user_create('p15_ad',hash_kody('test-only'),'admin','P15 Admin','')
db.user_create('p15_us',hash_kody('test-only'),'user','P15 User','')
@app.route('/__test_login')
def login():
 from flask import session,request
 session['uid']=db.query_one('SELECT id FROM users WHERE username=?',(request.args.get('u','p15_ad'),))['id'];return 'ok'
from werkzeug.serving import make_server
srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start();BASE='http://127.0.0.1:'+str(srv.server_port)
from playwright.async_api import async_playwright
import openpyxl
report={'checks':{},'screenshots':[],'errors':[],'console_errors':[],'dialogs':[],'measure':{},'source_sha256':sha}
def ck(k,ok,info=None):
 report['checks'][k]={'ok':bool(ok),'info':info}
 if not ok:print('FAIL',k,str(info)[:400],flush=True)
async def ready(pg):
 await pg.wait_for_load_state('networkidle');await pg.evaluate('document.fonts.ready');await pg.wait_for_timeout(250)
async def eshot(pg,name,sel):
 if 'noshot' in sys.argv:return
 await ready(pg);p=OUT/(name+'.png');await pg.locator(sel).screenshot(path=str(p));report['screenshots'].append(str(p.relative_to(W)))
async def shot(pg,name):
 if 'noshot' in sys.argv:return
 await ready(pg);p=OUT/(name+'.png');await pg.screenshot(path=str(p));report['screenshots'].append(str(p.relative_to(W)))

# source/target in multiple years with retained plans.
TARGET='P58 справочный';FINAL='P58 итоговый';SOURCE_UNKNOWN='P58 неизвестный'
pid=db.exec('INSERT INTO pockets(name,direction,year,is_active) VALUES (?,?,?,1)',(TARGET,'корпоративная',int(DAY[:4])))
db.exec('INSERT INTO pocket_plans(pocket_id,date_from,date_to,plan_count) VALUES (?,?,?,3)',(pid,DAY[:4]+'-01-01',DAY[:4]+'-12-31'))
async def open_dict(pg,via_api=True):
 if via_api:await pg.evaluate('window.trkOpenPockets({})')
 await pg.wait_for_selector('#pkOverlay .pk-head [data-act]')
 if not await pg.locator('#pkEd').count():await pg.click('#pkHead [data-act="edopen"]')
 await pg.wait_for_selector('#pkEd .pk-unknown-row')
async def main():
 async with async_playwright() as p:
  br=await p.chromium.launch(args=['--no-sandbox'])
  for skin,theme in [('classic','light'),('new','dark')]:
   tag=skin+'_'+theme
   db.exec('UPDATE tasks SET pocket=? WHERE id=?',(SOURCE_UNKNOWN,TID));db.exec('UPDATE tasks SET pocket=? WHERE id=?',(TARGET,TID2))
   db.exec('UPDATE pockets SET name=? WHERE id=?',(TARGET,pid))
   ctx=await br.new_context(viewport={'width':1440,'height':900},locale='ru-RU',timezone_id='Europe/Samara')
   await ctx.add_init_script("localStorage.setItem('trk-theme',%s);localStorage.setItem('trk-skin',%s);localStorage.setItem('trackerActiveTab','tasks');"%(json.dumps(theme),json.dumps(skin)))
   pg=await ctx.new_page();pg.on('pageerror',lambda x:report['errors'].append(str(x)));pg.on('console',lambda x:x.type=='error' and report['console_errors'].append(x.text))
   await pg.goto(BASE+'/__test_login?u=p15_ad');await pg.goto(BASE+'/',wait_until='networkidle')
   await pg.wait_for_selector('#mapPocketsBtn');await pg.click('#mapPocketsBtn');await pg.wait_for_selector('#pkBody .pk-legend');await pg.wait_for_timeout(900)
   ck(tag+'_main_no_unknown_block',await pg.locator('#pkBody .pk-unknown-row,#pkUnknown').count()==0)
   ck(tag+'_legend_points_dict','Справочник и планы' in await pg.locator('#pkBody .pk-legend').inner_text())
   ck(tag+'_modal_on_map',await pg.locator('#panel-tasks.active').count()==1 and await pg.locator('#pkOverlay').is_visible())
   geo=await pg.evaluate("()=>['mapPocketsBtn','mapExportBtn','mapImportBtn'].map(id=>{let r=document.getElementById(id).getBoundingClientRect();return {id,h:r.height,y:r.y}})")
   report['measure'][tag]=geo;ck(tag+'_button_height',max(x['h'] for x in geo)-min(x['h'] for x in geo)<1,geo)
   await shot(pg,'pockets_'+tag)
   await open_dict(pg,False)
   ub=await pg.evaluate("()=>[...document.querySelectorAll('#pkEd .pk-unknown-row')].map(r=>({src:r.dataset.source,col:!!r.closest('.pk-edcol'),btns:[...r.querySelectorAll('[data-resolve]')].map(b=>{let q=b.getBoundingClientRect();return {a:b.dataset.resolve,t:b.textContent.trim(),title:b.title,w:q.width,h:q.height}})}))")
   report['measure'][tag+'_unk']=ub[:3]
   ck(tag+'_unk_in_direction',bool(ub) and all(r['col'] for r in ub if r['src']==SOURCE_UNKNOWN),ub[:2])
   ck(tag+'_unk_icons',all([b['t'] for b in r['btns']]==['➕','🔗','🗑'] for r in ub),ub[:1])
   ck(tag+'_unk_compact',all(b['w']<=30 and b['h']<=24 for r in ub for b in r['btns']),ub[:1])
   ck(tag+'_unk_titles',all(len(b['title'])>15 for r in ub for b in r['btns']),ub[:1])
   await pg.locator('#pkEd .pk-unknown-row').filter(has_text=SOURCE_UNKNOWN).locator('[data-resolve="delete"]').hover();await pg.wait_for_timeout(300)
   await shot(pg,'dict_unknown_'+tag)
   row=pg.locator('.pk-unknown-row').filter(has_text=SOURCE_UNKNOWN);await row.locator('[data-resolve="merge"]').click()
   await pg.wait_for_selector('#pkResolve .pk-rs')
   ck(tag+'_merge_no_preview_btn',await pg.locator('#pkResolvePreview').count()==0)
   ck(tag+'_merge_dir_title',[x.strip() for x in await pg.locator('#pkResolve .pk-rs-lbl').all_inner_texts()][-1]=='Направление')
   ck(tag+'_merge_editor_style',await pg.evaluate("()=>{const b=document.querySelector('#pkResolve .pk-box'),h=b.querySelector('.pk-head h3'),bt=document.getElementById('pkResolveApply');return !!(h&&b.querySelector('.pk-edrow.pk-rs-src')&&bt.classList.contains('pk-btn')&&bt.classList.contains('pri'))}"))
   # Итоговое название подставляется из выбранного кармана справочника, направление тоже
   await pg.select_option('#pkResolveTarget',str(pid))
   ck(tag+'_merge_auto_name',await pg.input_value('#pkResolveName')==TARGET,await pg.input_value('#pkResolveName'))
   ck(tag+'_merge_auto_dir',await pg.is_checked('#pkResolveCorp') and not await pg.is_checked('#pkResolveRetail'))
   await eshot(pg,'merge_form_'+tag,'#pkResolve .pk-box')
   # Пустой target -> ошибка всплывающим окном, без запросов
   await pg.select_option('#pkResolveTarget','');await pg.click('#pkResolveApply');await pg.wait_for_selector('.pk-ask')
   ck(tag+'_merge_err_popup','карман из справочника' in (await pg.locator('.pk-ask').inner_text()).lower())
   ck(tag+'_popup_on_top',await pg.evaluate("()=>{const a=document.querySelector('.pk-ask'),r=document.getElementById('pkResolve');return +getComputedStyle(a).zIndex>+getComputedStyle(r).zIndex}"))
   await pg.click('.pk-ask [data-v="0"]');await pg.wait_for_selector('.pk-ask',state='detached')
   await pg.select_option('#pkResolveTarget',str(pid));await pg.fill('#pkResolveName',FINAL)
   await pg.select_option('#pkResolveTarget',str(pid));ck(tag+'_merge_manual_name_kept',await pg.input_value('#pkResolveName')==FINAL)
   await pg.click('#pkResolveApply');await pg.wait_for_selector('.pk-ask')
   info=await pg.locator('.pk-ask').inner_text()
   ck(tag+'_preview_counts','Задач затронуто: 2' in info and FINAL in info,info)
   await shot(pg,'merge_preview_'+tag)
   await pg.click('.pk-ask [data-v="1"]');await pg.wait_for_selector('#pkResolve',state='detached')
   ck(tag+'_merge_tasks',all(x['pocket']==FINAL for x in db.query('SELECT pocket FROM tasks WHERE id IN (?,?)',(TID,TID2))))
   ck(tag+'_merge_plan',db.query('SELECT * FROM pocket_plans WHERE pocket_id=?',(pid,))[0]['plan_count']==3)
   # Delete unknown clears task, not the task record.
   unknown='P58 удалить '+tag;db.exec('UPDATE tasks SET pocket=? WHERE id=?',(unknown,TID))
   await open_dict(pg)
   row=pg.locator('.pk-unknown-row').filter(has_text=unknown);await row.locator('[data-resolve="delete"]').click()
   await pg.click('#pkResolveApply');await pg.wait_for_selector('.pk-ask')
   ck(tag+'_delete_warning','Все записи сохранятся' in await pg.locator('.pk-ask').inner_text());await pg.click('.pk-ask [data-v="1"]');await pg.wait_for_selector('#pkResolve',state='detached')
   ck(tag+'_delete_keeps_task',db.query('SELECT pocket FROM tasks WHERE id=?',(TID,))[0]['pocket']=='')
   # Add another unknown using observed direction, explicit confirmation.
   unknown='P58 добавить '+tag;db.exec('UPDATE tasks SET pocket=? WHERE id=?',(unknown,TID))
   await open_dict(pg)
   row=pg.locator('.pk-unknown-row').filter(has_text=unknown);await row.locator('[data-resolve="add"]').click()
   await pg.click('#pkResolveApply');await pg.wait_for_selector('.pk-ask');await pg.click('.pk-ask [data-v="1"]');await pg.wait_for_selector('#pkResolve',state='detached')
   ck(tag+'_add_dictionary',bool(db.query('SELECT id FROM pockets WHERE name=?',(unknown,))))
   await pg.evaluate("document.getElementById('pkOverlay').style.display='none'")
   db.exec("UPDATE tasks SET status='planning',map_status='План' WHERE id=?",(TID,))
   await pg.evaluate('window.__trkRefreshAll()')
   await pg.evaluate("window.__trkOpenTaskModal((window.__trkState.tasks||[]).find(t=>t.id==='"+TID+"'))")
   await pg.wait_for_selector('#task_pocket');await pg.select_option('#task_pocket','__manual__');await pg.fill('#task_pocket_manual','P58 вручную '+tag)
   ck(tag+'_manual_hint','⚠' in await pg.locator('#taskPocketHint').inner_text())
   ck(tag+'_manual_not_dictionary',not db.query('SELECT id FROM pockets WHERE name=?',('P58 вручную '+tag,)))
   await pg.locator('#taskPocketHint').scroll_into_view_if_needed()
   await shot(pg,'manual_card_'+tag)
   async with pg.expect_response(lambda r:'/api/tracker/task/save' in r.url and r.request.method=='POST') as saved:
    await pg.click('#saveTaskBtn')
   resp=await saved.value;ck(tag+'_manual_save_http',resp.status==200,await resp.text())
   ck(tag+'_manual_saved_task',db.query('SELECT pocket FROM tasks WHERE id=?',(TID,))[0]['pocket']=='P58 вручную '+tag)
   ck(tag+'_manual_saved_not_dict',not db.query('SELECT id FROM pockets WHERE name=?',('P58 вручную '+tag,)))
   await ctx.close()
  for role in ['user','guest','superadmin']:
   db.exec('INSERT INTO users(username,kody_hash,role,display_name,is_active,created_at) VALUES (?,?,?,?,1,?)',('p58_'+role,'',role,'P58 '+role,DAY));uid=db.query_one('SELECT id FROM users WHERE username=?',('p58_'+role,))['id']
   ctx=await br.new_context(viewport={'width':1440,'height':900});pg=await ctx.new_page()
   await pg.goto(BASE+'/__test_login?u=p58_'+role);await pg.goto(BASE+'/',wait_until='networkidle')
   ck(role+'_button_permission',bool(await pg.locator('#mapPocketsBtn').count())==(role=='superadmin'))
   st=await pg.evaluate("fetch('/api/plugins/pockets/unknown/summary').then(r=>r.status)");ck(role+'_api_permission',st==(200 if role=='superadmin' else 403),st)
   await ctx.close()
  await br.close()
try:asyncio.run(main())
except Exception:
 import traceback
 report['exception']=traceback.format_exc();print(report['exception'],flush=True)
finally:
 srv.shutdown();ck('source_unchanged',hashlib.sha256(SOURCE.read_bytes()).hexdigest()==sha)
 ck('no_js_errors',not report['errors'],report['errors']);ck('no_console_errors',not report['console_errors'],report['console_errors'])
 (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=1,default=str));shutil.rmtree(C,ignore_errors=True)
 bad=[k for k,v in report['checks'].items() if not v['ok']];print('CHECKS',len(report['checks']),'FAIL',bad,flush=True)
 if bad or report.get('exception'):raise SystemExit(1)
