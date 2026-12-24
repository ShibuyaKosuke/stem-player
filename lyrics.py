"""ボーカルのステムから歌詞を書き起こし、JSONに書き出す（Whisper、Mac内で処理）。

使い方: python lyrics.py <ボーカルのFLAC> <出力JSON>
進捗は「progress 数字」の行で標準出力に出す。
"""
import contextlib
import hashlib
import json
import os
import sys
from pathlib import Path

# モデルのダウンロードの速さなどを Hugging Face に送らない。huggingface_hub が読み込まれるときに見るので、import より前に決める
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"  # 進捗の表示が、エラーの説明に混ざらないようにする

from faster_whisper import WhisperModel  # noqa: E402
from huggingface_hub import get_cached_repo_tree, snapshot_download  # noqa: E402
from huggingface_hub.errors import CachedRepoTreeNotFoundError, LocalEntryNotFoundError  # noqa: E402

from tab import load_onnxruntime  # noqa: E402

# 精度と速さの釣り合いがよい（faster-whisper の "large-v3-turbo"）。初回に約1.6GBをダウンロードする
MODEL = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
FILES = ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"]  # faster-whisper が使うもの


def load_model(name=MODEL):
    """Whisper のモデルを読み込む。保存済みなら Hugging Face に接続せず、ないとき・足りないとき・壊れているときだけ取ってくる。

    faster-whisper に名前を渡すと、保存済みでも毎回、新しいものがないか確認に行くので、こちらで用意したフォルダを渡す。
    """
    broken = []
    try:
        folder = snapshot_download(name, allow_patterns=FILES, local_files_only=True)  # 足りなければエラーになる
        broken = broken_files(name, folder)
    except (LocalEntryNotFoundError, CachedRepoTreeNotFoundError):
        folder = None  # まだないか、途中まで。ファイルの一覧が残っていないときも、そろっているかわからないので確かめに行く
    if folder and not broken:
        try:
            return open_model(folder)
        except Exception:
            broken = broken_files(name, folder, thorough=True)
            if not broken:
                raise  # ファイルは正しい（メモリ不足など）。取り直しても直らない
    if broken:
        snapshot_download(name, allow_patterns=broken, force_download=True)
    return open_model(snapshot_download(name, allow_patterns=FILES))


def open_model(folder):
    # CTranslate2はMPSに対応しないためCPUで動かす。int8でも精度はほぼ落ちない
    return WhisperModel(folder, device="cpu", compute_type="int8")


def broken_files(name, folder, thorough=False):
    """保存済みのモデルのうち、ダウンロードしたときの一覧と合わないファイルの名前。

    大きいファイル（model.bin）の中身を調べるのは数秒かかるので、thorough のときだけ。ふだんは大きさだけを見る。
    """
    broken = []
    for info in get_cached_repo_tree(name):
        file = Path(folder, info.path)
        if not file.is_file():  # 使わないファイル（README など）は、取ってきていない
            continue
        if file.stat().st_size != info.size or ((thorough or info.size < 10_000_000) and info.blob_id not in git_ids(file)):
            broken.append(info.path)
    return broken


def git_ids(file):
    """ファイルの Git での ID。そのまま入っているときのものと、大きいファイル用の Git LFS（SHA-256 と大きさだけを書いた文）のもの。"""
    size = file.stat().st_size
    plain, sha256 = hashlib.sha1(b"blob %d\0" % size), hashlib.sha256()
    with file.open("rb") as f:
        while chunk := f.read(1 << 20):
            plain.update(chunk)
            sha256.update(chunk)
    return plain.hexdigest(), lfs_id(sha256.hexdigest(), size)


def lfs_id(sha256, size):
    pointer = f"version https://git-lfs.github.com/spec/v1\noid sha256:{sha256}\nsize {size}\n".encode()
    return hashlib.sha1(b"blob %d\0" % len(pointer) + pointer).hexdigest()


def main(vocals, output):
    # 間奏を見分けるところ（vad_filter）で、faster-whisper が ONNX Runtime を使う。先に、利用情報を送らない設定で読み込んでおく
    with contextlib.suppress(ImportError):  # 入っていなければ、faster-whisper のエラーに任せる
        load_onnxruntime()
    model = load_model()
    segments, info = model.transcribe(
        vocals,
        vad_filter=True,  # 間奏で、ない歌詞を作らないようにする
        condition_on_previous_text=False,  # 同じ行をくり返し出し続けるのを防ぐ
    )
    lines = []
    for segment in segments:
        text = segment.text.strip()
        if text:
            lines.append({"start": round(segment.start, 2), "end": round(segment.end, 2), "text": text})
        print(f"progress {min(99, int(segment.end / max(info.duration, 1) * 100))}", flush=True)
    Path(output).write_text(json.dumps({"language": info.language, "lines": lines}, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:])
