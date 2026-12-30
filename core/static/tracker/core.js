/* tracker/core.js — Ядро трекера: состояние, API, отрисовка вкладок (без изменений).
   Файлы грузятся строго по порядку: boot → core → ui → task_card → tabs (см. templates/tracker.html). */
/* Трекер задач — клиентская логика (standalone). v1.4 */
(function() {
'use strict';

var PERMS = window.REESTR_PERMS || {};
function hasPerm(k) { return !!PERMS[k]; }

var state = {
    employees: [], tasks: [], log: [], emoji: [], palette: [],
    departments: [], teams: [], holidays: {},
    allTags: [], tagPresets: [],
    statusLabels: {}, taskStatusLabels: {}, absenceTypes: {},
    calendar: null, heatmap: null, summary: null, summaryIsGrid: true,
    currentYM: '', currentEmployee: '', currentDepartment: '', currentTeam: '', currentDay: '',
    calViewMode: 'tasks', tskViewMode: 'all',
    tskDisplayMode: 'list', tskGridCols: 3, tskView: 'list',
    hmYM: '', hmDateFrom: '', hmDateTo: '',
    sumViewMode: 'grid', sumShowDayTotals: true, sumTaskRowMode: 'full',
    today: '', theme: 'dark', maskNames: false,
    currentUser: null,
    calExpandOnHover: true,
    tskCompactMode: false,
};

var MONTHS_RU = ['Январь','Февраль','Март','Апрель','Май','Июнь',
                 'Июль','Август','Сентябрь','Октябрь','Ноябрь','Декабрь'];

var CSRF = window.REESTR_CSRF || '';
window.__trkState = state;
var meta = document.querySelector('meta[name="csrf-token"]');
if (!CSRF && meta) CSRF = meta.getAttribute('content') || '';

var _tagDraft = [];
var _logExistingMode = 'me';
var _logExistingEmpId = '';

/* ============================================================
   УТИЛИТЫ
   ============================================================ */
function $(id) { return document.getElementById(id); }
function on(id, ev, fn) {
    var el = $(id);
    if (el) el.addEventListener(ev, fn);
    return el;
}
function escapeHtml(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function(c) {
        return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
    });
}
function maskName(name) {
    if (!state.maskNames) return name;
    var s = String(name == null ? '' : name);
    if (!s) return s;
    return s.split(/\s+/).map(function(w) {
        if (w.length <= 1) return w;
        return w[0] + new Array(w.length).join('*');
    }).join(' ');
}
function escName(name) { return escapeHtml(maskName(name)); }

function notify(msg, kind) {
    var n = $('trackerNotif'); if (!n) return;
    var isErr = (kind === 'error');
    n.className = 'tracker-notification show' + (isErr ? ' error' : '');
    clearTimeout(n._t);
    // PATCH v1.0.11: ошибка не автоскрывается — только по крестику или новому notify
    if (isErr) {
        n.innerHTML = '';
        var msgSpan = document.createElement('span');
        msgSpan.className = 'notif-msg';
        msgSpan.textContent = String(msg == null ? '' : msg);
        n.appendChild(msgSpan);
        var closeBtn = document.createElement('button');
        closeBtn.type = 'button';
        closeBtn.className = 'notif-close';
        closeBtn.setAttribute('aria-label', 'Закрыть');
        closeBtn.title = 'Закрыть';
        closeBtn.textContent = '×';
        closeBtn.addEventListener('click', function() {
            n.classList.remove('show');
            clearTimeout(n._t);
        });
        n.appendChild(closeBtn);
    } else {
        n.textContent = msg;
        n._t = setTimeout(function() { n.classList.remove('show'); }, 4500);
    }
}
window.__trackerNotify = notify;

/* ============================================================
   ЛОАДЕР
   ============================================================ */
var _reqCount = 0;
var _minHideTimer = null;
var LOADER_MIN_MS = 250;

function _setLoaderLabel(label) {
    var l = $('globalLoader');
    if (!l) return;
    var t = l.querySelector('.gl-text');
    if (!t) return;
    t.textContent = label || 'Загрузка…';
}
// PATCH v1.0.11: опциональный label — 'Сохранение…', 'Удаление…' и т.п.
// PATCH v1.0.12: стек меток параллельных запросов.
var _loaderStack = [];
function _showLoader(label) {
    _reqCount++;
    _loaderStack.push(label || '');
    if (_minHideTimer) { clearTimeout(_minHideTimer); _minHideTimer = null; }
    var l = $('globalLoader');
    if (l) l.classList.add('active');
    _setLoaderLabel(label);
}
function _hideLoader() {
    _reqCount = Math.max(0, _reqCount - 1);
    _loaderStack.pop();
    if (_reqCount > 0) {
        var top = _loaderStack.length ? _loaderStack[_loaderStack.length - 1] : '';
        _setLoaderLabel(top);
        return;
    }
    if (_minHideTimer) return;
    _minHideTimer = setTimeout(function() {
        if (_reqCount === 0) {
            var l = $('globalLoader');
            if (l) l.classList.remove('active');
            _setLoaderLabel('');
        }
        _minHideTimer = null;
    }, LOADER_MIN_MS);
}
(function() {
    var SEL = [
        'button', 'a[href]',
        '.tracker-tab', '.segmented button', '.dict-action-btn', '.btn',
        '.cal-nav-btn', '.period-arrow-btn', '.log-existing-tab',
        '.tracker-back-btn', '.theme-toggle-btn', '.mask-toggle-btn',
        '.user-btn', '.dict-add-btn', '.icon-picker-btn', '.emoji-btn',
        '.palette-dot', '.assignees-item', '.dept-multi-item',
        '.chart-bar', '.chart-slice', '.donut-legend-item.clickable',
        '.task-tag-chip.clickable',
    ].join(', ');
    document.addEventListener('click', function(e) {
        var t = e.target.closest(SEL);
        if (!t) return;
        if (t.disabled) return;
        if (t.dataset && t.dataset.noLoader === '1') return;
        _showLoader();
        setTimeout(_hideLoader, 0);
    }, true);
})();

function apiJson(url, options) {
    options = options || {};
    options.headers = Object.assign({}, options.headers || {});
    if (CSRF && options.method && options.method !== 'GET')
        options.headers['X-CSRF-Token'] = CSRF;
    if (!options.credentials) options.credentials = 'same-origin';
    if (!options.cache) options.cache = 'no-store';
    // PATCH v1.0.11: пробрасываем подпись загрузчика (options.label)
    _showLoader(options.label);
    return fetch(url, options).then(function(r) {
        if (r.status === 401) { location.href = '/login'; return new Promise(function(){}); }
        if (r.status === 403) {
            return r.text().then(function(t) {
                var m = 'Недостаточно прав';
                try { var j = JSON.parse(t); if (j.error) m += ': ' + j.error; } catch (e) {}
                throw new Error(m);
            });
        }
        if (!r.ok) {
            return r.text().then(function(t) {
                var msg = 'HTTP ' + r.status;
                try { var j = JSON.parse(t); if (j && j.code === 'outdated_client') msg = j.error; else if (j && j.error) msg += ' — ' + j.error; }
                catch (e) { if (t) msg += ' — ' + t.slice(0, 200); }
                throw new Error(msg);
            });
        }
        return r.json();
    }).finally(_hideLoader);
}

/* ============================================================
   ДАТЫ / ЧИСЛА
   ============================================================ */
function todayYM() {
    var t = new Date();
    return t.getFullYear() + '-' + String(t.getMonth() + 1).padStart(2, '0');
}
function todayISO() {
    var t = new Date();
    return t.getFullYear() + '-' + String(t.getMonth() + 1).padStart(2, '0') + '-' + String(t.getDate()).padStart(2, '0');
}
function isoFromDate(d) {
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
}
function parseISO(s) {
    var p = String(s).split('-');
    return new Date(parseInt(p[0], 10), parseInt(p[1], 10) - 1, parseInt(p[2], 10));
}
function addDaysISO(iso, delta) {
    var d = parseISO(iso);
    d.setDate(d.getDate() + delta);
    return isoFromDate(d);
}
function firstOfMonthISO(ym) { return ym + '-01'; }
function firstOfMonthISOFromDate(d) {
    var t = d || new Date();
    return t.getFullYear() + '-' + String(t.getMonth() + 1).padStart(2, '0') + '-01';
}
function getMondayISO() {
    var t = new Date();
    var wd = t.getDay();
    var diff = (wd === 0) ? -6 : (1 - wd);
    var mon = new Date(t.getTime() + diff * 86400000);
    return isoFromDate(mon);
}
function getSundayISO() {
    var mon = getMondayISO();
    var sun = new Date(new Date(mon + 'T00:00:00').getTime() + 6 * 86400000);
    return isoFromDate(sun);
}
function setDefaultWeekRange() {
    var a = $('sumDateFrom'), b = $('sumDateTo');
    if (a) a.value = getMondayISO();
    if (b) b.value = getSundayISO();
}
function setMonthRange() {
    var a = $('sumDateFrom'), b = $('sumDateTo');
    if (a) a.value = firstOfMonthISOFromDate(new Date());
    if (b) b.value = todayISO();
}
function formatDateHuman(iso) {
    try {
        var p = iso.split('-');
        return parseInt(p[2], 10) + ' ' + MONTHS_RU[parseInt(p[1], 10) - 1].toLowerCase() + ' ' + p[0];
    } catch (e) { return iso; }
}
function formatDateShort(iso) {
    try { var p = iso.split('-'); return parseInt(p[2], 10) + '.' + p[1]; }
    catch (e) { return iso; }
}
function formatHours(h) {
    h = Number(h) || 0;
    if (h === Math.floor(h)) return h + ' ч';
    return h.toFixed(2).replace(/0+$/, '').replace(/\.$/, '') + ' ч';
}
function shortHours(h) {
    h = Number(h) || 0;
    if (h === Math.floor(h)) return String(h);
    return h.toFixed(2).replace(/0+$/, '').replace(/\.$/, '');
}
function hoursClass(h) {
    h = Number(h) || 0;
    if (h <= 0) return '';
    if (h < 2) return 'hours-1';
    if (h < 4) return 'hours-2';
    if (h < 6) return 'hours-3';
    return 'hours-4';
}
function heatmapColor(hours) {
    return cellLightGreen(hours) || '';
}

function cellLightGreen(hours) {
    var h = Number(hours) || 0;
    if (h <= 0) return '';
    if (h > 24) h = 24;
    var yellow = [250, 235, 150];
    var green  = [110, 200, 140];
    var pink   = [250, 180, 200];
    var a, b, t;
    if (h <= 8) {
        a = yellow; b = green; t = h / 8;
    } else {
        a = green; b = pink; t = Math.min((h - 8) / 8, 1);
    }
    var r = Math.round(a[0] + (b[0] - a[0]) * t);
    var g = Math.round(a[1] + (b[1] - a[1]) * t);
    var bl = Math.round(a[2] + (b[2] - a[2]) * t);
    return 'rgb(' + r + ',' + g + ',' + bl + ')';
}

function initials(name) {
    var parts = String(name || '').trim().split(/\s+/);
    if (!parts.length) return '?';
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return (parts[0][0] + (parts[1][0] || '')).toUpperCase();
}
function statusClass(s) {
    if (s === 'done') return 'status-done';
    if (s === 'in_progress') return 'status-in_progress';
    if (s === 'planned') return 'status-planned';
    if (s === 'blocked') return 'status-blocked';
    return '';
}
function absenceIcon(t) {
    if (t === 'sick_leave') return '🤒';
    if (t === 'business_trip') return '✈️';
    if (t === 'vacation') return '🌞';
    if (t === 'remote') return '🏠';
    return '';
}
function absenceLabel(t) {
    var m = state.absenceTypes || {};
    if (m[t]) return m[t];
    if (t === 'sick_leave') return '🤒 Больничный';
    if (t === 'business_trip') return '✈️ Командировка';
    if (t === 'remote') return '🏠 Удаленка';
    return '🌞 Отпуск';
}
function absenceClass(t) {
    if (t === 'sick_leave') return 'sick_leave';
    if (t === 'business_trip') return 'business_trip';
    if (t === 'remote') return 'remote';
    return 'vacation';
}

/* ============================================================
   ТЕМА
   ============================================================ */
function applyTrkTheme(theme) {
    if (theme !== 'light' && theme !== 'dark') theme = 'dark';
    state.theme = theme;
    document.body.classList.remove('trk-theme-dark', 'trk-theme-light');
    document.body.classList.add('trk-theme-' + theme);
    document.documentElement.setAttribute('data-trk-theme', theme);
    try { localStorage.setItem('reestr_tracker_theme', theme); } catch (e) {}
    var icon = $('trkThemeIcon'), label = $('trkThemeLabel');
    if (icon) icon.textContent = theme === 'dark' ? '☀️' : '🌙';
    if (label) label.textContent = theme === 'dark' ? 'Светлая' : 'Тёмная';
}
(function initTheme() {
    var saved = 'dark';
    try { saved = localStorage.getItem('reestr_tracker_theme') || 'dark'; } catch (e) {}
    if (window.__trkTaskEditor && /^(light|dark)$/.test(window.__trkTaskEditor.theme)) saved = window.__trkTaskEditor.theme;
    applyTrkTheme(saved);
})();
on('trkThemeToggle', 'click', function() {
    applyTrkTheme(state.theme === 'dark' ? 'light' : 'dark');
});

/* ============================================================
   ОПЦИОНАЛЬНЫЙ РАЗВОРОТ ДНЯ
   ============================================================ */
function applyCalExpand(on) {
    state.calExpandOnHover = !!on;
    try { localStorage.setItem('tracker_cal_expand', on ? '1' : '0'); } catch (e) {}
    var grid = $('calGrid');
    if (grid) grid.setAttribute('data-expand', on ? 'on' : 'off');
    document.body.classList.toggle('cal-expand-off', !on);
    var btn = $('calExpandToggle');
    if (btn) btn.classList.toggle('active', on);
    var icon = $('calExpandIcon');
    var label = $('calExpandLabel');
    if (icon) icon.textContent = on ? '⤢' : '⤡';
    if (label) label.textContent = on ? 'Разворот дня: вкл' : 'Разворот дня: выкл';
}
(function initCalExpand() {
    var saved = '1';
    try { saved = localStorage.getItem('tracker_cal_expand') || '1'; } catch (e) {}
    applyCalExpand(saved === '1');
})();
on('calExpandToggle', 'click', function() {
    applyCalExpand(!state.calExpandOnHover);
});

/* ============================================================
   МАСКИРОВАНИЕ
   ============================================================ */
function applyMask(enabled) {
    state.maskNames = !!enabled;
    try { localStorage.setItem('reestr_tracker_mask', enabled ? '1' : '0'); } catch (e) {}
    window.__trkMaskNames = state.maskNames;
    if (typeof window.__trkOnMaskChange === 'function') {
        try { window.__trkOnMaskChange(state.maskNames); } catch (e) {}
    }
    var btn = $('trkMaskToggle');
    if (btn) btn.classList.toggle('active', state.maskNames);
    var icon = $('trkMaskIcon'), label = $('trkMaskLabel');
    if (icon) icon.textContent = state.maskNames ? '🙈' : '👁';
    if (label) label.textContent = state.maskNames ? 'Показать ФИО' : 'Маска ФИО';
}
(function initMask() {
    var saved = '0';
    try { saved = localStorage.getItem('reestr_tracker_mask') || '0'; } catch (e) {}
    applyMask(saved === '1');
})();
on('trkMaskToggle', 'click', function() {
    applyMask(!state.maskNames);
    renderDepartments();
    renderEmployees();
    renderTeams();
    renderTasks();
    renderHolidaysInline();
    if (state.calendar) renderCalendar();
    if (state.summary) {
        if (state.summaryIsGrid) renderSummaryGrid();
        else renderSummary();
    }
    if (state.heatmap) renderHeatmap();
});

/* ============================================================
   ТАБЫ
   ============================================================ */
document.querySelectorAll('.tracker-tab').forEach(function(tab) {
    tab.addEventListener('click', function() {
        var id = this.getAttribute('data-tab');
        document.querySelectorAll('.tracker-tab').forEach(function(t) {
            t.classList.toggle('active', t === tab);
        });
        document.querySelectorAll('.tracker-panel').forEach(function(p) {
            p.classList.toggle('active', p.id === 'panel-' + id);
        });
        try { localStorage.setItem('tracker_activeTab', id); } catch (e) {}
        if (id === 'tasks') renderTasksFull();
        if (id === 'completed' && typeof renderCompletedFull === 'function') renderCompletedFull();
        if (id === 'heatmap') loadHeatmap();
        if (id === 'summary') loadSummary();
        if (id === 'stats') {
            var a = $('stDateFrom'), b = $('stDateTo');
            if (a && !a.value) a.value = firstOfMonthISO(todayYM());
            if (b && !b.value) b.value = todayISO();
            loadStats();
        }
    });
});
(function restoreTab() {
    try {
        var savedDept = localStorage.getItem('tracker_calDept');
        if (savedDept) state.currentDepartment = savedDept;
    } catch (e) {}
})();

/* ============================================================
   SEGMENTED
   ============================================================ */
function setupSegmented(elId, initial, onChange) {
    var wrap = $(elId); if (!wrap) return;
    var btns = wrap.querySelectorAll('button');
    btns.forEach(function(b) {
        b.classList.toggle('active', b.getAttribute('data-mode') === initial);
        b.addEventListener('click', function() {
            btns.forEach(function(x) { x.classList.remove('active'); });
            this.classList.add('active');
            onChange(this.getAttribute('data-mode'));
        });
    });
}

/* ============================================================
   STATE
   ============================================================ */
window.__trkState = state;
window.__trkRenderSummaryGrid = function() {
    try { renderSummaryGrid(); } catch (e) { console.error(e); }
};

/* PATCH: не затираем внешний __trkOnSummaryRender — раньше он терялся
   при второй обёртке renderSummaryGrid (collapse-all v2). Теперь 
   вызываем оба: и внешний хук, и collapse-all-функцию. */
(function() {
    var _orig = renderSummaryGrid;
    renderSummaryGrid = function() {
        _orig.apply(this, arguments);
        // Сначала внешний хук (штриховки missing, future-даты)
        if (typeof window.__trkOnSummaryRender === 'function') {
            try { window.__trkOnSummaryRender(); } catch (e) { console.error(e); }
        }
    };
})();

/* === Bridge в window === */
window.__trkState = state;
window.__trkOpenDayModal = openDayModal;
window.__trkOpenTaskModal = openTaskModal;
window.__trkOpenTaskKindChooser = openTaskKindChooser;
window.__trkLoadSummary = loadSummary;   // PATCH: раньше не экспортировался — 
                                          // пилюли тегов в Своде не перерисовывали
window.__trkLoadStats = loadStats;
window.__trkRenderTasksFull = renderTasksFull;
window.__trkRenderCalendar = loadCalendar;
window.__trkLoadState = loadState;
window.__trkOpenLogModal = openLogModal;
window.__trkFillTaskSelect = fillTaskSelect;
window.__trkBindDayEntryActions = bindDayEntryActions;
window.__trkCanEditEntry = canEditEntry;
window.__trkCanDeleteEntry = canDeleteEntry;
window.__trackerNotify = notify;

/* Инициализация режима просмотра дневной карточки */
(function initDayViewMode() {
    var v = 'task';
    try { v = localStorage.getItem('tracker_day_view') || 'task'; } catch (e) {}
    if (v !== 'task' && v !== 'employee') v = 'task';
    state.dayViewMode = v;
})();

/* Обёртка renderDayList — диспатч по режиму */
var __origRenderDayList = renderDayList;
renderDayList = function(entries, totalHours, day) {
    var mode = state.dayViewMode || 'task';
    if (mode === 'employee' && typeof window.__trkRenderDayByEmployee === 'function') {
        try {
            var handled = window.__trkRenderDayByEmployee(entries, totalHours, day);
            if (handled) return;
        } catch (e) { console.error('[day-view]', e); }
    }
    return __origRenderDayList.call(this, entries, totalHours, day);
};

/* PATCH: __lastTaskCardData — чтобы PATCH 26/29 могли вставить 
   расширенную карточку задачи. Обёртка над openTaskCardModal сохраняет
   ответ в state. */
(function() {
    var _origOpenTaskCard = openTaskCardModal;
    openTaskCardModal = function(taskId) {
        var from = $('sumDateFrom') ? $('sumDateFrom').value : '';
        var to = $('sumDateTo') ? $('sumDateTo').value : '';
        if (!from || !to) {
            var t = new Date();
            from = firstOfMonthISOFromDate(t);
            to = todayISO();
        }
        var qs = '?task=' + encodeURIComponent(taskId)
            + '&from=' + encodeURIComponent(from) + '&to=' + encodeURIComponent(to);
        return apiJson('/api/tracker/task/card' + qs)
            .then(function(d) {
                if (!d.success) throw new Error(d.error || 'Ошибка');
                // PATCH: сохраняем данные для PATCH 26/29
                state.__lastTaskCardData = d;
                renderTaskCardModal(d);
                if (window.__trkTaskFeedRender) { try { window.__trkTaskFeedRender(d); } catch(e){} }
                if (window.__trkRenderTaskCardEmployees) {
                    try { window.__trkRenderTaskCardEmployees(d); } catch(e){}
                }
                if (window.__trkInjectTaskSummary) {
                    setTimeout(function() {
                        try { window.__trkInjectTaskSummary(); } catch(e){}
                    }, 80);
                }
                var m = $('taskCardModal'); if (m) m.classList.add('active');
            })
            .catch(function(err) {
                if (err && (err.message || '').indexOf('cancelled') !== -1) return;
                notify('❌ ' + (err.message || 'Ошибка'), 'error');
            });
    };
    window.__trkOpenTaskCardModal = openTaskCardModal;
})();

function trkRefreshAll() {
    return loadState().then(function() {
        return trkRefreshCurrentTab();
    });
}
function trkRefreshCurrentTab() {
    var activeTab = document.querySelector('.tracker-tab.active');
    var tabId = activeTab ? activeTab.getAttribute('data-tab') : '';
    var p = Promise.resolve();
    if (tabId === 'calendar') p = loadCalendar();
    else if (tabId === 'heatmap') p = loadHeatmap();
    else if (tabId === 'summary') p = loadSummary();
    else if (tabId === 'stats') p = loadStats();
    return p;
}
window.__trkRefreshAll = trkRefreshAll;
// П.4: окно справочника ответственных (responsibles.js, вне этого IIFE) перерисовывает карту после «Добавить».
window.kpRerender = function() { return kpRerender(); };
function loadState() {
    return apiJson('/api/tracker/state').then(function(d) {
        if(kp && kp.ldSession) return;
        if (!d.success) throw new Error(d.error || 'Ошибка загрузки');
        state.employees = d.employees || [];
        state.caStaff = d.ca_staff || [];   // сотрудники ЦА: только ответственные, в задачах и нагрузке не участвуют
        state.tasks = d.tasks || [];
        // Карточка могла изменить этапы/банки: недельный срез больше не актуален.
        if (typeof kp !== 'undefined') if(!kp.ldSession) kp.ld = null;
        state.mapStatuses = d.map_statuses || null;
        state.log = d.log || [];
        state.emoji = d.emoji || [];
        state.palette = d.palette || [];
        state.departments = d.departments || [];
        state.teams = d.teams || [];
        state.holidays = d.holidays || {};
        state.today = d.today || todayISO();
        state.allTags = d.all_tags || [];
        state.tagPresets = d.tag_presets || [];
        state.currentUser = d.current_user || null;
        if (d.status_labels) state.statusLabels = d.status_labels;
        if (d.task_status_labels) state.taskStatusLabels = d.task_status_labels;
        if (d.absence_types) state.absenceTypes = d.absence_types;
        if (d.permissions) { PERMS = d.permissions; window.REESTR_PERMS = PERMS; }
        renderDepartments();
        renderEmployees();
        renderTeams();
        renderTasks();
        renderHolidaysInline();
        renderPalette();
        renderEmojiGrid();
        fillDepartmentFilters();
        fillTeamFilters();
        fillEmployeeFilter();
        fillEmployeeSelect();
        fillTaskSelect();
        fillSummaryFilters();
        fillTagFilters();
        // PATCH 1.0.9: читаем сохранённый вид задач
        try {
            // 13.11: по умолчанию «Список»; новый ключ, чтобы старый сохранённый «tile» не перебивал
            var _tv109 = localStorage.getItem('tracker_tsk_view2');
            if (_tv109 !== 'tile') _tv109 = 'list';
            state.tskView = _tv109;
        } catch (e) { state.tskView = 'list'; }
        applyPermsToUI();
        try {
            state.tskCompactMode = (localStorage.getItem('tracker_tsk_compact') === '1');
        } catch (e) { state.tskCompactMode = false; }
    }).catch(function(err) {
        notify('❌ ' + (err.message || 'Ошибка'), 'error');
    });
}

function applyPermsToUI() {
    var map = [
        ['addEmployeeBtn', 'action.employee.create'],
        ['addDepartmentBtn', 'action.department.create'],
        ['addTeamBtn', 'action.team.create'],
        ['addTaskBtn', 'action.task.create'],
        ['addTaskBtn2', 'action.task.create'],
        ['dayAddBtn', 'action.log.create'],
        ['dayCopyPrevBtn', 'action.log.create'],
        ['dayClearBtn', 'action.log.delete.any'],
        ['trkMaskToggle', 'action.mask.use'],
    ];
    map.forEach(function(p) {
        var el = $(p[0]);
        if (el && !hasPerm(p[1])) el.style.display = 'none';
    });
}

/* ============================================================
   ОТДЕЛЫ
   ============================================================ */
function renderDepartments() {
    var list = $('departmentsList'), cnt = $('departmentsCount');
    if (!list) return;
    var deps = state.departments || [];
    if (cnt) cnt.textContent = deps.length;
    if (!deps.length) { list.innerHTML = '<div class="dict-empty">Пока нет банков</div>'; return; }
    var canEdit = hasPerm('action.department.edit');
    var canDel = hasPerm('action.department.delete');
    var html = '';
    deps.forEach(function(dep) {
        var count = (state.employees || []).filter(function(e) { return e.department_id === dep.id && !e.fired; }).length;
        var _head = dep.head_employee_id ? state.employees.find(function(e) { return e.id === dep.head_employee_id; }) : null;
        var _headTxt = _head ? '<span class="badge badge-dept">👤 ' + escName(_head.name) + '</span>' : '';
        var _hc = (dep.headcount === null || dep.headcount === undefined || dep.headcount === '') ? '–' : dep.headcount;
        html += '<div class="dict-item" data-id="' + escapeHtml(dep.id) + '">'
            + '<span class="dict-item-dot" style="background:' + escapeHtml(dep.color || '#7a9ab5') + '; box-shadow:0 0 8px ' + escapeHtml(dep.color || '#7a9ab5') + ';"></span>'
            + '<div class="dict-item-body"><div class="dict-item-name">' + escapeHtml(dep.name)
            + (dep.full_name && dep.full_name !== dep.name ? ' <span class="dict-item-full">' + escapeHtml(dep.full_name) + '</span>' : '') + '</div>'
            + '<div class="dict-bank-counts">штатная численность: <b>' + escapeHtml(String(_hc)) + '</b>\nфактическая численность: <b>' + count + '</b></div>'
            + (_headTxt ? '<div class="dict-item-meta">' + _headTxt + '</div>' : '')
            + '</div><div class="dict-actions">'
            + (canEdit ? '<button class="dict-action-btn" data-act="edit">✏️</button>' : '')
            + (canDel ? '<button class="dict-action-btn danger" data-act="delete">🗑</button>' : '')
            + '</div></div>';
    });
    list.innerHTML = html;
    list.querySelectorAll('.dict-item').forEach(function(item) {
        var id = item.getAttribute('data-id');
        var eb = item.querySelector('[data-act="edit"]');
        var db = item.querySelector('[data-act="delete"]');
        if (eb) eb.addEventListener('click', function() {
            var dep = state.departments.find(function(x) { return x.id === id; });
            if (dep) openDepartmentModal(dep);
        });
        if (db) db.addEventListener('click', function() { deleteDepartment(id); });
    });
}

/* ============================================================
   СОТРУДНИКИ
   ============================================================ */
function refreshEmployeeVacationViews(employeeId, keepCardOpen) {
    return loadState().then(function() {
        renderEmployees();
        if (keepCardOpen && employeeId) {
            var emp = (state.employees || []).find(function(x){ return x.id === employeeId; });
            if (emp) openEmployeeModal(emp, true);
        }
        if (state.currentTab === 'absence' && typeof window.__renderAbsenceTab === 'function') {
            try { window.__renderAbsenceTab(); } catch (e) { console.error(e); }
        }
    });
}
window.refreshEmployeeVacationViews = refreshEmployeeVacationViews;

function renderEmployees() {
    var list = $('employeesList'), cnt = $('employeesCount');
    if (!list) return;
    var caStaff = state.caStaff || [];
    if (cnt) cnt.textContent = state.employees.length + caStaff.length;
    if (!state.employees.length && !caStaff.length) { list.innerHTML = '<div class="dict-empty">Пока нет сотрудников</div>'; return; }
    var canCa = empCanCa();
    var canEdit = hasPerm('action.employee.edit');
    var canDel = hasPerm('action.employee.delete');
    if (!window.__empDictCollapsed) window.__empDictCollapsed = {};
    var collapsed = window.__empDictCollapsed;

    // карточка одного сотрудника
    function empCard(e) {
        var color = e.color || (window.uiC||String)('#00897b','#1c4415');
        var vac = (e.vacations || []).filter(function(v) { return (v.type||'vacation') === 'vacation'; }).length;
        var sick = (e.vacations || []).filter(function(v) { return v.type === 'sick_leave'; }).length;
        var trip = (e.vacations || []).filter(function(v) { return v.type === 'business_trip'; }).length;
        var remote = (e.vacations || []).filter(function(v) { return v.type === 'remote'; }).length;
        var other = (e.vacations || []).filter(function(v) { return v.type === 'other'; }).length;
        var badges = '';
        if (vac) badges += '<span class="badge badge-vac">🌞 ' + vac + '</span>';
        if (sick) badges += '<span class="badge badge-sick">🤒 ' + sick + '</span>';
        if (trip) badges += '<span class="badge badge-trip">✈️ ' + trip + '</span>';
        if (remote) badges += '<span class="badge badge-remote">🏠 ' + remote + '</span>';
        if (other) badges += '<span class="badge badge-other">📝 ' + other + '</span>';
        var metaArr = [];
        if (e.role) metaArr.push(escapeHtml(e.role));
        if (e.fired) metaArr.push('<span class="badge badge-fired">🚪 уволен ' + escapeHtml(e.fired_date || '') + '</span>');
        // эмодзи направления
        var dc = +e.dir_corp || 0, dr = +e.dir_retail || 0, dirEmo = '';
        if (dc > 0 && dr > 0) dirEmo = '🟣'; else if (dr > 0) dirEmo = '🔴'; else if (dc > 0) dirEmo = '🔵'; else dirEmo = '⚪';
        return '<div class="dict-item dict-emp-item' + (e.fired ? ' fired' : '') + '" data-id="' + escapeHtml(e.id) + '">'
            + '<span class="dict-item-dot" style="background:' + escapeHtml(color) + '; box-shadow:0 0 8px ' + escapeHtml(color) + ';"></span>'
            + '<div class="dict-item-body"><div class="dict-item-name">' + dirEmo + ' ' + escName(e.name) + '</div>'
            + (metaArr.length || badges ? '<div class="dict-item-meta">' + badges + metaArr.join(' ') + '</div>' : '')
            + '</div><div class="dict-actions">'
            + (canEdit ? '<button class="dict-action-btn" data-act="edit">✏️</button>' : '')
            + (canDel ? '<button class="dict-action-btn danger" data-act="delete">🗑</button>' : '')
            + '</div></div>';
    }

    // сотрудник ЦА: ответственный, без банка, направления, отсутствий и нагрузки
    function caCard(c) {
        var n = +c.tasks || 0;
        var meta = (c.role ? escapeHtml(c.role) + ' ' : '')
            + '<span class="badge badge-ca" title="Сколько задач, где сотрудник указан в «Ответственных»">👤 '
            + (n ? 'ответственный в ' + n + ' ' + empPluralTasks(n) : 'пока не назначен в задачах') + '</span>';
        return '<div class="dict-item dict-emp-item dict-ca-item" data-ca-id="' + escapeHtml(c.id) + '">'
            + '<span class="dict-item-dot" style="background:' + EMP_CA_COLOR + '; box-shadow:0 0 8px ' + EMP_CA_COLOR + ';"></span>'
            + '<div class="dict-item-body"><div class="dict-item-name">🏛 ' + escName(c.name) + '</div>'
            + '<div class="dict-item-meta">' + meta + '</div>'
            + '</div><div class="dict-actions">'
            + (canCa ? '<button class="dict-action-btn" data-act="edit" title="Изменить">✏️</button>' : '')
            + (canCa ? '<button class="dict-action-btn danger" data-act="delete" title="Удалить (если не указан в задачах)">🗑</button>' : '')
            + '</div></div>';
    }

    // группировка по банкам
    var deps = (state.departments || []).slice();
    var byDep = {};
    deps.forEach(function(d) { byDep[d.id] = []; });
    var noDep = [];
    state.employees.forEach(function(e) {
        if (e.department_id && byDep[e.department_id]) byDep[e.department_id].push(e);
        else noDep.push(e);
    });

    var html = '';
    function groupBlock(key, title, color, emps, cardFn) {
        if (!emps.length) return '';
        var isCol = !!collapsed[key];
        var caret = isCol ? '▸' : '▾';
        var dot = color ? '<span class="dict-item-dot" style="background:' + escapeHtml(color) + '; box-shadow:0 0 8px ' + escapeHtml(color) + ';"></span>' : '';
        var h = '<div class="dict-emp-group' + (isCol ? ' collapsed' : '') + '" data-gkey="' + escapeHtml(key) + '">'
            + '<div class="dict-emp-grouphead" data-gtoggle="' + escapeHtml(key) + '">'
            + '<span class="dict-emp-caret">' + caret + '</span>'
            + dot
            + '<span class="dict-emp-groupname">' + escapeHtml(title) + '</span>'
            + '<span class="dict-emp-groupcount">' + emps.length + '</span>'
            + '</div>'
            + '<div class="dict-emp-groupbody"' + (isCol ? ' style="display:none;"' : '') + '>';
        emps.forEach(function(e) { h += (cardFn || empCard)(e); });
        h += '</div></div>';
        return h;
    }
    html += groupBlock('__ca__', 'ЦА · ответственные', EMP_CA_COLOR, caStaff, caCard);
    deps.forEach(function(d) { html += groupBlock(d.id, d.name, d.color, byDep[d.id] || []); });
    html += groupBlock('__none__', 'Без банка', (window.uiC||String)('#94a3b8','#a0a0a0'), noDep);
    list.innerHTML = html || '<div class="dict-empty">Пока нет сотрудников</div>';

    // тоггл сворачивания группы
    list.querySelectorAll('[data-gtoggle]').forEach(function(hd) {
        hd.addEventListener('click', function() {
            var k = hd.getAttribute('data-gtoggle');
            collapsed[k] = !collapsed[k];
            renderEmployees();
        });
    });
    // кнопки сотрудника
    list.querySelectorAll('.dict-ca-item').forEach(function(item) {
        var cid = +item.getAttribute('data-ca-id');
        var find = function() { return (state.caStaff || []).find(function(x) { return +x.id === cid; }); };
        var eb = item.querySelector('[data-act="edit"]');
        var db = item.querySelector('[data-act="delete"]');
        item.addEventListener('click', function() { var c = find(); if (c) openCaStaffModal(c, true); });
        if (eb) eb.addEventListener('click', function(ev) { ev.stopPropagation(); var c = find(); if (c) openCaStaffModal(c); });
        if (db) db.addEventListener('click', function(ev) { ev.stopPropagation(); deleteCaStaff(cid); });
    });
    list.querySelectorAll('.dict-emp-item:not(.dict-ca-item)').forEach(function(item) {
        var id = item.getAttribute('data-id');
        var eb = item.querySelector('[data-act="edit"]');
        var db = item.querySelector('[data-act="delete"]');
        item.addEventListener('click', function() {
            var emp = state.employees.find(function(x) { return x.id === id; });
            if (emp) openEmployeeModal(emp, true);
        });
        if (eb) eb.addEventListener('click', function(ev) {
            ev.stopPropagation();
            var emp = state.employees.find(function(x) { return x.id === id; });
            if (emp) openEmployeeModal(emp);
        });
        if (db) db.addEventListener('click', function(ev) {
            ev.stopPropagation();
            deleteEmployee(id);
        });
    });
}

/* ============================================================
   КОМАНДЫ
   ============================================================ */
function renderTeams() {
    var list = $('teamsList'), cnt = $('teamsCount');
    if (!list) return;
    var teams = state.teams || [];
    if (cnt) cnt.textContent = teams.length;
    if (!teams.length) { list.innerHTML = '<div class="dict-empty">Пока нет команд</div>'; return; }
    var canEdit = hasPerm('action.team.edit');
    var canDel = hasPerm('action.team.delete');
    var html = '';
    teams.forEach(function(tm) {
        var mgr = state.employees.find(function(e) { return e.id === tm.manager_id; });
        var mgrName = mgr ? maskName(mgr.name) : '—';
        var dept = (state.departments || []).find(function(d) { return d.id === tm.department_id; });
        var deptName = dept ? dept.name : '';
        var mc = (tm.member_ids || []).length;
        html += '<div class="dict-item" data-id="' + escapeHtml(tm.id) + '">'
            + '<span class="dict-item-icon">👥</span>'
            + '<div class="dict-item-body"><div class="dict-item-name">' + escapeHtml(tm.name) + '</div>'
            + '<div class="dict-item-meta">'
            + (deptName ? '<span class="badge badge-dept">🏢 ' + escapeHtml(deptName) + '</span>' : '')
            + '<span class="badge badge-team">👤 ' + escapeHtml(mgrName) + '</span>'
            + '<span class="badge">👥 ' + mc + '</span>'
            + '</div></div><div class="dict-actions">'
            + (canEdit ? '<button class="dict-action-btn" data-act="edit">✏️</button>' : '')
            + (canDel ? '<button class="dict-action-btn danger" data-act="delete">🗑</button>' : '')
            + '</div></div>';
    });
    list.innerHTML = html;
    list.querySelectorAll('.dict-item').forEach(function(item) {
        var id = item.getAttribute('data-id');
        var eb = item.querySelector('[data-act="edit"]');
        var db = item.querySelector('[data-act="delete"]');
        if (eb) eb.addEventListener('click', function() {
            var tm = state.teams.find(function(x) { return x.id === id; });
            if (tm) openTeamModal(tm);
        });
        if (db) db.addEventListener('click', function() { deleteTeam(id); });
    });
}

/* ============================================================
   ПРАЗДНИКИ INLINE
   ============================================================ */
function renderHolidaysInline() {
    var list = $('holidaysInlineList'); if (!list) return;
    var grid = $('holidaysGrid') || list;
    var hol = state.holidays || {};
    var keys = Object.keys(hol).sort().slice(0, 80);
    if (!keys.length) { grid.innerHTML = '<div class="dict-empty">Нет праздников</div>'; return; }
    var html = '';
    keys.forEach(function(k) {
        html += '<div class="dict-item">'
            + '<span class="dict-item-icon">🎉</span>'
            + '<div class="dict-item-body"><div class="dict-item-name">' + escapeHtml(hol[k]) + '</div>'
            + '<div class="dict-item-meta">' + escapeHtml(k) + '</div>'
            + '</div></div>';
    });
    grid.innerHTML = html;
}

/* ============================================================
   ЗАДАЧИ
   ============================================================ */
function _deptBadgesForTask(t) {
    var ids = t.department_ids || [];
    if (!ids.length) return '';
    var names = ids.map(function(id) {
        var d = (state.departments || []).find(function(x) { return x.id === id; });
        return d ? d.name : id;
    });
    var limit = 2;
    var shown = names.slice(0, limit).map(function(n) {
        return '<span class="badge badge-dept">🏢 ' + escapeHtml(n) + '</span>';
    }).join('');
    if (names.length > limit) {
        shown += '<span class="badge badge-dept" title="' + escapeHtml(names.join(', ')) + '">+' + (names.length - limit) + '</span>';
    }
    return shown;
}
function _tagChipsForTask(t) {
    var tags = t.tags || [];
    if (!tags.length) return '';
    return tags.slice(0, 6).map(function(tag) {
        return '<span class="task-tag-chip">#' + escapeHtml(tag) + '</span>';
    }).join('');
}
function _completionBadge(t) {
    if (!t || !t.completion_kind) return '';
    var cls = t.completion_kind;
    var label = cls === 'early' ? '✅ Досрочно' : (cls === 'late' ? '⏰ С опозданием' : '✅ В срок');
    var extra = t.completed_at ? ' · ' + escapeHtml(t.completed_at) : '';
    // PATCH v1.0.9: помечаем автозакрытие в бейдже выполнения
    var auto = t.auto_closed_at ? ' 🤖' : '';
    var autoTitle = t.auto_closed_at ? (' title="Закрыто автоматически: ' + escapeHtml(t.auto_closed_at) + '"') : '';
    return '<span class="task-completion-badge ' + cls + '"' + autoTitle + '>' + label + extra + auto + '</span>';
}
function taskCardRow(t) {
    var meta = [];
    if (t.overdue) meta.push('<span class="badge badge-danger">⚠ просрочено</span>');
    if (t.status && t.status !== 'active') {
        var lbl = state.taskStatusLabels[t.status] || t.status;
        meta.push('<span class="badge">' + escapeHtml(lbl) + '</span>');
    }
    var db = _deptBadgesForTask(t);
    if (db) meta.push(db);
    if (t.curator) meta.push('<span class="badge badge-curator">👤 ' + escapeHtml(t.curator) + '</span>');
    if (t.start_date) meta.push('🚀 ' + escapeHtml(t.start_date));
    if (t.deadline) meta.push('⏰ ' + escapeHtml(t.deadline));
    if (t.assignees && t.assignees.length) {
        var names = t.assignees.map(function(aid) {
            var e = state.employees.find(function(x) { return x.id === aid; });
            return e ? maskName(e.name) : '?';
        }).slice(0, 3);
        meta.push('👥 ' + names.map(escapeHtml).join(', ') + (t.assignees.length > 3 ? ' +' + (t.assignees.length - 3) : ''));
    }
    var tagsHtml = '';
    var compBadge = _completionBadge(t);
    var canEdit = hasPerm('action.task.edit');
    var canDel = hasPerm('action.task.delete');
    return '<div class="dict-item" data-id="' + escapeHtml(t.id) + '">'
        + window.trkQuarterBadge(t.icon, 'dict-item-icon')
        + '<div class="dict-item-body"><div class="dict-item-name' + (t.overdue ? ' overdue' : '') + '">' + escapeHtml(t.name) + '</div>'
        + (meta.length ? '<div class="dict-item-meta">' + meta.join(' · ') + '</div>' : '')
        + (tagsHtml ? '<div class="dict-item-meta" style="margin-top:3px;">' + tagsHtml + '</div>' : '')
        + (compBadge ? '<div class="dict-item-meta" style="margin-top:3px;">' + compBadge + '</div>' : '')
        + '</div><div class="dict-actions">'
        + (canEdit ? '<button class="dict-action-btn" data-act="edit" title="Редактировать">✏️</button>' : '')
        + (canDel ? '<button class="dict-action-btn danger" data-act="delete" title="Удалить">🗑</button>' : '')
        + '</div></div>';
}
/* Список задач: одна строка на задачу — название, статус, банки, сроки; проблемы отдельной строкой */
/* «Карта проверок» — режим «Список»: таблица */
/* Аббревиатура ТБ: departments.short_name, иначе — первые буквы частей названия + «Б» (Северо-Западный банк → СЗБ) */
function trkDepAbbr(d) {
    if (!d) return '';
    var sn = String(d.short_name || '').trim();
    if (sn && /[A-Za-zА-Яа-яЁё]/.test(sn)) return sn;
    var nm = String(d.name || '').trim();
    if (!/банк\s*$/i.test(nm)) return nm;
    var base = nm.replace(/\s*банк\s*$/i, '').trim();
    var parts = base.split(/[\s-]+/).filter(Boolean);
    return parts.length ? parts.map(function(w) { return w.charAt(0).toUpperCase(); }).join('') + 'Б' : nm;
}
window.trkDepAbbr = trkDepAbbr;
/* Дней с начала проверки до сегодня; null — если старт не задан или в будущем */
function trkDaysSinceStart(t) {
    if (!t || !/^\d{4}-\d{2}-\d{2}$/.test(String(t.start_date || ''))) return null;
    var s = new Date(t.start_date + 'T00:00:00'), n = new Date(todayISO() + 'T00:00:00');
    var d = Math.round((n - s) / 86400000);
    return d >= 0 ? d : null;
}
var TRK_AUDIT_TYPES = ['АП', 'Другое'];
var TRK_KM_RE = /^\d{2}-\d{5}$/;
/* Маска КМ: только цифры, дефис после второй */
function trkKmMask(v) {
    var d = String(v || '').replace(/\D/g, '').slice(0, 7);
    return d.length > 2 ? d.slice(0, 2) + '-' + d.slice(2) : d;
}
document.addEventListener('input', function(e) {
    if (e.target && e.target.id === 'task_km') {
        e.target.value = trkKmMask(e.target.value);
        e.target.classList.remove('lead-invalid');
    }
});
/* ============================================================
   КАРТА ПРОВЕРОК — таблица «Список».
   По образцу «Таблицы текущих проектов» («Рейтинг и загрузка ТБ»):
   обрезка длинного текста («…» / «Скрыть», полный текст в подсказке),
   сортировка и фильтр по значениям из шапки столбца, выбор и порядок
   столбцов («☰ Колонки»), масштаб 0–100 %, компактный режим.
   Порядок/скрытые столбцы, масштаб и компактный режим хранятся в
   localStorage (tracker_kp_prefs); фильтры и сортировка — до перезагрузки.
   ============================================================ */
var KP_LS = 'tracker_kp_prefs';
var KP_PREFS_V = 2;  // v2: КМ перед «Итоговым документом», Руководитель/Участники перед «Баллами ТБ»
var KP_ST = { planning: 'Планирование', approved: 'Утверждена', active: 'Активна', done: 'Завершена', cancelled: 'Отменена' };
var KP_ST_RANK = { active: 1, approved: 2, planning: 3, done: 4, cancelled: 5 };
var kp = { order: null, hidden: {}, zoom: 100, compact: false, load: false, ld: null, filters: {}, sort: { id: '', dir: 0 }, open: {}, menu: null, base: [], direction: 'all' };
(function() {
    try {
        var p = JSON.parse(localStorage.getItem(KP_LS) || '{}');
        if (Array.isArray(p.order) && p.v === KP_PREFS_V) kp.order = p.order.map(String);  // другой версии — исходный порядок
        if (Array.isArray(p.hidden)) p.hidden.forEach(function(n) { kp.hidden[n] = true; });
        // п.14: «Компактно» и «Масштаб» убраны с панели — всегда обычный вид, сохранённые значения не применяются
        kp.load = p.load === true;
    } catch (e) {}
})();
function kpSavePrefs() {
    try { localStorage.setItem(KP_LS, JSON.stringify({ v: KP_PREFS_V, order: kp.order, hidden: Object.keys(kp.hidden), zoom: kp.zoom, compact: kp.compact, load: kp.load })); } catch (e) {}
}
function kpZoomScale(z) { return 0.5 + z / 200; }   // 100 % — обычный шрифт, 0 % — половина
function kpMuted() { return '<span class="kp-muted">—</span>'; }
function kpNumKey(v) { return (typeof v === 'number' && isFinite(v)) ? [0, v] : [2, 0]; }
function kpStrKey(v) { v = String(v == null ? '' : v).trim(); return v ? [1, v] : [2, 0]; }
function kpFlat(v) { return String(v == null ? '' : v).replace(/\s+/g, ' ').trim(); }
function kpCtx() {
    var deps = {}, emps = {}, extras = {};
    (state.departments || []).forEach(function(d) { deps[d.id] = d; });
    (state.employees || []).forEach(function(e) { emps[e.id] = e; });
    (state.tasks || []).forEach(function(x) { if (x.task_kind === 'other' && x.other_subkind === 'audit_extra' && x.parent_task_id) (extras[x.parent_task_id] = extras[x.parent_task_id] || []).push(x); });
    return {
        abbr: function(id) { var d = deps[id]; return d ? trkDepAbbr(d) : (id || ''); },
        full: function(id) { var d = deps[id]; return d ? (d.full_name || d.name) : (id || ''); },
        emp: function(id) { var e = emps[id]; return e ? maskName(e.name) : ''; },
        extras: extras
    };
}
function kpParts(t) { return (t.department_ids || []).filter(function(d) { return d !== t.lead_department; }); }
function kpTerm(t) {
    var prs = _trkTaskPeriods(t);
    return prs.length > 1
        ? prs.map(function(p) { return formatDateShort(p.start) + '–' + formatDateShort(p.end); }).join(' + ')
        : (t.start_date ? formatDateShort(t.start_date) : '') + (t.start_date && t.deadline ? '\u00a0→ ' : '') + (t.deadline ? formatDateShort(t.deadline) : '');
}
function kpScoreBanks(t) {
    var o = trkMapScores(t) || {};
    return Object.keys(o).filter(function(b) { return typeof o[b] === 'number' && o[b]; });
}
/* Обрезка: lim.words — по словам, lim.chars — по символам; в компактном режиме лимит меньше */
function kpCut(t, id, text, lim) {
    text = String(text == null ? '' : text);
    var flat = kpFlat(text), prev;
    if (!flat) return '';
    var k = kp.compact ? 0.6 : 1;
    if (lim.words) {
        var n = Math.max(2, Math.ceil(lim.words * k)), words = flat.split(' ');
        if (words.length <= n) return escapeHtml(text);
        prev = words.slice(0, n).join(' ');
    } else {
        var m = Math.max(8, Math.ceil(lim.chars * k));
        if (flat.length <= m) return escapeHtml(text);
        var sp = flat.lastIndexOf(' ', m);
        prev = flat.slice(0, sp > m * 0.6 ? sp : m);
    }
    var key = escapeHtml(t.id + ':' + id);
    if (kp.open[t.id + ':' + id]) {
        return '<span class="kp-full">' + escapeHtml(text) + '<button type="button" class="kp-less" data-kp-open="' + key + '" aria-expanded="true" title="Свернуть текст">Скрыть</button></span>';
    }
    prev = kpTrimTail(prev);
    var sp2 = prev.lastIndexOf(' '), head = sp2 > 0 ? prev.slice(0, sp2 + 1) : '', last = sp2 > 0 ? prev.slice(sp2 + 1) : prev;
    /* последнее слово и «…» не разрываются: кнопка не уходит одна на новую строку */
    return '<span class="kp-cut" data-full="' + escapeHtml(text) + '"><span class="kp-prev">' + escapeHtml(head) + '<span class="kp-tail">' + escapeHtml(last)
        + '<button type="button" class="kp-more" data-kp-open="' + key + '" aria-expanded="false" aria-label="Показать текст полностью" title="Показать полностью">…</button></span></span></span>';
}
/* обрезка не заканчивается предлогом/союзом и знаками: «риска на …» → «риска …» */
var KP_TAIL_WORDS = { 'в':1,'во':1,'на':1,'и':1,'с':1,'со':1,'по':1,'к':1,'ко':1,'о':1,'об':1,'от':1,'до':1,'из':1,'за':1,'для':1,'при':1,'а':1,'или':1,'не':1,'у':1,'под':1,'над':1,'без':1,'через':1,'части':0 };
function kpTrimTail(p) {
    p = p.replace(/[\s,.;:(\u2013\u2014-]+$/, '');
    for (var i = 0; i < 3; i++) {
        var sp = p.lastIndexOf(' '); if (sp <= 0) break;
        var w = p.slice(sp + 1).toLowerCase().replace(/^[(«"]+/, '');
        if (!KP_TAIL_WORDS[w] && !/^[(«"]+$/.test(p.slice(sp + 1))) break;
        p = p.slice(0, sp).replace(/[\s,.;:(\u2013\u2014-]+$/, '');
    }
    return p;
}
var TRK_OTHER_STATUSES = ['План', 'В работе', 'Оценка', 'Завершено', 'Отмена'];
function trkOtherStatus(t) {
    if (t && TRK_OTHER_STATUSES.indexOf(t.map_status) >= 0) return t.map_status;
    return ({planning:'План', approved:'План', active:'В работе', done:'Завершено', cancelled:'Отмена'})[(t || {}).status] || 'План';
}
window.trkOtherStatus = trkOtherStatus;
var KP_COLS = [
    { id: 'no', label: '№',
      vals: function(t) { return t.map_no ? [String(t.map_no)] : []; },
      sort: function(t) { var n = parseFloat(String(t.map_no || '').replace(',', '.')); return isFinite(n) ? [0, n] : kpStrKey(t.map_no); },
      cell: function(t) { return '<td class="kp-no">' + (t.map_no ? escapeHtml(t.map_no) : kpMuted()) + '</td>'; } },
    { id: 'name', label: 'Проверка',
      vals: function(t) { return kpFlat(t.name) ? [kpFlat(t.name)] : []; },
      sort: function(t) { return kpStrKey(t.name); },
      cell: function(t, c) {
          var sub = '';
          if ((t.task_kind || 'audit') === 'other') {
              var par = t.parent_task_id ? (state.tasks || []).find(function(x) { return x.id === t.parent_task_id; }) : null;
              // хвост п.12: подвид уже стоит в столбце «Тип» под «Прочее»; здесь — только если есть родительская проверка
              if (par) sub = '<div class="kp-sub">' + escapeHtml(TRK_OTHER_SUB[t.other_subkind] || TRK_OTHER_SUB.other) + ' · ' + escapeHtml(par.name) + '</div>';
          } else if (c.extras[t.id]) sub = '<div class="kp-sub">🧩 доп. задач: ' + c.extras[t.id].length + '</div>';
          var docs = Array.isArray(t.orders) ? t.orders.filter(function(o) { return o && (o.value || o.description); }) : [];
          if (docs.length) sub += '<div class="kp-sub kp-docs" title="' + escapeHtml(docs.map(function(o) { return window.trkDocTypeLabel(o) + ': ' + (o.description || o.value); }).join('\n')) + '">📄 документов: ' + docs.length + '</div>';
          return '<td class="kp-name"><span class="dict-item-name">' + kpCut(t, 'name', t.name || '', { words: 8 }) + '</span>' + sub + '</td>';
      } },
    { id: 'dir', label: 'Напр.',
      vals: function(t) { var s = trkDirShort(t.task_type); return s ? [s + ' — ' + trkDirLabel(t.task_type).toLowerCase()] : []; },
      sort: function(t) { return kpStrKey(t.task_type); },
      cell: function(t) { return '<td class="kp-dir" title="' + escapeHtml(t.task_type || 'не указано') + '">' + (trkDirShort(t.task_type) || kpMuted()) + '</td>'; } },
    { id: 'pocket', label: 'Карман',
      vals: function(t) { var p = kpFlat(t.pocket); return p ? [p] : []; },
      sort: function(t) { return kpStrKey(t.pocket); },
      cell: function(t) { var p = String(t.pocket || '').trim(); return '<td class="kp-pocket kp-pocket-plain">' + (p ? kpCut(t, 'pocket', p, { chars: 26 }) : kpMuted()) + '</td>'; } },
    { id: 'type', label: 'Тип',
      vals: function(t) { var a = t.task_kind === 'other' ? 'Прочее' : kpFlat(t.audit_type); return a ? [a] : []; },
      sort: function(t) { return kpStrKey(t.task_kind === 'other' ? 'Прочее' : t.audit_type); },
      cell: function(t) {
          if (t.task_kind === 'other') return '<td class="kp-type">Прочее<div class="kp-sub">' + escapeHtml(TRK_OTHER_SUB[t.other_subkind] || TRK_OTHER_SUB.other) + '</div></td>';
          var a = String(t.audit_type || '').trim();
          return '<td class="kp-type">' + (a ? escapeHtml(a) : kpMuted()) + (t.map_activity && t.map_activity !== a ? '<div class="kp-sub">' + kpCut(t, 'activity', t.map_activity, { words: 3 }) + '</div>' : '') + '</td>';
      } },
    { id: 'cur', label: 'Ответственные',
      vals: function(t) { return [(t.curator && t.curator !== 'нет') ? kpFlat(t.curator) : 'не указан']; },
      sort: function(t) { return (t.curator && t.curator !== 'нет') ? kpStrKey(t.curator) : [2, 0]; },
      /* п.4: несколько ответственных; имя вне справочника — ⚠ (разбор в «👤 Ответственные») */
      cell: function(t) { return '<td class="kp-cur">' + (window.trkRespCellHtml ? window.trkRespCellHtml(t.curator) : ((t.curator && t.curator !== 'нет') ? escapeHtml(t.curator) : '<span class="kp-warn">не указан</span>')) + '</td>'; } },
    /* «Статус АП» — этап из файла карты (tasks.map_status), по нему считается нагрузка ТБ; выбор — только из статусов файла */
    /* v1.17: единственный столбец статуса. Значение — «Статус АП»; цвет плашки и статус трекера (календарь, статистика)
       следуют за ним. У проверок без «Статуса АП» показывается статус трекера. */
    { id: 'mapst', label: 'Статус АП',
      vals: function(t) { var m = kpFlat(t.map_status); if (m) return [m]; var sv = t.status || 'active'; return [(KP_ST[sv] || sv) + ' (без статуса АП)']; },
      sort: function(t) { return t.map_status ? [0, kpMapStRank(t.map_status)] : [1, KP_ST_RANK[t.status || 'active'] || 9]; },
      cell: function(t) {
          const isOther = t.task_kind === 'other';
          var m = String(t.map_status || '').trim(), ed = hasPerm('action.task.edit'), sv = t.status || 'active';
          var k = isOther ? (m === 'В работе' ? 1 : 0) : TRK_LOAD_K[m.toLowerCase()];
          var inner = m ? '<span class="task-card-badge status-' + escapeHtml(sv) + ' kp-mapst kp-ms-' + kpMsKey(m) + '" title="' + escapeHtml(m + (k ? (t.task_kind === 'other' ? ' — нагрузка в неделю' : ' — коэффициент нагрузки ' + String(k).replace('.', ',')) : ' — в нагрузке ТБ не учитывается') + ' · статус трекера: ' + (KP_ST[sv] || sv) + kpPlanNote(t)) + '">' + escapeHtml(m) + '</span>'
              : '<span class="task-card-badge status-' + escapeHtml(sv) + '" title="«Статус АП» не задан, показан статус трекера">' + escapeHtml(KP_ST[sv] || sv) + '</span>';
          return '<td class="kp-mapst-td">' + (ed ? '<button type="button" class="kp-edit" data-kp-edit="mapst" title="Изменить «Статус АП»">' + inner + '</button>' : inner) + '</td>';
      } },
    { id: 'planend', label: 'Дата план. заверш.', wrap: true,
      vals: function(t) { var e = kpMapEnd(t), p = e ? kpFmtD(e) : ''; return p ? [p] : []; },
      sort: function(t) { return kpStrKey(kpMapEnd(t)); },
      cell: function(t) {
          var e = kpMapEnd(t), txt = e ? kpFmtD(e) : '', od = kpOverdue(t), ed = hasPerm('action.task.edit');
          /* бэклог п.3: срок 0–7 дн. — жёлто-бежевая подсветка (дни = «Дата план. заверш.» − сегодня) */
          var dl = kpDaysLeft(t), soon = !od && dl !== null && dl >= 0 && dl <= 7;
          var inner = txt ? '<span class="kp-end' + (od ? ' kp-overdue' : (soon ? ' kp-soon' : '')) + '" title="' + escapeHtml(od ? 'Просрочено ' + (dl !== null ? (-dl) + ' дн.: ' : '') + (t.task_kind === 'other' ? 'период должен был закончиться ' : 'этап должен был закончиться ') + txt + ', а статус не обновлён' : (t.task_kind === 'other' ? 'Окончание периода' : 'Окончание текущего этапа') + (dl !== null ? ' · ' + kpDaysLeftTxt(dl) : '')) + '">' + escapeHtml(txt) + '</span>' : kpMuted();
          return '<td class="kp-planend' + (od ? ' kp-planend-od' : '') + '">' + (ed ? '<button type="button" class="kp-edit" data-kp-edit="mapst" title="' + (t.task_kind === 'other' ? 'Изменить статус и окончание периода' : 'Изменить «Статус АП» и дату окончания этапа') + '">' + inner + '</button>' : inner) + '</td>';
      } },
    { id: 'lead', label: 'Руководитель',
      vals: function(t, c) { return t.lead_department ? [c.abbr(t.lead_department)] : (t.map_lead_tb ? [kpFlat(t.map_lead_tb)] : []); },
      sort: function(t, c) { return kpStrKey(t.lead_department ? c.abbr(t.lead_department) : t.map_lead_tb); },
      cell: function(t, c) {
          return '<td class="kp-lead">' + (t.lead_department
              ? '<span title="' + escapeHtml(c.full(t.lead_department) + (t.lead_employee ? ' → ' + c.emp(t.lead_employee) : '')) + '">' + escapeHtml(c.abbr(t.lead_department)) + '</span>'
              : (t.map_lead_tb ? '<span class="kp-maptxt" title="Из таблицы, банка нет в справочнике">' + escapeHtml(t.map_lead_tb) + '</span>' : kpMuted())) + '</td>';
      } },
    { id: 'parts', label: 'Участники',
      vals: function(t, c) { var p = kpParts(t).map(c.abbr); return p.length ? p : (t.map_participants ? [kpFlat(t.map_participants)] : []); },
      sort: function(t, c) { return kpStrKey(kpParts(t).map(c.abbr).join(', ') || t.map_participants); },
      cell: function(t, c) {
          var ids = kpParts(t), p = ids.map(c.abbr);
          return '<td class="kp-parts"' + (ids.length ? ' title="' + escapeHtml(ids.map(c.full).join(', ')) + '"' : '') + '>'
              + (p.length ? escapeHtml(p.join(', ')) : (t.map_participants ? '<span class="kp-maptxt" title="Из таблицы">' + escapeHtml(t.map_participants) + '</span>' : kpMuted())) + '</td>';
      } },
    /* «Комментарий» — то же поле, что «📁 Комментарии» в окне проверки (tasks.folder); только администратору */
    { id: 'comment', label: 'Комментарий', admin: true,
      vals: function(t) { var f = kpFlat(t.folder); return f ? [f.length > 80 ? f.slice(0, 80) + '…' : f] : []; },
      sort: function(t) { return kpStrKey(t.folder); },
      cell: function(t) { var cm = String(t.folder || '').trim(); return '<td class="kp-comment">' + (cm ? kpCut(t, 'comment', cm, { words: 60 }) : kpMuted()) + '</td>'; } },
    { id: 'km', label: 'КМ',
      vals: function(t) { var k = kpFlat(t.km); return k ? [k] : []; },
      sort: function(t) { return kpStrKey(t.km); },
      cell: function(t) { var k = String(t.km || '').trim(); return '<td class="kp-km">' + (k ? escapeHtml(k) : kpMuted()) + '</td>'; } },
    { id: 'fdoc', label: 'Итоговый документ', wrap: true,
      vals: function(t) { var f = kpFlat(t.final_doc_no); return f ? [f] : []; },
      sort: function(t) { return kpStrKey(t.final_doc_no); },
      cell: function(t) { var f = String(t.final_doc_no || '').trim(); return '<td class="kp-fdoc">' + (f ? kpCut(t, 'fdoc', f, { chars: 24 }) : kpMuted()) + '</td>'; } }
];
/* короткие подписи в шапке (в «☰ Колонки» и меню столбца — полные): узкий столбец без переносов посреди слова */
var KP_HYPH = { lead: 'Рук. ТБ', planend: 'Дата&nbsp;план. заверш.', comment: 'Коммент.', fdoc: 'Итог. док.' };
function kpAllCols() {
    var isAdm = !!(state.currentUser && /^(admin|superadmin)$/.test(state.currentUser.role));
    return KP_COLS.filter(function(c) { return !c.admin || isAdm; });
}
function kpColById(id) { return KP_COLS.find(function(c) { return c.id === id; }) || null; }
/* порядок: сохранённый (без устаревших столбцов) + новые столбцы в исходных местах в конце */
function kpOrder() {
    var all = kpAllCols().map(function(c) { return c.id; });
    var ord = (kp.order || []).filter(function(id) { return all.indexOf(id) >= 0; });
    all.forEach(function(id, i) {
        if (ord.indexOf(id) >= 0) return;
        var prev = i ? ord.indexOf(all[i - 1]) : -1;  // новый столбец — сразу за своим соседом из исходного порядка
        ord.splice(prev + 1, 0, id);
    });
    return ord;
}
function kpVisCols() {
    var v = kpOrder().filter(function(id) { return !kp.hidden[id]; }).map(kpColById);
    return v.length ? v : [kpColById('name')];
}
function kpActiveFilters() {
    return Object.keys(kp.filters).filter(function(id) { var f = kp.filters[id]; return f && (f.nonEmpty || f.values); });
}
function kpPasses(t, c) {
    var ids = Object.keys(kp.filters);
    for (var i = 0; i < ids.length; i++) {
        var f = kp.filters[ids[i]], col = kpColById(ids[i]);
        if (!col || !f) continue;
        var vs = col.vals(t, c);
        if (f.nonEmpty && !vs.length) return false;
        if (f.values) {
            if (!vs.length) vs = [''];
            if (!vs.some(function(v) { return Object.prototype.hasOwnProperty.call(f.values, v); })) return false;
        }
    }
    return true;
}
/* фильтры и сортировка из шапки; без сортировки — прежний порядок (по дедлайну) */
function kpApply(tasks) {
    var c = kpCtx();
    kp.base = tasks.slice();
    var out = tasks.filter(function(t) { return kpPasses(t, c); });
    var col = kp.sort.dir ? kpColById(kp.sort.id) : null, dir = kp.sort.dir;
    if (col) {
        out.sort(function(a, b) {
            var x = col.sort(a, c), y = col.sort(b, c);
            if (x[0] !== y[0]) return x[0] - y[0];   // пустые всегда внизу
            var r = x[0] === 0 ? x[1] - y[1] : (x[0] === 1 ? String(x[1]).localeCompare(String(y[1]), 'ru', { numeric: true, sensitivity: 'base' }) : 0);
            return r * dir;
        });
    }
    return out;
}
/* п.1: гибкий «Комментарий» — до 400 px (компактно 300), а если таблица не помещается
   в видимую область карты, столбец ужимается на величину переполнения, но не уже 240 px (компактно 200).
   Ширина передаётся CSS-переменной --kp-cmt-w на #tasksFullList. */
/* п.13: ширина столбцов мышью, как в Excel. Хранится только в памяти вкладки (kp.colW):
   переживает перерисовку карты, сбрасывается при перезагрузке страницы, в БД не пишется.
   Двойной щелчок по границе — вернуть ширину по содержимому. */
var KP_COLW_MIN = 40, KP_COLW_MAX = 900;
function kpColWCss() {
    var el = document.getElementById('kpColWStyle');
    if (!el) { el = document.createElement('style'); el.id = 'kpColWStyle'; document.head.appendChild(el); }
    var css = '', cw = kp.colW || {};
    kpVisCols().forEach(function(col, i) {
        var w = cw[col.id]; if (!w) return;
        var n = ':nth-child(' + (i + 1) + ')';
        css += '#tasksFullList .kp-table > thead > tr > th' + n + ', #tasksFullList .kp-table > tbody > tr.kp-row > td' + n
            + ' { width:' + w + 'px !important; min-width:' + w + 'px !important; max-width:' + w + 'px !important; box-sizing:border-box; overflow:hidden; overflow-wrap:anywhere; white-space:normal; }\n';
    });
    if (el.textContent !== css) el.textContent = css;
}
function kpColRzStart(e) {
    var h = e.target && e.target.closest && e.target.closest('#tasksFullList .kp-colrz');
    if (!h || e.button !== 0) return;
    e.preventDefault(); e.stopPropagation();
    var th = h.parentElement, id = h.getAttribute('data-kp-rz'), list = $('tasksFullList');
    var x0 = e.clientX, w0 = th.getBoundingClientRect().width;
    kp.colW = kp.colW || {};
    document.body.classList.add('kp-col-resizing'); h.classList.add('kp-colrz-on');
    try { h.setPointerCapture(e.pointerId); } catch (x) {}
    function mv(ev) {
        var w = Math.max(KP_COLW_MIN, Math.min(KP_COLW_MAX, Math.round(w0 + ev.clientX - x0)));
        if (kp.colW[id] === w) return;
        kp.colW[id] = w; kpColWCss();
        if (id === 'comment' && list) { list.style.setProperty('--kp-cmt-w', w + 'px'); list.setAttribute('data-kp-cmt-w', String(w)); }
    }
    function up() {
        h.removeEventListener('pointermove', mv); h.removeEventListener('pointerup', up); h.removeEventListener('pointercancel', up);
        document.body.classList.remove('kp-col-resizing'); h.classList.remove('kp-colrz-on');
        if (list && id !== 'comment') kpFitComment(list);
    }
    h.addEventListener('pointermove', mv); h.addEventListener('pointerup', up); h.addEventListener('pointercancel', up);
}
document.addEventListener('pointerdown', kpColRzStart, true);
document.addEventListener('click', function(e) { if (e.target && e.target.closest && e.target.closest('#tasksFullList .kp-colrz')) { e.preventDefault(); e.stopPropagation(); } }, true);
document.addEventListener('dblclick', function(e) {
    var h = e.target && e.target.closest && e.target.closest('#tasksFullList .kp-colrz'); if (!h) return;
    e.preventDefault(); e.stopPropagation();
    if (kp.colW) delete kp.colW[h.getAttribute('data-kp-rz')];
    kpColWCss(); kpFitComment($('tasksFullList'));
}, true);
function kpFitComment(list) {
    try {
        if (!list || !list.classList || !list.classList.contains('kp-wrap')) return;
        kpColWCss();
        list.style.removeProperty('--kp-cmt-w');
        var t = list.querySelector('table.kp-table');
        if (!t || !t.querySelector('td.kp-comment') || !list.clientWidth) return;
        kpWatchTable(list, t);
        /* ширину «Комментария» задал пользователь мышью — не подгоняем */
        var uw = kp.colW && kp.colW.comment;
        if (uw) { list.style.setProperty('--kp-cmt-w', uw + 'px'); list.setAttribute('data-kp-cmt-w', String(uw)); return; }
        var cmp = list.classList.contains('kp-compact');
        var max = cmp ? 300 : 400, min = cmp ? 200 : 240, w = max;
        for (var i = 0; i < 6; i++) {
            /* scrollWidth округляется, а ширина таблицы бывает дробной (1369.95):
               берём большее из scrollWidth и ceil(ширины таблицы), допуск 0 */
            var over = Math.max(list.scrollWidth, Math.ceil(t.getBoundingClientRect().width)) - list.clientWidth;
            if (over <= 0) break;
            var nw = Math.max(min, Math.floor(w - over));
            if (nw >= w) break;
            w = nw;
            list.style.setProperty('--kp-cmt-w', w + 'px');
        }
        list.setAttribute('data-kp-cmt-w', String(w));
    } catch (e) { console.warn('[kpFitComment]', e); }
}
/* Ширина таблицы может измениться уже после подгонки (догрузка шрифта, поздняя
   перерисовка значков): следим за самой таблицей и подгоняем повторно, только
   если появилось переполнение. Повторная подгонка даёт тот же размер, цикла нет. */
function kpWatchTable(list, t) {
    if (typeof ResizeObserver !== 'function' || !t) return;
    if (!list._kpTblRO) list._kpTblRO = new ResizeObserver(function() {
        if (list._kpTblRaf) return;
        list._kpTblRaf = requestAnimationFrame(function() {
            list._kpTblRaf = 0;
            var tt = list.querySelector('table.kp-table');
            if (!tt || !list.clientWidth) return;
            var over = Math.max(list.scrollWidth, Math.ceil(tt.getBoundingClientRect().width)) - list.clientWidth;
            if (over > 0) kpFitComment(list);
            kpStickHeadSoon();
        });
    });
    if (list._kpTblObs !== t) { list._kpTblRO.disconnect(); list._kpTblRO.observe(t); list._kpTblObs = t; }
}
function kpWatchFit(list) {
    if (!list || list._kpFitRO || typeof ResizeObserver !== 'function') return;
    var lastW = list.clientWidth;
    list._kpFitRO = new ResizeObserver(function() {
        if (list.clientWidth === lastW || list._kpFitRaf) return;
        list._kpFitRaf = requestAnimationFrame(function() {
            list._kpFitRaf = 0; lastW = list.clientWidth;
            if (list.querySelector('table.kp-table')) kpFitComment(list);
        });
    });
    list._kpFitRO.observe(list);
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(function() { kpFitComment(list); });
}
/* п.13: закреплённая шапка карты. Прокручивается окно, а не #tasksFullList (у него overflow:auto
   ради горизонтальной прокрутки), поэтому position:sticky у th не срабатывает. Сдвигаем шапку
   translateY так, чтобы она стояла сразу под закреплённой панелью вкладок. Если список сам
   прокручивается по вертикали, работает обычный sticky и сдвиг не нужен. */
function kpStickHead() {
    var list = $('tasksFullList'), t = list && list.querySelector('table.kp-table');
    if (!t || !t.tHead) return;
    var y = 0;
    if (list.offsetParent !== null && list.scrollHeight <= list.clientHeight + 1) {
        var top = 0;
        ['.tracker-header', '.tracker-tabs'].forEach(function(s) {
            var b = document.querySelector(s); if (!b) return;
            var p = getComputedStyle(b).position; if (p !== 'sticky' && p !== 'fixed') return;
            var r = b.getBoundingClientRect(); if (r.height) top = Math.max(top, r.bottom);
        });
        var tr = t.getBoundingClientRect(), hh = t.tHead.getBoundingClientRect().height;
        y = Math.max(0, Math.min(top - tr.top, tr.height - hh - 1));
    }
    y = Math.round(y);
    if (t._kpThY !== y) { t._kpThY = y; t.style.setProperty('--kp-th-y', y + 'px'); t.classList.toggle('kp-head-stuck', y > 0); }
}
var _kpStickRaf = 0;
function kpStickHeadSoon() { if (_kpStickRaf) return; _kpStickRaf = requestAnimationFrame(function() { _kpStickRaf = 0; kpStickHead(); }); }
document.addEventListener('scroll', kpStickHeadSoon, { passive: true, capture: true });
window.addEventListener('resize', kpStickHeadSoon);
function trkMapTableHtml(tasks) {
    var c = kpCtx();
    var canDel = hasPerm('action.task.delete') && !!(state.currentUser && /^(admin|superadmin)$/.test(state.currentUser.role));
    var cols = kpVisCols();
    kpFeStash();
    var h = '<table class="kp-table' + (kp.load && kp.ld ? ' kp-has-ld' : '') + (kp.fe ? ' kp-fe-on' : '') + '"><thead><tr>';
    cols.forEach(function(col) {
        var f = kp.filters[col.id], filt = !!(f && (f.nonEmpty || f.values));
        var srt = kp.sort.id === col.id ? kp.sort.dir : 0;
        h += '<th class="kp-th-' + col.id + (col.wrap ? ' kp-th-wrap' : '') + (filt ? ' kp-filtered' : '') + (srt ? ' kp-sorted' : '') + '" aria-sort="' + (srt > 0 ? 'ascending' : (srt < 0 ? 'descending' : 'none')) + '">'
            + '<button type="button" class="kp-hbtn" data-kp-col="' + col.id + '" aria-haspopup="dialog" aria-expanded="false" title="' + escapeHtml(col.label) + ': сортировка и фильтр">'
            + (KP_HYPH[col.id] || escapeHtml(col.label)) + '<span class="kp-ind" aria-hidden="true">' + (srt > 0 ? '▲' : (srt < 0 ? '▼' : '')) + '</span></button>'
            + '<span class="kp-colrz" data-kp-rz="' + col.id + '" title="Потяните, чтобы изменить ширину. Двойной щелчок — по содержимому" aria-hidden="true"></span></th>';
    });
    var ldOn = kp.load && kp.ld, ldBanks = ldOn ? kp.ld.banks : [];
    if (ldOn) {
        ldBanks.forEach(function(b, i) { h += '<th class="kp-th-ld' + (i ? '' : ' kp-ld-first') + '" title="' + escapeHtml(b.name) + ': балл «Загрузки ТБ» из карты проверок">' + escapeHtml(b.abbr) + '</th>'; });
    }
    if (canDel) h += '<th class="kp-th-act"></th>';
    h += '</tr></thead><tbody>';
    if (!tasks.length) {
        h += '<tr class="kp-empty-row"><td colspan="' + (cols.length + (canDel ? 1 : 0) + (ldOn ? ldBanks.length : 0)) + '"><div class="dict-empty trk-empty">Нет проверок по фильтру · <a href="#" class="trk-empty-reset">сбросить фильтры</a></div></td></tr>';
    }
    tasks.forEach(function(t) {
        var sv = t.status || 'active';
        h += '<tr class="dict-item kp-row st-' + escapeHtml(sv) + (t.overdue ? ' kp-row--overdue' : '') + '" data-id="' + escapeHtml(t.id) + '">';
        var tv = kp.fe ? kpFeView(t) : t;
        cols.forEach(function(col) { h += kp.fe ? kpFeDecor(col.cell(tv, c), t, col.id) : col.cell(t, c); });
        if (ldOn) h += kpLdCells(t, ldBanks);
        if (canDel) h += '<td class="dict-actions"><button class="dict-action-btn danger" data-act="delete" title="Удалить">🗑</button></td>';
        h += '</tr>';
    });
    return h + '</tbody></table>';
}
/* ---- Нагрузка ТБ по «Карте проверок»: столбцы банков (кнопка «⚖ Нагрузка ТБ») и окно «📊 Текущая нагрузка».
   v1.26: источник — /api/tracker/map/load (audit_map_import.map_load) — единый расчёт карточки, как Гант и рейтинг:
   этап (даты плана или этап из карты) × коэффициент банка (баллы «Загрузки ТБ» из Excel, иначе участники) + ручные
   правки. Ячейка показывает нагрузку текущей недели; правка (scores/batch) пишет ручную правку ТЕКУЩЕГО этапа в общую
   с Гантом таблицу правок. Баллы «Загрузки ТБ» меняет только импорт Excel. ---- */
/* П.15: «📤 Экспорт в xlsx» — файл собирает сервер из сохранённого в БД (фильтры экрана и несохранённые правки
   не учитываются, все столбцы карты). Имя файла — с датой экспорта из Content-Disposition. */
function kpExportName(r) {
    var cd = r.headers.get('Content-Disposition') || '', m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
    if (m) { try { return decodeURIComponent(m[1]); } catch (e) {} }
    m = /filename="?([^";]+)"?/i.exec(cd);
    return m ? m[1] : 'Карта проверок ' + kpFmtD(todayISO()) + '.xlsx';
}
function kpExportXlsx(btn) {
    if (btn.disabled) return;
    var dirty = (kp.fe && typeof kpFeCount === 'function' && kpFeCount() > 0) || (typeof kpLdCount === 'function' && kpLdCount() > 0);
    var txt = btn.textContent; btn.disabled = true; btn.textContent = '⏳ Экспорт';
    fetch('/api/tracker/map/export.xlsx', { credentials: 'same-origin', cache: 'no-store' })
        .then(function(r) {
            if (!r.ok) return r.text().then(function(tx) {
                var msg = 'HTTP ' + r.status;
                try { var js = JSON.parse(tx); if (js && js.error) msg = js.error; } catch (e) {}
                throw new Error(msg);
            });
            var name = kpExportName(r);
            return r.blob().then(function(b) { return { blob: b, name: name }; });
        })
        .then(function(res) {
            var a = document.createElement('a');
            a.href = URL.createObjectURL(res.blob); a.download = res.name;
            document.body.appendChild(a); a.click();
            setTimeout(function() { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
            notify(dirty ? 'Выгружена сохранённая версия карты. Несохранённые правки в файл не попали' : 'Карта выгружена: ' + res.name, dirty ? 'warning' : 'success');
        })
        .catch(function(e) { notify('Экспорт не удался: ' + e.message, 'error'); })
        .then(function() { btn.disabled = false; btn.textContent = txt; });
}
function kpTaskClosed(t) { return /^(done|cancelled)$/.test(t.status || '') || /^(завершен[оа]?|отмена|отменено|отменена)$/.test(String(t.map_status || '').trim().toLowerCase().replace(/ё/g,'е')); }
function kpLdDirty() { return kp.ldSession && (Object.keys(kp.ldSession.drafts).length > 0 || !!document.querySelector('.kp-ld-inp')); }
function kpLdControls() {
    var lb=$('kpLoadBtn'); if(lb) lb.disabled=!!(kp.ldSaving || kp.feSaving);
    kpFeControls();
}
function kpLdCount() {   // п.14: число изменённых ячеек нагрузки в черновике
    var s = kp.ldSession; if (!s) return 0;
    return Object.keys(s.drafts).reduce(function(n, id) {
        var d = s.drafts[id] || {}, o = s.original[id] || {}, ks = {};
        Object.keys(d).concat(Object.keys(o)).forEach(function(k) { ks[k] = 1; });
        return n + Object.keys(ks).filter(function(k) { return Math.abs((+d[k] || 0) - (+o[k] || 0)) >= 0.005; }).length;
    }, 0);
}
// п.14: нагрузка ТБ правится в общей сессии «Редактировать» (kp.fe), отдельной кнопки нет
function kpLdStart(noRender) {
    if (!kp.ld || !kp.ld.can_edit || kp.ldSession || !kp.fe) return;
    kp.ldSession={original:{},drafts:{}};
    (state.tasks||[]).forEach(function(t) { var row=kp.ld.tasks[t.id], o={}; if(row) (kp.ld.banks||[]).forEach(function(b){ var x=row.banks[b.id]; if(x && Math.round((+x.load||0)*100)) o[b.abbr]=Math.round(x.load*100)/100; }); kp.ldSession.original[t.id]=o; });
    if (!noRender) kpRerender();
}
window.addEventListener('beforeunload',function(e){if(kpLdDirty() || kp.ldSaving || kpFeDirty() || kp.feSaving){e.preventDefault();e.returnValue='';}});
document.addEventListener('click',function(e){if(!kp.ldSession || kp.fe)return;var a=e.target.closest&&e.target.closest('.tracker-tab, a[href], #tskViewSeg button, [data-act="edit"], [data-kp-edit]');if(!a)return;if(kp.ldSaving || (kpLdDirty()&&!window.confirm('Отменить несохранённые корректировки нагрузки?'))){e.preventDefault();e.stopImmediatePropagation();return;}kp.ldSession=null;kp.ld=null;},true);
function kpLdNum(v) { var r = Math.round((+v || 0) * 100) / 100; return String(r).replace('.', ','); }
function kpLdFetch(after) {
    if(kp.ldSession) { if(after) after(); return Promise.resolve(); }
    kp.ldBusy = true;
    return apiJson('/api/tracker/map/load', { label: 'Нагрузка ТБ' })
        .then(function(r) { kp.ldBusy = false; if(kp.ldSession) return; if (!r || !r.success) throw new Error((r && r.error) || 'нет данных'); kp.ld = r; if (kp.fe && kp.load) kpLdStart(true); if (!document.querySelector('.kp-ld-editing input:not([disabled])')) kpRerender(); kpLdRefreshSum(); if (after) after(); })
        .catch(function(e) { kp.ldBusy = false; notify('❌ Нагрузка ТБ: ' + ((e && e.message) || 'ошибка'), 'error'); });
}
function kpLdCells(t, banks) {
    var row = (kp.ld && kp.ld.tasks[t.id]) || { k: 0, status: '', banks: {} }, edit = !!(kp.ldSession && !kp.ldSaving && kp.ld && kp.ld.can_edit), h = '';
    banks.forEach(function(b, i) {
        var x = row.banks[b.id], cls = 'kp-ld' + (i ? '' : ' kp-ld-first');
        cls += (x && x.lead ? ' kp-ld-lead' : '') + (x && !x.load ? ' kp-ld-zero' : '') + (x ? '' : ' kp-ld-empty') + (edit ? ' kp-ld-ed' : '');
        cls += (x && x.man ? ' kp-ld-man' : '');
        var tip = t.task_kind === 'other' ? b.name + (x ? '\nНагрузка недели: ' + kpLdNum(x.load) + ' · фиксированная нагрузка на все периоды; только «В работе»' : ' · не участвует') : b.name + (x ? (x.lead ? ' · руководитель' : ' · участник') + '\nНагрузка недели: ' + kpLdNum(x.load) + (x.man ? ' — ручная правка (общая с Гантом)' : ' = коэф. банка ' + kpLdNum(x.v) + ' × ' + (row.stage || row.status || 'этап не задан') + ' ' + kpLdNum(row.k)) : ' · не участвует') + (row.overdue ? '\nЭтап из карты просрочен — в нагрузку не входит' : '')
            + (edit ? '\nВвод числа, Enter/F2 или двойной щелчок — правка; Delete — очистить; стрелки — переход' : '');
        h += '<td class="' + cls + '" data-ld-bank="' + escapeHtml(b.id) + '" data-ld-abbr="' + escapeHtml(b.abbr) + '"' + (edit ? ' tabindex="0" role="gridcell" aria-label="' + escapeHtml(b.abbr) + ': ' + (x ? kpLdNum(x.load) : 'пусто') + '"' : '') + ' title="' + escapeHtml(tip) + '">'
            + (x && x.lead ? '<i class="kp-ld-crown" aria-label="руководитель">👑</i>' : '') + (x ? kpLdNum(x.load) : '') + '</td>';
    });
    return h;
}
function kpLdCell(tid, bank) { return document.querySelector('.kp-row[data-id="' + tid + '"] td.kp-ld[data-ld-bank="' + bank + '"]'); }
/* соседняя ячейка как в Excel: dr — строка (±1), dc — столбец банка (±1) */
function kpLdNear(td, dr, dc) {
    var tr = td.closest('tr');
    if (dc) { var cells = Array.prototype.slice.call(tr.querySelectorAll('td.kp-ld[data-ld-bank]')); return cells[cells.indexOf(td) + dc] || null; }
    var rows = Array.prototype.slice.call(td.closest('tbody').querySelectorAll('tr.kp-row')), r = rows[rows.indexOf(tr) + dr];
    return r ? r.querySelector('td.kp-ld[data-ld-bank="' + td.getAttribute('data-ld-bank') + '"]') : null;
}
function kpLdFocus(td) { if (!td) return; try { td.focus({ preventScroll: false }); } catch (e) { td.focus(); } }
function kpLdSave(tid, abbr, v, then) {
    if (!kp.ldSession || kp.ldSaving) return Promise.resolve();
    var ses=kp.ldSession, sc=Object.assign({},ses.drafts[tid] || ses.original[tid] || {});
    if(v) sc[abbr]=v; else delete sc[abbr];
    function norm(x){var y={};Object.keys(x).sort().forEach(function(k){if(+x[k])y[k]=+x[k];});return JSON.stringify(y);}
    if(norm(sc)===norm(ses.original[tid]||{})) delete ses.drafts[tid]; else ses.drafts[tid]=sc;
    var row=kp.ld.tasks[tid]; if(row) (kp.ld.banks||[]).forEach(function(bank){var val=+sc[bank.abbr]||0, old=row.banks[bank.id]; if(!val && !old) return; var o0=(ses.original[tid]||{})[bank.abbr]||0; if(Math.abs(val-o0)<0.005 && old && !old.draft) return; row.banks[bank.id]={v:old?old.v:0,load:val,man:true,draft:true,lead:old?old.lead:(row.lead===bank.id)};});
    kpRerender(); if(then)then();return Promise.resolve();
}
function kpLdEdit(td, first) {
    if (!kp.ldSession || kp.ldSaving || !kp.ld || !kp.ld.can_edit || td.querySelector('input')) return;
    var tr = td.closest('tr'), tid = tr && tr.getAttribute('data-id'), bank = td.getAttribute('data-ld-bank'), abbr = td.getAttribute('data-ld-abbr');
    var x = kp.ld.tasks[tid] && kp.ld.tasks[tid].banks[bank], old = td.innerHTML, done = false;
    td.classList.add('kp-ld-editing');
    td.innerHTML = '<input type="text" inputmode="decimal" class="kp-ld-inp" value="' + (first != null ? escapeHtml(first) : (x ? kpLdNum(x.load) : '')) + '" aria-label="Нагрузка ' + escapeHtml(abbr) + ' (для Прочее — на все периоды), от 0 до 100; пусто — 0">';
    var inp = td.querySelector('input'); inp.focus();
    if (first == null) inp.select(); else inp.setSelectionRange(inp.value.length, inp.value.length);
    inp.addEventListener('click', function(e) { e.stopPropagation(); });
    inp.addEventListener('dblclick', function(e) { e.stopPropagation(); });
    function restore() { td.classList.remove('kp-ld-editing'); td.innerHTML = old; }
    function cancel() { if (done) return; done = true; restore(); kpLdFocus(td); }
    function commit(dr, dc) {
        if (done) return; var raw = String(inp.value).trim().replace(',', '.');
        var v = raw === '' ? 0 : (/^(?:\d+(?:\.\d*)?|\.\d+)$/.test(raw) ? Number(raw) : NaN);
        if (!isFinite(v) || v < 0 || v > 100) { inp.classList.add('bad'); inp.setAttribute('aria-invalid', 'true'); inp.title = 'Введите число от 0 до 100 или очистите'; inp.focus(); return; }
        v = Math.round(v * 100) / 100; done = true;
        var go = function() { var c = kpLdCell(tid, bank); kpLdFocus(c && (dr || dc) ? (kpLdNear(c, dr, dc) || c) : c); };
        if (Math.abs(v - (x ? x.load : 0)) < 0.005) { restore(); go(); return; }
        inp.disabled = true;
        kpLdSave(tid, abbr, v, go).catch(function(e) { done = false; inp.disabled = false; inp.classList.add('bad'); notify('❌ ' + ((e && e.message) || 'Ошибка'), 'error'); inp.focus(); });
    }
    inp._kpCommit = function(){commit(0,0);};
    inp.addEventListener('keydown', function(e) {
        if (e.key === 'Enter') { e.preventDefault(); commit(e.shiftKey ? -1 : 1, 0); }
        else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); cancel(); }
        else if (e.key === 'Tab') { e.preventDefault(); commit(0, e.shiftKey ? -1 : 1); }
        else if ((e.key === 'ArrowUp' || e.key === 'ArrowDown') && first != null) { e.preventDefault(); commit(e.key === 'ArrowUp' ? -1 : 1, 0); }
    });
    inp.addEventListener('blur', function() { setTimeout(function() { if (!done && document.activeElement !== inp) commit(0, 0); }, 0); });
}
/* клавиатура по выбранной ячейке, как в Excel */
function kpLdKey(e) {
    var td = e.target.closest && e.target.closest('td.kp-ld[data-ld-bank]');
    if (!td || e.target !== td || !kp.ldSession || kp.ldSaving || !kp.ld || !kp.ld.can_edit) return;
    var mv = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[e.key];
    if (mv) { e.preventDefault(); kpLdFocus(kpLdNear(td, mv[0], mv[1]) || td); return; }
    if (e.key === 'Tab') { var n = kpLdNear(td, 0, e.shiftKey ? -1 : 1); if (n) { e.preventDefault(); kpLdFocus(n); } return; }
    if (e.key === 'Enter' || e.key === 'F2') { e.preventDefault(); kpLdEdit(td); return; }
    if (e.key === 'Delete' || e.key === 'Backspace') {
        e.preventDefault(); var tid = td.closest('tr').getAttribute('data-id'), bank = td.getAttribute('data-ld-bank');
        kpLdSave(tid, td.getAttribute('data-ld-abbr'), 0, function() { kpLdFocus(kpLdCell(tid, bank)); }).catch(function(er) { notify('❌ ' + ((er && er.message) || 'Ошибка'), 'error'); });
        return;
    }
    if (!e.ctrlKey && !e.metaKey && !e.altKey && /^[0-9.,]$/.test(e.key)) { e.preventDefault(); kpLdEdit(td, e.key); }
}
/* ---- п.1 бэклога: правка ячеек карты как в Excel. «▦ Редактировать» открывает сессию: правки копятся черновиком в этом
   окне (изменённые ячейки подсвечены), в базу пишет только «✓ Сохранить» — один запрос /api/tracker/map/fields/batch,
   всё или ничего, 409 если поле успели изменить другие. Поля: Проверка, Напр., Карман, Ответственные, Комментарий, КМ, Итог. док.
   Напр. — то же окно выбора, что в карточке (чекбоксы, подтверждение, лидер для КР/РК); если карман не подходит новому
   направлению, он очищается в черновике. Руководитель, участники и тип — только в карточке. Права: admin/superadmin. ---- */
var KP_FE = {
    name: { f: 'name', kind: 'text', max: 200, req: 'Название проверки не может быть пустым' },
    dir: { f: 'task_type', kind: 'dir' },
    pocket: { f: 'pocket', kind: 'select' },
    cur: { f: 'curator', kind: 'resp', req: 'Укажите ответственных (или «нет»)' },
    comment: { f: 'folder', kind: 'area', max: 2000 },
    km: { f: 'km', kind: 'text', max: 8, audit: true },
    fdoc: { f: 'final_doc_no', kind: 'text', max: 100, audit: true }
};
function kpFeCan() { return !!(state.currentUser && /^(admin|superadmin)$/.test(state.currentUser.role)); }
function kpEdCan() { return kpFeCan() || !!(kp.load && kp.ld && kp.ld.can_edit); }   // п.14: «Редактировать» — ячейки карты и/или нагрузка ТБ
function kpFeTask(id) { return (state.tasks || []).find(function(x) { return x.id === id; }) || null; }
function kpFeHas(o, k) { return !!o && Object.prototype.hasOwnProperty.call(o, k); }
function kpFeVal(t, col) { var f = KP_FE[col].f, d = kp.fe && kp.fe.drafts[t.id]; return kpFeHas(d, f) ? d[f] : String(t[f] == null ? '' : t[f]); }
function kpFeView(t) { var d = kp.fe && kp.fe.drafts[t.id]; if (!d) return t; var o = Object.assign({}, t); Object.keys(d).forEach(function(k) { o[k] = d[k]; }); return o; }
function kpFeEditable(t, col) {
    var m = KP_FE[col]; if (!m) return false;
    if (m.audit && (t.task_kind || 'audit') === 'other') return false;
    if (col === 'pocket' && t.task_kind === 'other' && t.other_subkind === 'audit_extra') return false;
    return true;
}
function kpFeCount() { return kp.fe ? Object.keys(kp.fe.drafts).reduce(function(n, id) { return n + Object.keys(kp.fe.drafts[id]).length; }, 0) : 0; }
function kpFeDirty() { return !!(kp.fe && (kpFeCount() || kpLdCount() || document.querySelector('.kp-fe-inp, .kp-ld-inp'))); }
function kpFeControls() {
    var on = !!kp.fe, busy = !!kp.feSaving, n = kpFeCount() + kpLdCount();
    var e = $('kpFeEditBtn'), s = $('kpFeSaveBtn'), c = $('kpFeCancelBtn');
    if (e) e.hidden = !kpEdCan() || !kp.isList || on;
    if (s) { s.hidden = !on; s.disabled = busy; s.innerHTML = (busy ? '⏳ Сохранение…' : '✓ Сохранить') + (n && !busy ? ' <b class="kp-chip-n">' + n + '</b>' : ''); s.title = n ? 'Записать правки (' + n + ') одним сохранением' : 'Правок нет — закрыть режим редактирования'; }
    if (c) { c.hidden = !on; c.disabled = busy; }
}
function kpFeDecor(html, t, id) {
    if (!kpFeCan() || !KP_FE[id] || !kpFeEditable(t, id)) return html;
    var f = KP_FE[id].f, d = kp.fe.drafts[t.id], dirty = kpFeHas(d, f), lab = (kpColById(id) || {}).label || id;
    var was = dirty ? String(kp.fe.orig[t.id][f] || '') : '';
    var tip = (dirty ? 'Было: ' + (was ? (was.length > 200 ? was.slice(0, 200) + '…' : was) : '(пусто)') + '\n' : '') + 'Enter/F2 или двойной щелчок — правка, Esc — отмена';
    return html.replace(/^<td class="/, '<td data-fe="' + id + '" tabindex="0" role="gridcell" aria-label="' + escapeHtml(lab + (dirty ? ' (изменено)' : '')) + '" title="' + escapeHtml(tip) + '" class="kp-fe-ed' + (dirty ? ' kp-fe-dirty' : '') + ' ');
}
function kpFeCell(tid, col) { return document.querySelector('.kp-row[data-id="' + tid + '"] td[data-fe="' + col + '"]'); }
function kpFeFocus(td) { if (!td) return; try { td.focus({ preventScroll: false }); } catch (e) { td.focus(); } }
function kpFeNear(td, dr, dc) {
    var tr = td.closest('tr'); if (!tr) return null;
    if (dc) { var cells = Array.prototype.slice.call(tr.querySelectorAll('td[data-fe]')); return cells[cells.indexOf(td) + dc] || null; }
    var rows = Array.prototype.slice.call(td.closest('tbody').querySelectorAll('tr.kp-row')), i = rows.indexOf(tr), col = td.getAttribute('data-fe');
    for (var r = i + dr; r >= 0 && r < rows.length; r += dr) { var x = rows[r].querySelector('td[data-fe="' + col + '"]'); if (x) return x; }
    return null;
}
function kpFeOptions(t, col) {
    var cur = kpFeVal(t, col), out = [];
    if (col === 'pocket') {
        var y = String(t.start_date || '').slice(0, 4);
        out.push(['', '— вне кармана —']);
        (window.trkPocketsFor ? window.trkPocketsFor(kpFeVal(t, 'dir'), /^\d{4}$/.test(y) ? y : '') : []).forEach(function(p) { out.push([p.name, p.name]); });
    } else {
        var sel = $('task_curator');
        if (sel && window.trkSyncCuratorOptions) window.trkSyncCuratorOptions(sel);
        if (sel) Array.prototype.forEach.call(sel.options, function(o) { if (o.value) out.push([o.value, o.textContent]); });
    }
    if (cur && !out.some(function(o) { return o[0] === cur; })) out.push([cur, cur + ' (нет в списке)']);
    var seen = {};
    return out.filter(function(o) { if (seen[o[0]]) return false; seen[o[0]] = 1; return true; });
}
function kpFeNorm(m, v) {
    v = String(v == null ? '' : v);
    if (m.kind === 'select' || m.kind === 'dir' || m.kind === 'resp') return v;
    if (m.kind === 'area') return v.replace(/\r/g, '').split('\n').map(function(s) { return s.trim(); }).filter(Boolean).join('\n');
    return m.f === 'name' ? v.trim() : v.replace(/\s+/g, ' ').trim();
}
function kpFeCheck(m, v) {
    if (m.req && !v) return m.req;
    if (m.f === 'km' && v && !/^\d{2}-\d{5}$/.test(v)) return 'КМ в формате XX-XXXXX, где X — цифра';
    return '';
}
function kpFeSet(t, col, v) {
    var f = KP_FE[col].f, o = kp.fe.orig[t.id] = kp.fe.orig[t.id] || {};
    if (!kpFeHas(o, f)) o[f] = String(t[f] == null ? '' : t[f]);
    var d = kp.fe.drafts[t.id] || {};
    if (v === o[f]) delete d[f]; else d[f] = v;
    if (Object.keys(d).length) kp.fe.drafts[t.id] = d; else delete kp.fe.drafts[t.id];
    kpLdControls();
}
/* тост ошибки правки ячейки: ошибки в notify не автоскрываются, поэтому свой тост закрываем сами —
   при Esc, исправлении значения, успешной записи и перерисовке карты (иначе остаётся ложная ошибка) */
function kpFeErrShow(msg) { notify(msg, 'error'); var n = $('trackerNotif'); if (n) n._kpFeMsg = String(msg); }
function kpFeErrHide() {
    var n = $('trackerNotif'); if (!n || !n._kpFeMsg) return;
    var s = n.querySelector('.notif-msg');
    if (s && s.textContent === n._kpFeMsg) { n.classList.remove('show'); clearTimeout(n._t); }
    n._kpFeMsg = '';
}
function kpFeStash() { var inp = kp.fe && document.querySelector('.kp-fe-inp'); if (inp && inp._kpStash) inp._kpStash(); }
function kpFeEdit(td, first) {
    if (!kp.fe || kp.feSaving || !td || td.querySelector('.kp-fe-inp')) return;
    var tr = td.closest('tr'), tid = tr && tr.getAttribute('data-id'), col = td.getAttribute('data-fe'), m = KP_FE[col], t = kpFeTask(tid);
    if (!t || !m) return;
    if (m.kind === 'dir') { kpFeDirEdit(td, t); return; }
    if (m.kind === 'resp') { kpFeRespEdit(td, t); return; }
    var cur = kpFeVal(t, col), done = false, inp, ptr = false;
    if (m.kind === 'select') {
        inp = document.createElement('select');
        kpFeOptions(t, col).forEach(function(o) { var op = document.createElement('option'); op.value = o[0]; op.textContent = o[1]; inp.appendChild(op); });
        inp.value = cur;
    } else {
        inp = document.createElement(m.kind === 'area' ? 'textarea' : 'input');
        if (m.kind === 'area') inp.rows = 5; else inp.type = 'text';
        inp.maxLength = m.max || 200; inp.spellcheck = m.kind === 'area';
        inp.value = first != null ? first : cur;
    }
    inp.className = 'kp-fe-inp'; inp.setAttribute('aria-label', (kpColById(col) || {}).label || col);
    var old = td.innerHTML;
    td.classList.add('kp-fe-editing'); td.innerHTML = ''; td.appendChild(inp);
    if (m.kind === 'area') {  // поле растёт по тексту: весь комментарий виден без внутренней прокрутки
        var fit = function() { inp.style.height = 'auto'; inp.style.height = Math.min(360, Math.max(104, inp.scrollHeight + 4)) + 'px'; };
        inp.addEventListener('input', fit); fit();
    }
    inp.focus();
    if (m.kind !== 'select') { var n = inp.value.length; try { inp.setSelectionRange(n, n); } catch (e) {} }
    function restore() { td.classList.remove('kp-fe-editing'); td.innerHTML = old; }
    function value() { return kpFeNorm(m, inp.value); }
    function bad(err) { inp.classList.add('bad'); inp.setAttribute('aria-invalid', 'true'); inp.title = err; }
    function commit(dr, dc) {
        if (done) return;
        var v = value(), err = kpFeCheck(m, v);
        if (err) { bad(err); kpFeErrShow('⚠ ' + err); inp.focus(); return; }
        done = true; kpFeErrHide(); kpFeSet(t, col, v); kpRerender();
        var c = kpFeCell(tid, col);
        kpFeFocus(c && (dr || dc) ? (kpFeNear(c, dr, dc) || c) : c);
    }
    function cancel() { if (done) return; done = true; kpFeErrHide(); restore(); kpFeFocus(td); }
    inp._kpCommit = function() { commit(0, 0); };
    inp._kpStash = function() { if (done) return; var v = value(); if (!kpFeCheck(m, v)) { done = true; kpFeSet(t, col, v); } };
    inp.addEventListener('dblclick', function(e) { e.stopPropagation(); });
    inp.addEventListener('pointerdown', function() { ptr = true; });
    if (m.kind === 'select') inp.addEventListener('change', function() { if (ptr) commit(0, 0); });
    inp.addEventListener('keydown', function(e) {
        e.stopPropagation();
        if (e.key === 'Escape') { e.preventDefault(); cancel(); return; }
        if (e.key === 'Tab') { e.preventDefault(); commit(0, e.shiftKey ? -1 : 1); return; }
        if (e.key === 'Enter') {
            if (m.kind === 'area' && (e.shiftKey || e.altKey)) {  // Alt+Enter, как в Excel, или Shift+Enter — новая строка
                if (e.altKey) { e.preventDefault(); var a = inp.selectionStart, b = inp.selectionEnd; inp.value = inp.value.slice(0, a) + '\n' + inp.value.slice(b); inp.setSelectionRange(a + 1, a + 1); }
                return;
            }
            e.preventDefault(); commit(e.shiftKey ? -1 : 1, 0); return;
        }
        if (first != null && m.kind === 'text' && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) { e.preventDefault(); commit(e.key === 'ArrowUp' ? -1 : 1, 0); }
    });
    inp.addEventListener('input', function() { if (inp.classList.contains('bad') && !kpFeCheck(m, value())) { inp.classList.remove('bad'); inp.removeAttribute('aria-invalid'); inp.title = ''; kpFeErrHide(); } });
    inp.addEventListener('blur', function() { setTimeout(function() { if (!done && document.activeElement !== inp && inp.isConnected) commit(0, 0); }, 0); });
}
function kpFeDirEdit(td, t) {
    if (!window.trkPickDirection || td.classList.contains('kp-fe-editing')) return;
    td.classList.add('kp-fe-editing');
    var cur = kpFeVal(t, 'dir'), tid = t.id;
    window.trkPickDirection(cur, td).then(function(v) {
        td.classList.remove('kp-fe-editing');
        if (!kp.fe) return;
        if (v === null || v === undefined || v === cur) { kpFeFocus(kpFeCell(tid, 'dir') || td); return; }
        kpFeSet(t, 'dir', v);
        var pk = kpFeVal(t, 'pocket');
        if (pk && kpFeEditable(t, 'pocket')) {
            var y = String(t.start_date || '').slice(0, 4);
            var fits = (window.trkPocketsFor ? window.trkPocketsFor(v, /^\d{4}$/.test(y) ? y : '') : []).some(function(p) { return p.name === pk; });
            if (!fits) { kpFeSet(t, 'pocket', ''); notify('Карман «' + pk + '» не относится к направлению «' + trkDirLabel(v) + '»: в черновике он очищен, выберите карман заново'); }
        }
        kpRerender(); kpFeFocus(kpFeCell(tid, 'dir'));
    });
}
/* п.4: «Ответственные» — окно выбора нескольких сотрудников (ЦА и ТБ), значение пишется в черновик */
function kpFeRespEdit(td, t) {
    if (!window.trkPickResponsibles || td.classList.contains('kp-fe-editing')) return;
    td.classList.add('kp-fe-editing');
    var cur = kpFeVal(t, 'cur'), tid = t.id;
    window.trkPickResponsibles(cur).then(function(v) {
        td.classList.remove('kp-fe-editing');
        if (!kp.fe) return;
        if (v === null || v === undefined || v === cur) { kpFeFocus(kpFeCell(tid, 'cur') || td); return; }
        var err = kpFeCheck(KP_FE.cur, v);
        if (err) { kpFeErrShow('⚠ ' + err); kpFeFocus(kpFeCell(tid, 'cur') || td); return; }
        kpFeSet(t, 'cur', v); kpRerender(); kpFeFocus(kpFeCell(tid, 'cur'));
    });
}
function kpFeKey(e) {
    var td = e.target.closest && e.target.closest('td[data-fe]');
    if (!td || e.target !== td || !kp.fe || kp.feSaving) return;
    var mv = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[e.key];
    if (mv) { e.preventDefault(); kpFeFocus(kpFeNear(td, mv[0], mv[1]) || td); return; }
    if (e.key === 'Tab') { var n = kpFeNear(td, 0, e.shiftKey ? -1 : 1); if (n) { e.preventDefault(); kpFeFocus(n); } return; }
    if (e.key === 'Enter' || e.key === 'F2') { e.preventDefault(); kpFeEdit(td); return; }
    var col = td.getAttribute('data-fe'), m = KP_FE[col], t = kpFeTask(td.closest('tr').getAttribute('data-id'));
    if (e.key === 'Delete' || e.key === 'Backspace') {
        e.preventDefault(); if (!t) return;
        if (m.kind === 'dir') { kpFeEdit(td); return; }   // пустое направление — через окно с подтверждением
        if (m.req) { notify('⚠ ' + m.req, 'error'); return; }
        kpFeSet(t, col, ''); kpRerender(); kpFeFocus(kpFeCell(t.id, col)); return;
    }
    if ((m.kind === 'text' || m.kind === 'area') && e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); kpFeEdit(td, e.key); }
}
function kpFeBegin() {
    if (!kpEdCan() || kp.fe) return;
    kp.fe = { drafts: {}, orig: {} };
    if (kp.load) kpLdStart(true);   // п.14: раскрыты «Банки» — нагрузка ТБ правится в той же сессии
    kpRerender(); kpLdControls();
    kpFeFocus(document.querySelector('.kp-table td[data-fe], .kp-table td.kp-ld-ed'));
}
function kpFeCancel() {
    if (kp.feSaving) return;
    var ld = !!kp.ldSession; kp.fe = null; kp.ldSession = null;
    if (ld) kp.ld = null;   // черновик нагрузки правил kp.ld на месте — перечитываем сохранённое
    kpRerender(); kpLdControls();
    if (ld && kp.load && !kp.ld && !kp.ldBusy) kpLdFetch();
}
function kpFeSubmit() {
    if (!kp.fe || kp.feSaving) return;
    var open = document.querySelector('.kp-fe-inp');
    if (open && open._kpCommit) { open._kpCommit(); if (document.querySelector('.kp-fe-inp.bad')) return; }
    var li = document.querySelector('.kp-ld-inp');
    if (li && li._kpCommit) { li._kpCommit(); if (document.querySelector('.kp-ld-inp.bad')) return; }
    var fe = kp.fe, ses = kp.ldSession, n = kpFeCount() + kpLdCount();
    var items = Object.keys(fe.drafts).map(function(id) {
        var exp = {}; Object.keys(fe.drafts[id]).forEach(function(f) { exp[f] = fe.orig[id][f]; });
        return { task_id: id, fields: fe.drafts[id], expected: exp };
    });
    // п.14: нагрузка ТБ из той же сессии; одна транзакция на сервере — всё или ничего
    var loads = ses ? Object.keys(ses.drafts).map(function(id) { return { task_id: id, scores: ses.drafts[id], expected_scores: ses.original[id] || {} }; }) : [];
    if (!items.length && !loads.length) { kpFeCancel(); return; }
    kp.feSaving = true; kp.ldSaving = !!ses; kpLdControls();
    apiJson('/api/tracker/map/edit/batch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ fields: items, loads: loads }), label: 'Сохранение правок карты' })
    .then(function(r) {
        if (!r || !r.ok) throw new Error((r && r.error) || 'Не сохранено');
        (r.tasks || []).forEach(function(x) { var t = kpFeTask(x.id); if (t) Object.keys(x).forEach(function(k) { if (k !== 'id') t[k] = x[k]; }); });
        (r.load_tasks || []).forEach(function(x) { kpApplyMapResp(x.id, x, true); });
        if (r.load) { kp.ld = r.load; kp.ld.can_edit = true; }
        kp.fe = null; kp.ldSession = null; kp.feSaving = false; kp.ldSaving = false; kpRerender(); kpLdControls(); kpLdRefreshSum();
        notify('Сохранено правок: ' + n, 'success');
    }).catch(function(e) {
        kp.feSaving = false; kp.ldSaving = false; kpRerender(); kpLdControls();
        notify('Не сохранено: ' + ((e && e.message) || 'ошибка') + '. Правки остались в таблице.', 'error');
    });
}
document.addEventListener('click', function(e) {
    if (!kp.fe) return;
    var a = e.target.closest && e.target.closest('.tracker-tab, a[href]:not([href="#"]), #tskViewSeg button');
    if (!a) return;
    if (kp.feSaving || (kpFeDirty() && !window.confirm('Отменить несохранённые правки карты?'))) { e.preventDefault(); e.stopImmediatePropagation(); return; }
    if (kp.ldSession) { kp.ldSession = null; kp.ld = null; }
    kp.fe = null;
}, true);
var KP_LD_ROWS = [
    { k: 'total', l: 'Общая нагрузка', main: true },
    { k: 'lead', l: 'Нагрузка руководителя', group: 'Состав нагрузки' },
    { k: 'part', l: 'Нагрузка участника' },
    { k: 'n_lead', l: 'Проверок как руководитель', n: true, group: 'Проверки с участием ТБ' },
    { k: 'n_all', l: 'Проверок всего', n: true }
];
/* Only actual overload is red. Never classify the rounded display percentage,
   another bank's maximum, or a legacy capacityMode/under preference. */
function kpLdHeat(total, capacity) {
    if (typeof capacity !== 'number' || !isFinite(capacity) || capacity <= 0 ||
        typeof total !== 'number' || !isFinite(total) || total < 0) return 'neutral';
    if (total > capacity) return 'over';
    var utilization = total / capacity;
    return utilization < 0.7 ? 'low' : utilization < 0.9 ? 'green' : 'yellow';
}
function kpLdSumHtml() {
    var d = kp.ld; if (!d) return '';
    var h = '<table class="kp-ldsum"><thead><tr><th scope="col">Показатель</th>';
    d.banks.forEach(function(b) { h += '<th scope="col" title="' + escapeHtml(b.name) + '">' + escapeHtml(b.abbr) + '</th>'; });
    h += '</tr></thead><tbody>';
    [{k:'capacity',l:'Норматив ТБ',group:'Норматив и загрузка'},
     {k:'utilization',l:'Загрузка / норматив, %'}].concat(KP_LD_ROWS).forEach(function(r) {
        if (r.group) h += '<tr class="kp-ldsum-group"><th colspan="' + (d.banks.length + 1) + '">' + r.group + '</th></tr>';
        h += '<tr class="' + (r.main ? 'kp-ldsum-main' : '') + (r.n ? ' kp-ldsum-n' : '') + '" data-metric="' + r.k + '"><th scope="row">' + r.l + '</th>';
        d.banks.forEach(function(b) {
            var totals = d.totals[b.id] || {}, raw = totals[r.k], cap = totals.capacity;
            var heat = kpLdHeat(totals.total, cap), ratio = heat === 'neutral' ? null : totals.total / cap;
            var v = r.k === 'utilization' ? (ratio == null ? null : ratio * 100)
                : (raw == null ? (r.k === 'capacity' ? null : 0) : raw);
            var diagnostic = r.main || r.k === 'utilization';
            var cls = diagnostic ? 'kp-cap-' + heat : 'kp-sum-' + r.k;
            var tip = diagnostic ? (ratio == null ? 'Норматив не задан или равен нулю: нейтрально'
                : 'Нагрузка ' + kpLdNum(totals.total) + ' / норматив ' + kpLdNum(cap)
                    + ' = ' + String(ratio * 100).replace('.', ',') + '%'
                    + (heat === 'over' ? ' · фактическая перегрузка >100%' : ' · без перегрузки')) : '';
            h += '<td class="' + cls + '"' + (tip ? ' title="' + escapeHtml(tip) + '"' : '')
                + '>' + (v == null ? '—' : (r.n ? v : kpLdNum(v))) + '</td>';
        });
        h += '</tr>';
    });
    return h + '</tbody></table><div class="kp-cap-legend" aria-label="Шкала загрузки относительно собственного норматива">'
        + 'Общая нагрузка и процент: <span class="kp-cap-low">&lt;70%</span> '
        + '<span class="kp-cap-green">70–&lt;90%</span> <span class="kp-cap-yellow">90–100% включительно</span> '
        + '<span class="kp-cap-over">&gt;100% · перегрузка</span> '
        + '<span class="kp-cap-neutral">Нет норматива / 0 — нейтрально</span>.'
        + ' Цвет определяется по точным значениям, до округления процента.</div>';
}
function kpLdRefreshSum() {
    var m = $('kpLdSumModal'); if (!m || !m.classList.contains('active') || !kp.ld) return;
    m.querySelector('.kp-ldsum-body').innerHTML = kpLdSumHtml();
    m.querySelector('.kp-ldsum-meta').textContent = 'На ' + formatDateShort(kp.ld.today) + ' · по «Карте проверок»' + (kp.ldSession ? ' · сводка сохранённых данных, без черновика' : '');
}
function kpLdOpenSum() {
    var m = $('kpLdSumModal');
    if (!m) {
        m = document.createElement('div'); m.className = 'modal'; m.id = 'kpLdSumModal';
        m.innerHTML = '<div class="modal-content wide kp-ldsum-box" role="dialog" aria-modal="true" aria-labelledby="kpLdSumTitle">'
            + '<div class="kp-ldsum-head"><h2 id="kpLdSumTitle">📊 Текущая нагрузка ТБ</h2><button type="button" class="kp-ldsum-x" aria-label="Закрыть">✕</button></div>'
            + '<div class="kp-ldsum-meta"></div><div class="kp-ldsum-body" tabindex="0" aria-label="Таблица нагрузки банков, прокрутка стрелками"></div>'
            + '<div class="kp-ldsum-hint">Нагрузка недели — как на Ганте и в рейтинге: коэффициент банка (балл «Загрузки ТБ» из Excel, без него — участники карточки × доля × руководитель) × вес текущего этапа (без дат плана — по «Статусу АП»: Подготовка 0,7 · Проверка 1 · Реализация 0,5 · Оценка, План 0) + ручные правки. Просроченный этап карты не учитывается. Счётчики — открытые проверки с ненулевым коэффициентом банка, включая этап «Оценка». Сводка обновляется после общего сохранения; локальный черновик не включён.</div></div>';
        document.body.appendChild(m);
        function close() { m.classList.remove('active'); if (m._returnFocus && m._returnFocus.isConnected) m._returnFocus.focus(); }
        m.addEventListener('click', function(e) { if (e.target === m || (e.target.closest && e.target.closest('.kp-ldsum-x'))) close(); });
        m.addEventListener('keydown', function(e) {
            if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); }
            else if (e.key === 'Tab') { var els = Array.prototype.slice.call(m.querySelectorAll('button, [tabindex="0"]')), i = els.indexOf(document.activeElement); if ((e.shiftKey && i <= 0) || (!e.shiftKey && i === els.length - 1)) { e.preventDefault(); els[e.shiftKey ? els.length - 1 : 0].focus(); } }
        });
    }
    m._returnFocus = $('kpLoadSumBtn');
    m.classList.add('active');
    kpLdRefreshSum();
    m.querySelector('.kp-ldsum-x').focus();
}
function kpRerender() { kpFeErrHide(); if (typeof renderTasksFull === 'function') renderTasksFull(); }
function kpResetFilters() { kp.search=''; kp.toolbarSort='deadline_asc'; if($('kpMapSearch'))$('kpMapSearch').value='';if($('kpMapSort'))$('kpMapSort').value='deadline_asc'; kp.filters = {}; kp.sort = { id: '', dir: 0 }; kpClosePop(); kpRerender(); }
/* ---- панель: Колонки / Компактно / Масштаб / Сбросить фильтры ---- */
function kpRenderTools(isList) {
    var box = $('kpTools'); if (!box) return;
    if (!box._kpInit) {
        box._kpInit = true;
        box.innerHTML = '<button type="button" class="kp-tbtn kp-list-only" id="kpColsBtn" aria-haspopup="dialog" aria-expanded="false" title="Какие столбцы показывать и в каком порядке">☰ Колонки <span class="kp-badge" id="kpColsBadge"></span></button>'
            + '<input type="search" id="kpMapSearch" placeholder="Поиск по карте" aria-label="Поиск по карте"><select id="kpMapSort" aria-label="Сортировка карты"><option value="deadline_asc">Окончание этапа ↑</option><option value="deadline_desc">Окончание этапа ↓</option><option value="name_asc">Название А–Я</option><option value="name_desc">Название Я–А</option><option value="status">Статус</option><option value="direction_asc">Направление А–Я</option><option value="direction_desc">Направление Я–А</option><option value="pocket_asc">Карман А–Я</option><option value="pocket_desc">Карман Я–А</option></select>'
            + '<span class="kp-tsep kp-list-only" aria-hidden="true"></span>'
            + '<button type="button" class="kp-tbtn kp-chip kp-list-only" id="kpFeEditBtn" hidden title="Редактировать ячейки как в Excel: Проверка, Карман, Ответственные, Комментарий, КМ, Итог. док. Enter/F2 или двойной щелчок — правка, Tab и стрелки — переход, Esc — отмена. В базу пишет только «Сохранить»"><span class="kp-chip-ic" aria-hidden="true">▦</span> Редактировать</button>'
            + '<button type="button" class="kp-tbtn kp-chip kp-chip-save" id="kpFeSaveBtn" hidden title="Записать все правки одним сохранением">✓ Сохранить</button><button type="button" class="kp-tbtn kp-chip kp-chip-ghost" id="kpFeCancelBtn" hidden title="Отменить все несохранённые правки">✕ Отмена</button>'
            + '<span class="kp-tsep kp-list-only" aria-hidden="true"></span>'
            + '<button type="button" class="kp-tbtn kp-chip kp-list-only" id="kpLoadBtn" aria-pressed="false" title="Показать столбцы банков с нагрузкой ТБ текущего этапа. В режиме «Редактировать» нагрузку правят прямо в ячейках"><span class="kp-chip-ic" aria-hidden="true">▥</span> Банки</button>'
            + '<span class="btn-seg kp-dir-seg" id="kpDirSeg" role="group" aria-label="Направление проверок">'
            + '<button type="button" class="btn-seg-btn" data-dir="all">Всего ОАМ</button>'
            + '<button type="button" class="btn-seg-btn" data-dir="corp">Корпоративное</button>'
            + '<button type="button" class="btn-seg-btn" data-dir="retail_pvr">Розничное с ПВР</button>'
            + '<button type="button" class="btn-seg-btn" data-dir="retail_no_pvr">Розничное без ПВР</button>'
            + '</span>'
            + '<button type="button" class="kp-tbtn" id="kpLoadSumBtn" aria-haspopup="dialog" title="Нагрузка ТБ по всем ТБ">⚖ Нагрузка ТБ</button>'
            + '<button type="button" class="kp-tbtn kp-reset" id="kpResetBtn" hidden title="Снять все фильтры и сортировку столбцов">✕ Сбросить фильтры <b id="kpResetN"></b></button>';
        $('kpColsBtn').addEventListener('click', function(e) { e.stopPropagation(); kpOpenColsPop(this); });
        $('kpResetBtn').addEventListener('click', kpResetFilters);
        $('kpFeEditBtn').addEventListener('click',kpFeBegin); $('kpFeSaveBtn').addEventListener('click',kpFeSubmit); $('kpFeCancelBtn').addEventListener('click',kpFeCancel);
        $('kpMapSearch').addEventListener('input',function(){kp.search=this.value;kpRerender();});
        $('kpMapSort').addEventListener('change',function(){kp.toolbarSort=this.value;kp.sort={id:'',dir:0};kpRerender();});
        var deg = $('kpDirSeg');
        if (deg) deg.addEventListener('click', function(e) {
            var b = e.target && e.target.closest ? e.target.closest('[data-dir]') : null;
            if (!b) return;
            kp.direction = b.getAttribute('data-dir') || 'all';
            renderTasksFull();
        });
        document.addEventListener('keydown', kpLdKey);
        document.addEventListener('keydown', kpFeKey);
        $('kpLoadBtn').addEventListener('click', function() {
            // п.14: «Банки» можно раскрыть и скрыть и в режиме «Редактировать»; черновик нагрузки при скрытии сохраняется
            var li = document.querySelector('.kp-ld-inp'); if (li && li._kpCommit) { li._kpCommit(); if (document.querySelector('.kp-ld-inp.bad')) return; }
            kp.load = !kp.load; kpSavePrefs(); if (kp.load && !kp.ldSession) kpLdFetch(); else kpRerender(); kpLdControls();
        });
        $('kpLoadSumBtn').addEventListener('click', function() { kpLdFetch(kpLdOpenSum); });
    }
    kp.isList = !!isList;
    box.querySelectorAll('.kp-list-only').forEach(function(el) { el.hidden = !isList; });
    var lb = $('kpLoadBtn'); if (lb) { lb.setAttribute('aria-pressed', kp.load ? 'true' : 'false'); lb.classList.toggle('active', kp.load); }
    kpLdControls();
    if (kp.load && !kp.ld && !kp.ldBusy) kpLdFetch();
    var bd = $('kpColsBadge'); if (bd) bd.textContent = kpVisCols().length + '/' + kpAllCols().length;
    var n = kpActiveFilters().length + (kp.sort.dir ? 1 : 0) + (kp.search ? 1 : 0) + (kp.toolbarSort && kp.toolbarSort !== 'deadline_asc' ? 1 : 0);
    var rb = $('kpResetBtn'); if (rb) rb.hidden = !n;
    var rn = $('kpResetN'); if (rn) rn.textContent = n ? '(' + n + ')' : '';
    // Визуальное обновление активной кнопки направления
    var dirSeg = $('kpDirSeg');
    if (dirSeg) {
        dirSeg.querySelectorAll('[data-dir]').forEach(function(btn) {
            var isActive = btn.getAttribute('data-dir') === (kp.direction || 'all');
            btn.classList.toggle('active', isActive);
        });
    }
}
function kpMapStatuses() {
    var seen = {};
    state.tasks.forEach(function(t) {
        if (t.map_status && !kpTaskClosed(t)) seen[t.map_status] = true;
    });
    return Object.keys(seen).sort(function(a, b) { return a.localeCompare(b, 'ru'); });
}
/* ---- всплывающее окно (меню столбца / выбор столбцов) ---- */
function kpPopEl() {
    var el = $('kpPop');
    if (!el) {
        el = document.createElement('div');
        el.id = 'kpPop'; el.className = 'kp-pop'; el.hidden = true; el.setAttribute('role', 'dialog');
        document.body.appendChild(el);
        el.addEventListener('click', kpPopClick);
        el.addEventListener('change', kpPopChange);
        el.addEventListener('input', kpPopInput);
        el.addEventListener('keydown', function(e) {
            if (e.key === 'Enter' && e.target && e.target.classList && e.target.classList.contains('kp-search')) { e.preventDefault(); kpApplySearch(); kpClosePop(); }
        });
    }
    return el;
}
function kpClosePop() {
    var el = $('kpPop'); if (el) el.hidden = true;
    if (kp.menu && kp.menu.btn) kp.menu.btn.setAttribute('aria-expanded', 'false');
    kp.menu = null;
}
function kpPlacePop(el, btn) {
    el.hidden = false;
    var r = btn.getBoundingClientRect(), vw = document.documentElement.clientWidth, vh = window.innerHeight;
    el.style.maxHeight = (vh - 16) + 'px';
    var w = el.offsetWidth, h = el.offsetHeight, top = r.bottom + 4;
    if (top + h > vh - 8) top = Math.max(8, vh - h - 8);
    el.style.left = Math.max(8, Math.min(r.left, vw - w - 8)) + 'px';
    el.style.top = top + 'px';
    btn.setAttribute('aria-expanded', 'true');
}
function kpColValues(col) {
    var c = kpCtx(), map = {}, list = [];
    (kp.base || []).forEach(function(t) {
        var vs = col.vals(t, c); if (!vs.length) vs = [''];
        var seen = {};
        vs.forEach(function(v) {
            if (seen[v]) return; seen[v] = 1;
            if (!Object.prototype.hasOwnProperty.call(map, v)) { map[v] = { t: v, n: 0 }; list.push(map[v]); }
            map[v].n++;
        });
    });
    list.sort(function(a, b) {
        if (!a.t || !b.t) return a.t ? -1 : (b.t ? 1 : 0);
        return a.t.localeCompare(b.t, 'ru', { numeric: true, sensitivity: 'base' });
    });
    return list;
}
function kpOpenColMenu(btn) {
    var id = btn.getAttribute('data-kp-col'), col = kpColById(id);
    if (!col) return;
    if (kp.menu && kp.menu.type === 'col' && kp.menu.id === id) { kpClosePop(); return; }
    kpClosePop();
    var el = kpPopEl();
    kp.menu = { type: 'col', id: id, vals: kpColValues(col), btn: btn };
    el.setAttribute('aria-label', 'Столбец «' + col.label + '»');
    el.innerHTML = '<div class="kp-pop-title">' + escapeHtml(col.label) + '</div>'
        + '<button type="button" class="kp-mi" data-act="asc">▲ По возрастанию</button>'
        + '<button type="button" class="kp-mi" data-act="desc">▼ По убыванию</button>'
        + '<label class="kp-mi"><input type="checkbox" data-act="nonempty"> Без пропусков</label>'
        + '<div class="kp-pop-sec">Конкретные значения</div>'
        + '<input type="search" class="kp-search" placeholder="Поиск значения…" aria-label="Поиск значения" autocomplete="off" spellcheck="false">'
        + '<div class="kp-vals-act"><button type="button" class="kp-link" data-act="selall">Выбрать все</button><button type="button" class="kp-link" data-act="selnone">Снять все</button></div>'
        + '<ul class="kp-vals"></ul>'
        + '<div class="kp-pop-foot"><button type="button" class="kp-tbtn" data-act="clear">Сбросить</button><button type="button" class="kp-tbtn kp-primary" data-act="close">Готово</button></div>';
    kpSyncColMenu(true);
    kpPlacePop(el, btn);
    var s = el.querySelector('.kp-search'); if (s) s.focus({ preventScroll: true });
}
function kpSel(id) {
    var f = kp.filters[id], sel = {};
    if (f && f.values) Object.keys(f.values).forEach(function(v) { sel[v] = true; });
    else kp.menu.vals.forEach(function(v) { sel[v.t] = true; });
    return sel;
}
function kpSyncColMenu(rebuild) {
    var m = kp.menu, el = $('kpPop'); if (!m || m.type !== 'col' || !el) return;
    var f = kp.filters[m.id] || {}, sel = kpSel(m.id);
    var ne = el.querySelector('[data-act="nonempty"]'); if (ne) ne.checked = !!f.nonEmpty;
    el.querySelectorAll('[data-act="asc"],[data-act="desc"]').forEach(function(b) {
        var d = b.getAttribute('data-act') === 'asc' ? 1 : -1;
        b.classList.toggle('active', kp.sort.id === m.id && kp.sort.dir === d);
    });
    var ul = el.querySelector('.kp-vals');
    if (rebuild) {
        ul.innerHTML = m.vals.map(function(v, i) {
            return '<li><label title="' + escapeHtml(v.t || '(пусто)') + '"><input type="checkbox" data-vi="' + i + '"><span class="kp-vt">' + (v.t ? escapeHtml(v.t) : '<i>(пусто)</i>') + '</span><span class="kp-vn">' + v.n + '</span></label></li>';
        }).join('') || '<li class="kp-meta">Нет значений</li>';
    }
    ul.querySelectorAll('input[data-vi]').forEach(function(cb) { cb.checked = !!sel[m.vals[+cb.getAttribute('data-vi')].t]; });
}
function kpSetValues(id, sel) {
    var all = kp.menu.vals, f = kp.filters[id] || (kp.filters[id] = { nonEmpty: false, values: null });
    var allOn = all.every(function(v) { return sel[v.t]; });
    f.values = allOn ? null : sel;
    if (!f.nonEmpty && !f.values) delete kp.filters[id];
    kpRerender(); kpSyncColMenu(false);
}
function kpMatchingVals() {
    var el = $('kpPop'), q = el && el.querySelector('.kp-search') ? el.querySelector('.kp-search').value.trim().toLowerCase() : '';
    return { q: q, hits: kp.menu.vals.filter(function(v) { return !q || (v.t || '(пусто)').toLowerCase().indexOf(q) >= 0; }) };
}
function kpColsListHtml() {
    var ord = kpOrder(), nVis = kpVisCols().length, last = ord.length - 1;
    return ord.map(function(id, k) {
        var col = kpColById(id), on = !kp.hidden[id];
        return '<li class="kp-ci' + (on ? '' : ' off') + '" draggable="true" data-k="' + k + '">'
            + '<span class="kp-grip" aria-hidden="true">⋮⋮</span>'
            + '<label><input type="checkbox" data-ck="' + k + '"' + (on ? ' checked' : '') + (on && nVis <= 1 ? ' disabled title="Нужен хотя бы один столбец"' : '') + '><span>' + escapeHtml(col.label) + '</span></label>'
            + '<button type="button" class="kp-mv" data-k="' + k + '" data-d="-1" aria-label="Выше: ' + escapeHtml(col.label) + '"' + (k === 0 ? ' disabled' : '') + '>↑</button>'
            + '<button type="button" class="kp-mv" data-k="' + k + '" data-d="1" aria-label="Ниже: ' + escapeHtml(col.label) + '"' + (k === last ? ' disabled' : '') + '>↓</button></li>';
    }).join('');
}
function kpOpenColsPop(btn) {
    if (kp.menu && kp.menu.type === 'cols') { kpClosePop(); return; }
    kpClosePop();
    var el = kpPopEl();
    kp.menu = { type: 'cols', btn: btn };
    el.setAttribute('aria-label', 'Столбцы таблицы');
    el.innerHTML = '<div class="kp-pop-title">Столбцы таблицы</div>'
        + '<div class="kp-meta">Галочка — показывать столбец. Порядок — перетащите строку или нажмите ↑ ↓.</div>'
        + '<ul class="kp-cols">' + kpColsListHtml() + '</ul>'
        + '<div class="kp-pop-foot"><button type="button" class="kp-tbtn" data-act="showall">Показать все</button>'
        + '<button type="button" class="kp-tbtn" data-act="resetorder">Исходный порядок</button>'
        + '<button type="button" class="kp-tbtn kp-primary" data-act="close">Готово</button></div>';
    kpPlacePop(el, btn);
    kpBindColsDrag(el);
}
function kpColsChanged(focusSel) {
    kpSavePrefs(); kpRerender();
    var el = $('kpPop'), ul = el && kp.menu && kp.menu.type === 'cols' && el.querySelector('.kp-cols');
    if (!ul) return;
    ul.innerHTML = kpColsListHtml();
    var f = focusSel && ul.querySelector(focusSel);
    if (f && f.disabled) f = null;
    if (f) f.focus({ preventScroll: true });
}
function kpMoveCol(from, to) {
    var ord = kpOrder();
    if (from === to || from < 0 || to < 0 || from >= ord.length || to >= ord.length) return false;
    var n = ord.splice(from, 1)[0]; ord.splice(to, 0, n); kp.order = ord;
    return true;
}
function kpBindColsDrag(el) {
    var from = -1;
    el.addEventListener('dragstart', function(e) { var li = e.target.closest && e.target.closest('.kp-ci'); if (!li) return; from = +li.getAttribute('data-k'); li.classList.add('drag'); try { e.dataTransfer.setData('text/plain', String(from)); e.dataTransfer.effectAllowed = 'move'; } catch (x) {} });
    el.addEventListener('dragover', function(e) { if (from >= 0 && e.target.closest && e.target.closest('.kp-ci')) e.preventDefault(); });
    el.addEventListener('drop', function(e) { var li = e.target.closest && e.target.closest('.kp-ci'); if (!li || from < 0) return; e.preventDefault(); if (kpMoveCol(from, +li.getAttribute('data-k'))) kpColsChanged(); from = -1; });
    el.addEventListener('dragend', function() { from = -1; el.querySelectorAll('.kp-ci.drag').forEach(function(x) { x.classList.remove('drag'); }); });
}
function kpPopClick(e) {
    var m = kp.menu; if (!m) return;
    var b = e.target.closest('button'); if (!b) return;
    var act = b.getAttribute('data-act');
    if (m.type === 'cols') {
        if (b.classList.contains('kp-mv')) {
            var k = +b.getAttribute('data-k'), d = +b.getAttribute('data-d');
            if (kpMoveCol(k, k + d)) kpColsChanged('.kp-mv[data-k="' + (k + d) + '"][data-d="' + d + '"]');
        } else if (act === 'showall') { kp.hidden = {}; kpColsChanged(); }
        else if (act === 'resetorder') { kp.order = null; kpColsChanged(); }
        else if (act === 'close') kpClosePop();
        return;
    }
    var id = m.id;
    if (act === 'asc' || act === 'desc') {
        var dir = act === 'asc' ? 1 : -1;
        kp.sort = (kp.sort.id === id && kp.sort.dir === dir) ? { id: '', dir: 0 } : { id: id, dir: dir };
        kpClosePop(); kpRerender();
    } else if (act === 'selall' || act === 'selnone') {
        var mv = kpMatchingVals(), sel = kpSel(id);
        if (act === 'selall') { if (mv.q) { sel = {}; mv.hits.forEach(function(v) { sel[v.t] = true; }); } else m.vals.forEach(function(v) { sel[v.t] = true; }); }
        else sel = {};
        if (mv.q) {   /* при поиске — только черновик по найденным, применится по «Готово» */
            $('kpPop').querySelectorAll('.kp-vals li:not([hidden]) input[data-vi]').forEach(function(cb) { cb.checked = act === 'selall'; });
            return;
        }
        kpSetValues(id, sel);
    } else if (act === 'clear') {
        delete kp.filters[id];
        if (kp.sort.id === id) kp.sort = { id: '', dir: 0 };
        var s = $('kpPop').querySelector('.kp-search'); if (s) { s.value = ''; kpPopInput({ target: s }); }
        kpRerender(); kpSyncColMenu(false);
    } else if (act === 'close') { kpApplySearch(); kpClosePop(); }
}
function kpPopChange(e) {
    var m = kp.menu, t = e.target; if (!m || !t) return;
    if (m.type === 'cols' && t.hasAttribute('data-ck')) {
        var k = +t.getAttribute('data-ck'), id = kpOrder()[k];
        if (t.checked) delete kp.hidden[id];
        else if (kpVisCols().length > 1) { kp.hidden[id] = true; delete kp.filters[id]; if (kp.sort.id === id) kp.sort = { id: '', dir: 0 }; }
        kpColsChanged('input[data-ck="' + k + '"]');
        return;
    }
    if (m.type !== 'col') return;
    if (t.getAttribute('data-act') === 'nonempty') {
        var f = kp.filters[m.id] || (kp.filters[m.id] = { nonEmpty: false, values: null });
        f.nonEmpty = !!t.checked;
        if (!f.nonEmpty && !f.values) delete kp.filters[m.id];
        kpRerender(); kpSyncColMenu(false);
    } else if (t.hasAttribute('data-vi')) {
        if (kpMatchingVals().q) return;   /* черновик поиска */
        var sel = kpSel(m.id), v = m.vals[+t.getAttribute('data-vi')].t;
        if (t.checked) sel[v] = true; else delete sel[v];
        kpSetValues(m.id, sel);
    }
}
/* бэклог п.2: поиск в фильтре столбца работает как в Excel — найденные значения отмечены,
   галочки правятся как черновик, «Готово» (или Enter) оставляет в фильтре только отмеченные найденные.
   Значения вне поиска на результат не влияют; если ничего не найдено — фильтр не меняется. */
function kpPopInput(e) {
    var t = e.target; if (!t || !t.classList || !t.classList.contains('kp-search')) return;
    var q = t.value.trim().toLowerCase(), el = $('kpPop'), hits = 0;
    el.querySelectorAll('.kp-vals li').forEach(function(li) {
        var lb = li.querySelector('label'); if (!lb) return;
        li.hidden = !!q && (lb.getAttribute('title') || '').toLowerCase().indexOf(q) < 0;
        if (!li.hidden) hits++;
        var cb = lb.querySelector('input[data-vi]'); if (q && cb && !li.hidden) cb.checked = true;
    });
    var ul = el.querySelector('.kp-vals'), nh = el.querySelector('.kp-nohit');
    if (q && !hits && ul && !nh) { nh = document.createElement('li'); nh.className = 'kp-meta kp-nohit'; ul.appendChild(nh); }
    if (nh) { nh.hidden = !q || hits > 0; nh.textContent = 'Ничего не найдено — «Готово» оставит фильтр как был'; }
    var ok = el.querySelector('[data-act="close"]');
    if (ok) ok.textContent = q && hits ? 'Готово (' + hits + ')' : 'Готово';
    if (!q) kpSyncColMenu(false);
}
/* «Готово» при активном поиске: фильтр = отмеченные среди найденных */
function kpApplySearch() {
    var m = kp.menu, el = $('kpPop'); if (!m || m.type !== 'col' || !el) return false;
    var mv = kpMatchingVals(); if (!mv.q) return false;
    if (!mv.hits.length) return true;
    var sel = {};
    el.querySelectorAll('.kp-vals li:not([hidden]) input[data-vi]').forEach(function(cb) {
        if (cb.checked) sel[m.vals[+cb.getAttribute('data-vi')].t] = true;
    });
    kpSetValues(m.id, sel);
    return true;
}
/* ---- правка «Статус АП» и «Загрузки ТБ» прямо в таблице карты ---- */
var TRK_LOAD_K = { 'проверка': 1, 'подготовка': 0.7, 'реализация': 0.5, 'в работе': 1 };
var KP_MAPST_ORDER = ['план', 'подготовка', 'проверка', 'реализация', 'оценка тб', 'завершено', 'отмена', 'в работе', 'оценка'];
/* v1.24 (бэклог п.3): цвет плашки «Статуса АП» (таблица связки этапов), подсказка о плане, «План» скрыт от user/guest */
var KP_MS_KEY = { 'план': 'plan', 'подготовка': 'prep', 'проверка': 'check', 'реализация': 'real',
    'оценка тб': 'eval', 'оценка': 'eval',
    'завершено': 'done', 'завершена': 'done', 'завершен': 'done', 'отмена': 'cancel', 'отменено': 'cancel', 'отменена': 'cancel' };
/* v1.25: «Окончание этапа» в карте = конец текущего этапа плана (сервер: map_end), без плана — дата из карты или срок */
function kpMapEnd(t) {
    if (Object.prototype.hasOwnProperty.call(t, 'map_end')) return t.map_end || '';
    return ''; // server map_end is authoritative
}
function kpFmtD(iso) { var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || '')); return m ? m[3] + '.' + m[2] + '.' + m[1] : String(iso || ''); }
function kpOverdue(t) {
    var e = kpMapEnd(t);
    return /^\d{4}-\d{2}-\d{2}$/.test(e) && e < todayISO() && !kpTaskClosed(t) && !/^отмен/i.test(String(t.map_status || '').trim());
}
/* бэклог п.2: дней до окончания текущего этапа (отриц. — просрочено); null — даты нет, проверка закрыта или отменена */
function kpDaysLeft(t) {
    var e = kpMapEnd(t);
    if (!/^\d{4}-\d{2}-\d{2}$/.test(e) || kpTaskClosed(t) || /^отмен/i.test(String(t.map_status || '').trim())) return null;
    var a = String(todayISO()).split('-'), b = e.split('-');
    return Math.round((Date.UTC(+b[0], b[1] - 1, +b[2]) - Date.UTC(+a[0], a[1] - 1, +a[2])) / 864e5);
}
function kpDaysLeftTxt(d) { return d < 0 ? 'просрочено ' + (-d) + ' дн.' : (d === 0 ? 'сегодня' : d + ' дн.'); }
function kpExtBadge(t) {
    var x = Array.isArray(t && t.extensions) ? t.extensions : [];
    if (!x.length) return '';
    var tip = 'Срок продлевали: ' + x.length + '\n' + x.map(function(e) {
        return (e.at ? kpFmtD(e.at) + ': ' : '') + (e.prev ? kpFmtD(e.prev) : '—') + ' → ' + (e.new ? kpFmtD(e.new) : '—')
            + (e.days ? ' (' + (e.days > 0 ? '+' : '') + e.days + ' дн.)' : '') + (e.reason ? ' — ' + e.reason : '');
    }).join('\n');
    return ' <span class="kp-ext" title="' + escapeHtml(tip) + '">↻' + x.length + '</span>';
}
function kpMsKey(m) { if (m === 'В работе') return 'check'; if (m === 'Оценка') return 'real'; return KP_MS_KEY[String(m || '').trim().toLowerCase().replace(/ё/g, 'е')] || 'other'; }
function kpPlanNote(t) { var p = t && t.plan; return p ? ' · по плану: ' + (p.stage_label ? 'этап «' + p.stage_label + '»' : 'этапы ещё не начались') : ''; }
function kpPlanVisible(t) {
    var r = (state.currentUser && state.currentUser.role) || '';
    return /^(admin|superadmin)$/.test(r) || String(t.map_status || '').trim().toLowerCase() !== 'план';
}
function kpMapStRank(v) { var i = KP_MAPST_ORDER.indexOf(String(v || '').trim().toLowerCase()); return i < 0 ? 99 : i; }
/* выбрать можно только статусы, которые приходили из файла карты */
function kpMapStatuses() {
    var seen = {};
    /* список с сервера: все статусы из загруженных файлов, даже если сейчас ни у одной проверки такого нет */
    (state.mapStatuses || []).forEach(function(m) { m = String(m || '').trim(); if (m && !seen[m.toLowerCase()]) seen[m.toLowerCase()] = m; });
    (state.tasks || []).forEach(function(t) { var m = String(t.map_status || '').trim(); if (m && !seen[m.toLowerCase()]) seen[m.toLowerCase()] = m; });
    return Object.keys(seen).map(function(k) { return seen[k]; })
        .sort(function(a, b) { return kpMapStRank(a) - kpMapStRank(b) || a.localeCompare(b, 'ru'); });
}
function kpEdClose() { var el = $('kpEdPop'); if (el) el.remove(); }
function kpEdPlace(el, anchor) {
    // v1.25: окно растёт после открытия (предпросмотр плана, причина переноса срока, сообщение) — его ставят заново
    // при каждом изменении размера, чтобы «Сохранить» не уходила за край экрана (окно position:fixed не прокручивается).
    if (anchor) el._anchor = anchor; else anchor = el._anchor;
    var vw = document.documentElement.clientWidth, vh = window.innerHeight;
    el.style.maxHeight = (vh - 12) + 'px'; el.style.overflowY = 'auto';
    if (!anchor || !anchor.isConnected) {
        var top0 = parseFloat(el.style.top) || 6;
        el.style.top = Math.max(6, Math.min(top0, vh - el.offsetHeight - 6)) + 'px';
        return;
    }
    var r = anchor.getBoundingClientRect();
    el.style.left = '0px'; el.style.top = '0px';
    var w = el.offsetWidth, h = el.offsetHeight;
    el.style.left = Math.max(6, Math.min(r.left, vw - w - 6)) + 'px';
    el.style.top = (r.bottom + h + 6 <= vh ? r.bottom + 4 : Math.max(6, r.top - h - 4)) + 'px';
}
function kpEdSave(t, body, el) {
    body.id = t.id;
    var btns = el.querySelectorAll('button'); Array.prototype.forEach.call(btns, function(b) { b.disabled = true; });
    var msg = el.querySelector('.kp-ed-msg'); if (msg) { msg.textContent = 'Сохраняю…'; msg.className = 'kp-ed-msg'; }
    apiJson('/api/tracker/map/task', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), label: 'Сохранение' })
        .then(function(r) {
            if (!r || !r.success) throw new Error((r && r.error) || 'Не удалось сохранить');
            kpApplyMapResp(t.id, r);
            kpEdClose(); kpRerender();
            if (r.changed) notify('✅ Сохранено', 'success');
        })
        .catch(function(e) {
            Array.prototype.forEach.call(btns, function(b) { b.disabled = false; });
            if (msg) { msg.textContent = '❌ ' + ((e && e.message) || 'Ошибка'); msg.className = 'kp-ed-msg err'; }
        });
}
/* ---- ответ /api/tracker/map/task -> state.tasks (оценка банков — только во вкладке «Рейтинг и загрузка ТБ») ---- */
function kpApplyMapResp(id, r, noLd) {
    (state.tasks || []).forEach(function(x) {
        if (x.id !== id) return;
        ['status', 'map_status', 'map_scores_json', 'map_points_json', 'map_project_json'].forEach(function(k) { if (r[k] !== undefined) x[k] = r[k]; });
        if (r.task) Object.keys(r.task).forEach(function(k) { x[k] = r.task[k]; });  // v1.25: этапы, срок, окончание этапа
    });
    if (r.shift && ((r.shift.changes || []).length || r.shift.deadline !== r.shift.old_deadline) && typeof loadState === 'function') {
        try { loadState(); } catch (e) {}  // план изменён — Гант и нагрузка пересчитываются
    }
    if (!noLd && kp.ld) kpLdFetch();  // «Загрузка ТБ» и «Статус АП» меняют текущую нагрузку
    if (window.trkRatingReload) try { window.trkRatingReload(); } catch (e) {}
}
function kpNum(v) { return String(v).replace('.', ','); }
/* v1.24: смена «Статуса АП» баллов не требует — оценка проверки в «Рейтинг и загрузка ТБ» (уведомление администраторам) */
function kpSetMapStatus(t, v, el) { kpEdSave(t, { map_status: v }, el); }
function kpOpenEditor(btn) {
    var tr = btn.closest('tr[data-id]'); if (!tr) return;
    var id = tr.getAttribute('data-id'), kind = btn.getAttribute('data-kp-edit');
    var t = (state.tasks || []).find(function(x) { return x.id === id; }); if (!t) return;
    kpEdClose(); kpTipHide(); kpClosePop();
    var el = document.createElement('div');
    el.id = 'kpEdPop'; el.className = 'kp-ed-pop'; el.setAttribute('role', 'dialog');
    el.setAttribute('data-id', id); el.setAttribute('data-kind', kind);
    var title = escapeHtml(String(t.name || '').slice(0, 90));
    if (kind === 'mapst') {
        var isOther = t.task_kind === 'other';
        var cur = isOther ? trkOtherStatus(t) : String(t.map_status || '').trim(), pl = isOther ? null : (t.plan || null), e0 = kpMapEnd(t);
        /* v1.25: вручную — любой статус, кроме «Завершено» (его ставит согласование оценок суперадмином);
           у проверки с планом смена статуса и даты окончания этапа правит этапы плана (предпросмотр — dry_run) */
        var list = isOther ? TRK_OTHER_STATUSES.filter(function(m) { return m !== 'Завершено'; }) : ((state.mapStatuses && state.mapStatuses.length) ? state.mapStatuses.slice() : kpMapStatuses())
            .filter(function(m) { return !/^заверш/i.test(m); });
        var sel = cur, endTouched = false, need = false, seq = 0;
        var isCancel = function(m) { return /^отмен/i.test(String(m || '')); };
        el.setAttribute('aria-label', 'Статус АП');
        el.innerHTML = '<div class="kp-ed-h">Статус АП</div><div class="kp-ed-sub">' + title + '</div>'
            + (pl ? '<div class="kp-ed-sub kp-ed-plan">По плану: ' + (pl.stage_label ? 'этап «' + escapeHtml(pl.stage_label) + '»' : 'этапы ещё не начались')
                + '. Смена статуса или даты правит этапы плана.</div>' : '')
            + (/^заверш/i.test(cur) ? '<div class="kp-ed-sub">«Завершено» ставится согласованием оценок в «Рейтинг и загрузка ТБ».</div>' : '')
            + (list.length ? '<div class="kp-ed-opts">' + list.map(function(m) {
                var k = t.task_kind === 'other' ? (m === 'В работе' ? 1 : 0) : TRK_LOAD_K[m.toLowerCase()];
                return '<button type="button" class="kp-ed-opt' + (m === cur ? ' on' : '') + '" data-v="' + escapeHtml(m) + '">' + escapeHtml(m)
                    + '<span>' + (isOther ? (k ? 'нагрузка' : 'не учит.') : (k ? '×' + String(k).replace('.', ',') : 'не учит.')) + '</span></button>';
            }).join('') + '</div>' : '<div class="kp-ed-sub">Статусов нет: загрузите карту проверок из файла</div>')
            + '<label class="kp-ed-row">' + (isOther ? 'Окончание периода' : 'Окончание этапа') + ' <input type="date" id="kpEdEnd" value="' + escapeHtml(/^\d{4}-\d{2}-\d{2}$/.test(e0) ? e0 : '') + '"' + (isCancel(cur) ? ' disabled' : '') + '></label>'
            + '<div class="kp-ed-prev" id="kpEdPrev"></div>'
            + '<label class="kp-ed-row kp-ed-reason" id="kpEdReasonRow" hidden>Причина переноса срока <input type="text" id="kpEdReason" maxlength="500" placeholder="срок проверки меняется — укажите причину"></label>'
            + '<div class="kp-ed-msg"></div>'
            + '<div class="kp-ed-act"><button type="button" class="kp-tbtn" data-ed="cancel">Закрыть</button><button type="button" class="kp-tbtn kp-ed-ok" data-ed="save">Сохранить</button></div>';
        var preview = function() {
            var my = ++seq, pv = el.querySelector('#kpEdPrev'), rr = el.querySelector('#kpEdReasonRow'), en = el.querySelector('#kpEdEnd');
            en.disabled = isCancel(sel);
            if (isCancel(sel)) { pv.innerHTML = ''; rr.hidden = true; need = false; return; }
            var b = { id: t.id, map_status: sel, dry_run: true };
            if (endTouched) b.plan_end = en.value;
            pv.innerHTML = '<span class="kp-muted">' + (isOther ? 'Считаю изменения периодов…' : 'Считаю изменения плана…') + '</span>';
            apiJson('/api/tracker/map/task', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b), label: 'Предпросмотр' })
                .then(function(r) {
                    if (my !== seq) return;
                    if (!r || !r.success) throw new Error((r && r.error) || 'Ошибка');
                    var p = r.preview || {}; need = !isOther && !!r.need_reason; rr.hidden = !need;
                    if (isOther) {
                        if (!endTouched) en.value = p.end || '';
                        pv.innerHTML = '<div class="kp-ed-prev-h">' + escapeHtml(p.status || sel) + ' · Периоды:</div><ul>' + (p.periods || []).map(function(x) { return '<li>' + escapeHtml(kpFmtD(x.start)) + ' — ' + escapeHtml(kpFmtD(x.end)) + '</li>'; }).join('') + '</ul>';
                        return;
                    }
                    if (!endTouched && p.end) en.value = p.end;
                    var rows = (p.changes || []).map(function(c) {
                        return '<li>' + escapeHtml(c.label) + ': ' + (c.old ? kpFmtD(c.old) : '—') + ' → ' + (c.new ? kpFmtD(c.new) : '—') + '</li>';
                    });
                    if (p.deadline !== p.old_deadline) rows.push('<li class="kp-ed-dl">Срок проверки: ' + (p.old_deadline ? kpFmtD(p.old_deadline) : '—') + ' → '
                        + kpFmtD(p.deadline) + (p.deadline_days ? ' (' + (p.deadline_days > 0 ? '+' : '') + p.deadline_days + ' дн.)' : '') + '</li>');
                    pv.innerHTML = rows.length ? '<div class="kp-ed-prev-h">Изменится в плане:</div><ul>' + rows.join('') + '</ul>' : '<span class="kp-muted">План не меняется</span>';
                })
                .catch(function(e) {
                    if (my !== seq) return;
                    need = false; rr.hidden = true;
                    pv.innerHTML = '<span class="kp-ed-err">❌ ' + escapeHtml(((e && e.message) || 'Ошибка').replace(/^HTTP \d+ — /, '')) + '</span>';
                });
        };
        var saveSt = function() {
            var en = el.querySelector('#kpEdEnd'), rs = el.querySelector('#kpEdReason'), msg = el.querySelector('.kp-ed-msg');
            var b = { map_status: sel };
            if (!isCancel(sel) && endTouched) b.plan_end = en.value;
            if (need) {
                var why = rs.value.trim();
                if (!why) { msg.textContent = '❌ Укажите причину переноса срока'; msg.className = 'kp-ed-msg err'; rs.focus(); return; }
                b.reason = why;
            }
            if (sel === cur && !Object.prototype.hasOwnProperty.call(b, 'plan_end')) { kpEdClose(); return; }
            kpEdSave(t, b, el);
        };
        el.addEventListener('click', function(e) {
            var o = e.target.closest && e.target.closest('.kp-ed-opt');
            if (o) {
                sel = o.getAttribute('data-v');
                Array.prototype.forEach.call(el.querySelectorAll('.kp-ed-opt'), function(x) { x.classList.toggle('on', x === o); });
                preview(); return;
            }
            var b = e.target.closest && e.target.closest('[data-ed]'); if (!b) return;
            if (b.getAttribute('data-ed') === 'save') saveSt(); else kpEdClose();
        });
        el.addEventListener('change', function(e) { if (e.target && e.target.id === 'kpEdEnd') { endTouched = true; preview(); } });
        el.addEventListener('keydown', function(e) { if (e.key === 'Enter' && e.target && e.target.id === 'kpEdReason') { e.preventDefault(); saveSt(); } });
        /* бэклог п.2: ошибка «Укажите причину» исчезает, как только причина введена */
        el.addEventListener('input', function(e) {
            if (!e.target || e.target.id !== 'kpEdReason' || !e.target.value.trim()) return;
            var msg = el.querySelector('.kp-ed-msg.err'); if (msg) { msg.textContent = ''; msg.className = 'kp-ed-msg'; }
        });
    }
    el._openedAt = Date.now();  // прокрутка в первые мгновения (подвод ячейки к экрану, фокус) окно не закрывает
    document.body.appendChild(el);
    kpEdPlace(el, btn);
    if (window.ResizeObserver) {
        var ro = new ResizeObserver(function() { if (el.isConnected) kpEdPlace(el); else ro.disconnect(); });
        ro.observe(el);
    }
    var f = (kind === 'mapst' ? el.querySelector('.kp-ed-opt.on') : null) || el.querySelector('input') || el.querySelector('.kp-ed-opt.on') || el.querySelector('button');
    if (f) { try { f.focus({ preventScroll: true }); } catch (e) { f.focus(); } }
}
document.addEventListener('mousedown', function(e) {
    var el = $('kpEdPop'); if (!el || el.contains(e.target)) return;
    if (e.target.closest && e.target.closest('[data-kp-edit]')) return;
    kpEdClose();
});
document.addEventListener('keydown', function(e) { if (e.key === 'Escape' && $('kpEdPop')) kpEdClose(); });
window.addEventListener('resize', kpEdClose);
document.addEventListener('scroll', function(e) {
    var el = $('kpEdPop'); if (!el || el.contains(e.target)) return;
    if (Date.now() - (el._openedAt || 0) < 400) { kpEdPlace(el, document.querySelector('.kp-row[data-id="' + el.getAttribute('data-id') + '"] [data-kp-edit="' + el.getAttribute('data-kind') + '"]')); return; }
    kpEdClose();
}, true);
/* обрезка и меню шапки: перехватываем раньше, чем клик по строке откроет проверку */
function kpBindList(list) {
    if (list._kpBound) return;
    list._kpBound = true;
    list.addEventListener('click', function(e) {
        var t = e.target; if (!t || !t.closest) return;
        var ob = t.closest('[data-kp-open]');
        if (ob && list.contains(ob)) {
            e.preventDefault(); e.stopPropagation();
            var k = ob.getAttribute('data-kp-open');
            if (kp.open[k]) delete kp.open[k]; else kp.open[k] = true;
            kpTipHide();
            kpRerender();
            return;
        }
        var hb = t.closest('.kp-hbtn');
        if (hb && list.contains(hb)) { e.preventDefault(); e.stopPropagation(); kpOpenColMenu(hb); return; }
        if (kp.fe) {  // п.1: в режиме правки строка не открывает карточку, щелчок выбирает ячейку
            if (t.closest('.kp-fe-inp')) { e.stopPropagation(); return; }
            var fc = t.closest('td[data-fe]');
            if (fc && list.contains(fc)) { e.preventDefault(); e.stopPropagation(); if (!fc.querySelector('.kp-fe-inp')) { if (e.detail > 1) kpFeEdit(fc); else kpFeFocus(fc); } return; }
            if (t.closest('[data-act="delete"]')) { e.preventDefault(); e.stopPropagation(); notify('Сначала сохраните или отмените правки таблицы', 'error'); return; }
            if (t.closest('tr.kp-row') && !t.closest('[data-kp-edit]') && !t.closest('td.kp-ld')) { e.stopPropagation(); return; }
        }
        var ld = t.closest('td.kp-ld');
        if (ld && list.contains(ld)) { e.preventDefault(); e.stopPropagation(); if (ld.hasAttribute('data-ld-bank') && !ld.querySelector('input')) { if (e.detail > 1) kpLdEdit(ld); else kpLdFocus(ld); } return; }
        var eb = t.closest('[data-kp-edit]');
        if (eb && list.contains(eb)) { e.preventDefault(); e.stopPropagation(); kpOpenEditor(eb); }
    }, true);
}
document.addEventListener('mousedown', function(e) {
    if (!kp.menu) return;
    var t = e.target, pop = $('kpPop');
    if (pop && pop.contains(t)) return;
    if (t.closest && (t.closest('.kp-hbtn') || t.closest('#kpColsBtn'))) return;
    kpClosePop();
});
document.addEventListener('keydown', function(e) {
    if (e.key === 'Escape' && kp.menu) { var b = kp.menu.btn; kpClosePop(); if (b && document.contains(b)) b.focus(); }
});
document.addEventListener('click', function(e) {
    var a = e.target && e.target.closest && e.target.closest('#panel-tasks .trk-empty-reset');
    if (a) { e.preventDefault(); kpResetFilters(); }
});
window.addEventListener('resize', function() { if (kp.menu) kpClosePop(); });
/* облачко с полным текстом при наведении на сокращённую ячейку — как в «Таблице текущих проектов» */
var kpTip = { el: null, timer: 0, hideTimer: 0, cell: null };
function kpTipEl() {
    if (kpTip.el && document.contains(kpTip.el)) return kpTip.el;
    var el = document.createElement('div');
    el.className = 'kp-tip'; el.id = 'kpTip'; el.setAttribute('role', 'tooltip'); el.hidden = true;
    el.addEventListener('mouseenter', function() { clearTimeout(kpTip.hideTimer); });
    el.addEventListener('mouseleave', kpTipLater);
    document.body.appendChild(el);
    kpTip.el = el;
    return el;
}
function kpTipHide() {
    clearTimeout(kpTip.timer); clearTimeout(kpTip.hideTimer);
    kpTip.cell = null;
    if (kpTip.el) kpTip.el.hidden = true;
}
function kpTipLater() { clearTimeout(kpTip.timer); clearTimeout(kpTip.hideTimer); kpTip.hideTimer = setTimeout(kpTipHide, 200); }
function kpTipShow(cut) {
    var el = kpTipEl();
    el.textContent = cut.getAttribute('data-full') || '';
    el.hidden = false; el.scrollTop = 0;
    var rc = cut.getBoundingClientRect(), vw = document.documentElement.clientWidth, vh = window.innerHeight;
    el.style.maxHeight = (vh - 16) + 'px';
    var w = el.offsetWidth, h = el.offsetHeight, top = rc.bottom + 6;
    if (top + h > vh - 8) top = rc.top - h - 6 >= 8 ? rc.top - h - 6 : Math.max(8, vh - h - 8);
    el.style.left = Math.max(8, Math.min(rc.left, vw - w - 8)) + 'px';
    el.style.top = top + 'px';
    kpTip.cell = cut;
}
document.addEventListener('mouseover', function(e) {
    var cut = e.target && e.target.closest && e.target.closest('#tasksFullList .kp-cut');
    if (!cut) return;
    clearTimeout(kpTip.hideTimer);
    if (kpTip.cell === cut && kpTip.el && !kpTip.el.hidden) return;
    clearTimeout(kpTip.timer);
    kpTip.timer = setTimeout(function() { if (document.contains(cut)) kpTipShow(cut); }, 250);
});
document.addEventListener('mouseout', function(e) {
    var cut = e.target && e.target.closest && e.target.closest('#tasksFullList .kp-cut');
    if (!cut || (e.relatedTarget && cut.contains(e.relatedTarget))) return;
    clearTimeout(kpTip.timer);
    if (kpTip.cell) kpTipLater();
});
document.addEventListener('scroll', function(e) { if (kpTip.cell && !(kpTip.el && kpTip.el.contains(e.target))) kpTipHide(); }, true);
/* «Загрузка ТБ» из листа «Карта проверок» (tasks.map_scores_json): «ББ 1,0 · ЦЧБ 1,5» */
var TRK_MAP_BANKS = ['ББ', 'ВВБ', 'ДВБ', 'МБ', 'ПБ', 'СЗБ', 'СИБ', 'СРБ', 'УБ', 'ЦЧБ', 'ЮЗБ'];
function trkMapScores(t) {
    try { var o = JSON.parse((t && t.map_scores_json) || '{}'); return (o && typeof o === 'object') ? o : {}; } catch (e) { return {}; }
}
function trkMapScoresHtml(t) {
    var o = trkMapScores(t);
    var ks = TRK_MAP_BANKS.filter(function(b) { return typeof o[b] === 'number' && o[b]; });
    Object.keys(o).forEach(function(b) { if (ks.indexOf(b) < 0 && typeof o[b] === 'number' && o[b]) ks.push(b); });
    if (!ks.length) return '<span class="kp-muted">—</span>';
    return ks.map(function(b) { return '<span class="kp-score">' + escapeHtml(b) + '&nbsp;' + String(o[b].toFixed(1)).replace('.', ',') + '</span>'; }).join(' ');
}
window.trkMapScores = trkMapScores;
/* Кураторы ЦА: к фиксированному списку добавляем значения, которые уже есть у задач (из загрузки карты) */
function trkSyncCuratorOptions(sel) {
    if (!sel || sel.tagName !== 'SELECT') return;
    var have = {};
    Array.prototype.forEach.call(sel.options, function(o) { have[o.value] = 1; });
    var add = {};
    (state.tasks || []).forEach(function(t) { var c = String(t.curator || '').trim(); if (c && !have[c]) add[c] = 1; });
    var cur = sel.value;
    Object.keys(add).sort(function(a, b) { return a.localeCompare(b, 'ru'); }).forEach(function(c) {
        var o = document.createElement('option'); o.value = c; o.textContent = c;
        var last = sel.querySelector('option[value="нет"]');
        sel.insertBefore(o, last || null);
    });
    sel.value = cur;
}
window.trkSyncCuratorOptions = trkSyncCuratorOptions;

/* ---------- Загрузка листа «Карта проверок» (только администратор) ---------- */
var _mapImp = { file: null, busy: false, can: false, why: '' };
/* Кнопка «Загрузить» не выключается атрибутом disabled: выключенная кнопка молча глотает клик.
   Когда загружать нечего, она приглушена, а по клику объясняет причину. */
function _mapImpGo(can, why) {
    _mapImp.can = !!can; _mapImp.why = why || '';
    var b = $('mapImportGo'); if (!b) return;
    b.disabled = false;
    b.classList.toggle('is-idle', !can);
    b.setAttribute('aria-disabled', can ? 'false' : 'true');
    b.title = can ? 'Записать изменения из файла в трекер' : (why || '');
}
/* Карман ПВР: любое название с «ПВР» без учёта регистра и пробелов
   («ПВР», «ПВР_2027», «ПВР_розн», «Применение ПВР 2026»). То же правило в svod.py и gantt.py. */
function kpIsPvrPocket(p) {
    var t = String(p || '').replace(/\s+/g, '').toLowerCase();
    return t.indexOf('пвр') !== -1 || t.indexOf('pvr') !== -1;
}
var MAP_FIELD_LABELS = { task_type: 'направление', pocket: 'карман', curator: 'ответственные', lead_department: 'руководитель', audit_type: 'тип',
    task_kind: 'вид задачи', other_subkind: 'подвид', load_coef: 'нагрузка в неделю', bank_loads_json: 'своя нагрузка банков' };
function _mapImpStatus(msg, kind) {
    var el = $('mapImportStatus'); if (!el) return;
    el.textContent = msg || ''; el.className = 'map-imp-status' + (kind ? ' ' + kind : '');
}
function openMapImport() {
    var m = $('mapImportModal'); if (!m) return;
    _mapImp.file = null;
    var f = $('mapImportFile'); if (f) f.value = '';
    $('mapImportFileName').textContent = 'Выберите файл .xlsx с листом «Карта проверок»';
    $('mapImportPlan').innerHTML = '';
    _mapImpGo(false, 'Сначала выберите файл .xlsx');
    _mapImpStatus('');
    m.classList.add('active');
}
function _mapImpForm() { var fd = new FormData(); fd.append('file', _mapImp.file); return fd; }
function _mapImpPlanHtml(r) {
    var s = r.summary || {};
    var h = '<div class="map-imp-sum">Строк в файле: <b>' + (s.rows || 0) + '</b> · новых проверок: <b>' + (s.create || 0)
        + '</b> · дополнить: <b>' + (s.update || 0) + '</b> · без изменений: <b>' + (s.same || 0) + '</b>'
        + (s.conflicts ? ' · расхождений: <b>' + s.conflicts + '</b>' : '') + '</div>';
    var items = r.items || [];
    if (items.length) {
        h += '<table class="map-imp-tbl"><thead><tr><th>Стр.</th><th>Проверка</th><th>Что произойдёт</th></tr></thead><tbody>';
        items.forEach(function(it) {
            var what;
            if (it.action === 'create') what = '<span class="map-imp-new">новая</span>'
                + (it.kind === 'Прочее' ? ' · Прочее' + (it.subkind ? ' (' + escapeHtml(it.subkind) + ')' : '') : '');
            else {
                var parts = [];
                if (it.fields.length) parts.push('заполнить: ' + it.fields.map(function(f) { return MAP_FIELD_LABELS[f] || f; }).join(', '));
                if (it.add_deps) parts.push('добавить участников: ' + it.add_deps);
                if (!parts.length) parts.push(it.action === 'same' ? 'без изменений' : 'обновить данные карты');
                what = '<span class="map-imp-upd">совпала (' + escapeHtml(it.match) + ')</span> '
                    + (it.kind === 'Прочее' ? 'Прочее · ' : '') + escapeHtml(parts.join('; '));
            }
            (it.conflicts || []).forEach(function(c) {
                what += '<div class="map-imp-conf">' + escapeHtml(MAP_FIELD_LABELS[c.field] || c.field) + ': в трекере «' + escapeHtml(c.tracker) + '», в файле «' + escapeHtml(c.file) + '», остаётся как в трекере</div>';
            });
            h += '<tr><td>' + it.row + '</td><td>' + escapeHtml(it.name) + '</td><td>' + what + '</td></tr>';
        });
        h += '</tbody></table>';
    }
    if ((r.new_banks || []).length) {
        h += '<div class="map-imp-banks">Будут добавлены в справочник банков: <b>' + escapeHtml(r.new_banks.join(', ')) + '</b></div>';
    }
    if ((r.warnings || []).length) {
        h += '<details class="map-imp-warn"><summary>Предупреждения: ' + r.warnings.length + '</summary><ul>'
            + r.warnings.map(function(w) { return '<li>' + escapeHtml(w) + '</li>'; }).join('') + '</ul></details>';
    }
    return h;
}
function _mapImpInspect() {
    if (!_mapImp.file || _mapImp.busy) return;
    _mapImp.busy = true; _mapImpStatus('Читаю файл…'); _mapImpGo(false, 'Файл ещё читается'); $('mapImportPlan').innerHTML = '';
    apiJson('/api/tracker/map/import/inspect', { method: 'POST', body: _mapImpForm(), label: 'Чтение карты' })
        .then(function(r) {
            _mapImp.busy = false;
            if (!r || !r.success) { var er = (r && r.error) || 'Не удалось прочитать файл'; _mapImpStatus('❌ ' + er, 'err'); _mapImpGo(false, 'Файл не прочитан: ' + er); return; }
            $('mapImportPlan').innerHTML = _mapImpPlanHtml(r);
            var n = (r.summary.create || 0) + (r.summary.update || 0);
            _mapImpGo(n, 'Загружать нечего: карта в трекере уже совпадает с файлом');
            _mapImpStatus(n ? 'Проверьте изменения и нажмите «Загрузить».' : 'Карта в трекере уже совпадает с файлом.', n ? '' : 'ok');
        })
        .catch(function(e) { _mapImp.busy = false; var er = (e && e.message) || 'Ошибка запроса'; _mapImpStatus('❌ ' + er, 'err'); _mapImpGo(false, 'Файл не прочитан: ' + er); });
}
function _mapImpApply() {
    if (_mapImp.busy) { _mapImpStatus('Подождите, идёт обработка файла…'); return; }
    if (!_mapImp.file || !_mapImp.can) {
        _mapImpStatus('⚠ ' + (_mapImp.why || 'Сначала выберите файл .xlsx'), 'warn');
        var b = $('mapImportGo'); if (b) { b.classList.remove('shake'); void b.offsetWidth; b.classList.add('shake'); }
        return;
    }
    _mapImp.busy = true; $('mapImportGo').disabled = true; _mapImpStatus('Загружаю…');
    apiJson('/api/tracker/map/import', { method: 'POST', body: _mapImpForm(), label: 'Загрузка карты' })
        .then(function(r) {
            _mapImp.busy = false;
            if (!r || !r.success) { _mapImpStatus('❌ ' + ((r && r.error) || 'Не удалось загрузить'), 'err'); $('mapImportGo').disabled = false; return; }
            _mapImpStatus('✅ Загружено: новых ' + r.created + ', дополнено ' + r.updated + '.'
                + ((r.new_banks || []).length ? ' Добавлены банки: ' + r.new_banks.join(', ') + '.' : ''), 'ok');
            $('mapImportPlan').innerHTML = '';
            _mapImpGo(false, 'Файл уже загружен. Чтобы загрузить снова, выберите файл ещё раз');
            notify('✅ Карта проверок загружена: новых ' + r.created + ', дополнено ' + r.updated, 'success');
            if (typeof window.__trkRefreshAll === 'function') window.__trkRefreshAll();
        })
        .catch(function(e) { _mapImp.busy = false; $('mapImportGo').disabled = false; _mapImpStatus('❌ ' + ((e && e.message) || 'Ошибка запроса'), 'err'); });
}
document.addEventListener('click', function(e) {
    var t = e.target; if (!t || !t.closest) return;
    if (t.closest('#mapExportBtn')) { kpExportXlsx(t.closest('#mapExportBtn')); return; }
    if (t.closest('#mapImportBtn')) { openMapImport(); return; }
    if (t.closest('#mapRespBtn')) { if (window.trkOpenRespDirectory) window.trkOpenRespDirectory(); return; }
    if (t.closest('#mapImportGo')) { _mapImpApply(); return; }
});
document.addEventListener('change', function(e) {
    if (!e.target || e.target.id !== 'mapImportFile') return;
    var f = e.target.files && e.target.files[0];
    if (!f) return;
    _mapImp.file = f;
    $('mapImportFileName').textContent = f.name;
    _mapImpInspect();
});
function _trkPocketBadge(t, opts) {
    opts = opts || {};
    if (!t) return '';
    var p = String(t.pocket || '').trim();
    var dir = t.task_type || '';
    var cls = dir === '\u043a\u043e\u0440\u043f\u043e\u0440\u0430\u0442\u0438\u0432\u043d\u0430\u044f' ? 'corp'
            : (dir === '\u0440\u043e\u0437\u043d\u0438\u0447\u043d\u0430\u044f' ? 'retail' : '');
    var icon = cls === 'corp' ? '\ud83c\udfe2' : (cls === 'retail' ? '\ud83d\udc65' : '');
    if (!p) {
        if (opts.hideEmpty) return '';
        return '<span class="task-card-pocket none" title="\u0412\u043d\u0435 \u043a\u0430\u0440\u043c\u0430\u043d\u0430">\u2014 \u0432\u043d\u0435 \u043a\u0430\u0440\u043c\u0430\u043d\u0430</span>';
    }
    var known = false;
    try {
        var list = window.__trkPocketList || (state && state.pockets) || [];
        known = list.some(function(x) { return x && x.name === p && (!dir || x.direction === dir) && x.is_active !== false; });
    } catch (e) {}
    var warn = known ? '' : ' data-pk-warn="1"';
    var ttl = '\u041a\u0430\u0440\u043c\u0430\u043d' + (dir ? ' \u00b7 ' + dir : '') + (known ? '' : ' (\u043d\u0435\u0442 \u0432 \u0441\u043f\u0440\u0430\u0432\u043e\u0447\u043d\u0438\u043a\u0435)');
    return '<span class="task-card-pocket ' + cls + '"' + warn + ' title="' + escapeHtml(ttl) + '">' + (icon ? icon + ' ' : '') + escapeHtml(p) + '</span>';
}
window._trkPocketBadge = _trkPocketBadge;
function taskRowMin(t) {
    var stMap = { planning: 'Планирование', approved: 'Утверждена', active: 'Активна', done: 'Завершена', cancelled: 'Отменена' };
    var sv = t.status || 'active';
    var slbl = (state.taskStatusLabels && state.taskStatusLabels[sv]) || stMap[sv] || sv;
    var meta = ['<span class="task-card-badge status-' + escapeHtml(sv) + '">' + escapeHtml(slbl) + '</span>'];
    var banks = _deptBadgesForTask(t);
    if (!banks && t.assignees && t.assignees.length) {
        var names = t.assignees.map(function(aid) {
            var e = (state.employees || []).find(function(x) { return x.id === aid; });
            return e ? maskName(e.name) : '?';
        });
        banks = '<span title="' + escapeHtml(names.join(', ')) + '">👥 '
            + escapeHtml(names.slice(0, 3).join(', ')) + (names.length > 3 ? ' +' + (names.length - 3) : '') + '</span>';
    }
    var _curOk = !!(t.curator && t.curator !== 'нет');
    meta.push('<span class="tsk-row-cur' + (_curOk ? '' : ' tsk-row-cur--none') + '" title="Ответственные: ' + escapeHtml(_curOk ? t.curator : 'не указаны') + '">👤 ' + escapeHtml(_curOk ? t.curator : 'не указан') + '</span>');
    if (banks) meta.push('<span class="tsk-row-banks">' + banks + '</span>');
    if (t.start_date || t.deadline) {
        meta.push('<span class="tsk-row-dates">'
            + (t.start_date ? '🚀 ' + escapeHtml(formatDateShort(t.start_date)) : '')
            + (t.start_date && t.deadline ? ' → ' : '')
            + (t.deadline ? '<span class="' + (t.overdue ? 'tsk-row-overdue' : '') + '">⏰ ' + escapeHtml(formatDateShort(t.deadline)) + '</span>' : '')
            + '</span>');
    }
    var probs = window.trkTaskProblemsBadge(t, { soft: true });
    var canDel = hasPerm('action.task.delete');
    return '<div class="dict-item tsk-row st-' + escapeHtml(sv) + (t.overdue ? ' tsk-row--overdue' : '') + (probs ? ' tsk-row--prob' : '') + '" data-id="' + escapeHtml(t.id) + '">'
        + '<div class="dict-item-body">'
        +   '<div class="tsk-row-line">'
        +     '<span class="dict-item-name tsk-row-name' + (t.overdue ? ' overdue' : '') + '" title="' + escapeHtml(t.name || '') + '">' + escapeHtml(t.name || '') + '</span>'
        +     '<span class="dict-item-meta tsk-row-meta">' + meta.join('<span class="tsk-row-sep"> · </span>') + '</span>'
        +   '</div>'
        +   probs
        + '</div>'
        + '<div class="dict-actions">'
        +   (canDel ? '<button class="dict-action-btn danger" data-act="delete" title="Удалить">🗑</button>' : '')
        + '</div></div>';
}
/* PATCH v1.0.10: K/N по задаче — сколько исполнителей уже закрыли */
var _lastDoneCacheClient = null;
var _lastDoneCacheClientSrc = null;
function _buildLastDoneMapClient() {
    var m = {};
    var logs = (state && state.log) || [];
    for (var i = 0; i < logs.length; i++) {
        var l = logs[i];
        if (!l || l.status !== 'done') continue;
        var eid = l.employee_id;
        var tid = l.task_id;
        var d = l.date || '';
        if (!eid || !tid || !d) continue;
        var k = tid + '|' + eid;
        if (!m[k] || d > m[k]) m[k] = d;
    }
    return m;
}
function _taskProgressClient(t) {
    if (!t || !t.id) return null;
    var ids = t.assignees || [];
    if (!ids.length) return null;
    var src = (state && state.log) || null;
    if (_lastDoneCacheClient === null || _lastDoneCacheClientSrc !== src) {
        _lastDoneCacheClient = _buildLastDoneMapClient();
        _lastDoneCacheClientSrc = src;
    }
    var closed = 0;
    for (var i = 0; i < ids.length; i++) {
        if (_lastDoneCacheClient[t.id + '|' + ids[i]]) closed++;
    }
    return { total: ids.length, closed: closed, pct: Math.round(100 * closed / ids.length) };
}

function taskCardRowGrid(t) {
    var canEdit = hasPerm('action.task.edit');
    var canDel = hasPerm('action.task.delete');
    var today = state.today || todayISO();

    function daysBetween(a, b) {
        try {
            var d1 = new Date(a + 'T00:00:00');
            var d2 = new Date(b + 'T00:00:00');
            return Math.round((d2 - d1) / 86400000);
        } catch (err) { return null; }
    }
    function pluralDays(n) {
        n = Math.abs(n);
        var l2 = n % 100;
        var l1 = n % 10;
        if (l2 >= 11 && l2 <= 14) return n + ' дней';
        if (l1 === 1) return n + ' день';
        if (l1 >= 2 && l1 <= 4) return n + ' дня';
        return n + ' дней';
    }
    function countdown() {
        var dl = t.deadline;
        var st = t.start_date;
        if (t.status === 'done' || t.status === 'archived') {
            if (t.completed_at) return { text: '✅ завершено ' + formatDateShort(t.completed_at), kind: 'ok' };
            return { text: '✅ завершено', kind: 'ok' };
        }
        if (dl) {
            var d = daysBetween(today, dl);
            if (d === null) return null;
            if (d < 0) return { text: '⚠ просрочено ' + pluralDays(-d), kind: 'danger' };
            if (d === 0) return { text: '🔥 сегодня', kind: 'warn' };
            if (d === 1) return { text: '⏰ завтра', kind: 'warn' };
            if (d <= 3) return { text: '⏰ ' + pluralDays(d), kind: 'warn' };
            return { text: 'осталось ' + pluralDays(d), kind: 'neutral' };
        }
        if (st) {
            var s = daysBetween(today, st);
            if (s !== null && s > 0) return { text: '🚀 старт ' + formatDateShort(st), kind: 'neutral' };
        }
        return null;
    }
    function progress() {
        if (!t.start_date || !t.deadline) return null;
        try {
            var s = new Date(t.start_date + 'T00:00:00');
            var e = new Date(t.deadline + 'T00:00:00');
            var n = new Date(today + 'T00:00:00');
            var total = (e - s) / 86400000;
            if (total <= 0) return 100;
            var elapsed = (n - s) / 86400000;
            return Math.round(Math.max(0, Math.min(100, (elapsed / total) * 100)));
        } catch (err) { return null; }
    }

    var statusKey = t.status || 'active';
    var cardCls = 'task-card st-' + statusKey;
    if (t.overdue) cardCls += ' overdue';
    // PATCH v1.0.18: розовая подсветка «очень срочных»
    if (t.is_urgent) cardCls += ' task-card--urgent';

    // PATCH v1.0.9: помечаем задачи, закрытые автоматически (🤖 + tooltip)
    var _autoClosed = !!(t.auto_closed_at);
    var _autoSuffix = _autoClosed ? ' 🤖' : '';
    var _autoTitle = _autoClosed ? (' title="Закрыто автоматически: ' + escapeHtml(t.auto_closed_at) + '"') : '';

    // PATCH v1.0.10: K/N — сколько исполнителей закрыли задачу (виден, если их больше одного)
    var _prog = _taskProgressClient(t);
    var _progSuffix = (_prog && _prog.total > 1 && _prog.closed > 0)
        ? ' · ' + _prog.closed + '/' + _prog.total
        : '';
    var _progTitle = (_prog && _prog.total > 1)
        ? (' title="Закрыли ' + _prog.closed + ' из ' + _prog.total + ' исполнителей"')
        : '';

    var _urgBadge = t.is_urgent ? '<span class="task-card-badge urgent">🚨 Срочно</span>' : '';
    var _stMap = {
        planning: 'Планирование',
        approved: 'Утверждена',
        active: 'Активна',
        done: 'Завершена',
        cancelled: 'Отменена'
    };
    var _stVal = t.status || 'active';
    var slbl = (state.taskStatusLabels && state.taskStatusLabels[_stVal]) || _stMap[_stVal] || _stVal;
    var _cls = 'task-card-badge status-' + escapeHtml(_stVal) + (_autoClosed ? ' auto-closed' : '');
    var statusBadge = '<span class="' + _cls + '"' + _autoTitle + _progTitle + '>' + escapeHtml(slbl) + _autoSuffix + _progSuffix + '</span>';
    if (t.overdue && _stVal !== 'done' && _stVal !== 'cancelled') {
        statusBadge = '<span class="task-card-badge overdue"' + _autoTitle + _progTitle + '>⚠ Просрочено</span>' + statusBadge;
    }
    if (_urgBadge) statusBadge += _urgBadge;

    var deptBadges = _deptBadgesForTask(t);
    var _pkHtml = _trkPocketBadge(t, { hideEmpty: true });
    var _curOk = !!(t.curator && t.curator !== 'нет');
    var _curTxt = _curOk ? t.curator : 'не указан';
    var curatorHtml = '<div class="task-card-curator' + (_curOk ? '' : ' task-card-curator--none') + '" title="Ответственные: ' + escapeHtml(_curTxt) + '">👤 ' + escapeHtml(_curTxt) + '</div>';

    var pct = progress();
    var progressHtml = '';
    if (pct !== null) {
        var pcls = 'ok';
        if (t.overdue) pcls = 'danger';
        else if (pct >= 70) pcls = 'warn';
        progressHtml = '<div class="task-card-progress" title="Пройдено ' + pct + '% срока">'
            + '<div class="task-card-progress-fill ' + pcls + '" style="width:' + pct + '%"></div>'
            + '</div>';
    }

    var datesHtml = '';
    if (t.start_date || t.deadline) {
        datesHtml = '<div class="task-card-dates">';
        if (t.start_date) datesHtml += '<span class="date-chip">🚀 ' + escapeHtml(formatDateShort(t.start_date)) + '</span>';
        if (t.start_date && t.deadline) datesHtml += '<span class="date-chip-arrow">→</span>';
        if (t.deadline) datesHtml += '<span class="date-chip' + (t.overdue ? ' overdue' : '') + '">⏰ ' + escapeHtml(formatDateShort(t.deadline)) + '</span>';
        datesHtml += '</div>';
    }

    var cd = countdown();
    var cdHtml = cd ? '<span class="task-card-countdown ' + cd.kind + '">' + escapeHtml(cd.text) + '</span>' : '';

    var tagsHtml = '';

    var assigneesHtml = '';
    if (!(t.department_ids || []).length && t.assignees && t.assignees.length) {
        var allNames = t.assignees.map(function(aid) {
            var e = state.employees.find(function(x) { return x.id === aid; });
            return e ? e.name : '?';
        });
        assigneesHtml = '<div class="task-card-assignees" title="' + escapeHtml(allNames.join(', ')) + '">';
        t.assignees.slice(0, 4).forEach(function(aid) {
            var e = state.employees.find(function(x) { return x.id === aid; });
            if (!e) return;
            var color = e.color || (window.uiC||String)('#888','#a0a0a0');
            assigneesHtml += '<span class="assignee-dot" '
                + 'style="background:' + escapeHtml(color) + ';" '
                + 'title="' + escapeHtml(maskName(e.name)) + '">'
                + escapeHtml(initials(e.name)) + '</span>';
        });
        if (t.assignees.length > 4) {
            assigneesHtml += '<span class="assignee-dot more">+' + (t.assignees.length - 4) + '</span>';
        }
        assigneesHtml += '</div>';
    }

    var actionsHtml = '<div class="task-card-actions">'
        + (canDel ? '<button class="dict-action-btn danger" data-act="delete" title="Удалить">🗑</button>' : '')
        + '</div>';

    return '<div class="' + cardCls + '" data-id="' + escapeHtml(t.id) + '">'
        + '<div class="task-card-accent"></div>'
        + '<div class="task-card-head">'
        +   '<div class="task-card-icon-wrap">' + window.trkQuarterBadge(t.icon, 'task-card-icon') + '</div>'
        +   '<div class="task-card-titles' + (_pkHtml ? ' task-card-titles--pocket' : '') + '">'
        +     _pkHtml
        +     '<div class="task-card-title' + (t.overdue ? ' overdue' : '') + '">' + escapeHtml(t.name) + '</div>'
        +     (deptBadges ? '<div class="task-card-sub">' + deptBadges + '</div>' : '')
        +     curatorHtml
        +   '</div>'
        +   '<div class="task-card-topright">'
        +     (statusBadge || '')
        +   '</div>'
        + '</div>'
        + window.trkTaskProblemsBadge(t, { max: 2 })
        + progressHtml
        + '<div class="task-card-mid">'
        +   (datesHtml || '<div class="task-card-dates"></div>')
        +   (cdHtml || '')
        + '</div>'
        + '<div class="task-card-foot">'
        +   (tagsHtml || '<div class="task-card-tags"></div>')
        +   (assigneesHtml || '')
        +   actionsHtml
        + '</div>'
        + '</div>';
}

function bindTaskCardActions(container, sel) {
    container.querySelectorAll(sel || '.dict-item').forEach(function(item) {
        var id = item.getAttribute('data-id');
        if (!id) return;
        var editBtn = item.querySelector('[data-act="edit"]');
        var delBtn = item.querySelector('[data-act="delete"]');
        if (editBtn) editBtn.addEventListener('click', function(e) {
            e.stopPropagation();
            var t = state.tasks.find(function(x) { return x.id === id; });
            if (t) trkOpenTaskSmart(t);
        });
        if (delBtn) delBtn.addEventListener('click', function(e) {
            e.stopPropagation();
            deleteTask(id);
        });
        var canEdit = true; /* просмотр — всем, правка внутри карточки только админу */
        var noAssignees = !((state.tasks.find(function(x) { return x.id === id; }) || {}).assignees || []).length;
        if (noAssignees) item.classList.add('task-card--no-assignees');
        if (canEdit) {
            item.classList.add('task-card-clickable');
            item.addEventListener('click', function(e) {
                if (e.target.closest('.dict-action-btn')) return;
                if (e.target.closest('a')) return;
                var t = state.tasks.find(function(x) { return x.id === id; });
                if (t) trkOpenTaskSmart(t);
            });
        }
    });
}
function _taskMatchesDept(t, deptId) {
    if (!deptId) return true;
    var ids = t.department_ids || [];
    if (ids.indexOf(deptId) !== -1) return true;
    if (!ids.length) {
        var deps = (t.assignees || []).map(function(aid) {
            var e = state.employees.find(function(x) { return x.id === aid; });
            return e ? e.department_id : '';
        });
        return deps.indexOf(deptId) !== -1;
    }
    return false;
}
function _teamEmpIds(teamId) {
    if (!teamId) return null;
    var tm = (state.teams || []).find(function(x) { return x.id === teamId; });
    if (!tm) return new Set();
    var s = new Set();
    if (tm.manager_id) s.add(tm.manager_id);
    (tm.member_ids || []).forEach(function(m) { if (m) s.add(m); });
    return s;
}
function _taskMatchesTeam(t, teamId) {
    if (!teamId) return true;
    var ids = _teamEmpIds(teamId);
    if (!ids) return true;
    return (t.assignees || []).some(function(a) { return ids.has(a); });
}
function renderTasks() {
    var list = $('tasksList'), cnt = $('tasksCount');
    var archList = $('tasksArchivedList'), archCnt = $('tasksArchivedCount');
    if (!list) {
        // PATCH 1.0.10: задач в справочниках больше нет — плитку всё равно перерисуем
        try { renderTasksFull(); if (typeof renderCompletedFull === 'function') renderCompletedFull(); } catch (e) { console.error('[renderTasks]', e); }
        return;
    }
    var active = [], archived = [];
    state.tasks.forEach(function(t) {
        if (t.status === 'archived' || t.status === 'done') archived.push(t);
        else active.push(t);
    });
    if (cnt) cnt.textContent = active.length;
    if (archCnt) archCnt.textContent = archived.length;

    function fill(el, arr, emptyMsg) {
        if (!el) return;
        if (!arr.length) { el.innerHTML = '<div class="dict-empty">' + emptyMsg + '</div>'; return; }
        var html = '';
        arr.forEach(function(t) { html += taskCardRow(t); });
        el.innerHTML = html;
        bindTaskCardActions(el, '.dict-item');
    }
    fill(list, active, 'Пока нет активных задач');
    fill(archList, archived, 'Пока нет архива');
    renderTasksFull();
}
function _highlightInCard(card, query) {
    if (!card) return;
    var nameEl = card.querySelector('.task-card-title');
    if (!nameEl) return;
    if (!card._origTitleHtml) card._origTitleHtml = nameEl.innerHTML;
    if (!query) {
        if (nameEl.innerHTML !== card._origTitleHtml) nameEl.innerHTML = card._origTitleHtml;
        return;
    }
    var txt = nameEl.textContent || '';
    var rx = new RegExp('(' + query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + ')', 'ig');
    var out = txt.replace(/[&<>"']/g, function(c) {
        return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
    }).replace(rx, '<mark>$1</mark>');
    if (nameEl.innerHTML !== out) nameEl.innerHTML = out;
}

function _tskDirMark() {
    var seg = document.getElementById('tskDirSeg'); if (!seg) return;
    Array.prototype.forEach.call(seg.querySelectorAll('button[data-v]'), function(b) {
        var on = b.getAttribute('data-v') === (state.tskDir || '');
        b.classList.toggle('active', on); b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
}
function renderTasksFull() {
    if(kp.ldSession && document.querySelector('.kp-ld-editing input:not([disabled])')) return;
    var list = $('tasksFullList'); if (!list) return;
    // PATCH v1.0.12: восстанавливаем колонки из localStorage до рендера
    try {
        var _savedCols = parseInt(localStorage.getItem('tracker_tsk_cols'), 10);
        if (_savedCols >= 1 && _savedCols <= 5) state.tskGridCols = _savedCols;
    } catch (e) {}
    /* Фильтры панели (банк, куратор, карман, тип, направление, поиск, статус) убраны:
       фильтрация и сортировка — из шапки столбцов таблицы (kpApply). */
    var sort = 'deadline_asc';
    var tasks = state.tasks.filter(function(t){return !kpTaskClosed(t) && kpPlanVisible(t);});
    var sq=String(kp.search||'').trim().toLowerCase();
    if(sq) tasks=tasks.filter(function(t){return [t.name,t.pocket,t.map_status,t.status].join(' ').toLowerCase().indexOf(sq)>=0;});
    // Фильтр по направлениям
    if (kp.direction && kp.direction !== 'all') {
        tasks = tasks.filter(function(t) {
            if (kp.direction === 'corp') return trkDirsOf(t.task_type).indexOf('корпоративная') > -1;
            if (kp.direction === 'retail_pvr') return trkDirsOf(t.task_type).indexOf('розничная') > -1;
            if (kp.direction === 'retail_no_pvr') {
                if (trkDirsOf(t.task_type).indexOf('розничная') < 0) return false;
                // Проверить: карман не ПВР
                return !kpIsPvrPocket(t.pocket);
            }
            return true;
        });
    }
    sort=kp.toolbarSort||sort;

    function statusRank(t) {
        if (t.status === 'cancelled') return 5;
        if (t.status === 'done') return 4;
        if (t.status === 'planning') return 3;
        if (t.status === 'approved') return 2;
        return 1;
    }
    tasks.sort(function(a, b) {
        switch (sort) {
            case 'deadline_asc':  return (kpMapEnd(a) || '9999').localeCompare(kpMapEnd(b) || '9999');
            case 'deadline_desc': return (kpMapEnd(b) || '').localeCompare(kpMapEnd(a) || '');
            case 'created_desc':  return (b.created_at || '').localeCompare(a.created_at || '');
            case 'created_asc':   return (a.created_at || '').localeCompare(b.created_at || '');
            case 'name_asc':      return (a.name || '').toLowerCase().localeCompare((b.name || '').toLowerCase());
            case 'name_desc':     return (b.name || '').toLowerCase().localeCompare((a.name || '').toLowerCase());
            case 'status':        return statusRank(a) - statusRank(b);
            case 'audit_type_asc':
            case 'audit_type_desc': {
                /* пустой тип — всегда в конце; внутри одного типа — по дедлайну */
                var ta = String(a.audit_type || ''), tb = String(b.audit_type || '');
                if (!ta !== !tb) return ta ? -1 : 1;
                var c = ta.localeCompare(tb, 'ru');
                if (c) return sort === 'audit_type_desc' ? -c : c;
                return (a.deadline || '9999').localeCompare(b.deadline || '9999');
            }
            case 'overdue_first':
                if (a.overdue && !b.overdue) return -1;
                if (!a.overdue && b.overdue) return 1;
                return (a.deadline || '').localeCompare(b.deadline || '');
            case 'direction_asc':
            case 'direction_desc': {
                var da = trkDirShort(a.task_type) || 'я', db = trkDirShort(b.task_type) || 'я';
                var c = da.localeCompare(db, 'ru');
                return sort === 'direction_desc' ? -c : c;
            }
            case 'pocket_asc':
            case 'pocket_desc': {
                var pa = String(a.pocket || ''), pb = String(b.pocket || '');
                if (!pa && pb) return 1;
                if (pa && !pb) return -1;
                var c = pa.localeCompare(pb, 'ru');
                return sort === 'pocket_desc' ? -c : c;
            }
        }
        return 0;
    });

    tasks = kpApply(tasks);
    var _isList = (state.tskView || 'list') === 'list';
    kpRenderTools(_isList);
    if (!tasks.length && !_isList) { list.innerHTML = '<div class="dict-empty trk-empty">Нет проверок по фильтру · <a href="#" class="trk-empty-reset">сбросить фильтры</a></div>'; return; }
    var html = '';
    tasks.forEach(function(t) { html += taskCardRowGrid(t); });
    // PATCH 1.0.9: три режима — плитка / компактно / список
    var _view = state.tskView || 'list';
    var _cols = parseInt(state.tskGridCols, 10) || 3;
    if (_cols < 1) _cols = 1;
    if (_cols > 5) _cols = 5;

    if (_view === 'list') {
        // Список: dict-item как на Справочниках, но в N колонках
        var _listHtml = trkMapTableHtml(tasks);
        var _sT = list.scrollTop, _sL = list.scrollLeft, _wasTable = !!list.querySelector('.kp-table');
        list.className = 'dict-list tasks-list-view kp-wrap' + (kp.compact ? ' kp-compact' : '');
        list.style.setProperty('--kp-z', String(kpZoomScale(kp.zoom)));
        kpBindList(list);
        list.removeAttribute('data-cols');
        list.removeAttribute('data-auto-cols');
        list.style.removeProperty('grid-template-columns');
        list.removeAttribute('data-compact');
        list.removeAttribute('data-view');
        list.style.maxHeight = 'none';
        list.style.display = 'block';
        list.innerHTML = _listHtml;
        kpFitComment(list);
        kpWatchFit(list);
        if (_wasTable) { list.scrollTop = _sT; list.scrollLeft = _sL; }
        kpStickHead();
        bindTaskCardActions(list, '.dict-item');
        try {
            var _sInpL = $('tskSearchInput');
            if (_sInpL && (_sInpL.value || '').trim()) {
                var _qL = _sInpL.value.trim();
                list.querySelectorAll('.dict-item').forEach(function(card) {
                    var nameEl = card.querySelector('.dict-item-name');
                    if (!nameEl) return;
                    if (!card._origTitleHtml) card._origTitleHtml = nameEl.innerHTML;
                    var txt = nameEl.textContent || '';
                    var rx = new RegExp('(' + _qL.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + ')', 'ig');
                    var out = txt.replace(/[&<>"']/g, function(c) {
                        return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
                    }).replace(rx, '<mark>$1</mark>');
                    if (nameEl.innerHTML !== out) nameEl.innerHTML = out;
                });
            }
        } catch (e) { console.error('[list-highlight]', e); }
        return;
    }

    list.className = 'tasks-grid tsk-auto-cols';
    list.removeAttribute('data-cols');
    list.style.maxHeight = 'none';
    list.style.display = 'grid';
    // PATCH v1.0.12: компактный режим (data-compact=1)
    list.setAttribute('data-compact', '1');
    list.innerHTML = html;
    window.trkApplyAutoCols(list);
    bindTaskCardActions(list, '.task-card');
    // PATCH v1.0.12: если поиск активен — сразу подсветить совпадения
    try {
        var _sInp = $('tskSearchInput');
        if (_sInp && (_sInp.value || '').trim()) {
            var _q = _sInp.value.trim();
            list.querySelectorAll('.task-card').forEach(function(card) {
                _highlightInCard(card, _q);
            });
        }
    } catch (e) { console.error('[highlight]', e); }
}

function renderCompletedFull() {
    /* Вкладка в разработке: только список завершённых проверок и дата завершения */
    var list = $('completedFullList'); if (!list) return;
    var tasks = (state.tasks || []).filter(function(t) { return kpTaskClosed(t); });
    tasks.sort(function(a, b) {
        var da = a.completed_at || '', db = b.completed_at || '';
        if (da !== db) return da < db ? 1 : -1;
        return String(a.name || '').localeCompare(String(b.name || ''), 'ru');
    });
    if (!tasks.length) { list.innerHTML = '<div class="dict-empty">Завершённых проверок нет</div>'; return; }
    /* Баллы по банкам — ДЕМО: псевдослучайное 1–5, стабильное для пары (проверка, банк). Логики нет. */
    function demoScore(tid, bid) {
        var s = String(tid) + '|' + String(bid), h = 2166136261;
        for (var i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
        return 1 + ((h >>> 0) % 5);
    }
    var deps = state.departments || [];
    var depName = function(id) { var x = deps.find(function(d) { return d.id === id; }); return x ? x.name : id; };
    var used = {};
    tasks.forEach(function(t) { (t.department_ids || []).forEach(function(b) { if (b) used[b] = true; }); });
    var banks = Object.keys(used).sort(function(a, b) { return String(depName(a)).localeCompare(String(depName(b)), 'ru'); });
    var html = '<table class="cmp-table"><thead><tr><th class="cmp-th-name">Проверка</th><th class="cmp-th-date">Завершена</th>';
    banks.forEach(function(b) { html += '<th class="cmp-th-bank" title="' + escapeHtml(depName(b)) + '">' + escapeHtml(depName(b)) + '</th>'; });
    html += '</tr></thead><tbody>';
    tasks.forEach(function(t) {
        var d = t.completed_at ? String(t.completed_at).slice(0, 10).split('-').reverse().join('.') : '—';
        var tb = t.department_ids || [];
        html += '<tr data-id="' + escapeHtml(t.id) + '"><td class="cmp-td-name" title="' + escapeHtml(t.name || '') + '">' + escapeHtml(t.name || '') + '</td>'
            + '<td class="cmp-td-date">' + escapeHtml(d) + '</td>';
        banks.forEach(function(b) {
            if (tb.indexOf(b) < 0) { html += '<td class="cmp-td-sc cmp-sc-none">·</td>'; return; }
            var sc = demoScore(t.id, b), lead = (t.lead_department === b);
            html += '<td class="cmp-td-sc"><span class="cmp-sc cmp-sc-' + sc + '" title="Демо-балл' + (lead ? ' · банк-руководитель' : '') + '">' + sc + (lead ? '<sup>👑</sup>' : '') + '</span></td>';
        });
        html += '</tr>';
    });
    html += '</tbody></table><div class="cmp-demo-hint">Баллы 1–5 — демонстрационные (случайные), для наглядности. Логика выставления баллов появится позже.</div>';
    list.innerHTML = html;
}
window.renderCompletedFull = renderCompletedFull;

/* ============================================================
   ЭМОДЗИ / ПАЛИТРА
   ============================================================ */
function renderEmojiGrid() {
    var grid = $('emojiGrid'); if (!grid) return;
    var list = state.emoji.length ? state.emoji :
        ['🚀','📋','💼','📊','🎯','💡','📁','📌','🔖','📅','👥','💻'];
    grid.innerHTML = list.map(function(e) {
        return '<button type="button" class="emoji-btn" data-emoji="' + escapeHtml(e) + '">' + e + '</button>';
    }).join('');
    grid.querySelectorAll('.emoji-btn').forEach(function(btn) {
        btn.addEventListener('click', function() {
            var em = this.getAttribute('data-emoji') || '🚀';
            var ti = $('task_icon'); if (ti) ti.value = em;
            var prev = $('taskIconPreview'); if (prev) prev.textContent = em;
            var m = $('emojiModal'); if (m) m.classList.remove('active');
        });
    });
}
function renderPalette() {
    var wrap = $('empPalette'); if (!wrap) return;
    var colors = state.palette.length ? state.palette :
        ['#00897b','#ef6c00','#c62828','#0277bd','#2e7d32','#6d4c41'];
    wrap.innerHTML = colors.map(function(c) {
        return '<span class="palette-dot" style="background:' + c + ';" data-color="' + c + '" title="' + c + '"></span>';
    }).join('');
    wrap.querySelectorAll('.palette-dot').forEach(function(dot) {
        dot.addEventListener('click', function() {
            var c = this.getAttribute('data-color');
            var inp = $('emp_color'); if (inp) inp.value = c;
            wrap.querySelectorAll('.palette-dot').forEach(function(d) { d.classList.remove('active'); });
            this.classList.add('active');
        });
    });
}

/* ============================================================
   ФИЛЬТРЫ
   ============================================================ */
function fillDepartmentFilters() {
    // PATCH v1.0.12: сортировка по имени
    var deps = (state.departments || []).slice().sort(function(a, b) {
        return String(a.name || '').toLowerCase().localeCompare(String(b.name || '').toLowerCase(), 'ru');
    });
    ['calDeptFilter','hmDeptFilter','sumDeptFilter','stDeptFilter','tskDeptFilter'].forEach(function(elId) {
        var sel = $(elId); if (!sel) return;
        var cur = sel.value;
        var defLbl = (elId === 'tskDeptFilter' || elId === 'cmpDeptFilter') ? 'Банки' : 'Отделы';
        sel.innerHTML = '<option value="">' + defLbl + '</option>'
            + deps.map(function(d) {
                return '<option value="' + escapeHtml(d.id) + '">' + escapeHtml(d.name) + '</option>';
            }).join('');
        sel.value = cur;
    });
    var cal = $('calDeptFilter');
    if (cal && state.currentDepartment) cal.value = state.currentDepartment;
    if (typeof renderHmDeptPills === 'function') renderHmDeptPills();
}
function fillTeamFilters() {
    // PATCH v1.0.12: сортировка команд по имени
    var teams = (state.teams || []).slice().sort(function(a, b) {
        return String(a.name || '').toLowerCase().localeCompare(String(b.name || '').toLowerCase(), 'ru');
    });
    ['calTeamFilter','hmTeamFilter','sumTeamFilter','stTeamFilter','tskTeamFilter'].forEach(function(elId) {
        var sel = $(elId); if (!sel) return;
        var cur = sel.value;
        sel.innerHTML = '<option value="">Команды</option>'
            + teams.map(function(t) {
                return '<option value="' + escapeHtml(t.id) + '">' + escapeHtml(t.name) + '</option>';
            }).join('');
        sel.value = cur;
    });
    var cal = $('calTeamFilter');
    if (cal && state.currentTeam) cal.value = state.currentTeam;
}
(function(){
    try {
        var _saved = JSON.parse(localStorage.getItem('trk_hm_depts') || 'null');
        if (Array.isArray(_saved)) window.__trkHmDepts = _saved.filter(function(x) { return !!x; });
        else window.__trkHmDepts = window.__trkHmDepts || [];
    } catch (e) { window.__trkHmDepts = window.__trkHmDepts || []; }
})();
function _saveHmDepts() {
    try { localStorage.setItem('trk_hm_depts', JSON.stringify(window.__trkHmDepts || [])); } catch (e) {}
}
function renderHmDeptPills() {
    var wrap = $('hmDeptPills');
    if (!wrap) return;
    var deps = (state.departments || []).slice().sort(function(a, b) {
        return String(a.name || '').toLowerCase().localeCompare(String(b.name || '').toLowerCase(), 'ru');
    });
    var validIds = {};
    deps.forEach(function(d) { validIds[d.id] = true; });
    var cur = (window.__trkHmDepts || []).filter(function(x) { return validIds[x]; });
    window.__trkHmDepts = cur;
    if (!deps.length) { wrap.innerHTML = '<span style="color:var(--trk-meta);font-size:0.72rem;">Нет отделов</span>'; return; }
    var html = '';
    deps.forEach(function(d) {
        var act = cur.indexOf(d.id) !== -1 ? ' active' : '';
        html += '<button type="button" class="tag-chip' + act + '" data-dept-id="' + escapeHtml(d.id) + '" title="' + escapeHtml(d.name) + '">' + escapeHtml(d.name) + '</button>';
    });
    if (cur.length) html += '<button type="button" class="tag-clear" title="Очистить">✕</button>';
    wrap.innerHTML = html;
    wrap.querySelectorAll('.tag-chip').forEach(function(b) {
        b.addEventListener('click', function(e) {
            e.stopPropagation();
            var id = this.getAttribute('data-dept-id');
            var arr = window.__trkHmDepts = window.__trkHmDepts || [];
            var i = arr.indexOf(id);
            if (i === -1) arr.push(id); else arr.splice(i, 1);
            _saveHmDepts();
            renderHmDeptPills();
            loadHeatmap();
        });
    });
    var clr = wrap.querySelector('.tag-clear');
    if (clr) clr.addEventListener('click', function(e) {
        e.stopPropagation();
        window.__trkHmDepts = [];
        _saveHmDepts();
        renderHmDeptPills();
        loadHeatmap();
    });
}

function fillEmployeeFilter() {
    var sel = $('calEmployeeFilter'); if (!sel) return;
    var cur = sel.value;
    var deptId = state.currentDepartment || '';
    var teamId = state.currentTeam || '';
    var teamIds = _teamEmpIds(teamId);
    var emps = state.employees;
    if (deptId) emps = emps.filter(function(e) { return e.department_id === deptId; });
    if (teamIds) emps = emps.filter(function(e) { return teamIds.has(e.id); });
    sel.innerHTML = '<option value="">Сотрудники</option>'
        + emps.map(function(e) {
            var name = maskName(e.name) + (e.fired ? ' 🚪' : '');
            return '<option value="' + escapeHtml(e.id) + '">' + escapeHtml(name) + '</option>';
        }).join('');
    sel.value = cur || state.currentEmployee || '';
}
function fillEmployeeSelect() {
    var sel = $('log_employee'); if (!sel) return;
    // PATCH v1.0.12: сортировка по ФИО
    var emps = (state.employees || []).slice().sort(function(a, b) {
        return String(a.name || '').toLowerCase().localeCompare(String(b.name || '').toLowerCase(), 'ru');
    });
    sel.innerHTML = emps.map(function(e) {
        var name = maskName(e.name) + (e.fired ? ' 🚪' : '');
        return '<option value="' + escapeHtml(e.id) + '">' + escapeHtml(name) + '</option>';
    }).join('');
}
function fillTaskSelect() {
    var dl = $('log_task_list');
    if (!dl) return;
    var active = state.tasks.filter(function(t) { return t.status !== 'archived'; });
    dl.innerHTML = active.map(function(t) {
        var mark = t.overdue ? ' ⚠' : '';
        var suffix = (t.status === 'done' || t.status === 'archived') ? ' (архив)' : '';
        var label = (t.name || '') + suffix + mark;
        return '<option value="' + escapeHtml(label) + '" data-id="' + escapeHtml(t.id) + '"></option>';
    }).join('');
}
function fillSummaryFilters() {
    var selEmp = $('sumEmployeeFilter');
    if (selEmp) {
        var c1 = selEmp.value;
        selEmp.innerHTML = '<option value="">Сотрудники</option>'
            + state.employees.map(function(e) {
                var name = maskName(e.name) + (e.fired ? ' 🚪' : '');
                return '<option value="' + escapeHtml(e.id) + '">' + escapeHtml(name) + '</option>';
            }).join('');
        selEmp.value = c1;
    }
    var selTask = $('sumTaskFilter');
    if (selTask) {
        var c2 = selTask.value;
        selTask.innerHTML = '<option value="">Задачи</option>'
            + state.tasks.map(function(t) {
                var tagsTxt = (t.tags && t.tags.length) ? (' · ' + t.tags.map(function(x){return '#'+x;}).join(' ')) : '';
                return '<option value="' + escapeHtml(t.id) + '">'
                    + escapeHtml((t.icon || '📋') + ' ' + t.name + tagsTxt) + '</option>';
            }).join('');
        selTask.value = c2;
    }
    var stDept = $('stDeptFilter');
    if (stDept) {
        var sd = stDept.value;
        stDept.innerHTML = '<option value="">Отделы</option>'
            + (state.departments || []).map(function(d) {
                return '<option value="' + escapeHtml(d.id) + '">' + escapeHtml(d.name) + '</option>';
            }).join('');
        stDept.value = sd;
    }
    var stEmp = $('stEmployeeFilter');
    if (stEmp) {
        var se = stEmp.value;
        stEmp.innerHTML = '<option value="">Сотрудники</option>'
            + state.employees.map(function(e) {
                var name = maskName(e.name) + (e.fired ? ' 🚪' : '');
                return '<option value="' + escapeHtml(e.id) + '">' + escapeHtml(name) + '</option>';
            }).join('');
        stEmp.value = se;
    }
    var tskEmp = $('tskEmployeeFilter');
    if (tskEmp) {
        var te = tskEmp.value;
        tskEmp.innerHTML = '<option value="">Сотрудники</option>'
            + state.employees.map(function(e) {
                var name = maskName(e.name) + (e.fired ? ' 🚪' : '');
                return '<option value="' + escapeHtml(e.id) + '">' + escapeHtml(name) + '</option>';
            }).join('');
        tskEmp.value = te;
    }
}
function fillTagFilters() {
    var tagsSet = {};
    state.tasks.forEach(function(t) {
        (t.tags || []).forEach(function(x) { tagsSet[x] = true; });
    });
    (state.allTags || []).forEach(function(x) { tagsSet[x] = true; });
    var tags = Object.keys(tagsSet).sort();
    window.__trkAllTags = {};
    tags.forEach(function(t) { window.__trkAllTags[t] = true; });
    if (window.__trkInitTagFilterUI) window.__trkInitTagFilterUI();
    if (window.__trkRenderTagPills) window.__trkRenderTagPills();
}
/* ============================================================
   КАЛЕНДАРЬ
   ============================================================ */
function loadCalendar() {
    var ym = state.currentYM || todayYM();
    state.currentYM = ym;
    var emp = state.currentEmployee || '';
    var dept = state.currentDepartment || '';
    var team = state.currentTeam || '';
    var url = '/api/tracker/calendar?ym=' + encodeURIComponent(ym)
        + '&employee=' + encodeURIComponent(emp)
        + '&department=' + encodeURIComponent(dept)
        + '&team=' + encodeURIComponent(team);
    return apiJson(url)
        .then(function(d) { 
            state.calendar = d; 
            renderCalendar(); 
            // PATCH v3: применяем штриховку будущих дней после перерисовки
            if (window.__trkDecorateFuture && window.__trkDecorateFuture.calendar) {
                setTimeout(window.__trkDecorateFuture.calendar, 50);
            }
        })
        .catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + (err.message || 'Ошибка'), 'error'); });
}
// «Планирование → 📥 Экспорт»: один файл xlsx (Проверки, Карманы × план, По месяцам), без фильтров экрана.
function exportPlannedToExcel(btn) {
    if (btn && btn.disabled) return;
    if (btn) btn.disabled = true;
    notify('📥 Готовим Excel по запланированным проверкам...', 'info');
    fetch('/api/tracker/export/planned', { credentials: 'same-origin' }).then(function(r) {
        var ct = r.headers.get('Content-Type') || '';
        if (!r.ok || ct.indexOf('spreadsheetml') < 0) {
            return r.text().then(function(txt) {
                var msg = 'HTTP ' + r.status;
                try { var j = JSON.parse(txt); if (j && j.error) msg = j.error; } catch (_) {}
                throw new Error(msg);
            });
        }
        var cd = r.headers.get('Content-Disposition') || '', m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(cd);
        var name = m ? decodeURIComponent(m[1]) : 'planned_audits.xlsx';
        return r.blob().then(function(bl) {
            var url = URL.createObjectURL(bl), a = document.createElement('a');
            a.href = url; a.download = name; document.body.appendChild(a); a.click();
            setTimeout(function() { URL.revokeObjectURL(url); a.remove(); }, 1500);
            notify('✅ Файл ' + name + ' скачан', 'success');
        });
    }).catch(function(e) {
        notify('Не удалось выгрузить Excel: ' + (e && e.message ? e.message : e), 'error');
    }).then(function() { if (btn) btn.disabled = false; });
}
window.exportPlannedToExcel = exportPlannedToExcel;
(function(){
    function bindExportPlanned() {
        document.addEventListener('click', function(e) {
            var t = e.target && e.target.closest ? e.target.closest('#exportPlannedBtn') : null;
            if (t) { e.preventDefault(); exportPlannedToExcel(t); }
        });
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bindExportPlanned);
    else bindExportPlanned();
})();

function renderCalendar() {
    var cal = state.calendar; if (!cal) return;
    var titleEl = $('calMonthTitle');
    if (titleEl) titleEl.textContent = MONTHS_RU[cal.month - 1] + ' ' + cal.year;
    var grid = $('calGrid'); if (!grid) return;
    grid.setAttribute('data-expand', state.calExpandOnHover ? 'on' : 'off');
    grid.querySelectorAll('.cal-cell').forEach(function(c) { c.remove(); });
    var today = todayISO();
    cal.days.forEach(function(day) {
        var cell = document.createElement('div');
        cell.className = 'cal-cell';
        if (!day.in_month) cell.classList.add('out-month');
        if (day.date === today) cell.classList.add('today');
        if (day.is_weekend && !day.is_holiday) cell.classList.add('weekend');
        if (day.is_holiday) cell.classList.add('holiday');
        if (day.total_hours > 0) cell.classList.add(hoursClass(day.total_hours));
        if (day.missing && day.missing.length) cell.classList.add('missing');
        if (day.overdue_tasks && day.overdue_tasks.length) cell.classList.add('has-overdue');
        cell.setAttribute('data-date', day.date);
        if (day.is_holiday) cell.setAttribute('title', '🎉 ' + (day.holiday_name || 'Праздник'));
        var entriesHtml = '';
        var allEntries = day.entries;
        if (state.calViewMode === 'tasks') {
            allEntries.forEach(function(en) {
                entriesHtml += '<div class="cal-entry" title="' + escapeHtml(en.task_name + (en.comment ? ' — ' + en.comment : '')) + '">'
                    + '<span>' + escapeHtml(en.task_icon) + '</span>'
                    + '<span style="overflow:hidden;text-overflow:ellipsis;">' + escapeHtml(en.task_name) + '</span>'
                    + '<span class="entry-hours">' + formatHours(en.hours) + '</span></div>';
            });
        } else {
            var tot = {}, colors = {}, names = {};
            allEntries.forEach(function(en) {
                tot[en.employee_id] = (tot[en.employee_id] || 0) + en.hours;
                colors[en.employee_id] = en.employee_color;
                names[en.employee_id] = en.employee_name;
            });
            var ids = Object.keys(tot).sort(function(a, b) { return tot[b] - tot[a]; });
            ids.forEach(function(eid) {
                entriesHtml += '<div class="cal-entry" title="' + escapeHtml(maskName(names[eid] || '?') + ' — ' + formatHours(tot[eid])) + '">'
                    + '<span class="cal-dot" style="background:' + escapeHtml(colors[eid]) + ';"></span>'
                    + '<span style="overflow:hidden;text-overflow:ellipsis;">' + escName(names[eid] || '?') + '</span>'
                    + '<span class="entry-hours">' + formatHours(tot[eid]) + '</span></div>';
            });
        }
        var more = '';
        if (allEntries.length > 3) {
            more = '<div class="cal-more">+' + (allEntries.length - 3) + ' ещё</div>';
        }
        // PATCH v1.0.11: счётчик отметившихся сотрудников в углу ячейки
        var _empSet = {};
        allEntries.forEach(function(en) { if (en.employee_id) _empSet[en.employee_id] = true; });
        var _empCount = Object.keys(_empSet).length;
        var _empBadge = '';
        if (state.calViewMode === 'tasks' && _empCount > 1) {
            _empBadge = '<span class="cal-badge-emps" title="Отметились: ' + _empCount + ' сотр.">👥 ' + _empCount + '</span>';
        }
        var warn = '';
        if (day.missing && day.missing.length) {
            warn = '<span class="cal-badge-warn" title="Не заполнено: '
                + day.missing.map(function(m) { return escapeHtml(maskName(m.name)); }).join(', ')
                + '">!' + day.missing.length + '</span>';
        }
        var vacBadge = '';
        if (day.vacation && day.vacation.length) {
            vacBadge = '<span class="cal-badge-vac" title="Отсутствуют: '
                + day.vacation.map(function(vid) {
                    var e = state.employees.find(function(x) { return x.id === vid; });
                    return escapeHtml(maskName(e ? e.name : '?'));
                }).join(', ') + '">🌞</span>';
        }
        var remBadge = '';
        if (day.remote && day.remote.length) {
            remBadge = '<span class="cal-badge-remote" title="На удаленке: '
                + day.remote.map(function(vid) {
                    var e = state.employees.find(function(x) { return x.id === vid; });
                    return escapeHtml(maskName(e ? e.name : '?'));
                }).join(', ') + '">🏠</span>';
        }
        cell.innerHTML = warn + vacBadge + remBadge + _empBadge
            + '<div class="cal-day-head"><span class="cal-day-num">' + parseInt(day.date.split('-')[2], 10) + '</span>'
            + (day.total_hours > 0 ? '<span class="cal-day-hours">' + formatHours(day.total_hours) + '</span>' : '')
            + '</div><div class="cal-day-entries">' + entriesHtml + more + '</div>';
        cell.addEventListener('click', function() { openDayModal(day.date); });
        grid.appendChild(cell);
    });
}
function shiftMonth(delta) {
    if (!state.currentYM) state.currentYM = todayYM();
    var p = state.currentYM.split('-'); var y = parseInt(p[0], 10), m = parseInt(p[1], 10);
    m += delta;
    while (m < 1) { m += 12; y -= 1; }
    while (m > 12) { m -= 12; y += 1; }
    state.currentYM = y + '-' + String(m).padStart(2, '0');
    loadCalendar();
}
on('calPrevBtn', 'click', function() { shiftMonth(-1); });
on('calNextBtn', 'click', function() { shiftMonth(1); });
on('calTodayBtn', 'click', function() { state.currentYM = todayYM(); loadCalendar(); });
on('calEmployeeFilter', 'change', function() {
    state.currentEmployee = this.value;
    loadCalendar();
});
on('calDeptFilter', 'change', function() {
    state.currentDepartment = this.value;
    try { localStorage.setItem('tracker_calDept', this.value); } catch (e) {}
    if (state.currentEmployee) {
        var emp = state.employees.find(function(e) { return e.id === state.currentEmployee; });
        if (emp && this.value && emp.department_id !== this.value) state.currentEmployee = '';
    }
    fillEmployeeFilter();
    loadCalendar();
});
on('calTeamFilter', 'change', function() {
    state.currentTeam = this.value;
    if (state.currentEmployee) {
        var ids = _teamEmpIds(this.value);
        if (ids && !ids.has(state.currentEmployee)) state.currentEmployee = '';
    }
    fillEmployeeFilter();
    loadCalendar();
});

/* ============================================================
   ДНЕВНОЙ МОДАЛ — сгруппированный
   ============================================================ */
function _entryIsMine(en) {
    if (!en) return false;
    var me = state.currentUser || {};
    if (!me.employee_id) return false;
    return en.employee_id === me.employee_id;
}
function canEditEntry(en) {
    if (hasPerm('action.log.edit.any')) return true;
    if (hasPerm('action.log.edit.own') && _entryIsMine(en)) return true;
    return false;
}
function canDeleteEntry(en) {
    if (hasPerm('action.log.delete.any')) return true;
    if (hasPerm('action.log.delete.own') && _entryIsMine(en)) return true;
    return false;
}
function bindDayEntryActions(container, entries) {
    if (!container) return;
    entries = entries || [];
    container.querySelectorAll('[data-id]').forEach(function(item) {
        var id = parseInt(item.getAttribute('data-id'), 10);
        if (isNaN(id)) return;
        var entry = entries.find(function(x) { return x.id === id; });
        if (!entry) return;
        var eb = item.querySelector('[data-act="edit"]');
        var db = item.querySelector('[data-act="delete"]');
        if (eb) eb.addEventListener('click', function(e) {
            e.stopPropagation();
            openLogModal(entry);
        });
        if (db) db.addEventListener('click', function(e) {
            e.stopPropagation();
            if (!confirm('Удалить эту отметку?')) return;
            var _dayWasOpen = document.getElementById('dayModal') && document.getElementById('dayModal').classList.contains('active');
            apiJson('/api/tracker/log/delete', {
                method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({ id: id })
            }).then(function(d) {
                if (d && d.cancelled) return Promise.reject(new Error('cancelled'));
                notify('✅ Удалено');
                return trkRefreshAll();
            }).then(function() {
                if (_dayWasOpen && state.currentDay) openDayModal(state.currentDay);
            }).catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + (err.message || 'Ошибка'), 'error'); });
        });
    });
}
function openDayModal(dateStr) {
    state.currentDay = dateStr;
    var dd = $('dayModalDate'); if (dd) dd.textContent = formatDateHuman(dateStr);
    var day = null;
    if (state.calendar) day = state.calendar.days.find(function(d) { return d.date === dateStr; });
    renderDayList(day ? day.entries : [], day ? day.total_hours : 0, day);
    var m = $('dayModal'); if (m) m.classList.add('active');
    var acts = $('dayModalLeftActions'); if (acts) acts.style.display = '';
    var clr = $('dayClearBtn'); if (clr) clr.style.display = '';
}
function renderDayList(entries, totalHours, day) {
    var list = $('dayList'); if (!list) return;
    // PATCH 1.0.12: обычный пользователь видит в карточке дня только свои задачи
    try {
        var _meId = (state.currentUser && state.currentUser.employee_id) || '';
        var _showAllDay = hasPerm('block.calendar.other_employees') || hasPerm('action.log.edit.any');
        if (!_showAllDay && _meId && state.dayViewMode !== 'employee') {
            entries = (entries || []).filter(function(en) { return en.employee_id === _meId; });
            var _sum = 0;
            entries.forEach(function(en) { _sum += Number(en.hours) || 0; });
            totalHours = Math.round(_sum * 4) / 4;
        }
    } catch (e) { console.error('[renderDayList] filter', e); }
    var extra = '';
    if (day && day.missing && day.missing.length) extra += ' · не заполнено: ' + day.missing.length;
    var dt = $('dayModalTotal');
    if (dt) dt.textContent = formatHours(totalHours) + ' · ' + entries.length + ' записей' + extra;
    var mb = $('dayMissingBlock');
    if (mb) {
        if (day && day.missing && day.missing.length) {
            mb.style.display = 'block';
            var items = day.missing.map(function(m) {
                return '<span class="dm-item">'
                    + '<span class="dm-dot" style="background:' + escapeHtml(m.color) + '; box-shadow:0 0 6px ' + escapeHtml(m.color) + ';"></span>'
                    + escName(m.name)
                    + (m.department ? ' <span style="opacity:0.7;font-size:0.72rem;">(' + escapeHtml(m.department) + ')</span>' : '')
                    + '</span>';
            }).join('');
            mb.innerHTML = '<div class="dm-title">⚠ Не заполнили день (' + day.missing.length + '):</div>'
                + '<div class="dm-list">' + items + '</div>';
        } else {
            mb.style.display = 'none';
            mb.innerHTML = '';
        }
    }
    if (!entries.length) {
        list.innerHTML = '<div class="day-empty">Пока пусто.</div>';
        return;
    }
    var byTask = {};
    entries.forEach(function(en) {
        var tid = en.task_id;
        if (!byTask[tid]) {
            byTask[tid] = {
                task_id: tid, task_name: en.task_name, task_icon: en.task_icon,
                deadline: en.task_deadline, start_date: en.task_start_date,
                overdue: en.overdue, statuses: {}, people: [], total: 0,
            };
        }
        byTask[tid].people.push(en);
        byTask[tid].total += Number(en.hours) || 0;
        if (en.status) byTask[tid].statuses[en.status] = true;
    });
    var priority = { done: 4, in_progress: 3, blocked: 2, planned: 1 };
    var groups = Object.keys(byTask).map(function(k) { return byTask[k]; });
    groups.forEach(function(g) {
        g.dom = 'planned';
        var best = 0;
        Object.keys(g.statuses).forEach(function(s) {
            var p = priority[s] || 0;
            if (p > best) { best = p; g.dom = s; }
        });
        g.total = Math.round(g.total * 4) / 4;
    });
    groups.sort(function(a, b) { return b.total - a.total; });

    var html = '';
    groups.forEach(function(g) {
        var stLbl = state.statusLabels[g.dom] || g.dom;
        html += '<div class="day-task-group ' + (g.overdue ? 'overdue' : '') + ' ' + g.dom + '">'
            + '<div class="day-task-group-head">'
            +   '<span class="day-task-group-title' + (g.overdue ? ' overdue' : '') + '">'
            +     escapeHtml(g.task_icon || '📋') + ' ' + escapeHtml(g.task_name || '')
            +   '</span>'
            +   '<span class="day-task-group-total">' + formatHours(g.total) + '</span>'
            +   '<span class="day-entry-status ' + statusClass(g.dom) + '">' + escapeHtml(stLbl) + '</span>'
            + '</div>'
            + '<div class="day-entry-meta">'
            +   (g.start_date ? '<span class="mi">🚀 ' + escapeHtml(formatDateHuman(g.start_date)) + '</span>' : '')
            +   (g.deadline ? '<span class="mi' + (g.deadline < todayISO() && g.dom !== 'done' ? ' danger' : '') + '">⏰ ' + escapeHtml(formatDateHuman(g.deadline)) + '</span>' : '')
            + '</div>'
            + '<div class="day-task-group-people">';
        g.people.sort(function(a, b) { return (b.hours || 0) - (a.hours || 0); });
        g.people.forEach(function(en) {
            html += '<div class="day-task-person" data-id="' + en.id + '">'
                + '<div class="dp-avatar" style="background:' + escapeHtml(en.employee_color) + ';">'
                +   escapeHtml(initials(en.employee_name)) + '</div>'
                + '<span class="dp-name">' + escName(en.employee_name) + '</span>'
                + (en.comment ? '<span class="dp-comment">' + escapeHtml(en.comment) + '</span>' : '')
                + '<span class="dp-hours">' + formatHours(en.hours) + '</span>'
                + (canEditEntry(en)
                    ? '<button class="dict-action-btn" data-act="edit" title="Ред.">✏️</button>' : '')
                + (canDeleteEntry(en)
                    ? '<button class="dict-action-btn danger" data-act="delete" title="Удалить">🗑</button>' : '')
                + '</div>';
        });
        html += '</div></div>';
    });
    list.innerHTML = html;

    var allEntries = entries;
    var _dk = (day && day.date) || state.currentDay || '';
    allEntries.forEach(function(en) { if (!en.date) en.date = _dk; });
    bindDayEntryActions(list, allEntries);
}

/* ============================================================
   ДЕНЬ-КАРТОЧКА ОТМЕТКИ
   ============================================================ */
function dayEntryCard(en, compact) {
    var cls = 'day-entry';
    if (en.overdue) cls += ' overdue';
    if (en.status) cls += ' ' + en.status;
    var color = en.employee_color || (window.uiC||String)('#888888','#a0a0a0');
    var statusLabel = en.status_label || (state.statusLabels[en.status] || '');
    var metaArr = [];
    if (en.task_start_date) metaArr.push('<span class="mi">🚀 ' + escapeHtml(formatDateHuman(en.task_start_date)) + '</span>');
    if (en.task_deadline) {
        var c = 'mi';
        if (en.task_deadline < todayISO() && en.status !== 'done') c += ' danger';
        metaArr.push('<span class="' + c + '">⏰ ' + escapeHtml(formatDateHuman(en.task_deadline)) + '</span>');
    }
    var comment = en.comment ? '<div class="day-entry-comment">' + escapeHtml(en.comment) + '</div>' : '';
    var link = en.link
        ? '<a class="day-entry-link" href="' + escapeHtml(en.link) + '" target="_blank" rel="noopener">🔗 ' + escapeHtml(en.link) + '</a>'
        : '';
    var compactCls = compact ? ' style="padding:8px 10px;"' : '';
    var canEdit = canEditEntry(en);
    var canDel = canDeleteEntry(en);
    return '<div class="' + cls + '" data-id="' + en.id + '"' + compactCls + '>'
        + '<div class="day-entry-avatar" style="background:' + escapeHtml(color) + '; box-shadow:0 0 10px ' + escapeHtml(color) + ';">'
        +     escapeHtml(initials(en.employee_name || '?')) + '</div>'
        + '<div class="day-entry-body">'
        +     '<div class="day-entry-head">'
        +         '<span class="day-entry-task' + (en.overdue ? ' overdue' : '') + '">'
        +             escapeHtml(en.task_icon || '📋') + ' ' + escapeHtml(en.task_name || '')
        +         '</span>'
        +         '<span class="day-entry-hours">' + formatHours(en.hours) + '</span>'
        +         (statusLabel ? '<span class="day-entry-status ' + statusClass(en.status) + '">' + escapeHtml(statusLabel) + '</span>' : '')
        +     '</div>'
        +     '<div class="day-entry-employee-row">'
        +         '<span class="emp-name">' + escName(en.employee_name || '') + '</span>'
        +         (en.employee_department ? '<span class="emp-dept">🏢 ' + escapeHtml(en.employee_department) + '</span>' : '')
        +     '</div>'
        +     (metaArr.length ? '<div class="day-entry-meta">' + metaArr.join('') + '</div>' : '')
        +     comment
        +     link
        + '</div>'
        + '<div class="day-entry-actions">'
        +     (canEdit ? '<button class="dict-action-btn" data-act="edit" title="Редактировать">✏️</button>' : '')
        +     (canDel ? '<button class="dict-action-btn danger" data-act="delete" title="Удалить">🗑</button>' : '')
        + '</div></div>';
}

on('dayAddBtn', 'click', function() { openLogModal(null); });
on('dayTodayBtn', 'click', function() {
    var dk = todayISO();
    state.currentDay = dk;
    var m = $('dayModal'); if (m) m.classList.remove('active');
    state.currentYM = todayYM();
    loadCalendar().then(function() { openDayModal(dk); });
});
function _doCopyPrevDay(empId) {
    if (!state.currentDay) return;
    var cur = new Date(state.currentDay + 'T00:00:00');
    var prev = new Date(cur.getTime() - 86400000);
    var srcISO = isoFromDate(prev);
    var who = empId;
    var empObj = state.employees.find(function(e) { return e.id === who; }) || {};
    var label = maskName(empObj.name || who);
    if (!confirm('Скопировать отметки за ' + formatDateHuman(srcISO) + ' в ' + formatDateHuman(state.currentDay) + ' для: ' + label + '?')) return;
    apiJson('/api/tracker/log/copy_day', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ source: srcISO, target: state.currentDay, employee: who })
    }).then(function(d) {
        if (!d.success) throw new Error(d.error || 'Ошибка');
        notify('✅ Скопировано: ' + d.copied);
        return loadCalendar();
    }).then(function() { openDayModal(state.currentDay); })
    .catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + (err.message || 'Ошибка'), 'error'); });
}
on('dayCopyPrevBtn', 'click', function() {
    if (!state.currentDay) return;
    var me = state.currentUser || {};
    var myEmp = (me.employee_id || '').trim();
    if (myEmp) { _doCopyPrevDay(myEmp); return; }
    if (/^(admin|superadmin)$/.test(me.role)) {
        var sel = $('copyDayEmpSelect');
        if (sel) {
            sel.innerHTML = '<option value="">— выберите сотрудника —</option>'
                + state.employees.map(function(e) {
                    return '<option value="' + escapeHtml(e.id) + '">' + escapeHtml(maskName(e.name)) + '</option>';
                }).join('');
        }
        var m = $('copyDayEmpModal'); if (m) m.classList.add('active');
        return;
    }
    notify('⚠ Ваша учётка не привязана к сотруднику. Обратитесь к администратору.', 'error');
});
on('copyDayEmpConfirm', 'click', function() {
    var sel = $('copyDayEmpSelect');
    var v = sel ? sel.value : '';
    if (!v) { notify('❌ Выберите сотрудника', 'error'); return; }
    var m = $('copyDayEmpModal'); if (m) m.classList.remove('active');
    _doCopyPrevDay(v);
});
on('dayClearBtn', 'click', function() {
    if (!state.currentDay) return;
    if (!confirm('Удалить ВСЕ отметки за ' + formatDateHuman(state.currentDay) + '?')) return;
    apiJson('/api/tracker/log/clear_day', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ date: state.currentDay, employee: state.currentEmployee || '' })
    }).then(function(d) {
        if (!d.success) throw new Error(d.error || 'Ошибка');
        notify('✅ Удалено: ' + d.deleted);
        return loadCalendar();
    }).then(function() { openDayModal(state.currentDay); })
    .catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + (err.message || 'Ошибка'), 'error'); });
});

/* ============================================================
   ОТМЕТКА
   ============================================================ */
function syncLogStatusFromTask() {
    var empSel = $('log_employee'), taskSel = $('log_task'), statusSel = $('log_status');
    if (!empSel || !taskSel || !statusSel) return;
    var empId = empSel.value, tid = taskSel.value;
    if (!empId || !tid) return;
    var last = null;
    (state.log || []).forEach(function(l) {
        if (l.employee_id !== empId || l.task_id !== tid) return;
        if (!last || (l.date || '') > (last.date || '')) last = l;
    });
    if (last && last.status) {
        statusSel.value = last.status;
        return;
    }
    var t = (state.tasks || []).find(function(x) { return x.id === tid; });
    if (t) {
        var map = {active: 'in_progress', done: 'done', cancelled: 'planned', planning: 'planned', approved: 'planned'};
        statusSel.value = map[t.status] || 'in_progress';
    }
}

function openLogModal(entry) {
    entry = entry || null;
    if (!state.employees.length) { notify('❌ Сначала добавьте сотрудника', 'error'); return; }
    if (!state.tasks.length) { notify('❌ Сначала добавьте задачу', 'error'); return; }
    var t = $('logModalTitle'); if (t) t.textContent = entry ? 'Редактировать отметку' : 'Новая отметка';
    var g = function(id, v) { var el = $(id); if (el) el.value = v; };
    g('log_id', entry ? entry.id : '');
    var dk = state.currentDay || todayISO();
    g('log_date', entry ? (entry.date || dk) : dk);

    var myEmp = (state.currentUser && state.currentUser.employee_id) || '';
    var defaultEmp = '';
    if (entry) defaultEmp = entry.employee_id;
    else if (myEmp && state.employees.some(function(e) { return e.id === myEmp; })) defaultEmp = myEmp;
    else defaultEmp = (state.employees[0] || {}).id || '';
    g('log_employee', defaultEmp);
    var _tid = entry ? entry.task_id : ((state.tasks[0] || {}).id || '');
    g('log_task', _tid);
    var _tin = $('log_task_input');
    if (_tin) {
        var _tobj = _tid ? state.tasks.find(function(x) { return x.id === _tid; }) : null;
        _tin.value = _tobj ? (_tobj.name + (_tobj.status === 'done' || _tobj.status === 'archived' ? ' (архив)' : '')) : '';
    }
    var _w = $('log_task_warn'); if (_w) _w.style.display = 'none';
    g('log_hours', entry ? entry.hours : 8);
    if (entry) {
        g('log_status', entry.status);
    } else {
        syncLogStatusFromTask();
    }
    g('log_comment', entry ? entry.comment : '');
    g('log_link', entry ? entry.link : '');

    _logExistingMode = 'me';
    _logExistingEmpId = defaultEmp;
    try { if (window.__trkRenderTagPills) window.__trkRenderTagPills(); } catch (e) {}
    _updateLogExistingTabsUI();

    updateDayHoursSummary();
    renderExistingDayEntries($('log_date') ? $('log_date').value : '', entry ? entry.id : null);
    var m = $('logModal'); if (m) m.classList.add('active');
    setTimeout(function() { var h = $('log_hours'); if (h) h.focus(); }, 50);
}
function updateDayHoursSummary() {
    var block = $('logDaySummary'); if (!block) return;
    var dt = $('log_date'); var emp = $('log_employee');
    var lid = $('log_id'); var hours = $('log_hours');
    if (!dt || !emp) return;
    var dk = dt.value, empId = emp.value;
    var curId = lid && lid.value ? parseInt(lid.value, 10) : null;
    if (!dk || !empId) { block.style.display = 'none'; return; }
    var total = 0, tasksList = [];
    if (state.calendar) {
        var day = state.calendar.days.find(function(d) { return d.date === dk; });
        if (day) {
            day.entries.forEach(function(en) {
                if (en.employee_id !== empId) return;
                if (curId && en.id === curId) return;
                total += en.hours;
                tasksList.push(en.task_icon + ' ' + en.task_name + ' (' + en.hours + 'ч)');
            });
        }
    }
    var planned = hours ? (parseFloat(hours.value) || 0) : 0;
    var willBe = total + planned;
    var empObj = state.employees.find(function(e) { return e.id === empId; }) || {};
    var empName = maskName(empObj.name || '');
    block.style.display = 'flex';
    block.className = 'log-day-summary';
    var txt = 'За ' + formatDateHuman(dk) + ' у ' + empName + ': уже <b>' + total + ' ч</b>';
    if (planned > 0) txt += ' + ' + planned + ' ч';
    txt += ' = <b>' + willBe + ' ч</b>';
    if (tasksList.length) txt += '<div style="font-size:0.72rem;opacity:0.75;margin-top:3px;">' + tasksList.join(' · ') + '</div>';
    if (willBe > 24) { block.classList.add('danger'); txt = '⚠ Превышение 24 ч! ' + txt; }
    else if (willBe > 8) { block.classList.add('warn'); txt = '⚠ Больше 8 ч. ' + txt; }
    else if (willBe === 8) { block.classList.add('ok'); txt = '✓ Ровно 8 ч. ' + txt; }
    else { block.classList.add('warn'); }
    block.innerHTML = '<span class="lbl">' + txt + '</span>';
}
function renderExistingDayEntries(dateStr, excludeId) {
    var wrap = $('logDayExisting'), list = $('logDayExistingList');
    if (!wrap || !list) return;
    var tabs = $('logExistingTabs');

    var entries = [];
    if (state.calendar) {
        var day = state.calendar.days.find(function(d) { return d.date === dateStr; });
        if (day) entries = day.entries;
    }
    entries = entries.filter(function(en) { return en.id !== excludeId; });

    var visible = entries;
    if (_logExistingMode === 'me' && _logExistingEmpId) {
        visible = entries.filter(function(en) { return en.employee_id === _logExistingEmpId; });
    }

    if (!entries.length) { wrap.style.display = 'none'; return; }
    wrap.style.display = '';
    if (tabs) tabs.style.display = entries.length > 1 ? '' : 'none';
    _updateLogExistingTabsUI();

    if (!visible.length) {
        list.innerHTML = '<div class="day-empty">У выбранного сотрудника за этот день отметок нет.</div>';
        return;
    }
    var html = '';
    visible.forEach(function(en) {
        if (!en.date) en.date = dateStr;
        html += dayEntryCard(en, true);
    });
    list.innerHTML = html;
    bindDayEntryActions(list, visible);
}
function _updateLogExistingTabsUI() {
    var tabs = $('logExistingTabs');
    if (!tabs) return;
    tabs.querySelectorAll('.log-existing-tab').forEach(function(b) {
        b.classList.toggle('active', b.getAttribute('data-mode') === _logExistingMode);
    });
}
function saveLog() {
    var payload = {
        id: $('log_id') ? ($('log_id').value || null) : null,
        employee_id: $('log_employee') ? $('log_employee').value : '',
        task_id: $('log_task') ? $('log_task').value : '',
        date: $('log_date') ? $('log_date').value : '',
        hours: parseFloat($('log_hours') ? $('log_hours').value : 0) || 0,
        status: $('log_status') ? $('log_status').value : 'in_progress',
        comment: $('log_comment') ? $('log_comment').value.trim() : '',
        link: $('log_link') ? $('log_link').value.trim() : '',
    };
    if (!payload.employee_id) { notify('❌ Выберите сотрудника', 'error'); return; }
    if (!payload.task_id) { notify('❌ Выберите задачу из списка или создайте новую', 'error'); return; }
    if (!payload.date) { notify('❌ Некорректная дата', 'error'); return; }
    var _dayWasOpen = document.getElementById('dayModal') && document.getElementById('dayModal').classList.contains('active');
    apiJson('/api/tracker/log/save', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
    }).then(function(d) {
        if (!d.success) throw new Error(d.error || 'Ошибка');
        notify('✅ Сохранено');
        var m = $('logModal'); if (m) m.classList.remove('active');
        return trkRefreshAll();
    }).then(function() { if (_dayWasOpen && state.currentDay) openDayModal(state.currentDay); })
    .catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + (err.message || 'Ошибка'), 'error'); });
}
on('log_date', 'change', function() {
    updateDayHoursSummary();
    renderExistingDayEntries(this.value, $('log_id') && $('log_id').value ? parseInt($('log_id').value, 10) : null);
});
on('log_employee', 'change', function() {
    _logExistingEmpId = this.value;
    updateDayHoursSummary();
    if (_logExistingMode === 'me') {
        renderExistingDayEntries(
            $('log_date') ? $('log_date').value : '',
            $('log_id') && $('log_id').value ? parseInt($('log_id').value, 10) : null
        );
    }
});
on('log_hours', 'input', updateDayHoursSummary);
on('log_task', 'change', syncLogStatusFromTask);
on('log_employee', 'change', syncLogStatusFromTask);
on('saveLogBtn', 'click', saveLog);
on('log_comment', 'keydown', function(e) {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); saveLog(); }
});
on('logExistingTabs', 'click', function(e) {
    var t = e.target.closest('.log-existing-tab');
    if (!t) return;
    _logExistingMode = t.getAttribute('data-mode');
    _updateLogExistingTabsUI();
    renderExistingDayEntries(
        $('log_date') ? $('log_date').value : '',
        $('log_id') && $('log_id').value ? parseInt($('log_id').value, 10) : null
    );
});

/* ============================================================
   ОТДЕЛЫ CRUD
   ============================================================ */
function openDepartmentModal(dep) {
    dep = dep || null;
    var t = $('departmentModalTitle'); if (t) t.textContent = dep ? 'Редактировать банк' : 'Новый банк';
    var g = function(id, v) { var el = $(id); if (el) el.value = v; };
    g('dep_id', dep ? dep.id : '');
    g('dep_name', dep ? dep.name : '');
    g('dep_color', (dep && dep.color) || '#00897b');
    g('dep_headcount_retail', (dep && dep.headcount_retail !== null && dep.headcount_retail !== undefined) ? dep.headcount_retail : '');
    g('dep_headcount_corp', (dep && dep.headcount_corp !== null && dep.headcount_corp !== undefined) ? dep.headcount_corp : '');
    g('dep_full_name', (dep && dep.full_name) || '');
    var headSel = $('dep_head');
    if (headSel) {
        headSel.innerHTML = '<option value="">— не указан —</option>'
            + state.employees.filter(function(e) { return !e.fired; }).map(function(e) {
                return '<option value="' + escapeHtml(e.id) + '">' + escapeHtml(maskName(e.name))
                    + (e.department_id ? ' (' + escapeHtml(e.department || '') + ')' : '') + '</option>';
            }).join('');
        headSel.value = (dep && dep.head_employee_id) || '';
    }
    var m = $('departmentModal'); if (m) m.classList.add('active');
    setTimeout(function() { var n = $('dep_name'); if (n) n.focus(); }, 50);
}
function saveDepartment() {
    var name = $('dep_name') ? $('dep_name').value.trim() : '';
    if (!name) { notify('❌ Укажите аббревиатуру банка', 'error'); return; }
    var _hr = ($('dep_headcount_retail') && $('dep_headcount_retail').value !== '') ? parseFloat($('dep_headcount_retail').value) : null;
    var _hc = ($('dep_headcount_corp') && $('dep_headcount_corp').value !== '') ? parseFloat($('dep_headcount_corp').value) : null;
    if (_hr !== null || _hc !== null) {
        var _tot = (_hr || 0) + (_hc || 0);
        if (Math.abs(_tot - Math.round(_tot)) > 1e-9) {
            notify('❌ Общая численность штата не может быть дробным числом', 'error');
            return;
        }
    }
    var payload = {
        id: $('dep_id') ? ($('dep_id').value || '') : '',
        name: name,
        color: $('dep_color') ? $('dep_color').value : '#00897b',
        head_employee_id: $('dep_head') ? ($('dep_head').value || '') : '',
        headcount_retail: _hr,
        headcount_corp: _hc,
        full_name: $('dep_full_name') ? $('dep_full_name').value.trim() : '',
    };
    apiJson('/api/tracker/department/save', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
    }).then(function(d) {
        if (!d.success) throw new Error(d.error || 'Ошибка');
        notify('✅ Сохранено');
        var m = $('departmentModal'); if (m) m.classList.remove('active');
        return trkRefreshAll();
    }).catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + (err.message || 'Ошибка'), 'error'); });
}
function deleteDepartment(id) {
    var dep = (state.departments || []).find(function(x) { return x.id === id; });
    if (!dep) return;
    if (!confirm('Удалить отдел «' + dep.name + '»?')) return;
    apiJson('/api/tracker/department/delete', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ id: id })
    }).then(function(d) {
        if (!d.success) throw new Error(d.error || 'Ошибка');
        notify('✅ Удалено');
        return trkRefreshAll();
    }).catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + (err.message || 'Ошибка'), 'error'); });
}
on('saveDepartmentBtn', 'click', saveDepartment);
on('addDepartmentBtn', 'click', function() { openDepartmentModal(null); });

/* ============================================================
   СОТРУДНИКИ CRUD
   ============================================================ */
var _vacDraftEmpId = null;
/* Сотрудники ЦА (ca_staff) ведутся тем же окном «Новый сотрудник» с отделом «🏛 ЦА»: только имя и должность.
   В задачах как банк-участник и в нагрузке они не участвуют — их назначают «Ответственными». API — /api/tracker/responsibles. */
var EMP_CA = '__ca__', EMP_CA_COLOR = '#8b7bd8';
var _empCaId = null;
function empCanCa() { return !!(state.currentUser && /^(admin|superadmin)$/.test(state.currentUser.role)); }
function empPluralTasks(n) { n = Math.abs(n) % 100; var a = n % 10; return (n > 10 && n < 20) ? 'задач' : a === 1 ? 'задаче' : 'задачах'; }
function empCaMode(on) {
    var m = $('employeeModal'); if (m) m.classList.toggle('emp-ca-mode', !!on);
    if (m) m.classList.remove('emp-ro');   // карточка «только просмотр» включается отдельно (openCaStaffModal)
    var rp = $('emp_role'); if (rp) rp.placeholder = 'Выберите или введите новую';
    ['emp_color', 'emp_hired_date', 'emp_direction', 'vacList'].forEach(function(id) {
        var el = $(id), g = el && el.closest('.form-group'); if (g) g.style.display = on ? 'none' : '';
    });
    var fr = $('emp_fired'), row = fr && fr.closest('.form-row'); if (row) row.style.display = on ? 'none' : '';
    var h = $('empCaHint'); if (h) h.hidden = !on;
}
on('emp_department_select', 'change', function() { var s = $('emp_department_select'); empCaMode(!!s && s.value === EMP_CA); });
function openCaStaffModal(c, readonlyCard) {
    openEmployeeModal(null, false);
    _empCaId = c ? +c.id : null;
    var readonly = !!readonlyCard && !!c;
    var t = $('employeeModalTitle');
    if (t) t.textContent = readonly ? 'Карточка сотрудника ЦА' : (c ? 'Редактировать сотрудника ЦА' : 'Новый сотрудник ЦА');
    var g = function(id, v) { var el = $(id); if (el) el.value = v; };
    g('emp_name', c ? c.name : ''); g('emp_role', (c && c.role) || '');
    var deptSel = $('emp_department_select');
    if (deptSel) { deptSel.innerHTML = '<option value="' + EMP_CA + '">🏛 ЦА — ответственные</option>'; deptSel.value = EMP_CA; deptSel.disabled = true; }
    empCaMode(true);
    var n = $('emp_name'), r = $('emp_role'); if (n) n.disabled = readonly; if (r) r.disabled = readonly;
    var m = $('employeeModal'); if (m) m.classList.toggle('emp-ro', readonly);
    if (r && readonly) r.placeholder = '—';
    var sb = $('saveEmployeeBtn'); if (sb) sb.style.display = readonly ? 'none' : '';
    setTimeout(function() { if (n && !readonly) n.focus(); }, 50);
}
function openEmployeeModal(emp, readonlyCard) {
    emp = emp || null;
    var readonly = !!readonlyCard;
    _vacDraftEmpId = emp ? emp.id : null;
    _empCaId = null;
    var t = $('employeeModalTitle'); if (t) t.textContent = emp ? 'Редактировать сотрудника' : 'Новый сотрудник';
    var g = function(id, v) { var el = $(id); if (el) el.value = v; };
    g('emp_id', emp ? emp.id : '');
    g('emp_name', emp ? emp.name : '');
    var color = (emp && emp.color) || (window.uiC||String)('#00897b','#1c4415');
    g('emp_color', color);
    g('emp_role', (emp && emp.role) || '');
    var deptSel = $('emp_department_select');
    if (deptSel) {
        deptSel.innerHTML = '<option value="">— не указан —</option>'
            + (state.departments || []).map(function(d) {
                return '<option value="' + escapeHtml(d.id) + '">' + escapeHtml(d.name) + '</option>';
            }).join('')
            + (!emp && empCanCa() ? '<option value="' + EMP_CA + '">🏛 ЦА — ответственные (не участвуют в задачах)</option>' : '');
        deptSel.value = (emp && emp.department_id) || '';
    }
    empCaMode(false);
    var hiredDate = $('emp_hired_date');
    if (hiredDate) hiredDate.value = (emp && emp.hired_date) || '';
    var dirSel = $('emp_direction');
    if (dirSel) {
        var dc = emp ? Number(emp.dir_corp) : null;
        var dr = emp ? Number(emp.dir_retail) : null;
        var dirCode = '';
        if (emp && !isNaN(dc) && !isNaN(dr)) {
            if (dc >= 0.99) dirCode = 'corp';
            else if (dr >= 0.99) dirCode = 'retail';
            else if (dc > 0 && dr > 0) dirCode = 'mixed';
        }
        dirSel.value = dirCode;
    }
    var firedCb = $('emp_fired');
    var firedDate = $('emp_fired_date');
    if (firedCb) firedCb.checked = !!(emp && emp.fired);
    if (firedDate) {
        firedDate.value = (emp && emp.fired_date) || '';
        firedDate.disabled = !(firedCb && firedCb.checked);
    }
    var pal = $('empPalette');
    if (pal) pal.querySelectorAll('.palette-dot').forEach(function(d) {
        d.classList.toggle('active', d.getAttribute('data-color') === color);
    });
    renderVacations(emp);
    var title = $('employeeModalTitle');
    if (title && readonly && emp) title.textContent = 'Карточка сотрудника';
    ['emp_name','emp_role','emp_color','emp_direction','emp_department_select','emp_hired_date','emp_fired','emp_fired_date'].forEach(function(id){
        var el = $(id); if (el) el.disabled = readonly;
    });
    var saveBtn = $('saveEmployeeBtn');
    if (saveBtn) saveBtn.style.display = readonly ? 'none' : '';
    var m = $('employeeModal'); if (m) m.classList.add('active');
    setTimeout(function() { var n = $('emp_name'); if (n && !readonly) n.focus(); }, 50);
}
on('emp_fired', 'change', function() {
    var cb = $('emp_fired'), fd = $('emp_fired_date');
    if (!cb || !fd) return;
    fd.disabled = !cb.checked;
    if (!cb.checked) fd.value = '';
});
function renderVacations(emp) {
    var list = $('vacList'); if (!list) return;
    var vac = (emp && emp.vacations) || [];
    if (!vac.length) { list.innerHTML = '<div class="vac-empty">Пока нет периодов отсутствия</div>'; return; }
    var html = '';
    vac.forEach(function(v) {
        var vt = v.type || 'vacation';
        html += '<div class="vac-item type-' + vt + '"><div class="vac-item-body">'
            + '<div class="vac-item-dates">' + absenceIcon(vt) + ' ' + escapeHtml(absenceLabel(vt)) + ': '
            + escapeHtml(formatDateHuman(v.from || '')) + ' — ' + escapeHtml(formatDateHuman(v.to || '')) + '</div>'
            + (v.comment ? '<div class="vac-item-comment">' + escapeHtml(v.comment) + '</div>' : '')
            + '</div></div>';
    });
    list.innerHTML = html;
}
on('vacAddBtn', 'click', function() {
    if (!_vacDraftEmpId) return;
    var from = $('vac_from') ? $('vac_from').value : '';
    var to = $('vac_to') ? $('vac_to').value : '';
    var comment = $('vac_comment') ? $('vac_comment').value.trim() : '';
    var vtype = $('vac_type') ? ($('vac_type').value || 'vacation') : 'vacation';
    if (!from || !to) { notify('❌ Укажите даты', 'error'); return; }
    apiJson('/api/tracker/employee/vacation/add', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ employee_id: _vacDraftEmpId, from: from, to: to, type: vtype, comment: comment })
    }).then(function(d) {
        if (!d.success) throw new Error(d.error || 'Ошибка');
        var g = function(id) { var el = $(id); if (el) el.value = ''; };
        g('vac_from'); g('vac_to'); g('vac_comment');
        return loadState();
    }).then(function() {
        var emp2 = state.employees.find(function(x) { return x.id === _vacDraftEmpId; });
        renderVacations(emp2);
        renderEmployees();
    }).catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + (err.message || 'Ошибка'), 'error'); });
});
function saveCaStaff(name) {
    var role = $('emp_role') ? $('emp_role').value.trim() : '';
    var body = _empCaId ? { action: 'rename', id: _empCaId, name: name, role: role } : { action: 'add', name: name, role: role };
    apiJson('/api/tracker/responsibles', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
    }).then(function(d) {
        if (!d || d.ok === false) throw new Error((d && d.error) || 'Ошибка');
        var m = $('employeeModal'); if (m) m.classList.remove('active');
        var res = d.result || {};
        notify('✅ Сотрудник ЦА «' + (res.name || name) + '» ' + (body.action === 'add' ? 'добавлен' : 'сохранён')
            + (res.tasks ? ', обновлено в ' + res.tasks + ' ' + empPluralTasks(res.tasks) : ''), 'success');
        if (window.trkResp && window.trkResp.load) window.trkResp.load(true).catch(function() {});
        return trkRefreshAll();
    }).catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + String(err.message || 'Ошибка').replace(/^HTTP \d+ — /, ''), 'error'); });
}
function deleteCaStaff(id) {
    var c = (state.caStaff || []).find(function(x) { return +x.id === +id; });
    if (!c) return;
    var used = +c.tasks || 0;
    if (used) {
        // занятого не удаляем и не шлём запрос: сервер всё равно откажет (400)
        notify('❌ «' + c.name + '» указан ответственным в ' + used + ' ' + empPluralTasks(used)
            + ' — удалить нельзя. Объедините его с другим сотрудником в окне «👤 Ответственные» карты', 'error');
        return;
    }
    if (!confirm('Удалить сотрудника ЦА «' + c.name + '»?')) return;
    apiJson('/api/tracker/responsibles', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ action: 'delete', id: +id })
    }).then(function(d) {
        if (!d || d.ok === false) throw new Error((d && d.error) || 'Ошибка');
        if (window.trkResp && window.trkResp.load) window.trkResp.load(true).catch(function() {});
        return trkRefreshAll();
    }).catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + String(err.message || 'Ошибка').replace(/^HTTP \d+ — /, ''), 'error'); });
}
function saveEmployee() {
    var name = $('emp_name') ? $('emp_name').value.trim() : '';
    if (!name) { notify('❌ Укажите имя', 'error'); return; }
    var deptSel = $('emp_department_select');
    if (_empCaId || (deptSel && deptSel.value === EMP_CA)) return saveCaStaff(name);
    var fired = $('emp_fired') ? $('emp_fired').checked : false;
    var firedDate = $('emp_fired_date') ? $('emp_fired_date').value : '';
    if (fired && !firedDate) { notify('❌ Укажите дату увольнения', 'error'); return; }
    var dirSel = $('emp_direction');
    var dirCode = dirSel ? (dirSel.value || '') : '';
    var dirMap = { corp: [1, 0], retail: [0, 1], mixed: [0.5, 0.5] };
    if (!dirMap[dirCode]) { notify('❌ Укажите направление сотрудника', 'error'); return; }
    var payload = {
        id: $('emp_id') ? ($('emp_id').value || '') : '',
        name: name,
        color: $('emp_color') ? $('emp_color').value : '#00897b',
        role: $('emp_role') ? $('emp_role').value.trim() : '',
        department_id: deptSel ? (deptSel.value || '') : '',
        fired: fired,
        fired_date: fired ? firedDate : '',
        hired_date: $('emp_hired_date') ? ($('emp_hired_date').value || '') : '',
        dir_corp: dirMap[dirCode][0],
        dir_retail: dirMap[dirCode][1],
    };
    apiJson('/api/tracker/employee/save', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
    }).then(function(d) {
        if (!d.success) throw new Error(d.error || 'Ошибка');
        var m = $('employeeModal'); if (m) m.classList.remove('active');
        return trkRefreshAll();
    }).catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + (err.message || 'Ошибка'), 'error'); });
}
function deleteEmployee(id) {
    var emp = state.employees.find(function(x) { return x.id === id; });
    if (!emp) return;
    if (!confirm('Удалить сотрудника «' + emp.name + '»?')) return;
    apiJson('/api/tracker/employee/delete', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ id: id })
    }).then(function(d) {
        if (!d.success) throw new Error(d.error || 'Ошибка');
        return trkRefreshAll();
    }).catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + (err.message || 'Ошибка'), 'error'); });
}
on('saveEmployeeBtn', 'click', saveEmployee);
on('addEmployeeBtn', 'click', function() { openEmployeeModal(null); });
// 2.0.4: import employees, only four XLSX columns; no implicit deletes.
on('importEmployeesBtn', 'click', function() {
    var input = $('employeeImportFile'); if (input) { input.value = ''; input.click(); }
});
on('employeeImportFile', 'change', function() {
    var file = this.files && this.files[0], btn = $('importEmployeesBtn'), status = $('employeeImportStatus');
    if (!file) return;
    function show(text, error) { if (status) { status.hidden = false; status.textContent = text; status.classList.toggle('is-error', !!error); } }
    if (!/\.xlsx$/i.test(file.name)) { show('Выберите файл .xlsx', true); this.value = ''; return; }
    if (!window.confirm('Импортировать сотрудников из «' + file.name + '»? Лист1: ТБ, Отдел, ФИО, Должность. Совпадения по ФИО и ТБ будут обновлены, новые сотрудники добавлены. Остальные поля и сотрудники не удаляются.')) { this.value = ''; return; }
    var fd = new FormData(); fd.append('file', file);
    btn.disabled = true; show('Импорт сотрудников…', false);
    fetch('/api/tracker/employees/import', {method: 'POST', body: fd, credentials: 'same-origin', headers: CSRF ? {'X-CSRF-Token': CSRF} : {}})
    .then(function(r) { return r.json().then(function(j) { if (!r.ok || !j.success) throw new Error((j.errors || [j.error || 'Ошибка импорта']).join('\n')); return j; }); })
    .then(function(j) { show('Импорт завершён. Добавлено: ' + j.created + '. Обновлено: ' + j.updated + '. Без изменений: ' + j.unchanged + '.', false); return loadState(); })
    .catch(function(e) { show(e.message || 'Не удалось импортировать сотрудников', true); })
    .finally(function() { btn.disabled = false; $('employeeImportFile').value = ''; });
});


/* ============================================================
   КОМАНДЫ CRUD
   ============================================================ */
function openTeamModal(tm) {
    tm = tm || null;
    var t = $('teamModalTitle'); if (t) t.textContent = tm ? 'Редактировать команду' : 'Новая команда';
    var g = function(id, v) { var el = $(id); if (el) el.value = v; };
    g('team_id', tm ? tm.id : '');
    g('team_name', tm ? tm.name : '');
    var deptSel = $('team_department');
    if (deptSel) {
        deptSel.innerHTML = '<option value="">— выберите отдел —</option>'
            + (state.departments || []).map(function(d) {
                return '<option value="' + escapeHtml(d.id) + '">' + escapeHtml(d.name) + '</option>';
            }).join('');
        deptSel.value = (tm && tm.department_id) || '';
    }
    _renderTeamManagers((tm && tm.department_id) || '', (tm && tm.manager_id) || '');
    _renderTeamMembers((tm && tm.department_id) || '', (tm && tm.member_ids) || []);
    var m = $('teamModal'); if (m) m.classList.add('active');
    setTimeout(function() { var n = $('team_name'); if (n) n.focus(); }, 50);
}
function _renderTeamManagers(deptId, selected) {
    var sel = $('team_manager'); if (!sel) return;
    var emps = state.employees;
    if (deptId) emps = emps.filter(function(e) { return e.department_id === deptId; });
    sel.innerHTML = '<option value="">— не указан —</option>'
        + emps.map(function(e) {
            return '<option value="' + escapeHtml(e.id) + '">' + escapeHtml(maskName(e.name)) + (e.fired ? ' 🚪' : '') + '</option>';
        }).join('');
    sel.value = selected || '';
}
function _renderTeamMembers(deptId, selectedIds) {
    var list = $('teamMembersList'); if (!list) return;
    var hint = $('teamMembersHint');
    selectedIds = selectedIds || [];
    var emps = state.employees;
    if (deptId) emps = emps.filter(function(e) { return e.department_id === deptId; });
    if (!emps.length) {
        list.innerHTML = '<div class="dict-empty" style="padding:10px;">' + (deptId ? 'В отделе нет сотрудников' : 'Выберите отдел') + '</div>';
        if (hint) hint.textContent = '';
        return;
    }
    if (hint) hint.textContent = 'Отметьте сотрудников команды';

    var headSet = {};
    (state.departments || []).forEach(function(d) {
        if (d.head_employee_id) headSet[d.head_employee_id] = true;
    });

    var heads = [], others = [];
    emps.forEach(function(e) {
        if (headSet[e.id]) heads.push(e);
        else others.push(e);
    });

    function _itm(e, badge) {
        var checked = selectedIds.indexOf(e.id) !== -1 ? ' checked' : '';
        return '<label class="assignees-item">'
            + '<input type="checkbox" value="' + escapeHtml(e.id) + '"' + checked + '>'
            + '<span class="assignees-dot" style="background:' + escapeHtml(e.color || (window.uiC||String)('#888','#a0a0a0')) + ';"></span>'
            + '<span class="assignees-name">' + escName(e.name) + (e.fired ? ' 🚪' : '') + '</span>'
            + (badge ? '<span class="assignees-badge">' + badge + '</span>' : '')
            + '</label>';
    }
    function _grp(icon, title, arr, badge, cls) {
        if (!arr.length) return '';
        return '<div class="assignees-group ' + cls + '">'
            + '<div class="assignees-group-title">'
            +   '<span class="assignees-group-icon">' + icon + '</span>'
            +   '<span class="assignees-group-name">' + title + '</span>'
            +   '<span class="assignees-group-count">' + arr.length + '</span>'
            + '</div>'
            + arr.map(function(e) { return _itm(e, badge); }).join('')
            + '</div>';
    }

    list.innerHTML =
        _grp('👑', 'Руководители отделов', heads, 'Нач. отдела', 'asg-heads') +
        _grp('👤', 'Сотрудники', others, '', 'asg-others');
}
on('team_department', 'change', function() {
    _renderTeamManagers(this.value, '');
    _renderTeamMembers(this.value, []);
});
function saveTeam() {
    var name = $('team_name') ? $('team_name').value.trim() : '';
    if (!name) { notify('❌ Укажите название', 'error'); return; }
    var deptId = $('team_department') ? $('team_department').value : '';
    if (!deptId) { notify('❌ Выберите отдел', 'error'); return; }
    var managerId = $('team_manager') ? $('team_manager').value : '';
    var members = [];
    var ml = $('teamMembersList');
    if (ml) ml.querySelectorAll('input[type="checkbox"]:checked').forEach(function(cb) {
        members.push(cb.value);
    });
    if (managerId && members.indexOf(managerId) === -1) members.push(managerId);
    var payload = {
        id: $('team_id') ? ($('team_id').value || '') : '',
        name: name,
        department_id: deptId,
        manager_id: managerId,
        member_ids: members,
    };
    apiJson('/api/tracker/team/save', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
    }).then(function(d) {
        if (!d.success) throw new Error(d.error || 'Ошибка');
        var m = $('teamModal'); if (m) m.classList.remove('active');
        notify('✅ Сохранено');
        return trkRefreshAll();
    }).catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + (err.message || 'Ошибка'), 'error'); });
}
function deleteTeam(id) {
    var tm = state.teams.find(function(x) { return x.id === id; });
    if (!tm) return;
    if (!confirm('Удалить команду «' + tm.name + '»?')) return;
    apiJson('/api/tracker/team/delete', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ id: id })
    }).then(function(d) {
        if (!d.success) throw new Error(d.error || 'Ошибка');
        return trkRefreshAll();
    }).catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + (err.message || 'Ошибка'), 'error'); });
}
on('saveTeamBtn', 'click', saveTeam);
on('addTeamBtn', 'click', function() { openTeamModal(null); });

/* ============================================================
   ЗАДАЧИ CRUD + ТЕГИ
   ============================================================ */
function renderTaskDepartmentsList(selectedIds) {
    var list = $('taskDepartmentsList'); if (!list) return;
    selectedIds = selectedIds || [];
    var deps = state.departments || [];
    if (!deps.length) {
        list.innerHTML = '<div class="dict-empty" style="padding:10px;">Нет отделов</div>';
        return;
    }
    list.innerHTML = deps.map(function(d) {
        var checked = selectedIds.indexOf(d.id) !== -1 ? ' checked' : '';
        return '<label class="dept-multi-item"><input type="checkbox" value="' + escapeHtml(d.id) + '"' + checked + '>'
            + '<span class="dept-multi-dot" style="background:' + escapeHtml(d.color || '#7a9ab5') + ';"></span>'
            + '<span>' + escapeHtml(d.name) + '</span></label>';
    }).join('');
    list.querySelectorAll('input[type="checkbox"]').forEach(function(cb) {
        cb.addEventListener('change', function() {
            renderAssigneesList(getSelectedAssignees(), getSelectedTaskDepartments());
            renderTaskLead();
        });
    });
}
/* п.6: нагрузка банков задачи «Прочее». По умолчанию у всех участников общая «Нагрузка в неделю»;
   «Задать каждому банку» открывает поля, пустое поле = общая нагрузка. Хранится в tasks.bank_loads_json. */
function renderTaskBankLoads() {
    var box = $('taskBankLoads'); if (!box) return;
    var isOther = $('task_kind') && $('task_kind').value === 'other';
    var deps = getSelectedTaskDepartments();
    if (!isOther || !deps.length) { box.hidden = true; box.innerHTML = ''; return; }
    var draft = window.__taskBankLoadsDraft || (window.__taskBankLoadsDraft = {});
    var common = (($('task_load_coef') || {}).value || '').trim();
    var open = !!window.__taskBankLoadsOpen;
    var byId = {}; (state.departments || []).forEach(function(d) { byId[d.id] = d; });
    var nOwn = deps.filter(function(d) { return draft[d] != null && draft[d] !== ''; }).length;
    var h = '<button type="button" class="tk-bl-toggle" id="taskBankLoadsToggle" aria-expanded="' + open + '">'
        + (open ? '▾' : '▸') + ' Своя нагрузка для отдельных банков' + (nOwn ? ' (' + nOwn + ')' : '') + '</button>';
    if (open) {
        h += '<div class="tk-bl-list">' + deps.map(function(id) {
            var d = byId[id] || { name: id }, v = draft[id];
            return '<label class="tk-bl-row"><span class="tk-bl-name">' + escapeHtml(d.abbr || d.name || id) + '</span>'
                + '<input type="text" inputmode="decimal" autocomplete="off" class="tk-bl-inp" data-bl-dep="' + escapeHtml(id) + '"'
                + ' value="' + (v != null && v !== '' ? escapeHtml(String(v)) : '') + '" placeholder="' + escapeHtml(common || 'общая') + '"'
                + ' aria-label="Нагрузка в неделю ' + escapeHtml(d.name || id) + '; пусто — общая"></label>';
        }).join('') + '</div><div class="assignees-hint">Пустое поле — общая «Нагрузка в неделю». Нагрузка не делится между банками.</div>';
    }
    box.innerHTML = h; box.hidden = false;
}
document.addEventListener('click', function(e) {
    if (!e.target.closest || !e.target.closest('#taskBankLoadsToggle')) return;
    window.__taskBankLoadsOpen = !window.__taskBankLoadsOpen; renderTaskBankLoads();
});
document.addEventListener('input', function(e) {
    var t = e.target;
    if (t && t.classList && t.classList.contains('tk-bl-inp')) {
        var d = window.__taskBankLoadsDraft || (window.__taskBankLoadsDraft = {});
        var v = String(t.value || '').trim().replace(',', '.');
        if (v === '') delete d[t.getAttribute('data-bl-dep')]; else d[t.getAttribute('data-bl-dep')] = v;
        t.classList.remove('lead-invalid');
    } else if (t && t.id === 'task_load_coef') {
        document.querySelectorAll('#taskBankLoads .tk-bl-inp').forEach(function(i) { i.placeholder = String(t.value || '').trim() || 'общая'; });
    }
});
document.addEventListener('change', function(e) {
    if (e.target && e.target.closest && (e.target.closest('#taskDepartmentsList') || e.target.id === 'task_kind')) renderTaskBankLoads();
});
function _collectTaskBankLoads() {
    var deps = getSelectedTaskDepartments(), d = window.__taskBankLoadsDraft || {}, out = {}, err = '';
    deps.forEach(function(id) {
        var v = d[id]; if (v == null || v === '') return;
        var sv = String(v).trim().replace(',', '.');
        var n = /^\d+(\.\d+)?$/.test(sv) ? Number(sv) : NaN;
        if (isNaN(n) || n < 0 || n > 100) { err = 'Нагрузка банка — число от 0 до 100'; return; }
        out[id] = n;
    });
    return { loads: out, error: err };
}
function getSelectedTaskDepartments() {
    var list = $('taskDepartmentsList'); if (!list) return [];
    var out = [];
    list.querySelectorAll('input[type="checkbox"]:checked').forEach(function(cb) { out.push(cb.value); });
    return out;
}
function renderAssigneesList(selectedIds, deptIds) {
    var list = $('taskAssigneesList'); if (!list) return;
    var hint = $('taskAssigneesHint');
    if (!state.employees.length) {
        list.innerHTML = '<div class="dict-empty" style="padding:10px;">Сначала добавьте сотрудников</div>';
        if (hint) hint.textContent = '';
        return;
    }
    selectedIds = selectedIds || [];
    deptIds = deptIds || [];
    var emps = state.employees;
    if (deptIds.length) {
        emps = emps.filter(function(e) { return deptIds.indexOf(e.department_id) !== -1; });
        if (hint) hint.textContent = 'Показаны сотрудники из выбранных отделов (' + deptIds.length + ')';
    } else {
        if (hint) hint.textContent = 'Отметьте отделы выше, чтобы сузить список';
    }
    if (!emps.length) {
        list.innerHTML = '<div class="dict-empty" style="padding:10px;">В выбранных отделах нет сотрудников</div>';
        return;
    }

    var headSet = {};
    (state.departments || []).forEach(function(d) {
        if (d.head_employee_id) headSet[d.head_employee_id] = true;
    });
    var mgrSet = {};
    (state.teams || []).forEach(function(t) {
        if (t.manager_id && !headSet[t.manager_id]) mgrSet[t.manager_id] = true;
    });

    var heads = [], managers = [], others = [];
    emps.forEach(function(e) {
        if (headSet[e.id]) heads.push(e);
        else if (mgrSet[e.id]) managers.push(e);
        else others.push(e);
    });

    function _deptName(e) {
        var d = (state.departments || []).find(function(x) { return x.id === e.department_id; });
        return d ? d.name : '';
    }
    function _item(e, badge) {
        var checked = selectedIds.indexOf(e.id) !== -1 ? ' checked' : '';
        var dn = _deptName(e);
        return '<label class="assignees-item">'
            + '<input type="checkbox" value="' + escapeHtml(e.id) + '"' + checked + '>'
            + '<span class="assignees-dot" style="background:' + escapeHtml(e.color || (window.uiC||String)('#888','#a0a0a0')) + ';"></span>'
            + '<span class="assignees-name">' + escName(e.name) + (e.fired ? ' 🚪' : '') + '</span>'
            + (badge ? '<span class="assignees-badge">' + badge + '</span>' : '')
            + (dn && !deptIds.length ? '<span class="assignees-dept">' + escapeHtml(dn) + '</span>' : '')
            + '</label>';
    }
    function _group(icon, title, arr, badge, cls) {
        if (!arr.length) return '';
        return '<div class="assignees-group ' + cls + '">'
            + '<div class="assignees-group-title">'
            +   '<span class="assignees-group-icon">' + icon + '</span>'
            +   '<span class="assignees-group-name">' + title + '</span>'
            +   '<span class="assignees-group-count">' + arr.length + '</span>'
            + '</div>'
            + arr.map(function(e) { return _item(e, badge); }).join('')
            + '</div>';
    }

    list.innerHTML =
        _group('👑', 'Руководители отделов', heads, 'Нач. отдела', 'asg-heads') +
        _group('⭐', 'Руководители команд', managers, 'Менеджер', 'asg-managers') +
        _group('👤', 'Сотрудники', others, '', 'asg-others');
}
/* PATCH tasks-lead: руководитель проверки (банк из участников + сотрудник из банка) */
function renderTaskLead(selDep, selEmp) {
    var depSel = $('task_lead_department');
    var empSel = $('task_lead_employee');
    if (!depSel || !empSel) return;
    var chosen = getSelectedTaskDepartments();           // выбранные банки-участники
    var deps = (state.departments || []).filter(function(d){ return chosen.indexOf(d.id) !== -1; });
    // банк-руководитель
    var curDep = (typeof selDep !== 'undefined' && selDep !== null) ? selDep : depSel.value;
    if (chosen.indexOf(curDep) === -1) curDep = '';
    // Один банк-участник — он же руководитель (участников определили → руководитель выставлен сразу)
    if (!curDep && deps.length === 1 && !depSel.disabled) curDep = deps[0].id;
    if (!deps.length) {
        depSel.innerHTML = '<option value="">— сначала выберите банки-участники —</option>';
        depSel.value = ''; depSel.disabled = true;
    } else {
        depSel.disabled = false;
        depSel.innerHTML = '<option value="">— выберите банк —</option>'
            + deps.map(function(d){
                return '<option value="' + escapeHtml(d.id) + '">' + escapeHtml(d.name) + '</option>';
              }).join('');
        depSel.value = curDep || '';
    }
    depSel.classList.remove('lead-invalid');
    // сотрудник-руководитель: из выбранного банка-руководителя
    renderTaskLeadEmployees((typeof selEmp !== 'undefined') ? selEmp : empSel.value);
}
function renderTaskLeadEmployees(selEmp) {
    var depSel = $('task_lead_department');
    var empSel = $('task_lead_employee');
    if (!depSel || !empSel) return;
    var dep = depSel.value;
    if (!dep) {
        empSel.innerHTML = '<option value="">— сначала выберите банк —</option>';
        empSel.value = ''; empSel.disabled = true;
        return;
    }
    var emps = (state.employees || []).filter(function(e){ return e.department_id === dep; });
    empSel.disabled = false;
    empSel.innerHTML = '<option value="">— не назначен —</option>'
        + emps.map(function(e){
            return '<option value="' + escapeHtml(e.id) + '">' + escName(e.name) + (e.fired ? ' 🚪' : '') + '</option>';
          }).join('');
    empSel.value = (selEmp && emps.some(function(e){return e.id===selEmp;})) ? selEmp : '';
}
on('task_lead_department', 'change', function(){ renderTaskLeadEmployees(''); this.classList.remove('lead-invalid'); });

function getSelectedAssignees() {
    var list = $('taskAssigneesList'); if (!list) return [];
    var out = [];
    list.querySelectorAll('input[type="checkbox"]:checked').forEach(function(cb) { out.push(cb.value); });
    return out;
}
function renderTagPills() {
    var box = $('taskTagsBox'); if (!box) return;
    var input = $('task_tags_input');
    box.querySelectorAll('.tag-pill').forEach(function(p) { p.remove(); });
    _tagDraft.forEach(function(tag, i) {
        var pill = document.createElement('span');
        pill.className = 'tag-pill';
        pill.innerHTML = '#' + escapeHtml(tag) + '<button type="button" class="tag-x" data-i="' + i + '">×</button>';
        box.insertBefore(pill, input);
    });
    box.querySelectorAll('.tag-x').forEach(function(b) {
        b.addEventListener('click', function() {
            var idx = parseInt(this.getAttribute('data-i'), 10);
            _tagDraft.splice(idx, 1);
            renderTagPills();
        });
    });
    if (input) {
        box.onclick = function(e) { if (e.target === box) input.focus(); };
    }
}
function addTag(tag) {
    tag = String(tag || '').trim().replace(/^#+/, '').replace(/\s+/g, '_').toLowerCase();
    if (!tag) return;
    if (tag.length > 32) tag = tag.slice(0, 32);
    if (_tagDraft.indexOf(tag) !== -1) return;
    if (_tagDraft.length >= 15) return;
    _tagDraft.push(tag);
    renderTagPills();
}
on('task_tags_input', 'keydown', function(e) {
    if (e.key === 'Enter' || e.key === ',') {
        e.preventDefault();
        addTag(this.value);
        this.value = '';
    } else if (e.key === 'Backspace' && !this.value && _tagDraft.length) {
        _tagDraft.pop();
        renderTagPills();
    }
});
on('tagPresets', 'click', function(e) {
    var b = e.target.closest('.tag-preset-btn');
    if (!b) return;
    addTag(b.getAttribute('data-tag'));
});
function syncTaskCompletedAt() {
    var st = $('task_status'); if (!st) return;
    var field = $('task_completed_at');
    var hint = $('taskCompletionHint');
    if (!field) return;
    var isOther = !!($('taskModal') && $('taskModal').classList.contains('tk-kind-other'));
    var enabled = !isOther && (st.value === 'done' || st.value === 'archived');
    field.disabled = !enabled;
    // PATCH v1.0.14: при переходе в done/archived, если поле пустое,
    // подставляем сегодня. Админ может очистить — тогда задача
    // закроется без даты (бэкенд значение не перезапишет).
    if (enabled && !field.value) {
        var _d = new Date();
        var _y = _d.getFullYear();
        var _m = String(_d.getMonth() + 1).padStart(2, '0');
        var _dd = String(_d.getDate()).padStart(2, '0');
        field.value = _y + '-' + _m + '-' + _dd;
    }
    if (hint) {
        hint.textContent = enabled
            ? 'Дата админ-закрытия. Оставьте пустой, чтобы закрыть задачу без даты. Снимает просрочку со всех исполнителей.'
            : 'Доступно при статусе «Выполнена» / «Архив».';
    }
    if (!enabled) field.value = '';
}
// === Этапы задачи (зеркало backend db.py TASK_STAGE_*) ===============
var TASK_STAGE_ORDER = [
    'подготовка','проверка_нжя','проверка_соглЦА','ос_проф',
    'реализация_возражения','реализация_согласования','запас','оценка_тб'
];
var TASK_STAGE_LABELS = {
    'подготовка':'Подготовка','проверка_нжя':'Проверка НЖЯ',
    'проверка_соглЦА':'Проверка согл. ЦА','ос_проф':'ОС проф.',
    'реализация_возражения':'Реализация возражения',
    'реализация_согласования':'Реализация согласования',
    'запас':'Запас','оценка_тб':'Оценка ТБ'
};
var TASK_STAGE_COLORS = {
    'подготовка':'#5dade2','проверка_нжя':'#48c9b0','проверка_соглЦА':(window.uiC||String)('#58d68d','#4cc46f'),
    'ос_проф':(window.uiC||String)('#f4d03f','#b5eb7b'),'реализация_возражения':(window.uiC||String)('#eb984e','#f26a35'),
    'реализация_согласования':'#e59866','запас':'#af7ac5','оценка_тб':(window.uiC||String)('#ec7063','#f0625f')
};
var _taskStagesDraft = {};
var _taskStageEndsDraft = {};
var _taskStageEnabledDraft = {};

function _stageDayShift(ds, delta) {
    if (!ds) return '';
    var d = new Date(ds + 'T00:00:00');
    if (isNaN(d.getTime())) return '';
    d.setDate(d.getDate() + delta);
    var mm = ('0' + (d.getMonth()+1)).slice(-2);
    var dd = ('0' + d.getDate()).slice(-2);
    return d.getFullYear() + '-' + mm + '-' + dd;
}
function _stageEnd(idx) {
    var k = TASK_STAGE_ORDER[idx];
    if (Object.prototype.hasOwnProperty.call(_taskStageEndsDraft, k)) return _taskStageEndsDraft[k] || '';
    if (!_taskStagesDraft[k]) return '';
    for (var j = idx + 1; j < TASK_STAGE_ORDER.length; j++) {
        if (_taskStagesDraft[TASK_STAGE_ORDER[j]]) return _stageDayShift(_taskStagesDraft[TASK_STAGE_ORDER[j]], -1);
    }
    return '';
}
function _taskPocketValue() {
    var sel=$('task_pocket'), inp=$('task_pocket_manual');
    return sel && sel.value==='__manual__' ? (inp ? inp.value.trim() : '') : (sel ? sel.value.trim() : '');
}
function _pocketManualToggle(){
    var sel=$('task_pocket'),inp=$('task_pocket_manual');
    if(inp && sel){inp.hidden=sel.value!=='__manual__'; inp.disabled=sel.disabled;}
    var hint=$('taskPocketHint');
    if(hint)hint.textContent=sel && sel.value==='__manual__' ? '⚠ Ручное название не добавляется в справочник.' : 'Карман необязателен. Выберите из справочника направления или введите название вручную.';
}
function _fillPocketOptions(){
    var sel=$('task_pocket'); if(!sel || sel.tagName!=='SELECT')return;
    var dir=$('task_type') ? $('task_type').value : '', cur=sel.getAttribute('data-cur');
    if(cur===null)cur=_taskPocketValue();
    var year=(($('task_start_date') && $('task_start_date').value)||'').slice(0,4)||String(new Date().getFullYear());
    var list=window.trkPocketsFor ? window.trkPocketsFor(dir,year) : (window.__trkPocketList||state.pockets||[]).filter(function(p){return p.direction===dir && p.is_active;});
    var h='<option value="">— вне кармана —</option>',found=!cur;
    list.forEach(function(p){if(p.name===cur)found=true;h+='<option value="'+escapeHtml(p.name)+'">'+escapeHtml(p.name)+'</option>';});
    h+='<option value="__manual__">✎ Ввести название вручную ⚠</option>';sel.innerHTML=h;
    sel.value=found?cur:'__manual__';
    var inp=$('task_pocket_manual');if(inp)inp.value=found?'':cur;
    sel.removeAttribute('data-cur');sel.disabled=!!($('task_type') && $('task_type').disabled);_pocketManualToggle();if(window.trkSyncDirBtn)trkSyncDirBtn();
}
window.trkFillPocketOptions=_fillPocketOptions;

/* p59: направления задач К, Р, КР, РК (первая буква — лидер) или пусто */
var TRK_DIR_SHORT = { 'корпоративная': 'К', 'розничная': 'Р', 'КР': 'КР', 'РК': 'РК' };
function trkDirShort(tt) { return TRK_DIR_SHORT[tt || ''] || ''; }
function trkDirsOf(tt) {
    if (tt === 'КР') return ['корпоративная', 'розничная'];
    if (tt === 'РК') return ['розничная', 'корпоративная'];
    return (tt === 'корпоративная' || tt === 'розничная') ? [tt] : [];
}
function trkDirLabel(tt) {
    return { 'корпоративная': 'Корпоративное', 'розничная': 'Розничное', 'КР': 'КР · лидер корпоративное', 'РК': 'РК · лидер розничное' }[tt || ''] || '— не указано —';
}
window.trkDirShort = trkDirShort; window.trkDirsOf = trkDirsOf; window.trkDirLabel = trkDirLabel;
function _trkDirModal(html, onReady) {
    var ov = document.createElement('div');
    ov.className = 'trk-dir-ov'; ov.setAttribute('role', 'dialog'); ov.setAttribute('aria-modal', 'true');
    ov.innerHTML = '<div class="trk-dir-box">' + html + '</div>';
    document.body.appendChild(ov);
    onReady(ov, function() { ov.remove(); });
    var f = ov.querySelector('input,button'); if (f) f.focus();
    return ov;
}
function _trkDirConfirm(text) {
    return new Promise(function(res) {
        _trkDirModal('<div class="trk-dir-t">Подтверждение</div><div class="trk-dir-msg">' + escapeHtml(text) + '</div>'
            + '<div class="trk-dir-bar"><button type="button" class="btn btn-primary" data-v="1">Да</button><button type="button" class="btn" data-v="0">Отмена</button></div>',
            function(ov, close) {
                ov.addEventListener('click', function(e) { var b = e.target.closest('[data-v]'); if (b) { close(); res(b.getAttribute('data-v') === '1'); } });
                ov.addEventListener('keydown', function(e) { if (e.key === 'Escape') { e.stopPropagation(); close(); res(false); } });
            });
    });
}
function _trkDirLeader(cur) {
    return new Promise(function(res) {
        _trkDirModal('<div class="trk-dir-t">Лидирующее направление</div><div class="trk-dir-msg">Выбраны оба направления. Укажите лидирующее (ровно одно):</div>'
            + '<div class="trk-dir-bar trk-dir-lead"><button type="button" class="btn' + (cur === 'КР' ? ' btn-primary' : '') + '" data-v="КР">🏢 Корпоративное → КР</button>'
            + '<button type="button" class="btn' + (cur === 'РК' ? ' btn-primary' : '') + '" data-v="РК">👥 Розничное → РК</button></div>'
            + '<div class="trk-dir-bar"><button type="button" class="btn trk-dir-cancel" data-v="">Отмена</button></div>',
            function(ov, close) {
                ov.addEventListener('click', function(e) { var b = e.target.closest('[data-v]'); if (b) { close(); res(b.getAttribute('data-v') || null); } });
                ov.addEventListener('keydown', function(e) { if (e.key === 'Escape') { e.stopPropagation(); close(); res(null); } });
            });
    });
}
/* Выбор направления как фильтр Excel: чекбоксы «Корпоративное / Розничное»; 0 или 2 — подтверждение, 2 — выбор лидера.
   Promise -> новое значение task_type ('' | 'корпоративная' | 'розничная' | 'КР' | 'РК') или null (отмена). */
function trkPickDirection(cur, anchor) {
    var ds = trkDirsOf(cur);
    return new Promise(function(res) {
        _trkDirModal('<div class="trk-dir-t">🧭 Направление</div>'
            + '<label class="trk-dir-opt"><input type="checkbox" data-d="корпоративная"' + (ds.indexOf('корпоративная') > -1 ? ' checked' : '') + '> 🏢 Корпоративное</label>'
            + '<label class="trk-dir-opt"><input type="checkbox" data-d="розничная"' + (ds.indexOf('розничная') > -1 ? ' checked' : '') + '> 👥 Розничное</label>'
            + '<div class="trk-dir-bar"><button type="button" class="btn btn-primary" data-ok="1">Готово</button><button type="button" class="btn" data-ok="0">Отмена</button></div>',
            function(ov, close) {
                function done(v) { close(); res(v); }
                ov.addEventListener('keydown', function(e) { if (e.key === 'Escape') { e.stopPropagation(); done(null); } });
                ov.addEventListener('click', function(e) {
                    var b = e.target.closest('[data-ok]'); if (!b) return;
                    if (b.getAttribute('data-ok') !== '1') return done(null);
                    var sel = [].slice.call(ov.querySelectorAll('input[data-d]:checked')).map(function(i) { return i.getAttribute('data-d'); });
                    if (sel.length === 1) return done(sel[0]);
                    close();
                    if (!sel.length) { _trkDirConfirm('Вы уверены, что не хотите выбирать ни одного направления? Задача без направления не даёт нагрузки ТБ.').then(function(ok) { res(ok ? '' : null); }); return; }
                    _trkDirConfirm('Вы уверены, что хотите выбрать оба направления?').then(function(ok) {
                        if (!ok) return res(null);
                        _trkDirLeader(cur).then(res);
                    });
                });
            });
    });
}
window.trkPickDirection = trkPickDirection; window.trkDirConfirm = _trkDirConfirm;
function trkSyncDirBtn() {
    var s = $('task_type'), b = $('task_type_btn'); if (!s || !b) return;
    b.textContent = trkDirLabel(s.value); b.disabled = !!s.disabled;
    b.classList.toggle('trk-dir-empty', !s.value);
}
window.trkSyncDirBtn = trkSyncDirBtn;
document.addEventListener('click', function(e) {
    var b = e.target.closest && e.target.closest('#task_type_btn'); if (!b || b.disabled) return;
    var s = $('task_type'); if (!s) return;
    trkPickDirection(s.value, b).then(function(v) {
        if (v === null || v === undefined || v === s.value) { b.focus(); return; }
        s.value = v; s.dispatchEvent(new Event('change', { bubbles: true })); trkSyncDirBtn(); b.focus();
    });
});

document.addEventListener('change',function(e){
 if(!e.target)return;
 if(e.target.id==='task_pocket'){_pocketManualToggle();return;}
 if(e.target.id==='task_start_date'){_fillPocketOptions();return;}
 if(e.target.id==='task_type'){var s=$('task_pocket');if(s)s.setAttribute('data-cur','');_fillPocketOptions();}
});
document.addEventListener('click',function(e){var b=e.target.closest && e.target.closest('#mapPocketsBtn');if(b && window.trkOpenPockets)window.trkOpenPockets({});});
document.addEventListener('trk:pockets-changed',function(){if(window.__trkRefreshAll)window.__trkRefreshAll();});

// Нижняя граница для начала этапа idx: начало ближайшего ЗАПОЛНЕННОГО
// предыдущего этапа (этап не может идти раньше предшественника),
// иначе — дата начала задачи.
function _stageMinStart(idx) {
    for (var j = idx - 1; j >= 0; j--) {
        if (_taskStagesDraft[TASK_STAGE_ORDER[j]]) {
            return _taskStagesDraft[TASK_STAGE_ORDER[j]];  // v1.25: этап может длиться 0 дней
        }
    }
    var sd = $('task_start_date') ? $('task_start_date').value.trim() : '';
    return sd || '';
}
// Верхняя граница для начала этапа idx: начало ближайшего ЗАПОЛНЕННОГО
// следующего этапа минус 1 день (нельзя наехать), иначе — дедлайн задачи.
function _stageMaxStart(idx) {
    for (var j = idx + 1; j < TASK_STAGE_ORDER.length; j++) {
        if (_taskStagesDraft[TASK_STAGE_ORDER[j]]) {
            return _taskStagesDraft[TASK_STAGE_ORDER[j]];  // v1.25: 0 дней — начало = начало следующего
        }
    }
    return '';
}
// Проверка пересечений/нарушения порядка по текущему черновику.
// Возвращает массив индексов конфликтных этапов (пусто = всё ок).
function _taskStagesConflicts() {
    var bad = {};
    var prevIdx = -1;
    for (var i = 0; i < TASK_STAGE_ORDER.length; i++) {
        var s = _taskStagesDraft[TASK_STAGE_ORDER[i]];
        if (!s) continue;
        if (prevIdx >= 0) {
            var ps = _taskStagesDraft[TASK_STAGE_ORDER[prevIdx]];
            // следующий заполненный этап обязан начинаться ПОЗЖE предыдущего
            if (s < ps) { bad[i] = 1; bad[prevIdx] = 1; }  // v1.25: равные даты — этап 0 дней
        }
        prevIdx = i;
    }
    return Object.keys(bad).map(function(k){ return parseInt(k,10); });
}
function renderTaskStages() {
    var box = $('taskStagesList');
    if (!box) return;
    var conflicts = {};
    _taskStagesConflicts().forEach(function(i){ conflicts[i] = 1; });
    var html = '';
    TASK_STAGE_ORDER.forEach(function(key, idx) {
        var start = _taskStagesDraft[key] || '';
        var end = _stageEnd(idx);
        var col = TASK_STAGE_COLORS[key] || (window.uiC||String)('#888','#a0a0a0');
        var isLast = (idx === TASK_STAGE_ORDER.length - 1);
        var minS = _stageMinStart(idx);
        var maxS = _stageMaxStart(idx);
        var minAttr = minS ? ' min="' + minS + '"' : '';
        var maxAttr = maxS ? ' max="' + maxS + '"' : '';
        var rowCls = 'task-stage-row' + (conflicts[idx] ? ' task-stage-conflict' : '');
        var checked = (_taskStageEnabledDraft[key] != null ? _taskStageEnabledDraft[key] : !!(start || end)) ? ' checked' : ''; // default проверка_нжя
        html += '<div class="' + rowCls + '">';
        html +=   '<label class="task-stage-check"><input type="checkbox" class="task-stage-active" data-stage="' + key + '"' + checked + '></label>';
        html +=   '<span class="task-stage-chip" style="background:' + col + '"></span>';
        html +=   '<span class="task-stage-name">' + escapeHtml(TASK_STAGE_LABELS[key] || key) + '</span>';
        html +=   '<label class="task-stage-f">\u043d\u0430\u0447. <input type="date" class="task-stage-start" data-stage="' + key + '" data-stage-idx="' + idx + '" value="' + start + '"' + minAttr + maxAttr + '></label>';
        var endMin = start ? ' min="' + _stageDayShift(start, -1) + '"' : '';
        var endMax = '';
        html +=   '<label class="task-stage-f">\u043a\u043e\u043d. <input type="date" class="task-stage-end" data-stage-idx="' + idx + '" value="' + end + '"' + (endMin + endMax) + '></label>';
        if (start && end && end < start) html += '<span class="task-stage-zero" title="Этап длительностью 0 дней: на нагрузку не влияет">0 дн.</span>';
        html += '</div>';
    });
    box.innerHTML = html;
    box.querySelectorAll('.task-stage-active').forEach(function(cb) {
        var row = cb.closest('.task-stage-row');
        if (!cb.checked) row.classList.add('task-stage-disabled');
        cb.addEventListener('change', function() {
            var key = this.getAttribute('data-stage');
            _taskStageEnabledDraft[key] = this.checked;
            if (this.checked) {
                // Инициализация при включении (базовая заглушка, чтобы появился start, если пусто)
                _taskStageEndsDraft[key] = _taskStageEndsDraft[key] || ''; // dates stay explicit
            } else {
                _taskStagesDraft[key] = ''; _taskStageEndsDraft[key] = ''; // отключаем этап = нет старта
            }
            renderTaskStages();
        });
    });
    box.querySelectorAll('.task-stage-start').forEach(function(inp){
        inp.addEventListener('change', function(){
            var key = this.getAttribute('data-stage');
            var idx = parseInt(this.getAttribute('data-stage-idx'), 10);
            var val = this.value || '';
            // клип-защита от ручного ввода мимо границ календаря
            if (val) {
                var lo = _stageMinStart(idx), hi = _stageMaxStart(idx);
                if (lo && val < lo) val = lo;
                if (hi && val > hi) val = hi;
            }
            _taskStagesDraft[key] = val;
            renderTaskStages();
        });
    });
    box.querySelectorAll('.task-stage-end').forEach(function(inp){
        inp.addEventListener('change', function(){
            var idx = parseInt(this.getAttribute('data-stage-idx'), 10);
            _taskStageEndsDraft[TASK_STAGE_ORDER[idx]] = this.value || '';
            renderTaskStages();
        });
    });
}

function openTaskKindChooser() {
    if (!(state.currentUser && /^(admin|superadmin)$/.test(state.currentUser.role))) { notify('Создание задач доступно только администратору', 'error'); return; }
    var m = $('taskKindModal'); if (!m) return;
    var main = m.querySelector('.task-kind-choices'), sub = $('taskKindOtherBox');
    if (main) main.style.display = 'flex';
    if (sub) sub.style.display = 'none';
    m.classList.add('active');
}
/* ---- Ретро-данные: предупреждение при правке прошлых дат ---- */
window.trkRetroConfirm = function(dates) {
    var today = (state && state.today) || todayISO();
    var past = (dates || []).filter(function(d) { return d && String(d).slice(0, 10) < today; });
    if (!past.length) return true;
    return window.confirm('В проверках не предусмотрена правка ретро-данных. Уверены, что хотите продолжить?');
};
/* Даты, которые меняются при сохранении (и старое, и новое значение) */
window.trkChangedDates = function(orig, next) {
    var out = [];
    function cmp(a, b) { a = a || ''; b = b || ''; if (a !== b) { if (a) out.push(a); if (b) out.push(b); } }
    orig = orig || {};
    cmp(orig.start_date, next.start_date);
    cmp(orig.deadline, next.deadline);
    var os = {};
    (Array.isArray(orig.stages) ? orig.stages : []).forEach(function(x) { if (x && x.key) os[x.key] = x.start || ''; });
    if (orig.stages && !Array.isArray(orig.stages)) os = orig.stages;
    var ns = next.stages || {};
    if (Array.isArray(ns)) { var o2 = {}; ns.forEach(function(x) { if (x && x.key) o2[x.key] = x.start || ''; }); ns = o2; }
    Object.keys(Object.assign({}, os, ns)).forEach(function(k) { var n=ns[k], oe=(orig.stages||[]).find(function(st){return st.key===k;}); cmp(os[k], n && typeof n === 'object' ? n.start : n); if(n && typeof n==='object') cmp(oe ? oe.end : orig['stage_'+k+'_end'], n.end); });
    var op = JSON.stringify(_trkTaskPeriods(orig)), np = JSON.stringify(next.periods || []);
    if (next.periods && op !== np) {
        _trkTaskPeriods(orig).concat(next.periods).forEach(function(p) { out.push(p.start); out.push(p.end); });
    }
    if (!orig.id) {  // новая задача: любые даты в прошлом
        out = [next.start_date, next.deadline]; Object.keys(ns).forEach(function(k){var n=ns[k];out.push(n && typeof n==='object' ? n.start : n);if(n && typeof n==='object')out.push(n.end);});
        (next.periods || []).forEach(function(p) { out.push(p.start); });
    }
    return out;
};
function _trkTaskPeriods(t) {
    if (!t) return [];
    if (Array.isArray(t.periods)) return t.periods;
    try { var v = JSON.parse(t.periods_json || '[]'); return Array.isArray(v) ? v : []; } catch (e) { return []; }
}
window._trkTaskPeriods = _trkTaskPeriods;
window.openTaskKindChooser = function() { return openTaskKindChooser(); };
window.__trkPeriodsApi = { get: function() { return _taskPeriodsDraft; }, set: function(v) { _taskPeriodsDraft = v; renderTaskPeriods(); } };
window.__trkOpenTaskModal = function(t, k) { return openTaskModal(t, k); };
/* ---- «Другое»: подвиды и периоды ---- */
var _taskPeriodsDraft = [];
var TRK_OTHER_SUB = { audit_extra: '🧩 Доп. задача в проверке', ck: '🎯 Задача по ЦК', other: '📌 Другое' };
function renderTaskPeriods() {
    var box = $('taskPeriodsList'); if (!box) return;
    if (!_taskPeriodsDraft.length) _taskPeriodsDraft = [{ start: '', end: '' }];
    box.innerHTML = _taskPeriodsDraft.map(function(p, i) {
        return '<div class="tk-period-row" data-i="' + i + '">'
            + '<span class="tk-period-n">' + (i + 1) + '</span>'
            + '<input type="date" data-k="start" value="' + escapeHtml(p.start || '') + '">'
            + '<span class="tk-period-dash">—</span>'
            + '<input type="date" data-k="end" value="' + escapeHtml(p.end || '') + '">'
            + (_taskPeriodsDraft.length > 1 ? '<button type="button" class="tk-period-del" title="Удалить период">✕</button>' : '')
            + '</div>';
    }).join('');
    box.querySelectorAll('input').forEach(function(inp) {
        inp.addEventListener('change', function() {
            var i = +this.closest('.tk-period-row').getAttribute('data-i');
            _taskPeriodsDraft[i][this.getAttribute('data-k')] = this.value;
        });
    });
    box.querySelectorAll('.tk-period-del').forEach(function(b) {
        b.addEventListener('click', function() {
            _taskPeriodsDraft.splice(+this.closest('.tk-period-row').getAttribute('data-i'), 1);
            renderTaskPeriods();
        });
    });
}
function _collectTaskPeriods() {
    var out = [], err = '';
    _taskPeriodsDraft.forEach(function(p, i) {
        if (!p.start && !p.end) return;
        var a = p.start || p.end, b = p.end || p.start;
        if (b < a) err = 'Период ' + (i + 1) + ': конец раньше начала';
        out.push({ start: a, end: b });
    });
    out.sort(function(x, y) { return x.start < y.start ? -1 : 1; });
    for (var i = 1; i < out.length; i++) if (out[i].start <= out[i - 1].end) err = 'Периоды пересекаются';
    return { periods: out, error: err };
}
function _applyOtherSubUI(sub, parentId) {
    var hs = $('task_other_subkind'); if (hs) hs.value = sub || '';
    var hp = $('task_parent_id'); if (hp) hp.value = parentId || '';
    var info = $('taskOtherInfo');
    if (info) {
        var par = parentId ? (state.tasks || []).find(function(x) { return x.id === parentId; }) : null;
        info.innerHTML = '<b>' + escapeHtml(TRK_OTHER_SUB[sub] || TRK_OTHER_SUB.other) + '</b>'
            + (sub === 'audit_extra' ? ' · проверка: <b>' + escapeHtml(par ? par.name : '— не выбрана —') + '</b>'
              + '<br><span class="assignees-hint">Нагрузка добавляется банкам проверки (можно оставить часть банков). Этапов нет — нагрузку в неделю задаёт пользователь.</span>' : '');
    }
}
/* Показ/скрытие полей карточки по виду задачи: 'audit' | 'other'. */
function applyTaskKindUI(kind) {
    var isOther = (kind === 'other');
    var _tm = document.getElementById('taskModal'); if (_tm) _tm.classList.toggle('tk-kind-other', isOther);
    document.querySelectorAll('#taskModal .tk-audit-only').forEach(function(el) {
        el.style.display = isOther ? 'none' : '';
    });
    document.querySelectorAll('#taskModal .tk-other-only').forEach(function(el) {
        el.style.display = isOther ? '' : 'none';
    });
    /* Straховка от кеша/рассинхрона разметки: для 'other' принудительно
       прячем и обнуляем поля, которых у этого вида задач нет -
       срочность, тип задачи, карман. */
    ['task_start_date', 'task_deadline'].forEach(function(id) {
        var el = document.getElementById(id), w = el && el.closest('.form-group');
        if (w) w.style.display = isOther ? 'none' : '';
    });
    var hideById = ['task_is_urgent'];
    hideById.forEach(function(id) {
        var el = document.getElementById(id);
        if (!el) return;
        var wrap = el.closest('.form-row') || el.closest('.task-urgent-row') || el.closest('.form-group');
        if (wrap) wrap.style.display = isOther ? 'none' : '';
        if (isOther) {
            if (el.type === 'checkbox') el.checked = false;
            else el.value = '';
        }
    });
}
/* Открывает карточку проверки по id (сводка, колокольчик). Окно «Карточка (статистика)» больше не используется. */
window.openTaskModal = function(t, k) { return openTaskModal(t, k); };
window.trkOpenTaskById = function(id) {
    var t = (state.tasks || []).find(function(x) { return String(x.id) === String(id); });
    if (!t) { notify('Задача не найдена', 'error'); return; }

    trkOpenTaskSmart(t);
};
function openTaskModal(task, forceKind) {
    task = task || null;
    var kind = forceKind || (task && task.task_kind) || 'audit';
    if (kind !== 'other') kind = 'audit';
    var _kindEl = $('task_kind'); if (_kindEl) _kindEl.value = kind;
    var titleTxt = task
        ? (kind === 'other' ? 'Редактировать задачу' : 'Карточка аудиторской проверки')
        : (kind === 'other' ? 'Новая задача' : 'Карточка аудиторской проверки');
    var t = $('taskModalTitle'); if (t) t.textContent = titleTxt;
    var g = function(id, v) { var el = $(id); if (el) el.value = v; };
    g('task_id', task ? task.id : '');
    g('task_load_coef', (task && task.load_coef) ? task.load_coef : '');
    window.__taskBankLoadsDraft = Object.assign({}, (task && task.bank_loads) || {});
    window.__taskBankLoadsOpen = Object.keys(window.__taskBankLoadsDraft).length > 0;
    setTimeout(renderTaskBankLoads, 0);
    applyTaskKindUI(kind);
    var iconVal = window.trkQuarterValue(task && task.icon);
    window.trkEnsureQuarterOption(iconVal);
    g('task_icon', iconVal);
    var prev = $('taskIconPreview'); if (prev) prev.textContent = iconVal;
    g('task_name', task ? task.name : '');
    g('task_km', (task && task.km) || '');
    /* Тип определяется автоматически из вида задачи + подвида (тот же словарь, что на сервере) */
    (function() {
        var at = (task && task.audit_type) || '';
        if (!at) {
            var kk = $('task_kind') ? ($('task_kind').value || 'audit') : 'audit';
            var sk = $('task_other_subkind') ? $('task_other_subkind').value : '';
            var SQ = { audit: 'АП', audit_extra: 'Доп. активность в рамках кармана', ck: 'ЦК', other: 'Прочее' };
            at = kk === 'audit' ? 'АП' : (SQ[sk] || 'Прочее');
        }
        g('task_audit_type', at);
    })();
    g('task_final_doc_no', (task && task.final_doc_no) || '');
    g('task_status', (task && task.status) || 'planning');
    g('task_other_status', trkOtherStatus(task));
    g('task_start_date', (task && task.start_date) || '');
    g('task_deadline', (task && task.deadline) || '');
    g('task_completed_at', (task && task.completed_at) || '');
    g('task_folder', (task && task.folder) || '');
    g('task_order_ref', (task && task.order_ref) || '');
    trkSyncCuratorOptions($('task_curator'));
    g('task_curator', (task && task.curator) || '');
    var _curEl0 = $('task_curator');
    if (_curEl0) _curEl0.classList.remove('lead-invalid');
    if (typeof window.__trkFillTaskModalAll === 'function' && (!task || !task.id)) {
        try { window.__trkFillTaskModalAll(task || { status: 'planning', curator: '' }); } catch (e) {}
    }
    // PATCH v1.0.18: чекбокс «очень срочная»
    var _urgCb = $('task_is_urgent');
    if (_urgCb) _urgCb.checked = !!(task && task.is_urgent);
    // PATCH v1.0.19: список ссылок
    _taskLinksDraft = (task && Array.isArray(task.links)) ? task.links.slice() : [];
    renderTaskLinksDraft();
    // PATCH v1.0.32: список приказов
    _taskOrdersDraft = (task && Array.isArray(task.orders)) ? task.orders.slice() : [];
    renderTaskOrdersDraft();
    // PATCH tasks-stages: тип задачи, карман, этапы
    g('task_type', (task && task.task_type) || '');
    if (window.trkSyncDirBtn) trkSyncDirBtn();
    var _pkSel = $('task_pocket'); if (_pkSel) _pkSel.setAttribute('data-cur', (task && task.pocket) || '');
    _fillPocketOptions();
    _taskStagesDraft = {};
    _taskStageEndsDraft = {};
    _taskStageEnabledDraft = {};
    if (task && Array.isArray(task.stages)) {
        task.stages.forEach(function(s){
            if (s && s.key) { _taskStagesDraft[s.key] = s.start || ''; _taskStageEndsDraft[s.key] = s.end || ''; _taskStageEnabledDraft[s.key] = !!(s.start || s.end); }
        });
    } else if (task) {
        TASK_STAGE_ORDER.forEach(function(k){
            var v = task['stage_' + k + '_start'];
            if (v) _taskStagesDraft[k] = v;
            var e = task['stage_' + k + '_end'];
            if (e != null) _taskStageEndsDraft[k] = e;
        });
    }
    renderTaskStages();

    _tagDraft = (task && task.tags) ? task.tags.slice() : [];
    var ti = $('task_tags_input'); if (ti) ti.value = '';
    renderTagPills();

    var depIds = (task && task.department_ids) ? task.department_ids.slice() : [];
    renderTaskDepartmentsList(depIds);
    renderAssigneesList((task && task.assignees) || [], depIds);
    // PATCH tasks-lead: руководитель проверки
    renderTaskLead((task && task.lead_department) || '', (task && task.lead_employee) || '');
    syncTaskCompletedAt();
    if (kind === 'other') {
        var _pre = window.__trkOtherPreset || null; window.__trkOtherPreset = null;
        var _sub = (task && task.other_subkind) || (_pre && _pre.sub) || 'other';
        var _par = (task && task.parent_task_id) || (_pre && _pre.parent) || '';
        _applyOtherSubUI(_sub, _par);
        _taskPeriodsDraft = _trkTaskPeriods(task).map(function(x) { return { start: x.start, end: x.end }; });
        if (!_taskPeriodsDraft.length && task && (task.start_date || task.deadline)) _taskPeriodsDraft = [{ start: task.start_date || '', end: task.deadline || '' }];
        renderTaskPeriods();
        if (!task && _sub === 'audit_extra' && _par) {
            var _pt = (state.tasks || []).find(function(x) { return x.id === _par; });
            if (_pt) {
                renderTaskDepartmentsList((_pt.department_ids || []).slice());
                renderAssigneesList([], (_pt.department_ids || []).slice());
                g('task_curator', _pt.curator || '');
                var _nm = $('task_name'); if (_nm && !_nm.value) _nm.value = 'Доп. задача: ' + _pt.name;
            }
        }
        var _ttl = $('taskModalTitle');
        if (_ttl && !task) _ttl.textContent = 'Новая задача · ' + (TRK_OTHER_SUB[_sub] || '').replace(/^\S+\s/, '');
    } else { _applyOtherSubUI('', ''); }
    var m = $('taskModal'); if (m) m.classList.add('active');
    setTimeout(function() { var n = $('task_name'); if (n) n.focus(); }, 50);
    if (typeof window.trkApplyTaskLockState === 'function') window.trkApplyTaskLockState(task);
}
/* PATCH task-summary: клик по проверке. «Планирование» (и новая) — сразу карточка редактирования,
   иначе — краткая сводка с карандашом. Полное редактирование вне «Планирования» — только админ. */
window.__trkTaskEditOverride = '';
function _tsumIsAdmin() {
    return !!(state.currentUser && /^(admin|superadmin)$/.test(state.currentUser.role));
}
function trkOpenTaskSmart(task) {
    window.__trkTaskEditOverride = '';
    var _adm = !!(state.currentUser && /^(admin|superadmin)$/.test(state.currentUser.role));
    if (!_adm) { if (task && task.id) openTaskSummary(task); else notify('Создание задач доступно только администратору', 'error'); return; }
    if (!task || !task.id || !task.status || task.status === 'planning') { openTaskModal(task); return; }
    openTaskSummary(task);
}
window.trkOpenTaskSmart = trkOpenTaskSmart;
function _tsumDate(iso) { return iso ? escapeHtml(formatDateHuman(iso)) : '—'; }
function _tsumAddDays(iso, n) {
    var p = (iso || '').split('-'); if (p.length !== 3) return '';
    var d = new Date(Date.UTC(+p[0], +p[1] - 1, +p[2] + n));
    return d.toISOString().slice(0, 10);
}
function _tsumEmpName(id) {
    var e = (state.employees || []).find(function(x) { return x.id === id; });
    return e ? escName(e.name) + (e.fired ? ' 🚪' : '') : escapeHtml(id || '');
}
function _tsumDepName(id) {
    var d = (state.departments || []).find(function(x) { return x.id === id; });
    return escapeHtml(d ? d.name : (id || ''));
}
function _tsumStages(task) {
    var map = {};
    if (Array.isArray(task.stages)) task.stages.forEach(function(s) { if (s && s.key && s.start) map[s.key] = s.start; });
    else TASK_STAGE_ORDER.forEach(function(k) { var v = task['stage_' + k + '_start']; if (v) map[k] = v; });
    var keys = TASK_STAGE_ORDER.filter(function(k) { return map[k]; });
    return keys.map(function(k, i) {
        var end = (i < keys.length - 1) ? _tsumAddDays(map[keys[i + 1]], -1) : (task.deadline || '');
        return { key: k, start: map[k], end: end };
    });
}
function _tsumRow(label, valueHtml, empty) {
    return '<div class="tsum-row' + (empty ? ' tsum-row--empty' : '') + '"><div class="tsum-lbl">' + label + '</div><div class="tsum-val">' + valueHtml + '</div></div>';
}
function _tsumSyncActions(task) {
    var hasId = !!(task && task.id);
    var isAdmin = _tsumIsAdmin();
    var isActive = !!(task && task.status === 'active');
    var editBtn = $('tsumEditBtn');
    var extBtn = $('tsumExtendBtn');
    var histBtn = $('tsumHistoryBtn');
    if (editBtn) editBtn.style.display = isAdmin ? 'inline-flex' : 'none';
    if (extBtn) {
        extBtn.style.display = hasId ? 'inline-flex' : 'none';
        extBtn.disabled = !isActive;
        extBtn.title = isActive ? 'Продлить проверку' : 'Продлить можно только проверку в статусе «Активна»';
    }
    if (histBtn) {
        histBtn.style.display = hasId ? 'inline-flex' : 'none';
        histBtn.disabled = !hasId;
    }
}
/* Нагрузка банка в задаче «Прочее»: своя (bank_loads) или общая «Нагрузка в неделю». */
function _tsumBankLoad(task, depId) {
    var bl = (task && task.bank_loads) || {};
    var v = bl[depId];
    if (v != null && v !== '' && isFinite(+v)) return +v;
    return task && task.load_coef != null && task.load_coef !== '' ? +task.load_coef : 0;
}
function openTaskSummary(task) {
    var m = $('taskSummaryModal'); if (!m || !task) return;
    m.setAttribute('data-task-id', task.id);
    _tsumSyncActions(task);
    _tsumConfirmShow(false);
    var isAudit = (task.task_kind || 'audit') !== 'other';
    var stLbl = (state.taskStatusLabels && state.taskStatusLabels[task.status]) || task.status || '';
    var q = window.trkQuarterValue ? window.trkQuarterValue(task.icon) : '';
    $('tsumTitle').innerHTML = (q ? '<span class="tsum-quarter tsum-q">' + escapeHtml(q) + '</span>' : '')
        + '<span class="tsum-title-txt">' + escapeHtml(task.name || '—') + '</span>';
    var meta = '<span class="tsum-status tsum-status--' + escapeHtml(task.status || '') + '">' + escapeHtml(stLbl) + '</span>';
    if (task.task_type) meta += '<span class="tsum-pill">' + (task.task_type === 'корпоративная' ? '🏢 ' : task.task_type === 'розничная' ? '👥 ' : '🧭 ')
        + escapeHtml(task.task_type.charAt(0).toUpperCase() + task.task_type.slice(1)) + '</span>';
    if (task.pocket) meta += '<span class="tsum-pill">👝 ' + escapeHtml(task.pocket) + '</span>';
    if (!isAudit) {
        meta += '<span class="tsum-pill tsum-pill--kind" title="Вид задачи">Прочее · ' + escapeHtml((TRK_OTHER_SUB[task.other_subkind] || TRK_OTHER_SUB.other || '').replace(/^\S+\s/, '')) + '</span>';
        var _ptk = task.parent_task_id ? (state.tasks || []).find(function(x) { return x.id === task.parent_task_id; }) : null;
        if (_ptk) meta += '<span class="tsum-pill" title="Проверка, к которой относится задача">🔗 ' + escapeHtml(_ptk.name) + '</span>';
    }
    meta += (task.curator && task.curator !== 'нет')
        ? '<span class="tsum-pill" title="Ответственные">👤 ' + escapeHtml(task.curator) + '</span>'
        : '<span class="tsum-pill tsum-pill--missing" title="Ответственные">👤 ответственные не указаны</span>';
    $('tsumMeta').innerHTML = meta;
    function _sec(title, aside, body, cls) {
        return '<section class="tsum-sec' + (cls ? ' ' + cls : '') + '"><h4><span>' + title + '</span>' + (aside ? '<span class="tsum-sec-aside">' + aside + '</span>' : '') + '</h4>' + body + '</section>';
    }
    function _days(a, b) {
        var pa = (a || '').split('-'), pb = (b || '').split('-');
        if (pa.length !== 3 || pb.length !== 3) return 0;
        return Math.round((Date.UTC(+pb[0], +pb[1] - 1, +pb[2]) - Date.UTC(+pa[0], +pa[1] - 1, +pa[2])) / 864e5) + 1;
    }
    // --- Сроки ---
    var dl = _tsumDate(task.deadline);
    var dTotal = _days(task.start_date, task.deadline);
    var dates = '<div class="tsum-dates-main">🚀 ' + _tsumDate(task.start_date) + ' → ⏰ ' + dl + '</div>';
    if (!isAudit) {
        var _per = (typeof _trkTaskPeriods === 'function' ? _trkTaskPeriods(task) : []) || [];
        dTotal = 0;
        _per.forEach(function(p) { dTotal += Math.max(0, _days(p.start, p.end || p.start)); });
        dates = _per.length
            ? '<div class="tsum-periods">' + _per.map(function(p, i) {
                return '<div class="tsum-period"><span class="tsum-period-n">' + (i + 1) + '</span><b>' + _tsumDate(p.start) + ' — ' + _tsumDate(p.end || p.start) + '</b><span class="tsum-sec-aside">' + Math.max(1, _days(p.start, p.end || p.start)) + ' дн.</span></div>';
            }).join('') + '</div>'
            : '<div class="tsum-missing">периоды не заданы</div>';
    }
    if (isAudit && task.initial_deadline && task.initial_deadline !== task.deadline) dates += '<div class="tsum-initial">изначальный срок: ' + _tsumDate(task.initial_deadline) + '</div>';
    var stg = isAudit ? _tsumStages(task) : [];
    if (stg.length) {
        dates += '<div class="tsum-bar">' + stg.map(function(s) {
            var n = Math.max(1, _days(s.start, s.end || s.start));
            return '<i style="flex:' + n + ';background:' + (TASK_STAGE_COLORS[s.key] || '#999') + '" title="' + escapeHtml(TASK_STAGE_LABELS[s.key] || s.key) + '"></i>';
        }).join('') + '</div><div class="tsum-stl">' + stg.map(function(s) {
            return '<div><em style="background:' + (TASK_STAGE_COLORS[s.key] || '#999') + '"></em><span>' + escapeHtml(TASK_STAGE_LABELS[s.key] || s.key)
                + '</span><b>' + escapeHtml(formatDateShort(s.start)) + '–' + (s.end ? escapeHtml(formatDateShort(s.end)) : '—') + '</b></div>';
        }).join('') + '</div>';
    }
    var left = _sec(isAudit ? '📅 Сроки' : '📅 Периоды', dTotal > 0 ? dTotal + ' дн.' : '', dates);
    // --- Банки и участники ---
    var deps = (task.department_ids || []).slice();
    var asg = (task.assignees || []).slice();
    var shares = task.department_shares || {};
    if (isAudit && task.lead_department && deps.indexOf(task.lead_department) > 0) { deps.splice(deps.indexOf(task.lead_department), 1); deps.unshift(task.lead_department); }
    var empById = {}; (state.employees || []).forEach(function(e) { empById[e.id] = e; });
    var used = {};
    function _ppl(ids) {
        if (!ids.length) return '<span class="tsum-missing">нет участников</span>';
        return ids.map(function(id) { return _tsumEmpName(id) + (isAudit && id === task.lead_employee ? ' 👑' : ''); }).join(', ');
    }
    var rows = deps.map(function(d) {
        var dep = (state.departments || []).find(function(x) { return x.id === d; }) || {};
        var ids = asg.filter(function(a) { return empById[a] && empById[a].department_id === d; });
        ids.forEach(function(a) { used[a] = 1; });
        var sh = (shares[d] != null && shares[d] !== '') ? shares[d] : 100;
        return '<div class="tsum-br"><span class="tsum-bank"><i style="background:' + escapeHtml(dep.color || '#7a9ab5') + '"></i>' + _tsumDepName(d)
            + (isAudit && d === task.lead_department ? ' <span class="tsum-lead-mark" title="Банк-руководитель">👑</span>' : '') + '</span>'
            + '<span class="tsum-ppl">' + _ppl(ids) + '</span>' + (isAudit ? '<span class="tsum-sh">' + escapeHtml(String(sh)) + '%</span>'
                : '<span class="tsum-sh" title="Нагрузка в неделю">⚖ ' + escapeHtml(String(_tsumBankLoad(task, d))) + '</span>') + '</div>';
    });
    var rest = asg.filter(function(a) { return !used[a]; });
    if (rest.length) rows.push('<div class="tsum-br"><span class="tsum-bank tsum-missing">без банка</span><span class="tsum-ppl">' + _ppl(rest) + '</span>' + (isAudit ? '<span class="tsum-sh"></span>' : '') + '</div>');
    var leadAside = isAudit ? '' : (task.load_coef ? '⚖ ' + escapeHtml(String(task.load_coef)) + ' в неделю' : '<span class="tsum-missing">нагрузка не задана</span>');
    if (isAudit) leadAside = task.lead_department
        ? '👑 ' + _tsumDepName(task.lead_department) + (task.lead_employee ? ' · ' + _tsumEmpName(task.lead_employee) : '')
        : '<span class="tsum-missing">руководитель не указан</span>';
    left += _sec('🏦 Банки и участники', leadAside, rows.length ? '<div class="tsum-brs">' + rows.join('') + '</div>' : '<div class="tsum-missing">банки не выбраны</div>');
    // --- Правая колонка ---
    var right = '';
    function _kv(k, v) { return '<dt>' + k + '</dt><dd>' + v + '</dd>'; }
    var none = '<span class="tsum-missing">нет</span>';
    var kv = '';
    if (isAudit) kv += _kv('🔢 КМ', task.km ? escapeHtml(task.km) : '<span class="tsum-missing">не указан</span>');
    if (isAudit) kv += _kv('🏷 Тип', task.audit_type ? escapeHtml(task.audit_type) : '<span class="tsum-missing">не указан</span>');
    if (isAudit) { var _fdn = String(task.final_doc_no || '').trim(); kv += _kv('📎 Итоговый документ', _fdn ? escapeHtml(_fdn) : none); }
    var nOrd = (task.orders || []).length, nLnk = (task.links || []).length;
    kv += _kv('📄 Документы · 🔗 Ссылки', (nOrd || nLnk) ? (nOrd + ' · ' + nLnk) : none);
    var fold = String(task.folder || '').trim();
    kv += _kv('📁 Комментарии', fold ? '<div class="tsum-comments">' + escapeHtml(fold).replace(/\n/g, '<br>') + '</div>' : none);
    right += _sec('📋 Прочее', '', '<dl class="tsum-kv">' + kv + '</dl>');
    var h = '<div class="tsum-grid"><div class="tsum-col">' + left + '</div><div class="tsum-col">' + right + '</div></div>';
    $('tsumBody').innerHTML = h;
    m.classList.add('active');
}
window.openTaskSummary = openTaskSummary;
function _tsumCurrentTask() {
    var m = $('taskSummaryModal'); var id = m && m.getAttribute('data-task-id');
    return (state.tasks || []).find(function(x) { return String(x.id) === String(id); }) || null;
}
function _tsumConfirmShow(on) {
    var cf = $('tsumConfirm'); if (!cf) return;
    var wasActive = cf.classList.contains('active');
    cf.classList.toggle('active', !!on);
    if (!on && wasActive && !arguments[1]) document.dispatchEvent(new CustomEvent('trk:task-edit-cancel'));
    if (document.body) document.body.classList.toggle('tsum-confirm-open', !!on);
    if (on) { var y = $('tsumConfirmYes'); if (y) setTimeout(function() { try { y.focus(); } catch (e) {} }, 0); }
}
var _tsumEditTask = null;
function trkRequestTaskEdit(task) {
    if (!_tsumIsAdmin() || !task || !task.id) return false;
    _tsumEditTask = task;
    if (!task.status || task.status === 'planning') {
        var sm = $('taskSummaryModal'); if (sm) sm.classList.remove('active');
        window.__trkTaskEditOverride = '';
        openTaskModal(task);
    } else {
        _tsumConfirmShow(true);
    }
    return true;
}
window.__trkRequestTaskEdit = trkRequestTaskEdit;
on('tsumEditBtn', 'click', function() { trkRequestTaskEdit(_tsumCurrentTask()); });
on('tsumConfirm', 'click', function(e) { if (e.target === this) _tsumConfirmShow(false); });
document.addEventListener('keydown', function(e) {
    var cf = $('tsumConfirm');
    if (e.key === 'Escape' && cf && cf.classList.contains('active')) { e.stopPropagation(); _tsumConfirmShow(false); }
}, true);
/* PATCH task-history: хронология проверки (статусы, продления, изменения полей) */
var _TH_STATUS = { planning: 'Планирование', approved: 'Утверждена', active: 'Активна', done: 'Завершена', cancelled: 'Отменена', archived: 'Завершена' };
function _thStatus(s) { return (state.taskStatusLabels && state.taskStatusLabels[s]) || _TH_STATUS[s] || s || '—'; }
var _TH_FIELDS = { name: 'Название', status: 'Статус', curator: 'Ответственные', lead_department: 'Банк-руководитель', lead_employee: 'Руководитель (сотрудник)', task_type: 'Направление', pocket: 'Карман', task_kind: 'Вид задачи', icon: 'Завершение', start_date: 'Дата начала', deadline: 'Дедлайн', is_urgent: 'Срочность', load_coef: 'Коэффициент нагрузки', description: 'Описание', km: 'КМ', audit_type: 'Тип', final_doc_name: 'Итоговый документ (файл)', final_doc_no: 'Итоговый документ', department_ids: 'Банки', assignees: 'Участники' };
function _thTs(ts) {
    if (!ts) return '';
    var m = String(ts).match(/^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?/);
    return m ? m[3] + '.' + m[2] + '.' + m[1] + (m[4] ? ' ' + m[4] + ':' + m[5] : '') : escapeHtml(ts);
}
function _thVal(field, v) {
    var EMPTY = '<span class="th-empty">—</span>';
    if (v === null || v === undefined || v === '') return EMPTY;
    if (field === 'status') return escapeHtml(_thStatus(v));
    if (field === 'lead_department') return _tsumDepName(v);
    if (field === 'lead_employee') return _tsumEmpName(v);
    if (field === 'start_date' || field === 'deadline' || field === 'stage') return escapeHtml(formatDateShort(v));
    if (field === 'icon') { var q = window.trkQuarterValue ? window.trkQuarterValue(v) : v; return q ? escapeHtml(q) : EMPTY; }
    if (field === 'is_urgent') return (['1', 'true', 'True'].indexOf(String(v)) >= 0) ? 'да' : 'нет';
    if (field === 'task_kind') return v === 'other' ? 'Другое' : 'Аудиторская проверка';
    if (field === 'curator' && v === 'нет') return EMPTY;
    if (field === 'task_type') return escapeHtml(String(v).charAt(0).toUpperCase() + String(v).slice(1));
    return escapeHtml(String(v));
}
function _thChange(c) {
    if (c.field === 'department_ids' || c.field === 'assignees') {
        var nm = c.field === 'department_ids' ? _tsumDepName : _tsumEmpName;
        var parts = [];
        if ((c.added || []).length) parts.push('добавлено: ' + c.added.map(function(x) { return nm(x); }).join(', '));
        if ((c.removed || []).length) parts.push('удалено: ' + c.removed.map(function(x) { return nm(x); }).join(', '));
        return '<b>' + _TH_FIELDS[c.field] + '</b>: ' + parts.join('; ');
    }
    var label = c.field === 'stage'
        ? 'Этап «' + escapeHtml((typeof TASK_STAGE_LABELS !== 'undefined' && TASK_STAGE_LABELS[c.stage]) || c.stage) + '»'
        : escapeHtml(_TH_FIELDS[c.field] || c.field);
    if (c.field === 'description') return '<b>' + label + '</b> изменено';
    return '<b>' + label + '</b>: ' + _thVal(c.field, c.from) + ' → ' + _thVal(c.field, c.to);
}
function _thEvent(e) {
    var d = e.details || {}, icon = '✏️', title = 'Изменена карточка', lines = [], cls = '';
    if (e.kind === 'create') {
        icon = '🆕'; title = 'Проверка создана'; cls = 'th-create';
        if (d.status) lines.push('Статус: ' + _thVal('status', d.status));
        if (d.inferred) lines.push('<span class="th-empty">время из карточки, автор не записан</span>');
    } else if (e.kind === 'extend') {
        icon = '⏳'; title = 'Продление на ' + (parseInt(d.days, 10) || 0) + ' дн.'; cls = 'th-extend';
        lines.push('Дедлайн: ' + _thVal('deadline', d.prev_deadline) + ' → ' + _thVal('deadline', d.new_deadline));
        if (d.comment) lines.push('Комментарий: ' + escapeHtml(d.comment));
    } else if (e.kind === 'task_auto_activate') {
        icon = '▶️'; title = 'Автоматически переведена в «' + escapeHtml(_thStatus('active')) + '»'; cls = 'th-status';
        lines.push('наступила дата начала');
    } else if (e.kind === 'load_override') {
        icon = '✎'; title = 'Нагрузка задана вручную («Текущая загрузка»)'; cls = 'th-extend';
        (d.items || []).forEach(function(it) {
            var fmt = function(v) { return v == null ? 'расчёт' : String(v).replace('.', ','); };
            lines.push(escapeHtml(it.bank_name || it.bank || '') + ', неделя с ' + _thVal('deadline', it.week) + ': ' + fmt(it.from) + ' → ' + fmt(it.to));
        });
    } else if (e.kind === 'merge') {
        icon = '🔗'; title = 'Объединена с другими задачами';
        if ((d.merged_ids || []).length) lines.push('Присоединено задач: ' + d.merged_ids.length);
    } else if (e.kind === 'update' && d.action === 'auto_reopen') {
        icon = '🔄'; title = 'Автоматически возвращена в «' + escapeHtml(_thStatus('active')) + '»'; cls = 'th-status';
        lines.push('исполнитель отменил закрытие');
    } else if (e.kind === 'update') {
        var ch = d.changes;
        if (!Array.isArray(ch)) lines.push('<span class="th-empty">подробности изменений не сохранялись</span>');
        else if (!ch.length) return '';
        else {
            var st = ch.filter(function(c) { return c.field === 'status'; })[0];
            if (st) {
                var ST_ICON = { approved: '✅', active: '▶️', done: '🏁', cancelled: '⛔', planning: '📝' };
                icon = ST_ICON[st.to] || '🔁'; title = 'Статус: ' + escapeHtml(_thStatus(st.to)); cls = 'th-status';
            }
            ch.forEach(function(c) { lines.push(_thChange(c)); });
        }
    } else {
        title = escapeHtml(e.kind || 'событие');
    }
    return '<li class="th-item ' + cls + '"><div class="th-dot">' + icon + '</div><div class="th-main">'
        + '<div class="th-head"><span class="th-title">' + title + '</span><span class="th-ts">' + _thTs(e.ts) + (e.who ? ' · ' + escapeHtml(e.who) : '') + '</span></div>'
        + (lines.length ? '<ul class="th-lines">' + lines.map(function(l) { return '<li>' + l + '</li>'; }).join('') + '</ul>' : '')
        + '</div></li>';
}
function loadTaskDateHistory(taskId) {
    if (!taskId) return;
    var body = $('taskDatesBody'), m = $('taskDatesModal');
    if (!body || !m) return;
    body.innerHTML = '<div class="assignees-hint">Загрузка…</div>';
    m.setAttribute('data-task-id', taskId);
    m.classList.add('active');
    fetch('/api/tracker/task/history?id=' + encodeURIComponent(taskId), { credentials: 'same-origin' })
        .then(function(r) { return r.json(); })
        .then(function(d) {
            if (!d || !d.success) {
                body.innerHTML = '<div class="assignees-hint">Не удалось загрузить историю' + (d && d.error ? ': ' + escapeHtml(d.error) : '') + '</div>';
                return;
            }
            var t = d.task || {};
            var head = '<div class="th-summary"><b>' + escapeHtml(t.name || '') + '</b><div>🚀 ' + _thVal('start_date', t.start_date) + ' → ⏰ ' + _thVal('deadline', t.deadline)
                + (t.initial_deadline && t.initial_deadline !== t.deadline ? ' <span class="th-empty">(изначально ' + _thVal('deadline', t.initial_deadline) + ')</span>' : '')
                + '</div></div>';
            var items = (d.events || []).map(_thEvent).filter(Boolean);
            body.innerHTML = head + (items.length ? '<ol class="th-list">' + items.join('') + '</ol>' : '<div class="assignees-hint">Событий пока нет.</div>');
        })
        .catch(function() { body.innerHTML = '<div class="assignees-hint">Ошибка сети при загрузке истории</div>'; });
}
window.loadTaskDateHistory = loadTaskDateHistory;
window.trkApiJson = apiJson;
window.trkNotify = notify;
/* Сообщение по центру экрана (поверх всех окон), исчезает само или по клику */
window.trkShowCenterMsg = function(text, ms) {
    var el = document.getElementById('trkCenterMsg');
    if (!el) {
        el = document.createElement('div');
        el.id = 'trkCenterMsg'; el.className = 'trk-center-msg'; el.setAttribute('role', 'status');
        el.addEventListener('click', function() { el.classList.remove('active'); });
        document.body.appendChild(el);
    }
    el.innerHTML = '<div class="trk-center-msg-box">' + escapeHtml(text) + '</div>';
    el.classList.add('active');
    clearTimeout(window.__trkCenterMsgT);
    window.__trkCenterMsgT = setTimeout(function() { el.classList.remove('active'); }, ms || 2200);
};
window.trkReopenTaskSummary = function(id) {
    var t = (state.tasks || []).find(function(x) { return String(x.id) === String(id); });
    if (t) openTaskSummary(t);
};
on('tsumHistoryBtn', 'click', function() {
    var t = _tsumCurrentTask();
    if (!t || !t.id) return;
    if (typeof loadTaskDateHistory === 'function') loadTaskDateHistory(t.id);
});
on('tsumExtendBtn', 'click', function() {
    var t = _tsumCurrentTask();
    if (!t || !t.id || t.status !== 'active') return;
    var em = $('extendTaskModal');
    if (em) em.setAttribute('data-task-id', t.id);
    var days = $('extendDays'); if (days) days.value = 7;
    var comment = $('extendComment'); if (comment) comment.value = '';
    if (typeof openModal === 'function') openModal('extendTaskModal');
    else if (em) em.classList.add('active');
    if (document && document.body) document.body.classList.add('trk-side-panel-open');
});
on('tsumConfirmNo', 'click', function() { _tsumConfirmShow(false); });
on('tsumConfirmYes', 'click', function() {
    var t = _tsumEditTask;
    _tsumConfirmShow(false, true);
    var m = $('taskSummaryModal'); if (m) m.classList.remove('active');
    if (!t) return;
    if (_tsumIsAdmin()) {
        window.__trkTaskEditOverride = String(t.id);
    } else {
        window.__trkTaskEditOverride = '';
        notify('Редактировать проверку вне статуса «Планирование» может только администратор. Карточка открыта в режиме просмотра.', 'info');
    }
    openTaskModal(t);
});
function saveTask() {
    var name = $('task_name') ? $('task_name').value.trim() : '';
    if (!name) { notify('❌ Укажите название', 'error'); return; }
    var _curatorEl = $('task_curator');
    var _curator = _curatorEl ? (_curatorEl.value || '').trim() : '';
    if (!_curator) {
        notify('❌ Укажите ответственных (или «нет»)', 'error');
        if (_curatorEl) { _curatorEl.classList.add('lead-invalid'); _curatorEl.focus(); }
        return;
    }
    if (_curatorEl) _curatorEl.classList.remove('lead-invalid');
    var _taskKind = $('task_kind') ? ($('task_kind').value || 'audit') : 'audit';
    var _isOther = (_taskKind === 'other');
    var _leadDep = '';
    var _loadCoef = 0;
    if (_isOther) {
        // «Другое»: этапы/руководитель не нужны; обязателен коэффициент нагрузки.
        var _lcEl = $('task_load_coef');
        var _lcRaw = _lcEl ? (_lcEl.value || '').trim().replace(',', '.') : '';
        _loadCoef = parseFloat(_lcRaw);
        if (!_lcRaw || isNaN(_loadCoef) || _loadCoef <= 0) {
            notify('❌ Укажите коэффициент нагрузки (число больше нуля)', 'error');
            if (_lcEl) { _lcEl.classList.add('lead-invalid'); _lcEl.focus(); }
            return;
        }
        // Задача «Другое» обязана иметь хотя бы одного сотрудника
        // (её коэффициент нагрузки привязан к назначенным людям).
        var _subk = $('task_other_subkind') ? $('task_other_subkind').value : '';
        if (_subk === 'audit_extra' && !($('task_parent_id') && $('task_parent_id').value)) {
            notify('❌ Выберите проверку, к которой относится задача', 'error'); return;
        }
        var _pc = _collectTaskPeriods();
        if (_pc.error) { notify('❌ ' + _pc.error, 'error'); return; }
        var _blc = _collectTaskBankLoads();
        if (_blc.error) { notify('❌ ' + _blc.error, 'error'); var _bi = document.querySelector('#taskBankLoads .tk-bl-inp'); if (_bi) _bi.classList.add('lead-invalid'); return; }
        if (!_pc.periods.length) { notify('❌ Укажите хотя бы один период', 'error'); return; }
        if (_subk !== 'audit_extra' && !getSelectedAssignees().length) {
            notify('❌ Назначьте хотя бы одного сотрудника', 'error');
            return;
        }
    } else {
        // PATCH tasks-stages: запрет пересечения этапов
        var _stConf = _taskStagesConflicts();
        if (_stConf.length) {
            var _names = _stConf.sort(function(a,b){return a-b;}).map(function(i){
                return TASK_STAGE_LABELS[TASK_STAGE_ORDER[i]] || TASK_STAGE_ORDER[i];
            });
            notify('❌ Этапы пересекаются: ' + _names.join(', ') + '. Начало каждого следующего этапа должно быть позже предыдущего.', 'error');
            renderTaskStages();
            return;
        }
        // PATCH tasks-lead: банк-руководитель обязателен
        var _leadDepEl = $('task_lead_department');
        _leadDep = _leadDepEl ? _leadDepEl.value : '';
        if (!_leadDep) {
            notify('❌ Укажите банк-руководитель проверки', 'error');
            if (_leadDepEl) _leadDepEl.classList.add('lead-invalid');
            return;
        }
    }
    var _km = $('task_km') ? $('task_km').value.trim() : '';
    if (!_isOther && _km && !TRK_KM_RE.test(_km)) {
        notify('❌ КМ должен быть в формате XX-XXXXX, где X — цифра', 'error');
        var _kmEl = $('task_km'); if (_kmEl) { _kmEl.classList.add('lead-invalid'); _kmEl.focus(); }
        return;
    }
    var otherStatus = $('task_other_status') ? $('task_other_status').value : 'План';
    var originalOther = (state.tasks || []).find(function(t) { return t.id === (($('task_id') || {}).value || ''); });
    if (_isOther && (TRK_OTHER_STATUSES.indexOf(otherStatus) < 0 || (otherStatus === 'Завершено' && trkOtherStatus(originalOther) !== 'Завершено'))) {
        notify('❌ «Завершено» устанавливается только после согласования оценок', 'error'); return;
    }
    var status = _isOther ? ({'План':'planning', 'В работе':'active', 'Оценка':'active', 'Завершено':'done', 'Отмена':'cancelled'})[otherStatus] : ($('task_status') ? $('task_status').value : 'active');
    var completed = $('task_completed_at') ? $('task_completed_at').value.trim() : '';
    var payload = {
        id: $('task_id') ? ($('task_id').value || '') : '',
        name: name,
        icon: $('task_icon') ? $('task_icon').value.trim() : '',
        km: _isOther ? '' : _km,
        audit_type: (function() {
            /* Всегда выводим тип из вида+подвида — сервер использует тот же словарь */
            var SQ = { audit: 'АП', audit_extra: 'Доп. активность в рамках кармана', ck: 'ЦК', other: 'Прочее' };
            if (!_isOther) return 'АП';
            var sk = $('task_other_subkind') ? $('task_other_subkind').value : 'other';
            return SQ[sk] || 'Прочее';
        })(),
        final_doc_no: _isOther ? '' : ($('task_final_doc_no') ? $('task_final_doc_no').value.trim() : ''),
        status: status,
        start_date: $('task_start_date') ? $('task_start_date').value.trim() : '',
        deadline: $('task_deadline') ? $('task_deadline').value.trim() : '',
        completed_at: (status === 'done' || status === 'archived') ? completed : '',
        folder: $('task_folder') ? $('task_folder').value.trim() : '',
        order_ref: $('task_order_ref') ? $('task_order_ref').value.trim() : '',
        tags: (_tagDraft || []).slice(),
        assignees: getSelectedAssignees(),
        department_ids: getSelectedTaskDepartments(),
        task_kind: _taskKind,
        load_coef: _isOther ? _loadCoef : 0,
        lead_department: _isOther ? '' : ($('task_lead_department') ? $('task_lead_department').value : ''),
        lead_employee: _isOther ? '' : ($('task_lead_employee') ? $('task_lead_employee').value : ''),
        is_urgent: $('task_is_urgent') ? !!$('task_is_urgent').checked : false,
        links: (_taskLinksDraft || []).slice(),
        orders: (_taskOrdersDraft || []).slice(),
        task_type: $('task_type') ? $('task_type').value : '',
        pocket: _taskPocketValue(),
        pocket_manual: !!($('task_pocket') && $('task_pocket').value==='__manual__'),
        curator: _curator,
        department_shares: window.__taskDepSharesDraft || {},
        stages: (function(){ var o = {}; TASK_STAGE_ORDER.forEach(function(k, i){ o[k] = {start: _taskStagesDraft[k] || '', end: _stageEnd(i)}; }); return o; })(),
    };
    if (_isOther) {
        payload.map_status = otherStatus;
        var _pcs = _collectTaskPeriods().periods;
        payload.periods = _pcs;
        payload.bank_loads = _collectTaskBankLoads().loads;
        payload.other_subkind = $('task_other_subkind') ? ($('task_other_subkind').value || 'other') : 'other';
        payload.parent_task_id = $('task_parent_id') ? $('task_parent_id').value : '';
        if (_pcs.length) { payload.start_date = _pcs[0].start; payload.deadline = _pcs.reduce(function(m, x) { return x.end > m ? x.end : m; }, ''); }
        payload.stages = {};
    }
    var _origT = payload.id ? ((state.tasks || []).find(function(x) { return x.id === payload.id; }) || null) : null;
    if (!window.trkRetroConfirm(window.trkChangedDates(_origT || {}, payload))) return;
    // PATCH v1.0.15: закрываем карточку СРАЗУ — пользователь видит
    // лоадер («Загрузка…»), а не пустую модалку. При ошибке вернём.
    var _taskModal = $('taskModal');
    var _wasActive = !!(_taskModal && _taskModal.classList.contains('active'));
    if (_wasActive) _taskModal.classList.remove('active');
    apiJson('/api/tracker/task/save', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
    }).then(function(d) {
        if (!d.success) throw new Error(d.error || 'Ошибка');
        document.dispatchEvent(new CustomEvent('trk:task-saved', {detail: {id: payload.id}}));
        return trkRefreshAll();
    }).catch(function(err) {
        var _msg = (err && err.message) || '';
        // На ошибке или отмене дубликата возвращаем модалку,
        // чтобы пользователь не потерял введённые данные.
        if (_wasActive && _taskModal) _taskModal.classList.add('active');
        if (_msg.indexOf('cancelled') !== -1) return;
        notify('❌ ' + (_msg || 'Ошибка'), 'error');
    });
}
/* 2.0.3: выделенные галочками задачи карты удаляются вместе — кнопкой 🗑 в любой выделенной строке
   или «🗑 Удалить выбранные» на панели выбора. Одно окно подтверждения, один запрос, всё или ничего. */
function trkSelectedTaskIds() {
    var out = [];
    document.querySelectorAll('#tasksFullList .task-merge-cb:checked').forEach(function(cb) {
        var v = cb.getAttribute('data-task-id');
        if (v && out.indexOf(v) === -1) out.push(v);
    });
    return out;
}
function trkCanDeleteTasks() {
    return hasPerm('action.task.delete') && !!(state.currentUser && /^(admin|superadmin)$/.test(state.currentUser.role));
}
function deleteTasksBulk(ids) {
    var tasks = ids.map(function(id) { return state.tasks.find(function(x) { return x.id === id; }); }).filter(Boolean);
    if (!tasks.length) return Promise.resolve();
    ids = tasks.map(function(t) { return t.id; });
    var post = function(extra) {
        return apiJson('/api/tracker/tasks/delete', {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(Object.assign({ ids: ids }, extra))
        });
    };
    return post({ check: true }).then(function(info) {
        var n = tasks.length, list = tasks.slice(0, 12).map(function(t) { return '• ' + t.name; }).join('\n');
        if (n > 12) list += '\n… и ещё ' + (n - 12);
        var msg = 'Удалить выбранные задачи: ' + n + '?\n\n' + list;
        var wl = (info && info.tasks_with_logs) || [];
        if (wl.length) msg += '\n\n⚠ У ' + wl.length + ' из них есть отметки выполнения (всего ' + info.logs_count
            + '). Они будут удалены вместе с задачами.';
        msg += '\n\nОтменить удаление нельзя.';
        if (!confirm(msg)) return null;
        return post({ force: wl.length > 0 });
    }).then(function(d) {
        if (!d) return;
        if (!d.success) throw new Error(d.error || 'Ошибка');
        notify('🗑 Удалено задач: ' + d.deleted, 'success');
        return trkRefreshAll();
    }).catch(function(err) { notify('❌ ' + (err.message || 'Ошибка'), 'error'); });
}
function trkBulkBarSync() {
    var bar = document.getElementById('taskMergeBar');
    if (!bar) return;
    var can = trkCanDeleteTasks();
    var del = document.getElementById('taskBulkDelBtn'), all = document.getElementById('taskSelectAllBtn');
    if (can && !del) {
        all = document.createElement('button');
        all.type = 'button'; all.id = 'taskSelectAllBtn'; all.className = 'btn btn-secondary';
        all.title = 'Отметить все задачи, которые сейчас видны (с учётом фильтров)';
        all.addEventListener('click', function() {
            document.querySelectorAll('#tasksFullList .task-merge-cb').forEach(function(cb) {
                if (cb.checked) return;
                cb.checked = true;
                cb.dispatchEvent(new Event('change', { bubbles: true }));
            });
        });
        del = document.createElement('button');
        del.type = 'button'; del.id = 'taskBulkDelBtn'; del.className = 'btn btn-danger task-bulk-del';
        del.addEventListener('click', function() { deleteTasksBulk(trkSelectedTaskIds()); });
        var clr = document.getElementById('taskMergeClear');
        bar.insertBefore(all, clr || null);
        bar.insertBefore(del, clr || null);
    }
    if (!del) return;
    var ids = trkSelectedTaskIds(), total = document.querySelectorAll('#tasksFullList .task-merge-cb').length;
    // Панель видна уже с одной галочкой: «Выбрать все» и «Удалить» нужны и тогда; «Объединить» — только с двух.
    if (ids.length >= 1) bar.style.display = '';
    var mb = document.getElementById('taskMergeBtn');
    if (mb) mb.style.display = ids.length >= 2 ? '' : 'none';
    del.textContent = '🗑 Удалить выбранные (' + ids.length + ')';
    if (all) { all.textContent = '☑ Выбрать все (' + total + ')'; all.disabled = ids.length >= total; }
}
document.addEventListener('change', function(e) {
    if (e.target && e.target.classList && e.target.classList.contains('task-merge-cb')) setTimeout(trkBulkBarSync, 0);
});
document.addEventListener('click', function(e) {
    if (e.target && e.target.id === 'taskMergeClear') setTimeout(trkBulkBarSync, 0);
});
function deleteTask(id) {
    var sel = trkSelectedTaskIds();
    if (sel.length > 1 && sel.indexOf(id) !== -1) return deleteTasksBulk(sel);
    var task = state.tasks.find(function(x) { return x.id === id; });
    if (!task) return;
    if (!confirm('Удалить задачу «' + task.name + '»?')) return;
    apiJson('/api/tracker/task/delete', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ id: id })
    }).then(function(d) {
        if (!d.success) throw new Error(d.error || 'Ошибка');
        return trkRefreshAll();
    }).catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + (err.message || 'Ошибка'), 'error'); });
}
on('saveTaskBtn', 'click', saveTask);
on('addTaskBtn', 'click', function() { openTaskKindChooser(); });
on('addTaskBtn2', 'click', function() { openTaskKindChooser(); });
on('taskKindAudit', 'click', function() {
    var m = $('taskKindModal'); if (m) m.classList.remove('active');
    openTaskModal(null, 'audit');
});
on('taskKindOther', 'click', function() {
    var m = $('taskKindModal'); if (!m) return;
    var main = m.querySelector('.task-kind-choices'), sub = $('taskKindOtherBox');
    if (main) main.style.display = 'none';
    if (sub) sub.style.display = 'flex';
    var sel = $('taskKindParentSel');
    if (sel) {
        var lbl = { planning: 'Планирование', approved: 'Утверждена', active: 'Активна' };
        var aud = (state.tasks || []).filter(function(t) { return (t.task_kind || 'audit') === 'audit' && lbl[t.status]; })
            .sort(function(a, b) { return String(a.name).localeCompare(String(b.name), 'ru'); });
        sel.innerHTML = '<option value="">— выберите проверку —</option>' + aud.map(function(t) {
            return '<option value="' + escapeHtml(t.id) + '">' + escapeHtml(t.name) + ' · ' + lbl[t.status] + '</option>';
        }).join('');
    }
    var pr = $('taskKindParentRow'); if (pr) pr.style.display = 'none';
});
document.addEventListener('click', function(ev) {
    var b = ev.target.closest ? ev.target.closest('[data-other-sub]') : null;
    if (!b) return;
    var sub = b.getAttribute('data-other-sub');
    if (sub === 'back') { openTaskKindChooser(); return; }
    if (sub === 'audit_extra') { var pr = $('taskKindParentRow'); if (pr) pr.style.display = 'flex'; return; }
    var parent = '';
    if (sub === 'audit_extra_go') {
        parent = $('taskKindParentSel') ? $('taskKindParentSel').value : '';
        if (!parent) { notify('Выберите проверку', 'error'); return; }
        sub = 'audit_extra';
    }
    var m = $('taskKindModal'); if (m) m.classList.remove('active');
    window.__trkOtherPreset = { sub: sub, parent: parent };
    openTaskModal(null, 'other');
});
on('taskPeriodAddBtn', 'click', function() {
    var last = _taskPeriodsDraft[_taskPeriodsDraft.length - 1] || {};
    _taskPeriodsDraft.push({ start: last.end ? addDaysISO_trk(last.end, 1) : '', end: '' });
    renderTaskPeriods();
});
function addDaysISO_trk(iso, n) { var p = iso.split('-'); var d = new Date(+p[0], +p[1] - 1, +p[2] + n); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); }
on('taskIconPickBtn', 'click', function() {
    var m = $('emojiModal'); if (m) m.classList.add('active');
});
on('task_status', 'change', syncTaskCompletedAt);
on('task_other_status', 'change', syncTaskCompletedAt);

/* ============================================================
   СВОД
   ============================================================ */
function updateSumRowToggle() {
    var el = $('sumTaskRowMode');
    if (!el) return;
    el.style.display = state.summaryIsGrid ? '' : 'none';
}

function loadSummary() {
    /* «Свод» по проверкам (plugins/svod.py) вместо свода часов */
    if (typeof window.__svodLoad === 'function' && document.getElementById('svodRoot')) {
        window.__svodLoad();
        return Promise.resolve();
    }
    var from = $('sumDateFrom') ? $('sumDateFrom').value : '';
    var to = $('sumDateTo') ? $('sumDateTo').value : '';
    if (!from) { from = firstOfMonthISO(todayYM()); if ($('sumDateFrom')) $('sumDateFrom').value = from; }
    if (!to) { to = todayISO(); if ($('sumDateTo')) $('sumDateTo').value = to; }
    var emp = $('sumEmployeeFilter') ? ($('sumEmployeeFilter').value || '') : '';
    var task = $('sumTaskFilter') ? ($('sumTaskFilter').value || '') : '';
    var dept = $('sumDeptFilter') ? ($('sumDeptFilter').value || '') : '';
    var team = $('sumTeamFilter') ? ($('sumTeamFilter').value || '') : '';
    var tagArr = (window.__trkSelectedTags && window.__trkSelectedTags.sumTagFilter) || [];
    var tag = tagArr.join(',');
    var sumTagMode = (window.__trkTagMode && window.__trkTagMode.sumTagFilter) || 'any';
    var view = state.sumViewMode || 'grid';
    var wrap = $('sumWrap');
    if (wrap) wrap.innerHTML = '<div class="sum-empty">Загрузка...</div>';
    var qs = '?from=' + encodeURIComponent(from) + '&to=' + encodeURIComponent(to)
        + '&employee=' + encodeURIComponent(emp) + '&task=' + encodeURIComponent(task)
        + '&department=' + encodeURIComponent(dept) + '&team=' + encodeURIComponent(team)
        + '&tag=' + encodeURIComponent(tag) + '&tag_mode=' + encodeURIComponent(sumTagMode);
    var url = (view === 'grid')
        ? ('/api/tracker/summary_grid' + qs)
        : ('/api/tracker/summary' + qs + '&view=' + encodeURIComponent(view));
    apiJson(url).then(function(d) {
        state.summary = d;
        state.summaryIsGrid = (view === 'grid');
        if (view === 'grid') renderSummaryGrid();
        else renderSummary();
        updateSumRowToggle();
    }).catch(function(err) {
        if (wrap) wrap.innerHTML = '<div class="sum-empty" style="color:var(--uix-f0625f, #e74c3c);">❌ ' + escapeHtml(err.message || 'Ошибка') + '</div>';
    });
}
function _summaryLegendHtml() {
    return '<div class="grid-legend">'
        + '<span class="grid-legend-item"><span class="grid-legend-swatch" style="background:var(--uix-ra-76-196-111-0p24, rgba(46,204,113,0.24));"></span>✅ Готово</span>'
        + '<span class="grid-legend-item"><span class="grid-legend-swatch" style="background:rgba(52,152,219,0.24);"></span>🔵 В работе</span>'
        + '<span class="grid-legend-item"><span class="grid-legend-swatch" style="background:rgba(149,165,166,0.24);"></span>📝 Запланировано</span>'
        + '<span class="grid-legend-item"><span class="grid-legend-swatch" style="background:var(--uix-ra-229-57-53-0p24, rgba(231,76,60,0.24));"></span>🔴 Заблокировано</span>'
        + '<span class="grid-legend-item"><span class="grid-legend-swatch" style="background: repeating-linear-gradient(45deg,rgba(52,152,219,0.15) 0,rgba(52,152,219,0.15) 4px,rgba(52,152,219,0.30) 4px,rgba(52,152,219,0.30) 8px);"></span>🌞 Отпуск</span>'
        + '<span class="grid-legend-item"><span class="grid-legend-swatch" style="background: repeating-linear-gradient(45deg,var(--uix-ra-242-106-53-0p15, rgba(243,156,18,0.15)) 0,var(--uix-ra-242-106-53-0p15, rgba(243,156,18,0.15)) 4px,var(--uix-ra-242-106-53-0p30, rgba(243,156,18,0.30)) 4px,var(--uix-ra-242-106-53-0p30, rgba(243,156,18,0.30)) 8px);"></span>🤒 Больничный</span>'
        + '<span class="grid-legend-item"><span class="grid-legend-swatch" style="background: repeating-linear-gradient(45deg,rgba(155,89,182,0.15) 0,rgba(155,89,182,0.15) 4px,rgba(155,89,182,0.30) 4px,rgba(155,89,182,0.30) 8px);"></span>✈️ Командировка</span>'
        + '</div>';
}
function _absenceBadgeForRow(r) {
    var days = r.absence_days || {};
    var cnt = { vacation: 0, sick_leave: 0, business_trip: 0, remote: 0 };
    Object.keys(days).forEach(function(k) { cnt[days[k]] = (cnt[days[k]] || 0) + 1; });
    var out = '';
    if (cnt.vacation) out += ' <span class="emp-vac-badge">🌞 ' + cnt.vacation + '</span>';
    if (cnt.sick_leave) out += ' <span class="emp-sick-badge">🤒 ' + cnt.sick_leave + '</span>';
    if (cnt.business_trip) out += ' <span class="emp-trip-badge">✈️ ' + cnt.business_trip + '</span>';
    if (cnt.remote) out += ' <span class="emp-remote-badge">🏠 ' + cnt.remote + '</span>';
    return out;
}
function _summaryExtrasHtml(d) {
    var top = '', vac = '';
    if (d.top_tasks && d.top_tasks.length) {
        top = '<div class="sum-extra-block"><div class="sum-extra-title">🏆 Топ задач за период</div>';
        d.top_tasks.forEach(function(t) {
            top += '<div class="sum-top-task">'
                + '<span>' + escapeHtml(t.task_icon) + '</span>'
                + '<span class="name">' + escapeHtml(t.task_name) + '</span>'
                + '<span class="hours">' + formatHours(t.hours) + '</span></div>';
        });
        top += '</div>';
    }
    if (d.vacations && d.vacations.length) {
        vac = '<div class="sum-extra-block"><div class="sum-extra-title">🌞 Отсутствия в периоде</div>';
        d.vacations.forEach(function(v) {
            var vt = v.type || 'vacation';
            var lbl = v.type_label || absenceLabel(vt);
            vac += '<div class="sum-vac-row">'
                + '<span class="vtype-badge ' + vt + '">' + escapeHtml(lbl) + '</span>'
                + '<span class="emp-dot" style="display:inline-block;width:10px;height:10px;border-radius:50%;background:' + escapeHtml(v.employee_color) + ';box-shadow:0 0 6px ' + escapeHtml(v.employee_color) + ';"></span>'
                + '<span style="flex:1;">' + escName(v.employee_name) + '</span>'
                + '<span class="dates">' + escapeHtml(formatDateShort(v.from)) + ' — ' + escapeHtml(formatDateShort(v.to)) + '</span></div>';
        });
        vac += '</div>';
    }
    if (!top && !vac) return '';
    return '<div class="sum-extra-section">'
        + '<div class="sum-extra-section-title"><span>📌</span><span>Дополнительная статистика</span></div>'
        + '<div class="sum-extras">'
        + (top || '<div></div>') + (vac || '<div></div>')
        + '</div></div>';
}
function applySummaryColWidths() {
    var empW = parseInt(localStorage.getItem('sum_emp_w'), 10);
    if (!isFinite(empW) || empW < 60 || empW > 600) empW = 140;
    var taskW = parseInt(localStorage.getItem('sum_task_w'), 10);
    if (!isFinite(taskW) || taskW < 100 || taskW > 1200) taskW = 280;
    document.documentElement.style.setProperty('--sum-emp-w', empW + 'px');
    document.documentElement.style.setProperty('--sum-task-w', taskW + 'px');
}

function _attachColResizer(th, storageKey, cssVar, minW, maxW) {
    if (!th || th.querySelector('.col-resizer')) return;
    var h = document.createElement('div');
    h.className = 'col-resizer';
    h.title = 'Потяните, чтобы изменить ширину';
    th.appendChild(h);
    h.addEventListener('mousedown', function(e) {
        e.preventDefault();
        e.stopPropagation();
        h.classList.add('dragging');
        var startX = e.clientX;
        var cur = getComputedStyle(document.documentElement).getPropertyValue(cssVar).trim();
        var startW = parseInt(cur, 10) || th.offsetWidth;
        document.body.style.cursor = 'col-resize';
        document.body.style.userSelect = 'none';
        function onMove(ev) {
            var w = Math.max(minW, Math.min(maxW, startW + ev.clientX - startX));
            document.documentElement.style.setProperty(cssVar, w + 'px');
        }
        function onUp() {
            document.removeEventListener('mousemove', onMove);
            document.removeEventListener('mouseup', onUp);
            h.classList.remove('dragging');
            document.body.style.cursor = '';
            document.body.style.userSelect = '';
            var cur2 = getComputedStyle(document.documentElement).getPropertyValue(cssVar).trim();
            var w2 = parseInt(cur2, 10);
            if (isFinite(w2)) try { localStorage.setItem(storageKey, String(w2)); } catch (er) {}
        }
        document.addEventListener('mousemove', onMove);
        document.addEventListener('mouseup', onUp);
    });
}

function initSummaryResizers() {
    applySummaryColWidths();
    var wrap = $('sumWrap');
    if (!wrap) return;
    var thEmp = wrap.querySelector('thead th.emp-col');
    _attachColResizer(thEmp, 'sum_emp_w', '--sum-emp-w', 80, 600);
}

function renderSummaryGrid() {
    var d = state.summary;
    var wrap = $('sumWrap'), extras = $('sumExtras');
    if (!wrap) return;
    if (!d || !d.rows.length) {
        wrap.innerHTML = '<div class="sum-empty">Нет данных за выбранный период.</div>';
        if (extras) extras.innerHTML = '';
        return;
    }

    if (state.sumTaskSort === undefined) {
        try { state.sumTaskSort = localStorage.getItem('sum_task_sort') || 'default'; }
        catch (e) { state.sumTaskSort = 'default'; }
    }
    if (state.sumTotalSort === undefined) {
        try { state.sumTotalSort = localStorage.getItem('sum_total_sort') || 'default'; }
        catch (e) { state.sumTotalSort = 'default'; }
    }
    if (!state.sumCollapsed) state.sumCollapsed = {};

    var days = d.days, dm = d.day_meta || {}, today = todayISO();
    var showTotals = state.sumShowDayTotals !== false;
    var taskSort = state.sumTaskSort || 'default';
    var totalSort = state.sumTotalSort || 'default';
    var collapsed = state.sumCollapsed;

    var rowsSorted = d.rows.slice();
    if (totalSort === 'hours_desc') rowsSorted.sort(function(a, b) { return (b.total_hours || 0) - (a.total_hours || 0); });
    else if (totalSort === 'hours_asc') rowsSorted.sort(function(a, b) { return (a.total_hours || 0) - (b.total_hours || 0); });

    var workdays = 0;
    days.forEach(function(dk) { if ((dm[dk] || {}).is_workday) workdays++; });
    var normHours = workdays * 8;

    var taskSortMark = taskSort === 'name_asc' ? ' ↑' : (taskSort === 'name_desc' ? ' ↓' : '');
    var totalSortMark = totalSort === 'hours_desc' ? ' ↓' : (totalSort === 'hours_asc' ? ' ↑' : '');

    var head = '<tr><th class="emp-col">Сотрудник</th>'
        + '<th class="task-col sortable" data-sort="task" title="Клик — сортировка задач">Задача' + taskSortMark + '</th>';
    days.forEach(function(dk) {
        var m = dm[dk] || {}, cls = [];
        if (m.is_weekend) cls.push('weekend-col');
        if (m.is_holiday) cls.push('holiday-col');
        if (m.is_today || dk === today) cls.push('today-col');
        head += '<th' + (cls.length ? ' class="' + cls.join(' ') + '"' : '') + ' title="' + escapeHtml(dk) + '">'
            + escapeHtml(formatDateShort(dk)) + '</th>';
    });
    if (showTotals) {
        head += '<th class="total-col sortable" data-sort="total" title="Клик — сортировка сотрудников">Итого' + totalSortMark + '</th>';
    }
    head += '</tr>';

    var head2 = '';
    if (showTotals) {
        head2 = '<tr class="day-totals-head">'
            + '<td class="emp-cell" colspan="2"><div class="emp-cell-name" style="font-size:0.72rem;color:var(--trk-meta);font-weight:700;">Итого за день</div></td>';
        days.forEach(function(dk) {
            var v = d.day_totals[dk] || 0, m = dm[dk] || {}, cls = ['day-cell'];
            if (m.is_holiday) cls.push('holiday-day');
            else if (m.is_weekend) cls.push('weekend-day');
            head2 += '<td class="' + cls.join(' ') + '" style="font-weight:700;color:var(--trk-accent);text-align:center;">' + (v > 0 ? shortHours(v) : '—') + '</td>';
        });
        head2 += '<td class="total-cell" style="text-align:center;">' + formatHours(d.grand_total) + '</td></tr>';
    }

    var body = '';
    rowsSorted.forEach(function(r, ri) {
        var allTasks = (r.tasks || []).slice();
        if (taskSort === 'name_asc') allTasks.sort(function(a, b) { return (a.task_name || '').toLowerCase().localeCompare((b.task_name || '').toLowerCase()); });
        else if (taskSort === 'name_desc') allTasks.sort(function(a, b) { return (b.task_name || '').toLowerCase().localeCompare((a.task_name || '').toLowerCase()); });
        else allTasks.sort(function(a, b) {
            var ta = (a.task_tags && a.task_tags[0]) || 'zzz';
            var tb = (b.task_tags && b.task_tags[0]) || 'zzz';
            if (ta !== tb) return ta < tb ? -1 : 1;
            return (b.total_hours || 0) - (a.total_hours || 0);
        });

        var isCollapsed = !!collapsed[r.employee_id];
        var tasks;
        if (isCollapsed && allTasks.length) {
            var _aggCells = {};
            var _statusRank = { done: 4, in_progress: 3, blocked: 2, planned: 1 };
            allTasks.forEach(function(_t) {
                var _tCells = _t.cells || {};
                Object.keys(_tCells).forEach(function(_dk) {
                    var _c = _tCells[_dk];
                    if (!_c || !_c.hours) return;
                    var _a = _aggCells[_dk];
                    if (!_a) {
                        _aggCells[_dk] = {
                            hours: _c.hours,
                            status: _c.status || 'done',
                            entries: (_c.entries || []).slice()
                        };
                    } else {
                        _a.hours += _c.hours;
                        if ((_statusRank[_c.status] || 0) > (_statusRank[_a.status] || 0)) _a.status = _c.status;
                        if (_c.entries && _c.entries.length) _a.entries = _a.entries.concat(_c.entries);
                    }
                });
            });
            var _lbls = (typeof state !== 'undefined' && state.statusLabels) || {};
            Object.keys(_aggCells).forEach(function(_dk) {
                _aggCells[_dk].hours = Math.round(_aggCells[_dk].hours * 4) / 4;
                _aggCells[_dk].status_label = _lbls[_aggCells[_dk].status] || _aggCells[_dk].status;
            });
            tasks = [{
                task_id: '__collapsed__',
                task_name: '📦 ' + allTasks.length + ' задач свёрнуто · ' + formatHours(r.total_hours),
                task_icon: '',
                task_status: 'active',
                task_tags: [],
                overdue: false,
                cells: _aggCells,
                total_hours: r.total_hours,
                start_date: '',
                deadline: '',
                emp_completed_at: '',
                is_collapsed: true
            }];
        } else {
            tasks = allTasks;
        }

        var absMap = r.absence_days || {};
        var empExtra = _absenceBadgeForRow(r);

        var loadPct = normHours > 0 ? Math.round((r.total_hours / normHours) * 100) : 0;
        var loadCls = loadPct > 105 ? 'load-over' : (loadPct > 85 ? 'load-high' : (loadPct < 50 ? 'load-low' : 'load-ok'));
        var loadBar = '<div class="emp-load ' + loadCls + '" title="Загрузка: ' + loadPct + '% от нормы (' + workdays + '×8 = ' + normHours + 'ч)">'
            + '<div class="emp-load-fill" style="width:' + Math.min(loadPct, 100) + '%"></div>'
            + '</div>';

        var collapseBtn = allTasks.length > 1
            ? '<button class="emp-collapse-btn" data-emp="' + escapeHtml(r.employee_id) + '" title="' + (isCollapsed ? 'Развернуть' : 'Свернуть') + '" type="button">' + (isCollapsed ? '▶' : '▼') + '</button>'
            : '';

        var dept = r.employee_department ? '<div class="emp-dept">🏢 ' + escapeHtml(r.employee_department) + '</div>' : '';

        if (!tasks.length) {
            body += '<tr>'
                + '<td class="emp-cell" data-emp="' + escapeHtml(r.employee_id) + '">'
                + '<div class="emp-cell-inner">'
                +   '<div class="emp-cell-name">'
                +     '<span class="emp-dot" style="background:' + escapeHtml(r.employee_color) + ';box-shadow:0 0 6px ' + escapeHtml(r.employee_color) + ';"></span>'
                +     escName(r.employee_name) + collapseBtn
                +   '</div>'
                +   '<div class="emp-cell-stats">0 задач · 0 ч' + empExtra + '</div>'
                +   loadBar + dept
                + '</div></td>'
                + '<td class="task-cell empty">— нет задач —</td>'
                + days.map(function(dk) {
                    var m = dm[dk] || {}, abs = absMap[dk], cls = ['empty-cell'], content = '·';
                    if (abs) { cls.push('absence-' + abs); content = absenceIcon(abs); }
                    else if (m.is_holiday) cls.push('holiday-day');
                    else if (m.is_weekend) cls.push('weekend-day');
                    return '<td class="' + cls.join(' ') + '" title="' + escapeHtml(dk) + '">' + content + '</td>';
                }).join('')
                + (showTotals ? '<td class="total-cell">0 ч</td>' : '')
                + '</tr>';
            return;
        }

        var runningCount = 0;
        tasks.forEach(function(tt) {
            var st = (tt.task_status || 'active');
            if (st === 'active' || st === 'paused') runningCount++;
        });

        tasks.forEach(function(t, ti) {
            body += '<tr>';
            if (ti === 0) {
                body += '<td class="emp-cell" rowspan="' + tasks.length + '" data-emp="' + escapeHtml(r.employee_id) + '">'
                    + '<div class="emp-cell-inner">'
                    +   '<div class="emp-cell-name">'
                    +     '<span class="emp-dot" style="background:' + escapeHtml(r.employee_color) + ';box-shadow:0 0 6px ' + escapeHtml(r.employee_color) + ';"></span>'
                    +     escName(r.employee_name) + collapseBtn
                    +   '</div>'
                    +   '<div class="emp-cell-stats">'
                    +     '<span class="ecs-num">' + runningCount + '</span> в работе · '
                    +     '<span class="ecs-num">' + formatHours(r.total_hours) + '</span>'
                    +     empExtra
                    +   '</div>'
                    +   loadBar + dept
                    + '</div></td>';
            }
            var rowMode = state.sumTaskRowMode || 'full';
            var statusCls = 'st-' + (t.task_status || 'active');
            var dot = '<span class="task-status-dot" title="' + escapeHtml(t.task_status || 'active') + '"></span>';
            var period = '';
            if (t.start_date || t.deadline || t.emp_completed_at) {
                period = '<span class="task-period">'
                    + (t.start_date ? '🚀 ' + escapeHtml(formatDateShort(t.start_date)) : '')
                    + (t.start_date && t.deadline ? ' — ' : '')
                    + (t.deadline ? '⏰ ' + escapeHtml(formatDateShort(t.deadline)) : '')
                    + (t.emp_completed_at ? ' · ✅ ' + escapeHtml(formatDateShort(t.emp_completed_at)) : '')
                    + (t.overdue ? ' ⚠' : '') + '</span>';
            }
            var tagsChips = (t.task_tags && t.task_tags.length)
                ? t.task_tags.slice(0, 4).map(function(x) { return '<span class="task-tag-chip">#' + escapeHtml(x) + '</span>'; }).join('')
                : '';
            if (rowMode === 'compact') {
                body += '<td class="task-cell task-cell-compact ' + statusCls + (t.overdue ? ' overdue' : '') + '" data-task="' + escapeHtml(t.task_id) + '">'
                    + dot
                    + '<span class="task-ico">' + escapeHtml(t.task_icon) + '</span>'
                    + '<span class="task-name-str' + (t.overdue ? ' overdue' : '') + '" title="' + escapeHtml(t.task_name) + '">' + escapeHtml(t.task_name) + (t.overdue ? ' ⚠' : '') + '</span>'
                    + '</td>';
            } else {
                body += '<td class="task-cell task-cell-full ' + statusCls + (t.overdue ? ' overdue' : '') + '" data-task="' + escapeHtml(t.task_id) + '">'
                    + '<div class="task-cell-row1">' + dot
                    +   '<span class="task-ico">' + escapeHtml(t.task_icon) + '</span>'
                    +   '<span class="task-name-str' + (t.overdue ? ' overdue' : '') + '" title="' + escapeHtml(t.task_name) + '">' + escapeHtml(t.task_name) + (t.overdue ? ' ⚠' : '') + '</span>'
                    + '</div>'
                    + '<div class="task-cell-row2">'
                    +   '<span class="task-cell-dates">' + period + '</span>'
                    +   '<span class="task-cell-tags">' + tagsChips + '</span>'
                    + '</div>'
                    + '</td>';
            }
            days.forEach(function(dk) {
                var m = dm[dk] || {}, cell = t.cells[dk], abs = absMap[dk];
                if (!cell || !cell.hours) {
                    var cls = [], content = '·';
                    if (abs) { cls.push('absence-' + abs); content = absenceIcon(abs); }
                    else if (m.is_holiday) cls.push('holiday-day');
                    else if (m.is_weekend) cls.push('weekend-day');
                    else cls.push('empty-cell');
                    body += '<td class="day-cell ' + cls.join(' ') + '" title="' + escapeHtml(dk) + '">' + content + '</td>';
                    return;
                }
                var extraCls = '';
                if (abs && abs !== 'remote') extraCls = ' absence-' + abs;
                else if (m.is_holiday) extraCls = ' holiday-day';
                else if (m.is_weekend) extraCls = ' weekend-day';
                if (abs === 'remote') extraCls += ' has-remote';
                body += '<td class="day-cell status-' + escapeHtml(cell.status) + extraCls + '" '
                    + 'data-emp="' + escapeHtml(r.employee_id) + '" data-task="' + escapeHtml(t.task_id) + '" data-date="' + escapeHtml(dk) + '" '
                    + 'title="' + escapeHtml(formatHours(cell.hours) + ' · ' + (cell.status_label || '')) + '">'
                    + shortHours(cell.hours) + '</td>';
            });
            if (showTotals) {
                body += '<td class="total-cell">' + (t.total_hours ? formatHours(t.total_hours) : '—') + '</td>';
            }
            body += '</tr>';
        });
        if (ri < rowsSorted.length - 1) {
            body += '<tr class="emp-sep"><td colspan="' + (2 + days.length + (showTotals ? 1 : 0)) + '"></td></tr>';
        }
    });

    wrap.innerHTML = '<table class="sum-table grid-table"><thead>' + head + head2 + '</thead><tbody>' + body + '</tbody></table>';

    wrap.querySelectorAll('td.day-cell[data-emp]').forEach(function(td) {
        td.addEventListener('click', function(e) {
            e.stopPropagation();
            if (this.getAttribute('data-task') === '__collapsed__') {
                openEmpDayModal(this.getAttribute('data-emp'), this.getAttribute('data-date'));
                return;
            }
            openGridCellDetails(this.getAttribute('data-emp'), this.getAttribute('data-task'), this.getAttribute('data-date'));
        });
    });
    wrap.querySelectorAll('td.task-cell[data-task]').forEach(function(td) {
        td.style.cursor = 'pointer';
        td.addEventListener('click', function() { var _tid = this.getAttribute('data-task'); if (_tid === '__collapsed__') return; if (typeof window.trkOpenTaskById === 'function') window.trkOpenTaskById(_tid); });
    });
    wrap.querySelectorAll('td.emp-cell[data-emp]').forEach(function(td) {
        td.style.cursor = 'pointer';
        td.addEventListener('click', function(e) {
            if (e.target.closest('.emp-collapse-btn')) return;
            openEmpCardModal(this.getAttribute('data-emp'));
        });
    });

    wrap.querySelectorAll('th.sortable').forEach(function(th) {
        th.addEventListener('click', function() {
            var kind = this.getAttribute('data-sort');
            if (kind === 'task') {
                var cur = state.sumTaskSort || 'default';
                state.sumTaskSort = cur === 'name_asc' ? 'name_desc' : 'name_asc';
                try { localStorage.setItem('sum_task_sort', state.sumTaskSort); } catch (e) {}
            } else if (kind === 'total') {
                var cur2 = state.sumTotalSort || 'default';
                state.sumTotalSort = cur2 === 'hours_desc' ? 'hours_asc' : 'hours_desc';
                try { localStorage.setItem('sum_total_sort', state.sumTotalSort); } catch (e) {}
            }
            renderSummaryGrid();
        });
    });

    wrap.querySelectorAll('.emp-collapse-btn').forEach(function(btn) {
        btn.addEventListener('click', function(e) {
            e.stopPropagation();
            var empId = this.getAttribute('data-emp');
            state.sumCollapsed = state.sumCollapsed || {};
            state.sumCollapsed[empId] = !state.sumCollapsed[empId];
            renderSummaryGrid();
        });
    });

    if (extras) extras.innerHTML = _summaryLegendHtml() + _summaryExtrasHtml(d);
    initSummaryResizers();
}

function openGridCellDetails(empId, taskId, dateStr) {
    var d = state.summary; if (!d || !d.rows) return;
    var row = d.rows.find(function(r) { return r.employee_id === empId; }); if (!row) return;
    var t = (row.tasks || []).find(function(x) { return x.task_id === taskId; }); if (!t) return;
    var cell = t.cells[dateStr]; if (!cell) return;
    var dd = $('dayModalDate'); if (dd) dd.textContent = formatDateHuman(dateStr) + ' — ' + maskName(row.employee_name);
    var dt = $('dayModalTotal'); if (dt) dt.textContent = formatHours(cell.hours) + ' · ' + (cell.status_label || '');
    var html = '';
    var full = [];
    cell.entries.forEach(function(e) {
        var f = {
            id: e.id, task_id: taskId, task_name: t.task_name, task_icon: t.task_icon,
            employee_id: row.employee_id,
            hours: e.hours, comment: e.comment, status: e.status, status_label: e.status_label,
            link: e.link, employee_name: row.employee_name, employee_color: row.employee_color,
            employee_department: row.employee_department || '', date: dateStr,
            task_start_date: t.start_date || '', task_deadline: t.deadline || '',
            overdue: t.overdue,
        };
        full.push(f);
        html += dayEntryCard(f, false);
    });
    var list = $('dayList'); if (list) list.innerHTML = html;
    bindDayEntryActions(list, full);
    var a = $('dayModalLeftActions'); if (a) a.style.display = 'none';
    var clr = $('dayClearBtn'); if (clr) clr.style.display = 'none';
    var m = $('dayModal'); if (m) m.classList.add('active');
}
function renderSummary() {
    var d = state.summary;
    var wrap = $('sumWrap'), extras = $('sumExtras');
    if (!wrap) return;
    if (!d || !d.rows.length) {
        wrap.innerHTML = '<div class="sum-empty">Нет данных за выбранный период.</div>';
        if (extras) extras.innerHTML = '';
        return;
    }
    var days = d.days, dm = d.day_meta || {}, today = todayISO();
    var view = state.sumViewMode || 'compact';
    var cls2 = view === 'full' ? 'sum-cell-full' : 'sum-cell-compact';
    var head = '<tr><th class="emp-col">Сотрудник</th>';
    days.forEach(function(dk) {
        var m = dm[dk] || {}, cls = [];
        if (m.is_weekend) cls.push('weekend-col');
        if (m.is_holiday) cls.push('holiday-col');
        if (m.is_today || dk === today) cls.push('today-col');
        head += '<th' + (cls.length ? ' class="' + cls.join(' ') + '"' : '') + '>' + escapeHtml(formatDateShort(dk)) + '</th>';
    });
    head += '<th class="total-col">Итого</th></tr>';
    var body = '';
    d.rows.forEach(function(r) {
        body += '<tr><td class="emp-cell">'
            + '<div class="emp-cell-inner">'
            +   '<div class="emp-cell-name">'
            +     '<span class="emp-dot" style="background:' + escapeHtml(r.employee_color) + ';box-shadow:0 0 6px ' + escapeHtml(r.employee_color) + ';"></span>'
            +     escName(r.employee_name)
            +   '</div>'
            +   '<div class="emp-cell-stats"><span class="ecs-num">' + formatHours(r.total_hours) + '</span></div>'
            + '</div></td>';
        days.forEach(function(dk) {
            var cell = r.cells[dk], m = dm[dk] || {}, extra = '';
            if (m.is_holiday) extra = ' holiday-day';
            else if (m.is_weekend) extra = ' weekend-day';
            if (!cell || !cell.hours) { body += '<td class="empty-cell' + extra + '">—</td>'; return; }
            var inner = '';
            if (view === 'full') {
                inner += '<div class="sum-hours-main">' + formatHours(cell.hours) + '</div>';
                cell.tasks.forEach(function(t) {
                    var stCls = t.entries.length ? t.entries[0].status : 'done';
                    inner += '<div class="sum-task-row ' + stCls + (t.overdue ? ' overdue' : '') + '">'
                        + '<span class="status-dot"></span><span>' + escapeHtml(t.task_icon) + '</span>'
                        + '<span class="task-name">' + escapeHtml(t.task_name) + '</span>'
                        + '<span class="task-hours">' + t.hours + '</span></div>';
                });
            } else {
                inner += '<div class="sum-hours-main">' + formatHours(cell.hours) + '</div>';
                inner += '<div class="sum-tasks-count">' + cell.tasks.length + ' задач</div>';
            }
            body += '<td class="has-data ' + cls2 + extra + '" data-emp="' + escapeHtml(r.employee_id) + '" data-date="' + escapeHtml(dk) + '">' + inner + '</td>';
        });
        body += '<td class="total-cell">' + formatHours(r.total_hours) + '</td></tr>';
    });
    var totalsRow = '<tr class="day-totals-row"><td class="emp-cell"><div class="emp-cell-name">Итого за день</div></td>';
    days.forEach(function(dk) {
        var v = d.day_totals[dk] || 0, m = dm[dk] || {}, cls = [];
        if (m.is_holiday) cls.push('holiday-day');
        else if (m.is_weekend) cls.push('weekend-day');
        totalsRow += '<td' + (cls.length ? ' class="' + cls.join(' ') + '"' : '') + '>' + (v > 0 ? formatHours(v) : '—') + '</td>';
    });
    totalsRow += '<td class="total-cell">' + formatHours(d.grand_total) + '</td></tr>';
    wrap.innerHTML = '<table class="sum-table"><thead>' + head + '</thead><tbody>' + body + totalsRow + '</tbody></table>';
    wrap.querySelectorAll('td.has-data').forEach(function(td) {
        td.addEventListener('click', function() { openSummaryCell(this.getAttribute('data-emp'), this.getAttribute('data-date')); });
    });
    if (extras) extras.innerHTML = _summaryLegendHtml() + _summaryExtrasHtml(d);
    initSummaryResizers();
}
function openSummaryCell(empId, dateStr) {
    var d = state.summary; if (!d) return;
    var row = d.rows.find(function(r) { return r.employee_id === empId; }); if (!row) return;
    var cell = row.cells[dateStr]; if (!cell) return;
    var dd = $('dayModalDate'); if (dd) dd.textContent = formatDateHuman(dateStr) + ' — ' + maskName(row.employee_name);
    var dt = $('dayModalTotal'); if (dt) dt.textContent = formatHours(cell.hours) + ' · ' + cell.tasks.length + ' задач';
    var html = '';
    var full = [];
    cell.tasks.forEach(function(t) {
        t.entries.forEach(function(e) {
            var f = {
                id: e.id, task_id: t.task_id, task_name: t.task_name, task_icon: t.task_icon,
                employee_id: row.employee_id,
                hours: e.hours, comment: e.comment, status: e.status, status_label: e.status_label,
                link: e.link, employee_name: row.employee_name, employee_color: row.employee_color,
                employee_department: row.employee_department || '', date: dateStr,
                task_start_date: '', task_deadline: '', overdue: t.overdue,
            };
            full.push(f);
            html += dayEntryCard(f, false);
        });
    });
    var list = $('dayList'); if (list) list.innerHTML = html;
    bindDayEntryActions(list, full);
    var a = $('dayModalLeftActions'); if (a) a.style.display = 'none';
    var clr = $('dayClearBtn'); if (clr) clr.style.display = 'none';
    var m = $('dayModal'); if (m) m.classList.add('active');
}
on('sumApplyBtn', 'click', loadSummary);
on('sumWeekBtn', 'click', function() { setDefaultWeekRange(); loadSummary(); });
on('sumMonthBtn', 'click', function() { setMonthRange(); loadSummary(); });
on('sumPrevWeekBtn', 'click', function() {
    var a = $('sumDateFrom'), b = $('sumDateTo');
    var from = (a && a.value) || getMondayISO();
    var to = (b && b.value) || getSundayISO();
    if (a) a.value = addDaysISO(from, -7);
    if (b) b.value = addDaysISO(to, -7);
    loadSummary();
});
on('sumNextWeekBtn', 'click', function() {
    var a = $('sumDateFrom'), b = $('sumDateTo');
    var from = (a && a.value) || getMondayISO();
    var to = (b && b.value) || getSundayISO();
    if (a) a.value = addDaysISO(from, 7);
    if (b) b.value = addDaysISO(to, 7);
    loadSummary();
});
on('sumPrevDayBtn', 'click', function() {
    var a = $('sumDateFrom'), b = $('sumDateTo');
    var from = (a && a.value) || getMondayISO();
    var to = (b && b.value) || getSundayISO();
    if (a) a.value = addDaysISO(from, -1);
    if (b) b.value = addDaysISO(to, -1);
    loadSummary();
});
on('sumNextDayBtn', 'click', function() {
    var a = $('sumDateFrom'), b = $('sumDateTo');
    var from = (a && a.value) || getMondayISO();
    var to = (b && b.value) || getSundayISO();
    if (a) a.value = addDaysISO(from, 1);
    if (b) b.value = addDaysISO(to, 1);
    loadSummary();
});
on('sumEmployeeFilter', 'change', loadSummary);
on('sumTaskFilter', 'change', loadSummary);
on('sumDeptFilter', 'change', loadSummary);
on('sumTeamFilter', 'change', loadSummary);
on('sumTagFilter', 'change', loadSummary);
(function() {
    var sdt = $('sumShowDayTotals');
    if (!sdt) return;
    sdt.checked = state.sumShowDayTotals;
    sdt.addEventListener('change', function() {
        state.sumShowDayTotals = this.checked;
        if (state.summary) {
            if (state.summaryIsGrid) renderSummaryGrid();
            else renderSummary();
        }
    });
})();

/* ============================================================
   КАРТОЧКА СОТРУДНИКА
   ============================================================ */
function openEmpCardModal(empId) {
    var from = $('sumDateFrom') ? $('sumDateFrom').value : '';
    var to = $('sumDateTo') ? $('sumDateTo').value : '';
    if (!from || !to) {
        var t = new Date();
        from = firstOfMonthISOFromDate(t);
        to = todayISO();
    }
    var qs = '?employee=' + encodeURIComponent(empId)
        + '&from=' + encodeURIComponent(from) + '&to=' + encodeURIComponent(to);
    apiJson('/api/tracker/employee/card' + qs)
        .then(function(d) {
            if (!d.success) throw new Error(d.error || 'Ошибка');
            renderEmpCardModal(d);
            var m = $('empCardModal'); if (m) m.classList.add('active');
        })
        .catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + (err.message || 'Ошибка'), 'error'); });
}
function _coverageBar(cov) {
    var cls = 'err';
    if (cov >= 70) cls = 'ok';
    else if (cov >= 40) cls = 'warn';
    var w = Math.max(0, Math.min(cov, 100));
    return '<div class="coverage-bar"><span class="coverage-bar-label">📊 Покрытие:</span>'
        + '<div class="coverage-bar-track"><div class="coverage-bar-fill ' + cls + '" style="width:' + w + '%;"></div></div>'
        + '<span class="coverage-bar-label">' + cov + '%</span></div>';
}
function renderEmpCardModal(d) {
    var emp = d.employee || {};
    var color = emp.color || (window.uiC||String)('#00897b','#1c4415');
    var period = d.from ? (formatDateHuman(d.from) + ' — ' + formatDateHuman(d.to)) : '';
    var dept = emp.department ? ' · 🏢 ' + escapeHtml(emp.department) : '';
    var fired = emp.fired ? ' · 🚪 уволен ' + escapeHtml(emp.fired_date || '') : '';
    var head = $('empCardHead');
    if (head) head.innerHTML = '<div class="emp-day-avatar" style="background:' + escapeHtml(color) + ';box-shadow:0 0 12px ' + escapeHtml(color) + ';">'
        + escapeHtml(initials(emp.name)) + '</div>'
        + '<div class="emp-day-info"><div class="emp-day-name">' + escName(emp.name || '—') + '</div>'
        + '<div class="emp-day-role">' + escapeHtml(emp.role || '') + dept + fired + ' · ' + escapeHtml(period) + '</div></div>'
        + '<div class="emp-day-stats">'
        + '<div class="emp-day-stat"><span class="val">' + formatHours(d.total_hours) + '</span><span class="lbl">часов</span></div>'
        + '<div class="emp-day-stat"><span class="val">' + d.tasks.length + '</span><span class="lbl">задач</span></div>'
        + '</div>';
    var hm = $('empCardHeatmap'); if (hm) hm.innerHTML = renderMiniCells(d.cells);
    var list = $('empCardTasks');
    if (!list) return;
    if (!d.tasks.length) { list.innerHTML = '<div class="day-empty">За этот период отметок нет.</div>'; return; }
    var html = '';
    d.tasks.forEach(function(t) {
        var stLbl = state.taskStatusLabels[t.status] || t.status || '';
        var badge = '';
        if (t.completion_kind) {
            var cls = t.completion_kind;
            var txt = cls === 'early' ? '✅ Досрочно' : (cls === 'late' ? '⏰ С опозданием' : '✅ В срок');
            if (typeof t.days_delta === 'number') {
                if (t.days_delta < 0) txt += ' (' + Math.abs(t.days_delta) + ' дн. раньше)';
                else if (t.days_delta > 0) txt += ' (' + t.days_delta + ' дн. позже)';
            }
            if (t.completed_at) txt += ' · ' + t.completed_at;
            badge = '<div class="task-completion-badge ' + cls + '">' + escapeHtml(txt) + '</div>';
        }
        var rowCls = 'task-card-row';
        if (t.overdue) rowCls += ' overdue';
        else if (t.completion_kind === 'early') rowCls += ' early';
        else if (t.completion_kind === 'late') rowCls += ' late';
        html += '<div class="' + rowCls + '">'
            + '<div class="task-card-row-head">'
            +   '<span class="task-card-row-title' + (t.overdue ? ' overdue' : '') + '">'
            +     escapeHtml(t.task_icon) + ' ' + escapeHtml(t.task_name) + '</span>'
            +   '<span class="day-entry-hours">' + formatHours(t.total_hours) + '</span>'
            +   (stLbl ? '<span class="day-entry-status status-' + escapeHtml(t.status) + '">' + escapeHtml(stLbl) + '</span>' : '')
            + '</div>'
            + (t.task_tags && t.task_tags.length ? '<div style="margin-top:2px;">' + t.task_tags.map(function(x){return '<span class="task-tag-chip">#'+escapeHtml(x)+'</span>';}).join('') + '</div>' : '')
            + '<div class="task-card-row-meta">'
            +   (t.start_date ? '<span>🚀 ' + escapeHtml(formatDateHuman(t.start_date)) + '</span>' : '')
            +   (t.deadline ? '<span>⏰ ' + escapeHtml(formatDateHuman(t.deadline)) + '</span>' : '')
            +   '<span>📅 ' + t.active_days + ' из ' + t.possible_days + ' раб. дней</span>'
            + '</div>'
            + (badge ? '<div style="margin-top:4px;">' + badge + '</div>' : '')
            + _coverageBar(t.coverage)
            + '<div class="mini-heatmap">' + renderMiniCells(t.cells) + '</div></div>';
    });
    list.innerHTML = html;
}
function renderMiniCells(cells) {
    if (!cells || !cells.length) return '';
    var out = '';
    cells.forEach(function(c) {
        var cls = 'mini-cell', title = c.date, content = '';
        var abs = c.absence_type || (c.is_vacation ? 'vacation' : '');
        if (abs) {
            cls += ' ' + absenceClass(abs);
            content = absenceIcon(abs);
            title += ' — ' + absenceLabel(abs);
        } else if (c.hours > 0) {
            var col = cellLightGreen(c.hours);
            content = '<span class="mini-h">' + shortHours(c.hours) + '</span>';
            title += ' — ' + formatHours(c.hours);
            if (c.is_today) cls += ' today';
            out += '<div class="' + cls + '" style="background:' + col + ';color:var(--uix-4cc46f, #1a9c52);" title="' + escapeHtml(title) + '">' + content + '</div>';
            return;
        } else if (c.is_holiday) { cls += ' holiday'; content = '🎉'; title += ' — праздник'; }
        else if (c.is_weekend) { cls += ' weekend'; title += ' — выходной'; }
        else if (c.missing) { cls += ' missing'; content = '!'; title += ' — не заполнено'; }
        else if (c.is_workday) { cls += ' workday'; title += ' — не заполнено'; }
        if (c.is_today) cls += ' today';
        out += '<div class="' + cls + '" title="' + escapeHtml(title) + '">' + content + '</div>';
    });
    return out;
}

/* ============================================================
   КАРТОЧКА ЗАДАЧИ
   ============================================================ */
function openTaskCardModal(taskId) {
    var from = $('sumDateFrom') ? $('sumDateFrom').value : '';
    var to = $('sumDateTo') ? $('sumDateTo').value : '';
    if (!from || !to) {
        var t = new Date();
        from = firstOfMonthISOFromDate(t);
        to = todayISO();
    }
    var qs = '?task=' + encodeURIComponent(taskId)
        + '&from=' + encodeURIComponent(from) + '&to=' + encodeURIComponent(to);
    apiJson('/api/tracker/task/card' + qs)
        .then(function(d) {
            if (!d.success) throw new Error(d.error || 'Ошибка');
            // PATCH: сохраняем для PATCH 26/29
            state.__lastTaskCardData = d;
            renderTaskCardModal(d);
            if (window.__trkTaskFeedRender) { try { window.__trkTaskFeedRender(d); } catch(e){} }
            if (window.__trkRenderTaskCardEmployees) { try { window.__trkRenderTaskCardEmployees(d); } catch(e){} }
            if (window.__trkInjectTaskSummary) { setTimeout(function() { try { window.__trkInjectTaskSummary(); } catch(e){} }, 80); }
            var m = $('taskCardModal'); if (m) m.classList.add('active');
        })
        .catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + (err.message || 'Ошибка'), 'error'); });
}
function renderTaskCardModal(d) {
    var task = d.task || {};
    var period = d.from ? (formatDateHuman(d.from) + ' — ' + formatDateHuman(d.to)) : '';
    var badge = '';
    if (task.completion_kind) {
        var cls = task.completion_kind;
        var txt = cls === 'early' ? '✅ Админ-досрочно' : (cls === 'late' ? '⏰ Админ-с опозданием' : '✅ Админ-в срок');
        if (typeof task.days_delta === 'number') {
            if (task.days_delta < 0) txt += ' (' + Math.abs(task.days_delta) + ' дн. раньше)';
            else if (task.days_delta > 0) txt += ' (' + task.days_delta + ' дн. позже)';
        }
        if (task.completed_at) txt += ' · ' + task.completed_at;
        // PATCH v1.0.9: показываем точное время автозакрытия
        if (task.auto_closed_at) txt += ' · 🤖 автозакрытие ' + task.auto_closed_at;
        badge = '<div class="task-completion-badge ' + cls + '" style="margin-top:6px;">' + escapeHtml(txt) + '</div>';
    }
    var tagsHtml = '';
    if (task.tags && task.tags.length) {
        tagsHtml = '<div style="margin-top:6px;">'
            + task.tags.map(function(x) { return '<span class="task-tag-chip">#' + escapeHtml(x) + '</span>'; }).join('')
            + '</div>';
    }
    var head = $('taskCardHead');
    if (head) head.innerHTML = '<div class="emp-day-avatar" style="background:var(--trk-filter-active-bg);font-size:1.6rem;">'
        + escapeHtml(task.icon || '📋') + '</div>'
        + '<div class="emp-day-info"><div class="emp-day-name' + (task.overdue ? ' overdue' : '') + '">'
        + escapeHtml(task.name || '—') + (task.overdue ? ' ⚠' : '') + '</div>'
        + '<div class="emp-day-role">' + escapeHtml(period)
        + (task.start_date ? ' · 🚀 ' + escapeHtml(formatDateHuman(task.start_date)) : '')
        + (task.deadline ? ' · ⏰ ' + escapeHtml(formatDateHuman(task.deadline)) : '') + '</div>'
        + tagsHtml
        + badge + '</div>'
        + '<div class="emp-day-stats">'
        + '<div class="emp-day-stat"><span class="val">' + formatHours(d.total_hours) + '</span><span class="lbl">часов</span></div>'
        + '<div class="emp-day-stat"><span class="val">' + d.active_days + ' / ' + (d.possible_days || 0) + '</span><span class="lbl">дней</span></div>'
        + '</div>';
    var hm = $('taskCardHeatmap'); if (hm) hm.innerHTML = renderMiniCells(d.cells);
    var cov = (typeof d.coverage === 'number') ? _coverageBar(d.coverage) : '';
    var list = $('taskCardEmployees');
    if (!list) return;
    if (!d.employees.length) { list.innerHTML = cov + '<div class="day-empty">За этот период отметок нет.</div>'; return; }
    var html = cov;
    d.employees.forEach(function(e) {
        var extra = '';
        if (e.emp_completion_kind) {
            var cls = e.emp_completion_kind;
            var t2 = cls === 'early' ? '✅ Досрочно' : (cls === 'late' ? '⏰ Позже' : '✅ В срок');
            if (e.emp_completed_at) t2 += ' ' + e.emp_completed_at;
            extra = '<span class="task-completion-badge ' + cls + '" style="margin-left:6px;">' + escapeHtml(t2) + '</span>';
        } else if (e.overdue) {
            extra = '<span class="task-completion-badge late" style="margin-left:6px;">⚠ не закрыл</span>';
        }
        var empMini = '';
        if (e.cells && e.cells.length) {
            empMini = '<div class="mini-heatmap" style="margin-top:6px;">' + renderMiniCells(e.cells) + '</div>';
        }
        html += '<div class="day-entry' + (e.overdue ? ' overdue' : '') + '">'
            + '<div class="day-entry-avatar" style="background:' + escapeHtml(e.employee_color) + ';box-shadow:0 0 10px ' + escapeHtml(e.employee_color) + ';">'
            + escapeHtml(initials(e.employee_name)) + '</div>'
            + '<div class="day-entry-body"><div class="day-entry-head">'
            + '<span class="day-entry-task">' + escName(e.employee_name) + '</span>'
            + '<span class="day-entry-hours">' + formatHours(e.total_hours) + '</span>'
            + '<span class="day-entry-status status-in_progress">' + e.active_days + ' дн.</span>'
            + extra + '</div>'
            + '<div class="day-entry-employee-row">'
            + (e.employee_department ? '<span class="emp-dept">🏢 ' + escapeHtml(e.employee_department) + '</span>' : '')
            + '</div>'
            + empMini
            + '</div></div>';
    });
    list.innerHTML = html;
}

/* ============================================================
   СТАТИСТИКА
   ============================================================ */
function loadStats() {
    var from = $('stDateFrom') ? $('stDateFrom').value : '';
    var to = $('stDateTo') ? $('stDateTo').value : '';
    if (!from) { from = firstOfMonthISO(todayYM()); if ($('stDateFrom')) $('stDateFrom').value = from; }
    if (!to) { to = todayISO(); if ($('stDateTo')) $('stDateTo').value = to; }
    var emp = $('stEmployeeFilter') ? ($('stEmployeeFilter').value || '') : '';
    var dept = $('stDeptFilter') ? ($('stDeptFilter').value || '') : '';
    var team = $('stTeamFilter') ? ($('stTeamFilter').value || '') : '';
    var tagArr2 = (window.__trkSelectedTags && window.__trkSelectedTags.stTagFilter) || [];
    var tag = tagArr2.join(',');
    var stTagMode = (window.__trkTagMode && window.__trkTagMode.stTagFilter) || 'any';
    var qs = '?from=' + encodeURIComponent(from) + '&to=' + encodeURIComponent(to)
        + '&employee=' + encodeURIComponent(emp) + '&department=' + encodeURIComponent(dept)
        + '&team=' + encodeURIComponent(team) + '&tag=' + encodeURIComponent(tag)
        + '&tag_mode=' + encodeURIComponent(stTagMode);
    apiJson('/api/tracker/stats' + qs).then(function(d) {
        if (!d.success) throw new Error(d.error || 'Ошибка');
        renderStats(d);
    }).catch(function(err) {
        var ov = $('stOverall');
        if (ov) ov.innerHTML = '<div class="sum-empty" style="color:var(--uix-f0625f, #e74c3c);">❌ ' + escapeHtml(err.message || 'Ошибка') + '</div>';
        var ex = $('stExtras'); if (ex) ex.innerHTML = '';
    });
}

function _buildBarChart(title, series, labelKey, valueKey, color) {
    var box = document.createElement('div');
    box.className = 'chart-block';
    if (!series || !series.length) {
        box.innerHTML = '<div class="chart-title">' + escapeHtml(title) + '</div>'
            + '<div class="dict-empty">Нет данных</div>';
        return box;
    }
    var maxV = 0;
    series.forEach(function(p) { maxV = Math.max(maxV, Number(p[valueKey]) || 0); });
    maxV = maxV || 1;
    var W = 560, H = 180, PAD = 28;
    var n = series.length;
    var stepX = n > 1 ? (W - PAD * 2) / (n - 1) : 0;
    var labelEvery = Math.max(1, Math.floor(n / 8));
    var bars = '';
    series.forEach(function(p, i) {
        var x = PAD + i * stepX;
        var v = Number(p[valueKey]) || 0;
        var h = (v / maxV) * (H - PAD * 2);
        var y = H - PAD - h;
        var bw = n > 1 ? Math.max(2, stepX * 0.7) : 20;
        bars += '<rect class="chart-bar" data-date="' + escapeHtml(p[labelKey]) + '" '
             + 'x="' + (x - bw / 2) + '" y="' + y
             + '" width="' + bw + '" height="' + Math.max(0, h)
             + '" rx="3" fill="' + color + '">'
             + '<title>' + escapeHtml(p[labelKey]) + ': ' + v + ' ч · клик → фильтр по этой дате</title></rect>';
        if (i % labelEvery === 0) {
            bars += '<text class="chart-label" x="' + x + '" y="' + (H - 8) + '">'
                 + escapeHtml(formatDateShort(p[labelKey])) + '</text>';
        }
    });
    var grid = '';
    for (var g = 0; g <= 3; g++) {
        var yy = PAD + (H - PAD * 2) * (g / 3);
        grid += '<line class="chart-grid-line" x1="' + PAD + '" x2="' + (W - PAD) + '" y1="' + yy + '" y2="' + yy + '"></line>';
    }
    box.innerHTML = '<div class="chart-title">' + escapeHtml(title) + ' · макс ' + maxV + ' ч</div>'
        + '<svg viewBox="0 0 ' + W + ' ' + H + '" class="chart-svg" preserveAspectRatio="none">'
        + grid + bars + '</svg>'
        + '<div class="assignees-hint">Клик по столбику — фильтр по этой дате</div>';
    box.querySelectorAll('rect.chart-bar').forEach(function(rect) {
        rect.addEventListener('click', function() {
            var dk = this.getAttribute('data-date');
            if (!dk) return;
            var a = $('stDateFrom'), b = $('stDateTo');
            if (a) a.value = dk;
            if (b) b.value = dk;
            notify('📅 Фильтр: ' + dk);
            loadStats();
        });
    });
    return box;
}
function _buildDonutChart(title, tags) {
    var box = document.createElement('div');
    box.className = 'chart-block';
    var total = tags.reduce(function(s, x) { return s + (Number(x.hours) || 0); }, 0);
    if (!total) {
        box.innerHTML = '<div class="chart-title">' + escapeHtml(title) + '</div>'
            + '<div class="dict-empty">Нет данных</div>';
        return box;
    }
    var colors = ['#f5d76e', '#e6a81a', '#4caf50', '#3498db', '#9b59b6',
                  '#e74c3c', '#00bcd4', '#ff5722', '#607d8b', '#8bc34a'];
    var cx = 100, cy = 100, r = 70, inner = 45;
    var ang = -Math.PI / 2;
    var svg = '<svg viewBox="0 0 200 200" class="chart-svg" style="height:180px;">';
    var legend = '<div class="donut-legend">';
    tags.slice(0, 10).forEach(function(t, i) {
        var v = Number(t.hours) || 0;
        var slice = (v / total) * Math.PI * 2;
        var a1 = ang, a2 = ang + slice;
        var color = colors[i % colors.length];
        var large = slice > Math.PI ? 1 : 0;
        var x1 = cx + r * Math.cos(a1), y1 = cy + r * Math.sin(a1);
        var x2 = cx + r * Math.cos(a2), y2 = cy + r * Math.sin(a2);
        var xi1 = cx + inner * Math.cos(a1), yi1 = cy + inner * Math.sin(a1);
        var xi2 = cx + inner * Math.cos(a2), yi2 = cy + inner * Math.sin(a2);
        svg += '<path class="chart-slice" data-tag="' + escapeHtml(t.tag) + '" '
            + 'd="M ' + x1.toFixed(2) + ' ' + y1.toFixed(2)
            + ' A ' + r + ' ' + r + ' 0 ' + large + ' 1 ' + x2.toFixed(2) + ' ' + y2.toFixed(2)
            + ' L ' + xi2.toFixed(2) + ' ' + yi2.toFixed(2)
            + ' A ' + inner + ' ' + inner + ' 0 ' + large + ' 0 ' + xi1.toFixed(2) + ' ' + yi1.toFixed(2)
            + ' Z" fill="' + color + '">'
            + '<title>#' + escapeHtml(t.tag) + ': ' + v + ' ч · клик → фильтр по тегу</title></path>';
        legend += '<div class="donut-legend-item clickable" data-tag="' + escapeHtml(t.tag) + '">'
            + '<span class="dl-color" style="background:' + color + ';"></span>'
            + '<span class="dl-label">#' + escapeHtml(t.tag) + '</span>'
            + '<span class="dl-value">' + v + ' ч</span>'
            + '</div>';
        ang = a2;
    });
    svg += '</svg>';
    legend += '</div>';
    box.innerHTML = '<div class="chart-title">' + escapeHtml(title) + '</div>'
        + '<div style="display:grid;grid-template-columns:200px 1fr;gap:12px;align-items:center;">'
        + svg + legend + '</div>'
        + '<div class="assignees-hint">Клик по сектору или легенде — фильтр по тегу</div>';
    box.querySelectorAll('.chart-slice, .donut-legend-item.clickable').forEach(function(el) {
        el.addEventListener('click', function() {
            var tag = this.getAttribute('data-tag');
            if (!tag) return;
            window.__trkSelectedTags = window.__trkSelectedTags || {};
            window.__trkSelectedTags.stTagFilter = [tag];
            if (window.__trkRenderTagPills) window.__trkRenderTagPills();
            notify('🏷 Фильтр: #' + tag);
            loadStats();
        });
    });
    return box;
}
function renderStats(d) {
    var o = d.overall || {};
    var ov = $('stOverall');
    if (ov) ov.innerHTML =
        '<div class="stat-card"><span class="stat-label">Сотрудников</span><span class="stat-value">' + (o.employees_count || 0) + '</span></div>'
        + '<div class="stat-card"><span class="stat-label">Всего задач</span><span class="stat-value">' + (o.tasks_total || 0) + '</span></div>'
        + '<div class="stat-card"><span class="stat-label">Закрыто</span><span class="stat-value" style="color:var(--uix-4cc46f, #2ecc71);">' + (o.tasks_done || 0) + '</span></div>'
        + '<div class="stat-card"><span class="stat-label">В работе</span><span class="stat-value" style="color:var(--uix-c9f1a0, #3498db);">' + (o.tasks_active || 0) + '</span></div>'
        + '<div class="stat-card"><span class="stat-label">Просрочено</span><span class="stat-value" style="color:var(--uix-f0625f, #e74c3c);">' + (o.tasks_overdue || 0) + '</span></div>'
        + '<div class="stat-card"><span class="stat-label">Досрочно</span><span class="stat-value" style="color:#9b59b6;">' + (o.early_done || 0) + '</span></div>'
        + '<div class="stat-card"><span class="stat-label">С опозданием</span><span class="stat-value" style="color:var(--uix-f26a35, #e67e22);">' + (o.late_done || 0) + '</span></div>'
        + '<div class="stat-card"><span class="stat-label">Часов всего</span><span class="stat-value">' + formatHours(o.hours_total || 0) + '</span></div>';

    var chartsEl = $('stCharts');
    if (chartsEl) {
        chartsEl.innerHTML = '';
        if (d.hours_series && d.hours_series.length) {
            chartsEl.appendChild(_buildBarChart(
                'Часы по дням', d.hours_series, 'date', 'hours', '#5bc0de'));
        }
        if (d.tags_summary && d.tags_summary.length) {
            chartsEl.appendChild(_buildDonutChart(
                'Распределение часов по тегам', d.tags_summary));
        }
    }

    var ov2 = $('stOverdue');
    if (ov2) {
        var det = d.overdue_details || [];
        if (!det.length) { ov2.style.display = 'none'; ov2.innerHTML = ''; }
        else {
            ov2.style.display = '';
            var h = '<div class="sum-extra-title" style="color:var(--uix-f0625f, #e74c3c);">⚠ Просроченные задачи (' + det.length + ')</div>'
                + '<div class="sum-table-wrap scroll-block"><table class="sum-table grid-table"><thead><tr>'
                + '<th class="task-col">Задача</th><th>Дедлайн</th><th>Просрочка</th><th>Не закрыли</th>'
                + '</tr></thead><tbody>';
            det.forEach(function(t) {
                var ass = (t.assignees || []).map(function(a) {
                    return '<span class="emp-dot" style="display:inline-block;width:8px;height:8px;border-radius:50%;background:' + escapeHtml(a.color) + ';margin-right:4px;"></span>' + escName(a.name);
                }).join(', ') || '—';
                h += '<tr><td class="task-cell overdue" style="text-align:left;">'
                    + '<span class="task-ico">' + escapeHtml(t.task_icon) + '</span>' + escapeHtml(t.task_name) + '</td>'
                    + '<td>' + escapeHtml(t.deadline) + '</td>'
                    + '<td style="color:var(--uix-f0625f, #e74c3c);font-weight:700;">' + t.days_overdue + ' дн.</td>'
                    + '<td style="text-align:left;font-size:0.78rem;">' + ass + '</td></tr>';
            });
            h += '</tbody></table></div>';
            ov2.innerHTML = h;
        }
    }

    var tb = $('stTagsBlock');
    if (tb) {
        var ts = d.tags_summary || [];
        if (!ts.length) { tb.style.display = 'none'; tb.innerHTML = ''; }
        else {
            tb.style.display = '';
            var th = '<div class="sum-extra-title">🏷 Сводка по тегам</div>'
                + '<div class="sum-table-wrap scroll-block"><table class="sum-table grid-table"><thead><tr>'
                + '<th class="task-col">Тег</th><th>Задач</th><th>Закрыто</th><th>Просрочено</th><th>Часов</th>'
                + '</tr></thead><tbody>';
            ts.forEach(function(t) {
                th += '<tr>'
                    + '<td style="text-align:left;"><span class="task-tag-chip clickable" data-tag="' + escapeHtml(t.tag) + '" style="cursor:pointer;">#' + escapeHtml(t.tag) + '</span></td>'
                    + '<td>' + t.tasks + '</td>'
                    + '<td style="color:var(--uix-4cc46f, #2ecc71);font-weight:700;">' + t.done + '</td>'
                    + '<td style="color:var(--uix-f0625f, #e74c3c);font-weight:700;">' + t.overdue + '</td>'
                    + '<td class="total-cell">' + formatHours(t.hours) + '</td>'
                    + '</tr>';
            });
            th += '</tbody></table></div>';
            tb.innerHTML = th;
            tb.querySelectorAll('.task-tag-chip.clickable').forEach(function(el) {
                el.addEventListener('click', function() {
                    var tag = this.getAttribute('data-tag');
                    window.__trkSelectedTags = window.__trkSelectedTags || {};
                    window.__trkSelectedTags.stTagFilter = [tag];
                    if (window.__trkRenderTagPills) window.__trkRenderTagPills();
                    loadStats();
                });
            });
        }
    }

    var extras = '';
    extras += '<div class="sum-extra-block" style="margin-bottom:14px;">'
        + '<div class="sum-extra-title">👥 По сотрудникам</div>'
        + '<div class="sum-table-wrap scroll-block"><table class="sum-table grid-table"><thead><tr>'
        + '<th class="emp-col">Сотрудник</th><th>Отдел</th><th>Часов</th><th>Задач</th>'
        + '<th>Закрыто</th><th>В работе</th><th>Просроч.</th><th>Досрочно</th><th>Позже</th>'
        + '<th>🌞/🤒/✈️</th></tr></thead><tbody>';
    (d.by_employee || []).forEach(function(r) {
        var fired = r.employee_fired ? ' <span class="emp-fired" title="уволен ' + escapeHtml(r.employee_fired_date) + '">🚪</span>' : '';
        extras += '<tr>'
            + '<td class="emp-cell"><div class="emp-cell-inner"><div class="emp-cell-name"><span class="emp-dot" style="background:' + escapeHtml(r.employee_color) + ';"></span>' + escName(r.employee_name) + fired + '</div></div></td>'
            + '<td>' + escapeHtml(r.employee_department || '—') + '</td>'
            + '<td class="total-cell">' + formatHours(r.hours) + '</td>'
            + '<td>' + r.total_tasks + '</td>'
            + '<td style="color:var(--uix-4cc46f, #2ecc71);font-weight:700;">' + r.done_tasks + '</td>'
            + '<td style="color:var(--uix-c9f1a0, #3498db);font-weight:700;">' + r.active_tasks + '</td>'
            + '<td style="color:var(--uix-f0625f, #e74c3c);font-weight:700;">' + r.overdue_tasks + '</td>'
            + '<td style="color:#9b59b6;">' + r.early_done + '</td>'
            + '<td style="color:var(--uix-f26a35, #e67e22);">' + (r.late_done || 0) + '</td>'
            + '<td>' + (r.vacation_days || 0) + ' / ' + (r.sick_days || 0) + ' / ' + (r.business_trip_days || 0) + '</td></tr>';
    });
    extras += '</tbody></table></div></div>';
    extras += '<div class="sum-extra-block">'
        + '<div class="sum-extra-title">📋 По задачам</div>'
        + '<div class="sum-table-wrap scroll-block"><table class="sum-table grid-table"><thead><tr>'
        + '<th class="task-col">Задача</th><th>Теги</th><th>Статус</th><th>Дедлайн</th><th>Завершена</th>'
        + '<th>Закрыли</th><th>Назначено</th><th>Работали</th><th>Часов</th></tr></thead><tbody>';
    (d.by_task || []).forEach(function(t) {
        var st = ({'active':'Активна','done':'✅ Выполнена','paused':'Пауза','archived':'Архив'})[t.status] || t.status;
        var ovMark = t.overdue ? ' <span style="color:var(--uix-f0625f, #e74c3c);">⚠</span>' : '';
        var comp = t.completed_at || '—';
        if (t.completion_kind === 'early') comp += ' <span style="color:var(--uix-4cc46f, #2ecc71);">✓</span>';
        else if (t.completion_kind === 'late') comp += ' <span style="color:var(--uix-f26a35, #e67e22);">⌛</span>';
        var tagsHtml = (t.task_tags && t.task_tags.length)
            ? t.task_tags.slice(0, 4).map(function(x) { return '<span class="task-tag-chip">#' + escapeHtml(x) + '</span>'; }).join('')
            : '—';
        extras += '<tr>'
            + '<td class="task-cell' + (t.overdue ? ' overdue' : '') + '" style="text-align:left;">'
            + '<span class="task-ico">' + escapeHtml(t.task_icon) + '</span>' + escapeHtml(t.task_name) + ovMark + '</td>'
            + '<td style="text-align:left;">' + tagsHtml + '</td>'
            + '<td>' + escapeHtml(st) + '</td>'
            + '<td>' + escapeHtml(t.deadline || '—') + '</td>'
            + '<td>' + comp + '</td>'
            + '<td>' + (t.closed_by_count || 0) + ' / ' + t.assigned_count + '</td>'
            + '<td>' + t.assigned_count + '</td>'
            + '<td>' + t.workers_count + '</td>'
            + '<td class="total-cell">' + formatHours(t.hours) + '</td></tr>';
    });
    extras += '</tbody></table></div></div>';
    var ex = $('stExtras'); if (ex) ex.innerHTML = extras;
}
on('stApplyBtn', 'click', loadStats);
on('stMonthBtn', 'click', function() {
    if ($('stDateFrom')) $('stDateFrom').value = firstOfMonthISO(todayYM());
    if ($('stDateTo')) $('stDateTo').value = todayISO();
    loadStats();
});
on('stDeptFilter', 'change', loadStats);
on('stTeamFilter', 'change', loadStats);
on('stEmployeeFilter', 'change', loadStats);
on('stTagFilter', 'change', loadStats);

/* ============================================================
   HEATMAP
   ============================================================ */
/* PATCH hm-emp: старый heatmap удалён — остались тонкие делегаты в новый движок (IIFE в конце файла). */
function loadHeatmap() {
    if (typeof window.__hmEmpLoad === 'function') return window.__hmEmpLoad();
}
function renderHeatmap() {
    if (typeof window.__hmEmpRender === 'function') return window.__hmEmpRender();
}

/* ============================================================
   КАРТОЧКА СОТРУДНИКА ЗА ДЕНЬ
   ============================================================ */
function openEmpDayModal(empId, dateStr) {
    apiJson('/api/tracker/employee/day?employee=' + encodeURIComponent(empId) + '&date=' + encodeURIComponent(dateStr))
        .then(function(d) {
            if (!d.success) throw new Error(d.error || 'Ошибка');
            renderEmpDayModal(d);
            var m = $('empDayModal'); if (m) m.classList.add('active');
        })
        .catch(function(err) { if (err && (err.message || '').indexOf('cancelled') !== -1) return; notify('❌ ' + (err.message || 'Ошибка'), 'error'); });
}
function renderEmpDayModal(d) {
    var emp = d.employee || {}, entries = d.entries || [];
    var badge = '';
    var abs = d.absence_type || (d.in_vacation ? 'vacation' : '');
    if (abs) {
        var cls = 'vac';
        if (abs === 'sick_leave') cls = 'sick';
        else if (abs === 'business_trip') cls = 'trip';
        else if (abs === 'remote') cls = 'remote';
        badge = '<span class="emp-day-badge ' + cls + '">' + escapeHtml(absenceLabel(abs)) + '</span>';
    } else if (d.is_workday && entries.length === 0) {
        badge = '<span class="emp-day-badge warn">⚠ Не заполнено</span>';
    } else if (entries.length > 0) {
        badge = '<span class="emp-day-badge ok">✓ Заполнено</span>';
    }
    var dept = emp.department ? ' · 🏢 ' + escapeHtml(emp.department) : '';
    var head = $('empDayHead');
    if (head) head.innerHTML = '<div class="emp-day-avatar" style="background:' + escapeHtml(emp.color || (window.uiC||String)('#00897b','#1c4415')) + ';box-shadow:0 0 12px ' + escapeHtml(emp.color || (window.uiC||String)('#00897b','#1c4415')) + ';">'
        + escapeHtml(initials(emp.name)) + '</div>'
        + '<div class="emp-day-info"><div class="emp-day-name">' + escName(emp.name || '—') + '</div>'
        + '<div class="emp-day-role">' + escapeHtml(emp.role || '') + dept + ' · ' + escapeHtml(formatDateHuman(d.date)) + '</div></div>'
        + '<div class="emp-day-stats">'
        + '<div class="emp-day-stat"><span class="val">' + formatHours(d.total_hours) + '</span><span class="lbl">часов</span></div>'
        + '<div class="emp-day-stat"><span class="val">' + entries.length + '</span><span class="lbl">задач</span></div>'
        + '</div>' + badge;
    var list = $('empDayList'); if (!list) return;
    if (!entries.length) { list.innerHTML = '<div class="day-empty">За этот день отметок нет.</div>'; return; }
    var html = '';
    var full = [];
    entries.forEach(function(en) {
        var f = Object.assign({}, en);
        f.employee_id = emp.id || '';
        f.employee_name = emp.name; f.employee_color = emp.color;
        f.employee_department = emp.department; f.date = d.date;
        full.push(f);
        html += dayEntryCard(f, false);
    });
    list.innerHTML = html;
    bindDayEntryActions(list, full);
}

/* ============================================================
   ФИЛЬТРЫ ЗАДАЧ
   ============================================================ */
/* Фильтры панели «Карты проверок» убраны — фильтры в шапке таблицы (блок KP_COLS) */


on('tskGridCols', 'change', function() {
    var v = parseInt(this.value, 10) || 3;
    if (v < 1) v = 1;
    if (v > 5) v = 5;
    state.tskGridCols = v;
    try { localStorage.setItem('tracker_tsk_cols', String(v)); } catch (e) {}
    renderTasksFull();
});
(function initTskDisplay() {
    var cols = 3;
    var legacyMode = 'grid';
    try {
        legacyMode = localStorage.getItem('tracker_tsk_display') || 'grid';
        cols = parseInt(localStorage.getItem('tracker_tsk_cols') || '3', 10) || 3;
    } catch (e) {}
    if (legacyMode === 'list') cols = 1;
    if (cols < 1 || cols > 5) cols = 3;
    state.tskDisplayMode = 'grid';
    state.tskGridCols = cols;
    var wrap = $('tskColsWrap');
    if (wrap) wrap.style.display = '';
    var sel = $('tskGridCols');
    if (sel) sel.value = String(cols);
})();

/* ============================================================
   ЗАКРЫТИЕ МОДАЛОК
   ============================================================ */
document.querySelectorAll('[data-close]').forEach(function(btn) {
    btn.addEventListener('click', function() {
        var id = this.getAttribute('data-close');
        var m = $(id);
        if (m) m.classList.remove('active');
        if (id === 'dayModal') {
            var a = $('dayModalLeftActions'); if (a) a.style.display = '';
            var c = $('dayClearBtn'); if (c) c.style.display = '';
        }
    });
});
// PATCH 1.0.12: не закрываем по клику вне для ключевых модалок
var _trkNoClickClose = { dayModal: 1, logModal: 1, taskModal: 1 };
document.querySelectorAll('.modal').forEach(function(m) {
    m.addEventListener('click', function(e) {
        if (e.target === m) {
            if (_trkNoClickClose[m.id]) return;
            m.classList.remove('active');
            if (m.id === 'dayModal') {
                var a = $('dayModalLeftActions'); if (a) a.style.display = '';
                var c = $('dayClearBtn'); if (c) c.style.display = '';
            }
        }
    });
});
document.addEventListener('keydown', function(e) {
    if (e.key === 'Escape') {
        document.querySelectorAll('.modal.active').forEach(function(m) { m.classList.remove('active'); });
        var a = $('dayModalLeftActions'); if (a) a.style.display = '';
        var c = $('dayClearBtn'); if (c) c.style.display = '';
    }
});

/* ============================================================
   SEGMENTED
   ============================================================ */
(function initCalViewMode() {
    var saved = 'tasks';
    try { saved = localStorage.getItem('tracker_cal_view') || 'tasks'; } catch (e) {}
    if (saved !== 'tasks' && saved !== 'employees') saved = 'tasks';
    state.calViewMode = saved;
    var wrap = $('calViewMode');
    if (wrap) {
        wrap.querySelectorAll('button').forEach(function(b) {
            b.classList.toggle('active', b.getAttribute('data-mode') === saved);
        });
    }
})();
setupSegmented('calViewMode', state.calViewMode, function(mode) {
    state.calViewMode = mode;
    try { localStorage.setItem('tracker_cal_view', mode); } catch (e) {}
    renderCalendar();
});
setupSegmented('sumViewMode', state.sumViewMode, function(mode) { state.sumViewMode = mode; loadSummary(); });
setupSegmented('sumTaskRowMode', state.sumTaskRowMode || 'full', function(mode) {
    state.sumTaskRowMode = mode;
    try { localStorage.setItem('tracker_sum_row_mode', mode); } catch (e) {}
    if (state.summaryIsGrid && state.summary) renderSummaryGrid();
});

/* ============================================================
   СТАРТ
   ============================================================ */
state.currentYM = todayYM();
state.hmYM = todayYM();
setDefaultWeekRange();
if ($('stDateFrom') && !$('stDateFrom').value) {
    $('stDateFrom').value = firstOfMonthISO(todayYM());
    $('stDateTo').value = todayISO();
}
applyPermsToUI();
if (typeof applySummaryColWidths === 'function') applySummaryColWidths();
try {
    var _rm = localStorage.getItem('tracker_sum_row_mode');
    if (_rm === 'compact' || _rm === 'full') state.sumTaskRowMode = _rm;
} catch (e) {}

loadState().then(function() {
    fillDepartmentFilters();
    fillTeamFilters();
    fillEmployeeFilter();
    if (hasPerm('tab.calendar')) loadCalendar();
});

})();
