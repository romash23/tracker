import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import io
import sys
from urllib.parse import unquote

import openpyxl
import pytest

from test_map_live_load import db, client, login
from test_map_batch import tasks, bank_ids, mon
import audit_map_import as amap
import map_export
from auth import hash_kody

# П.15: «📤 Экспорт в xlsx» карты — сохранённая в БД версия, без фильтров экрана, все столбцы (включая скрытые,
# свёрнутые и нагрузку ТБ по банкам), дата экспорта в имени файла, только admin/superadmin.
URL = '/api/tracker/map/export.xlsx'


def book(resp):
    return openpyxl.load_workbook(io.BytesIO(resp.data))


def table(wb):
    ws = wb[map_export.SHEET]
    vals = [[c.value for c in r] for r in ws.iter_rows()]
    return vals[0], vals[1:]


def by_name(head, body, name):
    i = head.index('Проверка')
    return next(dict(zip(head, r)) for r in body if r[i] == name)


def open_tasks(db):
    return [t for t in db.load_all()['tasks'] if not amap.map_closed(t)]


def test_admin_export_all_columns_and_saved_values(db, client, tasks):
    db.exec("UPDATE tasks SET km='12-34567', folder='Комментарий администратора', final_doc_no='=SUM(A1)', "
            "map_activity='Доп. активность', audit_type='АП', pocket='ПВР 2026', map_no='7' WHERE id='batch_a'")
    r = client.get(URL)
    assert r.status_code == 200, r.get_data(as_text=True)[:300]
    assert r.mimetype == 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    cd = unquote(r.headers['Content-Disposition'])
    assert 'Карта проверок ' + amap.samara_today().strftime('%d.%m.%Y') + '.xlsx' in cd, cd
    head, body = table(book(r))
    assert head[:len(map_export.COLUMNS)] == [h for h, _ in map_export.COLUMNS]
    banks = amap.map_load(db)['banks']
    assert head[len(map_export.COLUMNS):] == ['Нагрузка ТБ: ' + b['abbr'] for b in banks]
    assert len(body) == len(open_tasks(db))
    a = by_name(head, body, db.query_one("SELECT name FROM tasks WHERE id='batch_a'")['name'])
    assert a['КМ'] == '12-34567' and a['Комментарий'] == 'Комментарий администратора'
    assert a['Активность (из таблицы)'] == 'Доп. активность' and a['Тип'] == 'АП' and a['Карман'] == 'ПВР 2026'
    assert a['Итоговый документ'] == '=SUM(A1)'   # текст, не формула
    assert a['Нагрузка ТБ: ББ'] == 1 and a['Нагрузка ТБ: ПБ'] == 2
    assert a['Статус АП'] == 'Проверка' and a['Дата план. заверш.'] and isinstance(a['До конца этапа, дн.'], int)


def test_no_screen_filters_closed_excluded(db, client, tasks):
    db.exec("UPDATE tasks SET status='done' WHERE id='batch_b'")
    db.exec("UPDATE tasks SET map_status='План', task_type='розничная' WHERE id='batch_a'")
    db.exec("UPDATE tasks SET task_type='корпоративная' WHERE id='map_22'")
    head, body = table(book(client.get(URL)))
    names = {r[head.index('Проверка')] for r in body}
    q = lambda tid: db.query_one('SELECT name FROM tasks WHERE id=?', (tid,))['name']
    assert q('batch_a') in names and q('batch_b') not in names
    dirs = {r[head.index('Напр.')] for r in body}
    assert len(body) == len(open_tasks(db)) and len(body) > 2 and {'К', 'Р'} <= dirs


def test_manual_override_exported(db, client, tasks):
    db.exec('INSERT INTO gantt_task_load_overrides(task_id,bank_id,week,value) VALUES (?,?,?,?)',
            ('batch_a', bank_ids(db)['ББ'], mon(), 1.25))
    head, body = table(book(client.get(URL)))
    a = by_name(head, body, db.query_one("SELECT name FROM tasks WHERE id='batch_a'")['name'])
    assert a['Нагрузка ТБ: ББ'] == 1.25


def test_export_does_not_change_data(db, client, tasks):
    snap = lambda: [db.query('SELECT * FROM ' + t + ' ORDER BY 1') for t in
                    ('tasks', 'task_departments', 'gantt_task_load_overrides')]
    before = snap()
    assert client.get(URL).status_code == 200
    assert snap() == before
    assert db.query_one("SELECT COUNT(*) n FROM audit_log WHERE kind='export' AND entity='audit_map'")['n'] == 1


@pytest.mark.parametrize('role', ['user', 'guest'])
def test_non_admin_forbidden(db, client, tasks, role):
    uid = db.user_create('exp_' + role, hash_kody('x') if role != 'guest' else '', role, 'Test ' + role, '')
    login(client, uid)
    r = client.get(URL)
    assert r.status_code == 403 and r.get_json()['success'] is False
    assert 'Content-Disposition' not in r.headers


def test_superadmin_allowed(db, client, tasks):
    uid = db.user_create('exp_sa', hash_kody('x'), 'superadmin', 'Test sa', '')
    login(client, uid)
    assert client.get(URL).status_code == 200


def test_anonymous_redirect_or_401(db, client):
    with client.session_transaction() as s:
        s.clear()
    r = client.get(URL)
    assert r.status_code in (302, 401, 403)


def test_xlsx_lite_fallback_readable(db, tasks, monkeypatch):
    monkeypatch.setitem(sys.modules, 'openpyxl', None)   # как на машине без openpyxl
    raw, n = map_export.build(db, db.load_all()['tasks'], amap.samara_today(), who='t')
    monkeypatch.delitem(sys.modules, 'openpyxl')
    import importlib
    ox = importlib.import_module('openpyxl')
    wb = ox.load_workbook(io.BytesIO(raw))
    head = [c.value for c in next(wb[map_export.SHEET].iter_rows())]
    assert head[0] == '№' and 'Комментарий' in head and n == len(open_tasks(db))


def test_template_button_admin_only():
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / 'templates/tracker.html').read_text(encoding='utf-8')
    i = html.index('id="mapExportBtn"')
    guard = html.rfind('{% if', 0, i)
    assert "current_user.role in ('admin', 'superadmin')" in html[guard:i]
    assert html.index('id="mapExportBtn"') < html.index('id="mapImportBtn"')
    assert html[i:html.index('id="mapImportBtn"')].count('{% endif %}') == 0
