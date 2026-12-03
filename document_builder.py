"""Печатные формы: поля (F), плейсхолдеры (PH), замены и сборка .docx.

Чистый конвейер без зависимости от интерфейса (п. 9.1 плана) — общий
для приложения, smoke-теста и pytest-набора.
"""
from __future__ import annotations

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from docx.table import Table
from docx.text.paragraph import Paragraph
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from datetime import date, datetime
from html import escape as html_escape
import calendar
import copy
import re
from typing import Iterator


def digits_only(text: str) -> str:
    """Оставляет только цифры — для вставки «замусоренного» номера из буфера."""
    return "".join(ch for ch in str(text) if ch.isdigit())


class F:
    """Ключи полей ввода. Имя поля меняется здесь — и больше нигде в коде."""

    NUMBER = "Номер договора"
    DAY = "Дата (число)"
    MONTH = "Месяц (словом)"
    # Выбор года при создании договора/спецификации (2.32.0): раньше год был
    # захардкожен в шаблонах литералом «2026». Старые записи реестра поле не
    # хранят — при пересборке печатной формы подставляется
    # LEGACY_TEMPLATE_YEAR (год из прежнего шаблона).
    YEAR = "Год (числом)"
    # v2.13.0: опечатка «(Покупь)» исправлена на «(Покупатель)». Старые записи
    # реестра мигрирует storage.DataStore при загрузке (_normalize_field_names).
    FULL_NAME = "Полное название компании (Покупатель)"
    SHORT_NAME = "Сокращенное название компании"
    DIRECTOR = "ФИО директора"
    BASIS = "Основание действий"
    IP_NAME = "ФИО ИП"
    INN = "ИНН"
    KPP = "КПП"
    OGRN = "ОГРН"
    OGRNIP = "ОГРНИП"
    LEGAL_ADDRESS = "Юридический адрес"
    FACT_ADDRESS = "Фактический адрес"
    EMAIL = "Email"
    PHONE = "Телефон"
    ACCOUNT = "Расчётный счёт"
    CORR_ACCOUNT = "Корреспондентский счёт"
    BANK = "Название банка"
    BIK = "БИК"
    LIMIT = "Лимит"
    TERM = "Отсрочка платежа"
    VALID_UNTIL = "Действует до"
    DELIVERY_TERM = "Срок поставки"
    PAYMENT_TERMS = "Условия оплаты"
    DELIVERY_BASIS = "Базис поставки"


class PH:
    """Плейсхолдеры в шаблонах .docx: код и шаблоны всегда синхронны."""

    NUMBER = "{{number}}"
    DATE = "{{date}}"
    MONTH = "{{month}}"                   # раньше в шаблонах был опечаткой {{mouth}}
    YEAR = "{{year}}"                     # 2.32.0: год даты договора (был литерал «2026»)
    SPEC_YEAR = "{{spec_year}}"           # 2.32.0: год даты спецификации (был литерал «2026»)
    IP_NAME = "{{name_IP}}"
    IP_NAME2 = "{{name_IP2}}"
    IP_NAME3 = "{{name_IP3}}"
    OGRNIP = "{{OGRNIP}}"
    INN = "{{INN}}"
    LEGAL_ADDRESS = "{{legal_address}}"   # раньше {{Urid_adress}}
    FACT_ADDRESS = "{{fact_address}}"     # раньше {{fact_adress}}
    EMAIL = "{{E-mail}}"
    PHONE = "{{Telephone}}"
    ACCOUNT = "{{r/schet}}"
    BANK = "{{bank}}"
    CORR_ACCOUNT = "{{k/schet}}"
    BIK = "{{BIK}}"
    FULL_NAME = "{{long_name_company}}"
    SHORT_NAME = "{{short_name_company}}"
    DIRECTOR = "{{direct_name}}"
    DIRECTOR_INITIALS = "{{direct_name2}}"
    BASIS = "{{ustava}}"
    OGRN = "{{OGRN}}"
    KPP = "{{KPP}}"
    LIMIT = "{{limit}}"
    LIMIT_WORDS = "{{limit_in_words}}"
    TERM = "{{term}}"
    TERM_WORDS = "{{term_in_words}}"
    AGREEMENT_NUMBER = "{{agreement_number}}"
    VALID_DAY = "{{valid_day}}"
    VALID_MONTH = "{{valid_month}}"
    VALID_YEAR = "{{valid_year}}"

    # --- Спецификация (spec_template.docx) -------------------------------- #
    APPENDIX_NUMBER = "{{appendix_number}}"
    SPEC_NUMBER = "{{spec_number}}"
    SPEC_DAY = "{{spec_day}}"
    SPEC_MONTH = "{{spec_month}}"
    PRICES_VALID_UNTIL = "{{prices_valid_until}}"
    ITEM_NO = "{{item_no}}"
    ITEM_NAME = "{{item_name}}"
    ITEM_QTY = "{{item_qty}}"
    ITEM_UNIT = "{{item_unit}}"
    ITEM_PRICE = "{{item_price}}"
    ITEM_SUM = "{{item_sum}}"
    ITEM_NOTE = "{{item_note}}"
    TOTAL = "{{total}}"
    TOTAL_IN_WORDS = "{{total_in_words}}"
    VAT = "{{vat}}"
    VAT_RATE = "{{vat_rate}}"
    DELIVERY_TERM = "{{delivery_term}}"
    PAYMENT_TERMS = "{{payment_terms}}"
    DELIVERY_BASIS = "{{delivery_basis}}"
