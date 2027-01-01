#!/bin/bash
# この名前の Artifact の、ダウンロードするための URL を出す。なければ何も出さない。調べられなければ失敗する。
#   .github/scripts/find_artifact.sh <名前>
# このリポジトリのブランチで作ったものだけを探す（フォークからのプルリクエストは、好きな名前で作れてしまうため）。
set -euo pipefail
# gh は、失敗したときもエラーの中身を標準出力に書く。見つかったのと取り違えないよう、成功したときだけ出す
for wait in 5 10 20 0; do
  if url=$(gh api "repos/$GITHUB_REPOSITORY/actions/artifacts?name=$1&per_page=100" --jq '
      [.artifacts[] | select(.expired | not) | select(.workflow_run.head_repository_id == .workflow_run.repository_id)]
      | sort_by(.created_at) | last | .archive_download_url // empty'); then
    printf '%s' "$url"
    exit 0
  fi
  sleep "$wait"
done
echo "Artifact を調べられませんでした: $1" >&2
exit 1
