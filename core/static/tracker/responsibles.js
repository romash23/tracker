/* п.4 бэклога: «Ответственные» вместо «Куратор ЦА» (core/static/tracker/SPEC.md, раздел «Ответственные»).
   Значение задачи — строка tasks.curator «Иванов И., Петрова С.» (или «нет»). Справочник: сотрудники ЦА (ca_staff)
   + действующие сотрудники ТБ, GET /api/tracker/responsibles. Имя вне справочника (пришло из Excel) показывается
   с ⚠ и разбирается в окне «👤 Ответственные» карты: «Добавить» в справочник ЦА или «Объединить» с сотрудником. */
(function() {
    'use strict';
    var R = window.trkResp = { data: null, loading: null, known: null };
    var SEP = /\s*[,;\/\n]+\s*/;
    var NONE = { 'нет': 1, '-': 1, '—': 1, 'не указан': 1, 'не указано': 1, 'не указаны': 1 };
    var UNK_TIP = 'Нет в справочнике ответственных — разберите в окне «👤 Ответственные» карты (Добавить / Объединить)';
    function esc(s) { return (window.escapeHtml || function(x) { return String(x == null ? '' : x).replace(/[&<>"']/g, function(c) { return '&#' + c.charCodeAt(0) + ';'; }); })(s); }
    function clean(s) { return String(s == null ? '' : s).replace(/\s+/g, ' ').trim(); }
    function key(s) { return clean(s).toLowerCase().replace(/ё/g, 'е'); }
    function split(t) {
        var out = [], seen = {};
        String(t == null ? '' : t).split(SEP).forEach(function(p) { var n = clean(p), k = key(n); if (!n || seen[k]) return; seen[k] = 1; out.push(n); });
        return out;
    }
    function real(t) { return split(t).filter(function(n) { return !NONE[key(n)]; }); }
    function isNone(t) { var s = split(t); return !!s.length && !real(t).length; }
    /* apiJson ядра (core.js) живёт внутри IIFE и в window не попадает — свой вызов с CSRF и разбором ошибок:
       HTTP ≠ 2xx или {ok:false} → reject с текстом ошибки сервера (иначе 400 csrf выглядел как успех). */
    function csrf() {
        if (window.REESTR_CSRF) return window.REESTR_CSRF;
        var m = document.querySelector('meta[name="csrf-token"]'); return m ? (m.getAttribute('content') || '') : '';
    }
    function api(url, opt) {
        opt = Object.assign({ credentials: 'same-origin', cache: 'no-store' }, opt || {});
        opt.headers = Object.assign({}, opt.headers || {});
        if (opt.method && opt.method !== 'GET') opt.headers['X-CSRF-Token'] = csrf();
        delete opt.label;
        return fetch(url, opt).then(function(r) {
            if (r.status === 401) { location.href = '/login'; return new Promise(function() {}); }
            return r.text().then(function(t) {
                var j = null; try { j = JSON.parse(t); } catch (e) {}
                if (!r.ok || !j || j.ok === false) {
                    var m = (j && j.error) || ('HTTP ' + r.status);
                    if (m === 'csrf') m = 'Сессия устарела — обновите страницу (F5)';
                    throw new Error(m);
                }
                return j;
            });
        });
    }
    function fire() {
        R.known = null;
        try { document.dispatchEvent(new CustomEvent('trk-resp-loaded')); } catch (e) {}
        if (document.querySelector('.kp-table td.kp-cur') && typeof window.kpRerender === 'function' && !document.querySelector('.kp-fe-inp')) {
            try { window.kpRerender(); } catch (e) {}
        }
    }
    function load(force) {
        if (R.data && !force) return Promise.resolve(R.data);
        if (R.loading && !force) return R.loading;
        R.loading = api('/api/tracker/responsibles', { label: 'Ответственные' }).then(function(d) {
            R.data = d; R.loading = null; fire(); return d;
        }, function(e) { R.loading = null; throw e; });
        return R.loading;
    }
    function knownMap() {
        if (R.known) return R.known;
        var m = {};
        if (R.data) {
            (R.data.tb || []).forEach(function(e) { m[key(e.name)] = { name: e.name, src: 'tb', bank: e.bank || '' }; });
            (R.data.ca || []).forEach(function(e) { m[key(e.name)] = { name: e.name, src: 'ca', id: e.id }; });
        }
        return (R.known = m);
    }
    function isKnown(n) { return !R.data || !!knownMap()[key(n)]; }   // пока справочник не загружен — без ⚠
    function canEdit() { return !!(R.data && R.data.can_edit); }
    R.split = split; R.real = real; R.key = key; R.load = load; R.isKnown = isKnown;

    /* ---------- ячейка карты / плашки ---------- */
    function nb(n) { return esc(n).replace(/ (?=[А-ЯЁA-Z]\.)/g, '\u00a0'); }
    window.trkRespCellHtml = function(text) {
        if (!R.data && !R.loading) load().catch(function() {});
        var names = real(text);
        if (!names.length) return '<span class="kp-warn">не указан</span>';
        return names.map(function(n) {
            return isKnown(n) ? '<span class="resp-n">' + nb(n) + '</span>'
                : '<span class="resp-n resp-unk" title="' + esc(UNK_TIP) + '">⚠\u00a0' + nb(n) + '</span>';
        }).join(', ');
    };
    window.trkRespHasUnknown = function(text) { return real(text).some(function(n) { return !isKnown(n); }); };

    /* ---------- выбор нескольких ответственных ---------- */
    function Picker(host, opts) {
        opts = opts || {};
        var st = { names: [], none: false, disabled: false, hi: 0, items: [] };
        host.classList.add('resp-pick');
        host.innerHTML = '<div class="resp-chips" aria-live="polite"></div>'
            + '<div class="resp-add"><input type="text" class="resp-q" autocomplete="off" spellcheck="false" placeholder="Найти сотрудника ЦА или ТБ…" aria-label="Добавить ответственного" role="combobox" aria-expanded="false">'
            + '<div class="resp-dd" role="listbox" hidden></div></div>';
        var chips = host.querySelector('.resp-chips'), q = host.querySelector('.resp-q'), dd = host.querySelector('.resp-dd');
        function value() { return st.names.length ? st.names.join(', ') : (st.none ? 'нет' : ''); }
        function changed() { renderChips(); if (opts.onChange) opts.onChange(value()); }
        function renderChips() {
            var h = st.names.map(function(n, i) {
                var unk = !isKnown(n);
                return '<span class="resp-chip' + (unk ? ' resp-chip--unk' : '') + '"' + (unk ? ' title="' + esc(UNK_TIP) + '"' : '') + '>'
                    + (unk ? '⚠ ' : '') + esc(n)
                    + (st.disabled ? '' : '<button type="button" class="resp-x" data-i="' + i + '" aria-label="Убрать ' + esc(n) + '" title="Убрать">×</button>') + '</span>';
            }).join('');
            if (!st.names.length) h = st.none ? '<span class="resp-chip resp-chip--none">нет (не назначен)' + (st.disabled ? '' : '<button type="button" class="resp-x" data-i="none" aria-label="Убрать «нет»" title="Убрать">×</button>') + '</span>'
                : '<span class="resp-empty">не выбраны</span>';
            chips.innerHTML = h;
            host.classList.toggle('resp-pick--dis', st.disabled);
            q.disabled = st.disabled; q.hidden = st.disabled;
        }
        function options() {
            var qs = key(q.value), have = {}, out = [];
            st.names.forEach(function(n) { have[key(n)] = 1; });
            var d = R.data || { ca: [], tb: [] };
            function hit(n, extra) { return !qs || key(n + ' ' + (extra || '')).indexOf(qs) > -1; }
            if (!st.names.length && !st.none && hit('нет не назначен')) out.push({ g: '', v: 'нет', t: '— нет (не назначен) —' });
            (d.ca || []).forEach(function(e) { if (!have[key(e.name)] && hit(e.name)) out.push({ g: 'ЦА', v: e.name, t: e.name }); });
            var tb = (d.tb || []).filter(function(e) { return !have[key(e.name)] && hit(e.name, e.bank); });
            tb.slice(0, qs ? 60 : 25).forEach(function(e) { out.push({ g: 'Сотрудники ТБ', v: e.name, t: e.name, sub: e.bank }); });
            if (tb.length > (qs ? 60 : 25)) out.push({ g: 'Сотрудники ТБ', more: true, t: 'ещё ' + (tb.length - (qs ? 60 : 25)) + ' — уточните поиск' });
            var qn = clean(q.value);
            if (qn && !NONE[key(qn)] && !knownMap()[key(qn)] && !have[key(qn)] && canEdit()) out.push({ g: '', add: qn, t: '➕ Добавить «' + qn + '» в справочник ЦА' });
            return out;
        }
        function renderDD() {
            if (st.disabled) return closeDD();
            st.items = options();
            if (st.hi >= st.items.length) st.hi = 0;
            var g = null, h = '';
            st.items.forEach(function(o, i) {
                if (o.g !== g && o.g) h += '<div class="resp-g">' + esc(o.g) + '</div>';
                g = o.g;
                h += o.more ? '<div class="resp-more">' + esc(o.t) + '</div>'
                    : '<div class="resp-o' + (i === st.hi ? ' on' : '') + (o.add ? ' resp-o--add' : '') + '" role="option" data-k="' + i + '">' + esc(o.t) + (o.sub ? ' <span class="resp-sub">' + esc(o.sub) + '</span>' : '') + '</div>';
            });
            if (!st.items.length) h = '<div class="resp-more">' + (R.data ? (clean(q.value) ? 'Нет в справочнике.' + (canEdit() ? '' : ' Попросите администратора добавить сотрудника в «👤 Ответственные» карты') : 'Все сотрудники уже выбраны') : 'Загрузка справочника…') + '</div>';
            dd.innerHTML = h; dd.hidden = false; q.setAttribute('aria-expanded', 'true');
            var on = dd.querySelector('.resp-o.on'); if (on && on.scrollIntoView) on.scrollIntoView({ block: 'nearest' });
            place();
        }
        /* Список внутри прокручиваемого тела карточки: если снизу не помещается — открыть вверх,
           если и сверху мало места — докрутить тело так, чтобы список был виден целиком. */
        function scrollBox(el) {
            for (var p = el.parentElement; p && p !== document.body; p = p.parentElement) {
                var o = getComputedStyle(p).overflowY;
                if ((o === 'auto' || o === 'scroll' || o === 'hidden') && p.clientHeight < p.scrollHeight + 1) return p;
            }
            return null;
        }
        function place() {
            dd.classList.remove('resp-dd--up');
            var box = scrollBox(host), r = dd.getBoundingClientRect();
            var lim = box ? box.getBoundingClientRect() : { top: 0, bottom: window.innerHeight };
            var top = Math.max(lim.top, 0), bot = Math.min(lim.bottom, window.innerHeight);
            if (r.bottom <= bot - 2) return;
            var hr = host.getBoundingClientRect();
            if (hr.top - top >= r.height + 8) { dd.classList.add('resp-dd--up'); return; }
            if (dd.scrollIntoView) dd.scrollIntoView({ block: 'nearest' });
        }
        function closeDD() { dd.hidden = true; q.setAttribute('aria-expanded', 'false'); }
        function pick(o) {
            if (!o || o.more) return;
            if (o.add) {
                api('/api/tracker/responsibles', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'add', name: o.add }) })
                    .then(function(d) { R.data = d; fire(); pick({ v: d.result.name }); })
                    .catch(function(e) { var nf = window.trkNotify || window.notify; if (nf) nf('❌ ' + e.message, 'error'); });
                return;
            }
            if (o.v === 'нет') { st.names = []; st.none = true; }
            else { st.none = false; if (!st.names.some(function(n) { return key(n) === key(o.v); })) st.names.push(o.v); }
            q.value = ''; st.hi = 0; changed();
            if (document.activeElement === q) renderDD(); else closeDD();
        }
        chips.addEventListener('click', function(e) {
            var x = e.target.closest('.resp-x'); if (!x || st.disabled) return;
            var i = x.getAttribute('data-i');
            if (i === 'none') st.none = false; else st.names.splice(+i, 1);
            changed(); q.focus();
        });
        dd.addEventListener('mousedown', function(e) { e.preventDefault(); });
        dd.addEventListener('click', function(e) { var o = e.target.closest('.resp-o'); if (o) pick(st.items[+o.getAttribute('data-k')]); });
        q.addEventListener('focus', function() { load().then(renderDD, function() {}); renderDD(); });
        q.addEventListener('input', function() { st.hi = 0; renderDD(); });
        q.addEventListener('blur', function() { setTimeout(closeDD, 120); });
        q.addEventListener('keydown', function(e) {
            var sel = st.items.map(function(o, i) { return o.more ? -1 : i; }).filter(function(i) { return i > -1; });
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                e.preventDefault(); e.stopPropagation(); if (dd.hidden) return renderDD();
                var p = sel.indexOf(st.hi); p = e.key === 'ArrowDown' ? Math.min(sel.length - 1, p + 1) : Math.max(0, p - 1);
                st.hi = sel[p] || 0; renderDD(); return;
            }
            if (e.key === 'Enter') {
                if (!dd.hidden && st.items[st.hi] && clean(q.value)) { e.preventDefault(); e.stopPropagation(); pick(st.items[st.hi]); return; }
                if (opts.onEnter) { e.preventDefault(); e.stopPropagation(); opts.onEnter(); }
                return;
            }
            if (e.key === 'Escape' && !dd.hidden) { e.preventDefault(); e.stopPropagation(); closeDD(); return; }
            if (e.key === 'Backspace' && !q.value && st.names.length) { st.names.pop(); changed(); renderDD(); }
        });
        document.addEventListener('trk-resp-loaded', function() { if (host.isConnected) { renderChips(); if (!dd.hidden) renderDD(); } });
        var api_ = {
            get: value,
            set: function(v) {
                var nn = real(v), none = !nn.length && isNone(v);
                /* карточка перезаполняет поля повторно (30–900 мс после открытия): то же значение не должно стирать набранный поиск и закрывать список */
                if (none === st.none && nn.join('\u0001') === st.names.join('\u0001')) return;
                st.names = nn; st.none = none; q.value = ''; closeDD(); renderChips(); if (st.names.length && !R.data) load().catch(function() {});
            },
            setDisabled: function(b) { st.disabled = !!b; if (b) closeDD(); renderChips(); },
            setInvalid: function(b) { host.classList.toggle('resp-pick--bad', !!b); },
            focus: function() { if (!st.disabled) q.focus(); },
            input: q
        };
        api_.set(opts.value || '');
        return api_;
    }
    window.trkRespPicker = Picker;

    /* ---------- карточка: скрытое поле #task_curator + виджет #taskRespPick ---------- */
    function bindCard() {
        var el = document.getElementById('task_curator'), host = document.getElementById('taskRespPick');
        if (!el || !host || el._respBound) return;
        el._respBound = true;
        var desc = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value'), sync = false;
        var pk = Picker(host, { value: el.value, onChange: function(v) {
            sync = true; desc.set.call(el, v); sync = false;
            pk.setInvalid(false); el.classList.remove('lead-invalid');
            el.dispatchEvent(new Event('input', { bubbles: true })); el.dispatchEvent(new Event('change', { bubbles: true }));
        } });
        Object.defineProperty(el, 'value', { configurable: true,
            get: function() { return desc.get.call(el); },
            set: function(v) { desc.set.call(el, v); if (!sync) pk.set(v); } });
        el.focus = function() { pk.focus(); };
        el._respPicker = pk;
        if (!pk.input.id) pk.input.id = 'taskRespPickQ';
        new MutationObserver(function() { pk.setDisabled(el.disabled); pk.setInvalid(el.classList.contains('lead-invalid')); })
            .observe(el, { attributes: true, attributeFilter: ['disabled', 'class'] });
        pk.setDisabled(el.disabled);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bindCard); else bindCard();

    /* ---------- модальные окна (стиль окна направления: .trk-dir-ov) ---------- */
    function modal(cls, html) {
        var ov = document.createElement('div');
        ov.className = 'trk-dir-ov resp-ov'; ov.setAttribute('role', 'dialog'); ov.setAttribute('aria-modal', 'true');
        ov.innerHTML = '<div class="trk-dir-box ' + cls + '">' + html + '</div>';
        document.body.appendChild(ov);
        return ov;
    }

    /* Правка ячейки карты: Promise -> новая строка или null (отмена) */
    window.trkPickResponsibles = function(cur) {
        return new Promise(function(res) {
            var ov = modal('resp-edit', '<div class="trk-dir-t">👤 Ответственные</div><div class="resp-host"></div>'
                + '<div class="trk-dir-msg resp-hint">Можно выбрать несколько человек: сотрудники ЦА и ТБ. «нет» — ответственный не назначен.</div>'
                + '<div class="trk-dir-bar"><button type="button" class="btn btn-primary" data-ok="1">Готово</button><button type="button" class="btn" data-ok="0">Отмена</button></div>');
            var fin = false, pk = Picker(ov.querySelector('.resp-host'), { value: cur, onEnter: function() { done(pk.get()); } });
            function done(v) { if (fin) return; fin = true; ov.remove(); res(v); }
            ov.addEventListener('click', function(e) { var b = e.target.closest('[data-ok]'); if (b) done(b.getAttribute('data-ok') === '1' ? pk.get() : null); });
            ov.addEventListener('keydown', function(e) { if (e.key === 'Escape') { e.stopPropagation(); done(null); } });
            load().catch(function(e) { var nf = window.trkNotify || window.notify; if (nf) nf('❌ ' + e.message, 'error'); });
            pk.focus();
        });
    };

    /* ---------- окно справочника «👤 Ответственные» (admin/superadmin) ---------- */
    window.trkOpenRespDirectory = function() {
        var ov = modal('resp-dir', '<div class="resp-dir-head"><div class="trk-dir-t">👤 Ответственные — справочник</div><button type="button" class="resp-close" data-act="close" aria-label="Закрыть" title="Закрыть">×</button></div>'
            + '<div class="resp-body"><div class="resp-more">Загрузка…</div></div><div class="resp-msg" hidden></div>');
        var body = ov.querySelector('.resp-body'), msgEl = ov.querySelector('.resp-msg'), busy = false, tbOpen = false;
        function close() { ov.remove(); document.removeEventListener('keydown', onKey, true); }
        function onKey(e) { var all = document.querySelectorAll('.trk-dir-ov'); if (e.key === 'Escape' && all[all.length - 1] === ov) { e.stopPropagation(); close(); } }
        document.addEventListener('keydown', onKey, true);
        ov.classList.add('resp-dir-ov');
        function msg(t, bad) { msgEl.hidden = !t; msgEl.className = 'resp-msg' + (bad ? ' resp-msg--bad' : ' resp-msg--ok'); msgEl.innerHTML = t ? esc(t) + '<button type="button" class="resp-close" data-act="msgx" aria-label="Закрыть сообщение">×</button>' : ''; }
        function targets(skip) {
            var d = R.data, h = '<option value="">— с кем объединить —</option><optgroup label="ЦА">';
            (d.ca || []).forEach(function(e) { if (key(e.name) !== skip) h += '<option value="' + esc(e.name) + '">' + esc(e.name) + '</option>'; });
            h += '</optgroup><optgroup label="Сотрудники ТБ">';
            (d.tb || []).forEach(function(e) { if (key(e.name) !== skip) h += '<option value="' + esc(e.name) + '">' + esc(e.name) + (e.bank ? ' · ' + esc(e.bank) : '') + '</option>'; });
            return h + '</optgroup>';
        }
        function render() {
            var d = R.data; if (!d) return;
            var ed = !!d.can_edit, h = '';
            var un = d.unknown || [];
            h += '<section class="resp-sec resp-sec--unk"><h4>⚠ Нет в справочнике <span class="resp-cnt">' + un.length + '</span></h4>';
            if (!un.length) h += '<div class="resp-more">Все ответственные задач есть в справочнике.</div>';
            un.forEach(function(u, i) {
                var tl = (u.tasks || []).map(function(t) { return t.name; });
                h += '<div class="resp-row resp-row--unk" data-i="' + i + '"><div class="resp-nm">⚠ ' + esc(u.name)
                    + '<div class="resp-sub" title="' + esc(tl.join('\n')) + '">' + (u.tasks || []).length + ' ' + plural((u.tasks || []).length) + (tl.length ? ': ' + esc(tl.slice(0, 2).join('; ')) + (tl.length > 2 ? '…' : '') : '') + '</div></div>'
                    + (ed ? '<div class="resp-acts"><button type="button" class="btn btn-primary resp-b" data-act="radd" data-i="' + i + '" title="Добавить «' + esc(u.name) + '» в справочник сотрудников ЦА">➕ Добавить</button>'
                        + '<select class="resp-tgt" data-i="' + i + '" aria-label="С кем объединить «' + esc(u.name) + '»">' + targets(key(u.name)) + '</select>'
                        + '<button type="button" class="btn resp-b" data-act="merge" data-i="' + i + '" title="Заменить «' + esc(u.name) + '» в задачах выбранным сотрудником">⇄ Объединить</button></div>' : '')
                    + '</div>';
            });
            h += '</section><section class="resp-sec"><h4>🏛 Сотрудники ЦА <span class="resp-cnt">' + (d.ca || []).length + '</span></h4>';
            (d.ca || []).forEach(function(e) {
                h += '<div class="resp-row" data-id="' + e.id + '"><div class="resp-nm"><input type="text" class="resp-name" maxlength="80" value="' + esc(e.name) + '" data-id="' + e.id + '" aria-label="Имя сотрудника ЦА"' + (ed ? '' : ' disabled') + '>'
                    + '<span class="resp-sub">' + (e.tasks ? e.tasks + ' ' + plural(e.tasks) : 'не указан в задачах') + '</span></div>'
                    + (ed ? '<div class="resp-acts"><button type="button" class="btn resp-b" data-act="rename" data-id="' + e.id + '" title="Сохранить новое имя (обновит задачи)">✓</button>'
                        + (e.tasks ? '<span class="resp-dis" title="Нельзя удалить: указан ответственным в задачах. Объедините с другим сотрудником">🗑</span>'
                            : '<button type="button" class="btn resp-b" data-act="del" data-id="' + e.id + '" title="Удалить из справочника">🗑</button>') + '</div>' : '')
                    + '</div>';
            });
            if (ed) h += '<div class="resp-row resp-row--add"><input type="text" class="resp-new" maxlength="80" placeholder="Новый сотрудник ЦА, например «Иванов И.»" aria-label="Новый сотрудник ЦА"><button type="button" class="btn btn-primary resp-b" data-act="add">➕ Добавить</button></div>';
            h += '</section><section class="resp-sec"><h4><button type="button" class="resp-tog" data-act="tb" aria-expanded="' + tbOpen + '">' + (tbOpen ? '▾' : '▸') + ' 🏦 Сотрудники ТБ <span class="resp-cnt">' + (d.tb || []).length + '</span></button></h4>'
                + '<div class="resp-sub">Ведутся в справочнике сотрудников ТБ; здесь только для выбора ответственным.</div>';
            if (tbOpen) {
                var bank = null;
                (d.tb || []).forEach(function(e) {
                    if (e.bank !== bank) { bank = e.bank; h += '<div class="resp-g">' + esc(bank || 'Без банка') + '</div>'; }
                    h += '<div class="resp-row resp-row--tb"><div class="resp-nm">' + esc(e.name) + '</div><span class="resp-sub">' + (e.tasks ? e.tasks + ' ' + plural(e.tasks) : '') + '</span></div>';
                });
            }
            body.innerHTML = h + '</section>';
        }
        function plural(n) { n = Math.abs(n) % 100; var a = n % 10; return (n > 10 && n < 20) ? 'задач' : a === 1 ? 'задача' : (a > 1 && a < 5) ? 'задачи' : 'задач'; }
        function post(b, ok) {
            if (busy) return; busy = true;
            api('/api/tracker/responsibles', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b), label: 'Справочник ответственных' })
                .then(function(d) {
                    busy = false; R.data = d; fire(); render(); msg(ok(d.result || {}), false);
                    // loadState ядра не глобальна; обновляем всегда — группа «ЦА» во вкладке «Справочники» тоже из state
                    if (typeof window.__trkRefreshAll === 'function') { try { window.__trkRefreshAll(); } catch (e) {} }
                }, function(e) { busy = false; msg(String(e.message || e).replace(/^HTTP \d+ — /, ''), true); });
        }
        ov.addEventListener('click', function(e) {
            if (e.target === ov) return close();
            var b = e.target.closest('[data-act]'); if (!b) return;
            var a = b.getAttribute('data-act'), d = R.data || {}, u = (d.unknown || [])[+b.getAttribute('data-i')];
            if (a === 'close') return close();
            if (a === 'msgx') return msg('');
            if (a === 'tb') { tbOpen = !tbOpen; return render(); }
            if (a === 'add') {
                var inp = body.querySelector('.resp-new'), n = clean(inp && inp.value);
                if (!n) { msg('Введите имя сотрудника', true); if (inp) inp.focus(); return; }
                return post({ action: 'add', name: n }, function(r) { return '«' + r.name + '» добавлен в справочник ЦА'; });
            }
            if (a === 'radd' && u) return post({ action: 'resolve_add', source: u.name }, function(r) { return '«' + r.name + '» добавлен в справочник ЦА, отметка ⚠ снята'; });
            if (a === 'merge' && u) {
                var s = body.querySelector('.resp-tgt[data-i="' + b.getAttribute('data-i') + '"]'), tg = s && s.value;
                if (!tg) { msg('Выберите сотрудника, с которым объединить «' + u.name + '»', true); if (s) s.focus(); return; }
                var conf = window.trkDirConfirm || function() { return Promise.resolve(true); };
                var nt = (u.tasks || []).length;
                return conf('Объединить «' + u.name + '» с «' + tg + '»: заменить в ' + nt + ' ' + ((nt % 10 === 1 && nt % 100 !== 11) ? 'задаче' : 'задачах') + '?').then(function(ok) {
                    if (ok) post({ action: 'merge', source: u.name, target: tg }, function(r) { return '«' + r.name + '» → «' + r.target + '»: обновлено задач ' + r.tasks; });
                });
            }
            var id = +b.getAttribute('data-id');
            if (a === 'rename') {
                var ni = body.querySelector('.resp-name[data-id="' + id + '"]'), nn = clean(ni && ni.value);
                return post({ action: 'rename', id: id, name: nn }, function(r) { return 'Сохранено: «' + r.name + '»' + (r.tasks ? ', обновлено задач ' + r.tasks : ''); });
            }
            if (a === 'del') {
                var ce = (d.ca || []).find(function(x) { return x.id === id; }) || {};
                (window.trkDirConfirm || function() { return Promise.resolve(true); })('Удалить «' + (ce.name || '') + '» из справочника ЦА?').then(function(ok) {
                    if (ok) post({ action: 'delete', id: id }, function(r) { return '«' + r.name + '» удалён из справочника'; });
                });
            }
        });
        body.addEventListener('keydown', function(e) {
            if (e.key !== 'Enter') return;
            if (e.target.classList.contains('resp-new')) { e.preventDefault(); var b = body.querySelector('[data-act="add"]'); if (b) b.click(); }
            else if (e.target.classList.contains('resp-name')) { e.preventDefault(); var r = body.querySelector('[data-act="rename"][data-id="' + e.target.getAttribute('data-id') + '"]'); if (r) r.click(); }
        });
        load(true).then(render, function(e) { body.innerHTML = '<div class="resp-msg resp-msg--bad">' + esc(e.message) + '</div>'; });
        var x = ov.querySelector('.resp-close'); if (x) x.focus();
        return ov;
    };
})();
