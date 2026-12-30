import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from test_map_live_load import db, client, login

URL = '/api/tracker/departments/coefficients'
HEADERS = {'X-CSRF-Token': 'reg-csrf'}


def item(dep_id, value=3.25, expected=None):
    return {'id': dep_id, 'value': value, 'expected_value': expected}


def post(client, items, direction='corp'):
    return client.post(URL, json={'direction': direction, 'items': items}, headers=HEADERS)


def snapshot(db):
    return {table: db.query('SELECT * FROM ' + table + ' ORDER BY 1')
            for table in ('departments', 'audit_log')}


@pytest.fixture
def banks(db, client):
    login(client)
    ids = []
    for name in ('Planning test A', 'Planning test B'):
        response = client.post('/api/tracker/department/save', headers=HEADERS, json={
            'name': name, 'full_name': name + ' full', 'color': '#abcdef',
            'headcount_retail': 4, 'headcount_corp': 6, 'expert_coef_retail': 2})
        assert response.status_code == 200, response.json
        assert response.json['created']
        ids.append(response.json['id'])
    return ids


def fresh_department(client, dep_id):
    response = client.get('/api/tracker/state')
    assert response.status_code == 200, response.json
    return next(row for row in response.json['departments'] if row['id'] == dep_id)


def test_real_create_null_expected_persists_fresh_state_and_isolates_columns(db, client, banks):
    before = db.query('SELECT * FROM departments ORDER BY id')
    assert fresh_department(client, banks[0])['expert_coef_corp'] is None
    response = post(client, [item(banks[0], '1,25'), item(banks[1], 0)])
    assert response.status_code == 200, response.json
    assert response.json == {'success': True, 'departments': [
        {'id': banks[0], 'expert_coef_corp': 1.25, 'expert_coef_retail': 2},
        {'id': banks[1], 'expert_coef_corp': 0, 'expert_coef_retail': 2}]}
    for old in before:
        expected = dict(old)
        if old['id'] in banks:
            expected['expert_coef_corp'] = 1.25 if old['id'] == banks[0] else 0
        assert db.query_one('SELECT * FROM departments WHERE id=?', (old['id'],)) == expected
    assert fresh_department(client, banks[0])['expert_coef_corp'] == 1.25
    with sqlite3.connect(db.path) as conn:
        assert conn.execute('SELECT expert_coef_corp FROM departments WHERE id=?', (banks[0],)).fetchone() == (1.25,)
    logs = db.query("SELECT * FROM audit_log WHERE entity='department' AND kind='update' AND entity_id IN (?,?) ORDER BY id", banks)
    assert len(logs) == 2
    for log, value in zip(logs, (1.25, 0)):
        assert log['user_id'] == 1
        assert json.loads(log['details']) == {
            'source': 'planning_coefficients', 'direction': 'corp',
            'before': {'expert_coef_corp': None}, 'after': {'expert_coef_corp': value}}


@pytest.mark.parametrize('direction', ['retail', 'corp'])
@pytest.mark.parametrize('clear', [None, '', '  '])
def test_each_direction_clear_and_zero_remain_distinct(db, client, banks, direction, clear):
    initial = 2 if direction == 'retail' else None
    assert post(client, [item(banks[0], 0, initial)], direction).status_code == 200
    assert fresh_department(client, banks[0])['expert_coef_' + direction] == 0
    assert post(client, [item(banks[0], clear, '0,0')], direction).status_code == 200
    row = fresh_department(client, banks[0])
    assert row['expert_coef_' + direction] is None
    assert row['expert_coef_' + ('corp' if direction == 'retail' else 'retail')] == (None if direction == 'retail' else 2)
    assert post(client, [item(banks[0], '2,5', '')], direction).status_code == 200
    assert fresh_department(client, banks[0])['expert_coef_' + direction] == 2.5


