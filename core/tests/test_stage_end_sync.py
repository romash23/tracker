"""Explicit stage endings: card, map, reload, import, baseline and Gantt contract.
Only temporary SQLite databases; no application default database is opened.
"""
import json
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import app as backend
import audit_map_import as amap
from auth import hash_kody
from db import TrackerDB, TASK_STAGE_ORDER, TASK_STAGE_END_COLS, _compute_task_stages

TODAY = date(2026, 12, 16)
KEY = 'проверка_нжя'


def day(n):
    return (TODAY + timedelta(days=n)).isoformat()


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = TrackerDB(tmp_path / 'stage_ends.db')
    db.user_create('stage_admin', hash_kody('test-only'), 'admin', 'Admin', '')
    db.upsert_department('bank', 'ББ', '#123456')
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'db_path': db.path, 'secret_key': 'stage-test-secret'}))
    monkeypatch.setattr(backend, 'CONFIG_PATH', config)
    monkeypatch.setattr(backend, 'TrackerDB', lambda path: db)
    monkeypatch.setattr(backend, '_read_release_version', lambda: '')
    monkeypatch.setattr(amap, 'samara_today', lambda: TODAY)
    def plugins(path, app, store, hooks):
        from plugins import gantt
        gantt.register(app, store, hooks)
        return []
    monkeypatch.setattr(backend, 'load_plugins', plugins)
    app = backend.create_app()
    app.config.update(TESTING=True)
    amap.ensure_columns(db)
    client = app.test_client()
    with client.session_transaction() as session:
        session['uid'] = 1
        session['csrf'] = 'stage-csrf'
    yield client, db
    db._reset_conn()


def post(c, route, body):
    return c.post(route, json=body, headers={'X-CSRF-Token': 'stage-csrf'})


def add(db, tid='x', **fields):
    row = dict(id=tid, name='Stage fixture ' + tid, status='active', task_kind='audit',
               task_type='розничная', start_date=day(-15), deadline=day(-5),
               lead_department='bank', map_status='Проверка', created_at=day(-30))
    row.update(fields)
    db.exec('INSERT INTO tasks (' + ','.join('"%s"' % k for k in row) + ') VALUES (' +
            ','.join('?' for _ in row) + ')', tuple(row.values()))
    db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?, ?, 100)', (tid, 'bank'))


def raw(db, tid='x'):
    return db.query_one('SELECT * FROM tasks WHERE id=?', (tid,))


def state(c, tid='x'):
    r = c.get('/api/tracker/state')
    assert r.status_code == 200, r.json
    return next(t for t in r.json['tasks'] if t['id'] == tid)


def stage(stages, key=KEY):
    return next(st for st in stages if st['key'] == key)


def card(**fields):
    body = dict(id='x', name='Stage fixture x', status='active', task_kind='audit',
                task_type='розничная', start_date=day(-15), lead_department='bank',
                department_ids=['bank'])
    body.update(fields)
    return body


def test_historical_map_read_end_and_stages_without_fake_starts(env):
    c, db = env
    add(db, map_plan_end=day(15))
    before = raw(db)
    t = state(c)
    assert t['deadline'] == day(-5) and t['map_end'] == day(15)
    assert t['ends'][KEY] == day(15)
    assert stage(t['stages'])['end'] == day(15)
    assert all(not st['start'] for st in t['stages'])
    assert all(raw(db)['stage_%s_start' % k] == before['stage_%s_start' % k] for k in TASK_STAGE_ORDER)
    assert raw(db)['stage_%s_end' % KEY] is None  # read-only legacy resolution
    virtual = amap.load_stages(raw(db), TODAY)
    assert len(virtual) == 1 and virtual[0]['virtual'] and virtual[0]['start'] == day(0)
    assert virtual[0]['end'] == day(15)


@pytest.mark.parametrize('status,key', [('Подготовка', 'подготовка'), ('Проверка', KEY),
                                       ('Реализация', 'реализация_возражения'), ('Оценка', 'оценка_тб')])
