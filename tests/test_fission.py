"""「最高音質」の分割（fission.py）のテスト。

モデルのダウンロードは、このパソコンの中に立てた Hugging Face の代わりのサーバーで確かめる。
分割は、本物と同じ作りで重みが乱数のモデルを動かす（PyTorch がなければ飛ばす。本物の Mac の GPU では「実機で動作確認」で動く）。
"""
import contextlib
import dataclasses
import errno
import hashlib
import io
import math
import os
import re
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile

os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")  # アプリと同じ（separator._separate_in）。torch を読み込む前に決める
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import fission  # noqa: E402

DATA = {name: bytes(range(256)) * size for name, size in (("encoder", 12000), ("separator", 3000))}
FILES = {f"model-{name}-{hashlib.sha256(data).hexdigest()[:8]}.pt": data for name, data in DATA.items()}
ENCODER, SEPARATOR = FILES


class Hub(BaseHTTPRequestHandler):
    """モデルのファイルを返す、Hugging Face の代わり。cut があれば、その大きさで通信を切る。"""
    requests, cut, ranges, broken = [], None, True, False

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        self.requests.append((self.command, self.path[1:], self.headers.get("Range")))
        data = FILES[self.path[1:]]
        start = re.fullmatch(r"bytes=(\d+)-", self.headers.get("Range") or "")
        start = int(start[1]) if start and self.ranges else 0
        body = data[start:]
        self.send_response(206 if start else 200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(bytes(len(body)) if self.broken else body[:self.cut])

    def log_message(self, *args):
        pass


class DownloadTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "hub" / "checkpoints"
        Hub.requests, Hub.cut, Hub.ranges, Hub.broken = [], None, True, False
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Hub)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        fission.report.last = None

    def download(self, error=None):
        """ダウンロードして、標準出力の行を返す。error があれば、その説明で止まることを確かめる。"""
        Hub.requests.clear()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            if error:
                with self.assertRaisesRegex(SystemExit, error):
                    fission.download(f"http://127.0.0.1:{self.server.server_port}", list(FILES), self.folder)
            else:
                fission.download(f"http://127.0.0.1:{self.server.server_port}", list(FILES), self.folder)
        return out.getvalue().split("\n")[:-1]

    def saved(self):
        return {p.name: p.read_bytes() for p in self.folder.iterdir()}

    def test_download_once(self):
        lines = self.download()
        self.assertEqual(self.saved(), FILES)
        numbers = [int(re.fullmatch(r"download (\d+)", line)[1]) for line in lines]
        self.assertEqual((numbers, numbers[-1]), (sorted(numbers), 99), "2つのファイルを通した進み具合を出す")
        self.assertEqual((self.download(), Hub.requests), ([], []), "保存済みなら、何も通信しない")

    def test_goes_on_from_where_it_stopped(self):
        Hub.cut = 2_000_000
        self.download("ダウンロードできませんでした.*続きから")
        self.assertEqual({p.name: p.stat().st_size for p in self.folder.iterdir()}, {f"{ENCODER}.part": 2_000_000},
                         "途中までのファイルを、できあがったものと間違えない")
        Hub.cut = None
        self.download()
        self.assertIn(("GET", ENCODER, "bytes=2000000-"), Hub.requests)
        self.assertEqual(self.saved(), FILES)

    def test_server_without_ranges(self):
        Hub.cut = 1000
        self.download("ダウンロードできませんでした")
        Hub.cut, Hub.ranges = None, False
        self.download()
        self.assertEqual(self.saved(), FILES, "続きからもらえなければ、最初から取り直す")

    def test_broken_file(self):
        Hub.broken = True
        self.download("壊れています")
        self.assertEqual(self.saved(), {}, "壊れたファイルは残さない")
        Hub.broken = False
        self.download()
        self.assertEqual(self.saved(), FILES)

    def test_no_connection(self):
        self.server.shutdown()
        self.server.server_close()
        self.download("ネットワークを確かめて")

    def test_not_enough_space(self):
        with mock.patch.object(fission.shutil, "disk_usage") as usage:
            usage.return_value.free = fission.SPARE + 1000
            self.download("空き容量が足りません。0.5GB ほど空けて")
        self.assertEqual({m for m, *_ in Hub.requests}, {"HEAD"}, "足りないとわかっていれば、取り始めない")

        def full(url, part, size, sha256):
            raise OSError(errno.ENOSPC, "No space left on device")
            yield
        with mock.patch.object(fission, "fetch", full):
            self.download("空き容量が足りません")


class MemoryTest(unittest.TestCase):
    def watch(self, *states):
        """メモリの状態（混み具合、スワップ）を順に見せて、止めたときの (何回目か, 表示) を返す。最後まで止めなければ None。"""
        seen, stopped, out = iter(states), [], io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.suppress(StopIteration):
            fission.watch_memory(lambda: next(seen), stopped.append, seconds=0)
        return (stopped, out.getvalue().strip()) if stopped else None

    def test_watch(self):
        self.assertIsNone(self.watch((1, 1.0), (4, 1.0), (2, 5.0), (4, 6.0), (1, 6.9)), "一瞬だけなら続ける")
        self.assertEqual(self.watch((1, 1.0), (4, 1.0), (4, 1.0)), ([1], fission.NO_MEMORY))
        self.assertEqual(self.watch((1, 1.0), (2, 7.5)), ([1], fission.NO_MEMORY), "スワップが増え続けている")

    @unittest.skipUnless(sys.platform == "darwin", "Mac でだけ使うため")
    def test_system_memory(self):
        level, swap = fission.system_memory()
        self.assertIn(level, (1, 2, 4))
        self.assertGreaterEqual(swap, 0)


