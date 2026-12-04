r"""Тесты переключателя компоновки «две панели ↔ вкладки» (редизайн UI, этап 6).

Проверяют контракт form_layout_qt и порог app_common.DUAL_PANE_MIN_WIDTH
на offscreen-платформе:

* порог по рабочей ширине: ≥ 920 — две панели (растяжение 4/6,
  минимумы 320/560, зазор 16), < 920 — вкладки «Поля»/«Предпросмотр»
  (спецификация: «Поля»/«Позиции и печатная форма»);
* переключение переотправляет те же виджеты — данные форм (поля,
  таблица позиций, предпросмотр) переживают смену режима;
* пересчёт — по Resize страницы; смена режима только при переходе
  порога (внутри диапазона — no-op).
"""

from __future__ import annotations

import os
import sys

if sys.platform != "win32" and not os.environ.get("DISPLAY"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

import app_common
import main_qt
import qt_dialogs
import qt_theme
from form_layout_qt import (
    FORM_FIELDS_MIN_WIDTH, FORM_PANES_SPACING, FORM_PREVIEW_MIN_WIDTH,
    FormBodyQt,
)
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QWidget, QTextEdit


# --------------------------------------------------------------------------- #
#  Чистый контейнер FormBodyQt
# --------------------------------------------------------------------------- #
def _make_body(qapp):
    body = FormBodyQt("Поля", "Предпросмотр")
    fields = QTextEdit()
    preview = QTextEdit()
    body.set_panels(fields, preview)
    return body, fields, preview


def test_panes_mode_above_threshold(qapp):
    body, fields, preview = _make_body(qapp)
    body.update_width(app_common.DUAL_PANE_MIN_WIDTH)
    assert body.mode == "panes"
    assert not body.panes.isHidden()
    assert body.tabs.isHidden()
    assert body.tabs.count() == 0
    assert body.panes_layout.spacing() == FORM_PANES_SPACING
    assert fields.minimumWidth() == FORM_FIELDS_MIN_WIDTH
    assert preview.minimumWidth() == FORM_PREVIEW_MIN_WIDTH


def test_tabs_mode_below_threshold(qapp):
    body, fields, preview = _make_body(qapp)
    body.update_width(app_common.DUAL_PANE_MIN_WIDTH - 1)
    assert body.mode == "tabs"
    assert body.tabs.isHidden() is False
    assert body.panes.isHidden()
    labels = [body.tabs.tabText(i) for i in range(body.tabs.count())]
    assert labels == ["Поля", "Предпросмотр"]
    # Виджеты переехали во вкладки без пересоздания.
    assert body.tabs.widget(0) is fields
    assert body.tabs.widget(1) is preview


def test_mode_switch_preserves_widget_state(qapp):
    """Данные виджетов переживают переключение панель ↔ вкладки ↔ панель."""
    body, fields, preview = _make_body(qapp)
    fields.setPlainText("данные полей")
    preview.setPlainText("данные предпросмотра")
    body.update_width(500)
    assert body.mode == "tabs"
    body.update_width(1000)
    assert body.mode == "panes"
    assert fields.toPlainText() == "данные полей"
    assert preview.toPlainText() == "данные предпросмотра"
    assert fields.parent() is body.panes and preview.parent() is body.panes


def test_panes_return_shows_panel_widgets(qapp):
    """Возврат «вкладки → панели» показывает обе колонки (04.12.2026).

    Регрессия жалобы: страница, собранная в узком режиме (ширина 0 при
    построении), открывалась широким окном без единого элемента формы —
    removeTab прячет виджеты «явно», а layout.addWidget их не показывает.
    """
    body, fields, preview = _make_body(qapp)
    body.show()  # isVisible осмыслен только у показанного контейнера
    qapp.processEvents()
    body.update_width(500)
    assert body.mode == "tabs"
    body.update_width(1000)
    assert body.mode == "panes"
    assert fields.isVisible(), "панель полей скрыта после возврата из вкладок"
    assert preview.isVisible(), "панель предпросмотра скрыта после возврата"


def test_tabs_show_current_tab_widget(qapp):
    """Переход «панели → вкладки» показывает текущую вкладку."""
    body, fields, preview = _make_body(qapp)
    body.show()
    qapp.processEvents()
    body.update_width(1000)
    body.update_width(500)
    qapp.processEvents()
    assert body.tabs.currentWidget() is fields
    assert fields.isVisible()


def test_panes_are_side_by_side_columns(qapp):
    """«Две панели» — колонки рядом: поля слева, предпросмотр справа.

    Регрессия 04.12.2026: panes_layout был QVBoxLayout — колонки
    складывались в вертикальную стопку и поля сжимались в узкую полосу;
    арифметика порога (320+560+16=896≤920) осмысленна только для
    горизонтального размещения, до редизайна был QHBoxLayout.
    """
    body, fields, preview = _make_body(qapp)
    body.update_width(1022)
    body.resize(1022, 500)
    body.show()
    qapp.processEvents()
    assert body.mode == "panes"
    assert fields.isVisible() and preview.isVisible()
    assert fields.x() < preview.x(), "колонки должны стоять рядом, не в стопку"
    assert fields.width() >= FORM_FIELDS_MIN_WIDTH
    assert preview.width() >= FORM_PREVIEW_MIN_WIDTH
    assert fields.height() == preview.height(), "колонки одной высоты"


def test_update_width_noop_inside_range(qapp):
    """Смена режима — только при переходе порога (внутри диапазона no-op)."""
    body, fields, preview = _make_body(qapp)
    body.update_width(1200)
    fields.setPlainText("x")
    body.update_width(1000)  # тот же режим — виджеты не переотправляются
    assert body.mode == "panes"
    body.update_width(920)
    assert body.mode == "panes", "порог включительно — панели"


def test_watch_page_resizes(qapp):
    """Resize страницы пересчитывает режим (eventFilter, рабочая ширина − 48)."""
    page = QWidget()
    body = FormBodyQt("Поля", "Предпросмотр")
    fields = QTextEdit()
    preview = QTextEdit()
    body.set_panels(fields, preview)
    page.show()  # Resize доставляется только видимой странице
    qapp.processEvents()
    body.watch_page(page)
    qapp.processEvents()
    page.resize(1400, 700)  # рабочая 1400−48 = 1352 ≥ 920
    qapp.processEvents()
    assert body.mode == "panes"
    page.resize(800, 700)  # рабочая 752 < 920 → вкладки
    qapp.processEvents()
    assert body.mode == "tabs"
    page.resize(1400, 700)
    qapp.processEvents()
    assert body.mode == "panes"


# --------------------------------------------------------------------------- #
#  Страницы: режим по фактической ширине окна
# --------------------------------------------------------------------------- #
def _page_form_body(controller, key):
    return getattr(controller, f"{key}_flow").form_body


def test_default_window_shows_panes(qapp, appdata, monkeypatch):
    """Базовое окно 1280: рабочая ширина 1280−210−48=1022 ≥ 920 — панели."""
    monkeypatch.setattr(qt_dialogs, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(qt_dialogs, "alert", lambda *a, **k: None)
    monkeypatch.setattr(qt_dialogs, "choice", lambda *a, **k: None)
    controller = main_qt.AppController(qapp)
    controller.window.show()  # иначе страницы не получают Resize
    controller.window.resize(main_qt.BASE_WIDTH, main_qt.BASE_HEIGHT)
    controller.select_page("contract")
    qapp.processEvents()
    try:
        body = _page_form_body(controller, "contract")
        assert body.mode == "panes"
        working = controller.contract_flow.page.width() - 48
        assert working >= app_common.DUAL_PANE_MIN_WIDTH
    finally:
        _teardown(controller)


def test_min_window_shows_tabs(qapp, appdata, monkeypatch):
    """Минимальное окно 1120: рабочая ширина 1120−210−48=862 < 920 — вкладки."""
    monkeypatch.setattr(qt_dialogs, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(qt_dialogs, "alert", lambda *a, **k: None)
    monkeypatch.setattr(qt_dialogs, "choice", lambda *a, **k: None)
    controller = main_qt.AppController(qapp)
    controller.window.show()  # иначе страницы не получают Resize
    controller.window.resize(main_qt.MIN_WINDOW_WIDTH, main_qt.MIN_WINDOW_HEIGHT)
    controller.select_page("contract")
    qapp.processEvents()
    try:
        body = _page_form_body(controller, "contract")
        assert body.mode == "tabs"
        labels = [body.tabs.tabText(i) for i in range(body.tabs.count())]
        assert labels == ["Поля", "Предпросмотр"]
    finally:
        _teardown(controller)


def test_resize_switches_mode_back(qapp, appdata, monkeypatch):
    """Расширение окна возвращает панели: данные формы переживают смену."""
    monkeypatch.setattr(qt_dialogs, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(qt_dialogs, "alert", lambda *a, **k: None)
    monkeypatch.setattr(qt_dialogs, "choice", lambda *a, **k: None)
    controller = main_qt.AppController(qapp)
    controller.window.show()  # иначе страницы не получают Resize
    controller.window.resize(main_qt.MIN_WINDOW_WIDTH, main_qt.MIN_WINDOW_HEIGHT)
    controller.select_page("contract")
    qapp.processEvents()
    try:
        flow = controller.contract_flow
        flow.number_entry.setText("721")
        assert _page_form_body(controller, "contract").mode == "tabs"
        controller.window.resize(main_qt.BASE_WIDTH, main_qt.BASE_HEIGHT)
        qapp.processEvents()
        assert _page_form_body(controller, "contract").mode == "panes"
        assert flow.number_entry.text() == "721", "поля не пересоздавались"
    finally:
        _teardown(controller)


def test_spec_tabs_labels_and_threshold(qapp, appdata, monkeypatch):
    """Спецификация: вкладка «Позиции и печатная форма» при узком окне."""
    monkeypatch.setattr(qt_dialogs, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(qt_dialogs, "alert", lambda *a, **k: None)
    monkeypatch.setattr(qt_dialogs, "choice", lambda *a, **k: None)
    controller = main_qt.AppController(qapp)
    controller.window.show()  # иначе страницы не получают Resize
    controller.window.resize(main_qt.MIN_WINDOW_WIDTH, main_qt.MIN_WINDOW_HEIGHT)
    controller.select_page("spec")
    qapp.processEvents()
    try:
        body = _page_form_body(controller, "spec")
        assert body.mode == "tabs"
        labels = [body.tabs.tabText(i) for i in range(body.tabs.count())]
        assert labels == ["Поля", "Позиции и печатная форма"]
        # Таблица позиций жива во вкладке (не пересоздана).
        assert controller.spec_flow.table is not None
        assert controller.spec_flow.table.rowCount() >= 1
        controller.window.resize(main_qt.BASE_WIDTH, main_qt.BASE_HEIGHT)
        qapp.processEvents()
        assert body.mode == "panes"
    finally:
        _teardown(controller)


def test_contract_page_widgets_visible_at_base_window(qapp, appdata,
                                                      monkeypatch):
    """Жалоба 04.12.2026: базовое окно 1280 — форма договора видимая.

    Маршрут пользователя: каркас собран при ширине 0 (режим «вкладки»),
    первое открытие широкого окна переводит страницу в «панели».
    Проверяется фактическая видимость колонок и поля ввода, а не только
    выбранный режим. Контрагент посеян — показывается форма, а не пустое
    состояние «Сначала добавьте контрагента».
    """
    monkeypatch.setattr(qt_dialogs, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(qt_dialogs, "alert", lambda *a, **k: None)
    monkeypatch.setattr(qt_dialogs, "choice", lambda *a, **k: None)
    controller = main_qt.AppController(qapp)
    try:
        from document_builder import F
        from render_helpers import OOO_FIELDS
        card = {k: v for k, v in OOO_FIELDS.items()
                if k not in (F.NUMBER, F.DAY, F.MONTH)}
        controller.store.add_counterparty("ooo", card)
        for flow in (controller.spec_flow, controller.contract_flow,
                     controller.additional_flow):
            flow.refresh_parties()
        controller.window.show()  # иначе страницы не получают Resize
        controller.window.resize(main_qt.BASE_WIDTH, main_qt.BASE_HEIGHT)
        controller.select_page("contract")
        qapp.processEvents()
        body = _page_form_body(controller, "contract")
        assert body.mode == "panes"
        assert body._fields.isVisible(), "колонка «Поля» не видима"
        assert body._preview.isVisible(), "колонка «Предпросмотр» не видима"
        assert controller.contract_flow.number_entry.isVisible(), \
            "поле ввода не видимо — страница выглядит пустой"
    finally:
        _teardown(controller)


def _teardown(controller):
    controller.startup_flow.stop()
    controller._stop_timers()
    for key in ("spec", "contract", "additional"):
        flow = getattr(controller, f"{key}_flow", None)
        if flow is not None and getattr(flow, "preview_timer", None) is not None:
            flow.preview_timer.stop()
    controller.window.close()
    controller.window.deleteLater()
