"""曲の整理（名前の変更・セットリスト）のテスト。実行: python3 -m unittest discover tests"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import separator  # noqa: E402


def make_song(library, song_id, title, **meta):
    folder = library / song_id
    folder.mkdir(parents=True)
    song = {"id": song_id, "title": title, "model": "htdemucs", "source": "source.mp3", "created": 1,
            "stems": ["vocals"], "status": "done", "progress": 100, "error": None,
            "beats": "error", "first_beat": None, "bar_scale": 1, **meta}
    (folder / "meta.json").write_text(json.dumps(song, ensure_ascii=False))


class LibraryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.library = Path(self.tmp.name)
        self.original = separator.LIBRARY
        separator.LIBRARY = self.library
        for k, title in enumerate(("マリーゴールド", "Lemon", "夜に駆ける")):
            make_song(self.library, f"song{k}", title)
        self.lib = separator.Library()

    def tearDown(self):
        separator.LIBRARY = self.original
        self.tmp.cleanup()

    def song(self, song_id):
        return next(s for s in self.lib.list() if s["id"] == song_id)

    def test_sections(self):
        self.assertEqual(self.lib.sections("song0"), [], "保存していなければ空")
        self.assertIsNone(self.lib.sections("nothing"))
        sections = [{"name": " サビ ", "start": 40.5, "end": 58.25}, {"name": "イントロ", "start": 0, "end": 8.0004}]
        self.assertTrue(self.lib.save_sections("song0", sections))
        self.assertEqual(self.lib.sections("song0"), [{"name": "イントロ", "start": 0, "end": 8.0},
                                                      {"name": "サビ", "start": 40.5, "end": 58.25}], "始まりの順に並べる")
        self.assertTrue((self.library / "song0" / "sections.json").exists(), "曲のフォルダに置く（同期フォルダで共有する）")
        self.assertEqual(self.lib.sections("song1"), [], "曲ごとに別")
        self.assertTrue(self.lib.save_sections("song0", []))
        self.assertEqual(self.lib.sections("song0"), [])
        self.assertFalse(self.lib.save_sections("nothing", []))

    def test_sections_invalid(self):
        good = {"name": "サビ", "start": 1, "end": 2}
        for bad in [{**good, "name": " "}, {**good, "name": "あ" * 41}, {**good, "end": 1}, {**good, "start": -1},
                    {**good, "start": "x"}, {"name": "サビ", "start": 1}, None, "サビ"]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.lib.save_sections("song0", [bad])
        with self.assertRaises(ValueError):
            self.lib.save_sections("song0", [good] * (separator.MAX_SECTIONS + 1))
        with self.assertRaises(ValueError):
            self.lib.save_sections("song0", {"sections": []})
        self.assertFalse((self.library / "song0" / "sections.json").exists())

    def test_unreadable_sections_are_not_overwritten(self):
        path = self.library / "song0" / "sections.json"
        self.assertEqual(self.lib.sections("song0"), [], "まだ保存していない")
        self.lib.save_sections("song0", [{"name": "サビ", "start": 8, "end": 12}])
        good = path.read_text(encoding="utf-8")
        for broken in (good[:20], "", "null"):  # 同期の途中
            path.write_text(broken, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "sections.json"):  # 「0件」とはみなさない
                self.lib.sections("song0")
            for change in ([], [{"name": "新しい", "start": 0, "end": 4}]):
                with self.assertRaisesRegex(ValueError, "sections.json"):
                    self.lib.save_sections("song0", change)
            self.assertEqual(path.read_text(encoding="utf-8"), broken, "上書きしない")
        path.write_text(good, encoding="utf-8")  # 同期が終わった
        self.assertEqual([s["name"] for s in self.lib.sections("song0")], ["サビ"])
        self.assertTrue(self.lib.save_sections("song0", []), "また保存できる")

    def test_rename(self):
        self.assertEqual(self.song("song0")["artist"], "", "以前の版の曲はアーティストなし")
        self.assertTrue(self.lib.rename("song0", "  マリーゴールド（ライブ） ", " あいみょん "))
        self.assertEqual((self.song("song0")["title"], self.song("song0")["artist"]), ("マリーゴールド（ライブ）", "あいみょん"))
        saved = json.loads((self.library / "song0" / "meta.json").read_text())
        self.assertEqual((saved["title"], saved["artist"]), ("マリーゴールド（ライブ）", "あいみょん"))
        self.assertFalse(self.lib.rename("nothing", "x"))
        for title, artist in (("", ""), ("   ", ""), ("あ" * 201, ""), ("曲", "あ" * 201)):
            with self.assertRaises(ValueError):
                self.lib.rename("song0", title, artist)

    def test_setlists(self):
        setlist = self.lib.create_setlist(" 12月のライブ ")
        self.assertEqual((setlist["name"], setlist["songs"]), ("12月のライブ", []))
        self.assertTrue(self.lib.update_setlist(setlist["id"], songs=["song2", "song0"]))
        self.assertTrue(self.lib.update_setlist(setlist["id"], name="年末ライブ"))
        self.assertEqual(self.lib.list_setlists(), [{"id": setlist["id"], "name": "年末ライブ", "songs": ["song2", "song0"]}],
                         "曲は渡した順に並ぶ")
        # 1曲を複数のセットリストに入れられる
        other = self.lib.create_setlist("練習中")
        self.lib.update_setlist(other["id"], songs=["song0"])
        self.assertEqual([s["songs"] for s in self.lib.list_setlists()], [["song2", "song0"], ["song0"]])
        # 起動し直しても残る
        again = separator.Library()
        self.assertEqual(again.list_setlists(), self.lib.list_setlists())
        self.assertTrue(self.lib.delete_setlist(other["id"]))
        self.assertFalse(self.lib.delete_setlist(other["id"]))
        self.assertEqual(len(self.lib.list_setlists()), 1)
        self.assertEqual(len(self.lib.list()), 3, "セットリストを消しても曲は消えない")

    def test_bad_setlist_values(self):
        setlist = self.lib.create_setlist("ライブ")
        for name in ("", "  ", "あ" * 101, None):
            with self.assertRaises(ValueError):
                self.lib.create_setlist(name)
        for songs in (["nothing"], ["song0", "song0"], "song0"):
            with self.assertRaises(ValueError):
                self.lib.update_setlist(setlist["id"], songs=songs)
        self.assertFalse(self.lib.update_setlist("nothing", name="x"))
        with self.assertRaises(ValueError):  # 曲の指定がおかしければ、名前も変えない
            self.lib.update_setlist(setlist["id"], name="新しい名前", songs=["nothing"])
        self.assertEqual(self.lib.list_setlists()[0], {"id": setlist["id"], "name": "ライブ", "songs": []})

    def test_deleting_a_song_removes_it_from_setlists(self):
        setlist = self.lib.create_setlist("ライブ")
        self.lib.update_setlist(setlist["id"], songs=["song0", "song1"])
        self.lib.delete("song0")
        self.assertEqual(self.lib.list_setlists()[0]["songs"], ["song1"])
        self.assertEqual(json.loads((self.library / "setlists.json").read_text())[0]["songs"], ["song1"])

    def test_missing_songs_are_ignored_on_load(self):
        (self.library / "setlists.json").write_text(json.dumps(
            [{"id": "a", "name": "古い", "songs": ["song1", "gone"]}], ensure_ascii=False))
        self.assertEqual(separator.Library().list_setlists(), [{"id": "a", "name": "古い", "songs": ["song1"]}])

    def test_unreadable_setlists_are_not_overwritten(self):
        setlist = self.lib.create_setlist("ライブ")
        self.lib.update_setlist(setlist["id"], songs=["song0"])
        path = self.library / "setlists.json"
        good = path.read_text(encoding="utf-8")
        before = path.stat()
        path.write_text(good[:20], encoding="utf-8")  # 同期の途中
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))  # 更新時刻が同じでも、変わったことに気づく
        self.assertEqual(self.lib.list_setlists()[0]["songs"], ["song0"], "前の内容を出し続ける")
        again = separator.Library()  # 読めないまま起動した
        for lib in (self.lib, again):
            for change in (lambda: lib.create_setlist("新しい"), lambda: lib.update_setlist(setlist["id"], name="x"),
                           lambda: lib.delete_setlist(setlist["id"])):
                with self.assertRaises(ValueError):
                    change()
        self.assertTrue(self.lib.delete("song1"), "曲は消せる")
        self.assertEqual(path.read_text(encoding="utf-8"), good[:20], "上書きしない")
        path.write_text(good, encoding="utf-8")  # 同期が終わった
        self.assertEqual(again.list_setlists()[0]["songs"], ["song0"])
        again.create_setlist("新しい")
        self.assertEqual([s["name"] for s in again.list_setlists()], ["ライブ", "新しい"])


if __name__ == "__main__":
    unittest.main()
