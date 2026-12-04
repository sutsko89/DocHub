"""Точка входа и каркас Qt-приложения EW.DocHub (этапы M2–M3 миграции Tk → PySide6).

Каркас по плану миграции (M2): QApplication, главное окно со
стандартной системной рамкой (нативные заголовок, «свернуть/развернуть/
закрыть», перенос, растягивание, прилипание и унос на второй монитор —
средствами Windows), панель разделов, футер со строкой статуса,
немодальный тост, модальные диалоги (qt_dialogs), темы light/dark
(qt_theme), журналы app.log и crash.log (faulthandler), защита от
второго экземпляра (single_instance, те же мьютексы, что у Tk-сборки),
загрузка settings.json (прежний ключ ``theme`` — профиль совместим с
Tk-сборкой), владелец DataStore, QTimer-инфраструктура опроса очередей
и perf-каналы ``startup.built`` / ``startup.ready``.

Этап M3 (контрольная точка CP1): живая страница «Спецификация»
(spec_page_qt.SpecPageController — заменяет плейсхолдер), Ctrl+S,
защита несохранённых данных при уходе со страницы и закрытии окна
(подтверждение, сбой чтения подписи = «грязная», п. 4.4), shell-хелперы
через GUI-free shell_open (точка M3 из докстринга M2).

Контракты из раздела Д плана, переносимые без изменений:

* любое касание виджетов — только главный поток Qt; фоновые воркеры
  (появятся в M4+ на месте Tk-контроллеров) кладут результаты в
  ``queue.Queue``, опрос — QTimer, не QThread («переписать заодно»
  запрещено планом, риск 6);
* владелец общего состояния — этот каркас (роль ``ContractApp`` в
  Tk-сборке): навигация, защита несохранённых, текущий контрагент;
  данные страниц — у их контроллеров; один ``DataStore`` на приложение,
  вызовы store — только из GUI-потока (STORE-1A);
* после CP1 реестр, карточка, импорт и настройки в Qt-сборке по-прежнему
  отсутствуют — разделы видны в панели, но сообщают «в разработке».

На Linux без X-сервера до импорта PySide6 выставляется платформа
``offscreen`` — каркасные тесты и smoke идут без дисплея, новые skip
для этого не вводятся.
"""

from __future__ import annotations

import os
import sys
import time

