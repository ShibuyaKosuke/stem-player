"""配布用のアプリに、アプリのコードをすべて入れているか。

アプリを実際に作るのは「リリース」（と、作り方を変えた PR）だけなので、新しいファイルを入れ忘れると、リリースのときまで気づかない。
ここで、毎回のテストで先に見つける。
"""
import re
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


if __name__ == "__main__":
    unittest.main()
