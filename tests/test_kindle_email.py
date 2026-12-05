"""Unit tests for kindle_cleaner.kindle_email and CLI --send-email."""

from __future__ import annotations

import json
import smtplib
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import main as app_main
from kindle_cleaner.kindle_email import (
    DEFAULT_KINDLE_EMAIL,
    DEFAULT_SMTP_HOST,
    DEFAULT_SMTP_PORT,
    KindleEmailError,
    SmtpConfig,
    build_kindle_email_message,
    load_smtp_config,
    send_file_to_kindle_email,
    validate_file_for_email,
    validate_smtp_config,
)


def _valid_config(**overrides: object) -> SmtpConfig:
    cfg = SmtpConfig(
        smtp_host="smtp.gmail.com",
        smtp_port=587,
        sender_email="reader@gmail.com",
        app_password="abcd efgh ijkl mnop",
        kindle_email="maxim13042002_send@kindle.com",
        auto_send_after_convert=False,
    )
    for key, val in overrides.items():
        setattr(cfg, key, val)
    return cfg


def test_load_smtp_config_defaults_when_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "KINDLE_SMTP_HOST",
        "KINDLE_SMTP_PORT",
        "KINDLE_SENDER_EMAIL",
        "KINDLE_APP_PASSWORD",
        "KINDLE_EMAIL",
        "KINDLE_AUTO_SEND_AFTER_CONVERT",
    ):
        monkeypatch.delenv(var, raising=False)

    cfg = load_smtp_config(tmp_path / "nonexistent.json")
    assert cfg.smtp_host == DEFAULT_SMTP_HOST
    assert cfg.smtp_port == DEFAULT_SMTP_PORT
    assert cfg.kindle_email == DEFAULT_KINDLE_EMAIL
    assert cfg.sender_email == ""
    assert cfg.app_password == ""
    assert cfg.auto_send_after_convert is False


def test_load_smtp_config_from_json_and_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = tmp_path / "smtp_config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "smtp_host": "smtp.example.com",
                "smtp_port": 465,
                "sender_email": "from_file@example.com",
                "app_password": "file-password-1234",
                "kindle_email": "custom@kindle.com",
                "auto_send_after_convert": False,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("KINDLE_AUTO_SEND_AFTER_CONVERT", "true")
    monkeypatch.setenv("KINDLE_SENDER_EMAIL", "from_env@example.com")

    cfg = load_smtp_config(cfg_path)
    assert cfg.smtp_host == "smtp.example.com"
    assert cfg.smtp_port == 465
    assert cfg.sender_email == "from_env@example.com"
    assert cfg.app_password == "file-password-1234"
    assert cfg.kindle_email == "custom@kindle.com"
    assert cfg.auto_send_after_convert is True


def test_load_smtp_config_corrupt_json_falls_back_to_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("KINDLE_SMTP_HOST", raising=False)
    cfg_path = tmp_path / "smtp_config.json"
    cfg_path.write_text("{not valid json", encoding="utf-8")

    cfg = load_smtp_config(cfg_path)
    assert cfg.smtp_host == DEFAULT_SMTP_HOST
    assert cfg.smtp_port == DEFAULT_SMTP_PORT
    assert cfg.auto_send_after_convert is False


def test_validate_smtp_config_cases() -> None:
    assert validate_smtp_config(_valid_config()) == []

    bad_cfg = _valid_config(
        smtp_host="",
        smtp_port=70000,
        sender_email="invalid-email",
        app_password="your-16-char-app-password",
        kindle_email="bad@",
    )
    issues = validate_smtp_config(bad_cfg)
    assert len(issues) == 5


def test_validate_file_for_email_checks_existence_ext_and_size(tmp_path: Path) -> None:
    missing = tmp_path / "missing.epub"
    with pytest.raises(KindleEmailError, match="не найден"):
        validate_file_for_email(missing)

    azw3 = tmp_path / "book.azw3"
    azw3.write_bytes(b"AZW3DATA")
    with pytest.raises(KindleEmailError, match=".epub"):
        validate_file_for_email(azw3)

    empty = tmp_path / "empty.epub"
    empty.write_bytes(b"")
    with pytest.raises(KindleEmailError, match="пуст"):
        validate_file_for_email(empty)

    big = tmp_path / "big.epub"
    big.write_bytes(b"x" * 200)
    with pytest.raises(KindleEmailError, match="слишком большой"):
        validate_file_for_email(big, max_size_bytes=100)

    valid = tmp_path / "book.epub"
    valid.write_bytes(b"EPUBCONTENT")
    assert validate_file_for_email(valid, max_size_bytes=100) == 11


