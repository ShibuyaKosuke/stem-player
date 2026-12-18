"""API と画面のテストで使う、分割済みの曲が入ったライブラリを作る（モデル不要）。

曲は 120BPM（0.5秒ごとの拍、4拍で1小節）、長さ 16秒。ステムは小さな音のサイン波。
拍・コード（C G Am F）・歌詞・ギターとベースのタブ譜・セットリストも用意する。
"""
import json
from pathlib import Path

import numpy as np
import soundfile

SECONDS = 16
SONGS = [("song00000001", "一曲目", "アーティストA"), ("song00000002", "二曲目", "アーティストB"),
         ("song00000003", "三曲目", "")]
STEMS = {"vocals": 440, "bass": 110, "guitar": 330, "drums": 220}
PROGRESSION = [(0, ""), (7, ""), (9, "m"), (5, "")]  # C G Am F（1小節ずつ）
LYRICS = [{"start": 1.0, "end": 3.0, "text": "一行目の歌詞"}, {"start": 4.0, "end": 6.5, "text": "二行目の歌詞"},
          {"start": 9.0, "end": 11.0, "text": "三行目は間奏のあと"}]


def write_stem(path, freq, seconds=SECONDS):
    t = np.arange(int(seconds * 44100)) / 44100
    tone = 0.1 * np.sin(2 * np.pi * freq * t)
    soundfile.write(path, np.stack([tone, tone], 1), 44100, subtype="PCM_16")


def guitar_notes():
    """1小節に1音ずつ、開放弦から順に。"""
    tuning = [40, 45, 50, 55, 59, 64]
    notes = []
    for bar in range(SECONDS // 2):
        string = 6 - bar % 6
        notes.append({"start": bar * 2.0, "end": bar * 2.0 + 1.0, "pitch": tuning[6 - string], "string": string, "fret": 0})
    return notes


def build(library):
    """library（フォルダ）に曲を3つ作る。"""
    library = Path(library)
    library.mkdir(parents=True, exist_ok=True)
    beats = [i * 0.5 for i in range(SECONDS * 2)]
    for n, (song_id, title, artist) in enumerate(SONGS):
        folder = library / song_id
        (folder / "stems").mkdir(parents=True)
        for stem, freq in STEMS.items():
            write_stem(folder / "stems" / f"{stem}.flac", freq)
        meta = {"id": song_id, "title": title, "artist": artist, "model": "htdemucs", "source": "source.mp3",
                "created": n + 1, "stems": list(STEMS), "status": "done", "progress": 100, "error": None,
                "beats": "done", "first_beat": None, "bar_scale": 1, "chords": "done",
                "lyrics": "done", "lyrics_progress": 100, "lyrics_error": None,
                "tab": "done", "tab_progress": 100, "tab_error": None, "bass_tab": None}
        (folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        (folder / "beats.json").write_text(json.dumps({"beats": beats, "downbeats": beats[::4]}))
        chords = [{"root": PROGRESSION[i // 4 % 4][0], "suffix": PROGRESSION[i // 4 % 4][1], "bass": None}
                  for i in range(len(beats))]
        (folder / "chords.json").write_text(json.dumps({"key": {"root": 0, "minor": False}, "chords": chords}))
        (folder / "lyrics.json").write_text(json.dumps({"language": "ja", "lines": LYRICS}, ensure_ascii=False),
                                            encoding="utf-8")
        notes = guitar_notes()
        (folder / "tab.json").write_text(json.dumps({
            "instrument": "guitar", "tuning": [40, 45, 50, 55, 59, 64], "tuning_name": "standard", "capo": 0,
            "detected": [{k: n[k] for k in ("start", "end", "pitch")} | {"amplitude": 0.8} for n in notes],
            "notes": notes}))
    (library / "setlists.json").write_text(json.dumps(
        [{"id": "live", "name": "ライブ", "songs": ["song00000003", "song00000001"]}], ensure_ascii=False),
        encoding="utf-8")
    return library
