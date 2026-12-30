"""Замечания Романа 25.12.2026 к скриншотам п.6, live Flask/Chromium (локаль браузера en-US — нарочно не русская).
1) Карточка задачи (на странице трекера и в окне из Ганта): все поля дат показаны как дд.мм.гггг независимо от
   языка браузера; ввод текста дд.мм.гггг пишет ISO в исходный input[type=date] (события change), неверная дата
   не портит значение, пустой ввод очищает поле, программная запись .value отображается; сохранение из текста.
2) Низ формы карточки: при прокрутке до конца последнее поле выше панели «Сохранить/Закрыть».
3) Гант: на краю области прокрутки нет срезанной колонки шкалы (дни, недели; Гант и таблица банков),
   после прокрутки позиция выравнивается по колонке; в конце прокрутки последняя колонка целиком.
Run with TRACKER_WORKSPACE, TRACKER_TEST_SOURCE_DB, TRACKER_TEST_OUTPUT (STAGE_CORE — негатив); noshot без PNG.
Меняется только одноразовая копия БД.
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
TID='p11_dates';NAME='P11 даты карточки'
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
db.user_create('p11_ui',hash_kody('test-only'),'admin','P11 UI','')
@app.route('/__test_login')
def login():
 from flask import session
 session['uid']=db.query_one("SELECT id FROM users WHERE username='p11_ui'")['id'];return 'ok'
from werkzeug.serving import make_server
srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start();BASE='http://127.0.0.1:'+str(srv.server_port)
from playwright.async_api import async_playwright
report={'checks':{},'screenshots':[],'errors':[],'console_errors':[],'dialogs':[],'source_sha256':sha,'states':{}}
def ck(k,ok,info=None):
 report['checks'][k]={'ok':bool(ok),'info':info}
 if not ok:print('FAIL',k,str(info)[:500],flush=True)
async def ready(pg):
 await pg.wait_for_load_state('networkidle');await pg.evaluate('document.fonts.ready');await pg.wait_for_timeout(300)
async def shot(pg,name,idle=True):
 if 'noshot' in sys.argv:return
 if idle:await ready(pg)
 else:await pg.wait_for_timeout(400)
 p=OUT/(name+'.png');await pg.screenshot(path=str(p));report['screenshots'].append(str(p.relative_to(W)))
DATES_JS="""()=>{const m=document.querySelector('#taskModal');const all=[...m.querySelectorAll('input[type=date]')];
 return all.map(n=>{const w=n.closest('.trk-dmy'),t=w&&w.querySelector('.trk-dmy-txt'),cs=getComputedStyle(n);
  return {id:n.id,cls:n.className,iso:n.value,txt:t?t.value:null,ph:t?t.placeholder:null,txtVis:!!(t&&t.offsetParent&&t.getBoundingClientRect().width>40),
   nativeHidden:cs.opacity==='0'&&n.getBoundingClientRect().width<=2,btn:!!(w&&w.querySelector('.trk-dmy-btn')),vis:!!(w?w.offsetParent:n.offsetParent)}})}"""
def ru(iso):
 return iso[8:10]+'.'+iso[5:7]+'.'+iso[0:4] if iso else ''
async def check_dates(pg,tag,where):
 ds=await pg.evaluate(DATES_JS);vis=[d for d in ds if d['vis']]
 report['states'][f'{tag}_{where}_dates']=ds
 ck(f'{tag}_{where}_dates_enhanced',len(vis)>=5 and all(d['txt'] is not None and d['btn'] and d['nativeHidden'] and d['txtVis'] for d in vis),vis)
 ck(f'{tag}_{where}_dates_ru_format',all(d['txt']==ru(d['iso']) and d['ph']=='дд.мм.гггг' for d in ds if d['txt'] is not None),[(d['id'] or d['cls'][:30],d['iso'],d['txt']) for d in ds])
 dl=next((d for d in ds if d['id']=='task_deadline'),None)
 ck(f'{tag}_{where}_deadline_shown',dl and dl['txt']==ru(BASE_DL),dl)
FOOT_JS="""()=>{const m=document.querySelector('#taskModal'),s=m.querySelector('.task-modal-scroll'),f=m.querySelector('.modal-actions');
 if(!s||!f)return {err:'no scroll/footer'};s.scrollTop=s.scrollHeight;
 const fr=f.getBoundingClientRect(),sr=s.getBoundingClientRect();
 const els=[...s.querySelectorAll('input,select,textarea,label,button,.form-group,.task-stage-row')].filter(e=>e.offsetParent);
 const lastB=Math.max(...els.map(e=>e.getBoundingClientRect().bottom));
 const hit=document.elementFromPoint(fr.left+fr.width/2,fr.top-4);
 return {scrollBottom:sr.bottom,footTop:fr.top,lastBottom:lastB,atEnd:Math.abs(s.scrollTop-(s.scrollHeight-s.clientHeight))<2,aboveFootInside:!!(hit&&(s.contains(hit)||hit===s))}}"""
async def check_footer(pg,tag,where):
 f=await pg.evaluate(FOOT_JS);report['states'][f'{tag}_{where}_footer']=f
 ck(f'{tag}_{where}_footer_no_overlap',f.get('atEnd') and f['lastBottom']<=f['scrollBottom']+0.5 and f['scrollBottom']<=f['footTop']+0.5,f)
async def type_txt(loc,text):
 await loc.click();await loc.fill('');await loc.type(text,delay=15);await loc.press('Tab')
async def card_inputs(fr,tag,where,pg):
 """fr — page или frame_locator; проверяет ввод текста, неверную дату, очистку, программную запись"""
 row=fr.locator('.task-stage-row').filter(has=fr.locator('[data-stage="проверка_нжя"]'))
 nat=row.locator('.task-stage-end');txt=row.locator('.trk-dmy:has(.task-stage-end) .trk-dmy-txt')
 ck(f'{tag}_{where}_stage_end_txt',await txt.input_value()==ru(E_LATE.isoformat()),await txt.input_value())
 await type_txt(txt,E_EXT.strftime('%d.%m.%Y'))
 ck(f'{tag}_{where}_typed_to_iso',await nat.input_value()==E_EXT.isoformat(),await nat.input_value())
 await type_txt(txt,'32.13.2027')
 bad=await txt.evaluate('e=>e.classList.contains("trk-dmy-bad")')
 ck(f'{tag}_{where}_invalid_kept',await nat.input_value()==E_EXT.isoformat() and bad and await txt.input_value()==E_EXT.strftime('%d.%m.%Y'),{'nat':await nat.input_value(),'txt':await txt.input_value(),'bad':bad})
 await type_txt(txt,'1.2.27')
 ck(f'{tag}_{where}_short_form',await nat.input_value()=='2027-02-01' and await txt.input_value()=='01.02.2027',await txt.input_value())
 await type_txt(txt,E_EXT.strftime('%d%m%Y'))
 ck(f'{tag}_{where}_digits_only',await nat.input_value()==E_EXT.isoformat(),await nat.input_value())
 cd=fr.locator('#task_completed_at');cdt=fr.locator('.trk-dmy:has(#task_completed_at) .trk-dmy-txt')
 ck(f'{tag}_{where}_disabled_mirrored',await cd.is_disabled()==await cdt.is_disabled(),{'native':await cd.is_disabled(),'txt':await cdt.is_disabled()})
 ca=fr.locator('#task_start_date');cat=fr.locator('.trk-dmy:has(#task_start_date) .trk-dmy-txt')
 await type_txt(cat,'05.01.2027');v1=await ca.input_value()
 await type_txt(cat,'');v2=await ca.input_value()
 ck(f'{tag}_{where}_clear',v1=='2027-01-05' and v2=='',{'typed':v1,'cleared':v2})
 await ca.evaluate('e=>{e.value="2027-03-04"}')
 ck(f'{tag}_{where}_programmatic',await cat.input_value()=='04.03.2027',await cat.input_value())
 await ca.evaluate('e=>{e.value=""}')
 return row
GG_JS="""(id)=>{const b=document.getElementById(id);if(!b||!b.offsetParent)return null;
 let z=1;for(let e=b;e&&e.nodeType===1;e=e.parentElement){const v=parseFloat(getComputedStyle(e).zoom);if(v>0)z*=v}
 const br=b.getBoundingClientRect(),c=b.querySelector('.gg-corner')||b.querySelector('th');
 const left=c?c.getBoundingClientRect().right:br.left,right=br.left+(b.clientLeft+b.clientWidth)*z;
 let cells=[...b.querySelectorAll('.gg-days > .gg-day, .gg-wk-week')];
 if(!cells.length){const tr=b.querySelector('thead tr:last-child');cells=tr?[...tr.children].slice(1):[]}
 const part=cells.map(x=>x.getBoundingClientRect()).filter(r=>r.width>1&&((r.left<right-0.75&&r.right>right+0.75)||(r.left<left-0.75&&r.right>left+0.75)));
 return {cw:b.clientWidth,sw:b.scrollWidth,sl:b.scrollLeft,over:b.scrollWidth>b.clientWidth+2,cells:cells.length,
  colW:cells.length?cells[0].getBoundingClientRect().width/z:0,partial:part.length,styleW:b.style.width,z:z,right:right,left:left}}"""
async def gg_edge(pg,tag,label,box='ganttBox'):
 g=await pg.evaluate(GG_JS,box);report['states'][f'{tag}_{label}_start']=g
 ck(f'{tag}_{label}_start_no_partial',g and g['cells']>0 and g['partial']==0,g)
 if not g or not g['over']:return g
 await pg.evaluate("(id)=>{const b=document.getElementById(id);b.scrollLeft=Math.round(b.scrollWidth/3)+7}",box);await pg.wait_for_timeout(450)
 m=await pg.evaluate(GG_JS,box);report['states'][f'{tag}_{label}_mid']=m
 ck(f'{tag}_{label}_mid_aligned',m['partial']==0 and abs(m['sl']/m['colW']-round(m['sl']/m['colW']))<0.03,m)
 await pg.evaluate("(id)=>{const b=document.getElementById(id);b.scrollLeft=b.scrollWidth}",box);await pg.wait_for_timeout(450)
 e=await pg.evaluate(GG_JS,box);report['states'][f'{tag}_{label}_end']=e
 ck(f'{tag}_{label}_end_last_whole',e['partial']==0,e)
 await pg.evaluate("(id)=>{document.getElementById(id).scrollLeft=0}",box);await pg.wait_for_timeout(300)
 return g
async def open_card_main(ctx):
 mp=await ctx.new_page();mp.set_default_timeout(15000);mp.on('dialog',lambda d:d.accept())
 mp.on('pageerror',lambda e:report['errors'].append('main:'+str(e)));mp.on('console',lambda m:report['console_errors'].append(m.text) if m.type=='error' else None)
 await mp.goto(BASE+'/__test_login');await mp.goto(BASE+'/',wait_until='networkidle');await ready(mp)
 await mp.evaluate("id=>window.__trkRequestTaskEdit(window.__trkState.tasks.find(t=>t.id===id))",TID)
 await mp.locator('#tsumConfirmYes').click();await mp.wait_for_selector('#taskModal.active');await mp.wait_for_timeout(300)
 return mp
async def main():
 async with async_playwright() as pw:
  br=await pw.chromium.launch(headless=True,args=['--no-sandbox'])
  for skin,theme in [('classic','light'),('new','dark')]:
   tag=skin+'_'+theme;reset()
   ctx=await br.new_context(viewport={'width':1440,'height':1000},timezone_id='Europe/Samara',locale='en-US')
   await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+');localStorage.removeItem("gg.from");localStorage.removeItem("gg.to")')
   # 1) карточка на странице трекера
   mp=await open_card_main(ctx)
   await check_dates(mp,tag,'main')
   await shot(mp,f'card_dates_{tag}')
   await card_inputs(mp,tag,'main',mp)
   await check_footer(mp,tag,'main');await shot(mp,f'card_bottom_{tag}')
   # сохранение даты, введённой текстом
   await mp.locator('.task-modal-scroll').evaluate('s=>s.scrollTop=0')
   row=mp.locator('.task-stage-row').filter(has=mp.locator('[data-stage="проверка_нжя"]'))
   await type_txt(row.locator('.trk-dmy:has(.task-stage-end) .trk-dmy-txt'),E_EXT.strftime('%d.%m.%Y'))
   async with mp.expect_response(lambda r:'/api/tracker/task/save' in r.url and r.request.method=='POST') as resp:
    await mp.locator('#saveTaskBtn').click()
   rr=await resp.value;js=await rr.json()
   raw=db.query_one('SELECT "stage_проверка_нжя_end" AS e,deadline FROM tasks WHERE id=?',(TID,))
   ck(f'{tag}_main_save_from_text',rr.status==200 and js.get('success') and raw['e']==E_EXT.isoformat() and raw['deadline']==BASE_DL,{'api':js,'db':dict(raw)})
   await mp.close();reset()
   # 2) Гант: дни (период теста 56 дней), карточка из Ганта, недели по умолчанию (26), таблица банков
   pg=await ctx.new_page();pg.set_default_timeout(15000)
   pg.on('dialog',lambda d:(report['dialogs'].append(d.message[:120]),asyncio.ensure_future(d.accept())))
   pg.on('pageerror',lambda e:report['errors'].append(str(e)));pg.on('console',lambda m:report['console_errors'].append(m.text) if m.type=='error' else None)
   await pg.goto(BASE+'/__test_login');await pg.goto(BASE+'/plugins/gantt/',wait_until='networkidle')
   await pg.locator('#ggShowSeg [data-v="tasks"]').click();await ready(pg)
   await pg.locator('#ggViewSeg [data-v="week"]').click();await ready(pg)
   await gg_edge(pg,tag,'week26');await shot(pg,f'gantt_week26_{tag}')
   await pg.locator('#fFrom').fill(FROM);await pg.locator('#fTo').fill(TO);await pg.locator('#fApply').click();await ready(pg)
   await pg.locator('#ggViewSeg [data-v="day"]').click();await ready(pg)
   g=await gg_edge(pg,tag,'day');ck(f'{tag}_day_overflows',g and g['over'],g)
   await shot(pg,f'gantt_day_{tag}')
   await pg.locator('#ggShowSeg [data-v="banks"]').click();await ready(pg)
   await gg_edge(pg,tag,'banks_day','banksBox')
   await pg.locator('#ggShowSeg [data-v="tasks"]').click();await ready(pg)
   await pg.set_viewport_size({'width':1280,'height':1000});await pg.wait_for_timeout(700)
   await gg_edge(pg,tag,'day_resized')
   await pg.set_viewport_size({'width':1440,'height':1000});await pg.wait_for_timeout(700)
   # карточка из Ганта (iframe)
   pen=pg.locator('.gg-edit[data-edit-tid="'+TID+'"]:visible').first;await pen.click()
   await pg.wait_for_selector('.gg-shared-editor iframe');fr=pg.frame_locator('.gg-shared-editor iframe')
   await fr.locator('#tsumConfirmYes').click();await fr.locator('#taskModal.active').wait_for();await pg.wait_for_timeout(300)
   frame=next(f for f in pg.frames if f!=pg.main_frame)
   await check_dates(frame,tag,'iframe')
   await card_inputs(fr,tag,'iframe',pg)
   await check_footer(frame,tag,'iframe')
   await shot(pg,f'gantt_card_{tag}',idle=False)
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
