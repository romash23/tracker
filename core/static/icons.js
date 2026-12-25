/* icons.js — заменяет эмодзи на монохромные иконки Icons8 при отрисовке страницы.
 * Работает только с отображением: текст узлов не переписывается, эмодзи оборачивается в
 * <span class="ic ic-NAME">эмодзи</span>, поэтому textContent и вся логика скриптов прежние.
 * Не трогает: input, textarea, select/option, script, style, contenteditable, svg, canvas.
 * Нативные alert/confirm/prompt и заголовок вкладки браузера показывают эмодзи как раньше.
 * Работает только при <html data-ui-skin="new">, см. ui_skin.js. */
(function () {
  'use strict';
  // Иконки только в стиле «Новый». В «Прежнем» эмодзи остаются как есть (ui_skin.js ставит data-ui-skin).
  if (document.documentElement.getAttribute('data-ui-skin') !== 'new') return;
  if (window.__trkIcons) return; window.__trkIcons = true;
  var MAP = {"❌": "cancel", "📋": "clipboard", "✅": "checked-checkbox", "⚠": "error", "👥": "conference-call", "📅": "calendar", "🏢": "office", "➕": "plus", "🔗": "link", "✏": "pencil", "⏰": "alarm-clock", "📊": "bar-chart", "👤": "user", "🗑": "trash", "🌞": "sun", "🏠": "home", "🤒": "thermometer", "✈": "airplane-mode-on", "🚪": "exit", "🚀": "rocket", "💾": "save", "📁": "opened-folder", "🔄": "refresh", "👑": "crown", "🗂": "folder-tree", "📌": "map-pin", "🏆": "trophy", "📝": "note", "📥": "download", "🎉": "confetti", "📄": "document", "🏖": "beach", "🔥": "fire-element", "🚨": "siren", "⏳": "empty-hourglass", "🏷": "tag", "☀": "sun", "🆕": "new", "🔍": "search", "🗓": "calendar", "⬇": "download", "🌐": "globe", "📈": "statistics", "🎯": "goal", "📦": "box", "✨": "sparkles", "❓": "help", "🧩": "puzzle", "⚙": "settings", "📆": "calendar", "💬": "chat", "🧪": "test-tube", "⬆": "upload", "🏦": "bank", "⏱": "stopwatch", "👍": "thumb-up", "🩶": "hand", "🤖": "bot", "🔒": "lock", "📎": "attach", "👁": "visible", "🧭": "compass", "⚖": "scales", "📜": "scroll", "🔑": "key", "🥇": "medal", "🥈": "medal", "🥉": "medal", "🌙": "crescent-moon", "💼": "briefcase", "💡": "idea", "📂": "opened-folder", "🔖": "bookmark-ribbon", "⌛": "empty-hourglass", "💻": "laptop", "🎨": "paint-palette", "⭐": "star", "❄": "snowflake", "✔": "checked", "🔁": "repeat", "🗺": "map", "🛠": "maintenance", "🔔": "bell", "❔": "help", "👝": "purse", "📖": "book", "💤": "sleep", "🔎": "search", "📰": "news", "🍩": "pie-chart", "📓": "spiral-bound-booklet", "💓": "heart-with-pulse", "⏸": "pause", "✍": "ball-point-pen", "🔧": "wrench", "📍": "marker", "🤝": "handshake", "📞": "phone", "📧": "email", "✉": "mail", "📨": "inbox", "📩": "mail", "📤": "upload", "🖥": "monitor", "⌨": "keyboard", "📱": "smartphone", "☎": "phone", "🖨": "print", "🧬": "test-tube", "🔬": "test-tube", "🎬": "clapperboard", "📷": "camera", "📺": "tv", "🎵": "musical-notes", "🎧": "headphones", "🎤": "microphone", "🏅": "medal2", "🎖": "medal", "🎁": "gift", "🌟": "star", "💫": "sparkles", "⚡": "flash-on", "💥": "explosion", "❗": "high-importance", "➖": "minus", "🚧": "maintenance", "🔤": "abc", "🕒": "clock", "👻": "ghost", "✖": "multiply", "🌱": "sprout", "🍂": "autumn", "🏁": "flag", "⛔": "no-entry", "🙈": "closed-eye", "ℹ": "info", "▢": "dashboard-layout", "⇅": "sorting-arrows"}, DOTS = {"🔴": "danger", "🔵": "info", "🟢": "success", "🟡": "warning", "🟣": "violet", "⚪": "white", "⚫": "black"}, MEDAL = {"🥇": "gold", "🥈": "silver", "🥉": "bronze"};
  var RE = new RegExp('(' + '\u{274c}|\u{1f4cb}|\u{2705}|\u{26a0}|\u{1f465}|\u{1f4c5}|\u{1f3e2}|\u{2795}|\u{1f517}|\u{270f}|\u{23f0}|\u{1f4ca}|\u{1f464}|\u{1f5d1}|\u{1f31e}|\u{1f3e0}|\u{1f912}|\u{2708}|\u{1f6aa}|\u{1f680}|\u{1f4be}|\u{1f4c1}|\u{1f504}|\u{1f451}|\u{1f5c2}|\u{1f4cc}|\u{1f3c6}|\u{1f4dd}|\u{1f4e5}|\u{1f389}|\u{1f4c4}|\u{1f3d6}|\u{1f525}|\u{1f6a8}|\u{23f3}|\u{1f3f7}|\u{2600}|\u{1f195}|\u{1f50d}|\u{1f5d3}|\u{2b07}|\u{1f310}|\u{1f4c8}|\u{1f3af}|\u{1f4e6}|\u{2728}|\u{2753}|\u{1f9e9}|\u{2699}|\u{1f4c6}|\u{1f4ac}|\u{1f9ea}|\u{2b06}|\u{1f3e6}|\u{23f1}|\u{1f44d}|\u{1fa76}|\u{1f916}|\u{1f512}|\u{1f4ce}|\u{1f441}|\u{1f9ed}|\u{2696}|\u{1f4dc}|\u{1f511}|\u{1f947}|\u{1f948}|\u{1f949}|\u{1f319}|\u{1f4bc}|\u{1f4a1}|\u{1f4c2}|\u{1f516}|\u{231b}|\u{1f4bb}|\u{1f3a8}|\u{2b50}|\u{2744}|\u{2714}|\u{1f501}|\u{1f5fa}|\u{1f6e0}|\u{1f514}|\u{2754}|\u{1f45d}|\u{1f4d6}|\u{1f4a4}|\u{1f50e}|\u{1f4f0}|\u{1f369}|\u{1f4d3}|\u{1f493}|\u{23f8}|\u{270d}|\u{1f527}|\u{1f4cd}|\u{1f91d}|\u{1f4de}|\u{1f4e7}|\u{2709}|\u{1f4e8}|\u{1f4e9}|\u{1f4e4}|\u{1f5a5}|\u{2328}|\u{1f4f1}|\u{260e}|\u{1f5a8}|\u{1f9ec}|\u{1f52c}|\u{1f3ac}|\u{1f4f7}|\u{1f4fa}|\u{1f3b5}|\u{1f3a7}|\u{1f3a4}|\u{1f3c5}|\u{1f396}|\u{1f381}|\u{1f31f}|\u{1f4ab}|\u{26a1}|\u{1f4a5}|\u{2757}|\u{2796}|\u{1f6a7}|\u{1f524}|\u{1f552}|\u{1f47b}|\u{2716}|\u{1f331}|\u{1f342}|\u{1f3c1}|\u{26d4}|\u{1f648}|\u{1f534}|\u{1f535}|\u{1f7e2}|\u{1f7e1}|\u{1f7e3}|\u{26aa}|\u{26ab}|\u{2139}|\u{25a2}|\u{21c5}' + ')\\u{FE0F}?', 'gu');
  var SKIP = /^(SCRIPT|STYLE|TEXTAREA|INPUT|SELECT|OPTION|OPTGROUP|NOSCRIPT|CANVAS|SVG|TITLE|CODE|PRE)$/;
  function skip(el) {
    for (; el && el.nodeType === 1; el = el.parentNode) {
      if (SKIP.test(el.nodeName.toUpperCase())) return true;
      if (el.isContentEditable) return true;
      if (el.classList && (el.classList.contains('ic') || el.classList.contains('ic-dot') || el.classList.contains('no-ic'))) return true;
    }
    return false;
  }
  function make(e) {
    var s = document.createElement('span'), k = e.replace(/\uFE0F/g, '');
    if (DOTS[k]) s.className = 'ic-dot d-' + DOTS[k];
    else { s.className = 'ic ic-' + MAP[k] + (MEDAL[k] ? ' m-' + MEDAL[k] : ''); }
    s.setAttribute('aria-hidden', 'true');
    s.textContent = e;
    return s;
  }
  function doText(t) {
    var v = t.nodeValue; if (!v) return;
    RE.lastIndex = 0; if (!RE.test(v)) return;
    // Узел мог быть уже отсоединён (textContent переписан до срабатывания observer).
    if (!t.parentNode || skip(t.parentNode)) return;
    RE.lastIndex = 0;
    var f = document.createDocumentFragment(), last = 0, mm;
    while ((mm = RE.exec(v))) {
      if (mm.index > last) f.appendChild(document.createTextNode(v.slice(last, mm.index)));
      f.appendChild(make(mm[0])); last = mm.index + mm[0].length;
    }
    if (last < v.length) f.appendChild(document.createTextNode(v.slice(last)));
    t.parentNode.replaceChild(f, t);
  }
  function walk(root) {
    if (!root) return;
    if (root.nodeType === 3) return doText(root);
    if (root.nodeType !== 1 && root.nodeType !== 11) return;
    if (root.nodeType === 1 && skip(root)) return;
    var w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT), list = [], n;
    while ((n = w.nextNode())) list.push(n);
    for (var i = 0; i < list.length; i++) doText(list[i]);
  }
  function credit() {
    // Авторство иконок: бесплатная лицензия Icons8 требует видимую ссылку на icons8.com.
    try { if (window.self !== window.top) return; } catch (e) { return; }
    if (document.querySelector('.icons-credit')) return;
    var d = document.createElement('div');
    d.className = 'icons-credit no-ic';
    d.appendChild(document.createTextNode('Иконки: '));
    var a = document.createElement('a');
    a.href = 'https://icons8.com'; a.target = '_blank'; a.rel = 'noopener noreferrer';
    a.textContent = 'Icons8 (icons8.com)';
    d.appendChild(a);
    d.appendChild(document.createTextNode(', стиль Pulsar Line'));
    document.body.appendChild(d);
  }
  function start() {
    credit();
    walk(document.body);
    new MutationObserver(function (ms) {
      for (var i = 0; i < ms.length; i++) {
        var r = ms[i];
        if (r.type === 'characterData') doText(r.target);
        else for (var j = 0; j < r.addedNodes.length; j++) walk(r.addedNodes[j]);
      }
    }).observe(document.body, { childList: true, subtree: true, characterData: true });
  }
  if (document.body) start(); else document.addEventListener('DOMContentLoaded', start);
})();
