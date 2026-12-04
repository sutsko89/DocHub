"""Переключатель компоновки форм «две панели ↔ вкладки» (редизайн UI, этап 6).

Страницы документов (договор, доп. соглашение, спецификация) при широкой
рабочей области показывают поля и предпросмотр рядом, при узком окне —
вкладками. Порог — ``app_common.DUAL_PANE_MIN_WIDTH`` (920) по «рабочей»
ширине страницы: ширина окна минус сайдбар (210) и боковые отступы
страницы (48). Проверка арифметики — в комментарии к константе.

Контракт:

* панельный режим — растяжение ~40/60 (стretch 4/6), минимумы панелей
  320/560 логических пикселей, зазор 16;
* вкладочный режим — QTabWidget с подписями «Поля» и «Предпросмотр»
  (спецификация: «Поля» и «Позиции и печатная форма»); переключение
  переотправляет те же виджеты (reparenting) — состояние форм, таблиц и
  предпросмотров не пересоздаётся;
* пересчёт — по Resize страницы (наблюдение через eventFilter; QDateEdit-
  виджеты не пересоздаются, режим сменяется только при переходе порога).

Потоки страниц не зависят от режима: предпросмотр рендерится при видимой
странице (P-07), а не при конкретной компоновке.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QHBoxLayout, QTabWidget, QVBoxLayout, QWidget

import app_common

#: Минимальная ширина панели полей (левая колонка форм).
FORM_FIELDS_MIN_WIDTH = 320
#: Минимальная ширина панели предпросмотра/позиций.
FORM_PREVIEW_MIN_WIDTH = 560
#: Зазор между панелями в панельном режиме.
FORM_PANES_SPACING = 16


class FormBodyQt(QWidget):
    """Контейнер формы: панели (растяжение 4/6) или вкладки по порогу ширины.

    Виджеты панелей передаются один раз (:meth:`set_panels`); при смене
    режима они переотправляются между QHBoxLayout и QTabWidget без
    пересоздания — данные форм переживают смену режима.
    """

    def __init__(self, fields_label: str, preview_label: str,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.fields_label = fields_label
        self.preview_label = preview_label
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Панельный режим: поля (растяжение 4) рядом с предпросмотром
        # (растяжение 6) — две колонки по горизонтали, как до редизайна
        # (QHBoxLayout; QVBoxLayout складывал колонки в стопку, п. 4.3
        # ТЗ и арифметика порога 320+560+16=896≤920 — только по ширине).
        self.panes = QWidget(self)
        self.panes_layout = QHBoxLayout(self.panes)
        self.panes_layout.setContentsMargins(0, 0, 0, 0)
        self.panes_layout.setSpacing(FORM_PANES_SPACING)
        layout.addWidget(self.panes)

        # Вкладочный режим: узкое окно — «Поля»/«Предпросмотр».
        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("formTabs")
        layout.addWidget(self.tabs)
        self.tabs.hide()

        self._fields: QWidget | None = None
        self._preview: QWidget | None = None
        self._mode: str | None = None  # решается первым Resize страницы
        self._page: QWidget | None = None

    # ------------------------------------------------------------------ #
    #  Сборка: панели и наблюдение за шириной страницы
    # ------------------------------------------------------------------ #
    def set_panels(self, fields: QWidget, preview: QWidget) -> None:
        """Регистрирует панели формы (владелец виджетов — страница)."""
        self._fields = fields
        self._preview = preview
        fields.setMinimumWidth(FORM_FIELDS_MIN_WIDTH)
        preview.setMinimumWidth(FORM_PREVIEW_MIN_WIDTH)
        self.panes_layout.addWidget(fields, 4)
        self.panes_layout.addWidget(preview, 6)

    def watch_page(self, page: QWidget) -> None:
        """Пересчёт режима по Resize страницы (рабочая ширина = ширина − 48)."""
        self._page = page
        page.installEventFilter(self)
        self.update_width(page.width() - 48)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 — имя Qt
        if obj is self._page and event.type() == QEvent.Type.Resize:
            self.update_width(obj.width() - 48)
        return False

    # ------------------------------------------------------------------ #
    #  Режимы
    # ------------------------------------------------------------------ #
    def update_width(self, working_width: int) -> None:
        """Смена режима при переходе порога (внутри — только reparenting)."""
        mode = "tabs" \
            if working_width < app_common.DUAL_PANE_MIN_WIDTH else "panes"
        if mode == self._mode:
            return
        self._mode = mode
        if mode == "tabs":
            self.panes.hide()
            self.tabs.addTab(self._fields, self.fields_label)
            self.tabs.addTab(self._preview, self.preview_label)
            self.tabs.show()
        else:
            # removeTab не удаляет виджет: он возвращается в панели.
            while self.tabs.count():
                self.tabs.removeTab(0)
            self.panes_layout.addWidget(self._fields, 4)
            self.panes_layout.addWidget(self._preview, 6)
            # removeTab прячет виджет «явно» (WA_WState_ExplicitShowHide), а
            # layout.addWidget такой виджет автоматически не показывает:
            # после возврата в панельный режим обе колонки оставались
            # скрытыми — страница выглядела пустой (широкое окно после
            # сборки в узком режиме, жалоба 04.12.2026). Показываем вручную.
            self._fields.show()
            self._preview.show()
            self.tabs.hide()
            self.panes.show()

    @property
    def mode(self) -> str | None:
        """Текущий режим: "panes" | "tabs" | None (до первого Resize)."""
        return self._mode
