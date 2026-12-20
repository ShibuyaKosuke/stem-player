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
        self.assertEqual(result, {"library": str(target), "moved": 1})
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
        real_move, calls = separator.shutil.move, []

        def move(src, dst):  # 2曲目で容量が足りなくなったことにする
            calls.append(src)
            if len(calls) == 2:
                raise OSError("容量が足りません")
            return real_move(src, dst)
        with mock.patch.object(separator.shutil, "move", side_effect=move):
            with self.assertRaises(OSError):
                lib.change_library(str(target), move=True)
        self.assertEqual(separator.LIBRARY, self.library, "場所は変えない")
        self.assertEqual(sorted(p.name for p in self.library.iterdir() if p.is_dir()), ["song1", "song2", "song3"],
                         "移した曲も元に戻す")
        self.assertEqual(len(lib.list()), 3)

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
