"""Обновления в окне трекера: значок версии 📦 в шапке, плашка «Доступно обновление» (опрос раз в час), окно
«Обновления» (что нового, установка, откат только с правом), установка патча кнопкой с перезапуском, скрытие плашки ×,
патч не подходит к копии, устаревшая копия: баннер «Чтобы внести изменения, обновите Трекер…» + 409 на запись.
Live app (копия core с release.json 2.0.0), отдельная копия трекера UPDATE_ROOT и папка обновлений с патчем 2.0.0→2.0.1.
Перезапуск сервера имитируется: TESTING считает перезапуски, /api/app/version после установки отдаёт новую версию
через route. classic_light + new_dark 1440. noshot supported."""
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
(C/'release.json').write_text(json.dumps({'version':'2.0.0','files':[]}),encoding='utf-8')
SOURCE=Path(os.environ['TRACKER_TEST_SOURCE_DB']);sha=hashlib.sha256(SOURCE.read_bytes()).hexdigest()
with sqlite3.connect(f'file:{SOURCE}?mode=ro',uri=True) as src,sqlite3.connect(C/'task_tracker.db') as dst:src.backup(dst)
os.chdir(C);sys.path.insert(0,str(C));logging.disable(logging.CRITICAL)
with contextlib.redirect_stdout(io.StringIO()):
 from app import create_app
 app=create_app()
db=app.config['DB']
import patches as pt
V0={'core/mod.py':''.join('line %d\n'%i for i in range(60)).encode(),'core/static/x.js':'var a = 1;\r\n'.encode()}
V1={'core/mod.py':V0['core/mod.py'].replace(b'line 30\n',b'line 30 v1\n'),'core/static/x.js':'var a = 2;\r\n'.encode(),'core/new.py':'N = 1\n'.encode()}
NOTES=['Карта проверок: окно «Как пользоваться»','Обновления: плашка и установка кнопкой','Исправлена подсветка просроченных этапов']
ROOT=OUT/'copy';SHARE=OUT/'share'
def reset_copy():
 shutil.rmtree(ROOT,ignore_errors=True);shutil.rmtree(SHARE,ignore_errors=True);ROOT.mkdir(parents=True);SHARE.mkdir(parents=True)
 for rel,b in V0.items():
  p=ROOT.joinpath(*rel.split('/'));p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b)
 (ROOT/'core'/'release.json').write_text(json.dumps({'version':'2.0.0','files':sorted(list(V0)+[pt.RELEASE_REL]),'sha256':{k:pt.sha256(v) for k,v in V0.items()}}),encoding='utf-8')
 p=pt.build_patch('2.0.0','2.0.1',V0,V1,notes=NOTES);(SHARE/pt.patch_name(p)).write_text(pt.dump_patch(p),encoding='utf-8')
 db.set_setting('app.min_version','2.0.0')
app.config.update(TESTING=True,UPDATE_ROOT=str(ROOT),UPDATE_FOLDER=str(SHARE),UPDATE_RESTART_CODE='75')
from auth import hash_kody
db.user_create('up_sa',hash_kody('test-only'),'superadmin','UP Super','')
db.user_create('up_u',hash_kody('test-only'),'user','UP User','')
@app.route('/__test_login')
def login():
 from flask import session,request
 session['uid']=db.query_one('SELECT id FROM users WHERE username=?',(request.args.get('u','up_sa'),))['id'];return 'ok'