def test_build_kindle_email_message_headers_and_attachment(tmp_path: Path) -> None:
    epub_path = tmp_path / "Dune.epub"
    payload = b"PK\x03\x04fake-epub-bytes"
    epub_path.write_bytes(payload)
    cfg = _valid_config()

    msg = build_kindle_email_message(epub_path, cfg)
    assert msg["From"] == "reader@gmail.com"
    assert msg["To"] == "maxim13042002_send@kindle.com"
    assert "Dune" in msg["Subject"]

    attachments = list(msg.iter_attachments())
    assert len(attachments) == 1
    att = attachments[0]
    assert att.get_filename() == "Dune.epub"
    assert att.get_content_type() == "application/epub+zip"
    assert att.get_payload(decode=True) == payload


def test_send_file_to_kindle_email_starttls_success(tmp_path: Path) -> None:
    epub_path = tmp_path / "book.epub"
    epub_path.write_bytes(b"EPUBDATA")
    cfg = _valid_config(smtp_port=587, timeout_seconds=15.0)

    mock_smtp = MagicMock()
    mock_smtp.__enter__.return_value = mock_smtp
    mock_smtp.__exit__.return_value = False

    with patch("kindle_cleaner.kindle_email.smtplib.SMTP", return_value=mock_smtp) as smtp_cls:
        result = send_file_to_kindle_email(epub_path, config=cfg)

    smtp_cls.assert_called_once_with("smtp.gmail.com", 587, timeout=15.0)
    mock_smtp.starttls.assert_called_once()
    mock_smtp.login.assert_called_once_with("reader@gmail.com", "abcd efgh ijkl mnop")
    mock_smtp.send_message.assert_called_once()
    assert result.recipient == "maxim13042002_send@kindle.com"
    assert result.size_bytes == 8
    assert "book.epub" in result.message


def test_send_file_to_kindle_email_ssl_465_success(tmp_path: Path) -> None:
    epub_path = tmp_path / "book.epub"
    epub_path.write_bytes(b"EPUBDATA")
    cfg = _valid_config(smtp_port=465)

    mock_ssl = MagicMock()
    mock_ssl.__enter__.return_value = mock_ssl
    mock_ssl.__exit__.return_value = False

    with patch("kindle_cleaner.kindle_email.smtplib.SMTP_SSL", return_value=mock_ssl) as ssl_cls:
        result = send_file_to_kindle_email(epub_path, config=cfg)

    ssl_cls.assert_called_once()
    mock_ssl.login.assert_called_once_with("reader@gmail.com", "abcd efgh ijkl mnop")
    mock_ssl.send_message.assert_called_once()
    assert result.recipient == "maxim13042002_send@kindle.com"


def test_send_file_to_kindle_email_auth_error_does_not_leak_password(tmp_path: Path) -> None:
    epub_path = tmp_path / "book.epub"
    epub_path.write_bytes(b"EPUBDATA")
    secret = "super-secret-app-pw"
    cfg = _valid_config(app_password=secret)

    mock_smtp = MagicMock()
    mock_smtp.__enter__.return_value = mock_smtp
    mock_smtp.__exit__.return_value = False
    mock_smtp.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Username and Password not accepted")

    with patch("kindle_cleaner.kindle_email.smtplib.SMTP", return_value=mock_smtp):
        with pytest.raises(KindleEmailError) as exc_info:
            send_file_to_kindle_email(epub_path, config=cfg)

    assert "авторизации" in exc_info.value.user_message
    assert secret not in exc_info.value.user_message
    assert secret not in exc_info.value.technical_detail


def test_send_file_to_kindle_email_timeout_and_network_error(tmp_path: Path) -> None:
    epub_path = tmp_path / "book.epub"
    epub_path.write_bytes(b"EPUBDATA")
    cfg = _valid_config()

    with patch("kindle_cleaner.kindle_email.smtplib.SMTP", side_effect=TimeoutError("timed out")):
        with pytest.raises(KindleEmailError, match="таймаут"):
            send_file_to_kindle_email(epub_path, config=cfg)

    with patch("kindle_cleaner.kindle_email.smtplib.SMTP", side_effect=OSError("network unreachable")):
        with pytest.raises(KindleEmailError, match="Сетевая ошибка"):
            send_file_to_kindle_email(epub_path, config=cfg)


def test_cli_send_email_flag(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    epub_path = tmp_path / "sample.epub"
    epub_path.write_bytes(b"EPUBDATA")

    with patch("main.send_file_to_kindle_email") as mock_send:
        mock_send.return_value = MagicMock(message="Отправлено на maxim13042002_send@kindle.com: sample.epub")
        rc = app_main.main(["--send-email", str(epub_path)])

    assert rc == 0
    assert "Отправлено на maxim13042002_send@kindle.com" in capsys.readouterr().out

    with patch("main.send_file_to_kindle_email", side_effect=KindleEmailError("Неверная конфигурация")):
        rc_err = app_main.main(["--send-email", str(epub_path)])

    assert rc_err == 1
    assert "Ошибка отправки" in capsys.readouterr().out
