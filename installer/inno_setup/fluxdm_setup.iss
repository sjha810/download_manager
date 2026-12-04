; FluxDM Inno Setup 6 Installer Script
; Target: Windows 10 & Windows 11 (x64)

#define MyAppName "FluxDM"
#define MyAppDisplayName "FluxDM Download Manager"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "FluxDM"
#define MyAppExeName "FluxDM.exe"
#define NativeHostName "com.fluxdm.native_host"

[Setup]
AppId={{7E8B5F4A-9B8A-4D87-A2C6-1A5E6C91B401}
AppName={#MyAppDisplayName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppDisplayName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppDisplayName}
DisableProgramGroupPage=yes
OutputDir=..\output
OutputBaseFilename=FluxDM-Setup-{#MyAppVersion}
SetupIconFile=..\windows\fluxdm.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "reg_chrome"; Description: "Register Native Messaging for Google Chrome"; GroupDescription: "Browser Integrations (Optional):"; Check: IsChromeInstalled
Name: "reg_edge"; Description: "Register Native Messaging for Microsoft Edge"; GroupDescription: "Browser Integrations (Optional):"; Check: IsEdgeInstalled
Name: "reg_brave"; Description: "Register Native Messaging for Brave Browser"; GroupDescription: "Browser Integrations (Optional):"; Check: IsBraveInstalled
Name: "reg_firefox"; Description: "Register Native Messaging for Mozilla Firefox"; GroupDescription: "Browser Integrations (Optional):"; Check: IsFirefoxInstalled

[Files]
Source: "..\dist\FluxDM\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\..\browser-extension\packages\*"; DestDir: "{app}\extensions"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppDisplayName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppDisplayName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Google\Chrome\NativeMessagingHosts\{#NativeHostName}"; ValueType: string; ValueData: "{app}\native_hosts\{#NativeHostName}.chrome.json"; Flags: uninsdeletekey; Tasks: reg_chrome
Root: HKCU; Subkey: "Software\Microsoft\Edge\NativeMessagingHosts\{#NativeHostName}"; ValueType: string; ValueData: "{app}\native_hosts\{#NativeHostName}.edge.json"; Flags: uninsdeletekey; Tasks: reg_edge
Root: HKCU; Subkey: "Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\{#NativeHostName}"; ValueType: string; ValueData: "{app}\native_hosts\{#NativeHostName}.brave.json"; Flags: uninsdeletekey; Tasks: reg_brave
Root: HKCU; Subkey: "Software\Mozilla\NativeMessagingHosts\{#NativeHostName}"; ValueType: string; ValueData: "{app}\native_hosts\{#NativeHostName}.firefox.json"; Flags: uninsdeletekey; Tasks: reg_firefox

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppDisplayName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
function IsChromeInstalled(): Boolean;
begin
  Result := FileExists(ExpandConstant('{pf}\Google\Chrome\Application\chrome.exe')) or
            FileExists(ExpandConstant('{localappdata}\Google\Chrome\Application\chrome.exe'));
end;

function IsEdgeInstalled(): Boolean;
begin
  Result := FileExists(ExpandConstant('{pf}\Microsoft\Edge\Application\msedge.exe')) or
            FileExists(ExpandConstant('{pf32}\Microsoft\Edge\Application\msedge.exe'));
end;

function IsBraveInstalled(): Boolean;
begin
  Result := FileExists(ExpandConstant('{pf}\BraveSoftware\Brave-Browser\Application\brave.exe')) or
            FileExists(ExpandConstant('{localappdata}\BraveSoftware\Brave-Browser\Application\brave.exe'));
end;

function IsFirefoxInstalled(): Boolean;
begin
  Result := FileExists(ExpandConstant('{pf}\Mozilla Firefox\firefox.exe')) or
            FileExists(ExpandConstant('{pf32}\Mozilla Firefox\firefox.exe'));
end;

procedure WriteNativeManifest(FilePath, HostExe, BrowserKind: String);
var
  Json: String;
begin
  StringChangeEx(HostExe, '\', '\\', True);
  if BrowserKind = 'firefox' then
  begin
    Json := '{' + #13#10 +
      '  "name": "{#NativeHostName}",' + #13#10 +
      '  "description": "FluxDM Desktop Native Messaging Host",' + #13#10 +
      '  "path": "' + HostExe + '",' + #13#10 +
      '  "type": "stdio",' + #13#10 +
      '  "allowed_extensions": ["fluxdm@fluxdm.local"]' + #13#10 +
      '}';
  end
  else
  begin
    Json := '{' + #13#10 +
      '  "name": "{#NativeHostName}",' + #13#10 +
      '  "description": "FluxDM Desktop Native Messaging Host",' + #13#10 +
      '  "path": "' + HostExe + '",' + #13#10 +
      '  "type": "stdio",' + #13#10 +
      '  "allowed_origins": ["chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/"]' + #13#10 +
      '}';
  end;
  SaveStringToFile(FilePath, Json, False);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ManifestDir, HostExe: String;
begin
  if CurStep = ssPostInstall then
  begin
    ManifestDir := ExpandConstant('{app}\native_hosts');
    ForceDirectories(ManifestDir);
    HostExe := ExpandConstant('{app}\fluxdm-native-host.exe');
    WriteNativeManifest(ManifestDir + '\{#NativeHostName}.chrome.json', HostExe, 'chromium');
    WriteNativeManifest(ManifestDir + '\{#NativeHostName}.edge.json', HostExe, 'chromium');
    WriteNativeManifest(ManifestDir + '\{#NativeHostName}.brave.json', HostExe, 'chromium');
    WriteNativeManifest(ManifestDir + '\{#NativeHostName}.firefox.json', HostExe, 'firefox');
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{userprofile}\.fluxdm');
    if DirExists(DataDir) then
    begin
      if MsgBox('Do you want to remove your FluxDM database, logs, and settings (' + DataDir + ')?' + #13#10 +
                'Choose No to preserve user data for future upgrades.',
                mbConfirmation, MB_YESNO) = IDYES then
      begin
        DelTree(DataDir, True, True, True);
      end;
    end;
  end;
end;