from werkzeug.serving import make_server
srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start();BASE='http://127.0.0.1:'+str(srv.server_port)
from playwright.async_api import async_playwright
report={'checks':{},'screenshots':[],'errors':[],'console_errors':[],'bad_responses':[],'measure':{},'source_sha256':sha}
EXPECTED_BAD=[]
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
INTERVALS="()=>{window.__ivs=[];const o=window.setInterval;window.setInterval=function(f,ms){window.__ivs.push(ms);return o.apply(this,arguments)}}"
HEAD="""()=>{const b=document.getElementById('trkVersionBadge'),h=document.querySelector('.tracker-header'),bar=document.getElementById('trkUpdBar');
 const r=e=>{if(!e)return null;const x=e.getBoundingClientRect();return {x:Math.round(x.x),y:Math.round(x.y),w:Math.round(x.width),h:Math.round(x.height),r:Math.round(x.right),b:Math.round(x.bottom)}};
 const sib=b?[...b.parentElement.children].filter(e=>e!==b&&e.offsetParent).map(e=>r(e)):[];
 const ov=b?sib.filter(s=>!(s.r<=r(b).x||s.x>=r(b).r||s.b<=r(b).y||s.y>=r(b).b)).length:0;
 const dot=document.getElementById('trkVersionDot');
 return {badge:!!b,text:b?b.innerText.replace(/\\s+/g,' ').trim():'',inHeader:!!(b&&h&&h.contains(b)),rb:r(b),rh:r(h),overlap:ov,
  dot:!!(dot&&dot.style.display!=='none'&&dot.offsetParent),cls:b?b.className:'',bar:!!bar,barText:bar?bar.innerText.replace(/\\s+/g,' ').trim():'',rbar:r(bar),
  hovf:document.documentElement.scrollWidth>innerWidth+1,ivs:window.__ivs||[]}}"""
BOX="""()=>{const ov=document.getElementById('updOv');if(!ov)return {open:false};const b=ov.querySelector('.dash-help-box'),r=b.getBoundingClientRect();
 return {open:true,w:Math.round(r.width),h:Math.round(r.height),inview:r.left>=0&&r.top>=0&&r.right<=innerWidth&&r.bottom<=innerHeight,
  hovf:b.scrollWidth>b.clientWidth+1,title:(ov.querySelector('h3')||{}).innerText,text:b.innerText,
  btns:[...ov.querySelectorAll('#updActs button')].map(x=>x.id+':'+x.innerText.trim()+(x.disabled?':dis':''))}}"""
CONTRAST="""(sel)=>{function rgb(s){const m=s.match(/[\\d.]+/g);return m?m.map(Number):[0,0,0,0]}
 function L(c){const f=v=>{v/=255;return v<=.03928?v/12.92:Math.pow((v+.055)/1.055,2.4)};return .2126*f(c[0])+.7152*f(c[1])+.0722*f(c[2])}
 function bg(e){while(e){const cs=getComputedStyle(e),gi=cs.backgroundImage;if(gi&&gi.indexOf('gradient')>=0){const g=gi.match(/rgba?\\([^)]*\\)/);if(g)return rgb(g[0])}const c=rgb(cs.backgroundColor);if(c.length<4||c[3]>0.5)return c;e=e.parentElement}return [255,255,255]}
 return [...document.querySelectorAll(sel)].filter(e=>e.offsetParent&&e.innerText.trim()).slice(0,40).map(e=>{const a=L(rgb(getComputedStyle(e).color)),b=L(bg(e));return {t:e.innerText.slice(0,24),cr:Math.round(((Math.max(a,b)+.05)/(Math.min(a,b)+.05))*100)/100}})}"""
def mincr(cr):return min([x['cr'] for x in cr] or [0])
async def open_page(b,theme,user,ver_after=None):
 skin,th=theme.split('_')
 ctx=await b.new_context(viewport={'width':1440,'height':900})
 pg=await ctx.new_page();pg.set_default_timeout(15000)
 pg.on('pageerror',lambda e:report['errors'].append(str(e)))
 pg.on('console',lambda m:m.type=='error' and report['console_errors'].append(m.text))
 pg.on('response',lambda r:r.status>=400 and report['bad_responses'].append([r.status,r.url.split('?')[0][-60:]]))
 pg.on('dialog',lambda d:asyncio.ensure_future(d.accept()))
 await pg.add_init_script("try{localStorage.setItem('map.help.hide','1');localStorage.setItem('reestr_ui_skin',%s);localStorage.setItem('reestr_tracker_theme',%s)}catch(e){};(%s)()"%(json.dumps(skin),json.dumps(th),INTERVALS))
 await pg.goto(BASE+'/__test_login?u='+user);await pg.goto(BASE+'/',wait_until='networkidle')
 return ctx,pg
