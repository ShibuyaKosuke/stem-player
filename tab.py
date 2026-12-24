"""ギターやベースのステムから音符を採譜し、弦とフレットに割り当てたタブ譜をJSONに書き出す。

使い方: python tab.py <ステムのFLAC> <出力JSON> [guitar|bass] [チューニング] [カポ]
（省略するとguitar、レギュラーチューニング、カポなし。チューニングは TUNINGS の名前）
進捗は「progress 数字」の行で標準出力に出す。

採譜には Basic Pitch（Spotify、Apache License 2.0）の学習済みモデルを使う（models/basic_pitch）。
音符の取り出し（decode）は Basic Pitch の note_creation.py を元に numpy だけで書き直したもの。

出力: { instrument, tuning: [各弦の開放弦の音（いちばん低い弦から。カポなし）], tuning_name, capo,
       detected: [{ start, end, pitch, amplitude }]（聞き取った音すべて。チューニングを変えたときに割り当て直す）,
       notes: [{ start, end, pitch, string, fret }] }
pitchはMIDI番号、stringは1（いちばん高い弦）〜弦の数（いちばん低い弦）、fretはカポからの数え方。
"""
import itertools
import json
import os
import sys
from pathlib import Path

import numpy as np

MODEL = Path(__file__).with_name("models") / "basic_pitch" / "nmp.onnx"

# Basic Pitch のモデルの決まりごと
RATE = 22050
HOP = 256
FPS = RATE // HOP                       # 86 フレーム/秒
WINDOW = RATE * 2 - HOP                 # 1回にモデルへ渡すサンプル数
WINDOW_FRAMES = FPS * 2                 # 1回の出力のフレーム数（172）
OVERLAP_FRAMES = 30                     # 隣り合う窓の重なり（フレーム）
MIDI_OFFSET = 21                        # 出力の0番はピアノの最低音（A0）
LOWEST, HIGHEST = 0, 87                 # 出力の音の番号の範囲

# 採譜の調整（Basic Pitch の既定値）
ONSET_THRESHOLD = 0.5
FRAME_THRESHOLD = 0.3
MIN_NOTE_FRAMES = 11                    # 約128ミリ秒より短い音は捨てる
ENERGY_TOLERANCE = 11

# 楽器。tuningはいちばん低い弦から。most_notesは同時に弾く音の最大数
INSTRUMENTS = {
    "guitar": {"tuning": [40, 45, 50, 55, 59, 64], "frets": 22, "most_notes": 6},  # E2 A2 D3 G3 B3 E4
    # ベースは単音が基本。1音ずつにし、倍音や鳴り残りを別の音として載せないようにする
    "bass": {"tuning": [28, 33, 38, 43], "frets": 20, "most_notes": 1},             # E1 A1 D2 G2
}
GUITAR = INSTRUMENTS["guitar"]
# 選べるチューニング（いちばん低い弦から）。名前: (表示名, 開放弦の音)
TUNINGS = {
    "guitar": {
        "standard": ("レギュラー", [40, 45, 50, 55, 59, 64]),
        "half_down": ("半音下げ", [39, 44, 49, 54, 58, 63]),
        "whole_down": ("全音下げ", [38, 43, 48, 53, 57, 62]),
        "drop_d": ("ドロップD", [38, 45, 50, 55, 59, 64]),
        "drop_c_sharp": ("ドロップC♯", [37, 44, 49, 54, 58, 63]),
        "drop_c": ("ドロップC", [36, 43, 48, 53, 57, 62]),
        "open_g": ("オープンG", [38, 43, 50, 55, 59, 62]),
        "open_d": ("オープンD", [38, 45, 50, 54, 57, 62]),
        "dadgad": ("DADGAD", [38, 45, 50, 55, 57, 62]),
    },
    "bass": {
        "standard": ("4弦 レギュラー", [28, 33, 38, 43]),
        "half_down": ("4弦 半音下げ", [27, 32, 37, 42]),
        "drop_d": ("4弦 ドロップD", [26, 33, 38, 43]),
        "five": ("5弦（B E A D G）", [23, 28, 33, 38, 43]),
    },
}
MAX_CAPO = 12
TUNING, FRETS = GUITAR["tuning"], GUITAR["frets"]
CHORD_GAP = 0.035                       # これより近い発音は同時に弾いたとみなす
MIN_AMPLITUDE = 0.35                    # これより弱い音はタブ譜に載せない（倍音や余韻の誤検出が多い）


# ---------- 採譜 ----------

