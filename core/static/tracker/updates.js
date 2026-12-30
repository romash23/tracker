/* updates.js — уведомление об обновлениях и окно «Обновления» (core/SPEC.md, «Обновления»).
 * Раз в час GET /api/app/updates. Есть патч — точка на значке версии и плашка «Доступно обновление».
 * «Установить» → POST /api/app/updates/install → сервер перезапускается через START.bat → страница
 * ждёт новую версию и перезагружается. Автоустановки нет.
 * Копия старее общей БД (outdated) — правки блокирует сервер (409), здесь только кнопка «Обновить». */
(function () {
    'use strict';
    if (window.__trkUpdatesInit) return;
    window.__trkUpdatesInit = true;

    var API = '/api/app/updates';
    var HOUR = 60 * 60 * 1000;
    var DISMISS_KEY = 'updates.bar.hide';
    var U = { data: null, busy: false };

    function csrf() {
        if (window.REESTR_CSRF) return window.REESTR_CSRF;
        var m = document.querySelector('meta[name="csrf-token"]');
        return m ? m.getAttribute('content') : '';
    }
    function api(url, opt) {
        opt = Object.assign({ credentials: 'same-origin', cache: 'no-store' }, opt || {});
        opt.headers = Object.assign({}, opt.headers || {});
        if (opt.method && opt.method !== 'GET') {
            opt.headers['X-CSRF-Token'] = csrf();
            opt.headers['Content-Type'] = 'application/json';
        }
        return fetch(url, opt).then(function (r) {
            return r.text().then(function (t) {
                var j = null; try { j = JSON.parse(t); } catch (e) {}
                if (!r.ok || !j || j.success === false) {
                    var m = (j && j.error) || ('HTTP ' + r.status);
                    if (m === 'csrf') m = 'Сессия устарела — обновите страницу (F5)';
                    var err = new Error(m); err.data = j; throw err;
                }
                return j;
            });
        });
    }
    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }
    function notify(msg, kind) {
        if (typeof window.trkNotify === 'function') { try { window.trkNotify(msg, kind); return; } catch (e) {} }
        try { console.log('[updates]', msg); } catch (e) {}
    }
    function hasUpdate(d) { return !!(d && d.chain && d.chain.length); }
    function fullOnly(d) { return !!(d && d.full && (!hasUpdate(d) || d.fits === false)); }

    /* ---------- значок версии в шапке ---------- */
    function ensureBadge() {
        if (document.getElementById('trkVersionBadge')) return;
        var header = document.querySelector('.tracker-header');
        if (!header) return;
        var a = document.createElement('button');
        a.type = 'button';
        a.id = 'trkVersionBadge';
        a.className = 'theme-toggle-btn trk-version-badge';
        a.title = 'Версия трекера и обновления';
        a.innerHTML = '<span class="tvb-ico">📦</span><span class="tvb-ver" id="trkVersionNum">—</span>'
            + '<span class="tvb-dot" id="trkVersionDot" style="display:none;"></span>';
        a.addEventListener('click', function () { openModal(); });
        var userMenu = header.querySelector('.user-menu');
        if (userMenu) header.insertBefore(a, userMenu); else header.appendChild(a);
        if (U.data) paintBadge(U.data);
    }
    function paintBadge(d) {
        var b = document.getElementById('trkVersionBadge');
        if (!b) return;
        var v = document.getElementById('trkVersionNum');
        var dot = document.getElementById('trkVersionDot');
        var up = hasUpdate(d) || fullOnly(d);
        if (v) v.textContent = d.version ? 'v' + d.version : 'без версии';
        if (dot) dot.style.display = up ? '' : 'none';
        b.classList.toggle('has-update', up);
        b.classList.toggle('has-gaps', !!d.outdated);
        b.title = up ? ('Доступно обновление ' + (hasUpdate(d) ? d.latest : d.full.version) + '. Установлена ' + (d.version || '—'))
                     : ('Версия трекера: ' + (d.version || 'без номера 2.x') + '. Обновления');
    }

    /* ---------- плашка ---------- */
    function paintBar(d) {
        var bar = document.getElementById('trkUpdBar');
        var target = hasUpdate(d) ? d.latest : (fullOnly(d) ? d.full.version : '');
        var hidden = false;
        try { hidden = target && localStorage.getItem(DISMISS_KEY) === target; } catch (e) {}
        if (!target || hidden || d.outdated || document.getElementById('trkOutdated')) {
            if (bar) bar.remove();
            return;
        }
        if (!bar) {
            bar = document.createElement('div');
            bar.id = 'trkUpdBar';
            bar.setAttribute('role', 'status');
            document.body.insertBefore(bar, document.body.firstChild);
        }
        bar.innerHTML = '<span class="upd-bar-ico">⬆</span><span class="upd-bar-text">Доступно обновление трекера <b>'
            + esc(target) + '</b> · у вас ' + esc(d.version || '—') + '</span>'
            + '<button type="button" class="upd-bar-btn" id="trkUpdBarOpen">Что нового и установить</button>'
            + '<button type="button" class="upd-bar-x" id="trkUpdBarHide" title="Скрыть до следующего обновления" aria-label="Скрыть">×</button>';
        bar.querySelector('#trkUpdBarOpen').onclick = function () { openModal(); };
        bar.querySelector('#trkUpdBarHide').onclick = function () {
            try { localStorage.setItem(DISMISS_KEY, target); } catch (e) {}
            bar.remove();
        };
    }
    function wireOutdated() {
        var b = document.getElementById('trkOutdatedBtn');
        if (b && !b._updHooked) { b._updHooked = true; b.addEventListener('click', function () { openModal(); }); }
    }
    function paintOutdated(d) {
        if (!d.outdated) return;
        if (!document.getElementById('trkOutdated')) {
            var el = document.createElement('div');
            el.id = 'trkOutdated';
            el.setAttribute('role', 'alert');
            el.className = 'upd-outdated';
            el.innerHTML = 'Чтобы внести изменения, обновите Трекер до актуальной версии ('
                + esc(d.min_version) + ', у вас ' + esc(d.running_version || d.version || '—') + '). '
                + '<button type="button" id="trkOutdatedBtn">Обновить</button>';
            document.body.insertBefore(el, document.body.firstChild);
        }
        wireOutdated();
        var bar = document.getElementById('trkUpdBar'); if (bar) bar.remove();
    }

    function apply(d) {
        U.data = d;
        ensureBadge();
        paintBadge(d);
        paintOutdated(d);
        paintBar(d);
        if (document.getElementById('updOv')) renderModal();
    }
    function check(fresh) {
        return api(API + (fresh ? '?fresh=1' : '')).then(function (d) { apply(d); return d; });
    }

    /* ---------- окно ---------- */
    function fmtSize(n) {
        if (!n && n !== 0) return '';
        return n >= 1048576 ? (n / 1048576).toFixed(1).replace('.', ',') + ' МБ' : Math.max(1, Math.round(n / 1024)) + ' КБ';
    }
    function notesHtml(list) {
        list = (list || []).filter(Boolean);
        if (!list.length) return '<div class="upd-muted">Описание изменений не указано.</div>';
        return '<ul class="upd-notes">' + list.map(function (x) { return '<li>' + esc(x) + '</li>'; }).join('') + '</ul>';
    }
    function renderModal(msg) {
        var box = document.getElementById('updBody');
        if (!box) return;
        var d = U.data;
        if (!d) { box.innerHTML = '<div class="upd-muted">Проверяю папку обновлений…</div>'; return; }
        var h = [];
        h.push('<div class="upd-cur"><span>Установлена версия</span> <b>' + esc(d.version || 'без номера 2.x') + '</b>'
            + (d.version ? (d.stable ? ' <span class="upd-tag upd-tag-ok">стабильная</span>' : ' <span class="upd-tag">патч</span>') : '')
            + '</div>');
        if (d.restart_pending) {
            h.push('<div class="upd-warn">Файлы версии ' + esc(d.version) + ' уже установлены, но трекер ещё работает на '
                + esc(d.running_version) + '. Закройте чёрное окно консоли трекера и запустите START.bat заново.</div>');
        }
        if (d.outdated) {
            h.push('<div class="upd-err">Общая база уже работает с версией ' + esc(d.min_version)
                + '. Чтобы внести изменения, обновите Трекер до актуальной версии.</div>');
        }
        if (msg) h.push(msg);
        if (hasUpdate(d)) {
            h.push('<h4>Доступно: ' + esc(d.version) + ' → ' + esc(d.latest) + '</h4>');
            d.chain.slice().reverse().forEach(function (p) {
                h.push('<div class="upd-step"><div class="upd-step-head"><b>' + esc(p.to) + '</b>'
                    + (p.created_at ? '<span class="upd-muted"> · ' + esc(String(p.created_at).slice(0, 16)) + '</span>' : '')
                    + (p.size ? '<span class="upd-muted"> · ' + fmtSize(p.size) + '</span>' : '') + '</div>'
                    + notesHtml(p.notes) + '</div>');
            });
            if (d.fits === false) {
                h.push('<div class="upd-err">Патч не подходит к этой копии: часть файлов отличается от версии ' + esc(d.version)
                    + '. Ничего не изменено. ' + (d.full && !d.dev ? 'Установите полный архив кнопкой ниже.' : 'Нужен полный архив: попросите администратора выложить его в папку обновлений.')
                    + '<ul class="upd-notes">' + (d.problems || []).slice(0, 8).map(function (x) { return '<li>' + esc(x) + '</li>'; }).join('')
                    + ((d.problems || []).length > 8 ? '<li>… ещё ' + ((d.problems.length) - 8) + '</li>' : '') + '</ul></div>');
            }
        } else if (!d.full && d.version && !d.restart_pending) {
            h.push('<div class="upd-ok">Установлена последняя версия.</div>');
        }
        if (d.full) {
            h.push('<h4>Полный архив ' + esc(d.full.version) + '</h4>'
                + (d.full.notes ? '<div class="upd-muted">' + esc(d.full.notes) + '</div>' : '')
                + '<div class="upd-muted">Ставится при перезапуске: в окне консоли будет полоса копирования'
                + (d.full.size ? ' (' + fmtSize(d.full.size) + ')' : '') + '.</div>');
        }
        if (d.start_bat_new) {
            h.push('<div class="upd-warn">В новой версии изменён START.bat. Когда закроете трекер, замените его файлом _update\\START.bat.new.</div>');
        }
        (d.errors || []).forEach(function (e) { h.push('<div class="upd-err">' + esc(e) + '</div>'); });
        if (!d.can_restart && (hasUpdate(d) || d.full)) {
            h.push('<div class="upd-muted">Трекер запущен не через START.bat 2.x: после установки закройте его и запустите START.bat.</div>');
        }
        if (d.can_rollback && d.history && d.history.length) {
            h.push('<h4>Установленные патчи</h4><ul class="upd-hist">' + d.history.map(function (p) {
                return '<li><b>' + esc(p.from) + ' → ' + esc(p.to) + '</b> <span class="upd-muted">' + esc(p.installed_at || '') + '</span></li>';
            }).join('') + '</ul>');
        }
        h.push('<div class="upd-folder upd-muted">Папка обновлений: <span class="upd-path">' + esc(d.folder || 'не задана') + '</span>'
            + ' · проверено в\u00a0' + esc(String(d.checked_at || '').slice(11, 16)) + ', следующая проверка через час</div>');
        box.innerHTML = h.join('');

        var acts = document.getElementById('updActs');
        var a = [];
        if (hasUpdate(d) && d.fits !== false) a.push('<button type="button" class="upd-btn upd-btn-main" id="updInstall">Установить ' + esc(d.latest) + '</button>');
        if (d.full && !d.dev) a.push('<button type="button" class="upd-btn ' + (hasUpdate(d) && d.fits !== false ? '' : 'upd-btn-main') + '" id="updFull">Установить полный архив ' + esc(d.full.version) + '</button>');
        if (d.can_rollback && d.history && d.history.length && d.history[0].can_undo) {
            a.push('<button type="button" class="upd-btn upd-btn-ghost" id="updUndo">↶ Вернуть ' + esc(d.history[0].from) + '</button>');
            var tgt = d.version ? d.version.split('.').slice(0, 2).join('.') + '.0' : '';
            if (!d.stable && d.history.length > 1) a.push('<button type="button" class="upd-btn upd-btn-ghost" id="updStable">Вернуть стабильную ' + esc(tgt) + '</button>');
        }
        a.push('<button type="button" class="upd-btn upd-btn-ghost" id="updRecheck">Проверить сейчас</button>');
        a.push('<button type="button" class="dash-help-ok" id="updClose">Закрыть</button>');
        acts.innerHTML = a.join('');
        bind('updInstall', function () { doInstall(d); });
        bind('updFull', function () { doFull(d); });
        bind('updUndo', function () { doRollback('last', d); });
        bind('updStable', function () { doRollback('stable', d); });
        bind('updRecheck', function () { renderBusy('Проверяю папку обновлений…'); check(true).catch(showErr); });
        bind('updClose', closeModal);
        if (U.busy) [].forEach.call(acts.querySelectorAll('button'), function (b) { b.disabled = true; });
    }
    function bind(id, fn) { var b = document.getElementById(id); if (b) b.onclick = fn; }
    function renderBusy(text) {
        var box = document.getElementById('updBody');
        if (box) box.insertAdjacentHTML('afterbegin', '<div class="upd-busy">' + esc(text) + '</div>');
        var acts = document.getElementById('updActs');
        if (acts) [].forEach.call(acts.querySelectorAll('button'), function (b) { if (b.id !== 'updClose') b.disabled = true; });
    }
    function showErr(e) {
        U.busy = false;
        var j = (e && e.data) || {};
        var extra = (j.problems || []).slice(0, 8).map(function (x) { return '<li>' + esc(x) + '</li>'; }).join('');
        renderModal('<div class="upd-err">' + esc(e && e.message || 'Ошибка') + (extra ? '<ul class="upd-notes">' + extra + '</ul>' : '') + '</div>');
    }
    function waitRestart(target) {
        var t0 = Date.now();
        renderBusy('Трекер перезапускается… Страница обновится сама.');
        (function poll() {
            setTimeout(function () {
                fetch('/api/app/version', { credentials: 'same-origin', cache: 'no-store' })
                    .then(function (r) { return r.ok ? r.json() : null; })
                    .then(function (j) {
                        if (j && j.success && (!target || j.version === target)) { location.reload(); return; }
                        if (Date.now() - t0 < 120000) poll(); else showErr(new Error('Трекер не запустился за 2 минуты. Посмотрите окно консоли или запустите START.bat.'));
                    })
                    .catch(function () { if (Date.now() - t0 < 120000) poll(); else showErr(new Error('Трекер не запустился за 2 минуты. Запустите START.bat.')); });
            }, 1500);
        })();
    }
    function after(res, okText) {
        U.busy = false;
        if (res.restart) { U.busy = true; waitRestart(res.to); return; }
        check(true).then(function () {
            renderModal('<div class="upd-ok">' + esc(okText) + ' Закройте окно трекера (консоль) и запустите START.bat, чтобы работать на новой версии.</div>');
        }).catch(showErr);
    }
    function doInstall(d) {
        if (U.busy) return;
        U.busy = true;
        renderBusy('Устанавливаю ' + d.latest + '…');
        api(API + '/install', { method: 'POST', body: JSON.stringify({ to: d.latest }) })
            .then(function (r) {
                var txt = 'Установлено ' + r.to + ': изменено файлов ' + r.changed + (r.deleted ? ', удалено ' + r.deleted : '') + '.';
                notify('✅ ' + txt, 'success');
                after(r, txt);
            }).catch(showErr);
    }
    function doFull(d) {
        if (U.busy) return;
        if (!confirm('Установить полный архив ' + d.full.version + '?\n\nТрекер перезапустится, копирование архива будет видно в окне консоли. Не закрывайте его до конца.')) return;
        U.busy = true;
        renderBusy('Перезапуск для установки полного архива…');
        api(API + '/full', { method: 'POST', body: '{}' }).then(function (r) { after(r, ''); }).catch(showErr);
    }
    function doRollback(mode, d) {
        if (U.busy) return;
        var q = mode === 'stable' ? 'Откатить все патчи до стабильной версии?' : ('Откатить патч ' + d.history[0].to + ' и вернуть ' + d.history[0].from + '?');
        if (!confirm(q + '\n\nПока патч лежит в папке обновлений, плашка предложит поставить его снова.')) return;
        U.busy = true;
        renderBusy('Откатываю…');
        api(API + '/rollback', { method: 'POST', body: JSON.stringify({ mode: mode }) })
            .then(function (r) { notify('↶ Версия ' + r.to, 'success'); after(r, 'Откат выполнен: версия ' + r.to + '.'); })
            .catch(showErr);
    }
    function closeModal() {
        if (U.busy) return;
        var ov = document.getElementById('updOv'); if (ov) ov.remove();
        document.removeEventListener('keydown', onKey, true);
    }
    function onKey(e) { if (e.key === 'Escape') { e.stopPropagation(); closeModal(); } }
    function openModal() {
        if (document.getElementById('updOv')) return;
        var ov = document.createElement('div');
        ov.id = 'updOv';
        ov.className = 'dash-help-ov';
        ov.innerHTML = '<div class="dash-help-box upd-box" role="dialog" aria-modal="true" aria-labelledby="updTitle">'
            + '<button type="button" class="dash-help-x" id="updX" aria-label="Закрыть">×</button>'
            + '<h3 id="updTitle">📦 Обновления трекера</h3><div id="updBody"></div>'
            + '<div class="dash-help-foot upd-acts" id="updActs"></div></div>';
        ov.addEventListener('mousedown', function (e) { if (e.target === ov) closeModal(); });
        document.body.appendChild(ov);
        document.getElementById('updX').onclick = closeModal;
        document.addEventListener('keydown', onKey, true);
        renderModal();
        check(true).catch(showErr);
    }
    window.trkOpenUpdates = openModal;
    window.trkCheckUpdates = check;

    function start() {
        ensureBadge();
        wireOutdated();
        setTimeout(ensureBadge, 600);
        setTimeout(function () { check(false).catch(function () {}); }, 2500);
        setInterval(function () { check(true).catch(function () {}); }, HOUR);
        document.addEventListener('click', function (e) {
            if (e.target && e.target.closest && e.target.closest('.tracker-tab')) setTimeout(ensureBadge, 200);
        });
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
