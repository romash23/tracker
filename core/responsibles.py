"""П.4 бэклога: «Ответственные» вместо «Куратор ЦА» (core/SPEC.md, раздел «Ответственные»).

Хранение: tasks.curator — склеенная строка «Иванов И., Петрова С.» (разделитель «, »). Старые значения
с «/» или «;» читаются так же. Строка остаётся единственным источником: экспорт, свод и отчёты работают без
переделки, а история карточки видит изменение как обычное поле.

Справочник: ca_staff — сотрудники ЦА (ведёт admin/superadmin во вкладке «Сотрудники → Справочники», группа «ЦА», и в окне
«👤 Ответственные» карты; в задачах как банк-участник и в нагрузке не участвуют — только руководят) + действующие
сотрудники ТБ из employees. Имя вне справочника допустимо только если оно уже было у задачи (например, пришло
из Excel): такая задача показывает ⚠ «нет в справочнике», разбирается кнопками «Добавить» / «Объединить».
«нет» — явное «ответственный не назначен» (как раньше)."""
import re
from datetime import datetime

SEP_RE = re.compile(r'\s*[,;/\n]+\s*')
NONE_WORDS = {'нет', '-', '—', 'не указан', 'не указано', 'не указаны'}
PLACEHOLDERS = {'куратор1', 'куратор2', 'куратор3'}
NAME_MAX = 80
ROLE_MAX = 50
MAX_LEN = 300
JOIN = ', '


def clean_name(s):
    return ' '.join(str(s or '').split())[:NAME_MAX]


def key(s):
    return clean_name(s).lower().replace('ё', 'е')


def split_names(text):
    """Имена по порядку, без пустых и повторов (без учёта регистра и ё)."""
    out, seen = [], set()
    for p in SEP_RE.split(str(text or '')):
        n = clean_name(p)
        k = key(n)
        if not n or k in seen:
            continue
        seen.add(k)
        out.append(n)
    return out


def real_names(text):
    return [n for n in split_names(text) if key(n) not in NONE_WORDS]


def normalize(text):
    """Каноническая строка: имена через «, »; только «нет»/«—» -> «нет»; пусто -> ''."""
    names = split_names(text)
    real = [n for n in names if key(n) not in NONE_WORDS]
    if not real:
        return 'нет' if names else ''
    s = JOIN.join(real)
    if len(s) > MAX_LEN:
        raise ValueError('Слишком много ответственных: не больше %d символов' % MAX_LEN)
    return s


def same(a, b):
    """Один и тот же набор ответственных (порядок и разделители не важны)."""
    return {key(n) for n in real_names(a)} == {key(n) for n in real_names(b)} and \
        bool(split_names(a)) == bool(split_names(b))


# ---------------- справочник ----------------
def ensure(db):
    """Таблица ca_staff. При первом создании заполняется именами из задач (кроме заглушек и сотрудников ТБ)."""
    had = db.query_one("SELECT name FROM sqlite_master WHERE type='table' AND name='ca_staff'")
    db.exec('CREATE TABLE IF NOT EXISTS ca_staff (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, '
            'name_key TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL)')
    try:
        cols = {r['name'] for r in db.query('PRAGMA table_info(ca_staff)')}
        if 'role' not in cols:
            db.exec("ALTER TABLE ca_staff ADD COLUMN role TEXT NOT NULL DEFAULT ''")
    except Exception as e:
        print('[responsibles] ca_staff.role: %s' % e)
    if had:
        return 0
    tb = {key(e['name']) for e in _tb_rows(db)}
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    added, seen = 0, set()
    try:
        rows = db.query("SELECT curator FROM tasks WHERE COALESCE(curator,'')<>''")
    except Exception:
        rows = []
    names = sorted({n for r in rows for n in real_names(r.get('curator'))}, key=lambda s: s.lower())
    for n in names:
        k = key(n)
        if k in seen or k in tb or k in PLACEHOLDERS:
            continue
        seen.add(k)
        db.exec('INSERT OR IGNORE INTO ca_staff (name, name_key, created_at) VALUES (?,?,?)', (n, k, now))
        added += 1
    if added:
        print('[INIT] ca_staff: %d ответственных ЦА из задач' % added)
    return added


def _tb_rows(q):
    try:
        return q.query("SELECT e.name AS name, COALESCE(d.name,'') AS bank FROM employees e "
                       "LEFT JOIN departments d ON d.id=e.department_id WHERE COALESCE(e.fired,0)=0 "
                       "AND COALESCE(e.name,'')<>''")
    except Exception:
        return []


