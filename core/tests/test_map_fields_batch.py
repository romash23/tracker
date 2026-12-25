import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import json
import re

import pytest

from test_map_live_load import db, client, login

# П.1 бэклога: правка ячеек «Карты проверок» как в Excel — POST /api/tracker/map/fields/batch.
# Всё или ничего; чужая правка между чтением и записью -> 409; Руководитель/Участники/Тип в карте не правятся.
H = {'X-CSRF-Token': 'reg-csrf'}
URL = '/api/tracker/map/fields/batch'


def _task(db, tid, kind='audit', sub='', ttype='корпоративная', **kw):
    vals = dict(name=tid + ' name', curator='Куратор1', pocket='', folder='', km='', final_doc_no='', start_date='2026-12-01')
    vals.update(kw)
    db.exec('INSERT INTO tasks(id,name,status,task_kind,other_subkind,task_type,start_date,deadline,curator,pocket,folder,km,'
            'final_doc_no,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (tid, vals['name'], 'active', kind, sub, ttype, vals['start_date'], '2099-12-31', vals['curator'], vals['pocket'],
             vals['folder'], vals['km'], vals['final_doc_no'], '2026-12-17'))


def _row(db, tid):
    return db.query_one('SELECT * FROM tasks WHERE id=?', (tid,))


def _pocket(db, ttype='корпоративная', year=2026):
    r = db.query_one('SELECT name FROM pockets WHERE direction=? AND is_active=1 AND year=? ORDER BY name LIMIT 1', (ttype, year))
    if not r:
        pytest.skip('нет открытых карманов в копии БД')
    return r['name']


@pytest.fixture
def two(db, client):
    _task(db, 'fe_a', folder='01.12.2026 — старая строка')
    _task(db, 'fe_b')
    _task(db, 'fe_other', kind='other', sub='other')
    login(client)
    return db


def post(client, items):
    return client.post(URL, json={'items': items}, headers=H)


def test_saves_all_fields_atomically_with_history(two, client):
    db = two
    pk = _pocket(db)
    r = post(client, [
        {'task_id': 'fe_a', 'fields': {'name': 'Новое имя', 'km': '12-34567', 'final_doc_no': ' Док  77 ',
                                       'folder': '01.12.2026 — старая строка\nПервое предложение. Второе предложение.',
                                       'curator': 'Куратор2'},
         'expected': {'name': 'fe_a name', 'km': '', 'final_doc_no': '', 'folder': '01.12.2026 — старая строка',
                      'curator': 'Куратор1'}},
        {'task_id': 'fe_b', 'fields': {'pocket': pk}, 'expected': {'pocket': ''}},
    ])
    assert r.status_code == 200, r.get_json()
    js = r.get_json()
    assert js['ok'] and js['saved'] == 2
    a, b = _row(db, 'fe_a'), _row(db, 'fe_b')
    assert a['name'] == 'Новое имя' and a['km'] == '12-34567' and a['final_doc_no'] == 'Док 77' and a['curator'] == 'Куратор2'
    lines = a['folder'].split('\n')
    assert lines[0] == '01.12.2026 — старая строка'
    assert re.match(r'^\d{2}\.\d{2}\.\d{4} — Первое предложение\. Второе предложение\.$', lines[1])
    assert b['pocket'] == pk
    got = {t['id']: t for t in js['tasks']}
    assert got['fe_a']['folder'] == a['folder'] and got['fe_b']['pocket'] == pk
    logs = db.query("SELECT details FROM audit_log WHERE entity='task' AND entity_id='fe_a' AND kind='update'")
    d = json.loads(logs[-1]['details'])
    assert d['source'] == 'map_inline'
    assert {c['field'] for c in d['changes']} == {'name', 'km', 'final_doc_no', 'folder', 'curator'}


