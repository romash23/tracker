"""Импорт карты: дата окончания из файла, противоречащая этапам карточки, не роняет загрузку.
Остаётся дата трекера, строка показывается в предпросмотре как расхождение (раньше: HTTP 400 на всю загрузку).
Только временные SQLite-базы."""
from datetime import date, timedelta

import audit_map_import as amap
from test_p12_import_kind import db, row, task, load  # noqa: F401 (фикстура db)

S = 'stage_реализация_возражения_start'
E = 'stage_реализация_возражения_end'


def _prep(db):
    load(db, [row(2, 'АП дата', 'АП', 'Реализация'), row(3, 'АП сосед', 'АП', 'Реализация')])
    t0 = date.today()
    start, end = (t0 - timedelta(days=28)).isoformat(), (t0 + timedelta(days=22)).isoformat()
    db.exec('UPDATE tasks SET "%s"=?, "%s"=?' % (S, E), (start, end))
    return t0, start, end


def test_bad_file_end_keeps_tracker_and_reports_conflict(db):
    t0, start, end = _prep(db)
    bad = row(2, 'АП дата', 'АП', 'Реализация')
    bad['plan_end'] = (t0 - timedelta(days=365)).strftime('%d.%m.%Y')
    good = row(3, 'АП сосед', 'АП', 'Реализация')
    good_end = t0 + timedelta(days=40)
    good['plan_end'] = good_end.strftime('%d.%m.%Y')
    plan = amap.build_plan(db, [bad, good])
    it = next(i for i in plan['items'] if i['row'] == 2)
    assert E not in it['map'] and 'map_plan_end' not in it['map']
    assert [c['field'] for c in it['conflicts']] == ['Окончание этапа «Реализация возражения»']
    assert 'раньше начала этапа' in it['conflicts'][0]['file']
    assert plan['summary']['conflicts'] == 1
    amap.apply_plan(db, plan)          # не ValueError
    assert task(db, 'АП дата')[E] == end
    assert task(db, 'АП сосед')[E] == good_end.isoformat()


def test_apply_error_names_row(db):
    _prep(db)
    plan = amap.build_plan(db, [row(2, 'АП дата', 'АП', 'Реализация')])
    it = plan['items'][0]
    it['action'] = 'update'
    it['map'][E] = '2000-01-01'
    try:
        amap.apply_plan(db, plan)
    except ValueError as e:
        assert str(e).startswith('Строка 2 «АП дата»: ')
    else:
        raise AssertionError('ожидалась ошибка')