@pytest.mark.parametrize('value', [101, 1e100, '123456789,125', ' 3,125 ', 0, 0.000000001])
def test_finite_nonnegative_without_arbitrary_max_or_rounding(db, client, banks, value):
    response = post(client, [item(banks[0], value)])
    assert response.status_code == 200, response.json
    expected = float(str(value).replace(',', '.'))
    assert response.json['departments'][0]['expert_coef_corp'] == expected
    assert fresh_department(client, banks[0])['expert_coef_corp'] == expected


@pytest.mark.parametrize('field', ['value', 'expected_value'])
@pytest.mark.parametrize('bad', [True, False, [], {}, 'bad', float('nan'), float('inf'), -float('inf'),
                                 'NaN', 'Infinity', '-Infinity', -1, '-0,00001', '1,2,3'])
def test_invalid_last_value_rejects_entire_batch(db, client, banks, field, bad):
    before = snapshot(db)
    last = item(banks[1])
    last[field] = bad
    response = post(client, [item(banks[0]), last])
    assert response.status_code == 400, response.json
    assert response.json['success'] is False
    assert snapshot(db) == before


@pytest.mark.parametrize('body', [None, [], True, {}, {'items': []}, {'direction': 'bad', 'items': []},
                                  {'direction': [], 'items': []}, {'direction': 'corp'},
                                  {'direction': 'corp', 'items': None}, {'direction': 'corp', 'items': {}},
                                  {'direction': 'corp', 'items': []}, {'direction': 'corp', 'items': [None]},
                                  {'direction': 'corp', 'items': [True]}])
def test_malformed_body(db, client, banks, body):
    before = snapshot(db)
    response = client.post(URL, json=body, headers=HEADERS)
    assert response.status_code == 400
    assert snapshot(db) == before


@pytest.mark.parametrize('field', ['id', 'value', 'expected_value'])
def test_missing_fields_never_clear(db, client, banks, field):
    before = snapshot(db)
    last = item(banks[1])
    del last[field]
    assert post(client, [item(banks[0]), last]).status_code == 400
    assert snapshot(db) == before


@pytest.mark.parametrize('bad_id', ['', ' ', 1, None, True, [], {}, ' trailing '])
def test_malformed_id(db, client, banks, bad_id):
    before = snapshot(db)
    assert post(client, [item(banks[0]), item(bad_id)]).status_code == 400
    assert snapshot(db) == before


def test_duplicate_ids_and_malformed_json(db, client, banks):
    before = snapshot(db)
    assert post(client, [item(banks[0]), item(banks[0])]).status_code == 400
    assert client.post(URL, data='{"direction":', content_type='application/json', headers=HEADERS).status_code == 400
    assert snapshot(db) == before


@pytest.mark.parametrize('unknown', [True, False])
def test_all_ids_and_expectations_checked_before_any_write(db, client, banks, unknown):
    db.exec("CREATE TRIGGER forbid_early_coef_write BEFORE UPDATE ON departments "
            "BEGIN SELECT RAISE(ABORT,'must validate all first'); END")
    before = snapshot(db)
    last = item('unknown-bank') if unknown else item(banks[1], 4, 9)
    response = post(client, [item(banks[0]), last])
    assert response.status_code == 409, response.json
    assert snapshot(db) == before


def test_stale_noop_also_conflicts_and_never_loses_update(db, client, banks):
    assert post(client, [item(banks[0], 7)]).status_code == 200
    before = snapshot(db)
    assert post(client, [item(banks[0], 7, None)]).status_code == 409
    assert post(client, [item(banks[0], 8, None)]).status_code == 409
    assert snapshot(db) == before
    assert post(client, [item(banks[0], 8, '7,0')]).status_code == 200


@pytest.mark.parametrize('table,event,condition', [
    ('departments', 'UPDATE', 'NEW.id'), ('audit_log', 'INSERT', 'NEW.entity_id')])
def test_write_and_audit_failures_roll_back_whole_batch(db, client, banks, table, event, condition):
    db.exec('CREATE TRIGGER fail_coefficients BEFORE ' + event + ' ON ' + table +
            ' WHEN ' + condition + "='" + banks[1] + "' BEGIN SELECT RAISE(ABORT,'forced coefficients failure'); END")
    before = snapshot(db)
    with pytest.raises(sqlite3.IntegrityError, match='forced coefficients failure'):
        post(client, [item(banks[0]), item(banks[1])])
    assert snapshot(db) == before
    assert fresh_department(client, banks[0])['expert_coef_corp'] is None


