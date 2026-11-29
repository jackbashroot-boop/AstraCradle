#!/usr/bin/env bash
set -euo pipefail
# Build AstraCradle macOS .app bundle + optional codesign/notarize + compressed .dmg image
cd "$(dirname "$0")/../.."
python3 packaging/build_standalone.py --onedir
mkdir -p dist/dmg_root
APP_TARGET="dist/AstraCradle.app"
if [ ! -d "$APP_TARGET" ]; then
  APP_TARGET="dist/AstraCradle"
fi

if [ -n "${APPLE_SIGN_IDENTITY:-}" ]; then
  echo "[codesign] Signing $APP_TARGET with identity $APPLE_SIGN_IDENTITY..."
  codesign --deep --force --verify --verbose --options runtime --sign "$APPLE_SIGN_IDENTITY" "$APP_TARGET"
else
  echo "[codesign] Unsigned local build (set APPLE_SIGN_IDENTITY to sign for Gatekeeper)."
fi

cp -R "$APP_TARGET" dist/dmg_root/
ln -sfn /Applications dist/dmg_root/Applications
DMG_OUT="dist/AstraCradle-v2.8.0-macOS.dmg"
hdiutil create -volname "AstraCradle v2.8.0" -srcfolder dist/dmg_root -ov -format UDZO "$DMG_OUT"

if [ -n "${APPLE_SIGN_IDENTITY:-}" ]; then
  codesign --force --verify --verbose --sign "$APPLE_SIGN_IDENTITY" "$DMG_OUT"
  if [ -n "${APPLE_NOTARY_KEYCHAIN_PROFILE:-}" ]; then
    echo "[notary] Submitting $DMG_OUT via notarytool profile..."
    xcrun notarytool submit "$DMG_OUT" --keychain-profile "$APPLE_NOTARY_KEYCHAIN_PROFILE" --wait
    xcrun stapler staple "$DMG_OUT"
  elif [ -n "${APPLE_ID:-}" ] && [ -n "${APPLE_TEAM_ID:-}" ] && [ -n "${APPLE_APP_PASSWORD:-}" ]; then
    echo "[notary] Submitting $DMG_OUT via Apple ID credentials..."
    xcrun notarytool submit "$DMG_OUT" --apple-id "$APPLE_ID" --team-id "$APPLE_TEAM_ID" --password "$APPLE_APP_PASSWORD" --wait
    xcrun stapler staple "$DMG_OUT"
  else
    echo "[notary] Signed without notarization (set APPLE_NOTARY_KEYCHAIN_PROFILE or APPLE_ID/APPLE_TEAM_ID/APPLE_APP_PASSWORD to notarize)."
  fi
fi
