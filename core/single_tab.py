"""Одно окно браузера при запуске трекера (core/SPEC.md, «Одно окно браузера»).

Вкладка трекера, открытая на этом же компьютере, раз в несколько секунд шлёт GET /api/app/tab-ping
(static/tab_ping.js, цикл в Web Worker). По этим пингам:
- run.py после старта сервера ждёт пинг WAIT_AFTER_LISTEN секунд и открывает браузер, только если пинга не было
  (вкладка, оставшаяся от прошлого запуска, переподключается к новому серверу);
- повторный запуск, когда сервер уже работает, второй сервер не поднимает: probe() узнаёт трекер на порту,
  а /api/app/tab-alive говорит, открыта ли вкладка.
Пинги с других компьютеров (сетевые пользователи) не учитываются и скрипт им не подключается.
"""
import json
import socket
import threading
import time
import urllib.error
import urllib.request

PING_PATH = '/api/app/tab-ping'
ALIVE_PATH = '/api/app/tab-alive'
PING_OK_MS = 3000        # интервал пинга, пока сервер отвечает
PING_FAIL_MS = 700       # интервал повтора, пока сервер недоступен (перезапуск)
ALIVE_WINDOW = 10.0      # вкладка «открыта», если пинговала не позже N секунд назад
WAIT_AFTER_LISTEN = 2.5  # сколько ждать пинг после того, как сервер начал принимать соединения


def is_loopback(addr):
    a = (addr or '').strip().lower()
    if a.startswith('::ffff:'):
        a = a[7:]
    return a == '::1' or a == 'localhost' or a.startswith('127.')


def local_host(host):
    return '127.0.0.1' if host in (None, '', '0.0.0.0', '::') else host


def register(app):
    """Маршруты пинга. Без входа в систему и без обращений к БД. Возвращает состояние {'seen': monotonic}."""
    from flask import jsonify, request
    state = {'seen': 0.0}
    app.config['TAB_PING_STATE'] = state

    @app.route(PING_PATH, methods=['GET'])
    def api_app_tab_ping():
        if is_loopback(request.remote_addr):
            state['seen'] = time.monotonic()
        return jsonify({'success': True, 'app': 'tracker'})

    @app.route(ALIVE_PATH, methods=['GET'])
    def api_app_tab_alive():
        seen = state['seen']
        alive = bool(seen) and time.monotonic() - seen <= ALIVE_WINDOW
        return jsonify({'success': True, 'app': 'tracker', 'alive': alive})

    return state


def script_tag(remote_addr, version=''):
    """Тег для HTML-страниц: только вкладкам этого компьютера."""
    if not is_loopback(remote_addr):
        return ''
    return '<script src="/static/tab_ping.js?v=%s" defer></script>' % version


def _get_json(url, timeout):
    # Без системного прокси: на рабочих ПК он может перехватывать и 127.0.0.1.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as r:
            body = r.read()
    except urllib.error.HTTPError as e:      # 401 auth_required у старой версии — тоже ответ трекера
        body = e.read()
    except Exception:
        return None
    try:
        data = json.loads(body.decode('utf-8'))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def probe(host, port, timeout=1.5):
    """Кто занимает порт: ('free', None) | ('tracker', alive) | ('tracker_old', None) | ('other', None)."""
    h = local_host(host)
    try:
        socket.create_connection((h, port), timeout=timeout).close()
    except OSError:
        return 'free', None
    base = 'http://%s:%s' % (h, port)
    data = _get_json(base + ALIVE_PATH, timeout)
    if data and data.get('app') == 'tracker':
        return 'tracker', bool(data.get('alive'))
    data = _get_json(base + '/api/app/version', timeout)   # трекер без tab-alive (старая версия)
    if data is not None and 'success' in data:
        return 'tracker_old', None
    return 'other', None


def open_unless_tab(state, host, port, url, opener, wait=WAIT_AFTER_LISTEN, listen_timeout=120.0, log=print):
    """В фоне: дождаться, пока сервер начнёт принимать соединения, затем wait секунд ждать пинг вкладки.
    Пинг пришёл — вкладка уже открыта, браузер не открывается. Возвращает поток (для тестов)."""
    def run():
        h = local_host(host)
        deadline = time.monotonic() + listen_timeout
        while True:
            try:
                socket.create_connection((h, port), timeout=0.5).close()
                break
            except OSError:
                if time.monotonic() > deadline:
                    return
                time.sleep(0.1)
        t0 = time.monotonic()
        while time.monotonic() - t0 < wait:
            if state.get('seen'):
                log('  Вкладка трекера уже открыта в браузере, новое окно не открываю')
                return
            time.sleep(0.05)
        opener(url)

    th = threading.Thread(target=run, name='open-browser', daemon=True)
    th.start()
    return th
