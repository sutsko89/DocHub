"""Открытие файлов и показ в проводнике без интерфейса (этап M3 миграции).

GUI-free ядро операций «Открыть файл» и «Показать в папке» — общий для
Qt-страниц (CP1: тост сохранения спецификации) и будущих этапов M4+.
Tk-версии main.open_file / main.show_in_folder остаются как есть до M8
(они связаны с Tk-алертом ui.alert и уходят вместе с Tk-слоем): здесь —
те же системные вызовы и та же диагностика в applog, но без диалогов;
функции возвращают успех, а сообщение об отказе показывает вызывающий
слой (main_qt._open_path / _show_path — qt-алерты, как и было в M2).

Контракты сохранены дословно (п. 6.2):

* отсутствующий файл — сразу отказ (xdg-open возвращает 0 даже для
  несуществующего пути), вызывающий код честно сообщает «сохранён»
  без ложного «открыт»;
* show_in_folder показывает файл в проводнике, НЕ запуская его.
"""

from __future__ import annotations

import ctypes
import os
import platform
import subprocess
import sys

import applog


def documents_known_folder() -> str:
    """Папка «Документы» пользователя (п. 6.2) — GUI-free, для Qt-страниц.

    Windows: SHGetKnownFolderPath(FOLDERID_Documents). На не-Windows и при
    любом сбое — fallback «~/Documents», как у Tk-версии
    win_shell.documents_known_folder. Копия сознательна: win_shell
    импортирует tkinter (хуки окна) и в Qt-сборку не включается; Tk-версия
    уходит вместе с Tk-слоем (M8), тогда копия объединяется.
    """
    if sys.platform == "win32":
        try:
            import uuid as _uuid

            class _GUID(ctypes.Structure):
                _fields_ = [
                    ("Data1", ctypes.c_ulong),
                    ("Data2", ctypes.c_ushort),
                    ("Data3", ctypes.c_ushort),
                    ("Data4", ctypes.c_ubyte * 8),
                ]

            guid = _GUID()
            known = _uuid.UUID("FDD39AD0-238F-46AF-ADB4-6C85480369C7")  # FOLDERID_Documents
            guid.Data1, guid.Data2, guid.Data3 = (
                known.time_low, known.time_mid, known.time_hi_version,
            )
            guid.Data4[:] = known.bytes[8:]
            out = ctypes.c_void_p()
            hr = ctypes.windll.shell32.SHGetKnownFolderPath(
                ctypes.byref(guid), 0, None, ctypes.byref(out)
            )
            if hr == 0 and out.value:
                documents = ctypes.wstring_at(out.value)
                ctypes.windll.ole32.CoTaskMemFree(out)
                return documents
            if out.value:
                ctypes.windll.ole32.CoTaskMemFree(out)
        except Exception as exc:  # noqa: BLE001 — есть USERPROFILE-fallback
            applog.get_logger("files").warning(
                "SHGetKnownFolderPath не сработал (%s) — fallback ~/Documents",
                type(exc).__name__,
            )
        profile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
        return os.path.join(profile, "Documents")
    return os.path.join(os.path.expanduser("~"), "Documents")


# --------------------------------------------------------------------------- #
#  Папка документов: разрешение пути (п. 2.8, 6.2) — общее ядро Qt-страниц
# --------------------------------------------------------------------------- #
# Объединение копий после M8 (заметка M5: «копия documents_dir/
# party_documents_dir — сознательная…; объединение — после M8»). До
# объединения каждая Qt-страница несла собственную копию резолва; сигнатуры
# поведения различались и сохранены дословно:
#
#   documents_dir_for_save    — сохранение документа (lifecycle_qt, spec_page_qt):
#     недоступная выбранная/дефолтная папка честно отклоняет сохранение
#     с текстом для диалога (решение M3 — отличие от Tk-фолбэка);
#   documents_dir_for_import  — фоновый импорт (import_qt): выбранная папка
#     при сбое — ошибка в отчёт импорта (хвост «повторите импорт»),
#     дефолтная при сбое не прерывает импорт (сознательное гашение);
#   documents_dir_background  — фоновые задачи (startup_qt, registry-сверка):
#     сырой OSError без обёрток — сбой гасится на уровне задачи;
#   documents_dir_stated      — показ пути на странице «Настройки»
#     (settings_page_qt): файловую систему не трогает, отказы гасит слой.
#
# Tk-контроллеры не переводятся на это ядро: они используют
# win_shell.documents_known_folder (копия documents_known_folder здесь —
# сознательная, win_shell тянет tkinter и в Qt-сборку не включается) и
# уходят вместе с Tk-слоем отдельной задачей.

_SAVE_CUSTOM_TAIL = "Выберите другую папку в «Настройках»."
_IMPORT_CUSTOM_TAIL = "Выберите другую папку в «Настройках» и повторите импорт."


