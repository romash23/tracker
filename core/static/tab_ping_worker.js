/* tab_ping_worker.js — цикл пинга для tab_ping.js: каждые ok мс, пока сервер отвечает, и каждые fail мс,
   пока он недоступен (перезапуск run.py). Заголовок вкладки уходит в ?t= (по нему run.py находит окно
   браузера), ответ сервера ({build, focus}) передаётся странице. */
self.onmessage = function (ev) {
    var c = ev.data || {};
    if (typeof c.title === 'string') self.__title = c.title;
    if (self.__started || !c.url) return;
    self.__started = true;
    function tick() {
        var u = c.url + (self.__title ? '?t=' + encodeURIComponent(self.__title) : '');
        fetch(u, { cache: 'no-store', credentials: 'same-origin' }).then(function (r) {
            if (!r.ok) { setTimeout(tick, c.fail); return; }
            return r.json().then(function (d) { self.postMessage(d); }, function () {})
                .then(function () { setTimeout(tick, c.ok); });
        }, function () { setTimeout(tick, c.fail); });
    }
    tick();
};