def load(path):
    """モノラル・22.05kHzにして読み込む。"""
    import soundfile
    audio, rate = soundfile.read(path, dtype="float32", always_2d=True)
    return resample(audio.mean(axis=1), rate)


def resample(audio, rate):
    """FFTで周波数の範囲を切り詰めて、RATEに変換する。"""
    if rate == RATE or len(audio) == 0:
        return audio.astype(np.float32)
    length = int(round(len(audio) * RATE / rate))
    spectrum = np.fft.rfft(audio.astype(np.float64))
    keep = min(len(spectrum), length // 2 + 1)
    out = np.zeros(length // 2 + 1, complex)
    out[:keep] = spectrum[:keep]
    taper = max(1, keep // 20)  # 端をなだらかにして、急に切ったことによる鳴りを抑える
    out[keep - taper:keep] *= np.linspace(1, 0, taper)
    return (np.fft.irfft(out, length) * length / len(audio)).astype(np.float32)


def load_onnxruntime():
    """ONNX Runtime を、利用情報を Microsoft に送らない設定にして読み込む。

    配布されている ONNX Runtime は、初期設定で利用情報（OS・CPU・モデルの情報など）を送る。止め方は OS で違う。
    - Mac（と Linux）: 環境変数で止める。読み込んだときに見るので、import より前に決める
    - Windows: 環境変数は見ない。Windows の診断データの仕組みへの書き出しを、読み込んだあとに API で止める
    https://github.com/microsoft/onnxruntime/blob/v1.32.0/docs/Privacy.md
    """
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    import onnxruntime
    onnxruntime.disable_telemetry_events()
    return onnxruntime


def activations(audio, progress=lambda percent: None):
    """モデルを実行し、フレームごと・音ごとの { note, onset } の強さ（0〜1）を返す。"""
    session = load_onnxruntime().InferenceSession(str(MODEL), providers=["CPUExecutionProvider"])
    overlap = OVERLAP_FRAMES * HOP
    padded = np.concatenate([np.zeros(overlap // 2, np.float32), audio])
    starts = list(range(0, len(padded), WINDOW - overlap))
    outputs = {"note": [], "onset": []}
    for b in range(0, len(starts), 16):
        batch = np.zeros((len(starts[b:b + 16]), WINDOW, 1), np.float32)
        for k, start in enumerate(starts[b:b + 16]):
            part = padded[start:start + WINDOW]
            batch[k, :len(part), 0] = part
        note, onset = session.run(["StatefulPartitionedCall:1", "StatefulPartitionedCall:2"],
                                  {"serving_default_input_2:0": batch})
        outputs["note"].append(note)
        outputs["onset"].append(onset)
        progress(int(90 * min(len(starts), b + 16) / len(starts)))
    half = OVERLAP_FRAMES // 2
    out = {k: np.concatenate(v)[:, half:-half].reshape(-1, HIGHEST + 1) for k, v in outputs.items()}
    # 曲の長さまでのフレームを残す。本家のように「長さ×86」で切ると、86.13フレーム/秒との差で曲末が欠ける
    frames = int(np.sum(frame_times(len(out["note"])) < len(audio) / RATE))
    return {k: v[:frames] for k, v in out.items()}


def frame_times(count):
    """フレームの番号から秒へ。窓ごとのずれを補正する（Basic Pitch と同じ式）。"""
    index = np.arange(count)
    offset = HOP / RATE * (WINDOW_FRAMES - WINDOW / HOP) + 0.0018
    return index * HOP / RATE - offset * np.floor(index / WINDOW_FRAMES)


def decode(note, onset, low=LOWEST, high=HIGHEST):
    """モデルの出力から音符を取り出す。[(開始フレーム, 終了フレーム, 音の番号+MIDI_OFFSET, 強さ)]"""
    note, onset = note.astype(np.float64), onset.astype(np.float64)
    note[:, :low] = note[:, high + 1:] = 0
    onset[:, :low] = onset[:, high + 1:] = 0
    count = len(note)
    if count < 3:
        return []

    # 強さが急に増えたところも発音とみなす
    diffs = []
    for n in (1, 2):
        shifted = np.concatenate([np.zeros((n, note.shape[1])), note])
        diffs.append(shifted[n:] - shifted[:-n])
    rise = np.maximum(np.min(diffs, axis=0), 0)
    rise[:2] = 0
    if rise.max() > 0:
        rise = onset.max() * rise / rise.max()
    onset = np.maximum(onset, rise)

    # 発音の印がない音は拾わない。本家の melodia_trick（残った強さから音符を足す処理）は、
    # ギターでは余韻や倍音を余計な音として載せやすく、タブ譜が読みにくくなるので使わない。
    # 前後のフレームより強い発音だけを候補にし、後ろから順に音符にする。
    # 頂上が2フレーム続くと Basic Pitch はどちらも候補にせず音を落とすので、前側を候補にする
    peak = np.zeros_like(onset)
    is_peak = (onset[1:-1] > onset[:-2]) & (onset[1:-1] >= onset[2:])
    peak[1:-1][is_peak] = onset[1:-1][is_peak]
    times, pitches = np.where(peak >= ONSET_THRESHOLD)
    remaining = note.copy()
    notes = []
    for start, pitch in zip(times[::-1], pitches[::-1]):
        if start >= count - 1:
            continue
        i, quiet = start + 1, 0
        while i < count - 1 and quiet < ENERGY_TOLERANCE:
            quiet = quiet + 1 if remaining[i, pitch] < FRAME_THRESHOLD else 0
            i += 1
        i -= quiet
        if i - start <= MIN_NOTE_FRAMES:
            continue
        remaining[start:i, max(0, pitch - 1):pitch + 2] = 0
        notes.append((int(start), int(i), int(pitch) + MIDI_OFFSET, float(note[start:i, pitch].mean())))
    return notes


# ---------- 弦とフレットへの割り当て ----------

def fingerings(pitches, instrument=GUITAR):
    """同時に鳴る音（低い順）を、弦の順を保って別々の弦に割り当てる方法をすべて返す。
    各方法は [(弦の番号 0=いちばん低い弦〜, フレット)]。"""
    tuning, out = instrument["tuning"], []
    for strings in itertools.combinations(range(len(tuning)), len(pitches)):
        frets = [p - tuning[s] for p, s in zip(pitches, strings)]
        if all(0 <= f <= instrument["frets"] for f in frets):
            out.append(list(zip(strings, frets)))
    return out


REACH = 3                               # 人差し指の位置から、小指で届くフレットまで


def shape_cost(fingering):
    """押さえ方そのものの難しさ。指の広がりと、ハイポジションを嫌う。押さえるフレットの範囲も返す。"""
    frets = [f for _, f in fingering if f > 0]
    if not frets:
        return 0.0, None
    span = max(frets) - min(frets)
    cost = max(0, span - REACH) * 1.5 + (10 if span > 5 else 0) + 0.04 * np.mean(frets)
    return cost, (min(frets), max(frets))


def move(hand, frets, gap):
    """左手（人差し指のフレット）の移動。届く範囲なら動かさない。(難しさ, 移動後の位置) を返す。"""
    if frets is None:  # 開放弦だけなら手はそのまま
        return 0.0, hand
    low, high = frets
    if hand is None:
        return 0.0, low
    if hand - 1 <= low and high <= hand + REACH:  # 人差し指の1つ下は、指を伸ばせば届く
        return 0.0, hand
    after = low if low < hand - 1 else max(low, high - REACH)
    return (1 + 0.3 * abs(after - hand)) * (0.5 if gap > 1.0 else 1.0), after


def chords_of(notes):
    """ほぼ同時に始まる音をまとめる。"""
    groups = []
    for n in sorted(notes, key=lambda n: n["start"]):
        if groups and n["start"] - groups[-1][0]["start"] < CHORD_GAP:
            groups[-1].append(n)
        else:
            groups.append([n])
    return groups


def playable(group, instrument=GUITAR):
    """弾ける形になるまで、弱い音から捨てる。音の低い順に並べて、割り当て方の一覧とともに返す。"""
    group = sorted(group, key=lambda n: -n["amplitude"])[:instrument["most_notes"]]
    while group:
        ordered = sorted(group, key=lambda n: n["pitch"])
        if (len({n["pitch"] for n in ordered}) == len(ordered)
                and (options := fingerings([n["pitch"] for n in ordered], instrument))):
            return ordered, options
        group = group[:-1]
    return [], []


def fret(notes, instrument=GUITAR):
    """音符（{start, end, pitch, amplitude}）に弦とフレットを割り当てる。
    左手の移動が少なく押さえやすい並びを、全体で選ぶ（ビタビ）。
    後の移動の難しさは手の位置で変わるので、(押さえ方, 手の位置) ごとに最善の経路を残す。"""
    groups = [g for g in (playable(g, instrument) for g in chords_of(notes)) if g[0]]
    if not groups:
        return []
    # 各段: { (押さえ方の番号, 手の位置): (ここまでの合計, 1つ前の段の状態) }
    table = []
    for k, (group, options) in enumerate(groups):
        gap = group[0]["start"] - groups[k - 1][0][0]["start"] if k else 0
        shapes = [shape_cost(option) for option in options]
        previous = table[-1] if table else {None: (0.0, None)}
        row = {}
        for state, (total, _) in previous.items():
            hand = state[1] if state else None
            for i, (cost, frets) in enumerate(shapes):
                step, after = move(hand, frets, gap)
                value = total + step + cost
                if (i, after) not in row or value < row[(i, after)][0]:
                    row[(i, after)] = (value, state)
        table.append(row)
    state = min(table[-1], key=lambda s: table[-1][s][0])
    out = []
    for k in range(len(groups) - 1, -1, -1):
        group, options = groups[k]
        for n, (string, f) in zip(group, options[state[0]]):
            out.append({"start": n["start"], "end": n["end"], "pitch": n["pitch"],
                        "string": len(instrument["tuning"]) - string, "fret": f})
        state = table[k][state][1]
    return sorted(out, key=lambda n: (n["start"], n["string"]))


# ---------- 実行 ----------

OVERTONES = (12, 19, 24)                # 2・3・4倍音（1オクターブ、1オクターブと5度、2オクターブ上）


def without_overtones(notes):
    """低い音が鳴っている間に始まる、その倍音の高さの音を捨てる。ベースでは倍音を音として拾いやすい。"""
    def ghost(n):
        return any(n["pitch"] - m["pitch"] in OVERTONES and m["start"] - CHORD_GAP <= n["start"] < m["end"]
                   for m in notes)
    return [n for n in notes if not ghost(n)]


def monophonic(notes):
    """同時に始まる音から1つを選ぶ。前の音の鳴り残りより、新しく弾いた音（前と違う高さ）を優先する。"""
    out, last = [], None
    for group in chords_of(notes):
        fresh = [n for n in group if n["pitch"] != last] or group
        pick = max(fresh, key=lambda n: n["amplitude"])
        out.append(pick)
        last = pick["pitch"]
    return out


def tuned(name, tuning_name="standard", capo=0):
    """チューニングとカポを反映した楽器。開放弦はカポの位置の音、フレットはカポから数える。"""
    if tuning_name not in TUNINGS[name] or type(capo) is not int or not 0 <= capo <= MAX_CAPO:
        raise ValueError("チューニングかカポの値が正しくありません")
    base = INSTRUMENTS[name]
    return {**base, "tuning": [t + capo for t in TUNINGS[name][tuning_name][1]], "frets": base["frets"] - capo}


def arrange(detected, name="guitar", tuning_name="standard", capo=0):
    """聞き取った音を、そのチューニング・カポで弾ける範囲に絞り、弦とフレットに割り当てる。"""
    instrument = tuned(name, tuning_name, capo)
    tuning = instrument["tuning"]
    notes = [n for n in detected if tuning[0] <= n["pitch"] <= tuning[-1] + instrument["frets"]]
    if name == "bass":
        notes = monophonic(without_overtones(notes))
    return fret(notes, instrument)


def transcribe(audio, progress=lambda percent: None, name="guitar", tuning_name="standard", capo=0):
    tuned(name, tuning_name, capo)  # 値を先に確かめる
    # どのチューニングにしても割り当て直せるよう、選べるチューニングすべての音域で聞き取る
    frets = INSTRUMENTS[name]["frets"]
    low = min(t[0] for _, t in TUNINGS[name].values())
    high = max(t[-1] for _, t in TUNINGS[name].values()) + frets
    output = activations(audio, progress)
    times = frame_times(len(output["note"]))
    found = decode(output["note"], output["onset"], low - MIDI_OFFSET, high - MIDI_OFFSET)
    detected = [{"start": round(float(times[a]), 3), "end": round(float(times[min(b, len(times) - 1)]), 3),
                 "pitch": pitch, "amplitude": round(amplitude, 3)}
                for a, b, pitch, amplitude in found if amplitude >= MIN_AMPLITUDE]
    progress(95)
    return {"instrument": name, "tuning": TUNINGS[name][tuning_name][1], "tuning_name": tuning_name, "capo": capo,
            "detected": detected, "notes": arrange(detected, name, tuning_name, capo)}


def main(source, output, name="guitar", tuning_name="standard", capo="0"):
    if name not in INSTRUMENTS:
        sys.exit(f"不明な楽器です: {name}")

    def progress(percent):
        print(f"progress {percent}", flush=True)
    result = transcribe(load(source), progress, name, tuning_name, int(capo))
    Path(output).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:])
