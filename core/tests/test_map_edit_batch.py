import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import json

import pytest

from test_map_live_load import db, client, login
from test_map_batch import tasks, mon, bank_ids, ovr

# П.14: одно «Сохранить» режима «Редактировать» карты — правки ячеек (fields, как /map/fields/batch)
# и нагрузка ТБ текущего этапа (loads, как /map/scores/batch) в ОДНОЙ транзакции: всё или ничего.
URL = '/api/tracker/map/edit/batch'
H = {'X-CSRF-Token': 'reg-csrf'}


def post(client, fields=None, loads=None, **extra):
    body = dict(extra)
    if fields is not None:
        body['fields'] = fields
    if loads is not None:
        body['loads'] = loads
    return client.post(URL, json=body, headers=H)


def km(db, tid):
    return (db.query_one('SELECT km FROM tasks WHERE id=?', (tid,)) or {}).get('km') or ''


def fld(tid='batch_a', value='12-34567', expected=None, db=None):
    return {'task_id': tid, 'fields': {'km': value}, 'expected': {'km': km(db, tid) if expected is None else expected}}


def ld(tid='batch_a', scores=None, expected=None):
    return {'task_id': tid, 'scores': {'ББ': 4} if scores is None else scores,
            'expected_scores': {'ББ': 1, 'ПБ': 2} if expected is None else expected}


def test_fields_and_loads_saved_together(db, client, tasks, monkeypatch):
    calls = []
    reg = client.application.config['PLUGIN_REGISTRY']
    orig = reg.emit
    monkeypatch.setattr(reg, 'emit', lambda ev, **kw: (calls.append(ev), orig(ev, **kw))[1])
    r = post(client, [fld(db=db)], [ld()])
    assert r.status_code == 200, r.get_json()
    js = r.get_json()
    assert js['ok'] and js['saved'] == 1
    assert km(db, 'batch_a') == '12-34567'
    assert ovr(db, 'batch_a')[(bank_ids(db)['ББ'], mon())] == 4.0
    assert {t['id'] for t in js['load_tasks']} == {'batch_a'} and js['load']['banks']
    assert calls.count('on_map_change') == 1
    kinds = {r['kind'] for r in db.query("SELECT kind FROM audit_log WHERE entity='task' AND entity_id='batch_a'")}
    assert {'update', 'load_override'} <= kinds


def test_fields_only_and_loads_only(db, client, tasks):
    assert post(client, [fld(db=db)]).status_code == 200
    assert km(db, 'batch_a') == '12-34567' and not ovr(db, 'batch_a')
    r = post(client, loads=[ld('batch_b', {'ПБ': 1.5}, {'ПБ': 3})])
    assert r.status_code == 200, r.get_json()
    assert ovr(db, 'batch_b')[(bank_ids(db)['ПБ'], mon())] == 1.5


def test_load_conflict_rolls_back_fields(db, client, tasks):
    r = post(client, [fld(db=db)], [ld(expected={'ББ': 9})])
    assert r.status_code == 409, r.get_json()
    assert km(db, 'batch_a') == '' and not ovr(db, 'batch_a')


def test_field_conflict_rolls_back_loads(db, client, tasks):
    db.exec("UPDATE tasks SET km='99-99999' WHERE id='batch_a'")
    r = post(client, [fld(expected='')], [ld()])
    assert r.status_code == 409, r.get_json()
    assert km(db, 'batch_a') == '99-99999' and not ovr(db, 'batch_a')


def test_bad_field_value_rolls_back_loads(db, client, tasks):
    r = post(client, [fld(value='1234', db=db)], [ld()])
    assert r.status_code == 400 and 'XX-XXXXX' in r.get_json()['error']
    assert not ovr(db, 'batch_a')


def test_bad_load_rolls_back_fields(db, client, tasks):
    r = post(client, [fld(db=db)], [ld(scores={'НЕТ_ТАКОГО': 1}, expected={'ББ': 1, 'ПБ': 2})])
    assert r.status_code == 400, r.get_json()
    assert km(db, 'batch_a') == '' and not ovr(db, 'batch_a')


def test_fields_require_admin(db, client, tasks):
    db.exec("INSERT INTO users(id, username, kody_hash, role, display_name, is_active, created_at) "
            "VALUES (9902, 'ed_user', '', 'user', 'ed_user', 1, '2026-12-25')")
    login(client, 9902)
    r = post(client, [fld(db=db)], [ld()])
    assert r.status_code in (403,), r.get_json()
    assert km(db, 'batch_a') == '' and not ovr(db, 'batch_a')


@pytest.mark.parametrize('body', [{}, {'fields': [], 'loads': []}, {'fields': {}, 'loads': []}, {'loads': 'x'}])
def test_bad_payloads(db, client, tasks, body):
    assert client.post(URL, json=body, headers=H).status_code == 400
    assert client.post(URL, data='[1]', content_type='application/json', headers=H).status_code == 400
