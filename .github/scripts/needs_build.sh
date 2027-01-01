#!/bin/bash
# PR の変更が「版を上げるだけ」（pyproject.toml と uv.lock の version の行だけ）なら build=false、ほかは build=true を
# $GITHUB_OUTPUT に書く。版を上げる PR では、重い確認をしない（中身は確かめたものと同じで、アプリは「リリース」が作って確かめる）。
#   .github/scripts/needs_build.sh <base の SHA> <head の SHA>
set -euo pipefail
BASE=$1 HEAD=$2
build=true
if [ "${GITHUB_EVENT_NAME:-}" = pull_request ]; then
  files=$(git diff --name-only "$BASE...$HEAD")
  others=$(printf '%s\n' "$files" | grep -v -x -e pyproject.toml -e uv.lock || true)
  lines=$(git diff -U0 "$BASE...$HEAD" -- pyproject.toml uv.lock | grep '^[-+]' | grep -v '^[-+][-+][-+] ' \
    | grep -v '^[-+]version = "[0-9.]*"$' || true)
  if [ -n "$files" ] && [ -z "$others" ] && [ -z "$lines" ]; then
    build=false
    echo "版を上げるだけの変更なので、ここでは確かめません" >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
  fi
fi
echo "build=$build" | tee -a "${GITHUB_OUTPUT:-/dev/null}"