@unittest.skipUnless(find_spec("torch"), "PyTorch がないため")
class SeparateTest(unittest.TestCase):
    def model(self, device="cpu", dtype=None, full=False):
        """重みが乱数の Stem Fission。full なら、層の数のほかは v1-Small と同じ大きさ。"""
        import torch
        from stem_fission.encoder import AudioEncoder, EncoderConfig
        from stem_fission.models import MODELS
        from stem_fission.pipeline import StemSeparator
        from stem_fission.separator import Separator
        random = torch.Generator().manual_seed(0)
        encoder = EncoderConfig(dim=1024 if full else 128, depth=1, heads=16 if full else 2)
        config = dataclasses.replace(MODELS["v1-Small"].separator, feature_layers=2, **({} if full else dict(
            dim=16, heads=2, bands=70, spectral_dim=8, spectral_heads=2, strides=(1, 2, 1))))
        parts = []
        for module in (AudioEncoder(encoder), Separator(config)):
            for p in module.requires_grad_(False).eval().parameters():
                p.copy_(torch.randn(p.shape, generator=random) * (p[0].numel() ** -0.5 if p.ndim > 1 else 0.3))
            parts.append(module.to(device, dtype))
        return StemSeparator(parts[0], {("drums", "bass", "other", "vocals"): parts[1]}, MODELS["v1-Small"].stems)

    def song(self, seconds):
        t = np.arange(int(fission.RATE * seconds)) / fission.RATE
        noise = np.random.default_rng(0).normal(0, 0.05, (len(t), 2))
        return (np.stack([np.sin(2 * np.pi * 220 * t), np.sin(2 * np.pi * 331 * t)], 1) * 0.3 + noise).astype(np.float32)

    def separate(self, model, song):
        """fission.separate で分けて、{ パート: 音 } と進み具合を返す。"""
        fission.report.last = None
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as out:
            soundfile.write(Path(tmp) / "input.wav", song, fission.RATE, subtype="FLOAT")
            fission.separate(model, str(Path(tmp) / "input.wav"), tmp)
            files = {p.stem: p for p in Path(tmp).glob("*.flac")}
            info = {(i.samplerate, i.channels, i.frames, i.subtype) for i in map(soundfile.info, files.values())}
            self.assertEqual(info, {(fission.RATE, 2, len(song), "PCM_16")}, "元の曲と同じ長さの、16ビットの FLAC")
            return {name: soundfile.read(p, dtype="float32")[0] for name, p in files.items()}, out.getvalue().split()[1::2]

    def test_same_result_with_less_memory(self):
        from stem_fission import encoder, separator
        song, model = self.song(9), self.model()
        with mock.patch.object(separator.TransformerBlock, "forward", separator.TransformerBlock.forward), \
                mock.patch.object(separator.SpectralAttention, "forward", separator.SpectralAttention.forward), \
                mock.patch.object(encoder, "resample", encoder.resample):
            plain, progress = self.separate(model, song)
            fission.save_memory()
            saved, _ = self.separate(self.model(), song)
        self.assertEqual(set(plain), {"vocals", "drums", "bass", "other"})
        self.assertEqual(progress, ["25", "50", "75", "99"], "重ねて分けた回数ぶん進む")
        for name in plain:
            self.assertGreater(plain[name].std(), 0.001)
            np.testing.assert_allclose(saved[name], plain[name], atol=2 / 2**15, err_msg=name)

    def test_short_songs(self):
        for seconds in (0.01, 3, 8, 8.01):
            with self.subTest(seconds=seconds):
                stems, progress = self.separate(self.model(), self.song(seconds))
                self.assertEqual((len(stems), progress[-1]), (4, "99"))

    def test_broken_result(self):
        model = self.model()
        model._separate_chunk = lambda audio: audio.new_full((4, *audio.shape), math.nan)
        with self.assertRaisesRegex(SystemExit, "壊れていました"):
            self.separate(model, self.song(1))

    def test_mac_gpu(self):
        """本物と同じ大きさの層を、本番と同じ形（MPS、bfloat16）で動かし、CPU の結果と比べる。"""
        import torch
        from stem_fission import encoder, separator
        if not torch.backends.mps.is_available():
            self.skipTest("Mac の GPU がないため")
        song = self.song(4)
        with mock.patch.object(separator.TransformerBlock, "forward", separator.TransformerBlock.forward), \
                mock.patch.object(separator.SpectralAttention, "forward", separator.SpectralAttention.forward), \
                mock.patch.object(encoder, "resample", encoder.resample):
            fission.save_memory()  # GitHub の Mac はメモリが少ない（7GB）ので、CPU でも小分けにする
            expected, _ = self.separate(self.model(full=True), song)
            stems, _ = self.separate(self.model("mps", torch.bfloat16, full=True), song)
        for name, audio in expected.items():
            error = 20 * math.log10((stems[name] - audio).std() / audio.std())
            print(f"  {name}: CPU との差 {error:.1f}dB", flush=True)
            self.assertLess(error, -20, name)


if __name__ == "__main__":
    unittest.main()
