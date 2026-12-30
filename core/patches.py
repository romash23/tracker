# -*- coding: utf-8 -*-
"""patches.py — маленькие патчи трекера (версии 2.x).

Патч — один JSON-файл tracker_patch_<от>_<до>.json (например 2.0.0 → 2.0.1).
Внутри по каждому изменённому файлу: что сделать (add / modify / delete),
sha256 файла «до» и «после», сами изменения (куски строк) или новое
содержимое целиком (text или base64 для не текстовых файлов). Подробно —
core/SPEC.md, «Патчи».

Правила:
- Версия копии — core/release.json (поле version), там же список файлов и их
  sha256. Копия без release.json (рабочая копия из git) патчи не ставит.
- Патч ставится только на ту версию, от которой собран, и только если каждый
  затронутый файл совпадает с ожидаемым по sha256. Иначе отказ со списком
  несовпавших файлов, ничего не меняется.
- Цепочка патчей (2.0.0 → 2.0.1 → 2.0.2) ставится целиком или не ставится:
  сначала всё вычисляется в памяти и проверяется, потом файлы заменяются;
  при ошибке записи всё возвращается как было.
- Для каждого установленного патча в _update/history/<версия>/ хранится всё
  нужное для отката. «Откатить последний» и «вернуть стабильную версию»
  (последнюю x.y.0) работают по этой истории.
- _update/pristine/ — нетронутая копия файлов установленной версии. По ней
  make_patch.py в контуре собирает ручной патч из правок.
- Никогда не трогаются config.json, базы, runtime, .git, _update (is_protected
  из self_update.py). START.bat не заменяется на лету: новая версия кладётся в
  _update/START.bat.new.

Модуль без зависимостей от приложения и БД: им пользуются self_update.py
(запуск), app.py (уведомление и кнопки) и core/release/make_patch.py.
"""
import base64
import copy
import difflib
import hashlib
import json
import os
import re
import shutil
import time
from datetime import datetime
from pathlib import Path

try:
    from self_update import is_protected, safe_rel
except Exception:  # pragma: no cover - запуск вне core
    import sys as _sys
    _sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from self_update import is_protected, safe_rel

FORMAT = 'tracker-patch/1'
PATCH_RE = re.compile(r'^tracker_patch_(\d+\.\d+\.\d+)_(\d+\.\d+\.\d+)\.json$')
VER_RE = re.compile(r'^\d+\.\d+\.\d+$')
SHA_RE = re.compile(r'^[0-9a-f]{64}$')
RELEASE_REL = 'core/release.json'
DEFERRED = {'START.bat'}
OPS = {'add', 'modify', 'delete'}
MAX_PATCH_BYTES = 30 * 1024 * 1024
_KEEP = object()   # _commit: core/release.json не трогать


class PatchError(Exception):
    """Патч не подходит или повреждён. details — список строк «файл: причина»."""

    def __init__(self, msg, details=None):
        super().__init__(msg)
        self.details = list(details or [])

    def text(self):
        if not self.details:
            return str(self)
        return str(self) + '\n' + '\n'.join('  - ' + d for d in self.details)


# ---------------------------------------------------------------- версии и мелочи
def ver(v):
    v = str(v or '').strip()
    if not VER_RE.match(v):
        raise PatchError('номер версии должен быть вида 2.0.1: %r' % v)
    return tuple(int(x) for x in v.split('.'))


def is_version(v):
    return bool(VER_RE.match(str(v or '').strip()))


def is_stable(v):
    """2.0.0, 2.1.0 — стабильные версии (релизы); 2.0.1 … — мелкие патчи."""
    return ver(v)[2] == 0


def stable_of(v):
    a, b, _ = ver(v)
    return '%d.%d.0' % (a, b)


def next_patch_version(v):
    a, b, c = ver(v)
    return '%d.%d.%d' % (a, b, c + 1)


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def _p(root, rel):
    return Path(root).joinpath(*rel.split('/'))


def _read(root, rel):
    p = _p(root, rel)
    try:
        return p.read_bytes() if p.is_file() else None
    except FileNotFoundError:
        return None


def _lines(text):
    return re.findall(r'[^\n]*\n|[^\n]+$', text)


def _as_text(b):
    try:
        t = b.decode('utf-8')
    except UnicodeDecodeError:
        return None
    return None if '\x00' in t else t


