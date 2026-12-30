"""Employee import API regression tests; existing env uses only tmp_path SQLite."""
import io

import pytest
from openpyxl import Workbook

import employee_import as ei
from test_responsibles import env as base_env, H

API = '/api/tracker/employees/import'
HEAD = ['ТБ', 'Отдел', 'ФИО', 'Должность']
ROW = ['ББ', 'ОАКБ', 'Новый Н.', 'Аудитор']


@pytest.fixture
def env(base_env):
    return base_env


def xlsx(rows, headers=HEAD, sheet='Лист1'):
    wb = Workbook()
    wb.active.title = sheet
    wb.active.append(headers)
    for row in rows:
        wb.active.append(row)
    # Other sheets must never contribute employees.
    ws = wb.create_sheet('Другой')
    ws.append(HEAD)
    ws.append(['UNKNOWN', 'UNKNOWN', 'Не импортировать', 'x'])
    stream = io.BytesIO()
    wb.save(stream)
    wb.close()
    stream.seek(0)
    return stream


def post(client, rows, **kwargs):
    return client.post(API, data={'file': (xlsx(rows, **kwargs), 'employees.xlsx')}, headers=H)


def snapshot(db):
    return {table: db.query('SELECT * FROM ' + table + ' ORDER BY id')
            for table in ('employees', 'users', 'audit_log')}


def test_headers_extra_directions_aliases_and_repeated_import(env):
    db, adm, _ = env
    headers = [' ignored ', ' должность ', ' фио ', ' отдел ', ' тб ', 'Extra']
    rows = [['x', ' Аудитор  старший ', ' Новый  Н. ', ' оакб ', ' байкальский   банк ', 'x'],
            ['x', 'Аудитор', 'Розница Р.', 'ОАРБ', 'СибБ', 'x']]
    before_users = db.users_list()
    result = post(adm, rows, headers=headers, sheet='лИсТ1')
    assert result.status_code == 200, result.get_json()
    assert result.get_json() == dict(success=True, created=2, updated=0, unchanged=0)
    employees = {e['name']: e for e in db.query('SELECT * FROM employees')}
    assert employees['Новый Н.']['role'] == 'Аудитор старший'
    assert employees['Новый Н.']['department_id'] == 'bb'
    assert (employees['Новый Н.']['dir_corp'], employees['Новый Н.']['dir_retail']) == (1, 0)
    assert (employees['Розница Р.']['dir_corp'], employees['Розница Р.']['dir_retail']) == (0, 1)
    assert db.users_list() == before_users
    before = snapshot(db)
    result = post(adm, rows, headers=headers)
    assert result.get_json() == dict(success=True, created=0, updated=0, unchanged=2)
    assert snapshot(db) == before


def test_update_preserves_all_other_fields_and_relations(env):
    db, adm, _ = env
    db.exec("ALTER TABLE employees ADD COLUMN custom_field TEXT DEFAULT 'keep'")
    db.exec("UPDATE employees SET name=' Сидоров   П. ',color='#abcdef',fired=1,fired_date='2025-01-02',"
            "hired_date='2020-01-01',role='Old',dir_corp=0,dir_retail=1 WHERE id='e1'")
    db.exec("INSERT INTO employee_vacations(employee_id,date_from,date_to,comment) VALUES ('e1','2024-01-01','2024-01-02','keep')")
    db.exec("INSERT INTO team_members(team_id,employee_id) VALUES ('test-team','e1')")
    original = db.query_one("SELECT * FROM employees WHERE id='e1'")
    before_vac = db.query('SELECT * FROM employee_vacations')
    before_team = db.query('SELECT * FROM team_members')
    result = post(adm, [['ББ', 'ОАКБ', 'сидоров п.', 'Новая должность']])
    assert result.get_json() == dict(success=True, created=0, updated=1, unchanged=0)
    updated = db.query_one("SELECT * FROM employees WHERE id='e1'")
    assert updated == dict(original, role='Новая должность', dir_corp=1, dir_retail=0)
    assert db.query('SELECT * FROM employee_vacations') == before_vac
    assert db.query('SELECT * FROM team_members') == before_team
    assert post(adm, [['ББ', 'ОАКБ', 'СИДОРОВ П.', ' новая   ДОЛЖНОСТЬ ']]).get_json()['unchanged'] == 1


