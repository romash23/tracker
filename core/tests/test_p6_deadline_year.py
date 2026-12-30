
import os, sys, json, shutil, sqlite3, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import pytest
import audit_map_import as amap



def _mk(tmp_path):
    from db import TrackerDB
    db = TrackerDB(str(tmp_path / 't.db'))
    cols = {r['name'] for r in db.query('PRAGMA table_info(tasks)')}
    for c in ('map_status', 'map_plan_end', 'initial_deadline', 'extended_deadline'):
        if c not in cols:
            db.exec("ALTER TABLE tasks ADD COLUMN %s TEXT DEFAULT ''" % c)
    return db


def test_fix_deadline_year(tmp_path):
    db = _mk(tmp_path)
    rows = [('a1', 'active', 'Проверка', '30 ноя', '2027-11-30', ''),   # исправить -> 2026-11-30
            ('a2', 'active', 'Проверка', '21 янв', '2027-01-21', ''),   # ближайшая 2027 — не трогать
            ('a3', 'done', 'Завершено', '16 янв', '2027-01-16', ''),    # закрыта: прошлая -> 2026-01-16
            ('a4', 'active', 'Проверка', '30 ноя', '2027-11-30', '2027-11-30'),  # есть initial_deadline
            ('a5', 'active', 'Проверка', '30.11.2027', '2027-11-30', ''),  # дата с годом
            ('a6', 'active', 'Проверка', '30 ноя', '2027-12-05', '')]   # другой день
    for i, st, ms, pe, dl, ini in rows:
        db.exec("INSERT INTO tasks (id, name, status, map_status, map_plan_end, deadline, initial_deadline, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)", (i, i, st, ms, pe, dl, ini, '2026-12-16 11:00:00'))
    fx = amap.fix_deadline_year(db, today='2026-12-28')
    got = {r['id']: r['deadline'] for r in db.query('SELECT id, deadline FROM tasks')}
    assert fx == {'a1': '2027-11-30', 'a3': '2027-01-16'}
    assert got == {'a1': '2026-11-30', 'a2': '2027-01-21', 'a3': '2026-01-16', 'a4': '2027-11-30',
                   'a5': '2027-11-30', 'a6': '2027-12-05'}
    saved = json.loads(db.get_setting(amap.DEADLINE_YEAR_FIX_KEY))
    assert saved['fixed'] == fx
    db.exec("UPDATE tasks SET deadline='2027-11-30' WHERE id='a1'")
    assert amap.fix_deadline_year(db, today='2026-12-28') == {}  # разово
