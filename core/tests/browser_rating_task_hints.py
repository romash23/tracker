"""Real browser check of «Рейтинг и загрузка ТБ» v1.22 (desktop 1440).
1. Tasks waiting for the TB evaluation (not done / not cancelled; map «Статус АП» = «Оценка» or the «Оценка ТБ» stage has
   started) are listed above the projects table for admin/superadmin; their project rows are highlighted.
2. «+ Оценить» opens edit mode with a new row prefilled from the task (name, direction, pocket); after saving the task is
   «✓ В таблице» and its row carries «⚑ Оценка ТБ».
3. «Название проекта» of a new row is a text input with a datalist of completed tasks that have no row yet:
   free manual text is kept as typed; picking a completed task fills direction/pocket only if they are empty.
4. user / guest get no hints. Expected lists come from an independent SQL oracle on the disposable DB copy.
Uses a disposable copy of TRACKER_TEST_SOURCE_DB (live_app, removed afterwards); the source DB is never written.
RATING_OVERRIDE=<path to rating.py> runs the same checks against another plugin version (negative control).
"""
import os,sys,json,re,shutil,sqlite3,secrets,hashlib,threading,asyncio,traceback,math
from pathlib import Path
os.environ['OPENBLAS_NUM_THREADS']='1'
CORE=Path(__file__).resolve().parents[1]
W=Path(os.environ.get('TRACKER_WORKSPACE',str(CORE.parents[2]))).resolve()
OUT=Path(os.environ.get('TRACKER_TEST_OUTPUT_DIR') or W/'output/rating_task_hints/ui');OUT.mkdir(parents=True,exist_ok=True)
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
 # v1.24: «Оценка» мигрирует в «Завершено», кандидат на оценку теперь по плану — в копии БД у одной активной
 # проверки без строки в таблице этап «Оценка ТБ» начался вчера (срок не раньше чем через 14 дней)
 with sqlite3.connect(C/'test.db') as d:
  from datetime import datetime as _dt,timedelta as _td
  td=(_dt.utcnow()+_td(hours=4)).date()
  seen={str(v).strip().strip('"').lower() for (v,) in d.execute('SELECT value FROM rating_project_cells') if v}
  linked={r[0] for r in d.execute('SELECT task_id FROM rating_task_links')}
  cand=[r for r in d.execute("SELECT id,name,map_status,deadline FROM tasks WHERE status='active' AND COALESCE(task_kind,'audit')<>'other' ORDER BY id")
        if str(r[2] or '').strip().lower() in ('проверка','реализация') and str(r[1] or '').strip()
        and str(r[1]).strip().lower() not in seen and r[0] not in linked]
  assert cand,'no active audit without a rating row'
  d.execute('UPDATE tasks SET "stage_оценка_тб_start"=?, deadline=? WHERE id=?',
            ((td-_td(days=1)).isoformat(),max(str(cand[0][3] or '')[:10],(td+_td(days=14)).isoformat()),cand[0][0]))
  report['eval_planned_task']=cand[0][0]
 (C/'config.json').write_text(json.dumps({'db_path':str(C/'test.db'),'secret_key':secrets.token_urlsafe(32)}))
 sys.path[:0]=[str(C),str(W/'output/pylib')];os.chdir(C)
 import app as backend
 app=backend.create_app();db=app.config['DB']
 import audit_map_import as _am;report['plan_sync']=_am.sync_plan_statuses(db)  # как при первой загрузке страницы
 ck('real_rating_plugin_loaded',any(p.get('name')=='rating' for p in app.config.get('LOADED_PLUGINS',[])))
 from auth import hash_kody,effective_permissions
 password=secrets.token_urlsafe(20);users={}
 for role in ('admin','superadmin','user','guest'):
  name='hints_browser_'+role
  u=db.user_get_by_name(name)
  uid=u['id'] if u else db.user_create(name,hash_kody(password) if role!='guest' else '',role,'Browser '+role,'')
  db.user_update(uid,role,'Browser '+role,'',1,hash_kody(password) if role!='guest' else '')
  users[role]=db.user_get(uid)
 perms=effective_permissions(db,users['admin'])
 db.user_permissions_set(users['user']['id'],{k:v for k,v in perms.items() if k!='action.rating.approve'})
 from werkzeug.serving import make_server
 srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start()
 BASE='http://127.0.0.1:'+str(srv.server_port)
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

