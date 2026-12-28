"""Pockets resolve regression: every write targets a disposable real-DB backup.
POCKETS_TEST_SOURCE_DB overrides the read-only source (never opened by TrackerDB).
"""
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import app as backend
from auth import hash_kody
from db import TrackerDB
from plugins import pockets

BASE = '/api/plugins/pockets'
CORP, RETAIL = pockets.DIRS
HEADERS = {'X-CSRF-Token': 'resolve-test-csrf'}
PREFIX = 'RESOLVE_TEST_'
TABLES = ('tasks', 'pockets', 'pocket_plans', 'audit_log')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope='session')
def real_snapshot(tmp_path_factory):
    default = CORE.parents[1] / 'task_tracker.db'
    source = Path(os.environ.get('POCKETS_TEST_SOURCE_DB', default)).resolve()
    if not source.is_file():
        pytest.fail('Real DB required: set POCKETS_TEST_SOURCE_DB (read-only)')
    before = digest(source)
    destination = tmp_path_factory.mktemp('pockets-real-snapshot') / 'snapshot.db'
    with sqlite3.connect(source.as_uri() + '?mode=ro', uri=True) as src:
        with sqlite3.connect(destination) as dst:
            src.backup(dst)
    yield destination
    assert digest(source) == before, 'Source database must remain byte-for-byte unchanged'


@pytest.fixture
def env(real_snapshot, tmp_path, monkeypatch):
    target = tmp_path / 'disposable.db'
    shutil.copyfile(real_snapshot, target)
    db = TrackerDB(target)
    users = {}
    for role in ('admin', 'superadmin', 'user', 'guest'):
        users[role] = db.user_create(PREFIX + role, hash_kody('test-only'), role, role, '')
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'db_path': str(target), 'secret_key': 'resolve-test-secret'}))
    monkeypatch.setattr(backend, 'CONFIG_PATH', config)
    monkeypatch.setattr(backend, 'TrackerDB', lambda path: db)
    monkeypatch.setattr(backend, '_read_release_version', lambda: '')

    def load_plugins(path, app, store, hooks):
        pockets.register(app, store, hooks)
        return []

    monkeypatch.setattr(backend, 'load_plugins', load_plugins)
    app = backend.create_app()
    app.config.update(TESTING=True)
    client = app.test_client()

    def login(role='admin'):
        with client.session_transaction() as session:
            session.clear()
            if role:
                session['uid'] = users[role]
            session['csrf'] = HEADERS['X-CSRF-Token']

    login()
    yield client, db, login
    db._reset_conn()


def state(db):
    return {t: db.query('SELECT * FROM ' + t + ' ORDER BY id') for t in TABLES}


def task(db, tid, name, year=2026, direction=CORP, **extra):
    row = dict(id=PREFIX + tid, name=PREFIX + tid, pocket=name, task_type=direction,
               start_date=('%d-03-01' % year) if year else None, deadline=None,
               status='active', task_kind='audit', created_at='2025-01-01')
    row.update(extra)
    db.exec('INSERT INTO tasks (' + ','.join('"%s"' % k for k in row) + ') VALUES (' +
            ','.join('?' for _ in row) + ')', tuple(row.values()))
    return row['id']


def pocket(db, name, year=2026, direction=CORP, **extra):
    row = dict(name=name, year=year, direction=direction, is_active=1, plan_count=2)
    row.update(extra)
    return db.exec('INSERT INTO pockets (' + ','.join(row) + ') VALUES (' +
                   ','.join('?' for _ in row) + ')', tuple(row.values()))


def plan(db, pid, start='2026-01-01', end='2026-12-31', count=3):
    return db.exec('INSERT INTO pocket_plans(pocket_id,date_from,date_to,plan_count,comment,created_at,updated_at) '
                   'VALUES (?,?,?,?,?,?,?)', (pid, start, end, count, 'keep', 'created', 'updated'))


