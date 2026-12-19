#!/bin/bash
# 配布用の Stem Player.app（packaging/build_app.sh で作ったもの）を .dmg にまとめる。
# 開くと、アプリと「アプリケーション」フォルダへのリンクが並び、ドラッグして入れられる。
#
# 使い方: packaging/make_dmg.sh [アプリのあるフォルダ（既定: dist）]
set -euo pipefail
cd "$(dirname "$0")/.."
OUT="${1:-dist}"
APP="$OUT/Stem Player.app"
[ -d "$APP" ] || { echo "$APP がありません。先に packaging/build_app.sh を実行してください" >&2; exit 1; }
codesign --verify --deep --strict "$APP"
VERSION=$(/usr/libexec/PlistBuddy -c "Print CFBundleShortVersionString" "$APP/Contents/Info.plist")
DMG="$OUT/Stem-Player-$VERSION-mac-arm64.dmg"

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
chmod 755 "$WORK"  # mktemp のフォルダは本人しか開けない。dmg の一番上のフォルダになるので直す
ditto "$APP" "$WORK/Stem Player.app"
ln -s /Applications "$WORK/Applications"
rm -f "$DMG"
# APFS にすると、同じ中身で倍の大きさになった
hdiutil create -volname "Stem Player" -srcfolder "$WORK" -fs HFS+ -format ULMO -ov "$DMG"
hdiutil verify -quiet "$DMG"
du -sh "$DMG"
echo "作成しました: $DMG"
