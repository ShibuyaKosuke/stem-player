"""ボーカルのステムから歌詞を書き起こし、JSONに書き出す（Whisper、Mac内で処理）。

使い方: python lyrics.py <ボーカルのFLAC> <出力JSON>
進捗は「progress 数字」の行で標準出力に出す。
"""
import contextlib
import json
import sys
from pathlib import Path

from faster_whisper import WhisperModel

from tab import load_onnxruntime

# 精度と速さの釣り合いがよい。初回に約1.6GBをダウンロードする
MODEL = "large-v3-turbo"


def main(vocals, output):
    # 間奏を見分けるところ（vad_filter）で、faster-whisper が ONNX Runtime を使う。先に、利用情報を送らない設定で読み込んでおく
    with contextlib.suppress(ImportError):  # 入っていなければ、faster-whisper のエラーに任せる
        load_onnxruntime()
    # CTranslate2はMPSに対応しないためCPUで動かす。int8でも精度はほぼ落ちない
    model = WhisperModel(MODEL, device="cpu", compute_type="int8")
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
