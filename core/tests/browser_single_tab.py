"""Одно окно браузера: настоящий run.py, настоящий Chromium (core/SPEC.md, «Одно окно браузера»).

Копия core/ во временной папке со своим config.json и пустой БД. Вместо браузера системы — команда из
переменной BROWSER, которая пишет URL в файл: так видно, открывал ли run.py окно.
Сценарии:
  fresh      — первый запуск без вкладки: окно открывается один раз;
  update     — перезапуск с изменёнными файлами интерфейса: окно не открывается, во вкладке плашка
               «Трекер обновлён», кнопка «Обновить» перезагружает страницу; неактивная вкладка получает 🔔;
  restart    — вкладка открыта, сервер перезапущен: окно НЕ открывается, вкладка пингует новый сервер;
  second     — сервер работает, вкладка открыта, run.py ещё раз: второй сервер не стартует, окна нет;
  no_tab     — сервер работает, вкладка закрыта: run.py ещё раз открывает окно и выходит;
  other      — порт занят чужой программой: выход с кодом 1 и понятным текстом;
  old_restart — то же, что restart, на коде до правки (OLD_REF): окно открывается (баг воспроизводится).
Запуск: python browser_single_tab.py <out_dir> [OLD_REF]; PYTHONPATH должен содержать Flask и Playwright.
"""
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else 'single_tab_out')
OLD_REF = sys.argv[2] if len(sys.argv) > 2 else ''
OUT.mkdir(parents=True, exist_ok=True)
TMP = Path(tempfile.mkdtemp(prefix='single_tab_'))
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
RESULTS = []


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


def make_core(name, src_ref=''):
    dst = TMP / name
    if src_ref:
        dst.mkdir()
        arc = subprocess.run(['git', 'archive', src_ref, 'core'], cwd=CORE.parent, capture_output=True, check=True)
        subprocess.run(['tar', '-x', '-C', str(dst)], input=arc.stdout, check=True)
        core = dst / 'core'
    else:
        core = dst / 'core'
        shutil.copytree(CORE, core, ignore=shutil.ignore_patterns('tests', '__pycache__', '*.db', '*.db-*', '*.log'))
    return core


def write_cfg(core, port):
    (core / 'config.json').write_text(json.dumps({
        'host': '0.0.0.0', 'port': port, 'debug': False, 'secret_key': 'single-tab-test',
        'db_path': str(core / 'test.db'), 'session_lifetime_days': 14, 'open_browser': True,
        'net_update': {'enabled': False}}), encoding='utf-8')


BLOG = TMP / 'browser.log'
(TMP / 'fake_browser.py').write_text(
    'import sys\nopen(%r, "a").write(sys.argv[1] + "\\n")\n' % str(BLOG), encoding='utf-8')
ENV = dict(os.environ, BROWSER='%s %s %%s' % (sys.executable, TMP / 'fake_browser.py'), PYTHONUNBUFFERED='1')


def opened():
    return BLOG.read_text().split() if BLOG.exists() else []


def start(core, tag):
    log = open(OUT / ('run_%s.log' % tag), 'w', encoding='utf-8')
    return subprocess.Popen([sys.executable, str(core / 'run.py')], cwd=str(core), env=ENV,
                            stdout=log, stderr=subprocess.STDOUT)


def run_once(core, tag, timeout=30):
    p = subprocess.run([sys.executable, str(core / 'run.py')], cwd=str(core), env=ENV,
                       capture_output=True, text=True, timeout=timeout)
    (OUT / ('run_%s.log' % tag)).write_text(p.stdout + p.stderr, encoding='utf-8')
    return p


def wait_listen(port, limit=60):
    t0 = time.monotonic()
    while time.monotonic() - t0 < limit:
        try:
            socket.create_connection(('127.0.0.1', port), 0.3).close()
            return time.monotonic()
        except OSError:
            time.sleep(0.05)
    raise RuntimeError('server did not listen on %s' % port)


def alive(port):
    try:
        with OPENER.open('http://127.0.0.1:%d/api/app/tab-alive' % port, timeout=2) as r:
            return json.loads(r.read()).get('alive')
    except Exception:
        return None


def stop(p):
    p.terminate()
    try:
        p.wait(10)
    except subprocess.TimeoutExpired:
        p.kill()


def record(case, ok, **kw):
    rec = dict(case=case, ok=bool(ok), **kw)
    RESULTS.append(rec)
    print(json.dumps(rec, ensure_ascii=False), flush=True)


