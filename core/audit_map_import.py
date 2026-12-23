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
from rating_values import normalize_project_value, project_choices, project_field, validate_project_choice

import os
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
# v1.24 (бэклог п.3): статусы АП, которые можно выбрать, в порядке жизненного цикла проверки.
# «В работе» и «Оценка» больше не выбираются; «Оценка» = «Завершено» (canon_status).
STATUS_LIST = ('План', 'Подготовка', 'Проверка', 'Реализация', 'Завершено', 'Отмена')
STATUS_ALIAS = {'оценка': 'Завершено'}
# порядок статусов в списке и сортировке; неизвестные — после них по алфавиту
STATUS_ORDER = tuple(s.lower() for s in STATUS_LIST) + ('в работе', 'оценка')
# v1.24: этап плана -> «Статус АП» (таблица связки от Р. Марюкова, 23.12.2026). «Запас» нужен только для
# планирования и своего статуса не имеет: сразу после «Реализации согласования» начинается «Оценка ТБ»,
# поэтому дни запаса — уже «Завершено». До начала первого этапа — «План».
STAGE_STATUS = {'подготовка': 'Подготовка', 'проверка_нжя': 'Проверка', 'проверка_соглЦА': 'Проверка',
                'ос_проф': 'Реализация', 'реализация_возражения': 'Реализация',
                'реализация_согласования': 'Реализация', 'запас': 'Завершено', 'оценка_тб': 'Завершено'}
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
    cols = {r['name'] for r in db.query('PRAGMA table_info(tasks)')}
    # audit_type обычно добавляет миграция app.py; здесь — на случай старой БД
    for c, ddl in MAP_COLS + (('audit_type', "TEXT DEFAULT ''"),):
        if c not in cols:
            db.exec('ALTER TABLE tasks ADD COLUMN %s %s' % (c, ddl))
            print('[INIT] tasks.%s добавлено' % c)
    # «Статус АП» из прежних загрузок: «отмена» и «Отмена» — один статус
    # v1.24: «Оценка» -> «Завершено», статус трекера — «Выполнена» (кроме отменённых в трекере)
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
    # список статусов для выбора: при первом запуске берётся из уже загруженных проверок
    if db.get_setting(STATUSES_KEY) is None:
        remember_statuses(db, [r['map_status'] for r in db.query("SELECT DISTINCT map_status FROM tasks WHERE map_status<>''")])


