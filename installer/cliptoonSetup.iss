; Inno Setup script: turns dist\Cliptoon (from PyInstaller) into CliptoonSetup.exe.
; Built by .github/workflows/buildWindows.yml:  ISCC /DMyAppVersion=0.1.0 cliptoonSetup.iss

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif

[Setup]
AppId={{6F3C2B9E-4A1D-4E7B-9C55-2D8A0F1B7C3E}
AppName=Cliptoon
AppVersion={#MyAppVersion}
AppPublisher=Cliptoon
DefaultDirName={localappdata}\Programs\Cliptoon
DisableProgramGroupPage=yes
; Installs just for the current user, so no admin prompt.
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=CliptoonSetup
SetupIconFile=..\assets\cliptoonIcon.ico
UninstallDisplayIcon={app}\Cliptoon.exe
UninstallDisplayName=Cliptoon
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Clear the old version's files on upgrade so nothing stale is left behind.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Cliptoon\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Cliptoon"; Filename: "{app}\Cliptoon.exe"
Name: "{autodesktop}\Cliptoon"; Filename: "{app}\Cliptoon.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Cliptoon.exe"; Description: "{cm:LaunchProgram,Cliptoon}"; Flags: nowait postinstall skipifsilent
; In-app updates run this installer with /SILENT /RELAUNCH=1, so open the app again afterwards.
Filename: "{app}\Cliptoon.exe"; Flags: nowait; Check: ShouldRelaunch

[Code]
function ShouldRelaunch: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:relaunch|0}') = '1');
end;
