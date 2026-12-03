"""Проверка диска, а не памяти (п. 7.2): сервисный слой пишет реальные файлы.

После ``services.save_document``:
  * файл .docx существует на диске и открывается как документ;
  * текст печатной формы содержит подстановки;
  * новый ``DataStore()`` (прочитанный с диска) видит запись с теми же данными;
  * ``save()`` возвращает True, а не ложный успех.
"""
from __future__ import annotations

import os

import pytest
from docx import Document as open_docx

import services
import storage
from document_builder import (
    F, SPEC_FOOTER_SIZE_PT, docx_to_text, format_amount,
)
from render_helpers import SPEC_ITEMS, spec_rec, spec_total


def _contract_draft(party: dict, fields: dict) -> dict:
    date_text = f"{fields[F.DAY]} {fields[F.MONTH]}"
    return {
        "kind": storage.KIND_CONTRACT,
        "party_id": party["id"],
        "number": fields[F.NUMBER],
        "date": date_text,
        "data": dict(fields),
        "extra": {"day": fields[F.DAY], "month": fields[F.MONTH], "is_ip": False},
        "text": "",
    }


def test_save_contract_disk_roundtrip(store, tmp_path, ooo_fields):
    party = store.add_counterparty(
        "ooo", {k: v for k, v in ooo_fields.items()
                if k not in (F.NUMBER, F.DAY, F.MONTH)}
    )
    draft = _contract_draft(party, ooo_fields)
    result = services.save_document(store, draft, str(tmp_path))

    assert result["ok"] is True and result["error"] is None
    path = result["path"]

    # 1) файл на диске
    assert os.path.exists(path)
    # 2) открывается как .docx и содержит подстановки
    text = docx_to_text(open_docx(path))
    assert "№ 516" in text and ooo_fields[F.INN] in text
    assert "{{" not in text
    # 3) запись есть в реестре (в памяти)
    assert result["record"] in store.documents
    # 4) новый DataStore с диска видит ту же запись
    reloaded = storage.DataStore()
    loaded = next(d for d in reloaded.documents if d["number"] == "516")
    assert reloaded.document_body(loaded["id"])["data"][F.INN] == ooo_fields[F.INN]
    assert reloaded.document_body(loaded["id"])["extra"]["is_ip"] is False
    # 5) save() возвращает True
    assert store.save() is True


def test_save_spec_disk_roundtrip(store, tmp_path, ooo_fields):
    party = store.add_counterparty(
        "ooo", {k: v for k, v in ooo_fields.items()
                if k not in (F.NUMBER, F.DAY, F.MONTH)}
    )
    contract = store.add_document(
        storage.KIND_CONTRACT, party["id"], "516", "10 января",
        data=dict(ooo_fields), extra={"day": "10", "month": "января",
                                      "is_ip": False}, text="",
    )
    rec = spec_rec(party, contract)
    draft = {
        "kind": storage.KIND_SPEC,
        "party_id": party["id"],
        "number": rec["number"],
        "date": "15 января",
        "data": rec["data"],
        "extra": rec["extra"],
        "text": "предпросмотр спецификации",
    }
    result = services.save_document(store, draft, str(tmp_path))

    assert result["ok"] is True
    path = result["path"]
    assert os.path.exists(path)
    text = docx_to_text(open_docx(path))
    assert format_amount(spec_total()) in text
    assert SPEC_ITEMS[0]["name"] in text
    assert "{{" not in text

    reloaded = storage.DataStore()
    loaded = next(d for d in reloaded.documents if d["kind"] == storage.KIND_SPEC)
    assert reloaded.document_body(loaded["id"])["extra"]["contract_number"] == "516"
    assert reloaded.document_body(loaded["id"])["extra"]["total"] == pytest.approx(spec_total())


def test_same_document_name_gets_numbered_suffix(store, tmp_path, ooo_fields):
    party = store.add_counterparty(
        "ooo", {k: v for k, v in ooo_fields.items()
                if k not in (F.NUMBER, F.DAY, F.MONTH)}
    )
    first = services.save_document(store, _contract_draft(party, ooo_fields),
                                   str(tmp_path))
    second = services.save_document(store, _contract_draft(party, ooo_fields),
                                    str(tmp_path))
    assert first["ok"] and second["ok"]
    assert first["path"] != second["path"]
    assert "(2)" in os.path.basename(second["path"])


