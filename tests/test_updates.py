"""新しい版の確認（updates.py）のテスト。GitHub にはつながない。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import separator  # noqa: E402
import updates  # noqa: E402


class UpdatesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for patcher in (mock.patch.dict(os.environ, {"STEM_PLAYER_SETTINGS": str(Path(self.tmp.name) / "settings.json")}),
                        mock.patch.object(updates, "version", return_value="0.2.4"), mock.patch.object(updates, "_failed", None)):
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(updates, "fetch_latest", return_value="0.2.10")
        self.fetch = patcher.start()
        self.addCleanup(patcher.stop)

    def test_newer(self):
        self.assertTrue(updates.newer("0.2.10", "0.2.9"), "数として比べる")
        for a, b in (("0.2.4", "0.2.4"), ("0.2.3", "0.2.4"), ("0.2.5", ""), (None, "0.2.4"), ("beta", "0.2.4")):
            self.assertFalse(updates.newer(a, b), (a, b))

    def test_checks_once_a_day(self):
        self.assertEqual(updates.status(), {"current": "0.2.4", "latest": "0.2.10", "enabled": True, "available": True, "notify": True})
        self.assertTrue(updates.status()["notify"])
        self.assertEqual(self.fetch.call_count, 1)
        for days in (2, -2):  # 1日以上たったときと、時計が戻されたとき
            separator.save_settings(update_checked=separator.time.time() - days * 86400)
            updates.status()
        self.assertEqual(self.fetch.call_count, 3)

    def test_skip_only_that_version(self):
        updates.status()
        updates.skip("0.2.10")
        status = updates.status()
        self.assertEqual((status["available"], status["notify"]), (True, False))
        self.fetch.return_value = "0.2.11"
        self.assertTrue(updates.status(now=True)["notify"])
        for bad in ("x", None, "1.2"):
            with self.assertRaises(ValueError):
                updates.skip(bad)

    def test_turned_off(self):
        updates.enable(False)
        self.assertFalse(updates.status()["notify"])
        self.fetch.assert_not_called()
        self.assertTrue(updates.status(now=True)["available"], "自分で確かめるときは使える")
        with self.assertRaises(ValueError):
            updates.enable("no")

    def test_offline(self):
        self.fetch.side_effect = OSError("つながらない")
        self.assertFalse(updates.status()["notify"])
        updates.status()
        self.assertEqual(self.fetch.call_count, 1, "すぐには繰り返さない")
        with self.assertRaises(OSError):
            updates.status(now=True)

    def test_goes_away_after_updating(self):
        updates.status()
        updates.version.return_value = "0.2.10"
        self.assertFalse(updates.status()["notify"])


class FetchTest(unittest.TestCase):
    def latest(self, url):
        with mock.patch("urllib.request.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.geturl.return_value = url
            result = updates.fetch_latest()
            self.assertEqual(urlopen.call_args[0][0].get_method(), "HEAD")
            return result

    def test_tag(self):
        self.assertEqual(self.latest(f"{updates.RELEASES}/tag/v0.2.10"), "0.2.10")
        for url in (updates.RELEASES, f"{updates.RELEASES}/tag/v1.0.0-beta", "https://example.com/login"):
            with self.assertRaises(OSError):
                self.latest(url)


class PackagingTest(unittest.TestCase):
    def test_every_module_is_packaged(self):
        """新しい .py を足したとき、配布用のアプリに入れ忘れないように。"""
        modules = {p.name for p in ROOT.glob("*.py")}
        for script, other in (("packaging/build_app.sh", "winmenu.py"), ("packaging/windows/build_installer.ps1", "macmenu.py")):
            text = (ROOT / script).read_text(encoding="utf-8-sig")
            self.assertEqual([m for m in modules - {other} if m not in text], [], script)


if __name__ == "__main__":
    unittest.main()
