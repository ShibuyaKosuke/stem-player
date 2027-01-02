"""画面とメニューの言葉（language.py と web/en.json）のテスト。画面の側は i18n.test.mjs と test_ui.py。"""
import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import language  # noqa: E402
import winmenu  # noqa: E402

JAPANESE = re.compile("[\u3000-\u30ff\u4e00-\u9fff\uff00-\uffef]")
ENGLISH = json.loads((ROOT / "web" / "en.json").read_text(encoding="utf-8"))
NOT_SHOWN = {"マイドライブ"}  # Google Drive のフォルダの名前


def texts(path):
    """Python のソースにある日本語の文字列（説明を除く）。f"…{x}…" は「…{0}…」にする。"""
    tree, skip, found = ast.parse(path.read_text(encoding="utf-8")), set(), []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and isinstance(node.body[0], ast.Expr):
            skip.add(node.body[0].value)
        if isinstance(node, ast.JoinedStr):
            skip.update(v for v in node.values if isinstance(v, ast.Constant))
            values = iter(range(len(node.values)))
            found.append("".join(v.value if isinstance(v, ast.Constant) else f"{{{next(values)}}}" for v in node.values))
    found += [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and n not in skip]
    return [text for text in found if JAPANESE.search(text) and text not in NOT_SHOWN]


class CatalogTest(unittest.TestCase):
    def test_errors_have_english(self):
        # 分割や採譜の子プロセスが出す文も、エラーの説明として画面に届く
        used = set()
        for path in ROOT.glob("*.py"):
            if path.name in ("macmenu.py", "winmenu.py"):
                continue
            for text in texts(path):
                key = text + "{0}" if text.endswith(": ") else text  # 「分割に失敗しました: 」のあとに、理由をつなげるもの
                self.assertIn(key, ENGLISH["server"], f"{path.name}: 英語が en.json の server にありません")
                used.add(key)
        self.assertEqual(set(ENGLISH["server"]) - used, set(), "使っていない英語は消す")

    def test_menus_have_english(self):
        used = set()
        for name in ("macmenu.py", "winmenu.py"):
            for text in texts(ROOT / name):
                if "ファイル" in text and not text.startswith("ファイル(") or text.startswith(("https:", "{0}/wiki")) or "正しくありません" in text:
                    continue
                with self.subTest(text, file=name):
                    self.assertTrue(text in ENGLISH["menu"] or text in ENGLISH["menubar"])
                used.add(text)
        self.assertEqual(set(ENGLISH["menu"]) - used, set(), "使っていない英語は消す")

    def test_windows_access_keys(self):
        # Alt と一緒に押すキーが、同じメニューの中で重ならない
        for menus in [[("", [(title, "") for title, _ in winmenu.MENUS])], winmenu.MENUS]:
            for title, specs in menus:
                names = [ENGLISH["menu"][spec[0]] for spec in specs if spec and spec[0] in ENGLISH["menu"]]
                keys = [found[1].lower() for name in names if (found := re.search("&(.)", name))]
                self.assertEqual(len(keys), len(set(keys)), f"{title}: {names}")


class ChoiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings = Path(self.tmp.name) / "settings.json"
        env = mock.patch.dict(os.environ, {"STEM_PLAYER_SETTINGS": str(self.settings)})
        env.start()
        self.addCleanup(env.stop)

    def test_follows_the_computer_until_chosen(self):
        for lang in ("ja", "en"):
            with mock.patch.object(language, "system", lambda: lang):
                self.assertEqual((language.choice(), language.current()), ("auto", lang))
        self.settings.write_text(json.dumps({"device": "abc", "library": "/ほかの場所"}), encoding="utf-8")
        with mock.patch.object(language, "system", lambda: "ja"):
            language.choose("en")
            self.assertEqual(language.current(), "en")
            self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8")),
                             {"device": "abc", "library": "/ほかの場所", "language": "en"}, "ほかの設定は変えない")
            language.choose("auto")
            self.assertEqual(language.current(), "ja")
        with self.assertRaises(ValueError):
            language.choose("fr")
        self.settings.write_text('{"language": "fr"}', encoding="utf-8")  # 新しい版で足した言葉など
        self.assertEqual(language.choice(), "auto")

    def test_script(self):
        def read():
            return json.loads(re.match(r"const LANGUAGE = (.*);\n", language.script())[1])
        with mock.patch.object(language, "system", lambda: "ja"):
            self.assertEqual(read(), {"lang": "ja"})
            language.choose("en")
            self.assertEqual(read(), {"lang": "en", "screen": ENGLISH["screen"], "server": ENGLISH["server"]})

    def test_menu(self):
        with mock.patch.object(language, "system", lambda: "en"):
            self.assertEqual(language.menu("再生"), "Play")
            self.assertEqual(language.menu("再生", "menubar"), "Playback")
            self.assertEqual(language.menu("英語のない項目"), "英語のない項目")
        with mock.patch.object(language, "system", lambda: "ja"):
            self.assertEqual(language.menu("再生", "menubar"), "再生")

    @unittest.skipIf(sys.platform in ("darwin", "win32"), "環境変数で決まるのは、ほかの OS だけ")
    def test_system_from_environment(self):
        for env, lang in (({"LANG": "ja_JP.UTF-8"}, "ja"), ({"LANG": "en_US.UTF-8"}, "en"), ({}, "en"),
                          ({"LC_ALL": "C", "LANG": "ja_JP.UTF-8"}, "en")):
            with mock.patch.dict(os.environ, env, clear=True):
                language.system.cache_clear()
                self.assertEqual(language.system(), lang, env)
        language.system.cache_clear()


class MatchMacTest(unittest.TestCase):
    """macOS が出す言葉を画面にそろえるために、起動し直すか。"""
    def started(self, preferred, choice):
        language.system.cache_clear()
        self.addCleanup(language.system.cache_clear)
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(language, "_preferred", lambda: preferred), \
                mock.patch.object(language, "load_settings", lambda: {"language": choice}), \
                mock.patch.dict(os.environ), mock.patch.object(os, "execv") as execv:
            os.environ.pop(language.OS_LANGUAGE, None)
            language.match_macos()
            if not execv.called:
                return None
            language.match_macos()  # 起動し直したあと
            execv.assert_called_once()
            language.system.cache_clear()
            self.assertEqual(language.system(), "ja" if preferred.startswith("ja") else "en", "OS の言葉は、起動し直しても変わらない")
            program, args = execv.call_args[0]
            self.assertEqual([program, *sys.orig_argv[1:]], args[:-2])
            return args[-2:]

    def test_starts_again_only_when_different(self):
        self.assertIsNone(self.started("ja-JP", "auto"))
        self.assertIsNone(self.started("en-US", "auto"))
        self.assertIsNone(self.started("ja-JP", "ja"))
        self.assertEqual(self.started("ja-JP", "en"), ["-AppleLanguages", "(en)"])
        self.assertEqual(self.started("en-US", "ja"), ["-AppleLanguages", "(ja)"])
        self.assertEqual(self.started("fr-FR", "auto"), ["-AppleLanguages", "(en)"], "2番目が日本語だと、macOS の画面だけ日本語になる")


# ウィンドウは出さずに、Mac のメニューバーと、macOS が出す言葉（ファイルを選ぶ画面のボタン）を調べる
MAC = """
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
print(json.dumps([first, panel, titles()]))
"""


@unittest.skipUnless(sys.platform == "darwin", "AppKit は Mac だけ")
class MacTest(unittest.TestCase):
    def test_menu_and_system_words(self):
        english = [["Stem Player", "File", "Edit", "Song", "Playback", "View", "Window", "Help"], ["Play", "Back to Start"]]
        japanese = [["Stem Player", "ファイル", "編集", "曲", "再生", "表示", "ウインドウ", "ヘルプ"], ["再生", "先頭に戻る"]]
        for lang, first, panel, second in (("en", english, "Open", japanese), ("ja", japanese, "開く", english)):
            with self.subTest(lang), tempfile.TemporaryDirectory() as tmp:
                settings = Path(tmp) / "settings.json"
                settings.write_text(json.dumps({"language": lang}), encoding="utf-8")
                result = subprocess.run([sys.executable, "-c", MAC, str(ROOT)], capture_output=True, text=True, timeout=120,
                                        env={**os.environ, "STEM_PLAYER_SETTINGS": str(settings)})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout.splitlines()[-1]), [first, panel, second])


if __name__ == "__main__":
    unittest.main()
