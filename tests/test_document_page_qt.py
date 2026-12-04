r"""Тесты M6-a — страницы «Договор» и «Доп. соглашение» на Qt.

Qt-эквиваленты test_document_page_controller / test_document_save_controller
(Tk-контракты сохраняются дословно):

* сборка страниц заменяет плейсхолдеры; предпросмотр — печатная форма из
  шаблона без записи на диск, только при видимой странице (P-07);
* единый текущий контрагент (п. 4.2): выбор на одной странице переносится
  на остальные; поиск по ИНН (U3) с честным алертом;
* «Действует до» — дефолт 31 декабря текущего года (2.18.0), суммы и
  сроки прописью, формат лимита с разрядами;
* сохранение договора/доп. соглашения: транзакция «файл + запись» (п. 9.2),
  честное «сохранён» с тостом и открытием файла (сценарий Г #4), валидация
  с подсветкой, подтверждение повтора номера (п. 4.1);
* LAZY-1: тело ленивого договора дочитывается store.document_body —
  предпросмотр и сохранение доп. соглашения получают полный текст;
* защита несохранённых данных (п. 4.4): подпись не включает выбор
  контрагента, сбой чтения — «грязная», уход/закрытие — подтверждение.

Запускаются на offscreen-платформе (fixture ``qapp`` pytest-qt, APPDATA
изолируется ``appdata``; модальные диалоги подменяются на уровне
qt_dialogs). Tk-часть набора этот файл не трогает.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime

if sys.platform != "win32" and not os.environ.get("DISPLAY"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

import document_page_qt
import main_qt
import qt_dialogs
import services
import shell_open
import storage
from document_builder import F, docx_to_text
from PySide6.QtWidgets import QLabel, QPushButton

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# --------------------------------------------------------------------------- #
#  Фикстуры
# --------------------------------------------------------------------------- #
@pytest.fixture()
def stub_dialogs(monkeypatch):
    """Подменяет модальные диалоги: подтверждения True, алерты собираются."""
    captured = {"confirms": [], "alerts": [], "choices": []}

    def fake_confirm(*args, **kwargs):
        captured["confirms"].append(args)
        return True

    def fake_choice(*args, **kwargs):
        captured["choices"].append(args)
        return None

    captured["confirm"] = fake_confirm
    captured["choice"] = fake_choice
    monkeypatch.setattr(qt_dialogs, "confirm", fake_confirm)
    monkeypatch.setattr(qt_dialogs, "alert",
                        lambda *a, **k: captured["alerts"].append(a))
    monkeypatch.setattr(qt_dialogs, "choice", fake_choice)
    return captured


@pytest.fixture()
def controller(qapp, appdata, stub_dialogs, monkeypatch):
    """Каркас с живыми страницами документов; открытие файлов глушится."""
    monkeypatch.setattr(shell_open, "open_file_system", lambda path: True)
    monkeypatch.setattr(shell_open, "show_in_file_manager", lambda path: True)
    ctrl = main_qt.AppController(qapp)
    ctrl.window.show()
    qapp.processEvents()
    yield ctrl
    ctrl.startup_flow.stop()
    ctrl.stop_poll_timer("startup_tick")
    ctrl._stop_timers()
    for flow in (ctrl.spec_flow, ctrl.contract_flow, ctrl.additional_flow):
        if getattr(flow, "preview_timer", None) is not None:
            flow.preview_timer.stop()
    ctrl.window.close()
    ctrl.window.deleteLater()


@pytest.fixture()
def seeded_party(controller):
    """Контрагент ООО из golden-образца + договор-основание."""
    from render_helpers import OOO_FIELDS

    store = controller.store
    fields = {k: v for k, v in OOO_FIELDS.items()
              if k not in (F.NUMBER, F.DAY, F.MONTH)}
    party = store.add_counterparty("ooo", fields)
    contract = store.add_document(
        storage.KIND_CONTRACT, party["id"], OOO_FIELDS[F.NUMBER],
        f"{OOO_FIELDS[F.DAY]} {OOO_FIELDS[F.MONTH]}",
        data=dict(OOO_FIELDS),
        extra={"day": OOO_FIELDS[F.DAY], "month": OOO_FIELDS[F.MONTH],
               "is_ip": False},
        text="",
    )
    for flow in (controller.spec_flow, controller.contract_flow,
                 controller.additional_flow):
        flow.refresh_parties()
    return {"party": party, "contract": contract}


def redirect_docs_dir(flow, tmp_path):
    """Перенаправляет папку документов потока в tmp (как в тестах M3)."""
    flow.party_documents_dir = lambda rec=None: str(tmp_path)


def render_once(controller, qapp):
    """Синхронно прогоняет отложенный предпросмотр (таймер 120 мс)."""
    for flow in (controller.spec_flow, controller.contract_flow,
                 controller.additional_flow):
        timer = getattr(flow, "preview_timer", None)
        if timer is not None and timer.isActive():
            timer.stop()
        render = getattr(flow, "render_preview", None)
        if render is not None:
            render()
        else:
            flow.render_spec_preview()
    qapp.processEvents()


# --------------------------------------------------------------------------- #
#  Сборка страниц и предпросмотр (п. 5.6, P-07)
# --------------------------------------------------------------------------- #
def test_document_pages_replace_placeholders(controller):
    assert controller.pages["contract"] is controller.contract_flow.page
    assert controller.pages["additional"] is controller.additional_flow.page
    assert controller.stack.indexOf(controller.contract_flow.page) >= 0
    for key in ("contract", "additional"):
        texts = [l.text() for l in controller.pages[key].findChildren(QLabel)]
        assert not any("в разработке" in t for t in texts), key


def test_contract_preview_renders_from_template(controller, seeded_party, qapp):
    """Предпросмотр договора — печатная форма из шаблона (сценарий Г #4)."""
    flow = controller.contract_flow
    flow.number_entry.setText("516")
    flow.date_field.set_parts(day=10)
    controller.select_page("contract")
    render_once(controller, qapp)
    text = flow.preview_text.toPlainText()
    assert len(text) > 500, "предпросмотр — полный текст печатной формы"
    assert "516" in text
    assert flow.preview_text.isReadOnly(), "предпросмотр только для чтения (п. 4.3)"


def test_contract_preview_placeholder_without_party(controller):
    controller.select_page("contract")
    controller.contract_flow.render_preview()
    assert "Выберите контрагента" in controller.contract_flow.preview_text.toPlainText()


def test_preview_only_on_visible_page_p07(controller, seeded_party, qapp):
    """P-07: операции из других страниц не рендерят скрытый предпросмотр."""
    flow = controller.contract_flow
    controller.select_page("spec")
    flow.number_entry.setText("777")
    render_once(controller, qapp)
    assert flow.preview_text.toPlainText() == "", \
        "скрытая страница не рендерится (текст не собран)"
    controller.select_page("contract")
    flow.on_page_open()
    assert "777" in flow.preview_text.toPlainText(), \
        "переключение на страницу пересобирает предпросмотр"


def test_additional_preview_needs_contract(controller, seeded_party, qapp):
    """Без договора-основания предпросмотр просит выбрать, не падает."""
    store = controller.store
    for doc in list(store.documents):
        if doc.get("kind") == storage.KIND_CONTRACT:
            store.purge_document(doc["id"])
    controller.additional_flow.refresh_parties()
    controller.select_page("additional")
    controller.additional_flow.render_preview()
    assert "договор-основание" in controller.additional_flow.preview_text.toPlainText()


def test_additional_preview_renders_contract_text(controller, seeded_party, qapp):
    controller.select_page("additional")
    controller.additional_flow.limit_entry.setText("10 000")
    controller.additional_flow.term_entry.setText("10")
    render_once(controller, qapp)
    text = controller.additional_flow.preview_text.toPlainText()
    assert len(text) > 500
    assert "дополнительное соглашение" in text.lower() or "Доп" in text


# --------------------------------------------------------------------------- #
#  Единый текущий контрагент (п. 4.2) и поиск по ИНН (U3)
# --------------------------------------------------------------------------- #
def test_party_selection_propagates_to_all_doc_pages(controller, seeded_party):
    """Выбор на странице договора переносится на остальные (п. 4.2)."""
    flow = controller.contract_flow
    flow.party_combo.setCurrentIndex(0)  # первый (единственный) контрагент
    display = flow.party_display(seeded_party["party"], flow.party_duplicates())
    assert controller.spec_flow.party_combo.currentText() == display
    assert controller.additional_flow.party_combo.currentText() == display
    assert controller.current_party_id == seeded_party["party"]["id"]


def test_party_selection_from_additional_propagates_back(controller, seeded_party):
    """Симметрия: выбор на доп. соглашении виден на договоре и спецификации."""
    flow = controller.additional_flow
    flow.party_combo.setCurrentIndex(0)
    display = flow.party_display(seeded_party["party"], flow.party_duplicates())
    assert controller.contract_flow.party_combo.currentText() == display
    assert controller.spec_flow.party_combo.currentText() == display


def test_contract_search_by_inn_propagates(controller, seeded_party):
    """Поиск по ИНН со страницы договора подставляет во все страницы (U3)."""
    from render_helpers import OOO_FIELDS

    flow = controller.contract_flow
    flow.party_combo.setCurrentText("— выберите контрагента —")
    flow.search_entry.setText(OOO_FIELDS[F.INN])
    flow.find_party_by_inn(flow.search_entry)
    display = flow.party_display(seeded_party["party"], flow.party_duplicates())
    assert flow.party_combo.currentText() == display
    assert controller.additional_flow.party_combo.currentText() == display
    assert flow.search_entry.text() == "", "поле поиска очищается (Tk-контракт)"


def test_search_unknown_inn_alerts(controller, seeded_party, stub_dialogs):
    flow = controller.contract_flow
    flow.search_entry.setText("0000000000")
    flow.find_party_by_inn(flow.search_entry)
    assert any(
        "Контрагент не найден" == str(alert[1]) for alert in stub_dialogs["alerts"]
    )


def test_stale_party_cleared_from_combos(controller, seeded_party):
    """Удалённый контрагент честно исчезает со всех страниц (п. 4.2)."""
    display = controller.contract_flow.party_display(
        seeded_party["party"], controller.contract_flow.party_duplicates())
    controller.set_current_party(seeded_party["party"])
    assert controller.contract_flow.party_combo.currentText() == display
    controller.store.trash_counterparty(seeded_party["party"]["id"])
    for flow in (controller.contract_flow, controller.additional_flow):
        flow.refresh_parties()
    assert controller.contract_flow.selected_party() is None
    assert controller.additional_flow.selected_party() is None


# --------------------------------------------------------------------------- #
#  Доп. соглашение: «Действует до», прописью, формат лимита (2.18.0)
# --------------------------------------------------------------------------- #
def test_additional_valid_until_default_is_dec31_current_year(controller):
    """«Действует до» по умолчанию — 31 декабря текущего года (п. 5 шаблона)."""
    today = datetime.now()
    assert controller.additional_flow.valid_entry.text() == (
        f"31.12.{today.year}"
    )


def test_limit_grouping_and_cursor(controller):
    """Лимит форматируется с разрядами; курсор не съедает ввод."""
    flow = controller.additional_flow
    flow.limit_entry.setText("1000000")
    assert flow.limit_entry.text() == "1 000 000"
    assert flow.limit_entry.cursorPosition() == 9  # курсор после 7-й цифры
    # Вставка в середину: разряды пересчитываются, курсор сохраняется.
    flow.limit_entry.setCursorPosition(2)  # перед «000»
    flow.limit_entry.insert("5")
    assert flow.limit_entry.text() == "15 000 000"
    assert flow.limit_entry.cursorPosition() == 3, "курсор не съедает ввод"
    flow.limit_entry.clear()
    flow.limit_entry.setText("abc")  # валидатор отсекает буквы
    assert flow.limit_entry.text() == ""


def test_limit_and_term_words_labels(controller):
    flow = controller.additional_flow
    flow.limit_entry.setText("15000")
    flow.term_entry.setText("45")
    assert "пятнадцать тысяч рублей" in flow.limit_words_label.text()
    assert "сорок пять" in flow.words_label.text()
    flow.term_entry.clear()
    assert flow.words_label.text() == "Срок прописью: —"


def test_contract_auto_substitution_in_additional(controller, seeded_party):
    """Договор-основание подставляется автоматически при выборе (п. 5.1)."""
    flow = controller.additional_flow
    flow.party_combo.setCurrentIndex(0)
    assert flow.contract_combo.currentText() == flow.contract_display(
        seeded_party["contract"]
    )
    assert "подставлен автоматически" in flow.contract_info.text()


# --------------------------------------------------------------------------- #
#  Сохранение договора (п. 4.1, 9.2; сценарий Г #4)
# --------------------------------------------------------------------------- #
def test_save_contract_without_party_blocks(controller, stub_dialogs):
    controller.select_page("contract")
    controller.contract_flow.save_contract()
    assert controller.store.documents == []
    assert any("Контрагент не выбран" == str(a[1])
               for a in stub_dialogs["alerts"])


def test_save_contract_validation_highlights_number(controller, seeded_party,
                                                    stub_dialogs):
    controller.select_page("contract")
    flow = controller.contract_flow
    flow.date_field.set_parts(day=10)
    before = len([d for d in controller.store.documents
                  if d.get("kind") == storage.KIND_CONTRACT])
    flow.save_contract()
    assert flow._number_error.text() != "", "поле номера подсвечено"
    after = len([d for d in controller.store.documents
                 if d.get("kind") == storage.KIND_CONTRACT])
    assert after == before, "запись не добавлена"
    assert any("Ошибки в данных" == str(a[1])
               for a in stub_dialogs["alerts"])


def test_save_contract_writes_file_and_record(controller, seeded_party,
                                              monkeypatch, tmp_path):
    """Сохранение договора: файл в папке контрагента + запись в реестре.

    2.32.0 (задача 4): «Сохранить» НЕ открывает Word — только честный
    тост с путём; путь файла остаётся в записи (extra.source_file) —
    из реестра документ открывается двойным кликом. Год (задача 2)
    входит в дату записи и extra.
    """
    flow = controller.contract_flow
    flow.number_entry.setText("517")
    flow.date_field.set_parts(day=10)
    flow.date_field.set_parts(year=2027)
    redirect_docs_dir(flow, tmp_path)
    opened: list[str] = []
    monkeypatch.setattr(flow.app, "open_file", lambda p: opened.append(p) or True)
    flow.save_contract()

    contracts = [d for d in controller.store.documents
                 if d.get("kind") == storage.KIND_CONTRACT
                 and d["number"] == "517"]
    assert len(contracts) == 1
    assert contracts[0]["extra"]["is_ip"] is False
    assert contracts[0]["extra"]["year"] == "2027", "год сохранён в extra"
    assert contracts[0]["date"] == "10 декабря 2027", \
        "дата записи с годом (месяц по умолчанию — текущий)"
    assert contracts[0]["data"][F.YEAR] == "2027", "год в data для печатной формы"
    files = list(tmp_path.rglob("*.docx"))
    assert len(files) == 1, "файл записан в папку документов"
    assert opened == [], "«Сохранить» не открывает Word (2.32.0, задача 4)"
    assert contracts[0]["extra"]["source_file"] == str(files[0]), \
        "путь файла в записи — двойной клик открывает без диалога"
    toast_text = controller.toast_label.text()
    assert "сохранён" in toast_text and "517" in toast_text
    assert "открыт" not in toast_text, "тост без «и открыт»"
    assert controller._toast_path == str(files[0])
    # Базовая подпись сброшена — форма «чистая» после сохранения.
    assert not flow.is_form_dirty()


def test_save_contract_and_open_opens_word(controller, seeded_party,
                                           monkeypatch, tmp_path):
    """Кнопка «Сохранить и открыть»: файл записан и открыт в Word (2.32.0)."""
    flow = controller.contract_flow
    flow.number_entry.setText("518")
    flow.date_field.set_parts(day=11)
    redirect_docs_dir(flow, tmp_path)
    opened: list[str] = []
    monkeypatch.setattr(flow.app, "open_file", lambda p: opened.append(p) or True)
    flow.save_contract(open_after=True)

    files = list(tmp_path.rglob("*.docx"))
    assert len(files) == 1
    assert opened == [str(files[0])], "«Сохранить и открыть» открывает Word"
    toast_text = controller.toast_label.text()
    assert "сохранён и открыт" in toast_text


def test_footer_save_and_open_button_dispatches_open_after(controller,
                                                           seeded_party,
                                                           monkeypatch,
                                                           tmp_path):
    """Футер: «Сохранить и открыть» зовёт save(open_after=True) (2.32.0)."""
    flow = controller.contract_flow
    flow.number_entry.setText("519")
    flow.date_field.set_parts(day=12)
    redirect_docs_dir(flow, tmp_path)
    monkeypatch.setattr(flow.app, "open_file", lambda p: True)
    controller.select_page("contract")
    assert not controller.save_and_open_button.isHidden(), \
        "на странице договора кнопка «Сохранить и открыть» видна"
    controller.save_and_open_button.click()
    files = list(tmp_path.rglob("*.docx"))
    assert len(files) == 1, "кнопка сохранила договор"
    assert "сохранён и открыт" in controller.toast_label.text()


def test_save_contract_duplicate_number_requires_confirmation(
    controller, seeded_party, monkeypatch, tmp_path,
):
    """Повтор номера у того же контрагента — подтверждение (п. 4.1)."""
    flow = controller.contract_flow
    flow.number_entry.setText("520")
    flow.date_field.set_parts(day=10)
    redirect_docs_dir(flow, tmp_path)
    flow.save_contract()
    count520 = lambda: len([d for d in controller.store.documents
                            if d.get("kind") == storage.KIND_CONTRACT
                            and d["number"] == "520"])
    assert count520() == 1

    titles: list[str] = []

    def scripted_confirm(*args, **kwargs):
        titles.append(str(args[1]))
        return False

    monkeypatch.setattr(qt_dialogs, "confirm", scripted_confirm)
    flow.save_contract()
    assert len(titles) == 1 and titles[0] == "Повтор номера"
    assert count520() == 1, "отказ — сохранения нет"

    monkeypatch.setattr(qt_dialogs, "confirm", lambda *a, **k: True)
    flow.save_contract()
    assert count520() == 2


def test_save_contract_def4_rollback_honest_message(controller, seeded_party,
                                                    monkeypatch, tmp_path,
                                                    stub_dialogs):
    """Сбой записи реестра: файл удалён, запись не добавлена (DEF-4)."""
    flow = controller.contract_flow
    flow.number_entry.setText("521")
    flow.date_field.set_parts(day=10)
    redirect_docs_dir(flow, tmp_path)

    def failing_save():
        controller.store.last_error = "Не удалось записать реестр: отказ ОС"
        return False

    monkeypatch.setattr(controller.store, "save", failing_save)
    flow.save_contract()
    assert not [d for d in controller.store.documents
                if d.get("kind") == storage.KIND_CONTRACT
                and d["number"] == "521"]
    assert list(tmp_path.rglob("*.docx")) == [], "файл удалён при откате"
    alerts = [a for a in stub_dialogs["alerts"]
              if "Не удалось сохранить документ" == str(a[1])]
    assert alerts, "сообщение о сбое показано"
    assert "Созданный файл удалён" in str(alerts[-1][2])


# --------------------------------------------------------------------------- #
#  Сохранение доп. соглашения (п. 4.1, 9.2; сценарий Г #5)
# --------------------------------------------------------------------------- #
def _fill_additional(controller, number="1", limit="10 000", term="10",
                     valid=None):
    flow = controller.additional_flow
    flow.party_combo.setCurrentIndex(0)
    flow.number_entry.setText(number)
    flow.limit_entry.setText(limit)
    flow.term_entry.setText(term)
    if valid is not None:
        flow.valid_entry.setText(valid)
    return flow


def test_save_additional_without_contract_blocks(controller, seeded_party,
                                                 stub_dialogs):
    store = controller.store
    for doc in list(store.documents):
        if doc.get("kind") == storage.KIND_CONTRACT:
            store.purge_document(doc["id"])
    controller.additional_flow.refresh_parties()
    controller.select_page("additional")
    flow = _fill_additional(controller)
    flow.save_additional()
    assert any("Договор не выбран" == str(a[1])
               for a in stub_dialogs["alerts"])
    assert not [d for d in controller.store.documents
                if d.get("kind") == storage.KIND_ADDITIONAL]


def test_save_additional_validation_highlights_fields(controller, seeded_party,
                                                      stub_dialogs):
    controller.select_page("additional")
    flow = _fill_additional(controller, limit="", term="abc", valid="13.13.2026")
    flow.save_additional()
    assert flow._limit_error.text() == "Заполните поле"
    assert flow._term_error.text() == "Должно быть целое число дней"
    assert flow._valid_error.text() == "Введите дату в формате ДД.ММ.ГГГГ"
    assert any("Не хватает данных" == str(a[1])
               for a in stub_dialogs["alerts"])
    assert not [d for d in controller.store.documents
                if d.get("kind") == storage.KIND_ADDITIONAL]


def test_save_additional_writes_record_with_valid_until(
    controller, seeded_party, monkeypatch, tmp_path,
):
    """Сохранение доп. соглашения: «Действует до» в extra (вид + ISO, 2.18.0)."""
    flow = _fill_additional(controller, valid="31.03.2027")
    redirect_docs_dir(flow, tmp_path)
    flow.save_additional()
    addls = [d for d in controller.store.documents
             if d.get("kind") == storage.KIND_ADDITIONAL]
    assert len(addls) == 1
    extra = addls[0]["extra"]
    assert extra["valid_until"] == "31.03.2027"
    assert extra["valid_until_iso"] == "2027-03-31"
    assert extra["limit"] == "10 000"
    assert extra["term"] == "10"
    assert extra["contract_id"] == seeded_party["contract"]["id"]
    assert list(tmp_path.rglob("*.docx")), "файл записан"


def test_save_additional_empty_number_becomes_bn(controller, seeded_party,
                                                 tmp_path):
    """Пустой номер сохраняется как «б/н» (Tk-контракт)."""
    flow = _fill_additional(controller, number="")
    redirect_docs_dir(flow, tmp_path)
    flow.save_additional()
    addls = [d for d in controller.store.documents
             if d.get("kind") == storage.KIND_ADDITIONAL]
    assert addls[0]["number"] == "б/н"


# --------------------------------------------------------------------------- #
#  LAZY-1: ленивое тело договора дочитывается полностью
# --------------------------------------------------------------------------- #
def test_additional_uses_lazy_contract_body(controller, seeded_party, qapp,
                                            monkeypatch, tmp_path):
    """LAZY-1: предпросмотр и сохранение дочитывают тело ленивой записи.

    Запись договора без поля ``data`` (ленивая загрузка) — предпросмотр и
    черновик сохранения берут полное тело через store.document_body.
    """
    store = controller.store
    contract = seeded_party["contract"]
    # Эмулируем ленивую запись: тело лежит только в lazy-таблице.
    body = dict(contract.get("data") or {})
    lazy_rec = {
        "id": contract["id"], "kind": contract["kind"],
        "party_id": contract["party_id"], "number": contract["number"],
        "date": contract["date"], "extra": contract["extra"],
        "text": contract["text"],
    }
    store.document_body(contract["id"])  # прогрев кэша хранилища
    monkeypatch.setattr(store, "documents_for", lambda pid: [lazy_rec])

    flow = controller.additional_flow
    flow.refresh_parties()
    controller.select_page("additional")
    flow.limit_entry.setText("10 000")
    flow.term_entry.setText("10")
    render_once(controller, qapp)
    text = flow.preview_text.toPlainText()
    assert len(text) > 500, "ленивое тело дочитано — предпросмотр полный"

    # Черновик сохранения содержит те же поля договора.
    with_body = {**lazy_rec, **store.document_body(contract["id"])}
    assert with_body.get("data"), "document_body возвращает тело ленивой записи"


# --------------------------------------------------------------------------- #
#  Несохранённые данные (п. 4.4) — обе новые страницы
# --------------------------------------------------------------------------- #
def test_contract_form_signature_excludes_party(controller, seeded_party):
    """Выбор контрагента не входит в подпись (переносится, п. 4.4)."""
    flow = controller.contract_flow
    base = flow.form_signature()
    controller.set_current_party(seeded_party["party"])
    assert flow.form_signature() == base
    flow.number_entry.setText("9")
    assert flow.form_signature() != base


def test_contract_dirty_and_leave_confirmation(controller, seeded_party,
                                               stub_dialogs):
    """Уход с «грязного» договора — подтверждение (п. 4.4, U7)."""
    controller.select_page("contract")
    flow = controller.contract_flow
    assert not flow.is_form_dirty()
    flow.number_entry.setText("777")
    assert flow.is_form_dirty()
    assert controller.is_current_page_dirty()
    controller.confirm_leave_page()
    assert stub_dialogs["confirms"], "диалог подтверждения показан"
    message = str(stub_dialogs["confirms"][-1][2])
    assert "Договор поставки" in message, "подпись страницы в диалоге"


def test_additional_dirty_and_close_window_label(controller, seeded_party,
                                                 stub_dialogs):
    """Закрытие окна с «грязным» доп. соглашением — подпись страницы."""
    controller.select_page("additional")
    flow = controller.additional_flow
    flow.term_entry.setText("21")
    assert controller.is_current_page_dirty()
    controller._confirm_close_dirty()
    message = str(stub_dialogs["confirms"][-1][2])
    assert "Доп. соглашение" in message


class _BrokenEntry:
    """Поле, у которого сломано чтение (эмуляция разрушенного виджета)."""

    def text(self):
        raise RuntimeError("widget destroyed")


def test_contract_dirty_read_failure_counts_dirty(controller, seeded_party):
    """Сбой чтения подписи — страница «грязная» (аудит 2.0.1).

    Подменённое поле восстанавливается в finally: отложенный таймер
    предпросмотра, который pytest-qt выталкивает между тестами, не должен
    увидеть разрушенный виджет — это артефакт теста, не производственный
    путь (в приложении таймер умирает вместе со страницей).
    """
    controller.select_page("contract")
    flow = controller.contract_flow
    original = flow.number_entry
    flow.number_entry = _BrokenEntry()
    try:
        assert flow.is_form_dirty() is True
        assert controller.is_current_page_dirty() is True
    finally:
        flow.number_entry = original


def test_ctrl_s_saves_contract_page(controller, seeded_party, monkeypatch,
                                    tmp_path):
    """Ctrl+S на странице договора сохраняет договор (п. 4.4)."""
    controller.select_page("contract")
    flow = controller.contract_flow
    flow.number_entry.setText("522")
    flow.date_field.set_parts(day=10)
    redirect_docs_dir(flow, tmp_path)
    controller.save_current_page()
    assert [d for d in controller.store.documents
            if d.get("kind") == storage.KIND_CONTRACT
            and d["number"] == "522"]


# --------------------------------------------------------------------------- #
#  Реестр обновляется после сохранения (M5-хвост операций)
# --------------------------------------------------------------------------- #
def test_save_contract_refreshes_registry(controller, seeded_party, tmp_path):
    controller.select_page("contract")
    flow = controller.contract_flow
    flow.number_entry.setText("523")
    flow.date_field.set_parts(day=10)
    redirect_docs_dir(flow, tmp_path)
    controller.registry_flow._registry_rendered = False
    flow.save_contract()
    # Реестр получил новое состояние (ленивый рендер сброшен обновлением).
    rows = controller.registry_flow._registry_rows
    assert str(seeded_party["party"]["id"]) in rows or rows
    assert controller.status_label.text().startswith("Контрагентов:")


# --------------------------------------------------------------------------- #
#  2.33: панель «Документ для» без кнопки «Выбрать в реестре» (задача 2),
#  предпросмотр в разметке шаблона Word (задача 4)
# --------------------------------------------------------------------------- #
def test_document_pages_have_no_registry_button(controller):
    """Кнопка «Выбрать в реестре» убрана: контрагент переносится автоматически."""
    for flow in (controller.contract_flow, controller.additional_flow):
        texts = [
            b.text() for b in flow.page.findChildren(QPushButton)
        ]
        assert "Выбрать в реестре" not in texts, flow.page_key


def test_contract_preview_is_html_layout(controller, seeded_party, qapp):
    """Предпросмотр — HTML-разметка шаблона: шапка по центру, как в Word."""
    flow = controller.contract_flow
    flow.number_entry.setText("516")
    flow.date_field.set_parts(day=10)
    controller.select_page("contract")
    render_once(controller, qapp)
    html = flow.preview_text.toHtml().lower()
    assert "<table" in html, "реквизиты сторон — таблицей, как в шаблоне"
    # заголовок договора по центру (в шаблоне выравнивание CENTER)
    assert "align=\"center\"" in html
    text = flow.preview_text.toPlainText()
    assert "516" in text and "ДОГОВОР ПОСТАВКИ" in text


# --------------------------------------------------------------------------- #
#  Пустое состояние «Сначала добавьте контрагента» (редизайн UI)
# --------------------------------------------------------------------------- #
def _empty_state_flow(flow):
    """Виджет пустого состояния страницы документов (вторая страница стека)."""
    return flow.body_stack.widget(1)


def test_empty_state_shown_without_parties(controller):
    """Без контрагентов страницы документов показывают пустое состояние."""
    for flow in (controller.contract_flow, controller.additional_flow,
                 controller.spec_flow):
        controller.select_page(flow.page_key)
        assert flow.body_stack.currentIndex() == 1, flow.page_key
        title = _empty_state_flow(flow).findChild(QLabel)
        assert "Сначала добавьте контрагента" in title.text(), flow.page_key


def test_empty_state_hides_when_party_exists(controller, seeded_party):
    """С контрагентом в реестре страницы показывают форму, не пустое состояние."""
    for flow in (controller.contract_flow, controller.additional_flow,
                 controller.spec_flow):
        assert flow.body_stack.currentIndex() == 0, flow.page_key


def test_empty_state_add_returns_after_save(controller):
    """Кнопка «Добавить контрагента»: возврат на исходную страницу с выбором.

    Успешное сохранение карточки возвращает пользователя на страницу,
    с которой началось добавление, и делает контрагента текущим через
    set_current_party (fan-out п. 4.2 — комбодокументов обновлены).
    """
    from counterparty_page_qt import PAGE_TITLE
    from document_builder import F

    flow = controller.contract_flow
    controller.select_page("contract")
    assert flow.body_stack.currentIndex() == 1
    button = next(
        b for b in _empty_state_flow(flow).findChildren(QPushButton)
        if b.text() == "Добавить контрагента"
    )
    button.click()
    assert controller.current_page == "counterparty"
    assert controller.counterparty_flow.back_button.isVisible()

    card = {
        F.INN: "2540123459", F.KPP: "254001001", F.OGRN: "1035001234564",
        F.FULL_NAME: "Общество с ограниченной ответственностью «Ромашка»",
        F.SHORT_NAME: "ООО «Ромашка»", F.DIRECTOR: "Петров Пётр Петрович",
        F.BASIS: "Устав",
        F.LEGAL_ADDRESS: "690000, г. Владивосток, ул. Светланская, д. 1",
        F.FACT_ADDRESS: "690000, г. Владивосток, ул. Светланская, д. 1",
    }
    for key, value in card.items():
        controller.counterparty_flow.entries["ooo"].get(key).set_text(value)
    controller.counterparty_flow.save_card()

    parties = controller.store.active_counterparties()
    assert len(parties) == 1, "карточка сохранена"
    # Возврат на исходную страницу договора, выбор перенесён fan-out'ом.
    assert controller.current_page == "contract"
    assert controller.current_party_id == parties[0]["id"]
    assert controller.contract_flow.party_combo.currentText().startswith(
        "ООО «Ромашка»")
    # Пустое состояние больше не показывается, «← Назад» спрятана.
    assert flow.body_stack.currentIndex() == 0
    assert not controller.counterparty_flow.back_button.isVisible()


def test_empty_state_cancel_returns_without_changes(controller, monkeypatch):
    """«← Назад»: возврат без изменений; guard несохранённых работает (п. 4.4)."""
    flow = controller.spec_flow
    controller.select_page("spec")
    assert flow.body_stack.currentIndex() == 1
    controller.begin_party_add("spec")
    assert controller.current_page == "counterparty"

    conf_title: list[str] = []

    def scripted_confirm(*args, **kwargs):
        conf_title.append(str(args[1]))
        return False

    monkeypatch.setattr(qt_dialogs, "confirm", scripted_confirm)
    # Грязная карточка: отказ в подтверждении — остаёмся на карточке.
    controller.counterparty_flow.entries["ooo"][F.SHORT_NAME].set_text("ООО Отказ")
    controller.counterparty_flow.back_button.click()
    assert controller.current_page == "counterparty", "отказ — остались"
    assert "Несохранённые изменения" in conf_title, "guard подтверждения сработал"

    # Подтверждение («Перейти») — возврат без изменений: запись не создана.
    monkeypatch.setattr(qt_dialogs, "confirm", lambda *a, **k: True)
    controller.counterparty_flow.back_button.click()
    assert controller.current_page == "spec"
    assert controller.store.active_counterparties() == []
    assert flow.body_stack.currentIndex() == 1, "пустое состояние сохранено"
    assert controller.current_party_id is None
    assert not controller.counterparty_flow.back_button.isVisible()


def test_manual_navigation_clears_return_hint(controller):
    """Обычная навигация со страницы карточки отменяет автопоток возврата."""
    controller.begin_party_add("contract")
    assert controller.current_page == "counterparty"
    controller.select_page("settings")
    assert not controller.counterparty_flow.back_button.isVisible()
    # Сохранение после ручной навигации — прежний маршрут (без возврата).
    assert controller._party_add_return_page is None
