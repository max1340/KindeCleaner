"""Main e-book conversion pipeline using Calibre's ebook-convert.exe via subprocess."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from kindle_cleaner.calibre import (
    CREATE_NO_WINDOW,
    find_ebook_convert,
    find_ebook_meta,
    probe_metadata,
    write_ebook_metadata,
)
from kindle_cleaner.encoding import detect_txt_encoding
from kindle_cleaner.epub_cleaner import clean_epub
from kindle_cleaner.errors import (
    AlreadyAzw3Error,
    CalibreNotFoundError,
    ConversionCancelledError,
    ConversionError,
    DiskSpaceError,
    UnsupportedFormatError,
    classify_calibre_error,
)
from kindle_cleaner.i18n import t
from kindle_cleaner.logging_setup import get_logger
from kindle_cleaner.metadata import (
    BookMetadata,
    generate_fallback_cover,
    parse_author_title_from_filename,
)
from kindle_cleaner.paths import (
    TEXT_INPUT_EXTENSIONS,
    build_named_output_path,
    compose_book_stem,
    get_effective_extension,
    is_azw3_file,
    is_supported_file,
)
from kindle_cleaner.rules import (
    get_profile_rules,
    get_unwrap_factors,
    needs_epub_postprocessing,
    write_search_replace_file,
)

logger = get_logger()

_CHAPTER_XPATH = (
    "//*[((name()='h1' or name()='h2' or name()='h3') and "
    "re:test(., '^(chapter|book|section|part|prologue|epilogue|глава|часть|книга|раздел|пролог|эпилог|введение|предисловие|послесловие)\\b', 'i'))"
    " or @class='chapter']"
)


@dataclass
class ConversionResult:
    source_path: Path
    output_path: Path
    uncleaned_path: Path | None = None
    warnings: list[str] = field(default_factory=list)
    title: str = ""
    authors: str = ""
    had_source_cover: bool = False
    epub_path: Path | None = None


def _apply_metadata_args(
    args: list[str],
    source_path: Path,
    meta: BookMetadata | None,
    cover_path: Path | None,
    *,
    fill_missing: bool = True,
    custom_title: str | None = None,
    custom_author: str | None = None,
) -> None:
    parsed_author, parsed_title = parse_author_title_from_filename(source_path)

    if custom_title is not None and custom_title.strip():
        args.append(f"--title={custom_title.strip()}")
    elif fill_missing and (meta is None or not meta.title.strip()):
        args.append(f"--title={parsed_title}")

    if custom_author is not None:
        args.append(f"--authors={custom_author.strip()}")
    elif fill_missing and (meta is None or not meta.authors.strip()) and parsed_author:
        args.append(f"--authors={parsed_author}")

    if fill_missing and (meta is None or not meta.has_cover) and cover_path is not None and cover_path.is_file():
        args.append(f"--cover={cover_path}")


def build_calibre_args(
    input_path: Path,
    output_path: Path,
    source_ext: str,
    enabled_rules: dict[str, bool],
    profile: str,
    *,
    input_encoding: str | None = None,
    search_replace_file: Path | None = None,
    meta: BookMetadata | None = None,
    cover_path: Path | None = None,
    original_source_path: Path | None = None,
    is_azw3_stage: bool = True,
    custom_title: str | None = None,
    custom_author: str | None = None,
) -> list[str]:
    """Build exact Calibre CLI arguments for ebook-convert.exe."""
    args: list[str] = [str(input_path), str(output_path)]

    # Encoding for TXT/HTML input files (only on first read from source)
    if input_encoding and source_ext in TEXT_INPUT_EXTENSIONS:
        args.append(f"--input-encoding={input_encoding}")

    fill_missing = enabled_rules.get("fill_metadata", False) or profile == "none"
    if fill_missing or (custom_title is not None and custom_title.strip()) or custom_author is not None:
        _apply_metadata_args(
            args,
            original_source_path or input_path,
            meta,
            cover_path,
            fill_missing=fill_missing,
            custom_title=custom_title,
            custom_author=custom_author,
        )

    if profile == "none" and not any(enabled_rules.values()):
        return args

    # PDF-specific options (only when reading directly from .pdf)
    if source_ext == ".pdf" and input_path.suffix.lower() == ".pdf":
        args.append("--pdf-engine=calibre")
        _, pdf_unwrap = get_unwrap_factors(profile)
        if enabled_rules.get("unwrap_lines", False):
            args.append(f"--unwrap-factor={pdf_unwrap}")
        if enabled_rules.get("pdf_clean_headers", False):
            args.append("--pdf-header-skip=-1")
            args.append("--pdf-footer-skip=-1")
            args.append(r"--pdf-footer-regex=^\s*[-–—]?\s*\d+\s*[-–—]?\s*$")

    # Heuristics
    unwrap = enabled_rules.get("unwrap_lines", False)
    dehyphenate = enabled_rules.get("dehyphenate", False)
    del_blank = enabled_rules.get("remove_empty_paragraphs", False)
    fix_indents = enabled_rules.get("normalize_indents", False)
    build_toc = enabled_rules.get("build_toc", False)

    if any((unwrap, dehyphenate, del_blank, fix_indents, build_toc)):
        args.append("--enable-heuristics")
        html_unwrap, _ = get_unwrap_factors(profile)
        if unwrap:
            args.append(f"--html-unwrap-factor={html_unwrap}")
        else:
            args.append("--disable-unwrap-lines")

        if not dehyphenate:
            args.append("--disable-dehyphenate")
        if not del_blank:
            args.append("--disable-delete-blank-paragraphs")
        if not fix_indents:
            args.append("--disable-fix-indents")
        if not build_toc:
            args.append("--disable-markup-chapter-headings")
        # Never guess italics or renumber headings automatically (too risky for poetry/code)
        args.append("--disable-italicize-common-cases")
        args.append("--disable-renumber-headings")
        if profile == "mild":
            args.append("--disable-format-scene-breaks")

    # Paragraph spacing & justification
    if del_blank and profile in ("normal", "aggressive"):
        args.append("--remove-paragraph-spacing")
        args.append("--remove-paragraph-spacing-indent-size=1.5")

    if fix_indents:
        args.append("--change-justification=justify")

    # Margins & fake margins
    if enabled_rules.get("fix_margins", False):
        args.extend(
            [
                "--margin-top=5",
                "--margin-bottom=5",
                "--margin-left=5",
                "--margin-right=5",
            ]
        )
    else:
        args.append("--disable-remove-fake-margins")

    # CSS / font stripping
    if enabled_rules.get("filter_css", False):
        args.append("--filter-css=font-family,color,background-color,font-size")

    # Chapters & TOC (apply on final AZW3 generation or single-stage)
    if build_toc and is_azw3_stage:
        args.append(f"--chapter={_CHAPTER_XPATH}")
        args.append("--chapter-mark=pagebreak")
        args.append("--level1-toc=//h:h1 | //h:h2")
        args.append("--page-breaks-before=//*[name()='h1' or name()='h2']")
        args.append("--max-toc-links=100")

    # Smart punctuation
    if enabled_rules.get("smart_punctuation", False):
        args.append("--smarten-punctuation")

    # Duplicate cover / first image removal
    if enabled_rules.get("remove_first_image", False) and is_azw3_stage:
        args.append("--remove-first-image")

    # --search-replace regex file
    if search_replace_file is not None and search_replace_file.is_file():
        args.append(f"--search-replace={search_replace_file}")

    return args


def _run_ebook_convert(
    ebook_convert_path: Path,
    args: list[str],
    source_path: Path,
    cancel_event: threading.Event | None = None,
) -> None:
    """Execute ebook-convert.exe in a windowless subprocess with cancellation support."""
    cmd = [str(ebook_convert_path), *args]
    logger.info("Running Calibre: %s", " ".join(cmd))

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=CREATE_NO_WINDOW,
    )

    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise ConversionCancelledError()
            time.sleep(0.15)

        output = proc.stdout.read() if proc.stdout else ""
    finally:
        if proc.stdout:
            proc.stdout.close()

    if proc.returncode != 0:
        logger.error("Calibre failed (code %s) for %s:\n%s", proc.returncode, source_path, output)
        raise classify_calibre_error(proc.returncode or 1, output, source_path)


def _atomic_install_output(
    src_tmp: Path,
    desired_dst: Path,
    *,
    source_path: Path,
    custom_stem: str | None,
    output_dir: Path | None,
    suffix_tag: str = "",
    ext: str = ".azw3",
) -> Path:
    """Atomically install a converted book to desired_dst, falling back if target is locked."""
    desired_dst.parent.mkdir(parents=True, exist_ok=True)
    part_path = desired_dst.with_name(f".{desired_dst.name}.part")
    try:
        shutil.copy2(str(src_tmp), str(part_path))
        try:
            os.replace(part_path, desired_dst)
            return desired_dst
        except PermissionError as exc:
            logger.warning("Target %s is locked (%s); saving numbered copy instead", desired_dst, exc)
            try:
                if part_path.exists():
                    part_path.unlink()
            except OSError:
                pass
            fallback = build_named_output_path(
                source_path,
                custom_stem,
                output_dir=output_dir,
                suffix_tag=suffix_tag,
                ext=ext,
                overwrite=False,
            )
            shutil.move(str(src_tmp), str(fallback))
            return fallback
    finally:
        try:
            if part_path.exists():
                part_path.unlink()
        except OSError:
            pass
        try:
            if src_tmp.exists():
                src_tmp.unlink()
        except OSError:
            pass


def convert_book(
    source_path: Path,
    *,
    profile: str = "mild",
    enabled_rules: dict[str, bool] | None = None,
    output_dir: Path | None = None,
    keep_uncleaned_copy: bool = False,
    ebook_convert_path: Path | None = None,
    cancel_event: threading.Event | None = None,
    progress_callback: Callable[[str], None] | None = None,
    custom_title: str | None = None,
    custom_author: str | None = None,
    custom_output_stem: str | None = None,
    overwrite: bool = True,
) -> ConversionResult:
    """Convert a book to AZW3 with cleaning rules, never modifying the source file."""
    source_path = Path(source_path)

    if not source_path.is_file():
        raise ConversionError(t("err_file_not_found", name=source_path.name))

    if is_azw3_file(source_path):
        raise AlreadyAzw3Error()

    if not is_supported_file(source_path):
        raise UnsupportedFormatError(get_effective_extension(source_path))

    calibre_exe = ebook_convert_path or find_ebook_convert()
    if calibre_exe is None or not calibre_exe.is_file():
        raise CalibreNotFoundError()

    effective_rules = (
        dict(enabled_rules) if enabled_rules is not None else get_profile_rules(profile)
    )
    source_ext = get_effective_extension(source_path)

    target_dir = output_dir if output_dir is not None else source_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)

    # Check free disk space (require at least 3x input size + 10 MB safety margin)
    try:
        usage = shutil.disk_usage(target_dir)
        needed = max(10 * 1024 * 1024, source_path.stat().st_size * 3)
        if usage.free < needed:
            raise DiskSpaceError(f"free={usage.free}, needed={needed}")
    except DiskSpaceError:
        raise
    except OSError:
        pass

    final_output = build_named_output_path(
        source_path,
        custom_output_stem,
        output_dir=output_dir,
        ext=".azw3",
        overwrite=overwrite,
    )
    warnings: list[str] = []
    if source_ext == ".pdf":
        warnings.append(t("pdf_badge_hint"))

    ebook_meta_exe = find_ebook_meta(calibre_exe)

    with tempfile.TemporaryDirectory(prefix="kindle_cleaner_") as tmp_str:
        tmp_dir = Path(tmp_str)

        if cancel_event is not None and cancel_event.is_set():
            raise ConversionCancelledError()

        # Detect TXT/HTML encoding automatically
        detected_encoding: str | None = None
        if source_ext in TEXT_INPUT_EXTENSIONS:
            detected_encoding = detect_txt_encoding(source_path)
            logger.info("Detected encoding %s for %s", detected_encoding, source_path.name)

        # Probe existing metadata & cover so we only fill what's missing
        meta = probe_metadata(ebook_meta_exe, source_path, tmp_dir)
        parsed_author, parsed_title = parse_author_title_from_filename(source_path)
        final_title = (
            custom_title.strip()
            if custom_title is not None and custom_title.strip()
            else (meta.title.strip() or parsed_title)
        )
        final_authors = (
            custom_author.strip()
            if custom_author is not None
            else (meta.authors.strip() or (parsed_author or ""))
        )

        cover_path: Path | None = None
        if (effective_rules.get("fill_metadata", False) or profile == "none") and not meta.has_cover:
            cover_path = generate_fallback_cover(
                final_title,
                final_authors or None,
                tmp_dir / "fallback_cover.png",
            )

        sr_file = write_search_replace_file(
            effective_rules,
            tmp_dir / "search_replace.txt",
        )

        # Write to temp output first, then move atomically to final_output so partial files never pollute target_dir
        tmp_azw3 = tmp_dir / "output.azw3"

        use_two_stage = needs_epub_postprocessing(effective_rules, profile)

        if use_two_stage:
            if progress_callback:
                progress_callback("stage1_epub")
            stage1_epub = tmp_dir / "stage1.epub"
            stage1_args = build_calibre_args(
                source_path,
                stage1_epub,
                source_ext,
                effective_rules,
                profile,
                input_encoding=detected_encoding,
                search_replace_file=sr_file,
                meta=meta,
                cover_path=cover_path,
                original_source_path=source_path,
                is_azw3_stage=False,
                custom_title=custom_title,
                custom_author=custom_author,
            )
            _run_ebook_convert(calibre_exe, stage1_args, source_path, cancel_event)

            if progress_callback:
                progress_callback("stage2_clean_epub")
            cleaned_epub = tmp_dir / "cleaned.epub"
            clean_epub(stage1_epub, cleaned_epub, effective_rules, profile)

            if progress_callback:
                progress_callback("stage3_azw3")
            # On final EPUB -> AZW3 step, apply TOC/filter-css/first-image removal without re-unwrapping
            stage2_rules = {
                "build_toc": effective_rules.get("build_toc", False),
                "filter_css": effective_rules.get("filter_css", False),
                "remove_first_image": effective_rules.get("remove_first_image", False),
                "fix_margins": effective_rules.get("fix_margins", False),
                "normalize_indents": effective_rules.get("normalize_indents", False),
                "fill_metadata": effective_rules.get("fill_metadata", False),
            }
            stage2_args = build_calibre_args(
                cleaned_epub,
                tmp_azw3,
                ".epub",
                stage2_rules,
                profile,
                meta=meta,
                cover_path=cover_path,
                original_source_path=source_path,
                is_azw3_stage=True,
                custom_title=custom_title,
                custom_author=custom_author,
            )
            _run_ebook_convert(calibre_exe, stage2_args, source_path, cancel_event)
        else:
            if progress_callback:
                progress_callback("stage_single")
            single_args = build_calibre_args(
                source_path,
                tmp_azw3,
                source_ext,
                effective_rules,
                profile,
                input_encoding=detected_encoding,
                search_replace_file=sr_file,
                meta=meta,
                cover_path=cover_path,
                original_source_path=source_path,
                is_azw3_stage=True,
                custom_title=custom_title,
                custom_author=custom_author,
            )
            _run_ebook_convert(calibre_exe, single_args, source_path, cancel_event)

        if not tmp_azw3.is_file():
            raise ConversionError(t("err_unknown", name=source_path.name), "output.azw3 not created")

        final_output = _atomic_install_output(
            tmp_azw3,
            final_output,
            source_path=source_path,
            custom_stem=custom_output_stem,
            output_dir=output_dir,
        )

        # Also produce an EPUB twin with the same cleaning (best effort; AZW3 stays the primary result)
        epub_output: Path | None = None
        tmp_epub = tmp_dir / "output.epub"
        if use_two_stage:
            epub_args = build_calibre_args(
                cleaned_epub,
                tmp_epub,
                ".epub",
                stage2_rules,
                profile,
                meta=meta,
                cover_path=cover_path,
                original_source_path=source_path,
                is_azw3_stage=True,
                custom_title=custom_title,
                custom_author=custom_author,
            )
        else:
            epub_args = build_calibre_args(
                source_path,
                tmp_epub,
                source_ext,
                effective_rules,
                profile,
                input_encoding=detected_encoding,
                search_replace_file=sr_file,
                meta=meta,
                cover_path=cover_path,
                original_source_path=source_path,
                is_azw3_stage=True,
                custom_title=custom_title,
                custom_author=custom_author,
            )
        try:
            _run_ebook_convert(calibre_exe, epub_args, source_path, cancel_event)
            if tmp_epub.is_file():
                epub_target = build_named_output_path(
                    source_path,
                    custom_output_stem,
                    output_dir=output_dir,
                    ext=".epub",
                    overwrite=overwrite,
                )
                epub_output = _atomic_install_output(
                    tmp_epub,
                    epub_target,
                    source_path=source_path,
                    custom_stem=custom_output_stem,
                    output_dir=output_dir,
                    ext=".epub",
                )
        except ConversionCancelledError:
            raise
        except ConversionError as exc:
            logger.warning("EPUB twin conversion failed for %s: %s", source_path, exc)

        # Optional Compare mode: also keep an uncleaned copy alongside
        uncleaned_output: Path | None = None
        if keep_uncleaned_copy and profile != "none":
            uncleaned_output = build_named_output_path(
                source_path,
                custom_output_stem,
                output_dir=output_dir,
                suffix_tag=" (без чистки)",
                ext=".azw3",
                overwrite=overwrite,
            )
            tmp_raw_azw3 = tmp_dir / "raw.azw3"
            raw_args = build_calibre_args(
                source_path,
                tmp_raw_azw3,
                source_ext,
                get_profile_rules("none"),
                "none",
                input_encoding=detected_encoding,
                meta=meta,
                cover_path=cover_path,
                original_source_path=source_path,
                is_azw3_stage=True,
                custom_title=custom_title,
                custom_author=custom_author,
            )
            _run_ebook_convert(calibre_exe, raw_args, source_path, cancel_event)
            if tmp_raw_azw3.is_file():
                uncleaned_output = _atomic_install_output(
                    tmp_raw_azw3,
                    uncleaned_output,
                    source_path=source_path,
                    custom_stem=custom_output_stem,
                    output_dir=output_dir,
                    suffix_tag=" (без чистки)",
                )

    return ConversionResult(
        source_path=source_path,
        output_path=final_output,
        uncleaned_path=uncleaned_output,
        warnings=warnings,
        title=final_title,
        authors=final_authors,
        had_source_cover=meta.has_cover,
        epub_path=epub_output,
    )


def update_converted_book_metadata(
    *,
    source_path: Path,
    output_path: Path,
    uncleaned_path: Path | None = None,
    title: str,
    authors: str,
    had_source_cover: bool = False,
    rename_file: bool = False,
    output_dir: Path | None = None,
    ebook_convert_path: Path | None = None,
) -> ConversionResult:
    """Update title, authors, fallback cover, and optionally filename of an already-converted AZW3."""
    clean_title = title.strip()
    clean_authors = authors.strip()
    if not clean_title:
        raise ConversionError(t("err_title_empty"))

    if not output_path.is_file():
        raise ConversionError(t("err_file_not_found", name=output_path.name))

    calibre_exe = ebook_convert_path or find_ebook_convert()
    if calibre_exe is None or not calibre_exe.is_file():
        raise CalibreNotFoundError()

    ebook_meta_exe = find_ebook_meta(calibre_exe)
    if ebook_meta_exe is None or not ebook_meta_exe.is_file():
        raise CalibreNotFoundError()

    with tempfile.TemporaryDirectory(prefix="kindle_cleaner_meta_") as tmp_str:
        tmp_dir = Path(tmp_str)
        cover_path: Path | None = None
        if not had_source_cover:
            cover_path = generate_fallback_cover(
                clean_title,
                clean_authors or None,
                tmp_dir / "fallback_cover.png",
            )

        write_ebook_metadata(
            ebook_meta_exe,
            output_path,
            title=clean_title,
            authors=clean_authors,
            cover_path=cover_path,
        )

        new_output_path = output_path
        new_uncleaned_path = uncleaned_path

        epub_twin = output_path.with_suffix(".epub")
        if epub_twin.is_file():
            try:
                write_ebook_metadata(
                    ebook_meta_exe,
                    epub_twin,
                    title=clean_title,
                    authors=clean_authors,
                    cover_path=cover_path,
                )
            except ConversionError as exc:
                logger.warning("EPUB twin metadata update failed for %s: %s", epub_twin, exc)
        if uncleaned_path is not None and uncleaned_path.is_file():
            write_ebook_metadata(
                ebook_meta_exe,
                uncleaned_path,
                title=clean_title,
                authors=clean_authors,
                cover_path=cover_path,
            )

        if rename_file:
            target_dir = output_dir if output_dir is not None else output_path.parent
            stem = compose_book_stem(clean_authors, clean_title)
            desired_output = build_named_output_path(
                source_path,
                stem,
                output_dir=target_dir,
                ext=".azw3",
                exclude_existing=output_path,
                overwrite=True,
            )
            if os.path.normcase(str(desired_output.resolve())) != os.path.normcase(str(output_path.resolve())):
                os.replace(output_path, desired_output)
                new_output_path = desired_output
                if epub_twin.is_file():
                    try:
                        os.replace(epub_twin, desired_output.with_suffix(".epub"))
                    except OSError as exc:
                        logger.warning("Could not rename EPUB twin %s: %s", epub_twin, exc)

            if uncleaned_path is not None and uncleaned_path.is_file():
                desired_uncleaned = build_named_output_path(
                    source_path,
                    stem,
                    output_dir=target_dir,
                    suffix_tag=" (без чистки)",
                    ext=".azw3",
                    exclude_existing=uncleaned_path,
                    overwrite=True,
                )
                if os.path.normcase(str(desired_uncleaned.resolve())) != os.path.normcase(str(uncleaned_path.resolve())):
                    os.replace(uncleaned_path, desired_uncleaned)
                    new_uncleaned_path = desired_uncleaned

    return ConversionResult(
        source_path=source_path,
        output_path=new_output_path,
        uncleaned_path=new_uncleaned_path,
        title=clean_title,
        authors=clean_authors,
        had_source_cover=had_source_cover,
    )
