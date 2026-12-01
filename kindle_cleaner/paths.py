"""Path resolution, format checks, and safe output filename generation."""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

from kindle_cleaner import APP_NAME

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".fb2",
        ".fb2.zip",
        ".epub",
        ".mobi",
        ".pdf",
        ".docx",
        ".txt",
        ".html",
        ".htm",
        ".rtf",
        ".cbz",
        ".cbr",
        ".odt",
        ".lit",
        ".lrf",
        ".pdb",
        ".prc",
        ".djvu",
    }
)

TEXT_INPUT_EXTENSIONS: frozenset[str] = frozenset({".txt", ".html", ".htm"})

MAX_SAFE_WINDOWS_PATH = 240


def get_app_data_dir() -> Path:
    """Return %APPDATA%\\KindleCleaner, creating it if needed."""
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = Path(appdata)
    else:
        base = Path.home() / "AppData" / "Roaming"
    target = base / APP_NAME
    target.mkdir(parents=True, exist_ok=True)
    return target


def get_logs_dir() -> Path:
    """Return %APPDATA%\\KindleCleaner\\logs, creating it if needed."""
    logs = get_app_data_dir() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    return logs


def get_resource_path(relative_path: str) -> Path:
    """Resolve bundled asset path in dev mode or PyInstaller --onefile."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / relative_path
        if candidate.exists():
            return candidate
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidate = exe_dir / relative_path
        if candidate.exists():
            return candidate
    project_root = Path(__file__).resolve().parent.parent
    return project_root / relative_path


def get_executable_dir() -> Path:
    """Return directory containing the running executable or script."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_effective_extension(path: Path) -> str:
    """Return normalized lowercase extension, supporting .fb2.zip."""
    name_lower = path.name.lower()
    if name_lower.endswith(".fb2.zip"):
        return ".fb2.zip"
    return path.suffix.lower()


def get_effective_stem(path: Path) -> str:
    """Return filename stem without .fb2.zip or regular suffix."""
    name = path.name
    if name.lower().endswith(".fb2.zip"):
        return name[: -len(".fb2.zip")]
    return path.stem


def is_azw3_file(path: Path) -> bool:
    """Return True if path already has .azw3 extension."""
    return path.suffix.lower() == ".azw3"


def is_supported_file(path: Path) -> bool:
    """Return True if path is a supported e-book format (and not .azw3)."""
    if is_azw3_file(path):
        return False
    return get_effective_extension(path) in SUPPORTED_EXTENSIONS


def get_format_label(path: Path) -> str:
    """Return short uppercase badge label like FB2, EPUB, PDF."""
    ext = get_effective_extension(path)
    if ext == ".fb2.zip":
        return "FB2"
    return ext.lstrip(".").upper() or "BOOK"


def _clamp_stem_for_path(
    target_dir: Path,
    stem: str,
    suffix_part: str,
    ext: str,
    max_path_len: int = MAX_SAFE_WINDOWS_PATH,
) -> str:
    """Clamp filename stem so the resulting full path fits Windows MAX_PATH safely."""
    base_len = len(str(target_dir)) + 1 + len(suffix_part) + len(ext)
    available = max(16, max_path_len - base_len)
    if len(stem) <= available:
        return stem
    return stem[:available].rstrip(" .-_") or "book"


_RE_FORBIDDEN_WIN_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_RE_MULTI_SPACE = re.compile(r"\s{2,}")


def sanitize_filename_stem(text: str) -> str:
    """Clean a string so it is safe to use as a Windows filename stem."""
    cleaned = _RE_FORBIDDEN_WIN_CHARS.sub(" ", text)
    cleaned = _RE_MULTI_SPACE.sub(" ", cleaned).strip(" .")
    return cleaned or "Книга"


def compose_book_stem(author: str | None, title: str) -> str:
    """Build a human-friendly 'Автор - Название' stem from book metadata."""
    clean_title = (title or "").strip()
    clean_author = (author or "").strip()
    if clean_author and clean_title:
        return sanitize_filename_stem(f"{clean_author} - {clean_title}")
    return sanitize_filename_stem(clean_title or clean_author or "Книга")


