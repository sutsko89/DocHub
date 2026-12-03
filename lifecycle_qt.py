"""Жизненный цикл записей реестра на Qt (этап M5).

Qt-перенос сценариев ``lifecycle_controller.LifecycleController`` (Tk),
которые нужны странице «Реестр»: экспорт/открытие документа в Word и
корзина — перемещение в корзину, восстановление, окончательная очистка.
Логика сервиса не копируется: подтверждения с теми же текстами, ходы
DataStore — те же ``trash_document`` / ``trash_counterparty`` /
``restore_*`` / ``purge_*`` / ``purge_all_trash``; сборка документа —
``services.build_record_docx`` (тот же путь, что у сохранения CP1),
атомарная запись — ``services.save_docx_atomic``.

Контракты, переносимые дословно (Tk-паритет):

* удаление без подтверждения невозможно (аудит 2.0.1, п. 2.5/2.6);
  подтверждения — деструктивная семантика (Enter — «Отмена», U7);
* у контрагента с более чем 20 документами — второе подтверждение;
* файлы на диске при удалении/очистке корзины остаются, тексты говорят
  об этом честно;
* утерянный оригинал импортированного документа не подменяется молча:
  пользователь выбирает «Показать папку» / «Пересобрать из шаблона»;
  пересборка — с предупреждением сверить с оригиналом (п. 2.9);
* «неопознанные» не открываются через системное открытие файла — только
  папка (п. 2.9);
* после каждой успешной операции обновляются реестр, статус и списки
  контрагентов страниц документов (Tk refresh_party_combo_values →
  Qt spec_flow.refresh_parties; предпросмотры договоров/доп. соглашений
  появятся вместе со страницами M6).

Отличия от Tk-сборки (зафиксированы в docs/qt-migration-stage-notes.md):
диалог сохранения файла — QFileDialog вместо tkinter.filedialog; папка
документов — non-interactive ветка (как у страницы «Спецификация», M3);
интерактивный выбор папки — вместе со страницей «Настройки» (M6).
"""

from __future__ import annotations

import os

from PySide6.QtWidgets import QFileDialog

import services
import shell_open
import storage
from services import safe_filename


def documents_dir(app) -> str:
    """Папка документов: настройка либо «Документы/EW.DocHub» (п. 2.8).

    Общее GUI-free ядро shell_open.documents_dir_for_save (объединение
    копий после M8): недоступная папка честно отклоняет сохранение с
    текстом для диалога (решение M3 — отличие от Tk-фолбэка). Отсюда же
    работает спецификация и страница документов (document_page_qt);
    интерактивный выбор папки — страница «Настройки» (M6).
    """
    return shell_open.documents_dir_for_save(app.settings)


def party_documents_dir(app, party_rec: dict | None) -> str:
    """Индивидуальная папка контрагента внутри папки документов (п. 9.2).

    Имя папки санитизируется, итоговый путь проверяется на выход за
    пределы папки документов (п. 2.7, services.is_inside_directory).
    """
    base = documents_dir(app)
    if party_rec is None:
        return base
    folder = safe_filename(storage.display_name(party_rec), "Контрагент")
    path = os.path.normpath(os.path.join(base, folder))
    if (
        not services.is_inside_directory(base, path)
        or os.path.normcase(path) == os.path.normcase(os.path.normpath(base))
    ):
        app.log.error("Имя папки контрагента выходит за пределы папки документов")
        app.alert(
            app.window, "Недопустимое имя папки",
            "Имя контрагента не может быть использовано как папка. "
            "Документ будет сохранён в общую папку документов.",
            "warning",
        )
        return base
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as exc:
        app.log.warning(
            "Не удалось создать папку контрагента: %s", type(exc).__name__,
        )
        app.alert(
            app.window, "Не удалось создать папку контрагента",
            f"{path}\n\n{exc}\n\n"
            "Документ будет сохранён в общую папку документов.",
            "warning",
        )
        return base
    return path


