import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import io
import json
import shutil
import sqlite3
import sys
from datetime import date
from pathlib import Path
from contextlib import contextmanager

import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import audit_map_import as amap
from plugins import rating


class DB:
    def __init__(self, path):
        self.path = str(path)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row

    def exec(self, sql, args=()):
        return self.conn.execute(sql, args)

    def query(self, sql, args=()):
        return [dict(r) for r in self.exec(sql, args)]

    def query_one(self, sql, args=()):
        rows = self.query(sql, args)
        return rows[0] if rows else None

    def get_setting(self, key, default=None):
        r = self.query_one('SELECT value FROM settings WHERE key=?', (key,))
        return r['value'] if r else default

    def set_setting(self, key, value):
        self.exec('INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)', (key, value))

    @contextmanager
    def transaction(self):
        try:
            yield self
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise


@pytest.fixture
def db(tmp_path, monkeypatch):
    d = DB(tmp_path / 'tracker.db')
    d.conn.executescript((CORE / 'schema.sql').read_text())
    for name in ['lead_department', 'task_kind', 'task_type', 'pocket', 'completed_at']:
        if name not in {r['name'] for r in d.query('PRAGMA table_info(tasks)')}:
            d.exec('ALTER TABLE tasks ADD COLUMN "' + name + '" TEXT')
    from db import TASK_STAGE_COLS
    for name in TASK_STAGE_COLS:
        if name not in {r['name'] for r in d.query('PRAGMA table_info(tasks)')}:
            d.exec('ALTER TABLE tasks ADD COLUMN "' + name + '" TEXT')
    amap.ensure_columns(d)
    rating._ensure_schema(d)
    d.exec('UPDATE rating_state SET version=1 WHERE id=1')
    for i, q in enumerate(['Лето 2027', 'Осень 2026', 'Зима 2027', 'Весна 2027']):
        d.exec('INSERT INTO rating_quarters(pos,name) VALUES (?,?)', (i, q))
        d.exec('INSERT INTO rating_staff(quarter,bank,value) VALUES (?,?,?)', (q, 'ББ', [12, 2, 4, 8][i]))
        d.exec('INSERT INTO rating_scores(row_pos,bank,quarter_pos,value) VALUES (0,?,?,99)', ('ББ', i))
    columns = ['Название проекта', 'Квартал', 'ББ', '№ и дата исх.', 'Вид проекта', 'Инициатива УВА по ТБ?']
    for i, name in enumerate(columns):
        d.exec('INSERT INTO rating_project_columns(pos,name) VALUES (?,?)', (i, name))
    monkeypatch.setattr(amap, 'samara_today', lambda: date(2027, 7, 1))
    rating._CACHE.update(key=None, data=None)
    yield d
    d.conn.close()


def task(db, tid='t', **values):
    fields = dict(id=tid, name=tid, created_at='2026-01-01', status='active', task_kind='audit', deadline='2027-04-30',
                  map_lead_tb='ББ', map_status='Проверка', map_scores_json='{"ББ": 2}', task_type='корпоративная',
                  stage_подготовка_start='2026-12-01', stage_проверка_нжя_start='2027-01-01',
                  stage_реализация_согласования_start='2027-02-01')
    fields.update(values)
    db.exec('INSERT INTO tasks (' + ','.join('"'+k+'"' for k in fields) + ') VALUES (' +
            ','.join('?' for k in fields) + ')', tuple(fields.values()))


@pytest.mark.parametrize('day,expected', [('2026-11-30', 0), ('2026-12-01', 0), ('2026-12-07', 1.4),
    ('2026-12-31', 1.4), ('2027-01-01', 1.4), ('2027-01-04', 2), ('2027-01-31', 2),
    ('2027-02-01', 1), ('2027-04-30', 1), ('2027-05-01', 1), ('2027-05-03', 0)])
def test_stage_boundaries(db, day, expected):
    # v1.26: нагрузка на день = нагрузка его недели (как недельный Гант: этап, идущий в понедельник)
    task(db)
    assert amap.calc_load(db, day)['total'].get('ББ', 0) == pytest.approx(expected)


@pytest.mark.parametrize('day,quarter', [('2026-11-30','Осень 2026'), ('2026-12-01','Зима 2027'),
    ('2027-02-28','Зима 2027'), ('2027-03-01','Весна 2027'), ('2027-05-31','Весна 2027'),
    ('2027-06-01','Лето 2027')])
def test_staff_is_chronological(db, day, quarter):
    assert rating._map_load(db, as_of=day)['quarter'] == quarter


def test_clamp_and_validation(db):
    assert rating._map_load(db, as_of='2099-12-31')['load_as_of'] == '2027-07-01'
    assert rating._map_load(db)['load_max_date'] == '2027-07-01'
    for value in ['2027-02-29', 'bad', '2027-1-1']:
        with pytest.raises(ValueError):
            rating._map_load(db, as_of=value)


