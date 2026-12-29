"""П.4: «Ответственные» вместо «Куратор ЦА». tasks.curator — строка «Иванов И., Петрова С.»; справочник ЦА (ca_staff)
+ сотрудники ТБ; имя из Excel вне справочника сохраняется с ⚠ и разбирается «Добавить» / «Объединить».
Только временные SQLite-базы."""
import json

import pytest

import app as backend
import audit_map_import as amap
import responsibles as rs
from auth import hash_kody
from db import TrackerDB

H = {'X-CSRF-Token': 'p4-csrf'}
API = '/api/tracker/responsibles'
BATCH = '/api/tracker/map/fields/batch'


def _task(db, tid, cur, name=None):
    db.exec("INSERT INTO tasks(id,name,status,task_kind,task_type,start_date,deadline,curator,pocket,created_at) "
            "VALUES (?,?,'active','audit','',?,?,?,'',?)", (tid, name or tid, '2026-12-01', '2099-12-31', cur, '2026-12-17'))


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / 'p4.db'
    db = TrackerDB(path)
    uid = db.user_create('p4_admin', hash_kody('test-only'), 'admin', 'Admin', '')
    uid2 = db.user_create('p4_user', hash_kody('test-only'), 'user', 'User', '')
    db.upsert_department('bb', 'ББ', '#123456')
    db.exec("INSERT INTO employees(id,name,department_id,created_at) VALUES ('e1','Сидоров П.','bb','x')")
    db.exec("INSERT INTO employees(id,name,department_id,fired,created_at) VALUES ('e2','Уволен У.','bb',1,'x')")
    # задачи до первого запуска: справочник ЦА заполняется их именами (кроме заглушек и сотрудников ТБ)
    _task(db, 't1', 'Константинова Е. / Богуш И.')
    _task(db, 't2', 'Куратор1')
    _task(db, 't3', 'Сидоров П.')
    _task(db, 't4', 'нет')
    cfg = tmp_path / 'config.json'
    cfg.write_text(json.dumps({'db_path': str(path), 'secret_key': 'test-only-secret'}))
    monkeypatch.setattr(backend, 'CONFIG_PATH', cfg)
    monkeypatch.setattr(backend, 'TrackerDB', lambda _p: db)
    monkeypatch.setattr(backend, '_read_release_version', lambda: '')
    monkeypatch.setattr(backend, 'load_plugins', lambda *a: [])
    app = backend.create_app(); app.config.update(TESTING=True)
    amap.ensure_columns(db)

    def client(u):
        c = app.test_client()
        with c.session_transaction() as s:
            s['uid'] = u if isinstance(u, int) else 1; s['csrf'] = 'p4-csrf'
        return c
    yield db, client(uid), client(uid2 if isinstance(uid2, int) else 2)
    db._reset_conn()


def cur(db, tid):
    return db.query_one('SELECT curator FROM tasks WHERE id=?', (tid,))['curator']


def test_normalize_and_split():
    assert rs.normalize('Константинова Е. / Богуш И.') == 'Константинова Е., Богуш И.'
    assert rs.normalize('Петрова С.,Исакова К.; петрова с.') == 'Петрова С., Исакова К.'
    assert rs.normalize(' нет ') == 'нет' and rs.normalize('') == ''
    assert rs.normalize('нет, Иванов И.') == 'Иванов И.'
    assert rs.same('А А., Б Б.', 'б б. / а а.') and not rs.same('А А.', 'нет')
    with pytest.raises(ValueError):
        rs.normalize(', '.join('Сотрудник%03d' % i for i in range(40)))


def test_seed_from_tasks_skips_placeholders_and_tb(env):
    db, adm, _ = env
    names = [r['name'] for r in db.query('SELECT name FROM ca_staff ORDER BY name')]
    assert names == ['Богуш И.', 'Константинова Е.']
    d = adm.get(API).get_json()
    assert d['ok'] and d['can_edit']
    assert [e['name'] for e in d['tb']] == ['Сидоров П.']           # уволенный не предлагается
    assert {e['name']: e['tasks'] for e in d['ca']} == {'Богуш И.': 1, 'Константинова Е.': 1}
    assert [u['name'] for u in d['unknown']] == ['Куратор1']
    assert rs.ensure(db) == 0                                          # повторный запуск не досеивает


