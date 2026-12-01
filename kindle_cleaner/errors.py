"""User-friendly error hierarchy and Calibre stderr classifier."""

from __future__ import annotations

from pathlib import Path

from kindle_cleaner.i18n import t


class ConversionError(Exception):
    """Base error with a clear Russian user-facing message."""

    def __init__(self, user_message: str, technical_detail: str = "") -> None:
        super().__init__(user_message)
        self.user_message = user_message
        self.technical_detail = technical_detail


class CalibreNotFoundError(ConversionError):
    def __init__(self) -> None:
        super().__init__(t("err_calibre_missing"))


class UnsupportedFormatError(ConversionError):
    def __init__(self, ext: str) -> None:
        super().__init__(t("err_unsupported", ext=ext or "?"))


class AlreadyAzw3Error(ConversionError):
    def __init__(self) -> None:
        super().__init__(t("err_already_azw3"))


class DrmProtectedError(ConversionError):
    def __init__(self, detail: str = "") -> None:
        super().__init__(t("err_drm"), detail)


class CorruptFileError(ConversionError):
    def __init__(self, detail: str = "") -> None:
        super().__init__(t("err_corrupt"), detail)


class DiskSpaceError(ConversionError):
    def __init__(self, detail: str = "") -> None:
        super().__init__(t("err_no_space"), detail)


class AccessDeniedError(ConversionError):
    def __init__(self, detail: str = "") -> None:
        super().__init__(t("err_access_denied"), detail)


class ConversionCancelledError(ConversionError):
    def __init__(self) -> None:
        super().__init__(t("err_cancelled"))


def classify_calibre_error(
    returncode: int,
    output: str,
    source_path: Path | None = None,
) -> ConversionError:
    """Map Calibre CLI error output (EN/RU) into a friendly Russian ConversionError."""
    lowered = output.lower()

    if any(
        marker in lowered
        for marker in (
            "drm",
            "encrypted",
            "locked with drm",
            "защищена drm",
            "зашифрован",
            "adept",
        )
    ):
        return DrmProtectedError(detail=f"code={returncode}: {output[-800:]}")

    if any(
        marker in lowered
        for marker in (
            "no space left",
            "not enough space",
            "disk full",
            "errno 28",
            "недостаточно места",
            "winerror 112",
        )
    ):
        return DiskSpaceError(detail=f"code={returncode}: {output[-800:]}")

    if any(
        marker in lowered
        for marker in (
            "permissionerror",
            "access is denied",
            "errno 13",
            "winerror 5",
            "отказано в доступе",
        )
    ):
        return AccessDeniedError(detail=f"code={returncode}: {output[-800:]}")

    if any(
        marker in lowered
        for marker in (
            "badzipfile",
            "not a zip file",
            "syntaxerror",
            "xmlsyntaxerror",
            "corrupt",
            "invalid",
            "damaged",
            "could not open",
            "failed to parse",
            "не удалось открыть",
            "поврежден",
            "повреждён",
            "неверный формат",
            "ebook-convert: error",
        )
    ):
        return CorruptFileError(detail=f"code={returncode}: {output[-800:]}")

    name = source_path.name if source_path else ""
    return ConversionError(
        t("err_unknown", name=name),
        technical_detail=f"code={returncode}: {output[-1200:]}",
    )
