"""曲をボーカル・ドラム・ベース・その他に分ける「最高音質」の分割（Meta の Stem Fission v1-Small、Apple シリコンの GPU で処理）。

使い方: python fission.py <44.1kHz ステレオの WAV> <ステムの FLAC を書き出すフォルダ>
進み具合は「download 数字」（モデルのダウンロード）と「progress 数字」（分割）の行で標準出力に出す。
使える条件（メモリなど）は separator.best_unavailable が確かめる。
"""
import errno
import hashlib
import http.client
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np
import soundfile

sys.path.insert(0, str(Path(__file__).with_name("models")))  # stem_fission（models/stem_fission）

RATE = 44100
SPARE = 500_000_000  # モデルを保存したあとに残しておく空き容量
SWAP_GB = 6  # 分けている間に、スワップがこれより増えたら止める
NO_MEMORY = ("メモリが足りなくなりそうなので、Mac が固まる前に止めました。ほかのアプリを閉じてから、もう一度分割してください。"
             "それでも止まるときは、4パート（高音質）で追加し直してください")


# ---- モデルのダウンロード ----
def download(url, names, folder):
    """names のうち、folder にまだないファイルを取ってくる。途中で切れたら .part に残し、次は続きから取る。
    名前の最後の8文字が中身の SHA-256 の先頭なので、それで壊れていないかを確かめる（Demucs の重みと同じ決まり）。"""
    missing = [name for name in names if not (folder / name).exists()]
    if not missing:
        return  # 保存済みなら、何も通信しない
    folder.mkdir(parents=True, exist_ok=True)
    parts = {name: folder / f"{name}.part" for name in missing}
    try:
        sizes = {}
        for name in missing:
            with urllib.request.urlopen(urllib.request.Request(f"{url}/{name}", method="HEAD"), timeout=60) as response:
                sizes[name] = int(response.headers["Content-Length"])
        total, done = sum(sizes.values()), 0
        rest = total - sum(part.stat().st_size for part in parts.values() if part.exists())
        if shutil.disk_usage(folder).free < rest + SPARE:
            raise OSError(errno.ENOSPC, "容量が足りません")
        for name, part in parts.items():
            for size in fetch(f"{url}/{name}", part, sizes[name], re.search(r"-([0-9a-f]{8})\.\w+$", name)[1]):
                report("download", (done + size) / total)
            part.replace(folder / name)
            done += sizes[name]
    except (OSError, http.client.HTTPException) as e:
        if getattr(e, "errno", None) == errno.ENOSPC:
            sys.exit(f"「最高音質」のモデルを保存する空き容量が足りません。{(rest + SPARE) / 1e9:.1f}GB ほど空けてから、もう一度分割してください")
        sys.exit(f"「最高音質」のモデルをダウンロードできませんでした。ネットワークを確かめて、もう一度分割してください。続きから取ってきます（{e}）")


def fetch(url, part, size, sha256):
    """1つのファイルを part に取ってくる。取った大きさを、1MB ごとに返す。"""
    digest, have = hashlib.sha256(), 0
    if part.exists():
        with part.open("rb") as saved:
            while block := saved.read(1 << 20):
                digest.update(block)
                have += len(block)
    if have < size:
        request = urllib.request.Request(url, headers={"Range": f"bytes={have}-"} if have else {})
        with urllib.request.urlopen(request, timeout=60) as response:
            if have and response.status != 206:  # 続きからは返してくれなかった
                digest, have = hashlib.sha256(), 0
            with part.open("ab" if have else "wb") as out:
                while block := response.read(1 << 20):
                    out.write(block)
                    digest.update(block)
                    have += len(block)
                    yield have
    if have < size:
        raise OSError("ダウンロードが途中で切れました")
    if not digest.hexdigest().startswith(sha256):
        part.unlink()  # 続きから取っても直らないので、次は最初から
        raise OSError("ダウンロードしたファイルが壊れています")


def report(kind, fraction):
    """進み具合を、変わったときだけ出す。"""
    line = f"{kind} {min(99, int(fraction * 100))}"
    if line != report.last:
        report.last = line
        print(line, flush=True)


report.last = None


