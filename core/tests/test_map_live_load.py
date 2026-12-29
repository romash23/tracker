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
TODAY = date(2026, 12, 16)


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
def task(db):
    banks = [r['id'] for r in db.query('SELECT id FROM departments ORDER BY id LIMIT 2')]
    assert len(banks) == 2
    db.exec('INSERT INTO tasks (id,name,status,task_kind,task_type,lead_department,start_date,deadline,'
            'stage_подготовка_start,stage_проверка_нжя_start,map_status,map_scores_json,created_at) '
            'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
            ('reg_live', 'Explicit regression fixture', 'active', 'audit', 'розничная', banks[0],
             '2026-12-01', '2027-01-31', '2026-12-01', '2026-12-30', 'Проверка', '', '2026-12-16 00:00:00'))
    # v1.26: баллов «Загрузки ТБ» нет — банки-участники × доля × коэффициент руководителя; этапы плана важнее «Статуса АП»
    for bank, share in zip(banks, (50, 25)):
        db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?,?,?)', ('reg_live', bank, share))
    return 'reg_live', banks


def rows(db, tid='reg_live'):
    return db.query('SELECT * FROM gantt_task_load_overrides WHERE task_id=? ORDER BY bank_id,week', (tid,))


def snapshot(db):
    return rows(db), db.query("SELECT * FROM audit_log WHERE entity_id='reg_live' ORDER BY id")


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


def post(client, task, value, **kw):
    tid, banks = task
    return client.post('/api/tracker/map/load', json={'task_id': tid, 'bank': banks[0], 'value': value},
                       headers={'X-CSRF-Token': 'reg-csrf'}, **kw)


@pytest.fixture
def private_db(tmp_path):
    value = os.environ.get('TRACKER_TEST_PRIVATE_SOURCE_DB', '')
    source = Path(value).expanduser().resolve() if value else None
    if source is None or not source.is_file():
        pytest.skip('Optional private 42-task acceptance DB unavailable; set TRACKER_TEST_PRIVATE_SOURCE_DB')
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    target = tmp_path / 'private_acceptance.db'
    with sqlite3.connect(f'file:{source}?mode=ro', uri=True) as src, sqlite3.connect(target) as dst:
        src.backup(dst)
    store = TrackerDB(target)
    try:
        yield store
    finally:
        store._reset_conn()
        assert hashlib.sha256(source.read_bytes()).hexdigest() == before


def test_real_database_explains_empty_nonzero(private_db):
    db = private_db
    tasks = db.query('SELECT * FROM tasks')
    assert len(tasks) == 42
    assert sum(t['status'] == 'active' for t in tasks) == 12
    assert all(not t.get(col) for t in tasks for col in TASK_STAGE_COLS)
    result = amap.live_load(db, TODAY.isoformat())
    assert not [tid for tid, row in result['tasks'].items() if any(b['load'] for b in row['banks'].values())]
    assert all(not row['until'] for row in result['tasks'].values())
    before = db._conn().total_changes
    amap.live_load(db, TODAY.isoformat())
    assert db._conn().total_changes == before
    with pytest.raises(ValueError, match='нет текущего'):
        amap.set_live_load(db, 'map_21', 'tb_cchb', 1, 'reg', TODAY.isoformat())


@pytest.mark.parametrize('kind,multiplier', [('розничная', 2), ('корпоративная', 1.5), ('РК', 2), ('КР', 1.5)])
def test_formula_roles_share_not_excel_status(db, task, kind, multiplier):
    tid, banks = task
    db.exec('UPDATE tasks SET task_type=? WHERE id=?', (kind, tid))
    data = amap.live_load(db, TODAY.isoformat())
    row = data['tasks'][tid]
    assert row['w'] == .7
    assert row['banks'][banks[0]]['load'] == round(.7 * multiplier * .5, 2)
    assert row['banks'][banks[1]]['load'] == .17
    assert row['banks'][banks[0]]['lead']
    assert not row['banks'][banks[1]]['lead']


