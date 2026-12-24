# できたインストーラを実際に入れて、モデルの通し実行、起動、削除までを確かめる（GitHub Actions 用）。
# 今のユーザーに入っている Stem Player を入れ直して消すので、普段使っているパソコンでは実行しない。
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\..")
if (-not $env:CI) { throw "GitHub Actions の中だけで実行してください" }
$setup = Join-Path (Get-Location) "dist\Stem-Player-windows-x64-setup.exe"
$app = Join-Path $env:LOCALAPPDATA "Programs\Stem Player"
$work = Join-Path $env:RUNNER_TEMP "installer-test"
New-Item -ItemType Directory -Force $work | Out-Null

function Install {
    $p = Start-Process $setup -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=`"$work\install.log`"" -PassThru -Wait
    if ($p.ExitCode -ne 0) { Get-Content "$work\install.log" -Tail 40; throw "入れられませんでした（$($p.ExitCode)）" }
}

Write-Host "== 入れる（2回目は、上書きの確認。前の版だけにあったファイルは残らない）"
Install
Set-Content "$app\app\old.py" "x"
Install
if (Test-Path "$app\app\old.py") { throw "前の版のファイルが残っています" }
$python = "$app\python\python.exe"

# uv や Visual Studio のない状態にする
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
$env:STEM_PLAYER_SETTINGS = "$work\settings.json"
$env:PYTHONUTF8 = "1"
[Console]::OutputEncoding = [Text.Encoding]::UTF8

Write-Host "== Visual C++ のライブラリを、パソコンに入っているものではなく、アプリの中から読んでいるか"
& $python -s -B packaging\windows\check_dlls.py "$app"
if ($LASTEXITCODE -ne 0) { throw "ライブラリの確認に失敗しました" }

$env:STEM_PLAYER_APP_DIR = "$app\app"
Write-Host "== 歌詞のモデルが保存済みなら、Hugging Face に接続しないか"
& $python -s -B tests\test_model_download.py -v
if ($LASTEXITCODE -ne 0) { throw "歌詞のモデルの保存の確認に失敗しました" }

Write-Host "== モデルを通しで動かす"
& $python -s -B tests\smoke_models.py
if ($LASTEXITCODE -ne 0) { throw "モデルの通し実行に失敗しました" }

Write-Host "== スタートメニューから起動する（利用者の Python の設定に影響されないかも見る）"
$env:STEM_PLAYER_LIBRARY = "$work\library"
$env:PYTHONPATH = "$work\nothing"; $env:PYTHONHOME = "$work\nothing"
$link = Join-Path ([Environment]::GetFolderPath("Programs")) "Stem Player.lnk"
if (-not (Test-Path $link)) { throw "スタートメニューにありません" }
Start-Process $link
$env:PYTHONPATH = $null; $env:PYTHONHOME = $null
$window = $null
foreach ($i in 1..60) {
    Start-Sleep 1
    $window = Get-Process pythonw -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle -eq "Stem Player" -and $_.Path -like "$app*" }
    if ($window) { break }
}
if (-not $window) { throw "ウィンドウが開きません" }
Start-Sleep 10
if (-not (Get-Process msedgewebview2 -ErrorAction SilentlyContinue)) { throw "画面（WebView2）が動いていません" }
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$screen = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$image = New-Object System.Drawing.Bitmap $screen.Width, $screen.Height
[System.Drawing.Graphics]::FromImage($image).CopyFromScreen(0, 0, 0, 0, $image.Size)
$image.Save((Join-Path (Get-Location) "dist\windows-screen.png"))

Write-Host "== 起動している間は、入れ直しを止めるか"
$p = Start-Process $setup -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -PassThru -Wait
if ($p.ExitCode -eq 0) { throw "起動しているのに、上書きしました" }
$window.CloseMainWindow() | Out-Null
if (-not $window.WaitForExit(20000)) { throw "ウィンドウを閉じても終わりません" }

Write-Host "== 消す（曲のライブラリは残る）"
Start-Process "$app\unins000.exe" -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait
foreach ($i in 1..60) { if (-not (Test-Path $app)) { break }; Start-Sleep 1 }  # 最後の片付けは、別のプロセスが行う
if (Test-Path $app) { Get-ChildItem -Recurse $app | Select-Object -First 20; throw "消したあとにファイルが残っています" }
if (Test-Path $link) { throw "スタートメニューに残っています" }
if (-not (Test-Path "$work\library")) { throw "曲のライブラリが消えました" }
Write-Host "すべて確かめました"
