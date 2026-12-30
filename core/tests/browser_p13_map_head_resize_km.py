"""П.13 (Роман 25.12.2026) live Flask/Chromium, «Карта проверок», 1440×900, classic light и new dark:
1) шапка таблицы закреплена: при прокрутке окна стоит сразу под панелью вкладок (и в режиме «Редактировать»),
   не выходит за низ таблицы, на верху страницы не сдвинута;
2) КМ: тост ошибки формата закрывается по Esc и при исправлении значения, чужой тост ошибки не трогается;
3) ширина столбцов мышью как в Excel: перетаскивание границы шапки, ширина переживает перерисовку,
   двойной щелчок возвращает ширину по содержимому, «Комментарий» с заданной шириной не подгоняется,
   после перезагрузки ширины сброшены (только память вкладки), запросов на запись нет.
Run with TRACKER_WORKSPACE, TRACKER_TEST_SOURCE_DB, TRACKER_TEST_OUTPUT; noshot без PNG.
"""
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
TID='p13_t';NAME='P13 шапка, ширина столбцов, КМ'
COMMENT=('01.12.2026 — Первое предложение комментария о ходе проверки и составе участников. Второе предложение уточняет сроки '
         'и порядок согласования с банком. Третье предложение описывает основные замечания по моделям. Четвёртое предложение '
         'фиксирует дальнейшие шаги куратора.')
YEAR=int(DAY[:4])
PK=(db.query_one('SELECT name FROM pockets WHERE direction=? AND is_active=1 AND year=? ORDER BY name LIMIT 1',('корпоративная',YEAR)) or {}).get('name')
bank=db.query('SELECT * FROM departments ORDER BY id LIMIT 1')[0]['id']
db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,start_date,deadline,map_status,map_plan_end,lead_department,created_at,curator,folder) '
        'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',(TID,NAME,'active','audit','корпоративная',DAY,(TODAY+timedelta(days=60)).isoformat(),'Проверка',
        (TODAY+timedelta(days=20)).isoformat(),bank,DAY,'Куратор1',COMMENT))
db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,100)',(TID,bank))
def reset():
 db.exec("UPDATE tasks SET name=?,km='',final_doc_no='',pocket='',curator='Куратор1',folder=? WHERE id=?",(NAME,COMMENT,TID))
def row():return db.query_one('SELECT * FROM tasks WHERE id=?',(TID,))
from auth import hash_kody
db.user_create('p13_ui',hash_kody('test-only'),'admin','P13 UI','')
@app.route('/__test_login')
def login():
 from flask import session
 session['uid']=db.query_one("SELECT id FROM users WHERE username='p13_ui'")['id'];return 'ok'
from werkzeug.serving import make_server
srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start();BASE='http://127.0.0.1:'+str(srv.server_port)
from playwright.async_api import async_playwright
report={'checks':{},'screenshots':[],'errors':[],'console_errors':[],'dialogs':[],'measure':{},'source_sha256':sha,'pocket':PK}
def ck(k,ok,info=None):
 report['checks'][k]={'ok':bool(ok),'info':info}
 if not ok:print('FAIL',k,str(info)[:400],flush=True)
async def ready(pg):
 await pg.wait_for_load_state('networkidle');await pg.evaluate('document.fonts.ready');await pg.wait_for_timeout(250)
async def eshot(pg,name,sel):
 if 'noshot' in sys.argv:return
 await ready(pg);p=OUT/(name+'.png');await pg.locator(sel).screenshot(path=str(p));report['screenshots'].append(str(p.relative_to(W)))
async def shot(pg,name,clip=None):
 if 'noshot' in sys.argv:return
 await ready(pg);p=OUT/(name+'.png');await pg.screenshot(path=str(p),clip=clip);report['screenshots'].append(str(p.relative_to(W)))
R='.kp-row[data-id="'+TID+'"]'
def cell(col):return R+' td[data-fe="'+col+'"]'
CHIP_JS="""ids=>ids.map(id=>{const b=document.getElementById(id);if(!b)return {id,missing:true};const r=b.getBoundingClientRect(),s=getComputedStyle(b);
 return {id,vis:!b.hidden&&r.width>0,h:Math.round(r.height*10)/10,w:Math.round(r.width),fs:s.fontSize,br:parseFloat(s.borderTopLeftRadius),fw:s.fontWeight,text:b.textContent.trim(),dis:b.disabled}})"""
