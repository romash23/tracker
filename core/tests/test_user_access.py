import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import hashlib
import json
import secrets
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import app as backend
from auth import (ALL_PERMISSIONS, APPROVAL_PERMISSIONS, default_permissions_for,
                  effective_permissions, hash_kody, user_has, verify_kody)
from db import TrackerDB

SAVE = '/api/settings/users/save'
DELETE = '/api/settings/users/delete'
LIST = '/api/settings/users'


@pytest.fixture
def factory(tmp_path, monkeypatch):
    stores = []
    source_hashes = {}

    def build(seed=None, source=None, rating=False):
        root = tmp_path / str(len(stores))
        root.mkdir()
        path = root / 'test.db'
        if source is not None:
            source = Path(source).resolve()
            source_hashes[source] = hashlib.sha256(source.read_bytes()).hexdigest()
            with sqlite3.connect(source.as_uri() + '?mode=ro', uri=True) as src, sqlite3.connect(path) as dst:
                src.backup(dst)
        db = TrackerDB(path)
        stores.append(db)
        password = secrets.token_urlsafe(24)
        if seed:
            seed(db, password)
        elif source is None:
            db.user_create('test_admin', hash_kody(password), 'admin', 'Test admin', '')
        config = root / 'config.json'
        config.write_text(json.dumps({'db_path': str(path), 'secret_key': 'test-only-secret'}))
        monkeypatch.setattr(backend, 'CONFIG_PATH', config)
        monkeypatch.setattr(backend, 'TrackerDB', lambda path: db)
        monkeypatch.setattr(backend, '_read_release_version', lambda: '')

        def plugins(path, app, store, hooks):
            if rating:
                from plugins import rating as rating_plugin
                rating_plugin.register(app, store, hooks)
            return []

        monkeypatch.setattr(backend, 'load_plugins', plugins)
        app = backend.create_app()
        app.config.update(TESTING=True)
        return app, db, password

    yield build
    for db in stores:
        db._reset_conn()
    for source, digest in source_hashes.items():
        assert hashlib.sha256(source.read_bytes()).hexdigest() == digest


@pytest.fixture
def env(factory):
    app, db, password = factory()
    client = app.test_client()
    real_login(client, 'test_admin', password)
    return app, db, client, password


def real_login(client, name, password=''):
    response = client.post('/login', data={'username': name, 'kody': password})
    assert response.status_code == 302
    return response


def post(client, route=SAVE, **body):
    with client.session_transaction() as session:
        token = session['csrf']
    return client.post(route, json=body, headers={'X-CSRF-Token': token})


def impersonate(app, uid):
    client = app.test_client()
    with client.session_transaction() as session:
        session['uid'] = uid
        session['csrf'] = 'test-csrf'
    return client


def snapshot(db):
    return tuple(db.query('SELECT * FROM ' + table + ' ORDER BY 1,2')
                 for table in ('users', 'user_permissions', 'audit_log'))


def new_user(db, role='user', active=True, name=None):
    uid = db.user_create(name or secrets.token_hex(8), hash_kody('test-only'), role, 'Test', '')
    db.exec('UPDATE users SET is_active=? WHERE id=?', (int(active), uid))
    return uid


@pytest.mark.parametrize('role,active', [('guest', True), ('user', True), ('admin', False), ('admin', 'false')])
def test_self_demotion_or_disabling_never_loses_admin(env, role, active):
    app, db, client, _ = env
    new_user(db, 'admin')
    before = snapshot(db)
    response = post(client, id=1, role=role, is_active=active)
    assert response.status_code == 400
    assert snapshot(db) == before
    assert db.user_get(1)['role'] == 'admin'


@pytest.mark.parametrize('uid', ['bad', '1.2', {}, [], True, 0, -1, 1.5, '9223372036854775808', ''])
@pytest.mark.parametrize('route', [SAVE, DELETE])
def test_bad_id_before_lookup(env, uid, route, monkeypatch):
    app, db, client, _ = env
    original = db.user_get

    def checked(value):
        assert value == 1 and type(value) is int
        return original(value)

    monkeypatch.setattr(db, 'user_get', checked)
    before = snapshot(db)
    response = post(client, route, id=uid, role='user')
    assert response.status_code == 400
    assert response.json['error'] == 'uid'
    assert snapshot(db) == before


