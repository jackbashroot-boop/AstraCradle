#!/usr/bin/env bash
set -euo pipefail
# Build AstraCradle Linux AppDir / AppImage
cd "$(dirname "$0")/../.."
python3 packaging/build_standalone.py --onedir
APPDIR="dist/AstraCradle.AppDir"
mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/share/icons/hicolor/256x256/apps"
cp -R dist/AstraCradle/* "$APPDIR/usr/bin/"
cp assets/astracradle_emblem_256.png "$APPDIR/astracradle.png"
cp assets/astracradle_emblem_256.png "$APPDIR/usr/share/icons/hicolor/256x256/apps/astracradle.png"
cat > "$APPDIR/astracradle.desktop" <<'EOF'
[Desktop Entry]
Name=AstraCradle
Exec=AstraCradle
Icon=astracradle
Type=Application
Categories=System;Utility;
EOF
cat > "$APPDIR/AppRun" <<'EOF'
#!/usr/bin/env bash
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/bin/AstraCradle" "$@"
EOF
chmod +x "$APPDIR/AppRun"
echo "AppDir prepared at $APPDIR (run appimagetool $APPDIR dist/AstraCradle-v2.8.0-x86_64.AppImage)"
