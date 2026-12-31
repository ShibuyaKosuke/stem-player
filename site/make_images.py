"""紹介ページ（site/）の画像を作る。

- split.svg: 混ざった1本の音が、ボーカル・ドラム・ベース・ギターの4本に分かれていく図（ページの先頭）
- 画面写真: 架空の曲（この場で合成した音。拍・コード・歌詞・タブ譜付き）でアプリを動かし、Playwright で撮って
  WebP で保存する。モデルは使わない

すべて site/images/ に書く。使い方:
  uv run --no-project --python 3.11 --with numpy --with soundfile --with pillow --with playwright \\
    sh -c "playwright install chromium && python site/make_images.py"
"""
import io
import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

import numpy as np
import soundfile
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / "images"
RATE = 44100
BPM = 120
BEAT = 60 / BPM
BARS = 24
SECONDS = BARS * 4 * BEAT
# 架空の曲。歌詞もこのページのために書いたもの
SONGS = [
    ("demo0000001", "夜明けのハイウェイ", "Stem Player デモ"),
    ("demo0000002", "ペーパー・プラネット", "Stem Player デモ"),
    ("demo0000003", "ラストオーダー", "Stem Player デモ"),
    ("demo0000004", "雨上がりのリハーサル", "Stem Player デモ"),
]
# 1小節ずつのコード（根音, 種類）。C=0
PROGRESSION = [(9, "m"), (5, ""), (0, ""), (7, ""), (9, "m"), (5, ""), (2, "m7"), (4, "7")]
LYRICS = ["信号が青に変わるまで", "ポケットの中で数えてた", "まだ眠い街を抜けて", "ハイウェイは東へ続く",
          "窓を開けて歌おうよ", "知らない歌でかまわない", "夜明けが追いついたら", "もう一度はじめから"]
GUITAR = [40, 45, 50, 55, 59, 64]


def envelope(length, attack=0.005, decay=0.3):
    t = np.arange(length) / RATE
    return np.minimum(1, t / attack) * np.exp(-t / decay)


def dynamics(t):
    """イントロは静かに、サビ（9〜16小節、21〜24小節）は大きく。"""
    bar = t / (4 * BEAT)
    level = np.where(bar < 4, 0.45, 0.75)
    level = np.where(((bar >= 12) & (bar < 16)) | (bar >= 20), 1.0, level)
    return level


def chord_root(bar):
    return PROGRESSION[bar % len(PROGRESSION)][0]


def synth():
    """ボーカル・ドラム・ベース・ギターの、それらしい波形の音を作る。"""
    n = int(SECONDS * RATE)
    t = np.arange(n) / RATE
    rng = np.random.default_rng(7)
    stems = {name: np.zeros(n) for name in ("vocals", "drums", "bass", "guitar")}

    def add(stem, at, sound):
        start = int(at * RATE)
        end = min(n, start + len(sound))
        stems[stem][start:end] += sound[: end - start]

    for beat in range(BARS * 4):
        at = beat * BEAT
        kick = np.sin(2 * np.pi * np.linspace(90, 45, 6000).cumsum() / RATE) * envelope(6000, decay=0.08)
        if beat % 2 == 0:
            add("drums", at, kick * rng.uniform(0.7, 0.95))
            if beat % 8 == 6:  # ときどき裏にもキック
                add("drums", at + BEAT / 2, kick * 0.6)
        else:
            add("drums", at, rng.normal(0, rng.uniform(0.35, 0.55), 7000) * envelope(7000, decay=0.06))  # スネア
        for half in (0, 0.5):
            add("drums", at + half * BEAT, rng.normal(0, 0.15, 2500) * envelope(2500, decay=0.015))  # ハイハット
        bar = beat // 4
        root = 33 + chord_root(bar)  # A1 あたり
        freq = 440 * 2 ** ((root + (12 if beat % 4 == 3 else 0) - 69) / 12)
        length = int(BEAT * RATE * 0.9)
        tone = np.sin(2 * np.pi * freq * np.arange(length) / RATE)
        add("bass", at, (tone + 0.3 * np.sign(tone)) * envelope(length, decay=rng.uniform(0.2, 0.5)) * rng.uniform(0.35, 0.55))
        if beat % 2 == 0 and bar >= 2:  # ギターのストローク
            chord = [52 + chord_root(bar), 56 + chord_root(bar), 59 + chord_root(bar)]
            length = int(BEAT * 2 * RATE)
            strum = sum(np.sin(2 * np.pi * 440 * 2 ** ((p - 69) / 12) * np.arange(length) / RATE) for p in chord)
            add("guitar", at, strum * envelope(length, decay=0.5) * 0.18)
    for i in range(len(LYRICS)):  # 歌の行ごとに、長さと強さの違う音を、ゆらぎを付けて鳴らす
        at = (4 + i * 2) * 4 * BEAT
        end = at + 7.5 * 4 * BEAT / 4 * 2
        while at < end:
            beats = rng.choice([0.5, 0.5, 1, 1, 1.5, 2])
            length = int(beats * BEAT * RATE * 0.92)
            tt = np.arange(length) / RATE
            pitch = 64 + rng.integers(0, 10)
            freq = 440 * 2 ** ((pitch - 69) / 12) * (1 + 0.008 * np.sin(2 * np.pi * 5.5 * tt))
            shape = np.minimum(1, tt / 0.04) * np.minimum(1, (tt[-1] - tt) / 0.08 + 0.05) * (0.8 + 0.2 * np.sin(2 * np.pi * 1.3 * tt))
            voice = (np.sin(2 * np.pi * np.cumsum(freq) / RATE) + 0.04 * rng.normal(size=length)) * shape
            add("vocals", at, voice * rng.uniform(0.18, 0.4))
            at += beats * BEAT
    level = dynamics(t)
    return {name: np.clip(sound * level, -1, 1) for name, sound in stems.items()}


