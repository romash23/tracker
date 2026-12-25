"""П.15: заголовок «Дата план. заверш.», сетка всех линий таблицы в режиме «Редактировать», кнопка «📤 Экспорт в xlsx»
(слева от «Загрузить из таблицы», уже её, только admin/superadmin): файл = сохранённая в БД версия без фильтров экрана,
все столбцы (включая скрытые и столбцы банков), несохранённые правки не попадают, дата экспорта в имени файла.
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
R='.kp-row[data-id="'+TID+'"]';KM=R+' td[data-fe="km"]'
GRID_JS="""()=>{const t=document.querySelector('#tasksFullList table.kp-table');const cells=[...t.querySelectorAll(':scope>thead>tr>th,:scope>tbody>tr>td')];
 const w=(cs,s)=>parseFloat(cs['border'+s+'Width'])>=1&&cs['border'+s+'Style']!=='none'&&!/rgba\\([^)]*,\\s*0\\)|transparent/.test(cs['border'+s+'Color']);
 const bad=[];let n=0;for(const c of cells){if(c.offsetParent===null&&getComputedStyle(c).position!=='sticky'&&c.getBoundingClientRect().width===0)continue;n++;const cs=getComputedStyle(c);
  const miss=[];if(!w(cs,'Right'))miss.push('R');if(!w(cs,'Bottom'))miss.push('B');if(c.tagName==='TH'&&!w(cs,'Top'))miss.push('T');if(c===c.parentElement.firstElementChild&&!w(cs,'Left'))miss.push('L');
  if(miss.length)bad.push((c.className||c.tagName)+':'+miss.join(''));}
 const s=getComputedStyle(cells.find(c=>c.tagName==='TD'));return {on:t.classList.contains('kp-fe-on'),cells:n,bad:bad.slice(0,12),nbad:bad.length,color:s.borderRightColor,ld:t.querySelectorAll('td.kp-ld').length}}"""
HDR_JS="""()=>{const th=document.querySelector('#tasksFullList thead th.kp-th-planend');const b=th&&th.querySelector('.kp-hbtn')||th;const r=th.getBoundingClientRect();
 const lh=parseFloat(getComputedStyle(b).lineHeight)||16;const tr=document.querySelector('#tasksFullList thead tr').getBoundingClientRect();
 return {text:th.textContent.split(String.fromCharCode(173)).join('').replace(/\\u00a0/g,' ').replace(/[▲▼]/g,'').trim(),h:Math.round(r.height),theadH:Math.round(tr.height),
  lines:Math.round(b.getBoundingClientRect().height/lh),opt:[...document.querySelectorAll('#kpColsMenu label,#kpColsPanel label,.kp-cols-menu label')].map(l=>l.textContent.trim()).filter(x=>/заверш/.test(x))}}"""
BTN_JS="""()=>{const q=id=>{const e=document.getElementById(id);if(!e)return null;const r=e.getBoundingClientRect();return {vis:r.width>0&&!e.hidden,l:Math.round(r.left),r:Math.round(r.right),t:Math.round(r.top),w:Math.round(r.width),h:Math.round(r.height),fs:getComputedStyle(e).fontSize,pad:getComputedStyle(e).paddingTop+' '+getComputedStyle(e).paddingLeft,text:e.textContent.trim()}};
 const e=document.getElementById('mapExportBtn');let grow=null;if(e){const t0=e.textContent,w0=e.getBoundingClientRect().width;e.textContent=t0+' (тест ширины)';const w1=e.getBoundingClientRect().width;e.textContent=t0;grow=Math.round(w1-w0);}
 return {exp:q('mapExportBtn'),imp:q('mapImportBtn'),grow:grow}}"""
def read_xlsx(p):
 wb=openpyxl.load_workbook(p,read_only=True);ws=wb['Карта проверок'];vals=[list(r) for r in ws.iter_rows(values_only=True)]
 return wb.sheetnames,vals[0],vals[1:]
async def main():
 async with async_playwright() as pw:
  br=await pw.chromium.launch(headless=True,args=['--no-sandbox'])
  for skin,theme in [('classic','light'),('new','dark')]:
   tag=skin+'_'+theme;M=report['measure'].setdefault(tag,{})
   db.exec("UPDATE tasks SET km='' WHERE id IN (?,?)",(TID,TID2))
   ctx=await br.new_context(viewport={'width':1440,'height':900},timezone_id='Europe/Samara',locale='ru-RU',accept_downloads=True)
   # «Комментарий» и «Итоговый документ» скрыты на экране — в файл они всё равно идут
   await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+');'
                             'localStorage.setItem("tracker_kp_prefs",JSON.stringify({v:2,hidden:["comment","fdoc"],load:false}))')
   pg=await ctx.new_page();pg.set_default_timeout(15000)
   pg.on('dialog',lambda d:(report['dialogs'].append(d.message[:120]),asyncio.ensure_future(d.accept())))
   pg.on('pageerror',lambda e:report['errors'].append(str(e)))
   pg.on('console',lambda m:report['console_errors'].append(m.text) if m.type=='error' else None)
   await pg.goto(BASE+'/__test_login?u=p15_ad');await pg.goto(BASE+'/',wait_until='networkidle')
   await pg.locator('[data-tab="tasks"]').first.click();await ready(pg);await pg.wait_for_selector(R)
   # 1) заголовок
   h=await pg.evaluate(HDR_JS);M['header']=h
   ck(tag+'_header_short',h['text']=='Дата план. заверш.',h)
   ck(tag+'_header_le_3_lines',h['lines']<=3,h)
   # 3) кнопка экспорта
   b=await pg.evaluate(BTN_JS);M['buttons']=b
   ck(tag+'_export_btn_left_of_import',b['exp'] and b['imp'] and b['exp']['vis'] and b['exp']['r']<=b['imp']['l'] and abs(b['exp']['t']-b['imp']['t'])<=8,b)
   ck(tag+'_export_btn_narrower',b['exp'] and b['exp']['w']<b['imp']['w'] and 'Экспорт в xlsx' in b['exp']['text'],b)
   ck(tag+'_export_btn_same_height',b['exp'] and abs(b['exp']['h']-b['imp']['h'])<=1 and abs(b['exp']['t']-b['imp']['t'])<=1 and b['exp']['fs']==b['imp']['fs'] and b['exp']['pad']==b['imp']['pad'],b)
   ck(tag+'_export_btn_width_by_text',(b['grow'] or 0)>=40,b['grow'])
   await eshot(pg,'buttons_'+tag,'#mapExportBtn')
   # 2) сетка: в просмотре и в режиме «Редактировать» (с раскрытыми «Банками» — столбцы банков тоже)
   async with pg.expect_response(lambda r:'/api/tracker/map/load' in r.url):
    await pg.locator('#kpLoadBtn').click()
   await ready(pg)
   await pg.locator('#kpFeEditBtn').click();await pg.wait_for_timeout(300)
   g=await pg.evaluate(GRID_JS);M['grid_edit']=g
   ck(tag+'_grid_all_lines_edit',g['on'] and g['cells']>50 and g['nbad']==0 and g['ld']>0,g)
   await pg.locator(R).scroll_into_view_if_needed();await shot(pg,'edit_grid_'+tag)
   # несохранённая правка + фильтр поиска, затем экспорт
   await pg.locator(KM).scroll_into_view_if_needed();await pg.locator(KM).dblclick()
   inp=pg.locator(KM+' input');await inp.fill('98-76543');await inp.press('Enter');await pg.wait_for_timeout(150)
   ck(tag+'_draft_pending',(await pg.locator(KM).inner_text()).strip()=='98-76543' and (db.query_one('SELECT km FROM tasks WHERE id=?',(TID,))['km'] or '')=='')
   await pg.locator('#kpMapSearch').fill(NAME);await pg.wait_for_timeout(400)
   vis=await pg.locator('.kp-row:visible').count();M['visible_rows']=vis
   async with pg.expect_download() as dl:
    await pg.locator('#mapExportBtn').click()
   d=await dl.value;p=OUT/('export_'+tag+'.xlsx');await d.save_as(str(p));await pg.wait_for_timeout(300)
   fn=d.suggested_filename;M['filename']=fn
   ck(tag+'_filename_date',fn=='Карта проверок %s.xlsx'%TODAY.strftime('%d.%m.%Y'),fn)
   sheets,hd,rows=read_xlsx(p);M['xlsx']={'sheets':sheets,'head':hd,'rows':len(rows)}
   base=['№','Проверка','Напр.','Карман','Тип','Активность (из таблицы)','Куратор ЦА','Статус АП','Дата план. заверш.','До конца этапа, дн.','Руководитель','Участники','Комментарий','КМ','Итоговый документ']
   ck(tag+'_all_columns',list(hd[:15])==base and sum(1 for x in hd if str(x).startswith('Нагрузка ТБ: '))>=1,hd)
   byname={r[1]:r for r in rows}
   ck(tag+'_no_screen_filters',NAME in byname and NAME2 in byname and len(rows)>vis,{'rows':len(rows),'visible':vis})
   r1=byname.get(NAME) or []
   ck(tag+'_hidden_comment_exported',len(r1)>12 and r1[12]=='P15 скрытый комментарий '+TID,r1[:15])
   ck(tag+'_unsaved_not_exported',len(r1)>13 and (r1[13] in (None,'')),r1[13:14])
   ld=[v for v in r1[15:] if v not in (None,'')];ck(tag+'_bank_load_exported',bool(ld),r1[15:])
   ck(tag+'_draft_kept_after_export',(await pg.locator(KM).inner_text()).strip()=='98-76543')
   await pg.locator('#kpFeCancelBtn').click();await pg.wait_for_timeout(300)
   ck(tag+'_db_unchanged',(db.query_one('SELECT km FROM tasks WHERE id=?',(TID,))['km'] or '')=='')
   await pg.locator('#kpMapSearch').fill('');await pg.wait_for_timeout(300)
   g2=await pg.evaluate(GRID_JS);M['grid_view']=g2;ck(tag+'_view_mode_not_edit',not g2['on'],g2)
   await shot(pg,'map_top_'+tag)
   await ctx.close()
  # не-админ: кнопки нет, эндпоинт 403
  ctx=await br.new_context(viewport={'width':1440,'height':900});pg=await ctx.new_page()
  await pg.goto(BASE+'/__test_login?u=p15_us');await pg.goto(BASE+'/',wait_until='networkidle')
  st=await pg.evaluate("()=>fetch('/api/tracker/map/export.xlsx',{credentials:'same-origin'}).then(r=>r.status)")
  ck('user_no_button',await pg.locator('#mapExportBtn').count()==0 and await pg.locator('#mapImportBtn').count()==0)
  ck('user_endpoint_403',st==403,st)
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