def test_historical_map_manual_end_persists_concrete_stage_and_reload(env, status, key):
    c, db = env
    add(db, map_status=status, map_plan_end=day(-1))
    before = raw(db)
    preview = post(c, '/api/tracker/map/task', {'id': 'x', 'plan_end': day(15), 'dry_run': True})
    assert preview.status_code == 200, preview.json
    assert preview.json['need_reason']
    assert preview.json['preview']['ends'][key] == day(15) and raw(db) == before
    r = post(c, '/api/tracker/map/task', {'id': 'x', 'plan_end': day(15), 'reason': 'Historical extension'})
    assert r.status_code == 200, r.json
    t = r.json['task']
    assert t['deadline'] == day(-5) and t['ends'][key] == day(15)
    assert raw(db)['stage_%s_end' % key] == raw(db)['map_plan_end'] == day(15)
    assert all(not st['start'] for st in t['stages'])
    db._reset_conn()
    reloaded = state(c)
    assert reloaded['stages'] == t['stages'] and reloaded['ends'] == t['ends']
    r = post(c, '/api/tracker/map/task', {'id': 'x', 'plan_end': ''})
    assert r.status_code == 200 and r.json['task']['map_end'] == ''
    assert raw(db)['stage_%s_end' % key] == raw(db)['map_plan_end'] == ''



@pytest.mark.parametrize('concrete', [False, True])
def test_no_plan_extension_reason_preview_history_and_reload(env, concrete):
    c, db = env
    fields = {'map_plan_end': day(2)}
    if concrete:
        fields['stage_%s_end' % KEY] = day(4)  # concrete end wins over legacy map end
    add(db, **fields)
    before = raw(db)
    old_end = day(4) if concrete else day(2)
    body = {'id': 'x', 'plan_end': day(14)}
    r = post(c, '/api/tracker/map/task', dict(body, dry_run=True))
    assert r.status_code == 200 and r.json['need_reason'], r.json
    preview = r.json['preview']
    assert preview['status'] == 'Проверка' and preview['stage'] == KEY
    assert preview['end'] == preview['ends'][KEY] == day(14)
    assert preview['old_ends'][KEY] == old_end
    assert preview['starts'] == preview['old_starts'] == {k: '' for k in TASK_STAGE_ORDER}
    assert preview['changes'] == []
    assert preview['end_changes'] == [{'key': KEY, 'label': stage(preview['stages'])['label'],
                                      'old': before['stage_%s_end' % KEY], 'new': day(14)}]
    assert preview['stage_extension'] == {'key': KEY, 'label': stage(preview['stages'])['label'],
                                         'old': old_end, 'new': day(14), 'days': 10 if concrete else 12}
    assert preview['stage_days'] == (10 if concrete else 12)
    assert preview['deadline'] == preview['old_deadline'] == day(-5)
    assert preview['deadline_days'] == 0 and raw(db) == before
    assert db.query('SELECT * FROM task_extensions WHERE task_id=?', ('x',)) == []
    assert db.query('SELECT * FROM audit_log WHERE entity_id=?', ('x',)) == []
    r = post(c, '/api/tracker/map/task', dict(body, reason='   '))
    assert r.status_code == 400 and r.json['need_reason'] and r.json['preview'] == preview
    assert raw(db) == before
    assert db.query('SELECT * FROM task_extensions WHERE task_id=?', ('x',)) == []
    assert db.query('SELECT * FROM audit_log WHERE entity_id=?', ('x',)) == []
    r = post(c, '/api/tracker/map/task', dict(body, reason='  Bank delayed  '))
    assert r.status_code == 200, r.json
    assert r.json['shift'] == preview
    saved = raw(db)
    assert saved['stage_%s_end' % KEY] == saved['map_plan_end'] == day(14)
    for col in ('deadline', 'initial_start_date', 'initial_deadline', 'initial_stages_json',
                'extended_deadline') + tuple('stage_%s_start' % k for k in TASK_STAGE_ORDER):
        assert saved.get(col) == before.get(col)
    e = db.query_one('SELECT * FROM task_extensions WHERE task_id=?', ('x',))
    assert e['days_added'] == preview['stage_days'] and e['comment'] == 'Bank delayed'
    assert e['prev_deadline'] == e['new_deadline'] == day(-5)
    assert json.loads(e['prev_stages_json'])[KEY] == {'start': '', 'end': old_end}
    assert json.loads(e['new_stages_json'])[KEY] == {'start': '', 'end': day(14)}
    audit = db.query_one("SELECT details FROM audit_log WHERE entity='audit_map' AND entity_id=?", ('x',))
    details = json.loads(audit['details'])
    assert details['before']['plan']['ends'][KEY] == old_end
    assert details['after']['plan']['ends'][KEY] == day(14)
    assert details['after']['plan']['reason'] == 'Bank delayed'
    assert r.json['task']['extensions'][0]['reason'] == 'Bank delayed'
    db._reset_conn()
    reloaded = state(c)
    assert reloaded['stages'] == r.json['task']['stages'] == preview['stages']
    assert reloaded['ends'] == preview['ends'] and reloaded['deadline'] == day(-5)


