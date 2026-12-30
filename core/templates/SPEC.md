# SPEC каталога `core/templates/`

## Общая схема

`base.html` задаёт HTML-каркас, viewport, CSRF meta/global, общие CSS и wide-modal assets. Остальные шаблоны расширяют его и подключают свои scripts в blocks. Flask передаёт `static_version`, поэтому ссылки на static обычно имеют query version для сброса кеша.

## Файлы

| Файл | Назначение | Взаимодействие |
|---|---|---|
| `base.html` | Каркас страниц, `<title>`, значок вкладки (зелёный `static/icons/favicon.svg`, запасной `favicon-32.png`, `apple-touch-icon.png`), `app.css`, CSRF, `task_modal_wide.css/js`, `ui_skin.css` (последним), body/scripts blocks. Файлы переключения стиля (`ui_skin.js`, `ui_skin_tokens.css`, `icons.*`) шаблон не подключает, их вставляет хук `_inject_ui_skin` в `app.py`. | Родитель для login/settings/tracker; изменение влияет на весь UI. |
| `login.html` | Форма входа и гостевое состояние. | POST login route; после входа переход к tracker/settings согласно permissions. |
| `settings.html` | Настройки, справочники, сотрудники/банки и plugin management. | Подключает `settings.js`; backend маршруты `app.py` и plugins. Банки редактируются в окне `#departmentModal` в `tracker.html`. |
| `tracker.html` | Основная страница трекера: в шапке справа кнопка стиля интерфейса `#trkSkinToggle` (`data-skin-toggle`, «Прежний» / «Новый», обработчик в `ui_skin.js`) стоит перед кнопкой темы `#trkThemeToggle`; навигация, панели задач/календаря/Gantt/Plan2027/дашбордов/«Рейтинг и загрузка ТБ» (в шапке `#ratingMeta` и у правого края `#ratingTools` — кнопки-значки «Загрузить»/«Обновить», заполняет rating.js; два графика, в правом верхнем углу каждой карточки контейнер кнопок `.rt-card-tools` (`#ratingScoresTools`, `#ratingLoadTools`: «Выгрузить в Excel», карандаш правки у admin) и под ними «Таблица текущих проектов»: `.rp-top` с кнопкой-заголовком `#rpCollapse` (сворачивает таблицу, внутри `#rpCollapsedSum`) и `#ratingProjectsTools` — «Выгрузить в Excel», карандаш режима редактирования (admin), «Колонки» и масштаб 0–100 % с полем процентов, контейнер `#ratingProjects`; кнопка и панель выводятся, только если загружен plugin `rating`). Окно банка `#departmentModal`: «Аббревиатура *» (`#dep_name`, так банк обозначается везде) и «Полное название» (`#dep_full_name`), см. раздел «Справочник банков» в `core/SPEC.md`. | Подключает tracker JS в порядке boot → core → ui → task_card → tabs; получает CSRF/static_version. |

## Сквозной UI-запрос

Jinja создаёт DOM и globals → JS находит panel/data attributes → `core.js` делает same-origin fetch → Flask route проверяет auth/permission/CSRF → `db.py` читает/пишет SQLite → JSON возвращается в JS → целевой render обновляет DOM.

## Plan2027

Разметка панели находится в `tracker.html`; orchestration и рендер — в `static/tracker/tabs.js`; стили — scoped-блоки `#panel-plan2027` в `static/app.css`; карманы и планы обслуживает `plugins/pockets.py`. Не переносить Plan2027 в Gantt template/API без отдельного решения.

## Правила изменения

- Сохраняйте CSRF meta и `window.REESTR_CSRF`.
- Новые кнопки должны иметь стабильный id/data-attribute, а не зависеть от текста.
- Проверяйте permission-ветки, пустые состояния, light/dark и мобильную ширину.
- Шаблон не должен содержать SQL или бизнес-расчёты.

## Рейтинг: выбор даты нагрузки

`#ratingLoadDate` задаёт срез нагрузки; frontend передаёт `as_of` в `/api/plugins/rating/data` и `/api/plugins/rating/export`. По умолчанию берётся конец выбранного аудиторского квартала: зима — 28/29 февраля, весна — 31 мая, лето — 31 августа, осень — 30 ноября. Для «Итога за год» — 30 ноября выбранного года. Верхняя граница — сегодня по `Europe/Samara` с учётом серверного `load_max_date`; будущая дата ограничивается этой границей. Смена квартала/года возвращает дату по умолчанию, ручной выбор даты обновляет нагрузку. Ответ проверяется по `load_as_of`, устаревший срез не показывается как актуальный. Просмотр и экспорт не добавляют историю. Расчёт, численность и автоматические баллы — по контракту backend, а не по тексту текущего статуса проверки.

## Вкладки по правам

`tracker.html`: меню «Сотрудники» показывается при `tab.heatmap | tab.vacations | tab.dicts`, пункт «Отсутствия» — по `tab.vacations`, кнопка и панель рейтинга — по `tab.rating`; панель `#panel-noaccess` для пользователя без вкладок; `window.TRK_ACTIVE_TAB` берётся из `active_tab` (переменная, заданная внутри block, снаружи не видна).

## Карточка: сроки этапов
Подсказка tasksStagesGroup описывает независимые start/end, end-only, дату карты текущего этапа и неизменный исходный deadline. Не утверждает, что deadline ограничивает последний этап.

## 2.0.4: импорт сотрудников XLSX
Кнопка importEmployeesBtn рядом с заголовком сотрудников: нужны оба права create/edit. employeeImportFile → подтверждение → POST /api/tracker/employees/import, FormData file. employeeImportStatus показывает итог/ошибки через textContent. После успеха loadState обновляет справочники; отмена ничего не записывает.
