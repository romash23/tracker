"""П.6: связь «Карты проверок» с Гантом («План проверок») и окном «Карманы».
Только временные SQLite-базы; БД приложения не открывается.
- Гант показывает проверку карты без дат (строка без полосы, no_date) и просроченную до начала окна.
- «Просрочено» в Ганте для проверок — по «Дате планируемого завершения» этапа, как в карте; deadline — baseline.
- Карманы: год проверки без даты начала — из названия кармана (ПВР_2026) или окончания этапа.
"""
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
from db import TrackerDB

TODAY = date(2026, 12, 16)


def day(n):
    return (TODAY + timedelta(days=n)).isoformat()


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = TrackerDB(tmp_path / 'p6.db')
    db.user_create('p6_admin', hash_kody('test-only'), 'admin', 'Admin', '')
    db.upsert_department('bank', 'ББ', '#123456')
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'db_path': db.path, 'secret_key': 'p6-test-secret'}))
    monkeypatch.setattr(backend, 'CONFIG_PATH', config)
    monkeypatch.setattr(backend, 'TrackerDB', lambda path: db)
    monkeypatch.setattr(backend, '_read_release_version', lambda: '')
    monkeypatch.setattr(amap, 'samara_today', lambda: TODAY)

    def plugins(path, app, store, hooks):
        from plugins import gantt, pockets
        gantt.register(app, store, hooks)
        pockets.register(app, store, hooks)
        return []
    monkeypatch.setattr(backend, 'load_plugins', plugins)
    app = backend.create_app()
    app.config.update(TESTING=True)
    amap.ensure_columns(db)
    client = app.test_client()
    with client.session_transaction() as session:
        session['uid'] = 1
        session['csrf'] = 'p6-csrf'
    yield client, db
    db._reset_conn()


def add(db, tid, **fields):
    row = dict(id=tid, name='P6 ' + tid, status='active', task_kind='audit', task_type='корпоративная',
               start_date=None, deadline=None, lead_department='bank', map_status='Проверка', created_at=day(-30))
    row.update(fields)
    db.exec('INSERT INTO tasks (' + ','.join('"%s"' % k for k in row) + ') VALUES (' +
            ','.join('?' for _ in row) + ')', tuple(row.values()))
    db.exec('INSERT INTO task_departments(task_id,department_id,share) VALUES (?, ?, 100)', (tid, 'bank'))


def gantt(c, a, b, kind='audit,other'):
    r = c.get('/api/plugins/gantt/data?from=%s&to=%s&task_kind=%s' % (a, b, kind))
    assert r.status_code == 200, r.json
    return {t['id']: t for t in r.json['tasks']}


def test_undated_map_audit_is_a_row_without_bar(env):
    c, db = env
    add(db, 'nd', map_status='Реализация')
    add(db, 'nd_done', status='done', map_status='Завершено')
    add(db, 'nd_cancel', status='cancelled', map_status='Отмена')
    rows = gantt(c, day(0), day(30))
    assert rows['nd']['no_date'] is True and rows['nd']['overdue'] is False
    assert rows['nd']['stage_end'] == '' and not any(s.get('start') for s in rows['nd']['stages'])
    # решение 24.12: завершённые не показываем, отменённые без дат — строка с пометкой «отменена»
    assert 'nd_done' not in rows
    assert rows['nd_cancel']['no_date'] is True and rows['nd_cancel']['closed'] == 'cancelled'


def test_overdue_follows_stage_end_not_baseline_deadline(env):
    c, db = env
    add(db, 'late', deadline=day(300), map_plan_end=day(-3))          # этап прошёл, baseline в будущем
    add(db, 'fine', deadline=day(-5), map_plan_end=day(10))           # baseline прошёл, этап ещё идёт
    add(db, 'gone', deadline=day(-40), map_plan_end=day(-3), map_status='Отмена')
    add(db, 'other', task_kind='other', start_date=day(-10), deadline=day(-2), map_status='')
    wide = gantt(c, day(-5), day(30))
    assert wide['late']['overdue'] is True and wide['late']['stage_end'] == day(-3)
    assert wide['fine']['overdue'] is False and wide['fine']['deadline'] == day(-5)
    assert wide['other']['overdue'] is False                            # «Прочее»: baseline не является концом периода
    assert wide['gone']['overdue'] is False          # отменённая в окне видна как раньше, но не «просрочена»
    # окно после окончания этапа: просроченная проверка остаётся строкой (как красная дата в карте)
    later = gantt(c, day(0), day(30))
    assert later['late']['overdue'] is True and later['late']['no_date'] is False
    assert 'gone' not in later
    assert amap.stage_overdue(db.query_one("SELECT * FROM tasks WHERE id='late'")) is True
    assert amap.stage_overdue(db.query_one("SELECT * FROM tasks WHERE id='fine'")) is False