def canon_status(v):
    """Единая запись статуса: лишние пробелы убраны, «отмена» -> «Отмена» (строчная первая буква -> прописная)."""
    s = re.sub(r'\s+', ' ', str(v if v is not None else '')).strip()
    s = s[:1].upper() + s[1:] if s[:1].islower() else s
    return STATUS_ALIAS.get(_norm(s), s)   # v1.24: «Оценка» -> «Завершено»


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
    """v1.24: статусы АП, которые можно выбрать вручную, — STATUS_LIST (без «В работе» и «Оценки»).
    У проверки с датами этапов статус считается по плану, вручную — только «Отмена» (api_map_task_edit)."""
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
    """Нагрузка на дату по тем же границам и весам этапов, что на Ганте."""
    from db import _compute_task_stages
    from plugins.gantt import _g_zero_from
    day = load_date(as_of).isoformat()
    today = samara_today().isoformat()
    dir_filter = str(direction or 'all').lower()
    deps = {d['id']: tb_banks.dep_abbr(d) for d in db.query('SELECT * FROM departments')}
    relationships = {}
    share_col = 'share' in {c['name'] for c in db.query('PRAGMA table_info(task_departments)')}
    for rel in db.query('SELECT task_id, department_id, ' + ('share' if share_col else '100 AS share') +
                        ' FROM task_departments'):
        relationships.setdefault(rel['task_id'], []).append(rel)
    lead, total, n, items = {}, {}, 0, []
    for r in db.query("SELECT * FROM tasks WHERE COALESCE(task_kind,'audit')<>'other'"):
        tt = (r.get('task_type') or '').lower()
        if dir_filter == 'corp' and tt == 'розничная':
            continue
        if dir_filter == 'retail' and tt == 'корпоративная':
            continue
        zero = _g_zero_from(r, today)
        if zero and day >= zero:
            continue
        stages = [st for st in _compute_task_stages(r) if st['start'] and
                  st['start'] <= day <= (st['end'] or r.get('deadline') or st['start'])]
        stage = max(stages, key=lambda st: float(st.get('weight') or 0), default=None)
        k = float(stage['weight'] or 0) if stage else 0.0
        raw_scores = r.get('map_scores_json')
        sc = scores_of(raw_scores)
        if not str(raw_scores or '').strip():
            if not any(st['start'] for st in _compute_task_stages(r)):
                start = r.get('start_date') or ''
                end = r.get('deadline') or start
                if start and start <= day <= end:
                    stage = {'key': 'plan', 'label': 'Проверка', 'start': start, 'end': end, 'weight': 1.0}
                    k = 1.0
            # Existing plan: participation share times the lead multiplier, not a synthetic map.
            for rel in relationships.get(r['id'], []):
                bank = deps.get(rel['department_id'])
                if not bank:
                    continue
                share = _num(rel['share'])
                if share is None or not math.isfinite(share) or share <= 0:
                    share = 100.0
                multiplier = ({'розничная': 2.0, 'корпоративная': 1.5}.get(r.get('task_type'), 1.0)
                              if rel['department_id'] == r.get('lead_department') else 1.0)
                sc[bank] = sc.get(bank, 0.0) + (share or 0.0) / 100.0 * multiplier
        if not k or not sc:
            continue
        n += 1
        lb = deps.get(r.get('lead_department') or '') or ''
        if not lb:
            ab, _rest = split_banks(r.get('map_lead_tb'))
            lb = ab[0] if ab else ''
        for bank, x in sc.items():
            total[bank] = total.get(bank, 0.0) + x * k
            if bank == lb:
                lead[bank] = lead.get(bank, 0.0) + x * k
        items.append({'id': r['id'], 'name': r['name'] or '', 'status': r.get('map_status') or '',
                      'stage': stage['key'], 'stage_label': stage['label'], 'start': stage['start'],
                      'end': stage['end'], 'k': k, 'lead': lb, 'scores': sc})
    return {'lead': lead, 'total': total, 'tasks': n, 'items': items, 'as_of': day, 'direction': dir_filter}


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
    import openpyxl
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception as e:
        raise ValueError('Не удалось открыть файл как .xlsx (%s)' % type(e).__name__)
    try:
        ws = None
        for sn in wb.sheetnames:
            if _norm(sn) == _norm(SHEET):
                ws = wb[sn]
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
        cmap, banks = {}, {}
        for j, c in enumerate(head):
            h = _norm(c)
            if not h:
                continue
            up = str(c).strip().upper()
            if up in BANKS:
                # шапка листа: банки идут дважды (баллы слева, «Нагрузка» справа) — берём первое вхождение
                banks.setdefault(up, j)
                continue
            for pref, key in HEADERS:
                if h.startswith(pref) and key not in cmap:
                    cmap[key] = j
                    break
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
                         'participants': _txt(g('participants')), 'plan_end': _txt(g('plan_end')),
                         'scores': scores})
        if not rows:
            raise ValueError('На листе «%s» нет строк с проверками' % SHEET)
        return rows, warns
    finally:
        wb.close()


# ---------------- план ----------------
def _direction(v):
    s = _norm(v)
    if s.startswith('к'):
        return 'корпоративная'
    if s.startswith('р'):
        return 'розничная'
    return ''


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


