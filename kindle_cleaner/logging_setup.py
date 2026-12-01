"""Logging setup writing rotating UTF-8 logs to %APPDATA%\\KindleCleaner\\logs."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from kindle_cleaner.paths import get_logs_dir

_LOGGER_NAME = "kindle_cleaner"


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure application file logger once and return it."""
    logger = logging.getLogger(_LOGGER_NAME)
    if logger.handlers:
        return logger

    logger.setLevel(level)
    logger.propagate = False

    log_file = get_logs_dir() / "app.log"
    handler = RotatingFileHandler(
        log_file,
        maxBytes=2 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    return logger


def get_logger() -> logging.Logger:
    """Return the configured application logger."""
    logger = logging.getLogger(_LOGGER_NAME)
    if not logger.handlers:
        return setup_logging()
    return logger
