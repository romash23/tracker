"""Направление кармана чекбоксами в справочнике карманов: флажки 🏢/👥 в строке, одно поле «Новый карман» с флажками,
подтверждение для обоих направлений, запрет снять направление с проверками года. Live app, disposable source DB. noshot supported."""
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
K,R='корпоративная','розничная'
SEED=[('PD общий',K),('PD общий',R),('PD корп',K),('PD занятый',K),('PD розн',R)]
def seed():
 db.exec("DELETE FROM pockets WHERE name LIKE 'PD %'");db.exec("DELETE FROM task_departments WHERE task_id LIKE 'pd_t%'");db.exec("DELETE FROM tasks WHERE id LIKE 'pd_t%'")
 for nm,dr in SEED:db.exec('INSERT INTO pockets(name,direction,year,is_active) VALUES (?,?,?,1)',(nm,dr,Y))
 bank=db.query('SELECT * FROM departments ORDER BY id LIMIT 1')[0]['id']
 db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,start_date,deadline,pocket,lead_department,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)',
         ('pd_t1','PD проверка с карманом','active','audit',K,DAY,(TODAY+timedelta(days=60)).isoformat(),'PD занятый',bank,DAY))
 db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,100)',('pd_t1',bank))
from auth import hash_kody
db.user_create('pd_sa',hash_kody('test-only'),'superadmin','PD Super','')
@app.route('/__test_login')
def login():
 from flask import session,request
 session['uid']=db.query_one('SELECT id FROM users WHERE username=?',(request.args.get('u','pd_sa'),))['id'];return 'ok'
from werkzeug.serving import make_server
srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start();BASE='http://127.0.0.1:'+str(srv.server_port)
from playwright.async_api import async_playwright
report={'checks':{},'screenshots':[],'errors':[],'console_errors':[],'measure':{},'source_sha256':sha}
def ck(k,ok,info=None):
 report['checks'][k]={'ok':bool(ok),'info':info}
 if not ok:print('FAIL',k,str(info)[:400],flush=True)
async def ready(pg):
 await pg.wait_for_load_state('networkidle');await pg.evaluate('document.fonts.ready');await pg.wait_for_timeout(250)
async def shot(pg,name):
 if 'noshot' in sys.argv:return
 await ready(pg);p=OUT/(name+'.png');await pg.screenshot(path=str(p));report['screenshots'].append(str(p.relative_to(W)))
ROW="""(a)=>{const rows=[...document.querySelectorAll('#pkEd .pk-edrow')].filter(r=>r.getAttribute('data-dir')===a[0]&&r.querySelector('[data-edname]').value===a[1]);
 return rows.map(r=>{const q=d=>r.querySelector('[data-edd="'+d+'"]');const b=r.getBoundingClientRect();
  return {cls:r.className,k:q('корпоративная')&&{on:q('корпоративная').checked,dis:q('корпоративная').disabled},r:q('розничная')&&{on:q('розничная').checked,dis:q('розничная').disabled},
   h:Math.round(b.height),ovf:r.scrollWidth>r.clientWidth+1}})}"""
async def row(pg,dr,nm):return await pg.evaluate(ROW,[dr,nm])
def sel(dr,nm,d):return '#pkEd .pk-edrow[data-dir="%s"]:has(input[data-edname][value="%s"]) [data-edd="%s"]'%(dr,nm,d)
def dbset():return sorted((r['name'],r['direction']) for r in db.query("SELECT name,direction FROM pockets WHERE year=? AND name LIKE 'PD %'",(Y,)))
DIMCLIP="""()=>{const e=document.querySelector('#pkEd');const r=e.getBoundingClientRect();return {x:Math.round(r.x+8),y:Math.round(r.y+8),width:160,height:24}}"""
async def lum(pg,clip):
 from PIL import Image
 im=Image.open(io.BytesIO(await pg.screenshot(clip=clip))).convert('L');px=list(im.getdata());return sum(px)/len(px)
