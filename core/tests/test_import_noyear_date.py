"""Дата планируемого завершения, показанная в Excel без года (формат «d-mmm», «dd.mm»).
Excel хранит в такой ячейке год ввода (2026), пользователь его не видит и не задавал. Раньше read_rows отдавал
«10.01.2026» и год считался явным; теперь такая ячейка читается как «10 янв», и год выбирает guess_day
(ближайшая дата, у закрытых — последняя не позже сегодня), как для текста «10 янв»."""
import io
import sys
from datetime import datetime

import openpyxl
import pytest

import audit_map_import as amap
import xlsx_lite


def _book():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Карта проверок'
    ws.append(['№', 'Наименование АП', 'Статус АП', 'Дата планируемого завершения', 'ББ'])
    ws.append([1, 'Без года d-mmm', 'Проверка', datetime(2026, 1, 10), 1])
    ws.append([2, 'Без года dd.mm', 'Реализация', datetime(2026, 2, 3), 1])
    ws.append([3, 'С годом', 'Проверка', datetime(2026, 1, 12), 1])
    ws.append([4, 'Закрыта без года', 'Завершено', datetime(2026, 1, 14), 1])
    ws.append([5, 'Текст', 'Проверка', '16 янв', 1])
    ws['D2'].number_format = 'd-mmm'
    ws['D3'].number_format = 'dd\\.mm'
    ws['D4'].number_format = 'dd\\.mm\\.yyyy'
    ws['D5'].number_format = 'd-mmm'
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _ends(rows):
    return {r['name']: r['plan_end'] for r in rows}


WANT = {'Без года d-mmm': '10 янв', 'Без года dd.mm': '3 фев', 'С годом': '12.01.2026',
        'Закрыта без года': '14 янв', 'Текст': '16 янв'}


def test_noyear_date_cells_read_as_day_month():
    assert _ends(amap.read_rows(_book())[0]) == WANT


def test_same_without_openpyxl(monkeypatch):
    raw = _book()
    monkeypatch.setitem(sys.modules, 'openpyxl', None)
    assert _ends(amap.read_rows(raw)[0]) == WANT


def test_year_chosen_by_nearest_date():
    rows = {r['name']: r for r in amap.read_rows(_book())[0]}
    today = '2026-12-29'
    def end(name):
        r = rows[name]
        task = {'map_status': r['status'], 'map_plan_end': r['plan_end']}
        return amap.parse_day(r['plan_end']) or amap.guess_day(r['plan_end'], today, past=amap.map_closed(task))
    assert end('Без года d-mmm') == '2027-01-10'
    assert end('Без года dd.mm') == '2027-02-03'
    assert end('С годом') == '2026-01-12'          # год показан в ячейке — явный
    assert end('Закрыта без года') == '2026-01-14'  # закрытая: последняя дата не позже сегодня


@pytest.mark.parametrize('code,has', [('d-mmm', False), ('dd\\.mm', False), ('[$-419]d mmm', False),
                                      ('dd.mm.yyyy', True), ('d-mmm-yy', True), ('"год "yyyy', True),
                                      ('"y" dd.mm', False)])
def test_code_has_year(code, has):
    assert xlsx_lite._code_has_year(code) is has
