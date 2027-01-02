# build_installer.ps1 で作ったアプリ（dist\windows）の中の Python とコードで、モデルを使う処理を通しで動かす。
# GitHub Actions の「モデルの通し実行」で使う。
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\..")
$app = Join-Path (Get-Location) "dist\windows"
$python = "$app\python\python.exe"
$work = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { $env:TEMP }

# uv や Visual Studio のない状態にする
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
$env:STEM_PLAYER_SETTINGS = "$work\settings.json"
$env:STEM_PLAYER_APP_DIR = "$app\app"
$env:PYTHONUTF8 = "1"
[Console]::OutputEncoding = [Text.Encoding]::UTF8

Write-Host "== 歌詞のモデルが保存済みなら、Hugging Face に接続しないか"
& $python -s -B tests\test_model_download.py -v
if ($LASTEXITCODE -ne 0) { throw "歌詞のモデルの保存の確認に失敗しました" }

Write-Host "== モデルを通しで動かす"
& $python -s -B tests\smoke_models.py
if ($LASTEXITCODE -ne 0) { throw "モデルの通し実行に失敗しました" }