def _content(b):
    t = _as_text(b)
    if t is not None:
        return {'text': t}
    return {'b64': base64.b64encode(b).decode('ascii')}


def _from_content(e):
    if 'text' in e:
        return e['text'].encode('utf-8')
    return base64.b64decode(e['b64'].encode('ascii'), validate=True)


def _retry(fn, *a):
    for i in range(6):
        try:
            return fn(*a)
        except PermissionError:
            if i == 5:
                raise
            time.sleep(0.5)   # антивирус или индексатор держит файл


def _write_json_atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    _retry(os.replace, tmp, path)


def _prune_empty_dirs(root, d):
    root = Path(root)
    try:
        while d != root and root in d.parents and d.is_dir() and not any(d.iterdir()):
            d.rmdir()
            d = d.parent
    except Exception:
        pass


def now_str():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


# ---------------------------------------------------------------- сборка патча
def diff_entry(rel, old, new):
    """Запись патча для одного файла. old/new — bytes или None (нет файла)."""
    if old is None and new is None:
        return None
    if old is None:
        return dict({'path': rel, 'op': 'add', 'new': sha256(new)}, **_content(new))
    if new is None:
        return {'path': rel, 'op': 'delete', 'old': [sha256(old)]}
    if old == new:
        return None
    e = {'path': rel, 'op': 'modify', 'old': [sha256(old)], 'new': sha256(new)}
    ta, tb = _as_text(old), _as_text(new)
    if ta is None or tb is None:
        e.update(_content(new))
        return e
    a, b = _lines(ta), _lines(tb)
    # Общие начало и конец отрезаются заранее: SequenceMatcher на больших
    # файлах (tracker.js ~10 тыс. строк) иначе заметно медленнее.
    pre = 0
    while pre < len(a) and pre < len(b) and a[pre] == b[pre]:
        pre += 1
    suf = 0
    while suf < len(a) - pre and suf < len(b) - pre and a[-1 - suf] == b[-1 - suf]:
        suf += 1
    am, bm = a[pre:len(a) - suf], b[pre:len(b) - suf]
    hunks = []
    sm = difflib.SequenceMatcher(None, am, bm, autojunk=False if len(am) + len(bm) < 4000 else True)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == 'equal':
            continue
        hunks.append({'at': pre + i1 + 1, 'del': am[i1:i2], 'add': bm[j1:j2]})
    if len(json.dumps(hunks, ensure_ascii=False)) >= len(json.dumps(tb, ensure_ascii=False)):
        e['text'] = tb
    else:
        e['hunks'] = hunks
    return e


def checksum(p):
    body = {k: v for k, v in p.items() if k != 'checksum'}
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return sha256(raw.encode('utf-8'))


def build_patch(from_v, to_v, old, new, notes=None, source='', kind='patch', known_old=None):
    """Собрать патч from_v → to_v.

    old, new — {путь: bytes} файлов версии «до» и «после». known_old —
    {путь: sha256} файлов «до», содержимого которых нет (в контуре: файл
    правили, а нетронутой копии нет); для них в патч кладётся новое
    содержимое целиком с проверкой sha «до».
    """
    if ver(to_v) <= ver(from_v):
        raise PatchError('версия «до» (%s) должна быть новее «от» (%s)' % (to_v, from_v))
    known_old = dict(known_old or {})
    files = []
    for rel in sorted(set(old) | set(new) | set(known_old)):
        if rel == RELEASE_REL:
            continue
        o, n = old.get(rel), new.get(rel)
        if o is None and rel in known_old:
            s = known_old[rel]
            if n is None:
                files.append({'path': rel, 'op': 'delete', 'old': [s]})
            elif sha256(n) != s:
                files.append(dict({'path': rel, 'op': 'modify', 'old': [s], 'new': sha256(n)}, **_content(n)))
            continue
        e = diff_entry(rel, o, n)
        if e:
            files.append(e)
    p = {
        'format': FORMAT,
        'from': from_v,
        'to': to_v,
        'kind': kind,
        'created_at': now_str(),
        'source': source or '',
        'notes': [str(x) for x in (notes or []) if str(x).strip()],
        'files': files,
    }
    p['checksum'] = checksum(p)
    return p


def patch_name(p):
    return 'tracker_patch_%s_%s.json' % (p['from'], p['to'])


def dump_patch(p):
    return json.dumps(p, ensure_ascii=False, indent=1)