def test_spec_printed_total_matches_printed_lines(store, ooo_fields):
    """П. 9.8: «Итого» печатной формы равен сумме напечатанных строк.

    Копеечный раскол (3 × 3,335 + 1 × 1,115): строки дают 11,13, сырая
    сумма — 11,12. Старый путь писал в реестр сырую сумму и печатал её
    в «Итого» — расхождение с таблицей на копейку. Единый spec_total
    исключает его и исправляет итог старых записей.
    """
    from document_builder import parse_decimal, spec_total as db_spec_total

    party = store.add_counterparty("ooo", ooo_fields)
    items = [
        {"name": "Кабель", "qty": 3.0, "unit": "м", "price": 3.335},
        {"name": "Разъём", "qty": 1.0, "unit": "шт", "price": 1.115},
    ]
    rec = spec_rec(party, None)
    rec["extra"]["items"] = items
    rec["extra"]["total"] = 11.12  # сырая сумма, как её писала версия до 2.14.0
    rec["number"] = "13"

    doc = services.render_spec(rec, store)
    text = docx_to_text(doc)

    expected = format_amount(db_spec_total(items))
    raw = format_amount(parse_decimal("11.120"))
    assert expected == "11,13" and raw == "11,12"
    assert expected in text, "«Итого» — сумма копеечных строк"
    assert raw not in text, "сырая сумма больше не печатается как итог"
    assert "{{" not in text


# --------------------------------------------------------------------------- #
#  DEF-2: предохранитель остаточных {{…}} перед записью
# --------------------------------------------------------------------------- #
def test_save_document_blocked_by_unfilled_token(store, tmp_path, monkeypatch,
                                                 ooo_fields):
    """Документ с незаполненным {{…}} не записывается; сообщение называет токен."""
    party = store.add_counterparty(
        "ooo", {k: v for k, v in ooo_fields.items()
                if k not in (F.NUMBER, F.DAY, F.MONTH)}
    )
    doc = open_docx()
    doc.add_paragraph("Спецификация {{item_1}} и {{INN}}")
    monkeypatch.setattr(services, "build_record_docx", lambda draft, store_: doc)
    draft = _contract_draft(party, ooo_fields)
    result = services.save_document(store, draft, str(tmp_path))

    assert result["ok"] is False
    assert "{{item_1}}" in result["error"] and "{{INN}}" in result["error"]
    assert result["path"] is None, "файл не записывается вовсе"
    leftovers = [p for p in tmp_path.iterdir()
                 if p.name.endswith((".docx", ".docx.tmp"))]
    assert leftovers == [], "на диске ничего не осталось"
    assert store.documents == [], "запись в реестр не добавлялась"


def test_save_document_allows_imported_text_with_braces(store, tmp_path,
                                                        monkeypatch):
    """Импортированный текст с «{{» — легитимное содержимое: guard не мешает."""
    doc = open_docx()
    doc.add_paragraph("Файл с {{плейсхолдером}} из сторонней системы")
    monkeypatch.setattr(services, "build_record_docx", lambda draft, store_: doc)
    draft = {
        "kind": storage.KIND_UNKNOWN, "party_id": None, "number": "1",
        "date": "", "data": {}, "extra": {}, "text": "",
    }
    result = services.save_document(store, draft, str(tmp_path))
    assert result["ok"] is True
    assert os.path.exists(result["path"])


# --------------------------------------------------------------------------- #
#  DEF-4: честный откат транзакции save_document
# --------------------------------------------------------------------------- #
def _failing_save(store, message="Не удалось записать реестр: отказ ОС"):
    """Подмена save(): запись реестра падает после того, как файл записан."""
    def fail():
        store.last_error = message
        return False
    return fail


def test_rollback_removes_file_and_created_folder(store, tmp_path, monkeypatch,
                                                  ooo_fields):
    """Сценарий 1: файл и созданная транзакцией пустая папка удалены."""
    party = store.add_counterparty(
        "ooo", {k: v for k, v in ooo_fields.items()
                if k not in (F.NUMBER, F.DAY, F.MONTH)}
    )
    docs_dir = tmp_path / "ООО Ромашка"  # папки ещё нет — её создаст транзакция
    monkeypatch.setattr(store, "save", _failing_save(store))

    result = services.save_document(store, _contract_draft(party, ooo_fields),
                                    str(docs_dir))

    assert result["ok"] is False
    assert result["path"] and not os.path.exists(result["path"]), "файл удалён"
    assert not docs_dir.exists(), "папка, созданная транзакцией, удалена"
    assert store.documents == [], "фантом записи не остаётся"
    assert "Созданный файл удалён" in result["error"]