@pytest.mark.parametrize('route', [SAVE, DELETE])
def test_unknown_id_is_404(env, route):
    _, db, client, _ = env
    before = snapshot(db)
    assert post(client, route, id=999999, role='user').status_code == 404
    assert snapshot(db) == before


@pytest.mark.parametrize('role', ['', 'ADMIN', 'root', None, [], {}])
def test_role_allowlist_rejects_without_writes(env, role):
    _, db, client, _ = env
    before = snapshot(db)
    assert post(client, id=1, role=role).status_code == 400
    assert snapshot(db) == before


@pytest.mark.parametrize('value,expected', [(False, False), ('false', False), ('0', False),
                                          (0, False), (True, True), ('true', True), (1, True)])
def test_active_parsing_and_inactive_create(env, value, expected):
    _, db, client, _ = env
    response = post(client, username='created', role='user', kody='test-only', is_active=value)
    assert response.status_code == 200
    assert bool(db.user_get(response.json['id'])['is_active']) is expected
    uid = response.json['id']
    assert post(client, id=uid, role='user', is_active=value).status_code == 200
    assert bool(db.user_get(uid)['is_active']) is expected


@pytest.mark.parametrize('value', [None, [], {}, 2, 'off', 'no', 1.0])
def test_invalid_active_rejected(env, value):
    _, db, client, _ = env
    before = snapshot(db)
    assert post(client, id=1, role='admin', is_active=value).status_code == 400
    assert snapshot(db) == before


def test_any_admin_can_assign_super_and_only_admins_grant_admin_roles(env):
    app, db, client, _ = env
    other = new_user(db, 'admin')
    user = new_user(db)
    assert client.get(LIST).json['can_assign_super']
    assert post(client, id=other, role='superadmin').status_code == 200
    assert db.user_get(other)['role'] == 'superadmin'
    created = post(client, username='new_super', role='superadmin', kody='test-only')
    assert created.status_code == 200 and db.user_get(created.json['id'])['role'] == 'superadmin'
    # Обычный admin управляет супер-администраторами и может сам стать им и вернуться.
    assert post(client, id=other, role='admin').status_code == 200
    assert post(client, id=1, role='superadmin').status_code == 200
    assert post(client, id=1, role='admin').status_code == 200
    assert impersonate(app, other).get(LIST).json['can_assign_super']
    before = snapshot(db)
    user_client = impersonate(app, user)
    for role in ('admin', 'superadmin'):
        assert post(user_client, id=user, role=role).status_code == 403
        assert post(user_client, username='x_' + role, role=role, kody='test-only').status_code == 403
    assert snapshot(db) == before


@pytest.mark.parametrize('operation', ['demote', 'disable', 'delete'])
def test_last_super_may_step_down_but_not_disable_or_delete_self(env, operation):
    app, db, client, _ = env
    assert post(client, id=1, role='superadmin').status_code == 200
    inactive = new_user(db, 'superadmin', active=False)
    before = snapshot(db)
    if operation == 'delete':
        response = post(client, DELETE, id=1)
    else:
        response = post(client, id=1, role='admin' if operation == 'demote' else 'superadmin',
                        is_active=operation != 'disable')
    if operation == 'demote':
        # Супер-администратор может сам вернуться в admin: роль остаётся административной.
        assert response.status_code == 200 and db.user_get(1)['role'] == 'admin'
    else:
        assert response.status_code == 400
        assert snapshot(db) == before
    # An inactive super cannot act as the second active super.
    assert post(impersonate(app, inactive), id=1, role='admin').status_code == 401


@pytest.mark.parametrize('operation', ['demote', 'disable', 'delete'])
def test_super_can_manage_other_super_when_an_active_super_remains(env, operation):
    _, db, client, _ = env
    assert post(client, id=1, role='superadmin').status_code == 200
    other = new_user(db, 'superadmin')
    if operation == 'delete':
        response = post(client, DELETE, id=other)
    else:
        response = post(client, id=other, role='admin' if operation == 'demote' else 'superadmin',
                        is_active=operation != 'disable')
    assert response.status_code == 200
    assert db.user_get(1)['role'] == 'superadmin'