# ---------------------------------------------------------------- чтение и проверка
def load_patch(src):
    """Прочитать и проверить патч: путь к файлу, текст JSON или dict."""
    if isinstance(src, dict):
        p = copy.deepcopy(src)
    else:
        if isinstance(src, (str, Path)) and not str(src).lstrip().startswith('{'):
            path = Path(src)
            if path.stat().st_size > MAX_PATCH_BYTES:
                raise PatchError('файл патча больше %d МБ' % (MAX_PATCH_BYTES >> 20))
            raw = path.read_bytes().decode('utf-8-sig')
        else:
            raw = src.decode('utf-8-sig') if isinstance(src, bytes) else str(src)
        try:
            p = json.loads(raw)
        except ValueError as e:
            raise PatchError('файл патча повреждён: это не JSON (%s)' % e)
    if not isinstance(p, dict) or p.get('format') != FORMAT:
        raise PatchError('это не патч трекера (нет format=%s)' % FORMAT)
    ver(p.get('from'))
    ver(p.get('to'))
    if ver(p['to']) <= ver(p['from']):
        raise PatchError('в патче версия «до» не новее «от»')
    if p.get('checksum') != checksum(p):
        raise PatchError('контрольная сумма патча не совпала: файл изменён или повреждён при копировании')
    bad = []
    seen = set()
    for e in p.get('files') or []:
        rel = e.get('path') if isinstance(e, dict) else None
        if not isinstance(rel, str) or safe_rel(rel) != rel:
            bad.append('%r: недопустимый путь' % (rel,))
            continue
        if rel in seen:
            bad.append('%s: указан дважды' % rel)
        seen.add(rel)
        if rel == RELEASE_REL or is_protected(rel):
            bad.append('%s: этот файл патч менять не может' % rel)
        op = e.get('op')
        if op not in OPS:
            bad.append('%s: неизвестное действие %r' % (rel, op))
            continue
        olds = e.get('old')
        if op in ('modify', 'delete') and (not isinstance(olds, list) or not olds
                                           or not all(isinstance(s, str) and SHA_RE.match(s) for s in olds)):
            bad.append('%s: нет контрольной суммы «до»' % rel)
        if op in ('add', 'modify') and not (isinstance(e.get('new'), str) and SHA_RE.match(e['new'])):
            bad.append('%s: нет контрольной суммы «после»' % rel)
        if op == 'add' and not ('text' in e or 'b64' in e):
            bad.append('%s: нет содержимого' % rel)
        if op == 'modify' and not ('text' in e or 'b64' in e or isinstance(e.get('hunks'), list)):
            bad.append('%s: нет изменений' % rel)
    if bad:
        raise PatchError('патч %s → %s содержит ошибки' % (p['from'], p['to']), bad)
    return p


def _lf(b):
    """Текстовый файл с CRLF → LF (Git для Windows с core.autocrlf=true)."""
    if b and b'\r\n' in b and b'\0' not in b:
        return b.replace(b'\r\n', b'\n')
    return b


def _known(cur, shas):
    """cur, если sha совпала; иначе cur с LF, если совпала она; иначе cur.

    Разница только в концах строк не считается правкой файла.
    """
    if cur is None or sha256(cur) in shas:
        return cur
    n = _lf(cur)
    return n if n is not cur and sha256(n) in shas else cur


def apply_entry(cur, e):
    """Новое содержимое файла (bytes или None) по записи патча. cur — текущее."""
    op = e['op']
    if cur is not None and op != 'add':
        cur = _known(cur, list(e.get('old') or []) + ([e['new']] if e.get('new') else []))
    elif cur is not None:
        cur = _known(cur, [e['new']])
    if op == 'delete':
        if cur is None:
            return None
        if sha256(cur) not in e['old']:
            raise PatchError('файл отличается от ожидаемого (его меняли после установки версии)')
        return None
    if op == 'add':
        new = _from_content(e)
        if cur is not None and sha256(cur) != e['new']:
            raise PatchError('файл уже есть и отличается от того, что добавляет патч')
    else:
        if cur is None:
            raise PatchError('файла нет, а патч должен его изменить')
        s = sha256(cur)
        if s == e['new']:
            return cur
        if s not in e['old']:
            raise PatchError('файл отличается от ожидаемого (его меняли после установки версии)')
        if 'hunks' in e:
            a = _lines(cur.decode('utf-8'))
            for h in sorted(e['hunks'], key=lambda h: h['at'], reverse=True):
                i = int(h['at']) - 1
                d = list(h.get('del') or [])
                if a[i:i + len(d)] != d:
                    raise PatchError('изменения не ложатся на файл (строка %d)' % (i + 1))
                a[i:i + len(d)] = list(h.get('add') or [])
            new = ''.join(a).encode('utf-8')
        else:
            new = _from_content(e)
    if sha256(new) != e['new']:
        raise PatchError('после применения контрольная сумма не совпала')
    return new


