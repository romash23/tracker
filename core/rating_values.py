"""Conservative canonical values for project tables; unknown values are preserved."""
import json
import re
import sqlite3


def _key(value):
    return re.sub(r'\s+', ' ', value).strip().casefold()


_FIELDS = {
    'квартал': 'quarter', 'quarter': 'quarter',
    'направление': 'direction', 'direction': 'direction',
    'вид проекта': 'project_type', 'тип проекта': 'project_type', 'project_type': 'project_type',
    'карман': 'pocket', 'pocket': 'pocket',
    'инициатива ува по тб': 'initiative', 'инициатива ува по тб?': 'initiative',
    'initiative': 'initiative',
}
CANONICAL = {
    'quarter': (),
    'direction': ('К', 'Р', 'КР', 'РК', 'К/Р'),
    'project_type': ('Аудиторский', 'Интеграционный', 'Инфраструктурный',
                     'Аудиторский/интеграционный', 'RND'),
    'pocket': ('Ипотека', 'Страхование физических лиц', 'СберСпасибо', 'Вне кармана'),
    'initiative': ('да', 'нет'),
}
_ALIASES = {field: {_key(v): v for v in values} for field, values in CANONICAL.items()}
_ALIASES['initiative'].update({
    '-': 'нет',
    '+': 'да',
})
_ALIASES['direction'].update({
    # p59: порядок важен — первая буква лидирующее направление (КР / РК)
    'к/р': 'КР', 'р/к': 'РК', 'к / р': 'КР', 'р / к': 'РК',
    'к р': 'КР', 'р к': 'РК', 'кр': 'КР', 'рк': 'РК',
    'корпоративная': 'К', 'розничная': 'Р',
})
_ALIASES['pocket'].update({
    'ипотечное кредитование': 'Ипотека',
    'страхование фл': 'Страхование физических лиц',
    'спасибо': 'СберСпасибо',
    'ммб антифрод': 'Антифрод ММБ',
    'антифрод ммб': 'Антифрод ММБ',
    'потребительское кредитование населения': 'Потребительское кредитование',
    'потребительское кредитование': 'Потребительское кредитование',
    'нет': 'Вне кармана', '-': 'Вне кармана', 'вне карманов': 'Вне кармана',
})
_SEASON = re.compile(r'^(зима|весна|лето|осень)\s+(\d{4})$', re.I)
_PVR_YEAR = re.compile(r'^пвр[\s_]+(\d{4})$')  # v1.24: «ПВР_2026» в карточке проверки = «ПВР 2026» в таблице


def project_field(name):
    return _FIELDS.get(_key(str(name)))


def normalize_project_value(name, value):
    field = project_field(name)
    if not field or not isinstance(value, str):
        return value
    key = _key(value)
    if field == 'quarter':
        match = _SEASON.fullmatch(key)
        if match:
            return match[1].capitalize() + ' ' + match[2]
    if field == 'pocket':
        match = _PVR_YEAR.fullmatch(key)
        if match:
            return 'ПВР ' + match[1]
    return _ALIASES[field].get(key, value)


def normalize_project_rows(columns, rows):
    return [[normalize_project_value(columns[i], value) if i < len(columns) else value
             for i, value in enumerate(row)] for row in rows]


def project_choices(db, columns=None, rows=None):
    """Canonical options plus exact existing/dictionary values, without modifying storage.

    Also accepts a transaction (exec only) so edit validation sees the same snapshot.
    No fuzzy matching or removal of year/direction suffixes is performed.
    """
    def query(sql, args=()):
        try:
            if hasattr(db, 'query'):
                return db.query(sql, args)
            cur = db.exec(sql, args)
            names = [c[0] for c in cur.description]
            return [dict(zip(names, row)) for row in cur.fetchall()]
        except sqlite3.Error:
            return []

    choices = {field: list(values) for field, values in CANONICAL.items()}

    def add(name, value):
        field = project_field(name)
        value = normalize_project_value(name, value)
        if field and isinstance(value, str) and value.strip() and value not in choices[field]:
            choices[field].append(value)

    positions = {r['pos']: r['name'] for r in query('SELECT pos, name FROM rating_project_columns ORDER BY pos')}
    for row in query('SELECT name FROM rating_quarters ORDER BY pos'):
        add('quarter', row['name'])
    for row in query('SELECT DISTINCT name FROM pockets ORDER BY name'):
        add('pocket', row['name'])
    if columns is not None and rows is not None:
        for row in rows:
            for i, value in enumerate(row):
                if i < len(columns):
                    add(columns[i], value)
    else:
        for row in query('SELECT col_pos, value FROM rating_project_cells ORDER BY row_pos, col_pos'):
            try:
                value = json.loads(row['value'])
            except (TypeError, ValueError):
                continue
            add(positions.get(row['col_pos'], ''), value)
    for row in query('SELECT DISTINCT map_project_json FROM tasks'):
        try:
            values = json.loads(row['map_project_json'])
        except (TypeError, ValueError):
            continue
        if isinstance(values, dict):
            for name, value in values.items():
                add(name, value)
    return choices


def validate_project_choice(name, value, choices):
    value = normalize_project_value(name, value)
    field = project_field(name)
    if not field or value is None or value == '':
        return value
    if field == 'quarter' and isinstance(value, str) and _SEASON.fullmatch(value):
        return value
    if value not in choices[field]:
        raise ValueError('Выберите значение поля «%s» из списка' % name)
    return value
