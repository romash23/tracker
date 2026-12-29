"""Одно окно браузера при запуске (core/SPEC.md, «Одно окно браузера»): пинг вкладок этого компьютера,
ожидание пинга после старта и распознавание уже запущенного трекера на порту."""
import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import http.server
import json
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import app as backend
import single_tab
from auth import hash_kody
from db import TrackerDB

NET = {'REMOTE_ADDR': '10.20.30.40'}


@pytest.fixture
def app(tmp_path, monkeypatch):
    path = tmp_path / 'test.db'
    db = TrackerDB(path)
    db.user_create('test_admin', hash_kody('test-only'), 'admin', 'Test admin', '')
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'db_path': str(path), 'secret_key': 'test-only-secret'}))
    monkeypatch.setattr(backend, 'CONFIG_PATH', config)
    monkeypatch.setattr(backend, 'TrackerDB', lambda _p: db)
    monkeypatch.setattr(backend, '_read_release_version', lambda: '')
    monkeypatch.setattr(backend, 'load_plugins', lambda *_a: [])
    a = backend.create_app()
    a.config.update(TESTING=True)
    yield a
    db._reset_conn()


def _alive(client):
    return client.get(single_tab.ALIVE_PATH).get_json()['alive']


@pytest.mark.parametrize('addr,ok', [('127.0.0.1', True), ('127.0.1.1', True), ('::1', True),
                                     ('::ffff:127.0.0.1', True), ('10.20.30.40', False), ('', False),
                                     (None, False), ('192.168.1.5', False)])
def test_is_loopback(addr, ok):
    assert single_tab.is_loopback(addr) is ok


def test_local_ping_marks_tab_alive_without_login(app):
    c = app.test_client()
    assert _alive(c) is False
    r = c.get(single_tab.PING_PATH)
    assert r.status_code == 200 and r.get_json()['app'] == 'tracker'
    assert 'no-store' in r.headers['Cache-Control']
    assert _alive(c) is True
    assert app.config['TAB_PING_STATE']['seen'] > 0


def test_network_ping_is_ignored(app):
    c = app.test_client()
    assert c.get(single_tab.PING_PATH, environ_base=NET).status_code == 200
    assert _alive(c) is False


def test_alive_expires(app, monkeypatch):
    c = app.test_client()
    c.get(single_tab.PING_PATH)
    now = time.monotonic()
    monkeypatch.setattr(single_tab.time, 'monotonic', lambda: now + single_tab.ALIVE_WINDOW + 1)
    assert _alive(c) is False


def test_script_only_for_local_pages(app):
    c = app.test_client()
    local = c.get('/login').get_data(as_text=True)
    net = c.get('/login', environ_base=NET).get_data(as_text=True)
    assert local.count('/static/tab_ping.js?v=') == 1
    assert local.index('/static/tab_ping.js') < local.index('</head>')
    assert 'tab_ping.js' not in net
    assert c.get('/static/tab_ping.js').status_code == 200
    assert c.get('/static/tab_ping_worker.js').status_code == 200