def test_semantic_noop_has_no_updates_or_audit(db, client, banks):
    db.exec("CREATE TRIGGER forbid_coef_update BEFORE UPDATE ON departments BEGIN SELECT RAISE(ABORT,'no-op update'); END")
    db.exec("CREATE TRIGGER forbid_coef_audit BEFORE INSERT ON audit_log BEGIN SELECT RAISE(ABORT,'no-op audit'); END")
    before = snapshot(db)
    changes = db._conn().total_changes
    assert post(client, [item(banks[0], '', None)]).json == {'success': True, 'departments': [
        {'id': banks[0], 'expert_coef_corp': None, 'expert_coef_retail': 2}]}
    assert post(client, [item(banks[0], '2,0', 2)], 'retail').status_code == 200
    assert snapshot(db) == before
    assert db._conn().total_changes == changes


def test_login_csrf_exact_permission_guest_and_inactive(db, client, banks):
    before = snapshot(db)
    with client.session_transaction() as session:
        session.clear()
        session['csrf'] = 'reg-csrf'
    assert post(client, [item(banks[0])]).status_code == 401
    login(client)
    for headers in ({}, {'X-CSRF-Token': 'bad'}):
        response = client.post(URL, json={'direction': 'corp', 'items': [item(banks[0])]}, headers=headers)
        assert response.status_code == 400 and response.json['error'] == 'csrf'
    uid = db.exec("INSERT INTO users(username,kody_hash,role,is_active,created_at) VALUES ('coef_user','','user',1,'2026-12-17')")
    login(client, uid)
    db.exec('INSERT INTO user_permissions(user_id,perm_key,allowed) VALUES (?,?,1)', (uid, 'action.task.edit'))
    assert post(client, [item(banks[0])]).status_code == 403
    db.exec('INSERT INTO user_permissions(user_id,perm_key,allowed) VALUES (?,?,1)', (uid, 'action.department.create'))
    assert post(client, [item(banks[0])]).status_code == 403
    assert snapshot(db) == before
    db.exec('INSERT INTO user_permissions(user_id,perm_key,allowed) VALUES (?,?,1)', (uid, 'action.department.edit'))
    assert post(client, [item(banks[0])]).status_code == 200
    after = snapshot(db)
    db.exec("UPDATE users SET role='guest' WHERE id=?", (uid,))
    assert post(client, [item(banks[0], 4, 3.25)]).status_code == 403
    db.exec("UPDATE users SET role='user',is_active=0 WHERE id=?", (uid,))
    assert post(client, [item(banks[0], 4, 3.25)]).status_code == 401
    assert snapshot(db) == after


def test_begin_immediate_and_concurrent_requests_have_one_winner(db, client, banks, monkeypatch):
    statements = []
    make_conn = db._make_conn
    def traced_conn():
        conn = make_conn()
        conn.set_trace_callback(statements.append)
        return conn
    monkeypatch.setattr(db, '_make_conn', traced_conn)
    barrier = Barrier(2)
    app = client.application
    def submit(value):
        try:
            with app.test_client() as concurrent_client:
                login(concurrent_client)
                barrier.wait(timeout=10)
                response = post(concurrent_client, [item(banks[0], value)])
                return response.status_code, value
        finally:
            db._reset_conn()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, [4, 5]))
    assert sorted(status for status, _ in results) == [200, 409]
    winner = next(value for status, value in results if status == 200)
    assert fresh_department(client, banks[0])['expert_coef_corp'] == winner
    assert statements.count('BEGIN IMMEDIATE') == 2
    logs = db.query("SELECT * FROM audit_log WHERE entity_id=? AND kind='update'", (banks[0],))
    assert len(logs) == 1


def test_batch_bound(db, client, banks):
    before = snapshot(db)
    response = post(client, [item(banks[0])] * 501)
    assert response.status_code == 400
    assert snapshot(db) == before
