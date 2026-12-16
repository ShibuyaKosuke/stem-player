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