def test_rollback_locked_file_reports_name_and_path(store, tmp_path, monkeypatch,
                                                    ooo_fields):
    """Сценарий 2: удаление невозможно — честное сообщение, файл в сверке."""
    from reconcile import find_orphans

    party = store.add_counterparty(
        "ooo", {k: v for k, v in ooo_fields.items()
                if k not in (F.NUMBER, F.DAY, F.MONTH)}
    )
    docs_dir = tmp_path / "ООО Ромашка"
    monkeypatch.setattr(store, "save", _failing_save(store))
    real_remove = os.remove

    def locked_remove(path, *args, **kwargs):
        if str(path).endswith(".docx"):
            raise PermissionError(32, "файл занят другим процессом")
        return real_remove(path, *args, **kwargs)

    monkeypatch.setattr(os, "remove", locked_remove)

    result = services.save_document(store, _contract_draft(party, ooo_fields),
                                    str(docs_dir))

    assert result["ok"] is False
    orphan = result.get("orphan_path")
    assert orphan and os.path.exists(orphan), "файл остался на диске"
    assert os.path.basename(orphan) in result["error"]
    assert str(orphan) in result["error"], "сообщение называет путь"
    assert "не удалось" in result["error"].lower(), "без ложного «файл удалён»"
    # Остаточный файл попадает в отчёт сверки как файл вне реестра.
    assert find_orphans(str(docs_dir), store) == [orphan]


def test_rollback_keeps_folder_that_existed_before(store, tmp_path, monkeypatch,
                                                   ooo_fields):
    """Сценарий 3: папка существовала до операции — не удаляется."""
    party = store.add_counterparty(
        "ooo", {k: v for k, v in ooo_fields.items()
                if k not in (F.NUMBER, F.DAY, F.MONTH)}
    )
    docs_dir = tmp_path / "ООО Ромашка"
    docs_dir.mkdir()
    old_file = docs_dir / "читайте меня.txt"
    old_file.write_text("папка была здесь", encoding="utf-8")
    monkeypatch.setattr(store, "save", _failing_save(store))

    result = services.save_document(store, _contract_draft(party, ooo_fields),
                                    str(docs_dir))

    assert result["ok"] is False
    assert not os.path.exists(result["path"]), "новый файл удалён"
    assert docs_dir.exists(), "папка существовала до операции"
    assert old_file.read_text(encoding="utf-8") == "папка была здесь"


def test_rollback_keeps_folder_occupied_by_other_document(store, tmp_path,
                                                          monkeypatch,
                                                          ooo_fields):
    """Сценарий 4: папка транзакции занята другим документом — не удаляется."""
    party = store.add_counterparty(
        "ooo", {k: v for k, v in ooo_fields.items()
                if k not in (F.NUMBER, F.DAY, F.MONTH)}
    )
    docs_dir = tmp_path / "ООО Ромашка"
    docs_dir.mkdir()
    other = docs_dir / "Договор поставки №100 ООО Ромашка.docx"
    other.write_bytes(b"PK\x05\x06")
    monkeypatch.setattr(store, "save", _failing_save(store))

    result = services.save_document(store, _contract_draft(party, ooo_fields),
                                    str(docs_dir))

    assert result["ok"] is False
    assert not os.path.exists(result["path"]), "новый файл удалён"
    assert docs_dir.exists() and other.exists(), "занятая папка не тронута"


def test_rollback_success_path_has_no_extra_claims(store, tmp_path, ooo_fields):
    """Сценарий 5: успешный путь — без дополнительных сообщений об откате."""
    party = store.add_counterparty(
        "ooo", {k: v for k, v in ooo_fields.items()
                if k not in (F.NUMBER, F.DAY, F.MONTH)}
    )
    result = services.save_document(store, _contract_draft(party, ooo_fields),
                                    str(tmp_path))
    assert result["ok"] is True and result["error"] is None
    assert "orphan_path" not in result
    assert "удалён" not in (result["error"] or "")


# --------------------------------------------------------------------------- #
#  is_inside_directory: путь не выходит за пределы папки (п. 2.7)
#  (перенесено из test_settings_controller вместе с удалением Tk-слоя:
#   SettingsController.is_inside_directory делегировал сюда)
# --------------------------------------------------------------------------- #
def test_is_inside_directory_positive():
    base = os.path.join("base", "docs")
    assert services.is_inside_directory(base, os.path.join(base, "a.docx"))


def test_is_inside_directory_negative():
    assert not services.is_inside_directory(
        os.path.join("base", "docs"), os.path.join("base", "other", "x.docx"))


def test_is_inside_directory_empty_path():
    assert not services.is_inside_directory("base", "")


def test_is_inside_directory_broken_base_returns_false():
    """Сбой (пустая база → ValueError commonpath) — False, не исключение."""
    assert services.is_inside_directory("", "x") is False


