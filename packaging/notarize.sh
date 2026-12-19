#!/bin/bash
# Apple の公証を受け、その証明（チケット）をファイルに付ける。.app か .dmg を渡す。
#
# 使い方: packaging/notarize.sh <Stem Player.app または .dmg>
# 必要な環境変数（App Store Connect の API キー）:
#   NOTARY_KEY（.p8 ファイルの場所）、NOTARY_KEY_ID、NOTARY_ISSUER
set -euo pipefail
TARGET="$1"
KEY=(--key "$NOTARY_KEY" --key-id "$NOTARY_KEY_ID" --issuer "$NOTARY_ISSUER")
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

UPLOAD="$TARGET"
if [ -d "$TARGET" ]; then  # アプリはフォルダなので、zip にして送る
    UPLOAD="$WORK/app.zip"
    ditto -c -k --keepParent "$TARGET" "$UPLOAD"
fi
echo "== 公証を受ける: $(basename "$TARGET")"
xcrun notarytool submit "$UPLOAD" "${KEY[@]}" --wait --timeout 45m --output-format json > "$WORK/result.json" || true
cat "$WORK/result.json"; echo
ID=$(plutil -extract id raw -o - "$WORK/result.json")
STATUS=$(plutil -extract status raw -o - "$WORK/result.json" 2>/dev/null || echo "不明")
if [ "$STATUS" != "Accepted" ]; then
    xcrun notarytool log "$ID" "${KEY[@]}" || true
    echo "公証を受けられませんでした（${STATUS}）" >&2
    exit 1
fi
xcrun stapler staple "$TARGET"
xcrun stapler validate "$TARGET"