def post(c, path, body):
    return c.post(BASE + path, json=body, headers=HEADERS)


def preview(c, body):
    r = post(c, '/resolve/preview', body)
    assert r.status_code == 200, r.json
    assert r.json['token'] == r.json['preview_token']
    assert r.json['count'] == r.json['counts']['tasks_changed']
    return r.json


def resolve(c, body):
    before = preview(c, body)
    r = post(c, '/resolve', dict(body, preview_token=before['preview_token']))
    assert r.status_code == 200, r.json
    return before, r.json


@pytest.mark.parametrize('role,status', [('user', 403), ('guest', 403), (None, 401)])
@pytest.mark.parametrize('route', ['/resolve/preview', '/resolve', '/unknown/summary'])
def test_permissions(env, role, status, route):
    c, db, login = env
    login(role)
    before = state(db)
    r = c.get(BASE + route) if route.endswith('summary') else post(c, route, {'action': 'delete', 'source': 'x'})
    assert r.status_code == status, r.json
    assert state(db) == before


@pytest.mark.parametrize('role', ['admin', 'superadmin'])
def test_admin_and_superadmin_can_resolve(env, role):
    c, db, login = env
    login(role)
    task(db, 'allowed', PREFIX + 'allowed')
    assert c.get(BASE + '/unknown/summary').status_code == 200
    resolve(c, {'action': 'delete', 'source': PREFIX + 'allowed'})


def test_csrf_required(env):
    c, db, _ = env
    before = state(db)
    assert c.post(BASE + '/resolve', json={'action': 'delete', 'source': 'x'}).status_code == 400  # global app CSRF guard
    assert state(db) == before


@pytest.mark.parametrize('body,code', [
    ([], 'invalid_body'), ({'action': 'bad', 'source': 'x'}, 'invalid_action'),
    ({'action': 'delete', 'source': ''}, 'invalid_source'),
    ({'action': 'delete', 'source': 1}, 'invalid_source'),
    ({'action': 'add', 'source': 'x', 'directions': []}, 'invalid_directions'),
    ({'action': 'add', 'source': 'x', 'directions': ['bad']}, 'invalid_directions'),
    ({'action': 'merge', 'source': 'x', 'name': 'y', 'target_id': True}, 'invalid_target'),
    ({'action': 'merge', 'source': 'x', 'target_id': 1}, 'name_required'),
    ({'action': 'merge', 'source': 'x', 'target_id': 1, 'name': 'y'}, 'directions_required'),
    ({'action': 'delete', 'source': 'x', 'preview_token': 7}, 'invalid_preview_token'),
])
def test_invalid_requests(env, body, code):
    c, db, _ = env
    before = state(db)
    r = post(c, '/resolve/preview', body)
    assert r.status_code == 400 and r.json['code'] == code, r.json
    assert state(db) == before


def test_delete_all_years_kinds_statuses_keeps_tasks_and_plans(env):
    c, db, _ = env
    source = PREFIX + 'Delete'
    pid = pocket(db, source)
    plan(db, pid)
    ids = [task(db, 'delete%d' % n, nm, y, dr, status=st, task_kind=kind)
           for n, (nm, y, dr, st, kind) in enumerate([
               (source, 2026, CORP, 'active', 'audit'),
               (source.lower() + '_2027', 2027, RETAIL, 'cancelled', 'audit'),
               ('  ' + source + '  ', None, '', 'done', 'other'),
               (source + '-2024', 2024, CORP, 'done', 'audit')])]
    task(db, 'not-delete', source + 'Other')
    before = state(db)
    body = {'action': 'delete', 'source': source}
    p = preview(c, body)
    assert state(db) == before
    assert p['count'] == 4
    r = post(c, '/resolve', dict(body, preview_token=p['token']))
    assert r.status_code == 200, r.json
    after = state(db)
    assert len(after['tasks']) == len(before['tasks'])
    for old, new in zip(before['tasks'], after['tasks']):
        assert new == dict(old, pocket='') if old['id'] in ids else new == old
    assert before['pockets'] == after['pockets'] and before['pocket_plans'] == after['pocket_plans']
    replay = post(c, '/resolve', dict(body, preview_token=p['token']))
    assert replay.status_code == 200 and replay.json['idempotent'] is True
    assert state(db) == after


