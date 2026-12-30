"""Супер-администратор имеет все права администратора; правило кармана ПВР одинаково везде."""
import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
from test_user_access import factory, impersonate, new_user, post  # noqa: F401  (pytest fixture)

PVR = ['ПВР', 'пвр', ' ПВР ', 'ПВР_2027', 'ПВР_розн', 'Применение ПВР 2026', 'pvr_2026', 'П В Р']
NOT_PVR = ['', None, 'Кредитование ММБ', 'Резервы под кредитные убытки 2026', 'ПВ', 'Превращение']
ADMIN_ONLY = re.compile(r"""role['"\]\)]*\s*(?:==|!=|===|!==)\s*['"]admin['"]|role\s*=\s*'admin'\s+AND""")


def test_no_admin_only_role_comparisons_left():
    hits = []
    for path in list(CORE.glob('*.py')) + list(CORE.glob('plugins/*.py')) + list(CORE.glob('static/**/*.js')) \
            + list(CORE.glob('templates/*.html')):
        if path.name in ('recover_admin.py', 'settings.js'):
            continue
        for no, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
            # Строка, которая сама разбирает и superadmin (подпись роли в login.html), — не проверка прав.
            if ADMIN_ONLY.search(line) and 'superadmin' not in line:
                hits.append('%s:%d' % (path.relative_to(CORE), no))
    assert hits == []


@pytest.mark.parametrize('pocket', PVR)
def test_svod_pvr_variants(pocket):
    from plugins import svod
    assert svod._is_pvr(pocket)


@pytest.mark.parametrize('pocket', NOT_PVR)
def test_svod_not_pvr(pocket):
    from plugins import svod
    assert not svod._is_pvr(pocket)


def _js_function(text, name):
    start = text.index('function ' + name + '(')
    end = text.index('\n}', start) + 2
    return text[start:end]


@pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')
@pytest.mark.parametrize('source,name', [('static/tracker/core.js', 'kpIsPvrPocket'),
                                         ('plugins/gantt.py', 'ggIsPvrPocket')])
def test_js_pvr_rule_matches_python(source, name):
    fn = _js_function((CORE / source).read_text(encoding='utf-8'), name)
    script = fn + '\nprocess.stdout.write(JSON.stringify(%s.map(%s)));' % (json.dumps(PVR + NOT_PVR), name)
    out = subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [True] * len(PVR) + [False] * len(NOT_PVR)


def _task_body(client):
    tasks = client.get('/api/tracker/state').json['tasks']
    t = next(x for x in tasks if x.get('task_kind') != 'other' and x.get('department_ids'))
    return {'name': 'Проверка супер-администратора', 'task_type': t['task_type'], 'task_kind': 'audit',
            'audit_type': 'АП', 'status': 'active', 'department_ids': t['department_ids'],
            'lead_department': t['lead_department'], 'pocket': '', 'start_date': t.get('start_date') or '',
            'deadline': t.get('deadline') or '', 'assignees': [], 'curator': ''}


def test_superadmin_creates_task_like_admin(factory):
    source = os.environ.get('TRACKER_TEST_SOURCE_DB')
    if not source or not Path(source).exists():
        pytest.skip('TRACKER_TEST_SOURCE_DB is not set')
    app, db, _ = factory(source=source)
    admin = db.query_one("SELECT id FROM users WHERE role IN ('admin','superadmin') AND is_active=1 ORDER BY id")['id']
    db.exec("UPDATE users SET role='superadmin' WHERE id=?", (admin,))
    client = impersonate(app, admin)
    me = client.get('/api/tracker/state').json
    response = post(client, '/api/tracker/task/save', **_task_body(client))
    assert response.status_code == 200 and response.json['success'], response.json
    row = db.query_one('SELECT name, audit_type FROM tasks WHERE id=?', (response.json['id'],))
    assert row == {'name': 'Проверка супер-администратора', 'audit_type': 'АП'}
    reader = impersonate(app, new_user(db, 'user'))
    denied = post(reader, '/api/tracker/task/save', **_task_body(reader))
    assert denied.status_code == 403
    assert me is not None
