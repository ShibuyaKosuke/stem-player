"""曲の読み込み（PyAV で WAV にする）のテスト。実行: python3 -m unittest discover tests

ffmpeg を別に入れなくても、PyAV に同梱の FFmpeg で AAC などを読めることを確かめる。
"""
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import separator  # noqa: E402

try:
    import av
except ImportError:
    av = None


def write_aac(path, seconds=1.0, rate=48000, tag=None):
    """PyAV で、モノラル・48kHz の AAC（.m4a）を作る。tag を渡すと、音声の形式を表す4文字を書き換える。"""
    t = np.arange(int(rate * seconds)) / rate
    samples = (np.sin(2 * np.pi * 440 * t) * 0.3).astype(np.float32)
    with av.open(str(path), "w", format="mp4") as container:
        stream = container.add_stream("aac", rate=rate, layout="mono")
        for start in range(0, len(samples), 1024):
            frame = av.AudioFrame.from_ndarray(samples[None, start:start + 1024], format="fltp", layout="mono")
            frame.sample_rate = rate
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)
    if tag:
        data = path.read_bytes()
        at = data.index(b"mp4a", data.index(b"stsd"))
        path.write_bytes(data[:at] + tag + data[at + 4:])


@unittest.skipUnless(av, "PyAV がないため")
class DecodeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_aac_to_wav(self):
        import soundfile
        write_aac(self.tmp / "song.m4a", seconds=1.0, rate=48000)
        separator.decode(self.tmp / "song.m4a", self.tmp / "input.wav")
        data, rate = soundfile.read(self.tmp / "input.wav")
        self.assertEqual((rate, data.shape[1]), (44100, 2), "44.1kHz のステレオにする")
        self.assertAlmostEqual(len(data) / rate, 1.0, delta=0.1)
        peak = np.argmax(np.abs(np.fft.rfft(data[:, 0])))
        self.assertAlmostEqual(peak * rate / len(data), 440, delta=5, msg="音の高さが変わらない")

    def test_not_audio(self):
        (self.tmp / "song.mp3").write_bytes(b"not audio at all")
        with self.assertRaises(RuntimeError) as caught:
            separator.decode(self.tmp / "song.mp3", self.tmp / "input.wav")
        self.assertIn("音声として読み込めませんでした", str(caught.exception))

    def test_drm_by_pyav(self):
        write_aac(self.tmp / "plain.m4a")
        write_aac(self.tmp / "locked.m4a", tag=b"drms")  # FairPlay で保護された曲と同じ形式の名前
        with unittest.mock.patch("shutil.which", return_value=None):  # ffprobe なしでも見分ける
            self.assertFalse(separator.is_protected(self.tmp / "plain.m4a"))
            self.assertTrue(separator.is_protected(self.tmp / "locked.m4a"))


if __name__ == "__main__":
    unittest.main()
