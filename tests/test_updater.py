"""Unit tests for GitHub Releases OTA updater, changelog formatting, SHA-256 verification, and self-swap."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import threading
import pytest

from kindle_cleaner.updater import (
    UpdateError,
    UpdateInfo,
    apply_downloaded_update_and_restart,
    check_for_update,
    check_for_update_status,
    cleanup_old_executables,
    download_and_verify_update,
    format_changelog_text,
    is_newer_version,
    parse_version_tuple,
)


def test_version_parsing_and_comparison() -> None:
    assert parse_version_tuple("v1.2.3") == (1, 2, 3)
    assert parse_version_tuple("1.0") == (1, 0)
    assert is_newer_version("1.0.1", "1.0.0") is True
    assert is_newer_version("v1.2", "1.1.9") is True
    assert is_newer_version("1.0.0", "1.0") is False
    assert is_newer_version("0.9.9", "1.0.0") is False


def test_format_changelog_text_strips_sha_and_markdown() -> None:
    raw = (
        "### Что нового\r\n"
        "- Добавлены **автообновления** с просмотром изменений\r\n"
        "* Исправлена кнопка `Показать в папке`\r\n\r\n"
        "SHA256: 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef\n"
    )
    cleaned = format_changelog_text(raw)
    assert "SHA256" not in cleaned
    assert "###" not in cleaned
    assert "**" not in cleaned
    assert "Что нового" in cleaned
    assert "— Добавлены автообновления с просмотром изменений" in cleaned
    assert "— Исправлена кнопка Показать в папке" in cleaned


def test_check_for_update_parses_release_and_digest(monkeypatch) -> None:
    fake_sha = "a" * 64
    payload = {
        "tag_name": "v1.1.0",
        "draft": False,
        "prerelease": False,
        "html_url": "https://github.com/max1340/KindeCleaner/releases/tag/v1.1.0",
        "body": "### Что нового\n- Быстрее чистка PDF\n\nSHA256: " + fake_sha,
        "assets": [
            {
                "name": "KindleCleaner.exe",
                "size": 27000000,
                "digest": f"sha256:{fake_sha}",
                "browser_download_url": "https://github.com/max1340/KindeCleaner/releases/download/v1.1.0/KindleCleaner.exe",
            }
        ],
    }

    class _FakeResp:
        def __init__(self, body_bytes: bytes) -> None:
            self._bio = io.BytesIO(body_bytes)

        def read(self, n: int = -1) -> bytes:
            return self._bio.read(n)

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            pass

    monkeypatch.setattr(
        "kindle_cleaner.updater.urllib.request.urlopen",
        lambda _req, timeout=4.0: _FakeResp(json.dumps(payload).encode("utf-8")),
    )

    info = check_for_update(current_version="1.0.0")
    assert info is not None
    assert info.version == "1.1.0"
    assert info.sha256 == fake_sha
    assert "Быстрее чистка PDF" in info.changelog
    assert "SHA256" not in info.changelog
    assert info.download_url.endswith("/KindleCleaner.exe")

    # Already on 1.1.0 -> returns None / up_to_date
    status, same = check_for_update_status(current_version="1.1.0")
    assert status == "up_to_date"
    assert same is None

    # Network failure -> returns ('error', None) cleanly
    def _fail(_req, timeout=4.0):
        raise OSError("offline")

    monkeypatch.setattr("kindle_cleaner.updater.urllib.request.urlopen", _fail)
    err_status, err_info = check_for_update_status(current_version="1.0.0")
    assert err_status == "error"
    assert err_info is None
    assert check_for_update(current_version="1.0.0") is None


def test_download_and_verify_update_pe_sha256_and_cancel(tmp_path: Path, monkeypatch) -> None:
    good_bytes = b"MZ" + b"\x90" * 1024
    good_sha = hashlib.sha256(good_bytes).hexdigest()

    class _FakeStreamResp:
        def __init__(self, content: bytes) -> None:
            self._bio = io.BytesIO(content)
            self.headers = {"Content-Length": str(len(content))}

        def read(self, n: int = -1) -> bytes:
            return self._bio.read(n)

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            pass

    info = UpdateInfo(
        version="1.1.0",
        tag_name="v1.1.0",
        changelog="Новое",
        download_url="https://example.com/KindleCleaner.exe",
        asset_name="KindleCleaner.exe",
        asset_size=len(good_bytes),
        sha256=good_sha,
        html_url="https://example.com/release",
    )

    # 1. Valid MZ payload matching SHA-256 succeeds and reports progress
    monkeypatch.setattr(
        "kindle_cleaner.updater.urllib.request.urlopen",
        lambda _req, timeout=30.0: _FakeStreamResp(good_bytes),
    )
    progress_seen: list[tuple[int, int]] = []
    dest = tmp_path / "KindleCleaner.exe.download"
    out = download_and_verify_update(
        info,
        dest,
        progress_cb=lambda d, t: progress_seen.append((d, t)),
        min_valid_bytes=128,
    )
    assert out == dest
    assert dest.read_bytes() == good_bytes
    assert progress_seen[-1] == (len(good_bytes), len(good_bytes))

    # 2. HTML page instead of MZ executable is rejected & cleaned up
    html_bytes = b"<html>Quota exceeded</html>" * 20
    html_info = UpdateInfo(
        version="1.1.0",
        tag_name="v1.1.0",
        changelog="Новое",
        download_url="https://example.com/KindleCleaner.exe",
        asset_name="KindleCleaner.exe",
        asset_size=len(html_bytes),
        sha256=hashlib.sha256(html_bytes).hexdigest(),
        html_url="https://example.com/release",
    )
    monkeypatch.setattr(
        "kindle_cleaner.updater.urllib.request.urlopen",
        lambda _req, timeout=30.0: _FakeStreamResp(html_bytes),
    )
    bad_dest = tmp_path / "bad_html.download"
    with pytest.raises(UpdateError):
        download_and_verify_update(html_info, bad_dest, min_valid_bytes=64)
    assert not bad_dest.exists()

    # 3. SHA-256 mismatch is rejected & cleaned up
    wrong_sha_info = UpdateInfo(
        version="1.1.0",
        tag_name="v1.1.0",
        changelog="Новое",
        download_url="https://example.com/KindleCleaner.exe",
        asset_name="KindleCleaner.exe",
        asset_size=len(good_bytes),
        sha256="f" * 64,
        html_url="https://example.com/release",
    )
    monkeypatch.setattr(
        "kindle_cleaner.updater.urllib.request.urlopen",
        lambda _req, timeout=30.0: _FakeStreamResp(good_bytes),
    )
    with pytest.raises(UpdateError):
        download_and_verify_update(wrong_sha_info, bad_dest, min_valid_bytes=128)
    assert not bad_dest.exists()

    # 4. Cancellation removes partial file
    ev = threading.Event()
    ev.set()
    with pytest.raises(UpdateError):
        download_and_verify_update(info, bad_dest, cancel_event=ev, min_valid_bytes=128)
    assert not bad_dest.exists()


def test_apply_downloaded_update_and_cleanup_old(tmp_path: Path, monkeypatch) -> None:
    exe = tmp_path / "FakeApp.exe"
    dl = tmp_path / "FakeApp.exe.download"
    exe.write_bytes(b"OLD_EXE")
    dl.write_bytes(b"NEW_EXE")

    monkeypatch.setenv("_MEIPASS2", r"C:\Temp\_MEI12345")
    monkeypatch.setenv("_PYI_ARCHIVE_FILE", r"C:\Temp\old.exe")

    popen_calls: list[dict] = []

    def _fake_popen(cmd, **kwargs):
        popen_calls.append({"cmd": cmd, "kwargs": kwargs})

    monkeypatch.setattr("kindle_cleaner.updater.subprocess.Popen", _fake_popen)

    apply_downloaded_update_and_restart(dl, current_exe=exe)

    assert exe.read_bytes() == b"NEW_EXE"
    assert not dl.exists()
    old_backup = tmp_path / "FakeApp.exe.old"
    assert old_backup.read_bytes() == b"OLD_EXE"

    assert len(popen_calls) == 1
    assert popen_calls[0]["cmd"] == [str(exe)]
    spawned_env = popen_calls[0]["kwargs"]["env"]
    assert "_MEIPASS2" not in spawned_env
    assert "_PYI_ARCHIVE_FILE" not in spawned_env

    cleanup_old_executables(exe)
    assert not old_backup.exists()