@pytest.mark.parametrize('legacy,concrete,new_end', [
    ('', None, day(14)), ('tbt', None, day(14)), (day(2), '', day(14)),
    (day(14), None, day(4)), (day(14), day(14), ''), (day(14), day(14), day(14)),
])
def test_no_plan_non_extension_needs_no_reason_or_history(env, legacy, concrete, new_end):
    c, db = env
    add(db, map_plan_end=legacy, **{'stage_%s_end' % KEY: concrete})
    before = raw(db)
    body = {'id': 'x', 'plan_end': new_end}
    r = post(c, '/api/tracker/map/task', dict(body, dry_run=True))
    assert r.status_code == 200 and not r.json['need_reason'], r.json
    preview = r.json['preview']
    assert preview['stage_extension'] is None and preview['stage_days'] == 0
    assert preview['changes'] == [] and preview['ends'][KEY] == new_end
    assert raw(db) == before
    r = post(c, '/api/tracker/map/task', body)
    assert r.status_code == 200, r.json
    assert r.json['task']['map_end'] == r.json['task']['ends'][KEY] == new_end
    assert raw(db)['deadline'] == before['deadline']
    assert db.query('SELECT * FROM task_extensions WHERE task_id=?', ('x',)) == []
    assert all(not st['start'] for st in r.json['task']['stages'])


def test_no_plan_extension_history_failure_rolls_back_task(env, monkeypatch):
    c, db = env
    add(db, map_plan_end=day(2))
    before = raw(db)
    record = amap.record_extension
    def fail_after_record(*args, **kwargs):
        record(*args, **kwargs)
        raise RuntimeError('extension history failed')
    monkeypatch.setattr(amap, 'record_extension', fail_after_record)
    with pytest.raises(RuntimeError, match='extension history failed'):
        post(c, '/api/tracker/map/task', {'id': 'x', 'plan_end': day(14), 'reason': 'Bank delayed'})
    assert raw(db) == before
    assert db.query('SELECT * FROM task_extensions WHERE task_id=?', ('x',)) == []
    assert db.query('SELECT * FROM audit_log WHERE entity_id=?', ('x',)) == []


def test_card_save_end_only_old_client_preserves_end_and_deadline(env):
    c, db = env
    add(db, map_plan_end=day(5))
    r = post(c, '/api/tracker/task/save', card(stages={KEY: {'start': '', 'end': '2026-12-31'}}))
    assert r.status_code == 200, r.json
    assert raw(db)['stage_%s_end' % KEY] == '2026-12-31'
    assert raw(db)['deadline'] == day(-5)
    assert stage(r.json['task']['stages'])['start'] == ''
    assert state(c)['map_end'] == '2026-12-31'
    r = post(c, '/api/tracker/task/save', card(stages={KEY: ''}))
    assert r.status_code == 200, r.json
    assert state(c)['ends'][KEY] == '2026-12-31' and raw(db)['deadline'] == day(-5)
    r = post(c, '/api/tracker/task/save', card(stages={KEY: {'start': '', 'end': ''}}))
    assert r.status_code == 200 and state(c)['map_end'] == ''  # explicit empty overrides map legacy
    assert all(not st['start'] for st in amap.load_stages(raw(db), TODAY))
    r = post(c, '/api/tracker/task/save', card(deadline=day(40)))
    assert r.status_code == 200 and raw(db)['deadline'] == day(40)


def test_card_invalid_end_rejected_atomically(env):
    c, db = env
    add(db)
    before = raw(db)
    r = post(c, '/api/tracker/task/save', card(stages={KEY: {'start': '', 'end': '2026-02-30'}}))
    assert r.status_code == 400 and raw(db) == before


def test_card_new_insert_explicit_ends_and_no_end_default(env):
    c, db = env
    r = post(c, '/api/tracker/task/save', card(id='', name='New explicit ending',
             deadline=day(2), stages={KEY: {'start': '', 'end': day(15)}}))
    assert r.status_code == 200, r.json
    t = raw(db, r.json['id'])
    assert t['deadline'] == day(2) and t['stage_%s_end' % KEY] == day(15)
    assert all(t[col] == '' for col in TASK_STAGE_END_COLS if col != 'stage_%s_end' % KEY)
    r = post(c, '/api/tracker/task/save', card(id='', name='No ending new task', deadline=day(20)))
    assert r.status_code == 200, r.json
    t = state(c, r.json['id'])
    assert t['map_end'] == '' and all(not st['end'] for st in t['stages'])
    assert all(not st['start'] for st in amap.load_stages(raw(db, t['id']), TODAY))


