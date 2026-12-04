"""Smoke Qt-сборки EW.DocHub (этапы M2–M5 миграции Tk → PySide6).

Проверяет критерии этапов M2 (каркас: старт → построение окна и разделов →
журналы → perf-события старта → тема → выход), M3 (контрольная точка CP1:
страница «Спецификация» — вставка блока из Excel с лимитом 500, итог,
предпросмотр из шаблона без записи на диск, сохранение через
services.save_document, защита несохранённых при закрытии), M4 (карточка
контрагента: состав полей ООО/ИП, валидация с подсветкой, «Заполнить по
ИНН» без ключа, окно правки карточки, Ctrl+S, защита страницы) и M5
(реестр TREE-1: модель строк = данным, поиск по ИНН на лету, панель
действий, корзина с восстановлением, drill «Документы — <имя>»). Запуск:

    python smoke_qt.py            # Windows — нативная рамка
    xvfb-run -a python smoke_qt.py  # Linux — Xvfb (или offscreen автоматически)

Профиль изолируется (APPDATA во временной папке), сеть отключается
(EWDOCHUB_NO_UPDATE_CHECK=1), perf-лог включается для проверки событий
startup.built/startup.ready. Формат вывода — построчные
«ok:/FAIL:», сводка неудач в конце, код возврата — числу
неудач (до 100); формат унаследован от удалённого smoke_test.py (Tk).
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta

# Изолированный профиль и заглушки окружения — до импортов приложения.
os.environ["APPDATA"] = os.path.join(tempfile.gettempdir(), "dogovor_smoke_qt_appdata")
os.environ["EWDOCHUB_NO_UPDATE_CHECK"] = "1"
# M2-критерий: EWDOCHUB_PERF_LOG=1 пишет события старта (startup.built/ready).
os.environ["EWDOCHUB_PERF_LOG"] = "1"
if sys.platform != "win32" and not os.environ.get("DISPLAY"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Windows-консоль может быть без полной поддержки кириллицы (замечание эпохи Tk).
# line_buffering — каждый ok:/FAIL: сразу уходит в stdout: на CI блоковая
# буферизация 8 КБ скрывала реальное время зависания (строки дожимались в
# лог пачками — Release 46361768950 / CI 46361765362).
sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
sys.stderr.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

import applog
import app_common
import main_qt as mq
import perflog
import qt_theme
import single_instance
import storage
from document_builder import F
from PySide6.QtCore import QCoreApplication, QEvent, QTimer
from PySide6.QtWidgets import (QApplication, QDialog, QFrame, QLabel,
                               QLineEdit, QPushButton)

FAILURES: list[str] = []
_TOTAL_CHECKS = 0
ALERTS: list[tuple] = []

# Чистый профиль на каждый запуск: база, журналы и настройки могли остаться
# от прошлого прогона (тема «перезапуска» проверяется на свежем файле).
for _path in (
    storage.db_path(),
    applog.log_path(),
    perflog.perf_path(),
    app_common.settings_path(),
):
    try:
        os.remove(_path)
    except OSError:
        pass


def check(condition, message):
    global _TOTAL_CHECKS
    _TOTAL_CHECKS += 1
    if condition:
        print(f"ok: {message}")
    else:
        FAILURES.append(message)
        print(f"FAIL: {message}")


# ---------- Журналы: тот же setup, что в main_qt.main() ----------
applog.setup_logging(f"{app_common.APP_VERSION}-{mq.UI_FLAVOR}")
applog.enable_crash_dump()  # путь crash.log, как включает точка входа Qt

# Модальные диалоги в smoke никто не закроет — подменяем (маршруты main_qt).
# choice: стартовые задачи (START-1) на свежем профиле показывают диалог
# сроков доп. соглашений — подмена не даёт смоку зависнуть; запись — для U9.
CHOICES: list[tuple] = []
_CHOICE_RESULT = None
mq.qt_dialogs.alert = lambda *args, **kwargs: ALERTS.append(args)
mq.qt_dialogs.confirm = lambda *args, **kwargs: True


def _fake_choice(*args, **kwargs):
    CHOICES.append(args)
    return _CHOICE_RESULT


mq.qt_dialogs.choice = _fake_choice


class _SyncFactory:
    """Фабрика потока, исполняющая воркер синхронно (подмена для смоука).

    Как RecordingFactory в test_import_controller: воркер отрабатывает
    внутри start(), очередь опрашивается tick() вручную — прогон
    детерминирован без реальных потоков.
    """

    def __call__(self, target=None, args=(), daemon=None, **_kw):
        self._target = target
        self._args = args
        return self

    def start(self) -> None:
        self._target(*self._args)

qt_app = QApplication.instance() or QApplication(sys.argv)

# ---------- 1. Старт каркаса ----------
check(app_common.APP_UI_FLAVOR == "qt", "app_common: флейвор сборки — qt (Tk-слой удалён пост-M8)")
check(mq.UI_FLAVOR == "qt", "каркас Qt: признак интерфейса qt")

ctrl = mq.AppController(qt_app)

# Системный шелл отключён — как alert (раздел 4) и сеть (env-глушка выше).
# Диагноз: os.startfile (shell_open.open_file_system:205) на windows-latest
# зависает навсегда — ShellExecute ждёт DDE-клиента, а у раннера нет Word и
# ассоциаций .docx; сохранение договора (M6) открывает файл системным
# приложением (дамп faulthandler, diag 46373424231:
# shell_open.py:205 ← main_qt.py:738 ← document_page_qt.py:639 ← smoke:565).
# Smoke сам ShellExecute не проверяет — подмена на классе покрывает и
# «перезапуск» ctrl2 (раздел 7). Локально (с Word) поведение не трогаем.
mq.AppController.open_file = lambda self, file_path: True

check(ctrl.window.windowTitle() == single_instance.WINDOW_TITLE,
      "каркас: заголовок окна совпадает с контрактом single_instance (FindWindow)")
check(ctrl.nav.count() == len(mq.NAV_PAGES) == 6,
      "каркас: 6 разделов в панели, состав NAV_PAGES не менялся (паритет 2.28.2)")
check(tuple(ctrl.nav.keys()) == mq.NAV_ORDER
      and ctrl.nav.button("registry") is not None,
      "каркас: визуальный порядок панели — NAV_ORDER (Реестр → Создать → Настройки)")
check(ctrl.nav.checked_key() == "registry",
      "каркас: активный пункт панели — «Реестр»")
check(ctrl.current_page == mq.DEFAULT_PAGE == "registry",
      "каркас: стартовый раздел — «Реестр» (редизайн UI)")
_caption = ctrl.nav.findChild(QLabel, "navGroupCaption")
_separator = ctrl.nav.findChild(QFrame, "navSeparator")
check(_caption is not None and _caption.text() == "Создать"
      and _separator is not None,
      "каркас: подпись группы «Создать» и разделитель в панели навигации")
check(ctrl.window.minimumSize().width() == mq.MIN_WINDOW_WIDTH
      and ctrl.window.minimumSize().height() == mq.MIN_WINDOW_HEIGHT,
      "каркас: минимальный размер окна 1120×620 (как Tk)")
check(ctrl.store is not None and hasattr(ctrl.store, "status_counts"),
      "каркас: DataStore подключён и принадлежит каркасу")
check(not os.path.exists(os.path.join(storage.data_dir(), "settings.json")),
      "профиль: settings.json при старте не создаётся (контракт первой установки)")

ctrl.window.show()
qt_app.processEvents()

# ---------- 2. Статус и хранилище ----------
check("Контрагентов: 0" in ctrl.status_label.text(), "статус: пустой реестр в футере")

# ---------- 2a. Пустое состояние «Сначала добавьте контрагента» ----------
# Редизайн UI: без контрагентов страницы документов показывают пустое
# состояние; кнопка ведёт на карточку с «← Назад», guard несохранённых
# работает на обоих маршрутах (отмена/успех). Успешное сохранение из
# пустого состояния создаёт первого smoke-контрагента и возвращает на
# исходную страницу с переносом выбора.
check(ctrl.contract_flow.body_stack.currentIndex() == 1
      and ctrl.spec_flow.body_stack.currentIndex() == 1,
      "пустое состояние: страницы документов показывают «Сначала добавьте контрагента»")
_es_button = next(
    b for b in ctrl.contract_flow.body_stack.widget(1).findChildren(QPushButton)
    if b.text() == "Добавить контрагента"
)
_es_button.click()
check(ctrl.current_page == "counterparty"
      and ctrl.counterparty_flow.back_button.isVisible(),
      "пустое состояние: переход к карточке, кнопка «← Назад» видна")
_prev_confirm_es = mq.qt_dialogs.confirm
mq.qt_dialogs.confirm = lambda *a, **k: False  # guard-отказ: остаёмся
ctrl.counterparty_flow.entries["ooo"]["Сокращенное название компании"].set_text(
    "ООО Черновик")
ctrl.counterparty_flow.back_button.click()
check(ctrl.current_page == "counterparty",
      "пустое состояние: guard-отказ — остались на карточке (данные не потеряны)")
mq.qt_dialogs.confirm = _prev_confirm_es
ctrl.counterparty_flow.back_button.click()
check(ctrl.current_page == "contract"
      and ctrl.store.active_counterparties() == []
      and ctrl.contract_flow.body_stack.currentIndex() == 1,
      "пустое состояние: отмена — возврат без изменений")
_es_button.click()
_m4_card = {
    "ИНН": "2540166702", "КПП": "254001001", "ОГРН": "1035001234564",
    "Полное название компании (Покупатель)": "ООО Ромашка (smoke_qt)",
    "Сокращенное название компании": "ООО Ромашка",
    "ФИО директора": "Иванов Иван Иванович", "Основание действий": "Устав",
    "Юридический адрес": "г. Москва, ул. Ленина, д. 1",
    "Фактический адрес": "г. Москва, ул. Ленина, д. 1",
    "Email": "info@romashka.ru", "Телефон": "+7 (912) 345-67-89",
    "Расчётный счёт": "40702810123456789012",
    "Корреспондентский счёт": "30101810100000000225",
    "Название банка": "ПАО Сбербанк", "БИК": "044525225",
}
for _key, _value in _m4_card.items():
    _adapter = ctrl.counterparty_flow.entries["ooo"].get(_key)
    if _adapter is not None:
        _adapter.set_text(_value)
ctrl.counterparty_flow.save_card()
check(ctrl.current_page == "contract"
      and ctrl.contract_flow.body_stack.currentIndex() == 0
      and not ctrl.counterparty_flow.back_button.isVisible(),
      "пустое состояние: успех — возврат на «Договор», пустое состояние снято")
check(ctrl.current_party_id is not None
      and "добавлен в реестр" in ctrl.toast_label.text(),
      "пустое состояние: контрагент текущий (set_current_party), честный тост")
# Форма после сохранения остаётся заполненной (baseline сброшен — «чистая»);
# секция M4 ниже тестирует валидацию ПУСТОЙ карточки — поля очищаются.
for _es_key, _es_value in _m4_card.items():
    _adapter = ctrl.counterparty_flow.entries["ooo"].get(_es_key)
    if _adapter is not None:
        _adapter.set_text("")

# Первый контрагент реестра — из потока пустого состояния.
_party = ctrl.store.active_counterparties()[0]
ctrl.refresh_status()
check("Контрагентов: 1" in ctrl.status_label.text(),
      "статус: счётчик контрагентов из store")
check(ctrl.select_page("registry") is None and ctrl.current_page == "registry",
      "навигация: переключение раздела")
ctrl.select_page("spec")

# ---------- 3. Тост ----------
ctrl.notify("Smoke-каркас: документ сохранён", path="/tmp/smoke_qt_example.docx")
check(ctrl.toast.isVisible(), "тост: показывается")
check(ctrl.toast_open.isVisible() and ctrl.toast_folder.isVisible(),
      "тост: действия «Открыть»/«Показать в папке» при path")
ctrl._hide_toast()
check(not ctrl.toast.isVisible(), "тост: скрыт по команде")

# ---------- 4. Диалоги подменены и не блокируют ----------
ctrl.alert(ctrl.window, "Проверка", "Сообщение алерта", "error")
check(len(ALERTS) == 1, "диалоги: подмена alert не блокирует прогон")

# ---------- 5. Таймеры опроса ----------
_ticks: list[int] = []
ctrl.add_poll_timer("smoke_probe", 15, lambda: _ticks.append(1))
check(ctrl._timers["smoke_probe"].isActive(), "таймеры: poll-таймер запущен")


def _spin_for(ms: int) -> None:
    loop_timer = QTimer()
    loop_timer.setSingleShot(True)
    loop_timer.timeout.connect(qt_app.quit)
    loop_timer.start(ms)
    qt_app.exec()


_spin_for(120)
check(len(_ticks) >= 3, f"таймеры: poll-таймер тикает ({len(_ticks)} тиков за 120 мс)")
ctrl.stop_poll_timer("smoke_probe")
_frozen = len(_ticks)
_spin_for(80)
check(len(_ticks) == _frozen, "таймеры: stop_poll_timer останавливает опрос")

# ---------- 6. Perf-каналы старта (EWDOCHUB_PERF_LOG=1 включён выше) ----------
ctrl._emit_startup_perf()
qt_app.processEvents()
perflog.flush()
check(os.path.exists(perflog.perf_path()), "perf: журнал создан при EWDOCHUB_PERF_LOG=1")
with open(perflog.perf_path(), encoding="utf-8") as fh:
    _perf = fh.read()
check("startup.built" in _perf, "perf: событие startup.built записано")
check("startup.ready" in _perf, "perf: событие startup.ready записано")

# ---------- 7. Тема: переключение и переживание перезапуска ----------
check(qt_theme.current_mode() == "light", "тема: стартовая светлая (пустой settings.json)")
ctrl.set_theme("dark")
check(qt_theme.current_mode() == "dark", "тема: переключение на тёмную")
with open(app_common.settings_path(), encoding="utf-8") as fh:
    _settings = json.load(fh)
check(_settings.get("theme") == "dark", "тема: ключ settings.json «theme» — прежний, dark")
ctrl2 = mq.AppController(qt_app)  # «перезапуск»: новый каркас на том же профиле
check(qt_theme.current_mode() == "dark", "тема: тёмная переживает пересоздание каркаса")
ctrl2.set_theme("light")
check(app_common.load_settings().get("theme") == "light", "тема: возврат на светлую сохранён")

# ---------- 7b. Компоновка форм: две панели ↔ вкладки (редизайн UI) ----------
# Порог app_common.DUAL_PANE_MIN_WIDTH по рабочей ширине страницы
# (окно − сайдбар 210 − отступы 48): 1280→1022 — панели, 1120→862 — вкладки.
# Экран CI-раннера Windows уже 1280 лог. px — окно обрезается до 1120
# (Qt warning QWindowsWindow::setGeometry on "HyperVMonitor", CI #83),
# поэтому широкая ширина берётся по достижимому максимуму экрана; при
# рабочей ширине ниже порога контракт проверяется «режим соответствует
# фактической ширине», а видимость колонки «Поля» — в обоих режимах.
# После _spin_for (первый exec) offscreen-платформа сообщает окно скрытым —
# перепоказ, чтобы Resize доставлялся страницам.
ctrl.window.show()
qt_app.processEvents()
# Обрезка запрошенного размера — поведение Windows (экран раннера уже
# 1280: окно ужимается до минимума 1120, CI #83); на Linux/offscreen
# окна могут быть больше экрана — остаётся полный BASE.
if sys.platform == "win32":
    _wide = min(mq.BASE_WIDTH,
                ctrl.window.screen().availableGeometry().width() - 32)
else:
    _wide = mq.BASE_WIDTH
ctrl.window.resize(_wide, mq.BASE_HEIGHT)
qt_app.processEvents()
ctrl.select_page("contract")
if ctrl.contract_flow.page.width() - 48 >= app_common.DUAL_PANE_MIN_WIDTH:
    check(ctrl.contract_flow.form_body.mode == "panes",
          "компоновка: широкое окно — две панели (рабочая ≥ 920)")
    check(ctrl.contract_flow.form_body._fields.isVisible()
          and ctrl.contract_flow.form_body._preview.isVisible(),
          "компоновка: обе панели договора видимы после возврата из вкладок "
          "(регрессия «пустой страницы» 04.12.2026)")
    check(ctrl.contract_flow.form_body._fields.x()
          < ctrl.contract_flow.form_body._preview.x(),
          "компоновка: колонки рядом — поля слева, предпросмотр справа")
else:
    check(ctrl.contract_flow.form_body.mode == "tabs",
          "компоновка: экран ниже порога — вкладки (режим по ширине)")
    check(ctrl.contract_flow.form_body._fields.isVisible(),
          "компоновка: колонка «Поля» видна текущей вкладкой (04.12.2026)")
ctrl.window.resize(mq.MIN_WINDOW_WIDTH, mq.MIN_WINDOW_HEIGHT)
qt_app.processEvents()
check(ctrl.contract_flow.form_body.mode == "tabs"
      and [ctrl.contract_flow.form_body.tabs.tabText(i)
           for i in range(ctrl.contract_flow.form_body.tabs.count())]
      == ["Поля", "Предпросмотр"],
      "компоновка: минимальное окно 1120 — вкладки «Поля»/«Предпросмотр»")
ctrl.select_page("spec")
check(ctrl.spec_flow.form_body.mode == "tabs"
      and ctrl.spec_flow.form_body.tabs.tabText(1) == "Позиции и печатная форма",
      "компоновка: спецификация — «Поля»/«Позиции и печатная форма»")
ctrl.window.resize(_wide, mq.BASE_HEIGHT)
qt_app.processEvents()
if ctrl.spec_flow.page.width() - 48 >= app_common.DUAL_PANE_MIN_WIDTH:
    check(ctrl.spec_flow.form_body.mode == "panes",
          "компоновка: возврат к широкому окну — панели")
    check(ctrl.spec_flow.form_body._fields.isVisible()
          and ctrl.spec_flow.form_body._preview.isVisible(),
          "компоновка: панели спецификации видимы после возврата из вкладок")
else:
    check(ctrl.spec_flow.form_body.mode == "tabs",
          "компоновка: экран ниже порога — спецификация остаётся во вкладках")
ctrl.select_page("contract")
if ctrl.contract_flow.page.width() - 48 >= app_common.DUAL_PANE_MIN_WIDTH:
    check(ctrl.contract_flow.form_body.mode == "panes",
          "компоновка: договор после смены режимов — панели")
    check(ctrl.contract_flow.form_body._fields.isVisible()
          and ctrl.contract_flow.form_body._preview.isVisible(),
          "компоновка: панели договора видимы после повторной смены режимов")
else:
    check(ctrl.contract_flow.form_body.mode == "tabs"
          and ctrl.contract_flow.form_body._fields.isVisible(),
          "компоновка: договор на узком экране — вкладки, колонка «Поля» видна")
ctrl.select_page("spec")

# ---------- 8. Выход: закрытие окна завершает цикл событий ----------
QTimer.singleShot(150, ctrl.window.close)
_exit_code = ctrl.run()
check(_exit_code == 0, f"выход: QApplication.exec вернул 0 (получено {_exit_code})")
check(ctrl._timers == {}, "выход: таймеры опроса остановлены при закрытии")
check(not ctrl.window.isVisible(), "выход: окно закрыто")

# ---------- 9. Журналы ----------
check(os.path.exists(applog.log_path()), "журналы: app.log создан в профиле")
with open(applog.log_path(), encoding="utf-8") as fh:
    _log = fh.read()
# Ожидаемая строка старта — из единого источника версии (литерал
# «2.28.2-qt» ломался на каждом бампе; найдено релизным прогоном 2.29.0).
_expect_start = f"Запуск EW.DocHub {app_common.APP_VERSION}-{mq.UI_FLAVOR}"
check(_expect_start in _log,
      f"журналы: строка старта с версией-флейвором «{_expect_start}»")
check("Каркас Qt построен" in _log, "журналы: построение каркаса записано")
check("Каркас Qt закрыт" in _log, "журналы: закрытие каркаса записано")
check(os.path.exists(os.path.join(applog.log_dir(), applog.CRASH_FILE_NAME)),
      "журналы: crash.log создан (faulthandler включён)")

# ---------- 10. База: совместимость с Tk-сборкой ----------
check(os.path.exists(storage.db_path()), "хранилище: база SQLite создана")
with sqlite3.connect(storage.db_path()) as _conn:
    _meta = dict(_conn.execute("SELECT key, value FROM meta"))
check(int(_meta.get("schema_version", "0")) == storage.SQLITE_SCHEMA_VERSION,
      "хранилище: schema_version не изменён (Схема данных — запрет раздела З)")

# ---------- 11. Второй экземпляр: контракт блокировки ----------
check(single_instance.mutex_name().startswith("Global\\EWDocHub_SingleInstance"),
      "single instance: имя мьютекса данных прежнее")
check(single_instance.INSTALLER_MUTEX_NAME == "Global\\EWDocHub_InstallerMutex",
      "single instance: инсталляторный мьютекс прежний (AppMutex Inno Setup)")
if sys.platform == "win32":
    _lock1 = single_instance.InstanceLock()
    _lock2 = single_instance.InstanceLock()
    check(_lock1.acquire() is True, "single instance: первый экземпляр блокирует")
    check(_lock2.acquire() is False, "single instance: второй экземпляр в процессе отклонён")
    _lock1.release()

# ---------- 12. Спецификация CP1 (M3) ----------
# Живая страница заменяет плейсхолдер; диалоги подменены выше (confirm=True).
qapp = qt_app  # имя разделов CP1 — как в тестах pytest-qt

# Буфер обмена (релизный прогон v2.29.0): на Windows-раннере CI чтение
# OS-буфера в RDP-сессии может блокировать OleGetClipboard — smoke проверяет
# план вставки/лимит/сообщения (spec_table_core.paste_plan), а не интеграцию
# с ОС-буфером. Подменяем QClipboard памяти-двойником для обоих сценариев
# вставки ниже (продукт не тронут: в живом приложении с event loop буфер
# работает штатно).
class _FakeClipboard:
    def __init__(self) -> None:
        self._text = ""

    def setText(self, text: str) -> None:  # noqa: N802 — Qt-имя
        self._text = text

    def text(self) -> str:
        return self._text

_fake_clipboard = _FakeClipboard()
QApplication.clipboard = (  # type: ignore[assignment]
    lambda *a, **k: _fake_clipboard
)
check(ctrl.pages["spec"] is ctrl.spec_flow.page,
      "CP1: страница «Спецификация» живая (плейсхолдер заменён)")
check(ctrl.stack.currentWidget() is ctrl.spec_flow.page,
      "CP1: активный раздел каркаса — «Спецификация»")
check(not ctrl.spec_flow.preview_text.toPlainText().startswith("Не удалось"),
      "CP1: предпросмотр собран без ошибки сборки")

# Контрагент раздела 2 + договор-основание — контекст страницы (п. 4.2).
_contract_rec = ctrl.store.add_document(
    storage.KIND_CONTRACT, _party["id"], "516", "10 января",
    data=dict(_party.get("fields", {})),
    extra={"day": "10", "month": "января", "is_ip": False},
    text="",
)
ctrl.spec_flow.refresh_parties()
qapp.processEvents()
check(ctrl.spec_flow.contract_combo.currentText() == "№ 516 от 10 января",
      "CP1/п. 4.2: договор-основание подставлен автоматически")

# PERF-1: вставка 600 строк из Excel даёт 500 и честное сообщение.
_confirms_m3: list[tuple] = []
mq.qt_dialogs.confirm = lambda *a, **k: _confirms_m3.append(a) or True
qapp.clipboard().setText("\n".join(
    f"Позиция {n}\t1\tшт\t10" for n in range(1, 601)
))
import time as _time
_paste_started = _time.perf_counter()
ctrl.spec_flow.table.paste_clipboard()
_paste_ms = (_time.perf_counter() - _paste_started) * 1000.0
print(f"perf: вставка 500 строк в Qt-таблицу — {_paste_ms:.1f} мс "
      "(порог выставляется после К-2; Windows-замер — runbook M3)")
check(ctrl.spec_flow.table.rowCount() == 500,
      "CP1/PERF-1: вставка 600 строк даёт ровно 500")
check("Вставлено 500" in ctrl.toast_label.text()
      and "отброшено 100" in ctrl.toast_label.text(),
      "CP1/PERF-1: сообщение «вставлено 500, отброшено 100» — тостом")

# U12: итог под таблицей — один spec_total с печатной формой.
qapp.clipboard().setText("Кабель ВВГнг 3х2.5\t120\tм\t85,5\n")
ctrl.spec_flow.table.paste_clipboard()
check(ctrl.spec_flow.totals_label.text() == "Позиций: 10 · Итого: 10260,00",
      "CP1/U12: итог под таблицей = spec_total позиций (10260,00)")

# Предпросмотр из шаблона + сохранение (транзакция сервисного слоя).
# Папка документов изолируется в профиль смоука (не трогаем «Документы»
# реального пользователя — профиль прогона, раздел Е).
_docs_dir = os.path.join(os.environ["APPDATA"], "documents_smoke")
os.makedirs(_docs_dir, exist_ok=True)
# Пост-M8 (объединение documents_dir): сохранение резолвит папку через
# shell_open.documents_dir_for_save(app.settings) — зададим её настройкой,
# тот же маршрут, что и страница «Настройки» (подмена атрибута потока
# больше не является швом сохранения).
ctrl.save_setting("documents_dir", _docs_dir)
ctrl.spec_flow.number_entry.setText("1")
qapp.processEvents()
ctrl.spec_flow.flush_spec_preview()
check("СПЕЦИФИКАЦИЯ" in ctrl.spec_flow.preview_text.toPlainText(),
      "CP1: предпросмотр — печатная форма из шаблона spec_template.docx")
ctrl.spec_flow.save_spec()
_spec_docs = [d for d in ctrl.store.documents if d["kind"] == storage.KIND_SPEC]
check(len(_spec_docs) == 1, "CP1: сохранение — запись в реестре")
check(ctrl.store.get_document(_spec_docs[0]["id"]) is not None
      and os.path.isdir(ctrl.spec_flow.documents_dir()),
      "CP1: транзакция завершена — запись и папка документов на месте")
check("Спецификация № 1" in ctrl.toast_label.text(),
      "CP1: честное сообщение сохранения с номером")
check(ctrl.spec_flow.is_form_dirty() is False,
      "CP1: после сохранения форма «чистая» (baseline пересчитан)")

# Защита несохранённых при закрытии (п. 4.4) — на «перезапущенном» каркасе.
# Редизайн UI: стартовый раздел — «Реестр»; «грязную» форму закрываемого
# окна надо сначала сделать текущей (guard смотрит на текущую страницу).
ctrl2.select_page("spec")
ctrl2.spec_flow.number_entry.setText("2")
check(ctrl2.spec_flow.is_form_dirty() is True,
      "CP1: правка номера — «грязная» форма")
_ctrl2_confirms: list[tuple] = []


def _recording_confirm(*args, **kwargs):
    _ctrl2_confirms.append(args)
    return True


_prev_confirm = mq.qt_dialogs.confirm
mq.qt_dialogs.confirm = _recording_confirm
ctrl2.window.show()
qapp.processEvents()
ctrl2.window.close()
qapp.processEvents()
mq.qt_dialogs.confirm = _prev_confirm
check(any("Несохранённые изменения" == str(a[1]) for a in _ctrl2_confirms),
      "CP1/п. 4.4: закрытие с «грязной» формой — подтверждение")
check(not ctrl2.window.isVisible(),
      "CP1/п. 4.4: окно закрыто после подтверждения")

# ---------- 13. Карточка контрагента M4 ----------
# Страница «Добавить контрагента» живая; диалоги подменены выше.
check(ctrl.pages["counterparty"] is ctrl.counterparty_flow.page,
      "M4: страница «Добавить контрагента» живая (плейсхолдер заменён)")
check(ctrl.counterparty_flow.current_mode() == "ooo"
      and "ОГРНИП" not in ctrl.counterparty_flow.entries["ooo"],
      "M4: состав полей ООО — Tk-паритет (без ОГРНИП)")
ctrl.counterparty_flow.on_type_change("ИП")
check(ctrl.counterparty_flow.current_mode() == "ip"
      and ctrl.counterparty_flow.stack.currentIndex() == 1,
      "M4: переключение типа карточки ООО/ИП")
check(F.FACT_ADDRESS not in ctrl.counterparty_flow.entries["ip"],
      "M4: у ИП фактический адрес повторяет юридический (отдельного поля нет)")
ctrl.counterparty_flow.on_type_change("Юр. лицо")

# Валидация: пустая карточка — подсветка + алерт, запись не создаётся.
ctrl.counterparty_flow.save_card()
check(any("Ошибки в данных" == str(a[1]) for a in ALERTS),
      "M4: сохранение пустой карточки — алерт «Ошибки в данных»")
check(ctrl.counterparty_flow.error_labels["ooo"][F.INN].text() == "Заполните поле",
      "M4: подсветка обязательного поля «Заполните поле»")

# U8 без ключа: запрос не стартует, сообщение понятное.
ctrl.counterparty_flow.entries["ooo"]["ИНН"].set_text("7701234567")
ctrl.dadata_flow.fill_from_inn()
check(any("Нет API-ключа" == str(a[1]) for a in ALERTS),
      "M4/U8: без ключа DaData — понятная ошибка, запрос не стартует")
check(ctrl.dadata_flow.busy is False, "M4/U8: busy сброшен после отказа ключа")

# Успешное сохранение карточки (реквизиты с валидными контрольными цифрами).
_m4_card = {
    "ИНН": "2540123459", "КПП": "254001001", "ОГРН": "1035001234564",
    "Полное название компании (Покупатель)": "ООО «Ландыш» (smoke_qt)",
    "Сокращенное название компании": "ООО «Ландыш»",
    "ФИО директора": "Смирнов Смирн Смирнович", "Основание действий": "Устав",
    "Юридический адрес": "690000, г. Владивосток, ул. Светланская, д. 3",
    "Фактический адрес": "690000, г. Владивосток, ул. Светланская, д. 3",
    "Email": "landysh@example.ru", "Телефон": "+7 (912) 345-67-89",
    "Расчётный счёт": "40702810123456789012",
    "Корреспондентский счёт": "30101810100000000225",
    "Название банка": "ПАО Сбербанк", "БИК": "044525225",
}
for _key, _value in _m4_card.items():
    _adapter = ctrl.counterparty_flow.entries["ooo"].get(_key)
    if _adapter is not None:
        _adapter.set_text(_value)
ctrl.counterparty_flow.save_card()
_m4_parties = ctrl.store.active_counterparties()
check(len(_m4_parties) == 2, "M4: карточка сохранена в реестр (2 контрагента)")
check(ctrl.current_party_id == _m4_parties[-1]["id"]
      and ctrl.current_page == "spec",
      "M4: после сохранения — контрагент текущий, раздел «Спецификация»")
check("добавлен в реестр" in ctrl.toast_label.text(),
      "M4: честное сообщение добавления")
check(ctrl.counterparty_flow.is_form_dirty() is False,
      "M4: после сохранения карточка «чистая» (baseline пересчитан)")

# Окно правки карточки: точка входа — реестр; кнопка «Редактировать карточку»
# на панели «Документ для» страницы «Спецификация» убрана (задача 3 п. 2.33).
import counterparty_page_qt as _cpq  # noqa: E402
_rec_edit = ctrl.store.get_counterparty(_m4_parties[-1]["id"])
_cpq.open_edit_dialog(ctrl, _rec_edit)
_edit_dialogs = ctrl.window.findChildren(QDialog)
check(len(_edit_dialogs) == 1, "M4: окно правки карточки открывается (реестр)")
_edit_dialogs[0].entries[F.DIRECTOR].set_text("Кузнецов Кузьма Кузьмич")
_edit_dialogs[0].save()
check(ctrl.store.get_counterparty(_m4_parties[-1]["id"])["fields"][F.DIRECTOR]
      == "Кузнецов Кузьма Кузьмич", "M4: правка карточки — реквизит обновлён")
check("обновлена" in ctrl.toast_label.text(),
      "M4: честное сообщение правки (документы не изменялись)")
_edit_dialogs[0].deleteLater()

# Защита страницы п. 4.4: Ctrl+S на «грязной» карточке (новый ИНН — без
# диалога дубликата, п. 4.1).
ctrl.select_page("counterparty")
ctrl.counterparty_flow.entries["ooo"][F.DIRECTOR].set_text("Одинцов Один Одинович")
ctrl.counterparty_flow.entries["ooo"][F.INN].set_text("7701234560")
ctrl.counterparty_flow.entries["ooo"][F.SHORT_NAME].set_text("ООО «Незабудка» (smoke_qt)")
check(ctrl.counterparty_flow.is_form_dirty() is True,
      "M4: правка карточки — страница «грязная»")
ctrl.save_current_page()
check(len(ctrl.store.active_counterparties()) == 3,
      "M4/Ctrl+S: сохранение карточки по Ctrl+S")
check(ctrl.counterparty_flow.is_form_dirty() is False,
      "M4/Ctrl+S: после сохранения страница «чистая»")


# ---------- 14. Реестр M5 (TREE-1) ----------
# Синхронная замена DeferredDelete: диалог M4 ещё не уничтожен к этому месту.
QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
qapp.processEvents()
check(ctrl.pages["registry"] is ctrl.registry_flow.page,
      "M5: страница «Реестр» живая (плейсхолдер заменён)")
ctrl.select_page("registry")
check(ctrl.registry_flow._registry_rendered is True,
      "M5: ленивый рендер — список построен при открытии страницы")
_model = ctrl.registry_flow.table.model
_m5_ids = [rec["id"] for rec in ctrl.store.active_counterparties()]
check(_model.order() == tuple(f"p:{i}" for i in _m5_ids),
      "M5: модель строк = данным (3 контрагента, iid «p:<id>»)")
check(ctrl.registry_flow._registry_caption.text() == f"Контрагенты ({len(_m5_ids)})",
      "M5: подпись списка «Контрагенты (N)»")

# Поиск по ИНН (цифры запроса — подстрока ИНН, Tk-контракт).
ctrl.registry_flow.search_edit.setText("234560")
ctrl.registry_flow.apply_filter()
check(len(_model.order()) == 1,
      "M5/U11: поиск по ИНН фильтрует на лету (placeholder, Enter — сразу)")
ctrl.registry_flow.search_edit.clear()
ctrl.registry_flow.apply_filter()

# Выделение и панель действий (V3).
ctrl.registry_flow.on_tree_select(f"p:{_m5_ids[0]}")
check(ctrl.registry_flow._registry_action_btn1.text() == "Редактировать"
      and ctrl.registry_flow._registry_action_btn2.text() == "Удалить",
      "M5/V3: панель действий контрагента — «Редактировать»/«Удалить»")

# «Редактировать» — окно правки M4 из реестра.
ctrl.registry_flow.run_action("party", ctrl.store.get_counterparty(_m5_ids[0]))
_m5_dialogs = ctrl.window.findChildren(QDialog)
check(len(_m5_dialogs) == 1, "M5: «Редактировать» открывает окно правки карточки")
_m5_dialogs[0].request_close()  # без изменений — закрывается сразу (DEF-1)
_m5_dialogs[0].deleteLater()
QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
check(len(ctrl.window.findChildren(QDialog)) == 0,
      "M5/DEF-1: окно правки без изменений закрывается без подтверждения")

# Delete через панель: подтверждение подменено (True) — мягкое удаление.
_m5_del = ctrl.store.get_counterparty(_m5_ids[1])
ctrl.registry_flow.run_action("party", _m5_del, second=True)
check("sec:trash" in _model.order() and f"tp:{_m5_ids[1]}" in _model.order(),
      "M5: «добавить 3, удалить 1» — секция «Корзина» совпадает с данными")
check(ctrl.registry_flow._registry_empty_trash_btn.isHidden() is False,
      "M5: кнопка «Очистить корзину» видна, когда корзина непуста")

# Восстановление из секции корзины.
_trashed = ctrl.store.trashed_counterparties()[0]
ctrl.registry_flow.on_tree_select(f"tp:{_trashed['id']}")
check(ctrl.registry_flow._registry_action_btn1.text() == "Восстановить",
      "M5/V3: панель записи корзины — «Восстановить»/«Удалить навсегда»")
ctrl.registry_flow.run_action("trash_party", _trashed)
check(_model.order() == tuple(f"p:{i}" for i in _m5_ids),
      "M5: «восстановить 1» — отображение совпадает с данными")

# Мультивыбор (Ctrl/Shift+ЛКМ): счётчик панели, массовое удаление/восстановление.
ctrl.registry_flow.table.set_selection(
    [f"p:{_m5_ids[0]}", f"p:{_m5_ids[1]}", f"p:{_m5_ids[2]}"])
ctrl.registry_flow.refresh_selection()
check(ctrl.registry_flow._registry_actions_hint.text() == "Выбрано записей: 3"
      and ctrl.registry_flow._registry_action_btn2.text() == "Удалить (3)",
      "M5/мультивыбор: панель — счётчик и массовое «Удалить (N)»")
check(ctrl.registry_flow.delete_selected() is True
      and len(ctrl.store.trashed_counterparties()) == 3,
      "M5/мультивыбор: Delete перемещает все выделенные записи в корзину")
ctrl.registry_flow.refresh()
_tp_multi = [r["id"] for r in ctrl.store.trashed_counterparties()]
ctrl.registry_flow.table.set_selection([f"tp:{i}" for i in _tp_multi])
ctrl.registry_flow.refresh_selection()
check(ctrl.registry_flow._registry_action_btn1.text() == "Восстановить (3)",
      "M5/мультивыбор: корзине — массовое «Восстановить (N)»")
for _tpid in _tp_multi:
    ctrl.lifecycle_flow.restore_counterparty(
        ctrl.store.get_counterparty(_tpid, include_deleted=True))
check(_model.order() == tuple(f"p:{i}" for i in _m5_ids),
      "M5/мультивыбор: массовое восстановление вернуло все записи")

# Drill «Документы — <имя>» и возврат кнопкой «← Назад» (Escape — U13).
ctrl.registry_flow.on_tree_activate(f"p:{_m5_ids[0]}")
check(ctrl.registry_flow._registry_title_label.text() == "Документы — ООО Ромашка",
      "M5/2.19.0: drill — заголовок «Документы — <имя>»")
check([col[1] for col in _model.columns] == [
    "Документ", "Дата документа", "Срок действия"],
      "M5/2.19.0: drill меняет набор колонок")
ctrl.registry_flow._registry_back_btn.click()
check(ctrl.registry_flow._registry_title_label.text() == "Реестр",
      "M5/2.19.0: «← Назад» возвращает к списку контрагентов")

# Кросс-база: операции реестра видны Tk-пути DataStore (обязательный тест M3+).
import sqlite3 as _sq
with _sq.connect(storage.db_path()) as _conn:
    _meta5 = dict(_conn.execute("SELECT key, value FROM meta"))
check(int(_meta5.get("schema_version", "0")) == storage.SQLITE_SCHEMA_VERSION,
      "M5: schema_version не изменён операциями реестра (запрет З.1)")


# ---------- 15. Полный маршрут M6: договор → доп. соглашение → спецификация → импорт → корзина → сверка ----------
# Сценарии Г #4, #5, #13, #14, #15, #16 одной цепочкой на живых страницах.
# Папка документов — настройка профиля (задана в блоке CP1 выше).

# --- Договор (Г #4): выбор по ИНН, сохранение, честное «сохранён», Word ---
ctrl.select_page("contract")
check(ctrl.pages["contract"] is ctrl.contract_flow.page,
      "M6/Г#4: страница «Договор поставки» живая (плейсхолдер заменён)")
ctrl.contract_flow.search_entry.setText("2540166702")
ctrl.contract_flow.find_party_by_inn(ctrl.contract_flow.search_entry)
check(ctrl.contract_flow.selected_party() is not None
      and ctrl.contract_flow.selected_party()["id"] == _m5_ids[0],
      "M6/Г#4/U3: поиск по ИНН подставил контрагента «ООО Ромашка»")
check(ctrl.additional_flow.party_combo.currentText()
      == ctrl.contract_flow.party_combo.currentText(),
      "M6/п. 4.2: выбор контрагента перенесён на страницу доп. соглашения")
ctrl.contract_flow.number_entry.setText("601")
ctrl.contract_flow.date_field.set_parts(day=10)
qapp.processEvents()
ctrl.contract_flow.preview_timer.stop()
ctrl.contract_flow.render_preview()
check(len(ctrl.contract_flow.preview_text.toPlainText()) > 500,
      "M6/Г#4: предпросмотр договора — печатная форма из шаблона")
ctrl.contract_flow.save_contract()
_m6_contracts = [d for d in ctrl.store.documents
                 if d["kind"] == storage.KIND_CONTRACT and d["number"] == "601"]
check(len(_m6_contracts) == 1, "M6/Г#4: договор № 601 — запись в реестре")
check("сохранён" in ctrl.toast_label.text() and "601" in ctrl.toast_label.text(),
      "M6/Г#4: честное «сохранён» с номером договора")
_m6_party_dir = os.path.join(_docs_dir, "ООО Ромашка")
check(any(os.path.exists(os.path.join(_m6_party_dir, name))
          for name in (os.listdir(_m6_party_dir) if os.path.isdir(_m6_party_dir) else [])),
      "M6/Г#4: файл договора записан в папку контрагента")

# --- Доп. соглашение (Г #5): договор-основание автоподставлен, «Действует до» ---
ctrl.select_page("additional")
check(ctrl.pages["additional"] is ctrl.additional_flow.page,
      "M6/Г#5: страница «Доп. соглашение» живая (плейсхолдер заменён)")
ctrl.additional_flow.refresh_parties()
check(ctrl.additional_flow.contract_combo.currentText() == "№ 516 от 10 января",
      "M6/п. 5.1: договор-основание подставлен автоматически (первый из реестра)")
check(ctrl.additional_flow.valid_entry.text() ==
      f"31.12.{datetime.now().year}",
      "M6/Г#5: «Действует до» по умолчанию — 31 декабря текущего года (2.18.0)")
ctrl.additional_flow.limit_entry.setText("10000")
check(ctrl.additional_flow.limit_entry.text() == "10 000",
      "M6: лимит форматируется с разрядами")
ctrl.additional_flow.term_entry.setText("10")
check("десять" in ctrl.additional_flow.words_label.text().lower(),
      "M6: срок прописью под полем отсрочки")
check("десять тысяч" in ctrl.additional_flow.limit_words_label.text().lower(),
      "M6: сумма прописью под полем лимита")
ctrl.additional_flow.valid_entry.setText("31.03.2027")
ctrl.additional_flow.save_additional()
_m6_addls = [d for d in ctrl.store.documents
             if d["kind"] == storage.KIND_ADDITIONAL]
check(len(_m6_addls) == 1, "M6/Г#5: доп. соглашение — запись в реестре")
check(_m6_addls[0]["extra"]["valid_until"] == "31.03.2027"
      and _m6_addls[0]["extra"]["valid_until_iso"] == "2027-03-31",
      "M6/Г#5/2.18.0: «Действует до» в extra — вид и ISO")
check("сохранено" in ctrl.toast_label.text(),
      "M6/Г#5: честное «сохранено» доп. соглашения")
check(ctrl.additional_flow.is_form_dirty() is False,
      "M6: после сохранения доп. соглашения форма «чистая»")

# --- Спецификация: третья запись маршрута к тому же контрагенту/договору ---
ctrl.select_page("spec")
ctrl.spec_flow.refresh_parties()
ctrl.spec_flow.number_entry.setText("2")
ctrl.spec_flow.flush_spec_preview()
ctrl.spec_flow.save_spec()
check(len([d for d in ctrl.store.documents
           if d["kind"] == storage.KIND_SPEC]) == 2,
      "M6/маршрут: вторая спецификация сохранена (маршрут полн)")

# --- Импорт пакета (Г #13): U9-сводка, реестр, unknown, отчёт с «Открыть реестр» ---
from docx import Document as _SmokeDoc  # noqa: E402
import document_importer as _di  # noqa: E402
import import_qt as _iq  # noqa: E402

_import_src = os.path.join(os.environ["APPDATA"], "import_source")
os.makedirs(_import_src, exist_ok=True)
_import_main = os.path.join(_import_src, "Договор поставки № 888.docx")
_d = _SmokeDoc()
_d.add_paragraph("ДОГОВОР ПОСТАВКИ № 888")
_d.add_paragraph("«11» января 2026 г.")
_d.add_paragraph("ООО «Ромашка-Импорт», именуемое в дальнейшем «Покупатель»,")
_d.add_paragraph("ИНН 2540123456, КПП 254001001")
_d.save(_import_main)
_m6_no_inn = []
for _n in (1, 2):
    # «Старые» файлы без ИНН: тип опознан (договор), реквизитов нет —
    # ok=True, recognized=False → контур U9 (файл требует решения).
    _p = os.path.join(_import_src, f"Договор поставки без ИНН {_n}.docx")
    _d = _SmokeDoc()
    _d.add_paragraph("ДОГОВОР ПОСТАВКИ")
    _d.add_paragraph("ООО «Старый пакет», именуемое в дальнейшем «Покупатель»")
    _d.save(_p)
    _m6_no_inn.append(_p)

import_qt_reports: list[tuple] = []
ctrl.import_flow.show_report = (
    lambda entries, summary: import_qt_reports.append((entries, summary)))
CHOICES.clear()
_CHOICE_RESULT = "create_by_name"
ctrl.import_flow.start([_import_main, *_m6_no_inn],
                       thread_factory=_SyncFactory())
ctrl.import_flow.tick()
qapp.processEvents()
_CHOICE_RESULT = None
check(len(CHOICES) >= 1
      and "файлов без ИНН" in str(CHOICES[-1][2]),
      "M6/Г#13/U9: серия файлов без ИНН — ОДИН диалог сводки")
check(len(CHOICES) == 1,
      "M6/U9: 3 файла — один пакетный диалог, без серии на каждый файл")
check(len(ctrl.store.active_counterparties()) == 5,
      "M6/Г#13: «Ромашка-Импорт» (по ИНН) + «Старый пакет» (по названию)")
check(len([d for d in ctrl.store.documents
           if d["kind"] == storage.KIND_CONTRACT]) >= 2
      and len(import_qt_reports) == 1,
      "M6/Г#13: пакет зарегистрирован, отчёт показан")
_entries_m6, _summary_m6 = import_qt_reports[0]
check("Добавлено документов: 3" in _summary_m6,
      "M6/Г#13: сводка импорта честная (3 добавлено, 2 новых контрагента)")
check(len(_entries_m6) == 3, "M6/п. 3.5: по каждому файлу строка отчёта")
_check_unknown = os.path.isdir(os.path.join(_docs_dir, "unknown"))
check(_check_unknown is False or os.listdir(os.path.join(_docs_dir, "unknown")) == [],
      "M6/п. 3.5: отклонённых файлов нет — все распознаны")

# Отчёт: диалог «Открыть реестр» (U10) — оболочка строится, кнопка ведёт в реестр.
_m6_report = _iq.ImportReportDialog(
    ctrl.window, _entries_m6, _summary_m6, storage.KIND_LABELS, ctrl.import_flow.open_registry)
check(_m6_report.open_registry_btn.text() == "Открыть реестр",
      "M6/U10: кнопка «Открыть реестр» в отчёте импорта")
_m6_report.deleteLater()
QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

# --- Корзина (Г #14): мягкое удаление импортированного договора и возврат ---
_ctrl_registry_model = ctrl.registry_flow.table.model
_m6_doc_to_trash = next(d for d in ctrl.store.documents
                        if d["kind"] == storage.KIND_CONTRACT
                        and d["number"] == "888")
ctrl.select_page("registry")
ctrl.registry_flow.refresh()
ctrl.registry_flow.run_action("doc", _m6_doc_to_trash, second=True)
check(ctrl.store.get_document(_m6_doc_to_trash["id"], include_deleted=True)
      .get("deleted_at") is not None,
      "M6/Г#14: документ в корзине (мягкое удаление)")
ctrl.registry_flow.run_action("trash_doc", _m6_doc_to_trash)
check(ctrl.store.get_document(_m6_doc_to_trash["id"]).get("deleted_at") is None,
      "M6/Г#14: документ восстановлен из корзины")
# TRASH-WARN: просроченная запись удаляется со сводкой в журнале.
_m6_trash_doc = ctrl.store.get_document(_m6_doc_to_trash["id"])
_m6_trash_doc["deleted_at"] = (
    datetime.now() - timedelta(days=storage.TRASH_RETENTION_DAYS + 5)
).isoformat(timespec="seconds")
_m6_warn_before = len(_log) if isinstance(_log, str) else 0
ctrl.cleanup_expired_trash(planned=1)
check(ctrl.store.get_document(_m6_doc_to_trash["id"]) is None,
      "M6/TRASH-WARN: просроченная запись корзины удалена")
check("Автоочистка корзины" in ctrl.toast_label.text(),
      "M6/TRASH-WARN: итог автоочистки в немодальном уведомлении")

# --- Сверка «реестр ↔ папка» (Г #15): сирота → баннер → «Восстановить в реестр» ---
_m6_orphan_dir = os.path.join(_docs_dir, "ООО Ромашка")
os.makedirs(_m6_orphan_dir, exist_ok=True)
_m6_orphan = os.path.join(_m6_orphan_dir, "Договор № 990 от июня.docx")
with open(_m6_orphan, "wb") as _fh:
    _fh.write(b"PK\x03\x04")
_CHOICE_RESULT = "restore"
CHOICES.clear()
ctrl.registry_flow.scan_consistency(orphans=[_m6_orphan])
_m6_banner_texts = [label.text() for label in ctrl.pages["registry"].findChildren(QLabel)]
check(any("файлов вне реестра: 1" in t for t in _m6_banner_texts),
      "M6/Г#15/DEF-3: баннер сирот над списком реестра")
ctrl.registry_flow.open_reconcile_dialog()
qapp.processEvents()
QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
_CHOICE_RESULT = None
check(len(CHOICES) == 1 and "Файлы вне реестра" == str(CHOICES[0][1]),
      "M6/Г#15: диалог разбора сирот показан")
check(any(d["number"] == "990" and d["extra"].get("restored")
          for d in ctrl.store.documents),
      "M6/Г#15: сирота восстановлена в реестр (тип и номер по имени файла)")
_m6_banner_texts = [label.text() for label in ctrl.pages["registry"].findChildren(QLabel)]
check(not any("файлов вне реестра" in t for t in _m6_banner_texts),
      "M6/Г#15: баннер исчез после разбора")

# --- Настройки (Г #16): тема, папка, ключ DaData (профиль смоука) ---
# Радиоиндикаторы могут отставать от фактической темы (смена была через
# другой каркас) — переключение идёт через страницу: light → dark.
ctrl.select_page("settings")
check(ctrl.pages["settings"] is ctrl.settings_flow.page,
      "M6/Г#16: страница «Настройки» живая (плейсхолдер заменён)")
ctrl.settings_flow._theme_light.setChecked(True)
ctrl.settings_flow._theme_dark.setChecked(True)
check(qt_theme.current_mode() == "dark"
      and app_common.load_settings().get("theme") == "dark",
      "M6/Г#16: смена темы со страницы сохраняется в settings.json")
check(ctrl.settings_flow._dadata_key_entry.echoMode()
      == QLineEdit.EchoMode.Password,
      "M6/Г#16: поле ключа DaData скрыт ввод (парольный режим)")
check(ctrl.settings_flow._documents_dir() == _docs_dir,
      "M6/Г#16: путь папки документов со страницы настроек")

# Пинг UI при фоновой сверке уже покрыт тестами startup_qt; здесь —
# контроль, что живые таймеры каркаса продолжают тикать после маршрута.
_ticks_m6: list[int] = []
ctrl.add_poll_timer("m6_probe", 15, lambda: _ticks_m6.append(1))
_spin_for(100)
check(len(_ticks_m6) >= 2,
      f"M6: таймеры каркаса отзывчивы после полного маршрута ({len(_ticks_m6)} тиков)")
ctrl.stop_poll_timer("m6_probe")

# --- Обновления (Г #17, M7): карточка «Обновлений», флейвор-ассеты ---
# Сеть заглушена env (EWDOCHUB_NO_UPDATE_CHECK=1 в шапке файла) —
# проверяются только разбор версий/ответа GitHub, выбор ассета по
# флейвору (И.2) и виджеты страницы; сетевые функции не вызываются.
import hashlib as _hashlib
import queue as _queue
import shutil as _shutil
import tempfile as _tempfile
import threading as _threading

import updater as _upd

check(hasattr(ctrl, "_update_check_button")
      and hasattr(ctrl, "_update_status_label"),
      "M7/Г#17: на «Настройках» есть кнопка проверки обновлений и статус версии")
check(str(app_common.APP_VERSION) in ctrl._update_status_label.text()
      and ctrl._update_status_label.text().endswith("-qt"),
      f"M7/Г#17: статус показывает версию с суффиксом флейвора "
      f"{app_common.APP_VERSION}-qt")
check(ctrl.settings_flow._update_auto_checkbox.isChecked() is True,
      "M7/Г#17: авто-проверка обновлений включена по умолчанию")
check(ctrl.update_flow.busy is False and ctrl.update_flow.result_queue is None,
      "M7/Г#17: глушилка EWDOCHUB_NO_UPDATE_CHECK отключила автопроверку при старте")
check(_upd.parse_version("v2.16.0") == (2, 16, 0)
      and _upd.is_newer("2.15", "2.15.0") is False
      and _upd.is_newer("2.16.0", "2.15.0") is True,
      "M7/Г#17: сравнение версий — v-префикс и выравнивание длины")
check(_upd.parse_release_payload({"tag_name": "v1.0", "draft": True}) is None
      and _upd.parse_release_payload({"tag_name": ""}) is None,
      "M7/Г#17: draft-релиз и ответ без тега не считаются релизом")
_upd_rel = _upd.parse_release_payload({
    "tag_name": "v2.29.0",
    "html_url": "https://example.com/release/v2.29.0",
    "assets": [
        {"name": "EW.DocHub-2.29.0-setup.exe",
         "browser_download_url": "https://example.com/EW.DocHub-2.29.0-setup.exe"},
        {"name": "EW.DocHub-2.29.0-qt-setup.exe",
         "browser_download_url": "https://example.com/EW.DocHub-2.29.0-qt-setup.exe"},
    ],
})
check(_upd_rel is not None and _upd_rel["version_str"] == "2.29.0"
      and _upd_rel["installers"]["qt"]["name"] == "EW.DocHub-2.29.0-qt-setup.exe",
      "M7/Г#17: из ответа GitHub извлекаются ассеты обоих флейворов")
check(_upd.installer_asset_for_flavor(_upd_rel, "qt")["url"]
      .endswith("2.29.0-qt-setup.exe")
      and _upd.installer_asset_for_flavor(_upd_rel, "tk")["url"]
      .endswith("2.29.0-setup.exe"),
      "M7/Г#17: ассет выбирается по флейвору сборки (И.2)")
_qt_only = _upd.parse_release_payload({
    "tag_name": "v2.29.0",
    "assets": [{"name": "EW.DocHub-2.29.0-qt-setup.exe",
                "browser_download_url": "https://example.com/EW.DocHub-2.29.0-qt-setup.exe"}],
})
check(_upd.installer_asset_for_flavor(_qt_only, "tk") == {},
      "M7/Г#17: чужой флейвор не скачивается (чужой ассет недоступен)")

_upd_settings: dict = {}
_upd.mark_checked(_upd_settings)
check(not _upd.auto_check_due(_upd_settings),
      "M7/Г#17: суточный троттлинг — сразу после проверки автопроверка не нужна")
check(_upd.check_enabled() is False,
      "M7/Г#17: check_enabled() видит env-глушку smoke-прогона")

# 2.18.0 (Tk-контракт): подтверждение → снимок реестра → тихий запуск
# установщика; приложение закрывается штатно (call_later(500)).
_inst_dir = os.path.join(_tempfile.gettempdir(), "EW.DocHub-smoke")
os.makedirs(_inst_dir, exist_ok=True)
_inst_path = os.path.join(_inst_dir, "EW.DocHub-2.29.0-qt-smoke-setup.exe")
with open(_inst_path, "wb") as _f:
    _f.write(b"setup-payload")
_smoke_launch: list = []
_orig_run = _upd.run_installer_command
_upd.run_installer_command = lambda path: _smoke_launch.append(path)
_smoke_closes: list = []
_orig_call_later = ctrl.call_later
ctrl.call_later = lambda ms, cb: _smoke_closes.append((ms, cb))
_upd_flow = ctrl.update_flow
_upd_flow.run_installer(_inst_path)
_upd.run_installer_command = _orig_run
ctrl.call_later = _orig_call_later
check(_smoke_launch == [_inst_path],
      "M7/Г#17: установщик запускается после подтверждения (run_installer)")
check(bool(_smoke_closes) and _smoke_closes[0][0] == 500,
      "M7/Г#17: закрытие приложения откладывается на 500 мс после запуска")

# 2.18.0 (Tk-контракт): рабочий поток скачивания отдаёт progress/phase/done
# при корректной сумме — сетевые функции подменены, потока нет (синхронно).
_rel = {"installer_name": "EW.DocHub-2.29.0-qt-smoke-setup.exe",
        "sums_url": "https://github.com/x/SHA256SUMS.txt"}
_digest = _hashlib.sha256(b"setup-payload").hexdigest()
_q = _queue.Queue()
_orig_dl = _upd.download_file
_orig_ft = _upd.fetch_text


def _fake_download(url, dest, **kwargs):
    # Стаб без сети: настоящий download_file создаёт каталог назначения
    # и отчитывается прогрессом — стаб повторяет оба контракта.
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    _cb = kwargs.get("progress_cb")
    if callable(_cb):
        _cb(0, len(b"setup-payload"))
        _cb(len(b"setup-payload"), len(b"setup-payload"))
    return _shutil.copy(_inst_path, dest)


_upd.download_file = _fake_download
_upd.fetch_text = lambda url: f"{_digest}  {_rel['installer_name']}"
_upd_flow._download_worker(
    _rel, "https://x/setup.exe", "EW.DocHub-2.29.0-qt-smoke-setup.exe",
    _threading.Event(), _q)
_upd.download_file = _orig_dl
_upd.fetch_text = _orig_ft
_kinds = []
while not _q.empty():
    _kinds.append(_q.get_nowait())
check(any(item[0] == "progress" for item in _kinds),
      "M7/Г#17: рабочий поток отчитывается событиями прогресса")
check(any(item[0] == "phase" for item in _kinds),
      "M7/Г#17: после скачивания идёт фаза проверки целостности")
check(any(item[0] == "done" for item in _kinds),
      "M7/Г#17: скачивание и проверка SHA-256 завершаются успехом")

# Окно скачивания: прогресс в МБ, закрытие окна = отмена (Tk-контракт
# WM_DELETE_WINDOW → cancel_download).
ctrl.update_flow.download_queue = _queue.Queue()
ctrl.update_flow.cancel_event = _threading.Event()
ctrl.update_flow._build_progress_window(
    {"version_str": "2.29.0", "tag": "v2.29.0"})
check(ctrl.update_flow.download_window is not None
      and ctrl.update_flow.download_window.isVisible(),
      "M7/Г#17: окно скачивания с прогрессом открыто")
ctrl.update_flow.download_window.set_progress(1024 * 1024, 20 * 1024 * 1024)
check("МБ" in ctrl.update_flow.download_window.status_label.text(),
      "M7/Г#17: прогресс скачивания отображается в МБ")
ctrl.update_flow.download_window.close()
check(ctrl.update_flow.cancel_event.is_set(),
      "M7/Г#17: закрытие окна скачивания = отмена загрузки")


# ---------- Сводка ----------
try:
    perflog.reset_for_tests()
except Exception:
    pass

print("SMOKE QT OK" if not FAILURES else "SMOKE QT FAILED")
if FAILURES:
    print(f"\n=== СВОДКА: {len(FAILURES)} из {_TOTAL_CHECKS} проверок не прошли ===")
    for _message in FAILURES:
        print(f"FAIL: {_message}")
    sys.exit(min(len(FAILURES), 100))
print(f"SMOKE QT OK: {_TOTAL_CHECKS} проверок")
