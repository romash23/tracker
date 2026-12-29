/* tab_ping.js — вкладка трекера сообщает серверу, что она открыта (core/SPEC.md, «Одно окно браузера»).
   Подключается сервером только вкладкам этого компьютера. Цикл пинга идёт в Web Worker: таймеры воркера
   браузер не замедляет, когда вкладка в фоне, поэтому после перезапуска сервера пинг приходит за ~1 с.
   Ответ пинга: focus=true — run.py ищет эту вкладку (если она не активна, в заголовке 🔔);
   build не совпал с data-build страницы — сервер перезапущен с новыми файлами, плашка «Трекер обновлён». */
(function () {
    'use strict';
    if (window.__trkTabPing || window.top !== window) return;   // одна вкладка — один цикл, iframe не считаем
    window.__trkTabPing = true;
    var BELL = '\uD83D\uDD14 ';
    var me = document.currentScript;
    var src = me && me.src || '';
    var q = src.indexOf('?') >= 0 ? src.slice(src.indexOf('?')) : '';
    var myBuild = me && me.getAttribute('data-build') || '';
    var cfg = { url: '/api/app/tab-ping', ok: 3000, fail: 700, title: cleanTitle() };
    var belled = false, updated = false;

    function cleanTitle() {
        var t = document.title || '';
        return t.indexOf(BELL) === 0 ? t.slice(BELL.length) : t;
    }
    function unbell() {
        if (!belled) return;
        belled = false;
        if (document.title.indexOf(BELL) === 0) document.title = cleanTitle();
    }
    function attention() {
        window.__trkTabAttention = (window.__trkTabAttention || 0) + 1;
        if (!document.hidden || belled) return;
        belled = true;
        document.title = BELL + cleanTitle();
        setTimeout(unbell, 20000);
    }
    document.addEventListener('visibilitychange', function () { if (!document.hidden) unbell(); });

    function showUpdated() {
        if (updated || !document.body) return;
        updated = true;
        var bar = document.createElement('div');
        bar.id = 'trkTabUpdated';
        bar.setAttribute('role', 'status');
        bar.style.cssText = 'position:fixed;left:50%;top:12px;transform:translateX(-50%);z-index:100001;'
            + 'display:flex;align-items:center;gap:12px;max-width:calc(100vw - 32px);padding:10px 12px 10px 18px;'
            + 'border-radius:10px;background:#1f6f43;color:#fff;font:600 14px/1.4 Inter,"Segoe UI",sans-serif;'
            + 'box-shadow:0 6px 24px rgba(0,0,0,.28)';
        var txt = document.createElement('span');
        txt.textContent = 'Трекер обновлён. Обновите страницу, чтобы загрузить новую версию.';
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.textContent = 'Обновить';
        btn.style.cssText = 'border:0;border-radius:7px;padding:6px 14px;background:#fff;color:#1f6f43;'
            + 'font:700 14px/1.2 Inter,"Segoe UI",sans-serif;cursor:pointer';
        btn.onclick = function () { location.reload(); };
        var x = document.createElement('button');
        x.type = 'button';
        x.textContent = '\u00D7';
        x.title = 'Скрыть';
        x.setAttribute('aria-label', 'Скрыть');
        x.style.cssText = 'border:0;background:transparent;color:#fff;font:400 20px/1 sans-serif;cursor:pointer;'
            + 'padding:0 4px';
        x.onclick = function () { bar.remove(); };
        bar.appendChild(txt); bar.appendChild(btn); bar.appendChild(x);
        document.body.appendChild(bar);
    }
    function onReply(d) {
        if (!d || typeof d !== 'object') return;
        window.__trkTabPingLast = d;
        if (d.build && myBuild && d.build !== myBuild) showUpdated();
        if (d.focus) attention();
    }

    try {
        var w = new Worker('/static/tab_ping_worker.js' + q);
        w.onmessage = function (ev) {
            onReply(ev.data);
            w.postMessage({ title: cleanTitle() });            // заголовок мог смениться
        };
        w.postMessage(cfg);
        window.__trkTabPing = w;
        return;
    } catch (e) { /* без Worker — тот же цикл на странице */ }
    function tick() {
        fetch(cfg.url + '?t=' + encodeURIComponent(cleanTitle()), { cache: 'no-store', credentials: 'same-origin' })
            .then(function (r) {
                if (!r.ok) { setTimeout(tick, cfg.fail); return; }
                return r.json().then(onReply, function () {}).then(function () { setTimeout(tick, cfg.ok); });
            }, function () { setTimeout(tick, cfg.fail); });
    }
    tick();
})();
