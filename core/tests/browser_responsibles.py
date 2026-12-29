"""п.4 «Ответственные»: ⚠ «нет в справочнике» в карте, окно «👤 Ответственные» (Добавить / Объединить с подтверждением),
выбор нескольких ответственных в карточке (ЦА + ТБ). Live app, disposable source DB, обе темы 1440. noshot supported."""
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
CA0='RS Иванов И.';UNK1='RS Новый Н.';UNK2='RS Старый С.';TBN='RS Сидоров Т.'
def seed():
 for t in ('task_departments',):db.exec("DELETE FROM task_departments WHERE task_id LIKE 'rs_t%'")
 db.exec("DELETE FROM tasks WHERE id LIKE 'rs_t%'");db.exec("DELETE FROM ca_staff WHERE name LIKE 'RS %'");db.exec("DELETE FROM employees WHERE name LIKE 'RS %'")
 db.exec("INSERT INTO ca_staff(name,name_key,created_at) VALUES (?,?,?)",(CA0,CA0.lower(),DAY))
 bank=db.query('SELECT * FROM departments ORDER BY id LIMIT 1')[0]['id']
 db.exec("INSERT INTO employees(name,department_id,fired,created_at) VALUES (?,?,0,?)",(TBN,bank,DAY))
 for i,cur in enumerate([CA0+', '+UNK1, UNK1+' / '+UNK2, 'нет'],1):
  db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,start_date,deadline,pocket,lead_department,curator,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
          ('rs_t%d'%i,'RS проверка %d'%i,'active','audit',K,DAY,(TODAY+timedelta(days=60)).isoformat(),'',bank,cur,DAY))
  db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,100)',('rs_t%d'%i,bank))
def cur(tid):return db.query_one('SELECT curator FROM tasks WHERE id=?',(tid,))['curator']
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
async def confirm_yes(pg):
 await pg.wait_for_selector('.trk-dir-ov .trk-dir-bar [data-v="1"]');await pg.locator('.trk-dir-ov .trk-dir-bar [data-v="1"]').last.click();await pg.wait_for_timeout(400)
