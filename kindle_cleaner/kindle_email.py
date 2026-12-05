"""SMTP e-mail delivery for converted e-books (Send to Kindle)."""

from __future__ import annotations

import json
import mimetypes
import os
import smtplib
import socket
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path

from kindle_cleaner.errors import ConversionError
from kindle_cleaner.logging_setup import get_logger
from kindle_cleaner.paths import get_app_data_dir, get_executable_dir

logger = get_logger()

DEFAULT_SMTP_HOST = "smtp.gmail.com"
DEFAULT_SMTP_PORT = 587
DEFAULT_KINDLE_EMAIL = "maxim13042002_send@kindle.com"
DEFAULT_TIMEOUT_SECONDS = 30.0
MAX_ATTACHMENT_SIZE_BYTES = 25 * 1024 * 1024  # 25 MB typical SMTP / Send to Kindle limit

ALLOWED_SEND_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".epub",
        ".pdf",
        ".txt",
        ".rtf",
        ".html",
        ".htm",
        ".docx",
        ".doc",
        ".mobi",
    }
)

PLACEHOLDER_PASSWORDS: frozenset[str] = frozenset(
    {
        "",
        "your-16-char-app-password",
        "changeme",
        "password",
    }
)


class KindleEmailError(ConversionError):
    """Error raised when SMTP config, attachment validation, or email delivery fails."""


@dataclass
class SmtpConfig:
    smtp_host: str = DEFAULT_SMTP_HOST
    smtp_port: int = DEFAULT_SMTP_PORT
    sender_email: str = ""
    app_password: str = ""
    kindle_email: str = DEFAULT_KINDLE_EMAIL
    auto_send_after_convert: bool = False
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    max_size_bytes: int = MAX_ATTACHMENT_SIZE_BYTES


@dataclass
class EmailSendResult:
    file_path: Path
    recipient: str
    size_bytes: int
    message: str


def get_smtp_config_path() -> Path:
    """Return path to smtp_config.json (executable/project dir first, then %APPDATA%)."""
    local_candidate = get_executable_dir() / "smtp_config.json"
    if local_candidate.is_file():
        return local_candidate
    appdata_candidate = get_app_data_dir() / "smtp_config.json"
    if appdata_candidate.is_file():
        return appdata_candidate
    return local_candidate