from datetime import datetime, timedelta
def nname(s):
 s=re.sub(r'\s+',' ',str(s or '')).strip().lower().replace('ё','е')
 s=re.sub('[«»"“”„\']','',s);return re.sub(r'\s+',' ',s).strip().rstrip('.').strip()
def oracle():
 today=(datetime.utcnow()+timedelta(hours=4)).date().isoformat()
 c=sqlite3.connect(C/'test.db');c.row_factory=sqlite3.Row
 cols={r['pos']:r['name'] for r in c.execute('SELECT pos,name FROM rating_project_columns')}
 nc=next((p for p,n in cols.items() if nname(n)=='название проекта'),None)
 names={}
 for r in c.execute('SELECT row_pos,value FROM rating_project_cells WHERE col_pos=?',(nc,)):
  try:v=json.loads(r['value'])
  except Exception:v=r['value']
  names.setdefault(nname(v),r['row_pos'])
 rows={r[0] for r in c.execute('SELECT DISTINCT row_pos FROM rating_project_cells')}
 links={r[0]:r[1] for r in c.execute('SELECT task_id,row_pos FROM rating_task_links') if r[1] in rows}
 ev,dn={},[]
 for t in c.execute('SELECT * FROM tasks'):
  t=dict(t);nm=str(t['name'] or '').strip();st=str(t['status'] or '').lower();ms=nname(t['map_status'])
  if not nm or st=='cancelled' or ms in ('отмена','отменено','отменена'):continue
  rp=links.get(t['id']);rp=names.get(nname(nm)) if rp is None else rp
  # v1.24: текущий этап = последний начавшийся; «Запас» и «Оценка ТБ» -> «Завершено» по плану
  started=sorted((str(v)[:10],k) for k,v in t.items() if k.startswith('stage_') and k.endswith('_start') and v and str(v)[:10]<=today)
  by_plan=bool(started) and started[-1][1] in ('stage_запас_start','stage_оценка_тб_start')
  done=st=='done' or ms in ('завершено','завершена','завершен');dl=str(t.get('deadline') or '')[:10]
  if done and rp is None:dn.append(t['id'])
  if done and (not by_plan or (rp is not None and dl and dl<today)):continue
  if ms=='оценка' or by_plan:ev[t['id']]=rp is not None
 c.close();return ev,sorted(dn)
# номер в колонке «№» у строки «⚑ Оценка ТБ» стоит там же, где у соседней строки с тем же бейджем согласования
ALIGN_JS="""()=>{const rows=[...document.querySelectorAll('#ratingProjects tbody tr')].slice(0,60).map(tr=>{const td=tr.cells[0];if(!td)return null;
 const w=document.createTreeWalker(td,NodeFilter.SHOW_TEXT);let n,last=null;
 while((n=w.nextNode())){if(/\\d/.test(n.nodeValue)&&!n.parentElement.closest('.rp-apr,.rp-apr-act,.rp-eval-tag,button'))last=n}
 if(!last)return null;const rg=document.createRange();rg.selectNodeContents(last);const r=rg.getBoundingClientRect(),tr0=tr.getBoundingClientRect();
 const a=td.querySelector('.rp-apr');return {eval:tr.classList.contains('rp-eval-row'),apr:a?a.className:'',x:Math.round(r.left*10)/10,y:Math.round((r.top-tr0.top)*10)/10,no:last.nodeValue.trim(),h:Math.round(tr0.height)}}).filter(Boolean);
 const e=rows.find(r=>r.eval),o=e&&rows.find(r=>!r.eval&&r.apr===e.apr);return {e:e||null,o:o||null,dx:e&&o?Math.abs(e.x-o.x):null,dy:e&&o?Math.abs(e.y-o.y):null}}"""
