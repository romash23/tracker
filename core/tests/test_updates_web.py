# -*- coding: utf-8 -*-
"""Обновления в окне трекера (core/updates_web.py): проверка папки, установка патча кнопкой
(гость тоже — своя копия), отказ при изменённом файле, откат только с правом, полный архив
по флагу, блок правок у устаревшей копии с текстом «Чтобы внести изменения, обновите Трекер…»,
START.bat без автоустановки и с перезапуском по коду 75. Временные копии и SQLite."""
import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import json
import sys
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import app as backend  # noqa: E402
import patches as pt  # noqa: E402
import self_update as su  # noqa: E402
from auth import ALL_PERMISSIONS, hash_kody  # noqa: E402
from db import TrackerDB  # noqa: E402

V0 = {'core/mod.py': ''.join('line %d\n' % i for i in range(60)).encode(),
      'core/static/x.js': 'var a = 1;\r\n'.encode()}
V1 = {'core/mod.py': V0['core/mod.py'].replace(b'line 30\n', b'line 30 v1\n'),
      'core/static/x.js': 'var a = 2;\r\n'.encode(),
      'core/new.py': 'N = "новый"\n'.encode('utf-8')}
OUTDATED = 'Чтобы внести изменения, обновите Трекер до актуальной версии'


def make_copy(root, files, version):
    for rel, b in files.items():
        p = root.joinpath(*rel.split('/'))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b)
    rel = {'version': version, 'files': sorted(list(files) + [pt.RELEASE_REL]),
           'sha256': {k: pt.sha256(v) for k, v in files.items()}}
    (root / 'core' / 'release.json').write_text(json.dumps(rel), encoding='utf-8')


@pytest.fixture
def env(tmp_path, monkeypatch):
    root, share = tmp_path / 'copy', tmp_path / 'share'
    root.mkdir(); share.mkdir()
    make_copy(root, V0, '2.0.0')
    p = pt.build_patch('2.0.0', '2.0.1', V0, V1, notes=['Плашка обновлений'])
    (share / pt.patch_name(p)).write_text(pt.dump_patch(p), encoding='utf-8')
    path = tmp_path / 'test.db'
    db = TrackerDB(path)
    db.user_create('adm', hash_kody('x'), 'admin', 'Admin', '')
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'db_path': str(path), 'secret_key': 'test-only-secret'}))
    monkeypatch.setattr(backend, 'CONFIG_PATH', config)
    monkeypatch.setattr(backend, 'TrackerDB', lambda _p: db)
    monkeypatch.setattr(backend, '_read_release_version', lambda: '2.0.0')
    monkeypatch.setattr(backend, 'load_plugins', lambda *a: [])
    app = backend.create_app()
    app.config.update(TESTING=True, UPDATE_ROOT=str(root), UPDATE_FOLDER=str(share), UPDATE_RESTART_CODE='75')
    yield app, db, root, share
    db._reset_conn()


def client(app, db, role):
    uid = db.user_create('u_' + role + str(len(db.users_list())), hash_kody('x') if role != 'guest' else '',
                         role, role, '')
    if role == 'admin':
        db.user_permissions_set(uid, {k: True for k in ALL_PERMISSIONS})
    c = app.test_client()
    with c.session_transaction() as s:
        s['uid'] = uid
        s['csrf'] = 'upd-csrf'
    return c


H = {'X-CSRF-Token': 'upd-csrf'}


def test_check_shows_patch_with_notes(env):
    app, db, root, share = env
    d = client(app, db, 'user').get('/api/app/updates?fresh=1').get_json()
    assert d['success'] and d['version'] == '2.0.0' and d['latest'] == '2.0.1' and d['fits'] is True
    assert d['chain'][0]['notes'] == ['Плашка обновлений'] and d['can_rollback'] is False
    assert d['stable'] is True and d['outdated'] is False and d['can_restart'] is True
    assert client(app, db, 'admin').get('/api/app/updates').get_json()['can_rollback'] is True


def test_guest_installs_patch_and_restart_requested(env):
    app, db, root, share = env
    r = client(app, db, 'guest').post('/api/app/updates/install', json={'to': '2.0.1'}, headers=H)
    d = r.get_json()
    assert r.status_code == 200 and d['to'] == '2.0.1' and d['restart'] is True, d
    assert (root / 'core' / 'mod.py').read_bytes() == V1['core/mod.py']
    assert (root / 'core' / 'new.py').read_bytes() == V1['core/new.py']
    assert pt.installed_version(root) == '2.0.1' and app.config['UPDATE_RESTARTS'] == 1
    again = client(app, db, 'user').post('/api/app/updates/install', json={}, headers=H)
    assert again.status_code == 409 and again.get_json()['code'] == 'no_update'


def test_install_refuses_changed_file_and_keeps_copy(env):
    app, db, root, share = env
    (root / 'core' / 'mod.py').write_bytes(b'local edit\n')
    c = client(app, db, 'user')
    d = c.get('/api/app/updates?fresh=1').get_json()
    assert d['fits'] is False and any('core/mod.py' in x for x in d['problems'])
    r = c.post('/api/app/updates/install', json={'to': '2.0.1'}, headers=H)
    assert r.status_code == 409 and r.get_json()['code'] == 'not_fits'
    assert (root / 'core' / 'mod.py').read_bytes() == b'local edit\n' and pt.installed_version(root) == '2.0.0'
    assert not (root / 'core' / 'new.py').exists() and not app.config.get('UPDATE_RESTARTS')