def test_admin_can_remove_other_admin_when_super_counts_as_admin(env):
    _, db, client, _ = env
    assert post(client, id=1, role='superadmin').status_code == 200
    other = new_user(db, 'admin')
    assert post(client, DELETE, id=other).status_code == 200


@pytest.mark.parametrize('role', ['admin', 'superadmin', 'user', 'guest'])
def test_approval_registry_ignores_stored_grants(env, role):
    _, db, client, _ = env
    uid = new_user(db, role)
    db.user_permissions_set(uid, {key: True for key in ALL_PERMISSIONS})
    user = db.user_get(uid)
    assert APPROVAL_PERMISSIONS == {'action.rating.approve'}
    expected = role == 'superadmin'
    assert ('action.rating.approve' in default_permissions_for(role)) is expected
    assert user_has(db, user, 'action.rating.approve') is expected
    assert effective_permissions(db, user)['action.rating.approve'] is expected
    if role in ('admin', 'superadmin'):
        assert all(effective_permissions(db, user)[key] for key in ALL_PERMISSIONS - APPROVAL_PERMISSIONS)
    data = client.get(LIST).json
    listed = next(row for row in data['users'] if row['id'] == uid)
    assert listed['permissions'] == effective_permissions(db, user)
    assert listed['is_admin'] is (role in ('admin', 'superadmin'))


def test_super_list_metadata_and_normal_admin_defaults(env):
    _, db, client, _ = env
    data = client.get(LIST).json
    assert data['current_role'] == 'admin' and data['is_admin']
    assert post(client, id=1, role='superadmin').status_code == 200
    data = client.get(LIST).json
    assert data['current_role'] == 'superadmin' and data['can_assign_super'] and data['is_admin']
    assert all(next(row for row in data['users'] if row['id'] == 1)['permissions'].values())


def test_real_rating_approval_manual_request_denied_403_not_csrf(factory):
    app, db, password = factory(rating=True)
    client = app.test_client()
    real_login(client, 'test_admin', password)
    db.user_permissions_set(1, {'action.rating.approve': True})
    response = post(client, '/api/plugins/rating/approve', quarter_names=['does-not-exist'])
    assert response.status_code == 403 and response.json.get('error') != 'csrf'
    user = new_user(db)
    db.user_permissions_set(user, {'action.rating.approve': True})
    assert post(impersonate(app, user), '/api/plugins/rating/approve', quarter_names=[]).status_code == 403
    assert post(client, id=1, role='superadmin').status_code == 200
    # Quarter-level approval is retired; records have their own versioned endpoint.
    assert post(client, '/api/plugins/rating/approve', quarter_names=[]).status_code == 410
    assert post(client, '/api/plugins/rating/approvals/decide', ids=[], decision='approve').status_code == 400


def test_audit_metadata_permissions_and_no_passwords(env):
    _, db, client, _ = env
    response = post(client, username='audit_user', role='user', kody='audit-only-secret',
                    permissions={'action.task.edit': True, 'action.rating.approve': True})
    assert response.status_code == 200
    uid = response.json['id']
    assert post(client, id=uid, role='guest', display_name='Changed', is_active='false').status_code == 200
    assert post(client, DELETE, id=uid).status_code == 200
    rows = db.query("SELECT * FROM audit_log WHERE entity_id=? AND kind IN ('create','update','delete') ORDER BY id", (str(uid),))
    assert [row['kind'] for row in rows] == ['create', 'update', 'delete']
    details = [json.loads(row['details']) for row in rows]
    assert details[0]['before'] is None and details[0]['password_changed']
    assert details[1]['before']['role'] == 'user'
    assert details[1]['after']['role'] == 'guest' and not details[1]['after']['is_active']
    assert 'action.task.edit' in details[1]['changed_permission_keys']
    assert not details[1]['password_changed']
    assert details[2]['after'] is None and not details[2]['password_changed']
    text = json.dumps(details)
    for forbidden in ('audit-only-secret', 'kody_hash', 'password_hash', 'pbkdf2', 'scrypt'):
        assert forbidden not in text
    assert not details[0]['permissions_after']['action.rating.approve']


