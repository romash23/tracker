"""П.12–14 (решения Романа 24.12.2026), live Flask/Chromium.
П.13: поля С/По Ганта показывают дату дд.мм.гггг независимо от языка браузера (текстовое поле + скрытый
нативный календарь), ввод дд.мм.гггг / цифрами / Enter применяет период, ошибочная дата подсвечивается.
П.14: в режиме «Недели» колонки растягиваются на свободную ширину (не уже 46 px, не шире недели «Дней» 308 px),
шапка, полосы, нижняя таблица банков и линия «сегодня» используют одну ширину; перерисовка при ресайзе.
П.12: у используемого кармана неактивная корзина обёрнута подсказкой, в шапке справочника есть пояснение.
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
TODAY=amap.samara_today();DAY=TODAY.isoformat();MON=(TODAY-timedelta(days=TODAY.weekday()))
FROM=MON.isoformat();TO=(TODAY+timedelta(days=27)).isoformat()
LATE=(MON-timedelta(days=4)).isoformat();RUN=(TODAY+timedelta(days=14)).isoformat()
YEAR=TODAY.year
bank=db.query('SELECT * FROM departments ORDER BY id LIMIT 1')[0]['id']

db.exec("UPDATE tasks SET status='cancelled',map_status='Отмена'")
def add(tid,name,st,status='active',**kw):
 db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,map_status,lead_department,created_at) VALUES (?,?,?,?,?,?,?,?)',(tid,name,status,'audit','корпоративная',st,bank,DAY))
 db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,100)',(tid,bank))
 for k,v in kw.items():db.exec('UPDATE tasks SET "%s"=? WHERE id=?'%k,(v,tid))
USED_START=date(YEAR,12,1).isoformat() if TODAY.month==12 else TODAY.replace(day=1).isoformat()
add('p8_a','P8 проверка','Проверка',pocket='P8 занят',**{'stage_проверка_нжя_start':USED_START,'stage_проверка_нжя_end':(TODAY+timedelta(days=12)).isoformat()})
add('p8_b','P8 реализация','Реализация',**{'stage_ос_проф_start':(TODAY+timedelta(days=3)).isoformat(),'stage_ос_проф_end':(TODAY+timedelta(days=40)).isoformat()})
for nm in ('P8 занят','P8 свободен'):
 db.exec('INSERT INTO pockets (name, direction, year, is_active, sort, plan_count) VALUES (?,?,?,?,?,?)',(nm,'корпоративная',YEAR,1,0,1))
from auth import hash_kody
db.user_create('p8_ui',hash_kody('test-only'),'admin','P8 UI','')
@app.route('/__test_login')
def login():
 from flask import session
 session['uid']=db.query_one("SELECT id FROM users WHERE username='p8_ui'")['id'];return 'ok'
from werkzeug.serving import make_server
srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start();BASE='http://127.0.0.1:'+str(srv.server_port)
from playwright.async_api import async_playwright
report={'checks':{},'screenshots':[],'errors':[],'console_errors':[],'source_sha256':sha,'dates':{'today':DAY,'from':FROM,'to':TO}}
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
ru=lambda iso:'.'.join(reversed(iso.split('-')))
DATE_JS="""()=>{const q=id=>document.getElementById(id);const f=q('fFrom'),t=q('fTo'),ft=q('fFromTxt'),tt=q('fToTxt');
 const r=e=>{if(!e)return null;const b=e.getBoundingClientRect(),c=getComputedStyle(e);return {w:b.width,h:b.height,op:c.opacity,vis:c.visibility}};
 return {from:f&&f.value,to:t&&t.value,fromTxt:ft&&ft.value,toTxt:tt&&tt.value,fromBad:!!(ft&&ft.classList.contains('gg-date-bad')),nat:r(f),txt:r(ft),btn:!!document.querySelector('.gg-date-btn[data-for="fFrom"]')}}"""
WEEK_JS="""()=>{const box=document.getElementById('ganttBox');const inner=box&&box.querySelector('.gantt-inner.gg-mode-week');if(!inner)return null;
 const ws=[...inner.querySelectorAll('.gg-wk-weeks .gg-wk-week')].map(e=>e.getBoundingClientRect().width);
 const wsc=[...inner.querySelectorAll('.gg-wk-weeks .gg-wk-week')].map(e=>parseFloat(getComputedStyle(e).width));
 const corner=inner.querySelector('.gg-corner');const tr=inner.querySelector('.gg-task-row .gg-track');
 const bb=document.querySelector('#banksBox .gantt-inner');const bws=bb?[...bb.querySelectorAll('.gg-wk-weeks .gg-wk-week')].map(e=>e.getBoundingClientRect().width):[];
 const tl=inner.querySelector('.gg-today-line'),tc=inner.querySelector('.gg-wk-weeks .gg-wk-week.today');
 const hd=inner.querySelector('.gg-wk-weeks');const lastW=hd&&hd.lastElementChild?hd.lastElementChild.getBoundingClientRect().right:0;
 return {n:ws.length,ws:[...new Set(ws.map(x=>Math.round(x)))],wsc:[...new Set(wsc.map(x=>Math.round(x)))],bws:[...new Set(bws.map(x=>Math.round(x)))],box:box.clientWidth,boxRight:box.getBoundingClientRect().right,
  corner:corner?corner.getBoundingClientRect().width:0,track:tr?tr.getBoundingClientRect().width:0,lastRight:lastW,
  tl:tl?tl.getBoundingClientRect().left:null,tc:tc?[tc.getBoundingClientRect().left,tc.getBoundingClientRect().right]:null,
  sau:[...inner.querySelectorAll('.gg-task-row[data-tid="p8_a"] .gg-sau')].map(s=>Math.round(s.getBoundingClientRect().width))}}"""
async def main():
 async with async_playwright() as pw:
  br=await pw.chromium.launch(headless=True,args=['--no-sandbox'])
  for skin,theme in [('classic','light'),('new','dark')]:
   tag=skin+'_'+theme
   ctx=await br.new_context(viewport={'width':1440,'height':1000},timezone_id='Europe/Samara',locale='en-US')
   await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+')')
   pg=await ctx.new_page();pg.set_default_timeout(15000);pg.on('dialog',lambda d:d.accept())
   pg.on('pageerror',lambda e:report['errors'].append(str(e)));pg.on('console',lambda m:report['console_errors'].append(m.text) if m.type=='error' else None)
   reqs=[];pg.on('request',lambda r:reqs.append(r.url) if '/api/plugins/gantt/data' in r.url else None)
   await pg.goto(BASE+'/__test_login');await pg.goto(BASE+'/plugins/gantt/',wait_until='networkidle');await ready(pg)
   d=await pg.evaluate(DATE_JS)
   ck(f'{tag}_date_txt_ru_default',d['fromTxt']==ru(d['from'] or '') and d['toTxt']==ru(d['to'] or '') and len(d['fromTxt'] or '')==10,d)
   ck(f'{tag}_date_native_hidden',d['nat'] and d['nat']['w']<=1 and d['nat']['op']=='0' and d['txt'] and d['txt']['w']>=90 and d['btn'],d)
   # ввод с клавиатуры: точки ставятся сами, Enter применяет период
   await pg.locator('#fFromTxt').click();await pg.locator('#fFromTxt').fill('')
   await pg.locator('#fFromTxt').press_sequentially(''.join(reversed(FROM.split('-'))))
   d=await pg.evaluate(DATE_JS);ck(f'{tag}_date_autodots',d['fromTxt']==ru(FROM),d)
   await pg.locator('#fToTxt').fill(ru(TO));n0=len(reqs);await pg.locator('#fToTxt').press('Enter');await ready(pg)
   d=await pg.evaluate(DATE_JS)
   ck(f'{tag}_date_enter_applies',d['from']==FROM and d['to']==TO and len(reqs)>n0 and ('from='+FROM) in reqs[-1] and ('to='+TO) in reqs[-1],{'d':d,'req':reqs[-1:]})
   await pg.locator('#fFromTxt').fill('31.02.2026');await pg.locator('#fFromTxt').blur()
   d=await pg.evaluate(DATE_JS);ck(f'{tag}_date_invalid_marked',d['fromBad'] and d['from']==FROM,d)
   await pg.locator('#fFromTxt').fill(ru(FROM));await pg.locator('#fFromTxt').blur()
   d=await pg.evaluate(DATE_JS);ck(f'{tag}_date_fix_clears_bad',not d['fromBad'] and d['from']==FROM,d)
   tb=pg.locator('.head').first
   await shot(pg,f'gantt_toolbar_{tag}',tb if await tb.count() else None)
   # П.14 недели растягиваются
   await pg.locator('#ggShowSeg [data-v="tasks"]').click();await ready(pg)
   await pg.locator('#ggViewSeg [data-v="week"]').click();await ready(pg)
   m=await pg.evaluate(WEEK_JS)
   wk=m and m['ws'] and m['ws'][0]
   ck(f'{tag}_week_stretched',m and m['n']>=4 and len(m['ws'])==1 and 46<wk<=308,m)
   ck(f'{tag}_week_fills_width',m and (wk>=307 or m['boxRight']-m['lastRight']<wk),m)
   ck(f'{tag}_week_track_matches',m and abs(m['track']-m['n']*wk)<=2,m)
   ck(f'{tag}_week_today_in_cell',m and m['tc'] and m['tl'] is not None and m['tc'][0]<=m['tl']<=m['tc'][1],m)
   ck(f'{tag}_week_sausage_scaled',m and m['sau'] and max(m['sau'])>2*46,m)
   await shot(pg,f'gantt_week_{tag}')
   await pg.locator('#ggShowSeg [data-v="banks"]').click();await ready(pg)
   m2=await pg.evaluate(WEEK_JS)
   # в режиме «Банки» верхняя таблица скрыта (ширины 0) — сверяем только нижнюю
   ck(f'{tag}_week_banks_same_width',m2 and m2['bws'] and set(m2['bws'])=={wk},{'wk':wk,'bws':m2 and m2['bws']})
   await pg.locator('#ggShowSeg [data-v="tasks"]').click();await ready(pg)
   await pg.set_viewport_size({'width':1100,'height':1000});await pg.wait_for_timeout(700);await ready(pg)
   m3=await pg.evaluate(WEEK_JS)
   ck(f'{tag}_week_resize_refit',m3 and m3['ws'] and m3['ws'][0]<wk and m3['boxRight']-m3['lastRight']<m3['ws'][0],{'before':wk,'after':m3})
   await pg.set_viewport_size({'width':1440,'height':1000})
   # длинный период — колонка не уже минимума
   await pg.locator('#fToTxt').fill(ru((TODAY+timedelta(days=400)).isoformat()));await pg.locator('#fToTxt').press('Enter');await ready(pg)
   m4=await pg.evaluate(WEEK_JS);# .wrap имеет zoom 0.85: getBoundingClientRect даёт 46*0.85≈39, поэтому сверяем CSS-ширину
   ck(f'{tag}_week_long_min46',m4 and m4['wsc']==[46],m4 and {'n':m4['n'],'ws':m4['ws'],'wsc':m4['wsc']})
   await ctx.close()
   # П.12 подсказка у неактивной корзины
   ctx=await br.new_context(viewport={'width':1440,'height':1000},timezone_id='Europe/Samara')
   await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+');localStorage.setItem("pk.dir","корпоративная")')
   pg=await ctx.new_page();pg.set_default_timeout(15000);pg.on('dialog',lambda d:d.accept())
   pg.on('pageerror',lambda e:report['errors'].append(str(e)));pg.on('console',lambda m:report['console_errors'].append(m.text) if m.type=='error' else None)
   await pg.goto(BASE+'/__test_login');await pg.goto(BASE+'/',wait_until='networkidle')
   for t in await pg.locator('[data-tab]').all():
    if await pg.locator('#openPocketsBtn').is_visible():break
    try:await t.click();await ready(pg)
    except Exception:pass
   await pg.locator('#openPocketsBtn').click()
   await pg.wait_for_selector('#pkHead [data-act="edopen"]',timeout=15000)
   await pg.locator('#pkHead [data-act="edopen"]').click()
   await pg.wait_for_selector('#pkBody .pk-edrow',timeout=15000)
   P_JS="""()=>{const rows=[...document.querySelectorAll('#pkBody .pk-edrow')];const pick=nm=>rows.find(r=>{const i=r.querySelector('input[type=text]');return i&&i.value===nm});
    const f=r=>{if(!r)return null;const b=r.querySelector('[data-act="eddel"]');if(!b)return {nobtn:true};const w=b.closest('.pk-dis');const bb=b.getBoundingClientRect();
     const hit=document.elementFromPoint(bb.left+bb.width/2,bb.top+bb.height/2);return {dis:b.disabled,wrap:!!w,title:(w?w.title:b.title)||'',hitWrap:!!(w&&hit===w),aria:b.getAttribute('aria-label')||''}};
    const h=document.querySelector('#pkEd .pk-edhint');return {used:f(pick('P8 занят')),free:f(pick('P8 свободен')),hint:h?h.textContent:''}}"""
   r=await pg.evaluate(P_JS)
   u=r['used'] or {};fr=r['free'] or {}
   ck(f'{tag}_pockets_used_trash_hint',u.get('dis') and u.get('wrap') and 'Нельзя удалить' in u.get('title','') and 'актив' in u.get('title','') and u.get('hitWrap'),r)
   ck(f'{tag}_pockets_free_trash_enabled',fr.get('dis') is False and not fr.get('wrap') and fr.get('title')=='Удалить карман',r)
   ck(f'{tag}_pockets_header_hint',('Корзина неактивна' in r['hint']) and ('другое направление' in r['hint']),r['hint'][-260:])
   if 'noshot' not in sys.argv:
    try:
     await pg.locator('#pkBody .pk-dis').first.hover();await pg.wait_for_timeout(300)
    except Exception:pass
   box=pg.locator('.pk-box').first
   await shot(pg,f'pockets_hint_{tag}',box if await box.count() else None)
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
