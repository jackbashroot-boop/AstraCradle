"""Generates standalone native installer scripts for Windows (Inno Setup .iss), macOS (.dmg), and Linux (.AppImage)."""

from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from astracradle import __version__


INNO_SETUP_TEMPLATE = f"""; AstraCradle Windows Installer Script (Inno Setup 6+)
[Setup]
AppName=AstraCradle
AppVersion={__version__}
AppPublisher=AstraCradle Local Studio
DefaultDirName={{localappdata}}\\Programs\\AstraCradle
DefaultGroupName=AstraCradle
OutputDir=..\\..\\dist
OutputBaseFilename=AstraCradle-Setup-v{__version__}
SetupIconFile=..\\..\\assets\\astracradle.ico
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest

[Files]
Source: "..\\..\\dist\\AstraCradle\\*"; DestDir: "{{app}}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{{group}}\\AstraCradle"; Filename: "{{app}}\\AstraCradle.exe"
Name: "{{autodesktop}}\\AstraCradle"; Filename: "{{app}}\\AstraCradle.exe"

[UninstallRun]
Filename: "{{app}}\\AstraCradle.exe"; Parameters: "--uninstall"; RunOnceId: "AstraCradleCleanUninstall"
"""


MACOS_DMG_SCRIPT = f"""#!/usr/bin/env bash
set -euo pipefail
# Build AstraCradle macOS .app bundle + optional codesign/notarize + compressed .dmg image
cd "$(dirname "$0")/../.."
python3 packaging/build_standalone.py --onedir
mkdir -p dist/dmg_root
APP_TARGET="dist/AstraCradle.app"
if [ ! -d "$APP_TARGET" ]; then
  APP_TARGET="dist/AstraCradle"
fi

if [ -n "${{APPLE_SIGN_IDENTITY:-}}" ]; then
  echo "[codesign] Signing $APP_TARGET with identity $APPLE_SIGN_IDENTITY..."
  codesign --deep --force --verify --verbose --options runtime --sign "$APPLE_SIGN_IDENTITY" "$APP_TARGET"
else
  echo "[codesign] Unsigned local build (set APPLE_SIGN_IDENTITY to sign for Gatekeeper)."
fi

cp -R "$APP_TARGET" dist/dmg_root/
ln -sfn /Applications dist/dmg_root/Applications
DMG_OUT="dist/AstraCradle-v{__version__}-macOS.dmg"
hdiutil create -volname "AstraCradle v{__version__}" -srcfolder dist/dmg_root -ov -format UDZO "$DMG_OUT"

if [ -n "${{APPLE_SIGN_IDENTITY:-}}" ]; then
  codesign --force --verify --verbose --sign "$APPLE_SIGN_IDENTITY" "$DMG_OUT"
  if [ -n "${{APPLE_NOTARY_KEYCHAIN_PROFILE:-}}" ]; then
    echo "[notary] Submitting $DMG_OUT via notarytool profile..."
    xcrun notarytool submit "$DMG_OUT" --keychain-profile "$APPLE_NOTARY_KEYCHAIN_PROFILE" --wait
    xcrun stapler staple "$DMG_OUT"
  elif [ -n "${{APPLE_ID:-}}" ] && [ -n "${{APPLE_TEAM_ID:-}}" ] && [ -n "${{APPLE_APP_PASSWORD:-}}" ]; then
    echo "[notary] Submitting $DMG_OUT via Apple ID credentials..."
    xcrun notarytool submit "$DMG_OUT" --apple-id "$APPLE_ID" --team-id "$APPLE_TEAM_ID" --password "$APPLE_APP_PASSWORD" --wait
    xcrun stapler staple "$DMG_OUT"
  else
    echo "[notary] Signed without notarization (set APPLE_NOTARY_KEYCHAIN_PROFILE or APPLE_ID/APPLE_TEAM_ID/APPLE_APP_PASSWORD to notarize)."
  fi
fi
"""


WINDOWS_SIGN_SCRIPT = f"""# Optional Windows Authenticode signing helper for AstraCradle v{__version__}
# Set ASTRACRADLE_WIN_CERT_PFX (and optionally ASTRACRADLE_WIN_CERT_PASSWORD) before running.
$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\\..")
$Targets = @(
    (Join-Path $RepoRoot "dist\\AstraCradle\\AstraCradle.exe"),
    (Join-Path $RepoRoot "dist\\AstraCradle-Setup-v{__version__}.exe")
) | Where-Object {{ Test-Path $_ }}

if (-not $env:ASTRACRADLE_WIN_CERT_PFX) {{
    Write-Host "[signtool] Unsigned local build (set ASTRACRADLE_WIN_CERT_PFX to sign against SmartScreen)."
    exit 0
}}

$SignTool = Get-Command signtool.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
if (-not $SignTool) {{
    $KitRoot = "${{env:ProgramFiles(x86)}}\\Windows Kits\\10\\bin"
    if (Test-Path $KitRoot) {{
        $SignTool = Get-ChildItem -Path $KitRoot -Filter signtool.exe -Recurse -ErrorAction SilentlyContinue |
            Where-Object {{ $_.FullName -match "x64" }} | Select-Object -First 1 -ExpandProperty FullName
    }}
}}
if (-not $SignTool) {{ throw "signtool.exe not found in PATH or Windows Kits 10." }}

foreach ($File in $Targets) {{
    Write-Host "[signtool] Signing $File..."
    $Args = @("sign", "/fd", "SHA256", "/tr", "http://timestamp.digicert.com", "/td", "SHA256", "/f", $env:ASTRACRADLE_WIN_CERT_PFX)
    if ($env:ASTRACRADLE_WIN_CERT_PASSWORD) {{
        $Args += @("/p", $env:ASTRACRADLE_WIN_CERT_PASSWORD)
    }}
    $Args += $File
    & $SignTool @Args
    if ($LASTEXITCODE -ne 0) {{ throw "signtool failed for $File" }}
}}
"""


LINUX_APPIMAGE_SCRIPT = f"""#!/usr/bin/env bash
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
echo "AppDir prepared at $APPDIR (run appimagetool $APPDIR dist/AstraCradle-v{__version__}-x86_64.AppImage)"
"""


def generate_all(out_dir: Path | None = None) -> list[Path]:
    target = out_dir or (ROOT / "packaging" / "installers")
    target.mkdir(parents=True, exist_ok=True)
    files = {
        target / "AstraCradle.iss": INNO_SETUP_TEMPLATE,
        target / "build_macos_dmg.sh": MACOS_DMG_SCRIPT,
        target / "build_linux_appimage.sh": LINUX_APPIMAGE_SCRIPT,
        target / "sign_windows.ps1": WINDOWS_SIGN_SCRIPT,
    }
    created: list[Path] = []
    for p, content in files.items():
        p.write_text(content, encoding="utf-8")
        if p.suffix == ".sh":
            p.chmod(0o755)
        created.append(p)
    return created


if __name__ == "__main__":
    for path in generate_all():
        print("Generated:", path)