@pytest.mark.parametrize('map_end', ['', 'tbt'])
def test_deadline_only_is_no_end_no_load(env, map_end):
    c, db = env
    add(db, deadline=day(60), map_plan_end=map_end)
    t = state(c)
    assert t['map_end'] == '' and all(not st['end'] for st in t['stages'])
    assert all(not st['start'] for st in amap.load_stages(raw(db), TODAY))
    load = amap.task_week_load(raw(db), amap.load_ctx(db), day(0), TODAY)
    assert all(b['load'] == 0 for b in load['banks'].values())


def test_plan_shift_dry_run_actual_ends_reason_and_apply_preserve_baseline(env):
    c, db = env
    add(db, **{'stage_подготовка_start': day(-10), 'stage_подготовка_end': day(-3),
               'stage_%s_start' % KEY: day(-2), 'stage_%s_end' % KEY: day(4),
               'stage_ос_проф_start': day(5), 'stage_ос_проф_end': day(9),
               'stage_оценка_тб_start': day(10), 'stage_оценка_тб_end': day(12),
               'stage_запас_end': day(9)})
    before = raw(db)
    body = {'id': 'x', 'plan_end': day(14)}
    r = post(c, '/api/tracker/map/task', dict(body, dry_run=True))
    assert r.status_code == 200 and r.json['need_reason'], r.json
    preview = r.json['preview']
    assert preview['deadline'] == preview['old_deadline'] == day(-5)
    assert preview['deadline_days'] == 0 and preview['stage_extension']['days'] == 10
    assert preview['ends'][KEY] == day(14) and stage(preview['stages'])['end'] == day(14)
    assert preview['starts']['ос_проф'] == day(15) and preview['ends']['ос_проф'] == day(19)
    assert preview['ends']['запас'] == day(19)  # future end-only shifts too
    assert raw(db) == before
    r = post(c, '/api/tracker/map/task', body)
    assert r.status_code == 400 and r.json['need_reason'] and raw(db) == before
    r = post(c, '/api/tracker/map/task', dict(body, reason='Bank delayed'))
    assert r.status_code == 200, r.json
    saved = raw(db)
    assert saved['deadline'] == day(-5) and saved['map_plan_end'] == day(14)
    assert saved['stage_ос_проф_start'] == day(15) and saved['stage_ос_проф_end'] == day(19)
    assert saved['stage_оценка_тб_start'] == day(20) and saved['stage_оценка_тб_end'] == day(22)
    assert saved['stage_запас_start'] == before['stage_запас_start']
    assert saved['stage_запас_end'] == day(19)
    for field in ('initial_deadline', 'initial_stages_json', 'extended_deadline'):
        assert saved.get(field) == before.get(field)
    e = db.query_one('SELECT * FROM task_extensions WHERE task_id=?', ('x',))
    assert e['prev_deadline'] == e['new_deadline'] == day(-5) and e['days_added'] == 10
    assert json.loads(e['new_stages_json'])[KEY]['end'] == day(14)
    db._reset_conn()
    assert state(c)['stages'] == r.json['task']['stages'] == preview['stages']
    assert state(c)['ends'] == preview['ends']


def test_plan_shift_legacy_future_ends_materialized_before_shift(env):
    c, db = env
    add(db, deadline=day(20), **{'stage_%s_start' % KEY: day(-2),
                               'stage_ос_проф_start': day(5), 'stage_оценка_тб_start': day(10)})
    shift = amap.plan_shift(raw(db), 'Проверка', day(14), TODAY)
    assert shift['starts']['ос_проф'] == day(15) and shift['ends']['ос_проф'] == day(19)
    assert shift['starts']['оценка_тб'] == day(20) and shift['ends']['оценка_тб'] == day(30)
    assert shift['deadline'] == day(20)  # legacy end moves, deadline does not


