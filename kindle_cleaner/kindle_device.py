"""Kindle device detection, atomic transfer to documents\\Downloads, and safe eject (USB + MTP)."""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from kindle_cleaner.calibre import CREATE_NO_WINDOW, find_ebook_convert
from kindle_cleaner.errors import ConversionError
from kindle_cleaner.i18n import t
from kindle_cleaner.logging_setup import get_logger
from kindle_cleaner.paths import compose_book_stem, sanitize_filename_stem

logger = get_logger()

DEFAULT_KINDLE_SUBDIR = r"documents\Downloads"
_KINDLE_MARKERS = (".active_content_sandbox", "audible", "screenshots", ".hidden", "fonts")
_KINDLE_BOOK_EXTENSIONS = frozenset({".azw3", ".azw", ".mobi", ".kfx", ".prc"})
_STRIP_EXTS = frozenset({".azw3", ".azw", ".mobi", ".kfx", ".prc", ".epub", ".fb2", ".pdf", ".txt", ".docx", ".html", ".htm", ".rtf"})
_RE_COPY_SUFFIX = re.compile(r"\s+\(\d{1,3}\)$")
_RE_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:[\\/]*")
_RE_INVALID_WIN_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]+')
_RE_DASH_SEP = re.compile(r"\s+[-–—]\s+")
_RE_SPACES = re.compile(r"\s+")


@dataclass(frozen=True)
class KindleDeviceInfo:
    mode: str  # "usb" | "mtp"
    name: str
    drive_root: Path | None
    target_subdir: str
    target_display: str
    free_bytes: int | None = None
    total_bytes: int | None = None


@dataclass(frozen=True)
class KindleExistingBook:
    matched_name: str
    location_display: str
    usb_path: Path | None = None
    mtp_posix_path: str | None = None
    all_usb_paths: tuple[Path, ...] = ()
    all_mtp_posix_paths: tuple[str, ...] = ()


class KindleDuplicateError(ConversionError):
    """Raised when allow_overwrite=False and the book already exists on Kindle."""

    def __init__(self, existing: KindleExistingBook) -> None:
        self.existing = existing
        super().__init__(
            t("toast_kindle_skipped", name=existing.matched_name),
            f"existing={existing.location_display}/{existing.matched_name}",
        )


def strip_copy_suffix(stem: str) -> str:
    """Iteratively strip trailing ' (1)', ' (2)' copy counters and ' (без чистки)' tag."""
    cur = stem.strip()
    while True:
        nxt = _RE_COPY_SUFFIX.sub("", cur).strip()
        if nxt.lower().endswith("(без чистки)"):
            nxt = nxt[: -len("(без чистки)")].strip()
        if nxt == cur:
            break
        cur = nxt
    return cur


def clean_kindle_filename(azw3_path: Path) -> str:
    """Return clean filename for Kindle without local ' (1)', ' (2)' collision suffixes."""
    base = strip_copy_suffix(azw3_path.stem)
    return f"{base or azw3_path.stem}{azw3_path.suffix}"


def canonical_book_stem(name_or_stem: str) -> str:
    """Return normalized lowercase stem ignoring copy counters and dash variants."""
    raw = Path(name_or_stem).name.strip()
    if Path(raw).suffix.lower() in _STRIP_EXTS:
        stem = raw[: -len(Path(raw).suffix)]
    else:
        stem = raw
    stem = strip_copy_suffix(stem)
    stem = _RE_DASH_SEP.sub(" — ", stem)
    stem = _RE_SPACES.sub(" ", stem).strip().lower()
    return stem


def format_gb_size(num_bytes: int | None) -> str:
    """Format storage size concisely in Russian (e.g. '6,1 ГБ' or '540 МБ')."""
    if num_bytes is None or num_bytes < 0:
        return "—"
    mb = num_bytes / (1024 * 1024)
    if mb < 1024:
        return f"{mb:.0f} МБ"
    gb = mb / 1024
    return f"{gb:.1f} ГБ".replace(".", ",")


