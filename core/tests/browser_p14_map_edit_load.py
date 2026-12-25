"""П.14: «Редактировать» карты правит и ячейки, и нагрузку ТБ (при раскрытых «Банках») одним «Сохранить» (/api/tracker/map/edit/batch,
всё или ничего); «Корректировать нагрузку», «Компактно», «Масштаб» убраны; «Нагрузка ТБ» (столбцы) переименована в «Банки».
Запуск: TRACKER_WORKSPACE, TRACKER_TEST_SOURCE_DB, TRACKER_TEST_OUTPUT; аргумент noshot — без скриншотов."""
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
TID='p14_t';NAME='P14 общее редактирование карты и нагрузки'
bank=db.query('SELECT * FROM departments ORDER BY id LIMIT 1')[0]['id']
db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,start_date,deadline,map_status,map_plan_end,lead_department,created_at,curator,folder) '
        'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',(TID,NAME,'active','audit','корпоративная',DAY,(TODAY+timedelta(days=60)).isoformat(),'Проверка',
        (TODAY+timedelta(days=20)).isoformat(),bank,DAY,'Куратор1',''))
db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,100)',(TID,bank))
db.exec(amap.OVR_DDL)
MON=amap._iso(amap._monday(TODAY))
def reset():
 db.exec("UPDATE tasks SET km='',final_doc_no='' WHERE id=?",(TID,));db.exec('DELETE FROM gantt_task_load_overrides WHERE task_id=?',(TID,))
def row():return db.query_one('SELECT * FROM tasks WHERE id=?',(TID,))
def ovr():
 rows=db.query('SELECT * FROM gantt_task_load_overrides WHERE task_id=?',(TID,))
 return {(x['bank_id'],x['week']):x['value'] for x in rows}
from auth import hash_kody
db.user_create('p14_ui',hash_kody('test-only'),'admin','P14 UI','')
@app.route('/__test_login')
def login():
 from flask import session
 session['uid']=db.query_one("SELECT id FROM users WHERE username='p14_ui'")['id'];return 'ok'
from werkzeug.serving import make_server
srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start();BASE='http://127.0.0.1:'+str(srv.server_port)
from playwright.async_api import async_playwright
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
R='.kp-row[data-id="'+TID+'"]'
KM=R+' td[data-fe="km"]';LD=R+' td.kp-ld[data-ld-bank="'+str(bank)+'"]'
TB_JS="""()=>{const q=id=>{const e=document.getElementById(id);if(!e)return null;const r=e.getBoundingClientRect();return {vis:!e.hidden&&r.width>0,top:Math.round(r.top),bottom:Math.round(r.bottom),left:Math.round(r.left),text:e.textContent.trim()}};
 const tools=document.getElementById('kpTools'),list=document.getElementById('tasksFullList');
 return {cols:q('kpColsBtn'),search:q('kpMapSearch'),sort:q('kpMapSort'),edit:q('kpFeEditBtn'),banks:q('kpLoadBtn'),status:q('kpStatusBtn'),stxt:/Статусы АП/.test(tools.textContent),tbreak:!!tools.querySelector('.kp-tbreak'),sum:q('kpLoadSumBtn'),dir:q('kpDirSeg'),
  gone:['kpCompactBtn','kpZoom','kpZoomNum','kpLoadEditBtn','kpLoadSaveBtn','kpLoadCancelBtn'].filter(id=>document.getElementById(id)),
  loadTexts:[...tools.querySelectorAll('button')].filter(b=>/Нагрузка ТБ/.test(b.textContent)).map(b=>b.id),
  korr:/Корректировать/.test(tools.textContent),compact:list.classList.contains('kp-compact'),z:list.style.getPropertyValue('--kp-z'),
  toolsOverflow:tools.scrollWidth>tools.clientWidth+1}}"""
async def edit_cell(pg,sel,value):
 await pg.locator(sel).scroll_into_view_if_needed();await pg.locator(sel).dblclick()
 inp=pg.locator(sel+' input');await inp.fill(value);await inp.press('Enter');await pg.wait_for_timeout(150)
