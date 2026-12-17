# Windowsで、デスクトップとスタートメニューから起動できる「Stem Player」のショートカットを作る。
# make_app.cmd をダブルクリックするか、PowerShell で .\make_app.ps1 を実行する（フォルダを移動したら再実行）。
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$root = $PSScriptRoot

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "uv が見つかりません。PowerShell で次を実行してから、もう一度実行してください:" -ForegroundColor Red
    Write-Host "  winget install --id=astral-sh.uv -e"
    exit 1
}

uv sync
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$python = Join-Path $root ".venv\Scripts\pythonw.exe"  # pythonw: 黒いコンソール画面を出さない
$shell = New-Object -ComObject WScript.Shell
$places = @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))
foreach ($dir in $places) {
    $link = $shell.CreateShortcut((Join-Path $dir "Stem Player.lnk"))
    $link.TargetPath = $python
    $link.Arguments = '"' + (Join-Path $root "app.py") + '"'
    $link.WorkingDirectory = $root
    $link.IconLocation = (Join-Path $root "icon\icon.ico")
    $link.Description = "Stem Player"
    $link.Save()
}
Write-Host "作成しました: デスクトップとスタートメニューの「Stem Player」" -ForegroundColor Green
