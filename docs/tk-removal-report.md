# Отчёт: удаление Tk-слоя (пост-M8, 2026-11-26)

Решение пользователя: «правки по W-1, удаление Tk-слоя и FEAT-1…7».
Пункт 3 (FEAT-1…7) выполнению в этой сессии не подлежал: определения
плана находятся вне репозитория (см. qt-migration-stage-notes.md,
«Разморозка FEAT-1…FEAT-7»), в issues репозитория их нет — запрошены
у пользователя. Пункты 1–2 выполнены и проверены.

## 0. Предварительно: регрессия шва documents_dir (коммит 1ef7157, не пушнут)

До удаления слоя в наборе было 2 отказа, воспроизводящихся и на чистом
HEAD (worktree 4cf86e6): `test_spec_page_qt.test_save_creates_file_in_party_folder_and_registry_record`
и `.test_qt_saved_record_readable_by_fresh_store`.

- Причина: коммит 1ef7157 («объединение копий documents_dir») перевёл
  `spec_page_qt.party_documents_dir` на делегата
  `lifecycle_qt.party_documents_dir(app, rec)`, который резолвит базу
  через `lifecycle_qt.documents_dir(app)` → `shell_open.documents_dir_for_save(app.settings)`
  — мимо `flow.documents_dir`. Шесть тестов и smoke_qt монкипатчили/подменяли
  именно `flow.documents_dir`; подмена стала неэффективной.
- Последствия: 2 теста с проверкой файла падали; ещё 4 теста и smoke-прогон
  CP1 тихо писали файлы в реальную папку «Документы» пользователя
  (нарушение изоляции прогона, замечено при разборе отказов).
- Правка (тестовая, продукт не менялся — поведение в проде идентично):
  `test_spec_page_qt` — 6 монкипатчей переведены на реальный шов
  `lifecycle_qt.documents_dir` (сохраняется проверка полной цепочки
  party_documents_dir: санитизация, is_inside_directory); `smoke_qt` —
  папка задаётся настройкой `ctrl.save_setting("documents_dir", …)` до
  сохранения CP1 — тот же маршрут, что страница «Настройки»
  (ранний дублирующий `save_setting` в блоке 15 удалён).
- Семантика продукта не менялась; регрессия была только в
  тестопригодности и гигиене прогона. Коммит 1ef7157 в origin не пушнут
  (3 локальных коммита пост-M8 сессии), v2.29.0 не затронута.

## 1. Инвентаризация и удаление (27 файлов)

Корень (19): `main.py`, `widgets.py`, `ui_macos.py`, `registry_tree.py`,
`win_shell.py`, `smoke_test.py`, `counterparty_controller.py`,
`dadata_controller.py`, `document_context_controller.py`,
`document_page_controller.py`, `document_save_controller.py`,
`import_controller.py`, `lifecycle_controller.py`,
`registry_controller.py`, `settings_controller.py`,
`startup_controller.py`, `updater_controller.py`, `EWDochub.spec`,
`installer.iss`.

Тесты/инструменты (8): `test_tk_page_build.py`, `test_ux_a_tk.py`,
`test_window_drag.py`, `test_theme_listeners.py`, `test_registry_tree.py`,
`test_main_forms.py`, `test_trash_warn.py`, `test_lifecycle_controller.py`,
`test_dadata_controller.py`, `test_document_save_controller.py`,
`test_settings_controller.py`, `test_ux_a.py`, `test_ux_wave2.py`,
`test_ux_wave3.py`, `test_counterparty_controller.py`,
`test_document_context_controller.py`, `test_document_page_controller.py`,
`test_import_controller.py`, `test_registry_controller.py`,
`test_startup_controller.py`, `test_winlog.py`, `test_win_shell.py`,
`tools/bench_tree_prototype.py` (файлы с GUI-free покрытием — см. §2 —
перенесены, не потеряны).

## 2. Перенос GUI-free покрытия (ничего не потеряно)

| Удалённый источник | Перенос | Куда |
|---|---|---|
| `test_checksums.py` (Tk save-path: FakeApp/StringVar/alert) | 12 чистых тестов services (валидаторы ИНН/ОГРН/ОГРНИП + checksum_errors) | `test_checksums.py` переписан; путь сохранения уже покрыт Qt-тестами (`test_save_card_checksum_error_blocks_store`, `test_edit_dialog_checksum_skips_unchanged_requisites`) |
| `test_spec_table_validation.py` (widgets.SpecTable) | те же проверки через `spec_table_core` (validate_digits/price, sanitize_value, paste_plan, paste_notice_text) | `test_spec_table_validation.py` переписан |
| `test_settings_controller.is_inside_directory*` (4) | `services.is_inside_directory` + новый кейс сбоя | `test_services_disk.py` |
| `test_winlog.py` D10 (деградация Global→Local, 3 теста) | `single_instance._log_mutex_degradation` / `_mutex_candidates` | `test_single_instance.py`; проверка пина мьютекса перенацелена на `installer_qt.iss` |
| `test_updater.py` (79 тестов: 58 Tk-контроллер + 21+ ядро) | ядро updater: версии, троттлинг, разбор релиза, allowlist/лимиты, SHA-256, флейвор-матрица И.2 + `run_installer_command` перенацелен с ucc на `updater` | `test_updater.py` пересобран (56 тестов); UI-контракты уже покрыты `test_updater_qt.py` (35) |
| `test_first_install_state.py` (`main.settings_path/load/write_settings`) | реэкспорт жил из `app_common` — источник истины | `test_main_qt.py`? нет: `test_first_install_state.py` → `app_common.*` |
| `test_main_qt.test_nav_sections_mirror_tk_pages` (`import main` → NAV_PAGES) | Tk-список заморожен литералом (эталон паритета 2.28.2, v2.29.0) | `test_main_qt.py` |
| `test_security_paths.test_import_allowlist*` (`import_controller.ALLOWED_EXTENSIONS`) | `import_qt.ALLOWED_EXTENSIONS` (единая константа) | `test_security_paths.py` |
| `HOTKEY_HINTS` (settings_controller, U14) | дословный перенос в `settings_page_qt.py` | единственный потребитель — Qt-страница настроек |

