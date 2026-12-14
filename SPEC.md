# SPEC репозитория

## Назначение

Репозиторий содержит standalone-трекер на Flask/SQLite. Корневой README — пользовательская точка входа; этот файл — карта ответственности и взаимодействий.

## Файлы корня

| Файл | Ответственность | Связи |
|---|---|---|
| `.gitignore` | Исключает локальную БД, runtime, кэш Python, резервные копии, колёса и загруженные файлы (`core/uploads/`: XLSX рейтинга; `final_docs/` — файлы итоговых документов от прежней загрузки, сейчас итоговый документ хранится только номером в `tasks.final_doc_no`). | Влияет только на Git, не на runtime. |
| `README.md` | Актуальная документация запуска, возможностей и архитектуры. | Ссылается на SPEC в подпапках. |
| `START.bat` | Windows-обёртка запуска. Перед стартом вызывает `core/self_update.py` (проверка версии и обновление из сетевой папки), затем `core/run.py`. Сам себя не обновляет: cmd.exe читает .bat по ходу выполнения, новая версия кладётся в `_update/START.bat.new`. | Не содержит бизнес-логики. Хранится с CRLF (`.gitattributes`). |
| `tools/build_release.py`, `tools/publish_release.bat` | Сборка релиза (один zip + `release.json`) и выкладка в папку релизов на шаре. | Использует правила защищённых файлов из `core/self_update.py`. Не входит в runtime. |
| `_update/` | Рабочая папка обновления на компьютере пользователя: загрузка, распаковка, `backup/` прошлой версии, `START.bat.new`. | Создаётся `self_update.py`, в Git не попадает. |

## Поток запуска

`START.bat` → `core/self_update.py` (обновление, при ошибке пропускается) → `core/run.py` → загрузка `core/config.json` → импорт `core/app.py` → `create_app()` → `plugins_loader.load_plugins()` → Flask routes/templates/static → SQLite.

## Правило изменения

Корневые документы не должны описывать функции, которых нет в коде. Для backend сначала сверяйте [core/SPEC.md](core/SPEC.md), для UI — [core/static/UI_SPEC.md](core/static/UI_SPEC.md) (правила внешнего вида и два стиля интерфейса), [core/static/SPEC.md](core/static/SPEC.md) и [core/templates/SPEC.md](core/templates/SPEC.md). После правки README/SPEC проверьте ссылки и отсутствие изменённых исходников.

## Контрольные команды

```bash
git status --short
python -m py_compile core/run.py core/app.py core/db.py
node --check core/static/tracker/core.js
node --check core/static/tracker/tabs.js
git diff --check
```