def test_migration_null_legacy_and_idempotent_upsert(tmp_path):
    path = tmp_path / 'legacy.db'
    with sqlite3.connect(path) as cx:
        cx.executescript((CORE / 'schema.sql').read_text())
        cx.execute("INSERT INTO tasks(id,name,status,deadline,created_at) VALUES ('legacy','Legacy','active',?,'')", (day(20),))
    db = TrackerDB(path)
    try:
        amap.ensure_columns(db)
        amap.ensure_columns(db)
        assert all(raw(db, 'legacy')[col] is None for col in TASK_STAGE_END_COLS)
        db.exec('UPDATE tasks SET "stage_подготовка_start"=? WHERE id=?', (day(-2), 'legacy'))
        assert stage(_compute_task_stages(raw(db, 'legacy'), TODAY), 'подготовка')['end'] == day(20)
        # Runtime legacy migration before normal upsert (schema-only fixture has no app columns).
        for col, decl in {'is_urgent':'INTEGER DEFAULT 0','links_json':"TEXT DEFAULT '[]'",'orders_json':"TEXT DEFAULT '[]'",'extra_meta':"TEXT DEFAULT '{}'",'parent_task_id':"TEXT DEFAULT ''",'other_subkind':"TEXT DEFAULT ''",'periods_json':"TEXT DEFAULT '[]'",'lead_department':"TEXT DEFAULT ''",'lead_employee':"TEXT DEFAULT ''"}.items():
            if col not in {r['name'] for r in db.query('PRAGMA table_info(tasks)')}:
                db.exec('ALTER TABLE tasks ADD COLUMN '+col+' '+decl)
        payload = dict(name='Legacy', icon='x', description='', status='active', start_date=day(-2),
                       completed_at='', folder='', order_ref='', task_type='розничная',
                       tags=[], assignees=[], department_ids=[], created_at='',
                       stages={'подготовка': {'start': day(-2), 'end': day(25)}})
        db.upsert_task('legacy', payload)
        assert raw(db, 'legacy')['deadline'] == day(20)
        assert raw(db, 'legacy')['stage_подготовка_end'] == day(25)
        db.upsert_task('legacy', dict(payload, stages={'подготовка': day(-2)}))
        assert raw(db, 'legacy')['stage_подготовка_end'] == day(25)
        db.upsert_task('legacy', dict(payload, deadline=''))
        assert raw(db, 'legacy')['deadline'] == ''
    finally:
        db._reset_conn()


def test_import_writes_end_without_baseline(env):
    c, db = env
    add(db)
    before = raw(db)
    item = {'row': 2, 'name': before['name'], 'action': 'update', 'task_id': 'x',
            'fields': {}, 'map': {'map_status': 'Проверка', 'map_plan_end': day(15),
                                 'stage_%s_end' % KEY: day(15)}, 'add_deps': []}
    amap.apply_plan(db, {'items': [item], 'new_banks': []})
    assert raw(db)['deadline'] == before['deadline']
    assert state(c)['map_end'] == day(15) and state(c)['ends'][KEY] == day(15)


def test_gantt_api_retains_historical_end_beyond_deadline(env):
    c, db = env
    add(db, map_plan_end=day(15))
    r = c.get('/api/plugins/gantt/data', query_string={'from': day(0), 'to': day(30)})
    assert r.status_code == 200, r.json
    assert 'x' in {t['id'] for t in r.json['tasks']}  # frontend agent owns gantt.py range filter
    t = next(t for t in r.json['tasks'] if t['id'] == 'x')
    assert any(st['end'] == day(15) for st in t['stages'])


@pytest.mark.parametrize('starts,ends,ok', [
 ({KEY:'2026-12-10'},{KEY:'oops'},False),
 ({KEY:'2026-12-10'},{KEY:'2026-12-08'},False),
 ({'подготовка':'2026-12-01',KEY:'2026-12-10'},{'подготовка':'2026-12-20'},False),
 ({'подготовка':'2026-12-10',KEY:'2026-12-10'},{'подготовка':'2026-12-09'},True),
 ({},{KEY:'2027-01-02'},True),
])
def test_explicit_end_interval_validation(starts, ends, ok):
    from db import _validate_task_stages
    assert _validate_task_stages(starts, ends)[0] is ok


@pytest.mark.parametrize('bad_stages', [
 {'подготовка': {'start':'2026-12-01','end':'2026-12-20'}, KEY:{'start':'2026-12-10','end':'2026-12-31'}},
 {KEY:{'start':'2026-12-10','end':'2026-12-08'}},
 {KEY:{'start':'','end':'not-a-date'}},
])
def test_card_interval_invalid_has_no_partial_writes(env, bad_stages):
    c, db = env
    add(db)
    before = raw(db)
    r = post(c, '/api/tracker/task/save', card(stages=bad_stages, name='must not save'))
    assert r.status_code == 400, r.json
    assert raw(db) == before



