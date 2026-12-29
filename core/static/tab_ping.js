/* tab_ping.js — вкладка трекера сообщает серверу, что она открыта (core/SPEC.md, «Одно окно браузера»).
   Подключается сервером только вкладкам этого компьютера. Цикл пинга идёт в Web Worker: таймеры воркера
   браузер не замедляет, когда вкладка в фоне, поэтому после перезапуска сервера пинг приходит за ~1 с. */
(function () {
    'use strict';
    if (window.__trkTabPing || window.top !== window) return;   // одна вкладка — один цикл, iframe не считаем
    window.__trkTabPing = true;
    var cfg = { url: '/api/app/tab-ping', ok: 3000, fail: 700 };
    var me = document.currentScript && document.currentScript.src || '';
    var q = me.indexOf('?') >= 0 ? me.slice(me.indexOf('?')) : '';
    try {
        var w = new Worker('/static/tab_ping_worker.js' + q);
        w.postMessage(cfg);
        window.__trkTabPing = w;
        return;
    } catch (e) { /* без Worker — тот же цикл на странице */ }
    function tick() {
        fetch(cfg.url, { cache: 'no-store', credentials: 'same-origin' }).then(
            function (r) { setTimeout(tick, r.ok ? cfg.ok : cfg.fail); },
            function () { setTimeout(tick, cfg.fail); });
    }
    tick();
})();