def _normalize_subdir_parts(target_subdir: str) -> list[str]:
    raw = (target_subdir or DEFAULT_KINDLE_SUBDIR).strip().strip('"').strip("'").replace("/", "\\")
    raw = _RE_DRIVE_PREFIX.sub("", raw)
    parts: list[str] = []
    for segment in raw.split("\\"):
        cleaned = _RE_INVALID_WIN_CHARS.sub("", segment).strip().rstrip(".")
        if cleaned and cleaned not in (".", ".."):
            parts.append(cleaned)
    return parts or ["documents", "Downloads"]


def sanitize_kindle_subdir(target_subdir: str) -> str:
    """Normalize user-entered Kindle folder into 'documents\\...'."""
    parts = _normalize_subdir_parts(target_subdir)
    if parts[0].lower() != "documents":
        parts = ["documents", *parts]
    return "\\".join(parts)


def resolve_kindle_target_dir(root: Path, target_subdir: str = DEFAULT_KINDLE_SUBDIR) -> Path:
    """Resolve target directory inside Kindle root, ensuring E-Ink books stay under documents\\."""
    parts = _normalize_subdir_parts(target_subdir)
    if (root / "documents").is_dir() and parts[0].lower() != "documents":
        parts = ["documents", *parts]
    return root.joinpath(*parts)


def is_kindle_root(root: Path, volume_label: str = "") -> bool:
    """Return True if a mounted volume looks like an Amazon Kindle."""
    if not (root / "documents").is_dir():
        return False
    if "kindle" in (volume_label or "").lower():
        return True
    if (root / "system").exists() and any((root / m).exists() for m in _KINDLE_MARKERS):
        return True
    return False


def _enum_windows_volumes() -> list[tuple[Path, str]]:
    """Enumerate mounted non-system USB/fixed volumes and their labels via Win32 API."""
    if sys.platform != "win32":
        return []
    k32 = ctypes.windll.kernel32
    sys_drive = os.environ.get("SystemDrive", "C:").rstrip("\\").upper()
    mask = k32.GetLogicalDrives()
    volumes: list[tuple[Path, str]] = []

    for idx in range(26):
        if not (mask & (1 << idx)):
            continue
        letter = chr(ord("A") + idx)
        if letter in ("A", "B") or f"{letter}:" == sys_drive:
            continue
        root_str = f"{letter}:\\"
        # DRIVE_REMOVABLE = 2, DRIVE_FIXED = 3
        drive_type = k32.GetDriveTypeW(ctypes.c_wchar_p(root_str))
        if drive_type not in (2, 3):
            continue

        label_buf = ctypes.create_unicode_buffer(261)
        ok = k32.GetVolumeInformationW(
            ctypes.c_wchar_p(root_str),
            label_buf,
            len(label_buf),
            None,
            None,
            None,
            None,
            0,
        )
        label = label_buf.value if ok else ""
        volumes.append((Path(root_str), label))

    return volumes


def detect_usb_kindle(
    target_subdir: str = DEFAULT_KINDLE_SUBDIR,
    candidate_roots: list[tuple[Path, str]] | None = None,
) -> KindleDeviceInfo | None:
    """Detect a USB Mass Storage Kindle (e.g. E:\\documents\\Downloads)."""
    candidates = candidate_roots if candidate_roots is not None else _enum_windows_volumes()
    for root, label in candidates:
        try:
            if not root.exists() or not is_kindle_root(root, label):
                continue
            target_dir = resolve_kindle_target_dir(root, target_subdir)
            usage = shutil.disk_usage(root)
            rel_parts = target_dir.relative_to(root).parts
            rel_subdir = "\\".join(rel_parts)
            return KindleDeviceInfo(
                mode="usb",
                name=label.strip() or "Kindle",
                drive_root=root,
                target_subdir=rel_subdir,
                target_display=str(target_dir),
                free_bytes=usage.free,
                total_bytes=usage.total,
            )
        except OSError:
            continue
    return None


