"""Real browser regression for «Согласовать все» and the superadmin pending badge.
Run with TRACKER_WORKSPACE and PYTHONPATH=output/pylib. Desktop only (1440), classic/new x light/dark.
Only the disposable live_app copy is mutated; all API calls use authenticated browser contexts.
"""
import os,sys,json,re,shutil,sqlite3,secrets,hashlib,threading,asyncio,traceback,time,math
from pathlib import Path
os.environ['OPENBLAS_NUM_THREADS']='1'
CORE=Path(__file__).resolve().parents[1]
W=Path(os.environ.get('TRACKER_WORKSPACE',str(CORE.parents[2]))).resolve()
OUT=W/'output/rating_bulk/ui';OUT.mkdir(parents=True,exist_ok=True)
C=OUT/'live_app';source=W/'output/task_tracker.db'
report={'checks':{},'errors':[],'screenshots':[],'cases':{},'status':'RUNNING'}
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def source_files():
 return {str(p.relative_to(CORE)):sha(p) for p in CORE.rglob('*') if p.is_file() and not any(x in p.parts for x in ('tests','__pycache__','.git')) and p.suffix not in ('.db','.pyc') and not any(x in p.name.lower() for x in ('secret','.env','config.json')) and '.db-' not in p.name}
initial=sha(source);before=source_files();report['source_db_sha256_before']=initial
srv=None

def ck(name,ok,info=None):
 report['checks'][name]={'ok':bool(ok),'info':info}
 if not ok: raise AssertionError((name,info))
def setup():
 global app,db,BASE,users,password,srv
 if C.exists():shutil.rmtree(C)
 shutil.copytree(CORE,C,ignore=shutil.ignore_patterns('tests','__pycache__','*.db','*.db-*','*.sqlite*','*secret*','.env*','config.json','.plugins_state.json'))
 with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(C/'test.db') as dst:src.backup(dst)
 (C/'config.json').write_text(json.dumps({'db_path':str(C/'test.db'),'secret_key':secrets.token_urlsafe(32)}))
 # Use the actual plugin loader and actual plugin module, not mocked routes.
 sys.path[:0]=[str(C),str(W/'output/pylib')];os.chdir(C)
 import app as backend
 app=backend.create_app();db=app.config['DB']
 ck('real_rating_plugin_loaded',any(p.get('name')=='rating' for p in app.config.get('LOADED_PLUGINS',[])))
 from auth import hash_kody,effective_permissions
 password=secrets.token_urlsafe(20);users={}
 for role in ('admin','superadmin','user','guest'):
  name='approval_browser_'+role
  u=db.user_get_by_name(name)
  uid=u['id'] if u else db.user_create(name,hash_kody(password) if role!='guest' else '',role,'Browser '+role,'')
  db.user_update(uid,role,'Browser '+role,'',1,hash_kody(password) if role!='guest' else '')
  users[role]=db.user_get(uid)
 perms=effective_permissions(db,users['admin'])
 db.user_permissions_set(users['user']['id'],{k:v for k,v in perms.items() if k!='action.rating.approve'})
 # Deterministic disposable schema/data. Never modify source database.
 tables=[x['name'] for x in db.query("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'rating_%'")]
 for name in tables:
  if name!='rating_state':db.exec('DELETE FROM "'+name+'"')
 db.exec("UPDATE rating_state SET version=1,projects_total=0 WHERE id=1")
 for i,b in enumerate(['ББ','МБ']):
  db.exec('INSERT INTO rating_scores(row_pos,bank,quarter_pos,value) VALUES (?,?,0,0)',(i,b))
  db.exec('INSERT INTO rating_staff(quarter,bank,value) VALUES (?,?,4)',('Зима 2027',b))
 db.exec('INSERT INTO rating_quarters(pos,name) VALUES (0,?)',('Зима 2027',))
 for i,name in enumerate(['Название проекта','Квартал','ББ','МБ','Вид проекта']):db.exec('INSERT INTO rating_project_columns(pos,name) VALUES (?,?)',(i,name))
 db.exec("UPDATE tasks SET map_points_json='{}',map_scores_json='{}'")
 from werkzeug.serving import make_server
 srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start()
 BASE='http://127.0.0.1:'+str(srv.server_port)

