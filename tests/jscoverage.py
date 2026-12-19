"""ブラウザ（Chromium）で実行された JavaScript の行を数え、lcov の形で書く。画面のテスト（test_ui.py）で使う。

Chrome DevTools Protocol の Profiler（精密なカバー率）で、関数とその中のブロックごとの実行回数を受け取り、
web/ のファイルの「コードがある行」ごとに、実行されたかを決める。
"""
import re
from pathlib import Path
from urllib.parse import urlparse

WEB = Path(__file__).resolve().parent.parent / "web"
# コードとして数えない行: 空行、コメント、閉じかっこだけの行
_NOT_CODE = re.compile(r"^\s*(?://.*|/?\*.*|[)}\];,\s]*)$")


def code_lines(text):
    """コードがある行の番号（1から）と、その行の最初の文字の位置。"""
    lines, offset = {}, 0
    for number, line in enumerate(text.split("\n"), 1):
        if not _NOT_CODE.match(line):
            lines[number] = offset + len(line) - len(line.lstrip())
        offset += len(line) + 1
    return lines


def covered_lines(text, functions):
    """Profiler.takePreciseCoverage の functions から、実行されたコードの行の集まりを返す。"""
    ranges = sorted((r["startOffset"], -r["endOffset"], r["count"]) for f in functions for r in f["ranges"])
    lines = code_lines(text)
    hit = set()
    for number, at in lines.items():
        count = None
        for start, end, c in ranges:  # 外側から順に並べてあるので、最後に当たったものがいちばん内側
            if start > at:
                break
            if at < -end:
                count = c
        if count:
            hit.add(number)
    return hit


class Collector:
    """ページごとのカバー率を集める。"""
    def __init__(self):
        self.hits = {}  # web のファイル名 → 実行された行

    def add(self, result):
        for script in result["result"]:
            name = Path(urlparse(script["url"]).path).name
            if not script["url"].startswith("http") or not (WEB / name).is_file() or not name.endswith(".js"):
                continue
            text = (WEB / name).read_text(encoding="utf-8")
            self.hits.setdefault(name, set()).update(covered_lines(text, script["functions"]))

    def write_lcov(self, path):
        out = []
        for name, hit in sorted(self.hits.items()):
            out.append("TN:\nSF:" + str(WEB / name))
            out += [f"DA:{n},{1 if n in hit else 0}" for n in code_lines((WEB / name).read_text(encoding="utf-8"))]
            out.append("end_of_record")
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text("\n".join(out) + "\n", encoding="utf-8")
