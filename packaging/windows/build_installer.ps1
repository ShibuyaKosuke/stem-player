# 配布用のインストーラ（Stem-Player-windows-x64-setup.exe）を作る（64ビットの Windows、PowerShell 7）。
# Python（python-build-standalone）と、uv.lock と同じ版の依存をすべて入れるので、使う人は uv などを入れなくてよい。
#
# 使い方: pwsh packaging/windows/build_installer.ps1
#         -AppOnly を付けると、dist\windows にアプリを作るところまでで終わる（check_models.ps1 で確かめる用）
# 必要なもの: uv、Visual Studio（C++ の再頒布用 DLL）、gcc（MinGW-w64）、Inno Setup 6
param([switch]$AppOnly)
$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true  # コマンドが失敗したら止める
Set-Location (Join-Path $PSScriptRoot "..\..")
$out = Join-Path (Get-Location) "dist"
$stage = Join-Path $out "windows"
$version = (Select-String -Path pyproject.toml -Pattern '^version = "(.*)"').Matches[0].Groups[1].Value
Write-Host "== Stem Player $version のインストーラを作ります"
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
New-Item -ItemType Directory -Force (Join-Path $stage "app") | Out-Null

Write-Host "== Python を入れる"
uv python install 3.11
$base = & (uv python find --no-project --managed-python 3.11) -c "import sys; print(sys.base_prefix)"
Copy-Item -Recurse $base (Join-Path $stage "python")
$home_ = Join-Path $stage "python"
$python = Join-Path $home_ "python.exe"
$site = Join-Path $home_ "Lib\site-packages"

Write-Host "== 依存を入れる（uv.lock と同じ版）"
uv export --frozen --no-dev --no-hashes --no-emit-project -o "$out\requirements.txt" | Out-Null
uv pip install --python $python --break-system-packages --no-deps --link-mode copy -r "$out\requirements.txt"

Write-Host "== Visual C++ のライブラリを入れる（入っていないパソコンでも動くように、python.exe の隣に置く）"
$redist = Get-ChildItem "$env:ProgramFiles\Microsoft Visual Studio\*\*\VC\Redist\MSVC\*\x64\Microsoft.VC*.CRT", "${env:ProgramFiles(x86)}\Microsoft Visual Studio\*\*\VC\Redist\MSVC\*\x64\Microsoft.VC*.CRT" -ErrorAction SilentlyContinue |
    Sort-Object { [version]$_.Parent.Parent.Name } | Select-Object -Last 1
if (-not $redist) { throw "Visual C++ の再頒布用 DLL が見つかりません" }
Write-Host $redist.FullName
Copy-Item "$($redist.FullName)\*.dll" $home_ -Force
Copy-Item "$($redist.Parent.FullName)\Microsoft.VC*.OpenMP\*.dll" $home_ -Force

Write-Host "== 使わない x264・x265（GPL）を、何もしないライブラリに置き換える"
foreach ($codec in "264", "265") {
    $lib = Get-ChildItem "$site\av.libs\libx$codec-*.dll"
    if (@($lib).Count -ne 1) { throw "libx$codec が見つかりません" }
    gcc -shared -O2 -Wall "-DX$codec" -static-libgcc -o $lib.FullName packaging/no_x26x.c
}
# PyAV の版が上がって必要な名前が変わると、ここで読み込めずに止まる。書き出しに使う音声の形式も確かめる
& $python -I -B -c "import av; [av.Codec(c, 'w') for c in ('libmp3lame', 'aac', 'flac', 'pcm_s16le')]"

Write-Host "== ライセンスの一覧を作る"
& $python -I -B -X utf8 packaging/notices.py "$stage\THIRD_PARTY_NOTICES.txt"
Copy-Item LICENSE "$stage\LICENSE.txt"

Write-Host "== 動かすのに使わないもの（C++ の開発用のファイル、作ったパソコンの場所が書かれたコマンド）を除く"
Remove-Item -Recurse -Force "$site\torch\include", "$home_\Scripts" -ErrorAction SilentlyContinue
Get-ChildItem "$site\torch\lib\*.lib" | Remove-Item -Force

Write-Host "== アプリのファイルを入れる"
Copy-Item app.py, separator.py, fission.py, share.py, beats.py, chords.py, lyrics.py, tab.py, drums.py, paper.py, updates.py, language.py, winmenu.py, pyproject.toml "$stage\app"  # pyproject.toml は、アプリが自分の版を知るため
Copy-Item -Recurse web, models, icon "$stage\app"
Copy-Item packaging\windows\launch.py $stage
# 入れるときに日時が変わっても使えるよう、日時を見ない形式の .pyc を作る
$PSNativeCommandUseErrorActionPreference = $false  # ライブラリの中には、わざと文法の違うファイルがある
& $python -m compileall -q -j 0 --invalidation-mode unchecked-hash "$home_\Lib" | Out-Null
$PSNativeCommandUseErrorActionPreference = $true
& $python -m compileall -q -f --invalidation-mode unchecked-hash "$stage\app"

if ($AppOnly) { Write-Host "作成しました: $stage"; exit 0 }

Write-Host "== インストーラにまとめる"
$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 が見つかりません（choco install innosetup か winget install JRSoftware.InnoSetup）" }
& $iscc /Q "/DVersion=$version" packaging\windows\installer.iss
$setup = Get-Item "$out\Stem-Player-windows-x64-setup.exe"
$size = (Get-ChildItem -Recurse $stage | Measure-Object Length -Sum).Sum
Write-Host ("作成しました: {0}（{1:N0}MB、入れたあとは {2:N0}MB）" -f $setup.FullName, ($setup.Length / 1MB), ($size / 1MB))
