"""カバー率のまとめ（tests/coverage_report.py・tests/jscoverage.py）のテスト。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import coverage_report  # noqa: E402
import jscoverage  # noqa: E402

SOURCE = """// コメント
function used(x) {
  return x + 1;
}

function unused(x) {
  if (x) return 2;
  return 3;
}
"""


class JsCoverageTest(unittest.TestCase):
    def test_code_lines(self):
        self.assertEqual(sorted(jscoverage.code_lines(SOURCE)), [2, 3, 6, 7, 8], "空行・コメント・閉じかっこだけの行は数えない")

    def test_covered_lines(self):
        start = SOURCE.index("function unused")
        functions = [{"ranges": [{"startOffset": 0, "endOffset": len(SOURCE), "count": 1}]},
                     {"ranges": [{"startOffset": SOURCE.index("function used"), "endOffset": start - 2, "count": 3}]},
                     {"ranges": [{"startOffset": start, "endOffset": len(SOURCE) - 1, "count": 0}]}]
        self.assertEqual(jscoverage.covered_lines(SOURCE, functions), {2, 3}, "呼ばれなかった関数の行は数えない")


class ReportTest(unittest.TestCase):
    RESULT = {"python": {"app.py": (100, 80), "beats.py": (10, 0)}, "javascript": {"web/app.js": (200, 100)}}

    def test_report(self):
        text = coverage_report.report(self.RESULT, ["app.py"])
        self.assertTrue(text.startswith(coverage_report.MARKER), "書き換えるコメントを見分ける印")
        self.assertIn("### Python: 72.7%", text)
        self.assertIn("| **app.py** ✏️ | 100 | 80 | 80.0% |", text)
        self.assertIn("beats.py（子プロセス※）", text)
        self.assertIn("main の結果がまだない", text)

    def test_difference(self):
        base = {"python": {"app.py": (100, 90)}, "javascript": {"web/app.js": (200, 98)}}
        text = coverage_report.report(self.RESULT, [], base)
        self.assertIn("| app.py | 100 | 80 | 80.0% | −10.0 ⚠️ |", text, "1ポイント以上下がったら印を付ける")
        self.assertIn("| beats.py（子プロセス※） | 10 | 0 | 0.0% | 新規 |", text)
        self.assertIn("| web/app.js | 200 | 100 | 50.0% | +1.0 |", text)
        self.assertEqual(coverage_report.difference(50.0, 50.01), "±0")


if __name__ == "__main__":
    unittest.main()