def test_conflict_is_all_or_none(two, client):
    db = two
    db.exec("UPDATE tasks SET name='Чужая правка' WHERE id='fe_b'")
    r = post(client, [
        {'task_id': 'fe_a', 'fields': {'name': 'Не должно записаться'}, 'expected': {'name': 'fe_a name'}},
        {'task_id': 'fe_b', 'fields': {'name': 'Моя правка'}, 'expected': {'name': 'fe_b name'}},
    ])
    assert r.status_code == 409
    assert 'другим пользователем' in r.get_json()['error']
    assert _row(db, 'fe_a')['name'] == 'fe_a name' and _row(db, 'fe_b')['name'] == 'Чужая правка'


@pytest.mark.parametrize('item, msg', [
    ({'task_id': 'fe_a', 'fields': {'km': '1234'}, 'expected': {'km': ''}}, 'XX-XXXXX'),
    ({'task_id': 'fe_a', 'fields': {'name': '   '}, 'expected': {'name': 'fe_a name'}}, 'пустым'),
    ({'task_id': 'fe_a', 'fields': {'curator': ''}, 'expected': {'curator': 'Куратор1'}}, 'куратора'),
    ({'task_id': 'fe_a', 'fields': {'lead_department': 'x'}, 'expected': {'lead_department': ''}}, 'не редактируется'),
    ({'task_id': 'fe_a', 'fields': {'audit_type': 'ЦК'}, 'expected': {'audit_type': ''}}, 'не редактируется'),
    ({'task_id': 'fe_a', 'fields': {'name': 'x'}, 'expected': {}}, 'expected'),
    ({'task_id': 'fe_a', 'fields': {'pocket': 'Нет такого кармана'}, 'expected': {'pocket': ''}}, 'не найден'),
    ({'task_id': 'fe_other', 'fields': {'km': '12-34567'}, 'expected': {'km': ''}}, 'только у аудиторских'),
])
def test_validation_rejects_whole_batch(two, client, item, msg):
    db = two
    ok = {'task_id': 'fe_b', 'fields': {'name': 'Не записывать'}, 'expected': {'name': 'fe_b name'}}
    r = post(client, [ok, item])
    assert r.status_code == 400, r.get_json()
    assert msg in r.get_json()['error']
    assert _row(db, 'fe_b')['name'] == 'fe_b name'


def test_unchanged_pocket_not_in_dictionary_is_kept(two, client):
    db = two
    db.exec("UPDATE tasks SET pocket='Старый карман из файла' WHERE id='fe_a'")
    r = post(client, [{'task_id': 'fe_a', 'fields': {'pocket': 'Старый карман из файла', 'name': 'Имя 2'},
                       'expected': {'pocket': 'Старый карман из файла', 'name': 'fe_a name'}}])
    assert r.status_code == 200, r.get_json()
    assert _row(db, 'fe_a')['pocket'] == 'Старый карман из файла' and _row(db, 'fe_a')['name'] == 'Имя 2'


def test_requires_admin(two, client):
    db = two
    db.exec("INSERT INTO users(id, username, kody_hash, role, display_name, is_active, created_at) "
            "VALUES (9901, 'fe_user', '', 'user', 'fe_user', 1, '2026-12-25')")
    login(client, 9901)
    r = post(client, [{'task_id': 'fe_a', 'fields': {'name': 'x'}, 'expected': {'name': 'fe_a name'}}])
    assert r.status_code == 403
    assert _row(db, 'fe_a')['name'] == 'fe_a name'


def test_bad_payloads(two, client):
    assert client.post(URL, json={}, headers=H).status_code == 400
    assert post(client, []).status_code == 400
    dup = {'task_id': 'fe_a', 'fields': {'name': 'x'}, 'expected': {'name': 'fe_a name'}}
    assert post(client, [dup, dup]).status_code == 400
    assert post(client, [{'task_id': 'nope', 'fields': {'name': 'x'}, 'expected': {'name': ''}}]).status_code == 409
