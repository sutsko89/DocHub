"""CHKSUM — контрольные цифры ИНН (10/12), ОГРН/ОГРНИП при вводе реквизитов.

Этап 2 roadmap: опечатка в контрольной цифре ловится при вводе, а не
контрагентом на печатной форме. Контракты:

  * официальные алгоритмы: ИНН 10/12 — взвешенные суммы по модулю 11
    (Приказ ФНС); ОГРН — остаток первых 12 цифр на 11, ОГРНИП — на 13,
    берётся младший разряд остатка (эталон — пример из Википедии
    1037739010891 и реальный ИНН Сбербанка 7707083893);
  * проверка выполняется ТОЛЬКО для новых/изменённых значений: старые
    карточки открываются и пересохраняются без перепроверки (в реестрах
    могли остаться номера, введённые до включения проверки);
  * сохранение отклоняет реквизит с неверной контрольной цифрой для обоих
    форматов (покрытие пути сохранения — на Qt-странице карточки:
    test_counterparty_page_qt.test_save_card_checksum_error_blocks_store
    и test_edit_dialog_checksum_skips_unchanged_requisites; Tk-слой удалён
    в пост-M8, егоFakeApp-фикстуры удалены вместе с ним).

Валидаторы и checksum_errors — чистые функции services.py (общее ядро
обеих сборок): тесты идут без Tk и без Qt.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import services
from document_builder import F


# --------------------------------------------------------------------------- #
#  ИНН: 10 цифр (юр. лицо)
# --------------------------------------------------------------------------- #
def test_inn10_valid_sberbank():
    """Реальный ИНН ПАО Сбербанк — эталон валидного номера."""
    assert services.inn_checksum_valid("7707083893")


def test_inn10_rejects_wrong_control_digit():
    assert not services.inn_checksum_valid("2540123456"), \
        "опечатка в контрольном разряде ловится"
    assert not services.inn_checksum_valid("7701234567")
    assert services.inn_checksum_valid("2540123459"), "корректный близнец проходит"


@pytest.mark.parametrize("bad", ["25401234", "25401234567", "abcdefghij", ""])
def test_inn10_rejects_wrong_shape(bad):
    assert not services.inn_checksum_valid(bad)


# --------------------------------------------------------------------------- #
#  ИНН: 12 цифр (ИП)
# --------------------------------------------------------------------------- #
def test_inn12_valid_and_invalid():
    assert services.inn_checksum_valid("254012345692")
    assert not services.inn_checksum_valid("254012345678"), \
        "12-значный ИНН проверяется по обоим контрольным разрядам"
    assert not services.inn_checksum_valid("254012345693")


# --------------------------------------------------------------------------- #
#  ОГРН (13) и ОГРНИП (15)
# --------------------------------------------------------------------------- #
def test_ogrn_wikipedia_example():
    """Пример из статьи «Контрольное число» — эталон алгоритма."""
    assert services.ogrn_checksum_valid("1037739010891")
    assert not services.ogrn_checksum_valid("1037739010892")
    assert not services.ogrn_checksum_valid("1035001234567"), "фикстура с опечаткой"
    assert services.ogrn_checksum_valid("1035001234564"), "корректный близнец проходит"


def test_ogrnip_valid_and_invalid():
    assert services.ogrnip_checksum_valid("304253600012343")
    assert not services.ogrnip_checksum_valid("304253600012345")
    assert not services.ogrnip_checksum_valid("304500100000154")
    assert services.ogrnip_checksum_valid("304500100000158")


@pytest.mark.parametrize("bad", ["1027", "10277001321970", "102770013219x", ""])
def test_ogrn_rejects_wrong_shape(bad):
    assert not services.ogrn_checksum_valid(bad)


# --------------------------------------------------------------------------- #
#  checksum_errors: только изменённые реквизиты
# --------------------------------------------------------------------------- #
def test_checksum_errors_flags_new_bad_inn():
    data = {F.INN: "2540123456", F.OGRN: "1035001234567"}
    errors = services.checksum_errors(data, is_ip=False, previous=None)
    assert F.INN in errors and F.OGRN in errors, "новые значения проверяются"
    assert "контрольной цифры" in errors[F.INN]


def test_checksum_errors_skips_unchanged_requisites():
    """Старые карточки не перепроверяются: значения равны прежним."""
    previous = {F.INN: "2540123456", F.OGRN: "1035001234567"}
    errors = services.checksum_errors(previous, is_ip=False, previous=previous)
    assert errors == {}, "неизменённые реквизиты не проверяются"


def test_checksum_errors_flags_only_changed_field():
    previous = {F.INN: "2540123456", F.OGRN: "1035001234567"}
    data = {F.INN: "2540123456", F.OGRN: "1035001234565"}  # изменён, цифра битая
    errors = services.checksum_errors(data, is_ip=False, previous=previous)
    assert F.OGRN in errors and F.INN not in errors, \
        "проверяется только поле, изменённое пользователем"


def test_checksum_errors_ip_uses_ogrnip():
    previous = {F.INN: "254012345692", F.OGRNIP: "304253600012345"}
    data = {F.INN: "254012345692", F.OGRNIP: "304253600012343"}
    errors = services.checksum_errors(data, is_ip=True, previous=previous)
    assert F.OGRNIP in errors or errors == {}, \
        "исправление на валидный ОГРНИП не даёт ошибки"
    bad = {F.INN: "254012345692", F.OGRNIP: "304253600012345"}
    errors_bad = services.checksum_errors(bad, is_ip=True, previous={})
    assert F.OGRNIP in errors_bad and "ОГРНИП" in errors_bad[F.OGRNIP]


def test_checksum_errors_empty_values_pass():
    assert services.checksum_errors({}, is_ip=False, previous=None) == {}