async def wait_check(pg):
 await pg.wait_for_function("()=>{const v=document.getElementById('trkVersionNum');return v&&v.textContent!=='—'}",timeout=10000);await pg.wait_for_timeout(250)
async def fake_version(pg,v):
 async def h(rt):await rt.fulfill(status=200,content_type='application/json',body=json.dumps({'success':True,'version':v,'min_version':v,'outdated':False}))
 await pg.route('**/api/app/version',h)
async def main():
 async with async_playwright() as p:
  b=await p.chromium.launch(args=['--no-sandbox'])
  for T in ('classic_light','new_dark'):
   reset_copy();app.config['UPDATE_RESTARTS']=0
   ctx,pg=await open_page(b,T,'up_u')
   ck(T+'_theme_applied',(T.endswith('light'))==await pg.evaluate("()=>document.body.classList.contains('trk-theme-light')"),None)
   await wait_check(pg);h=await pg.evaluate(HEAD);report['measure'][T+'_head']=h
   ck(T+'_badge_in_header',h['badge'] and h['inHeader'] and h['overlap']==0 and not h['hovf'],h)
   ck(T+'_badge_dot',h['dot'] and 'v2.0.0' in h['text'] and 'has-update' in h['cls'],h['text'])
   ck(T+'_bar_shown',h['bar'] and '2.0.1' in h['barText'] and 'у вас 2.0.0' in h['barText'],h['barText'])
   ck(T+'_hourly_poll',3600000 in h['ivs'],h['ivs'])
   cr=await pg.evaluate(CONTRAST,'#trkUpdBar .upd-bar-text, #trkUpdBar button, #trkVersionBadge .tvb-ver');report['measure'][T+'_bar_cr']=cr
   ck(T+'_bar_contrast',mincr(cr)>=4.5,sorted(cr,key=lambda x:x['cr'])[:3])
   await shot(pg,'bar_'+T,None)
   await pg.locator('#trkUpdBarOpen').click();await pg.wait_for_selector('#updOv');await pg.wait_for_timeout(500)
   bx=await pg.evaluate(BOX);report['measure'][T+'_modal']={k:v for k,v in bx.items() if k!='text'}
   ck(T+'_modal_content',bx['open'] and '2.0.0 → 2.0.1' in bx['text'] and all(n in bx['text'] for n in NOTES) and not any(x in bx['text'] for x in ('стабильная','последняя версия','Папка обновлений','следующая проверка')),bx.get('text','')[:300])
   ck(T+'_modal_user_buttons',any(x.startswith('updInstall:Установить 2.0.1') for x in bx['btns']) and not any(x.startswith(('updUndo','updStable')) for x in bx['btns']),bx['btns'])
   ck(T+'_modal_fits',bx['inview'] and not bx['hovf'],[bx['w'],bx['h']])
   cr=await pg.evaluate(CONTRAST,'#updOv h3, #updOv h4, #updOv li, #updOv .upd-muted, #updOv .upd-step-head, #updOv button');report['measure'][T+'_modal_cr']=cr[:6]
   ck(T+'_modal_contrast',mincr(cr)>=4.5,sorted(cr,key=lambda x:x['cr'])[:3])
   await shot(pg,'modal_'+T,'#updOv .dash-help-box')
   # установка → «перезапуск» → перезагрузка на новой версии
   await fake_version(pg,'2.0.1')
   async with pg.expect_navigation(timeout=20000):
    await pg.locator('#updInstall').click()
   await pg.wait_for_load_state('networkidle')
   ck(T+'_installed_files',(ROOT/'core'/'mod.py').read_bytes()==V1['core/mod.py'] and (ROOT/'core'/'new.py').exists() and pt.installed_version(ROOT)=='2.0.1',pt.installed_version(ROOT))
   ck(T+'_restart_requested',app.config.get('UPDATE_RESTARTS')==1,app.config.get('UPDATE_RESTARTS'))
   await wait_check(pg);h2=await pg.evaluate(HEAD)
   ck(T+'_after_install_no_bar',not h2['bar'] and not h2['dot'] and 'v2.0.1' in h2['text'],h2['text'])
   await ctx.close()
   # суперадмин: история и откат
   ctx,pg=await open_page(b,T,'up_sa');await wait_check(pg)
   await pg.locator('#trkVersionBadge').click();await pg.wait_for_selector('#updOv');await pg.wait_for_timeout(500)
   bx=await pg.evaluate(BOX)
   ck(T+'_admin_history',bx['open'] and 'Установленные патчи' in bx['text'] and '2.0.0 → 2.0.1' in bx['text'] and 'последняя версия' not in bx['text'] and 'START.bat заново' in bx['text'] and any(x.startswith('updUndo:↶ Вернуть 2.0.0') for x in bx['btns']),[bx['btns'],bx['text'][:200]])
   await shot(pg,'modal_admin_'+T,'#updOv .dash-help-box')
   await fake_version(pg,'2.0.0')
   async with pg.expect_navigation(timeout=20000):
    await pg.locator('#updUndo').click()
   await pg.wait_for_load_state('networkidle')
   ck(T+'_rollback_files',(ROOT/'core'/'mod.py').read_bytes()==V0['core/mod.py'] and not (ROOT/'core'/'new.py').exists() and pt.installed_version(ROOT)=='2.0.0',pt.installed_version(ROOT))
   await wait_check(pg);h3=await pg.evaluate(HEAD)
   ck(T+'_bar_back_after_rollback',h3['bar'] and h3['dot'],h3['barText'])
   # × скрывает плашку до следующей версии, точка остаётся
   await pg.locator('#trkUpdBarHide').click();await pg.wait_for_timeout(200)
   await pg.reload(wait_until='networkidle');await wait_check(pg);h4=await pg.evaluate(HEAD)
   ck(T+'_dismiss_persists',not h4['bar'] and h4['dot'] and await pg.evaluate("()=>localStorage.getItem('updates.bar.hide')")=='2.0.1',h4)
   await ctx.close()
   # патч не подходит: файл копии изменён
   (ROOT/'core'/'mod.py').write_bytes(b'local edit\n')
   ctx,pg=await open_page(b,T,'up_u');await wait_check(pg)
   await pg.locator('#trkVersionBadge').click();await pg.wait_for_selector('#updOv');await pg.wait_for_timeout(500)
   bx=await pg.evaluate(BOX)
   ck(T+'_not_fits',bx['open'] and 'не подходит' in bx['text'] and 'core/mod.py' in bx['text'] and not any(x.startswith('updInstall') for x in bx['btns']),[bx['btns'],bx['text'][:300]])
   ck(T+'_not_fits_untouched',(ROOT/'core'/'mod.py').read_bytes()==b'local edit\n' and pt.installed_version(ROOT)=='2.0.0',None)
   await shot(pg,'modal_notfits_'+T,'#updOv .dash-help-box')
   await ctx.close()
   # устаревшая копия: отметка в БД новее версии live app
   reset_copy();db.set_setting('app.min_version','2.0.1')
   ctx,pg=await open_page(b,T,'up_u');await wait_check(pg)
   ban=await pg.evaluate("()=>{const e=document.getElementById('trkOutdated');return e?{t:e.innerText,btn:!!document.getElementById('trkOutdatedBtn'),n:document.querySelectorAll('#trkOutdated').length,bar:!!document.getElementById('trkUpdBar')}:null}")
   ck(T+'_outdated_banner',ban and 'Чтобы внести изменения, обновите Трекер до актуальной версии' in ban['t'] and ban['btn'] and ban['n']==1 and not ban['bar'] and 'START.bat заново' not in ban['t'],ban)
   r=await pg.evaluate("""async()=>{const t=(window.REESTR_CSRF)||(document.querySelector('meta[name="csrf-token"]')||{}).content;
     const r=await fetch('/api/tracker/responsibles',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':t},body:JSON.stringify({action:'add',name:'UP X'})});return [r.status,await r.json()]}""")
   EXPECTED_BAD.append([409,'/api/tracker/responsibles'])
   ck(T+'_outdated_write_409',r[0]==409 and r[1].get('code')=='outdated_client' and 'обновите Трекер' in r[1].get('error',''),r)
   cr=await pg.evaluate(CONTRAST,'#trkOutdated, #trkOutdatedBtn');ck(T+'_outdated_contrast',mincr(cr)>=4.5,cr)
   await shot(pg,'outdated_'+T,None)
   await pg.locator('#trkOutdatedBtn').click();await pg.wait_for_selector('#updOv');await pg.wait_for_timeout(500)
   bx=await pg.evaluate(BOX);ck(T+'_outdated_btn_opens',bx['open'] and any(x.startswith('updInstall') for x in bx['btns']),bx['btns'])
   await pg.keyboard.press('Escape');await pg.wait_for_timeout(200)
   ck(T+'_esc_closes',not (await pg.evaluate(BOX))['open'],None)
   db.set_setting('app.min_version','2.0.0')
   await ctx.close()
   # 2.0.1: заголовок «🗓 Планируется» во вкладке «Завершенные» (крупнее, фиолетовый, читаемый)
   ctx,pg=await open_page(b,T,'up_sa');await wait_check(pg)
   await pg.locator('.tracker-tab[data-tab="completed"]').click();await pg.wait_for_timeout(600)
   ct=await pg.evaluate("()=>{const e=document.querySelector('#panel-completed .cmp-plan-title');if(!e||!e.offsetParent)return null;const c=getComputedStyle(e),t=getComputedStyle(e.parentElement.querySelector('li')||e.parentElement);return {fs:parseFloat(c.fontSize),fw:c.fontWeight,color:c.color,body:t.color,liFs:parseFloat(t.fontSize)}}")
   report['measure'][T+'_cmp_title']=ct
   ck(T+'_cmp_title_style',ct and ct['fs']>=15.5 and ct['fs']>ct['liFs'] and int(ct['fw'])>=700 and ct['color']!=ct['body'],ct)
   cr=await pg.evaluate(CONTRAST,'#panel-completed .cmp-plan-title');ck(T+'_cmp_title_contrast',mincr(cr)>=4.5,cr)
   await shot(pg,'completed_'+T,'#panel-completed .cmp-plan')
   # 2.0.2: плашка «🚧 Вкладка на этапе разработки» светло-зелёная
   dn=await pg.evaluate("()=>{const e=document.querySelector('#panel-completed .cmp-dev-note');if(!e||!e.offsetParent)return null;const c=getComputedStyle(e);const n=s=>(s.match(/[\\d.]+/g)||[]).map(Number);return {bg:n(c.backgroundColor),bd:n(c.borderTopColor),style:c.borderTopStyle,color:c.color}}")
   report['measure'][T+'_dev_note']=dn
   ck(T+'_dev_note_green',bool(dn) and dn['bg'][1]>dn['bg'][0] and dn['bg'][1]>dn['bg'][2] and dn['bd'][1]>dn['bd'][0] and dn['bd'][1]>dn['bd'][2],dn)
   cr=await pg.evaluate(CONTRAST,'#panel-completed .cmp-dev-note');ck(T+'_dev_note_contrast',mincr(cr)>=4.5,cr)
   await shot(pg,'devnote_'+T,'#panel-completed .cmp-dev-note')
   await ctx.close()
  await b.close()
try:
 asyncio.run(main())
except Exception as e:
 import traceback;report['crash']=traceback.format_exc();ck('stand_completed',False,str(e)[:300])
finally:
 srv.shutdown()
bad=[x for x in report['bad_responses'] if not any(x[0]==e[0] and str(x[1]).split('?')[0].endswith(e[1]) for e in EXPECTED_BAD)]
cons=[m for m in report['console_errors'] if '409' not in m]
ck('no_js_errors',not report['errors'] and not cons and not bad,[report['errors'][:3],cons[:3],bad[:3]])
ck('source_db_unchanged',hashlib.sha256(SOURCE.read_bytes()).hexdigest()==sha,None)
report['fail']=[k for k,v in report['checks'].items() if not v['ok']]
(OUT/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=1))
print('CHECKS',len(report['checks']),'FAIL',report['fail'],flush=True)