def test_check_save_rules(env):
    db, _, _ = env
    assert rs.check_save(db, 'Богуш И. / Сидоров П.') == 'Богуш И., Сидоров П.'
    assert rs.check_save(db, 'нет') == 'нет'
    with pytest.raises(ValueError, match='Укажите'):
        rs.check_save(db, '')
    with pytest.raises(ValueError, match='нет в справочнике'):
        rs.check_save(db, 'Новый Н.')
    # имя вне справочника, уже бывшее у задачи (⚠ из Excel), сохранить можно
    assert rs.check_save(db, 'Куратор1, Богуш И.', 'Куратор1') == 'Куратор1, Богуш И.'


def test_map_batch_curator(env):
    db, adm, _ = env
    r = adm.post(BATCH, json={'items': [{'task_id': 't1', 'fields': {'curator': 'Сидоров П.,Богуш И.'},
                                          'expected': {'curator': 'Константинова Е. / Богуш И.'}}]}, headers=H)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert cur(db, 't1') == 'Сидоров П., Богуш И.'
    r = adm.post(BATCH, json={'items': [{'task_id': 't1', 'fields': {'curator': 'Чужой Ч.'},
                                          'expected': {'curator': 'Сидоров П., Богуш И.'}}]}, headers=H)
    assert r.status_code == 400 and 'нет в справочнике' in r.get_json()['error']
    assert cur(db, 't1') == 'Сидоров П., Богуш И.'


def test_resolve_add_and_merge(env):
    db, adm, _ = env
    _task(db, 't5', 'Петрова С., Исакова К.')
    _task(db, 't6', 'Исакова К.')
    unk = {u['name']: len(u['tasks']) for u in adm.get(API).get_json()['unknown']}
    assert unk == {'Исакова К.': 2, 'Куратор1': 1, 'Петрова С.': 1}
    r = adm.post(API, json={'action': 'resolve_add', 'source': 'Петрова С.'}, headers=H)
    assert r.status_code == 200 and r.get_json()['result']['name'] == 'Петрова С.'
    r = adm.post(API, json={'action': 'merge', 'source': 'Исакова К.', 'target': 'Богуш И.'}, headers=H)
    d = r.get_json()
    assert r.status_code == 200 and d['result']['tasks'] == 2
    assert cur(db, 't5') == 'Петрова С., Богуш И.' and cur(db, 't6') == 'Богуш И.'
    assert [u['name'] for u in d['unknown']] == ['Куратор1']
    hist = db.query("SELECT * FROM audit_log WHERE entity_id='t6'") if db.query_one(
        "SELECT name FROM sqlite_master WHERE name='audit_log'") else [1]
    assert hist                                                       # изменение задачи попало в историю
    r = adm.post(API, json={'action': 'merge', 'source': 'Куратор1', 'target': 'Нет Такого'}, headers=H)
    assert r.status_code == 400


def test_rename_delete_add(env):
    db, adm, _ = env
    ca = {e['name']: e['id'] for e in adm.get(API).get_json()['ca']}
    r = adm.post(API, json={'action': 'rename', 'id': ca['Богуш И.'], 'name': 'Богуш Ирина'}, headers=H)
    assert r.status_code == 200 and r.get_json()['result']['tasks'] == 1
    assert cur(db, 't1') == 'Константинова Е., Богуш Ирина'
    r = adm.post(API, json={'action': 'delete', 'id': ca['Богуш И.']}, headers=H)
    assert r.status_code == 400 and 'удалить нельзя' in r.get_json()['error']
    r = adm.post(API, json={'action': 'add', 'name': 'богуш ирина'}, headers=H)
    assert r.status_code == 400 and 'уже есть' in r.get_json()['error']
    r = adm.post(API, json={'action': 'add', 'name': 'Сидоров П.'}, headers=H)
    assert r.status_code == 400 and 'ТБ' in r.get_json()['error']
    r = adm.post(API, json={'action': 'add', 'name': 'Новый Н.'}, headers=H)
    assert r.status_code == 200
    nid = {e['name']: e['id'] for e in r.get_json()['ca']}['Новый Н.']
    assert adm.post(API, json={'action': 'delete', 'id': nid}, headers=H).status_code == 200


