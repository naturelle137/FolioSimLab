; Inno Setup script. Per-user install, no admin rights.
; Build: iscc /DAppVersion=0.1.0 /DSourceDir=<bundle folder> /DOutDir=<out dir> foliosimlab.iss
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
[Setup]
AppId={{6F2B8C1E-4D0A-4B7E-9A55-F01105111AB0}
AppName=FolioSimLab
AppVersion={#AppVersion}
AppPublisher=FolioSimLab contributors
DefaultDirName={autopf}\FolioSimLab
DefaultGroupName=FolioSimLab
PrivilegesRequired=lowest
OutputDir={#OutDir}
OutputBaseFilename=FolioSimLab-{#AppVersion}-windows-x64-setup
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile={#SourceDir}\_internal\LICENSE
UninstallDisplayIcon={app}\FolioSimLab.exe
[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
[Icons]
Name: "{group}\FolioSimLab"; Filename: "{app}\FolioSimLab.exe"
Name: "{autodesktop}\FolioSimLab"; Filename: "{app}\FolioSimLab.exe"; Tasks: desktopicon
[Tasks]
Name: "desktopicon"; Description: "Desktop shortcut"; Flags: unchecked
[Run]
Filename: "{app}\FolioSimLab.exe"; Description: "Start FolioSimLab"; Flags: nowait postinstall skipifsilent