## 3. Флейвор сборки (И.2)

- `app_common.APP_UI_FLAVOR`: `"tk"` → `"qt"` (сборка одна; main_qt.UI_FLAVOR
  остаётся первоисточником для updater_qt.flavor, app_common — запасным).
- `test_app_common`, `smoke_qt` (проверка флейвора) синхронизированы.
- Флейвор-матрица updater не тронута: qt-only релиз возвращает пустой
  ассет для `"tk"` — Tk-установки 2.28.2 не скачивают чужой ассет
  (`test_parse_release_payload_qt_only_release_tk_gets_empty` сохранён),
  получают страницу релиза. Отражено в release.yml (комментарий SHA-256).

## 4. Сборка и CI

- `requirements.txt`: убраны `customtkinter`, `darkdetect`, `Pillow`
  (комментарий в файле это предусматривал с M2/M8: «выводится после M8»).
- `tools/bump_version.py`: цели → `app_common.py` + `installer_qt.iss`;
  запрет литерала версии → `EWDochub_qt.spec`; подсказка прогона — smoke_qt.
- `ci.yml`: шаги `smoke_test.py` (Linux/Windows) удалены; таймауты 30/150
  не пересматривались до первого замера (набор сократился 1181 → 681).
- `release.yml`: удалены сборка Tk (EWDochub.spec), установщик Tk
  (installer.iss), подпись EW.DocHub.exe и smoke_test.py; SHA256SUMS
  собирается по факту наличия setup-файлов (обобщённый цикл сохранён).
- `tools/bench_registry_qt.py`: Tk-ветка удалена (исторические цифры —
  отчёт M5); проверен запуск на offscreen (populate/diff/update100/scroll).
- `EWDochub_qt.spec`, `installer_qt.iss` не менялись (кроме исторических
  комментариев): точки входа, datas, AppMutex — прежние.

## 5. W-1 — закрытие

Все поверхности W-1 находились в Tk-слое и удалены вместе с ним:

| Поверхность W-1 (диагноз в stage-notes) | Файл | Статус |
|---|---|---|
| Проба TK_AVAILABLE → скип 19 тестов всего модуля («усилитель», гипотеза 2) | `tests/test_tk_page_build.py` | удалён |
| Плавающие TclError в function-scoped `root` (гипотеза 3) | `test_registry_tree.py` и соседние Tk-фикстуры | удалены |
| Холодный флейм drag-теста (PointerPoller vs синтетика) | `widgets.py` (PointerPoller), `test_tk_page_build.py` | удалены |
| «Can't find a usable init.tcl» (гипотеза 1, средовая) | окружение пользователя | перестаёт существовать как элемент набора; Defender-исключения больше не нужны для тестов |

Отдельных правок «по W-1» в код не требуется: предмет спора (Tk-фикстуры
и проба) удалён структурно. Если Tk-канал понадобится снова — исходники
в тегах `v2.29.0`/`v2.28.2`, включая все наблюдения W-1 в stage-notes.

## 6. Проверки (Linux-песочница, Python 3.12.16, PySide6 6.12.0, offscreen)

| Проверка | Результат |
|---|---|
| pytest, все 35 файлов набора (порциями, каждая < 20 мин) | **681 passed / 0 failed / 0 skipped** |
| smoke_qt (offscreen) | **SMOKE QT OK — 145 проверок, 0 FAIL** |
| Скан висячих импортов удалённых модулей (ast по всему дереву) | 0 проблем |
| Скан текстовых ссылок на удалённые файлы (yml/py/md/iss/spec) | только исторические комментарии и docs/ |
| tools/bench_registry_qt.py | запускается, метрики снимаются |
| Сборка PyInstaller/Inno, Windows | **не проверено** (вне песочницы; конвейер release.yml соберёт на теге) |

W-4 (сегфолт pytest-qt на выходе при зелёном junitxml) наблюдался в песочнице
как и раньше — артефакт окружения, не дефект.

## 7. Откат и последующие шаги

- Откат источника: `git checkout v2.29.0` (Tk-канал заморожен на 2.28.2,
  паритет подтверждён M7; Tk-исходники живут в тегах).
- Откат установленной сборки: 2.29.0-qt обновляется следующим релизом;
  отдельный Tk-установщик больше не выпускается.
- Перед следующим релизом (решение пользователя, вне этой сессии):
  бамп версии `tools/bump_version.py <X.Y.Z>`, тело релиза
  (`release.yml` сейчас указывает `body_path: docs/RELEASE_NOTES_v2.29.0.md`
  — для новой версии нужен новый файл и правка workflow; замечено,
  не исправлялось — не относится к удалению Tk),
  Windows-прогон по runbook (К-6 между релизами), актуализация
  `docs/RELEASE_NOTES_*`.
- FEAT-1…FEAT-7: определения вне репозитория — запрошены у пользователя;
  в репозиторий по-прежнему не входят (см. stage-notes).