SPEC_APPENDIX_NUMBER = "1"   # номер приложения к договору, как в образце
SPEC_VAT_RATE = 22           # ставка НДС «в том числе», %


def spec_line_total(item) -> Decimal:
    """Сумма позиции: qty × price с копеечным округлением (ROUND_HALF_UP).

    Единственный расчёт суммы строки: его используют и таблица печатной
    формы (fill_spec_items), и предпросмотр, и итоговая сумма — предпросмотр
    всегда совпадает с печатью (п. 9.8).
    """
    qty = item.get("qty") if isinstance(item.get("qty"), Decimal) else parse_decimal(item.get("qty"))
    price = item.get("price") if isinstance(item.get("price"), Decimal) else parse_decimal(item.get("price"))
    return (qty * price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def spec_total(items) -> Decimal:
    """Итого спецификации: сумма копеечных сумм позиций («как в 1С»).

    Итог считается по уже округлённым строкам, поэтому «Итого» всегда
    равно сумме строк таблицы: сырая сумма qty × price может отличаться
    от суммы строк на копейку (3 × 3,335 + 1 × 1,115: строки дают 11,13,
    сырая сумма — 11,12). Единый путь расчёта для предпросмотра, записи
    в реестр и печатной формы (п. 9.8).
    """
    return sum(
        (spec_line_total(item) for item in items or []),
        Decimal("0"),
    )


def spec_vat_amount(total, rate: int = SPEC_VAT_RATE) -> Decimal:
    """Сумма НДС «в том числе» из общей суммы: total * rate / (100 + rate)."""
    total_dec = total if isinstance(total, Decimal) else parse_decimal(total)
    return (total_dec * rate / (100 + rate)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def spec_vat_amount_from_items(items, rate: int = SPEC_VAT_RATE) -> Decimal:
    """Сумма НДС «в том числе» так же, как в 1С: НДС считается по каждой
    позиции (spec_line_total * rate / (100 + rate), округление до копеек),
    после чего НДС по позициям складывается в итог."""
    vat = Decimal("0")
    for item in items or []:
        line_total = spec_line_total(item)
        vat += (line_total * rate / (100 + rate)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    return vat


def format_director_name(full_name):
    """Преобразует ФИО из формата 'Фамилия Имя Отчество' в формат 'И.О. Фамилия'"""
    parts = full_name.strip().split()
    if len(parts) < 2:
        return full_name
    surname = parts[0]
    initials = ""
    for i in range(1, min(3, len(parts))):
        if parts[i]:
            initials += parts[i][0] + "."
    return f"{initials} {surname}"


def format_name_ip2(full_name):
    """Преобразует ФИО из формата 'Фамилия Имя Отчество' в формат 'Фамилия И.О.'"""
    parts = full_name.strip().split()
    if len(parts) < 2:
        return full_name
    surname = parts[0]
    initials = ""
    for i in range(1, min(3, len(parts))):
        if parts[i]:
            initials += parts[i][0] + "."
    return f"{surname} {initials}"


def format_date(day):
    """Форматирует число дня: добавляет ведущий ноль для чисел меньше 10"""
    day_str = str(day).strip()
    if day_str.isdigit():
        day_num = int(day_str)
        return f"{day_num:02d}"
    return day_str


# Год, захардкоженный в шаблонах до появления выбора года (до 2.32.0):
# все договоры/доп. соглашения/спецификации печатались с этим годом в
# строках дат. Записи реестра, созданные раньше поля F.YEAR, при пересборке
# печатной формы подставляют именно его — прежняя форма воспроизводится
# без искажений.
LEGACY_TEMPLATE_YEAR = "2026"


def template_year(value) -> str:
    """Год для печатной формы: сохранённый или год прежнего шаблона.

    Записи реестра до 2.32.0 не хранят год — печатная форма собиралась
    с литералом «2026», поэтому пустое значение подставляет именно его
    (переиспользование прежнего вида, а не текущий год).
    """
    year = str(value or "").strip()
    return year if year else LEGACY_TEMPLATE_YEAR


MONTHS_GENITIVE = [
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
]


def parse_decimal(value) -> Decimal:
    """Разбирает число: цифры, пробелы, запятая или точка. Ошибка — 0."""
    cleaned = str(value or "").replace("\xa0", "").replace(" ", "").replace(",", ".")
    if not cleaned:
        return Decimal("0")
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return Decimal("0")


def format_amount(value) -> str:
    """Денежная сумма: разряды по три, копейки только если есть (2052,59)."""
    dec = (value if isinstance(value, Decimal) else parse_decimal(value))
    dec = dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    whole = int(dec)
    frac = int((dec - whole) * 100)
    if frac == 0:
        return format_number_grouped(str(whole))
    return f"{format_number_grouped(str(whole))},{frac:02d}"


def format_quantity(value) -> str:
    """Количество: целое — без дробной части, дробное — с запятой (2,5)."""
    dec = value if isinstance(value, Decimal) else parse_decimal(value)
    if dec == dec.to_integral_value():
        return format_number_grouped(str(int(dec)))
    text = f"{dec.quantize(Decimal('0.001'), rounding=ROUND_HALF_UP):f}"
    text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def format_phone(digits: str) -> str:
    """Собирает маску +7 (999) 123-45-67 из цифр (без «7» — добавит сам)."""
    digits = digits[:11]
    if not digits:
        return ""
    if digits.startswith("8") and len(digits) == 11:
        digits = "7" + digits[1:]
    if not digits.startswith("7"):
        digits = ("7" + digits)[:11]
    out = "+7"
    if len(digits) > 1:
        out += " (" + digits[1:4]
    if len(digits) >= 5:
        out += ") " + digits[4:7]
    if len(digits) >= 8:
        out += "-" + digits[7:9]
    if len(digits) >= 10:
        out += "-" + digits[9:11]
    return out


def format_number_grouped(value: str) -> str:
    """Группирует цифры по три разряда: 1500000 -> 1 500 000."""
    digits = digits_only(value)
    if not digits:
        return ""
    groups = []
    while len(digits) > 3:
        groups.insert(0, digits[-3:])
        digits = digits[:-3]
    groups.insert(0, digits)
    return " ".join(groups)
_UNITS = ["", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"]
_UNITS_FEM = ["", "одна", "две", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"]
_TEENS = [
    "десять", "одиннадцать", "двенадцать", "тринадцать",
    "четырнадцать", "пятнадцать", "шестнадцать", "семнадцать",
    "восемнадцать", "девятнадцать",
]
_TENS = ["", "", "двадцать", "тридцать", "сорок", "пятьдесят",
         "шестьдесят", "семьдесят", "восемьдесят", "девяносто"]
_HUNDREDS = ["", "сто", "двести", "триста", "четыреста",
             "пятьсот", "шестьсот", "семьсот", "восемьсот", "девятьсот"]


def _below_thousand(n: int, feminine: bool = False) -> str:
    units = _UNITS_FEM if feminine else _UNITS
    parts = []
    hundreds, rest = divmod(n, 100)
    if hundreds:
        parts.append(_HUNDREDS[hundreds])
    if 10 <= rest < 20:
        parts.append(_TEENS[rest - 10])
    else:
        tens, unit = divmod(rest, 10)
        if tens:
            parts.append(_TENS[tens])
        if unit:
            parts.append(units[unit])
    return " ".join(parts)


def _plural(n: int, forms: tuple) -> str:
    n %= 100
    if 11 <= n <= 14:
        return forms[2]
    n %= 10
    if n == 1:
        return forms[0]
    if 2 <= n <= 4:
        return forms[1]
    return forms[2]
_SCALES = (
    (("тысяча", "тысячи", "тысяч"), True),
    (("миллион", "миллиона", "миллионов"), False),
    (("миллиард", "миллиарда", "миллиардов"), False),
    (("триллион", "триллиона", "триллионов"), False),
)


def number_to_words_ru(n: int) -> str:
    """Число прописью (до триллионов включительно)."""
    if n < 0:
        return "минус " + number_to_words_ru(-n)
    if n == 0:
        return "ноль"

    groups = []
    while n:
        groups.append(n % 1000)
        n //= 1000

    parts = []
    for index in range(len(groups) - 1, -1, -1):
        value = groups[index]
        if value == 0:
            continue
        if index == 0:
            parts.append(_below_thousand(value))
        else:
            forms, feminine = _SCALES[index - 1]
            parts.append(_below_thousand(value, feminine=feminine))
            parts.append(_plural(value, forms))
    return " ".join(parts)


def amount_to_words_ru(n: int) -> str:
    """Сумма прописью: «пятьсот тысяч рублей»."""
    return f"{number_to_words_ru(n)} {_plural(n, ('рубль', 'рубля', 'рублей'))}"


def amount_in_words_ru(value) -> str:
    """Сумма прописью с копейками: «Одиннадцать тысяч шестьсот пятьдесят
    семь рублей 95 копеек» (как в образце спецификации)."""
    dec = value if isinstance(value, Decimal) else parse_decimal(value)
    dec = dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    whole = int(dec)
    kopecks = int(round(float(dec - whole) * 100))
    rubles = (
        f"{number_to_words_ru(whole).capitalize()} "
        f"{_plural(whole, ('рубль', 'рубля', 'рублей'))}"
    )
    return (
        f"{rubles} {kopecks:02d} "
        f"{_plural(kopecks, ('копейка', 'копейки', 'копеек'))}"
    )


def replace_in_paragraph(paragraph, replacements: dict):
    """Заменяет плейсхолдеры за один проход по параграфу (п. 5.6).

    Тексты runs зеркалируются в обычные строки: поиск и замены идут по
    обычному тексту, а в runs результат записывается один раз в конце.
    Раньше после каждой одиночной замены текст параграфа полностью
    пересобирался из runs (каждое обращение к run.text — обход lxml-дерева),
    что давало O(n²) на больших шаблонах.
    """
    runs = paragraph.runs
    if not runs:
        return

    texts = [r.text or "" for r in runs]
    full_text = "".join(texts)
    changed: set[int] = set()

    for raw_key, raw_value in replacements.items():
        key = str(raw_key)
        value = "" if raw_value is None else str(raw_value)
        if not key:
            continue

        search_from = 0
        while True:
            start = full_text.find(key, search_from)
            if start < 0:
                break
            end = start + len(key)

            # Границы runs — то же правило, что раньше: run выбирается,
            # если позиция попадает в его диапазон (пустые runs пропускаются).
            cur = 0
            start_run = None
            start_offset = 0
            end_run = None
            end_offset = 0
            for i, text in enumerate(texts):
                next_cur = cur + len(text)
                if start_run is None and start < next_cur:
                    start_run = i
                    start_offset = start - cur
                if end_run is None and end <= next_cur:
                    end_run = i
                    end_offset = end - cur
                    break
                cur = next_cur

            if start_run is None or end_run is None:
                break

            prefix = texts[start_run][:start_offset]
            suffix = texts[end_run][end_offset:]

            texts[start_run] = prefix + value + suffix
            if end_run != start_run:
                for j in range(start_run + 1, end_run + 1):
                    texts[j] = ""
            changed.add(start_run)
            if end_run != start_run:
                changed.update(range(start_run + 1, end_run + 1))

            full_text = full_text[:start] + value + full_text[end:]
            # Продолжаем поиск ПОСЛЕ вставленного значения: подстановка не
            # обрабатывает собственный результат (защита от зацикливания,
            # если в подстановке снова встречается этот же плейсхолдер).
            search_from = start + len(value)

    for index in sorted(changed):
        runs[index].text = texts[index]


def replace_in_doc(doc, replacements: dict):
    for p in doc.paragraphs:
        replace_in_paragraph(p, replacements)

    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for p in cell.paragraphs:
                    replace_in_paragraph(p, replacements)

    for section in doc.sections:
        header = section.header
        footer = section.footer

        for p in header.paragraphs:
            replace_in_paragraph(p, replacements)
        for table in header.tables:
            for row in table.rows:
                for cell in row.cells:
                    for p in cell.paragraphs:
                        replace_in_paragraph(p, replacements)

        for p in footer.paragraphs:
            replace_in_paragraph(p, replacements)
        for table in footer.tables:
            for row in table.rows:
                for cell in row.cells:
                    for p in cell.paragraphs:
                        replace_in_paragraph(p, replacements)


# Строки необязательных реквизитов покупателя (2.32.0, задача 3): если у
# карточки контрагента контакты/банковские реквизиты не заполнены, эти
# строки целиком исключаются из печатной формы («пропуск»), а не остаются
# с пустыми значениями вида «E-mail: » / «БИК ». Строка опознаётся по
# плейсхолдеру — проверка выполняется ДО замен, на исходном тексте
# шаблона, поэтому легитимный текст документов совпадений не даёт.
_CONTACT_TOKENS = (PH.EMAIL, PH.PHONE)
_BANK_TOKENS = (PH.ACCOUNT, PH.CORR_ACCOUNT, PH.BANK, PH.BIK)


def _iter_template_paragraphs(doc):
    """Все абзацы документа, включая таблицы и колонтитулы (для drop-пасса)."""
    yield from doc.paragraphs
    yield from _iter_paragraphs_deep(doc)
    for section in doc.sections:
        for container in (section.header, section.footer):
            yield from container.paragraphs
            yield from _iter_paragraphs_deep(container)


def drop_empty_optional_lines(doc, data: dict) -> None:
    """Убирает строки контактов/банка из печатной формы, если они пусты.

    Контакты (E-mail/Телефон) вырезаются, когда оба поля пусты; банковский
    блок (р/с, к/с, банк, БИК) — когда пусты все четыре поля. Частично
    заполненный блок сохраняется: пользователь увидит, каких значений не
    хватает, вместо молчаливой потери введённых данных.

    Вызывается до replace_in_doc на свежей копии шаблона
    (load_template_cached возвращает deepcopy — кэш не мутируется).
    """
    has_contacts = bool(
        str(data.get(F.EMAIL, "")).strip() or str(data.get(F.PHONE, "")).strip()
    )
    has_bank = any(
        str(data.get(key, "")).strip()
        for key in (F.ACCOUNT, F.CORR_ACCOUNT, F.BANK, F.BIK)
    )
    skip_tokens = (
        [] if has_contacts else list(_CONTACT_TOKENS)
    ) + ([] if has_bank else list(_BANK_TOKENS))
    if not skip_tokens:
        return
    for paragraph in list(_iter_template_paragraphs(doc)):
        text = paragraph.text or ""
        if any(token in text for token in skip_tokens):
            element = paragraph._p
            parent = element.getparent()
            if parent is not None:
                parent.remove(element)


def spec_items_table(doc) -> "Table | None":
    """Таблица позиций спецификации в шаблоне (ищется по заголовку)."""
    for table in doc.tables:
        if not table.rows:
            continue
        header = " ".join(cell.text for cell in table.rows[0].cells)
        if "№ п/п" in header and "Наименование" in header:
            return table
    return None


def fill_spec_items(doc, items: list[dict]):
    """Заполняет таблицу позиций спецификации из шаблона.

    Строка-шаблон с плейсхолдерами {{item_*}} клонируется для каждой позиции,
    после чего исходная строка-шаблон удаляется. Форматирование ячеек
    сохраняется — текст заменяется внутри существующих runs.
    Цена — с копейками при наличии дробной части, кол-во может быть дробным.

    D5: замена идёт по тексту параграфа с зеркалированием runs (тот же
    паттерн, что в replace_in_paragraph) — токен, который Word разбил на
    несколько runs после правки шаблона, теперь заменяется полностью.
    """
    table = spec_items_table(doc)
    if table is None or len(table.rows) < 2:
        return
    tpl_tr = table.rows[1]._tr
    for index, item in enumerate(items, start=1):
        qty = item.get("qty") if isinstance(item.get("qty"), Decimal) else parse_decimal(item.get("qty"))
        price = item.get("price") if isinstance(item.get("price"), Decimal) else parse_decimal(item.get("price"))
        amount = (qty * price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        values = {
            PH.ITEM_NO: str(index),
            PH.ITEM_NAME: str(item.get("name", "")),
            PH.ITEM_QTY: format_quantity(qty),
            PH.ITEM_UNIT: str(item.get("unit", "")),
            PH.ITEM_PRICE: format_amount(price),
            PH.ITEM_SUM: format_amount(amount),
            PH.ITEM_NOTE: str(item.get("note", "") or ""),
        }
        new_tr = copy.deepcopy(tpl_tr)
        tpl_tr.addprevious(new_tr)
        for tc in new_tr.tc_lst:
            for p_el in tc.xpath(".//w:p"):
                replace_in_paragraph(Paragraph(p_el, None), values)
    tpl_tr.getparent().remove(tpl_tr)


# Предохранитель остаточных плейсхолдеров (DEF-2, D5): токен, который Word
# разбил на части, после кросс-run замены остаться не должен, а вот полный
# {{…}} в создаваемой форме — всегда признак дефектного шаблона или данных.
UNFILLED_TOKEN_RE = re.compile(r"\{\{[^{}]{0,300}\}\}")


def _iter_paragraphs_deep(parent) -> Iterator:
    """Абзацы таблицы, включая вложенные таблицы (без рекурсии по глубине ячеек)."""
    for table in parent.tables:
        for row in table.rows:
            for cell in row.cells:
                yield from cell.paragraphs
                yield from _iter_paragraphs_deep(cell)


def unfilled_placeholders(doc) -> list[str]:
    """Остаточные ``{{…}}`` в документе: абзацы, таблицы, колонтитулы.

    Проверка применяется только к создаваемым печатным формам: в
    импортированных файлах «{{» может быть легитимным содержимым. Возвращает
    отсортированный список уникальных токенов — пустой список означает,
    что незаполненных полей нет.
    """
    tokens: set[str] = set()
    paragraphs = list(doc.paragraphs)
    paragraphs.extend(_iter_paragraphs_deep(doc))
    for section in doc.sections:
        for container in (section.header, section.footer):
            paragraphs.extend(container.paragraphs)
            paragraphs.extend(_iter_paragraphs_deep(container))
    for paragraph in paragraphs:
        try:
            text = paragraph.text
        except Exception:
            continue
        for match in UNFILLED_TOKEN_RE.findall(text or ""):
            tokens.add(match)
    return sorted(tokens)


def prices_valid_until_default() -> str:
    """Дата окончания действия цен — последний день текущего месяца."""
    today = datetime.now()
    last_day = calendar.monthrange(today.year, today.month)[1]
    return f"{last_day:02d}.{today.month:02d}.{today.year} г."


# --------------------------------------------------------------------------- #
#  Срок действия доп. соглашения (2.18.0)
# --------------------------------------------------------------------------- #
VALID_UNTIL_FORMATS = (
    "%d.%m.%Y", "%d.%m.%y", "%d/%m/%Y", "%d-%m-%Y",
    "%Y-%m-%d",  # ISO — так срок хранится в extra записи реестра
)

SOON_DAYS = 30  # предупреждение «истекает» за месяц до окончания срока


def valid_until_default() -> str:
    """«Действует до» по умолчанию — 31 декабря текущего года (п. 5 шаблона)."""
    return f"31.12.{datetime.now().year}"


def parse_valid_until(text: str) -> "date | None":
    """Разбирает дату «действует до» в формате ДД.ММ.ГГГГ (и соседние).

    Допустимы «31.12.2026», «31/12/2026», «31-12-2026», «31.12.26» и
    пробелы вокруг. None — пустая/некорректная дата (например 32.13.2026).
    """
    cleaned = str(text or "").strip()
    if not cleaned:
        return None
    for fmt in VALID_UNTIL_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def valid_until_iso(value) -> str:
    """Дата (date или строка «31.12.2026»/«2026-12-31») → ISO «2026-12-31»."""
    if isinstance(value, date):
        return value.isoformat()
    parsed = parse_valid_until(str(value or ""))
    if parsed is None:
        return ""
    return parsed.isoformat()


def valid_until_display(value) -> str:
    """Дата (date/ISO) → пользовательский вид «31.12.2026»."""
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    parsed = parse_valid_until(str(value or ""))
    if parsed is None:
        return ""
    return parsed.strftime("%d.%m.%Y")


def valid_until_parts(value) -> tuple[str, str, str]:
    """Дата (date/ISO/ДД.ММ.ГГГГ) → («31», «декабря», «2026») для п. 5 шаблона.

    Неразобираемое значение даёт пустые строки — плейсхолдеры заменятся
    на пропуск, а пользователь увидит недостающее поле в печатной форме.
    """
    parsed = value if isinstance(value, date) else parse_valid_until(str(value or ""))
    if parsed is None:
        return ("", "", "")
    return (
        f"«{parsed.day:02d}»",
        MONTHS_GENITIVE[parsed.month - 1],
        str(parsed.year),
    )


def agreement_expiry_state(value, today: "date | None" = None) -> "str | None":
    """Состояние срока доп. соглашения: «expired» / «soon» / None.

    ``soon`` — до окончания осталось меньше SOON_DAYS дней (месяц);
    ``expired`` — срок уже прошёл; None — срок не указан или далеко.
    Записи без даты (созданные до 2.18.0) не тревожат пользователя.
    """
    parsed = value if isinstance(value, date) else parse_valid_until(str(value or ""))
    if parsed is None:
        return None
    current = date.today() if today is None else today
    days_left = (parsed - current).days
    if days_left < 0:
        return "expired"
    if days_left <= SOON_DAYS:
        return "soon"
    return None


def mark_spec_final_page(doc):
    """Начинает итоговый блок спецификации (после таблицы позиций) с новой
    страницы, чтобы он всегда размещался на отдельном последнем листе."""
    for paragraph in doc.paragraphs:
        if PH.TOTAL_IN_WORDS in paragraph.text:
            paragraph.paragraph_format.page_break_before = True
            return


# --------------------------------------------------------------------------- #
#  Подстрочник печатной формы спецификации (2.33, задача 5)
# --------------------------------------------------------------------------- #
# У цвета текста .docx нет альфа-канала, «полупрозрачность» имитируется
# светлым серым: строка видна, но не спорит с основным текстом (как
# водяной знак Word, который тоже серый).
SPEC_FOOTER_COLOR = "A6A6A6"
SPEC_FOOTER_SIZE_PT = 9


def _append_page_field(run_element) -> None:
    """Добавляет в run поле PAGE — Word показывает номер листа сам."""
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " PAGE "
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run_element.append(begin)
    run_element.append(instr)
    run_element.append(end)


def _style_footer_run(run, color: str) -> None:
    """Одинаковый приглушённый стиль для всех частей подстрочника."""
    run.font.name = "Times New Roman"
    run.font.size = Pt(SPEC_FOOTER_SIZE_PT)
    run.font.color.rgb = RGBColor.from_string(color)


def add_spec_pages_footer(doc, spec_number: str, spec_date: str,
                          contract_number: str, contract_date: str,
                          color: str = SPEC_FOOTER_COLOR) -> None:
    """Подстрочник внизу каждого листа спецификации — одной строкой.

    «Спецификация № N от D, к договору поставки № M от D2, стр. № K.»:
    номер и даты подставляются из записи (не плейсхолдеры — предохранитель
    DEF-2 остаточных {{…}} их не видит), номер листа — поле PAGE, Word
    обновляет его сам на каждом листе. Раздел один, поэтому колонтитул
    автоматически попадает на все листы, включая итоговый блок с новой
    страницы (mark_spec_final_page).
    """
    prefix = (
        f"Спецификация № {spec_number} от {spec_date}, "
        f"к договору поставки № {contract_number} от {contract_date}, стр. № "
    )
    for section in doc.sections:
        footer = section.footer
        footer.is_linked_to_previous = False
        paragraph = (
            footer.paragraphs[0] if footer.paragraphs
            else footer.add_paragraph()
        )
        # Очистка существующих runs — колонтитул шаблона пустой, но
        # правка шаблона в Word могла оставить содержимое.
        for run in list(paragraph.runs):
            run._r.getparent().remove(run._r)
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        text_run = paragraph.add_run(prefix)
        _style_footer_run(text_run, color)
        page_run = paragraph.add_run()
        _style_footer_run(page_run, color)
        _append_page_field(page_run._r)
        dot_run = paragraph.add_run(".")
        _style_footer_run(dot_run, color)


def docx_to_text(doc) -> str:
    """Извлекает текст из документа: абзацы, затем строки таблиц."""
    lines = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            lines.append("\t".join(cells))
    return "\n".join(lines).strip()


# --------------------------------------------------------------------------- #
#  HTML-предпросмотр печатных форм (2.33, задача 4)
# --------------------------------------------------------------------------- #
# docx_to_text терял разметку: абзацы и таблицы шли раздельно (таблицы —
# в конце), выравнивание и пустые строки пропадали, текст «плавал».
# docx_to_html идёт по телу документа в исходном порядке и переносит
# выравнивание, отступы, начертания и таблицы — предпросмотр повторяет
# разметку шаблона Word.
_ALIGN_CSS = {
    WD_ALIGN_PARAGRAPH.CENTER: "center",
    WD_ALIGN_PARAGRAPH.RIGHT: "right",
    WD_ALIGN_PARAGRAPH.JUSTIFY: "justify",
}

_BASE_FONT_CSS = "font-family:'Times New Roman',serif;font-size:11pt"
_TAB_SPACER = "&nbsp;" * 8


def _iter_body_elements(doc) -> Iterator:
    """Абзацы и таблицы тела документа в исходном порядке (внешний уровень)."""
    body = doc.element.body
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, doc)
        elif child.tag == qn("w:tbl"):
            yield Table(child, doc)


def _paragraph_css(paragraph) -> str:
    """CSS абзаца: выравнивание и отступы из настроек Word."""
    rules: list[str] = []
    align = _ALIGN_CSS.get(paragraph.alignment)
    if align:
        rules.append(f"text-align:{align}")
    fmt = paragraph.paragraph_format
    if fmt.left_indent is not None:
        rules.append(f"margin-left:{fmt.left_indent.pt:g}pt")
    if fmt.first_line_indent is not None:
        rules.append(f"text-indent:{fmt.first_line_indent.pt:g}pt")
    if fmt.space_before is not None:
        rules.append(f"margin-top:{fmt.space_before.pt:g}pt")
    if fmt.space_after is not None:
        rules.append(f"margin-bottom:{fmt.space_after.pt:g}pt")
    return ";".join(rules)


def _runs_html(paragraph) -> str:
    """HTML-содержимое абзаца: начертания, размер и цвет из runs."""
    parts: list[str] = []
    for run in paragraph.runs:
        text = run.text or ""
        if not text:
            continue
        text = html_escape(text).replace("\t", _TAB_SPACER).replace("\n", "<br/>")
        styles: list[str] = []
        try:
            if run.font.size is not None:
                styles.append(f"font-size:{run.font.size.pt:g}pt")
            if run.font.name:
                styles.append(f"font-family:'{run.font.name}',serif")
            rgb = run.font.color.rgb
            if rgb is not None:
                styles.append(f"color:#{rgb}")
        except Exception:
            pass  # экзотические свойства шрифта не ломают предпросмотр
        if run.bold:
            text = f"<b>{text}</b>"
        if run.italic:
            text = f"<i>{text}</i>"
        if run.underline:
            text = f"<u>{text}</u>"
        if styles:
            text = '<span style="' + ";".join(styles) + f'">{text}</span>'
        parts.append(text)
    return "".join(parts)


def _cell_html(cell) -> str:
    """Содержимое ячейки: абзацы ячейки с их выравниванием."""
    paragraphs = []
    for paragraph in cell.paragraphs:
        content = _runs_html(paragraph) or "&nbsp;"
        css = _paragraph_css(paragraph)
        if css:
            paragraphs.append(f'<p style="{css}">{content}</p>')
        else:
            paragraphs.append(f"<p>{content}</p>")
    return "".join(paragraphs)


def _table_html(table) -> str:
    """Таблица печатной формы: рамки и содержимое ячеек."""
    rows: list[str] = []
    for row in table.rows:
        cells = [f"<td>{_cell_html(cell)}</td>" for cell in row.cells]
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return (
        '<table border="1" cellspacing="0" cellpadding="4" width="100%" '
        'style="border-collapse:collapse">'
        + "".join(rows)
        + "</table>"
    )


def docx_to_html(doc) -> str:
    """HTML-предпросмотр печатной формы в порядке документа.

    Предпросмотр = печатная форма (раздел Е CP1), поэтому разметка
    повторяет шаблон Word: абзацы и таблицы идут в исходном порядке,
    выравнивание (шапка справа, заголовок по центру, текст по ширине),
    отступы и начертания переносятся из настроек абзацев и runs.
    """
    parts: list[str] = [f'<div style="{_BASE_FONT_CSS}">']
    for element in _iter_body_elements(doc):
        if isinstance(element, Table):
            parts.append(_table_html(element))
            continue
        css = _paragraph_css(element)
        content = _runs_html(element)
        if css:
            parts.append(f'<p style="{css}">{content}</p>')
        else:
            parts.append(f"<p>{content}</p>")
    parts.append("</div>")
    return "".join(parts)


def docx_from_text(text: str) -> "Document":
    """Собирает документ Word из редактированного текста (по строке на абзац)."""
    doc = Document()
    for line in (text or "").splitlines():
        doc.add_paragraph(line)
    return doc


def build_replacements(data: dict, is_ip: bool) -> dict:
    """Словарь замен плейсхолдеров для шаблонов договора и доп. соглашения."""
    formatted_date = format_date(data.get(F.DAY, ""))
    year = template_year(data.get(F.YEAR, ""))

    if is_ip:
        name_ip = data.get(F.IP_NAME, "")
        return {
            PH.NUMBER: data.get(F.NUMBER, ""),
            PH.DATE: formatted_date,
            PH.MONTH: data.get(F.MONTH, ""),
            PH.YEAR: year,
            PH.IP_NAME: name_ip,
            PH.IP_NAME2: format_name_ip2(name_ip),
            PH.IP_NAME3: format_director_name(name_ip),
            PH.OGRNIP: data.get(F.OGRNIP, ""),
            PH.INN: data.get(F.INN, ""),
            PH.LEGAL_ADDRESS: data.get(F.LEGAL_ADDRESS, ""),
            PH.FACT_ADDRESS: data.get(F.FACT_ADDRESS, ""),
            PH.EMAIL: data.get(F.EMAIL, ""),
            PH.PHONE: data.get(F.PHONE, ""),
            PH.ACCOUNT: data.get(F.ACCOUNT, ""),
            PH.BANK: data.get(F.BANK, ""),
            PH.CORR_ACCOUNT: data.get(F.CORR_ACCOUNT, ""),
            PH.BIK: data.get(F.BIK, ""),
        }

    basis = data.get(F.BASIS, "")
    if basis == "Устав":
        basis_text = "устава"
    elif basis == "Доверенность":
        basis_text = "доверенности"
    else:
        basis_text = ""

    return {
        PH.NUMBER: data.get(F.NUMBER, ""),
        PH.DATE: formatted_date,
        PH.MONTH: data.get(F.MONTH, ""),
        PH.YEAR: year,
        PH.FULL_NAME: data.get(F.FULL_NAME, ""),
        PH.SHORT_NAME: data.get(F.SHORT_NAME, ""),
        PH.DIRECTOR: data.get(F.DIRECTOR, ""),
        PH.DIRECTOR_INITIALS: format_director_name(data.get(F.DIRECTOR, "")),
        PH.BASIS: basis_text,
        PH.OGRN: data.get(F.OGRN, ""),
        PH.INN: data.get(F.INN, ""),
        PH.KPP: data.get(F.KPP, ""),
        PH.LEGAL_ADDRESS: data.get(F.LEGAL_ADDRESS, ""),
        PH.FACT_ADDRESS: data.get(F.FACT_ADDRESS, ""),
        PH.EMAIL: data.get(F.EMAIL, ""),
        PH.PHONE: data.get(F.PHONE, ""),
        PH.ACCOUNT: data.get(F.ACCOUNT, ""),
        PH.BANK: data.get(F.BANK, ""),
        PH.CORR_ACCOUNT: data.get(F.CORR_ACCOUNT, ""),
        PH.BIK: data.get(F.BIK, ""),
    }
