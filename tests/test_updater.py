"""Юнит-тесты GUI-free ядра проверки обновлений — updater.py (2.15.0+).

Пост-M8 (удаление Tk-слоя): UpdateController (Tk) удалён вместе со слоем;
интерфейсные контракты канала обновлений покрыты Qt-тестами
(test_updater_qt — guard busy, maybe_auto_check, диалог результата,
окно скачивания с отменой, run_installer). Здесь остаются чистые
контракты ядра, общие для любой сборки:

  * версии: разбор «v2.15.0», «2.15», мусора; строгое сравнение с
    выравниванием длины («2.15» == «2.15.0»);
  * троттлинг автопроверки: пустые настройки — пора, свежая отметка — нет;
  * env-глушилка приоритетнее всего: check_enabled() → False;
  * разбор ответа GitHub: обычный релиз, draft → None, без тега → None,
    поиск ``*-setup.exe`` в ассетах; флейвор-матрица И.2 (свой/чужой
    ассет, qt-only релиз);
  * check_for_update: «доступна новая», «версия последняя», сеть → понятный
    текст ошибки (HTTP 403, URLError, таймаут), без исключений наружу;
  * скачивание: allowlist хостов (SEC-1/D11), лимит размера, прогресс,
    отмена без остаточных файлов; SHA-256 и разбор SHA256SUMS.txt;
  * run_installer_command: вне Windows и без файла — честный отказ
    (перенацелено с updater_controller на updater.run_installer_command).

Сеть полностью изолирована: HTTP-функции подменяются, реальных запросов
к GitHub тесты не делают (env-глушилка EWDOCHUB_NO_UPDATE_CHECK ставится
в conftest).
"""
from __future__ import annotations

import urllib.error

import pytest

import updater


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2.15.0", (2, 15, 0)),
        ("v2.15.0", (2, 15, 0)),
        ("2.15", (2, 15)),
        ("  v3.0.1  ", (3, 0, 1)),
        ("2.15.0-beta", (2, 15, 0)),
        ("", None),
        ("unknown", None),
        ("v..", None),
    ],
)
def test_parse_version(text, expected):
    assert updater.parse_version(text) == expected


@pytest.mark.parametrize(
    ("candidate", "current", "expected"),
    [
        ("2.16.0", "2.15.0", True),
        ("2.15.1", "2.15.0", True),
        ("3.0.0", "2.15.0", True),
        ("2.15.0", "2.15.0", False),
        ("2.14.9", "2.15.0", False),
        ("2.15", "2.15.0", False),      # выравнивание: 2.15 == 2.15.0
        ("v2.16", "2.15.0", True),
        ("garbage", "2.15.0", False),   # неразбираемое — не обновление
        ("2.16.0", "garbage", False),
    ],
)
def test_is_newer(candidate, current, expected):
    assert updater.is_newer(candidate, current) == expected


# --------------------------------------------------------------------------- #
#  Троттлинг и глушилка
# --------------------------------------------------------------------------- #
def test_auto_check_due_empty_settings():
    assert updater.auto_check_due({}) is True


def test_auto_check_due_fresh_timestamp():
    settings = {updater.SETTINGS_KEY_TS: 1_000_000.0}
    assert updater.auto_check_due(settings, now=1_000_000.0 + 60) is False


def test_auto_check_due_stale_timestamp():
    settings = {updater.SETTINGS_KEY_TS: 1_000_000.0}
    assert updater.auto_check_due(
        settings, now=1_000_000.0 + updater.AUTO_CHECK_INTERVAL + 1) is True


def test_auto_check_due_broken_timestamp_value():
    # Битое значение (строка) не роняет проверку — трактуется как «не было».
    assert updater.auto_check_due({updater.SETTINGS_KEY_TS: "брак"}) is True


def test_mark_checked_writes_timestamp():
    settings: dict = {}
    updater.mark_checked(settings)
    assert isinstance(settings[updater.SETTINGS_KEY_TS], float)