def _has_amazon_mtp_usb_device() -> bool:
    """Fast Win32 check (<1 ms) for whether an Amazon USB device (VID_1949) is currently present."""
    if sys.platform != "win32":
        return False
    try:
        cfgmgr = ctypes.windll.CfgMgr32
        # CM_GETIDLIST_FILTER_ENUMERATOR = 0x1, CM_GETIDLIST_FILTER_PRESENT = 0x100
        flags = 0x00000101
        size = wintypes.ULONG(0)
        rc = cfgmgr.CM_Get_Device_ID_List_SizeW(
            ctypes.byref(size),
            ctypes.c_wchar_p(r"USB\VID_1949"),
            flags,
        )
        if rc != 0 or size.value <= 2:
            return False
        buf = ctypes.create_unicode_buffer(size.value)
        rc2 = cfgmgr.CM_Get_Device_ID_ListW(
            ctypes.c_wchar_p(r"USB\VID_1949"),
            buf,
            size.value,
            flags,
        )
        return rc2 == 0 and bool(buf.value.strip("\x00"))
    except Exception:
        return False


def find_ebook_device(ebook_convert_path: Path | None = None) -> Path | None:
    """Find Calibre's ebook-device.exe next to ebook-convert.exe or on PATH."""
    conv = ebook_convert_path or find_ebook_convert()
    if conv is not None:
        candidate = conv.parent / "ebook-device.exe"
        if candidate.is_file():
            return candidate
    from_path = shutil.which("ebook-device") or shutil.which("ebook-device.exe")
    return Path(from_path) if from_path else None


