# -*- coding: utf-8 -*-
"""updates_web.py — обновления в окне трекера (core/SPEC.md, «Обновления»).

Автоустановки нет. Страница трекера раз в час спрашивает GET /api/app/updates:
сервер смотрит папку обновлений (та же, что у полного архива: config.json →
auto_update.share_path, иначе <папка общей БД>\release) и отвечает, есть ли
патч новее установленной версии. Пользователь видит плашку и ставит патч
кнопкой «Установить»: core/patches.py проверяет каждый файл по sha256 и пишет
всё или ничего. Затем сервер завершается с кодом TRACKER_RESTART_CODE, и
START.bat запускает его заново уже с новыми файлами; страница ждёт новую
версию и перезагружается.

- Ставить патч может любой вошедший пользователь, включая гостя: это его
  собственная копия трекера, общую БД установка не трогает.
- Откат («последний патч» / «до стабильной x.y.0») — только с правом
  action.updater.apply. После отката отметка app.min_version в БД снижается до
  новой версии этой копии, иначе её собственные правки блокировались бы.
- Полный архив (патч не подошёл или новый релиз без патча): кнопка кладёт
  _update/install_full.flag и перезапускает трекер; START.bat перед запуском
  сервера вызывает self_update.py --flag, тот копирует архив с полосой
  прогресса.
"""
import json
import os
import threading
import time
from pathlib import Path

import patches as P
import self_update as SU

CHECK_TTL = 60                      # с: кеш ответа для нескольких вкладок
RESTART_ENV = 'TRACKER_RESTART_CODE'  # задаёт START.bat (75)
FULL_FLAG = 'install_full.flag'
API = '/api/app/updates'
GUEST_OK_PATHS = (API + '/install', API + '/full')


def _err(msg, status=400, **kw):
    from flask import jsonify
    d = {'success': False, 'error': msg}
    d.update(kw)
    return jsonify(d), status


