"""曲の追加から分割までの流れ（create → 順番待ち → 分割 → 拍の解析の予約）、やり直し、小節の補正のテスト。

Demucs などの子プロセスは、本物の代わりに偽物（FakeProcess）を起動する。
偽の Demucs は、進み具合（tqdm の形）を出力し、指定のフォルダにステムの FLAC を書く。
"""
import io
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import separator  # noqa: E402

try:
    import av  # noqa: F401  曲の読み込み（decode）に使う
except ImportError:
    av = None


def wav_bytes(seconds=1.0):
    buffer = io.BytesIO()
    t = np.arange(int(44100 * seconds)) / 44100
    soundfile.write(buffer, np.stack([np.sin(2 * np.pi * 440 * t)] * 2, 1) * 0.3, 44100, format="WAV")
    return buffer.getvalue()


class FakeProcess:
    """子プロセスの代わり。stdout（バイト列）と終了コードを返す。"""
    def __init__(self, output=b"", code=0):
        self.stdout = io.BytesIO(output)
        self.code = code
        self.terminated = False

    def wait(self):
        return self.code

    def terminate(self):
        self.terminated = True


class FakeStarter:
    """separator.start の代わり。Demucs なら fail に従って成功・失敗し、ほかのスクリプト（拍の解析など）は失敗させる。"""
    def __init__(self):
        self.fail = None  # None なら成功。文字列なら、そのログを出して失敗
        self.commands = []
        self.envs = []

    def __call__(self, command, env=None, **options):
        self.commands.append(command)
        self.envs.append(env)
        if Path(command[0]).name == "fission.py":  # 「最高音質」
            assert Path(command[1]).exists(), "WAV にしてから渡す"
            if self.fail:
                return FakeProcess(f"download 99\nprogress 40\n{self.fail}\nprogress 41\n".encode(), 1)
            for stem in ("vocals", "drums", "bass", "other"):
                soundfile.write(Path(command[2]) / f"{stem}.flac", np.zeros((4410, 2)), 44100)
            return FakeProcess(b"download 0\ndownload 99\nprogress 50\nprogress 99\n")
        if command[:2] != ["-m", "demucs"]:
            process = FakeProcess(code=1)
            if options.get("text"):  # 進み具合を行で読むジョブ（歌詞・タブ譜）
                process.stdout = io.StringIO("失敗しました\n")
            return process
        if self.fail:
            return FakeProcess(f"{self.fail}\n".encode(), 1)
        model, work = command[command.index("-n") + 1], Path(command[command.index("-o") + 1])
        source = Path(command[-1])
        assert source.exists() and source.suffix == ".wav", "Demucs には WAV にしてから渡す"
        (work / model).mkdir(parents=True)
        for stem in ("vocals", "drums", "bass", "other"):
            soundfile.write(work / model / f"{stem}.flac", np.zeros((4410, 2)), 44100)
        output = b"Downloading model 50%|##  |\rSeparating track input.wav\n 25%|#   |\r 60%|### |\r100%|####|\n"
        return FakeProcess(output)