async def main():
 async with async_playwright() as p:
  b=await p.chromium.launch(args=['--no-sandbox'])
  for theme in ('classic_light','new_dark'):
   seed();T=theme
   pg=await b.new_page(viewport={'width':1440,'height':900})
   pg.on('pageerror',lambda e:report['errors'].append(str(e)))
   pg.on('console',lambda m:m.type=='error' and report['console_errors'].append(m.text))
   skin,th=theme.split('_')
   await pg.add_init_script("try{localStorage.setItem('reestr_ui_skin',%s);localStorage.setItem('reestr_tracker_theme',%s);localStorage.removeItem('pk.dir')}catch(e){}"%(json.dumps(skin),json.dumps(th)))
   await pg.goto(BASE+'/__test_login?u=pd_sa');await pg.goto(BASE+'/',wait_until='networkidle')
   cur=await pg.evaluate("()=>({light:document.body.classList.contains('trk-theme-light'),cls:document.body.className})")
   ck(T+'_theme_applied',(th=='light')==cur['light'],cur)
   await pg.evaluate("()=>{window.__msgs=[];const o=window.trkNotify;window.trkNotify=function(m,t){window.__msgs.push([m,t]);if(o)o(m,t)}}")
   await pg.evaluate('window.trkOpenPockets({})');await pg.wait_for_selector('#pkOverlay .pk-head [data-act]')
   await pg.click('#pkHead [data-act="edopen"]');await pg.wait_for_selector('#pkEd .pk-edrow');await ready(pg)
   ck(T+'_no_copy_btn',await pg.locator('#pkEd [data-act="edcopy"]').count()==0)
   ck(T+'_one_new_field',await pg.locator('#pkEd [data-edadd]').count()==1 and await pg.locator('#pkEd [data-edadd="new"]').count()==1)
   ck(T+'_new_field_dirs',await pg.locator('#pkEd [data-ednew]').count()==2)
   r=await row(pg,K,'PD общий');ck(T+'_shared_both_on',len(r)==1 and r[0]['k']['on'] and r[0]['r']['on'],r)
   r=await row(pg,K,'PD корп');ck(T+'_corp_only',len(r)==1 and r[0]['k']['on'] and not r[0]['r']['on'],r)
   r=await row(pg,K,'PD занятый');ck(T+'_used_locked',len(r)==1 and r[0]['k']['on'] and r[0]['k']['dis'] and not r[0]['r']['dis'],r)
   allr=await pg.evaluate("()=>[...document.querySelectorAll('#pkEd .pk-edrow')].map(r=>({h:Math.round(r.getBoundingClientRect().height),ovf:r.scrollWidth>r.clientWidth+1}))")
   report['measure'][T+'_rows']=allr;ck(T+'_rows_one_line',all(x['h']<=40 and not x['ovf'] for x in allr),allr[:6])
   # отметить второе направление -> подтверждение
   clip=await pg.evaluate(DIMCLIP);await ready(pg);l0=await lum(pg,clip)
   xs=await pg.evaluate("()=>{const o={};document.querySelectorAll('#pkEd .pk-edrow').forEach(r=>{const d=r.getAttribute('data-dir'),c=r.querySelector('[data-edd]');if(c)(o[d]=o[d]||[]).push(Math.round(c.getBoundingClientRect().x*10)/10)});return o}")
   report['measure'][T+'_cb_x0']=xs
   await pg.click(sel(K,'PD корп',R));await pg.wait_for_selector('.pk-ask .trk-dir-box')
   await pg.wait_for_timeout(250);bx=await pg.evaluate("()=>{const b=document.querySelector('.pk-ask .trk-dir-box').getBoundingClientRect();return [b.x,b.y,b.right,b.bottom]}")
   ck(T+'_dim_clip_outside_box',clip['x']+clip['width']<bx[0] or clip['y']+clip['height']<bx[1],[clip,bx])
   l1=await lum(pg,clip);bg=await pg.evaluate("()=>getComputedStyle(document.querySelector('.pk-ask')).backgroundColor")
   report['measure'][T+'_dim']={'before':round(l0,1),'after':round(l1,1),'bg':bg}
   ck(T+'_dim_under_confirm',l0>0 and l1/l0<=0.7,report['measure'][T+'_dim'])
   m=await pg.locator('.pk-ask .trk-dir-msg').inner_text();ck(T+'_confirm_text','обоих направлений' in m and 'PD корп' in m,m)
   top=await pg.evaluate("()=>{const b=document.querySelector('.pk-ask .trk-dir-box').getBoundingClientRect();const e=document.elementFromPoint(b.x+b.width/2,b.y+b.height/2);return !!(e&&e.closest('.pk-ask'))}")
   ck(T+'_confirm_on_top',top)
   await shot(pg,'pkdir_confirm_'+T)
   await pg.click('.pk-ask [data-v="0"]');await pg.wait_for_timeout(150)
   r=await row(pg,R,'PD корп');ck(T+'_cancel_no_add',r==[],r)
   r=await row(pg,K,'PD корп');ck(T+'_cancel_unchecked',r and not r[0]['r']['on'],r)
   await pg.click(sel(K,'PD корп',R));await pg.wait_for_selector('.pk-ask');await pg.click('.pk-ask [data-v="1"]');await pg.wait_for_timeout(150)
   r=await row(pg,R,'PD корп');ck(T+'_added_other',len(r)==1 and 'pk-new' in r[0]['cls'] and r[0]['k']['on'] and r[0]['r']['on'],r)
   r=await row(pg,K,'PD корп');ck(T+'_source_both_on',r and r[0]['r']['on'] and 'pk-shared' in r[0]['cls'],r)
   # снять другое направление у общего
   await pg.click(sel(K,'PD общий',R));await pg.wait_for_timeout(150)
   r=await row(pg,R,'PD общий');ck(T+'_uncheck_other_del',len(r)==1 and 'pk-del' in r[0]['cls'],r)
   r=await row(pg,K,'PD общий');ck(T+'_uncheck_other_state',r and not r[0]['r']['on'],r)
   # снять своё направление у кармана без проверок
   await pg.click(sel(R,'PD розн',R));await pg.wait_for_timeout(150)
   r=await row(pg,R,'PD розн');ck(T+'_uncheck_own_del',len(r)==1 and 'pk-del' in r[0]['cls'],r)
   # новый карман: без направления -> ошибка
   inp='#pkEd [data-edadd="new"]'
   await pg.fill(inp,'PD без направления')
   for d in (K,R):
    if await pg.locator('#pkEd [data-ednew="%s"]'%d).is_checked():await pg.uncheck('#pkEd [data-ednew="%s"]'%d)
   await pg.click('#pkEd [data-act="edaddnew"]');await pg.wait_for_timeout(150)
   ms=await pg.evaluate("()=>{const e=document.querySelector('#pkEd .pk-edmsg');return e?[[e.textContent,e.classList.contains('pk-err')?'error':'ok']]:[]}");ck(T+'_new_needs_dir',any('Отметьте направление' in x[0] for x in ms),ms[-2:])
   ck(T+'_new_nodir_not_added',await pg.evaluate("()=>[...document.querySelectorAll('#pkEd [data-edname]')].some(i=>i.value==='PD без направления')")==False)
   # новый в оба
   await pg.fill(inp,'PD новый');await pg.check('#pkEd [data-ednew="%s"]'%K);await pg.check('#pkEd [data-ednew="%s"]'%R)
   await pg.press(inp,'Enter');await pg.wait_for_selector('.pk-ask');await pg.click('.pk-ask [data-v="1"]');await pg.wait_for_timeout(150)
   ck(T+'_new_both',len(await row(pg,K,'PD новый'))==1 and len(await row(pg,R,'PD новый'))==1)
   ck(T+'_new_field_cleared',await pg.input_value(inp)=='')
   # новый только розничный, флажки запомнились -> снять корп
   await pg.uncheck('#pkEd [data-ednew="%s"]'%K);await pg.fill(inp,'PD только розн');await pg.press(inp,'Enter');await pg.wait_for_timeout(150)
   ck(T+'_new_retail_only',await pg.locator('.pk-ask').count()==0 and len(await row(pg,R,'PD только розн'))==1 and await row(pg,K,'PD только розн')==[])
   # повтор
   await pg.fill(inp,'pd новый');await pg.press(inp,'Enter');await pg.wait_for_timeout(150)
   ms=await pg.evaluate("()=>{const e=document.querySelector('#pkEd .pk-edmsg');return e?[[e.textContent,e.classList.contains('pk-err')?'error':'ok']]:[]}");ck(T+'_dup_rejected',any('уже есть' in x[0] for x in ms) and len(await row(pg,R,'PD новый'))==1,ms[-2:])
   tz=await pg.evaluate("()=>{const m=document.querySelector('#pkEd .pk-edmsg'),bx=document.querySelector('.pk-box');if(!m||!bx)return null;const a=m.getBoundingClientRect(),b=bx.getBoundingClientRect(),e=document.elementFromPoint(a.x+a.width/2,a.y+a.height/2),n=document.getElementById('trackerNotif');return {in_box:a.x>=b.x&&a.right<=b.right&&a.y>=b.y&&a.bottom<=b.bottom,top:!!(e&&e.closest('.pk-edmsg')),err:m.classList.contains('pk-err'),popup:!!(n&&n.classList.contains('show')),r:[a.x,a.y,a.width,a.height],box:[b.x,b.y,b.width,b.height]}}")
   ck(T+'_msg_inside_editor',bool(tz and tz['in_box'] and tz['top'] and tz['err'] and not tz['popup']),tz);report['measure'][T+'_msg']=tz
   xs=await pg.evaluate("()=>{const o={};document.querySelectorAll('#pkEd .pk-edrow').forEach(r=>{const d=r.getAttribute('data-dir'),c=r.querySelector('[data-edd]');if(c)(o[d]=o[d]||[]).push([r.classList.contains('pk-del'),Math.round(c.getBoundingClientRect().x*10)/10])});return o}")
   report['measure'][T+'_cb_x']=xs
   ck(T+'_rows_aligned',all(max(v[1] for v in a)-min(v[1] for v in a)<=1 for a in xs.values()),xs)
   await pg.fill(inp,'')
   await pg.locator('#pkEd .pk-edadd-one').scroll_into_view_if_needed();await shot(pg,'pkdir_editor_'+T)
   if 'noshot' not in sys.argv:
    pth=OUT/('pkdir_newfield_'+T+'.png');await pg.locator('#pkEd .pk-edadd-one').screenshot(path=str(pth));report['screenshots'].append(str(pth.relative_to(W)))
    await pg.locator('#pkEd .pk-edrow').first.scroll_into_view_if_needed()
    pth=OUT/('pkdir_cols_'+T+'.png');await pg.locator('#pkEd .pk-ed').screenshot(path=str(pth));report['screenshots'].append(str(pth.relative_to(W)))
   # ошибка «уже есть» — строка внутри окна над кнопками (висит до ×); не должна закрывать поля и кнопки окна
   report['measure'][T+'_notif_over_save']=await pg.evaluate("()=>{const m=document.querySelector('#pkEd .pk-edmsg');if(!m)return null;const a=m.getBoundingClientRect();const hit=[];document.querySelectorAll('#pkEd button,#pkEd input,#pkEd select,#pkEd label').forEach(e=>{if(e.closest('.pk-edmsg'))return;const b=e.getBoundingClientRect();if(!b.width||!b.height)return;if(!(a.right<=b.x||b.right<=a.x||a.bottom<=b.y||b.bottom<=a.y))hit.push((e.getAttribute('data-act')||e.tagName)+':'+Math.round(b.x)+','+Math.round(b.y))});const s=document.querySelector('#pkEd [data-act=\"edsave\"]').getBoundingClientRect();return {n:[a.x,a.y,a.width,a.height],save:[s.x,s.y],hit:hit,overlap:hit.length>0}}")
   report['measure'][T+'_add_above_bar']=await pg.evaluate("()=>{const a=document.querySelector('#pkEd .pk-edadd').getBoundingClientRect(),b=document.querySelector('#pkEd .pk-edbar').getBoundingClientRect();return {add_bottom:a.bottom,bar_top:b.top,ok:a.bottom<=b.top+0.5}}")
   ck(T+'_add_row_visible_with_msg',report['measure'][T+'_add_above_bar']['ok'],report['measure'][T+'_add_above_bar'])
   ck(T+'_notif_not_over_controls',not (report['measure'][T+'_notif_over_save'] or {}).get('overlap',True),report['measure'][T+'_notif_over_save'])
   await pg.screenshot(path=str(OUT/('pkdir_notif_'+T+'.png')))
   await pg.click('#pkEd .pk-edmsg [data-act="edmsgx"]');await pg.wait_for_timeout(200)
   ck(T+'_notif_closable',await pg.locator('#pkEd .pk-edmsg').count()==0)
   async with pg.expect_response(lambda x:'/api/plugins/pockets/bulk' in x.url) as rs:
    await pg.click('#pkEd [data-act="edsave"]')
   resp=await rs.value;ck(T+'_save_http',resp.status==200,await resp.text())
   want=sorted([('PD общий',K),('PD корп',K),('PD корп',R),('PD занятый',K),('PD новый',K),('PD новый',R),('PD только розн',R)])
   got=dbset();ck(T+'_db_after_save',got==want,got)
   ck(T+'_task_pocket_kept',db.query_one("SELECT pocket FROM tasks WHERE id='pd_t1'")['pocket']=='PD занятый')
   await pg.close()
  await b.close()
try:asyncio.run(main())
except Exception:
 import traceback
 report['exception']=traceback.format_exc();print(report['exception'],flush=True)
finally:
 srv.shutdown();ck('source_unchanged',hashlib.sha256(SOURCE.read_bytes()).hexdigest()==sha)
 ck('no_js_errors',not report['errors'],report['errors']);ck('no_console_errors',not report['console_errors'],report['console_errors'])
 (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=1,default=str));shutil.rmtree(C,ignore_errors=True)
 bad=[k for k,v in report['checks'].items() if not v['ok']];print('CHECKS',len(report['checks']),'FAIL',bad,flush=True)
 if bad or report.get('exception'):raise SystemExit(1)
