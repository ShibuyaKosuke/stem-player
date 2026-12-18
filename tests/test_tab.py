"""タブ譜の採譜（tab.py）と、そのジョブのテスト。実行: python3 -m unittest discover tests

モデルを動かすテストは onnxruntime が入っているときだけ行う。
"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import separator  # noqa: E402
import tab  # noqa: E402

try:
    import onnxruntime  # noqa: F401
    HAS_MODEL = True
except ImportError:
    HAS_MODEL = False

RATE = 44100


def pluck(midi, seconds, seed=0):
    """Karplus-Strong法で、ギターの弦をはじいたような音を作る。"""
    rng = np.random.default_rng(seed + midi)
    period = int(RATE / (440 * 2 ** ((midi - 69) / 12)))
    buffer, out = rng.uniform(-1, 1, period), np.zeros(int(RATE * seconds))
    for i in range(len(out)):
        k = i % period
        out[i] = buffer[k]
        buffer[k] = 0.996 * 0.5 * (buffer[k] + buffer[(k + 1) % period])
    return out


def phrase(events, seconds):
    """[(秒, [MIDI番号])] の音を並べたモノラルの音。"""
    audio = np.zeros(int(RATE * seconds))
    for at, pitches in events:
        for pitch in pitches:
            sound = pluck(pitch, 1.4) * 0.25
            start = int(at * RATE)
            audio[start:start + len(sound)] += sound[:len(audio) - start]
    return audio


def note(start, pitch, amplitude=0.8):
    return {"start": start, "end": start + 0.4, "pitch": pitch, "amplitude": amplitude}


class FretTest(unittest.TestCase):
    def shapes(self, notes):
        return {n["pitch"]: (n["string"], n["fret"]) for n in tab.fret(notes)}

    def test_open_chord(self):
        # Cのコード（x32010）。開放弦を使う押さえ方を選ぶ
        shape = self.shapes([note(0, p) for p in (48, 52, 55, 60, 64)])
        self.assertEqual(shape, {48: (5, 3), 52: (4, 2), 55: (3, 0), 60: (2, 1), 64: (1, 0)})

    def test_lowest_note(self):
        self.assertEqual(self.shapes([note(0, 40)]), {40: (6, 0)})

    def test_melody_stays_in_position(self):
        # 速いフレーズは、手の位置をあまり動かさずに弾ける場所へ割り当てる
        notes = tab.fret([note(i * 0.15, p) for i, p in enumerate([69, 71, 72, 74, 76, 74, 72, 71])])
        fretted = [n["fret"] for n in notes if n["fret"]]
        self.assertLessEqual(max(fretted) - min(fretted), 4)

    def test_keeps_hand_position_for_later(self):
        # 64を開放弦で弾けば、手を19フレットに置いたまま86を弾ける。途中で手を下ろす経路より楽
        shape = self.shapes([note(i * 0.15, p) for i, p in enumerate([69, 64, 86])])
        self.assertEqual(shape[64], (1, 0))

    def test_unplayable_notes_are_dropped(self):
        # ギターより低い音は載せず、同時に7つ以上の音は弱いものから捨てる
        self.assertEqual(tab.fret([note(0, 30)]), [])
        chord = [note(0, p, amplitude=0.9 - k * 0.05) for k, p in enumerate((40, 45, 50, 55, 59, 64, 69))]
        result = tab.fret(chord)
        self.assertEqual(len(result), 6)
        self.assertNotIn(69, [n["pitch"] for n in result])
        self.assertEqual(len({n["string"] for n in result}), 6, "1本の弦に1音")

    def test_strings_keep_pitch_order(self):
        for n in tab.fret([note(0, p) for p in (43, 47, 50, 55, 59, 67)]):
            self.assertEqual(n["pitch"], tab.TUNING[6 - n["string"]] + n["fret"])
        result = sorted(tab.fret([note(0, p) for p in (43, 47, 50, 55, 59, 67)]), key=lambda n: n["pitch"])
        self.assertEqual([n["string"] for n in result], sorted([n["string"] for n in result], reverse=True))


class BassTest(unittest.TestCase):
    bass = tab.INSTRUMENTS["bass"]

    def shapes(self, notes):
        return [(n["pitch"], n["string"], n["fret"]) for n in tab.fret(notes, self.bass)]

    def test_open_strings(self):
        # 4弦がE1、1弦がG2
        self.assertEqual(self.shapes([note(0, 28), note(1, 33), note(2, 38), note(3, 43)]),
                         [(28, 4, 0), (33, 3, 0), (38, 2, 0), (43, 1, 0)])

    def test_one_note_at_a_time(self):
        self.assertEqual(self.shapes([note(0, 28, 0.6), note(0.01, 40, 0.9)]), [(40, 2, 2)])

    def test_range(self):
        # 4弦の開放（E1）より低い音と、1弦20フレット（D♯4）より高い音は載せない
        self.assertEqual(self.shapes([note(0, 27), note(1, 64)]), [])

    def test_overtones_are_dropped(self):
        # A1が鳴っている間に出た、1オクターブ上・1オクターブと5度上・2オクターブ上の音は倍音とみなす
        root = {"start": 0, "end": 1.0, "pitch": 33, "amplitude": 0.6}
        notes = [root] + [{"start": 0.01, "end": 0.5, "pitch": 33 + k, "amplitude": 0.9} for k in (12, 19, 24)]
        self.assertEqual(tab.without_overtones(notes), [root])
        later = {"start": 1.2, "end": 1.6, "pitch": 45, "amplitude": 0.9}  # 鳴り終わったあとは別の音
        self.assertEqual(tab.without_overtones([root, later]), [root, later])

    def test_new_note_wins_over_ringing_one(self):
        # 前の音（E1）の鳴り残りと新しい音（A1）が同時に検出されたら、新しい音を選ぶ
        notes = [note(0, 28), note(0.5, 28, 0.9), note(0.51, 33, 0.7)]
        self.assertEqual([n["pitch"] for n in tab.monophonic(notes)], [28, 33])


class DecodeTest(unittest.TestCase):
    def test_notes_from_activations(self):
        frames = 200
        note_map, onset_map = np.zeros((frames, 88)), np.zeros((frames, 88))
        for pitch, start, end in ((64, 20, 80), (67, 100, 160)):
            note_map[start:end, pitch - 21] = 0.9
            onset_map[start - 1:start + 2, pitch - 21] = [0.6, 0.95, 0.6]
        notes = sorted(tab.decode(note_map, onset_map))
        self.assertEqual([(a, b, p) for a, b, p, _ in notes], [(20, 80, 64), (100, 160, 67)])

    def test_flat_peak(self):
        # 発音の強さの頂上が2フレーム続いても、音を落とさない
        note_map, onset_map = np.zeros((100, 88)), np.zeros((100, 88))
        note_map[10:60, 43] = 0.9
        onset_map[9:13, 43] = [0.4, 0.98, 0.98, 0.5]
        self.assertEqual([(a, p) for a, _, p, _ in tab.decode(note_map, onset_map)], [(10, 64)])

    def test_short_notes_are_dropped(self):
        note_map, onset_map = np.zeros((100, 88)), np.zeros((100, 88))
        note_map[10:18, 43] = 0.9
        onset_map[9:12, 43] = [0.5, 0.9, 0.5]
        self.assertEqual(tab.decode(note_map, onset_map), [])

    def test_resample(self):
        t = np.arange(RATE) / RATE
        out = tab.resample(np.sin(2 * np.pi * 440 * t), RATE)
        self.assertEqual(len(out), tab.RATE)
        peak = np.argmax(np.abs(np.fft.rfft(out)))
        self.assertAlmostEqual(peak * tab.RATE / len(out), 440, delta=1)


@unittest.skipUnless(HAS_MODEL, "onnxruntime がないため")
class TranscribeTest(unittest.TestCase):
    def test_phrase(self):
        audio = phrase([(0.5, [64]), (1.2, [67]), (1.9, [69]), (2.8, [43, 47, 50, 55, 59, 67])], 5)
        result = tab.transcribe(tab.resample(audio, RATE))
        self.assertEqual((result["instrument"], result["tuning"]), ("guitar", [40, 45, 50, 55, 59, 64]))
        found = {(round(n["start"], 1), n["pitch"]) for n in result["notes"]}
        for expected in [(0.5, 64), (1.2, 67), (1.9, 69), (2.8, 43), (2.8, 47), (2.8, 55)]:
            self.assertIn(expected, found)
        for n in result["notes"]:
            self.assertEqual(n["pitch"], tab.TUNING[6 - n["string"]] + n["fret"])
            self.assertLess(n["start"], n["end"])


    def test_bass_line(self):
        audio = phrase([(0.5, [28]), (1.2, [31]), (1.9, [33]), (2.6, [38]), (3.3, [40])], 5)
        result = tab.transcribe(tab.resample(audio, RATE), name="bass")
        self.assertEqual((result["instrument"], result["tuning"]), ("bass", [28, 33, 38, 43]))
        found = [(round(n["start"], 1), n["pitch"], n["string"], n["fret"]) for n in result["notes"]]
        for expected in [(0.5, 28, 4, 0), (1.2, 31, 4, 3), (1.9, 33, 3, 0), (2.6, 38, 2, 0), (3.3, 40, 2, 2)]:
            self.assertIn(expected, found)
        self.assertFalse([n for n in result["notes"] if n["pitch"] > 45], "倍音を音として載せない")

    def test_covers_the_end(self):
        # 曲の最後まで採譜する（長さ×86フレームで切ると、30秒で約0.2秒、4分で約1.6秒欠ける）
        output = tab.activations(np.zeros(tab.RATE * 30, np.float32))
        times = tab.frame_times(len(output["note"]))
        self.assertGreater(times[-1], 29.95)
        self.assertLess(times[-1], 30)


class TuningTest(unittest.TestCase):
    """チューニングとカポ。"""
    def note(self, start, pitch, amplitude=0.8):
        return {"start": start, "end": start + 0.4, "pitch": pitch, "amplitude": amplitude}

    def test_tuned(self):
        self.assertEqual(tab.tuned("guitar")["tuning"], tab.GUITAR["tuning"], "既定はレギュラー・カポなし")
        capo = tab.tuned("guitar", "half_down", 2)
        self.assertEqual((capo["tuning"], capo["frets"]), ([41, 46, 51, 56, 60, 65], 20), "開放弦はカポの位置、フレットはカポから")
        self.assertEqual(len(tab.tuned("bass", "five")["tuning"]), 5)
        for bad in [("guitar", "nothing", 0), ("guitar", "standard", 13), ("guitar", "standard", -1),
                    ("guitar", "standard", 1.5), ("bass", "dadgad", 0), ("guitar", "standard", True)]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                tab.tuned(*bad)

    def test_presets(self):
        for name, tunings in tab.TUNINGS.items():
            self.assertIn("standard", tunings)
            self.assertEqual(tunings["standard"][1], tab.INSTRUMENTS[name]["tuning"])
            for key, (label, tuning) in tunings.items():
                self.assertEqual(tuning, sorted(tuning), f"{key} は低い弦から")
                self.assertTrue(label)

    def test_half_down(self):
        # E4 は、レギュラーなら1弦の開放、半音下げなら1弦の1フレット
        self.assertEqual(pick(tab.arrange([self.note(0, 64)])), [(1, 0)])
        self.assertEqual(pick(tab.arrange([self.note(0, 64)], "guitar", "half_down")), [(1, 1)])

    def test_drop_d(self):
        low_d = [self.note(0, 38)]
        self.assertEqual(tab.arrange(low_d), [], "レギュラーでは弾けない")
        self.assertEqual(pick(tab.arrange(low_d, "guitar", "drop_d")), [(6, 0)])
        # パワーコード（D A D）は、ドロップDなら6〜4弦の開放
        chord = [self.note(0, 38), self.note(0, 45), self.note(0, 50)]
        self.assertEqual(pick(tab.arrange(chord, "guitar", "drop_d")), [(4, 0), (5, 0), (6, 0)])

    def test_capo(self):
        # カポ2なら、F♯4 は1弦の「0」（カポの位置）。カポより低い音は弾けない
        self.assertEqual(pick(tab.arrange([self.note(0, 66)], "guitar", "standard", 2)), [(1, 0)])
        self.assertEqual(tab.arrange([self.note(0, 40)], "guitar", "standard", 2), [])
        self.assertEqual(pick(tab.arrange([self.note(0, 86)], "guitar", "standard", 2)), [(1, 20)], "22フレットはカポから20")
        self.assertEqual(tab.arrange([self.note(0, 87)], "guitar", "standard", 2), [], "22フレットより上は弾けない")

    def test_five_string_bass(self):
        low_b = [self.note(0, 23)]
        self.assertEqual(tab.arrange(low_b, "bass"), [])
        self.assertEqual(pick(tab.arrange(low_b, "bass", "five")), [(5, 0)])

    def test_bass_stays_monophonic(self):
        notes = [self.note(0, 28, 0.9), self.note(0, 40, 0.5)]  # 1オクターブ上の倍音
        self.assertEqual(pick(tab.arrange(notes, "bass", "half_down")), [(4, 1)])


def pick(notes):
    return [(n["string"], n["fret"]) for n in notes]


class TabJobTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.library = Path(self.tmp.name)
        self.original = separator.LIBRARY
        separator.LIBRARY = self.library

    def tearDown(self):
        separator.LIBRARY = self.original
        self.tmp.cleanup()

    def make_song(self, stems=("guitar", "bass"), **meta):
        import soundfile
        folder = self.library / "song00000001"
        (folder / "stems").mkdir(parents=True)
        for stem in stems:
            audio = phrase([(0.5, [64]), (1.2, [67])], 2.5) if stem == "guitar" else np.zeros(RATE)
            soundfile.write(folder / "stems" / f"{stem}.flac", np.stack([audio, audio], 1), RATE, subtype="PCM_16")
        song = {"id": "song00000001", "title": "テスト", "model": "htdemucs_6s", "source": "source.mp3",
                "created": 1, "stems": list(stems), "status": "done", "progress": 100, "error": None,
                "beats": "error", "first_beat": None, "bar_scale": 1, "chords": None, **meta}
        (folder / "meta.json").write_text(json.dumps(song, ensure_ascii=False))
        return folder

    def wait(self, lib):
        for _ in range(600):
            song = lib.list()[0]
            if song["tab"] in ("done", "error"):
                return song
            time.sleep(0.05)
        self.fail("採譜が終わりません")

    @unittest.skipUnless(HAS_MODEL, "onnxruntime がないため")
    def test_transcribe(self):
        self.make_song()
        lib = separator.Library()
        self.assertIsNone(lib.list()[0]["tab"], "以前の版の曲は未採譜として読み込む")
        self.assertTrue(lib.transcribe_tab("song00000001"))
        self.assertFalse(lib.transcribe_tab("song00000001"), "採譜中は重ねて予約できない")
        song = self.wait(lib)
        self.assertEqual((song["tab"], song["tab_progress"]), ("done", 100))
        data = json.loads(lib.tab_path("song00000001").read_text())
        found = {(round(n["start"], 1), n["pitch"]) for n in data["notes"]}
        self.assertTrue({(0.5, 64), (1.2, 67)} <= found, found)

    def test_failure(self):
        folder = self.make_song()
        (folder / "stems" / "guitar.flac").write_bytes(b"not audio")
        lib = separator.Library()
        lib.transcribe_tab("song00000001")
        song = self.wait(lib)
        self.assertEqual(song["tab"], "error")
        self.assertTrue(song["tab_error"])
        self.assertIsNone(lib.tab_path("song00000001"))

    @unittest.skipUnless(HAS_MODEL, "onnxruntime がないため")
    def test_retranscribe_keeps_tuning(self):
        self.make_song()
        lib = separator.Library()
        lib.transcribe_tab("song00000001")
        self.wait(lib)
        self.assertTrue(lib.retune_tab("song00000001", "guitar", "drop_d", 1))
        lib.transcribe_tab("song00000001")
        for _ in range(600):
            if lib.list()[0]["tab"] in ("done", "error"):
                break
            time.sleep(0.05)
        data = lib.tab("song00000001")
        self.assertEqual((data["tuning_name"], data["capo"]), ("drop_d", 1), "採譜し直しても、チューニングとカポを引き継ぐ")
        self.assertTrue(data["notes"])

    @unittest.skipUnless(HAS_MODEL, "onnxruntime がないため")
    def test_resume_after_restart(self):
        self.make_song(tab="processing", tab_progress=30)
        self.assertEqual(self.wait(separator.Library())["tab"], "done", "中断された採譜は起動時にやり直す")

    @unittest.skipUnless(HAS_MODEL, "onnxruntime がないため")
    def test_bass(self):
        self.make_song()
        lib = separator.Library()
        self.assertTrue(lib.transcribe_tab("song00000001", "bass"))
        for _ in range(600):
            song = lib.list()[0]
            if song["bass_tab"] in ("done", "error"):
                break
            time.sleep(0.05)
        self.assertEqual((song["bass_tab"], song["tab"]), ("done", None), "ギターとは別に採譜する")
        data = json.loads(lib.tab_path("song00000001", "bass").read_text())
        self.assertEqual(data["instrument"], "bass")
        self.assertIsNone(lib.tab_path("song00000001"))

    def test_needs_the_stem(self):
        self.make_song(stems=("bass",))
        lib = separator.Library()
        self.assertFalse(lib.transcribe_tab("song00000001"), "ギターのステムがなければ採譜できない")
        self.assertEqual(lib.list()[0]["bass_tab"], None)



class TabEditTest(unittest.TestCase):
    """手で直したタブ譜の保存。採譜の結果は直接書いて用意する（モデル不要）。"""
    NOTES = [{"start": 0.5, "end": 1.0, "pitch": 64, "amplitude": 0.8, "string": 1, "fret": 0},
             {"start": 1.2, "end": 1.6, "pitch": 67, "amplitude": 0.7, "string": 1, "fret": 3}]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.library = Path(self.tmp.name)
        self.original = separator.LIBRARY
        separator.LIBRARY = self.library
        folder = self.library / "song00000001"
        (folder / "stems").mkdir(parents=True)
        for stem in ("guitar", "bass"):
            (folder / "stems" / f"{stem}.flac").write_bytes(b"")
        song = {"id": "song00000001", "title": "テスト", "model": "htdemucs_6s", "source": "source.mp3",
                "created": 1, "stems": ["guitar", "bass"], "status": "done", "progress": 100, "error": None,
                "beats": "error", "first_beat": None, "bar_scale": 1, "chords": None,
                "tab": "done", "bass_tab": None}
        (folder / "meta.json").write_text(json.dumps(song, ensure_ascii=False))
        (folder / "tab.json").write_text(json.dumps(
            {"instrument": "guitar", "tuning": tab.GUITAR["tuning"], "notes": self.NOTES}))
        self.folder = folder
        self.lib = separator.Library()

    def tearDown(self):
        separator.LIBRARY = self.original
        self.tmp.cleanup()

    def test_unedited(self):
        data = self.lib.tab("song00000001")
        self.assertEqual((data["notes"], data["edited"]), (self.NOTES, False))
        self.assertIsNone(self.lib.tab("song00000001", "bass"), "採譜していない楽器はない")

    def test_edit_and_reset(self):
        notes = [dict(self.NOTES[0]),  # そのまま
                 {"start": 1.2, "end": 1.6, "string": 2, "fret": 8},  # 同じ音を2弦へ
                 {"start": 2.0, "end": 2.5, "string": 6, "fret": 3}]  # 足した音
        self.assertTrue(self.lib.edit_tab("song00000001", "guitar", list(reversed(notes))))
        data = self.lib.tab("song00000001")
        self.assertTrue(data["edited"])
        self.assertEqual([(n["start"], n["string"], n["fret"], n["pitch"]) for n in data["notes"]],
                         [(0.5, 1, 0, 64), (1.2, 2, 8, 67), (2.0, 6, 3, 43)], "時刻の順に並べ、音の高さを計算する")
        self.assertEqual([n.get("edited", False) for n in data["notes"]], [False, True, True], "変えた・足した音に印を付ける")
        self.assertEqual(json.loads((self.folder / "tab.json").read_text())["notes"], self.NOTES, "採譜の結果は残す")
        self.assertTrue(self.lib.reset_tab("song00000001"))
        self.assertEqual(self.lib.tab("song00000001")["notes"], self.NOTES)
        self.assertFalse((self.folder / "tab_edits.json").exists())

    def test_delete_all(self):
        self.assertTrue(self.lib.edit_tab("song00000001", "guitar", []))
        data = self.lib.tab("song00000001")
        self.assertEqual((data["notes"], data["edited"]), ([], True), "すべて消したことも保存する")

    def test_invalid(self):
        good = {"start": 1, "end": 2, "string": 1, "fret": 0}
        for bad in [{**good, "string": 7}, {**good, "string": 0}, {**good, "fret": 23}, {**good, "fret": -1},
                    {**good, "fret": 1.5}, {**good, "string": True}, {**good, "end": 1}, {**good, "start": -1},
                    {**good, "start": "x"}, {"start": 1, "end": 2, "string": 1}, "note", None]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.lib.edit_tab("song00000001", "guitar", [bad])
        with self.assertRaises(ValueError):
            self.lib.edit_tab("song00000001", "guitar", "notes")
        with self.assertRaises(ValueError):
            self.lib.edit_tab("song00000001", "guitar", [good] * (separator.MAX_TAB_NOTES + 1))
        self.assertFalse((self.folder / "tab_edits.json").exists(), "正しくない値は保存しない")

    def test_bass_range(self):
        (self.folder / "bass_tab.json").write_text(json.dumps(
            {"instrument": "bass", "tuning": tab.INSTRUMENTS["bass"]["tuning"], "notes": []}))
        meta = json.loads((self.folder / "meta.json").read_text())
        (self.folder / "meta.json").write_text(json.dumps({**meta, "bass_tab": "done"}))
        lib = separator.Library()
        with self.assertRaises(ValueError):
            lib.edit_tab("song00000001", "bass", [{"start": 1, "end": 2, "string": 5, "fret": 0}])
        with self.assertRaises(ValueError):
            lib.edit_tab("song00000001", "bass", [{"start": 1, "end": 2, "string": 1, "fret": 21}])
        self.assertTrue(lib.edit_tab("song00000001", "bass", [{"start": 1, "end": 2, "string": 4, "fret": 3}]))
        self.assertEqual(lib.tab("song00000001", "bass")["notes"][0]["pitch"], 31)
        self.assertFalse(lib.tab("song00000001")["edited"], "ギターは直していない")

    def test_frets_match_transcriber(self):
        self.assertEqual(separator.TAB_FRETS, {k: v["frets"] for k, v in tab.INSTRUMENTS.items()})

    def test_retune(self):
        self.lib.edit_tab("song00000001", "guitar", [])
        self.assertTrue(self.lib.retune_tab("song00000001", "guitar", "half_down", 0))
        data = self.lib.tab("song00000001")
        self.assertEqual((data["tuning_name"], data["capo"], data["tuning"]), ("half_down", 0, tab.TUNINGS["guitar"]["half_down"][1]))
        self.assertEqual([(n["pitch"], n["string"], n["fret"]) for n in data["notes"]], [(64, 1, 1), (67, 1, 4)],
                         "音の高さは変えず、割り当てだけやり直す")
        self.assertFalse(data["edited"], "手で直したタブ譜は捨てる")
        self.assertNotIn("detected", data, "聞き取った音の一覧は画面に送らない")
        self.assertEqual(self.lib.tab_setting("song00000001", "guitar"), ("half_down", 0), "採譜し直すときに引き継ぐ")
        # 以前の版の結果（detected も amplitude もない）からでも、元のチューニングに戻せる
        saved = json.loads((self.folder / "tab.json").read_text())
        self.assertEqual(len(saved["detected"]), 2)
        self.assertTrue(self.lib.retune_tab("song00000001", "guitar", "standard", 3))
        data = self.lib.tab("song00000001")
        self.assertEqual([(n["string"], n["fret"]) for n in data["notes"]], [(2, 2), (1, 0)])

    def test_retune_invalid(self):
        for args in [("guitar", "nothing", 0), ("guitar", "standard", 13), ("piano", "standard", 0), ("guitar", "standard", "2")]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.lib.retune_tab("song00000001", *args)
        self.assertFalse(self.lib.retune_tab("song00000001", "bass", "standard", 0), "採譜する前は変えられない")

    def test_old_result_defaults(self):
        data = self.lib.tab("song00000001")
        self.assertEqual((data["tuning_name"], data["capo"]), ("standard", 0), "以前の版はレギュラー・カポなし")
        self.assertEqual(self.lib.tab_setting("song00000001", "bass"), ("standard", 0), "採譜していなければ既定")

    def test_edit_with_capo(self):
        self.lib.retune_tab("song00000001", "guitar", "half_down", 2)
        with self.assertRaises(ValueError):
            self.lib.edit_tab("song00000001", "guitar", [{"start": 1, "end": 2, "string": 1, "fret": 21}])
        self.assertTrue(self.lib.edit_tab("song00000001", "guitar", [{"start": 1, "end": 2, "string": 1, "fret": 0}]))
        self.assertEqual(self.lib.tab("song00000001")["notes"][0]["pitch"], 63 + 2, "音の高さはカポのぶん上がる")

    def test_not_transcribed(self):
        self.assertFalse(self.lib.edit_tab("song00000001", "bass", []), "採譜する前は直せない")
        self.assertFalse(self.lib.reset_tab("song00000001", "bass"))

    def test_retranscribe_discards_edits(self):
        self.lib.edit_tab("song00000001", "guitar", [])
        (self.folder / "stems" / "guitar.flac").write_bytes(b"not audio")  # すぐ失敗する
        self.lib.transcribe_tab("song00000001")
        for _ in range(600):
            if self.lib.list()[0]["tab"] in ("done", "error"):
                break
            time.sleep(0.05)
        self.assertTrue((self.folder / "tab_edits.json").exists(), "採譜に失敗したときは、直したものを残す")


if __name__ == "__main__":
    unittest.main()
