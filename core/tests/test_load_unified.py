"""v1.26: единая нагрузка карточки проверки — Гант, Карта проверок и «Рейтинг и загрузка ТБ» дают одни числа.

Коэффициент банка: баллы «Загрузки ТБ» (map_scores_json из Excel), без них — участники × доля × руководитель.
Ручные правки — одна таблица gantt_task_load_overrides: карта правит текущий этап, Гант — неделю, правка банка на
Ганте раскладывается на его проверки. Просроченный этап карты нагрузки не даёт. Рейтинг на дату — неделя этой даты.
"""
import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import hashlib
import io
import json
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import audit_map_import as amap
from db import TrackerDB, TASK_STAGE_COLS
from plugins import gantt

SOURCE = Path(os.environ.get('TRACKER_TEST_SOURCE_DB', str(CORE.parents[1] / 'patch_dec16/input/task_tracker_new.db'))).resolve()
TODAY = date(2026, 12, 16)   # среда; неделя с 14.12


@pytest.fixture
def db(tmp_path):
    if not SOURCE.is_file():
        pytest.skip(f'Optional source database unavailable: {SOURCE}; set TRACKER_TEST_SOURCE_DB to run live-load regressions')
    before = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
    target = tmp_path / 'real_copy.db'
    with sqlite3.connect(f'file:{SOURCE}?mode=ro', uri=True) as src, sqlite3.connect(target) as dst:
        src.backup(dst)
    store = TrackerDB(target)
    yield store
    store._reset_conn()
    assert hashlib.sha256(SOURCE.read_bytes()).hexdigest() == before



@pytest.fixture
def client(db, tmp_path, monkeypatch):
    import app as backend
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'db_path': db.path, 'secret_key': 'regression-secret'}))
    monkeypatch.setattr(backend, 'CONFIG_PATH', config)
    monkeypatch.setattr(backend, 'TrackerDB', lambda path: db)
    monkeypatch.setattr(backend, '_read_release_version', lambda: '')
    def load_plugins(path, app, store, hooks):
        gantt.register(app, store, hooks)
        return []
    monkeypatch.setattr(backend, 'load_plugins', load_plugins)
    monkeypatch.setattr(amap, 'samara_today', lambda: TODAY)
    app = backend.create_app()
    app.config.update(TESTING=True)
    return app.test_client()


def login(client, uid=1):
    with client.session_transaction() as session:
        session.clear()
        session['uid'] = uid
        session['csrf'] = 'reg-csrf'



MON = '2026-12-14'
IDS = ('u_scores', 'u_parts', 'u_over')


@pytest.fixture
def banks(db, monkeypatch):
    monkeypatch.setattr(amap, 'samara_today', lambda: TODAY)
    import tb_banks
    deps = db.query('SELECT * FROM departments ORDER BY id LIMIT 2')
    b0, b1 = deps[0]['id'], deps[1]['id']
    a0, a1 = tb_banks.dep_abbr(deps[0]), tb_banks.dep_abbr(deps[1])
    ins = ('INSERT INTO tasks (id,name,status,task_kind,task_type,lead_department,start_date,deadline,'
           'stage_проверка_нжя_start,map_status,map_plan_end,map_scores_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)')
    db.exec(ins, ('u_scores', 'Баллы из Excel', 'active', 'audit', 'розничная', b0, '2026-12-01', '2027-01-31',
                  '2026-12-01', 'Проверка', '', json.dumps({a0: 2, a1: 1}, ensure_ascii=False), '2026-12-01 00:00:00'))
    db.exec(ins, ('u_parts', 'Без баллов, по участникам', 'active', 'audit', 'корпоративная', b0, '', '2027-02-01',
                  '', 'Подготовка', '15.01.2027', '', '2026-12-01 00:00:00'))
    db.exec(ins, ('u_over', 'Просроченный этап карты', 'active', 'audit', 'розничная', b0, '', '2027-02-01',
                  '', 'Проверка', '10 дек', '', '2026-12-01 00:00:00'))
    for tid in ('u_scores', 'u_parts', 'u_over'):
        db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,?)', (tid, b0, 100))
        db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,?)', (tid, b1, 50))
    return {'b0': b0, 'b1': b1, 'a0': a0, 'a1': a1}