class LifecycleFlowQt:
    """Экспорт/открытие документов реестра и корзина (Qt-поток M5).

    Без собственного состояния: контроллер только оркестрирует
    подтверждения и вызовы DataStore; после каждой успешной операции
    запрашивает обновление реестра/статуса/списков контрагентов.
    """

    def __init__(self, app) -> None:
        self.app = app

    # ------------------------------------------------------------------ #
    #  Реестр: экспорт и открытие документа
    # ------------------------------------------------------------------ #
    def export_document(self, rec: dict) -> None:
        """Экспорт документа из реестра с выбором места сохранения.

        Импортированные документы с сохранившимся файлом открываются как
        исходный файл; созданные в программе — собираются из шаблона .docx
        и сохраняются в выбранное пользователем место (путь сохранения CP1).
        Утерянный оригинал — явный выбор пользователя (п. 2.9).
        Открытие без диалога сохранения — :meth:`open_document` (2.32.0).
        """
        app = self.app
        try:
            # Тело ленивое (LAZY-1) — см. комментарий в open_document.
            extra = app.store.document_body(rec.get("id")).get("extra") or {}
            source = str(extra.get("source_file") or "")
            if rec.get("kind") == storage.KIND_UNKNOWN:
                # «Неопознанные» не открываем системным открытием — папка.
                app.show_in_folder(source)
                return
            if extra.get("imported") and source and os.path.exists(source):
                app.open_file(source)
                return
            if extra.get("imported"):
                if not self._confirm_missing_source(rec, source):
                    return
                # Пользователь разрешил пересобрать документ из шаблона.
            self._build_and_export(rec)
        except Exception as exc:
            app.log.warning(
                "Экспорт документа не удался: id=%s, %s",
                rec.get("id"), type(exc).__name__,
            )
            app.alert(
                app.window, "Не удалось сохранить документ", str(exc), "error",
            )

    def open_document(self, rec: dict) -> None:
        """Открывает документ из реестра напрямую (2.32.0, задача 6).

        Двойной клик по документу в «Реестре»: файл, сохранённый программой
        при создании записи (extra.source_file — путь транзакции п. 9.2),
        или исходник импорта открывается в Word БЕЗ диалога «сохранить как».

        У записи без сохранённого пути (документы, созданные до 2.32.0) или
        с утерянным файлом печатная форма пересобирается из шаблона тем же
        конвейером, что при сохранении, — файл записывается в папку
        контрагента (п. 9.2), путь пишется в запись, документ открывается:
        двойной клик всегда открывает, а не предлагает «сохранить как»
        (замечание пользователя 2.32.0). Предохранитель «{{…}}» при
        пересборке не применяется — документ открывается для просмотра,
        незаполненные поля остаются видимыми. Молчаливой подмены файла нет:
        у импортированных с утерянным оригиналом — прежний диалог «оригинал
        не найден» (п. 2.9), пересборка — по явному выбору пользователя.
        """
        app = self.app
        try:
            # Тело записи ленивое (LAZY-1): extra читается через единый
            # getter (точечный SELECT для записей после перезапуска) —
            # иначе сохранённый при создании source_file после рестарта
            # невидим, и открытие ошибочно уходит в пересборку/экспорт.
            extra = app.store.document_body(rec.get("id")).get("extra") or {}
            source = str(extra.get("source_file") or "")
            if rec.get("kind") == storage.KIND_UNKNOWN:
                # «Неопознанные» не открываем системным открытием — папка.
                app.show_in_folder(source)
                return
            if source and os.path.exists(source):
                app.open_file(source)
                return
            if extra.get("imported"):
                if not self._confirm_missing_source(rec, source):
                    return
                # Пользователь разрешил пересобрать документ из шаблона:
                # сбор копии в выбранное место — прежний явный экспорт.
                self._build_and_export(rec)
                return
            # Путь в записи не сохранён (документы, созданные до 2.32.0)
            # либо файл утерян: пересборка в папку контрагента и открытие
            # без диалога — двойной клик всегда открывает (2.32.0).
            self._rebuild_and_open(rec)
        except Exception as exc:
            app.log.warning(
                "Открытие документа не удалось: id=%s, %s",
                rec.get("id"), type(exc).__name__,
            )
            app.alert(
                app.window, "Не удалось открыть документ", str(exc), "error",
            )

    def _rebuild_and_open(self, rec: dict) -> None:
        """Пересобирает печатную форму в папку контрагента и открывает.

        Транзакция «файл → запись» (п. 9.2): сначала атомарная запись .docx
        (services.build_record_docx + write_docx — тот же конвейер, что при
        сохранении), затем путь в extra.source_file. При сбое записи
        реестра файл остаётся (попадёт в сверку как файл вне реестра),
        пользователь получает честное предупреждение — открытие не отменяется.
        """
        app = self.app
        doc = services.build_record_docx(rec, app.store)
        party_rec = app.store.get_counterparty(rec.get("party_id"))
        party_dir = party_documents_dir(app, party_rec)
        path = services.write_docx(doc, rec, app.store, party_dir)
        if not isinstance(rec.get("extra"), dict):
            rec["extra"] = {}
        rec["extra"]["source_file"] = path
        linked = app.store.update_document_extra(rec.get("id"), rec["extra"])
        app.open_file(path)
        if not linked:
            app.log.warning(
                "Путь пересобранного документа не сохранён: id=%s, %s",
                rec.get("id"), app.store.last_error,
            )
            app.alert(
                app.window, "Файл не привязан к записи",
                "Документ собран и открыт, но сохранить путь в реестре не "
                f"удалось: {app.store.last_error or 'ошибка записи'}.\n\n"
                f"Файл: {path}\n\n"
                "При следующем открытии документ будет собран заново.",
                "warning",
            )

    def _build_and_export(self, rec: dict) -> None:
        """Сборка печатной формы и сохранение в выбранное место (CP1)."""
        app = self.app
        extra = rec.get("extra") or {}
        kind_label = storage.KIND_LABELS.get(rec.get("kind"), "Документ")
        party_rec = app.store.get_counterparty(rec.get("party_id"))
        party_name = app.store.party_name(rec.get("party_id"))
        number = rec.get("number") or "б/н"
        default_filename = (
            f"{kind_label} №{number} {services.safe_filename(party_name)}.docx"
        )
        party_dir = party_documents_dir(app, party_rec)
        suggested = os.path.join(party_dir, default_filename)

        file_path, _filter = QFileDialog.getSaveFileName(
            app.window,
            "Сохранить документ Word",
            suggested,
            "Документы Word (*.docx);;Все файлы (*.*)",
        )
        if not file_path:
            return

        doc = services.build_record_docx(rec, app.store)
        services.save_docx_atomic(doc, file_path)
        app.open_file(file_path)
        if extra.get("imported"):
            app.alert(
                app.window, "Документ собран из шаблона",
                "Оригинал импортированного документа не найден, поэтому "
                "документ собран из шаблона программы.\n\n"
                "Сверьте его с оригиналом перед отправкой контрагенту.",
                "warning",
            )

    def _confirm_missing_source(self, rec: dict, source: str) -> bool:
        """Диалог при утере оригинала импортированного документа (п. 2.9)."""
        app = self.app
        app.log.warning(
            "Оригинал импортированного документа не найден: id=%s", rec.get("id"),
        )
        choice = app.choice(
            app.window, "Оригинал не найден",
            "Исходный файл импортированного документа отсутствует:\n"
            f"{source or 'путь не сохранён'}\n\n"
            "Можно показать папку документов или пересобрать документ из шаблона. "
            "Пересобранный документ может отличаться от оригинала — сверьте его.",
            [
                ("cancel", "Отмена", False),
                ("folder", "Показать папку", False),
                ("rebuild", "Пересобрать из шаблона", True),
            ],
        )
        if choice == "folder":
            try:
                app.show_in_folder(source or documents_dir(app))
            except OSError as exc:
                app.alert(app.window, "Папка документов недоступна", str(exc), "error")
            return False
        return choice == "rebuild"

    # ------------------------------------------------------------------ #
    #  Корзина: перемещение, восстановление, окончательная очистка
    # ------------------------------------------------------------------ #
    def delete_document(self, rec: dict) -> None:
        """Перемещает документ в корзину после подтверждения (п. 2.5, 2.6)."""
        app = self.app
        kind_label = storage.KIND_LABELS.get(rec.get("kind"), "Документ")
        number = rec.get("number") or "б/н"
        date_text = rec.get("date") or ""
        title = f"{kind_label} № {number}" + (f" от {date_text}" if date_text else "")
        party_name = app.store.party_name(rec.get("party_id"))
        source = str((rec.get("extra") or {}).get("source_file") or "")
        message = (
            f"{title}\nКонтрагент: {party_name}\n\n"
            "Переместить документ в корзину?\n\n"
            "Файл на диске останется:\n"
            f"{source or '—'}\n\n"
            "Восстановить документ можно в разделе «Корзина»."
        )
        if not app.confirm(
            app.window, "Удалить документ", message, ok_text="В корзину",
            destructive=True,
        ):
            return
        if not app.store.trash_document(rec.get("id")):
            app.alert(
                app.window, "Не удалось удалить документ",
                app.store.last_error or "Запись не найдена.", "error",
            )
            return
        self._after_registry_change()

    def delete_counterparty(self, rec: dict) -> None:
        """Перемещает контрагента и его документы в корзину (п. 2.5, 2.6)."""
        app = self.app
        party_id = rec.get("id")
        name = storage.display_name(rec)
        docs = app.store.documents_for(party_id)
        try:
            folder = party_documents_dir(app, rec)
        except OSError:
            folder = "—"
        lines = []
        for doc in docs[:10]:
            kind_label = storage.KIND_LABELS.get(doc.get("kind"), "Документ")
            number = doc.get("number") or "б/н"
            date_text = doc.get("date") or ""
            lines.append(
                f"• {kind_label} № {number}" + (f" от {date_text}" if date_text else "")
            )
        if len(docs) > 10:
            lines.append(f"• …и ещё {len(docs) - 10}")
        listing = "\n".join(lines) if lines else "• документов нет"
        message = (
            f"Удалить контрагента «{name}»?\n\n"
            f"В корзину будут перемещены карточка и документы ({len(docs)} шт.):\n"
            f"{listing}\n\n"
            "Файлы на диске останутся в папке:\n"
            f"{folder}\n\n"
            "Восстановить можно в разделе «Корзина»."
        )
        if not app.confirm(
            app.window, "Удалить контрагента", message, ok_text="В корзину",
            destructive=True,
        ):
            return
        if len(docs) > 20:
            if not app.confirm(
                app.window, "Подтвердите удаление",
                f"У контрагента «{name}» {len(docs)} документов.\n\n"
                "Точно переместить всё в корзину?",
                ok_text="Да, в корзину",
                destructive=True,
            ):
                return
        removed = app.store.trash_counterparty(party_id)
        if app.store.last_error:
            app.alert(
                app.window, "Не удалось удалить контрагента",
                app.store.last_error, "error",
            )
            return
        app.log.info(
            "Контрагент перемещён в корзину: id=%s, документов=%d", party_id, removed,
        )
        if getattr(app, "registry_flow", None) is not None:
            app.registry_flow.forget_party(party_id)
        self._after_registry_change()

    def restore_document(self, rec: dict) -> None:
        """Возвращает документ из корзины (п. 2.6)."""
        app = self.app
        if not app.store.restore_document(rec.get("id")):
            app.alert(
                app.window, "Не удалось восстановить документ",
                app.store.last_error or "Запись не найдена.", "error",
            )
            return
        self._after_registry_change()

    def delete_many(self, parties: list[dict], docs: list[dict]) -> bool:
        """Массовое перемещение в корзину мультивыбора реестра (Ctrl/Shift).

        Одно подтверждение на весь набор. Контрагенты обрабатываются
        первыми — их документы уходят вместе с карточкой; записи, уже
        оказавшиеся в корзине к моменту обработки, пропускаются. Сбой
        записи отдельной записи не отменяет остальные — счётчики честные
        (перемещено/не удалось), как в сверке реестра (D1). Файлы на
        диске остаются (мягкое удаление, как у одиночных потоков).
        Возвращает True, если операция подтверждена.
        """
        app = self.app
        parties = [rec for rec in parties if rec is not None]
        docs = [rec for rec in docs if rec is not None]
        if not parties and not docs:
            return False
        blocks = []
        if parties:
            names = [storage.display_name(rec) for rec in parties[:10]]
            listing = "\n".join(f"• {name}" for name in names)
            if len(parties) > 10:
                listing += f"\n• …и ещё {len(parties) - 10}"
            blocks.append(f"Контрагенты ({len(parties)}):\n{listing}")
        if docs:
            titles = []
            for rec in docs[:10]:
                kind_label = storage.KIND_LABELS.get(rec.get("kind"), "Документ")
                number = rec.get("number") or "б/н"
                date_text = rec.get("date") or ""
                titles.append(
                    f"{kind_label} № {number}"
                    + (f" от {date_text}" if date_text else "")
                )
            listing = "\n".join(f"• {title}" for title in titles)
            if len(docs) > 10:
                listing += f"\n• …и ещё {len(docs) - 10}"
            blocks.append(f"Документы ({len(docs)}):\n{listing}")
        message = (
            f"Переместить в корзину записей: {len(parties) + len(docs)}?\n\n"
            + "\n\n".join(blocks)
            + "\n\nФайлы на диске останутся; восстановить можно в разделе "
            "«Корзина» реестра."
        )
        if not app.confirm(
            app.window, "Удалить выбранное", message,
            ok_text="В корзину", destructive=True,
        ):
            return False
        ok_parties = ok_docs = failed = 0
        failed_names: list[str] = []
        for rec in parties:
            party_id = rec.get("id")
            fresh = app.store.get_counterparty(party_id)
            if fresh is None or storage.is_deleted(fresh):
                continue  # уже в корзине (например, вместе с контрагентом)
            app.store.trash_counterparty(party_id)
            if app.store.last_error:
                failed += 1
                failed_names.append(storage.display_name(rec))
                continue
            ok_parties += 1
            if getattr(app, "registry_flow", None) is not None:
                app.registry_flow.forget_party(party_id)
        for rec in docs:
            doc_id = rec.get("id")
            fresh = app.store.get_document(doc_id)
            if fresh is None or storage.is_deleted(fresh):
                continue
            if not app.store.trash_document(doc_id):
                failed += 1
                kind_label = storage.KIND_LABELS.get(rec.get("kind"), "Документ")
                failed_names.append(f"{kind_label} № {rec.get('number') or 'б/н'}")
                continue
            ok_docs += 1
        app.log.info(
            "Массовое перемещение в корзину: контрагентов=%d, документов=%d, "
            "сбоев=%d", ok_parties, ok_docs, failed,
        )
        self._after_registry_change()
        if failed:
            listing = "\n".join(f"• {name}" for name in failed_names[:10])
            app.alert(
                app.window, "Часть записей не удалена",
                f"Перемещено в корзину: контрагентов {ok_parties}, "
                f"документов {ok_docs}. Не удалось: {failed}.\n\n"
                f"{listing}\n\n{app.store.last_error or 'Подробности в журнале.'}",
                "error",
            )
        return True

    def restore_many(self, parties: list[dict], docs: list[dict]) -> bool:
        """Массовое восстановление записей корзины (мультивыбор Ctrl/Shift).

        Одно подтверждение на весь набор; восстановление контрагента
        возвращает и его документы, удалённые вместе с ним, поэтому
        записи с признаком deleted_with_party в наборе не участвуют
        (вид корзины их не показывает). Сбои честными счётчиками.
        Возвращает True, если операция подтверждена.
        """
        app = self.app
        parties = [rec for rec in parties if rec is not None]
        docs = [rec for rec in docs if rec is not None]
        if not parties and not docs:
            return False
        message = (
            f"Восстановить записей: {len(parties) + len(docs)}?\n\n"
            f"Контрагентов: {len(parties)}\nДокументов: {len(docs)}\n\n"
            "Записи вернутся в реестр."
        )
        if not app.confirm(
            app.window, "Восстановить выбранное", message,
            ok_text="Восстановить",
        ):
            return False
        ok_parties = ok_docs = failed = 0
        for rec in parties:
            party_id = rec.get("id")
            fresh = app.store.get_counterparty(party_id, include_deleted=True)
            if fresh is None or not storage.is_deleted(fresh):
                continue
            app.store.restore_counterparty(party_id)
            if app.store.last_error:
                failed += 1
                continue
            ok_parties += 1
        for rec in docs:
            doc_id = rec.get("id")
            fresh = app.store.get_document(doc_id, include_deleted=True)
            if fresh is None or not storage.is_deleted(fresh):
                continue
            if not app.store.restore_document(doc_id):
                failed += 1
                continue
            ok_docs += 1
        app.log.info(
            "Массовое восстановление: контрагентов=%d, документов=%d, "
            "сбоев=%d", ok_parties, ok_docs, failed,
        )
        self._after_registry_change()
        if failed:
            app.alert(
                app.window, "Часть записей не восстановлена",
                f"Восстановлено: контрагентов {ok_parties}, "
                f"документов {ok_docs}. Не удалось: {failed}.\n\n"
                f"{app.store.last_error or 'Подробности в журнале.'}",
                "error",
            )
        return True

    def restore_counterparty(self, rec: dict) -> None:
        """Возвращает карточку контрагента и удалённые вместе с ней документы."""
        app = self.app
        restored = app.store.restore_counterparty(rec.get("id"))
        if app.store.last_error:
            app.alert(
                app.window, "Не удалось восстановить контрагента",
                app.store.last_error, "error",
            )
            return
        app.log.info(
            "Контрагент восстановлен из корзины: id=%s, документов=%d",
            rec.get("id"), restored,
        )
        self._after_registry_change()

    def purge_document(self, rec: dict) -> None:
        """Удаляет запись документа из корзины окончательно."""
        app = self.app
        kind_label = storage.KIND_LABELS.get(rec.get("kind"), "Документ")
        number = rec.get("number") or "б/н"
        date_text = rec.get("date") or ""
        title = f"{kind_label} № {number}" + (f" от {date_text}" if date_text else "")
        if not app.confirm(
            app.window, "Удалить навсегда",
            f"{title}\n\nУдалить запись окончательно?\n\n"
            "Файл на диске останется, но восстановить документ из корзины "
            "будет уже нельзя.",
            ok_text="Удалить навсегда",
            destructive=True,
        ):
            return
        if not app.store.purge_document(rec.get("id")):
            app.alert(
                app.window, "Не удалось удалить запись",
                app.store.last_error or "Запись не найдена.", "error",
            )
            return
        self._after_registry_change()

    def purge_counterparty(self, rec: dict) -> None:
        """Удаляет карточку контрагента и его документы окончательно."""
        app = self.app
        party_id = rec.get("id")
        name = storage.display_name(rec)
        docs = app.store.documents_for(party_id, include_deleted=True)
        if not app.confirm(
            app.window, "Удалить навсегда",
            f"Удалить контрагента «{name}» окончательно?\n\n"
            f"Вместе с карточкой будут удалены записи документов — {len(docs)} шт.\n"
            "Файлы на диске останутся. Восстановить записи будет нельзя.",
            ok_text="Удалить навсегда",
            destructive=True,
        ):
            return
        app.store.purge_counterparty(party_id)
        if app.store.last_error:
            app.alert(
                app.window, "Не удалось удалить контрагента",
                app.store.last_error, "error",
            )
            return
        self._after_registry_change()

    def empty_trash(self) -> None:
        """Полностью очищает корзину (записи; файлы на диске остаются)."""
        app = self.app
        count = app.store.trash_count()
        if not count:
            return
        if not app.confirm(
            app.window, "Очистить корзину",
            f"В корзине записей: {count}.\n\n"
            "Удалить их окончательно? Файлы документов на диске останутся, "
            "но записи восстановить будет нельзя.",
            ok_text="Очистить корзину",
            destructive=True,
        ):
            return
        removed = app.store.purge_all_trash()
        if not removed and app.store.last_error:
            app.alert(
                app.window, "Не удалось очистить корзину",
                app.store.last_error, "error",
            )
            return
        self._after_registry_change()

    # ------------------------------------------------------------------ #
    #  Обновление интерфейса после операции
    # ------------------------------------------------------------------ #
    def _after_registry_change(self) -> None:
        """Реестр + статус + списки контрагентов (Tk-паритет хвостов операций).

        Tk после тех же операций вызывает refresh_party_combo_values +
        предпросмотры договоров/доп. соглашений + refresh реестра + статус.
        Предпросмотры страниц «Договор»/«Доп. соглашение» появятся вместе
        с ними (M6); сейчас обновляются реестр, статус и комбо
        «Спецификации».
        """
        app = self.app
        if getattr(app, "registry_flow", None) is not None:
            app.registry_flow.refresh()
        if getattr(app, "spec_flow", None) is not None:
            app.spec_flow.refresh_parties()
        app.refresh_status()
