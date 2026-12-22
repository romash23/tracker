"""Tab access: every visible tracker tab is driven by a checkbox of the access card.

Covers the new keys tab.vacations / tab.rating, the JS-built «Текущая загрузка» tab (plugin.gantt.use),
the «Сотрудники» menu, the explicit no-access panel and the server-side 403 of the rating API.
"""
import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import json
import re
import sys
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import app as backend
from auth import (ALL_PERMISSIONS, DEFAULT_USER_PERMISSIONS, GUEST_PERMISSIONS, PERMISSION_GROUPS,
                  default_permissions_for, effective_permissions, hash_kody)
from db import TrackerDB

TAB_KEYS = [k for grp in PERMISSION_GROUPS if grp['title'] == 'Вкладки' for k, _ in grp['items']]
RATING_GET = ['/api/plugins/rating/data', '/api/plugins/rating/export?parts=rating',
              '/api/plugins/rating/load/history']


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / 'test.db'
    db = TrackerDB(path)
    db.user_create('test_admin', hash_kody('test-only'), 'admin', 'Test admin', '')
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'db_path': str(path), 'secret_key': 'test-only-secret'}))
    monkeypatch.setattr(backend, 'CONFIG_PATH', config)
    monkeypatch.setattr(backend, 'TrackerDB', lambda _p: db)
    monkeypatch.setattr(backend, '_read_release_version', lambda: '')

    def plugins(_path, app, store, hooks):
        from plugins import rating as rating_plugin
        rating_plugin.register(app, store, hooks)
        return [{'name': 'rating'}]

    monkeypatch.setattr(backend, 'load_plugins', plugins)
    app = backend.create_app()
    app.config.update(TESTING=True)
    yield app, db
    db._reset_conn()


def as_user(app, uid):
    client = app.test_client()
    with client.session_transaction() as session:
        session['uid'] = uid
        session['csrf'] = 'test-csrf'
    return client


def make(db, role, tabs=None):
    uid = db.user_create('u_' + role + str(len(db.users_list())), hash_kody('x') if role != 'guest' else '',
                         role, 'Test ' + role, '')
    if tabs is not None:
        db.user_permissions_set(uid, {k: (k in tabs) for k in TAB_KEYS})
    return uid


def page(app, uid):
    html = as_user(app, uid).get('/').get_data(as_text=True)
    perms = json.loads(re.search(r'window\.REESTR_PERMS = (\{.*?\});', html).group(1))
    active = json.loads(re.search(r'window\.TRK_ACTIVE_TAB = ("[^"]*");', html).group(1))
    return html, perms, active


def test_access_card_lists_every_real_tab():
    assert TAB_KEYS == ['tab.tasks', 'plugin.gantt.use', 'tab.calendar', 'tab.heatmap', 'tab.vacations',
                        'tab.dicts', 'tab.stats', 'tab.summary', 'tab.rating', 'tab.updater', 'tab.settings']
    labels = dict(next(g for g in PERMISSION_GROUPS if g['title'] == 'Вкладки')['items'])
    assert labels['tab.rating'] == '🏆 Рейтинг и загрузка ТБ'
    assert labels['tab.vacations'] == '🌞 Сотрудники: отсутствия'


def test_new_keys_keep_previous_visibility_by_default():
    # раньше эти вкладки были видны всем без права — после обновления видимость не меняется
    for key in ('tab.rating', 'tab.vacations'):
        assert key in ALL_PERMISSIONS and key in DEFAULT_USER_PERMISSIONS and key in GUEST_PERMISSIONS
        for role in ('user', 'guest', 'admin', 'superadmin'):
            assert key in default_permissions_for(role)


def test_card_payload_contains_new_tabs(env):
    app, db = env
    client = as_user(app, 1)
    data = client.get('/api/settings/users').get_json()
    groups = json.dumps(data['permission_groups'], ensure_ascii=False)
    assert '"tab.rating"' in groups and '"tab.vacations"' in groups


