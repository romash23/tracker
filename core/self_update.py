# -*- coding: utf-8 -*-
"""self_update.py — установка ПОЛНОГО архива трекера из папки обновлений.

Автоустановки при запуске нет (с версии 2.0.0): обычные обновления — маленькие
патчи, их ставит кнопка «Установить» в трекере (core/patches.py,
core/updates_web.py). Полный архив нужен для перехода на новую стабильную
версию без патча или когда патч не подошёл к копии. Запуск:
- кнопка «Установить полный архив» в окне «Обновления» кладёт
  _update/install_full.flag и перезапускает трекер; START.bat перед сервером
  вызывает `self_update.py --flag`;
- вручную: `runtime\embedded\python313\python.exe core\self_update.py --full`
  при закрытом трекере.
Без аргументов ничего не делает (старые START.bat вызывали его при каждом
запуске). Никогда не мешает запуску: при любой ошибке печатает причину и
завершается с кодом 0, трекер стартует на текущей версии.

Порядок (подробно — core/SPEC.md, «Обновления»):
1. Читает с шары один маленький файл release.json (версия, имя архива, размер,
   sha256). Если версия на шаре не новее локальной (core/release.json) —
   выходит сразу, больше ничего по сети не читает.
2. Иначе копирует один архив tracker_<версия>.zip в _update/ с полосой
   прогресса, проверяет размер и sha256, распаковывает во временную папку.
3. Заменяет файлы трекера, предварительно сохранив старые в _update/backup/.
   Файлы, которых нет в новой версии (но были в прошлой), удаляются.
   core/release.json пишется последним. При ошибке всё возвращается из
   резервной копии. После установки история патчей (_update/history) и
   нетронутая копия (_update/pristine) прежней версии удаляются.

Не трогает никогда: core/config.json, базы *.db, runtime/, .git/, _update/,
логи, а также всё, чего нет в списке файлов релиза (состояние плагинов,
загрузки, отчёты). START.bat не перезаписывается (cmd.exe читает .bat по
ходу выполнения); новая версия кладётся в _update/START.bat.new.

Сборка и публикация релиза — core/release/build_release.py, патчи — core/release/make_patch.py.
"""
import hashlib
import json
import os
import re
import shutil
import socket
import sys
import threading
import time
import zipfile
from pathlib import Path

CORE = Path(os.path.dirname(os.path.abspath(__file__)))
ROOT = CORE.parent
WORK = ROOT / '_update'
CONFIG_PATH = CORE / 'config.json'
LOCAL_RELEASE = CORE / 'release.json'
RELEASE_REL = 'core/release.json'
MANIFEST_NAME = 'release.json'
ZIP_RE = re.compile(r'^tracker_[0-9A-Za-z._-]+\.zip$')
CHUNK = 256 * 1024
MANIFEST_TIMEOUT = 15      # с: ожидание чтения release.json с шары
STALL_TIMEOUT = 60         # с: без единого байта — копирование прерывается

NEVER_FILES = {'core/config.json'}
NEVER_PREFIX = ('runtime/', '.git/', '_update/', 'tools/wheels/', 'output/')
NEVER_PARTS = {'__pycache__'}
NEVER_SUFFIX = ('.db', '.db-journal', '.db-wal', '.db-shm', '.log', '.pyc', '.pyo')
NO_AUTO_REPLACE = {'START.bat'}


def is_protected(rel):
    """Путь (posix, от корня проекта), который обновление не трогает никогда."""
    rel = rel.replace('\\', '/').lstrip('/')
    low = rel.lower()
    if rel in NEVER_FILES or low.endswith(NEVER_SUFFIX):
        return True
    if any(low.startswith(p) for p in NEVER_PREFIX):
        return True
    return any(part in NEVER_PARTS for part in rel.split('/'))


