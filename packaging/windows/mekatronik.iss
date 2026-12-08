; Inno Setup: the installer of the Windows package (run by build.ps1 after PyInstaller, /DVersion=...).
;
; Per machine, one UAC prompt. The folder is not offered: the optional task of new USB ports runs
; {app}\mekatronik.exe as SYSTEM, so the program must stay where only administrators write (Program Files).
; Everything about the driver goes through the installed mekatronik.exe (driver --repair, --new-ports,
; --restore): the installer holds no driver logic of its own.

#ifndef Version
  #define Version "0.0.0"
#endif
#define Dist "..\..\dist\windows"
#define Cli "mekatronik.exe"
#define Gui "mekatronik-gui.exe"
#define Agent "mekatronik-agent.exe"
#define AgentName "Mekatronik Agent"
#define ToastId "io.github.davidedg.Mekatronik"

[Setup]
AppId={{ABD0F034-630F-4CE3-B4BA-E09355169D35}
AppName=Mekatronik
AppVersion={#Version}
AppVerName=Mekatronik {#Version}
AppPublisher=Davide Del Grande
AppPublisherURL=https://github.com/davidedg/mekatronik
AppSupportURL=https://github.com/davidedg/mekatronik/issues
DefaultDirName={autopf}\Mekatronik
DisableDirPage=yes
DisableProgramGroupPage=yes
UsePreviousAppDir=no
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.14393
OutputDir={#Dist}
OutputBaseFilename=mekatronik-{#Version}-setup
SetupIconFile=..\..\windows\Mekatronik.ico
UninstallDisplayIcon={app}\{#Gui}
UninstallDisplayName=Mekatronik
LicenseFile=..\..\LICENSE
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
; the installer logs to %TEMP% (Setup Log <date> #<n>.txt): what the driver steps printed.
; The uninstaller logs only when asked: unins000.exe /LOG=<file> (UninstallLogging wrote nothing when tried)
SetupLogging=yes

[Tasks]
Name: "newports"; Description: "Set the keyboard up by itself when it is plugged into another &USB port (otherwise Mekatronik asks each time, with an administrator prompt)"; GroupDescription: "USB ports:"

[InstallDelete]
; an update leaves nothing of the previous version's libraries behind
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#Dist}\mekatronik\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Mekatronik"; Filename: "{app}\{#Gui}"; Comment: "Configure the MEKA G-Unit keyboard"
Name: "{autoprograms}\{#AgentName}"; Filename: "{app}\{#Agent}"; Comment: "The keyboard's media and launch keys, its lights, the tray icon"

[Run]
; Also in a silent installation (winget, an update): the agent sets its start at sign-in the first time it
; runs, and an update has just ended the running one. Where Setup was started with administrator rights
; already, runasoriginaluser does nothing: the agent itself then starts again as the desktop's user.
Filename: "{app}\{#Agent}"; Description: "Start {#AgentName} (the tray icon; it then starts at every sign-in)"; Flags: postinstall nowait runasoriginaluser

[Code]
function Tool(const Params: String; var Lines: String): Integer;
// the installed command line tool, hidden -> its exit code (-1: it did not start) and what it printed
var
  Output: TExecOutput;
  I: Integer;
begin
  Lines := '';
  if not ExecAndCaptureOutput(ExpandConstant('{app}\{#Cli}'), Params, '', SW_HIDE, ewWaitUntilTerminated, Result,
                              Output) then
  begin
    Lines := SysErrorMessage(Result);
    Result := -1;
    exit;
  end;
  for I := 0 to GetArrayLength(Output.StdOut) - 1 do
    Lines := Lines + Output.StdOut[I] + #13#10;
  for I := 0 to GetArrayLength(Output.StdErr) - 1 do
    Lines := Lines + Output.StdErr[I] + #13#10;
  Log(Format('mekatronik %s -> %d: %s', [Params, Result, Lines]));
end;

function ProgramsRunning(): Boolean;
// is one of the three programs still there? (a program that was ended stays listed until it is really gone)
var
  Locator, Service, Found: Variant;
begin
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('.', 'root\cimv2');
    Found := Service.ExecQuery('SELECT ProcessId FROM Win32_Process WHERE Name = "{#Agent}" OR Name = "{#Gui}" ' +
                               'OR Name = "{#Cli}"');
    Result := Found.Count > 0;
  except
    Log('processes not listed: ' + GetExceptionMessage);
    Result := False;
  end;
end;

procedure StopPrograms();
// The agent holds the keyboard and the files: no update, and no driver restore, while it runs (any user's).
// An agent that was ended takes about 2 s to go, and its pipe stays that long once a program has used it:
// the tool would still find it "running". So this waits until the programs are gone.
var
  Code, Waited: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#Agent} /IM {#Gui} /IM {#Cli}', '', SW_HIDE,
       ewWaitUntilTerminated, Code);
  Waited := 0;
  while ProgramsRunning() and (Waited < 15000) do
  begin
    Sleep(200);
    Waited := Waited + 200;
  end;
  Log(Format('taskkill -> %d, programs gone after %d ms', [Code, Waited]));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopPrograms();
  Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Code: Integer;
  Lines: String;
begin
  if CurStep <> ssPostInstall then
    exit;
  Code := Tool('driver --repair', Lines);
  if Code <> 0 then
    SuppressibleMsgBox('The keyboard was not set up now:' + #13#10#13#10 + Trim(Lines) + #13#10#13#10 +
                       'Mekatronik offers to set it up when it runs with the keyboard connected.',
                       mbInformation, MB_OK, IDOK);
  if WizardIsTaskSelected('newports') then
    Code := Tool('driver --new-ports on', Lines)
  else
    Code := Tool('driver --new-ports off', Lines);
  if Code <> 0 then
    SuppressibleMsgBox('The set-up of new USB ports could not be changed:' + #13#10#13#10 + Trim(Lines),
                       mbError, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Code, Attempt: Integer;
  Lines: String;
begin
  if CurUninstallStep <> usUninstall then
    exit;
  StopPrograms();
  Tool('driver --new-ports off', Lines);
  // Windows' own driver back on every USB port: the media keys then work without Mekatronik.
  // Once more if an agent was started meanwhile (the tool refuses while one runs).
  for Attempt := 1 to 3 do
  begin
    Code := Tool('driver --restore', Lines);
    if (Code = 0) or (Pos('is running', Lines) = 0) then
      break;
    StopPrograms();
  end;
  if Code <> 0 then
    SuppressibleMsgBox('The keyboard did not get the driver of Windows back:' + #13#10#13#10 + Trim(Lines) + #13#10#13#10 +
                       'In Device Manager, uninstall "WinUsb Device" under "Universal Serial ' +
                       'Bus devices", then unplug the keyboard and plug it in again.', mbError, MB_OK, IDOK);
  // what the programs wrote for this user (the account that gave the administrator rights); profiles stay
  RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', '{#AgentName}');
  RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run', '{#AgentName}');
  RegDeleteKeyIncludingSubkeys(HKCU, 'Software\Mekatronik');
  RegDeleteKeyIncludingSubkeys(HKLM, 'SOFTWARE\Mekatronik');
  RegDeleteKeyIncludingSubkeys(HKCU, 'Software\Classes\AppUserModelId\{#ToastId}');
  DelTree(ExpandConstant('{localappdata}\Mekatronik'), True, True, True);
end;
