"""П.12: импорт листа «Карта проверок» различает АП и «Прочее».
Только временные SQLite-базы; БД приложения не открывается.
- «Тип активности» -> вид и подвид новой задачи; у существующей вид не меняется, расхождение — конфликт.
- Статусы АП из файла у «Прочее» -> «В работе»; План/Оценка/Завершено/Отмена как есть.
- Числа в столбцах банков у «Прочее» = нагрузка в неделю; общая — самое частое число.
"""
import json
import sys
from datetime import date
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import app as backend
import audit_map_import as amap
from auth import hash_kody
from db import TrackerDB

TODAY = date(2026, 12, 16)


@pytest.fixture
def db(tmp_path, monkeypatch):
    d = TrackerDB(tmp_path / 'p12.db')
    d.user_create('p12_admin', hash_kody('test-only'), 'admin', 'Admin', '')
    for did, name in (('bb', 'ББ'), ('mb', 'МБ'), ('pb', 'ПБ')):
        d.upsert_department(did, name, '#123456')
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'db_path': d.path, 'secret_key': 'p12-test-secret'}))
    monkeypatch.setattr(backend, 'CONFIG_PATH', config)
    monkeypatch.setattr(backend, 'TrackerDB', lambda path: d)
    monkeypatch.setattr(backend, '_read_release_version', lambda: '')
    monkeypatch.setattr(backend, 'load_plugins', lambda *a: [])
    monkeypatch.setattr(amap, 'samara_today', lambda: TODAY)
    backend.create_app()
    amap.ensure_columns(d)
    yield d
    d._reset_conn()


def row(n, name, activity, status='Проверка', scores=None, lead='ББ', participants='МБ', pocket='Карман'):
    return {'row': n, 'no': str(n), 'direction': 'Р', 'activity': activity, 'pocket': pocket,
            'responsible': 'Иванов', 'name': name, 'status': status, 'lead': lead,
            'participants': participants, 'plan_end': '25.12.2026', 'scores': scores or {}}


def task(db, name):
    return db.query_one('SELECT * FROM tasks WHERE name=?', (name,))


def deps(db, tid):
    return sorted(r['department_id'] for r in db.query('SELECT department_id FROM task_departments WHERE task_id=?', (tid,)))


def load(db, rows):
    plan = amap.build_plan(db, rows)
    amap.apply_plan(db, plan)
    return plan


def test_activity_kind_mapping():
    assert amap.activity_kind('АП') == ('audit', '')
    assert amap.activity_kind(' аудиторская  проверка ') == ('audit', '')
    assert amap.activity_kind('Доп. активность в рамках кармана') == ('other', 'audit_extra')
    assert amap.activity_kind('ЦК') == ('other', 'ck')
    assert amap.activity_kind('Обучение') == ('other', 'other')
    assert amap.activity_kind('') == (None, '')


@pytest.mark.parametrize('src,want', [('План', 'План'), ('Подготовка', 'В работе'), ('Проверка', 'В работе'),
                                      ('Реализация', 'В работе'), ('В работе', 'В работе'), ('Оценка', 'Оценка'),
                                      ('оценка ТБ', 'Оценка'), ('завершено', 'Завершено'), ('отмена', 'Отмена'), ('', '')])
def test_other_map_status(src, want):
    assert amap.other_map_status(src) == want


def test_create_other_and_audit(db):
    plan = load(db, [row(2, 'АП один', 'АП'),
                     row(3, 'Доп один', 'Доп. активность в рамках кармана', 'Проверка',
                         {'ББ': 2, 'МБ': 2, 'ПБ': 3}, participants='МБ, ПБ'),
                     row(4, 'ЦК один', 'ЦК', 'План'),
                     row(5, 'Иное один', 'Обучение', 'Реализация', {'ББ': 1.5})])
    assert plan['summary']['create'] == 4
    ap = task(db, 'АП один')
    assert (ap['task_kind'], ap['audit_type'], ap['map_status'], ap['lead_department']) == ('audit', 'АП', 'Проверка', 'bb')
    ex = task(db, 'Доп один')
    assert (ex['task_kind'], ex['other_subkind'], ex['audit_type']) == ('other', 'audit_extra', 'Доп. активность в рамках кармана')
    assert (ex['map_status'], ex['status'], ex['lead_department'], ex['parent_task_id'] or '') == ('В работе', 'active', '', '')
    assert ex['load_coef'] == 2 and json.loads(ex['bank_loads_json']) == {'pb': 3}
    assert deps(db, ex['id']) == ['bb', 'mb', 'pb']
    assert not any(ex.get(k) for k in ex if k.startswith('stage_') and k.endswith('_end'))
    ck = task(db, 'ЦК один')
    assert (ck['other_subkind'], ck['map_status'], ck['status'], ck['load_coef'], ck['bank_loads_json'] or '') == \
        ('ck', 'План', 'planning', 0, '')
    ot = task(db, 'Иное один')
    assert (ot['other_subkind'], ot['audit_type'], ot['map_status'], ot['load_coef']) == ('other', 'Прочее', 'В работе', 1.5)
    # статусы «Прочее» не попадают в список статусов АП
    assert 'В работе' not in json.loads(db.get_setting(amap.STATUSES_KEY) or '[]')


