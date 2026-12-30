"""Direction filter of «Рейтинг и загрузка ТБ» (v1.21): К = 100 % corporate, Р = 100 % retail,
empty / «-» / «К/Р» / anything else = 50 % in each direction; such a row is a whole project in both."""
import copy
import pytest
from test_rating_dates import db, task
from plugins import rating
import audit_map_import as amap

ADMIN = {'id': 'owner', 'username': 'owner', 'role': 'admin'}
SUPER = {'id': 'head', 'username': 'head', 'role': 'superadmin'}


@pytest.mark.parametrize('value,corp,retail', [
    ('К', 1.0, 0.0), ('к', 1.0, 0.0), (' К ', 1.0, 0.0), ('корпоративная', 1.0, 0.0),
    ('Р', 0.0, 1.0), ('р', 0.0, 1.0), ('Розничная', 0.0, 1.0),
    ('К/Р', .5, .5), ('к/р', .5, .5), ('Р К', .5, .5), ('К Р', .5, .5), ('-', .5, .5), ('', .5, .5),
    (None, .5, .5), ('КР', .5, .5), ('непонятно', .5, .5), (5, .5, .5)])
def test_dir_share_rules(value, corp, retail):
    assert rating._dir_share(value, 'corp') == corp
    assert rating._dir_share(value, 'retail') == retail
    assert rating._dir_share(value, 'all') == 1.0
    assert rating._dir_share(value, 'nonsense') == 1.0


COLS = ['Квартал', 'Направление', 'ББ', 'МБ']
ROWS = [['Осень 2026', 'К', 4, 2], ['Осень 2026', 'Р', 2, 6], ['Осень 2026', 'К/Р', 2, 2],
        ['Осень 2026', '-', 1, 0], ['Осень 2026', None, 1, 1], ['Зима 2027', 'К', 3, '-']]


def test_points_weights_and_whole_project_count():
    every, _ = rating._points(COLS, ROWS, ['ББ', 'МБ'])
    corp, _ = rating._points(COLS, ROWS, ['ББ', 'МБ'], 'corp')
    retail, _ = rating._points(COLS, ROWS, ['ББ', 'МБ'], 'retail')
    assert every['осень 2026'] == {'name': 'Осень 2026', 'projects': 5, 'banks': {'ББ': 10.0, 'МБ': 11.0}}
    # К + К/Р + «-» + пусто: ambiguous rows are whole projects of both directions, their points are halved
    assert corp['осень 2026'] == {'name': 'Осень 2026', 'projects': 4, 'banks': {'ББ': 6.0, 'МБ': 3.5}}
    assert retail['осень 2026'] == {'name': 'Осень 2026', 'projects': 4, 'banks': {'ББ': 4.0, 'МБ': 7.5}}
    # a quarter with rows of the other direction only is still a quarter with projects: 0, not the file value
    assert retail['зима 2027'] == {'name': 'Зима 2027', 'projects': 0, 'banks': {'ББ': 0.0, 'МБ': 0.0}}
    assert corp['зима 2027']['banks'] == {'ББ': 3.0, 'МБ': 0.0}


def test_points_without_direction_column_split_half():
    cols = ['Квартал', 'ББ']
    corp, _ = rating._points(cols, [['Осень 2026', 4]], ['ББ'], 'corp')
    assert corp['осень 2026'] == {'name': 'Осень 2026', 'projects': 1, 'banks': {'ББ': 2.0}}


def view_data():
    quarters = ['Зима 2027', 'Осень 2026', 'Лето 2023']
    staff = {'Зима 2027': {'ББ': 10, 'МБ': 5}, 'Осень 2026': {'ББ': 10, 'МБ': 20}, 'Лето 2023': {'ББ': 1, 'МБ': 1}}
    every, _ = rating._points(COLS, ROWS, ['ББ', 'МБ'])
    rows = []
    for pos, b in enumerate(['ББ', 'МБ']):
        values = []
        for q in quarters:
            co = rating._coef(staff[q])
            pq = every.get(rating._norm(q))
            values.append(pq['banks'][b] * co[b] if pq else {'ББ': 9.0, 'МБ': None}[b])
        rows.append({'pos': pos, 'bank': b, 'values': values})
    return {'quarters': quarters, 'staff': staff, 'banks': ['ББ', 'МБ'], 'rows': rows,
            'points': every, 'projects': {'columns': COLS, 'rows': ROWS}}


