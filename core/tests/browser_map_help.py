"""Карта проверок: окно «❔ Как пользоваться» (стиль песочницы) справа от «Список / Плитка», «Не показывать при входе»,
показ при входе на карту, содержание по ролям (superadmin / guest), контраст, размер окна. Live app, disposable source DB,
classic_light + new_dark 1440. noshot supported."""
import os
os.environ['OPENBLAS_NUM_THREADS']='1'
import sys,shutil,threading,asyncio,json,logging,io,contextlib,hashlib,sqlite3
from pathlib import Path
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
DAY=amap.samara_today().isoformat()
def seed():
 db.exec("DELETE FROM task_departments WHERE task_id LIKE 'mh_t%'");db.exec("DELETE FROM tasks WHERE id LIKE 'mh_t%'")
 bank=db.query('SELECT * FROM departments ORDER BY id LIMIT 1')[0]['id']
 for i,(nm,kind) in enumerate([('MH Проверка кредитного риска','audit'),('MH Проверка ПОД/ФТ','audit'),('MH Доп. задача','other')]):
  db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,start_date,deadline,pocket,lead_department,curator,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
   ('mh_t%d'%i,nm,'active',kind,'корпоративная',DAY,DAY[:4]+'-12-31','MH карман',bank,'нет',DAY))
 try:db.exec("UPDATE tasks SET map_status='Проверка' WHERE id IN ('mh_t0','mh_t1')");db.exec("UPDATE tasks SET map_status='В работе' WHERE id='mh_t2'")
 except Exception as e:print('map_status',e)
from auth import hash_kody
db.user_create('mh_sa',hash_kody('test-only'),'superadmin','MH Super','')
db.user_create('mh_g',hash_kody('test-only'),'guest','MH Guest','')
@app.route('/__test_login')
def login():
 from flask import session,request
 session['uid']=db.query_one('SELECT id FROM users WHERE username=?',(request.args.get('u','mh_sa'),))['id'];return 'ok'
from werkzeug.serving import make_server
srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start();BASE='http://127.0.0.1:'+str(srv.server_port)
from playwright.async_api import async_playwright
report={'checks':{},'screenshots':[],'errors':[],'console_errors':[],'bad_responses':[],'measure':{},'source_sha256':sha}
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
POS="""()=>{const s=document.getElementById('tskViewSeg'),b=document.getElementById('mapHelpBtn'),d=document.getElementById('dashHelpBtn');
 if(!s||!b)return {btn:!!b};const r=e=>e.getBoundingClientRect(),a=r(s),c=r(b);
 const st=e=>{const x=getComputedStyle(e);return {color:x.color,border:x.borderTopColor,radius:x.borderTopLeftRadius,fw:x.fontWeight,bg:x.backgroundColor}};
 const next=b.previousElementSibling;
 return {btn:true,text:b.innerText.trim(),gap:Math.round(c.left-a.right),dy:Math.round(Math.abs((c.top+c.height/2)-(a.top+a.height/2))),
  h:Math.round(c.height),segh:Math.round(a.height),prevIsSeg:next===s,own:st(b),sand:d?st(d):null,wrap:b.scrollWidth>b.clientWidth+1}}"""
BOX="""()=>{const ov=document.getElementById('mapHelpOv');if(!ov)return {open:false};const b=ov.querySelector('.dash-help-box'),r=b.getBoundingClientRect();
 const cb=ov.querySelector('#mapHelpHide');const lab=cb&&cb.closest('label');
 return {open:true,x:Math.round(r.x),y:Math.round(r.y),w:Math.round(r.width),h:Math.round(r.height),sh:b.scrollHeight,
  inview:r.left>=0&&r.top>=0&&r.right<=innerWidth&&r.bottom<=innerHeight,hovf:b.scrollWidth>b.clientWidth+1,
  title:(ov.querySelector('h3')||{}).innerText,h4:[...ov.querySelectorAll('h4')].map(e=>e.innerText),
  text:b.innerText,cb:!!cb,cbChecked:cb?cb.checked:null,label:lab?lab.innerText.trim():'',
  ok:!!ov.querySelector('.dash-help-ok'),x_:!!ov.querySelector('.dash-help-x'),
  newTags:ov.querySelectorAll('.map-help-new').length,ovbg:getComputedStyle(ov).backgroundColor,words:b.innerText.split(/\\s+/).length}}"""
