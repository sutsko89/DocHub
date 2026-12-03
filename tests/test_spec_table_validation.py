"""Валидация ячеек таблицы спецификации (аудит 2.0.1, P2 «мёртвые валидаторы»).

Tk-слой удалён (пост-M8): валидаторы, санитизация и лимит вставки живут в
GUI-free ядре spec_table_core — единственном источнике правил для Qt-таблицы
(spec_table_qt.SpecTableQt). Проверяются без GUI; живой контекст ввода
закрывается smoke_qt и тестами страницы спецификации.
"""
from __future__ import annotations

import os
import sys

import spec_table_core as core


def test_digits_validator():
    assert core.validate_digits("")
    assert core.validate_digits("12")
    assert core.validate_digits("12,5")
    assert core.validate_digits("12.5")
    assert not core.validate_digits("abc")
    assert not core.validate_digits("12а")  # кириллица не пролезает
    assert not core.validate_digits("1 2")


def test_price_validator():
    assert core.validate_price("1 000,50")   # разряды и копейки
    assert core.validate_price("150.00")
    assert core.validate_price("")
    assert not core.validate_price("150 руб")
    assert not core.validate_price("1,5шт")


def test_sanitize_qty():
    assert core.sanitize_value("qty", "abc") == ""      # мусор отсекается
    assert core.sanitize_value("qty", "12,5") == "12.5"  # нормализация
    assert core.sanitize_value("qty", "42") == "42"


def test_sanitize_price():
    assert core.sanitize_value("price", "1 000,50") == "1000.50"
    # «Единицы измерения» из буфера Excel аккуратно отчищаются до числа.
    assert core.sanitize_value("price", "150 руб") == "150"


def test_sanitize_name_untouched():
    assert core.sanitize_value("name", "Болт М8 оцинк.") == "Болт М8 оцинк."
    assert core.sanitize_value("unit", "шт.") == "шт."


def test_sanitize_survives_repeated_separators():
    assert core.sanitize_value("price", "1.000.000") == "1000000"
    assert core.sanitize_value("qty", "2.052,59") == "2052.59"


# --------------------------------------------------------------------------- #
#  PERF-1: лимит вставки блока из Excel (D2/R-08)
# --------------------------------------------------------------------------- #
def _matrix(rows: int) -> list[list[str]]:
    return [[f"Позиция {n}", "1", "шт.", "10"] for n in range(1, rows + 1)]


def test_paste_plan_unlimited_block_is_clamped_to_max_rows():
    usable, dropped = core.paste_plan(_matrix(600), 0, core.MAX_ROWS)
    assert len(usable) == 500 and dropped == 100


def test_paste_plan_small_block_unchanged():
    usable, dropped = core.paste_plan(_matrix(10), 0, core.MAX_ROWS)
    assert len(usable) == 10 and dropped == 0


def test_paste_plan_clamp_respects_start_row():
    # Вставка в непустую таблицу со сдвигом r0: 250 + 300 → в лимит входят 250.
    usable, dropped = core.paste_plan(_matrix(300), 250, core.MAX_ROWS)
    assert len(usable) == 250 and dropped == 50


def test_paste_plan_start_row_beyond_limit_keeps_nothing():
    usable, dropped = core.paste_plan(_matrix(50), 600, core.MAX_ROWS)
    assert usable == [] and dropped == 50


def test_paste_plan_exactly_to_limit_no_drop():
    usable, dropped = core.paste_plan(_matrix(500), 0, core.MAX_ROWS)
    assert len(usable) == 500 and dropped == 0, "вставка ровно до лимита без обрезки"


def test_paste_notice_message_names_both_numbers():
    message = core.paste_notice_text(500, 100, core.MAX_ROWS)
    assert "Вставлено 500" in message and "отброшено 100" in message
    assert "500 строк" in message, "назван лимит"


# --------------------------------------------------------------------------- #
#  2.33 (задача 6): правка «Кол-во»/«Цена за ед.» по двойному клику
# --------------------------------------------------------------------------- #
# Правка идёт через SpecCellDelegate.createEditor: раньше валидатор
# строился из python-re.Pattern, QRegularExpressionValidator поднимал
# TypeError, PySide6 глотал исключение и редактор не создавался — двойной
# клик молча ничего не делал в колонках 2 и 4.
if sys.platform != "win32" and not os.environ.get("DISPLAY"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_delegate_creates_editor_for_every_data_column(qapp):
    from PySide6.QtWidgets import QStyleOptionViewItem

    from spec_table_qt import SpecTableQt

    table = SpecTableQt()
    try:
        option = QStyleOptionViewItem()
        for column in (1, 2, 3, 4):  # Наименование, Кол-во, Ед. изм., Цена
            index = table.model().index(0, column)
            editor = table.itemDelegate().createEditor(table, option, index)
            assert editor is not None, f"колонка {column}: редактор не создан"
    finally:
        table.deleteLater()


def test_double_click_opens_editor_in_qty_and_price(qapp):
    from PySide6.QtWidgets import (
        QAbstractItemDelegate, QAbstractItemView, QLineEdit,
    )

    from spec_table_qt import SpecTableQt

    table = SpecTableQt()
    try:
        for column in (2, 4):
            opened = table.edit(
                table.model().index(0, column),
                QAbstractItemView.EditTrigger.DoubleClicked,
                None,
            )
            assert opened, f"колонка {column}: двойной клик не открыл редактор"
            assert table.state() == QAbstractItemView.State.EditingState
            editors = table.viewport().findChildren(QLineEdit)
            assert editors, f"колонка {column}: редактор не в дереве виджетов"
            if column == 2:
                assert editors[-1].validator() is not None, \
                    "«Кол-во» — валидатор ввода потерян"
            table.closeEditor(
                editors[-1], QAbstractItemDelegate.EndEditHint.NoHint,
            )
    finally:
        table.deleteLater()
