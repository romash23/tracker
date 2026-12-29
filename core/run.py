"""Standalone launcher трекера задач."""
import json
import os
import sys
import webbrowser
from pathlib import Path

# --- FIX: embedded Python не добавляет папку скрипта в sys.path ---
# abspath, а не resolve(): с сетевой папки resolve() может упасть (WinError 59).
_HERE = Path(os.path.dirname(os.path.abspath(__file__)))
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

# Запуск с сетевой папки: Path.resolve() с запасным путём для всего приложения.
import netpath  # noqa: E402
netpath.install()

import single_tab  # noqa: E402

BASE_DIR = Path(__file__).parent
CONFIG_PATH = BASE_DIR / 'config.json'


def _load_config():
    if not CONFIG_PATH.exists():
        print(f'[!] Не найден {CONFIG_PATH}. Создайте файл config.json')
        sys.exit(1)
    try:
        return json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
    except Exception as e:
        print(f'[!] Ошибка чтения config.json: {e}')
        sys.exit(1)


class _NoRaise:
    """open_browser: false — окно браузера не трогаем, только сообщение в консоли."""
    def windows(self):
        return []


def main():
    cfg = _load_config()
    host = cfg.get('host', '0.0.0.0')
    port = int(cfg.get('port', 5431))
    debug = bool(cfg.get('debug', False))
    want_browser = not debug and cfg.get('open_browser', True)
    url = f'http://{single_tab.local_host(host)}:{port}/'

    # Одно окно браузера (core/SPEC.md): сервер уже работает — второй не запускаем.
    kind, alive = single_tab.probe(host, port)
    if kind == 'other':
        print(f'[!] Порт {port} занят другой программой. Освободите его или смените "port" в config.json.')
        sys.exit(1)
    if kind != 'free':
        print(f'[i] Трекер уже запущен: {url}')
        if alive:
            # Вкладка открыта: новую не открываем, а поднимаем окно браузера (core/SPEC.md).
            single_tab.show_tab(single_tab.focus_running(host, port) if want_browser else '',
                                indent='    ', api=None if want_browser else _NoRaise())
        elif want_browser:
            print('    Открываю вкладку в браузере.')
            webbrowser.open(url)
        print('    Второй сервер не запускаю.')
        sys.exit(0)

    from app import create_app
    try:
        app = create_app()
    except Exception as e:
        print(f'[!] Не удалось запустить приложение: {e}')
        import traceback
        traceback.print_exc()
        sys.exit(1)

    print('=' * 60)
    print('  Трекер задач — standalone')
    print('=' * 60)
    print(f'  БД:   {cfg.get("db_path")}')
    print(f'  URL:  {url}')
    print('  Ctrl+C для остановки')
    print('=' * 60)

    if want_browser:
        # Вкладка от прошлого запуска переподключается за ~1 с; браузер открывается, только если её нет.
        state = app.config['TAB_PING_STATE']
        single_tab.open_unless_tab(state, host, port, url, webbrowser.open,
                                   on_seen=lambda: single_tab.bring_forward(state))

    app.run(host=host, port=port, debug=debug, threaded=True, use_reloader=False)


if __name__ == '__main__':
    main()