async def api(pg,path,body=None):
 return await pg.evaluate("""async ({path,body})=>{if(body!==null){try{return await window.trkApiJson(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})}catch(e){return {success:false,error:String(e)}}}let r=await fetch(path,{cache:'no-store'});let j=await r.json();j.__http=r.status;return j}""",{'path':'/api/plugins/rating/'+path,'body':body})
async def data(pg):return await api(pg,'data')
async def fresh(pg):
 await pg.reload(wait_until='domcontentloaded');await pg.wait_for_function('typeof window.trkApiJson === "function"');await open_rating(pg)
async def open_rating(pg):
 loc=pg.locator('.tracker-tab[data-tab="rating"]')
 if await loc.count():await loc.first.click()
 else:await pg.locator('[data-tab="rating"]').first.click()
 await pg.wait_for_selector('#panel-rating',state='visible')
 await pg.wait_for_timeout(450)
async def snap(pg,name):
 await pg.wait_for_function("!document.querySelector('#globalLoader.active')")
 await pg.evaluate('document.fonts.ready');p=OUT/(name+'.png');await pg.screenshot(path=str(p),full_page=False);report['screenshots'].append(str(p.relative_to(W)))
async def login(browser,role,skin='classic',theme='light',width=1440,open_tab=True):
 ctx=await browser.new_context(viewport={'width':width,'height':980},is_mobile=width<600,has_touch=width<600)
 await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+')')
 pg=await ctx.new_page();pg.set_default_timeout(9000);pg._rating_requests=[]
 pg.on('request',lambda r:pg._rating_requests.append(r.url) if '/api/plugins/rating/' in r.url else None)
 pg.on('pageerror',lambda e:report.setdefault('js_errors',[]).append(str(e)))
 pg.on('console',lambda m: report.setdefault('console_errors',[]).append(m.text) if m.type=='error' else None)
 await pg.goto(BASE+'/login',wait_until='domcontentloaded')
 await pg.locator('select[name=username]').select_option(users[role]['username'])
 if role!='guest':await pg.locator('#loginPwd').fill(password)
 else:ck('guest_passwordless',not await pg.locator('#loginPwd').is_visible())
 await pg.locator('.login-btn').click();await pg.wait_for_function('window.__trkState && window.__trkState.currentUser')
 if open_tab:await open_rating(pg)
 return ctx,pg
async def click_decision(pg,aid,decision):
 await fresh(pg);await pg.locator('#rpAprCount').click()
 await pg.locator('[data-apr-'+('ok' if decision=='approve' else 'no')+'="'+str(aid)+'"]').last.click()
 if decision=='reject':
  ta=pg.locator('#rpAprReason')
  if not await ta.count():ta=pg.locator('textarea:visible').last
  await ta.fill('Browser regression: исправьте название')
  for selector in ['#rpAprRejectGo','#rpAprRejectConfirm','[data-apr-reject-go]']:
   if await pg.locator(selector).count():await pg.locator(selector).click();break
  else:await pg.get_by_role('button',name='Отклонить',exact=True).last.click()
 await pg.wait_for_timeout(500)

