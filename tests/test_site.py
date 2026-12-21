"""紹介ページ（site/）のテスト。"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "site"))
import fill_release  # noqa: E402


class ReleaseLabelTest(unittest.TestCase):
    def test_every_download_button(self):
        html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
        filled = fill_release.fill(html, {"tagName": "v0.2.10", "publishedAt": "2026-12-31T15:05:00Z"})
        buttons = re.findall(r'<a class="button primary" href="[^"]*/releases/latest/download/[^"]*">(.*?)</a>', filled)
        self.assertEqual(len(buttons), 4)
        for button in buttons:
            self.assertIn("バージョン 0.2.10", button)
            self.assertIn("2027年1月1日 00:05 更新", button, "日本時間にする")
        self.assertNotIn(fill_release.PLACE, filled)

    def test_rejects(self):
        for html, tag in (("<p></p>", "v0.2.5"), (fill_release.PLACE, "v1<script>"), (fill_release.PLACE, "0.2.5")):
            with self.subTest(html=html, tag=tag), self.assertRaises(ValueError):
                fill_release.fill(html, {"tagName": tag, "publishedAt": "2026-12-20T06:26:13Z"})


class PublishedPagesTest(unittest.TestCase):
    def test_linked_pages_are_published(self):
        """紹介ページから案内しているページを、pages.yml で公開し忘れない。"""
        workflow = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
        for page in ("index.html", "faq.html", "privacy.html"):
            html = (ROOT / "site" / page).read_text(encoding="utf-8")
            for target in set(re.findall(r'href="([a-z0-9_-]+\.html)(?:#[^"]*)?"', html)):
                with self.subTest(page=page, target=target):
                    self.assertTrue((ROOT / "site" / target).exists())
                    self.assertIn(f"site/{target}", workflow)


class AnalyticsTest(unittest.TestCase):
    def test_every_page_has_the_tag(self):
        for page in sorted((ROOT / "site").glob("*.html")):
            with self.subTest(page=page.name):
                html = page.read_text(encoding="utf-8")
                self.assertEqual(html.count("https://www.googletagmanager.com/gtag/js?id=G-V8LWE6V491"), 1)
                self.assertEqual(html.count("gtag('config', 'G-V8LWE6V491')"), 1)
                self.assertIn('id="site"' if page.name == "privacy.html" else 'href="privacy.html#site"', html,
                              "アクセス解析の説明へ案内する")

    def test_app_has_no_tag(self):
        """アプリは利用者の情報を集めない。"""
        for path in (ROOT / "web").rglob("*"):
            if path.suffix in (".html", ".js"):
                with self.subTest(path=path.name):
                    self.assertNotIn("googletagmanager", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
