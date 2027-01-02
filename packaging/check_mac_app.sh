#!/bin/bash
# 作った Mac 用のアプリ（.app）を確かめる。
#   packaging/check_mac_app.sh "dist/Stem Player.app"          読み込みと起動。「配布用のアプリ」と「リリース」で使う
#   packaging/check_mac_app.sh "dist/Stem Player.app" models   モデルの通し実行。GitHub Actions の「モデルの通し実行」で使う
# Homebrew・uv・ffmpeg のない環境（env -i）で、アプリの中の Python とコードだけを使う。
set -euo pipefail
APP=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
TMP=${RUNNER_TEMP:-$(mktemp -d)}
PY="$APP/Contents/Resources/python/bin/python3"
clean() { env -i HOME="$HOME" TMPDIR="$TMP" PATH=/usr/bin:/bin:/usr/sbin:/sbin \
  STEM_PLAYER_SETTINGS="$TMP/settings.json" STEM_PLAYER_APP_DIR="$APP/Contents/Resources/app" "$@"; }

if [ "${2:-}" = models ]; then
  echo "::group::歌詞のモデルが保存済みなら、Hugging Face に接続しないか"
  clean "$PY" -B tests/test_model_download.py -v
  echo "::endgroup::"

  echo "::group::モデルを通しで動かす（ffmpeg なし）"
  clean "$PY" tests/smoke_models.py
  echo "::endgroup::"
  exit 0
fi

echo "::group::アプリの外のものを使っていないか（Homebrew・uv なしで読み込めるか）"
clean "$PY" -c "
import sys, torch, demucs, av, webview, faster_whisper, onnxruntime, beat_this, soundfile, send2trash
print(sys.executable); print('torch', torch.__version__, 'MPS', torch.backends.mps.is_available())"
echo "::endgroup::"

echo "::group::ONNX Runtime が利用情報を送らない設定になっているか"
clean "$PY" -B tests/test_telemetry.py -v
echo "::endgroup::"

echo "::group::メニューと、macOS が出すファイルを選ぶ画面が、選んだ言葉になるか"
clean "$PY" -B tests/test_mac_language.py -v
echo "::endgroup::"

echo "::group::起動して、画面と API が返ってくるか"
STEM_PLAYER_LIBRARY="$TMP/library" STEM_PLAYER_SETTINGS="$TMP/settings.json" \
  "$APP/Contents/MacOS/Stem Player" --serve > "$TMP/serve.log" 2>&1 &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT
URL=
for _ in $(seq 1 60); do URL=$(head -1 "$TMP/serve.log" | grep -o 'http://[^ ]*' || true); [ -n "$URL" ] && break; sleep 1; done
echo "URL: $URL"
# パイプで grep -q に渡すと、見つけた時点で grep が先に終わり、書けなくなった curl の失敗で止まることがある
curl -sf "$URL" -o "$TMP/page.html"
grep -q "Stem Player" "$TMP/page.html"
curl -sf -H "X-Stem-Player: 1" "${URL}api/songs"
echo
kill $SERVER
echo "::endgroup::"
