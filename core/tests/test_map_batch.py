import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from test_map_live_load import db, client, login, _map_task
import audit_map_import as amap
from plugins import rating

URL = '/api/tracker/map/scores/batch'
HEADERS = {'X-CSRF-Token': 'reg-csrf'}


@pytest.fixture
def tasks(db, client):
    _map_task(db, 'batch_a', 'Проверка', {'ББ': 1, 'ПБ': 2}, 'ББ')
    _map_task(db, 'batch_b', 'Подготовка', {'ПБ': 3})
    login(client)
    return ['batch_a', 'batch_b']


def item(tid='batch_a', scores=None, expected=None):
    return {'task_id': tid, 'scores': {'ББ': 4} if scores is None else scores,
            'expected_scores': {'ББ': 1, 'ПБ': 2} if expected is None else expected}


def post(client, items):
    return client.post(URL, json={'items': items}, headers=HEADERS)


def snapshot(db):
    return {table: db.query('SELECT * FROM ' + table + ' ORDER BY 1') for table in
            ('tasks', 'audit_log', 'task_departments', 'gantt_task_load_overrides')}


def watch_hooks(db, client, monkeypatch):
    calls = []
    def emit(event, **kwargs):
        if event == 'on_map_change':
            # A separate DB connection must already see the committed batch.
            with sqlite3.connect(db.path, timeout=1) as conn:
                conn.execute('BEGIN IMMEDIATE')
                values = conn.execute("SELECT id,map_scores_json FROM tasks WHERE id LIKE 'batch_%' ORDER BY id").fetchall()
                conn.rollback()
            calls.append(values)
    monkeypatch.setattr(client.application.config['PLUGIN_REGISTRY'], 'emit', emit)
    return calls


def test_api_batch_success_public_shape_audit_and_hook_after_commit(db, client, tasks, monkeypatch):
    calls = watch_hooks(db, client, monkeypatch)
    overrides = db.query('SELECT * FROM gantt_task_load_overrides')
    response = post(client, [item(), item('batch_b', {'ПБ': '1,25', 'ББ': 0}, {'ПБ': 3})])
    assert response.status_code == 200, response.json
    data = response.json
    assert data['ok'] is True and len(data['tasks']) == 2
    assert len(calls) == 1
    assert json.loads(calls[0][0][1]) == {'ББ': 4}
    for task in data['tasks']:
        assert task['success'] and task['changed']
        assert set(task) == {'success', 'changed', 'id', 'status', 'map_status', 'map_scores_json',
                             'map_points_json', 'map_project_json', 'in_rating'}
        current = client.post('/api/tracker/map/task', json={'id': task['id']}, headers=HEADERS).json
        # v1.25: ответ правки одной проверки дополнительно отдаёт этапы, срок и окончание этапа (поле task)
        plan = current.pop('task')
        assert {'deadline', 'map_plan_end', 'map_end', 'completed_at'} <= set(plan)
        assert dict(task, changed=False) == current
    assert data['load'] == amap.map_load(db)
    logs = db.query("SELECT * FROM audit_log WHERE entity='audit_map' AND entity_id LIKE 'batch_%' ORDER BY entity_id")
    assert len(logs) == 2
    assert json.loads(logs[0]['details'])['before']['scores'] == {'ББ': 1, 'ПБ': 2}
    assert json.loads(logs[0]['details'])['after']['scores'] == {'ББ': 4}
    assert db.query('SELECT * FROM gantt_task_load_overrides') == overrides


@pytest.mark.parametrize('bad', [True, False, [], {}, float('nan'), float('inf'), -1, 101, 'NaN', 'Infinity'])
@pytest.mark.parametrize('field', ['scores', 'expected_scores'])
def test_invalid_last_item_all_or_nothing(db, client, tasks, bad, field, monkeypatch):
    calls = watch_hooks(db, client, monkeypatch)
    before = snapshot(db)
    last = item('batch_b', {'ПБ': 4}, {'ПБ': 3})
    last[field] = {'ПБ': bad}
    response = post(client, [item(), last])
    assert response.status_code == 400, response.json
    assert snapshot(db) == before and not calls


@pytest.mark.parametrize('body', [None, [], True, {}, {'items': None}, {'items': []}, {'items': {}},
                                  {'items': [None]}, {'items': [{'task_id': 'batch_a', 'scores': {}}]},
                                  {'items': [item(), item()]}, {'items': [item(str(i)) for i in range(501)]},
                                  {'items': [item('', {})]}, {'items': [item(123, {})]},
                                  {'items': [item(scores={'unknown': 1})]},
                                  {'items': [item(scores={'ББ': 1, ' бб ': 2})]}])
def test_malformed_body(db, client, tasks, body):
    before = snapshot(db)
    response = client.post(URL, json=body, headers=HEADERS)
    assert response.status_code == 400, response.json
    assert snapshot(db) == before


@pytest.mark.parametrize('second', [item('missing', {}, {}), item('batch_b', {}, {'ПБ': 2})])
def test_missing_or_stale_last_item_rolls_back(db, client, tasks, second, monkeypatch):
    calls = watch_hooks(db, client, monkeypatch)
    before = snapshot(db)
    response = post(client, [item(), second])
    assert response.status_code == 409, response.json
    assert snapshot(db) == before and not calls


