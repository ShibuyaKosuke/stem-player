"""DeFormer（12パートの分割、#40）が、このアプリの環境（PyTorch 2.8）と、この機械で動くかを確かめ、速さを測る。

CI の「DeFormer を試す」で、本物の Mac・Windows で動かす。落ちたり止まったりしても他の条件を試せるよう、
条件（モデル・デバイス・設定）ごとに子プロセスで動かし、時間を区切る。結果は表にして出す（GITHUB_STEP_SUMMARY にも）。

使い方: uv run --with "deformer @ git+https://github.com/facebookresearch/DeFormer@<コミット>" --with psutil \\
          python tests/try_deformer.py
"""
import faulthandler
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BASE = "https://huggingface.co/facebook/DeFormer/resolve/main/"
CACHE = Path(os.environ.get("DEFORMER_CACHE", Path.home() / ".cache" / "stem-player" / "deformer"))
LIMIT = int(os.environ.get("DEFORMER_LIMIT", 900))  # 1つの条件にかける時間の上限（秒）
# 試す設定。Windows の CPU では、RoPE の回転でアクセス違反になったので、ベクトル命令とスレッド数を変えて試す
VARIANTS = {
    "標準": {},
    "AVX2まで": {"ATEN_CPU_CAPABILITY": "avx2"},
    "1スレッド": {"OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1", "DEFORMER_THREADS": "1"},
}


def download(name):
    """重みを取ってきて、checksums.sha256 と照らし合わせる。"""
    CACHE.mkdir(parents=True, exist_ok=True)
    lines = urllib.request.urlopen(BASE + "checksums.sha256").read().decode().splitlines()
    sums = {line.split()[1].lstrip("*"): line.split()[0] for line in lines if line.strip()}
    path = CACHE / name
    if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != sums[name]:
        urllib.request.urlretrieve(BASE + name, path)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == sums[name], "チェックサムが合わない"
    return path


def child(model_name, device, seconds):
    """1つの条件で分割し、結果を JSON の1行で出す。"""
    faulthandler.enable()
    os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
    import numpy as np
    import psutil
    import torch
    from deformer.inference import Separator, load_model
    if os.environ.get("DEFORMER_THREADS"):
        torch.set_num_threads(int(os.environ["DEFORMER_THREADS"]))
    rate = 44100
    t = np.arange(seconds * rate) / rate
    rng = np.random.default_rng(1)
    beat = (t * 2) % 1
    mix = (rng.normal(0, 0.3, t.size) * np.exp(-beat * 30) + 0.4 * np.sin(2 * np.pi * 55 * t) * np.exp(-beat * 3)
           + 0.15 * np.sign(np.sin(2 * np.pi * 220 * t)) + 0.25 * np.sin(2 * np.pi * 440 * t) * (np.sin(2 * np.pi * t / 8) > 0))
    wav = torch.from_numpy(np.stack([mix, mix * 0.9]).astype(np.float32))
    start = time.time()
    model = load_model(CACHE / f"deformer_{model_name}.pt", device)
    loaded = time.time() - start
    separator = Separator(model, overlap=0.5, batch_size=1)
    windows = len(separator._window_starts(wav.shape[-1]))
    done = [0]

    def count(*_):
        done[0] += 1
        print(f"  {done[0]}/{windows} 区切り {time.time() - start:.1f}秒", flush=True)
    model.register_forward_hook(count)
    start = time.time()
    stems = separator.separate(wav, rate)
    if device == "mps":
        torch.mps.synchronize()
    took = time.time() - start
    residual = float(((sum(stems.values()) - wav) ** 2).mean() / (wav ** 2).mean())
    print("RESULT " + json.dumps({"load": loaded, "seconds": took, "per_minute": took / seconds * 60,
                                  "rss": psutil.Process().memory_info().rss / 1e9, "residual": residual,
                                  "finite": bool(all(torch.isfinite(s).all() for s in stems.values())),
                                  "windows": windows}), flush=True)


def attempt(model_name, device, variant, seconds):
    """子プロセスで1つの条件を試す。(結果 or None, 説明)"""
    env = {**os.environ, **VARIANTS[variant], "PYTHONUTF8": "1"}
    command = [sys.executable, "-X", "faulthandler", "-u", __file__, "--child", model_name, device, str(seconds)]
    start = time.time()
    try:
        done = subprocess.run(command, env=env, capture_output=True, text=True, timeout=LIMIT, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or "") if isinstance(e.stdout, str) else (e.stdout or b"").decode(errors="replace")
        progress = [l for l in out.splitlines() if "区切り" in l]
        return None, f"{LIMIT}秒で終わらない（{progress[-1].strip() if progress else '1区切りも終わらない'}）"
    print(f"--- {model_name} / {device} / {variant}（{time.time() - start:.0f}秒、終了コード {done.returncode}）", flush=True)
    print("\n".join((done.stdout + done.stderr).splitlines()[-25:]), flush=True)
    for line in done.stdout.splitlines():
        if line.startswith("RESULT "):
            return json.loads(line[7:]), "OK"
    lines = [l for l in (done.stdout + done.stderr).splitlines() if l.strip() and "区切り" not in l]
    reason = next((l for l in lines if "fatal" in l.lower() or "Error" in l), lines[-1] if lines else "")
    return None, f"終了コード {done.returncode}: `{reason.strip()[:140]}`"


def main():
    import torch
    for name in ("s", "m"):
        download(f"deformer_{name}.pt")
    gpu = "mps" if torch.backends.mps.is_available() else "cuda" if torch.cuda.is_available() else None
    print(f"{platform.platform()} / torch {torch.__version__} / GPU {gpu} / CPU {os.cpu_count()}", flush=True)
    plans = []
    if gpu:
        plans += [("s", gpu, "標準"), ("m", gpu, "標準")]
    plans += [("s", "cpu", v) for v in VARIANTS]
    rows, working = [], None
    for model_name, device, variant in plans:
        if device == "cpu" and working and working[1] == "cpu":
            break  # CPU で動く設定が見つかったら、ほかの設定は試さない
        result, note = attempt(model_name, device, variant, 10)
        if result:
            working = working or (model_name, device, variant)
            rows.append((model_name, device, variant, 10, result, note))
        else:
            rows.append((model_name, device, variant, 10, None, note))
    if working:  # 動いた設定で、30秒の曲と M も測る
        _, device, variant = working
        for model_name in ("s", "m"):
            result, note = attempt(model_name, device, variant, 30)
            rows.append((model_name, device, variant, 30, result, note))
    lines = [f"### DeFormer: {platform.system()} {platform.machine()}（torch {torch.__version__}、GPU {gpu or 'なし'}）", "",
             "| モデル | デバイス | 設定 | 曲の長さ | 分割の時間 | 曲1分あたり | メモリ | 結果 |", "|---|---|---|--:|--:|--:|--:|---|"]
    for model_name, device, variant, seconds, r, note in rows:
        if r:
            lines.append(f"| {model_name} | {device} | {variant} | {seconds}秒 | {r['seconds']:.1f}秒 | **{r['per_minute']:.0f}秒** | "
                         f"{r['rss']:.1f}GB | {'OK' if r['finite'] else 'NaN'}（足すと元との差 {r['residual']:.3f}） |")
        else:
            lines.append(f"| {model_name} | {device} | {variant} | {seconds}秒 | | | | {note} |")
    table = "\n".join(lines) + "\n"
    print(table)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(table)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--child":
        child(sys.argv[2], sys.argv[3], int(sys.argv[4]))
    else:
        main()