@pytest.mark.parametrize('bad,word', [
    (['UNKNOWN', 'ОАКБ', 'Ошибочный', 'Аудитор'], 'ТБ'),
    (['ББ', 'UNKNOWN', 'Ошибочный', 'Аудитор'], 'отдел'),
    (['ББ', 'ОАКБ', '', 'Аудитор'], 'ФИО'),
    (['', 'ОАКБ', 'Ошибочный', 'Аудитор'], 'ТБ'),
    (['ББ', '', 'Ошибочный', 'Аудитор'], 'Отдел'),
    (['ББ', 'ОАКБ', 'Ошибочный', ''], 'Должность'),
])
def test_atomic_line_errors(env, bad, word):
    db, adm, _ = env
    before = snapshot(db)
    result = post(adm, [ROW, bad])
    assert result.status_code == 400
    assert 'Строка 3' in result.get_json()['error'] and word in result.get_json()['error']
    assert snapshot(db) == before


@pytest.mark.parametrize('headers', [HEAD[:-1], HEAD + ['ФИО']])
def test_missing_and_duplicate_headers(env, headers):
    db, adm, _ = env
    before = snapshot(db)
    result = post(adm, [ROW], headers=headers)
    assert result.status_code == 400 and 'Строка 1' in result.get_json()['error']
    assert snapshot(db) == before


def test_only_named_sheet_and_invalid_file(env):
    db, adm, _ = env
    before = snapshot(db)
    assert post(adm, [ROW], sheet='Employees').status_code == 400
    result = adm.post(API, data={'file': (io.BytesIO(b'not xlsx'), 'bad.xlsx')}, headers=H)
    assert result.status_code == 400 and '.xlsx' in result.get_json()['error']
    assert adm.post(API, data={}, headers=H).status_code == 400
    assert post(adm, []).status_code == 400
    assert snapshot(db) == before


def test_identical_duplicates_coalesce_conflicts_reject(env):
    db, adm, _ = env
    assert post(adm, [ROW, ['Байкальский банк', 'оакб', ' новый   н. ', ' аудитор ']]).get_json() == dict(
        success=True, created=1, updated=0, unchanged=0)
    before = snapshot(db)
    for duplicate in [['ББ', 'ОАРБ', 'Новый Н.', 'Аудитор'], ['ББ', 'ОАКБ', 'Новый Н.', 'Другая']]:
        result = post(adm, [ROW, duplicate])
        assert result.status_code == 400 and 'Строка 3' in result.get_json()['error']
        assert 'строки 2' in result.get_json()['error']
        assert snapshot(db) == before


def test_ambiguous_employee_rejects_whole_file(env):
    db, adm, _ = env
    db.exec("INSERT INTO employees(id,name,department_id,created_at) VALUES ('duplicate',' сидоров  п. ','bb','x')")
    before = snapshot(db)
    result = post(adm, [ROW, ['ББ', 'ОАРБ', 'Сидоров П.', 'Аудитор']])
    assert result.status_code == 400 and 'Строка 3: неоднозначный сотрудник' in result.get_json()['error']
    assert snapshot(db) == before


def test_same_name_different_banks_and_custom_department_names(env):
    db, adm, _ = env
    db.upsert_department('custom', ' Специальный  банк ', '#123456')
    db.exec("UPDATE departments SET full_name='Полное название',short_name='СПЕЦ' WHERE id='custom'")
    assert post(adm, [ROW, ['СПЕЦ', 'ОАРБ', ROW[2], ROW[3]]]).get_json()['created'] == 2
    assert post(adm, [[' полное  НАЗВАНИЕ ', 'ОАРБ', ROW[2], ROW[3]]]).get_json()['unchanged'] == 1
    db.upsert_department('bb2', 'Байкальский банк', '#123456')
    before = snapshot(db)
    result = post(adm, [ROW])
    assert result.status_code == 400 and 'неоднозначный ТБ' in result.get_json()['error']
    assert snapshot(db) == before