def test_future_dated_audit_outside_window_is_not_added(env):
    c, db = env
    add(db, 'future', **{'stage_проверка_нжя_start': day(60), 'deadline': day(120)})   # этап плана позже окна
    assert 'future' not in gantt(c, day(0), day(30))
    assert 'future' in gantt(c, day(50), day(80))


def _pockets(db):
    for name, y, pc in [('ПВР', 2026, 2), ('ПВР', 2027, 3), ('ММБ', 2026, 1)]:
        db.exec('INSERT INTO pockets (name, direction, year, is_active, sort, plan_count) VALUES (?,?,?,?,?,?)',
                (name, 'корпоративная', y, 1, 1, pc))


def _pk(c, year):
    r = c.get('/api/plugins/pockets/data?year=%d' % year)
    assert r.status_code == 200, r.json
    return r.json


def test_pocket_year_without_start_date(env):
    c, db = env
    _pockets(db)
    add(db, 'a', pocket='ПВР_2026')                                   # год из названия кармана
    add(db, 'b', pocket='ПВР', map_plan_end='2027-01-20')             # год из окончания этапа
    add(db, 'c', pocket='ПВР', start_date='2026-03-01')               # дата начала главнее
    add(db, 'd', pocket='ПВР_2026', status='cancelled', map_status='Отмена')
    add(db, 'e', pocket='ПВР_2027', start_date='2026-05-01')          # другой год в названии — не склеиваем
    add(db, 'f', pocket='ММБ')                                         # дат нет вовсе — ни в один год
    y26, y27 = _pk(c, 2026), _pk(c, 2027)
    fact26 = {p['name']: p['fact'] for p in y26['pockets']}
    fact27 = {p['name']: p['fact'] for p in y27['pockets']}
    assert fact26 == {'ПВР': 2, 'ММБ': 0} and fact27 == {'ПВР': 1}
    m = y26['matrices']['corp']
    assert m['total_tasks'] == 3 and [x['name'] for x in m['cols'] if x['unknown']] == ['ПВР_2027']
    assert set(m['tasks']) == {'a', 'c', 'e'} and m['tasks']['a']['pocket'] == 'ПВР'
    from plugins.pockets import task_year, split_pocket_year
    assert task_year(db.query_one("SELECT * FROM tasks WHERE id='f'")) is None
    assert split_pocket_year('Резервы под кредитные убытки 2026') == ('Резервы под кредитные убытки', 2026)
    assert split_pocket_year('ПВР') == ('ПВР', None)


def test_rename_and_delete_use_same_year_rule(env):
    c, db = env
    _pockets(db)
    add(db, 'a', pocket='ПВР_2026')
    add(db, 'b', pocket='ПВР', map_plan_end='2027-01-20')
    add(db, 'c', pocket='ПВР', start_date='2026-03-01')
    pid = db.query_one("SELECT id FROM pockets WHERE name='ПВР' AND year=2026")['id']
    h = {'X-CSRF-Token': 'p6-csrf'}
    r = c.post('/api/plugins/pockets/bulk', headers=h, json={'year': 2026, 'lists': {'корпоративная': {
        'items': [{'id': pid, 'name': 'ПВР', 'is_active': True, 'plan_count': 2}], 'deleted': [
            db.query_one("SELECT id FROM pockets WHERE name='ММБ'")['id']]}}})
    assert r.status_code == 200, r.json                                  # ММБ не используется — удаляется
    r = c.post('/api/plugins/pockets/bulk', headers=h, json={'year': 2026, 'lists': {'корпоративная': {
        'items': [], 'deleted': [pid]}}})
    assert r.status_code == 400 and '2 проверк' in r.json['error']       # ПВР_2026 тоже считается
    r = c.post('/api/plugins/pockets/save', headers=h, json={'id': pid, 'name': 'ПВР-К', 'direction': 'корпоративная',
                                                            'is_active': True, 'year': 2026})
    assert r.status_code == 200 and r.json['renamed_in_tasks'] == 2, r.json
    got = {t['id']: t['pocket'] for t in db.query('SELECT id, pocket FROM tasks')}
    assert got == {'a': 'ПВР-К_2026', 'b': 'ПВР', 'c': 'ПВР-К'}
    assert {p['name']: p['fact'] for p in _pk(c, 2026)['pockets']} == {'ПВР-К': 2}
    pid2 = db.query_one("SELECT id FROM pockets WHERE name='ПВР-К'")['id']
    r = c.post('/api/plugins/pockets/bulk', headers=h, json={'year': 2026, 'lists': {'корпоративная': {
        'items': [{'id': pid2, 'name': 'ПВР', 'is_active': True, 'plan_count': 2}], 'deleted': []}}})
    assert r.status_code == 200 and r.json.get('renamed_in_tasks') == 2, r.json
    got = {t['id']: t['pocket'] for t in db.query('SELECT id, pocket FROM tasks')}
    assert got == {'a': 'ПВР_2026', 'b': 'ПВР', 'c': 'ПВР'}
