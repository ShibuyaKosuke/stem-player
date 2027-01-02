"""ローカルサーバー（app.py）の API のテスト。テスト用のライブラリ（tests/fixture.py）でサーバーを立てて要求を送る。"""
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import separator  # noqa: E402

# app を読み込むと Library() を作るので、先に空の一時フォルダを使わせる（本物のライブラリに触れない）
_empty = Path(tempfile.mkdtemp())
separator.LIBRARY = _empty
os.environ["STEM_PLAYER_SETTINGS"] = str(_empty / "settings.json")
import app  # noqa: E402
import fixture  # noqa: E402

try:
    import av  # noqa: F401
except ImportError:
    av = None

SONG = "song00000001"


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.library.shutdown()
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.server.daemon_threads = True
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(_empty, ignore_errors=True)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.original = separator.LIBRARY
        separator.LIBRARY = fixture.build(self.tmp / "library")
        self.library = separator.Library()
        app.library = self.library

    def tearDown(self):
        separator.LIBRARY = self.original
        shutil.rmtree(self.tmp, ignore_errors=True)

    def request(self, method, path, body=None, headers=None, host="127.0.0.1"):
        """要求を送り、(状態コード, 本文, ヘッダー) を返す。本文は JSON なら読んだもの。"""
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=30)
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        headers = {"Host": f"{host}:{self.server.server_port}", **({"X-Stem-Player": "1"} if method == "POST" else {}),
                   **(headers or {})}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        data = response.read()
        connection.close()
        if response.getheader("Content-Type", "").startswith("application/json"):
            data = json.loads(data)
        return response.status, data, response

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, body=None, **options):
        return self.request("POST", path, body, **options)

    # ---- 安全のための確認 ----
    def test_other_sites_cannot_operate(self):
        status, _, _ = self.post(f"/api/songs/{SONG}/delete", headers={"X-Stem-Player": ""})
        self.assertEqual(status, 403, "画面からの要求の印がなければ、変更の要求を断る")
        status, _, _ = self.request("GET", "/api/songs", host="evil.example")
        self.assertEqual(status, 403, "別の名前で届いた要求は断る（DNS リバインディング対策）")
        self.assertTrue((separator.LIBRARY / SONG).exists())

    def test_pages(self):
        for path, kind in (("/", "text/html"), ("/app.js", "text/javascript"), ("/engine.js", "text/javascript"),
                           ("/render.js", "text/javascript"), ("/tabedit.js", "text/javascript"),
                           ("/chords.js", "text/javascript"), ("/bars.js", "text/javascript"), ("/style.css", "text/css")):
            with self.subTest(path=path):
                status, body, response = self.get(path)
                self.assertEqual((status, response.getheader("Content-Type").split(";")[0]), (200, kind))
                self.assertTrue(body)
        self.assertEqual(self.get("/separator.py")[0], 404, "画面のファイル以外は返さない")
        self.assertEqual(self.get("/../app.py")[0], 404)

    def test_scripts_in_page_are_served(self):
        """index.html と app.js が読み込むスクリプトは、すべて配る（足し忘れると画面が動かない）。"""
        import re
        page = (app.WEB / "index.html").read_text(encoding="utf-8") + (app.WEB / "app.js").read_text(encoding="utf-8")
        names = set(re.findall(r'<script src="([\w.]+\.js)"', page)) | set(re.findall(r"new Worker\('([\w.]+\.js)'\)", page))
        names |= set(re.findall(r"addModule\('([\w.]+\.js)'\)", page))
        self.assertGreaterEqual(len(names), 4)
        for name in names:
            self.assertEqual(self.get(f"/{name}")[0], 200, f"{name} を配っていません")
        worker = (app.WEB / "render.js").read_text(encoding="utf-8")
        for name in re.findall(r"importScripts\('([\w.]+\.js)'\)", worker):
            self.assertIn(f"/{name}", app.PAGES)

    # ---- 読み出し ----
    def test_read(self):
        status, songs, _ = self.get("/api/songs")
        self.assertEqual((status, sorted(s["id"] for s in songs)), (200, [s[0] for s in fixture.SONGS]))
        status, body, response = self.get(f"/api/songs/{SONG}/stems/vocals")
        self.assertEqual((status, response.getheader("Content-Type")), (200, "audio/flac"))
        self.assertTrue(body.startswith(b"fLaC"))
        self.assertEqual(self.get(f"/api/songs/{SONG}/stems/piano")[0], 404, "ないステム")
        self.assertEqual(self.get("/api/songs/nothing/stems/vocals")[0], 404, "ない曲")
        self.assertEqual(len(self.get(f"/api/songs/{SONG}/beats")[1]["beats"]), fixture.SECONDS * 2)
        self.assertEqual(self.get(f"/api/songs/{SONG}/chords")[1]["key"], {"root": 0, "minor": False})
        self.assertEqual(self.get(f"/api/songs/{SONG}/lyrics")[1]["lines"][0]["text"], "一行目の歌詞")
        self.assertEqual(self.get(f"/api/songs/{SONG}/tab")[1]["tuning_name"], "standard")
        self.assertEqual(self.get(f"/api/songs/{SONG}/bass-tab")[0], 404, "採譜していない")
        self.assertEqual(self.get(f"/api/songs/{SONG}/sections")[1], {"sections": []})
        self.assertEqual(self.get("/api/setlists")[1][0]["songs"], ["song00000003", SONG])
        tunings = self.get("/api/tunings")[1]
        self.assertEqual((tunings["max_capo"], tunings["tunings"]["guitar"][0]["id"]), (12, "standard"))
        settings = self.get("/api/settings")[1]
        self.assertEqual((settings["library"], settings["can_choose"]), (str(separator.LIBRARY), False))
        self.assertEqual(self.get("/api/nothing")[0], 404)

    # ---- 変更 ----
    def test_rename(self):
        self.assertEqual(self.post(f"/api/songs/{SONG}/rename", {"title": " 新しい名前 ", "artist": "誰か"})[0], 200)
        song = next(s for s in self.get("/api/songs")[1] if s["id"] == SONG)
        self.assertEqual((song["title"], song["artist"]), ("新しい名前", "誰か"))
        self.assertEqual(self.post(f"/api/songs/{SONG}/rename", {"title": ""})[0], 400)
        self.assertEqual(self.post(f"/api/songs/{SONG}/rename", b"{ broken")[0], 400, "JSON でない")
        self.assertEqual(self.post(f"/api/songs/{SONG}/rename", ["title"])[0], 400, "形が違う")
        self.assertEqual(self.post("/api/songs/nothing/rename", {"title": "x"})[0], 404)

    def test_body_size(self):
        status, body, _ = self.post(f"/api/songs/{SONG}/rename", b"")
        self.assertEqual(status, 400, "空の本文")
        self.assertIn("空", body["error"])

    def test_song_details_that_cannot_be_read_or_saved(self):
        path = separator.LIBRARY / SONG / "meta.json"
        good = path.read_text(encoding="utf-8")
        calls = (("rename", {"title": "新しい名前", "artist": ""}), ("adjust?scale=2", None),
                 ("stem-order", {"stems": list(fixture.STEMS)}))
        for action, body in calls:
            with self.subTest(action=action):
                path.write_text(good[:40], encoding="utf-8")  # 同期の途中
                status, data = self.post(f"/api/songs/{SONG}/{action}", body)[:2]
                self.assertEqual(status, 400)
                self.assertIn("meta.json", data["error"])
                self.assertEqual(path.read_text(encoding="utf-8"), good[:40], "上書きしない")
                path.write_text(good, encoding="utf-8")
                with mock.patch.object(self.library, "_write", side_effect=OSError(28, "No space left on device")):
                    status, data = self.post(f"/api/songs/{SONG}/{action}", body)[:2]
                self.assertEqual(status, 400)
                self.assertIn("No space left on device", data["error"])

    def test_adjust(self):
        self.assertEqual(self.post(f"/api/songs/{SONG}/adjust?first=1.5&scale=2")[0], 200)
        song = next(s for s in self.get("/api/songs")[1] if s["id"] == SONG)
        self.assertEqual((song["first_beat"], song["bar_scale"]), (1.5, 2))
        self.assertEqual(self.post(f"/api/songs/{SONG}/adjust?scale=1")[0], 200, "1小節目を自動に戻す")
        self.assertEqual(self.post(f"/api/songs/{SONG}/adjust?scale=3")[0], 400)
        self.assertEqual(self.post(f"/api/songs/{SONG}/adjust?first=x&scale=1")[0], 400)
        self.assertEqual(self.post(f"/api/songs/{SONG}/adjust")[0], 400)

    def test_key(self):
        path = f"/api/songs/{SONG}"
        self.assertEqual(self.post(f"{path}/key?mode=set&root=9&minor=1")[0], 200)
        chords = self.get(f"{path}/chords")[1]
        self.assertEqual((chords["key"], chords["key_edited"]), ({"root": 9, "minor": True}, True))
        for query in ("mode=other", "mode=set", "mode=set&root=12&minor=0", "mode=set&root=x&minor=0", ""):
            self.assertEqual(self.post(f"{path}/key?{query}")[0], 400, query)
        self.assertEqual(self.post(f"{path}/key?mode=reset")[0], 200)
        chords = self.get(f"{path}/chords")[1]
        self.assertEqual((chords["key"], chords["key_edited"]), ({"root": 0, "minor": False}, False))
        self.assertEqual(self.post("/api/songs/unknown/key?mode=reset")[0], 404)

    def test_chords(self):
        path = f"/api/songs/{SONG}/chords"
        self.assertEqual(self.post(f"{path}?mode=set&from=0&to=3&root=2&suffix=m7&bass=9")[0], 200)
        chords = self.get(path)[1]
        self.assertEqual(chords["chords"][0], {"root": 2, "suffix": "m7", "bass": 9})
        self.assertEqual(chords["edited"], [0, 1, 2, 3])
        self.assertEqual(self.post(f"{path}?mode=none&from=4&to=4")[0], 200)
        self.assertIsNone(self.get(path)[1]["chords"][4])
        self.assertEqual(self.post(f"{path}?mode=reset&from=0&to=4")[0], 200)
        self.assertEqual(self.get(path)[1]["edited"], [])
        for query in ("mode=other&from=0&to=0", "mode=set&from=0&to=0&root=12&suffix=", "mode=set&from=0&to=0&root=0&suffix=<b>",
                      "mode=none&from=5&to=1", "mode=none&from=0&to=9999", "mode=none"):
            with self.subTest(query=query):
                self.assertEqual(self.post(f"{path}?{query}")[0], 400)

    def test_lyrics(self):
        lines = [{"start": 1, "end": 2, "text": "直した歌詞"}]
        self.assertEqual(self.post(f"/api/songs/{SONG}/lyrics", {"lines": lines})[0], 200)
        data = self.get(f"/api/songs/{SONG}/lyrics")[1]
        self.assertEqual((data["lines"][0]["text"], data["edited"]), ("直した歌詞", True))
        self.assertEqual(self.post(f"/api/songs/{SONG}/lyrics", {"lines": [{"start": 2, "end": 1, "text": "x"}]})[0], 400)
        self.assertEqual(self.post(f"/api/songs/{SONG}/reset-lyrics")[0], 200)
        self.assertFalse(self.get(f"/api/songs/{SONG}/lyrics")[1]["edited"])

    def test_tab(self):
        notes = [{"start": 1, "end": 2, "string": 2, "fret": 3}]
        self.assertEqual(self.post(f"/api/songs/{SONG}/edit-tab", {"notes": notes})[0], 200)
        data = self.get(f"/api/songs/{SONG}/tab")[1]
        self.assertEqual((data["notes"][0]["pitch"], data["edited"]), (62, True))
        self.assertEqual(self.post(f"/api/songs/{SONG}/edit-tab", {"notes": [{**notes[0], "fret": 30}]})[0], 400)
        self.assertEqual(self.post(f"/api/songs/{SONG}/edit-bass-tab", {"notes": []})[0], 404, "採譜していない")
        self.assertEqual(self.post(f"/api/songs/{SONG}/reset-tab")[0], 200)
        self.assertFalse(self.get(f"/api/songs/{SONG}/tab")[1]["edited"])
        body = {"instrument": "guitar", "tuning": "drop_d", "capo": 2}
        self.assertEqual(self.post(f"/api/songs/{SONG}/tab-tuning", body)[0], 200)
        data = self.get(f"/api/songs/{SONG}/tab")[1]
        self.assertEqual((data["tuning_name"], data["capo"]), ("drop_d", 2))
        self.assertEqual(self.post(f"/api/songs/{SONG}/tab-tuning", {**body, "capo": 13})[0], 400)
        self.assertEqual(self.post(f"/api/songs/{SONG}/tab-tuning", {**body, "tuning": "nothing"})[0], 400)

    def test_sections(self):
        sections = [{"name": "サビ", "start": 8, "end": 12}, {"name": "イントロ", "start": 0, "end": 4}]
        self.assertEqual(self.post(f"/api/songs/{SONG}/sections", {"sections": sections})[0], 200)
        self.assertEqual([s["name"] for s in self.get(f"/api/songs/{SONG}/sections")[1]["sections"]], ["イントロ", "サビ"])
        self.assertEqual(self.post(f"/api/songs/{SONG}/sections", {"sections": [{"name": "", "start": 0, "end": 1}]})[0], 400)
        self.assertEqual(self.post("/api/songs/nothing/sections", {"sections": []})[0], 404)
        self.assertEqual(self.get("/api/songs/nothing/sections")[0], 404)

    def test_sections_that_cannot_be_read_or_saved(self):
        url, path = f"/api/songs/{SONG}/sections", separator.LIBRARY / SONG / "sections.json"
        path.write_text('[{"name": "サ', encoding="utf-8")  # 同期の途中
        status, data = self.get(url)[:2]
        self.assertEqual(status, 503)
        self.assertIn("sections.json", data["error"])
        status, data = self.post(url, {"sections": []})[:2]
        self.assertEqual(status, 400)
        self.assertIn("sections.json", data["error"])
        path.unlink()
        with mock.patch.object(self.library, "_write", side_effect=OSError(28, "No space left on device")):
            status, data = self.post(url, {"sections": []})[:2]
        self.assertEqual(status, 400)
        self.assertIn("No space left on device", data["error"], "保存できなかった理由を画面に出せる")

    def test_edited_on_another_computer(self):
        folder = separator.LIBRARY / SONG
        for path, edit, file, body, theirs in (
                ("lyrics", "lyrics", "lyrics_edits.json", {"lines": [{"start": 1, "end": 2, "text": "こちら"}]},
                 [{"start": 1, "end": 2, "text": "あちら"}]),
                ("tab", "edit-tab", "tab_edits.json", {"notes": [{"start": 1, "end": 2, "string": 2, "fret": 3}]}, [])):
            with self.subTest(path=path):
                url, save = f"/api/songs/{SONG}/{path}", f"/api/songs/{SONG}/{edit}"
                opened = self.get(url)[1]["revision"]
                (folder / file).write_text(json.dumps(theirs), encoding="utf-8")
                status, data = self.post(save, {**body, "revision": opened})[:2]
                self.assertEqual((status, data["revision"]), (409, self.get(url)[1]["revision"]))
                self.assertEqual(json.loads((folder / file).read_text(encoding="utf-8")), theirs, "上書きしない")
                self.assertEqual(self.post(save, {**body, "revision": data["revision"]})[0], 200, "確かめたあとは上書きできる")
                (folder / file).write_text("[{", encoding="utf-8")  # 同期の途中
                status, data = self.get(url)[:2]
                self.assertEqual(status, 503)
                self.assertIn(file, data["error"])
                self.assertEqual(self.post(save, {**body, "revision": opened})[0], 400)
                with mock.patch.object(self.library, "_write", side_effect=OSError(28, "No space left on device")):
                    (folder / file).unlink()
                    status, data = self.post(save, body)[:2]
                self.assertEqual(status, 400)
                self.assertIn("No space left on device", data["error"])

    def test_discarding_edits_from_another_computer(self):
        """画面に出ていない手直しが届いているときは、確かめるまで捨てない。"""
        folder = separator.LIBRARY / SONG
        cases = [("lyrics", "transcribe", {}, "lyrics_edits.json"), ("lyrics", "reset-lyrics", {}, "lyrics_edits.json"),
                 ("tab", "tab", {}, "tab_edits.json"), ("tab", "reset-tab", {}, "tab_edits.json"),
                 ("tab", "tab-tuning", {"instrument": "guitar", "tuning": "drop_d", "capo": 0}, "tab_edits.json")]
        theirs = json.dumps([{"start": 1, "end": 2, "text": "あちら", "string": 1, "fret": 3, "pitch": 67}])
        for path, action, body, file in cases:
            with self.subTest(action=action), mock.patch.object(self.library, "_enqueue"):
                opened = self.get(f"/api/songs/{SONG}/{path}")[1]["revision"]
                (folder / file).write_text(theirs, encoding="utf-8")
                seen = [{**body, "revision": opened}]
                if not action.startswith("reset-"):
                    seen.append(body or None)  # 画面に結果が出ていない
                for sent in seen:
                    status, data = self.post(f"/api/songs/{SONG}/{action}", sent)[:2]
                    self.assertEqual(status, 409)
                    self.assertEqual((folder / file).read_text(encoding="utf-8"), theirs, "消さない")
                self.assertEqual(self.post(f"/api/songs/{SONG}/{action}", {**body, "revision": data["revision"]})[0], 200,
                                 "確かめたあとは進める")
                (folder / file).unlink(missing_ok=True)
                self.library.songs[SONG][path] = "done"

    def test_mixer(self):
        path = f"/api/songs/{SONG}/mixer"
        self.assertEqual(self.get(path)[1], {"mixer": None}, "保存していなければ初期値で開く")
        good = {"rate": 0.75, "key": -2, "tracks": {"guitar": {"volume": 0.5, "pan": -0.3, "mute": True}}}
        self.assertEqual(self.post(path, good)[0], 200)
        self.assertEqual(self.get(path)[1], {"mixer": good})
        track = good["tracks"]["guitar"]
        for bad in ({**good, "rate": 2}, {**good, "key": 7}, {**good, "key": 1.5}, {**good, "tracks": []}, {"rate": 1}, [],
                    {**good, "tracks": {"guitar": {**track, "volume": 1.1}}}, {**good, "tracks": {"guitar": {**track, "pan": -2}}},
                    {**good, "tracks": {"guitar": {**track, "mute": 1}}}, {**good, "tracks": {"../x": track}}):
            with self.subTest(bad=bad):
                self.assertEqual(self.post(path, bad)[0], 400)
        self.assertEqual(self.get(path)[1], {"mixer": good}, "正しくない値では変えない")
        (separator.LIBRARY / SONG / "mixer.json").write_text("{", encoding="utf-8")
        data = self.get(path)[1]
        self.assertIsNone(data["mixer"], "読めなければ初期値で開く")
        self.assertIn("mixer.json", data["error"])
        self.assertEqual(self.post(path, {**good, "base": good})[0], 400, "上書きしない")
        self.assertEqual(self.get("/api/songs/nothing/mixer")[0], 404)
        self.assertEqual(self.post("/api/songs/nothing/mixer", good)[0], 404)

    def test_setlists(self):
        status, setlist, _ = self.post("/api/setlists", {"name": "新しいセットリスト"})
        self.assertEqual((status, setlist["songs"]), (201, []))
        self.assertEqual(self.post(f"/api/setlists/{setlist['id']}", {"songs": [SONG, "song00000002"]})[0], 200)
        self.assertEqual(self.post(f"/api/setlists/{setlist['id']}", {"name": "名前を変えた"})[0], 200)
        found = next(s for s in self.get("/api/setlists")[1] if s["id"] == setlist["id"])
        self.assertEqual((found["name"], found["songs"]), ("名前を変えた", [SONG, "song00000002"]))
        self.assertEqual(self.post(f"/api/setlists/{setlist['id']}", {"songs": ["nothing"]})[0], 400)
        self.assertEqual(self.post(f"/api/setlists/{setlist['id']}", {"songs": [SONG, SONG]})[0], 400, "同じ曲を2回")
        self.assertEqual(self.post("/api/setlists", {"name": ""})[0], 400)
        self.assertEqual(self.post(f"/api/setlists/{setlist['id']}/delete")[0], 200)
        self.assertEqual(self.post(f"/api/setlists/{setlist['id']}/delete")[0], 404)
        self.assertEqual(self.post("/api/setlists/nothing", {"name": "x"})[0], 404)

    def test_delete(self):
        self.assertEqual(self.post(f"/api/songs/{SONG}/delete")[0], 200)
        self.assertNotIn(SONG, [s["id"] for s in self.get("/api/songs")[1]])
        self.assertEqual(self.get("/api/setlists")[1][0]["songs"], ["song00000003"], "セットリストからも外す")
        self.assertEqual(self.post(f"/api/songs/{SONG}/delete")[0], 404)

    def test_reveal(self):
        with mock.patch.object(app, "reveal") as reveal:
            self.assertEqual(self.post(f"/api/songs/{SONG}/reveal")[0], 200)
        reveal.assert_called_once_with(separator.LIBRARY / SONG / "stems")
        self.assertEqual(self.post("/api/songs/nothing/reveal")[0], 404)

    def test_jobs_are_not_started_twice(self):
        writers = []  # 書く側を閉じるまで、採譜の子プロセスが終わらない

        class Running:
            def __init__(self, *args, **options):
                read, write = os.pipe()
                writers.append(write)
                self.stdout = os.fdopen(read, "r", encoding="utf-8")

            def wait(self):
                return 1

            def terminate(self):
                pass
        state = lambda: next(s for s in self.get("/api/songs")[1] if s["id"] == SONG)["bass_tab"]
        with mock.patch.object(separator, "start", Running):
            self.assertEqual(self.post(f"/api/songs/{SONG}/retry")[0], 404, "終わった曲は分割し直さない")
            self.assertEqual(self.post("/api/songs/nothing/transcribe")[0], 404)
            self.assertEqual(self.post(f"/api/songs/{SONG}/bass-tab")[0], 200, "ベースを採譜する")
            self.assertEqual(self.post(f"/api/songs/{SONG}/bass-tab")[0], 404, "採譜している間は重ねて予約しない")
            for _ in range(200):  # 子プロセスは、ジョブのスレッドがあとから始める
                if writers:
                    break
                threading.Event().wait(0.02)
            os.close(writers[0])
            for _ in range(200):
                if state() == "error":
                    break
                threading.Event().wait(0.02)
            self.assertEqual(state(), "error")
            self.assertEqual(self.post(f"/api/songs/{SONG}/bass-tab")[0], 200, "終わったら、また採譜できる")
            for _ in range(200):
                if len(writers) == 2:
                    break
                threading.Event().wait(0.02)
            os.close(writers[1])
            for _ in range(200):
                if state() == "error":
                    break
                threading.Event().wait(0.02)

    def test_upload_validation(self):
        self.assertEqual(self.post("/api/songs?name=a.wav&model=nothing", b"RIFF....")[0], 400)
        status, body, _ = self.post("/api/songs?name=a.m4p&model=htdemucs", b"....")
        self.assertEqual(status, 400)
        self.assertIn("著作権", body["error"])
        self.assertEqual(self.post("/api/songs?model=htdemucs", b"....")[0], 400, "名前がない")
        # 「最高音質」は、使えるパソコンでだけ選べる
        with mock.patch.object(separator, "best_unavailable", lambda: "メモリが16GB以上の Mac だけです"):
            self.assertEqual(self.get("/api/models")[1], {"models": ["htdemucs", "htdemucs_ft", "htdemucs_6s"]})
            status, body, _ = self.post("/api/songs?name=a.wav&model=stem_fission_small", b"....")
            self.assertEqual((status, body["error"]), (400, "メモリが16GB以上の Mac だけです"))
        with mock.patch.object(separator, "best_unavailable", lambda: None):
            self.assertIn("stem_fission_small", self.get("/api/models")[1]["models"])

    def test_menu(self):
        state = {"items": {"play": {"can": True, "on": False, "title": "再生"}}, "sections": []}
        self.assertEqual(self.post("/api/menu", state)[0], 404, "メニューバーがない（--serve）")
        menu = mock.Mock()
        with mock.patch.object(app, "menu", menu):
            self.assertEqual(self.post("/api/menu", state)[0], 200)
            menu.update.assert_called_once_with(state)
            menu.update.side_effect = KeyError("sections")
            self.assertEqual(self.post("/api/menu", {"items": {}})[0], 400)
            self.assertEqual(self.post("/api/window", {"action": "fullscreen"})[0], 200)
            menu.window_action.assert_called_once_with("fullscreen")
            menu.window_action.side_effect = ValueError("ない操作")
            self.assertEqual(self.post("/api/window", {"action": "fly"})[0], 400)
            self.assertEqual(self.post("/api/window", {})[0], 400, "操作の名前がない")
        self.assertEqual(self.post("/api/window", {"action": "fullscreen"})[0], 404, "メニューバーがない")
        self.assertRegex(app.version(), r"^\d+\.\d+\.\d+$")

    def test_add_folder(self):
        self.assertEqual(self.post("/api/folder/choose")[1], {"can_choose": False, "folder": None}, "ブラウザで選ぶ")
        folder = self.tmp / "曲集"
        for name in ("1.wav", "disc2/2.wav", ".hidden/3.wav", "disc2/.4.wav"):
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(b"RIFF....")
        (self.tmp / "外.wav").write_bytes(b"RIFF....")
        with mock.patch.object(app, "chosen_folder", None), mock.patch.object(app, "window", object()):
            add = {"path": "disc2/2.wav", "model": "htdemucs"}
            self.assertEqual(self.post("/api/folder/add", add)[0], 400, "まだ選んでいない")
            with mock.patch.object(app, "choose_folder", return_value=None):
                self.assertEqual(self.post("/api/folder/choose")[1], {"can_choose": True, "folder": None}, "キャンセル")
            with mock.patch.object(app, "choose_folder", return_value=str(folder)):
                chosen = self.post("/api/folder/choose")[1]["folder"]
            self.assertEqual((chosen["name"], sorted(chosen["files"])), ("曲集", ["1.wav", "disc2/2.wav"]))
            with mock.patch.object(app.library, "_enqueue"):  # 分割は始めない
                status, song, _ = self.post("/api/folder/add", add)
            self.assertEqual((status, song["title"]), (201, "2"))
            self.assertEqual((separator.LIBRARY / song["id"] / "source.wav").read_bytes(), b"RIFF....")
            self.assertTrue((folder / "disc2/2.wav").exists(), "元のファイルは残す")
            for bad in ("../外.wav", str(self.tmp / "外.wav"), "ない.wav", "disc2", 1):
                self.assertEqual(self.post("/api/folder/add", {**add, "path": bad})[0], 400, bad)
            self.assertEqual(self.post("/api/folder/add", {"path": "1.wav"})[0], 400, "分け方がない")

    def test_change_library(self):
        target = self.tmp / "other"
        with mock.patch.object(separator, "save_settings"):  # 本物の設定ファイルに書かない
            status, body, _ = self.post("/api/settings/library", {"path": str(target), "move": True})
        self.assertEqual((status, body["moved"]), (200, 3))
        self.assertEqual(len(self.get("/api/songs")[1]), 3, "移した曲を読み込む")
        self.assertTrue((target / SONG / "meta.json").exists())
        self.assertEqual(self.post("/api/settings/library", {"path": "relative/folder"})[0], 400)
        self.assertEqual(self.post("/api/settings/library", {})[0], 400)

    # ---- 書き出し ----
    def wav(self):
        import io
        import numpy as np
        import soundfile
        buffer = io.BytesIO()
        soundfile.write(buffer, np.zeros((44100, 2)), 44100, subtype="PCM_16", format="WAV")
        return buffer.getvalue()

    def test_stem_order(self):
        path, stems = f"/api/songs/{SONG}/stem-order", list(fixture.STEMS)
        order = stems[::-1]
        self.assertEqual(self.post(path, {"stems": order})[0], 200)
        song = next(s for s in self.get("/api/songs")[1] if s["id"] == SONG)
        self.assertEqual((song["stem_order"], song["stems"]), (order, stems), "分割の結果の順は変えない")
        for bad in ({}, {"stems": "bass"}, {"stems": stems[1:]}, {"stems": stems + stems[:1]}, {"stems": [1] * len(stems)}, ["bass"]):
            self.assertEqual(self.post(path, bad)[0], 400, bad)
        self.assertEqual(separator.Library().songs[SONG]["stem_order"], order, "断ったら変えず、開き直しても残る")
        self.assertEqual(self.post("/api/songs/nothing/stem-order", {"stems": stems})[0], 404)

    def test_export_download(self):
        """ブラウザで開いているとき（ウィンドウなし）は、ファイルを返す。"""
        wav = self.wav()
        status, body, response = self.post("/api/export?format=wav&name=a%2Fb%3Ac", wav)
        self.assertEqual((status, body), (200, wav))
        self.assertIn("filename*=UTF-8''a_b_c.wav", response.getheader("Content-Disposition"), "ファイル名に使えない文字を除く")
        # 断るときは本文を読まずに閉じるので、大きな本文だと送っている途中で切れることがある。小さな本文で確かめる
        small = b"x" * 100
        self.assertEqual(self.post("/api/export?format=ogg&name=x", small)[0], 400)
        self.assertEqual(self.post("/api/export?format=wav", small)[0], 400, "名前がない")
        self.assertEqual(self.post("/api/export?format=wav&name=x", b"")[0], 400, "空")
        self.assertEqual(self.post("/api/export?format=wav&name=x", small, headers={"X-Stem-Player": ""})[0], 403)

    def test_export_midi(self):
        """MIDI は画面で作ったものを、変えずに保存する。"""
        midi = b"MThd\0\0\0\x06\0\1\0\1\1\xe0MTrk" + bytes(40)
        status, body, response = self.post("/api/export?format=mid&name=%E6%9B%B2", midi)
        self.assertEqual((status, body), (200, midi))
        self.assertIn("filename*=UTF-8''%E6%9B%B2.mid", response.getheader("Content-Disposition"))

    @unittest.skipUnless(av, "PyAV がないため")
    def test_export_mp3(self):
        status, body, _ = self.post("/api/export?format=mp3&name=x&title=%E6%9B%B2", self.wav())
        self.assertEqual(status, 200)
        self.assertTrue(body[:3] == b"ID3" or body[:2] in (b"\xff\xfb", b"\xff\xf3"), "MP3 になっている")

    def test_export_save_dialog(self):
        """アプリの画面では、保存先を選ばせて保存し、Finder で表示する。"""
        target = self.tmp / "保存先.wav"
        with mock.patch.object(app, "window", object()), \
                mock.patch.object(app, "choose_save_path", return_value=str(target)) as choose, \
                mock.patch.object(app, "reveal_file") as reveal:
            status, body, _ = self.post("/api/export?format=wav&name=%E6%9B%B2", self.wav())
        self.assertEqual((status, body), (200, {"saved": str(target)}))
        choose.assert_called_once_with("曲.wav")
        reveal.assert_called_once_with(str(target))
        self.assertTrue(target.exists())
        with mock.patch.object(app, "window", object()), mock.patch.object(app, "choose_save_path", return_value=None):
            self.assertEqual(self.post("/api/export?format=wav&name=x", self.wav())[1], {"cancelled": True})


    def test_print(self):
        """アプリのウィンドウでないときは、印刷も PDF も画面の側に任せる。"""
        for path in ("print", "pdf"):
            self.assertEqual(self.post(f"/api/{path}?name=%E6%9B%B2")[:2], (200, {"browser": True}))
            self.assertEqual(self.post(f"/api/{path}")[0], 400)
        window = object()
        with mock.patch.object(app, "window", window), mock.patch.object(app.paper, "print_page", return_value=True) as page:
            self.assertEqual(self.post("/api/print?name=%E6%9B%B2")[1], {"ok": True})
            page.assert_called_once_with(window, "曲")
            page.return_value = False  # Windows では、画面の側（WebView2）が印刷の画面を出す
            self.assertEqual(self.post("/api/print?name=%E6%9B%B2")[1], {"browser": True})
            page.side_effect = OSError("プリンターなし")
            self.assertEqual(self.post("/api/print?name=x")[:2], (500, {"error": "印刷できませんでした（プリンターなし）"}))

    def test_save_pdf(self):
        target = self.tmp / "保存先.pdf"
        target.write_bytes(b"old")
        with mock.patch.object(app, "window", object()), \
                mock.patch.object(app, "choose_save_path", return_value=str(target)) as choose, \
                mock.patch.object(app, "reveal_file") as reveal, \
                mock.patch.object(app.paper, "save_pdf", side_effect=OSError("容量不足")) as save:
            status, body, _ = self.post("/api/pdf?name=a%2Fb")
            self.assertEqual((status, body), (500, {"error": "保存できませんでした（容量不足）"}))
            self.assertEqual(target.read_bytes(), b"old", "作れなければ、前のファイルを残す")
            reveal.assert_not_called()
            save.side_effect = lambda window, title, path: path.write_bytes(b"%PDF")
            self.assertEqual(self.post("/api/pdf?name=a%2Fb")[:2], (200, {"saved": str(target)}))
            choose.assert_called_with("a_b.pdf")
            reveal.assert_called_once_with(str(target))
            self.assertEqual(target.read_bytes(), b"%PDF")
            choose.return_value = None
            self.assertEqual(self.post("/api/pdf?name=x")[1], {"cancelled": True})


