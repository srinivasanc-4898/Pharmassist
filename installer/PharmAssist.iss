; PharmAssist - Windows installer (Inno Setup 6)
; Built by .github/workflows/build-windows.yml, or by hand on Windows:
;   pyinstaller build.spec
;   iscc /DAppVersion=2.1.0 installer\PharmAssist.iss
; Output: installer\Output\PharmAssist-Setup-<version>.exe
;
; Same AppId as the earlier MedBill Pro installer, so this upgrades it in place.
; The pharmacy's data lives in %APPDATA%\PharmAssist (database + backups) and
; is NEVER removed by uninstalling or upgrading.

#ifndef AppVersion
  #define AppVersion "2.1.0"
#endif

[Setup]
AppId={{6E7C2B1A-4F0D-4C8E-9A51-3D2B7F1E9C40}
AppName=PharmAssist
AppVersion={#AppVersion}
AppPublisher=PharmAssist
DefaultDirName={autopf}\PharmAssist
DefaultGroupName=PharmAssist
UninstallDisplayIcon={app}\PharmAssist.exe
OutputDir=Output
OutputBaseFilename=PharmAssist-Setup-{#AppVersion}
SetupIconFile=..\assets\icon.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
MinVersion=10.0
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\PharmAssist\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\PharmAssist"; Filename: "{app}\PharmAssist.exe"
Name: "{group}\Check PharmAssist installation"; Filename: "{app}\PharmAssist.exe"; Parameters: "--self-test --report ""{userdesktop}\PharmAssist-selftest.json"""
Name: "{group}\Uninstall PharmAssist"; Filename: "{uninstallexe}"
Name: "{autodesktop}\PharmAssist"; Filename: "{app}\PharmAssist.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\PharmAssist.exe"; Description: "Start PharmAssist now"; Flags: nowait postinstall skipifsilent