# ---------------------------------------------------------------- версия копии
def read_release(root):
    try:
        d = json.loads(_p(root, RELEASE_REL).read_text(encoding='utf-8'))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def installed_version(root):
    v = str(read_release(root).get('version') or '').strip()
    return v if is_version(v) else None


# ---------------------------------------------------------------- поиск цепочки
def find_chain(cur, patches):
    """Кратчайшая цепочка от cur до самой новой достижимой версии."""
    if not is_version(cur):
        return []
    by_from = {}
    for p in patches:
        key = (p['from'], p['to'])
        for q in by_from.get(p['from'], []):
            if (q['from'], q['to']) == key and q['checksum'] != p['checksum']:
                raise PatchError('в папке два разных патча %s → %s' % key)
        by_from.setdefault(p['from'], []).append(p)
    best = {cur: []}
    queue = [cur]
    while queue:
        v = queue.pop(0)
        for p in sorted(by_from.get(v, []), key=lambda q: ver(q['to']), reverse=True):
            if p['to'] not in best:
                best[p['to']] = best[v] + [p]
                queue.append(p['to'])
    top = max(best, key=ver)
    return best[top]


def scan_folder(folder, since=None):
    """Патчи из папки: (список патчей, список ошибок по файлам).

    since — версия копии: патчи «от» более старой версии не читаются (по имени
    файла), чтобы раз в час не копировать по сети всю историю.
    """
    res, errors = [], []
    folder = Path(folder)
    for f in sorted(folder.glob('tracker_patch_*.json')):
        m = PATCH_RE.match(f.name)
        if not m:
            continue
        if since and is_version(since) and ver(m.group(1)) < ver(since):
            continue
        try:
            p = load_patch(f)
            if (p['from'], p['to']) != m.groups():
                raise PatchError('версии в имени файла и внутри не совпадают')
            p['_file'] = f.name
            p['_size'] = f.stat().st_size
            res.append(p)
        except Exception as e:
            errors.append('%s: %s' % (f.name, e.text() if isinstance(e, PatchError) else e))
    return res, errors


# ---------------------------------------------------------------- план и установка
def plan(root, chain, base=None):
    """Проверить цепочку на файлах копии, ничего не записывая.

    Возвращает (overlay {путь: bytes|None}, steps). Ошибка — PatchError со
    списком всех несовпавших файлов. base — {путь: bytes} содержимое «до»
    вместо файлов на диске (контур: копия уже содержит правки, «до» берётся
    из _update/pristine).
    """
    base = base or {}
    overlay, steps, errors = {}, [], []
    cur = installed_version(root) if (Path(root) / 'core').is_dir() else None
    for k, p in enumerate(chain):
        if k == 0 and cur is not None and p['from'] != cur:
            raise PatchError('патч %s → %s не подходит: установлена версия %s' % (p['from'], p['to'], cur))
        if k and p['from'] != chain[k - 1]['to']:
            raise PatchError('патчи не идут подряд: %s → %s после %s' % (p['from'], p['to'], chain[k - 1]['to']))
        step = {'patch': p, 'before': {}, 'after': {}}
        for e in p['files']:
            rel = e['path']
            old = overlay[rel] if rel in overlay else (base[rel] if rel in base else _read(root, rel))
            try:
                new = apply_entry(old, e)
            except PatchError as x:
                errors.append('%s (%s → %s): %s' % (rel, p['from'], p['to'], x))
                continue
            step['before'].setdefault(rel, old)
            step['after'][rel] = new
            overlay[rel] = new
        steps.append(step)
    if errors:
        raise PatchError('Обновление не подходит к этой копии трекера: файлы отличаются от ожидаемых. '
                         'Нужна установка полного архива версии.', errors)
    return overlay, steps