class HelperTest(unittest.TestCase):
    def test_safe_name(self):
        self.assertEqual(app.safe_name('a/b\\c:d*e?f"g<h>i|j'), "a_b_c_d_e_f_g_h_i_j")
        self.assertEqual(app.safe_name("  .曲名. "), "曲名")
        self.assertEqual(app.safe_name(""), "Stem Player")
        self.assertEqual(len(app.safe_name("あ" * 300)), 150)

    def test_choose_save_path(self):
        """pywebview の版によって、選んだパスが文字列か、タプルで返る。"""
        class Window:
            def __init__(self, result):
                self.result, self.args = result, None

            def create_file_dialog(self, *args, **options):
                self.args = (args, options)
                return self.result
        sys.modules.setdefault("webview", type(sys)("webview"))
        webview = sys.modules["webview"]
        if not hasattr(webview, "SAVE_DIALOG") and not hasattr(webview, "FileDialog"):
            webview.SAVE_DIALOG = 30
        for result, expected in (("/a/b.mp3", "/a/b.mp3"), (("/a/b.mp3",), "/a/b.mp3"), (None, None), ((), None)):
            window = Window(result)
            with self.subTest(result=result), mock.patch.object(app, "window", window):
                self.assertEqual(app.choose_save_path("b.mp3"), expected)
                self.assertEqual(window.args[1], {"save_filename": "b.mp3"})


if __name__ == "__main__":
    unittest.main()
