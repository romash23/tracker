import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import ast
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask, request, jsonify

from test_rating_dates import db, client, task
import audit_map_import as amap
from plugins import rating
from rating_values import normalize_project_value, normalize_project_rows, project_choices, validate_project_choice


@pytest.mark.parametrize('field,value,expected', [
    ('Квартал', '  ЛЕТО\u00a0 2027 ', 'Лето 2027'),
    ('quarter', 'зима 2028', 'Зима 2028'),
    ('Направление', ' р / к ', 'РК'),
    ('Направление', 'к/р', 'КР'),
    ('Направление', 'Корпоративная', 'К'),
    ('Направление', 'РОЗНИЧНАЯ', 'Р'),
    ('Вид проекта', ' АУДИТОРСКИЙ ', 'Аудиторский'),
    ('Тип проекта', 'интеграционный', 'Интеграционный'),
    ('Вид проекта', 'инфраструктурный', 'Инфраструктурный'),
    ('Вид проекта', 'аудиторский/интеграционный', 'Аудиторский/интеграционный'),
    ('Вид проекта', 'rnd', 'RND'),
    ('Карман', 'ИПОТЕЧНОЕ КРЕДИТОВАНИЕ', 'Ипотека'),
    ('Карман', ' страхование фл ', 'Страхование физических лиц'),
    ('Карман', 'спасибо', 'СберСпасибо'),
    ('Карман', '-', 'Вне кармана'),
    ('Инициатива УВА по ТБ?', ' ДА ', 'да'),
    ('Инициатива УВА по ТБ', 'НЕТ', 'нет'),
])
def test_known_aliases(field, value, expected):
    assert normalize_project_value(field, value) == expected
    assert normalize_project_value(field, expected) == expected


@pytest.mark.parametrize('field,value', [
    ('Название проекта', '  rnd  '), ('Карман', 'Ипотека 2027'),
    ('Карман', 'Ипотека К'), ('Вид проекта', 'АП'),
    ('Квартал', 'Q1 2027'), ('Квартал', '  Особый квартал  '),
    ('ББ', 0), ('Карман', None), ('Результаты', 1.5),
])
def test_unknown_values_preserved(field, value):
    assert normalize_project_value(field, value) == value


def test_choices_deduplicate_and_preserve_distinctions(db):
    for value in ['аудиторский', 'АУДИТОРСКИЙ', 'АП']:
        db.exec('INSERT INTO rating_project_cells VALUES (?,4,?)',
                (len(db.query('SELECT * FROM rating_project_cells')), json.dumps(value)))
    task(db, map_project_json=json.dumps({'Карман': 'Ипотека 2027', 'Вид проекта': 'rnd'}))
    choices = project_choices(db)
    assert choices['project_type'].count('Аудиторский') == 1
    assert 'АП' in choices['project_type']
    assert 'Ипотека 2027' in choices['pocket']
    assert 'Ипотека' in choices['pocket']
    assert validate_project_choice('Вид проекта', 'RND', choices) == 'RND'
    with pytest.raises(ValueError):
        validate_project_choice('Вид проекта', 'made up', choices)
    with pytest.raises(ValueError):
        validate_project_choice('Инициатива УВА по ТБ?', 1, choices)


def test_choices_exec_only_transaction(db):
    tx = SimpleNamespace(exec=db.exec)
    assert project_choices(tx) == project_choices(db)


def test_import_read_and_storage(db):
    columns = ['Квартал', 'ББ', 'Вид проекта', 'Карман', 'Инициатива УВА по ТБ?']
    rows = [['ЗИМА 2027', 7, 'rnd', 'спасибо', 'ДА']]
    rating._write_data(db, {'projects': {'columns': columns, 'rows': rows, 'total': 1}})
    expected = [['Зима 2027', 7, 'RND', 'СберСпасибо', 'да']]
    assert rating._tx_projects(db) == (columns, expected)
    data = rating._read_db(db, rating._state(db))
    assert data['projects']['rows'] == expected
    assert 'RND' in data['projects']['choices']['project_type']
    assert normalize_project_rows(columns, rows) == expected


def test_legacy_read_does_not_write(db):
    db.exec('INSERT INTO rating_project_cells VALUES (0,4,?)', (json.dumps('rnd'),))
    before = db.conn.total_changes
    assert rating._tx_projects(db)[1][0][4] == 'RND'
    assert rating._read_db(db, rating._state(db))['projects']['rows'][0][4] == 'RND'
    assert db.conn.total_changes == before
    assert json.loads(db.query_one('SELECT value FROM rating_project_cells')['value']) == 'rnd'


def test_strict_new_and_existing_cells(db):
    changes = rating._apply_projects([], [{'0':'project', '1':'ЗИМА 2027', '4':'rnd', '5':'ДА'}], strict_choices=True)(db)
    rp = next(c['row'] for c in changes if c.get('change') == 'строка добавлена')
    rating._apply_projects([{'row':rp, 'col':4, 'value':'интеграционный'}], strict_choices=True)(db)
    value = db.query_one('SELECT value FROM rating_project_cells WHERE row_pos=? AND col_pos=4', (rp,))['value']
    assert json.loads(value) == 'Интеграционный'
    with pytest.raises(ValueError):
        rating._apply_projects([{'row':rp, 'col':4, 'value':'invalid'}], strict_choices=True)(db)


