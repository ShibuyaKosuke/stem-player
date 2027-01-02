ls -la .venv/bin | grep -E "python|lproj"; sw_vers
export STEM_PLAYER_SETTINGS=$RUNNER_TEMP/s.json; echo '{"language":"ja"}' > $STEM_PLAYER_SETTINGS
P=.venv/bin/python
echo "== 1 そのまま"; $P check.py
echo "== 2 引数"; $P check.py -AppleLanguages "(ja)"
echo "== 3 絶対パス"; "$PWD/$P" check.py -AppleLanguages "(ja)"
echo "== 4 match"; $P check.py match
echo "== 5 uv run match"; uv run --frozen python check.py match
echo "== 6 本物の隣"; R=$(realpath $P); mkdir -p "$(dirname "$R")"/{ja,en}.lproj; $P check.py -AppleLanguages "(ja)"
echo "== 7 -c"; $P -c "exec(open('check.py').read())" x -AppleLanguages "(ja)"
echo "== 8 defaults"; defaults write -g AppleLanguages -array ja; $P check.py; defaults write -g AppleLanguages -array en-US
echo "== 9 InfoPlist の中身"; mkdir -p .venv/bin/ja.lproj; echo '"CFBundleName" = "Stem Player";' | tee .venv/bin/ja.lproj/InfoPlist.strings > .venv/bin/ja.lproj/Localizable.strings; $P check.py -AppleLanguages "(ja)"
