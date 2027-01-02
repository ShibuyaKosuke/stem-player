"""Mac のメニューバーと、macOS が出す言葉（ファイルを選ぶ画面のボタン）が、選んだ言葉になるか。ウィンドウは出さない。

macOS が出す言葉は、アプリの中の Python で確かめる（packaging/check_mac_app.sh が STEM_PLAYER_APP_DIR を付けて動かす）。
ほかの Python では、隣に ja.lproj と en.lproj を置けないことがあるので、メニューバーだけを見る。
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PACKAGED = os.environ.get("STEM_PLAYER_APP_DIR")
ROOT = PACKAGED or str(Path(__file__).resolve().parent.parent)
CODE = """
import json, sys
sys.path.insert(0, sys.argv[1])
import language
language.match_macos()
import macmenu, AppKit
app = AppKit.NSApplication.sharedApplication()
macmenu.prepare()
def titles():
    bar = macmenu.build(macmenu.MenuTarget.alloc().initWithRun_version_(print, "1"))
    return [[item.title() for item in bar.itemArray()], [item.title() for item in bar.itemArray()[4].submenu().itemArray()][:2]]
first = titles()
panel = str(AppKit.NSOpenPanel.openPanel().prompt())
language.choose("ja" if language.current() == "en" else "en")
print(json.dumps([first, titles(), panel]))
"""
ENGLISH = [["Stem Player", "File", "Edit", "Song", "Playback", "View", "Window", "Help"], ["Play", "Back to Start"]]
JAPANESE = [["Stem Player", "ファイル", "編集", "曲", "再生", "表示", "ウインドウ", "ヘルプ"], ["再生", "先頭に戻る"]]


@unittest.skipUnless(sys.platform == "darwin", "AppKit は Mac だけ")
class MacLanguageTest(unittest.TestCase):
    def test_menu_and_system_words(self):
        for lang, first, second, panel in (("en", ENGLISH, JAPANESE, "Open"), ("ja", JAPANESE, ENGLISH, "開く")):
            with self.subTest(lang), tempfile.TemporaryDirectory() as tmp:
                settings = Path(tmp) / "settings.json"
                settings.write_text(json.dumps({"language": lang}), encoding="utf-8")
                result = subprocess.run([sys.executable, "-B", "-c", CODE, ROOT], capture_output=True, text=True, timeout=120,
                                        env={**os.environ, "STEM_PLAYER_SETTINGS": str(settings)})
                self.assertEqual(result.returncode, 0, result.stderr)
                *menus, shown = json.loads(result.stdout.splitlines()[-1])
                self.assertEqual(menus, [first, second])
                if PACKAGED:
                    self.assertEqual(shown, panel, "ファイルを選ぶ画面のボタン")


if __name__ == "__main__":
    unittest.main()
