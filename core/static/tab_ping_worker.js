/* tab_ping_worker.js — цикл пинга для tab_ping.js: каждые ok мс, пока сервер отвечает, и каждые fail мс,
   пока он недоступен (перезапуск run.py). */
self.onmessage = function (ev) {
    var c = ev.data || {};
    if (self.__started) return;
    self.__started = true;
    function tick() {
        fetch(c.url, { cache: 'no-store', credentials: 'same-origin' }).then(
            function (r) { setTimeout(tick, r.ok ? c.ok : c.fail); },
            function () { setTimeout(tick, c.fail); });
    }
    tick();
};