def test_completed_and_current_cancelled_excludes_even_historical_dates(db):
    task(db, status='done', completed_at='2027-01-15')
    assert amap.calc_load(db, '2027-01-14')['total']['ББ'] == 2
    assert amap.calc_load(db, '2027-01-15')['total']['ББ'] == 2   # v1.26: неделя 11.01 началась до завершения
    assert not amap.calc_load(db, '2027-01-18')['total']
    db.exec("UPDATE tasks SET status='cancelled'")
    assert not amap.calc_load(db, '2027-01-01')['total']


def insert_row(db, quarter='Осень 2026', points=5):
    changes = rating._apply_projects([], [{'0':'manual', '1':quarter, '2':points}])(db)
    return next(x['row'] for x in changes if x.get('change') == 'строка добавлена')


def test_vacated_quarter_and_manual_scores(db):
    rp = insert_row(db)
    rating._apply_projects([{'row':rp,'col':1,'value':'Зима 2027'}])(db)
    assert db.query_one('SELECT value FROM rating_scores WHERE quarter_pos=1')['value'] == 0
    assert db.query_one('SELECT value FROM rating_scores WHERE quarter_pos=0')['value'] == 99


def test_row_ids_never_reused_and_links_reserved(db):
    rp = insert_row(db)
    rating._apply_projects([], deleted=[rp])(db)
    new = insert_row(db)
    assert new > rp
    db.exec('INSERT INTO rating_task_links(task_id,row_pos,created) VALUES (?,?,1)', ('stale',new+10))
    assert insert_row(db) > new+10
    before = db.query_one('SELECT MAX(row_pos) AS m FROM rating_project_cells')['m']
    columns = [x['name'] for x in db.query('SELECT name FROM rating_project_columns ORDER BY pos')]
    rating._write_data(db, {'projects':{'columns':columns, 'rows':[['new imported row','Зима 2027',1,None,None,None]], 'total':1}})
    assert db.query_one('SELECT MIN(row_pos) AS m FROM rating_project_cells')['m'] > before
    assert not db.query('SELECT * FROM rating_task_links')


def test_only_completed_auto_rows_and_manual_preserved(db):
    task(db, map_status='Реализация', map_points_json='{"ББ":3}',
         map_project_json=json.dumps({'Квартал':'Зима 2027','№ и дата исх.':'1','Вид проекта':'АП',
                                      'Инициатива УВА по ТБ?':'Да'}, ensure_ascii=False))
    assert not amap.rating_rows(db)['t']['eligible']
    rp = insert_row(db)
    db.exec('INSERT INTO rating_task_links(task_id,row_pos,created) VALUES (?,?,0)', ('t',rp))
    rating.sync_tasks(db)
    assert db.query_one('SELECT 1 FROM rating_project_cells WHERE row_pos=?', (rp,))
    db.exec("UPDATE tasks SET map_status='Завершено', status='done'")
    assert amap.rating_rows(db)['t']['eligible']
    rating.sync_tasks(db)
    link = db.query_one('SELECT * FROM rating_task_links WHERE task_id=?', ('t',))
    assert link and link['created'] == 1
    assert db.query_one('SELECT value FROM rating_project_cells WHERE row_pos=? AND col_pos=0',
                        (link['row_pos'],))['value'] == '"t"'


@pytest.fixture
def client(db, monkeypatch):
    from flask import Flask
    import auth
    class Hooks:
        def on(self, *args, **kwargs):
            pass
    monkeypatch.setattr(auth, 'current_user', lambda db: {'username':'test','role':'admin'})
    app = Flask(__name__)
    rating.register(app, db, Hooks())
    return app.test_client()


def test_read_endpoints_no_writes(db, client):
    task(db)
    db.conn.commit()
    before = db.conn.total_changes
    for query in ['', '&v=' + str(rating._state(db)['version'])]:
        response = client.get('/api/plugins/rating/data?as_of=2027-01-10' + query)
        assert response.status_code == 200
        assert response.json['load_as_of'] == '2027-01-10'
        assert response.json['load']['quarter'] == 'Зима 2027'
    response = client.get('/api/plugins/rating/export?parts=load&as_of=2027-01-10')
    assert response.status_code == 200
    assert response.headers['X-Load-As-Of'] == '2027-01-10'
    import openpyxl
    ws = openpyxl.load_workbook(io.BytesIO(response.data), data_only=True).active
    assert ws['L16'].value == 4
    assert ws['M16'].value == .5
    assert db.conn.total_changes == before
    assert client.get('/api/plugins/rating/data?as_of=bad').status_code == 400
    assert client.get('/api/plugins/rating/export?parts=load&as_of=bad').status_code == 400


