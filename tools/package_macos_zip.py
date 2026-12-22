"""Đóng gói bản dùng thử cho macOS (.app bundle self-contained + installer .command + ZIP chuẩn quyền UNIX 0755).

Có thể chạy trên CẢ Windows lẫn macOS để xuất ra bộ cài đặt gửi khách:
  python tools/package_macos_zip.py --rids osx-arm64 osx-x64 --manual dist/macos/HuongDan_SuDung_ZeroOBS_Mac.docx
"""
from __future__ import annotations

import argparse
import os
import shutil
import stat
import subprocess
import tempfile
import zipfile
from pathlib import Path

APP_NAME = "ZeroOBS Live Studio"
BUNDLE_NAME = "ZeroOBSLiveStudio.app"
BUNDLE_ID = "com.ailivecommerce.shopee.studio"
VERSION = "3.0.0"

INFO_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>vi</string>
  <key>CFBundleDisplayName</key>
  <string>ZeroOBS Live Studio</string>
  <key>CFBundleExecutable</key>
  <string>ZeroOBSLiveStudio</string>
  <key>CFBundleIdentifier</key>
  <string>com.ailivecommerce.shopee.studio</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>ZeroOBS Live Studio</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>{version}</string>
  <key>CFBundleVersion</key>
  <string>{version}</string>
  <key>LSArchitecturePriority</key>
  <array>
    <string>{arch}</string>
  </array>
  <key>LSMinimumSystemVersion</key>
  <string>13.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSMicrophoneUsageDescription</key>
  <string>Zero-OBS Live Studio cần micro để bật tính năng Cướp Mic người thật khi livestream Shopee.</string>
  <key>NSCameraUsageDescription</key>
  <string>Zero-OBS Live Studio cần quyền truy cập thiết bị media nếu dùng nguồn hình ảnh tuỳ chọn.</string>
</dict>
</plist>
"""

LAUNCHER_SH = """#!/usr/bin/env bash
set -euo pipefail

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RES_APP="${SELF_DIR}/../Resources/app"

export AVLIVE_REPO_ROOT="${RES_APP}"
export PYTHONPATH="${RES_APP}/shared/contracts/python:${RES_APP}/src/Broadcast.Engine${PYTHONPATH:+:${PYTHONPATH}}"
export PATH="/opt/homebrew/bin:/usr/local/bin:${PATH}"

APP_SUPPORT_VENV="${HOME}/Library/Application Support/AiLiveCommerce/.venv/bin/python3"
BUNDLED_VENV="${RES_APP}/.venv/bin/python3"
if [[ -z "${AVLIVE_PYTHON_EXE:-}" ]]; then
  if [[ -x "${BUNDLED_VENV}" ]]; then
    export AVLIVE_PYTHON_EXE="${BUNDLED_VENV}"
  elif [[ -x "${APP_SUPPORT_VENV}" ]]; then
    export AVLIVE_PYTHON_EXE="${APP_SUPPORT_VENV}"
  fi
fi

exec "${SELF_DIR}/Studio.App" --ui "$@"
"""

SETUP_COMMAND = """#!/usr/bin/env bash
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_BUNDLE="${HERE}/ZeroOBSLiveStudio.app"
RES_APP="${APP_BUNDLE}/Contents/Resources/app"
APP_SUPPORT="${HOME}/Library/Application Support/AiLiveCommerce"
BIN_DIR="${APP_SUPPORT}/bin"
VENV_DIR="${APP_SUPPORT}/.venv"

echo "=================================================================="
echo "  ZERO-OBS AI LIVE COMMERCE STUDIO v3.0 — CAI DAT TREN macOS"
echo "=================================================================="
echo ""

if [[ ! -d "${APP_BUNDLE}" ]]; then
  echo "[LOI] Khong tim thay ZeroOBSLiveStudio.app cung thu muc!"
  read -r -p "Nhan Enter de dong..."
  exit 1
fi

echo "[1/4] Go co Gatekeeper & cap quyen thuc thi cho .app..."
xattr -cr "${APP_BUNDLE}" 2>/dev/null || true
xattr -cr "${HERE}/2_Mo_UngDung_Nhanh.command" 2>/dev/null || true
chmod +x "${APP_BUNDLE}/Contents/MacOS/ZeroOBSLiveStudio" "${APP_BUNDLE}/Contents/MacOS/Studio.App"
chmod +x "${HERE}/2_Mo_UngDung_Nhanh.command"
find "${APP_BUNDLE}/Contents/MacOS" -maxdepth 2 -type f \\( -name "*.dylib" -o -name "*.so" \\) -exec chmod +x {} + 2>/dev/null || true
if command -v codesign >/dev/null 2>&1; then
  codesign --force --deep --sign - "${APP_BUNDLE}" >/dev/null 2>&1 || true
fi
echo "  -> OK!"

