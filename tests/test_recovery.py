"""保存の失敗、同期の途中のファイル、削除、処理中の割り込みがあっても、曲・手直し・設定を失わないかのテスト。
モデルも音声のライブラリも要らない。実行: python3 -m unittest discover tests"""
import json
import subprocess
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import separator  # noqa: E402
from test_sync import Base, write_song  # noqa: E402

LINE = {"start": 0.0, "end": 1.0, "text": "手で直した歌詞"}
SECTION = {"name": "サビ", "start": 1.0, "end": 2.0}
MIXER = {"rate": 0.8, "key": 2, "tracks": {"vocals": {"volume": 0.5, "pan": 0.0, "mute": True}}}
FULL = OSError(28, "容量が足りません")


def disk_full():
    """ファイルを途中まで書いたところで、容量が足りなくなる。"""
    write = Path.write_text

    def failing(path, data, *args, **options):
        write(path, data[:len(data) // 2], *args, **options)
        raise FULL
    return mock.patch.object(Path, "write_text", failing)


class SaveFailureTest(Base):
    def test_previous_files_survive_a_full_disk(self):
        folder = write_song(self.library, "song1", "元の名前", lyrics="done", tab="done", chords="done", beats="done")
        (folder / "lyrics.json").write_text('{"lines": []}', encoding="utf-8")
        (folder / "chords.json").write_text('{"chords": [null, null]}', encoding="utf-8")
        (folder / "tab.json").write_text(json.dumps({"tuning": [40, 45, 50, 55, 59, 64], "notes": []}), encoding="utf-8")
        lib = separator.Library()
        setlist = lib.create_setlist("ライブ")
        note = {"start": 0.0, "end": 1.0, "string": 1, "fret": 0}
        chord = {"root": 0, "suffix": "", "bass": None}
        changes = {
            "meta.json": (lambda: lib.rename("song1", "曲"), lambda: lib.rename("song1", "新しい名前")),
            "sections.json": (lambda: lib.save_sections("song1", [SECTION]), lambda: lib.save_sections("song1", [])),
            "mixer.json": (lambda: lib.save_mixer("song1", MIXER), lambda: lib.save_mixer("song1", {**MIXER, "key": 0})),
            "lyrics_edits.json": (lambda: lib.edit_lyrics("song1", [LINE]), lambda: lib.edit_lyrics("song1", [])),
            "tab_edits.json": (lambda: lib.edit_tab("song1", "guitar", [note]), lambda: lib.edit_tab("song1", "guitar", [])),
            "chord_edits.json": (lambda: lib.edit_chords("song1", 0, 0, chord), lambda: lib.edit_chords("song1", 0, 1, reset=True)),
            "../setlists.json": (lambda: lib.update_setlist(setlist["id"], songs=["song1"]),
                                 lambda: lib.update_setlist(setlist["id"], songs=[])),
        }
        for name, (save, change) in changes.items():
            with self.subTest(name=name):
                self.assertTrue(save())
                before = (folder / name).read_bytes()
                with disk_full(), self.assertRaises(OSError):
                    change()
                self.assertEqual((folder / name).read_bytes(), before, "前に保存した内容が、そのまま残る")
                self.assertTrue(change(), "空きができたら、保存できる")
                self.assertNotEqual((folder / name).read_bytes(), before)

    def test_setlists_on_screen_go_back_when_not_saved(self):
        write_song(self.library, "song1")
        lib = separator.Library()
        setlist = lib.create_setlist("ライブ")
        lib.update_setlist(setlist["id"], songs=["song1"])
        with disk_full(), self.assertRaises(OSError):
            lib.delete_setlist(setlist["id"])
        self.assertEqual(lib.list_setlists(), [{"id": setlist["id"], "name": "ライブ", "songs": ["song1"]}])

    def test_settings(self):
        separator.save_settings(library="/どこか", device="pc-a")
        with disk_full(), self.assertRaises(OSError):
            separator.save_settings(update_check=False)
        self.assertEqual(separator.load_settings(), {"library": "/どこか", "device": "pc-a"}, "ライブラリの場所を忘れない")

    def test_settings_saved_at_the_same_time(self):
        load = separator.load_settings

        def slow():  # 読んでから書くまでの間に、ほかの保存が割り込みやすくする
            data = load()
            time.sleep(0.002)
            return data
        with mock.patch.object(separator, "load_settings", slow):
            threads = [threading.Thread(target=separator.save_settings, kwargs={f"key{i}": i}) for i in range(20)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(separator.load_settings(), {f"key{i}": i for i in range(20)})

    def test_broken_settings_do_not_stop_the_app(self):
        for text in ("", '{"library": "/ど', "[]", "null"):
            with self.subTest(text=text):
                separator.settings_path().write_text(text, encoding="utf-8")
                with mock.patch.dict("os.environ"):
                    separator.os.environ.pop("STEM_PLAYER_LIBRARY", None)
                    self.assertEqual(separator.library_location(), separator.DEFAULT_LIBRARY)
                self.assertTrue(separator.this_device())


class HalfSyncedTest(Base):
    def test_song_with_unreadable_meta(self):
        """曲の情報（meta.json）の同期が途中でも、ほかの曲は使え、届いたら出る。"""
        write_song(self.library, "ready", "届いている曲")
        meta = write_song(self.library, "late", "同期中の曲") / "meta.json"
        good = meta.read_text(encoding="utf-8")
        for text in ("", good[:30], "[]", "\x00" * 50):
            with self.subTest(text=text):
                meta.write_text(text, encoding="utf-8")
                lib = separator.Library()
                self.assertEqual([s["id"] for s in lib.list()], ["ready"])
                self.assertEqual(meta.read_text(encoding="utf-8"), text, "書き換えない")
                meta.write_text(good, encoding="utf-8")
                lib.rescan(force=True)
                self.assertEqual(sorted(s["id"] for s in lib.list()), ["late", "ready"])
                # 開いている間に、読めない状態になったとき
                meta.write_text(text, encoding="utf-8")
                separator.os.utime(meta, (1, 1))
                lib.rescan(force=True)
                self.assertEqual({s["id"]: s["title"] for s in lib.list()}["late"], "同期中の曲", "一覧から消さない")

    def test_unreadable_edits_are_not_overwritten(self):
        """手直しのファイルを読めないとき、一部だけの直し（コード）で、残りの手直しを消さない。"""
        folder = write_song(self.library, "song1", beats="done", chords="done")
        (folder / "chords.json").write_text('{"chords": [null, null, null]}', encoding="utf-8")
        lib = separator.Library()
        chord = {"root": 7, "suffix": "m", "bass": None}
        lib.edit_chords("song1", 0, 1, chord)
        path = folder / "chord_edits.json"
        good = path.read_text(encoding="utf-8")
        path.write_text(good[:20], encoding="utf-8")
        with self.assertRaises(ValueError):
            lib.edit_chords("song1", 2, 2, chord)
        self.assertEqual(path.read_text(encoding="utf-8"), good[:20])
        path.write_text(good, encoding="utf-8")
        lib.edit_chords("song1", 2, 2, chord)
        self.assertEqual(lib.chords("song1")["chords"], [chord] * 3)

    def test_unreadable_mixer_opens_with_defaults(self):
        folder = write_song(self.library, "song1")
        lib = separator.Library()
        for text in ("", '{"rate": 0.', "[]", json.dumps({**MIXER, "rate": 9}), json.dumps({**MIXER, "tracks": {"x": MIXER["tracks"]["vocals"]}})):
            with self.subTest(text=text):
                (folder / "mixer.json").write_text(text, encoding="utf-8")
                self.assertIsNone(lib.mixer("song1"))


class OldSongTest(Base):
    def test_first_version(self):
        """最初の版が保存した項目だけの曲も、開いて、整理して、処理できる。"""
        folder = write_song(self.library, "song1", "昔の曲")
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        kept = ("id", "title", "model", "source", "created", "stems", "status", "progress", "error")
        (folder / "meta.json").write_text(json.dumps({k: meta[k] for k in kept}), encoding="utf-8")
        with mock.patch.object(separator.Library, "_worker"):  # 処理は始めない
            lib = separator.Library()
        song = lib.list()[0]
        self.assertEqual((song["title"], song["artist"], song["beats"], song["bar_scale"], song["syncing"]), ("昔の曲", "", "queued", 1, False))
        self.assertEqual((lib.lyrics("song1"), lib.tab("song1"), lib.tab("song1", "bass"), lib.chords("song1"), lib.mixer("song1")), (None,) * 5)
        self.assertEqual(lib.sections("song1"), [])
        self.assertTrue(lib.rename("song1", "今の名前"))
        self.assertTrue(lib.order_stems("song1", ["drums", "vocals"]))
        self.assertTrue(lib.adjust("song1", 1.5, 2))
        self.assertTrue(lib.transcribe("song1"))
        self.assertEqual({k: json.loads((folder / "meta.json").read_text(encoding="utf-8"))[k] for k in kept},
                         {**{k: meta[k] for k in kept}, "title": "今の名前"}, "ほかの項目は変えない")


class DeleteTest(Base):
    def delete(self, trash):
        folder = write_song(self.library, "song1")
        lib = separator.Library()
        with mock.patch.dict(sys.modules, {"send2trash": types.SimpleNamespace(send2trash=trash)}), \
                mock.patch.object(separator.shutil, "rmtree", wraps=separator.shutil.rmtree) as rmtree:
            self.assertTrue(lib.delete("song1"))
        self.assertEqual(lib.list(), [])
        lib.rescan(force=True)
        self.assertEqual(lib.list(), [], "読み直しても戻らない")
        return folder, rmtree

    def test_goes_to_the_trash(self):
        """削除した曲は、元に戻せるように、フォルダごとゴミ箱に入れる。"""
        trash = self.root / "trash"
        folder, rmtree = self.delete(lambda path: Path(path).rename(trash))
        self.assertFalse(folder.exists())
        self.assertTrue((trash / "stems" / "vocals.flac").exists())
        rmtree.assert_not_called()

    def test_without_a_trash(self):
        """ゴミ箱に入れられない場所（ネットワークのディスクなど）では、消す。"""
        folder, rmtree = self.delete(mock.Mock(side_effect=OSError("ゴミ箱がありません")))
        self.assertFalse(folder.exists())
        rmtree.assert_called_once()


class WorkerTest(Base):
    """処理中に曲がなくなっても、次の曲の処理へ進む。処理は、止めるまで眠る子プロセスか、すぐ終わる子プロセスに置き換える。"""
    def setUp(self):
        super().setUp()
        self.started = []
        self.sleep = True
        patcher = mock.patch.object(separator, "start", self.start)
        patcher.start()
        self.addCleanup(patcher.stop)
        for song_id in ("first", "second"):
            write_song(self.library, song_id)
        self.lib = separator.Library()

    def start(self, command, env=None, **options):
        script = ("import time; time.sleep(60)" if self.sleep else
                  "import sys; print('progress 50'); open(sys.argv[1], 'w').write('{\"lines\": []}')")
        process = subprocess.Popen([sys.executable, "-c", script, command[2]], **options)
        self.started.append(process)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        return process

    def until(self, condition):
        for _ in range(400):
            if condition():
                return
            time.sleep(0.025)
        self.fail("待っていた状態になりませんでした")

    def running_first(self):
        self.assertTrue(self.lib.transcribe("first"))
        self.until(lambda: self.started)
        self.sleep = False
        self.assertTrue(self.lib.transcribe("second"))

    def assert_second_is_done(self):
        self.until(lambda: self.lib.songs["second"]["lyrics"] == "done")
        self.assertEqual(self.lib.lyrics("second"), {"lines": [], "edited": False})
        self.until(lambda: self.lib.running_id is None)

    def test_delete_while_running(self):
        self.running_first()
        self.assertTrue(self.lib.delete("first"))
        self.assert_second_is_done()
        self.assertIsNotNone(self.started[0].poll(), "子プロセスを止める")
        self.lib.rescan(force=True)
        self.assertEqual([s["id"] for s in self.lib.list()], ["second"], "消した曲は戻らない")
        self.assertFalse((self.library / "first").exists())

    def test_removed_by_another_computer_while_running(self):
        self.running_first()
        separator.shutil.rmtree(self.library / "first")
        self.lib.rescan(force=True)
        self.started[0].kill()  # 処理が終わったが、結果を置く曲のフォルダがない
        self.assert_second_is_done()
        self.lib.rescan(force=True)
        self.assertEqual([s["id"] for s in self.lib.list()], ["second"])

    def test_quit_and_start_again(self):
        """処理中に終了すると子プロセスを止め、次に起動したときに、残りの処理を続ける。"""
        self.running_first()
        with mock.patch.object(self.lib, "_save"):  # 終了したアプリは、もう何もしない
            self.lib.pending.queue.clear()
            self.lib.shutdown()
            self.until(lambda: self.started[0].poll() is not None and self.lib.running_id is None)
            saved = json.loads((self.library / "first" / "meta.json").read_text(encoding="utf-8"))
            self.assertIn(saved["lyrics"], ("queued", "processing"))
        again = separator.Library()
        for song_id in ("first", "second"):
            self.until(lambda: again.songs[song_id]["lyrics"] == "done")


if __name__ == "__main__":
    unittest.main()