@pytest.mark.parametrize('operation', ['create', 'update', 'delete'])
@pytest.mark.parametrize('failure', ['audit', 'permissions'])
def test_atomic_rollback_on_audit_or_permissions_failure(env, operation, failure):
    _, db, client, _ = env
    uid = new_user(db)
    db.user_permissions_set(uid, {'tab.tasks': True})
    table = 'audit_log' if failure == 'audit' else 'user_permissions'
    event = 'INSERT' if failure == 'audit' or operation != 'delete' else 'DELETE'
    db.exec(f"CREATE TRIGGER fail_user_access BEFORE {event} ON {table} BEGIN SELECT RAISE(ABORT,'forced rollback'); END")
    before = snapshot(db)
    with pytest.raises(sqlite3.IntegrityError, match='forced rollback'):
        if operation == 'delete':
            post(client, DELETE, id=uid)
        elif operation == 'create':
            post(client, username='rollback', role='user', kody='test-only')
        else:
            post(client, id=uid, role='guest', display_name='must roll back', kody='changed-test-only')
    assert snapshot(db) == before


def test_password_change_atomic_and_not_in_audit(env):
    _, db, client, _ = env
    uid = new_user(db)
    old_hash = db.user_get(uid)['kody_hash']
    assert post(client, id=uid, role='user', kody='new-test-only').status_code == 200
    user = db.user_get(uid)
    assert user['kody_hash'] != old_hash and verify_kody(user['kody_hash'], 'new-test-only')
    details = db.query_one("SELECT details FROM audit_log WHERE kind='update' AND entity_id=? ORDER BY id DESC", (str(uid),))['details']
    assert json.loads(details)['password_changed']
    assert old_hash not in details and user['kody_hash'] not in details


def test_real_guest_admin_login_repeated_no_role_loss_or_invalid_password_writes(env):
    _, db, client, password = env
    guest = db.query_one("SELECT * FROM users WHERE role='guest'")
    for _ in range(3):
        real_login(client, guest['username'])
        with client.session_transaction() as session:
            assert session['uid'] == guest['id']
            old_csrf = session['csrf']
            session['untrusted_previous_state'] = True
        before = snapshot(db)
        response = client.post('/login', data={'username': 'test_admin', 'kody': 'invalid-test-only'})
        assert response.status_code == 401
        assert snapshot(db) == before
        with client.session_transaction() as session:
            assert session['uid'] == guest['id']
        assert post(client, id=1, role='guest').status_code == 403
        real_login(client, 'test_admin', password)
        with client.session_transaction() as session:
            assert session['uid'] == 1 and session['csrf'] != old_csrf
            assert 'untrusted_previous_state' not in session
        assert client.get(LIST).json['is_admin']
        assert db.user_get(1)['role'] == 'admin'


@pytest.mark.parametrize('permanent', [False, True])
def test_stale_guest_read_responses_do_not_reissue_cookie(env, permanent):
    app, db, client, password = env
    guest = db.query_one("SELECT * FROM users WHERE role='guest'")
    real_login(client, guest['username'])
    with client.session_transaction() as session:
        session.permanent = permanent
    stale = app.test_client()
    name = app.config['SESSION_COOKIE_NAME']
    stale.set_cookie(name, client.get_cookie(name).value)
    real_login(client, 'test_admin', password)
    assert app.config['SESSION_REFRESH_EACH_REQUEST'] is False
    for route in ('/api/tracker/state', '/', '/login'):
        response = stale.get(route)
        assert 'Set-Cookie' not in response.headers
        assert 'no-store' in response.headers['Cache-Control']
    assert client.get(LIST).json['current_role'] == 'admin'
    assert db.user_get(1)['role'] == 'admin'


@pytest.mark.parametrize('route', ['/api/tracker/state', '/api/settings/users', '/api/not-found', '/login', '/'])
def test_api_and_auth_pages_no_store_including_errors(env, route):
    app, _, client, _ = env
    for actor in (client, app.test_client()):
        assert 'no-store' in actor.get(route).headers['Cache-Control']


