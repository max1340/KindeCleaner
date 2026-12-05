"""Entry point for KindleCleaner («Книги для Kindle»).

Enables Windows HiDPI awareness, handles context-menu CLI file arguments,
and launches either headless context-menu conversion or the CustomTkinter GUI.
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path


def _enable_windows_dpi_awareness() -> None:
    """Enable Per-Monitor V2 / System DPI awareness before initializing Tk."""
    if sys.platform != "win32":
        return
    try:
        # Process_Per_Monitor_DPI_Aware = 2
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


_enable_windows_dpi_awareness()

from kindle_cleaner import APP_DISPLAY_NAME, APP_VERSION  # noqa: E402
from kindle_cleaner.calibre import cleanup_preview_cache  # noqa: E402
from kindle_cleaner.config import load_settings  # noqa: E402
from kindle_cleaner.converter import convert_book  # noqa: E402
from kindle_cleaner.errors import ConversionError  # noqa: E402
from kindle_cleaner.i18n import t  # noqa: E402
from kindle_cleaner.kindle_device import (  # noqa: E402
    detect_kindle,
    find_existing_book_on_kindle,
    send_to_kindle,
)
from kindle_cleaner.kindle_email import (  # noqa: E402
    KindleEmailError,
    load_smtp_config,
    send_file_to_kindle_email,
)
from kindle_cleaner.logging_setup import setup_logging  # noqa: E402
from kindle_cleaner.notifications import show_windows_toast  # noqa: E402
from kindle_cleaner.updater import cleanup_old_executables  # noqa: E402


def _run_headless_context_menu(files: list[Path]) -> int:
    """Convert files passed via Explorer context menu without opening the main window."""
    settings = load_settings()
    lang = settings.language
    profile = settings.default_profile
    rules = settings.get_effective_rules(profile)
    exit_code = 0

    for source in files:
        try:
            result = convert_book(
                source,
                profile=profile,
                enabled_rules=rules,
                output_dir=settings.resolve_output_dir(source),
                keep_uncleaned_copy=settings.keep_uncleaned_copy,
            )
            sent_to_kindle = False
            dup_on_kindle_name: str | None = None
            sent_name = result.output_path.name
            if settings.auto_send_to_kindle:
                dev = detect_kindle(target_subdir=settings.kindle_target_folder, allow_mtp_probe=True)
                if dev is not None:
                    existing = find_existing_book_on_kindle(
                        result.output_path,
                        device=dev,
                        target_subdir=settings.kindle_target_folder,
                        book_title=result.title,
                        book_author=result.authors,
                    )
                    if existing is not None:
                        dup_on_kindle_name = existing.matched_name
                    else:
                        try:
                            dest = send_to_kindle(
                                result.output_path,
                                device=dev,
                                target_subdir=settings.kindle_target_folder,
                            )
                            sent_name = dest.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
                            sent_to_kindle = True
                        except ConversionError:
                            pass

            if dup_on_kindle_name is not None:
                show_windows_toast(
                    t("toast_ctx_dup_kindle_title", lang),
                    t("toast_ctx_dup_kindle_body", lang, name=dup_on_kindle_name),
                )
            else:
                body_key = "toast_ctx_done_kindle_body" if sent_to_kindle else "toast_ctx_done_body"
                show_windows_toast(
                    t("toast_ctx_done_title", lang),
                    t(body_key, lang, name=sent_name),
                )

            smtp_cfg = load_smtp_config()
            if smtp_cfg.auto_send_after_convert and result.epub_path is not None and result.epub_path.is_file():
                try:
                    email_res = send_file_to_kindle_email(result.epub_path, config=smtp_cfg)
                    show_windows_toast(
                        t("toast_ctx_done_title", lang),
                        t("toast_email_sent", lang, recipient=email_res.recipient, name=result.epub_path.name),
                    )
                except KindleEmailError as exc:
                    show_windows_toast(
                        t("toast_ctx_error_title", lang),
                        t("toast_email_error", lang, error=exc.user_message),
                    )
                except Exception:
                    show_windows_toast(
                        t("toast_ctx_error_title", lang),
                        t("toast_email_error", lang, error=t("err_unknown", lang)),
                    )
        except ConversionError as exc:
            exit_code = 1
            show_windows_toast(t("toast_ctx_error_title", lang), exc.user_message)
        except Exception:
            exit_code = 1
            show_windows_toast(t("toast_ctx_error_title", lang), t("err_unknown", lang))

    return exit_code


def main(argv: list[str] | None = None) -> int:
    logger = setup_logging()
    cleanup_old_executables()
    cleanup_preview_cache()
    args = list(sys.argv[1:] if argv is None else argv)

    if any(arg in ("--version", "-V") for arg in args):
        print(f"{APP_DISPLAY_NAME} {APP_VERSION}")
        return 0

    if any(arg in ("--help", "-h") for arg in args):
        print(
            f"{APP_DISPLAY_NAME} {APP_VERSION} — конвертер книг в AZW3 для Kindle\n"
            "Использование:\n"
            "  KindleCleaner [файл1 файл2 ...]      Запуск GUI или конвертация из контекстного меню\n"
            "  KindleCleaner --send-email <файл>    Отправить .epub (или другой поддерживаемый файл) на Kindle по SMTP"
        )
        return 0

    if "--send-email" in args:
        idx = args.index("--send-email")
        if idx + 1 >= len(args) or args[idx + 1].startswith("-"):
            print("Ошибка отправки: укажи путь к файлу после --send-email")
            return 1
        target_file = Path(args[idx + 1])
        try:
            res = send_file_to_kindle_email(target_file)
            print(res.message)
            return 0
        except KindleEmailError as exc:
            print(f"Ошибка отправки: {exc.user_message}")
            return 1
        except Exception as exc:
            logger.exception("Unexpected error during --send-email for %s", target_file)
            print(f"Ошибка отправки: {exc}")
            return 1

    file_args = [Path(a) for a in args if not a.startswith("-")]
    if file_args:
        settings = load_settings()
        if settings.auto_close_context_menu:
            from kindle_cleaner.calibre import find_ebook_convert

            if find_ebook_convert() is not None:
                logger.info("Running headless context-menu conversion for %d file(s)", len(file_args))
                return _run_headless_context_menu(file_args)

    from kindle_cleaner.gui.app import KindleCleanerApp

    app = KindleCleanerApp(initial_files=file_args or None)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
