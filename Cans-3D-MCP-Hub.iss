; Inno Setup script for 罐头 · 3D MCP Hub (per-user install, no admin required)
;
; Build note (Pitfall #1):
;   Running PyInstaller from the repo root outputs to dist\Cans-3D-MCP-Hub\.
;   If you build inside a separate staging folder, ensure DistDir points to the
;   FRESHLY built dist\Cans-3D-MCP-Hub directory (never a stale dist copy) and
;   check output binary version resources before running ISCC.exe.
;   Example override:
;     ISCC.exe /DDistDir=C:\path\to\dist\Cans-3D-MCP-Hub /DOutputDir=C:\path\to\release Cans-3D-MCP-Hub.iss

#define MyAppName "罐头 · 3D MCP Hub"
#define MyAppVersion "0.3.7"
#define MyAppExeName "Cans-3D-MCP-Hub.exe"

#ifndef OutputDir
  #define OutputDir "release"
#endif
#ifndef IconFile
  #define IconFile "cans-mcp.ico"
#endif
#ifndef DistDir
  #define DistDir "dist\Cans-3D-MCP-Hub"
#endif

[Setup]
AppId={{7C1E5B2A-3D4F-4C8E-9A61-CANS3DMCPHUB}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=CANS STUDIO
DefaultDirName={localappdata}\Programs\Cans-3D-MCP-Hub
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir={#OutputDir}
OutputBaseFilename=Cans-3D-MCP-Hub-Setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#MyAppExeName},0
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; IconIndex: 0
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; IconIndex: 0; Tasks: desktopicon

[Run]
; Start the client through the desktop Explorer shell (via the Start menu shortcut,
; which keeps the install folder as working directory). Setup runs with
; Redirection Guard (EnforceRedirectionTrust=1) and Windows passes that on to
; child processes; launching explorer.exe delegates to the already running
; Explorer, so the client starts with EnforceRedirectionTrust=0 and 3ds Max
; launched from it does not hit DLL error 448.
Filename: "{win}\explorer.exe"; Parameters: """{group}\{#MyAppName}.lnk"""; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