@pytest.mark.parametrize('role', ['admin', 'superadmin', 'guest'])
@pytest.mark.parametrize('username', ['guest', 'Гость'])
def test_startup_never_downgrades_privileged_reserved_login_or_restores_by_name(factory, role, username):
    def seed(db, password):
        db.user_create(username, hash_kody(password), role, 'Администратор', '')
        db.user_create('guest_1', hash_kody(password), 'admin', 'Гость', '')
        if username == 'guest':
            db.user_create('Гость', hash_kody(password), 'admin', 'Гость', '')
    _, db, _ = factory(seed=seed)
    assert db.user_get(1)['role'] == role
    guests = db.query("SELECT * FROM users WHERE role='guest'")
    assert len(guests) == 1
    assert len({row['username'].casefold() for row in db.users_list()}) == len(db.users_list())
    if role != 'guest':
        assert guests[0]['username'] == 'guest_2'


@pytest.mark.parametrize('username', ['guest', 'Гость'])
def test_startup_only_migrates_user_reserved_login(factory, username):
    def seed(db, password):
        db.user_create(username, hash_kody(password), 'user', 'Original name', '')
        db.user_create('ordinary', hash_kody(password), 'user', 'Гость', '')
    _, db, _ = factory(seed=seed)
    assert db.user_get(1)['role'] == 'guest'
    assert db.user_get(2)['role'] == 'user'
    assert not any(user['role'] in ('admin', 'superadmin') for user in db.users_list())


def test_concurrent_bootstrap_serialized_under_begin_immediate(env, monkeypatch):
    app, db, _, _ = env
    other = new_user(db, 'admin')
    barrier = Barrier(2)
    original = db._make_conn
    traces = []

    def connect():
        conn = original()
        conn.set_trace_callback(traces.append)
        return conn

    monkeypatch.setattr(db, '_make_conn', connect)

    def promote(uid):
        client = impersonate(app, uid)
        barrier.wait(timeout=10)
        try:
            return post(client, id=uid, role='superadmin').status_code
        finally:
            db._reset_conn()

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(promote, (1, other)))
    assert sorted(statuses) == [200, 200]
    assert db.query_one("SELECT COUNT(*) AS n FROM users WHERE role='superadmin' AND is_active=1")['n'] == 2
    assert sum(sql == 'BEGIN IMMEDIATE' for sql in traces) >= 2
    for i, sql in enumerate(traces):
        if 'COUNT(*)' in sql and 'users' in sql:
            assert 'BEGIN IMMEDIATE' in traces[:i]


def test_optional_source_readonly_copy(factory):
    value = os.environ.get('TRACKER_TEST_SOURCE_DB')
    if not value:
        pytest.skip('Set TRACKER_TEST_SOURCE_DB for optional read-only backup acceptance')
    source = Path(value).expanduser().resolve()
    if not source.is_file():
        pytest.skip('Optional source database unavailable')
    app, db, _ = factory(source=source)
    before = db.users_list()
    admin = next((row for row in before if row['role'] in ('admin', 'superadmin') and row['is_active']), None)
    if admin is None:
        pytest.skip('Source has no active administrative user; no automatic role restoration')
    client = impersonate(app, admin['id'])
    snapshot_before = snapshot(db)
    assert post(client, id=admin['id'], role='guest').status_code == 400
    assert snapshot(db) == snapshot_before
    assert client.get(LIST).json['is_admin']


@pytest.mark.parametrize('allowed', [False, True])
def test_profile_edit_preserves_permissions_absent_from_card(env, allowed):
    app, db, client, _ = env
    uid = new_user(db, 'user')
    db.exec('INSERT INTO user_permissions (user_id,perm_key,allowed) VALUES (?,?,?)',
            (uid, 'plugin.capacity.use', int(allowed)))
    response = post(client, id=uid, role='user', display_name='Updated',
                    is_active=True, permissions={'tab.tasks': True})
    assert response.status_code == 200
    assert db.user_permissions(uid)['plugin.capacity.use'] == allowed
    assert db.user_permissions(uid)['tab.tasks'] is True
