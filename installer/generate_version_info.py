"""Generate PyInstaller Windows VSVersionInfo resource file from APP_VERSION."""

from __future__ import annotations

import re
from pathlib import Path


def main() -> int:
    root_dir = Path(__file__).resolve().parent.parent
    init_text = (root_dir / "kindle_cleaner" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', init_text)
    version = match.group(1).strip() if match else "1.0.0"

    parts = [int(p) for p in re.findall(r"\d+", version)[:3]]
    while len(parts) < 3:
        parts.append(0)
    ver_tuple = f"({parts[0]}, {parts[1]}, {parts[2]}, 0)"
    ver_str = f"{parts[0]}.{parts[1]}.{parts[2]}.0"

    content = f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={ver_tuple},
    prodvers={ver_tuple},
    mask=0x3F,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '041904B0',
        [
          StringStruct('CompanyName', 'KindleCleaner'),
          StringStruct('FileDescription', 'Книги для Kindle — конвертер книг в AZW3'),
          StringStruct('FileVersion', '{ver_str}'),
          StringStruct('InternalName', 'KindleCleaner'),
          StringStruct('OriginalFilename', 'KindleCleaner.exe'),
          StringStruct('ProductName', 'Книги для Kindle'),
          StringStruct('ProductVersion', '{version}'),
        ]
      )
    ]),
    VarFileInfo([VarStruct('Translation', [1049, 1200])])
  ]
)
"""
    out_path = root_dir / "build" / "version_info.txt"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(content, encoding="utf-8")
    print(f"Generated {out_path} ({ver_str})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
