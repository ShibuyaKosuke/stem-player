"""歌詞の書き起こしジョブのテスト。実行: python3 -m unittest discover tests

Whisperのモデルは tests/fake_whisper の偽物に置き換える（ダウンロード不要）。
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# lyrics.py は別プロセスで動くので、環境変数で偽物を読ませる
os.environ["PYTHONPATH"] = os.pathsep.join([str(Path(__file__).parent / "fake_whisper"), os.environ.get("PYTHONPATH", "")])

import separator  # noqa: E402

SONG_ID = "song00000001"


def make_song(library, **meta):
    """分割と拍の解析まで済んだ曲を用意する。"""
    folder = library / SONG_ID
    (folder / "stems").mkdir(parents=True)
    for stem in meta.get("stems", ["vocals", "drums"]):
        (folder / "stems" / f"{stem}.flac").write_bytes(b"")
    (folder / "beats.json").write_text('{"beats": [], "downbeats": []}')
    song = {"id": SONG_ID, "title": "テスト", "model": "htdemucs", "source": "source.mp3", "created": 1,
            "stems": ["vocals", "drums"], "status": "done", "progress": 100, "error": None,
            "beats": "done", "first_beat": None, "bar_scale": 1, "chords": "done", **meta}
    (folder / "meta.json").write_text(json.dumps(song, ensure_ascii=False))


class LyricsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.library = Path(self.tmp.name)
        self.original = separator.LIBRARY
        separator.LIBRARY = self.library
        os.environ.pop("FAKE_WHISPER_FAIL", None)

    def tearDown(self):
        separator.LIBRARY = self.original
        os.environ.pop("FAKE_WHISPER_FAIL", None)
        self.tmp.cleanup()

    def wait(self, lib, states=("done", "error")):
        for _ in range(300):
            song = lib.list()[0]
            if song["lyrics"] in states:
                return song
            time.sleep(0.05)
        self.fail(f"書き起こしが終わりません: {lib.list()[0]['lyrics']}")

    def test_transcribe(self):
        make_song(self.library)
        lib = separator.Library()
        self.assertIsNone(lib.list()[0]["lyrics"], "古い曲は未書き起こしとして読み込む")
        self.assertIsNone(lib.lyrics_path(SONG_ID))
        self.assertTrue(lib.transcribe(SONG_ID))
        self.assertFalse(lib.transcribe(SONG_ID), "書き起こし中は重ねて予約できない")
        song = self.wait(lib)
        self.assertEqual(song["lyrics"], "done")
        self.assertEqual(song["lyrics_progress"], 100)
        data = json.loads(lib.lyrics_path(SONG_ID).read_text())
        self.assertEqual(data["language"], "ja")
        self.assertEqual([l["text"] for l in data["lines"]], ["一行目の歌詞です", "二行目の歌詞", "三行目"],
                         "前後の空白を除き、空の行は捨てる")
        self.assertEqual(data["lines"][1], {"start": 4.0, "end": 6.5, "text": "二行目の歌詞"})
        self.assertTrue(lib.transcribe(SONG_ID), "書き起こし直せる")
        self.assertEqual(self.wait(lib)["lyrics"], "done")

    def test_edit(self):
        make_song(self.library)
        lib = separator.Library()
        self.assertFalse(lib.edit_lyrics(SONG_ID, []), "書き起こす前は直せない")
        lib.transcribe(SONG_ID)
        self.wait(lib)
        self.assertFalse(lib.lyrics(SONG_ID)["edited"])
        lines = [{"start": 4, "end": 6.5, "text": " 二行目を直した "}, {"start": 1, "end": 3, "text": "一行目"},
                 {"start": 9, "end": 10, "text": "   "}]
        self.assertTrue(lib.edit_lyrics(SONG_ID, lines))
        data = lib.lyrics(SONG_ID)
        self.assertTrue(data["edited"])
        self.assertEqual(data["language"], "ja")
        self.assertEqual(data["lines"], [{"start": 1.0, "end": 3.0, "text": "一行目"},
                                         {"start": 4.0, "end": 6.5, "text": "二行目を直した"}],
                         "時刻の順に並べ、前後の空白を除き、空の行は捨てる")
        self.assertEqual(json.loads(lib.lyrics_path(SONG_ID).read_text())["lines"][0]["text"], "一行目の歌詞です",
                         "書き起こした結果はそのまま残す")
        self.assertTrue(lib.reset_lyrics(SONG_ID))
        self.assertFalse(lib.lyrics(SONG_ID)["edited"])
        self.assertEqual(len(lib.lyrics(SONG_ID)["lines"]), 3)

    def test_edit_rejects_bad_values(self):
        make_song(self.library)
        lib = separator.Library()
        lib.transcribe(SONG_ID)
        self.wait(lib)
        for lines in (None, [{"start": 1}], [{"start": 5, "end": 2, "text": "a"}], [{"start": -1, "end": 2, "text": "a"}],
                      [{"start": "x", "end": 2, "text": "a"}], [{"start": 0, "end": 1, "text": "あ" * 1001}]):
            with self.assertRaises(ValueError, msg=lines):
                lib.edit_lyrics(SONG_ID, lines)
        self.assertFalse(lib.lyrics(SONG_ID)["edited"])

    def test_transcribe_again_drops_edits(self):
        make_song(self.library)
        lib = separator.Library()
        lib.transcribe(SONG_ID)
        self.wait(lib)
        lib.edit_lyrics(SONG_ID, [{"start": 1, "end": 2, "text": "直した"}])
        lib.transcribe(SONG_ID)
        self.wait(lib)
        self.assertFalse(lib.lyrics(SONG_ID)["edited"], "書き起こし直したら、前の結果への手直しは捨てる")

    def test_edits_that_arrive_while_transcribing_are_kept(self):
        """書き起こし直している間に、ほかのパソコンの手直しが届いたら、終わっても消さない。"""
        make_song(self.library)
        lib = separator.Library()
        lib.transcribe(SONG_ID)
        self.wait(lib)
        edits = self.library / SONG_ID / "lyrics_edits.json"
        theirs = json.dumps([{"start": 1, "end": 2, "text": "ほかのパソコンで直した"}])
        start = separator.start
        for before in (None, [{"start": 1, "end": 2, "text": "前に直した"}]):
            with self.subTest(before=before):
                edits.unlink(missing_ok=True)
                if before:
                    lib.edit_lyrics(SONG_ID, before)
                with mock.patch.object(separator, "start", lambda *a, **k: (edits.write_text(theirs, encoding="utf-8"), start(*a, **k))[1]):
                    lib.transcribe(SONG_ID)
                    self.assertEqual(self.wait(lib)["lyrics"], "done")
                self.assertEqual(lib.lyrics(SONG_ID)["lines"][0]["text"], "ほかのパソコンで直した")
        lib.reset_lyrics(SONG_ID)
        self.assertEqual(lib.lyrics(SONG_ID)["lines"][0]["text"], "一行目の歌詞です", "書き起こした結果にも戻せる")

    def test_edits_that_arrive_before_restarting_are_kept(self):
        """書き起こし直している途中で終了し、次に起動するまでに手直しが届いた。"""
        make_song(self.library)
        lib = separator.Library()
        lib.transcribe(SONG_ID)
        self.wait(lib)
        lib.edit_lyrics(SONG_ID, [{"start": 1, "end": 2, "text": "直した"}])
        with mock.patch.object(lib, "_enqueue"):  # 始まる前に終了した
            lib.transcribe(SONG_ID)
        edits = self.library / SONG_ID / "lyrics_edits.json"
        meta, before = edits.with_name("meta.json").read_bytes(), edits.read_bytes()
        for text, edited in ((before, False), (json.dumps([{"start": 1, "end": 2, "text": "届いた"}]).encode(), True)):
            with self.subTest(edited=edited):
                edits.with_name("meta.json").write_bytes(meta)
                edits.write_bytes(text)
                again = separator.Library()
                self.assertEqual(self.wait(again)["lyrics"], "done")
                self.assertEqual(again.lyrics(SONG_ID)["edited"], edited)

    def test_failure(self):
        make_song(self.library)
        os.environ["FAKE_WHISPER_FAIL"] = "1"
        lib = separator.Library()
        lib.transcribe(SONG_ID)
        song = self.wait(lib)
        self.assertEqual(song["lyrics"], "error")
        self.assertIn("モデルを読み込めません", song["lyrics_error"])
        self.assertIsNone(lib.lyrics_path(SONG_ID))
        del os.environ["FAKE_WHISPER_FAIL"]
        self.assertTrue(lib.transcribe(SONG_ID), "失敗したらやり直せる")
        self.assertEqual(self.wait(lib)["lyrics"], "done")

    def test_resume_after_restart(self):
        make_song(self.library, lyrics="processing", lyrics_progress=40)
        lib = separator.Library()
        self.assertEqual(self.wait(lib)["lyrics"], "done", "中断された書き起こしは起動時にやり直す")

    def test_not_ready(self):
        make_song(self.library, status="processing")
        self.assertFalse(separator.Library().transcribe(SONG_ID), "分割が終わるまでは書き起こせない")

    def test_without_vocals(self):
        make_song(self.library, stems=["drums"])
        self.assertFalse(separator.Library().transcribe(SONG_ID), "ボーカルのステムがなければ書き起こせない")


if __name__ == "__main__":
    unittest.main()