def test_auto_check_enabled_default_on():
    assert updater.auto_check_enabled({}) is True
    assert updater.auto_check_enabled({updater.SETTINGS_KEY_AUTO: False}) is False


def test_check_enabled_respects_env(monkeypatch):
    monkeypatch.setenv(updater.DISABLE_ENV, "1")
    assert updater.check_enabled() is False
    monkeypatch.delenv(updater.DISABLE_ENV)
    assert updater.check_enabled() is True


# --------------------------------------------------------------------------- #
#  Разбор ответа GitHub
# --------------------------------------------------------------------------- #
def _release_payload(**overrides):
    payload = {
        "tag_name": "v2.16.0",
        "name": "EW.DocHub 2.16.0",
        "html_url": "https://github.com/sutsko89/DocHub/releases/tag/v2.16.0",
        "body": "Что нового",
        "assets": [
            {"name": "EW.DocHub-2.16.0-setup.exe",
             "browser_download_url": "https://github.com/sutsko89/DocHub/releases/download/v2.16.0/EW.DocHub-2.16.0-setup.exe"},
            {"name": "SHA256SUMS.txt",
             "browser_download_url": "https://example.com/SHA256SUMS.txt"},
        ],
    }
    payload.update(overrides)
    return payload


def test_parse_release_payload_full():
    release = updater.parse_release_payload(_release_payload())
    assert release["tag"] == "v2.16.0"
    assert release["version"] == (2, 16, 0)
    assert release["version_str"] == "2.16.0"
    assert release["name"] == "EW.DocHub 2.16.0"
    assert release["url"].endswith("/tag/v2.16.0")
    assert release["installer_url"].endswith("-setup.exe")
    assert release["notes"] == "Что нового"


def test_parse_release_payload_draft_is_skipped():
    assert updater.parse_release_payload(_release_payload(draft=True)) is None


def test_parse_release_payload_no_tag_is_none():
    assert updater.parse_release_payload({"tag_name": ""}) is None
    assert updater.parse_release_payload(None) is None
    assert updater.parse_release_payload("строка") is None


def test_parse_release_payload_without_assets():
    release = updater.parse_release_payload(
        _release_payload(assets=[], html_url=""))
    assert release["installer_url"] == ""
    assert release["url"] == updater.PAGE_URL  # fallback на страницу релизов


# --------------------------------------------------------------------------- #
#  check_for_update: сеть подменяется целиком
# --------------------------------------------------------------------------- #
def test_check_for_update_found(monkeypatch):
    monkeypatch.setattr(
        updater, "fetch_latest_release",
        lambda timeout=updater.TIMEOUT: updater.parse_release_payload(
            _release_payload()))
    result = updater.check_for_update("2.15.0")
    assert result["status"] == "update"
    assert "2.16.0" in result["message"]
    assert result["release"]["tag"] == "v2.16.0"


def test_check_for_update_latest(monkeypatch):
    monkeypatch.setattr(
        updater, "fetch_latest_release",
        lambda timeout=updater.TIMEOUT: updater.parse_release_payload(
            _release_payload(tag_name="v2.15.0")))
    result = updater.check_for_update("2.15.0")
    assert result["status"] == "latest"


def test_check_for_update_http_error_is_human(monkeypatch):
    def boom(timeout=updater.TIMEOUT):
        raise urllib.error.HTTPError(
            updater.RELEASES_API_URL, 403, "rate limit", {}, None)
    monkeypatch.setattr(updater, "fetch_latest_release", boom)
    result = updater.check_for_update("2.15.0")
    assert result["status"] == "error"
    assert "частот" in result["message"] or "ограничил" in result["message"]


def test_check_for_update_network_error_is_human(monkeypatch):
    def boom(timeout=updater.TIMEOUT):
        raise urllib.error.URLError("connection refused")
    monkeypatch.setattr(updater, "fetch_latest_release", boom)
    result = updater.check_for_update("2.15.0")
    assert result["status"] == "error"
    assert "соединени" in result["message"].lower()


