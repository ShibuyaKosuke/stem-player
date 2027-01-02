"""CI で測ったテストのカバー率をまとめ、Markdown の表にする（プルリクエストのコメントと、実行結果のまとめに使う）。

使い方: python tests/coverage_report.py <結果のフォルダ> [--changed 一覧] [--base main.json] [--json 出力.json]
  結果のフォルダ: Python の .coverage.*（coverage run --data-file=…）と、JavaScript の *.lcov
  --changed: 変更したファイルの一覧（1行に1つ）。表で印を付ける
  --base: main で測った結果（--json で書いたもの）。差を出す
  --json: 結果をこの形で書く { "python": { ファイル: [行, 実行された行] }, "javascript": {…} }
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from jscoverage import code_lines  # noqa: E402

MARKER = "<!-- stem-player-coverage -->"
# 子プロセスで動くので数に入らないファイル（「モデルの通し実行」で本物のモデルを使って確かめている）
SUBPROCESS = {"beats.py", "lyrics.py"}


def python_coverage(folder):
    """{ ファイル: (コードの行数, 実行された行数) }"""
    from coverage import Coverage
    files = [str(p) for p in folder.glob(".coverage.*")]
    if not files:
        return {}
    data = folder / ".coverage"
    cov = Coverage(data_file=str(data), config_file=str(ROOT / "pyproject.toml"))
    cov.combine(files, keep=True)
    cov.save()
    cov.load()
    result = {}
    for measured in sorted(cov.get_data().measured_files()):
        path = Path(measured)
        name = str(path.relative_to(ROOT)) if path.is_absolute() else measured
        _, statements, _, missing, _ = cov.analysis2(str(ROOT / name))
        result[name] = (len(statements), len(statements) - len(missing))
    for name in SUBPROCESS:  # 一度も読み込まれないので measured_files に出てこない
        if name not in result and (ROOT / name).exists():
            _, statements, _, _, _ = cov.analysis2(str(ROOT / name))
            result[name] = (len(statements), 0)
    return result


def js_coverage(folder):
    """lcov を合わせる（Node のテストと、画面のテストの両方で実行された行）。行の数え方は jscoverage.code_lines。"""
    hits = {}
    for lcov in sorted(folder.glob("*.lcov")):
        name = None
        for line in lcov.read_text(encoding="utf-8").splitlines():
            if line.startswith("SF:"):
                path = Path(line[3:])
                name = f"web/{path.name}" if path.parent.name == "web" else None
                if name:
                    hits.setdefault(name, set())
            elif line.startswith("DA:") and name:
                number, count = line[3:].split(",")[:2]
                if int(count) > 0:
                    hits[name].add(int(number))
    result = {}
    for name, hit in sorted(hits.items()):
        lines = code_lines((ROOT / name).read_text(encoding="utf-8"))
        result[name] = (len(lines), len(hit & set(lines)))
    return result


def rate(total, hit):
    return hit / total * 100 if total else None


def percent(total, hit):
    value = rate(total, hit)
    return "–" if value is None else f"{value:.1f}%"


def difference(now, before):
    """main との差（ポイント）。"""
    if now is None or before is None:
        return "新規" if before is None and now is not None else "–"
    change = now - before
    if abs(change) < 0.05:
        return "±0"
    return f"{'+' if change > 0 else '−'}{abs(change):.1f}{' ⚠️' if change <= -1 else ''}"


def table(title, files, changed, base=None, note=""):
    if not files:
        return [f"### {title}", "", "（結果がありません）", ""]
    total = sum(t for t, _ in files.values())
    hit = sum(h for _, h in files.values())
    head = f"### {title}: {percent(total, hit)}"
    if base:
        head += f"（main との差 {difference(rate(total, hit), rate(sum(t for t, _ in base.values()), sum(h for _, h in base.values())))}）"
    rows = [head, ""]
    rows += ["| ファイル | 行 | 実行された行 | カバー率 |" + (" main との差 |" if base else ""),
             "|---|--:|--:|--:|" + ("--:|" if base else "")]
    for name, (t, h) in sorted(files.items()):
        label = f"**{name}** ✏️" if name in changed else name
        if name in SUBPROCESS:
            label += "（子プロセス※）"
        row = f"| {label} | {t} | {h} | {percent(t, h)} |"
        if base:
            row += f" {difference(rate(t, h), rate(*base[name]) if name in base else None)} |"
        rows.append(row)
    rows.append(f"| 合計 | {total} | {hit} | {percent(total, hit)} |" + (" |" if base else ""))
    rows.append("")
    if note:
        rows += [note, ""]
    return rows


def measure(folder):
    return {"python": python_coverage(folder), "javascript": js_coverage(folder)}


def report(result, changed=(), base=None):
    changed, base = set(changed), base or {}
    lines = [MARKER, "## テストのカバー率", ""]
    lines += table("Python", result["python"], changed, base.get("python"),
                   "※ 子プロセスで動くファイルは数に入りません。「モデルの通し実行」で、本物のモデルを使って確かめています。")
    lines += table("JavaScript", result["javascript"], changed, base.get("javascript"),
                   "Node のテスト（再生エンジン・書き出し・コード・タブ譜の手直し）と、画面の操作のテスト（Chromium）で実行された行を合わせています。"
                   "空行・コメント・閉じかっこだけの行は数えません。")
    notes = []
    if changed:
        notes.append("✏️ はこのプルリクエストで変えたファイルです。")
    if base:
        notes.append("main との差はポイント。1ポイント以上下がったファイルに ⚠️ を付けます。")
    elif changed:
        notes.append("main の結果がまだないので、差は出していません。")
    return "\n".join(lines + notes) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--changed", type=Path)
    parser.add_argument("--base", type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    result = measure(args.folder)
    if args.json:
        args.json.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    changed = args.changed.read_text(encoding="utf-8").split() if args.changed and args.changed.exists() else []
    base = None
    if args.base and args.base.exists():
        base = {kind: {name: tuple(v) for name, v in files.items()}
                for kind, files in json.loads(args.base.read_text(encoding="utf-8")).items()}
    sys.stdout.write(report(result, changed, base))


if __name__ == "__main__":
    main()
