"""П.59 (хвост): столбец «Напр.» правится в режиме редактирования карты (POST /api/tracker/map/fields/batch).
Значение канонизируется как в карточке; карман проверяется по направлениям КР/РК (оба), смена направления
с неподходящим карманом отклоняется 400 без записи. Только временная SQLite-база."""
import json

import pytest

import app as backend
from auth import hash_kody
from db import TrackerDB

H = {'X-CSRF-Token': 'reg-csrf'}
URL = '/api/tracker/map/fields/batch'


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / 'test.db'
    db = TrackerDB(path)
    uid = db.user_create('p59_admin', hash_kody('test-only'), 'admin', 'Admin', '')
    cfg = tmp_path / 'config.json'
    cfg.write_text(json.dumps({'db_path': str(path), 'secret_key': 'test-only-secret'}))
    monkeypatch.setattr(backend, 'CONFIG_PATH', cfg)
    monkeypatch.setattr(backend, 'TrackerDB', lambda _p: db)
    monkeypatch.setattr(backend, '_read_release_version', lambda: '')
    monkeypatch.setattr(backend, 'load_plugins', lambda *a: [])
    app = backend.create_app(); app.config.update(TESTING=True)
    c = app.test_client()
    with c.session_transaction() as s:
        s['uid'] = uid if isinstance(uid, int) else 1; s['csrf'] = 'reg-csrf'
    for name, d in (('ПК корп', 'корпоративная'), ('ПК розн', 'розничная')):
        db.exec("INSERT INTO pockets(name,direction,year,is_active,created_at,updated_at) VALUES (?,?,2026,1,'x','x')", (name, d))
    for tid, tt, pk in (('t_k', 'корпоративная', 'ПК корп'), ('t_e', '', '')):
        db.exec("INSERT INTO tasks(id,name,status,task_kind,task_type,start_date,deadline,curator,pocket,created_at) "
                "VALUES (?,?,'active','audit',?,'2026-12-01','2099-12-31','Кур',?,'2026-12-17')", (tid, tid + ' n', tt, pk))
    return db, c


def post(c, tid, fields, expected):
    return c.post(URL, json={'items': [{'task_id': tid, 'fields': fields, 'expected': expected}]}, headers=H)


def tt(db, tid):
    r = db.query_one('SELECT task_type, pocket FROM tasks WHERE id=?', (tid,))
    return r['task_type'], r['pocket']


def test_dir_kr_keeps_corp_pocket(env):
    db, c = env
    r = post(c, 't_k', {'task_type': 'КР'}, {'task_type': 'корпоративная'})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert tt(db, 't_k') == ('КР', 'ПК корп')


def test_dir_change_with_foreign_pocket_rejected(env):
    db, c = env
    r = post(c, 't_k', {'task_type': 'розничная'}, {'task_type': 'корпоративная'})
    assert r.status_code == 400 and 'карман' in r.get_json()['error']
    assert tt(db, 't_k') == ('корпоративная', 'ПК корп')


def test_dir_change_with_pocket_cleared_ok(env):
    db, c = env
    r = post(c, 't_k', {'task_type': 'розничная', 'pocket': 'ПК розн'}, {'task_type': 'корпоративная', 'pocket': 'ПК корп'})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert tt(db, 't_k') == ('розничная', 'ПК розн')


def test_dir_alias_and_unknown(env):
    db, c = env
    assert post(c, 't_e', {'task_type': 'рк'}, {'task_type': ''}).status_code == 200
    assert tt(db, 't_e') == ('РК', '')
    r = post(c, 't_e', {'task_type': 'абв'}, {'task_type': 'РК'})
    assert r.status_code == 400 and 'направление' in r.get_json()['error']
    assert tt(db, 't_e') == ('РК', '')


def test_pocket_without_dir_rejected(env):
    db, c = env
    r = post(c, 't_e', {'pocket': 'ПК корп'}, {'pocket': ''})
    assert r.status_code == 400 and 'направление' in r.get_json()['error']