def test_limits(env, monkeypatch):
    db, adm, _ = env
    before = snapshot(db)
    monkeypatch.setattr(ei, 'MAX_ROWS', 1)
    assert post(adm, [ROW, ROW]).status_code == 400
    monkeypatch.setattr(ei, 'MAX_BYTES', 100)
    assert post(adm, [ROW]).status_code == 400
    assert snapshot(db) == before


def test_audit_failure_rolls_back_updates_and_inserts(env):
    db, adm, _ = env
    db.exec("CREATE TRIGGER fail_import_audit BEFORE INSERT ON audit_log WHEN NEW.entity='employee' "
            "AND NEW.kind='create' BEGIN SELECT RAISE(ABORT,'test audit failure'); END")
    before = snapshot(db)
    result = post(adm, [['ББ', 'ОАРБ', 'Сидоров П.', 'Changed'], ROW])
    assert result.status_code == 500
    assert snapshot(db) == before


@pytest.mark.parametrize('create,edit', [(False, False), (True, False), (False, True), (True, True)])
def test_both_permissions_before_parsing(env, monkeypatch, create, edit):
    db, _, user = env
    uid = db.user_get_by_name('p4_user')['id']
    db.user_permissions_set(uid, {'action.employee.create': create, 'action.employee.edit': edit})
    calls = []
    def parse(raw):
        calls.append(raw)
        raise ei.ImportError(['parsed'])
    monkeypatch.setattr(ei, 'read_rows', parse)
    before = snapshot(db)
    result = user.post(API, data={'file': (io.BytesIO(b'bad'), 'bad.xlsx')}, headers=H)
    assert result.status_code == (400 if create and edit else 403)
    assert bool(calls) == (create and edit)
    assert snapshot(db) == before


def test_login_guest_and_csrf(env, monkeypatch):
    db, adm, user = env
    monkeypatch.setattr(ei, 'read_rows', lambda raw: pytest.fail('unauthorized parsing'))
    assert adm.post(API, data={}).status_code == 400
    with user.session_transaction() as session:
        session.pop('uid')
    assert user.post(API, data={}, headers=H).status_code == 401
    guest_id = db.user_create('import_guest', 'unused', 'guest', 'Guest', '')
    with user.session_transaction() as session:
        session['uid'] = guest_id
    assert user.post(API, data={}, headers=H).status_code == 403


def test_expanded_limit_and_embedded_reader(env, monkeypatch):
    import builtins
    db, adm, _ = env
    before = snapshot(db)
    with monkeypatch.context() as patch:
        patch.setattr(ei, 'MAX_EXPANDED_BYTES', 1)
        result = post(adm, [ROW])
        assert result.status_code == 400 and 'распакованный' in result.get_json()['error']
        assert snapshot(db) == before
    raw = xlsx([ROW]).getvalue()
    original_import = builtins.__import__
    def without_openpyxl(name, *args, **kwargs):
        if name == 'openpyxl':
            raise ModuleNotFoundError('test embedded environment')
        return original_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, '__import__', without_openpyxl)
    assert ei.import_employees(db, raw, db.user_get_by_name('p4_admin'))['created'] == 1
    assert ei.import_employees(db, raw, db.user_get_by_name('p4_admin'))['unchanged'] == 1


def test_latin_o_direction(env):
    db, adm, _ = env
    r = post(adm, [['ББ', 'OАКБ', 'Latin Corp', 'Role'], ['ББ','OАРБ','Latin Retail','Role']])
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['created'] == 2


def test_invalid_coordinate_rejected_before_reader(env):
    import zipfile
    db, adm, _ = env
    raw = xlsx([ROW]).getvalue()
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(out, 'w') as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == 'xl/worksheets/sheet1.xml': data = data.replace(b'r="A1"', b'r="AAAAAA1"')
            dst.writestr(name, data)
    before = snapshot(db)
    r = adm.post(API, data={'file': (io.BytesIO(out.getvalue()), 'bad.xlsx')}, headers=H)
    assert r.status_code == 400
    assert 'координаты' in r.get_json()['error']
    assert snapshot(db) == before