EXPECTED = {'u_scores': {'a0': 2.0, 'a1': 1.0},          # баллы карты × Проверка 1.0 (участники игнорируются)
            'u_parts': {'a0': 1.05, 'a1': 0.35}}         # (1.0 × корп 1.5 | 0.5) × Подготовка 0.7


def _gantt_week(task, did, mon):
    """Повтор JS: stageAtMonday (крайний этап, week_start) × leadCoef (bank_coefs) + task_overrides."""
    st = None
    for s in reversed(task['stages']):
        if s.get('start') and (s.get('week_start') or s['start']) <= mon <= (s.get('end') or s['start']):
            st = s
            break
    if not st:
        return 0.0
    w = st['weight'] if st.get('weight') is not None else 1
    return w * float(task['bank_coefs'].get(did) or 0)


def _gantt(client):
    login(client)
    r = client.get('/api/plugins/gantt/data?from=2026-12-01&to=2027-02-28&view=week')
    assert r.status_code == 200, r.data[:300]
    return {t['id']: t for t in r.get_json()['tasks']}, r.get_json()


def test_same_numbers_in_gantt_map_rating(db, banks, client):
    ab = {banks['b0']: 'a0', banks['b1']: 'a1'}
    ml = amap.map_load(db, TODAY)
    ll = amap.live_load(db, TODAY)
    cl = {i['id']: i for i in amap.calc_load(db, TODAY.isoformat())['items']}
    gt, _ = _gantt(client)
    for tid, exp in EXPECTED.items():
        got_map = {ab[b]: v['load'] for b, v in ml['tasks'][tid]['banks'].items() if b in ab}
        got_live = {ab[b]: v['load'] for b, v in ll['tasks'][tid]['banks'].items() if b in ab}
        got_rate = {k: round(v, 2) for k, v in cl[tid]['loads'].items()}
        got_rate = {('a0' if k == banks['a0'] else 'a1'): v for k, v in got_rate.items()}
        got_gantt = {ab[b]: round(_gantt_week(gt[tid], b, MON), 2) for b in ab}
        assert got_map == exp, (tid, got_map)
        assert got_live == exp, (tid, got_live)
        assert got_rate == exp, (tid, got_rate)
        assert got_gantt == exp, (tid, got_gantt)
        assert sorted(gt[tid]['dept_ids']) == sorted(ab)


def test_overdue_map_stage_gives_no_load(db, banks, client):
    t = db.query_one("SELECT * FROM tasks WHERE id='u_over'")
    assert amap.map_end(t, TODAY.isoformat()) == '2026-12-10'   # «10 дек» без года -> ближайший год
    assert amap.map_overdue(t, TODAY.isoformat())
    assert not [s for s in amap.load_stages(t, TODAY.isoformat()) if s.get('start')]
    assert 'u_over' not in {i['id'] for i in amap.calc_load(db, TODAY.isoformat())['items']}
    row = amap.map_load(db, TODAY)['tasks']['u_over']
    assert row['overdue'] and all(v['load'] == 0 for v in row['banks'].values())
    gt, _ = _gantt(client)
    if 'u_over' in gt:
        assert gt['u_over']['map_overdue'] and all(_gantt_week(gt['u_over'], b, MON) == 0 for b in (banks['b0'], banks['b1']))


