"""Real browser regression for the direction filter of «Рейтинг и загрузка ТБ» (v1.21).
Rule: «К» = 100 % corporate, «Р» = 100 % retail, empty / «-» / «К/Р» / anything else = 50 % of the points in each
direction; in the table such a row is shown (a whole project) in both directions. Desktop 1440 only.
Uses the real project rows of TRACKER_TEST_SOURCE_DB in a disposable live_app copy; the source DB is never written.
RATING_OVERRIDE=<path to rating.py> runs the same checks against another plugin version (negative control).
Run with TRACKER_WORKSPACE and PYTHONPATH=output/pylib.
"""
import os,sys,json,re,shutil,sqlite3,secrets,hashlib,threading,asyncio,traceback,math
from pathlib import Path
os.environ['OPENBLAS_NUM_THREADS']='1'
CORE=Path(__file__).resolve().parents[1]
W=Path(os.environ.get('TRACKER_WORKSPACE',str(CORE.parents[2]))).resolve()
OUT=Path(os.environ.get('TRACKER_TEST_OUTPUT_DIR') or W/'output/rating_direction/ui');OUT.mkdir(parents=True,exist_ok=True)
C=OUT/'live_app';source=Path(os.environ.get('TRACKER_TEST_SOURCE_DB') or W/'output/task_tracker.db')
OVERRIDE=os.environ.get('RATING_OVERRIDE')
report={'checks':{},'errors':[],'screenshots':[],'override':OVERRIDE or '','status':'RUNNING'}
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
 if OVERRIDE:shutil.copy(OVERRIDE,C/'plugins/rating.py')
 with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(C/'test.db') as dst:src.backup(dst)
 (C/'config.json').write_text(json.dumps({'db_path':str(C/'test.db'),'secret_key':secrets.token_urlsafe(32)}))
 sys.path[:0]=[str(C),str(W/'output/pylib')];os.chdir(C)
 import app as backend
 app=backend.create_app();db=app.config['DB']
 ck('real_rating_plugin_loaded',any(p.get('name')=='rating' for p in app.config.get('LOADED_PLUGINS',[])))
 from auth import hash_kody,effective_permissions
 password=secrets.token_urlsafe(20);users={}
 for role in ('admin','superadmin','user','guest'):
  name='direction_browser_'+role
  u=db.user_get_by_name(name)
  uid=u['id'] if u else db.user_create(name,hash_kody(password) if role!='guest' else '',role,'Browser '+role,'')
  db.user_update(uid,role,'Browser '+role,'',1,hash_kody(password) if role!='guest' else '')
  users[role]=db.user_get(uid)
 perms=effective_permissions(db,users['admin'])
 db.user_permissions_set(users['user']['id'],{k:v for k,v in perms.items() if k!='action.rating.approve'})
 from werkzeug.serving import make_server
 srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start()
 BASE='http://127.0.0.1:'+str(srv.server_port)

# ---- independent oracle (does not import the plugin) ----
def norm(s):return re.sub(r'\s+',' ',str(s)).strip().lower()
def num(v):
 if isinstance(v,bool) or v is None:return None
 if isinstance(v,(int,float)):return float(v) if math.isfinite(v) else None
 s=str(v).replace('\u00a0','').replace('\u202f','').replace(' ','').replace(',','.')
 try:x=float(s)
 except ValueError:return None
 return x if math.isfinite(x) else None
def share(v,d):
 s=re.sub(r'\s+',' ',v).strip().upper() if isinstance(v,str) else ''
 own={'corp':'К','retail':'Р'}[d]
 return 1.0 if s==own else (0.0 if s in ('К','Р') else 0.5)
def cols_of(D):
 cols=[norm(c) for c in D['projects']['columns']]
 return cols,cols.index('квартал'),(cols.index('направление') if 'направление' in cols else None)
