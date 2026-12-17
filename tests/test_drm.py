"""著作権保護（DRM）付きのファイルを、追加するときに断るテスト。実行: python3 -m unittest discover tests"""
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import separator  # noqa: E402


def probe(tags=(), warning=""):
    """ffprobeの結果の代わり。"""
    streams = [{"codec_tag_string": t} for t in tags]
    return subprocess.CompletedProcess([], 0, stdout=json.dumps({"streams": streams}), stderr=warning)


class ProtectedTest(unittest.TestCase):
    def test_by_suffix(self):
        for name in ("曲.m4p", "SONG.M4P", "book.aax", "book.aa"):
            self.assertTrue(separator.is_protected(name), name)

    def test_by_stream(self):
        with mock.patch("shutil.which", return_value="ffprobe"):
            for tags, warning, expected in [
                (["drms"], "", True),       # FairPlay（Apple Music、iTunes Store の旧保護付き）
                (["enca"], "", True),       # 暗号化された音声
                (["mp4a"], "", False),      # 保護のない AAC（.m4a）
                ([], "[asf] DRM protected stream detected, decoding will likely fail!", True),  # WMA
                ([], "", False),
            ]:
                with mock.patch("subprocess.run", return_value=probe(tags, warning)):
                    self.assertEqual(separator.is_protected("song.m4a"), expected, (tags, warning))

    def test_without_ffprobe(self):
        with mock.patch("shutil.which", return_value=None):
            self.assertFalse(separator.is_protected("song.m4a"), "ffprobeがなければ拡張子だけで見分ける")
        with mock.patch("shutil.which", return_value="ffprobe"), \
                mock.patch("subprocess.run", side_effect=OSError("動かない")):
            self.assertFalse(separator.is_protected("song.m4a"))
        with mock.patch("shutil.which", return_value="ffprobe"), \
                mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], 1, stdout="壊れた出力", stderr="")):
            self.assertFalse(separator.is_protected("song.m4a"))

    @unittest.skipUnless(shutil.which("ffprobe") and shutil.which("ffmpeg"), "ffmpeg がないため")
    def test_real_ffprobe(self):
        with tempfile.TemporaryDirectory() as folder:
            plain, locked = Path(folder) / "plain.m4a", Path(folder) / "locked.m4a"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", "-c:a", "aac", str(plain)],
                           check=True)
            # FairPlayで保護された曲と同じく、音声の形式を表す4文字を drms にする
            data = plain.read_bytes()
            at = data.index(b"mp4a", data.index(b"stsd"))
            locked.write_bytes(data[:at] + b"drms" + data[at + 4:])
            self.assertFalse(separator.is_protected(plain))
            self.assertTrue(separator.is_protected(locked))


class CreateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original = separator.LIBRARY
        separator.LIBRARY = Path(self.tmp.name)
        self.lib = separator.Library()

    def tearDown(self):
        separator.LIBRARY = self.original
        self.tmp.cleanup()

    def test_rejects_protected_suffix(self):
        with self.assertRaises(ValueError) as caught:
            self.lib.create("曲.m4p", "htdemucs", io.BytesIO(b"x" * 10), 10)
        self.assertIn("DRM", str(caught.exception))
        self.assertEqual((self.lib.list(), list(separator.LIBRARY.iterdir())), ([], []), "何も残さない")

    def test_rejects_protected_content(self):
        with mock.patch.object(separator, "is_protected", return_value=True):
            with self.assertRaises(ValueError):
                self.lib.create("song.m4a", "htdemucs", io.BytesIO(b"x" * 10), 10)
        self.assertEqual((self.lib.list(), list(separator.LIBRARY.iterdir())), ([], []), "受け取ったファイルも消す")


if __name__ == "__main__":
    unittest.main()
