"""П.1 бэклога (Роман 25.12.2026) live Flask/Chromium: правка ячеек «Карты проверок» как в Excel + широкий «Комментарий»
+ компактные кнопки-«чипы» редакторов («▦ Редактировать», «⚖ Нагрузка ТБ», «✎ Корректировать нагрузку»).
Сценарий (classic/light и new/dark, 1440): ▦ Редактировать → Enter/набор/двойной щелчок/Alt+Enter/Tab/стрелки/Esc → черновик
подсвечен, БД не меняется → «✓ Сохранить (N)» одним POST /api/tracker/map/fields/batch → БД; «Отмена» сбрасывает; чужая правка
→ 409, черновик остаётся; переход на другую вкладку спрашивает подтверждение; строка в режиме правки не открывает карточку;
сессии «Редактировать» и «Корректировать нагрузку» взаимоисключающие. Комментарий гибкий: 400 px на широком экране, на 1440 ужимается (≥240 px) так, что нет горизонтальной прокрутки; 4 предложения видны целиком; столбцы дат узкие (перенос заголовка).
Run with TRACKER_WORKSPACE, TRACKER_TEST_SOURCE_DB, TRACKER_TEST_OUTPUT (STAGE_CORE — другой код для негатива); noshot без PNG.
"""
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
TID='p12_t';NAME='P12 правка карты как в Excel'
COMMENT=('01.12.2026 — Первое предложение комментария о ходе проверки и составе участников. Второе предложение уточняет сроки '
         'и порядок согласования с банком. Третье предложение описывает основные замечания по моделям. Четвёртое предложение '
         'фиксирует дальнейшие шаги куратора.')
YEAR=int(DAY[:4])
PK=(db.query_one('SELECT name FROM pockets WHERE direction=? AND is_active=1 AND year=? ORDER BY name LIMIT 1',('корпоративная',YEAR)) or {}).get('name')
bank=db.query('SELECT * FROM departments ORDER BY id LIMIT 1')[0]['id']
db.exec('INSERT INTO tasks(id,name,status,task_kind,task_type,start_date,deadline,map_status,map_plan_end,lead_department,created_at,curator,folder) '
        'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',(TID,NAME,'active','audit','корпоративная',DAY,(TODAY+timedelta(days=60)).isoformat(),'Проверка',
        (TODAY+timedelta(days=20)).isoformat(),bank,DAY,'Куратор1',COMMENT))
db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,100)',(TID,bank))
def reset():
 db.exec("UPDATE tasks SET name=?,km='',final_doc_no='',pocket='',curator='Куратор1',folder=? WHERE id=?",(NAME,COMMENT,TID))
def row():return db.query_one('SELECT * FROM tasks WHERE id=?',(TID,))
from auth import hash_kody
db.user_create('p12_ui',hash_kody('test-only'),'admin','P12 UI','')
@app.route('/__test_login')
def login():
 from flask import session
 session['uid']=db.query_one("SELECT id FROM users WHERE username='p12_ui'")['id'];return 'ok'
from werkzeug.serving import make_server
srv=make_server('127.0.0.1',0,app,threaded=True);threading.Thread(target=srv.serve_forever,daemon=True).start();BASE='http://127.0.0.1:'+str(srv.server_port)
from playwright.async_api import async_playwright
report={'checks':{},'screenshots':[],'errors':[],'console_errors':[],'dialogs':[],'measure':{},'source_sha256':sha,'pocket':PK}
def ck(k,ok,info=None):
 report['checks'][k]={'ok':bool(ok),'info':info}
 if not ok:print('FAIL',k,str(info)[:400],flush=True)
async def ready(pg):
 await pg.wait_for_load_state('networkidle');await pg.evaluate('document.fonts.ready');await pg.wait_for_timeout(250)
async def eshot(pg,name,sel):
 if 'noshot' in sys.argv:return
 await ready(pg);p=OUT/(name+'.png');await pg.locator(sel).screenshot(path=str(p));report['screenshots'].append(str(p.relative_to(W)))
async def shot(pg,name,clip=None):
 if 'noshot' in sys.argv:return
 await ready(pg);p=OUT/(name+'.png');await pg.screenshot(path=str(p),clip=clip);report['screenshots'].append(str(p.relative_to(W)))
