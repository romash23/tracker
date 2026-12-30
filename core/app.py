"""Standalone-приложение трекера задач. Flask + SQLite + пользователи + аудит + плагины."""
import os
import contextlib
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import json
import math
import secrets
import mimetypes as _mimetypes
import traceback
from pathlib import Path
from datetime import datetime, date, timedelta
from calendar import monthrange

# Windows-registry может отдавать .js как text/plain — браузер отказывается исполнять
# (Chrome: 'Refused to execute script ... MIME type text/plain is not executable')
_mimetypes.add_type('application/javascript', '.js')
_mimetypes.add_type('application/javascript', '.mjs')
_mimetypes.add_type('text/css', '.css')
_mimetypes.add_type('image/svg+xml', '.svg')

from flask import (Flask, render_template, request, jsonify, session,
                   redirect, url_for, g)

from db import TrackerDB
from auth import (PERMISSION_GROUPS, ALL_PERMISSIONS, DEFAULT_USER_PERMISSIONS,
                  GUEST_ROLE, GUEST_PERMISSIONS, APPROVAL_PERMISSIONS, default_permissions_for,
                  user_has, effective_permissions,
                  hash_kody, verify_kody,
                  login_user, logout_user, current_user, ensure_csrf, check_csrf,
                  login_required, permission_required, is_admin_role)
from plugins_loader import load_plugins, HookRegistry
import single_tab
import responsibles


BASE_DIR = Path(__file__).parent
# === build v1.0.4 ===
CONFIG_PATH = BASE_DIR / 'config.json'
RELEASE_PATH = BASE_DIR / 'release.json'


def _read_release_version():
    """Версия копии из core/release.json или None (запуск из git, без релиза)."""
    try:
        v = str(json.loads(RELEASE_PATH.read_text(encoding='utf-8')).get('version') or '').strip()
        return v or None
    except Exception:
        return None


def _vtuple(v):
    import re as _re
    return tuple(int(x) for x in _re.findall(r'\d+', str(v or '')))

STATUS_LABELS = {
    'planned':     '📝 Запланировано',
    'in_progress': '🔵 В работе',
    'done':        '✅ Готово',
    'blocked':     '🔴 Заблокировано',
}
TASK_STATUS_LABELS = {
    'planning':  'Планирование',
    'approved':  'Утверждена',
    'active':    'Активна',
    'done':      'Завершена',
    'cancelled': 'Отменена',
}
ABSENCE_TYPES = {
    'vacation':      '🌞 Отпуск',
    'sick_leave':    '🤒 Больничный',
    'business_trip': '✈️ Командировка',
    'remote':        '🏠 Удаленка',
    'other':         '📝 Другое',
}
WORK_WEEKDAYS = {0, 1, 2, 3, 4}
EXEMPT_ROLES_MARKERS = ('начальник отдела', 'head of department', 'руководитель отдела')

EMOJI_LIST = list('🚀📋💼📊📈🎯🔧⚙️💡🔍📝✏️📁📂🗂️📌📍🔖🏷️📎🔗📅📆⏰⌛⏳👥👤🤝💬📞📧✉️📨📩📤📥📦💻🖥️⌨️💾📱☎️🖨️🧪🧬🔬🎨🎬📷📺🎵🎧🎤🏆🏅🎖️🎁🎉✨⭐🌟💫⚡🔥💥❄️☀️⚠️❗❓✅❌➕➖✔️🔄🔁🟢🟡🔴🔵🟣⚫⚪')
PALETTE = ['#f5d76e', '#f39c12', '#e74c3c', '#e91e63', '#9b59b6', '#673ab7',
           '#3f51b5', '#2196f3', '#00bcd4', '#009688', '#4caf50', '#8bc34a',
           '#ff5722', '#795548', '#607d8b', '#34495e', '#7a9ab5', '#2ecc71']

DEFAULT_TAG_PRESETS = ['one-time', 'pereodic', 'dopoln']

_RU_HOLIDAYS = [
    ('01-01', 'Новый год'), ('01-02', 'Новогодние каникулы'),
    ('01-03', 'Новогодние каникулы'), ('01-04', 'Новогодние каникулы'),
    ('01-05', 'Новогодние каникулы'), ('01-06', 'Новогодние каникулы'),
    ('01-07', 'Рождество Христово'), ('01-08', 'Новогодние каникулы'),
    ('02-23', 'День защитника Отечества'), ('03-08', 'Международный женский день'),
    ('05-01', 'Праздник Весны и Труда'), ('05-09', 'День Победы'),
    ('06-12', 'День России'), ('11-04', 'День народного единства'),
]

_TRANSLIT = {
    'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'e',
    'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm',
    'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
    'ф': 'f', 'х': 'h', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'sch',
    'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya',
}


def _translit_username(name):
    out = []
    for ch in str(name or '').strip().lower():
        if ch.isascii() and ch.isalnum():
            out.append(ch)
        elif ch in _TRANSLIT:
            out.append(_TRANSLIT[ch])
        elif ch in (' ', '-', '_', '.'):
            out.append('_')
    s = ''.join(out).strip('_')
    return (s or 'user')[:32]


def _valid_date(s):
    try:
        datetime.strptime(str(s), '%Y-%m-%d')
        return True
    except Exception:
        return False


def _parse_ym(ym):
    try:
        y, m = ym.split('-')
        return int(y), int(m)
    except Exception:
        t = date.today()
        return t.year, t.month


def _slugify(name):
    s = str(name or '').strip().lower()
    out = []
    for ch in s:
        if ch.isascii() and ch.isalnum():
            out.append(ch)
        elif ch in (' ', '-', '_', '.'):
            out.append('_')
    return (''.join(out).strip('_') or 'item')[:40]


def _in_vacation(emp, dk):
    if not emp:
        return False
    for v in emp.get('vacations', []) or []:
        if v.get('type') == 'remote':
            continue
        f, t = v.get('from', ''), v.get('to', '')
        if f and t and f <= dk <= t:
            return True
    return False


def _is_remote(emp, dk):
    if not emp:
        return False
    for v in emp.get('vacations', []) or []:
        if v.get('type') != 'remote':
            continue
        f, t = v.get('from', ''), v.get('to', '')
        if f and t and f <= dk <= t:
            return True
    return False


def _absence_type(emp, dk):
    if not emp:
        return ''
    for v in emp.get('vacations', []) or []:
        f, t = v.get('from', ''), v.get('to', '')
        if f and t and f <= dk <= t:
            return v.get('type', 'vacation') or 'vacation'
    return ''


def _is_active_on(emp, dk):
    if not emp:
        return False
    # PATCH v1.0.3: учитываем дату выхода на работу — до неё сотрудник неактивен
    hired = (emp.get('hired_date') or '').strip()
    if hired and dk < hired:
        return False
    if emp.get('fired') and emp.get('fired_date'):
        return dk < emp['fired_date']
    return True


def _is_dept_head(emp):
    if not emp:
        return False
    role = (emp.get('role') or '').strip().lower()
    if not role:
        return False
    return any(m in role for m in EXEMPT_ROLES_MARKERS)


def _is_overdue(task, today):
    if not task:
        return False
    dl = task.get('deadline', '')
    st = task.get('status', 'active')
    return bool(dl) and dl < today and st not in ('done', 'archived')


def _completion_kind(task):
    if not task:
        return ''
    if task.get('status') not in ('done', 'archived'):
        return ''
    ca = (task.get('completed_at') or '')[:10]
    dl = task.get('deadline') or ''
    if not ca or not dl:
        return ''
    return 'early' if ca < dl else ('late' if ca > dl else 'on_time')


# Кэш: id(list) -> { (emp_id,task_id): 'YYYY-MM-DD' }
_LAST_DONE_CACHE = {}


def _last_done_map(logs):
    """Один проход по logs -> dict {(emp_id,task_id): max_date}.
    Кэш по id() списка: в рамках одного запроса data['log'] — один и тот же объект."""
    key = id(logs)
    hit = _LAST_DONE_CACHE.get(key)
    if hit is not None and hit[0] is logs:
        return hit[1]
    m = {}
    for l in logs:
        if l.get('status') != 'done':
            continue
        eid = l.get('employee_id')
        tid = l.get('task_id')
        d = l.get('date') or ''
        if not eid or not tid or not d:
            continue
        k = (eid, tid)
        prev = m.get(k)
        if prev is None or d > prev:
            m[k] = d
    if len(_LAST_DONE_CACHE) > 8:
        _LAST_DONE_CACHE.clear()
    _LAST_DONE_CACHE[key] = (logs, m)
    return m


def _emp_last_done_date(logs, emp_id, task_id):
    return _last_done_map(logs).get((emp_id, task_id), '')


def _emp_closed_task(logs, emp_id, task_id):
    return bool(_emp_last_done_date(logs, emp_id, task_id))


def _emp_completion_kind(task, logs, emp_id):
    if not task:
        return ''
    ca = _emp_last_done_date(logs, emp_id, task['id'])
    dl = task.get('deadline') or ''
    if not ca or not dl:
        return ''
    return 'early' if ca < dl else ('late' if ca > dl else 'on_time')


def _emp_days_delta(task, logs, emp_id):
    if not task:
        return None
    ca = _emp_last_done_date(logs, emp_id, task['id'])
    dl = task.get('deadline') or ''
    if not ca or not dl:
        return None
    try:
        return (datetime.strptime(ca, '%Y-%m-%d').date()
                - datetime.strptime(dl, '%Y-%m-%d').date()).days
    except Exception:
        return None


def _emp_is_overdue(task, logs, emp_id, today):
    if not task:
        return False
    st = task.get('status', 'active')
    if st in ('archived', 'done'):
        return False
    dl = task.get('deadline') or ''
    if not dl or dl >= today:
        return False
    if _emp_closed_task(logs, emp_id, task['id']):
        return False
    return True


def _emp_done_task(task, logs, emp_id):
    if not task:
        return False
    if task.get('status') in ('done', 'archived'):
        return True
    return _emp_closed_task(logs, emp_id, task['id'])


def _task_matches_dept(task, dept_id, dept_emp_ids):
    if not dept_id:
        return True
    if dept_id in (task.get('department_ids') or []):
        return True
    if not task.get('department_ids'):
        for a in task.get('assignees', []) or []:
            if a in dept_emp_ids:
                return True
    return False


def _task_in_period(task, date_from, date_to, today):
    if not task:
        return False
    if _is_overdue(task, today):
        return True
    start = task.get('start_date') or '1900-01-01'
    end = task.get('deadline') or today
    if not _valid_date(start):
        start = '1900-01-01'
    if not _valid_date(end):
        end = today
    return (start <= date_to) and (end >= date_from)


def _calc_coverage(task, emp, logs, today_d):
    if not task:
        return 0, 0, 0
    ts = None
    for src in (task.get('start_date'), (task.get('created_at') or '')[:10]):
        if src and _valid_date(src):
            try:
                ts = datetime.strptime(src, '%Y-%m-%d').date()
                break
            except Exception:
                pass
    if ts is None:
        ts = today_d
    te = None
    if task.get('deadline') and _valid_date(task['deadline']):
        try:
            te = datetime.strptime(task['deadline'], '%Y-%m-%d').date()
        except Exception:
            te = None
    if te is None:
        te = today_d
    if te > today_d:
        te = today_d
    if emp and emp.get('fired') and emp.get('fired_date') and _valid_date(emp['fired_date']):
        fd = datetime.strptime(emp['fired_date'], '%Y-%m-%d').date()
        if fd < te:
            te = fd
    if ts > te:
        return 0, 0, 0
    active_dates = set()
    for l in logs:
        dk = l.get('date', '')
        try:
            h = float(l.get('hours', 0) or 0)
        except Exception:
            h = 0
        if h > 0 and _valid_date(dk):
            active_dates.add(dk)
    possible = 0
    cur = ts
    while cur <= te:
        if cur.weekday() in WORK_WEEKDAYS:
            dk = cur.strftime('%Y-%m-%d')
            if (emp is None or not _in_vacation(emp, dk)) and \
               (emp is None or _is_active_on(emp, dk)):
                possible += 1
        cur += timedelta(days=1)
    cov = round(100 * len(active_dates) / possible) if possible else 0
    return len(active_dates), possible, cov


def _day_meta(all_days, holidays_map, today):
    out = {}
    for dk in all_days:
        try:
            wd = datetime.strptime(dk, '%Y-%m-%d').weekday()
        except Exception:
            wd = 0
        is_wknd = wd >= 5
        is_hol = dk in holidays_map
        out[dk] = {
            'date': dk, 'weekday': wd,
            'is_weekend': is_wknd, 'is_holiday': bool(is_hol),
            'holiday_name': holidays_map.get(dk, ''),
            'is_today': dk == today,
            'is_workday': not (is_wknd or is_hol),
        }
    return out


def _team_filter_emp_ids(data, team_id):
    if not team_id:
        return None
    tm = next((x for x in (data.get('teams') or []) if x.get('id') == team_id), None)
    if tm is None:
        return set()
    s = set()
    if tm.get('manager_id'):
        s.add(tm['manager_id'])
    for m in tm.get('member_ids') or []:
        if m:
            s.add(m)
    return s


def _actor_is_manager_of(db, actor_user, employee_id):
    """True если actor — manager команды сотрудника, head его отдела или admin."""
    if not actor_user or not employee_id:
        return False
    if (actor_user.get('role') or '') in ('admin', 'superadmin'):
        return True
    actor_eid = (actor_user.get('employee_id') or '').strip()
    if not actor_eid:
        return False
    try:
        emp = db.query_one('SELECT department_id FROM employees WHERE id=?', (employee_id,))
        dept_id = (emp or {}).get('department_id') or ''
        if dept_id:
            dept = db.query_one('SELECT head_employee_id FROM departments WHERE id=?', (dept_id,))
            if ((dept or {}).get('head_employee_id') or '') == actor_eid:
                return True
        for r in db.query('SELECT id, manager_id FROM teams'):
            mgr = (r.get('manager_id') or '').strip()
            if mgr != actor_eid:
                continue
            if mgr == employee_id:
                return True
            m = db.query_one(
                'SELECT 1 FROM team_members WHERE team_id=? AND employee_id=? LIMIT 1',
                (r['id'], employee_id),
            )
            if m:
                return True
    except Exception as e:
        print(f'[notify] actor_is_manager failed: {e}')
    return False


def _find_notification_recipients(db, employee_id, exclude_user_id=None, actor_user=None, event_kind='task_done'):
    """Вертикаль вверх: manager команды + head отдела.
    Admin — только fallback, если вертикали нет."""
    recipients = set()
    vertical = set()
    try:
        actor_eid = ((actor_user or {}).get('employee_id') or '').strip()
        actor_is_admin = ((actor_user or {}).get('role') or '') in ('admin', 'superadmin')
        emp = db.query_one('SELECT department_id FROM employees WHERE id=?', (employee_id,))
        dept_id = (emp or {}).get('department_id') or ''
        head_eid = ''
        if dept_id:
            dept = db.query_one('SELECT head_employee_id FROM departments WHERE id=?', (dept_id,))
            head_eid = (dept or {}).get('head_employee_id') or ''
            if head_eid and head_eid != actor_eid:
                hu = db.query_one('SELECT id FROM users WHERE employee_id=? AND is_active=1', (head_eid,))
                if hu:
                    vertical.add(hu['id'])
        for r in db.query('SELECT id, manager_id FROM teams'):
            mgr = (r.get('manager_id') or '').strip()
            if not mgr or mgr == actor_eid:
                continue
            is_member = False
            if mgr == employee_id:
                is_member = True
            else:
                m = db.query_one(
                    'SELECT 1 FROM team_members WHERE team_id=? AND employee_id=? LIMIT 1',
                    (r['id'], employee_id),
                )
                is_member = bool(m)
            if not is_member:
                continue
            mu = db.query_one('SELECT id FROM users WHERE employee_id=? AND is_active=1', (mgr,))
            if mu:
                vertical.add(mu['id'])
        actor_is_boss = _actor_is_manager_of(db, actor_user, employee_id) if actor_user else False
        if actor_is_boss:
            recipients |= vertical
            if actor_is_admin or (actor_eid and actor_eid == head_eid):
                for u in db.query("SELECT id FROM users WHERE role IN ('admin','superadmin') AND is_active=1"):
                    recipients.add(u['id'])
        else:
            recipients |= vertical
            if not recipients:
                for u in db.query("SELECT id FROM users WHERE role IN ('admin','superadmin') AND is_active=1"):
                    recipients.add(u['id'])
    except Exception as e:
        print(f'[notify] recipients failed: {e}')
    if exclude_user_id is not None:
        recipients.discard(exclude_user_id)
    return list(recipients)


def _notif_dedup(db, kind, task_id, employee_id, hours=24):
    try:
        row = db.query_one(
            'SELECT id FROM notifications WHERE kind=? AND task_id=? AND employee_id=? '
            "AND ts >= datetime('now', ?) ORDER BY id DESC LIMIT 1",
            (kind, task_id or '', employee_id or '', f'-{int(hours)} hours'),
        )
        return bool(row)
    except Exception:
        return False


def _notify_task_done(db, task_id, employee_id, from_user):
    try:
        from_uid = (from_user or {}).get('id')
        is_boss = _actor_is_manager_of(db, from_user, employee_id)
        recipients = _find_notification_recipients(
            db, employee_id, exclude_user_id=from_uid,
            actor_user=from_user, event_kind='task_done',
        )
        if not recipients:
            return
        if _notif_dedup(db, 'task_done', task_id, employee_id):
            return
        emp = db.query_one('SELECT name FROM employees WHERE id=?', (employee_id,))
        emp_name = (emp or {}).get('name', employee_id)
        t = db.query_one('SELECT name, icon FROM tasks WHERE id=?', (task_id,))
        task_name = (t or {}).get('name', task_id)
        task_icon = (t or {}).get('icon', '📋')
        if is_boss:
            msg = f'{task_icon} {emp_name}: задача закрыта руководителем — {task_name}'
        else:
            msg = f'{task_icon} {emp_name} закрыл задачу: {task_name}'
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        init_status = 'info' if is_boss else 'new'
        with db.transaction() as tx:
            for uid in recipients:
                tx.exec(
                    'INSERT INTO notifications (ts, to_user_id, from_user_id, from_username, kind, task_id, employee_id, message, status) '
                    'VALUES (?,?,?,?,?,?,?,?,?)',
                    (now, uid, from_uid, (from_user or {}).get('username', ''),
                     'task_done', task_id, employee_id, msg, init_status),
                )
    except Exception as e:
        print(f'[notify] task_done failed: {e}')


def _notify_task_created(db, task_id, from_user):
    """Уведомление по вертикали о создании задачи (без confirm)."""
    try:
        from_uid = (from_user or {}).get('id')
        actor_eid = (from_user or {}).get('employee_id') or ''
        t = db.query_one('SELECT name, icon FROM tasks WHERE id=?', (task_id,))
        if not t:
            return
        assignees = []
        try:
            for r in db.query('SELECT employee_id FROM task_assignees WHERE task_id=?', (task_id,)):
                if r.get('employee_id'):
                    assignees.append(r['employee_id'])
        except Exception:
            pass
        anchor_eid = actor_eid or (assignees[0] if assignees else '')
        if not anchor_eid:
            recipients = set()
            for u in db.query("SELECT id FROM users WHERE role IN ('admin','superadmin') AND is_active=1"):
                recipients.add(u['id'])
            if from_uid is not None:
                recipients.discard(from_uid)
        else:
            recipients = set(_find_notification_recipients(
                db, anchor_eid, exclude_user_id=from_uid,
                actor_user=from_user, event_kind='task_created',
            ))
        if not recipients:
            return
        if _notif_dedup(db, 'task_created', task_id, anchor_eid or ''):
            return
        who = (from_user or {}).get('display_name') or (from_user or {}).get('username') or 'пользователь'
        if actor_eid:
            emp = db.query_one('SELECT name FROM employees WHERE id=?', (actor_eid,))
            if emp and emp.get('name'):
                who = emp['name']
        task_name = t.get('name', task_id)
        task_icon = t.get('icon', '📋')
        msg = f'{task_icon} {who} создал задачу: {task_name}'
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        with db.transaction() as tx:
            for uid in recipients:
                tx.exec(
                    'INSERT INTO notifications (ts, to_user_id, from_user_id, from_username, kind, task_id, employee_id, message, status) '
                    'VALUES (?,?,?,?,?,?,?,?,?)',
                    (now, uid, from_uid, (from_user or {}).get('username', ''),
                     'task_created', task_id, anchor_eid or '', msg, 'info'),
                )
    except Exception as e:
        print(f'[notify] task_created failed: {e}')


def _audit_details_json(details):
    """JSON деталей аудита без обрезки посередине (иначе он не парсится)."""
    s = json.dumps(details or {}, ensure_ascii=False)
    if len(s) > 8000:
        d = dict(details or {})
        ch = d.get('changes')
        if isinstance(ch, list):
            d['changes'] = [{k: (v[:60] if isinstance(v, str) else v) for k, v in c.items()} for c in ch][:40]
        s = json.dumps(d, ensure_ascii=False)
        if len(s) > 8000:
            s = json.dumps({'truncated': True, 'name': (details or {}).get('name', '')}, ensure_ascii=False)
    return s


# Карта проверок: КМ, тип проверки, номер итогового документа (свободный текст, без шаблона)
import re as _re_km
_KM_RE = _re_km.compile(r'^\d{2}-\d{5}$')
AUDIT_TYPES = ('АП', 'Доп. активность в рамках кармана', 'ЦК', 'Прочее')
FINAL_DOC_NO_MAX = 100

# Автоматическое определение типа из вида задачи + подвида.
# Сервер всегда использует этот словарь: клиентское поле task_audit_type игнорируется.
_SUBKIND_AUDIT_TYPE = {
    'audit':       'АП',
    'audit_extra': 'Доп. активность в рамках кармана',
    'ck':          'ЦК',
    'other':       'Прочее',
}


# PATCH task-history: снимок и дифф карточки проверки для хронологии
_TASK_HIST_FIELDS = ['name', 'status', 'curator', 'lead_department', 'lead_employee', 'task_type',
                     'pocket', 'task_kind', 'icon', 'start_date', 'deadline', 'is_urgent',
                     'load_coef', 'description', 'folder', 'parent_task_id', 'other_subkind',
                     'periods_json', 'km', 'audit_type', 'final_doc_no']


def _task_snapshot(db, task_id):
    if not task_id:
        return None
    try:
        row = db.query_one('SELECT * FROM tasks WHERE id=?', (task_id,))
        if not row:
            return None
        snap = {k: ('' if row.get(k) is None else row.get(k)) for k in _TASK_HIST_FIELDS}
        snap['stages'] = {k[6:-6]: (row.get(k) or '') for k in list(row.keys())
                          if k.startswith('stage_') and k.endswith('_start')}
        snap['department_ids'] = sorted(r['department_id'] for r in db.query(
            'SELECT department_id FROM task_departments WHERE task_id=?', (task_id,)))
        snap['assignees'] = sorted(r['employee_id'] for r in db.query(
            'SELECT employee_id FROM task_assignees WHERE task_id=?', (task_id,)))
        return snap
    except Exception as e:
        print(f'[task_history] snapshot failed: {e}')
        return None


def _task_diff(old, new):
    if not old or not new:
        return []
    ch = []
    for k in _TASK_HIST_FIELDS:
        a, b = str(old.get(k, '') or ''), str(new.get(k, '') or '')
        if a != b:
            if k == 'description':
                a, b = a[:120], b[:120]
            ch.append({'field': k, 'from': a, 'to': b})
    for k in ('department_ids', 'assignees'):
        a, b = set(old.get(k) or []), set(new.get(k) or [])
        if a != b:
            ch.append({'field': k, 'added': sorted(b - a), 'removed': sorted(a - b)})
    sa, sb = old.get('stages') or {}, new.get('stages') or {}
    for k in sorted(set(sa) | set(sb)):
        if (sa.get(k) or '') != (sb.get(k) or ''):
            ch.append({'field': 'stage', 'stage': k, 'from': sa.get(k) or '', 'to': sb.get(k) or ''})
    return ch


# П.1 бэклога: правка ячеек «Карты проверок» как в Excel (черновик в браузере, одно сохранение).
# Руководитель, участники и тип меняются только в карточке: от них зависят нагрузка и вид задачи.
MAP_INLINE_FIELDS = ('name', 'folder', 'km', 'final_doc_no', 'pocket', 'curator', 'task_type')


class MapFieldsConflict(Exception):
    """Поле изменили между чтением карты и сохранением (409)."""


def _map_inline_value(field, value):
    if value is None:
        value = ''
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError('Некорректное значение поля «%s»' % field)
    v = str(value)
    if field == 'name':
        v = v.strip()[:200]
        if not v:
            raise ValueError('Название проверки не может быть пустым')
    elif field == 'folder':
        v = '\n'.join(l.strip() for l in v.replace('\r', '').split('\n') if l.strip())[:2000]
    elif field == 'km':
        v = v.strip()
        if v and not _KM_RE.match(v):
            raise ValueError('КМ должен быть в формате XX-XXXXX, где X — цифра')
    elif field == 'final_doc_no':
        v = ' '.join(v.split())[:FINAL_DOC_NO_MAX]
    elif field == 'pocket':
        v = v.strip()[:200]
    elif field == 'curator':   # п.4: «Ответственные» — несколько имён через «, », проверка справочника в batch
        v = responsibles.normalize(v)
        if not v:
            raise ValueError('Укажите ответственных')
    elif field == 'task_type':   # п.59: направление К/Р/КР/РК или пусто, как в карточке
        from directions import TASK_TYPES as _dir_types, norm_task_type as _dir_norm
        s = v.strip()
        v = s if s in _dir_types else _dir_norm(s)
        if s and not v:
            raise ValueError('Неизвестное направление «%s»' % s[:40])
    return v


def _folder_dated(old, new):
    """Как в карточке: новые строки «Комментария» без даты получают префикс «ДД.ММ.ГГГГ — »."""
    old_lines = set(l.strip() for l in str(old or '').splitlines() if l.strip())
    today_ru = datetime.now().strftime('%d.%m.%Y')
    out = []
    for ln in str(new or '').splitlines():
        st = ln.strip()
        if st and st not in old_lines and not _re_km.match(r'^\d{2}\.\d{2}\.\d{4}', st):
            st = '%s — %s' % (today_ru, st)
        if st:
            out.append(st)
    return '\n'.join(out)[:2000]


class _TxQ:
    def __init__(self, tx):
        self.exec = tx.exec

    def query(self, sql, params=()):
        return [dict(r) for r in self.exec(sql, params).fetchall()]

    def query_one(self, sql, params=()):
        row = self.exec(sql, params).fetchone()
        return dict(row) if row is not None else None


def map_fields_batch(db, items, raw_tx=None):
    """items: [{task_id, fields: {поле: значение}, expected: {поле: значение, которое видел пользователь}}].
    Всё или ничего: ошибка проверки -> ValueError (400), чужая правка -> MapFieldsConflict (409).
    Возвращает [(task_id, название, список изменений для хронологии, новые значения полей)]."""
    if not isinstance(items, list) or not items:
        raise ValueError('Нет изменений для сохранения')
    if len(items) > 500:
        raise ValueError('Слишком много строк в одном сохранении (не более 500)')
    prepared, seen = [], set()
    for it in items:
        if not isinstance(it, dict) or not isinstance(it.get('fields'), dict) or not isinstance(it.get('expected'), dict):
            raise ValueError('Нужны task_id, fields и expected')
        tid = it.get('task_id')
        if not isinstance(tid, str) or not tid.strip() or tid != tid.strip() or tid in seen:
            raise ValueError('Некорректный или повторный task_id')
        seen.add(tid)
        fields, exp = it['fields'], it['expected']
        if not fields:
            raise ValueError('Нет изменений для сохранения')
        bad = [k for k in fields if k not in MAP_INLINE_FIELDS]
        if bad:
            raise ValueError('Поле «%s» в карте не редактируется — измените его в карточке проверки' % str(bad[0])[:40])
        if set(fields) - set(exp):
            raise ValueError('Для каждого поля нужно значение до правки (expected)')
        prepared.append((tid, {k: _map_inline_value(k, v) for k, v in fields.items()},
                         {k: '' if exp[k] is None else str(exp[k]) for k in fields}))
    done = []
    # п.14: raw_tx — внешняя транзакция общего «Сохранить» карты (правки ячеек + нагрузка ТБ одним коммитом)
    with (contextlib.nullcontext(raw_tx) if raw_tx is not None else db.transaction()) as raw:
        tx = _TxQ(raw)
        for tid, new, exp in prepared:
            row = tx.query_one('SELECT * FROM tasks WHERE id=?', (tid,))
            if not row:
                raise MapFieldsConflict('Проверка не найдена (возможно, удалена) — обновите карту')
            title = row.get('name') or tid
            for k, v in exp.items():
                if str(row.get(k) or '') != v:
                    raise MapFieldsConflict('«%s»: поле уже изменено другим пользователем — обновите карту' % title)
            is_audit = (row.get('task_kind') or 'audit') != 'other'
            if not is_audit and any(new.get(k) for k in ('km', 'final_doc_no')):
                raise ValueError('«%s»: КМ и итоговый документ есть только у аудиторских проверок' % title)
            if 'folder' in new:
                new['folder'] = _folder_dated(row.get('folder'), new['folder'])
            # Карман — из справочника направления задачи (КР/РК — оба направления, как в карточке). Проверяется,
            # если меняется карман или направление (тогда — оставшийся карман для нового направления).
            old_pk, old_tt = str(row.get('pocket') or '').strip(), row.get('task_type') or ''
            pk = new['pocket'] if 'pocket' in new else old_pk
            tt = new['task_type'] if 'task_type' in new else old_tt
            pk_changed = 'pocket' in new and new['pocket'] != old_pk
            tt_changed = 'task_type' in new and new['task_type'] != old_tt
            extra = row.get('task_kind') == 'other' and row.get('other_subkind') == 'audit_extra'
            if pk_changed and extra:
                raise ValueError('«%s»: карман доп. активности берётся из родительской проверки' % title)
            if pk and (pk_changed or (tt_changed and not extra)):
                if not tt:
                    raise ValueError('«%s»: сначала укажите направление, затем карман' % title)
                from directions import dirs_of as _dir_of
                drs = _dir_of(tt)
                y = str(row.get('start_date') or '')[:4]
                y = int(y) if y.isdigit() else datetime.now().year
                if not tx.query_one('SELECT id FROM pockets WHERE name=? AND direction IN (%s) AND is_active=1 AND year=?'
                                    % ','.join('?' * len(drs)), (pk, *drs, y)):
                    raise ValueError('«%s»: карман «%s» не найден среди открытых карманов направления «%s» на %d год'
                                     % (title, pk[:60], tt, y))
            if 'curator' in new:   # п.4: имя вне справочника — только если уже было у задачи (⚠ из Excel)
                try:
                    new['curator'] = responsibles.check_save(tx, new['curator'], row.get('curator'))
                except ValueError as _ce:
                    raise ValueError('«%s»: %s' % (title, _ce))
            sets = {k: v for k, v in new.items() if str(row.get(k) or '') != v}
            if not sets:
                continue
            old = _task_snapshot(tx, tid)
            tx.exec('UPDATE tasks SET %s WHERE id=?' % ', '.join('%s=?' % k for k in sets),
                    tuple(sets.values()) + (tid,))
            fresh = tx.query_one('SELECT * FROM tasks WHERE id=?', (tid,))
            done.append((tid, fresh.get('name') or title, _task_diff(old, _task_snapshot(tx, tid)),
                         {k: fresh.get(k) or '' for k in MAP_INLINE_FIELDS}))
    return done


def _audit(db, user, kind, entity='', entity_id='', details=None):
    try:
        db.exec(
            'INSERT INTO audit_log (ts, user_id, username, kind, entity, entity_id, details) '
            'VALUES (?,?,?,?,?,?,?)',
            (datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
             (user or {}).get('id'),
             (user or {}).get('username', ''),
             kind, entity, str(entity_id or ''),
             _audit_details_json(details)),
        )
    except Exception as e:
        print(f'[audit] failed: {e}')


def _auto_activate_approved(db, today=None):
    """Утверждена -> Активна, если дата начала наступила (start_date <= сегодня).
    Вызывается при загрузке состояния. Возвращает список id переведённых задач."""
    today = today or date.today().strftime('%Y-%m-%d')
    moved = []
    try:
        rows = db.query(
            "SELECT id, start_date FROM tasks WHERE status='approved' "
            "AND COALESCE(start_date,'')<>'' AND start_date<=?", (today,))
        for r in rows:
            db.exec("UPDATE tasks SET status='active' WHERE id=? AND status='approved'", (r['id'],))
            _audit(db, None, 'task_auto_activate', 'task', r['id'],
                   {'from': 'approved', 'to': 'active', 'start_date': r.get('start_date'), 'date': today})
            moved.append(r['id'])
        if moved:
            print(f'[auto_activate] approved -> active: {moved}')
    except Exception as e:
        print(f'[auto_activate] failed: {e}')
    return moved


# ============================================================
# PATCH v1.0.4 — хелперы merge «отметка → задача»
# ============================================================
def _normalize_url(u):
    """Нормализация URL/пути для сравнения дубликатов:
    strip, lower, убрать trailing slash."""
    s = str(u or '').strip().lower()
    while len(s) > 1 and s.endswith('/'):
        s = s[:-1]
    return s


def _normalize_line(s):
    """Нормализация строки описания для сравнения дублей:
    strip, lower, ё→е, схлопывание пробелов."""
    x = str(s or '').strip().lower().replace('ё', 'е')
    x = ' '.join(x.split())
    return x


def _split_lines(s):
    """Разбить строку на непустые строки, strip'нутые, в исходном регистре."""
    return [ln.strip() for ln in str(s or '').split('\n') if ln.strip()]


def _merge_description_lines(existing_text, new_text):
    """Построчный merge описания.

    Из existing_text сохраняем все строки и их порядок.
    Из new_text добавляем только те строки, которых нет в existing (по нормализованному виду).
    Возвращает (итоговый текст, сколько строк добавлено)."""
    existing_lines = _split_lines(existing_text)
    new_lines = _split_lines(new_text)
    seen = set(_normalize_line(ln) for ln in existing_lines)
    added = 0
    for ln in new_lines:
        nk = _normalize_line(ln)
        if not nk or nk in seen:
            continue
        existing_lines.append(ln)
        seen.add(nk)
        added += 1
    return ('\n'.join(existing_lines), added)


def _parse_json_list(s):
    try:
        v = json.loads(s or '[]')
        return v if isinstance(v, list) else []
    except Exception:
        return []