BADGE_JS="""()=>{const b=document.querySelector('.tracker-tab[data-tab="rating"] .rating-approval-badge');if(!b)return null;const r=b.getBoundingClientRect(),cs=getComputedStyle(b);return {text:b.textContent,title:b.title,hidden:b.hidden,w:r.width,h:r.height,bg:cs.backgroundColor,color:cs.color,display:cs.display}}"""
QUEUE_JS="""()=>new Promise(res=>{const d=document.querySelector('#rpAprModal .rp-apr-dlg'),h=d.querySelector('.rp-apr-head'),btn=d.querySelector('#rpAprAllTop');d.scrollTop=d.scrollHeight;requestAnimationFrame(()=>requestAnimationFrame(()=>{const dr=d.getBoundingClientRect(),hr=h.getBoundingClientRect(),br=btn.getBoundingClientRect();const hit=document.elementFromPoint(br.left+br.width/2,br.top+br.height/2);res({items:d.querySelectorAll('[data-apr-item]').length,scrollTop:Math.round(d.scrollTop),dlgTop:dr.top,dlgBottom:dr.bottom,dlgLeft:dr.left,dlgRight:dr.right,headTop:hr.top,btnTop:br.top,btnBottom:br.bottom,btnHit:!!hit&&btn.contains(hit),btn:btn.textContent,screen:innerWidth,scroll:d.scrollWidth,client:d.clientWidth})}))})"""
TOAST_JS="(t)=>{const n=document.getElementById('trackerNotif');return !!n&&n.classList.contains('show')&&(n.textContent||'').indexOf(t)>=0}"
def new_rows(prefix,n):
 return [{'0':'%s_%03d'%(prefix,i),'1':'Зима 2027','2':1+i%5,'3':i%3,'4':'Аудиторский'} for i in range(n)]
async def create(pg,prefix,n):
 d=await data(pg)
 return await api(pg,'edit/projects',{'version':d['version'],'cells':[],'new_rows':new_rows(prefix,n),'deleted_rows':[]})

