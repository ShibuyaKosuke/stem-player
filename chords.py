"""ステムから拍ごとのコードを推定し、JSONに書き出す。

使い方: python chords.py <stemsフォルダ> <拍のJSON> <出力JSON>

コードは { root, suffix, bass }（rootとbassはCを0とする音の番号。bassは分数コードのときだけ）で、
コードなしはnull。拍と同じ順に並べる。
"""
import json
import sys
from pathlib import Path

import numpy as np
import soundfile

HOP = 4096
# (表記, 構成音, 型ごとの補正)。音の多い型は偶然でも合いやすいので、少し不利にする
QUALITIES = [
    ("", (0, 4, 7), 0.0),
    ("m", (0, 3, 7), 0.0),
    ("7", (0, 4, 7, 10), -0.03),
    ("maj7", (0, 4, 7, 11), -0.03),
    ("m7", (0, 3, 7, 10), -0.03),
    ("m7♭5", (0, 3, 6, 10), -0.07),
    ("dim", (0, 3, 6), -0.17),
    ("sus4", (0, 5, 7), -0.06),
]
BASS_WEIGHT = 0.4       # ベースがルートを弾いていることの重み
NO_CHORD = 0.25         # どの型にもこの程度しか合わなければ、コードなしとみなす
CHANGE = 0.45           # コードが変わることの不利。1拍だけの揺れをならす
CHANGE_AT_BAR = 0.15    # 小節頭では変わりやすい
MAJOR_KEY = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR_KEY = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def load(files):
    """ステムを足し合わせてモノラルにする。"""
    mix, rate = None, 44100
    for file in files:
        audio, rate = soundfile.read(file, dtype="float32", always_2d=True)
        audio = audio.mean(axis=1)
        mix = audio if mix is None else mix[:len(audio)] + audio[:len(mix)]
    return mix, rate