CONTRAST="""(sel)=>{function rgb(s){const m=s.match(/[\\d.]+/g);return m?m.map(Number):[0,0,0,0]}
 function L(c){const f=v=>{v/=255;return v<=.03928?v/12.92:Math.pow((v+.055)/1.055,2.4)};return .2126*f(c[0])+.7152*f(c[1])+.0722*f(c[2])}
 function bg(e){while(e){const cs=getComputedStyle(e),gi=cs.backgroundImage;if(gi&&gi.indexOf('gradient')>=0){const g=gi.match(/rgba?\\([^)]*\\)/);if(g)return rgb(g[0])}const c=rgb(cs.backgroundColor);if(c.length<4||c[3]>0.5)return c;e=e.parentElement}return [255,255,255]}
 return [...document.querySelectorAll(sel)].filter(e=>e.offsetParent).slice(0,40).map(e=>{const a=L(rgb(getComputedStyle(e).color)),b=L(bg(e));return {t:e.innerText.slice(0,24),cr:Math.round(((Math.max(a,b)+.05)/(Math.min(a,b)+.05))*100)/100}})}"""
HIDE="()=>{try{return localStorage.getItem('map.help.hide')}catch(e){return 'err'}}"
async def go_map(pg):
 await pg.locator('.tracker-tab[data-tab="tasks"]').click()
 await pg.wait_for_selector('#panel-tasks.active');await pg.wait_for_timeout(900)
