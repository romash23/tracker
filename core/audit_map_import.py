"""Синхронизация «Карты проверок» трекера с листом «Карта проверок» книги banks_by_season.xlsx.

Два шага, как у загрузки рейтинга:
  inspect(raw, db)          -> план: что будет создано / дополнено, предупреждения. БД не меняется.
  apply(raw, db, user, ...) -> выполняет тот же план в одной транзакции.

Правила (подробно — core/SPEC.md, раздел «Карта проверок: загрузка из таблицы»):
  * Строка файла сопоставляется с задачей трекера по ключу map_key (сохраняется при прошлой загрузке),
    затем по «Наименование АП» + карман, затем по уникальному «Наименование АП». Сравнение без учёта
    регистра, ё/е, лишних пробелов, кавычек и конечной точки. Совпавшая задача не дублируется.
  * Поля трекера (направление, карман, куратор ЦА, руководитель, тип) заполняются из файла, только если
    в трекере они пустые. Непустые значения трекера не перезаписываются: расхождения показываются в плане.
  * Участники объединяются: банки из файла добавляются, имеющиеся не удаляются.
  * Поля самой карты (№, тип активности, статус АП, план. завершение, баллы, исходный текст ТБ)
    хранятся в колонках map_* и при каждой загрузке берутся из файла.
  * Статус трекера синхронизируется со статусом карты при загрузке и правке карты.
  * Банк из файла, которого нет в справочнике, добавляется в справочник (core/tb_banks.py).
  * «Статус АП» хранится в единой записи (canon_status: «отмена» -> «Отмена»). Выбрать в трекере
    можно только статус, который уже есть у проверок, то есть пришёл из файла (statuses()).
  * calc_load() — нагрузка ТБ по карте для графика «Количество текущих проектов ТБ» (rating.py):
    map_scores_json × вес этапа на дату; без карты — доля участия × коэффициент руководителя
    из существующего плана. Статусы завершения/отмены обрабатываются как на Ганте.
"""
import responsibles as _responsibles
import directions as _dirs
from rating_values import normalize_project_value, project_choices, project_field, validate_project_choice

import os
import contextlib
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import io
import json
import math
import re
import secrets
from datetime import datetime, date, timezone, timedelta

import tb_banks

SHEET = 'Карта проверок'
BANKS = list(tb_banks.ABBRS)
MAP_COLS = (('map_no', "TEXT DEFAULT ''"), ('map_key', "TEXT DEFAULT ''"), ('map_activity', "TEXT DEFAULT ''"),
            ('map_status', "TEXT DEFAULT ''"), ('map_lead_tb', "TEXT DEFAULT ''"),
            ('map_participants', "TEXT DEFAULT ''"), ('map_plan_end', "TEXT DEFAULT ''"),
            ('map_scores_json', "TEXT DEFAULT ''"), ('map_synced_at', "TEXT DEFAULT ''"),
            # v1.17: баллы рейтинга банкам-участникам и поля строки «Таблицы текущих проектов»; в файле карты их нет
            ('map_points_json', "TEXT DEFAULT ''"), ('map_project_json', "TEXT DEFAULT ''"))
# Заголовок -> поле. Ищется по началу нормализованного заголовка.
HEADERS = (('номер', 'no'), ('направление', 'direction'), ('тип активности', 'activity'), ('карман', 'pocket'),
           ('ответственный', 'responsible'), ('наименование ап', 'name'), ('статус ап', 'status'),
           ('отв. тб', 'lead'), ('отв тб', 'lead'), ('участники', 'participants'),
           ('дата планируемого завершения', 'plan_end'), ('дата', 'plan_end'))
STATUS_DONE = ('завершено', 'завершена', 'завершен')
STATUS_CANCEL = ('отмена', 'отменено', 'отменена')
MAX_ROWS = 5000
# Коэффициент этапа для нагрузки ТБ: «Статус АП» -> множитель. Другие статусы в нагрузку не входят.
LOAD_COEF = {'проверка': 1.0, 'подготовка': 0.7, 'реализация': 0.5, 'в работе': 1.0}  # «в работе» — старые файлы карты
# v1.25 (обратная связь куратора, 23.12.2026): статусы АП в порядке жизненного цикла проверки.
# «Оценка ТБ» — проверка ждёт оценки банков в «Рейтинг и загрузка ТБ» и остаётся в карте, чтобы её не забыли оценить;
# «Завершено» ставится только автоматически, когда суперадмин согласует строку проверки в рейтинге
# (complete_after_approval). «В работе» больше не выбирается; «Оценка» из старых файлов = «Оценка ТБ».
STATUS_EVAL = 'Оценка'   # v1.26: статус проверки — «Оценка» (этап плана — «Оценка ТБ»)
STATUS_LIST = ('План', 'Подготовка', 'Проверка', 'Реализация', STATUS_EVAL, 'Завершено', 'Отмена')
MANUAL_STATUSES = tuple(x for x in STATUS_LIST if x != 'Завершено')
OTHER_STATUSES = ('План', 'В работе', STATUS_EVAL, 'Завершено', 'Отмена')
OTHER_MANUAL_STATUSES = tuple(x for x in OTHER_STATUSES if x != 'Завершено')
STATUS_ALIAS = {'оценка': STATUS_EVAL, 'оценка тб': STATUS_EVAL}  # v1.26: «Оценка ТБ» из v1.25 -> «Оценка»
# порядок статусов в списке и сортировке; неизвестные — после них по алфавиту
STATUS_ORDER = tuple(x.lower() for x in STATUS_LIST) + ('в работе', 'оценка тб')
# этап плана -> «Статус АП» (таблица связки, 23.12.2026). «Запас» нужен только для планирования и своего статуса
# не имеет: сразу после «Реализации согласования» начинается «Оценка ТБ», поэтому дни запаса — уже «Оценка ТБ».
# До начала первого этапа — «План».
STAGE_STATUS = {'подготовка': 'Подготовка', 'проверка_нжя': 'Проверка', 'проверка_соглЦА': 'Проверка',
                'ос_проф': 'Реализация', 'реализация_возражения': 'Реализация',
                'реализация_согласования': 'Реализация', 'запас': STATUS_EVAL, 'оценка_тб': STATUS_EVAL}
PLAN_BEFORE = 'План'
EVAL_KIND = 'rating_eval'   # уведомление «оцените проверку в рейтинге»


def _norm(v):
    return re.sub(r'\s+', ' ', str(v if v is not None else '')).strip().lower().replace('ё', 'е')


def norm_name(v):
    s = _norm(v)
    s = re.sub(r'[«»"“”„\']', '', s)
    s = re.sub(r'\s+', ' ', s).strip().rstrip('.').strip()
    return s


def _txt(v):
    if v is None:
        return ''
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, datetime):
        return v.strftime('%d.%m.%Y')
    return re.sub(r'[ \t]+', ' ', str(v)).strip()


_MON_ABBR_RU = ('янв', 'фев', 'мар', 'апр', 'май', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек')


def _plan_end_txt(v, noyear=False):
    """Дата планируемого завершения: ячейка-дата, показанная без года, -> «10 янв» (год выберет guess_day)."""
    if noyear and isinstance(v, datetime):
        return '%d %s' % (v.day, _MON_ABBR_RU[v.month - 1])
    return _txt(v)


def _num(v):
    if v is None or v == '':
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace('\xa0', '').replace(' ', '').replace(',', '.')
    try:
        return float(s)
    except ValueError:
        return None


def ensure_columns(db):
    from db import ensure_stage_end_columns
    ensure_stage_end_columns(db)
    cols = {r['name'] for r in db.query('PRAGMA table_info(tasks)')}
    # audit_type обычно добавляет миграция app.py; здесь — на случай старой БД
    for c, ddl in MAP_COLS + (('audit_type', "TEXT DEFAULT ''"),):
        if c not in cols:
            db.exec('ALTER TABLE tasks ADD COLUMN %s %s' % (c, ddl))
            print('[INIT] tasks.%s добавлено' % c)
    db.exec(EXT_DDL)
    # «Статус АП» из прежних загрузок: «отмена» и «Отмена» — один статус
    # v1.25: «Оценка» -> «Оценка ТБ» (проверка остаётся в работе и в карте до согласования оценок)
    fix = [(canon_status(r['map_status']), r['id'], r['status'] or '')
           for r in db.query("SELECT id, map_status, status FROM tasks WHERE map_status<>''")
           if canon_status(r['map_status']) != r['map_status']]
    if fix:
        with db.transaction() as tx:
            for v, tid, st in fix:
                if tracker_status(v) == 'done' and st not in ('done', 'cancelled'):
                    st = 'done'
                tx.exec('UPDATE tasks SET map_status=?, status=? WHERE id=?', (v, st, tid))
        print('[INIT] «Статус АП» приведён к единой записи у %d проверок' % len(fix))
    if 'task_kind' in cols:
        with db.transaction() as tx:
            for row in db.query("SELECT * FROM tasks WHERE task_kind='other'"):
                ms = other_status(row)
                st = other_tracker_status(ms)
                if ms != row.get('map_status') or st != row.get('status'):
                    tx.exec('UPDATE tasks SET map_status=?, status=? WHERE id=?', (ms, st, row['id']))
    # список статусов для выбора: при первом запуске берётся из уже загруженных проверок
    if db.get_setting(STATUSES_KEY) is None:
        remember_statuses(db, [r['map_status'] for r in db.query("SELECT DISTINCT map_status FROM tasks WHERE map_status<>''")])


def canon_status(v):
    """Единая запись статуса: лишние пробелы убраны, «отмена» -> «Отмена» (строчная первая буква -> прописная)."""
    s = re.sub(r'\s+', ' ', str(v if v is not None else '')).strip()
    s = s[:1].upper() + s[1:] if s[:1].islower() else s
    return STATUS_ALIAS.get(_norm(s), s)   # v1.25: «Оценка» -> «Оценка ТБ»


def _status_rank(v):
    k = _norm(v)
    return (STATUS_ORDER.index(k), '') if k in STATUS_ORDER else (len(STATUS_ORDER), k)


STATUSES_KEY = 'audit_map.statuses'   # settings: все статусы АП, встречавшиеся в загруженных файлах карты


def _saved_statuses(db):
    try:
        v = json.loads(db.get_setting(STATUSES_KEY) or '[]')
        return [canon_status(x) for x in v if canon_status(x)] if isinstance(v, list) else []
    except (ValueError, TypeError):
        return []


def remember_statuses(db, vals):
    """Добавляет статусы файла в список выбора. Список только растёт: статус не пропадает,
    когда его сменили у последней проверки, иначе вернуть прежнее значение было бы нельзя."""
    seen = {_norm(x): x for x in _saved_statuses(db)}
    n = len(seen)
    for v in vals:
        v = canon_status(v)
        if v:
            seen.setdefault(_norm(v), v)
    if len(seen) != n or db.get_setting(STATUSES_KEY) is None:
        db.set_setting(STATUSES_KEY, json.dumps(sorted(seen.values(), key=_status_rank), ensure_ascii=False))


def statuses(db):
    """v1.25: статусы АП карты — STATUS_LIST (без «В работе» и «Оценки»). Вручную выбирается любой, кроме «Завершено»
    (MANUAL_STATUSES); у проверки с датами этапов ручная смена статуса правит этапы плана (plan_shift)."""
    return list(STATUS_LIST)


def load_coef(status):
    return LOAD_COEF.get(_norm(status), 0.0)


def scores_of(js):
    """map_scores_json -> {банк: число}; битый JSON — пусто."""
    try:
        o = json.loads(js) if js else {}
    except (TypeError, ValueError):
        return {}
    return {str(b): float(x) for b, x in (o.items() if isinstance(o, dict) else ())
            if isinstance(x, (int, float)) and not isinstance(x, bool) and x}


def samara_today():
    return datetime.now(timezone(timedelta(hours=4))).date()


def load_date(as_of=None):
    today = samara_today()
    if as_of is None or as_of == '':
        return today
    try:
        if isinstance(as_of, datetime):
            value = as_of.date()
        elif isinstance(as_of, date):
            value = as_of
        elif re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(as_of)):
            value = date.fromisoformat(as_of)
        else:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError('Некорректная дата as_of: ожидается ГГГГ-ММ-ДД')
    return min(value, today)


