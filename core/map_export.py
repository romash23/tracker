"""П.15: «Экспорт в xlsx» карты проверок.

Файл строится только из сохранённого в БД: несохранённые правки браузера сюда не попадают, фильтры, поиск,
сортировка и видимость столбцов экрана не учитываются. Состав строк — как у карты без фильтров: все незакрытые
проверки и задачи (done/cancelled и «Статус АП» Завершено/Отмена уходят в «Завершённые», как на экране).
Столбцы — все столбцы карты (KP_COLS в core.js), включая скрытые и свёрнутые: Комментарий, активность из таблицы
(подстрока столбца «Тип») и нагрузка ТБ текущей недели по каждому банку (столбцы «▥ Банки»).
"""
import io
import re
from datetime import date

import audit_map_import as amap
import tb_banks

_BAD = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f]')
SHEET = 'Карта проверок'
COLUMNS = [  # (заголовок, ширина)
    ('№', 6), ('Проверка', 48), ('Напр.', 8), ('Карман', 22), ('Тип', 10), ('Активность (из таблицы)', 24),
    ('Куратор ЦА', 18), ('Статус АП', 14), ('Дата план. заверш.', 13), ('До конца этапа, дн.', 11),
    ('Руководитель', 12), ('Участники', 22), ('Комментарий', 60), ('КМ', 11), ('Итоговый документ', 20),
]


def _s(v):
    return _BAD.sub('', str(v if v is not None else '')).strip()


def _num_key(v):
    try:
        return (0, float(str(v).replace(',', '.')), '')
    except (TypeError, ValueError):
        return (1, 0.0, _s(v).lower()) if _s(v) else (2, 0.0, '')


def _fmt_day(iso):
    m = re.match(r'^(\d{4})-(\d{2})-(\d{2})$', str(iso or ''))
    return '%s.%s.%s' % (m.group(3), m.group(2), m.group(1)) if m else ''


def rows(db, tasks, today, status_labels=None):
    """tasks — задачи как в /api/tracker/state (load_all: department_ids и т. д.). -> (banks, list[list])."""
    status_labels = status_labels or {}
    deps = {d['id']: d for d in db.query('SELECT * FROM departments ORDER BY id')}
    abbr = lambda did: tb_banks.dep_abbr(deps[did]) if did in deps else _s(did)
    load = amap.map_load(db, today)
    banks = load.get('banks') or []
    ld_tasks = load.get('tasks') or {}
    today_s = today.isoformat()
    out = []
    for t in tasks:
        if amap.map_closed(t):
            continue
        tt = t.get('task_type') or ''
        end = amap.map_end(t, today_s) or ''
        days = None
        if re.match(r'^\d{4}-\d{2}-\d{2}$', end):
            y, m, d = map(int, end.split('-'))
            days = (date(y, m, d) - today).days
        ms = _s(t.get('map_status'))
        st = ms or (status_labels.get(t.get('status') or 'active', t.get('status') or '') + ' (без статуса АП)')
        lead = t.get('lead_department') or ''
        parts = [d for d in (t.get('department_ids') or []) if d != lead]
        cur = _s(t.get('curator'))
        act = _s(t.get('map_activity'))
        row = [
            _s(t.get('map_no')), _s(t.get('name')),
            'К' if tt == 'корпоративная' else ('Р' if tt == 'розничная' else ''),
            _s(t.get('pocket')), _s(t.get('audit_type')), act if act != _s(t.get('audit_type')) else '',
            cur if cur and cur != 'нет' else '', st, _fmt_day(end), days,
            abbr(lead) if lead else _s(t.get('map_lead_tb')),
            ', '.join(abbr(d) for d in parts) if parts else _s(t.get('map_participants')),
            _s(t.get('folder')), _s(t.get('km')), _s(t.get('final_doc_no')),
        ]
        lt = (ld_tasks.get(t['id']) or {}).get('banks') or {}
        for b in banks:
            x = lt.get(b['id'])
            row.append(round(float(x['load']), 2) if x else None)
        out.append((_num_key(t.get('map_no')), _s(t.get('name')).lower(), row))
    out.sort(key=lambda r: (r[0], r[1]))
    return banks, [r[2] for r in out], load.get('week') or ''


def build(db, tasks, today, who='', status_labels=None):
    """-> bytes xlsx. openpyxl, если есть; иначе встроенный xlsx_lite (как в других выгрузках трекера)."""
    try:
        import openpyxl
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        from openpyxl.utils import get_column_letter
    except ImportError:
        import xlsx_lite as openpyxl
        from xlsx_lite import Font, PatternFill, Alignment, Border, Side, get_column_letter
    banks, data, week = rows(db, tasks, today, status_labels)
    heads = [h for h, _w in COLUMNS] + ['Нагрузка ТБ: ' + (b.get('abbr') or b['id']) for b in banks]
    widths = [w for _h, w in COLUMNS] + [9] * len(banks)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = SHEET
    thin = Side(style='thin', color='BFC5CC')
    grid = Border(left=thin, right=thin, top=thin, bottom=thin)
    hfont, hfill = Font(bold=True), PatternFill('solid', fgColor='E8F1EA')
    halign = Alignment(horizontal='center', vertical='center', wrap_text=True)
    walign = Alignment(vertical='top', wrap_text=True)
    for c, h in enumerate(heads, 1):
        cell = ws.cell(row=1, column=c, value=h)
        cell.font, cell.fill, cell.alignment, cell.border = hfont, hfill, halign, grid
        ws.column_dimensions[get_column_letter(c)].width = widths[c - 1]
    ws.row_dimensions[1].height = 32
    for r, vals in enumerate(data, 2):
        for c, v in enumerate(vals, 1):
            cell = ws.cell(row=r, column=c, value=(None if v == '' else v))
            if isinstance(v, str) and v[:1] == '=' and hasattr(cell, 'data_type'):
                cell.data_type = 's'   # текст из карты, не формула
            cell.alignment, cell.border = walign, grid
    ws.freeze_panes = 'C2'
    last = get_column_letter(len(heads))
    ws.auto_filter.ref = 'A1:%s%d' % (last, max(len(data) + 1, 1))
    info = wb.create_sheet('Сведения')
    meta = [('Выгрузка', 'Карта проверок — сохранённая в БД версия'),
            ('Дата экспорта', today.strftime('%d.%m.%Y')),
            ('Выгрузил', who or ''),
            ('Строк', len(data)),
            ('Фильтры экрана', 'не учитываются; все столбцы, включая скрытые и свёрнутые'),
            ('Несохранённые правки', 'не попадают в файл'),
            ('Нагрузка ТБ', 'нагрузка текущей недели%s по каждому банку (как столбцы «Банки» карты)'
             % (' с ' + _fmt_day(week) if week else '')),
            ('Состав', 'незакрытые проверки и задачи карты; завершённые и отменённые — на вкладке «Завершённые»')]
    for r, (k, v) in enumerate(meta, 1):
        info.cell(row=r, column=1, value=k).font = Font(bold=True)
        info.cell(row=r, column=2, value=v)
    info.column_dimensions['A'].width = 24
    info.column_dimensions['B'].width = 90
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), len(data)


def filename(today):
    return 'Карта проверок %s.xlsx' % today.strftime('%d.%m.%Y')