def test_direction_view_sums_to_total_and_keeps_cache():
    data = view_data()
    snapshot = copy.deepcopy(data)
    corp, retail = rating._direction_view(data, 'corp'), rating._direction_view(data, 'retail')
    assert data == snapshot  # cached _load data are never mutated
    assert corp['rows'] is data['rows'] and corp['points'] is data['points']  # общие данные не подменяются
    assert corp['direction'] == 'corp' and retail['direction'] == 'retail'
    for i, r in enumerate(data['rows']):
        for qi, total in enumerate(r['values']):
            c, rt = corp['dir_rows'][i]['values'][qi], retail['dir_rows'][i]['values'][qi]
            if total is None:
                assert c is None and rt is None
            else:
                assert c + rt == pytest.approx(total)
    co = rating._coef(data['staff']['Осень 2026'])
    assert corp['dir_rows'][0]['values'][1] == pytest.approx(6.0 * co['ББ'])
    assert retail['dir_rows'][1]['values'][1] == pytest.approx(7.5 * co['МБ'])
    assert retail['dir_rows'][0]['values'][0] == 0.0  # Зима 2027: only «К» rows
    assert corp['dir_rows'][0]['values'][2] == retail['dir_rows'][0]['values'][2] == 4.5  # file quarter: 50 %


@pytest.mark.parametrize('direction', ['all', '', 'xyz', None])
def test_direction_view_identity_without_filter(direction):
    data = view_data()
    assert rating._direction_view(data, direction) is data


def test_published_view_by_direction(db):
    db.exec("INSERT INTO rating_project_columns(pos,name) VALUES (6,'Направление')")
    db.conn.commit()
    rows = [{'0': 'P%d' % i, '1': 'Осень 2026', '2': i + 1, '6': d} for i, d in enumerate(['К', 'Р', 'к/р', '-', ''])]
    rating._apply_projects([], rows, actor=ADMIN)(db)
    db.conn.commit()
    ids = [r['id'] for r in db.query("SELECT id FROM rating_approvals WHERE status='pending' ORDER BY id")]
    body = {'version': str(rating._state(db)['version']), 'ids': ids[:4], 'decision': 'approve', 'reason': ''}
    rating._decide_project_approvals(db, SUPER, body)
    rating._CACHE.update(key=None, data=None)
    admin = rating._read_db(db, rating._state(db))
    guest = rating._guest_view(db, admin)
    assert len(guest['projects']['rows']) == 4  # the 5th record is still pending and stays private
    qi = guest['quarters'].index('Осень 2026')
    co = rating._coef({'ББ': 2})['ББ']
    for data, corp_points in ((admin, 1 + 1.5 + 2 + 2.5), (guest, 1 + 1.5 + 2)):
        corp, retail = rating._direction_view(data, 'corp'), rating._direction_view(data, 'retail')
        total = data['rows'][0]['values'][qi]
        assert corp['dir_rows'][0]['values'][qi] == pytest.approx(corp_points * co)
        assert corp['dir_rows'][0]['values'][qi] + retail['dir_rows'][0]['values'][qi] == pytest.approx(total)


@pytest.mark.parametrize('task_type,corp,retail', [('корпоративная', 2, 0), ('розничная', 0, 2), ('КР', 1, 1), ('РК', 1, 1), ('', 0, 0), (None, 0, 0)])
def test_map_load_direction_whole_task(db, task_type, corp, retail):
    """p59: КР/РК — по 1/2 в К и Р; пустое направление (руководитель ЦА) нагрузки не даёт."""
    task(db, task_type=task_type)
    assert amap.calc_load(db, '2027-01-04')['total'].get('ББ', 0) == pytest.approx(corp + retail)
    assert amap.calc_load(db, '2027-01-04', direction='corp')['total'].get('ББ', 0) == pytest.approx(corp)
    assert amap.calc_load(db, '2027-01-04', direction='retail')['total'].get('ББ', 0) == pytest.approx(retail)
