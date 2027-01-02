#!/bin/bash
# 配布用の Stem Player.app を作る（macOS、Apple シリコン）。
# Python（python-build-standalone）と、uv.lock と同じ版の依存をすべてアプリの中に入れるので、
# 使う人は uv や Homebrew を入れなくてよい。#22（Mac App Store での配布）の第1段階。
#
# 使い方: packaging/build_app.sh [出力先のフォルダ（既定: dist）]
# 必要なもの: uv、Xcode のコマンドラインツール（clang・codesign）
set -euo pipefail
cd "$(dirname "$0")/.."
OUT="${1:-dist}"
APP="$OUT/Stem Player.app"
RESOURCES="$APP/Contents/Resources"
PYTHON_VERSION=3.11
VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -1)

echo "== Stem Player.app $VERSION を $OUT に作ります"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$RESOURCES/app"

echo "== Python $PYTHON_VERSION を入れる"
uv python install "$PYTHON_VERSION"
# uv python find は ~/.local/bin の入り口（リンク）を返すことがあるので、Python 自身に本体の場所を聞く
PYTHON_HOME=$("$(uv python find --no-project "$PYTHON_VERSION")" -c "import sys; print(sys.base_prefix)")
echo "Python の本体: $PYTHON_HOME"
cp -R "$PYTHON_HOME" "$RESOURCES/python"
# アプリの外を指すリンクがあると署名できないので、中身のコピーに置き換える
find "$RESOURCES/python" -type l | while read -r link; do
    target=$(readlink "$link")
    case "$target" in
        /*) echo "アプリの外を指すリンクを置き換えます: ${link#$APP/} -> $target"; rm "$link"; cp -R "$target" "$link" ;;
    esac
done
PYTHON="$RESOURCES/python/bin/python3"

echo "== 依存を入れる（uv.lock と同じ版）"
uv export --frozen --no-dev --no-hashes --no-emit-project -o "$OUT/requirements.txt" >/dev/null
# python-build-standalone は「外部で管理されている」印があるので、--break-system-packages で入れる
uv pip install --python "$PYTHON" --break-system-packages --no-deps --compile-bytecode -r "$OUT/requirements.txt"

echo "== 使わない x264・x265（GPL）を、何もしないライブラリに置き換える"
DYLIBS=$(echo "$RESOURCES"/python/lib/python*/site-packages/av/.dylibs)
for codec in 264 265; do
    lib=$(ls "$DYLIBS"/libx$codec.*.dylib)
    # 途中で exit すると、まだ書いている otool が失敗して止まることがあるので、最後まで読む
    version=$(otool -l "$lib" | awk '/LC_ID_DYLIB/ {found=1} found && /current version/ {print $3; found=0}')
    clang -dynamiclib -O2 -Wall -mmacosx-version-min=14.0 "-DX$codec" -install_name "@loader_path/$(basename "$lib")" \
        -current_version "$version" -compatibility_version "$version" -o "$lib" packaging/no_x26x.c
done
# PyAV の版が上がって必要な名前が変わると、ここで読み込めずに止まる。書き出しに使う音声の形式も確かめる
"$PYTHON" -I -B -c "
import av
for codec in ('libmp3lame', 'aac', 'flac', 'pcm_s16le'): av.Codec(codec, 'w')"

echo "== ライセンスの一覧を作る"
"$PYTHON" -I -B packaging/notices.py "$RESOURCES/THIRD_PARTY_NOTICES.txt"
cp LICENSE "$RESOURCES/LICENSE.txt"

echo "== アプリのファイルを入れる"
cp app.py separator.py fission.py share.py beats.py chords.py lyrics.py tab.py drums.py paper.py updates.py language.py macmenu.py "$RESOURCES/app/"
cp -R web models icon "$RESOURCES/app/"
mkdir -p "$RESOURCES/python/bin/"{ja,en}.lproj  # macOS が出す言葉（「取り消す」など）を、日本語か英語にする
cp icon/icon.icns "$RESOURCES/AppIcon.icns"
"$PYTHON" -m compileall -q "$RESOURCES/app"

echo "== 起動用のプログラム"
clang -O2 -Wall -mmacosx-version-min=14.0 -o "$APP/Contents/MacOS/Stem Player" packaging/launcher.c
sed "s/@VERSION@/$VERSION/g" packaging/Info.plist > "$APP/Contents/Info.plist"

packaging/sign_app.sh "$APP"

du -sh "$APP"
echo "作成しました: $APP"
