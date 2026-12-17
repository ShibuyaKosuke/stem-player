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
PYTHON_HOME=$(dirname "$(dirname "$(uv python find --no-project "$PYTHON_VERSION")")")
cp -R "$PYTHON_HOME" "$RESOURCES/python"
PYTHON="$RESOURCES/python/bin/python3"

echo "== 依存を入れる（uv.lock と同じ版）"
uv export --frozen --no-dev --no-hashes --no-emit-project -o "$OUT/requirements.txt" >/dev/null
# python-build-standalone は「外部で管理されている」印があるので、--break-system-packages で入れる
uv pip install --python "$PYTHON" --break-system-packages --no-deps --compile-bytecode -r "$OUT/requirements.txt"

echo "== アプリのファイルを入れる"
cp app.py separator.py beats.py chords.py lyrics.py tab.py "$RESOURCES/app/"
cp -R web models icon "$RESOURCES/app/"
cp icon/icon.icns "$RESOURCES/AppIcon.icns"
"$PYTHON" -m compileall -q "$RESOURCES/app"

echo "== 起動用のプログラム"
clang -O2 -Wall -mmacosx-version-min=14.0 -o "$APP/Contents/MacOS/Stem Player" packaging/launcher.c
sed "s/@VERSION@/$VERSION/g" packaging/Info.plist > "$APP/Contents/Info.plist"

echo "== 署名（ad-hoc。配布用の署名は #22 の後の段階で行う）"
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP"

du -sh "$APP"
echo "作成しました: $APP"
