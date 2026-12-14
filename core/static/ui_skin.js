/* ui_skin.js — выбор стиля интерфейса: «Прежний» (classic) или «Новый» (new).
 * Подключается синхронно в <head> каждой HTML-страницы (app.py, _inject_ui_skin), до отрисовки body,
 * поэтому страница сразу открывается в нужном стиле, без мигания.
 * Стиль хранится в localStorage['reestr_ui_skin'] и не зависит от темы: у каждого стиля
 * своя светлая и тёмная тема (localStorage['reestr_tracker_theme'], как и раньше).
 * Смена стиля перезагружает страницу: часть цветов задаётся в JS при загрузке скриптов.
 * Подробности: core/static/UI_SPEC.md, раздел «Два стиля». */
(function () {
  'use strict';
  var KEY = 'reestr_ui_skin';
  var skin = 'classic';
  try { if (localStorage.getItem(KEY) === 'new') skin = 'new'; } catch (e) {}
  document.documentElement.setAttribute('data-ui-skin', skin);

  // Цвет для JS-кода: uiC(прежний, новый). Нужен там, где цвет не попадает в CSS
  // (карты цветов этапов, canvas, value у input). В коде вызывается как (window.uiC||String)(a, b).
  window.uiC = function (oldColor, newColor) { return skin === 'new' ? newColor : oldColor; };

  function label() { return skin === 'new' ? 'Прежний стиль' : 'Новый стиль'; }
  function title() {
    return skin === 'new'
      ? 'Стиль интерфейса: новый. Нажмите, чтобы вернуть прежний'
      : 'Стиль интерфейса: прежний. Нажмите, чтобы включить новый';
  }
  function set(v) {
    v = v === 'new' ? 'new' : 'classic';
    try { localStorage.setItem(KEY, v); } catch (e) {}
    // Страница внутри iframe перезагружает всё окно, чтобы стиль везде был один.
    try { if (window.top !== window.self) { window.top.location.reload(); return; } } catch (e) {}
    location.reload();
  }
  function toggle() { set(skin === 'new' ? 'classic' : 'new'); }
  function bind(btn) {
    if (!btn || btn.__skinBound) return;
    btn.__skinBound = true;
    btn.setAttribute('title', title());
    btn.setAttribute('aria-label', title());
    btn.setAttribute('data-skin', skin);
    var lb = btn.querySelector('.skin-label');
    if (lb) lb.textContent = label();
    btn.addEventListener('click', function (e) { e.preventDefault(); toggle(); });
  }
  function bindAll() {
    var list = document.querySelectorAll('[data-skin-toggle]');
    for (var i = 0; i < list.length; i++) bind(list[i]);
  }
  window.trkSkin = { get: function () { return skin; }, set: set, toggle: toggle, bind: bind, label: label, title: title };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bindAll);
  else bindAll();
})();
