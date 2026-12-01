"""Automatic 64-bit Windows Calibre MSI download and elevated silent installation."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from kindle_cleaner import APP_VERSION
from kindle_cleaner.calibre import find_ebook_convert
from kindle_cleaner.i18n import t
from kindle_cleaner.logging_setup import get_logger

logger = get_logger()

CALIBRE_GITHUB_LATEST_API = "https://api.github.com/repos/kovidgoyal/calibre/releases/latest"
CALIBRE_FALLBACK_MSI_URL = "https://calibre-ebook.com/dist/win64"
MSI_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_MIN_MSI_BYTES = 20 * 1024 * 1024
_CHUNK_SIZE = 128 * 1024
_RE_SHA256_HEX = re.compile(r"^[0-9a-fA-F]{64}$")

_SEE_MASK_NOCLOSEPROCESS = 0x00000040
_WAIT_OBJECT_0 = 0x00000000
_ERROR_CANCELLED = 1223


class CalibreInstallError(Exception):
    """User-friendly error raised when Calibre auto-installation fails or is cancelled."""

    def __init__(self, user_message: str, detail: str = "", *, cancelled: bool = False) -> None:
        super().__init__(detail or user_message)
        self.user_message = user_message
        self.cancelled = cancelled


@dataclass(frozen=True)
class CalibreReleaseAsset:
    """Resolved 64-bit Calibre Windows MSI release asset metadata."""

    version: str
    asset_name: str
    download_url: str
    size: int
    sha256: str | None


class _SHELLEXECUTEINFOW(ctypes.Structure):
    """Win32 SHELLEXECUTEINFOW structure for ShellExecuteExW elevation."""

    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("fMask", wintypes.ULONG),
        ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR),
        ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR),
        ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD),
        ("hIcon", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    ]


def _extract_sha256(raw_digest: object) -> str | None:
    digest = str(raw_digest or "").strip()
    if digest.lower().startswith("sha256:"):
        candidate = digest.split(":", 1)[1].strip()
        if _RE_SHA256_HEX.fullmatch(candidate):
            return candidate.lower()
    elif _RE_SHA256_HEX.fullmatch(digest):
        return digest.lower()
    return None


def resolve_calibre_msi_asset(
    api_url: str = CALIBRE_GITHUB_LATEST_API,
    timeout: float = 8.0,
) -> CalibreReleaseAsset:
    """Resolve latest Calibre 64-bit Windows MSI from GitHub API, falling back to official redirect."""
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"KindleCleaner/{APP_VERSION}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Unexpected Calibre GitHub API payload")

        assets = data.get("assets") or []
        chosen: dict | None = None
        fallback_msi: dict | None = None
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "")
            name_l = name.lower()
            if name_l.startswith("calibre-64bit-") and name_l.endswith(".msi"):
                chosen = asset
                break
            if fallback_msi is None and name_l.endswith(".msi"):
                fallback_msi = asset

        target = chosen or fallback_msi
        if target and target.get("browser_download_url"):
            tag = str(data.get("tag_name") or "").strip()
            return CalibreReleaseAsset(
                version=tag.lstrip("vV"),
                asset_name=str(target.get("name") or "calibre-64bit.msi"),
                download_url=str(target["browser_download_url"]),
                size=int(target.get("size") or 0),
                sha256=_extract_sha256(target.get("digest")),
            )
    except Exception as exc:
        logger.warning("Failed to resolve Calibre release via GitHub API, using fallback URL: %s", exc)

    return CalibreReleaseAsset(
        version="",
        asset_name="calibre-64bit.msi",
        download_url=CALIBRE_FALLBACK_MSI_URL,
        size=0,
        sha256=None,
    )


def _verify_cached_msi(path: Path, asset: CalibreReleaseAsset) -> bool:
    """Return True if path already holds a verified copy of asset on disk."""
    if not asset.sha256 or not _RE_SHA256_HEX.fullmatch(asset.sha256):
        return False
    if not path.is_file():
        return False
    try:
        size = path.stat().st_size
        if size < _MIN_MSI_BYTES:
            return False
        if asset.size > 0 and size != asset.size:
            return False
        hasher = hashlib.sha256()
        with path.open("rb") as fh:
            first_block = fh.read(_CHUNK_SIZE)
            if len(first_block) < len(MSI_MAGIC) or not first_block.startswith(MSI_MAGIC):
                return False
            hasher.update(first_block)
            while True:
                chunk = fh.read(_CHUNK_SIZE)
                if not chunk:
                    break
                hasher.update(chunk)
        return hasher.hexdigest().lower() == asset.sha256.lower()
    except OSError:
        return False


def _unlink_quietly(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def download_calibre_msi(
    asset: CalibreReleaseAsset,
    dest_path: Path,
    progress_cb: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout: float = 30.0,
) -> Path:
    """Download Calibre MSI into dest_path, validating MSI magic, size, and SHA-256."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    if _verify_cached_msi(dest_path, asset):
        cached_size = dest_path.stat().st_size
        logger.info("Reusing verified cached Calibre MSI at %s (%d bytes)", dest_path, cached_size)
        if progress_cb is not None:
            progress_cb(cached_size, cached_size)
        return dest_path

    if cancel_event is not None and cancel_event.is_set():
        raise CalibreInstallError(t("err_calibre_cancelled"), cancelled=True)

    part_path = dest_path.with_name(f"{dest_path.name}.part")
    _unlink_quietly(part_path)

    req = urllib.request.Request(
        asset.download_url,
        headers={"User-Agent": f"KindleCleaner/{APP_VERSION}"},
    )
    hasher = hashlib.sha256()
    downloaded = 0
    header_buf = bytearray()
    header_checked = False

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content_len = 0
            try:
                content_len = int(resp.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                content_len = 0
            total = content_len or asset.size

            with part_path.open("wb") as out_f:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise CalibreInstallError(t("err_calibre_cancelled"), cancelled=True)
                    chunk = resp.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    if not header_checked:
                        header_buf.extend(chunk[: len(MSI_MAGIC) - len(header_buf)])
                        if len(header_buf) >= len(MSI_MAGIC):
                            header_checked = True
                            if bytes(header_buf[: len(MSI_MAGIC)]) != MSI_MAGIC:
                                raise CalibreInstallError(
                                    t("err_calibre_corrupt"),
                                    detail="Invalid MSI header (not OLE Compound File)",
                                )
                    out_f.write(chunk)
                    hasher.update(chunk)
                    downloaded += len(chunk)
                    if progress_cb is not None:
                        progress_cb(downloaded, total)

        if not header_checked or downloaded < _MIN_MSI_BYTES:
            raise CalibreInstallError(
                t("err_calibre_corrupt"),
                detail=f"Downloaded MSI too small ({downloaded} bytes)",
            )
        if asset.sha256 and hasher.hexdigest().lower() != asset.sha256.lower():
            raise CalibreInstallError(
                t("err_calibre_corrupt"),
                detail=f"SHA-256 mismatch: expected {asset.sha256}, got {hasher.hexdigest()}",
            )

        os.replace(part_path, dest_path)
        logger.info("Downloaded Calibre MSI to %s (%d bytes)", dest_path, downloaded)
        return dest_path
    except CalibreInstallError:
        _unlink_quietly(part_path)
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        _unlink_quietly(part_path)
        raise CalibreInstallError(t("err_calibre_download"), detail=str(exc)) from exc
    except Exception as exc:
        _unlink_quietly(part_path)
        raise CalibreInstallError(t("err_calibre_download"), detail=str(exc)) from exc


def _launch_and_wait_elevated_msi(msi_path: Path) -> tuple[bool, int, int]:
    """Launch msiexec /qn /norestart elevated via ShellExecuteExW and wait for completion.

    Returns (launched_ok, win_last_error, exit_code).
    """
    if sys.platform != "win32":
        return False, 50, -1

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_SHELLEXECUTEINFOW)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL

    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD

    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL

    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    verb = "runas"
    exe = "msiexec.exe"
    params = f'/i "{msi_path}" /qn /norestart'
    directory = str(msi_path.parent)

    sei = _SHELLEXECUTEINFOW()
    sei.cbSize = ctypes.sizeof(_SHELLEXECUTEINFOW)
    sei.fMask = _SEE_MASK_NOCLOSEPROCESS
    sei.hwnd = None
    sei.lpVerb = verb
    sei.lpFile = exe
    sei.lpParameters = params
    sei.lpDirectory = directory
    sei.nShow = 0

    if not shell32.ShellExecuteExW(ctypes.byref(sei)):
        return False, int(ctypes.get_last_error()), -1

    if not sei.hProcess:
        return True, 0, 0

    try:
        while True:
            wait_res = kernel32.WaitForSingleObject(sei.hProcess, 250)
            if wait_res == _WAIT_OBJECT_0:
                break
            if wait_res == 0xFFFFFFFF:
                break
        exit_code = wintypes.DWORD(0)
        if kernel32.GetExitCodeProcess(sei.hProcess, ctypes.byref(exit_code)):
            return True, 0, int(exit_code.value)
        return True, 0, -1
    finally:
        kernel32.CloseHandle(sei.hProcess)