@pytest.mark.parametrize('directions', [[CORP], [RETAIL], [CORP, RETAIL]])
def test_add_unknown_directions_all_years(env, directions):
    c, db, _ = env
    source = PREFIX + 'Add'
    for n, year in enumerate([2024, 2026, 2027]):
        task(db, 'add%d' % n, source + ('_%d' % year if n else ''), year, directions[0])
    body = {'action': 'add', 'source': source, 'directions': directions}
    _, result = resolve(c, body)
    rows = db.query('SELECT * FROM pockets WHERE name=?', (source,))
    assert {(p['year'], p['direction']) for p in rows} == {(y, d) for y in [2024, 2026, 2027] for d in directions}
    assert result['directions'] == [pockets._DIR_KEY[d] for d in directions]
    assert not any(i['source'].startswith(source) for i in c.get(BASE + '/unknown/summary').json['items'])
    before = state(db)
    r = post(c, '/resolve', dict(body, preview_token=result['token']))
    assert r.status_code == 200 and r.json['idempotent'] is True
    assert state(db) == before


@pytest.mark.parametrize('direction', ['', 'ambiguous'])
def test_ambiguous_add_requires_explicit_directions(env, direction):
    c, db, _ = env
    source = PREFIX + 'Ambiguous'
    task(db, 'ambiguous', source, direction=direction)
    body = {'action': 'add', 'source': source}
    r = post(c, '/resolve/preview', body)
    assert r.status_code == 400 and r.json['code'] == 'directions_required'
    resolve(c, dict(body, directions=[CORP, RETAIL]))
    assert not any(i['source'] == source for i in c.get(BASE + '/unknown/summary').json['items'])


def test_add_infers_single_direction_and_canonicalizes_year_source(env):
    c, db, _ = env
    source = PREFIX + 'Suffix'
    task(db, 'suffix', source + '_2027', 2027)
    _, r = resolve(c, {'action': 'add', 'source': source + '_2027'})
    assert r['name'] == source
    assert db.query_one('SELECT id FROM pockets WHERE name=? AND year=2027', (source,))
    assert not any(i['source'] == source + '_2027' for i in c.get(BASE + '/unknown/summary').json['items'])


def test_add_cannot_drop_observed_directions(env):
    c, db, _ = env
    source = PREFIX + 'Both'
    task(db, 'bothc', source, direction=CORP)
    task(db, 'bothr', source, direction=RETAIL)
    before = state(db)
    body = {'action': 'add', 'source': source}
    assert post(c, '/resolve/preview', body).json['code'] == 'directions_required'
    r = post(c, '/resolve/preview', dict(body, directions=[CORP]))
    assert r.status_code == 409 and r.json['code'] == 'directions_conflict'
    assert state(db) == before


def merge_setup(db):
    source, target = PREFIX + 'Source', PREFIX + 'Target'
    old_ids = []
    task_ids = []
    for year in (2024, 2026, 2027, 2029):
        for dr in (CORP, RETAIL):
            for name in (target, source):
                pid = pocket(db, name, year, dr)
                old_ids.append(pid)
                # Identical plus intersecting periods must NOT be deduplicated.
                plan(db, pid, '%d-01-01' % year, '%d-08-31' % year)
                plan(db, pid, '%d-05-01' % year, '%d-12-31' % year, 4)
                if year != 2029:
                    task_ids.append(task(db, str(pid), name + ('_%d' % year if dr == RETAIL else ''),
                                         year, dr, status='cancelled' if year == 2024 else 'done',
                                         task_kind='other' if dr == RETAIL else 'audit'))
    task_ids.append(task(db, 'undated', target, None, ''))
    target_id = db.query_one('SELECT id FROM pockets WHERE name=? AND year=2026 AND direction=?', (target, CORP))['id']
    return {'action': 'merge', 'source': source, 'target_id': target_id,
            'name': PREFIX + 'Final', 'directions': [CORP, RETAIL]}, old_ids, task_ids


