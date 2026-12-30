; Inno Setup script for the CodeMap app (run through build.ps1: ISCC /DAppVersion=x.y.z installer.iss).
; Installs for the current user only (no admin rights): %LOCALAPPDATA%\Programs\CodeMap.
; Uninstall removes the program only; maps (%USERPROFILE%\.iw-code-map or the folder chosen in the app) stay.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{6F1C2A57-3E0B-4C8E-9C1D-5B2E7A4C9D31}
AppName=CodeMap
AppVersion={#AppVersion}
AppVerName=CodeMap {#AppVersion}
AppPublisher=CodeMap
DefaultDirName={localappdata}\Programs\CodeMap
DefaultGroupName=CodeMap
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=CodeMap-Setup-{#AppVersion}
SetupIconFile=codemap.ico
UninstallDisplayIcon={app}\CodeMap.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; force: an AI (Claude Code / Codex) may keep codemap-cli.exe running as its MCP server; it has no window to close
CloseApplications=force
; Setup opens the app after installing, and the app would inherit this rule of Setup: it then could not follow folder
; links (junctions) made without admin rights, such as the one Codex is installed behind, and said "Codex is not on this
; machine" after every update. It guards installers that run as admin; this one never does.
RedirectionGuard=no

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Tạo biểu tượng ngoài Desktop"; GroupDescription: "Thêm:"

[Files]
Source: "dist\CodeMap\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; an update replaces the whole program folder (no files left from an older version)
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\CodeMap"; Filename: "{app}\CodeMap.exe"
Name: "{userdesktop}\CodeMap"; Filename: "{app}\CodeMap.exe"; Tasks: desktopicon

[UninstallRun]
; Claude Code / Codex connected to this app (Kết nối AI): take the entry out, it would point to a missing program
Filename: "{app}\codemap-cli.exe"; Parameters: "connect all --off"; Flags: runhidden waituntilterminated; RunOnceId: "mcpoff"

[Run]
Filename: "{app}\CodeMap.exe"; Description: "Mở CodeMap"; Flags: nowait postinstall skipifsilent
; update from inside the app (silent install): open the new version again
Filename: "{app}\CodeMap.exe"; Flags: nowait; Check: WizardSilent
