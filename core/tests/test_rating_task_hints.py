"""«Рейтинг и загрузка ТБ» v1.22: задачи на этапе «Оценка ТБ» и список завершённых задач для названия проекта.

eval: не завершённые и не отменённые задачи (АП и прочие), у которых «Статус АП» карты = «Оценка» или наступило начало
этапа «Оценка ТБ» (stage_оценка_тб_start <= сегодня); in_table — строка проекта уже есть (связь или то же название).
done: завершённые задачи без строки в таблице. Подсказки получают только admin/superadmin, в том числе в ответе unchanged.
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
from db import TrackerDB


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


def day(n):
    return (amap.samara_today() + timedelta(days=n)).isoformat()


def add_task(db, tid, name, status='active', kind='audit', map_status='', eval_start='', task_type='корпоративная',
             pocket='', completed_at=''):
    db.exec('INSERT INTO tasks (id, name, status, task_kind, task_type, pocket, map_status, "stage_оценка_тб_start", '
            'deadline, completed_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
            (tid, name, status, kind, task_type, pocket, map_status, eval_start, day(60), completed_at, day(-90)))


def add_projects(db, names):
    db.exec('DELETE FROM rating_project_columns')
    db.exec('DELETE FROM rating_project_cells')
    for pos, n in enumerate(['№', 'Название проекта', 'Направление', 'Карман']):
        db.exec('INSERT INTO rating_project_columns (pos, name) VALUES (?,?)', (pos, n))
    for rp, n in enumerate(names):
        db.exec('INSERT INTO rating_project_cells (row_pos, col_pos, value) VALUES (?,?,?)', (rp, 0, json.dumps(rp + 1)))
        db.exec('INSERT INTO rating_project_cells (row_pos, col_pos, value) VALUES (?,?,?)', (rp, 1, json.dumps(n)))


def seed(db):
    add_task(db, 't_map', 'Проверка в статусе Оценка', map_status='Оценка')
    add_task(db, 't_stage', 'Проверка с этапом оценки', eval_start=day(-3), task_type='розничная', pocket='ПВР_2026')
    add_task(db, 't_today', 'Этап оценки сегодня', eval_start=day(0))
    add_task(db, 't_future', 'Этап оценки впереди', eval_start=day(5))
    add_task(db, 't_other', 'Прочая задача на оценке', kind='other', eval_start=day(-1), task_type='')
    add_task(db, 't_linked', 'Связанная на оценке', map_status='оценка')
    add_task(db, 't_named', '«Совпадает по названию»', eval_start=day(-2))
    add_task(db, 't_cancel', 'Отменённая на оценке', status='cancelled', map_status='Оценка')
    add_task(db, 't_mapcancel', 'Отмена в карте', map_status='отмена', eval_start=day(-2))
    add_task(db, 't_done_stage', 'Завершена, этап оценки был', status='done', eval_start=day(-9), completed_at=day(-1) + ' 10:00')
    add_task(db, 't_done_old', 'Старая завершённая', status='done', completed_at=day(-30))
    add_task(db, 't_done_map', 'Завершена в карте', map_status='Завершено', task_type='розничная', pocket='Карман А')
    add_task(db, 't_done_in', 'Уже в таблице', status='done', completed_at=day(-2))
    add_task(db, 't_done_cancel', 'Завершена но отменена в карте', status='done', map_status='Отмена')
    add_task(db, 't_noname', '   ', map_status='Оценка')
    add_projects(db, ['Связанная (строка из Excel)', 'Совпадает по названию', 'уже  в таблице.'])
    db.exec('INSERT INTO rating_task_links (task_id, row_pos, created) VALUES (?,?,0)', ('t_linked', 0))
    db.exec('INSERT INTO rating_task_links (task_id, row_pos, created) VALUES (?,?,0)', ('t_gone', 99))


def test_eval_tasks_rule(env):
    app, db, m = env
    seed(db)
    h = m._task_hints(db)
    ev = {x['id']: x for x in h['eval']}
    # v1.25: «Завершено» ставит согласование строки суперадмином — завершённые оценки уже не ждут (t_done_stage)
    assert set(ev) == {'t_map', 't_stage', 't_today', 't_other', 't_linked', 't_named'}
    assert ev['t_map']['reason'] == 'map' and ev['t_stage']['reason'] == 'stage'
    assert ev['t_stage']['direction'] == 'Р' and ev['t_stage']['pocket'] == 'ПВР 2026'
    assert ev['t_other']['kind'] == 'other' and ev['t_map']['kind'] == 'audit'
    assert ev['t_linked']['in_table'] and ev['t_linked']['row_pos'] == 0
    assert ev['t_named']['in_table'] and ev['t_named']['row_pos'] == 1
    assert not ev['t_map']['in_table'] and ev['t_map']['row_pos'] is None
    # сначала задачи без строки в таблице
    flags = [x['in_table'] for x in h['eval']]
    assert flags == sorted(flags)


def test_done_list_excludes_rows_already_in_table(env):
    app, db, m = env
    seed(db)
    done = m._task_hints(db)['done']
    ids = [x['id'] for x in done]
    assert set(ids) == {'t_done_stage', 't_done_old', 't_done_map'}
    assert ids.index('t_done_stage') < ids.index('t_done_old')  # завершённые позже — выше
    dm = next(x for x in done if x['id'] == 't_done_map')
    assert dm['direction'] == 'Р' and dm['pocket'] == 'Карман А'


def test_hints_without_project_table(env):
    app, db, m = env
    add_task(db, 't_map', 'На оценке', map_status='Оценка')
    add_task(db, 't_done', 'Завершена', status='done')
    h = m._task_hints(db)
    assert [x['id'] for x in h['eval']] == ['t_map'] and not h['eval'][0]['in_table']
    assert [x['id'] for x in h['done']] == ['t_done']


@pytest.mark.parametrize('role', ['admin', 'superadmin'])
def test_api_gives_hints_to_editors_also_when_unchanged(env, role):
    app, db, m = env
    seed(db)
    uid = 1 if role == 'admin' else db.user_create('sa', hash_kody('x'), 'superadmin', 'SA', '')
    c = as_user(app, uid)
    assert c.get('/api/tracker/state').status_code == 200  # страница трекера: «Статус АП» пересчитан по плану
    d = c.get('/api/plugins/rating/data').get_json()
    assert d['success'] and d['can_edit']
    # v1.25: этап «Оценка ТБ» наступил -> статус «Оценка ТБ», проверка остаётся активной и ждёт оценки
    assert {x['id'] for x in d['task_hints']['eval']} >= {'t_map', 't_stage', 't_today', 't_other'}
    assert {x['id'] for x in d['task_hints']['done']} == {'t_done_stage', 't_done_old', 't_done_map'}
    for tid in ('t_stage', 't_today'):
        r = db.query_one('SELECT status, map_status FROM tasks WHERE id=?', (tid,))
        assert (r['status'], r['map_status']) == ('active', 'Оценка ТБ'), (tid, dict(r))
    assert db.query_one("SELECT map_status FROM tasks WHERE id='t_future'")['map_status'] == 'План'
    d2 = c.get('/api/plugins/rating/data?v=' + str(d.get('version') or '')).get_json()
    assert 'task_hints' in d2


@pytest.mark.parametrize('role', ['user', 'guest'])
def test_api_hides_hints_from_viewers(env, role):
    app, db, m = env
    seed(db)
    uid = db.user_create('v_' + role, hash_kody('x') if role != 'guest' else '', role, 'V', '')
    d = as_user(app, uid).get('/api/plugins/rating/data').get_json()
    assert d['success'] and not d['can_edit']
    assert 'task_hints' not in d


def test_pocket_in_table_spelling(env):
    """Карман задачи отдаётся в написании справочника таблицы (синонимы); незнакомое значение не подменяется похожим.
    v1.24: «ПВР_2026» — синоним «ПВР 2026»."""
    app, db, m = env
    add_task(db, 't_alias', 'Синоним кармана', map_status='Оценка', pocket='Ипотечное кредитование')
    add_task(db, 't_pvr', 'ПВР через подчёркивание', map_status='Оценка', pocket='ПВР_2026')
    add_task(db, 't_raw', 'Незнакомый карман', map_status='Оценка', pocket='ПВР-проект 2026')
    ev = {x['id']: x for x in m._task_hints(db)['eval']}
    assert ev['t_alias']['pocket'] == 'Ипотека'
    assert ev['t_pvr']['pocket'] == 'ПВР 2026'
    assert ev['t_raw']['pocket'] == 'ПВР-проект 2026'