def tab_notes():
    """ギターのリフ（コードの根音から、弦とフレットで）。"""
    notes = []
    for bar in range(2, BARS):
        root = 52 + chord_root(bar)
        for k, step in enumerate((0, 7, 12, 7)):
            pitch = root + step
            string = next(s for s in range(6, 0, -1) if 0 <= pitch - GUITAR[6 - s] <= 12)
            start = (bar * 4 + k) * BEAT
            notes.append({"start": round(start, 3), "end": round(start + BEAT * 0.9, 3), "pitch": pitch,
                          "string": string, "fret": pitch - GUITAR[6 - string]})
    return notes


def build_library(library):
    stems = synth()
    beats = [round(i * BEAT, 3) for i in range(BARS * 4)]
    chords = [{"root": PROGRESSION[i // 4 % len(PROGRESSION)][0], "suffix": PROGRESSION[i // 4 % len(PROGRESSION)][1],
               "bass": None} for i in range(len(beats))]
    lines = [{"start": round((4 + i * 2) * 4 * BEAT, 3), "end": round((4 + i * 2) * 4 * BEAT + 8 * BEAT - 0.2, 3),
              "text": text} for i, text in enumerate(LYRICS)]
    notes = tab_notes()
    for n, (song_id, title, artist) in enumerate(SONGS):
        folder = library / song_id
        (folder / "stems").mkdir(parents=True)
        for name, sound in stems.items():
            soundfile.write(folder / "stems" / f"{name}.flac", np.stack([sound, sound * 0.96], 1), RATE, subtype="PCM_16")
        meta = {"id": song_id, "title": title, "artist": artist, "model": "htdemucs", "source": "source.mp3",
                "created": 100 - n, "stems": list(stems), "status": "done", "progress": 100, "error": None,
                "beats": "done", "first_beat": None, "bar_scale": 1, "chords": "done", "lyrics": "done",
                "lyrics_progress": 100, "tab": "done", "tab_progress": 100, "bass_tab": None}
        (folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        (folder / "beats.json").write_text(json.dumps({"beats": beats, "downbeats": beats[::4]}))
        (folder / "chords.json").write_text(json.dumps({"key": {"root": 0, "minor": False}, "chords": chords}))
        (folder / "lyrics.json").write_text(json.dumps({"language": "ja", "lines": lines}, ensure_ascii=False), encoding="utf-8")
        (folder / "tab.json").write_text(json.dumps({"instrument": "guitar", "tuning": GUITAR, "tuning_name": "standard",
                                                     "capo": 0, "notes": notes}))
        (folder / "sections.json").write_text(json.dumps(
            [{"name": "Aメロ", "start": 8.0, "end": 24.0}, {"name": "サビ", "start": 24.0, "end": 32.0},
             {"name": "ラストのサビ", "start": 40.0, "end": 48.0}], ensure_ascii=False), encoding="utf-8")
    (library / "setlists.json").write_text(json.dumps(
        [{"id": "live", "name": "12月のライブ", "songs": [s[0] for s in SONGS]}], ensure_ascii=False), encoding="utf-8")


LANES = [("ボーカル", "#ef7d95"), ("ドラム", "#f2b84b"), ("ベース", "#6fb7e9"), ("ギター", "#8fce7a")]  # アプリと同じ色


def split_svg():
    """左から来た1本の波形が、途中で4本のパートに分かれていく図。波形はアプリと同じく、縦の棒を並べたもの。"""
    width, height, step = 1200, 340, 5
    bars = width // step
    lane_y = [52 + k * 78 for k in range(4)]
    start, end = int(bars * 0.30), int(bars * 0.47)  # この間で分かれる
    rng = np.random.default_rng(3)
    x = np.arange(bars)
    envelopes = [
        np.clip(np.sin(x / 9.0) * 0.6 + 0.35, 0, 1) * (0.55 + 0.45 * rng.random(bars)) * (np.sin(x / 31.0) > -0.55),
        np.where(x % 8 == 0, 1.0, np.where(x % 8 == 4, 0.75, 0.18 + 0.1 * rng.random(bars))),
        0.35 + 0.3 * np.abs(np.sin(x * np.pi / 8)) + 0.08 * rng.random(bars),
        np.maximum(0.12, np.exp(-(x % 16) / 6.0)) * (0.7 + 0.3 * rng.random(bars)),
    ]
    half = 30
    lines = []
    for i in range(bars):
        cx = i * step + 2
        if i < start:  # 混ざった音
            amp = min(1, sum(e[i] for e in envelopes) / 2.4) * 74
            lines.append(f'<path d="M{cx} {170 - amp:.1f}V{170 + amp:.1f}" stroke="#e8eaec"/>')
            continue
        t = min(1, (i - start) / (end - start))
        t = t * t * (3 - 2 * t)  # なめらかに
        for (name, color), y, envelope in zip(LANES, lane_y, envelopes):
            cy = 170 + (y - 170) * t
            amp = envelope[i] * half * (0.55 + 0.45 * t)
            opacity = 0.55 + 0.45 * t
            lines.append(f'<path d="M{cx} {cy - amp:.1f}V{cy + amp:.1f}" stroke="{color}" stroke-opacity="{opacity:.2f}"/>')
    labels = "".join(f'<text x="{end * step + 14}" y="{y - half - 6}" fill="{color}">{name}</text>'
                     for (name, color), y in zip(LANES, lane_y))
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" '
           f'aria-label="混ざった1本の音が、ボーカル・ドラム・ベース・ギターの4本に分かれていく図">'
           f'<g stroke-width="3" stroke-linecap="round">{"".join(lines)}</g>'
           f'<g font-family="Zen Kaku Gothic New, Hiragino Sans, sans-serif" font-size="15" font-weight="700">{labels}</g></svg>')
    OUT.mkdir(exist_ok=True)
    (OUT / "split.svg").write_text(svg, encoding="utf-8")
    print(f"split.svg {len(svg) // 1024}KB")


OG_HTML = """<!doctype html><html lang="ja"><head><meta charset="utf-8">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Zen+Kaku+Gothic+New:wght@700;900&display=block">
<style>
body { margin:0; width:1200px; height:630px; background:#16191d; color:#e8eaec; overflow:hidden;
  font-family:"Zen Kaku Gothic New", sans-serif; }
.brand { position:absolute; left:72px; top:60px; display:flex; align-items:center; gap:16px; font-weight:700; font-size:34px; }
.brand img { width:52px; height:52px; border-radius:12px; }
h1 { position:absolute; left:72px; top:132px; margin:0; font-weight:900; font-size:64px; line-height:1.22; }
.split { position:absolute; left:72px; bottom:30px; width:960px; }
</style></head><body>
<div class="brand"><img src="ICON">Stem Player</div>
<h1>好きな曲を、<br>パートに分けて練習する。</h1>
<img class="split" src="SPLIT">
</body></html>"""


def og_image(browser):
    """SNS でリンクを共有したときのカード画像（1200×630）。"""
    page = browser.new_page(viewport={"width": 1200, "height": 630})
    html = OG_HTML.replace("ICON", (OUT / "icon.svg").as_uri()).replace("SPLIT", (OUT / "split.svg").as_uri())
    work = Path(tempfile.mkdtemp())
    (work / "og.html").write_text(html, encoding="utf-8")
    page.goto((work / "og.html").as_uri())
    page.wait_for_function("document.fonts.status === 'loaded' && [...document.images].every(i => i.complete)")
    page.wait_for_timeout(300)
    Image.open(io.BytesIO(page.screenshot())).convert("RGB").save(OUT / "og.png", optimize=True)
    print(f"og.png {(OUT / 'og.png').stat().st_size // 1024}KB")
    page.close()
    shutil.rmtree(work, ignore_errors=True)


def save(page, name, clip=None):
    png = page.screenshot(clip=clip)
    image = Image.open(io.BytesIO(png)).convert("RGB")
    OUT.mkdir(exist_ok=True)
    image.save(OUT / f"{name}.webp", "WEBP", quality=82, method=6)
    print(f"{name}.webp {image.size} {(OUT / f'{name}.webp').stat().st_size // 1024}KB")


def main():
    split_svg()
    from playwright.sync_api import sync_playwright
    work = Path(tempfile.mkdtemp())
    os.environ["STEM_PLAYER_SETTINGS"] = str(work / "settings.json")
    sys.path.insert(0, str(ROOT))
    import separator
    separator.LIBRARY = work / "library"
    build_library(separator.LIBRARY)
    import app
    separator.save_settings(update_check=False)  # 新しい版のお知らせを写さない
    app.library.shutdown()
    app.library = separator.Library()
    server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/"
    try:
        with sync_playwright() as p:
            options = {"executable_path": os.environ["STEM_PLAYER_CHROME"]} if os.environ.get("STEM_PLAYER_CHROME") else {}
            browser = p.chromium.launch(**options)
            og_image(browser)
            page = browser.new_page(viewport={"width": 1360, "height": 860}, device_scale_factor=2)
            page.goto(url)
            page.click(f"[data-song={SONGS[0][0]}]")
            page.wait_for_function("player.tracks.length && bars.list.length && chords.lines.length && lyrics.data")
            page.wait_for_function("sections.list?.length")
            # いつもの画面: サビをリピートし、ギターをミュートして、少し遅く
            page.evaluate("applySection(1); player.seek(27.1); player.setRate(0.85); showTempo()")
            page.locator(".lane .mute").nth(3).click()
            page.wait_for_timeout(400)
            save(page, "main")
            # タブ譜
            if page.evaluate("document.getElementById('tab').hidden"):
                page.click("#tab-toggle")
            page.wait_for_selector("#tab-staff:not([hidden])")
            page.evaluate("player.seek(26.3)")
            page.wait_for_timeout(300)
            box = page.locator("#tab").bounding_box()  # コード・歌詞・タブ譜の所だけ
            save(page, "tab", {"x": 260, "y": 54, "width": 1100, "height": box["y"] + box["height"] - 54})
            page.click("#tab-toggle")
            # 印刷・PDF の譜面（紙の上から、最後の行まで）
            page.click("#print")
            page.wait_for_selector("#print-preview .paper")
            page.wait_for_timeout(300)
            paper = page.locator("#print-preview .paper").first.bounding_box()
            row = page.locator("#print-preview .sheet-row").last.bounding_box()
            save(page, "print", {**paper, "height": row["y"] + row["height"] + 24 - paper["y"]})
            page.keyboard.press("Escape")
            # 曲のメニュー（Wiki で使う。一覧の所だけ）
            page.click(f"[data-tool=more][data-for={SONGS[0][0]}]")
            page.hover("#rename")
            box = page.locator("#song-menu").bounding_box()
            save(page, "menu", {"x": 0, "y": 112, "width": box["x"] + box["width"] + 24, "height": box["y"] + box["height"] + 24 - 112})
            page.keyboard.press("Escape")
            # ステージ（セットリストの順）
            page.select_option("#setlist", "live")
            page.click("#stage-open")
            page.evaluate("player.seek(41.2)")
            page.wait_for_timeout(400)
            save(page, "stage")
            browser.close()
    finally:
        server.shutdown()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
