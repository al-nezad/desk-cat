; Desk Cat installer (Inno Setup 6). Built by CI: ISCC /DAppVersion=1.1.1 /DSourceExe=...\DeskCat.exe packaging\installer.iss
; Per-user install (no admin): %LOCALAPPDATA%\Programs\Desk Cat, Start menu entry (so Windows search finds it),
; optional desktop icon and "Start with Windows", and an entry in Settings > Apps with an uninstaller.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceExe
  #define SourceExe "..\dist\DeskCat.exe"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

[Setup]
; AppId must never change: Windows uses it to recognise upgrades and the uninstaller.
AppId={{6F1C2B7A-4D3E-4E8B-9C1A-DE5CA7A11CE1}
AppName=Desk Cat
AppVersion={#AppVersion}
AppVerName=Desk Cat {#AppVersion}
AppPublisher=al-nezad
AppPublisherURL=https://github.com/al-nezad/desk-cat
AppSupportURL=https://github.com/al-nezad/desk-cat/issues
AppUpdatesURL=https://github.com/al-nezad/desk-cat/releases
DefaultDirName={autopf}\Desk Cat
DefaultGroupName=Desk Cat
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutputDir}
OutputBaseFilename=DeskCat-Setup
SetupIconFile=..\assets\desk_cat.ico
UninstallDisplayIcon={app}\DeskCat.exe
UninstallDisplayName=Desk Cat
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
; The running cat holds this mutex: setup and uninstall ask the user to quit it first.
AppMutex=DeskCat.SingleInstance
CloseApplications=no
VersionInfoVersion={#AppVersion}
VersionInfoProductName=Desk Cat
VersionInfoDescription=Desk Cat installer

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: unchecked
Name: "startup"; Description: "Start Desk Cat when I sign in to Windows"; GroupDescription: "Startup:"; Flags: unchecked

[Files]
; Updates overwrite the old program in place (ignoreversion: always replaced, never kept as "newer"). There is no
; separate uninstall step, so shortcuts, "Start with Windows" and the settings in %APPDATA%\DeskCat stay.
Source: "{#SourceExe}"; DestDir: "{app}"; DestName: "DeskCat.exe"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Desk Cat"; Filename: "{app}\DeskCat.exe"; WorkingDir: "{app}"; Comment: "A cat that types along with your keyboard"
Name: "{autodesktop}\Desk Cat"; Filename: "{app}\DeskCat.exe"; WorkingDir: "{app}"; Tasks: desktopicon
; Same shortcut name the app's own "Start with Windows" switch uses, so the two stay in sync.
Name: "{userstartup}\Desk Cat"; Filename: "{app}\DeskCat.exe"; WorkingDir: "{app}"; Tasks: startup

[Run]
Filename: "{app}\DeskCat.exe"; Description: "Start Desk Cat now"; Flags: nowait postinstall skipifsilent
; In-app update (silent install started by the running cat, which then quits): restart the cat afterwards.
; Pass /NORELAUNCH to skip this (CI's install test does).
Filename: "{app}\DeskCat.exe"; Flags: nowait; Check: WizardSilent and not NoRelaunch

[Code]
function NoRelaunch: Boolean;
begin
  Result := Pos('/NORELAUNCH', UpperCase(GetCmdTail)) > 0;
end;

function SetEnvironmentVariable(lpName, lpValue: String): Boolean;
  external 'SetEnvironmentVariableW@kernel32.dll stdcall';

function InitializeSetup(): Boolean;
var
  i: Integer;
begin
  { A running cat (a PyInstaller one-file app) that starts this setup passes on its _PYI_* variables; the cat
    restarted below would then look for the old cat's deleted temp folder ("Failed to load Python DLL").
    This tells the restarted cat's launcher to ignore them. }
  SetEnvironmentVariable('PYINSTALLER_RESET_ENVIRONMENT', '1');
  { In-app update: the running cat starts this setup with /DESKCATWAIT and then quits. Wait (up to 30 s) until
    it has let go of its single-instance mutex, so a silent update never meets the "Desk Cat is running" check. }
  if Pos('/DESKCATWAIT', UpperCase(GetCmdTail)) > 0 then
  begin
    i := 0;
    while CheckForMutexes('DeskCat.SingleInstance') and (i < 120) do
    begin
      Sleep(250);
      i := i + 1;
    end;
    Log(Format('DeskCat: waited %d ms for the running cat to quit', [i * 250]));
  end;
  Result := True;
end;

[UninstallDelete]
; The app may have created this itself (Settings > Start with Windows).
Type: files; Name: "{userstartup}\Desk Cat.lnk"
; Settings in %APPDATA%\DeskCat are kept on purpose (a reinstall keeps your cat's coat and position).
