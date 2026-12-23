"""v1.24 (бэклог п.3): «Статус АП» в карте проверок считается по этапам плана.

Связка (Р. Марюков, 23.12.2026): этапы ещё не начались -> «План»; Подготовка -> «Подготовка»; Проверка НЖЯ и
Проверка согл. ЦА -> «Проверка»; ОС проф., Реализация возражения и согласования -> «Реализация»; «Запас» своего
статуса не имеет (только для планирования, после Реализации согласования сразу идёт Оценка ТБ) — «Завершено»;
Оценка ТБ -> «Завершено». Вручную — только «Отмена». Проверка без дат этапов сохраняет статус из файла или ручной.
Переход в «Завершено» баллов не требует: администраторам уходит уведомление rating_eval, если баллов не хватает.
Сдвиг этапов назад выводит проверку из «Завершено» (статус трекера active, строка рейтинга убирается).
"""
import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import json
import sys
from datetime import timedelta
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
    ('запас', 'Завершено'), ('оценка_тб', 'Завершено')])
def test_stage_to_status(stage, expected):
    t = {'stage_%s_start' % k: day(i - len(TASK_STAGE_ORDER)) for i, k in enumerate(TASK_STAGE_ORDER)}
    i = TASK_STAGE_ORDER.index(stage)
    for k in TASK_STAGE_ORDER[i + 1:]:
        t['stage_%s_start' % k] = day(5 + TASK_STAGE_ORDER.index(k))  # следующие этапы — впереди
    assert amap.plan_status(t) == (expected, stage)


def test_stage_mapping_covers_all_stages():
    assert set(amap.STAGE_STATUS) == set(TASK_STAGE_ORDER)


def test_plan_before_start_and_no_plan():
    assert amap.plan_status(plan(подготовка=3, проверка_нжя=10)) == ('План', None)
    assert amap.plan_status({}) == (None, None)
    assert amap.plan_info({}) is None
    # частичный план: заполнены не все этапы — текущий = последний начавшийся
    assert amap.plan_status(plan(проверка_нжя=-5, оценка_тб=20))[0] == 'Проверка'
    # день начала этапа уже относится к нему
    assert amap.plan_status(plan(подготовка=-5, реализация_возражения=0))[0] == 'Реализация'


def test_status_list_and_aliases():
    assert amap.statuses(None) == ['План', 'Подготовка', 'Проверка', 'Реализация', 'Завершено', 'Отмена']
    assert amap.canon_status('оценка') == 'Завершено'
    assert amap.canon_status(' отмена ') == 'Отмена'


def test_migration_estimate_to_done(env):
    app, db, m = env
    add_task(db, 'a', map_status='Оценка')
    add_task(db, 'b', map_status='Оценка', status='cancelled')
    amap.ensure_columns(db)
    assert (row(db, 'a')['map_status'], row(db, 'a')['status']) == ('Завершено', 'done')
    assert (row(db, 'b')['map_status'], row(db, 'b')['status']) == ('Завершено', 'cancelled')


# ---------- пересчёт по плану ----------
def test_sync_follows_plan_and_keeps_tasks_without_plan(env):
    app, db, m = env
    add_task(db, 'prep', map_status='Проверка', **plan(подготовка=-2, проверка_нжя=5))
    add_task(db, 'future', map_status='Проверка', **plan(подготовка=4))
    add_task(db, 'excel', map_status='Реализация')                     # дат этапов нет — статус из файла
    add_task(db, 'cancel', map_status='Отмена', status='cancelled', **plan(подготовка=-2))
    add_task(db, 'cancel_tr', map_status='Проверка', status='cancelled', **plan(оценка_тб=-2))
    ch = {x['id']: x['to'] for x in amap.sync_plan_statuses(db)}
    assert ch == {'prep': 'Подготовка', 'future': 'План'}
    assert row(db, 'excel')['map_status'] == 'Реализация'
    assert (row(db, 'cancel')['map_status'], row(db, 'cancel_tr')['status']) == ('Отмена', 'cancelled')
    assert amap.sync_plan_statuses(db) == []  # повторно ничего не меняется


def test_done_by_plan_then_dates_moved_back(env):
    app, db, m = env
    add_task(db, 'x', map_status='Реализация', points='{"ББ": 4}',
             map_project_json=json.dumps({'Квартал': 'Зима 2026'}, ensure_ascii=False),
             **plan(реализация_возражения=-20, реализация_согласования=-10, запас=-4, оценка_тб=-1))
    amap.sync_plan_statuses(db)
    r = row(db, 'x')
    assert (r['map_status'], r['status'], r['completed_at']) == ('Завершено', 'done', day(0))
    # «по плану уже оценка, но застряли на реализации»: админ сдвигает этапы задним числом
    db.exec('UPDATE tasks SET "stage_запас_start"=?, "stage_оценка_тб_start"=? WHERE id=?', (day(20), day(30), 'x'))
    out = amap.sync_plan_statuses(db)
    assert out == [{'id': 'x', 'from': 'Завершено', 'to': 'Реализация', 'stage': 'реализация_согласования'}]
    r = row(db, 'x')
    assert (r['map_status'], r['status'], r['completed_at']) == ('Реализация', 'active', '')
    assert amap.rating_rows(db)['x']['eligible'] is False


