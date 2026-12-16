"""Chrome/Edge (.zip) ve Firefox (.xpi) için tarayıcı eklenti paketlerini üretir."""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parent
DIST_DIR = EXT_DIR / "dist"
COMMON_FILES = [
    "background.js",
    "content.js",
    "popup.html",
    "popup.css",
    "popup.js",
    "options.html",
    "options.js",
]


def _pack(target_name: str, manifest_file: str, archive_ext: str) -> Path:
    out_dir = DIST_DIR / target_name
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(EXT_DIR / manifest_file, out_dir / "manifest.json")
    for fname in COMMON_FILES:
        shutil.copy2(EXT_DIR / fname, out_dir / fname)
    shutil.copytree(EXT_DIR / "icons", out_dir / "icons")

    archive_path = DIST_DIR / f"streamdropminer-{target_name}.{archive_ext}"
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(out_dir.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(out_dir).as_posix())
    return archive_path


def main() -> None:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    chrome_zip = _pack("chrome", "manifest.json", "zip")
    firefox_xpi = _pack("firefox", "manifest.firefox.json", "xpi")
    print(f"Chrome/Edge paketi: {chrome_zip}")
    print(f"Firefox paketi:     {firefox_xpi}")


if __name__ == "__main__":
    main()
