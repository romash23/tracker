"""Одно окно браузера при запуске трекера (core/SPEC.md, «Одно окно браузера»).

Вкладка трекера, открытая на этом же компьютере, раз в несколько секунд шлёт GET /api/app/tab-ping
(static/tab_ping.js, цикл в Web Worker). По этим пингам:
- run.py после старта сервера ждёт пинг WAIT_AFTER_LISTEN секунд и открывает браузер, только если пинга не было
  (вкладка, оставшаяся от прошлого запуска, переподключается к новому серверу);
- повторный запуск, когда сервер уже работает, второй сервер не поднимает: probe() узнаёт трекер на порту,
  а /api/app/tab-alive говорит, открыта ли вкладка.
Пинги с других компьютеров (сетевые пользователи) не учитываются и скрипт им не подключается.

Если вкладка уже открыта, окно браузера поднимается на передний план (raise_browser, только Windows), а сама
вкладка получает в ответе пинга focus=true и, если она не активна, ставит в заголовок 🔔. Ответ пинга несёт
build — отпечаток файлов интерфейса; вкладка со старым build показывает плашку «Трекер обновлён».
"""
import hashlib
import json
import os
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
FOCUS_WINDOW = 8.0       # сколько секунд ответы пинга несут focus=true после запроса «показать вкладку»
BUILD_DIRS = ('static', 'templates', 'plugins')   # файлы интерфейса: их смена = вкладке нужна перезагрузка
BUILD_SKIP_EXT = ('.pyc', '.log', '.tmp', '.bak', '.db', '.db-journal', '.db-wal', '.db-shm')
BROWSER_EXE = frozenset(('chrome.exe', 'msedge.exe', 'firefox.exe', 'browser.exe', 'opera.exe', 'brave.exe',
                         'vivaldi.exe', 'chromium.exe', 'yandex.exe'))


def is_loopback(addr):
    a = (addr or '').strip().lower()
    if a.startswith('::ffff:'):
        a = a[7:]
    return a == '::1' or a == 'localhost' or a.startswith('127.')


def local_host(host):
    return '127.0.0.1' if host in (None, '', '0.0.0.0', '::') else host


def compute_build(root):
    """Отпечаток файлов интерфейса (путь + содержимое) в static/templates/plugins. git pull или установка
    обновления меняют содержимое, и build меняется. mtime не учитывается: перезапуск без изменений, копирование
    папки или git checkout тех же файлов не должны показывать вкладке плашку «Трекер обновлён»."""
    h = hashlib.sha256()
    root = str(root)
    for sub in BUILD_DIRS:
        for dp, dns, fns in os.walk(os.path.join(root, sub)):
            dns[:] = sorted(d for d in dns if d != '__pycache__' and not d.startswith('.'))
            for fn in sorted(fns):
                # .plugins_state.json и прочие скрытые файлы пишет сам сервер при старте — не код интерфейса
                if fn.startswith('.') or fn.endswith(BUILD_SKIP_EXT):
                    continue
                p = os.path.join(dp, fn)
                try:
                    with open(p, 'rb') as f:
                        data = f.read()
                except OSError:
                    continue
                rel = os.path.relpath(p, root).replace('\\', '/')
                h.update(('%s|%d\n' % (rel, len(data))).encode('utf-8'))
                h.update(data)
    return h.hexdigest()[:12]


def request_focus(state):
    """Следующие FOCUS_WINDOW секунд ответы пинга говорят вкладке «тебя ищут» (🔔 в заголовке, если не активна)."""
    state['focus_until'] = time.monotonic() + FOCUS_WINDOW


