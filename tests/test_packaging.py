"""配布用のアプリに、アプリのコードをすべて入れているか。

アプリを実際に作るのは「リリース」（と、作り方を変えた PR）だけなので、新しいファイルを入れ忘れると、リリースのときまで気づかない。
ここで、毎回のテストで先に見つける。
Mac 用のアプリの確認（packaging/check_mac_app.sh）も、作り物のアプリに対して動かし、通すべきものを通し、壊れたものを止めるかを見る。
"""
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CODE = {path.name for path in ROOT.glob("*.py")}  # アプリのコード（リポジトリの直下の .py）
ONLY = {"macmenu.py": "mac", "winmenu.py": "windows"}  # その OS のアプリにだけ入れるもの


def copied(path, pattern):
    text = (ROOT / path).read_text(encoding="utf-8-sig")
    line = re.search(pattern, text, re.M)
    if not line:
        raise AssertionError(f"{path} に、アプリのコードを入れるところが見つかりません")
    return set(re.findall(r"[\w-]+\.py", line.group(0)))


class PackagingTest(unittest.TestCase):
    def test_mac_app_has_all_code(self):
        files = copied("packaging/build_app.sh", r'^cp .*\.py .*"\$RESOURCES/app/"')
        self.assertEqual(files, {name for name in CODE if ONLY.get(name, "mac") == "mac"})

    def test_windows_installer_has_all_code(self):
        files = copied("packaging/windows/build_installer.ps1", r'^Copy-Item app\.py.*\\app"')
        self.assertEqual(files, {name for name in CODE if ONLY.get(name, "windows") == "windows"})


# 作り物のアプリの起動用プログラム。画面を本物と同じくらいの大きさ（約24KB）で、分けて返す
# （小さいか一度に届くと、途中で読むのをやめる確認でも通ってしまう）
SERVER = """#!{python}
import http.server, time
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        page = self.path == "/"
        self.send_response({page_status} if page else {api_status})
        self.end_headers()
        for part in ([{title!r} + "\\n"] + ["x\\n" * 4000] * 3 if page else ["[]"]):
            self.wfile.write(part.encode())
            self.wfile.flush()
            time.sleep(0.1)
server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
print(f"http://127.0.0.1:{{server.server_port}}/", flush=True)
server.serve_forever()
"""


@unittest.skipIf(sys.platform == "win32", "Mac 用のスクリプト（bash）")
class CheckMacAppTest(unittest.TestCase):
    def check(self, *args, title="<title>Stem Player</title>", page_status=200, api_status=200):
        """作り物のアプリを check_mac_app.sh で確かめ、終了コードと出力を返す。中の Python は、渡されたものを書くだけ"""
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "Stem Player.app"
            programs = {
                "Contents/Resources/python/bin/python3": "#!/bin/sh\necho \"python: $*\"\n",
                "Contents/MacOS/Stem Player": SERVER.format(
                    python=sys.executable, title=title, page_status=page_status, api_status=api_status),
            }
            for name, code in programs.items():
                (app / name).parent.mkdir(parents=True)
                (app / name).write_text(code, encoding="utf-8")
                (app / name).chmod(0o755)
            result = subprocess.run(["bash", str(ROOT / "packaging/check_mac_app.sh"), str(app), *args], cwd=ROOT, timeout=90,
                                    env={"PATH": "/usr/bin:/bin", "HOME": tmp, "RUNNER_TEMP": tmp},
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            return result.returncode, result.stdout

    def test_page_in_parts_passes(self):
        code, output = self.check()
        self.assertEqual(code, 0, output)

    def test_broken_app_fails(self):
        for broken in ({"title": "<title>ほかの画面</title>"}, {"page_status": 500}, {"api_status": 500}):
            with self.subTest(broken):
                code, output = self.check(**broken)
                self.assertNotEqual(code, 0, output)
                self.assertIn("URL: http://", output)  # 起動はしていて、そのあとで止まっている

    def test_models_only_when_asked(self):
        """モデルの通し実行は、頼んだときだけ動かす（「リリース」と「配布用のアプリ」では動かさない）。"""
        code, output = self.check()
        self.assertNotIn("smoke_models", output)
        code, output = self.check("models")
        self.assertEqual(code, 0, output)
        self.assertIn("python: tests/smoke_models.py", output)
        self.assertNotIn("URL:", output)


if __name__ == "__main__":
    unittest.main()
