"""Мелочи Ганта и справочника Карманов (решения Романа 24.12.2026). Только временные SQLite-базы.
- Завершённые проверки в Ганте скрыты (если «Завершено» не запрошено явно), отменённые — по фильтру «Отмена».
- Полоса, начавшаяся раньше окна / идущая после окна, помечается cut_left / cut_right с реальными датами.
"""
from test_p6_map_links import env, add, gantt, day  # noqa: F401


def test_done_hidden_cancelled_shown(env):
    c, db = env
    add(db, 'run', map_plan_end=day(10))
    add(db, 'done_in', status='done', map_status='Завершено', map_plan_end=day(10))
    add(db, 'cancel_in', status='cancelled', map_status='Отмена', map_plan_end=day(10))
    add(db, 'cancel_past', status='cancelled', map_status='Отмена', map_plan_end=day(-40), deadline=day(-40))
    rows = gantt(c, day(0), day(30))
    assert 'run' in rows and rows['run']['closed'] == ''
    assert 'done_in' not in rows
    assert rows['cancel_in']['closed'] == 'cancelled' and rows['cancel_in']['no_date'] is False
    assert 'cancel_past' not in rows                      # даты есть, но вне окна
    r = c.get('/api/plugins/gantt/data?from=%s&to=%s&task_kind=audit&status=done' % (day(0), day(30)))
    assert r.status_code == 200 and 'done_in' in {t['id'] for t in r.json['tasks']}


def test_cut_flags_follow_real_dates(env):
    c, db = env
    add(db, 'early', **{'stage_проверка_нжя_start': day(-20), 'stage_проверка_нжя_end': day(5)})
    add(db, 'long', **{'stage_проверка_нжя_start': day(2), 'stage_проверка_нжя_end': day(90)})
    add(db, 'inside', **{'stage_проверка_нжя_start': day(2), 'stage_проверка_нжя_end': day(9)})
    add(db, 'virtual', map_plan_end=day(10))
    rows = gantt(c, day(0), day(30))
    assert rows['early']['cut_left'] is True and rows['early']['real_start'] == day(-20)
    assert rows['early']['cut_right'] is False
    assert rows['long']['cut_right'] is True and rows['long']['real_end'] == day(90) and rows['long']['cut_left'] is False
    assert rows['inside']['cut_left'] is False and rows['inside']['cut_right'] is False
    assert rows['virtual']['cut_left'] is False             # начала нет — стрелку не рисуем


def test_cancelled_follows_status_filter(env):
    """Решение 24.12 (вечер): отменённые видны только при выбранной «Отмене» (по умолчанию снята), нагрузки не дают.
    Старые коды planning,approved,active — синонимы открытых статусов, «Отмену» не включают."""
    c, db = env
    add(db, 'run', map_plan_end=day(10))
    add(db, 'cancel_nd', status='cancelled', map_status='Отмена')
    add(db, 'cancel_in', status='cancelled', map_status='Отмена', map_plan_end=day(10))
    add(db, 'done_in', status='done', map_status='Завершено', map_plan_end=day(10))
    for q in ('planning,approved,active', 'План,Подготовка,Проверка,Реализация,Оценка'):
        r = c.get('/api/plugins/gantt/data?from=%s&to=%s&status=%s' % (day(0), day(30), q))
        rows = {t['id']: t for t in r.json['tasks']}
        assert set(rows) == {'run'}, (q, set(rows))
    r = c.get('/api/plugins/gantt/data?from=%s&to=%s&status=Проверка,Отмена' % (day(0), day(30)))
    rows = {t['id']: t for t in r.json['tasks']}
    assert 'run' in rows and 'done_in' not in rows
    assert rows['cancel_nd']['closed'] == 'cancelled' and rows['cancel_nd']['no_date'] is True
    assert rows['cancel_in']['closed'] == 'cancelled' and rows['cancel_in']['zero_from'] == '0000-00-00'
