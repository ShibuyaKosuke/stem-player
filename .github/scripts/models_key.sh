#!/bin/bash
# モデルの通し実行の結果にかかわるもの（処理のコード・依存・モデル・アプリの作り方・確認そのもの）の中身を表す文字列を出す。
# 同じ文字列なら、もう一度動かしても同じ結果になる。画面（web/）や、このアプリ自身の版の番号が変わっても、変わらない。
# 「モデルの通し実行」が合格したときにこの文字列で記録し、「リリース」が同じ文字列の合格を探す。
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
{
  git ls-files -s -- ':(glob)*.py' models packaging tests/smoke_models.py tests/test_model_download.py \
    .github/workflows/models.yml .github/scripts/models_key.sh
  awk '/^version = / && !done {done = 1; next} {print}' pyproject.toml
  awk '/^name = "stem-player"$/ {own = 1} own && /^version = / {own = 0; next} {print}' uv.lock
} | shasum -a 256 | cut -c1-40
