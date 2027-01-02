; Stem Player のインストーラ（Inno Setup 6）。packaging/windows/build_installer.ps1 から使う。
; 管理者の権限なしで、使う人のフォルダ（%LOCALAPPDATA%\Programs\Stem Player）に入れる。
; 曲のライブラリと設定は別の場所にあるので、入れ直しても消しても残る。

[Setup]
AppId={{6D0F6C0B-3B0E-4C53-9C9E-5B1E0A7D5F21}
AppName=Stem Player
AppVersion={#Version}
AppVerName=Stem Player {#Version}
AppPublisher=Kosuke Shibuya
AppPublisherURL=https://shibuyakosuke.github.io/stem-player/
AppSupportURL=https://github.com/ShibuyaKosuke/stem-player/wiki
VersionInfoVersion={#Version}
SourceDir=..\..
OutputDir=dist
OutputBaseFilename=Stem-Player-windows-x64-setup
SetupIconFile=icon\icon.ico
UninstallDisplayIcon={app}\app\icon\icon.ico
DefaultDirName={autopf}\Stem Player
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17134
DisableProgramGroupPage=yes
DisableDirPage=auto
ShowLanguageDialog=no
; 日本語だけだった前の版から更新するときも、Windows の言語に合わせる
UsePreviousLanguage=no
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
; 起動している間は、入れ直しと削除の前に、閉じるよう案内する（app.py が同じ名前の印を作る）
AppMutex=StemPlayer.App

[Languages]
; Windows の表示の言語に合わせる。日本語でなければ、先に書いた英語になる
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"

[CustomMessages]
english.NoWebView2=Stem Player needs the Microsoft Edge WebView2 Runtime to show its window, and it isn’t installed on this PC.%n%nDownload it from Microsoft now? Install it before you start Stem Player.
japanese.NoWebView2=画面の表示に必要な Microsoft Edge WebView2 ランタイムが入っていません。%nMicrosoft のサイトからダウンロードしますか？（入れてから Stem Player を起動してください）

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"

[InstallDelete]
; 前の版のファイルが混ざらないよう、入れる前に消す
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\app"

[Files]
Source: "dist\windows\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Stem Player"; Filename: "{app}\python\pythonw.exe"; Parameters: "-E -s -B ""{app}\launch.py"""; WorkingDir: "{app}"; IconFilename: "{app}\app\icon\icon.ico"; AppUserModelID: "StemPlayer.App"
Name: "{autodesktop}\Stem Player"; Filename: "{app}\python\pythonw.exe"; Parameters: "-E -s -B ""{app}\launch.py"""; WorkingDir: "{app}"; IconFilename: "{app}\app\icon\icon.ico"; AppUserModelID: "StemPlayer.App"; Tasks: desktopicon

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-E -s -B ""{app}\launch.py"""; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,Stem Player}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\app"

[Code]
const
  WebView2 = 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function HasWebView2: Boolean;
var
  V: String;
begin
  Result := (RegQueryStringValue(HKLM32, 'SOFTWARE\' + WebView2, 'pv', V) or RegQueryStringValue(HKCU, 'Software\' + WebView2, 'pv', V))
    and (V <> '') and (V <> '0.0.0.0');
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Code: Integer;
begin
  if (CurStep = ssPostInstall) and not HasWebView2 then
    if SuppressibleMsgBox(CustomMessage('NoWebView2'), mbConfirmation, MB_YESNO, IDNO) = IDYES then
      ShellExec('open', 'https://go.microsoft.com/fwlink/p/?LinkId=2124703', '', '', SW_SHOWNORMAL, ewNoWait, Code);
end;