def test_empty_direction_gives_no_load(db, task):
    # p59: пустое направление (задачи руководителя ЦА) нагрузки не даёт
    tid, banks = task
    db.exec("UPDATE tasks SET task_type='' WHERE id=?", (tid,))
    row = amap.live_load(db, TODAY.isoformat())['tasks'].get(tid) or {}
    assert all(not (b or {}).get('load') for b in (row.get('banks') or {}).values())


def test_absolute_inclusive_boundaries_reset_and_other_banks(db, task):
    tid, banks = task
    for bank, week in [(banks[0], '2026-12-07'), (banks[0], '2027-01-04'), (banks[1], '2026-12-21')]:
        db.exec('INSERT OR REPLACE INTO gantt_task_load_overrides(task_id,bank_id,week,value) VALUES (?,?,?,9)', (tid, bank, week))
    weeks, log = amap.set_live_load(db, tid, banks[0], 3.25, 'reg', TODAY.isoformat())
    assert weeks == ['2026-12-14', '2026-12-21', '2026-12-28']
    assert all(item['to'] == 3.25 for item in log)
    row = amap.live_load(db, TODAY.isoformat())['tasks'][tid]
    assert row['banks'][banks[0]]['load'] == 3.25
    assert row['banks'][banks[0]]['man']
    assert row['until'] == '2026-12-29'
    audit = db.query_one("SELECT details FROM audit_log WHERE entity_id=? AND kind='load_override' ORDER BY id DESC", (tid,))
    assert json.loads(audit['details'])['mode'] == 'absolute'
    amap.set_live_load(db, tid, banks[0], None, 'reg', TODAY.isoformat())
    assert {(r['bank_id'], r['week'], r['value']) for r in rows(db)} == {
        (banks[0], '2026-12-07', 9), (banks[0], '2027-01-04', 9), (banks[1], '2026-12-21', 9)}
    row = amap.live_load(db, TODAY.isoformat())['tasks'][tid]
    assert row['banks'][banks[0]]['load'] == .7
    assert not row['banks'][banks[0]]['man']


@pytest.mark.parametrize('today,expected', [
    ('2026-12-29', ['2026-12-28']),
    ('2026-12-30', ['2026-12-28', '2027-01-04', '2027-01-11', '2027-01-18', '2027-01-25']),
    ('2027-01-31', ['2027-01-25']),
])
def test_change_boundaries_midweek_and_last_day(db, task, today, expected):
    tid, banks = task
    weeks, _ = amap.set_live_load(db, tid, banks[0], 2, 'reg', today)
    assert weeks == expected
    assert amap.live_load(db, today)['tasks'][tid]['banks'][banks[0]]['load'] == 2


def test_stage_start_midweek_monday_inactive(db, task):
    tid, banks = task
    db.exec('UPDATE tasks SET stage_подготовка_start=? WHERE id=?', ('2026-12-16', tid))
    before = amap.live_load(db, TODAY.isoformat())['tasks'][tid]
    assert before['w'] == 0 and before['until'] == '2026-12-29'
    assert before['banks'][banks[0]]['load'] == 0
    amap.set_live_load(db, tid, banks[0], 2.5, 'reg', TODAY.isoformat())
    assert amap.live_load(db, TODAY.isoformat())['tasks'][tid]['banks'][banks[0]]['load'] == 2.5


@pytest.mark.parametrize('today', ['2026-11-30', '2027-02-01'])
def test_no_stage_does_not_mutate(db, task, today):
    tid, banks = task
    before = snapshot(db)
    with pytest.raises(ValueError):
        amap.set_live_load(db, tid, banks[0], 2, 'reg', today)
    assert snapshot(db) == before


@pytest.mark.parametrize('value', [float('nan'), float('inf'), -float('inf'), 'NaN', 'inf', '-Infinity', -1, '-0.001', True, False, [], {}, 101, 100.001])
def test_core_rejects_bad_values(db, task, value):
    tid, banks = task
    before = snapshot(db)
    with pytest.raises(ValueError):
        amap.set_live_load(db, tid, banks[0], value, 'reg', TODAY.isoformat())
    assert snapshot(db) == before


