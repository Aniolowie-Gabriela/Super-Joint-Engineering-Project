; Instalator EU4 Supportera. Buduje go tools/build-installer.py --iscc <ISCC.exe> (Inno Setup 6).
#ifndef PayloadDir
  #error Uruchom tools/build-installer.py z opcja --iscc.
#endif

[Setup]
AppId={{6B0E1B52-2C0B-4E0B-9B53-9C6B0D6E3A41}
AppName=EU4 Supporter
AppVersion={#AppVersion}
AppVerName=EU4 Supporter {#AppVersion}
AppPublisher=Aniolowie-Gabriela
AppPublisherURL=https://github.com/Aniolowie-Gabriela/Super-Joint-Engineering-Project
DefaultDirName={localappdata}\Programs\EU4 Supporter
; bez pytan: folder, grupa i ikona na pulpicie sa wybrane za gracza
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
SetupIconFile={#PayloadDir}\Supporter.ico
UninstallDisplayIcon={app}\Supporter.ico
OutputBaseFilename=EU4-Supporter-Setup-x64
Compression=lzma2/max
SolidCompression=yes
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "pl"; MessagesFile: "compiler:Languages\Polish.isl"

[Messages]
pl.FinishedLabel=Supporter jest gotowy. Przy pierwszym uruchomieniu pokaże, czego mu jeszcze brakuje.

[InstallDelete]
; stare pliki poprzedniej wersji; dane gracza sa gdzie indziej (%LOCALAPPDATA%\EU4 Supporter)
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\python"

[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\EU4 Supporter"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m eu4_supporter"; WorkingDir: "{app}"; IconFilename: "{app}\Supporter.ico"
Name: "{autodesktop}\EU4 Supporter"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m eu4_supporter"; WorkingDir: "{app}"; IconFilename: "{app}\Supporter.ico"

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-m eu4_supporter"; WorkingDir: "{app}"; Description: "Uruchom Supportera"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\python\pythonw.exe"; Parameters: "-m eu4_supporter --quit"; WorkingDir: "{app}"; RunOnceId: "Zamknij"; Flags: runhidden

[UninstallDelete]
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\python"

[Code]
// Dzialajacy Supporter trzyma swoje pliki, wiec przed aktualizacja prosimy go o zamkniecie.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\python\pythonw.exe')) then
    Exec(ExpandConstant('{app}\python\pythonw.exe'), '-m eu4_supporter --quit', ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Code);
end;
