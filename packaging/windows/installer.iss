; Instalador do manga2kindle para Windows (Inno Setup 6)
; Compilado pelo GitHub Actions:  iscc /DAppVersion=1.2.3 packaging\windows\installer.iss
; Espera: dist\manga2kindle\ (PyInstaller + pasta suwayomi com Java) e
;         packaging\windows\MicrosoftEdgeWebview2Setup.exe (instalador do WebView2)

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6E2B0D4C-8E61-4A3E-9C55-2F1B7C1A9D10}
AppName=manga2kindle
AppVersion={#AppVersion}
AppPublisher=manga2kindle
DefaultDirName={localappdata}\Programs\manga2kindle
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\..\dist\installer
OutputBaseFilename=manga2kindle-setup-{#AppVersion}
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\manga2kindle.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
InfoAfterFile=antes_de_usar.txt

[Languages]
Name: "pt"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Criar atalho na Área de Trabalho"; GroupDescription: "Atalhos:"

[Files]
Source: "..\..\dist\manga2kindle\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "antes_de_usar.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "MicrosoftEdgeWebview2Setup.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: NeedsWebView2

[Icons]
Name: "{autoprograms}\manga2kindle"; Filename: "{app}\manga2kindle.exe"
Name: "{autoprograms}\manga2kindle - antes de usar"; Filename: "{app}\antes_de_usar.txt"
Name: "{autodesktop}\manga2kindle"; Filename: "{app}\manga2kindle.exe"; Tasks: desktopicon

[Run]
; WebView2 (a janela do app). Já vem no Windows 11 e na maioria dos Windows 10.
Filename: "{tmp}\MicrosoftEdgeWebview2Setup.exe"; Parameters: "/silent /install"; StatusMsg: "Instalando o WebView2 da Microsoft…"; Check: NeedsWebView2; Flags: waituntilterminated
; Kindle Previewer: traz o kindlegen, que gera o MOBI. É da Amazon e não pode vir junto.
Filename: "https://kdp.amazon.com/pt_BR/help/topic/G202131170"; Description: "Abrir a página do Kindle Previewer (grátis, da Amazon; necessário para gerar MOBI)"; Flags: shellexec postinstall skipifsilent nowait; Check: not KindlePreviewerInstalled
Filename: "https://keiyoushi.github.io/"; Description: "Abrir o site do repositório de extensões Keiyoushi"; Flags: shellexec postinstall skipifsilent nowait unchecked
Filename: "{app}\manga2kindle.exe"; Description: "Abrir o manga2kindle"; Flags: postinstall skipifsilent nowait

[UninstallRun]
Filename: "{cmd}"; Parameters: "/C taskkill /F /IM manga2kindle.exe"; Flags: runhidden; RunOnceId: "KillApp"

[Messages]
pt.FinishedLabel=O manga2kindle foi instalado. Na primeira vez, o app abre em Opções › Começar, com o que falta para funcionar (repositório de extensões, Kindle Previewer e o Kindle no cabo).

[Code]
const
  WV2 = 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function HasWV2(Root: Integer; Key: String): Boolean;
var V: String;
begin
  Result := RegQueryStringValue(Root, Key, 'pv', V) and (V <> '') and (V <> '0.0.0.0');
end;

function NeedsWebView2: Boolean;
begin
  Result := not (HasWV2(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}')
             or HasWV2(HKLM, WV2) or HasWV2(HKCU, WV2));
end;

function KindlePreviewerInstalled: Boolean;
var Code: Integer; Txt: AnsiString; F: String;
begin
  Result := False;
  F := ExpandConstant('{tmp}\kp.txt');
  if Exec('powershell.exe', '-NoProfile -Command "if (Get-AppxPackage *KindlePreviewer*) { ''sim'' | Out-File -Encoding ascii ''' + F + ''' }"',
          '', SW_HIDE, ewWaitUntilTerminated, Code) then
    Result := LoadStringFromFile(F, Txt) and (Pos('sim', Txt) > 0);
  if not Result then
    Result := DirExists(ExpandConstant('{localappdata}\Amazon\Kindle Previewer 3'));
end;