def test_import_replacement_clears_vacated_quarter(db):
    insert_row(db)
    columns = [x['name'] for x in db.query('SELECT name FROM rating_project_columns ORDER BY pos')]
    rating._write_data(db, {'projects': {'columns': columns,
                       'rows': [['replacement','Зима 2027',7,None,None,None]], 'total': 1}})
    assert db.query_one('SELECT value FROM rating_scores WHERE quarter_pos=1')['value'] == 0
    assert db.query_one('SELECT value FROM rating_scores WHERE quarter_pos=0')['value'] == 99
    rating._write_data(db, {'projects': {'columns': columns, 'rows': [], 'total': 0}})
    assert db.query_one('SELECT value FROM rating_scores WHERE quarter_pos=2')['value'] == 0


@pytest.mark.parametrize('map_status,status,eligible', [
    ('Завершено', 'active', False), ('Реализация', 'done', False),
    ('Завершено', 'cancelled', False), ('Завершено', 'done', True)])
def test_completion_requires_map_and_tracker(db, map_status, status, eligible):
    task(db, map_status=map_status, status=status, map_points_json='{"ББ":3}',
         map_project_json=json.dumps({'Квартал':'Зима 2027','№ и дата исх.':'1','Вид проекта':'АП',
                                     'Инициатива УВА по ТБ?':'Да'}, ensure_ascii=False))
    assert amap.rating_rows(db)['t']['eligible'] is eligible


@pytest.mark.parametrize('task_type,multiplier', [('розничная', 2), ('корпоративная', 1.5), ('РК', 2), ('КР', 1.5), ('', 0)])
def test_relationship_fallback_and_explicit_map_precedence(db, task_type, multiplier):
    db.exec("INSERT INTO departments(id,name) VALUES ('bb','ББ'),('pb','ПБ')")
    if 'share' not in {r['name'] for r in db.query('PRAGMA table_info(task_departments)')}:
        db.exec('ALTER TABLE task_departments ADD COLUMN share REAL DEFAULT 100')
    task(db, map_scores_json='', lead_department='bb', task_type=task_type)
    db.exec("INSERT INTO task_departments VALUES ('t','bb',50),('t','pb',25)")
    result = amap.calc_load(db, '2027-01-10')
    if not task_type:
        # п.59: пустое направление — проверка без нагрузки у всех банков, включая баллы карты
        assert result['total'] == {}
        db.exec("UPDATE tasks SET map_scores_json=?", ('{"ПБ":3}',))
        assert amap.calc_load(db, '2027-01-10')['total'] == {}
        return
    assert result['total'] == {'ББ': .5 * multiplier, 'ПБ': .25}
    assert result['lead'] == {'ББ': .5 * multiplier}
    db.exec("UPDATE tasks SET map_scores_json=?", ('{"ПБ":3}',))
    assert amap.calc_load(db, '2027-01-10')['total'] == {'ПБ':3}
    db.exec("UPDATE tasks SET map_scores_json='{}'")   # v1.26: баллов нет — банки-участники карточки
    assert amap.calc_load(db, '2027-01-10')['total'] == {'ББ': .5 * multiplier, 'ПБ': .25}


