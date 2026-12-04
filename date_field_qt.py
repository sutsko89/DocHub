"""Единое поле даты с календарём и «Сегодня» внутри (редизайн UI).

Замена тройки «день (QLineEdit) + месяц (QComboBox) + год (QComboBox) +
кнопка „Сегодня“» на страницы договора и спецификации: одно поле
QDateEdit с выпадающим календарём; действие «Сегодня» — кнопка внутри
самого календаря (согласованное поведенческое изменение ТЗ).

Контракты, сохранённые от прежней тройки:

* печатная форма получает те же строки: день («10»), месяц в родительном
  падеже («января» — из document_builder.MONTHS_GENITIVE), год («2026»);
  форматные данные документов не меняются (golden-эталоны не трогаются);
* диапазон годов — прежние константы YEAR_RANGE_BACK/FORWARD (5 назад,
  10 вперёд), теперь единственный источник — этот модуль;
* клавиатура: ввод в поле с маской формата, стрелки/модификаторы —
  штатная механика QDateEdit.

Отображение месяца — QLocale(ru_RU) с форматом «dd MMMM yyyy»: Qt для
русской локали в контексте формата даёт родительный падеж («10 января
2026»), что совпадает с MONTHS_GENITIVE; данные формируются по индексу
месяца, расхождений по построению нет.
"""

from __future__ import annotations

from PySide6.QtCore import QDate, QLocale, Qt, Signal
from PySide6.QtWidgets import (
    QCalendarWidget, QDateEdit, QHBoxLayout, QPushButton, QWidget,
)

from document_builder import MONTHS_GENITIVE

#: Диапазон лет поля даты (было: document_page_qt, 2.32.0 задача 2).
YEAR_RANGE_BACK = 5
YEAR_RANGE_FORWARD = 10


def year_choices() -> list[str]:
    """Список годов для поля даты (текущий год — по умолчанию)."""
    current = QDate.currentDate().year()
    return [str(year) for year in range(
        current - YEAR_RANGE_BACK, current + YEAR_RANGE_FORWARD + 1,
    )]


class CalendarWithToday(QCalendarWidget):
    """Календарь поля даты с кнопкой «Сегодня» в нижней строке.

    Действие «Сегодня» живёт внутри календаря (согласованное изменение
    ТЗ): кнопка выбирает текущую дату. QCalendarWidget допускает
    добавление виджета в свой layout — кнопка занимает нижнюю строку
    (проверено на offscreen: геометрия по нижней кромке календаря).
    """

    def __init__(self, on_today=None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setGridVisible(True)
        self.setNavigationBarVisible(True)
        self.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        self.setLocale(QLocale(QLocale.Language.Russian, QLocale.Country.Russia))
        self._on_today = on_today
        today_button = QPushButton("Сегодня", self)
        today_button.setObjectName("calendarTodayButton")
        today_button.setToolTip("Выбрать сегодняшнюю дату")
        today_button.clicked.connect(self._go_today)
        # Нижняя строка layout календаря: месяц сеткой не занят.
        self.layout().addWidget(today_button)
        self._today_button = today_button

    def _go_today(self) -> None:
        """Кнопка «Сегодня»: выбрать текущую дату и закрыть выпадающий список."""
        today = QDate.currentDate()
        self.setSelectedDate(today)
        if self._on_today is not None:
            self._on_today()


class DateFieldQt(QDateEdit):
    """Единое поле даты: ввод/календарь, синхронизация со строками F.DAY и др.

    API для страниц и тестов:

    * ``ymd()`` — тройка строк («10», «января», «2026») для печатной
      формы и подписи формы (п. 4.4);
    * ``set_parts(day=…, month=…, year=…)`` — частичное присваивание
      (месяц — родительный падеж из MONTHS_GENITIVE или номер), заменяет
      прежние setText/setCurrentText в тестах;
    * ``set_today()`` — кнопка «Сегодня» (программный эквивалент).
    """

    #: пользовательское изменение даты (замена прежних textChanged/...)
    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("dateField")
        self.setCalendarPopup(True)
        self.setDisplayFormat("dd MMMM yyyy")
        self.setLocale(QLocale(QLocale.Language.Russian, QLocale.Country.Russia))
        self.setSpecialValueText("—")
        current = QDate.currentDate()
        self.setDateRange(
            QDate(current.year() - YEAR_RANGE_BACK, 1, 1),
            QDate(current.year() + YEAR_RANGE_FORWARD, 12, 31),
        )
        # QDateTimeEdit по умолчанию стартует с 2000-01-01 и клампится к
        # минимуму диапазона — поле даты начинается с сегодняшнего дня
        # (прежняя тройка defaulted к текущему месяцу/году).
        self.setDate(QDate.currentDate())
        self.setCalendarWidget(CalendarWithToday(on_today=self.set_today))
        self.dateChanged.connect(lambda _date: self.changed.emit())

    # ------------------------------------------------------------------ #
    #  Данные печатной формы (F.DAY / F.MONTH / F.YEAR — строки)
    # ------------------------------------------------------------------ #
    def ymd(self) -> tuple[str, str, str]:
        """День, месяц (родительный падеж), год — строки печатной формы."""
        date = self.date()
        return (str(date.day()), MONTHS_GENITIVE[date.month() - 1],
                str(date.year()))

    def set_parts(self, day=None, month=None, year=None) -> None:
        """Частичное присваивание даты (None — оставить текущую).

        ``day``/``year`` — числа или строки; ``month`` — родительный
        падеж из MONTHS_GENITIVE («января») или номер месяца (1..12).
        Вне диапазона годов поле клампится своим QDateEdit-минимумом/максимумом.
        """
        date = self.date()
        day_value = self._as_int(day, date.day())
        month_value = date.month()
        if isinstance(month, str):
            if month in MONTHS_GENITIVE:
                month_value = MONTHS_GENITIVE.index(month) + 1
        elif month is not None:
            month_value = self._as_int(month, month_value)
        year_value = self._as_int(year, date.year())
        target = QDate(year_value, month_value, day_value)
        if not target.isValid():
            target = QDate.currentDate()
        self.setDate(target)

    def set_today(self) -> None:
        """«Сегодня»: день, месяц и год текущей даты (Tk _fill_date)."""
        self.setDate(QDate.currentDate())

    # ------------------------------------------------------------------ #
    #  Служебное
    # ------------------------------------------------------------------ #
    @staticmethod
    def _as_int(value, fallback: int) -> int:
        try:
            text = str(value).strip()
            return int(text) if text else fallback
        except (TypeError, ValueError):
            return fallback


def date_row_widget(field: DateFieldQt, parent: QWidget | None = None) -> QWidget:
    """Строка поля даты: само поле во всю доступную ширину (компоновка)."""
    holder = QWidget(parent)
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(field, 1)
    return holder