def calc_load(db, as_of=None, direction='all'):
    """v1.26: нагрузка ТБ на дату = недельная нагрузка (неделя, в которую попадает дата) по единому расчёту карточки
    (task_week_load: этапы × коэффициент банка + ручные правки) — те же числа, что на Ганте и в карте."""
    d = load_date(as_of)
    day, mon = d.isoformat(), _iso(_monday(d))
    dir_filter = str(direction or 'all').lower()
    ctx = load_ctx(db)
    ab = ctx['abbr']
    lead, total, n, items = {}, {}, 0, []
    for r in db.query('SELECT * FROM tasks'):
        r = dict(r)
        tt = r.get('task_type') or ''
        # p59: КР/РК — по 1/2 в каждом направлении фильтра; пусто — без нагрузки (task_week_load)
        part = _dirs.share(tt, dir_filter) if dir_filter in ('corp', 'retail') else 1.0
        if part <= 0:
            continue
        x = task_week_load(r, ctx, mon, day)
        loads = {ab.get(b, b): v['load'] * part for b, v in x['banks'].items() if v['load'] > 0}
        if not loads:
            continue
        n += 1
        lb = ab.get(lead_bank(r, ctx), '')
        for bank, v in loads.items():
            total[bank] = total.get(bank, 0.0) + v
            if bank == lb:
                lead[bank] = lead.get(bank, 0.0) + v
        st = x['stage'] or {}
        items.append({'id': r['id'], 'name': r['name'] or '', 'status': r.get('map_status') or '',
                      'stage': st.get('key') or ('other' if (r.get('task_kind') or 'audit') == 'other' else ''),
                      'stage_label': st.get('label') or '', 'start': st.get('start') or '', 'end': st.get('end') or '',
                      'k': x['w'], 'lead': lb, 'week': mon,
                      'scores': {ab.get(b, b): v['coef'] for b, v in x['banks'].items() if v['load'] > 0},
                      'loads': loads, 'manual': sorted(ab.get(b, b) for b, v in x['banks'].items() if v['man'])})
    return {'lead': lead, 'total': total, 'tasks': n, 'items': items, 'as_of': day, 'week': mon, 'direction': dir_filter}


def split_banks(text):
    """«ПБ, ЦЧБ / ВВБ. СЗБ и УБ» -> ['ПБ','ЦЧБ','ВВБ','СЗБ','УБ'] (только известные аббревиатуры) и остаток."""
    known, rest = [], []
    for p in re.split(r'[,;/.\n]+|\s+и\s+', str(text or '')):
        p = p.strip().upper()
        if not p:
            continue
        if p in BANKS:
            if p not in known:
                known.append(p)
        else:
            rest.append(p)
    return known, rest


# ---------------- чтение файла ----------------
def read_rows(raw):
    """bytes xlsx -> (rows: list[dict], warnings). ValueError — если лист/шапка не найдены."""
    try:
        import openpyxl
    except ImportError:
        # openpyxl нет в окружении (embedded Python на Windows): читаем встроенным читателем
        import xlsx_lite as openpyxl
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception as e:
        raise ValueError('Не удалось открыть файл как .xlsx (%s)' % type(e).__name__)
    try:
        ws, sname = None, None
        for sn in wb.sheetnames:
            if _norm(sn) == _norm(SHEET):
                ws, sname = wb[sn], sn
                break
        if ws is None:
            raise ValueError('В файле нет листа «%s»' % SHEET)
        it = ws.iter_rows(values_only=True)
        head, hidx = None, 0
        for i, r in enumerate(it):
            if i > 15:
                break
            if any(_norm(c).startswith('наименование ап') for c in (r or ())):
                head, hidx = list(r), i
                break
        if head is None:
            raise ValueError('На листе «%s» не найдена шапка со столбцом «Наименование АП»' % SHEET)
        cmap, banks, other = {}, {}, []
        for j, c in enumerate(head):
            h = _norm(c)
            if not h:
                continue
            up = str(c).strip().upper()
            if up in BANKS:
                # шапка листа: банки идут дважды (баллы слева, «Нагрузка» справа) — берём первое вхождение
                banks.setdefault(up, j)
                continue
            other.append((j, h))
        # П.15: префиксы по приоритету HEADERS (сначала точные), а не по порядку столбцов — иначе «Дата начала»
        # левее «Даты планируемого завершения» захватывала plan_end по общему префиксу «дата».
        used = set()
        for pref, key in HEADERS:
            if key in cmap:
                continue
            for j, h in other:
                if j not in used and h.startswith(pref):
                    cmap[key] = j
                    used.add(j)
                    break
        # Дата в формате без года («10.янв», d-mmm): Excel хранит год ввода (2026), а пользователь его не видит и
        # не задавал — такую дату считаем «без года», год выберет guess_day (ближайшая дата), как у текста «10 янв».
        noyear = set()
        if 'plan_end' in cmap:
            try:
                import xlsx_lite
                noyear = xlsx_lite.noyear_date_rows(io.BytesIO(raw), sname, cmap['plan_end'] + 1)
            except Exception:
                noyear = set()
        rows, warns = [], []
        for n, r in enumerate(it, start=hidx + 2):
            r = list(r or ())
            g = lambda k: r[cmap[k]] if k in cmap and cmap[k] < len(r) else None
            name = _txt(g('name'))
            if not name:
                if any(_txt(x) for x in r):
                    warns.append('Строка %d: нет «Наименование АП», пропущена' % n)
                continue
            if len(rows) >= MAX_ROWS:
                raise ValueError('Слишком много строк (больше %d)' % MAX_ROWS)
            scores = {}
            for b, j in banks.items():
                v = r[j] if j < len(r) else None
                x = _num(v)
                if x is None and _txt(v):
                    warns.append('Строка %d, %s: «%s» не число, балл не учтён' % (n, b, _txt(v)))
                if x:
                    scores[b] = x
            rows.append({'row': n, 'no': _txt(g('no')), 'direction': _txt(g('direction')),
                         'activity': _txt(g('activity')), 'pocket': _txt(g('pocket')),
                         'responsible': _txt(g('responsible')), 'name': name[:200],
                         'status': canon_status(_txt(g('status'))), 'lead': _txt(g('lead')),
                         'participants': _txt(g('participants')), 'plan_end': _plan_end_txt(g('plan_end'), n in noyear),
                         'scores': scores})
        if not rows:
            raise ValueError('На листе «%s» нет строк с проверками' % SHEET)
        return rows, warns
    finally:
        wb.close()


# ---------------- план ----------------
def _direction(v):
    # p59: К, Р, КР/К/Р (лидер К), РК/Р/К (лидер Р); пусто или «-» — без направления
    return _dirs.norm_task_type(v)


def _pocket(v):
    s = _txt(v)
    return '' if _norm(s) in ('вне кармана', '-', '—', '') else s[:200]


def _status(v):
    s = _norm(v)
    if s in STATUS_DONE:
        return 'done'
    if s in STATUS_CANCEL:
        return 'cancelled'
    return 'active'


# п.12: «Тип активности» файла -> вид задачи трекера и подвид «Прочее»
_KIND_AUDIT = ('ап', 'аудиторская проверка')
_SUBKIND_BY_ACTIVITY = {'доп. активность в рамках кармана': 'audit_extra', 'цк': 'ck'}
OTHER_SUBKIND_LABEL = {'audit_extra': 'Доп. задача в проверке', 'ck': 'Задача по ЦК', 'other': 'Другое'}
_SUBKIND_AUDIT_TYPE = {'audit_extra': 'Доп. активность в рамках кармана', 'ck': 'ЦК', 'other': 'Прочее'}
KIND_LABEL = {'audit': 'АП', 'other': 'Прочее'}


def activity_kind(v):
    """«Тип активности» -> (task_kind, other_subkind). АП/«Аудиторская проверка» -> audit; пусто -> (None, '');
    «Доп. активность в рамках кармана» -> other/audit_extra, «ЦК» -> other/ck, любой другой текст -> other/other."""
    s = _norm(v)
    if not s:
        return None, ''
    if s in _KIND_AUDIT:
        return 'audit', ''
    return 'other', _SUBKIND_BY_ACTIVITY.get(s, 'other')


def other_map_status(v):
    """Статус файла для «Прочее»: План/В работе/Оценка/Завершено/Отмена как есть; статусы АП
    (Подготовка, Проверка, Реализация и прочие) -> «В работе»; пусто -> ''."""
    s = canon_status(v)
    if not s:
        return ''
    if s in OTHER_STATUSES:
        return s
    if _norm(s) in STATUS_DONE:
        return 'Завершено'
    if _norm(s) in STATUS_CANCEL:
        return 'Отмена'
    return 'В работе'


def other_loads_from_scores(scores, bank_id, dep_ids, row):
    """Числа в столбцах банков у «Прочее» = нагрузка банка в неделю (без коэффициента статуса).
    Общая «Нагрузка в неделю» = самое частое число (при равенстве — первое по файлу), отличные — своя нагрузка банка.
    Нет чисел -> (None, {}, warns)."""
    vals, warns = {}, []
    for b, v in (scores or {}).items():
        d = bank_id.get(b)
        if not d or d not in dep_ids:
            warns.append('Строка %d, %s: банк не участник задачи, нагрузка не учтена' % (row, b))
            continue
        if not (0 < v <= 100):
            warns.append('Строка %d, %s: нагрузка %s вне диапазона 0–100, не учтена' % (row, b, v))
            continue
        vals[d] = round(float(v), 4)
    if not vals:
        return None, {}, warns
    cnt = {}
    for v in vals.values():
        cnt[v] = cnt.get(v, 0) + 1
    best = max(cnt.values())
    general = next(v for v in vals.values() if cnt[v] == best)
    own = {d: v for d, v in vals.items() if abs(v - general) >= 0.005}
    return general, own, warns


def map_key(name, pocket):
    return norm_name(name) + '|' + norm_name(_pocket(pocket))


def _resp(text):
    """п.4: «Ответственный ЦА» из файла -> «Иванов И., Петрова С.» (разделители «,» «/» «;»)."""
    try:
        return _responsibles.normalize(text)
    except ValueError:
        return ', '.join(_responsibles.real_names(text))[:_responsibles.MAX_LEN]


