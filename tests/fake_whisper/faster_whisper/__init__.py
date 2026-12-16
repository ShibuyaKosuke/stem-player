"""テスト用の faster_whisper の代わり。モデルを読み込まず、決まった行を返す。

環境変数 FAKE_WHISPER_FAIL があれば、モデルの読み込みで失敗する。
"""
import os
import time
from types import SimpleNamespace

LINES = [(1.0, 3.0, " 一行目の歌詞です"), (4.0, 6.5, "二行目の歌詞"), (7.0, 8.0, "  "), (12.0, 15.0, "三行目")]


class WhisperModel:
    def __init__(self, name, device, compute_type):
        if os.environ.get("FAKE_WHISPER_FAIL"):
            raise RuntimeError("モデルを読み込めません")

    def transcribe(self, path, **options):
        if not os.path.exists(path):
            raise FileNotFoundError(path)

        def segments():
            for start, end, text in LINES:
                time.sleep(float(os.environ.get("FAKE_WHISPER_DELAY", "0")))
                yield SimpleNamespace(start=start, end=end, text=text)
        return segments(), SimpleNamespace(duration=20.0, language="ja")
