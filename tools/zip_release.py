"""Create the portable release zip with UTF-8 file names.

PowerShell 5.1's Compress-Archive stores non-ASCII names in the system ANSI
codepage, so ``使用说明.txt`` arrives as mojibake on other locales.  Python's
zipfile always writes UTF-8 names and sets the language-encoding flag.

Usage: python tools/zip_release.py <portable_dir> <output.zip>
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: zip_release.py <portable_dir> <output.zip>")
        return 2
    source = Path(argv[1]).resolve()
    destination = Path(argv[2]).resolve()
    if not source.is_dir():
        print(f"source not found: {source}")
        return 1
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        destination.unlink()

    files = 0
    total = 0
    with zipfile.ZipFile(
        destination, "w", zipfile.ZIP_DEFLATED, compresslevel=1
    ) as archive:
        for path in sorted(source.rglob("*")):
            if not path.is_file():
                continue
            arcname = (Path(source.name) / path.relative_to(source)).as_posix()
            archive.write(path, arcname)
            files += 1
            total += path.stat().st_size
    print(f"zipped {files} files ({total} bytes) -> {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