def detect_mtp_kindle(
    target_subdir: str = DEFAULT_KINDLE_SUBDIR,
    ebook_convert_path: Path | None = None,
) -> KindleDeviceInfo | None:
    """Detect an MTP-connected Kindle (2024+ models) using Calibre's ebook-device.exe."""
    dev_exe = find_ebook_device(ebook_convert_path)
    if dev_exe is None or not dev_exe.is_file():
        return None
    try:
        proc = subprocess.run(
            [str(dev_exe), "info"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=6,
            creationflags=CREATE_NO_WINDOW,
        )
        if proc.returncode != 0:
            return None
        output = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if "kindle" not in output.lower():
            return None
        parts = _normalize_subdir_parts(target_subdir)
        if parts[0].lower() != "documents":
            parts = ["documents", *parts]
        posix_sub = "/".join(parts)
        return KindleDeviceInfo(
            mode="mtp",
            name="Kindle",
            drive_root=None,
            target_subdir="\\".join(parts),
            target_display=posix_sub,
            free_bytes=None,
            total_bytes=None,
        )
    except Exception as exc:
        logger.debug("MTP Kindle probe failed: %s", exc)
        return None


def detect_kindle(
    target_subdir: str = DEFAULT_KINDLE_SUBDIR,
    *,
    allow_mtp_probe: bool = True,
    ebook_convert_path: Path | None = None,
) -> KindleDeviceInfo | None:
    """Detect a connected Kindle via USB Mass Storage first, then MTP if Amazon USB VID_1949 is present."""
    usb_dev = detect_usb_kindle(target_subdir=target_subdir)
    if usb_dev is not None:
        return usb_dev
    if allow_mtp_probe and _has_amazon_mtp_usb_device():
        return detect_mtp_kindle(target_subdir=target_subdir, ebook_convert_path=ebook_convert_path)
    return None


def _build_candidate_stems(
    azw3_path: Path,
    book_title: str | None = None,
    book_author: str | None = None,
) -> set[str]:
    """Build normalized candidate stems from filename and optional author/title metadata."""
    stems: set[str] = set()
    file_canon = canonical_book_stem(azw3_path.name)
    if file_canon:
        stems.add(file_canon)

    title_clean = (book_title or "").strip()
    author_clean = (book_author or "").strip()
    if title_clean:
        if author_clean:
            meta_stem = canonical_book_stem(compose_book_stem(author_clean, title_clean))
        else:
            meta_stem = canonical_book_stem(sanitize_filename_stem(title_clean))
        if meta_stem:
            stems.add(meta_stem)
    return stems


def _scan_usb_dir_for_candidates(
    directory: Path,
    candidate_stems: set[str],
    *,
    max_depth: int = 0,
    seen_resolved: set[str] | None = None,
) -> list[Path]:
    """Collect all Kindle book files matching canonical candidate stems (skipping .sdr/hidden dirs)."""
    if not directory.is_dir():
        return []
    try:
        entries = sorted(directory.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []

    seen = seen_resolved if seen_resolved is not None else set()
    matches: list[Path] = []

    for entry in entries:
        if entry.is_file() and not entry.name.startswith("."):
            if entry.suffix.lower() not in _KINDLE_BOOK_EXTENSIONS:
                continue
            if canonical_book_stem(entry.name) in candidate_stems:
                try:
                    norm = os.path.normcase(str(entry.resolve()))
                except OSError:
                    norm = os.path.normcase(str(entry))
                if norm not in seen:
                    seen.add(norm)
                    matches.append(entry)

    if max_depth > 0:
        for entry in entries:
            if entry.is_dir() and not entry.name.startswith(".") and not entry.name.lower().endswith(".sdr"):
                matches.extend(
                    _scan_usb_dir_for_candidates(
                        entry,
                        candidate_stems,
                        max_depth=max_depth - 1,
                        seen_resolved=seen,
                    )
                )
    return matches


def find_existing_book_on_kindle(
    azw3_path: Path,
    *,
    device: KindleDeviceInfo | None = None,
    target_subdir: str = DEFAULT_KINDLE_SUBDIR,
    ebook_convert_path: Path | None = None,
    book_title: str | None = None,
    book_author: str | None = None,
) -> KindleExistingBook | None:
    """Check by canonical stem (filename & optional metadata) whether the book exists on Kindle."""
    dev = device or detect_kindle(
        target_subdir=target_subdir,
        allow_mtp_probe=True,
        ebook_convert_path=ebook_convert_path,
    )
    if dev is None:
        return None

    candidate_stems = _build_candidate_stems(
        Path(azw3_path),
        book_title=book_title,
        book_author=book_author,
    )
    if not candidate_stems:
        return None

    if dev.mode == "usb" and dev.drive_root is not None:
        seen: set[str] = set()
        matches: list[Path] = []
        target_dir = resolve_kindle_target_dir(dev.drive_root, target_subdir)
        matches.extend(_scan_usb_dir_for_candidates(target_dir, candidate_stems, max_depth=0, seen_resolved=seen))
        docs_dir = dev.drive_root / "documents"
        matches.extend(_scan_usb_dir_for_candidates(docs_dir, candidate_stems, max_depth=2, seen_resolved=seen))
        if matches:
            primary = matches[0]
            return KindleExistingBook(
                matched_name=primary.name,
                location_display=str(primary.parent),
                usb_path=primary,
                all_usb_paths=tuple(matches),
            )
        return None

    # MTP lookup via ebook-device.exe ls
    dev_exe = find_ebook_device(ebook_convert_path)
    if dev_exe is None or not dev_exe.is_file():
        return None

    parts = _normalize_subdir_parts(target_subdir)
    if parts[0].lower() != "documents":
        parts = ["documents", *parts]
    posix_dir = "dev:/" + "/".join(parts)
    try:
        proc = subprocess.run(
            [str(dev_exe), "ls", posix_dir],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=CREATE_NO_WINDOW,
        )
        if proc.returncode != 0:
            return None
        mtp_matches: list[tuple[str, str]] = []
        for raw_line in (proc.stdout or "").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            fname = line.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].strip()
            if Path(fname).suffix.lower() not in _KINDLE_BOOK_EXTENSIONS:
                continue
            if canonical_book_stem(fname) in candidate_stems:
                mtp_matches.append((fname, f"{posix_dir}/{fname}"))
        if mtp_matches:
            first_name, first_posix = mtp_matches[0]
            return KindleExistingBook(
                matched_name=first_name,
                location_display="/".join(parts),
                mtp_posix_path=first_posix,
                all_mtp_posix_paths=tuple(p for _, p in mtp_matches),
            )
    except Exception as exc:
        logger.debug("MTP ls failed: %s", exc)
    return None


def send_to_kindle(
    azw3_path: Path,
    *,
    device: KindleDeviceInfo | None = None,
    target_subdir: str = DEFAULT_KINDLE_SUBDIR,
    ebook_convert_path: Path | None = None,
    overwrite_existing: KindleExistingBook | None = None,
    allow_overwrite: bool = True,
    book_title: str | None = None,
    book_author: str | None = None,
) -> str:
    """Copy a converted .azw3 file atomically into Kindle's documents\\Downloads using a clean filename."""
    azw3_path = Path(azw3_path)
    if not azw3_path.is_file():
        raise ConversionError(t("err_file_not_found", name=azw3_path.name))

    dev = device or detect_kindle(target_subdir=target_subdir, allow_mtp_probe=True, ebook_convert_path=ebook_convert_path)
    if dev is None:
        raise ConversionError(t("err_kindle_not_connected"))

    if not allow_overwrite:
        existing = find_existing_book_on_kindle(
            azw3_path,
            device=dev,
            target_subdir=target_subdir,
            ebook_convert_path=ebook_convert_path,
            book_title=book_title,
            book_author=book_author,
        )
        if existing is not None:
            raise KindleDuplicateError(existing)

    file_size = azw3_path.stat().st_size
    if dev.free_bytes is not None and dev.free_bytes < file_size + 2 * 1024 * 1024:
        raise ConversionError(t("err_kindle_no_space"))

    dest_name = clean_kindle_filename(azw3_path)

    if dev.mode == "usb" and dev.drive_root is not None:
        target_dir = resolve_kindle_target_dir(dev.drive_root, target_subdir)
        target_dir.mkdir(parents=True, exist_ok=True)
        dest_file = target_dir / dest_name
        part_file = target_dir / f".{dest_name}.part"
        try:
            with azw3_path.open("rb") as src, part_file.open("wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
                dst.flush()
                os.fsync(dst.fileno())
            os.replace(part_file, dest_file)
            # Remove older duplicate files (e.g. ' (2).azw3', ' (3).azw3', or files outside Downloads)
            if overwrite_existing is not None:
                dest_norm = os.path.normcase(str(dest_file.resolve()))
                old_candidates = overwrite_existing.all_usb_paths or (
                    (overwrite_existing.usb_path,) if overwrite_existing.usb_path is not None else ()
                )
                for old_path in old_candidates:
                    try:
                        if os.path.normcase(str(old_path.resolve())) != dest_norm and old_path.is_file():
                            old_path.unlink()
                    except OSError:
                        pass
            return str(dest_file)
        except OSError as exc:
            if part_file.exists():
                try:
                    part_file.unlink()
                except OSError:
                    pass
            logger.error("Failed copying %s to Kindle %s: %s", azw3_path, target_dir, exc)
            if getattr(exc, "winerror", None) == 112 or getattr(exc, "errno", None) == 28:
                raise ConversionError(t("err_kindle_no_space"), str(exc)) from exc
            raise ConversionError(t("err_kindle_busy"), str(exc)) from exc

    # MTP transfer via Calibre's ebook-device.exe
    dev_exe = find_ebook_device(ebook_convert_path)
    if dev_exe is None or not dev_exe.is_file():
        raise ConversionError(t("err_kindle_not_connected"))

    parts = _normalize_subdir_parts(target_subdir)
    if parts[0].lower() != "documents":
        parts = ["documents", *parts]
    posix_dir = "dev:/" + "/".join(parts)
    posix_dest = f"{posix_dir}/{dest_name}"

    try:
        subprocess.run(
            [str(dev_exe), "mkdir", posix_dir],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=CREATE_NO_WINDOW,
        )
        proc = subprocess.run(
            [str(dev_exe), "cp", "-f", str(azw3_path), posix_dest],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            creationflags=CREATE_NO_WINDOW,
        )
        if proc.returncode != 0:
            out = (proc.stdout or "") + "\n" + (proc.stderr or "")
            logger.error("ebook-device cp failed: %s", out)
            raise ConversionError(t("err_kindle_busy"), out)

        if overwrite_existing is not None:
            old_mtp = overwrite_existing.all_mtp_posix_paths or (
                (overwrite_existing.mtp_posix_path,) if overwrite_existing.mtp_posix_path else ()
            )
            for old_posix in old_mtp:
                if old_posix and old_posix != posix_dest:
                    try:
                        subprocess.run(
                            [str(dev_exe), "rm", old_posix],
                            capture_output=True,
                            text=True,
                            timeout=15,
                            creationflags=CREATE_NO_WINDOW,
                        )
                    except Exception:
                        pass
        return posix_dest
    except ConversionError:
        raise
    except Exception as exc:
        logger.error("MTP send failed: %s", exc)
        raise ConversionError(t("err_kindle_busy"), str(exc)) from exc


def _win32_eject_volume(drive_letter: str) -> bool:
    """Safely lock, dismount, and eject a removable USB volume via Win32 DeviceIoControl."""
    if sys.platform != "win32":
        return False
    k32 = ctypes.windll.kernel32
    vol_path = f"\\\\.\\{drive_letter.rstrip(':\\')}:"
    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    FILE_SHARE_READ = 0x00000001
    FILE_SHARE_WRITE = 0x00000002
    OPEN_EXISTING = 3
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    FSCTL_LOCK_VOLUME = 0x00090018
    FSCTL_DISMOUNT_VOLUME = 0x00090020
    IOCTL_STORAGE_MEDIA_REMOVAL = 0x002D4804
    IOCTL_STORAGE_EJECT_MEDIA = 0x002D4808

    handle = k32.CreateFileW(
        ctypes.c_wchar_p(vol_path),
        GENERIC_READ | GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        None,
        OPEN_EXISTING,
        0,
        None,
    )
    if handle == INVALID_HANDLE_VALUE or handle is None:
        return False

    try:
        bytes_returned = wintypes.DWORD(0)
        if not k32.DeviceIoControl(handle, FSCTL_LOCK_VOLUME, None, 0, None, 0, ctypes.byref(bytes_returned), None):
            return False
        k32.DeviceIoControl(handle, FSCTL_DISMOUNT_VOLUME, None, 0, None, 0, ctypes.byref(bytes_returned), None)
        prevent = ctypes.c_byte(0)
        k32.DeviceIoControl(
            handle,
            IOCTL_STORAGE_MEDIA_REMOVAL,
            ctypes.byref(prevent),
            1,
            None,
            0,
            ctypes.byref(bytes_returned),
            None,
        )
        ok = bool(
            k32.DeviceIoControl(handle, IOCTL_STORAGE_EJECT_MEDIA, None, 0, None, 0, ctypes.byref(bytes_returned), None)
        )
        return ok
    finally:
        k32.CloseHandle(handle)


def eject_kindle(device: KindleDeviceInfo, *, ebook_convert_path: Path | None = None) -> None:
    """Safely eject the connected Kindle device."""
    if device.mode == "usb" and device.drive_root is not None:
        if _win32_eject_volume(device.drive_root.drive):
            return

    dev_exe = find_ebook_device(ebook_convert_path)
    if dev_exe is not None and dev_exe.is_file():
        proc = subprocess.run(
            [str(dev_exe), "eject"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=CREATE_NO_WINDOW,
        )
        if proc.returncode == 0:
            return

    raise ConversionError(t("err_kindle_eject_busy"))
