# -*- coding: utf-8 -*-
r"""make_patch.py — собрать или применить патч трекера (core/patches.py).

Разработчик, в репозитории (нужен git):
    python core/release/make_patch.py --git v2.0.0 [--to 2.0.1] [--out ПАПКА]
        «до» — файлы релиза на git-метке, «после» — HEAD. Рабочее дерево
        должно быть чистым (всё закоммичено). Метку новой версии ставит
        разработчик сам: git tag v2.0.1.
    python core/release/make_patch.py --apply tracker_patch_2.0.1_2.0.2.json
        применить патч (например, ручной из контура) к рабочему дереву
        с проверкой sha256 каждого файла; потом git commit и git tag.

Контур, копия трекера без git (core\release\make_patch.bat):
    make_patch.bat [--to 2.0.2] [--notes "что изменено"] [--out ПАПКА] [--install]
        «до» — нетронутая копия установленной версии (_update/pristine),
        «после» — текущие файлы трекера. --install сразу помечает эту копию
        новой версией (иначе она сама увидит патч в сетевой папке).

Патч сам себя проверяет: применяется к «до» в памяти и сверяется с «после».
"""
import argparse
import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / 'core'
sys.path.insert(0, str(CORE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import patches as pt  # noqa: E402
import build_release as br  # noqa: E402


# Служебные файлы Git трекеру не нужны, и в копиях пользователей их часто нет
# (скопировали папку без скрытых файлов). Патч, который их меняет, на такой копии
# не встанет, поэтому в патчи они не входят. В полном архиве остаются.
GIT_ONLY = {'.gitignore', '.gitattributes'}


def release_path(rel):
    """Путь, который входит в релиз (тот же фильтр, что у build_release)."""
    if rel == pt.RELEASE_REL or br.build_excluded(rel) or rel in GIT_ONLY:
        return False
    return Path(rel).suffix.lower() in br.BUILD_SOURCE_SUFFIXES


def _json_ok(rel, b):
    if not rel.lower().endswith('.json'):
        return True
    try:
        return not br.has_credentials(json.loads(b.decode('utf-8-sig')))
    except ValueError:
        raise SystemExit('[!] Некорректный JSON: %s' % rel)


def git(*a, binary=False):
    p = subprocess.run(['git'] + list(a), cwd=str(ROOT), capture_output=True, timeout=120)
    if p.returncode != 0:
        raise SystemExit('[!] git %s: %s' % (' '.join(a), p.stderr.decode('utf-8', 'replace').strip()))
    return p.stdout if binary else p.stdout.decode('utf-8', 'replace')


def git_tree(ref):
    """{путь: bytes} файлов релиза в git-ревизии ref."""
    raw = git('archive', '--format=tar', ref, binary=True)
    res = {}
    with tarfile.open(fileobj=io.BytesIO(raw)) as t:
        for m in t.getmembers():
            if not m.isfile():
                continue
            rel = m.name.replace('\\', '/')
            if release_path(rel):
                b = t.extractfile(m).read()
                if _json_ok(rel, b):
                    res[rel] = b
    return res


def work_tree():
    files, _ = br.collect()
    return {f: (ROOT / f).read_bytes() for f in files if f != pt.RELEASE_REL}


def verify(p, old, new, known_old=None):
    """Применить патч к «до» в памяти и сверить с «после»."""
    known_old = known_old or {}
    for e in p['files']:
        rel = e['path']
        if rel in old or rel not in known_old:
            got = pt.apply_entry(old.get(rel), e)
        else:
            got = pt._from_content(e) if e['op'] != 'delete' else None
        if got != new.get(rel):
            raise SystemExit('[!] Самопроверка не прошла: %s' % rel)
    touched = {e['path'] for e in p['files']}
    for rel in set(old) | set(new):
        if rel not in touched and old.get(rel) != new.get(rel) and rel not in known_old:
            raise SystemExit('[!] Самопроверка: %s изменён, но не попал в патч' % rel)


def write_out(p, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    f = out / pt.patch_name(p)
    raw = pt.dump_patch(p).encode('utf-8')
    f.write_bytes(raw)
    pt.load_patch(f)          # читается обратно и проходит проверки
    return f, len(raw)


def summary(p, f, size):
    ops = {'add': 0, 'modify': 0, 'delete': 0}
    for e in p['files']:
        ops[e['op']] += 1
    print('=' * 62)
    print('  Патч %s → %s' % (p['from'], p['to']))
    print('  Файлов: изменено %d, добавлено %d, удалено %d; размер %.1f КБ'
          % (ops['modify'], ops['add'], ops['delete'], size / 1024.0))
    for e in p['files']:
        print('    %-6s %s' % (e['op'], e['path']))
    if p.get('notes'):
        print('  Что нового:')
        for n in p['notes']:
            print('    - %s' % n)
    print('  Файл: %s' % f)
    print('=' * 62)


def cmd_git(a):
    tag = a.git
    from_v = tag[1:] if tag.startswith('v') else tag
    pt.ver(from_v)
    if git('status', '--porcelain', '--untracked-files=no').strip() and not a.allow_dirty:
        raise SystemExit('[!] В рабочем дереве есть незакоммиченные изменения: патч собирается из HEAD.')
    to_v = a.to or pt.next_patch_version(from_v)
    old, new = git_tree(tag), git_tree('HEAD')
    notes = a.notes or [s for s in git('log', '--reverse', '--format=%s', '%s..HEAD' % tag).splitlines() if s.strip()]
    commit = git('rev-parse', '--short', 'HEAD').strip()
    p = pt.build_patch(from_v, to_v, old, new, notes=notes, source='git %s..%s' % (tag, commit))
    verify(p, old, new)
    f, size = write_out(p, a.out or (ROOT.parent / 'patches_out'))
    summary(p, f, size)
    print('Дальше: git tag v%s && git push origin v%s' % (to_v, to_v))
    return 0


def cmd_contour(a):
    r = pt.read_release(ROOT)
    from_v = r.get('version')
    if not pt.is_version(from_v):
        raise SystemExit('[!] У этой копии нет номера версии 2.x (core/release.json).')
    work = ROOT / '_update'
    pt.ensure_pristine(ROOT, work)
    shas = {k: v for k, v in (r.get('sha256') or {}).items() if release_path(k)}
    old, known = {}, {}
    for rel, s in shas.items():
        b = pt._read(work / 'pristine', rel)
        if b is not None and pt.sha256(b) == s:
            old[rel] = b
        else:
            known[rel] = s
    new = work_tree()
    to_v = a.to or pt.next_patch_version(from_v)
    p = pt.build_patch(from_v, to_v, old, new, notes=a.notes or [], source='контур', known_old=known)
    if not p['files']:
        print('Изменений относительно версии %s нет.' % from_v)
        return 1
    verify(p, old, new, known)
    f, size = write_out(p, a.out or (ROOT / '_update' / 'out'))
    summary(p, f, size)
    if known:
        print('  [i] Для %d файлов нет нетронутой копии: они в патче целиком.' % len(known))
    if a.install:
        base = {k: v for k, v in old.items()}
        res = pt.install(ROOT, [pt.load_patch(f)], work, base=base)
        print('Эта копия помечена версией %s.' % res['to'])
    print('Положите файл в сетевую папку обновлений и пришлите его разработчику.')
    return 0


def cmd_apply(a):
    p = pt.load_patch(a.apply)
    root = Path(a.root) if a.root else ROOT
    if (root / '.git').exists():
        if subprocess.run(['git', 'status', '--porcelain', '--untracked-files=no'], cwd=str(root),
                          capture_output=True).stdout.strip():
            raise SystemExit('[!] В рабочем дереве есть незакоммиченные изменения.')
    try:
        changed = pt.apply_to_tree(root, p)
    except pt.PatchError as e:
        raise SystemExit('[!] ' + e.text())
    print('Патч %s → %s применён, файлов: %d' % (p['from'], p['to'], len(changed)))
    for rel in changed:
        print('    ' + rel)
    print('Дальше: git commit и git tag v%s' % p['to'])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description='Сборка и применение патчей трекера')
    ap.add_argument('--git', help='git-метка версии «до», например v2.0.0')
    ap.add_argument('--apply', help='применить файл патча к рабочему дереву')
    ap.add_argument('--root', help='для --apply: корень дерева (по умолчанию этот трекер)')
    ap.add_argument('--to', help='номер новой версии (по умолчанию +1 к последней цифре)')
    ap.add_argument('--notes', action='append', help='строка «что нового» (можно несколько)')
    ap.add_argument('--out', help='куда положить файл патча')
    ap.add_argument('--install', action='store_true', help='контур: пометить свою копию новой версией')
    ap.add_argument('--allow-dirty', action='store_true', help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    try:
        if a.apply:
            return cmd_apply(a)
        if a.git:
            return cmd_git(a)
        return cmd_contour(a)
    except pt.PatchError as e:
        raise SystemExit('[!] ' + e.text())


if __name__ == '__main__':
    sys.exit(main())