def map_key(name, pocket):
    return norm_name(name) + '|' + norm_name(_pocket(pocket))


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
        want = {'task_type': _direction(r['direction']), 'pocket': _pocket(r['pocket']),
                'curator': r['responsible'][:100], 'lead_department': lead_id or '', 'audit_type': audit_type}
        mp = {'map_no': r['no'][:20], 'map_key': key, 'map_activity': r['activity'][:200],
              'map_status': r['status'][:100], 'map_lead_tb': r['lead'][:200],
              'map_participants': r['participants'][:500], 'map_plan_end': r['plan_end'][:50],
              'map_scores_json': json.dumps(r['scores'], ensure_ascii=False) if r['scores'] else ''}
        it = {'row': r['row'], 'name': r['name'], 'map': mp}
        if task is None:
            it.update(action='create', fields=dict(want, status=_status(r['status'])), add_deps=sorted(set(dep_ids)))
        else:
            used.add(task['id'])
            fill, conflicts = {}, []
            for f, v in want.items():
                cur = str(task.get(f) or '').strip()
                if not v:
                    continue
                if not cur or (f == 'curator' and cur == 'нет'):
                    fill[f] = v
                elif cur != v:
                    conflicts.append({'field': f, 'tracker': cur, 'file': v})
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


def apply_plan(db, plan, now=None):
    """Выполняет план в одной транзакции. Возвращает {created: [ids], updated: [ids]}."""
    now = now or datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    created, updated = [], []
    with db.transaction() as tx:
        for b in plan.get('new_banks') or []:
            tb_banks.insert_bank(tx, b['id'], b['name'])
        for it in plan['items']:
            mp = dict(it['map'], map_synced_at=now)
            if it['action'] == 'create':
                tid = 'map_' + secrets.token_hex(5)
                f = it['fields']
                cols = ['id', 'name', 'icon', 'status', 'task_type', 'pocket', 'curator', 'task_kind',
                        'lead_department', 'audit_type', 'created_at'] + list(mp)
                vals = [tid, it['name'], '📋', f['status'], f['task_type'], f['pocket'], f['curator'], 'audit',
                        f['lead_department'], f['audit_type'], now] + list(mp.values())
                tx.exec('INSERT INTO tasks (%s) VALUES (%s)' % (','.join(cols), ','.join('?' * len(cols))), vals)
                created.append(tid)
            elif it['action'] == 'update':
                tid = it['task_id']
                sets = dict(it['fields'], **mp)
                if mp.get('map_status'):  # v1.17: статус трекера следует за «Статусом АП»
                    sets['status'] = _status(mp['map_status'])
                tx.exec('UPDATE tasks SET %s WHERE id=?' % ', '.join('%s=?' % k for k in sets),
                        list(sets.values()) + [tid])
                updated.append(tid)
            else:
                continue
            for d in it['add_deps']:
                tx.exec('INSERT OR IGNORE INTO task_departments (task_id, department_id, share) VALUES (?,?,100)',
                        (tid, d))
    remember_statuses(db, [(it.get('map') or {}).get('map_status') for it in plan['items']])
    return {'created': created, 'updated': updated, 'new_banks': [b['name'] for b in plan.get('new_banks') or []]}


