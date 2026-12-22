"""Bell reminders are addressed: admin/superadmin see every audit, a user only the audits he works on.

Reminders («Этапы закончились …, статус не обновлён») used to be built from all audits for everyone,
so a user or a guest saw other people's audits in the bell. The notifications list and the reminders
share one dropdown; the JS contract (separate #trkBellRemind section) is covered by browser_bell.py.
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
from auth import hash_kody
from db import TrackerDB

PAST = (date.today() - timedelta(days=5)).isoformat()
SOON = (date.today() + timedelta(days=2)).isoformat()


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

    def plugins(_path, app, store, hooks):
        from plugins import reminders
        reminders.register(app, store, hooks)
        return [{'name': 'reminders'}]

    monkeypatch.setattr(backend, 'load_plugins', plugins)
    app = backend.create_app()
    app.config.update(TESTING=True)
    now = date.today().isoformat() + ' 09:00:00'
    for eid in ('E1', 'E2'):
        db.exec('INSERT INTO employees (id, name, created_at) VALUES (?,?,?)', (eid, 'Emp ' + eid, now))
    tasks = [('T_ASSIGNED', PAST, ''), ('T_LEAD', SOON, 'E1'), ('T_OTHER', PAST, 'E2')]
    for tid, dl, lead in tasks:
        db.exec('INSERT INTO tasks (id, name, created_at, status, deadline, task_kind, lead_employee) '
                'VALUES (?,?,?,?,?,?,?)', (tid, 'Audit ' + tid, now, 'active', dl, 'audit', lead))
    db.exec('INSERT INTO task_assignees (task_id, employee_id) VALUES (?,?)', ('T_ASSIGNED', 'E1'))
    db.exec('INSERT INTO task_assignees (task_id, employee_id) VALUES (?,?)', ('T_OTHER', 'E2'))
    yield app, db
    db._reset_conn()


def me(app, uid):
    client = app.test_client()
    with client.session_transaction() as session:
        session['uid'] = uid
        session['csrf'] = 'test-csrf'
    res = client.get('/api/plugins/reminders/me')
    assert res.status_code == 200
    body = res.get_json()
    return body['scope'], sorted(x['task_id'] for x in body['items'])


def make(db, role, employee_id=''):
    return db.user_create('r_' + role + str(len(db.users_list())), hash_kody('x') if role != 'guest' else '',
                          role, 'Test ' + role, employee_id)


@pytest.mark.parametrize('role', ['admin', 'superadmin'])
def test_admins_see_every_audit(env, role):
    app, db = env
    assert me(app, make(db, role)) == ('all', ['T_ASSIGNED', 'T_LEAD', 'T_OTHER'])


def test_user_sees_only_audits_he_works_on(env):
    app, db = env
    assert me(app, make(db, 'user', 'E1')) == ('own', ['T_ASSIGNED', 'T_LEAD'])
    assert me(app, make(db, 'user', 'E2')) == ('own', ['T_OTHER'])


def test_user_without_employee_sees_none(env):
    app, db = env
    assert me(app, make(db, 'user')) == ('none', [])


def test_guest_sees_none_even_if_linked(env):
    app, db = env
    assert me(app, make(db, 'guest', 'E1')) == ('none', [])


def test_reminders_js_paints_own_section():
    from plugins import reminders
    js = reminders._JS
    assert "getElementById('trkBellRemind')" in js
    assert 'window.__trkRemindRender = paint' in js
    tc = (CORE / 'static' / 'tracker' / 'task_card.js').read_text(encoding='utf-8')
    assert 'id="trkBellRemind"' in tc and '_paintReminders()' in tc
