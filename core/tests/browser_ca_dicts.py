"""Сотрудники ЦА во вкладке «Сотрудники → Справочники» (по аналогии с банками): группа «ЦА · ответственные»,
добавление через ➕ с отделом «🏛 ЦА» (только имя и должность), правка с переименованием в задачах, карточка только для
просмотра, удаление (запрет, если указан в задачах). Live app, disposable source DB, обе темы 1440. noshot supported."""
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
TODAY=amap.samara_today();DAY=TODAY.isoformat();Y=int(DAY[:4])

K='корпоративная'
CA0='RS Иванов И.';CA0N='RS Иванов Иван';NEW='RS Петров П.';ROLE='Начальник отдела'
def seed():
 db.exec("DELETE FROM task_departments WHERE task_id LIKE 'rs_t%'");db.exec("DELETE FROM tasks WHERE id LIKE 'rs_t%'")
 db.exec("DELETE FROM ca_staff WHERE name LIKE 'RS %'");db.exec("DELETE FROM employees WHERE name LIKE 'RS %'")
 db.exec("INSERT INTO ca_staff(name,name_key,created_at) VALUES (?,?,?)",(CA0,CA0.lower(),DAY))
 bank=db.query('SELECT * FROM departments ORDER BY id LIMIT 1')[0]['id']
 db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,start_date,deadline,pocket,lead_department,curator,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
         ('rs_t1','RS проверка 1','active','audit',K,DAY,(TODAY+timedelta(days=60)).isoformat(),'',bank,CA0,DAY))
 db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,100)',('rs_t1',bank))
def cur(tid):return db.query_one('SELECT curator FROM tasks WHERE id=?',(tid,))['curator']
def ca_row(n):return db.query_one('SELECT * FROM ca_staff WHERE name=?',(n,))
from auth import hash_kody
db.user_create('rs_sa',hash_kody('test-only'),'superadmin','RS Super','')
@app.route('/__test_login')
def login():
 from flask import session,request
 session['uid']=db.query_one('SELECT id FROM users WHERE username=?',(request.args.get('u','rs_sa'),))['id'];return 'ok'
from werkzeug.serving import make_server
srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start();BASE='http://127.0.0.1:'+str(srv.server_port)
from playwright.async_api import async_playwright
report={'checks':{},'screenshots':[],'errors':[],'console_errors':[],'measure':{},'source_sha256':sha}
def ck(k,ok,info=None):
 report['checks'][k]={'ok':bool(ok),'info':info}
 if not ok:print('FAIL',k,str(info)[:400],flush=True)
async def ready(pg):
 await pg.wait_for_load_state('networkidle');await pg.evaluate('document.fonts.ready');await pg.wait_for_timeout(300)
async def shot(pg,name,clip_sel=None):
 if 'noshot' in sys.argv:return
 await ready(pg);p=OUT/(name+'.png')
 if clip_sel:await pg.locator(clip_sel).first.screenshot(path=str(p))
 else:await pg.screenshot(path=str(p))
 report['screenshots'].append(str(p))
CELL="""(id)=>{const td=document.querySelector('#tasksFullList table.kp-table tbody tr[data-id="'+id+'"] td.kp-cur');if(!td)return null;
 return {text:td.innerText,unk:[...td.querySelectorAll('.resp-unk')].map(e=>e.innerText),ovf:td.scrollWidth>td.clientWidth+1}}"""
OVL="""(sel)=>{const box=document.querySelector(sel);if(!box)return null;const b=box.getBoundingClientRect();
 const els=[...box.querySelectorAll('button,input,select,label,.resp-msg:not([hidden])')].filter(e=>e.offsetParent);
 const R=e=>e.getBoundingClientRect();let ov=[];
 for(let i=0;i<els.length;i++)for(let j=i+1;j<els.length;j++){const a=R(els[i]),c=R(els[j]);if(els[i].contains(els[j])||els[j].contains(els[i]))continue;
  const w=Math.min(a.right,c.right)-Math.max(a.left,c.left),h=Math.min(a.bottom,c.bottom)-Math.max(a.top,c.top);if(w>2&&h>2)ov.push([els[i].className||els[i].tagName,els[j].className||els[j].tagName])}
 return {x:b.x,y:b.y,w:b.width,h:b.height,inview:b.left>=0&&b.top>=0&&b.right<=innerWidth&&b.bottom<=innerHeight,overlaps:ov.slice(0,5),hovf:box.scrollWidth>box.clientWidth+1}}"""