def test_check_for_update_timeout_is_human(monkeypatch):
    def boom(timeout=updater.TIMEOUT):
        raise TimeoutError()
    monkeypatch.setattr(updater, "fetch_latest_release", boom)
    result = updater.check_for_update("2.15.0")
    assert result["status"] == "error"
    assert "не отвечает" in result["message"]


def test_check_for_update_unparseable_response(monkeypatch):
    monkeypatch.setattr(updater, "fetch_latest_release", lambda timeout=0: None)
    result = updater.check_for_update("2.15.0")
    assert result["status"] == "error"


def test_human_error_404_mentions_missing_releases():
    message = updater.human_error(
        urllib.error.HTTPError("x", 404, "not found", {}, None))
    assert "не опубликованы" in message

def test_parse_release_payload_extracts_sums_and_installer_name():
    payload = {
        "tag_name": "v2.18.0", "name": "EW.DocHub 2.18.0", "draft": False,
        "html_url": "https://github.com/sutsko89/DocHub/releases/tag/v2.18.0",
        "assets": [
            {"name": "EW.DocHub-2.18.0-setup.exe",
             "browser_download_url": "https://github.com/x/EW.DocHub-2.18.0-setup.exe"},
            {"name": "SHA256SUMS.txt",
             "browser_download_url": "https://github.com/x/SHA256SUMS.txt"},
        ],
    }
    release = updater.parse_release_payload(payload)
    assert release["installer_url"].endswith("-setup.exe")
    assert release["sums_url"].endswith("SHA256SUMS.txt")
    assert release["installer_name"] == "EW.DocHub-2.18.0-setup.exe"

class _FakeResponse:
    """Duck-typed ответ urlopen: отдаёт payload порциями с заголовками."""

    def __init__(self, payload: bytes = b"", headers=None, huge=False):
        self._payload = payload
        self._pos = 0
        self.headers = headers or {}
        self._huge = huge

    def read(self, size=-1):
        if self._huge:
            return b"z" * (size if size and size > 0 else 4096)
        if self._pos >= len(self._payload):
            return b""
        chunk = self._payload[self._pos:self._pos + size] if size and size > 0 \
            else self._payload[self._pos:]
        self._pos += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


SETUP_URL = (
    "https://github.com/sutsko89/DocHub/releases/download/"
    "v2.22.0/EW.DocHub-2.22.0-setup.exe"
)


def test_download_file_streams_and_reports_progress(tmp_path, monkeypatch):
    import urllib.request

    payload = b"x" * 5000
    opened: list[str] = []

    def fake_urlopen(request, timeout=None):
        opened.append(request.full_url)
        return _FakeResponse(payload, headers={"Content-Length": "5000"})

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    dest = tmp_path / "out.bin"
    progress: list = []

    result = updater.download_file(
        SETUP_URL, str(dest), progress_cb=lambda d, t: progress.append((d, t)),
    )

    assert result == str(dest)
    assert dest.read_bytes() == payload
    assert opened == [SETUP_URL], "запрос ушёл на allowlist-хост"
    assert progress[0] == (0, 5000), "первый отчёт — ноль из известного размера"
    assert progress[-1] == (5000, 5000)


def test_download_file_cancelled_leaves_no_output(tmp_path, monkeypatch):
    import threading
    import urllib.request

    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda request, timeout=None: _FakeResponse(b"y" * 100000),
    )
    dest = tmp_path / "out.bin"
    cancel = threading.Event()

    def cancel_at(done, total):
        cancel.set()  # отменяемся на первом же отчёте

    try:
        updater.download_file(
            SETUP_URL, str(dest), progress_cb=cancel_at, cancel_event=cancel,
        )
        cancelled = False
    except updater.DownloadCancelled:
        cancelled = True
    assert cancelled
    assert not dest.exists(), "после отмены целевого файла нет"
    assert not (dest.with_suffix(dest.suffix + ".part")).exists()


