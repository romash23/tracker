"""Фильтр статусов Ганта по «Статусу АП» (решение Романа 24.12.2026). Только временные SQLite-базы.
- Значения фильтра — статусы карты: План, Подготовка, Проверка, Реализация, Оценка, Отмена; «Завершено» нет.
- Статус задачи — как в карте: этап плана на сегодня, иначе «Статус АП» из карты, иначе «План».
- Без параметра status — все, кроме «Завершено» (как раньше: отменённые видны).
"""
from test_p6_map_links import env, add, gantt, day  # noqa: F401

DEF = 'План,Подготовка,Проверка,Реализация,Оценка'


def rows(c, status):
    q = '/api/plugins/gantt/data?from=%s&to=%s' % (day(0), day(60)) + ('&status=' + status if status is not None else '')
    r = c.get(q)
    assert r.status_code == 200
    return {t['id']: t for t in r.json['tasks']}


def seed(db):
    add(db, 'plan_nostage', map_status='', map_plan_end=day(10))                      # нет этапа и статуса -> План
    add(db, 'plan_future', **{'stage_подготовка_start': day(5), 'stage_подготовка_end': day(9)})   # этап не начался
    add(db, 'prep', **{'stage_подготовка_start': day(-2), 'stage_подготовка_end': day(9)})
    add(db, 'check', **{'stage_проверка_нжя_start': day(-2), 'stage_проверка_нжя_end': day(9)})
    add(db, 'real_map', map_status='Реализация', map_plan_end=day(10))                # без дат этапов -> из карты
    add(db, 'eval', **{'stage_оценка_тб_start': day(-2), 'stage_оценка_тб_end': day(9)})
    add(db, 'cancel', status='cancelled', map_status='отмена', map_plan_end=day(10))
    add(db, 'done', status='done', map_status='Завершено', map_plan_end=day(10))


def test_ap_status_like_map(env):
    c, db = env
    seed(db)
    r = rows(c, 'План,Подготовка,Проверка,Реализация,Оценка,Отмена')
    got = {k: v['ap_status'] for k, v in r.items()}
    assert got == {'plan_nostage': 'План', 'plan_future': 'План', 'prep': 'Подготовка', 'check': 'Проверка',
                   'real_map': 'Реализация', 'eval': 'Оценка', 'cancel': 'Отмена'}, got


def test_default_ui_selection_hides_cancel_and_done(env):
    c, db = env
    seed(db)
    assert set(rows(c, DEF)) == {'plan_nostage', 'plan_future', 'prep', 'check', 'real_map', 'eval'}


def test_single_status_and_cancel(env):
    c, db = env
    seed(db)
    assert set(rows(c, 'Проверка')) == {'check'}
    assert set(rows(c, 'Подготовка,Оценка')) == {'prep', 'eval'}
    r = rows(c, 'Отмена')
    assert set(r) == {'cancel'} and r['cancel']['zero_from'] == '0000-00-00'


def test_no_param_all_but_done(env):
    c, db = env
    seed(db)
    assert set(rows(c, None)) == {'plan_nostage', 'plan_future', 'prep', 'check', 'real_map', 'eval', 'cancel'}
    assert 'done' in rows(c, 'done') and 'done' in rows(c, 'Завершено')
