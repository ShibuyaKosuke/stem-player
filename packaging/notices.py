"""配布用のアプリに入れる、使っているソフトウェアとライセンスの一覧を作る（packaging/build_app.sh と packaging/windows/build_installer.ps1 から呼ぶ）。

使い方: <アプリの中の Python> packaging/notices.py <書き出すファイル>
"""
import sys
from importlib.metadata import distributions
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAMES = ("licen", "copying", "notice")
HEAD = """Stem Player に含まれるソフトウェアとライセンス

Stem Player: MIT License
https://github.com/ShibuyaKosuke/stem-player

このアプリには、次のソフトウェアが含まれています。LGPL のライブラリは、アプリの中の独立したファイル
{place}

- Python: PSF License  https://www.python.org/  （組み立て: https://github.com/astral-sh/python-build-standalone）
- FFmpeg: LGPL version 3 以降  https://ffmpeg.org/  （組み立て: https://github.com/PyAV-Org/pyav-ffmpeg）
  PyAV に含まれる x264・x265（GPL）は取り除いてあります
- LAME: LGPL  https://lame.sourceforge.io/
- libsoxr: LGPL version 2.1 以降  https://sourceforge.net/projects/soxr/
- libsndfile: LGPL version 2.1 以降  https://github.com/libsndfile/libsndfile
- Basic Pitch のモデル: Apache License 2.0  https://github.com/spotify/basic-pitch
- ドラムの採譜のモデル: MIT License。Expanded Groove MIDI Dataset（Google LLC、CC BY 4.0）で学習
  https://magenta.tensorflow.org/datasets/e-gmd
- Stem Fission: MIT License  https://github.com/facebookresearch/stem-fission
  （「最高音質」の分割。学習済みの重みは、初めて使うときに https://huggingface.co/facebook/stem-fission から取ってきます）
"""


PLACE = {
    "win32": "（python\\Lib\\site-packages の下の .dll・.pyd）なので、差し替えられます。",
    "darwin": """（Contents/Resources/python/lib/python3.11/site-packages の下の .dylib・.so）なので、差し替えられます
（差し替えたあとは codesign --force --deep --sign - で署名し直してください）。""",
}
WINDOWS_ONLY = """- Microsoft Visual C++ ランタイム: Microsoft の再頒布の条件による  https://visualstudio.microsoft.com/license-terms/
"""


def license_name(meta):
    name = meta.get("License-Expression") or ""
    if not name:
        name = ", ".join(c.split(" :: ")[-1] for c in meta.get_all("Classifier") or [] if c.startswith("License ::"))
    if not name:
        name = (meta.get("License") or "").strip().splitlines()[0:1]
        name = name[0] if name else ""
    return name or "配布元を参照"


def link(meta):
    urls = [u.split(",", 1)[1].strip() for u in meta.get_all("Project-URL") or [] if "," in u]
    return meta.get("Home-page") or (urls[0] if urls else f"https://pypi.org/project/{meta['Name']}/")


def main(target):
    found = sorted(distributions(), key=lambda d: d.metadata["Name"].lower())
    head = HEAD.replace("{place}", PLACE[sys.platform]) + (WINDOWS_ONLY if sys.platform == "win32" else "")
    lines = [head, "Python のパッケージ:", ""]
    lines += [f"- {d.metadata['Name']} {d.version}: {license_name(d.metadata)}  {link(d.metadata)}" for d in found]
    texts = []
    for d in found:
        for file in d.files or []:
            if any(n in file.name.lower() for n in NAMES) and file.suffix not in (".py", ".pyc"):
                path = Path(d.locate_file(file))
                if path.is_file():
                    texts.append((f"{d.metadata['Name']} — {file.name}", path.read_text(encoding="utf-8", errors="replace")))
    texts.append(("Basic Pitch — LICENSE", (HERE.parent / "models/basic_pitch/LICENSE").read_text(encoding="utf-8")))
    texts += [(f"Stem Fission — {f.name}", f.read_text(encoding="utf-8"))
              for f in sorted((HERE.parent / "models/stem_fission").glob("LICENSE*"))]
    texts += [(f.stem, f.read_text(encoding="utf-8")) for f in sorted((HERE / "licenses").glob("*.txt"))]
    for title, text in texts:
        lines += ["", "=" * 78, title, "=" * 78, "", text.strip()]
    Path(target).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"ライセンスの一覧: {len(found)}個のパッケージ、{len(texts)}個のライセンス文")


if __name__ == "__main__":
    main(sys.argv[1])