# --------------------------------------------------------------------------- #
#  SEC-1 (D11): allowlist хостов и лимит размера
# --------------------------------------------------------------------------- #
def test_is_allowed_download_url_matrix():
    assert updater.is_allowed_download_url(SETUP_URL), "github.com разрешён"
    assert updater.is_allowed_download_url(
        "https://objects.githubusercontent.com/asset/exe"
    ), "хост раздачи ассетов разрешён"
    assert updater.is_allowed_download_url(
        "https://API.GitHub.com/repos/x/releases/latest"
    ), "регистр хоста не важен"
    assert not updater.is_allowed_download_url(
        "https://evil.example.com/setup.exe"
    ), "чужой хост отклонён"
    assert not updater.is_allowed_download_url(
        "http://github.com/setup.exe"
    ), "не-https отклонён"
    assert not updater.is_allowed_download_url(
        "file:///C:/Windows/System32/cmd.exe"
    ), "локальная схема отклонена"
    assert not updater.is_allowed_download_url("")
    assert not updater.is_allowed_download_url("не URL")


def test_download_foreign_host_rejected_without_request(monkeypatch, tmp_path):
    import urllib.request

    def fake_urlopen(request, timeout=None):
        raise AssertionError("сетевой запрос не должен выполняться")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(updater.DownloadNotAllowed):
        updater.download_file(
            "https://evil.example.com/EW.DocHub-setup.exe",
            str(tmp_path / "x.exe"),
        )
    with pytest.raises(updater.DownloadNotAllowed):
        updater.fetch_text("https://evil.example.com/sha256sums.txt")


def test_human_error_explains_allowlist_rejection():
    exc = updater.DownloadNotAllowed("Скачивание разрешено только с хостов GitHub")
    assert "GitHub" in updater.human_error(exc), "пользователю видна причина"


def test_download_size_limit_aborts_by_content_length(monkeypatch, tmp_path):
    import urllib.request

    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda request, timeout=None: _FakeResponse(
            b"", headers={"Content-Length": str(updater.MAX_DOWNLOAD_BYTES + 1)},
        ),
    )
    dest = tmp_path / "big.exe"
    with pytest.raises(updater.DownloadNotAllowed):
        updater.download_file(SETUP_URL, str(dest))
    assert not dest.exists() and not (tmp_path / "big.exe.part").exists()


def test_download_size_limit_aborts_midstream(monkeypatch, tmp_path):
    """Сервер без честного Content-Length: лимит ловится по счёту порций."""
    import urllib.request

    monkeypatch.setattr(updater, "CHUNK_SIZE", 64)
    monkeypatch.setattr(updater, "MAX_DOWNLOAD_BYTES", 128)
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda request, timeout=None: _FakeResponse(huge=True),
    )
    dest = tmp_path / "endless.exe"
    with pytest.raises(updater.DownloadNotAllowed):
        updater.download_file(SETUP_URL, str(dest))
    assert not dest.exists(), "усечённый файл не попадает в целевое имя"


def test_fetch_text_limit_rejects_oversized_sums(monkeypatch):
    import urllib.request

    monkeypatch.setattr(updater, "MAX_TEXT_BYTES", 100)
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda request, timeout=None: _FakeResponse(b"a" * 201),
    )
    with pytest.raises(updater.DownloadNotAllowed):
        updater.fetch_text(
            "https://github.com/sutsko89/DocHub/releases/download/sha256sums.txt"
        )


def test_fetch_text_passes_within_limit(monkeypatch):
    import urllib.request

    sums = b"{" * 0 + ("abc" * 20).encode()
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda request, timeout=None: _FakeResponse(sums),
    )
    assert updater.fetch_text(
        "https://github.com/sutsko89/DocHub/releases/download/sha256sums.txt"
    ) == sums.decode()


