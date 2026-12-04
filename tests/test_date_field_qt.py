r"""Тесты единого поля даты с календарём (редизайн UI, этап 4).

Проверяют контракт date_field_qt на offscreen-платформе:

* начальная дата — сегодня; ymd() отдаёт те же строки печатной формы,
  что раньше собирались из тройки день/месяц/год (день «10», месяц в
  родительном падеже из MONTHS_GENITIVE, год);
* set_parts — частичное присваивание (день/месяц по имени и номеру/год);
* диапазон годов — YEAR_RANGE_BACK/FORWARD (5 назад, 10 вперёд), даты
  вне диапазона клампятся; year_choices() — прежний список строк;
* «Сегодня» — кнопка внутри календаря: выбор даты календаря +
  возврат поля на текущую дату (согласованное поведенческое изменение).
"""

from __future__ import annotations

import os
import sys

if sys.platform != "win32" and not os.environ.get("DISPLAY"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime

import pytest

from date_field_qt import (
    YEAR_RANGE_BACK, YEAR_RANGE_FORWARD, CalendarWithToday, DateFieldQt,
    year_choices,
)
from document_builder import MONTHS_GENITIVE
from PySide6.QtCore import QDate


@pytest.fixture()
def field(qapp):
    return DateFieldQt()


def test_initial_date_is_today(field):
    today = QDate.currentDate()
    assert field.date() == today
    assert field.ymd() == (
        str(today.day()), MONTHS_GENITIVE[today.month() - 1],
        str(today.year()),
    )


def test_ymd_matches_previous_triple_shape(field):
    """Данные печатной формы прежней формы: «10», «января», «2026»."""
    field.set_parts(day=10, month="января", year=2026)
    assert field.ymd() == ("10", "января", "2026")


def test_set_parts_partial_updates(field):
    field.set_parts(day=15)
    assert field.date().day() == 15
    field.set_parts(month="марта")
    assert field.date().month() == 3
    field.set_parts(month=7)
    assert field.date().month() == 7
    field.set_parts(year=2030)
    assert field.date().year() == 2030
    # Не заданные части сохраняются (частичность присваивания).
    assert field.date().day() == 15 and field.date().month() == 7


def test_set_parts_ignores_garbage(field):
    """Мусорные строки не роняют поле — значение остаётся прежним."""
    before = field.date()
    field.set_parts(day="abc", year="—")
    assert field.date() == before


def test_year_range_and_clamp(field):
    current = QDate.currentDate().year()
    assert field.minimumDate().year() == current - YEAR_RANGE_BACK
    assert field.maximumDate().year() == current + YEAR_RANGE_FORWARD
    # Вне диапазона — клампится краем диапазона (QDateEdit-контракт).
    field.set_parts(year=current + YEAR_RANGE_FORWARD + 5)
    assert field.date().year() == current + YEAR_RANGE_FORWARD
    field.set_parts(year=current - YEAR_RANGE_BACK - 5, day=1)
    assert field.date().year() == current - YEAR_RANGE_BACK


def test_year_choices_matches_range():
    current = QDate.currentDate().year()
    choices = year_choices()
    assert choices == [
        str(year) for year in range(
            current - YEAR_RANGE_BACK, current + YEAR_RANGE_FORWARD + 1,
        )
    ]
    assert str(current) in choices


def test_display_shows_genitive_month(field):
    """Отображение поля — родительный падеж месяца (QLocale ru_RU)."""
    field.set_parts(day=10, month="января", year=2026)
    assert "января" in field.text()
    assert "2026" in field.text()


def test_calendar_today_button_sets_field(qapp):
    """Кнопка «Сегодня» внутри календаря возвращает поле на текущую дату."""
    field = DateFieldQt()
    field.set_parts(day=1, month="января", year=2026)
    calendar = field.calendarWidget()
    assert isinstance(calendar, CalendarWithToday)
    button = calendar.findChild(type(calendar._today_button),
                                "calendarTodayButton")
    assert button is not None and button.text() == "Сегодня"
    button.click()
    assert field.date() == QDate.currentDate()


def test_calendar_today_updates_calendar_selection(qapp):
    """Кнопка «Сегодня» также выбирает текущую дату в самом календаре."""
    calendar = CalendarWithToday()
    calendar.setSelectedDate(QDate(2020, 5, 17))
    button = calendar.findChild(type(calendar._today_button),
                                "calendarTodayButton")
    button.click()
    assert calendar.selectedDate() == QDate.currentDate()


def test_set_today_programmatic(field):
    field.set_parts(day=1, month="января", year=2026)
    field.set_today()
    assert field.date() == QDate.currentDate()


def test_changed_signal_emits(field, qapp):
    calls: list = []
    field.changed.connect(lambda: calls.append(field.ymd()))
    field.set_parts(day=22)
    assert len(calls) == 1, "изменение даты поднимает changed"


def test_page_fill_today_keeps_api(qapp, appdata, monkeypatch):
    """Методы _fill_today страниц работают поверх единого поля даты."""
    import qt_dialogs
    import main_qt
    monkeypatch.setattr(qt_dialogs, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(qt_dialogs, "alert", lambda *a, **k: None)
    monkeypatch.setattr(qt_dialogs, "choice", lambda *a, **k: None)
    controller = main_qt.AppController(qapp)
    try:
        today = QDate.currentDate()
        for key in ("contract", "spec"):
            flow = getattr(controller, f"{key}_flow")
            flow.date_field.set_parts(day=1, month="января", year=2026)
            flow._fill_today()
            assert flow.date_field.date() == today, key
            assert flow.date_field.ymd()[0] == str(datetime.now().day), key
    finally:
        controller._stop_timers()
        for flow in (controller.spec_flow, controller.contract_flow,
                     controller.additional_flow):
            if getattr(flow, "preview_timer", None) is not None:
                flow.preview_timer.stop()
        controller.window.close()
        controller.window.deleteLater()