def test_map_editor_writes_shared_overrides_for_current_stage(db, banks, client):
    a0, a1 = banks['a0'], banks['a1']
    before = db.query_one("SELECT map_scores_json FROM tasks WHERE id='u_parts'")['map_scores_json']
    with pytest.raises(amap.MapScoresConflict):
        amap.set_map_scores_batch(db, [{'task_id': 'u_parts', 'scores': {a0: 3}, 'expected_scores': {a0: 9}}],
                                  {'id': 1, 'username': 't'}, today=TODAY)
    res, load = amap.set_map_scores_batch(
        db, [{'task_id': 'u_parts', 'scores': {a0: 3, a1: 0.35}, 'expected_scores': {a0: 1.05, a1: 0.35}}],
        {'id': 1, 'username': 't'}, today=TODAY)
    weeks = [r['week'] for r in db.query("SELECT week FROM gantt_task_load_overrides WHERE task_id='u_parts' "
                                         "AND bank_id=? ORDER BY week", (banks['b0'],))]
    assert weeks[0] == MON and weeks[-1] == '2027-01-11' and len(weeks) == 5   # до конца этапа из карты 15.01
    assert not db.query("SELECT 1 FROM gantt_task_load_overrides WHERE task_id='u_parts' AND bank_id=?", (banks['b1'],))
    assert db.query_one("SELECT map_scores_json FROM tasks WHERE id='u_parts'")['map_scores_json'] == before
    assert load['tasks']['u_parts']['banks'][banks['b0']] == dict(load['tasks']['u_parts']['banks'][banks['b0']], load=3.0, man=True)
    item = {i['id']: i for i in amap.calc_load(db, TODAY.isoformat())['items']}['u_parts']
    assert round(item['loads'][a0], 2) == 3.0
    gt, data = _gantt(client)
    ov = {(o['bank'], o['week']): o['value'] for o in data['task_overrides'] if o['task'] == 'u_parts'}
    assert ov[(banks['b0'], MON)] == 3.0
    # значение, равное расчёту, снимает правку
    amap.set_map_scores_batch(db, [{'task_id': 'u_parts', 'scores': {a0: 1.05, a1: 0.35}, 'expected_scores': {a0: 3, a1: 0.35}}],
                              {'id': 1, 'username': 't'}, today=TODAY)
    assert not db.query("SELECT 1 FROM gantt_task_load_overrides WHERE task_id='u_parts'")


def test_gantt_bank_edit_is_stored_per_task(db, banks, client):
    def bank_sum():
        return round(sum(v['load'] for t in amap.live_load(db, TODAY)['tasks'].values()
                         for b, v in t['banks'].items() if b == banks['b0']), 2)
    base = bank_sum()
    assert base > 0
    login(client)
    r = client.post('/api/plugins/gantt/override', json={'scope': 'oam', 'bank_id': banks['b0'], 'weeks': [MON], 'value': 6},
                    headers={'X-CSRF-Token': 'reg-csrf'})
    assert r.status_code == 200 and r.get_json()['success'], r.data[:300]
    assert abs(bank_sum() - 6) <= 0.02
    assert not db.query('SELECT 1 FROM gantt_load_overrides')
    assert db.query("SELECT 1 FROM gantt_task_load_overrides WHERE bank_id=? AND week=?", (banks['b0'], MON))
    r = client.post('/api/plugins/gantt/override', json={'scope': 'oam', 'bank_id': banks['b0'], 'weeks': [MON], 'value': None},
                    headers={'X-CSRF-Token': 'reg-csrf'})
    assert r.status_code == 200 and bank_sum() == base
    r = client.post('/api/plugins/gantt/override', json={'scope': 'oam', 'bank_id': banks['b0'], 'weeks': ['2030-01-07'], 'value': 2},
                    headers={'X-CSRF-Token': 'reg-csrf'})
    assert r.status_code == 400


def test_rating_day_shows_week_of_that_day(db, banks):
    wed = {i['id']: i['loads'] for i in amap.calc_load(db, '2026-12-16')['items']}
    mon = {i['id']: i['loads'] for i in amap.calc_load(db, '2026-12-14')['items']}
    assert wed['u_scores'] == mon['u_scores']
    assert amap.calc_load(db, '2026-12-16')['week'] == MON


def test_eval_status_and_dates_without_year():
    assert amap.canon_status('Оценка ТБ') == 'Оценка' == amap.STATUS_EVAL
    assert amap.guess_day('30 ноя', '2026-12-24') == '2026-11-30'
    assert amap.guess_day('15 фев', '2026-12-24') == '2027-02-15'
    assert amap.guess_day('tbt', '2026-12-24') == ''


def test_map_task_rejects_score_writes_atomically(db, banks, client):
    login(client)
    before = dict(db.query_one("SELECT * FROM tasks WHERE id='u_scores'"))
    r = client.post('/api/tracker/map/task', headers={'X-CSRF-Token':'reg-csrf'},
                    json={'id':'u_scores','scores':{banks['a0']:99},'map_status':'Отмена'})
    assert r.status_code == 400, r.data
    assert 'импорт' in r.get_json()['error']
    assert dict(db.query_one("SELECT * FROM tasks WHERE id='u_scores'")) == before