@pytest.mark.parametrize('directions', [[CORP, RETAIL], [CORP], [RETAIL]])
@pytest.mark.parametrize('final', ['new', 'source', 'target'])
def test_merge_whole_family_preserves_every_plan_id_and_period(env, directions, final):
    c, db, _ = env
    body, old_ids, task_ids = merge_setup(db)
    body['directions'] = directions
    if final != 'new':
        body['name'] = PREFIX + ('Source' if final == 'source' else 'Target')
    before = state(db)
    p, r = resolve(c, body)
    after = state(db)
    assert p['counts']['source_tasks'] + p['counts']['target_tasks'] == len(task_ids)
    assert p['counts']['plans'] == 32
    assert len(after['tasks']) == len(before['tasks'])
    for old, new in zip(before['tasks'], after['tasks']):
        if old['id'] not in task_ids:
            assert new == old
            continue
        dr = directions[0] if len(directions) == 1 else old['task_type']
        assert new == dict(old, pocket=pockets.renamed_pocket(old['pocket'], body['name']), task_type=dr)
    final_pockets = db.query('SELECT * FROM pockets WHERE name=?', (body['name'],))
    assert {(p['year'], p['direction']) for p in final_pockets} >= {(y, d) for y in (2024, 2026, 2027, 2029) for d in directions}
    final_ids = {p['id'] for p in final_pockets}
    assert len(final_ids & set(old_ids)) == 4 * len(directions)
    new_plans = {p['id']: p for p in after['pocket_plans']}
    for pl in before['pocket_plans']:
        actual = new_plans[pl['id']]
        assert {k: v for k, v in actual.items() if k != 'pocket_id'} == {k: v for k, v in pl.items() if k != 'pocket_id'}
        if pl['pocket_id'] in old_ids:
            assert actual['pocket_id'] in final_ids
    replay = post(c, '/resolve', dict(body, preview_token=p['token']))
    assert replay.status_code == 200 and replay.json['idempotent'] is True
    assert state(db) == after


def test_merge_unknown_without_dictionary_rows(env):
    c, db, _ = env
    source = PREFIX + 'Unknown'
    task(db, 'mergeunknown', source, 2021, '')
    pid = pocket(db, PREFIX + 'Known', 2030)
    plid = plan(db, pid, '2030-01-01', '2030-12-31')
    resolve(c, {'action': 'merge', 'source': source, 'target_id': pid,
                'name': PREFIX + 'Merged', 'directions': [RETAIL]})
    assert db.query_one('SELECT * FROM pocket_plans WHERE id=?', (plid,))['pocket_id'] == pid
    assert db.query_one('SELECT * FROM tasks WHERE id=?', (PREFIX + 'mergeunknown',))['task_type'] == RETAIL


@pytest.mark.parametrize('collision_name', [PREFIX + 'Final', '  resolve_test_final  ', PREFIX + 'Final_2026'])
def test_merge_name_collision_no_writes(env, collision_name):
    c, db, _ = env
    body, _, _ = merge_setup(db)
    pocket(db, collision_name, 2026)
    before = state(db)
    r = post(c, '/resolve/preview', body)
    assert r.status_code == 409 and r.json['code'] == 'name_conflict', r.json
    assert state(db) == before