@pytest.mark.parametrize('value,expected', [(0, 0), (100, 100), ('1,25', 1.25)])
def test_valid_absolute_values(db, task, value, expected):
    tid, banks = task
    amap.set_live_load(db, tid, banks[0], value, 'reg', TODAY.isoformat())
    cell = amap.live_load(db, TODAY.isoformat())['tasks'][tid]['banks'][banks[0]]
    assert cell['man'] and cell['load'] == expected


@pytest.mark.parametrize('target', ['override', 'audit', 'reset'])
def test_transaction_rollback(db, task, target):
    tid, banks = task
    amap.set_live_load(db, tid, banks[0], 3, 'reg', TODAY.isoformat())
    before = snapshot(db)
    if target == 'audit':
        sql = "CREATE TRIGGER fail_reg BEFORE INSERT ON audit_log BEGIN SELECT RAISE(ABORT,'forced audit failure'); END"
    elif target == 'reset':
        sql = "CREATE TRIGGER fail_reg BEFORE DELETE ON gantt_task_load_overrides WHEN OLD.week='2026-12-21' BEGIN SELECT RAISE(ABORT,'forced reset failure'); END"
    else:
        sql = "CREATE TRIGGER fail_reg BEFORE INSERT ON gantt_task_load_overrides WHEN NEW.week='2026-12-21' BEGIN SELECT RAISE(ABORT,'forced override failure'); END"
    db.exec(sql)
    with pytest.raises(sqlite3.IntegrityError, match='forced'):
        amap.set_live_load(db, tid, banks[0], None if target == 'reset' else 2, 'reg', TODAY.isoformat())
    assert snapshot(db) == before


@pytest.mark.parametrize('status', ['done', 'cancelled'])
def test_closed_task_blocks_manual_and_edits(db, task, status):
    tid, banks = task
    amap.set_live_load(db, tid, banks[0], 3, 'reg', TODAY.isoformat())
    db.exec("UPDATE tasks SET status=?,completed_at='' WHERE id=?", (status, tid))
    row = amap.live_load(db, TODAY.isoformat())['tasks'][tid]
    assert row['zero'] and row['banks'][banks[0]]['load'] == 0
    with pytest.raises(ValueError):
        amap.set_live_load(db, tid, banks[0], 4, 'reg', TODAY.isoformat())


def test_no_silent_104_week_truncation(db, task):
    tid, banks = task
    db.exec("UPDATE tasks SET stage_проверка_нжя_start='2029-01-01' WHERE id=?", (tid,))
    weeks, _ = amap.set_live_load(db, tid, banks[0], 1, 'reg', TODAY.isoformat())
    assert len(weeks) == 107 and weeks[-1] == '2028-12-25'


def test_other_period_load_and_gap(db, task):
    tid, banks = task
    db.exec('UPDATE tasks SET task_kind=?,load_coef=?,periods_json=? WHERE id=?',
            ('other', 2, json.dumps([{'start':'2026-12-16','end':'2026-12-20'},
                                    {'start':'2027-01-06','end':'2027-01-12'}]), tid))
    # п.6: нагрузка «Прочее» = load_coef на каждого банка-участника, без деления
    assert amap.live_load(db, '2026-12-16')['tasks'][tid]['banks'][banks[0]]['load'] == 2
    assert amap.set_live_load(db, tid, banks[0], 3, 'reg', '2026-12-16')[0] == ['2026-12-14']
    with pytest.raises(ValueError):
        amap.set_live_load(db, tid, banks[0], 3, 'reg', '2026-12-23')


def test_duplicate_xlsx_bank_headers_first_occurrence():
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Карта проверок'
    ws.append(['Наименование АП', 'ББ', 'ПБ', 'ББ', 'ПБ'])
    ws.append(['one', 1.5, .25, 99, 88])
    ws.append(['two', None, 2, 77, 66])
    data = io.BytesIO()
    wb.save(data)
    result, _ = amap.read_rows(data.getvalue())
    assert result[0]['scores'] == {'ББ':1.5, 'ПБ':.25}
    assert result[1]['scores'] == {'ПБ':2}