ACT_JS="""()=>{const a=document.activeElement;return a?{fe:a.getAttribute('data-fe'),tag:a.tagName,row:(a.closest('tr')||{getAttribute:()=>null}).getAttribute('data-id'),cls:a.className}:null}"""
async def txt(pg,sel):return (await pg.locator(sel).inner_text()).strip()
async def focus(pg,col):
 await pg.evaluate("s=>{const e=document.querySelector(s);e.scrollIntoView({block:'center'});e.focus()}",cell(col))
HEAD_JS="""()=>{const t=document.querySelector('#tasksFullList table.kp-table');const th=t.querySelector('thead th.kp-th-name');const tabs=document.querySelector('.tracker-tabs');
 const r=th.getBoundingClientRect(),tb=tabs.getBoundingClientRect(),tr=t.getBoundingClientRect();const hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
 const l=document.getElementById('tasksFullList');
 return {thTop:Math.round(r.top*10)/10,thBottom:Math.round(r.bottom),tabsBottom:Math.round(tb.bottom*10)/10,tblTop:Math.round(tr.top),tblBottom:Math.round(tr.bottom),y:t.style.getPropertyValue('--kp-th-y'),
  stuck:t.classList.contains('kp-head-stuck'),hitHead:!!(hit&&hit.closest&&hit.closest('thead')),sy:Math.round(scrollY),docH:document.scrollingElement.scrollHeight,lsw:l.scrollWidth,lcw:l.clientWidth}}"""
TOAST_JS="""()=>{const n=document.getElementById('trackerNotif');return {show:!!n&&n.classList.contains('show'),msg:n?(n.textContent||'').trim():''}}"""
WID_JS="""id=>{const th=document.querySelector('#tasksFullList thead th.kp-th-'+id);if(!th)return null;const i=Array.prototype.indexOf.call(th.parentElement.children,th)+1;
 const td=document.querySelector('#tasksFullList tbody tr.kp-row td:nth-child('+i+')');const h=th.querySelector('.kp-colrz');const hr=h&&h.getBoundingClientRect();
 const b=th.querySelector('.kp-hbtn');const l=document.getElementById('tasksFullList');
 return {th:Math.round(th.getBoundingClientRect().width*10)/10,td:td&&Math.round(td.getBoundingClientRect().width*10)/10,h:hr&&[hr.left,hr.top,hr.width,hr.height],cur:h&&getComputedStyle(h).cursor,
  menu:b&&b.getAttribute('aria-expanded'),cmt:l.getAttribute('data-kp-cmt-w')}}"""
async def head_checks(pg,tag,mode,M):
 res=[]
 for y in (0,450,900,'end'):
  yy='document.scrollingElement.scrollHeight' if y=='end' else str(y)
  await pg.evaluate('window.scrollTo(0,'+yy+')');await pg.wait_for_timeout(180)
  h=await pg.evaluate(HEAD_JS);h['want']=y;res.append(h)
 M['head_'+mode]=res
 top=res[0]
 ck(tag+'_'+mode+'_head_top_not_shifted',top['y'] in ('','0px') and top['thTop']>=top['tabsBottom'],top)
 for h in res[1:]:
  if h['tblTop']<h['tabsBottom']:
   lim=h['tblBottom']-(h['thBottom']-h['thTop'])
   ok=h['hitHead'] and h['stuck'] and (abs(h['thTop']-h['tabsBottom'])<=1.5 or h['thTop']<=lim+1) and h['thBottom']<=h['tblBottom']+1
   ck(tag+'_'+mode+'_head_pinned_'+str(h['want']),ok,h)
 # настоящий скролл колесом мыши
 await pg.evaluate('window.scrollTo(0,0)');await pg.wait_for_timeout(150)
 await pg.mouse.move(720,700);await pg.mouse.wheel(0,600);await pg.wait_for_timeout(400)
 h=await pg.evaluate(HEAD_JS);M['head_wheel_'+mode]=h
 ck(tag+'_'+mode+'_head_pinned_wheel',h['sy']>0 and (h['tblTop']>=h['tabsBottom'] or (abs(h['thTop']-h['tabsBottom'])<=1.5 and h['hitHead'])),h)
 await shot(pg,'sticky_'+mode+'_'+tag)