def oracle(D,d):
 cols,qc,dc=cols_of(D);banks=D['banks'];bc={b:cols.index(norm(b)) for b in banks if norm(b) in cols};sums={}
 for r in D['projects']['rows']:
  q=r[qc] if qc<len(r) else None
  if q is None or not str(q).strip():continue
  e=sums.setdefault(norm(q),{b:0.0 for b in bc});sh=share(r[dc] if dc is not None and dc<len(r) else None,d)
  for b,j in bc.items():
   x=num(r[j]) if j<len(r) else None
   if x is not None:e[b]+=x*sh
 out={}
 for row in D['rows']:
  b=row['bank'];vals=[]
  for qi,q in enumerate(D['quarters']):
   stf={k:v for k,v in ((D.get('staff') or {}).get(q) or {}).items() if k in banks and isinstance(v,(int,float)) and not isinstance(v,bool)}
   mx=max(stf.values()) if stf else 0;stored=row['values'][qi] if qi<len(row['values']) else None
   if norm(q) not in sums:vals.append(stored*0.5 if isinstance(stored,(int,float)) else stored)
   elif mx>0 and b in stf:vals.append(sums[norm(q)].get(b,0.0)/math.exp(stf[b]/mx))
   else:vals.append(None if stored is None else 0.0)
  out[b]=vals
 return out
def table_expect(D,d):
 cols,qc,dc=cols_of(D);opp={'corp':'Р','retail':'К'}[d]
 return sum(1 for r in D['projects']['rows'] if not (dc is not None and dc<len(r) and isinstance(r[dc],str) and re.sub(r'\s+',' ',r[dc]).strip().upper()==opp))
def same(a,b):return (a is None and b is None) or (a is not None and b is not None and abs(a-b)<1e-6)
def dir_map(D):return {r['bank']:r['values'] for r in (D.get('dir_rows') or [])}
def check_api(tag,Dall,Dc,Dr):
 ck(tag+'_all_has_no_dir_rows',not Dall.get('dir_rows'),Dall.get('direction'))
 ck(tag+'_dir_rows_present',isinstance(Dc.get('dir_rows'),list) and isinstance(Dr.get('dir_rows'),list) and Dc.get('direction')=='corp' and Dr.get('direction')=='retail',{'corp':Dc.get('direction'),'retail':Dr.get('direction')})
 ck(tag+'_total_rows_unchanged',Dc['rows']==Dall['rows']==Dr['rows'])
 cm,rm=dir_map(Dc),dir_map(Dr);bad=[]
 for row in Dall['rows']:
  for qi,t in enumerate(row['values']):
   c,r=cm[row['bank']][qi],rm[row['bank']][qi]
   if not ((t is None and c is None and r is None) or (t is not None and c is not None and r is not None and abs(c+r-t)<1e-6)):bad.append((row['bank'],Dall['quarters'][qi],t,c,r))
 ck(tag+'_corp_plus_retail_equals_total',not bad,bad[:5])
 for d,Dd in (('corp',Dc),('retail',Dr)):
  exp=oracle(Dall,d);got=dir_map(Dd)
  bad=[(b,Dall['quarters'][qi],exp[b][qi],got[b][qi]) for b in exp for qi in range(len(Dall['quarters'])) if not same(exp[b][qi],got[b][qi])]
  ck(tag+'_'+d+'_matches_independent_formula',not bad,bad[:5])
 return {'corp':table_expect(Dall,'corp'),'retail':table_expect(Dall,'retail'),'all':len(Dall['projects']['rows'])}

async def api(pg,path,body=None):
 return await pg.evaluate("""async ({path,body})=>{if(body!==null){try{return await window.trkApiJson(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})}catch(e){return {success:false,error:String(e)}}}let r=await fetch(path,{cache:'no-store'});let j=await r.json();j.__http=r.status;return j}""",{'path':'/api/plugins/rating/'+path,'body':body})
async def open_rating(pg):
 loc=pg.locator('.tracker-tab[data-tab="rating"]')
 if await loc.count():await loc.first.click()
 else:await pg.locator('[data-tab="rating"]').first.click()
 await pg.wait_for_selector('#panel-rating',state='visible')
 await pg.wait_for_selector('#ratingProjectsScroll tbody tr',timeout=20000)
 await pg.wait_for_timeout(450)
async def snap(pg,name):
 await pg.wait_for_function("!document.querySelector('#globalLoader.active')")
 await pg.evaluate('document.fonts.ready');p=OUT/(name+'.png');await pg.screenshot(path=str(p),full_page=False);report['screenshots'].append(str(p.relative_to(W)))