def build_plan(db, rows):
    ensure_columns(db)
    tasks = db.query('SELECT * FROM tasks')
    tdeps = {}
    for r in db.query('SELECT task_id, department_id FROM task_departments'):
        tdeps.setdefault(r['task_id'], set()).add(r['department_id'])
    bank_id = tb_banks.bank_ids(db)
    _dep_ids = {d['id'] for d in db.query('SELECT id FROM departments')}
    new_banks = []
    by_key, by_name_pocket, by_name = {}, {}, {}
    for t in tasks:
        if t.get('map_key'):
            by_key.setdefault(t['map_key'], []).append(t)
        nn = norm_name(t.get('name'))
        by_name_pocket.setdefault((nn, norm_name(t.get('pocket'))), []).append(t)
        by_name.setdefault(nn, []).append(t)
    file_names = {}
    for r in rows:
        file_names[norm_name(r['name'])] = file_names.get(norm_name(r['name']), 0) + 1
    used, items, warns = set(), [], []
    seen_keys = {}
    for r in rows:
        key = map_key(r['name'], r['pocket'])
        if key in seen_keys:
            warns.append('Строка %d повторяет строку %d (то же наименование и карман), пропущена'
                         % (r['row'], seen_keys[key]))
            continue
        seen_keys[key] = r['row']
        nn = norm_name(r['name'])
        cand = [t for t in by_key.get(key, []) if t['id'] not in used]
        how = 'ключ прошлой загрузки'
        if not cand:
            cand = [t for t in by_name_pocket.get((nn, norm_name(_pocket(r['pocket']))), []) if t['id'] not in used]
            how = 'наименование и карман'
        if not cand and file_names.get(nn) == 1:
            c2 = [t for t in by_name.get(nn, []) if t['id'] not in used and not t.get('map_key')]
            if len(c2) == 1:
                cand, how = c2, 'наименование'
            elif len(c2) > 1:
                warns.append('Строка %d «%s»: в трекере %d задачи с таким наименованием, создана новая'
                             % (r['row'], r['name'], len(c2)))
        task = cand[0] if cand else None
        if len(cand) > 1:
            warns.append('Строка %d «%s»: подходит %d задач трекера, взята первая' % (r['row'], r['name'], len(cand)))
        lead_ab, lead_rest = split_banks(r['lead'])
        part_ab, part_rest = split_banks(r['participants'])
        for ab in lead_ab + part_ab:
            if ab not in bank_id:
                # банка нет в справочнике: он будет добавлен при загрузке (аббревиатура + полное название)
                did = tb_banks.new_id(ab, _dep_ids)
                _dep_ids.add(did)
                bank_id[ab] = did
                new_banks.append({'id': did, 'name': ab, 'full_name': tb_banks.FULL.get(ab, '')})
        for x in lead_rest + part_rest:
            warns.append('Строка %d: «%s» не распознан как ТБ, остался только текстом' % (r['row'], x))
        lead_id = bank_id.get(lead_ab[0]) if lead_ab else ''
        dep_ids = [bank_id[a] for a in ([lead_ab[0]] if lead_ab else []) + part_ab if a in bank_id]
        audit_type = 'АП' if _norm(r['activity']) in ('ап', 'аудиторская проверка') else ('Прочее' if r['activity'] else '')
        # п.12: вид задачи — из «Типа активности» для новой; у существующей вид не меняется (расхождение — конфликт)
        fkind, fsub = activity_kind(r['activity'])
        kind = ((task.get('task_kind') or 'audit') if task else (fkind or 'audit'))
        if kind == 'other':
            want = {'task_type': _direction(r['direction']), 'pocket': _pocket(r['pocket']),
                    'curator': _resp(r['responsible'])}
        else:
            want = {'task_type': _direction(r['direction']), 'pocket': _pocket(r['pocket']),
                    'curator': _resp(r['responsible']), 'lead_department': lead_id or '', 'audit_type': audit_type}
        mp = {'map_no': r['no'][:20], 'map_key': key, 'map_activity': r['activity'][:200],
              'map_status': r['status'][:100], 'map_lead_tb': r['lead'][:200],
              'map_participants': r['participants'][:500], 'map_plan_end': r['plan_end'][:50],
              'map_scores_json': json.dumps(r['scores'], ensure_ascii=False) if r['scores'] else ''}
        other_load = None
        if kind == 'other':
            ms = other_map_status(r['status'])
            if ms:
                mp['map_status'] = ms
            elif task:
                mp.pop('map_status')        # пустой статус в файле не стирает статус задачи
            else:
                mp['map_status'] = 'План'
            gen, own, lw = other_loads_from_scores(r['scores'], bank_id, set(dep_ids), r['row'])
            warns.extend(lw)
            if gen is not None:
                other_load = {'load_coef': gen,
                              'bank_loads_json': json.dumps(own, ensure_ascii=False, sort_keys=True) if own else ''}
        probe = dict(task or {}, **mp)
        stage = current_stage_key(probe) if kind != 'other' else None
        stage_conflict = None
        if stage:
            raw_end = mp.get('map_plan_end')
            mp['stage_%s_end' % stage] = parse_day(raw_end) or guess_day(raw_end, past=map_closed(probe))
            if task is not None and mp['stage_%s_end' % stage]:
                # Дата файла не должна ломать этапы карточки: при противоречии остаётся дата трекера,
                # строка показывается в предпросмотре как расхождение (иначе вся загрузка падает с 400).
                from db import _validate_task_stage_candidate, TASK_STAGE_LABELS
                ok, err = _validate_task_stage_candidate(dict(task, **mp))
                if not ok:
                    mp.pop('stage_%s_end' % stage)
                    mp.pop('map_plan_end', None)
                    cur = map_end(task)
                    st0 = _ru_date(task.get('stage_%s_start' % stage))
                    why = ('раньше начала этапа %s' % st0) if st0 and 'раньше начала более' in (err or '') else err
                    stage_conflict = {'field': 'Окончание этапа «%s»' % TASK_STAGE_LABELS.get(stage, stage),
                                      'tracker': _ru_date(cur) or '—', 'file': '%s — %s' % (raw_end, why)}
        it = {'row': r['row'], 'name': r['name'], 'map': mp, 'kind': kind,
              'subkind': fsub if kind == 'other' and fkind == 'other' else ''}
        if task is None:
            if kind == 'other':
                fields = dict(want, status=other_tracker_status(mp['map_status']), other_subkind=it['subkind'] or 'other',
                              load_coef=(other_load or {}).get('load_coef', 0.0),
                              bank_loads_json=(other_load or {}).get('bank_loads_json', ''))
            else:
                fields = dict(want, status=_status(r['status']))
            it.update(action='create', fields=fields, add_deps=sorted(set(dep_ids)))
        else:
            used.add(task['id'])
            fill, conflicts = {}, ([stage_conflict] if stage_conflict else [])
            for f, v in want.items():
                cur = str(task.get(f) or '').strip()
                if not v:
                    continue
                if not cur or (f == 'curator' and cur == 'нет'):
                    fill[f] = v
                elif f == 'curator' and _responsibles.same(cur, v):
                    continue        # п.4: тот же набор ответственных («/» и «,», порядок не важны)
                elif cur != v:
                    conflicts.append({'field': f, 'tracker': cur, 'file': v})
            if fkind and fkind != kind:
                conflicts.append({'field': 'task_kind', 'tracker': KIND_LABEL.get(kind, kind),
                                  'file': KIND_LABEL.get(fkind, fkind)})
            if kind == 'other':
                if it['subkind'] and not str(task.get('other_subkind') or '').strip():
                    fill['other_subkind'] = it['subkind']
                if other_load:
                    cur_lc = _num(task.get('load_coef'))
                    if cur_lc is None or abs(cur_lc - other_load['load_coef']) >= 0.005:
                        fill['load_coef'] = other_load['load_coef']
                    if str(task.get('bank_loads_json') or '') != other_load['bank_loads_json']:
                        fill['bank_loads_json'] = other_load['bank_loads_json']
            have = tdeps.get(task['id'], set())
            add = sorted(set(dep_ids) - have)
            map_changed = any(str(task.get(k) or '') != str(v) for k, v in mp.items())
            it.update(action='update' if (fill or add or map_changed) else 'same', task_id=task['id'],
                      match=how, fields=fill, add_deps=add, conflicts=conflicts)
        items.append(it)
    summary = {k: sum(1 for i in items if i['action'] == k) for k in ('create', 'update', 'same')}
    summary['conflicts'] = sum(len(i.get('conflicts') or []) for i in items)
    summary['rows'] = len(rows)
    summary['new_banks'] = len(new_banks)
    return {'items': items, 'warnings': warns, 'summary': summary, 'new_banks': new_banks}


def _ru_date(iso):
    try:
        return datetime.strptime(str(iso)[:10], '%Y-%m-%d').strftime('%d.%m.%Y')
    except (TypeError, ValueError):
        return ''


