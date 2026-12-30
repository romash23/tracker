"""Bounded, all-or-nothing employee XLSX import. Never creates users/departments."""
import io
import json
import zipfile
import re
from collections import defaultdict
from datetime import datetime
from uuid import uuid4

from tb_banks import bank_abbr, dep_abbr

MAX_BYTES = 5 * 1024 * 1024
MAX_EXPANDED_BYTES = 50 * 1024 * 1024
MAX_ROWS = 5000
HEADERS = ('ТБ', 'Отдел', 'ФИО', 'Должность')
DIRECTIONS = {'оакб': (1, 0), 'оарб': (0, 1), 'oакб': (1, 0), 'oарб': (0, 1)}


def text(value):
    return ' '.join(str(value if value is not None else '').split())


def norm(value):
    return text(value).casefold()


class ImportError(ValueError):
    def __init__(self, errors):
        self.errors = errors
        super().__init__('; '.join(errors[:20]))


def read_rows(raw):
    if not raw:
        raise ImportError(['Файл .xlsx пуст'])
    if len(raw) > MAX_BYTES:
        raise ImportError(['Размер файла превышает 5 МБ'])
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            if len(archive.infolist()) > 2000 or sum(x.file_size for x in archive.infolist()) > MAX_EXPANDED_BYTES:
                raise ImportError(['Слишком большой распакованный файл .xlsx'])
            # Reject invalid worksheet coordinates before either reader materializes rows.
            for info in archive.infolist():
                if info.filename.startswith('xl/worksheets/') and info.filename.endswith('.xml'):
                    xml = archive.read(info)
                    for col, row in re.findall(rb'<(?:[A-Za-z_][\w.-]*:)?c\b[^>]*\br\s*=\s*["\']([A-Za-z]+)([0-9]+)["\']', xml):
                        if len(col) > 3 or len(row) > 7:
                            raise ImportError(['Некорректные координаты ячеек XLSX'])
                        number = 0
                        for ch in col.upper(): number = number * 26 + ch - 64
                        if number > 16384 or int(row) > 1048576 or int(row) < 1:
                            raise ImportError(['Некорректные координаты ячеек XLSX'])

        try:
            from openpyxl import load_workbook
        except ModuleNotFoundError:
            from xlsx_lite import load_workbook
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except ImportError:
        raise
    except Exception as exc:
        raise ImportError(['Не удалось открыть файл как .xlsx']) from exc
    try:
        sheets = [s for s in wb.sheetnames if s.casefold() == 'лист1']
        if len(sheets) != 1:
            raise ImportError(['В файле должен быть лист «Лист1»'])
        ws = wb[sheets[0]]
        # Ignore stale Excel dimensions; actual row iteration is bounded below.
        if hasattr(ws, 'reset_dimensions'):
            ws.reset_dimensions()
        it = ws.iter_rows(values_only=True)
        head = next(it, ())
        columns, errors = {}, []
        for header in HEADERS:
            matches = [i for i, value in enumerate(head) if norm(value) == norm(header)]
            if len(matches) != 1:
                errors.append('Строка 1: %s столбец «%s»' %
                              ('отсутствует' if not matches else 'повторяется', header))
            else:
                columns[header] = matches[0]
        if errors:
            raise ImportError(errors)
        rows = []
        for line, values in enumerate(it, 2):
            if line > MAX_ROWS + 1:
                raise ImportError(['Строка %d: лимит %d строк превышен' % (line, MAX_ROWS)])
            row = {h: text(values[i]) if i < len(values) else '' for h, i in columns.items()}
            # Additional columns have no effect, including rows containing only extras.
            if not any(row.values()):
                continue
            missing = [h for h in HEADERS if not row[h]]
            if missing:
                errors.append('Строка %d: не заполнено %s' % (line, ', '.join(missing)))
            rows.append((line, row))
        if errors:
            raise ImportError(errors)
        if not rows:
            raise ImportError(['На листе «Лист1» нет сотрудников'])
        return rows
    except ImportError:
        raise
    except Exception as exc:
        raise ImportError(['Не удалось прочитать лист «Лист1»']) from exc
    finally:
        wb.close()