def _free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _serve_flask(app):
    from werkzeug.serving import make_server
    srv = make_server('127.0.0.1', 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_probe_free_tracker_other(app):
    assert single_tab.probe('0.0.0.0', _free_port()) == ('free', None)
    srv = _serve_flask(app)
    try:
        assert single_tab.probe('0.0.0.0', srv.server_port) == ('tracker', False)
        app.test_client().get(single_tab.PING_PATH)
        assert single_tab.probe('0.0.0.0', srv.server_port) == ('tracker', True)
    finally:
        srv.shutdown()

    class Html(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            self.wfile.write(b'<html>other</html>')

        def log_message(self, *_a):
            pass

    other = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Html)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        assert single_tab.probe('0.0.0.0', other.server_address[1]) == ('other', None)
    finally:
        other.shutdown()


def test_probe_old_tracker_without_tab_alive(app):
    """Старая версия без /api/app/tab-alive: распознаётся по /api/app/version (401 JSON без входа)."""
    srv = _serve_flask(app)
    real = single_tab._get_json
    try:
        single_tab._get_json = lambda url, t: None if url.endswith(single_tab.ALIVE_PATH) else real(url, t)
        assert single_tab.probe('127.0.0.1', srv.server_port) == ('tracker_old', None)
    finally:
        single_tab._get_json = real
        srv.shutdown()


def _listener():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    s.listen(5)
    return s


@pytest.mark.parametrize('seen,opened', [(0.0, True), (1.0, False)])
def test_open_unless_tab(seen, opened):
    s = _listener()
    calls, logs = [], []
    try:
        th = single_tab.open_unless_tab({'seen': seen}, '0.0.0.0', s.getsockname()[1], 'http://x/',
                                        calls.append, wait=0.3, listen_timeout=2, log=logs.append)
        th.join(3)
    finally:
        s.close()
    assert calls == (['http://x/'] if opened else [])
    assert bool(logs) is (not opened)


def test_ping_during_wait_cancels_open():
    s = _listener()
    state, calls = {'seen': 0.0}, []
    try:
        th = single_tab.open_unless_tab(state, '127.0.0.1', s.getsockname()[1], 'http://x/',
                                        calls.append, wait=1.0, listen_timeout=2, log=lambda *_: None)
        time.sleep(0.3)
        state['seen'] = time.monotonic()
        th.join(3)
    finally:
        s.close()
    assert calls == []


def test_open_waits_for_listen():
    """Браузер не открывается, пока сервер не начал принимать соединения (create_app может идти долго)."""
    port = _free_port()
    calls = []
    th = single_tab.open_unless_tab({'seen': 0.0}, '127.0.0.1', port, 'http://x/', calls.append,
                                    wait=0.1, listen_timeout=0.6, log=lambda *_: None)
    th.join(2)
    assert calls == []


# --- Окно браузера на передний план, focus и build в ответе пинга ---

def test_ping_keeps_title_and_returns_build(app):
    c = app.test_client()
    d = c.get(single_tab.PING_PATH + '?t=' + 'Трекер задач').get_json()
    st = app.config['TAB_PING_STATE']
    assert st['title'] == 'Трекер задач'
    assert d['build'] == st['build'] and len(d['build']) == 12
    assert d['focus'] is False
    assert c.get(single_tab.ALIVE_PATH).get_json()['title'] == 'Трекер задач'


def test_network_ping_does_not_set_title(app):
    c = app.test_client()
    c.get(single_tab.PING_PATH + '?t=Чужая', environ_base=NET)
    assert app.config['TAB_PING_STATE']['title'] == ''


def test_focus_request_only_from_this_computer(app):
    c = app.test_client()
    c.get(single_tab.ALIVE_PATH + '?focus=1', environ_base=NET)
    assert c.get(single_tab.PING_PATH).get_json()['focus'] is False
    c.get(single_tab.ALIVE_PATH + '?focus=1')
    assert c.get(single_tab.PING_PATH).get_json()['focus'] is True


def test_focus_expires(app, monkeypatch):
    c = app.test_client()
    single_tab.request_focus(app.config['TAB_PING_STATE'])
    real = time.monotonic
    monkeypatch.setattr(single_tab.time, 'monotonic', lambda: real() + single_tab.FOCUS_WINDOW + 1)
    assert c.get(single_tab.PING_PATH).get_json()['focus'] is False


def test_script_tag_carries_build(app):
    html = app.test_client().get('/login').get_data(as_text=True)
    b = app.config['TAB_PING_STATE']['build']
    assert ('src="/static/tab_ping.js?v=%s" data-build="%s"' % (b, b)) in html


def test_build_changes_with_ui_files(tmp_path):
    (tmp_path / 'static').mkdir()
    f = tmp_path / 'static' / 'a.js'
    f.write_text('1')
    b1 = single_tab.compute_build(tmp_path)
    assert single_tab.compute_build(tmp_path) == b1
    (tmp_path / 'db.sqlite').write_text('x')          # вне static/templates/plugins — не влияет
    assert single_tab.compute_build(tmp_path) == b1
    os.utime(f, ns=(f.stat().st_atime_ns, f.stat().st_mtime_ns + 10 ** 9))
    assert single_tab.compute_build(tmp_path) == b1   # тот же файл с новым mtime (копия, checkout) — не обновление
    f.write_text('2')
    assert single_tab.compute_build(tmp_path) != b1   # git pull поменял содержимое


WINS = [(1, 'Проводник', 'explorer.exe'), (2, 'Почта - Google Chrome', 'chrome.exe'),
        (3, 'Трекер задач и ещё 2 страницы - Личный: Microsoft Edge', 'msedge.exe'),
        (4, 'Трекер задач - Visual Studio Code', 'Code.exe')]


@pytest.mark.parametrize('wins,title,exp', [
    (WINS, 'Трекер задач', (3, True)),
    (WINS, 'Карта проверок', (2, False)),        # вкладка не активна — верхнее окно браузера
    (WINS, '', (2, False)),
    (WINS[:1] + WINS[3:], 'Трекер задач', (None, False)),   # VS Code с похожим заголовком — не браузер
])
def test_pick_window(wins, title, exp):
    assert single_tab.pick_window(wins, title) == exp


class FakeWin:
    def __init__(self, wins, ok=True):
        self.wins, self.ok, self.calls = wins, ok, []

    def windows(self):
        return self.wins

    def foreground(self, h):
        self.calls.append(('fg', h))
        return self.ok

    def flash(self, h):
        self.calls.append(('flash', h))


@pytest.mark.parametrize('wins,ok,title,res,calls', [
    (WINS, True, 'Трекер задач', 'tab', [('fg', 3)]),
    (WINS, True, 'Другое', 'browser', [('fg', 2)]),
    (WINS, False, 'Трекер задач', 'denied', [('fg', 3), ('flash', 3)]),
    (WINS[:1], True, 'Трекер задач', 'none', []),
])
def test_raise_browser(wins, ok, title, res, calls):
    api = FakeWin(wins, ok)
    assert single_tab.raise_browser(title, api) == res
    assert api.calls == calls


def test_raise_browser_never_raises():
    class Broken:
        def windows(self):
            raise OSError('access denied')
    assert single_tab.raise_browser('x', Broken()) == 'unsupported'


@pytest.mark.skipif(os.name == 'nt', reason='проверка не-Windows ветки')
def test_raise_browser_unsupported_off_windows():
    assert single_tab.raise_browser('Трекер задач') == 'unsupported'


def test_bring_forward_sets_focus_and_logs():
    state, logs = {'seen': 1.0, 'title': 'Трекер задач', 'focus_until': 0.0}, []
    res = single_tab.bring_forward(state, logs.append, FakeWin(WINS))
    assert res == 'tab' and state['focus_until'] > time.monotonic()
    assert logs and 'уже открыта' in logs[0]


def test_open_unless_tab_calls_on_seen():
    s = _listener()
    calls, seen = [], []
    try:
        th = single_tab.open_unless_tab({'seen': 1.0}, '127.0.0.1', s.getsockname()[1], 'http://x/', calls.append,
                                        wait=0.3, listen_timeout=2, log=lambda *_: None,
                                        on_seen=lambda: seen.append(1))
        th.join(3)
    finally:
        s.close()
    assert calls == [] and seen == [1]


def test_focus_running(app):
    srv = _serve_flask(app)
    port = srv.server_port
    try:
        app.test_client().get(single_tab.PING_PATH + '?t=Трекер задач')
        assert single_tab.focus_running('127.0.0.1', port) == 'Трекер задач'
        assert app.config['TAB_PING_STATE']['focus_until'] > time.monotonic()
    finally:
        srv.shutdown()