# ---- メモリ ----
def system_memory():
    """Mac 全体のメモリの混み具合（1 普通、2 注意、4 危険）と、スワップの使用量（GB）。"""
    read = lambda key: subprocess.run(["/usr/sbin/sysctl", "-n", key], capture_output=True, text=True).stdout
    level, swap = read("kern.memorystatus_vm_pressure_level").strip(), re.search(r"used = ([\d.]+)M", read("vm.swapusage"))
    return int(level) if level.isdigit() else 1, float(swap[1]) / 1024 if swap else 0.0


def watch_memory(read=system_memory, stop=os._exit, seconds=3):
    """Mac 全体のメモリが足りなくなったら、固まる前にこのプロセスを終わらせる（別のスレッドで動かす）。"""
    first, danger = read()[1], 0
    while True:
        time.sleep(seconds)
        level, swap = read()
        danger = danger + 1 if level >= 4 else 0  # 一瞬だけなら続ける
        if danger >= 2 or swap - first > SWAP_GB:
            print(NO_MEMORY, flush=True)
            return stop(1)


def save_memory():
    """Stem Fission を、Mac の GPU で少ないメモリで動かす。計算の結果は変わらない。
    models/stem_fission/README.md に書いた、cocktailpeanut/stem-fission.pinokio（MIT License）の工夫にならった。"""
    import torch
    from stem_fission import encoder, separator

    def slices(module, dim, size):  # 帯域ごと・時間ごとの計算は互いに影響しないので、小分けにする
        forward = module.forward

        def sliced(self, x, *args):
            if x.shape[dim] <= size:
                return forward(self, x, *args)
            return torch.cat([forward(self, part, *args) for part in x.split(size, dim)], dim)
        module.forward = sliced
    slices(separator.TransformerBlock, 0, 64)
    slices(separator.SpectralAttention, 1, 64)
    # Mac の GPU は64ビットの小数を扱えないので、サンプリング周波数の変換だけ CPU で行う
    resample = encoder.resample
    encoder.resample = lambda audio, *args: resample(audio.cpu(), *args).to(audio.device)


# ---- 分割 ----
def separate(model, source, folder):
    """model（StemSeparator）で source を分けて、folder に <パート>.flac を書く。"""
    import torch
    from stem_fission.pipeline import CHUNK_LENGTH
    song = torch.from_numpy(soundfile.read(source, dtype="float32", always_2d=True)[0].T.copy())
    # model.separate は、8秒ずつ重ねながら進む（stem_fission/pipeline.py の _separate_song）。その回数を数えて進み具合にする
    hop = CHUNK_LENGTH // model.overlap
    margin = CHUNK_LENGTH - hop
    length = song.shape[1] + (margin if song.shape[1] > 2 * margin else 0)
    total, done, chunk = -(-length // hop), 0, model._separate_chunk

    def counted(audio):
        nonlocal done
        result = chunk(audio)
        if result.device.type == "mps":
            result = result.cpu()  # 計算が終わるのを待ってから、PyTorch が確保したままにする分を返す
            torch.mps.empty_cache()
        done += 1
        report("progress", done / total)
        return result.to(audio.device)
    model._separate_chunk = counted
    stems = model.separate(song, RATE)
    for stem, audio in stems.items():
        audio = audio.numpy().T
        if not np.isfinite(audio).all():
            sys.exit("分割の結果が壊れていました。もう一度分割しても同じなら、ほかの分け方で追加し直してください")
        # Demucs のステムと同じ、16ビットの FLAC。大きすぎる音は切りそろえる（--clip-mode clamp と同じ）
        soundfile.write(Path(folder) / f"{stem}.flac", np.clip(audio, -1, 1), RATE, format="FLAC", subtype="PCM_16")


def main(source, folder):
    import torch
    from stem_fission.models import MODELS, WEIGHTS_URL
    from stem_fission.pipeline import StemSeparator
    name = "v1-Small"
    weights = Path(torch.hub.get_dir()) / "checkpoints"  # Demucs の重みと同じ場所
    download(WEIGHTS_URL, [MODELS[name].encoder_weights, *MODELS[name].separator_weights.values()], weights)
    threading.Thread(target=watch_memory, daemon=True).start()
    save_memory()
    try:
        model = StemSeparator.from_pretrained(name, device="mps", dtype=torch.bfloat16, weights_dir=weights)
        separate(model, source, folder)
    except RuntimeError as e:
        if "out of memory" not in str(e).lower():
            raise
        sys.exit(NO_MEMORY)


if __name__ == "__main__":
    main(*sys.argv[1:])