def test_match_sums_line_formats():
    sums = "abc123…  no\n"
    digest = "a" * 64
    text = f"{digest}  EW.DocHub-2.18.0-setup.exe\n{ 'b'*64 } *EW.DocHub-old-setup.exe\n"
    assert updater.match_sums_line(text, "EW.DocHub-2.18.0-setup.exe") == digest
    assert updater.match_sums_line(text, "ew.dochub-2.18.0-setup.exe") == digest
    assert updater.match_sums_line(text, "missing.exe") == ""
    assert updater.match_sums_line(text, "") == ""
    assert updater.match_sums_line("badhash  x.exe", "x.exe") == "", "нечестный хеш отброшен"


def test_verify_sha256(tmp_path):
    import hashlib

    data = b"EW.DocHub setup payload"
    path = tmp_path / "setup.exe"
    path.write_bytes(data)
    assert updater.verify_sha256(str(path), hashlib.sha256(data).hexdigest())
    assert not updater.verify_sha256(str(path), "0" * 64)
    assert not updater.verify_sha256(str(path), "")

def test_parse_installer_name_matrix():
    """Имя ассета → флейвор: Qt-суффикс длиннее Tk, проверяется первым."""
    assert updater.parse_installer_name("EW.DocHub-2.29.0-setup.exe") == "tk"
    assert updater.parse_installer_name("EW.DocHub-2.29.0-qt-setup.exe") == "qt"
    assert updater.parse_installer_name(
        "ew.docHub-2.29.0-QT-SETUP.exe".lower()) == "qt"
    assert updater.parse_installer_name("SHA256SUMS.txt") is None
    assert updater.parse_installer_name("EW.DocHub-2.29.0.zip") is None
    assert updater.parse_installer_name("") is None
    assert updater.parse_installer_name(None) is None


def test_parse_release_payload_collects_both_flavors():
    """Оба ассета в одном релизе: карта installers полная, Tk-контракты целы."""
    release = updater.parse_release_payload({
        "tag_name": "v2.29.0",
        "html_url": "https://github.com/x/tag/v2.29.0",
        "assets": [
            {"name": "EW.DocHub-2.29.0-setup.exe",
             "browser_download_url": "https://github.com/x/EW.DocHub-2.29.0-setup.exe"},
            {"name": "EW.DocHub-2.29.0-qt-setup.exe",
             "browser_download_url": "https://github.com/x/EW.DocHub-2.29.0-qt-setup.exe"},
            {"name": "SHA256SUMS.txt",
             "browser_download_url": "https://github.com/x/SHA256SUMS.txt"},
        ],
    })
    assert set(release["installers"]) == {"tk", "qt"}
    assert release["installers"]["qt"]["name"] == "EW.DocHub-2.29.0-qt-setup.exe"
    # Контракт 2.18.0: installer_url/installer_name — Tk-ассет (Tk-контроллер).
    assert release["installer_url"].endswith("EW.DocHub-2.29.0-setup.exe")
    assert release["installer_name"] == "EW.DocHub-2.29.0-setup.exe"
    assert release["sums_url"].endswith("SHA256SUMS.txt")


def test_parse_release_payload_qt_only_release_tk_gets_empty():
    """Релиз только с Qt-ассетом: Tk-поле пусто — Tk-сборка идёт на страницу."""
    release = updater.parse_release_payload({
        "tag_name": "v2.29.0",
        "assets": [
            {"name": "EW.DocHub-2.29.0-qt-setup.exe",
             "browser_download_url": "https://github.com/x/EW.DocHub-2.29.0-qt-setup.exe"},
        ],
    })
    assert release["installer_url"] == "" and release["installer_name"] == ""
    assert set(release["installers"]) == {"qt"}


def test_installer_asset_for_flavor_returns_own_asset():
    release = updater.parse_release_payload({
        "tag_name": "v2.29.0",
        "assets": [
            {"name": "EW.DocHub-2.29.0-setup.exe",
             "browser_download_url": "https://github.com/x/EW.DocHub-2.29.0-setup.exe"},
            {"name": "EW.DocHub-2.29.0-qt-setup.exe",
             "browser_download_url": "https://github.com/x/EW.DocHub-2.29.0-qt-setup.exe"},
        ],
    })
    assert updater.installer_asset_for_flavor(release, "qt")["url"] \
        .endswith("EW.DocHub-2.29.0-qt-setup.exe")
    assert updater.installer_asset_for_flavor(release, "tk")["url"] \
        .endswith("EW.DocHub-2.29.0-setup.exe")