def _merge_log_data_into_task(db, task_id, employee_id, user,
                              description, extra_data, orders, links):
    """PATCH 1.0.28: description → tasks.description (merge построчно).
    extra/orders/links → соответствующие поля задачи. Лог действий → в начало folder.
    Использует chr(10) вместо 
 для избежания проблем с экранированием."""
    _NL = chr(10)
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    added_by = (user or {}).get('display_name') or (user or {}).get('username') or ''
    result = {
        'added_description': False,
        'description_lines_added': 0,
        'extra_added': 0, 'extra_skipped': 0,
        'orders_added': 0, 'orders_skipped': 0,
        'links_added': 0, 'links_skipped': 0,
        'total_added': 0,
    }
    pass  # PATCH 1.0.34: debug-print убран
    t = db.query_one('SELECT * FROM tasks WHERE id=?', (task_id,))
    if not t:
        return result

    cur_orders = _parse_json_list(t.get('orders_json') or '[]')
    cur_links = _parse_json_list(t.get('links_json') or '[]')
    cur_extra_meta = _parse_json_list(t.get('extra_meta') or '[]')
    cur_folder = (t.get('folder') or '')
    cur_description = (t.get('description') or '')

    new_desc = (description or '').strip()
    if new_desc:
        _merged_desc, _added_n = _merge_description_lines(cur_description, new_desc)
        if _added_n > 0:
            cur_description = _merged_desc
            result['added_description'] = True
            result['description_lines_added'] = _added_n

    folder_lines = [ln.strip() for ln in cur_folder.split(_NL) if ln.strip()]
    seen_norm = set(_normalize_url(x) for x in folder_lines)
    for line in (extra_data or []):
        line = str(line or '').strip()
        if not line:
            continue
        norm = _normalize_url(line)
        if norm in seen_norm:
            result['extra_skipped'] += 1
            continue
        folder_lines.append(line)
        cur_extra_meta.append({'line': line, 'added_by': added_by, 'added_at': now})
        seen_norm.add(norm)
        result['extra_added'] += 1

    seen_ord = set(_normalize_url(o.get('value') or '') for o in cur_orders if isinstance(o, dict))
    for o in (orders or []):
        if not isinstance(o, dict):
            continue
        val = str(o.get('value') or '').strip()
        if not val:
            continue
        norm = _normalize_url(val)
        if norm in seen_ord:
            result['orders_skipped'] += 1
            continue
        _oty = str(o.get('type') or 'order').strip()
        cur_orders.append({
            'type': _oty if _oty in ('order', 'directive', 'sz', 'other') else 'order',
            'description': str(o.get('description') or '').strip()[:200],
            'value': val[:1000],
            'added_by': added_by, 'added_at': now, 'source': 'log',
        })
        seen_ord.add(norm)
        result['orders_added'] += 1

    seen_lnk = set(_normalize_url(l.get('url') or '') for l in cur_links if isinstance(l, dict))
    for l in (links or []):
        if not isinstance(l, dict):
            continue
        url = str(l.get('url') or '').strip()
        if not url:
            continue
        norm = _normalize_url(url)
        if norm in seen_lnk:
            result['links_skipped'] += 1
            continue
        cur_links.append({
            'description': str(l.get('description') or '').strip()[:200],
            'url': url[:1000],
            'added_by': added_by, 'added_at': now, 'source': 'log',
        })
        seen_lnk.add(norm)
        result['links_added'] += 1

    result['total_added'] = (
        result['extra_added'] + result['orders_added'] + result['links_added']
        + (1 if result['added_description'] else 0)
    )

    if result['total_added'] > 0:
        _who = added_by or 'user'
        _parts = []
        if result['added_description']:
            _n_d = result['description_lines_added']
            _parts.append(f'✏️ описание +{_n_d} стр.' if _n_d > 1 else '✏️ описание')
        if result['extra_added']:
            _parts.append(f"📁 доп. данные +{result['extra_added']}")
        if result['orders_added']:
            _parts.append(f"📄 приказы +{result['orders_added']}")
        if result['links_added']:
            _parts.append(f"🔗 ссылки +{result['links_added']}")
        _marker = f'🔄 {now[:16]} · {_who} · ' + ' · '.join(_parts)
        folder_lines.insert(0, _marker)

    if result['total_added'] == 0:
        return result

    new_folder = _NL.join(folder_lines)[:4000]
    db.exec(
        'UPDATE tasks SET description=?, folder=?, orders_json=?, links_json=?, extra_meta=?, updated_at=? WHERE id=?',
        (
            cur_description[:8000],
            new_folder,
            json.dumps(cur_orders, ensure_ascii=False),
            json.dumps(cur_links, ensure_ascii=False),
            json.dumps(cur_extra_meta, ensure_ascii=False),
            now, task_id,
        )
    )
    return result



def _data(db, since=None):
    """Без кэша: каждая операция читает актуальные данные.
    Убирает класс проблем с мутацией общего кэша (теги, фильтры).
    since — опционально: 'YYYY-MM-DD' для фильтрации логов."""
    if since:
        return db.load_all(since=since)
    return db.load_all()


def _all_assignees_closed(db, task_id):
    """Возвращает (all_closed: bool, assignees: list).
    all_closed=True только если есть исполнители и все они последней
    отметкой закрыли задачу (status='done')."""
    try:
        assignees = [r.get('employee_id') or '' for r in db.query(
            'SELECT employee_id FROM task_assignees WHERE task_id=?', (task_id,))]
        assignees = [a for a in assignees if a]
        if not assignees:
            return False, []
        last_map = {}
        for l in db.query(
            'SELECT id, employee_id, status, date FROM work_logs WHERE task_id=? ORDER BY date, id',
            (task_id,),
        ):
            eid = l.get('employee_id') or ''
            if not eid:
                continue
            cur = last_map.get(eid)
            if not cur or (l.get('date') or '', l.get('id') or 0) > (cur.get('date') or '', cur.get('id') or 0):
                last_map[eid] = l
        for eid in assignees:
            rec = last_map.get(eid)
            if not rec or (rec.get('status') or '') != 'done':
                return False, assignees
        return True, assignees
    except Exception as e:
        print(f'[all_assignees_closed] failed for {task_id}: {e}')
        return False, []


def _try_reopen_if_stale_autoclose(db, task_id, u=None):
    """Если задача была закрыта автозакрытием (auto_closed_at непустой),
    а сейчас кто-то из исполнителей уже не в 'done' — вернуть задачу в 'active'
    и снять метку авто. Ручные закрытия (auto_closed_at пустой) не трогаем.
    Возвращает True если задача была раз-закрыта."""
    try:
        t = db.query_one('SELECT id, status, auto_closed_at FROM tasks WHERE id=?', (task_id,))
        if not t:
            return False
        if (t.get('status') or '') != 'done':
            return False
        if not (t.get('auto_closed_at') or '').strip():
            return False  # закрыто вручную — не наш случай
        ok, assignees = _all_assignees_closed(db, task_id)
        if ok:
            return False  # всё ещё все закрыты
        db.exec(
            "UPDATE tasks SET status='active', completed_at='', auto_closed_at='' WHERE id=?",
            (task_id,),
        )
        try:
            with db.transaction() as tx:
                tx.exec(
                    'INSERT INTO audit_log (ts, user_id, username, kind, entity, entity_id, details) VALUES (?,?,?,?,?,?,?)',
                    (datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                     (u or {}).get('id'), 'system:autoclose',
                     'update', 'task', str(task_id),
                     json.dumps({'action': 'auto_reopen',
                                 'reason': 'assignee_rolled_back',
                                 'assignees': assignees}, ensure_ascii=False)),
                )
        except Exception as _e:
            print(f'[autoclose] audit failed: {_e}')
        print(f'[autoclose] task {task_id} -> active (автозакрытие отменено)')
        return True
    except Exception as e:
        print(f'[autoclose] reopen failed for {task_id}: {e}')
        return False

def _autoclose_if_all_done(db, task_id, u=None):
    """Если все назначенные закрыли задачу — перевести её в done.
    Не трогает периодические задачи и задачи без assignees.
    Возвращает True если задача была закрыта."""
    try:
        t = db.query_one('SELECT id, status FROM tasks WHERE id=?', (task_id,))
        if not t:
            return False
        st = (t.get('status') or 'active').strip()
        if st not in ('active', 'paused'):
            return False
        tags = [r.get('tag') or '' for r in db.query('SELECT tag FROM task_tags WHERE task_id=?', (task_id,))]
        if 'pereodic' in tags:
            return False
        assignees = [r.get('employee_id') or '' for r in db.query('SELECT employee_id FROM task_assignees WHERE task_id=?', (task_id,))]
        assignees = [a for a in assignees if a]
        if not assignees:
            return False
        last_map = {}
        for l in db.query('SELECT id, employee_id, status, date FROM work_logs WHERE task_id=? ORDER BY date, id', (task_id,)):
            eid = l.get('employee_id') or ''
            if not eid:
                continue
            cur = last_map.get(eid)
            if not cur or (l.get('date') or '', l.get('id') or 0) > (cur.get('date') or '', cur.get('id') or 0):
                last_map[eid] = l
        for eid in assignees:
            rec = last_map.get(eid)
            if not rec or (rec.get('status') or '') != 'done':
                return False
        # PATCH v1.0.8: completed_at = последняя done-отметка, а не today
        _last_done = None
        try:
            _row = db.query_one(
                "SELECT MAX(date) AS d FROM work_logs WHERE task_id=? AND status='done'",
                (task_id,),
            )
            if _row and _row.get('d'):
                _last_done = _row['d']
        except Exception as _e:
            print(f'[autoclose] max date failed: {_e}')
        _completed_at = _last_done or date.today().strftime('%Y-%m-%d')
        now_full = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        # PATCH: автозакрытие отключено, статус "Завершена" ставится только вручную!
        # Обновляем только auto_closed_at (если нужно) или просто логируем
        pass
        try:
            with db.transaction() as tx:
                tx.exec(
                    'INSERT INTO audit_log (ts, user_id, username, kind, entity, entity_id, details) VALUES (?,?,?,?,?,?,?)',
                    (now_full,
                     (u or {}).get('id'), 'system:autoclose',
                     'update', 'task', str(task_id),
                     json.dumps({'action': 'auto_close', 'reason': 'all_assignees_done',
                                 'assignees': assignees,
                                 'auto_closed_at': now_full}, ensure_ascii=False)),
                )
        except Exception as _e:
            print(f'[autoclose] audit failed: {_e}')
        print(f'[autoclose] task {task_id} -> done (все назначенные закрыли, auto_closed_at={now_full})')
        return True
    except Exception as e:
        print(f'[autoclose] failed for {task_id}: {e}')
        return False


