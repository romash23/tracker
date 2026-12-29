"""Импорт карты без openpyxl (embedded Python на Windows): встроенный читатель xlsx_lite.load_workbook.
Без него read_rows падал ModuleNotFoundError и окно «Загрузка карты проверок» получало HTML 500.
Читатель сверяется с openpyxl на одном и том же файле: значения и типы ячеек совпадают."""
import io
import sys
from datetime import date, datetime

import openpyxl
import pytest

import audit_map_import as amap
import xlsx_lite


def _book():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Карта проверок'
    ws.append(['Карта проверок ТБ'])
    ws.append([])                                   # пустая строка внутри листа
    ws.append(['№', 'Наименование АП', 'Тип активности', 'Статус АП', 'Отв. ТБ', 'Участники',
               'Дата планируемого завершения', 'ББ', 'ПБ', 'Нагрузка', 'ББ', 'ПБ'])
    ws.append([1, 'АП «один» & <два>', 'АП', 'Проверка', 'ББ', 'ББ, ПБ', datetime(2026, 12, 31), 3.65, 0.1, None, 9, 9])
    ws.append([2, 'Доп', 'Доп. активность в рамках кармана', 'План', None, 'ПБ', '16 янв', None, 2, None, None, 1])
    ws.append([3, 'Дата-время', 'ЦК', 'Оценка', 'ПБ', 'ПБ', date(2027, 1, 15), True, 1e-07, None, None, None])
    ws.cell(row=8, column=12, value='хвост через строку')
    ws['G6'].number_format = 'dd.mm.yyyy'
    wb.create_sheet('Другой')['B3'] = 'x'
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _trim(rows):
    out = []
    for r in rows:
        r = list(r)
        while r and r[-1] is None:
            r.pop()
        out.append(r)
    while out and not out[-1]:
        out.pop()
    return out


def test_reader_matches_openpyxl_cell_by_cell():
    raw = _book()
    a = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    b = xlsx_lite.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    assert b.sheetnames == a.sheetnames
    for sn in a.sheetnames:
        ra = _trim(a[sn].iter_rows(values_only=True))
        rb = _trim(b[sn].iter_rows(values_only=True))
        assert rb == ra
        assert [[type(v) for v in r] for r in rb] == [[type(v) for v in r] for r in ra]
    b.close()


def test_read_rows_without_openpyxl(monkeypatch):
    raw = _book()
    want = amap.read_rows(raw)
    monkeypatch.setitem(sys.modules, 'openpyxl', None)      # import openpyxl -> ImportError
    with pytest.raises(ImportError):
        import openpyxl as _x  # noqa: F401
    got = amap.read_rows(raw)
    assert got == want
    rows = got[0]
    assert [r['name'] for r in rows] == ['АП «один» & <два>', 'Доп', 'Дата-время']
    assert rows[0]['scores'] == {'ББ': 3.65, 'ПБ': 0.1}


def test_bad_file_without_openpyxl_is_value_error(monkeypatch):
    monkeypatch.setitem(sys.modules, 'openpyxl', None)
    with pytest.raises(ValueError):
        amap.read_rows(b'not a zip')
