export STEM_PLAYER_SETTINGS=$RUNNER_TEMP/s.json; echo '{"language":"ja"}' > $STEM_PLAYER_SETTINGS
ls -la .venv/bin | grep -E "python|lproj"
for m in none match volatile volatile-late; do .venv/bin/python check.py $m; done
mkdir -p /tmp/inner; B=$(dirname "$(realpath .venv/bin/python)"); mkdir -p "$B"/{ja,en}.lproj; echo "== 本物の隣にも置く"
for m in none match volatile volatile-late; do .venv/bin/python check.py $m; done
