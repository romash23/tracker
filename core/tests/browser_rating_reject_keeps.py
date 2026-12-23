"""Real browser check (desktop 1440, classic light + new dark) of three remarks on items 4/5.

1. A record rejected by the superadmin stays in the admin's projects table with «✕ Не согласовано»
   (reason in the tooltip); the author edits it -> it goes back to approval («На согласовании»);
   the author deletes it -> the row is gone, nothing waits for approval. Guests never see it.
2. The bell dropdown is wide enough that a usual approval notification reads in one line.
3. A rating notification opens «Рейтинг и загрузка ТБ»: click on its text switches the tab,
   the link «Перейти в «Рейтинг и загрузка ТБ» →» (/?tab=rating) works from a fresh page too.
REJ_CORE=<dir> runs the same checks against another core tree (negative control on the old commit).
Uses a disposable copy of TRACKER_TEST_SOURCE_DB; the source DB is never written. PYTHONPATH=output/pylib.
"""
import os,re,sys,json,shutil,sqlite3,secrets,hashlib,threading,asyncio,traceback
from pathlib import Path
os.environ['OPENBLAS_NUM_THREADS']='1'
CORE=Path(__file__).resolve().parents[1]
SRC=Path(os.environ.get('REJ_CORE') or CORE).resolve()
W=Path(os.environ.get('TRACKER_WORKSPACE',str(CORE.parents[2]))).resolve()
OUT=Path(os.environ.get('TRACKER_TEST_OUTPUT_DIR') or W/'output/rating_reject/ui');OUT.mkdir(parents=True,exist_ok=True)
C=OUT/'live_app';source=Path(os.environ.get('TRACKER_TEST_SOURCE_DB') or W/'output/task_tracker.db')
report={'checks':{},'screenshots':[],'core':str(SRC),'status':'RUNNING','js_errors':[],'console_errors':[],'stage_errors':[]}
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
SHA0=sha(source);report['source_db_sha256_before']=SHA0
def ck(name,ok,info=None):  # soft: the negative control should show every failing remark, not only the first
 report['checks'][name]={'ok':bool(ok),'info':info}
 print(('PASS ' if ok else 'FAIL ')+name,json.dumps(info,ensure_ascii=False,default=str)[:300] if not ok else '',flush=True)
 return bool(ok)
srv=None;H={'X-CSRF-Token':'rej-csrf'}
LABEL='тест_rej';REASON='проверка'  # уникальная метка: в реальной БД сотни строк, «тест» встречается внутри слов
def client(uid):
 c=app.test_client()
 with c.session_transaction() as s:s['uid']=uid;s['csrf']='rej-csrf'
 return c
def setup():
 global app,db,BASE,users,password,srv,aid,cols
 if C.exists():shutil.rmtree(C)
 shutil.copytree(SRC,C,ignore=shutil.ignore_patterns('tests','__pycache__','*.db','*.db-*','*.sqlite*','*secret*','.env*','config.json','.plugins_state.json'))
 with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(C/'test.db') as dst:src.backup(dst)
 (C/'config.json').write_text(json.dumps({'db_path':str(C/'test.db'),'secret_key':secrets.token_urlsafe(32)}))
 sys.path[:0]=[str(C),str(W/'output/pylib')];os.chdir(C)
 import app as backend
 app=backend.create_app();db=app.config['DB']
 from auth import hash_kody
 password=secrets.token_urlsafe(20);users={}
 for role in ('admin','superadmin','guest'):
  name='rej_'+role;u=db.user_get_by_name(name)
  uid=u['id'] if u else db.user_create(name,hash_kody(password) if role!='guest' else '',role,'Rej '+role,'')
  db.user_update(uid,role,'Rej '+role,'',1,hash_kody(password) if role!='guest' else '')
  users[role]=db.user_get(uid)
 ca=client(users['admin']['id']);cs=client(users['superadmin']['id'])
 D=ca.get('/api/plugins/rating/data').get_json();cols=D['projects']['columns']
 # columns by name: the real DB has «№» first, quarter must be one of the table's quarters
 pos=lambda name:str(next(i for i,c in enumerate(cols) if c.strip().lower().startswith(name)))
 q=((D['projects'].get('choices') or {}).get('quarter') or D.get('quarters') or ['Зима 2027'])[0]
 new={pos('название'):LABEL,pos('квартал'):q,pos('направление'):'К',pos('вид проекта'):'Аудиторский',pos('бб'):3,pos('мб'):2}
 report['new_row']=new
 r1=ca.post('/api/plugins/rating/edit/projects',json={'version':D['version'],'cells':[],'deleted_rows':[],
            'new_rows':[new]},headers=H).get_json()
 ck('admin_record_saved',r1.get('success'),r1)
 D=cs.get('/api/plugins/rating/data').get_json()
 aid=[x['id'] for x in (D.get('approvals') or {}).get('pending',[]) if x.get('row_pos') is not None and LABEL in json.dumps(x.get('after'),ensure_ascii=False)]
 res=cs.post('/api/plugins/rating/approvals/decide',json={'version':D['version'],'ids':aid,'decision':'reject','reason':REASON},headers=H).get_json()
 ck('superadmin_rejected',res.get('success') and len(aid)==1,{'ids':aid,'res':res.get('error')})
 from werkzeug.serving import make_server
 srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start()
 BASE='http://127.0.0.1:'+str(srv.server_port)
