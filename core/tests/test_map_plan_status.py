"""v1.25 (обратная связь куратора, 23.12.2026): «Статус АП» в карте проверок считается по этапам плана.

Связка: до начала «Подготовки» -> «План»; Подготовка -> «Подготовка»; Проверка НЖЯ и согл. ЦА -> «Проверка»;
ОС проф., Реализация возражения и согласования -> «Реализация»; «Запас» (только для планирования) и Оценка ТБ ->
«Оценка ТБ» — проверка остаётся в карте, пока её не оценят. «Завершено» ставит только согласование строки рейтинга
суперадмином. Ручная смена статуса и даты окончания этапа правит этапы плана (этап может длиться 0 дней, день стыка
считается по крайнему этапу); перенос срока проверки требует причины и пишется в task_extensions.
"""
import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import app as backend
import audit_map_import as amap
from auth import hash_kody
from db import TrackerDB, TASK_STAGE_ORDER


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / 'test.db'
    db = TrackerDB(path)
    db.user_create('test_admin', hash_kody('test-only'), 'admin', 'Test admin', '')
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'db_path': str(path), 'secret_key': 'test-only-secret'}))
    monkeypatch.setattr(backend, 'CONFIG_PATH', config)
    monkeypatch.setattr(backend, 'TrackerDB', lambda _p: db)
    monkeypatch.setattr(backend, '_read_release_version', lambda: '')
    holder = {}

    def plugins(_path, app, store, hooks):
        from plugins import rating as rating_plugin
        rating_plugin.register(app, store, hooks)
        holder['m'] = rating_plugin
        return [{'name': 'rating'}]

    monkeypatch.setattr(backend, 'load_plugins', plugins)
    app = backend.create_app()
    app.config.update(TESTING=True)
    amap.ensure_columns(db)
    yield app, db, holder['m']
    db._reset_conn()


def as_user(app, uid):
    client = app.test_client()
    with client.session_transaction() as session:
        session['uid'] = uid
        session['csrf'] = 'test-csrf'
    return client


def post(c, url, body):
    return c.post(url, json=body, headers={'X-CSRF-Token': 'test-csrf'})


def day(n):
    return (amap.samara_today() + timedelta(days=n)).isoformat()


def plan(**starts):
    """Даты начала этапов по смещению от сегодня: plan(подготовка=-10, проверка_нжя=-3)."""
    return {'stage_%s_start' % k: day(v) for k, v in starts.items()}


def add_task(db, tid, map_status='', status='active', points='', **stages):
    fields = dict(id=tid, name='Проверка ' + tid, created_at=day(-90), status=status, task_kind='audit',
                  task_type='корпоративная', deadline=day(60), map_lead_tb='ББ', map_status=map_status,
                  map_scores_json='{"ББ": 1}', map_points_json=points, completed_at='')
    fields.update(stages)
    db.exec('INSERT INTO tasks (' + ','.join('"%s"' % k for k in fields) + ') VALUES (' +
            ','.join('?' for _ in fields) + ')', tuple(fields.values()))


def full_project(db):
    """Обязательные поля строки «Таблицы текущих проектов» — заполнены допустимыми значениями."""
    out = {}
    for f in amap.project_fields(db):
        if f['required']:
            out[f['name']] = f['options'][0] if f['options'] else (1 if f['numeric'] else 'тест')
    return json.dumps(out, ensure_ascii=False)


def row(db, tid):
    return db.query_one('SELECT status, map_status, completed_at FROM tasks WHERE id=?', (tid,))


# ---------- связка этап -> статус ----------
@pytest.mark.parametrize('stage,expected', [
    ('подготовка', 'Подготовка'), ('проверка_нжя', 'Проверка'), ('проверка_соглЦА', 'Проверка'),
    ('ос_проф', 'Реализация'), ('реализация_возражения', 'Реализация'), ('реализация_согласования', 'Реализация'),
    ('запас', 'Оценка'), ('оценка_тб', 'Оценка')])
def test_stage_to_status(stage, expected):
    t = {'stage_%s_start' % k: day(i - len(TASK_STAGE_ORDER)) for i, k in enumerate(TASK_STAGE_ORDER)}
    i = TASK_STAGE_ORDER.index(stage)
    for k in TASK_STAGE_ORDER[i + 1:]:
        t['stage_%s_start' % k] = day(5 + TASK_STAGE_ORDER.index(k))
    assert amap.plan_status(t) == (expected, stage)


def test_stage_mapping_covers_all_stages():
    assert set(amap.STAGE_STATUS) == set(TASK_STAGE_ORDER)


