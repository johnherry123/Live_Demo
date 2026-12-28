"""Đóng gói Chrome Extension thành zip (đường dẫn dùng '/' để giải nén đúng trên cả Windows & macOS)."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "extensions" / "shopee-bridge"
OUT = ROOT / "apps" / "web" / "public" / "downloads" / "bystream-shopee-bridge.zip"
FILES = ["manifest.json", "core.js", "hook.js", "content.js", "background.js", "popup.html", "popup.css", "popup.js", "INSTALL.txt"]


def main() -> None:
    version = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))["version"]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in FILES:
            zf.write(EXT / name, f"bystream-shopee-bridge/{name}")
    print(f"OK {OUT} ({OUT.stat().st_size} bytes) version={version}")


if __name__ == "__main__":
    main()
