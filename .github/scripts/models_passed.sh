#!/bin/bash
# 今の中身が「モデルの通し実行」に合格しているかを調べる（合格なら 0、合格の記録がなければ 1 で終わる）。
# 同じ中身を確かめている途中かもしれない実行（main のものと、マージした PR のもの）があれば、終わるまで待つ。BEFORE に実行の番号を入れると、それより前に始まったものだけを待つ。
# 「リリース」と、「モデルの通し実行」自身（同じ中身なら飛ばすため）で使う。
set -euo pipefail
cd "$(dirname "$0")/../.."
KEY=$(.github/scripts/models_key.sh)
echo "中身: $KEY"
# マージした PR の最後のコミットは、マージのコミットの親になる（checkout が履歴を省いていても読めるよう、git log は使わない）
PARENTS=$(git cat-file -p HEAD | sed -n 's/^parent //p' | tr '\n' ' ')
while true; do
  # 合格の記録は、実行が終わる前に残る。先に「動いているか」を見ておけば、その間に終わっても見落とさない
  # 調べられなかったときは、動いているものとして、もう一度見る（ジョブの時間の上限で止まる）
  running=$(gh api "repos/$GITHUB_REPOSITORY/actions/workflows/models.yml/runs?per_page=100" \
    --jq '[.workflow_runs[] | select(.status != "completed" and .run_number < '"${BEFORE:-999999999}"')
      | select(.event != "pull_request" or (.head_sha as $sha | "'"$PARENTS"'" | contains($sha)))] | length') || running=不明
  found=$(.github/scripts/find_artifact.sh "models-passed-$KEY")
  if [ -n "$found" ]; then
    echo "この版と同じ中身で、モデルの通し実行に合格しています" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
    exit 0
  fi
  if [ "$running" = 0 ]; then break; fi
  echo "「モデルの通し実行」が終わるのを待っています"
  sleep 20
done
echo "この中身で、モデルの通し実行に合格した記録はありません"
exit 1