def test_plan_before_start_and_no_plan():
    assert amap.plan_status(plan(подготовка=3, проверка_нжя=10)) == ('План', None)
    assert amap.plan_status({}) == (None, None)
    assert amap.plan_info({}) is None
    assert amap.plan_status(plan(проверка_нжя=-5, оценка_тб=20))[0] == 'Проверка'
    assert amap.plan_status(plan(подготовка=-5, реализация_возражения=0))[0] == 'Реализация'


def test_status_list_and_aliases():
    assert amap.statuses(None) == ['План', 'Подготовка', 'Проверка', 'Реализация', 'Оценка', 'Завершено', 'Отмена']
    assert amap.canon_status('оценка') == amap.canon_status('оценка тб') == 'Оценка'
    assert amap.canon_status(' отмена ') == 'Отмена'


def test_migration_estimate_to_eval(env):
    app, db, m = env
    add_task(db, 'a', map_status='Оценка')
    amap.ensure_columns(db)
    assert (row(db, 'a')['map_status'], row(db, 'a')['status']) == ('Оценка', 'active')


# ---------- этапы 0 дней ----------
def test_zero_day_stage_allowed_and_latest_stage_counts():
    from db import _validate_task_stages, _compute_task_stages
    assert _validate_task_stages({'запас': day(0), 'оценка_тб': day(0)}) == (True, None)
    assert _validate_task_stages({'запас': day(1), 'оценка_тб': day(0)})[0] is False
    t = dict(deadline=day(30), **plan(реализация_согласования=-5, запас=0, оценка_тб=0))
    assert amap.plan_status(t) == ('Оценка', 'оценка_тб')
    st = _compute_task_stages(t)
    assert amap._stage_at(st, day(0))['key'] == 'оценка_тб'      # запас 0 дней не активен
    assert amap._stage_at(st, day(-1))['key'] == 'реализация_согласования'


# ---------- пересчёт по плану ----------
def test_sync_follows_plan_and_keeps_tasks_without_plan(env):
    app, db, m = env
    add_task(db, 'prep', map_status='Проверка', **plan(подготовка=-2, проверка_нжя=5))
    add_task(db, 'future', map_status='Проверка', **plan(подготовка=4))
    add_task(db, 'excel', map_status='Реализация')
    add_task(db, 'cancel', map_status='Отмена', status='cancelled', **plan(подготовка=-2))
    add_task(db, 'done', map_status='Завершено', status='done', **plan(подготовка=-30, реализация_возражения=5))
    ch = {x['id']: x['to'] for x in amap.sync_plan_statuses(db)}
    assert ch == {'prep': 'Подготовка', 'future': 'План'}
    assert row(db, 'excel')['map_status'] == 'Реализация'
    assert row(db, 'cancel')['map_status'] == 'Отмена'
    assert (row(db, 'done')['map_status'], row(db, 'done')['status']) == ('Завершено', 'done')  # после согласования финально
    assert amap.sync_plan_statuses(db) == []


def test_eval_by_plan_stays_active_then_dates_moved_back(env):
    app, db, m = env
    add_task(db, 'x', map_status='Реализация', **plan(реализация_согласования=-10, запас=-4, оценка_тб=-1))
    amap.sync_plan_statuses(db)
    assert (row(db, 'x')['map_status'], row(db, 'x')['status']) == ('Оценка', 'active')
    db.exec('UPDATE tasks SET "stage_запас_start"=?, "stage_оценка_тб_start"=? WHERE id=?', (day(20), day(30), 'x'))
    assert amap.sync_plan_statuses(db)[0]['to'] == 'Реализация'


def test_notify_admins_when_eval_without_points(env):
    app, db, m = env
    sa = db.user_create('sa', hash_kody('x'), 'superadmin', 'SA', '')
    us = db.user_create('us', hash_kody('x'), 'user', 'U', '')
    add_task(db, 'x', map_status='Реализация', **plan(реализация_согласования=-5, оценка_тб=0))
    amap.sync_plan_statuses(db)
    to = {r['to_user_id'] for r in db.query("SELECT to_user_id FROM notifications WHERE kind='rating_eval' AND task_id='x'")}
    assert to == {1, sa} and us not in to
    amap.sync_plan_statuses(db)
    assert db.query_one("SELECT COUNT(*) n FROM notifications WHERE kind='rating_eval'")['n'] == 2


