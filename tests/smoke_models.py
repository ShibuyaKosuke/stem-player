"""実際のMac・Windowsで、学習済みのモデルを使ってアプリの処理を通しで動かす（main に入ったときに CI の「モデルの通し実行」で使う）。

短い合成音を曲として追加し、アプリと同じ流れで
分割（Demucs）→ 拍と小節（Beat This!）→ コード → ギター・ベースのタブ譜（Basic Pitch）・ドラム
を行い、結果ができることを確かめる。歌詞はWhisperの小さいモデル（tiny）で書き起こしが動くことだけ確かめる。

使い方: uv run python tests/smoke_models.py（初回はモデルをダウンロードする）
unittest の対象にしないよう、名前を test_ で始めていない。
"""
import io
import os
import platform
import re
import socket
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile

library_dir = tempfile.mkdtemp(prefix="stem-player-smoke-")
os.environ["STEM_PLAYER_LIBRARY"] = library_dir  # separatorを読み込む前に決める
# STEM_PLAYER_APP_DIR があれば、配布用のアプリの中のコードで動かす（packaging/build_app.sh で作ったもの）
sys.path.insert(0, os.environ.get("STEM_PLAYER_APP_DIR") or str(Path(__file__).resolve().parent.parent))

import separator  # noqa: E402
import updates  # noqa: E402

RATE = 44100


