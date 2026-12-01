#!/usr/bin/env bash
# Builds an unsigned sideloadable .ipa (no App Store / paid Apple Developer account needed).
# Sideload the generated AstraCradleCompanion-unsigned.ipa onto your iPad or iPhone
# using AltStore, SideStore, or Sideloadly (works on Windows, Linux, or macOS).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ_DIR="${SCRIPT_DIR}/AstraCradleCompanion"
OUT_DIR="${SCRIPT_DIR}/build"
DERIVED="${OUT_DIR}/DerivedData"
IPA_PATH="${OUT_DIR}/AstraCradleCompanion-unsigned.ipa"

if ! command -v xcodebuild >/dev/null 2>&1; then
  echo "Error: xcodebuild is required (run on macOS or GitHub Actions macos-latest runner)." >&2
  exit 1
fi

rm -rf "${OUT_DIR}"
mkdir -p "${OUT_DIR}/Payload"

xcodebuild \
  -project "${PROJ_DIR}/AstraCradleCompanion.xcodeproj" \
  -scheme AstraCradleCompanion \
  -configuration Release \
  -sdk iphoneos \
  -derivedDataPath "${DERIVED}" \
  CODE_SIGNING_ALLOWED=NO \
  CODE_SIGNING_REQUIRED=NO \
  CODE_SIGN_IDENTITY="" \
  build

APP_PATH="${DERIVED}/Build/Products/Release-iphoneos/AstraCradleCompanion.app"
if [ ! -d "${APP_PATH}" ]; then
  echo "Error: Expected .app bundle not found at ${APP_PATH}" >&2
  exit 1
fi

cp -R "${APP_PATH}" "${OUT_DIR}/Payload/"
(
  cd "${OUT_DIR}"
  zip -r -y "${IPA_PATH}" Payload
)

echo "Built sideloadable iOS/iPadOS IPA: ${IPA_PATH}"
echo "Install onto your iPad/iPhone with SideStore, AltStore, or Sideloadly (free Apple ID)."
