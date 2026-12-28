"""П.1 бэклога: контрольные тесты связи «Карта проверок» <-> карточка задачи <-> Гант.
Один источник — строка tasks: правка в карточке видна в карте, правка в карте видна в карточке,
Гант читает окончания этапов из тех же полей. Только временные SQLite-базы.
"""
from test_stage_end_sync import env, add, card, post, state, raw, day, KEY  # noqa: F401

FIELDS = '/api/tracker/map/fields/batch'


def gantt_task(c, tid='x'):
    r = c.get('/api/plugins/gantt/data', query_string={'from': day(-20), 'to': day(60)})
    assert r.status_code == 200, r.json
    return next(t for t in r.json['tasks'] if t['id'] == tid)


def gantt_ends(c, tid='x'):
    return [st.get('end') for st in gantt_task(c, tid)['stages']]


def test_card_edit_is_visible_in_map(env):
    c, db = env
    add(db)
    body = card(name='Карточка: новое имя', curator='Куратор из карточки', folder='Комментарий карточки',
                km='12-34567', final_doc_no='Док 5', deadline=day(-5))
    r = post(c, '/api/tracker/task/save', body)
    assert r.status_code == 200, r.json
    t = state(c)
    for k in ('name', 'curator', 'km', 'final_doc_no'):
        assert t[k] == body[k], (k, t[k])
        assert raw(db)[k] == body[k]
    # «Комментарий»: новая запись получает дату (п.1, гибкий комментарий) — карта показывает ту же строку
    assert t['folder'] == raw(db)['folder'] and t['folder'].endswith('Комментарий карточки')


def test_map_edit_is_visible_in_card(env):
    c, db = env
    add(db, curator='Старый', folder='', km='', final_doc_no='')
    before = state(c)
    new = {'name': 'Карта: новое имя', 'curator': 'Куратор из карты', 'folder': 'Комментарий карты',
           'km': '98-76543', 'final_doc_no': 'Док 9'}
    r = post(c, FIELDS, {'items': [{'task_id': 'x', 'fields': new,
                                    'expected': {k: before[k] or '' for k in new}}]})
    assert r.status_code == 200, r.json
    t = state(c)
    row = raw(db)
    for k, v in new.items():
        assert t[k] == row[k], (k, t[k], row[k])
        assert row[k].endswith(v) if k == 'folder' else row[k] == v, (k, row[k])
    # повторное открытие карточки и сохранение без этих полей их не откатывает
    r = post(c, '/api/tracker/task/save', card(name=new['name'], curator=new['curator'], folder=row['folder'],
                                               deadline=day(-5)))
    assert r.status_code == 200, r.json
    row = raw(db)
    assert row['km'] == new['km'] and row['final_doc_no'] == new['final_doc_no']


def test_map_stale_value_after_card_edit_is_409_without_writes(env):
    c, db = env
    add(db, curator='A')
    seen = state(c)
    r = post(c, '/api/tracker/task/save', card(curator='B', deadline=day(-5)))
    assert r.status_code == 200, r.json
    snap = raw(db)
    r = post(c, FIELDS, {'items': [{'task_id': 'x', 'fields': {'curator': 'C', 'name': 'X2'},
                                    'expected': {'curator': seen['curator'], 'name': seen['name']}}]})
    assert r.status_code == 409, r.json
    assert raw(db) == snap


def test_map_plan_end_goes_to_card_and_gantt(env):
    c, db = env
    add(db, map_plan_end=day(5))
    r = post(c, '/api/tracker/map/task', {'id': 'x', 'plan_end': day(15), 'reason': 'Контроль п.1'})
    assert r.status_code == 200, r.json
    t = state(c)
    assert t['map_end'] == day(15) and t['ends'][KEY] == day(15)
    assert raw(db)['stage_%s_end' % KEY] == day(15)
    assert day(15) in gantt_ends(c), gantt_task(c)['stages']
    assert raw(db)['deadline'] == day(-5)  # baseline не двигается


def test_card_stage_end_goes_to_map_and_gantt(env):
    c, db = env
    add(db, map_plan_end=day(5))
    r = post(c, '/api/tracker/task/save', card(deadline=day(-5), stages={KEY: {'start': day(-3), 'end': day(20)}}))
    assert r.status_code == 200, r.json
    t = state(c)
    assert t['map_end'] == day(20) and t['ends'][KEY] == day(20)
    g = gantt_task(c)
    st = next(s for s in g['stages'] if s['key'] == KEY)
    assert st['end'] == day(20) and st['start'] == day(-3)


def test_card_and_map_agree_after_reload(env):
    c, db = env
    add(db, map_plan_end=day(5))
    post(c, '/api/tracker/map/task', {'id': 'x', 'plan_end': day(12), 'reason': 'r'})
    a = state(c)
    db._reset_conn()
    b = state(c)
    for k in ('map_end', 'ends', 'stages', 'name', 'curator', 'deadline'):
        assert a[k] == b[k], k
    assert b['ends'][KEY] in gantt_ends(c)