def song():
    """120BPMで、ドラム・ベース・ギターの和音らしい音が鳴る12秒の曲。"""
    t = np.arange(RATE * 12) / RATE
    beat = np.mod(t, 0.5)
    kick = np.sin(2 * np.pi * 60 * t) * np.exp(-beat * 30)
    hat = np.random.default_rng(0).normal(0, 1, len(t)) * np.exp(-np.mod(t + 0.25, 0.5) * 80) * 0.2
    roots = [40, 45, 43, 38]  # E A G D（2秒ずつ）
    root = np.array([roots[int(x // 2) % 4] for x in t])
    hz = 440 * 2 ** ((root - 69) / 12)
    bass = np.sin(2 * np.pi * np.cumsum(hz) / RATE) * np.exp(-beat * 4) * 0.5
    chord = sum(np.sign(np.sin(2 * np.pi * np.cumsum(hz * 2 ** (k / 12) * 2) / RATE)) for k in (0, 4, 7))
    guitar = chord * np.exp(-np.mod(t, 1.0) * 3) * 0.08
    mix = kick * 0.6 + hat + bass + guitar
    mix = mix / np.abs(mix).max() * 0.8
    buffer = io.BytesIO()
    soundfile.write(buffer, np.stack([mix, mix], 1).astype(np.float32), RATE, format="WAV")
    return buffer.getvalue()


def wait(lib, song_id, keys, limit=1800):
    start = time.time()
    last = None
    while time.time() - start < limit:
        item = next(s for s in lib.list() if s["id"] == song_id)
        state = {k: item.get(k) for k in keys}
        if state != last:
            print(f"  {int(time.time() - start):4d}秒 {state}", flush=True)
            last = state
        if item["status"] == "error":
            sys.exit(f"分割に失敗しました: {item['error']}")
        for k in keys:
            if item.get(k) == "error":
                sys.exit(f"{k} に失敗しました: {item.get(f'{k}_error')}")
        if all(item.get(k) == "done" for k in keys):
            return item
        time.sleep(2)
    sys.exit(f"時間内に終わりませんでした: {last}")


def check_updates():
    """配布用のアプリの中の Python で、自分の版がわかり、GitHub に（証明書の確認も含めて）つながるか。"""
    assert re.fullmatch(r"\d+\.\d+\.\d+", updates.version()), f"版がわかりません: {updates.version()!r}"
    print(f"版: {updates.version()}、公開中の最新: {updates.fetch_latest()}", flush=True)


def main():
    check_updates()
    import torch
    print(f"{platform.platform()} {platform.machine()}, torch {torch.__version__}, numpy {np.__version__}, "
          f"GPU: {separator.device() or 'なし（CPU）'}", flush=True)
    print(f"Python: {sys.executable}\nアプリのコード: {Path(separator.__file__).parent}", flush=True)
    lib = separator.Library()

    print("分割・拍・コード（6パート）", flush=True)
    data = song()
    created = lib.create("smoke.wav", "htdemucs_6s", io.BytesIO(data), len(data))
    item = wait(lib, created["id"], ["status", "beats", "chords"])
    print(f"  パート: {item['stems']}", flush=True)
    assert {"vocals", "drums", "bass", "guitar", "piano", "other"} <= set(item["stems"])
    beats = lib.beats_path(created["id"]).read_text()
    assert '"beats"' in beats, beats
    chords = lib.chords(created["id"])
    print(f"  コード: {len(chords['chords'])}拍ぶん", flush=True)

    if separator.BEST in separator.usable_models():
        print("分割（4パートの最高音質）", flush=True)
        best = lib.create("best.wav", separator.BEST, io.BytesIO(data), len(data))
        print(f"  パート: {wait(lib, best['id'], ['status'])['stems']}", flush=True)
    else:
        print("分割（4パートの最高音質）は、メモリが16GB以上の Mac ではないので飛ばします", flush=True)

    print("タブ譜（ギター・ベース）", flush=True)
    for instrument in ("guitar", "bass"):
        assert lib.transcribe_tab(created["id"], instrument)
    wait(lib, created["id"], ["tab", "bass_tab"])
    for instrument in ("guitar", "bass"):
        text = lib.tab_path(created["id"], instrument).read_text()
        print(f"  {instrument}: {text.count('fret')}音", flush=True)

    print("ドラム（0.5秒ごとにキックが鳴る）", flush=True)
    assert lib.transcribe_drums(created["id"])
    wait(lib, created["id"], ["drums"])
    hits = lib.drums(created["id"])["notes"]
    kicks = [n["start"] for n in hits if n["pitch"] == 36]
    print(f"  {len(hits)}音、キック {len(kicks)}音: {kicks}", flush=True)
    assert len([t for t in kicks if min(t % 0.5, 0.5 - t % 0.5) < 0.05]) >= 12, "分割したドラムから、キックの半分以上を聞き取れる"

    print("歌詞（Whisper tiny で、書き起こしが動くことと、2回目からは通信しないこと）", flush=True)
    import lyrics
    from hf_xet import XetConfig
    from huggingface_hub import HfApi
    assert XetConfig().get("telemetry.enabled") is False, "ダウンロードの性能情報を送る設定になっています"
    tiny = "Systran/faster-whisper-tiny"
    lyrics.load_model(tiny)
    connections = []

    def refuse(*args, **options):
        connections.append(args)
        raise OSError("通信しない")
    with mock.patch.object(socket, "getaddrinfo", refuse), mock.patch.object(socket.socket, "connect", refuse):
        model = lyrics.load_model(tiny)
    assert not connections, f"保存済みのモデルなのに、通信しようとしました: {connections}"
    folder = lyrics.snapshot_download(tiny, local_files_only=True, allow_patterns=lyrics.FILES)
    assert lyrics.broken_files(tiny, folder, thorough=True) == [], "正しいファイルを、壊れていると見分けました"
    # アプリで使う大きいモデルは、model.bin（1.6GB）のほかを取ってきて、一覧と合うことだけ確かめる
    # （合わないと、書き起こしのたびに取り直してしまう）
    folder = lyrics.snapshot_download(lyrics.MODEL, allow_patterns=[f for f in lyrics.FILES if f != "model.bin"])
    assert lyrics.broken_files(lyrics.MODEL, folder, thorough=True) == [], "大きいモデルのファイルが、一覧と合いません"
    info = HfApi().get_paths_info(lyrics.MODEL, "model.bin")[0]
    assert lyrics.lfs_id(info.lfs.sha256, info.size) == info.blob_id, "大きいモデルの model.bin が、一覧と合いません"
    print(f"  保存済みのモデルは通信なしで読み込めました。大きいモデルのファイル: {sorted(p.name for p in Path(folder).iterdir())}", flush=True)
    segments, info = model.transcribe(str(Path(library_dir) / created["id"] / "stems" / "vocals.flac"), vad_filter=True)
    print(f"  {len(list(segments))}行、言語の推定: {info.language}", flush=True)

    print("すべて動きました", flush=True)


if __name__ == "__main__":
    main()
