#!/bin/bash
# 配布用の Stem Player.app に署名する（packaging/build_app.sh から呼ぶ）。
#
# 使い方: packaging/sign_app.sh <アプリ>
# 環境変数 SIGN_IDENTITY: 「Developer ID Application: …」。なければ ad-hoc で署名する（公証は受けられない）。
set -euo pipefail
APP="$1"
IDENTITY="${SIGN_IDENTITY:--}"

if [ "$IDENTITY" = "-" ]; then
    echo "== 署名（ad-hoc）"
    codesign --force --deep --sign - "$APP"
else
    echo "== 署名（${IDENTITY}）"
    # 公証には、中のプログラムとライブラリの1つずつに、Hardened Runtime と時刻の印を付けた署名が要る。
    # 中のものから順に署名し、最後にアプリ全体に署名する（Resources の中は --deep では署名されない）
    LIST=$(mktemp)
    trap 'rm -f "$LIST"' EXIT
    find "$APP/Contents/Resources" -type f \( -perm -100 -o -name "*.dylib" -o -name "*.so" \) -print0 |
        while IFS= read -r -d '' f; do
            case "$(file -b "$f")" in Mach-O*) printf '%s\0' "$f" ;; esac
        done > "$LIST"
    echo "中のプログラムとライブラリ: $(tr -cd '\0' < "$LIST" | wc -c | tr -d ' ')個"
    xargs -0 -n 20 codesign --force --options runtime --timestamp --sign "$IDENTITY" < "$LIST"
    codesign --force --options runtime --timestamp --sign "$IDENTITY" "$APP"
fi
codesign --verify --deep --strict "$APP"