async def main():
 async with async_playwright() as pw:
  br=await pw.chromium.launch(headless=True,args=['--no-sandbox'])
  for skin,theme in [('classic','light'),('new','dark')]:
   tag=skin+'_'+theme;reset();M=report['measure'].setdefault(tag,{})
   ctx=await br.new_context(viewport={'width':1440,'height':900},timezone_id='Europe/Samara',locale='ru-RU')
   # старые настройки «Компактно» и «Масштаб 30 %» из localStorage не должны применяться
   await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+');'
                             'if(!sessionStorage.getItem("p14_init")){sessionStorage.setItem("p14_init","1");localStorage.setItem("tracker_kp_prefs",JSON.stringify({v:2,zoom:30,compact:true,load:false}))}')
   pg=await ctx.new_page();pg.set_default_timeout(15000)
   pg.on('dialog',lambda d:(report['dialogs'].append(d.message[:120]),asyncio.ensure_future(d.accept())))
   pg.on('pageerror',lambda e:report['errors'].append(str(e)))
   pg.on('console',lambda m:report['console_errors'].append(m.text) if m.type=='error' and '409' not in m.text else None)
   await pg.goto(BASE+'/__test_login');await pg.goto(BASE+'/',wait_until='networkidle')
   await pg.locator('[data-tab="tasks"]').first.click();await ready(pg);await pg.wait_for_selector(R)
   # 1) панель: без «Компактно»/«Масштаб», «Нагрузка ТБ» одна (сводка), столбцы банков — «Банки»
   tb=await pg.evaluate(TB_JS);M['toolbar']=tb
   ck(tag+'_no_compact_zoom',not tb['gone'] and not tb['compact'] and tb['z'] in ('1',''),tb)
   ck(tag+'_banks_label',tb['banks'] and 'Банки' in tb['banks']['text'] and 'Нагрузка' not in tb['banks']['text'],tb['banks'])
   ck(tag+'_one_load_button',tb['loadTexts']==['kpLoadSumBtn'] and not tb['korr'],tb['loadTexts'])
   one=[tb[k] for k in ('cols','search','edit','banks','dir','sum')]
   ck(tag+'_no_status_filter',tb['status'] is None and not tb['stxt'] and not tb['tbreak'],{k:tb[k] for k in ('status','stxt','tbreak')})
   mid=lambda x:(x['top']+x['bottom'])/2
   ck(tag+'_row_one',all(x and x['vis'] for x in one) and max(mid(x) for x in one)-min(mid(x) for x in one)<=6,[(x or {}).get('top') for x in one])
   ck(tag+'_order',tb['search']['left']<tb['edit']['left']<tb['banks']['left']<tb['dir']['left']<tb['sum']['left'],[tb[k]['left'] for k in ('search','edit','banks','dir','sum')])
   ck(tag+'_dir_same_row',tb['dir'] and abs(mid(tb['dir'])-mid(tb['banks']))<=6,tb['dir'])
   ck(tag+'_toolbar_fits',not tb['toolsOverflow'])
   await eshot(pg,'toolbar_view_'+tag,'#kpTools')
   # 2) «Банки» -> «Редактировать»: ячейки карты и нагрузки в одной сессии; одно «Сохранить»
   async with pg.expect_response(lambda r:'/api/tracker/map/load' in r.url):
    await pg.locator('#kpLoadBtn').click()
   await ready(pg);await pg.wait_for_selector(LD)
   await pg.locator('#kpFeEditBtn').click();await pg.wait_for_timeout(300)
   ex=await pg.evaluate("()=>({fe:document.querySelectorAll('.kp-table td[data-fe]').length,ld:document.querySelectorAll('.kp-table td.kp-ld-ed').length,edit:!document.getElementById('kpFeEditBtn').hidden,banksOn:!document.getElementById('kpLoadBtn').disabled})")
   ck(tag+'_one_session',ex['fe']>0 and ex['ld']>0 and not ex['edit'] and ex['banksOn'],ex)
   await edit_cell(pg,KM,'12-34567');await edit_cell(pg,LD,'3')
   sv=(await pg.locator('#kpFeSaveBtn').inner_text()).strip();ck(tag+'_save_count_2',sv.endswith('2'),sv)
   er=await pg.evaluate("()=>['kpColsBtn','kpMapSearch','kpFeSaveBtn','kpFeCancelBtn','kpLoadBtn','kpDirSeg','kpLoadSumBtn'].map(i=>{const e=document.getElementById(i);if(!e||e.hidden)return null;const r=e.getBoundingClientRect();return r.width>0?Math.round((r.top+r.bottom)/2):null})")
   ck(tag+'_edit_row_one',all(x is not None for x in er) and max(er)-min(er)<=6,er)
   ck(tag+'_db_untouched_before_save',row()['km']=='' and not ovr())
   await pg.locator(R).scroll_into_view_if_needed();await shot(pg,'edit_both_'+tag);await eshot(pg,'toolbar_edit_'+tag,'#kpTools')
   async with pg.expect_response(lambda r:'/api/tracker/map/edit/batch' in r.url) as resp:
    await pg.locator('#kpFeSaveBtn').click()
   rr=await resp.value;body=json.loads(rr.request.post_data or '{}')
   ck(tag+'_one_request',rr.status==200 and len(body.get('fields',[]))==1 and len(body.get('loads',[]))==1,{'st':rr.status,'body':body})
   await pg.wait_for_selector('.kp-table:not(.kp-fe-on)');await ready(pg)
   o=ovr();ck(tag+'_db_saved_both',row()['km']=='12-34567' and o.get((bank,MON))==3.0,{'km':row()['km'],'ovr':{str(k):v for k,v in o.items()}})
   ck(tag+'_map_shows_saved',(await pg.locator(LD).inner_text()).strip().endswith('3') and '12-34567' in await pg.locator(R+' td.kp-km').inner_text())
   # 3) чужая правка КМ -> 409: нагрузка тоже не записана, черновик остаётся
   await pg.locator('#kpFeEditBtn').click();await edit_cell(pg,KM,'22-22222');await edit_cell(pg,LD,'2')
   db.exec("UPDATE tasks SET km='99-99999' WHERE id=?",(TID,))
   async with pg.expect_response(lambda r:'/api/tracker/map/edit/batch' in r.url) as resp:
    await pg.locator('#kpFeSaveBtn').click()
   rr=await resp.value;await pg.wait_for_timeout(300)
   ck(tag+'_conflict_all_or_none',rr.status==409 and row()['km']=='99-99999' and ovr().get((bank,MON))==3.0,{'st':rr.status,'ovr':{str(k):v for k,v in ovr().items()}})
   ck(tag+'_conflict_draft_kept',await pg.locator('.kp-table.kp-fe-on').count()==1 and '22-22222' in await pg.locator(KM).inner_text() and (await pg.locator(LD).inner_text()).strip().endswith('2'))
   await pg.locator('#kpFeCancelBtn').click();await pg.wait_for_selector('.kp-table:not(.kp-fe-on)');await ready(pg)
   ck(tag+'_cancel_restores_load',(await pg.locator(LD).inner_text()).strip().endswith('3'),await pg.locator(LD).inner_text())
   # 4) «Банки» можно скрыть в режиме правки: черновик нагрузки не теряется и уходит общим «Сохранить»
   db.exec("UPDATE tasks SET km='' WHERE id=?",(TID,))
   await pg.locator('#kpFeEditBtn').click();await edit_cell(pg,LD,'1,2')
   await pg.locator('#kpLoadBtn').click();await pg.wait_for_timeout(300)
   ck(tag+'_banks_hidden_in_edit',await pg.locator('td.kp-ld').count()==0 and await pg.locator('.kp-table.kp-fe-on').count()==1)
   async with pg.expect_response(lambda r:'/api/tracker/map/edit/batch' in r.url) as resp:
    await pg.locator('#kpFeSaveBtn').click()
   rr=await resp.value;body=json.loads(rr.request.post_data or '{}');await pg.wait_for_timeout(300)
   ck(tag+'_hidden_draft_saved',rr.status==200 and not body.get('fields') and len(body.get('loads',[]))==1 and ovr().get((bank,MON))==1.2,{'st':rr.status,'body':body,'resp':(await rr.json()),'ovr':{str(k):v for k,v in ovr().items()},'bank':bank,'MON':MON})
   # 4b) значение, равное расчёту (руководитель корп. ×1.5), снимает ручную правку (не хранится как override)
   await pg.locator('#kpLoadBtn').click();await pg.wait_for_timeout(300)
   await pg.locator('#kpFeEditBtn').click();await edit_cell(pg,LD,'1,5')
   async with pg.expect_response(lambda r:'/api/tracker/map/edit/batch' in r.url) as resp:
    await pg.locator('#kpFeSaveBtn').click()
   rr=await resp.value;await pg.wait_for_timeout(300);await ready(pg)
   ck(tag+'_calc_value_clears_override',rr.status==200 and (bank,MON) not in ovr() and (await pg.locator(LD).inner_text()).strip().replace(',','.').endswith('1.5'),{'st':rr.status,'ovr':{str(k):v for k,v in ovr().items()},'cell':await pg.locator(LD).inner_text()})
   await pg.locator('#kpLoadBtn').click();await pg.wait_for_timeout(300)
   # 5) без «Банков» «Редактировать» правит только ячейки карты
   await pg.locator('#kpFeEditBtn').click();await pg.wait_for_timeout(300)
   ck(tag+'_edit_without_banks',await pg.locator('.kp-table td[data-fe]').count()>0 and await pg.locator('.kp-table td.kp-ld-ed').count()==0)
   await pg.locator('#kpFeCancelBtn').click();await pg.wait_for_timeout(300)
   # 6) перезагрузка: «Компактно»/масштаб по-прежнему не применяются
   await pg.reload(wait_until='networkidle');await pg.locator('[data-tab="tasks"]').first.click();await ready(pg)
   tb2=await pg.evaluate(TB_JS);ck(tag+'_after_reload_normal',not tb2['compact'] and tb2['z'] in ('1',''),{'c':tb2['compact'],'z':tb2['z']})
   await shot(pg,'map_top_'+tag)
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