# Linux/macOS без дисплея: платформа offscreen до создания QApplication.
# На Windows ничего не переопределяется — там каркас идёт с нативной рамкой.
if sys.platform != "win32" and not os.environ.get("DISPLAY"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QMainWindow, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

import app_common
import applog
import backup
import counterparty_page_qt
import dadata_qt
import document_page_qt
import import_qt
import lifecycle_qt
import perflog
import qt_dialogs
import qt_theme
import registry_page_qt
import settings_page_qt
import shell_open
import single_instance
import startup_qt
import storage
import updater_qt
from services import resource_path
import spec_page_qt

# Признак интерфейса этой сборки (план И.2). Пост-M8 (удаление Tk-слоя)
# сборка одна: app_common.APP_UI_FLAVOR = "qt", здесь продублировано как
# первоисточник updater_qt.flavor. Отображение версии — «2.29.0-qt»;
# сравнение версий updater идёт по числовой части (M7).
UI_FLAVOR = "qt"

# Геометрия окна Qt-каркаса: значения Tk-сборки 2.28.2 повторены здесь,
# чтобы каркас выглядел соразмерно (Tk main.py удалён пост-M8). DPI
# масштабируется Qt нативно (К-4 — проверено на Windows, этап M2).
BASE_WIDTH = 1280
BASE_HEIGHT = 740
MIN_WINDOW_WIDTH = 1120
MIN_WINDOW_HEIGHT = 620

# Стартовый раздел (редизайн UI): приложение открывается «Реестром» —
# списком уже накопленных контрагентов и документов; создание документов —
# через группу «Создать» в панели разделов. Прежнее «spec» — наследие
# контрольной точки CP1 (M3), когда остальные страницы были плейсхолдерами.
DEFAULT_PAGE = "registry"

# Разделы панели: те же ключи, что у Tk NAV_PAGES (main.py), плюс этап
# миграции, на котором раздел стал живым. Подписи — из Tk-версии.
# Состав и порядок ключей заморожены как эталон паритета 2.28.2 —
# их не менять; визуальный порядок панели задаёт NAV_ORDER отдельно.
NAV_PAGES = (
    ("counterparty", "Добавить контрагента", "M4"),
    ("contract", "Договор поставки", "M6"),
    ("additional", "Доп. соглашение", "M6"),
    ("spec", "Спецификация", "M3"),
    ("registry", "Реестр", "M5"),
    ("settings", "Настройки", "M6"),
)

#: Подписи разделов по ключу (панель навигации, тесты).
NAV_TITLE_BY_KEY = {key: title for key, title, _stage in NAV_PAGES}

#: Визуальный порядок панели разделов (редизайн UI): «Реестр» первым —
# точка входа в накопленные данные; далее подпись группы «Создать» с
# четырьмя командами создания; тонкая линия; «Настройки» в конце.
#: Ключи те же, что в NAV_PAGES — расхождение исключено по построению.
NAV_ORDER = ("registry", "counterparty", "contract", "additional", "spec", "settings")

#: Команды группы «Создать» (подпись ставится перед первым пунктом).
NAV_CREATE_GROUP = ("counterparty", "contract", "additional", "spec")

TOAST_TIMEOUT_MS = 9000  # как в Tk-версии (main._notify)
STORE_WARNING_DELAY_MS = 300  # алерт после построения окна, как в Tk

# Кнопки футера: подпись зависит от открытой страницы (Tk _update_footer);
# U14 — суффикс горячей клавиши на самой кнопке. На «Реестре», «Настройках»
# и «Контрагенте» кнопки скрыты, как в Tk (pack_forget). Команда — общий
# диспетчер save_current_page: тот же маршрут, что и Ctrl+S (сама карта
# «страница → метод» живёт в save_current_page — один источник).
# 2.32.0 (задача 4): рядом с «Сохранить» — «Сохранить и открыть» на
# страницах документов (договор/доп. соглашение/спецификация); обычная
# «Сохранить» (и Ctrl+S) документ в Word больше не открывает — на карточке
# контрагента кнопка открытия не нужна (Word там не участвует).
FOOTER_SAVE_LABELS = {
    "counterparty": "Сохранить контрагента",
    "contract": "Сохранить договор",
    "additional": "Сохранить доп. соглашение",
    "spec": "Сохранить спецификацию",
}

# Страницы, где сохранённый документ — печатная форма в Word: у них есть
# вторая кнопка «Сохранить и открыть».
FOOTER_SAVE_OPEN_PAGES = ("contract", "additional", "spec")
FOOTER_SAVE_OPEN_LABEL = "Сохранить и открыть"


class NavPanel(QWidget):
    """Панель разделов: сгруппированный столбец команд (редизайн UI).

    Замена плоского QListWidget: ширина 210 логических пикселей,
    «Реестр» первым, подпись группы «Создать» перед четырьмя командами
    создания, тонкая линия перед «Настройками». Активный пункт —
    спокойная серая заливка (роль sidebar_active); цвета — только роли
    qt_theme, хардкод запрещён.

    Визуальный порядок задаёт NAV_ORDER и не обязан совпадать с
    NAV_PAGES (состав ключей заморожен контрактом паритета 2.28.2).

    Клавиатура сохранена от QListWidget: Tab/Shift+Tab переносит фокус,
    стрелки Up/Down — переход между пунктами в визуальном порядке,
    Enter/Space активирует пункт (нативная механика QPushButton).
    """

    def __init__(self, on_navigate) -> None:
        super().__init__()
        self.on_navigate = on_navigate
        self.setObjectName("navPanel")
        self.setFixedWidth(210)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(2)
        self._items: dict[str, QPushButton] = {}
        for key in NAV_ORDER:
            if key == NAV_CREATE_GROUP[0]:
                caption = QLabel("Создать", self)
                caption.setObjectName("navGroupCaption")
                layout.addWidget(caption)
            if key == "settings":
                separator = QFrame(self)
                separator.setObjectName("navSeparator")
                separator.setFixedHeight(1)
                layout.addWidget(separator)
            button = QPushButton(NAV_TITLE_BY_KEY[key], self)
            button.setObjectName("navItem")
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(
                lambda _checked=False, k=key: self.on_navigate(k)
            )
            layout.addWidget(button)
            self._items[key] = button
        layout.addStretch(1)

    # ------------------------------------------------------------------ #
    #  Состав панели (тесты и каркас)
    # ------------------------------------------------------------------ #
    def keys(self) -> tuple:
        """Ключи разделов в визуальном порядке панели."""
        return tuple(self._items)

    def count(self) -> int:
        """Число команд-разделов (без подписи группы и разделителя)."""
        return len(self._items)

    def button(self, key: str) -> "QPushButton | None":
        """Кнопка раздела по ключу (тесты, подсветка, фокус)."""
        return self._items.get(key)

    def checked_key(self) -> "str | None":
        """Ключ текущего (подсвеченного) раздела или None."""
        for key, button in self._items.items():
            if button.isChecked():
                return key
        return None

    def select(self, key: str) -> None:
        """Подсветка раздела без навигации (программная смена страницы).

        Сигнал clicked не эмитится — guard несохранённых не задваивается;
        снятие подсветки с прежнего пункта делает autoExclusive.
        """
        button = self._items.get(key)
        if button is None or button.isChecked():
            return
        button.blockSignals(True)
        try:
            button.setChecked(True)
        finally:
            button.blockSignals(False)

    def focus_tree(self) -> None:
        """Фокус в активный пункт (Ctrl+F-маршруты клавиатуры, тесты)."""
        key = self.checked_key() or NAV_ORDER[0]
        button = self._items.get(key)
        if button is not None:
            button.setFocus(Qt.FocusReason.KeyboardFocusReason)

    # ------------------------------------------------------------------ #
    #  Клавиатура: стрелки между пунктами (паритет QListWidget)
    # ------------------------------------------------------------------ #
    def keyPressEvent(self, event) -> None:  # noqa: N802 — имя Qt
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            buttons = [self._items[key] for key in NAV_ORDER]
            focus = QApplication.focusWidget()
            try:
                index = buttons.index(focus)
            except ValueError:
                index = 0 if event.key() == Qt.Key.Key_Down else len(buttons) - 1
            step = 1 if event.key() == Qt.Key.Key_Down else -1
            buttons[(index + step) % len(buttons)].setFocus(
                Qt.FocusReason.KeyboardFocusReason,
            )
            event.accept()
            return
        super().keyPressEvent(event)


class MainWindow(QMainWindow):
    """Главное окно со стандартной рамкой; closeEvent передаётся каркасу.

    Принимает перетащенные файлы (п. 4.5): нативный Qt drag&drop —
    Win32-хуки Tk (WM_DROPFILES) в Qt-сборку не переносятся.
    """

    def __init__(self, controller: "AppController"):
        super().__init__()
        self._controller = controller
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event) -> None:  # noqa: N802 — имя Qt
        urls = event.mimeData().urls() if event.mimeData() else []
        if urls:
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802 — имя Qt
        urls = event.mimeData().urls() if event.mimeData() else []
        paths = [
            url.toLocalFile() for url in urls
            if url.isLocalFile() and url.toLocalFile()
        ]
        if paths:
            event.acceptProposedAction()
            self._controller.import_drop_files(paths)

    def closeEvent(self, event) -> None:  # noqa: N802 — имя Qt
        self._controller._on_close(event)


