"""Tests for automatic Calibre download, SHA-256 verification, and elevated silent MSI install."""

from __future__ import annotations

import hashlib
import io
import json
import threading
import urllib.error
from pathlib import Path

import pytest

from kindle_cleaner import calibre, calibre_installer
from kindle_cleaner.i18n import t


class _FakeHttpResponse(io.BytesIO):
    def __init__(self, payload: bytes, headers: dict[str, str] | None = None) -> None:
        super().__init__(payload)
        self.headers = headers or {"Content-Length": str(len(payload))}

    def __enter__(self):
        return self

    def __exit__(self, *args) -> None:
        self.close()


def test_resolve_calibre_msi_asset_parses_github_and_fallback(monkeypatch) -> None:
    sample_digest = "a" * 64
    payload = {
        "tag_name": "v9.19.0",
        "assets": [
            {
                "name": "calibre-9.19.0.dmg",
                "size": 400_000_000,
                "browser_download_url": "https://example.invalid/calibre.dmg",
            },
            {
                "name": "calibre-64bit-9.19.0.msi",
                "size": 291_713_024,
                "digest": f"sha256:{sample_digest}",
                "browser_download_url": "https://example.invalid/calibre-64bit-9.19.0.msi",
            },
        ],
    }
    monkeypatch.setattr(
        calibre_installer.urllib.request,
        "urlopen",
        lambda _req, timeout=8.0: _FakeHttpResponse(json.dumps(payload).encode("utf-8")),
    )
    asset = calibre_installer.resolve_calibre_msi_asset()
    assert asset.version == "9.19.0"
    assert asset.asset_name == "calibre-64bit-9.19.0.msi"
    assert asset.size == 291_713_024
    assert asset.sha256 == sample_digest
    assert asset.download_url.endswith("calibre-64bit-9.19.0.msi")

    def _raise_url(*_args, **_kwargs):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(calibre_installer.urllib.request, "urlopen", _raise_url)
    fallback = calibre_installer.resolve_calibre_msi_asset()
    assert fallback.download_url == calibre_installer.CALIBRE_FALLBACK_MSI_URL
    assert fallback.sha256 is None