BELL_JS="""()=>{const d=document.getElementById('trkBellDrop');const it=d&&d.querySelector('.trk-bell-item[data-kind="rating_rejected"]');
 const n=it&&it.querySelector('.trk-bell-name'),a=it&&it.querySelector('.trk-bell-link');const r=d?d.getBoundingClientRect():null;
 let lines=null;if(n){const cs=getComputedStyle(n);let lh=parseFloat(cs.lineHeight);if(!lh)lh=parseFloat(cs.fontSize)*1.2;lines=Math.round(n.getBoundingClientRect().height/lh)}
 return {open:!!d&&d.style.display!=='none',width:r?Math.round(r.width):0,right:r?Math.round(r.right):0,vw:innerWidth,
  text:n?n.textContent.trim():'',lines,hscroll:d?d.scrollWidth>d.clientWidth+1:null,
  link:a?{text:a.textContent.trim(),href:a.getAttribute('href'),vis:a.getBoundingClientRect().width>0}:null,
  stripe:it?getComputedStyle(it).borderLeftColor:null,
  ico:(()=>{const s=it&&it.querySelector('.trk-bell-ico');if(!s)return null;const ic=s.querySelector('.ic');return {text:s.textContent.trim(),mask:!!ic,bg:ic?getComputedStyle(ic).backgroundColor:null}})()}}"""
CONTRAST_JS=r"""function contrast(el){const P=s=>{const m=s.match(/[\d.]+/g)||[0,0,0,0];return [+m[0],+m[1],+m[2],m[3]==null?1:+m[3]]};
 const L=c=>{const f=v=>{v/=255;return v<=.03928?v/12.92:Math.pow((v+.055)/1.055,2.4)};return .2126*f(c[0])+.7152*f(c[1])+.0722*f(c[2])};
 let bg=[255,255,255],stack=[];for(let e=el;e;e=e.parentElement){const c=P(getComputedStyle(e).backgroundColor);if(c[3]>0)stack.push(c);if(c[3]>=1)break}
 if(stack.length&&stack[stack.length-1][3]>=1)bg=stack.pop().slice(0,3);
 for(let i=stack.length-1;i>=0;i--){const c=stack[i];bg=[0,1,2].map(k=>c[k]*c[3]+bg[k]*(1-c[3]))}
 const fg=P(getComputedStyle(el).color),a=fg[3],f=[0,1,2].map(k=>fg[k]*a+bg[k]*(1-a));
 const l1=L(f),l2=L(bg);return Math.round((Math.max(l1,l2)+.05)/(Math.min(l1,l2)+.05)*100)/100}"""
ROW_JS="""(label)=>{const tr=[...document.querySelectorAll('#ratingProjects tbody tr[data-i]')].find(t=>[...t.cells].some(c=>c.textContent.trim()===label||c.textContent.trim().startsWith(label+' ')));
 if(!tr)return null;"""+CONTRAST_JS+""";const b=tr.querySelector('.rp-apr');return {i:tr.getAttribute('data-i'),badge:b?b.textContent.trim():'',title:b?b.getAttribute('title')||'':'',
 retry:!!tr.querySelector('[data-apr-retry]'),contrast:b?contrast(b):null}}"""
def _rgb(s):
 m=re.findall(r'[\d.]+',s or '');return [float(x) for x in m[:3]] if len(m)>=3 else None
async def snap(pg,name):
 await pg.evaluate('document.fonts.ready');p=OUT/(name+'.png');await pg.screenshot(path=str(p));report['screenshots'].append(str(p.relative_to(W)))
async def login(br,role,skin,theme):
 ctx=await br.new_context(viewport={'width':1440,'height':900})
 await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+')')
 pg=await ctx.new_page();pg.set_default_timeout(15000)
 pg.on('pageerror',lambda e:report['js_errors'].append(role+': '+str(e)))
 pg.on('console',lambda m: report['console_errors'].append(role+': '+m.text) if m.type=='error' else None)
 pg.on('dialog',lambda d: asyncio.ensure_future(d.accept()))
 await pg.goto(BASE+'/login',wait_until='domcontentloaded')
 await pg.locator('select[name=username]').select_option(users[role]['username'])
 if role!='guest':await pg.locator('#loginPwd').fill(password)
 await pg.locator('.login-btn').click();await pg.wait_for_url(BASE+'/**')
 await pg.wait_for_function('window.__trkState && window.__trkState.currentUser')
 return ctx,pg
