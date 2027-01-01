"""ドラムの採譜（打った時刻・楽器・強さ）のテスト。モデルを動かすものは、onnxruntime がなければ飛ばす。"""
import importlib.util
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import drums  # noqa: E402
import separator  # noqa: E402

RATE = drums.RATE
HAS_MODEL = importlib.util.find_spec("onnxruntime") is not None
KICK, SNARE, HAT = 36, 38, 42


def hit(kind, strength=1.0):
    """キック・スネア・ハイハットに似せた音。"""
    t = np.arange(int(RATE * 0.4)) / RATE
    noise = np.random.default_rng(1).normal(0, 1, len(t))
    if kind == KICK:
        sound = np.sin(2 * np.pi * np.cumsum(50 + 90 * np.exp(-t * 40)) / RATE) * np.exp(-t * 14) + 0.1 * noise * np.exp(-t * 400)
    elif kind == SNARE:
        sound = 0.5 * np.sin(2 * np.pi * 190 * t) * np.exp(-t * 25) + 0.35 * noise * np.exp(-t * 18)
    else:
        sound = 0.3 * np.diff(noise, prepend=0) * np.exp(-t * 55)
    return sound * strength


def beat(hits, seconds):
    audio = np.zeros(int(RATE * seconds) + RATE, np.float32)
    for start, kind, strength in hits:
        sound = hit(kind, strength)
        audio[int(start * RATE):int(start * RATE) + len(sound)] += sound
    return 0.4 * audio[:int(RATE * seconds)]


PATTERN = [(0.25 + i * 0.25, HAT, 0.5) for i in range(16)] + [(0.25 + i, KICK, 1.0) for i in range(4)] + [(0.75 + i, SNARE, 1.0) for i in range(4)]


class PickTest(unittest.TestCase):
    def test_peaks(self):
        found = np.zeros(100)
        found[10:13] = 0.4, 0.9, 0.4    # 山の頂上だけを1つの音にする
        found[30] = 0.05                # 弱いものは拾わない
        found[50:54] = 0.8, 0.7, 0.75, 0.2  # 近すぎる2つの山は、高いほうだけ
        found[99] = 0.9                 # 曲の終わり
        self.assertEqual([round(p) for p in drums.peaks(found, 0.5)], [11, 50, 99])

    def test_peak_between_frames(self):
        found = np.zeros(20)
        found[9:12] = 0.2, 0.9, 0.8
        at = drums.peaks(found, 0.5)[0]
        self.assertTrue(10 < at < 10.5, f"山の左右の高さから、フレームの間の位置を求める: {at}")


@unittest.skipUnless(HAS_MODEL, "onnxruntime がないため")
class TranscribeTest(unittest.TestCase):
    def test_pattern(self):
        notes = drums.transcribe(beat(PATTERN, 5))["notes"]
        for kind in (KICK, SNARE, HAT):
            expected = [start for start, k, _ in PATTERN if k == kind]
            got = [n["start"] for n in notes if n["pitch"] == kind]
            hits = [t for t in expected if any(abs(t - g) < 0.03 for g in got)]
            self.assertGreaterEqual(len(hits), len(expected) * 0.75, f"{kind}: {expected} {got}")
        self.assertEqual(notes, sorted(notes, key=lambda n: (n["start"], n["pitch"])))
        self.assertTrue(all(1 <= n["velocity"] <= 127 and type(n["velocity"]) is int for n in notes))

    def test_silence(self):
        for audio in (np.zeros(RATE * 2, np.float32), np.random.default_rng(0).normal(0, 1e-4, RATE * 2).astype(np.float32), np.zeros(0, np.float32)):
            self.assertEqual(drums.transcribe(audio)["notes"], [], "鳴っていないドラムや、分割で残ったかすかな音から、音を作らない")

    def test_long_song_has_no_seams(self):
        """長い曲は1分ずつモデルへ渡す。つなぎ目でも、同じ拍を同じように聞き取る。"""
        levels = np.tile(drums.spectrum(beat(PATTERN, 4)[:RATE * 4])[:400], (20, 1))
        found, _ = drums.activations(drums.relative(levels))
        self.assertEqual(len(found), len(levels))
        seam = drums.CHUNK // 400 * 400
        np.testing.assert_allclose(found[seam:seam + 400], found[2000:2400], atol=0.02)


class DrumJobTest(unittest.TestCase):
    def setUp(self):
        import soundfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        original, separator.LIBRARY = separator.LIBRARY, Path(self.tmp.name)
        self.addCleanup(setattr, separator, "LIBRARY", original)
        self.folder = separator.LIBRARY / "song00000001"
        (self.folder / "stems").mkdir(parents=True)
        audio = beat(PATTERN, 5)
        soundfile.write(self.folder / "stems" / "drums.flac", np.stack([audio, audio], 1), RATE, subtype="PCM_16")
        (self.folder / "meta.json").write_text(json.dumps({  # 以前の版で分割した曲
            "id": "song00000001", "title": "テスト", "model": "htdemucs", "source": "source.mp3", "created": 1, "stems": ["drums"],
            "status": "done", "progress": 100, "error": None, "beats": "error", "first_beat": None, "bar_scale": 1, "chords": None}))
        self.lib = separator.Library()

    def wait(self):
        for _ in range(600):
            song = self.lib.list()[0]
            if song["drums"] in ("done", "error"):
                return song
            time.sleep(0.05)
        self.fail("採譜が終わりません")

    @unittest.skipUnless(HAS_MODEL, "onnxruntime がないため")
    def test_transcribe(self):
        self.assertIsNone(self.lib.list()[0]["drums"], "以前の版の曲は、まだ採譜していないものとして読み込む")
        self.assertIsNone(self.lib.drums("song00000001"))
        self.assertTrue(self.lib.transcribe_drums("song00000001"))
        self.assertFalse(self.lib.transcribe_drums("song00000001"), "採譜中は重ねて予約できない")
        song = self.wait()
        self.assertEqual((song["drums"], song["drums_progress"], song["drums_error"]), ("done", 100, None))
        self.assertIn(KICK, {n["pitch"] for n in self.lib.drums("song00000001")["notes"]})

    def test_failure(self):
        (self.folder / "stems" / "drums.flac").write_bytes(b"not audio")
        self.lib.transcribe_drums("song00000001")
        song = self.wait()
        self.assertEqual(song["drums"], "error")
        self.assertTrue(song["drums_error"])
        self.assertIsNone(self.lib.drums("song00000001"))


if __name__ == "__main__":
    unittest.main()
