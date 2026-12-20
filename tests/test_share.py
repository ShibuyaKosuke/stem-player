"""スマホ・タブレットに曲を渡すサーバー（share.py）のテスト。渡してよいものだけを、合言葉を持つ相手にだけ渡すか。"""
import http.client
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
_settings = Path(tempfile.mkdtemp())
os.environ.setdefault("STEM_PLAYER_SETTINGS", str(_settings / "settings.json"))
import fixture  # noqa: E402
import separator  # noqa: E402
import share  # noqa: E402

SONG = "song00000001"


class ShareTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.original = separator.LIBRARY
        separator.LIBRARY = self.root = fixture.build(self.tmp / "library")
        (self.root / SONG / "source.mp3").write_bytes(b"original")
        self.library = separator.Library()
        self.share = share.Share(lambda: self.library)
        separator.save_settings(share=True)
        with mock.patch.object(share, "addresses", return_value=["127.0.0.1"]):
            self.info = self.share.start()
        query = parse_qs(urlparse(self.info["url"]).query)
        self.port, self.token = int(query["port"][0]), query["token"][0]

    def tearDown(self):
        self.share.stop()
        self.library.shutdown()
        separator.save_settings(share=False)
        separator.LIBRARY = self.original
        shutil.rmtree(self.tmp, ignore_errors=True)

    def get(self, path, token=None, method="GET"):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.request(method, path, headers={"Authorization": f"Bearer {self.token if token is None else token}"})
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, data

    def test_url_and_code(self):
        self.assertTrue(self.info["url"].startswith("stemplayer://import?hosts=127.0.0.1&port="))
        self.assertIn("<svg", self.info["svg"])

    def test_library_and_files(self):
        status, body = self.get("/library")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual({s["id"] for s in data["songs"]}, {s[0] for s in fixture.SONGS})
        self.assertTrue(data["setlists"])
        song = next(s for s in data["songs"] if s["id"] == SONG)
        self.assertEqual(song["title"], "一曲目")
        for name, info in song["files"].items():
            status, body = self.get(f"/songs/{SONG}/{name}")
            self.assertEqual((status, body), (200, (self.root / SONG / name).read_bytes()), name)
            self.assertEqual(info["size"], len(body))
        self.assertEqual(self.share.status(), {"active": True, "sent": ["一曲目"]})

    def test_needs_token(self):
        for token in ("", "wrong", "あ".encode().decode("latin-1")):
            for path in ("/library", f"/songs/{SONG}/meta.json", "/nothing"):
                self.assertEqual(self.get(path, token)[0], 403)

    def test_only_listed_files(self):
        self.assertNotIn("source.mp3", json.loads(self.get("/library")[1])["songs"][0]["files"])
        for path in (f"/songs/{SONG}/source.mp3", f"/songs/{SONG}/../../setlists.json", f"/songs/{SONG}/stems/..%2fsource.mp3",
                     f"/songs/{SONG}/%2e%2e/setlists.json", "/songs/../meta.json", f"/songs/{SONG}", "/songs/none/meta.json", "/"):
            self.assertEqual(self.get(path)[0], 404, path)
        self.assertEqual(self.get("/library", method="POST")[0], 501)

    def test_unfinished_songs_are_hidden(self):
        with self.library.lock:
            self.library.songs[SONG]["status"] = "processing"
        self.assertNotIn(SONG, [s["id"] for s in json.loads(self.get("/library")[1])["songs"]])
        self.assertEqual(self.get(f"/songs/{SONG}/meta.json")[0], 404)

    def test_stop_and_restart(self):
        old_port, old_token = self.port, self.token
        self.share.stop()
        self.assertEqual(self.share.status()["active"], False)
        with self.assertRaises(OSError):
            self.get("/library")
        with mock.patch.object(share, "addresses", return_value=["127.0.0.1"]):
            query = parse_qs(urlparse(self.share.start()["url"]).query)
        self.assertNotEqual(query["token"][0], old_token)
        self.port = int(query["port"][0])
        self.assertEqual(self.get("/library", old_token)[0], 403)
        self.assertTrue(old_port)

    def test_closes_when_forgotten(self):
        self.share.stop()
        with mock.patch.object(share, "addresses", return_value=["127.0.0.1"]), mock.patch.object(share, "IDLE", 0.2):
            self.share.start()
            time.sleep(0.8)
            self.assertFalse(self.share.status()["active"])

    def test_off_by_default(self):
        self.share.stop()
        for value in (False, None, "true", 1):
            separator.save_settings(share=value)
            with mock.patch.object(share, "addresses", return_value=["127.0.0.1"]), self.assertRaises(ValueError):
                self.share.start()
            self.assertFalse(self.share.status()["active"])

    def test_without_network(self):
        with mock.patch.object(share, "addresses", return_value=[]), self.assertRaises(ValueError):
            self.share.start()

    def test_addresses_are_not_loopback(self):
        self.assertFalse([a for a in share.addresses() if a.startswith("127.")])


if __name__ == "__main__":
    unittest.main()