def register(app, db, *, root, release_version, audit=None):
    from flask import jsonify, request
    from auth import current_user, login_required, user_has

    st = {'at': 0.0, 'res': None, 'key': None}
    lock = threading.Lock()

    def _root():
        return Path(app.config.get('UPDATE_ROOT') or root)

    def _work():
        return _root() / '_update'

    def _folder():
        f = app.config.get('UPDATE_FOLDER')
        if f:
            return Path(f)
        try:
            cfg = json.loads((_root() / 'core' / 'config.json').read_text(encoding='utf-8'))
        except Exception:
            cfg = {}
        try:
            return SU.resolve_share(cfg)
        except Exception:
            return None

    def _can_restart():
        return bool(app.config.get('UPDATE_RESTART_CODE') or os.environ.get(RESTART_ENV))

    def _restart():
        """Перезапуск через START.bat. False — запуск не из START.bat 2.x."""
        code = app.config.get('UPDATE_RESTART_CODE') or os.environ.get(RESTART_ENV)
        if not code:
            return False
        if app.config.get('TESTING'):
            app.config['UPDATE_RESTARTS'] = app.config.get('UPDATE_RESTARTS', 0) + 1
            return True
        t = threading.Timer(1.2, lambda: os._exit(int(code)))
        t.daemon = True
        t.start()
        return True

    def _audit(u, act, eid, det):
        if audit:
            try:
                audit(u, act, eid, det)
            except Exception:
                pass

    def _full_release(folder, cur, reach):
        """Полный архив в папке новее, чем доступно патчами: dict или None."""
        try:
            m = SU.read_manifest(folder)
        except Exception:
            return None
        v = str(m.get('version') or '')
        if not P.is_version(v):
            return None
        if cur and P.ver(v) <= P.ver(cur):
            return None
        if reach and P.ver(v) <= P.ver(reach):
            return None
        return {'version': v, 'notes': m.get('notes') or '', 'size': m.get('size'),
                'built_at': m.get('built_at') or m.get('created_at') or ''}

    def _compute():
        r = _root()
        cur = P.installed_version(r)
        folder = _folder()
        res = {'version': cur, 'running_version': release_version or None,
               'stable': bool(cur and P.is_stable(cur)), 'dev': (r / '.git').exists(),
               'folder': str(folder) if folder else '', 'latest': cur, 'chain': [],
               'fits': None, 'problems': [], 'errors': [], 'full': None,
               'can_restart': _can_restart(), 'checked_at': P.now_str(),
               'start_bat_new': (_work() / 'START.bat.new').is_file(),
               'full_pending': (_work() / FULL_FLAG).is_file()}
        res['restart_pending'] = bool(cur and release_version and P.is_version(release_version)
                                      and cur != release_version)
        if not folder:
            res['errors'].append('Папка обновлений не задана: укажите её в Админ-панели '
                                 '(«Папка обновлений») или в config.json → auto_update.share_path.')
            return res, None
        if not cur:
            res['full'] = _full_release(folder, None, None)
            return res, None
        c = P.check(r, folder)
        chain = c.pop('_chain', None)
        res.update({k: c[k] for k in ('latest', 'chain', 'fits', 'problems', 'errors')})
        reach = res['latest'] if (res['chain'] and res['fits']) else cur
        res['full'] = _full_release(folder, cur, reach)
        return res, chain

    def _get(fresh=False):
        now = time.time()
        if not fresh and st['res'] is not None and now - st['at'] < CHECK_TTL:
            return st['res'], st['key']
        res, chain = _compute()
        st.update(at=now, res=res, key=chain)
        return res, chain

    def _invalidate():
        st.update(at=0.0, res=None, key=None)

    def _public(res, u):
        d = {k: v for k, v in res.items() if not k.startswith('_')}
        d['can_rollback'] = bool(u and user_has(db, u, 'action.updater.apply'))
        if d['can_rollback']:
            try:
                d['history'] = P.history(_root(), _work())
            except Exception:
                d['history'] = []
        try:
            mv = db.get_setting('app.min_version')
        except Exception:
            mv = None
        d['min_version'] = mv
        rv = release_version
        d['outdated'] = bool(mv and rv and P.is_version(rv) and P.is_version(mv) and P.ver(rv) < P.ver(mv))
        return d

    # Если копия уже 2.x — нетронутые файлы версии для make_patch.bat в контуре.
    if P.installed_version(_root()) and not app.config.get('TESTING'):
        def _pristine():
            try:
                P.ensure_pristine(_root(), _work())
            except Exception as e:
                print('[updates] pristine: %s' % e)
        threading.Thread(target=_pristine, daemon=True).start()

    @app.route(API, methods=['GET'])
    @login_required
    def api_app_updates():
        u = current_user(db)
        try:
            res, _ = _get(fresh=request.args.get('fresh') == '1')
        except Exception as e:
            return _err('Не удалось проверить обновления: %s' % e, 500)
        d = _public(res, u)
        d['success'] = True
        return jsonify(d)

    @app.route(API + '/install', methods=['POST'])
    @login_required
    def api_app_updates_install():
        u = current_user(db)
        body = request.get_json(silent=True) or {}
        if not lock.acquire(blocking=False):
            return _err('Обновление уже устанавливается', 409)
        try:
            res, chain = _get(fresh=True)
            if not chain:
                return _err('Новых обновлений нет', 409, code='no_update')
            want = str(body.get('to') or '')
            if want and want != res['latest']:
                return _err('Список обновлений изменился: откройте окно обновлений заново', 409,
                            code='changed', latest=res['latest'])
            try:
                out = P.install(_root(), chain, _work())
            except P.PatchError as e:
                return _err(str(e), 409, code='not_fits', problems=e.details or [])
            except Exception as e:
                return _err('Обновление не установлено, файлы не изменены: %s' % e, 500)
            _audit(u, 'install', out['to'], {'from': out['from'], 'to': out['to'], 'steps': out['steps'],
                                             'changed': len(out['changed']), 'deleted': len(out['deleted'])})
            _invalidate()
            restart = _restart()
            return jsonify({'success': True, 'from': out['from'], 'to': out['to'], 'steps': out['steps'],
                            'changed': len(out['changed']), 'deleted': len(out['deleted']),
                            'deferred': out['deferred'], 'restart': restart})
        finally:
            lock.release()

    @app.route(API + '/rollback', methods=['POST'])
    @login_required
    def api_app_updates_rollback():
        u = current_user(db)
        if not user_has(db, u, 'action.updater.apply'):
            return _err('Откатывать обновления может только администратор', 403, code='forbidden')
        mode = str((request.get_json(silent=True) or {}).get('mode') or 'last')
        if not lock.acquire(blocking=False):
            return _err('Обновление уже устанавливается', 409)
        try:
            was = P.installed_version(_root())
            try:
                if mode == 'stable':
                    done = P.rollback_to_stable(_root(), _work())
                    if not done:
                        return _err('Установлена стабильная версия, откатывать нечего', 409)
                else:
                    done = [P.rollback_last(_root(), _work())]
            except P.PatchError as e:
                return _err(str(e), 409, problems=e.details or [])
            now = P.installed_version(_root())
            try:
                mv = db.get_setting('app.min_version')
                if now and (not mv or not P.is_version(mv) or P.ver(mv) > P.ver(now)):
                    db.set_setting('app.min_version', now)
            except Exception:
                pass
            _audit(u, 'rollback', now, {'from': was, 'to': now, 'mode': mode})
            _invalidate()
            restart = _restart()
            return jsonify({'success': True, 'from': was, 'to': now, 'restart': restart})
        finally:
            lock.release()

    @app.route(API + '/full', methods=['POST'])
    @login_required
    def api_app_updates_full():
        u = current_user(db)
        res, _ = _get(fresh=True)
        if not res.get('full'):
            return _err('В папке обновлений нет полного архива новее установленной версии', 409)
        if res.get('dev'):
            return _err('Это рабочая копия из git: полный архив на неё не ставится', 409)
        if not _can_restart():
            return _err('Закройте окно трекера (консоль) и запустите START.bat: полный архив '
                        'ставится при запуске', 409, code='no_restart')
        w = _work()
        w.mkdir(parents=True, exist_ok=True)
        (w / FULL_FLAG).write_text(res['full']['version'], encoding='utf-8')
        _audit(u, 'install_full', res['full']['version'], {'from': res.get('version')})
        _invalidate()
        _restart()
        return jsonify({'success': True, 'to': res['full']['version'], 'restart': True})

    return {'invalidate': _invalidate}