export PATH="${BIN_DIR}:/opt/homebrew/bin:/usr/local/bin:${PATH}"

echo "[2/4] Chuan bi Python 3.11 & moi truong Engine (khong can Homebrew)..."
mkdir -p "${APP_SUPPORT}" "${BIN_DIR}"

UV_BIN="$(command -v uv 2>/dev/null || true)"
PY_BIN=""
for cand in python3.11 /opt/homebrew/bin/python3.11 /usr/local/bin/python3.11 /Library/Frameworks/Python.framework/Versions/3.11/bin/python3.11 python3; do
  if command -v "${cand}" >/dev/null 2>&1; then
    VER="$("${cand}" -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>/dev/null || echo "")"
    if [[ "${VER}" == "3.11" ]]; then
      PY_BIN="$(command -v "${cand}")"
      break
    fi
  fi
done

if [[ -z "${UV_BIN}" && -z "${PY_BIN}" ]]; then
  echo "  -> May chua co Python 3.11 / uv. Dang tu dong tai bo cai doc lap uv (khoang 15 MB)..."
  if ! curl -LsSf https://astral.sh/uv/install.sh | env UV_UNMANAGED_INSTALL="${BIN_DIR}" sh; then
    echo "  [LOI] Khong tai duoc uv (kiem tra ket noi Internet) hoac cai thu cong Python 3.11."
    read -r -p "Nhan Enter de dong..."
    exit 1
  fi
  UV_BIN="${BIN_DIR}/uv"
fi

if [[ -n "${UV_BIN}" ]]; then
  echo "  -> Su dung uv (${UV_BIN}) de cai Python 3.11 & cac goi nhanh..."
  if [[ -z "${PY_BIN}" ]]; then
    "${UV_BIN}" python install 3.11
  fi
  "${UV_BIN}" venv --clear --seed --python 3.11 "${VENV_DIR}"
  "${UV_BIN}" pip install --python "${VENV_DIR}/bin/python3" "${RES_APP}/shared/contracts/python" "${RES_APP}/src/Broadcast.Engine"
else
  echo "  -> Su dung Python co san: ${PY_BIN}"
  if [[ ! -x "${VENV_DIR}/bin/python3" ]]; then
    "${PY_BIN}" -m venv "${VENV_DIR}"
  fi
  "${VENV_DIR}/bin/python3" -m pip install --upgrade pip -q
  "${VENV_DIR}/bin/pip" install "${RES_APP}/shared/contracts/python" "${RES_APP}/src/Broadcast.Engine"
fi

echo "[3/4] Kiem tra phan cung VideoToolbox (tich hop san qua PyAV) & Chrome..."
if command -v ffmpeg >/dev/null 2>&1; then
  echo "  -> FFmpeg CLI: Co san ($(command -v ffmpeg))"
else
  echo "  -> FFmpeg CLI: Khong bat buoc (PyAV da tich hop san codec H.264/VideoToolbox)."
fi
if [[ -d "/Applications/Google Chrome.app" || -d "/Applications/Microsoft Edge.app" || -d "${HOME}/Applications/Google Chrome.app" ]]; then
  echo "  -> Trinh duyet Chrome/Edge: OK!"
else
  echo "  [CANH BAO] Chua thay Google Chrome trong /Applications."
  echo "             Tai tai https://www.google.com/chrome/ de dung tinh nang Mo Chrome Shopee."
fi

echo "[4/4] Kiem tra tu chan doan Broadcast.Engine..."
AVLIVE_REPO_ROOT="${RES_APP}" "${VENV_DIR}/bin/python3" -m broadcast_engine.hardware.probe || true

echo ""
echo "=================================================================="
echo "  CAI DAT HOAN TAT! KHONG CAN HOMEBREW HAY XCODE!"
echo "  Ban co the keo ZeroOBSLiveStudio.app vao /Applications hoac mo ngay."
echo "=================================================================="
read -r -p "Nhan Enter de mo ZeroOBS Live Studio ngay (Ctrl+C de thoat)..."
open "${APP_BUNDLE}"
"""

LAUNCH_CMD = """#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "${HERE}/ZeroOBSLiveStudio.app/Contents/MacOS/ZeroOBSLiveStudio" "$@"
"""


def _write_lf(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.replace("\r\n", "\n").encode("utf-8"))


def _copy_clean_tree(src: Path, dst: Path) -> None:
    def _ignore(_dir: str, names: list[str]) -> set[str]:
        return {n for n in names if n in {"__pycache__", ".pytest_cache", "bin", "obj", ".venv", ".git", "tests"}}

    shutil.copytree(src, dst, ignore=_ignore, dirs_exist_ok=True)


def _zip_directory_posix(src_dir: Path, zip_path: Path, exec_rel_suffixes: tuple[str, ...]) -> None:
    """Tạo file .zip có lưu thuộc tính UNIX 0755/0644 trong central directory để giải nén trên macOS giữ nguyên +x."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    base_parent = src_dir.parent
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for root, dirs, files in os.walk(src_dir):
            dirs.sort()
            files.sort()
            root_p = Path(root)
            for d in dirs:
                dp = root_p / d
                rel = dp.relative_to(base_parent).as_posix().rstrip("/") + "/"
                zi = zipfile.ZipInfo(rel)
                zi.create_system = 3
                zi.external_attr = (0o040755 << 16) | 0x10
                zf.writestr(zi, b"")
            for f in files:
                fp = root_p / f
                rel = fp.relative_to(base_parent).as_posix()
                is_exec = (
                    rel.endswith(exec_rel_suffixes)
                    or rel.endswith("/Contents/MacOS/Studio.App")
                    or rel.endswith("/Contents/MacOS/ZeroOBSLiveStudio")
                )
                mode = (0o100755 if is_exec else 0o100644) << 16
                zi = zipfile.ZipInfo(rel)
                zi.create_system = 3
                zi.external_attr = mode
                zi.compress_type = zipfile.ZIP_DEFLATED
                with fp.open("rb") as fh:
                    zf.writestr(zi, fh.read())