def test_import_invalid_second_end_rolls_back_batch(env):
    c, db = env
    add(db, tid='first')
    add(db, tid='second', stage_подготовка_start='2026-12-01', stage_проверка_нжя_start='2026-12-10')
    before=[raw(db,'first'), raw(db,'second')]
    items=[{'row':2,'name':'first','action':'update','task_id':'first','fields':{},
            'map':{'map_status':'Проверка','map_plan_end':day(9),'stage_проверка_нжя_end':day(9)},'add_deps':[]},
           {'row':3,'name':'second','action':'update','task_id':'second','fields':{},
            'map':{'stage_подготовка_end':'2026-12-20'},'add_deps':[]}]
    with pytest.raises(ValueError):
        amap.apply_plan(db, {'items':items,'new_banks':[]})
    assert [raw(db,'first'),raw(db,'second')]==before


@pytest.mark.parametrize('starts,ends', [
 ({'подготовка':'2027-01-10'}, {'подготовка':'2027-01-15','проверка_нжя':'2027-01-01'}),
 ({}, {'подготовка':'2027-01-15','проверка_нжя':'2027-01-01'}),
 ({'подготовка':'2027-01-10'}, {'проверка_нжя':'2027-01-01'}),
])
def test_end_only_cannot_reverse_stage_order(starts, ends):
    from db import _validate_task_stages
    assert not _validate_task_stages(starts,ends)[0]


def test_eval_end_only_has_visual_stage_but_zero_load(env):
    c,db=env
    add(db,map_status='Оценка',map_plan_end=day(20))
    row=raw(db)
    stages=amap.load_stages(row,TODAY.isoformat())
    assert len(stages)==1 and stages[0]['end']==day(20) and stages[0]['label']=='Оценка'
    assert stages[0]['weight']==0
    assert amap.task_week_load(row,amap.load_ctx(db),day(-2),TODAY.isoformat())['w']==0


def test_legacy_date_is_pinned_before_clock_moves(env):
    from db import ensure_stage_end_columns
    c, db = env
    add(db, map_plan_end=day(1), stage_проверка_нжя_start=day(-4), stage_реализация_возражения_start=day(2))
    before=raw(db)
    # Emulate legacy schema migration; runtime ensure must not rewrite current data.
    db.exec('ALTER TABLE tasks DROP COLUMN stage_проверка_нжя_end')
    ensure_stage_end_columns(db)
    assert raw(db)['stage_проверка_нжя_end']==day(1)
    assert raw(db)['deadline']==before['deadline']
    stages=_compute_task_stages(raw(db),day(3))
    assert stage(stages)['end']==day(1)
    assert stage(stages,'реализация_возражения')['end']!=day(1)
    db.exec("UPDATE tasks SET map_status='Реализация' WHERE id='x'")
    ensure_stage_end_columns(db)
    assert raw(db)['stage_реализация_возражения_end'] is None
    assert stage(_compute_task_stages(raw(db),day(3)),'реализация_возражения')['end']!=day(1)


@pytest.mark.parametrize('explicit', ['', '2027-02-03'])
def test_backfill_does_not_replace_explicit_end(env,explicit):
    from db import ensure_stage_end_columns
    c,db=env
    add(db,map_plan_end=day(7),stage_проверка_нжя_end=explicit)
    before=raw(db)
    ensure_stage_end_columns(db);ensure_stage_end_columns(db)
    assert raw(db)==before


def test_existing_stage_columns_backfill_is_idempotent(env):
    from db import ensure_stage_end_columns
    c, db = env
    add(db, map_plan_end=day(7))
    before = raw(db)
    ensure_stage_end_columns(db)
    after = raw(db)
    assert after['stage_проверка_нжя_end'] == day(7)
    assert after['deadline'] == before['deadline']
    ensure_stage_end_columns(db)
    assert raw(db) == after


def test_status_only_does_not_move_historical_end_to_next_stage(env):
    c, db = env
    add(db, map_plan_end=day(7), stage_проверка_нжя_end=day(7), stage_реализация_возражения_end=day(15))
    before = raw(db)
    r = post(c, '/api/tracker/map/task', {'id': 'x', 'map_status': 'Реализация'})
    assert r.status_code == 200, r.json
    after = raw(db)
    assert after['stage_проверка_нжя_end'] == day(7)
    assert after['stage_реализация_возражения_end'] == day(15)
    assert after['map_plan_end'] == day(15)
    assert after['deadline'] == before['deadline']