def test_rating_row_leaves_when_status_leaves_done(env):
    app, db, m = env
    for pos, n in enumerate(['№', 'Название проекта', 'Направление', 'Карман']):
        db.exec('INSERT INTO rating_project_columns (pos, name) VALUES (?,?)', (pos, n))
    db.exec('UPDATE rating_state SET version=1 WHERE id=1')  # таблица рейтинга уже заведена
    add_task(db, 'x', map_status='Реализация', points='{"ББ": 4}', map_project_json=full_project(db),
             **plan(реализация_согласования=-10, оценка_тб=-1))
    amap.sync_plan_statuses(db)
    m.sync_tasks(db)
    assert amap.rating_rows(db)['x']['eligible'], amap.rating_rows(db)['x']
    assert db.query_one('SELECT COUNT(*) n FROM rating_task_links WHERE task_id=?', ('x',))['n'] == 1
    db.exec('UPDATE tasks SET "stage_оценка_тб_start"=? WHERE id=?', (day(15), 'x'))
    amap.sync_plan_statuses(db)
    m.sync_tasks(db)
    assert db.query_one('SELECT COUNT(*) n FROM rating_task_links WHERE task_id=?', ('x',))['n'] == 0


def test_notify_admins_when_done_without_points(env):
    app, db, m = env
    sa = db.user_create('sa', hash_kody('x'), 'superadmin', 'SA', '')
    us = db.user_create('us', hash_kody('x'), 'user', 'U', '')
    add_task(db, 'x', map_status='Реализация', **plan(реализация_согласования=-5, оценка_тб=0))
    amap.sync_plan_statuses(db)
    to = {r['to_user_id'] for r in db.query("SELECT to_user_id FROM notifications WHERE kind='rating_eval' AND task_id='x'")}
    assert to == {1, sa} and us not in to
    amap.sync_plan_statuses(db)  # статус не менялся — повторного уведомления нет
    assert db.query_one("SELECT COUNT(*) n FROM notifications WHERE kind='rating_eval'")['n'] == 2


def test_no_notice_when_points_present(env):
    app, db, m = env
    db.user_create('sa', hash_kody('x'), 'superadmin', 'SA', '')
    add_task(db, 'x', map_status='Реализация', points='{"ББ": 3}', map_project_json=full_project(db), **plan(оценка_тб=-1))
    add_task(db, 'y', map_status='Реализация', points='{"ББ": 3}', **plan(оценка_тб=-1))  # поля строки не заполнены
    amap.sync_plan_statuses(db)
    assert row(db, 'x')['map_status'] == row(db, 'y')['map_status'] == 'Завершено'
    got = {r['task_id'] for r in db.query("SELECT task_id FROM notifications WHERE kind='rating_eval'")}
    assert got == {'y'}


# ---------- API ----------
def test_state_gives_plan_and_recomputes(env):
    app, db, m = env
    add_task(db, 'x', map_status='Проверка', **plan(подготовка=-10, ос_проф=-1))
    add_task(db, 'y', map_status='Проверка')
    d = as_user(app, 1).get('/api/tracker/state').get_json()
    t = {x['id']: x for x in d['tasks']}
    assert t['x']['map_status'] == 'Реализация'
    assert t['x']['plan'] == {'status': 'Реализация', 'stage': 'ос_проф', 'stage_label': 'ОС проф.'}
    assert t['y']['plan'] is None and t['y']['map_status'] == 'Проверка'
    assert d['map_statuses'] == list(amap.STATUS_LIST)


def test_manual_status_only_cancel_for_planned(env):
    app, db, m = env
    add_task(db, 'x', map_status='Подготовка', **plan(подготовка=-3, проверка_нжя=10))
    c = as_user(app, 1)
    r = post(c, '/api/tracker/map/task', {'id': 'x', 'map_status': 'Проверка'})
    assert r.status_code == 400 and 'по плану' in r.get_json()['error'] and r.get_json()['plan']['status'] == 'Подготовка'
    r = post(c, '/api/tracker/map/task', {'id': 'x', 'map_status': 'Отмена'})
    assert r.status_code == 200 and (row(db, 'x')['map_status'], row(db, 'x')['status']) == ('Отмена', 'cancelled')
    amap.sync_plan_statuses(db)
    assert row(db, 'x')['map_status'] == 'Отмена'      # отмена важнее плана
    r = post(c, '/api/tracker/map/task', {'id': 'x', 'map_status': 'Подготовка'})  # снять отмену = вернуть план
    assert r.status_code == 200 and (row(db, 'x')['map_status'], row(db, 'x')['status']) == ('Подготовка', 'active')


def test_manual_done_without_points_not_blocked(env):
    app, db, m = env
    add_task(db, 'x', map_status='Реализация')  # без плана — статус ручной
    r = post(as_user(app, 1), '/api/tracker/map/task', {'id': 'x', 'map_status': 'Завершено'})
    assert r.status_code == 200, r.get_json()
    assert (row(db, 'x')['map_status'], row(db, 'x')['status']) == ('Завершено', 'done')
    # автор правки — admin 1 — уведомление себе не получает; других админов нет
    assert db.query_one("SELECT COUNT(*) n FROM notifications WHERE kind='rating_eval'")['n'] == 0
    sa = db.user_create('sa', hash_kody('x'), 'superadmin', 'SA', '')
    add_task(db, 'y', map_status='Реализация')
    assert post(as_user(app, 1), '/api/tracker/map/task', {'id': 'y', 'map_status': 'Завершено'}).status_code == 200
    assert [r['to_user_id'] for r in db.query("SELECT to_user_id FROM notifications WHERE kind='rating_eval'")] == [sa]


def test_removed_statuses_rejected(env):
    app, db, m = env
    add_task(db, 'x', map_status='Проверка')
    for v in ('В работе', 'Непонятный'):
        assert post(as_user(app, 1), '/api/tracker/map/task', {'id': 'x', 'map_status': v}).status_code == 400


def test_read_all_global_removed(env):
    app, db, m = env
    r = post(as_user(app, 1), '/api/notifications/read_all', {})
    assert r.status_code in (404, 405)