def register(app):
    """Маршруты пинга. Без входа в систему и без обращений к БД.
    Возвращает состояние {'seen': monotonic, 'title': заголовок вкладки, 'focus_until', 'build'}."""
    from flask import jsonify, request
    state = {'seen': 0.0, 'title': '', 'focus_until': 0.0, 'build': ''}
    try:
        state['build'] = compute_build(app.root_path)
    except Exception:
        pass
    app.config['TAB_PING_STATE'] = state

    @app.route(PING_PATH, methods=['GET'])
    def api_app_tab_ping():
        now = time.monotonic()
        if is_loopback(request.remote_addr):
            title = (request.args.get('t') or '').strip()[:200]
            if title:
                state['title'] = title
            state['seen'] = now
        return jsonify({'success': True, 'app': 'tracker', 'build': state['build'],
                        'focus': now < state['focus_until']})

    @app.route(ALIVE_PATH, methods=['GET'])
    def api_app_tab_alive():
        # ?focus=1 с этого компьютера (повторный запуск run.py) — попросить вкладку показаться.
        if request.args.get('focus') == '1' and is_loopback(request.remote_addr):
            request_focus(state)
        seen = state['seen']
        alive = bool(seen) and time.monotonic() - seen <= ALIVE_WINDOW
        return jsonify({'success': True, 'app': 'tracker', 'alive': alive, 'title': state['title']})

    return state


def script_tag(remote_addr, version='', build=''):
    """Тег для HTML-страниц: только вкладкам этого компьютера. data-build — с чем сравнивать build из пинга."""
    if not is_loopback(remote_addr):
        return ''
    return ('<script src="/static/tab_ping.js?v=%s" data-build="%s" defer></script>'
            % (build or version, build))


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


def open_unless_tab(state, host, port, url, opener, wait=WAIT_AFTER_LISTEN, listen_timeout=120.0, log=print,
                    on_seen=None):
    """В фоне: дождаться, пока сервер начнёт принимать соединения, затем wait секунд ждать пинг вкладки.
    Пинг пришёл — вкладка уже открыта, браузер не открывается, вызывается on_seen (поднять окно).
    Возвращает поток (для тестов)."""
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
                if on_seen is not None:
                    on_seen()
                else:
                    log('  Вкладка трекера уже открыта в браузере, новое окно не открываю')
                return
            time.sleep(0.05)
        opener(url)

    th = threading.Thread(target=run, name='open-browser', daemon=True)
    th.start()
    return th


def focus_running(host, port, timeout=1.5):
    """Повторный запуск: попросить вкладку уже работающего трекера показаться. Возвращает её заголовок."""
    data = _get_json('http://%s:%s%s?focus=1' % (local_host(host), port, ALIVE_PATH), timeout) or {}
    return data.get('title') or ''


# --- Поднять окно браузера с вкладкой трекера (Windows) ---------------------------------------------

def pick_window(windows, title):
    """windows — [(hwnd, заголовок окна, exe)] в порядке Z (верхнее первым). Окно браузера, у которого активна
    вкладка трекера (заголовок окна начинается с заголовка вкладки) → (hwnd, True); иначе верхнее окно
    браузера → (hwnd, False); браузеров нет → (None, False)."""
    br = [w for w in windows if w[1] and (w[2] or '').lower() in BROWSER_EXE]
    t = (title or '').strip()
    if t:
        for w in br:
            if w[1].startswith(t):
                return w[0], True
    return (br[0][0], False) if br else (None, False)


