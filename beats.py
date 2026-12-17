"""ステムを足し合わせた音から拍と小節頭を検出し、JSONに書き出す。

使い方: python beats.py <stemsフォルダ> <出力JSON>
"""
import json
import sys
from pathlib import Path

import soundfile
from beat_this.inference import Audio2Beats


def main(stems, output):
    mix = 0
    for file in sorted(Path(stems).glob("*.flac")):
        audio, rate = soundfile.read(file, dtype="float32")
        mix = mix + audio
    # MPSより初回コンパイルの無いCPUの方が速い
    beats, downbeats = Audio2Beats(device="cpu")(mix, rate)
    Path(output).write_text(json.dumps({
        "beats": [round(float(t), 3) for t in beats],
        "downbeats": [round(float(t), 3) for t in downbeats],
    }), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:])