def create_app():
    cfg = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
    app = Flask(__name__)
    app.secret_key = cfg.get('secret_key') or secrets.token_urlsafe(48)
    app.config['SESSION_COOKIE_HTTPONLY'] = True
    app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
    app.config['SESSION_REFRESH_EACH_REQUEST'] = False
    app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(
        days=int(cfg.get('session_lifetime_days', 14))
    )
    app.config['TEMPLATES_AUTO_RELOAD'] = True
    app.jinja_env.auto_reload = True
    app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 0

    def _compute_static_version():
        try:
            import hashlib as _hv
            _hv_data = b''
            for _hv_f in (
                'static/tracker/boot.js',
                'static/tracker/core.js',
                'static/tracker/ui.js',
                'static/tracker/task_card.js',
                'static/tracker/tabs.js',
                'static/app.css',
                'static/settings.js',
                'static/task_modal_wide.js',
                'static/task_modal_wide.css',
            ):
                _hv_p = BASE_DIR / _hv_f
                if _hv_p.exists():
                    _hv_data += _hv_p.read_bytes()
            return _hv.sha256(_hv_data).hexdigest()[:16]
        except Exception:
            return '20261103-auto'

    app.config['STATIC_VERSION'] = _compute_static_version()

    db = TrackerDB(cfg['db_path'])

    # Защита общей БД от устаревших копий (core/SPEC.md, «Обновление из сетевой папки»).
    # Версия копии — core/release.json (пишут build_release.py и патчи core/patches.py). Копия
    # с самой новой версией поднимает в БД settings['app.min_version']; копия старее
    # этой отметки не сохраняет изменения (409 outdated_client) и показывает баннер.
    # Без release.json (запуск из git) проверка не действует.
    _release_version = _read_release_version()
    app.config['RELEASE_VERSION'] = _release_version
    if _release_version:
        try:
            _min_v = db.get_setting('app.min_version')
            if not _min_v or _vtuple(_release_version) > _vtuple(_min_v):
                db.set_setting('app.min_version', _release_version)
            elif _vtuple(_release_version) < _vtuple(_min_v):
                print(f'[!] Общая база уже работает с версией {_min_v}, у вас {_release_version}. '
                      'Чтобы внести изменения, обновите Трекер до актуальной версии: '
                      'кнопка «Обновить» на странице трекера.')
        except Exception as _e:
            print(f'[release] не удалось проверить версию в БД: {_e}')
    def _outdated_min_version():
        """Версия из БД, если она новее этой копии, иначе None.

        Без кеша: читается при каждом сохранении и открытии страницы. Иначе копия,
        запущенная до выхода новой версии, ещё какое-то время писала бы в базу.
        Запрос — одна строка из settings, на фоне самого сохранения он незаметен.
        """
        if not _release_version:
            return None
        try:
            mv = db.get_setting('app.min_version')
        except Exception:
            return None
        if mv and _vtuple(mv) > _vtuple(_release_version):
            return mv
        return None
    app.config['OUTDATED_MIN_VERSION'] = _outdated_min_version

    if not db.users_list():
        admin_pwd = secrets.token_urlsafe(10)
        # PATCH v2: hash_kody (кириллица)
        uid = db.user_create(
            'admin', hash_kody(admin_pwd), 'admin', 'Администратор', ''
        )
        db.user_permissions_set(uid, {k: k in default_permissions_for('admin') for k in ALL_PERMISSIONS})
        print('=' * 60)
        print(f'[INIT] Создан пользователь admin, пароль: {admin_pwd}')
        print('[INIT] Смените пароль после первого входа!')
        print('=' * 60)

    try:
        with db.transaction() as tx:
            users = [dict(row) for row in tx.exec('SELECT * FROM users').fetchall()]
            if not any(row['role'] == GUEST_ROLE for row in users):
                guest = next((row for row in users if row['role'] == 'user'
                              and row['username'].strip().casefold() in ('guest', 'гость')), None)
                if guest:
                    gid = guest['id']
                    tx.exec('UPDATE users SET role=? WHERE id=?', (GUEST_ROLE, gid))
                else:
                    names = {row['username'].strip().casefold() for row in users}
                    login = 'Гость'
                    suffix = 0
                    while login.casefold() in names:
                        suffix += 1
                        login = f'guest_{suffix}'
                    gid = tx.exec(
                        'INSERT INTO users (username,kody_hash,role,display_name,employee_id,'
                        'is_active,created_at,last_login) VALUES (?,?,?,?,?,1,?,?)',
                        (login, hash_kody(secrets.token_urlsafe(16)), GUEST_ROLE, 'Гость', '',
                         datetime.now().strftime('%Y-%m-%d %H:%M:%S'), '')).lastrowid
                tx.exec('DELETE FROM user_permissions WHERE user_id=?', (gid,))
                for key in ALL_PERMISSIONS:
                    tx.exec('INSERT INTO user_permissions (user_id,perm_key,allowed) VALUES (?,?,?)',
                            (gid, key, int(key in GUEST_PERMISSIONS)))
    except Exception as exc:
        print(f'[INIT] guest migration: {exc}')

    if not db.query('SELECT 1 FROM holidays LIMIT 1'):
        today = date.today()
        for y in (today.year, today.year + 1):
            for mmdd, name in _RU_HOLIDAYS:
                db.set_holiday(f'{y}-{mmdd}', name)

    # PATCH 04 — миграция: head_employee_id в departments
    try:
        cols = [r['name'] for r in db.query('PRAGMA table_info(departments)')]
        if 'head_employee_id' not in cols:
            db.exec("ALTER TABLE departments ADD COLUMN head_employee_id TEXT DEFAULT ''")
            print('[INIT] departments.head_employee_id добавлено')
    except Exception as _e:
        print(f'[INIT] migration head_employee_id: {_e}')
    # PATCH — миграция: штатная численность банка (headcount)
    try:
        cols = [r['name'] for r in db.query('PRAGMA table_info(departments)')]
        if 'headcount' not in cols:
            db.exec("ALTER TABLE departments ADD COLUMN headcount INTEGER DEFAULT NULL")
            print('[INIT] departments.headcount добавлено')
    except Exception as _e:
        print(f'[INIT] migration headcount: {_e}')
    # PATCH — миграция: штатная численность и экспертный коэф по направлениям
    try:
        cols = [r['name'] for r in db.query('PRAGMA table_info(departments)')]
        for _col in ('headcount_retail', 'headcount_corp', 'expert_coef_retail', 'expert_coef_corp'):
            if _col not in cols:
                db.exec("ALTER TABLE departments ADD COLUMN %s REAL DEFAULT NULL" % _col)
                print('[INIT] departments.%s добавлено' % _col)
    except Exception as _e:
        print(f'[INIT] migration headcount_dir: {_e}')
    # PATCH v1.0.3 — миграция: hired_date в employees
    try:
        cols = [r['name'] for r in db.query('PRAGMA table_info(employees)')]
        if 'hired_date' not in cols:
            db.exec("ALTER TABLE employees ADD COLUMN hired_date TEXT DEFAULT ''")
            print('[INIT] employees.hired_date добавлено')
    except Exception as _e:
        print(f'[INIT] migration hired_date: {_e}')
    # PATCH — миграция: направление сотрудника (доли корп/розн, сумма=1)
    try:
        cols = [r['name'] for r in db.query('PRAGMA table_info(employees)')]
        if 'dir_corp' not in cols:
            db.exec("ALTER TABLE employees ADD COLUMN dir_corp REAL NOT NULL DEFAULT 0")
            print('[INIT] employees.dir_corp добавлено')
        if 'dir_retail' not in cols:
            db.exec("ALTER TABLE employees ADD COLUMN dir_retail REAL NOT NULL DEFAULT 0")
            print('[INIT] employees.dir_retail добавлено')
    except Exception as _e:
        print(f'[INIT] migration direction: {_e}')
    # PATCH v1.0.9 — миграция: auto_closed_at в tasks
    try:
        cols = [r['name'] for r in db.query('PRAGMA table_info(tasks)')]
        td_cols = [r['name'] for r in db.query('PRAGMA table_info(task_departments)')]
        if 'share' not in td_cols:
            db.exec("ALTER TABLE task_departments ADD COLUMN share REAL DEFAULT 100")
            print('[INIT] task_departments.share добавлено')
        if 'auto_closed_at' not in cols:
            db.exec("ALTER TABLE tasks ADD COLUMN auto_closed_at TEXT DEFAULT ''")
            print('[INIT] tasks.auto_closed_at добавлено')
    except Exception as _e:
        print(f'[INIT] migration auto_closed_at: {_e}')
    # PATCH v1.0.18 — миграция: is_urgent в tasks
    try:
        cols = [r['name'] for r in db.query('PRAGMA table_info(tasks)')]
        td_cols = [r['name'] for r in db.query('PRAGMA table_info(task_departments)')]
        if 'share' not in td_cols:
            db.exec("ALTER TABLE task_departments ADD COLUMN share REAL DEFAULT 100")
            print('[INIT] task_departments.share добавлено')
        if 'is_urgent' not in cols:
            db.exec("ALTER TABLE tasks ADD COLUMN is_urgent INTEGER NOT NULL DEFAULT 0")
            print('[INIT] tasks.is_urgent добавлено')
    except Exception as _e:
        print(f'[INIT] migration is_urgent: {_e}')
    # PATCH v1.0.19 — миграция: links_json в tasks
    try:
        cols = [r['name'] for r in db.query('PRAGMA table_info(tasks)')]
        td_cols = [r['name'] for r in db.query('PRAGMA table_info(task_departments)')]
        if 'share' not in td_cols:
            db.exec("ALTER TABLE task_departments ADD COLUMN share REAL DEFAULT 100")
            print('[INIT] task_departments.share добавлено')
        if 'links_json' not in cols:
            db.exec("ALTER TABLE tasks ADD COLUMN links_json TEXT DEFAULT ''")
            print('[INIT] tasks.links_json добавлено')
    except Exception as _e:
        print(f'[INIT] migration links_json: {_e}')
    # PATCH v1.0.32 — миграция: orders_json в tasks
    try:
        cols = [r['name'] for r in db.query('PRAGMA table_info(tasks)')]
        td_cols = [r['name'] for r in db.query('PRAGMA table_info(task_departments)')]
        if 'share' not in td_cols:
            db.exec("ALTER TABLE task_departments ADD COLUMN share REAL DEFAULT 100")
            print('[INIT] task_departments.share добавлено')
        if 'orders_json' not in cols:
            db.exec("ALTER TABLE tasks ADD COLUMN orders_json TEXT DEFAULT ''")
            print('[INIT] tasks.orders_json добавлено')
    except Exception as _e:
        print(f'[INIT] migration orders_json: {_e}')
    # PATCH v1.0.4 — миграция: extra_meta в tasks
    try:
        cols = [r['name'] for r in db.query('PRAGMA table_info(tasks)')]
        td_cols = [r['name'] for r in db.query('PRAGMA table_info(task_departments)')]
        if 'share' not in td_cols:
            db.exec("ALTER TABLE task_departments ADD COLUMN share REAL DEFAULT 100")
            print('[INIT] task_departments.share добавлено')
        if 'extra_meta' not in cols:
            db.exec("ALTER TABLE tasks ADD COLUMN extra_meta TEXT DEFAULT ''")
            print('[INIT] tasks.extra_meta добавлено')
    except Exception as _e:
        print(f'[INIT] migration extra_meta: {_e}')
    # PATCH tasks-stages — миграция: тип задачи, карман и даты начала этапов
    try:
        from db import TASK_STAGE_COLS as _STAGE_COLS
        cols = [r['name'] for r in db.query('PRAGMA table_info(tasks)')]
        td_cols = [r['name'] for r in db.query('PRAGMA table_info(task_departments)')]
        if 'share' not in td_cols:
            db.exec("ALTER TABLE task_departments ADD COLUMN share REAL DEFAULT 100")
            print('[INIT] task_departments.share добавлено')
        if 'task_type' not in cols:
            db.exec("ALTER TABLE tasks ADD COLUMN task_type TEXT DEFAULT ''")
            print('[INIT] tasks.task_type добавлено')
        if 'pocket' not in cols:
            db.exec("ALTER TABLE tasks ADD COLUMN pocket TEXT DEFAULT ''")
            print('[INIT] tasks.pocket добавлено')
        for _sc in _STAGE_COLS:
            if _sc not in cols:
                db.exec("ALTER TABLE tasks ADD COLUMN %s TEXT DEFAULT ''" % _sc)
                print('[INIT] tasks.%s добавлено' % _sc)
    except Exception as _e:
        print(f'[INIT] migration task stages: {_e}')
    # Карманы: справочник по направлениям + годовые планы. Перед первой
    # миграцией делаем резервную копию файла БД рядом с ним.
    try:
        _have = {r['name'] for r in db.query("SELECT name FROM sqlite_master WHERE type='table'")}
        _dcols = [r['name'] for r in db.query('PRAGMA table_info(departments)')]
        if 'pockets' not in _have or 'pocket_plans' not in _have or 'short_name' not in _dcols:
            try:
                import shutil as _sh
                _src = Path(db.path)
                if _src.exists():
                    _dst = _src.with_name(_src.stem + '.before_pockets_' + datetime.now().strftime('%Y%m%d_%H%M%S') + _src.suffix)
                    _sh.copy2(str(_src), str(_dst))
                    print(f'[INIT] резервная копия БД перед миграцией карманов: {_dst.name}')
            except Exception as _be:
                print(f'[INIT] backup before pockets failed: {_be}')
        db.exec("""CREATE TABLE IF NOT EXISTS pockets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            direction TEXT NOT NULL,
            is_active INTEGER DEFAULT 1,
            sort INTEGER DEFAULT 0,
            comment TEXT DEFAULT '',
            created_at TEXT DEFAULT '',
            updated_at TEXT DEFAULT '',
            UNIQUE(name, direction))""")
        db.exec("""CREATE TABLE IF NOT EXISTS pocket_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pocket_id INTEGER NOT NULL,
            date_from TEXT NOT NULL,
            date_to TEXT NOT NULL,
            plan_count INTEGER DEFAULT 0,
            comment TEXT DEFAULT '',
            created_at TEXT DEFAULT '',
            updated_at TEXT DEFAULT '')""")
        if 'short_name' not in _dcols:
            db.exec("ALTER TABLE departments ADD COLUMN short_name TEXT DEFAULT ''")
            print('[INIT] departments.short_name добавлено')
    except Exception as _e:
        print(f'[INIT] migration pockets: {_e}')
    # Банки везде обозначаются аббревиатурой (name = ПБ, СИБ, ...), полное название — departments.full_name.
    # Один раз на общую БД: резервная копия, перевод названий, создание недостающих из 11 ТБ (core/tb_banks.py).
    try:
        import tb_banks as _tbb
        _tbb.migrate(db)
    except Exception as _e:
        print(f'[INIT] bank abbr: {_e}')
    # PATCH pockets-year — карманы ведутся по годам: на каждый год свой список и план проверок.
    # Старый карман переносится в каждый год, где он встречается в проверках или планах (и в текущий, если открыт).
    try:
        _pcols = [r['name'] for r in db.query('PRAGMA table_info(pockets)')]
        if _pcols and 'year' not in _pcols:
            try:
                import shutil as _sh
                _src = Path(db.path)
                if _src.exists():
                    _dst = _src.with_name(_src.stem + '.before_pocket_years_' + datetime.now().strftime('%Y%m%d_%H%M%S') + _src.suffix)
                    _sh.copy2(str(_src), str(_dst))
                    print(f'[INIT] резервная копия БД перед карманами по годам: {_dst.name}')
            except Exception as _be:
                print(f'[INIT] backup before pocket years failed: {_be}')
            _cy = datetime.now().year
            _old = db.query('SELECT * FROM pockets ORDER BY id')
            _opl = db.query('SELECT * FROM pocket_plans')
            _otk = db.query("SELECT trim(pocket) AS pocket, task_type, substr(start_date,1,4) AS y FROM tasks "
                            "WHERE trim(coalesce(pocket,''))<>''")
            _cols = 'name, direction, year, is_active, sort, plan_count, comment, created_at, updated_at'
            with db.transaction() as tx:
                tx.exec("""CREATE TABLE pockets_y (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    year INTEGER NOT NULL,
                    is_active INTEGER DEFAULT 1,
                    sort INTEGER DEFAULT 0,
                    plan_count INTEGER,
                    comment TEXT DEFAULT '',
                    created_at TEXT DEFAULT '',
                    updated_at TEXT DEFAULT '',
                    UNIQUE(name, direction, year))""")
                _extra = []
                for _p in _old:
                    _ys = {int(t['y']) for t in _otk if t['pocket'] == _p['name'] and (t['task_type'] or '') == _p['direction']
                           and str(t['y'] or '').isdigit()}
                    _pl = {}
                    for _x in _opl:
                        _y = str(_x.get('date_from') or '')[:4]
                        if _x.get('pocket_id') == _p['id'] and _y.isdigit():
                            _pl[int(_y)] = _pl.get(int(_y), 0) + int(_x.get('plan_count') or 0)
                            _ys.add(int(_y))
                    if _p.get('is_active') or not _ys:
                        _ys.add(_cy)
                    for _i, _y in enumerate(sorted(_ys)):
                        _v = (_p['name'], _p['direction'], _y, _p.get('is_active', 1), _p.get('sort') or 0, _pl.get(_y),
                              _p.get('comment') or '', _p.get('created_at') or '', _p.get('updated_at') or '')
                        if _i == 0:
                            tx.exec('INSERT INTO pockets_y (id, ' + _cols + ') VALUES (?,?,?,?,?,?,?,?,?,?)', (_p['id'],) + _v)
                        else:
                            _extra.append(_v)
                for _v in _extra:
                    tx.exec('INSERT INTO pockets_y (' + _cols + ') VALUES (?,?,?,?,?,?,?,?,?)', _v)
                tx.exec('DROP TABLE pockets')
                tx.exec('ALTER TABLE pockets_y RENAME TO pockets')
            print(f'[INIT] pockets: карманы по годам ({len(_old)} → {len(_old) + len(_extra)} записей); pocket_plans оставлена как архив')
    except Exception as _e:
        print(f'[INIT] migration pocket years: {_e}')
    # PATCH tasks-lead — миграция: руководитель проверки (банк + сотрудник) в tasks
    try:
        cols = [r['name'] for r in db.query('PRAGMA table_info(tasks)')]
        td_cols = [r['name'] for r in db.query('PRAGMA table_info(task_departments)')]
        if 'share' not in td_cols:
            db.exec("ALTER TABLE task_departments ADD COLUMN share REAL DEFAULT 100")
            print('[INIT] task_departments.share добавлено')
        if 'lead_department' not in cols:
            db.exec("ALTER TABLE tasks ADD COLUMN lead_department TEXT DEFAULT ''")
            print('[INIT] tasks.lead_department добавлено')
        if 'task_kind' not in cols:
            db.exec("ALTER TABLE tasks ADD COLUMN task_kind TEXT DEFAULT 'audit'")
            db.exec("UPDATE tasks SET task_kind='audit' WHERE task_kind IS NULL OR task_kind=''")
            print('[INIT] tasks.task_kind добавлено')
        if 'load_coef' not in cols:
            db.exec("ALTER TABLE tasks ADD COLUMN load_coef REAL DEFAULT 0")
            print('[INIT] tasks.load_coef добавлено')
        if 'lead_employee' not in cols:
            db.exec("ALTER TABLE tasks ADD COLUMN lead_employee TEXT DEFAULT ''")
            print('[INIT] tasks.lead_employee добавлено')
        if 'curator' not in cols:
            db.exec("ALTER TABLE tasks ADD COLUMN curator TEXT DEFAULT ''")
            print('[INIT] tasks.curator добавлено')
        # Подвиды «Другого»: audit_extra (доп. задача в проверке) | ck (задачи по ЦК) | other
        for _col, _ddl in (('parent_task_id', "TEXT DEFAULT ''"),
                           ('other_subkind', "TEXT DEFAULT ''"),
                           ('periods_json', "TEXT DEFAULT ''"),
                           # п.6: своя нагрузка в неделю банка-участника задачи «Прочее» {dep_id: value}
                           ('bank_loads_json', "TEXT DEFAULT ''"),
                           # Карта проверок: КМ (XX-XXXXX), тип (АП/Другое), номер итогового документа.
                           # final_doc_name/final_doc_path — от прежней загрузки файла, больше не используются.
                           ('km', "TEXT DEFAULT ''"),
                           ('audit_type', "TEXT DEFAULT ''"),
                           ('final_doc_name', "TEXT DEFAULT ''"),
                           ('final_doc_path', "TEXT DEFAULT ''"),
                           ('final_doc_no', "TEXT DEFAULT ''")):
            if _col not in cols:
                db.exec(f"ALTER TABLE tasks ADD COLUMN {_col} {_ddl}")
                print(f'[INIT] tasks.{_col} добавлено')
        # п.6: срок задач карты с датой без года — тот же год, что «Дата план. заверш.» (разово, старые в настройке)
        try:
            import audit_map_import as _amap_y
            _fx = _amap_y.fix_deadline_year(db)
            if _fx:
                print(f'[INIT] срок: год исправлен у {len(_fx)} задач карты')
        except Exception as _ey:
            print(f'[INIT] deadline year fix: {_ey}')
        # PATCH audit_type-unified: единый список типов (АП / Доп. активность / ЦК / Прочее)
        try:
            _fixed = db.exec("UPDATE tasks SET audit_type='Прочее' WHERE audit_type='Другое'")
            if _fixed and getattr(_fixed, 'rowcount', 0):
                print(f"[INIT] audit_type: «Другое» → «Прочее» у {_fixed.rowcount} задач")
        except Exception as _ea:
            print(f'[INIT] audit_type unify: {_ea}')
        try:
            _fixed2 = db.exec("""UPDATE tasks SET audit_type=CASE
                WHEN coalesce(task_kind,'audit')='audit' THEN 'АП'
                WHEN coalesce(other_subkind,'other')='audit_extra' THEN 'Доп. активность в рамках кармана'
                WHEN coalesce(other_subkind,'other')='ck' THEN 'ЦК'
                ELSE 'Прочее'
            END WHERE coalesce(audit_type,'')='' AND coalesce(task_kind,'audit')='other'""")
            if _fixed2 and getattr(_fixed2, 'rowcount', 0):
                print(f"[INIT] audit_type заполнен по виду задачи у {_fixed2.rowcount} задач")
        except Exception as _eb:
            print(f'[INIT] audit_type fill: {_eb}')
    except Exception as _e:
        print(f'[INIT] migration task lead: {_e}')
    # PATCH v1.0.4 — миграция: JSON-поля в work_logs
    try:
        cols = [r['name'] for r in db.query('PRAGMA table_info(work_logs)')]
        if 'extra_data_json' not in cols:
            db.exec("ALTER TABLE work_logs ADD COLUMN extra_data_json TEXT DEFAULT ''")
            print('[INIT] work_logs.extra_data_json добавлено')
        if 'orders_json' not in cols:
            db.exec("ALTER TABLE work_logs ADD COLUMN orders_json TEXT DEFAULT ''")
            print('[INIT] work_logs.orders_json добавлено')
        if 'links_json' not in cols:
            db.exec("ALTER TABLE work_logs ADD COLUMN links_json TEXT DEFAULT ''")
            print('[INIT] work_logs.links_json добавлено')
        
        # PATCH: task extensions and initial dates
        tcols = [r['name'] for r in db.query('PRAGMA table_info(tasks)')]
        if 'initial_start_date' not in tcols:
            db.exec("ALTER TABLE tasks ADD COLUMN initial_start_date TEXT DEFAULT ''")
            db.exec("ALTER TABLE tasks ADD COLUMN initial_deadline TEXT DEFAULT ''")
            db.exec("ALTER TABLE tasks ADD COLUMN extended_deadline TEXT DEFAULT ''")
            db.exec("ALTER TABLE tasks ADD COLUMN initial_stages_json TEXT DEFAULT ''")
            # Миграция старых статусов
            db.exec("UPDATE tasks SET status='planning' WHERE status='paused' OR status='planned'")
            db.exec("UPDATE tasks SET status='done' WHERE status='archived'")
            print('[INIT] tasks.initial_* добавлено, статусы обновлены')
    except Exception as _e:
        print(f'[INIT] migration work_logs json: {_e}')
    app.config['DB'] = db
    app.config['APP_CONFIG'] = cfg

    _GUEST_POST_OK = {
        '/api/plugins/gantt/export',
        '/api/notifications/read',
        # своя копия трекера: обновление ставит и гость, общую БД оно не трогает
        '/api/app/updates/install',
        '/api/app/updates/full',
    }

    @app.before_request
    def _bind_db_and_csrf():
        g.db = db
        g.cfg = cfg
        # PATCH v1.0.6: CSRF также на /logout
        _need_csrf = (
            request.path.startswith('/api/') or request.path == '/logout'
        )
        if _need_csrf and request.method not in ('GET', 'HEAD', 'OPTIONS'):
            if not check_csrf():
                return jsonify({'success': False, 'error': 'csrf'}), 400
            # Гость: только просмотр. Разрешены выгрузки и отметки уведомлений.
            if request.path.startswith('/api/') and session.get('uid'):
                try:
                    _gu = current_user(db)
                except Exception:
                    _gu = None
                if _gu and _gu.get('role') == GUEST_ROLE and request.path not in _GUEST_POST_OK:
                    return jsonify({'success': False, 'error': 'Гость может только просматривать данные',
                                    'code': 'guest_readonly'}), 403
            if (request.path.startswith('/api/') and request.path not in _GUEST_POST_OK
                    and not request.path.startswith('/api/app/updates')):
                _mv = _outdated_min_version()
                if _mv:
                    return jsonify({'success': False, 'code': 'outdated_client', 'min_version': _mv,
                                    'version': _release_version,
                                    'error': f'Чтобы внести изменения, обновите Трекер до актуальной версии '
                                             f'({_mv}, у вас {_release_version}): кнопка «Обновить» '
                                             f'на плашке вверху страницы.'}), 409
        return None

    # Одно окно браузера (core/SPEC.md): пинг вкладок этого компьютера, его ждёт run.py после старта.
    single_tab.register(app)

    # Обновления (core/SPEC.md, «Обновления»): раз в час уведомление о патче, установка кнопкой,
    # откат; автоустановки нет. Перезапуск после установки — через START.bat (код 75).
    import updates_web
    updates_web.register(app, db, root=BASE_DIR.parent, release_version=_release_version,
                         audit=lambda u, act, eid, det: _audit(db, u, act, 'app_update', eid, det))

    # п.4: справочник «Ответственные» (сотрудники ЦА + ТБ), окно «👤 Ответственные» карты, ⚠ нет в справочнике
    def _resp_changed(u, res, changed):
        for t, a, b in changed:
            _audit(db, u, 'update', 'task', t['id'], {'name': t.get('name') or '', 'source': 'responsibles',
                                                      'changes': [{'field': 'curator', 'from': a, 'to': b}]})
        if changed:
            try:
                app.config['PLUGIN_REGISTRY'].emit('on_map_change', user=u,
                                                   reason='Справочник ответственных: %s' % res.get('action'))
            except Exception as _e:
                print(f'[responsibles] on_map_change: {_e}')
    responsibles.register(app, db, login_required, current_user, _resp_changed)

    def _ca_staff_safe():
        # Сотрудники ЦА для группы «ЦА» во вкладке «Справочники» (в задачах — только ответственные)
        try:
            return responsibles.ca_staff(db)
        except Exception as _e:
            print(f'[responsibles] ca_staff: {_e}')
            return []

    @app.after_request
    def _inject_ui_skin(resp):
        # Два стиля интерфейса (core/static/UI_SPEC.md, «Два стиля»). В каждую HTML-страницу, включая
        # страницы плагинов, перед </head> добавляются: ui_skin.js (синхронно, ставит
        # <html data-ui-skin>), ui_skin_tokens.css (цвета нового стиля), icons.css и icons.js
        # (иконки вместо эмодзи, только в новом стиле). Разметка страницы не меняется.
        try:
            if (resp.mimetype == 'text/html' and not resp.direct_passthrough
                    and resp.status_code == 200 and not resp.is_streamed):
                body = resp.get_data(as_text=True)
                if '</head>' in body and '/static/ui_skin.js' not in body:
                    v = app.config.get('STATIC_VERSION', '')
                    tag = ('<script src="/static/ui_skin.js?v=%s"></script>'
                           '<link rel="stylesheet" href="/static/ui_skin_tokens.css?v=%s">'
                           '<link rel="stylesheet" href="/static/icons.css?v=%s">'
                           '<script src="/static/icons.js?v=%s" defer></script>' % (v, v, v, v)
                           + single_tab.script_tag(request.remote_addr, v,
                                                    app.config['TAB_PING_STATE'].get('build', '')))
                    resp.set_data(body.replace('</head>', tag + '</head>', 1))
                    _mv = _outdated_min_version()
                    if _mv:
                        body = resp.get_data(as_text=True)
                        i = body.find('<body')
                        j = body.find('>', i) if i >= 0 else -1
                        if j > 0:
                            banner = ('<div id="trkOutdated" role="alert" style="position:sticky;top:0;'
                                      'z-index:100000;padding:10px 16px;background:#b34210;color:#fff;'
                                      'font:600 14px/1.4 Inter,Segoe UI,sans-serif;text-align:center">'
                                      'Чтобы внести изменения, обновите Трекер до актуальной версии '
                                      '(%s, у вас %s). <button type="button" id="trkOutdatedBtn" '
                                      'style="margin-left:10px;padding:4px 14px;border:0;border-radius:8px;'
                                      'background:#fff;color:#b4400f;font:700 13px/1.4 inherit;'
                                      'cursor:pointer">Обновить</button></div>' % (_mv, _release_version))
                            resp.set_data(body[:j + 1] + banner + body[j + 1:])
        except Exception:
            pass
        return resp

    @app.after_request
    def _security_headers(resp):
        resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
        editor_response = request.path == '/' and bool(request.args.get('task_editor')) and resp.mimetype == 'text/html'
        resp.headers.setdefault('X-Frame-Options', 'SAMEORIGIN' if editor_response else 'DENY')
        resp.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        resp.headers.setdefault('Permissions-Policy', 'geolocation=(), microphone=(), camera=()')
        if (request.path.startswith(('/static/', '/api/'))
                or request.path in ('/login', '/logout') or resp.mimetype == 'text/html'):
            resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        return resp

    @app.context_processor
    def _inject():
        user = current_user(db) if session.get('uid') else None
        return {
            'csrf_token': ensure_csrf(),
            'static_version': _compute_static_version(),
            'loaded_plugins': [p.get('name') for p in (app.config.get('LOADED_PLUGINS') or [])],
            'current_user': user,
            'perms': effective_permissions(db, user) if user else {},
            'PERMISSION_GROUPS': PERMISSION_GROUPS,
            'ABSENCE_TYPES': ABSENCE_TYPES,
            'STATUS_LABELS': STATUS_LABELS,
            'TASK_STATUS_LABELS': TASK_STATUS_LABELS,
            'EMOJI_LIST': EMOJI_LIST,
            'PALETTE': PALETTE,
            'DEFAULT_TAG_PRESETS': DEFAULT_TAG_PRESETS,
        }

    # ============================================================
    # AUTH
    # ============================================================
    def _active_users_for_login():
        users = [u for u in db.users_list() if u.get('is_active')]
        for u in users:
            u.pop('kody_hash', None)
        users.sort(key=lambda x: (x.get('display_name') or x['username']).lower())
        return users

    def _first_available_tab(want=None):
        """Первая доступная вкладка; want (?tab=rating из ссылки уведомления) — если на неё есть право."""
        u = current_user(db)
        loaded = {p.get('name') for p in (app.config.get('LOADED_PLUGINS') or [])}
        keys = ('tab.tasks', 'tab.calendar', 'tab.heatmap', 'tab.summary',
                'tab.stats', 'tab.dicts', 'tab.rating', 'tab.vacations')
        want = 'tab.' + str(want or '').strip().lower()
        for k in ((want,) if want in keys else ()) + keys:
            if k == 'tab.rating' and 'rating' not in loaded:
                continue
            if user_has(db, u, k):
                return k.split('.', 1)[1]
        return 'noaccess'

    @app.route('/login', methods=['GET', 'POST'])
    def login_page():
        if request.method == 'GET':
            if session.get('uid'):
                return redirect(url_for('index'))
            return render_template('login.html', error=None, users=_active_users_for_login())

        data = request.form or {}
        username = (data.get('username') or '').strip()
        # PATCH v2: кириллица — форма отдаёт name="kody", но внутренняя переменная наша
        kody = data.get('kody') or ''
        u = db.user_get_by_name(username)
        # Гость входит без пароля (только просмотр, см. _guest_readonly)
        _is_guest = bool(u) and u.get('role') == GUEST_ROLE
        if not u or not u.get('is_active') or (not _is_guest and not verify_kody((u.get('password_hash') or u.get('kody_hash') or ''), kody)):
            return render_template(
                'login.html',
                error='Неверный логин или пароль',
                users=_active_users_for_login(),
            ), 401
        login_user(u['id'])
        db.user_set_last_login(u['id'])
        _audit(db, u, 'login', 'user', u['id'], {'ip': request.remote_addr})
        return redirect(url_for('index'))

    @app.route('/logout', methods=['POST'])
    def logout():
        logout_user()
        return redirect(url_for('login_page'))

    # ============================================================
    # PAGES
    # ============================================================
    @app.route('/')
    @login_required
    def index():
        return render_template('tracker.html', active_tab=_first_available_tab(request.args.get('tab')))

    @app.route('/settings')
    @login_required
    @permission_required('tab.settings')
    def settings_page():
        return render_template('settings.html')

    # ============================================================
    # API: STATE
    # ============================================================
    @app.route('/api/tracker/state', methods=['GET'])
    @login_required
    def api_state():
        u = current_user(db)
        perms = effective_permissions(db, u)
        _auto_activate_approved(db)
        # v1.24 (бэклог п.3): «Статус АП» проверок с датами этапов — по этапу плана на сегодня
        try:
            _plan_ch = _amap.sync_plan_statuses(db)
            if _plan_ch:
                app.config['PLUGIN_REGISTRY'].emit('on_map_change', user=None, task_id=None,
                                                   reason='План: «Статус АП» по этапам — %d' % len(_plan_ch))
        except Exception as e:
            print('[map] plan statuses: %s: %s' % (type(e).__name__, e))
        try:
            log_days = int(request.args.get('log_days', 365))
        except (ValueError, TypeError):
            log_days = 365
        # PATCH v2: используем load_all(since=...) — не грузим старые логи в память
        if log_days > 0:
            _cutoff = (date.today() - timedelta(days=log_days)).strftime('%Y-%m-%d')
            data = _data(db, since=_cutoff)
            log_truncated = True
        else:
            data = _data(db)
            log_truncated = False
        today = date.today().strftime('%Y-%m-%d')
        _plan_day = _amap.samara_today().isoformat()
        tasks = []
        # Комментарии проверки (tasks.folder) видит только администратор: остальным поле приходит пустым
        _cm_admin = (u.get('role') in ('admin', 'superadmin'))
        _ext = _amap.extensions_by_task(db)  # бэклог п.2: продления срока для столбца «Дедлайн»
        for t in data['tasks']:
            tt = dict(t)
            if not _cm_admin:
                tt['folder'] = ''
            tt.pop('final_doc_path', None)
            tt.pop('final_doc_name', None)
            tt['overdue'] = _is_overdue(t, today)
            tt['completion_kind'] = _completion_kind(t)
            tt['plan'] = _amap.plan_info(t, _plan_day)  # v1.24: статус и этап плана (None — дат этапов нет)
            tt['map_end'] = _amap.map_end(t, _plan_day)  # v1.25: окончание текущего этапа (ГГГГ-ММ-ДД или '')
            tt['extensions'] = _ext.get(t['id'], [])
            tasks.append(tt)

        all_tags = sorted({tag for t in data['tasks'] for tag in (t.get('tags') or [])})

        return jsonify({
            'success': True,
            'employees': data['employees'],
            'tasks': tasks,
            'map_statuses': _amap.statuses(db),
            'ca_staff': _ca_staff_safe(),
            'log': data['log'],
            'log_truncated': log_truncated,
            'log_days_used': log_days,
            'departments': data['departments'],
            'teams': data['teams'],
            'holidays': data['holidays'],
            'all_tags': all_tags,
            'tag_presets': DEFAULT_TAG_PRESETS,
            'log_count': len(data['log']),
            'status_labels': STATUS_LABELS,
            'task_status_labels': TASK_STATUS_LABELS,
            'absence_types': ABSENCE_TYPES,
            'palette': PALETTE,
            'emoji': EMOJI_LIST,
            'today': today,
            'work_weekdays': list(WORK_WEEKDAYS),
            'permissions': perms,
            'current_user': {
                'id': u['id'], 'username': u['username'],
                'role': u['role'], 'display_name': u.get('display_name', ''),
                'employee_id': u.get('employee_id') or '',
            },
        })

    # ============================================================
    # API: EMPLOYEES
    # ============================================================
    @app.route('/api/tracker/employees/import', methods=['POST'])
    @login_required
    @permission_required('action.employee.create')
    @permission_required('action.employee.edit')
    def api_employees_import():
        import employee_import
        from werkzeug.exceptions import RequestEntityTooLarge

        # Both permissions are checked by decorators before accessing the upload.
        # Bound the multipart request as well as the actual XLSX bytes.
        request.max_content_length = employee_import.MAX_BYTES + 1024 * 1024
        try:
            upload = request.files.get('file')
            if upload is None:
                return jsonify(success=False, error='Загрузите файл .xlsx (поле file)'), 400
            raw = upload.stream.read(employee_import.MAX_BYTES + 1)
            counts = employee_import.import_employees(db, raw, current_user(db))
        except employee_import.ImportError as exc:
            return jsonify(success=False, error=str(exc), errors=exc.errors[:100]), 400
        except RequestEntityTooLarge:
            return jsonify(success=False, error='Размер файла превышает 5 МБ'), 413
        except Exception:
            app.logger.exception('Employee import failed; transaction rolled back')
            return jsonify(success=False, error='Не удалось сохранить импорт сотрудников; изменения отменены'), 500
        return jsonify(success=True, **counts)

    @app.route('/api/tracker/employee/save', methods=['POST'])
    @login_required
    def api_employee_save():
        body = request.get_json() or {}
        emp_id = str(body.get('id', '')).strip()
        name = str(body.get('name', '')).strip()[:100]
        color = str(body.get('color', '')).strip()[:20] or '#00897b'
        role = str(body.get('role', '')).strip()[:50]
        department_id = str(body.get('department_id', '')).strip()
        fired = bool(body.get('fired', False))
        fired_date = str(body.get('fired_date', '')).strip()[:20]
        hired_date = str(body.get('hired_date', '')).strip()[:20]
        # Направление сотрудника: доли корп/розн, в сумме строго 1.0 (обязательное поле)
        try:
            dir_corp = float(body.get('dir_corp', ''))
            dir_retail = float(body.get('dir_retail', ''))
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'Укажите направление сотрудника'}), 400
        if dir_corp < 0 or dir_retail < 0 or abs((dir_corp + dir_retail) - 1.0) > 1e-6:
            return jsonify({'success': False, 'error': 'Направление задано неверно: доли корп+розн должны давать 1'}), 400
        if fired_date and not _valid_date(fired_date):
            fired_date = ''
        if not fired:
            fired_date = ''
        if hired_date and not _valid_date(hired_date):
            hired_date = ''
        # PATCH v1.0.6: дата увольнения не может быть раньше даты выхода
        if fired_date and hired_date and fired_date < hired_date:
            return jsonify({'success': False, 'error': 'Дата увольнения раньше даты выхода на работу'}), 400
        if not name:
            return jsonify({'success': False, 'error': 'Имя обязательно'}), 400

        u = current_user(db)
        need = 'action.employee.edit' if emp_id else 'action.employee.create'
        if not user_has(db, u, need):
            return jsonify({'success': False, 'error': 'forbidden', 'need': need}), 403

        data = _data(db)
        if department_id and not any(d['id'] == department_id for d in data['departments']):
            department_id = ''

        if not emp_id:
            base = _slugify(name)
            emp_id = base
            i = 1
            existing = {e['id'] for e in data['employees']}
            while emp_id in existing:
                i += 1
                emp_id = f'{base}_{i}'

        created = db.upsert_employee(emp_id, name, color, role, department_id, fired, fired_date, hired_date, dir_corp, dir_retail)
        _audit(db, u, 'create' if created else 'update', 'employee', emp_id, {'name': name})

        # Пользователь под нового сотрудника больше не создаётся автоматически:
        # в системе пока только администраторы и гость (решение 10.11.2026).
        _AUTO_USER_FOR_EMPLOYEE = False
        try:
            existing_user = db.query_one(
                'SELECT id FROM users WHERE employee_id=?', (emp_id,)
            )
            if _AUTO_USER_FOR_EMPLOYEE and not existing_user:
                base = _translit_username(name)
                uname = base
                i = 1
                while db.user_get_by_name(uname):
                    i += 1
                    uname = f'{base}_{i}'
                # PATCH v2: hash_kody (кириллица)
                new_uid = db.user_create(
                    uname, hash_kody('123456'), 'user', name, emp_id
                )
                db.user_permissions_set(
                    new_uid, {k: True for k in DEFAULT_USER_PERMISSIONS}
                )
                _audit(db, u, 'create', 'user', new_uid, {'username': uname, 'auto': True})
        except Exception as e:
            print(f'[employee_save] auto-create user failed: {e}')

        return jsonify({'success': True, 'id': emp_id, 'created': created})

    @app.route('/api/tracker/employee/delete', methods=['POST'])
    @login_required
    @permission_required('action.employee.delete')
    def api_employee_delete():
        emp_id = str((request.get_json() or {}).get('id', '')).strip()
        if not emp_id:
            return jsonify({'success': False, 'error': 'Не указан id'}), 400
        # PATCH v1.0.8: 404 если сотрудник не найден
        if not db.query_one('SELECT id FROM employees WHERE id=?', (emp_id,)):
            return jsonify({'success': False, 'error': 'Сотрудник не найден'}), 404
        # PATCH v2: сохраняем логи по умолчанию (drop_logs=False)
        db.delete_employee(emp_id, drop_logs=False)
        _audit(db, current_user(db), 'delete', 'employee', emp_id, {})
        return jsonify({'success': True})

    @app.route('/api/tracker/employee/vacation/add', methods=['POST'])
    @login_required
    @permission_required('action.employee.vacation.edit')
    def api_vacation_add():
        body = request.get_json() or {}
        emp_id = str(body.get('employee_id', '')).strip()
        dfrom = str(body.get('from', '')).strip()
        dto = str(body.get('to', '')).strip()
        vtype = str(body.get('type', 'vacation')).strip()
        if vtype not in ABSENCE_TYPES:
            vtype = 'vacation'
        comment = str(body.get('comment', '')).strip()[:200]
        if not emp_id:
            return jsonify({'success': False, 'error': 'Не указан сотрудник'}), 400
        if not _valid_date(dfrom) or not _valid_date(dto):
            return jsonify({'success': False, 'error': 'Некорректные даты'}), 400
        if dfrom > dto:
            dfrom, dto = dto, dfrom
        if db.employee_has_overlapping_vacation(emp_id, dfrom, dto):
            return jsonify({'success': False, 'error': 'Пересекается с другим периодом'}), 400
        db.add_vacation(emp_id, dfrom, dto, vtype, comment)
        _audit(db, current_user(db), 'create', 'vacation', emp_id,
               {'from': dfrom, 'to': dto, 'type': vtype})
        return jsonify({'success': True})

    @app.route('/api/tracker/employee/vacation/delete', methods=['POST'])
    @login_required
    @permission_required('action.employee.vacation.edit')
    def api_vacation_delete():
        body = request.get_json() or {}
        emp_id = str(body.get('employee_id', '')).strip()
        # PATCH v1.0.6: сначала пробуем id, затем fallback на index
        vac_id = body.get('id')
        try:
            vac_id_int = int(vac_id) if vac_id is not None else None
        except (ValueError, TypeError):
            vac_id_int = None
        if vac_id_int is None:
            try:
                idx = int(body.get('index'))
            except (ValueError, TypeError):
                return jsonify({'success': False, 'error': 'Некорректный id/index'}), 400
            ok = db.delete_vacation(emp_id, idx)
            if not ok:
                return jsonify({'success': False, 'error': 'Период не найден'}), 404
            _audit(db, current_user(db), 'delete', 'vacation', emp_id, {'index': idx})
            return jsonify({'success': True})
        row = db.query_one(
            'SELECT id FROM employee_vacations WHERE id=? AND employee_id=?',
            (vac_id_int, emp_id),
        )
        if not row:
            return jsonify({'success': False, 'error': 'Период не найден'}), 404
        db.delete_vacation_by_id(vac_id_int)
        _audit(db, current_user(db), 'delete', 'vacation', emp_id, {'vacation_id': vac_id_int})
        return jsonify({'success': True})

    # ============================================================
    # API: DEPARTMENTS
    # ============================================================
    @app.route('/api/tracker/department/save', methods=['POST'])
    @login_required
    def api_department_save():
        body = request.get_json() or {}
        dep_id = str(body.get('id', '')).strip()
        name = str(body.get('name', '')).strip()[:80]
        color = str(body.get('color', '')).strip()[:20] or '#00897b'
        head_employee_id = str(body.get('head_employee_id', '')).strip()[:64]
        # штатная численность: пусто/невалидно -> NULL
        _hc_raw = body.get('headcount', None)
        headcount = None
        if _hc_raw not in (None, ''):
            try:
                headcount = int(_hc_raw)
                if headcount < 0:
                    headcount = 0
            except (TypeError, ValueError):
                headcount = None
        # PATCH — штатная численность по направлениям + экспертный коэф
        def _num_or_none(v, lo=0.0):
            if v in (None, ''):
                return None
            try:
                f = float(v)
            except (TypeError, ValueError):
                return None
            if f < lo:
                f = lo
            return f
        headcount_retail = _num_or_none(body.get('headcount_retail'))
        headcount_corp = _num_or_none(body.get('headcount_corp'))
        expert_coef_retail = _num_or_none(body.get('expert_coef_retail'))
        expert_coef_corp = _num_or_none(body.get('expert_coef_corp'))
        # общая штатная численность = розн + корп; должна быть целой
        _hr = headcount_retail or 0
        _hc = headcount_corp or 0
        if headcount_retail is not None or headcount_corp is not None:
            _total = _hr + _hc
            if abs(_total - round(_total)) > 1e-9:
                return jsonify({'success': False,
                                'error': 'Общая численность штата не может быть дробным числом'}), 400
            headcount = int(round(_total))
        if not name:
            return jsonify({'success': False, 'error': 'Название обязательно'}), 400
        u = current_user(db)
        need = 'action.department.edit' if dep_id else 'action.department.create'
        if not user_has(db, u, need):
            return jsonify({'success': False, 'error': 'forbidden', 'need': need}), 403
        if not dep_id:
            base = _slugify(name) or 'dept'
            dep_id = base
            i = 1
            existing = {d['id'] for d in db.query('SELECT id FROM departments')}
            while dep_id in existing:
                i += 1
                dep_id = f'{base}_{i}'
        if head_employee_id:
            _emp_ok = db.query_one('SELECT id FROM employees WHERE id=?', (head_employee_id,))
            if not _emp_ok:
                head_employee_id = ''
        try:
            created = db.upsert_department(dep_id, name, color, head_employee_id, headcount)
        except TypeError:
            try:
                created = db.upsert_department(dep_id, name, color, head_employee_id)
            except TypeError:
                created = db.upsert_department(dep_id, name, color)
        # PATCH — сохраняем штатную численность по направлениям и экспертные коэффициенты.
        # Поля, которых нет в запросе (например, форма «Редактировать банк» не шлёт
        # экспертные коэффициенты), берём из БД, чтобы не затереть их NULL.
        try:
            _prev = db.query_one('SELECT headcount_retail, headcount_corp, expert_coef_retail, '
                                 'expert_coef_corp FROM departments WHERE id=?', (dep_id,)) or {}
        except Exception:
            _prev = {}
        def _keep(key, val):
            if key in body:
                return val
            try:
                return _prev[key]
            except Exception:
                return val
        headcount_retail = _keep('headcount_retail', headcount_retail)
        headcount_corp = _keep('headcount_corp', headcount_corp)
        expert_coef_retail = _keep('expert_coef_retail', expert_coef_retail)
        expert_coef_corp = _keep('expert_coef_corp', expert_coef_corp)
        try:
            db.exec('UPDATE departments SET headcount_retail=?, headcount_corp=?, '
                    'expert_coef_retail=?, expert_coef_corp=? WHERE id=?',
                    (headcount_retail, headcount_corp,
                     expert_coef_retail, expert_coef_corp, dep_id))
        except Exception as _e:
            print(f'[dept save] headcount_dir update: {_e}')
        # name — аббревиатура банка, short_name держим равным ему; полное название — full_name.
        try:
            if 'full_name' in body:
                db.exec('UPDATE departments SET short_name=?, full_name=? WHERE id=?',
                        (name, str(body.get('full_name') or '').strip()[:120], dep_id))
            else:
                db.exec('UPDATE departments SET short_name=? WHERE id=?', (name, dep_id))
        except Exception as _e:
            print(f'[dept save] short_name/full_name: {_e}')
        _audit(db, u, 'create' if created else 'update', 'department', dep_id,
               {'name': name, 'head_employee_id': head_employee_id})
        return jsonify({'success': True, 'id': dep_id, 'created': created})

    @app.route('/api/tracker/departments/coefficients', methods=['POST'])
    @login_required
    @permission_required('action.department.edit')
    def api_department_coefficients():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or body.get('direction') not in ('corp', 'retail'):
            return jsonify({'success': False, 'error': 'Нужно направление corp или retail'}), 400
        items = body.get('items')
        if not isinstance(items, list) or not 1 <= len(items) <= 500:
            return jsonify({'success': False, 'error': 'Нужен список от 1 до 500 банков'}), 400

        def coefficient(value):
            if value is None or isinstance(value, str) and not value.strip():
                return None
            if isinstance(value, bool) or not isinstance(value, (int, float, str)):
                raise ValueError('Коэффициент должен быть конечным неотрицательным числом')
            try:
                number = float(value.replace(',', '.') if isinstance(value, str) else value)
            except (TypeError, ValueError, OverflowError):
                raise ValueError('Коэффициент должен быть конечным неотрицательным числом') from None
            if not math.isfinite(number) or number < 0:
                raise ValueError('Коэффициент должен быть конечным неотрицательным числом')
            return number

        prepared, ids = [], set()
        try:
            for item in items:
                if not isinstance(item, dict) or not {'id', 'value', 'expected_value'} <= item.keys():
                    raise ValueError('Нужны id, value и expected_value')
                dep_id = item['id']
                if not isinstance(dep_id, str) or not dep_id.strip() or dep_id != dep_id.strip() or dep_id in ids:
                    raise ValueError('Некорректный или повторный id банка')
                ids.add(dep_id)
                prepared.append((dep_id, coefficient(item['value']), coefficient(item['expected_value'])))
        except ValueError as e:
            return jsonify({'success': False, 'error': str(e)}), 400

        column = 'expert_coef_' + body['direction']
        user = current_user(db)
        departments = []
        with db.transaction() as tx:
            validated = []
            for dep_id, value, expected in prepared:
                row = tx.exec('SELECT id, expert_coef_corp, expert_coef_retail FROM departments WHERE id=?',
                              (dep_id,)).fetchone()
                if row is None:
                    return jsonify({'success': False, 'error': 'Банк не найден: ' + dep_id}), 409
                row = dict(row)
                if row[column] != expected:
                    return jsonify({'success': False, 'error': 'Коэффициент уже изменён: ' + dep_id}), 409
                validated.append((row, value))
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            for row, value in validated:
                previous = row[column]
                if previous != value:
                    tx.exec('UPDATE departments SET ' + column + '=? WHERE id=?', (value, row['id']))
                    tx.exec('INSERT INTO audit_log (ts,user_id,username,kind,entity,entity_id,details) '
                            'VALUES (?,?,?,?,?,?,?)',
                            (now, user.get('id'), user.get('username', ''), 'update', 'department', row['id'],
                             json.dumps({'source': 'planning_coefficients', 'direction': body['direction'],
                                         'before': {column: previous}, 'after': {column: value}}, ensure_ascii=False)))
                    row[column] = value
                departments.append(row)
        return jsonify({'success': True, 'departments': departments})

    @app.route('/api/tracker/department/delete', methods=['POST'])
    @login_required
    @permission_required('action.department.delete')
    def api_department_delete():
        dep_id = str((request.get_json() or {}).get('id', '')).strip()
        if not dep_id:
            return jsonify({'success': False, 'error': 'Не указан id'}), 400
        # PATCH v1.0.8: 404 если отдел не найден
        if not db.query_one('SELECT id FROM departments WHERE id=?', (dep_id,)):
            return jsonify({'success': False, 'error': 'Отдел не найден'}), 404
        db.delete_department(dep_id)
        _audit(db, current_user(db), 'delete', 'department', dep_id, {})
        return jsonify({'success': True})

    # ============================================================
    # API: TEAMS
    # ============================================================
    @app.route('/api/tracker/team/save', methods=['POST'])
    @login_required
    def api_team_save():
        body = request.get_json() or {}
        team_id = str(body.get('id', '')).strip()
        name = str(body.get('name', '')).strip()[:80]
        department_id = str(body.get('department_id', '')).strip()
        manager_id = str(body.get('manager_id', '')).strip()
        members = body.get('member_ids', [])
        if not isinstance(members, list):
            members = []
        members = [str(m).strip() for m in members if str(m).strip()]
        if not name:
            return jsonify({'success': False, 'error': 'Название обязательно'}), 400
        u = current_user(db)
        need = 'action.team.edit' if team_id else 'action.team.create'
        if not user_has(db, u, need):
            return jsonify({'success': False, 'error': 'forbidden', 'need': need}), 403
        data = _data(db)
        valid_depts = {d['id'] for d in data['departments']}
        valid_emps = {e['id'] for e in data['employees']}
        if department_id and department_id not in valid_depts:
            department_id = ''
        if manager_id and manager_id not in valid_emps:
            manager_id = ''
        members = [m for m in members if m in valid_emps]
        if manager_id and manager_id not in members:
            members.append(manager_id)
        if not team_id:
            base = _slugify(name) or 'team'
            team_id = base
            i = 1
            existing = {t['id'] for t in db.query('SELECT id FROM teams')}
            while team_id in existing:
                i += 1
                team_id = f'{base}_{i}'
        created = db.upsert_team(team_id, name, department_id, manager_id, members)
        _audit(db, u, 'create' if created else 'update', 'team', team_id, {'name': name})
        return jsonify({'success': True, 'id': team_id, 'created': created})

    @app.route('/api/tracker/team/delete', methods=['POST'])
    @login_required
    @permission_required('action.team.delete')
    def api_team_delete():
        tid = str((request.get_json() or {}).get('id', '')).strip()
        if not tid:
            return jsonify({'success': False, 'error': 'Не указан id'}), 400
        # PATCH v1.0.8: 404 если команда не найдена
        if not db.query_one('SELECT id FROM teams WHERE id=?', (tid,)):
            return jsonify({'success': False, 'error': 'Команда не найдена'}), 404
        db.delete_team(tid)
        _audit(db, current_user(db), 'delete', 'team', tid, {})
        return jsonify({'success': True})

    # ============================================================
    # API: TASKS
    # ============================================================
    @app.route('/api/tracker/task/save', methods=['POST'])
    @login_required
    def api_task_save():
        if (current_user(db) or {}).get('role') not in ('admin', 'superadmin'):
            return jsonify({'success': False, 'error': 'Редактирование доступно только администратору'}), 403
        body = request.get_json() or {}
        task_id = str(body.get('id', '')).strip()
        name = str(body.get('name', '')).strip()[:200]
        icon = str(body.get('icon', '')).strip()[:8] or '📋'
        description = str(body.get('description', '')).strip()[:2000]
        # Описание больше не редактируется в карточке: если клиент его не прислал — сохраняем прежнее
        _old_row = db.query_one('SELECT * FROM tasks WHERE id=?', (task_id,)) if task_id else None
        if 'description' not in body and _old_row:
            description = str(_old_row.get('description') or '')
        # КМ: формат XX-XXXXX (только цифры); тип определяется автоматически из вида задачи. Не присланы — не трогаем.
        km = str(body.get('km', '') or '').strip() if 'km' in body else str((_old_row or {}).get('km') or '')
        if km and not _KM_RE.match(km):
            return jsonify({'success': False, 'error': 'КМ должен быть в формате XX-XXXXX, где X — цифра'}), 400
        # audit_type будет переопределён после извлечения task_kind + other_subkind
        audit_type = str((_old_row or {}).get('audit_type') or '')
        # Итоговый документ: только номер, формат не проверяется. Не прислан — не трогаем.
        if 'final_doc_no' in body:
            final_doc_no = ' '.join(str(body.get('final_doc_no') or '').split())[:FINAL_DOC_NO_MAX]
        else:
            final_doc_no = str((_old_row or {}).get('final_doc_no') or '')
        status = str(body.get('status', 'active')).strip()[:20]
        deadline = str(body.get('deadline') or '').strip()[:20] if 'deadline' in body else str((_old_row or {}).get('deadline') or '')
        start_date = str(body.get('start_date', '')).strip()[:20]
        completed_at = str(body.get('completed_at', '')).strip()[:20]
        folder = str(body.get('folder', '')).strip()[:2000]
        order_ref = str(body.get('order_ref', '')).strip()[:1000]
        # PATCH tasks-stages: тип задачи, карман, даты начала этапов
        from db import (TASK_TYPES as _TASK_TYPES,
                        TASK_STAGE_ORDER as _STAGE_ORDER)
        from directions import norm_task_type as _ntt, dirs_of as _dirs_of
        task_type = str(body.get('task_type', '')).strip()
        if task_type not in _TASK_TYPES:
            task_type = _ntt(task_type)
        pocket = str(body.get('pocket', '')).strip()[:200]
        # Карман — строго из справочника карманов выбранного направления.
        # Старое значение проверки (до справочника) сохраняется, пока его не поменяли.
        if pocket and body.get('pocket_manual') is not True:
            try:
                _old_pk = db.query_one('SELECT pocket, task_type FROM tasks WHERE id=?',
                                       (str(body.get('id', '')).strip(),)) or {}
                _keep_old = ((_old_pk.get('pocket') or '').strip() == pocket
                             and (_old_pk.get('task_type') or '') == task_type)
                if not _keep_old:
                    _pdirs = _dirs_of(task_type) or ('корпоративная', 'розничная')
                    # карманы ведутся по годам: год проверки — по дате начала
                    _py = str(body.get('start_date', '') or '').strip()[:4]
                    _py = int(_py) if _py.isdigit() else datetime.now().year
                    if not db.query_one('SELECT id FROM pockets WHERE name=? AND direction IN (%s) AND is_active=1 AND year=?'
                                        % ','.join('?' * len(_pdirs)), (pocket, *_pdirs, _py)):
                        return jsonify({'success': False, 'error': 'Карман «%s» не найден среди открытых карманов направления «%s» на %d год. Выберите из списка или добавьте его в «🗂 Карманы → 📋 Справочник и планы»' % (pocket, task_type, _py)}), 400
            except Exception as _pe:
                print(f'[task_save] pocket check: {_pe}')
        # п.4: «Ответственные» — несколько имён; новые имена только из справочника (ЦА + сотрудники ТБ),
        # имена, уже стоящие у задачи (например, из Excel с ⚠), сохраняются как есть
        try:
            curator = responsibles.check_save(db, body.get('curator', ''), (_old_row or {}).get('curator', ''),
                                              required=False)
        except ValueError as _ce:
            return jsonify({'success': False, 'error': str(_ce)}), 400
        # Вид задачи: 'audit' (аудиторская проверка) | 'other' (другое) + коэф. нагрузки
        task_kind = str(body.get('task_kind', 'audit')).strip()
        if task_kind not in ('audit', 'other'):
            task_kind = 'audit'
        import audit_map_import as _other_map
        other_ms = None
        if task_kind == 'other':
            old = _old_row or {}
            other_ms = (_other_map.canon_status(body.get('map_status')) if 'map_status' in body
                        else _other_map.other_status(old) if old else 'План')
            if other_ms not in _other_map.OTHER_STATUSES:
                return jsonify({'success': False, 'error': 'Недопустимый статус задачи «Другое»'}), 400
            if ((other_ms == 'Завершено' or status in ('done', 'archived'))
                    and _other_map.other_status(old) != 'Завершено'):
                return jsonify({'success': False, 'error': '«Завершено» ставится только согласованием рейтинга'}), 400
            if 'map_status' not in body and 'status' in body and status == 'cancelled':
                other_ms = 'Отмена'
            status = _other_map.other_tracker_status(other_ms)
        load_coef = body.get('load_coef')
        # PATCH tasks-lead: руководитель проверки (банк обязателен, сотрудник опц.)
        lead_department = str(body.get('lead_department', '')).strip()
        lead_employee = str(body.get('lead_employee', '')).strip()
        _stages_raw = body.get('stages', {})
        if not isinstance(_stages_raw, dict):
            return jsonify({'success': False, 'error': 'Некорректный формат этапов'}), 400
        stages = {}
        for _sk in _STAGE_ORDER:
            if _sk not in _stages_raw:
                continue
            _value = _stages_raw[_sk]
            _sv = _value.get('start', (_old_row or {}).get('stage_%s_start' % _sk, '')) if isinstance(_value, dict) else _value
            _sv = str(_sv or '').strip()
            if _sv and not _valid_date(_sv):
                return jsonify({'success': False, 'error': 'Некорректная дата начала этапа'}), 400
            if isinstance(_value, dict):
                stages[_sk] = {'start': _sv}
                if 'end' in _value:
                    _ev = str(_value['end'] or '').strip()
                    if _ev and not _valid_date(_ev):
                        return jsonify({'success': False, 'error': 'Некорректная дата окончания этапа'}), 400
                    stages[_sk]['end'] = _ev
            else:
                stages[_sk] = _sv  # старый клиент не присылает end: не стираем его
        stage_ends = body.get('stage_ends', {})
        if not isinstance(stage_ends, dict):
            return jsonify({'success': False, 'error': 'Некорректный формат окончаний этапов'}), 400
        for _sk, _ev in stage_ends.items():
            if _sk in _STAGE_ORDER and _ev and not _valid_date(str(_ev).strip()):
                return jsonify({'success': False, 'error': 'Некорректная дата окончания этапа'}), 400
        # PATCH v1.0.18: метка «очень срочная»
        is_urgent = bool(body.get('is_urgent', False))
        # PATCH v1.0.19: несколько ссылок с описанием
        _links_raw = body.get('links') or []
        if not isinstance(_links_raw, list):
            _links_raw = []
        links = []
        for _lk in _links_raw[:30]:
            if isinstance(_lk, str):
                _u = _lk.strip()
                _d = ''
            elif isinstance(_lk, dict):
                _u = str(_lk.get('url', '')).strip()
                _d = str(_lk.get('description', '')).strip()[:200]
            else:
                continue
            if not _u:
                continue
            links.append({'url': _u[:1000], 'description': _d})
        # PATCH v1.0.32: приказы/распоряжения как список {description, value}
        _orders_raw = body.get('orders') or []
        if not isinstance(_orders_raw, list):
            _orders_raw = []
        orders = []
        for _o in _orders_raw[:50]:
            if not isinstance(_o, dict):
                continue
            _od = str(_o.get('description', '')).strip()[:200]
            _ov = str(_o.get('value', '')).strip()[:1000]
            if not _ov and not _od:
                continue
            _oty = str(_o.get('type') or 'order').strip()
            orders.append({'type': _oty if _oty in ('order', 'directive', 'sz', 'other') else 'order',
                           'description': _od, 'value': _ov})
        if start_date and not _valid_date(start_date):
            start_date = ''
        if completed_at and not _valid_date(completed_at):
            completed_at = ''
        if deadline and not _valid_date(deadline):
            return jsonify({'success': False, 'error': 'Некорректный дедлайн'}), 400
        # PATCH v1.0.6: дата начала не может быть позже дедлайна
        if start_date and deadline and start_date > deadline:
            return jsonify({'success': False, 'error': 'Дата начала позже дедлайна'}), 400
        if status not in TASK_STATUS_LABELS:
            status = 'active'

        tags_raw = body.get('tags', [])
        if isinstance(tags_raw, str):
            tags = [t.strip() for t in tags_raw.split(',') if t.strip()][:20]
        elif isinstance(tags_raw, list):
            tags = [str(t).strip()[:40] for t in tags_raw if str(t).strip()][:20]
        else:
            tags = []
        clean_tags = []
        seen = set()
        for tag in tags:
            tag = tag.lstrip('#').replace(' ', '_').lower()
            if not tag or tag in seen:
                continue
            seen.add(tag)
            clean_tags.append(tag)
        tags = clean_tags[:20]

        assignees = body.get('assignees', [])
        if not isinstance(assignees, list):
            assignees = []
        assignees = [str(a).strip() for a in assignees if str(a).strip()]

        dep_ids_raw = body.get('department_ids', [])
        if isinstance(dep_ids_raw, str):
            dep_ids_raw = [dep_ids_raw.strip()] if dep_ids_raw.strip() else []
        if not isinstance(dep_ids_raw, list):
            dep_ids_raw = []
        dep_ids = [str(x).strip() for x in dep_ids_raw if str(x).strip()]
        # PATCH dashboards: доля участия банка в проверке {dep_id: 0..100}
        _shares_raw = body.get('department_shares') or {}
        department_shares = {}
        if isinstance(_shares_raw, dict):
            for _dk, _dv in _shares_raw.items():
                try:
                    _dvf = float(_dv)
                except (TypeError, ValueError):
                    continue
                if _dvf < 0: _dvf = 0.0
                if _dvf > 100: _dvf = 100.0
                department_shares[str(_dk).strip()] = _dvf

        if not name:
            return jsonify({'success': False, 'error': 'Название обязательно'}), 400

        u = current_user(db)
        need = 'action.task.edit' if task_id else 'action.task.create'
        if not user_has(db, u, need):
            return jsonify({'success': False, 'error': 'forbidden', 'need': need}), 403

        data = _data(db)
        valid_depts = {d['id'] for d in data['departments']}
        valid_emps = {e['id'] for e in data['employees']}
        dep_ids = [x for x in dep_ids if x in valid_depts]
        if dep_ids:
            allowed = {e['id'] for e in data['employees']
                       if e.get('department_id') in dep_ids}
            assignees = [a for a in assignees if a in allowed]
        else:
            assignees = [a for a in assignees if a in valid_emps]

        # PATCH tasks-lead: руководитель проверки.
        # Банк-руководитель обязателен и должен быть среди банков-участников.
        # Сотрудник-руководитель опционален; если задан — должен работать
        # в банке-руководителе.
        # Подвид «Другого», привязка к проверке и прерывистые периоды
        _old_row = db.query_one('SELECT parent_task_id, other_subkind, periods_json FROM tasks WHERE id=?',
                                (task_id,)) if task_id else None
        other_subkind = str(body['other_subkind'] if 'other_subkind' in body
                            else ((_old_row or {}).get('other_subkind') or '')).strip()
        # Автоматически определяем audit_type из вида задачи + подвида (единственный авторитетный источник)
        audit_type = _SUBKIND_AUDIT_TYPE.get(
            'audit' if task_kind == 'audit' else (other_subkind if other_subkind in _SUBKIND_AUDIT_TYPE else 'other'),
            audit_type
        )
        parent_task_id = str(body['parent_task_id'] if 'parent_task_id' in body
                             else ((_old_row or {}).get('parent_task_id') or '')).strip()
        if 'periods' in body:
            _pr = body.get('periods') or []
        else:
            try:
                _pr = json.loads((_old_row or {}).get('periods_json') or '[]')
            except Exception:
                _pr = []
        periods = []
        if isinstance(_pr, list):
            for _p in _pr[:20]:
                if not isinstance(_p, dict):
                    continue
                _a = str(_p.get('start') or '').strip()[:10]
                _b = str(_p.get('end') or '').strip()[:10] or _a
                if not _valid_date(_a) or not _valid_date(_b):
                    continue
                if _b < _a:
                    return jsonify({'success': False, 'error': f'Период {_a} — {_b}: конец раньше начала'}), 400
                periods.append({'start': _a, 'end': _b})
        periods.sort(key=lambda x: x['start'])
        for _k in range(1, len(periods)):
            if periods[_k]['start'] <= periods[_k - 1]['end']:
                return jsonify({'success': False, 'error': 'Периоды задачи пересекаются'}), 400
        bank_loads = {}
        if task_kind != 'other':
            other_subkind, parent_task_id, periods = '', '', []
        else:
            if other_subkind not in ('audit_extra', 'ck', 'other'):
                other_subkind = 'other'
            if other_subkind != 'audit_extra':
                parent_task_id = ''
            if periods:
                start_date = periods[0]['start']
                # Периоды не переписывают baseline: deadline только из явного поля.
        if task_kind == 'other' and other_subkind == 'audit_extra':
            _par = db.query_one('SELECT id, status, task_kind, task_type, pocket FROM tasks WHERE id=?',
                                (parent_task_id,)) if parent_task_id else None
            if not _par or (_par.get('task_kind') or 'audit') != 'audit':
                return jsonify({'success': False, 'error': 'Выберите проверку, к которой относится задача'}), 400
            _old_parent = (_old_row or {}).get('parent_task_id') or ''
            if _par.get('status') not in ('planning', 'approved', 'active') and _old_parent != parent_task_id:
                return jsonify({'success': False, 'error': 'Привязать можно только к проверке в статусе Планирование, Утверждена или Активна'}), 400
            _par_deps = [r['department_id'] for r in db.query(
                'SELECT department_id FROM task_departments WHERE task_id=?', (parent_task_id,))]
            dep_ids = [d for d in dep_ids if d in _par_deps] or list(_par_deps)
            task_type = _par.get('task_type') or ''
            pocket = _par.get('pocket') or ''
        if task_kind == 'other':
            # Задача «Другое»: нет банка-руководителя и этапов.
            # Обязателен коэффициент нагрузки (> 0), руководитель сбрасывается.
            try:
                _lc = float(load_coef)
            except (TypeError, ValueError):
                _lc = 0.0
            if not math.isfinite(_lc) or _lc <= 0 or _lc > 100:
                return jsonify({'success': False,
                                'error': 'Укажите коэффициент нагрузки (число больше нуля)'}), 400
            if not assignees and other_subkind != 'audit_extra':
                return jsonify({'success': False,
                                'error': 'Назначьте хотя бы одного сотрудника'}), 400
            load_coef = _lc
            # п.6: по умолчанию у всех участников одна «Нагрузка в неделю»; своя — только для отмеченных банков
            _bl_raw = (body.get('bank_loads') if 'bank_loads' in body else
                       _other_map.other_bank_loads(db.query_one('SELECT * FROM tasks WHERE id=?', (task_id,)) or {})) or {}
            if not isinstance(_bl_raw, dict):
                return jsonify({'success': False, 'error': 'Некорректный формат нагрузки банков'}), 400
            bank_loads = {}
            if isinstance(_bl_raw, dict):
                for _bk, _bv in _bl_raw.items():
                    _bk = str(_bk).strip()
                    if _bk not in dep_ids or _bv in (None, ''):
                        continue
                    try:
                        _bvf = float(str(_bv).replace(',', '.'))
                    except (TypeError, ValueError):
                        return jsonify({'success': False, 'error': 'Нагрузка банка должна быть числом'}), 400
                    if not __import__('math').isfinite(_bvf) or _bvf < 0 or _bvf > 100:
                        return jsonify({'success': False, 'error': 'Нагрузка банка — число от 0 до 100'}), 400
                    if abs(_bvf - _lc) > 1e-9:
                        bank_loads[_bk] = round(_bvf, 4)
            lead_department = ''
            lead_employee = ''
        else:
            if not dep_ids:
                return jsonify({'success': False,
                                'error': 'Нужно выбрать минимум один банк-участник'}), 400
            if not lead_department:
                return jsonify({'success': False,
                                'error': 'Укажите банк-руководитель проверки'}), 400
            if lead_department not in dep_ids:
                return jsonify({'success': False,
                                'error': 'Банк-руководитель должен быть среди банков-участников'}), 400
            if lead_employee:
                _emp_by_id = {e['id']: e for e in data['employees']}
                _le = _emp_by_id.get(lead_employee)
                if not _le or _le.get('department_id') != lead_department:
                    # Сотрудник не из банка-руководителя — не критично, просто сбрасываем
                    lead_employee = ''

        # PATCH 19 — проверка дубликатов имён задач (только при создании)
        if not task_id:
            def _norm_name(s):
                import re as _re_n
                return _re_n.sub(r'\s+', ' ', str(s or '').strip().lower())
            def _lev(a, b):
                if a == b:
                    return 0
                la, lb = len(a), len(b)
                if la == 0:
                    return lb
                if lb == 0:
                    return la
                prev = list(range(lb + 1))
                for i in range(1, la + 1):
                    cur = [i] + [0] * lb
                    for j in range(1, lb + 1):
                        cost = 0 if a[i-1] == b[j-1] else 1
                        cur[j] = min(cur[j-1] + 1, prev[j] + 1, prev[j-1] + cost)
                    prev = cur
                return prev[lb]
            _force_dup = bool(body.get('force_duplicate'))
            _name_norm = _norm_name(name)
            _exact = None
            _similar = []
            try:
                for _t in db.query('SELECT id, name FROM tasks'):
                    _tn = _norm_name(_t.get('name') or '')
                    if not _tn:
                        continue
                    if _tn == _name_norm:
                        _exact = {'id': _t['id'], 'name': _t.get('name') or ''}
                        break
                    if len(_name_norm) >= 5 and len(_tn) >= 5:
                        if _tn in _name_norm or _name_norm in _tn:
                            _similar.append({'id': _t['id'], 'name': _t.get('name') or ''})
                        elif _lev(_name_norm, _tn) <= 2:
                            _similar.append({'id': _t['id'], 'name': _t.get('name') or ''})
            except Exception as _e:
                print(f'[task_save] dup check failed: {_e}')
            if (_exact or _similar) and not _force_dup:
                return jsonify({
                    'success': False,
                    'error': 'duplicate_name',
                    'exact': _exact,
                    'similar': _similar[:5],
                    'message': 'Задача с таким или похожим названием уже существует',
                }), 409
            if (_exact or _similar) and _force_dup:
                _audit(db, u, 'create', 'task', '', {
                    'name': name, 'force_duplicate': True,
                    'exact_match': _exact['id'] if _exact else '',
                    'similar_count': len(_similar),
                })
        # PATCH 23 — автоназначение: сотрудник, создающий задачу, добавляется в assignees
        if not task_id:
            try:
                _u_emp = (u.get('employee_id') or '').strip()
                _is_admin = (u.get('role') in ('admin', 'superadmin'))
                if _u_emp and not _is_admin and _u_emp not in assignees:
                    assignees.append(_u_emp)
                    print(f'[task_save] auto-assign {_u_emp} to new task')
            except Exception as _e:
                print(f'[task_save] auto-assign failed: {_e}')
        # Доп. данные: новые строки без даты получают префикс «ДД.ММ.ГГГГ — » (журнал комментариев)
        try:
            import re as _re_f
            _old_f = (db.query_one('SELECT folder FROM tasks WHERE id=?', (task_id,)) or {}).get('folder', '') if task_id else ''
            _old_lines = set(l.strip() for l in str(_old_f or '').splitlines() if l.strip())
            _today_ru = datetime.now().strftime('%d.%m.%Y')
            _out = []
            for _ln in folder.splitlines():
                _st = _ln.strip()
                if _st and _st not in _old_lines and not _re_f.match(r'^\d{2}\.\d{2}\.\d{4}', _st):
                    _st = f'{_today_ru} — {_st}'
                if _st:
                    _out.append(_st)
            folder = '\n'.join(_out)[:2000]
        except Exception as _e:
            print(f'[task_save] folder dating failed: {_e}')
        _hist_old = _task_snapshot(db, task_id) if task_id else None
        now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        if not task_id:
            base = _slugify(name)
            task_id = base
            i = 1
            existing = {t['id'] for t in data['tasks']}
            while task_id in existing:
                i += 1
                task_id = f'{base}_{i}'
        if not start_date:
            start_date = now_str[:10]
        # PATCH v1.0.14: completed_at принимается от клиента как есть.
        # Пустое значение = «закрыта без даты». Автозаполнение today
        # перенесено на клиент (при переходе в done подставляется
        # сегодня, но админ может его стереть и сохранить).
        if status not in ('done', 'archived'):
            completed_at = ''

        try:
            created = db.upsert_task(task_id, {
                'name': name, 'icon': icon, 'description': description,
                'status': status, 'start_date': start_date, 'deadline': deadline,
                'completed_at': completed_at, 'folder': folder, 'order_ref': order_ref,
                'tags': tags, 'assignees': assignees, 'department_ids': dep_ids,
                'department_shares': department_shares,
                'created_at': now_str,
                'is_urgent': is_urgent,
                'links': links,
                'orders': orders,
                'task_type': task_type,
                'pocket': pocket,
                'curator': curator,
                'task_kind': task_kind,
                'load_coef': load_coef,
                'lead_department': lead_department,
                'lead_employee': lead_employee,
                'stages': stages,
                'stage_ends': stage_ends,
            })
        except ValueError as _ve:
            # PATCH tasks-stages: валидация пересечения этапов в db.upsert_task
            return jsonify({'success': False, 'error': str(_ve)}), 400
        try:
            if other_ms is not None:
                db.exec('UPDATE tasks SET map_status=?, status=? WHERE id=?', (other_ms, status, task_id))
            db.exec('UPDATE tasks SET parent_task_id=?, other_subkind=?, periods_json=?, bank_loads_json=? WHERE id=?',
                    (parent_task_id, other_subkind,
                     json.dumps(periods, ensure_ascii=False) if periods else '',
                     json.dumps(bank_loads, ensure_ascii=False) if bank_loads else '', task_id))
        except Exception as _e:
            print(f'[task_save] subkind/periods failed: {_e}')
        try:
            _is_audit = task_kind != 'other'
            db.exec('UPDATE tasks SET km=?, audit_type=?, final_doc_no=? WHERE id=?',
                    (km if _is_audit else '', audit_type if _is_audit else '',
                     final_doc_no if _is_audit else '', task_id))
        except Exception as _e:
            print(f'[task_save] km/audit_type/final_doc_no failed: {_e}')
        # PATCH v1.0.9: если админ вручную вернул задачу из done в другой
        # статус — снимаем метку авто (статус снова считается решением админа).
        try:
            if status != 'done':
                db.exec("UPDATE tasks SET auto_closed_at='' WHERE id=?", (task_id,))
        except Exception as _e:
            print(f'[task_save] reset auto_closed_at failed: {_e}')
        _hist_details = {'name': name, 'tags': tags}
        try:
            if created:
                _hist_details['status'] = status
            else:
                _hist_details['changes'] = _task_diff(_hist_old, _task_snapshot(db, task_id))
        except Exception as _e:
            print(f'[task_history] diff failed: {_e}')
        _audit(db, u, 'create' if created else 'update', 'task', task_id, _hist_details)
        try:
            app.config['PLUGIN_REGISTRY'].emit('on_task_save', user=u,
                                                task_id=task_id, created=created)
        except Exception:
            pass
        # PATCH v1.0.16: уведомление по вертикали о новой задаче
        if created:
            try:
                _notify_task_created(db, task_id, u)
            except Exception as _e:
                print(f'[notify] task_created hook failed: {_e}')
        from db import _compute_task_stages, TASK_STAGE_END_COLS
        saved = db.query_one('SELECT * FROM tasks WHERE id=?', (task_id,))
        saved_stages = _compute_task_stages(saved)
        return jsonify({'success': True, 'id': task_id, 'created': created,
                        'task': dict({k: saved.get(k) for k in TASK_STAGE_END_COLS},
                                     deadline=saved.get('deadline') or '', stages=saved_stages,
                                     ends={st['key']: st['end'] for st in saved_stages})})


    @app.route('/api/tracker/task/extend', methods=['POST'])
    @login_required
    def api_task_extend():
        if (current_user(db) or {}).get('role') not in ('admin', 'superadmin'):
            return jsonify({'success': False, 'error': 'Редактирование доступно только администратору'}), 403
        body = request.get_json() or {}
        task_id = str(body.get('id', '')).strip()
        days = int(body.get('days', 0))
        comment = str(body.get('comment', '')).strip()[:1000]
        if not task_id or days <= 0:
            return jsonify({'success': False, 'error': 'Некорректные данные'}), 400
        
        task = db.query_one("SELECT * FROM tasks WHERE id=?", (task_id,))
        if not task:
            return jsonify({'success': False, 'error': 'Задача не найдена'}), 404
        
        if task.get('status') != 'active':
            return jsonify({'success': False, 'error': 'Продлить можно только активную проверку'}), 400
            
        import json
        from datetime import datetime, timedelta
        
        # Получаем этапы
        stages_json = {}
        for k in ['подготовка', 'проверка_нжя', 'проверка_соглЦА', 'ос_проф', 'реализация_возражения', 'реализация_согласования', 'запас', 'оценка_тб']:
            if task.get(f'stage_{k}_start'):
                stages_json[k] = task.get(f'stage_{k}_start')
                
        initial_stages_json = task.get('initial_stages_json')
        if not initial_stages_json:
            initial_stages_json = json.dumps(stages_json)
            
        initial_start = task.get('initial_start_date') or task.get('start_date')
        initial_deadline = task.get('initial_deadline') or task.get('deadline')
        
        today_str = datetime.now().strftime('%Y-%m-%d')
        new_stages = {}
        
        for k, v in stages_json.items():
            if not v: continue
            if v > today_str:
                d = datetime.strptime(v, '%Y-%m-%d') + timedelta(days=days)
                new_stages[k] = d.strftime('%Y-%m-%d')
            else:
                new_stages[k] = v
                
        prev_deadline = task.get('extended_deadline') or task.get('deadline')
        new_deadline = ''
        if prev_deadline:
            d = datetime.strptime(prev_deadline, '%Y-%m-%d') + timedelta(days=days)
            new_deadline = d.strftime('%Y-%m-%d')
            
        # Обновляем БД
        try:
            with db.transaction() as tx:
                # Фиксируем initial если их не было
                tx.exec("UPDATE tasks SET initial_start_date=?, initial_deadline=?, initial_stages_json=? WHERE id=? AND (initial_start_date='' OR initial_start_date IS NULL)", (initial_start, initial_deadline, initial_stages_json, task_id))
                
                # Записываем историю
                tx.exec("""INSERT INTO task_extensions (task_id, extended_at, days_added, initial_start_date, initial_deadline, prev_deadline, new_deadline, initial_stages_json, prev_stages_json, new_stages_json, comment, created_by)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", 
                        (task_id, datetime.now().strftime('%Y-%m-%d %H:%M:%S'), days, initial_start, initial_deadline, prev_deadline, new_deadline, initial_stages_json, json.dumps(stages_json), json.dumps(new_stages), comment, current_user(db).get('name', '')))
                
                # Обновляем саму таску
                tx.exec("UPDATE tasks SET extended_deadline=?, deadline=? WHERE id=?", (new_deadline, new_deadline, task_id))
                for k, v in new_stages.items():
                    tx.exec(f"UPDATE tasks SET stage_{k}_start=? WHERE id=?", (v, task_id))
                    
            db._invalidate_cache()
            return jsonify({'success': True})
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500

    @app.route('/api/tracker/task/dates_history', methods=['GET'])
    @login_required
    def api_task_dates_history():
        task_id = request.args.get('id', '')
        if not task_id: return jsonify({'success': False})
        task = db.query_one("SELECT * FROM tasks WHERE id=?", (task_id,))
        if not task: return jsonify({'success': False})
        history = db.query("SELECT * FROM task_extensions WHERE task_id=? ORDER BY extended_at DESC", (task_id,))
        return jsonify({'success': True, 'task': task, 'history': history})

    @app.route('/api/tracker/task/history', methods=['GET'])
    @login_required
    def api_task_history():
        """Хронология проверки: создание, смены статусов, продления, изменения полей."""
        task_id = (request.args.get('id', '') or '').strip()
        if not task_id:
            return jsonify({'success': False, 'error': 'Не указан id'}), 400
        task = db.query_one('SELECT * FROM tasks WHERE id=?', (task_id,))
        if not task:
            return jsonify({'success': False, 'error': 'Задача не найдена'}), 404
        names = {}
        try:
            for r in db.query('SELECT username, display_name FROM users'):
                names[r.get('username') or ''] = r.get('display_name') or r.get('username') or ''
        except Exception:
            pass
        _hist_admin = (current_user(db) or {}).get('role') in ('admin', 'superadmin')
        events = []
        for r in db.query("SELECT ts, username, kind, details FROM audit_log "
                          "WHERE entity='task' AND entity_id=? ORDER BY ts, id", (task_id,)):
            try:
                det = json.loads(r.get('details') or '{}')
            except Exception:
                det = {}
            un = r.get('username') or ''
            who = 'система' if (not un or un.startswith('system')) else names.get(un, un)
            if not _hist_admin and isinstance(det, dict) and isinstance(det.get('changes'), list):
                # Изменения комментариев (folder) в хронологии — только администратору
                det['changes'] = [c for c in det['changes'] if not (isinstance(c, dict) and c.get('field') == 'folder')]
            events.append({'ts': r.get('ts') or '', 'kind': r.get('kind') or '', 'who': who,
                           'details': det if isinstance(det, dict) else {}})
        for x in db.query('SELECT * FROM task_extensions WHERE task_id=? ORDER BY extended_at', (task_id,)):
            events.append({'ts': x.get('extended_at') or '', 'kind': 'extend', 'who': x.get('created_by') or '',
                           'details': {'days': x.get('days_added'),
                                       'prev_deadline': x.get('prev_deadline') or '',
                                       'new_deadline': x.get('new_deadline') or '',
                                       'comment': x.get('comment') or ''}})
        if not any(e['kind'] == 'create' for e in events) and task.get('created_at'):
            events.append({'ts': task.get('created_at'), 'kind': 'create', 'who': '',
                           'details': {'inferred': True}})
        events.sort(key=lambda e: e['ts'] or '')
        return jsonify({'success': True, 'events': events, 'task': {
            k: task.get(k) or '' for k in ('id', 'name', 'status', 'start_date', 'deadline',
                                            'initial_start_date', 'initial_deadline')}})

    @app.route('/api/tracker/task/delete', methods=['POST'])
    @login_required
    @permission_required('action.task.delete')
    def api_task_delete():
        if (current_user(db) or {}).get('role') not in ('admin', 'superadmin'):
            return jsonify({'success': False, 'error': 'Удаление доступно только администратору'}), 403
        body = request.get_json() or {}
        tid = str(body.get('id', '')).strip()
        force = bool(body.get('force'))
        if not tid:
            return jsonify({'success': False, 'error': 'Не указан id'}), 400
        # PATCH 27 — проверка отметок
        _logs = db.query(
            'SELECT id, employee_id, date, hours, status FROM work_logs WHERE task_id=?',
            (tid,)
        )
        if _logs and not force:
            _emp_ids = sorted(set((l.get('employee_id') or '') for l in _logs if l.get('employee_id')))
            _emps = []
            for _eid in _emp_ids:
                _e = db.query_one('SELECT id, name FROM employees WHERE id=?', (_eid,))
                _emps.append({'id': _eid, 'name': (_e.get('name') if _e else _eid)})
            _dates = sorted(set((l.get('date') or '') for l in _logs if l.get('date')))
            return jsonify({
                'success': False,
                'error': 'task_has_logs',
                'logs_count': len(_logs),
                'employees': _emps,
                'dates_count': len(_dates),
                'first_date': _dates[0] if _dates else '',
                'last_date': _dates[-1] if _dates else '',
                'message': 'По задаче есть отметки выполнения',
            }), 409
        _snapshot = {'logs_deleted': len(_logs)} if _logs else {}
        # PATCH v2: передаём drop_logs=True — удаляем в одной транзакции с задачей
        db.delete_task(tid, drop_logs=bool(_logs))
        _u = current_user(db)
        _audit(db, _u, 'delete', 'task', tid, _snapshot)
        app.config['PLUGIN_REGISTRY'].emit('on_map_change', user=_u, reason='Удаление проверки', task_id=tid)
        return jsonify({'success': True, 'logs_deleted': len(_logs) if _logs else 0})

    # 2.0.3: удаление выделенных задач карты одной кнопкой — одной транзакцией, всё или ничего.
    # check=true — только сведения об отметках (для одного окна подтверждения), ничего не удаляет.
    # Без force задачи с отметками не удаляются (409 tasks_have_logs), как у одиночного удаления.
    @app.route('/api/tracker/tasks/delete', methods=['POST'])
    @login_required
    @permission_required('action.task.delete')
    def api_tasks_delete_many():
        if (current_user(db) or {}).get('role') not in ('admin', 'superadmin'):
            return jsonify({'success': False, 'error': 'Удаление доступно только администратору'}), 403
        body = request.get_json(silent=True)
        body = body if isinstance(body, dict) else {}
        raw = body.get('ids')
        if not isinstance(raw, list) or not raw or len(raw) > 5000:
            return jsonify({'success': False, 'error': 'Не выбраны задачи'}), 400
        ids = []
        for x in raw:
            if isinstance(x, bool) or not isinstance(x, (str, int)):
                return jsonify({'success': False, 'error': 'Неверный id задачи'}), 400
            v = str(x).strip()
            if not v:
                return jsonify({'success': False, 'error': 'Неверный id задачи'}), 400
            if v not in ids:
                ids.append(v)
        force = body.get('force') is True or body.get('force') == 1
        check = body.get('check') is True

        def _chunks(seq, n=400):
            for i in range(0, len(seq), n):
                yield seq[i:i + n]
        names, logs = {}, {}
        for part in _chunks(ids):
            ph = ','.join('?' * len(part))
            for r in db.query('SELECT id, name FROM tasks WHERE id IN (%s)' % ph, tuple(part)):
                names[r['id']] = r.get('name') or ''
            for r in db.query('SELECT task_id, COUNT(*) AS n FROM work_logs WHERE task_id IN (%s) GROUP BY task_id' % ph,
                              tuple(part)):
                logs[r['task_id']] = int(r['n'] or 0)
        missing = [i for i in ids if i not in names]
        if missing:
            return jsonify({'success': False, 'error': 'Часть выбранных задач уже удалена. Обновите страницу.',
                            'missing': missing}), 404
        info = {'count': len(ids), 'logs_count': sum(logs.values()),
                'tasks_with_logs': [{'id': t, 'name': names[t], 'logs_count': logs[t]} for t in ids if t in logs]}
        if check:
            return jsonify(dict(info, success=True, check=True))
        if logs and not force:
            return jsonify(dict(info, success=False, error='tasks_have_logs',
                                message='По части задач есть отметки выполнения')), 409
        with db.transaction() as tx:
            for tid in ids:
                for table in ('task_tags', 'task_assignees', 'task_departments', 'work_logs'):
                    tx.exec('DELETE FROM %s WHERE task_id=?' % table, (tid,))
                tx.exec('DELETE FROM tasks WHERE id=?', (tid,))
        _u = current_user(db)
        for tid in ids:
            det = {'name': names[tid], 'bulk': len(ids)}
            if logs.get(tid):
                det['logs_deleted'] = logs[tid]
            _audit(db, _u, 'delete', 'task', tid, det)
        app.config['PLUGIN_REGISTRY'].emit('on_map_change', user=_u, reason='Удаление проверок (%d)' % len(ids),
                                           task_id=ids[0])
        return jsonify({'success': True, 'deleted': len(ids), 'logs_deleted': info['logs_count']})

    # ============================================================
    # v1.2.7 — API: TASK MERGE
    # ============================================================
    @app.route('/api/tracker/task/merge', methods=['POST'])
    @login_required
    @permission_required('action.task.edit')
    def api_task_merge():
        body = request.get_json() or {}
        task_ids = body.get('task_ids') or []
        if not isinstance(task_ids, list) or len(task_ids) < 2:
            return jsonify({'success': False, 'error': 'Нужно минимум 2 задачи'}), 400
        task_ids = [str(t).strip() for t in task_ids if str(t).strip()]
        data = _data(db)
        existing = {t['id'] for t in data['tasks']}
        task_ids = [t for t in task_ids if t in existing]
        if len(task_ids) < 2:
            return jsonify({'success': False, 'error': 'Меньше двух существующих задач'}), 400
        survivor_id = str(body.get('survivor_id', '')).strip()
        if survivor_id not in task_ids:
            survivor_id = task_ids[0]
        merge_ids = [t for t in task_ids if t != survivor_id]
        keep = body.get('keep') or {}
        name = str(keep.get('name') or '').strip()[:200]
        icon = str(keep.get('icon') or '').strip()[:8] or '📋'
        description = str(keep.get('description') or '').strip()[:2000]
        status = str(keep.get('status') or 'active').strip()
        if status not in TASK_STATUS_LABELS:
            status = 'active'
        start_date = str(keep.get('start_date') or '').strip()[:20]
        deadline = str(keep.get('deadline') or '').strip()[:20]
        completed_at = str(keep.get('completed_at') or '').strip()[:20]
        _surv = next((t for t in data['tasks'] if t['id'] == survivor_id), {})
        name = (_surv.get('name') or '').strip() or 'Объединённая задача'
        icon = _surv.get('icon') or '📋'
        start_date = _surv.get('start_date') or ''
        deadline = _surv.get('deadline') or ''
        completed_at = _surv.get('completed_at') or ''
        status = _surv.get('status') or 'active'
        all_tags, all_assignees, all_deps = set(), set(), set()
        _descs, _folders, _orders = [], [], []
        _seen_desc, _seen_folder, _seen_order = set(), set(), set()
        for t in data['tasks']:
            if t['id'] in task_ids:
                for tag in (t.get('tags') or []): all_tags.add(tag)
                for a in (t.get('assignees') or []): all_assignees.add(a)
                for d in (t.get('department_ids') or []): all_deps.add(d)
                _d = (t.get('description') or '').strip()
                if _d and _d not in _seen_desc:
                    _seen_desc.add(_d)
                    _descs.append(_d)
                _f = (t.get('folder') or '').strip()
                if _f and _f not in _seen_folder:
                    _seen_folder.add(_f)
                    _folders.append(_f)
                _o = (t.get('order_ref') or '').strip()
                if _o and _o not in _seen_order:
                    _seen_order.add(_o)
                    _orders.append(_o)
        if _descs:
            description = '\n\n'.join(_descs)[:2000]
        _folder_merged = '\n'.join(_folders)[:2000]
        _order_merged = '\n'.join(_orders)[:1000]
        folder_field = _folder_merged
        order_ref_field = _order_merged
        if isinstance(body.get('tags'), list):
            all_tags = set(str(x).strip() for x in body['tags'] if str(x).strip())
        if isinstance(body.get('assignees'), list):
            all_assignees = set(str(x).strip() for x in body['assignees'] if str(x).strip())
        if isinstance(body.get('department_ids'), list):
            all_deps = set(str(x).strip() for x in body['department_ids'] if str(x).strip())
        valid_emps = {e['id'] for e in data['employees']}
        valid_deps = {d['id'] for d in data['departments']}
        all_assignees = all_assignees & valid_emps
        all_deps = all_deps & valid_deps
        try:
            with db.transaction() as tx:
                tx.exec(
                    'UPDATE tasks SET name=?, icon=?, description=?, status=?, '
                    'start_date=?, deadline=?, completed_at=?, folder=?, order_ref=? '
                    'WHERE id=?',
                    (name, icon, description, status, start_date, deadline, completed_at,
                     folder_field, order_ref_field, survivor_id))
                _ph = ','.join('?' * len(merge_ids))
                tx.exec('UPDATE work_logs SET task_id=? WHERE task_id IN (' + _ph + ')',
                        tuple([survivor_id] + merge_ids))
                tx.exec('DELETE FROM task_tags WHERE task_id=?', (survivor_id,))
                for tag in sorted(all_tags):
                    tx.exec('INSERT OR IGNORE INTO task_tags (task_id, tag) VALUES (?,?)', (survivor_id, tag))
                tx.exec('DELETE FROM task_assignees WHERE task_id=?', (survivor_id,))
                for a in sorted(all_assignees):
                    tx.exec('INSERT OR IGNORE INTO task_assignees (task_id, employee_id) VALUES (?,?)', (survivor_id, a))
                tx.exec('DELETE FROM task_departments WHERE task_id=?', (survivor_id,))
                for d in sorted(all_deps):
                    tx.exec('INSERT OR IGNORE INTO task_departments (task_id, department_id) VALUES (?,?)', (survivor_id, d))
                for mid in merge_ids:
                    tx.exec('DELETE FROM task_tags WHERE task_id=?', (mid,))
                    tx.exec('DELETE FROM task_assignees WHERE task_id=?', (mid,))
                    tx.exec('DELETE FROM task_departments WHERE task_id=?', (mid,))
                    tx.exec('DELETE FROM tasks WHERE id=?', (mid,))
        except Exception as e:
            traceback.print_exc()
            return jsonify({'success': False, 'error': f'merge failed: {e}'}), 500
        _audit(db, current_user(db), 'merge', 'task', survivor_id,
               {'merged_ids': merge_ids, 'name': name})
        return jsonify({'success': True, 'survivor_id': survivor_id, 'merged_ids': merge_ids})

    # ============================================================
    # API: LOGS
    # ============================================================
    @app.route('/api/tracker/log/save', methods=['POST'])
    @login_required
    def api_log_save():
        body = request.get_json() or {}
        try:
            _dbg_path = Path(__file__).parent / 'trk_debug.log'
            with _dbg_path.open('a', encoding='utf-8') as _dbgf:
                _dbgf.write(f'{datetime.now().strftime("%H:%M:%S")} log_save task={body.get("task_id")} emp={body.get("employee_id")} id={body.get("id")} comment_len={len(str(body.get("comment") or ""))} merge={body.get("merge_into_task")}' + chr(10))
        except Exception:
            pass
        log_id_raw = body.get('id')
        employee_id = str(body.get('employee_id', '')).strip()
        task_id = str(body.get('task_id', '')).strip()
        date_str = str(body.get('date', '')).strip()
        comment = str(body.get('comment', '')).strip()[:2000]
        status = str(body.get('status', 'in_progress')).strip()[:20]
        link = str(body.get('link', '')).strip()[:500]
        # PATCH v1.0.4: описание + multi-поля
        _desc_from_body = str(body.get('description', '') or '').strip()[:2000]
        if _desc_from_body:
            comment = _desc_from_body
        _extra_raw = body.get('extra_data') or []
        if not isinstance(_extra_raw, list):
            _extra_raw = []
        extra_data = [str(x).strip()[:500] for x in _extra_raw if str(x or '').strip()][:30]
        _orders_raw = body.get('orders') or []
        if not isinstance(_orders_raw, list):
            _orders_raw = []
        orders = []
        for _o in _orders_raw[:30]:
            if not isinstance(_o, dict):
                continue
            _v = str(_o.get('value') or '').strip()[:1000]
            if not _v:
                continue
            _oty = str(_o.get('type') or 'order').strip()
            orders.append({
                'type': _oty if _oty in ('order', 'directive', 'sz', 'other') else 'order',
                'description': str(_o.get('description') or '').strip()[:200],
                'value': _v,
            })
        _links_raw = body.get('links') or []
        if not isinstance(_links_raw, list):
            _links_raw = []
        links = []
        for _l in _links_raw[:30]:
            if not isinstance(_l, dict):
                continue
            _u = str(_l.get('url') or '').strip()[:1000]
            if not _u:
                continue
            links.append({
                'description': str(_l.get('description') or '').strip()[:200],
                'url': _u,
            })
        try:
            hours = float(body.get('hours', 0) or 0)
        except (ValueError, TypeError):
            hours = 0
        hours = max(0.0, min(24.0, hours))
        hours = round(hours * 4) / 4

        _is_create = not log_id_raw
        # PATCH v1.0.6: минимум 30 минут работает и при редактировании
        if hours < 0.5:
            return jsonify({'success': False, 'error': 'Минимум 30 минут (0.5 ч)'}), 400
        # PATCH v1.0.19: запрет дубля отметки за день
        if _is_create and employee_id and task_id and _valid_date(date_str):
            _dup_row = db.query_one(
                'SELECT id, hours, comment FROM work_logs WHERE employee_id=? AND task_id=? AND date=? ORDER BY id DESC LIMIT 1',
                (employee_id, task_id, date_str),
            )
            if _dup_row:
                _emp_obj = db.query_one('SELECT name FROM employees WHERE id=?', (employee_id,))
                _tsk_obj = db.query_one('SELECT name FROM tasks WHERE id=?', (task_id,))
                return jsonify({
                    'success': False,
                    'error': 'already_logged_today',
                    'existing_id': _dup_row['id'],
                    'existing_hours': float(_dup_row.get('hours') or 0),
                    'employee_name': (_emp_obj or {}).get('name', employee_id),
                    'task_name': (_tsk_obj or {}).get('name', task_id),
                    'date': date_str,
                    'message': 'У этого сотрудника уже есть отметка за этот день по этой задаче',
                }), 409
        if not employee_id:
            return jsonify({'success': False, 'error': 'Выберите сотрудника'}), 400
        if not task_id:
            return jsonify({'success': False, 'error': 'Выберите задачу'}), 400
        if not _valid_date(date_str):
            return jsonify({'success': False, 'error': 'Некорректная дата'}), 400
        if not db.query_one('SELECT id FROM employees WHERE id=?', (employee_id,)):
            return jsonify({'success': False, 'error': 'Сотрудник не найден'}), 400
        if not db.query_one('SELECT id FROM tasks WHERE id=?', (task_id,)):
            return jsonify({'success': False, 'error': 'Задача не найдена'}), 400
        if status not in STATUS_LABELS:
            status = 'in_progress'

        u = current_user(db)
        now_merge = datetime.now().strftime('%Y-%m-%d %H:%M')
        if not log_id_raw:
            _existing_merge = db.query_one(
                'SELECT * FROM work_logs WHERE employee_id=? AND task_id=? AND date=? ORDER BY id DESC LIMIT 1',
                (employee_id, task_id, date_str)
            )
            if _existing_merge:
                _old_c = (_existing_merge.get('comment') or '').strip()
                _old_l = (_existing_merge.get('link') or '').strip()
                _old_h = float(_existing_merge.get('hours') or 0)
                _parts_c = []
                if _old_c:
                    _parts_c.append(_old_c)
                if comment:
                    _parts_c.append('[' + now_merge + '] ' + comment)
                _merged_c = '\n'.join(_parts_c)[:2000]
                _parts_l = []
                if _old_l:
                    _parts_l.append(_old_l)
                if link and link != _old_l:
                    _parts_l.append('[' + now_merge + '] ' + link)
                _merged_l = '\n'.join(_parts_l)[:500]
                _total_h = round((_old_h + hours) * 4) / 4
                if _total_h > 24:
                    _total_h = 24.0
                log_id_raw = _existing_merge['id']
                comment = _merged_c
                link = _merged_l
                hours = _total_h
        if log_id_raw:
            existing = db.query_one('SELECT * FROM work_logs WHERE id=?', (log_id_raw,))
            if not existing:
                return jsonify({'success': False, 'error': 'Отметка не найдена'}), 404
            own = (existing['employee_id'] == (u.get('employee_id') or ''))
            if own:
                if not (user_has(db, u, 'action.log.edit.own')
                        or user_has(db, u, 'action.log.edit.any')):
                    return jsonify({'success': False, 'error': 'forbidden'}), 403
            else:
                if not user_has(db, u, 'action.log.edit.any'):
                    return jsonify({'success': False, 'error': 'forbidden'}), 403
        else:
            if not user_has(db, u, 'action.log.create'):
                return jsonify({'success': False, 'error': 'forbidden'}), 403
            if not user_has(db, u, 'action.log.edit.any'):
                my_emp = u.get('employee_id') or ''
                if not my_emp or employee_id != my_emp:
                    return jsonify({
                        'success': False,
                        'error': 'Можно вносить отметки только за себя'
                    }), 403

        # PATCH v1.0.6: проверка 8 часов работает и при редактировании.
        # Редактируемая отметка исключается из суммы, чтобы не считать её дважды.
        if hours > 0:
            _existing = db.query(
                'SELECT id, task_id, hours FROM work_logs WHERE employee_id=? AND date=?',
                (employee_id, date_str)
            )
            if log_id_raw:
                _cur_id = int(log_id_raw)
                _existing = [r for r in _existing if r['id'] != _cur_id]
            _sum_existing = sum(float(r.get('hours') or 0) for r in _existing)
            if _sum_existing + hours > 8 + 1e-6:
                _action = str(body.get('overflow_action') or '').strip()
                if _action == 'accept':
                    pass
                elif _action == 'distribute':
                    _existing_pos = [r for r in _existing if float(r.get('hours') or 0) > 0]
                    _all_hours = [float(r.get('hours') or 0) for r in _existing_pos] + [hours]
                    _n = len(_all_hours)
                    if _n >= 1:
                        _target = round((8.0 / _n) * 4) / 4
                        if _target < 0.5:
                            _target = 0.5
                        _last_val = round((8.0 - _target * (_n - 1)) * 4) / 4
                        if _last_val < 0.5:
                            _last_val = 0.5
                        _new_vals = [_target] * (_n - 1) + [_last_val]
                        _existing_sorted = sorted(_existing_pos, key=lambda r: (r.get('id') or 0))
                        _idx = 0
                        _update_pairs = []
                        for _r in _existing_sorted:
                            _update_pairs.append((_new_vals[_idx], _r['id']))
                            _idx += 1
                        hours = _new_vals[_idx] if _idx < len(_new_vals) else _target
                        with db.transaction() as _tx:
                            for _h, _lid in _update_pairs:
                                _tx.exec('UPDATE work_logs SET hours=? WHERE id=?', (_h, _lid))
                else:
                    return jsonify({
                        'success': False,
                        'error': 'daily_overflow',
                        'sum_existing': round(_sum_existing * 4) / 4,
                        'new_hours': hours,
                        'total': round((_sum_existing + hours) * 4) / 4,
                        'message': 'Превышение 8 часов за день',
                    }), 409
        # PATCH v1.0.4: сериализация multi-полей
        _extra_json = json.dumps(extra_data, ensure_ascii=False) if extra_data else '[]'
        _orders_json = json.dumps(orders, ensure_ascii=False) if orders else '[]'
        _links_json = json.dumps(links, ensure_ascii=False) if links else '[]'
        created = db.upsert_log(
            int(log_id_raw) if log_id_raw else None,
            {
                'employee_id': employee_id, 'task_id': task_id, 'date': date_str,
                'hours': hours, 'comment': comment, 'status': status, 'link': link,
                'extra_data_json': _extra_json,
                'orders_json': _orders_json,
                'links_json': _links_json,
            }
        )
        _audit(db, u, 'create' if created else 'update', 'log', log_id_raw or created,
               {'employee_id': employee_id, 'task_id': task_id,
                'date': date_str, 'hours': hours, 'status': status})
        try:
            app.config['PLUGIN_REGISTRY'].emit('on_log_save', user=u,
                                                log_id=created, created=created)
        except Exception:
            pass
        # PATCH v1.0.9: при любом сохранении лога к задаче проверяем
        # (а) все ли закрыли — если да, автозакрываем;
        # (б) не откатил ли кто-то auto-закрытую задачу назад.
        if task_id:
            try:
                _autoclose_if_all_done(db, task_id, u)
            except Exception as _e:
                print(f'[autoclose] hook failed: {_e}')
            try:
                _try_reopen_if_stale_autoclose(db, task_id, u)
            except Exception as _e:
                print(f'[reopen] hook failed: {_e}')
        # PATCH v1.0.20: уведомляем админов/руководителей о закрытии
        if status == 'done' and task_id and created:
            try:
                _notify_task_done(db, task_id, employee_id, u)
            except Exception as _e:
                print(f'[notify] hook failed: {_e}')
        # PATCH v1.0.4 + v1.0.15: при создании или правке отметки — пушим данные в задачу
        _merge_into_task = bool(body.get('merge_into_task'))
        _merge_info = None
        # PATCH v1.0.19: при обновлении отметки тоже сливаем (построчно),
        # чтобы добавленные строки описания/приказов/ссылок попадали в задачу.
        if task_id:
            try:
                _merge_info = _merge_log_data_into_task(
                    db, task_id, employee_id, u,
                    description=comment,
                    extra_data=extra_data,
                    orders=orders,
                    links=links,
                )
            except Exception as _e:
                print(f'[merge_log] failed: {_e}')
        _resp = {'success': True, 'created': created}
        if _merge_info:
            _resp['merge_info'] = _merge_info
        return jsonify(_resp)

    @app.route('/api/tracker/log/delete', methods=['POST'])
    @login_required
    def api_log_delete():
        try:
            log_id = int((request.get_json() or {}).get('id'))
        except (ValueError, TypeError):
            return jsonify({'success': False, 'error': 'Некорректный id'}), 400
        u = current_user(db)
        existing = db.query_one('SELECT * FROM work_logs WHERE id=?', (log_id,))
        if not existing:
            return jsonify({'success': False, 'error': 'Не найдено'}), 404
        own = (existing['employee_id'] == (u.get('employee_id') or ''))
        need = 'action.log.delete.own' if own else 'action.log.delete.any'
        if not user_has(db, u, need):
            return jsonify({'success': False, 'error': 'forbidden', 'need': need}), 403
        db.delete_log(log_id)
        _audit(db, u, 'delete', 'log', log_id,
               {'employee_id': existing.get('employee_id'),
                'task_id': existing.get('task_id')})
        # PATCH v1.0.9: удаление лога меняет картину «все ли закрыли»
        _task_id_del = existing.get('task_id')
        if _task_id_del:
            try:
                _autoclose_if_all_done(db, _task_id_del, u)
            except Exception as _e:
                print(f'[autoclose] delete hook failed: {_e}')
            try:
                _try_reopen_if_stale_autoclose(db, _task_id_del, u)
            except Exception as _e:
                print(f'[reopen] delete hook failed: {_e}')
        return jsonify({'success': True})

    @app.route('/api/tracker/log/copy_day', methods=['POST'])
    @login_required
    @permission_required('action.log.create')
    def api_log_copy_day():
        body = request.get_json() or {}
        src = str(body.get('source', '')).strip()
        dst = str(body.get('target', '')).strip()
        emp_filter = str(body.get('employee', '')).strip()
        if not _valid_date(src) or not _valid_date(dst) or src == dst:
            return jsonify({'success': False, 'error': 'Некорректные даты'}), 400
        u = current_user(db)
        my_emp = (u.get('employee_id') or '').strip()
        if not user_has(db, u, 'action.log.edit.any'):
            if not my_emp:
                return jsonify({'success': False, 'error': 'forbidden'}), 403
            if emp_filter and emp_filter != my_emp:
                return jsonify({'success': False, 'error': 'forbidden'}), 403
            emp_filter = my_emp
        else:
            if not emp_filter:
                return jsonify({
                    'success': False,
                    'error': 'Не указан сотрудник. Для копирования дня нужно выбрать, за кого копировать.',
                    'need_employee': True,
                }), 400
            if not db.query_one('SELECT id FROM employees WHERE id=?', (emp_filter,)):
                return jsonify({'success': False, 'error': 'Сотрудник не найден'}), 400
        copied = db.copy_day_logs(src, dst, emp_filter)
        _audit(db, current_user(db), 'create', 'log_copy', '',
               {'source': src, 'target': dst, 'employee': emp_filter})
        return jsonify({'success': True, 'copied': copied})

    @app.route('/api/tracker/log/clear_day', methods=['POST'])
    @login_required
    @permission_required('action.log.delete.any')
    def api_log_clear_day():
        body = request.get_json() or {}
        dk = str(body.get('date', '')).strip()
        emp = str(body.get('employee', '')).strip()
        if not _valid_date(dk):
            return jsonify({'success': False, 'error': 'Некорректная дата'}), 400
        n = db.clear_day_logs(dk, emp)
        _audit(db, current_user(db), 'delete', 'log_clear', dk,
               {'employee': emp, 'count': n})
        return jsonify({'success': True, 'deleted': n})

    # ============================================================
    # API: HOLIDAYS
    # ============================================================
    @app.route('/api/tracker/holiday/save', methods=['POST'])
    @login_required
    @permission_required('tab.settings')
    def api_holiday_save():
        body = request.get_json() or {}
        dk = str(body.get('date', '')).strip()
        name = str(body.get('name', '')).strip()[:100] or 'Праздник'
        if not _valid_date(dk):
            return jsonify({'success': False, 'error': 'Некорректная дата'}), 400
        db.set_holiday(dk, name)
        _audit(db, current_user(db), 'update', 'holiday', dk, {'name': name})
        return jsonify({'success': True})

    @app.route('/api/tracker/holiday/delete', methods=['POST'])
    @login_required
    @permission_required('tab.settings')
    def api_holiday_delete():
        dk = str((request.get_json() or {}).get('date', '')).strip()
        if not _valid_date(dk):
            return jsonify({'success': False, 'error': 'Некорректная дата'}), 400
        db.delete_holiday(dk)
        _audit(db, current_user(db), 'delete', 'holiday', dk, {})
        return jsonify({'success': True})

    # ============================================================
    # API: CALENDAR
    # ============================================================
    # ============================================================
    # API: ЭКСПОРТ «Планирование» — запланированные проверки (xlsx, 3 листа, без фильтров)
    # ============================================================
    @app.route('/api/tracker/export/planned')
    @login_required
    def api_export_planned():
        """Один файл: «Проверки» (planning/approved/active), «Карманы × план» (по годам),
        «По месяцам» (сколько проверок стартует в месяц). Фильтры экрана не учитываются."""
        from datetime import date, datetime as _dt, timedelta as _td
        from io import BytesIO
        from flask import send_file
        try:
            import openpyxl
            from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
            from openpyxl.utils import get_column_letter
        except ImportError:
            # openpyxl нет в окружении (как у «Текущей загрузки»): пишем xlsx встроенным писателем
            import xlsx_lite as openpyxl
            from xlsx_lite import Font, PatternFill, Alignment, Border, Side, get_column_letter

        data = db.load_all()
        today = date.today()
        PLANNED = ('planning', 'approved', 'active')
        DIRS = (('корпоративная', 'Корпоративное'), ('розничная', 'Розничное'))
        DIR_LBL = dict(DIRS)
        DOC_LBL = {'order': 'Приказ', 'directive': 'Распоряжение', 'sz': 'СЗ', 'other': 'Другое'}
        ST_FILL = {'planning': 'EDE7F6', 'approved': 'FDEBD0', 'active': 'D6EAF8'}
        deps = {d_['id']: d_ for d_ in data.get('departments') or []}
        emps = {e_['id']: e_ for e_ in data.get('employees') or []}
        hol = data.get('holidays') or {}
        hol = set(hol.keys()) if isinstance(hol, dict) else set(str(h_.get('date') if isinstance(h_, dict) else h_) for h_ in hol)

        def bank(did, short=False):
            d_ = deps.get(did) or {}
            if short:
                return (d_.get('short_name') or '').strip() or d_.get('name') or ''
            return d_.get('name') or ''

        def pd(s):
            try:
                return _dt.strptime(str(s or '').strip()[:10], '%Y-%m-%d').date()
            except Exception:
                return None

        def fmt(dd):
            return dd.strftime('%d.%m.%Y') if dd else ''

        def workdays(a, b):
            if not a or not b or b < a:
                return None
            n, x = 0, a
            while x <= b:
                if x.weekday() < 5 and x.isoformat() not in hol:
                    n += 1
                x += _td(days=1)
            return n

        def end_of(t):
            return pd(t.get('extended_deadline')) or pd(t.get('deadline'))

        audits = [t for t in data.get('tasks') or [] if (t.get('task_kind') or 'audit') == 'audit']
        planned = [t for t in audits if t.get('status') in PLANNED]
        planned.sort(key=lambda t: (t.get('start_date') or '9999', t.get('name') or ''))

        wb = openpyxl.Workbook()
        thin = Side(style='thin', color='BFC5CD')
        BRD = Border(left=thin, right=thin, top=thin, bottom=thin)
        HFILL = PatternFill('solid', fgColor='1F2937')
        HFONT = Font(bold=True, color='FFFFFF')
        SUBFILL = PatternFill('solid', fgColor='E5E7EB')
        TOTFILL = PatternFill('solid', fgColor='F3F4F6')
        WRAP = Alignment(wrap_text=True, vertical='top')
        CENTER = Alignment(horizontal='center', vertical='top')

        def title(ws, text, ncols):
            ws.cell(row=1, column=1, value=text).font = Font(bold=True, size=13)
            ws.cell(row=2, column=1, value='Сформировано ' + _dt.now().strftime('%d.%m.%Y %H:%M') +
                    ' · без фильтров экрана').font = Font(italic=True, color='6B7280')

        def header(ws, row, cols):
            for i, c in enumerate(cols, 1):
                cell = ws.cell(row=row, column=i, value=c)
                cell.font, cell.fill, cell.border = HFONT, HFILL, BRD
                cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)

        # ---------- Лист 1. Проверки ----------
        ws = wb.active
        ws.title = 'Проверки'
        stage_keys = []
        for t in planned:
            for s in t.get('stages') or []:
                if s.get('start') and s['key'] not in [k for k, _ in stage_keys]:
                    stage_keys.append((s['key'], s.get('label') or s['key']))
        order = {}
        for t in audits[:1]:
            order = {s['key']: i for i, s in enumerate(t.get('stages') or [])}
        stage_keys.sort(key=lambda kv: order.get(kv[0], 99))
        cols = ['№', 'Проверка', 'Статус', 'Направление', 'Карман', 'Банк-руководитель', 'Банки-участники',
                'Руководитель проверки', 'Ответственные', 'Начало', 'Окончание', 'Раб. дней'] + \
               ['Этап: ' + lbl for _, lbl in stage_keys] + ['Документы', 'Срочная']
        title(ws, 'Запланированные проверки (планирование, утверждена, активна): ' + str(len(planned)), len(cols))
        header(ws, 4, cols)
        r = 5
        for i, t in enumerate(planned, 1):
            st = t.get('status') or ''
            sd, ed = pd(t.get('start_date')), end_of(t)
            ext = pd(t.get('extended_deadline'))
            shares = t.get('department_shares') or {}
            parts = []
            for did in t.get('department_ids') or []:
                nm = bank(did)
                if not nm:
                    continue
                sh = shares.get(did)
                try:
                    sh = float(sh)
                except Exception:
                    sh = 100.0
                parts.append(nm + ('' if sh >= 100 else ' (' + ('%g' % sh) + '%)'))
            stages = {s['key']: s for s in t.get('stages') or []}
            st_cells = []
            for k, _ in stage_keys:
                s = stages.get(k) or {}
                a, b = pd(s.get('start')), pd(s.get('end'))
                st_cells.append((a.strftime('%d.%m.%y') if a else '') + ('–' + b.strftime('%d.%m.%y') if a and b else ''))
            docs = []
            for o in t.get('orders') or []:
                if not isinstance(o, dict):
                    continue
                txt = ' '.join(x for x in [str(o.get('value') or '').strip(), str(o.get('description') or '').strip()] if x)
                if txt:
                    docs.append(DOC_LBL.get(o.get('type'), 'Приказ') + ': ' + txt)
            lead_emp = (emps.get(t.get('lead_employee') or '') or {}).get('name') or ''
            row = [i, t.get('name') or '', TASK_STATUS_LABELS.get(st, st),
                   DIR_LBL.get(t.get('task_type') or '', 'Не указано'),
                   (t.get('pocket') or '').strip() or 'Вне кармана',
                   bank(t.get('lead_department') or ''), '\n'.join(parts), lead_emp,
                   (t.get('curator') or '').strip() or 'не указан',
                   fmt(sd), fmt(ed) + (' (продлена)' if ext else ''), workdays(sd, ed)] + st_cells + \
                  ['\n'.join(docs), 'да' if t.get('is_urgent') else '']
            for c, v in enumerate(row, 1):
                cell = ws.cell(row=r, column=c, value=v)
                cell.border, cell.alignment = BRD, WRAP
            ws.cell(row=r, column=3).fill = PatternFill('solid', fgColor=ST_FILL.get(st, 'FFFFFF'))
            ws.cell(row=r, column=1).alignment = CENTER
            ws.cell(row=r, column=12).alignment = CENTER
            r += 1
        if not planned:
            ws.cell(row=5, column=1, value='Запланированных проверок нет')
        widths = [5, 34, 14, 15, 18, 24, 30, 22, 14, 12, 16, 9] + [17] * len(stage_keys) + [30, 9]
        for c, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(c)].width = w
        ws.row_dimensions[4].height = 32
        ws.freeze_panes = 'C5'
        ws.auto_filter.ref = 'A4:' + get_column_letter(len(cols)) + str(max(r - 1, 4))

        # ---------- Лист 2. Карманы × план ----------
        ws2 = wb.create_sheet('Карманы × план')
        try:
            pk_rows = db.query('SELECT * FROM pockets ORDER BY year, direction, sort, name')
        except Exception:
            pk_rows = []
        years = set()
        for p in pk_rows:
            try:
                years.add(int(p.get('year')))
            except Exception:
                pass
        for t in planned:
            sd = pd(t.get('start_date'))
            if sd:
                years.add(sd.year)
        live = [t for t in audits if t.get('status') != 'cancelled']
        title(ws2, 'Карманы: план и заведённые проверки по годам', 7)
        r = 4
        cols2 = ['Карман', 'Открыт', 'План', 'Заведено', 'из них запланировано', 'Отклонение', 'Комментарий']
        if not years:
            ws2.cell(row=r, column=1, value='Карманы и запланированные проверки не найдены')
        for y in sorted(years):
            ys = str(y)
            ws2.cell(row=r, column=1, value=str(y) + ' год').font = Font(bold=True, size=12)
            r += 1
            for dkey, dlbl in DIRS:
                cell = ws2.cell(row=r, column=1, value=dlbl + ' направление')
                for c in range(1, len(cols2) + 1):
                    ws2.cell(row=r, column=c).fill = SUBFILL
                    ws2.cell(row=r, column=c).border = BRD
                cell.font = Font(bold=True)
                r += 1
                header(ws2, r, cols2)
                r += 1
                cnt, cntp = {}, {}
                for t in live:
                    if (t.get('start_date') or '')[:4] != ys or (t.get('task_type') or '') != dkey:
                        continue
                    k = (t.get('pocket') or '').strip()
                    cnt[k] = cnt.get(k, 0) + 1
                    if t.get('status') in PLANNED:
                        cntp[k] = cntp.get(k, 0) + 1
                seen = set()
                tp = tf = tpp = 0
                has_plan = False
                for p in pk_rows:
                    if str(p.get('year')) != ys or p.get('direction') != dkey:
                        continue
                    nm = (p.get('name') or '').strip()
                    seen.add(nm)
                    plan = p.get('plan_count')
                    f, fp = cnt.get(nm, 0), cntp.get(nm, 0)
                    tf += f
                    tpp += fp
                    if plan is None or str(plan) == '':
                        dev = 'план не задан'
                    else:
                        plan = int(plan)
                        tp += plan
                        has_plan = True
                        dev = 'нужно ещё ' + str(plan - f) if f < plan else ('✓ план выполнен' if f == plan else 'больше плана на ' + str(f - plan))
                    row = [nm, 'да' if p.get('is_active') else 'закрыт', plan if plan not in (None, '') else '', f, fp, dev,
                           p.get('comment') or '']
                    for c, v in enumerate(row, 1):
                        ws2.cell(row=r, column=c, value=v).border = BRD
                    r += 1
                extra = sorted(k for k in cnt if k not in seen)
                for k in extra:
                    row = [k or 'Вне кармана', '', '', cnt[k], cntp.get(k, 0), '', '' if not k else 'нет в справочнике года']
                    for c, v in enumerate(row, 1):
                        cell = ws2.cell(row=r, column=c, value=v)
                        cell.border = BRD
                        cell.font = Font(italic=True, color='6B7280')
                    tf += cnt[k]
                    tpp += cntp.get(k, 0)
                    r += 1
                if not seen and not extra:
                    ws2.cell(row=r, column=1, value='нет карманов и проверок').font = Font(italic=True, color='6B7280')
                    r += 1
                tdev = ''
                if has_plan:
                    tdev = 'нужно ещё ' + str(tp - tf) if tf < tp else ('✓ план выполнен' if tf == tp else 'больше плана на ' + str(tf - tp))
                row = ['Итого', '', tp if has_plan else '', tf, tpp, tdev, '']
                for c, v in enumerate(row, 1):
                    cell = ws2.cell(row=r, column=c, value=v)
                    cell.border, cell.fill, cell.font = BRD, TOTFILL, Font(bold=True)
                r += 2
        ws2.cell(row=r, column=1, value='«Заведено» — все проверки года по дате начала, кроме отменённых (как в окне «Карманы»); '
                 '«из них запланировано» — в статусах планирование/утверждена/активна.').font = Font(italic=True, color='6B7280')
        for c, w in enumerate([30, 10, 8, 10, 14, 20, 30], 1):
            ws2.column_dimensions[get_column_letter(c)].width = w

        # ---------- Лист 3. По месяцам ----------
        ws3 = wb.create_sheet('По месяцам')
        MON = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль', 'Август', 'Сентябрь',
               'Октябрь', 'Ноябрь', 'Декабрь']
        lead_ids = []
        for t in planned:
            lid = t.get('lead_department') or ''
            if lid not in lead_ids:
                lead_ids.append(lid)
        lead_ids.sort(key=lambda x: (x == '', bank(x, True)))
        months = sorted(set((pd(t.get('start_date')).year, pd(t.get('start_date')).month)
                            for t in planned if pd(t.get('start_date'))))
        if months:
            (y0, m0), (y1, m1) = months[0], months[-1]
            months, (y, m) = [], (y0, m0)
            while (y, m) <= (y1, m1):
                months.append((y, m))
                y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        cols3 = ['Месяц старта', 'Всего', 'Корпоративное', 'Розничное', 'Без направления'] + \
                [(bank(l, True) or 'Банк не указан') for l in lead_ids]
        title(ws3, 'Запланированные проверки по месяцам старта (по банкам-руководителям)', len(cols3))
        header(ws3, 4, cols3)
        r = 5
        tot = [0] * (len(cols3) - 1)
        for (y, m) in months:
            ts = [t for t in planned if pd(t.get('start_date')) and (pd(t.get('start_date')).year, pd(t.get('start_date')).month) == (y, m)]
            vals = [len(ts), sum(1 for t in ts if t.get('task_type') == 'корпоративная'),
                    sum(1 for t in ts if t.get('task_type') == 'розничная'),
                    sum(1 for t in ts if (t.get('task_type') or '') not in DIR_LBL)] + \
                   [sum(1 for t in ts if (t.get('lead_department') or '') == l) for l in lead_ids]
            ws3.cell(row=r, column=1, value=MON[m - 1] + ' ' + str(y)).border = BRD
            for c, v in enumerate(vals, 2):
                cell = ws3.cell(row=r, column=c, value=v or None)
                cell.border, cell.alignment = BRD, CENTER
                tot[c - 2] += v
            r += 1
        nodate = [t for t in planned if not pd(t.get('start_date'))]
        if nodate:
            ws3.cell(row=r, column=1, value='Без даты начала').border = BRD
            ws3.cell(row=r, column=2, value=len(nodate)).border = BRD
            tot[0] += len(nodate)
            r += 1
        cell = ws3.cell(row=r, column=1, value='Итого')
        cell.font, cell.fill, cell.border = Font(bold=True), TOTFILL, BRD
        for c, v in enumerate(tot, 2):
            cell = ws3.cell(row=r, column=c, value=v)
            cell.font, cell.fill, cell.border, cell.alignment = Font(bold=True), TOTFILL, BRD, CENTER
        ws3.column_dimensions['A'].width = 18
        for c in range(2, len(cols3) + 1):
            ws3.column_dimensions[get_column_letter(c)].width = 14
        ws3.row_dimensions[4].height = 32
        ws3.freeze_panes = 'B5'

        out = BytesIO()
        wb.save(out)
        out.seek(0)
        return send_file(out, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                         as_attachment=True, download_name='planned_audits_' + today.isoformat() + '.xlsx')

    @app.route('/api/tracker/calendar', methods=['GET'])
    @login_required
    @permission_required('tab.calendar')
    def api_calendar():
        u = current_user(db)
        perms = effective_permissions(db, u)
        ym = request.args.get('ym', '').strip()
        emp_filter = request.args.get('employee', '').strip()
        dept_filter_raw = request.args.get('department', '').strip()
        dept_ids = [x.strip() for x in dept_filter_raw.split(',') if x.strip()] if dept_filter_raw else []
        team_filter = request.args.get('team', '').strip()
        y, m = _parse_ym(ym)
        first = date(y, m, 1)
        last = date(y, m, monthrange(y, m)[1])
        start = first - timedelta(days=first.weekday())
        end = last + timedelta(days=(6 - last.weekday()))
        # PATCH v1.0.7: грузим логи только за видимый период
        data = _data(db, since=start.strftime('%Y-%m-%d'))
        today = date.today().strftime('%Y-%m-%d')
        holidays = data['holidays']

        team_ids = _team_filter_emp_ids(data, team_filter)
        emps = data['employees']
        if dept_ids:
            emps = [e for e in emps if e.get('department_id') in dept_ids]
        if team_ids is not None:
            emps = [e for e in emps if e['id'] in team_ids]
        if emp_filter:
            emps = [e for e in emps if e['id'] == emp_filter]

        if not perms.get('block.calendar.other_employees'):
            my_emp = u.get('employee_id') or ''
            if emp_filter:
                if emp_filter != my_emp:
                    emps = []
            else:
                emps = [e for e in emps if e['id'] == my_emp] if my_emp else []

        allowed = {e['id'] for e in emps}
        em = {e['id']: e for e in data['employees']}
        tm = {t['id']: t for t in data['tasks']}

        days = {}
        cur = start
        while cur <= end:
            dk = cur.strftime('%Y-%m-%d')
            vac = [e['id'] for e in emps if _in_vacation(e, dk)]
            rem = [e['id'] for e in emps if _is_remote(e, dk)]
            is_hol = dk in holidays
            is_wknd = cur.weekday() >= 5
            days[dk] = {
                'date': dk, 'in_month': (cur.month == m and cur.year == y),
                'weekday': cur.weekday(),
                'is_workday': (cur.weekday() in WORK_WEEKDAYS) and not is_hol,
                'is_weekend': is_wknd, 'is_holiday': bool(is_hol),
                'holiday_name': holidays.get(dk, ''),
                'entries': [], 'total_hours': 0.0,
                'employees': [], 'missing': [], 'vacation': vac, 'remote': rem,
                'overdue_tasks': [], 'not_started': [],
            }
            cur += timedelta(days=1)

        for l in data['log']:
            ldate = l.get('date', '')
            if ldate not in days:
                continue
            if l.get('employee_id') not in allowed:
                continue
            e = em.get(l.get('employee_id')) or {
                'id': l.get('employee_id'), 'name': '— удалён —', 'color': '#888888'
            }
            t = tm.get(l.get('task_id')) or {
                'id': l.get('task_id'), 'name': '— удалена —', 'icon': '❓'
            }
            entry = {
                'id': l.get('id'),
                'employee_id': e['id'],
                'employee_name': e.get('name', ''),
                'employee_color': e.get('color', '#888'),
                'employee_department': e.get('department', ''),
                'task_id': t['id'],
                'task_name': t.get('name', ''),
                'task_icon': t.get('icon', '📋'),
                'task_start_date': t.get('start_date', ''),
                'task_deadline': t.get('deadline', ''),
                'task_created_at': t.get('created_at', ''),
                'task_tags': list(t.get('tags') or []),
                'hours': float(l.get('hours', 0) or 0),
                'comment': l.get('comment', ''),
                'status': l.get('status', 'done'),
                'status_label': STATUS_LABELS.get(l.get('status', 'done'), ''),
                'link': l.get('link', ''),
                'overdue': _is_overdue(t, today),
                'extra_data': l.get('extra_data') or [],
                'orders': l.get('orders') or [],
                'links': l.get('links') or [],
            }
            days[ldate]['entries'].append(entry)
            days[ldate]['total_hours'] += entry['hours']
            if e['id'] not in days[ldate]['employees']:
                days[ldate]['employees'].append(e['id'])

        for t in data['tasks']:
            if not _is_overdue(t, today):
                continue
            dl = t.get('deadline', '')
            if dl in days:
                days[dl]['overdue_tasks'].append({
                    'id': t['id'], 'name': t.get('name', ''), 'icon': t.get('icon', '📋'),
                })

        for dk, day in days.items():
            if not day['is_workday'] or dk > today:
                continue
            for e in emps:
                if e['id'] in day['employees']:
                    continue
                if _absence_type(e, dk):
                    continue
                if not _is_active_on(e, dk):
                    continue
                if _is_dept_head(e):
                    continue
                day['missing'].append({
                    'id': e['id'], 'name': e.get('name', ''),
                    'color': e.get('color', '#888'),
                    'department': e.get('department', ''),
                })

        task_assignees = {}
        for _t in data['tasks']:
            if _t.get('status') not in ('active', 'paused'):
                continue
            _aids = [a for a in (_t.get('assignees') or []) if a]
            if _aids:
                task_assignees[_t['id']] = _aids

        day_entries_by_emp_task = {}
        for l in data['log']:
            ld = l.get('date', '')
            if ld not in days:
                continue
            eid = l.get('employee_id')
            tid = l.get('task_id')
            if not eid or not tid:
                continue
            day_entries_by_emp_task.setdefault(ld, set()).add((eid, tid))

        emps_by_id = {e['id']: e for e in emps}
        for dk, day in days.items():
            if dk > today:
                continue
            _day_set = day_entries_by_emp_task.get(dk, set())
            for t in data['tasks']:
                if t.get('status') not in ('active', 'paused'):
                    continue
                _sd = t.get('start_date') or ''
                _dl = t.get('deadline') or ''
                # PATCH 1.0.24: не скрывать по deadline (просроченные тоже «не начаты»)
                if _sd and dk < _sd:
                    continue
                for _aid in task_assignees.get(t['id'], []):
                    if _aid not in emps_by_id:
                        continue
                    if (_aid, t['id']) in _day_set:
                        continue
                    _e = emps_by_id[_aid]
                    # PATCH v1.0.3: до найма задачи не считаем «назначено, не начато»
                    if not _is_active_on(_e, dk):
                        continue
                    day['not_started'].append({
                        'employee_id': _aid,
                        'employee_name': _e.get('name', ''),
                        'employee_color': _e.get('color', '#888'),
                        'task_id': t['id'],
                        'task_name': t.get('name', ''),
                        'task_icon': t.get('icon', '📋'),
                        'deadline': _dl,
                        # PATCH v1.0.18: метка для приоритета/подсветки
                        'is_urgent': bool(t.get('is_urgent')),
                    })
            # PATCH v1.0.17: лимит 200; emps уже отфильтрованы по правам
            # (сотрудник без block.calendar.other_employees — только свои)
            day['not_started'] = day['not_started'][:200]

        for dk in days:
            days[dk]['entries'].sort(key=lambda x: -x['hours'])
            days[dk]['total_hours'] = round(days[dk]['total_hours'] * 4) / 4

        return jsonify({
            'success': True, 'year': y, 'month': m,
            'start': start.strftime('%Y-%m-%d'),
            'end': end.strftime('%Y-%m-%d'),
            'days': list(days.values()),
            'employees': data['employees'],
            'holidays': holidays,
        })

    # ============================================================
    # API: EMPLOYEE / DAY
    # ============================================================
    @app.route('/api/tracker/employee/day', methods=['GET'])
    @login_required
    @permission_required('tab.calendar')
    def api_employee_day():
        emp_id = request.args.get('employee', '').strip()
        dk = request.args.get('date', '').strip()
        if not emp_id or not _valid_date(dk):
            return jsonify({'success': False, 'error': 'Нужны employee и date'}), 400
        _u = current_user(db)
        _perms = effective_permissions(db, _u)
        if not _perms.get('block.calendar.other_employees'):
            _my = (_u.get('employee_id') or '').strip()
            if not _my or emp_id != _my:
                return jsonify({'success': False, 'error': 'forbidden'}), 403
        data = _data(db)
        em = {e['id']: e for e in data['employees']}
        tm = {t['id']: t for t in data['tasks']}
        emp = em.get(emp_id)
        if not emp:
            return jsonify({'success': False, 'error': 'Сотрудник не найден'}), 404
        today = date.today().strftime('%Y-%m-%d')
        entries = []
        total = 0.0
        for l in data['log']:
            if l.get('employee_id') != emp_id or l.get('date') != dk:
                continue
            t = tm.get(l.get('task_id')) or {
                'id': l.get('task_id'), 'name': '— удалена —', 'icon': '❓'
            }
            entries.append({
                'id': l.get('id'),
                'task_id': t['id'],
                'task_name': t.get('name', ''),
                'task_icon': t.get('icon', '📋'),
                'task_start_date': t.get('start_date', ''),
                'task_deadline': t.get('deadline', ''),
                'hours': float(l.get('hours', 0) or 0),
                'comment': l.get('comment', ''),
                'status': l.get('status', 'done'),
                'status_label': STATUS_LABELS.get(l.get('status', 'done'), ''),
                'link': l.get('link', ''),
                'overdue': _is_overdue(t, today),
            })
            total += float(l.get('hours', 0) or 0)
        entries.sort(key=lambda x: -x['hours'])
        absence = _absence_type(emp, dk)
        _is_rem = (absence == 'remote')
        _is_vac = bool(absence) and not _is_rem
        return jsonify({
            'success': True,
            'employee': {
                'id': emp['id'], 'name': emp.get('name', ''),
                'color': emp.get('color', '#888'),
                'role': emp.get('role', ''),
                'department': emp.get('department', ''),
            },
            'date': dk, 'entries': entries,
            'total_hours': round(total * 4) / 4,
            'in_vacation': _is_vac,
            'is_remote': _is_rem,
            'absence_type': absence,
            'absence_label': ABSENCE_TYPES.get(absence, ''),
            'is_workday': datetime.strptime(dk, '%Y-%m-%d').weekday() in WORK_WEEKDAYS,
        })

    # ============================================================
    # API: SUMMARY
    # ============================================================
    def _summary_impl(mode):
        data = _data(db)
        u = current_user(db)
        perms = effective_permissions(db, u)
        date_from = request.args.get('from', '').strip()
        date_to = request.args.get('to', '').strip()
        emp_filter = request.args.get('employee', '').strip()
        task_filter = request.args.get('task', '').strip()
        dept_filter = request.args.get('department', '').strip()
        team_filter = request.args.get('team', '').strip()
        tag_filter = request.args.get('tag', '').strip()

        tag_mode = (request.args.get('tag_mode') or 'any').strip().lower()
        if tag_mode not in ('any', 'all'):
            tag_mode = 'any'
        if tag_filter:
            wanted_tags = [x.strip() for x in tag_filter.split(',') if x.strip()]
            if wanted_tags:
                if tag_mode == 'all':
                    data['tasks'] = [
                        t for t in data['tasks']
                        if all(tag in (t.get('tags') or []) for tag in wanted_tags)
                    ]
                else:
                    data['tasks'] = [
                        t for t in data['tasks']
                        if any(tag in (t.get('tags') or []) for tag in wanted_tags)
                    ]
                _valid_tag_task_ids = {t['id'] for t in data['tasks']}
                data['log'] = [l for l in data['log']
                               if l.get('task_id') in _valid_tag_task_ids]

        if not _valid_date(date_from):
            date_from = date.today().replace(day=1).strftime('%Y-%m-%d')
        if not _valid_date(date_to):
            date_to = date.today().strftime('%Y-%m-%d')
        df = datetime.strptime(date_from, '%Y-%m-%d').date()
        dt_ = datetime.strptime(date_to, '%Y-%m-%d').date()
        if df > dt_:
            df, dt_ = dt_, df

        all_days = []
        cur = df
        while cur <= dt_:
            all_days.append(cur.strftime('%Y-%m-%d'))
            cur += timedelta(days=1)

        today = date.today().strftime('%Y-%m-%d')
        holidays = data['holidays']
        team_ids = _team_filter_emp_ids(data, team_filter)
        dept_ids = None
        if dept_filter:
            dept_ids = {e['id'] for e in data['employees']
                        if e.get('department_id') == dept_filter}

        def emp_ok(eid):
            if team_ids is not None and eid not in team_ids:
                return False
            if dept_ids is not None and eid not in dept_ids:
                return False
            if not perms.get('block.summary.other_employees'):
                my_emp = u.get('employee_id') or ''
                if not my_emp or eid != my_emp:
                    return False
            return True

        # PATCH 1.0.5: не учитываем отметки на будущее, если включён флаг
        try:
            _ifu = str(db.get_setting('stats_ignore_future', '1')) != '0'
        except Exception:
            _ifu = True

        pairs = {}
        for l in data['log']:
            ldate = l.get('date', '')
            if ldate < date_from or ldate > date_to:
                continue
            if _ifu and ldate > today:
                continue
            eid = l.get('employee_id')
            tid = l.get('task_id')
            if emp_filter and eid != emp_filter:
                continue
            if not emp_ok(eid):
                continue
            if task_filter and tid != task_filter:
                continue
            pairs.setdefault((eid, tid), {}).setdefault(ldate, []).append(l)

        assigned = set()
        for t in data['tasks']:
            if task_filter and t['id'] != task_filter:
                continue
            if dept_filter and not _task_matches_dept(t, dept_filter, dept_ids or set()):
                continue
            if not _task_in_period(t, date_from, date_to, today):
                continue
            for eid in t.get('assignees', []):
                if emp_filter and eid != emp_filter:
                    continue
                if not emp_ok(eid):
                    continue
                assigned.add((eid, t['id']))

        all_pairs = set(pairs.keys()) | assigned
        by_emp = {}
        for (eid, tid) in all_pairs:
            by_emp.setdefault(eid, set()).add(tid)

        em = {e['id']: e for e in data['employees']}
        tm = {t['id']: t for t in data['tasks']}
        priority = {'done': 4, 'in_progress': 3, 'blocked': 2, 'planned': 1}

        rows = []
        for eid, tids in by_emp.items():
            emp = em.get(eid) or {'id': eid, 'name': '— удалён —', 'color': '#888'}
            cells = {} if mode != 'grid' else None
            tasks_rows = [] if mode == 'grid' else None
            total = 0.0
            for tid in sorted(tids):
                t = tm.get(tid) or {'id': tid, 'name': '— удалена —', 'icon': '❓'}
                day_entries = pairs.get((eid, tid), {})
                t_cells = {}
                t_total = 0.0
                for dk in all_days:
                    entries = day_entries.get(dk, [])
                    if not entries:
                        continue
                    h = sum(float(e.get('hours', 0) or 0) for e in entries)
                    statuses = [e.get('status', 'done') for e in entries]
                    dom = max(statuses, key=lambda s: priority.get(s, 0))
                    t_cells[dk] = {
                        'hours': round(h * 4) / 4,
                        'status': dom,
                        'status_label': STATUS_LABELS.get(dom, ''),
                        'entries': [{
                            'id': e.get('id'),
                            'comment': e.get('comment', ''),
                            'status': e.get('status', 'done'),
                            'status_label': STATUS_LABELS.get(e.get('status', 'done'), ''),
                            'link': e.get('link', ''),
                            'hours': float(e.get('hours', 0) or 0),
                        } for e in entries],
                    }
                    t_total += h
                if mode == 'grid':
                    emp_ck = _emp_completion_kind(t, data['log'], eid)
                    tasks_rows.append({
                        'task_id': tid, 'task_name': t.get('name', ''),
                        'task_icon': t.get('icon', '📋'),
                        'task_tags': list(t.get('tags') or []),
                        'task_status': t.get('status', 'active'),
                        'start_date': t.get('start_date', ''),
                        'deadline': t.get('deadline', ''),
                        'completed_at': t.get('completed_at', ''),
                        'emp_completed_at': _emp_last_done_date(data['log'], eid, tid),
                        'completion_kind': emp_ck or _completion_kind(t),
                        'emp_completion_kind': emp_ck,
                        'overdue': _emp_is_overdue(t, data['log'], eid, today),
                        'cells': t_cells,
                        'total_hours': round(t_total * 4) / 4,
                    })
                else:
                    for dk, c in t_cells.items():
                        cell = cells.setdefault(dk, {
                            'date': dk, 'hours': 0.0, 'tasks': []
                        })
                        cell['hours'] += c['hours']
                        cell['tasks'].append({
                            'task_id': tid, 'task_name': t.get('name', ''),
                            'task_icon': t.get('icon', '📋'),
                            'task_tags': list(t.get('tags') or []),
                            'task_status': t.get('status', 'active'),
                            'deadline': t.get('deadline', ''),
                            'overdue': _emp_is_overdue(t, data['log'], eid, today),
                            'hours': c['hours'],
                            'entries': c['entries'],
                        })
                total += t_total

            if mode == 'grid':
                tasks_rows.sort(key=lambda x: (-x['total_hours'], x['task_name'].lower()))
                rows.append({
                    'employee_id': eid,
                    'employee_name': emp.get('name', ''),
                    'employee_color': emp.get('color', '#888'),
                    'employee_department': emp.get('department', ''),
                    'tasks': tasks_rows,
                    'total_hours': round(total * 4) / 4,
                })
            else:
                for dk in cells:
                    cells[dk]['hours'] = round(cells[dk]['hours'] * 4) / 4
                    cells[dk]['tasks'].sort(key=lambda x: -x['hours'])
                rows.append({
                    'employee_id': eid,
                    'employee_name': emp.get('name', ''),
                    'employee_color': emp.get('color', '#888'),
                    'employee_department': emp.get('department', ''),
                    'cells': cells,
                    'total_hours': round(total * 4) / 4,
                })
        _emp_order_map = {e['id']: i for i, e in enumerate(data['employees'])}
        rows.sort(key=lambda r: _emp_order_map.get(r['employee_id'], 999999))

        absences_by_day = {}
        for e in data['employees']:
            if not emp_ok(e['id']):
                continue
            for v in e.get('vacations', []) or []:
                vf, vt = v.get('from', ''), v.get('to', '')
                if not vf or not vt:
                    continue
                s = max(vf, date_from)
                ee = min(vt, date_to)
                if s > ee:
                    continue
                cur_v = datetime.strptime(s, '%Y-%m-%d').date()
                end_v = datetime.strptime(ee, '%Y-%m-%d').date()
                while cur_v <= end_v:
                    absences_by_day.setdefault(e['id'], {})[
                        cur_v.strftime('%Y-%m-%d')
                    ] = v.get('type', 'vacation')
                    cur_v += timedelta(days=1)
        for r in rows:
            r['absence_days'] = absences_by_day.get(r['employee_id'], {})
            r['vacation_days'] = sorted(r['absence_days'].keys())

        day_totals = {dk: 0.0 for dk in all_days}
        for r in rows:
            if mode == 'grid':
                for t in r['tasks']:
                    for dk, c in t['cells'].items():
                        if dk in day_totals:
                            day_totals[dk] += c['hours']
            else:
                for dk, cell in r['cells'].items():
                    if dk in day_totals:
                        day_totals[dk] += cell['hours']
        for dk in day_totals:
            day_totals[dk] = round(day_totals[dk] * 4) / 4
        grand_total = round(sum(day_totals.values()) * 4) / 4

        for r in rows:
            if mode == 'grid':
                r['tasks'].sort(key=lambda x: (
                    (x['task_tags'][0] if x.get('task_tags') else 'zzz'),
                    -x['total_hours'],
                    x['task_name'].lower(),
                ))

        task_agg = {}
        for r in rows:
            if mode == 'grid':
                for t in r['tasks']:
                    tid = t['task_id']
                    if tid not in task_agg:
                        task_agg[tid] = {
                            'task_id': tid, 'task_name': t['task_name'],
                            'task_icon': t['task_icon'], 'hours': 0.0, 'count': 0,
                        }
                    task_agg[tid]['hours'] += t['total_hours']
                    for dk, c in t['cells'].items():
                        task_agg[tid]['count'] += len(c['entries'])
            else:
                for cell in r['cells'].values():
                    for t in cell['tasks']:
                        tid = t['task_id']
                        if tid not in task_agg:
                            task_agg[tid] = {
                                'task_id': tid, 'task_name': t['task_name'],
                                'task_icon': t['task_icon'], 'hours': 0.0, 'count': 0,
                            }
                        task_agg[tid]['hours'] += t['hours']
                        task_agg[tid]['count'] += len(t['entries'])
        top_tasks = sorted(task_agg.values(), key=lambda x: -x['hours'])[:10]
        for t in top_tasks:
            t['hours'] = round(t['hours'] * 4) / 4

        vacations_in_period = []
        for e in data['employees']:
            if not emp_ok(e['id']):
                continue
            for v in e.get('vacations', []) or []:
                vf, vt = v.get('from', ''), v.get('to', '')
                if vt < date_from or vf > date_to:
                    continue
                vacations_in_period.append({
                    'employee_id': e['id'],
                    'employee_name': e.get('name', ''),
                    'employee_color': e.get('color', '#888'),
                    'from': vf, 'to': vt,
                    'type': v.get('type', 'vacation'),
                    'type_label': ABSENCE_TYPES.get(v.get('type', 'vacation'), ''),
                    'comment': v.get('comment', ''),
                })

        return jsonify({
            'success': True, 'from': date_from, 'to': date_to,
            'view': 'grid' if mode == 'grid' else request.args.get('view', 'compact'),
            'days': all_days, 'rows': rows,
            'day_totals': day_totals, 'grand_total': grand_total,
            'top_tasks': top_tasks, 'vacations': vacations_in_period,
            'day_meta': _day_meta(all_days, holidays, today),
            'absence_types': ABSENCE_TYPES,
        })

    @app.route('/api/tracker/summary', methods=['GET'])
    @login_required
    @permission_required('tab.summary')
    def api_summary():
        return _summary_impl(mode='compact')

    @app.route('/api/tracker/summary_grid', methods=['GET'])
    @login_required
    @permission_required('tab.summary')
    def api_summary_grid():
        return _summary_impl(mode='grid')

    # ============================================================
    # API: EMPLOYEE CARD
    # ============================================================
    @app.route('/api/tracker/employee/card', methods=['GET'])
    @login_required
    def api_employee_card():
        emp_id = request.args.get('employee', '').strip()
        if not emp_id:
            return jsonify({'success': False, 'error': 'Нужен employee'}), 400
        u = current_user(db)
        perms = effective_permissions(db, u)
        if not perms.get('block.summary.other_employees'):
            my_emp = u.get('employee_id') or ''
            if not my_emp or emp_id != my_emp:
                return jsonify({'success': False, 'error': 'forbidden'}), 403

        date_from = request.args.get('from', '').strip()
        date_to = request.args.get('to', '').strip()
        if not _valid_date(date_from):
            date_from = date.today().replace(day=1).strftime('%Y-%m-%d')
        if not _valid_date(date_to):
            date_to = date.today().strftime('%Y-%m-%d')
        df = datetime.strptime(date_from, '%Y-%m-%d').date()
        dt_ = datetime.strptime(date_to, '%Y-%m-%d').date()

        data = _data(db)
        em = {e['id']: e for e in data['employees']}
        tm = {t['id']: t for t in data['tasks']}
        emp = em.get(emp_id)
        if not emp:
            return jsonify({'success': False, 'error': 'Сотрудник не найден'}), 404

        today_d = date.today()
        today = today_d.strftime('%Y-%m-%d')
        holidays = data['holidays']
        # PATCH 1.0.8: не учитываем будущие отметки в статистике карточки
        try:
            _ifu_card = str(db.get_setting('stats_ignore_future', '1')) != '0'
        except Exception:
            _ifu_card = True

        relevant_tids = set()
        for t in data['tasks']:
            if _task_in_period(t, date_from, date_to, today) and emp_id in t.get('assignees', []):
                relevant_tids.add(t['id'])

        by_date = {}
        by_task = {}
        by_task_active = {}
        for l in data['log']:
            if l.get('employee_id') != emp_id:
                continue
            ldate = l.get('date', '')
            if not ldate or ldate < date_from or ldate > date_to:
                continue
            h = float(l.get('hours', 0) or 0)
            by_date[ldate] = by_date.get(ldate, 0.0) + h
            tid = l.get('task_id')
            by_task.setdefault(tid, {})[ldate] = by_task.get(tid, {}).get(ldate, 0.0) + h
            if not _ifu_card or ldate <= today:
                by_task_active.setdefault(tid, {})[ldate] = by_task_active.get(tid, {}).get(ldate, 0.0) + h
            relevant_tids.add(tid)

        cells = []
        max_h = 0.0
        total = 0.0
        cur = df
        while cur <= dt_:
            dk = cur.strftime('%Y-%m-%d')
            wd = cur.weekday()
            is_wknd = wd >= 5
            is_hol = dk in holidays
            is_wd = (wd in WORK_WEEKDAYS) and not is_hol
            absence = _absence_type(emp, dk)
            is_remote = (absence == 'remote')
            is_vac = bool(absence) and not is_remote
            h = round(by_date.get(dk, 0.0) * 4) / 4
            if h > max_h:
                max_h = h
            total += h
            missing = (
                is_wd and not is_vac and dk <= today and h == 0
                and _is_active_on(emp, dk) and not _is_dept_head(emp)
            )
            cells.append({
                'date': dk, 'hours': h,
                'is_workday': is_wd, 'is_weekend': is_wknd,
                'is_holiday': is_hol, 'holiday_name': holidays.get(dk, ''),
                'is_vacation': is_vac, 'is_remote': is_remote, 'absence_type': absence,
                'missing': missing, 'is_today': dk == today,
            })
            cur += timedelta(days=1)

        tasks_out = []
        for tid in relevant_tids:
            t = tm.get(tid) or {'id': tid, 'name': '— удалена —', 'icon': '❓'}
            logs_emp = [l for l in data['log']
                        if l.get('employee_id') == emp_id and l.get('task_id') == tid]
            ad, pd, cov = _calc_coverage(t, emp, logs_emp, today_d)
            ts_raw = t.get('start_date') or date_from
            te_raw = t.get('deadline') or today
            try:
                ts = datetime.strptime(ts_raw, '%Y-%m-%d').date()
            except Exception:
                ts = df
            try:
                te = datetime.strptime(te_raw, '%Y-%m-%d').date()
            except Exception:
                te = today_d
            if t.get('deadline') and _valid_date(t['deadline']) and t['deadline'] < today \
                    and t.get('status') not in ('done', 'archived'):
                te = today_d
            ts_show = max(ts, df)
            te_show = min(te, dt_)
            if ts_show > te_show:
                ts_show, te_show = df, dt_
            t_cells = []
            cur = ts_show
            while cur <= te_show:
                dk = cur.strftime('%Y-%m-%d')
                h = round(by_task.get(tid, {}).get(dk, 0.0) * 4) / 4
                wd = cur.weekday()
                is_wknd = wd >= 5
                is_hol = dk in holidays
                t_cells.append({
                    'date': dk, 'hours': h,
                    'is_workday': (wd in WORK_WEEKDAYS) and not is_hol,
                    'is_weekend': is_wknd, 'is_holiday': is_hol,
                    'is_today': dk == today,
                })
                cur += timedelta(days=1)
            task_total = sum(by_task_active.get(tid, {}).values())
            emp_ck = _emp_completion_kind(t, data['log'], emp_id)
            emp_ca = _emp_last_done_date(data['log'], emp_id, tid)
            tasks_out.append({
                'task_id': tid,
                'task_name': t.get('name', ''),
                'task_icon': t.get('icon', '📋'),
                'task_tags': list(t.get('tags') or []),
                'overdue': _emp_is_overdue(t, data['log'], emp_id, today),
                'start_date': t.get('start_date', ''),
                'deadline': t.get('deadline', ''),
                'completed_at': emp_ca or t.get('completed_at', ''),
                'emp_completed_at': emp_ca,
                'completion_kind': emp_ck or _completion_kind(t),
                'emp_completion_kind': emp_ck,
                'days_delta': _emp_days_delta(t, data['log'], emp_id),
                'status': t.get('status', 'active'),
                'total_hours': round(task_total * 4) / 4,
                'active_days': ad, 'possible_days': pd, 'coverage': cov,
                'cells': t_cells,
            })
        tasks_out.sort(key=lambda x: (-x['total_hours'], x['task_name'].lower()))

        return jsonify({
            'success': True, 'from': date_from, 'to': date_to,
            'employee': {
                'id': emp['id'], 'name': emp.get('name', ''),
                'color': emp.get('color', '#888'),
                'role': emp.get('role', ''),
                'department': emp.get('department', ''),
                'fired': emp.get('fired', False),
                'fired_date': emp.get('fired_date', ''),
            },
            'cells': cells, 'tasks': tasks_out,
            'total_hours': round(total * 4) / 4,
            'max_hours': max_h,
        })

    # ============================================================
    # API: TASK CARD
    # ============================================================
    # ---------- Карта проверок: загрузка листа «Карта проверок» из banks_by_season.xlsx ----------
    import audit_map_import as _amap
    try:
        _amap.ensure_columns(db)
    except Exception as _e:
        print(f'[INIT] audit map columns: {_e}')

    def _amap_upload():
        """(user, name, raw) или (None, None, ответ с ошибкой). Только администратор, .xlsx до 10 МБ."""
        u = current_user(db)
        if (u or {}).get('role') not in ('admin', 'superadmin'):
            return None, None, (jsonify({'success': False, 'error': 'Загружать карту может только администратор'}), 403)
        lim = 10 * 1024 * 1024
        if request.content_length and request.content_length > lim + 256 * 1024:
            return None, None, (jsonify({'success': False, 'error': 'Файл больше 10 МБ'}), 400)
        f = request.files.get('file')
        if not f or not f.filename:
            return None, None, (jsonify({'success': False, 'error': 'Файл не выбран'}), 400)
        name = Path(f.filename.replace('\\', '/')).name[:255]
        if Path(name).suffix.lower() != '.xlsx':
            return None, None, (jsonify({'success': False, 'error': 'Нужен файл .xlsx'}), 400)
        raw = f.stream.read(lim + 1)
        if len(raw) > lim:
            return None, None, (jsonify({'success': False, 'error': 'Файл больше 10 МБ'}), 400)
        return u, name, raw

    def _amap_crash(step, e):
        """Непредвиденная ошибка импорта: traceback в консоль сервера, в окно — JSON с типом ошибки вместо HTML 500."""
        traceback.print_exc()
        return jsonify({'success': False, 'error': 'Ошибка сервера (%s карты): %s: %s'
                        % (step, type(e).__name__, str(e)[:300])}), 500

    def _amap_plan(raw):
        rows, warns = _amap.read_rows(raw)
        plan = _amap.build_plan(db, rows)
        plan['warnings'] = warns + plan['warnings']
        # п.4: ответственные из файла вне справочника сохраняются с ⚠ — предупреждаем в предпросмотре
        kn, rw = responsibles.known(db), []
        for it in plan['items']:
            v = (it.get('fields') or {}).get('curator') or (it.get('fill') or {}).get('curator')
            unk = responsibles.unknown_in(db, v, kn) if v else []
            if unk:
                it['resp_unknown'] = unk
                rw.append('Строка %d: %s нет в справочнике ответственных — сохранится с ⚠, разберите в «👤 Ответственные»'
                          % (it['row'], ', '.join('«%s»' % n for n in unk)))
        plan['warnings'] = plan['warnings'] + rw
        return plan

    def _amap_public(plan):
        """План для окна: без служебных map_*-полей, только то, что показываем."""
        out = []
        for it in plan['items']:
            if it['action'] == 'same' and not it.get('conflicts'):
                continue
            out.append({'row': it['row'], 'name': it['name'], 'action': it['action'],
                        'match': it.get('match', ''), 'fields': sorted(it.get('fields') or {}),
                        'add_deps': len(it.get('add_deps') or []), 'conflicts': it.get('conflicts') or [],
                        'kind': _amap.KIND_LABEL.get(it.get('kind') or 'audit', ''),
                        'subkind': _amap.OTHER_SUBKIND_LABEL.get(it.get('subkind') or '', ''),
                        'resp_unknown': it.get('resp_unknown') or []})
        return out

    # ---- Нагрузка ТБ в реальном времени (Карта проверок): колонки банков и окно «Текущая нагрузка» ----
    @app.route('/api/tracker/map/load', methods=['GET'])
    @login_required
    def api_map_live_load():
        u = current_user(db)
        data = _amap.map_load(db)   # текущая нагрузка — из «Карты проверок»; история — на Ганте
        data['success'] = True
        data['can_edit'] = bool(user_has(db, u, 'action.task.edit'))
        return jsonify(data)

    @app.route('/api/tracker/map/load', methods=['POST'])
    @login_required
    def api_map_live_load_set():
        u = current_user(db)
        if not user_has(db, u, 'action.load.override'):
            return jsonify({'success': False, 'error': 'нет права на ручную правку нагрузки'}), 403
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or 'value' not in body:
            return jsonify({'success': False, 'error': 'нужен объект с полем value (null — сброс)'}), 400
        tid = str(body.get('task_id') or '').strip()
        bank = str(body.get('bank') or '').strip()
        who = str(u.get('username') or u.get('name') or u.get('id') or '')
        try:
            weeks, log = _amap.set_live_load(db, tid, bank, body['value'], who, user_id=u.get('id'))
        except ValueError as e:
            return jsonify({'success': False, 'error': str(e)}), 400
        data = _amap.live_load(db)
        data.update({'success': True, 'weeks': weeks, 'can_edit': True})
        return jsonify(data)

    @app.route('/api/tracker/map/import/inspect', methods=['POST'])
    @login_required
    def api_map_import_inspect():
        """Шаг 1: что изменится. БД не меняется."""
        u, name, raw = _amap_upload()
        if u is None:
            return raw
        try:
            plan = _amap_plan(raw)
        except ValueError as e:
            return jsonify({'success': False, 'error': str(e)}), 400
        except Exception as e:
            return _amap_crash('чтение', e)
        return jsonify({'success': True, 'file': name, 'summary': plan['summary'],
                        'items': _amap_public(plan), 'warnings': plan['warnings'][:200],
                        'new_banks': [b['name'] for b in plan.get('new_banks') or []]})

    @app.route('/api/tracker/map/import', methods=['POST'])
    @login_required
    def api_map_import():
        """Шаг 2: план строится заново по тому же файлу и выполняется в одной транзакции."""
        u, name, raw = _amap_upload()
        if u is None:
            return raw
        try:
            plan = _amap_plan(raw)
        except ValueError as e:
            return jsonify({'success': False, 'error': str(e)}), 400
        except Exception as e:
            return _amap_crash('загрузка', e)
        try:
            res = _amap.apply_plan(db, plan)
        except ValueError as e:
            return jsonify({'success': False, 'error': str(e)}), 400
        except Exception as e:
            print(f'[map_import] {type(e).__name__}: {e}')
            return jsonify({'success': False, 'error': 'Не удалось сохранить карту в базу'}), 500
        app.config['PLUGIN_REGISTRY'].emit('on_map_change', user=u, reason='Загрузка карты проверок из файла «%s»' % name[:80])
        _audit(db, u, 'import', 'audit_map', name, {
            'name': name, 'summary': plan['summary'], 'created': res['created'],
            'filled': [{'id': it['task_id'], 'fields': it['fields'], 'add_deps': it['add_deps']}
                       for it in plan['items'] if it['action'] == 'update'][:300]})
        return jsonify({'success': True, 'file': name, 'summary': plan['summary'],
                        'created': len(res['created']), 'updated': len(res['updated']),
                        'new_banks': res.get('new_banks') or [],
                        'warnings': plan['warnings'][:200]})

    @app.route('/api/tracker/map/export.xlsx', methods=['GET'])
    @login_required
    def api_map_export():
        """П.15: «Экспорт в xlsx» карты — сохранённая в БД версия без фильтров экрана, все столбцы
        (включая скрытые/свёрнутые и нагрузку ТБ по банкам). Только admin/superadmin, как «Загрузить из таблицы»."""
        from io import BytesIO
        from flask import send_file
        import map_export as _mexp
        u = current_user(db)
        if (u or {}).get('role') not in ('admin', 'superadmin'):
            return jsonify({'success': False, 'error': 'Выгружать карту может только администратор'}), 403
        today = _amap.samara_today()
        try:
            raw, n = _mexp.build(db, _data(db)['tasks'], today,
                                 who=str(u.get('display_name') or u.get('username') or ''),
                                 status_labels=TASK_STATUS_LABELS)
        except Exception as e:
            print('[map export] %s: %s' % (type(e).__name__, e))
            return jsonify({'success': False, 'error': 'Не удалось собрать файл: %s' % e}), 500
        try:
            _audit(db, u, 'export', 'audit_map', 'xlsx', {'rows': n, 'date': today.isoformat()})
        except Exception as e:
            print('[map export] audit: %s' % e)
        resp = send_file(BytesIO(raw), as_attachment=True, download_name=_mexp.filename(today),
                         mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        resp.headers['Cache-Control'] = 'no-store'
        return resp

    @app.route('/api/tracker/map/scores/batch', methods=['POST'])
    @login_required
    @permission_required('action.task.edit')
    def api_map_scores_batch():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or 'items' not in body:
            return jsonify({'ok': False, 'error': 'Нужен объект с полем items'}), 400
        u = current_user(db)
        try:
            tasks, load = _amap.set_map_scores_batch(db, body['items'], u)
        except _amap.MapScoresConflict as e:
            return jsonify({'ok': False, 'error': str(e)}), 409
        except ValueError as e:
            return jsonify({'ok': False, 'error': str(e)}), 400
        app.config['PLUGIN_REGISTRY'].emit('on_map_change', user=u, reason='Карта проверок: пакетная правка «Загрузки ТБ»')
        return jsonify({'ok': True, 'tasks': tasks, 'load': load})

    @app.route('/api/tracker/map/fields/batch', methods=['POST'])
    @login_required
    @permission_required('action.task.edit')
    def api_map_fields_batch():
        """П.1 бэклога: пакетное сохранение правок ячеек карты (Проверка, Карман, Куратор ЦА, Комментарий, КМ,
        Итог. док.). Только admin/superadmin, как правка карточки. Всё или ничего; 409 — поле изменили другие."""
        u = current_user(db) or {}
        if u.get('role') not in ('admin', 'superadmin'):
            return jsonify({'ok': False, 'error': 'Редактирование доступно только администратору'}), 403
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or 'items' not in body:
            return jsonify({'ok': False, 'error': 'Нужен объект с полем items'}), 400
        try:
            done = map_fields_batch(db, body['items'])
        except MapFieldsConflict as e:
            return jsonify({'ok': False, 'error': str(e)}), 409
        except ValueError as e:
            return jsonify({'ok': False, 'error': str(e)}), 400
        for tid, name, changes, _vals in done:
            _audit(db, u, 'update', 'task', tid, {'name': name, 'source': 'map_inline', 'changes': changes})
            try:
                app.config['PLUGIN_REGISTRY'].emit('on_task_save', user=u, task_id=tid, created=False)
            except Exception as _e:
                print(f'[map_fields] on_task_save: {_e}')
        if done:
            app.config['PLUGIN_REGISTRY'].emit('on_map_change', user=u, reason='Карта проверок: правка ячеек')
        return jsonify({'ok': True, 'saved': len(done), 'tasks': [dict(v, id=tid) for tid, _n, _c, v in done]})

    @app.route('/api/tracker/map/edit/batch', methods=['POST'])
    @login_required
    @permission_required('action.task.edit')
    def api_map_edit_batch():
        """П.14: общее «Сохранить» режима «Редактировать» карты. fields — правки ячеек (как /map/fields/batch,
        только admin/superadmin), loads — нагрузка ТБ текущего этапа (как /map/scores/batch). Одна транзакция:
        ошибка или чужая правка в любой части -> ничего не записано (400/409)."""
        u = current_user(db) or {}
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({'ok': False, 'error': 'Нужен объект с полями fields и loads'}), 400
        fields, loads = body.get('fields') or [], body.get('loads') or []
        if not isinstance(fields, list) or not isinstance(loads, list):
            return jsonify({'ok': False, 'error': 'fields и loads должны быть списками'}), 400
        if not fields and not loads:
            return jsonify({'ok': False, 'error': 'Нет изменений для сохранения'}), 400
        if fields and u.get('role') not in ('admin', 'superadmin'):
            return jsonify({'ok': False, 'error': 'Редактирование доступно только администратору'}), 403
        done, ld_tasks, load = [], [], None
        try:
            with db.transaction() as raw:
                if fields:
                    done = map_fields_batch(db, fields, raw_tx=raw)
                if loads:
                    ld_tasks, load = _amap.set_map_scores_batch(db, loads, u, raw_tx=raw)
        except (MapFieldsConflict, _amap.MapScoresConflict) as e:
            return jsonify({'ok': False, 'error': str(e)}), 409
        except ValueError as e:
            return jsonify({'ok': False, 'error': str(e)}), 400
        for tid, name, changes, _vals in done:
            _audit(db, u, 'update', 'task', tid, {'name': name, 'source': 'map_inline', 'changes': changes})
            try:
                app.config['PLUGIN_REGISTRY'].emit('on_task_save', user=u, task_id=tid, created=False)
            except Exception as _e:
                print(f'[map_edit] on_task_save: {_e}')
        if done or loads:
            app.config['PLUGIN_REGISTRY'].emit('on_map_change', user=u, reason='Карта проверок: правка в режиме «Редактировать»')
        return jsonify({'ok': True, 'saved': len(done), 'tasks': [dict(v, id=tid) for tid, _n, _c, v in done],
                        'load_tasks': ld_tasks, 'load': load})

    @app.route('/api/tracker/map/task', methods=['POST'])
    @login_required
    @permission_required('action.task.edit')
    def api_map_task_edit():
        """Правка полей карты у одной проверки:
          map_status — «Статус АП» (только статус, который приходил из файла); статус трекера следует за ним;
          Баллы «Загрузки ТБ» задаёт только импорт Excel; ручная нагрузка — общий редактор Карты/Ганта.
          points     — v1.17: баллы рейтинга банкам проверки ({банк: число}, 0 допустим, пусто — не выставлено);
          project    — v1.17: поля строки «Таблицы текущих проектов» ({заголовок: значение}).
        v1.24: у проверки с датами этапов «Статус АП» считается по плану — вручную только «Отмена» (пусто или статус
        плана снимают отмену). Перевод в «Завершено» баллов не требует: если их не хватает, администраторам
        уходит уведомление, оценка — в «Рейтинг и загрузка ТБ».
        Следующая загрузка карты из файла снова заменит «Статус АП» и «Загрузку ТБ» значениями файла."""
        body = request.get_json(silent=True, force=True) or {}
        if 'scores' in body:
            return jsonify({'success': False, 'error': 'Баллы «Загрузки ТБ» задаются только импортом Excel. Для ручной нагрузки используйте редактор нагрузки.'}), 400
        tid = str(body.get('id') or '').strip()
        row = db.query_one('SELECT id, name, status, lead_department, map_lead_tb, map_participants, map_status, '
                           'map_scores_json, map_points_json, map_project_json FROM tasks WHERE id=?', (tid,)) if tid else None
        if not row:
            return jsonify({'success': False, 'error': 'Проверка не найдена'}), 404
        sets, before, after = {}, {}, {}
        full = db.query_one('SELECT * FROM tasks WHERE id=?', (tid,)) or {}
        shift = None
        reason = str(body.get('reason') or '').strip()[:500]
        dry = bool(body.get('dry_run'))
        want_end = body.get('plan_end') if 'plan_end' in body else None
        if 'map_status' in body or want_end is not None:
            v = _amap.canon_status(body.get('map_status')) if 'map_status' in body else _amap.canon_status(row['map_status'])
            if v and 'map_status' in body:
                allowed = {_amap._norm(x): x for x in (_amap.OTHER_STATUSES if full.get('task_kind') == 'other' else _amap.statuses(db))}
                if _amap._norm(v) not in allowed:
                    return jsonify({'success': False, 'error': 'Статус «%s» не встречается в карте проверок' % v[:60]}), 400
                v = allowed[_amap._norm(v)]
            if _amap._norm(v) in _amap.STATUS_DONE and _amap._norm(v) != _amap._norm(row['map_status']):
                return jsonify({'success': False, 'error': '«Завершено» ставится автоматически, когда суперадмин согласует '
                                'оценки проверки в «Рейтинг и загрузка ТБ»'}), 400
            _plan = _amap.plan_info(full)
            if full.get('task_kind') == 'other':
                if want_end is not None:
                    try:
                        changes = _amap.other_date_edit(full, want_end)
                    except ValueError as e:
                        return jsonify({'success': False, 'error': str(e)}), 400
                    for col, d in changes.items():
                        if full.get(col) != d:
                            sets[col] = d
                            before[col], after[col] = full.get(col), d
                if dry:
                    return jsonify({'success': True, 'dry_run': True, 'need_reason': False,
                                    'preview': dict(status=v, periods=json.loads(sets.get('periods_json') or full.get('periods_json') or '[]'),
                                                    end=sets.get('map_plan_end') or _amap.map_end(full))})
            elif _plan and _amap._norm(v) not in _amap.STATUS_CANCEL and _amap._norm(v) not in _amap.STATUS_DONE:
                # v1.25 (вариант Б): ручная смена статуса и даты окончания этапа правит этапы плана
                try:
                    shift = _amap.plan_shift(full, v or _plan['status'], want_end)
                except ValueError as e:
                    return jsonify({'success': False, 'plan': _plan, 'error': str(e)}), 400
                v = shift['status']
                moved = bool(shift['stage_extension'])
                if dry:
                    return jsonify({'success': True, 'dry_run': True, 'preview': shift, 'need_reason': moved})
                if moved and not reason:
                    return jsonify({'success': False, 'need_reason': True, 'preview': shift,
                                    'error': 'Окончание этапа продлевается — укажите причину переноса'}), 400
                for ch in shift['changes']:
                    sets['stage_%s_start' % ch['key']] = ch['new']
                for ch in shift['end_changes']:
                    sets['stage_%s_end' % ch['key']] = ch['new']
                if shift['stage'] and (shift['changes'] or shift['end_changes'] or want_end is not None):
                    sets['map_plan_end'] = shift['end']  # совместимость, не baseline
                if shift['changes'] or shift['end_changes']:
                    before['plan'] = {'stages': shift['old_starts'], 'ends': shift['old_ends'], 'deadline': shift['old_deadline']}
                    after['plan'] = {'stages': shift['starts'], 'ends': shift['ends'], 'deadline': shift['deadline'],
                                     'reason': reason}
            else:
                if _plan and want_end is not None:
                    return jsonify({'success': False, 'error': 'Дата окончания этапа у отменённой проверки не меняется'}), 400
                probe = dict(full, map_status=v)
                stage = _amap.current_stage_key(probe)
                if want_end is not None:
                    from db import _validate_task_stages
                    ok, err = _validate_task_stages({}, {stage or 'подготовка': want_end})
                    if not ok:
                        return jsonify({'success': False, 'error': err}), 400
                    d = _amap.parse_day(want_end) if str(want_end or '').strip() else ''
                    if str(want_end or '').strip() and not d:
                        return jsonify({'success': False, 'error': 'Некорректная дата окончания этапа'}), 400
                else:
                    # Смена статуса не переносит дату прежнего этапа на новый.
                    from db import _compute_task_stages
                    d = next((st['end'] for st in _compute_task_stages(full) if st['key'] == stage), '')
                if stage and (want_end is not None or v != row['map_status']):
                    col = 'stage_%s_end' % stage
                    if full.get(col) != d:
                        sets[col] = d
                        before[col], after[col] = full.get(col), d
                if (want_end is not None or v != row['map_status']) and d != (full.get('map_plan_end') or ''):
                    sets['map_plan_end'] = d
                    before['map_plan_end'], after['map_plan_end'] = full.get('map_plan_end') or '', d
                from db import _validate_task_stage_candidate
                ok, err = _validate_task_stage_candidate(dict(probe, **sets))
                if not ok:
                    return jsonify({'success': False, 'error': err}), 400
                if (want_end is not None and d and d < _amap.samara_today().isoformat()
                        and (current_user(db) or {}).get('role') not in ('admin', 'superadmin')):
                    return jsonify({'success': False, 'error': 'Дата окончания этапа не может быть раньше сегодняшнего дня'}), 400
                from db import TASK_STAGE_LABELS, _compute_task_stages
                old_stages = _compute_task_stages(full)
                preview_stages = _compute_task_stages(dict(probe, **sets))
                starts = {st['key']: st['start'] for st in old_stages}
                old_ends = {st['key']: st['end'] for st in old_stages}
                previous_end = old_ends.get(stage, '')
                extension_days = ((_amap._pdate(d) - _amap._pdate(previous_end)).days
                                  if d and previous_end and d > previous_end else 0)
                extension = {'key': stage, 'label': TASK_STAGE_LABELS.get(stage, stage),
                             'old': previous_end, 'new': d, 'days': extension_days} if extension_days else None
                end_changes = [{'key': st['key'], 'label': st['label'],
                                'old': full.get('stage_%s_end' % st['key']), 'new': st['end']}
                               for st in preview_stages if 'stage_%s_end' % st['key'] in sets]
                shift = {'status': v, 'stage': stage or '', 'end': d,
                         'starts': starts, 'old_starts': dict(starts),
                         'ends': {st['key']: st['end'] for st in preview_stages},
                         'old_ends': old_ends, 'stages': preview_stages,
                         'end_changes': end_changes, 'changes': [],
                         'stage_extension': extension, 'stage_days': extension_days,
                         'deadline': full.get('deadline') or '',
                         'old_deadline': full.get('deadline') or '', 'deadline_days': 0}
                moved = bool(extension)
                if dry:
                    return jsonify({'success': True, 'dry_run': True, 'need_reason': moved, 'preview': shift})
                if moved and not reason:
                    return jsonify({'success': False, 'need_reason': True, 'preview': shift,
                                    'error': 'Окончание этапа продлевается — укажите причину переноса'}), 400
                if end_changes:
                    before['plan'] = {'stages': shift['old_starts'], 'ends': shift['old_ends'],
                                      'deadline': shift['old_deadline']}
                    after['plan'] = {'stages': shift['starts'], 'ends': shift['ends'],
                                     'deadline': shift['deadline'], 'reason': reason}
            if v != (row['map_status'] or ''):
                sets['map_status'] = v
                before['map_status'], after['map_status'] = row['map_status'] or '', v
            if v:
                st = _amap.other_tracker_status(v) if full.get('task_kind') == 'other' else _amap.tracker_status(v)
                if st != (row['status'] or ''):
                    sets['status'] = st
                    before['status'], after['status'] = row['status'] or '', st

        def _nums(sc, what, lo, hi, keep_zero):
            if not isinstance(sc, dict):
                raise ValueError('Некорректный формат: %s' % what)
            out = {}
            for b, x in sc.items():
                b = str(b).strip().upper()
                if b not in _amap.tb_banks.ABBRS:
                    raise ValueError('Неизвестный банк «%s»' % b[:20])
                if x is None or (isinstance(x, str) and not x.strip()):
                    continue
                try:
                    f = float(str(x).replace(',', '.').replace(' ', '').replace('\xa0', ''))
                except ValueError:
                    raise ValueError('%s: «%s» не число' % (b, str(x)[:20]))
                if f != f or f < lo or f > hi:
                    raise ValueError('%s: %s должна быть от %s до %s' % (b, what, lo, hi))
                if f or keep_zero:
                    out[b] = round(f, 4)
            return {b: out[b] for b in _amap.tb_banks.ABBRS if b in out}

        try:
            if 'points' in body:
                pts = _nums(body.get('points'), 'балл', -_amap.MAX_POINTS, _amap.MAX_POINTS, True)
                js = json.dumps(pts, ensure_ascii=False) if pts else ''
                if _amap.points_of(js) != _amap.points_of(row['map_points_json']):
                    sets['map_points_json'] = js
                    before['points'], after['points'] = _amap.points_of(row['map_points_json']), pts
            if 'project' in body:
                pj = body.get('project')
                if not isinstance(pj, dict):
                    raise ValueError('Некорректный формат полей таблицы проектов')
                known = {_amap._norm(f['name']): f for f in _amap.project_fields(db)}
                choices = _amap.project_choices(db)
                cur_pj = _amap.project_of(row['map_project_json'])
                new_pj = dict(cur_pj)
                for k, x in pj.items():
                    f = known.get(_amap._norm(k))
                    if not f:
                        raise ValueError('Неизвестное поле «%s»' % str(k)[:40])
                    if x is None or (isinstance(x, str) and not x.strip()):
                        new_pj.pop(f['name'], None)
                        continue
                    if f['numeric']:
                        try:
                            x = float(str(x).replace(',', '.').replace(' ', ''))
                        except ValueError:
                            raise ValueError('«%s»: нужно число' % f['name'])
                        x = int(x) if x == int(x) else round(x, 4)
                    else:
                        x = str(x).strip()[:2000]
                    new_pj[f['name']] = _amap.validate_project_choice(f['name'], x, choices)
                if new_pj != cur_pj:
                    sets['map_project_json'] = json.dumps(new_pj, ensure_ascii=False) if new_pj else ''
                    before['project'], after['project'] = cur_pj, new_pj
        except ValueError as e:
            return jsonify({'success': False, 'error': str(e)}), 400
        # v1.24: переход в «Завершено» баллов не требует — проверка попадает в «Рейтинг и загрузка ТБ» для оценки;
        # если баллов или полей строки проектов не хватает, администраторам уходит уведомление
        eval_notice = 'map_status' in sets and _amap._norm(sets['map_status']) == _amap._norm(_amap.STATUS_EVAL)
        u = current_user(db)
        if sets:
            with db.transaction() as tx:
                tx.exec('UPDATE tasks SET %s WHERE id=?' % ', '.join('"%s"=?' % k for k in sets), list(sets.values()) + [tid])
                if shift and shift['stage_extension']:
                    _amap.record_extension(tx, full, shift, reason, (u or {}).get('display_name') or (u or {}).get('username') or '')
            if hasattr(db, '_invalidate_cache'):
                db._invalidate_cache()
            _audit(db, u, 'edit', 'audit_map', tid, {'name': row['name'], 'before': before, 'after': after})
            if eval_notice:
                _amap.notify_eval_if_missing(db, tid, actor=u)
            reason = 'Карта проверок: ' + ', '.join(
                {'map_status': '«Статус АП»', 'map_scores_json': '«Загрузка ТБ»', 'map_points_json': 'баллы участников',
                 'map_project_json': 'поля таблицы проектов', 'map_plan_end': '«Окончание этапа»', 'deadline': 'срок'
                 }.get(k, k) for k in sets if k != 'status' and not k.startswith('stage_')) \
                + (', этапы плана' if any(k.startswith('stage_') for k in sets) else '') \
                + ' — ' + (row['name'] or '')[:80]
            app.config['PLUGIN_REGISTRY'].emit('on_map_change', user=u, reason=reason, task_id=tid)
        cur = db.query_one('SELECT * FROM tasks WHERE id=?', (tid,))
        out = _amap.map_task_public(cur, bool(sets))
        from db import TASK_STAGE_COLS as DB_STAGE_COLS, TASK_STAGE_END_COLS, _compute_task_stages
        # v1.25: поля проверки после правки — карта обновляет строку без перезагрузки
        stages = _compute_task_stages(cur)
        out['task'] = dict({k: cur.get(k) for k in ('deadline', 'map_plan_end', 'completed_at', 'periods_json', 'task_kind', 'bank_loads_json') + tuple(DB_STAGE_COLS) + tuple(TASK_STAGE_END_COLS)},
                           stages=stages, ends={st['key']: st['end'] for st in stages},
                           plan=_amap.plan_info(cur), map_end=_amap.map_end(cur),
                           extensions=_amap.extensions_by_task(db, [tid]).get(tid, []))
        if shift:
            out['shift'] = shift
        return jsonify(out)

    @app.route('/api/tracker/task/card', methods=['GET'])
    @login_required
    @permission_required('tab.summary')
    def api_task_card():
        task_id = request.args.get('task', '').strip()
        emp_filter = request.args.get('employee', '').strip()
        if not task_id:
            return jsonify({'success': False, 'error': 'Нужен task'}), 400
        date_from = request.args.get('from', '').strip()
        date_to = request.args.get('to', '').strip()
        if not _valid_date(date_from):
            date_from = date.today().replace(day=1).strftime('%Y-%m-%d')
        if not _valid_date(date_to):
            date_to = date.today().strftime('%Y-%m-%d')
        data = _data(db)
        em = {e['id']: e for e in data['employees']}
        tm = {t['id']: t for t in data['tasks']}
        t = tm.get(task_id)
        if not t:
            return jsonify({'success': False, 'error': 'Задача не найдена'}), 404
        today_d = date.today()
        today = today_d.strftime('%Y-%m-%d')
        holidays = data['holidays']

        ts_raw = t.get('start_date') or date_from
        te_raw = t.get('deadline') or date_to
        try:
            ts = datetime.strptime(ts_raw, '%Y-%m-%d').date()
        except Exception:
            ts = datetime.strptime(date_from, '%Y-%m-%d').date()
        try:
            te = datetime.strptime(te_raw, '%Y-%m-%d').date()
        except Exception:
            te = datetime.strptime(date_to, '%Y-%m-%d').date()
        if t.get('deadline') and _valid_date(t['deadline']) and t['deadline'] < today \
                and t.get('status') not in ('done', 'archived'):
            te = today_d
        df = datetime.strptime(date_from, '%Y-%m-%d').date()
        dt_ = datetime.strptime(date_to, '%Y-%m-%d').date()
        ts_show = max(ts, df)
        te_show = min(te, dt_)
        if ts_show > te_show:
            ts_show, te_show = df, dt_

        # PATCH 1.0.8: не учитываем будущие отметки в статистике карточки задачи
        try:
            _ifu_tc = str(db.get_setting('stats_ignore_future', '1')) != '0'
        except Exception:
            _ifu_tc = True
        matrix = {}
        total = 0.0
        for l in data['log']:
            if l.get('task_id') != task_id:
                continue
            if emp_filter and l.get('employee_id') != emp_filter:
                continue
            ldate = l.get('date', '')
            if not ldate or ldate < date_from or ldate > date_to:
                continue
            if _ifu_tc and ldate > today:
                continue
            eid = l.get('employee_id')
            h = float(l.get('hours', 0) or 0)
            matrix.setdefault(eid, {})
            matrix[eid][ldate] = matrix[eid].get(ldate, 0.0) + h
            total += h

        combined = {}
        for eid, cm in matrix.items():
            for dk, h in cm.items():
                combined[dk] = combined.get(dk, 0.0) + h

        comb_cells = []
        max_h = 0.0
        cur = ts_show
        while cur <= te_show:
            dk = cur.strftime('%Y-%m-%d')
            h = round(combined.get(dk, 0.0) * 4) / 4
            if h > max_h:
                max_h = h
            wd = cur.weekday()
            is_wknd = wd >= 5
            is_hol = dk in holidays
            comb_cells.append({
                'date': dk, 'hours': h,
                'is_workday': (wd in WORK_WEEKDAYS) and not is_hol,
                'is_weekend': is_wknd, 'is_holiday': is_hol, 'is_today': dk == today,
            })
            cur += timedelta(days=1)

        _assigned_ids = list(t.get('assignees') or [])
        for _aid in _assigned_ids:
            if _aid and _aid not in matrix:
                matrix[_aid] = {}
        rows = []
        for eid, cm in matrix.items():
            e = em.get(eid) or {'id': eid, 'name': '— удалён —', 'color': '#888'}
            tot = sum(cm.values())
            ad = sum(1 for h in cm.values() if h > 0)
            emp_ck = _emp_completion_kind(t, data['log'], eid)
            emp_cells = []
            cur2 = ts_show
            while cur2 <= te_show:
                dk2 = cur2.strftime('%Y-%m-%d')
                h2 = round(cm.get(dk2, 0.0) * 4) / 4
                wd2 = cur2.weekday()
                is_wknd2 = wd2 >= 5
                is_hol2 = dk2 in holidays
                emp_cells.append({
                    'date': dk2, 'hours': h2,
                    'is_workday': (wd2 in WORK_WEEKDAYS) and not is_hol2,
                    'is_weekend': is_wknd2,
                    'is_holiday': is_hol2,
                    'is_today': dk2 == today,
                })
                cur2 += timedelta(days=1)
            _last_recs = [l for l in data['log']
                          if l.get('employee_id') == eid and l.get('task_id') == task_id]
            _last_recs.sort(key=lambda x: ((x.get('date') or ''), (x.get('id') or 0)))
            _last_status = _last_recs[-1].get('status', '') if _last_recs else ''
            _assigned = eid in (t.get('assignees') or [])
            _worked = tot > 0
            _cov = 0
            try:
                _cov = _calc_coverage(t, e, _last_recs, today_d)[2]
            except Exception:
                _cov = 0
            rows.append({
                'employee_id': eid,
                'employee_name': e.get('name', ''),
                'employee_color': e.get('color', '#888'),
                'employee_department': e.get('department', ''),
                'total_hours': round(tot * 4) / 4,
                'active_days': ad,
                'overdue': _emp_is_overdue(t, data['log'], eid, today),
                'emp_completed_at': _emp_last_done_date(data['log'], eid, task_id),
                'emp_completion_kind': emp_ck,
                'cells': emp_cells,
                'assigned': bool(_assigned),
                'worked': bool(_worked),
                'coverage': _cov,
                'last_status': _last_status,
            })
        rows.sort(key=lambda x: (0 if x.get('worked') else 1, -x['total_hours'], (x.get('employee_name') or '').lower()))

        logs_all = [l for l in data['log'] if l.get('task_id') == task_id]
        ad_all, pd_all, cov = _calc_coverage(t, None, logs_all, today_d)
        dd = None
        ck = _completion_kind(t)
        if ck and t.get('completed_at') and t.get('deadline'):
            try:
                dd = (datetime.strptime(t['completed_at'][:10], '%Y-%m-%d').date()
                      - datetime.strptime(t['deadline'], '%Y-%m-%d').date()).days
            except Exception:
                dd = None

        _feed = []
        _links_list = []
        for _l in data['log']:
            if _l.get('task_id') != task_id:
                continue
            _ld = _l.get('date', '')
            _eid = _l.get('employee_id', '')
            _e = em.get(_eid) or {}
            _cm = (_l.get('comment') or '').strip()
            # PATCH v1.0.19: все отметки в ленте
            _feed.append({
                'date': _ld,
                'employee_id': _eid,
                'employee_name': _e.get('name', ''),
                'employee_color': _e.get('color', '#888'),
                'comment': _cm[:1500],
                'hours': float(_l.get('hours', 0) or 0),
                'status': _l.get('status', ''),
                'status_label': STATUS_LABELS.get(_l.get('status', ''), ''),
            })
            _lk = (_l.get('link') or '').strip()
            if _lk:
                _links_list.append({
                    'date': _ld,
                    'employee_name': _e.get('name', ''),
                    'employee_color': _e.get('color', '#888'),
                    'link': _lk[:500],
                })
        _feed.sort(key=lambda x: x['date'], reverse=True)
        _links_list.sort(key=lambda x: x['date'], reverse=True)
        _first_log = min((l.get('date', '') for l in logs_all if l.get('date')), default='')
        _last_log = max((l.get('date', '') for l in logs_all if l.get('date')), default='')
        return jsonify({
            'success': True, 'from': date_from, 'to': date_to,
            'task': {
                'id': t['id'], 'name': t.get('name', ''),
                'icon': t.get('icon', '📋'),
                'tags': list(t.get('tags') or []),
                'status': t.get('status', 'active'),
                'start_date': t.get('start_date', ''),
                'deadline': t.get('deadline', ''),
                'completed_at': t.get('completed_at', ''),
                'auto_closed_at': t.get('auto_closed_at', ''),
                'completion_kind': ck, 'days_delta': dd,
                'overdue': _is_overdue(t, today),
                'description': t.get('description', ''),
                # Комментарии — только администратору, как в /api/tracker/state
                'folder': t.get('folder', '') if (current_user(db) or {}).get('role') in ('admin', 'superadmin') else '',
                'orders': list(t.get('orders') or []),
                'links': list(t.get('links') or []),
                'extra_meta': list(t.get('extra_meta') or []),
            },
            'cells': comb_cells, 'max_hours': max_h,
            'employees': rows,
            'total_hours': round(total * 4) / 4,
            'active_days': ad_all, 'possible_days': pd_all, 'coverage': cov,
            'feed': _feed[:80],
            'links': _links_list[:40],
            'first_log': _first_log,
            'last_log': _last_log,
        })

    # ============================================================
    # API: STATS
    # ============================================================
    @app.route('/api/tracker/stats', methods=['GET'])
    @login_required
    @permission_required('tab.stats')
    def api_stats():
        data = _data(db)
        u = current_user(db)
        perms = effective_permissions(db, u)
        date_from = request.args.get('from', '').strip()
        date_to = request.args.get('to', '').strip()
        emp_filter = request.args.get('employee', '').strip()
        dept_filter = request.args.get('department', '').strip()
        team_filter = request.args.get('team', '').strip()
        tag_filter = request.args.get('tag', '').strip()

        tag_mode = (request.args.get('tag_mode') or 'any').strip().lower()
        if tag_mode not in ('any', 'all'):
            tag_mode = 'any'
        if tag_filter:
            wanted_tags = [x.strip() for x in tag_filter.split(',') if x.strip()]
            if wanted_tags:
                if tag_mode == 'all':
                    data['tasks'] = [
                        t for t in data['tasks']
                        if all(tag in (t.get('tags') or []) for tag in wanted_tags)
                    ]
                else:
                    data['tasks'] = [
                        t for t in data['tasks']
                        if any(tag in (t.get('tags') or []) for tag in wanted_tags)
                    ]
                _valid_tag_task_ids = {t['id'] for t in data['tasks']}
                data['log'] = [l for l in data['log']
                               if l.get('task_id') in _valid_tag_task_ids]

        if not _valid_date(date_from):
            date_from = date.today().replace(day=1).strftime('%Y-%m-%d')
        if not _valid_date(date_to):
            date_to = date.today().strftime('%Y-%m-%d')
        df = datetime.strptime(date_from, '%Y-%m-%d').date()
        dt_ = datetime.strptime(date_to, '%Y-%m-%d').date()
        if df > dt_:
            df, dt_ = dt_, df
        today = date.today().strftime('%Y-%m-%d')
        team_ids = _team_filter_emp_ids(data, team_filter)

        em = {e['id']: e for e in data['employees']}
        tm = {t['id']: t for t in data['tasks']}

        emp_ids = set()
        for e in data['employees']:
            if emp_filter and e['id'] != emp_filter:
                continue
            if dept_filter and e.get('department_id', '') != dept_filter:
                continue
            if team_ids is not None and e['id'] not in team_ids:
                continue
            if not perms.get('block.stats.other_employees'):
                my_emp = u.get('employee_id') or ''
                if not my_emp or e['id'] != my_emp:
                    continue
            if e.get('fired') and e.get('fired_date') and e['fired_date'] <= date_from:
                continue
            emp_ids.add(e['id'])

        def log_in_period(l):
            e = em.get(l.get('employee_id'))
            if not e:
                return True
            dk = l.get('date', '')
            if not dk:
                return False
            return _is_active_on(e, dk)

        # PATCH 1.0.5: не учитываем отметки на будущее, если включён флаг
        try:
            _ifu_stats = str(db.get_setting('stats_ignore_future', '1')) != '0'
        except Exception:
            _ifu_stats = True
        _today_stats = date.today().strftime('%Y-%m-%d')
        logs_period = [l for l in data['log']
                       if date_from <= l.get('date', '') <= date_to
                       and (not _ifu_stats or (l.get('date', '') <= _today_stats))
                       and l.get('employee_id') in emp_ids
                       and log_in_period(l)]
        hours_by_emp = {}
        for l in logs_period:
            eid = l['employee_id']
            hours_by_emp[eid] = hours_by_emp.get(eid, 0.0) + float(l.get('hours', 0) or 0)

        by_employee = []
        for e in data['employees']:
            if e['id'] not in emp_ids:
                continue
            eid = e['id']
            task_ids = {t['id'] for t in data['tasks'] if eid in t.get('assignees', [])}
            task_ids |= {l.get('task_id') for l in logs_period
                         if l.get('employee_id') == eid}
            tasks_rel = [tm[tid] for tid in task_ids if tid in tm]
            emp_logs_all = [l for l in data['log'] if l.get('employee_id') == eid]

            done_cnt = active_cnt = overdue_cnt = 0
            early_ids = set(); late_ids = set(); on_time_ids = set()
            for t in tasks_rel:
                if _emp_done_task(t, emp_logs_all, eid):
                    done_cnt += 1
                elif t.get('status') == 'active':
                    active_cnt += 1
                if _emp_is_overdue(t, emp_logs_all, eid, today):
                    overdue_cnt += 1
                k = _emp_completion_kind(t, emp_logs_all, eid)
                if k == 'early':
                    early_ids.add(t['id'])
                elif k == 'late':
                    late_ids.add(t['id'])
                elif k == 'on_time':
                    on_time_ids.add(t['id'])

            wdone = set(); wprog = set()
            for l in logs_period:
                if l.get('employee_id') != eid:
                    continue
                st = l.get('status', 'done')
                if st == 'done':
                    wdone.add(l.get('task_id'))
                elif st == 'in_progress':
                    wprog.add(l.get('task_id'))

            vac_d = sick_d = trip_d = 0
            for v in e.get('vacations', []) or []:
                vf, vt = v.get('from', ''), v.get('to', '')
                if not vf or not vt:
                    continue
                s = max(vf, date_from)
                ee = min(vt, date_to)
                if s <= ee:
                    days = (datetime.strptime(ee, '%Y-%m-%d')
                            - datetime.strptime(s, '%Y-%m-%d')).days + 1
                    vt_type = v.get('type', 'vacation')
                    if vt_type == 'sick_leave':
                        sick_d += days
                    elif vt_type == 'business_trip':
                        trip_d += days
                    else:
                        vac_d += days

            by_employee.append({
                'employee_id': eid,
                'employee_name': e.get('name', ''),
                'employee_color': e.get('color', '#888'),
                'employee_department': e.get('department', ''),
                'employee_fired': bool(e.get('fired')),
                'employee_fired_date': e.get('fired_date', ''),
                'hours': round(hours_by_emp.get(eid, 0.0) * 4) / 4,
                'total_tasks': len(tasks_rel),
                'done_tasks': done_cnt,
                'active_tasks': active_cnt,
                'overdue_tasks': overdue_cnt,
                'worked_done': len(wdone),
                'worked_in_progress': len(wprog),
                'early_done': len(early_ids),
                'late_done': len(late_ids),
                'on_time_done': len(on_time_ids),
                'vacation_days': vac_d,
                'sick_days': sick_d,
                'business_trip_days': trip_d,
            })
        _emp_order_map = {e['id']: i for i, e in enumerate(data['employees'])}
        by_employee.sort(key=lambda r: _emp_order_map.get(r['employee_id'], 999999))

        by_task = []
        for t in data['tasks']:
            tid = t['id']
            assigned_f = [a for a in t.get('assignees', []) if a in emp_ids]
            logs_t = [l for l in logs_period if l.get('task_id') == tid]
            if dept_filter:
                dept_ids = {e['id'] for e in data['employees']
                            if e.get('department_id') == dept_filter}
                if not _task_matches_dept(t, dept_filter, dept_ids):
                    if not assigned_f and not logs_t:
                        continue
            if not assigned_f and not logs_t:
                continue
            workers = {l['employee_id'] for l in logs_t}
            total_h = sum(float(l.get('hours', 0) or 0) for l in logs_t)
            any_done = any(l.get('status') == 'done' for l in logs_t)
            any_ip = any(l.get('status') == 'in_progress' for l in logs_t)
            ck = _completion_kind(t)
            closed_by = []
            for a in assigned_f:
                alogs = [l for l in data['log'] if l.get('employee_id') == a]
                if _emp_closed_task(alogs, a, tid):
                    closed_by.append(a)
            by_task.append({
                'task_id': tid, 'task_name': t.get('name', ''),
                'task_icon': t.get('icon', '📋'),
                'task_tags': list(t.get('tags') or []),
                'status': t.get('status', 'active'),
                'deadline': t.get('deadline', ''),
                'completed_at': t.get('completed_at', ''),
                'completion_kind': ck,
                'overdue': _is_overdue(t, today),
                'assigned_count': len(assigned_f),
                'workers_count': len(workers),
                'closed_by_count': len(closed_by),
                'hours': round(total_h * 4) / 4,
                'any_done': any_done,
                'any_in_progress': any_ip,
            })
        by_task.sort(key=lambda r: -r['hours'])

        overall = {
            'employees_count': len(by_employee),
            'tasks_total': sum(r['total_tasks'] for r in by_employee),
            'tasks_done': sum(r['done_tasks'] for r in by_employee),
            'tasks_active': sum(r['active_tasks'] for r in by_employee),
            'tasks_overdue': sum(r['overdue_tasks'] for r in by_employee),
            'early_done': sum(r['early_done'] for r in by_employee),
            'late_done': sum(r['late_done'] for r in by_employee),
            'on_time_done': sum(r['on_time_done'] for r in by_employee),
            'hours_total': round(sum(r['hours'] for r in by_employee) * 4) / 4,
            'vacation_days': sum(r['vacation_days'] for r in by_employee),
            'sick_days': sum(r['sick_days'] for r in by_employee),
            'business_trip_days': sum(r['business_trip_days'] for r in by_employee),
        }

        overdue_details = []
        if perms.get('block.stats.overdue'):
            for t in data['tasks']:
                assigned = [e for e in data['employees']
                            if e['id'] in t.get('assignees', [])]
                if not perms.get('block.stats.other_employees') and u.get('employee_id'):
                    assigned = [e for e in assigned if e['id'] == u['employee_id']]
                if dept_filter:
                    assigned = [e for e in assigned
                                if e.get('department_id') == dept_filter]
                if team_ids is not None:
                    assigned = [e for e in assigned if e['id'] in team_ids]
                if emp_filter:
                    assigned = [e for e in assigned if e['id'] == emp_filter]
                if (emp_filter or dept_filter or team_filter) and not assigned:
                    continue
                overdue_emps = []
                for e in assigned:
                    elogs = [l for l in data['log'] if l.get('employee_id') == e['id']]
                    if _emp_is_overdue(t, elogs, e['id'], today):
                        overdue_emps.append(e)
                if not overdue_emps:
                    continue
                try:
                    days_ov = (date.today() - datetime.strptime(
                        t.get('deadline', ''), '%Y-%m-%d').date()).days
                except Exception:
                    days_ov = 0
                overdue_details.append({
                    'task_id': t['id'], 'task_name': t.get('name', ''),
                    'task_icon': t.get('icon', '📋'),
                    'deadline': t.get('deadline', ''),
                    'days_overdue': days_ov,
                    'status': t.get('status', 'active'),
                    'assignees': [{
                        'id': e['id'], 'name': e.get('name', ''),
                        'color': e.get('color', '#888'),
                    } for e in overdue_emps],
                })
            overdue_details.sort(key=lambda x: -x['days_overdue'])

        tag_stats = {}
        for t in data['tasks']:
            for tag in (t.get('tags') or []):
                ts = tag_stats.setdefault(tag, {
                    'tag': tag, 'tasks': 0, 'hours': 0.0,
                    'done': 0, 'overdue': 0,
                })
                ts['tasks'] += 1
                if t.get('status') == 'done':
                    ts['done'] += 1
                if _is_overdue(t, today):
                    ts['overdue'] += 1
        task_tag_map = {t['id']: (t.get('tags') or []) for t in data['tasks']}
        for l in logs_period:
            tid = l.get('task_id')
            h = float(l.get('hours', 0) or 0)
            for tag in task_tag_map.get(tid, []):
                tag_stats[tag]['hours'] += h
        for v in tag_stats.values():
            v['hours'] = round(v['hours'] * 4) / 4
        tags_summary = sorted(tag_stats.values(), key=lambda x: -x['hours'])

        all_days_stats = []
        curd = df
        while curd <= dt_:
            all_days_stats.append(curd.strftime('%Y-%m-%d'))
            curd += timedelta(days=1)
        hours_by_day = {dk: 0.0 for dk in all_days_stats}
        for l in logs_period:
            dk = l.get('date', '')
            if dk in hours_by_day:
                hours_by_day[dk] += float(l.get('hours', 0) or 0)
        hours_series = [
            {'date': dk, 'hours': round(hours_by_day[dk] * 4) / 4}
            for dk in all_days_stats
        ]

        return jsonify({
            'success': True, 'from': date_from, 'to': date_to,
            'by_employee': by_employee, 'by_task': by_task,
            'overall': overall, 'overdue_details': overdue_details,
            'tags_summary': tags_summary,
            'hours_series': hours_series,
            'absence_types': ABSENCE_TYPES,
        })

    # ============================================================
    # (удалён мёртвый /api/tracker/heatmap — тепловая карта сотрудников
    #  обслуживается /api/plugins/gantt/heatmap в core/plugins/gantt.py)
    # ============================================================

    # ============================================================
    # SETTINGS API
    # ============================================================
    @app.route('/api/settings/users', methods=['GET'])
    @login_required
    @permission_required('tab.settings')
    def api_users_list():
        u = current_user(db)
        out = []
        for r in db.users_list():
            perms_full = effective_permissions(db, r)
            out.append({
                'id': r['id'],
                'username': r['username'],
                'role': r['role'],
                'display_name': r.get('display_name', ''),
                'employee_id': r.get('employee_id', ''),
                'is_active': bool(r.get('is_active')),
                'created_at': r.get('created_at', ''),
                'last_login': r.get('last_login', ''),
                'permissions': perms_full,
                'is_admin': is_admin_role(r['role']),
            })
        return jsonify({
            'success': True, 'users': out,
            'permission_groups': [{
                'title': g['title'],
                'items': [{'key': k, 'label': v} for k, v in g['items']],
            } for g in PERMISSION_GROUPS],
            'default_user': sorted(DEFAULT_USER_PERMISSIONS),
            'default_guest': sorted(GUEST_PERMISSIONS),
            'current_user_id': u['id'],
            'is_admin': is_admin_role(u['role']),
            'current_role': u['role'],
            'can_assign_super': is_admin_role(u['role']),
        })

    class _UserAccessTx:
        def __init__(self, tx):
            self.tx = tx

        def query_one(self, sql, params=()):
            row = self.tx.exec(sql, params).fetchone()
            return dict(row) if row else None

        def user_permissions(self, uid):
            return {row['perm_key']: bool(row['allowed']) for row in self.tx.exec(
                'SELECT perm_key,allowed FROM user_permissions WHERE user_id=?', (uid,))}

    def _user_id(value, create=False):
        if create and value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise ValueError('uid')
        if isinstance(value, str) and (not value.isascii() or not value.isdecimal()):
            raise ValueError('uid')
        uid = int(value)
        if uid <= 0 or uid > 9223372036854775807:
            raise ValueError('uid')
        return uid

    def _access_bool(value):
        if isinstance(value, bool):
            return value
        if type(value) is int and value in (0, 1):
            return bool(value)
        if isinstance(value, str) and value.lower() in ('true', 'false', '0', '1'):
            return value.lower() in ('true', '1')
        raise ValueError('is_active/permission must be boolean')

    def _user_metadata(user):
        if user is None:
            return None
        return {key: bool(user.get(key)) if key == 'is_active' else user.get(key)
                for key in ('id', 'username', 'role', 'display_name', 'employee_id', 'is_active')}

    def _user_change_guard(store, caller, target, role, active, delete=False):
        # Роли admin и superadmin выдаёт любой активный администратор (admin или superadmin),
        # в том числе самому себе. Остальным пользователям управление учётками недоступно.
        if not caller or not caller['is_active'] or not is_admin_role(caller['role']):
            return 'forbidden', 403
        if target and target['id'] == caller['id']:
            if delete:
                return 'Нельзя удалить самого себя', 400
            if not active or not is_admin_role(role):
                return 'Нельзя понизить роль или отключить самого себя', 400
        if target and target['is_active']:
            active_admins = store.query_one(
                "SELECT COUNT(*) AS n FROM users WHERE role IN ('admin','superadmin') AND is_active=1")['n']
            if is_admin_role(target['role']) and (delete or not active or not is_admin_role(role)) and active_admins <= 1:
                return 'Нельзя изменить последнего активного администратора', 400
        return None

    def _user_access_audit(tx, caller, kind, uid, before, after, before_perms, after_perms, password_changed):
        changed = sorted(key for key in before_perms.keys() | after_perms.keys()
                         if before_perms.get(key) != after_perms.get(key))
        details = {'before': _user_metadata(before), 'after': _user_metadata(after),
                   'changed_permission_keys': changed,
                   'permissions_before': before_perms, 'permissions_after': after_perms,
                   'password_changed': bool(password_changed)}
        tx.exec('INSERT INTO audit_log (ts,user_id,username,kind,entity,entity_id,details) '
                'VALUES (?,?,?,?,?,?,?)',
                (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), caller['id'], caller['username'],
                 kind, 'user', str(uid), json.dumps(details, ensure_ascii=False)))

    @app.route('/api/settings/users/save', methods=['POST'])
    @login_required
    def api_user_save():
        u = current_user(db)
        if not is_admin_role(u.get('role')):
            return jsonify({'success': False, 'error': 'forbidden'}), 403
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({'success': False, 'error': 'body'}), 400
        try:
            uid = _user_id(body.get('id'), create=True)
            role = body.get('role', 'user')
            if role not in ('user', 'admin', 'superadmin', GUEST_ROLE):
                raise ValueError('role')
            active = _access_bool(body.get('is_active', True))
            raw_perms = body.get('permissions', {})
            if not isinstance(raw_perms, dict):
                raise ValueError('permissions')
            supplied = {key: _access_bool(value) for key, value in raw_perms.items() if key in ALL_PERMISSIONS}
            kody = body.get('kody') or ''
            if not isinstance(kody, str):
                raise ValueError('kody')
        except (ValueError, TypeError) as exc:
            return jsonify({'success': False, 'error': str(exc)}), 400
        username = str(body.get('username', '')).strip()
        display_name = str(body.get('display_name', '')).strip()[:100]
        employee_id = str(body.get('employee_id', '')).strip()
        if uid is None and not username:
            return jsonify({'success': False, 'error': 'Логин обязателен'}), 400
        if uid is None and role == GUEST_ROLE and not kody:
            kody = secrets.token_urlsafe(16)
        if uid is None and not kody:
            return jsonify({'success': False, 'error': 'Пароль обязателен'}), 400
        pwd_hash = hash_kody(kody) if kody else None
        with db.transaction() as tx:
            store = _UserAccessTx(tx)
            caller = store.query_one('SELECT * FROM users WHERE id=?', (u['id'],))
            target = store.query_one('SELECT * FROM users WHERE id=?', (uid,)) if uid is not None else None
            if uid is not None and not target:
                return jsonify({'success': False, 'error': 'Пользователь не найден'}), 404
            denial = _user_change_guard(store, caller, target, role, active)
            if denial:
                return jsonify({'success': False, 'error': denial[0]}), denial[1]
            existing = store.query_one('SELECT id FROM users WHERE username=?', (username,)) if username else None
            if existing and existing['id'] != uid:
                return jsonify({'success': False, 'error': 'Такой логин уже занят'}), 400
            before_perms = store.user_permissions(uid) if target else {}
            if target:
                tx.exec('UPDATE users SET role=?,display_name=?,employee_id=?,is_active=? WHERE id=?',
                        (role, display_name, employee_id, int(active), uid))
                if pwd_hash:
                    tx.exec('UPDATE users SET kody_hash=? WHERE id=?', (pwd_hash, uid))
            else:
                uid = tx.exec('INSERT INTO users (username,kody_hash,role,display_name,employee_id,'
                              'is_active,created_at,last_login) VALUES (?,?,?,?,?,?,?,?)',
                              (username, pwd_hash, role, display_name, employee_id, int(active),
                               datetime.now().strftime('%Y-%m-%d %H:%M:%S'), '')).lastrowid
            after = store.query_one('SELECT * FROM users WHERE id=?', (uid,))
            defaults = default_permissions_for(role)
            # Partial permission-card payloads must not reset hidden legacy keys.
            preserved = before_perms if target and target.get('role') == role else {}
            clean = {key: supplied.get(key, preserved.get(key, key in defaults))
                     for key in ALL_PERMISSIONS}
            if is_admin_role(role):
                clean = {key: key in defaults for key in ALL_PERMISSIONS}
            else:
                clean = {key: (value and key not in APPROVAL_PERMISSIONS
                               and not (role == GUEST_ROLE and key.startswith('action.')))
                         for key, value in clean.items()}
            tx.exec('DELETE FROM user_permissions WHERE user_id=?', (uid,))
            for key, allowed in clean.items():
                tx.exec('INSERT INTO user_permissions (user_id,perm_key,allowed) VALUES (?,?,?)',
                        (uid, key, int(allowed)))
            _user_access_audit(tx, caller, 'update' if target else 'create', uid, target, after,
                               before_perms, clean, bool(pwd_hash))
        return jsonify({'success': True, 'id': uid})

    @app.route('/api/settings/users/delete', methods=['POST'])
    @login_required
    def api_user_delete():
        u = current_user(db)
        if not is_admin_role(u.get('role')):
            return jsonify({'success': False, 'error': 'forbidden'}), 403
        body = request.get_json(silent=True)
        try:
            uid = _user_id(body.get('id') if isinstance(body, dict) else None)
        except (ValueError, TypeError):
            return jsonify({'success': False, 'error': 'uid'}), 400
        with db.transaction() as tx:
            store = _UserAccessTx(tx)
            caller = store.query_one('SELECT * FROM users WHERE id=?', (u['id'],))
            target = store.query_one('SELECT * FROM users WHERE id=?', (uid,))
            if not target:
                return jsonify({'success': False, 'error': 'Пользователь не найден'}), 404
            denial = _user_change_guard(store, caller, target, None, False, delete=True)
            if denial:
                return jsonify({'success': False, 'error': denial[0]}), denial[1]
            before_perms = store.user_permissions(uid)
            tx.exec('DELETE FROM user_permissions WHERE user_id=?', (uid,))
            tx.exec('DELETE FROM users WHERE id=?', (uid,))
            _user_access_audit(tx, caller, 'delete', uid, target, None, before_perms, {}, False)
        return jsonify({'success': True})

    # PATCH v2: URL роутов оставлен кириллицей — settings.js отправляет
    # fetch('/api/settings/kody', {old_kody, new_kody})
    @app.route('/api/settings/kody', methods=['POST'])
    @login_required
    def api_change_kody():
        u = current_user(db)
        body = request.get_json() or {}
        old = body.get('old_kody') or ''
        new = body.get('new_kody') or ''
        if len(new) < 6:
            return jsonify({'success': False, 'error': 'Пароль минимум 6 символов'}), 400
        # PATCH v2: verify_kody / hash_kody (кириллица), поле kody_hash латиница
        if not verify_kody((u.get('password_hash') or u.get('kody_hash') or ''), old):
            return jsonify({'success': False, 'error': 'Неверный текущий пароль'}), 400
        db.user_update(
            u['id'], u['role'], u.get('display_name', ''),
            u.get('employee_id', ''), True, pwd_hash=hash_kody(new)
        )
        _audit(db, u, 'update', 'user', u['id'], {'kody_changed': True})
        return jsonify({'success': True})

    @app.route('/api/app/version', methods=['GET'])
    @login_required
    def api_app_version():
        try:
            mv = db.get_setting('app.min_version')
        except Exception:
            mv = None
        return jsonify({'success': True, 'version': _release_version, 'min_version': mv,
                        'outdated': bool(_outdated_min_version())})

    @app.route('/api/settings/db_info', methods=['GET'])
    @login_required
    @permission_required('tab.settings')
    def api_db_info():
        size = None
        try:
            size = Path(cfg['db_path']).stat().st_size
        except Exception:
            pass
        return jsonify({
            'success': True,
            'db_path': cfg['db_path'],
            'db_size': size,
            'host': cfg.get('host', ''),
            'port': cfg.get('port', ''),
        })

    @app.route('/api/settings/db_path/save', methods=['POST'])
    @login_required
    @permission_required('tab.settings')
    def api_db_path_save():
        body = request.get_json() or {}
        new_path = str(body.get('db_path', '')).strip()
        copy_data = bool(body.get('copy_data', True))
        force_empty = bool(body.get('force_empty', False))
        if not new_path:
            return jsonify({'success': False, 'error': 'Путь не указан'}), 400
        p = Path(new_path)
        if not p.is_absolute():
            p = BASE_DIR / p
        if not p.parent.exists():
            return jsonify({
                'success': False,
                'error': f'Папка не существует: {p.parent}',
            }), 400

        old_path_str = str(cfg.get('db_path') or '')
        old_path = Path(old_path_str) if old_path_str else None
        if old_path is not None and not old_path.is_absolute():
            old_path = BASE_DIR / old_path

        # PATCH v1.0.27: если путь тот же — ничего не делаем
        same_path = False
        try:
            if old_path is not None and old_path.resolve() == p.resolve():
                same_path = True
        except Exception:
            pass

        copied = False
        if not same_path:
            # Есть ли данные в новой БД?
            new_has_users = 0
            if p.exists():
                try:
                    import sqlite3 as _sq1
                    with _sq1.connect(str(p), timeout=10.0) as _c1:
                        _t = _c1.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='users'").fetchone()
                        if _t:
                            _r = _c1.execute('SELECT COUNT(*) FROM users').fetchone()
                            new_has_users = int(_r[0]) if _r else 0
                except Exception as _e:
                    print(f'[db_path] проверка нового файла: {_e}')
            if new_has_users > 0 and not force_empty:
                return jsonify({
                    'success': False,
                    'error': (f'По пути уже существует БД с данными ({new_has_users} пользователей): {p}. '
                              f'Укажите другой путь или подтвердите перезапись.'),
                    'exists_with_data': True,
                    'users_count': new_has_users,
                }), 409

            # Копируем текущую БД в новое место (только если старый файл есть)
            if copy_data and not force_empty and old_path is not None and old_path.exists():
                try:
                    import sqlite3 as _sq2
                    _src = _sq2.connect(str(old_path), timeout=30.0)
                    _dst = _sq2.connect(str(p))
                    try:
                        with _dst:
                            _src.backup(_dst)
                    finally:
                        try: _src.close()
                        except Exception: pass
                        try: _dst.close()
                        except Exception: pass
                    copied = True
                    print(f'[db_path] скопировано: {old_path} -> {p}')
                except Exception as e:
                    return jsonify({'success': False, 'error': f'Не удалось скопировать БД: {e}'}), 500

        try:
            cfg_local = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
            cfg_local['db_path'] = str(p)
            CONFIG_PATH.write_text(
                json.dumps(cfg_local, ensure_ascii=False, indent=2),
                encoding='utf-8',
            )
        except Exception as e:
            return jsonify({'success': False, 'error': f'Ошибка записи: {e}'}), 500
        _audit(db, current_user(db), 'update', 'config', 'db_path',
               {'old': old_path_str, 'new': str(p), 'copied': copied})
        return jsonify({
            'success': True,
            'message': ('Данные скопированы. ' if copied else '') + 'Перезапустите сервер для применения.',
            'copied': copied,
            'new_path': str(p),
        })

    # Папка обновлений (патчи tracker_patch_*.json и полный архив): config.json → auto_update.share_path,
    # пусто — <папка общей БД>\release (self_update.resolve_share). Старый ключ net_update не используется.
    @app.route('/api/settings/net_update_path', methods=['GET'])
    @login_required
    @permission_required('tab.settings')
    def api_get_net_update_path():
        import self_update as _su
        try:
            cfg_local = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
        except Exception:
            cfg_local = {}
        au = cfg_local.get('auto_update') if isinstance(cfg_local.get('auto_update'), dict) else {}
        path = str(au.get('share_path') or '').strip()
        try:
            eff = _su.resolve_share(cfg_local)
        except Exception:
            eff = None
        return jsonify({'success': True, 'path': path, 'effective': str(eff) if eff else '', 'enabled': True})

    @app.route('/api/settings/net_update_path', methods=['POST'])
    @login_required
    @permission_required('tab.settings')
    def api_set_net_update_path():
        body = request.get_json() or {}
        new_path = str(body.get('path', '')).strip()
        try:
            try:
                cfg_local = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
            except Exception:
                cfg_local = {}
            au = cfg_local.get('auto_update')
            if not isinstance(au, dict):
                au = cfg_local['auto_update'] = {}
            if new_path:
                au['share_path'] = new_path
            else:
                au.pop('share_path', None)
            cfg_local.pop('net_update', None)
            CONFIG_PATH.write_text(json.dumps(cfg_local, ensure_ascii=False, indent=2), encoding='utf-8')
            _audit(db, current_user(db), 'update', 'config', 'update_folder', {'new_path': new_path})
            return jsonify({'success': True, 'message': 'Путь сохранён' if new_path else
                            'Путь сброшен: папка release рядом с общей БД', 'path': new_path})
        except Exception as e:
            return jsonify({'success': False, 'error': f'Ошибка записи config.json: {e}'}), 500

    @app.route('/api/settings/stats_ignore_future', methods=['GET'])
    @login_required
    @permission_required('tab.settings')
    def api_get_stats_ignore_future():
        try:
            v = db.get_setting('stats_ignore_future', '1')
        except Exception:
            v = '1'
        return jsonify({'success': True, 'value': (str(v) != '0')})

    @app.route('/api/settings/stats_ignore_future', methods=['POST'])
    @login_required
    @permission_required('tab.settings')
    def api_set_stats_ignore_future():
        body = request.get_json() or {}
        v = bool(body.get('value'))
        try:
            db.set_setting('stats_ignore_future', '1' if v else '0')
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500
        _audit(db, current_user(db), 'update', 'config', 'stats_ignore_future', {'value': v})
        return jsonify({'success': True, 'value': v})

    @app.route('/api/settings/excel_mask_names', methods=['GET'])
    @login_required
    @permission_required('tab.settings')
    def api_get_excel_mask_names():
        try:
            v = db.get_setting('excel_mask_names', '0')
        except Exception:
            v = '0'
        return jsonify({'success': True, 'value': (str(v) == '1')})

    @app.route('/api/settings/excel_mask_names', methods=['POST'])
    @login_required
    @permission_required('tab.settings')
    def api_set_excel_mask_names():
        body = request.get_json() or {}
        v = bool(body.get('value'))
        try:
            db.set_setting('excel_mask_names', '1' if v else '0')
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500
        _audit(db, current_user(db), 'update', 'config', 'excel_mask_names', {'value': v})
        return jsonify({'success': True, 'value': v})

    @app.route('/api/settings/audit', methods=['GET'])
    @login_required
    @permission_required('tab.settings')
    def api_audit():
        kind = request.args.get('kind', '').strip()
        try:
            limit = int(request.args.get('limit', 300))
        except (ValueError, TypeError):
            limit = 300
        limit = min(max(1, limit), 2000)
        sql = 'SELECT * FROM audit_log'
        params = []
        if kind:
            sql += ' WHERE kind=?'
            params.append(kind)
        sql += ' ORDER BY id DESC LIMIT ?'
        params.append(limit)
        rows = db.query(sql, tuple(params))
        return jsonify({'success': True, 'items': rows})

    @app.route('/api/settings/db_backup', methods=['POST'])
    @login_required
    @permission_required('tab.settings')
    def api_db_backup():
        import subprocess, sys as _sys
        _base = BASE_DIR
        try:
            _r = subprocess.run(
                [_sys.executable, str(_base / 'backup_db.py'), '--quiet'],
                cwd=str(_base), capture_output=True, text=True, timeout=60
            )
            _ok = (_r.returncode == 0)
        except Exception as _e:
            return jsonify({'success': False, 'error': f'backup failed: {_e}'}), 500
        _bdir = Path(cfg['db_path'])
        if not _bdir.is_absolute():
            _bdir = _base / _bdir
        _bdir = _bdir.parent / 'backups' / 'db'
        _last = None
        if _bdir.exists():
            _files = sorted(_bdir.glob('db_*.db'), key=lambda p: p.stat().st_mtime, reverse=True)
            if _files:
                _last = {'name': _files[0].name, 'size': _files[0].stat().st_size}
        _audit(db, current_user(db), 'create', 'db_backup', '', {'ok': _ok, 'last': _last})
        if not _ok:
            return jsonify({'success': False, 'error': 'backup failed'}), 500
        return jsonify({'success': True, 'last': _last})

    @app.route('/api/settings/db_backup/list', methods=['GET'])
    @login_required
    @permission_required('tab.settings')
    def api_db_backup_list():
        _base = BASE_DIR
        _p = Path(cfg['db_path'])
        if not _p.is_absolute():
            _p = _base / _p
        _bdir = _p.parent / 'backups' / 'db'
        _items = []
        if _bdir.exists():
            for _f in sorted(_bdir.glob('db_*.db'), key=lambda x: x.stat().st_mtime, reverse=True)[:20]:
                _items.append({'name': _f.name, 'size': _f.stat().st_size,
                               'mtime': datetime.fromtimestamp(_f.stat().st_mtime).strftime('%Y-%m-%d %H:%M:%S')})
        return jsonify({'success': True, 'items': _items})

    @app.route('/api/settings/db_backup/download', methods=['GET'])
    @login_required
    @permission_required('tab.settings')
    def api_db_backup_download():
        from flask import send_file
        _name = str(request.args.get('name', '')).strip()
        if not _name or '/' in _name or '\\' in _name or '..' in _name:
            return jsonify({'success': False, 'error': 'bad name'}), 400
        _p = Path(cfg['db_path'])
        if not _p.is_absolute():
            _p = BASE_DIR / _p
        _f = _p.parent / 'backups' / 'db' / _name
        if not _f.exists():
            return jsonify({'success': False, 'error': 'not found'}), 404
        return send_file(str(_f), as_attachment=True, download_name=_name, max_age=0)

    @app.route('/api/settings/plugins', methods=['GET'])
    @login_required
    @permission_required('tab.settings')
    def api_plugins_list():
        from plugins_loader import read_plugin_state
        plugins_dir = BASE_DIR / 'plugins'
        state = read_plugin_state(plugins_dir)
        if isinstance(state, dict) and state.get('_read_error'):
            state = {}
        loaded_map = {p['name']: p for p in (app.config.get('LOADED_PLUGINS', []) or [])}
        items = []
        if plugins_dir.exists():
            for f in sorted(plugins_dir.glob('*.py')):
                if f.name.startswith('_'):
                    continue
                name = f.stem
                info = loaded_map.get(name, {})
                st = state.get(name, {}) or {}
                enabled = st.get('enabled', True)
                items.append({
                    'name': name,
                    'file': f.name,
                    'version': info.get('version', '—'),
                    'description': info.get('description', ''),
                    'enabled': bool(enabled),
                    'loaded': name in loaded_map,
                    'updated_at': st.get('updated_at', ''),
                })
        return jsonify({
            'success': True,
            'plugins': items,
            'plugins_dir': str(plugins_dir),
        })

    @app.route('/api/settings/plugins/toggle', methods=['POST'])
    @login_required
    def api_plugins_toggle():
        u = current_user(db)
        if u['role'] not in ('admin', 'superadmin'):
            return jsonify({'success': False, 'error': 'forbidden'}), 403
        body = request.get_json() or {}
        name = str(body.get('name', '')).strip()
        enabled = bool(body.get('enabled', True))
        if not name:
            return jsonify({'success': False, 'error': 'Не указан плагин'}), 400
        from plugins_loader import set_plugin_enabled
        plugins_dir = BASE_DIR / 'plugins'
        set_plugin_enabled(plugins_dir, name, enabled)
        _audit(db, u, 'update', 'plugin', name, {'enabled': enabled})
        return jsonify({
            'success': True,
            'enabled': enabled,
            'message': 'Изменение применится после перезапуска сервера',
        })

    # ============================================================
    # PATCH v1.0.20 — NOTIFICATIONS
    # ============================================================
    @app.route('/api/notifications', methods=['GET'])
    @login_required
    def api_notifications_list():
        u = current_user(db)
        try:
            limit = int(request.args.get('limit', 50))
        except (ValueError, TypeError):
            limit = 50
        limit = min(max(1, limit), 200)
        # PATCH 1.0.25: по умолчанию отдаём только непрочитанные.
        # ?show=all — вернуть все (для «истории»).
        _show = (request.args.get('show') or 'unread').strip().lower()
        if _show == 'all':
            rows = db.query(
                'SELECT id, ts, from_user_id, from_username, kind, task_id, employee_id, message, status, read_at '
                'FROM notifications WHERE to_user_id=? ORDER BY id DESC LIMIT ?',
                (u['id'], limit),
            )
        else:
            rows = db.query(
                'SELECT id, ts, from_user_id, from_username, kind, task_id, employee_id, message, status, read_at '
                'FROM notifications WHERE to_user_id=? AND read_at="" ORDER BY id DESC LIMIT ?',
                (u['id'], limit),
            )
        unread = sum(1 for r in rows if not r.get('read_at'))
        return jsonify({'success': True, 'items': rows, 'unread': unread, 'show': _show})

    @app.route('/api/notifications/read', methods=['POST'])
    @login_required
    def api_notifications_read():
        u = current_user(db)
        body = request.get_json() or {}
        nid = body.get('id')
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        if nid:
            try:
                nid = int(nid)
            except (ValueError, TypeError):
                return jsonify({'success': False, 'error': 'bad id'}), 400
            db.exec(
                'UPDATE notifications SET read_at=? WHERE id=? AND to_user_id=?',
                (now, nid, u['id']),
            )
        else:
            db.exec(
                'UPDATE notifications SET read_at=? WHERE to_user_id=? AND read_at=""',
                (now, u['id']),
            )
        return jsonify({'success': True})

    @app.route('/api/notifications/action', methods=['POST'])
    @login_required
    def api_notifications_action():
        u = current_user(db)
        body = request.get_json() or {}
        try:
            nid = int(body.get('id'))
        except (ValueError, TypeError):
            return jsonify({'success': False, 'error': 'bad id'}), 400
        action = str(body.get('action') or '').strip()
        if action not in ('accept', 'reject'):
            return jsonify({'success': False, 'error': 'bad action'}), 400
        row = db.query_one('SELECT * FROM notifications WHERE id=? AND to_user_id=?', (nid, u['id']))
        if not row:
            return jsonify({'success': False, 'error': 'not found'}), 404
        # PATCH v1.0.16: confirm/reject только для task_done в статусе new
        if (row.get('kind') or 'task_done') != 'task_done' or (row.get('status') or 'new') != 'new':
            return jsonify({'success': False, 'error': 'action not allowed for this notification'}), 400
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        if action == 'accept':
            db.exec(
                'UPDATE notifications SET status="confirmed", read_at=? WHERE id=?',
                (now, nid),
            )
            return jsonify({'success': True})
        # reject: откатываем последнюю done-отметку сотрудника по этой задаче
        tid = row.get('task_id') or ''
        emp_id = row.get('employee_id') or ''
        if not tid or not emp_id:
            return jsonify({'success': False, 'error': 'no task/employee'}), 400
        _last = db.query_one(
            'SELECT id FROM work_logs WHERE task_id=? AND employee_id=? AND status="done" ORDER BY date DESC, id DESC LIMIT 1',
            (tid, emp_id),
        )
        if _last:
            db.exec('UPDATE work_logs SET status="in_progress" WHERE id=?', (_last['id'],))
            try:
                _try_reopen_if_stale_autoclose(db, tid, u)
            except Exception:
                pass
        db.exec(
            'UPDATE notifications SET status="rejected", read_at=? WHERE id=?',
            (now, nid),
        )
        return jsonify({'success': True, 'reverted_log': bool(_last)})

    # ============================================================
    # PLUGINS
    # ============================================================
    registry = HookRegistry()
    app.config['PLUGIN_REGISTRY'] = registry
    try:
        loaded_plugins = load_plugins(BASE_DIR / 'plugins', app, db, registry)
        app.config['LOADED_PLUGINS'] = loaded_plugins
    except Exception as e:
        print(f'[plugins] fatal: {e}')
        app.config['LOADED_PLUGINS'] = []
    try:
        registry.emit('on_startup', app=app, db=db)
    except Exception:
        pass

    import atexit
    def _emit_shutdown():
        try:
            registry.emit('on_shutdown', app=app, db=db)
        except Exception:
            pass
    atexit.register(_emit_shutdown)

    return app

