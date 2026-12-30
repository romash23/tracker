/* Даты в карточке задачи — дд.мм.гггг независимо от языка браузера (замечание Романа 25.12.2026).
   Каждый input[type=date] внутри #taskModal остаётся источником значения (id, .value, события change/input,
   min/max — без изменений для остального кода), но визуально скрыт; рядом показывается текстовое поле
   дд.мм.гггг и кнопка 📅 (нативный календарь через showPicker). Программная запись .value синхронизируется
   через собственный сеттер элемента. Новые поля (этапы, периоды) подхватываются MutationObserver. */
(function () {
    'use strict';
    var ROOT_ID = 'taskModal';
    var D = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
    function pad(n) { return String(n).padStart(2, '0'); }
    function toRu(iso) {
        var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || '');
        return m ? m[3] + '.' + m[2] + '.' + m[1] : '';
    }
    function parseRu(s) {
        var t = String(s || '').trim();
        var m = t.match(/^(\d{1,2})[.\/-](\d{1,2})[.\/-](\d{2}|\d{4})$/) || t.match(/^(\d{2})(\d{2})(\d{4})$/);
        if (!m) return null;
        var d = +m[1], mo = +m[2], y = +m[3]; if (y < 100) y += 2000;
        var dt = new Date(y, mo - 1, d);
        if (dt.getFullYear() !== y || dt.getMonth() !== mo - 1 || dt.getDate() !== d) return null;
        return y + '-' + pad(mo) + '-' + pad(d);
    }
    function labelOf(n) {
        var l = n.closest('label'); if (l) return l.textContent.replace(/\s+/g, ' ').trim();
        var g = n.closest('.form-group'); var gl = g && g.querySelector('label');
        return gl ? gl.textContent.replace(/\s+/g, ' ').trim() : 'Дата';
    }
    function sync(n) {
        var t = n.__trkDmyTxt; if (!t) return;
        if (document.activeElement !== t || !t.__dirty) { t.value = toRu(D.get.call(n)); t.classList.remove('trk-dmy-bad'); t.title = n.title || ''; t.__dirty = false; }
        t.disabled = n.disabled; t.readOnly = n.readOnly;
        var w = n.__trkDmyWrap, hide = n.hidden || n.style.display === 'none';
        w.style.display = hide ? 'none' : '';
        w.classList.toggle('trk-dmy-disabled', !!n.disabled);
    }
    function enhance(n) {
        if (!n || n.__trkDmyTxt || n.type !== 'date') return;
        var w = document.createElement('span'); w.className = 'trk-dmy';
        var t = document.createElement('input');
        t.type = 'text'; t.className = 'trk-dmy-txt'; t.placeholder = 'дд.мм.гггг';
        t.setAttribute('inputmode', 'numeric'); t.maxLength = 10; t.autocomplete = 'off';
        t.setAttribute('aria-label', labelOf(n) + ', дд.мм.гггг');
        if (n.id) t.setAttribute('data-for', n.id);
        var b = document.createElement('button');
        b.type = 'button'; b.className = 'trk-dmy-btn'; b.tabIndex = -1; b.textContent = '📅';
        b.title = 'Выбрать дату в календаре'; b.setAttribute('aria-label', 'Календарь');
        n.parentNode.insertBefore(w, n); w.appendChild(t); w.appendChild(n); w.appendChild(b);
        n.classList.add('trk-dmy-native'); n.tabIndex = -1; n.setAttribute('aria-hidden', 'true');
        n.__trkDmyTxt = t; n.__trkDmyWrap = w;
        Object.defineProperty(n, 'value', {
            configurable: true,
            get: function () { return D.get.call(this); },
            set: function (v) { D.set.call(this, v); var tt = this.__trkDmyTxt; if (tt) tt.__dirty = false; sync(this); }
        });
        n.addEventListener('input', function () { sync(n); });
        n.addEventListener('change', function () { sync(n); });
        n.addEventListener('focus', function () { if (!n.disabled) t.focus(); });
        new MutationObserver(function () { sync(n); }).observe(n, { attributes: true, attributeFilter: ['disabled', 'readonly', 'hidden', 'style', 'title'] });
        t.addEventListener('input', function () {
            var v = t.value.replace(/[^\d.]/g, '');
            if (!/^\d{1,2}(\.\d{0,2}(\.\d{0,4})?)?$/.test(v) && v !== '') {
                var dg = v.replace(/\D/g, '').slice(0, 8);
                v = dg.slice(0, 2) + (dg.length > 2 ? '.' + dg.slice(2, 4) : '') + (dg.length > 4 ? '.' + dg.slice(4) : '');
            }
            if (v !== t.value) t.value = v;
            t.__dirty = true; t.classList.remove('trk-dmy-bad'); t.title = n.title || '';
        });
        function commit() {
            if (!t.__dirty) return true;
            var raw = t.value.trim(), iso = raw ? parseRu(raw) : '';
            if (iso === null) { t.classList.add('trk-dmy-bad'); t.title = 'Введите дату в формате дд.мм.гггг'; return false; }
            t.__dirty = false;
            if (D.get.call(n) !== iso) {
                D.set.call(n, iso);
                n.dispatchEvent(new Event('input', { bubbles: true }));
                n.dispatchEvent(new Event('change', { bubbles: true }));
            }
            sync(n);
            return true;
        }
        t.addEventListener('change', commit);
        t.addEventListener('blur', function () { if (!commit()) { /* неверная дата: вернуть сохранённое значение */ t.__dirty = false; sync(n); t.classList.add('trk-dmy-bad'); t.title = 'Неверная дата — оставлено прежнее значение'; } });
        t.addEventListener('keydown', function (ev) { if (ev.key === 'Enter') { ev.preventDefault(); commit(); } });
        b.addEventListener('click', function () {
            if (n.disabled || n.readOnly) return;
            try { if (typeof n.showPicker === 'function') { n.showPicker(); return; } } catch (e) {}
            n.style.pointerEvents = 'auto'; n.focus(); n.click(); n.style.pointerEvents = '';
        });
        sync(n);
    }
    function scan(root) {
        if (!root || !root.querySelectorAll) return;
        if (root.matches && root.matches('input[type="date"]')) enhance(root);
        root.querySelectorAll('input[type="date"]').forEach(enhance);
    }
    function init() {
        var root = document.getElementById(ROOT_ID); if (!root) return;
        scan(root);
        new MutationObserver(function (ms) {
            ms.forEach(function (m) { m.addedNodes.forEach(function (x) { if (x.nodeType === 1) scan(x); }); });
        }).observe(root, { childList: true, subtree: true });
    }
    window.__trkDateRu = { toRu: toRu, parse: parseRu, scan: scan };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