@pytest.mark.parametrize('role', ['user', 'guest'])
def test_all_unchecked_hides_every_tab_and_blocks_rating_api(env, role):
    app, db = env
    uid = make(db, role, tabs=())
    html, perms, active = page(app, uid)
    assert active == 'noaccess' and 'id="panel-noaccess"' in html
    assert 'data-tab="rating"' not in html and 'id="panel-rating"' not in html
    assert 'id="employeesTabMenu"' not in html and 'data-target-tab="vacations"' not in html
    for tab in ('tasks', 'calendar', 'completed', 'stats'):
        assert 'data-tab="%s"' % tab not in html
    assert perms['plugin.gantt.use'] is False and perms['tab.rating'] is False and perms['tab.vacations'] is False
    client = as_user(app, uid)
    for url in RATING_GET:
        response = client.get(url)
        assert response.status_code == 403, url
        assert 'Рейтинг и загрузка ТБ' in response.get_json()['error']
    assert client.get('/api/plugins/rating/load/history/1').status_code == 403


@pytest.mark.parametrize('role', ['user', 'guest'])
def test_only_rating_tab(env, role):
    app, db = env
    uid = make(db, role, tabs=('tab.rating',))
    html, perms, active = page(app, uid)
    assert active == 'rating'
    assert re.search(r'class="tracker-tab active" data-tab="rating"', html)
    assert re.search(r'class="tracker-panel active" id="panel-rating"', html)
    assert 'id="panel-noaccess"' not in html and 'id="employeesTabMenu"' not in html
    assert as_user(app, uid).get('/api/plugins/rating/data').status_code == 200


@pytest.mark.parametrize('role', ['user', 'guest'])
def test_only_vacations_tab(env, role):
    app, db = env
    uid = make(db, role, tabs=('tab.vacations',))
    html, perms, active = page(app, uid)
    assert active == 'vacations'
    menu = re.search(r'id="employeesTabDropdown">(.*?)</div>', html, re.S).group(1)
    assert re.findall(r'data-target-tab="(\w+)"', menu) == ['vacations']
    assert 'data-tab="rating"' not in html and 'id="panel-noaccess"' not in html


def test_employees_menu_without_vacations(env):
    app, db = env
    uid = make(db, 'user', tabs=('tab.heatmap', 'tab.dicts'))
    html, perms, _ = page(app, uid)
    menu = re.search(r'id="employeesTabDropdown">(.*?)</div>', html, re.S).group(1)
    assert re.findall(r'data-target-tab="(\w+)"', menu) == ['heatmap', 'dicts']
    assert perms['tab.vacations'] is False


@pytest.mark.parametrize('role', ['user', 'guest'])
def test_defaults_without_stored_rows_keep_rating_and_vacations(env, role):
    app, db = env
    uid = make(db, role)
    html, perms, active = page(app, uid)
    assert 'data-tab="rating"' in html and 'data-target-tab="vacations"' in html
    assert as_user(app, uid).get('/api/plugins/rating/data').status_code == 200


@pytest.mark.parametrize('role', ['admin', 'superadmin'])
def test_admins_always_see_all_tabs(env, role):
    app, db = env
    uid = make(db, role, tabs=())
    html, perms, active = page(app, uid)
    assert all(perms[k] for k in TAB_KEYS)
    assert 'data-tab="rating"' in html and 'data-target-tab="vacations"' in html and active == 'tasks'
    assert as_user(app, uid).get('/api/plugins/rating/data').status_code == 200


def test_gantt_tab_js_checks_permission_directly():
    js = (CORE / 'static/tracker/tabs.js').read_text(encoding='utf-8')
    body = js[js.index('function buildGanttTab(){'):js.index("btn.setAttribute('data-tab-plugin', 'gantt');")]
    assert "perms['plugin.gantt.use'] === false) return;" in body