async def toast(pg):return await pg.evaluate(TOAST_JS)
async def drag(pg,col,dx):
 w=await pg.evaluate(WID_JS,col);x=w['h'][0]+w['h'][2]/2;y=w['h'][1]+w['h'][3]/2
 await pg.mouse.move(x,y);await pg.mouse.down();await pg.mouse.move(x+dx/2,y,steps=4);await pg.mouse.move(x+dx,y,steps=4);await pg.mouse.up();await pg.wait_for_timeout(250)
 return w
async def main():
 async with async_playwright() as pw:
  br=await pw.chromium.launch(headless=True,args=['--no-sandbox'])
  for skin,theme in [('classic','light'),('new','dark')]:
   tag=skin+'_'+theme;reset();M=report['measure'].setdefault(tag,{});writes=[]
   ctx=await br.new_context(viewport={'width':1440,'height':900},timezone_id='Europe/Samara',locale='ru-RU')
   await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+')')
   pg=await ctx.new_page();pg.set_default_timeout(15000)
   pg.on('dialog',lambda d:(report['dialogs'].append(d.message[:120]),asyncio.ensure_future(d.accept())))
   pg.on('pageerror',lambda e:report['errors'].append(str(e)))
   pg.on('console',lambda m:report['console_errors'].append(m.text) if m.type=='error' else None)
   pg.on('request',lambda q:writes.append(q.method+' '+q.url) if q.method!='GET' and '/api/' in q.url else None)
   await pg.goto(BASE+'/__test_login');await pg.goto(BASE+'/',wait_until='networkidle')
   await pg.locator('[data-tab="tasks"]').first.click();await ready(pg);await pg.wait_for_selector(R)
   # 1) закреплённая шапка: просмотр и режим правки
   await head_checks(pg,tag,'view',M)
   await pg.evaluate('window.scrollTo(0,0)')
   await pg.locator('#kpFeEditBtn').click();await pg.wait_for_timeout(500)
   await head_checks(pg,tag,'edit',M)
   # 2) КМ
   km0=await txt(pg,cell('km'))
   await focus(pg,'km');await pg.keyboard.press('Enter');await pg.locator(cell('km')+' input').fill('123');await pg.keyboard.press('Enter')
   a=await toast(pg);ck(tag+'_km_bad_toast_shown',a['show'] and 'КМ' in a['msg'],a)
   await pg.keyboard.press('Escape');await pg.wait_for_timeout(150)
   a=await toast(pg);ck(tag+'_km_esc_hides_toast',not a['show'] and await pg.locator(cell('km')+' input').count()==0 and await txt(pg,cell('km'))==km0,[a,km0])
   await focus(pg,'km');await pg.keyboard.press('Enter');await pg.locator(cell('km')+' input').fill('12');await pg.keyboard.press('Enter')
   a=await toast(pg);ck(tag+'_km_bad_toast_again',a['show'],a)
   await pg.locator(cell('km')+' input').fill('12-34567');await pg.wait_for_timeout(100)
   a=await toast(pg);ck(tag+'_km_fix_hides_toast',not a['show'] and await pg.locator(cell('km')+' input.bad').count()==0,a)
   await shot(pg,'km_fixed_'+tag)
   hs=await pg.evaluate("(()=>{const l=document.getElementById('tasksFullList');const t=l&&l.querySelector('table');return {sw:l.scrollWidth,cw:l.clientWidth,tw:t?Math.ceil(t.getBoundingClientRect().width):0}})()")
   ck(tag+'_km_edit_no_hscroll',hs['sw']<=hs['cw'] and hs['tw']<=hs['cw'],hs)
   await pg.keyboard.press('Enter');await pg.wait_for_timeout(200)
   a=await toast(pg);ck(tag+'_km_commit_no_toast',not a['show'] and await txt(pg,cell('km'))=='12-34567',[a,await txt(pg,cell('km'))])
   await pg.evaluate("window.__trackerNotify('Посторонняя ошибка','error')")
   await focus(pg,'km');await pg.keyboard.press('Enter');await pg.keyboard.press('Escape');await pg.wait_for_timeout(150)
   a=await toast(pg);ck(tag+'_km_foreign_toast_kept',a['show'] and 'Посторонняя' in a['msg'],a)
   await pg.locator('#trackerNotif .notif-close').click()
   await pg.locator('#kpFeCancelBtn').click();await pg.wait_for_timeout(500)
   ck(tag+'_km_db_unchanged',(row()['km'] or '')=='',row()['km'])
   # 3) ширина столбцов мышью
   await pg.evaluate('window.scrollTo(0,0)');await pg.wait_for_timeout(200)
   writes.clear()
   n0=await pg.evaluate(WID_JS,'name');c0=await pg.evaluate(WID_JS,'comment');M['w0']=[n0,c0]
   ck(tag+'_rz_handle_present',n0['h'] and n0['h'][2]>=6 and n0['cur']=='col-resize',n0)
   await drag(pg,'name',80)
   n1=await pg.evaluate(WID_JS,'name');M['w_name_drag']=n1
   ck(tag+'_rz_name_wider',abs(n1['th']-(n0['th']+80))<=3 and abs(n1['td']-n1['th'])<=1,[n0,n1])
   ck(tag+'_rz_no_menu',n1['menu']!='true',n1)
   await shot(pg,'resized_name_'+tag,{'x':0,'y':0,'width':1440,'height':560})
   await pg.locator('#kpMapSearch').fill('P13');await pg.wait_for_timeout(500)
   n2=await pg.evaluate(WID_JS,'name');ck(tag+'_rz_survives_rerender',abs(n2['th']-n1['th'])<=1.5,[n1,n2])
   await pg.locator('#kpMapSearch').fill('');await pg.wait_for_timeout(500)
   await drag(pg,'name',-160)
   n3=await pg.evaluate(WID_JS,'name');ck(tag+'_rz_name_narrower',abs(n3['th']-(n1['th']-160))<=3 or (n1['th']-160<40 and abs(n3['th']-40)<=1),[n1,n3])
   c1=await pg.evaluate(WID_JS,'comment')
   await drag(pg,'comment',-50)
   c2=await pg.evaluate(WID_JS,'comment');ck(tag+'_rz_comment_user_width',abs(c2['th']-(c1['th']-50))<=3,[c1,c2])
   await pg.set_viewport_size({'width':1460,'height':900});await pg.wait_for_timeout(400);await pg.set_viewport_size({'width':1440,'height':900});await pg.wait_for_timeout(600)
   c3=await pg.evaluate(WID_JS,'comment');ck(tag+'_rz_comment_not_refit',abs(c3['th']-c2['th'])<=1.5,[c2,c3])
   await shot(pg,'resized_'+tag,{'x':0,'y':0,'width':1440,'height':560})
   hh=await pg.evaluate(WID_JS,'name');x=hh['h'][0]+hh['h'][2]/2;y=hh['h'][1]+hh['h'][3]/2
   await pg.mouse.dblclick(x,y);await pg.wait_for_timeout(400)
   n4=await pg.evaluate(WID_JS,'name');ck(tag+'_rz_dblclick_auto',abs(n4['th']-n0['th'])<=3,[n0,n4])
   ck(tag+'_rz_no_writes',not writes,writes[:5])
   await pg.reload(wait_until='networkidle');await pg.locator('[data-tab="tasks"]').first.click();await ready(pg);await pg.wait_for_selector(R)
   c5=await pg.evaluate(WID_JS,'comment');ck(tag+'_rz_reset_after_reload',abs(c5['th']-c0['th'])<=3 and c5['cmt']==c0['cmt'],[c0,c5])
   ck(tag+'_rz_not_in_storage',await pg.evaluate("()=>!/colW|kp-colw/i.test(JSON.stringify(localStorage)+JSON.stringify(sessionStorage))"))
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