@unittest.skipUnless(av, "PyAV がないため")
class JobTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.original = separator.LIBRARY
        separator.LIBRARY = self.tmp
        self.starter = FakeStarter()
        patcher = mock.patch.object(separator, "start", self.starter)
        patcher.start()
        self.addCleanup(patcher.stop)
        device = mock.patch.object(separator, "device", lambda: None)  # torch がなくても動くように（CPU とみなす）
        device.start()
        self.addCleanup(device.stop)
        self.lib = separator.Library()

    def tearDown(self):
        separator.LIBRARY = self.original
        shutil.rmtree(self.tmp, ignore_errors=True)

    def add(self, name="新しい曲.wav", data=None, model="htdemucs"):
        data = wav_bytes() if data is None else data
        return self.lib.create(name, model, io.BytesIO(data), len(data))

    def wait(self, song_id, until=lambda s: s["status"] in ("done", "error")):
        for _ in range(400):
            song = next((s for s in self.lib.list() if s["id"] == song_id), None)
            if song and until(song):
                return song
            time.sleep(0.025)
        self.fail(f"終わりませんでした: {song}")

    def test_create_and_separate(self):
        song = self.add("バンドの曲.wav")
        self.assertEqual((song["title"], song["status"], song["stems"]), ("バンドの曲", "queued", []))
        self.assertTrue((self.tmp / song["id"] / "source.wav").exists(), "元の曲を曲のフォルダに置く")
        done = self.wait(song["id"])
        self.assertEqual((done["status"], done["progress"], done["error"]), ("done", 100, None))
        self.assertEqual(done["stems"], ["vocals", "drums", "bass", "other"], "決まった順に並べる")
        for stem in done["stems"]:
            self.assertTrue(self.lib.stem_path(song["id"], stem).exists())
        self.assertIsNone(self.lib.stem_path(song["id"], "guitar"), "ないステムは返さない")
        self.assertIsNone(self.lib.stem_path(song["id"], "../meta"))
        demucs = self.starter.commands[0]
        self.assertEqual(demucs[demucs.index("-d") + 1], "cpu", "GPU がなくてもデバイスを必ず指定する")
        self.assertIn("clamp", demucs)
        # 分割のあとは、拍の解析を予約する（偽物なので失敗し、コードの解析には進まない）
        after = self.wait(song["id"], lambda s: s["beats"] == "error")
        self.assertIsNone(after["chords"])
        meta = json.loads((self.tmp / song["id"] / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["status"], "done", "結果を meta.json に保存する")

    def test_progress(self):
        song = {"model": "htdemucs", "progress": 0}
        code, log = self.lib._follow(FakeProcess(b"Downloading 80%|##\rSeparating track a.wav\n 25%|#\r 60%|###\n"), song)
        self.assertEqual((code, song["progress"]), (0, 60), "モデルのダウンロードの%は数えず、分割の%だけを数える")
        self.assertIn("Separating track a.wav", log)
        # htdemucs_ft は4つのモデルで順に分割するので、4回ぶんで100%
        song = {"model": "htdemucs_ft", "progress": 0}
        self.lib._follow(FakeProcess(b"Separating track a.wav\n100%|####\r 10%|\r 50%|##\n"), song)
        self.assertEqual(song["progress"], 37)
        song = {"model": "htdemucs", "progress": 0}
        self.lib._follow(FakeProcess(b"Separating track\n100%|####\n"), song)
        self.assertEqual(song["progress"], 99, "終わるまでは99%まで")

    def test_best_quality(self):
        with mock.patch.object(separator, "best_unavailable", lambda: None):
            song = self.add(model=separator.BEST)
            done = self.wait(song["id"])
            self.assertEqual((done["status"], done["model"], done["stems"]),
                             ("done", "stem_fission_small", ["vocals", "drums", "bass", "other"]))
            self.assertNotIn("download_progress", done, "ダウンロードの進み具合は、曲の情報に残さない")
            self.assertEqual(self.starter.envs[0]["PYTORCH_MPS_HIGH_WATERMARK_RATIO"], "0.8", "GPU のメモリの上限を決める")
            self.starter.fail = "メモリが足りなくなりそうなので、止めました"
            failed = self.wait(self.add(model=separator.BEST)["id"])
            self.assertEqual(failed["error"], f"分割に失敗しました: {self.starter.fail}", "進み具合の行を理由にしない")
        # Demucs には、これまでと同じ渡し方をする
        self.starter.fail, self.starter.commands, self.starter.envs = None, [], []
        self.wait(self.add()["id"])
        self.assertEqual(self.starter.commands[0][:9], ["-m", "demucs", "-d", "cpu", "-n", "htdemucs", "--flac", "--clip-mode", "clamp"])
        self.assertEqual(self.starter.envs[0], {"PYTORCH_ENABLE_MPS_FALLBACK": "1"})

    def test_best_quality_progress(self):
        song, seen = {"model": separator.BEST, "progress": 0}, []

        class Steps(io.BytesIO):  # 1文字ずつ読まれるたびに、画面に出る値を覚える
            def read(self, size=-1):
                state = (song.get("download_progress"), song["progress"])
                if state not in seen:
                    seen.append(state)
                return super().read(size)
        process = FakeProcess()
        process.stdout = Steps(b"UserWarning: 10%|\ndownload 0\ndownload 60\nprogress 1\nprogress 99\n")
        self.lib._follow(process, song)
        self.assertEqual(seen, [(None, 0), (0, 0), (60, 0), (None, 1), (None, 99)], "ダウンロードと分割の進み具合を分けて出す")

    def test_best_quality_only_where_it_runs(self):
        def usable(platform="darwin", machine="arm64", memory=16, **env):
            sizes = {"SC_PHYS_PAGES": memory * 2**30 // 4096, "SC_PAGE_SIZE": 4096}
            with mock.patch.object(separator.sys, "platform", platform), mock.patch.object(separator.platform, "machine", lambda: machine), \
                    mock.patch.object(separator.os, "sysconf", sizes.get, create=True), mock.patch.dict(separator.os.environ, env):
                return separator.BEST in separator.usable_models()
        self.assertTrue(usable())
        self.assertFalse(usable(memory=8))
        self.assertFalse(usable(platform="win32", machine="AMD64", memory=64))
        self.assertFalse(usable(machine="x86_64"))
        self.assertFalse(usable(STEM_PLAYER_CPU="1"))
        with mock.patch.object(separator, "best_unavailable", lambda: "使えません"):
            with self.assertRaisesRegex(ValueError, "使えません"):
                self.add(model=separator.BEST)
        # 使える Mac で追加した曲を、同期フォルダで共有した別のパソコンでやり直したとき
        with mock.patch.object(separator, "best_unavailable", side_effect=[None, "使えません"]):
            self.assertEqual(self.wait(self.add(model=separator.BEST)["id"])["error"], "使えません")
        self.assertEqual(self.starter.commands, [])

    def test_failure_and_retry(self):
        self.starter.fail = "Could not load file input.wav"
        song = self.add()
        failed = self.wait(song["id"])
        self.assertEqual(failed["status"], "error")
        self.assertIn("音声として読み込めませんでした", failed["error"])
        self.assertFalse(self.lib.retry("nothing"))
        self.starter.fail = None
        self.assertTrue(self.lib.retry(song["id"]))
        self.assertEqual(self.wait(song["id"])["status"], "done", "やり直すと分割する")
        self.assertFalse(self.lib.retry(song["id"]), "終わった曲はやり直さない")

    def test_other_failure_message(self):
        self.starter.fail = "RuntimeError: out of memory"
        song = self.wait(self.add()["id"])
        self.assertEqual(song["error"], "分割に失敗しました: RuntimeError: out of memory", "最後のログを理由にする")

    def test_goes_on_after_a_save_error(self):
        # 曲の情報を保存できなくても、次の処理は進み、失敗した曲はやり直せる
        write, broken = self.lib._write, []

        def failing(path, data):
            if path.parent.name in broken and threading.current_thread() is not threading.main_thread():
                raise OSError(28, "容量が足りません")
            return write(path, data)
        with mock.patch.object(self.lib, "_write", failing), mock.patch.object(separator.uuid, "uuid4") as new_id:
            new_id.return_value.hex = "first0000000"
            broken.append("first0000000")
            first = self.add("一曲目.wav")
            new_id.return_value.hex = "second000000"
            second = self.add("二曲目.wav")
            self.assertEqual(self.wait(second["id"])["status"], "done")
            stuck = self.wait(first["id"])
            self.assertEqual((stuck["status"], stuck["beats"]), ("done", "error"), "分割の結果は使える")
            broken.clear()
            self.assertTrue(self.lib.analyze(first["id"]), "解析をやり直せる")
        self.wait(first["id"], lambda s: s["beats"] == "error")
        self.assertIsNone(self.lib.running_id)

    def test_locked_file_is_retried(self):
        song = self.add()
        self.wait(song["id"], lambda s: s["beats"] == "error")
        replace, calls = Path.replace, []

        def locked(path, target):  # 同期アプリが、はじめの2回だけ開いている
            calls.append(target)
            if len(calls) <= 2:
                raise PermissionError(13, "使用中")
            return replace(path, target)
        with mock.patch.object(Path, "replace", locked):
            self.assertTrue(self.lib.rename(song["id"], "新しい名前"))
        self.assertEqual(len(calls), 3)
        self.assertIn("新しい名前", (self.tmp / song["id"] / "meta.json").read_text(encoding="utf-8"))

    def test_work_folder_is_removed(self):
        work = self.tmp.parent / f"{self.tmp.name}-work"
        with mock.patch.object(separator.tempfile, "mkdtemp", side_effect=lambda **_: (work.mkdir(), str(work))[1]), \
                mock.patch.object(separator.shutil, "move", side_effect=OSError(28, "容量が足りません")):
            song = self.wait(self.add()["id"])
        self.assertEqual(song["status"], "error")
        self.assertFalse(work.exists(), "作業用のファイルを残さない")

    def test_not_audio(self):
        song = self.wait(self.add("文書.mp3", b"this is not audio" * 100)["id"])
        self.assertEqual(song["status"], "error")
        self.assertIn("音声として読み込めませんでした", song["error"])
        self.assertEqual(self.starter.commands, [], "読み込めなければ Demucs を動かさない")

    def test_create_rejects(self):
        with self.assertRaises(ValueError):
            self.add(model="nothing")
        with self.assertRaises(ValueError):
            self.add("購入した曲.m4p")
        with self.assertRaises(ValueError):  # 受信が途中で切れた
            self.lib.create("曲.wav", "htdemucs", io.BytesIO(b"RIFF"), 100)
        self.assertEqual([p for p in self.tmp.iterdir() if p.is_dir()], [], "断ったときはフォルダを残さない")

    def test_adjust(self):
        song = self.wait(self.add()["id"])
        self.assertTrue(self.lib.adjust(song["id"], 1.25, 2))
        song = next(s for s in self.lib.list() if s["id"] == song["id"])
        self.assertEqual((song["first_beat"], song["bar_scale"]), (1.25, 2))
        self.assertTrue(self.lib.adjust(song["id"], None, 1), "1小節目を自動に戻す")
        for first, scale in ((0, 3), (-1, 1), (1e7, 1)):
            with self.subTest(first=first, scale=scale), self.assertRaises(ValueError):
                self.lib.adjust(song["id"], first, scale)
        self.assertFalse(self.lib.adjust("nothing", None, 1))

    def sleeping(self, only=lambda command: True):
        """本物の子プロセスを起動し、止められるまで眠らせる。only に当てはまらないものは偽物のまま。"""
        started = []

        def start(command, env=None, **options):
            if not only(command):
                return self.starter(command, env, **options)
            started.append(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **options))
            return started[-1]
        patcher = mock.patch.object(separator, "start", start)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: [p.kill() for p in started if p.poll() is None])
        return started

    def until(self, condition):
        for _ in range(400):
            if condition():
                return
            time.sleep(0.025)
        self.fail("待っていた状態になりませんでした")

    def test_cancel_separation(self):
        started = self.sleeping(lambda command: "demucs" in command and not started)
        first, second, third = self.add("一曲目.wav"), self.add("二曲目.wav"), self.add("三曲目.wav")
        self.until(lambda: started)
        self.assertTrue(self.lib.cancel(second["id"], "separate"), "順番待ち")
        self.assertFalse(self.lib.cancel(second["id"], "separate"), "もう止めるものがない")
        self.assertTrue(self.lib.cancel(first["id"], "separate"), "実行中")
        self.assertEqual(self.wait(third["id"])["status"], "done", "次の処理へ進む")
        self.assertIsNotNone(started[0].poll(), "子プロセスを止める")
        for song in (first, second):
            stopped = self.wait(song["id"])
            self.assertEqual((stopped["status"], stopped["cancelled"], stopped["error"]), ("error", True, "分割を中止しました。"))
        self.assertTrue(self.lib.retry(second["id"]))
        again = self.wait(second["id"])
        self.assertEqual((again["status"], again["cancelled"]), ("done", False), "やり直せる")
        self.assertFalse(self.lib.cancel(second["id"], "separate"), "終わった曲は変えない")

    def with_lyrics(self):
        song = self.add()
        self.wait(song["id"], lambda s: s["beats"] == "error")
        folder = self.tmp / song["id"]
        (folder / "lyrics.json").write_text(json.dumps({"lines": [{"start": 0, "end": 1, "text": "前の歌詞"}]}), encoding="utf-8")
        with self.lib.lock:
            self.lib.songs[song["id"]]["lyrics"] = "done"
        self.lib.edit_lyrics(song["id"], [{"start": 0, "end": 1, "text": "手で直した歌詞"}])
        return song["id"]

    def test_redo_keeps_the_previous_result(self):
        song_id = self.with_lyrics()
        text = lambda: self.lib.lyrics(song_id)["lines"][0]["text"]
        # 失敗したとき（偽物は、歌詞の書き起こしを失敗させる）
        self.assertTrue(self.lib.transcribe(song_id))
        failed = self.wait(song_id, lambda s: s["lyrics"] == "done")
        self.assertEqual((failed["lyrics_error"], text()), ("失敗しました", "手で直した歌詞"))
        # 中止したとき
        started = self.sleeping()
        self.assertTrue(self.lib.transcribe(song_id))
        self.until(lambda: started)
        self.assertTrue(self.lib.cancel(song_id, "lyrics"))
        stopped = self.wait(song_id, lambda s: s["lyrics"] == "done")
        self.assertEqual((stopped["lyrics_error"], text()), (None, "手で直した歌詞"))

        # 終わったときは、新しい結果に置き換えて、手直しを捨てる
        def finish(command, env=None, **options):
            Path(command[2]).write_text(json.dumps({"lines": [{"start": 0, "end": 1, "text": "新しい歌詞"}]}), encoding="utf-8")
            process = FakeProcess()
            process.stdout = io.StringIO("progress 99\n")
            return process
        with mock.patch.object(separator, "start", finish):
            self.assertTrue(self.lib.transcribe(song_id))
            self.wait(song_id, lambda s: s["lyrics"] == "done")
        self.assertEqual((text(), self.lib.lyrics(song_id)["edited"]), ("新しい歌詞", False))

    def test_cancel_and_start_again(self):
        song_id = self.wait(self.add()["id"], lambda s: s["beats"] == "error")["id"]
        other = self.add("先に動く曲.wav")["id"]
        self.wait(other, lambda s: s["beats"] == "error")
        started = self.sleeping()
        self.lib.transcribe_tab(other, "bass")
        self.until(lambda: started)
        self.assertTrue(self.lib.transcribe(song_id))
        self.assertTrue(self.lib.cancel(song_id, "lyrics"))
        self.assertIsNone(self.lib.songs[song_id]["lyrics"], "前の結果がなければ、始める前に戻る")
        self.assertNotIn(song_id, self.lib.queued)
        self.assertTrue(self.lib.transcribe(song_id))
        self.assertTrue(self.lib.cancel(other, "bass_tab"))
        self.until(lambda: len(started) == 2)
        self.assertTrue(self.lib.cancel(song_id, "lyrics"))
        self.until(lambda: self.lib.running_id is None and self.lib.pending.empty())
        self.assertEqual(len(started), 2, "やり直した1回だけ動く")
        self.assertEqual((self.lib.songs[other]["bass_tab"], self.lib.songs[song_id]["lyrics"]), (None, None))

    def test_cancel_rejects(self):
        song_id = self.wait(self.add()["id"], lambda s: s["beats"] == "error")["id"]
        self.assertFalse(self.lib.cancel("nothing", "lyrics"))
        self.assertFalse(self.lib.cancel(song_id, "beats"))
        with self.lib.lock:
            self.lib.songs[song_id].update(lyrics="queued", worker="別のパソコン")
        self.assertFalse(self.lib.cancel(song_id, "lyrics"), "ほかのパソコンの処理は止めない")
        self.assertEqual(self.lib.songs[song_id]["lyrics"], "queued")

    def test_delete_while_queued(self):
        first, second = self.add(), self.add()
        self.assertTrue(self.lib.delete(second["id"]))
        self.wait(first["id"])
        time.sleep(0.1)
        self.assertNotIn(second["id"], [s["id"] for s in self.lib.list()], "消した曲は分割しない")
        self.assertFalse((self.tmp / second["id"]).exists())


if __name__ == "__main__":
    unittest.main()
