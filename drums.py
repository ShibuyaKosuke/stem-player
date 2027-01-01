"""ドラムのステムから、打った音（時刻・楽器・強さ）を聞き取り、JSONに書き出す。MIDI の書き出しに使う。

使い方: python drums.py <ステムのFLAC> <出力JSON>
進捗は「progress 数字」の行で標準出力に出す。

モデル（models/drums）は、Google の E-GMD（CC BY 4.0）で学習したもの。10ミリ秒ごとに、楽器ごとの「打った瞬間らしさ」と強さを出す。

出力: { notes: [{ start, pitch, velocity }] }
pitch は MIDI のドラムの番号（36 キック、38 スネアなど）、velocity は 1〜127。
"""
import json
import sys
from pathlib import Path

import numpy as np

import tab

MODEL = Path(__file__).with_name("models") / "drums" / "drums.onnx"

# モデルの決まりごと（学習したときと同じにする）
RATE = 44100
HOP = 441                               # 10ミリ秒
WINDOW = 2048
BANDS = 80
LOW, HIGH = 30, 18000                   # 聞き取る帯域（Hz）
QUIET = 1.0                             # いちばん大きい音がこれより小さければ（約-45dB）、曲の中で小さいのではなく、もともと小さいとみなす
FAINT = -0.65                           # 打ったあたりの音がこれより小さければ（曲の大きい音より約50dB小さい）、音とみなさない
CHUNK, MARGIN = 6000, 200               # 1回にモデルへ渡すフレーム数（1分）と、前後に重ねるフレーム数


def mel_bank():
    """周波数を、耳の聞こえ方に近い間隔の80の帯域にまとめる重み。"""
    def mel(hz):
        return 2595 * np.log10(1 + hz / 700)
    hz = np.fft.rfftfreq(WINDOW, 1 / RATE)
    edges = 700 * (10 ** (np.linspace(mel(LOW), mel(HIGH), BANDS + 2) / 2595) - 1)
    bank = np.zeros((BANDS, len(hz)), np.float32)
    for i, (low, center, high) in enumerate(zip(edges, edges[1:], edges[2:])):
        weights = np.maximum(0, np.minimum((hz - low) / (center - low), (high - hz) / (high - center)))
        if weights.sum() == 0:
            weights[np.argmin(np.abs(hz - center))] = 1
        bank[i] = weights / weights.sum()
    return bank


def spectrum(audio, progress=lambda percent: None):
    """10ミリ秒ごとの、帯域ごとの強さ（対数）。"""
    bank, window = mel_bank().T, np.hanning(WINDOW + 1)[:-1].astype(np.float32)
    count = len(audio) // HOP + 1
    padded = np.pad(audio, (WINDOW // 2, WINDOW))
    out = np.zeros((count, BANDS), np.float32)
    for a in range(0, count, 2000):
        starts = np.arange(a, min(count, a + 2000)) * HOP
        frames = padded[starts[:, None] + np.arange(WINDOW)] * window
        out[a:a + len(starts)] = np.abs(np.fft.rfft(frames)) ** 2 @ bank
        progress(int(50 * (a + len(starts)) / count))
    return np.log10(out + 1e-10)


def relative(levels):
    """曲の中の大きい音を基準にした強さ。1 がその大きさ、-1 が無音（60dB 小さい音）。"""
    loud = max(QUIET, np.percentile(levels.max(axis=1), 98))
    return np.clip((levels - loud) / 3 + 1, -1, 1.5).astype(np.float32)


def activations(x, progress=lambda percent: None):
    """モデルを実行し、フレームごと・楽器ごとの（打った瞬間らしさ, 強さ）を返す。どちらも 0〜1。x は relative の結果。"""
    session = tab.load_onnxruntime().InferenceSession(str(MODEL), providers=["CPUExecutionProvider"])
    padded = np.pad(x, ((MARGIN, MARGIN), (0, 0)), constant_values=-1)  # 曲の前後は無音とする
    parts = []
    for a in range(0, len(x), CHUNK):
        out = session.run(None, {"levels": padded[None, a:a + CHUNK + 2 * MARGIN]})[0][0]
        parts.append(out[MARGIN:-MARGIN])
        progress(50 + int(45 * min(len(x), a + CHUNK) / len(x)))
    out = np.concatenate(parts)
    return out[:, :out.shape[1] // 2], out[:, out.shape[1] // 2:]


# モデルの出力の順の、楽器（MIDI の番号）と、打ったとみなす下限。下限は、学習に使っていない演奏でいちばん合う値
KINDS = [(36, 0.38), (38, 0.5), (42, 0.42), (46, 0.34),               # キック、スネア、閉じたハイハット、開いたハイハット
         (48, 0.34), (45, 0.54), (43, 0.7), (49, 0.58), (51, 0.58)]   # タム（高・中・低）、クラッシュ、ライド
NEAREST = 3                             # 同じ楽器の音は、これより近くに2つ置かない（フレーム）


def peaks(found, threshold):
    """打った瞬間らしさの山の位置（フレーム。小数）。"""
    around = np.pad(found, 1)
    tops = np.flatnonzero((found >= threshold) & (found > around[:-2]) & (found >= around[2:]))
    kept = []
    for at in tops:
        if not kept or at - kept[-1] >= NEAREST:
            kept.append(at)
        elif found[at] > found[kept[-1]]:
            kept[-1] = at
    out = []
    for at in kept:  # 左右の高さから、フレームの間の位置を求める
        before, top, after = around[at], around[at + 1], around[at + 2]
        bend = before - 2 * top + after
        out.append(float(at + (0.5 * (before - after) / bend if bend else 0)))
    return out


def transcribe(audio, progress=lambda percent: None):
    """モノラル・44.1kHz の音から、打った音を求める。"""
    if not len(audio):
        return {"notes": []}
    x = relative(spectrum(audio, progress))
    found, strength = activations(x, progress)
    notes, level = [], x.max(axis=1)
    for i, (pitch, threshold) in enumerate(KINDS):
        for at in peaks(found[:, i], threshold):
            if level[max(0, round(at) - 1):round(at) + 4].max() < FAINT:
                continue
            velocity = int(np.clip(round(float(strength[round(at), i]) * 127), 1, 127))
            notes.append({"start": max(0.0, round(at * HOP / RATE, 3)), "pitch": pitch, "velocity": velocity})
    return {"notes": sorted(notes, key=lambda n: (n["start"], n["pitch"]))}


def main(source, output):
    import soundfile
    audio, rate = soundfile.read(source, dtype="float32", always_2d=True)
    if rate != RATE:
        sys.exit(f"ドラムのステムが 44.1kHz ではありません（{rate}Hz）")

    def progress(percent):
        print(f"progress {percent}", flush=True)
    Path(output).write_text(json.dumps(transcribe(audio.mean(axis=1), progress)), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:])