# ---------------- v1.17: баллы участников и связь с «Таблицей текущих проектов» ----------------
# «Статус АП» -> статус трекера (одна колонка «Статус АП» в карте; статус трекера нужен календарю, статистике и т.п.)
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
            out[r['id']] = {'name': r['name'], 'eligible': False, 'values': {}}
            continue
        pts, proj = points_of(r['map_points_json']), project_of(r['map_project_json'])
        miss = missing_for_rating(db, r['id'], pts, proj, r)
        vals = {'Название проекта': r['name'] or '',
                'Направление': 'К' if r['task_type'] == 'корпоративная' else ('Р' if r['task_type'] == 'розничная' else None),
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
    return {'розничная': 2.0, 'корпоративная': 1.5}.get(task.get('task_type') or '', 1.0)


def _stage_at(stages, day):
    return next((st for st in stages if st['start'] and
                 st['start'] <= day <= (st['end'] or st['start'])), None)


def _other_periods(t):
    try:
        periods = json.loads(t.get('periods_json') or '[]')
    except (TypeError, ValueError):
        periods = []
    return [p for p in periods if isinstance(p, dict) and _pdate(p.get('start'))] if isinstance(periods, list) else []


def _other_active(t, mon):
    end = _iso(_pdate(mon) + timedelta(days=6))
    periods = _other_periods(t)
    if periods:
        return any(p['start'] <= end and (p.get('end') or p['start']) >= mon for p in periods)
    return not (t.get('start_date') and end < t['start_date'] or
                t.get('deadline') and mon > t['deadline'])


def _week_weight(t, stages, mon, zero):
    if zero and mon >= zero:
        return 0.0
    if (t.get('task_kind') or 'audit') == 'other':
        return max(0.0, _num(t.get('load_coef')) or 0.0) if _other_active(t, mon) else 0.0
    st = _stage_at(stages, mon)
    return float(st['weight'] if st['weight'] is not None else 1.0) if st else 0.0


def _edit_until(t, stages, today):
    if (t.get('task_kind') or 'audit') != 'other':
        st = _stage_at(stages, today)
        return (st['end'] or st['start']) if st else ''
    periods = _other_periods(t)
    if periods:
        for p in periods:
            if p['start'] <= today <= (p.get('end') or p['start']):
                return p.get('end') or p['start']
        return ''
    if t.get('start_date') and t['start_date'] > today:
        return ''
    return t.get('deadline') if (t.get('deadline') or '') >= today else ''


def _ctx(db):
    deps = [dict(d) for d in db.query('SELECT * FROM departments')]
    valid = {d['id'] for d in deps}
    rel = {}
    for r in db.query('SELECT task_id, department_id, share FROM task_departments'):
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
    """Срез недели; load — absolute, man — наличие общей с Гантом ручной правки."""
    from db import _compute_task_stages
    from plugins.gantt import _g_zero_from
    td = _pdate(today) or samara_today()
    today_s, mon = _iso(td), _iso(_monday(td))
    deps, rel = _ctx(db)
    exists = db.query_one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='gantt_task_load_overrides'")
    overrides = {(r['task_id'], r['bank_id']): float(r['value']) for r in
                 db.query('SELECT task_id, bank_id, value FROM gantt_task_load_overrides WHERE week=?', (mon,))} if exists else {}
    tasks = {}
    totals = {d['id']: {'lead': 0.0, 'part': 0.0, 'total': 0.0, 'n_lead': 0, 'n_all': 0} for d in deps}
    for task in db.query('SELECT * FROM tasks'):
        t = dict(task)
        banks = rel.get(t['id'], {})
        stages = _compute_task_stages(t)
        zero = _g_zero_from(t, today_s)
        blocked = bool(zero and mon >= zero)
        weight = _week_weight(t, stages, mon, zero)
        st = _stage_at(stages, mon)
        until = '' if blocked else _edit_until(t, stages, today_s)
        row = {'until': until, 'w': round(weight, 3), 'zero': blocked,
               'stage': (st or {}).get('label', ''), 'banks': {}}
        for bank, share in banks.items():
            coef = 1.0 if t.get('task_kind') == 'other' else lead_coef(t, bank)
            manual = (t['id'], bank) in overrides
            load = 0.0 if blocked else overrides[(t['id'], bank)] if manual else weight * coef * share
            lead = bank == t.get('lead_department')
            row['banks'][bank] = {'v': round(coef * share, 2), 'load': round(load, 2),
                                  'man': manual, 'lead': lead, 'can_edit': bool(until)}
            if load > 0:
                total = totals[bank]
                total['total'] += load
                total['n_all'] += 1
                total['lead' if lead else 'part'] += load
                total['n_lead'] += int(lead)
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
    """Проверка перешла в «Завершено»: если баллов банкам или обязательных полей строки проектов не хватает,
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
    msg = 'Проверка «%s» перешла в «Завершено» — оцените её: проставьте баллы ТБ' % str(r['name'] or '').strip()[:200]
    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    for uid in ids:
        db.exec('INSERT INTO notifications (ts, to_user_id, from_user_id, from_username, kind, task_id, message, status) '
                'VALUES (?,?,?,?,?,?,?,?)', (ts, uid, actor.get('id'), actor.get('username') or 'Трекер', EVAL_KIND,
                                             task_id, msg[:500], 'new'))
    return len(ids)


def sync_plan_statuses(db, today=None, notify=True):
    """«Статус АП» проверок с датами этапов = статус этапа плана на сегодня; статус трекера следует за ним
    («Завершено» -> done и completed_at = сегодня, если пусто; уход из «Завершено» -> active, completed_at очищается). Не трогает проверки
    без дат этапов и отменённые (вручную в карте или в трекере). Вызывается при чтении данных (/api/tracker/state,
    данные рейтинга): статус меняется и со сменой дня, и после правки плана. Обновление условное (WHERE по прежним
    значениям), поэтому параллельные запросы не дублируют уведомления. -> [{'id', 'from', 'to', 'stage'}]"""
    from db import TASK_STAGE_COLS
    cols = {r['name'] for r in db.query('PRAGMA table_info(tasks)')}
    stc = [c for c in TASK_STAGE_COLS if c in cols]
    if not stc or 'map_status' not in cols:
        return []
    day = _day(today)
    q = 'SELECT id, name, status, map_status, deadline, completed_at, %s FROM tasks WHERE %s' % (
        ', '.join('"%s"' % c for c in stc), ' OR '.join("COALESCE(\"%s\", '')<>''" % c for c in stc))
    out = []
    for t in db.query(q):
        if _manual_cancel(t):
            continue
        st, key = plan_status(t, day)
        if not st:
            continue
        ms, ts = t['map_status'] or '', t['status'] or ''
        nts = 'done' if _norm(st) in STATUS_DONE else ('active' if ts == 'done' else ts)
        if ms == st and nts == ts:
            continue
        ca = t['completed_at'] or ''
        if nts == 'done' and ts != 'done':
            ca = ca or day          # дата завершения — день перехода в «Завершено»
        elif ts == 'done' and nts != 'done':
            ca = ''                 # сроки сдвинули назад — проверка снова в работе
        with db.transaction() as tx:
            n = tx.exec("UPDATE tasks SET map_status=?, status=?, completed_at=? WHERE id=? AND COALESCE(map_status, '')=? "
                        "AND COALESCE(status, '')=?", (st, nts, ca, t['id'], ms, ts)).rowcount
        if not n:
            continue  # статус уже обновил параллельный запрос
        out.append({'id': t['id'], 'from': ms, 'to': st, 'stage': key or ''})
        if notify and _norm(st) in STATUS_DONE and _norm(ms) not in STATUS_DONE:
            try:
                notify_eval_if_missing(db, t['id'])
            except Exception as e:
                print('[map] уведомление об оценке %s: %s: %s' % (t['id'], type(e).__name__, e))
    if out:
        print('[map] «Статус АП» по плану: ' + ', '.join('%s %s→%s' % (x['id'], x['from'] or '—', x['to']) for x in out[:20]))
    return out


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


def set_map_scores_batch(db, items, user):
    if not isinstance(items, list) or not 1 <= len(items) <= 500:
        raise ValueError('Нужно от 1 до 500 проверок')
    prepared, ids = [], set()
    for item in items:
        if not isinstance(item, dict) or not {'task_id', 'scores', 'expected_scores'} <= item.keys():
            raise ValueError('Нужны task_id, scores и expected_scores')
        tid = item['task_id']
        if not isinstance(tid, str) or not tid.strip() or tid != tid.strip() or tid in ids:
            raise ValueError('Некорректный или повторный task_id')
        ids.add(tid)
        prepared.append((tid, canonical_scores(item['scores']), canonical_scores(item['expected_scores'])))
    result = []
    with db.transaction() as raw_tx:
        tx = _LoadTx(raw_tx)
        validated = []
        for tid, scores, expected in prepared:
            row = tx.query_one('SELECT * FROM tasks WHERE id=?', (tid,))
            if not row:
                raise MapScoresConflict('Проверка не найдена: %s' % tid)
            if map_closed(row):
                raise MapScoresConflict('Проверка закрыта: %s' % tid)
            current = canonical_scores(scores_of(row['map_scores_json']))
            if current != expected:
                raise MapScoresConflict('Загрузка ТБ уже изменена: %s' % tid)
            validated.append((row, scores, current))
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        for row, scores, current in validated:
            changed = current != scores
            if changed:
                row['map_scores_json'] = json.dumps(scores, ensure_ascii=False) if scores else ''
                tx.exec('UPDATE tasks SET map_scores_json=? WHERE id=?', (row['map_scores_json'], row['id']))
                tx.exec('INSERT INTO audit_log (ts,user_id,username,kind,entity,entity_id,details) VALUES (?,?,?,?,?,?,?)',
                        (now, (user or {}).get('id'), (user or {}).get('username', ''), 'edit', 'audit_map', row['id'],
                         json.dumps({'name': row['name'], 'before': {'scores': current},
                                     'after': {'scores': scores}}, ensure_ascii=False)))
            result.append(map_task_public(row, changed))
        load = map_load(tx)
    return result, load


def map_load(db):
    """Текущая нагрузка ТБ по «Карте проверок» (как правая таблица листа Excel), без дат этапов и Ганта.

    нагрузка ячейки = балл «Загрузки ТБ» (map_scores_json) × коэффициент «Статуса АП» (LOAD_COEF);
    руководитель — банк из «Рук. ТБ» (lead_department, иначе первый банк из текста map_lead_tb);
    «Кол-во» — строки с ненулевым баллом банка (как в Excel), «в кот. отв.» — из них, где банк руководит."""
    deps = [dict(d) for d in db.query('SELECT * FROM departments ORDER BY id')]
    by_abbr = {}
    for d in deps:
        by_abbr.setdefault(tb_banks.dep_abbr(d), d['id'])
    totals = {d['id']: {'lead': 0.0, 'part': 0.0, 'total': 0.0, 'n_lead': 0, 'n_all': 0} for d in deps}
    tasks = {}
    for t in db.query('SELECT id, status, map_status, map_scores_json, map_lead_tb, lead_department FROM tasks'):
        if map_closed(t):
            continue
        k = load_coef(t['map_status'])
        lead_id = t['lead_department'] or ''
        if lead_id not in totals:
            ab, _rest = split_banks(t['map_lead_tb'])
            lead_id = by_abbr.get(ab[0], '') if ab else ''
        row = {'k': k, 'status': canon_status(t['map_status']), 'lead': lead_id, 'banks': {}}
        for ab, score in scores_of(t['map_scores_json']).items():
            bank = by_abbr.get(ab)
            if not bank or score <= 0:
                continue
            load = round(score * k, 4)
            lead = bank == lead_id
            row['banks'][bank] = {'v': round(score, 2), 'load': round(load, 2), 'lead': lead}
            tot = totals[bank]
            tot['total'] += load
            tot['lead' if lead else 'part'] += load
            tot['n_all'] += 1
            tot['n_lead'] += int(lead)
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
    return {'source': 'map', 'today': samara_today().isoformat(), 'coef': dict(LOAD_COEF),
            'tasks': tasks, 'totals': totals, 'banks': banks}


class _LoadTx:
    def __init__(self, tx):
        self.exec = tx.exec

    def query(self, sql, params=()):
        return [dict(r) for r in self.exec(sql, params).fetchall()]

    def query_one(self, sql, params=()):
        row = self.exec(sql, params).fetchone()
        return dict(row) if row is not None else None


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
        stages = _compute_task_stages(task)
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
