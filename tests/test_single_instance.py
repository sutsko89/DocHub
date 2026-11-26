r"""Именованные мьютексы single_instance (аудит 2.0.1, P2 «Local\ не защищает RDP»).

Проверяются чистые функции имён и referенс из installer_qt.iss; реальный Win32
мьютекс работает только на Windows (покрывается smoke-тестом на раннере).
Здесь же — D10 «деградация Global → Local не молчалива» (перенесено из
test_winlog вместе с удалением Tk-слоя: test_single_instance — общий файл
для GUI-free модуля single_instance).
"""
from __future__ import annotations

import logging
import sys

import pytest

import applog
import single_instance


def test_mutex_name_is_global():
    name = single_instance.mutex_name()
    assert name.startswith("Global\\"), "Local\\ не защищает вторую сессию (RDP)"


def test_mutex_name_contains_product():
    assert "EWDocHub" in single_instance.mutex_name()


def test_mutex_name_includes_sid_when_available(monkeypatch):
    monkeypatch.setattr(single_instance, "_user_sid", lambda: "S-1-5-21-1004663348")
    name = single_instance.mutex_name()
    assert "S-1-5-21-1004663348" in name
    assert name.startswith("Global\\")


def test_user_sid_is_empty_off_windows():
    if sys.platform == "win32":
        pytest.skip("на Windows SID настоящий и не пуст")
    assert single_instance._user_sid() == ""


@pytest.mark.skipif(sys.platform == "win32",
                    reason="на Windows тест создавал бы реальные мьютексы сессии")
def test_acquire_release_cycle_off_windows():
    lock = single_instance.InstanceLock()
    assert lock.acquire() is True
    lock.release()


def test_installer_mutex_constant():
    assert single_instance.INSTALLER_MUTEX_NAME == "Global\\EWDocHub_InstallerMutex"


def test_installer_iss_references_installer_mutex():
    """Установщик (Qt-сборка; installer.iss Tk-сборки удалён) объявляет мьютекс."""
    with open("installer_qt.iss", encoding="utf-8") as fh:
        source = fh.read()
    assert "AppMutex=Global\\EWDocHub_InstallerMutex;Local\\EWDocHub_InstallerMutex" in source


def test_local_fallback_names_cover_global_refusal():
    candidates = single_instance.InstanceLock._mutex_candidates()
    assert "Local\\EWDocHub_InstallerMutex" in candidates
    assert single_instance.INSTALLER_MUTEX_NAME in candidates


# ------------------------------------------------------------------------- #
#  D10: деградация Global → Local видна в журнале (из test_winlog, пост-M8)
# ------------------------------------------------------------------------- #
def capture_logger(child_name: str, records: list) -> logging.Handler:
    """Ловушка записей дочернего логгера ewdochub (propagate=False)."""

    class _Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    logger = logging.getLogger(applog.LOGGER_NAME + "." + child_name)
    handler = _Capture(level=logging.WARNING)
    logger.addHandler(handler)
    return handler


@pytest.fixture()
def mutex_records():
    records: list = []
    handler = capture_logger("single_instance", records)
    try:
        yield records
    finally:
        logging.getLogger(applog.LOGGER_NAME + ".single_instance").removeHandler(handler)


def test_mutex_degradation_is_logged(mutex_records):
    single_instance._log_mutex_degradation(
        "Global\\EWDocHub_SingleInstance_sid", 5,
    )
    assert len(mutex_records) == 1
    message = mutex_records[0].getMessage()
    assert "Global\\EWDocHub_SingleInstance_sid" in message
    assert "Local" in message, "деградация названа прямо"
    assert mutex_records[0].levelname == "WARNING"


def test_mutex_degradation_logger_never_raises(monkeypatch):
    def boom(name):
        raise RuntimeError("журнал недоступен")

    monkeypatch.setattr(applog, "get_logger", boom)
    single_instance._log_mutex_degradation("Global\\X", 5)  # не падает


def test_mutex_candidates_keep_global_first_local_last():
    names = single_instance.InstanceLock._mutex_candidates()
    assert names[0].startswith("Global\\") and names[2].startswith("Local\\"), \
        "после недоступного Global идёт Local с тем же именем"