def test_task_without_end_has_no_load_anywhere(db, banks, client):
    db.exec("UPDATE tasks SET map_plan_end='tbt', deadline='', stage_подготовка_end='' WHERE id='u_parts'")
    t = db.query_one("SELECT * FROM tasks WHERE id='u_parts'")
    assert not [s for s in amap.load_stages(t, TODAY.isoformat()) if s.get('start')]
    for load in (amap.map_load(db, TODAY), amap.live_load(db, TODAY)):
        assert all(v['load'] == 0 for v in load['tasks']['u_parts']['banks'].values())
    assert 'u_parts' not in {i['id'] for i in amap.calc_load(db,TODAY.isoformat())['items']}
    gt, _ = _gantt(client)
    if 'u_parts' in gt:
        assert all(_gantt_week(gt['u_parts'], b, MON)==0 for b in (banks['b0'],banks['b1']))


def test_overdue_stage_blocks_preexisting_manual_override(db, banks, client):
    db.exec(amap.OVR_DDL)
    db.exec("INSERT INTO gantt_task_load_overrides(task_id,bank_id,week,value) VALUES (?,?,?,?)",('u_over',banks['b0'],MON,7))
    for load in (amap.map_load(db,TODAY),amap.live_load(db,TODAY)):
        assert load['tasks']['u_over']['banks'][banks['b0']]['load']==0
    assert 'u_over' not in {i['id'] for i in amap.calc_load(db,TODAY.isoformat())['items']}
    gt,g=_gantt(client)
    if 'u_over' in gt:
        assert gt['u_over']['zero_from']=='0000-00-00'


def test_bank_total_preserved_to_cent(db, banks):
    db.exec("UPDATE tasks SET status='cancelled' WHERE id <> 'u_scores'")
    src=dict(db.query_one("SELECT * FROM tasks WHERE id='u_scores'"))
    cols=list(src)
    for tid in ['u_equal_2','u_equal_3']:
        copy=dict(src,id=tid,name=tid)
        db.exec('INSERT INTO tasks ('+','.join(cols)+') VALUES ('+','.join('?' for _ in cols)+')',tuple(copy[c] for c in cols))
    amap.set_bank_week_load(db,banks['b0'],[MON],1.0,today=TODAY)
    values=[r['value'] for r in db.query("SELECT value FROM gantt_task_load_overrides WHERE bank_id=? AND week=? AND task_id LIKE 'u_%'",(banks['b0'],MON))]
    assert len(values)==3 and round(sum(values),2)==1.0, values


def test_gantt_task_override_rolls_back_late_failure(db,banks,client):
    login(client)
    db.exec(amap.OVR_DDL)
    db.exec("CREATE TRIGGER fail_second_override BEFORE INSERT ON gantt_task_load_overrides WHEN NEW.bank_id='"+banks['b1']+"' BEGIN SELECT RAISE(ABORT,'late override failure'); END")
    before=db.query("SELECT * FROM audit_log WHERE kind='load_override' AND entity_id='u_scores'")
    with pytest.raises(sqlite3.IntegrityError,match='late override failure'):
        client.post('/api/plugins/gantt/task_override',headers={'X-CSRF-Token':'reg-csrf'},json={'task_id':'u_scores','items':[{'bank':banks['b0'],'week':MON,'value':4},{'bank':banks['b1'],'week':MON,'value':5}]})
    assert not db.query("SELECT * FROM gantt_task_load_overrides WHERE task_id='u_scores'")
    assert db.query("SELECT * FROM audit_log WHERE kind='load_override' AND entity_id='u_scores'")==before


def test_bank_total_preserves_cents_near_fractional_formula(db,banks):
    db.exec("UPDATE tasks SET status='cancelled' WHERE id <> 'u_scores'")
    db.exec("UPDATE tasks SET map_scores_json=? WHERE id='u_scores'",(json.dumps({banks['a0']:0.336}),))
    src=dict(db.query_one("SELECT * FROM tasks WHERE id='u_scores'"));cols=list(src)
    for tid in ['u_equal_2','u_equal_3']:
        copy=dict(src,id=tid,name=tid)
        db.exec('INSERT INTO tasks ('+','.join(cols)+') VALUES ('+','.join('?' for _ in cols)+')',tuple(copy[c] for c in cols))
    amap.set_bank_week_load(db,banks['b0'],[MON],1.01,today=TODAY)
    load=amap.live_load(db,TODAY)
    total=sum(load['tasks'][tid]['banks'][banks['b0']]['load'] for tid in ['u_scores','u_equal_2','u_equal_3'])
    assert round(total,2)==1.01, total