CONTRAST="""(sel)=>{function rgb(s){const m=s.match(/[\\d.]+/g);return m?m.map(Number):[0,0,0,0]}
 function L(c){const f=v=>{v/=255;return v<=.03928?v/12.92:Math.pow((v+.055)/1.055,2.4)};return .2126*f(c[0])+.7152*f(c[1])+.0722*f(c[2])}
 function bg(e){while(e){const c=rgb(getComputedStyle(e).backgroundColor);if(c.length<4||c[3]>0.5)return c;e=e.parentElement}return [255,255,255]}
 return [...document.querySelectorAll(sel)].filter(e=>e.offsetParent).slice(0,6).map(e=>{const a=L(rgb(getComputedStyle(e).color)),b=L(bg(e));return {t:e.innerText.slice(0,30),cr:Math.round(((Math.max(a,b)+.05)/(Math.min(a,b)+.05))*100)/100}})}"""
MODE="""()=>{const v=id=>{const e=document.getElementById(id);const g=e&&e.closest('.form-group');return !!(g&&g.offsetParent)};
 const fr=document.getElementById('emp_fired');const row=fr&&fr.closest('.form-row');
 const s=document.getElementById('emp_department_select');const sb=document.getElementById('saveEmployeeBtn');
 return {color:v('emp_color'),direction:v('emp_direction'),hired:v('emp_hired_date'),vac:v('vacList'),fired:!!(row&&row.offsetParent),
  role:v('emp_role'),name:v('emp_name'),hint:!!(document.getElementById('empCaHint')&&document.getElementById('empCaHint').offsetParent),
  sel:s?s.value:null,selDisabled:s?s.disabled:null,opts:s?[...s.options].map(o=>o.value):[],
  title:(document.getElementById('employeeModalTitle')||{}).textContent,save:!!(sb&&sb.offsetParent),
  nameDisabled:document.getElementById('emp_name').disabled,open:document.getElementById('employeeModal').classList.contains('active')}}"""
FLD="""(id)=>{const e=document.getElementById(id);if(!e)return null;const cs=getComputedStyle(e),g=e.closest('.form-group'),n=document.getElementById('emp_name').closest('.form-group');
 return {bg:cs.backgroundColor,color:cs.color,op:cs.opacity,cursor:cs.cursor,border:cs.borderColor,arrow:cs.backgroundImage!=='none'||cs.appearance,
  w:g?Math.round(g.getBoundingClientRect().width):0,nw:n?Math.round(n.getBoundingClientRect().width):0,ph:e.placeholder||''}}"""
GROUPS="""()=>[...document.querySelectorAll('#employeesList .dict-emp-group')].map(g=>({k:g.getAttribute('data-gkey'),
 n:(g.querySelector('.dict-emp-groupname')||{}).innerText,items:[...g.querySelectorAll('.dict-item')].map(i=>({ca:i.classList.contains('dict-ca-item'),
 name:(i.querySelector('.dict-item-name')||{}).innerText,meta:(i.querySelector('.dict-item-meta')||{innerText:''}).innerText,
 btns:[...i.querySelectorAll('[data-act]')].map(b=>b.getAttribute('data-act'))}))}))"""
async def notif(pg):
 await pg.wait_for_timeout(500);return await pg.evaluate("()=>{const n=document.getElementById('trackerNotif');return n?n.innerText:''}")
async def open_dicts(pg):
 await pg.locator('#employeesTabBtn').click();await pg.locator('#employeesTabDropdown [data-target-tab="dicts"]').click()
 await pg.wait_for_selector('#employeesList .dict-emp-group');await ready(pg)