class AppController:
    """Владелец общего состояния Qt-сборки (роль ContractApp в Tk-сборке).

    Создаётся поверх уже существующего ``QApplication`` (точка входа
    :func:`main`, тесты — fixture ``qapp`` pytest-qt). Строит окно,
    панель разделов, страницы-плейсхолдеры, футер и тост; владеет
    ``DataStore``, таймерами опроса и настройками.
    """

    def __init__(self, app: QApplication):
        self.app = app
        self.log = applog.get_logger("main_qt")
        self._settings = app_common.load_settings()
        self._theme_listeners: list = []
        # Единый текущий контрагент (п. 4.2; Tk: _current_party_id) —
        # общий контекст будущих страниц документов (M4+).
        self.current_party_id = None
        # Guard переноса выбора контрагента между страницами документов
        # (п. 4.2; Tk: _syncing_party): fan-out не вызывает обратный
        # перенос из страниц — рекурсия исключена по построению.
        self._syncing_party = False
        # Переход пустого состояния (редизайн UI): страница документов,
        # на которой пользователь нажал «Добавить контрагента» при пустом
        # реестре. После успешного сохранения карточки приложение вернётся
        # на этот раздел и передаст выбор через set_current_party; при
        # отмене — вернётся без изменений. Обычная навигация со страницы
        # карточки сбрасывает автопоток (см. _activate_page).
        self._party_add_return_page: str | None = None

        qt_theme.apply_theme(app, self._settings.get("theme", qt_theme.DEFAULT_THEME))

        # Один DataStore на приложение, владелец — каркас (STORE-1A).
        self.store = storage.DataStore()
        if self.store.load_warning:
            # Сообщаем после построения окна — алерт поверх интерфейса.
            QTimer.singleShot(
                STORE_WARNING_DELAY_MS, self._show_store_warning,
            )

        self.window = MainWindow(self)
        self.window.setWindowTitle(single_instance.WINDOW_TITLE)
        self.window.resize(BASE_WIDTH, BASE_HEIGHT)
        self.window.setMinimumSize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)
        icon = QIcon(resource_path("app_icon.ico"))
        if not icon.isNull():
            self.window.setWindowIcon(icon)

        self._timers: dict[str, QTimer] = {}
        self._toast_timer: QTimer | None = None
        self._toast_path: str | None = None
        self.current_page = DEFAULT_PAGE

        self._build_body()

        # Живая страница CP1 (M3): SpecPageController заменяет плейсхолдер
        # «Спецификации» и владеет её состоянием (раздел Д плана).
        self.spec_flow = spec_page_qt.SpecPageController(self)

        # Живая страница M4: «Добавить контрагента» + окно правки карточки;
        # поток «Заполнить по ИНН» — один на приложение (как Tk _dadata_flow).
        self.counterparty_flow = counterparty_page_qt.CounterpartyPageController(self)
        self.dadata_flow = dadata_qt.DadataFlowQt(self)

        # Живые страницы M5: реестр (TREE-1) и поток жизненного цикла записей
        # (экспорт Word, корзина) — Qt-аналог Tk _lifecycle_flow.
        self.lifecycle_flow = lifecycle_qt.LifecycleFlowQt(self)
        self.registry_flow = registry_page_qt.RegistryPageController(self)

        # Живые страницы M6: «Договор поставки» и «Доп. соглашение» с
        # отложенными предпросмотрами — Qt-аналог Tk _doc_page_flow.
        self.contract_flow = document_page_qt.ContractPageQt(self)
        self.additional_flow = document_page_qt.AdditionalPageQt(self)

        # Пакетный импорт (M6): guard/воркер/U9/U10 — Qt-аналог
        # Tk _import_flow; точка входа — кнопка на странице реестра
        # и перетаскивание файлов в окно (п. 4.5).
        self.import_flow = import_qt.ImportFlowQt(self)

        # Стартовые дисковые задачи (M6, START-1): сверка папки, очистки
        # и сбор сроков — в рабочем потоке; результаты применяются
        # в главном потоке (очередь + tick). Запускается после построения.
        self.startup_flow = startup_qt.StartupFlowQt(self)
        self.startup_flow.run(include_notice=self._expiry_notice_due())
        # Автокопия реестра при запуске (BKUP-1): прежняя точка запуска Tk
        # (root.after(400)); отказ копирования старт не блокирует.
        QTimer.singleShot(400, self._create_startup_backup)

        # Проверка обновлений (M7, Г #17): создаётся ДО построения страниц —
        # карточка «Обновления» на «Настройках» читает статус и подключает
        # кнопку (Tk-контракт: UpdateController до страниц). Тихая
        # автопроверка — стартовый таймер 2200 мс, как root.after(2200)
        # в Tk; env-глушилка EWDOCHUB_NO_UPDATE_CHECK приоритетнее.
        self.update_flow = updater_qt.UpdateControllerQt(self)
        QTimer.singleShot(2200, self.update_flow.maybe_auto_check)

        # Живая страница M6: «Настройки» — Qt-аналог Tk _settings_flow.
        # После каркаса: страница читает текущую тему и состояние копий.
        self.settings_flow = settings_page_qt.SettingsPageController(self)

        # Ctrl+S — сохранение формы текущей страницы (п. 4.4, Tk-контракт).
        save_shortcut = QShortcut(QKeySequence("Ctrl+S"), self.window)
        save_shortcut.activated.connect(self._on_save_shortcut)

        self.log.info("Каркас Qt построен (%s-%s)", app_common.APP_VERSION, UI_FLAVOR)

    @property
    def settings(self) -> dict:
        """Настройки профиля (settings.json) — чтение для страниц."""
        return self._settings

    # ------------------------------------------------------------------ #
    #  Построение каркаса: сайдбар, страницы-плейсхолдеры, футер, тост
    # ------------------------------------------------------------------ #
    def _build_body(self) -> None:
        central = QWidget(self.window)
        central.setObjectName("centralBody")
        # Вертикально: сверху рабочая область (панель разделов + страницы),
        # снизу футер во всю ширину окна. Раньше футер добавлялся в тот же
        # QHBoxLayout, что и навигация со стеком, и занимал отдельную
        # колонку справа — пустая полоса во всех разделах.
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        body_layout = QHBoxLayout()
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        root_layout.addLayout(body_layout, 1)

        self.nav = NavPanel(self._navigate_to)
        body_layout.addWidget(self.nav)

        self.stack = QStackedWidget(central)
        body_layout.addWidget(self.stack, 1)
        self.pages: dict[str, QWidget] = {}
        for key, title, stage in NAV_PAGES:
            self.pages[key] = self._build_placeholder(title, stage)
            self.stack.addWidget(self.pages[key])

        footer = QFrame(central)
        footer.setObjectName("footer")
        footer.setFixedHeight(48)
        self.footer = footer
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(20, 8, 20, 8)
        self.status_label = QLabel(footer)
        self.status_label.setObjectName("statusLabel")
        footer_layout.addWidget(self.status_label, 1)
        # Футерные кнопки сохранения — хвост M3 (Tk _update_footer):
        # на страницах документов видны, подпись переключается по странице.
        self.save_button = QPushButton(footer)
        self.save_button.setProperty("variant", "primary")
        # lambda: сигнал clicked(bool) не попадает в параметр open_after.
        self.save_button.clicked.connect(
            lambda _checked=False: self.save_current_page()
        )
        self.save_button.hide()
        footer_layout.addWidget(self.save_button)
        # «Сохранить и открыть» (2.32.0, задача 4): пишет документ и сразу
        # открывает его в Word; обычная «Сохранить»/Ctrl+S не открывают.
        self.save_and_open_button = QPushButton(FOOTER_SAVE_OPEN_LABEL, footer)
        self.save_and_open_button.setProperty("variant", "primary")
        self.save_and_open_button.clicked.connect(
            lambda _checked=False: self.save_current_page(open_after=True)
        )
        self.save_and_open_button.hide()
        footer_layout.addWidget(self.save_and_open_button)
        root_layout.addWidget(footer)

        self.toast = QFrame(central)
        self.toast.setObjectName("toast")
        self.toast.setFixedSize(360, 64)
        toast_layout = QHBoxLayout(self.toast)
        # Правый отступ 24 — зона крестика: кнопки действий при любом
        # сообщении не заходят в правый верхний угол под «×».
        toast_layout.setContentsMargins(14, 8, 24, 8)
        self.toast_label = QLabel(self.toast)
        self.toast_label.setWordWrap(True)
        toast_layout.addWidget(self.toast_label, 1)
        self.toast_open = QPushButton("Открыть", self.toast)
        self.toast_open.clicked.connect(self._toast_open)
        self.toast_folder = QPushButton("Показать в папке", self.toast)
        self.toast_folder.clicked.connect(self._toast_show_folder)
        toast_layout.addWidget(self.toast_folder)
        toast_layout.addWidget(self.toast_open)
        # Крестик в правом верхнем углу: закрыть плашку, не дожидаясь
        # автоскрытия. Располагается поверх угла QFrame (не в layout-строке):
        # строка кнопок «Показать в папке»/«Открыть» остаётся по центру.
        self.toast_close = QPushButton("×", self.toast)
        self.toast_close.setObjectName("toastClose")
        self.toast_close.setFixedSize(18, 18)
        self.toast_close.setToolTip("Закрыть уведомление")
        self.toast_close.clicked.connect(self._hide_toast)
        self._place_toast_close()
        self.toast.hide()
        self._apply_toast_actions()

        self.window.setCentralWidget(central)
        self.refresh_status()
        self._select_page(self.current_page)

    def _build_placeholder(self, title: str, stage: str) -> QWidget:
        """Страница «в разработке»: навигационная модель не теряется."""
        page = QWidget(self.stack)
        page_layout = QVBoxLayout(page)
        page_layout.addStretch(1)
        label = QLabel(f"Раздел «{title}» в разработке", page)
        label.setObjectName("pagePlaceholder")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        page_layout.addWidget(label)
        hint = QLabel(
            f"Появится на этапе {stage} миграции Tk → PySide6", page,
        )
        hint.setObjectName("pagePlaceholderHint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        page_layout.addWidget(hint)
        page_layout.addStretch(2)
        return page

    # ------------------------------------------------------------------ #
    #  Навигация и защита несохранённых данных (п. 4.4, M3)
    # ------------------------------------------------------------------ #
    def _navigate_to(self, key: str) -> None:
        """Клик/Enter/Space по пункту панели разделов.

        Контракт прежнего _on_nav_changed: уход со страницы с
        несохранёнными данными — через подтверждение (п. 4.4); при отказе
        подсветка откатывается на прежний раздел без повторного guard'а.
        """
        if key not in self.pages or key == self.current_page:
            return
        if not self.confirm_leave_page():
            self.nav.select(self.current_page)
            return
        self._activate_page(key)

    def _activate_page(self, key: str) -> None:
        """Смена раздела после guard'а: стек, футер, точечные хуки страниц."""
        self.current_page = key
        self.stack.setCurrentWidget(self.pages[key])
        self._update_footer()
        # Автопоток пустого состояния отменяется обычной навигацией: ушли со
        # страницы карточки сами — принудительных переходов поверх навигации
        # не делаем (кнопка «← Назад» прячется). Возврат из finish/cancel
        # идёт уже без pending (очищен до select_page).
        if key != "counterparty" and self._party_add_return_page is not None:
            self._party_add_return_page = None
            self.counterparty_flow.set_return_hint(False)
        if key == "spec" and getattr(self, "spec_flow", None):
            # UPD-UI (P-07): предпросмотр и итоги пересобираются при
            # переключении на видимую страницу.
            self.spec_flow.on_page_open()
        if key == "registry" and getattr(self, "registry_flow", None):
            # 2.19.0: провал в документы не переживает уход со страницы;
            # ленивый рендер реестра — при первом открытии.
            self.registry_flow.on_page_open()
        if key in ("contract", "additional"):
            # P-07: предпросмотр скрытой страницы не рендерится — при
            # переключении его пересобирает on_page_open.
            flow = getattr(self, f"{key}_flow", None)
            if flow is not None:
                flow.on_page_open()

    def select_page(self, key: str) -> None:
        """Переключение раздела по ключу (для клавиатуры и тестов).

        Уход со страницы с несохранёнными данными — через подтверждение
        (п. 4.4); при отказе раздел не меняется.
        """
        if key not in self.pages:
            return
        if key != self.current_page and not self.confirm_leave_page():
            return
        # Подсветка без сигнала: clicked не эмитится, guard не задваивается.
        self.nav.select(key)
        self._activate_page(key)

    # Синоним с именем Tk-каркаса (привычные имена для будущих страниц).
    _select_page = select_page

    def is_current_page_dirty(self) -> bool:
        """Есть ли несохранённые данные на текущей странице (п. 4.4).

        Живые страницы: «Спецификация» (CP1), «Добавить контрагента»
        (M4), «Договор» и «Доп. соглашение» (M6). Сбой чтения подписи
        контроллер считает «грязной» страницей.
        """
        flow = getattr(self, f"{self.current_page}_flow", None) \
            if self.current_page in ("spec", "counterparty", "contract", "additional") \
            else None
        if flow is not None:
            try:
                return flow.is_form_dirty()
            except Exception:
                return True
        return False

    def confirm_leave_page(self) -> bool:
        """Уход со страницы с изменениями — только через подтверждение.

        Контракт Tk confirm_leave_page (document_context_controller):
        без изменений — True без диалога; с изменениями — confirm с
        деструктивной семантикой (U7: Enter не подтверждает потерю).
        """
        if not self.is_current_page_dirty():
            return True
        key = self.current_page
        # Tk-подписи document_context_controller.form_label (п. 4.4);
        # словарь общий для ухода и закрытия окна — document_page_qt.
        label = document_page_qt.PAGE_LABELS.get(key, key)
        return self.confirm(
            self.window, "Несохранённые изменения",
            f"На странице «{label}» есть несохранённые данные.\n\n"
            "Перейти и потерять изменения?",
            ok_text="Перейти", cancel_text="Остаться",
            destructive=True,
        )

    def save_current_page(self, open_after: bool = False) -> None:
        """Ctrl+S: сохранение формы текущей страницы (п. 4.4).

        ``open_after`` (2.32.0, задача 4): True — после сохранения файл
        открывается в Word (кнопка «Сохранить и открыть»); по умолчанию
        False — только сохранение, как Ctrl+S.
        """
        flow = getattr(self, f"{self.current_page}_flow", None) \
            if self.current_page in ("spec", "counterparty", "contract", "additional") \
            else None
        if flow is not None:
            flow.save(open_after=open_after)

    # ------------------------------------------------------------------ #
    #  Единый текущий контрагент (п. 4.2; Tk set_current_party)
    # ------------------------------------------------------------------ #
    def set_current_party(self, rec: dict, source: str | None = None) -> None:
        """Единый текущий контрагент для всех страниц (Tk set_current_party).

        Fan-out по живым страницам документов (п. 4.2): выбор, сделанный
        на одной странице (или поиском по ИНН, или правкой карточки по
        дубликату ИНН), переносится на остальные. Страница-источник
        пропускается — её комбо уже показывают этот выбор. Guard
        ``_syncing_party`` исключает обратную рекурсию из страниц.
        Списки контрагентов освежаются ДО выбора: карточка, добавленная
        или выбранная по дубликату ИНН (п. 4.1), обязана быть в комбо —
        иначе контекстный выбор честно очистится (п. 4.2).
        """
        if not isinstance(rec, dict):
            return
        self.current_party_id = rec.get("id")
        self._syncing_party = True
        try:
            # getattr: на старте страницы строятся по очереди — spec может
            # транслировать выбор до создания M6-потоков (база с данными).
            for flow in (
                getattr(self, "spec_flow", None),
                getattr(self, "contract_flow", None),
                getattr(self, "additional_flow", None),
            ):
                if flow is None or (source is not None and flow.page_key == source):
                    continue
                try:
                    flow.refresh_parties()
                except Exception:
                    pass  # сбой списка не отменяет перенос выбора (Tk-паритет)
                try:
                    flow.set_current_party(rec, source=source)
                except RuntimeError:
                    pass  # страница могла быть разрушена
        finally:
            self._syncing_party = False

    def refresh_after_party_change(self) -> None:
        """Обновление зависимых списков после добавления/правки карточки.

        Tk: refresh_party_combo_values + _update_status + реестр (M5):
        с M5 реестр живой; с M6 списки страниц документов и их
        предпросмотры обновляются вместе с ним.
        """
        for flow in (
            getattr(self, "spec_flow", None),
            getattr(self, "contract_flow", None),
            getattr(self, "additional_flow", None),
        ):
            if flow is not None:
                flow.refresh_parties()
                if flow.page_key != "spec":
                    # Предпросмотры M6-страниц откладываются на 120 мс (п. 5.6);
                    # у спецификации пересборку делает refresh_parties.
                    flow.preview_deferred()
        if getattr(self, "registry_flow", None):
            self.registry_flow.refresh()
        self.refresh_status()

    # ------------------------------------------------------------------ #
    #  Пустое состояние «Сначала добавьте контрагента» (редизайн UI)
    # ------------------------------------------------------------------ #
    def begin_party_add(self, return_page_key: str) -> None:
        """Переход к карточке контрагента из пустого состояния страницы.

        Запоминает исходный раздел документов: после успешного сохранения
        карточки приложение вернётся на него и передаст выбор через
        set_current_party (fan-out, не обходя синхронизацию — п. 4.2); при
        отмене пользователь возвращается кнопкой «← Назад» без изменений.
        Уход со страницы карточки проходит обычный guard несохранённых
        (п. 4.4) — select_page.
        """
        if return_page_key not in self.pages:
            return
        self._party_add_return_page = return_page_key
        self.counterparty_flow.set_return_hint(True)
        self.select_page("counterparty")

    def cancel_party_add(self) -> None:
        """«← Назад» со страницы карточки: возврат без изменений.

        Guard несохранённых работает внутри select_page: при отказе
        остаёмся на карточке — pending и кнопка «← Назад» сохраняются
        (путь назад не теряется); при успешном переходе pending снимает
        _activate_page.
        """
        page = self._party_add_return_page
        if page is not None and page in self.pages:
            self.select_page(page)

    def finish_party_add(self, rec: dict) -> None:
        """Успешное сохранение карточки: возврат в исходный раздел.

        Контекстный выбор делается set_current_party (fan-out п. 4.2) —
        здесь только навигация: с pending — на исходную страницу пустого
        состояния (pending снимает _activate_page) и повторный перенос
        выбора; без pending (сохранение с самой карточки) — прежний
        Tk-паритет «Спецификации».
        """
        page = self._party_add_return_page
        if page is not None and page in self.pages:
            self.select_page(page)
            self.set_current_party(rec)
            return
        self._party_add_return_page = None
        self.counterparty_flow.set_return_hint(False)
        self.select_page("spec")

    def import_documents_dialog(self) -> None:
        """Выбор файлов для загрузки в реестр (Tk _import_documents_dialog)."""
        if self.import_flow.running:
            return
        files, _filter = QFileDialog.getOpenFileNames(
            self.window,
            "Выберите договоры, доп. соглашения и спецификации",
            "",
            "Документы Word и Excel (*.docx *.xlsx);;"
            "Документы Word (*.docx);;Таблицы Excel (*.xlsx)",
        )
        if not files:
            return
        self.import_flow.start(list(files))

    def import_drop_files(self, paths: list) -> None:
        """Перетащенные в окно файлы — в пакетный импорт (п. 4.5)."""
        if self.import_flow.running:
            self.notify("Импорт уже выполняется — дождитесь завершения.")
            return
        self.import_flow.start([str(path) for path in paths])

    # ------------------------------------------------------------------ #
    #  Стартовые задачи (START-1): TRASH-WARN, сверка, сроки (2.18.0)
    # ------------------------------------------------------------------ #
    def _expiry_notice_due(self) -> bool:
        """Суточный гейт уведомления о сроках: пора ли напоминать (START-1)."""
        last = self._settings.get(startup_qt.EXPIRY_NOTICE_SETTINGS_KEY)
        return not (
            isinstance(last, (int, float))
            and (time.time() - float(last)) < startup_qt.EXPIRY_NOTICE_INTERVAL
        )

    def apply_expiry_notice(self, text: "str | None") -> None:
        """Применяет результат фонового сбора сроков (START-1, 2.18.0).

        Просроченные и истекающие соглашения показываются одним диалогом
        с переходом в реестр; отметка «показано» пишется только когда
        диалог действительно показывается. Тишина, когда тревожить не о чем.
        """
        if not text:
            return
        self._settings[startup_qt.EXPIRY_NOTICE_SETTINGS_KEY] = time.time()
        if not app_common.write_settings(self._settings):
            self.log.warning("Не удалось записать отметку уведомления о сроках")
        choice = self.choice(
            self.window, "Сроки действия доп. соглашений", text,
            [
                ("later", "Позже", False),
                ("registry", "Открыть реестр", True),
            ],
        )
        if choice == "registry":
            self.select_page("registry")

    def cleanup_expired_trash(self, planned: "int | None" = None) -> None:
        """Физически удаляет записи, пролежавшие в корзине дольше срока.

        TRASH-WARN (этап 2): корзина не удаляет записи молча. Перед
        очисткой — сводка «будет удалено N записей» в журнале, после —
        итог в статусе и немодальном уведомлении; при пустой сводке
        очистка не запускается. START-1: план подсчитан в рабочем потоке
        и приходит параметром (мутация реестра — только главный поток);
        без параметра план считается на месте (ручные вызовы и тесты).
        """
        if planned is None:
            try:
                planned = self.store.count_expired_trash()
            except Exception as exc:  # noqa: BLE001 — фоновая задача не должна падать
                self.log.warning(
                    "Подсчёт корзины перед автоочисткой не удался: %s",
                    type(exc).__name__,
                )
                return
        if not planned:
            return  # удалять нечего — никаких действий и сообщений
        # Сводка ДО удаления (критерий карточки TRASH-WARN).
        self.log.warning(
            "Автоочистка корзины: будет удалено %d записей, пролежавших "
            "в корзине дольше %d дн.", planned, storage.TRASH_RETENTION_DAYS,
        )
        try:
            removed = self.store.cleanup_trash()
        except Exception as exc:  # noqa: BLE001 — фоновая задача не должна падать
            self.log.warning("Автоочистка корзины не удалась: %s", type(exc).__name__)
            return
        if removed:
            if getattr(self, "registry_flow", None) is not None:
                self.registry_flow.refresh()
            self.refresh_status()
            self.notify(
                f"Автоочистка корзины: удалено {removed} записей, "
                f"пролежавших в корзине дольше {storage.TRASH_RETENTION_DAYS} дн."
            )

    def _create_startup_backup(self) -> None:
        """Автокопия реестра при запуске (BKUP-1) — Tk-паритет main.py.

        До 7 копий, только при изменениях с последней копии; состояние
        показывается на странице «Настройки» (M6-d).
        """
        try:
            with applog.timed("startup.backup", 500, "startup"):
                result = backup.create_startup_backup(
                    self.store, app_common.APP_VERSION)
        except Exception as exc:  # noqa: BLE001 — стартовая задача не должна падать
            self.log.warning("Автокопия реестра не удалась: %s", type(exc).__name__)
            return
        if result["status"] == "failed":
            self.log.warning("Автокопия реестра: %s", result["message"])
        settings_flow = getattr(self, "settings_flow", None)
        if settings_flow is not None:
            settings_flow.update_backup_status(result)

    def save_setting(self, key: str, value) -> bool:
        """Сохранение настройки профиля (Tk ContractApp.save_setting).

        Атомарная запись settings.json (app_common.write_settings) — тот
        же файл, что у Tk-сборки; отказ записи сообщается алертом,
        значение в сеансе остаётся применённым. Возвращает результат
        записи (Tk _persist_settings): вызывающая страница решает,
        показывать ли success-сообщение.
        """
        self._settings[key] = value
        if not app_common.write_settings(self._settings):
            self.alert(
                self.window, "Настройка не сохранена",
                f"Не удалось записать файл:\n{app_common.settings_path()}",
                "error",
            )
            return False
        return True

    def _on_save_shortcut(self) -> None:
        self.save_current_page()

    def _update_footer(self) -> None:
        """Кнопки футера и их подписи зависят от открытой страницы.

        Tk-паритет main._update_footer (хвост M3): подпись по карте
        FOOTER_SAVE_LABELS с U14-суффиксом «(Ctrl+S)»; на «Реестре» и
        «Настройках» кнопки скрыты (Tk pack_forget). 2.32.0 (задача 4):
        на страницах документов рядом видна «Сохранить и открыть».
        Команда — общий диспетчер save_current_page: тот же маршрут, что
        и Ctrl+S. Вызывается из обоих маршрутов смены страницы
        (_select_page и select_page) и при построении каркаса.
        """
        label = FOOTER_SAVE_LABELS.get(self.current_page)
        if label is None:
            self.save_button.hide()
        else:
            self.save_button.setText(f"{label} (Ctrl+S)")
            self.save_button.show()
        if self.current_page in FOOTER_SAVE_OPEN_PAGES:
            self.save_and_open_button.show()
        else:
            self.save_and_open_button.hide()
        self.refresh_status()

    # ------------------------------------------------------------------ #
    #  Статус и тост
    # ------------------------------------------------------------------ #
    def refresh_status(self) -> None:
        """Строка футера: сколько контрагентов и документов в реестре.

        Формат и источник совпадают с Tk (main._update_status): счётчики
        через store.status_counts() (STORE-1A, три COUNT(*)).
        """
        counts = self.store.status_counts()
        status = (
            f"Контрагентов: {counts['parties']} · "
            f"Документов: {counts['documents']} (договоров: {counts['contracts']})"
        )
        if counts["trash"]:
            status += f" · В корзине: {counts['trash']}"
        self.status_label.setText(status)

    def notify(self, message: str, path: str | None = None) -> None:
        """Немодальное уведомление об успехе (замена Tk-тоста main._notify).

        Не блокирует работу; при ``path`` предлагает «Открыть» и
        «Показать в папке». Автоскрытие через 9 секунд, повторный вызов
        перезапускает таймер.
        """
        self._toast_path = path or None
        self.toast_label.setText(message)
        self._apply_toast_actions()
        self.toast.adjustSize()
        self._place_toast_close()
        central = self.window.centralWidget()
        if central is not None:
            x = max(0, central.width() - self.toast.width() - 20)
            # Тост — над футером, а не поверх строки статуса (футер теперь
            # нижняя полоса на всю ширину).
            footer_height = self.footer.height() if getattr(
                self, "footer", None) is not None else 0
            y = max(0, central.height() - footer_height - self.toast.height() - 20)
            self.toast.move(x, y)
        self.toast.show()
        self.toast.raise_()
        if self._toast_timer is None:
            self._toast_timer = QTimer(self.toast)
            self._toast_timer.setSingleShot(True)
            self._toast_timer.timeout.connect(self._hide_toast)
        self._toast_timer.start(TOAST_TIMEOUT_MS)

    def _place_toast_close(self) -> None:
        """Крестик — правый верхний угол плашки (размер тоста фиксирован)."""
        self.toast_close.move(
            self.toast.width() - self.toast_close.width() - 4, 3,
        )
        self.toast_close.raise_()

    def _apply_toast_actions(self) -> None:
        has_path = bool(self._toast_path)
        self.toast_open.setVisible(has_path)
        self.toast_folder.setVisible(has_path)

    def _hide_toast(self) -> None:
        # Крестик и таймер ведут к одному результату: останов, чтобы
        # сработавший после закрытия таймер не переоткрыл ничего.
        if self._toast_timer is not None:
            self._toast_timer.stop()
        self.toast.hide()

    def _toast_open(self) -> None:
        if self._toast_path:
            self._open_path(self._toast_path)

    def _toast_show_folder(self) -> None:
        if self._toast_path:
            self._show_path(self._toast_path)

    def open_file(self, file_path: str) -> bool:
        """Открывает файл системным приложением; честный отказ без файла.

        Точка M3 (докстринг M2): GUI-free ядро — shell_open.open_file_system,
        общий для страниц (CP1 «Открыть файл»); алерты — qt. Контракт
        main.open_file (п. 6.2): absent — сразу отказ с алертом, без
        ложного «открыт».
        """
        if not file_path or not os.path.exists(file_path):
            self.alert(
                self.window, "Файл не найден",
                f"Файл не найден на диске:\n{file_path or '—'}", "error",
            )
            return False
        if shell_open.open_file_system(file_path):
            return True
        self.alert(
            self.window, "Не удалось открыть файл",
            "Система не смогла открыть файл:\n"
            f"{file_path}\n\nПодробности — в app.log.", "error",
        )
        return False

    def show_in_folder(self, file_path: str) -> None:
        """Показ файла в проводнике без запуска (контракт main.show_in_folder)."""
        if not file_path or not os.path.exists(file_path):
            self.alert(
                self.window, "Файл не найден",
                file_path or "Путь к файлу не указан.", "error",
            )
            return
        if not shell_open.show_in_file_manager(file_path):
            self.alert(
                self.window, "Не удалось открыть папку",
                "Система не смогла показать папку:\n"
                f"{file_path}\n\nПодробности — в app.log.", "error",
            )

    # Имена из M2 (докстринг «Собственная копия до M3»): хелперы объединены
    # на GUI-free shell_open, имена сохранены для тоста и тестов.
    _open_path = open_file
    _show_path = show_in_folder

    # ------------------------------------------------------------------ #
    #  Диалоги — замены ui.alert/ui.confirm/ui.choice_dialog
    # ------------------------------------------------------------------ #
    def alert(self, parent, title: str, message: str, kind: str = "info",
              ok_text: str = "ОК") -> None:
        qt_dialogs.alert(parent, title, message, kind, ok_text)

    def confirm(self, parent, title: str, message: str, ok_text: str = "ОК",
                cancel_text: str = "Отмена", destructive: bool = False) -> bool:
        return qt_dialogs.confirm(
            parent, title, message, ok_text, cancel_text, destructive,
        )

    def choice(self, parent, title: str, message: str, options) -> str | None:
        return qt_dialogs.choice(parent, title, message, options)

    def _show_store_warning(self) -> None:
        self.alert(
            self.window, "Реестр загружен не полностью",
            self.store.load_warning, "error",
        )

    # ------------------------------------------------------------------ #
    #  Темы (ключ settings.json прежний — профиль совместим с Tk)
    # ------------------------------------------------------------------ #
    def set_theme(self, mode: str) -> str:
        """Переключение темы: палитра/QSS + settings.json + слушатели.

        Возвращает нормализованный режим. Сохранение — то же атомарное
        app_common.write_settings, что в Tk-сборке; отказ записи
        сообщается алертом, тема в сеансе остаётся применённой.
        """
        normalized = qt_theme.apply_theme(self.app, mode)
        self._settings["theme"] = normalized
        if not app_common.write_settings(self._settings):
            self.alert(
                self.window, "Настройки не сохранены",
                f"Не удалось записать файл:\n{app_common.settings_path()}", "error",
            )
        for callback in list(self._theme_listeners):
            try:
                callback(normalized)
            except Exception:  # noqa: BLE001 — сбой слушателя не роняет тему
                self.log.exception("Сбой слушателя темы")
        return normalized

    def register_theme_listener(self, callback, owner=None) -> None:
        """Подписка на смену темы (LEAK-1/D8: автоотписка по владельцу).

        ``owner`` — QObject (или None для вечных подписок): по
        ``destroyed`` подписка снимается сама, накапливания мёртвых
        замыканий нет (контракт Tk-версии).
        """
        self._theme_listeners.append(callback)
        if owner is not None and hasattr(owner, "destroyed"):
            owner.destroyed.connect(
                lambda _obj=None, cb=callback: self.unregister_theme_listener(cb),
            )

    def unregister_theme_listener(self, callback) -> None:
        try:
            self._theme_listeners.remove(callback)
        except ValueError:
            pass

    # ------------------------------------------------------------------ #
    #  QTimer-инфраструктура опроса (замена Tk after()-точек, В.4)
    # ------------------------------------------------------------------ #
    def add_poll_timer(self, name: str, interval_ms: int, callback) -> QTimer:
        """Периодический опрос очередей контроллера в главном потоке.

        Контракт раздела Д плана: воркер не трогает UI — результат
        кладётся в queue.Queue, опрос таймером применяет его здесь.
        Имена однотоковые латинские (по шаблону perf-каналов).
        Повторная регистрация с тем же именем замещает старый таймер
        (останов + отсоединение), накапливания таймеров нет.
        """
        timer = QTimer(self.window)
        timer.setObjectName(name)
        timer.setInterval(max(1, int(interval_ms)))
        timer.timeout.connect(callback)
        timer.start()
        old = self._timers.get(name)
        if old is not None:
            old.stop()
            old.timeout.disconnect()
        self._timers[name] = timer
        return timer

    def call_later(self, delay_ms: int, callback) -> None:
        """Одноразовый отложенный вызов в главном потоке (замена after())."""
        QTimer.singleShot(max(0, int(delay_ms)), callback)

    def stop_poll_timer(self, name: str) -> None:
        timer = self._timers.pop(name, None)
        if timer is not None:
            timer.stop()

    def _stop_timers(self) -> None:
        """Полный останов опроса (закрытие окна, дренаж перед выходом)."""
        for timer in self._timers.values():
            try:
                timer.stop()
            except RuntimeError:
                pass  # таймер уже уничтожен вместе с окном
        self._timers.clear()

    # ------------------------------------------------------------------ #
    #  Perf-каналы старта (E-4; имена парсит bench_store_1a.py --report)
    # ------------------------------------------------------------------ #
    def _emit_startup_perf(self) -> None:
        """``startup.built`` — до входа в цикл, ``ready`` — первый проход.

        Без EWDOCHUB_PERF_LOG запись — мгновенный no-op (perflog.record).
        """
        perflog.record("startup.built", 0.0, kind="event")
        QTimer.singleShot(0, self._record_ready)

    def _record_ready(self) -> None:
        perflog.record("startup.ready", 0.0, kind="event")

    # ------------------------------------------------------------------ #
    #  Запуск и закрытие
    # ------------------------------------------------------------------ #
    def run(self) -> int:
        """Показ окна и цикл событий. Возвращает код выхода QApplication."""
        self.window.show()
        self._emit_startup_perf()
        return self.app.exec()

    def _on_close(self, event) -> None:
        """Закрытие окна: защита несохранённых (M3), останов опроса, журнал.

        «Грязная» форма — только через подтверждение (п. 4.4, Tk-контракт
        защиты при закрытии); отказ — окно остаётся открытым
        (event.ignore). Подтверждение деструктивное: Enter не теряет
        данные (U7).
        """
        if not self._confirm_close_dirty():
            event.ignore()
            return
        # Стартовый воркер: флаг остановки — работник проверяет его между
        # шагами и файлами (START-1); таймер опроса остановится ниже.
        if getattr(self, "startup_flow", None) is not None:
            self.startup_flow.stop()
        self._stop_timers()
        if self.spec_flow.preview_timer is not None:
            self.spec_flow.preview_timer.stop()
        # Активный запрос DaData: сброс цели/очереди — результат в полёте
        # не должен применяться к уничтоженным полям (тихий отказ U8).
        if getattr(self, "dadata_flow", None) is not None:
            self.dadata_flow.abort()
        if self._toast_timer is not None:
            self._toast_timer.stop()
        self.log.info("Каркас Qt закрыт")
        perflog.flush()
        event.accept()

    def _confirm_close_dirty(self) -> bool:
        """Подтверждение закрытия с несохранёнными данными (п. 4.4).

        Подпись страницы — по разделу (исправление M4-хвоста: у закрытия
        с «грязной» карточкой текст говорил о «Спецификации»).
        """
        if not self.is_current_page_dirty():
            return True
        # Подпись страницы — по разделу (исправление M4-хвоста; подписи —
        # Tk document_context_controller.form_label).
        label = document_page_qt.PAGE_LABELS.get(
            self.current_page, "текущей странице",
        )
        return self.confirm(
            self.window, "Несохранённые изменения",
            f"На странице «{label}» есть несохранённые данные.\n\n"
            "Закрыть окно и потерять изменения?",
            ok_text="Закрыть", cancel_text="Остаться",
            destructive=True,
        )


def main() -> int:
    """Точка входа Qt-сборки: один экземпляр, логирование, освобождение блокировки.

    Порядок повторяет main.py::main (Tk): блокировка экземпляра до
    открытия интерфейса — второй процесс писал бы в ту же базу; далее
    журналы, perf-флаг, faulthandler, QApplication, каркас.
    """
    lock = single_instance.InstanceLock()
    if not lock.acquire():
        single_instance.activate_existing_window()
        single_instance.show_already_running()
        return 0

    applog.setup_logging(f"{app_common.APP_VERSION}-{UI_FLAVOR}")
    if perflog.enabled():
        # SEC-1 (D12): путь журнала маскируется — не раскрываем профиль.
        applog.get_logger("perf").info(
            "Perf-лог включён (EWDOCHUB_PERF_LOG): %s",
            applog.mask_path(perflog.perf_path()),
        )
    # Дамп критических сбоев: хард-падения нативного стека Qt (как и Tcl/Tk
    # в Tk-сборке) умирают без Python-traceback — C-стек идёт в crash.log.
    crash_log = applog.enable_crash_dump()
    log = applog.get_logger("main_qt")
    if crash_log:
        log.info("Дамп критических сбоев включён: %s", applog.mask_path(crash_log))

    exit_code = 0
    try:
        qt_app = QApplication.instance() or QApplication(sys.argv)
        qt_app.setApplicationName("EW.DocHub")
        qt_app.setApplicationVersion(app_common.APP_VERSION)
        controller = AppController(qt_app)
        exit_code = controller.run()
    except Exception:
        log.exception("Необработанная ошибка при работе приложения")
        raise
    finally:
        lock.release()
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