def safe_rel(name):
    """Проверка пути из архива: относительный, без '..' и букв дисков."""
    n = name.replace('\\', '/')
    if not n or n.startswith('/') or ':' in n:
        return None
    parts = [p for p in n.split('/') if p not in ('', '.')]
    if not parts or any(p == '..' for p in parts):
        return None
    return '/'.join(parts)


def vtuple(v):
    return tuple(int(x) for x in re.findall(r'\d+', str(v or '')))


# ---------------------------------------------------------------- вывод
def _utf_console():
    enc = (getattr(sys.stdout, 'encoding', '') or '').lower()
    return 'utf' in enc or enc in ('cp65001',)


try:
    sys.stdout.reconfigure(errors='replace')
except Exception:
    pass
FULL, EMPTY = ('█', '░') if _utf_console() else ('#', '.')
TTY = bool(getattr(sys.stdout, 'isatty', lambda: False)())


def say(msg=''):
    print(msg, flush=True)


def fmt_mb(n):
    return ('%.1f' % (n / 1048576.0)).replace('.', ',')


def fmt_speed(bps):
    if bps >= 1048576:
        return ('%.1f МБ/с' % (bps / 1048576.0)).replace('.', ',')
    return '%d КБ/с' % max(0, int(bps / 1024))


def fmt_eta(sec):
    sec = int(sec + 0.5)
    if sec < 60:
        return '%d с' % sec
    return '%d мин %02d с' % (sec // 60, sec % 60)


class Bar:
    """Полоса прогресса в одной строке консоли (\\r). Без консоли — строки по 25 %."""
    WIDTH = 24

    def __init__(self, label, total):
        self.label = label
        self.total = max(1, int(total))
        self.t0 = time.time()
        self._last_draw = 0.0
        self._last_len = 0
        self._last_q = -1

    def draw(self, done, extra='', force=False):
        now = time.time()
        if not force and now - self._last_draw < 0.12:
            return
        self._last_draw = now
        frac = min(1.0, max(0.0, done / float(self.total)))
        fill = int(round(frac * self.WIDTH))
        line = ' %-11s [%s%s] %3d%%  %s' % (self.label, FULL * fill, EMPTY * (self.WIDTH - fill),
                                            int(frac * 100), extra)
        line = line[:78]
        if TTY:
            pad = max(0, self._last_len - len(line))
            sys.stdout.write('\r' + line + ' ' * pad)
            sys.stdout.flush()
            self._last_len = len(line)
        else:
            q = int(frac * 4)
            if q != self._last_q or force:
                self._last_q = q
                say(line)

    def done(self, extra=''):
        self.draw(self.total, extra, force=True)
        if TTY:
            sys.stdout.write('\n')
            sys.stdout.flush()


# ---------------------------------------------------------------- настройки
def load_config():
    try:
        return json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
    except Exception:
        return {}


def resolve_share(cfg):
    """Папка релизов: auto_update.share_path, иначе <папка общей БД>\\release."""
    au = cfg.get('auto_update') or {}
    sp = str(au.get('share_path') or '').strip()
    if sp:
        return Path(sp)
    dbp = str(cfg.get('db_path') or '').strip()
    if dbp and (dbp.startswith('\\\\') or dbp.startswith('//') or os.path.isabs(dbp)):
        return Path(os.path.dirname(dbp)) / 'release'
    return None


def read_local_release():
    try:
        d = json.loads(LOCAL_RELEASE.read_text(encoding='utf-8'))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


# ---------------------------------------------------------------- сеть с таймаутом
def call_with_timeout(fn, timeout):
    box = {}

    def run():
        try:
            box['ok'] = fn()
        except BaseException as e:  # noqa
            box['err'] = e
    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(timeout)
    if th.is_alive():
        raise TimeoutError('нет ответа за %d с' % timeout)
    if 'err' in box:
        raise box['err']
    return box.get('ok')


def read_manifest(share):
    def rd():
        return json.loads((share / MANIFEST_NAME).read_text(encoding='utf-8-sig'))
    m = call_with_timeout(rd, MANIFEST_TIMEOUT)
    if not isinstance(m, dict):
        raise ValueError('release.json повреждён')
    ver = str(m.get('version') or '').strip()
    zname = str(m.get('zip') or '').strip()
    sha = str(m.get('sha256') or '').strip().lower()
    size = int(m.get('size') or 0)
    if not vtuple(ver) or not ZIP_RE.match(zname) or not re.fullmatch(r'[0-9a-f]{64}', sha) or size <= 0:
        raise ValueError('release.json неполный или повреждён')
    m.update(version=ver, zip=zname, sha256=sha, size=size)
    return m


def server_running(cfg):
    try:
        port = int(cfg.get('port', 5431))
        with socket.create_connection(('127.0.0.1', port), timeout=0.4):
            return True
    except Exception:
        return False


def download(src, dst, total, stall_timeout):
    state = {'done': 0, 'err': None, 'fin': False, 'sha': hashlib.sha256()}

    def worker():
        try:
            with open(src, 'rb') as f, open(dst, 'wb') as o:
                while True:
                    b = f.read(CHUNK)
                    if not b:
                        break
                    o.write(b)
                    state['sha'].update(b)
                    state['done'] += len(b)
        except BaseException as e:  # noqa
            state['err'] = e
        finally:
            state['fin'] = True

    bar = Bar('Загрузка', total)
    th = threading.Thread(target=worker, daemon=True)
    th.start()
    last_n, last_t = 0, time.time()
    while not state['fin']:
        time.sleep(0.1)
        n, now = state['done'], time.time()
        if n != last_n:
            last_n, last_t = n, now
        elif now - last_t > stall_timeout:
            if TTY:
                sys.stdout.write('\n')
            raise TimeoutError('копирование остановилось: %d с без данных' % stall_timeout)
        el = max(0.001, now - bar.t0)
        speed = n / el
        eta = (total - n) / speed if speed > 0 else 0
        bar.draw(n, '%s / %s МБ  %s  ~%s' % (fmt_mb(n), fmt_mb(total), fmt_speed(speed), fmt_eta(eta)))
    if state['err'] is not None:
        if TTY:
            sys.stdout.write('\n')
        raise state['err']
    el = max(0.001, time.time() - bar.t0)
    bar.done('%s МБ за %s' % (fmt_mb(state['done']), fmt_eta(el)))
    return state['done'], state['sha'].hexdigest()


def _retry(fn, *a):
    for i in range(6):
        try:
            return fn(*a)
        except PermissionError:
            if i == 5:
                raise
            time.sleep(0.5)   # антивирус или индексатор держит файл


# ---------------------------------------------------------------- распаковка и установка
def extract(zip_path, staging):
    with zipfile.ZipFile(zip_path) as z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        names = {}
        for i in infos:
            rel = safe_rel(i.filename)
            if rel is None:
                raise ValueError('недопустимый путь в архиве: %s' % i.filename)
            names[rel] = i
        if RELEASE_REL not in names or 'core/run.py' not in names:
            raise ValueError('в архиве нет core/release.json или core/run.py')
        bar = Bar('Распаковка', len(names))
        for k, (rel, info) in enumerate(sorted(names.items()), 1):
            dst = staging.joinpath(*rel.split('/'))
            dst.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as s, open(dst, 'wb') as o:
                shutil.copyfileobj(s, o, CHUNK)
            bar.draw(k, '%d / %d файлов' % (k, len(names)))
        bar.done('%d / %d файлов' % (len(names), len(names)))
    rel_meta = json.loads((staging / 'core' / 'release.json').read_text(encoding='utf-8'))
    return rel_meta, set(names)


def install(staging, files_in_zip, new_meta, old_meta):
    new_files = [f for f in files_in_zip
                 if f != RELEASE_REL and f not in NO_AUTO_REPLACE and not is_protected(f)]
    keep = set(files_in_zip)
    old_files = [safe_rel(f) for f in (old_meta.get('files') or [])]
    to_delete = [f for f in old_files if f and f not in keep and f != RELEASE_REL
                 and f not in NO_AUTO_REPLACE and not is_protected(f)
                 and (ROOT / f).is_file()]
    backup = WORK / 'backup'
    if backup.exists():
        shutil.rmtree(backup, ignore_errors=True)
    backup.mkdir(parents=True, exist_ok=True)
    total = len(new_files) + len(to_delete) + 1
    bar = Bar('Установка', total)
    journal = []   # (rel, had_old)
    k = 0
    try:
        for rel in sorted(new_files):
            dst = ROOT.joinpath(*rel.split('/'))
            had = dst.is_file()
            if had:
                b = backup.joinpath(*rel.split('/'))
                b.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, b)
            dst.parent.mkdir(parents=True, exist_ok=True)
            _retry(os.replace, staging.joinpath(*rel.split('/')), dst)
            journal.append((rel, had))
            k += 1
            bar.draw(k, '%d / %d файлов' % (k, total))
        for rel in to_delete:
            dst = ROOT.joinpath(*rel.split('/'))
            b = backup.joinpath(*rel.split('/'))
            b.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dst, b)
            _retry(os.remove, dst)
            journal.append((rel, True))
            k += 1
            _prune_empty_dirs(dst.parent)
            bar.draw(k, '%d / %d файлов' % (k, total))
        # Последним: метка версии. До этой строки обновление считается незавершённым.
        _retry(os.replace, staging / 'core' / 'release.json', LOCAL_RELEASE)
        k += 1
        bar.done('%d / %d файлов' % (k, total))
    except BaseException:
        if TTY:
            sys.stdout.write('\n')
        say(' [!] Ошибка установки, возвращаю прежнюю версию…')
        for rel, had in reversed(journal):
            dst = ROOT.joinpath(*rel.split('/'))
            try:
                if had:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(backup.joinpath(*rel.split('/')), dst)
                elif dst.exists():
                    os.remove(dst)
            except Exception as e:
                say('     не удалось вернуть %s: %s' % (rel, e))
        raise
    return len(new_files), len(to_delete)