def test_installer_asset_for_flavor_never_returns_foreign():
    """Критерий M7: чужой флейвор не скачивается.

    Qt-сборка при отсутствии Qt-ассета получает пустой словарь
    (диалог «установщик ещё не выложен»), а НЕ Tk-установщик; и наоборот.
    """
    qt_only = updater.parse_release_payload({
        "tag_name": "v2.29.0",
        "assets": [{"name": "EW.DocHub-2.29.0-qt-setup.exe",
                    "browser_download_url": "https://github.com/x/qt-setup.exe"}],
    })
    assert updater.installer_asset_for_flavor(qt_only, "qt") != {}
    assert updater.installer_asset_for_flavor(qt_only, "tk") == {}
    tk_only = updater.parse_release_payload({
        "tag_name": "v2.28.2",
        "assets": [{"name": "EW.DocHub-2.28.2-setup.exe",
                    "browser_download_url": "https://github.com/x/tk-setup.exe"}],
    })
    assert updater.installer_asset_for_flavor(tk_only, "tk") != {}
    assert updater.installer_asset_for_flavor(tk_only, "qt") == {}


def test_installer_asset_for_flavor_bad_input_is_empty():
    """Сломанный/неполный релиз — пустой результат, не исключение."""
    assert updater.installer_asset_for_flavor({}, "qt") == {}
    assert updater.installer_asset_for_flavor(None, "qt") == {}
    assert updater.installer_asset_for_flavor({"installers": "мусор"}, "qt") == {}
    assert updater.installer_asset_for_flavor({"installers": {"qt": {}}}, "qt") == {}
    assert updater.installer_asset_for_flavor(
        {"installers": {"qt": {"url": "", "name": "x"}}}, "qt") == {}


def test_match_sums_line_finds_flavor_asset_by_name():
    """SHA256SUMS.txt перечисляет оба ассета — выбор по точному имени файла.

    Формат файла не меняется (запрет 4): match_sums_line ищет строку по
    имени, флейвор-выбор делается на уровне ассета релиза.
    """
    sums = (
        f"{'a' * 64}  EW.DocHub-2.29.0-setup.exe\n"
        f"{'b' * 64}  EW.DocHub-2.29.0-qt-setup.exe\n"
    )
    assert updater.match_sums_line(
        sums, "EW.DocHub-2.29.0-qt-setup.exe") == "b" * 64
    assert updater.match_sums_line(
        sums, "ew.docHub-2.29.0-qt-setup.exe") == "b" * 64
    assert updater.match_sums_line(
        sums, "EW.DocHub-2.29.0-setup.exe") == "a" * 64
    assert updater.match_sums_line(
        sums, "EW.DocHub-2.30.0-qt-setup.exe") == ""


# --------------------------------------------------------------------------- #
#  run_installer_command: платформа и файл проверяются до запуска
#  (пост-M8: перенацелено с updater_controller на GUI-free updater)
# --------------------------------------------------------------------------- #
def test_run_installer_command_requires_windows(tmp_path, monkeypatch):
    path = tmp_path / "setup.exe"
    path.write_bytes(b"MZ")
    # M7: проверка платформы переехала вместе с функцией в updater.py —
    # цель подмены следует за реализацией (контракт «вне Windows отказ»).
    monkeypatch.setattr(updater.sys, "platform", "linux")
    try:
        updater.run_installer_command(str(path))
        raised = None
    except OSError as exc:
        raised = exc
    assert raised is not None, "вне Windows установщик не запускается"


def test_run_installer_command_missing_file(tmp_path):
    try:
        updater.run_installer_command(str(tmp_path / "nope.exe"))
        raised = None
    except FileNotFoundError:
        raised = True
    assert raised, "отсутствующий установщик обнаруживается"