def test_download_calibre_msi_verifies_magic_sha256_and_reuses_cache(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(calibre_installer, "_MIN_MSI_BYTES", 16)
    payload = calibre_installer.MSI_MAGIC + b"calibre-msi-binary-content-123456"
    expected_sha = hashlib.sha256(payload).hexdigest()
    asset = calibre_installer.CalibreReleaseAsset(
        version="9.19.0",
        asset_name="calibre-64bit-9.19.0.msi",
        download_url="https://example.invalid/calibre.msi",
        size=len(payload),
        sha256=expected_sha,
    )

    progress_events: list[tuple[int, int]] = []
    monkeypatch.setattr(
        calibre_installer.urllib.request,
        "urlopen",
        lambda _req, timeout=30.0: _FakeHttpResponse(payload),
    )
    dest = tmp_path / "calibre.msi"
    result = calibre_installer.download_calibre_msi(
        asset,
        dest,
        progress_cb=lambda done, total: progress_events.append((done, total)),
    )
    assert result == dest
    assert dest.read_bytes() == payload
    assert progress_events[-1] == (len(payload), len(payload))

    # Second call with same valid file in cache must skip HTTP download completely
    def _fail_if_called(*_args, **_kwargs):
        raise AssertionError("HTTP download should not run when verified MSI cache exists")

    monkeypatch.setattr(calibre_installer.urllib.request, "urlopen", _fail_if_called)
    cache_events: list[tuple[int, int]] = []
    result_cached = calibre_installer.download_calibre_msi(
        asset,
        dest,
        progress_cb=lambda done, total: cache_events.append((done, total)),
    )
    assert result_cached == dest
    assert cache_events == [(len(payload), len(payload))]


def test_download_calibre_msi_rejects_html_bad_hash_and_cancel(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(calibre_installer, "_MIN_MSI_BYTES", 16)

    # 1. HTML captive portal / 404 page
    html_payload = b"<html><body>Not found</body></html>"
    asset_no_hash = calibre_installer.CalibreReleaseAsset(
        version="",
        asset_name="calibre.msi",
        download_url="https://example.invalid/calibre.msi",
        size=len(html_payload),
        sha256=None,
    )
    monkeypatch.setattr(
        calibre_installer.urllib.request,
        "urlopen",
        lambda _req, timeout=30.0: _FakeHttpResponse(html_payload),
    )
    dest = tmp_path / "bad.msi"
    with pytest.raises(calibre_installer.CalibreInstallError) as exc_html:
        calibre_installer.download_calibre_msi(asset_no_hash, dest)
    assert exc_html.value.cancelled is False
    assert exc_html.value.user_message == t("err_calibre_corrupt", "ru")
    assert not dest.exists()
    assert not dest.with_name("bad.msi.part").exists()

    # 2. Bad SHA-256
    valid_magic = calibre_installer.MSI_MAGIC + b"payload-with-mismatching-hash"
    asset_bad_hash = calibre_installer.CalibreReleaseAsset(
        version="9.19.0",
        asset_name="calibre.msi",
        download_url="https://example.invalid/calibre.msi",
        size=len(valid_magic),
        sha256="f" * 64,
    )
    monkeypatch.setattr(
        calibre_installer.urllib.request,
        "urlopen",
        lambda _req, timeout=30.0: _FakeHttpResponse(valid_magic),
    )
    with pytest.raises(calibre_installer.CalibreInstallError) as exc_hash:
        calibre_installer.download_calibre_msi(asset_bad_hash, dest)
    assert exc_hash.value.user_message == t("err_calibre_corrupt", "ru")
    assert not dest.exists()
    assert not dest.with_name("bad.msi.part").exists()

    # 3. Cancellation
    cancel_evt = threading.Event()
    cancel_evt.set()
    with pytest.raises(calibre_installer.CalibreInstallError) as exc_cancel:
        calibre_installer.download_calibre_msi(asset_bad_hash, dest, cancel_event=cancel_evt)
    assert exc_cancel.value.cancelled is True
    assert not dest.with_name("bad.msi.part").exists()


def test_run_msi_installer_elevated_exit_codes_and_uac_cancel(monkeypatch, tmp_path: Path) -> None:
    msi = tmp_path / "calibre.msi"
    msi.write_bytes(calibre_installer.MSI_MAGIC + b"data")

    monkeypatch.setattr(calibre_installer, "_launch_and_wait_elevated_msi", lambda _p: (True, 0, 0))
    assert calibre_installer.run_msi_installer_elevated(msi) == 0

    monkeypatch.setattr(calibre_installer, "_launch_and_wait_elevated_msi", lambda _p: (True, 0, 3010))
    assert calibre_installer.run_msi_installer_elevated(msi) == 3010

    monkeypatch.setattr(calibre_installer, "_launch_and_wait_elevated_msi", lambda _p: (False, 1223, -1))
    with pytest.raises(calibre_installer.CalibreInstallError) as exc_uac:
        calibre_installer.run_msi_installer_elevated(msi)
    assert exc_uac.value.cancelled is True
    assert exc_uac.value.user_message == t("err_calibre_uac_cancelled", "ru")

    monkeypatch.setattr(calibre_installer, "_launch_and_wait_elevated_msi", lambda _p: (True, 0, 1618))
    with pytest.raises(calibre_installer.CalibreInstallError) as exc_busy:
        calibre_installer.run_msi_installer_elevated(msi)
    assert exc_busy.value.user_message == t("err_calibre_msi_busy", "ru")

    monkeypatch.setattr(calibre_installer, "_launch_and_wait_elevated_msi", lambda _p: (True, 0, 1603))
    with pytest.raises(calibre_installer.CalibreInstallError) as exc_fail:
        calibre_installer.run_msi_installer_elevated(msi)
    assert exc_fail.value.user_message == t("err_calibre_install_failed", "ru")


def test_install_calibre_automatically_cache_retry_and_cleanup(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(calibre_installer, "_MIN_MSI_BYTES", 16)
    monkeypatch.setattr(calibre_installer.tempfile, "tempdir", str(tmp_path))

    payload = calibre_installer.MSI_MAGIC + b"simulated-calibre-installer"
    sha = hashlib.sha256(payload).hexdigest()
    asset = calibre_installer.CalibreReleaseAsset(
        version="9.19.0",
        asset_name="calibre-64bit-9.19.0.msi",
        download_url="https://example.invalid/calibre.msi",
        size=len(payload),
        sha256=sha,
    )
    monkeypatch.setattr(calibre_installer, "resolve_calibre_msi_asset", lambda: asset)
    monkeypatch.setattr(
        calibre_installer.urllib.request,
        "urlopen",
        lambda _req, timeout=30.0: _FakeHttpResponse(payload),
    )

    # First attempt: user clicks No in UAC -> MSI remains cached on disk
    monkeypatch.setattr(calibre_installer, "_launch_and_wait_elevated_msi", lambda _p: (False, 1223, -1))
    with pytest.raises(calibre_installer.CalibreInstallError) as exc_uac:
        calibre_installer.install_calibre_automatically()
    assert exc_uac.value.cancelled is True
    cached_msi = tmp_path / "KindleCleaner_calibre_64bit_9.19.0.msi"
    assert cached_msi.is_file()

    # Second attempt: skip HTTP download using cached MSI, install succeeds, cache gets cleaned
    monkeypatch.setattr(
        calibre_installer.urllib.request,
        "urlopen",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Must reuse cached MSI")),
    )
    monkeypatch.setattr(calibre_installer, "_launch_and_wait_elevated_msi", lambda _p: (True, 0, 0))
    fake_exe = tmp_path / "Calibre2" / "ebook-convert.exe"
    fake_exe.parent.mkdir(parents=True)
    fake_exe.write_text("exe", encoding="utf-8")
    monkeypatch.setattr(calibre_installer, "find_ebook_convert", lambda: fake_exe)

    stages: list[str] = []
    installed = calibre_installer.install_calibre_automatically(stage_cb=lambda s, _d, _t: stages.append(s))
    assert installed == fake_exe
    assert stages[0] == "preparing"
    assert "downloading" in stages
    assert stages[-1] == "installing"
    assert not cached_msi.exists()


def test_find_ebook_convert_checks_per_user_and_portable_dirs(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(calibre.shutil, "which", lambda _name: None)
    monkeypatch.setattr(calibre, "_registry_calibre_candidates", lambda: [])
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "no_pf64"))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "no_pf86"))

    portable_exe = tmp_path / "localapp" / "KindleCleaner" / "Calibre Portable" / "Calibre" / "ebook-convert.exe"
    portable_exe.parent.mkdir(parents=True)
    portable_exe.write_text("exe", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localapp"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "no_userprofile"))

    assert calibre.find_ebook_convert(app_dir=tmp_path / "empty_app_dir") == portable_exe