def _next_release(r, step, when):
    r = copy.deepcopy(r)
    p = step['patch']
    files = set(r.get('files') or [])
    shas = dict(r.get('sha256') or {})
    for rel, new in step['after'].items():
        if rel in DEFERRED:
            continue
        if new is None:
            files.discard(rel)
            shas.pop(rel, None)
        else:
            files.add(rel)
            shas[rel] = sha256(new)
    r['version'] = p['to']
    r['files'] = sorted(files | {RELEASE_REL})
    r['sha256'] = shas
    r['patches'] = list(r.get('patches') or []) + [
        {'from': p['from'], 'to': p['to'], 'installed_at': when, 'checksum': p['checksum']}]
    r['updated_at'] = when
    return r


def _commit(root, writes, release, work):
    """Записать файлы и core/release.json: всё или ничего."""
    root, work = Path(root), Path(work)
    txn, staging = work / 'txn', work / 'staging'
    for d in (txn, staging):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True, exist_ok=True)
    for rel, b in writes.items():
        if b is not None:
            s = _p(staging, rel)
            s.parent.mkdir(parents=True, exist_ok=True)
            s.write_bytes(b)
    rel_path = _p(root, RELEASE_REL)
    rel_old = rel_path.read_bytes() if rel_path.is_file() else None
    done = []
    try:
        for rel in sorted(writes):
            dst = _p(root, rel)
            existed = dst.is_file()
            if existed:
                bk = _p(txn, rel)
                bk.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, bk)
            done.append((rel, existed))
            if writes[rel] is None:
                if existed:
                    _retry(os.remove, dst)
                    _prune_empty_dirs(root, dst.parent)
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                _retry(os.replace, _p(staging, rel), dst)
        if release is not _KEEP:
            _write_json_atomic(rel_path, release)
    except BaseException:
        for rel, existed in reversed(done):
            dst = _p(root, rel)
            try:
                if existed:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(_p(txn, rel), dst)
                elif dst.exists():
                    os.remove(dst)
            except Exception:
                pass
        try:
            if release is not _KEEP:
                if rel_old is None:
                    if rel_path.exists():
                        os.remove(rel_path)
                else:
                    rel_path.write_bytes(rel_old)
        except Exception:
            pass
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(txn, ignore_errors=True)


def _update_pristine(work, changes):
    base = Path(work) / 'pristine'
    for rel, b in changes.items():
        try:
            dst = _p(base, rel)
            if b is None:
                if dst.exists():
                    os.remove(dst)
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(b)
        except Exception:
            pass


def ensure_pristine(root, work=None):
    """Дополнить _update/pristine файлами, которые совпадают с версией по sha256.

    Возвращает число файлов, для которых нетронутой копии нет (их правили).
    """
    root = Path(root)
    work = Path(work) if work else root / '_update'
    shas = read_release(root).get('sha256') or {}
    base = work / 'pristine'
    missing = 0
    for rel, s in shas.items():
        if rel == RELEASE_REL or safe_rel(rel) != rel or is_protected(rel):
            continue
        pb = _read(base, rel)
        if pb is not None and sha256(pb) == s:
            continue
        cur = _known(_read(root, rel), [s])
        if cur is not None and sha256(cur) == s:
            _update_pristine(work, {rel: cur})
        else:
            missing += 1
    return missing


def install(root, chain, work=None, base=None):
    """Установить цепочку патчей. Возвращает сводку; ошибка — PatchError."""
    root = Path(root)
    work = Path(work) if work else root / '_update'
    if not chain:
        raise PatchError('нет патчей для установки')
    r0 = read_release(root)
    if not is_version(r0.get('version')):
        raise PatchError('у этой копии нет номера версии 2.x (core/release.json): нужна установка полного архива')
    overlay, steps = plan(root, chain, base)
    when = now_str()
    hist = work / 'history'
    made = []
    r = r0
    try:
        for st in steps:
            p = st['patch']
            hd = hist / p['to']
            shutil.rmtree(hd, ignore_errors=True)
            (hd / 'files').mkdir(parents=True, exist_ok=True)
            made.append(hd)
            missing = []
            for rel, old in st['before'].items():
                if old is None:
                    missing.append(rel)
                else:
                    f = _p(hd / 'files', rel)
                    f.parent.mkdir(parents=True, exist_ok=True)
                    f.write_bytes(old)
            r_next = _next_release(r, st, when)
            undo = {'from': p['from'], 'to': p['to'], 'installed_at': when,
                    'notes': p.get('notes') or [],
                    'before_missing': sorted(missing),
                    'after_sha': {rel: (sha256(b) if b is not None else None) for rel, b in st['after'].items()},
                    'release_before': r}
            _write_json_atomic(hd / 'undo.json', undo)
            r = r_next
        writes = {rel: b for rel, b in overlay.items() if rel not in DEFERRED}
        _commit(root, writes, r, work)
    except BaseException:
        for hd in made:
            shutil.rmtree(hd, ignore_errors=True)
        raise
    deferred = []
    for rel, b in overlay.items():
        if rel in DEFERRED and b is not None and _read(root, rel) != b:
            work.mkdir(parents=True, exist_ok=True)
            (work / (Path(rel).name + '.new')).write_bytes(b)
            deferred.append(rel)
    _update_pristine(work, {k: v for k, v in overlay.items() if k not in DEFERRED})
    return {'from': chain[0]['from'], 'to': chain[-1]['to'], 'steps': [s['patch']['to'] for s in steps],
            'changed': sorted(k for k, v in overlay.items() if v is not None and k not in DEFERRED),
            'deleted': sorted(k for k, v in overlay.items() if v is None),
            'deferred': deferred}


