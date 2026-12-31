"""コードの推定とジョブのテスト。実行: .venv/bin/python -m unittest discover tests"""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np
import soundfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import chords  # noqa: E402
import separator  # noqa: E402

RATE = 44100
BEAT = 0.5
TONES = {suffix: tones for suffix, tones, _ in chords.QUALITIES}


def tone(midi, seconds):
    """倍音を含み、だんだん小さくなる音。"""
    t = np.arange(int(seconds * RATE)) / RATE
    f = 440 * 2 ** ((midi - 69) / 12)
    return sum(0.6 ** k * np.sin(2 * np.pi * f * (k + 1) * t) for k in range(6)) * np.exp(-t) * np.minimum(1, t * 200)


def play(progression, cents=0):
    """(ルート, 型, ベース音, 拍数) の並びを音にする。ルートがNoneなら無音。"""
    harmony, bass = [], []
    for root, suffix, low, beats in progression:
        seconds = beats * BEAT
        if root is None:
            harmony.append(np.zeros(int(seconds * RATE)))
            bass.append(harmony[-1])
            continue
        harmony.append(sum(tone(55 + (root + step - 55) % 12 + cents / 100, seconds) for step in TONES[suffix]))
        bass.append(tone(33 + (low - 33) % 12 + cents / 100, seconds))
    count = sum(p[3] for p in progression)
    beats = [i * BEAT for i in range(count)]
    noise = np.random.default_rng(1).normal(0, 0.01, int(count * BEAT * RATE))
    return np.concatenate(harmony) + noise, np.concatenate(bass), beats, beats[::4]


def names(result):
    return [c and (c["root"], c["suffix"], c["bass"]) for c in result["chords"]]


def expected(progression):
    return [None if root is None else (root, suffix, None if low == root else low)
            for root, suffix, low, beats in progression for _ in range(beats)]


class EstimateTest(unittest.TestCase):
    def check(self, progression, **options):
        harmony, bass, beats, downbeats = play(progression, **options)
        result = chords.estimate(harmony, bass, RATE, beats, downbeats)
        self.assertEqual(names(result), expected(progression))
        return result

    def test_every_quality_and_root(self):
        for suffix in TONES:
            with self.subTest(suffix=suffix):
                self.check([(root, suffix, root, 4) for root in (0, 5, 10, 3, 8, 1, 6, 11, 4, 9, 2, 7)])

    def test_key_and_changes_within_bar(self):
        result = self.check([(0, "", 0, 4), (9, "m", 9, 4), (5, "", 5, 2), (7, "7", 7, 2), (0, "", 0, 4)])
        self.assertEqual(result["key"], {"root": 0, "minor": False})

    def test_slash(self):
        self.check([(0, "", 0, 4), (0, "", 4, 4), (5, "", 5, 4), (5, "", 7, 4)])

    def test_silence_is_no_chord(self):
        self.check([(0, "", 0, 4), (None, "", None, 4), (7, "", 7, 4)])

    def test_detuned(self):
        self.check([(0, "", 0, 4), (9, "m7", 9, 4), (2, "m7", 2, 4), (7, "7", 7, 4)], cents=35)

    def test_without_bass(self):
        harmony, _, beats, downbeats = play([(0, "", 0, 4), (9, "m", 9, 4)])
        result = chords.estimate(harmony, None, RATE, beats, downbeats)
        self.assertEqual(names(result), [(0, "", None)] * 4 + [(9, "m", None)] * 4)


SONG_ID = "song00000001"


class JobTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original, separator.LIBRARY = separator.LIBRARY, Path(self.tmp.name)
        self.folder = separator.LIBRARY / SONG_ID
        (self.folder / "stems").mkdir(parents=True)
        harmony, bass, beats, downbeats = play([(0, "", 0, 4), (9, "m", 9, 4)])
        soundfile.write(self.folder / "stems" / "other.flac", harmony / 10, RATE)
        soundfile.write(self.folder / "stems" / "bass.flac", bass / 10, RATE)
        (self.folder / "beats.json").write_text(json.dumps({"beats": beats, "downbeats": downbeats}))

    def tearDown(self):
        separator.LIBRARY = self.original
        self.tmp.cleanup()

    def open(self, **meta):
        """コード機能の追加前に保存された曲として読み込む。"""
        song = {"id": SONG_ID, "title": "テスト", "model": "htdemucs", "source": "source.mp3", "created": 1,
                "stems": ["bass", "other"], "status": "done", "progress": 100, "error": None, "beats": "done", **meta}
        (self.folder / "meta.json").write_text(json.dumps(song))
        return self.wait(separator.Library())

    def wait(self, library):
        for _ in range(400):
            # 保存まで終えてから次へ進む（片付けたフォルダに書き込ませない）
            if library.list()[0]["chords"] in ("done", "error") and library.running_id is None:
                return library
            time.sleep(0.05)
        self.fail("コードの解析が終わりません")

    def test_old_song_is_analyzed(self):
        library = self.open()
        self.assertEqual(names(library.chords(SONG_ID)), [(0, "", None)] * 4 + [(9, "m", None)] * 4)

    def test_interrupted_job_resumes(self):
        self.assertIsNotNone(self.open(chords="queued").chords(SONG_ID))

    def test_failure_and_retry(self):
        other = self.folder / "stems" / "other.flac"
        audio = other.read_bytes()
        other.write_bytes(b"broken")
        library = self.open()
        self.assertEqual(library.list()[0]["chords"], "error")
        self.assertIsNone(library.chords(SONG_ID))
        other.write_bytes(audio)
        self.assertTrue(library.analyze_chords(SONG_ID))
        self.assertIsNotNone(self.wait(library).chords(SONG_ID))

    def test_edit_survives_restart_and_resets(self):
        library = self.open()
        chord = {"root": 2, "suffix": "7", "bass": 6}
        self.assertTrue(library.edit_chords(SONG_ID, 2, 3, chord))
        self.assertTrue(library.edit_chords(SONG_ID, 4, 4, None))
        library = self.open(chords="done")
        data = library.chords(SONG_ID)
        self.assertEqual(names(data)[1:6], [(0, "", None), (2, "7", 6), (2, "7", 6), None, (9, "m", None)])
        self.assertEqual(data["edited"], [2, 3, 4])
        library.edit_chords(SONG_ID, 0, 7, reset=True)
        self.assertEqual(names(library.chords(SONG_ID)), [(0, "", None)] * 4 + [(9, "m", None)] * 4)

    def test_key_edit_survives_restart_and_resets(self):
        library = self.open()
        estimated = library.chords(SONG_ID)["key"]
        self.assertFalse(library.chords(SONG_ID)["key_edited"])
        self.assertTrue(library.edit_key(SONG_ID, {"root": 9, "minor": True}))
        library = self.open(chords="done")
        data = library.chords(SONG_ID)
        self.assertEqual((data["key"], data["key_edited"]), ({"root": 9, "minor": True}, True))
        self.assertTrue(library.edit_key(SONG_ID))
        data = library.chords(SONG_ID)
        self.assertEqual((data["key"], data["key_edited"]), (estimated, False))
        self.assertTrue(library.edit_key(SONG_ID), "直していない曲を戻しても、何も起きない")

    def test_key_of_old_or_broken_files(self):
        library = self.open()
        path = self.folder / "chords.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        estimated = data["key"]
        for broken in ("{", "[]", '{"root": 12, "minor": false}', '{"root": 0}', '{"root": true, "minor": false}'):
            (self.folder / "key_edit.json").write_text(broken, encoding="utf-8")
            result = library.chords(SONG_ID)
            self.assertEqual((result["key"], result["key_edited"]), (estimated, False), broken)
        (self.folder / "key_edit.json").unlink()
        for old in ({**data, "key": None}, {"chords": data["chords"]}):  # キーがわからない曲
            path.write_text(json.dumps(old), encoding="utf-8")
            result = library.chords(SONG_ID)
            self.assertEqual((result.get("key"), len(result["chords"])), (None, len(data["chords"])))
        for bad in ({"root": 12, "minor": False}, {"root": 0, "minor": 1}, {"root": 0}):
            with self.assertRaises(ValueError):
                library.edit_key(SONG_ID, bad)
        self.assertFalse(library.edit_key("unknown", {"root": 0, "minor": False}))

    def test_invalid_edit(self):
        library = self.open()
        good = {"root": 0, "suffix": "", "bass": None}
        for first, last, chord in ((0, 8, good), (3, 2, good), (-1, 0, good), (0, 0, {**good, "root": 12}),
                                   (0, 0, {**good, "suffix": "<b>"})):
            with self.assertRaises(ValueError):
                library.edit_chords(SONG_ID, first, last, chord)
        self.assertFalse(library.edit_chords("unknown", 0, 0, good))


if __name__ == "__main__":
    unittest.main()
