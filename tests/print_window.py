"""アプリのウィンドウ（pywebview）で、譜面を PDF に保存し、印刷の画面を出す。tests/test_print.py が Mac と Windows で動かす。

使い方: python print_window.py <PDF と画面の画像を置くフォルダ>
曲は、ここで作る96小節の見本（題名も歌詞も作り物）。終わったら結果を result.json に書く。
"""
import faulthandler
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
OUT = Path(sys.argv[1])
WORK = Path(tempfile.mkdtemp())
os.environ["STEM_PLAYER_SETTINGS"] = str(WORK / "settings.json")
import fixture  # noqa: E402
import language  # noqa: E402
import separator  # noqa: E402

separator.LIBRARY = WORK / "library"
SONG = "song00000001"
TITLE = "夜明けのホーム"
BEAT = 60 / 112
A, E, FSM, CSM, D, BM = ((9, ""), (4, ""), (6, "m7"), (1, "m7"), (2, "maj7"), (11, "m7"))
VERSE, CHORUS = [A, E, FSM, CSM, D, A, BM, E], [D, E, CSM, FSM, BM, E, A, (9, "7")]
BARS = [A, E, FSM, D] * 2 + VERSE * 2 + [BM, CSM, D, E] * 2 + CHORUS * 2 + [D, E, CSM, FSM] * 2 + VERSE + [BM, CSM, D, E] * 2 + CHORUS * 2 + [A, E, D, A] * 2
WORDS = {9: ["まだ暗いホームのはしに立って", "白い息をひとつ数えた", "ポケットの中の古い切符は", "どこへも行かないままで",
             "始発のあかりが近づくたび", "靴ひもを結び直して", "きのうの言葉をそっとたたんで", "かばんの底にしまった",
             "ねえ 聞こえるかな", "遠くで鳴ってるベルの音", "もうすぐ ここまで来るよ"],
         57: ["改札を抜ける風の中で", "知らない街の匂いがした", "手紙の返事は書けないまま", "窓の外を見ていた",
              "ねえ 聞こえるかな", "遠くで鳴ってるベルの音", "もうすぐ ここまで来るよ"]}
WORDS[33] = WORDS[73] = ["夜明けのホームで手を振って", "名前も知らない朝へ行こう", "泣いてもいい 笑ってもいい", "線路はずっと続いてるから",
                         "夜明けのホームで待ち合わせ", "つぎの季節の駅で会おう", "おはようって言えたなら", "それだけでいい"]
SECTIONS = [("イントロ", 1, 8), ("Aメロ", 9, 24), ("Bメロ", 25, 32), ("サビ", 33, 48), ("間奏", 49, 56), ("2番", 57, 64),
            ("Bメロ", 65, 72), ("サビ", 73, 88), ("アウトロ", 89, 96)]


