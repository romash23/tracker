"""Мелочи Ганта и справочника «Карманов» (решения Романа 24.12.2026), live Flask/Chromium.
Проверяет: праздники в шапке «Дней» серые как сб/вс; на светлых этапах в тёмной теме штриховка белая;
у этапов одной группы разные оттенки; линия «сегодня» полупрозрачная; контур полос в тёмной теме виден;
полоса, начатая раньше периода / идущая после — прямой край и стрелка; легенда без второй рамки и с отступом;
завершённая проверка скрыта, отменённая без дат — строка «отменена» (фильтр «Отмена» включён через localStorage gg.status4); фильтр направления в справочнике «Карманов».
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
EARLY=(MON-timedelta(days=20)).isoformat();LONG=(TODAY+timedelta(days=90)).isoformat()
def add(tid,name,st,status='active',**kw):
 db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,map_status,lead_department,created_at) VALUES (?,?,?,?,?,?,?,?)',(tid,name,status,'audit','корпоративная',st,bank,DAY))
 db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,100)',(tid,bank))
 for k,v in kw.items():db.exec('UPDATE tasks SET "%s"=? WHERE id=?'%k,(v,tid))
add('p7_early','P7 начата раньше периода','Проверка',**{'stage_проверка_нжя_start':EARLY,'stage_проверка_нжя_end':(TODAY+timedelta(days=5)).isoformat()})
add('p7_long','P7 идёт после периода','Реализация',**{'stage_ос_проф_start':(TODAY+timedelta(days=2)).isoformat(),'stage_ос_проф_end':LONG})
add('p7_cancel','P7 отменена без даты','Отмена',status='cancelled')
add('p7_done','P7 завершена','Завершено',status='done',map_plan_end=(TODAY+timedelta(days=5)).isoformat())
for d in ('корпоративная','розничная'):
 db.exec('INSERT INTO pockets (name, direction, year, is_active, sort, plan_count) VALUES (?,?,?,?,?,?)',('P7 '+d[:4],d,YEAR,1,0,1))
from auth import hash_kody
db.user_create('p7_ui',hash_kody('test-only'),'admin','P7 UI','')
@app.route('/__test_login')
def login():
 from flask import session
 session['uid']=db.query_one("SELECT id FROM users WHERE username='p7_ui'")['id'];return 'ok'
_tc=app.test_client()
with _tc.session_transaction() as _ss:_ss['uid']=db.query_one("SELECT id FROM users WHERE username='p7_ui'")['id']
HOL=set((_tc.get('/api/plugins/gantt/data?from='+FROM+'&to='+TO).get_json() or {}).get('holidays') or {})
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

report['dates']={'today':DAY,'from':FROM,'to':TO}
ROW_JS="""ids=>Object.fromEntries(ids.map(id=>{const r=document.querySelector('#ganttBox .gg-task-row[data-tid="'+id+'"]');
 if(!r)return [id,null];const s=r.querySelector('.gg-sau'),n=r.querySelector('.gg-nodate');
 const pe=(el,p)=>{if(!el)return null;const c=getComputedStyle(el,p);return {content:c.content,w:c.width,bg:c.backgroundImage}};
 return [id,{cls:s?s.className:'',cut:s?(s.dataset.cut||''):'',before:pe(s,'::before'),after:pe(s,'::after'),
   rl:s?getComputedStyle(s).borderTopLeftRadius:'',rr:s?getComputedStyle(s).borderTopRightRadius:'',chip:n?n.textContent.trim():''}]}))"""
MEAS_JS="""()=>{const lum=c=>{const m=c.match(/\\d+(\\.\\d+)?/g);if(!m)return null;const f=v=>{v/=255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4)};return 0.2126*f(+m[0])+0.7152*f(+m[1])+0.0722*f(+m[2])};
 const effBg=el=>{for(let e=el;e;e=e.parentElement){const b=getComputedStyle(e).backgroundColor;if(b&&b!=='transparent'&&!/rgba\\(.*,\\s*0\\)$/.test(b))return b}return 'rgb(255,255,255)'};
 const sau=document.querySelector('#ganttBox .gg-task-row[data-tid="p7_early"] .gg-sau');let contour=null;
 if(sau){const cs=getComputedStyle(sau),a=lum(cs.backgroundColor),b=lum(effBg(sau.parentElement));contour={bg:cs.backgroundColor,shadow:cs.boxShadow,ratio:(Math.max(a,b)+0.05)/(Math.min(a,b)+0.05)}}
 const off=[...document.querySelectorAll('#ganttBox .gg-task-row[data-tid="p7_early"] i.gg-sau-off')].map(i=>({lt:i.classList.contains('gg-sau-lt'),bg:getComputedStyle(i,'::before').backgroundImage.slice(0,60),fill:i.style.background}));
 const tl=[...document.querySelectorAll('#ganttBox .gg-today-line')].map(l=>+getComputedStyle(l).opacity);
 const lg=document.querySelector('#ganttBox .gg-stage-legend');let legend=null;
 if(lg){const c=getComputedStyle(lg),rows=[...document.querySelectorAll('#ganttBox .gg-task-row')],last=rows.length?rows[rows.length-1].getBoundingClientRect().bottom:0;
  legend={mt:parseFloat(c.marginTop),bl:c.borderLeftWidth,bt:c.borderTopWidth,rad:c.borderTopLeftRadius,gap:lg.getBoundingClientRect().top-last,chips:[...lg.querySelectorAll('.lg-chip')].map(x=>getComputedStyle(x).backgroundColor).filter(c=>c!=='rgba(0, 0, 0, 0)'&&c!=='transparent')}}
 const hdr=[...document.querySelectorAll('#ganttBox .gg-days .gg-day')].map(c=>({w:c.classList.contains('weekend'),h:c.classList.contains('holiday'),t:((c.querySelector('.gg-date')||{}).textContent||'').trim()}));
 const pal=lg?Object.fromEntries([...lg.querySelectorAll('.lg-item')].filter(it=>it.querySelector('.lg-chip')).map(it=>[it.textContent.trim(),getComputedStyle(it.querySelector('.lg-chip')).backgroundColor])):null;
 return {contour,off,tl,legend,hdr,pal}}"""
IDS=['p7_early','p7_long','p7_cancel','p7_done']
async def main():
 async with async_playwright() as pw:
  br=await pw.chromium.launch(headless=True,args=['--no-sandbox'])
  for skin,theme in [('classic','light'),('new','dark')]:
   tag=skin+'_'+theme;dark=theme=='dark'
   ctx=await br.new_context(viewport={'width':1440,'height':1000},timezone_id='Europe/Samara')
   await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+');localStorage.setItem("gg.status4",JSON.stringify(["План","Подготовка","Проверка","Реализация","Оценка","Отмена"]))')
   pg=await ctx.new_page();pg.set_default_timeout(15000);pg.on('dialog',lambda d:d.accept())
   pg.on('pageerror',lambda e:report['errors'].append(str(e)));pg.on('console',lambda m:report['console_errors'].append(m.text) if m.type=='error' else None)
   await pg.goto(BASE+'/__test_login')
   await pg.goto(BASE+'/plugins/gantt/',wait_until='networkidle')
   await pg.locator('#fFrom').fill(FROM);await pg.locator('#fTo').fill(TO);await pg.locator('#fApply').click()
   await pg.locator('#ggShowSeg [data-v="tasks"]').click();await ready(pg)
   for view in ('day','week'):
    await pg.locator('#ggViewSeg [data-v="'+view+'"]').click();await ready(pg)
    rs=await pg.evaluate(ROW_JS,IDS);m=await pg.evaluate(MEAS_JS)
    e,l,c,d=(rs[i] for i in IDS)
    ck(f'{tag}_{view}_cut_left',e and 'gg-sau-cutl' in e['cls'] and e['before'] and '‹' in e['before']['content'] and e['rl']=='0px' and 'раньше' in e['cut'],e)
    ck(f'{tag}_{view}_cut_right',l and 'gg-sau-cutr' in l['cls'] and l['after'] and '›' in l['after']['content'] and l['rr']=='0px' and 'после' in l['cut'],l)
    ck(f'{tag}_{view}_no_cut_inside',e and 'gg-sau-cutr' not in e['cls'] and l and 'gg-sau-cutl' not in l['cls'],[e and e['cls'],l and l['cls']])
    ck(f'{tag}_{view}_cancelled_chip',c and c['chip']=='отменена',c)
    ck(f'{tag}_{view}_done_hidden',d is None,d)
    ck(f'{tag}_{view}_today_semi',m['tl'] and all(0.3<=x<=0.6 for x in m['tl']),m['tl'])
    lg=m['legend']
    ck(f'{tag}_{view}_legend_single_frame',lg and lg['bl']=='0px' and lg['rad']=='0px' and lg['mt']>=8 and lg['gap']>=8,lg)
    ck(f'{tag}_{view}_legend_8_colors',lg and len(set(lg['chips']))==8,lg and lg['chips'])
    pl=m['pal'] or {}
    grp=[('Проверка НЖЯ','Проверка согл. ЦА'),('ОС проф.','Реализация возражения','Реализация согласования'),('Запас','Оценка ТБ')]
    ck(f'{tag}_{view}_palette_distinct',all(all(x in pl for x in g) and len({pl[x] for x in g})==len(g) for g in grp),pl)
    ct=m['contour']
    ck(f'{tag}_{view}_contour_visible',ct and ct['ratio']>=(1.8 if dark else 1.5),ct)
    if view=='day':
     h=m['hdr'] or [];d0=date.fromisoformat(FROM)
     exp=[((d0+timedelta(days=i)).weekday()>=5 or (d0+timedelta(days=i)).isoformat() in HOL) for i in range(len(h))]
     bad=[(d0+timedelta(days=i)).isoformat() for i,c in enumerate(h) if c['w']!=exp[i] or c['t']!=(d0+timedelta(days=i)).strftime('%d.%m')]
     hol=[(d0+timedelta(days=i)).isoformat() for i in range(len(h)) if (d0+timedelta(days=i)).isoformat() in HOL]
     ck(f'{tag}_day_header_offdays',h and not bad,{'n':len(h),'bad':bad[:8]})
     # класс holiday — только у праздников в будни; праздник в сб/вс уже серый как weekend
     ck(f'{tag}_day_header_holiday_cls',hol and all(h[i]['h'] for i in range(len(h)) if (d0+timedelta(days=i)).isoformat() in HOL and (d0+timedelta(days=i)).weekday()<5),{'hol':hol[:10],'cls':[h[i]['h'] for i in range(len(h)) if (d0+timedelta(days=i)).isoformat() in HOL]})
     off=m['off']
     want='rgba(255, 255, 255' if dark else 'rgba(176, 182, 188'
     ck(f'{tag}_day_hatch_on_light_stage',off and all(o['lt'] for o in off) and all(want in o['bg'] for o in off),off[:3])
    await shot(pg,f'gantt_{view}_{tag}')
   await ctx.close()
   # справочник «Карманов»: фильтр направления
   ctx=await br.new_context(viewport={'width':1440,'height':1000},timezone_id='Europe/Samara')
   await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+');localStorage.setItem("pk.dir","")')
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
   DIRS_JS="()=>[...new Set([...document.querySelectorAll('#pkBody .pk-edrow')].map(r=>r.dataset.dir))].sort()"
   ck(f'{tag}_pockets_all_dirs',await pg.evaluate(DIRS_JS)==['корпоративная','розничная'],await pg.evaluate(DIRS_JS))
   for dr in ('корпоративная','розничная'):
    await pg.locator(f'#pkDirSeg button[data-dir="{dr}"]').click();await ready(pg)
    await pg.wait_for_selector('#pkBody .pk-edrow',timeout=15000)
    got=await pg.evaluate(DIRS_JS)
    ck(f'{tag}_pockets_only_{dr[:4]}',got==[dr],got)
    if dr=='корпоративная':
     box=pg.locator('.pk-box').first
     await shot(pg,f'pockets_corp_{tag}',box if await box.count() else None)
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