async def main():
 from playwright.async_api import async_playwright
 async with async_playwright() as pw:
  browser=await pw.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
  ca,admin=await login(browser,'admin');cu,user=await login(browser,'user');cg,guest=await login(browser,'guest')
  res=await create(admin,'BULK_UI',215);ck('admin_real_post_215_records',res.get('success'),res)
  sa=await api(admin,'approvals/summary');ck('summary_admin_count_no_approve',sa.get('__http')==200 and sa.get('count')==215 and sa.get('can_approve') is False,sa)
  for role,pg in (('user',user),('guest',guest)):
   s=await api(pg,'approvals/summary');ck('summary_forbidden_'+role,s.get('__http')==403,s)
  g=await data(guest);ck('guest_nothing_before_approval',len(g['projects']['rows'])==0,len(g['projects']['rows']))
  await fresh(admin);await admin.locator('#rpAprCount').click();await admin.wait_for_selector('#rpAprModal .rp-apr-dlg')
  info=await admin.evaluate("()=>({items:document.querySelectorAll('#rpAprModal [data-apr-item]').length,ok:document.querySelectorAll('#rpAprModal [data-apr-ok]').length,no:document.querySelectorAll('#rpAprModal [data-apr-no]').length,all:document.querySelectorAll('[data-apr-all]').length,note:(document.querySelector('#rpAprModal .rp-apr-note')||{}).textContent||''})")
  ck('admin_queue_read_only',info['items']==215 and info['ok']==0 and info['no']==0 and info['all']==0 and 'супер-администратор' in info['note'],info)
  await snap(admin,'admin_queue_read_only');await admin.keyboard.press('Escape')
  # Superadmin start-up: badge + toast from the COUNT endpoint, rating tab not opened.
  cs,sp=await login(browser,'superadmin',open_tab=False)
  await sp.wait_for_function("()=>{const b=document.querySelector('.tracker-tab[data-tab=\"rating\"] .rating-approval-badge');return b&&!b.hidden&&b.textContent==='215'}",timeout=8000)
  badge=await sp.evaluate(BADGE_JS);ck('super_start_badge_215',badge and badge['text']=='215' and 'ждут согласования' in badge['title'] and badge['w']>=18 and badge['display']!='none',badge)
  ck('super_start_toast',await sp.wait_for_function(TOAST_JS,arg='На согласовании 215 записей',timeout=6000) is not None)
  data_calls=[u for u in sp._rating_requests if '/api/plugins/rating/data' in u]
  ck('badge_without_rating_data_request',not data_calls and any('/approvals/summary' in u for u in sp._rating_requests),sp._rating_requests)
  ck('rating_panel_not_open_at_start',not await sp.locator('#panel-rating').is_visible())
  await snap(sp,'super_start_badge_toast')
  await sp.reload(wait_until='domcontentloaded');await sp.wait_for_function('window.__trkState && window.__trkState.currentUser')
  await sp.wait_for_function("()=>{const b=document.querySelector('.tracker-tab[data-tab=\"rating\"] .rating-approval-badge');return b&&!b.hidden}",timeout=8000);await sp.wait_for_timeout(1200)
  ck('toast_once_per_session',not await sp.evaluate(TOAST_JS,'На согласовании'))
  await open_rating(sp)
  bar=await sp.locator('#rpAprAllBar').inner_text();ck('bar_approve_all_button',bar.strip()=='✓ Согласовать все (215)',bar)
  await snap(sp,'super_rating_bar')
  await sp.locator('#rpAprCount').click();await sp.wait_for_selector('#rpAprAllTop')
  m=await sp.evaluate(QUEUE_JS)
  ck('queue_215_sticky_approve_all',m['items']==215 and m['scrollTop']>1000 and abs(m['headTop']-m['dlgTop'])<=2 and m['btnTop']>=m['dlgTop'] and m['btnBottom']<=m['dlgBottom'] and m['btnHit'] and m['btn'].strip()=='✓ Согласовать все (215)',m)
  await snap(sp,'super_queue_215_scrolled')
  await sp.locator('#rpAprAllTop').click();await sp.wait_for_selector('#rpAprAllDlg')
  txt=await sp.locator('#rpAprAllDlg').inner_text();ck('confirm_dialog_summary','Новых записей: 215' in txt and 'Согласовать все (215)' in txt,txt)
  await snap(sp,'super_confirm_all')
  bs=await sp.evaluate("()=>{const g=getComputedStyle(document.querySelector('#rpAprAllGo')),c=getComputedStyle(document.querySelector('#rpAprAllDlg [data-apr-close]'));return {go:g.borderTopColor,cancel:c.borderTopColor,w:g.fontWeight}}")
  ck('confirm_primary_button_distinct',bs['go']!=bs['cancel'] and int(bs['w'])>=600,bs)
  await sp.locator('#rpAprAllDlg [data-apr-close]').click()
  s=await api(sp,'approvals/summary');ck('cancel_keeps_all_pending',s.get('count')==215,s)
  g=await data(guest);ck('cancel_publishes_nothing',len(g['projects']['rows'])==0)
  await sp.locator('#rpAprAllBar').click();await sp.wait_for_selector('#rpAprAllGo')
  t0=time.time()
  async with sp.expect_response(lambda r:'/api/plugins/rating/approvals/decide' in r.url and r.request.method=='POST',timeout=30000) as resp:
   await sp.locator('#rpAprAllGo').click()
  rr=await resp.value;rj=await rr.json();report['bulk_decide_ms']=round((time.time()-t0)*1000)
  ck('bulk_decide_215_ok',rr.status==200 and rj.get('success') and rj.get('count')==215 and len(rj.get('done') or [])==215,{k:rj.get(k) for k in ('success','count','error')})
  ck('bulk_success_toast',await sp.wait_for_function(TOAST_JS,arg='Согласовано записей: 215',timeout=8000) is not None)
  await sp.wait_for_function("()=>!document.querySelector('#rpAprAllBar')",timeout=10000)
  badge=await sp.evaluate(BADGE_JS);ck('badge_cleared_after_approve',badge is None or badge['hidden'] or badge['display']=='none',badge)
  await snap(sp,'super_after_approve_all')
  expected=float(sum(1+i%5 for i in range(215)))
  for role,pg in (('guest',guest),('user',user)):
   v=await data(pg);rows=v['projects']['rows'];bb=((v.get('points') or {}).get('зима 2027') or {}).get('banks',{}).get('ББ')
   ck(role+'_sees_all_215',len(rows)==215 and {r[0] for r in rows}>={'BULK_UI_000','BULK_UI_214'},len(rows))
   ck(role+'_rating_points_bb',bb is not None and abs(bb-expected)<1e-6,{'bb':bb,'expected':expected})
  await fresh(guest);await snap(guest,'guest_after_bulk')
  for role,pg in (('guest',guest),('user',user)):
   if role=='user':await fresh(pg)
   bar=await pg.evaluate("()=>{const b=document.getElementById('rpAprBar');if(!b)return null;const cs=getComputedStyle(b),r=b.getBoundingClientRect();return {hidden:b.hidden,display:cs.display,w:r.width,text:b.textContent.trim()}}")
   ck(role+'_no_approval_bar',bar is None or (bar['display']=='none' and bar['w']==0),bar)
  notes=db.query("SELECT message FROM notifications WHERE to_user_id=? AND kind='rating_approved'",(users['admin']['id'],))
  ck('author_single_aggregated_notice',len(notes)==1 and notes[0]['message'].startswith('Согласовано ваших записей: 215 (BULK_UI_000, BULK_UI_001, BULK_UI_002 и ещё 212)'),[n['message'][:90] for n in notes])
  audit=db.query("SELECT details_json FROM rating_approval_audit WHERE action='approve'")
  ck('one_audit_entry_with_all_ids',len(audit)==1 and len(json.loads(audit[0]['details_json'])['ids'])==215,len(audit))
  res=await create(admin,'MATRIX',3);ck('admin_real_post_3_records',res.get('success'),res)
  for skin in ('classic','new'):
   for theme in ('light','dark'):
    case=f'{skin}_{theme}_1440';ctx,pg=await login(browser,'superadmin',skin,theme,1440)
    try:
     await pg.wait_for_function("()=>{const b=document.querySelector('.tracker-tab[data-tab=\"rating\"] .rating-approval-badge');return b&&!b.hidden&&b.textContent==='3'}",timeout=8000)
     ck(case+'_bar',(await pg.locator('#rpAprAllBar').inner_text()).strip()=='✓ Согласовать все (3)')
     if theme=='dark':
      col=await pg.evaluate("()=>getComputedStyle(document.getElementById('rpAprCount')).color")
      rgb=[int(x)/255 for x in re.findall(r'\d+',col)[:3]];L=sum(w*((c/12.92) if c<=0.03928 else ((c+0.055)/1.055)**2.4) for w,c in zip((0.2126,0.7152,0.0722),rgb))
      ck(case+'_pending_chip_readable',L>0.35,{'color':col,'lum':round(L,3)})
     await snap(pg,case+'_bar')
     await pg.locator('#rpAprCount').click();await pg.wait_for_selector('#rpAprAllTop')
     q=await pg.evaluate(QUEUE_JS)
     ck(case+'_queue_contained',q['items']==3 and q['dlgLeft']>=0 and q['dlgRight']<=1441 and q['scroll']<=q['client']+1 and q['btnHit'],q)
     await snap(pg,case+'_queue')
     await pg.locator('#rpAprAllTop').click();await pg.wait_for_selector('#rpAprAllDlg');await snap(pg,case+'_confirm')
     report['cases'][case]={'ok':True}
    except Exception:report['cases'][case]={'ok':False,'trace':traceback.format_exc()};await snap(pg,case+'_error')
    await ctx.close()
  ck('all_matrix_cases',len(report['cases'])==4 and all(x['ok'] for x in report['cases'].values()),report['cases'])
  s=await api(admin,'approvals/summary');ck('matrix_left_pending_untouched',s.get('count')==3,s)
  ck('no_js_errors',not report.get('js_errors'),report.get('js_errors'))
  unexpected=[x for x in report.get('console_errors',[]) if '403' not in x]
  ck('no_unexpected_console_errors',not unexpected,unexpected)
  await browser.close()
try:
 setup();asyncio.run(main());report['status']='PASS'
except BaseException:
 report['status']='FAIL';report['errors'].append(traceback.format_exc());print(report['errors'][-1],flush=True)
finally:
 if srv:srv.shutdown()
 report['source_db_sha256_after']=sha(source);report['source_unchanged']=initial==sha(source)
 report['application_sources_unchanged']=before==source_files()
 report['checks']['source_integrity']={'ok':report['source_unchanged'] and report['application_sources_unchanged']}
 if not report['checks']['source_integrity']['ok']:report['status']='FAIL'
 (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
 print('RESULT',report['status'],'CHECKS',len(report['checks']),'SCREENSHOTS',len(report['screenshots']),flush=True)
sys.exit(0 if report['status']=='PASS' else 1)