def build():
    folder = fixture.build(separator.LIBRARY) / SONG
    def save(name, data):
        (folder / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    at = lambda bar: (bar - 1) * 4 * BEAT
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    save("meta.json", {**meta, "title": TITLE, "artist": "見本バンド"})
    beats = [i * BEAT for i in range(len(BARS) * 4)]
    save("beats.json", {"beats": beats, "downbeats": beats[::4]})
    save("chords.json", {"key": {"root": 9, "minor": False}, "chords": [
        {"root": BARS[i // 4][0], "suffix": BARS[i // 4][1], "bass": None} for i in range(len(beats))]})
    save("chord_edits.json", {str(i): {"root": 4, "suffix": "", "bass": 8} for i in range(4, 8)})  # 2小節目を E/G♯ に直した
    save("lyrics.json", {"language": "ja", "lines": [
        {"start": at(bar + i * 2) - 0.3, "end": at(bar + i * 2) + 3.5, "text": text}
        for bar in sorted(WORDS) for i, text in enumerate(WORDS[bar])]})
    save("sections.json", [{"name": name, "start": at(first), "end": at(last + 1)} for name, first, last in SECTIONS])


build()
import app  # noqa: E402


def step(text):
    print(f"{time.strftime('%X')} {text}", flush=True)


def wait(check, seconds=30):
    for _ in range(seconds * 10):
        if value := check():
            return value
        time.sleep(0.1)
    raise TimeoutError(f"{seconds}秒待っても終わりません")


def screenshot(name):
    step(f"画像: {name}")
    if sys.platform == "darwin":
        subprocess.run(["screencapture", "-x", str(OUT / name)], timeout=30)
    else:
        subprocess.run(["powershell", "-NoProfile", "-Command", "Add-Type -AssemblyName System.Windows.Forms, System.Drawing;"
                        "$s = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds; $i = New-Object System.Drawing.Bitmap $s.Width, $s.Height;"
                        "[System.Drawing.Graphics]::FromImage($i).CopyFromScreen(0, 0, 0, 0, $i.Size);"
                        f"$i.Save('{OUT / name}')"], timeout=60)


def mac_print_panel(window):
    """印刷の画面が出たら True。画面の画像を撮ってから、取り消して閉じる。"""
    from PyObjCTools import AppHelper
    from webview.platforms.cocoa import BrowserView
    native, found = BrowserView.instances[window.uid].window, {}
    def look():
        found["panel"] = native.attachedSheet()
    def panel():
        AppHelper.callAfter(look)
        time.sleep(0.2)
        return found.get("panel")
    sheet = wait(panel)
    time.sleep(3)  # 見本の絵が出るまで
    screenshot("print-panel.png")
    AppHelper.callAfter(lambda: native.endSheet_returnCode_(sheet, 0))
    wait(lambda: panel() is None)
    return True


def run(window):
    js = window.evaluate_js
    result = {}
    try:
        step("画面を開いた")
        wait(lambda: js("typeof songs !== 'undefined' && songs.length"))
        js(f"document.querySelector('[data-song={SONG}]').click()")
        wait(lambda: js("!!(lyrics.data && sections.list?.length && chords.lines.length && !document.getElementById('print').disabled)"))
        for size in ("normal", "fit"):
            js(f"sheet.settings.size = '{size}'; document.getElementById('print').click()")
            result[size] = js("document.getElementById('print-sheet').children.length")
            time.sleep(1)
            screenshot(f"dialog-{size}.png")
            app.choose_save_path = lambda name: result.setdefault("name", name) and str(OUT / f"{size}.pdf")
            step(f"PDF に保存する: {size}")
            js("void printSheet('/pdf')")
            wait(lambda: js("!document.getElementById('print-dialog').open || document.getElementById('print-error').textContent"), 90)
            if error := js("document.getElementById('print-error').textContent"):
                raise RuntimeError(error)
        js("void addEventListener('beforeprint', () => { window.printing = true; })")
        js("document.getElementById('print').click()")
        step("印刷の画面を出す")
        js("document.getElementById('print-start').click()")
        if sys.platform == "darwin":
            result["panel"] = mac_print_panel(window)
        else:  # 印刷の画面は WebView2 の中に出る。出ている間は evaluate_js が返らないことがあるので、別のスレッドで聞く
            result["panel"] = None
            def ask():
                time.sleep(3)
                result["panel"] = bool(js("!!window.printing"))
            threading.Thread(target=ask, daemon=True).start()
            time.sleep(8)
            screenshot("print-panel.png")
    except Exception:
        result["error"] = traceback.format_exc()
        screenshot("error.png")
    (OUT / "result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    os._exit(0)  # 印刷の画面が残っていても終える


def main():
    import webview
    faulthandler.dump_traceback_later(120, exit=True)  # 止まったら、どこで待っているかを出して終える
    OUT.mkdir(parents=True, exist_ok=True)
    language.system = lambda: "ja"  # 動かすパソコンの言葉によらない
    app.library = separator.Library()
    app.reveal_file = lambda path: None
    server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    app.window = webview.create_window("Stem Player", f"http://127.0.0.1:{server.server_port}/", width=1180, height=760,
                                       background_color="#16191d")
    webview.start(run, app.window)


if __name__ == "__main__":
    main()