def test_expected_is_full_semantic_map_and_stale_does_not_lose_update(db, client, tasks):
    before = snapshot(db)
    assert post(client, [item(expected={'ББ': 1})]).status_code == 409
    assert snapshot(db) == before
    response = post(client, [item(scores={' бб ': '4,0'}, expected={' пб ': '2,0', 'ББ': 1.0, 'УБ': 0})])
    assert response.status_code == 200, response.json
    after = snapshot(db)
    assert post(client, [item(scores={'ПБ': 99})]).status_code == 409
    assert snapshot(db) == after


@pytest.mark.parametrize('status,map_status', [('done', 'Проверка'), ('cancelled', 'Проверка'),
                                               ('active', ' Завершено '), ('active', 'отмена')])
def test_closed_guard_even_for_noop(db, client, tasks, status, map_status):
    db.exec('UPDATE tasks SET status=?,map_status=? WHERE id=?', (status, map_status, 'batch_b'))
    before = snapshot(db)
    response = post(client, [item(), item('batch_b', {'ПБ': 3}, {'ПБ': 3})])
    assert response.status_code == 409, response.json
    assert snapshot(db) == before
    assert 'batch_b' not in client.get('/api/tracker/map/load').json['tasks']


def test_atomic_audit_failure_rolls_back_prior_updates(db, client, tasks, monkeypatch):
    calls = watch_hooks(db, client, monkeypatch)
    db.exec("CREATE TRIGGER fail_batch_audit BEFORE INSERT ON audit_log WHEN NEW.entity_id='batch_b' "
            "BEGIN SELECT RAISE(ABORT,'forced batch audit'); END")
    before = snapshot(db)
    with pytest.raises(sqlite3.IntegrityError, match='forced batch audit'):
        post(client, [item(), item('batch_b', {'ПБ': 4}, {'ПБ': 3})])
    assert snapshot(db) == before and not calls


def test_atomic_update_failure_rolls_back(db, client, tasks):
    db.exec("CREATE TRIGGER fail_batch_update BEFORE UPDATE ON tasks WHEN NEW.id='batch_b' "
            "BEGIN SELECT RAISE(ABORT,'forced batch update'); END")
    before = snapshot(db)
    with pytest.raises(sqlite3.IntegrityError, match='forced batch update'):
        post(client, [item(), item('batch_b', {}, {'ПБ': 3})])
    assert snapshot(db) == before


def test_noop_returns_public_task_without_audit(db, client, tasks, monkeypatch):
    calls = watch_hooks(db, client, monkeypatch)
    before = snapshot(db)
    response = post(client, [item(scores={'ББ': 1, 'ПБ': 2})])
    assert response.status_code == 200 and not response.json['tasks'][0]['changed']
    assert snapshot(db) == before and len(calls) == 1


def test_auth_csrf_permissions(db, client, tasks):
    with client.session_transaction() as session:
        session.clear()
    assert post(client, [item()]).status_code in (302, 400, 401)
    login(client)
    for headers in ({}, {'X-CSRF-Token': 'bad'}):
        response = client.post(URL, json={'items': [item()]}, headers=headers)
        assert response.status_code == 400 and response.json['error'] == 'csrf'
    uid = db.exec("INSERT INTO users(username,kody_hash,role,is_active,created_at) VALUES ('batch_user','','user',1,'2026-12-17')")
    login(client, uid)
    before = snapshot(db)
    assert post(client, [item()]).status_code == 403
    assert snapshot(db) == before
    db.exec('INSERT INTO user_permissions(user_id,perm_key,allowed) VALUES (?,?,1)', (uid, 'action.task.edit'))
    assert post(client, [item()]).status_code == 200
    db.exec("UPDATE users SET role='guest' WHERE id=?", (uid,))
    assert post(client, [item(expected={'ББ': 4})]).status_code == 403


@pytest.mark.parametrize('retail,rc,corp,cc,expected', [
    (2, 1.5, 3, 2, 9), (2, None, 3, 2, None), (0, None, 0, None, None),
    (2, 0, 0, None, 0), (0, None, 3, 2, 6), (None, None, 3, 2, 6),
    (None, None, None, None, None),
])
def test_capacity_readonly_get_and_rating_parity(db, client, tasks, retail, rc, corp, cc, expected):
    dep = next(d for d in db.query('SELECT * FROM departments ORDER BY id') if amap.tb_banks.dep_abbr(d) == 'ББ')
    db.exec('UPDATE departments SET headcount_retail=?,expert_coef_retail=?,headcount_corp=?,expert_coef_corp=? WHERE id=?',
            (retail, rc, corp, cc, dep['id']))
    before = snapshot(db)
    changes = db._conn().total_changes
    first = client.get('/api/tracker/map/load')
    assert first.status_code == 200
    data = first.json
    bank = next(b for b in data['banks'] if b['id'] == dep['id'])
    total = data['totals'][dep['id']]
    assert bank['capacity'] == total['capacity'] == expected
    assert total['breakdown'] == bank['breakdown']
    assert bank['breakdown']['retail'] == {'headcount': retail, 'expert_coef': rc,
                                         'capacity': retail * rc if retail and rc is not None else (0 if retail == 0 else None)}
    assert total['utilization'] == (total['total'] / expected if expected is not None and expected > 0 else None)
    for direction in ('all', 'retail', 'corp'):
        rated = rating._map_load(db, direction=direction)
        assert amap.bank_capacity(db.query_one('SELECT * FROM departments WHERE id=?', (dep['id'],)), direction)['capacity'] == rated['capacity']['ББ']
    assert client.get('/api/tracker/map/load').json == data
    assert db._conn().total_changes == changes and snapshot(db) == before


