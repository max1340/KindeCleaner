"""Unit tests for Kindle USB/MTP detection, documents\\Downloads path safety, and transfer."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import pytest

from kindle_cleaner.errors import ConversionError
from kindle_cleaner.kindle_device import (
    KindleDeviceInfo,
    KindleDuplicateError,
    canonical_book_stem,
    clean_kindle_filename,
    detect_usb_kindle,
    find_existing_book_on_kindle,
    is_kindle_root,
    resolve_kindle_target_dir,
    send_to_kindle,
    strip_copy_suffix,
)


def _make_fake_kindle(root: Path) -> Path:
    (root / "documents" / "Downloads").mkdir(parents=True)
    (root / "system").mkdir(parents=True)
    (root / "screenshots").mkdir(parents=True)
    return root


def test_is_kindle_root_and_resolve_subdir(tmp_path: Path) -> None:
    fake_usb = tmp_path / "other_usb"
    (fake_usb / "DCIM").mkdir(parents=True)
    assert not is_kindle_root(fake_usb, "USB_FLASH")

    kindle_root = _make_fake_kindle(tmp_path / "kindle_root")
    assert is_kindle_root(kindle_root, "Kindle")
    assert is_kindle_root(kindle_root, "")

    # Even if user wrote "Downloads", E-Ink Kindle resolves inside documents\Downloads
    assert resolve_kindle_target_dir(kindle_root, "Downloads") == kindle_root / "documents" / "Downloads"
    assert resolve_kindle_target_dir(kindle_root, r"documents\Downloads") == kindle_root / "documents" / "Downloads"


def test_detect_usb_kindle_and_atomic_send(tmp_path: Path) -> None:
    kindle_root = _make_fake_kindle(tmp_path / "kindle_e")
    dev = detect_usb_kindle(
        target_subdir=r"documents\Downloads",
        candidate_roots=[(kindle_root, "Kindle")],
    )
    assert dev is not None
    assert dev.mode == "usb"
    assert dev.target_subdir == r"documents\Downloads"

    src_azw3 = tmp_path / "Рэй Брэдбери - 451.azw3"
    src_azw3.write_bytes(b"AZW3_V1_DATA")

    dest = send_to_kindle(src_azw3, device=dev)
    dest_path = Path(dest)
    assert dest_path == kindle_root / "documents" / "Downloads" / src_azw3.name
    assert dest_path.read_bytes() == b"AZW3_V1_DATA"
    # No leftover .part files
    assert not (dest_path.parent / f".{src_azw3.name}.part").exists()

    # Re-sending updates in-place without (1) duplicate
    src_azw3.write_bytes(b"AZW3_V2_DATA")
    dest2 = send_to_kindle(src_azw3, device=dev)
    assert Path(dest2) == dest_path
    assert dest_path.read_bytes() == b"AZW3_V2_DATA"


def test_send_to_kindle_rejects_low_space_and_supports_mtp(monkeypatch, tmp_path: Path) -> None:
    src = tmp_path / "book.azw3"
    src.write_bytes(b"123456")

    low_dev = KindleDeviceInfo(
        mode="usb",
        name="Kindle",
        drive_root=tmp_path,
        target_subdir=r"documents\Downloads",
        target_display=str(tmp_path / "documents" / "Downloads"),
        free_bytes=1024,
    )
    with pytest.raises(ConversionError):
        send_to_kindle(src, device=low_dev)

    mtp_dev = KindleDeviceInfo(
        mode="mtp",
        name="Kindle",
        drive_root=None,
        target_subdir=r"documents\Downloads",
        target_display="documents/Downloads",
    )
    fake_exe = tmp_path / "ebook-device.exe"
    fake_exe.write_text("exe", encoding="utf-8")
    calls: list[list[str]] = []

    def _fake_run(cmd, **_kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("kindle_cleaner.kindle_device.find_ebook_device", lambda _p=None: fake_exe)
    monkeypatch.setattr("kindle_cleaner.kindle_device.subprocess.run", _fake_run)

    dest = send_to_kindle(src, device=mtp_dev)
    assert dest == "dev:/documents/Downloads/book.azw3"
    assert any("cp" in c and "-f" in c for c in calls)


def test_duplicate_detection_across_copy_suffix_and_documents_subfolders(tmp_path: Path) -> None:
    assert strip_copy_suffix("Гарри Поттер (1)") == "Гарри Поттер"
    assert strip_copy_suffix("Книга (2024)") == "Книга (2024)"

    kindle_root = _make_fake_kindle(tmp_path / "kindle_dup")
    dev = detect_usb_kindle(
        target_subdir=r"documents\Downloads",
        candidate_roots=[(kindle_root, "Kindle")],
    )
    assert dev is not None

    # 1. Exact match in documents\Downloads
    existing_dl = kindle_root / "documents" / "Downloads" / "Гарри Поттер.azw3"
    existing_dl.write_bytes(b"OLD")

    # Sidecar .sdr folder should be ignored
    sdr = kindle_root / "documents" / "Гарри Поттер.sdr"
    sdr.mkdir()

    # Local copy "Гарри Поттер (1).azw3" must match "Гарри Поттер.azw3" on Kindle!
    local_copy = tmp_path / "Гарри Поттер (1).azw3"
    local_copy.write_bytes(b"NEW_VERSION")

    found = find_existing_book_on_kindle(local_copy, device=dev)
    assert found is not None
    assert found.matched_name == "Гарри Поттер.azw3"
    assert found.usb_path == existing_dl

    with pytest.raises(KindleDuplicateError):
        send_to_kindle(local_copy, device=dev, allow_overwrite=False)

    # Replacing writes directly over existing_dl without creating a second file
    replaced = send_to_kindle(local_copy, device=dev, overwrite_existing=found)
    assert Path(replaced) == existing_dl
    assert existing_dl.read_bytes() == b"NEW_VERSION"
    assert not (kindle_root / "documents" / "Downloads" / "Гарри Поттер (1).azw3").exists()

    # 2. Match in documents\ root (outside Downloads) -> replaced into Downloads & old removed
    existing_root_doc = kindle_root / "documents" / "Дюна.azw3"
    existing_root_doc.write_bytes(b"OLD_DUNE")
    local_dune = tmp_path / "Дюна.azw3"
    local_dune.write_bytes(b"NEW_DUNE")

    found_dune = find_existing_book_on_kindle(local_dune, device=dev)
    assert found_dune is not None
    assert found_dune.usb_path == existing_root_doc

    replaced_dune = send_to_kindle(local_dune, device=dev, overwrite_existing=found_dune)
    assert Path(replaced_dune) == kindle_root / "documents" / "Downloads" / "Дюна.azw3"
    assert Path(replaced_dune).read_bytes() == b"NEW_DUNE"
    assert not existing_root_doc.exists()


def test_duplicate_detection_when_kindle_has_numbered_copies_and_cleanup(tmp_path: Path) -> None:
    assert strip_copy_suffix("Книга (без чистки) (2)") == "Книга"
    assert clean_kindle_filename(Path("Гарри Поттер (3).azw3")) == "Гарри Поттер.azw3"
    assert canonical_book_stem("Автор - Название (2).azw3") == "автор — название"

    # First-time send of 'Книга (3).azw3' to empty Kindle must write clean 'Книга.azw3'
    empty_kindle = _make_fake_kindle(tmp_path / "kindle_clean_name")
    dev_empty = detect_usb_kindle(
        target_subdir=r"documents\Downloads",
        candidate_roots=[(empty_kindle, "Kindle")],
    )
    assert dev_empty is not None
    src_first = tmp_path / "Книга (3).azw3"
    src_first.write_bytes(b"FIRST")
    dest_first = Path(send_to_kindle(src_first, device=dev_empty))
    assert dest_first == empty_kindle / "documents" / "Downloads" / "Книга.azw3"

    # Kindle already has (2).azw3 and (3).azw3 from earlier runs
    kindle_root = _make_fake_kindle(tmp_path / "kindle_numbered")
    dl = kindle_root / "documents" / "Downloads"
    dup2 = dl / "garri-potter-i-filosofskij-kamen_RuLit_Net_85297 (2).azw3"
    dup3 = dl / "garri-potter-i-filosofskij-kamen_RuLit_Net_85297 (3).azw3"
    dup2.write_bytes(b"OLD2")
    dup3.write_bytes(b"OLD3")

    dev = detect_usb_kindle(
        target_subdir=r"documents\Downloads",
        candidate_roots=[(kindle_root, "Kindle")],
    )
    assert dev is not None

    local_v4 = tmp_path / "garri-potter-i-filosofskij-kamen_RuLit_Net_85297 (4).azw3"
    local_v4.write_bytes(b"NEW4")

    found = find_existing_book_on_kindle(local_v4, device=dev)
    assert found is not None
    assert len(found.all_usb_paths) == 2

    with pytest.raises(KindleDuplicateError):
        send_to_kindle(local_v4, device=dev, allow_overwrite=False)

    # Replace removes old numbered copies and writes single clean .azw3
    replaced = Path(send_to_kindle(local_v4, device=dev, overwrite_existing=found))
    assert replaced == dl / "garri-potter-i-filosofskij-kamen_RuLit_Net_85297.azw3"
    assert replaced.read_bytes() == b"NEW4"
    assert [p.name for p in dl.iterdir()] == ["garri-potter-i-filosofskij-kamen_RuLit_Net_85297.azw3"]

    # Also detects existing 'Автор — Название.azw3' via metadata author/title
    named_kindle = _make_fake_kindle(tmp_path / "kindle_meta")
    named_dl = named_kindle / "documents" / "Downloads"
    named_existing = named_dl / "Джоанн Кэтлин Роулинг - Гарри Поттер и философский камень.azw3"
    named_existing.write_bytes(b"OLD_NAMED")
    dev_named = detect_usb_kindle(
        target_subdir=r"documents\Downloads",
        candidate_roots=[(named_kindle, "Kindle")],
    )
    assert dev_named is not None
    found_by_meta = find_existing_book_on_kindle(
        local_v4,
        device=dev_named,
        book_title="Гарри Поттер и философский камень",
        book_author="Джоанн Кэтлин Роулинг",
    )
    assert found_by_meta is not None
    assert found_by_meta.usb_path == named_existing