def test_rating_api_validates_choices(db, client):
    response = client.post('/api/plugins/rating/edit/projects', json={
        'version': rating._state(db)['version'], 'new_rows': [{'0':'new', '4':'invalid'}]})
    assert response.status_code == 400
    assert not db.query('SELECT * FROM rating_project_cells')
    response = client.post('/api/plugins/rating/edit/projects', json={
        'version': rating._state(db)['version'], 'new_rows': [{'0':'new', '4':'rnd'}]})
    assert response.status_code == 200, response.json
    assert rating._tx_projects(db)[1][0][4] == 'RND'


@pytest.fixture
def map_client(db):
    source = Path(amap.__file__).with_name('app.py')
    module = ast.parse(source.read_text())
    endpoint = next(n for n in ast.walk(module) if isinstance(n, ast.FunctionDef) and n.name == 'api_map_task_edit')
    endpoint.decorator_list = []
    namespace = dict(db=db, _amap=amap, request=request, jsonify=jsonify, json=json,
                     current_user=lambda db: {'username':'test'}, _audit=lambda *a, **k: None)
    app = Flask(__name__)
    app.config['PLUGIN_REGISTRY'] = SimpleNamespace(emit=lambda *a, **k: None)
    namespace['app'] = app
    exec(compile(ast.Module(body=[endpoint], type_ignores=[]), str(source), 'exec'), namespace)
    app.add_url_rule('/map', view_func=namespace['api_map_task_edit'], methods=['POST'])
    return app.test_client()


def test_map_endpoint_validates_and_normalizes(db, map_client):
    task(db)
    response = map_client.post('/map', json={'id':'t', 'project':{'Вид проекта':'invalid'}})
    assert response.status_code == 400
    response = map_client.post('/map', json={'id':'t', 'project':{
        'Вид проекта':'rnd', 'Квартал':' ЗИМА 2027 ', 'Инициатива УВА по ТБ?':'ДА'}})
    assert response.status_code == 200, response.json
    saved = json.loads(db.query_one("SELECT map_project_json FROM tasks WHERE id='t'")['map_project_json'])
    assert saved == {'Вид проекта':'RND', 'Квартал':'Зима 2027', 'Инициатива УВА по ТБ?':'да'}


def test_map_options_and_rows(db):
    task(db, status='done', map_status='Завершено', map_points_json='{"ББ":3}',
         map_project_json=json.dumps({'Квартал':'ЗИМА 2027', '№ и дата исх.':'1',
                                      'Вид проекта':'rnd', 'Инициатива УВА по ТБ?':'ДА'}))
    fields = {f['name']:f for f in amap.project_fields(db)}
    assert 'RND' in fields['Вид проекта']['options']
    row = amap.rating_rows(db)['t']
    assert row['eligible']
    assert row['values']['Вид проекта'] == 'RND'
    assert row['values']['Инициатива УВА по ТБ?'] == 'да'


def test_points_do_not_depend_on_project_type_casing():
    columns = ['Квартал', 'Вид проекта', 'ББ']
    for value in ['rnd', 'RND', 'Аудиторский', 'АУДИТОРСКИЙ']:
        points, error = rating._points(columns, [['ЗИМА 2027', value, 5]], ['ББ'])
        assert not error
        assert points[rating._norm('Зима 2027')]['banks']['ББ'] == 5
        assert rating._norm(value) == rating._norm(value.upper())


def test_capacity_and_missing_expert_coefficient(db):
    db.exec("INSERT INTO departments(id,name) VALUES ('bb','ББ')")
    db.exec("UPDATE departments SET headcount_retail=1.5,headcount_corp=2.5,expert_coef_retail=0.8,expert_coef_corp=1.2 WHERE name='ББ'")
    rows = rating._map_load(db, as_of='2026-12-14')['rows']
    assert next(r for r in rows if r['bank']=='ББ')['capacity'] == pytest.approx(4.2)
    assert next(r for r in rows if r['bank']=='ВВБ')['capacity'] is None
    db.exec("UPDATE departments SET expert_coef_corp=NULL WHERE name='ББ'")
    assert next(r for r in rating._map_load(db)['rows'] if r['bank']=='ББ')['capacity'] is None


def test_future_staff_not_used(db):
    from datetime import date
    assert rating._staff_quarter(db, date(2000,1,1)) == ''


def test_calc_load_and_capacity_direction_filter(db, client):
    import audit_map_import as amap
    from plugins import rating
    db.exec("INSERT OR REPLACE INTO departments (id, name, headcount_corp, expert_coef_corp, headcount_retail, expert_coef_retail) VALUES (1, 'ББ', 10, 0.5, 20, 0.25)")
    dep = db.query("SELECT * FROM departments WHERE id=1")[0]
    abbr = amap.tb_banks.dep_abbr(dep)

    # Проверяем capacity для all, corp, retail
    load_all = rating._map_load(db, as_of="2026-11-25", direction="all")
    load_corp = rating._map_load(db, as_of="2026-11-25", direction="corp")
    load_retail = rating._map_load(db, as_of="2026-11-25", direction="retail")

    # all = 10*0.5 + 20*0.25 = 5 + 5 = 10.0
    # corp = 10*0.5 = 5.0
    # retail = 20*0.25 = 5.0
    assert load_all['capacity'][abbr] == 10.0
    assert load_corp['capacity'][abbr] == 5.0
    assert load_retail['capacity'][abbr] == 5.0

    # Проверяем эндпоинт API
    resp = client.get('/api/plugins/rating/data?as_of=2026-11-25&direction=corp')
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['load']['direction'] == 'corp'
    assert data['load']['capacity'][abbr] == 5.0