async def main():
 async with async_playwright() as p:
  b=await p.chromium.launch(args=['--no-sandbox'])
  for theme in ('classic_light','new_dark'):
   seed();T=theme;skin,th=theme.split('_')
   pg=await b.new_page(viewport={'width':1440,'height':900});pg.set_default_timeout(15000)
   pg.on('pageerror',lambda e:report['errors'].append(str(e)))
   pg.on('console',lambda m:m.type=='error' and report['console_errors'].append(m.text))
   await pg.add_init_script("try{localStorage.setItem('reestr_ui_skin',%s);localStorage.setItem('reestr_tracker_theme',%s)}catch(e){}"%(json.dumps(skin),json.dumps(th)))
   await pg.goto(BASE+'/__test_login?u=rs_sa');await pg.goto(BASE+'/',wait_until='networkidle')
   c0=await pg.evaluate("()=>document.body.classList.contains('trk-theme-light')");ck(T+'_theme_applied',(th=='light')==c0,c0)
   await pg.locator('[data-tab="tasks"]').first.click();await ready(pg)
   await pg.wait_for_selector('#tasksFullList table.kp-table tbody tr[data-id="rs_t1"] td.kp-cur .resp-n')
   await pg.wait_for_function("()=>window.trkResp&&window.trkResp.data")
   await pg.wait_for_timeout(300)
   hdr=await pg.evaluate("()=>[...document.querySelectorAll('#tasksFullList table.kp-table thead th')].map(t=>t.innerText.trim())")
   ck(T+'_header_renamed',any('ответственные' in h.lower() for h in hdr) and not any('куратор' in h.lower() for h in hdr),hdr)
   c1=await pg.evaluate(CELL,'rs_t1');c2=await pg.evaluate(CELL,'rs_t2');c3=await pg.evaluate(CELL,'rs_t3')
   report['measure'][T+'_cells_before']=[c1,c2,c3]
   ck(T+'_unknown_marked',c1 and c1['unk']==['⚠\u00a0'+UNK1.replace(' Н.','\u00a0Н.')] or (c1 and len(c1['unk'])==1 and 'Новый' in c1['unk'][0]),c1)
   ck(T+'_known_not_marked',c1 and 'Иванов' in c1['text'] and not any('Иванов' in u for u in c1['unk']),c1)
   ck(T+'_two_unknown',c2 and len(c2['unk'])==2,c2)
   ck(T+'_none_is_warn',c3 and 'не указан' in c3['text'],c3)
   ck(T+'_cells_no_ovf',all(c and not c['ovf'] for c in (c1,c2,c3)),[c1,c2,c3])
   # «⚠ имя» не разрывается переносом строки (каждое имя — один фрагмент строки)
   wr=await pg.evaluate("()=>[...document.querySelectorAll('#tasksFullList td.kp-cur .resp-n')].map(e=>[e.innerText,e.getClientRects().length])")
   ck(T+'_names_not_split',wr and all(n==1 for _,n in wr),wr)
   report['measure'][T+'_contrast_unk']=cr=await pg.evaluate(CONTRAST,'#tasksFullList td.kp-cur .resp-unk')
   ck(T+'_unk_contrast',cr and min(x['cr'] for x in cr)>=4.5,cr)
   await shot(pg,'resp_map_'+T,'#tasksFullList table.kp-table')
   # справочник
   await pg.click('#mapRespBtn');await pg.wait_for_selector('.resp-dir .resp-sec--unk .resp-row');await ready(pg)
   un=await pg.evaluate("()=>[...document.querySelectorAll('.resp-dir .resp-sec--unk .resp-row')].map(r=>r.innerText.replace(/\\s+/g,' ').slice(0,120))")
   ck(T+'_dir_unknown_list',len(un)==2 and any(UNK1 in u for u in un) and any(UNK2 in u for u in un),un)
   o=await pg.evaluate(OVL,'.resp-dir');report['measure'][T+'_dir_geom']=o
   ck(T+'_dir_inview_nooverlap',o and o['inview'] and not o['overlaps'] and not o['hovf'],o)
   dim=await pg.evaluate("()=>getComputedStyle(document.querySelector('.resp-ov')).backgroundColor");ck(T+'_dir_dim',dim not in ('rgba(0, 0, 0, 0)','transparent'),dim)
   await shot(pg,'resp_dir_'+T)
   # Добавить UNK2
   i2=next(i for i,u in enumerate(un) if UNK2 in u)
   await pg.click('.resp-dir [data-act="radd"][data-i="%d"]'%i2);await pg.wait_for_timeout(700)
   m=await pg.evaluate("()=>{const e=document.querySelector('.resp-dir .resp-msg');return e&&!e.hidden?e.innerText:''}")
   ck(T+'_radd_msg','добавлен' in m,m)
   ck(T+'_radd_db',db.query_one("SELECT 1 x FROM ca_staff WHERE name=?",(UNK2,)) is not None and cur('rs_t2')==UNK1+' / '+UNK2,[cur('rs_t2'),db.query("SELECT name FROM ca_staff WHERE name LIKE 'RS %'")])
   ck(T+'_radd_msg_name',UNK2 in m,m)
   # Объединить UNK1 -> CA0
   un=await pg.evaluate("()=>[...document.querySelectorAll('.resp-dir .resp-sec--unk .resp-row')].map(r=>r.innerText)")
   ck(T+'_after_radd_one_unknown',len(un)==1 and UNK1 in un[0],un)
   await pg.select_option('.resp-dir .resp-tgt[data-i="0"]',label=None,value=CA0) if False else None
   opts=await pg.evaluate("()=>[...document.querySelector('.resp-dir .resp-tgt[data-i=\"0\"]').options].map(o=>[o.value,o.text])")
   report['measure'][T+'_merge_opts']=opts
   ck(T+'_merge_has_ca_and_tb',any(v==CA0 for v,_ in opts) and any(v==TBN for v,_ in opts),opts)
   await pg.select_option('.resp-dir .resp-tgt[data-i="0"]',value=CA0)
   await pg.click('.resp-dir [data-act="merge"][data-i="0"]')
   await pg.wait_for_selector('.trk-dir-ov .trk-dir-bar [data-v="1"]')
   dimc=await pg.evaluate("()=>{const a=[...document.querySelectorAll('.trk-dir-ov')];return a.map(e=>getComputedStyle(e).backgroundColor)}")
   ck(T+'_confirm_on_top',len(dimc)>=2,dimc)
   ct=await pg.evaluate("()=>{const a=[...document.querySelectorAll('.trk-dir-ov')];return a.length?a[a.length-1].innerText:''}")
   ck(T+'_confirm_text',('Объединить' in ct) and ('в 2 задачах' in ct),ct)
   await shot(pg,'resp_merge_confirm_'+T)
   await confirm_yes(pg)
   m=await pg.evaluate("()=>{const e=document.querySelector('.resp-dir .resp-msg');return e&&!e.hidden?e.innerText:''}")
   ck(T+'_merge_msg','обновлено задач 2' in m,m)
   ck(T+'_merge_db_t1',cur('rs_t1')==CA0,cur('rs_t1'))
   ck(T+'_merge_db_t2',cur('rs_t2')==CA0+', '+UNK2,cur('rs_t2'))
   ck(T+'_no_unknown_left',await pg.locator('.resp-dir .resp-sec--unk .resp-row').count()==0)
   hist=db.query("SELECT COUNT(*) n FROM task_history WHERE task_id IN ('rs_t1','rs_t2')") if db.query_one("SELECT name FROM sqlite_master WHERE name='task_history'") else None
   report['measure'][T+'_hist']=hist
   await shot(pg,'resp_dir_after_'+T)
   await pg.click('.resp-dir [data-act="close"]');await pg.wait_for_timeout(600)
   await pg.wait_for_function("()=>{const td=document.querySelector('#tasksFullList tr[data-id=\"rs_t2\"] td.kp-cur');return td&&!td.querySelector('.resp-unk')&&td.innerText.includes('Старый')}",timeout=8000)
   c1=await pg.evaluate(CELL,'rs_t1');c2=await pg.evaluate(CELL,'rs_t2')
   ck(T+'_map_refreshed',not c1['unk'] and not c2['unk'] and 'Иванов' in c2['text'],[c1,c2])
   # карточка
   await pg.evaluate("window.__trkOpenTaskModal((window.__trkState.tasks||[]).find(t=>t.id==='rs_t2'))")
   await pg.wait_for_selector('#taskRespPick .resp-chips');await ready(pg)
   chips=await pg.evaluate("()=>[...document.querySelectorAll('#taskRespPick .resp-chips .resp-chip, #taskRespPick .resp-chips > *')].map(e=>e.innerText.trim()).filter(Boolean)")
   ck(T+'_card_chips',any('Иванов' in c for c in chips) and any('Старый' in c for c in chips),chips)
   # rs_t2 не в «Планировании»: как и прежний select куратора, поле заблокировано (task-lock) — только чипы без ×
   lk=await pg.evaluate("()=>{const h=document.getElementById('taskRespPick'),q=h.querySelector('input');return {dis:h.classList.contains('resp-pick--dis'),qh:!!(q&&q.hidden),x:h.querySelectorAll('.resp-x').length,cur_dis:document.getElementById('task_curator').disabled}}")
   ck(T+'_card_locked_view',lk['dis'] and lk['qh'] and lk['x']==0 and lk['cur_dis'],lk)
   await shot(pg,'resp_card_locked_'+T)
   # разблокировка тем же путём, что ✏️ → «Да» у админа в краткой сводке (core.js tsumConfirmYes)
   await pg.evaluate("()=>{window.__trkTaskEditOverride='rs_t2';window.__trkOpenTaskModal((window.__trkState.tasks||[]).find(t=>t.id==='rs_t2'))}")
   await pg.wait_for_selector('#taskRespPick input:not([hidden])',timeout=8000);await ready(pg)
   ul=await pg.evaluate("()=>{const h=document.getElementById('taskRespPick');return {dis:h.classList.contains('resp-pick--dis'),x:h.querySelectorAll('.resp-x').length}}")
   ck(T+'_card_unlocked',not ul['dis'] and ul['x']>=2,ul)
   await pg.click('#taskRespPick input');await pg.keyboard.type('RS Сид');await pg.wait_for_timeout(400)
   dd=await pg.evaluate("()=>[...document.querySelectorAll('#taskRespPick .resp-o')].map(e=>e.innerText)")
   ck(T+'_card_search_tb',any('Сидоров' in x for x in dd),dd)
   # список поиска виден целиком: внутри прокручиваемого тела карточки и окна браузера
   dv=await pg.evaluate("""()=>{const dd=document.querySelector('#taskRespPick .resp-dd');if(!dd||dd.hidden)return null;
     const r=dd.getBoundingClientRect();let p=dd.parentElement,box=null;
     for(;p&&p!==document.body;p=p.parentElement){const o=getComputedStyle(p).overflowY;if(o==='auto'||o==='scroll'||o==='hidden'){box=p;break}}
     const b=box?box.getBoundingClientRect():{top:0,bottom:innerHeight};
     return {top:r.top,bottom:r.bottom,box_top:b.top,box_bottom:b.bottom,vh:innerHeight,up:dd.classList.contains('resp-dd--up')}}""")
   report['measure'][T+'_dd_view']=dv
   ck(T+'_dd_fully_visible',dv and dv['top']>=max(dv['box_top'],0)-1 and dv['bottom']<=min(dv['box_bottom'],dv['vh'])+1,dv)
   await shot(pg,'resp_card_dd_'+T)
   await pg.keyboard.press('Enter');await pg.wait_for_timeout(300)
   v=await pg.evaluate("()=>document.getElementById('task_curator').value")
   ck(T+'_card_value',v==CA0+', '+UNK2+', '+TBN,v)
   # повторные перезаполнения карточки (до 900 мс после открытия) не стирают выбор и набранный поиск
   await pg.click('#taskRespPick input');await pg.keyboard.type('RS Ив');await pg.wait_for_timeout(1200)
   kp=await pg.evaluate("()=>({q:document.querySelector('#taskRespPick input').value,v:document.getElementById('task_curator').value})")
   ck(T+'_card_value_kept',kp['q']=='RS Ив' and kp['v']==CA0+', '+UNK2+', '+TBN,kp)
   await pg.fill('#taskRespPick input','')
   await pg.evaluate("()=>document.getElementById('task_curator').value='RS Никто Х.'")
   v2=await pg.evaluate("()=>document.getElementById('task_curator').value");report['measure'][T+'_set_unknown']=v2
   await pg.evaluate("()=>document.getElementById('task_curator').value=%s"%json.dumps(CA0+', '+UNK2+', '+TBN))
   o=await pg.evaluate(OVL,'#taskRespPick');ck(T+'_picker_no_ovf',o and not o['hovf'],o)
   await shot(pg,'resp_card_'+T,'#taskCuratorCompletedRow')
   await pg.close()
  await b.close()
try:asyncio.run(main())
except Exception as e:
 import traceback;report['checks']['stand_completed']={'ok':False,'info':traceback.format_exc()[-1500:]};print('STAND ERROR',e,flush=True)
finally:
 srv.shutdown()
 report['js_errors_ok']=not report['errors'] and not [m for m in report['console_errors'] if '409' not in m]
 (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=1))
 fails=[k for k,v in report['checks'].items() if not v['ok']]
 print('CHECKS',len(report['checks']),'FAIL',fails,'JS',report['errors'][:3],report['console_errors'][:3],flush=True)
 sys.exit(1 if fails or not report['js_errors_ok'] else 0)
