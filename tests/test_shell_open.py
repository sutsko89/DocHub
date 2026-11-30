"""GUI-free ядро папки документов (shell_open.documents_dir_*) — объединение после M8.

До объединения каждая Qt-страница несла собственную копию резолва с разной
обработкой отказов (заметка M5: «объединение — после M8»). Тексты и
поведение каждой сигнатуры закреплены здесь дословно по копиям 2.29.0:

* documents_dir_for_save    — недоступная папка честно отклоняет сохранение
  с текстом для диалога (решение M3, отличие от Tk-фолбэка);
* documents_dir_for_import  — выбранная папка при сбое даёт ошибку в отчёт
  импорта (хвост «повторите импорт»), дефолтная не прерывает импорт;
* documents_dir_background  — сырой OSError без обёрток (фоновые задачи);
* documents_dir_stated      — путь «как заявлено», без записи на диск.

Тесты без GUI: сбой makedirs моделируется путём, существующим как файл
(os.makedirs с exist_ok=True даёт FileExistsError — детерминированно на
обеих платформах); папка «Документы» подменяется monkeypatch'ем.
"""
from __future__ import annotations

import os

import pytest

import shell_open


@pytest.fixture()
def documents_root(tmp_path, monkeypatch):
    """Изолированная «папка Документы» + её подмена в shell_open."""
    root = tmp_path / "Documents"
    root.mkdir()
    monkeypatch.setattr(shell_open, "documents_known_folder", lambda: str(root))
    return root


def _settings(custom: str) -> dict:
    return {"documents_dir": custom}


# --------------------------------------------------------------------------- #
#  documents_dir_for_save — сохранение документа
# --------------------------------------------------------------------------- #
def test_for_save_returns_and_creates_custom_dir(documents_root, tmp_path):
    custom = tmp_path / "docs-custom"
    result = shell_open.documents_dir_for_save(_settings(str(custom)))
    assert result == str(custom)
    assert custom.is_dir()


def test_for_save_custom_unavailable_raises_dialog_text(documents_root, tmp_path):
    blocker = tmp_path / "blocked-file"
    blocker.write_text("файл, а не папка", encoding="utf-8")
    with pytest.raises(OSError) as exc:
        shell_open.documents_dir_for_save(_settings(str(blocker)))
    text = str(exc.value)
    assert str(blocker) in text
    assert "Папка документов недоступна" in text
    assert "Выберите другую папку в «Настройках»." in text


def test_for_save_default_dir_created(documents_root):
    result = shell_open.documents_dir_for_save(_settings(""))
    assert result == os.path.join(str(documents_root), "EW.DocHub")
    assert os.path.isdir(result)


def test_for_save_default_unavailable_raises_honest_text(documents_root, tmp_path):
    blocker = documents_root / "EW.DocHub"
    blocker.write_text("файл, а не папка", encoding="utf-8")
    with pytest.raises(OSError) as exc:
        shell_open.documents_dir_for_save(_settings(""))
    text = str(exc.value)
    assert str(blocker) in text
    assert "Папка документов по умолчанию недоступна" in text
    assert "Проверьте права доступа." in text


def test_for_save_blank_custom_falls_back_to_default(documents_root):
    result = shell_open.documents_dir_for_save(_settings("   "))
    assert result == os.path.join(str(documents_root), "EW.DocHub")


# --------------------------------------------------------------------------- #
#  documents_dir_for_import — фоновый импорт
# --------------------------------------------------------------------------- #
def test_for_import_custom_unavailable_raises_import_tail(documents_root, tmp_path):
    blocker = tmp_path / "blocked-file"
    blocker.write_text("файл, а не папка", encoding="utf-8")
    with pytest.raises(OSError) as exc:
        shell_open.documents_dir_for_import(_settings(str(blocker)))
    text = str(exc.value)
    assert "Выберите другую папку в «Настройках» и повторите импорт." in text


def test_for_import_swallows_default_error(documents_root, tmp_path):
    blocker = documents_root / "EW.DocHub"
    blocker.write_text("файл, а не папка", encoding="utf-8")
    result = shell_open.documents_dir_for_import(_settings(""))
    assert result == str(blocker)  # путь возвращён, импорт не прерван


def test_for_import_creates_default(documents_root):
    result = shell_open.documents_dir_for_import(_settings(""))
    assert os.path.isdir(result)


# --------------------------------------------------------------------------- #
#  documents_dir_background — фоновые задачи
# --------------------------------------------------------------------------- #
def test_background_custom_unavailable_raises_raw(documents_root, tmp_path):
    blocker = tmp_path / "blocked-file"
    blocker.write_text("файл, а не папка", encoding="utf-8")
    with pytest.raises(FileExistsError):  # сырой OSError, без текста диалога
        shell_open.documents_dir_background(_settings(str(blocker)))


def test_background_default_unavailable_raises_raw(documents_root):
    blocker = documents_root / "EW.DocHub"
    blocker.write_text("файл, а не папка", encoding="utf-8")
    with pytest.raises(FileExistsError):
        shell_open.documents_dir_background(_settings(""))


def test_background_creates_default(documents_root):
    result = shell_open.documents_dir_background(_settings(""))
    assert os.path.isdir(result)


# --------------------------------------------------------------------------- #
#  documents_dir_stated — показ пути без записи
# --------------------------------------------------------------------------- #
def test_stated_returns_custom_without_creation(documents_root, tmp_path):
    custom = tmp_path / "not-created"
    result = shell_open.documents_dir_stated(_settings(str(custom)))
    assert result == str(custom)
    assert not custom.exists()


def test_stated_returns_default_without_creation(documents_root):
    result = shell_open.documents_dir_stated(_settings(""))
    assert result == os.path.join(str(documents_root), "EW.DocHub")
    assert not os.path.exists(result)  # страница настроек не создаёт папки