def test_real_user_database_copy(tmp_path, monkeypatch):
    # This scenario needs the historical December 14 fixture, not today's DB.
    # Search only inside the project/workspace; ancestor directories can be denied.
    roots = [CORE.parent]
    if os.environ.get('TRACKER_WORKSPACE'):
        roots.append(Path(os.environ['TRACKER_WORKSPACE']).resolve())
    source = None
    for root in roots:
        candidate = root / 'output/patch_dec14/input/task_tracker.db'
        try:
            if candidate.is_file():
                source = candidate
                break
        except OSError:
            continue
    if source is None:
        pytest.skip('User database fixture not installed')
    target = tmp_path / 'user.db'
    shutil.copy2(source, target)
    d = DB(target)
    try:
        original_tasks = d.query('SELECT * FROM tasks ORDER BY id')
        original_links = d.query('SELECT * FROM task_departments ORDER BY task_id,department_id')
        amap.ensure_columns(d)
        rating._ensure_schema(d)
        monkeypatch.setattr(amap, 'samara_today', lambda: date(2026,12,14))
        d.conn.commit()
        assert all(not t['map_scores_json'] for t in d.query('SELECT * FROM tasks'))
        before = d.conn.total_changes
        # Independent oracle: original relationships, explicit stage weights and date boundaries.
        weights = {'подготовка': .7, 'проверка_нжя': 1, 'проверка_соглЦА': 1,
                   'ос_проф': 0, 'реализация_возражения': 1, 'реализация_согласования': .5,
                   'запас': .5, 'оценка_тб': 0}
        import tb_banks
        deps = {x['id']:tb_banks.dep_abbr(x) for x in d.query('SELECT * FROM departments')}
        day = '2026-11-25'
        expected, expected_lead, count = {}, {}, 0
        for t in original_tasks:
            if t.get('task_kind') == 'other' or t['status'] == 'cancelled':
                continue
            if t['status'] == 'done' and (not t['completed_at'] or day >= t['completed_at'][:10]):
                continue
            starts = [(key,t.get('stage_'+key+'_start')) for key in weights if t.get('stage_'+key+'_start')]
            weight = 0
            for i,(key,start) in enumerate(starts):
                end = (date.fromisoformat(starts[i+1][1]).toordinal()-1 if i+1<len(starts)
                       else date.fromisoformat(t['deadline'] or start).toordinal())
                if start <= day and date.fromisoformat(day).toordinal() <= end:
                    weight = max(weight,weights[key])
            used = False
            for rel in original_links:
                bank = deps.get(rel['department_id'])
                if rel['task_id'] != t['id'] or not bank or not weight:
                    continue
                lead = rel['department_id'] == t.get('lead_department')
                multiplier = {'розничная':2, 'корпоративная':1.5}.get(t.get('task_type'),1) if lead else 1
                value = weight * (rel['share'] if rel['share'] is not None else 100) / 100 * multiplier
                expected[bank] = expected.get(bank,0) + value
                if lead:
                    expected_lead[bank] = expected_lead.get(bank,0) + value
                used = True
            count += used
        assert sum(expected.values()) > 0
        actual = amap.calc_load(d, day)
        assert actual['total'] == pytest.approx(expected)
        assert actual['lead'] == pytest.approx(expected_lead)
        assert actual['tasks'] == count
        result = rating._map_load(d, details=True, as_of=day)
        assert 'error' not in result
        for row in result['rows']:
            assert row['lead'] + row['member'] == pytest.approx(expected.get(row['bank'],0), abs=1e-5)
        assert d.conn.total_changes == before
        for old,new in zip(original_tasks,d.query('SELECT * FROM tasks ORDER BY id')):
            assert all(old[k] == new[k] for k in old)
        assert d.query('SELECT * FROM task_departments ORDER BY task_id,department_id') == original_links
        print('REAL_DB_AGGREGATES', json.dumps({'as_of':day,'tasks':count,'total':actual['total'],
                                               'lead':actual['lead'],'sum':sum(expected.values())},ensure_ascii=False))
    finally:
        d.conn.close()


def test_reimport_keeps_unique_identity_and_imported_rows_are_not_auto_deleted(db):
    rp = insert_row(db)
    db.exec('INSERT INTO rating_task_links(task_id,row_pos,created) VALUES (?,?,1)', ('t',rp))
    columns = [r['name'] for r in db.query('SELECT name FROM rating_project_columns ORDER BY pos')]
    rating._write_data(db, {'projects': {'columns':columns, 'rows':[['manual','Осень 2026',8]], 'total':1}})
    assert db.query_one('SELECT DISTINCT row_pos FROM rating_project_cells')['row_pos'] == rp
    assert db.query_one('SELECT * FROM rating_task_links')['created'] == 0
    task(db, map_status='Реализация')
    rating.sync_tasks(db)
    assert not db.query('SELECT * FROM rating_task_links')
    assert db.query_one('SELECT 1 FROM rating_project_cells WHERE row_pos=?', (rp,))


def test_deadline_without_stages_is_not_current_stage_end(db):
    db.exec("INSERT INTO departments(id,name) VALUES ('bb','ББ')")
    task(db, map_scores_json='', start_date='2027-01-01', deadline='2027-01-31',
         stage_подготовка_start='', stage_проверка_нжя_start='', stage_реализация_согласования_start='')
    db.exec("INSERT INTO task_departments(task_id,department_id) VALUES ('t','bb')")
    assert not amap.calc_load(db, '2027-01-01')['total']
    assert not amap.calc_load(db, '2027-02-01')['total']


@pytest.mark.parametrize('day,weight', [('2027-01-06',0),('2027-01-13',1),('2027-01-20',0)])
def test_zero_and_realization_objection_stage_weights(db, day, weight):
    task(db, stage_подготовка_start='', stage_проверка_нжя_start='',
         stage_ос_проф_start='2027-01-04', stage_реализация_возражения_start='2027-01-11',
         stage_оценка_тб_start='2027-01-18', stage_реализация_согласования_start='')
    assert amap.calc_load(db, day)['total'].get('ББ',0) == 2*weight


def test_load_export_without_rating_upload(db, client):
    db.exec('DELETE FROM rating_state')
    db.exec('DELETE FROM rating_project_cells')
    db.exec('DELETE FROM rating_scores')
    db.conn.commit()
    response = client.get('/api/plugins/rating/export?parts=load&as_of=2027-01-10')
    assert response.status_code == 200
    assert response.headers['X-Load-As-Of'] == '2027-01-10'