@pytest.mark.parametrize('mutation', ['task', 'source_pocket', 'target_plan', 'collision'])
def test_stale_preview_409(env, mutation):
    c, db, _ = env
    body, ids, tids = merge_setup(db)
    token = preview(c, body)['token']
    if mutation == 'task':
        db.exec('UPDATE tasks SET name=name || ? WHERE id=?', ('changed', tids[0]))
    elif mutation == 'source_pocket':
        db.exec('UPDATE pockets SET comment=? WHERE id=?', ('changed', ids[1]))
    elif mutation == 'target_plan':
        db.exec('UPDATE pocket_plans SET plan_count=plan_count+1 WHERE pocket_id=?', (ids[0],))
    else:
        pocket(db, body['name'], 2026)
    before = state(db)
    r = post(c, '/resolve', dict(body, preview_token=token))
    assert r.status_code == 409, r.json
    assert state(db) == before


@pytest.mark.parametrize('action', ['delete', 'add', 'merge'])
def test_token_mandatory_wrong_token_and_body_change(env, action):
    c, db, _ = env
    source = PREFIX + 'Token'
    task(db, 'token', source)
    body = {'action': action, 'source': source, 'directions': [CORP]}
    if action == 'merge':
        body.update(target_id=pocket(db, PREFIX + 'TokenTarget'), name=PREFIX + 'TokenFinal')
    before = state(db)
    r = post(c, '/resolve', body)
    assert r.status_code == 400 and r.json['code'] == 'preview_required'
    token = preview(c, body)['token']
    assert post(c, '/resolve', dict(body, preview_token='0' * 64)).status_code == 409
    changed = dict(body, directions=[RETAIL], preview_token=token)
    assert post(c, '/resolve', changed).status_code == 409
    assert state(db) == before


@pytest.mark.parametrize('fail_on', ['task', 'plan', 'audit'])
def test_atomic_rollback_after_partial_merge(env, fail_on):
    c, db, _ = env
    body, _, tids = merge_setup(db)
    token = preview(c, body)['token']
    sql = {'task': "BEFORE UPDATE ON tasks WHEN OLD.id='%s'" % tids[-1],
           'plan': 'BEFORE UPDATE ON pocket_plans',
           'audit': "BEFORE INSERT ON audit_log WHEN NEW.kind='pocket_resolve'"}[fail_on]
    db.exec("CREATE TRIGGER resolve_fail %s BEGIN SELECT RAISE(ABORT, 'injected'); END" % sql)
    before = state(db)
    r = post(c, '/resolve', dict(body, preview_token=token))
    assert r.status_code == 409 and r.json['code'] == 'write_conflict', r.json
    assert state(db) == before
    db.exec('DROP TRIGGER resolve_fail')
    assert post(c, '/resolve', dict(body, preview_token=token)).status_code == 200


def test_replay_after_further_changes_is_conflict(env):
    c, db, _ = env
    body, _, _ = merge_setup(db)
    p, _ = resolve(c, dict(body, idempotency_key='request-key'))
    task(db, 'changed-after', PREFIX + 'Source', 2031)
    before = state(db)
    for extra in ({}, {'idempotency_key': 'request-key'}):
        r = post(c, '/resolve', dict(body, preview_token=p['token'], **extra))
        assert r.status_code == 409, r.json
    assert state(db) == before


def test_idempotency_key_cannot_reuse_for_different_request(env):
    c, db, _ = env
    source = PREFIX + 'Idempotency'
    task(db, 'idem', source)
    body = {'action': 'delete', 'source': source, 'idempotency_key': 'one-key'}
    p, _ = resolve(c, body)
    before = state(db)
    r = post(c, '/resolve', dict(body, action='add', directions=[CORP], preview_token=p['token']))
    assert r.status_code == 409 and r.json['code'] == 'idempotency_conflict'
    assert state(db) == before