def test_api_auth_csrf_permissions_and_grant(db, task, client):
    assert client.get('/api/tracker/map/load').status_code in (302, 401)
    login(client)
    assert client.get('/api/tracker/map/load').json['can_edit']
    for headers in ({}, {'X-CSRF-Token':'wrong'}):
        result = client.post('/api/tracker/map/load', json={'value':2}, headers=headers)
        assert result.status_code == 400 and result.json['error'] == 'csrf'
    uid = db.exec("INSERT INTO users(username,kody_hash,role,is_active,created_at) VALUES ('reg_user','','user',1,'2026-12-16')")
    login(client, uid)
    assert not client.get('/api/tracker/map/load').json['can_edit']
    # столбцы карты правят «Загрузку ТБ» через /api/tracker/map/task — нужно право action.task.edit
    db.exec('INSERT INTO user_permissions(user_id,perm_key,allowed) VALUES (?,?,?)', (uid, 'action.task.edit', 1))
    assert client.get('/api/tracker/map/load').json['can_edit']
    assert post(client, task, 2).status_code == 403
    db.exec('INSERT INTO user_permissions(user_id,perm_key,allowed) VALUES (?,?,?)', (uid, 'action.load.override', 1))
    assert post(client, task, 2).status_code == 200
    db.exec("UPDATE users SET role='guest' WHERE id=?", (uid,))
    assert post(client, task, 2).status_code == 403


@pytest.mark.parametrize('value', ['NaN', float('nan'), float('inf'), -1, '-0.001', True, False, {}, [], 101])
def test_api_invalid_value(db, task, client, value):
    login(client)
    before = snapshot(db)
    assert post(client, task, value).status_code == 400
    assert snapshot(db) == before


@pytest.mark.parametrize('body', [[], [1], True, None, {}, {'value':2,'task_id':'missing','bank':'x'}, {'value':2,'task_id':'reg_live','bank':'missing'}])
def test_api_malformed_or_unknown(db, task, client, body):
    login(client)
    before = snapshot(db)
    response = client.post('/api/tracker/map/load', json=body, headers={'X-CSRF-Token':'reg-csrf'})
    assert response.status_code == 400
    assert snapshot(db) == before


def test_api_round_trip_gantt_shared_overrides_and_reset(db, task, client):
    tid, banks = task
    login(client)
    result = post(client, task, '3,25')
    assert result.status_code == 200, result.json
    assert result.json['weeks'] == ['2026-12-14','2026-12-21','2026-12-28']
    assert result.json['tasks'][tid]['banks'][banks[0]]['load'] == 3.25
    data = client.get('/api/plugins/gantt/data?from=2026-12-14&to=2027-01-10')
    assert data.status_code == 200, data.json
    overrides = [r for r in data.json['task_overrides'] if r['task'] == tid]
    assert {(r['bank'],r['week'],r['value']) for r in overrides} == {(banks[0],w,3.25) for w in result.json['weeks']}
    # Гант уже помечает ручные значения по наличию task_overrides, включая ноль.
    assert 'ggTovGet(t.id, did, mn) != null' in Path(gantt.__file__).read_text()
    assert post(client, task, 0).json['tasks'][tid]['banks'][banks[0]]['man']
    assert post(client, task, None).status_code == 200
    assert not rows(db)


def test_api_audit_failure_rolls_back(db, task, client):
    login(client)
    before = snapshot(db)
    db.exec("CREATE TRIGGER fail_api BEFORE INSERT ON audit_log BEGIN SELECT RAISE(ABORT,'forced API audit failure'); END")
    with pytest.raises(sqlite3.IntegrityError):
        post(client, task, 2)
    assert snapshot(db) == before


@pytest.mark.parametrize('reset', [None, '', '  '])
def test_reset_inputs(db, task, reset):
    tid, banks = task
    amap.set_live_load(db, tid, banks[0], 3, 'reg', TODAY.isoformat())
    amap.set_live_load(db, tid, banks[0], reset, 'reg', TODAY.isoformat())
    assert not rows(db)


def test_zero_weight_stage_can_be_overridden(db, task):
    tid, banks = task
    db.exec("UPDATE tasks SET stage_ос_проф_start='2026-12-15',stage_проверка_нжя_start='' WHERE id=?", (tid,))
    assert amap.live_load(db, '2026-12-21')['tasks'][tid]['w'] == 0
    amap.set_live_load(db, tid, banks[0], 2, 'reg', '2026-12-21')
    assert amap.live_load(db, '2026-12-21')['tasks'][tid]['banks'][banks[0]]['load'] == 2