# --------------------------------------------------------------------------- #
#  2.33: дата договора из ленивой записи (задача 7) и подстрочник (задача 5)
# --------------------------------------------------------------------------- #
def _spec_draft(party: dict, contract: dict) -> dict:
    rec = spec_rec(party, contract)
    return {
        "kind": storage.KIND_SPEC,
        "party_id": party["id"],
        "number": rec["number"],
        "date": "15 января",
        "data": rec["data"],
        "extra": rec["extra"],
        "text": "",
    }


def test_spec_prints_contract_date_after_restart(store, ooo_fields):
    """После перезапуска приложения запись договора — «лёгкая» (LAZY-1).

    Раньше дата договора печаталась пустой: render_spec брал data из записи
    без тела, а в неё попадали только номер (из самой записи/extra). Дата
    должна дочитываться document_body и попадать в шапку «от «…» …» и в
    абзац «Настоящая спецификация составлена в двух экземплярах…».
    """
    party = store.add_counterparty(
        "ooo", {k: v for k, v in ooo_fields.items()
                if k not in (F.NUMBER, F.DAY, F.MONTH)}
    )
    contract = store.add_document(
        storage.KIND_CONTRACT, party["id"], ooo_fields[F.NUMBER],
        f"{ooo_fields[F.DAY]} {ooo_fields[F.MONTH]}",
        data=dict(ooo_fields),
        extra={"day": ooo_fields[F.DAY], "month": ooo_fields[F.MONTH],
               "is_ip": False},
        text="",
    )
    assert store.save() is True

    reloaded = storage.DataStore()  # «перезапуск»: чтение лёгких записей
    loaded = next(d for d in reloaded.documents if d["id"] == contract["id"])
    assert "data" not in loaded, "ожидание теста: запись договора лёгкая"

    doc = services.build_record_docx(_spec_draft(party, contract), reloaded)
    text = docx_to_text(doc)
    date_line = next(line for line in text.splitlines() if line.startswith("от «"))
    assert ooo_fields[F.DAY] in date_line, "дата договора не заполнилась"
    assert ooo_fields[F.MONTH] in date_line, "месяц договора не заполнился"
    preamble = next(
        line for line in text.splitlines()
        if "составлена в двух экземплярах" in line
    )
    assert f"№ {ooo_fields[F.NUMBER]} от «{ooo_fields[F.DAY]}»" \
        f" {ooo_fields[F.MONTH]}" in preamble


def test_spec_pages_footer_every_page(store, ooo_fields):
    """Подстрочник одной строкой в колонтитуле на каждом листе (задача 5).

    Проверяются: значения номера/дат из записи (не «__»), поле PAGE,
    серый цвет («полупрозрачный» вид) и единый размер шрифта.
    """
    party = store.add_counterparty(
        "ooo", {k: v for k, v in ooo_fields.items()
                if k not in (F.NUMBER, F.DAY, F.MONTH)}
    )
    contract = store.add_document(
        storage.KIND_CONTRACT, party["id"], ooo_fields[F.NUMBER],
        f"{ooo_fields[F.DAY]} {ooo_fields[F.MONTH]}",
        data=dict(ooo_fields),
        extra={"day": ooo_fields[F.DAY], "month": ooo_fields[F.MONTH],
               "is_ip": False},
        text="",
    )
    doc = services.build_record_docx(_spec_draft(party, contract), store)

    footer_paragraphs = doc.sections[0].footer.paragraphs
    assert len(footer_paragraphs) == 1, "подстрочник — одна строка"
    text = footer_paragraphs[0].text
    # номер и дата спецификации, номер и дата договора — как в шапке
    assert text.startswith(
        "Спецификация № 12 от «15» января 2026 г., "
        f"к договору поставки № {ooo_fields[F.NUMBER]} "
        f"от «{ooo_fields[F.DAY]}» {ooo_fields[F.MONTH]} 2026 г., стр. № "
    )
    assert text.endswith(".")
    xml = footer_paragraphs[0]._p.xml
    assert "PAGE" in xml and "fldChar" in xml, "номер листа — поле PAGE"

    runs = footer_paragraphs[0].runs
    colors = {
        str(run.font.color.rgb) for run in runs
        if run.font.color is not None and run.font.color.rgb is not None
    }
    assert colors == {"A6A6A6"}, "полупрозрачный вид — серый цвет шрифта"
    sizes = {run.font.size.pt for run in runs if run.font.size is not None}
    assert sizes == {float(SPEC_FOOTER_SIZE_PT)}
    # основной текст печатной формы не затронут (golden-эталоны читают
    # только тело документа — сравнение остаётся зелёным)
    assert "{{" not in docx_to_text(doc)