def test_user_cannot_edit_and_sees_no_task_list(env):
    db, _, usr = env
    r = usr.post(API, json={'action': 'add', 'name': 'X X.'}, headers=H)
    assert r.status_code == 403
    d = usr.get(API).get_json()
    assert d['can_edit'] is False and all(u['tasks'] == [] for u in d['unknown'])


def test_import_unknown_kept_with_warning(env):
    db, adm, _ = env
    rows = [{'row': 2, 'no': '1', 'direction': 'Р', 'activity': 'АП', 'pocket': '', 'responsible': 'Петрова С., Исакова К.',
             'name': 'АП импорт', 'status': 'План', 'lead': '', 'participants': '', 'plan_end': '', 'scores': {}},
            {'row': 3, 'no': '2', 'direction': 'Р', 'activity': 'АП', 'pocket': '', 'responsible': 'Константинова Е. / Богуш И.',
             'name': 'АП импорт 2', 'status': 'План', 'lead': '', 'participants': '', 'plan_end': '', 'scores': {}}]
    plan = amap.build_plan(db, rows)
    amap.apply_plan(db, plan)
    got = {r['name']: r['curator'] for r in db.query("SELECT name, curator FROM tasks WHERE name LIKE 'АП импорт%'")}
    assert got == {'АП импорт': 'Петрова С., Исакова К.', 'АП импорт 2': 'Константинова Е., Богуш И.'}
    unk = [u['name'] for u in adm.get(API).get_json()['unknown']]
    assert 'Петрова С.' in unk and 'Исакова К.' in unk and 'Богуш И.' not in unk


def test_ca_staff_in_dicts_tab(env):
    """Сотрудники ЦА во вкладке «Справочники»: должность, счётчик задач в /api/tracker/state, правка должности
    без переименования не трогает задачи; в state.employees (банки, нагрузка) сотрудники ЦА не попадают."""
    db, adm, usr = env
    r = adm.post(API, json={'action': 'add', 'name': 'Руков Р.', 'role': '  Начальник   управления '}, headers=H)
    assert r.status_code == 200
    ca = {e['name']: e for e in r.get_json()['ca']}
    assert ca['Руков Р.']['role'] == 'Начальник управления' and ca['Руков Р.']['tasks'] == 0
    st = adm.get('/api/tracker/state').get_json()
    by = {e['name']: e for e in st['ca_staff']}
    assert by['Богуш И.']['tasks'] == 1 and by['Руков Р.']['role'] == 'Начальник управления'
    assert 'Руков Р.' not in {e['name'] for e in st['employees']}
    assert usr.get('/api/tracker/state').get_json()['ca_staff']               # список виден всем (только имена/должности)
    before = cur(db, 't1')
    r = adm.post(API, json={'action': 'rename', 'id': by['Богуш И.']['id'], 'name': 'Богуш И.', 'role': 'Эксперт'}, headers=H)
    assert r.status_code == 200 and r.get_json()['result']['tasks'] == 0
    assert cur(db, 't1') == before
    assert {e['name']: e['role'] for e in adm.get(API).get_json()['ca']}['Богуш И.'] == 'Эксперт'
    r = adm.post(API, json={'action': 'rename', 'id': by['Руков Р.']['id'], 'name': 'Руков Р.'}, headers=H)
    assert r.status_code == 200                                              # без role — должность не стирается
    assert {e['name']: e['role'] for e in adm.get(API).get_json()['ca']}['Руков Р.'] == 'Начальник управления'


def test_ca_staff_role_column_migrated(tmp_path):
    db = TrackerDB(tmp_path / 'old.db')
    db.exec('CREATE TABLE ca_staff (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, '
            'name_key TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL)')
    db.exec("INSERT INTO ca_staff(name,name_key,created_at) VALUES ('Старый С.','старый с.','x')")
    rs.ensure(db)
    rs.ensure(db)
    assert rs.ca_staff(db) == [{'id': 1, 'name': 'Старый С.', 'role': '', 'tasks': 0}]