def build_named_output_path(
    source: Path,
    custom_stem: str | None,
    output_dir: Path | None = None,
    suffix_tag: str = "",
    ext: str = ".azw3",
    exclude_existing: Path | None = None,
    overwrite: bool = False,
) -> Path:
    """Build output path using custom_stem or source stem (optionally overwriting in-place)."""
    target_dir = output_dir if output_dir is not None else source.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    raw_stem = (
        sanitize_filename_stem(custom_stem)
        if custom_stem is not None and custom_stem.strip()
        else (get_effective_stem(source).strip() or "book")
    )
    if overwrite:
        clamped_stem = _clamp_stem_for_path(target_dir, raw_stem, suffix_tag, ext)
        return target_dir / f"{clamped_stem}{suffix_tag}{ext}"

    excluded_norm = (
        os.path.normcase(str(exclude_existing.resolve()))
        if exclude_existing is not None
        else None
    )

    counter = 0
    while True:
        num_part = f" ({counter})" if counter > 0 else ""
        full_suffix = f"{suffix_tag}{num_part}"
        clamped_stem = _clamp_stem_for_path(target_dir, raw_stem, full_suffix, ext)
        candidate = target_dir / f"{clamped_stem}{full_suffix}{ext}"
        if excluded_norm is not None and os.path.normcase(str(candidate.resolve())) == excluded_norm:
            return candidate
        if not candidate.exists():
            return candidate
        counter += 1


def build_unique_output_path(
    source: Path,
    output_dir: Path | None = None,
    suffix_tag: str = "",
    ext: str = ".azw3",
) -> Path:
    """Build a non-overwriting output path next to source or inside output_dir.

    If target exists, appends ' (1)', ' (2)', etc.
    """
    return build_named_output_path(
        source=source,
        custom_stem=None,
        output_dir=output_dir,
        suffix_tag=suffix_tag,
        ext=ext,
    )


def format_file_size(num_bytes: int) -> str:
    """Format byte size in human-readable Russian units."""
    if num_bytes < 1024:
        return f"{num_bytes} Б"
    kb = num_bytes / 1024
    if kb < 1024:
        return f"{kb:.0f} КБ"
    mb = kb / 1024
    if mb < 100:
        return f"{mb:.1f} МБ"
    return f"{mb:.0f} МБ"


def ellipsize_middle_or_end(text: str, max_chars: int = 44) -> str:
    """Truncate long filenames cleanly with '…'."""
    if len(text) <= max_chars:
        return text
    if max_chars <= 8:
        return text[: max_chars - 1] + "…"
    keep_start = int(max_chars * 0.68)
    keep_end = max_chars - keep_start - 1
    return f"{text[:keep_start]}…{text[-keep_end:]}"


def reveal_in_explorer(path: Path) -> bool:
    """Open Windows Explorer and select the exact file, even with spaces or commas."""
    try:
        resolved = Path(os.path.normpath(str(Path(path).resolve())))
    except OSError:
        resolved = Path(os.path.normpath(str(path)))

    if resolved.exists():
        if sys.platform == "win32":
            try:
                ole32 = ctypes.windll.ole32
                ole32.CoInitialize.argtypes = [ctypes.c_void_p]
                ole32.CoInitialize.restype = ctypes.c_long
                ole32.CoInitialize(None)

                shell32 = ctypes.windll.shell32
                shell32.ILCreateFromPathW.argtypes = [wintypes.LPCWSTR]
                shell32.ILCreateFromPathW.restype = ctypes.c_void_p
                shell32.SHOpenFolderAndSelectItems.argtypes = [
                    ctypes.c_void_p,
                    wintypes.UINT,
                    ctypes.c_void_p,
                    wintypes.DWORD,
                ]
                shell32.SHOpenFolderAndSelectItems.restype = ctypes.c_long
                shell32.ILFree.argtypes = [ctypes.c_void_p]
                shell32.ILFree.restype = None

                pidl = shell32.ILCreateFromPathW(str(resolved))
                if pidl:
                    try:
                        hr = shell32.SHOpenFolderAndSelectItems(pidl, 0, None, 0)
                        if hr == 0:
                            return True
                    finally:
                        shell32.ILFree(pidl)
            except Exception:
                pass

            try:
                # Note: explorer.exe expects quotes AFTER '/select,' (list args put quotes before '/select,')
                subprocess.Popen(f'explorer.exe /select,"{resolved}"')
                return True
            except Exception:
                pass

        if resolved.parent.is_dir():
            try:
                os.startfile(str(resolved.parent))
                return True
            except Exception:
                return False
        return False

    if resolved.parent.is_dir():
        try:
            os.startfile(str(resolved.parent))
            return True
        except Exception:
            return False
    return False
