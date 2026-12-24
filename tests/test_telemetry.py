"""ONNX Runtime が利用情報を Microsoft に送らないこと（tab.load_onnxruntime）のテスト。

採譜（tab.py）と、歌詞の書き起こし（lyrics.py。faster-whisper の中で使う）の両方で確かめる。
"""
import os
import subprocess
import sys
import tempfile
import types
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
APP = Path(os.environ.get("STEM_PLAYER_APP_DIR") or ROOT)  # 配布用のアプリの中のコードを確かめるときは、その場所
sys.path.insert(0, str(APP))

import tab  # noqa: E402


def fake_onnxruntime(calls):
    """読み込みと呼び出しの順番だけを記録する、onnxruntime の代わり。"""
    module = types.ModuleType("onnxruntime")
    module.disable_telemetry_events = lambda: calls.append(("disable", os.environ.get("ORT_DISABLE_TELEMETRY")))

    class InferenceSession:
        def __init__(self, *args, **options):
            calls.append(("session", os.environ.get("ORT_DISABLE_TELEMETRY")))
            raise RuntimeError("ここまで")
    module.InferenceSession = InferenceSession
    return module


class OrderTest(unittest.TestCase):
    def test_disabled_before_the_model_is_loaded(self):
        calls = []
        with mock.patch.dict(sys.modules, {"onnxruntime": fake_onnxruntime(calls)}), \
                mock.patch.dict(os.environ, {"ORT_DISABLE_TELEMETRY": "0"}):  # 利用者の設定があっても止める
            with self.assertRaisesRegex(RuntimeError, "ここまで"):
                tab.activations(tab.np.zeros(tab.RATE, tab.np.float32))
        self.assertEqual(calls, [("disable", "1"), ("session", "1")])

    def test_every_use_goes_through_load_onnxruntime(self):
        for file in APP.glob("*.py"):
            text = file.read_text(encoding="utf-8")
            self.assertEqual(text.count("import onnxruntime"), 1 if file.name == "tab.py" else 0, file.name)
        self.assertIn("load_onnxruntime()", (APP / "lyrics.py").read_text(encoding="utf-8"))


# ONNX Runtime は、送る設定で読み込まれると、端末ごとの ID と、送る前の情報をためるファイルをホームの下に作る。
# 止めてあれば何も作らない。CI では ONNX Runtime が自分で送信を止めるので、CI とわかる環境変数を渡さずに動かす
@unittest.skipIf(sys.platform == "win32", "Windows は、ファイルを作らない別の仕組み")
@unittest.skipUnless(find_spec("onnxruntime"), "onnxruntime がないため")
class FilesTest(unittest.TestCase):
    def run_python(self, code, *paths):
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1",
                   "PYTHONPATH": os.pathsep.join(map(str, (*paths, APP)))}
            result = subprocess.run([sys.executable, "-c", code], env=env, cwd=home, capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr)
            return [str(p.relative_to(home)) for p in Path(home).rglob("*") if "onnxruntime" in p.name]

    def test_tab(self):
        self.assertEqual(self.run_python("import tab; tab.activations(tab.np.zeros(tab.RATE * 3, tab.np.float32))"), [])

    def test_lyrics(self):
        # モデルは偽物に置き換え、そのあとで faster-whisper と同じように ONNX Runtime を使う
        self.assertEqual(self.run_python(
            "import lyrics, tab\n"
            "from pathlib import Path\n"
            "source = Path('vocals.flac'); source.touch()\n"
            "lyrics.main(str(source), 'lyrics.json')\n"
            "import onnxruntime\n"  # faster-whisper も、間奏を見分けるときに初めて読み込む
            "onnxruntime.InferenceSession(str(tab.MODEL), providers=['CPUExecutionProvider'])",
            ROOT / "tests" / "fake_whisper"), [])


if __name__ == "__main__":
    unittest.main()