def test_ap_status_from_file_unchanged(db):
    load(db, [row(2, 'АП два', 'АП', 'Реализация')])
    t = task(db, 'АП два')
    assert (t['map_status'], t['status']) == ('Реализация', 'active')


def _other(db, tid, name, **kw):
    f = dict(id=tid, name=name, status='active', task_kind='other', other_subkind='', map_status='',
             audit_type='', load_coef=1.0, pocket='Карман', task_type='розничная',
             created_at='2026-12-01 10:00:00')
    f.update(kw)
    db.exec('INSERT INTO tasks (%s) VALUES (%s)' % (','.join(f), ','.join('?' * len(f))), list(f.values()))
    db.exec('INSERT INTO task_departments (task_id, department_id, share) VALUES (?,?,100)', (tid, 'bb'))


def test_update_existing_other(db):
    _other(db, 'o1', 'Доп существ')
    _other(db, 'o2', 'ЦК существ', other_subkind='ck', map_status='Оценка', status='active')
    _other(db, 'o3', 'Тип не тот')
    db.exec(amap.OVR_DDL)
    db.exec("INSERT INTO gantt_task_load_overrides (task_id, bank_id, week, value) VALUES ('o1','bb','2026-12-14',5)")
    plan = load(db, [row(2, 'Доп существ', 'Доп. активность в рамках кармана', 'Подготовка', {'ББ': 2.5}),
                     row(3, 'ЦК существ', 'Доп. активность в рамках кармана', ''),
                     row(4, 'Тип не тот', 'АП', 'Проверка')])
    t1 = task(db, 'Доп существ')
    assert (t1['task_kind'], t1['other_subkind'], t1['audit_type']) == ('other', 'audit_extra', 'Доп. активность в рамках кармана')
    assert (t1['map_status'], t1['status'], t1['load_coef'], t1['lead_department'] or '') == ('В работе', 'active', 2.5, '')
    assert not db.query("SELECT 1 FROM gantt_task_load_overrides WHERE task_id='o1'")
    t2 = task(db, 'ЦК существ')
    assert (t2['other_subkind'], t2['map_status'], t2['audit_type'] or '') == ('ck', 'Оценка', '')   # подвид и статус не тронуты
    t3 = task(db, 'Тип не тот')
    assert (t3['task_kind'], t3['map_status'], t3['audit_type'] or '', t3['lead_department'] or '') == ('other', 'В работе', '', '')
    conf = {it['name']: it['conflicts'] for it in plan['items']}
    assert {'field': 'task_kind', 'tracker': 'Прочее', 'file': 'АП'} in conf['Тип не тот']
    assert not any(c['field'] == 'task_kind' for c in conf['Доп существ'])


def test_existing_audit_with_other_activity_stays_audit(db):
    db.exec("INSERT INTO tasks (id, name, status, task_kind, pocket, task_type, created_at) VALUES ('a1','АП в трекере','active','audit','Карман','розничная','2026-12-01 10:00:00')")
    plan = load(db, [row(2, 'АП в трекере', 'ЦК', 'Проверка')])
    t = task(db, 'АП в трекере')
    assert (t['task_kind'], t['map_status']) == ('audit', 'Проверка')
    assert {'field': 'task_kind', 'tracker': 'АП', 'file': 'Прочее'} in plan['items'][0]['conflicts']


def test_other_load_mode_and_foreign_bank_warning(db):
    plan = load(db, [row(2, 'Нагр', 'ЦК', 'В работе', {'ББ': 1, 'МБ': 4, 'ПБ': 1}, participants='МБ')])
    t = task(db, 'Нагр')
    assert t['load_coef'] == 1 and json.loads(t['bank_loads_json']) == {'mb': 4}
    assert any('ПБ' in w and 'не участник' in w for w in plan['warnings'])
    # повторная загрузка того же файла ничего не меняет
    again = amap.build_plan(db, [row(2, 'Нагр', 'ЦК', 'В работе', {'ББ': 1, 'МБ': 4, 'ПБ': 1}, participants='МБ')])
    assert again['summary']['same'] == 1