async def login(browser,role,skin='classic',theme='light',open_tab=True):
 ctx=await browser.new_context(viewport={'width':1440,'height':980})
 await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+')')
 pg=await ctx.new_page();pg.set_default_timeout(15000)
 pg.on('pageerror',lambda e:report.setdefault('js_errors',[]).append(str(e)))
 pg.on('console',lambda m: report.setdefault('console_errors',[]).append(m.text) if m.type=='error' else None)
 await pg.goto(BASE+'/login',wait_until='domcontentloaded')
 await pg.locator('select[name=username]').select_option(users[role]['username'])
 if role!='guest':await pg.locator('#loginPwd').fill(password)
 await pg.locator('.login-btn').click();await pg.wait_for_function('window.__trkState && window.__trkState.currentUser')
 if open_tab:await open_rating(pg)
 return ctx,pg
async def set_dir(pg,d):
 async with pg.expect_response(lambda r:'/api/plugins/rating/data' in r.url and ('direction='+d) in r.url,timeout=20000):
  await pg.locator('#ratingDirSwitch [data-dir="%s"]'%d).click()
 await pg.wait_for_timeout(500)
TABLE_JS="()=>{const tb=document.querySelector('#ratingProjectsScroll tbody');if(!tb)return -1;return [...tb.rows].filter(r=>!r.querySelector('td.rp-none')).length}"
BARS_JS="""()=>{const s=document.getElementById('ratingQuarter'),ch=document.querySelector('#ratingBars .rt-chart');
 return {q:s&&s.getAttribute('aria-valuetext'),year:!!(ch&&ch.classList.contains('rt-year')),empty:!!document.querySelector('#ratingBars .rt-empty-over'),
  bars:[...document.querySelectorAll('#ratingBars .rt-chart > .rt-bank:not(.rt-ph)')].map(e=>e.textContent.trim()),
  tips:[...document.querySelectorAll('#ratingBars .rt-chart .rt-bar')].map(e=>e.getAttribute('title')||'')}}"""
def tip_value(t):
 m=re.search(r':\s*([-+]?[\d\s\u00a0\u202f]*[\d](?:[.,]\d+)?)\s*$',t)
 return float(re.sub(r'[\s\u00a0\u202f]','',m.group(1)).replace(',','.')) if m else None
async def check_bars(pg,tag,D,d,limit=5):
 vals=dir_map(D) if d!='all' else {r['bank']:r['values'] for r in D['rows']}
 n=await pg.locator('#ratingQuarter .rq-stop').count();seen=[]
 for i in range(n):
  await pg.locator('#ratingQuarter .rq-stop').nth(i).click(force=True);await pg.wait_for_timeout(250)
  b=await pg.evaluate(BARS_JS)
  if b['year'] or b['q'] not in D['quarters'] or b['q'] in seen:continue
  qi=D['quarters'].index(b['q']);seen.append(b['q'])
  exp=[(k,v[qi]) for k,v in vals.items() if isinstance(v[qi],(int,float)) and round(v[qi]*1000)!=0]
  exp.sort(key=lambda x:(-x[1],x[0]))
  got=[tip_value(t) for t in b['tips']]
  ok=b['bars']==[k for k,_ in exp] and all(g is not None and abs(g-v)<0.0011 for g,(_,v) in zip(got,exp)) and (bool(exp) or b['empty'])
  ck('%s_%s_bars_%s'%(tag,d,b['q']),ok,{'bars':b['bars'],'expected':[(k,round(v,3)) for k,v in exp],'tips':b['tips'][:3]})
  if len(seen)>=limit:break
 ck('%s_%s_quarters_checked'%(tag,d),len(seen)>=min(limit,3,len(D['quarters'])),seen)
 return seen