R='.kp-row[data-id="'+TID+'"]'
def cell(col):return R+' td[data-fe="'+col+'"]'
CHIP_JS="""ids=>ids.map(id=>{const b=document.getElementById(id);if(!b)return {id,missing:true};const r=b.getBoundingClientRect(),s=getComputedStyle(b);
 return {id,vis:!b.hidden&&r.width>0,h:Math.round(r.height*10)/10,w:Math.round(r.width),fs:s.fontSize,br:parseFloat(s.borderTopLeftRadius),fw:s.fontWeight,text:b.textContent.trim(),dis:b.disabled}})"""
ACT_JS="""()=>{const a=document.activeElement;return a?{fe:a.getAttribute('data-fe'),tag:a.tagName,row:(a.closest('tr')||{getAttribute:()=>null}).getAttribute('data-id'),cls:a.className}:null}"""
async def txt(pg,sel):return (await pg.locator(sel).inner_text()).strip()
async def focus(pg,col):
 await pg.evaluate("s=>{const e=document.querySelector(s);e.scrollIntoView({block:'center'});e.focus()}",cell(col))
async def main():
 async with async_playwright() as pw:
  br=await pw.chromium.launch(headless=True,args=['--no-sandbox'])
  for skin,theme in [('classic','light'),('new','dark')]:
   tag=skin+'_'+theme;reset();M=report['measure'].setdefault(tag,{})
   ctx=await br.new_context(viewport={'width':1440,'height':900},timezone_id='Europe/Samara',locale='ru-RU')
   await ctx.add_init_script('localStorage.setItem("reestr_ui_skin",'+json.dumps(skin)+');localStorage.setItem("reestr_tracker_theme",'+json.dumps(theme)+')')
   pg=await ctx.new_page();pg.set_default_timeout(15000)
   pg.on('dialog',lambda d:(report['dialogs'].append(d.message[:120]),asyncio.ensure_future(d.accept())))
   pg.on('pageerror',lambda e:report['errors'].append(str(e)))
   pg.on('console',lambda m:report['console_errors'].append(m.text) if m.type=='error' and '409' not in m.text else None)
   await pg.goto(BASE+'/__test_login');await pg.goto(BASE+'/',wait_until='networkidle')
   await pg.locator('[data-tab="tasks"]').first.click();await ready(pg)
   await pg.wait_for_selector(R)
   # 0) кнопки-чипы и ширина «Комментария»
   ch=await pg.evaluate(CHIP_JS,['kpFeEditBtn','kpLoadBtn','kpColsBtn']);M['chips0']=ch
   fe,ld,cols=ch
   ck(tag+'_chip_edit_visible',fe.get('vis') and 'Редактировать' in fe.get('text',''),fe)
   ck(tag+'_chips_small',fe.get('h',99)<=26.5 and ld.get('h',99)<=26.5 and fe.get('fs')=='12px' and ld.get('fs')=='12px' and cols.get('h',0)>=29.5,ch)
   ck(tag+'_chips_pill',fe.get('br',0)>=12 and ld.get('br',0)>=12,ch)
   # ждём завершения подгонки так, как её видит пользователь (до 3 с); если не сойдётся — проверка ниже упадёт
   try: await pg.wait_for_function("()=>{const b=document.getElementById('tasksFullList');const t=b&&b.querySelector('table.kp-table');return !!t&&Math.max(b.scrollWidth,Math.ceil(t.getBoundingClientRect().width))<=b.clientWidth}",timeout=3000)
   except Exception: pass
   cm=await pg.evaluate("""s=>{const td=document.querySelector(s+' td.kp-comment');const r=td.getBoundingClientRect();const box=document.getElementById('tasksFullList');
     return {w:Math.round(r.width),h:Math.round(r.height),cut:!!td.querySelector('[data-kp-open]'),text:td.innerText,ws:getComputedStyle(td).whiteSpace,
       overflow:box?box.scrollWidth>box.clientWidth+1:null,tableW:Math.round(td.closest('table').getBoundingClientRect().width)}}""",R)
   M['comment']=cm
   ck(tag+'_comment_flex_1440',240<=cm['w']<=400,cm)
   ck(tag+'_no_hscroll_1440',cm['overflow'] is False,cm)
   dc=await pg.evaluate("""()=>{const q=s=>document.querySelector('#tasksFullList table.kp-table thead th.'+s);const pe=q('kp-th-planend'),dy=q('kp-th-days');
     return {planend:pe&&Math.round(pe.getBoundingClientRect().width),days:dy&&Math.round(dy.getBoundingClientRect().width),shy:pe?pe.innerHTML.includes('\u00ad'):null,
       hy:pe?getComputedStyle(pe.querySelector('.kp-hbtn')).hyphens:null,attr:document.getElementById('tasksFullList').getAttribute('data-kp-cmt-w')}}""")
   M['date_cols']=dc
   ck(tag+'_date_cols_narrow',bool(dc['planend'] and dc['planend']<=112 and dc['days'] and dc['days']<=112 and dc['hy']=='manual'),dc)  # п.15: подпись «Дата план. заверш.» без мягких переносов
   CW="s=>{const td=document.querySelector(s+' td.kp-comment');const b=document.getElementById('tasksFullList');return {w:Math.round(td.getBoundingClientRect().width),overflow:b.scrollWidth>b.clientWidth+1}}"
   await pg.set_viewport_size({'width':1920,'height':900});await pg.wait_for_timeout(600)
   wd=await pg.evaluate(CW,R);M['comment_1920']=wd
   ck(tag+'_comment_400_wide_screen',399<=wd['w']<=401 and not wd['overflow'],wd)
   await pg.set_viewport_size({'width':1440,'height':900});await pg.wait_for_timeout(600)
   bk=await pg.evaluate(CW,R);M['comment_back_1440']=bk
   ck(tag+'_comment_shrinks_on_resize',abs(bk['w']-cm['w'])<=2 and not bk['overflow'],{'before':cm['w'],'after':bk})
   ck(tag+'_comment_4_sentences_full',not cm['cut'] and 'Четвёртое предложение фиксирует дальнейшие шаги куратора.' in cm['text'],cm)
   await pg.locator(R).scroll_into_view_if_needed();await shot(pg,'map_comment_'+tag)
   tb=await pg.locator('#kpTools').bounding_box()
   await eshot(pg,'toolbar_'+tag,'#kpTools')
   # 1) вход в режим правки
   await pg.locator('#kpFeEditBtn').click();await pg.wait_for_selector('.kp-table.kp-fe-on')
   st=await pg.evaluate("""()=>({n:document.querySelectorAll('td[data-fe]').length,save:!document.getElementById('kpFeSaveBtn').hidden,cancel:!document.getElementById('kpFeCancelBtn').hidden,
     edit:!document.getElementById('kpFeEditBtn').hidden,ldbtn:document.getElementById('kpLoadBtn').disabled})""")
   ck(tag+'_session_on',st['n']>0 and st['save'] and st['cancel'] and not st['edit'] and not st['ldbtn'],st)  # п.14: «Банки» доступны в режиме правки
   cols_in_row=await pg.evaluate("s=>[...document.querySelectorAll(s+' td[data-fe]')].map(x=>x.getAttribute('data-fe'))",R)
   ck(tag+'_editable_cols',cols_in_row==['name','pocket','cur','comment','km','fdoc'],cols_in_row)
   ck(tag+'_lead_parts_type_readonly',await pg.locator(R+' td.kp-lead[data-fe], '+R+' td.kp-parts[data-fe], '+R+' td.kp-type[data-fe]').count()==0)
   # 2) Enter → ввод → Tab: переход вправо, черновик подсвечен, БД не тронута
   await focus(pg,'name');await pg.keyboard.press('Enter')
   await pg.locator(cell('name')+' input.kp-fe-inp').fill('P12 новое имя');await pg.keyboard.press('Tab')
   a=await pg.evaluate(ACT_JS)
   ck(tag+'_tab_moves_right',a and a['fe']=='pocket' and a['row']==TID,a)
   ck(tag+'_name_draft',await pg.locator(cell('name')+'.kp-fe-dirty').count()==1 and 'P12 новое имя' in await txt(pg,cell('name')))
   ck(tag+'_db_untouched_after_draft',row()['name']==NAME,row()['name'])
   # 3) набор с клавиатуры открывает ячейку (как Excel), Enter — вниз
   await focus(pg,'km');await pg.keyboard.type('12-34567');await pg.keyboard.press('Enter')
   ck(tag+'_typing_opens_and_commits',(await txt(pg,cell('km')))=='12-34567' and await pg.locator(cell('km')+'.kp-fe-dirty').count()==1,await txt(pg,cell('km')))
   a=await pg.evaluate(ACT_JS);ck(tag+'_enter_moves_down',a and a['fe']=='km' and a['row']!=TID,a)
   # 4) неверный КМ: ячейка не закрывается, Esc отменяет правку ячейки
   await focus(pg,'km');await pg.keyboard.press('Enter');await pg.locator(cell('km')+' input').fill('123');await pg.keyboard.press('Enter')
   ck(tag+'_bad_km_kept_open',await pg.locator(cell('km')+' input.kp-fe-inp.bad').count()==1)
   await pg.keyboard.press('Escape')
   ck(tag+'_esc_restores_cell',await pg.locator(cell('km')+' input').count()==0 and (await txt(pg,cell('km')))=='12-34567',await txt(pg,cell('km')))
   # 5) двойной щелчок по «Комментарию», Alt+Enter — новая строка, Enter — сохранить в черновик
   await pg.evaluate("s=>document.querySelector(s).scrollIntoView({block:'center'})",cell('comment'))
   await pg.locator(cell('comment')).dblclick();await pg.wait_for_selector(cell('comment')+' textarea.kp-fe-inp')
   ta=await pg.evaluate("s=>{const t=document.querySelector(s+' textarea');const r=t.getBoundingClientRect();const td=t.closest('td'),cs=getComputedStyle(td);const cw=td.getBoundingClientRect().width-parseFloat(cs.paddingLeft)-parseFloat(cs.paddingRight)-parseFloat(cs.borderLeftWidth)-parseFloat(cs.borderRightWidth);return {w:Math.round(r.width),h:Math.round(r.height),td:Math.round(td.getBoundingClientRect().width),tdContent:Math.round(cw),focus:document.activeElement===t}}",cell('comment'))
   M['textarea']=ta;ck(tag+'_comment_textarea',ta['focus'] and ta['w']>=ta['tdContent']-2 and ta['w']>=200 and ta['h']>=96,ta)
   await pg.keyboard.press('Alt+Enter');await pg.keyboard.type('Пятое предложение.')
   tg=await pg.evaluate("s=>{const t=document.querySelector(s+' textarea');return {sh:t.scrollHeight,ch:t.clientHeight,h:Math.round(t.getBoundingClientRect().height)}}",cell('comment'))
   M['textarea_grow']=tg;ck(tag+'_comment_textarea_autogrow',tg['sh']<=tg['ch']+2 and tg['h']>104,tg)
   await shot(pg,'edit_textarea_'+tag)
   await pg.keyboard.press('Enter')
   ct=await txt(pg,cell('comment'));ck(tag+'_comment_draft',ct.endswith('Пятое предложение.') and '\n' in ct,ct[-80:])
   # 6) списки: Куратор ЦА (Enter), Карман (Tab)
   await focus(pg,'cur');await pg.keyboard.press('Enter');s=pg.locator(cell('cur')+' select.kp-fe-inp')
   opts=await s.evaluate('e=>[...e.options].map(o=>o.value)');ck(tag+'_curator_options',('Куратор2' in opts) and ('Куратор1' in opts),opts[:12])
   await s.select_option('Куратор2');await s.focus();await pg.keyboard.press('Enter')
   ck(tag+'_curator_draft',(await txt(pg,cell('cur')))=='Куратор2',await txt(pg,cell('cur')))
   if PK:
    await focus(pg,'pocket');await pg.keyboard.press('Enter');s=pg.locator(cell('pocket')+' select.kp-fe-inp')
    popts=await s.evaluate('e=>[...e.options].map(o=>o.value)');ck(tag+'_pocket_options',popts[0]=='' and PK in popts,popts)
    await s.select_option(PK);await s.focus();await pg.keyboard.press('Tab')
    ck(tag+'_pocket_draft',PK in await txt(pg,cell('pocket')),await txt(pg,cell('pocket')))
   # 7) щелчок по строке в режиме правки не открывает карточку
   await pg.locator(R+' td.kp-dir').click();await pg.wait_for_timeout(400)
   ck(tag+'_row_click_no_card',await pg.locator('#taskModal.active').count()==0)
   n=5 if PK else 4
   sv=await pg.evaluate(CHIP_JS,['kpFeSaveBtn','kpFeCancelBtn']);M['save_chip']=sv
   sbg=await pg.evaluate("()=>{const c=getComputedStyle(document.getElementById('kpFeSaveBtn'));return [c.backgroundColor,c.color]}")
   ck(tag+'_save_chip_contrast',sbg==['rgb(46, 125, 50)','rgb(255, 255, 255)'],sbg)
   ck(tag+'_save_count',str(n) in sv[0]['text'] and sv[0]['h']<=26.5,sv)
   ck(tag+'_db_untouched_before_save',row()['name']==NAME and row()['km']=='' and row()['curator']=='Куратор1')
   await pg.locator(R).scroll_into_view_if_needed();await shot(pg,'edit_session_'+tag)
   # 8) Сохранить: один запрос, всё в БД
   async with pg.expect_response(lambda r:'/api/tracker/map/edit/batch' in r.url) as resp:
    await pg.locator('#kpFeSaveBtn').click()
   rr=await resp.value;body=json.loads(rr.request.post_data or '{}')
   ck(tag+'_one_request',rr.status==200 and len(body.get('fields',[]))==1 and len(body['fields'][0]['fields'])==n and not body.get('loads'),{'st':rr.status,'body':body})
   await pg.wait_for_selector('.kp-table:not(.kp-fe-on)');await ready(pg)
   x=row()
   ck(tag+'_db_saved',x['name']=='P12 новое имя' and x['km']=='12-34567' and x['curator']=='Куратор2' and (x['pocket']==PK if PK else True),{k:x[k] for k in ('name','km','curator','pocket')})
   fl=x['folder'].split('\n');ck(tag+'_db_comment_dated',len(fl)==2 and fl[0]==COMMENT and re.match(r'^\d{2}\.\d{2}\.\d{4} — Пятое предложение\.$',fl[1]),fl)
   aud=db.query("SELECT details FROM audit_log WHERE entity='task' AND entity_id=? AND kind='update' ORDER BY id DESC LIMIT 1",(TID,))
   ck(tag+'_history',aud and json.loads(aud[0]['details']).get('source')=='map_inline',aud and aud[0]['details'][:200])
   ck(tag+'_session_closed',await pg.locator('#kpFeEditBtn').is_visible() and not await pg.locator('#kpFeSaveBtn').is_visible())
   ck(tag+'_map_shows_saved','P12 новое имя' in await txt(pg,R+' td.kp-name') and (await txt(pg,R+' td.kp-km'))=='12-34567')
   await pg.locator(R).scroll_into_view_if_needed();await shot(pg,'map_saved_'+tag)
   # 9) Отмена сбрасывает черновик
   await pg.locator('#kpFeEditBtn').click();await focus(pg,'name');await pg.keyboard.press('Enter')
   await pg.locator(cell('name')+' input').fill('Не сохранять');await pg.keyboard.press('Enter')
   await pg.locator('#kpFeCancelBtn').click();await pg.wait_for_selector('.kp-table:not(.kp-fe-on)')
   ck(tag+'_cancel_reverts','P12 новое имя' in await txt(pg,R+' td.kp-name') and row()['name']=='P12 новое имя',await txt(pg,R+' td.kp-name'))
   # 10) чужая правка → 409, черновик остаётся
   await pg.locator('#kpFeEditBtn').click();await focus(pg,'name');await pg.keyboard.press('Enter')
   await pg.locator(cell('name')+' input').fill('Конфликт');await pg.keyboard.press('Enter')
   db.exec("UPDATE tasks SET name='Внешняя правка' WHERE id=?",(TID,))
   async with pg.expect_response(lambda r:'/api/tracker/map/edit/batch' in r.url) as resp:
    await pg.locator('#kpFeSaveBtn').click()
   rr=await resp.value;await pg.wait_for_timeout(300)
   ck(tag+'_conflict_409',rr.status==409 and row()['name']=='Внешняя правка',rr.status)
   ck(tag+'_conflict_draft_kept',await pg.locator('.kp-table.kp-fe-on').count()==1 and await pg.locator(cell('name')+'.kp-fe-dirty').count()==1 and 'Конфликт' in await txt(pg,cell('name')))
   await pg.locator('#kpFeCancelBtn').click()
   # 11) уход на другую вкладку с несохранёнными правками — подтверждение
   await pg.locator('#kpFeEditBtn').click();await focus(pg,'fdoc');await pg.keyboard.type('Док 1');await pg.keyboard.press('Enter')
   nd=len(report['dialogs'])
   # вкладка внутри страницы («Завершенные»): «Текущая загрузка» уводит на /plugins/gantt/ и обратной вкладки там нет
   await pg.locator('.tracker-tab[data-tab="completed"]').first.click();await pg.wait_for_timeout(400)
   ck(tag+'_leave_confirm',any('несохранённые правки карты' in d for d in report['dialogs'][nd:]),report['dialogs'][nd:])
   ck(tag+'_leave_no_write',row()['final_doc_no']=='',row()['final_doc_no'])
   await pg.locator('[data-tab="tasks"]').first.click();await ready(pg);await pg.wait_for_selector(R)
   ck(tag+'_session_dropped_after_leave',await pg.locator('.kp-table.kp-fe-on').count()==0 and await pg.locator('#kpFeEditBtn').is_visible())
   # 12) п.14: «Банки» (столбцы банков) и общая сессия «Редактировать» — отдельной «Корректировать нагрузку» нет
   async with pg.expect_response(lambda r:'/api/tracker/map/load' in r.url):
    await pg.locator('#kpLoadBtn').click()
   await ready(pg)
   lc=await pg.evaluate(CHIP_JS,['kpLoadBtn','kpFeEditBtn']);M['load_chips']=lc
   ck(tag+'_load_chips_small',lc[0]['h']<=26.5 and lc[1].get('vis') and lc[1]['h']<=26.5 and lc[0]['fs']=='12px' and 'Банки' in lc[0]['text'],lc)
   ck(tag+'_no_separate_load_editor',await pg.locator('#kpLoadEditBtn, #kpLoadSaveBtn, #kpLoadCancelBtn').count()==0)
   await eshot(pg,'toolbar_load_'+tag,'#kpTools')
   await pg.locator('#kpFeEditBtn').click();await pg.wait_for_timeout(300)
   ex=await pg.evaluate("()=>({fe:document.querySelectorAll('.kp-table td[data-fe]').length,ld:document.querySelectorAll('.kp-table td.kp-ld-ed').length,save:!document.getElementById('kpFeSaveBtn').hidden})")
   ck(tag+'_one_session_cells_and_load',ex['fe']>0 and ex['ld']>0 and ex['save'],ex)
   sc=await pg.evaluate(CHIP_JS,['kpFeSaveBtn','kpFeCancelBtn']);M['load_save_chips']=sc
   ck(tag+'_load_save_chips_small',sc[0]['h']<=26.5 and sc[1]['h']<=26.5,sc)
   await eshot(pg,'toolbar_load_edit_'+tag,'#kpTools')
   await pg.locator('#kpFeCancelBtn').click();await pg.wait_for_timeout(400)
   ck(tag+'_fe_back_after_cancel',await pg.locator('#kpFeEditBtn').is_visible() and await pg.locator('.kp-table td.kp-ld-ed').count()==0)
   await pg.locator('#kpLoadBtn').click();await pg.wait_for_timeout(300)
   await ctx.close()
  await br.close()
try:asyncio.run(main())
except Exception:
 import traceback
 report['exception']=traceback.format_exc();print(report['exception'],flush=True)
finally:
 srv.shutdown()
 ck('source_unchanged',hashlib.sha256(SOURCE.read_bytes()).hexdigest()==sha)
 ck('no_js_errors',not report['errors'],report['errors'][:5])
 ck('no_console_errors',not report['console_errors'],report['console_errors'][:5])
 (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=1,default=str))
 shutil.rmtree(C,ignore_errors=True)
 bad=[k for k,v in report['checks'].items() if not v['ok']];print('CHECKS',len(report['checks']),'FAIL',bad,flush=True)
 if bad or report.get('exception'):raise SystemExit(1)