BAR_JS="""()=>{const b=document.getElementById('rpEvalBar'),dl=document.getElementById('rpTaskList');
 const vis=e=>!!e&&!e.hidden&&getComputedStyle(e).display!=='none'&&e.getBoundingClientRect().height>0;
 return {exists:!!b,visible:vis(b),text:b?b.innerText:'',items:b?b.querySelectorAll('.rp-eval-item').length:0,
  add:b?b.querySelectorAll('[data-eval-add]').length:0,go:b?b.querySelectorAll('[data-eval-go]').length:0,
  options:dl?[...dl.options].map(o=>o.value):[],
  rows:document.querySelectorAll('#ratingProjects tr.rp-eval-row').length,
  tags:[...document.querySelectorAll('#ratingProjects tr.rp-eval-row .rp-eval-tag')].map(e=>e.textContent),
  bar_rect:b?b.getBoundingClientRect().toJSON():null,
  table_rect:(document.getElementById('ratingProjectsScroll')||{getBoundingClientRect:()=>({toJSON:()=>null})}).getBoundingClientRect().toJSON()}}"""
NEW_JS="""(n)=>{const tr=document.querySelector('#ratingProjects tr.rp-new[data-n="'+n+'"]');if(!tr)return null;
 const g=l=>{const e=tr.querySelector('[aria-label="Новая строка: '+l+'"]');return e?{tag:e.tagName,value:e.value,list:e.getAttribute('list')||'',opts:e.tagName==='SELECT'?[...e.options].map(o=>o.value):null}:null};
 return {name:g('Название проекта'),dir:g('Направление'),pocket:g('Карман'),quarter:g('Квартал')}}"""
def sel(n,label):return '#ratingProjects tr.rp-new[data-n="%d"] [aria-label="Новая строка: %s"]'%(n,label)
async def open_tab(pg):
 await pg.locator('[data-tab="rating"]').first.click();await pg.wait_for_selector('#panel-rating',state='visible')
 await pg.wait_for_function("()=>{const b=document.getElementById('ratingProjects');return b&&!/Загрузка…/.test(b.innerText)}",timeout=20000)
 await pg.wait_for_timeout(500)
