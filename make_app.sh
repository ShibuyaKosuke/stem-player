#!/bin/bash
# Finderからダブルクリックで起動できる「Stem Player.app」を作る
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$PWD"
uv sync
mkdir -p .venv/bin/{ja,en}.lproj  # macOS が出す言葉（「取り消す」など）を、日本語か英語にする
APP="$ROOT/Stem Player.app/Contents"
mkdir -p "$APP/MacOS" "$APP/Resources"
cp icon/icon.icns "$APP/Resources/icon.icns"
cat > "$APP/Info.plist" <<P
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>Stem Player</string>
<key>CFBundleIdentifier</key><string>local.stem-player</string>
<key>CFBundleExecutable</key><string>stem-player</string>
<key>CFBundleIconFile</key><string>icon</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>0.1.0</string>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
P
printf '#!/bin/bash\ncd %q\nexec .venv/bin/python app.py\n' "$ROOT" > "$APP/MacOS/stem-player"
chmod +x "$APP/MacOS/stem-player"
touch "$ROOT/Stem Player.app"  # Finderに古いアイコンを使わせない
echo "作成しました: $ROOT/Stem Player.app"