def known(q):
    """key -> {name, src: 'ca'|'tb', bank}. ЦА важнее ТБ при совпадении имени."""
    out = {}
    for e in _tb_rows(q):
        n = clean_name(e['name'])
        if n:
            out.setdefault(key(n), {'name': n, 'src': 'tb', 'bank': e.get('bank') or ''})
    for r in q.query('SELECT * FROM ca_staff ORDER BY name COLLATE NOCASE'):
        out[key(r['name'])] = {'name': r['name'], 'src': 'ca', 'bank': '', 'id': r['id'], 'role': r.get('role') or ''}
    return out


def unknown_in(q, text, kn=None):
    kn = known(q) if kn is None else kn
    return [n for n in real_names(text) if key(n) not in kn]


def check_save(q, new_text, old_text='', required=True):
    """Нормализует значение для записи. Имена вне справочника — только те, что уже были у задачи."""
    v = normalize(new_text)
    if required and not v:
        raise ValueError('Укажите ответственных (или «нет»)')
    old = {key(n) for n in real_names(old_text)}
    bad = [n for n in unknown_in(q, v) if key(n) not in old]
    if bad:
        raise ValueError('«%s» нет в справочнике ответственных — выберите из списка или добавьте в «👤 Ответственные» карты'
                         % bad[0])
    return v


def replace_name(text, src_key, target):
    """Заменить имя src_key на target (без повторов). (новая строка, изменилось ли)."""
    names, out, seen, changed = split_names(text), [], set(), False
    for n in names:
        if key(n) == src_key:
            n, changed = target, True
        k = key(n)
        if k in seen:
            continue
        seen.add(k)
        out.append(n)
    if not changed:
        return text, False
    return normalize(JOIN.join(out)), True


def directory(q):
    kn = known(q)
    tasks = q.query("SELECT id, name, curator, status FROM tasks WHERE COALESCE(curator,'')<>''")
    use, unk = {}, {}
    for t in tasks:
        for n in real_names(t.get('curator')):
            k = key(n)
            if k in kn:
                use[k] = use.get(k, 0) + 1
            else:
                u = unk.setdefault(k, {'name': n, 'tasks': []})
                u['tasks'].append({'id': t['id'], 'name': t.get('name') or '', 'status': t.get('status') or ''})
    ca = [{'id': v['id'], 'name': v['name'], 'role': v.get('role') or '', 'tasks': use.get(k, 0)}
          for k, v in kn.items() if v['src'] == 'ca']
    tb = [{'name': v['name'], 'bank': v['bank'], 'tasks': use.get(k, 0)} for k, v in kn.items() if v['src'] == 'tb']
    ca.sort(key=lambda x: x['name'].lower())
    tb.sort(key=lambda x: (x['bank'].lower(), x['name'].lower()))
    un = sorted(unk.values(), key=lambda x: (-len(x['tasks']), x['name'].lower()))
    return {'ca': ca, 'tb': tb, 'unknown': un}


def ca_staff(q):
    """Сотрудники ЦА для вкладки «Справочники»: [{id, name, role, tasks}] (tasks — в скольких задачах ответственный)."""
    return directory(q)['ca']


def clean_role(s):
    return ' '.join(str(s or '').split())[:ROLE_MAX]


def _retag_tasks(raw, src_key, target, on_change):
    n = 0
    for t in [dict(r) for r in raw.exec("SELECT id, name, curator FROM tasks WHERE COALESCE(curator,'')<>''").fetchall()]:
        if src_key not in {key(x) for x in split_names(t['curator'])}:
            continue
        new, ch = replace_name(t['curator'], src_key, target)
        if ch and new != t['curator']:
            raw.exec('UPDATE tasks SET curator=? WHERE id=?', (new, t['id']))
            on_change(t, t['curator'], new)
            n += 1
    return n


