; AstraCradle Windows Installer Script (Inno Setup 6+)
[Setup]
AppName=AstraCradle
AppVersion=2.8.0
AppPublisher=AstraCradle Local Studio
DefaultDirName={localappdata}\Programs\AstraCradle
DefaultGroupName=AstraCradle
OutputDir=..\..\dist
OutputBaseFilename=AstraCradle-Setup-v2.8.0
SetupIconFile=..\..\assets\astracradle.ico
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest

[Files]
Source: "..\..\dist\AstraCradle\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\AstraCradle"; Filename: "{app}\AstraCradle.exe"
Name: "{autodesktop}\AstraCradle"; Filename: "{app}\AstraCradle.exe"

[UninstallRun]
Filename: "{app}\AstraCradle.exe"; Parameters: "--uninstall"; RunOnceId: "AstraCradleCleanUninstall"