def test_same_map_status_syncs_stale_tracker_status(db, client, tasks):
    db.exec("UPDATE tasks SET status='done' WHERE id='batch_a'")
    response = client.post('/api/tracker/map/task', json={'id': 'batch_a', 'map_status': 'Проверка'}, headers=HEADERS)
    assert response.status_code == 200, response.json
    assert response.json['changed'] and response.json['status'] == 'active'


def test_same_done_status_without_points_not_blocked_and_not_rated(db, client, tasks):
    # v1.24: баллы больше не блокируют «Завершено» (оценка идёт потом во вкладке рейтинга);
    # без баллов проверка в «Таблицу текущих проектов» не попадает
    db.exec("UPDATE tasks SET map_status='Завершено',status='active',map_points_json='',map_project_json='' WHERE id='batch_a'")
    response = client.post('/api/tracker/map/task', json={'id': 'batch_a', 'map_status': 'Завершено'}, headers=HEADERS)
    assert response.status_code == 200, response.json
    t = db.query_one("SELECT map_status, status, map_points_json FROM tasks WHERE id='batch_a'")
    assert (t['map_status'], t['status'], t['map_points_json'] or '') == ('Завершено', 'done', '')
    if db.query_one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rating_task_links'"):
        assert not db.query_one("SELECT 1 FROM rating_task_links WHERE task_id='batch_a'")


def test_concurrent_api_batches_one_winner_no_lost_update(db, client, tasks):
    barrier = Barrier(2)
    app = client.application
    def submit(value):
        with app.test_client() as concurrent_client:
            login(concurrent_client)
            barrier.wait(timeout=10)
            return post(concurrent_client, [item(scores={'ББ': value})]).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(submit, value) for value in (8, 9)]
        statuses = sorted(f.result(timeout=20) for f in futures)
    assert statuses == [200, 409]
    final = amap.scores_of(db.query_one("SELECT map_scores_json FROM tasks WHERE id='batch_a'")['map_scores_json'])
    assert final in ({'ББ': 8}, {'ББ': 9})
    assert len(db.query("SELECT * FROM audit_log WHERE entity='audit_map' AND entity_id='batch_a'")) == 1


@pytest.mark.parametrize('bad_last,expected_code', [
    (item('batch_b', {}, {'ПБ': 999}), 400),
    (item('batch_b', {}, {'ПБ': 2}), 409),
])
def test_entire_batch_validated_before_first_write(db, client, tasks, bad_last, expected_code):
    db.exec("CREATE TRIGGER forbid_early_update BEFORE UPDATE ON tasks WHEN NEW.id='batch_a' "
            "BEGIN SELECT RAISE(ABORT,'validation must precede all writes'); END")
    before = snapshot(db)
    assert post(client, [item(), bad_last]).status_code == expected_code
    assert snapshot(db) == before


def test_full_replacement_clear_and_numeric_boundaries(db, client, tasks):
    response = post(client, [item(scores={'ББ': 100, 'ПБ': 0, 'УБ': None})])
    assert response.status_code == 200, response.json
    assert json.loads(response.json['tasks'][0]['map_scores_json']) == {'ББ': 100}
    response = post(client, [item(scores={}, expected={'ББ': '100,0', 'ПБ': None})])
    assert response.status_code == 200, response.json
    assert response.json['tasks'][0]['map_scores_json'] == ''
    assert post(client, [item(scores={'ББ': 1}, expected={})]).status_code == 200


def test_maximum_500_items_accepted(db, client, tasks):
    for i in range(500):
        _map_task(db, 'limit_%03d' % i, 'Проверка', {})
    response = post(client, [item('limit_%03d' % i, {'ББ': 1}, {}) for i in range(500)])
    assert response.status_code == 200, response.json
    assert len(response.json['tasks']) == 500
    assert all(t['changed'] for t in response.json['tasks'])
    assert len(db.query("SELECT id FROM audit_log WHERE entity='audit_map' AND entity_id LIKE 'limit_%'")) == 500


def test_response_load_failure_rolls_back_batch(db, client, tasks, monkeypatch):
    before = snapshot(db)
    calls = watch_hooks(db, client, monkeypatch)
    def fail_load(tx):
        raise RuntimeError('forced load failure')
    monkeypatch.setattr(amap, 'map_load', fail_load)
    with pytest.raises(RuntimeError, match='forced load failure'):
        post(client, [item()])
    assert snapshot(db) == before and not calls
