"""GitHub Releases OTA update check, changelog formatting, SHA-256 verification, and Windows self-update."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from kindle_cleaner import (
    APP_VERSION,
    GITHUB_RELEASES_LATEST_API,
    GITHUB_RELEASES_PAGE_URL,
)
from kindle_cleaner.i18n import t
from kindle_cleaner.logging_setup import get_logger

logger = get_logger()

_RE_VERSION_PART = re.compile(r"\d+")
_RE_SHA256_LINE = re.compile(r"^\s*SHA-?256\s*[:=]\s*([0-9a-fA-F]{64})\s*$", re.IGNORECASE | re.MULTILINE)
_RE_MD_HEADING = re.compile(r"^\s*#{1,6}\s+", re.MULTILINE)
_RE_MD_BOLD = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_RE_MD_BULLET = re.compile(r"^\s*[-*]\s+", re.MULTILINE)
_RE_MULTI_BLANK = re.compile(r"\n{3,}")

_DETACHED_PROCESS = 0x00000008
_CREATE_NEW_PROCESS_GROUP = 0x00000200


class UpdateError(Exception):
    """User-friendly OTA update failure."""

    def __init__(self, user_message: str, detail: str = "") -> None:
        super().__init__(detail or user_message)
        self.user_message = user_message


@dataclass(frozen=True)
class UpdateInfo:
    version: str
    tag_name: str
    changelog: str
    download_url: str
    asset_name: str
    asset_size: int
    sha256: str | None
    html_url: str


def parse_version_tuple(version: str) -> tuple[int, ...]:
    """Parse version string like 'v1.2.3-beta' into numeric tuple (1, 2, 3)."""
    cleaned = (version or "").strip().lstrip("vV")
    core = cleaned.split("-", 1)[0].split("+", 1)[0]
    nums = [int(m.group(0)) for m in _RE_VERSION_PART.finditer(core)]
    return tuple(nums) if nums else (0,)


def is_newer_version(remote_version: str, current_version: str = APP_VERSION) -> bool:
    """Return True if remote_version is strictly greater than current_version."""
    r = list(parse_version_tuple(remote_version))
    c = list(parse_version_tuple(current_version))
    max_len = max(len(r), len(c))
    r.extend([0] * (max_len - len(r)))
    c.extend([0] * (max_len - len(c)))
    return tuple(r) > tuple(c)


def _extract_sha256_from_release(asset: dict, body: str) -> str | None:
    digest = str(asset.get("digest") or "").strip()
    if digest.lower().startswith("sha256:"):
        candidate = digest.split(":", 1)[1].strip()
        if re.fullmatch(r"[0-9a-fA-F]{64}", candidate):
            return candidate.lower()
    m = _RE_SHA256_LINE.search(body or "")
    if m:
        return m.group(1).lower()
    return None


def format_changelog_text(raw_body: str) -> str:
    """Format GitHub Markdown release body cleanly for native CTkTextbox display."""
    text = (raw_body or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _RE_SHA256_LINE.sub("", text)
    text = _RE_MD_HEADING.sub("", text)
    text = _RE_MD_BOLD.sub(lambda m: m.group(1) or m.group(2) or "", text)
    text = _RE_MD_BULLET.sub("— ", text)
    text = text.replace("`", "")
    text = _RE_MULTI_BLANK.sub("\n\n", text).strip()
    return text or "Исправления ошибок и улучшения стабильности."


def check_for_update_status(
    current_version: str = APP_VERSION,
    api_url: str = GITHUB_RELEASES_LATEST_API,
    timeout: float = 4.0,
) -> tuple[str, UpdateInfo | None]:
    """Query GitHub Releases API and return ('update', info) | ('up_to_date', None) | ('error', None)."""
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"KindleCleaner/{current_version}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
        if not isinstance(data, dict):
            return ("error", None)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return ("up_to_date", None)
        logger.debug("Update check HTTP error: %s", exc)
        return ("error", None)
    except Exception as exc:
        logger.debug("Update check failed: %s", exc)
        return ("error", None)

    if data.get("draft") or data.get("prerelease"):
        return ("up_to_date", None)

    tag_name = str(data.get("tag_name") or "").strip()
    version = tag_name.lstrip("vV") or str(data.get("name") or "").strip().lstrip("vV")
    if not version or not is_newer_version(version, current_version):
        return ("up_to_date", None)

    assets = data.get("assets") or []
    chosen_asset: dict | None = None
    for item in assets:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if name.lower() == "kindlecleaner.exe":
            chosen_asset = item
            break
    if chosen_asset is None:
        for item in assets:
            if isinstance(item, dict) and str(item.get("name") or "").lower().endswith(".exe"):
                chosen_asset = item
                break
    if chosen_asset is None:
        return ("up_to_date", None)

    download_url = str(chosen_asset.get("browser_download_url") or "").strip()
    if not download_url:
        return ("up_to_date", None)

    raw_body = str(data.get("body") or "")
    info = UpdateInfo(
        version=version,
        tag_name=tag_name or f"v{version}",
        changelog=format_changelog_text(raw_body),
        download_url=download_url,
        asset_name=str(chosen_asset.get("name") or "KindleCleaner.exe"),
        asset_size=int(chosen_asset.get("size") or 0),
        sha256=_extract_sha256_from_release(chosen_asset, raw_body),
        html_url=str(data.get("html_url") or GITHUB_RELEASES_PAGE_URL),
    )
    return ("update", info)


def check_for_update(
    current_version: str = APP_VERSION,
    api_url: str = GITHUB_RELEASES_LATEST_API,
    timeout: float = 4.0,
) -> UpdateInfo | None:
    """Return UpdateInfo if a newer GitHub release with an .exe asset exists, else None."""
    status, info = check_for_update_status(
        current_version=current_version,
        api_url=api_url,
        timeout=timeout,
    )
    return info if status == "update" else None


def download_and_verify_update(
    info: UpdateInfo,
    dest_path: Path,
    progress_cb: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout: float = 30.0,
    min_valid_bytes: int = 512 * 1024,
) -> Path:
    """Download the new .exe to dest_path, verify MZ header + size + SHA-256."""
    dest_path = Path(dest_path)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(
        info.download_url,
        headers={"User-Agent": f"KindleCleaner/{APP_VERSION}"},
    )
    hasher = hashlib.sha256()
    downloaded = 0

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            header_total = resp.headers.get("Content-Length")
            total = info.asset_size or (int(header_total) if header_total and header_total.isdigit() else 0)
            with dest_path.open("wb") as fh:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise UpdateError(t("err_update_cancelled"))
                    chunk = resp.read(131072)
                    if not chunk:
                        break
                    fh.write(chunk)
                    hasher.update(chunk)
                    downloaded += len(chunk)
                    if progress_cb is not None:
                        progress_cb(downloaded, total)
    except UpdateError:
        _safe_unlink(dest_path)
        raise
    except Exception as exc:
        _safe_unlink(dest_path)
        logger.error("Failed downloading update %s: %s", info.download_url, exc)
        raise UpdateError(t("err_update_download"), str(exc)) from exc

    # Verify Windows PE header ("MZ") and minimum size
    try:
        size = dest_path.stat().st_size
        with dest_path.open("rb") as fh:
            magic = fh.read(2)
        if magic != b"MZ" or size < min_valid_bytes:
            _safe_unlink(dest_path)
            raise UpdateError(t("err_update_corrupt"), f"Invalid PE header/size: {magic!r}, {size}")
        if info.asset_size > 0 and size != info.asset_size:
            _safe_unlink(dest_path)
            raise UpdateError(t("err_update_corrupt"), f"Size mismatch: {size} != {info.asset_size}")
    except UpdateError:
        raise
    except OSError as exc:
        _safe_unlink(dest_path)
        raise UpdateError(t("err_update_corrupt"), str(exc)) from exc

    if info.sha256:
        actual = hasher.hexdigest().lower()
        if actual != info.sha256.lower():
            _safe_unlink(dest_path)
            raise UpdateError(t("err_update_corrupt"), f"SHA256 mismatch: {actual} != {info.sha256}")

    return dest_path


def _safe_unlink(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def cleanup_old_executables(exe_path: Path | None = None) -> None:
    """Remove leftover '.old*' and '.download' files next to the running .exe."""
    target = exe_path
    if target is None:
        if not getattr(sys, "frozen", False):
            return
        target = Path(sys.executable).resolve()

    parent = target.parent
    if not parent.is_dir():
        return
    base = target.name.lower()
    try:
        for entry in parent.iterdir():
            name_low = entry.name.lower()
            if entry.is_file() and (
                name_low.startswith(f"{base}.old") or name_low == f"{base}.download"
            ):
                _safe_unlink(entry)
    except OSError:
        pass


def apply_downloaded_update_and_restart(
    downloaded_exe: Path,
    current_exe: Path | None = None,
) -> None:
    """Swap the running Windows .exe via rename-to-.old and spawn the new executable."""
    exe = current_exe
    if exe is None:
        if not getattr(sys, "frozen", False):
            raise UpdateError(t("err_update_not_frozen"))
        exe = Path(sys.executable).resolve()

    downloaded_exe = Path(downloaded_exe)
    if not downloaded_exe.is_file():
        raise UpdateError(t("err_update_download"))

    old_path = exe.with_name(f"{exe.name}.old")
    for idx in range(1, 5):
        if not old_path.exists():
            break
        try:
            old_path.unlink()
            break
        except OSError:
            old_path = exe.with_name(f"{exe.name}.old.{idx}")

    renamed = False
    last_exc: Exception | None = None
    for _ in range(3):
        try:
            os.replace(exe, old_path)
            renamed = True
            break
        except PermissionError as exc:
            last_exc = exc
            time.sleep(0.2)
        except OSError as exc:
            last_exc = exc
            break

    if not renamed:
        raise UpdateError(t("err_update_apply_failed"), str(last_exc or "rename failed"))

    try:
        shutil.move(str(downloaded_exe), str(exe))
    except OSError as exc:
        # Roll back immediately so the user is never left without the .exe
        try:
            os.replace(old_path, exe)
        except OSError:
            pass
        raise UpdateError(t("err_update_apply_failed"), str(exc)) from exc

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not (k.startswith("_MEI") or k.startswith("_PYI"))
    }
    creationflags = (_DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP) if sys.platform == "win32" else 0
    subprocess.Popen(
        [str(exe)],
        cwd=str(exe.parent),
        env=clean_env,
        close_fds=True,
        creationflags=creationflags,
    )