def test_approval_completes_eval_task(env):
    app, db, m = env
    for pos, n in enumerate(['№', 'Название проекта']):
        db.exec('INSERT INTO rating_project_columns (pos, name) VALUES (?,?)', (pos, n))
    add_task(db, 'x', map_status='Оценка')
    add_task(db, 'y', map_status='Реализация')
    db.exec('INSERT INTO rating_task_links (task_id, row_pos, created) VALUES (?,?,1)', ('y', 7))
    with db.transaction() as tx:
        assert amap.complete_after_approval(tx, 5, {'1': 'Проверка x'}) == ['x']
        assert amap.complete_after_approval(tx, 7, {'1': 'другое'}) == []   # не в «Оценка ТБ» — не завершается
    r = db.query_one('SELECT status, map_status, completed_at FROM tasks WHERE id=?', ('x',))
    assert (r['map_status'], r['status'], r['completed_at']) == ('Завершено', 'done', amap.samara_today().isoformat())
    assert db.query_one('SELECT row_pos FROM rating_task_links WHERE task_id=?', ('x',))['row_pos'] == 5


# ---------- нагрузка без дат этапов ----------
def test_load_stages_from_map_without_plan():
    t = {'id': 'v', 'deadline': day(60), 'map_status': 'Проверка', 'map_plan_end': day(20), 'task_kind': 'audit', 'status': 'active'}
    st = amap.load_stages(t)
    assert len(st) == 1 and st[0]['start'] == day(0) and st[0]['end'] == day(20) and st[0]['weight'] == 1.0
    ru = lambda n: '%d %s' % (date.fromisoformat(day(n)).day, list(amap._MONTHS_RU)[date.fromisoformat(day(n)).month - 1 + (date.fromisoformat(day(n)).month > 5)])
    st = amap.load_stages(dict(t, map_plan_end=ru(20)))
    assert st[0]['end'] == day(20)                    # v1.26: дата без года — ближайший к сегодня год
    assert not any(x['start'] for x in amap.load_stages(dict(t, map_plan_end=day(-1))))   # вариант 2: просрочка — нагрузки нет
    assert all(not st['start'] and not st['end'] for st in amap.load_stages(dict(t, map_plan_end='tbt')))  # не дата: без нагрузки, deadline не fallback
    assert all(st['weight'] == 0 for st in amap.load_stages(dict(t, map_status='Оценка')))  # видимый этап оценки имеет нулевую нагрузку


# ---------- API: ручная смена статуса правит план ----------
def stages_of(db, tid):
    r = db.query_one('SELECT * FROM tasks WHERE id=?', (tid,))
    return {k: r['stage_%s_start' % k] or '' for k in TASK_STAGE_ORDER}, r['deadline']


def test_state_gives_plan_and_map_end(env):
    app, db, m = env
    add_task(db, 'x', map_status='Проверка', **plan(подготовка=-10, ос_проф=-1, оценка_тб=10))
    add_task(db, 'y', map_status='Проверка')
    db.exec('UPDATE tasks SET map_plan_end=? WHERE id=?', (day(5), 'y'))
    d = as_user(app, 1).get('/api/tracker/state').get_json()
    t = {x['id']: x for x in d['tasks']}
    assert t['x']['map_status'] == 'Реализация' and t['x']['map_end'] == day(9)
    assert t['y']['plan'] is None and t['y']['map_end'] == day(5)
    assert d['map_statuses'] == list(amap.STATUS_LIST)


def test_manual_forward_status_rewrites_stages(env):
    app, db, m = env
    add_task(db, 'x', map_status='Проверка', **plan(подготовка=-20, проверка_нжя=-10, проверка_соглЦА=3, ос_проф=10, оценка_тб=20))
    c = as_user(app, 1)
    before = stages_of(db, 'x')
    r = post(c, '/api/tracker/map/task', {'id': 'x', 'map_status': 'Реализация', 'dry_run': True})
    assert r.status_code == 200 and r.get_json()['dry_run'] and stages_of(db, 'x') == before   # предпросмотр не пишет
    r = post(c, '/api/tracker/map/task', {'id': 'x', 'map_status': 'Реализация'})
    assert r.status_code == 200, r.get_json()
    st, dl = stages_of(db, 'x')
    assert st['проверка_соглЦА'] == day(0) and st['ос_проф'] == day(0)   # соглЦА — 0 дней на стыке
    assert row(db, 'x')['map_status'] == 'Реализация' and dl == day(60)
    assert amap.sync_plan_statuses(db) == []