def _prune_empty_dirs(d):
    try:
        while d != ROOT and ROOT in d.parents and not any(d.iterdir()):
            d.rmdir()
            d = d.parent
    except Exception:
        pass


class Lock:
    def __init__(self, path):
        self.path = path
        self.fd = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if self.path.exists() and time.time() - self.path.stat().st_mtime > 900:
                os.remove(self.path)
        except Exception:
            pass
        self.fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(self.fd, str(os.getpid()).encode())
        return self

    def __exit__(self, *a):
        try:
            os.close(self.fd)
            os.remove(self.path)
        except Exception:
            pass


# ---------------------------------------------------------------- главный сценарий
def run():
    if os.environ.get('TRACKER_NO_UPDATE'):
        say('Обновление пропущено (TRACKER_NO_UPDATE).')
        return
    if (ROOT / '.git').exists():
        # Рабочая копия разработчика: релиз с шары не должен перезаписать правки.
        say('Обновление пропущено: это рабочая копия из git.')
        return
    cfg = load_config()
    au = cfg.get('auto_update') or {}
    if au.get('enabled', True) is False:
        return
    share = resolve_share(cfg)
    local = read_local_release()
    lver = str(local.get('version') or '')
    if share is None:
        say('Обновление: папка релизов не задана (config.json → auto_update.share_path), '
            'запуск версии %s.' % (lver or 'без номера'))
        return
    sys.stdout.write('Проверка обновлений… ')
    sys.stdout.flush()
    try:
        m = read_manifest(share)
    except FileNotFoundError:
        say('в папке обновлений нет release.json, запуск текущей версии.')
        return
    except Exception as e:
        say('папка обновлений недоступна (%s), запуск текущей версии.' % e)
        return
    rver = m['version']
    if lver and vtuple(lver) >= vtuple(rver):
        say('установлена актуальная версия %s.' % lver)
        return
    say('найдена новая версия %s.' % rver)
    if server_running(cfg):
        say('Трекер уже запущен на этом компьютере: закройте его и повторите установку.')
        return

    say('')
    say('=' * 62)
    say('  ОБНОВЛЕНИЕ ТРЕКЕРА')
    say('  Установлена: %-14s  Новая: %s' % (lver or 'нет данных', rver))
    if m.get('notes'):
        say('  Что нового: %s' % str(m['notes'])[:200])
    say('  Размер: %s МБ. Не закрывайте это окно до конца обновления.' % fmt_mb(m['size']))
    say('=' * 62)
    t0 = time.time()
    stall = int(au.get('stall_timeout_sec') or STALL_TIMEOUT)
    try:
        lock = Lock(WORK / 'lock')
        lock.__enter__()
    except FileExistsError:
        say('Обновление уже выполняется в другом окне. Запуск текущей версии.')
        return
    dl = WORK / 'download'
    staging = WORK / 'staging'
    try:
        for d in (dl, staging):
            shutil.rmtree(d, ignore_errors=True)
            d.mkdir(parents=True, exist_ok=True)
        zpath = dl / m['zip']
        say(' [1/3] Копирование архива с сетевой папки')
        size, sha = download(share / m['zip'], zpath, m['size'], stall)
        if size != m['size'] or sha != m['sha256']:
            raise ValueError('архив повреждён при копировании (размер или контрольная сумма не совпали)')
        say(' [2/3] Распаковка')
        meta, names = extract(zpath, staging)
        if str(meta.get('version')) != rver:
            raise ValueError('версия внутри архива (%s) не совпадает с release.json (%s)'
                             % (meta.get('version'), rver))
        say(' [3/3] Установка')
        n_new, n_del = install(staging, names, meta, local)
        # Патчи прежней версии к новой не относятся: откат и make_patch начинаются заново.
        for _d in ('history', 'pristine'):
            shutil.rmtree(WORK / _d, ignore_errors=True)
        bat_new = staging / 'START.bat'
        bat_note = ''
        if bat_new.is_file():
            cur = ROOT / 'START.bat'
            if not cur.is_file() or cur.read_bytes() != bat_new.read_bytes():
                shutil.copy2(bat_new, WORK / 'START.bat.new')
                bat_note = ('  START.bat в новой версии изменён: замените его файлом '
                            '_update\\START.bat.new, когда закроете трекер.')
    except Exception as e:
        say('')
        say(' [!] Обновление не выполнено: %s' % e)
        say('     Запускается прежняя версия %s. Повторить: окно «Обновления» в трекере.'
            % (lver or ''))
        return
    finally:
        shutil.rmtree(dl, ignore_errors=True)
        shutil.rmtree(staging, ignore_errors=True)
        lock.__exit__()
    say('-' * 62)
    say('  Готово: трекер обновлён до версии %s за %s.' % (rver, fmt_eta(time.time() - t0)))
    say('  Заменено файлов: %d, удалено устаревших: %d.' % (n_new, n_del))
    if bat_note:
        say(bat_note)
    say('=' * 62)
    say('')


FULL_FLAG = WORK / 'install_full.flag'


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if '--flag' in argv:
        # START.bat: полный архив ставится, только если его заказали кнопкой в трекере.
        if not FULL_FLAG.is_file():
            return 0
        try:
            FULL_FLAG.unlink()
        except Exception:
            pass
    elif '--full' not in argv:
        return 0
    try:
        run()
    except KeyboardInterrupt:
        say('')
        say('Обновление прервано, запускается текущая версия.')
    except Exception as e:
        say('')
        say('[!] Проверка обновлений завершилась ошибкой: %s. Запуск текущей версии.' % e)
    return 0


if __name__ == '__main__':
    sys.exit(main())
