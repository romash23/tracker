"""Справочник территориальных банков (ТБ): аббревиатуры, полные названия, миграция и дозаполнение.

В трекере банк везде обозначается аббревиатурой: departments.name = аббревиатура (ПБ, СИБ, ...),
departments.short_name = то же значение, полное название хранится в departments.full_name.
Подробно: core/SPEC.md, раздел «Справочник банков».
"""
import re
import shutil
from datetime import datetime
from pathlib import Path

# (аббревиатура, полное название, корень для распознавания по названию, суффикс id для нового банка)
TB = (
    ('ББ', 'Байкальский банк', 'байкальск', 'bb'),
    ('ВВБ', 'Волго-Вятский банк', 'волговятск', 'vvb'),
    ('ДВБ', 'Дальневосточный банк', 'дальневосточн', 'dvb'),
    ('МБ', 'Московский банк', 'московск', 'mb'),
    ('ПБ', 'Поволжский банк', 'поволжск', 'pb'),
    ('СЗБ', 'Северо-Западный банк', 'северозападн', 'szb'),
    ('СИБ', 'Сибирский банк', 'сибирск', 'sib'),
    ('СРБ', 'Среднерусский банк', 'среднерусск', 'srb'),
    ('УБ', 'Уральский банк', 'уральск', 'ub'),
    ('ЦЧБ', 'Центрально-Черноземный банк', 'центральночерноземн', 'cchb'),
    ('ЮЗБ', 'Юго-Западный банк', 'югозападн', 'yuzb'),
)
ABBRS = [t[0] for t in TB]
FULL = {t[0]: t[1] for t in TB}
_ID = {t[0]: t[3] for t in TB}
# прежние краткие обозначения (миграция short_name 2026) -> аббревиатура
_ALIASES = {'сибб': 'СИБ', 'срб': 'СРБ'}
SETTING = 'departments.tb_abbr_v1'


def _letters(v):
    return re.sub('[^а-я]', '', str(v or '').lower().replace('ё', 'е'))


def bank_abbr(text):
    """«Поволжский банк» / «ПБ» / «СибБ» -> аббревиатура ТБ; иначе ''. Подразделения не-ТБ не распознаются."""
    s = _letters(text)
    if not s:
        return ''
    for ab in ABBRS:
        if s == _letters(ab):
            return ab
    if s in _ALIASES:
        return _ALIASES[s]
    if 'банк' not in s:
        return ''
    base = s.replace('банк', '')
    for ab, _full, root, _sfx in TB:
        if base.startswith(root):
            return ab
    return ''


def dep_abbr(d):
    """Аббревиатура ТБ для строки departments: по name, затем short_name, затем full_name."""
    for k in ('name', 'short_name', 'full_name'):
        ab = bank_abbr(d.get(k))
        if ab:
            return ab
    return ''


def bank_ids(db):
    """{аббревиатура: department_id} по текущему справочнику."""
    out = {}
    for d in db.query('SELECT * FROM departments ORDER BY id'):
        ab = dep_abbr(d)
        if ab and ab not in out:
            out[ab] = d['id']
    return out


def new_id(ab, existing):
    base = 'tb_' + _ID.get(ab, 'bank')
    i, did = 1, base
    while did in existing:
        i += 1
        did = '%s_%d' % (base, i)
    return did


def insert_bank(ex, dep_id, ab):
    """ex — db или транзакция (метод exec)."""
    ex.exec("INSERT OR IGNORE INTO departments (id, name, short_name, full_name, color) VALUES (?,?,?,?,?)",
            (dep_id, ab, ab, FULL.get(ab, ''), '#00897b'))


def ensure_columns(db):
    cols = {r['name'] for r in db.query('PRAGMA table_info(departments)')}
    if 'short_name' not in cols:
        db.exec("ALTER TABLE departments ADD COLUMN short_name TEXT DEFAULT ''")
    if 'full_name' not in cols:
        db.exec("ALTER TABLE departments ADD COLUMN full_name TEXT DEFAULT ''")


def migrate(db, log=print):
    """Один раз на общую БД (отметка settings[SETTING]): резервная копия файла БД,
    name/short_name ТБ -> аббревиатура, прежнее название -> full_name, недостающие из 11 ТБ создаются.
    Отметка нужна, чтобы удалённый вручную банк не появлялся снова при каждом запуске."""
    ensure_columns(db)
    if str(db.get_setting(SETTING) or '') == '1':
        return {'skipped': True}
    try:
        src = Path(db.path)
        if src.exists():
            dst = src.with_name(src.stem + '.before_bank_abbr_' + datetime.now().strftime('%Y%m%d_%H%M%S') + src.suffix)
            shutil.copy2(str(src), str(dst))
            log('[INIT] резервная копия БД перед переводом банков на аббревиатуры: %s' % dst.name)
    except Exception as e:
        log('[INIT] backup before bank abbr failed: %s' % e)
    renamed, created, seen = [], [], set()
    rows = db.query('SELECT * FROM departments ORDER BY id')
    for d in rows:
        ab = dep_abbr(d)
        if not ab:
            continue
        if ab in seen:
            log('[INIT] банк %s встречается в справочнике повторно (id=%s)' % (ab, d['id']))
        seen.add(ab)
        old = str(d.get('name') or '').strip()
        full = str(d.get('full_name') or '').strip() or (old if bank_abbr(old) == ab and _letters(old) != _letters(ab) else FULL[ab])
        if old != ab or str(d.get('short_name') or '') != ab or str(d.get('full_name') or '') != full:
            db.exec('UPDATE departments SET name=?, short_name=?, full_name=? WHERE id=?', (ab, ab, full, d['id']))
            renamed.append('%s -> %s' % (old, ab))
    existing = {d['id'] for d in rows}
    for ab in ABBRS:
        if ab not in seen:
            did = new_id(ab, existing)
            existing.add(did)
            insert_bank(db, did, ab)
            created.append(ab)
    db.set_setting(SETTING, '1')
    for x in renamed:
        log('[INIT] банк %s' % x)
    if created:
        log('[INIT] добавлены в справочник банки: %s' % ', '.join(created))
    return {'renamed': renamed, 'created': created}