def _parse_bool(value: object, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            return True
        if lowered in ("0", "false", "no", "off", ""):
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _parse_int(value: object, default: int) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _parse_float(value: object, default: float) -> float:
    try:
        parsed = float(value)  # type: ignore[arg-type]
        return parsed if parsed > 0 else default
    except (TypeError, ValueError):
        return default


def load_smtp_config(path: Path | None = None) -> SmtpConfig:
    """Load SMTP config from JSON file and optional environment variable overrides."""
    config = SmtpConfig()
    target = path or get_smtp_config_path()

    if target.is_file():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                host = str(raw.get("smtp_host", config.smtp_host) or "").strip()
                if host:
                    config.smtp_host = host
                config.smtp_port = _parse_int(raw.get("smtp_port"), config.smtp_port)
                config.sender_email = str(raw.get("sender_email", "") or "").strip()
                config.app_password = str(raw.get("app_password", "") or "").strip()
                kindle = str(raw.get("kindle_email", config.kindle_email) or "").strip()
                if kindle:
                    config.kindle_email = kindle
                config.auto_send_after_convert = _parse_bool(
                    raw.get("auto_send_after_convert"),
                    default=False,
                )
                if "timeout_seconds" in raw:
                    config.timeout_seconds = _parse_float(
                        raw.get("timeout_seconds"),
                        DEFAULT_TIMEOUT_SECONDS,
                    )
                if "max_size_bytes" in raw:
                    parsed_max = _parse_int(raw.get("max_size_bytes"), MAX_ATTACHMENT_SIZE_BYTES)
                    if parsed_max > 0:
                        config.max_size_bytes = parsed_max
        except Exception as exc:
            logger.warning("Failed to read SMTP config from %s: %s", target, exc)

    # Environment variable overrides
    if env_host := os.environ.get("KINDLE_SMTP_HOST", "").strip():
        config.smtp_host = env_host
    if env_port := os.environ.get("KINDLE_SMTP_PORT", "").strip():
        config.smtp_port = _parse_int(env_port, config.smtp_port)
    if env_sender := os.environ.get("KINDLE_SENDER_EMAIL", "").strip():
        config.sender_email = env_sender
    if env_password := os.environ.get("KINDLE_APP_PASSWORD", "").strip():
        config.app_password = env_password
    if env_kindle := os.environ.get("KINDLE_EMAIL", "").strip():
        config.kindle_email = env_kindle
    if "KINDLE_AUTO_SEND_AFTER_CONVERT" in os.environ:
        config.auto_send_after_convert = _parse_bool(
            os.environ.get("KINDLE_AUTO_SEND_AFTER_CONVERT"),
            default=config.auto_send_after_convert,
        )

    return config


def _looks_like_email(address: str) -> bool:
    addr = address.strip()
    if "@" not in addr or " " in addr:
        return False
    local, _, domain = addr.partition("@")
    return bool(local) and "." in domain and not domain.startswith(".") and not domain.endswith(".")


def validate_smtp_config(config: SmtpConfig) -> list[str]:
    """Return a list of human-readable Russian validation error strings (empty if valid)."""
    errors: list[str] = []

    if not config.smtp_host or not config.smtp_host.strip():
        errors.append("Не указан SMTP-сервер (smtp_host).")

    if not isinstance(config.smtp_port, int) or isinstance(config.smtp_port, bool) or not (1 <= config.smtp_port <= 65535):
        errors.append("Некорректный SMTP-порт (smtp_port должен быть от 1 до 65535).")

    if not _looks_like_email(config.sender_email):
        errors.append("Некорректный или пустой адрес отправителя (sender_email).")

    if config.app_password.strip().lower() in PLACEHOLDER_PASSWORDS:
        errors.append("Не указан пароль приложения (app_password) в smtp_config.json.")

    if not _looks_like_email(config.kindle_email):
        errors.append("Некорректный адрес Kindle (kindle_email).")

    return errors


def validate_file_for_email(
    file_path: Path,
    max_size_bytes: int = MAX_ATTACHMENT_SIZE_BYTES,
) -> int:
    """Validate existence, extension, and size before emailing. Returns file size in bytes."""
    if not file_path.is_file():
        raise KindleEmailError(f"Файл для отправки не найден: {file_path.name}")

    ext = file_path.suffix.lower()
    if ext not in ALLOWED_SEND_EXTENSIONS:
        if ext == ".azw3":
            raise KindleEmailError(
                f"Формат .azw3 не поддерживается Send to Kindle по почте ({file_path.name}). "
                "Используй .epub."
            )
        raise KindleEmailError(
            f"Расширение {ext or '(без расширения)'} не поддерживается для отправки на Kindle. "
            f"Допустимые форматы: {', '.join(sorted(ALLOWED_SEND_EXTENSIONS))}."
        )

    size_bytes = file_path.stat().st_size
    if size_bytes <= 0:
        raise KindleEmailError(f"Файл «{file_path.name}» пуст (0 байт) и не может быть отправлен.")

    if size_bytes > max_size_bytes:
        size_mb = size_bytes / (1024 * 1024)
        limit_mb = max_size_bytes / (1024 * 1024)
        raise KindleEmailError(
            f"Файл «{file_path.name}» слишком большой ({size_mb:.1f} МБ) — "
            f"превышен лимит вложения ({limit_mb:.0f} МБ) для почты / Send to Kindle."
        )

    return size_bytes


def _resolve_mime_type(file_path: Path) -> tuple[str, str]:
    ext = file_path.suffix.lower()
    if ext == ".epub":
        return "application", "epub+zip"
    guessed, _ = mimetypes.guess_type(str(file_path))
    if guessed and "/" in guessed:
        maintype, subtype = guessed.split("/", 1)
        return maintype, subtype
    return "application", "octet-stream"


def build_kindle_email_message(file_path: Path, config: SmtpConfig) -> EmailMessage:
    """Build an EmailMessage with From, To, Subject, and the book attachment."""
    msg = EmailMessage()
    msg["From"] = config.sender_email.strip()
    msg["To"] = config.kindle_email.strip()
    msg["Subject"] = f"KindleCleaner: {file_path.stem}"
    msg.set_content(f"Книга «{file_path.name}» подготовлена в KindleCleaner и отправлена на Kindle.")

    maintype, subtype = _resolve_mime_type(file_path)
    payload = file_path.read_bytes()
    msg.add_attachment(
        payload,
        maintype=maintype,
        subtype=subtype,
        filename=file_path.name,
    )
    return msg


def send_file_to_kindle_email(
    file_path: Path,
    config: SmtpConfig | None = None,
    *,
    config_path: Path | None = None,
) -> EmailSendResult:
    """Validate config and file, then send the file to Kindle over SMTP."""
    cfg = config if config is not None else load_smtp_config(config_path)

    issues = validate_smtp_config(cfg)
    if issues:
        raise KindleEmailError("Неверная конфигурация SMTP: " + " ".join(issues))

    size_bytes = validate_file_for_email(file_path, max_size_bytes=cfg.max_size_bytes)
    msg = build_kindle_email_message(file_path, cfg)

    ssl_context = ssl.create_default_context()
    try:
        if cfg.smtp_port == 465:
            with smtplib.SMTP_SSL(
                cfg.smtp_host.strip(),
                cfg.smtp_port,
                timeout=cfg.timeout_seconds,
                context=ssl_context,
            ) as smtp:
                smtp.ehlo()
                smtp.login(cfg.sender_email.strip(), cfg.app_password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(
                cfg.smtp_host.strip(),
                cfg.smtp_port,
                timeout=cfg.timeout_seconds,
            ) as smtp:
                smtp.ehlo()
                smtp.starttls(context=ssl_context)
                smtp.ehlo()
                smtp.login(cfg.sender_email.strip(), cfg.app_password)
                smtp.send_message(msg)
    except smtplib.SMTPAuthenticationError as exc:
        raise KindleEmailError(
            "Ошибка авторизации SMTP: проверь sender_email и app_password (пароль приложения).",
            technical_detail=f"SMTPAuthenticationError code={exc.smtp_code}",
        ) from exc
    except (TimeoutError, socket.timeout) as exc:
        raise KindleEmailError(
            f"Превышен таймаут подключения к SMTP-серверу {cfg.smtp_host}:{cfg.smtp_port}.",
            technical_detail=repr(exc),
        ) from exc
    except smtplib.SMTPConnectError as exc:
        raise KindleEmailError(
            f"Не удалось подключиться к SMTP-серверу {cfg.smtp_host}:{cfg.smtp_port}.",
            technical_detail=repr(exc),
        ) from exc
    except smtplib.SMTPException as exc:
        raise KindleEmailError(
            f"Ошибка SMTP при отправке на {cfg.kindle_email}: {exc}",
            technical_detail=type(exc).__name__,
        ) from exc
    except OSError as exc:
        raise KindleEmailError(
            f"Сетевая ошибка при отправке на {cfg.kindle_email}: {exc}",
            technical_detail=repr(exc),
        ) from exc

    logger.info("Sent %s (%d bytes) to %s via %s:%d", file_path.name, size_bytes, cfg.kindle_email, cfg.smtp_host, cfg.smtp_port)
    return EmailSendResult(
        file_path=file_path,
        recipient=cfg.kindle_email.strip(),
        size_bytes=size_bytes,
        message=f"Отправлено на {cfg.kindle_email.strip()}: {file_path.name}",
    )
