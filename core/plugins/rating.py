# -*- coding: utf-8 -*-
"""plugins/rating.py — вкладка «🏆 Рейтинг»: баллы банков из Excel-таблицы.

Источник — лист «Рейтинг QlikSense» XLSX-файла. Первая строка: A1 — «Банк»,
дальше названия кварталов («Осень 2026» …); ниже — банк и баллы по кварталам.
График «Количество текущих проектов ТБ» — лист «Вовлечённость и загрузка ТБ.ПР»:
читается только таблица с левым верхним углом H15 (заголовок «ТБ»), другие таблицы
листа игнорируются; проекты = «Нагрузка в качестве руководителя» + «… участника».
Повторные строки одного ТБ выводятся все, каждая отдельным столбиком. Лист необязателен —
без него рейтинг работает, а второй график показывает причину.
«Таблица текущих проектов» — лист «Данные для расчета QlikSense» целиком:
первая непустая строка — заголовки, все столбцы и строки переносятся как есть
(даты -> «дд.мм.гггг»), кроме столбцов «Номер» и «Дата обновления». Лист тоже
необязателен. Сортировка, фильтры, порядок/скрытие столбцов и масштаб — на клиенте.
Данные хранятся в БД трекера: администратор загружает XLSX, файл разбирается и в одной
транзакции заменяет данные в таблицах rating_*; сам файл попадает в архив rating_uploads
(последние KEEP_UPLOADS, активная загрузка не удаляется), номер версии в rating_state растёт.
Любую загрузку из архива можно снова сделать активной. Все серверы, работающие с одной БД,
видят одни данные. Автоопроса нет: данные запрашиваются при первом открытии вкладки,
при перезагрузке страницы и по кнопке «Обновить» (/data?refresh=1 — мимо кеша).
При первом запуске, если данных в БД нет, файл по старой настройке rating.xlsx_path
(или по умолчанию) импортируется один раз. Разметка вкладки — в tracker.html.
Администратор правит данные в интерфейсе: числа обоих графиков (окна с карандашом) и любые
ячейки таблицы проектов (режим редактирования). Правка проверяет номер версии, на которой
она основана (409, если данные уже изменились), и увеличивает его. Следующая загрузка XLSX
заменяет правки загруженных элементов.
v1.9: рейтинг считается в трекере. Итог квартала для ТБ = сумма баллов ТБ в «Таблице текущих
проектов» за квартал × штатный коэффициент 1/EXP(численность ТБ / максимум численности по ТБ
за квартал). Численность хранится по кварталам (rating_staff, лист «Штат»). В окне правки рейтинга
можно добавить/удалить квартал, изменить численность и итоговые баллы, кнопка «Пересчитать по
формуле» заполняет итоги по формуле. При загрузке XLSX администратор выбирает, какие элементы
(листы) заменить. Выгрузка — одна кнопка: выбранные элементы одной книгой в раскладке исходного файла
(/export?parts=scores,load,projects,staff).
v1.10: рейтинг вручную не правится. Итоги кварталов, за которые есть проекты в «Таблице текущих проектов»,
пересчитываются сервером в той же транзакции при любом изменении таблицы проектов, численности или
загрузке файла (_recalc). Кварталы без проектов сохраняют значения из файла (новый квартал — пусто).
v1.11: в режиме редактирования «Таблицы текущих проектов» можно добавлять строки («+ Строка»).
Новые строки сохраняются вместе с правками ячеек одним запросом; рейтинг пересчитывается по формуле.
Квартал вида «Зима 2027», которого ещё нет в рейтинге, добавляется в рейтинг сам (численность — с
соседнего квартала); квартал другого вида в рейтинг не попадает, сервер возвращает предупреждение.
v1.12: квартал, добавленный из таблицы проектов, встаёт на своё место с учётом порядка рейтинга
(новые кварталы левее, как в листе Excel); раньше он попадал в конец (правее самого раннего) и
не показывался на ползунке кварталов.
v1.13: «Таблица текущих проектов» показывается от последней строки к первой (если не выбрана сортировка).
В режиме редактирования сохранённую строку можно пометить на удаление (✕, вернуть — ↺); удаление — при
«Сохранить» (с подтверждением), вместе с правками и новыми строками, рейтинг пересчитывается; квартал,
у которого удалены все проекты, получает 0. Поля правки без рамок и без подсказок кварталов, растут по высоте
под текст. На графике рейтинга банки с 0 баллов не показываются («Итог за год» — с 0 во всех кварталах).
v1.14: график рейтинга не меняет размеров, когда часть банков скрыта: колонка подписей по ширине
всех банков, пустые строки добивают высоту, место под легенду кварталов зарезервировано — ось X
и ползунок кварталов остаются на месте.
v1.15: окно правки рейтинга (карандаш) открывается на квартале, выбранном на графике, и показывает
только его: численность и рейтинг ТБ в две строки, банки по горизонтали. Кнопка «Все кварталы» и режим
«Итог за год» показывают все кварталы в той же раскладке (квартал — группа из двух строк); добавление,
переименование и удаление кварталов — только там.
v1.16: график «Количество текущих проектов ТБ» считается по карте проверок трекера (audit_map_import.calc_load):
нагрузка = «Загрузка ТБ» проверки × коэффициент «Статус АП» (Проверка и В работе — 1, Подготовка — 0,7,
Реализация — 0,5, остальные — 0); «руководитель» — по проверкам, где ТБ руководитель, «участник» — остальное;
«Загрузка нормативная» = общая нагрузка / численность ТБ последнего квартала (rating_staff). Считается при
каждом запросе /data (и при «unchanged»), поэтому правки карты видны при следующем открытии вкладки.
Лист «Вовлечённость и загрузка ТБ.ПР» больше не загружается, правка графика (карандаш) убрана;
выгрузка этого элемента пишет рассчитанные значения.
v1.17: проверки карты в «Реализации»/«Завершено» с баллами банкам попадают в «Таблицу текущих проектов»
(rating_task_links), график нагрузки хранит версии (rating_load_versions) с автором, причиной и слагаемыми формул;
окно «🕘 История» под графиком.
"""
__version__ = '1.17'
__description__ = 'Рейтинг и загрузка ТБ: баллы банков по кварталам, количество и таблица текущих проектов; таблица хранится в БД'

import copy
import hashlib
import io
import json
import math
import os
import posixpath
import re
import sqlite3
import threading
import time
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, date, time as dtime, timedelta
from pathlib import Path

from flask import request, jsonify
from rating_values import (normalize_project_value, normalize_project_rows,
                           project_choices, project_field, validate_project_choice)

SHEET_NAME = 'Рейтинг QlikSense'
LOAD_SHEET = 'Вовлечённость и загрузка ТБ.ПР'
LOAD_ANCHOR_REF = 'H15'           # левый верхний угол таблицы загрузки на LOAD_SHEET
LOAD_ANCHOR = (14, 7)             # тот же адрес: (строка, столбец) от нуля
PROJECTS_SHEET = 'Данные для расчета QlikSense'
PROJECTS_SHEETS = ('Данные для расчета рейтинга', PROJECTS_SHEET)  # лист проектов: любое из имён
STAFF_SHEET = 'Штат'
STAFF_LABEL = 'Штатная численность ОАМ (по распоряжению)'
COEF_LABEL = 'Корректировка на численность'
STAFF_BY_Q_LABEL = 'Численность по кварталам'
# численность ОАМ по распоряжению (лист «Штат» исходной книги): по умолчанию для кварталов без данных
DEFAULT_STAFF = (('ББ', 4), ('ВВБ', 9), ('ДВБ', 5), ('МБ', 6), ('ПБ', 8), ('СЗБ', 7), ('СИБ', 8),
                 ('СРБ', 8), ('УБ', 8), ('ЦЧБ', 6), ('ЮЗБ', 8))
PARTS = ('scores', 'load', 'projects', 'staff')
UPLOAD_PARTS = ('scores', 'projects', 'staff')  # v1.16: «load» считается по карте проверок и из файла не загружается
PART_LABELS = {'scores': 'Рейтинг ТБ', 'load': 'Количество текущих проектов ТБ',
               'projects': 'Таблица текущих проектов', 'staff': 'Штатная численность'}
MAX_QUARTERS = 200
CALC_SETTING = 'rating.auto_calc_v110'   # отметка: разовый пересчёт рейтинга по формуле выполнен
MAX_QUARTER_NAME = 40
MAX_PROJECT_ROWS = 5000                # защита от огромного листа: лишние строки не отдаются
MAX_PROJECT_COLS = 100
SETTING_KEY = 'rating.xlsx_path'       # старая настройка пути: нужна только для первичного импорта в БД
DEFAULT_PATH = '../../tables/banks_by_season.xlsx'
CORE_DIR = Path(__file__).resolve().parent.parent
ALLOWED_EXT = ('.xlsx', '.xlsm')
MAX_PATH_LEN = 1024
MAX_UPLOAD = 10 * 1024 * 1024          # лимит загружаемого XLSX
MAX_XML_PART = 64 * 1024 * 1024        # защита от zip-бомбы в резервном разборе
KEEP_UPLOADS = 10                       # сколько загрузок хранится в архиве rating_uploads (активная — всегда)
PROJECTS_SKIP_COLS = ('номер', 'дата обновления')  # столбцы листа проектов, которые не показываются
ORDER_COL = '№'                          # добавляется первым: номер строки данных на листе (1 — первая под заголовками)
FORCE_MIN_GAP = 2.0                    # кнопка «Обновить»: не чаще одного перечитывания файла за 2 с
_NS_M = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
_NS_R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
_NS_P = '{http://schemas.openxmlformats.org/package/2006/relationships}'

_CACHE = {'key': None, 'data': None}
_LOCK = threading.Lock()


def _resolve(path_str):
    p = Path(path_str).expanduser()
    if not p.is_absolute():
        p = CORE_DIR / p
    return p.resolve()


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace('\u00a0', '').replace(' ', '').replace(',', '.')
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _norm(v):
    return re.sub(r'\s+', ' ', str(v if v is not None else '')).strip().lower().replace('ё', 'е')


class SheetMissing(ValueError):
    pass


def _rows_to_load(rows):
    """Таблица листа «Вовлечённость и загрузка ТБ.ПР» -> {'rows', 'duplicates', 'error'}.

    На листе несколько таблиц, берётся только та, что начинается в LOAD_ANCHOR (H15):
    в этой ячейке заголовок «ТБ», правее — заголовки столбцов до первой пустой ячейки,
    ниже — строки банков до первой пустой строки. Остальные таблицы листа не читаются.
    Повторы банка (например, две строки ПБ) не схлопываются: каждая строка — свой столбик.
    """
    rows = [tuple(r or ()) for r in rows]
    hdr_i, bank_c = LOAD_ANCHOR
    where = '«' + LOAD_SHEET + '», ячейка ' + LOAD_ANCHOR_REF
    hdr = rows[hdr_i] if hdr_i < len(rows) else ()
    if bank_c >= len(hdr) or _norm(hdr[bank_c]) != 'тб':
        raise ValueError('Лист ' + where + ': ожидается заголовок «ТБ» (левый верхний угол таблицы загрузки)')
    end_c = bank_c + 1
    while end_c < len(hdr) and _norm(hdr[end_c]):
        end_c += 1
    lead_c = member_c = norm_c = None
    for j in range(bank_c + 1, end_c):
        n = _norm(hdr[j])
        if lead_c is None and n.startswith('нагрузка в качестве руковод'):
            lead_c = j
        if member_c is None and n.startswith('нагрузка в качестве участ'):
            member_c = j
        if norm_c is None and n.startswith('загрузка норматив'):
            norm_c = j  # необязательный: линия «Загрузка нормативная» (доля, 1 = 100 %)
    if lead_c is None:
        raise ValueError('В таблице ' + where + ' нет столбца «Нагрузка в качестве руководителя»')
    if member_c is None:
        raise ValueError('В таблице ' + where + ' нет столбца «Нагрузка в качестве участника»')
    out, seen, dups = [], set(), []
    for r in rows[hdr_i + 1:]:
        bank = str(r[bank_c]).strip() if bank_c < len(r) and r[bank_c] is not None else ''
        if not bank:
            break                     # пустая строка — конец таблицы
        lead = _num(r[lead_c]) if lead_c < len(r) else None
        member = _num(r[member_c]) if member_c < len(r) else None
        if lead is None and member is None:
            continue
        if bank in seen and bank not in dups:
            dups.append(bank)
        seen.add(bank)
        norm = _num(r[norm_c]) if norm_c is not None and norm_c < len(r) else None
        out.append({'bank': bank, 'lead': lead or 0.0, 'member': member or 0.0, 'norm': norm})
    return {'rows': out, 'duplicates': dups, 'error': ''}


def _col_letter(j):
    s = ''
    j += 1
    while j:
        j, r = divmod(j - 1, 26)
        s = chr(65 + r) + s
    return s


def _cell(v, date_col):
    """Значение ячейки -> JSON: число, строка или None. Даты — «дд.мм.гггг»."""
    if v is None:
        return None
    if isinstance(v, bool):
        return 'ИСТИНА' if v else 'ЛОЖЬ'
    if isinstance(v, datetime):
        if (v.hour, v.minute, v.second) == (0, 0, 0):
            return v.strftime('%d.%m.%Y')
        return v.strftime('%d.%m.%Y %H:%M')
    if isinstance(v, date):
        return v.strftime('%d.%m.%Y')
    if isinstance(v, dtime):
        return v.strftime('%H:%M')
    if isinstance(v, (int, float)):
        if isinstance(v, float) and not math.isfinite(v):
            return None
        # резервный разбор не читает стили: дата приходит серийным числом Excel
        if date_col and isinstance(v, float) and 20000 < v < 80000:
            d = datetime(1899, 12, 30) + timedelta(days=v)
            return _cell(d.replace(microsecond=0), False)
        if float(v).is_integer():
            return int(v)
        return round(float(v), 6)
    s = str(v).replace('\r\n', '\n').replace('\r', '\n').strip()
    return s or None


def _filled(v):
    return v is not None and str(v).strip() != ''


def _rows_to_projects(rows):
    """Лист «Данные для расчета QlikSense» -> {'columns', 'rows', 'total', 'error'}.
    Первая непустая строка — заголовки. Столбец попадает в таблицу, если у него
    есть заголовок или хотя бы одно значение; полностью пустые строки пропускаются.
    Столбцы из PROJECTS_SKIP_COLS («Номер», «Дата обновления») не отдаются; первым идёт
    ORDER_COL — исходный порядковый номер строки на листе (если такого столбца на листе нет)."""
    rows = [tuple(r or ()) for r in rows]
    hdr_i = None
    for i, r in enumerate(rows[:300]):  # таблица может начинаться не с первой строки (A19)
        ns = {_norm(v) for v in r if _filled(v)}
        if 'название проекта' in ns and 'квартал' in ns:
            hdr_i = i
            break
    if hdr_i is None:
        hdr_i = next((i for i, r in enumerate(rows) if any(_filled(v) for v in r)), None)
    if hdr_i is None:
        raise ValueError('Лист «' + PROJECTS_SHEET + '» пустой')
    header, body = rows[hdr_i], rows[hdr_i + 1:]
    width = max([len(header)] + [len(r) for r in body])
    used = [j for j in range(width)
            if (j < len(header) and _filled(header[j])) or any(j < len(r) and _filled(r[j]) for r in body)]
    used = used[:MAX_PROJECT_COLS]
    names = []
    for j in used:
        h = header[j] if j < len(header) else None
        names.append(re.sub(r'\s+', ' ', str(h)).strip() if _filled(h) else 'Столбец ' + _col_letter(j))
    keep = [k for k, n in enumerate(names) if _norm(n) not in PROJECTS_SKIP_COLS]
    used, names = [used[k] for k in keep], [names[k] for k in keep]
    date_cols = [_norm(n).startswith('дата') for n in names]
    add_no = _norm(ORDER_COL) not in [_norm(n) for n in names]
    out = []
    for k, r in enumerate(body, 1):  # k — исходный порядковый номер строки на листе
        cells = [_cell(r[j] if j < len(r) else None, dc) for j, dc in zip(used, date_cols)]
        if any(c is not None for c in cells):
            out.append(([k] if add_no else []) + cells)
    return {'columns': ([ORDER_COL] if add_no else []) + names, 'rows': out[:MAX_PROJECT_ROWS],
            'total': len(out), 'error': ''}


def _rows_to_staff(rows):
    """Лист «Штат» -> {'base': {банк: n}, 'by_quarter': {квартал: {банк: n}}}.
    Первая строка с заполненными B… — банки; строка «Штатная численность ОАМ…» — численность для
    всех кварталов. Необязательная таблица «Квартал | банки…» ниже (её пишет выгрузка трекера) —
    численность по кварталам, до первой пустой строки."""
    rows = [tuple(r or ()) for r in rows]

    def banks_of(r):
        out = []
        for j in range(1, len(r)):
            if not _filled(r[j]):
                break
            out.append((j, str(r[j]).strip()))
        return out

    def vals(r, cols):
        return {b: (_num(r[j]) if j < len(r) else None) for j, b in cols}

    hdr = next((r for r in rows if any(_filled(v) for v in r[1:])), None)
    if hdr is None:
        raise ValueError('Лист «' + STAFF_SHEET + '» пустой')
    banks, base, by_q, qhdr = banks_of(hdr), None, {}, None
    for r in rows:
        a = _norm(r[0]) if r and _filled(r[0]) else ''
        if qhdr is not None:
            if not a:
                qhdr = None
            else:
                by_q[str(r[0]).strip()] = vals(r, qhdr)
            continue
        if base is None and a.startswith('штатная численность') and banks:
            base = vals(r, banks)
        elif a == 'квартал':
            qhdr = banks_of(r)
    if base is None and not by_q:
        raise ValueError('На листе «' + STAFF_SHEET + '» нет строки «' + STAFF_LABEL + '»')
    for d in [base or {}] + list(by_q.values()):
        for b, v in d.items():
            if v is not None and (v < 0 or not math.isfinite(v)):
                raise ValueError('Лист «' + STAFF_SHEET + '», ' + b + ': численность должна быть числом не меньше нуля')
    return {'base': base or {}, 'by_quarter': by_q}


def _sheet_any(sheet_rows, names):
    for n in names:
        try:
            return n, sheet_rows(n)
        except SheetMissing:
            continue
    raise SheetMissing('В файле нет листа «' + '» / «'.join(names) + '»')


def _build(sheet_rows):
    """sheet_rows(name) -> строки листа. Каждый элемент разбирается отдельно:
    {элемент: {'data': …|None, 'sheet': имя листа, 'error': причина}}; ошибка одного листа не мешает другим."""
    out = {}
    for key, names, fn in (('scores', (SHEET_NAME,), _rows_to_data), ('load', (LOAD_SHEET,), _rows_to_load),
                           ('projects', PROJECTS_SHEETS, _rows_to_projects), ('staff', (STAFF_SHEET,), _rows_to_staff)):
        try:
            name, rows = _sheet_any(sheet_rows, names)
            out[key] = {'data': fn(rows), 'sheet': name, 'error': ''}
        except ValueError as e:
            out[key] = {'data': None, 'sheet': '', 'error': str(e)}
    return out


def _part_summary(key, d):
    if key == 'scores':
        return 'банков: %d, кварталов: %d' % (len(d['rows']), len(d['quarters']))
    if key == 'load':
        return 'строк ТБ: %d' % len(d['rows'])
    if key == 'projects':
        return 'проектов: %d, столбцов: %d' % (d['total'], len(d['columns']))
    s = 'банков: %d' % len(d['base'])
    return s + (', кварталов с отдельной численностью: %d' % len(d['by_quarter']) if d['by_quarter'] else '')


def _select(parsed, selected=None):
    """Разобранная книга -> данные для записи в БД.
    selected — элементы, выбранные администратором при загрузке: заменяются только они, ошибка в
    выбранном — ValueError. selected=None (первичный импорт, записи архива до v1.9) — прежнее правило:
    лист рейтинга обязателен, берутся все разобранные листы, у отсутствующих листов загрузки и
    проектов сохраняется причина."""
    out = {}
    if selected is None:
        if parsed['scores']['data'] is None:
            raise ValueError(parsed['scores']['error'])
        for k in PARTS:
            if parsed[k]['data'] is not None:
                out[k] = parsed[k]['data']
        out.setdefault('load', {'rows': [], 'duplicates': [], 'error': parsed['load']['error']})
        out.setdefault('projects', {'columns': [], 'rows': [], 'total': 0, 'error': parsed['projects']['error']})
    else:
        sel = [k for k in PARTS if k in selected]
        if not sel:
            raise ValueError('Выберите хотя бы один элемент для загрузки')
        for k in sel:
            if parsed[k]['data'] is None:
                raise ValueError(PART_LABELS[k] + ': ' + parsed[k]['error'])
            out[k] = parsed[k]['data']
    if 'projects' in out and parsed['projects']['sheet']:
        out['projects_sheet'] = parsed['projects']['sheet']
    return out


def _coef(staff):
    """{банк: численность} -> {банк: штатный коэффициент} = 1/EXP(n / MAX(n по банкам)).
    Банк без численности коэффициента не получает; если максимум не больше нуля — пусто."""
    vals = [v for v in staff.values() if isinstance(v, (int, float))]
    mx = max(vals) if vals else None
    if not mx or mx <= 0:
        return {}
    return {b: 1.0 / math.exp(v / mx) for b, v in staff.items() if isinstance(v, (int, float))}


DIRECTIONS = ('corp', 'retail')
_DIR_OWN = {'corp': 'К', 'retail': 'Р'}


def _dir_share(value, direction):
    """v1.21: доля строки «Таблицы текущих проектов» в направлении фильтра. «К» — 100 % корпоративное,
    «Р» — 100 % розничное; пусто, «-», «К/Р» и любое другое значение — по 50 % в каждое направление.
    Без фильтра (direction='all' или неизвестное значение) строка учитывается целиком."""
    if direction not in DIRECTIONS:
        return 1.0
    v = normalize_project_value('Направление', value) if isinstance(value, str) else None
    v = v.strip() if isinstance(v, str) else ''
    if v in ('К', 'Р'):
        return 1.0 if v == _DIR_OWN[direction] else 0.0
    return 0.5


def _points(columns, rows, banks, direction='all'):
    """Сумма баллов по кварталам из таблицы проектов: {ключ квартала: {'name', 'projects', 'banks': {банк: сумма}}}.
    Столбец квартала — «Квартал», столбцы баллов — с названием ТБ. Нечисловые значения («-») не считаются.
    direction='corp'|'retail': баллы строки умножаются на её долю в направлении (_dir_share); строка с ненулевой
    долей считается целым проектом направления. Квартал, где есть только строки другого направления, остаётся
    в результате с 0 проектов и 0 баллов (а не «квартал без проектов» с итогом из файла)."""
    norms = [_norm(c) for c in columns]
    if 'квартал' not in norms:
        return {}, 'В таблице текущих проектов нет столбца «Квартал»'
    qi = norms.index('квартал')
    di = next((i for i, c in enumerate(columns) if project_field(c) == 'direction'), None)
    bcols = [(norms.index(_norm(b)), b) for b in banks if _norm(b) in norms]
    out = {}
    for r in rows:
        q = r[qi] if qi < len(r) else None
        if not _filled(q):
            continue
        k = _norm(q)
        e = out.get(k)
        if e is None:
            e = out[k] = {'name': str(q).strip(), 'projects': 0, 'banks': {b: 0.0 for _, b in bcols}}
        share = _dir_share(r[di] if di is not None and di < len(r) else None, direction)
        if share <= 0:
            continue
        e['projects'] += 1
        for j, b in bcols:
            v = _num(r[j]) if j < len(r) else None
            if v is not None and math.isfinite(v):
                e['banks'][b] += v * share
    return out, ''


def _tx_projects(tx):
    """Столбцы и строки таблицы проектов для расчёта баллов: у строк со статусом «Не согласовано» —
    последняя согласованная версия (или строки нет), а не отклонённый черновик (v1.23)."""
    cols = [r[0] for r in tx.exec('SELECT name FROM rating_project_columns ORDER BY pos').fetchall()]
    rows, pos, cur = [], [], None
    for rp, cp, v in tx.exec('SELECT row_pos, col_pos, value FROM rating_project_cells ORDER BY row_pos, col_pos').fetchall():
        if cur != rp:
            rows.append([None] * len(cols))
            pos.append(rp)
            cur = rp
        if cp < len(cols):
            rows[-1][cp] = normalize_project_value(cols[cp], json.loads(v))
    return cols, _points_rows(cols, rows, pos, _rejected_published(lambda q, a=(): tx.exec(q, a).fetchall()))


def _rejected_published(fetch):
    """row_pos строк, чья последняя правка отклонена -> последняя согласованная версия {col_pos: value}
    или None (строка ещё не публиковалась). Черновик автора остаётся в таблице со статусом
    «Не согласовано», но в баллы не идёт. fetch(sql, args) -> список кортежей."""
    try:
        recs = fetch("SELECT row_pos, status FROM rating_approvals WHERE kind='projects' "
                     "AND status NOT IN ('superseded','resubmitted') ORDER BY id DESC")
    except sqlite3.OperationalError:
        return {}
    out, seen = {}, set()
    for rp, status in recs:
        if rp in seen:
            continue
        seen.add(rp)
        if status == 'rejected':
            out[rp] = None
    if out:
        schema = {str(p): n for p, n in fetch('SELECT pos,name FROM rating_project_columns ORDER BY pos')}
        for rp, values_json, columns_json in fetch('SELECT row_pos, values_json, columns_json FROM rating_project_published'):
            if rp in out and _jload(columns_json) == schema:  # другая схема — fail closed, строки нет
                out[rp] = _jload(values_json)
    return out


def _as_tuple(r):
    """db.query отдаёт dict (обёртка трекера) или sqlite3.Row — значения по порядку столбцов."""
    return tuple(r.values()) if isinstance(r, dict) else tuple(r)


def _points_rows(cols, rows, positions, rejected):
    if not rejected:
        return rows
    out = []
    for row, rp in zip(rows, positions):
        if rp not in rejected:
            out.append(row)
        elif rejected[rp] is not None:
            pub = rejected[rp]
            out.append([normalize_project_value(c, pub.get(str(i))) for i, c in enumerate(cols)])
    return out


def _recalc(tx, emptied=()):
    """Итоговый рейтинг по формуле (внутри транзакции): для каждого квартала, за который в таблице
    проектов есть строки, балл ТБ = сумма баллов ТБ × 1/EXP(численность / максимум за квартал).
    Банк без численности получает пусто. Кварталы без проектов не меняются (значения из файла).
    Возвращает список изменений для журнала."""
    quarters = [r[0] for r in tx.exec('SELECT name FROM rating_quarters ORDER BY pos').fetchall()]
    banks = _bank_list(tx)
    if not quarters or not banks:
        return []
    cols, rows = _tx_projects(tx)
    points, _err = _points(cols, rows, banks)
    if not points and not emptied:
        return []
    staff = {}
    for q, b, v in tx.exec('SELECT quarter, bank, value FROM rating_staff').fetchall():
        staff.setdefault(q, {})[b] = v
    old = {(b, qp): v for b, qp, v in tx.exec('SELECT bank, quarter_pos, value FROM rating_scores').fetchall()}
    changes = []
    for qi, q in enumerate(quarters):
        pq = points.get(_norm(q))
        if not pq and _norm(q) in emptied:  # удалены все проекты квартала — баллы 0, а не прежние
            pq = {'banks': {}}
        if not pq:
            continue
        co = _coef({b: v for b, v in (staff.get(q) or {}).items() if b in banks})
        for b in banks:
            v = (pq['banks'].get(b) or 0.0) * co[b] if b in co else None
            ov = old.get((b, qi))
            if (ov is None) != (v is None) or (v is not None and abs(ov - v) > 1e-9):
                tx.exec('UPDATE rating_scores SET value=? WHERE bank=? AND quarter_pos=?', (v, b, qi))
                changes.append({'bank': b, 'quarter': q, 'field': 'рейтинг (по формуле)', 'old': ov, 'new': v})
    return changes


_RE_SEASON = re.compile(r'^(зима|весна|лето|осень)\s+(\d{4})$', re.I)
_SEASON_IDX = {'зима': 0, 'весна': 1, 'лето': 2, 'осень': 3}


def _season_key(name):
    """«Лето 2025» -> 2025*4+2; не квартал такого вида -> None."""
    m = _RE_SEASON.match(re.sub(r'\s+', ' ', str(name or '')).strip())
    return int(m.group(2)) * 4 + _SEASON_IDX[m.group(1).lower()] if m else None


def _sync_quarters(tx):
    """Кварталы из «Таблицы текущих проектов», которых нет в рейтинге (внутри транзакции).
    Квартал вида «Сезон ГГГГ» добавляется в рейтинг на своё место по времени: новые кварталы левее
    (pos 0 — самый поздний, как в листе Excel), баллы пустые — их считает _recalc, численность — _fill_staff (соседний квартал).
    Возвращает (изменения для журнала, названия кварталов другого вида — в рейтинг не попали)."""
    banks = _bank_list(tx)
    if not banks:
        return [], []
    quarters = [r[0] for r in tx.exec('SELECT name FROM rating_quarters ORDER BY pos').fetchall()]
    have = {_norm(q) for q in quarters}
    cols, rows = _tx_projects(tx)
    points, _err = _points(cols, rows, banks)
    new, odd = [], []
    for k, e in points.items():
        if k in have:
            continue
        (new if _season_key(e['name']) is not None else odd).append(e['name'])
    if not new:
        return [], sorted(odd)
    old_vals = {}
    for rp, b, qp, v in tx.exec('SELECT row_pos, bank, quarter_pos, value FROM rating_scores').fetchall():
        old_vals[(rp, qp)] = (b, v)
    rows_b = [r[0] for r in tx.exec('SELECT row_pos FROM rating_scores GROUP BY row_pos ORDER BY row_pos').fetchall()]
    bank_of = {rp: b for (rp, _), (b, _v) in old_vals.items()}
    order = [(q, qi) for qi, q in enumerate(quarters)]  # (название, прежняя позиция или None)
    # В рейтинге (как в листе Excel) новые кварталы левее: pos 0 — самый поздний. Обратный порядок
    # (от раннего к позднему) поддерживается, если он уже такой в БД.
    keys = [k for k in (_season_key(q) for q in quarters) if k is not None]
    asc = len(keys) >= 2 and keys[0] < keys[-1]
    for name in sorted(new, key=_season_key):
        key = _season_key(name)
        at = 0
        for i, (q, _) in enumerate(order):
            qk = _season_key(q)
            if qk is not None and (qk < key if asc else qk > key):
                at = i + 1
        order.insert(at, (name, None))
    saved_approved = _preserve_approved(tx)
    tx.exec('DELETE FROM rating_quarters')
    tx.exec('DELETE FROM rating_scores')
    for ni, (q, oi) in enumerate(order):
        tx.exec('INSERT INTO rating_quarters (pos, name) VALUES (?,?)', (ni, q))
        for rp in rows_b:
            v = old_vals.get((rp, oi), (None, None))[1] if oi is not None else None
            tx.exec('INSERT INTO rating_scores (row_pos, bank, quarter_pos, value) VALUES (?,?,?,?)',
                    (rp, bank_of[rp], ni, v))
    _restore_approved(tx, saved_approved)
    _fill_staff(tx)
    return [{'quarter': q, 'change': 'квартал добавлен из таблицы проектов'} for q in new], sorted(odd)


def _rows_to_data(rows):
    """Строки листа (кортежи значений, первая — заголовок) -> {'quarters', 'rows'}."""
    it = iter(rows)
    header = next(it, None)
    if not header or not any(h is not None and str(h).strip() for h in header):
        raise ValueError('Лист «' + SHEET_NAME + '» пустой или первая строка не заполнена')
    cols = []  # (индекс колонки, название квартала)
    for i, h in enumerate(header):
        if i == 0:
            continue
        name = str(h).strip() if h is not None else ''
        if name:
            cols.append((i, name))
    if not cols:
        raise ValueError('В первой строке листа нет названий кварталов')
    out = []
    for r in it:
        if not r:
            continue
        bank = str(r[0]).strip() if r[0] is not None else ''
        if not bank:
            continue
        out.append({'bank': bank,
                    'values': [_num(r[i]) if i < len(r) else None for i, _ in cols]})
    return {'quarters': [n for _, n in cols], 'rows': out}


def _parse_openpyxl(raw):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        def sheet_rows(name):
            for sn in wb.sheetnames:
                if _norm(sn) == _norm(name):
                    return list(wb[sn].iter_rows(values_only=True))
            raise SheetMissing('В файле нет листа «' + name + '»')
        return _build(sheet_rows)
    finally:
        wb.close()


def _col_index(ref):
    m = re.match(r'([A-Za-z]+)', ref or '')
    if not m:
        return None
    n = 0
    for ch in m.group(1).upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _row_index(ref):
    m = re.search(r'(\d+)$', ref or '')
    return int(m.group(1)) if m else None


def _xml_sheet_rows(raw, sheet_name):
    """Резервный разбор XLSX напрямую из XML (без стилей) — для книг, которые
    openpyxl не открывает (нестандартные стили/выгрузки из внешних систем)."""
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        def part(name):
            info = z.getinfo(name)
            if info.file_size > MAX_XML_PART:
                raise ValueError('Лист слишком большой')
            return ET.fromstring(z.read(info))
        names = set(z.namelist())
        wb = part('xl/workbook.xml')
        rid = None
        for sh in wb.iter(_NS_M + 'sheet'):
            if _norm(sh.get('name')) == _norm(sheet_name):
                rid = sh.get(_NS_R + 'id')
                break
        if rid is None:
            raise SheetMissing('В файле нет листа «' + sheet_name + '»')
        sheet_path = None
        shared_path = 'xl/sharedStrings.xml'
        for rel in part('xl/_rels/workbook.xml.rels').iter(_NS_P + 'Relationship'):
            tgt = rel.get('Target') or ''
            full = tgt.lstrip('/') if tgt.startswith('/') else posixpath.normpath(posixpath.join('xl', tgt))
            if rel.get('Id') == rid:
                sheet_path = full
            if (rel.get('Type') or '').endswith('/sharedStrings'):
                shared_path = full
        if not sheet_path or sheet_path not in names:
            raise ValueError('Лист «' + sheet_name + '» повреждён')
        shared = []
        if shared_path in names:
            for si in part(shared_path).iter(_NS_M + 'si'):
                # фонетические подсказки (rPh) в текст не входят
                txt = []
                for ch in si:
                    if ch.tag == _NS_M + 't':
                        txt.append(ch.text or '')
                    elif ch.tag == _NS_M + 'r':
                        txt.extend(t.text or '' for t in ch.iter(_NS_M + 't'))
                shared.append(''.join(txt))
        grid = {}
        next_row = 1
        for row in part(sheet_path).iter(_NS_M + 'row'):
            ri = int(row.get('r')) if (row.get('r') or '').isdigit() else next_row
            next_row = ri + 1
            vals, ci = {}, 0
            for c in row.findall(_NS_M + 'c'):
                col = _col_index(c.get('r'))
                if col is None:
                    col = ci
                ci = col + 1
                t = c.get('t') or 'n'
                v = c.find(_NS_M + 'v')
                vt = v.text if v is not None else None
                if t == 's':
                    val = shared[int(vt)] if vt and vt.isdigit() and int(vt) < len(shared) else None
                elif t == 'inlineStr':
                    isn = c.find(_NS_M + 'is')
                    val = ''.join(x.text or '' for x in isn.iter(_NS_M + 't')) if isn is not None else None
                elif t == 'str':
                    val = vt
                elif t in ('b', 'e'):
                    val = None
                else:
                    try:
                        val = float(vt) if vt not in (None, '') else None
                    except ValueError:
                        val = None
                vals[col] = val
            if vals:
                grid[ri] = tuple(vals.get(i) for i in range(max(vals) + 1))
        if not grid:
            raise ValueError('Лист «' + sheet_name + '» пустой')
        return [grid.get(i, ()) for i in range(1, max(grid) + 1)]


def _parse_xml(raw):
    return _build(lambda name: _xml_sheet_rows(raw, name))


def _parse(raw):
    """XLSX bytes -> {'quarters', 'rows'}. ValueError — с понятной причиной для UI."""
    if not raw:
        raise ValueError('Файл пустой')
    if raw[:4] == b'\xd0\xcf\x11\xe0':
        raise ValueError('Это не XLSX-книга: файл в старом формате .xls или защищён паролем / '
                         'меткой конфиденциальности. Откройте его в Excel и сохраните как '
                         '«Книга Excel (*.xlsx)» без пароля и шифрования')
    if raw[:2] != b'PK':
        raise ValueError('Это не XLSX-книга (похоже на CSV, HTML или текст с расширением .xlsx). '
                         'Откройте файл в Excel и сохраните как «Книга Excel (*.xlsx)»')
    first_err = None
    try:
        return _parse_openpyxl(raw)
    except ValueError:
        raise
    except Exception as e:  # ImportError, ошибки стилей и т.п. — пробуем резервный разбор
        first_err = e
        print('[rating] openpyxl не разобрал файл: %s: %s' % (type(e).__name__, e))
    try:
        return _parse_xml(raw)
    except ValueError:
        raise
    except Exception as e:
        print('[rating] резервный разбор не удался: %s: %s' % (type(e).__name__, e))
        raise ValueError('Файл повреждён или имеет неподдерживаемую структуру XLSX (%s)'
                         % type(first_err or e).__name__)


# ---------------- хранение в БД ----------------
# Таблица загружается в базу трекера: исходный файл — в архив rating_uploads, разобранные
# данные — в rating_quarters/rating_scores/rating_load/rating_project_*. Активная загрузка и
# номер версии — одна строка rating_state. Все серверы, работающие с одной БД (в т.ч. на
# сетевой папке), видят одни и те же данные; опрос сравнивает только номер версии.
_STAFF_SQL = ("""CREATE TABLE IF NOT EXISTS rating_staff (
        quarter TEXT NOT NULL, bank TEXT NOT NULL, value REAL, PRIMARY KEY (quarter, bank))""")
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS rating_uploads (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_name TEXT NOT NULL,
        size INTEGER NOT NULL,
        sha256 TEXT NOT NULL,
        uploaded_at TEXT NOT NULL,
        user_id TEXT DEFAULT '',
        username TEXT DEFAULT '',
        source TEXT DEFAULT 'upload',
        parts TEXT DEFAULT '',
        content BLOB NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS rating_state (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        version INTEGER NOT NULL DEFAULT 0,
        upload_id INTEGER,
        activated_at TEXT DEFAULT '',
        activated_by TEXT DEFAULT '',
        load_error TEXT DEFAULT '',
        projects_error TEXT DEFAULT '',
        projects_total INTEGER DEFAULT 0,
        edited_at TEXT DEFAULT '',
        edited_by TEXT DEFAULT '',
        projects_sheet TEXT DEFAULT '')""",
    "INSERT OR IGNORE INTO rating_state (id, version) VALUES (1, 0)",
    "CREATE TABLE IF NOT EXISTS rating_quarters (pos INTEGER PRIMARY KEY, name TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS rating_scores (
        row_pos INTEGER NOT NULL, bank TEXT NOT NULL, quarter_pos INTEGER NOT NULL, value REAL,
        PRIMARY KEY (row_pos, quarter_pos))""",
    """CREATE TABLE IF NOT EXISTS rating_load (
        pos INTEGER PRIMARY KEY, bank TEXT NOT NULL, lead REAL NOT NULL, member REAL NOT NULL, norm REAL)""",
    "CREATE TABLE IF NOT EXISTS rating_project_columns (pos INTEGER PRIMARY KEY, name TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS rating_project_cells (
        row_pos INTEGER NOT NULL, col_pos INTEGER NOT NULL, value TEXT NOT NULL,
        PRIMARY KEY (row_pos, col_pos))""",
    _STAFF_SQL,
)
# v1.17: связь проверок карты со строками «Таблицы текущих проектов» и история графика нагрузки
_V117_SQL = (
    """CREATE TABLE IF NOT EXISTS rating_task_links (
        task_id TEXT PRIMARY KEY, row_pos INTEGER NOT NULL, created INTEGER NOT NULL DEFAULT 1)""",
    """CREATE TABLE IF NOT EXISTS rating_load_versions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, username TEXT DEFAULT '',
        user_name TEXT DEFAULT '', reason TEXT DEFAULT '', hash TEXT NOT NULL, data TEXT NOT NULL)""",
)
_DATA_TABLES = ('rating_quarters', 'rating_scores', 'rating_load',
                'rating_project_columns', 'rating_project_cells')
NO_DATA_MSG = 'Таблица рейтинга ещё не загружена'


def _now():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _fmt_ts(ts):
    try:
        return datetime.strptime(ts, '%Y-%m-%d %H:%M:%S').strftime('%d.%m.%Y %H:%M')
    except (TypeError, ValueError):
        return ts or ''


def _backup_before_schema(db, tag='before_rating_db'):
    """Резервная копия БД рядом с файлом перед изменением структуры таблиц рейтинга."""
    try:
        import sqlite3
        src = Path(db.path)
        if not src.exists() or src.stat().st_size == 0:
            return
        dst = src.with_name(src.stem + '.' + tag + '_' + datetime.now().strftime('%Y%m%d_%H%M%S') + src.suffix)
        a, b = sqlite3.connect(str(src), timeout=30.0), sqlite3.connect(str(dst))
        try:
            a.backup(b)
        finally:
            b.close()
            a.close()
        print('[rating] резервная копия БД перед таблицами рейтинга: ' + dst.name)
    except Exception as e:
        print('[rating] backup before rating tables failed: %s' % e)


def _ensure_schema(db):
    have = {r['name'] for r in db.query("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'rating_state' not in have:
        _backup_before_schema(db)
        with db.transaction() as tx:
            for sql in _SCHEMA:
                tx.exec(sql)
        print('[rating] таблицы рейтинга созданы')
    _migrate(db)
    _migrate_19(db)
    _migrate_110(db)
    with db.transaction() as tx:
        for sql in _V117_SQL:
            tx.exec(sql)
    _migrate_118(db)
    _migrate_119(db)
    _migrate_published(db)


def _migrate_118(db):
    """v1.18: согласование оценок рейтинга — rating_quarters.approved (0/1)."""
    if 'approved' in _cols(db, 'rating_quarters'):
        return
    _backup_before_schema(db, 'before_rating_v118')
    with db.transaction() as tx:
        if 'approved' not in _cols(tx, 'rating_quarters'):
            tx.exec('ALTER TABLE rating_quarters ADD COLUMN approved INTEGER DEFAULT 0')
    print('[rating] таблицы рейтинга обновлены до v1.18 (согласование оценок)')


def _migrate_119(db):
    """v1.19: согласование отдельных записей «Таблицы текущих проектов» (тестовая механика).
    Запись = строка таблицы проектов; согласует супер-администратор."""
    with db.transaction() as tx:
        tx.exec("""CREATE TABLE IF NOT EXISTS rating_approvals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'projects',
            row_pos INTEGER,
            action TEXT NOT NULL DEFAULT 'edit',
            status TEXT NOT NULL DEFAULT 'pending',
            author_id TEXT DEFAULT '',
            author_name TEXT DEFAULT '',
            label TEXT DEFAULT '',
            changes_json TEXT DEFAULT '[]',
            before_json TEXT,
            after_json TEXT,
            decided_by TEXT DEFAULT '',
            decided_at TEXT DEFAULT '',
            reason TEXT DEFAULT ''
        )""")
        tx.exec("CREATE INDEX IF NOT EXISTS idx_rating_approvals_status ON rating_approvals(status, kind)")


def _migrate_published(db):
    # Deliberately no backfill: historical cells/approval flags are not proof.
    with db.transaction() as tx:
        tx.exec("""CREATE TABLE IF NOT EXISTS rating_project_published (
            row_pos INTEGER PRIMARY KEY, values_json TEXT NOT NULL,
            columns_json TEXT NOT NULL, approval_id INTEGER NOT NULL)""")
        tx.exec("""CREATE TABLE IF NOT EXISTS rating_approval_schemas (
            approval_id INTEGER PRIMARY KEY, columns_json TEXT NOT NULL)""")
        tx.exec("""CREATE TABLE IF NOT EXISTS rating_approval_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,
            actor_id TEXT NOT NULL, action TEXT NOT NULL, details_json TEXT NOT NULL)""")
        key = 'rating.row_approval_enrolled.v1'
        if not tx.exec('SELECT 1 FROM settings WHERE key=?', (key,)).fetchone():
            rows = [r[0] for r in tx.exec('SELECT DISTINCT row_pos FROM rating_project_cells ORDER BY row_pos').fetchall()]
            cols = {r[0]: r[1] for r in tx.exec('SELECT pos,name FROM rating_project_columns ORDER BY pos').fetchall()}
            if rows:
                _record_project_approvals(tx, {'username': 'миграция', 'display_name': 'Ранее внесённые оценки'},
                                          [{'row': rp, 'change': 'строка добавлена'} for rp in rows], cols, {})
            tx.exec('INSERT INTO settings(key,value) VALUES (?,?)', (key, '1'))



def _approval_cols(tx):
    return {str(cp): name for cp, name in tx.exec(
        'SELECT pos,name FROM rating_project_columns ORDER BY pos').fetchall()}


def _approval_audit(tx, actor, action, details):
    actor = actor or {}
    details = dict(details, actor_name=actor.get('display_name') or actor.get('username') or 'автоматически')
    encoded = json.dumps(details, ensure_ascii=False)
    tx.exec('INSERT INTO rating_approval_audit(ts,actor_id,action,details_json) VALUES (?,?,?,?)',
            (_now(), str(actor.get('id') or ''), action, encoded))
    tx.exec('INSERT INTO audit_log(ts,user_id,username,kind,entity,entity_id,details) VALUES (?,?,?,?,?,?,?)',
            (_now(), actor.get('id'), actor.get('username') or 'автоматически', action,
             'rating_approval', str(details.get('id') or ''), encoded))


def _approval_version(tx, version):
    # Acquire the SQLite writer lock before reading any optimistic state.
    tx.exec('UPDATE rating_state SET version=version WHERE id=1')
    row = tx.exec('SELECT version FROM rating_state WHERE id=1').fetchone()
    if version is None or not row or str(version) != str(row[0]):
        raise EditConflict()
    return row[0]


def _approval_schema(tx, aid, cols):
    row = tx.exec('SELECT columns_json FROM rating_approval_schemas WHERE approval_id=?', (aid,)).fetchone()
    if not row or _jload(row[0]) != cols:
        raise EditConflict()


def _replace_project_row(tx, rp, vals):
    tx.exec('DELETE FROM rating_project_cells WHERE row_pos=?', (rp,))
    if vals is not None:
        for cp, value in vals.items():
            tx.exec('INSERT INTO rating_project_cells(row_pos,col_pos,value) VALUES (?,?,?)',
                    (rp, int(cp), json.dumps(value, ensure_ascii=False)))
    else:
        tx.exec('DELETE FROM rating_task_links WHERE row_pos=?', (rp,))


def _finish_approval_write(tx, actor, version, old_points):
    _sync_quarters(tx)
    _recalc(tx, emptied=old_points)
    tx.exec('UPDATE rating_state SET projects_total=(SELECT COUNT(DISTINCT row_pos) '
            'FROM rating_project_cells), version=?, edited_at=?, edited_by=? WHERE id=1',
            (version + 1, _now(), (actor or {}).get('username', '')))


def _decision_message(decision, labels, reason=''):
    """One notification per author: a bulk decision must not flood the bell."""
    labels = [str(x or 'запись') for x in labels]
    tail = ('. Причина: ' + reason) if decision == 'reject' else ''
    if len(labels) == 1:
        return ('Ваша запись согласована: ' if decision == 'approve' else 'Ваша запись отклонена: ') + labels[0] + tail
    shown = ', '.join(labels[:3]) + (' и ещё %d' % (len(labels) - 3) if len(labels) > 3 else '')
    head = ('Согласовано' if decision == 'approve' else 'Отклонено') + ' ваших записей: %d' % len(labels)
    return head + tail + ' (' + shown + ')'


def _decide_project_approvals(db, actor, body):
    ids = body.get('ids')
    if not isinstance(ids, list) or not ids or any(isinstance(x, bool) for x in ids):
        raise ValueError('Не выбраны записи')
    ids = [_int(x, 'номер согласования') for x in ids]
    if len(set(ids)) != len(ids):
        raise ValueError('Повторяющиеся записи')
    decision = body.get('decision')
    reason = str(body.get('reason') or '').strip()
    if decision not in ('approve', 'reject') or (decision == 'reject' and not reason):
        raise ValueError('Укажите решение и причину отклонения')
    with db.transaction() as tx:
        version = _approval_version(tx, body.get('version'))
        cols = _approval_cols(tx)
        records = []
        for aid in ids:
            cur = tx.exec("SELECT * FROM rating_approvals WHERE id=? AND kind='projects' AND status='pending'", (aid,))
            row = cur.fetchone()
            if row is None:
                raise EditConflict()
            rec = dict(zip([d[0] for d in cur.description], row))
            _approval_schema(tx, aid, cols)
            expected = _jload(rec['after_json'])
            current = _project_row_values(tx, rec['row_pos']) or None
            if current != expected:
                raise EditConflict()
            records.append(rec)
        old_points = set(_points(*_tx_projects(tx), _bank_list(tx))[0])
        import audit_map_import as amap
        by_author, completed = {}, []
        # Порядок как в таблице (row_pos), а не как прислал клиент: очередь в UI идёт от новых к старым.
        for rec in sorted(records, key=lambda r: (r['row_pos'], r['id'])):
            rp, aid = rec['row_pos'], rec['id']
            if decision == 'approve':
                after = _jload(rec['after_json'])
                if after is None:
                    tx.exec('DELETE FROM rating_project_published WHERE row_pos=?', (rp,))
                else:
                    tx.exec('INSERT OR REPLACE INTO rating_project_published '
                            '(row_pos,values_json,columns_json,approval_id) VALUES (?,?,?,?)',
                            (rp, json.dumps(after, ensure_ascii=False), json.dumps(cols, ensure_ascii=False), aid))
                # v1.25: оценки согласованы — проверки этой строки в «Оценка ТБ» -> «Завершено», уходят из карты
                completed.extend(amap.complete_after_approval(tx, rp, after))
            elif rec['action'] == 'delete':
                # отклонено удаление: строка возвращается в последней согласованной версии
                published = tx.exec('SELECT values_json,columns_json FROM rating_project_published WHERE row_pos=?', (rp,)).fetchone()
                if published and _jload(published[1]) != cols:
                    raise EditConflict()
                _replace_project_row(tx, rp, _jload(published[0]) if published else None)
            # v1.23: отклонённая новая запись или правка остаётся в таблице со статусом «Не согласовано»:
            # автор правит или удаляет её, правка снова уходит на согласование; в баллы и публичный вид
            # идёт последняя согласованная версия (_rejected_published)
            tx.exec('UPDATE rating_approvals SET status=?,decided_by=?,decided_at=?,reason=? WHERE id=?',
                    ('approved' if decision == 'approve' else 'rejected',
                     actor.get('display_name') or actor.get('username') or '', _now(),
                     reason if decision == 'reject' else '', aid))
            if rec['author_id']:
                by_author.setdefault(rec['author_id'], []).append(rec['label'])
        for author_id, labels in by_author.items():
            _notify_approval(tx, [author_id], actor, 'rating_' + ('approved' if decision == 'approve' else 'rejected'),
                             _decision_message(decision, labels, reason))
        _finish_approval_write(tx, actor, version, old_points)
        _approval_audit(tx, actor, decision, {'ids': ids, 'reason': reason, 'completed_tasks': completed, 'records': [{'id': r['id'], 'author_id': r['author_id'], 'before': _jload(r['before_json']), 'after': _jload(r['after_json'])} for r in records]})
    _CACHE.update(key=None, data=None)
    if completed and hasattr(db, '_invalidate_cache'):
        db._invalidate_cache()
    return {'success': True, 'decision': decision, 'done': ids, 'count': len(ids), 'version': str(version + 1),
            'completed_tasks': completed}


def _resubmit_project_approval(db, actor, body):
    aid = _int(body.get('id'), 'номер согласования')
    with db.transaction() as tx:
        version = _approval_version(tx, body.get('version'))
        cur = tx.exec("SELECT * FROM rating_approvals WHERE id=? AND kind='projects' AND status='rejected'", (aid,))
        row = cur.fetchone()
        if row is None:
            raise EditConflict()
        rec = dict(zip([d[0] for d in cur.description], row))
        if str(rec['author_id']) != str(actor.get('id')):
            raise PermissionError('Черновик принадлежит другому пользователю')
        cols = _approval_cols(tx)
        _approval_schema(tx, aid, cols)
        rp = rec['row_pos']
        if tx.exec("SELECT 1 FROM rating_approvals WHERE row_pos=? AND status='pending' AND kind='projects'", (rp,)).fetchone():
            raise EditConflict()
        # A newer decision/edit on the same stable row invalidates an old draft.
        if tx.exec("SELECT 1 FROM rating_approvals WHERE row_pos=? AND kind='projects' AND id>? AND status NOT IN ('superseded','resubmitted')", (rp, aid)).fetchone():
            raise EditConflict()
        pub = tx.exec('SELECT values_json,columns_json FROM rating_project_published WHERE row_pos=?', (rp,)).fetchone()
        if pub and _jload(pub[1]) != cols:
            raise EditConflict()
        before = _jload(pub[0]) if pub else None
        current = _project_row_values(tx, rp) or None
        if current != before and current != _jload(rec['after_json']):  # до v1.23 черновик снимался из таблицы
            raise EditConflict()
        after = body['after'] if 'after' in body else _jload(rec['after_json'])
        if rec['action'] == 'delete':
            if after is not None:
                raise ValueError('Для удаления after должен быть null')
        else:
            if not isinstance(after, dict) or not after or any(k not in cols for k in after):
                raise ValueError('Некорректные столбцы черновика')
            choices = project_choices(tx)
            after = {k: validate_project_choice(cols[k], normalize_project_value(cols[k], _edit_cell(v)), choices)
                     for k, v in after.items()}
            after = {k: after.get(k) for k in cols}
        old_points = set(_points(*_tx_projects(tx), _bank_list(tx))[0])
        _replace_project_row(tx, rp, after)
        tx.exec("UPDATE rating_approvals SET status='resubmitted' WHERE id=?", (aid,))
        old = {(rp, int(k)): v for k, v in (before or {}).items()}
        change = 'строка удалена' if after is None else ('строка добавлена' if before is None else None)
        changes = [{'row': rp, 'change': change}] if change else [{'row': rp, 'column': ''}]
        _record_project_approvals(tx, actor, changes, {int(k): v for k, v in cols.items()}, old)
        _finish_approval_write(tx, actor, version, old_points)
        _approval_audit(tx, actor, 'resubmit', {'id': aid, 'row_pos': rp})
    _CACHE.update(key=None, data=None)
    return {'success': True, 'version': str(version + 1), 'changes': 1}


def _jload(txt, default=None):
    try:
        v = json.loads(txt) if txt else default
    except Exception:
        v = default
    return v


def _project_row_values(tx, rp):
    out = {}
    for cp, v in tx.exec('SELECT col_pos, value FROM rating_project_cells WHERE row_pos=?', (rp,)).fetchall():
        try:
            out[str(cp)] = json.loads(v)
        except Exception:
            out[str(cp)] = v
    return out


def _project_row_label(cols, vals):
    v = vals or {}
    for cp, name in cols.items():
        if 'назван' in _norm(name):
            x = v.get(str(cp))
            if x not in (None, ''):
                return str(x)[:200]
    for cp in sorted(cols):
        x = v.get(str(cp))
        if x not in (None, ''):
            return str(x)[:120]
    return 'Строка таблицы проектов'


def _approval_changes(cols, before, after):
    out = []
    keys = set((before or {}).keys()) | set((after or {}).keys())
    for k in sorted(keys, key=lambda x: int(x) if str(x).isdigit() else 0):
        b = (before or {}).get(k)
        a = (after or {}).get(k)
        if (None if b in ('', None) else b) != (None if a in ('', None) else a):
            out.append({'col': cols.get(int(k)) if str(k).isdigit() else k, 'old': b, 'new': a})
    return out


def _notify_approval(tx, to_ids, from_user, kind, message):
    for uid in to_ids:
        tx.exec('INSERT INTO notifications (ts,to_user_id,from_user_id,from_username,kind,message,status) VALUES (?,?,?,?,?,?,?)',
                (_now(), uid, (from_user or {}).get('id'), (from_user or {}).get('username', ''), kind, message[:500], 'new'))


def _superadmin_ids(tx, exclude=None):
    rows = tx.exec("SELECT id FROM users WHERE role='superadmin' AND COALESCE(is_active,1)=1").fetchall()
    return [r[0] for r in rows if str(r[0]) != str(exclude)]


def _record_project_approvals(tx, actor, changes, cols, old):
    actor = actor or {'username': 'автоматически'}
    added = {c['row'] for c in changes if c.get('change') == 'строка добавлена'}
    deleted = {c['row'] for c in changes if c.get('change') == 'строка удалена'}
    touched = added | deleted | {c['row'] for c in changes if 'column' in c}
    schema = {str(k): v for k, v in cols.items()}
    created = 0
    for rp in sorted(touched):
        cur = tx.exec("SELECT id,before_json,action FROM rating_approvals WHERE kind='projects' AND status='pending' AND row_pos=? ORDER BY id DESC", (rp,)).fetchone()
        pub = tx.exec('SELECT values_json FROM rating_project_published WHERE row_pos=?', (rp,)).fetchone()
        before = _jload(pub[0]) if pub else None
        action = 'delete' if rp in deleted else ('add' if rp in added or before is None or (cur and cur[2] == 'add') else 'edit')
        after = None if rp in deleted else _project_row_values(tx, rp)
        tx.exec("UPDATE rating_approvals SET status='superseded' WHERE kind='projects' AND status='pending' AND row_pos=?", (rp,))
        # правка или удаление строки «Не согласовано» заменяет отклонённый черновик
        tx.exec("UPDATE rating_approvals SET status='resubmitted' WHERE kind='projects' AND status='rejected' AND row_pos=?", (rp,))
        if action == 'delete' and before is None:
            # строка не публиковалась (новая или отклонённая): удалять из публичного вида нечего
            _approval_audit(tx, actor, 'cancel_add', {'row_pos': rp, 'superseded': cur[0] if cur else None})
            continue
        created += 1
        label = _project_row_label(cols, after if after is not None else before)
        cursor = tx.exec("INSERT INTO rating_approvals(ts,kind,row_pos,action,status,author_id,author_name,label,changes_json,before_json,after_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (_now(), 'projects', rp, action, 'pending', str(actor.get('id') or ''),
                         actor.get('display_name') or actor.get('username') or '', label,
                         json.dumps(_approval_changes(cols, before, after), ensure_ascii=False),
                         json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False)))
        aid = cursor.lastrowid
        tx.exec('INSERT INTO rating_approval_schemas(approval_id,columns_json) VALUES (?,?)', (aid, json.dumps(schema, ensure_ascii=False)))
        _approval_audit(tx, actor, 'pending', {'id': aid, 'row_pos': rp, 'before': before, 'after': after, 'superseded': cur[0] if cur else None})
    if created:
        _notify_approval(tx, _superadmin_ids(tx, exclude=actor.get('id')), actor, 'rating_pending',
                         'На согласовании записей: %d' % created)


def _approvals_payload(db, u):
    role = (u or {}).get('role')
    rows = db.query("SELECT * FROM rating_approvals WHERE kind='projects' ORDER BY id DESC")
    pending, rejected, by_row = [], [], {}
    for r in rows:
        rec = {'id': r['id'], 'ts': _fmt_ts(r['ts']), 'row_pos': r['row_pos'], 'action': r['action'],
               'author': r['author_name'] or '', 'author_id': r['author_id'] or '',
               'label': r['label'] or '', 'status': r['status'], 'changes': _jload(r['changes_json'], []),
               'before': _jload(r['before_json']), 'after': _jload(r['after_json']),
               'reason': r['reason'] or '', 'decided_by': r['decided_by'] or '',
               'decided_at': _fmt_ts(r['decided_at'] or '')}
        own = str(r['author_id']) == str((u or {}).get('id'))
        rec['own'] = own
        if r['status'] == 'pending':
            if role in ('admin', 'superadmin'):
                pending.append(rec)
            by_row.setdefault(str(r['row_pos']), rec)
        elif r['status'] == 'rejected':
            if own:
                # черновик в таблице (v1.23) или снят из неё отклонением до v1.23 (тогда — кнопка «Черновик»)
                cur = {str(c['col_pos']): _jload(c['value']) for c in db.query(
                    'SELECT col_pos, value FROM rating_project_cells WHERE row_pos=?', (r['row_pos'],))}
                rec['in_table'] = r['action'] == 'delete' or (cur or None) == rec['after']
                rejected.append(rec)
            by_row.setdefault(str(r['row_pos']), rec)
        elif r['status'] == 'approved':
            by_row.setdefault(str(r['row_pos']), rec)
    return {'pending': pending, 'rejected': rejected,
            'count': sum(r['status'] == 'pending' for r in rows),
            'can_approve': role == 'superadmin', 'by_row': by_row}


def _published_choices(columns, rows):
    # Never mine dropdown options from draft cells; that leaks pending metadata.
    from rating_values import CANONICAL, project_field
    choices = {field: list(values) for field, values in CANONICAL.items()}
    for row in rows:
        for cp, name in enumerate(columns):
            field = project_field(name)
            value = row[cp] if cp < len(row) else None
            if field and isinstance(value, str) and value.strip() and value not in choices[field]:
                choices[field].append(value)
    return choices


def _guest_view(db, data):
    """Fail closed: build all public projects and scores solely from approved snapshots."""
    data = copy.deepcopy(data)
    columns = (data.get('projects') or {}).get('columns') or []
    schema = {str(r['pos']): r['name'] for r in db.query('SELECT pos,name FROM rating_project_columns ORDER BY pos')}
    rows, positions = [], []
    for record in db.query('SELECT * FROM rating_project_published ORDER BY row_pos'):
        if _jload(record['columns_json']) != schema:
            continue
        values = _jload(record['values_json'])
        if not isinstance(values, dict):
            continue
        rows.append([normalize_project_value(name, values.get(cp)) for cp, name in schema.items()])
        positions.append(record['row_pos'])
    banks = data.get('banks') or []
    points, error = _points(columns, rows, banks)
    public_rows = []
    for pos, bank in enumerate(banks):
        values = []
        for quarter in data.get('quarters') or []:
            coef = _coef({b: v for b, v in (data.get('staff', {}).get(quarter) or {}).items() if b in banks})
            total = (points.get(_norm(quarter)) or {}).get('banks', {}).get(bank, 0.0)
            values.append(total * coef[bank] if bank in coef else 0.0)
        public_rows.append({'pos': pos, 'bank': bank, 'values': values})
    data['_points_rows'] = rows
    data.update(projects={'columns': columns, 'rows': rows, 'row_pos': positions,
                          'total': len(rows), 'error': '', 'choices': _published_choices(columns, rows)},
                rows=public_rows, points=points, points_error=error)
    return data


def _direction_view(data, direction):
    """v1.21: рейтинг ТБ по фильтру направления — dir_rows рядом с общими rows (rows, points и окно правки
    численности остаются общими). Для кварталов с проектами: сумма баллов ТБ с долями строк (_dir_share) ×
    тот же штатный коэффициент квартала по общей численности ТБ. Итог квартала без строк в таблице проектов
    (значение из файла) по направлениям не делится известным образом: каждому направлению — 50 %.
    Сумма «Корпоративное» + «Розничное» равна общему рейтингу. Кеш _load не изменяется."""
    if direction not in DIRECTIONS:
        return data
    proj = data.get('projects') or {}
    banks = data.get('banks') or []
    quarters = data.get('quarters') or []
    staff = data.get('staff') or {}
    prow = data['_points_rows'] if '_points_rows' in data else (proj.get('rows') or [])
    points, _err = _points(proj.get('columns') or [], prow, banks, direction)
    coefs = [_coef({b: v for b, v in (staff.get(q) or {}).items() if b in banks}) for q in quarters]
    dir_rows = []
    for r in data.get('rows') or []:
        values = []
        for qi, q in enumerate(quarters):
            stored = r['values'][qi] if qi < len(r['values']) else None
            pq = points.get(_norm(q))
            if pq is None:
                v = stored * 0.5 if isinstance(stored, (int, float)) else stored
            elif r['bank'] in coefs[qi]:
                v = (pq['banks'].get(r['bank']) or 0.0) * coefs[qi][r['bank']]
            else:
                v = None if stored is None else 0.0
            values.append(v)
        dir_rows.append({'pos': r.get('pos'), 'bank': r['bank'], 'values': values})
    out = dict(data)
    out.update(direction=direction, dir_rows=dir_rows)
    return out


def _cols(db_or_tx, table):
    q = 'PRAGMA table_info(' + table + ')'
    if hasattr(db_or_tx, 'query'):
        return {r['name'] for r in db_or_tx.query(q)}
    return {r[1] for r in db_or_tx.exec(q).fetchall()}


def _preserve_approved(tx):
    """Сохранить флаги approved перед перезаписью rating_quarters."""
    if 'approved' not in _cols(tx, 'rating_quarters'):
        return {}
    rows = tx.exec('SELECT name, approved FROM rating_quarters').fetchall()
    return {r[0]: r[1] for r in rows}


def _restore_approved(tx, saved):
    """Восстановить флаги approved после INSERT rating_quarters."""
    if not saved or 'approved' not in _cols(tx, 'rating_quarters'):
        return
    for name, approved in saved.items():
        if approved:
            tx.exec('UPDATE rating_quarters SET approved=? WHERE name=?', (approved, name))


def _migrate(db):
    """v1.8: rating_load.norm («Загрузка нормативная»), rating_state.edited_at/edited_by.
    Столбцы добавляются в одной транзакции (два сервера на общей БД не добавят их дважды);
    norm заполняется из архивного файла активной загрузки."""
    if 'norm' in _cols(db, 'rating_load') and 'edited_at' in _cols(db, 'rating_state'):
        return
    _backup_before_schema(db, 'before_rating_v18')
    with db.transaction() as tx:
        if 'norm' not in _cols(tx, 'rating_load'):
            tx.exec('ALTER TABLE rating_load ADD COLUMN norm REAL')
        have = _cols(tx, 'rating_state')
        for c in ('edited_at', 'edited_by'):
            if c not in have:
                tx.exec("ALTER TABLE rating_state ADD COLUMN " + c + " TEXT DEFAULT ''")
        row = tx.exec('SELECT u.content FROM rating_state s JOIN rating_uploads u ON u.id = s.upload_id '
                      'WHERE s.id=1').fetchone()
        if row:
            try:
                rows = (((_parse(bytes(row[0])).get('load') or {}).get('data')) or {}).get('rows') or []
                n = tx.exec('SELECT COUNT(*) FROM rating_load').fetchone()[0]
                if n == len(rows):
                    for i, r in enumerate(rows):
                        tx.exec('UPDATE rating_load SET norm=? WHERE pos=?', (r.get('norm'), i))
                    tx.exec('UPDATE rating_state SET version=version+1 WHERE id=1')
            except Exception as e:
                print('[rating] «Загрузка нормативная» из архива не заполнена: %s' % e)
    with _LOCK:
        _CACHE['key'] = None
        _CACHE['data'] = None
    print('[rating] таблицы рейтинга обновлены до v1.8')


def _migrate_19(db):
    """v1.9: численность по кварталам (rating_staff), выбранные элементы загрузки (rating_uploads.parts),
    имя листа проектов (rating_state.projects_sheet). Существующим кварталам проставляется DEFAULT_STAFF."""
    have = {r['name'] for r in db.query("SELECT name FROM sqlite_master WHERE type='table'")}
    if ('rating_staff' in have and 'parts' in _cols(db, 'rating_uploads')
            and 'projects_sheet' in _cols(db, 'rating_state')):
        return
    _backup_before_schema(db, 'before_rating_v19')
    with db.transaction() as tx:
        tx.exec(_STAFF_SQL)
        if 'parts' not in _cols(tx, 'rating_uploads'):
            tx.exec("ALTER TABLE rating_uploads ADD COLUMN parts TEXT DEFAULT ''")
        if 'projects_sheet' not in _cols(tx, 'rating_state'):
            tx.exec("ALTER TABLE rating_state ADD COLUMN projects_sheet TEXT DEFAULT ''")
        if _fill_staff(tx):
            tx.exec('UPDATE rating_state SET version=version+1 WHERE id=1 AND upload_id IS NOT NULL')
    with _LOCK:
        _CACHE['key'] = None
        _CACHE['data'] = None
    print('[rating] таблицы рейтинга обновлены до v1.9 (численность по кварталам)')


def _migrate_110(db):
    """v1.10: рейтинг всегда считается по формуле — один раз пересчитать сохранённые итоги."""
    if db.get_setting(CALC_SETTING):
        return
    with db.transaction() as tx:
        if tx.exec('SELECT value FROM settings WHERE key=?', (CALC_SETTING,)).fetchone():
            return
        if _recalc(tx):
            tx.exec('UPDATE rating_state SET version=version+1 WHERE id=1')
        tx.exec('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', (CALC_SETTING, '1'))
    with _LOCK:
        _CACHE['key'] = None
        _CACHE['data'] = None


def _bank_list(tx):
    return [r[0] for r in tx.exec('SELECT bank FROM rating_scores GROUP BY row_pos ORDER BY row_pos').fetchall()]


def _fill_staff(tx, base=None):
    """Каждому кварталу рейтинга — численность каждого банка. Квартал без записей получает численность
    ближайшего более нового квартала (нет — более старого); если записей нет совсем — base (лист «Штат»)
    или DEFAULT_STAFF. Существующие записи не меняются. Возвращает число добавленных записей."""
    quarters = [r[0] for r in tx.exec('SELECT name FROM rating_quarters ORDER BY pos').fetchall()]
    banks = _bank_list(tx)
    have = {}
    for q, b, v in tx.exec('SELECT quarter, bank, value FROM rating_staff').fetchall():
        have.setdefault(q, {})[b] = v
    fb = {_norm(b): v for b, v in DEFAULT_STAFF}
    fb.update({_norm(b): v for b, v in (base or {}).items()})
    n = 0
    for i, q in enumerate(quarters):
        cur = have.setdefault(q, {})
        tpl = None
        if not cur:
            for j in list(range(i - 1, -1, -1)) + list(range(i + 1, len(quarters))):
                if have.get(quarters[j]):
                    tpl = have[quarters[j]]
                    break
        for b in banks:
            if b in cur:
                continue
            v = tpl.get(b) if tpl is not None else fb.get(_norm(b))
            tx.exec('INSERT OR REPLACE INTO rating_staff (quarter, bank, value) VALUES (?,?,?)', (q, b, v))
            cur[b] = v
            n += 1
    return n


def _next_project_row(tx, count=0):
    tx.exec('CREATE TABLE IF NOT EXISTS rating_project_sequence (id INTEGER PRIMARY KEY, next_pos INTEGER NOT NULL)')
    mx = tx.exec('SELECT MAX(row_pos) FROM rating_project_cells').fetchone()[0]
    linked = tx.exec('SELECT MAX(row_pos) FROM rating_task_links').fetchone()[0]
    saved = tx.exec('SELECT next_pos FROM rating_project_sequence WHERE id=1').fetchone()
    historical = tx.exec('SELECT MAX(row_pos) FROM rating_approvals').fetchone()[0]
    published = tx.exec('SELECT MAX(row_pos) FROM rating_project_published').fetchone()[0]
    start = max((mx + 1) if mx is not None else 0,
                (linked + 1) if linked is not None else 0, saved[0] if saved else 0,
                (historical + 1) if historical is not None else 0,
                (published + 1) if published is not None else 0)
    tx.exec('INSERT OR REPLACE INTO rating_project_sequence (id, next_pos) VALUES (1,?)', (start + count,))
    return start


def _write_data(tx, data, actor=None):
    # The pilot approves records, not changes to the shared table schema. Reject
    # an incompatible import before ANY writes so published snapshots/drafts keep
    # their meanings and can always be rejected/restored without data loss.
    incoming = data.get('projects')
    if incoming is not None:
        old_columns = [r[0] for r in tx.exec('SELECT name FROM rating_project_columns ORDER BY pos').fetchall()]
        incoming_columns = incoming.get('columns') or []
        have_records = tx.exec('SELECT 1 FROM rating_project_published LIMIT 1').fetchone() or tx.exec(
            "SELECT 1 FROM rating_approvals WHERE kind='projects' AND status IN ('pending','rejected') LIMIT 1").fetchone()
        if have_records and old_columns != incoming_columns:
            raise ValueError('В тестовом согласовании нельзя менять структуру таблицы проектов при импорте. '
                             'Сохраните названия и порядок столбцов; записи и оценки можно менять.')
    approval_old = {(rp, cp): json.loads(v) for rp, cp, v in tx.exec(
        "SELECT row_pos,col_pos,value FROM rating_project_cells").fetchall()}
    """Заменяет в БД только элементы, которые есть в data (внутри транзакции).
    Возвращает поля rating_state для обновления (ошибки листов, число проектов, имя листа проектов)."""
    upd = {}
    old_points = {}
    if data.get('projects') is not None:
        tx.exec("UPDATE rating_approvals SET status='superseded' WHERE kind='projects' AND status='pending'")
        old_cols, old_rows = _tx_projects(tx)
        old_points, _ = _points(old_cols, old_rows, _bank_list(tx))
    sc = data.get('scores')
    if sc is not None:
        saved_approved = _preserve_approved(tx)
        tx.exec('DELETE FROM rating_quarters')
        tx.exec('DELETE FROM rating_scores')
        for qi, name in enumerate(sc['quarters']):
            tx.exec('INSERT INTO rating_quarters (pos, name) VALUES (?,?)', (qi, name))
        _restore_approved(tx, saved_approved)
        for ri, row in enumerate(sc['rows']):
            for qi, v in enumerate(row['values']):
                tx.exec('INSERT INTO rating_scores (row_pos, bank, quarter_pos, value) VALUES (?,?,?,?)',
                        (ri, row['bank'], qi, v))
    ld = data.get('load')
    if ld is not None:
        tx.exec('DELETE FROM rating_load')
        for i, r in enumerate(ld.get('rows') or []):
            tx.exec('INSERT INTO rating_load (pos, bank, lead, member, norm) VALUES (?,?,?,?,?)',
                    (i, r['bank'], r['lead'], r['member'], r.get('norm')))
        upd['load_error'] = ld.get('error') or ''
    pr = data.get('projects')
    if pr is not None:
        import audit_map_import as amap
        # Unique logical names retain identity; ambiguous or new rows receive fresh IDs.
        old_ids = [x[0] for x in tx.exec('SELECT DISTINCT row_pos FROM rating_project_cells ORDER BY row_pos').fetchall()]
        old_name_col = next((i for i, c in enumerate(old_cols) if _norm(c) == 'название проекта'), None)
        new_cols = pr.get('columns') or []
        new_rows = normalize_project_rows(new_cols, pr.get('rows') or [])
        new_name_col = next((i for i, c in enumerate(new_cols) if _norm(c) == 'название проекта'), None)

        def name_key(cells, cp):
            return amap.norm_name(cells[cp]) if cp is not None and cp < len(cells) else ''

        old_names, new_names = {}, {}
        for rp, cells in zip(old_ids, old_rows):
            old_names.setdefault(name_key(cells, old_name_col), []).append(rp)
        for cells in new_rows:
            key = name_key(cells, new_name_col)
            new_names[key] = new_names.get(key, 0) + 1
        base_row = _next_project_row(tx, len(new_rows))
        row_ids = []
        for ri, cells in enumerate(new_rows):
            key = name_key(cells, new_name_col)
            matches = old_names.get(key, [])
            row_ids.append(matches[0] if key and len(matches) == 1 and new_names[key] == 1 else base_row + ri)
        retained = set(row_ids) & set(old_ids)
        for tid, rp in tx.exec('SELECT task_id,row_pos FROM rating_task_links').fetchall():
            if rp not in retained:
                tx.exec('DELETE FROM rating_task_links WHERE task_id=?', (tid,))
            else:
                # Explicitly imported rows are now user-owned, never auto-deleted on status changes.
                tx.exec('UPDATE rating_task_links SET created=0 WHERE task_id=?', (tid,))
        tx.exec('DELETE FROM rating_project_columns')
        tx.exec('DELETE FROM rating_project_cells')
        for ci, name in enumerate(new_cols):
            tx.exec('INSERT INTO rating_project_columns (pos, name) VALUES (?,?)', (ci, name))
        for rp, cells in zip(row_ids, new_rows):
            for ci, v in enumerate(cells):
                if v is not None:
                    tx.exec('INSERT INTO rating_project_cells (row_pos, col_pos, value) VALUES (?,?,?)',
                            (rp, ci, json.dumps(v, ensure_ascii=False)))
        upd['projects_error'] = pr.get('error') or ''
        upd['projects_total'] = int(pr.get('total') or 0)
        if data.get('projects_sheet'):
            upd['projects_sheet'] = data['projects_sheet']
    stf = data.get('staff')
    if stf is not None:
        # лист «Штат»: численность по кварталам из таблицы «Квартал | банки», остальным кварталам — base
        banks = _bank_list(tx) or list(stf['base'])
        byq = {_norm(q): v for q, v in stf['by_quarter'].items()}
        for (q,) in tx.exec('SELECT name FROM rating_quarters ORDER BY pos').fetchall():
            src = {_norm(b): v for b, v in (byq.get(_norm(q)) or stf['base']).items()}
            for b in banks:
                if _norm(b) in src:
                    tx.exec('INSERT OR REPLACE INTO rating_staff (quarter, bank, value) VALUES (?,?,?)',
                            (q, b, src[_norm(b)]))
    _fill_staff(tx, (stf or {}).get('base'))
    _recalc(tx, emptied=set(old_points))
    if data.get('projects') is not None:
        cols = {cp: name for cp, name in tx.exec('SELECT pos,name FROM rating_project_columns').fetchall()}
        new = {(rp, cp): json.loads(v) for rp, cp, v in tx.exec('SELECT row_pos,col_pos,value FROM rating_project_cells').fetchall()}
        old_ids, new_ids = {r for r, c in approval_old}, {r for r, c in new}
        changes = [{'row': rp, 'change': 'строка добавлена'} for rp in new_ids - old_ids]
        changes += [{'row': rp, 'change': 'строка удалена'} for rp in old_ids - new_ids]
        changes += [{'row': rp, 'column': ''} for rp in old_ids & new_ids
                    if {c: v for (r, c), v in approval_old.items() if r == rp} != {c: v for (r, c), v in new.items() if r == rp}]
        _record_project_approvals(tx, actor, changes, cols, approval_old)
    return upd


def _activate_core(db, data, user, upload=None, upload_id=None, only_if_empty=False):
    """Одна транзакция: (новая запись архива) + замена элементов из data + version+1 + чистка архива.
    upload — dict для новой записи архива (parts — выбранные элементы); upload_id — уже существующая (откат).
    only_if_empty — для первичного импорта: ничего не делать, если данные уже есть (загружены или созданы
    вручную). Возвращает (upload_id, version) или None, если only_if_empty и данные уже есть."""
    uname = (user or {}).get('username', '') or ''
    full = all(k in data for k in ('scores', 'load', 'projects'))
    with db.transaction() as tx:
        stt = tx.exec('SELECT version, upload_id FROM rating_state WHERE id=1').fetchone()
        if only_if_empty and stt and (stt[1] is not None or stt[0]):
            return None
        if upload is not None:
            cur = tx.exec('INSERT INTO rating_uploads (file_name, size, sha256, uploaded_at, user_id, username, source, parts, content) '
                          'VALUES (?,?,?,?,?,?,?,?,?)',
                          (upload['file_name'], len(upload['content']), upload['sha256'], _now(),
                           str((user or {}).get('id') or ''), uname, upload.get('source', 'upload'),
                           json.dumps(upload['parts']) if upload.get('parts') else '', upload['content']))
            upload_id = cur.lastrowid
        upd = _write_data(tx, data, actor=user)
        version = (stt[0] if stt else 0) + 1
        upd.update(version=version, upload_id=upload_id, activated_at=_now(), activated_by=uname)
        if full:  # заменено всё — отметка о ручной правке больше не относится к данным
            upd.update(edited_at='', edited_by='')
        keys = sorted(upd)  # имена полей — из кода, не из запроса
        tx.exec('UPDATE rating_state SET ' + ', '.join(k + '=?' for k in keys) + ' WHERE id=1',
                tuple(upd[k] for k in keys))
        # архив: последние KEEP_UPLOADS загрузок, активная не удаляется никогда
        tx.exec('DELETE FROM rating_uploads WHERE id<>? AND id NOT IN '
                '(SELECT id FROM rating_uploads ORDER BY id DESC LIMIT ?)', (upload_id, KEEP_UPLOADS))
    with _LOCK:
        _CACHE['key'] = None
        _CACHE['data'] = None
    return upload_id, version


def _activate(db, data, user, upload=None, upload_id=None, only_if_empty=False):
    """_activate_core + v1.17: после загрузки Excel проверки карты снова связываются со строками таблицы
    проектов (по названию или добавлением), сохраняется версия графика нагрузки (численность могла измениться)."""
    res = _activate_core(db, data, user, upload, upload_id, only_if_empty)
    if res is not None:
        record_load(db, user, 'Загрузка Excel рейтинга')
        sync_tasks(db, user)
    return res


def _has_data(stt):
    """Данные есть, если что-то загружено или создано вручную (версия выросла правкой)."""
    return bool(stt) and (stt.get('upload_id') is not None or bool(stt.get('version')))


def _state(db):
    return db.query_one('SELECT s.version, s.upload_id, s.activated_at, s.activated_by, s.load_error, '
                        's.projects_error, s.projects_total, s.edited_at, s.edited_by, s.projects_sheet, u.file_name, u.uploaded_at, u.username '
                        'FROM rating_state s LEFT JOIN rating_uploads u ON u.id = s.upload_id WHERE s.id=1') or {}


def _read_db(db, stt):
    quarters = [r['name'] for r in db.query('SELECT name FROM rating_quarters ORDER BY pos')]
    rows, cur = [], None
    for r in db.query('SELECT row_pos, bank, quarter_pos, value FROM rating_scores ORDER BY row_pos, quarter_pos'):
        if cur is None or cur['pos'] != r['row_pos']:
            cur = {'pos': r['row_pos'], 'bank': r['bank'], 'values': [None] * len(quarters)}
            rows.append(cur)
        if r['quarter_pos'] < len(quarters):
            cur['values'][r['quarter_pos']] = r['value']
    rows = [{'pos': x['pos'], 'bank': x['bank'], 'values': x['values']} for x in rows]
    load_rows, seen, dups = [], set(), []
    for r in db.query('SELECT pos, bank, lead, member, norm FROM rating_load ORDER BY pos'):
        if r['bank'] in seen and r['bank'] not in dups:
            dups.append(r['bank'])
        seen.add(r['bank'])
        load_rows.append({'pos': r['pos'], 'bank': r['bank'], 'lead': r['lead'], 'member': r['member'], 'norm': r['norm']})
    cols = [r['name'] for r in db.query('SELECT name FROM rating_project_columns ORDER BY pos')]
    prow, ppos, cur_i = [], [], None
    for r in db.query('SELECT row_pos, col_pos, value FROM rating_project_cells ORDER BY row_pos, col_pos'):
        if cur_i != r['row_pos']:
            prow.append([None] * len(cols))
            cur_i = r['row_pos']
            ppos.append(cur_i)
        if r['col_pos'] < len(cols):
            prow[-1][r['col_pos']] = normalize_project_value(cols[r['col_pos']], json.loads(r['value']))
    perr = stt.get('projects_error') or ''
    banks = [x['bank'] for x in rows] or [b for b, _ in DEFAULT_STAFF]
    staff = {q: {} for q in quarters}
    for r in db.query('SELECT quarter, bank, value FROM rating_staff'):
        if r['quarter'] in staff:
            staff[r['quarter']][r['bank']] = r['value']
    prow_points = _points_rows(cols, prow, ppos, _rejected_published(lambda q, a=(): [_as_tuple(r) for r in db.query(q, a)]))
    points, points_error = _points(cols, prow_points, banks)
    return {'quarters': quarters, 'rows': rows, 'banks': banks, 'staff': staff, '_points_rows': prow_points,
            'points': points, 'points_error': points_error if cols else '',
            'default_staff': dict(DEFAULT_STAFF), 'projects_sheet': stt.get('projects_sheet') or '',
            'load': {'rows': load_rows, 'duplicates': dups, 'error': stt.get('load_error') or ''},
            'projects': {'columns': cols, 'rows': prow, 'row_pos': ppos,
                         'choices': project_choices(db, cols, prow),
                         'total': int(stt.get('projects_total') or 0), 'error': perr},
            'version': str(stt['version']), 'updated_at': _fmt_ts(stt.get('activated_at')),
            'source_file': stt.get('file_name') or '', 'activated_by': stt.get('activated_by') or '',
            'edited_at': _fmt_ts(stt.get('edited_at')), 'edited_by': stt.get('edited_by') or ''}


def _staff_quarter(db, day):
    """Последний начавшийся период; будущая численность не подставляется."""
    periods = []
    for r in db.query('SELECT DISTINCT quarter AS name FROM rating_staff'):
        key = _season_key(r['name'])
        if key is not None:
            year, season = divmod(key, 4)
            try:
                start = date(year - 1, 12, 1) if season == 0 else date(year, season * 3, 1)
            except ValueError:
                continue
            periods.append((start, r['name']))
    past = [p for p in periods if p[0] <= day]
    return max(past)[1] if past else ''


def _map_load(db, details=False, as_of=None, direction='all'):
    import audit_map_import as amap
    day = amap.load_date(as_of)
    dir_filter = str(direction or 'all').lower()
    if dir_filter not in ('all', 'corp', 'retail'):
        dir_filter = 'all'
    metadata = {'load_as_of': day.isoformat(), 'load_max_date': amap.samara_today().isoformat(), 'load_direction': dir_filter}
    try:
        c = amap.calc_load(db, day, direction=dir_filter)
        banks = list(amap.tb_banks.ABBRS)
    except Exception as e:
        print('[rating] map load: %s: %s' % (type(e).__name__, e))
        return dict(metadata, rows=[], source='map', error='Не удалось посчитать нагрузку по карте проверок')
    quarter = _staff_quarter(db, day)
    staff = {r['bank']: r['value'] for r in db.query(
        'SELECT bank, value FROM rating_staff WHERE quarter=?', (quarter,))}
    banks += sorted(b for b in c['total'] if b not in banks)
    capacity = {}
    dirs = ('retail', 'corp') if dir_filter == 'all' else (dir_filter,)
    for dep in db.query('SELECT * FROM departments ORDER BY id'):
        abbr = amap.tb_banks.dep_abbr(dep)
        terms = []
        missing = False
        for direction_item in dirs:
            count, coef = dep.get('headcount_' + direction_item), dep.get('expert_coef_' + direction_item)
            if isinstance(count, (int, float)) and count >= 0:
                if count == 0:
                    continue
                if isinstance(coef, (int, float)) and coef >= 0:
                    terms.append(count * coef)
                else:
                    missing = True
        if abbr and abbr not in capacity:
            capacity[abbr] = sum(terms) if terms and not missing else None
    rows = []
    for i, bank in enumerate(banks):
        total, lead = c['total'].get(bank, 0.0), c['lead'].get(bank, 0.0)
        n = staff.get(bank)
        norm = total / n if isinstance(n, (int, float)) and n > 0 else None
        rows.append({'pos': i, 'bank': bank, 'lead': round(lead, 6),
                     'member': round(total - lead, 6), 'norm': norm, 'capacity': capacity.get(bank)})
    out = dict(metadata, rows=rows, capacity=capacity, source='map', tasks=c['tasks'], quarter=quarter, direction=dir_filter)
    if details:
        out.update(items=c.get('items') or [], staff=staff, coef=dict(amap.LOAD_COEF))
    return out


# ---------------- v1.17: проверки карты -> «Таблица текущих проектов» ----------------
SYNC_SIG = 'rating.map_sync_sig'
LOAD_KEEP = 1000   # сколько версий графика нагрузки хранится


def _sync_sig(want):
    return hashlib.sha1(json.dumps(sorted((k, v.get('eligible'), v.get('values')) for k, v in want.items()),
                                   ensure_ascii=False, default=str).encode('utf-8')).hexdigest()


def sync_tasks(db, user=None, only_if_changed=False):
    """Строки «Таблицы текущих проектов» по проверкам карты (audit_map_import.rating_rows):
      полностью завершённая проверка (карта «Завершено», трекер done) с баллами и обязательными полями -> своя строка;
      строка ищется по связи rating_task_links, иначе по названию проекта (строка из Excel связывается, не дублируется),
      иначе добавляется в конец таблицы. Проверка вышла из этих статусов или удалена -> строка, добавленная трекером,
      удаляется (строка из Excel только отвязывается). Изменения — через _edit: версия рейтинга растёт, рейтинг
      пересчитывается по формуле (_recalc), кварталы добавляются (_sync_quarters).
    -> {'changes': n} или {'skipped': причина}"""
    import audit_map_import as amap
    try:
        want = amap.rating_rows(db)
    except Exception as e:
        print('[rating] sync: %s: %s' % (type(e).__name__, e))
        return {'skipped': 'error'}
    sig = _sync_sig(want)
    if only_if_changed and db.get_setting(SYNC_SIG) == sig:
        return {'skipped': 'same'}
    for _try in range(3):
        stt = _state(db)
        if not _has_data(stt):
            return {'skipped': 'no_data'}
        cols = {r['pos']: r['name'] for r in db.query('SELECT pos, name FROM rating_project_columns')}
        if not cols:
            return {'skipped': 'no_columns'}
        npos = {_norm(n): p for p, n in cols.items()}
        cells = {}
        for r in db.query('SELECT row_pos, col_pos, value FROM rating_project_cells'):
            cells.setdefault(r['row_pos'], {})[r['col_pos']] = json.loads(r['value'])
        links = {r['task_id']: (r['row_pos'], r['created']) for r in
                 db.query('SELECT task_id, row_pos, created FROM rating_task_links')}
        name_col, no_col = npos.get('название проекта'), npos.get(_norm(ORDER_COL))
        linked = {rp for rp, _ in links.values() if rp in cells}
        by_name = {}
        if name_col is not None:
            for rp in sorted(cells):
                if rp not in linked:
                    by_name.setdefault(amap.norm_name(cells[rp].get(name_col) or ''), rp)
        nums = [n for n in (_num(c.get(no_col)) for c in cells.values()) if n is not None] if no_col is not None else []
        next_no = int(max(nums)) + 1 if nums else len(cells) + 1
        items, new_rows, new_tids, deleted, link_set, link_del = [], [], [], [], {}, []
        for tid in sorted(set(want) | set(links)):
            w = want.get(tid) or {'eligible': False, 'name': '', 'values': {}}
            ln = links.get(tid)
            if ln and ln[0] not in cells:
                link_del.append(tid)
                ln = None
            if not w['eligible']:
                if w.get('eval'):
                    continue  # v1.25: проверка в «Оценка ТБ» ждёт согласования оценок — строку и связь не трогаем
                if ln:
                    if ln[1]:
                        deleted.append(ln[0])
                    link_del.append(tid)
                continue
            vals = {npos[_norm(k)]: _edit_cell(v) for k, v in w['values'].items() if _norm(k) in npos}
            if ln is None and name_col is not None:
                rp = by_name.pop(amap.norm_name(w['name']), None)
                if rp is not None:
                    ln = link_set[tid] = (rp, 0)
            if ln is None:
                if no_col is not None:
                    vals[no_col] = next_no
                    next_no += 1
                new_rows.append({str(cp): v for cp, v in vals.items()})
                new_tids.append(tid)
                continue
            for cp, v in vals.items():
                if cells[ln[0]].get(cp) != v:
                    items.append({'row': ln[0], 'col': cp, 'value': v})
        if not (items or new_rows or deleted or link_set or link_del):
            db.set_setting(SYNC_SIG, sig)
            return {'changes': 0}
        warnings = []

        def apply(tx):
            ch = _apply_projects(items, new_rows, warnings, deleted, actor=user)(tx) if (items or new_rows or deleted) else []
            for tid in link_del:
                tx.exec('DELETE FROM rating_task_links WHERE task_id=?', (tid,))
            for tid, (rp, cr) in link_set.items():
                tx.exec('INSERT OR REPLACE INTO rating_task_links (task_id, row_pos, created) VALUES (?,?,?)', (tid, rp, cr))
            added_rows = [x['row'] for x in ch if x.get('change') == 'строка добавлена']
            for rp, tid in zip(added_rows, new_tids):
                tx.exec('INSERT OR REPLACE INTO rating_task_links (task_id, row_pos, created) VALUES (?,?,1)', (tid, rp))
            return ch or [{'change': 'связь проверок со строками проектов'}]
        try:
            _ver, changes = _edit(db, user or {'username': 'карта проверок'}, stt['version'], apply)
        except EditConflict:
            continue
        except ValueError as e:
            print('[rating] sync: %s' % e)
            return {'skipped': 'error'}
        db.set_setting(SYNC_SIG, sig)
        if warnings:
            print('[rating] sync: кварталы не в рейтинге: %s' % ', '.join(warnings))
        return {'changes': len(changes), 'warnings': warnings}
    return {'skipped': 'conflict'}


# ---------------- v1.22: «Оценка ТБ» -> подсветка в таблице проектов; завершённые задачи -> выбор названия ----------------
EVAL_STAGE_COL = 'stage_оценка_тб_start'
EVAL_MAP_STATUS = 'оценка'
EVAL_MAP_STATUSES = (EVAL_MAP_STATUS, 'оценка тб')   # v1.25: «Статус АП» = «Оценка ТБ» (и «Оценка» старых файлов)


def _task_hints(db):
    """Подсказки для «Таблицы текущих проектов» (отдаются только admin/superadmin; v1.22).
    eval — проверки и прочие задачи, которые ждут оценки ТБ: не отменены (ни в трекере, ни в карте) и
      либо «Статус АП» карты = «Оценка ТБ» («Оценка» старых файлов), либо наступило начало этапа «Оценка ТБ»
      (stage_оценка_тб_start <= сегодня, Europe/Samara), либо по плану уже «Оценка ТБ» (этап «Запас»). v1.25: «Завершено»
      ставит согласование строки суперадмином — завершённые в eval не попадают, только в done. in_table/row_pos — строка проекта уже есть: связь
      rating_task_links или строка с тем же названием (amap.norm_name). Сначала задачи без строки.
    done — завершённые задачи (трекер done или карта «Завершено», не отменённые), которых ещё нет в таблице: список
      выбора в поле «Название проекта» новой строки, сначала завершённые позже. Ручной ввод названия не ограничен.
    -> {'eval': [...], 'done': [...], 'today': 'ГГГГ-ММ-ДД'}"""
    import audit_map_import as amap
    out = {'eval': [], 'done': [], 'today': ''}
    try:
        today = amap.samara_today().isoformat()
        out['today'] = today
        tcols = _cols(db, 'tasks')
        from db import TASK_STAGE_COLS
        want = ('id', 'name', 'status', 'task_kind', 'task_type', 'pocket', 'completed_at', 'deadline', 'map_status',
                EVAL_STAGE_COL) + tuple(c for c in TASK_STAGE_COLS if c != EVAL_STAGE_COL)
        sel = ', '.join(('"%s"' % c) if c in tcols else ("'' AS \"%s\"" % c) for c in want)
        tasks = db.query('SELECT ' + sel + ' FROM tasks')
        name_col = next((r['pos'] for r in db.query('SELECT pos, name FROM rating_project_columns')
                         if _norm(r['name']) == 'название проекта'), None)
        exist = {r['row_pos'] for r in db.query('SELECT DISTINCT row_pos FROM rating_project_cells')}
        by_name = {}
        if name_col is not None:
            for r in db.query('SELECT row_pos, value FROM rating_project_cells WHERE col_pos=? ORDER BY row_pos',
                              (name_col,)):
                try:
                    v = json.loads(r['value'])
                except (TypeError, ValueError):
                    v = r['value']
                k = amap.norm_name('' if v is None else str(v))
                if k:
                    by_name.setdefault(k, r['row_pos'])
        links = {r['task_id']: r['row_pos'] for r in db.query('SELECT task_id, row_pos FROM rating_task_links')
                 if r['row_pos'] in exist}
        for t in tasks:
            name = str(t['name'] or '').strip()
            if not name:
                continue
            status, ms = str(t['status'] or '').strip().lower(), _norm(t['map_status'])
            if status == 'cancelled' or ms in amap.STATUS_CANCEL:
                continue
            rp = links.get(t['id'])
            if rp is None:
                rp = by_name.get(amap.norm_name(name))
            tt = t['task_type'] or ''
            item = {'id': t['id'], 'name': name, 'kind': 'other' if (t['task_kind'] or '') == 'other' else 'audit',
                    'direction': 'К' if tt == 'корпоративная' else ('Р' if tt == 'розничная' else ''),
                    # карман — в написании справочника таблицы (синонимы rating_values); без нечёткого сопоставления
                    'pocket': normalize_project_value('Карман', str(t['pocket'] or '').strip())}
            done = status == 'done' or ms in amap.STATUS_DONE
            if done and rp is None:
                out['done'].append(dict(item, completed_at=str(t['completed_at'] or '')[:10]))
            if done:
                continue  # v1.25: «Завершено» = оценки согласованы суперадмином — проверка оценки больше не ждёт
            start, by_status = str(t[EVAL_STAGE_COL] or '')[:10], ms in EVAL_MAP_STATUSES
            # v1.25: по плану «Оценка ТБ» (наступил этап «Запас» или «Оценка ТБ») — проверка ждёт оценки
            by_plan = start and start <= today or amap.plan_status(t, today)[0] == amap.STATUS_EVAL
            dl = str(t['deadline'] or '')[:10]
            if by_status or by_plan:
                item.update(row_pos=rp, in_table=rp is not None, stage_start=start,
                            deadline=dl, reason='map' if by_status else 'stage')
                out['eval'].append(item)
        out['eval'].sort(key=lambda x: (x['in_table'], amap.norm_name(x['name'])))
        out['done'].sort(key=lambda x: x['completed_at'] or '', reverse=True)
    except Exception as e:
        print('[rating] task hints: %s: %s' % (type(e).__name__, e))
    return out


def _user_name(user):
    u = user or {}
    return str(u.get('full_name') or u.get('name') or u.get('display_name') or u.get('username') or '')


def record_load(db, user=None, reason=''):
    """Версия графика «Количество текущих проектов ТБ»: сохраняется, если значения изменились с прошлой версии.
    В версии — значения по банкам и слагаемые формулы (проверки, коэффициенты, численность) на тот момент."""
    try:
        L = _map_load(db, details=True)
        if L.get('error'):
            return None
        key = [[r['bank'], round(r['lead'], 6), round(r['member'], 6),
                None if r['norm'] is None else round(r['norm'], 6)] for r in L['rows']]
        h = hashlib.sha1(json.dumps([key, L.get('quarter')], ensure_ascii=False).encode('utf-8')).hexdigest()
        last = db.query_one('SELECT hash FROM rating_load_versions ORDER BY id DESC LIMIT 1')
        if last and last['hash'] == h:
            return None
        cur = db.exec('INSERT INTO rating_load_versions (ts, username, user_name, reason, hash, data) VALUES (?,?,?,?,?,?)',
                      (_now(), (user or {}).get('username', '') or '', _user_name(user), (reason or '')[:300], h,
                       json.dumps(L, ensure_ascii=False, default=str)))
        db.exec('DELETE FROM rating_load_versions WHERE id NOT IN (SELECT id FROM rating_load_versions ORDER BY id DESC LIMIT ?)',
                (LOAD_KEEP,))
        return True
    except Exception as e:
        print('[rating] load history: %s: %s' % (type(e).__name__, e))
        return None


def after_change(db, user=None, reason=''):
    """После правки карты/проверки: версия графика нагрузки, затем строки таблицы проектов."""
    record_load(db, user, reason)
    try:
        sync_tasks(db, user)
    except Exception as e:
        print('[rating] sync: %s: %s' % (type(e).__name__, e))


def _load(db, force=False):
    """Данные активной загрузки из БД с кешем в памяти по номеру версии.
    force=True (кнопка «Обновить») перечитывает БД мимо кеша, но не чаще FORCE_MIN_GAP.
    ValueError — данных ещё нет."""
    stt = _state(db)
    if not _has_data(stt):
        raise ValueError(NO_DATA_MSG)
    key = stt['version']
    with _LOCK:
        if _CACHE['key'] == key and _CACHE['data'] is not None:
            if not force or time.monotonic() - _CACHE.get('forced_at', 0.0) < FORCE_MIN_GAP:
                return _CACHE['data']
        if force:
            _CACHE['forced_at'] = time.monotonic()
    data = _read_db(db, stt)
    with _LOCK:
        _CACHE['key'] = key
        _CACHE['data'] = data
    return data


def _initial_import(db):
    """Один раз: если в БД ещё нет данных рейтинга, импортирует файл по старой настройке пути
    (rating.xlsx_path или путь по умолчанию). Ошибка импорта не мешает запуску."""
    try:
        stt = _state(db)
        if _has_data(stt):
            return
        path_str = (db.get_setting(SETTING_KEY, '') or '').strip() or DEFAULT_PATH
        p = _resolve(path_str)
        if p.suffix.lower() not in ALLOWED_EXT or not p.is_file():
            print('[rating] первичный импорт: файл не найден (%s), таблицу нужно загрузить вручную' % p)
            return
        raw = p.read_bytes()
        data = _select(_parse(raw))
        res = _activate(db, data, {'username': 'импорт при запуске'},
                        upload={'file_name': p.name[:255], 'content': raw,
                                'sha256': hashlib.sha256(raw).hexdigest(), 'source': 'import'},
                        only_if_empty=True)
        if res:
            print('[rating] первичный импорт: %s -> БД (банков %d, кварталов %d)'
                  % (p.name, len(data['scores']['rows']), len(data['scores']['quarters'])))
    except ValueError as e:
        print('[rating] первичный импорт: файл не разобран: %s' % e)
    except Exception as e:
        print('[rating] первичный импорт не удался: %s: %s' % (type(e).__name__, e))


# ---------------- правка данных в интерфейсе (admin) ----------------
EDIT_CONFLICT_MSG = ('Данные раздела уже изменились (новая загрузка или правка другого администратора). '
                     'Нажмите «Обновить» и внесите правку заново')
MAX_EDIT_CELLS = 50000
MAX_CELL_TEXT = 10000
LOAD_FIELDS = {'lead': 'Нагрузка в качестве руководителя', 'member': 'Нагрузка в качестве участника',
               'norm': 'Загрузка нормативная'}
_RE_NUMBER = re.compile(r'^[-+]?(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+)(?:[.,]\d+)?$')


class EditConflict(Exception):
    pass


def _edit_num(v, what, allow_empty=True):
    """Число из окна правки: число JSON или строка «1 234,5». Пусто -> None (если можно)."""
    if v is None or (isinstance(v, str) and not v.strip()):
        if allow_empty:
            return None
        raise ValueError(what + ': укажите число')
    f = None if isinstance(v, bool) else (float(v) if isinstance(v, (int, float)) else _num(v))
    if f is None or not math.isfinite(f) or abs(f) > 1e12:
        raise ValueError(what + ': «' + str(v)[:40] + '» — не число')
    return f


def _edit_cell(v):
    """Ячейка таблицы проектов из режима правки: пусто -> None, «12» / «1 234,5» -> число, иначе текст."""
    if v is None:
        return None
    if isinstance(v, bool):
        raise ValueError('Некорректное значение ячейки')
    if isinstance(v, (int, float)):
        if not math.isfinite(v):
            raise ValueError('Некорректное число')
        return _cell(v, False)
    t = str(v).replace('\r\n', '\n').replace('\r', '\n').strip()
    if not t:
        return None
    if len(t) > MAX_CELL_TEXT:
        raise ValueError('Текст ячейки длиннее %d символов' % MAX_CELL_TEXT)
    if _RE_NUMBER.match(t):
        f = _num(t)
        if f is not None and abs(f) < 1e15:
            return _cell(f, False)
    return t


def _edit_items(body, key):
    items = body.get(key)
    if not isinstance(items, list) or not items:
        raise ValueError('Нет изменений для сохранения')
    if len(items) > MAX_EDIT_CELLS:
        raise ValueError('Слишком много изменений за раз')
    if not all(isinstance(x, dict) for x in items):
        raise ValueError('Некорректный формат изменений')
    return items


def _int(v, what):
    if isinstance(v, bool):
        raise ValueError('Некорректный ' + what)
    try:
        return int(v)
    except (TypeError, ValueError):
        raise ValueError('Некорректный ' + what)


def _edit_core(db, user, base_version, apply, allow_empty=False):
    """Одна транзакция: проверка версии -> apply(tx) -> version+1, edited_at/edited_by.
    apply возвращает список изменений; пустой — БД не меняется. EditConflict — версия ушла.
    allow_empty — правка рейтинга возможна и без загруженного файла (данные с нуля)."""
    uname = (user or {}).get('username', '') or ''
    with db.transaction() as tx:
        stt = tx.exec('SELECT version, upload_id FROM rating_state WHERE id=1').fetchone()
        if not stt or (stt[1] is None and not stt[0] and not allow_empty):
            raise ValueError(NO_DATA_MSG)
        if str(stt[0]) != str(base_version):
            raise EditConflict()
        changes = apply(tx)
        if not changes:
            return stt[0], []
        version = stt[0] + 1
        tx.exec('UPDATE rating_state SET version=?, edited_at=?, edited_by=? WHERE id=1', (version, _now(), uname))
    with _LOCK:
        _CACHE['key'] = None
        _CACHE['data'] = None
    return version, changes


def _edit(db, user, base_version, apply, allow_empty=False):
    """_edit_core + v1.17: версия графика нагрузки, если правка его изменила (численность ТБ)."""
    res = _edit_core(db, user, base_version, apply, allow_empty)
    if res[1]:
        record_load(db, user, 'Правка данных рейтинга')
    return res


def _apply_rating(body):
    """Окно правки рейтинга: набор кварталов и численность сразу. Итоговые баллы клиент не передаёт
    (v1.10): у прежних кварталов они сохраняются по названию, у новых пусто, затем _recalc считает
    их по формуле. body: quarters — названия по порядку (новые сверху); banks — банки (как в БД);
    staff — [банк][квартал]. Квартал, которого нет в списке, удаляется вместе с численностью."""
    quarters, banks = body.get('quarters'), body.get('banks')
    staff = body.get('staff')
    if not isinstance(quarters, list) or not isinstance(banks, list) or len(quarters) > MAX_QUARTERS:
        raise ValueError('Некорректный формат данных рейтинга')
    names, seen = [], set()
    for q in quarters:
        n = re.sub(r'\s+', ' ', str(q if q is not None else '')).strip()
        if not n:
            raise ValueError('Название квартала не может быть пустым')
        if len(n) > MAX_QUARTER_NAME:
            raise ValueError('Название квартала длиннее %d символов' % MAX_QUARTER_NAME)
        if _norm(n) in seen:
            raise ValueError('Квартал «' + n + '» указан дважды')
        seen.add(_norm(n))
        names.append(n)

    def matrix(m, what):
        if not isinstance(m, list) or len(m) != len(banks) or not all(isinstance(r, list) and len(r) == len(names) for r in m):
            raise ValueError('Некорректный формат данных рейтинга (' + what + ')')
        return m
    matrix(staff, 'численность')

    def apply(tx):
        old_q = [r[0] for r in tx.exec('SELECT name FROM rating_quarters ORDER BY pos').fetchall()]
        old_banks = _bank_list(tx)
        expected = old_banks or [b for b, _ in DEFAULT_STAFF]
        if [str(b) for b in banks] != expected:
            raise ValueError('Список банков изменился — обновите данные')
        old_s = {}
        for rp, b, qp, v in tx.exec('SELECT row_pos, bank, quarter_pos, value FROM rating_scores').fetchall():
            if qp < len(old_q):
                old_s[(b, old_q[qp])] = v
        old_st = {(r[1], r[0]): r[2] for r in tx.exec('SELECT quarter, bank, value FROM rating_staff').fetchall()}
        new_s, new_st, changes = {}, {}, []
        for bi, b in enumerate(expected):
            for qi, q in enumerate(names):
                new_s[(b, q)] = old_s.get((b, q))
                v = _edit_num(staff[bi][qi], b + ', ' + q + ', численность')
                if v is not None and v < 0:
                    raise ValueError(b + ', ' + q + ': численность не может быть отрицательной')
                new_st[(b, q)] = v
        for q in names:
            if q not in old_q:
                changes.append({'quarter': q, 'change': 'квартал добавлен'})
        for q in old_q:
            if q not in names:
                changes.append({'quarter': q, 'change': 'квартал удалён'})
        for (b, q), v in new_st.items():
            if old_st.get((b, q), 'нет') != v and (q in old_q or v is not None):
                changes.append({'bank': b, 'quarter': q, 'field': 'численность', 'old': old_st.get((b, q)), 'new': v})
        if not changes and names == old_q:
            return []
        if not changes:
            changes.append({'change': 'порядок кварталов'})
        saved_approved = _preserve_approved(tx)
        tx.exec('DELETE FROM rating_quarters')
        tx.exec('DELETE FROM rating_scores')
        for qi, q in enumerate(names):
            tx.exec('INSERT INTO rating_quarters (pos, name) VALUES (?,?)', (qi, q))
        _restore_approved(tx, saved_approved)
        for bi, b in enumerate(expected):
            for qi, q in enumerate(names):
                tx.exec('INSERT INTO rating_scores (row_pos, bank, quarter_pos, value) VALUES (?,?,?,?)',
                        (bi, b, qi, new_s[(b, q)]))
                tx.exec('INSERT OR REPLACE INTO rating_staff (quarter, bank, value) VALUES (?,?,?)',
                        (q, b, new_st[(b, q)]))
        for q in old_q:
            if q not in names:
                tx.exec('DELETE FROM rating_staff WHERE quarter=?', (q,))
        return changes + _recalc(tx)
    return apply


def _apply_load(items):
    def apply(tx):
        rows = {r[0]: {'bank': r[1], 'lead': r[2], 'member': r[3], 'norm': r[4]}
                for r in tx.exec('SELECT pos, bank, lead, member, norm FROM rating_load').fetchall()}
        changes = []
        for it in items:
            pos, field = _int(it.get('pos'), 'номер строки'), it.get('field')
            if pos not in rows or field not in LOAD_FIELDS:
                raise ValueError('Строка или показатель не найдены — обновите данные')
            r = rows[pos]
            v = _edit_num(it.get('value'), r['bank'] + ', ' + LOAD_FIELDS[field], allow_empty=(field == 'norm'))
            if v is not None and v < 0:
                raise ValueError(r['bank'] + ', ' + LOAD_FIELDS[field] + ': значение не может быть отрицательным')
            if r[field] == v:
                continue
            tx.exec('UPDATE rating_load SET ' + field + '=? WHERE pos=?', (v, pos))  # field — из LOAD_FIELDS
            changes.append({'bank': r['bank'], 'field': LOAD_FIELDS[field], 'old': r[field], 'new': v})
            r[field] = v
        return changes
    return apply


MAX_NEW_ROWS = 500
MAX_DEL_ROWS = 5000


def _apply_projects(items, new_rows=(), warnings=None, deleted=(), strict_choices=False, actor=None):
    """Правки ячеек (items: {row, col, value}), новые строки (new_rows: [{номер столбца: значение}]) и
    удаление строк (deleted: [row_pos]) «Таблицы текущих проектов». Новая строка встаёт в конец таблицы
    (на экране таблица показана от последней строки к первой); полностью пустая — пропускается.
    Квартал, у которого удалены все проекты, получает в рейтинге 0 (а не прежнее значение).
    После изменений: новые кварталы — в рейтинг (_sync_quarters), рейтинг — по формуле (_recalc).
    warnings (список) получает названия кварталов, которые в рейтинг не попали."""
    def apply(tx):
        cols = {r[0]: r[1] for r in tx.exec('SELECT pos, name FROM rating_project_columns').fetchall()}
        old = {(r[0], r[1]): json.loads(r[2]) for r in
               tx.exec('SELECT row_pos, col_pos, value FROM rating_project_cells').fetchall()}
        choices = project_choices(tx) if strict_choices else None

        def edit_value(cp, raw):
            value = normalize_project_value(cols[cp], _edit_cell(raw))
            return validate_project_choice(cols[cp], value, choices) if strict_choices else value

        rows = {k[0] for k in old}
        changes = []
        dels = []
        for x in deleted:
            rp = _int(x, 'номер строки')
            if rp not in rows:
                raise ValueError('Строка не найдена — обновите данные')
            if rp not in dels:
                dels.append(rp)
        before = set(_points(*_tx_projects(tx), _bank_list(tx))[0])
        for it in items:
            rp, cp = _int(it.get('row'), 'номер строки'), _int(it.get('col'), 'номер столбца')
            if rp not in rows or cp not in cols:
                raise ValueError('Строка или столбец не найдены — обновите данные')
            v = edit_value(cp, it.get('value'))
            if rp in dels or old.get((rp, cp)) == v:
                continue
            # пустая ячейка хранится как JSON null: строка не пропадает, даже если очищены все ячейки
            tx.exec('INSERT OR REPLACE INTO rating_project_cells (row_pos, col_pos, value) VALUES (?,?,?)',
                    (rp, cp, json.dumps(v, ensure_ascii=False)))
            changes.append({'row': rp, 'column': cols[cp], 'old': old.get((rp, cp)), 'new': v})
        if new_rows and not cols:
            raise ValueError('В таблице текущих проектов нет столбцов — загрузите лист проектов')
        nxt = _next_project_row(tx)
        added = 0
        for nr in new_rows:
            vals = {}
            for k, raw in nr.items():
                cp = _int(k, 'номер столбца')
                if cp not in cols:
                    raise ValueError('Столбец не найден — обновите данные')
                vals[cp] = edit_value(cp, raw)
            if not any(v is not None for v in vals.values()):
                continue
            nxt = _next_project_row(tx, 1)
            for cp in sorted(cols):
                tx.exec('INSERT INTO rating_project_cells (row_pos, col_pos, value) VALUES (?,?,?)',
                        (nxt, cp, json.dumps(vals.get(cp), ensure_ascii=False)))
            changes.append({'row': nxt, 'change': 'строка добавлена',
                            'values': {cols[cp]: v for cp, v in sorted(vals.items()) if v is not None}})
            nxt += 1
            added += 1
        _next_project_row(tx)
        for rp in dels:
            tx.exec('DELETE FROM rating_task_links WHERE row_pos=?', (rp,))
            tx.exec('DELETE FROM rating_project_cells WHERE row_pos=?', (rp,))
            changes.append({'row': rp, 'change': 'строка удалена',
                            'values': {cols[cp]: old[(rp, cp)] for cp in sorted(cols)
                                       if old.get((rp, cp)) is not None}})
        if added or dels:
            tx.exec('UPDATE rating_state SET projects_total=MAX(0, COALESCE(projects_total, 0)+?) WHERE id=1',
                    (added - len(dels),))
        if not changes:
            return changes
        qch, odd = _sync_quarters(tx)
        if warnings is not None:
            warnings.extend(odd)
        emptied = before - set(_points(*_tx_projects(tx), _bank_list(tx))[0])
        _record_project_approvals(tx, actor, changes, cols, old)
        return changes + qch + _recalc(tx, emptied)
    return apply


# ---------------- выгрузка в XLSX ----------------
# Одна кнопка «Выгрузить в Excel»: выбранные элементы — листами одной книги, оформление листов — как
# у прежних выгрузок отдельных элементов (жирная шапка, ширина по содержимому, закреплённая шапка, фильтр).
EXPORT_NAME = 'Рейтинг и загрузка ТБ'
_RE_DMY = re.compile(r'^(\d{1,2})\.(\d{1,2})\.(\d{4})(?: (\d{1,2}):(\d{2}))?$')


def _export_book(parts, data, templates=()):
    """parts — элементы из PARTS, data — _load(), templates — исходные XLSX из архива загрузок (новые первыми).
    -> bytes XLSX. Если среди загрузок есть книга с листами выбранных элементов, она берётся шаблоном:
    оформление, ширины, закрепление и прочие ячейки листов сохраняются, данные пишутся на прежние места
    (рейтинг — с A1, загрузка ТБ — таблица с H15, проекты — под строкой заголовков, численность — строки
    листа «Штат»). Формулы шаблона заменяются сохранёнными значениями, коэффициенты на листе «Штат» — формулой.
    Элементы, листа которых нет ни в одной загрузке, — листами в раскладке исходного файла с простым оформлением."""
    try:
        import openpyxl
        from openpyxl.styles import Font
        from openpyxl.utils import get_column_letter
    except Exception:
        openpyxl = None
    if openpyxl is None:
        import xlsx_lite
        wb = xlsx_lite.Workbook()
        for n, kind in enumerate(parts):
            _export_sheet(wb.active if n == 0 else wb.create_sheet(), kind, data, xlsx_lite.Font, xlsx_lite.get_column_letter)
        out = io.BytesIO()
        wb.save(out)
        return out.getvalue()
    wb, sheet_of = _export_template(openpyxl, parts, data, templates)
    if wb is None:
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
    for kind in parts:
        ws = sheet_of.get(kind)
        if ws is None:
            ws = wb.create_sheet()
            _export_sheet(ws, kind, data, Font, get_column_letter)
            continue
        {'scores': _tpl_scores, 'load': _tpl_load, 'projects': _tpl_projects, 'staff': _tpl_staff}[kind](ws, data)
    # порядок листов — как в исходной книге, затем новые
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _part_sheet_names(kind):
    return {'scores': (SHEET_NAME,), 'load': (LOAD_SHEET,), 'projects': PROJECTS_SHEETS, 'staff': (STAFF_SHEET,)}[kind]


def _export_template(openpyxl, parts, data, templates):
    """Выбирает шаблон: самая новая загрузка, в которой есть больше всего листов выбранных элементов.
    -> (книга только с нужными листами, {элемент: лист}) или (None, {})."""
    best = None
    for raw in templates:
        try:
            names = openpyxl.load_workbook(io.BytesIO(raw), read_only=True).sheetnames
        except Exception:
            continue
        found = {}
        for kind in parts:
            pref = data.get('projects_sheet') if kind == 'projects' else None
            cand = [n for n in ((pref,) if pref else ()) + _part_sheet_names(kind) if n in names]
            if cand:
                found[kind] = cand[0]
        if found and (best is None or len(found) > len(best[1])):
            best = (raw, found)
        if best and len(best[1]) == len(parts):
            break
    if best is None:
        return None, {}
    raw, found = best
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw))
        wv = openpyxl.load_workbook(io.BytesIO(raw), data_only=True)
    except Exception:
        return None, {}
    keep = set(found.values())
    for ws in list(wb.worksheets):
        if ws.title not in keep:
            wb.remove(ws)
    for ch in list(getattr(wb, 'chartsheets', [])):
        wb.remove(ch)
    for ws in wb.worksheets:  # формулы ссылались бы на удалённые листы — оставляем значения
        vs = wv[ws.title]
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith('='):
                    c.value = vs[c.coordinate].value
                elif c.data_type == 'f':
                    c.value = vs[c.coordinate].value
    wb.active = 0
    return wb, {k: wb[n] for k, n in found.items()}


def _style_from(dst, src):
    if src is not None and src.has_style:
        dst._style = copy.copy(src._style)


def _tpl_put(ws, r, c, v, ref=None):
    cell = ws.cell(row=r, column=c)
    if ref is not None:
        _style_from(cell, ref)
    cell.value = v
    return cell


def _tpl_clear(ws, r1, r2, c1, c2):
    """Очистить прежнюю таблицу: значения и оформление (строки/столбцы сверх новых данных не остаются
    раскрашенными). Образцы стилей функции-писатели берут до очистки."""
    from openpyxl.styles.cell_style import StyleArray
    for r in range(r1, r2 + 1):
        for c in range(c1, c2 + 1):
            cell = ws.cell(row=r, column=c)
            cell.value = None
            cell._style = StyleArray()


def _tpl_extent(ws, r0, c0, down=True):
    """Сколько подряд заполненных ячеек от (r0, c0) вниз (down) или вправо."""
    n = 0
    while True:
        v = ws.cell(row=r0 + n, column=c0).value if down else ws.cell(row=r0, column=c0 + n).value
        if not _filled(v):
            return n
        n += 1


def _tpl_scores(ws, data):
    from openpyxl.utils import get_column_letter
    qs, rows = list(data['quarters']), data['rows']
    old_w, old_h = max(1, _tpl_extent(ws, 1, 1, False)), max(1, _tpl_extent(ws, 1, 1))
    h_bank, h_q = ws.cell(row=1, column=1), ws.cell(row=1, column=min(2, old_w))
    b_bank, b_q = ws.cell(row=2, column=1), ws.cell(row=2, column=min(2, old_w))
    hs = {k: copy.copy(v._style) for k, v in (('hb', h_bank), ('hq', h_q), ('bb', b_bank), ('bq', b_q))}
    last_w = ws.column_dimensions[get_column_letter(old_w)].width
    _tpl_clear(ws, 1, max(old_h, len(rows) + 1), 1, max(old_w, len(qs) + 1))
    c = ws.cell(row=1, column=1); c._style = copy.copy(hs['hb']); c.value = 'Банк'
    for j, q in enumerate(qs, 2):
        c = ws.cell(row=1, column=j); c._style = copy.copy(hs['hq']); c.value = q
        if j > old_w and last_w:
            ws.column_dimensions[get_column_letter(j)].width = last_w
    for i, r in enumerate(rows, 2):
        c = ws.cell(row=i, column=1); c._style = copy.copy(hs['bb']); c.value = r['bank']
        for j, v in enumerate(r['values'], 2):
            c = ws.cell(row=i, column=j); c._style = copy.copy(hs['bq']); c.value = v


def _tpl_load(ws, data):
    """Таблица с H15: столбцы по заголовкам шаблона; «Нагрузка общ» = сумма, «Нормативная численность» —
    численность ТБ последнего квартала, «Загрузка нормативная» — из БД."""
    r0, c0 = LOAD_ANCHOR[0] + 1, LOAD_ANCHOR[1] + 1
    width = max(1, _tpl_extent(ws, r0, c0, False))
    ws.cell(row=r0, column=c0 + width, value='Нормативная нагрузка')
    width += 1
    old_h = _tpl_extent(ws, r0 + 1, c0)
    heads = [_norm(ws.cell(row=r0, column=c0 + k).value) for k in range(width)]
    body_ref = [copy.copy(ws.cell(row=r0 + 1, column=c0 + k)._style) for k in range(width)]
    rows = (data.get('load') or {}).get('rows') or []
    q0 = (data.get('load') or {}).get('quarter')
    staff = (data.get('load') or {}).get('staff') or (data.get('staff') or {}).get(q0) or {}
    _tpl_clear(ws, r0 + 1, r0 + max(old_h, len(rows)), c0, c0 + width - 1)
    for i, r in enumerate(rows, r0 + 1):
        tot = (r['lead'] or 0) + (r['member'] or 0)
        for k, h in enumerate(heads):
            if h == 'нормативная нагрузка':
                v = r.get('capacity')
            elif h == 'тб':
                v = r['bank']
            elif h == _norm(LOAD_FIELDS['lead']):
                v = r['lead']
            elif h == _norm(LOAD_FIELDS['member']):
                v = r['member']
            elif h == _norm(LOAD_FIELDS['norm']):
                v = r.get('norm')
            elif 'общ' in h:
                v = tot
            elif 'численност' in h:
                v = staff.get(r['bank'])
            else:
                v = None
            c = ws.cell(row=i, column=c0 + k)
            c._style = copy.copy(body_ref[k])
            c.value = v


def _tpl_projects(ws, data):
    rows_all = [tuple(c.value for c in r) for r in ws.iter_rows(max_row=min(ws.max_row, 300))]
    hdr = None
    for i, r in enumerate(rows_all):
        ns = {_norm(v) for v in r if _filled(v)}
        if 'название проекта' in ns and 'квартал' in ns:
            hdr = i + 1
            break
    if hdr is None:
        hdr = next((i + 1 for i, r in enumerate(rows_all) if any(_filled(v) for v in r)), 1)
    width = 0
    for j in range(1, ws.max_column + 1):
        if _filled(ws.cell(row=hdr, column=j).value):
            width = j
    tnames = [_norm(ws.cell(row=hdr, column=j).value) for j in range(1, width + 1)]
    pr = data.get('projects') or {}
    cols, prow = list(pr.get('columns') or []), pr.get('rows') or []
    our = {_norm(n): k for k, n in enumerate(cols)}
    oi = our.get(_norm(ORDER_COL))
    extra = [n for n in cols if _norm(n) not in tnames and _norm(n) != _norm(ORDER_COL)]
    hstyle = copy.copy(ws.cell(row=hdr, column=max(1, width))._style)
    for n in extra:  # столбцы, которых нет в шаблоне, — в конец
        width += 1
        tnames.append(_norm(n))
        c = ws.cell(row=hdr, column=width); c._style = copy.copy(hstyle); c.value = n
    body_ref = [copy.copy(ws.cell(row=hdr + 1, column=j)._style) for j in range(1, width + 1)]
    old = {}  # исходные значения пропущенных столбцов («Номер», «Дата обновления») по номеру строки листа
    skip_j = [j for j, n in enumerate(tnames) if n in PROJECTS_SKIP_COLS]
    last = hdr
    for r in range(hdr + 1, ws.max_row + 1):
        if any(_filled(ws.cell(row=r, column=j + 1).value) for j in range(width)):
            last = r
        old[r - hdr] = {j: ws.cell(row=r, column=j + 1).value for j in skip_j}
    date_cols = {j for j, n in enumerate(tnames) if n.startswith('дата') and n not in PROJECTS_SKIP_COLS}
    _tpl_clear(ws, hdr + 1, max(last, hdr + len(prow)), 1, width)
    for i, cells in enumerate(prow, 1):
        k = cells[oi] if oi is not None and isinstance(cells[oi], int) else None
        for j, n in enumerate(tnames):
            if n in PROJECTS_SKIP_COLS:
                v = (old.get(k) or {}).get(j) if k else None
            else:
                ci = our.get(n)
                v = cells[ci] if ci is not None and ci < len(cells) else None
                m = _RE_DMY.match(v) if j in date_cols and isinstance(v, str) else None
                if m:
                    try:
                        v = datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)),
                                     int(m.group(4) or 0), int(m.group(5) or 0))
                    except ValueError:
                        pass
            c = ws.cell(row=hdr + i, column=j + 1)
            c._style = copy.copy(body_ref[j])
            c.value = v
    if ws.auto_filter and ws.auto_filter.ref:
        from openpyxl.utils import get_column_letter
        ws.auto_filter.ref = 'A%d:%s%d' % (hdr, get_column_letter(width), hdr + max(1, len(prow)))


def _tpl_staff(ws, data):
    """Лист «Штат»: строка банков, «Штатная численность…» — численность последнего квартала,
    «Корректировка на численность» — формулой 1/EXP(n/МАКС), ниже — таблица «Квартал | банки»."""
    from openpyxl.utils import get_column_letter
    banks = list(data.get('banks') or [])
    qs = list(data.get('quarters') or [])
    st_all = data.get('staff') or {}
    q0 = qs[0] if qs else None
    rows = [tuple(c.value for c in r) for r in ws.iter_rows(max_row=min(ws.max_row, 300))]
    hdr = next((i + 1 for i, r in enumerate(rows) if any(_filled(v) for v in r[1:])), 1)
    srow = next((i + 1 for i, r in enumerate(rows) if r and _filled(r[0]) and _norm(r[0]).startswith('штатная численность')), hdr + 1)
    crow = next((i + 1 for i, r in enumerate(rows) if r and _filled(r[0]) and _norm(r[0]).startswith('корректировка')), srow + 1)
    qrow = next((i + 1 for i, r in enumerate(rows) if r and _filled(r[0]) and _norm(r[0]) == 'квартал'), None)
    old_w = max(1, _tpl_extent(ws, hdr, 2, False))
    ref = {k: copy.copy(ws.cell(row=r, column=c)._style) for k, (r, c) in
           {'h': (hdr, 2), 's0': (srow, 1), 's': (srow, 2), 'c0': (crow, 1), 'c': (crow, 2)}.items()}
    if qrow:  # прежняя таблица по кварталам — убрать целиком
        _tpl_clear(ws, qrow, qrow + _tpl_extent(ws, qrow, 1), 1, max(old_w, len(banks)) + 1)
    _tpl_clear(ws, hdr, hdr, 2, max(old_w, len(banks)) + 1)
    _tpl_clear(ws, srow, srow, 2, max(old_w, len(banks)) + 1)
    _tpl_clear(ws, crow, crow, 2, max(old_w, len(banks)) + 1)
    last = get_column_letter(len(banks) + 1)
    _tpl_put(ws, srow, 1, STAFF_LABEL)
    _tpl_put(ws, crow, 1, COEF_LABEL)
    for j, b in enumerate(banks, 2):
        L = get_column_letter(j)
        c = ws.cell(row=hdr, column=j); c._style = copy.copy(ref['h']); c.value = b
        c = ws.cell(row=srow, column=j); c._style = copy.copy(ref['s']); c.value = (st_all.get(q0) or {}).get(b)
        c = ws.cell(row=crow, column=j); c._style = copy.copy(ref['c'])
        c.value = '=1/EXP(%s%d/MAX($B$%d:$%s$%d))' % (L, srow, srow, last, srow)
    q1 = qrow or (max(srow, crow) + 2)
    c = ws.cell(row=q1, column=1); c._style = copy.copy(ref['h']); c.value = 'Квартал'
    for j, b in enumerate(banks, 2):
        c = ws.cell(row=q1, column=j); c._style = copy.copy(ref['h']); c.value = b
    for i, q in enumerate(qs, q1 + 1):
        c = ws.cell(row=i, column=1); c._style = copy.copy(ref['s0']); c.value = q
        for j, b in enumerate(banks, 2):
            c = ws.cell(row=i, column=j); c._style = copy.copy(ref['s']); c.value = (st_all.get(q) or {}).get(b)


def _export_sheet(ws, kind, data, Font, get_column_letter):
    """Лист элемента без шаблона: имена листов и места таблиц — как в исходной книге (файл можно загрузить
    обратно), оформление простое: жирная шапка, ширина по содержимому."""
    fmt = {}  # номер столбца (от r0/c0, с 1) -> формат числа
    r0, c0 = 1, 1
    pre = []  # строки над таблицей (лист «Штат»)
    banks = list(data.get('banks') or [])
    if kind == 'staff':
        ws.title = STAFF_SHEET
        st_all = data.get('staff') or {}
        q0 = data['quarters'][0] if data.get('quarters') else None
        last = get_column_letter(len(banks) + 1)
        pre = [[None] + banks,
               [STAFF_LABEL] + [(st_all.get(q0) or {}).get(b) for b in banks],
               [COEF_LABEL] + ['=1/EXP(%s2/MAX($B$2:$%s$2))' % (get_column_letter(j), last) for j in range(2, len(banks) + 2)]]
        r0 = 5
        header = ['Квартал'] + banks
        body = [[q] + [(st_all.get(q) or {}).get(b) for b in banks] for q in data['quarters']]
    elif kind == 'scores':
        ws.title = SHEET_NAME
        header = ['Банк'] + list(data['quarters'])
        body = [[r['bank']] + list(r['values']) for r in data['rows']]
    elif kind == 'load':
        ws.title = LOAD_SHEET
        r0, c0 = LOAD_ANCHOR[0] + 1, LOAD_ANCHOR[1] + 1
        q0 = (data.get('load') or {}).get('quarter')
        st0 = (data.get('load') or {}).get('staff') or (data.get('staff') or {}).get(q0) or {}
        header = ['ТБ', LOAD_FIELDS['lead'], LOAD_FIELDS['member'], 'Нагрузка общ', 'Нормативная численность', LOAD_FIELDS['norm'], 'Нормативная нагрузка']
        body = [[r['bank'], r['lead'], r['member'], (r['lead'] or 0) + (r['member'] or 0), st0.get(r['bank']), r.get('norm'), r.get('capacity')]
                for r in (data.get('load') or {}).get('rows') or []]
        fmt[6] = '0.0%'
    else:
        ws.title = data.get('projects_sheet') or PROJECTS_SHEETS[0]
        pr = data.get('projects') or {}
        header = [n for n in (pr.get('columns') or []) if _norm(n) != _norm(ORDER_COL)]
        idx = [j for j, n in enumerate(pr.get('columns') or []) if _norm(n) != _norm(ORDER_COL)]
        date_cols = {k for k, n in enumerate(header) if _norm(n).startswith('дата')}
        body = []
        for cells in pr.get('rows') or []:
            row = []
            for k, j in enumerate(idx):
                v = cells[j] if j < len(cells) else None
                m = _RE_DMY.match(v) if k in date_cols and isinstance(v, str) else None
                if m:
                    try:
                        v = datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)),
                                     int(m.group(4) or 0), int(m.group(5) or 0))
                    except ValueError:
                        pass
                row.append(v)
            body.append(row)
        for k in date_cols:
            fmt[k + 1] = 'DD.MM.YYYY'
    bold = Font(bold=True)
    for i, r in enumerate(pre, 1):
        for j, v in enumerate(r, 1):
            if v is not None:
                c = ws.cell(row=i, column=j, value=v)
                if i == 1 or j == 1:
                    c.font = bold
    for j, h in enumerate(header):
        ws.cell(row=r0, column=c0 + j, value=h).font = bold
    widths = [len(str(h)) for h in header]
    for i, r in enumerate(body, r0 + 1):
        for j, v in enumerate(r):
            if v is None:
                continue
            c = ws.cell(row=i, column=c0 + j, value=v)
            if j + 1 in fmt:
                try:
                    c.number_format = fmt[j + 1]
                except AttributeError:
                    pass
            if j < len(widths):
                widths[j] = max(widths[j], min(len(str(v)), 60))
    if kind == 'staff':
        widths[0] = max(widths[0], len(STAFF_LABEL))
    for j, w in enumerate(widths):
        ws.column_dimensions[get_column_letter(c0 + j)].width = max(8, min(w + 2, 62))
    if kind in ('scores', 'projects'):
        ws.freeze_panes = 'A2'
        if header:
            ws.auto_filter.ref = 'A1:%s%d' % (get_column_letter(len(header)), max(1, len(body) + 1))


def register(app, db, hooks):
    print('[rating] v' + __version__ + ' · ' + __description__)
    _ensure_schema(db)
    _initial_import(db)
    # v1.17: правки карты и проверок -> история графика нагрузки и строки «Таблицы текущих проектов»
    hooks.on('on_map_change', lambda user=None, reason='', **kw: after_change(db, user, reason))
    hooks.on('on_task_save', lambda user=None, task_id=None, created=False, **kw:
             after_change(db, user, ('Новая проверка' if created else 'Сохранение карточки проверки')))
    try:
        sync_tasks(db, None, only_if_changed=True)
        record_load(db, None, 'Запуск трекера')
    except Exception as e:
        print('[rating] v1.17 start: %s: %s' % (type(e).__name__, e))

    @app.route('/api/plugins/rating/load/history', methods=['GET'])
    def _rating_load_history():
        _u, err = _viewer()
        if err:
            return err
        out = []
        for r in db.query('SELECT id, ts, username, user_name, reason, data FROM rating_load_versions ORDER BY id DESC LIMIT 300'):
            try:
                d = json.loads(r['data'])
            except Exception:
                d = {}
            rows = d.get('rows') or []
            out.append({'id': r['id'], 'ts': _fmt_ts(r['ts']), 'user': r['user_name'] or r['username'] or '',
                        'username': r['username'] or '', 'reason': r['reason'] or '',
                        'total': round(sum((x.get('lead') or 0) + (x.get('member') or 0) for x in rows), 4),
                        'tasks': d.get('tasks') or 0})
        return jsonify({'success': True, 'versions': out})

    @app.route('/api/plugins/rating/load/history/<int:vid>', methods=['GET'])
    def _rating_load_version(vid):
        _u, err = _viewer()
        if err:
            return err
        r = db.query_one('SELECT id, ts, username, user_name, reason, data FROM rating_load_versions WHERE id=?', (vid,))
        if not r:
            return jsonify({'success': False, 'error': 'Версия не найдена'}), 404
        p = db.query_one('SELECT id, ts, data FROM rating_load_versions WHERE id<? ORDER BY id DESC LIMIT 1', (vid,))
        def rows_of(x):
            try:
                return (json.loads(x['data']) or {}).get('rows') or []
            except Exception:
                return []
        try:
            d = json.loads(r['data'])
        except Exception:
            d = {}
        return jsonify({'success': True, 'id': r['id'], 'ts': _fmt_ts(r['ts']), 'user': r['user_name'] or r['username'] or '',
                        'reason': r['reason'] or '', 'data': d,
                        'prev': {'id': p['id'], 'ts': _fmt_ts(p['ts']), 'rows': rows_of(p)} if p else None})

    @app.route('/plugins-assets/rating.js', methods=['GET'])
    def _rating_js():
        resp = app.response_class(_JS, mimetype='application/javascript')
        resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        return resp

    def _user():
        try:
            from auth import current_user, user_has
            # Сохраняем user_has в замыкании для использования в других функциях
            _user._has_perm = lambda u, perm: user_has(db, u, perm)
            return current_user(db)
        except Exception:
            return None

    _NO_TAB = 'Нет доступа к вкладке «Рейтинг и загрузка ТБ»'

    def _viewer():
        """Вход + право tab.rating (у admin/superadmin всегда есть)."""
        u = _user()
        if not u:
            return None, (jsonify({'success': False, 'error': 'auth'}), 401)
        from auth import user_has
        if not user_has(db, u, 'tab.rating'):
            return None, (jsonify({'success': False, 'error': _NO_TAB}), 403)
        return u, None

    def _admin(msg):
        u = _user()
        if not u:
            return None, (jsonify({'success': False, 'error': 'auth'}), 401)
        if u.get('role') not in ('admin', 'superadmin'):
            return None, (jsonify({'success': False, 'error': msg}), 403)
        return u, None

    @app.route('/api/plugins/rating/approve', methods=['POST'])
    def _rating_approve():
        u = _user()
        if not u:
            return jsonify({'success': False, 'error': 'auth'}), 401
        if u.get('role') != 'superadmin':
            return jsonify({'success': False, 'error': 'Только руководитель может согласовывать оценки'}), 403
        return jsonify({'success': False, 'error': 'Используйте согласование записей'}), 410

    @app.route('/api/plugins/rating/approvals', methods=['GET'])
    def _rating_approvals_list():
        u = _user()
        if not u:
            return jsonify({'success': False, 'error': 'auth'}), 401
        if u.get('role') not in ('admin', 'superadmin'):
            return jsonify({'success': False, 'error': 'Недоступно'}), 403
        return jsonify({'success': True, **_approvals_payload(db, u)})

    @app.route('/api/plugins/rating/approvals/summary', methods=['GET'])
    def _rating_approvals_summary():
        # Lightweight COUNT for the start-up badge: no rows, diffs or snapshots.
        u = _user()
        if not u:
            return jsonify({'success': False, 'error': 'auth'}), 401
        if u.get('role') not in ('admin', 'superadmin'):
            return jsonify({'success': False, 'error': 'Недоступно'}), 403
        row = db.query_one("SELECT COUNT(*) AS n FROM rating_approvals WHERE kind='projects' AND status='pending'")
        return jsonify({'success': True, 'count': int(row['n'] or 0) if row else 0, 'can_approve': u.get('role') == 'superadmin'})

    def _approval_route(operation, superadmin=False):
        u = _user()
        if not u:
            return jsonify({'success': False, 'error': 'auth'}), 401
        if u.get('role') not in (('superadmin',) if superadmin else ('admin', 'superadmin')):
            return jsonify({'success': False, 'error': 'Недоступно'}), 403
        try:
            return jsonify(operation(db, u, request.get_json(silent=True) or {}))
        except EditConflict:
            return jsonify({'success': False, 'error': EDIT_CONFLICT_MSG, 'code': 'conflict'}), 409
        except PermissionError as e:
            return jsonify({'success': False, 'error': str(e)}), 403
        except ValueError as e:
            return jsonify({'success': False, 'error': str(e)}), 400
        except Exception:
            app.logger.exception('rating approval transaction failed')
            return jsonify({'success': False, 'error': 'Не удалось сохранить изменения'}), 500

    @app.route('/api/plugins/rating/approvals/decide', methods=['POST'])
    def _rating_approvals_decide():
        return _approval_route(_decide_project_approvals, superadmin=True)

    @app.route('/api/plugins/rating/approvals/resubmit', methods=['POST'])
    def _rating_approvals_resubmit():
        return _approval_route(_resubmit_project_approval)

    @app.route('/api/plugins/rating/data', methods=['GET'])
    def _rating_data():
        u, err = _viewer()
        if err:
            return err
        out = {'success': True, 'can_upload': u.get('role') in ('admin', 'superadmin'), 
               'can_edit': u.get('role') in ('admin', 'superadmin')}
        stt0 = None
        try:
            import audit_map_import as amap
            as_of = amap.load_date(request.args.get('as_of'))
        except ValueError as e:
            return jsonify({'success': False, 'error': str(e)}), 400
        dir_arg = request.args.get('direction') or 'all'
        load = _map_load(db, as_of=as_of, direction=dir_arg)
        out.update(load=load, load_as_of=load['load_as_of'], load_max_date=load['load_max_date'])
        if out['can_edit']:  # v1.22: задачи на этапе «Оценка ТБ» и завершённые задачи (и в ответе unchanged)
            out['task_hints'] = _task_hints(db)
        try:
            refresh = request.args.get('refresh') == '1'
            known = request.args.get('v')
            if known and not refresh:
                stt = _state(db)  # дешёвая проверка: только номер версии
                if _has_data(stt) and str(stt['version']) == known:
                    out.update(unchanged=True, version=known, updated_at=_fmt_ts(stt.get('activated_at')), load=load,
                               source_file=stt.get('file_name') or '', activated_by=stt.get('activated_by') or '',
                               edited_at=_fmt_ts(stt.get('edited_at')), edited_by=stt.get('edited_by') or '')
                    if u.get('role') in ('admin', 'superadmin'):
                        out['approvals'] = _approvals_payload(db, u)
                    return jsonify(out)
            data = _load(db, force=refresh)
            # v1.19: согласование записей таблицы проектов (вместо согласования кварталов)
            if u.get('role') in ('guest', 'user'):
                data = _guest_view(db, data)
            else:
                out['approvals'] = _approvals_payload(db, u)
            data = _direction_view(data, str(dir_arg).lower())
            out.update(direction=data.get('direction') or 'all', dir_rows=data.get('dir_rows'))
            out.update(quarters=data['quarters'], rows=data['rows'], load=load,
                       projects=data.get('projects'), version=data['version'], updated_at=data['updated_at'],
                       source_file=data['source_file'], activated_by=data['activated_by'],
                       edited_at=data['edited_at'], edited_by=data['edited_by'],
                       banks=data['banks'], staff=data['staff'], points=data['points'],
                       points_error=data['points_error'], default_staff=data['default_staff'])
        except ValueError as e:
            # данных ещё нет: администратор может загрузить файл или создать рейтинг с нуля
            try:
                stt0 = _state(db)
            except Exception:
                stt0 = {}
            out.update(quarters=[], rows=[], version=str((stt0 or {}).get('version') or 0), file_error=str(e),
                       no_data=True, banks=[b for b, _ in DEFAULT_STAFF], staff={}, points={},
                       default_staff=dict(DEFAULT_STAFF))
        except Exception as e:
            print('[rating] data: %s: %s' % (type(e).__name__, e))
            out.update(quarters=[], rows=[], version='', file_error='Ошибка чтения таблицы из базы')
        return jsonify(out)

    def _upload_raw():
        """Файл из multipart-запроса -> (имя, bytes) или (None, ответ с ошибкой)."""
        if request.content_length and request.content_length > MAX_UPLOAD + 256 * 1024:
            return None, (jsonify({'success': False, 'error': 'Файл больше 10 МБ'}), 400)
        f = request.files.get('file')
        if not f or not f.filename:
            return None, (jsonify({'success': False, 'error': 'Файл не выбран'}), 400)
        name = Path(f.filename.replace('\\', '/')).name[:255]
        if Path(name).suffix.lower() not in ALLOWED_EXT:
            return None, (jsonify({'success': False, 'error': 'Нужен файл .xlsx'}), 400)
        raw = f.stream.read(MAX_UPLOAD + 1)
        if len(raw) > MAX_UPLOAD:
            return None, (jsonify({'success': False, 'error': 'Файл больше 10 МБ'}), 400)
        return (name, raw), None

    def _parts_info(parsed):
        return [{'key': k, 'label': PART_LABELS[k], 'ok': parsed[k]['data'] is not None, 'sheet': parsed[k]['sheet'],
                 'error': parsed[k]['error'],
                 'summary': _part_summary(k, parsed[k]['data']) if parsed[k]['data'] is not None else ''}
                for k in PARTS if k in UPLOAD_PARTS]

    @app.route('/api/plugins/rating/upload/inspect', methods=['POST'])
    def _rating_upload_inspect():
        """Шаг 1 загрузки: какие элементы есть в файле. БД не меняется."""
        u, err = _admin('Загружать таблицу может только администратор')
        if err:
            return err
        got, err = _upload_raw()
        if err:
            return err
        try:
            parsed = _parse(got[1])
        except ValueError as e:
            return jsonify({'success': False, 'error': str(e)}), 400
        parts = _parts_info(parsed)
        if not any(p['ok'] for p in parts):
            return jsonify({'success': False, 'error': 'В файле нет ни одного известного листа: ' +
                            '; '.join(p['error'] for p in parts)}), 400
        return jsonify({'success': True, 'file': got[0], 'parts': parts})

    @app.route('/api/plugins/rating/upload', methods=['POST'])
    def _rating_upload():
        u, err = _admin('Загружать таблицу может только администратор')
        if err:
            return err
        got, err = _upload_raw()
        if err:
            return err
        name, raw = got
        sel = request.form.get('parts')
        selected = list(UPLOAD_PARTS) if sel is None else [p for p in sel.split(',') if p in UPLOAD_PARTS]
        try:
            parsed = _parse(raw)
            data = _select(parsed, selected)
        except ValueError as e:
            return jsonify({'success': False, 'error': str(e)}), 400
        loaded = [k for k in PARTS if k in data]
        sha = hashlib.sha256(raw).hexdigest()
        try:
            upload_id, version = _activate(db, data, u, upload={'file_name': name, 'content': raw, 'sha256': sha,
                                                                 'parts': selected})
        except Exception as e:
            print('[rating] upload save: %s: %s' % (type(e).__name__, e))
            return jsonify({'success': False, 'error': 'Не удалось сохранить таблицу в базу'}), 500
        _audit(u, 'upload', upload_id, {'file': name, 'size': len(raw), 'sha256': sha, 'version': version,
                                        'parts': loaded})
        return jsonify({'success': True, 'file': name, 'upload_id': upload_id, 'version': str(version),
                        'parts': [PART_LABELS[k] for k in loaded]})

    @app.route('/api/plugins/rating/uploads', methods=['GET'])
    def _rating_uploads():
        u, err = _admin('История загрузок доступна только администратору')
        if err:
            return err
        stt = _state(db)
        def labels(p):
            try:
                return [PART_LABELS[k] for k in json.loads(p)] if p else []
            except Exception:
                return []
        items = [{'id': r['id'], 'file': r['file_name'], 'size': r['size'], 'uploaded_at': _fmt_ts(r['uploaded_at']),
                  'username': r['username'] or '', 'source': r['source'] or 'upload',
                  'parts': labels(r['parts']), 'active': r['id'] == stt.get('upload_id')}
                 for r in db.query('SELECT id, file_name, size, uploaded_at, username, source, parts FROM rating_uploads ORDER BY id DESC')]
        return jsonify({'success': True, 'items': items, 'keep': KEEP_UPLOADS})

    @app.route('/api/plugins/rating/uploads/activate', methods=['POST'])
    def _rating_activate():
        u, err = _admin('Менять активную загрузку может только администратор')
        if err:
            return err
        body = request.get_json(silent=True) or {}
        try:
            uid = int(body.get('id'))
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'Некорректный номер загрузки'}), 400
        row = db.query_one('SELECT id, file_name, parts, content FROM rating_uploads WHERE id=?', (uid,))
        if not row:
            return jsonify({'success': False, 'error': 'Загрузка не найдена (возможно, удалена из архива)'}), 404
        try:
            selected = json.loads(row['parts']) if row['parts'] else None
        except Exception:
            selected = None
        try:
            data = _select(_parse(bytes(row['content'])), selected)
        except ValueError as e:
            return jsonify({'success': False, 'error': 'Архивный файл не разобран: ' + str(e)}), 400
        old = _state(db).get('upload_id')
        try:
            _, version = _activate(db, data, u, upload_id=uid)
        except Exception as e:
            print('[rating] activate: %s: %s' % (type(e).__name__, e))
            return jsonify({'success': False, 'error': 'Не удалось переключить загрузку'}), 500
        _audit(u, 'activate', uid, {'file': row['file_name'], 'previous_upload_id': old, 'version': version})
        return jsonify({'success': True, 'file': row['file_name'], 'version': str(version),
                        'parts': [PART_LABELS[k] for k in PARTS if k in data]})

    def _edit_route(body_key, make_apply, entity, deny_msg):
        u, err = _admin(deny_msg)
        if err:
            return err
        body = request.get_json(silent=True) or {}
        try:
            if body_key is None:  # правка рейтинга: весь набор сразу, возможна и без загруженного файла
                version, changes = _edit(db, u, body.get('version'), make_apply(body), allow_empty=True)
            else:
                items = _edit_items(body, body_key)
                version, changes = _edit(db, u, body.get('version'), make_apply(items))
        except EditConflict:
            return jsonify({'success': False, 'error': EDIT_CONFLICT_MSG, 'code': 'conflict'}), 409
        except ValueError as e:
            return jsonify({'success': False, 'error': str(e)}), 400
        except Exception as e:
            print('[rating] edit %s: %s: %s' % (entity, type(e).__name__, e))
            return jsonify({'success': False, 'error': 'Не удалось сохранить изменения в базу'}), 500
        if changes:
            _audit(u, 'edit', entity, {'changes': len(changes), 'version': version, 'items': changes[:200]},
                   entity='rating_data')
        return jsonify({'success': True, 'version': str(version), 'changes': len(changes)})

    @app.route('/api/plugins/rating/edit/rating', methods=['POST'])
    def _rating_edit_rating():
        return _edit_route(None, _apply_rating, 'rating', 'Менять данные рейтинга может только администратор')

    @app.route('/api/plugins/rating/edit/load', methods=['POST'])
    def _rating_edit_load():
        return jsonify({'success': False, 'error': 'Количество текущих проектов ТБ считается по карте проверок: '
                                                   'правьте «Статус АП» и «Загрузку ТБ» в карте'}), 400

    @app.route('/api/plugins/rating/edit/projects', methods=['POST'])
    def _rating_edit_projects():
        """Правки ячеек (cells), новые строки (new_rows) и удаление строк (deleted_rows) таблицы проектов одним запросом."""
        u, err = _admin('Менять таблицу проектов может только администратор')
        if err:
            return err
        body = request.get_json(silent=True) or {}
        warn = []
        try:
            items, new_rows = body.get('cells') or [], body.get('new_rows') or []
            deleted = body.get('deleted_rows') or []
            if not isinstance(items, list) or not isinstance(new_rows, list) or not isinstance(deleted, list):
                raise ValueError('Некорректный формат изменений')
            if not items and not new_rows and not deleted:
                raise ValueError('Нет изменений для сохранения')
            if items:
                items = _edit_items(body, 'cells')
            if len(new_rows) > MAX_NEW_ROWS:
                raise ValueError('Слишком много новых строк за раз')
            if not all(isinstance(x, dict) for x in new_rows):
                raise ValueError('Некорректный формат новых строк')
            if len(deleted) > MAX_DEL_ROWS:
                raise ValueError('Слишком много строк для удаления за раз')
            version, changes = _edit(db, u, body.get('version'), _apply_projects(items, new_rows, warn, deleted, strict_choices=True, actor=u))
        except EditConflict:
            return jsonify({'success': False, 'error': EDIT_CONFLICT_MSG, 'code': 'conflict'}), 409
        except ValueError as e:
            return jsonify({'success': False, 'error': str(e)}), 400
        except Exception as e:
            print('[rating] edit projects: %s: %s' % (type(e).__name__, e))
            return jsonify({'success': False, 'error': 'Не удалось сохранить изменения в базу'}), 500
        if changes:
            _audit(u, 'edit', 'projects', {'changes': len(changes), 'version': version, 'items': changes[:200]},
                   entity='rating_data')
        return jsonify({'success': True, 'version': str(version),
                        'changes': sum(1 for c in changes if 'column' in c),
                        'added': sum(1 for c in changes if c.get('change') == 'строка добавлена'),
                        'deleted': sum(1 for c in changes if c.get('change') == 'строка удалена'),
                        'quarters_added': [c['quarter'] for c in changes if c.get('change') == 'квартал добавлен из таблицы проектов'],
                        'quarters_skipped': warn})

    def _export_templates():
        """Исходные файлы из архива загрузок, новые первыми: шаблоны оформления для выгрузки."""
        try:
            return [bytes(r['content']) for r in db.query('SELECT content FROM rating_uploads ORDER BY id DESC')]
        except Exception as e:
            print('[rating] export templates: ' + str(e))
            return []

    @app.route('/api/plugins/rating/export', methods=['GET'])
    def _rating_export():
        u, err = _viewer()
        if err:
            return err
        parts = [p for p in PARTS if p in (request.args.get('parts') or '').split(',')]
        if not parts:
            return jsonify({'success': False, 'error': 'Выберите, что выгрузить'}), 400
        try:
            import audit_map_import as amap
            as_of = amap.load_date(request.args.get('as_of'))
        except ValueError as e:
            return jsonify({'success': False, 'error': str(e)}), 400
        try:
            if parts == ['load'] and not _has_data(_state(db)):
                data = {'quarters': [], 'rows': [], 'banks': [], 'staff': {}}
            else:
                data = dict(_load(db))
            data['load'] = _map_load(db, details=True, as_of=as_of)
            public = u.get('role') in ('guest', 'user')
            if public:
                data = _guest_view(db, data)
            raw = _export_book(parts, data, () if public else _export_templates())
        except ValueError as e:
            return jsonify({'success': False, 'error': str(e)}), 404
        except Exception as e:
            print('[rating] export %s: %s: %s' % (parts, type(e).__name__, e))
            return jsonify({'success': False, 'error': 'Не удалось сформировать файл'}), 500
        from flask import send_file
        title = PART_LABELS[parts[0]] if len(parts) == 1 else EXPORT_NAME
        name = title + ' ' + datetime.now().strftime('%d.%m.%Y') + '.xlsx'
        resp = send_file(io.BytesIO(raw), as_attachment=True, download_name=name, max_age=0,
                         mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        resp.headers['Cache-Control'] = 'no-store'
        resp.headers['X-Load-As-Of'] = data['load']['load_as_of']
        resp.headers['X-Load-Max-Date'] = data['load']['load_max_date']
        return resp

    def _audit(u, kind, upload_id, details, entity='rating_upload'):
        try:
            db.exec('INSERT INTO audit_log (ts, user_id, username, kind, entity, entity_id, details) VALUES (?,?,?,?,?,?,?)',
                    (_now(), u.get('id'), u.get('username', ''), kind, entity, str(upload_id),
                     json.dumps(details, ensure_ascii=False)))
        except Exception as _e:
            print('[rating] audit: ' + str(_e))


_JS = r"""
(function(){
'use strict';
if (window.__trkRatingV1) return;
window.__trkRatingV1 = true;

var st = { data: null, quarter: '', sel: '', earlierQ: '', model: null, qsKey: '', qdrag: null, version: '', timer: null, editSaving: false, busy: false, again: false, uploading: false, refreshing: false, dir: 'all', loadDate: '', loadSelection: '', loadMaxDate: '', requestSeq: 0, controller: null, loadError: '' };
var MAX_UPLOAD = 10 * 1024 * 1024;

function byId(id){ return document.getElementById(id); }
function esc(s){ return String(s == null ? '' : s).replace(/[&<>"']/g, function(c){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]; }); }
function fmt(v){ return v.toLocaleString('ru-RU', {minimumFractionDigits: 3, maximumFractionDigits: 3}); }
function fmt2(v){ return v.toLocaleString('ru-RU', {minimumFractionDigits: 2, maximumFractionDigits: 2}); }
function panel(){ return byId('panel-rating'); }
function isActive(){ var p = panel(); return !!(p && p.classList.contains('active')); }

(function injectCss(){
    if (byId('trkRatingCss')) return;
    var s = document.createElement('style');
    s.id = 'trkRatingCss';
    s.textContent = [
      '#panel-rating .rt-wrap{max-width:none;margin:0 auto;padding:4px 0 24px}',
      '#panel-rating .rt-cols{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;align-items:stretch}',
      '@media (max-width:1100px){#panel-rating .rt-cols{grid-template-columns:1fr}}',
      '#panel-rating .rt-card-title{font-weight:700;color:var(--trk-text);margin-bottom:6px}',
      '#panel-rating .rt-head{display:flex;align-items:center;gap:8px 14px;flex-wrap:wrap;margin-bottom:14px}',
      '#panel-rating .rt-tools{display:flex;align-items:center;gap:6px;margin-left:auto}',
      '#panel-rating .rt-ibtn{display:inline-flex;align-items:center;justify-content:center;flex:none;width:32px;height:32px;padding:0;box-sizing:border-box;border:1px solid var(--trk-input-border);border-radius:8px;background:var(--trk-input-bg);color:var(--trk-text);cursor:pointer}',
      '#panel-rating .rt-ibtn[hidden]{display:none}',
      '#panel-rating .rt-ibtn:hover{background:var(--trk-hover-row)}',
      '#panel-rating .rt-ibtn:focus-visible{outline:2px solid var(--ui-accent,var(--trk-accent));outline-offset:1px}',
      '#panel-rating .rt-ibtn[disabled]{opacity:.55;cursor:default}',
      '#panel-rating .rt-ibtn.busy svg{animation:rtSpin .8s linear infinite}',
      '@keyframes rtSpin{to{transform:rotate(360deg)}}',
      '@media (prefers-reduced-motion:reduce){#panel-rating .rt-ibtn.busy svg{animation:none}}',
      '#panel-rating .rt-tbtn{display:inline-flex;align-items:center;gap:6px;height:30px;box-sizing:border-box;padding:0 12px;border:1px solid var(--trk-input-border);border-radius:8px;background:var(--trk-input-bg);color:var(--trk-text);font:inherit;font-size:12px;font-weight:600;cursor:pointer;white-space:nowrap}',
      '#panel-rating .rt-tbtn:hover{background:var(--trk-hover-row)}',
      '#panel-rating .rt-tbtn:focus-visible{outline:2px solid var(--trk-accent);outline-offset:1px}',
      '#panel-rating .rt-tbtn[disabled]{opacity:.55;cursor:default}',
      '#panel-rating .rt-tbtn.rt-primary{border-color:var(--trk-accent);color:var(--trk-accent)}',
      '#panel-rating .rt-qchart{display:flex;gap:16px;align-items:stretch}',
      '#panel-rating .rt-bars{flex:1 1 auto;min-width:0}',
      '#panel-rating .rq-wrap{position:relative;flex:none;width:104px;display:flex;flex-direction:column;padding-bottom:40px}',
      '#panel-rating .rq-title{font-size:12px;font-weight:700;color:var(--trk-meta);text-align:right;margin-bottom:4px}',
      '#panel-rating .rq{position:relative;flex:1 1 auto;cursor:pointer;touch-action:none;outline:none;border-radius:10px}',
      '#panel-rating .rq:focus-visible{box-shadow:0 0 0 2px var(--trk-accent)}',
      '#panel-rating .rq-area{position:absolute;left:0;right:0;top:12px;bottom:12px}',
      '#panel-rating .rq-rail{position:absolute;right:10px;top:0;bottom:0;width:2px;background:var(--trk-card-border);border-radius:2px}',
      '#panel-rating .rq-stop{position:absolute;left:0;right:0;display:flex;align-items:center;justify-content:flex-end;gap:8px;transform:translateY(-50%);pointer-events:none}',
      '#panel-rating .rq-lab{font-size:12px;color:var(--trk-meta);white-space:nowrap}',
      '#panel-rating .rq-stop i{flex:none;width:8px;height:8px;margin-right:7px;border-radius:50%;background:var(--trk-meta);opacity:.6}',
      '#panel-rating .rq-stop.on .rq-lab{color:var(--trk-text);font-weight:700}',
      '#panel-rating .rq-thumb{position:absolute;right:3px;width:16px;height:16px;box-sizing:border-box;border-radius:50%;background:var(--ui-accent, #2e9e4f);border:2px solid var(--trk-card-bg);box-shadow:0 0 0 1px var(--ui-accent, #2e9e4f);transform:translateY(-50%);transition:top .15s;pointer-events:none}',
      '#panel-rating .rq-stop.rq-edge i{width:14px;height:8px;margin-right:4px;border-radius:3px}',
      '#panel-rating .rq-thumb.rq-edge{right:0;width:22px;height:14px;border-radius:5px}',
      '#panel-rating .rq-earlier{position:absolute;left:0;right:0;bottom:6px}',
      '#panel-rating .rq-earlier[hidden]{display:none}',
      '#panel-rating .rq-select{width:100%;height:28px;box-sizing:border-box;padding:0 4px;border:1px solid var(--trk-input-border);border-radius:8px;background:var(--trk-input-bg);color:var(--trk-text);font:inherit;font-size:12px;cursor:pointer}',
      '#panel-rating .rq-select:focus-visible{outline:2px solid var(--trk-accent);outline-offset:1px}',
      '#panel-rating .rt-cap{font-size:12px;color:var(--trk-meta);margin-bottom:8px}',
      '#panel-rating .rt-rank.rt-rank-w{width:auto;min-width:24px;padding:0 4px;box-sizing:border-box}',
      '#panel-rating .rp-collapse{display:inline-flex;align-items:center;gap:8px;margin:-4px 0 -4px -6px;padding:4px 8px 4px 6px;border:0;border-radius:8px;background:none;color:inherit;font:inherit;text-align:left;cursor:pointer}',
      '#panel-rating .rp-collapse:hover{background:var(--trk-hover-row)}',
      '#panel-rating .rp-collapse:focus-visible{outline:2px solid var(--trk-accent);outline-offset:1px}',
      '#panel-rating .rp-chev{flex:none;width:7px;height:7px;margin:0 3px 3px;border-right:2px solid var(--trk-meta);border-bottom:2px solid var(--trk-meta);transform:rotate(45deg);transition:transform .15s}',
      '#panel-rating .rp-card.rp-collapsed .rp-chev{transform:rotate(-45deg);margin-bottom:0}',
      '#panel-rating .rp-sum{font-size:12px;font-weight:400;color:var(--trk-meta)}',
      '#panel-rating .rp-card.rp-collapsed #ratingProjects,#panel-rating .rp-card.rp-collapsed .rp-tools{display:none}',
      '#panel-rating .rp-card.rp-collapsed .rp-top{margin-bottom:0}',
      '@media (max-width:520px){#panel-rating .rq-wrap{width:84px}#panel-rating .rq-lab{font-size:11px}#panel-rating .rt-qchart{gap:10px}}',
      '#panel-rating .rt-title{font-size:1.25rem;font-weight:700;color:var(--trk-text)}',
      ':is(#panel-rating,.rt-portal) .rt-meta{font-size:12px;color:var(--trk-meta)}',
      '#panel-rating .rt-card{background:var(--trk-card-bg);border:1px solid var(--trk-card-border);border-radius:var(--trk-radius,16px);padding:18px 22px}',
      '#panel-rating .rt-chart{position:relative;display:grid;grid-template-columns:max-content 1fr;column-gap:12px;row-gap:6px;align-items:center;padding-right:14px}',
      '#panel-rating .rt-sizer{height:0;overflow:hidden;visibility:hidden;pointer-events:none}',
      '#panel-rating .rt-ph-legend{visibility:hidden}',
      '#panel-rating .rt-empty-over{position:absolute;left:0;right:0;top:40%;transform:translateY(-50%);pointer-events:none}',
      '#panel-rating .rt-bank{font-weight:600;color:var(--trk-text);text-align:right;white-space:nowrap;font-size:13px}',
      '#panel-rating .rt-track{position:relative;height:24px;border-left:1px solid var(--trk-meta)}',
      '#panel-rating .rt-grid{position:absolute;top:-3px;bottom:-3px;width:0;border-left:1px dashed var(--trk-card-border)}',
      '#panel-rating .rt-bar{position:relative;height:100%;background:var(--ui-lime, #2e9e4f);border-radius:0 4px 4px 0;min-width:24px}',
      '#panel-rating .rt-bar.rt-top{outline:2px solid var(--ui-highlight, #f5d76e);outline-offset:1px}',
      '#panel-rating .rt-bank .rt-rank-in{position:static;display:inline-flex;vertical-align:middle;margin-left:8px;border-radius:4px;background:var(--trk-meta);color:var(--trk-card-bg)}',
      '#panel-rating .rt-bank .rt-rank-in.rt-rank-w{width:34px}',
      '#panel-rating .rt-bank .rt-rank-in.rt-rank-top{background:var(--ui-highlight, #f5d76e);color:var(--ui-on-lime, #1b1b1b)}',
      '#panel-rating .ry-bar{display:flex;background:none;overflow:hidden;min-width:0}',
      '#panel-rating .ry-seg{min-width:28px;display:flex;align-items:center;justify-content:center;font-size:12px;font-weight:600;overflow:hidden;white-space:nowrap;box-shadow:inset -1px 0 0 rgba(0,0,0,.18)}',
      '#panel-rating .ry-seg:last-child{box-shadow:none}',
      '#panel-rating .ry-q0{background:var(--uix-c9f1a0, #9ad5ae);color:var(--uix-141414, #0c2a16)}',
      '#panel-rating .ry-q1{background:var(--uix-8fcb55, #5dbb7c);color:var(--uix-141414, #0c2a16)}',
      '#panel-rating .ry-q2{background:var(--uix-4e8f36, #2e9e4f);color:#fff}',
      '#panel-rating .ry-q3{background:var(--uix-1c4415, #1d6b35);color:#fff}',
      '#panel-rating .ry-sum{position:absolute;top:50%;transform:translateY(-50%);font-size:12px;font-weight:700;color:var(--trk-text);white-space:nowrap;padding-left:6px}',
      '#panel-rating .rt-chart .ry-legend{grid-column:2}',
      '#panel-rating .rp-table .rp-w0{width:1%;min-width:0;max-width:none}',
      '#panel-rating .rp-table th.rp-num .rp-hbtn,#panel-rating .rp-table th.rp-num .rp-hbtn *{white-space:normal;word-break:keep-all;overflow-wrap:normal;text-overflow:clip}',
      '#panel-rating .rp-table th.rp-w0 .rp-hbtn{white-space:normal;line-height:1.15;word-break:normal}',
      '#panel-rating .rp-znum{display:inline-flex;align-items:center;gap:2px;color:var(--trk-text)}',
      '#panel-rating .rp-znum input{width:52px;height:28px;padding:0 6px;border:1px solid var(--trk-input-border);border-radius:8px;background:var(--trk-input-bg,transparent);color:var(--trk-text);font:inherit;font-size:12px;text-align:right}',
      '#panel-rating .rt-rank{position:absolute;left:0;top:0;width:24px;height:24px;display:flex;align-items:center;justify-content:center;background:var(--ui-forest, rgba(0,0,0,.32));color:var(--ui-lime, #fff);font-size:12px;font-weight:700}',
      '#panel-rating .rt-val{position:absolute;top:50%;transform:translateY(-50%);font-size:12px;color:var(--trk-text);white-space:nowrap;padding-left:6px}',
      '#panel-rating .rt-axis{position:relative;height:20px;border-top:1px solid var(--trk-meta)}',
      '#panel-rating .rt-tick{position:absolute;top:2px;transform:translateX(-50%);font-size:11px;color:var(--trk-meta);white-space:nowrap}',
      '#panel-rating .rt-axis-label{grid-column:2;text-align:center;font-size:12px;color:var(--trk-meta)}',
      '#panel-rating .rt-ylabel{font-size:12px;color:var(--trk-meta);text-align:right}',
      ':is(#panel-rating,.rt-portal) .rt-empty{padding:28px;text-align:center;color:var(--trk-meta)}',
      ':is(#panel-rating,.rt-portal) .rt-error{color:var(--ui-err, #e74c3c)}',
      '#panel-rating .rt-admin-hint{flex-basis:100%;font-size:12px;color:var(--trk-meta);overflow-wrap:anywhere}',
      ':is(#panel-rating,.rt-portal) .rt-modal{position:fixed;inset:0;z-index:10000;background:rgba(0,0,0,.5);display:flex;align-items:center;justify-content:center;padding:16px}',
      ':is(#panel-rating,.rt-portal) .rt-modal-box{background:var(--trk-modal-bg,var(--trk-card-bg));border:1px solid var(--trk-card-border);border-radius:var(--trk-radius,16px);padding:18px 20px;width:min(520px,100%);box-shadow:0 12px 40px rgba(0,0,0,.35);display:flex;flex-direction:column;gap:12px}',
      ':is(#panel-rating,.rt-portal) .rt-modal-head{display:flex;justify-content:space-between;align-items:center;gap:12px}',
      '#panel-rating .rl-hist-btn{margin-left:8px;border:1px solid var(--trk-card-border);background:transparent;color:inherit;border-radius:8px;padding:1px 8px;font:inherit;cursor:pointer}',
      '#panel-rating .rl-hist-btn:hover{border-color:var(--trk-accent,#3b82f6)}',
      ':is(#panel-rating,.rt-portal) .rt-modal-box.lh-box{width:min(1180px,100%);height:min(780px,calc(100vh - 32px));max-height:calc(100vh - 32px);overflow:hidden}',
      ':is(#panel-rating,.rt-portal) .lh-body{display:grid;grid-template-columns:minmax(220px,300px) 1fr;grid-template-rows:minmax(0,1fr);gap:12px;min-height:0;overflow:hidden;flex:1 1 auto}',
      ':is(#panel-rating,.rt-portal) .lh-list{overflow:auto;min-height:0;max-height:none;display:flex;flex-direction:column;gap:6px;padding-right:4px}',
      ':is(#panel-rating,.rt-portal) .lh-item{text-align:left;display:flex;flex-direction:column;gap:2px;border:1px solid var(--trk-card-border);background:transparent;color:var(--trk-text);border-radius:10px;padding:7px 9px;cursor:pointer;font:inherit;font-size:.82rem}',
      ':is(#panel-rating,.rt-portal) .lh-item.on{border-color:var(--trk-accent,#3b82f6);background:rgba(59,130,246,.12)}',
      ':is(#panel-rating,.rt-portal) .lh-ts{font-weight:600}:is(#panel-rating,.rt-portal) .lh-cur{font-size:.72rem;color:var(--trk-accent,#3b82f6)}',
      ':is(#panel-rating,.rt-portal) .lh-who,:is(#panel-rating,.rt-portal) .lh-tot{opacity:.8}:is(#panel-rating,.rt-portal) .lh-why{opacity:.7;font-size:.76rem}',
      ':is(#panel-rating,.rt-portal) .lh-view{overflow:auto;min-height:0;max-height:none;font-size:.84rem;color:var(--trk-text)}',
      ':is(#panel-rating,.rt-portal) .lh-meta{margin-bottom:8px}',
      ':is(#panel-rating,.rt-portal) .lh-tbl{border-collapse:collapse;width:100%;margin-bottom:10px}',
      ':is(#panel-rating,.rt-portal) .lh-tbl th,:is(#panel-rating,.rt-portal) .lh-tbl td{border-bottom:1px solid var(--trk-card-border);padding:3px 8px;text-align:right;white-space:nowrap}',
      ':is(#panel-rating,.rt-portal) .lh-tbl th:first-child,:is(#panel-rating,.rt-portal) .lh-tbl td:first-child{text-align:left}',
      ':is(#panel-rating,.rt-portal) .lh-up{color:#16a34a}:is(#panel-rating,.rt-portal) .lh-down{color:#dc2626}',
      ':is(#panel-rating,.rt-portal) .lh-f summary{cursor:pointer;font-weight:600;margin-bottom:6px}',
      ':is(#panel-rating,.rt-portal) .lh-fb{border-top:1px dashed var(--trk-card-border);padding:5px 0;font-family:ui-monospace,Consolas,monospace;font-size:.78rem;line-height:1.45}',
      ':is(#panel-rating,.rt-portal) .lh-fh{font-weight:700;font-family:inherit}:is(#panel-rating,.rt-portal) .lh-t{opacity:.75}',
      ':is(#panel-rating,.rt-portal) .rt-modal-title{font-weight:700;font-size:1.05rem;color:var(--trk-text)}',
      '#panel-rating .rt-hist{display:flex;flex-direction:column;gap:6px;border-top:1px solid var(--trk-card-border);padding-top:10px}',
      '#panel-rating .rt-hist-title{font-weight:600;color:var(--trk-text)}',
      '#panel-rating .rt-hist-list{display:flex;flex-direction:column;gap:6px;max-height:200px;overflow:auto;margin-top:6px}',
      '#panel-rating summary.rt-hist-title{cursor:pointer;font-size:13px}',
      '#panel-rating .rt-hist-row{display:flex;align-items:center;gap:10px;padding:6px 8px;border:1px solid var(--trk-card-border);border-radius:10px}',
      '#panel-rating .rt-hist-row.active{border-color:var(--ui-forest, #2563eb)}',
      '#panel-rating .rt-hist-main{flex:1;min-width:0}',
      '#panel-rating .rt-hist-file{color:var(--trk-text);font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}',
      '#panel-rating .rt-hist-badge{font-size:12px;font-weight:600;color:var(--ui-forest, #2563eb);white-space:nowrap}',
      '#panel-rating .rt-hist-act{font-size:12px;padding:4px 10px;white-space:nowrap}',
      ':is(#panel-rating,.rt-portal) .rt-modal-x{background:none;border:0;font-size:24px;line-height:1;color:var(--trk-meta);cursor:pointer;padding:0 4px}',
      ':is(#panel-rating,.rt-portal) .rt-modal-box{max-height:calc(100vh - 32px);overflow:auto}',
      '#panel-rating .rt-up-box{width:min(440px,100%);gap:10px}',
      '#panel-rating .rt-drop[hidden]{display:none}',
      '#panel-rating .rt-up-file{font-weight:600;color:var(--trk-text);font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}',
      '#panel-rating .rt-drop{display:flex;flex-wrap:wrap;align-items:center;justify-content:center;gap:10px;padding:14px 12px;border:2px dashed var(--trk-input-border);border-radius:12px;cursor:pointer;text-align:center;color:var(--trk-text);transition:border-color .15s,background .15s}',
      '#panel-rating .rt-drop:focus-visible{outline:2px solid var(--ui-accent, #2e9e4f);outline-offset:2px}',
      '#panel-rating .rt-drop.over{border-color:var(--ui-accent, #2e9e4f);background:var(--uix-ra-181-235-123-p16, rgba(46,158,79,.1))}',
      '#panel-rating .rt-drop.busy{opacity:.6;pointer-events:none}',
      '#panel-rating .rt-drop-icon{font-size:22px;line-height:1}',
      '#panel-rating .rt-drop-text{font-weight:600}',
      '#panel-rating .rt-upload-status{font-size:13px;color:var(--trk-meta);min-height:1.2em;word-break:break-word}',
      '#panel-rating .rt-upload-status.err{color:var(--ui-err, #e74c3c)}',
      '#panel-rating .rl-date{display:flex;align-items:center;flex-wrap:wrap;gap:6px 10px;margin:10px 0 2px;color:var(--ui-text-2,var(--trk-meta));font-size:12px}',
      '#panel-rating .rl-date input{box-sizing:border-box;max-width:100%;min-width:0;padding:5px 8px;border:1px solid var(--trk-input-border);border-radius:8px;background:var(--trk-input-bg);color:var(--trk-text);font:inherit}',
      '#panel-rating .rl-date input:focus-visible{outline:2px solid var(--trk-accent);outline-offset:1px}',
      '#panel-rating .rl-caption{font-size:12px;color:var(--trk-meta);margin:8px 0 0;overflow-wrap:anywhere}',
      '#panel-rating .rl-card-title{padding-right:34px}',
      '#panel-rating .rl-src{grid-column:1/-1;margin-top:4px;font-size:11px;color:var(--trk-meta);text-align:center}',
      '#panel-rating .rl-chart{display:grid;grid-template-columns:auto max-content minmax(0,1fr);column-gap:6px}',
      '#panel-rating .rl-ylabel{writing-mode:vertical-rl;transform:rotate(180deg);text-align:center;font-size:12px;color:var(--trk-meta);align-self:end;height:300px}',
      '#panel-rating .rl-yticks{position:relative;min-width:22px;height:300px;margin-top:28px}',
      '#panel-rating .rl-ytick{position:absolute;right:0;transform:translateY(50%);font-size:11px;color:var(--trk-meta);white-space:nowrap}',
      '#panel-rating .rl-plot{position:relative;height:300px;margin-top:28px;border-left:1px solid var(--trk-meta);border-bottom:1px solid var(--trk-meta);display:flex;align-items:flex-end;justify-content:space-around;gap:6px;padding:0 6px}',
      '#panel-rating .rl-hgrid{position:absolute;left:0;right:0;height:0;border-top:1px dashed var(--trk-card-border)}',
      '#panel-rating .rl-col{position:relative;flex:1 1 0;max-width:64px;min-width:0;height:100%;display:flex;flex-direction:column;justify-content:flex-end}',
      '#panel-rating .rl-stack{position:relative;display:flex;flex-direction:column-reverse;border-radius:4px 4px 0 0}',
      '#panel-rating .rl-seg{flex:none;display:flex;align-items:center;justify-content:center;font-size:11px;overflow:hidden;white-space:nowrap}',
      '#panel-rating .rl-seg.lead{background:var(--ui-forest, #2563eb);color:var(--ui-lime, #fff)}',
      '#panel-rating .rl-seg.member{background:var(--ui-lime, #14b8a6);color:var(--uix-141414, #062b27)}',
      '#panel-rating .rl-stack > .rl-seg:last-child{border-radius:4px 4px 0 0}',
      '#panel-rating .rl-total{position:absolute;bottom:100%;left:50%;transform:translateX(-50%);margin-bottom:6px;font-size:12px;font-weight:800;color:var(--uix-0d0d0d, var(--trk-card-bg));background:var(--ui-accent, var(--trk-text));box-shadow:0 0 0 2px var(--trk-card-bg);border-radius:5px;padding:1px 5px;white-space:nowrap;z-index:4}',
      '#panel-rating .rl-xlabels{grid-column:3;display:flex;justify-content:space-around;gap:6px;padding:8px 6px 0 7px}',
      '#panel-rating .rl-xlabels span{flex:1 1 0;max-width:64px;min-width:0;text-align:center;font-size:12px;font-weight:600;color:var(--trk-text);white-space:nowrap}',
      '#panel-rating .rl-xaxis-label{grid-column:3;text-align:center;font-size:12px;color:var(--trk-meta);margin-top:4px}',
      '#panel-rating .rl-legend{grid-column:3;display:flex;justify-content:center;gap:14px;flex-wrap:wrap;margin-top:8px;font-size:12px;color:var(--trk-text)}',
      '#panel-rating .rl-legend i{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;vertical-align:-1px}',
      '#panel-rating .rl-chart.rl-has-norm{grid-template-columns:auto max-content minmax(0,1fr) max-content auto}',
      '#panel-rating .rl-yticks2 .rl-ytick{right:auto;left:0}',
      '#panel-rating .rl-ylabel2{transform:none}',
      '#panel-rating .rl-dot{position:absolute;left:50%;width:9px;height:9px;margin:0;border-radius:50%;transform:translate(-50%,50%);background:var(--ui-data-2, #f08c00);border:2px solid var(--trk-card-bg, #fff);box-sizing:border-box;z-index:3;cursor:default}',
      '#panel-rating .rl-line{position:absolute;left:0;top:0;width:100%;height:100%;overflow:visible;pointer-events:none;z-index:2}',
      '#panel-rating .rl-line polyline{fill:none;stroke:var(--ui-data-2, #f08c00);stroke-width:2;stroke-linejoin:round;stroke-linecap:round}',
      '#panel-rating .rl-legend i.rl-lg-line{height:3px;width:18px;border-radius:2px;vertical-align:3px;background:var(--ui-data-2, #f08c00)}',
      /* кнопки элементов: «Выгрузить в Excel» и карандаш правки (admin) — в правом верхнем углу карточки */
      '#panel-rating .rt-cols > .rt-card{position:relative;min-width:0;box-sizing:border-box}',
      '#panel-rating .rt-wrap{width:100%;min-width:0;box-sizing:border-box}',
      '#panel-rating .rt-chart{min-width:0;grid-template-columns:max-content minmax(0,1fr)}',
      '#panel-rating .rp-scroll{max-width:100%;min-width:0}',
      '#panel-rating select.rp-inp{width:100%;min-width:0;box-sizing:border-box;background:var(--trk-card-bg);color:var(--trk-text);border:1px solid var(--trk-border);border-radius:4px;padding:4px;font:inherit}',
      '#panel-rating .rl-cap-dot{position:absolute;left:50%;width:7px;height:7px;transform:translate(-50%,50%);background:var(--ui-data-3,#a855f7);border:2px solid var(--trk-card-bg,#1e293b);border-radius:50%;z-index:3;box-sizing:border-box}',
      '#panel-rating .rl-line polyline.rl-capacity-line{fill:none;stroke:var(--ui-data-3,#a855f7);stroke-width:3;stroke-linejoin:round;stroke-linecap:round}',
            '#panel-rating #ratingDirSwitch{display:inline-flex;gap:2px;padding:2px;margin-left:18px;border:1px solid rgba(100,116,139,.2)!important;border-radius:9px!important;overflow:visible;background:rgba(100,116,139,.12)!important;align-self:center}',
      '#panel-rating #ratingDirSwitch .btn-seg-btn{height:26px;padding:0 12px!important;font-size:12px!important;line-height:26px;border:0!important;border-radius:7px!important;background:transparent!important;color:var(--trk-meta, #64748b)!important;font-weight:500;white-space:nowrap;transition:background .12s,color .12s;cursor:pointer}',
      '#panel-rating #ratingDirSwitch .btn-seg-btn:hover:not(.active){background:rgba(100,116,139,.16)!important;color:var(--trk-text)!important}',
      '#panel-rating #ratingDirSwitch .btn-seg-btn.active{background:#fff!important;color:var(--uix-1c4415, #1d4ed8)!important;font-weight:650;box-shadow:0 1px 2px rgba(15,23,42,.18),0 0 0 1px rgba(15,23,42,.05)}',
      'body.trk-theme-dark #panel-rating #ratingDirSwitch, [data-trk-theme="dark"] #panel-rating #ratingDirSwitch, body:not(.trk-theme-light) #panel-rating #ratingDirSwitch{background:rgba(255,255,255,.05)!important;border:1px solid rgba(255,255,255,.14)!important}',
      'body.trk-theme-dark #panel-rating #ratingDirSwitch .btn-seg-btn, [data-trk-theme="dark"] #panel-rating #ratingDirSwitch .btn-seg-btn, body:not(.trk-theme-light) #panel-rating #ratingDirSwitch .btn-seg-btn{color:#cbd5e1!important}',
      'body.trk-theme-dark #panel-rating #ratingDirSwitch .btn-seg-btn:hover:not(.active), [data-trk-theme="dark"] #panel-rating #ratingDirSwitch .btn-seg-btn:hover:not(.active), body:not(.trk-theme-light) #panel-rating #ratingDirSwitch .btn-seg-btn:hover:not(.active){color:#ffffff!important;background:rgba(255,255,255,.1)!important}',
      'body.trk-theme-dark #panel-rating #ratingDirSwitch .btn-seg-btn.active, [data-trk-theme="dark"] #panel-rating #ratingDirSwitch .btn-seg-btn.active, body:not(.trk-theme-light) #panel-rating #ratingDirSwitch .btn-seg-btn.active{background:rgba(99,102,241,.25)!important;color:#c7d2fe!important;border:1px solid rgba(165,180,252,.35)!important;box-shadow:none!important}',
      '#panel-rating .rl-legend i.rl-capacity-legend{background:var(--ui-data-3,#a855f7);height:3px;width:18px;vertical-align:3px}',
      '#panel-rating .rt-card-tools{position:absolute;top:12px;right:12px;display:flex;gap:6px;z-index:4}',
      '#panel-rating .rt-cols > .rt-card > .rt-card-title{padding-right:84px}',
      '#panel-rating .rt-ibtn.busy{opacity:.6;cursor:progress}',
      '#panel-rating .rt-ibtn.on{background:var(--ui-accent, var(--trk-accent));border-color:var(--ui-accent, var(--trk-accent));color:var(--uix-0d0d0d, #fff)}',
      /* окно правки чисел графика */
      '#panel-rating .rt-modal-box.re-box{width:min(1000px,96vw);max-width:none;max-height:92vh;display:flex;flex-direction:column;gap:10px}',
      '#panel-rating .rt-modal-box.re-box.re-one{width:auto;max-width:96vw}',
      '#panel-rating .re-scroll{overflow:auto;max-height:58vh;border:1px solid var(--trk-card-border);border-radius:10px}',
      '#panel-rating .re-table{border-collapse:collapse;width:100%;font-size:13px}',
      '#panel-rating .re-table th,#panel-rating .re-table td{padding:4px 6px;border-bottom:1px solid var(--trk-card-border);text-align:left;color:var(--trk-text);white-space:nowrap}',
      '#panel-rating .re-table thead th{position:sticky;top:0;background:var(--trk-card-bg);font-weight:700;z-index:1;white-space:normal;min-width:70px}',
      '#panel-rating .re-table th.re-bank{position:sticky;left:0;background:var(--trk-card-bg);font-weight:600}',
      '#panel-rating .re-sum{color:var(--trk-meta);text-align:right}',
      '#panel-rating .re-inp{width:86px;box-sizing:border-box;padding:4px 6px;border:1px solid var(--trk-input-border);border-radius:6px;background:var(--trk-input-bg);color:var(--trk-text);font:inherit;text-align:right}',
      '#panel-rating .re-inp.changed{border-color:var(--ui-accent, #2e9e4f);background:var(--uix-ra-181-235-123-p16, rgba(46,158,79,.1))}',
      '#panel-rating .re-inp.bad{border-color:var(--ui-err, #e74c3c);background:rgba(231,76,60,.08)}',
      '#panel-rating .re-foot{display:flex;justify-content:flex-end;gap:8px}',
      '#panel-rating .re-bar{display:flex;flex-wrap:wrap;align-items:center;gap:8px}',
      '#panel-rating .re-bar .re-sp{flex:1}',
      '#panel-rating .re-sec{font-weight:700;font-size:13px;color:var(--trk-text);padding:8px 6px 4px}',
      '#panel-rating .re-qh{display:flex;align-items:center;gap:4px}',
      '#panel-rating .re-qname{width:112px;box-sizing:border-box;padding:3px 6px;border:1px solid var(--trk-input-border);border-radius:6px;background:var(--trk-input-bg);color:var(--trk-text);font:inherit;font-weight:700}',
      '#panel-rating .re-qname.changed{border-color:var(--ui-accent, #2e9e4f)}',
      '#panel-rating .re-qname.bad{border-color:var(--ui-err, #e74c3c);background:rgba(231,76,60,.08)}',
      '#panel-rating .re-qdel{border:0;background:none;color:var(--trk-meta);cursor:pointer;font-size:16px;line-height:1;padding:0 2px}',
      '#panel-rating .re-qdel:hover{color:var(--ui-err, #e74c3c)}',
      '#panel-rating .re-qlab{display:block;width:112px;text-align:right;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}',
      '#panel-rating .re-score{text-align:right;font-variant-numeric:tabular-nums}',
      '#panel-rating .re-h .re-inp{width:54px;padding:4px 5px}',
      '#panel-rating .re-h thead th.re-bh{text-align:right;min-width:0;white-space:nowrap}',
      '#panel-rating .re-h th.re-lab{position:static;font-weight:600;color:var(--trk-meta);white-space:nowrap;min-width:0}',
      '#panel-rating .re-h th.re-q{position:sticky;left:0;background:var(--trk-card-bg);min-width:0;vertical-align:middle;z-index:1}',
      '#panel-rating .re-h thead th.re-q{z-index:2}',
      '#panel-rating .re-h tr.re-g + tr th,#panel-rating .re-h tr.re-g + tr td{border-bottom-width:2px}',
      '#panel-rating .re-h .re-score{padding-right:11px}',
      '#panel-rating .re-score.re-file{color:var(--trk-meta)}',
      '#panel-rating .rt-parts{display:flex;flex-direction:column;gap:4px;margin:2px 0}',
      '#panel-rating .rt-part{display:flex;gap:8px;align-items:center;padding:5px 8px;border:1px solid var(--trk-card-border);border-radius:10px;color:var(--trk-text);font-size:13px;cursor:pointer}',
      '#panel-rating .rt-part.off{opacity:.6;cursor:default}',
      '#panel-rating .rt-part input{margin:0}',
      '#panel-rating .rt-part .rt-meta{display:block}',
      '#panel-rating .rt-parts-foot{display:flex;justify-content:flex-end;gap:8px}',
      /* режим редактирования таблицы проектов */
      '#panel-rating .rp-edit-acts{display:inline-flex;gap:6px}',
      '#panel-rating .rp-edit-acts[hidden]{display:none}',
      '#panel-rating .rp-inp{display:block;width:100%;min-width:3em;box-sizing:border-box;margin:0;padding:0;border:0;border-radius:3px;background:transparent;color:var(--trk-text);font:inherit;line-height:inherit;text-align:inherit;resize:none;overflow:hidden;white-space:pre-wrap;overflow-wrap:anywhere;field-sizing:content}',
      '#panel-rating .rp-inp:disabled{color:inherit;opacity:1;-webkit-text-fill-color:currentColor}',
      '#panel-rating tr.rp-gone td{opacity:.45;text-decoration:line-through}',
      '#panel-rating tr.rp-gone td .rp-rowdel{opacity:1;text-decoration:none}',
      '#panel-rating .rp-card.rp-editing .rp-table tbody td:first-child{position:relative;padding-left:26px}',
      '#panel-rating .rp-inp:focus{outline:2px solid var(--ui-accent, #2e9e4f);outline-offset:2px}',
      ':is(#panel-rating,.rt-portal) .rp-apr{display:inline-flex;align-items:center;gap:4px;margin-right:6px;padding:1px 7px;border-radius:9px;font-size:11px;font-weight:600;white-space:nowrap;vertical-align:middle}',
      ':is(#panel-rating,.rt-portal) .rp-apr-pending{background:rgba(230,162,60,.18);color:#8a5a00;border:1px solid rgba(230,162,60,.5)}',
      ':is(#panel-rating,.rt-portal) .rp-apr-rejected{background:rgba(220,70,70,.15);color:#a02020;border:1px solid rgba(220,70,70,.45)}',
      ':is(#panel-rating,.rt-portal) .rp-apr-act{display:inline-flex;gap:3px;margin-left:6px;vertical-align:middle}',
      ':is(#panel-rating,.rt-portal) .rp-apr-btn{width:22px;height:22px;padding:0;border:1px solid var(--ui-border, #d0d5dd);border-radius:6px;background:transparent;cursor:pointer;font-size:12px;line-height:1}',
      ':is(#panel-rating,.rt-portal) .rp-apr-btn.ok{color:#1a7f37;border-color:rgba(26,127,55,.5)}',
      ':is(#panel-rating,.rt-portal) .rp-apr-btn.no{color:#b42318;border-color:rgba(180,35,24,.45)}',
      ':is(#panel-rating,.rt-portal) .rp-apr-bar{display:inline-flex;align-items:center;gap:6px;margin-left:8px}',
      ':is(#panel-rating,.rt-portal) .rp-apr-count{display:inline-flex;align-items:center;gap:5px;padding:2px 9px;border-radius:10px;font-size:12px;font-weight:700;background:rgba(230,162,60,.18);color:#8a5a00;border:1px solid rgba(230,162,60,.55);cursor:pointer}',
      ':is(#panel-rating,.rt-portal) .rp-apr-count.zero{display:none}',
      'body.trk-theme-dark :is(#panel-rating,.rt-portal) :is(.rp-apr-pending,.rp-apr-count), [data-trk-theme="dark"] :is(#panel-rating,.rt-portal) :is(.rp-apr-pending,.rp-apr-count){color:#fbbf24;border-color:rgba(251,191,36,.55)}',
      'body.trk-theme-dark :is(#panel-rating,.rt-portal) .rp-apr-rejected, [data-trk-theme="dark"] :is(#panel-rating,.rt-portal) .rp-apr-rejected{background:rgba(248,113,113,.16);color:#fca5a5;border-color:rgba(248,113,113,.6)}',
      ':is(#panel-rating,.rt-portal) .rp-apr-btn[data-apr-retry]{color:var(--trk-text, #344054);border-color:currentColor;font-weight:700}',
      ':is(#panel-rating,.rt-portal) .rp-apr-modal{position:fixed;inset:0;z-index:10050;display:flex;align-items:center;justify-content:center;background:rgba(15,23,42,.45);padding:16px}',
      ':is(#panel-rating,.rt-portal) .rp-apr-dlg{width:min(760px,100%);max-height:86vh;overflow:auto;background:var(--ui-surface, #fff);color:var(--ui-text, #101828);border-radius:12px;box-shadow:0 18px 50px rgba(15,23,42,.35);padding:16px 18px}',
      ':is(#panel-rating,.rt-portal) .rp-apr-dlg h3{margin:0 0 10px;font-size:16px}',
      ':is(#panel-rating,.rt-portal) .rp-apr-item{border:1px solid var(--ui-border, #d0d5dd);border-radius:9px;padding:9px 11px;margin-bottom:9px}',
      ':is(#panel-rating,.rt-portal) .rp-apr-item .hd{font-size:13px;line-height:1.5;color:inherit;opacity:.88;margin-bottom:5px}',
      ':is(#panel-rating,.rt-portal) .rp-apr-item .lbl{font-weight:700;margin-bottom:4px}',
      ':is(#panel-rating,.rt-portal) .rp-apr-diff{font-size:12px;margin:2px 0}',
      ':is(#panel-rating,.rt-portal) .rp-apr-diff b{font-weight:700}',
      ':is(#panel-rating,.rt-portal) .rp-apr-foot{display:flex;gap:8px;justify-content:flex-end;margin-top:10px}',
      ':is(#panel-rating,.rt-portal) .rp-apr-reason{width:100%;min-height:56px;margin-top:6px;border:1px solid var(--ui-border, #d0d5dd);border-radius:7px;padding:6px 8px;font:inherit;font-size:13px;background:var(--ui-input-bg, #fff);color:inherit}',
      '#panel-rating td.rp-changed{background:var(--uix-ra-181-235-123-p16, rgba(46,158,79,.1))}',
      '#panel-rating tr.rp-new td{background:var(--uix-ra-181-235-123-p16, rgba(46,158,79,.1))}',
      '#panel-rating tr.rp-new td:first-child{position:relative;padding-left:26px}',
      '#panel-rating .rp-rowdel{position:absolute;left:4px;top:6px;width:18px;height:18px;padding:0;border:0;border-radius:50%;background:transparent;color:var(--trk-meta);cursor:pointer;font-size:13px;line-height:18px}',
      '#panel-rating .rp-rowdel:hover{background:var(--trk-card-border);color:var(--trk-text)}'
    ].join('\n');
    document.head.appendChild(s);
})();

function niceStep(max){
    if (!(max > 0)) return 1;
    var raw = max / 5, p = Math.pow(10, Math.floor(Math.log10(raw))), n = raw / p;
    return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p;
}

/* ---- «Таблица текущих проектов»: лист «Данные для расчета QlikSense», сортировка по любому столбцу ---- */
(function injectProjectsCss(){
    if (byId('trkRatingProjCss')) return;
    var s = document.createElement('style');
    s.id = 'trkRatingProjCss';
    s.textContent = [
      '#panel-rating .rp-card{margin-top:16px;min-width:0}',
      '#panel-rating .rp-top{display:flex;align-items:center;justify-content:space-between;gap:8px 14px;flex-wrap:wrap;margin-bottom:8px}',
      '#panel-rating .rp-top .rt-card-title{margin-bottom:0}',
      '#panel-rating .rp-tools{display:flex;align-items:center;gap:10px 14px;flex-wrap:wrap;margin-left:auto}',
      '#panel-rating .rp-badge{color:var(--trk-meta);font-weight:700}',
      '#panel-rating .rp-zoom{display:inline-flex;align-items:center;gap:8px;font-size:12px;color:var(--trk-meta)}',
      '#panel-rating .rp-zoom input[type=range]{width:120px;margin:0;accent-color:var(--ui-accent, #2e9e4f);cursor:pointer}',
      '#panel-rating .rp-zoom .rt-tbtn{min-width:56px;justify-content:center;padding:0 8px}',
      '#panel-rating .rp-head{display:flex;align-items:center;gap:6px 12px;flex-wrap:wrap;margin-bottom:8px}',
      '#panel-rating .rp-link{background:none;border:0;padding:0;font:inherit;color:var(--trk-accent);text-decoration:underline;cursor:pointer}',
      '#panel-rating .rp-scroll{overflow:auto;max-height:72vh;border:1px solid var(--trk-card-border);border-radius:10px;-webkit-overflow-scrolling:touch}',
      '#panel-rating .rp-table{border-collapse:separate;border-spacing:0;width:max-content;min-width:100%;font-size:calc(13px * var(--rp-z, 1));color:var(--trk-text)}',
      '#panel-rating .rp-table th,#panel-rating .rp-table td{border-bottom:1px solid var(--trk-card-border);border-right:1px solid var(--trk-card-border);padding:.45em .6em;vertical-align:top;text-align:left}',
      '#panel-rating .rp-table th:last-child,#panel-rating .rp-table td:last-child{border-right:0}',
      '#panel-rating .rp-table tbody tr:last-child td{border-bottom:0}',
      '#panel-rating .rp-table thead th{position:sticky;top:0;z-index:1;background:var(--trk-card-bg);padding:0;vertical-align:bottom;box-shadow:inset 0 -1px 0 var(--trk-card-border)}',
      '#panel-rating .rp-hbtn{display:flex;align-items:flex-end;gap:.3em;width:100%;min-height:100%;background:none;border:0;padding:.6em;font:inherit;font-weight:700;color:var(--trk-text);text-align:left;cursor:pointer;line-height:1.25}',
      '#panel-rating .rp-hbtn:hover,#panel-rating .rp-hbtn[aria-expanded="true"]{background:var(--trk-hover-row)}',
      '#panel-rating .rp-hbtn:focus-visible{outline:2px solid var(--trk-accent);outline-offset:-2px}',
      '#panel-rating .rp-ind{flex:none;font-size:.85em;color:var(--trk-meta);margin-left:auto}',
      '#panel-rating th.rp-sorted .rp-ind{color:var(--trk-accent)}',
      '#panel-rating th.rp-filtered .rp-ind::after{content:"";display:inline-block;width:.5em;height:.5em;margin-left:.25em;border-radius:50%;background:var(--trk-accent);vertical-align:middle}',
      '#panel-rating .rp-table td{white-space:pre-wrap;overflow-wrap:anywhere}',
      '#panel-rating .rp-table .rp-num{text-align:center;white-space:nowrap}',
      '#panel-rating .rp-table th.rp-num .rp-hbtn{justify-content:center}',
      '#panel-rating .rp-table .rp-w1{min-width:3.4em}',
      '#panel-rating .rp-table .rp-w2{min-width:8.5em;max-width:14em}',
      '#panel-rating .rp-table .rp-w3{min-width:16em;max-width:30em}',
      '#panel-rating .rp-table tbody tr:hover td{background:var(--trk-hover-row)}',
      '#panel-rating .rp-table td.rp-none{color:var(--trk-meta);text-align:left;padding:1.4em}',
      '#panel-rating .rp-more{display:inline-block;margin-left:.2em;padding:0 .4em;border:0;border-radius:.4em;background:var(--trk-hover-row);color:var(--trk-accent);font:inherit;font-weight:800;line-height:1.3;cursor:pointer}',
      '#panel-rating .rp-less{display:inline-block;margin-left:.4em;padding:0 .5em;border:1px solid var(--trk-card-border);border-radius:.4em;background:none;color:var(--trk-accent);font:inherit;font-size:.9em;line-height:1.4;cursor:pointer}',
      '#panel-rating .rp-more:focus-visible,#panel-rating .rp-less:focus-visible{outline:2px solid var(--trk-accent);outline-offset:1px}',
      '#panel-rating .rt-tip{position:fixed;z-index:10002;box-sizing:border-box;max-width:min(560px,calc(100vw - 16px));overflow:auto;padding:10px 12px;border-radius:10px;background:var(--trk-modal-bg,var(--trk-card-bg));color:var(--trk-text);border:1px solid var(--trk-card-border);box-shadow:0 10px 30px rgba(0,0,0,.35);font-size:13px;line-height:1.4;white-space:pre-wrap;overflow-wrap:anywhere}',
      '#panel-rating .rt-tip[hidden]{display:none}',
      '#panel-rating .rp-pop{position:fixed;z-index:10001;box-sizing:border-box;width:300px;max-width:calc(100vw - 16px);overflow:auto;display:flex;flex-direction:column;gap:6px;padding:12px;border-radius:12px;background:var(--trk-modal-bg,var(--trk-card-bg));color:var(--trk-text);border:1px solid var(--trk-card-border);box-shadow:0 12px 36px rgba(0,0,0,.35);font-size:13px}',
      '#panel-rating .rp-pop-cols{width:340px}',
      '#panel-rating .rp-pop-title{font-weight:700;overflow-wrap:anywhere}',
      '#panel-rating .rp-pop-sec{margin-top:4px;padding-top:8px;border-top:1px solid var(--trk-card-border);font-weight:700;font-size:12px;color:var(--trk-meta)}',
      '#panel-rating .rp-mi{display:flex;align-items:center;gap:8px;width:100%;box-sizing:border-box;padding:6px 8px;border:0;border-radius:8px;background:none;color:var(--trk-text);font:inherit;text-align:left;cursor:pointer}',
      '#panel-rating .rp-mi:hover{background:var(--trk-hover-row)}',
      '#panel-rating .rp-mi.on{background:var(--trk-hover-row);color:var(--trk-accent);font-weight:700}',
      '#panel-rating .rp-mi:focus-visible,#panel-rating .rp-pop input:focus-visible,#panel-rating .rp-pop button:focus-visible{outline:2px solid var(--trk-accent);outline-offset:-1px}',
      '#panel-rating .rp-search{width:100%;box-sizing:border-box;height:30px;padding:4px 10px;border:1px solid var(--trk-input-border);border-radius:8px;background:var(--trk-input-bg);color:var(--trk-text);font:inherit;font-size:12px}',
      '#panel-rating .rp-vals-act{display:flex;gap:14px;font-size:12px}',
      '#panel-rating .rp-vals{list-style:none;margin:0;padding:0;max-height:240px;overflow:auto;border:1px solid var(--trk-card-border);border-radius:8px}',
      '#panel-rating .rp-vals li[hidden]{display:none}',
      '#panel-rating .rp-vals label{display:flex;align-items:center;gap:8px;padding:4px 8px;cursor:pointer}',
      '#panel-rating .rp-vals label:hover{background:var(--trk-hover-row)}',
      '#panel-rating .rp-vt{flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}',
      '#panel-rating .rp-cnt{flex:none;font-size:11px;color:var(--trk-meta)}',
      '#panel-rating .rp-novals{padding:8px;color:var(--trk-meta);font-size:12px}',
      '#panel-rating .rp-pop-foot{display:flex;justify-content:flex-end;gap:6px;flex-wrap:wrap;margin-top:4px}',
      '#panel-rating .rp-pop-hint{font-size:12px}',
      '#panel-rating .rp-cols{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:2px}',
      '#panel-rating .rp-ci{display:flex;align-items:center;gap:6px;padding:3px 6px;border-radius:8px;border:1px solid transparent;background:var(--trk-hover-row);cursor:grab}',
      '#panel-rating .rp-ci.off label span{color:var(--trk-meta);text-decoration:line-through}',
      '#panel-rating .rp-ci.dragging{opacity:.45}',
      '#panel-rating .rp-ci.drop-before{border-top-color:var(--trk-accent)}',
      '#panel-rating .rp-ci.drop-after{border-bottom-color:var(--trk-accent)}',
      '#panel-rating .rp-ci label{flex:1 1 auto;min-width:0;display:flex;align-items:center;gap:8px;cursor:pointer;overflow-wrap:anywhere}',
      '#panel-rating .rp-grip{flex:none;color:var(--trk-meta);letter-spacing:-3px;font-size:12px;user-select:none}',
      '#panel-rating .rp-mv{flex:none;width:26px;height:24px;border:1px solid var(--trk-card-border);border-radius:6px;background:var(--trk-card-bg);color:var(--trk-text);font:inherit;cursor:pointer;padding:0}',
      '#panel-rating .rp-mv[disabled]{opacity:.35;cursor:default}'
    ].join('\n');
    document.head.appendChild(s);
})();

var SEASONS = { 'зима': 0, 'весна': 1, 'лето': 2, 'осень': 3 };
var RE_DATE = /^(\d{1,2})\.(\d{1,2})\.(\d{4})(?:\s+(\d{1,2}):(\d{2}))?$/;
var RE_SEASON = /^(зима|весна|лето|осень)\s+(\d{4})$/i;
var LS_KEY = 'trk.rating.projects.v1';        // порядок/скрытие столбцов и масштаб — в браузере
var CUT_WORDS = { 'название проекта': 4, 'комментарий': 6 };  // слов в свёрнутой ячейке
var CUT_LONG = 90;                             // прочие столбцы с очень длинным текстом — символов
var ZOOM = { min: 0, max: 100 };               // масштаб, %: 100 — обычный шрифт 13 px, 0 — половина (6,5 px)
function zoomScale(z){ return 0.5 + z / 200; }
function dict(){ return Object.create(null); }
var proj = { aprOpen: false, aprSel: dict(), src: null, cols: [], idx: dict(), kinds: [], width: [], cut: [], cutW: [], rows: [], editing: false, edits: dict(), added: [], deleted: dict(), saving: false,
    sort: { name: '', dir: 0 }, filters: dict(), open: dict(), order: [], hidden: dict(), zoom: 100, collapsed: false, menu: null, drag: null };

function norm(s){ return String(s == null ? '' : s).replace(/\s+/g, ' ').trim().toLowerCase(); }
(function loadPrefs(){
    try {
        var p = JSON.parse(localStorage.getItem(LS_KEY) || '{}') || {};
        if (Array.isArray(p.order)) proj.order = p.order.filter(function(x){ return typeof x === 'string'; });
        if (Array.isArray(p.hidden)) p.hidden.forEach(function(x){ if (typeof x === 'string') proj.hidden[x] = true; });
        var z = p.zoomPct;  // прежнее поле zoom (60–150%) не переносится: шкала другая
        if (typeof z === 'number' && z >= ZOOM.min && z <= ZOOM.max) proj.zoom = Math.round(z);
        proj.collapsed = p.collapsed === true;
    } catch (e) {}
})();
function savePrefs(){
    try { localStorage.setItem(LS_KEY, JSON.stringify({ order: proj.order, hidden: Object.keys(proj.hidden), zoomPct: proj.zoom, collapsed: !!proj.collapsed })); } catch (e) {}
}

function cellKind(v){
    if (v == null || v === '') return '';
    if (typeof v === 'number') return 'number';
    var s = String(v).trim();
    if (RE_DATE.test(s)) return 'date';
    if (RE_SEASON.test(s)) return 'season';
    return 'text';
}
function cellKey(v, kind){  // ключ для «своего» типа столбца, иначе null
    if (kind === 'number') return typeof v === 'number' ? v : null;
    var s = String(v).trim(), m;
    if (kind === 'date' && (m = s.match(RE_DATE))) return ((+m[3] * 100 + +m[2]) * 100 + +m[1]) * 10000 + (+m[4] || 0) * 100 + (+m[5] || 0);
    if (kind === 'season' && (m = s.match(RE_SEASON))) return +m[2] * 4 + SEASONS[m[1].toLowerCase()];
    return null;
}
function fmtCell(v){
    if (v == null) return '';
    if (typeof v === 'number') return Number.isInteger(v) ? String(v) : v.toLocaleString('ru-RU', { maximumFractionDigits: 6 });
    return String(v);
}
function valKey(t){ return String(t).trim() ? t : ''; }
function prepProjects(p){
    var raw = p.columns || [], rows = p.rows || [], seen = dict();
    proj.cols = raw.map(function(n){  // одинаковые заголовки различаем: «Имя (2)»
        var name = String(n == null ? '' : n).trim() || 'Столбец', k = name, c = 2;
        while (seen[k]) k = name + ' (' + (c++) + ')';
        seen[k] = true;
        return k;
    });
    proj.idx = dict();
    proj.cols.forEach(function(n, j){ proj.idx[n] = j; });
    proj.kinds = proj.cols.map(function(_, j){
        var cnt = { number: 0, date: 0, season: 0, text: 0 }, n = 0, maxLen = 0;
        rows.forEach(function(r){
            var k = cellKind(r[j]);
            if (!k) return;
            cnt[k]++; n++;
            maxLen = Math.max(maxLen, String(r[j]).length);
        });
        var best = ['number', 'date', 'season'].sort(function(a, b){ return cnt[b] - cnt[a]; })[0];
        proj.cutW[j] = CUT_WORDS[norm(raw[j])] || 0;
        proj.cut[j] = proj.cutW[j] ? 0 : (maxLen > 120 ? CUT_LONG : 0);
        proj.width[j] = norm(raw[j]) === '№' ? 0 :
            (proj.cut[j] || proj.cutW[j]) ? 3 : (maxLen > 8 || String(raw[j]).length > 12) ? 2 : 1;
        return (n && cnt[best] * 2 >= n) ? best : 'text';
    });
    proj.rows = rows.map(function(r, i){
        return { i: i, cells: r,
            text: proj.cols.map(function(_, j){ return fmtCell(r[j]); }),
            keys: proj.cols.map(function(_, j){
                var v = r[j];
                if (v == null || String(v).trim() === '') return [2, 0, ''];
                var k = cellKey(v, proj.kinds[j]);
                return k == null ? [1, 0, String(v)] : [0, k, ''];
            }) };
    });
    proj.open = dict();
    var order = proj.order.filter(function(n){ return n in proj.idx; });
    proj.cols.forEach(function(n, j){  // новый столбец встаёт за своим соседом слева из файла, а не в конец
        if (order.indexOf(n) >= 0) return;
        var at = 0;
        for (var q = j - 1; q >= 0; q--) { var pos = order.indexOf(proj.cols[q]); if (pos >= 0) { at = pos + 1; break; } }
        order.splice(at, 0, n);
    });
    proj.order = order;
    if (!(proj.sort.name in proj.idx)) proj.sort = { name: '', dir: 0 };
    Object.keys(proj.filters).forEach(function(n){ if (!(n in proj.idx)) delete proj.filters[n]; });
    if (!visCols().length) proj.hidden = dict();
}
function visCols(){
    return proj.order.filter(function(n){ return !proj.hidden[n]; }).map(function(n){ return proj.idx[n]; });
}
function activeFilters(){
    return Object.keys(proj.filters).filter(function(n){ var f = proj.filters[n]; return f && (f.nonEmpty || f.values); });
}
/* v1.21: фильтр направления скрывает только строки другого направления («Р» при «Корпоративном», «К» при
   «Розничном»). «К/Р», «-», пусто и прочие значения показываются в обоих направлениях целым проектом
   (в рейтинге они учитываются по 50 %, сервер: _dir_share). Значения направления сервер уже нормализовал. */
var DIR_OPPOSITE = { corp: 'Р', retail: 'К' };
function dirCol(){
    for (var j = 0; j < proj.cols.length; j++) {
        var n = String(proj.cols[j]).replace(/\s+/g, ' ').trim().toLowerCase();
        if (n === 'направление' || n === 'direction') return j;
    }
    return -1;
}
function passes(r){
    var opp = DIR_OPPOSITE[st.dir], dj = opp ? dirCol() : -1;
    if (dj >= 0 && String(r.text[dj] == null ? '' : r.text[dj]).replace(/\s+/g, ' ').trim().toUpperCase() === opp) return false;
    var names = Object.keys(proj.filters);
    for (var k = 0; k < names.length; k++) {
        var f = proj.filters[names[k]], t = valKey(r.text[proj.idx[names[k]]]);
        if (f.nonEmpty && !t) return false;
        if (f.values && !(t in f.values)) return false;
    }
    return true;
}
function cmpKeys(x, y){
    if (x[0] !== y[0]) return x[0] - y[0];
    return x[0] === 0 ? x[1] - y[1] : x[0] === 1 ? x[2].localeCompare(y[2], 'ru', { numeric: true, sensitivity: 'base' }) : 0;
}
function viewRows(){
    var list = proj.rows.filter(passes);
    var c = proj.idx[proj.sort.name], dir = proj.sort.dir;
    if (c == null || !dir) return list.reverse();  // без сортировки — от последней строки к первой
    list.sort(function(a, b){
        var x = a.keys[c], y = b.keys[c];
        if (x[0] !== y[0]) return x[0] - y[0];  // пустые ячейки всегда внизу
        return (cmpKeys(x, y) * dir) || (a.i - b.i);
    });
    return list;
}
function colCls(j){ return 'rp-w' + proj.width[j] + (proj.kinds[j] === 'number' ? ' rp-num' : ''); }
function cellText(r, j){ return r.text[j]; }
function projectInput(j, val, attrs){
    var keys = { 'квартал': 'quarter', 'quarter': 'quarter', 'направление': 'direction', 'direction': 'direction',
        'вид проекта': 'project_type', 'тип проекта': 'project_type', 'project_type': 'project_type',
        'карман': 'pocket', 'pocket': 'pocket', 'инициатива ува по тб?': 'initiative',
        'инициатива ува по тб': 'initiative', 'initiative': 'initiative' };
    var field = keys[String(proj.cols[j]).replace(/\s+/g, ' ').trim().toLowerCase()], choices = proj.src && proj.src.choices;
    if (field && choices && choices[field]) {
        var values = [''].concat(choices[field]);
        if (val !== '' && values.indexOf(val) < 0) values.push(val);
        return '<select' + attrs + '>' + values.map(function(v){
            return '<option value="' + esc(v) + '"' + (v === val ? ' selected' : '') + '>' + esc(v || '—') + '</option>';
        }).join('') + '</select>';
    }
    return '<textarea' + attrs + ' rows="1" spellcheck="false">' + esc(val) + '</textarea>';
}
function cellInner(r, j){
    if (proj.editing) {
        var key = r.i + ':' + j, val = key in proj.edits ? proj.edits[key] : r.text[j];
        var attrs = ' class="rp-inp" data-i="' + r.i + '" data-j="' + j + '" aria-label="' + esc(proj.cols[j]) + '"' +
            (proj.deleted[r.i] ? ' disabled' : '');
        return projectInput(j, val, attrs);
    }
    var t = cellText(r, j), lim = proj.cut[j], lw = proj.cutW[j];
    if (!lim && !lw) return esc(t);
    var flat = t.replace(/\s+/g, ' ').trim(), prev;
    if (lw) {  // «Название проекта» — 4 слова, «Комментарий» — 6 слов
        var words = flat ? flat.split(' ') : [];
        if (words.length <= lw) return esc(t);
    } else if (flat.length <= lim) return esc(t);
    if (proj.open[r.i + ':' + j]) {
        return '<div class="rp-full">' + esc(t) + '<button type="button" class="rp-less" aria-expanded="true" title="Свернуть текст">Скрыть</button></div>';
    }
    if (lw) prev = words.slice(0, lw).join(' ');
    else { var sp = flat.lastIndexOf(' ', lim), cut = sp > lim * 0.6 ? sp : lim; prev = flat.slice(0, cut); }
    prev = prev.replace(/[\s,.;:\u2013\u2014-]+$/, '');
    return '<div class="rp-cut"><span class="rp-prev">' + esc(prev) + '</span>' +
        '<button type="button" class="rp-more" aria-expanded="false" aria-label="Показать текст полностью" title="Показать полностью">…</button></div>';
}
function fitInp(el){  // поле правки растёт по высоте под текст: ничего не скрывается
    if (!el || el.tagName !== 'TEXTAREA') return;
    el.style.height = 'auto';
    el.style.height = el.scrollHeight + 'px';
}
function fitAllInps(){  // все поля разом: запись → одно чтение → запись (один пересчёт раскладки вместо одного на каждое поле)
    var a = [].slice.call(document.querySelectorAll('#ratingProjects textarea.rp-inp'));
    a.forEach(function(el){ el.style.height = 'auto'; });
    var h = a.map(function(el){ return el.scrollHeight; });
    a.forEach(function(el, i){ el.style.height = h[i] + 'px'; });
}
function newRowsHtml(vis){  // новые строки (режим редактирования) — над таблицей, вне фильтров и сортировки
    if (!proj.editing || !proj.added.length) return '';
    return proj.added.map(function(a, n){
        return '<tr class="rp-new" data-n="' + n + '">' + vis.map(function(j, k){
            var val = a[j] == null ? '' : a[j];
            var attrs = ' class="rp-inp" data-n="' + n + '" data-j="' + j + '" aria-label="Новая строка: ' + esc(proj.cols[j]) + '"';
            var del = k ? '' : '<button type="button" class="rp-rowdel" data-n="' + n + '" title="Убрать новую строку" aria-label="Убрать новую строку">✕</button>';
            return '<td data-c="' + j + '" class="' + colCls(j) + '">' + del +
                (j === nameColIdx() ? nameInput(val, attrs) : projectInput(j, val, attrs)) + '</td>';
        }).join('') + '</tr>';
    }).join('');
}
/* v1.22: задачи на этапе «Оценка ТБ» подсвечиваются; название проекта — вручную или из списка завершённых задач */
function taskHints(){ var h = st.data && st.data.task_hints; return h || { eval: [], done: [] }; }
function colByName(name){ for (var j = 0; j < proj.cols.length; j++) if (norm(proj.cols[j]) === name) return j; return null; }
function nameColIdx(){ return colByName('название проекта'); }
function fmtDay(s){ var m = String(s || '').slice(0, 10).split('-'); return m.length === 3 ? m[2] + '.' + m[1] + '.' + m[0] : String(s || ''); }
function evalRowMap(){
    var m = dict();
    (taskHints().eval || []).forEach(function(x){ if (x.row_pos != null) m[String(x.row_pos)] = x; });
    return m;
}
function evalOfRow(r, em){
    var pos = (proj.src && proj.src.row_pos) || [], rp = pos[r.i];
    return rp == null ? null : ((em || evalRowMap())[String(rp)] || null);
}
function evalTagHtml(x){
    return x ? '<span class="rp-eval-tag" title="' + esc((x.kind === 'other' ? 'Задача' : 'Проверка') + ' на этапе «Оценка ТБ»: выставьте баллы банкам') + '">⚑ Оценка ТБ</span>' : '';
}
function nameInput(val, attrs){
    return '<input type="text"' + attrs.replace('class="rp-inp"', 'class="rp-inp rp-name-inp"') + ' list="rpTaskList" autocomplete="off"' +
        ' placeholder="Название вручную или выбор из завершённых" title="Введите название проекта вручную или выберите из списка завершённых задач" value="' + esc(val) + '">';
}
function renderTaskList(){
    var dl = byId('rpTaskList');
    if (!dl) return;
    dl.innerHTML = (taskHints().done || []).map(function(x){
        var meta = [x.kind === 'other' ? 'Задача' : 'АП', x.completed_at ? 'завершена ' + fmtDay(x.completed_at) : 'завершена', x.direction || ''].filter(Boolean).join(' · ');
        return '<option value="' + esc(x.name) + '" label="' + esc(meta) + '"></option>';
    }).join('');
}
function taskByName(v){
    var k = norm(v);
    if (!k) return null;
    var h = taskHints(), all = (h.done || []).concat(h.eval || []);
    for (var i = 0; i < all.length; i++) if (norm(all[i].name) === k) return all[i];
    return null;
}
function fillFromTask(a, x){  // направление и карман — только в пустые поля и только значения из справочника таблицы
    var out = [], ch = (proj.src && proj.src.choices) || {};
    [[colByName('направление'), x.direction, 'direction'], [colByName('карман'), x.pocket, 'pocket']].forEach(function(p){
        if (p[0] == null || !p[1] || String(a[p[0]] == null ? '' : a[p[0]]).trim()) return;
        if (ch[p[2]] && ch[p[2]].indexOf(p[1]) < 0) return;  // нет в справочнике: сервер не примет, пользователь выберет сам
        a[p[0]] = p[1]; out.push(p[0]);
    });
    return out;
}
function autofillFromTask(inp, a){
    if (+inp.getAttribute('data-j') !== nameColIdx()) return;
    var x = taskByName(inp.value), tr = inp.closest('tr');
    if (!x || !tr) return;
    fillFromTask(a, x).forEach(function(j){
        var el = tr.querySelector('.rp-inp[data-j="' + j + '"]');
        if (!el) return;
        el.value = a[j]; fitInp(el);
    });
}
function renderEvalBar(){
    var b = byId('rpEvalBar');
    if (!b) return;
    var list = taskHints().eval || [];
    proj.hintSig = JSON.stringify((st.data && st.data.task_hints) || null);
    if (!list.length) { b.hidden = true; b.innerHTML = ''; return; }
    var todo = list.filter(function(x){ return !x.in_table; }).length;
    b.innerHTML = '<div class="rp-eval-title">⚑ На этапе «Оценка ТБ»: ' + list.length + ' — выставьте баллы' +
        (todo ? '<span class="rp-eval-todo">без строки в таблице: ' + todo + '</span>' : '') + '</div><div class="rp-eval-list">' +
        list.map(function(x, k){
            var when = x.reason === 'stage' && x.stage_start ? 'этап с ' + fmtDay(x.stage_start) : 'статус «Оценка»';
            return '<div class="rp-eval-item' + (x.in_table ? ' rp-eval-done' : '') + '">' +
                '<span class="rp-eval-kind">' + (x.kind === 'other' ? 'Задача' : 'АП') + '</span>' +
                '<span class="rp-eval-name" title="' + esc(x.name) + '">' + esc(x.name) + '</span>' +
                '<span class="rp-eval-when">' + esc(when) + '</span>' +
                (x.in_table ? '<button type="button" class="rt-tbtn rp-eval-go" data-eval-go="' + k + '" title="Прокрутить таблицу к строке проекта">✓ В таблице ↓</button>'
                    : '<button type="button" class="rt-tbtn rt-primary rp-eval-add" data-eval-add="' + k + '" title="Добавить строку с этим названием, направлением и карманом">+ Оценить</button>') +
                '</div>';
        }).join('') + '</div>';
    b.hidden = false;
}
function syncHints(){
    if (JSON.stringify((st.data && st.data.task_hints) || null) === proj.hintSig) return;
    if (!proj.editing && byId('ratingProjectsScroll')) refreshProjects();
    else { renderEvalBar(); renderTaskList(); }
}
function evalAdd(k){
    var x = (taskHints().eval || [])[k];
    if (!x) return;
    if (!proj.editing) toggleProjEdit();
    if (!proj.editing) return;
    var nj = nameColIdx(), qj = colByName('квартал'), n = -1;
    if (nj != null) proj.added.forEach(function(r, i){ if (n < 0 && norm(r[nj]) === norm(x.name)) n = i; });
    if (n < 0) {  // повторное «+ Оценить» не плодит дубль: фокус на уже добавленную строку
        addProjRow();
        var a = proj.added[0];
        if (!a) return;
        if (nj != null) a[nj] = x.name;
        fillFromTask(a, x);
        refreshProjects(); syncProjEditTools();
        n = 0;
    } else if (window.trkNotify) window.trkNotify('Строка для этой задачи уже добавлена — заполните квартал и баллы', 'info');
    var tr = document.querySelector('#ratingProjects tr.rp-new[data-n="' + n + '"]');
    if (tr && n) tr.scrollIntoView({ block: 'center' });
    var f = tr && tr.querySelector('.rp-inp[data-j="' + (qj == null ? nj : qj) + '"]');
    if (f) f.focus({ preventScroll: true });
}
function evalGo(k){
    var x = (taskHints().eval || [])[k];
    if (!x || x.row_pos == null) return;
    if (proj.collapsed) toggleCollapse();
    var pos = (proj.src && proj.src.row_pos) || [], i = pos.indexOf(x.row_pos);
    var tr = i < 0 ? null : document.querySelector('#ratingProjects tr[data-i="' + i + '"]');
    if (!tr) { if (window.trkNotify) window.trkNotify('Строка проекта скрыта фильтрами таблицы', 'error'); return; }
    tr.scrollIntoView({ block: 'center' });
    tr.classList.add('rp-eval-flash');
    setTimeout(function(){ tr.classList.remove('rp-eval-flash'); }, 1600);
}
(function(){
    if (byId('trkRatingEvalCss')) return;
    var el = document.createElement('style'); el.id = 'trkRatingEvalCss';
    el.textContent = [
        '#panel-rating .rp-eval-bar{margin:0 0 8px;padding:8px 10px;border:1px solid #f59e0b;border-left-width:4px;border-radius:6px;background:color-mix(in srgb,#f59e0b 10%,var(--trk-card-bg));color:var(--trk-text)}',
        '#panel-rating .rp-eval-bar[hidden]{display:none!important}',
        '#panel-rating .rp-eval-title{display:flex;align-items:center;gap:10px;font-weight:700;margin-bottom:6px}',
        '#panel-rating .rp-eval-todo{font-weight:600;font-size:12px;padding:1px 8px;border-radius:9px;background:#f59e0b;color:#1f2937}',
        '#panel-rating .rp-eval-list{display:flex;flex-direction:column;gap:4px;max-height:140px;overflow:auto}',
        '#panel-rating .rp-eval-item{display:flex;align-items:center;gap:8px;min-width:0}',
        '#panel-rating .rp-eval-kind{flex:none;min-width:44px;box-sizing:border-box;text-align:center;font-size:11px;font-weight:700;padding:0 6px;border:1px solid #f59e0b;border-radius:9px;background:#f59e0b;color:#1f2937}',
        '#panel-rating .rp-eval-done .rp-eval-kind{background:transparent;color:var(--trk-text)}',
        '#panel-rating .rp-eval-name{flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}',
        '#panel-rating .rp-eval-when{flex:none;font-size:12px;opacity:.8;white-space:nowrap}',
        '#panel-rating .rp-eval-item .rt-tbtn{flex:none}',
        '#panel-rating tr.rp-eval-row > td:not(.rp-changed){background:color-mix(in srgb,#f59e0b 9%,var(--trk-card-bg))}',
        '#panel-rating tr.rp-eval-row > td:first-child{box-shadow:inset 4px 0 0 #f59e0b}',
        '#panel-rating .rp-eval-tag{display:table;margin:3px auto 0;padding:0 6px;border-radius:9px;background:#f59e0b;color:#1f2937;font-size:11px;font-weight:700;white-space:nowrap}',
        '#panel-rating tr.rp-eval-flash > td{box-shadow:inset 0 2px 0 #f59e0b,inset 0 -2px 0 #f59e0b}',
        '#panel-rating tr.rp-eval-flash > td:first-child{box-shadow:inset 4px 0 0 #f59e0b,inset 0 2px 0 #f59e0b,inset 0 -2px 0 #f59e0b}',
        '#panel-rating tr.rp-eval-flash > td:last-child{box-shadow:inset -2px 0 0 #f59e0b,inset 0 2px 0 #f59e0b,inset 0 -2px 0 #f59e0b}',
        '#panel-rating input.rp-name-inp{width:100%;min-width:0;box-sizing:border-box;background:var(--trk-card-bg);color:var(--trk-text);border:1px solid var(--trk-border);border-radius:4px;padding:4px;font:inherit}'
    ].join('');
    document.head.appendChild(el);
})();
function aprData(){
    var a = (st.data && st.data.approvals) || null;
    return a || { pending: [], rejected: [], count: 0, can_approve: false, by_row: {} };
}
function aprOfRow(r){
    var pos = (proj.src && proj.src.row_pos) || [];
    var rp = pos[r.i];
    if (rp == null) return null;
    return (aprData().by_row || {})[String(rp)] || null;
}
function aprCellHtml(r){
    var a = aprOfRow(r);
    if (!a) return '';
    if (a.status === 'approved') return '<span class="rp-apr rp-apr-approved">✓ Согласовано</span>';
    if (a.status === 'pending') {
        var h = '<span class="rp-apr rp-apr-pending" title="Изменение на согласовании у супер-администратора">⏳ На согласовании</span>';
        if (aprData().can_approve) {
            h += '<span class="rp-apr-act"><button type="button" class="rp-apr-btn ok" data-apr-ok="' + a.id + '" title="Согласовать">✓</button>' +
                 '<button type="button" class="rp-apr-btn no" data-apr-no="' + a.id + '" title="Отклонить">✕</button></span>';
        }
        return h;
    }
    if (a.status === 'rejected') {
        var tip = (a.action === 'delete' ? 'Удаление не согласовано' : 'Не согласовано') + (a.decided_by ? ' (' + a.decided_by + ')' : '') +
            (a.reason ? '. Причина: ' + a.reason : '') + (a.action === 'delete' ? '' : '. В рейтинг не входит. Измените или удалите запись: правка снова уйдёт на согласование');
        return '<span class="rp-apr rp-apr-rejected" title="' + esc(tip) + '">✕ Не согласовано</span>' +
            (a.own ? '<span class="rp-apr-act"><button type="button" class="rp-apr-btn" data-apr-retry="' + a.id + '" title="Отправить на согласование снова без изменений">↻</button></span>' : '');
    }
    return '';
}
function aprPendingForRow(r){
    var pos = (proj.src && proj.src.row_pos) || [];
    return pos[r.i];
}
function projBody(list, vis){
    var em = evalRowMap();
    return list.map(function(r){
        var gone = proj.editing && !!proj.deleted[r.i], ev = evalOfRow(r, em);
        return '<tr data-i="' + r.i + '"' + ((gone || ev) ? ' class="' + (gone ? 'rp-gone' : '') + (ev ? ' rp-eval-row' : '') + '"' : '') + '>' + vis.map(function(j, k){
            var del = proj.editing && !k ? '<button type="button" class="rp-rowdel rp-rowdel-old" data-i="' + r.i + '"' +
                (gone ? ' title="Вернуть строку" aria-label="Вернуть строку">↺' : ' title="Удалить строку" aria-label="Удалить строку">✕') + '</button>' : '';
            return '<td data-c="' + j + '" class="' + colCls(j) + (proj.editing && (r.i + ':' + j) in proj.edits ? ' rp-changed' : '') + '">' + (k === 0 ? aprCellHtml(r) : '') + del + cellInner(r, j) + (k === 0 ? evalTagHtml(ev) : '') + '</td>';
        }).join('') + '</tr>';
    }).join('');
}
function projHead(vis){
    return '<tr>' + vis.map(function(j){
        var name = proj.cols[j], sorted = proj.sort.name === name && proj.sort.dir;
        var f = proj.filters[name], filtered = !!(f && (f.nonEmpty || f.values));
        var aria = sorted ? (proj.sort.dir > 0 ? 'ascending' : 'descending') : 'none';
        var ind = sorted ? (proj.sort.dir > 0 ? '▲' : '▼') : '▾';
        var open = !!(proj.menu && proj.menu.type === 'col' && proj.menu.name === name);
        return '<th class="' + colCls(j) + (sorted ? ' rp-sorted' : '') + (filtered ? ' rp-filtered' : '') + '" aria-sort="' + aria + '">' +
            '<button type="button" class="rp-hbtn" data-col="' + j + '" aria-haspopup="dialog" aria-expanded="' + open + '"' +
            ' title="Сортировка и фильтр: ' + esc(name) + (filtered ? ' (фильтр включён)' : '') + '">' +
            '<span>' + esc(name) + '</span><span class="rp-ind" aria-hidden="true">' + ind + '</span></button></th>';
    }).join('') + '</tr>';
}
function projMetaHtml(shown){
    var total = proj.rows.length, all = (proj.src && proj.src.total) || total, nf = activeFilters().length;
    var s = esc('Строк: ' + shown + (shown !== total ? ' из ' + total : '') +
        (all > total ? ' (в файле ' + all + ', загружены первые ' + total + ')' : ''));
    if (nf) return s + ' · фильтров: ' + nf + ' · <button type="button" class="rp-link" id="rpResetFilters">Сбросить фильтры</button>';
    return s;
}
function renderProjTools(){
    var t = byId('ratingProjectsTools');
    if (!t || byId('rpColsBtn')) return;
    t.innerHTML = '<button type="button" class="rt-ibtn" id="rpEditBtn" hidden aria-pressed="false" title="Редактировать таблицу" aria-label="Редактировать таблицу текущих проектов">' + ICON_EDIT + '</button>' +
        '<span class="rp-edit-acts" id="rpEditActs" hidden><button type="button" class="rt-tbtn" id="rpAddRow" title="Добавить строку в таблицу">+ Строка</button>' +
        '<button type="button" class="rt-tbtn rt-primary" id="rpEditSave">Сохранить</button>' +
        '<button type="button" class="rt-tbtn" id="rpEditCancel">Отмена</button></span>' +
        '<button type="button" class="rt-tbtn" id="rpColsBtn" aria-haspopup="dialog" aria-expanded="false" title="Какие колонки показывать и в каком порядке">' +
        '☰ Колонки <span class="rp-badge" id="rpColsBadge"></span></button>' +
        '<div class="rp-zoom"><label for="rpZoom">Масштаб</label>' +
        '<input type="range" id="rpZoom" min="' + ZOOM.min + '" max="' + ZOOM.max + '" step="10" value="' + proj.zoom + '">' +
        '<span class="rp-znum"><input type="number" id="rpZoomNum" min="' + ZOOM.min + '" max="' + ZOOM.max + '" step="1" inputmode="numeric" value="' + proj.zoom + '" aria-label="Масштаб таблицы, %">%</span></div>' +
        '<span class="rp-apr-bar" id="rpAprBar"></span>';
    syncAprBar();
}
(function(){var el=document.createElement('style');el.textContent=`
#rpAprModal{position:fixed;inset:0;z-index:12000;display:flex;align-items:center;justify-content:center;padding:16px;box-sizing:border-box;background:rgba(0,0,0,.5);color:var(--trk-text)}
#rpAprModal[hidden]{display:none!important}
.tracker-tab .rating-approval-badge{display:inline-flex;align-items:center;justify-content:center;min-width:18px;height:18px;margin-left:6px;padding:0 6px;box-sizing:border-box;border-radius:9px;background:#d97706;color:#fff;font-size:11px;font-weight:700;line-height:1}.tracker-tab .rating-approval-badge[hidden]{display:none}
#rpAprModal .rp-apr-head{position:sticky;top:-20px;z-index:2;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin:-20px -20px 12px;padding:16px 20px 12px;background:var(--trk-modal-bg,var(--trk-card-bg));border-bottom:1px solid var(--trk-card-border)}#rpAprModal .rp-apr-head h3{margin:0}
#rpAprBar[hidden]{display:none!important}#rpAprModal .rt-tbtn.rp-apr-allbtn,#rpAprBar .rt-tbtn.rp-apr-allbtn{border-color:var(--trk-accent);color:var(--trk-accent);font-weight:700}#rpAprModal .rp-apr-warn{color:#b45309;font-weight:600}#rpAprModal .rp-apr-note{font-size:13px}#rpAprModal .rp-apr-dlg{box-sizing:border-box;width:min(720px,100%);max-height:calc(100dvh - 32px);overflow:auto;background:var(--trk-modal-bg,var(--trk-card-bg));color:var(--trk-text);border:1px solid var(--trk-card-border);border-radius:14px;padding:20px;overflow-wrap:anywhere}
#rpAprModal .rt-tbtn{font:inherit;font-size:13px;padding:7px 10px;border:1px solid var(--trk-input-border);background:var(--trk-input-bg);color:var(--trk-text);border-radius:8px;cursor:pointer}#rpAprModal .rt-tbtn:disabled{opacity:.5;cursor:wait}
#rpAprModal .rp-apr-field{display:flex;flex-direction:column;gap:4px;margin:8px 0}#rpAprModal input,#rpAprModal textarea{box-sizing:border-box;width:100%;min-height:34px;background:var(--trk-input-bg);color:var(--trk-text);border:1px solid var(--trk-input-border);border-radius:6px;padding:6px;font:inherit}#rpAprModal textarea{min-height:90px}
#rpAprModal .rp-apr-act,#rpAprModal .rp-apr-foot,#rpAprBar{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}.rp-apr-approved{color:var(--trk-accent);font-size:11px;font-weight:600}#rpAprModal .hd{color:var(--trk-text);font-size:13px;opacity:1}#rpAprModal .rp-apr-diff{font-size:14px;line-height:1.5}#rpAprModal [data-apr-ok]{border-color:var(--trk-accent);font-weight:700}#rpAprModal [data-apr-no]{font-weight:600}
`;document.head.appendChild(el);})();
var aprBusy = false, aprFocus = null;
function aprPlural(n){var m10=n%10,m100=n%100;if(m10===1&&m100!==11)return 'запись';if(m10>=2&&m10<=4&&(m100<10||m100>=20))return 'записи';return 'записей';}
function aprSetTabBadge(n,canApprove){
    var tab = document.querySelector('.tracker-tab[data-tab="rating"]'); if (!tab) return;
    var badge = tab.querySelector('.rating-approval-badge');
    if (!badge) { badge = document.createElement('span'); badge.className = 'rating-approval-badge'; tab.appendChild(badge); }
    var show = !!(canApprove && n > 0);
    badge.textContent = show ? String(n) : '';
    badge.hidden = !show;
    if (show) { badge.title = n + ' ' + aprPlural(n) + ' ждут согласования'; tab.setAttribute('data-apr-pending', String(n)); }
    else { badge.removeAttribute('title'); tab.removeAttribute('data-apr-pending'); }
}
function syncAprBar(){
    var a = aprData(), n = a.count || 0;
    if (st.data && st.data.approvals) aprSetTabBadge(n, a.can_approve);
    var b = byId('rpAprBar'); if (!b) return;
    b.innerHTML = '<button type="button" class="rp-apr-count" id="rpAprCount" title="Открыть список записей на согласовании">⏳ ' + n + ' на согласовании</button>' +
      (a.can_approve && n ? '<button type="button" class="rt-tbtn rp-apr-allbtn" id="rpAprAllBar" data-apr-all="1">✓ Согласовать все (' + n + ')</button>' : '') +
      (a.rejected || []).filter(function(x){ return !x.in_table; }).map(function(x){ return '<button type="button" class="rt-tbtn" data-apr-draft="' + x.id + '">✎ Черновик: ' + esc(x.label || 'запись') + '</button>'; }).join('');
    b.hidden = !(st.data && st.data.can_edit);
}
function aprModalHtml(){
    var a = aprData(), list = a.pending || [], can = !!a.can_approve;
    var h = '<div class="rp-apr-dlg"><div class="rp-apr-head"><h3 id="rpAprTitle">Записи на согласовании (' + list.length + ')</h3>' +
        (can && list.length ? '<button class="rt-tbtn rp-apr-allbtn" type="button" id="rpAprAllTop" data-apr-all="1">✓ Согласовать все (' + list.length + ')</button>' : '') + '</div>';
    if (!list.length) h += '<p>Нет записей, ожидающих согласования.</p>';
    else if (!can) h += '<p class="rp-apr-note">Записи согласует супер-администратор. Каждая согласованная запись сразу становится видна пользователям и гостям.</p>';
    list.forEach(function(x){
      h += '<article class="rp-apr-item" data-apr-item="'+x.id+'"><div class="hd">'+esc(x.author || 'Система')+' · '+esc(x.ts)+' · '+(x.action==='delete'?'удаление':x.action==='add'?'новая запись':'изменение')+'</div><div class="lbl">'+esc(x.label)+'</div>';
      (x.changes || []).forEach(function(c){h+='<div class="rp-apr-diff"><b>'+esc(c.col)+':</b> '+esc(c.old==null?'не было':String(c.old))+' → '+esc(c.new==null?'—':String(c.new))+'</div>';});
      if (can) h += '<div class="rp-apr-act"><button class="rt-tbtn" type="button" data-apr-ok="'+x.id+'">✓ Согласовать</button><button class="rt-tbtn" type="button" data-apr-no="'+x.id+'">✕ Отклонить</button></div>';
      h += '</article>';
    });
    return h+'<div class="rp-apr-foot"><button class="rt-tbtn" type="button" data-apr-close="1">Закрыть</button></div></div>';
}
function aprCap(t){ return t ? t.charAt(0).toUpperCase() + t.slice(1) : t; }
function aprAllIds(){ return (aprData().pending || []).map(function(x){ return x.id; }); }
function aprAskAll(){
    var list = aprData().pending || [];
    if (!list.length || !aprData().can_approve) return;
    var add = 0, edit = 0, del = 0, parts = [];
    list.forEach(function(x){ if (x.action === 'add') add++; else if (x.action === 'delete') del++; else edit++; });
    if (add) parts.push('новых записей: ' + add); if (edit) parts.push('изменений: ' + edit); if (del) parts.push('удалений: ' + del);
    aprShow('<div class="rp-apr-dlg" id="rpAprAllDlg"><h3 id="rpAprTitle">Согласовать все записи (' + list.length + ')?</h3>' +
      '<p class="rp-apr-sum">' + esc(aprCap(parts.join(', '))) + '.</p>' +
      '<p>Каждая запись станет видна пользователям и гостям и войдёт в квартальный и итоговый рейтинг. Авторы получат по одному уведомлению.</p>' +
      (del ? '<p class="rp-apr-warn">Согласованные удаления уберут записи из публичной таблицы.</p>' : '') +
      '<div class="rp-apr-foot"><button type="button" class="rt-tbtn rp-apr-allbtn" id="rpAprAllGo" data-apr-all-go="1">✓ Согласовать все (' + list.length + ')</button><button type="button" class="rt-tbtn" data-apr-close="1">Отмена</button></div></div>');
}
function aprBootSummary(){
    var ts = window.__trkState, u = ts && ts.currentUser;
    if (!u) return false;
    if (u.role !== 'superadmin' || document.hidden) return true;
    fetch('/api/plugins/rating/approvals/summary', {cache: 'no-store', credentials: 'same-origin'})
      .then(function(r){ return r.ok ? r.json() : null; })
      .then(function(j){
        if (!j || !j.success) return;
        aprSetTabBadge(j.count || 0, j.can_approve);
        if (!j.count) return;
        var key = 'rpAprNotice:' + (u.id || u.username || '');
        try { if (sessionStorage.getItem(key)) return; sessionStorage.setItem(key, '1'); } catch (e) {}
        if (window.trkNotify) window.trkNotify('⏳ На согласовании ' + j.count + ' ' + aprPlural(j.count) + ' рейтинга. Откройте вкладку «Рейтинг и загрузка ТБ».', 'info');
      }).catch(function(){});
    return true;
}
(function(){ var tries = 0, t = setInterval(function(){ tries++; if (aprBootSummary() || tries > 120) { clearInterval(t); setInterval(aprBootSummary, 60000); } }, 500); })();
function aprShow(html){
 var m=byId('rpAprModal');if(!m){m=document.createElement('div');m.id='rpAprModal';m.className='rp-apr-modal rt-portal';document.body.appendChild(m);}
 var panel=byId('panel-rating');if(panel){var cs=getComputedStyle(panel);['--trk-text','--trk-meta','--trk-card-bg','--trk-modal-bg','--trk-card-border','--trk-input-bg','--trk-input-border','--trk-accent','--trk-hover-row'].forEach(function(k){m.style.setProperty(k,cs.getPropertyValue(k));});}
 if(m.hidden || !m.innerHTML)aprFocus=document.activeElement;
 m.innerHTML=html;m.hidden=false;m.style.display='flex';m.setAttribute('role','dialog');m.setAttribute('aria-modal','true');m.setAttribute('aria-labelledby','rpAprTitle');
 (m.querySelector('button,textarea,input') || m).focus();
}
function openAprModal(){aprShow(aprModalHtml());}
function closeAprModal(){if(aprBusy)return;var m=byId('rpAprModal');if(m){m.hidden=true;m.style.display='none';m.innerHTML='';}if(aprFocus && aprFocus.isConnected)aprFocus.focus();}
function aprSetBusy(on){aprBusy=on;document.querySelectorAll('#rpAprModal button,#rpAprModal input,#rpAprModal textarea,[data-apr-ok],[data-apr-no],[data-apr-retry],[data-apr-all]').forEach(function(e){e.disabled=on;});var m=byId('rpAprModal');if(m)m.setAttribute('aria-busy',String(on));}
function aprWrite(url,body){
 if(aprBusy)return;body.version=st.version;aprSetBusy(true);
 return window.trkApiJson('/api/plugins/rating/approvals/'+url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),label:'Согласование'})
 .then(function(r){if(!r.success)throw new Error(r.error || 'Ошибка');aprSetBusy(false);closeAprModal();load(true);return r;})
 .catch(function(e){aprSetBusy(false);var msg=e.message || String(e);if(window.trkNotify)window.trkNotify(msg,'error');if(/HTTP 409/.test(msg)){closeAprModal();load(true);}});
}
function aprDecide(ids,decision,reason){
 var p=aprWrite('decide',{ids:ids,decision:decision,reason:reason || ''});
 if(p && ids.length>1)p.then(function(r){if(r && r.success && window.trkNotify)window.trkNotify('✅ '+(decision==='approve'?'Согласовано':'Отклонено')+' записей: '+(r.count || ids.length),'success');});
 return p;
}
function aprAskReject(ids){
 aprShow('<div class="rp-apr-dlg"><h3 id="rpAprTitle">Отклонить запись</h3><p>Запись останется в таблице со статусом «Не согласовано»: автор сможет исправить или удалить её. Публично и в рейтинге останется последняя согласованная версия.</p><label for="rpAprReason">Причина (обязательно)</label><textarea class="rp-apr-reason" id="rpAprReason" maxlength="2000"></textarea><div class="rp-apr-foot"><button type="button" class="rt-tbtn" id="rpAprRejectGo">Отклонить</button><button type="button" class="rt-tbtn" data-apr-close="1">Отмена</button></div></div>');
 byId('rpAprRejectGo').onclick=function(){var reason=byId('rpAprReason').value.trim();if(!reason){byId('rpAprReason').focus();return;}aprDecide(ids,'reject',reason);};
}
function aprDraft(id){
 var x=(aprData().rejected || []).filter(function(x){return x.id===+id;})[0];if(!x)return;
 var h='<div class="rp-apr-dlg"><h3 id="rpAprTitle">Отклонённый черновик</h3><p>'+'Название при отправке: '+esc(x.label)+'<br>Причина отклонения: '+esc(x.reason)+'</p>';
 Object.keys(x.after || {}).forEach(function(k){var val=x.after[k];h+='<label class="rp-apr-field">'+esc(proj.cols[+k] || k)+'<input class="rp-apr-draft-input" data-rt-draft-id="'+x.id+'" data-col="'+esc(k)+'" value="'+esc(val==null?'':String(val))+'"></label>';});
 h+='<div class="rp-apr-foot"><button type="button" class="rt-tbtn" data-apr-retry="'+x.id+'">Отправить снова</button><button type="button" class="rt-tbtn" data-apr-close="1">Отмена</button></div></div>';aprShow(h);
}
function aprResubmit(id){
 var x=(aprData().rejected || []).filter(function(x){return x.id===+id;})[0];if(!x)return;
 var inputs=document.querySelectorAll('#rpAprModal [data-rt-draft-id="'+(+id)+'"]');if(!inputs.length && x.action!=='delete' && !x.in_table){aprDraft(id);return;}  // строка уже в таблице (v1.23): ↻ отправляет её как есть
 var after=x.action==='delete' ? null : Object.assign({},x.after || {});inputs.forEach(function(e){after[e.dataset.col]=e.value;});return aprWrite('resubmit',{id:+id,after:after});
}
document.addEventListener('keydown',function(e){var m=byId('rpAprModal');if(!m || m.hidden)return;if(e.key==='Escape'){e.preventDefault();closeAprModal();}if(e.key==='Tab'){var f=Array.from(m.querySelectorAll('button:not(:disabled),textarea:not(:disabled),input:not(:disabled)'));if(!f.length)return;var i=f.indexOf(document.activeElement);if(e.shiftKey && i<=0){e.preventDefault();f[f.length-1].focus();}else if(!e.shiftKey && i===f.length-1){e.preventDefault();f[0].focus();}}});
document.addEventListener('click', function(e){
    var t = e.target;
    if (!t || !t.closest) return;
    var draft = t.closest('[data-apr-draft]'); if(draft){aprDraft(draft.getAttribute('data-apr-draft'));return;}
    var cnt = t.closest('#rpAprCount');
    if (cnt) { openAprModal(); return; }
    if (t.closest('[data-apr-close]')) { closeAprModal(); return; }
    var okb = t.closest('[data-apr-ok]');
    if (okb) { aprDecide([+okb.getAttribute('data-apr-ok')], 'approve'); return; }
    var nob = t.closest('[data-apr-no]');
    if (nob) { aprAskReject([+nob.getAttribute('data-apr-no')]); return; }
    var all = t.closest('[data-apr-all]');
    var allGo = t.closest('[data-apr-all-go]');
    if (allGo) { var ids = aprAllIds(); if (ids.length) aprDecide(ids, 'approve'); return; }
    if (all) { aprAskAll(); return; }
    var retry = t.closest('[data-apr-retry]');
    if (retry) { aprResubmit(retry.getAttribute('data-apr-retry')); return; }
});
function updateColsBadge(){
    var b = byId('rpColsBadge');
    if (b) b.textContent = proj.cols.length ? visCols().length + '/' + proj.cols.length : '';
}
function setZoom(z, keepNum){
    z = Math.max(ZOOM.min, Math.min(ZOOM.max, Math.round(+z)));
    if (!isFinite(z)) return;
    proj.zoom = z; savePrefs(); hideTip();
    var box = byId('ratingProjects'); if (box) box.style.setProperty('--rp-z', String(zoomScale(z)));
    var r = byId('rpZoom'); if (r && +r.value !== z) r.value = z;
    var v = byId('rpZoomNum'); if (v && !keepNum && v.value !== String(z)) v.value = z;
}
/* сворачивание «Таблицы текущих проектов»: шапка остаётся, таблица и её инструменты скрываются */
function applyCollapse(){
    var b = byId('rpCollapse'), card = b && b.closest('.rp-card');
    if (!card) return;
    card.classList.toggle('rp-collapsed', !!proj.collapsed);
    b.setAttribute('aria-expanded', proj.collapsed ? 'false' : 'true');
    b.title = proj.collapsed ? 'Развернуть таблицу' : 'Свернуть таблицу';
    var s = byId('rpCollapsedSum'), n = proj.rows.length;
    if (s) { s.textContent = n ? 'строк: ' + n : ''; s.hidden = !proj.collapsed || !n; }
}
function toggleCollapse(){
    proj.collapsed = !proj.collapsed;
    if (proj.collapsed) { closePop(false); hideTip(); }
    savePrefs(); applyCollapse();
}
function renderProjects(){
    var box = byId('ratingProjects');
    if (!box) return;
    renderProjTools();
    syncAprBar();
    syncProjEditTools();
    applyCollapse();
    box.style.setProperty('--rp-z', String(zoomScale(proj.zoom)));
    var d = st.data, msg = '';
    var p = d && d.projects;
    if (!d) msg = '<div class="rt-empty">Загрузка…</div>';
    else if (d.file_error) msg = '<div class="rt-empty rt-error">' + esc(d.file_error) + '</div>';
    else if (!p) msg = '<div class="rt-empty">Нет данных о проектах</div>';
    else if (p.error) msg = '<div class="rt-empty rt-error">' + esc(p.error) + '</div>';
    if (msg) { closePop(false); hideTip(); box.innerHTML = msg; return; }
    if (p !== proj.src) { proj.src = p; closePop(false); prepProjects(p); }
    if (!proj.cols.length || (!proj.rows.length && !proj.editing)) {
        box.innerHTML = '<div class="rt-empty">На листе «Данные для расчета QlikSense» нет строк с данными</div>';
        updateColsBadge();
        return;
    }
    box.innerHTML = '<div class="rp-eval-bar" id="rpEvalBar" hidden></div><datalist id="rpTaskList"></datalist>' +
        '<div class="rp-head"><div class="rt-meta" id="ratingProjectsMeta"></div></div>' +
        '<div class="rp-scroll" id="ratingProjectsScroll"><table class="rp-table"><thead></thead><tbody></tbody></table></div>';
    refreshProjects();
}
function refreshProjects(){
    var sc = byId('ratingProjectsScroll'), t = sc && sc.querySelector('table');
    if (!t) { renderProjects(); return; }
    hideTip();
    var top = sc.scrollTop, left = sc.scrollLeft, vis = visCols(), list = viewRows();
    t.tHead.innerHTML = projHead(vis);
    t.tBodies[0].innerHTML = newRowsHtml(vis) + (list.length ? projBody(list, vis) :
        '<tr><td class="rp-none" colspan="' + vis.length + '">' + (proj.rows.length ? 'Нет строк, подходящих под выбранные фильтры' : 'Строк пока нет') + '</td></tr>');
    if (proj.editing) fitAllInps();
    var m = byId('ratingProjectsMeta'); if (m) m.innerHTML = projMetaHtml(list.length);
    renderEvalBar(); renderTaskList();
    sc.scrollTop = top; sc.scrollLeft = left;
    updateColsBadge();
    applyCollapse();
}

/* ---- всплывающие окна таблицы: меню столбца и выбор колонок ---- */
function menuOpener(m){
    if (!m) return null;
    if (m.type === 'cols') return byId('rpColsBtn');
    return document.querySelector('#ratingProjects .rp-hbtn[data-col="' + proj.idx[m.name] + '"]');
}
function closePop(restore){
    var m = proj.menu;
    if (!m) return;
    proj.menu = null;
    if (m.el && m.el.parentNode) m.el.parentNode.removeChild(m.el);
    var op = menuOpener(m);
    if (op) { op.setAttribute('aria-expanded', 'false'); if (restore) op.focus({ preventScroll: true }); }
}
function placePop(){
    var m = proj.menu, op = menuOpener(m);
    if (!m || !op) return;
    var el = m.el, r = op.getBoundingClientRect(), vw = document.documentElement.clientWidth, vh = window.innerHeight;
    el.style.maxHeight = Math.max(220, vh - 16) + 'px';
    var w = el.offsetWidth, h = el.offsetHeight;
    var left = m.type === 'cols' ? r.right - w : r.left;
    var top = r.bottom + 4;
    if (top + h > vh - 8) top = r.top - h - 4 >= 8 ? r.top - h - 4 : Math.max(8, vh - h - 8);
    el.style.left = Math.max(8, Math.min(left, vw - w - 8)) + 'px';
    el.style.top = top + 'px';
}
function openPop(type, name, label, html, opener){
    closePop(false);
    hideTip();
    var p = panel();
    if (!p) return null;
    var el = document.createElement('div');
    el.className = 'rp-pop rp-pop-' + type;
    el.setAttribute('role', 'dialog');
    el.setAttribute('aria-label', label);
    el.innerHTML = html;
    p.appendChild(el);
    proj.menu = { type: type, name: name, el: el };
    opener.setAttribute('aria-expanded', 'true');
    placePop();
    return el;
}
function getFilter(name){ return proj.filters[name] || (proj.filters[name] = { nonEmpty: false, values: null }); }
function tidyFilter(name){
    var f = proj.filters[name];
    if (f && !f.nonEmpty && !f.values) delete proj.filters[name];
}
function colValues(j){
    var map = dict(), list = [];
    proj.rows.forEach(function(r){
        var t = valKey(r.text[j]);
        if (!(t in map)) { map[t] = { t: t, n: 0, key: r.keys[j] }; list.push(map[t]); }
        map[t].n++;
    });
    list.sort(function(a, b){
        if (!a.t || !b.t) return a.t ? -1 : b.t ? 1 : 0;
        return cmpKeys(a.key, b.key) || a.t.localeCompare(b.t, 'ru');
    });
    return list;
}
function shortText(t){ var f = t.replace(/\s+/g, ' ').trim(); return f.length > 120 ? f.slice(0, 120) + '…' : f; }
function openColMenu(btn){
    var j = +btn.getAttribute('data-col'), name = proj.cols[j];
    if (name == null) return;
    if (proj.menu && proj.menu.type === 'col' && proj.menu.name === name) { closePop(true); return; }
    var vals = colValues(j);
    var html = '<div class="rp-pop-title">' + esc(name) + '</div>' +
        '<button type="button" class="rp-mi" data-act="asc">▲ По возрастанию</button>' +
        '<button type="button" class="rp-mi" data-act="desc">▼ По убыванию</button>' +
        '<label class="rp-mi"><input type="checkbox" data-act="nonempty"> Без пропусков</label>' +
        '<div class="rp-pop-sec">Конкретные значения</div>' +
        '<input type="search" class="rp-search" placeholder="Поиск значения…" aria-label="Поиск значения" autocomplete="off" spellcheck="false">' +
        '<div class="rp-vals-act"><button type="button" class="rp-link" data-act="selall">Выбрать все</button>' +
        '<button type="button" class="rp-link" data-act="selnone">Снять все</button></div>' +
        '<ul class="rp-vals">' + vals.map(function(v, k){
            var label = v.t ? shortText(v.t) : '(пусто)';
            return '<li data-k="' + k + '"><label' + (v.t.length > 120 ? ' title="' + esc(v.t.slice(0, 600)) + '"' : '') + '>' +
                '<input type="checkbox" data-v="' + k + '"><span class="rp-vt">' + esc(label) + '</span>' +
                '<span class="rp-cnt">' + v.n + '</span></label></li>';
        }).join('') + '</ul><div class="rp-novals" hidden>Ничего не найдено</div>' +
        '<div class="rp-pop-foot"><button type="button" class="rt-tbtn" data-act="clear">Сбросить</button>' +
        '<button type="button" class="rt-tbtn rt-primary" data-act="close">Готово</button></div>';
    var el = openPop('col', name, 'Столбец «' + name + '»: сортировка и фильтр', html, btn);
    if (!el) return;
    proj.menu.vals = vals;
    syncColMenu();
    var first = el.querySelector('.rp-mi'); if (first) first.focus({ preventScroll: true });
}
function searchQuery(){ var i = proj.menu && proj.menu.el.querySelector('.rp-search'); return i ? norm(i.value) : ''; }
function matchingVals(){
    var q = searchQuery();
    return proj.menu.vals.filter(function(v){ return !q || norm(v.t || '(пусто)').indexOf(q) >= 0; });
}
function syncColMenu(){
    var m = proj.menu;
    if (!m || m.type !== 'col') return;
    var f = proj.filters[m.name], el = m.el, q = searchQuery();
    ['asc', 'desc'].forEach(function(a){
        var b = el.querySelector('[data-act="' + a + '"]');
        var on = proj.sort.name === m.name && proj.sort.dir === (a === 'asc' ? 1 : -1);
        b.classList.toggle('on', on); b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    el.querySelector('[data-act="nonempty"]').checked = !!(f && f.nonEmpty);
    var shown = 0;
    Array.prototype.forEach.call(el.querySelectorAll('.rp-vals li'), function(li){
        var v = m.vals[+li.getAttribute('data-k')];
        var hit = !q || norm(v.t || '(пусто)').indexOf(q) >= 0;
        li.hidden = !hit; if (hit) shown++;
        li.querySelector('input').checked = !(f && f.values) || (v.t in f.values);
    });
    el.querySelector('.rp-novals').hidden = shown > 0;
    el.querySelector('[data-act="selall"]').textContent = q ? 'Выбрать найденные' : 'Выбрать все';
    el.querySelector('[data-act="selnone"]').textContent = q ? 'Снять найденные' : 'Снять все';
}
function setValues(name, sel){  // sel — набор выбранных значений; все выбраны -> фильтра нет
    var f = getFilter(name), all = proj.menu.vals;
    f.values = all.every(function(v){ return v.t in sel; }) ? null : sel;
    tidyFilter(name);
    refreshProjects(); syncColMenu();
}
function currentSel(name){
    var f = proj.filters[name], sel = dict();
    proj.menu.vals.forEach(function(v){ if (!(f && f.values) || (v.t in f.values)) sel[v.t] = true; });
    return sel;
}
function colMenuAction(act, target){
    var name = proj.menu.name;
    if (act === 'asc' || act === 'desc') {
        var dir = act === 'asc' ? 1 : -1;
        proj.sort = (proj.sort.name === name && proj.sort.dir === dir) ? { name: '', dir: 0 } : { name: name, dir: dir };
        refreshProjects(); closePop(true);
    } else if (act === 'nonempty') {
        getFilter(name).nonEmpty = !!target.checked; tidyFilter(name);
        refreshProjects(); syncColMenu();
    } else if (act === 'selall' || act === 'selnone') {
        var sel = currentSel(name), q = searchQuery(), hits = matchingVals();
        if (act === 'selall') {
            if (q) { sel = dict(); hits.forEach(function(v){ sel[v.t] = true; }); }   // только найденные
            else proj.menu.vals.forEach(function(v){ sel[v.t] = true; });
        } else if (q) hits.forEach(function(v){ delete sel[v.t]; });
        else sel = dict();
        setValues(name, sel);
    } else if (act === 'clear') {
        delete proj.filters[name];
        if (proj.sort.name === name) proj.sort = { name: '', dir: 0 };
        var s = proj.menu.el.querySelector('.rp-search'); if (s) s.value = '';
        refreshProjects(); syncColMenu();
    } else if (act === 'close') closePop(true);
}
function colsListHtml(){
    var nVis = visCols().length, last = proj.order.length - 1;
    return proj.order.map(function(n, k){
        var on = !proj.hidden[n];
        return '<li class="rp-ci' + (on ? '' : ' off') + '" draggable="true" data-k="' + k + '">' +
            '<span class="rp-grip" aria-hidden="true">⋮⋮</span>' +
            '<label><input type="checkbox" data-k="' + k + '"' + (on ? ' checked' : '') + (on && nVis <= 1 ? ' disabled title="Нужна хотя бы одна колонка"' : '') + '>' +
            '<span>' + esc(n) + '</span></label>' +
            '<button type="button" class="rp-mv" data-k="' + k + '" data-d="-1" aria-label="Выше: ' + esc(n) + '"' + (k === 0 ? ' disabled' : '') + '>↑</button>' +
            '<button type="button" class="rp-mv" data-k="' + k + '" data-d="1" aria-label="Ниже: ' + esc(n) + '"' + (k === last ? ' disabled' : '') + '>↓</button></li>';
    }).join('');
}
function openColsPop(btn){
    if (proj.menu && proj.menu.type === 'cols') { closePop(true); return; }
    if (!proj.cols.length) return;
    var html = '<div class="rp-pop-title">Колонки таблицы</div>' +
        '<div class="rt-meta rp-pop-hint">Галочка — показывать колонку. Порядок — перетащите плашку или нажмите ↑ ↓.</div>' +
        '<ul class="rp-cols">' + colsListHtml() + '</ul>' +
        '<div class="rp-pop-foot"><button type="button" class="rt-tbtn" data-act="showall">Показать все</button>' +
        '<button type="button" class="rt-tbtn" data-act="resetorder">Исходный порядок</button>' +
        '<button type="button" class="rt-tbtn rt-primary" data-act="close">Готово</button></div>';
    var el = openPop('cols', '', 'Колонки таблицы', html, btn);
    var f = el && el.querySelector('.rp-cols input:not([disabled])'); if (f) f.focus({ preventScroll: true });
}
function colsChanged(focusSel){
    savePrefs(); refreshProjects();
    var m = proj.menu, ul = m && m.type === 'cols' && m.el.querySelector('.rp-cols');
    if (!ul) return;
    ul.innerHTML = colsListHtml();
    var f = focusSel && ul.querySelector(focusSel);
    if (f && f.disabled) f = ul.querySelector(focusSel.replace(/\[data-d="[^"]*"\]/, ''));
    if (f) f.focus({ preventScroll: true });
}
function dropColumnState(n){
    delete proj.filters[n];
    if (proj.sort.name === n) proj.sort = { name: '', dir: 0 };
}
function moveCol(from, to){
    if (from === to || from < 0 || to < 0 || from >= proj.order.length || to >= proj.order.length) return false;
    var n = proj.order.splice(from, 1)[0];
    proj.order.splice(to, 0, n);
    return true;
}
function colsAction(act, target){
    if (act === 'showall') { proj.hidden = dict(); colsChanged(); }
    else if (act === 'resetorder') { proj.order = proj.cols.slice(); colsChanged(); }
    else if (act === 'close') closePop(true);
    else if (act === 'toggle') {
        var n = proj.order[+target.getAttribute('data-k')];
        if (n == null) return;
        if (target.checked) delete proj.hidden[n];
        else if (visCols().length > 1) { proj.hidden[n] = true; dropColumnState(n); }
        colsChanged('input[data-k="' + target.getAttribute('data-k') + '"]');
    } else if (act === 'move') {
        var k = +target.getAttribute('data-k'), d = +target.getAttribute('data-d');
        if (moveCol(k, k + d)) colsChanged('.rp-mv[data-k="' + (k + d) + '"][data-d="' + d + '"]');
    }
}

/* ---- облачко с полным текстом при наведении на сокращённую ячейку ---- */
var tip = { el: null, timer: 0, hideTimer: 0, cell: null };
function tipEl(){
    if (tip.el && document.contains(tip.el)) return tip.el;
    var p = panel();
    if (!p) return null;
    var el = document.createElement('div');
    el.className = 'rt-tip'; el.id = 'ratingTip'; el.setAttribute('role', 'tooltip'); el.hidden = true;
    el.addEventListener('mouseenter', function(){ clearTimeout(tip.hideTimer); });
    el.addEventListener('mouseleave', scheduleHide);
    p.appendChild(el);
    tip.el = el;
    return el;
}
function hideTip(){
    clearTimeout(tip.timer); clearTimeout(tip.hideTimer);
    tip.cell = null;
    if (tip.el) tip.el.hidden = true;
}
function scheduleHide(){ clearTimeout(tip.timer); clearTimeout(tip.hideTimer); tip.hideTimer = setTimeout(hideTip, 200); }
function showTip(cut){
    var td = cut.closest('td'), tr = td && td.parentNode;
    var r = tr && proj.rows[+tr.getAttribute('data-i')], j = td ? +td.getAttribute('data-c') : -1;
    var el = r && tipEl();
    if (!el) return;
    el.textContent = r.text[j];
    el.hidden = false; el.scrollTop = 0;
    var rc = cut.getBoundingClientRect(), vw = document.documentElement.clientWidth, vh = window.innerHeight;
    el.style.maxHeight = (vh - 16) + 'px';
    var w = el.offsetWidth, h = el.offsetHeight;
    var top = rc.bottom + 6;
    if (top + h > vh - 8) top = rc.top - h - 6 >= 8 ? rc.top - h - 6 : Math.max(8, vh - h - 8);
    el.style.left = Math.max(8, Math.min(rc.left, vw - w - 8)) + 'px';
    el.style.top = top + 'px';
    tip.cell = cut;
}
document.addEventListener('mouseover', function(e){
    var cut = e.target && e.target.closest && e.target.closest('#ratingProjects .rp-cut');
    if (!cut) return;
    clearTimeout(tip.hideTimer);
    if (tip.cell === cut && tip.el && !tip.el.hidden) return;
    clearTimeout(tip.timer);
    tip.timer = setTimeout(function(){ if (document.contains(cut)) showTip(cut); }, 250);
});
document.addEventListener('mouseout', function(e){
    var cut = e.target && e.target.closest && e.target.closest('#ratingProjects .rp-cut');
    if (!cut || (e.relatedTarget && cut.contains(e.relatedTarget))) return;
    clearTimeout(tip.timer);
    if (tip.cell) scheduleHide();
});

/* ---- события таблицы ---- */
document.addEventListener('click', function(e){
    var t = e.target;
    if (!t || !t.closest) return;
    var m = proj.menu;
    if (m && m.el.contains(t)) {
        var b = t.closest('button[data-act]');
        if (m.type === 'col' && b) colMenuAction(b.getAttribute('data-act'), b);
        if (m.type === 'cols') {
            if (b) colsAction(b.getAttribute('data-act'), b);
            else if (t.closest('.rp-mv')) colsAction('move', t.closest('.rp-mv'));
        }
        return;
    }
    var hb = t.closest('#ratingProjects .rp-hbtn');
    if (hb) { openColMenu(hb); return; }
    if (t.closest('#rpColsBtn')) { openColsPop(byId('rpColsBtn')); return; }
    if (m) closePop(false);
    if (t.closest('#rpResetFilters')) { proj.filters = dict(); refreshProjects(); return; }
    var mb = t.closest('#ratingProjects .rp-more, #ratingProjects .rp-less');
    if (mb) {
        var td = mb.closest('td'), tr = td.parentNode;
        var i = +tr.getAttribute('data-i'), j = +td.getAttribute('data-c'), key = i + ':' + j;
        if (proj.open[key]) delete proj.open[key]; else proj.open[key] = true;
        hideTip();
        td.innerHTML = cellInner(proj.rows[i], j);
        var nb = td.querySelector('.rp-more, .rp-less'); if (nb) nb.focus({ preventScroll: true });
    }
});
document.addEventListener('change', function(e){
    var t = e.target, m = proj.menu;
    if (t && t.id === 'rpZoomNum') { setZoom(t.value === '' ? proj.zoom : +t.value); return; }
    if (!t || !m || !m.el.contains(t) || t.type !== 'checkbox') return;
    if (m.type === 'cols') { colsAction('toggle', t); return; }
    if (t.getAttribute('data-act') === 'nonempty') { colMenuAction('nonempty', t); return; }
    var v = m.vals[+t.getAttribute('data-v')];
    if (!v) return;
    var sel = currentSel(m.name);
    if (t.checked) sel[v.t] = true; else delete sel[v.t];
    setValues(m.name, sel);
});
document.addEventListener('change', function(e){
    var t = e.target;
    if (t && t.matches && t.matches('#ratingProjects select.rp-inp')) onProjInput(t);
});
document.addEventListener('input', function(e){
    var t = e.target;
    if (!t) return;
    if (t.id === 'rpZoom') { setZoom(+t.value); return; }
    if (t.id === 'rpZoomNum') { if (t.value !== '' && isFinite(+t.value)) setZoom(+t.value, true); return; }
    if (proj.menu && proj.menu.type === 'col' && t.classList && t.classList.contains('rp-search') && proj.menu.el.contains(t)) syncColMenu();
});
document.addEventListener('keydown', function(e){
    var t = e.target;
    if (t && t.id === 'rpZoomNum' && e.key === 'Enter') { e.preventDefault(); setZoom(t.value === '' ? proj.zoom : +t.value); t.blur(); return; }
    if (e.key !== 'Escape') return;
    if (proj.menu) { e.preventDefault(); e.stopPropagation(); closePop(true); return; }
    if (tip.el && !tip.el.hidden) hideTip();
}, true);
window.addEventListener('scroll', function(e){
    if (tip.el && !tip.el.hidden && e.target !== tip.el) hideTip();
    if (proj.menu && !(e.target && e.target.nodeType === 1 && proj.menu.el.contains(e.target))) {
        var op = menuOpener(proj.menu), r = op && op.getBoundingClientRect();
        if (!r || r.bottom < 0 || r.top > window.innerHeight) closePop(false); else placePop();
    }
}, true);
window.addEventListener('resize', function(){ hideTip(); if (proj.menu) placePop(); });

/* перетаскивание плашек в окне «Колонки» */
function clearDropMarks(){
    var m = proj.menu;
    if (!m || m.type !== 'cols') return;
    Array.prototype.forEach.call(m.el.querySelectorAll('.rp-ci'), function(li){ li.classList.remove('drop-before', 'drop-after', 'dragging'); });
}
document.addEventListener('dragstart', function(e){
    var li = e.target && e.target.closest && e.target.closest('.rp-pop-cols .rp-ci');
    if (!li) return;
    proj.drag = { from: +li.getAttribute('data-k'), to: null };
    li.classList.add('dragging');
    if (e.dataTransfer) { e.dataTransfer.effectAllowed = 'move'; try { e.dataTransfer.setData('text/plain', li.getAttribute('data-k')); } catch (x) {} }
});
document.addEventListener('dragover', function(e){
    if (!proj.drag) return;
    var li = e.target && e.target.closest && e.target.closest('.rp-pop-cols .rp-ci');
    if (!li) return;
    e.preventDefault();
    if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
    var r = li.getBoundingClientRect(), after = e.clientY > r.top + r.height / 2;
    clearDropMarks();
    proj.menu.el.querySelector('.rp-ci[data-k="' + proj.drag.from + '"]').classList.add('dragging');
    li.classList.add(after ? 'drop-after' : 'drop-before');
    proj.drag.to = +li.getAttribute('data-k') + (after ? 1 : 0);
});
document.addEventListener('drop', function(e){
    if (!proj.drag) return;
    e.preventDefault();
    var d = proj.drag; proj.drag = null;
    clearDropMarks();
    if (d.to == null) return;
    var to = d.to > d.from ? d.to - 1 : d.to;
    if (moveCol(d.from, to)) colsChanged('input[data-k="' + to + '"]');
});
document.addEventListener('dragend', function(){ if (proj.drag) { proj.drag = null; clearDropMarks(); } });

/* ---- ползунок кварталов: «Итог за год», кварталы текущего и прошлого года, «Ранее» ----
   Текущий год — год последнего квартала, где хотя бы у одного банка не 0 баллов (в листе новые кварталы левее). */
var YEAR_KEY = '\u0001year', EARLIER_KEY = '\u0001earlier';
function qYear(q){ var m = /(?:^|\D)(\d{4})(?!\d)/.exec(String(q)); return m ? +m[1] : null; }
function isNum(v){ return typeof v === 'number' && isFinite(v); }
function hasScores(qi){ return ((st.data && st.data.rows) || []).some(function(r){ return isNum(r.values[qi]) && !isZero(r.values[qi]); }); }  // квартал, где у всех 0, не считается последним с баллами
function sliderModel(){
    var qs = (st.data && st.data.quarters) || [], latest = -1, i;
    for (i = 0; i < qs.length; i++) if (hasScores(i)) { latest = i; break; }
    var year = latest >= 0 ? qYear(qs[latest]) : null;
    var recent = [], earlier = [], yearQs = [];
    qs.forEach(function(q, j){
        var y = qYear(q);
        if (year != null && y != null && y > year) return;  // кварталы новее последнего с баллами (пустые) не показываем
        if (year != null && y != null && y < year - 1) earlier.push(j); else recent.push(j);
        if (year != null && y === year && hasScores(j)) yearQs.push(j);
    });
    var stops = [];
    if (yearQs.length) stops.push({ key: YEAR_KEY, label: 'Итог ' + year, edge: true });
    recent.forEach(function(j){ stops.push({ key: qs[j], label: qs[j] }); });
    if (earlier.length) stops.push({ key: EARLIER_KEY, label: 'Ранее', edge: true });
    return { qs: qs, latest: latest, year: year, yearQs: yearQs, earlier: earlier, stops: stops };
}
function stopIndex(m){
    for (var i = 0; i < m.stops.length; i++) if (m.stops[i].key === st.sel) return i;
    return 0;
}
function samaraToday(){
    var parts = new Intl.DateTimeFormat('en-US', { timeZone: 'Europe/Samara', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date()), d = {};
    parts.forEach(function(p){ d[p.type] = p.value; });
    return d.year + '-' + d.month + '-' + d.day;
}
function validISO(s){
    if (!/^\d{4}-\d{2}-\d{2}$/.test(s)) return false;
    var d = new Date(s + 'T00:00:00Z');
    return isFinite(d.getTime()) && d.toISOString().slice(0, 10) === s;
}
function maxLoadDate(){
    var today = samaraToday();
    return validISO(st.loadMaxDate) && st.loadMaxDate < today ? st.loadMaxDate : today;
}
function defaultLoadDate(){
    var cap = maxLoadDate(), y = st.model && st.model.year, end = '';
    if (st.sel === YEAR_KEY && y) end = y + '-11-30';
    else {
        var m = /^(Зима|Весна|Лето|Осень)\s+(\d{4})$/i.exec(String(st.quarter).trim());
        if (m) {
            y = +m[2];
            var season = m[1].toLowerCase();
            if (season === 'зима') end = m[2] + '-02-' + (y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0) ? '29' : '28');
            else end = m[2] + ({'весна':'-05-31','лето':'-08-31','осень':'-11-30'}[season]);
        }
    }
    return validISO(end) && end < cap ? end : cap;
}
function syncLoadDate(){
    var key = st.sel === YEAR_KEY ? 'year:' + (st.model && st.model.year) : st.quarter;
    if (!st.loadDate || key !== st.loadSelection) {
        st.loadSelection = key;
        st.loadDate = defaultLoadDate();
        st.loadError = '';
    }
    if (st.loadDate > maxLoadDate()) st.loadDate = maxLoadDate();
    var input = byId('ratingLoadDate');
    if (input) { input.max = maxLoadDate(); input.value = st.loadDate; }
}
function changeLoadDate(input){
    if (input.value && !validISO(input.value)) { input.value = st.loadDate; return; }
    var date = input.value || defaultLoadDate();
    if (date > maxLoadDate()) date = maxLoadDate();
    input.value = date;
    if (date === st.loadDate) return;
    st.loadDate = date;
    st.loadError = '';
    load(false);
}
function displayLoadDate(date){ return validISO(date) ? date.slice(8,10) + '.' + date.slice(5,7) + '.' + date.slice(0,4) : '—'; }
function applySel(m){  // st.quarter — квартал, баллы которого рисует график ('' — «Итог за год»)
    if (!m.stops.some(function(s){ return s.key === st.sel; }))  // по умолчанию — последний квартал с баллами
        st.sel = m.latest >= 0 ? m.qs[m.latest] : (m.stops[0] ? m.stops[0].key : '');
    if (st.sel === EARLIER_KEY) {
        var names = m.earlier.map(function(j){ return m.qs[j]; });
        if (names.indexOf(st.earlierQ) < 0) st.earlierQ = names[0];
        st.quarter = st.earlierQ;
    } else st.quarter = st.sel === YEAR_KEY ? '' : st.sel;
    syncLoadDate();
}
function quarterSlider(m){
    var n = m.stops.length;
    var html = '<div class="rq-title" id="ratingQTitle">Квартал</div>' +
        '<div class="rq" id="ratingQuarter" role="slider" tabindex="0" aria-labelledby="ratingQTitle" aria-orientation="vertical"' +
        ' aria-valuemin="0" aria-valuemax="' + (n - 1) + '" style="min-height:' + Math.max(200, n * 24) + 'px">' +
        '<div class="rq-area"><div class="rq-rail"></div>' +
        m.stops.map(function(s, i){
            return '<span class="rq-stop' + (s.edge ? ' rq-edge' : '') + '" data-i="' + i + '" style="top:' + (n > 1 ? i / (n - 1) * 100 : 50) + '%">' +
                '<span class="rq-lab">' + esc(s.label) + '</span><i></i></span>';
        }).join('') + '<span class="rq-thumb"></span></div></div>';
    if (m.earlier.length) html += '<div class="rq-earlier" id="ratingEarlierWrap" hidden>' +
        '<select class="rq-select" id="ratingEarlier" aria-label="Квартал раньше ' + esc(m.year - 1) + ' года" title="Квартал раньше ' + esc(m.year - 1) + ' года">' +
        m.earlier.map(function(j){ return '<option value="' + esc(m.qs[j]) + '">' + esc(m.qs[j]) + '</option>'; }).join('') +
        '</select></div>';
    return html;
}
function stopText(m){
    if (st.sel === YEAR_KEY) return 'Итог ' + m.year;
    if (st.sel === EARLIER_KEY) return 'Ранее: ' + st.earlierQ;
    return st.sel;
}
function syncSlider(){
    var s = byId('ratingQuarter'), m = st.model;
    if (!s || !m || !m.stops.length) return;
    var n = m.stops.length, si = stopIndex(m);
    s.setAttribute('aria-valuenow', String(n - 1 - si));  // вверх = более новый квартал
    s.setAttribute('aria-valuetext', stopText(m));
    var th = s.querySelector('.rq-thumb');
    if (th) { th.style.top = (n > 1 ? si / (n - 1) * 100 : 50) + '%'; th.classList.toggle('rq-edge', !!m.stops[si].edge); }
    Array.prototype.forEach.call(s.querySelectorAll('.rq-stop'), function(el){
        el.classList.toggle('on', +el.getAttribute('data-i') === si);
    });
    var w = byId('ratingEarlierWrap'), sel = byId('ratingEarlier');
    if (w) w.hidden = st.sel !== EARLIER_KEY;
    if (sel && st.earlierQ && sel.value !== st.earlierQ) sel.value = st.earlierQ;
}
function setStop(i){
    var m = st.model;
    if (!m || !m.stops.length) return;
    i = Math.max(0, Math.min(m.stops.length - 1, i));
    if (m.stops[i].key === st.sel) return;
    st.sel = m.stops[i].key;
    applySel(m); syncSlider(); renderBars();
    load(false);
}
function pickEarlier(q){
    var m = st.model;
    if (!m) return;
    st.earlierQ = q; st.sel = EARLIER_KEY;
    applySel(m); syncSlider(); renderBars();
    load(false);
}
function quarterAt(s, y){
    var n = st.model ? st.model.stops.length : 0, a = s.querySelector('.rq-area').getBoundingClientRect();
    if (n < 2 || !a.height) return 0;
    return Math.round(Math.max(0, Math.min(1, (y - a.top) / a.height)) * (n - 1));
}
document.addEventListener('pointerdown', function(e){
    var s = e.target && e.target.closest && e.target.closest('#ratingQuarter');
    if (!s || (e.pointerType === 'mouse' && e.button !== 0)) return;
    e.preventDefault();
    s.focus({ preventScroll: true });
    st.qdrag = e.pointerId;
    try { s.setPointerCapture(e.pointerId); } catch (x) {}
    setStop(quarterAt(s, e.clientY));
});
document.addEventListener('pointermove', function(e){
    if (st.qdrag == null || e.pointerId !== st.qdrag) return;
    var s = byId('ratingQuarter');
    if (s) setStop(quarterAt(s, e.clientY));
});
['pointerup', 'pointercancel'].forEach(function(type){
    document.addEventListener(type, function(e){ if (e.pointerId === st.qdrag) st.qdrag = null; });
});
document.addEventListener('keydown', function(e){
    if (!e.target || e.target.id !== 'ratingQuarter' || !st.model) return;
    var si = stopIndex(st.model), to = null;
    if (e.key === 'ArrowUp' || e.key === 'ArrowLeft' || e.key === 'PageUp') to = si - 1;
    else if (e.key === 'ArrowDown' || e.key === 'ArrowRight' || e.key === 'PageDown') to = si + 1;
    else if (e.key === 'Home') to = 0;
    else if (e.key === 'End') to = st.model.stops.length - 1;
    if (to == null) return;
    e.preventDefault();
    setStop(to);
});

function renderChart(){
    var box = byId('ratingChart');
    if (!box) return;
    var d = st.data, qs = (d && d.quarters) || [], msg = '';
    if (!d) msg = '<div class="rt-empty">Загрузка…</div>';
    else if (d.file_error) msg = '<div class="rt-empty rt-error">' + esc(d.file_error) +
        (d.no_data && d.can_edit ? '<br><span class="rt-meta">Загрузите файл .xlsx или создайте рейтинг вручную: карандаш справа вверху.</span>' : '') + '</div>';
    else if (!qs.length) msg = '<div class="rt-empty">В таблице нет кварталов' + (d.can_edit ? '. Добавьте квартал: карандаш справа вверху.' : '') + '</div>';
    if (msg) { box.innerHTML = msg; st.qsKey = ''; st.model = null; return; }
    var m = sliderModel();
    st.model = m;
    applySel(m);
    var key = m.stops.map(function(s){ return s.key; }).join('\u0002') + '\u0003' + m.earlier.map(function(j){ return qs[j]; }).join('\u0002');
    if (st.qsKey !== key || !byId('ratingQuarter') || !byId('ratingBars')) {
        box.innerHTML = '<div class="rt-qchart"><div class="rq-wrap">' + quarterSlider(m) + '</div>' +
            '<div class="rt-bars" id="ratingBars"></div></div>';
        st.qsKey = key;
    }
    syncSlider();
    renderBars();
}
function isZero(v){ return Math.round(v * 1000) === 0; }  // 0 баллов (до 3 знаков)
function quarterRanks(qi){
    // v1.21: при фильтре направления — баллы направления (dir_rows); ползунок кварталов строится по общим rows
    var rows = ((st.data && (st.data.dir_rows || st.data.rows)) || []).map(function(r){ return { bank: r.bank, v: r.values[qi] }; })
        .filter(function(r){ return isNum(r.v); })
        .sort(function(a, b){ return b.v - a.v || a.bank.localeCompare(b.bank, 'ru'); });
    // место: одинаковые баллы (до 3 знаков) — всем среднее арифметическое занятых позиций (2-я и 3-я -> 2,5);
    // pos — первая позиция группы: по ней подсвечиваются первые пять
    for (var i = 0; i < rows.length;) {
        var j = i, k = Math.round(rows[i].v * 1000);
        while (j + 1 < rows.length && Math.round(rows[j + 1].v * 1000) === k) j++;
        for (var n = i; n <= j; n++) { rows[n].rank = (i + j) / 2 + 1; rows[n].pos = i + 1; }
        i = j + 1;
    }
    return rows;
}
/* «Итог за год»: сумма мест банка за кварталы года, где есть баллы; меньше сумма — выше место.
   Одинаковая сумма — всем среднее арифметическое занятых позиций (2-я и 3-я -> 2,5). */
function yearRows(m){
    var by = dict(), rows = [];
    m.yearQs.forEach(function(qi){
        quarterRanks(qi).forEach(function(r){
            var b = by[r.bank];
            if (!b) { b = by[r.bank] = { bank: r.bank, v: 0, n: 0, nz: false, parts: dict() }; rows.push(b); }
            b.v += r.rank; b.n++; b.parts[qi] = r.rank;
            if (!isZero(r.v)) b.nz = true;
        });
    });
    rows.sort(function(a, b){ return a.v - b.v || a.bank.localeCompare(b.bank, 'ru'); });
    for (var i = 0; i < rows.length;) {
        var j = i;
        while (j + 1 < rows.length && rows[j + 1].v === rows[i].v) j++;
        for (var k = i; k <= j; k++) { rows[k].rank = (i + j) / 2 + 1; rows[k].pos = i + 1; }
        i = j + 1;
    }
    return rows;
}
var SEG_MIN = 28;  // «Итог года»: ширина части столбца не меньше 28 px — место «1» не сжимается
function fmtPlace(p){ return String(p).replace('.', ','); }
function renderBars(){
    var box = byId('ratingBars'), d = st.data, m = st.model;
    if (!box || !d || !m) return;
    var yearMode = st.sel === YEAR_KEY, nq = m.yearQs.length;
    var rows = yearMode ? yearRows(m) : quarterRanks((d.quarters || []).indexOf(st.quarter));
    // банки с 0 баллов не показываются (места остальных не меняются: нулевые и так в конце);
    // в «Итоге за год» — банки, у которых 0 во всех кварталах года
    rows = rows.filter(function(r){ return yearMode ? r.nz : !isZero(r.v); });
    var max = 0;
    rows.forEach(function(r){ if (r.v > max) max = r.v; });
    var step = niceStep(max), top = Math.max(step, Math.ceil(max / step) * step);
    var ticks = []; for (var t = 0; t <= top + step / 1e6; t += step) ticks.push(t);
    var grid = ticks.slice(1).map(function(t){ return '<div class="rt-grid" style="left:' + (t / top * 100) + '%"></div>'; }).join('');
    var html = '', qOrder = m.yearQs.slice().reverse();  // кварталы года слева направо: от раннего к позднему
    html += '<div class="rt-chart' + (yearMode ? ' rt-year' : '') + '">';
    // v1.14: размеры графика не зависят от числа показанных банков (нулевые скрыты):
    // ширина колонки подписей — по всем банкам (скрытый «замер»), пустые строки добивают высоту до числа всех банков,
    // легенда кварталов резервирует место и в режиме квартала — оси и ползунок кварталов не сдвигаются
    var allBanks = (d.rows || []).map(function(r){ return r.bank; });
    html += '<div class="rt-ylabel">Банк<div class="rt-sizer" aria-hidden="true">' + allBanks.map(function(b){
        return '<div class="rt-bank">' + esc(b) + '<span class="rt-rank rt-rank-in rt-rank-w">00</span></div>';
    }).join('') + '</div></div><div></div>';
    if (!rows.length) html += '<div class="rt-empty rt-empty-over">' + (yearMode ? 'Нет баллов за ' + esc(m.year) + ' год' : 'Нет баллов за выбранный квартал') + '</div>';
    if (yearMode) rows.forEach(function(r){
        var w = Math.max(0, r.v) / top * 100, place = fmtPlace(r.rank), minW = r.n * SEG_MIN;
        var segs = qOrder.map(function(qi, qn){
            var p = r.parts[qi];
            if (p == null) return '';
            return '<div class="ry-seg ry-q' + qn + '" style="flex:' + p + ' 1 0px" title="' + esc(m.qs[qi] + ': ' + fmtPlace(p) + ' место') + '">' + esc(fmtPlace(p)) + '</div>';
        }).join('');
        var tipText = place + ' место · ' + r.bank + ': сумма мест ' + fmtPlace(r.v) + (r.n < nq ? ' (учтено кварталов: ' + r.n + ' из ' + nq + ')' : '');
        html += '<div class="rt-bank">' + esc(r.bank) + '<span class="rt-rank rt-rank-in' + (place.length > 2 ? ' rt-rank-w' : '') + (r.pos <= 5 ? ' rt-rank-top' : '') + '" title="' + esc(place + ' место за год') + '">' + esc(place) + '</span></div>' +
            '<div class="rt-track">' + grid + '<div class="rt-bar ry-bar' + (r.pos <= 5 ? ' rt-top' : '') + '" style="width:' + w + '%;min-width:' + minW + 'px" title="' + esc(tipText) + '">' + segs + '</div>' +
            '<span class="ry-sum" style="left:max(' + minW + 'px, ' + w + '%)" title="' + esc(tipText) + '">' + esc(fmtPlace(r.v)) + '</span></div>';
    });
    else rows.forEach(function(r){
        var w = Math.max(0, r.v) / top * 100, place = fmtPlace(r.rank), wide = place.length > 2;
        var tipText = yearMode
            ? place + ' место · ' + r.bank + ': сумма мест ' + r.v + (r.n < nq ? ' (учтено кварталов: ' + r.n + ' из ' + nq + ')' : '')
            : place + ' место · ' + r.bank + ': ' + fmt(r.v);
        html += '<div class="rt-bank">' + esc(r.bank) + '</div>' +
            '<div class="rt-track">' + grid + '<div class="rt-bar' + (r.pos <= 5 ? ' rt-top' : '') + '" style="width:' + w + '%" title="' + esc(tipText) + '">' +
            '<span class="rt-rank' + (wide ? ' rt-rank-w' : '') + '">' + esc(place) + '</span></div>' +
            '<span class="rt-val" style="left:max(' + (wide ? 34 : 24) + 'px, ' + w + '%)">' + (yearMode ? esc(String(r.v)) : fmt(r.v)) + '</span></div>';
    });
    for (var ph = rows.length; ph < allBanks.length; ph++) html += '<div class="rt-bank rt-ph"></div><div class="rt-track rt-ph">' + grid + '</div>';
    html += '<div></div><div class="rt-axis">' + ticks.map(function(t){
        return '<span class="rt-tick" style="left:' + (t / top * 100) + '%">' + esc(String(+t.toFixed(6)).replace('.', ',')) + '</span>';
    }).join('') + '</div>';
    html += '<div></div><div class="rt-axis-label">' + (yearMode ? 'Сумма рангов' : 'Количество баллов') + '</div>';
    if (m.yearQs.length) html += '<div></div><div class="rl-legend ry-legend' + (yearMode && rows.length ? '' : ' rt-ph-legend') + '"' + (yearMode && rows.length ? '' : ' aria-hidden="true"') + '>' + qOrder.map(function(qi, qn){
        return '<span><i class="ry-q' + qn + '"></i>' + esc(m.qs[qi]) + '</span>';
    }).join('') + '</div>';
    html += '</div>';
    box.innerHTML = html;
}

function pct(v){ return (v * 100).toLocaleString('ru-RU', { maximumFractionDigits: 1 }) + ' %'; }
function renderLoad(){
    var box = byId('ratingLoadChart');
    if (!box) return;
    var d = st.data;
    if (st.loadError) { box.innerHTML = '<div class="rt-empty rt-error">' + esc(st.loadError) + '</div>'; return; }
    if (!d || d.load_as_of !== st.loadDate) { box.innerHTML = '<div class="rt-empty">Загрузка на ' + esc(displayLoadDate(st.loadDate)) + '…</div>'; return; }
    // Нагрузка не зависит от загруженной XLSX-таблицы рейтинга.
    var L = d.load || {};
    if (L.error) { box.innerHTML = '<div class="rt-empty rt-error">' + esc(L.error) + '</div>'; return; }
    var rows = (L.rows || []).map(function(r){
        var lead = Number(r.lead) || 0, member = Number(r.member) || 0;
        return { bank: r.bank, lead: lead, member: member, total: lead + member, capacity: isNum(r.capacity) ? r.capacity : null };
    }).sort(function(a, b){ return b.total - a.total || a.bank.localeCompare(b.bank, 'ru'); });
    var dirLabel = st.dir === 'corp' ? ' · корпоративное направление' : (st.dir === 'retail' ? ' · розничное направление' : '');
    var caption = '<div class="rl-caption" id="ratingLoadCaption" role="status">На ' + esc(displayLoadDate(d.load_as_of)) + dirLabel +
        (L.source === 'map' ? ' · учтено проверок — ' + esc(L.tasks || 0) : '') + '</div>';
    if (!rows.length) { box.innerHTML = caption + '<div class="rt-empty">Нет данных о проверках</div>'; return; }
    var H = 300;
    var max = Math.max.apply(null, [0].concat(rows.map(function(r){return Math.max(r.total, r.capacity == null ? 0 : r.capacity);})));
    var hasCapacity = rows.some(function(r){return r.capacity != null;});
    var step = niceStep(max), top = Math.max(step, Math.ceil(max / step) * step);
    var ticks = [];
    for (var v = 0; v <= top + step / 1e6; v += step) ticks.push(v);
    function seg(cls, v, total, label){
        if (!(v > 0)) return '';
        var px = v / top * H;
        return '<div class="rl-seg ' + cls + '" style="height:' + (v / total * 100) + '%" title="' + esc(label + ': ' + fmt2(v)) + '">' +
            (px >= 15 ? fmt2(v) : '') + '</div>';
    }
    var html = caption + '<div class="rl-chart">';
    html += '<div class="rl-ylabel">Количество проектов</div>';
    html += '<div class="rl-yticks">' + ticks.map(function(t){
        return '<span class="rl-ytick" style="bottom:' + (t / top * 100) + '%">' + esc(String(+t.toFixed(6)).replace('.', ',')) + '</span>';
    }).join('') + '</div>';
    html += '<div class="rl-plot">' + ticks.slice(1).map(function(t){
        return '<div class="rl-hgrid" style="bottom:' + (t / top * 100) + '%"></div>';
    }).join('');
    rows.forEach(function(r){
        html += '<div class="rl-col"><div class="rl-stack" style="height:' + (Math.max(0, r.total) / top * 100) + '%">' +
            seg('lead', r.lead, r.total, 'Руководитель') + seg('member', r.member, r.total, 'Участник') +
            (r.total > 0 ? '<span class="rl-total" title="' + esc(r.bank + ': ' + fmt2(r.total)) + '">' + fmt2(r.total) + '</span>' : '') + '</div>' +
            (r.capacity == null ? '' : '<span class="rl-cap-dot" style="bottom:' + (r.capacity / top * 100) + '%" title="' + esc(r.bank + ' — нормативная нагрузка: ' + fmt2(r.capacity) + ' (штат × экспертный коэффициент из справочника банков)') + '"></span>') + '</div>';
    });
    if (hasCapacity) html += '<svg class="rl-line" aria-hidden="true" focusable="false"></svg>';
    html += '</div>';
    html += '<div class="rl-xlabels">' + rows.map(function(r){ return '<span>' + esc(r.bank) + '</span>'; }).join('') + '</div>';
    html += '<div class="rl-xaxis-label">Банк</div>';
    html += '<div class="rl-legend"><span><i style="background:var(--ui-forest, #2563eb)"></i>В качестве руководителя</span>' +
        '<span><i style="background:var(--ui-lime, #14b8a6)"></i>В качестве участника</span>' +
        '<span title="Штатная численность × экспертный коэффициент по направлениям из справочника банков"><i class="rl-capacity-legend"></i>Нормативная нагрузка' + (hasCapacity ? '' : ' — нет данных') + '</span></div>';
    if (L.source === 'map') html += '<div class="rl-src" title="Нагрузка по этапам, действующим на выбранную дату. Данные карты имеют приоритет; при их отсутствии используются назначения банков и доли участия. Это не восстановление прошлой версии БД.' +
        '">По этапам на дату · карта или назначения банков' +
        ' <button type="button" class="rl-hist-btn" id="ratingLoadHistOpen" title="Версии графика: кто и когда изменил данные, формулы расчёта">🕘 История</button></div>';
    html += '</div>';
    box.innerHTML = html;
    drawLoadLine();
}
/* линия «Нормативная нагрузка»: соединяет точки столбцов; координаты берутся из раскладки,
   поэтому перерисовывается при изменении ширины графика */
var loadRO = null;
function drawLoadLine(){
    var plot = document.querySelector('#ratingLoadChart .rl-plot'), svg = plot && plot.querySelector('.rl-line');
    if (!svg) return;
    if (window.ResizeObserver && !loadRO) {
        loadRO = new ResizeObserver(function(){ requestAnimationFrame(drawLoadLine); });
    }
    if (loadRO && loadRO.__plot !== plot) { loadRO.disconnect(); loadRO.observe(plot); loadRO.__plot = plot; }
    var pr = plot.getBoundingClientRect();
    if (!pr.width) return;
    svg.setAttribute('viewBox', '0 0 ' + pr.width.toFixed(1) + ' ' + pr.height.toFixed(1));
    svg.innerHTML = '';
    [['.rl-cap-dot','rl-capacity-line']].forEach(function(series){
        var pts = [];
        plot.querySelectorAll('.rl-col').forEach(function(col){
            var dt = col.querySelector(series[0]);
            if (!dt) return;
            var r = dt.getBoundingClientRect();
            pts.push((r.left+r.width/2-pr.left).toFixed(1)+','+(r.top+r.height/2-pr.top).toFixed(1));
        });
        if (pts.length > 1) {
            var line = document.createElementNS('http://www.w3.org/2000/svg','polyline');
            line.setAttribute('class',series[1]); line.setAttribute('points',pts.join(' '));svg.appendChild(line);
        }
    });
}

var ICON_UPLOAD = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M12 15V4"/><path d="M7 9l5-5 5 5"/><path d="M5 15v3a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-3"/></svg>';
var ICON_REFRESH = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M21 12a9 9 0 1 1-2.64-6.36L21 8"/><path d="M21 3v5h-5"/></svg>';
function renderMeta(){
    var dirBox = byId('ratingDirSwitch');
    if (dirBox) {
        dirBox.querySelectorAll('[data-dir]').forEach(function(b){
            b.classList.toggle('active', (b.getAttribute('data-dir') || 'all') === (st.dir || 'all'));
        });
        if (!dirBox.__bound) {
            dirBox.__bound = true;
            dirBox.addEventListener('click', function(e){
                var btn = e.target && e.target.closest ? e.target.closest('[data-dir]') : null;
                if (!btn) return;
                var dir = btn.getAttribute('data-dir') || 'all';
                if (st.dir === dir) return;
                st.dir = dir;
                dirBox.querySelectorAll('[data-dir]').forEach(function(b){
                    b.classList.toggle('active', b === btn);
                });
                load(true);
                refreshProjects();
            });
        }
    }
    renderCardTools();
    var tools = byId('ratingTools');
    if (!tools) return;
    if (!byId('ratingRefresh')) {  // справа в шапке: квадратные кнопки-значки, подпись — в title/aria-label
        tools.innerHTML = '<button type="button" class="rt-ibtn" id="ratingUploadOpen" hidden aria-label="Загрузить файл таблицы">' + ICON_UPLOAD + '</button>' +
            '<button type="button" class="rt-ibtn" id="ratingExportOpen" hidden aria-label="Выгрузить в Excel" title="Выгрузить в Excel: выбрать, какие данные">' + ICON_DOWNLOAD + '</button>' +
            '<button type="button" class="rt-ibtn" id="ratingRefresh" aria-label="Обновить данные" title="Обновить: перечитать данные из базы, графики и таблицу">' + ICON_REFRESH + '</button>';
    }
    var up = byId('ratingUploadOpen'), d = st.data, ex = byId('ratingExportOpen');
    if (ex) ex.hidden = !(d && !d.file_error);  // выгрузка — всем, когда данные есть
    if (!up) return;
    up.hidden = !(d && d.can_upload);  // загрузка и история загрузок — только admin
    up.title = 'Загрузить файл .xlsx и история загрузок' + (d && d.source_file ? '\nСейчас активна: ' + d.source_file : '');
}

function applyData(d, force){
    var changed = force || !st.data || d.version !== st.version || d.file_error !== st.data.file_error;
    if (changed) stopProjEdit();  // новые данные: несохранённые правки таблицы к ним не относятся
    st.data = d; st.version = d.version || '';
    if (changed) { renderChart(); renderProjects(); }
    renderLoad();  // нагрузка по карте проверок приходит при каждом запросе
    renderMeta();
    syncHints();
}
/* v1.17: карта проверок после правки просит перечитать данные (таблица проектов, график, история) */
window.trkRatingReload = function(){ if (panel()) load(true); };
function load(force){ return requestData(!!force, false); }
function refreshButton(busy){
    var b = byId('ratingRefresh');
    if (b) { b.disabled = busy; b.classList.toggle('busy', busy); if (busy) b.setAttribute('aria-busy', 'true'); else b.removeAttribute('aria-busy'); }
}
function requestData(force, refresh){
    if (!st.loadDate) syncLoadDate();
    var date = st.loadDate, seq = ++st.requestSeq;
    if (st.controller) st.controller.abort();
    var controller = window.AbortController ? new AbortController() : null;
    st.controller = controller;
    st.busy = true;
    st.refreshing = !!refresh;
    st.loadError = '';
    refreshButton(st.refreshing);
    renderLoad();
    var known = (!force && st.data && st.version && !st.data.file_error) ? st.version : '';
    var url = '/api/plugins/rating/data?as_of=' + encodeURIComponent(date) +
        (known ? '&v=' + encodeURIComponent(known) : '') + (refresh ? '&refresh=1' : '') + '&direction=' + encodeURIComponent(st.dir || 'all');
    function current(){ return seq === st.requestSeq && date === st.loadDate; }
    return fetch(url, { credentials: 'same-origin', cache: 'no-store', signal: controller ? controller.signal : undefined })
        .then(function(r){ if (!current()) return null; if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
        .then(function(d){
            if (!current() || !d) return;
            if (!d.success) throw new Error(d.error || 'Ошибка загрузки');
            if (validISO(d.load_max_date)) st.loadMaxDate = d.load_max_date;
            if (d.unchanged) {
            if (st.data && Object.prototype.hasOwnProperty.call(d, "approvals")) {st.data.approvals = d.approvals;syncAprBar();}
                if (!st.data || d.version !== st.version) { load(true); return; }
                ['can_upload', 'can_edit', 'updated_at', 'source_file', 'activated_by', 'edited_at', 'edited_by', 'no_data', 'load_as_of', 'load_max_date', 'task_hints'].forEach(function(k){
                    if (k in d) st.data[k] = d[k]; else delete st.data[k];
                });
                if (d.load) st.data.load = d.load;
                syncLoadDate();
                renderLoad(); renderMeta(); syncHints();
            } else applyData(d, force);
            syncLoadDate();
            if (st.loadDate !== date) { load(false); return; }
            if (d.load_as_of !== date) throw new Error('Сервер вернул нагрузку на другую дату. Обновите данные.');
            if (refresh && window.trkNotify) window.trkNotify(d.file_error ? '❌ ' + d.file_error : '✅ Данные обновлены (загрузка от ' + (d.updated_at || '—') + ')', d.file_error ? 'error' : 'success');
        })
        .catch(function(e){
            if (!current() || e.name === 'AbortError') return;
            st.loadError = e.message || 'Ошибка загрузки';
            if (!st.data) { st.data = { file_error: st.loadError, quarters: [], rows: [] }; renderChart(); renderProjects(); }
            renderLoad();
            if (window.trkNotify) window.trkNotify('❌ ' + st.loadError, 'error');
        })
        .then(function(){
            if (seq !== st.requestSeq) return;
            st.busy = false; st.refreshing = false; st.controller = null;
            refreshButton(false);
        });
}
function refreshNow(){
    if (st.refreshing) return;
    if (projDirty() && !window.confirm('В таблице проектов есть несохранённые изменения. Обновить данные и отменить их?')) return;
    return requestData(true, true);
}

/* ---- кнопки элементов: выгрузка в Excel (всем) и правка (только admin) ---- */
var ICON_DOWNLOAD = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M12 4v11"/><path d="M7 10l5 5 5-5"/><path d="M5 15v3a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-3"/></svg>';
var ICON_EDIT = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16v4z"/><path d="M13.5 6.5l4 4"/></svg>';
var CARD_TOOLS = [
    { box: 'ratingScoresTools', kind: 'scores', name: 'рейтинг ТБ' }
];  // v1.16: «Количество текущих проектов ТБ» считается по карте проверок, правки графика нет
function canEdit(){ var d = st.data; return !!(d && d.can_edit && !d.file_error); }
/* рейтинг можно создать с нуля: правка доступна и когда данных ещё нет */
function canEditRating(){ var d = st.data; return !!(d && d.can_edit && (!d.file_error || d.no_data)); }
function renderCardTools(){
    CARD_TOOLS.forEach(function(c){
        var t = byId(c.box);
        if (!t) return;
        if (!t.firstChild) t.innerHTML =
            '<button type="button" class="rt-ibtn rt-edit-open" data-edit="' + c.kind + '" hidden title="Изменить данные графика" aria-label="Изменить данные: ' + c.name + '">' + ICON_EDIT + '</button>';
        var e = t.querySelector('.rt-edit-open');
        if (e) e.hidden = c.kind === 'scores' ? !canEditRating() : (!canEdit() || !!(st.data.load && st.data.load.error));
    });
    syncProjEditTools();
}
var EXPORT_PARTS = [
    { key: 'scores', label: 'Рейтинг ТБ', hint: 'итоговые баллы банков по кварталам' },
    { key: 'staff', label: 'Штатная численность', hint: 'численность сотрудников ТБ по кварталам' },
    { key: 'load', label: 'Количество текущих проектов ТБ', hint: 'нагрузка и загрузка нормативная' },
    { key: 'projects', label: 'Таблица текущих проектов', hint: 'все проекты и баллы' }
];
/* ---- v1.17: история графика «Количество текущих проектов ТБ» ---- */
function lhModal(){ return byId('ratingLoadHistModal'); }
function lhNum(v){ return (v == null || !isFinite(v)) ? '—' : Number(v).toLocaleString('ru-RU', { maximumFractionDigits: 3 }); }
function openLoadHist(){
    var p = panel();
    if (!p || lhModal()) return;
    var ov = document.createElement('div');
    ov.id = 'ratingLoadHistModal';
    ov.className = 'rt-modal';
    ov.innerHTML = '<div class="rt-modal-box lh-box" role="dialog" aria-modal="true" aria-labelledby="ratingLoadHistTitle">' +
        '<div class="rt-modal-head"><div class="rt-modal-title" id="ratingLoadHistTitle">История графика «Количество текущих проектов ТБ»</div>' +
        '<button type="button" class="rt-modal-x" id="ratingLoadHistClose" aria-label="Закрыть">×</button></div>' +
        '<div class="lh-body"><div class="lh-list" id="lhList"><div class="rt-empty">Загрузка…</div></div>' +
        '<div class="lh-view" id="lhView"><div class="rt-empty">Выберите версию</div></div></div></div>';
    /* .tracker-panel имеет backdrop-filter: внутри него position:fixed считается от панели, а не от окна,
       и окно уезжало под меню и за нижний край. Поэтому окно истории живёт в обёртке прямо в body. */
    var portal = document.createElement('div');
    portal.className = 'rt-portal';
    portal.appendChild(ov);
    document.body.appendChild(portal);
    fetch('/api/plugins/rating/load/history', { credentials: 'same-origin', cache: 'no-store' })
        .then(function(r){ return r.json(); })
        .then(function(d){
            var box = byId('lhList'); if (!box) return;
            if (!d || !d.success) { box.innerHTML = '<div class="rt-empty rt-error">' + esc((d && d.error) || 'Ошибка') + '</div>'; return; }
            var v = d.versions || [];
            if (!v.length) { box.innerHTML = '<div class="rt-empty">Версий пока нет</div>'; return; }
            box.innerHTML = v.map(function(x, i){
                return '<button type="button" class="lh-item" data-lh="' + x.id + '">' +
                    '<span class="lh-ts">' + esc(x.ts) + (i === 0 ? ' <b class="lh-cur">текущая</b>' : '') + '</span>' +
                    '<span class="lh-who">' + esc(x.user || 'не определён') + '</span>' +
                    '<span class="lh-why">' + esc(x.reason || '') + '</span>' +
                    '<span class="lh-tot">Общая нагрузка: ' + lhNum(x.total) + ' · проверок: ' + (x.tasks || 0) + '</span></button>';
            }).join('');
            openLoadVer(v[0].id);
        })
        .catch(function(){ var box = byId('lhList'); if (box) box.innerHTML = '<div class="rt-empty rt-error">Не удалось загрузить историю</div>'; });
}
function closeLoadHist(){ var m = lhModal(); if (m) { var w = m.parentNode; if (w && w.classList && w.classList.contains('rt-portal')) w.parentNode.removeChild(w); else w.removeChild(m); } var b = byId('ratingLoadHistOpen'); if (b) b.focus(); }
function lhFormula(items, bank, onlyLead){
    var parts = [], sum = 0;
    (items || []).forEach(function(it){
        var x = (it.scores || {})[bank];
        if (typeof x !== 'number' || !x || !it.k) return;
        if (onlyLead && it.lead !== bank) return;
        sum += x * it.k;
        parts.push(lhNum(x) + '×' + lhNum(it.k) + ' <span class="lh-t" title="' + esc(it.name) + '">«' + esc(String(it.name || '').slice(0, 40)) + '», ' + esc(it.status) + '</span>');
    });
    return { text: parts.length ? parts.join(' + ') : '0', sum: sum };
}
function openLoadVer(id){
    var view = byId('lhView'); if (!view) return;
    Array.prototype.forEach.call(document.querySelectorAll('#lhList .lh-item'), function(b){ b.classList.toggle('on', b.getAttribute('data-lh') === String(id)); });
    view.innerHTML = '<div class="rt-empty">Загрузка…</div>';
    fetch('/api/plugins/rating/load/history/' + encodeURIComponent(id), { credentials: 'same-origin', cache: 'no-store' })
        .then(function(r){ return r.json(); })
        .then(function(d){
            view = byId('lhView'); if (!view) return;
            if (!d || !d.success) { view.innerHTML = '<div class="rt-empty rt-error">' + esc((d && d.error) || 'Ошибка') + '</div>'; return; }
            var D = d.data || {}, rows = D.rows || [], prev = {}, staff = D.staff || {};
            ((d.prev && d.prev.rows) || []).forEach(function(r){ prev[r.bank] = r; });
            var h = '<div class="lh-meta"><b>' + esc(d.ts) + '</b> · ' + esc(d.user || 'не определён') + ' · ' + esc(d.reason || '') +
                (d.prev ? '<br><span class="rt-meta">Сравнение с версией от ' + esc(d.prev.ts) + '</span>' : '<br><span class="rt-meta">Первая версия</span>') + '</div>';
            h += '<table class="lh-tbl"><thead><tr><th>ТБ</th><th>Руководитель</th><th>Участник</th><th>Общая</th><th>Нормативная</th><th>Δ общей</th></tr></thead><tbody>' +
                rows.map(function(r){
                    var tot = (r.lead || 0) + (r.member || 0), p = prev[r.bank], dt = p ? tot - ((p.lead || 0) + (p.member || 0)) : null;
                    var cls = dt ? (dt > 0 ? ' lh-up' : ' lh-down') : '';
                    return '<tr><td>' + esc(r.bank) + '</td><td>' + lhNum(r.lead) + '</td><td>' + lhNum(r.member) + '</td><td><b>' + lhNum(tot) + '</b></td><td>' + lhNum(r.norm) +
                        '</td><td class="' + cls + '">' + (dt === null ? '—' : (dt > 0 ? '+' : '') + lhNum(dt)) + '</td></tr>';
                }).join('') + '</tbody></table>';
            /* формулы — для отладки расчёта */
            var k = D.coef || {};
            h += '<details class="lh-f" open><summary>Формулы расчёта (отладка)</summary>' +
                '<div class="rt-meta">Коэффициенты этапа по «Статус АП»: ' + Object.keys(k).map(function(x){ return esc(x) + ' ×' + lhNum(k[x]); }).join(', ') +
                '; остальные статусы — 0. Слагаемое: «Загрузка ТБ» банка × коэффициент этапа.' + (D.quarter ? ' Численность — за «' + esc(D.quarter) + '».' : '') + '</div>' +
                rows.map(function(r){
                    var L = lhFormula(D.items, r.bank, true), T = lhFormula(D.items, r.bank, false), n = staff[r.bank];
                    return '<div class="lh-fb"><div class="lh-fh">' + esc(r.bank) + '</div>' +
                        '<div>Руководитель = ' + L.text + ' = <b>' + lhNum(r.lead) + '</b></div>' +
                        '<div>Общая = ' + T.text + ' = <b>' + lhNum(T.sum) + '</b></div>' +
                        '<div>Участник = Общая − Руководитель = ' + lhNum(T.sum) + ' − ' + lhNum(r.lead) + ' = <b>' + lhNum(r.member) + '</b></div>' +
                        '<div>Нормативная = Общая / численность = ' + lhNum(T.sum) + ' / ' + lhNum(n) + ' = <b>' + lhNum(r.norm) + '</b></div></div>';
                }).join('') + '</details>';
            view.innerHTML = h;
        })
        .catch(function(){ var v2 = byId('lhView'); if (v2) v2.innerHTML = '<div class="rt-empty rt-error">Не удалось загрузить версию</div>'; });
}
document.addEventListener('click', function(e){
    var t = e.target;
    if (!t || !t.closest) return;
    if (t.closest('#ratingLoadHistOpen')) { openLoadHist(); return; }
    if (t.closest('#ratingLoadHistClose') || t.id === 'ratingLoadHistModal') { closeLoadHist(); return; }
    var it = t.closest('#lhList .lh-item'); if (it) openLoadVer(it.getAttribute('data-lh'));
});
document.addEventListener('keydown', function(e){ if (e.key === 'Escape' && lhModal()) closeLoadHist(); });
function exportModal(){ return byId('ratingExportModal'); }
function openExport(){
    var p = panel();
    if (!p || exportModal() || !st.data || st.data.file_error) return;
    var d = st.data, ov = document.createElement('div');
    ov.id = 'ratingExportModal';
    ov.className = 'rt-modal';
    ov.innerHTML = '<div class="rt-modal-box" role="dialog" aria-modal="true" aria-labelledby="ratingExportTitle">' +
        '<div class="rt-modal-head"><div class="rt-modal-title" id="ratingExportTitle">Выгрузка в Excel</div>' +
        '<button type="button" class="rt-modal-x" id="ratingExportClose" aria-label="Закрыть">×</button></div>' +
        '<div class="rt-admin-hint">Выберите, какие данные выгрузить. Каждый элемент — отдельный лист одной книги.</div>' +
        '<div class="rt-parts">' + EXPORT_PARTS.map(function(x){
            var off = (x.key === 'load' && !(d.load && (d.load.rows || []).length)) ||
                      (x.key === 'projects' && !(d.projects && (d.projects.rows || []).length));
            return '<label class="rt-part' + (off ? ' off' : '') + '"><input type="checkbox" class="rt-exp-cb" value="' + x.key + '"' + (off ? ' disabled' : ' checked') + '>' +
                '<span>' + esc(x.label) + '<span class="rt-meta">' + esc(off ? 'нет данных' : x.hint) + '</span></span></label>';
        }).join('') + '</div>' +
        '<div class="rt-upload-status" id="ratingExportStatus" aria-live="polite"></div>' +
        '<div class="rt-parts-foot"><button type="button" class="btn" id="ratingExportCancel">Отмена</button>' +
        '<button type="button" class="btn btn-primary" id="ratingExportGo">Выгрузить</button></div></div>';
    p.appendChild(ov);
    var go = byId('ratingExportGo'); if (go) go.focus();
}
function closeExport(){
    var m = exportModal();
    if (!m || st.exporting) return;
    m.parentNode.removeChild(m);
    var b = byId('ratingExportOpen'); if (b) b.focus();
}
function runExport(){
    var m = exportModal(), btn = byId('ratingExportGo'), s = byId('ratingExportStatus');
    if (!m || st.exporting) return;
    var parts = Array.prototype.filter.call(m.querySelectorAll('.rt-exp-cb'), function(c){ return c.checked && !c.disabled; })
        .map(function(c){ return c.value; });
    if (!parts.length) { if (s) { s.textContent = '❌ Выберите хотя бы один элемент'; s.classList.add('err'); } return; }
    st.exporting = true;
    if (btn) btn.disabled = true;
    if (s) { s.textContent = 'Формирование файла…'; s.classList.remove('err'); }
    fetch('/api/plugins/rating/export?parts=' + encodeURIComponent(parts.join(',')) + '&as_of=' + encodeURIComponent(st.loadDate || defaultLoadDate()), { credentials: 'same-origin', cache: 'no-store' })
        .then(function(r){
            if (!r.ok) return r.json().catch(function(){ return {}; }).then(function(j){ throw new Error(j.error || ('HTTP ' + r.status)); });
            var cd = r.headers.get('Content-Disposition') || '', mm = /filename\*=UTF-8''([^;]+)/i.exec(cd), m2 = /filename="?([^";]+)"?/i.exec(cd);
            var name = mm ? decodeURIComponent(mm[1]) : (m2 ? m2[1] : 'rating.xlsx');
            return r.blob().then(function(b){
                var a = document.createElement('a'), url = URL.createObjectURL(b);
                a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
                setTimeout(function(){ URL.revokeObjectURL(url); }, 4000);
                st.exporting = false;
                closeExport();
            });
        })
        .catch(function(e){
            st.exporting = false;
            if (btn) btn.disabled = false;
            if (s) { s.textContent = '❌ ' + (e.message || e); s.classList.add('err'); }
        });
}

/* ---- окно правки чисел графика (admin): рейтинг — баллы банков по кварталам, загрузка — показатели ТБ ---- */
function numStr(v, k){ return isNum(v) ? String(+(v * (k || 1)).toFixed(8)).replace('.', ',') : ''; }
function parseNum(t){  // '' -> null; «1 234,5» -> 1234.5; не число -> NaN
    t = String(t == null ? '' : t).replace(/[\s\u00a0\u202f]/g, '').replace(',', '.');
    if (!t) return null;
    return /^[-+]?(\d+\.?\d*|\.\d+)$/.test(t) ? Number(t) : NaN;
}
function editModal(){ return byId('ratingEditModal'); }
function editInput(attrs, val, label){
    return '<input type="text" inputmode="decimal" class="re-inp"' + attrs + ' value="' + esc(val) + '" data-orig="' + esc(val) + '" aria-label="' + esc(label) + '">';
}
function openEdit(kind){
    var p = panel(), d = st.data;
    if (kind === 'scores') { openRatingEdit(); return; }
    if (!p || editModal() || !canEdit()) return;
    var head, body, title, hint;
    if (kind === 'scores') {
        title = 'Изменить данные: рейтинг ТБ';
        hint = 'Баллы банков по кварталам. Пустая ячейка — у банка нет баллов за квартал. После сохранения места и график пересчитаются.';
        head = '<tr><th>Банк</th>' + (d.quarters || []).map(function(q){ return '<th>' + esc(q) + '</th>'; }).join('') + '</tr>';
        body = (d.rows || []).map(function(r){
            return '<tr><th class="re-bank">' + esc(r.bank) + '</th>' + (d.quarters || []).map(function(q, qi){
                return '<td>' + editInput(' data-row="' + r.pos + '" data-q="' + qi + '"', numStr(r.values[qi]), r.bank + ', ' + q) + '</td>';
            }).join('') + '</tr>';
        }).join('');
    } else {
        title = 'Изменить данные: количество текущих проектов ТБ';
        hint = 'Нагрузка в качестве руководителя и участника (столбик — их сумма) и загрузка нормативная в процентах (линия). Повторы ТБ — отдельные строки.';
        head = '<tr><th>ТБ</th><th>Нагрузка в качестве руководителя</th><th>Нагрузка в качестве участника</th><th>Всего</th><th>Загрузка нормативная, %</th></tr>';
        body = ((d.load && d.load.rows) || []).map(function(r){
            var a = ' data-pos="' + r.pos + '"';
            return '<tr data-pos="' + r.pos + '"><th class="re-bank">' + esc(r.bank) + '</th>' +
                '<td>' + editInput(a + ' data-field="lead"', numStr(r.lead), r.bank + ', руководитель') + '</td>' +
                '<td>' + editInput(a + ' data-field="member"', numStr(r.member), r.bank + ', участник') + '</td>' +
                '<td class="re-sum">' + esc(fmt2((Number(r.lead) || 0) + (Number(r.member) || 0))) + '</td>' +
                '<td>' + editInput(a + ' data-field="norm"', numStr(r.norm, 100), r.bank + ', загрузка нормативная, %') + '</td></tr>';
        }).join('');
    }
    var ov = document.createElement('div');
    ov.id = 'ratingEditModal';
    ov.className = 'rt-modal';
    ov.setAttribute('data-kind', kind);
    ov.innerHTML = '<div class="rt-modal-box re-box" role="dialog" aria-modal="true" aria-labelledby="ratingEditTitle">' +
        '<div class="rt-modal-head"><div class="rt-modal-title" id="ratingEditTitle">' + esc(title) + '</div>' +
        '<button type="button" class="rt-modal-x" id="ratingEditClose" aria-label="Закрыть">×</button></div>' +
        '<div class="rt-admin-hint">' + esc(hint) + ' Следующая загрузка файла .xlsx заменит эти правки.</div>' +
        '<div class="re-scroll"><table class="re-table"><thead>' + head + '</thead><tbody>' + body + '</tbody></table></div>' +
        '<div class="rt-upload-status" id="ratingEditStatus" aria-live="polite"></div>' +
        '<div class="re-foot"><button type="button" class="btn" id="ratingEditCancel">Отмена</button>' +
        '<button type="button" class="btn btn-primary" id="ratingEditSave">Сохранить</button></div></div>';
    p.appendChild(ov);
    var first = ov.querySelector('.re-inp');
    if (first) first.focus();
}
/* ---- окно правки рейтинга (admin): кварталы и численность ТБ по кварталам ----
   Итог = сумма баллов ТБ за квартал в «Таблице текущих проектов» × 1/EXP(численность / максимум численности
   за квартал). Итог вручную не правится: в окне он показан только для просмотра и пересчитывается при вводе
   численности, сохранённый итог считает сервер. Квартал без проектов показывает значение из файла. Баллы — 3 знака. */
var SEASONS = ['зима', 'весна', 'лето', 'осень'];
function normQ(s){ return String(s == null ? '' : s).replace(/\s+/g, ' ').trim().toLowerCase().replace(/ё/g, 'е'); }
function num3(v){ return isNum(v) ? fmt(v).replace(/[\s\u00a0\u202f]/g, '') : ''; }
function staffStr(v){ return isNum(v) ? String(+v.toFixed(6)).replace('.', ',') : ''; }
function nextQuarter(name){
    var m = /^\s*(\S+)\s+(\d{4})\s*$/.exec(name || ''), k = m ? SEASONS.indexOf(m[1].toLowerCase()) : -1;
    if (k < 0) return '';
    var y = +m[2] + (k === 3 ? 1 : 0), s = SEASONS[(k + 1) % 4];
    return s.charAt(0).toUpperCase() + s.slice(1) + ' ' + y;
}
function rtEdScore(c, b, co){  // итог квартала для просмотра: по формуле, если есть проекты, иначе — сохранённый
    var pq = ((st.data && st.data.points) || {})[normQ(c.name)];
    if (!pq) return { v: c.stored[b], calc: false };
    var sum = pq.banks && isNum(pq.banks[b]) ? pq.banks[b] : 0;
    return { v: isNum(co[b]) ? sum * co[b] : null, calc: true, sum: sum, co: co[b] };
}
function rtEdScores(ci){  // обновить строку итогов квартала ci в окне правки
    var ed = st.ed, c = ed && ed.cols[ci];
    if (!c) return;
    var co = coefOf(rtStaffNums(c), ed.banks);
    Array.prototype.forEach.call(document.querySelectorAll('#reScroll td.re-score[data-ci="' + ci + '"]'), function(td){
        var r = rtEdScore(c, td.getAttribute('data-bank'), co);
        td.textContent = isNum(r.v) ? num3(r.v) : '—';
        td.classList.toggle('re-file', !r.calc);
        td.title = r.calc ? 'Сумма баллов: ' + String(+r.sum.toFixed(6)).replace('.', ',') +
                            (isNum(r.co) ? ' × коэффициент ' + r.co.toFixed(9).replace('.', ',') : ' (не указана численность)')
                          : 'В таблице текущих проектов нет проектов за этот квартал — значение из загруженного файла';
    });
}
function coefOf(staff, banks){  // {банк: численность} -> {банк: 1/EXP(n / MAX)}
    var mx = 0, out = dict();
    banks.forEach(function(b){ var v = staff[b]; if (isNum(v) && v > mx) mx = v; });
    if (mx <= 0) return out;
    banks.forEach(function(b){ var v = staff[b]; if (isNum(v)) out[b] = 1 / Math.exp(v / mx); });
    return out;
}
function rtEdModel(){
    var d = st.data, banks = (d.banks || []).slice(), rows = d.rows || [];
    var cols = (d.no_data ? [] : (d.quarters || [])).map(function(q, qi){
        var c = { name: q, orig: q, stored: dict(), staff: dict() };
        banks.forEach(function(b){
            var r = rows.filter(function(x){ return x.bank === b; })[0], v = r ? r.values[qi] : null;
            c.stored[b] = isNum(v) ? v : null;
            c.staff[b] = staffStr(((d.staff || {})[q] || {})[b]);
        });
        return c;
    });
    return { banks: banks, cols: cols, snap: '' };
}
function rtEdSnap(ed){ return JSON.stringify(ed.cols.map(function(c){ return [c.name, c.staff]; })); }
function openRatingEdit(){
    var p = panel();
    if (!p || editModal() || !canEditRating()) return;
    var ed = rtEdModel();
    ed.snap = rtEdSnap(ed);
    rtEdPrep(ed);
    // v1.15: открыт квартал на графике — правится только он; «Итог за год» — все кварталы
    ed.only = st.quarter ? ed.cols.map(function(c){ return c.orig; }).indexOf(st.quarter) : -1;
    st.ed = ed;
    var ov = document.createElement('div');
    ov.id = 'ratingEditModal';
    ov.className = 'rt-modal';
    ov.setAttribute('data-kind', 'scores');
    ov.innerHTML = '<div class="rt-modal-box re-box" role="dialog" aria-modal="true" aria-labelledby="ratingEditTitle">' +
        '<div class="rt-modal-head"><div class="rt-modal-title" id="ratingEditTitle">Изменить данные: рейтинг ТБ</div>' +
        '<button type="button" class="rt-modal-x" id="ratingEditClose" aria-label="Закрыть">×</button></div>' +
        '<div class="rt-admin-hint" id="reHint"></div>' +
        '<div class="re-bar"><button type="button" class="btn" id="reAddQ">+ Добавить квартал</button>' +
        '<button type="button" class="btn" id="reAllQ">Все кварталы</button>' +
        '<span class="re-sp"></span></div>' +
        '<div class="re-scroll" id="reScroll"></div>' +
        '<div class="rt-upload-status" id="ratingEditStatus" aria-live="polite"></div>' +
        '<div class="re-foot"><button type="button" class="btn" id="ratingEditCancel">Отмена</button>' +
        '<button type="button" class="btn btn-primary" id="ratingEditSave">Сохранить</button></div></div>';
    p.appendChild(ov);
    rtEdRender();
    var first = ov.querySelector('.re-inp, .re-qname') || byId('reAddQ');
    if (first) first.focus();
}
function rtEdRender(){
    var ed = st.ed, box = byId('reScroll');
    if (!ed || !box) return;
    var one = ed.only != null && ed.only >= 0 && !!ed.cols[ed.only];
    var title = byId('ratingEditTitle'), hint = byId('reHint'), add = byId('reAddQ'), all = byId('reAllQ'), mb = box.closest('.re-box');
    if (title) title.textContent = 'Изменить данные: рейтинг ТБ' + (one ? ', ' + ed.cols[ed.only].name : '');
    if (hint) hint.textContent = one
        ? 'Численность ТБ за квартал. Рейтинг пересчитывается автоматически из баллов в таблице текущих проектов. Добавить, переименовать или удалить квартал — «Все кварталы».'
        : 'Рейтинг ТБ считается автоматически из баллов в таблице текущих проектов и численности ТБ. Здесь можно добавить, переименовать или удалить квартал и изменить численность. Новый квартал получает численность последнего квартала.';
    if (add) add.style.display = one ? 'none' : '';
    if (all) all.style.display = one ? '' : 'none';
    if (mb) mb.classList.toggle('re-one', one);
    if (!ed.cols.length) { box.innerHTML = '<div class="rt-empty">Кварталов пока нет. Нажмите «+ Добавить квартал».</div>'; return; }
    var vis = one ? [ed.only] : ed.cols.map(function(c, ci){ return ci; });
    var head = '<tr>' + (one ? '' : '<th class="re-q">Квартал</th>') + '<th class="re-lab"></th>' +
        ed.banks.map(function(b){ return '<th class="re-bh">' + esc(b) + '</th>'; }).join('') + '</tr>';
    var body = vis.map(function(ci){
        var c = ed.cols[ci];
        var q = one ? '' : '<th class="re-q" rowspan="2"><div class="re-qh"><input type="text" class="re-qname' + (c.name !== c.orig ? ' changed' : '') +
            '" data-ci="' + ci + '" value="' + esc(c.name) + '" maxlength="40" aria-label="Название квартала">' +
            '<button type="button" class="re-qdel" data-ci="' + ci + '" title="Удалить квартал" aria-label="Удалить квартал ' + esc(c.name) + '">×</button></div></th>';
        var staff = ed.banks.map(function(b){
            return '<td><input type="text" inputmode="decimal" class="re-inp' + (c.staff[b] !== c.origStaff(b) ? ' changed' : '') + '" data-ci="' + ci + '" data-bank="' + esc(b) +
                '" data-f="staff" value="' + esc(c.staff[b]) + '" aria-label="' + esc(b + ', ' + c.name + ', численность') + '"></td>';
        }).join('');
        var score = ed.banks.map(function(b){
            return '<td class="re-score" data-ci="' + ci + '" data-bank="' + esc(b) + '"></td>';
        }).join('');
        return '<tr class="re-g">' + q + '<th class="re-lab">Численность</th>' + staff + '</tr>' +
               '<tr><th class="re-lab" title="Рассчитывается автоматически, 3 знака">Рейтинг</th>' + score + '</tr>';
    }).join('');
    box.innerHTML = '<table class="re-table re-h" id="reGrid"><thead>' + head + '</thead><tbody>' + body + '</tbody></table>';
    vis.forEach(function(ci){ rtEdScores(ci); });
    rtEdValidate(false);
}
function rtEdShowAll(){
    var ed = st.ed;
    if (!ed) return;
    ed.only = -1;
    rtEdRender();
}
function rtStaffNums(c){
    var o = dict();
    Object.keys(c.staff).forEach(function(b){ var v = parseNum(c.staff[b]); o[b] = isFinite(v) ? v : null; });
    return o;
}
function rtEdPrep(ed){  // исходные значения для подсветки изменённых ячеек
    var d = st.data, orig = dict();
    rtEdModel().cols.forEach(function(c){ orig[c.orig] = c; });
    ed.cols.forEach(function(c){
        var o = c.orig != null ? orig[c.orig] : null;
        c.origStaff = function(b){ return o ? o.staff[b] : null; };
    });
    void d;
}
function rtEdValidate(focus){
    var m = editModal(), bad = null, seen = dict();
    if (!m) return null;
    m.querySelectorAll('.re-qname').forEach(function(inp){
        var n = normQ(inp.value), b = !n || seen[n];
        seen[n] = true;
        inp.classList.toggle('bad', !!b);
        if (b && !bad) bad = inp;
    });
    m.querySelectorAll('#reScroll .re-inp').forEach(function(inp){
        var v = parseNum(inp.value), b = (v !== null && !isFinite(v)) || (inp.getAttribute('data-f') === 'staff' && v !== null && v < 0);
        inp.classList.toggle('bad', !!b);
        if (b && !bad) bad = inp;
    });
    if (bad && focus) bad.focus();
    return bad;
}
function rtEdInput(inp){
    var ed = st.ed, c = ed && ed.cols[+inp.getAttribute('data-ci')];
    if (!c) return;
    if (inp.classList.contains('re-qname')) {
        c.name = inp.value;
        inp.classList.toggle('changed', c.name !== c.orig);
        rtEdScores(+inp.getAttribute('data-ci'));
    } else {
        var b = inp.getAttribute('data-bank');
        c.staff[b] = inp.value; inp.classList.toggle('changed', inp.value !== c.origStaff(b)); rtEdScores(+inp.getAttribute('data-ci'));
    }
    rtEdValidate(false);
}
function rtEdAdd(){
    var ed = st.ed;
    if (!ed) return;
    var src = ed.cols[0], d = st.data, c = { name: nextQuarter(src ? src.name : ''), orig: null, stored: dict(), staff: dict() };
    ed.banks.forEach(function(b){
        c.stored[b] = null;
        c.staff[b] = src ? src.staff[b] : staffStr((d.default_staff || {})[b]);
    });
    ed.cols.unshift(c);
    rtEdPrep(ed);
    rtEdRender();
    var q = document.querySelector('#reScroll .re-qname');
    if (q) { q.focus(); q.select(); }
}
function rtEdDel(ci){
    var ed = st.ed, c = ed && ed.cols[ci];
    if (!c) return;
    if (c.orig != null && !window.confirm('Удалить квартал «' + c.name + '» вместе с рейтингом и численностью? Изменение применится после «Сохранить».')) return;
    ed.cols.splice(ci, 1);
    rtEdRender();
}
function rtEdSave(){
    var ed = st.ed;
    if (!ed || st.editSaving) return;
    if (rtEdValidate(true)) { setEditStatus('❌ Проверьте выделенные ячейки: нужны число (численность — не меньше нуля) и непустое неповторяющееся название квартала', true); return; }
    if (rtEdSnap(ed) === ed.snap) { closeEdit(false); return; }
    var body = {
        version: st.version, banks: ed.banks,
        quarters: ed.cols.map(function(c){ return c.name.replace(/\s+/g, ' ').trim(); }),
        staff: ed.banks.map(function(b){ return ed.cols.map(function(c){ return parseNum(c.staff[b]); }); })
    };
    st.editSaving = true;
    var sb = byId('ratingEditSave'); if (sb) sb.disabled = true;
    setEditStatus('Сохранение…', false);
    window.trkApiJson('/api/plugins/rating/edit/rating', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body), label: 'Сохранение рейтинга' })
        .then(function(r){
            if (!r.success) throw new Error(r.error || 'Ошибка');
            st.editSaving = false;
            closeEdit(false);
            if (window.trkNotify) window.trkNotify('✅ Сохранено изменений: ' + r.changes, 'success');
            load(true);
        })
        .catch(function(e){
            st.editSaving = false;
            var b2 = byId('ratingEditSave'); if (b2) b2.disabled = false;
            setEditStatus('❌ ' + (e && e.message || e), true);
        });
}
function editDirty(){
    var m = editModal();
    if (m && m.getAttribute('data-kind') === 'scores') return !!(st.ed && rtEdSnap(st.ed) !== st.ed.snap);
    return !!(m && Array.prototype.some.call(m.querySelectorAll('.re-inp'), function(i){ return i.value !== i.getAttribute('data-orig'); }));
}
function closeEdit(ask){
    var m = editModal();
    if (!m || st.editSaving) return;
    if (ask && editDirty() && !window.confirm('Закрыть окно без сохранения изменений?')) return;
    var kind = m.getAttribute('data-kind');
    m.parentNode.removeChild(m);
    var b = document.querySelector('#panel-rating .rt-edit-open[data-edit="' + kind + '"]');
    if (b) b.focus();
}
function setEditStatus(text, isErr){
    var s = byId('ratingEditStatus');
    if (!s) return;
    s.textContent = text || '';
    s.classList.toggle('err', !!isErr);
}
function onEditInput(inp){
    var v = parseNum(inp.value), field = inp.getAttribute('data-field');
    var bad = (v !== null && !isFinite(v)) || (v === null && (field === 'lead' || field === 'member')) || (field && v !== null && v < 0);
    inp.classList.toggle('bad', !!bad);
    inp.classList.toggle('changed', inp.value !== inp.getAttribute('data-orig'));
    if (field === 'lead' || field === 'member') {  // «Всего» в окне считается сразу
        var tr = inp.closest('tr'), sum = tr && tr.querySelector('.re-sum');
        if (sum) {
            var a = parseNum(tr.querySelector('[data-field="lead"]').value), b = parseNum(tr.querySelector('[data-field="member"]').value);
            sum.textContent = isFinite(a) && isFinite(b) ? fmt2((a || 0) + (b || 0)) : '—';
        }
    }
}
function saveEdit(){
    var m = editModal();
    if (!m || st.editSaving) return;
    if (m.getAttribute('data-kind') === 'scores') { rtEdSave(); return; }
    var kind = m.getAttribute('data-kind'), cells = [], bad = null;
    m.querySelectorAll('.re-inp').forEach(function(inp){
        onEditInput(inp);
        if (inp.classList.contains('bad') && !bad) bad = inp;
        if (inp.value === inp.getAttribute('data-orig')) return;
        var v = parseNum(inp.value);
        if (kind === 'scores') cells.push({ row: +inp.getAttribute('data-row'), q: +inp.getAttribute('data-q'), value: v });
        else {
            var f = inp.getAttribute('data-field');
            cells.push({ pos: +inp.getAttribute('data-pos'), field: f, value: f === 'norm' && v !== null ? +(v / 100).toFixed(10) : v });
        }
    });
    if (bad) { setEditStatus('❌ Проверьте выделенные ячейки: нужно число' + (kind === 'load' ? ' не меньше нуля (у нагрузки — обязательно)' : ''), true); bad.focus(); return; }
    if (!cells.length) { closeEdit(false); return; }
    st.editSaving = true;
    var sb = byId('ratingEditSave'); if (sb) sb.disabled = true;
    setEditStatus('Сохранение…', false);
    window.trkApiJson('/api/plugins/rating/edit/' + kind, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ version: st.version, cells: cells }), label: 'Сохранение данных' })
        .then(function(r){
            if (!r.success) throw new Error(r.error || 'Ошибка');
            st.editSaving = false;
            closeEdit(false);
            if (window.trkNotify) window.trkNotify('✅ Сохранено изменений: ' + r.changes, 'success');
            load(true);
        })
        .catch(function(e){
            st.editSaving = false;
            var b2 = byId('ratingEditSave'); if (b2) b2.disabled = false;
            setEditStatus('❌ ' + (e && e.message || e), true);
        });
}

/* ---- режим редактирования «Таблицы текущих проектов» (admin) ---- */
function filledNew(){  // новые строки, где заполнено хоть что-то, кроме подставленного «№»
    var oj = proj.idx['№'];
    return proj.added.filter(function(a){
        return Object.keys(a).some(function(j){ return +j !== oj && String(a[j] == null ? '' : a[j]).trim() !== ''; });
    });
}
function delCount(){ return Object.keys(proj.deleted).length; }
function projDirty(){ return proj.editing && (Object.keys(proj.edits).length > 0 || filledNew().length > 0 || delCount() > 0); }
function syncProjEditTools(){
    var b = byId('rpEditBtn'), acts = byId('rpEditActs');
    if (!b) return;
    var p = st.data && st.data.projects, ok = canEdit() && !!(p && !p.error && (p.columns || []).length);
    b.hidden = !ok;
    b.classList.toggle('on', proj.editing);
    b.setAttribute('aria-pressed', proj.editing ? 'true' : 'false');
    b.title = proj.editing ? 'Выйти из режима редактирования' : 'Редактировать таблицу';
    if (acts) acts.hidden = !proj.editing;
    var sv = byId('rpEditSave'), n = Object.keys(proj.edits).length + filledNew().length + delCount();
    if (sv) { sv.textContent = n ? 'Сохранить (' + n + ')' : 'Сохранить'; sv.disabled = proj.saving; }
    var card = b.closest('.rp-card'); if (card) card.classList.toggle('rp-editing', proj.editing);
}
function stopProjEdit(){ proj.editing = false; proj.edits = dict(); proj.added = []; proj.deleted = dict(); proj.saving = false; syncProjEditTools(); }
function addProjRow(){
    if (!proj.editing || proj.saving) return;
    var a = dict(), oj = proj.idx['№'];
    if (oj != null) {  // «№» — следующий за наибольшим в таблице и среди новых строк
        var mx = 0;
        proj.rows.forEach(function(r){ var v = r.cells[oj]; if (typeof v === 'number' && v > mx) mx = v; });
        proj.added.forEach(function(x){ var v = +x[oj]; if (isFinite(v) && v > mx) mx = v; });
        a[oj] = String(Math.floor(mx) + 1);
    }
    proj.added.unshift(a);
    refreshProjects(); syncProjEditTools();
    var sc = byId('ratingProjectsScroll'); if (sc) sc.scrollTop = 0;
    var first = document.querySelector('#ratingProjects tr.rp-new[data-n="0"] .rp-inp:not([data-j="' + oj + '"])') ||
        document.querySelector('#ratingProjects tr.rp-new[data-n="0"] .rp-inp');
    if (first) first.focus({ preventScroll: true });
}
function delProjRow(n){
    if (!proj.added[n]) return;
    proj.added.splice(n, 1);
    refreshProjects(); syncProjEditTools();
}
function toggleDelRow(i){  // сохранённая строка: пометить на удаление / вернуть (удаляется при «Сохранить»)
    if (!proj.editing || proj.saving || !proj.rows[i]) return;
    if (proj.deleted[i]) delete proj.deleted[i]; else proj.deleted[i] = true;
    refreshProjects(); syncProjEditTools();
}
function toggleProjEdit(){
    if (proj.saving) return;
    if (proj.editing) {
        if (projDirty() && !window.confirm('Выйти из режима редактирования без сохранения изменений?')) return;
        stopProjEdit();
    } else {
        if (!canEdit()) return;
        if (proj.collapsed) toggleCollapse();
        proj.editing = true; proj.edits = dict(); proj.added = []; proj.deleted = dict(); proj.open = dict();
        syncProjEditTools();
    }
    hideTip(); refreshProjects();
}
function onProjInput(inp){
    fitInp(inp);
    if (inp.hasAttribute('data-n')) {  // новая строка
        var a = proj.added[+inp.getAttribute('data-n')];
        if (a) { a[+inp.getAttribute('data-j')] = inp.value; autofillFromTask(inp, a); syncProjEditTools(); }
        return;
    }
    var i = +inp.getAttribute('data-i'), j = +inp.getAttribute('data-j'), r = proj.rows[i];
    if (!r) return;
    var key = i + ':' + j;
    if (inp.value === r.text[j]) delete proj.edits[key]; else proj.edits[key] = inp.value;
    var td = inp.closest('td'); if (td) td.classList.toggle('rp-changed', key in proj.edits);
    syncProjEditTools();
}
function saveProjEdit(){
    if (proj.saving || !proj.editing) return;
    var pos = (proj.src && proj.src.row_pos) || [];
    var cells = Object.keys(proj.edits).filter(function(k){ return !proj.deleted[+k.split(':')[0]]; }).map(function(k){
        var a = k.split(':'), i = +a[0];
        return { row: pos[i] != null ? pos[i] : i, col: +a[1], value: proj.edits[k] };
    });
    var dels = Object.keys(proj.deleted).map(function(i){ i = +i; return pos[i] != null ? pos[i] : i; });
    var rows = filledNew().slice().reverse().map(function(a){  // в таблицу — в порядке добавления
        var o = {};
        Object.keys(a).forEach(function(j){ if (String(a[j] == null ? '' : a[j]).trim() !== '') o[j] = a[j]; });
        return o;
    });
    if (!cells.length && !rows.length && !dels.length) { stopProjEdit(); refreshProjects(); return; }
    if (dels.length && !window.confirm('Удалить строк из таблицы: ' + dels.length + '? Рейтинг будет пересчитан.')) return;
    proj.saving = true; syncProjEditTools();
    window.trkApiJson('/api/plugins/rating/edit/projects', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ version: st.version, cells: cells, new_rows: rows, deleted_rows: dels }), label: 'Сохранение таблицы' })
        .then(function(r){
            if (!r.success) throw new Error(r.error || 'Ошибка');
            stopProjEdit();
            var m = '✅ Таблица сохранена' + (r.changes ? ', изменено ячеек: ' + r.changes : '') + (r.added ? ', добавлено строк: ' + r.added : '') + (r.deleted ? ', удалено строк: ' + r.deleted : '') +
                '. Рейтинг пересчитан.';
            if ((r.quarters_added || []).length) m += ' В рейтинг добавлены кварталы: ' + r.quarters_added.join(', ') + '.';
            if ((r.quarters_skipped || []).length) m += ' ⚠ Не попали в рейтинг (квартал не вида «Зима 2027»): ' + r.quarters_skipped.join(', ') + '.';
            if (window.trkNotify) window.trkNotify(m, (r.quarters_skipped || []).length ? 'error' : 'success');
            load(true);
        })
        .catch(function(e){
            proj.saving = false; syncProjEditTools();
            if (window.trkNotify) window.trkNotify('❌ ' + (e && e.message || e), 'error');
        });
}
document.addEventListener('input', function(e){
    var t = e.target;
    if (!t || !t.classList) return;
    if (t.closest && t.closest('#reScroll')) { rtEdInput(t); return; }
    if (t.classList.contains('re-inp')) { onEditInput(t); return; }
    if (t.classList.contains('rp-inp')) onProjInput(t);
});
document.addEventListener('click', function(e){
    var t = e.target;
    if (!t || !t.closest) return;
    if (t.closest('#ratingExportOpen')) { openExport(); return; }
    if (t.closest('#ratingExportGo')) { runExport(); return; }
    if (t.closest('#ratingExportClose') || t.closest('#ratingExportCancel') || t.id === 'ratingExportModal') { closeExport(); return; }
    if (t.closest('#reAddQ')) { rtEdAdd(); return; }
    if (t.closest('#reAllQ')) { rtEdShowAll(); return; }
    var qd = t.closest('#reScroll .re-qdel');
    if (qd) { rtEdDel(+qd.getAttribute('data-ci')); return; }
    var eo = t.closest('#panel-rating .rt-edit-open');
    if (eo) { openEdit(eo.getAttribute('data-edit')); return; }
    if (t.closest('#ratingEditSave')) { saveEdit(); return; }
    if (t.closest('#ratingEditClose') || t.closest('#ratingEditCancel') || t.id === 'ratingEditModal') { closeEdit(true); return; }
    if (t.closest('#rpEditBtn') || t.closest('#rpEditCancel')) { toggleProjEdit(); return; }
    if (t.closest('#rpEditSave')) { saveProjEdit(); return; }
    var eva = t.closest('#rpEvalBar [data-eval-add]');
    if (eva) { evalAdd(+eva.getAttribute('data-eval-add')); return; }
    var evg = t.closest('#rpEvalBar [data-eval-go]');
    if (evg) { evalGo(+evg.getAttribute('data-eval-go')); return; }
    if (t.closest('#rpAddRow')) { addProjRow(); return; }
    var rd = t.closest('#ratingProjects .rp-rowdel');
    if (rd) { if (rd.hasAttribute('data-i')) toggleDelRow(+rd.getAttribute('data-i')); else delProjRow(+rd.getAttribute('data-n')); return; }
});
document.addEventListener('keydown', function(e){
    if (exportModal() && e.key === 'Escape') { e.preventDefault(); closeExport(); return; }
    if (!editModal()) return;
    if (e.key === 'Escape') { e.preventDefault(); closeEdit(true); return; }
    if (e.key === 'Enter' && e.target && e.target.classList && e.target.classList.contains('re-inp')) { e.preventDefault(); saveEdit(); }
});
window.addEventListener('beforeunload', function(e){
    if (projDirty() || editDirty()) { e.preventDefault(); e.returnValue = ''; }
});

/* ---- загрузка файла (admin): выбор с компьютера или перенос в окно ---- */
function uploadModal(){ return byId('ratingUploadModal'); }
function openUpload(){
    var p = panel();
    if (!p || uploadModal()) return;
    var ov = document.createElement('div');
    ov.id = 'ratingUploadModal';
    ov.className = 'rt-modal';
    ov.innerHTML = '<div class="rt-modal-box rt-up-box" role="dialog" aria-modal="true" aria-labelledby="ratingUploadTitle">' +
        '<div class="rt-modal-head"><div class="rt-modal-title" id="ratingUploadTitle">Загрузка из Excel</div>' +
        '<button type="button" class="rt-modal-x" id="ratingUploadClose" aria-label="Закрыть">×</button></div>' +
        '<label class="rt-drop" id="ratingDrop" tabindex="0">' +
        '<input type="file" id="ratingFileInput" accept=".xlsx,.xlsm,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" hidden>' +
        '<span class="rt-drop-icon">📄</span><span class="rt-drop-text">Перетащите файл .xlsx или</span>' +
        '<span class="btn btn-primary">Выберите файл</span></label>' +
        '<div id="ratingUploadParts"></div>' +
        '<div class="rt-upload-status" id="ratingUploadStatus" aria-live="polite"></div>' +
        '<details class="rt-hist"><summary class="rt-hist-title">История загрузок</summary><div id="ratingHist" class="rt-hist-list"><div class="rt-meta">Загрузка…</div></div></details></div>';
    p.appendChild(ov);
    var dz = byId('ratingDrop');
    if (dz) dz.focus();
    loadHistory();
}
function fmtSize(n){ return n >= 1048576 ? (n / 1048576).toFixed(1).replace('.', ',') + ' МБ' : Math.max(1, Math.round(n / 1024)) + ' КБ'; }
function loadHistory(){
    var box = byId('ratingHist');
    if (!box) return;
    fetch('/api/plugins/rating/uploads', { credentials: 'same-origin', cache: 'no-store' })
        .then(function(r){ return r.json(); })
        .then(function(d){
            var b = byId('ratingHist');
            if (!b) return;
            if (!d || !d.success) throw new Error((d && d.error) || 'Ошибка');
            if (!d.items.length) { b.innerHTML = '<div class="rt-meta">Загрузок ещё не было</div>'; return; }
            b.innerHTML = d.items.map(function(it){
                var who = it.source === 'import' ? 'импорт при запуске' : (it.username || '—');
                return '<div class="rt-hist-row' + (it.active ? ' active' : '') + '">' +
                    '<div class="rt-hist-main"><div class="rt-hist-file" title="' + esc(it.file) + '">' + esc(it.file) + '</div>' +
                    '<div class="rt-meta">' + esc(it.uploaded_at) + ' · ' + esc(who) + ' · ' + fmtSize(it.size) + '</div>' +
                    ((it.parts || []).length ? '<div class="rt-meta">Загружено: ' + esc(it.parts.join(', ')) + '</div>' : '') + '</div>' +
                    (it.active ? '<span class="rt-hist-badge">Активна</span>'
                               : '<button type="button" class="btn rt-hist-act" data-upload-id="' + it.id + '">Сделать активной</button>') +
                    '</div>';
            }).join('') + '<div class="rt-meta">Хранятся последние ' + d.keep + ' загрузок.</div>';
        })
        .catch(function(e){ var b = byId('ratingHist'); if (b) b.innerHTML = '<div class="rt-meta">❌ ' + esc(e.message || String(e)) + '</div>'; });
}
function activateUpload(id, btn){
    if (st.uploading) return;
    if (!window.confirm('Сделать эту загрузку активной? Текущие данные раздела будут заменены данными из неё.')) return;
    st.uploading = true;
    if (btn) btn.disabled = true;
    setUploadStatus('Переключение…', false);
    window.trkApiJson('/api/plugins/rating/uploads/activate', { method: 'POST', body: JSON.stringify({ id: id }),
                       headers: { 'Content-Type': 'application/json' }, label: 'Переключение загрузки' })
        .then(function(r){
            if (!r.success) throw new Error(r.error || 'Ошибка');
            setUploadStatus('', false);
            if (window.trkNotify) window.trkNotify('✅ Активна загрузка «' + r.file + '»: ' + (r.parts || []).join(', '), 'success');
            load(true);
        })
        .catch(function(err){ setUploadStatus('❌ ' + (err && err.message || err), true); })
        .then(function(){ st.uploading = false; loadHistory(); });
}
function closeUpload(){
    if (st.uploading) return;
    st.upFile = null;
    var m = uploadModal();
    if (m && m.parentNode) m.parentNode.removeChild(m);
    var b = byId('ratingUploadOpen');
    if (b) b.focus();
}
function setUploadStatus(text, isErr){
    var s = byId('ratingUploadStatus');
    if (!s) return;
    s.textContent = text || '';
    s.classList.toggle('err', !!isErr);
}
function uploadFile(file){  // шаг 1: какие элементы есть в файле
    if (!file || st.uploading) return;
    if (!/\.(xlsx|xlsm)$/i.test(file.name || '')) { setUploadStatus('❌ Нужен файл .xlsx', true); return; }
    if (file.size > MAX_UPLOAD) { setUploadStatus('❌ Файл больше 10 МБ', true); return; }
    st.uploading = true;
    st.upFile = null;
    var dz = byId('ratingDrop'), pb = byId('ratingUploadParts');
    if (dz) dz.classList.add('busy');
    if (pb) pb.innerHTML = '';
    setUploadStatus('Чтение «' + file.name + '»…', false);
    var fd = new FormData();
    fd.append('file', file, file.name);
    window.trkApiJson('/api/plugins/rating/upload/inspect', { method: 'POST', body: fd, label: 'Чтение файла' })
        .then(function(r){
            if (!r.success) throw new Error(r.error || 'Ошибка');
            st.uploading = false;
            st.upFile = file;
            setUploadStatus('', false);
            var box = byId('ratingUploadParts');
            if (!box) return;
            var dz1 = byId('ratingDrop'); if (dz1) dz1.hidden = true;
            box.innerHTML = '<div class="rt-up-file" title="' + esc(r.file) + '">📄 ' + esc(r.file) + '</div><div class="rt-parts">' + r.parts.map(function(x){
                return '<label class="rt-part' + (x.ok ? '' : ' off') + '"' + (x.ok ? '' : ' title="' + esc(x.error) + '"') + '><input type="checkbox" class="rt-up-cb" value="' + x.key + '"' + (x.ok ? ' checked' : ' disabled') + '>' +
                    '<span>' + esc(x.label) + '</span></label>';
            }).join('') + '</div><div class="rt-parts-foot"><button type="button" class="btn" id="ratingUploadReset">Другой файл</button>' +
                '<button type="button" class="btn btn-primary" id="ratingUploadGo">Загрузить выбранное</button></div>';
            var go = byId('ratingUploadGo'); if (go) go.focus();
        })
        .catch(function(err){
            st.uploading = false;
            setUploadStatus('❌ ' + (err && err.message || err), true);
        })
        .then(function(){
            var d2 = byId('ratingDrop'); if (d2) d2.classList.remove('busy');
            var fi = byId('ratingFileInput'); if (fi) fi.value = '';
        });
}
function uploadReset(){
    st.upFile = null;
    var box = byId('ratingUploadParts'); if (box) box.innerHTML = '';
    setUploadStatus('', false);
    var dz = byId('ratingDrop'); if (dz) { dz.hidden = false; dz.focus(); }
}
function uploadGo(){  // шаг 2: заменить отмеченные элементы
    var file = st.upFile, box = byId('ratingUploadParts');
    if (!file || !box || st.uploading) return;
    var parts = Array.prototype.filter.call(box.querySelectorAll('.rt-up-cb'), function(c){ return c.checked && !c.disabled; })
        .map(function(c){ return c.value; });
    if (!parts.length) { setUploadStatus('❌ Отметьте хотя бы один элемент', true); return; }
    var names = Array.prototype.filter.call(box.querySelectorAll('.rt-up-cb'), function(c){ return c.checked && !c.disabled; })
        .map(function(c){ return c.parentNode.querySelector('span').firstChild.textContent; });
    if (!window.confirm('Заменить данные: ' + names.join(', ') + '? Ручные правки в этих элементах будут заменены данными из файла.')) return;
    st.uploading = true;
    var go = byId('ratingUploadGo'); if (go) go.disabled = true;
    setUploadStatus('Загрузка «' + file.name + '»…', false);
    var fd = new FormData();
    fd.append('file', file, file.name);
    fd.append('parts', parts.join(','));
    window.trkApiJson('/api/plugins/rating/upload', { method: 'POST', body: fd, label: 'Загрузка таблицы' })
        .then(function(r){
            if (!r.success) throw new Error(r.error || 'Ошибка');
            st.uploading = false;
            st.upFile = null;
            if (window.trkNotify) window.trkNotify('✅ Файл «' + r.file + '» загружен: ' + (r.parts || []).join(', '), 'success');
            closeUpload();
            load(true);
        })
        .catch(function(err){
            st.uploading = false;
            var g2 = byId('ratingUploadGo'); if (g2) g2.disabled = false;
            setUploadStatus('❌ ' + (err && err.message || err), true);
        });
}
function inDrop(t){ return !!(t && t.closest && t.closest('#ratingDrop')); }
function hasFiles(e){
    var dt = e.dataTransfer;
    if (!dt || !dt.types) return false;
    for (var i = 0; i < dt.types.length; i++) if (dt.types[i] === 'Files') return true;
    return false;
}
['dragenter', 'dragover'].forEach(function(type){
    document.addEventListener(type, function(e){
        if (!uploadModal() || !hasFiles(e)) return;
        e.preventDefault();  // иначе браузер откроет файл вместо загрузки
        var dz = byId('ratingDrop');
        if (dz) dz.classList.toggle('over', inDrop(e.target));
        if (e.dataTransfer) e.dataTransfer.dropEffect = inDrop(e.target) ? 'copy' : 'none';
    });
});
document.addEventListener('dragleave', function(e){
    var dz = byId('ratingDrop');
    if (dz && inDrop(e.target) && !inDrop(e.relatedTarget)) dz.classList.remove('over');
});
document.addEventListener('drop', function(e){
    if (!uploadModal() || !hasFiles(e)) return;
    e.preventDefault();
    var dz = byId('ratingDrop');
    if (dz) dz.classList.remove('over');
    if (!inDrop(e.target)) return;
    var files = e.dataTransfer.files;
    if (files.length > 1) { setUploadStatus('❌ Перетащите один файл', true); return; }
    uploadFile(files[0]);
});
document.addEventListener('keydown', function(e){
    if (!uploadModal()) return;
    if (e.key === 'Escape') { e.preventDefault(); closeUpload(); return; }
    if ((e.key === 'Enter' || e.key === ' ') && e.target && e.target.id === 'ratingDrop') {
        e.preventDefault();
        var fi = byId('ratingFileInput'); if (fi && !st.uploading) fi.click();
    }
});

/* Автоопроса нет: данные запрашиваются при первом открытии вкладки (в т.ч. после перезагрузки
   страницы) и по кнопке «Обновить». Повторный переход на вкладку показывает уже полученные данные. */
function activate(){ load(!st.data); }  // при каждом открытии: дешёвая проверка версии + свежая нагрузка по карте
window.__trkRatingRender = { activate: activate };

document.addEventListener('click', function(e){
    if (!e.target || !e.target.closest) return;
    if (e.target.closest('.tracker-tab[data-tab="rating"]')) { setTimeout(activate, 0); return; }
    if (e.target.closest('.tracker-tab[data-tab]')) { closePop(false); hideTip(); }
    if (e.target.closest('#ratingRefresh')) { refreshNow(); return; }
    if (e.target.closest('#ratingUploadOpen')) { openUpload(); return; }
    if (e.target.closest('#ratingUploadGo')) { uploadGo(); return; }
    if (e.target.closest('#ratingUploadReset')) { uploadReset(); return; }
    var ab = e.target.closest('.rt-hist-act');
    if (ab) { activateUpload(+ab.getAttribute('data-upload-id'), ab); return; }
    if (e.target.closest('#ratingUploadClose') || (e.target.id === 'ratingUploadModal')) { closeUpload(); return; }
    if (e.target.closest('#rpCollapse')) { toggleCollapse(); return; }
});
document.addEventListener('change', function(e){
    if (e.target && e.target.id === 'ratingLoadDate') { changeLoadDate(e.target); return; }
    if (e.target && e.target.id === 'ratingEarlier') { pickEarlier(e.target.value); return; }
    if (e.target && e.target.id === 'ratingFileInput' && e.target.files && e.target.files[0]) uploadFile(e.target.files[0]);
});

function boot(){ if (isActive()) activate(); }
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();


})();
"""
