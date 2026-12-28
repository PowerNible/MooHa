; Packs the built program into one file that installs it for the current user, with shortcuts: iscc packaging\setup.iss
#define File FileOpen("..\src\mooha\__init__.py")
#define Line FileRead(File)
[Setup]
AppId=MooHa
AppName=MooHa
AppVersion={#Copy(Line, 16, Len(Line) - 16)}
AppPublisher=PowerNible
AppPublisherURL=https://github.com/PowerNible/MooHa
DefaultDirName={localappdata}\Programs\MooHa
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=mooha.ico
UninstallDisplayIcon={app}\MooHa.exe
OutputDir=..\dist
OutputBaseFilename=MooHa-windows-amd64-setup
SolidCompression=yes
WizardStyle=modern
[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
[Files]
Source: "..\dist\MooHa\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
[Icons]
Name: "{userprograms}\MooHa"; Filename: "{app}\MooHa.exe"
Name: "{userdesktop}\MooHa"; Filename: "{app}\MooHa.exe"
[Run]
Filename: "{app}\MooHa.exe"; Description: "Start MooHa"; Flags: nowait postinstall skipifsilent
