"""譜面の印刷と PDF の保存（paper.py）のテスト。

Mac と Windows では、アプリのウィンドウを実際に開いて PDF を作り、印刷の画面を出す（tests/print_window.py）。
作った PDF と画面の画像は、STEM_PLAYER_PRINT_OUT にフォルダを入れると残る（「実機で動作確認」の Artifacts）。
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import paper  # noqa: E402


class PaperTest(unittest.TestCase):
    def test_print_page(self):
        with mock.patch.object(paper, "_mac_print") as mac:
            with mock.patch.object(paper.sys, "platform", "win32"):
                self.assertFalse(paper.print_page("ウィンドウ", "曲"), "Windows は、画面の側が印刷の画面を出す")
            mac.assert_not_called()
            with mock.patch.object(paper.sys, "platform", "darwin"):
                self.assertTrue(paper.print_page("ウィンドウ", "曲"))
            mac.assert_called_once_with("ウィンドウ", "曲")

    def test_save_pdf(self):
        for platform, name in (("darwin", "_mac_print"), ("win32", "_windows_pdf")):
            with mock.patch.object(paper.sys, "platform", platform), mock.patch.object(paper, name) as save:
                paper.save_pdf("ウィンドウ", "曲", Path("a.pdf"))
                save.assert_called_once_with("ウィンドウ", "曲", "a.pdf")


@unittest.skipUnless(sys.platform in ("darwin", "win32") and importlib.util.find_spec("webview"), "アプリのウィンドウは Mac と Windows だけ")
class WindowTest(unittest.TestCase):
    def test_window(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            out = Path(os.environ.get("STEM_PLAYER_PRINT_OUT") or tmp).resolve()
            out.mkdir(parents=True, exist_ok=True)
            with (out / "log.txt").open("wb") as f:  # パイプにすると、残った子プロセスが閉じるまで待ってしまう
                try:
                    subprocess.run([sys.executable, str(Path(__file__).with_name("print_window.py")), str(out)],
                                   stdout=f, stderr=subprocess.STDOUT, timeout=150)
                except subprocess.TimeoutExpired:
                    pass
            log = (out / "log.txt").read_text(encoding="utf-8", errors="replace")
            self.assertTrue((out / "result.json").exists(), log)
            result = json.loads((out / "result.json").read_text(encoding="utf-8"))
            self.assertNotIn("error", result, f"{result.get('error')}\n{log}")
            self.assertEqual(result["name"], "夜明けのホーム.pdf")
            self.assertEqual((result["normal"], result["fit"]), (2, 1))
            for size in ("normal", "fit"):
                self.check_pdf(out / f"{size}.pdf", result[size])
            print(f"{log}印刷と PDF: {result}")
            if sys.platform == "darwin":
                self.assertTrue(result["panel"], "印刷の画面が出る")

    def check_pdf(self, path, pages):
        """見本と同じ枚数の、A4 縦の PDF か。Mac では、文字が文字として入っているかも見る。"""
        if sys.platform == "darwin":
            from Foundation import NSURL
            from Quartz import PDFDocument, kPDFDisplayBoxMediaBox
            document = PDFDocument.alloc().initWithURL_(NSURL.fileURLWithPath_(str(path)))
            size = document.pageAtIndex_(0).boundsForBox_(kPDFDisplayBoxMediaBox).size
            self.assertEqual((document.pageCount(), round(size.width), round(size.height)), (pages, 595, 842))
            for text in ("夜明けのホーム", "E/G♯", "それだけでいい"):
                self.assertIn(text, document.string())
            # 題名の左端と、右上のテンポの右端の位置から、余白が足されたり、全体が縮められたりしていないかを見る（左の余白は 17mm = 48pt）
            title = document.findString_withOptions_("夜明けのホーム", 0)[0].boundsForPage_(document.pageAtIndex_(0))
            print(f"題名の位置: x={title.origin.x:.1f} y={title.origin.y:.1f} 高さ={title.size.height:.1f}")
            self.assertAlmostEqual(title.origin.x, 48.2, delta=2)
            tempo = document.findString_withOptions_("BPM", 0)[0].boundsForPage_(document.pageAtIndex_(0))
            self.assertAlmostEqual(tempo.origin.x + tempo.size.width, (209.5 - 13) / 25.4 * 72, delta=3)
        else:
            data = path.read_bytes()
            self.assertEqual(len(re.findall(rb"/Type\s*/Page\b", data)), pages)
            boxes = {tuple(round(float(n)) for n in box.split()[2:]) for box in re.findall(rb"/MediaBox\s*\[([^\]]+)\]", data)}
            self.assertEqual(boxes, {(595, 842)})


if __name__ == "__main__":
    unittest.main()
