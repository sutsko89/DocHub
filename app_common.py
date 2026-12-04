"""GUI-free константы и настройки приложения (этап M1 миграции Tk → PySide6).

Развязка GUI-контроллеров от каркаса: во время миграции ширины разметки,
печатные настройки спецификации, версию и хелперы каретки контроллеры брали
поздним ``import main`` внутри методов (16 мест — цикл «каркас импортирует
контроллер, контроллер импортирует каркас»). Теперь они лежат здесь и
импортируются напрямую; после удаления Tk-слоя (пост-M8) — единственное
место общих констант и настроек.

Состав (план миграции, этап M1):

* ``APP_VERSION`` — единый источник версии приложения: его читает
  EWDochub_qt.spec при сборке (VersionInfo exe) и обновляет
  tools/bump_version.py. Строка остаётся чисто числовой «X.Y.Z» —
  регулярка spec-файла и updater.parse_version не ломаются;
* ``APP_UI_FLAVOR`` — признак интерфейса сборки для канала обновлений
  (план миграции, раздел И.2): сравнение версий идёт по числовой части,
  флейвор в сравнение не входит. С пост-M8 (удаление Tk-слоя) сборка
  одна — значение ``"qt"``; в дереве 2.29.0 значение было ``"tk"``
  (Qt-каркас объявлял себя в main_qt.UI_FLAVOR), сохранено для истории
  канала обновлений;
* константы разметки, которые используют контроллеры страниц
  (ENTRY_WIDTH / SHORT_WIDTH / LEFT_PANEL_WIDTH);
* чтение и атомарная запись settings.json (settings_path / load_settings /
  write_settings) и печатные настройки спецификации (DEFAULT_SPEC_SETTINGS /
  get_spec_settings) — с прежним клампом ``spec_vat_rate`` и годом
  «на момент вызова» (аудит 2.0.1);
* хелперы каретки и телефона (restore_caret_after_reformat /
  make_phone_formatter) — аргументы duck-typed, tkinter модуль не
  импортирует (константа ``tk.INSERT`` заменена равнозначным
  литералом ``"insert"``).

Модуль GUI-free: ядро (storage, services, document_builder, updater)
остаётся без изменений (план миграции, В.3).
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime

from document_builder import (
    SPEC_APPENDIX_NUMBER, SPEC_VAT_RATE, digits_only, format_phone,
)

APP_VERSION = "2.33.0"

# Признак интерфейса сборки (план миграции, И.2). Пост-M8 (удаление Tk-слоя)
# сборка одна — PySide6: значение "qt". В 2.28.2–2.29.0 здесь было "tk"
# (флейвор паритетной эпохи; Qt-каркас объявлял себя в main_qt.UI_FLAVOR —
# updater_qt читает сначала его, app_common остаётся запасным значением).
# Отображение версии — «X.Y.Z-qt»; updater.parse_version сравнивает числовую
# часть, поэтому флейвор не делает сборку «новее» той же версии.
APP_UI_FLAVOR = "qt"

# ---------- Константы разметки, используемые контроллерами страниц ----------
# Логические пиксели: умножаются на app.scale в месте использования.
ENTRY_WIDTH = 300
SHORT_WIDTH = 150
LEFT_PANEL_WIDTH = 400

# ---------- Компоновка форм: порог «две панели ↔ вкладки» ----------
# Редизайн UI: страницы документов (договор, доп. соглашение, спецификация)
# при широкой рабочей области показывают поля и предпросмотр рядом, при
# узком окне — вкладками. Порог — по «рабочей» ширине страницы: ширина
# окна минус сайдбар (210) и боковые отступы страницы (48).
#
# Проверка арифметики: минимум окна 1120 − 210 − 48 = 862 < 920 → вкладки;
# базовое окно 1280 − 210 − 48 = 1022 ≥ 920 → две панели. Минимальные
# ширины панелей при двух колонках: 320 + 560 + зазор 16 = 896 ≤ 920 —
# обе колонки помещаются при переходе порога.
DUAL_PANE_MIN_WIDTH = 920

# ---------- Сохранение настроек между запусками ----------
SETTINGS_DIR_NAME = "DogovorGenerator"


def settings_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, SETTINGS_DIR_NAME, "settings.json")


def load_settings() -> dict:
    try:
        with open(settings_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def write_settings(settings: dict) -> bool:
    """Сохраняет настройки атомарно (tmp + os.replace).

    Прямая перезапись при аварийном завершении оставляла обрезанный файл,
    из-за чего тема, геометрия окна и папка документов молча сбрасывались.
    """
    path = settings_path()
    tmp = path + ".tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(settings, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except (OSError, TypeError, ValueError) as exc:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        print(f"Не удалось сохранить настройки ({path}): {exc}", file=sys.stderr)
        return False


# ---------- Настройки печатной формы спецификации (п. 9.7) ----------
# Магические значения печатной формы спецификации вынесены в settings.json:
# поставщик, подписант, город, год, ставка НДС и номер приложения меняются
# без правки кода. Отсутствующие или битые значения заменяются дефолтами.
# Год здесь НЕ фиксируется: раньше datetime.now().year вычислялся при импорте
# модуля, и приложение, пережившее Новый год в запущенном виде, ставило в
# спецификации прошлый год (аудит 2.0.1). Актуальный год берётся на момент
# вызова get_spec_settings().
DEFAULT_SPEC_SETTINGS = {
    "spec_supplier": "ООО «Эдельвейс»",
    "spec_supplier_signatory": "А.Н. Верещагин",
    "spec_city": "Хабаровск",
    "spec_vat_rate": SPEC_VAT_RATE,
    "spec_appendix_number": SPEC_APPENDIX_NUMBER,
}


def get_spec_settings() -> dict:
    """Печатная форма спецификации: дефолты, перекрытые settings.json."""
    saved = load_settings()
    out = dict(DEFAULT_SPEC_SETTINGS)
    out["spec_year"] = datetime.now().year  # на момент вызова, не импорта
    for key in out:
        value = saved.get(key)
        if value is None:
            continue
        if key == "spec_vat_rate":
            try:
                out[key] = max(0, min(int(value), 100))
            except (TypeError, ValueError):
                pass
        elif key == "spec_year":
            try:
                out[key] = int(value)
            except (TypeError, ValueError):
                pass
        else:
            out[key] = str(value)
    return out


# ---------- Хелперы каретки и телефона ----------


def restore_caret_after_reformat(entry, caret, old_len, new_len):
    """Ставит курсор с поправкой на изменение длины строки при переформатировании.

    При var.set() Tk сбрасывает курсор в непредсказуемую позицию — без этой
    поправки ввод телефона «рассыпается» уже со второй цифры. Установка через
    after_idle: внутренний callback Entry обновляет текст и курсор ПОСЛЕ
    нашего trace-обработчика, поэтому немедленный icursor затирается.
    """
    if entry is None or caret is None:
        return

    def _apply():
        try:
            entry.icursor(min(max(caret + new_len - old_len, 0), new_len))
        except Exception:
            pass

    try:
        entry.after_idle(_apply)
    except Exception:
        _apply()


def make_phone_formatter(var: "tk.StringVar", entry=None):
    """Trace-функция: переформатирует ввод телефона в маску +7 (___) ___-__-__."""

    def _format(*_args):
        raw = var.get()
        digits = digits_only(raw)
        if digits.startswith("8"):
            digits = "7" + digits[1:]
        if digits and not digits.startswith("7"):
            digits = "7" + digits
        formatted = format_phone(digits)
        if raw == formatted:
            return
        caret = None
        if entry is not None:
            try:
                # tk.INSERT == "insert": литерал вместо константы tkinter,
                # чтобы модуль оставался GUI-free (M1) — значение то же.
                caret = entry.index("insert")
            except Exception:
                caret = None
        var.set(formatted)
        restore_caret_after_reformat(entry, caret, len(raw), len(formatted))

    return _format
