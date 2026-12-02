"""Правка шаблонов .docx (задача 2, 2.32.0): год даты — плейсхолдер.

Заменяет литерал «2026» в строках дат договоров/спецификаций на плейсхолдеры:
- в абзацах с {{month}}  (дата договора)         → {{year}};
- в абзацах с {{spec_month}} (дата спецификации) → {{spec_year}};
- пункт срока действия «действует по 31 декабря 2026 года» → «… {{year}} года»
  (год следует году договора — иначе договор от 2027 г. имел бы срок
  действия прошлым годом).

Иные «2026» («Приказ № 16/3 от 16.05.2025», «№ 63-ФЗ от 06.04.2011»)
не содержат плейсхолдеров месяца и не трогаются.
Запуск из корня репозитория: python scripts/templates_year.py
"""
import sys

from docx import Document

sys.path.insert(0, ".")
from document_builder import PH, replace_in_paragraph  # noqa: E402

TEMPLATES = (
    "dogovor_template.docx",
    "dogovor_template_ip.docx",
    "additional_agreement.docx",
    "additional_agreement_ip.docx",
    "spec_template.docx",
    "spec_template_ip.docx",
)


def iter_all_paragraphs(doc):
    yield from doc.paragraphs
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                yield from cell.paragraphs
    for section in doc.sections:
        for container in (section.header, section.footer):
            yield from container.paragraphs
            for table in container.tables:
                for row in table.rows:
                    for cell in row.cells:
                        yield from cell.paragraphs


def process(name: str) -> None:
    doc = Document(name)
    replaced = 0
    for p in iter_all_paragraphs(doc):
        text = p.text
        if PH.SPEC_MONTH in text:
            token = PH.SPEC_YEAR
        elif PH.MONTH in text:
            token = PH.YEAR
        elif "31 декабря 2026 года" in text:
            # Пункт срока действия: литерал — год изготовления шаблона.
            replace_in_paragraph(
                p, {"31 декабря 2026 года": f"31 декабря {PH.YEAR} года"},
            )
            if p.text != text:
                replaced += 1
            continue
        else:
            continue
        before = text
        replace_in_paragraph(p, {"2026 г.": f"{token} г."})
        replace_in_paragraph(p, {"2026": token})
        if p.text != before:
            replaced += 1
    doc.save(name)
    print(f"{name}: строк дат изменено — {replaced}")


if __name__ == "__main__":
    for template in TEMPLATES:
        process(template)