def test_reset_preserves_new_stage_mondays(db, task):
    tid, banks = task
    amap.set_live_load(db, tid, banks[0], 3, 'reg', '2026-12-16')
    before = rows(db)
    amap.set_live_load(db, tid, banks[0], 4, 'reg', '2026-12-30')
    amap.set_live_load(db, tid, banks[0], None, 'reg', '2026-12-30')
    assert rows(db) == [r for r in before if r['week'] < '2026-12-28']


def test_api_rollback_mid_batch(db, task, client):
    login(client)
    before = snapshot(db)
    db.exec("CREATE TRIGGER fail_api_batch BEFORE INSERT ON gantt_task_load_overrides WHEN NEW.week='2026-12-21' BEGIN SELECT RAISE(ABORT,'forced API batch failure'); END")
    with pytest.raises(sqlite3.IntegrityError):
        post(client, task, 2)
    assert snapshot(db) == before


# ---- Текущая нагрузка ТБ из «Карты проверок» (map_load): балл × коэффициент «Статуса АП» ----
def _map_task(db, tid, status, scores, lead='', deadline='2099-12-31'):
    # v1.26: этап из карты действует с сегодня до «Окончания этапа» (здесь — срок); без даты окончания нагрузки нет
    db.exec("INSERT INTO tasks(id,name,status,map_status,map_scores_json,lead_department,map_lead_tb,created_at,deadline,map_plan_end,task_type) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,'корпоративная')", (tid, tid, 'active', status, json.dumps(scores, ensure_ascii=False), '', lead, '2026-12-17', deadline, deadline))


def test_map_load_excel_formula(db):
    abbr = {b['abbr']: b['id'] for b in amap.map_load(db)['banks']}
    base = amap.map_load(db)['totals']
    _map_task(db, 'mx1', 'Проверка', {'ПБ': 1.5, 'УБ': 1.0}, 'ПБ')
    _map_task(db, 'mx2', 'Подготовка', {'ПБ': 1.0}, '')
    _map_task(db, 'mx3', 'Реализация', {'УБ': 1.5}, 'УБ')
    _map_task(db, 'mx4', 'Оценка', {'ПБ': 2.0}, '')
    _map_task(db, 'mx5', 'отмена', {'ПБ': 3.0}, '')
    d = amap.map_load(db)
    pb, ub = abbr['ПБ'], abbr['УБ']
    t = lambda b, k: round(d['totals'][b][k] - base[b][k], 4)
    assert t(pb, 'total') == 2.2 and t(pb, 'lead') == 1.5 and t(pb, 'part') == 0.7   # 1.5×1 + 1×0.7
    assert t(pb, 'n_all') == 3 and t(pb, 'n_lead') == 1                               # «Кол-во»: открытые строки с баллом
    assert t(ub, 'total') == 1.75 and t(ub, 'lead') == 0.75                           # 1×1 + 1.5×0.5
    row = d['tasks']['mx1']['banks'][pb]
    assert row == {'v': 1.5, 'load': 1.5, 'lead': True, 'man': False} and d['tasks']['mx4']['banks'][pb]['load'] == 0
    assert d['source'] == 'card'


def test_map_load_rejects_legacy_score_edit_api(db, client):
    login(client)
    abbr = {b['abbr']: b['id'] for b in amap.map_load(db)['banks']}
    _map_task(db, 'mx6', 'Проверка', {'ББ': 1.0}, 'ББ')
    before = client.get('/api/tracker/map/load').json
    r = client.post('/api/tracker/map/task', json={'id': 'mx6', 'scores': {'ББ': 0.5}}, headers={'X-CSRF-Token': 'reg-csrf'})
    assert r.status_code == 400, r.json
    assert 'импорт' in r.json['error']
    after = client.get('/api/tracker/map/load').json
    assert before == after
    assert after['tasks']['mx6']['banks'][abbr['ББ']]['v'] == 1.0