def log_text(tag):
    return (OUT / ('run_%s.log' % tag)).read_text(encoding='utf-8', errors='replace')


def main():
    from playwright.sync_api import sync_playwright
    port = free_port()
    core = make_core('new')
    write_cfg(core, port)
    url = 'http://127.0.0.1:%d/' % port

    # fresh: окна нет → открывается одно
    srv = start(core, 'fresh')
    t_listen = wait_listen(port)
    t0 = time.monotonic()
    while not opened() and time.monotonic() - t0 < 8:
        time.sleep(0.05)
    t_open = time.monotonic() - t_listen
    time.sleep(1.0)
    record('fresh', opened() == [url], opened=opened(), open_after_listen_s=round(t_open, 2))

    with sync_playwright() as pw:
        b = pw.chromium.launch(args=['--no-sandbox'])
        ctx = b.new_context(viewport={'width': 1440, 'height': 900})
        page = ctx.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('console', lambda m: m.type == 'error' and errors.append(m.text))
        page.goto(url, wait_until='domcontentloaded')
        page.wait_for_timeout(1500)
        info = page.evaluate("""() => ({path: location.pathname,
            worker: window.__trkTabPing instanceof Worker,
            tags: document.querySelectorAll('script[src^="/static/tab_ping.js"]').length})""")
        page.screenshot(path=str(OUT / 'tab_login.png'))
        page.wait_for_timeout(3500)
        info.update(page.evaluate("""() => ({build: document.querySelector('script[src^="/static/tab_ping.js"]')
                .getAttribute('data-build'), reply: window.__trkTabPingLast || null,
            banner: !!document.getElementById('trkTabUpdated')})"""))
        record('tab_open', info['worker'] and info['tags'] == 1 and alive(port) is True and not info['banner']
               and info['reply'] and info['reply'].get('build') == info['build'] and len(info['build']) == 12,
               page=info, alive=alive(port), errors=list(errors))

        # restart: вкладка открыта, сервер перезапущен
        before = len(opened())
        stop(srv)
        time.sleep(3.0)                         # вкладка видит, что сервера нет, и пингует чаще
        srv = start(core, 'restart')
        t_listen = wait_listen(port)
        t_alive = None
        while time.monotonic() - t_listen < 8:
            if t_alive is None and alive(port):
                t_alive = time.monotonic() - t_listen
            time.sleep(0.05)
        after = page.evaluate("""() => ({att: window.__trkTabAttention || 0,
            banner: !!document.getElementById('trkTabUpdated'), title: document.title})""")
        record('restart', len(opened()) == before and t_alive is not None
               and 'уже открыта' in log_text('restart') and after['att'] >= 1 and not after['banner']
               and not after['title'].startswith('\U0001F514'), page_after=after,
               new_opens=opened()[before:], ping_after_listen_s=t_alive and round(t_alive, 2),
               console_line=[l for l in log_text('restart').splitlines() if 'Вкладка' in l])

        # second: сервер работает, вкладка открыта
        before = len(opened())
        t0 = time.monotonic()
        p = run_once(core, 'second')
        record('second', p.returncode == 0 and len(opened()) == before and srv.poll() is None
               and 'уже запущен' in p.stdout and 'уже открыта' in p.stdout,
               rc=p.returncode, seconds=round(time.monotonic() - t0, 2), first_server_alive=srv.poll() is None,
               stdout=p.stdout.strip().splitlines())

        # second: вкладка получила focus (повторный запуск попросил её показаться)
        att2, t0 = after['att'], time.monotonic()
        while att2 <= after['att'] and time.monotonic() - t0 < 6:   # ответ с focus приходит со следующим пингом (≤3 с)
            page.wait_for_timeout(200)
            att2 = page.evaluate('window.__trkTabAttention || 0')
        record('second_focus', att2 > after['att'], attention_before=after['att'], attention_after=att2,
               waited_s=round(time.monotonic() - t0, 2), last_reply=page.evaluate('window.__trkTabPingLast || null'))

        # update: файлы интерфейса изменились (git pull), сервер перезапущен
        hidden = ctx.new_page()
        hidden.add_init_script("Object.defineProperty(Document.prototype, 'hidden', "
                               "{get: function () { return true; }, configurable: true})")
        hidden.goto(url, wait_until='domcontentloaded')
        hidden.wait_for_timeout(1500)
        title0 = hidden.title()
        before = len(opened())
        stop(srv)
        css = core / 'static' / 'app.css'
        css.write_text(css.read_text(encoding='utf-8') + '\n/* update test */\n', encoding='utf-8')
        time.sleep(2.0)
        srv = start(core, 'update')
        wait_listen(port)
        try:
            page.wait_for_selector('#trkTabUpdated', timeout=10000)
        except Exception:
            pass
        time.sleep(1.0)
        ban = page.evaluate("""() => { const b = document.getElementById('trkTabUpdated');
            if (!b) return null; const r = b.getBoundingClientRect();
            return {text: b.innerText, x: r.x, y: r.y, w: r.width, h: r.height, vw: innerWidth,
                    btn: [...b.querySelectorAll('button')].map(x => x.textContent)}; }""")
        page.screenshot(path=str(OUT / 'update_banner.png'))
        htitle = hidden.title()
        record('update_banner', ban is not None and 'Трекер обновлён' in ban['text'] and 'Обновить' in ban['btn']
               and ban['x'] >= 0 and ban['x'] + ban['w'] <= ban['vw'] and len(opened()) == before,
               banner=ban, new_opens=opened()[before:])
        record('update_hidden_bell', htitle.startswith('\U0001F514') and htitle.endswith(title0),
               title_before=title0, title_after=htitle)
        page.click('#trkTabUpdated button:has-text("Обновить")')
        page.wait_for_load_state('domcontentloaded')
        page.wait_for_timeout(4000)
        rel = page.evaluate("""() => ({banner: !!document.getElementById('trkTabUpdated'),
            build: document.querySelector('script[src^="/static/tab_ping.js"]').getAttribute('data-build'),
            reply: (window.__trkTabPingLast || {}).build})""")
        record('update_reload', not rel['banner'] and rel['build'] == rel['reply'] and rel['build'] != info['build'],
               after_reload=rel, old_build=info['build'])
        hidden.close()

        # no_tab: вкладку закрыли, сервер работает
        page.close()
        time.sleep(11.5)
        before = len(opened())
        p = run_once(core, 'no_tab')
        time.sleep(1.0)
        record('no_tab', p.returncode == 0 and opened()[before:] == [url] and srv.poll() is None,
               rc=p.returncode, new_opens=opened()[before:], stdout=p.stdout.strip().splitlines())
        record('page_errors', not errors, errors=errors)
        stop(srv)

        # other: порт занят чужой программой
        class Html(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Type', 'text/html')
                self.end_headers()
                self.wfile.write(b'<html>other</html>')

            def log_message(self, *_a):
                pass
        other = http.server.ThreadingHTTPServer(('127.0.0.1', free_port()), Html)
        threading.Thread(target=other.serve_forever, daemon=True).start()
        write_cfg(core, other.server_address[1])
        before = len(opened())
        p = run_once(core, 'other')
        record('other', p.returncode == 1 and 'другой программой' in p.stdout and len(opened()) == before,
               rc=p.returncode, stdout=p.stdout.strip().splitlines())
        other.shutdown()

        # old_restart: код до правки — окно открывается при живой вкладке
        if OLD_REF:
            oport = free_port()
            old = make_core('old', OLD_REF)
            write_cfg(old, oport)
            ourl = 'http://127.0.0.1:%d/' % oport
            osrv = start(old, 'old_fresh')
            wait_listen(oport)
            time.sleep(2.0)
            page = ctx.new_page()
            page.goto(ourl, wait_until='domcontentloaded')
            page.wait_for_timeout(1000)
            before = len(opened())
            stop(osrv)
            time.sleep(3.0)
            osrv = start(old, 'old_restart')
            wait_listen(oport)
            time.sleep(4.0)
            record('old_restart_bug_reproduces', opened()[before:] == [ourl], new_opens=opened()[before:])
            stop(osrv)
        b.close()

    summary = {'passed': sum(r['ok'] for r in RESULTS), 'failed': [r['case'] for r in RESULTS if not r['ok']],
               'results': RESULTS}
    (OUT / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding='utf-8')
    print('SUMMARY', json.dumps({k: summary[k] for k in ('passed', 'failed')}, ensure_ascii=False), flush=True)
    return 0 if not summary['failed'] else 1


if __name__ == '__main__':
    try:
        code = main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(code)