def test_stale_target_refused(env):
    app, db, root, share = env
    r = client(app, db, 'user').post('/api/app/updates/install', json={'to': '2.0.5'}, headers=H)
    assert r.status_code == 409 and r.get_json()['code'] == 'changed'
    assert pt.installed_version(root) == '2.0.0'


def test_rollback_needs_permission_and_lowers_min_version(env):
    app, db, root, share = env
    client(app, db, 'user').post('/api/app/updates/install', json={'to': '2.0.1'}, headers=H)
    db.set_setting('app.min_version', '2.0.1')
    r = client(app, db, 'user').post('/api/app/updates/rollback', json={'mode': 'last'}, headers=H)
    assert r.status_code == 403
    g = client(app, db, 'guest').post('/api/app/updates/rollback', json={'mode': 'last'}, headers=H)
    assert g.status_code == 403
    a = client(app, db, 'admin')
    r = a.post('/api/app/updates/rollback', json={'mode': 'last'}, headers=H)
    d = r.get_json()
    assert r.status_code == 200 and d['from'] == '2.0.1' and d['to'] == '2.0.0', d
    assert (root / 'core' / 'mod.py').read_bytes() == V0['core/mod.py'] and not (root / 'core' / 'new.py').exists()
    assert db.get_setting('app.min_version') == '2.0.0'
    assert a.post('/api/app/updates/rollback', json={'mode': 'stable'}, headers=H).status_code == 409


def test_outdated_copy_blocked_with_message_but_can_update(env):
    app, db, root, share = env
    db.set_setting('app.min_version', '2.0.1')
    c = client(app, db, 'user')
    r = c.post('/api/tracker/responsibles', json={'action': 'add', 'name': 'X'}, headers=H)
    j = r.get_json()
    assert r.status_code == 409 and j['code'] == 'outdated_client' and OUTDATED in j['error'], j
    html = c.get('/').get_data(as_text=True)
    assert 'id="trkOutdated"' in html and OUTDATED in html and 'id="trkOutdatedBtn"' in html
    assert 'START.bat заново' not in html
    d = c.get('/api/app/updates?fresh=1').get_json()
    assert d['outdated'] is True and d['min_version'] == '2.0.1'
    r = c.post('/api/app/updates/install', json={'to': '2.0.1'}, headers=H)
    assert r.status_code == 200 and pt.installed_version(root) == '2.0.1'


def test_full_archive_by_flag(env):
    app, db, root, share = env
    (share / 'release.json').write_text(json.dumps({'version': '2.1.0', 'zip': 'tracker_2.1.0.zip', 'size': 10,
                                                    'sha256': 'a' * 64, 'notes': 'Новый релиз'}), encoding='utf-8')
    c = client(app, db, 'guest')
    d = c.get('/api/app/updates?fresh=1').get_json()
    assert d['full'] and d['full']['version'] == '2.1.0' and d['latest'] == '2.0.1'
    r = c.post('/api/app/updates/full', json={}, headers=H)
    assert r.status_code == 200 and r.get_json()['to'] == '2.1.0'
    assert (root / '_update' / 'install_full.flag').read_text(encoding='utf-8') == '2.1.0'
    assert app.config['UPDATE_RESTARTS'] == 1


def test_no_folder_reports_error(env):
    app, db, root, share = env
    app.config['UPDATE_FOLDER'] = ''
    (root / 'core' / 'config.json').write_text('{"db_path": "x.db"}', encoding='utf-8')
    d = client(app, db, 'user').get('/api/app/updates?fresh=1').get_json()
    assert d['chain'] == [] and d['errors'] and 'Папка обновлений не задана' in d['errors'][0]


def test_self_update_no_autoinstall(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(su, 'run', lambda: called.append(1))
    monkeypatch.setattr(su, 'FULL_FLAG', tmp_path / 'install_full.flag')
    assert su.main([]) == 0 and called == []
    assert su.main(['--flag']) == 0 and called == []
    (tmp_path / 'install_full.flag').write_text('2.1.0')
    assert su.main(['--flag']) == 0 and called == [1] and not (tmp_path / 'install_full.flag').exists()
    assert su.main(['--full']) == 0 and called == [1, 1]


def test_start_bat_restart_loop_without_autoupdate():
    bat = (CORE.parent / 'START.bat').read_bytes()
    assert bat.count(b'\r\n') == bat.count(b'\n')
    s = bat.decode('utf-8')
    assert 'set "TRACKER_RESTART_CODE=75"' in s and ':run' in s and 'goto run' in s
    assert '"%ERRORLEVEL%"=="75"' in s
    assert 'self_update.py" --flag' in s
    assert '\\self_update.py"\r\n' not in s


def test_old_updater_removed():
    for rel in ('plugins/updater.py', 'patcher.py', 'patch_runs', 'client_version.json', '.patches_applied.json'):
        assert not (CORE / rel).exists(), rel
    html = (CORE / 'templates' / 'tracker.html').read_text(encoding='utf-8')
    assert "'updater'" not in html and "'updates'] %}" in html
    assert '/plugins/updater/' not in (CORE / 'static' / 'tracker' / 'ui.js').read_text(encoding='utf-8')
    assert 'tab.updater' not in ALL_PERMISSIONS
