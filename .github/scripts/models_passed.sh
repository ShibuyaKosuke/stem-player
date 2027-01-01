#!/bin/bash
# 今の中身が「モデルの通し実行」に合格しているかを確かめる。動いている途中なら、終わるまで待つ。「リリース」で使う。
set -euo pipefail
cd "$(dirname "$0")/../.."
KEY=$(.github/scripts/models_key.sh)
echo "中身: $KEY"
while true; do
  # 合格の記録は、実行が終わる前に残る。先に「動いているか」を見ておけば、その間に終わっても見落とさない
  # 調べられなかったときは、動いているものとして、もう一度見る（ジョブの時間の上限で止まる）
  running=$(gh api "repos/$GITHUB_REPOSITORY/actions/workflows/models.yml/runs?per_page=20" \
    --jq '[.workflow_runs[] | select(.status != "completed")] | length') || running=不明
  found=$(.github/scripts/find_artifact.sh "models-passed-$KEY")
  if [ -n "$found" ]; then
    echo "この版と同じ中身で、モデルの通し実行に合格しています" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
    exit 0
  fi
  if [ "$running" = 0 ]; then break; fi
  echo "「モデルの通し実行」が終わるのを待っています"
  sleep 20
done
echo "::error::この版の中身で「モデルの通し実行」に合格した記録がないので、公開しません。main での結果を見て、直してから（または、やり直してから）、この実行の失敗したジョブをやり直してください"
exit 1