def run_msi_installer_elevated(msi_path: Path) -> int:
    """Run msiexec silently with Windows UAC elevation and classify the result."""
    launched, win_err, exit_code = _launch_and_wait_elevated_msi(msi_path)
    if not launched:
        if win_err == _ERROR_CANCELLED:
            raise CalibreInstallError(
                t("err_calibre_uac_cancelled"),
                detail="UAC cancelled (WinError 1223)",
                cancelled=True,
            )
        raise CalibreInstallError(
            t("err_calibre_install_failed"),
            detail=f"ShellExecuteExW failed with WinError {win_err}",
        )

    if exit_code in (0, 3010, 1641):
        logger.info("Calibre MSI installation succeeded (exit code %d)", exit_code)
        return exit_code
    if exit_code == 1602:
        raise CalibreInstallError(
            t("err_calibre_uac_cancelled"),
            detail="msiexec cancelled by user (exit 1602)",
            cancelled=True,
        )
    if exit_code == 1618:
        raise CalibreInstallError(
            t("err_calibre_msi_busy"),
            detail="Another Windows installation is already in progress (exit 1618)",
        )
    raise CalibreInstallError(
        t("err_calibre_install_failed"),
        detail=f"msiexec failed with exit code {exit_code}",
    )


def install_calibre_automatically(
    stage_cb: Callable[[str, int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Resolve, download, and silently install 64-bit Calibre, returning ebook-convert.exe."""
    if stage_cb is not None:
        stage_cb("preparing", 0, 0)

    asset = resolve_calibre_msi_asset()
    cache_filename = (
        f"KindleCleaner_calibre_64bit_{asset.version}.msi"
        if asset.version
        else "KindleCleaner_calibre_64bit.msi"
    )
    msi_path = Path(tempfile.gettempdir()) / cache_filename

    download_calibre_msi(
        asset,
        msi_path,
        progress_cb=(lambda d, tot: stage_cb("downloading", d, tot)) if stage_cb is not None else None,
        cancel_event=cancel_event,
    )

    if cancel_event is not None and cancel_event.is_set():
        raise CalibreInstallError(t("err_calibre_cancelled"), cancelled=True)

    if stage_cb is not None:
        stage_cb("installing", 0, 0)

    run_msi_installer_elevated(msi_path)
    _unlink_quietly(msi_path)

    found = find_ebook_convert()
    if found is None:
        raise CalibreInstallError(
            t("err_calibre_install_failed"),
            detail="ebook-convert.exe not found after Calibre installation",
        )
    return found
