# -*- coding: utf-8 -*-
"""Патчи 2.x (core/patches.py, core/release/make_patch.py): сборка, проверка,
установка цепочкой «всё или ничего», отказ при изменённом файле, откат
последнего патча и до стабильной версии, защита путей, ручной патч из
контура, сборка из git. Без приложения и БД."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import patches as pt  # noqa: E402

V0 = {
    'core/run.py': b'print("run")\n',
    'core/app.py': ''.join('line %d\n' % i for i in range(200)).encode(),
    'core/static/a.js': 'var a = 1;\r\nvar b = "Привет";\r\n'.encode('utf-8'),
    'core/static/logo.png': bytes(range(256)),
    'core/old.py': b'old = True\n',
    'START.bat': b'@echo off\r\n',
}


def make_copy(root, files, version):
    root = Path(root)
    for rel, b in files.items():
        p = root.joinpath(*rel.split('/'))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b)
    (root / 'core' / 'config.json').write_text('{"db_path": "x.db"}', encoding='utf-8')
    (root / 'core' / 'x.db').write_bytes(b'DB')
    rel = {'version': version, 'files': sorted(list(files) + [pt.RELEASE_REL]),
           'sha256': {k: pt.sha256(v) for k, v in files.items()}}
    (root / 'core' / 'release.json').write_text(json.dumps(rel), encoding='utf-8')
    return root


def snapshot(root):
    root = Path(root)
    out = {}
    for p in sorted(root.rglob('*')):
        rel = p.relative_to(root).as_posix()
        if p.is_file() and not rel.startswith('_update/') and rel != pt.RELEASE_REL:
            out[rel] = p.read_bytes()
    return out


def v1_files():
    f = dict(V0)
    f['core/app.py'] = f['core/app.py'].replace(b'line 50\n', b'line 50 changed\n') + b'tail\n'
    f['core/static/a.js'] = 'var a = 2;\r\nvar b = "Привет, мир";\r\n'.encode('utf-8')
    f['core/static/logo.png'] = bytes(range(255, -1, -1))
    f['core/new_mod.py'] = 'X = "новый"\n'.encode('utf-8')
    del f['core/old.py']
    f['START.bat'] = b'@echo off\r\nrem v1\r\n'
    return f


def v2_files():
    f = v1_files()
    f['core/run.py'] = b'print("run 2")\n'
    return f


def P(a, b, old, new, **kw):
    return pt.load_patch(pt.dump_patch(pt.build_patch(a, b, old, new, **kw)))


def test_build_is_small_and_roundtrips(tmp_path):
    p = P('2.0.0', '2.0.1', V0, v1_files(), notes=['правка'])
    ops = {e['path']: e for e in p['files']}
    assert ops['core/app.py']['op'] == 'modify' and 'hunks' in ops['core/app.py']
    assert ops['core/static/logo.png'].get('b64')
    assert ops['core/old.py']['op'] == 'delete' and ops['core/new_mod.py']['op'] == 'add'
    assert len(pt.dump_patch(p)) < 3000
    root = make_copy(tmp_path / 'c', V0, '2.0.0')
    res = pt.install(root, [p])
    assert res['to'] == '2.0.1' and res['deferred'] == ['START.bat']
    snap = snapshot(root)
    exp = dict(v1_files())
    exp['START.bat'] = V0['START.bat']            # START.bat не меняется на лету
    exp['core/config.json'] = b'{"db_path": "x.db"}'
    exp['core/x.db'] = b'DB'
    assert snap == exp
    assert (root / '_update' / 'START.bat.new').read_bytes() == v1_files()['START.bat']
    r = pt.read_release(root)
    assert r['version'] == '2.0.1' and 'core/old.py' not in r['files'] and 'core/new_mod.py' in r['files']
    assert r['sha256']['core/app.py'] == pt.sha256(v1_files()['core/app.py'])
    assert (root / '_update' / 'pristine' / 'core' / 'app.py').read_bytes() == v1_files()['core/app.py']


def test_mismatch_refuses_and_changes_nothing(tmp_path):
    p = P('2.0.0', '2.0.1', V0, v1_files())
    root = make_copy(tmp_path / 'c', V0, '2.0.0')
    (root / 'core' / 'app.py').write_bytes(V0['core/app.py'] + b'# local edit\n')
    before = snapshot(root)
    with pytest.raises(pt.PatchError) as ei:
        pt.install(root, [p])
    assert any('core/app.py' in d for d in ei.value.details)
    assert snapshot(root) == before and pt.installed_version(root) == '2.0.0'
    assert not (root / '_update' / 'history' / '2.0.1').exists()
    c = pt.check(root, tmp_path)
    assert c['fits'] is None or c['chain'] == []


def test_chain_all_or_nothing(tmp_path):
    p1 = P('2.0.0', '2.0.1', V0, v1_files())
    v2 = v2_files()
    p2 = P('2.0.1', '2.0.2', v1_files(), v2)
    share = tmp_path / 'share'
    share.mkdir()
    for p in (p1, p2):
        (share / pt.patch_name(p)).write_text(pt.dump_patch(p), encoding='utf-8')
    root = make_copy(tmp_path / 'c', V0, '2.0.0')
    c = pt.check(root, share)
    assert c['latest'] == '2.0.2' and c['fits'] is True and [x['to'] for x in c['chain']] == ['2.0.1', '2.0.2']
    # второй патч не ложится (run.py изменён) — первый тоже не ставится
    (root / 'core' / 'run.py').write_bytes(b'print("local")\n')
    before = snapshot(root)
    with pytest.raises(pt.PatchError):
        pt.install(root, c['_chain'])
    assert snapshot(root) == before and pt.installed_version(root) == '2.0.0'
    (root / 'core' / 'run.py').write_bytes(V0['core/run.py'])
    pt.install(root, pt.check(root, share)['_chain'])
    assert pt.installed_version(root) == '2.0.2'
    assert snapshot(root)['core/run.py'] == v2['core/run.py']
    assert pt.check(root, share)['chain'] == []        # повторно ставить нечего


def test_rollback_last_and_to_stable(tmp_path):
    p1 = P('2.0.0', '2.0.1', V0, v1_files())
    p2 = P('2.0.1', '2.0.2', v1_files(), v2_files())
    root = make_copy(tmp_path / 'c', V0, '2.0.0')
    s0 = snapshot(root)
    pt.install(root, [p1])
    s1 = snapshot(root)
    pt.install(root, [p2])
    assert [h['to'] for h in pt.history(root)] == ['2.0.2', '2.0.1']
    assert pt.rollback_last(root) == ('2.0.2', '2.0.1')
    assert snapshot(root) == s1 and pt.installed_version(root) == '2.0.1'
    pt.install(root, [p2])
    assert pt.rollback_to_stable(root) == [('2.0.2', '2.0.1'), ('2.0.1', '2.0.0')]
    assert snapshot(root) == s0 and pt.installed_version(root) == '2.0.0'
    r = pt.read_release(root)
    assert r['sha256']['core/app.py'] == pt.sha256(V0['core/app.py']) and not r.get('patches')
    with pytest.raises(pt.PatchError):
        pt.rollback_last(root)                          # 2.0.0 ставилась архивом


def test_rollback_refuses_after_local_edit(tmp_path):
    p1 = P('2.0.0', '2.0.1', V0, v1_files())
    root = make_copy(tmp_path / 'c', V0, '2.0.0')
    pt.install(root, [p1])
    (root / 'core' / 'app.py').write_bytes(b'edited\n')
    with pytest.raises(pt.PatchError) as ei:
        pt.rollback_last(root)
    assert ei.value.details and pt.installed_version(root) == '2.0.1'


def test_crash_during_write_restores_everything(tmp_path, monkeypatch):
    p1 = P('2.0.0', '2.0.1', V0, v1_files())
    root = make_copy(tmp_path / 'c', V0, '2.0.0')
    before = snapshot(root)
    real = os.replace
    calls = {'n': 0}

    def flaky(a, b):
        calls['n'] += 1
        if calls['n'] == 3:
            raise OSError('диск отключился')
        return real(a, b)
    monkeypatch.setattr(pt.os, 'replace', flaky)
    with pytest.raises(OSError):
        pt.install(root, [p1])
    monkeypatch.setattr(pt.os, 'replace', real)
    assert snapshot(root) == before and pt.installed_version(root) == '2.0.0'
    assert not (root / '_update' / 'history' / '2.0.1').exists()
    pt.install(root, [p1])
    assert pt.installed_version(root) == '2.0.1'


def test_tampered_or_bad_patches_rejected(tmp_path):
    p = pt.build_patch('2.0.0', '2.0.1', V0, v1_files())
    raw = pt.dump_patch(p)
    with pytest.raises(pt.PatchError, match='контрольная сумма'):
        pt.load_patch(raw.replace('line 50 changed', 'line 50 hacked'))
    for path in ('core/config.json', '../evil.py', 'core/x.db', 'C:/w.py', 'runtime/a.py', 'core/release.json'):
        q = pt.build_patch('2.0.0', '2.0.1', {}, {'core/ok.py': b'x'})
        q['files'][0]['path'] = path
        q['checksum'] = pt.checksum(q)
        with pytest.raises(pt.PatchError):
            pt.load_patch(q)
    with pytest.raises(pt.PatchError):
        pt.build_patch('2.0.1', '2.0.1', V0, V0)
    with pytest.raises(pt.PatchError):
        pt.load_patch('{"format": "x"}')
    # патч в другой кодировке строк (CRLF при пересылке) не проходит контрольную сумму
    with pytest.raises(pt.PatchError):
        pt.load_patch(raw.replace('\\r\\n', '\\n'))
    root = make_copy(tmp_path / 'c', V0, '2.0.1')
    with pytest.raises(pt.PatchError, match='установлена версия 2.0.1'):
        pt.install(root, [pt.load_patch(raw)])


def test_find_chain_and_scan(tmp_path):
    p1 = P('2.0.0', '2.0.1', V0, v1_files())
    p2 = P('2.0.1', '2.0.2', v1_files(), v2_files())
    big = P('2.0.0', '2.1.0', V0, v2_files(), kind='cumulative')
    assert [p['to'] for p in pt.find_chain('2.0.0', [p1, p2])] == ['2.0.1', '2.0.2']
    assert [p['to'] for p in pt.find_chain('2.0.0', [p1, p2, big])] == ['2.1.0']
    assert [p['to'] for p in pt.find_chain('2.0.1', [p1, p2, big])] == ['2.0.2']
    assert pt.find_chain('1.0.26', [p1]) == [] and pt.find_chain(None, [p1]) == []
    other = P('2.0.1', '2.0.2', v1_files(), V0)
    with pytest.raises(pt.PatchError, match='два разных'):
        pt.find_chain('2.0.1', [p2, other])
    share = tmp_path / 's'
    share.mkdir()
    (share / pt.patch_name(p1)).write_text(pt.dump_patch(p1), encoding='utf-8')
    (share / 'tracker_patch_2.0.1_2.0.2.json').write_text('{oops', encoding='utf-8')
    (share / 'tracker_patch_2.0.5_2.0.6.json').write_text(pt.dump_patch(p1), encoding='utf-8')
    got, errs = pt.scan_folder(share)
    assert [p['to'] for p in got] == ['2.0.1'] and len(errs) == 2
    assert pt.is_stable('2.1.0') and not pt.is_stable('2.0.3') and pt.next_patch_version('2.0.9') == '2.0.10'


def test_no_release_means_no_updates(tmp_path):
    root = tmp_path / 'git_copy'
    (root / 'core').mkdir(parents=True)
    c = pt.check(root, tmp_path)
    assert c['current'] is None and c['chain'] == []
    with pytest.raises(pt.PatchError):
        pt.install(root, [P('2.0.0', '2.0.1', V0, v1_files())])


# ---------------------------------------------------------------- make_patch.py
def _tool_tree(dst):
    """Минимальный трекер с настоящими core/patches.py, self_update.py и make_patch.py."""
    for rel in ('core/patches.py', 'core/self_update.py', 'core/release/build_release.py',
                'core/release/make_patch.py'):
        p = dst.joinpath(*rel.split('/'))
        p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(CORE.parent.joinpath(*rel.split('/')), p)
    for rel, b in V0.items():
        p = dst.joinpath(*rel.split('/'))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b)
    return dst


def _run(cwd, *args):
    p = subprocess.run([sys.executable] + list(args), cwd=str(cwd), capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    return p.stdout


@pytest.mark.skipif(shutil.which('git') is None, reason='нужен git')
def test_make_patch_from_git_and_install(tmp_path):
    repo = _tool_tree(tmp_path / 'repo')
    g = lambda *a: subprocess.run(['git', '-c', 'user.email=t@t', '-c', 'user.name=t'] + list(a),
                                  cwd=str(repo), check=True, capture_output=True)
    (repo / '.gitattributes').write_text('* -text\n', encoding='utf-8')
    g('init', '-q')
    g('add', '-A')
    g('commit', '-qm', 'base')
    g('tag', 'v2.0.0')
    client = tmp_path / 'client'
    shutil.copytree(repo, client, ignore=shutil.ignore_patterns('.git'))
    files0 = {p.relative_to(client).as_posix(): p.read_bytes() for p in client.rglob('*') if p.is_file()}
    make_copy(client, files0, '2.0.0')
    (repo / 'core' / 'app.py').write_bytes(v1_files()['core/app.py'])
    (repo / 'core' / 'new_mod.py').write_bytes(v1_files()['core/new_mod.py'])
    # служебный файл Git в патч не попадает: в копиях пользователей его может не быть
    (repo / '.gitattributes').write_text('* text=auto eol=lf\n', encoding='utf-8')
    (client / '.gitattributes').unlink()
    g('rm', '-q', 'core/old.py')
    g('add', '-A')
    g('commit', '-qm', 'Карта: новая кнопка')
    out = _run(repo, 'core/release/make_patch.py', '--git', 'v2.0.0', '--out', str(tmp_path / 'out'))
    assert 'Патч 2.0.0 → 2.0.1' in out
    f = tmp_path / 'out' / 'tracker_patch_2.0.0_2.0.1.json'
    p = pt.load_patch(f)
    assert p['notes'] == ['Карта: новая кнопка'] and {e['path'] for e in p['files']} == {
        'core/app.py', 'core/new_mod.py', 'core/old.py'}
    pt.install(client, [p])
    assert (client / 'core' / 'app.py').read_bytes() == v1_files()['core/app.py']
    assert not (client / 'core' / 'old.py').exists()
    # ручной патч из контура: правка в копии клиента → make_patch → --apply в репо
    pt.ensure_pristine(client)
    (client / 'core' / 'run.py').write_bytes(b'print("contour")\n')
    out = _run(client, 'core/release/make_patch.py', '--notes', 'правка в контуре', '--install',
               '--out', str(tmp_path / 'out2'))
    assert 'Патч 2.0.1 → 2.0.2' in out and pt.installed_version(client) == '2.0.2'
    f2 = tmp_path / 'out2' / 'tracker_patch_2.0.1_2.0.2.json'
    assert [e['path'] for e in pt.load_patch(f2)['files']] == ['core/run.py']
    assert pt.rollback_last(client) == ('2.0.2', '2.0.1')
    assert (client / 'core' / 'run.py').read_bytes() == V0['core/run.py']
    _run(repo, 'core/release/make_patch.py', '--apply', str(f2))
    assert (repo / 'core' / 'run.py').read_bytes() == b'print("contour")\n'


def test_crlf_checkout_is_not_a_local_edit(tmp_path):
    """Git для Windows (core.autocrlf=true) выложил текстовые файлы с CRLF:
    патч всё равно ставится, файлы получают LF как в версии."""
    p = P('2.0.0', '2.0.1', V0, v1_files())
    root = make_copy(tmp_path / 'c', V0, '2.0.0')
    (root / 'core' / 'app.py').write_bytes(V0['core/app.py'].replace(b'\n', b'\r\n'))
    (root / 'core' / 'run.py').write_bytes(V0['core/run.py'].replace(b'\n', b'\r\n'))
    (root / 'core' / 'old.py').write_bytes(V0['core/old.py'].replace(b'\n', b'\r\n'))
    assert pt.ensure_pristine(root) == 0
    res = pt.install(root, [p])
    assert res['to'] == '2.0.1'
    assert (root / 'core' / 'app.py').read_bytes() == v1_files()['core/app.py']
    assert not (root / 'core' / 'old.py').exists()
    # бинарный файл и настоящая правка по-прежнему не прощаются
    root2 = make_copy(tmp_path / 'd', V0, '2.0.0')
    (root2 / 'core' / 'app.py').write_bytes((V0['core/app.py'] + b'# edit\n').replace(b'\n', b'\r\n'))
    with pytest.raises(pt.PatchError):
        pt.install(root2, [p])
    assert pt._lf(bytes([13, 10, 0])) == bytes([13, 10, 0])
