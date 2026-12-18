"""DeFormer（12パートの分割、#40）が、このアプリの環境（PyTorch 2.8）と、この機械の GPU で動くかを確かめ、速さを測る。

CI の「DeFormer を試す」で、本物の Mac・Windows で動かす。結果は表にして出す（GITHUB_STEP_SUMMARY があればそこにも）。
使い方: uv run --with "deformer @ git+https://github.com/facebookresearch/DeFormer@<コミット>" --with psutil \\
          python tests/try_deformer.py [s m]
"""
import faulthandler
import hashlib
import os
import platform
import sys
import time
import urllib.request
from pathlib import Path

os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")  # MPS にない演算は CPU で（何が CPU に落ちたかは警告で出る）

import numpy as np  # noqa: E402
import psutil  # noqa: E402
import torch  # noqa: E402

BASE = "https://huggingface.co/facebook/DeFormer/resolve/main/"
CACHE = Path(os.environ.get("DEFORMER_CACHE", Path.home() / ".cache" / "stem-player" / "deformer"))
SECONDS = int(os.environ.get("DEFORMER_SECONDS", 30))
faulthandler.enable()


def log(*args):
    print(f"[{time.strftime('%H:%M:%S')}] {psutil.Process().memory_info().rss / 1e9:.1f}GB", *args, flush=True)


def download(name):
    """重みを取ってきて、checksums.sha256 と照らし合わせる。"""
    CACHE.mkdir(parents=True, exist_ok=True)
    sums = dict(reversed(line.split()) for line in urllib.request.urlopen(BASE + "checksums.sha256").read().decode().splitlines() if line.strip())
    path = CACHE / name
    if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != sums[name]:
        start = time.time()
        urllib.request.urlretrieve(BASE + name, path)
        print(f"{name}: {path.stat().st_size / 1e6:.0f}MB を {time.time() - start:.0f}秒で取得", flush=True)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == sums[name], "チェックサムが合わない"
    return path


def song():
    """ドラム・ベース・ギター・声のような音を混ぜた、ステレオ 44.1kHz の曲。"""
    rate = 44100
    t = np.arange(SECONDS * rate) / rate
    rng = np.random.default_rng(1)
    beat = (t * 2) % 1
    drums = rng.normal(0, 0.3, t.size) * np.exp(-beat * 30)
    bass = 0.4 * np.sin(2 * np.pi * 55 * (1 + (t // 2 % 4 == 1) * 0.5) * t) * np.exp(-beat * 3)
    guitar = 0.15 * np.sign(np.sin(2 * np.pi * 220 * t)) * np.exp(-((t * 1) % 1) * 2)
    voice = 0.25 * np.sin(2 * np.pi * 440 * (1 + 0.01 * np.sin(2 * np.pi * 5 * t)) * t) * (np.sin(2 * np.pi * t / 8) > 0)
    mix = drums + bass + guitar + voice
    return torch.from_numpy(np.stack([mix, mix * 0.9]).astype(np.float32)), rate


def device():
    if torch.backends.mps.is_available():
        return "mps"
    return "cuda" if torch.cuda.is_available() else "cpu"


def patch_rotate():
    """Windows の PyTorch 2.8（CPU）で、RoPE の回転（RotaryEmbedding.rotate）がアクセス違反で落ちる。
    並べ替えたまま（連続でない）のテンソルを、飛び飛びに切り出して重ねているのが原因らしいので、
    先に連続にしてから、同じ計算をする。"""
    import torch
    from deformer.model import layers

    def rotate(x, cos, sin):
        x = x.contiguous()
        pairs = x.unflatten(-1, (-1, 2))
        x_rot = torch.stack((-pairs[..., 1], pairs[..., 0]), dim=-1).flatten(-2)
        return x * cos.to(x.dtype) + x_rot * sin.to(x.dtype)
    layers.RotaryEmbedding.rotate = staticmethod(rotate)


def run(name, dev, wav, rate):
    from deformer.inference import Separator, load_model
    if os.environ.get("DEFORMER_PATCH_ROTATE", "1") == "1":
        patch_rotate()
    process = psutil.Process()
    path = download(f"deformer_{name}.pt")
    log(f"deformer_{name}: {dev} に読み込みます")
    start = time.time()
    model = load_model(path, dev)
    loaded = time.time() - start
    log(f"読み込み {loaded:.1f}秒。分割します")
    separator = Separator(model, overlap=0.5, batch_size=1)
    windows = len(separator._window_starts(wav.shape[-1]))
    done = [0]

    def count(*_):
        done[0] += 1
        if done[0] == 1 or done[0] % 5 == 0:
            log(f"  {done[0]} / {windows} 区切り（{time.time() - start:.1f}秒）")
    hook = model.register_forward_hook(count)
    start = time.time()
    try:
        stems = separator.separate(wav, rate)
    finally:
        hook.remove()
    if dev == "mps":
        torch.mps.synchronize()
    took = time.time() - start
    total = sum(stems.values())
    residual = float(((total - wav) ** 2).mean() / (wav ** 2).mean())
    finite = all(torch.isfinite(s).all() for s in stems.values())
    loud = {k: float(v.pow(2).mean().sqrt()) for k, v in stems.items()}
    return {"model": name, "device": dev, "load": loaded, "seconds": took, "per_minute": took / SECONDS * 60,
            "rss": process.memory_info().rss / 1e9, "residual": residual, "finite": finite,
            "stems": list(stems), "loud": loud}


def main():
    names = sys.argv[1:] or ["s", "m"]
    wav, rate = song()
    dev = device()
    print(f"{platform.platform()} / torch {torch.__version__} / {dev} / CPU {os.cpu_count()} / "
          f"メモリ {psutil.virtual_memory().total / 1e9:.0f}GB", flush=True)
    rows = []
    for name in names:
        for d in dict.fromkeys([dev, "cpu"]):  # GPU と CPU の両方で測る
            try:
                result = run(name, d, wav, rate)
            except Exception as e:  # 動かなかった理由を表に残す
                print(f"deformer_{name} / {d}: 動きませんでした: {type(e).__name__}: {e}", flush=True)
                rows.append(f"| {name} | {d} | 動かない: `{type(e).__name__}: {str(e)[:120]}` | | | | |")
                continue
            print(result, flush=True)
            rows.append(f"| {name} | {d} | {result['seconds']:.1f}秒 | **{result['per_minute']:.1f}秒** | "
                        f"{result['load']:.1f}秒 | {result['rss']:.1f}GB | {'OK' if result['finite'] else 'NaN あり'}・"
                        f"足すと元との差 {result['residual']:.3f} |")
            if name == names[0] and d == dev:
                rows_loud = ", ".join(f"{k} {v:.3f}" for k, v in result["loud"].items())
                print(f"パートごとの音量（RMS）: {rows_loud}", flush=True)
    table = "\n".join([
        f"### DeFormer: {platform.system()} {platform.machine()}（{dev}、torch {torch.__version__}）", "",
        f"{SECONDS}秒の曲を分割（overlap 0.5、batch 1）", "",
        "| モデル | デバイス | 分割の時間 | 曲1分あたり | 読み込み | メモリ（RSS） | 結果 |", "|---|---|--:|--:|--:|--:|---|",
        *rows, ""])
    print(table)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(table + "\n")
    if not any("OK" in row for row in rows):
        sys.exit("どのモデルも動きませんでした")


if __name__ == "__main__":
    main()
