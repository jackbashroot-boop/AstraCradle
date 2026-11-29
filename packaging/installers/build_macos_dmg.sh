#!/usr/bin/env bash
set -euo pipefail
# Build AstraCradle macOS .app bundle + compressed .dmg image
cd "$(dirname "$0")/../.."
python3 packaging/build_standalone.py --onedir
mkdir -p dist/dmg_root
cp -R dist/AstraCradle.app dist/dmg_root/ || cp -R dist/AstraCradle dist/dmg_root/
ln -sfn /Applications dist/dmg_root/Applications
hdiutil create -volname "AstraCradle v2.8.0" -srcfolder dist/dmg_root -ov -format UDZO "dist/AstraCradle-v2.8.0-macOS.dmg"
