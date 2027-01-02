"""Windows のメニューバー（winmenu.py）のテスト。WinForms で実際に作るところは Windows でだけ動かす。"""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import language  # noqa: E402
import winmenu  # noqa: E402


class KeysTest(unittest.TestCase):
    def test_keys(self):
        # 画面が受け取るのは、Ctrl 付きと F11 だけ（1文字のキーは、もとから画面が受け取る）
        self.assertEqual(winmenu.KEYS["Ctrl+O"], "add")
        self.assertEqual(winmenu.KEYS["F11"], "window:fullscreen")
        self.assertNotIn("Space", winmenu.KEYS)
        self.assertNotIn("Alt+F4", winmenu.KEYS)
        self.assertEqual(len(set(winmenu.KEYS.values())), len(winmenu.KEYS), "同じ操作に2つのキー")

    def test_update(self):
        winmenu.update({"items": {"play": {"can": True}}, "sections": [{"name": "サビ", "on": True}]})
        self.assertEqual(winmenu._sections[0]["name"], "サビ")
        with self.assertRaises(ValueError):
            winmenu.update({"items": [], "sections": []})
        with self.assertRaises(KeyError):
            winmenu.update({"items": {}})

    def test_run(self):
        window = mock.Mock()
        with mock.patch.object(winmenu, "_window", window), mock.patch("webbrowser.open") as browser:
            winmenu.run("https://example.com/wiki/困ったとき")
            browser.assert_called_once_with("https://example.com/wiki/%E5%9B%B0%E3%81%A3%E3%81%9F%E3%81%A8%E3%81%8D")
            winmenu.run("loop")
            for _ in range(100):
                if window.evaluate_js.called:
                    break
                time.sleep(0.01)
            window.evaluate_js.assert_called_once_with('runMenu("loop")')
        with self.assertRaises(ValueError):
            winmenu.window_action("fly")


@unittest.skipUnless(sys.platform == "win32", "WinForms は Windows だけ")
class WinFormsTest(unittest.TestCase):
    def test_english(self):
        with mock.patch.object(language, "current", lambda: "en"):
            strip = winmenu.build()
            self.assertEqual([item.Text for item in strip.Items], ["&File", "&Edit", "&Song", "&Playback", "&View", "&Help"])
            add = strip.Items[0].DropDownItems[0]
            self.assertEqual((add.Text, str(add.Tag), add.ShortcutKeyDisplayString), ("&Add Songs…", "add", "Ctrl+O"))
            winmenu.update({"items": {"section": {"can": True}}, "sections": [{"name": "保存"}]})
            sections = next(item for item in strip.Items[3].DropDownItems if item.Text == "Saved Sections")
            winmenu._fill_sections(winmenu._forms(), sections)
            saved = sections.DropDownItems[0]
            self.assertEqual((saved.Text, saved.AccessibleName), ("保存", "保存"), "利用者が付けた名前は、そのまま出す")

    @mock.patch.object(language, "current", lambda: "ja")
    def test_build(self):
        strip = winmenu.build()
        titles = [item.Text for item in strip.Items]
        self.assertEqual(titles, [title for title, _ in winmenu.MENUS])
        file_menu = strip.Items[0]
        add = file_menu.DropDownItems[0]
        self.assertEqual((str(add.Tag), add.ShortcutKeyDisplayString), ("add", "Ctrl+O"))

        winmenu.update({"items": {"add": {"can": False}, "add-folder": {"can": True, "on": True, "title": "変えた名前"}},
                        "sections": []})
        winmenu._refresh(file_menu)
        folder = file_menu.DropDownItems[1]
        self.assertFalse(add.Enabled)
        self.assertTrue(folder.Enabled and folder.Checked)
        self.assertEqual(folder.Text, "変えた名前")
        winmenu.update({"items": {"add-folder": {"can": True}}, "sections": []})
        winmenu._refresh(file_menu)
        self.assertEqual(folder.Text, "フォルダの曲を追加…", "画面が名前を変えなくなったら、元の名前に戻す")

        play = strip.Items[3]
        sections = next(item for item in play.DropDownItems if item.Text == "保存した区間")
        winmenu.update({"items": {"section": {"can": True}}, "sections": [{"name": "サビ", "on": True}, {"name": "間奏"}]})
        winmenu._fill_sections(winmenu._forms(), sections)
        self.assertEqual([item.Text for item in sections.DropDownItems], ["サビ", "間奏"])
        self.assertTrue(sections.DropDownItems[0].Checked)
        self.assertEqual(sections.DropDownItems[1].ShortcutKeyDisplayString, "2")
        winmenu.update({"items": {}, "sections": []})
        winmenu._fill_sections(winmenu._forms(), sections)
        self.assertEqual([item.Text for item in sections.DropDownItems], ["保存した区間はありません"])


if __name__ == "__main__":
    unittest.main()