async def rating_visible(pg):
 return await pg.evaluate("(()=>{const p=document.getElementById('panel-rating');return !!p&&p.offsetParent!==null&&getComputedStyle(p).display!=='none'})()")
async def wait_row(pg,label,timeout=8000):
 try:await pg.wait_for_function('l=>('+ROW_JS+')(l)',arg=label,timeout=timeout)
 except Exception:pass
 return await pg.evaluate(ROW_JS,label)
async def api_data(pg):
 return await pg.evaluate("fetch('/api/plugins/rating/data',{cache:'no-store'}).then(r=>r.json())")
async def stage(name,coro):
 try:await coro
 except Exception:report['stage_errors'].append({'stage':name,'trace':traceback.format_exc()[-1500:]});ck('stage_'+name,False,traceback.format_exc()[-300:])
async def bell_and_row(br,skin,theme):
 tag=skin+'_'+theme;ctx,pg=await login(br,'admin',skin,theme)
 try:
  await pg.wait_for_function("(()=>{const d=document.getElementById('trkBellDrop');return d&&d.querySelector('.trk-bell-item[data-nid]')})()")
  await pg.locator('#trkBell').click();await pg.wait_for_timeout(300)
  v=await pg.evaluate(BELL_JS);report.setdefault('bell',{})[tag]=v
  ck(tag+'_bell_wide',v['width']>=440 and v['right']<=v['vw'],{'width':v['width'],'right':v['right']})
  ck(tag+'_notification_one_line',v['lines']==1 and LABEL in v['text'] and REASON in v['text'] and not v['hscroll'],{'lines':v['lines'],'text':v['text']})
  ck(tag+'_rating_link',bool(v['link']) and v['link']['vis'] and (v['link']['href'] or '').endswith('/?tab=rating'),v['link'])
  c=_rgb(v.get('stripe'))
  ck(tag+'_rating_stripe_yellow',bool(c) and c[0]>=200 and c[1]>=150 and c[2]<=90,v.get('stripe'))
  ic=v.get('ico') or {}
  if skin=='new':q=_rgb(ic.get('bg'));red=bool(ic.get('mask')) and bool(q) and q[0]>=180 and q[1]<=130 and q[2]<=130 and q[0]-q[1]>=80
  else:red=ic.get('text')=='❌' and not ic.get('mask')
  ck(tag+'_rejected_icon_red',red,ic)
  await snap(pg,'bell_'+tag)
  await pg.locator('.trk-bell-item[data-kind="rating_rejected"] .trk-bell-name').first.click();await pg.wait_for_timeout(700)
  closed=await pg.evaluate("(()=>{const d=document.getElementById('trkBellDrop');return !d||d.style.display==='none'})()")
  ck(tag+'_click_opens_rating_tab',await rating_visible(pg) and closed,{'closed':closed})
  row=await wait_row(pg,LABEL);report.setdefault('rows',{})[tag]=row
  ck(tag+'_rejected_row_stays',bool(row) and 'Не согласовано' in row['badge'] and REASON in row['title'],row)
  ck(tag+'_rejected_badge_contrast',bool(row) and (row.get('contrast') or 0)>=4.5,row and row.get('contrast'))
  ck(tag+'_rejected_row_retry_button',bool(row) and row['retry'],row)
  if row:
   await pg.locator('#ratingProjects tr[data-i="%s"]'%row['i']).scroll_into_view_if_needed();await pg.wait_for_timeout(200)
  await snap(pg,'rejected_row_'+tag)
 finally:await ctx.close()
async def link_fresh(br):
 ctx,pg=await login(br,'admin','classic','light')
 try:
  await pg.goto(BASE+'/?tab=rating',wait_until='domcontentloaded');await pg.wait_for_timeout(1200)
  ck('link_url_opens_rating_tab',await rating_visible(pg))
 finally:await ctx.close()
async def guest_view(br,when):
 ctx,pg=await login(br,'guest','classic','light')
 try:
  d=await api_data(pg);txt=json.dumps(d.get('projects',{}).get('rows',[]),ensure_ascii=False)
  ck('guest_no_rejected_'+when,LABEL+'_UI' not in txt and LABEL not in [str(x).strip() for r in d.get('projects',{}).get('rows',[]) for x in (r or [])],len(d.get('projects',{}).get('rows',[])))
 finally:await ctx.close()
