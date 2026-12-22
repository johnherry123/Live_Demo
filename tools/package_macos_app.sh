#!/usr/bin/env bash
set -euo pipefail

# Đóng gói ứng dụng Desktop đa nền tảng (macOS native .app bundle) cho Zero-OBS AI Live Commerce.
# Chạy trên macOS (Apple Silicon osx-arm64 hoặc Intel osx-x64).
# Ví dụ:
#   ./tools/package_macos_app.sh
#   ./tools/package_macos_app.sh --rid osx-x64 --self-contained false

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

RID="osx-arm64"
CONFIGURATION="Release"
SELF_CONTAINED="true"
VERSION="3.0.0"
APP_NAME="ZeroOBS Live Studio"
BUNDLE_NAME="ZeroOBSLiveStudio.app"
OUT_ROOT="${REPO_ROOT}/dist/macos"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --rid) RID="$2"; shift 2 ;;
    --configuration) CONFIGURATION="$2"; shift 2 ;;
    --self-contained) SELF_CONTAINED="$2"; shift 2 ;;
    --version) VERSION="$2"; shift 2 ;;
    --out) OUT_ROOT="$2"; shift 2 ;;
    -h|--help)
      echo "Cách dùng: $0 [--rid osx-arm64|osx-x64] [--self-contained true|false] [--version 3.0.0] [--out <dir>]"
      exit 0
      ;;
    *)
      echo "Tham số không hợp lệ: $1" >&2
      exit 2
      ;;
  esac
done

case "${RID}" in
  osx-arm64|osx-x64) ;;
  *)
    echo "RID macOS phải là osx-arm64 hoặc osx-x64 (nhận: ${RID})" >&2
    exit 2
    ;;
esac

if ! command -v dotnet >/dev/null 2>&1; then
  echo "Thiếu .NET 8 SDK (dotnet). Cài bằng: brew install --cask dotnet-sdk" >&2
  exit 1
fi

PUBLISH_DIR="${OUT_ROOT}/publish-${RID}"
APP_BUNDLE="${OUT_ROOT}/${BUNDLE_NAME}"
MACOS_DIR="${APP_BUNDLE}/Contents/MacOS"
RES_DIR="${APP_BUNDLE}/Contents/Resources"
BUNDLE_REPO="${RES_DIR}/app"

rm -rf "${PUBLISH_DIR}" "${APP_BUNDLE}"
mkdir -p "${MACOS_DIR}" "${BUNDLE_REPO}"

echo "[1/4] Publish Studio.App (${CONFIGURATION}, ${RID}, self-contained=${SELF_CONTAINED})..."
dotnet publish "${REPO_ROOT}/src/Studio.App/Studio.App.csproj" \
  -c "${CONFIGURATION}" \
  -r "${RID}" \
  --self-contained "${SELF_CONTAINED}" \
  -p:PublishSingleFile=false \
  -o "${PUBLISH_DIR}"

echo "[2/4] Copy nhị phân Avalonia & dữ liệu Broadcast.Engine vào .app..."
cp -R "${PUBLISH_DIR}/." "${MACOS_DIR}/"
chmod +x "${MACOS_DIR}/Studio.App"

mkdir -p "${BUNDLE_REPO}/src" "${BUNDLE_REPO}/shared" "${BUNDLE_REPO}/tools" "${BUNDLE_REPO}/assets"
cp -R "${REPO_ROOT}/src/Broadcast.Engine" "${BUNDLE_REPO}/src/"
cp -R "${REPO_ROOT}/shared/contracts" "${BUNDLE_REPO}/shared/"
cp -R "${REPO_ROOT}/tools/." "${BUNDLE_REPO}/tools/"
if [[ -d "${REPO_ROOT}/assets" ]]; then
  cp -R "${REPO_ROOT}/assets/." "${BUNDLE_REPO}/assets/"
fi

# Dọn rác __pycache__ nếu có trước khi đóng gói
find "${BUNDLE_REPO}" -type d \( -name "__pycache__" -o -name ".pytest_cache" \) -prune -exec rm -rf {} +

echo "[3/4] Ghi Info.plist chuẩn Apple Silicon/Intel & quyền Micro..."
cat > "${APP_BUNDLE}/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>vi</string>
  <key>CFBundleDisplayName</key>
  <string>${APP_NAME}</string>
  <key>CFBundleExecutable</key>
  <string>ZeroOBSLiveStudio</string>
  <key>CFBundleIdentifier</key>
  <string>com.ailivecommerce.shopee.studio</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>${APP_NAME}</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>${VERSION}</string>
  <key>CFBundleVersion</key>
  <string>${VERSION}</string>
  <key>LSMinimumSystemVersion</key>
  <string>13.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSMicrophoneUsageDescription</key>
  <string>Zero-OBS Live Studio cần micro để bật tính năng Cướp Mic người thật trong lúc livestream Shopee.</string>
</dict>
</plist>
PLIST

echo "[4/4] Tạo launcher chuẩn môi trường Python/VideoToolbox..."
cat > "${MACOS_DIR}/ZeroOBSLiveStudio" <<'LAUNCHER'
#!/usr/bin/env bash
set -euo pipefail

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RES_APP="${SELF_DIR}/../Resources/app"

export AVLIVE_REPO_ROOT="${RES_APP}"
export PYTHONPATH="${RES_APP}/shared/contracts/python:${RES_APP}/src/Broadcast.Engine${PYTHONPATH:+:${PYTHONPATH}}"

# Ưu tiên .venv đóng gói sẵn hoặc ~/Library/Application Support/AiLiveCommerce/.venv
APP_SUPPORT_VENV="${HOME}/Library/Application Support/AiLiveCommerce/.venv/bin/python3"
BUNDLED_VENV="${RES_APP}/.venv/bin/python3"
if [[ -z "${AVLIVE_PYTHON_EXE:-}" ]]; then
  if [[ -x "${BUNDLED_VENV}" ]]; then
    export AVLIVE_PYTHON_EXE="${BUNDLED_VENV}"
  elif [[ -x "${APP_SUPPORT_VENV}" ]]; then
    export AVLIVE_PYTHON_EXE="${APP_SUPPORT_VENV}"
  fi
fi

# Đảm bảo PATH chứa Homebrew (ffmpeg h264_videotoolbox / python3) trên Apple Silicon & Intel Mac
export PATH="/opt/homebrew/bin:/usr/local/bin:${PATH}"

exec "${SELF_DIR}/Studio.App" --ui "$@"
LAUNCHER
chmod +x "${MACOS_DIR}/ZeroOBSLiveStudio"

if command -v codesign >/dev/null 2>&1; then
  codesign --force --deep --sign - "${APP_BUNDLE}" >/dev/null 2>&1 || true
fi

echo "Hoàn tất đóng gói macOS .app tại: ${APP_BUNDLE}"
echo "Mẹo cài môi trường Python trên máy Mac mới:"
echo "  python3.11 -m venv \"${HOME}/Library/Application Support/AiLiveCommerce/.venv\""
echo "  \"${HOME}/Library/Application Support/AiLiveCommerce/.venv/bin/pip\" install -e \"${REPO_ROOT}/shared/contracts/python\" -e \"${REPO_ROOT}/src/Broadcast.Engine\""
echo "  brew install ffmpeg"
echo "Mở ứng dụng: open \"${APP_BUNDLE}\""