def apply_action(db, body, on_change):
    """Мутации справочника (admin/superadmin). body.action:
       add {name} · rename {id, name} · delete {id} · resolve_add {source} · merge {source, target}.
    on_change(task, old, new) — для истории задач. Всё в одной транзакции."""
    act = str((body or {}).get('action') or '')
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    with db.transaction() as raw:
        tx = _Q(raw)
        kn = known(tx)
        if act in ('add', 'resolve_add'):
            n = clean_name(body.get('name') if act == 'add' else body.get('source'))
            if not n or key(n) in NONE_WORDS:
                raise ValueError('Введите имя сотрудника')
            if key(n) in kn:
                raise ValueError('«%s» уже есть в справочнике%s' % (kn[key(n)]['name'], ' (сотрудник ТБ)' if kn[key(n)]['src'] == 'tb' else ''))
            raw.exec('INSERT INTO ca_staff (name, name_key, created_at, role) VALUES (?,?,?,?)',
                     (n, key(n), now, clean_role(body.get('role')) if act == 'add' else ''))
            return {'action': act, 'name': n, 'tasks': 0}
        if act == 'rename':
            row = tx.query_one('SELECT * FROM ca_staff WHERE id=?', (_int(body.get('id')),))
            if not row:
                raise LookupError('Сотрудник не найден — обновите окно')
            n = clean_name(body.get('name'))
            if not n or key(n) in NONE_WORDS:
                raise ValueError('Введите имя сотрудника')
            if key(n) in kn and key(n) != row['name_key']:
                raise ValueError('«%s» уже есть в справочнике — используйте «Объединить»' % kn[key(n)]['name'])
            raw.exec('UPDATE ca_staff SET name=?, name_key=? WHERE id=?', (n, key(n), row['id']))
            if 'role' in body:
                raw.exec('UPDATE ca_staff SET role=? WHERE id=?', (clean_role(body.get('role')), row['id']))
            cnt = _retag_tasks(raw, row['name_key'], n, on_change) if n != row['name'] else 0
            return {'action': act, 'name': n, 'tasks': cnt}
        if act == 'delete':
            row = tx.query_one('SELECT * FROM ca_staff WHERE id=?', (_int(body.get('id')),))
            if not row:
                raise LookupError('Сотрудник не найден — обновите окно')
            used = [t for t in tx.query("SELECT curator FROM tasks WHERE COALESCE(curator,'')<>''")
                    if row['name_key'] in {key(x) for x in split_names(t['curator'])}]
            if used:
                raise ValueError('«%s» указан ответственным в %d задачах — удалить нельзя. Объедините его с другим '
                                 'сотрудником или замените в задачах' % (row['name'], len(used)))
            raw.exec('DELETE FROM ca_staff WHERE id=?', (row['id'],))
            return {'action': act, 'name': row['name'], 'tasks': 0}
        if act == 'merge':
            src = clean_name(body.get('source'))
            tgt = kn.get(key(body.get('target')))
            if not src:
                raise ValueError('Не указано, кого объединять')
            if not tgt:
                raise ValueError('Выберите сотрудника из справочника, с которым объединить')
            if key(src) == key(tgt['name']):
                raise ValueError('Нельзя объединить сотрудника с самим собой')
            sk = key(src)
            if sk in kn and kn[sk]['src'] == 'tb':
                raise ValueError('Сотрудники ТБ ведутся в справочнике сотрудников ТБ')
            cnt = _retag_tasks(raw, sk, tgt['name'], on_change)
            if sk in kn and kn[sk]['src'] == 'ca':
                raw.exec('DELETE FROM ca_staff WHERE name_key=?', (sk,))
            return {'action': act, 'name': src, 'target': tgt['name'], 'tasks': cnt}
    raise ValueError('action: add, rename, delete, resolve_add или merge')


def _int(v):
    try:
        return int(v)
    except Exception:
        return 0


class _Q:
    def __init__(self, raw):
        self.raw = raw

    def query(self, sql, params=()):
        return [dict(r) for r in self.raw.exec(sql, params).fetchall()]

    def query_one(self, sql, params=()):
        r = self.raw.exec(sql, params).fetchone()
        return dict(r) if r else None


def register(app, db, login_required, current_user, on_change_factory):
    from flask import jsonify, request
    ensure(db)

    @app.route('/api/tracker/responsibles', methods=['GET'])
    @login_required
    def api_responsibles():
        u = current_user(db) or {}
        d = directory(db)
        if u.get('role') not in ('admin', 'superadmin'):
            d['unknown'] = [{'name': x['name'], 'tasks': []} for x in d['unknown']]
        d['can_edit'] = u.get('role') in ('admin', 'superadmin')
        return jsonify(dict(d, ok=True))

    @app.route('/api/tracker/responsibles', methods=['POST'])
    @login_required
    def api_responsibles_edit():
        u = current_user(db) or {}
        if u.get('role') not in ('admin', 'superadmin'):
            return jsonify({'ok': False, 'error': 'Справочник ответственных ведёт администратор'}), 403
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({'ok': False, 'error': 'Нужен объект с полем action'}), 400
        changed = []
        try:
            res = apply_action(db, body, lambda t, a, b: changed.append((t, a, b)))
        except LookupError as e:
            return jsonify({'ok': False, 'error': str(e)}), 404
        except ValueError as e:
            return jsonify({'ok': False, 'error': str(e)}), 400
        on_change_factory(u, res, changed)
        return jsonify(dict(directory(db), ok=True, result=res, can_edit=True))