def history(root, work=None):
    """Установленные патчи, от последнего к первому, для которых есть откат."""
    root = Path(root)
    work = Path(work) if work else root / '_update'
    res = []
    for p in reversed(read_release(root).get('patches') or []):
        hd = work / 'history' / str(p.get('to'))
        res.append(dict(p, can_undo=(hd / 'undo.json').is_file()))
    return res


def rollback_last(root, work=None, force=False):
    """Откатить последний установленный патч. Возвращает (было, стало)."""
    root = Path(root)
    work = Path(work) if work else root / '_update'
    v = installed_version(root)
    if not v:
        raise PatchError('у этой копии нет номера версии 2.x')
    hd = work / 'history' / v
    try:
        u = json.loads((hd / 'undo.json').read_text(encoding='utf-8'))
    except Exception:
        raise PatchError('для версии %s нет данных отката: она установлена полным архивом' % v)
    mism = []
    for rel, s in u['after_sha'].items():
        if rel in DEFERRED:
            continue
        b = _read(root, rel)
        if (sha256(b) if b is not None else None) != s:
            mism.append('%s: изменён после установки патча' % rel)
    if mism and not force:
        raise PatchError('Откат не выполнен: файлы меняли после установки %s.' % v, mism)
    writes = {}
    for rel in u['after_sha']:
        if rel in DEFERRED:
            continue
        if rel in u['before_missing']:
            writes[rel] = None
        else:
            writes[rel] = _p(hd / 'files', rel).read_bytes()
    _commit(root, writes, u['release_before'], work)
    shutil.rmtree(hd, ignore_errors=True)
    _update_pristine(work, writes)
    return v, u['from']


def rollback_to_stable(root, work=None):
    """Откатывать патчи, пока версия не станет стабильной (x.y.0)."""
    done = []
    while True:
        v = installed_version(root)
        if not v or is_stable(v):
            return done
        done.append(rollback_last(root, work))


def apply_to_tree(root, p):
    """Применить один патч к дереву без release.json (репозиторий разработчика)."""
    import tempfile
    overlay, _ = plan(root, [p])
    work = Path(tempfile.mkdtemp(prefix='tracker_patch_'))
    try:
        _commit(root, overlay, _KEEP, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return sorted(overlay)


def check(root, folder):
    """Есть ли обновление в папке: dict для уведомления и START.bat."""
    cur = installed_version(root)
    res = {'current': cur, 'latest': cur, 'chain': [], 'errors': [], 'fits': None, 'problems': []}
    if not cur:
        return res
    try:
        patches, res['errors'] = scan_folder(folder, since=cur)
        chain = find_chain(cur, patches)
    except PatchError as e:
        res['errors'].append(e.text())
        return res
    except OSError as e:
        res['errors'].append('папка обновлений недоступна: %s' % e)
        return res
    if not chain:
        return res
    res['latest'] = chain[-1]['to']
    res['chain'] = [{'from': p['from'], 'to': p['to'], 'notes': p.get('notes') or [],
                     'created_at': p.get('created_at'), 'file': p.get('_file'), 'size': p.get('_size')}
                    for p in chain]
    try:
        plan(root, chain)
        res['fits'] = True
    except PatchError as e:
        res['fits'] = False
        res['problems'] = e.details or [str(e)]
    res['_chain'] = chain
    return res