def _custom_documents_dir(settings) -> str:
    """Выбранная в настройках папка (пустая строка/пробелы = «не выбрана»)."""
    return str((settings.get("documents_dir") or "")).strip()


def documents_dir_for_save(settings) -> str:
    """Папка документов для сохранения: настройка либо «Документы/EW.DocHub».

    Недоступная папка не подменяется молча (п. 2.8): OSError с текстом,
    пригодным для диалога, отклоняет сохранение вызывающим слоем.
    """
    custom = _custom_documents_dir(settings)
    if custom:
        try:
            os.makedirs(custom, exist_ok=True)
            return custom
        except OSError as exc:
            raise OSError(
                "Папка документов недоступна:\n"
                f"{custom}\n{exc}\n\n"
                f"{_SAVE_CUSTOM_TAIL}"
            ) from exc
    base = os.path.join(documents_known_folder(), "EW.DocHub")
    try:
        os.makedirs(base, exist_ok=True)
    except OSError as exc:
        raise OSError(
            "Папка документов по умолчанию недоступна:\n"
            f"{base}\n{exc}\n\nПроверьте права доступа."
        ) from exc
    return base


def documents_dir_for_import(settings) -> str:
    """Папка документов для фонового импорта: без диалогов (Tk-паритет).

    Импорт выполняется в отдельном потоке, где нельзя показывать окна:
    выбранная папка при сбое даёт ошибку в отчёт импорта, сбой дефолтной
    не прерывает импорт (сознательное гашение — копия 2.29.0 дословно).
    """
    custom = _custom_documents_dir(settings)
    if custom:
        try:
            os.makedirs(custom, exist_ok=True)
            return custom
        except OSError as exc:
            raise OSError(
                "Папка документов недоступна:\n"
                f"{custom}\n{exc}\n\n"
                f"{_IMPORT_CUSTOM_TAIL}"
            ) from exc
    base = os.path.join(documents_known_folder(), "EW.DocHub")
    try:
        os.makedirs(base, exist_ok=True)
    except OSError:
        pass
    return base


def documents_dir_background(settings) -> str:
    """Папка документов для фоновых задач: сырые makedirs без обёрток.

    Выбранная папка при недоступности не подменяется молча: сырой OSError
    (не текст диалога) — сбой гасит на своём уровне задача/сверка.
    """
    custom = _custom_documents_dir(settings)
    if custom:
        os.makedirs(custom, exist_ok=True)
        return custom
    base = os.path.join(documents_known_folder(), "EW.DocHub")
    os.makedirs(base, exist_ok=True)
    return base


def documents_dir_stated(settings) -> str:
    """Папка документов «как заявлено настройкой» — без записи на диск.

    Страница «Настройки» показывает путь честно и не создаёт недоступные
    папки молча: создание выполняет только выбор доступной папки.
    """
    custom = _custom_documents_dir(settings)
    if custom:
        return custom
    return os.path.join(documents_known_folder(), "EW.DocHub")


def open_file_system(file_path) -> bool:
    """Открывает файл системным приложением и возвращает успех.

    Отсутствующий файл — False и запись в журнал (без диалога). Ошибки
    запуска тоже False: сообщение формирует вызывающий слой.
    """
    if not file_path or not os.path.exists(file_path):
        applog.get_logger("files").warning(
            "Открытие отменено: файла нет на диске (%s)",
            os.path.splitext(str(file_path or ""))[1].lower(),
        )
        return False
    try:
        if platform.system() == "Windows":
            os.startfile(file_path)  # noqa: S606
        elif platform.system() == "Darwin":
            if subprocess.run(["open", file_path], check=False).returncode != 0:
                return False
        else:
            if subprocess.run(["xdg-open", file_path], check=False).returncode != 0:
                return False
        return True
    except Exception as exc:
        applog.get_logger("files").warning(
            "Не удалось открыть файл (%s): %s",
            os.path.splitext(str(file_path))[1].lower(), type(exc).__name__,
        )
        return False


def show_in_file_manager(file_path: str) -> bool:
    """Показ файла в проводнике без запуска; False — файла нет/сбой вызова.

    На Windows — explorer /select (файл выделяется), на macOS — open -R,
    на остальных — открытие папки файла через xdg-open.
    """
    if not file_path or not os.path.exists(file_path):
        applog.get_logger("files").warning(
            "Показ в папке отменён: файла нет на диске (%s)",
            os.path.splitext(str(file_path or ""))[1].lower(),
        )
        return False
    try:
        if platform.system() == "Windows":
            subprocess.run(
                ["explorer", "/select,", os.path.normpath(file_path)], check=False,
            )
        elif platform.system() == "Darwin":
            subprocess.run(["open", "-R", file_path], check=False)
        else:
            subprocess.run(["xdg-open", os.path.dirname(file_path)], check=False)
        return True
    except Exception as exc:
        applog.get_logger("files").warning(
            "Не удалось открыть папку: %s", type(exc).__name__,
        )
        return False