async def edit_then_delete(br):
 ctx,pg=await login(br,'admin','classic','light')
 try:
  await pg.locator('.tracker-tab[data-tab="rating"]').first.click();await pg.wait_for_selector('#panel-rating',state='visible')
  row=await wait_row(pg,LABEL);ck('edit_row_found',bool(row),row)
  ni=next(i for i,c in enumerate(cols) if 'назван' in c.lower())
  await pg.locator('#rpEditBtn').click();await pg.wait_for_timeout(300)
  await pg.locator('.rp-inp[data-i="%s"][data-j="%d"]'%(row['i'],ni)).fill(LABEL+'_UI')
  async with pg.expect_response(lambda r:'/api/plugins/rating/edit/projects' in r.url and r.request.method=='POST') as rs:
   await pg.locator('#rpEditSave').click()
  j=await (await rs.value).json();ck('edit_saved',j.get('success'),j)
  await pg.wait_for_timeout(800)
  row2=await wait_row(pg,LABEL+'_UI');d=await api_data(pg)
  st=[x for x in (d.get('approvals') or {}).get('by_row',{}).values() if x.get('label','').find(LABEL+'_UI')>=0]
  ck('edit_goes_back_to_approval',bool(row2) and 'На согласовании' in row2['badge'] and any(x['status']=='pending' for x in st),{'row':row2,'by_row':st})
  await snap(pg,'resubmitted_classic_light')
  # superadmin rejects again, the author deletes the record
  cs=client(users['superadmin']['id']);D=cs.get('/api/plugins/rating/data').get_json()
  ids=[x['id'] for x in D['approvals']['pending'] if LABEL+'_UI' in json.dumps(x.get('after'),ensure_ascii=False)]
  res=cs.post('/api/plugins/rating/approvals/decide',json={'version':D['version'],'ids':ids,'decision':'reject','reason':REASON+' 2'},headers=H).get_json()
  ck('second_reject',res.get('success') and len(ids)==1,res)
  await pg.reload(wait_until='domcontentloaded');await pg.wait_for_function('window.__trkState && window.__trkState.currentUser')
  await pg.locator('.tracker-tab[data-tab="rating"]').first.click();await pg.wait_for_selector('#panel-rating',state='visible')
  row3=await wait_row(pg,LABEL+'_UI');ck('second_reject_row_stays',bool(row3) and 'Не согласовано' in row3['badge'],row3)
  await pg.locator('#rpEditBtn').click();await pg.wait_for_timeout(300)
  await pg.locator('.rp-rowdel-old[data-i="%s"]'%row3['i']).click()
  async with pg.expect_response(lambda r:'/api/plugins/rating/edit/projects' in r.url and r.request.method=='POST') as rs:
   await pg.locator('#rpEditSave').click()
  j=await (await rs.value).json();ck('delete_saved',j.get('success'),j)
  await pg.wait_for_timeout(800)
  gone=await pg.evaluate(ROW_JS,LABEL+'_UI');d=await api_data(pg)
  mine=[x for x in (d.get('approvals') or {}).get('pending',[]) if LABEL in (x.get('label') or '')]
  ck('delete_removes_row_no_approval',gone is None and not mine,{'row':gone,'pending':mine})
  await snap(pg,'deleted_classic_light')
 finally:await ctx.close()
async def main():
 from playwright.async_api import async_playwright
 async with async_playwright() as p:
  kw={'executable_path':'/usr/bin/chromium'} if Path('/usr/bin/chromium').exists() else {}
  br=await p.chromium.launch(args=['--no-sandbox'],**kw)
  await stage('guest_after_reject',guest_view(br,'after_reject'))
  await stage('classic_light',bell_and_row(br,'classic','light'))
  await stage('new_dark',bell_and_row(br,'new','dark'))
  await stage('link_fresh',link_fresh(br))
  await stage('edit_delete',edit_then_delete(br))
  await stage('guest_end',guest_view(br,'end'))
  await br.close()
 ck('no_js_errors',not report['js_errors'] and not report['console_errors'],{'js':report['js_errors'],'console':report['console_errors']})
try:
 setup();asyncio.run(main())
 report['status']='PASS' if all(v['ok'] for v in report['checks'].values()) else 'FAIL'
except Exception:
 report['status']='FAIL';report['error']=traceback.format_exc()[-3000:];print(report['error'],flush=True)
finally:
 try:srv and srv.shutdown()
 except Exception:pass
 report['source_db_sha256_after']=sha(source);report['source_db_unchanged']=report['source_db_sha256_after']==SHA0
 os.chdir(W);shutil.rmtree(C,ignore_errors=True)
 (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=1,default=str))
 print(json.dumps({'status':report['status'],'failed':[k for k,v in report['checks'].items() if not v['ok']],'n':len(report['checks']),'sha_same':report['source_db_unchanged']},ensure_ascii=False))
 sys.exit(0 if report['status']=='PASS' and report['source_db_unchanged'] else 1)
