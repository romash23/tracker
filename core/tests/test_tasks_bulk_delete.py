"""2.0.3: удаление выделенных задач карты одной кнопкой (/api/tracker/tasks/delete): всё или ничего,
одно подтверждение (check), отметки выполнения только с force, права как у одиночного удаления."""
import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import sqlite3
import sys
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
from test_user_access import factory, impersonate, new_user  # noqa: F401  (pytest fixture)

URL = '/api/tracker/tasks/delete'
H = {'X-CSRF-Token': 'test-csrf'}
IDS = ['bd_a', 'bd_b', 'bd_c', 'bd_keep']


def seed(db):
    for i, tid in enumerate(IDS):
        db.exec('INSERT INTO tasks (id,name,status,task_kind,task_type,start_date,deadline,created_at) '
                'VALUES (?,?,?,?,?,?,?,?)', (tid, 'Задача ' + tid, 'active', 'audit', 'корпоративная',
                                             '2026-12-01', '2026-12-31', '2026-12-01'))
        db.exec('INSERT INTO task_assignees (task_id, employee_id) VALUES (?, ?)', (tid, 'e%d' % i))
    db.upsert_log(None, {'employee_id': 'e1', 'task_id': 'bd_b', 'date': '2026-12-10', 'hours': 2,
                         'comment': '', 'status': 'done', 'link': ''})


@pytest.fixture
def env(factory):
    app, db, _ = factory()
    seed(db)
    admin = db.query_one("SELECT id FROM users WHERE role='admin'")['id']
    calls = []
    reg = app.config['PLUGIN_REGISTRY']
    orig = reg.emit
    reg.emit = lambda ev, **kw: (calls.append((ev, kw.get('reason'))), orig(ev, **kw))[1]
    return app, db, impersonate(app, admin), calls


def ids_left(db):
    return sorted(r['id'] for r in db.query("SELECT id FROM tasks WHERE id LIKE 'bd_%'"))


def test_deletes_all_selected_in_one_go(env):
    app, db, client, calls = env
    r = client.post(URL, json={'ids': ['bd_a', 'bd_c', 'bd_a']}, headers=H)
    assert r.status_code == 200, r.get_json()
    assert r.get_json() == {'success': True, 'deleted': 2, 'logs_deleted': 0}
    assert ids_left(db) == ['bd_b', 'bd_keep']
    assert not db.query("SELECT 1 FROM task_assignees WHERE task_id IN ('bd_a','bd_c')")
    audit = db.query("SELECT entity_id FROM audit_log WHERE kind='delete' AND entity='task' ORDER BY entity_id")
    assert [a['entity_id'] for a in audit] == ['bd_a', 'bd_c']
    assert [c for c in calls if c[0] == 'on_map_change'] == [('on_map_change', 'Удаление проверок (2)')]


def test_check_reports_logs_and_deletes_nothing(env):
    app, db, client, calls = env
    r = client.post(URL, json={'ids': IDS[:3], 'check': True}, headers=H)
    js = r.get_json()
    assert r.status_code == 200 and js['check'] and js['count'] == 3 and js['logs_count'] == 1
    assert js['tasks_with_logs'] == [{'id': 'bd_b', 'name': 'Задача bd_b', 'logs_count': 1}]
    assert ids_left(db) == sorted(IDS) and not calls


def test_logs_need_force(env):
    app, db, client, calls = env
    r = client.post(URL, json={'ids': IDS[:3]}, headers=H)
    assert r.status_code == 409 and r.get_json()['error'] == 'tasks_have_logs'
    assert ids_left(db) == sorted(IDS)
    r = client.post(URL, json={'ids': IDS[:3], 'force': True}, headers=H)
    assert r.status_code == 200 and r.get_json()['deleted'] == 3 and r.get_json()['logs_deleted'] == 1
    assert ids_left(db) == ['bd_keep']
    assert not db.query("SELECT 1 FROM work_logs WHERE task_id='bd_b'")


def test_missing_task_deletes_nothing(env):
    app, db, client, calls = env
    r = client.post(URL, json={'ids': ['bd_a', 'нет_такой']}, headers=H)
    assert r.status_code == 404 and r.get_json()['missing'] == ['нет_такой']
    assert ids_left(db) == sorted(IDS)


def test_failure_mid_way_rolls_back_everything(env):
    app, db, client, calls = env
    db.exec("CREATE TRIGGER bd_block BEFORE DELETE ON tasks WHEN OLD.id='bd_c' "
            "BEGIN SELECT RAISE(ABORT, 'blocked'); END")
    with pytest.raises(sqlite3.IntegrityError):
        client.post(URL, json={'ids': ['bd_a', 'bd_c']}, headers=H)
    assert ids_left(db) == sorted(IDS)
    assert db.query("SELECT 1 FROM task_assignees WHERE task_id='bd_a'")
    assert not db.query("SELECT 1 FROM audit_log WHERE kind='delete'") and not calls


@pytest.mark.parametrize('body', [{}, {'ids': []}, {'ids': 'bd_a'}, {'ids': [None]}, {'ids': [True]},
                                  {'ids': ['']}, {'ids': [{'id': 'bd_a'}]}])
def test_bad_request(env, body):
    app, db, client, calls = env
    assert client.post(URL, json=body, headers=H).status_code == 400
    assert ids_left(db) == sorted(IDS)


@pytest.mark.parametrize('role', ['user', 'guest'])
def test_not_admin_forbidden(env, role):
    app, db, _client, calls = env
    client = impersonate(app, new_user(db, role))
    assert client.post(URL, json={'ids': ['bd_a']}, headers=H).status_code == 403
    assert ids_left(db) == sorted(IDS)


def test_superadmin_allowed(env):
    app, db, _client, calls = env
    client = impersonate(app, new_user(db, 'superadmin'))
    r = client.post(URL, json={'ids': ['bd_a', 'bd_keep']}, headers=H)
    assert r.status_code == 200, r.get_json()
    assert ids_left(db) == ['bd_b', 'bd_c']
