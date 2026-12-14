# -*- coding: utf-8 -*-
"""build_release.py — собрать релиз трекера и выложить его в сетевую папку.

Запуск (Windows): tools\publish_release.bat  или
    runtime\embedded\python313\python.exe tools\build_release.py [параметры]

Параметры:
    --share ПАПКА   папка релизов; по умолчанию как у core/self_update.py:
                    auto_update.share_path из core/config.json, иначе
                    <папка общей БД>\release
    --version V     номер версии; по умолчанию ГГГГ.ММ.ДД.ЧЧММ (растёт сам)
    --notes ТЕКСТ   короткое описание, показывается при обновлении
    --keep N        сколько архивов хранить на шаре (по умолчанию 3)
    --out ПАПКА     только собрать архив в эту папку, на шару не выкладывать
    --yes           не спрашивать подтверждение

Что попадает в архив: файлы под Git (если есть git и .git), иначе все файлы
проекта, кроме защищённых (self_update.is_protected: config.json, базы,
runtime, логи, __pycache__, _update) и служебных папок. В архив добавляется
core/release.json со списком файлов — по нему клиент удаляет файлы,
исчезнувшие из новой версии.

Публикация атомарна для клиентов: сначала копируется архив
tracker_<версия>.zip (через .tmp), затем заменяется release.json.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(os.path.dirname(os.path.abspath(__file__))).parent
CORE = ROOT / 'core'
sys.path.insert(0, str(CORE))
import self_update as su  # noqa: E402

BUILD_EXCLUDE_PREFIX = ('core/uploads/', 'core/patch_backups/', 'backups/', 'share/', 'reports/')
BUILD_EXCLUDE_FILES = {su.RELEASE_REL, 'core/plugins/.plugins_state.json', 'core/.updater.lock'}


def git_files():
    if not (ROOT / '.git').exists():
        return None
    try:
        p = subprocess.run(['git', 'ls-files', '-z'], cwd=str(ROOT), capture_output=True, timeout=30)
        if p.returncode != 0:
            return None
        return [f for f in p.stdout.decode('utf-8').split('\0') if f]
    except Exception:
        return None


def walk_files():
    out = []
    for dp, dns, fns in os.walk(str(ROOT)):
        rel_dir = os.path.relpath(dp, str(ROOT)).replace('\\', '/')
        rel_dir = '' if rel_dir == '.' else rel_dir + '/'
        dns[:] = [d for d in dns if not su.is_protected(rel_dir + d + '/')]
        for fn in fns:
            out.append(rel_dir + fn)
    return out


def git_commit():
    try:
        h = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], cwd=str(ROOT),
                           capture_output=True, text=True, timeout=10).stdout.strip()
        dirty = subprocess.run(['git', 'status', '--porcelain', '--untracked-files=no'], cwd=str(ROOT),
                               capture_output=True, text=True, timeout=10).stdout.strip()
        return (h + ('+изменения' if dirty else '')) if h else ''
    except Exception:
        return ''


def collect():
    files = git_files()
    source = 'git'
    if files is None:
        files, source = walk_files(), 'папка'
    res = []
    for f in sorted(set(files)):
        f = f.replace('\\', '/')
        if su.is_protected(f) or f in BUILD_EXCLUDE_FILES or f.startswith(BUILD_EXCLUDE_PREFIX):
            continue
        if not (ROOT / f).is_file():
            continue          # удалён в рабочей копии, но ещё в индексе git
        res.append(f)
    if 'core/run.py' not in res or 'core/self_update.py' not in res:
        raise SystemExit('[!] В сборку не попали core/run.py или core/self_update.py')
    return res, source


def build_zip(files, version, notes, dst_dir):
    meta = {
        'version': version,
        'built_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'commit': git_commit(),
        'notes': notes or '',
        'files': sorted(files + [su.RELEASE_REL]),
    }
    zpath = Path(dst_dir) / ('tracker_%s.zip' % version)
    with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in files:
            z.write(str(ROOT / f), f)
        z.writestr(su.RELEASE_REL, json.dumps(meta, ensure_ascii=False, indent=1))
    h = hashlib.sha256()
    with open(zpath, 'rb') as fh:
        for b in iter(lambda: fh.read(1 << 20), b''):
            h.update(b)
    return zpath, meta, h.hexdigest()


def copy_with_bar(src, dst, label):
    total = os.path.getsize(src)
    bar = su.Bar(label, total)
    done = 0
    with open(src, 'rb') as f, open(dst, 'wb') as o:
        while True:
            b = f.read(su.CHUNK)
            if not b:
                break
            o.write(b)
            done += len(b)
            el = max(0.001, time.time() - bar.t0)
            bar.draw(done, '%s / %s МБ  %s' % (su.fmt_mb(done), su.fmt_mb(total), su.fmt_speed(done / el)))
    bar.done('%s МБ за %s' % (su.fmt_mb(total), su.fmt_eta(time.time() - bar.t0)))


def main():
    ap = argparse.ArgumentParser(description='Сборка и публикация релиза трекера')
    ap.add_argument('--share')
    ap.add_argument('--version')
    ap.add_argument('--notes', default='')
    ap.add_argument('--keep', type=int, default=3)
    ap.add_argument('--out')
    ap.add_argument('--yes', action='store_true')
    a = ap.parse_args()

    version = a.version or datetime.now().strftime('%Y.%m.%d.%H%M')
    if not su.vtuple(version):
        raise SystemExit('[!] Номер версии должен содержать цифры: %s' % version)
    share = Path(a.share) if a.share else su.resolve_share(su.load_config())
    if not a.out and share is None:
        raise SystemExit('[!] Папка релизов не задана: укажите --share или auto_update.share_path в core/config.json')

    cur = None
    if not a.out:
        try:
            cur = su.read_manifest(share)
        except FileNotFoundError:
            cur = None
        except Exception as e:
            print('[!] Не удалось прочитать текущий release.json на шаре: %s' % e)
        if cur and su.vtuple(version) <= su.vtuple(cur['version']):
            raise SystemExit('[!] Версия %s не новее опубликованной %s. Клиенты её не установят.'
                             % (version, cur['version']))

    files, source = collect()
    tmp = Path(tempfile.mkdtemp(prefix='tracker_release_'))
    try:
        zpath, meta, sha = build_zip(files, version, a.notes, a.out or tmp)
        size = zpath.stat().st_size
        print('=' * 62)
        print('  Релиз %s  (коммит %s)' % (version, meta['commit'] or '—'))
        print('  Файлов: %d (источник списка: %s), архив %s МБ' % (len(files) + 1, source, su.fmt_mb(size)))
        if a.out:
            print('  Архив: %s' % zpath)
            print('  sha256: %s' % sha)
            print('=' * 62)
            return 0
        print('  Куда: %s' % share)
        print('  Сейчас опубликована: %s' % (cur['version'] if cur else 'ничего'))
        print('=' * 62)
        if not a.yes:
            ans = input('Опубликовать? Введите y и нажмите Enter: ').strip().lower()
            if ans not in ('y', 'yes', 'д', 'да', 'н'):
                print('Отменено.')
                return 1
        share.mkdir(parents=True, exist_ok=True)
        dst_tmp = share / (zpath.name + '.tmp')
        copy_with_bar(zpath, dst_tmp, 'Выкладка')
        os.replace(dst_tmp, share / zpath.name)
        manifest = {'version': version, 'zip': zpath.name, 'size': size, 'sha256': sha,
                    'built_at': meta['built_at'], 'commit': meta['commit'], 'notes': a.notes or '',
                    'files': len(meta['files'])}
        mtmp = share / 'release.json.tmp'
        mtmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding='utf-8')
        os.replace(mtmp, share / 'release.json')
        # Своя копия помечается этой версией: при запуске она не будет скачивать то же самое.
        (CORE / 'release.json').write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding='utf-8')
        old = sorted((p for p in share.glob('tracker_*.zip') if p.name != zpath.name),
                     key=lambda p: su.vtuple(p.stem[len('tracker_'):]), reverse=True)
        for p in old[max(0, a.keep - 1):]:
            try:
                p.unlink()
            except Exception as e:
                print('  не удалось удалить старый архив %s: %s' % (p.name, e))
        print('Готово: версия %s опубликована. Пользователи получат её при следующем запуске START.bat.'
              % version)
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