def apply_plan(db, plan, now=None):
    """Выполняет план в одной транзакции. Возвращает {created: [ids], updated: [ids]}."""
    from db import _validate_task_stage_candidate
    now = now or datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    created, updated = [], []
    with db.transaction() as tx:
        for b in plan.get('new_banks') or []:
            tb_banks.insert_bank(tx, b['id'], b['name'])
        for it in plan['items']:
            mp = dict(it['map'], map_synced_at=now)
            other = it.get('kind') == 'other'
            if it['action'] == 'create':
                tid = 'map_' + secrets.token_hex(5)
                f = it['fields']
                cols = ['id', 'name', 'icon', 'status', 'task_type', 'pocket', 'curator', 'task_kind',
                        'lead_department', 'audit_type', 'created_at'] + list(mp)
                if other:
                    # п.12: «Прочее» без руководителя и этапов; родитель у «Доп. задачи в проверке» выбирается вручную
                    vals = [tid, it['name'], '📋', f['status'], f['task_type'], f['pocket'], f['curator'], 'other',
                            '', _SUBKIND_AUDIT_TYPE.get(f['other_subkind'], 'Прочее'), now] + list(mp.values())
                    cols += ['other_subkind', 'load_coef', 'bank_loads_json']
                    vals += [f['other_subkind'], f['load_coef'], f['bank_loads_json']]
                else:
                    vals = [tid, it['name'], '📋', f['status'], f['task_type'], f['pocket'], f['curator'], 'audit',
                            f['lead_department'], f['audit_type'], now] + list(mp.values())
                ok, err = _validate_task_stage_candidate(dict(zip(cols, vals)))
                if not ok:
                    raise ValueError('Строка %s «%s»: %s' % (it['row'], it['name'], err))
                tx.exec('INSERT INTO tasks (%s) VALUES (%s)' % (','.join(cols), ','.join('?' * len(cols))), vals)
                created.append(tid)
            elif it['action'] == 'update':
                tid = it['task_id']
                sets = dict(it['fields'], **mp)
                if mp.get('map_status'):  # v1.17: статус трекера следует за «Статусом АП»
                    sets['status'] = other_tracker_status(mp['map_status']) if other else _status(mp['map_status'])
                if other and sets.get('other_subkind'):
                    sets['audit_type'] = _SUBKIND_AUDIT_TYPE.get(sets['other_subkind'], 'Прочее')
                existing = tx.exec('SELECT * FROM tasks WHERE id=?', (tid,)).fetchone()
                candidate = dict(existing) if existing else {}
                candidate.update(sets)
                # проверяем этапы, только если строка их меняет: старые данные карточки не блокируют загрузку
                ok, err = (_validate_task_stage_candidate(candidate) if any(k.startswith('stage_') for k in sets)
                           else (True, None))
                if not ok:
                    raise ValueError('Строка %s «%s»: %s' % (it['row'], it['name'], err))
                tx.exec('UPDATE tasks SET %s WHERE id=?' % ', '.join('%s=?' % k for k in sets),
                        list(sets.values()) + [tid])
                if other and ('load_coef' in sets or 'bank_loads_json' in sets) and tx.exec(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='gantt_task_load_overrides'").fetchone():
                    # нагрузка «Прочее» — одна на все периоды: ручные недельные правки снимаются, как при правке в карте
                    tx.exec('DELETE FROM gantt_task_load_overrides WHERE task_id=?', (tid,))
                updated.append(tid)
            else:
                continue
            for d in it['add_deps']:
                tx.exec('INSERT OR IGNORE INTO task_departments (task_id, department_id, share) VALUES (?,?,100)',
                        (tid, d))
    remember_statuses(db, [(it.get('map') or {}).get('map_status') for it in plan['items']
                           if it.get('kind', 'audit') != 'other'])
    return {'created': created, 'updated': updated, 'new_banks': [b['name'] for b in plan.get('new_banks') or []]}


# ---------------- v1.17: баллы участников и связь с «Таблицей текущих проектов» ----------------
# «Статус АП» -> статус трекера (одна колонка «Статус АП» в карте; статус трекера нужен календарю, статистике и т.п.)
def other_status(task):
    """Legacy other status; explicit valid map_status wins except terminal tracker states."""
    st = task.get('status') or ''
    if st in ('done', 'archived'):
        return 'Завершено'
    if st == 'cancelled':
        return 'Отмена'
    ms = canon_status(task.get('map_status'))
    if ms in OTHER_STATUSES:
        return ms
    return 'План' if st in ('planning', 'approved') else 'В работе'


def other_tracker_status(ms):
    return 'planning' if ms == 'План' else tracker_status(ms)


def other_period_index(task, today=None):
    periods = _other_periods(task)
    day = _day(today)
    current = [i for i, p in enumerate(periods) if p['start'] <= day <= (p.get('end') or p['start'])]
    if current:
        return current[0]
    future = [i for i, p in enumerate(periods) if p['start'] > day]
    return min(future, key=lambda i: periods[i]['start']) if future else (max(range(len(periods)), key=lambda i: periods[i]['start']) if periods else None)


def other_date_edit(task, end, today=None):
    d = parse_day(end)
    if not d:
        raise ValueError('Некорректная дата окончания периода')
    periods = [dict(p) for p in _other_periods(task)]
    index = other_period_index(task, today)
    if index is None:
        start = parse_day(task.get('start_date')) or _day(today)
        periods = [{'start': start, 'end': d}]
        index = 0
    else:
        periods[index]['end'] = d
    if d < periods[index]['start']:
        raise ValueError('Конец периода раньше начала')
    ordered = sorted(periods, key=lambda p: p['start'])
    if any(b['start'] <= (a.get('end') or a['start']) for a, b in zip(ordered, ordered[1:])):
        raise ValueError('Периоды задачи пересекаются')
    return {'periods_json': json.dumps(ordered, ensure_ascii=False), 'map_plan_end': d}


def tracker_status(map_status):
    return _status(map_status)


# Проверка с таким «Статусом АП» попадает в «Таблицу текущих проектов» (раздел «Рейтинг и загрузка ТБ»).
IN_RATING = ('реализация', 'завершено')
# v1.24: для этих статусов нужны баллы банкам и поля строки проектов; переход НЕ блокируется — администраторам
# уходит уведомление (notify_eval_if_missing), оценка — в «Рейтинг и загрузка ТБ»
NEEDS_POINTS = IN_RATING
# столбцы таблицы проектов, которые трекер заполняет сам (ключи — нормализованные заголовки)
PROJECT_AUTO = ('№', 'название проекта', 'направление', 'карман', 'номер', 'дата обновления')
PROJECT_REQUIRED = ('квартал', '№ и дата исх.', 'вид проекта', 'инициатива ува по тб?')
PROJECT_DEFAULT = ('№ и дата исх.', 'Квартал', 'Вид проекта', 'Инициатива УВА по ТБ?', 'Результаты',
                   'Руководство', 'Технологичность', 'Срочность, объемы', 'Комментарий')
PROJECT_NUMERIC = ('результаты', 'руководство', 'технологичность', 'срочность, объемы')
MAX_POINTS = 1000


def in_rating(map_status):
    return _norm(map_status) in IN_RATING


def points_of(js):
    """map_points_json -> {банк: число}; 0 — допустимое значение (банку выставлено 0 баллов)."""
    try:
        d = json.loads(js) if js else {}
    except (ValueError, TypeError):
        return {}
    out = {}
    for b, x in (d.items() if isinstance(d, dict) else ()):
        if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x:
            out[str(b)] = float(x)
    return out


def project_of(js):
    try:
        d = json.loads(js) if js else {}
    except (ValueError, TypeError):
        return {}
    return {str(k): normalize_project_value(str(k), v) for k, v in d.items()} if isinstance(d, dict) else {}


def task_banks(db, task_id, row=None):
    """Банки проверки в порядке справочника: руководитель + участники (task_departments);
    если в трекере банков нет — из «Отв. ТБ» и «Участники» файла карты."""
    row = row or db.query_one('SELECT lead_department, map_lead_tb, map_participants FROM tasks WHERE id=?', (task_id,)) or {}
    deps = {d['id']: tb_banks.dep_abbr(d) for d in db.query('SELECT * FROM departments')}
    ids = [r['department_id'] for r in db.query('SELECT department_id FROM task_departments WHERE task_id=?', (task_id,))]
    if row.get('lead_department'):
        ids.append(row['lead_department'])
    got = {deps.get(i) or '' for i in ids} - {''}
    if not got:
        for f in ('map_lead_tb', 'map_participants'):
            got |= set(split_banks(row.get(f) or '')[0])
    order = list(tb_banks.ABBRS)
    return sorted(got, key=lambda b: (order.index(b) if b in order else len(order), b))


def project_fields(db):
    """Поля строки «Таблицы текущих проектов», которые вводятся вручную при переходе в «Реализацию»:
    [{'name', 'required', 'numeric', 'options'}]. Набор — по столбцам таблицы проектов рейтинга
    (без автоматических и столбцов банков); если таблицы ещё нет — PROJECT_DEFAULT."""
    try:
        cols = [r['name'] for r in db.query('SELECT name FROM rating_project_columns ORDER BY pos')]
    except Exception:
        cols = []
    banks = {_norm(b) for b in tb_banks.ABBRS}
    names = [c for c in cols if _norm(c) not in PROJECT_AUTO and _norm(c) not in banks] or list(PROJECT_DEFAULT)
    opts = project_choices(db)
    return [{'name': n, 'required': _norm(n) in PROJECT_REQUIRED, 'numeric': _norm(n) in PROJECT_NUMERIC,
             'options': opts.get(project_field(n)) or []} for n in names]


def _filled(v):
    return v is not None and not (isinstance(v, str) and not v.strip())


def missing_for_rating(db, task_id, points, project, row=None):
    """Чего не хватает, чтобы проверка попала в таблицу проектов: {'banks': [...], 'fields': [...]}."""
    banks = task_banks(db, task_id, row)
    mb = [b for b in banks if b not in points]
    if not banks:
        mb = ['—']  # у проверки нет ни одного банка
    proj = {_norm(k): v for k, v in (project or {}).items()}
    mf = [f['name'] for f in project_fields(db) if f['required'] and not _filled(proj.get(_norm(f['name'])))]
    return {'banks': mb, 'fields': mf}


def rating_rows(db):
    """Строки для «Таблицы текущих проектов» по карте: {task_id: {'name', 'eligible', 'values': {заголовок: значение}}}.
    eligible — карта и трекер подтверждают полное завершение (не конец планового этапа); баллы выставлены всем банкам проверки, обязательные поля заполнены."""
    out = {}
    for r in db.query("SELECT id, name, status, task_type, pocket, lead_department, map_lead_tb, map_participants, map_status, "
                      "map_points_json, map_project_json FROM tasks WHERE COALESCE(task_kind,'audit')<>'other'"):
        if _norm(r['map_status']) not in STATUS_DONE or r['status'] != 'done':
            out[r['id']] = {'name': r['name'], 'eligible': False, 'values': {},
                            'eval': _norm(r['map_status']) == _norm(STATUS_EVAL)}
            continue
        pts, proj = points_of(r['map_points_json']), project_of(r['map_project_json'])
        miss = missing_for_rating(db, r['id'], pts, proj, r)
        vals = {'Название проекта': r['name'] or '',
                'Направление': _dirs.short(r['task_type']) or None,
                'Карман': r['pocket'] or None}
        for k, v in proj.items():
            vals[k] = v if _filled(v) else None
        vals = {k: normalize_project_value(k, v) for k, v in vals.items()}
        for b in tb_banks.ABBRS:
            vals[b] = pts.get(b)
        out[r['id']] = {'name': r['name'], 'eligible': not miss['banks'] and not miss['fields'], 'values': vals,
                        'missing': miss}
    return out


# ---------------- текущая недельная нагрузка карты ----------------
OVR_DDL = ('CREATE TABLE IF NOT EXISTS gantt_task_load_overrides (task_id TEXT NOT NULL, bank_id TEXT NOT NULL, '
           "week TEXT NOT NULL, value REAL NOT NULL, updated_by TEXT DEFAULT '', updated_at TEXT DEFAULT '', "
           'PRIMARY KEY (task_id, bank_id, week))')


def _monday(d):
    return d - timedelta(days=d.weekday())


def _iso(d):
    return d.isoformat()


def _pdate(s):
    try:
        return datetime.strptime(str(s or '')[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def load_value(value):
    """Absolute-нагрузка; None/пустая строка сбрасывают ручную правку."""
    import math
    if value is None or isinstance(value, str) and not value.strip():
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError('нужно конечное неотрицательное число')
    try:
        number = float(value.replace(',', '.') if isinstance(value, str) else value)
    except (ValueError, OverflowError):
        raise ValueError('нужно конечное неотрицательное число') from None
    if not math.isfinite(number) or not 0 <= number <= 100:
        raise ValueError('значение от 0 до 100, только конечное число')
    return round(number, 2)


def lead_coef(task, bank_id):
    if not bank_id or (task.get('lead_department') or '') != bank_id:
        return 1.0
    return {'розничная': 2.0, 'корпоративная': 1.5}.get(_dirs.lead_dir(task.get('task_type')), 1.0)


def _stage_at(stages, day):
    # v1.25: при пересечении день считает крайний (последний начавшийся) этап; этап 0 дней (end < start) не активен
    return next((st for st in reversed(stages) if st['start'] and
                 st['start'] <= day <= (st['end'] or st['start'])), None)


def _other_periods(t):
    try:
        periods = json.loads(t.get('periods_json') or '[]')
    except (TypeError, ValueError):
        periods = []
    return [p for p in periods if isinstance(p, dict) and _pdate(p.get('start'))] if isinstance(periods, list) else []


def _other_active(t, mon, end=None):
    # Shared overlap rule for weekly loads and daily/weekly employee heatmap.
    end = end or _iso(_pdate(mon) + timedelta(days=6))
    periods = _other_periods(t)
    if periods:
        return any(p['start'] <= end and (p.get('end') or p['start']) >= mon for p in periods)
    finish = map_end(t, mon)
    return bool(finish) and not (t.get('start_date') and end < t['start_date'] or mon > finish)


def _week_stage_at(stages, mon):
    """Virtual map stages cover the current WEEK without persisting a fabricated start."""
    return next((st for st in reversed(stages) if st['start'] and
                 (st.get('week_start') or st['start']) <= mon <= (st['end'] or st['start'])), None)


def _week_weight(t, stages, mon, zero):
    if zero and mon >= zero:
        return 0.0
    if (t.get('task_kind') or 'audit') == 'other':
        return max(0.0, _num(t.get('load_coef')) or 0.0) if _other_active(t, mon) else 0.0
    st = _week_stage_at(stages, mon)
    return float(st['weight'] if st['weight'] is not None else 1.0) if st else 0.0


def _edit_until(t, stages, today):
    if (t.get('task_kind') or 'audit') != 'other':
        st = _stage_at(stages, today)
        return (st['end'] or st['start']) if st else ''
    return map_end(t, today) if other_status(t) == 'В работе' and _other_active(t, _iso(_monday(_pdate(today)))) else ''


def _ctx(db):
    deps = [dict(d) for d in db.query('SELECT * FROM departments')]
    valid = {d['id'] for d in deps}
    rel = {}
    try:
        rows = db.query('SELECT task_id, department_id, share FROM task_departments')
    except Exception:   # v1.26: старая схема без share — доля 100%
        rows = db.query('SELECT task_id, department_id, 100 AS share FROM task_departments')
    for r in rows:
        if r['department_id'] in valid:
            share = 100.0 if r['share'] is None else float(r['share'])
            rel.setdefault(r['task_id'], {})[r['department_id']] = share / 100.0
    fallback = {}
    for r in db.query('SELECT a.task_id, e.department_id FROM task_assignees a '
                      'JOIN employees e ON e.id = a.employee_id'):
        if r['department_id'] in valid:
            fallback.setdefault(r['task_id'], {})[r['department_id']] = 1.0
    for tid, banks in fallback.items():
        rel.setdefault(tid, banks)
    return deps, rel


def live_load(db, today=None):
    """Срез недели по единому расчёту (task_week_load); load — absolute, man — ручная правка из общей таблицы."""
    td = _pdate(today) or samara_today()
    today_s, mon = _iso(td), _iso(_monday(td))
    ctx = load_ctx(db)
    deps = ctx['deps']
    tasks = {}
    totals = {d['id']: {'lead': 0.0, 'part': 0.0, 'total': 0.0, 'n_lead': 0, 'n_all': 0} for d in deps}
    for task in db.query('SELECT * FROM tasks'):
        t = dict(task)
        x = task_week_load(t, ctx, mon, today_s)
        until = '' if x['blocked'] else _edit_until(t, x['stages'], today_s)
        row = {'until': until, 'w': round(x['w'], 3), 'zero': x['blocked'], 'overdue': map_overdue(t, today_s),
               'stage': (x['stage'] or {}).get('label', ''), 'banks': {}}
        for bank, v in x['banks'].items():
            row['banks'][bank] = {'v': round(v['coef'], 2), 'load': round(v['load'], 2), 'man': v['man'],
                                  'lead': v['lead'], 'can_edit': bool(until)}
            if v['load'] > 0 and bank in totals:
                tot = totals[bank]
                tot['total'] += v['load']
                tot['n_all'] += 1
                tot['lead' if v['lead'] else 'part'] += v['load']
                tot['n_lead'] += int(v['lead'])
        tasks[t['id']] = row
    for total in totals.values():
        for key in ('lead', 'part', 'total'):
            total[key] = round(total[key], 2)
    return {'today': today_s, 'week': mon, 'tasks': tasks, 'totals': totals,
            'banks': [{'id': d['id'], 'abbr': tb_banks.dep_abbr(d),
                       'name': d.get('full_name') or d.get('name') or d['id']} for d in deps]}


def canonical_scores(scores):
    """Normalize a complete score map; zero/blank means no participation."""
    if not isinstance(scores, dict):
        raise ValueError('Некорректный формат загрузки ТБ')
    out, seen = {}, set()
    for key, value in scores.items():
        bank = str(key).strip().upper()
        if bank not in tb_banks.ABBRS or bank in seen:
            raise ValueError('Неизвестный или повторный банк «%s»' % bank[:20])
        seen.add(bank)
        if value is None or isinstance(value, str) and not value.strip():
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise ValueError('%s: загрузка должна быть числом от 0 до 100' % bank)
        try:
            number = float(str(value).replace(',', '.').replace(' ', '').replace('\xa0', ''))
        except (ValueError, OverflowError):
            raise ValueError('%s: загрузка должна быть числом от 0 до 100' % bank)
        if not math.isfinite(number) or not 0 <= number <= 100:
            raise ValueError('%s: загрузка должна быть числом от 0 до 100' % bank)
        number = round(number, 4)
        if number:
            out[bank] = number
    return {bank: out[bank] for bank in tb_banks.ABBRS if bank in out}


def map_closed(task):
    return task.get('status') in ('done', 'cancelled') or tracker_status(task.get('map_status')) in ('done', 'cancelled')


def map_task_public(row, changed=False):
    return {'success': True, 'changed': bool(changed), 'id': row['id'], 'status': row['status'] or '',
            'map_status': row['map_status'] or '', 'map_scores_json': row['map_scores_json'] or '',
            'map_points_json': row['map_points_json'] or '', 'map_project_json': row['map_project_json'] or '',
            'in_rating': in_rating(row['map_status'])}


# ---------------- v1.24: «Статус АП» из этапов плана (бэклог п.3) ----------------
def _day(today=None):
    if isinstance(today, str) and today.strip():
        return today.strip()[:10]
    if isinstance(today, date):
        return today.isoformat()[:10]
    return samara_today().isoformat()


def plan_status(task, today=None):
    """«Статус АП» по плану на день today (Europe/Samara): (статус, ключ этапа) или (None, None), если в плане нет
    ни одной даты этапа (полноценного плана нет — статус остаётся из файла карты или ручным).
    Текущий этап — последний заполненный, который уже начался: конец этапа = начало следующего − 1 день, промежутков
    нет; до начала первого этапа — «План»; после конца последнего статус остаётся его статусом (вперёд плана не идёт)."""
    if (task or {}).get('task_kind') == 'other':
        return None, None
    from db import TASK_STAGE_ORDER
    day, cur, any_ = _day(today), None, False
    for k in TASK_STAGE_ORDER:
        s = str((task or {}).get('stage_%s_start' % k) or '').strip()[:10]
        if not s:
            continue
        any_ = True
        if s <= day:
            cur = k
    if not any_:
        return None, None
    if cur is None:
        return PLAN_BEFORE, None
    return STAGE_STATUS.get(cur, PLAN_BEFORE), cur


def plan_info(task, today=None):
    """Для карты: {'status', 'stage', 'stage_label'} или None (у проверки нет дат этапов)."""
    st, key = plan_status(task, today)
    if not st:
        return None
    from db import TASK_STAGE_LABELS
    return {'status': st, 'stage': key or '', 'stage_label': TASK_STAGE_LABELS.get(key, key) if key else ''}


def _manual_cancel(task):
    return (task.get('status') or '') == 'cancelled' or _norm(task.get('map_status')) in STATUS_CANCEL


def notify_eval_if_missing(db, task_id, actor=None):
    """Проверка перешла в «Оценка ТБ» (v1.25; раньше — «Завершено»): если баллов банкам или обязательных полей строки проектов не хватает,
    администраторам (admin, superadmin; кроме автора правки) — уведомление оценить её в «Рейтинг и загрузка ТБ».
    Переход не блокируется. -> число отправленных уведомлений."""
    r = db.query_one('SELECT id, name, lead_department, map_lead_tb, map_participants, map_points_json, '
                     'map_project_json FROM tasks WHERE id=?', (task_id,))
    if not r:
        return 0
    miss = missing_for_rating(db, task_id, points_of(r['map_points_json']), project_of(r['map_project_json']), r)
    if not miss['banks'] and not miss['fields']:
        return 0
    actor = actor or {}
    ex = str(actor.get('id') or '')
    ids = [u['id'] for u in db.query("SELECT id FROM users WHERE role IN ('admin', 'superadmin') AND COALESCE(is_active, 1)=1")
           if str(u['id']) != ex]
    msg = 'Проверка «%s» перешла в «%s» — оцените её: проставьте баллы ТБ' % (str(r['name'] or '').strip()[:200], STATUS_EVAL)
    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    for uid in ids:
        db.exec('INSERT INTO notifications (ts, to_user_id, from_user_id, from_username, kind, task_id, message, status) '
                'VALUES (?,?,?,?,?,?,?,?)', (ts, uid, actor.get('id'), actor.get('username') or 'Трекер', EVAL_KIND,
                                             task_id, msg[:500], 'new'))
    return len(ids)


def sync_plan_statuses(db, today=None, notify=True):
    """«Статус АП» проверок с датами этапов = статус этапа плана на сегодня (крайний начавшийся этап). Вызывается при
    чтении данных (/api/tracker/state): статус меняется и со сменой дня, и после правки плана. Не трогает проверки без
    дат этапов, отменённые (вручную в карте или в трекере) и «Завершено» — v1.25: «Завершено» ставит только согласование
    оценок суперадмином, после него правка этапов статус не меняет. План статус «Завершено» не даёт: последний этап —
    «Оценка ТБ», статус трекера остаётся «в работе». Обновление условное (WHERE по прежним значениям), поэтому
    параллельные запросы не дублируют уведомления. -> [{'id', 'from', 'to', 'stage'}]"""
    from db import TASK_STAGE_COLS
    cols = {r['name'] for r in db.query('PRAGMA table_info(tasks)')}
    stc = [c for c in TASK_STAGE_COLS if c in cols]
    if not stc or 'map_status' not in cols:
        return []
    day = _day(today)
    q = 'SELECT id, name, status, map_status, deadline, completed_at, %s FROM tasks WHERE %s' % (
        ', '.join('"%s"' % c for c in stc), ' OR '.join("COALESCE(\"%s\", '')<>''" % c for c in stc))
    q = q.replace('FROM tasks WHERE ', "FROM tasks WHERE COALESCE(task_kind, 'audit')<>'other' AND (") + ')'
    out = []
    for t in db.query(q):
        if _manual_cancel(t) or (t['status'] or '') == 'done' or _norm(t['map_status']) in STATUS_DONE:
            continue
        st, key = plan_status(t, day)
        if not st:
            continue
        ms = t['map_status'] or ''
        if ms == st:
            continue
        with db.transaction() as tx:
            n = tx.exec("UPDATE tasks SET map_status=? WHERE id=? AND COALESCE(map_status, '')=? "
                        "AND COALESCE(status, '') NOT IN ('done', 'cancelled')", (st, t['id'], ms)).rowcount
        if not n:
            continue  # статус уже обновил параллельный запрос
        out.append({'id': t['id'], 'from': ms, 'to': st, 'stage': key or ''})
        if notify and _norm(st) == _norm(STATUS_EVAL) and _norm(ms) != _norm(STATUS_EVAL):
            try:
                notify_eval_if_missing(db, t['id'])
            except Exception as e:
                print('[map] уведомление об оценке %s: %s: %s' % (t['id'], type(e).__name__, e))
    if out:
        print('[map] «Статус АП» по плану: ' + ', '.join('%s %s→%s' % (x['id'], x['from'] or '—', x['to']) for x in out[:20]))
    return out


# ---------------- v1.25: ручная смена статуса правит план, дата окончания этапа, продления ----------------
EXT_DDL = ("CREATE TABLE IF NOT EXISTS task_extensions (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, "
           "extended_at TEXT NOT NULL, days_added INTEGER NOT NULL, initial_start_date TEXT DEFAULT '', "
           "initial_deadline TEXT DEFAULT '', prev_deadline TEXT DEFAULT '', new_deadline TEXT DEFAULT '', "
           "initial_stages_json TEXT DEFAULT '', prev_stages_json TEXT DEFAULT '', new_stages_json TEXT DEFAULT '', "
           "comment TEXT DEFAULT '', created_by TEXT DEFAULT '')")


def _shift_iso(s, n):
    d = _pdate(s)
    return (d + timedelta(days=n)).isoformat() if d else (s or '')


def _starts(task):
    from db import TASK_STAGE_ORDER
    return {k: str((task or {}).get('stage_%s_start' % k) or '').strip()[:10] for k in TASK_STAGE_ORDER}


def has_plan(task):
    return any(_starts(task).values())


def stage_keys_of(status):
    """Этапы плана статуса в порядке плана: «Проверка» -> [проверка_нжя, проверка_соглЦА]."""
    from db import TASK_STAGE_ORDER
    k = _norm(canon_status(status))
    return [x for x in TASK_STAGE_ORDER if _norm(STAGE_STATUS.get(x)) == k]


def parse_day(v):
    """Дата из карты: ГГГГ-ММ-ДД или ДД.ММ.ГГГГ -> ГГГГ-ММ-ДД; иначе '' («30 ноя», «tbt» — без года, не дата)."""
    s = str(v or '').strip()
    d = _pdate(s) if re.fullmatch(r'\d{4}-\d{2}-\d{2}', s[:10]) else None
    m = re.fullmatch(r'(\d{1,2})\.(\d{1,2})\.(\d{4})', s)
    if m:
        try:
            d = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            d = None
    return d.isoformat() if d else ''


def current_stage_key(task, today=None):
    """Реальный текущий этап; без starts — однозначный этап ручного статуса."""
    if (task.get('task_kind') or 'audit') == 'other':
        return None
    status, key = plan_status(task, today)
    if status:
        return key
    return {'Подготовка': 'подготовка', 'Проверка': 'проверка_нжя',
            'Реализация': 'реализация_возражения', STATUS_EVAL: 'оценка_тб'}.get(canon_status(task.get('map_status')))


def plan_end_of(task, today=None):
    from db import _compute_task_stages
    status, key = plan_status(task, today)
    if not status:
        return ''
    if key is None:
        filled = [s for s in _starts(task).values() if s]
        return _shift_iso(filled[0], -1) if filled else ''
    return next(s['end'] for s in _compute_task_stages(task, today) if s['key'] == key)


def map_end(task, today=None):
    """Окончание текущего этапа общей модели; deadline-only не создаёт конец карты."""
    from db import _compute_task_stages
    if task.get('task_kind') == 'other':
        i = other_period_index(task, today)
        if i is not None:
            p = _other_periods(task)[i]
            return p.get('end') or p['start']
        return parse_day(task.get('map_plan_end')) or guess_day(task.get('map_plan_end'), today, past=map_closed(task))
    if has_plan(task):
        return plan_end_of(task, today)
    key = current_stage_key(task, today)
    if key:
        return next(s['end'] for s in _compute_task_stages(task, today) if s['key'] == key)
    raw = task.get('map_plan_end')
    return parse_day(raw) or guess_day(raw, today, past=map_closed(task))


def load_stages(t, today=None, start=None):
    """Этапы для расчёта нагрузки. В плане есть даты этапов — этапы плана (_compute_task_stages; этап 0 дней не
    активен, день стыка — по крайнему этапу). Дат нет — этап «вытягивается» из карты без записи в БД: один этап по
    «Статусу АП» (LOAD_COEF) с сегодняшнего дня (start — начало расчётного периода) до «Окончания этапа» карты.
    v1.26 (вариант 2): этап карты просрочен (окончание раньше сегодня) или даты окончания нет — нагрузки нет нигде;
    week_start — понедельник текущей недели: с него этап карты считается в недельной нагрузке (как на Ганте)."""
    from db import _compute_task_stages
    stages = _compute_task_stages(t, today)
    if any(st['start'] for st in stages) or (t.get('task_kind') or 'audit') == 'other' or map_closed(t):
        return stages
    ms = canon_status(t.get('map_status'))
    k = load_coef(ms)
    if ms in ('План', 'Завершено', 'Отмена'):
        return stages
    day = _day(today)
    end = map_end(t, day)
    if not end or end < day:
        return stages
    s = max(day, _day(start)) if start else day
    if s > end:
        return stages   # расчётный период начинается после «Окончания этапа» карты — этап уже закончится
    return [{'key': 'map', 'label': ms, 'weight': k, 'color': '', 'start': s, 'end': end, 'virtual': True,
             'week_start': _iso(_monday(_pdate(day))), 'map_end': end}]



# ---------------- v1.26: единая нагрузка карточки проверки (Гант = Карта = Рейтинг ТБ) ----------------
# Нагрузка принадлежит карточке проверки: этапы (даты начала этапов или этап из карты) × коэффициент банка
# (bank_coefs: баллы «Загрузки ТБ» из Excel, без них — участники × доля × коэффициент руководителя) + ручные правки
# в ОДНОЙ таблице gantt_task_load_overrides (проверка × банк × неделя). Карта правит текущий этап, Гант — любую неделю.
_MONTHS_RU = {'янв': 1, 'фев': 2, 'мар': 3, 'апр': 4, 'май': 5, 'мая': 5, 'июн': 6, 'июл': 7, 'авг': 8,
              'сен': 9, 'окт': 10, 'ноя': 11, 'дек': 12}


def guess_day(v, today=None, past=False):
    """«30 ноя», «30.11» (без года) -> ГГГГ-ММ-ДД: ближайшая к сегодня дата (±6 мес); past — последняя не позже сегодня."""
    s = _norm(v)
    m = re.fullmatch(r'(\d{1,2})[ .]+([а-я]{3,})\.?', s)
    if m:
        day, mon = int(m.group(1)), _MONTHS_RU.get(m.group(2)[:3])
    else:
        m = re.fullmatch(r'(\d{1,2})\.(\d{1,2})\.?', s)
        day, mon = (int(m.group(1)), int(m.group(2))) if m else (0, None)
    if not mon:
        return ''
    td = _pdate(_day(today))
    cands = []
    for y in (td.year - 1, td.year, td.year + 1):
        try:
            cands.append(date(y, mon, day))
        except ValueError:
            pass
    if not cands:
        return ''
    if past:
        prev = [c for c in cands if c <= td]
        if prev:
            return max(prev).isoformat()
    return min(cands, key=lambda c: abs((c - td).days)).isoformat()


DEADLINE_YEAR_FIX_KEY = 'migr.map_deadline_year_v1'


def fix_deadline_year(db, today=None):
    """Разовая правка данных: у задач карты дата без года («30 ноя») и срок той же даты, но на год позже
    (2027-11-30 вместо 2026-11-30) — год срока угадан иначе, чем «Дата план. заверш.» в карте. Срок приводится
    к году карты (guess_day). Не трогаем задачи с продлениями и исходным сроком. Старые значения сохраняются
    в настройке DEADLINE_YEAR_FIX_KEY (JSON {task_id: old}); повторно не выполняется."""
    if db.get_setting(DEADLINE_YEAR_FIX_KEY):
        return {}
    cols = {r['name'] for r in db.query('PRAGMA table_info(tasks)')}
    if not {'map_plan_end', 'deadline'} <= cols:
        return {}
    ext = set()
    try:
        ext = {r['task_id'] for r in db.query('SELECT DISTINCT task_id FROM task_extensions')}
    except Exception:
        pass
    fixed = {}
    for t in db.query("SELECT * FROM tasks WHERE COALESCE(map_plan_end, '') <> '' AND COALESCE(deadline, '') <> ''"):
        t = dict(t)
        raw = t.get('map_plan_end')
        if parse_day(raw) or t['id'] in ext:
            continue
        if str(t.get('initial_deadline') or '').strip() or str(t.get('extended_deadline') or '').strip():
            continue
        want = guess_day(raw, today, past=map_closed(t))
        dl = str(t.get('deadline') or '')[:10]
        if not want or dl == want or dl[4:] != want[4:]:
            continue
        if abs(int(dl[:4]) - int(want[:4])) != 1:
            continue
        fixed[t['id']] = dl
        db.exec('UPDATE tasks SET deadline=? WHERE id=?', (want, t['id']))
    db.set_setting(DEADLINE_YEAR_FIX_KEY, json.dumps({'fixed': fixed, 'at': _day(today)}, ensure_ascii=False))
    return fixed


def map_overdue(t, today=None):
    """Этап из карты просрочен: дат плана нет, проверка не закрыта, «Окончание этапа» прошло — нагрузки нет."""
    if has_plan(t) or map_closed(t) or (t.get('task_kind') or 'audit') == 'other' or not load_coef(t.get('map_status')):
        return False
    end = map_end(t, today)
    return bool(end) and end < _day(today)


def stage_overdue(t, today=None):
    """П.6: просрочка как в карте (kpOverdue): «Дата планируемого завершения» текущего этапа раньше сегодня,
    проверка не закрыта и не отменена. Исходный deadline (baseline) здесь не участвует."""
    if (t.get('task_kind') or 'audit') == 'other' or map_closed(t) or t.get('status') == 'archived' \
            or _norm(t.get('map_status')).startswith('отмен'):
        return False
    end = map_end(t, today)
    return bool(end) and end < _day(today)


def load_ctx(db):
    deps, rel = _ctx(db)
    abbr = {d['id']: tb_banks.dep_abbr(d) for d in deps}
    by_abbr = {}
    for d in deps:
        by_abbr.setdefault(str(abbr[d['id']]).strip().upper(), d['id'])
    ovr = {}
    if db.query_one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='gantt_task_load_overrides'"):
        for r in db.query('SELECT task_id, bank_id, week, value FROM gantt_task_load_overrides'):
            try:
                ovr.setdefault((r['task_id'], r['week']), {})[r['bank_id']] = float(r['value'])
            except (TypeError, ValueError):
                pass
    return {'deps': deps, 'rel': rel, 'abbr': abbr, 'by_abbr': by_abbr, 'ovr': ovr}


def bank_coefs(t, ctx):
    """Коэффициент банка в проверке: баллы «Загрузки ТБ» карточки (map_scores_json из Excel); без них — банки-участники
    × доля участия × коэффициент руководителя (розница ×2, корпоратив ×1.5; у задач «Другое» — только доля)."""
    out = {}
    if t.get('task_kind') == 'other':
        own = other_bank_loads(t)
        general = max(0.0, _num(t.get('load_coef')) or 0.0)
        return {b: own.get(b, general) for b in ctx['rel'].get(t['id'], {})}
    for ab, x in scores_of(t.get('map_scores_json')).items():
        key = str(ab).strip().upper()
        # банк не найден в справочнике departments — ключом остаётся сокращение из карты (как в Excel), нагрузка не теряется
        b = ctx['by_abbr'].get(key) or (ab if ab in ctx['abbr'] else str(ab).strip())
        if b and x > 0:
            out[b] = out.get(b, 0.0) + float(x)
    if out:
        return out
    other = (t.get('task_kind') or 'audit') == 'other'
    own = other_bank_loads(t) if other else {}
    lc = max(0.0, _num(t.get('load_coef')) or 0.0) if other else 0.0
    for b, share in ctx['rel'].get(t['id'], {}).items():
        if share and share > 0:
            if other:
                # п.6: неделя «Прочее» = load_coef × коэф.; своя нагрузка банка -> коэф. = своя / общая
                out[b] = share * ((own[b] / lc) if (b in own and lc > 0) else 1.0)
            else:
                out[b] = share * lead_coef(t, b)
    return out


def other_bank_loads(t):
    """п.6: {bank_id: нагрузка в неделю} — своя нагрузка банков задачи «Прочее» (bank_loads_json)."""
    v = t.get('bank_loads')
    if not isinstance(v, dict):
        try:
            v = json.loads(t.get('bank_loads_json') or '{}')
        except (TypeError, ValueError):
            v = {}
    out = {}
    for k, x in (v.items() if isinstance(v, dict) else []):
        n = _num(x)
        if n is not None and n >= 0:
            out[str(k)] = float(n)
    return out


def lead_bank(t, ctx):
    lid = t.get('lead_department') or ''
    if lid in ctx['abbr']:
        return lid
    ab, _rest = split_banks(t.get('map_lead_tb'))
    return ctx['by_abbr'].get(str(ab[0]).strip().upper(), '') if ab else ''


def task_week_load(t, ctx, mon, today=None):
    """Нагрузка проверки в неделю mon (понедельник) — то же, что недельный столбец Ганта.
    -> {'w', 'stage', 'stages', 'blocked', 'banks': {bank_id: {'load', 'coef', 'man', 'lead'}}}"""
    from plugins.gantt import _g_zero_from
    day = _day(today)
    cur_mon = _iso(_monday(_pdate(day)))
    stages = load_stages(t, day, start=mon if mon >= cur_mon else None)
    zero = _g_zero_from(t, day)
    blocked = bool(zero and mon >= zero) or map_overdue(t, day)
    w = _week_weight(t, stages, mon, zero)
    other = t.get('task_kind') == 'other'
    if other:
        blocked = map_closed(t) or other_status(t) != 'В работе' or not _other_active(t, mon)
        w = 0.0 if blocked else 1.0
    st = None if (t.get('task_kind') or 'audit') == 'other' else _week_stage_at(stages, mon)
    coefs = bank_coefs(t, ctx)
    ovs = {} if other else ctx['ovr'].get((t['id'], mon), {})
    # p59: проверка без направления нагрузки не даёт (в т.ч. ручные правки) — это задачи руководителя ЦА
    if (t.get('task_kind') or 'audit') != 'other' and not _dirs.has_load(t.get('task_type')):
        blocked = True
    lead = lead_bank(t, ctx)
    banks = {}
    for b in list(coefs) + [x for x in ovs if x not in coefs]:
        ov = ovs.get(b)
        c = coefs.get(b, 0.0)
        load = 0.0 if blocked else (ov if ov is not None else w * c)
        banks[b] = {'load': load, 'coef': c, 'man': (b in other_bank_loads(t) if other else ov is not None) and not blocked, 'lead': b == lead}
    return {'w': w, 'stage': st, 'stages': stages, 'blocked': blocked, 'banks': banks}


def _write_week_override(tx, task_id, bank_id, week, value, who, now):
    prev = tx.query_one('SELECT value FROM gantt_task_load_overrides WHERE task_id=? AND bank_id=? AND week=?',
                        (task_id, bank_id, week))
    if value is None:
        tx.exec('DELETE FROM gantt_task_load_overrides WHERE task_id=? AND bank_id=? AND week=?', (task_id, bank_id, week))
    else:
        tx.exec('INSERT OR REPLACE INTO gantt_task_load_overrides (task_id, bank_id, week, value, updated_by, updated_at) '
                'VALUES (?,?,?,?,?,?)', (task_id, bank_id, week, value, who, now))
    return {'bank': bank_id, 'week': week, 'from': prev['value'] if prev else None, 'to': value}


def _scope_ok(t, scope):
    if scope in ('', 'oam', None):
        return True
    tt = t.get('task_type') or ''
    if scope == 'розничная_без_пвр':
        pk = re.sub(r'\s+', '', str(t.get('pocket') or '').lower())
        return 'розничная' in _dirs.dirs_of(tt) and 'пвр' not in pk and 'pvr' not in pk
    return scope in _dirs.dirs_of(tt)


def set_bank_week_load(db, bank_id, weeks, value, scope='oam', who='', user_id=None, today=None):
    """v1.26: правка Ганта в режиме «Банки» больше не хранится отдельно (gantt_load_overrides) — итог банка за неделю
    раскладывается на его проверки пропорционально их текущей нагрузке (поровну, если она нулевая) и пишется в общую
    таблицу правок проверок. value=None — вернуть расчёт всем проверкам банка в эти недели."""
    if value is not None:
        value = round(float(value), 2)
        if not 0 <= value <= 1000:
            raise ValueError('bad value')
    day = _day(today)
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    log = []
    with db.transaction() as raw_tx:
        tx = _LoadTx(raw_tx)
        tx.exec(OVR_DDL)
        ctx = load_ctx(tx)
        tasks = [t for t in tx.query('SELECT * FROM tasks') if _scope_ok(t, scope)]
        for wk in weeks:
            rows = []
            for t in tasks:
                r = task_week_load(t, ctx, wk, day)
                x = r['banks'].get(bank_id)
                if r['blocked'] or x is None:
                    continue
                if r['w'] <= 0 and not x['man']:
                    continue   # проверка в эту неделю не идёт — правку банка к ней не привязываем
                rows.append((t, x, r['w'] * x['coef']))
            if value is None:
                for t, x, _calc in rows:
                    if x['man']:
                        log.append(dict(_write_week_override(tx, t['id'], bank_id, wk, None, who, now), task=t['id']))
                continue
            active = [z for z in rows if z[1]['load'] > 0] or [z for z in rows if z[1]['coef'] > 0]
            if not active:
                raise ValueError('На неделе %s у банка нет проверок — правку не к чему привязать' % wk)
            total = sum(z[1]['load'] for z in active)
            # Integer-cent allocation with deterministic residual preserves the bank total.
            import math
            cents = round(value * 100)
            exact = [cents * (x['load'] / total if total > 0 else 1.0 / len(active)) for t, x, calc in active]
            parts = [math.floor(v) for v in exact]
            order = sorted(range(len(active)), key=lambda i: (-(exact[i] - parts[i]), str(active[i][0]['id'])))
            for i in order[:cents - sum(parts)]:
                parts[i] += 1
            for (t, x, calc), part_cents in zip(active, parts):
                part = part_cents / 100
                store = None if abs(part - calc) < 1e-9 else part  # preserve cent allocation against fractional base loads
                log.append(dict(_write_week_override(tx, t['id'], bank_id, wk, store, who, now), task=t['id']))
            for t, x, _calc in rows:
                if (t, x, _calc) not in active and x['load'] > 0:
                    log.append(dict(_write_week_override(tx, t['id'], bank_id, wk, 0.0, who, now), task=t['id']))
        tx.exec('INSERT INTO audit_log (ts,user_id,username,kind,entity,entity_id,details) VALUES (?,?,?,?,?,?,?)',
                (now, user_id, who, 'load_override', 'bank', bank_id,
                 json.dumps({'items': log, 'source': 'gantt_bank', 'scope': scope, 'value': value}, ensure_ascii=False)))
    return log


def plan_shift(task, status, end=None, today=None):
    """Правка текущего этапа карты: explicit end, будущие starts/ends сдвигаются
    с сохранением длительностей. Deadline неизменен; starts не привязаны к нему.
    Без end статус меняет реальный план как раньше. Результат содержит starts,
    ends, changes и end_changes для целевого patch/предпросмотра.
    """
    from db import TASK_STAGE_ORDER as O, TASK_STAGE_LABELS, _validate_task_stages, _validate_task_stage_candidate, _compute_task_stages
    T = _day(today)
    ok, err = _validate_task_stage_candidate(task, T)
    if not ok:
        raise ValueError(err)
    ok, err = _validate_task_stages({}, {O[0]: end})
    if not ok:
        raise ValueError(err)
    old = _starts(task)
    old_ends = {s['key']: s['end'] for s in _compute_task_stages(task, T)}
    new = dict(old)
    dl = str(task.get('deadline') or '')[:10]
    if end is not None and str(end).strip():
        if not parse_day(end):
            raise ValueError('Некорректная дата окончания этапа')
        end = parse_day(end)
    elif end is None:
        end = None
    else:
        end = ''
    cur_st, cur = plan_status(task, T)
    if not cur_st:
        raise ValueError('В плане нет дат этапов')
    ci = O.index(cur) if cur else -1
    want = canon_status(status) or cur_st
    same = _norm(want) == _norm(cur_st)
    if _norm(want) == _norm(PLAN_BEFORE):
        if not same:
            raise ValueError('Вернуть проверку в «План» можно только в карточке, изменив даты этапов')
        j = -1
    else:
        keys = stage_keys_of(want)
        if not keys:
            raise ValueError('Статус «%s» выбрать нельзя: у него нет этапов плана' % want)
        idx = [O.index(k) for k in keys]
        if same:
            j = ci
        elif min(idx) > ci:
            j = min(idx)
            for i in range(ci + 1, j + 1):
                if new[O[i]] or i == j:
                    new[O[i]] = T
        else:
            filled = [i for i in idx if new[O[i]]]
            j = max(filled) if filled else max(idx)
            if not new[O[j]]:
                new[O[j]] = T
    ends = {k: task.get('stage_%s_end' % k) for k in O}
    # Материализуем окончания будущих этапов, в том числе legacy-last, до сдвига.
    for i, k in enumerate(O):
        if i > j and (old[k] or old_ends[k]):
            delta = (_pdate(new[k]) - _pdate(old[k])).days if old[k] else 0
            ends[k] = _shift_iso(old_ends[k], delta) if old_ends[k] else ''
        elif i < j and old[k] and new[k] != old[k]:
            ends[k] = _shift_iso(T, -1)
    if not same and ci >= 0 and j > ci:
        ends[O[ci]] = _shift_iso(T, -1)
    probe = dict(task, **{'stage_%s_start' % k: v for k, v in new.items()},
                 **{'stage_%s_end' % k: v for k, v in ends.items()})
    nxt = next((i for i in range(j + 1, len(O)) if new[O[i]]), None)
    cur_end = next((s['end'] for s in _compute_task_stages(probe, T) if j >= 0 and s['key'] == O[j]), '')
    clear = end is not None and not str(end).strip()
    if end is None:
        end = cur_end if same or (cur_end and cur_end >= T) else T
    if clear:
        end = ''
    if end and end != cur_end:
        if end < T:
            raise ValueError('Дата окончания этапа не может быть раньше сегодняшнего дня')
        if nxt is not None:
            delta = (_pdate(end) - _pdate(new[O[nxt]])).days + 1
            for i in range(j + 1, len(O)):
                k = O[i]
                if new[k]:
                    new[k] = _shift_iso(new[k], delta)
                if ends[k]:
                    ends[k] = _shift_iso(ends[k], delta)
    if j >= 0:
        ends[O[j]] = end or ''
    new_dl = dl  # исходный план задачи: карта его не меняет и не ограничивает этапы
    probe = dict(task, deadline=new_dl, **{'stage_%s_start' % k: v for k, v in new.items()},
                 **{'stage_%s_end' % k: v for k, v in ends.items()})
    ok, err = _validate_task_stage_candidate(probe, T)
    if not ok:
        raise ValueError(err)
    got = plan_status(probe, T)[0]
    if _norm(got) != _norm(want):
        raise ValueError('После изменения дат статус по плану — «%s», а не «%s»' % (got, want))
    changes = [{'key': k, 'label': TASK_STAGE_LABELS.get(k, k), 'old': old[k], 'new': new[k]} for k in O if old[k] != new[k]]
    actual_stages = _compute_task_stages(probe, T)
    actual_ends = {st['key']: st['end'] for st in actual_stages}
    previous_end = old_ends[O[j]] if j >= 0 else ''
    extension_days = (_pdate(end) - _pdate(previous_end)).days if end and previous_end and end > previous_end else 0
    extension = {'key': O[j], 'label': TASK_STAGE_LABELS.get(O[j], O[j]),
                 'old': previous_end, 'new': end, 'days': extension_days} if extension_days else None
    end_changes = [{'key': k, 'label': TASK_STAGE_LABELS.get(k, k), 'old': task.get('stage_%s_end' % k),
                    'new': ends[k]} for k in O if task.get('stage_%s_end' % k) != ends[k]]
    days = 0
    return {'status': want, 'stage': O[j] if j >= 0 else '', 'end': plan_end_of(probe, T), 'starts': new, 'old_starts': old,
            'ends': actual_ends, 'stages': actual_stages, 'old_ends': old_ends, 'end_changes': end_changes,
            'stage_extension': extension, 'stage_days': extension_days,
            'deadline': new_dl, 'old_deadline': dl, 'changes': changes, 'deadline_days': days}


def record_extension(tx, task, shift, reason, who, now=None):
    """Аудит продления этапа/срока в task_extensions. Для этапа дни и снимки
    относятся к end, prev/new_deadline неизменны; baseline tasks не трогаем."""
    cols = {r[1] for r in tx.exec('PRAGMA table_info(tasks)').fetchall()}
    stage_only = bool(shift.get('stage_extension'))
    st_old = {k: {'start': shift['old_starts'][k], 'end': shift['old_ends'][k]} for k in shift['old_starts']} if stage_only else {k: v for k, v in shift['old_starts'].items() if v}
    st_new = {k: {'start': shift['starts'][k], 'end': shift['ends'][k]} for k in shift['starts']} if stage_only else {k: v for k, v in shift['starts'].items() if v}
    ini_st = task.get('initial_start_date') or task.get('start_date') or ''
    ini_dl = task.get('initial_deadline') or shift['old_deadline'] or ''
    ini_js = task.get('initial_stages_json') or json.dumps(st_old, ensure_ascii=False)
    tx.exec('INSERT INTO task_extensions (task_id, extended_at, days_added, initial_start_date, initial_deadline, '
            'prev_deadline, new_deadline, initial_stages_json, prev_stages_json, new_stages_json, comment, created_by) '
            'VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
            (task['id'], now or datetime.now().strftime('%Y-%m-%d %H:%M:%S'), int(shift.get('stage_days') if stage_only else shift['deadline_days'] or 0), ini_st,
             ini_dl, shift['old_deadline'], shift['deadline'], ini_js, json.dumps(st_old, ensure_ascii=False),
             json.dumps(st_new, ensure_ascii=False), str(reason or '')[:500], str(who or '')[:200]))
    if not stage_only and {'initial_start_date', 'initial_deadline', 'initial_stages_json'} <= cols:
        tx.exec("UPDATE tasks SET initial_start_date=?, initial_deadline=?, initial_stages_json=? WHERE id=? "
                "AND COALESCE(initial_deadline, '')=''", (ini_st, ini_dl, ini_js, task['id']))
    if not stage_only and 'extended_deadline' in cols:
        tx.exec('UPDATE tasks SET extended_deadline=? WHERE id=?', (shift['deadline'], task['id']))


def extensions_by_task(db, task_ids=None):
    """Бэклог п.2: продления срока для столбца «Дедлайн» карты — {task_id: [{at, days, prev, new, reason}]} по дате.
    Таблицы task_extensions ещё нет (старая БД) -> {}."""
    sql, args = 'SELECT task_id, extended_at, days_added, prev_deadline, new_deadline, comment FROM task_extensions', ()
    if task_ids is not None:
        ids = [str(i) for i in task_ids if i]
        if not ids:
            return {}
        sql += ' WHERE task_id IN (%s)' % ','.join('?' * len(ids))
        args = tuple(ids)
    try:
        rows = db.query(sql + ' ORDER BY extended_at, id', args)
    except Exception as e:
        if 'no such table' in str(e):
            return {}
        raise
    out = {}
    for r in rows:
        out.setdefault(r['task_id'], []).append({
            'at': str(r.get('extended_at') or '')[:10], 'days': int(r.get('days_added') or 0),
            'prev': str(r.get('prev_deadline') or '')[:10], 'new': str(r.get('new_deadline') or '')[:10],
            'reason': str(r.get('comment') or '')[:300]})
    return out


def complete_after_approval(tx, row_pos, values, today=None):
    """v1.25: суперадмин согласовал строку «Таблицы текущих проектов» -> проверки этой строки в «Оценка ТБ» получают
    «Завершено» (статус трекера done, дата завершения — сегодня) и уходят из карты в «Завершённые». Строка проверки —
    связь rating_task_links или то же «Название проекта» (norm_name; тогда связь создаётся). -> [task_id]"""
    from db import TASK_STAGE_COLS
    day = _day(today)
    cols = {r[1] for r in tx.exec('PRAGMA table_info(tasks)').fetchall()}
    if 'map_status' not in cols:
        return []
    vals = values or {}
    name = ''
    for pos, cname in tx.exec('SELECT pos, name FROM rating_project_columns').fetchall():
        if _norm(cname) == 'название проекта':
            v = vals.get(str(pos), vals.get(pos))
            name = norm_name('' if v is None else str(v))
    linked = {r[0] for r in tx.exec('SELECT task_id FROM rating_task_links WHERE row_pos=?', (row_pos,)).fetchall()}
    stc = [c for c in TASK_STAGE_COLS if c in cols]
    cur = tx.exec("SELECT id, name, status, map_status, deadline, task_kind%s FROM tasks WHERE COALESCE(status, '') "
                  "NOT IN ('done', 'cancelled')" % ''.join(', "%s"' % c for c in stc))
    names = [d[0] for d in cur.description]
    done = []
    for row in cur.fetchall():
        t = dict(zip(names, row))
        if t['id'] not in linked and not (name and norm_name(t['name']) == name):
            continue
        if _norm(t['map_status']) in STATUS_CANCEL:
            continue
        st = plan_status(t, day)[0] or canon_status(t['map_status'])
        if _norm(st) == _norm(STATUS_EVAL):
            done.append(t['id'])
    for tid in done:
        tx.exec("UPDATE tasks SET map_status='Завершено', status='done', completed_at=CASE WHEN COALESCE(completed_at, '')='' "
                "THEN ? ELSE completed_at END WHERE id=?", (day, tid))
        if tid not in linked:
            tx.exec('INSERT OR IGNORE INTO rating_task_links (task_id, row_pos, created) VALUES (?,?,0)', (tid, row_pos))
    if done:
        print('[map] оценки согласованы — «Завершено»: %s' % ', '.join(done[:20]))
    return done


def bank_capacity(dep, direction='all'):
    """Current department capacity, matching rating._map_load, not employee counts."""
    dirs = ('retail', 'corp') if direction == 'all' else (direction,)
    terms, missing, breakdown = [], False, {}
    for item in dirs:
        count, coef = dep.get('headcount_' + item), dep.get('expert_coef_' + item)
        term = None
        if isinstance(count, (int, float)) and count >= 0:
            if count == 0:
                term = 0
            elif isinstance(coef, (int, float)) and coef >= 0:
                term = count * coef
                terms.append(term)
            else:
                missing = True
        breakdown[item] = {'headcount': count, 'expert_coef': coef, 'capacity': term}
    return {'capacity': sum(terms) if terms and not missing else None, 'breakdown': breakdown}


class MapScoresConflict(ValueError):
    pass


def set_map_scores_batch(db, items, user, today=None, raw_tx=None):
    """v1.26: режим «Нагрузка ТБ» карты правит нагрузку ТЕКУЩЕГО этапа проверки (не баллы «Загрузки ТБ» — их меняет
    только импорт Excel): absolute-значение пишется в общую с Гантом таблицу gantt_task_load_overrides с понедельника
    текущей недели до конца текущего этапа. items: [{task_id, scores: {ТБ: нагрузка}, expected_scores: {ТБ: нагрузка,
    которую видел пользователь}}]; пустая ячейка = 0; значение, равное расчёту, снимает ручную правку.
    Всё или ничего; чужая правка между чтением и записью -> MapScoresConflict (409)."""
    if not isinstance(items, list) or not items:
        raise ValueError('Нет изменений для сохранения')
    if len(items) > 500:
        raise ValueError('Слишком много строк в одном сохранении (не более 500)')
    td = _pdate(today) or samara_today()
    today_s, mon = _iso(td), _iso(_monday(td))
    who = (user or {}).get('username', '') or str((user or {}).get('name') or '')
    uid = (user or {}).get('id')
    seen, result, prepared = set(), [], []
    for it in items:
        if not isinstance(it, dict) or not {'task_id', 'scores', 'expected_scores'} <= it.keys():
            raise ValueError('Нужны task_id, scores и expected_scores')
        tid = it['task_id']
        if not isinstance(tid, str) or not tid.strip() or tid != tid.strip() or tid in seen:
            raise ValueError('Некорректный или повторный task_id')
        seen.add(tid)
        prepared.append((tid, canonical_scores(it['scores']), canonical_scores(it['expected_scores'])))
    # п.14: raw_tx — внешняя транзакция общего «Сохранить» карты (правки ячеек + нагрузка ТБ одним коммитом)
    with (contextlib.nullcontext(raw_tx) if raw_tx is not None else db.transaction()) as raw_tx:
        tx = _LoadTx(raw_tx)
        tx.exec(OVR_DDL)
        ctx = load_ctx(tx)
        plan = []
        for tid, new, exp in prepared:
            row = tx.query_one('SELECT * FROM tasks WHERE id=?', (tid,))
            if not row:
                raise MapScoresConflict('Проверка не найдена: %s' % tid)
            if map_closed(row):
                raise MapScoresConflict('Проверка закрыта: %s' % (row.get('name') or tid))
            x = task_week_load(row, ctx, mon, today_s)
            cur = {ctx['abbr'][b]: round(v['load'], 2) for b, v in x['banks'].items()
                   if b in ctx['abbr'] and round(v['load'], 2)}
            if cur != {k: round(v, 2) for k, v in exp.items()}:
                raise MapScoresConflict('Нагрузка уже изменена: %s' % (row.get('name') or tid))
            changes = [(ab, new.get(ab, 0.0)) for ab in sorted(set(cur) | set(new))
                       if abs(new.get(ab, 0.0) - cur.get(ab, 0.0)) >= 0.005]
            until = '' if x['blocked'] else _edit_until(row, x['stages'], today_s)
            if changes and row.get('task_kind') != 'other' and not _pdate(until):
                raise ValueError('«%s»: нет текущего этапа — правьте нагрузку на Ганте по неделям' % (row.get('name') or tid))
            plan.append((row, x, changes, until))
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        for row, x, changes, until in plan:
            log = []
            last = _monday(_pdate(until)) if changes and row.get('task_kind') != 'other' else None
            for ab, value in changes:
                bank = ctx['by_abbr'].get(ab)
                if not bank:
                    raise ValueError('Неизвестный банк «%s»' % ab)
                if row.get('task_kind') == 'other':
                    log.append(_write_other_load(tx, row, bank, value))
                    continue
                week = _monday(td)
                while week <= last:
                    wk = _iso(week)
                    y = task_week_load(row, ctx, wk, today_s)
                    v = y['banks'].get(bank)
                    calc = 0.0 if y['blocked'] or not v else y['w'] * v['coef']
                    store = None if abs(value - calc) < 0.005 else round(value, 2)
                    log.append(_write_week_override(tx, row['id'], bank, wk, store, who, now))
                    week += timedelta(days=7)
            if log:
                tx.exec('INSERT INTO audit_log (ts,user_id,username,kind,entity,entity_id,details) VALUES (?,?,?,?,?,?,?)',
                        (now, uid, who, 'load_override', 'task', row['id'],
                         json.dumps({'items': log, 'source': 'map', 'mode': 'absolute', 'until': until},
                                    ensure_ascii=False)))
            result.append(map_task_public(row, bool(log)))
        load = map_load(tx, today_s)
    return result, load


def map_load(db, today=None):
    """Текущая нагрузка ТБ в «Карте проверок» (v1.26 — единый расчёт карточки, как Гант и рейтинг): неделя сегодняшнего
    дня, этап (даты плана или этап из карты) × коэффициент банка + ручные правки. Закрытые проверки не показываются.
    Ячейка: v — коэффициент банка, load — нагрузка недели, man — ручная правка; k — вес этапа."""
    td = _pdate(today) or samara_today()
    today_s, mon = _iso(td), _iso(_monday(td))
    ctx = load_ctx(db)
    deps = sorted(ctx['deps'], key=lambda d: d['id'])
    totals = {d['id']: {'lead': 0.0, 'part': 0.0, 'total': 0.0, 'n_lead': 0, 'n_all': 0} for d in deps}
    tasks = {}
    for t in db.query('SELECT * FROM tasks'):
        t = dict(t)
        if map_closed(t):
            continue
        x = task_week_load(t, ctx, mon, today_s)
        until = '' if x['blocked'] else _edit_until(t, x['stages'], today_s)
        st = x['stage'] or {}
        row = {'k': round(x['w'], 3), 'status': canon_status(t.get('map_status')), 'lead': lead_bank(t, ctx),
               'stage': st.get('label', ''), 'virtual': bool(st.get('virtual')), 'until': until,
               'overdue': map_overdue(t, today_s), 'banks': {}}
        for bank, v in x['banks'].items():
            if bank not in totals or (v['coef'] <= 0 and not v['man']):
                continue
            row['banks'][bank] = {'v': round(v['coef'], 2), 'load': round(v['load'], 2), 'lead': v['lead'], 'man': v['man']}
            tot = totals[bank]
            if v['load'] > 0:
                tot['total'] += v['load']
                tot['lead' if v['lead'] else 'part'] += v['load']
            if v['coef'] > 0 or v['load'] > 0:   # «Кол-во» как в Excel: открытая строка с баллом банка, даже при весе 0
                tot['n_all'] += 1
                tot['n_lead'] += int(v['lead'])
        tasks[t['id']] = row
    for tot in totals.values():
        for key in ('lead', 'part', 'total'):
            tot[key] = round(tot[key], 2)
    banks = []
    for dep in deps:
        total = totals[dep['id']]
        capacity = bank_capacity(dep)
        cap = capacity['capacity']
        capacity['utilization'] = total['total'] / cap if cap is not None and cap > 0 else None
        total.update(capacity)
        banks.append(dict(capacity, id=dep['id'], abbr=tb_banks.dep_abbr(dep),
                          name=dep.get('full_name') or dep.get('name') or dep['id']))
    return {'source': 'card', 'today': today_s, 'week': mon, 'coef': dict(LOAD_COEF),
            'tasks': tasks, 'totals': totals, 'banks': banks}


class _LoadTx:
    def __init__(self, tx):
        self.exec = tx.exec

    def query(self, sql, params=()):
        return [dict(r) for r in self.exec(sql, params).fetchall()]

    def query_one(self, sql, params=()):
        row = self.exec(sql, params).fetchone()
        return dict(row) if row is not None else None


def _write_other_load(tx, task, bank, value):
    _, rel = _ctx(tx)
    if bank not in rel.get(task['id'], {}):
        raise ValueError('банк не участвует в задаче')
    own = other_bank_loads(task)
    previous = own.get(bank)
    general = max(0.0, _num(task.get('load_coef')) or 0.0)
    if value is None or abs(value - general) < 0.005:
        own.pop(bank, None)
    else:
        if not math.isfinite(value) or not 0 <= value <= 100:
            raise ValueError('Нагрузка банка — число от 0 до 100')
        own[bank] = round(value, 4)
    js = json.dumps(own, ensure_ascii=False) if own else ''
    tx.exec('UPDATE tasks SET bank_loads_json=? WHERE id=?', (js, task['id']))
    tx.exec('DELETE FROM gantt_task_load_overrides WHERE task_id=? AND bank_id=?', (task['id'], bank))
    task['bank_loads_json'] = js
    task.pop('bank_loads', None)
    return {'bank': bank, 'from': previous, 'to': own.get(bank), 'all_periods': True}


def set_live_load(db, task_id, bank_id, value, who, today=None, user_id=None):
    """Атомарная absolute-правка/сброс с понедельника до конца текущего этапа."""
    from db import _compute_task_stages
    from plugins.gantt import _g_zero_from
    value = load_value(value)
    td = _pdate(today) or samara_today()
    today_s = _iso(td)
    with db.transaction() as raw_tx:
        tx = _LoadTx(raw_tx)
        tx.exec(OVR_DDL)
        task = tx.query_one('SELECT * FROM tasks WHERE id=?', (task_id,))
        if not task:
            raise ValueError('проверка не найдена')
        _, rel = _ctx(tx)
        if bank_id not in rel.get(task_id, {}):
            raise ValueError('банк не участвует в проверке')
        if task.get('task_kind') == 'other':
            if map_closed(task):
                raise ValueError('задача закрыта')
            log = [_write_other_load(tx, task, bank_id, value)]
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            tx.exec('INSERT INTO audit_log (ts,user_id,username,kind,entity,entity_id,details) VALUES (?,?,?,?,?,?,?)',
                    (now, user_id, who, 'load_override', 'task', task_id, json.dumps({'items': log, 'source': 'map', 'mode': 'all_periods'}, ensure_ascii=False)))
            return [], log
        stages = load_stages(task, today_s, start=_iso(_monday(td)))
        until = _pdate(_edit_until(task, stages, today_s))
        zero = _g_zero_from(task, today_s)
        if not until or until < td or zero and _iso(_monday(td)) >= zero:
            raise ValueError('нет текущего этапа/периода для правки нагрузки')
        week, last, weeks, log = _monday(td), _monday(until), [], []
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        while week <= last:
            wk = _iso(week)
            previous = tx.query_one('SELECT value FROM gantt_task_load_overrides '
                                    'WHERE task_id=? AND bank_id=? AND week=?', (task_id, bank_id, wk))
            if value is None:
                tx.exec('DELETE FROM gantt_task_load_overrides WHERE task_id=? AND bank_id=? AND week=?',
                        (task_id, bank_id, wk))
            else:
                tx.exec('INSERT OR REPLACE INTO gantt_task_load_overrides '
                        '(task_id, bank_id, week, value, updated_by, updated_at) VALUES (?,?,?,?,?,?)',
                        (task_id, bank_id, wk, value, who, now))
            log.append({'bank': bank_id, 'week': wk, 'from': previous['value'] if previous else None, 'to': value})
            weeks.append(wk)
            week += timedelta(days=7)
        tx.exec('INSERT INTO audit_log (ts,user_id,username,kind,entity,entity_id,details) VALUES (?,?,?,?,?,?,?)',
                (now, user_id, who, 'load_override', 'task', task_id,
                 json.dumps({'items': log, 'source': 'map', 'mode': 'absolute'}, ensure_ascii=False)))
    return weeks, log