def test_unknown_summary_all_tasks_no_writes(env):
    c, db, _ = env
    source = PREFIX + 'Summary'
    task(db, 'summary1', '  ' + source + '  ', 2024, CORP, status='cancelled')
    task(db, 'summary2', source.lower(), 2027, RETAIL, task_kind='other')
    task(db, 'summary3', source, None, '')
    known = PREFIX + 'SummaryKnown'
    pocket(db, known, 2026, CORP, is_active=0)
    task(db, 'summaryknown', known + '_2026')
    task(db, 'summaryblank', '   ')
    before = state(db)
    r = c.get(BASE + '/unknown/summary?year=2001')
    assert r.status_code == 200 and r.json['can_resolve'] is True
    data = r.json
    assert data['count'] == len(data['items']) and data['tasks'] == sum(i['tasks'] for i in data['items'])
    item = next(i for i in data['items'] if i['source'] == source)
    assert item == {'source': source, 'tasks': 3, 'directions': ['corp', 'retail'],
                    'ambiguous_tasks': 1, 'years': [2024, 2027], 'requires_directions': True}
    assert not any(i['source'] in (known + '_2026', '') for i in data['items'])
    assert state(db) == before


def test_data_returns_preserved_plans_with_unchanged_contract(env):
    c, db, _ = env
    name = PREFIX + 'DataPlan'
    pid = pocket(db, name)
    aid = task(db, 'planprogress', name + '_2026')
    plid = plan(db, pid)
    older = pocket(db, PREFIX + 'OlderPlan', 2025)
    cross = plan(db, older, '2025-12-01', '2026-06-01', 5)
    outside = plan(db, older, '2025-01-01', '2025-06-01')
    before = state(db)
    r = c.get(BASE + '/data?year=2026')
    assert r.status_code == 200, r.json
    assert set(r.json) == {'success', 'can_edit', 'pockets', 'plans', 'matrices', 'nodir', 'year',
                          'prev_year', 'prev_pockets', 'all_pockets'}
    plans = {p['id']: p for p in r.json['plans']}
    assert plans[plid]['count'] == 1 and plans[plid]['task_ids'] == [aid] and plans[plid]['left'] == 2
    assert cross in plans and outside not in plans
    assert state(db) == before


def test_real_rows_summary_and_resolve_disposable_only(env):
    c, db, _ = env
    before = state(db)
    assert len(before['tasks']) >= 1
    items = c.get(BASE + '/unknown/summary').json['items']
    assert items == pockets._resolve_unknown(before['tasks'], before['pockets'])
    nonempty = next(t for t in before['tasks'] if pockets._pk_norm(t.get('pocket')))
    source = nonempty['pocket']
    expected = {t['id'] for t in before['tasks'] if pockets._resolve_family(t.get('pocket')) == pockets._resolve_family(source)}
    p, _ = resolve(c, {'action': 'delete', 'source': source})
    assert p['count'] == len(expected)
    for old, new in zip(before['tasks'], state(db)['tasks']):
        assert new == dict(old, pocket='') if old['id'] in expected else new == old


def test_resolve_names_yo_are_distinct():
    from plugins.pockets import _resolve_family
    assert _resolve_family('Все') != _resolve_family('Всё')


def test_manual_pocket_task_save_does_not_create_dictionary(env):
    c, db, _ = env
    tid=task(db,'manual',PREFIX+'old',status='planning')
    # fixture helper returns row id; use selected inserted task as canonical payload
    row=db.query('SELECT * FROM tasks WHERE name=?',(PREFIX+'manual',))
    if not row: row=db.query('SELECT * FROM tasks ORDER BY rowid DESC LIMIT 1')
    row=dict(row[0]); row['pocket']=PREFIX+'manual new';row['pocket_manual']=True
    bank=db.query_one('SELECT id FROM departments ORDER BY id LIMIT 1')['id']
    row['department_ids']=[bank];row['lead_department']=bank;row['curator']='Куратор1'
    r=c.post('/api/tracker/task/save',json=row,headers=HEADERS)
    assert r.status_code==200,r.json
    assert db.query_one('SELECT pocket FROM tasks WHERE id=?',(row['id'],))['pocket']==row['pocket']
    assert not db.query('SELECT id FROM pockets WHERE name=?',(row['pocket'],))
