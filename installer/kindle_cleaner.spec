# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for KindleCleaner (--onefile --noconsole with customtkinter & tkinterdnd2)."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_all

block_cipher = None

SPEC_DIR = Path(SPECPATH).resolve()
ROOT_DIR = SPEC_DIR.parent

ctk_datas, ctk_binaries, ctk_hiddenimports = collect_all("customtkinter")
dnd_datas, dnd_binaries, dnd_hiddenimports = collect_all("tkinterdnd2")

datas = [
    (str(ROOT_DIR / "assets" / "app.ico"), "assets"),
    *ctk_datas,
    *dnd_datas,
]

binaries = [
    *ctk_binaries,
    *dnd_binaries,
]

hiddenimports = [
    *ctk_hiddenimports,
    *dnd_hiddenimports,
    "charset_normalizer",
    "lxml.etree",
    "lxml.html",
    "PIL._tkinter_finder",
]

a = Analysis(
    [str(ROOT_DIR / "main.py")],
    pathex=[str(ROOT_DIR)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

VERSION_FILE = ROOT_DIR / "build" / "version_info.txt"

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="KindleCleaner",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=str(VERSION_FILE) if VERSION_FILE.is_file() else None,
    icon=str(ROOT_DIR / "assets" / "app.ico"),
)