async def main():
 from playwright.async_api import async_playwright
 async with async_playwright() as p:
  browser=await p.chromium.launch(args=['--no-sandbox'])
  ctx,adm=await login(browser,'admin')
  # UI first: on the old plugin the table filter is the first thing that breaks
  Dall=await api(adm,'data?direction=all')
  exp_rows={'corp':table_expect(Dall,'corp'),'retail':table_expect(Dall,'retail'),'all':len(Dall['projects']['rows'])}
  report['expected_table_rows_admin']=exp_rows
  ck('real_rows_loaded',exp_rows['all']>=50 and exp_rows['corp']<exp_rows['all'] and exp_rows['retail']<exp_rows['all'],exp_rows)
  ck('admin_all_table_rows',await adm.evaluate(TABLE_JS)==exp_rows['all'],await adm.evaluate(TABLE_JS))
  for d in ('corp','retail','all'):
   await set_dir(adm,d)
   got=await adm.evaluate(TABLE_JS)
   ck('admin_%s_table_rows'%d,got==exp_rows[d],{'got':got,'expected':exp_rows[d]})
   active=await adm.evaluate("()=>[...document.querySelectorAll('#ratingDirSwitch [data-dir].active')].map(b=>b.dataset.dir)")
   ck('admin_%s_switch_active'%d,active==[d],active)
   if d!='all':
    cap=await adm.inner_text('#ratingLoadCaption')
    ck('admin_%s_load_caption'%d,({'corp':'корпоративное','retail':'розничное'}[d]+' направление') in cap,cap)
  Dc=await api(adm,'data?direction=corp');Dr=await api(adm,'data?direction=retail')
  report['admin_api']=check_api('admin',Dall,Dc,Dr)
  for d,Dd in (('corp',Dc),('retail',Dr)):
   await set_dir(adm,d);await check_bars(adm,'admin',Dd,d)
   await adm.locator('#ratingQuarter .rq-stop').first.click(force=True);await adm.wait_for_timeout(300)
   await snap(adm,'admin_classic_light_'+d)
  await set_dir(adm,'all');await check_bars(adm,'admin',Dall,'all',limit=2)
  await ctx.close()
  # publish everything, then the guest sees the same rule on published snapshots
  sctx,sp=await login(browser,'superadmin',open_tab=False)
  D=await api(sp,'data');ids=[x['id'] for x in (D.get('approvals') or {}).get('pending',[])]
  ck('pending_records_present',len(ids)>0,len(ids))
  res=await api(sp,'approvals/decide',{'version':D['version'],'ids':ids,'decision':'approve','reason':''})
  ck('superadmin_approved_all',bool(res.get('success')),{k:res.get(k) for k in ('success','error','count')})
  await sctx.close()
  gctx,g=await login(browser,'guest',skin='new',theme='dark')
  Gall=await api(g,'data?direction=all');Gc=await api(g,'data?direction=corp');Gr=await api(g,'data?direction=retail')
  ck('guest_sees_published_rows',len(Gall['projects']['rows'])==exp_rows['all'],len(Gall['projects']['rows']))
  report['guest_api']=check_api('guest',Gall,Gc,Gr)
  for d,Dd in (('retail',Gr),('corp',Gc)):
   await set_dir(g,d)
   got=await g.evaluate(TABLE_JS);ck('guest_%s_table_rows'%d,got==report['guest_api'][d],{'got':got,'expected':report['guest_api'][d]})
   await check_bars(g,'guest',Dd,d,limit=3)
   await g.locator('#ratingQuarter .rq-stop').first.click(force=True);await g.wait_for_timeout(300)
   await snap(g,'guest_new_dark_'+d)
  await gctx.close()
  for skin in ('classic','new'):
   for theme in ('light','dark'):
    if (skin,theme)==('classic','light'):continue
    c2,pg=await login(browser,'admin',skin=skin,theme=theme)
    await set_dir(pg,'corp');got=await pg.evaluate(TABLE_JS)
    ck('matrix_%s_%s_corp_rows'%(skin,theme),got==exp_rows['corp'],got)
    await snap(pg,'admin_%s_%s_corp'%(skin,theme));await c2.close()
  ck('no_js_errors',not report.get('js_errors'),report.get('js_errors'))
  unexpected=[x for x in report.get('console_errors',[]) if '403' not in x]
  ck('no_unexpected_console_errors',not unexpected,unexpected)
  await browser.close()
try:
 setup();asyncio.run(main());report['status']='PASS'
except BaseException:
 report['status']='FAIL';report['errors'].append(traceback.format_exc());print(report['errors'][-1][-3000:],flush=True)
finally:
 if srv:srv.shutdown()
 report['source_db_sha256_after']=sha(source);report['source_unchanged']=initial==sha(source)
 report['application_sources_unchanged']=before==source_files()
 report['checks']['source_integrity']={'ok':report['source_unchanged'] and report['application_sources_unchanged']}
 if not report['checks']['source_integrity']['ok']:report['status']='FAIL'
 (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
 shutil.rmtree(C,ignore_errors=True)
 failed=[k for k,v in report['checks'].items() if not v['ok']]
 print('RESULT',report['status'],'CHECKS',len(report['checks']),'FAILED',failed,'SCREENSHOTS',len(report['screenshots']),flush=True)
sys.exit(0 if report['status']=='PASS' else 1)