def spectrum(audio, rate, window):
    """フレームごとの振幅スペクトル。i番目のフレームの中心は i * HOP サンプル。"""
    padded = np.pad(audio, window // 2)
    frames = np.lib.stride_tricks.sliding_window_view(padded, window)[::HOP]
    shape, size = np.hanning(window).astype(np.float32), 32768
    parts = [np.abs(np.fft.rfft(frames[i:i + 256] * shape, size)).astype(np.float32)[:, :size // 8]
             for i in range(0, len(frames), 256)]
    return np.concatenate(parts), np.arange(size // 8) * rate / size


def tuning(spec, freqs):
    """A=440Hzからのずれ（半音単位、-0.5〜0.5）。"""
    use = (freqs > 200) & (freqs < 2000)
    total = spec[:, use].sum(axis=0)
    peak = np.r_[False, (total[1:-1] > total[:-2]) & (total[1:-1] > total[2:]), False]
    if not peak.any():
        return 0.0
    pitch = 69 + 12 * np.log2(freqs[use][peak] / 440)
    return float(np.angle(np.sum(total[peak] * np.exp(2j * np.pi * pitch))) / (2 * np.pi))


def notes(spec, freqs, low, high, shift):
    """音の高さ（MIDI番号low〜high）ごとの強さ。倍音として説明できる分は差し引く。"""
    out = np.zeros((len(spec), high - low + 1), np.float32)
    for i, midi in enumerate(range(low, high + 1)):
        center = 440 * 2 ** ((midi - 69 + shift) / 12)
        near = np.abs(12 * np.log2(np.maximum(freqs, 1) / center)) < 0.4
        if near.any():
            out[:, i] = spec[:, near].max(axis=1)
    clean = out.copy()
    for step, share in ((12, 0.4), (19, 0.35), (24, 0.2), (28, 0.2)):
        clean[:, step:] -= share * out[:, :-step]
    return np.maximum(clean, 0)


def fold(values, low):
    """オクターブの違いをまとめて12音にする。"""
    out = np.zeros((len(values), 12), np.float32)
    for i in range(values.shape[1]):
        out[:, (low + i) % 12] += values[:, i]
    return out


def per_beat(values, beats, rate):
    """拍ごとの平均。前の拍の響きが混ざらないよう、拍の頭は少し除く。"""
    ends = np.r_[beats[1:], beats[-1] + np.median(np.diff(beats))]
    rows = []
    for start, end in zip(beats, ends):
        a = int(np.ceil((start + 0.06) * rate / HOP))
        b = max(a + 1, int(end * rate / HOP))
        part = values[a:b]
        rows.append(part.mean(axis=0) if len(part) else np.zeros(values.shape[1]))
    return np.array(rows)


def unit(rows):
    return rows / np.maximum(np.linalg.norm(rows, axis=1, keepdims=True), 1e-9)


def templates():
    states, shapes = [], []
    for suffix, tones, bias in QUALITIES:
        for root in range(12):
            shape = np.zeros(12)
            shape[[(root + t) % 12 for t in tones]] = 1
            shape -= shape.mean()
            states.append((root, suffix, bias))
            shapes.append(shape / np.linalg.norm(shape))
    return states, np.array(shapes)


def smooth(scores, change):
    """合計点が最大になるコードの並びを選ぶ（ビタビ）。"""
    total, back = scores[0].copy(), np.zeros(scores.shape, int)
    for i in range(1, len(scores)):
        best = int(total.argmax())
        moved = total[best] - change[i]
        back[i] = np.where(total >= moved, np.arange(len(total)), best)
        total = np.maximum(total, moved) + scores[i]
    path = [int(total.argmax())]
    for i in range(len(scores) - 1, 0, -1):
        path.append(int(back[i][path[-1]]))
    return path[::-1]


def find_key(chroma):
    """曲全体のキー。{ root, minor }"""
    total = chroma.sum(axis=0)
    if total.std() < 1e-9:
        return None
    fits = [(np.corrcoef(total, np.roll(profile, root))[0, 1], root, minor)
            for minor, profile in ((False, MAJOR_KEY), (True, MINOR_KEY)) for root in range(12)]
    _, root, minor = max(fits)
    return {"root": root, "minor": minor}


def estimate(harmony, bass, rate, beats, downbeats):
    """harmonyは和音を弾く楽器、bassはベースの音（なければNone）。"""
    beats = np.asarray(beats, float)
    spec, freqs = spectrum(harmony, rate, 8192)
    shift = tuning(spec, freqs)
    strength = per_beat(notes(spec, freqs, 48, 88, shift), beats, rate)
    loud = strength.sum(axis=1)
    chroma = unit(np.sqrt(fold(strength, 48)))  # 平方根で、大きな音だけに引っ張られないようにする
    low = np.zeros_like(chroma)
    if bass is not None:
        spec, freqs = spectrum(bass, rate, 16384)
        low_strength = per_beat(notes(spec, freqs, 28, 60, shift), beats, rate)
        low_loud = low_strength.sum(axis=1)
        sounding = low_loud > 0.05 * np.percentile(low_loud, 90)
        low = fold(low_strength, 28)
        low = low / np.maximum(low.sum(axis=1, keepdims=True), 1e-9) * sounding[:, None]

    states, shapes = templates()
    roots = np.array([s[0] for s in states])
    centered = unit(chroma - chroma.mean(axis=1, keepdims=True))
    with np.errstate(all="ignore"):  # macOSのnumpyは、正しい行列積でも警告を出すことがある
        fit = centered @ shapes.T
    scores = fit + np.array([s[2] for s in states]) + BASS_WEIGHT * low[:, roots]
    silent = loud < 0.03 * np.percentile(loud, 90)
    scores[silent] = 0
    scores = np.c_[scores, np.where(silent, 1.0, NO_CHORD)]
    at_bar = np.array([np.abs(np.asarray(downbeats, float) - b).min(initial=9) < 0.05 for b in beats])
    path = smooth(scores, np.where(at_bar, CHANGE_AT_BAR, CHANGE))

    chords, i = [], 0
    while i < len(path):
        j = i
        while j < len(path) and path[j] == path[i]:
            j += 1
        if path[i] == len(states):
            chords += [None] * (j - i)
        else:
            root, suffix, _ = states[path[i]]
            chords += [{"root": root, "suffix": suffix, "bass": b} for b in slash(low[i:j], at_bar[i:j], root)]
        i = j
    return {"key": find_key(chroma), "chords": chords}


def slash(low, at_bar, root):
    """同じコードが続く間の、小節ごとの低音。ルートと違う音が鳴り続けているときだけ返す。"""
    out, starts = [], [0, *[i for i in range(1, len(low)) if at_bar[i]], len(low)]
    for a, b in zip(starts, starts[1:]):
        mean = low[a:b].mean(axis=0)
        note = int(mean.argmax())
        # 1拍だけの経過音は分数コードにしない
        steady = b - a >= 2 and (low[a:b].argmax(axis=1) == note).mean() >= 0.75
        out += [note if note != root and steady and mean[note] > 0.5 and mean[root] < 0.15 else None] * (b - a)
    return out


def main(stems, beats_file, output):
    data = json.loads(Path(beats_file).read_text(encoding="utf-8"))
    result = {"key": None, "chords": []}
    files = {p.stem: p for p in Path(stems).glob("*.flac")}
    harmony = [files[s] for s in ("guitar", "piano", "other") if s in files]
    if len(data["beats"]) >= 2 and harmony:
        audio, rate = load(harmony)
        bass = load([files["bass"]])[0] if "bass" in files else None
        result = estimate(audio, bass, rate, data["beats"], data["downbeats"])
    Path(output).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:])