async def main():
 async with async_playwright() as p:
  b=await p.chromium.launch(args=['--no-sandbox'])
  for theme in ('classic_light','new_dark'):
   seed();T=theme;skin,th=theme.split('_')
   pg=await b.new_page(viewport={'width':1440,'height':900});pg.set_default_timeout(15000)
   pg.on('pageerror',lambda e:report['errors'].append(str(e)))
   pg.on('console',lambda m:m.type=='error' and report['console_errors'].append(m.text))
   pg.on('response',lambda r:r.status>=400 and report['bad_responses'].append([r.status,r.url.split('?')[0][-60:]]))
   await pg.add_init_script("try{localStorage.setItem('reestr_ui_skin',%s);localStorage.setItem('reestr_tracker_theme',%s)}catch(e){}"%(json.dumps(skin),json.dumps(th)))
   await pg.goto(BASE+'/__test_login?u=mh_sa');await pg.goto(BASE+'/',wait_until='networkidle');await pg.wait_for_timeout(1300)
   c0=await pg.evaluate("()=>document.body.classList.contains('trk-theme-light')");ck(T+'_theme_applied',(th=='light')==c0,c0)
   act=await pg.evaluate("()=>!!document.querySelector('#panel-tasks.active')")
   b0=await pg.evaluate(BOX);report['measure'][T+'_load_tab_tasks']=act
   if act:ck(T+'_auto_on_load',b0['open'],b0.get('title'))
   else:
    ck(T+'_no_popup_other_tab',not b0['open'],None)
    await go_map(pg);b0=await pg.evaluate(BOX);ck(T+'_auto_on_enter',b0['open'],None)
   ck(T+'_one_popup',await pg.evaluate("()=>document.querySelectorAll('#mapHelpOv').length")<=1,None)
   if b0['open']:await pg.keyboard.press('Escape');await pg.wait_for_timeout(200)
   ck(T+'_esc_closes',not (await pg.evaluate(BOX))['open'],None)
   if not act:pass
   await pg.wait_for_selector('#tasksFullList table.kp-table tbody tr[data-id="mh_t0"]')
   pos=await pg.evaluate(POS);report['measure'][T+'_pos']=pos
   ck(T+'_btn_right_of_seg',pos.get('btn') and pos['prevIsSeg'] and 0<=pos['gap']<=16 and pos['dy']<=3 and not pos['wrap'],pos)
   ck(T+'_btn_text',pos.get('text')=='❔ Как пользоваться',pos.get('text'))
   ck(T+'_btn_style_as_sandbox',pos.get('sand') and all(pos['own'][k]==pos['sand'][k] for k in ('color','border','radius','fw','bg')),[pos.get('own'),pos.get('sand')])
   await shot(pg,'toolbar_'+T,'#panel-tasks .sum-toolbar')
   # кнопкой
   await pg.locator('#mapHelpBtn').click();await pg.wait_for_timeout(250)
   bx=await pg.evaluate(BOX);report['measure'][T+'_box']={k:v for k,v in bx.items() if k!='text'}
   ck(T+'_btn_opens',bx['open'] and 'Карта проверок' in (bx['title'] or ''),bx.get('title'))
   ck(T+'_box_in_view',bx['open'] and bx['inview'] and not bx['hovf'] and bx['w']<=720,bx)
   ck(T+'_box_short',bx['open'] and bx['sh']<=2*900 and bx['words']<=700,[bx.get('sh'),bx.get('words')])
   ck(T+'_dim_behind',bx['open'] and '0.45' in bx['ovbg'],bx.get('ovbg'))
   ck(T+'_checkbox',bx['cb'] and bx['cbChecked'] is False and bx['label']=='Не показывать при входе',[bx.get('cbChecked'),bx.get('label')])
   need=['Статус АП','Дата план. заверш.','Прочее','Ответственные','▦ Редактировать','✓ Сохранить','▥ Банки','⚖ Нагрузка ТБ','☰ Колонки','📥 Загрузить из таблицы','📤 Экспорт в xlsx','👤 Ответственные','🗂 Карманы','Сбросить фильтры']
   miss=[n for n in need if n not in (bx['text'] or '').replace('\xa0',' ')];ck(T+'_content_admin',not miss and bx['h4']==['Что в таблице','Панель над таблицей','Что можно править','Кнопки администратора'] and bx['newTags']>=8,[miss,bx['h4'],bx['newTags']])
   cr=await pg.evaluate(CONTRAST,'#mapHelpOv h3, #mapHelpOv h4, #mapHelpOv .dash-help-lead, #mapHelpOv li, #mapHelpOv .map-help-new, #mapHelpOv .map-help-soon, #mapHelpOv .map-help-od, #mapHelpOv .dash-help-foot label, #mapHelpOv .dash-help-ok')
   report['measure'][T+'_contrast']=sorted(cr,key=lambda x:x['cr'])[:6];ck(T+'_contrast',cr and min(x['cr'] for x in cr)>=4.5,sorted(cr,key=lambda x:x['cr'])[:4])
   await shot(pg,'help_'+T,'#mapHelpOv .dash-help-box')
   await shot(pg,'help_full_'+T)
   # прокрутка до низа окна (если есть) и скрин низа
   await pg.evaluate("()=>{const b=document.querySelector('#mapHelpOv .dash-help-box');b.scrollTop=b.scrollHeight}")
   await shot(pg,'help_bottom_'+T,'#mapHelpOv .dash-help-box')
   # галочка → Понятно → ключ
   await pg.locator('#mapHelpHide').check();await pg.locator('#mapHelpOv .dash-help-ok').click();await pg.wait_for_timeout(200)
   ck(T+'_hide_saved',await pg.evaluate(HIDE)=='1' and not (await pg.evaluate(BOX))['open'],await pg.evaluate(HIDE))
   await pg.reload(wait_until='networkidle');await pg.wait_for_timeout(1300)
   if not await pg.evaluate("()=>!!document.querySelector('#panel-tasks.active')"):await go_map(pg)
   else:await pg.wait_for_timeout(600)
   ck(T+'_hidden_on_enter',not (await pg.evaluate(BOX))['open'],None)
   await pg.locator('#mapHelpBtn').click();await pg.wait_for_timeout(250)
   bx2=await pg.evaluate(BOX);ck(T+'_btn_opens_when_hidden',bx2['open'] and bx2['cbChecked'] is True,bx2.get('cbChecked'))
   await pg.locator('#mapHelpHide').uncheck();await pg.mouse.click(10,450);await pg.wait_for_timeout(200)
   ck(T+'_overlay_click_closes_and_unhide',not (await pg.evaluate(BOX))['open'] and await pg.evaluate(HIDE) is None,await pg.evaluate(HIDE))
   # факты из описания: клик по строке открывает карточку, шапка — меню
   await pg.locator('#tasksFullList tr[data-id="mh_t0"] td.kp-pocket').click();await pg.wait_for_timeout(900)
   mod=await pg.evaluate("()=>[...document.querySelectorAll('.modal')].filter(m=>m.classList.contains('active')||getComputedStyle(m).display!=='none'&&m.offsetParent).map(m=>m.id)")
   ck(T+'_row_click_opens_card',len(mod)>0,mod)
   await pg.keyboard.press('Escape');await pg.wait_for_timeout(300)
   for mid in mod:
    await pg.evaluate("(id)=>{const m=document.getElementById(id);if(m){m.classList.remove('active');m.style.display=''}}",mid)
   await pg.wait_for_timeout(200)
   pre=await pg.evaluate("()=>[...document.querySelectorAll('body *')].filter(e=>e.offsetParent&&/pop/.test(e.className)).length")
   th0=pg.locator('#tasksFullList table.kp-table thead th').nth(3)
   await th0.click();await pg.wait_for_timeout(400)
   post=await pg.evaluate("()=>[...document.querySelectorAll('body *')].filter(e=>e.offsetParent&&typeof e.className=='string'&&/pop/.test(e.className)).map(e=>e.className).slice(0,4)")
   txt=await pg.evaluate("()=>{const e=document.getElementById('kpPop');return e&&!e.hidden&&e.getClientRects().length?e.innerText.slice(0,400):''}")
   ck(T+'_header_menu',len(post)>0 and ('по возрастанию' in txt.casefold() and 'конкретные значения' in txt.casefold()),[post,txt[:160]])
   await pg.keyboard.press('Escape');await pg.close()
  # гость: просмотр, без раздела администратора
  seed();pg=await b.new_page(viewport={'width':1440,'height':900});pg.set_default_timeout(15000)
  pg.on('pageerror',lambda e:report['errors'].append(str(e)))
  await pg.add_init_script("try{localStorage.setItem('reestr_ui_skin','classic');localStorage.setItem('reestr_tracker_theme','light')}catch(e){}")
  await pg.goto(BASE+'/__test_login?u=mh_g');await pg.goto(BASE+'/',wait_until='networkidle');await pg.wait_for_timeout(1300)
  has=await pg.evaluate("()=>!!document.querySelector('.tracker-tab[data-tab=\"tasks\"]')")
  report['measure']['guest_has_map_tab']=has
  if has:
   if not await pg.evaluate("()=>!!document.querySelector('#panel-tasks.active')"):await go_map(pg)
   bx=await pg.evaluate(BOX)
   if not bx['open']:await pg.locator('#mapHelpBtn').click();await pg.wait_for_timeout(250);bx=await pg.evaluate(BOX)
   ck('guest_view_only',bx['open'] and 'только для просмотра' in bx['text'] and 'Редактировать' not in bx['text'] and 'Кнопки администратора' not in bx['h4'] and 'Загрузить из таблицы' not in bx['text'],[bx.get('h4'),bx.get('sh')])
   await shot(pg,'help_guest_classic_light','#mapHelpOv .dash-help-box')
  await pg.close();await b.close()
try:
 asyncio.run(main())
except Exception as e:
 import traceback;report['crash']=traceback.format_exc();ck('stand_completed',False,str(e)[:300])
finally:
 srv.shutdown()
ck('no_js_errors',not report['errors'] and not report['console_errors'] and not report['bad_responses'],[report['errors'][:3],report['console_errors'][:3],report['bad_responses'][:3]])
ck('source_db_unchanged',hashlib.sha256(SOURCE.read_bytes()).hexdigest()==sha,None)
report['fail']=[k for k,v in report['checks'].items() if not v['ok']]
(OUT/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=1))
print('CHECKS',len(report['checks']),'FAIL',report['fail'],flush=True)