class _Win32:
    """Тонкая обёртка над user32/kernel32 (ctypes). Создаётся только на Windows."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes as W
        self.c, self.W = ctypes, W
        u = self.u = ctypes.WinDLL('user32', use_last_error=True)
        k = self.k = ctypes.WinDLL('kernel32', use_last_error=True)
        self.PROC = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        u.EnumWindows.argtypes = [self.PROC, W.LPARAM]
        u.IsWindowVisible.argtypes = [W.HWND]
        u.GetWindowTextLengthW.argtypes = [W.HWND]
        u.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, ctypes.c_int]
        u.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.POINTER(W.DWORD)]
        u.GetWindowThreadProcessId.restype = W.DWORD
        u.GetForegroundWindow.restype = W.HWND
        u.IsIconic.argtypes = [W.HWND]
        u.ShowWindow.argtypes = [W.HWND, ctypes.c_int]
        u.BringWindowToTop.argtypes = [W.HWND]
        u.SetForegroundWindow.argtypes = [W.HWND]
        u.AttachThreadInput.argtypes = [W.DWORD, W.DWORD, W.BOOL]
        u.keybd_event.argtypes = [W.BYTE, W.BYTE, W.DWORD, ctypes.c_size_t]
        k.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
        k.OpenProcess.restype = W.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD)]
        k.CloseHandle.argtypes = [W.HANDLE]
        k.GetCurrentThreadId.restype = W.DWORD

    def _exe(self, hwnd):
        c, W = self.c, self.W
        pid = W.DWORD(0)
        self.u.GetWindowThreadProcessId(hwnd, c.byref(pid))
        h = self.k.OpenProcess(0x1000, False, pid.value)      # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ''
        try:
            buf, n = c.create_unicode_buffer(1024), W.DWORD(1024)
            if not self.k.QueryFullProcessImageNameW(h, 0, buf, c.byref(n)):
                return ''
            return os.path.basename(buf.value)
        finally:
            self.k.CloseHandle(h)

    def windows(self):
        out = []

        def cb(hwnd, _lp):
            if self.u.IsWindowVisible(hwnd):
                n = self.u.GetWindowTextLengthW(hwnd)
                if n:
                    buf = self.c.create_unicode_buffer(n + 1)
                    self.u.GetWindowTextW(hwnd, buf, n + 1)
                    out.append((hwnd, buf.value, self._exe(hwnd)))
            return True
        self.u.EnumWindows(self.PROC(cb), 0)
        return out

    def foreground(self, hwnd):
        u = self.u
        u.ShowWindow(hwnd, 9 if u.IsIconic(hwnd) else 5)       # SW_RESTORE / SW_SHOW
        fg = u.GetForegroundWindow()
        me = self.k.GetCurrentThreadId()
        fgt = u.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = bool(fgt and fgt != me and u.AttachThreadInput(me, fgt, True))
        try:
            u.BringWindowToTop(hwnd)
            ok = bool(u.SetForegroundWindow(hwnd))
        finally:
            if attached:
                u.AttachThreadInput(me, fgt, False)
        if not ok:
            # Запасной способ: синтетическое нажатие Alt даёт процессу право сменить активное окно.
            u.keybd_event(0x12, 0, 0, 0)
            u.keybd_event(0x12, 0, 2, 0)
            ok = bool(u.SetForegroundWindow(hwnd))
        return ok

    def flash(self, hwnd):
        c, W = self.c, self.W

        class FLASHWINFO(c.Structure):
            _fields_ = [('cbSize', W.UINT), ('hwnd', W.HWND), ('dwFlags', W.DWORD),
                        ('uCount', W.UINT), ('dwTimeout', W.DWORD)]
        fi = FLASHWINFO(c.sizeof(FLASHWINFO), hwnd, 3 | 12, 5, 0)   # FLASHW_ALL | FLASHW_TIMERNOFG
        self.u.FlashWindowEx(c.byref(fi))


def raise_browser(title, api=None):
    """Поднять окно браузера на передний план. 'tab' — окно с активной вкладкой трекера; 'browser' — вкладка
    не активна, поднято верхнее окно браузера; 'denied' — Windows не дал сменить окно, значок мигает;
    'none' — окон браузера нет; 'unsupported' — не Windows."""
    try:
        if api is None:
            if os.name != 'nt':
                return 'unsupported'
            api = _Win32()
        hwnd, exact = pick_window(api.windows(), title)
        if hwnd is None:
            return 'none'
        if api.foreground(hwnd):
            return 'tab' if exact else 'browser'
        api.flash(hwnd)
        return 'denied'
    except Exception:
        return 'unsupported'


RAISE_MESSAGES = {
    'tab': 'Вкладка трекера уже открыта, переключаю на окно браузера',
    'browser': 'Вкладка трекера уже открыта; окно браузера поднято, вкладка трекера отмечена 🔔',
    'denied': 'Вкладка трекера уже открыта; Windows не дал поднять окно, мигает значок браузера на панели задач',
}
RAISE_DEFAULT = 'Вкладка трекера уже открыта в браузере, переключитесь на неё'


def show_tab(title, log=print, indent='  ', api=None):
    """Поднять окно браузера и написать в консоль, что получилось. Возвращает результат raise_browser."""
    res = raise_browser(title, api)
    log(indent + RAISE_MESSAGES.get(res, RAISE_DEFAULT))
    return res


def bring_forward(state, log=print, api=None):
    """Перезапуск сервера при открытой вкладке: вкладке — focus, окну браузера — передний план."""
    request_focus(state)
    return show_tab(state.get('title', ''), log, '  ', api)
