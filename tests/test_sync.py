"""ライブラリの場所の設定と、同期フォルダで複数のパソコンが同じライブラリを使うときのテスト。
実行: python3 -m unittest discover tests"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import separator  # noqa: E402


def write_song(library, song_id, title="曲", **meta):
    folder = library / song_id
    (folder / "stems").mkdir(parents=True, exist_ok=True)
    for stem in meta.get("stems", ["vocals", "drums"]):
        (folder / "stems" / f"{stem}.flac").write_bytes(b"")
    song = {"id": song_id, "title": title, "model": "htdemucs", "source": "source.mp3", "created": time.time(),
            "stems": ["vocals", "drums"], "status": "done", "progress": 100, "error": None,
            "beats": "error", "first_beat": None, "bar_scale": 1, "chords": None, **meta}
    (folder / "meta.json").write_text(json.dumps(song, ensure_ascii=False), encoding="utf-8")
    return folder


def touch_later(path):
    """更新時刻を確実に進める（ファイルシステムによっては時刻の細かさが粗いため）。"""
    later = time.time() + 5
    os.utime(path, (later, later))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.library = self.root / "library"
        self.library.mkdir()
        self.saved = (separator.LIBRARY, separator.DEVICE)
        separator.LIBRARY = self.library
        self.env = mock.patch.dict(os.environ, {"STEM_PLAYER_SETTINGS": str(self.root / "settings.json")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        separator.LIBRARY, separator.DEVICE = self.saved
        self.tmp.cleanup()

    def library_for(self, device):
        """別のパソコンとして、同じライブラリを開く。"""
        separator.DEVICE = device
        return separator.Library()


    def other_disk(self):
        """移動先が別のディスクにあるように見せる（名前の変更だけでは移せない）。"""
        return mock.patch.object(separator.os, "rename", side_effect=OSError(18, "Cross-device link"))


class UnavailableTest(Base):
    def test_starts_without_the_disk_and_recovers(self):
        disk = self.root / "disk"  # 外した外付けディスク
        separator.LIBRARY = disk / "Stem Player"
        separator.save_settings(library=str(separator.LIBRARY))
        lib = self.library_for("pc-a")
        self.assertEqual((lib.list(), lib.list_setlists()), ([], []))
        self.assertIn(str(separator.LIBRARY), lib.settings()["unavailable"])
        self.assertFalse(disk.exists(), "ディスクの場所に、別のフォルダを作らない")
        with self.assertRaisesRegex(ValueError, "使えません"):
            lib.create("曲.mp3", "htdemucs", None, 0)
        with self.assertRaisesRegex(ValueError, "使えません"):
            lib.create_setlist("ライブ")
        write_song(separator.LIBRARY, "song1")  # つなぎ直した
        lib.rescan(force=True)
        self.assertEqual((len(lib.list()), lib.unavailable), (1, None))

    def test_disk_removed_while_running(self):
        separator.LIBRARY = self.root / "disk" / "Stem Player"
        separator.save_settings(library=str(separator.LIBRARY))
        write_song(separator.LIBRARY, "song1")
        lib = self.library_for("pc-a")
        lib.update_setlist(lib.create_setlist("ライブ")["id"], songs=["song1"])
        (self.root / "disk").rename(self.root / "removed")
        lib.rescan(force=True)
        self.assertEqual(lib.list(), [])
        self.assertIsNotNone(lib.unavailable)
        (self.root / "removed").rename(self.root / "disk")
        lib.rescan(force=True)
        self.assertEqual((len(lib.list()), lib.list_setlists()[0]["songs"]), (1, ["song1"]))

    def test_choose_another_place(self):
        separator.LIBRARY = self.root / "disk" / "Stem Player"
        separator.save_settings(library=str(separator.LIBRARY))
        lib = self.library_for("pc-a")
        lib.change_library(str(self.library), move=False)
        self.assertIsNone(lib.unavailable)
        self.assertTrue(lib.create_setlist("ライブ"))


class SettingsTest(Base):
    def test_location(self):
        with mock.patch.dict(os.environ, {"STEM_PLAYER_LIBRARY": ""}):
            self.assertEqual(separator.library_location(), separator.DEFAULT_LIBRARY)
            separator.save_settings(library=str(self.root / "Dropbox" / "Stem Player"))
            self.assertEqual(separator.library_location(), self.root / "Dropbox" / "Stem Player")
        with mock.patch.dict(os.environ, {"STEM_PLAYER_LIBRARY": str(self.root / "env")}):
            self.assertEqual(separator.library_location(), self.root / "env", "環境変数が優先")

    def test_device_id_is_kept(self):
        first = separator.this_device()
        self.assertEqual(separator.this_device(), first)
        self.assertEqual(json.loads((self.root / "settings.json").read_text(encoding="utf-8"))["device"], first)

    def test_cloud_folders(self):
        home = self.root / "home"
        (home / "Dropbox").mkdir(parents=True)
        (home / "Library" / "Mobile Documents" / "com~apple~CloudDocs").mkdir(parents=True)
        (home / "Library" / "CloudStorage" / "GoogleDrive-me@example.com" / "マイドライブ").mkdir(parents=True)
        with mock.patch.object(Path, "home", return_value=home), mock.patch.object(separator.sys, "platform", "darwin"):
            found = {c["name"]: c["path"] for c in separator.cloud_folders()}
        self.assertEqual(found["Dropbox"], str(home / "Dropbox" / "Stem Player"))
        self.assertEqual(found["iCloud Drive"], str(home / "Library" / "Mobile Documents" / "com~apple~CloudDocs" / "Stem Player"))
        self.assertEqual(found["Google Drive"],
                         str(home / "Library" / "CloudStorage" / "GoogleDrive-me@example.com" / "マイドライブ" / "Stem Player"))
        self.assertNotIn("OneDrive", found, "ないものは出さない")


class ChangeLibraryTest(Base):
    def test_move_songs_and_setlists(self):
        write_song(self.library, "song1", "マリーゴールド")
        lib = self.library_for("pc-a")
        setlist = lib.create_setlist("ライブ")
        lib.update_setlist(setlist["id"], songs=["song1"])
        target = self.root / "Dropbox" / "Stem Player"
        result = lib.change_library(str(target), move=True)
        self.assertEqual(result, {"library": str(target), "moved": 1, "kept": 0})
        self.assertEqual(separator.LIBRARY, target)
        self.assertTrue((target / "song1" / "meta.json").exists())
        self.assertFalse((self.library / "song1").exists())
        self.assertEqual([s["title"] for s in lib.list()], ["マリーゴールド"])
        self.assertEqual(lib.list_setlists()[0]["songs"], ["song1"])
        self.assertEqual(json.loads((self.root / "settings.json").read_text(encoding="utf-8"))["library"], str(target))

    def test_join_existing_library(self):
        # 先に別のパソコンが同期フォルダに置いた曲とセットリストに、今の曲をまとめる
        target = self.root / "Dropbox" / "Stem Player"
        write_song(target, "theirs", "相手の曲")
        (target / "setlists.json").write_text(json.dumps([{"id": "s1", "name": "共有", "songs": ["theirs"]}]),
                                              encoding="utf-8")
        write_song(self.library, "mine", "自分の曲")
        lib = self.library_for("pc-b")
        mine = lib.create_setlist("自分の")
        lib.change_library(str(target), move=True)
        self.assertEqual(sorted(s["title"] for s in lib.list()), ["相手の曲", "自分の曲"])
        self.assertEqual([s["name"] for s in lib.list_setlists()], ["共有", "自分の"])
        self.assertEqual(lib.list_setlists()[1]["id"], mine["id"])

    def test_switch_without_moving(self):
        write_song(self.library, "song1")
        lib = self.library_for("pc-a")
        target = self.root / "empty"
        lib.change_library(str(target), move=False)
        self.assertEqual(lib.list(), [])
        self.assertTrue((self.library / "song1").exists(), "移さなければ元の場所に残る")

    def test_failed_move_is_rolled_back(self):
        for song_id in ("song1", "song2", "song3"):
            write_song(self.library, song_id)
        lib = self.library_for("pc-a")
        target = self.root / "Dropbox" / "Stem Player"
        real_copy, calls = separator.shutil.copytree, []

        def copy(src, dst, *rest, **options):  # 2曲目のコピーの途中で、容量が足りなくなったことにする
            if rest or options:  # copytree が中のフォルダのために自分を呼んだとき
                return real_copy(src, dst, *rest, **options)
            calls.append(src)
            if len(calls) == 2:
                dst.mkdir()
                (dst / "meta.json").write_bytes((src / "meta.json").read_bytes())
                raise OSError("容量が足りません")
            return real_copy(src, dst)
        with self.other_disk(), mock.patch.object(separator.shutil, "copytree", side_effect=copy):
            with self.assertRaises(OSError):
                lib.change_library(str(target), move=True)
        self.assertEqual(separator.LIBRARY, self.library, "場所は変えない")
        self.assertEqual(sorted(p.name for p in self.library.iterdir() if p.is_dir()), ["song1", "song2", "song3"],
                         "移した曲も元に戻す")
        self.assertEqual(len(lib.list()), 3)
        self.assertEqual(list(target.iterdir()), [], "途中のコピーを残さない")
        with self.other_disk():  # やり直すと、全部移る
            self.assertEqual(lib.change_library(str(target), move=True)["moved"], 3)
        self.assertEqual([s["syncing"] for s in lib.list()], [False] * 3)
        self.assertFalse((self.library / "song2").exists())

    def test_songs_come_back_when_settings_cannot_be_saved(self):
        write_song(self.library, "song1")
        lib = self.library_for("pc-a")
        lib.create_setlist("ライブ")
        with mock.patch.object(separator, "save_settings", side_effect=OSError("保存できません")):
            with self.assertRaises(OSError):
                lib.change_library(str(self.root / "other"), move=True)
        self.assertEqual((separator.LIBRARY, len(lib.list()), len(lib.list_setlists())), (self.library, 1, 1))
        self.assertTrue((self.library / "song1" / "meta.json").exists())

    def test_same_song_in_both_places_is_kept(self):
        target = self.root / "other"
        write_song(self.library, "song1", "こちら")
        write_song(target, "song1", "あちら")
        result = self.library_for("pc-a").change_library(str(target), move=True)
        self.assertEqual((result["moved"], result["kept"]), (0, 1))
        self.assertTrue((self.library / "song1" / "meta.json").exists(), "元の曲は消さない")

    def test_unreadable_setlists_at_the_target(self):
        target = self.root / "other"
        target.mkdir()
        (target / "setlists.json").write_text("[{", encoding="utf-8")
        write_song(self.library, "song1")
        lib = self.library_for("pc-a")
        with self.assertRaises(ValueError):
            lib.change_library(str(target), move=True)
        self.assertEqual((target / "setlists.json").read_text(encoding="utf-8"), "[{", "上書きしない")
        self.assertTrue((self.library / "song1").exists(), "曲を移す前に断る")

    def test_refuses(self):
        lib = self.library_for("pc-a")
        for path in ("", "relative/folder", str(self.library / "inside")):
            with self.assertRaises(ValueError, msg=path):
                lib.change_library(path)
        lib.queued.add("busy")
        with self.assertRaises(ValueError):
            lib.change_library(str(self.root / "other"))


class TwoComputersTest(Base):
    def test_changes_from_another_computer(self):
        write_song(self.library, "song1", "元の名前")
        a, b = self.library_for("pc-a"), self.library_for("pc-b")
        # Aで名前を変えると、Bでも変わる
        a.rename("song1", "新しい名前")
        touch_later(self.library / "song1" / "meta.json")
        b.rescan(force=True)
        self.assertEqual(b.list()[0]["title"], "新しい名前")
        # Aで追加した曲がBに出て、Aで消した曲はBからも消える
        write_song(self.library, "song2", "Aで追加")
        b.rescan(force=True)
        self.assertEqual(sorted(s["title"] for s in b.list()), ["Aで追加", "新しい名前"])
        a.rescan(force=True)
        a.delete("song1")
        b.rescan(force=True)
        self.assertEqual([s["title"] for s in b.list()], ["Aで追加"])
        # セットリストも
        setlist = a.create_setlist("ライブ")
        a.update_setlist(setlist["id"], songs=["song2"])
        touch_later(self.library / "setlists.json")
        b.rescan(force=True)
        self.assertEqual(b.list_setlists(), [{"id": setlist["id"], "name": "ライブ", "songs": ["song2"]}])

    def test_setlist_keeps_songs_that_are_not_synced_yet(self):
        for song_id in ("a", "c"):
            write_song(self.library, song_id)
        (self.library / "setlists.json").write_text(json.dumps(
            [{"id": "live", "name": "ライブ", "songs": ["a", "late", "c"]}]), encoding="utf-8")
        lib = self.library_for("pc-b")
        self.assertEqual(lib.list_setlists()[0]["songs"], ["a", "c"], "届いていない曲は出さない")
        lib.update_setlist("live", name="年末", songs=["c", "a"])  # 届く前に、名前と並びを変える
        write_song(self.library, "late")
        lib.rescan(force=True)
        self.assertEqual(lib.list_setlists(), [{"id": "live", "name": "年末", "songs": ["c", "a", "late"]}])

    def test_setlist_change_starts_from_the_latest(self):
        a, b = self.library_for("pc-a"), self.library_for("pc-b")
        a.create_setlist("Aの")
        touch_later(self.library / "setlists.json")
        b.create_setlist("Bの")  # 読み直す間隔を待たずに変えても、Aの変更を消さない
        self.assertEqual([s["name"] for s in b.list_setlists()], ["Aの", "Bの"])

    def test_reordered_setlist_with_the_same_time_and_size(self):
        for song_id in ("a", "b"):
            write_song(self.library, song_id)
        lib = self.library_for("pc-a")
        setlist = lib.create_setlist("ライブ")
        lib.update_setlist(setlist["id"], songs=["a", "b"])
        path = self.library / "setlists.json"
        for read_first in (True, False):  # 読んだあとに変わったときと、保存した直後に変わったとき
            lib.update_setlist(setlist["id"], songs=["a", "b"])
            if read_first:
                lib.list_setlists()
            before = path.stat()
            data = json.loads(path.read_text(encoding="utf-8"))
            data[0]["songs"].reverse()  # ほかのパソコンで並べ替えた
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
            self.assertEqual(path.stat().st_size, before.st_size)
            lib.update_setlist(setlist["id"], name="年末")  # 名前だけを変えても、並びを元に戻さない
            self.assertEqual(lib.list_setlists()[0]["songs"], ["b", "a"])

    def test_does_not_take_over_another_computers_work(self):
        # Aが分割中の曲を、Bは中断扱いにせず、そのまま待つ
        write_song(self.library, "song1", status="processing", stems=[], worker="pc-a", worker_name="Aのパソコン")
        b = self.library_for("pc-b")
        song = b.list()[0]
        self.assertEqual((song["status"], song["elsewhere"], song["worker_name"]), ("processing", True, "Aのパソコン"))
        self.assertEqual(json.loads((self.library / "song1" / "meta.json").read_text(encoding="utf-8"))["status"],
                         "processing", "Bは書き換えない")
        # A自身が起動し直したときは、中断として扱う
        a = self.library_for("pc-a")
        self.assertEqual(a.list()[0]["status"], "error")

    def test_jobs_record_the_computer(self):
        write_song(self.library, "song1")
        a = self.library_for("pc-a")
        with mock.patch.object(a.pending, "put"):  # 実際には処理しない
            self.assertTrue(a.transcribe_tab("song1", "bass") is False)  # ベースのステムがない
            a.analyze("song1")
        meta = json.loads((self.library / "song1" / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual((meta["worker"], meta["beats"]), ("pc-a", "queued"))
        self.assertTrue(a.list()[0]["elsewhere"] is False)

    def test_waits_for_stems_to_sync(self):
        folder = write_song(self.library, "song1")
        (folder / "stems" / "drums.flac").unlink()  # まだ同期されていない
        b = self.library_for("pc-b")
        self.assertTrue(b.list()[0]["syncing"])
        (folder / "stems" / "drums.flac").write_bytes(b"")
        b.rescan(force=True)
        self.assertFalse(b.list()[0]["syncing"])


if __name__ == "__main__":
    unittest.main()
