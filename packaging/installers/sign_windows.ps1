# Optional Windows Authenticode signing helper for AstraCradle v2.8.0
# Set ASTRACRADLE_WIN_CERT_PFX (and optionally ASTRACRADLE_WIN_CERT_PASSWORD) before running.
$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$Targets = @(
    (Join-Path $RepoRoot "dist\AstraCradle\AstraCradle.exe"),
    (Join-Path $RepoRoot "dist\AstraCradle-Setup-v2.8.0.exe")
) | Where-Object { Test-Path $_ }

if (-not $env:ASTRACRADLE_WIN_CERT_PFX) {
    Write-Host "[signtool] Unsigned local build (set ASTRACRADLE_WIN_CERT_PFX to sign against SmartScreen)."
    exit 0
}

$SignTool = Get-Command signtool.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
if (-not $SignTool) {
    $KitRoot = "${env:ProgramFiles(x86)}\Windows Kits\10\bin"
    if (Test-Path $KitRoot) {
        $SignTool = Get-ChildItem -Path $KitRoot -Filter signtool.exe -Recurse -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match "x64" } | Select-Object -First 1 -ExpandProperty FullName
    }
}
if (-not $SignTool) { throw "signtool.exe not found in PATH or Windows Kits 10." }

foreach ($File in $Targets) {
    Write-Host "[signtool] Signing $File..."
    $Args = @("sign", "/fd", "SHA256", "/tr", "http://timestamp.digicert.com", "/td", "SHA256", "/f", $env:ASTRACRADLE_WIN_CERT_PFX)
    if ($env:ASTRACRADLE_WIN_CERT_PASSWORD) {
        $Args += @("/p", $env:ASTRACRADLE_WIN_CERT_PASSWORD)
    }
    $Args += $File
    & $SignTool @Args
    if ($LASTEXITCODE -ne 0) { throw "signtool failed for $File" }
}