def test_extension_needs_reason_and_is_recorded(env):
    app, db, m = env
    add_task(db, 'x', map_status='Реализация', **plan(ос_проф=-30, реализация_согласования=-20, запас=-10, оценка_тб=-5))
    c = as_user(app, 1)
    r = post(c, '/api/tracker/map/task', {'id': 'x', 'map_status': 'Реализация', 'plan_end': day(10)})
    assert r.status_code == 400 and r.get_json()['need_reason']
    r = post(c, '/api/tracker/map/task', {'id': 'x', 'map_status': 'Реализация', 'plan_end': day(10), 'reason': 'ТБ не прислал возражения'})
    assert r.status_code == 200, r.get_json()
    st, dl = stages_of(db, 'x')
    assert st['запас'] == day(11) and row(db, 'x')['map_status'] == 'Реализация'
    e = db.query_one('SELECT * FROM task_extensions WHERE task_id=?', ('x',))
    assert e['comment'] == 'ТБ не прислал возражения' and e['new_deadline'] == dl and e['prev_deadline'] == day(60)
    assert dl == day(60)  # карта не меняет baseline
    assert e['days_added'] == 21  # конец реализации: day(-11) -> day(10)
    assert json.loads(e['prev_stages_json'])['реализация_согласования']['end'] == day(-11)
    assert json.loads(e['new_stages_json'])['реализация_согласования']['end'] == day(10)
    # бэклог п.2: продление приходит в ответе и в state — для значка ↻N и подсказки в столбце «Дедлайн»
    x = r.get_json()['task']['extensions']
    assert len(x) == 1 and x[0]['reason'] == 'ТБ не прислал возражения' and x[0]['new'] == dl and x[0]['prev'] == day(60)
    d = as_user(app, 1).get('/api/tracker/state').get_json()
    t = {k['id']: k for k in d['tasks']}
    assert t['x']['extensions'] == x


def test_extensions_by_task_groups_and_tolerates_old_db(env):
    app, db, m = env
    add_task(db, 'a'); add_task(db, 'b')
    db.exec('CREATE TABLE IF NOT EXISTS task_extensions (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, '
            'extended_at TEXT NOT NULL, days_added INTEGER NOT NULL, prev_deadline TEXT DEFAULT \'\', new_deadline TEXT DEFAULT \'\', '
            'comment TEXT DEFAULT \'\')')
    for at, days, prev, new, why in (('2026-12-02 10:00:00', 5, '2026-12-10', '2026-12-15', 'вторая'),
                                     ('2026-11-01 09:00:00', 10, '2026-11-30', '2026-12-10', 'первая')):
        db.exec('INSERT INTO task_extensions (task_id, extended_at, days_added, prev_deadline, new_deadline, comment) '
                'VALUES (?,?,?,?,?,?)', ('a', at, days, prev, new, why))
    x = amap.extensions_by_task(db)
    assert [e['reason'] for e in x['a']] == ['первая', 'вторая'] and 'b' not in x   # по дате, только продлённые
    assert x['a'][0] == {'at': '2026-11-01', 'days': 10, 'prev': '2026-11-30', 'new': '2026-12-10', 'reason': 'первая'}
    assert amap.extensions_by_task(db, ['b']) == {} and amap.extensions_by_task(db, []) == {}
    db.exec('DROP TABLE task_extensions')
    assert amap.extensions_by_task(db) == {}   # старая БД без таблицы — без ошибки


def test_manual_done_rejected_cancel_allowed(env):
    app, db, m = env
    add_task(db, 'x', map_status='Реализация')
    c = as_user(app, 1)
    r = post(c, '/api/tracker/map/task', {'id': 'x', 'map_status': 'Завершено'})
    assert r.status_code == 400 and 'автоматически' in r.get_json()['error']
    add_task(db, 'y', map_status='Подготовка', **plan(подготовка=-3, проверка_нжя=10))
    r = post(c, '/api/tracker/map/task', {'id': 'y', 'map_status': 'Отмена'})
    assert r.status_code == 200 and (row(db, 'y')['map_status'], row(db, 'y')['status']) == ('Отмена', 'cancelled')
    amap.sync_plan_statuses(db)
    assert row(db, 'y')['map_status'] == 'Отмена'


def test_removed_statuses_rejected(env):
    app, db, m = env
    add_task(db, 'x', map_status='Проверка')
    for v in ('В работе', 'Непонятный'):
        assert post(as_user(app, 1), '/api/tracker/map/task', {'id': 'x', 'map_status': v}).status_code == 400


def test_read_all_global_removed(env):
    app, db, m = env
    r = post(as_user(app, 1), '/api/notifications/read_all', {})
    assert r.status_code in (404, 405)
