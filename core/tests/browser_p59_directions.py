"""p59 live app, disposable source DB: выбор направления К/Р/КР/РК/пусто во всплывающих окнах, карта показывает КР/РК. noshot supported."""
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
         'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(tid,nm,'planning' if tid==TID else 'active','audit',tt,DAY,(TODAY+timedelta(days=60)).isoformat(),'Проверка',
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


async def main():
  async with async_playwright() as p:
   b=await p.chromium.launch(args=['--no-sandbox'])
   for theme in ('classic_light','new_dark'):
    pg=await b.new_page(viewport={'width':1440,'height':900})
    pg.on('pageerror',lambda e:report['errors'].append(str(e)))
    pg.on('console',lambda m:m.type=='error' and report['console_errors'].append(m.text))
    skin,th=theme.split('_')   # ключи как в ui_skin.js / core.js: reestr_ui_skin, reestr_tracker_theme
    await pg.add_init_script("try{localStorage.setItem('reestr_ui_skin',%s);localStorage.setItem('reestr_tracker_theme',%s)}catch(e){}"%(json.dumps(skin),json.dumps(th)))
    await pg.goto(BASE+'/__test_login?u=p15_ad')
    await pg.goto(BASE+'/?open_task='+TID);await pg.wait_for_selector('#task_type_btn',state='visible',timeout=20000);await ready(pg)
    cur=await pg.evaluate("()=>({light:document.body.classList.contains('light-theme')||document.documentElement.dataset.theme==='light'||document.body.classList.contains('trk-theme-light'),bg:getComputedStyle(document.body).backgroundColor,cls:document.body.className})")
    ck(theme+'_theme_applied',(th=='light')==bool(cur['light']) or (th=='dark' and not cur['light']),cur)
    ck(theme+'_btn_label',(await pg.locator('#task_type_btn').inner_text()).strip()=='Корпоративное')
    await pg.click('#task_type_btn');await pg.wait_for_selector('.trk-dir-ov')
    await pg.check('.trk-dir-ov input[data-d="розничная"]')
    await shot(pg,'p59_pick_both_'+theme)
    await pg.click('.trk-dir-ov [data-ok="1"]');await pg.wait_for_selector('.trk-dir-ov .trk-dir-msg')
    msg=await pg.locator('.trk-dir-ov .trk-dir-msg').inner_text();ck(theme+'_confirm_both','оба направления' in msg,msg)
    top=await pg.evaluate("()=>{const b=document.querySelector('.trk-dir-box').getBoundingClientRect();const e=document.elementFromPoint(b.x+b.width/2,b.y+b.height/2);return !!(e&&e.closest('.trk-dir-box'))}")
    ck(theme+'_on_top',top)
    await shot(pg,'p59_confirm_both_'+theme)
    await pg.click('.trk-dir-ov [data-v="1"]');await pg.wait_for_selector('.trk-dir-ov .trk-dir-lead')
    nb=await pg.locator('.trk-dir-ov .trk-dir-lead [data-v]').count();ck(theme+'_leader_two_buttons',nb==2,nb)
    await shot(pg,'p59_leader_'+theme)
    await pg.click('.trk-dir-ov [data-v="РК"]');await pg.wait_for_timeout(200)
    v=await pg.eval_on_selector('#task_type','e=>e.value');ck(theme+'_value_RK',v=='РК',v)
    ck(theme+'_btn_RK','РК' in await pg.locator('#task_type_btn').inner_text())
    ck(theme+'_overlays_closed',await pg.locator('.trk-dir-ov').count()==0)
    # пусто: снять оба -> подтверждение -> ''
    await pg.click('#task_type_btn');await pg.wait_for_selector('.trk-dir-ov')
    for d in ('корпоративная','розничная'):await pg.uncheck('.trk-dir-ov input[data-d="%s"]'%d)
    await pg.click('.trk-dir-ov [data-ok="1"]');await pg.wait_for_selector('.trk-dir-ov .trk-dir-msg')
    ck(theme+'_confirm_none','ни одного' in await pg.locator('.trk-dir-ov .trk-dir-msg').inner_text())
    await pg.click('.trk-dir-ov [data-v="1"]');await pg.wait_for_timeout(200)
    ck(theme+'_value_empty',await pg.eval_on_selector('#task_type','e=>e.value')=='')
    # отмена второго окна не меняет значение
    await pg.click('#task_type_btn');await pg.wait_for_selector('.trk-dir-ov');await pg.check('.trk-dir-ov input[data-d="корпоративная"]');await pg.check('.trk-dir-ov input[data-d="розничная"]')
    await pg.click('.trk-dir-ov [data-ok="1"]');await pg.click('.trk-dir-ov [data-v="1"]');await pg.wait_for_selector('.trk-dir-ov .trk-dir-lead');await pg.click('.trk-dir-ov .trk-dir-cancel')
    ck(theme+'_leader_cancel_keeps',await pg.eval_on_selector('#task_type','e=>e.value')=='')
    # проверка не в «Планировании»: кнопка направления заблокирована так же, как поле
    await pg.goto(BASE+'/?open_task='+TID2);await pg.wait_for_selector('#task_type_btn',state='visible',timeout=20000);await ready(pg)
    ck(theme+'_locked_btn_disabled',await pg.eval_on_selector('#task_type_btn','e=>e.disabled&&document.getElementById("task_type").disabled'))
    await pg.close()
   # карта: КР/РК в столбце «Напр.»
   db.exec("UPDATE tasks SET task_type='КР' WHERE id=?",(TID,));db.exec("UPDATE tasks SET task_type='РК' WHERE id=?",(TID2,))
   pg=await b.new_page(viewport={'width':1440,'height':900});pg.on('pageerror',lambda e:report['errors'].append(str(e)))
   await pg.goto(BASE+'/__test_login?u=p15_ad');await pg.goto(BASE+'/');await pg.wait_for_selector('td.kp-dir',timeout=20000);await ready(pg)
   cells=await pg.evaluate("()=>[...document.querySelectorAll('tr')].filter(r=>/P15 экспорт карты/.test(r.textContent)).map(r=>(r.querySelector('td.kp-dir')||{}).textContent)")
   ck('map_dir_cells',sorted(c.strip() for c in cells)==['КР','РК'],cells)
   await shot(pg,'p59_map')
   await b.close()
try:
 asyncio.run(main())
finally:
 srv.shutdown()
 report['source_unchanged']=hashlib.sha256(SOURCE.read_bytes()).hexdigest()==sha
 ck('source_unchanged',report['source_unchanged']);ck('no_js_errors',not report['errors'],report['errors'][:3])
 (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=1))
 bad=[k for k,v in report['checks'].items() if not v['ok']];print('CHECKS',len(report['checks']),'FAIL',bad,flush=True)
