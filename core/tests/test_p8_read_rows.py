"""П.15 (24.12.2026): импорт листа «Карта проверок» — read_rows.
Банки в шапке идут дважды (баллы слева, «Нагрузка» справа): берутся баллы из левой таблицы.
Обобщённый префикс «дата» не перехватывает «Дату планируемого завершения», если левее стоит другая дата."""
import io
import openpyxl
import audit_map_import as amap


def _xlsx(head, *rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Карта проверок'
    ws.append(['Карта проверок ТБ'])
    ws.append(head)
    for r in rows:
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_left_scores_win_over_right_load_table():
    head = ['№', 'Наименование АП', 'Статус АП', 'ББ', 'ПБ', 'Нагрузка', 'ББ', 'ПБ']
    rows, warns = amap.read_rows(_xlsx(head, ['1', 'АП один', 'Проверка', 3.65, 0.1, None, 3.65, 0.1],
                                       ['2', 'АП два', 'Подготовка', 2, None, None, 1.4, 9]))
    assert rows[0]['scores'] == {'ББ': 3.65, 'ПБ': 0.1}
    assert rows[1]['scores'] == {'ББ': 2}          # правая «Нагрузка» (ПБ 9) не попадает в баллы
    assert rows[0]['row'] == 3 and not warns


def test_plan_end_prefers_specific_header_over_other_date():
    head = ['№', 'Наименование АП', 'Дата начала', 'Дата планируемого завершения', 'ББ']
    rows, _ = amap.read_rows(_xlsx(head, ['1', 'АП', '01.12.2026', '31.12.2026', 1]))
    assert rows[0]['plan_end'] == '31.12.2026'


def test_plan_end_generic_date_header_still_read():
    head = ['№', 'Наименование АП', 'Дата', 'ББ']
    rows, _ = amap.read_rows(_xlsx(head, ['1', 'АП', '31.12.2026', 1]))
    assert rows[0]['plan_end'] == '31.12.2026'


def test_lead_and_responsible_not_swapped():
    head = ['Наименование АП', 'Отв. ТБ', 'Ответственный (куратор ЦА)', 'Участники', 'ББ']
    rows, _ = amap.read_rows(_xlsx(head, ['АП', 'ББ', 'Богуш И.', 'ББ, ПБ', 1]))
    assert rows[0]['lead'] == 'ББ' and rows[0]['responsible'] == 'Богуш И.' and rows[0]['participants'] == 'ББ, ПБ'