async def main():
 from playwright.async_api import async_playwright
 async with async_playwright() as p:
  browser=await p.chromium.launch(args=['--no-sandbox'])
  exp_eval,exp_done=oracle();report['oracle']={'eval':exp_eval,'done':len(exp_done)}
  ck('oracle_has_eval_task',len(exp_eval)>0,exp_eval)
  ctx,adm=await login(browser,'admin')
  D=await api(adm,'data');H=D.get('task_hints') or {}
  ck('api_has_task_hints',bool(H) and isinstance(H.get('eval'),list) and isinstance(H.get('done'),list),sorted(D.keys()))
  ck('api_eval_matches_oracle',{x['id']:x['in_table'] for x in H['eval']}==exp_eval,{'got':[(x['id'],x['in_table']) for x in H['eval']],'exp':exp_eval})
  ck('api_done_matches_oracle',sorted(x['id'] for x in H['done'])==exp_done,{'got':len(H['done']),'exp':len(exp_done)})
  b=await adm.evaluate(BAR_JS);report['bar_before']={k:v for k,v in b.items() if k!='options'}
  ck('bar_visible_with_all_eval',b['visible'] and b['items']==len(H['eval']),{k:b[k] for k in ('visible','items')})
  ck('bar_lists_names',all(x['name'] in b['text'] for x in H['eval']),b['text'][:300])
  ck('bar_above_table',b['bar_rect'] and b['table_rect'] and b['bar_rect']['bottom']<=b['table_rect']['top']+1,[b['bar_rect'],b['table_rect']])
  ck('datalist_is_done_tasks',sorted(b['options'])==sorted(x['name'] for x in H['done']),len(b['options']))
  await snap(adm,'admin_classic_light_bar')
  k=next(i for i,x in enumerate(H['eval']) if not x['in_table']);x=H['eval'][k];report['eval_task']=x
  await adm.locator('#rpEvalBar [data-eval-add="%d"]'%k).click();await adm.wait_for_timeout(300)
  r=await adm.evaluate(NEW_JS,0);report['evaladd_row']=r
  ck('evaladd_edit_mode_row',bool(r) and r['name'] is not None,r)
  ck('evaladd_name_prefilled',r['name']['value']==x['name'],r['name'])
  ck('name_input_with_datalist',r['name']['tag']=='INPUT' and r['name']['list']=='rpTaskList',r['name'])
  # направление/карман подставляются, только если значение есть в справочнике таблицы (иначе сервер отклонит сохранение)
  C=(D.get('projects') or {}).get('choices') or {}
  def exp_fill(f,v):return v if v and (not C.get(f) or v in C[f]) else ''
  def only_dict(e,f):return e is None or e['opts'] is None or set(e['opts'])<=set(['']+list(C.get(f) or []))
  report['eval_pocket_in_dict']=x['pocket'] in (C.get('pocket') or [])
  ck('evaladd_direction_from_dictionary',r['dir'] is None or r['dir']['value']==exp_fill('direction',x['direction']),{'row':r['dir'] and r['dir']['value'],'task':x['direction']})
  ck('evaladd_pocket_from_dictionary',r['pocket'] is None or r['pocket']['value']==exp_fill('pocket',x['pocket']),{'row':r['pocket'] and r['pocket']['value'],'task':x['pocket'],'in_dict':report['eval_pocket_in_dict']})
  ck('evaladd_no_foreign_options',only_dict(r['dir'],'direction') and only_dict(r['pocket'],'pocket'),{'pocket_extra':sorted(set((r['pocket'] or {}).get('opts') or [])-set(['']+list(C.get('pocket') or [])))})
  await snap(adm,'admin_classic_light_evaladd')
  # repeated «+ Оценить» must not create a duplicate row
  await adm.locator('#rpEvalBar [data-eval-add="%d"]'%k).click();await adm.wait_for_timeout(300)
  dup=await adm.evaluate("(nm)=>[...document.querySelectorAll('#ratingProjects tr.rp-new')].filter(tr=>[...tr.querySelectorAll('input.rp-name-inp')].some(i=>i.value===nm)).length",x['name'])
  ck('evaladd_twice_no_duplicate',dup==1,dup)
  # manual name: kept as typed, nothing autofilled
  await adm.locator('#rpAddRow').click();await adm.wait_for_timeout(200)
  manual='Ручной проект QA '+secrets.token_hex(3)
  await adm.locator(sel(0,'Название проекта')).fill(manual)
  r0=await adm.evaluate(NEW_JS,0)
  ck('manual_name_kept',r0['name']['value']==manual,r0['name'])
  ck('manual_no_autofill',(not r0['dir'] or r0['dir']['value']=='') and (not r0['pocket'] or r0['pocket']['value']==''),r0)
  # pick a completed task: its direction / pocket go into the empty fields
  pick=next((t for t in H['done'] if t['direction']),H['done'][0]);report['picked']=pick
  await adm.locator('#rpAddRow').click();await adm.wait_for_timeout(200)
  await adm.locator(sel(0,'Название проекта')).fill(pick['name'])
  r1=await adm.evaluate(NEW_JS,0);report['picked_row']=r1
  ck('pick_done_name',r1['name']['value']==pick['name'],r1['name'])
  if pick['direction']:ck('pick_done_direction_autofill',r1['dir'] and r1['dir']['value']==exp_fill('direction',pick['direction']),r1['dir'] and r1['dir']['value'])
  if pick['pocket']:ck('pick_done_pocket_autofill',r1['pocket'] and r1['pocket']['value']==exp_fill('pocket',pick['pocket']),r1['pocket'] and r1['pocket']['value'])
  ck('pick_no_foreign_options',only_dict(r1['dir'],'direction') and only_dict(r1['pocket'],'pocket'))
  await snap(adm,'admin_classic_light_pick')
  # keep only the eval row (n=2 now), set its quarter, save
  for _ in range(2):
   await adm.locator('#ratingProjects tr.rp-new[data-n="0"] .rp-rowdel').click();await adm.wait_for_timeout(150)
  r=await adm.evaluate(NEW_JS,0);ck('only_eval_row_left',r and r['name']['value']==x['name'],r)
  q=adm.locator(sel(0,'Квартал'))
  if await q.count():
   if (await q.evaluate('e=>e.tagName'))=='SELECT':await q.select_option(index=1)
   else:await q.fill(D['quarters'][0] if D.get('quarters') else 'Зима 2027')
  async with adm.expect_response(lambda rs:'/api/plugins/rating/edit/projects' in rs.url,timeout=20000) as rinfo:
   await adm.locator('#rpEditSave').click()
  res=await (await rinfo.value).json();ck('save_ok',bool(res.get('success')),res)
  await adm.wait_for_function("()=>{const b=document.getElementById('rpEvalBar');return b&&b.querySelector('[data-eval-go]')}",timeout=20000)
  await adm.wait_for_timeout(400)
  D2=await api(adm,'data');x2=next(t for t in D2['task_hints']['eval'] if t['id']==x['id'])
  ck('after_save_in_table',x2['in_table'] and x2['row_pos'] is not None,x2)
  ck('after_save_not_in_done',x['id'] not in [t['id'] for t in D2['task_hints']['done']])
  b2=await adm.evaluate(BAR_JS);report['bar_after']={k:v for k,v in b2.items() if k!='options'}
  ck('row_highlighted',b2['rows']>=1 and '⚑ Оценка ТБ' in ''.join(b2['tags']),{k:b2[k] for k in ('rows','tags')})
  al=await adm.evaluate(ALIGN_JS);report['eval_align']=al
  ck('eval_row_number_aligned',al['dx'] is not None and al['dx']<=4,al)
  ck('eval_row_number_top_aligned',al['dy'] is not None and al['dy']<=4,al)
  gi=next(i for i,t in enumerate(D2['task_hints']['eval']) if t['id']==x['id'])
  await adm.locator('#rpEvalBar [data-eval-go="%d"]'%gi).click();await adm.wait_for_timeout(250)
  fl=await adm.evaluate("()=>{const tr=document.querySelector('#ratingProjects tr.rp-eval-flash');if(!tr)return null;const r=tr.getBoundingClientRect(),s=document.getElementById('ratingProjectsScroll').getBoundingClientRect();return {in_view:r.top>=s.top-1&&r.bottom<=s.bottom+1}}")
  ck('go_scrolls_to_row',bool(fl) and fl['in_view'],fl)
  # flash = one frame around the row: no per-cell outline (vertical lines between cells)
  fo=await adm.evaluate("()=>{const tds=[...document.querySelectorAll('#ratingProjects tr.rp-eval-flash > td')];return tds.map(td=>{const c=getComputedStyle(td);return {o:c.outlineStyle,bs:c.boxShadow}})}")
  ck('flash_single_frame',bool(fo) and all(c['o']=='none' for c in fo) and all(c['bs']!='none' for c in fo),fo[:3] if fo else fo)
  await snap(adm,'admin_classic_light_after_save')
  await ctx.close()
  for skin,theme in (('classic','dark'),('new','light'),('new','dark')):
   c2,pg=await login(browser,'admin',skin=skin,theme=theme)
   bb=await pg.evaluate(BAR_JS);ck('matrix_%s_%s_bar'%(skin,theme),bb['visible'] and bb['rows']>=1,{k:bb[k] for k in ('visible','rows','items')})
   await pg.locator('#rpEvalBar [data-eval-go]').first.click();await pg.wait_for_timeout(250)
   await snap(pg,'admin_%s_%s_bar'%(skin,theme));await c2.close()
  sctx,sp=await login(browser,'superadmin',open_tab=False)
  S=await api(sp,'data');ck('superadmin_has_hints',bool(S.get('task_hints')) and len(S['task_hints']['eval'])==len(exp_eval))
  ids=[y['id'] for y in (S.get('approvals') or {}).get('pending',[])]
  res=await api(sp,'approvals/decide',{'version':S['version'],'ids':ids,'decision':'approve','reason':''})
  ck('superadmin_published',bool(res.get('success')),{k:res.get(k) for k in ('success','error')});await sctx.close()
  for role in ('user','guest'):
   c3,pg=await login(browser,role,skin='new',theme='light',open_tab=False)
   V=await api(pg,'data');ck(role+'_api_no_hints','task_hints' not in V and V.get('success'),sorted(V.keys())[:30])
   await open_tab(pg);bb=await pg.evaluate(BAR_JS)
   ck(role+'_no_bar_no_highlight',not bb['visible'] and bb['rows']==0 and not bb['options'],{k:bb[k] for k in ('visible','rows')})
   await snap(pg,role+'_new_light');await c3.close()
  ck('no_js_errors',not report.get('js_errors'),report.get('js_errors'))
  unexpected=[e for e in report.get('console_errors',[]) if '403' not in e]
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