def build_package(repo_root: Path, rid: str, out_root: Path, manual_path: Path | None, keep_dir: bool = False) -> Path:
    arch = "arm64" if rid == "osx-arm64" else "x86_64"
    label = "AppleSilicon_arm64" if rid == "osx-arm64" else "Intel_x64"
    pkg_name = f"ZeroOBSLiveStudio_macOS_{label}_v3.0"
    stage_dir = out_root / pkg_name
    app_bundle = stage_dir / BUNDLE_NAME
    macos_dir = app_bundle / "Contents" / "MacOS"
    res_app = app_bundle / "Contents" / "Resources" / "app"

    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    macos_dir.mkdir(parents=True, exist_ok=True)
    res_app.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=f"avlive_pub_{rid}_") as pub_tmp:
        print(f"[{rid}] dotnet publish (self-contained)...")
        subprocess.run(
            [
                "dotnet", "publish",
                str(repo_root / "src" / "Studio.App" / "Studio.App.csproj"),
                "-c", "Release",
                "-r", rid,
                "--self-contained", "true",
                "-p:PublishSingleFile=false",
                "-o", pub_tmp,
                "-nologo",
            ],
            check=True,
        )
        shutil.copytree(pub_tmp, macos_dir, dirs_exist_ok=True)

    _write_lf(app_bundle / "Contents" / "Info.plist", INFO_PLIST.format(version=VERSION, arch=arch))
    _write_lf(macos_dir / "ZeroOBSLiveStudio", LAUNCHER_SH)

    # Nhúng mã nguồn Engine Python, hợp đồng, tools & bộ assets mẫu (15 MB)
    _copy_clean_tree(repo_root / "src" / "Broadcast.Engine", res_app / "src" / "Broadcast.Engine")
    _copy_clean_tree(repo_root / "shared" / "contracts", res_app / "shared" / "contracts")
    shutil.copytree(repo_root / "tools", res_app / "tools", dirs_exist_ok=True,
                    ignore=lambda _d, n: {x for x in n if x == "__pycache__"})
    if (repo_root / "assets").exists():
        shutil.copytree(repo_root / "assets", res_app / "assets", dirs_exist_ok=True)

    _write_lf(stage_dir / "1_CaiDat_MoiTruong_Mac.command", SETUP_COMMAND)
    _write_lf(stage_dir / "2_Mo_UngDung_Nhanh.command", LAUNCH_CMD)
    if manual_path is not None and manual_path.exists():
        shutil.copy2(manual_path, stage_dir / manual_path.name)

    zip_path = out_root / f"{pkg_name}.zip"
    if zip_path.exists():
        zip_path.unlink()
    _zip_directory_posix(stage_dir, zip_path, (".command", ".sh", ".dylib", ".so"))
    if not keep_dir and stage_dir.exists():
        shutil.rmtree(stage_dir)
    size_mb = zip_path.stat().st_size / (1024 * 1024)
    print(f"[{rid}] Đã đóng gói: {zip_path} ({size_mb:.2f} MB)")
    return zip_path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rids", nargs="+", default=["osx-arm64", "osx-x64"], choices=["osx-arm64", "osx-x64"])
    parser.add_argument("--out", default="dist/macos")
    parser.add_argument("--manual", default=None)
    parser.add_argument("--keep-dir", action="store_true")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[1]
    out_root = (repo_root / args.out).resolve()
    manual_path = Path(args.manual).resolve() if args.manual else None
    if manual_path is not None and not manual_path.exists():
        raise FileNotFoundError(f"Không tìm thấy file Word hướng dẫn: {manual_path}")

    for rid in args.rids:
        build_package(repo_root, rid, out_root, manual_path, keep_dir=args.keep_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