def _rows(tx, sql):
    return [dict(row) for row in tx.exec(sql).fetchall()]


def import_employees(db, raw, user):
    rows = read_rows(raw)
    counts = {'created': 0, 'updated': 0, 'unchanged': 0}
    # Validate against the same locked snapshot we subsequently update. Do not use
    # db.exec/upsert_employee/_audit here: they use a different connection or swallow errors.
    with db.transaction() as tx:
        aliases, banks = defaultdict(set), defaultdict(set)
        for dep in _rows(tx, 'SELECT * FROM departments'):
            for field in ('name', 'full_name', 'short_name'):
                if norm(dep.get(field)):
                    aliases[norm(dep[field])].add(dep['id'])
            ab = dep_abbr(dep)
            if ab:
                banks[ab].add(dep['id'])
        employees = defaultdict(list)
        for emp in _rows(tx, 'SELECT * FROM employees'):
            employees[(norm(emp['name']), emp['department_id'])].append(emp)
        seen, planned, errors = {}, [], []
        for line, row in rows:
            ids = set(aliases.get(norm(row['ТБ']), ()))
            ab = bank_abbr(row['ТБ'])
            if ab:
                ids.update(banks.get(ab, ()))
            direction = DIRECTIONS.get(norm(row['Отдел']))
            if len(ids) != 1:
                errors.append('Строка %d: %s ТБ «%s»' %
                              (line, 'неизвестный' if not ids else 'неоднозначный', row['ТБ']))
            if direction is None:
                errors.append('Строка %d: неизвестный отдел «%s» (ожидается ОАКБ или ОАРБ)' % (line, row['Отдел']))
            if len(ids) != 1 or direction is None:
                continue
            did = next(iter(ids))
            key = (norm(row['ФИО']), did)
            signature = (norm(row['Должность']), direction)
            if key in seen:
                old_line, old_signature = seen[key]
                if signature != old_signature:
                    errors.append('Строка %d: конфликтующий дубль сотрудника из строки %d' % (line, old_line))
                continue
            seen[key] = (line, signature)
            matches = employees.get(key, [])
            if len(matches) > 1:
                errors.append('Строка %d: неоднозначный сотрудник «%s» в ТБ «%s»' % (line, row['ФИО'], row['ТБ']))
                continue
            planned.append((row, did, direction, matches[0] if matches else None))
        if errors:
            raise ImportError(errors)
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        for row, did, direction, emp in planned:
            if emp and norm(emp['role']) == norm(row['Должность']) and (emp['dir_corp'], emp['dir_retail']) == direction:
                counts['unchanged'] += 1
                continue
            eid = emp['id'] if emp else uuid4().hex
            if emp:
                tx.exec('UPDATE employees SET role=?, dir_corp=?, dir_retail=? WHERE id=?',
                        (row['Должность'], *direction, eid))
                kind = 'update'
                counts['updated'] += 1
            else:
                tx.exec('INSERT INTO employees (id,name,role,department_id,dir_corp,dir_retail,created_at) '
                        'VALUES (?,?,?,?,?,?,?)', (eid, row['ФИО'], row['Должность'], did, *direction, now))
                kind = 'create'
                counts['created'] += 1
            tx.exec('INSERT INTO audit_log (ts,user_id,username,kind,entity,entity_id,details) VALUES (?,?,?,?,?,?,?)',
                    (now, user.get('id'), user.get('username', ''), kind, 'employee', eid,
                     json.dumps({'source': 'employee_import', 'name': row['ФИО'], 'department_id': did,
                                 'role': row['Должность'], 'dir_corp': direction[0], 'dir_retail': direction[1]}, ensure_ascii=False)))
    return counts