async def main():
 async with async_playwright() as p:
  b=await p.chromium.launch(args=['--no-sandbox'])
  for theme in ('classic_light','new_dark'):
   seed();T=theme;skin,th=theme.split('_')
   pg=await b.new_page(viewport={'width':1440,'height':900});pg.set_default_timeout(15000)
   pg.on('pageerror',lambda e:report['errors'].append(str(e)))
   pg.on('console',lambda m:m.type=='error' and report['console_errors'].append(m.text))
   bad_resp=[];pg.on('response',lambda r:r.status>=400 and bad_resp.append([r.status,r.url.split('?')[0][-60:]]))
   dialogs=[]
   async def on_dialog(d):
    dialogs.append(d.message);await d.accept()
   pg.on('dialog',lambda d:asyncio.ensure_future(on_dialog(d)))
   await pg.add_init_script("try{localStorage.setItem('reestr_ui_skin',%s);localStorage.setItem('reestr_tracker_theme',%s)}catch(e){}"%(json.dumps(skin),json.dumps(th)))
   await pg.goto(BASE+'/__test_login?u=rs_sa');await pg.goto(BASE+'/',wait_until='networkidle')
   c0=await pg.evaluate("()=>document.body.classList.contains('trk-theme-light')");ck(T+'_theme_applied',(th=='light')==c0,c0)
   await open_dicts(pg)
   g=await pg.evaluate(GROUPS);report['measure'][T+'_groups0']=g[:3]
   ck(T+'_ca_group_first',g and g[0]['k']=='__ca__' and 'ЦА' in g[0]['n'],g[:1])
   ca=[i for i in (g[0]['items'] if g else []) if CA0 in (i['name'] or '')]
   ck(T+'_ca_item_badge',ca and ca[0]['ca'] and 'ответственный в 1 задаче' in ca[0]['meta'] and ca[0]['btns']==['edit','delete'],ca)
   ck(T+'_ca_not_in_banks',all(not any(CA0 in (i['name'] or '') for i in x['items']) for x in g[1:]),None)
   cr=await pg.evaluate(CONTRAST,'#employeesList .badge-ca');report['measure'][T+'_badge_contrast']=cr
   ck(T+'_badge_contrast',cr and min(x['cr'] for x in cr)>=4.5,cr)
   cnt=await pg.evaluate("()=>+document.getElementById('employeesCount').textContent")
   n_emp=db.query_one('SELECT COUNT(*) c FROM employees')['c'];n_ca=db.query_one('SELECT COUNT(*) c FROM ca_staff')['c']
   ck(T+'_count_total',cnt==n_emp+n_ca,[cnt,n_emp,n_ca])
   gh=await pg.evaluate(CONTRAST,'#employeesList .dict-emp-groupname, #employeesList .dict-emp-groupcount');report['measure'][T+'_grouphead_contrast']=gh
   ck(T+'_grouphead_contrast',gh and min(x['cr'] for x in gh)>=4.5,gh)
   await shot(pg,'dicts_ca_group_'+T,'#employeesList')
   # ➕ новый сотрудник ЦА
   await pg.locator('#addEmployeeBtn').click();await pg.wait_for_selector('#employeeModal.active')
   m0=await pg.evaluate(MODE);ck(T+'_new_has_ca_option','__ca__' in m0['opts'] and m0['color'] and m0['direction'] and not m0['hint'],m0)
   await pg.select_option('#emp_department_select','__ca__');await pg.wait_for_timeout(150)
   m1=await pg.evaluate(MODE)
   ck(T+'_ca_mode_fields',m1['name'] and m1['role'] and m1['hint'] and not any(m1[k] for k in ('color','direction','hired','vac','fired')),m1)
   f1=await pg.evaluate(FLD,'emp_role');report['measure'][T+'_role_fld']=f1
   ck(T+'_role_full_width',f1 and abs(f1['w']-f1['nw'])<=4,f1)
   fe=await pg.evaluate(FLD,'emp_name')
   ov=await pg.evaluate(OVL,'#employeeModal .modal-content');report['measure'][T+'_modal_ovl']=ov
   ck(T+'_modal_layout',ov and ov['inview'] and not ov['overlaps'] and not ov['hovf'],ov)
   await pg.fill('#emp_name',NEW);await pg.fill('#emp_role',ROLE)
   await shot(pg,'modal_ca_new_'+T,'#employeeModal .modal-content')
   await pg.locator('#saveEmployeeBtn').click();await pg.wait_for_function("()=>!document.getElementById('employeeModal').classList.contains('active')")
   msg=await notif(pg);r=ca_row(NEW)
   ck(T+'_add_saved_db',r and r['role']==ROLE and not db.query_one('SELECT 1 FROM employees WHERE name=?',(NEW,)),dict(r) if r else None)
   ck(T+'_add_msg','добавлен' in msg and NEW in msg,msg)
   await pg.wait_for_function("(n)=>[...document.querySelectorAll('#employeesList .dict-ca-item .dict-item-name')].some(e=>e.innerText.includes(n))",arg=NEW)
   g=await pg.evaluate(GROUPS);it=[i for i in g[0]['items'] if NEW in i['name']]
   ck(T+'_add_in_list',it and ROLE in it[0]['meta'] and 'пока не назначен' in it[0]['meta'],it)
   rd=await pg.evaluate("(n)=>window.trkResp&&window.trkResp.data?(window.trkResp.data.ca||[]).some(e=>e.name===n):null",NEW)
   ck(T+'_picker_refreshed',rd is True,rd)
   # повторное открытие ➕ — режим сброшен, выбор банка показывает поля ТБ
   await pg.locator('#addEmployeeBtn').click();await pg.wait_for_selector('#employeeModal.active')
   m2=await pg.evaluate(MODE);ck(T+'_mode_reset_on_reopen',m2['color'] and m2['direction'] and not m2['hint'] and m2['sel']=='' and not m2['selDisabled'],m2)
   await pg.locator('#employeeModal [data-close="employeeModal"]').click();await pg.wait_for_timeout(200)
   # ✏️ переименование CA0 → обновление задачи
   await pg.locator('#employeesList .dict-ca-item',has_text=CA0).locator('[data-act="edit"]').click();await pg.wait_for_selector('#employeeModal.active')
   m3=await pg.evaluate(MODE);ck(T+'_edit_mode',m3['title']=='Редактировать сотрудника ЦА' and m3['sel']=='__ca__' and m3['selDisabled'] and m3['opts']==['__ca__'] and m3['hint'] and m3['save'],m3)
   tx3=await pg.evaluate("()=>({lab:document.querySelector('#emp_name').closest('.form-group').querySelector('label').innerText.trim(),hint:document.getElementById('empCaHint').innerText.trim()})");ck(T+'_edit_fill_hints',tx3['lab'].endswith('*') and 'Достаточно имени' in tx3['hint'],tx3)
   await pg.fill('#emp_name',CA0N);await pg.locator('#saveEmployeeBtn').click()
   await pg.wait_for_function("()=>!document.getElementById('employeeModal').classList.contains('active')");msg=await notif(pg)
   ck(T+'_rename_tasks',cur('rs_t1')==CA0N and ca_row(CA0N) and not ca_row(CA0),cur('rs_t1'))
   ck(T+'_rename_msg','обновлено в 1 задаче' in msg,msg)
   # карточка только для просмотра
   await pg.wait_for_selector('#employeesList .dict-ca-item:has-text("%s")'%CA0N)
   await pg.locator('#employeesList .dict-ca-item',has_text=CA0N).locator('.dict-item-name').click();await pg.wait_for_selector('#employeeModal.active')
   m4=await pg.evaluate(MODE);ck(T+'_readonly_card',m4['title']=='Карточка сотрудника ЦА' and not m4['save'] and m4['nameDisabled'] and m4['hint'],m4)
   fd=await pg.evaluate(FLD,'emp_name');fr=await pg.evaluate(FLD,'emp_role');fs=await pg.evaluate(FLD,'emp_department_select');report['measure'][T+'_ro_fld']=[fe,fd,fr,fs]
   ck(T+'_readonly_looks_disabled',fd and float(fd['op'])<=0.75 and float(fr['op'])<=0.75 and fd['cursor']!='text' and not fr['ph'].startswith('Выберите') and fs['arrow']=='none',[fd,fr,fs])
   tx4=await pg.evaluate("()=>({lab:document.querySelector('#emp_name').closest('.form-group').querySelector('label').innerText.trim(),hint:document.getElementById('empCaHint').innerText.trim()})");ck(T+'_readonly_no_fill_hints',tx4['lab'].casefold()=='имя' and 'Достаточно имени' not in tx4['hint'] and 'руководят' in tx4['hint'],tx4)
   await shot(pg,'modal_ca_card_'+T,'#employeeModal .modal-content')
   await pg.locator('#employeeModal [data-close="employeeModal"]').click();await pg.wait_for_timeout(200)
   # 🗑: занятого нельзя, свободного можно
   dialogs.clear()
   await pg.locator('#employeesList .dict-ca-item',has_text=CA0N).locator('[data-act="delete"]').click();msg=await notif(pg)
   ck(T+'_delete_used_refused',ca_row(CA0N) and 'удалить нельзя' in msg and not dialogs and not bad_resp,[msg,dialogs,bad_resp])
   await pg.locator('#employeesList .dict-ca-item',has_text=NEW).locator('[data-act="delete"]').click();await pg.wait_for_timeout(800)
   ck(T+'_delete_free',not ca_row(NEW) and not await pg.locator('#employeesList .dict-ca-item',has_text=NEW).count(),None)
   await shot(pg,'dicts_after_'+T,'#employeesList')
   await pg.close()
  await b.close()
try:asyncio.run(main())
except Exception as e:
 import traceback;report['stand_error']=traceback.format_exc();ck('stand_completed',False,str(e)[:300])
finally:
 srv.shutdown()
 report['js_errors']=report['errors']+[c for c in report['console_errors'] if 'favicon' not in c]
 ck('no_js_errors',not report['js_errors'],report['js_errors'][:5])
 report['source_unchanged']=hashlib.sha256(SOURCE.read_bytes()).hexdigest()==sha
 fails=[k for k,v in report['checks'].items() if not v['ok']]
 report['summary']={'total':len(report['checks']),'failed':fails}
 (OUT/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=1,default=str))
 print('CHECKS',len(report['checks']),'FAIL',fails,flush=True)
