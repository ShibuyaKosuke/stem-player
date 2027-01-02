"""画面のテスト。テスト用のライブラリ（tests/fixture.py）でサーバーを立て、ブラウザ（Playwright の Chromium）で操作する。

Playwright がなければ飛ばす。手元で動かすとき:
  uv run --no-project --python 3.11 --with playwright --with numpy --with soundfile --with av \\
    sh -c "playwright install chromium && python -m unittest tests.test_ui"
Chromium の代わりに手元の Chrome を使うときは、STEM_PLAYER_CHROME にその場所を入れる。
STEM_PLAYER_JS_COVERAGE にファイルの場所を入れると、画面で実行された JavaScript の行を lcov の形で書く（CI のカバー率）。
"""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import separator  # noqa: E402

_empty = Path(tempfile.mkdtemp())
separator.LIBRARY = _empty
os.environ.setdefault("STEM_PLAYER_SETTINGS", str(_empty / "settings.json"))
import app  # noqa: E402
import fixture  # noqa: E402
import language  # noqa: E402
import winmenu  # noqa: E402
import jscoverage  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None
try:
    import av  # noqa: F401
except ImportError:
    av = None

SONG = "song00000001"


@unittest.skipUnless(sync_playwright, "Playwright がないため")
class UiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.library.shutdown()
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.server.daemon_threads = True
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/"
        cls.coverage = jscoverage.Collector() if os.environ.get("STEM_PLAYER_JS_COVERAGE") else None
        cls.playwright = sync_playwright().start()
        options = {"args": ["--autoplay-policy=no-user-gesture-required"]}
        if os.environ.get("STEM_PLAYER_CHROME"):
            options["executable_path"] = os.environ["STEM_PLAYER_CHROME"]
        try:
            cls.browser = cls.playwright.chromium.launch(**options)
        except Exception as e:  # ブラウザを入れていない
            cls.playwright.stop()
            raise unittest.SkipTest(f"ブラウザを起動できません: {e}")

    @classmethod
    def tearDownClass(cls):
        if cls.coverage:
            cls.coverage.write_lcov(os.environ["STEM_PLAYER_JS_COVERAGE"])
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(_empty, ignore_errors=True)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.original = separator.LIBRARY
        separator.LIBRARY = fixture.build(self.tmp / "library")
        app.library = separator.Library()
        self.latest = mock.patch.object(app.updates, "fetch_latest", return_value="0.0.1")  # GitHub につながない
        self.latest.start()
        self.addCleanup(self.latest.stop)
        separator.settings_path().unlink(missing_ok=True)
        system = mock.patch.object(language, "system", lambda: "ja")  # 動かすパソコンの言葉によらない
        system.start()
        self.addCleanup(system.stop)
        self.page = self.browser.new_page(viewport={"width": 1280, "height": 820}, accept_downloads=True)
        self.page.set_default_timeout(15000)
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.dialogs = []
        self.page.on("dialog", lambda d: (self.dialogs.append(d.message), d.accept()))
        if self.coverage:
            self.cdp = self.page.context.new_cdp_session(self.page)
            self.cdp.send("Profiler.enable")
            self.cdp.send("Profiler.startPreciseCoverage", {"callCount": True, "detailed": True})
        self.page.goto(self.url)

    def tearDown(self):
        if self.coverage:
            self.coverage.add(self.cdp.send("Profiler.takePreciseCoverage"))
        self.page.close()
        separator.LIBRARY = self.original
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.assertEqual(self.errors, [], "画面でエラーが起きた")

    # ---- 手伝い ----
    def open_song(self, song_id=SONG):
        self.page.click(f"[data-song={song_id}]")
        self.page.wait_for_function(f"player.tracks.length && currentSong()?.id === '{song_id}' && bars.list.length")

    def js(self, expression):
        return self.page.evaluate(expression)

    def text(self, selector):
        return self.page.text_content(selector)

    def song_file(self, name, song_id=SONG):
        path = separator.LIBRARY / song_id / name
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def show_tab(self):
        self.page.wait_for_selector("#tab-toggle:not([hidden])")
        if self.js("document.getElementById('tab').hidden"):
            self.page.click("#tab-toggle")
        self.page.wait_for_selector("#tab-edit:not([hidden])")

    def ask_name(self, name):
        self.page.wait_for_selector("#name-dialog[open]")
        self.page.fill("#name-first", name)
        self.page.click("#name-form .primary")
        self.page.wait_for_selector("#name-dialog[open]", state="detached")

    # ---- 言葉 ----
    def japanese(self):
        """画面に残っている日本語（文字と、title などの説明）。言葉の選択肢と、曲の名前・歌詞などの中身は除く。"""
        return self.js("""() => {
          const japanese = /[\\u3000-\\u30ff\\u4e00-\\u9fff\\uff00-\\uffef]/, found = [];
          const keep = e => e.closest('script, style, #settings-language') || e.textContent === 'Language / 言語';
          const texts = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
          while (texts.nextNode()) if (!keep(texts.currentNode.parentElement)) found.push(texts.currentNode.data.trim());
          for (const e of document.querySelectorAll('[title], [aria-label], [placeholder]')) {
            if (!keep(e)) found.push(...['title', 'aria-label', 'placeholder'].map(name => e.getAttribute(name) ?? ''));
          }
          return [...new Set(found)].filter(text => japanese.test(text));
        }""")

    def choose_language(self, value, title):
        """設定で言葉を選ぶ。画面が読み込み直されるまで待つ。"""
        self.js("window.before = true")
        self.page.click("#settings")
        self.page.select_option("#settings-language", value)
        self.page.wait_for_function(f"!window.before && typeof player !== 'undefined' && player.tracks.length && $('sort').options[0].text === '{title}'")

    def test_english(self):
        for song_id, title, artist in fixture.SONGS:  # 曲の名前などは英語にして、画面の言葉だけを見る
            meta = self.song_file("meta.json", song_id)
            meta.update(title=f"Song {song_id[-1]}", artist=artist and "Band")
            if song_id == "song00000003":
                meta.update(status="error", error="分割に失敗しました: 音声として読み込めませんでした。対応形式のファイルか確認してください")
            (separator.LIBRARY / song_id / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
            (separator.LIBRARY / song_id / "lyrics.json").write_text(json.dumps(
                {"language": "en", "lines": [{"start": 1, "end": 3, "text": "first line"}, {"start": 4, "end": 6, "text": "second line"}]}))
        (separator.LIBRARY / "setlists.json").write_text('[{"id": "live", "name": "Gig", "songs": ["song00000001"]}]')
        app.library.rescan(force=True)
        files = lambda: {str(p.relative_to(separator.LIBRARY)): p.read_bytes() for p in separator.LIBRARY.rglob("*.json")
                         if p.name != "mixer.json"}  # 途中でキーを変えるので、別に見る
        self.page.reload()
        self.open_song()
        self.assertEqual((self.text("#add"), self.js("document.documentElement.lang")), ("曲を追加…", "ja"))
        before = files()
        with mock.patch.object(app, "menu") as menu:
            self.choose_language("en", "Newest first")
            menu.rebuild.assert_called_once_with()  # メニューバーも作り直す
        self.assertEqual(separator.load_settings()["language"], "en")
        self.assertEqual(self.js("currentSong().id"), SONG, "開いていた曲を開き直す")
        self.page.wait_for_function("lyrics.data && sections.list && tab.data && chords.lines.length")
        self.assertEqual((self.text("#add"), self.text("#play"), self.text("[data-stem=vocals] strong")), ("Add songs…", "Play", "Vocals"))
        self.assertEqual(self.text("#song-key"), "Key: C major (estimated)")
        self.assertEqual(self.js("document.documentElement.lang"), "en")
        self.assertEqual(self.japanese(), [])
        # いろいろな画面を開いて、日本語が残っていないか
        self.js("player.setLoop({ start: 2, end: 6, on: true }); showLoop(); showSections(); changeKey(1)")
        for name, code in {"書き出し": "openExport()", "MIDI": "$('export-dialog').close(); openExport(); document.querySelector('[value=mid]').click()",
                           "印刷": "openPrint()", "区間": "openSections()", "区間の保存": "addSection()", "セットリスト": "openSongSetlists(currentSong())",
                           "名前": "renameSong(currentSong())", "コード": "openChordEdit()", "キー": "openKeyEdit()", "歌詞": "openLyrics()",
                           "歌詞の手直し": "editLyrics()", "貼り付け": "openPaste(); applyPaste()", "ステージ": "openStage(); showStage()",
                           "タブ譜の手直し": "closeStage(); stopEditingLyrics(); startTabEdit()", "ベース": "stopTabEdit(); chooseTab('bass')",
                           "最高音質": "$('model').append(new Option('', BEST)); $('model').value = BEST; $('model').onchange()",
                           "曲のメニュー": "openSongMenu(currentSong(), 9, 9)"}.items():
            with self.subTest(name):
                self.js(f"document.querySelectorAll('dialog[open]').forEach(d => d.close()); {code}; 0")
                self.page.wait_for_timeout(100)
                self.assertEqual(self.japanese(), [])
        self.js("closeSongMenu()")
        self.assertEqual(self.js("menuState().items.play.title"), "Play")
        # 保存されている日本語のエラーと、サーバーが断った理由も英語で出す。保存されている内容は変えない
        self.page.click("[data-song=song00000003]")
        self.page.wait_for_function("document.querySelector('#message').textContent.startsWith('Splitting failed: Couldn’t read this as audio.')")
        self.js("changeLibrary('relative/folder')")
        self.page.wait_for_function("document.querySelector('#settings-error').textContent.startsWith('Enter a full folder path')")
        self.open_song()
        self.assertEqual(before, files(), "言葉を変えても、保存されている曲のデータは変わらない")
        self.choose_language("auto", "追加が新しい順")
        self.assertEqual(self.text("#song-key"), "キー: C → D♭ メジャー（推定）", "英語の画面で変えたキーを引き継ぐ")
        self.assertEqual(before, files())

    def test_language_while_busy(self):
        self.open_song()
        self.page.click("#settings")
        self.js("adding = 1")  # 曲を追加している途中で読み込み直すと、残りが追加されない
        self.page.select_option("#settings-language", "en")
        self.page.wait_for_function("document.querySelector('#settings-error').textContent.includes('終わってから')")
        self.assertEqual(self.page.input_value("#settings-language"), "auto")
        self.assertNotIn("language", separator.load_settings())
        # 言語を保存できなければ、直している途中のタブ譜も残る
        self.js("adding = 0; $('settings-dialog').close(); startTabEdit(); changeTab(draft => ({ draft: draft.slice(1), selected: null }))")
        draft = self.js("tab.editing.draft.length")
        self.page.click("#settings")
        with mock.patch.object(app.language, "choose", side_effect=OSError):
            self.page.select_option("#settings-language", "en")
            self.page.wait_for_function("document.querySelector('#settings-error').textContent.includes('設定を保存できませんでした')")
        self.assertIn("保存せずにやめますか", self.dialogs[-1])
        self.assertEqual(self.js("[tab.editing.draft.length, tabChanged(), $('settings-language').disabled]"), [draft, True, False])

    def test_language_keeps_mixer(self):
        self.open_song()
        # 変えた直後の音量を保存してから読み込み直す。保存を待つ間は、選び直せない
        self.js("changeKey(2); window.before = true; changeLanguage('en'); 0")
        self.assertTrue(self.js("$('settings-language').disabled"))
        self.page.wait_for_function("!window.before && typeof player !== 'undefined' && player.tracks.length && player.key === 2")
        self.assertEqual(self.text("#play"), "Play")

    def test_language_waits_for_folder(self):
        self.js("""window.finish = null; addDropped({ files: [], items: [{ webkitGetAsEntry: () => (
            { name: 'アルバム', isDirectory: true, createReader: () => ({ readEntries: done => { window.finish = () => done([]); } }) }) }] }); 0""")
        self.page.wait_for_function("window.finish !== null")
        self.assertEqual(self.js("[adding, notice]"), [1, ""])
        self.js("finish()")
        self.page.wait_for_function("!adding")

    # ---- 曲の一覧と再生 ----
    def test_open_and_play(self):
        self.assertEqual(self.page.locator("[data-song]").count(), 3)
        self.open_song()
        self.assertEqual(self.js("player.tracks.map(t => t.stem)"), list(fixture.STEMS))
        self.assertAlmostEqual(self.js("player.duration"), fixture.SECONDS, delta=0.05)
        self.page.click("#play")
        self.page.wait_for_function("player.position > 0.3")
        self.assertEqual(self.text("#play"), "一時停止")
        self.page.click("#play")
        self.page.wait_for_function("!player.playing")

    def test_menu_bar(self):
        # macmenu.py（AppKit が要る）と winmenu.py の項目と、画面の操作の番号がそろっているか
        source = (Path(app.__file__).parent / "macmenu.py").read_text(encoding="utf-8")
        names = set(re.findall(r'\("[^"]+", "([a-z][a-z-]*)"', source))
        self.assertEqual(names, set(self.js("Object.keys(MENU)")) - {"section"})
        self.assertEqual(winmenu.names(), names, "Windows も Mac と同じ操作")
        can = lambda name: self.js(f"menuState().items['{name}'].can")
        self.assertTrue(can("add"))
        self.assertFalse(can("play"), "曲を開いていない")
        self.open_song()
        for name, state in (("loop", "player.loop.on"), ("metronome", "player.metronome"), ("count-in", "player.countIn"),
                            ("loop-count", "player.loopCount")):
            self.js(f"runMenu('{name}')")
            self.assertTrue(self.js(state), name)
            self.assertTrue(self.js(f"menuState().items['{name}'].on"), name)
        self.js("runMenu('faster'); runMenu('key-up')")
        self.assertEqual(self.js("[player.rate, player.key]"), [1.05, 1])
        self.js("runMenu('speed-reset'); runMenu('key-reset')")
        self.assertEqual(self.js("[player.rate, player.key]"), [1, 0])
        self.js("runMenu('section-save')")
        self.assertFalse(can("play"), "名前の入力中は、後ろの操作をさせない")
        self.js("runMenu('loop')")
        self.assertTrue(self.js("player.loop.on"))
        self.ask_name("サビ")
        self.page.wait_for_function("menuState().sections.length === 1 && menuState().sections[0].on")
        self.js("player.setLoop(null); runMenu('section:0')")
        self.assertTrue(self.js("player.loop.on"))
        self.js("runMenu('lyrics-toggle')")
        self.assertFalse(self.js("menuState().items['lyrics-toggle'].on"))
        self.js("runMenu('stage')")
        self.assertEqual((can("play"), can("export"), can("stage")), (True, False, True), "ステージでは、再生の操作だけ")
        self.js("runMenu('stage')")
        self.assertFalse(self.js("stage.open"))
        with mock.patch.object(app, "menu") as menu:
            self.js("connectMenu()")
            for _ in range(50):
                if menu.update.called:
                    break
                self.page.wait_for_timeout(50)
            self.assertIn("items", menu.update.call_args[0][0])

    def test_update_notice(self):
        self.page.wait_for_function("update !== null")
        self.assertTrue(self.page.is_hidden("#update"), "最新なら出さない")
        app.updates.fetch_latest.return_value = "99.0.0"
        with mock.patch.object(app.webbrowser, "open") as browser:
            self.js("runMenu('check-update')")  # 確かめる画面が出て、開く
            self.page.wait_for_selector("#update")
            self.assertIn("99.0.0", self.text("#update-text"))
            for _ in range(50):
                if browser.called:
                    break
                self.page.wait_for_timeout(50)
            browser.assert_called_once_with(f"{app.updates.RELEASES}/latest")
            self.assertIn("99.0.0", self.dialogs[-1])
            self.page.click("#update-open")
            self.page.wait_for_timeout(200)
            self.assertEqual(browser.call_count, 2)
        self.page.click("#update-skip")
        self.page.wait_for_selector("#update", state="hidden")
        self.page.reload()
        self.page.wait_for_function("update !== null")
        self.assertTrue(self.page.is_hidden("#update"), "見送った版は、起動し直しても出さない")
        self.page.click("#settings")
        self.page.uncheck("#settings-update")
        self.page.wait_for_function("update.enabled === false")
        self.assertIs(separator.load_settings()["update_check"], False)

    def test_share_to_mobile(self):
        self.page.click("#settings")
        with mock.patch("app.webbrowser.open") as opened:
            self.page.click("#share-about")
            self.page.wait_for_timeout(300)
        opened.assert_called_once_with("https://shibuyakosuke.github.io/stem-player/#mobile")
        with mock.patch("share.addresses", return_value=["127.0.0.1"]):
            self.page.click("#share-open")
            self.page.wait_for_selector("#share-code svg")
        self.assertTrue(app.share.status()["active"])
        app.share.sent[SONG] = "一曲目"
        self.page.wait_for_function("document.getElementById('share-status').textContent.includes('1曲を送りました')")
        self.page.keyboard.press("Escape")  # 閉じたら、送るのをやめる
        self.page.wait_for_function("!document.querySelector('#share-code svg')")
        for _ in range(50):
            if not app.share.status()["active"]:
                break
            self.page.wait_for_timeout(100)
        self.assertFalse(app.share.status()["active"])

    def test_windows_menu_keys(self):
        # Windows では、Ctrl のショートカットを画面が受け取る（WebView2 で押したキーは、メニューバーに届かない）
        self.open_song()
        self.js(f"connectMenu({json.dumps(winmenu.KEYS)})")
        self.page.keyboard.press("Control+]")
        self.page.keyboard.press("Control+Shift+]")
        self.assertEqual(self.js("[player.rate, player.key]"), [1.05, 1])
        self.page.keyboard.press("Control+[")
        self.page.keyboard.press("Control+Shift+[")
        self.assertEqual(self.js("[player.rate, player.key]"), [1, 0])
        self.page.keyboard.press("Control+f")
        self.assertEqual(self.js("document.activeElement.id"), "search")
        self.page.keyboard.press("Control+Shift+S")
        self.assertTrue(self.js("stage.open"))
        self.page.keyboard.press("Control+Shift+S")
        self.assertFalse(self.js("stage.open"))
        windows = []
        self.page.route("**/api/window", lambda route: (windows.append(route.request.post_data_json),
                                                        route.fulfill(json={"ok": True})))
        self.page.keyboard.press("F11")
        for _ in range(50):
            if windows:
                break
            self.page.wait_for_timeout(50)
        self.assertEqual(windows, [{"action": "fullscreen"}])
        self.assertEqual(self.js("keyName({ key: '<', ctrlKey: true, shiftKey: true, altKey: false })"), "Ctrl+Shift+,")

    def test_add_folder(self):
        folder = self.tmp / "アルバム"
        for name in ("10 終わり.wav", "2 始まり.wav", "disc2/1 続き.wav", "表紙.jpg", "買った曲.m4p", "lib/abc/meta.json",
                     "lib/abc/source.mp3", "lib/abc/stems/bass.flac"):
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(b"RIFF....")
        titles = ["2 始まり", "10 終わり", "1 続き"]
        added = lambda: [s["title"] for s in sorted(app.library.list(), key=lambda s: s["created"])][3:]
        with mock.patch.object(separator.Library, "_enqueue"), mock.patch.object(app, "chosen_folder", None):
            # アプリのウィンドウ
            with mock.patch.object(app, "window", object()), mock.patch.object(app, "choose_folder", return_value=str(folder)):
                self.page.click("#add-folder")
                self.page.wait_for_function("songs.length === 6 && !notice")
            self.assertIn("「アルバム」の中の3曲を追加しますか", self.dialogs[-1])
            self.assertIn("著作権保護（DRM）付きの1個", self.dialogs[-1])
            self.assertEqual(added(), titles, "名前の順（数字は数の大きさ）に追加し、ライブラリの中のステムは除く")
            self.assertEqual(self.js("songs.find(s => s.id === selected).title"), titles[0])
            # ブラウザで開いているとき
            with self.page.expect_file_chooser() as chooser:
                self.page.click("#add-folder")
            chooser.value.set_files(folder)
            self.page.wait_for_function("songs.length === 9 && !notice")
            self.assertEqual(added()[3:], titles)
            # ドロップ
            self.js("""() => {
              const file = name => ({ name, isDirectory: false, file: ok => ok(new File(['RIFF'], name)) });
              const dir = (name, ...batches) => ({ name, isDirectory: true, createReader: () => ({ readEntries: ok => ok(batches.shift() ?? []) }) });
              const root = dir('ライブ', [file('a.mp3'), file('.b.mp3')], [dir('2日目', [file('c.mp3')])]);
              addDropped({ items: [{ webkitGetAsEntry: () => root }], files: [new File([], 'ライブ')] });
            }""")
            self.page.wait_for_function("songs.length === 11 && !notice")
            self.assertEqual(sorted(added()[6:]), ["a", "c"])
            # 曲のないフォルダ
            self.js("addFolder('空', [{ path: '表紙.jpg' }])")
            self.assertIn("追加できる曲がありません", self.dialogs[-1])

    def test_best_quality(self):
        options = "[...document.getElementById('model').options].map(o => o.value)"
        with mock.patch.object(separator, "best_unavailable", lambda: "使えません"), \
                self.page.expect_response("**/api/models") as response:
            self.page.reload()
        response.value.finished()
        self.assertNotIn("stem_fission_small", self.js(options), "使えないパソコンでは選べない")
        with mock.patch.object(separator, "best_unavailable", lambda: None):
            self.page.reload()
            self.page.wait_for_function(f"{options}.includes('stem_fission_small')")
        self.assertEqual((self.js("document.getElementById('model').value"), self.page.is_visible("#model-note")),
                         ("htdemucs_6s", False), "最初の設定は変えない")
        self.page.select_option("#model", "stem_fission_small")
        for text in ("メモリを約11GB", "約3分", "約1.8GB"):
            self.assertIn(text, self.text("#model-note"))
        self.page.select_option("#model", "htdemucs")
        self.assertFalse(self.page.is_visible("#model-note"))
        # ダウンロードと分割の進み具合
        with app.library.lock:
            app.library.queued.add(SONG)  # このパソコンが処理していることにして、読み直させない
            song = app.library.songs[SONG]
            song.update(status="processing", model="stem_fission_small", progress=0, download_progress=35)
        self.page.wait_for_function(f"document.querySelector('[data-song={SONG}]').textContent.includes('モデルをダウンロード中 35%')")
        self.page.click(f"[data-song={SONG}]")
        self.page.wait_for_function("document.getElementById('message').textContent.includes('ダウンロードしています… 35%')")
        with app.library.lock:
            song.pop("download_progress")
            song["progress"] = 12
        self.page.wait_for_function("document.getElementById('message').textContent.includes('分割しています… 12%')")
        with app.library.lock:
            song.update(status="done", progress=100)
        self.page.wait_for_function(f"document.querySelector('[data-song={SONG}]').textContent.includes('4パート最高音質')")

    def test_search_and_setlist(self):
        self.page.fill("#search", "二曲")
        self.page.wait_for_function("document.querySelectorAll('[data-song]').length === 1")
        self.page.fill("#search", "")
        self.page.select_option("#setlist", "live")
        self.page.wait_for_function("document.querySelectorAll('[data-song]').length === 2")
        self.assertEqual(self.js("[...document.querySelectorAll('[data-song]')].map(b => b.dataset.song)"),
                         ["song00000003", SONG], "セットリストの並び")

    def test_setlist_changed_on_another_computer(self):
        self.page.wait_for_function("document.querySelector('#setlist').options.length === 2")
        path = separator.LIBRARY / "setlists.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data[0]["songs"].append("song00000002")
        path.write_text(json.dumps([*data, {"id": "b", "name": "別のパソコンで作った", "songs": []}]), encoding="utf-8")
        self.page.wait_for_function("document.querySelector('#setlist').options.length === 3")
        self.page.select_option("#setlist", "live")
        self.page.wait_for_function("document.querySelectorAll('[data-song]').length === 3")

    def test_song_changed_on_another_computer_while_renaming(self):
        path = separator.LIBRARY / SONG / "meta.json"
        self.page.wait_for_selector("[data-song]")
        self.song_menu(SONG, "#rename")
        meta = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**meta, "artist": "ほかのパソコンで変えた", "first_beat": 1.0}), encoding="utf-8")
        self.page.wait_for_function(f"songs.find(s => s.id === '{SONG}').artist === 'ほかのパソコンで変えた'")
        self.ask_name("こちらの名前")
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((saved["title"], saved["artist"], saved["first_beat"]), ("こちらの名前", "ほかのパソコンで変えた", 1.0))

        self.song_menu(SONG, "#rename")
        path.write_text('{"id": ', encoding="utf-8")  # 同期の途中
        self.page.fill("#name-first", "もう一度")
        self.page.click("#name-form .primary")
        self.page.wait_for_function("document.querySelector('#name-error').textContent.includes('meta.json')")
        self.assertEqual(path.read_text(encoding="utf-8"), '{"id": ', "上書きしない")

    def test_library_unavailable(self):
        self.page.wait_for_selector("[data-song]")
        with mock.patch.object(separator, "LIBRARY", self.tmp / "disk" / "library"), \
                mock.patch.object(separator, "load_settings", lambda: {"library": str(separator.LIBRARY)}):
            self.page.wait_for_function("document.querySelector('#message').textContent.includes('使えません')")
            self.page.click("#message button")
            self.page.wait_for_selector("#settings-dialog[open]")
        self.page.wait_for_function("document.querySelectorAll('[data-song]').length === 3")  # つなぎ直した

    def song_menu(self, song_id, item):
        self.page.click(f"[data-tool=more][data-for={song_id}]")
        self.page.click(f"#song-menu {item}")

    def test_song_menu(self):
        other = "song00000002"
        self.open_song()
        self.song_menu(other, "#rename")  # 開いていない曲の名前を変える
        self.ask_name("新しい名前")
        self.page.wait_for_function(f"songs.find(s => s.id === '{other}').title === '新しい名前'")
        self.assertEqual(self.js("currentSong().id"), SONG, "開いている曲は変わらない")
        self.assertEqual(self.text("#title"), self.js("currentSong().title"))
        self.song_menu(other, "#song-setlists")
        self.page.check("#setlists-checks input")
        self.page.wait_for_function(f"library.setlists[0].songs.includes('{other}')")
        self.page.click("#setlists-close")
        self.page.click(f"[data-song={other}]", button="right")  # 右クリックでも開く
        self.page.keyboard.press("Escape")
        self.assertTrue(self.page.is_hidden("#song-menu"))
        self.page.select_option("#setlist", "live")  # 並べ替えのボタンと並んでも押せる
        self.song_menu(other, "#delete")
        self.page.wait_for_function(f"!songs.some(s => s.id === '{other}')")
        self.assertIn("新しい名前", self.dialogs[-1], "選んだ曲を確かめる")
        self.assertEqual(self.js("currentSong().id"), SONG)

    def test_chords_and_lyrics(self):
        self.open_song()
        self.js("player.seek(4.2)")
        self.page.wait_for_function("document.getElementById('lyric-now').textContent === '二行目の歌詞'")
        current = self.js("document.querySelector('#chord-lines [aria-current=true]')?.textContent")
        self.assertEqual(current, "Am", "3小節目（4〜6秒）は Am")

    def test_song_key(self):
        self.open_song()
        self.page.wait_for_selector("#song-key")
        self.assertEqual(self.text("#song-key"), "キー: C メジャー（推定）")
        self.page.click("#key-down")
        self.assertEqual(self.text("#song-key"), "キー: C → B メジャー（推定）")
        self.page.click("#song-key")
        self.assertEqual(self.page.input_value("#song-key-select"), "0:0", "移調していても、元のキーを直す")
        self.assertTrue(self.page.is_disabled("#song-key-reset"))
        self.page.select_option("#song-key-select", label="F メジャー")
        self.page.click("#key-form .primary")
        self.page.wait_for_function("document.querySelector('#song-key').textContent === 'キー: F → E メジャー'")
        self.assertEqual(self.song_file("key_edit.json"), {"root": 5, "minor": False})
        self.page.click("#key-value")
        self.assertEqual(self.text("#song-key"), "キー: F メジャー")
        self.page.click("#song-key")
        self.page.click("#song-key-reset")
        self.page.wait_for_function("document.querySelector('#song-key').textContent === 'キー: C メジャー（推定）'")
        self.assertIsNone(self.song_file("key_edit.json"))
        self.js("chords.data.key = null; showKey()")
        self.assertFalse(self.page.is_visible("#song-key"), "キーがわからない曲では出さない")

    def test_paste_lyrics(self):
        self.open_song()
        self.page.wait_for_selector("#lyrics-all")
        self.page.click("#lyrics-all")
        self.page.click("#lyrics-paste")
        self.page.fill("#paste-text", "まったく関係のない文章")
        self.page.click("#paste-form .primary")
        self.assertIn("見つかりません", self.text("#paste-error"))
        self.page.fill("#paste-text", "[サビ]\n一行目のうた\n\nあいだに抜けていた行\n三行目は、間奏のあと！")
        self.page.press("#paste-text", "End")
        self.page.keyboard.press("Space")
        self.assertFalse(self.js("player.playing"), "スペースは文字として入る")
        self.assertTrue(self.page.input_value("#paste-text").endswith(" "))
        self.page.click("#paste-form .primary")
        self.page.wait_for_selector("#paste-dialog", state="hidden")
        self.assertIn("3行のうち2行", self.text("#lyrics-fit"))
        self.assertEqual(self.js("[...document.querySelectorAll('#lyrics-editor input')].map(i => i.value)"),
                         ["一行目のうた", "あいだに抜けていた行", "三行目は、間奏のあと！"])
        self.assertEqual(self.page.locator("#lyrics-editor .time.guess").count(), 1)
        edits = separator.LIBRARY / SONG / "lyrics_edits.json"
        self.assertFalse(edits.exists(), "保存するまで変えない")
        self.page.click("#lyrics-save")
        self.page.wait_for_function("lyrics.data.edited")
        saved = json.loads(edits.read_text(encoding="utf-8"))
        self.assertEqual([saved[0]["start"], saved[2]["start"]], [1.0, 9.0])
        self.assertTrue(3 <= saved[1]["start"] < 9)
        self.assertEqual(set(saved[1]), {"start", "end", "text"})

    def test_lyrics_edited_on_another_computer(self):
        edits = separator.LIBRARY / SONG / "lyrics_edits.json"
        theirs = [{"start": 1.0, "end": 3.0, "text": "ほかのパソコンで直した"}]
        edits.write_text("[{", encoding="utf-8")  # 同期の途中
        self.open_song()
        self.page.wait_for_function("document.querySelector('#lyrics-note').textContent.includes('lyrics_edits.json')")
        self.assertTrue(self.page.is_hidden("#lyrics-all"), "読めない間は直せない")
        edits.unlink()
        self.page.click("#lyrics-all")
        self.page.click("#lyrics-edit")
        self.page.fill("#lyrics-editor li:first-child input", "こちらで直した")
        edits.write_text(json.dumps(theirs), encoding="utf-8")
        self.js("void (window.confirm = m => { (window.asked ??= []).push(m); return asked.length > 1; })")
        self.page.click("#lyrics-save")
        self.page.wait_for_function("document.querySelector('#lyrics-error').textContent.includes('保存していません')")
        self.assertIn("ほかのパソコン", self.js("asked[0]"))
        self.assertEqual(self.song_file("lyrics_edits.json"), theirs, "断ると、上書きしない")
        self.assertEqual(self.page.input_value("#lyrics-editor li:first-child input"), "こちらで直した", "直した内容は残る")
        self.page.click("#lyrics-save")  # もう一度保存し、今度は上書きする
        self.page.wait_for_function("lyrics.data.edited && !lyrics.draft")
        self.assertEqual(self.song_file("lyrics_edits.json")[0]["text"], "こちらで直した")

        self.page.click("#lyrics-edit")
        edits.write_text(json.dumps(theirs), encoding="utf-8")
        self.js("void (window.confirm = m => !m.includes('ほかのパソコン'))")
        self.page.click("#lyrics-save")
        self.page.wait_for_function("document.querySelector('#lyrics-error').textContent.includes('保存していません')")
        self.page.click("#lyrics-cancel")
        self.page.wait_for_function("lyrics.data?.lines[0].text === 'ほかのパソコンで直した'")  # やめると、届いた内容を出す

    def test_cancel_transcription(self):
        self.open_song()
        self.page.wait_for_selector("#lyrics-all")
        sleeper = lambda command, env=None, **options: subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **options)
        with mock.patch.object(separator, "start", sleeper):
            self.page.click("#lyrics-all")
            self.page.click("#lyrics-redo")
            self.page.wait_for_selector("#lyrics-stop")
            self.assertTrue(self.page.is_hidden("#lyrics-all"))
            self.page.click("#lyrics-stop")
            self.page.wait_for_selector("#lyrics-all")
        self.assertTrue(self.page.is_hidden("#lyrics-stop"))
        self.assertEqual(self.js("lyrics.data.lines[0].text"), "一行目の歌詞", "前の歌詞に戻る")

    def test_mute_and_solo(self):
        self.open_song()
        self.page.locator(".lane .mute").nth(0).click()
        self.assertTrue(self.js("player.tracks[0].mute"))
        self.page.locator(".lane .solo").nth(1).click()
        self.assertEqual(self.js("audibleTracks().map(t => t.stem)"), ["bass"], "ソロのパートだけが鳴る")

    def lanes(self):
        return self.js("laneList().map(l => l.dataset.stem)")

    def drag_lane(self, stem, to, drop=True):
        """パート名をつかみ、to のパートの所まで動かす。"""
        head, target = (self.page.locator(f"[data-stem={s}] .lane-head strong").bounding_box() for s in (stem, to))
        x = head["x"] + 5
        self.page.mouse.move(x, head["y"] + 8)
        self.page.mouse.down()
        self.page.mouse.move(x, target["y"] + 8, steps=8)
        self.page.wait_for_timeout(100)
        if drop:
            self.page.mouse.up()

    def test_mixer_is_kept_for_each_song(self):
        other = "song00000002"
        state = "JSON.parse(mixerState())"
        self.open_song()
        initial = self.js(state)
        self.page.click("[data-stem=guitar] .mute")
        self.page.click("[data-stem=bass] .solo")
        self.page.fill("[data-stem=drums] .volume", "0.4")
        self.page.fill("[data-stem=vocals] .pan input", "-0.5")
        self.page.fill("#speed", "80")
        self.page.click("#key-up")
        changed = self.js(state)
        self.open_song(other)  # 保存を待たずに切り替える
        self.assertEqual(self.js(state), initial, "前の曲の設定を引き継がない")
        self.assertEqual((self.text("#speed-value"), self.text("#key-value")), ("100%", "0"))
        self.assertFalse((separator.LIBRARY / other / "mixer.json").exists(), "開いただけでは保存しない")

        def check():
            self.assertEqual(self.js(state), changed)
            self.assertEqual((self.text("#speed-value"), self.text("#key-value")), ("80%", "+1"))
            self.assertEqual(self.page.get_attribute("[data-stem=guitar] .mute", "aria-pressed"), "true")
            self.assertEqual(self.page.get_attribute("[data-stem=bass] .solo", "aria-pressed"), "false", "ソロは保存しない")
            self.assertEqual(self.page.input_value("[data-stem=drums] .volume"), "0.4")
            self.assertEqual(self.text("[data-stem=vocals] .pan-value"), "L50")
        self.open_song()
        check()
        self.page.reload()  # 起動し直す
        self.open_song()
        check()
        self.page.dblclick("[data-stem=drums] .volume")
        self.assertEqual(self.js("player.tracks.find(t => t.stem === 'drums').volume"), 1)

    def test_mixer_while_syncing(self):
        path = separator.LIBRARY / SONG / "mixer.json"
        track = lambda volume: {"volume": volume, "pan": 0, "mute": False}
        good = json.dumps({"rate": 0.8, "key": 2, "tracks": {s: track(0.5) for s in fixture.STEMS}})
        volume = lambda stem: self.js(f"player.tracks.find(t => t.stem === '{stem}').volume")
        path.write_text(good[:30], encoding="utf-8")  # 同期の途中で、読めない
        self.open_song()
        self.page.wait_for_function("document.querySelector('#mixer-error').textContent.includes('初期値で開いています')")
        self.assertIn("mixer.json", self.page.get_attribute("#mixer-error", "title"))
        self.assertEqual(volume("drums"), 1, "初期値で開く")
        path.write_text(good, encoding="utf-8")  # 何も変えていなければ、同期が終わると読み込む
        self.page.wait_for_function("player.rate === 0.8 && player.key === 2")
        self.assertEqual((volume("drums"), self.text("#speed-value"), self.text("#mixer-error")), (0.5, "80%", ""))
        self.assertEqual(path.read_text(encoding="utf-8"), good, "読み込んだだけでは保存しない")

        path.write_text(good[:30], encoding="utf-8")
        self.page.fill("[data-stem=drums] .volume", "0.4")
        self.page.wait_for_function("document.querySelector('#mixer-error').textContent.includes('まだ保存できていません')")
        self.assertEqual(path.read_text(encoding="utf-8"), good[:30], "上書きしない")
        theirs = json.loads(good)
        theirs["tracks"]["bass"]["volume"] = 0.2  # ほかのパソコンで変えたものが届いた
        path.write_text(json.dumps(theirs), encoding="utf-8")
        self.page.wait_for_function("document.querySelector('#mixer-error').textContent === ''")
        theirs["tracks"]["drums"]["volume"] = 0.4
        self.assertEqual(self.song_file("mixer.json"), theirs, "変えたところだけを、あとから保存する")

    def test_reorder_lanes(self):
        self.open_song()
        first, second, third = self.lanes()[:3]
        rest = self.lanes()[3:]
        self.drag_lane(first, third)
        self.assertEqual(self.lanes(), [second, third, first, *rest])
        self.page.wait_for_function("!document.querySelector('.lane.dragging')")
        self.assertEqual(self.js("player.tracks.map(t => t.stem)"), list(fixture.STEMS), "音声側の順は変えない")
        self.page.click(f"[data-stem={first}] .mute")
        self.assertEqual(self.js("player.tracks.filter(t => t.mute).map(t => t.stem)"), [first], "動かしたパートに効く")
        self.drag_lane(second, first, drop=False)
        self.assertNotEqual(self.lanes()[0], second)
        self.page.keyboard.press("Escape")
        self.page.mouse.up()
        self.assertEqual(self.lanes(), [second, third, first, *rest], "Esc で元に戻す")
        self.page.focus(f"[data-stem={first}] .grip")
        with self.page.expect_response("**/stem-order"):
            self.page.keyboard.press("ArrowUp")
        self.assertEqual(self.lanes(), [second, first, third, *rest], "キーボードで動かす")
        self.assertEqual(self.js("document.activeElement.closest('.lane').dataset.stem"), first)
        self.page.reload()
        self.open_song()
        self.assertEqual(self.lanes(), [second, first, third, *rest], "開き直しても残る")
        self.open_song("song00000002")
        self.assertEqual(self.lanes(), list(fixture.STEMS), "ほかの曲の並びは変えない")
        self.open_song()
        self.assertEqual(self.lanes(), [second, first, third, *rest], "戻ると、この曲の並びになる")

    # ---- 練習 ----
    def test_loop_and_sections(self):
        self.open_song()
        self.js("setLoopBars(1, 2)")  # 2〜3小節目（番号は0から）
        self.assertEqual(self.js("[player.loop.start, player.loop.end]"), [2, 6])
        self.page.select_option("#section", "save")
        self.ask_name("サビ")
        self.page.wait_for_function("sections.list?.length === 1")
        self.assertEqual(self.song_file("sections.json"), [{"name": "サビ", "start": 2.0, "end": 6.0}])
        self.assertEqual(self.page.eval_on_selector("#section", "e => e.value"), "0", "今の区間の名前を表示する")
        self.js("setLoopBars(0, 0)")
        self.page.focus("#play")
        self.page.keyboard.press("1")
        self.assertEqual(self.js("[player.loop.start, player.loop.end, player.position]"), [2, 6, 2], "1 キーで呼び出す")
        self.page.select_option("#section", "manage")
        self.page.click("#sections-list button:has-text('削除')")
        self.page.wait_for_function("sections.list?.length === 0")
        self.assertEqual(self.song_file("sections.json"), [])

    def test_sections_while_syncing(self):
        names = lambda: [s["name"] for s in self.song_file("sections.json")]
        section = lambda name, start: {"name": name, "start": start, "end": start + 2}
        path = separator.LIBRARY / SONG / "sections.json"
        saved = json.dumps([section("イントロ", 0), section("サビ", 8)], ensure_ascii=False)
        path.write_text(saved[:30], encoding="utf-8")  # 同期の途中で、読めない
        self.open_song()
        self.page.wait_for_function("document.querySelector('#section').textContent.includes('読めません')")
        self.assertTrue(self.page.is_disabled("#section"), "読めない間は、保存できない")
        self.assertIn("sections.json", self.page.get_attribute("#section", "title"))
        self.assertFalse(self.js("menuState().items.section.can"))
        path.write_text(saved, encoding="utf-8")  # 同期が終わると、開き直さなくても出る
        self.page.wait_for_function("sections.list?.length === 2")
        self.assertNotIn("sections.json", self.page.get_attribute("#section", "title"))

        self.js("setLoopBars(1, 1)")  # 2〜4秒
        path.write_text(saved[:30], encoding="utf-8")  # 開いたあとで読めなくなった
        self.page.select_option("#section", "save")
        self.page.fill("#name-first", "Aメロ")
        self.page.click("#name-form .primary")
        self.page.wait_for_function("document.querySelector('#name-error').textContent.includes('sections.json')")
        self.assertEqual(path.read_text(encoding="utf-8"), saved[:30], "上書きしない")
        path.write_text(json.dumps([*json.loads(saved), section("別のパソコン", 12)]), encoding="utf-8")
        self.page.click("#name-form .primary")  # 名前を入れ直さなくても、もう一度保存できる
        self.page.wait_for_selector("#name-dialog[open]", state="detached")
        self.assertEqual(names(), ["イントロ", "Aメロ", "サビ", "別のパソコン"], "あとから届いた区間も残る")
        self.assertEqual(self.js("sections.list.map(s => s.name)"), names())

        self.page.select_option("#section", "manage")
        path.write_text(json.dumps([s for s in self.song_file("sections.json") if s["name"] != "イントロ"]
                                   + [section("アウトロ", 14)]), encoding="utf-8")
        self.page.click("#sections-list li:has-text('サビ') button:has-text('削除')")
        self.page.wait_for_function("sections.list.length === 3")
        self.assertEqual(names(), ["Aメロ", "別のパソコン", "アウトロ"], "選んだ区間だけを消す")
        path.write_text(json.dumps([section("アウトロ", 14)]), encoding="utf-8")
        self.page.click("#sections-list li:has-text('Aメロ') button:has-text('削除')")
        self.page.wait_for_function("document.querySelector('#sections-error').textContent.includes('ほかのパソコン')")
        self.assertEqual(self.js("sections.list.map(s => s.name)"), ["アウトロ"], "最新の一覧を出し直す")
        self.assertEqual(names(), ["アウトロ"])

    def test_click_and_count_in(self):
        self.open_song()
        self.js("window.sent = []; const send = player.send.bind(player); "
                "player.send = (t, d = {}, x) => { if (t === 'metronome') sent.push(d.beats?.length ?? 0); return send(t, d, x); }")
        self.page.focus("#play")
        self.page.keyboard.press("k")
        self.assertEqual(self.page.get_attribute("#metronome", "aria-pressed"), "true")
        self.assertEqual(self.js("sent.at(-1)"), fixture.SECONDS * 2, "すべての拍を送る")
        self.page.keyboard.press("k")
        self.assertEqual(self.js("sent.at(-1)"), 0, "切ると止める")
        self.page.keyboard.press("c")
        self.assertEqual(self.page.get_attribute("#count-in", "aria-pressed"), "true")

    def test_rewind_counts_in(self):
        self.open_song()
        # 音は出さず、再生中に戻ったときにエンジンへ送る操作だけを見る
        self.js("window.sent = []; player.send = (t, d = {}) => { sent.push([t, d.clicks?.length ?? 0]); }; player.playing = true")
        def after(action, at=5):
            self.js(f"sent.length = 0; player.count = 0; player.position = {at}")
            action()
            return self.js("sent.at(-1)")
        rewind = lambda: self.page.click("#rewind")
        press = lambda key: lambda: self.page.keyboard.press(key)
        self.assertEqual(after(rewind), ["seek", 0], "カウントインが切なら数えない")
        self.js("player.countIn = true")
        self.assertEqual(after(rewind), ["play", 4])
        self.js("document.activeElement.blur()")
        self.assertEqual(after(press("Home")), ["play", 4])
        self.assertEqual(after(press("Shift+ArrowLeft"), 3), ["play", 4], "5秒戻って頭に届いた")
        self.assertEqual(after(press("Shift+ArrowLeft"), 9), ["seek", 0], "途中に戻るときは数えない")
        self.js("player.playing = false")
        self.assertEqual(after(rewind), ["seek", 0], "止めているときは鳴らさない")

    def test_loop_count(self):
        self.open_song()
        # 音は出さず、エンジンへ送る操作だけを見る
        self.js("window.sent = []; player.send = (t, d = {}) => { sent.push([t, d.at ?? null, (d.clicks ?? d.loop?.clicks ?? []).map(c => c.at)]); }")
        def after(expression):
            self.js(f"sent.length = 0; player.count = 0; {expression}; 0")
            return self.js("sent")
        seamless = [["loop", None, []]]
        self.assertEqual(after("setLoopBars(2, 3); player.playing = true"), [*seamless, ["seek", 4, []]], "切なら、今までどおり")
        self.page.focus("#play")
        self.page.keyboard.press("Shift+C")
        self.assertEqual(self.page.get_attribute("#loop-count", "aria-pressed"), "true")
        self.assertEqual(self.page.get_attribute("#count-in", "aria-pressed"), "false", "曲の頭のカウントインとは別")
        clicks = [2, 2.5, 3, 3.5]
        counted = ["loop", None, clicks]
        self.assertEqual(self.js("sent.at(-1)"), counted, "区間の1小節前からの拍で数える")
        self.assertEqual(after("player.start()"), [["play", 4, clicks]], "区間の頭からの再生")
        self.assertEqual(after("player.position = 5; player.start()"), [["play", 5, []]], "区間の途中からは数えない")
        self.assertEqual(after("player.position = 5.5; moveBar(-1)"), [["play", 4, clicks]], "← で区間の頭に戻った")
        self.assertEqual(after("player.position = 7; moveBar(-1)"), [["seek", 6, []]])
        self.assertEqual(after("player.back(0)"), [["seek", 0, []]], "曲の頭は、カウントインの設定のまま")
        self.assertEqual(after("setLoopBars(0, 0); player.position = 1; player.back(0)")[-1], ["play", 0, [-2, -1.5, -1, -0.5]])
        self.assertEqual(after("player.position = 9; setLoopBars(2, 3)"), [counted, ["play", 4, clicks]], "選んだ区間へ移ったとき")
        self.assertEqual(after("bars.data = { beats: bars.data.beats, downbeats: bars.data.beats.filter((_, i) => i % 3 === 0) }; rebuildBars()")[-1],
                         ["loop", None, [2.5, 3, 3.5]], "小節が変わったら、3拍子で数え直す")
        self.page.click("#loop-count")
        self.assertEqual(self.js("sent.at(-1)"), seamless[0], "切ると、途切れずにくり返す")
        self.assertEqual(after("toggleLoop()"), seamless)

    def test_loop_count_sounds(self):
        """実際に鳴らして、くり返しの前に数え、数えている間は区間の頭で待つ。"""
        self.open_song()
        self.js("player.setRate(1.5); setLoopBars(1, 1)")  # 2〜4秒
        self.page.click("#loop-count")
        self.page.click("#play")
        self.page.wait_for_function("player.count === 3 && player.position === 2")
        self.page.wait_for_function("document.querySelector('#beat').textContent === 'カウント 4'")
        self.page.wait_for_function("player.count === 0 && player.position > 3.5")
        self.page.wait_for_function(  # くり返しでも数え、区間の頭の小節を出す
            "player.count === 2 && player.position === 2 && document.querySelector('#bar').textContent === '2'")
        self.page.click("#play")
        self.assertEqual(self.js("[player.playing, player.count]"), [False, 0])

    def test_footer_fits_with_loop_count(self):
        """「毎回カウント」を足しても、操作欄の段数が増えず、ボタンが欠けない。"""
        self.open_song()
        self.js("setLoopBars(1, 2)")
        footer = """[document.querySelector('#mixer > footer').offsetHeight, Math.round(
            document.querySelector('.master').getBoundingClientRect().left
            - document.querySelector('.master').previousElementSibling.getBoundingClientRect().right)]"""  # 高さと、右の余り
        display = lambda value: self.js(f"void (document.querySelector('#loop-count').style.display = '{value}')")
        for width in (1280, 1440, 1510, 1512, 1621, 1680):
            with self.subTest(width=width):
                self.page.set_viewport_size({"width": width, "height": 820})
                self.assertGreaterEqual(self.page.locator("#loop-count").bounding_box()["width"], 30)
                shown = self.js(footer)
                display("none")
                hidden = self.js(footer)
                display("")
                self.assertEqual(shown[0], hidden[0], f"段が増えた（[高さ, 余り]: {shown}、ボタンがなければ {hidden}）")

    # ---- タブ譜 ----
    def test_tab_edit(self):
        self.open_song()
        self.show_tab()
        self.page.click("#tab-edit")
        self.assertEqual(self.js("document.activeElement.id"), "tab-staff")
        self.assertIn("6弦 0フレット", self.text("#tab-selected"))
        self.page.keyboard.press("ArrowRight")
        self.assertIn("5弦 0フレット", self.text("#tab-selected"))
        self.page.keyboard.press("ArrowDown")  # A2 は6弦の5フレット
        self.assertIn("6弦 5フレット", self.text("#tab-selected"))
        self.page.keyboard.press("7")
        self.assertIn("6弦 7フレット", self.text("#tab-selected"))
        self.page.keyboard.press("Meta+z")
        self.assertIn("6弦 5フレット", self.text("#tab-selected"), "元に戻す")
        self.page.keyboard.press("Delete")
        count = self.js("tab.editing.draft.length")
        self.page.click("#tab-save")
        self.page.wait_for_function("!tab.editing && tab.data?.edited")
        self.assertEqual(len(self.song_file("tab_edits.json")), count)
        self.assertIn("手で直したタブ譜", self.text("#tab-note"))
        self.page.click("#tab-edit")
        self.page.click("#tab-revert")
        self.page.wait_for_function("!tab.editing && tab.data && !tab.data.edited")
        self.assertIsNone(self.song_file("tab_edits.json"))

    def test_tab_edited_on_another_computer(self):
        edits = separator.LIBRARY / SONG / "tab_edits.json"
        theirs = [{"start": 0, "end": 1, "pitch": 69, "amplitude": 0.5, "string": 1, "fret": 5}]
        edits.write_text("[{", encoding="utf-8")  # 同期の途中
        self.open_song()
        self.page.wait_for_function("document.querySelector('#tab-note').textContent.includes('tab_edits.json')")
        self.assertTrue(self.page.is_hidden("#tab-edit"), "読めない間は直せない")
        edits.unlink()
        self.page.click("#tab-edit")
        self.page.keyboard.press("Delete")
        edits.write_text(json.dumps(theirs), encoding="utf-8")
        self.js("void (window.confirm = m => !m.includes('ほかのパソコン'))")
        self.page.click("#tab-save")
        self.page.wait_for_function("document.querySelector('#tab-error').textContent.includes('保存していません')")
        self.assertEqual(self.song_file("tab_edits.json"), theirs, "上書きしない")
        self.assertTrue(self.js("!!tab.editing"), "直した内容は残る")
        self.page.click("#tab-cancel")
        self.page.wait_for_function("tab.data?.notes.length === 1 && tab.data.notes[0].fret === 5")  # やめると、届いた内容を出す

    def test_edits_that_arrived_are_not_discarded(self):
        """画面に出ていない手直しが届いているときに、チューニングを変えたり、書き起こし直したりする。"""
        tab_edits, lyrics_edits = (separator.LIBRARY / SONG / f"{kind}_edits.json" for kind in ("tab", "lyrics"))
        self.open_song()
        self.show_tab()
        self.page.wait_for_selector("#lyrics-all")
        self.page.wait_for_selector("#tab-tuning-row:not([hidden])")
        tab_edits.write_text(json.dumps([{"start": 0, "end": 1, "pitch": 69, "amplitude": 0.5, "string": 1, "fret": 5}]), encoding="utf-8")
        lyrics_edits.write_text(json.dumps([{"start": 1.0, "end": 3.0, "text": "ほかのパソコンで直した"}]), encoding="utf-8")
        self.js("void (window.asked = [], window.confirm = m => { asked.push(m); return false; })")
        self.page.select_option("#tab-tuning", "drop_d")
        self.page.wait_for_function("tab.data?.edited && tab.data.notes[0].fret === 5")  # やめると、届いた手直しを出す
        self.assertEqual(self.page.input_value("#tab-tuning"), "standard")
        self.assertEqual(self.song_file("tab.json")["tuning_name"], "standard")
        self.page.click("#lyrics-all")
        self.page.click("#lyrics-redo")
        self.page.wait_for_function("lyrics.data?.edited && lyrics.data.lines[0].text === 'ほかのパソコンで直した'")
        self.assertTrue(tab_edits.exists() and lyrics_edits.exists())
        self.assertEqual(self.js("asked.filter(m => m.includes('ほかのパソコン')).length"), 2)

        self.js("void (window.confirm = m => { asked.push(m); return true; })")
        self.page.select_option("#tab-tuning", "drop_d")  # 出ている手直しなら、いつもの確認だけで進む
        self.page.wait_for_function("tab.data?.tuning_name === 'drop_d'")
        self.assertFalse(tab_edits.exists())
        self.assertEqual(self.js("asked.filter(m => m.includes('ほかのパソコン')).length"), 2)

    def test_tab_edit_leave_asks(self):
        self.open_song()
        self.show_tab()
        self.page.click("#tab-edit")
        self.page.keyboard.press("Delete")
        self.page.click("[data-song=song00000002]")  # 保存せずに別の曲へ（確認に「はい」と答える）
        self.page.wait_for_function("currentSong().id === 'song00000002'")
        self.assertIn("保存せずにやめますか", self.dialogs[-1])
        self.assertIsNone(self.song_file("tab_edits.json"))

    def test_tuning(self):
        self.open_song()
        self.show_tab()
        self.page.wait_for_selector("#tab-tuning-row:not([hidden])")
        self.page.select_option("#tab-tuning", "drop_d")
        self.page.wait_for_function("tab.data?.tuning_name === 'drop_d'")
        self.page.select_option("#tab-capo", "2")
        self.page.wait_for_function("tab.data?.capo === 2")
        self.assertIn("ドロップD・カポ2", self.text("#tab-note"))
        self.assertEqual(self.song_file("tab.json")["capo"], 2)

    # ---- 印刷と PDF ----
    def open_print(self):
        self.page.click("#print")
        self.page.wait_for_selector("#print-dialog[open]")

    def sheet(self, selector):
        return self.page.locator(f"#print-sheet {selector}").all_text_contents()

    def pdf_pages(self):
        """Chromium で PDF にして、ページの数と、紙の大きさを返す。"""
        data = self.page.pdf(prefer_css_page_size=True)
        sizes = {tuple(round(float(n)) for n in box.split()[2:]) for box in re.findall(rb"/MediaBox \[([^\]]+)\]", data)}
        return len(re.findall(rb"/Type /Page\b", data)), sizes

    def make_long(self, song_id=SONG, bars=120):
        """曲を長くする（1小節2秒、毎小節に歌詞）。ステムは短いままなので、表示だけに使う。"""
        folder = separator.LIBRARY / song_id
        beats = [i * 0.5 for i in range(bars * 4)]
        chord = {"root": 0, "suffix": "", "bass": None}
        (folder / "beats.json").write_text(json.dumps({"beats": beats, "downbeats": beats[::4]}))
        (folder / "chords.json").write_text(json.dumps({"key": None, "chords": [chord] * len(beats)}))
        (folder / "lyrics.json").write_text(json.dumps({"language": "ja", "lines": [
            {"start": i * 2, "end": i * 2 + 1.5, "text": f"{i + 1}小節目の歌詞"} for i in range(bars)]}), encoding="utf-8")

    def test_print_sheet(self):
        folder = separator.LIBRARY / SONG
        (folder / "sections.json").write_text(json.dumps([{"name": "サビ", "start": 8, "end": 16}]), encoding="utf-8")
        (folder / "chord_edits.json").write_text(json.dumps({"4": {"root": 2, "suffix": "7", "bass": None}}), encoding="utf-8")
        (folder / "lyrics_edits.json").write_text(json.dumps(
            [{"start": 1.0, "end": 3.0, "text": "手で直した歌詞"}, *fixture.LYRICS[1:]]), encoding="utf-8")
        self.assertTrue(self.page.is_hidden("#print"), "曲を開いていない")
        self.open_song()
        self.page.wait_for_function("lyrics.data && chords.lines.length && sections.list?.length && !document.getElementById('print').disabled")
        self.page.click("#key-up")
        self.page.click("#key-up")
        self.open_print()
        self.assertEqual(self.sheet("h1"), ["一曲目"])
        self.assertIn("キー: C → D メジャー（推定）", self.sheet(".sheet-about")[0])
        self.assertIn("約120 BPM", self.sheet(".sheet-about")[0])
        self.assertEqual(self.sheet(".sheet-bar"), ["D", "E7A", "Bm", "G", "D", "A", "Bm", "G"], "直したコードも、変えたキーで")
        self.assertEqual(self.sheet(".sheet-words"), ["手で直した歌詞", "二行目の歌詞", "三行目は間奏のあと"])
        self.assertEqual(self.sheet(".sheet-number"), ["1", "5"])
        self.assertEqual(self.sheet(".sheet-label"), ["サビ"])
        self.assertEqual(self.page.locator("#print-preview .sheet-page").count(), 1)
        self.assertIn("+2", self.text("#print-note"))
        self.page.uncheck("#print-sections")
        self.assertEqual(self.sheet(".sheet-label"), [])
        self.page.select_option("#print-show", "chords")
        self.assertEqual(self.sheet(".sheet-words"), [])
        self.page.select_option("#print-show", "lyrics")
        self.assertEqual((self.sheet(".sheet-bar"), len(self.sheet(".sheet-line"))), ([], 3))
        self.page.keyboard.press("Escape")
        self.page.wait_for_function("document.getElementById('print-sheet').children.length === 0")  # 閉じたら、印刷用の紙面も片付ける

    def test_print_pages(self):
        self.make_long()
        self.open_song()
        self.page.wait_for_function("lyrics.data && chords.lines.length")
        self.open_print()
        pages = self.page.locator("#print-sheet .sheet-page").count()
        self.assertGreater(pages, 1)
        self.assertIn(f"{pages}枚", self.text("#print-pages"))
        self.assertEqual(len(self.sheet(".sheet-row")), 30, "行を落とさない")
        self.assertEqual(self.sheet("footer"), [f"{i + 1} / {pages}" for i in range(pages)])
        overflow = "[...document.querySelectorAll('#print-sheet .sheet-body')].some(b => b.scrollHeight > b.clientHeight + 1)"
        self.assertFalse(self.js(overflow))
        self.assertEqual(self.pdf_pages(), (pages, {(595, 842)}), "A4 の、見本と同じ枚数の PDF になる")
        self.page.select_option("#print-size", "large")
        self.assertGreaterEqual(self.page.locator("#print-sheet .sheet-page").count(), pages)
        self.page.select_option("#print-size", "fit")
        self.assertEqual(self.page.locator("#print-sheet .sheet-page").count(), 1)
        self.assertIn("1枚（文字は標準の", self.text("#print-pages"))
        self.assertFalse(self.js(overflow))
        self.assertEqual(self.pdf_pages()[0], 1)

    def test_print_without_lyrics_or_chords(self):
        silent, unknown, nothing = "song00000001", "song00000002", "song00000003"
        def change(song_id, **values):
            path = separator.LIBRARY / song_id / "meta.json"
            path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **values}), encoding="utf-8")
        for song_id in (silent, nothing):
            (separator.LIBRARY / song_id / "lyrics.json").unlink()
            change(song_id, lyrics=None)
        for song_id in (unknown, nothing):  # 拍を検出できない曲
            (separator.LIBRARY / song_id / "beats.json").write_text(json.dumps({"beats": [], "downbeats": []}))
            (separator.LIBRARY / song_id / "chords.json").write_text(json.dumps({"key": None, "chords": []}))
        app.library = separator.Library()
        self.page.reload()
        self.open_song(silent)
        self.page.wait_for_function("!document.getElementById('print').disabled")
        self.open_print()
        self.assertEqual((self.page.input_value("#print-show"), self.page.is_disabled("#print-show")), ("chords", True))
        self.assertEqual(len(self.sheet(".sheet-bar")), 8)
        self.assertIn("歌詞のない曲", self.text("#print-note"))
        self.page.click("#print-close")
        self.page.click(f"[data-song={unknown}]")
        self.page.wait_for_function(f"currentSong().id === '{unknown}' && lyrics.songId === '{unknown}' && lyrics.data && chords.songId === '{unknown}'")
        self.open_print()
        self.assertEqual(len(self.sheet(".sheet-line")), 3)
        self.assertIn("コードのない曲", self.text("#print-note"))
        self.page.click("#print-close")
        self.page.click(f"[data-song={nothing}]")
        self.page.wait_for_function(f"currentSong().id === '{nothing}' && player.tracks.length && chords.songId === '{nothing}' && lyrics.songId === '{nothing}'")
        self.assertTrue(self.page.is_disabled("#print"), "どちらもない曲では選べない")

    def test_print_and_save(self):
        self.open_song()
        self.page.wait_for_function("!document.getElementById('print').disabled")
        self.js("void (window.printed = [], window.print = () => printed.push(document.title))")
        self.page.click("#key-down")
        self.js("runMenu('print')")
        self.page.wait_for_selector("#print-dialog[open]")
        for button in ("#print-start", "#print-pdf"):  # ブラウザで開いているときは、どちらもブラウザの印刷の画面
            self.page.click(button)
            self.page.wait_for_function("!document.getElementById('print-start').disabled")
        self.assertEqual(self.js("printed"), ["一曲目（キー−1）"] * 2, "PDF の名前になる")
        target = self.tmp / "譜面.pdf"
        with mock.patch.object(app, "window", object()), mock.patch.object(app, "reveal_file"), \
                mock.patch.object(app, "choose_save_path", return_value=str(target)) as choose, \
                mock.patch.object(app.paper, "save_pdf", side_effect=OSError("容量不足")) as save:
            self.page.click("#print-pdf")
            self.page.wait_for_function("document.getElementById('print-error').textContent.includes('容量不足')")
            save.side_effect = lambda window, title, path: path.write_bytes(b"%PDF")
            self.page.click("#print-pdf")
            self.page.wait_for_selector("#print-dialog", state="hidden")
            choose.assert_called_with("一曲目（キー−1）.pdf")
        self.assertTrue(target.exists())
        self.page.wait_for_function("document.title === 'Stem Player'")

    # ---- 書き出し・ステージ ----
    @unittest.skipUnless(av, "PyAV がないため")
    def test_export(self):
        self.open_song()
        self.page.locator(".lane .mute").nth(3).click()  # ドラムをミュート
        self.js("player.setRate(0.5); showTempo()")
        self.page.click("#export")
        self.assertIn("ドラムは入れません", self.text("#export-parts"))
        self.assertTrue(self.page.is_checked("#export-tempo"))
        self.page.check("[name=export-format][value=mp3]")
        with self.page.expect_download(timeout=60000) as download:
            self.page.click("#export-start")
        self.assertEqual(download.value.suggested_filename, "一曲目（ドラム抜き・50%）.mp3")
        path = self.tmp / "out.mp3"
        download.value.save_as(path)
        import av as pyav
        with pyav.open(str(path)) as container:
            self.assertAlmostEqual(container.duration / 1e6, fixture.SECONDS * 2, delta=0.2, msg="半分の速さで2倍の長さ")

    def midi_tracks(self, name):
        """書き出した MIDI を保存して、{ トラックの名前: [(音の高さ, 強さ)] } を返す。name はファイル名。"""
        with self.page.expect_download() as download:
            self.page.click("#export-start")
        self.assertEqual(download.value.suggested_filename, name)
        path = self.tmp / "out.mid"
        download.value.save_as(path)
        midi = path.read_bytes()
        self.assertEqual(midi[:10], b"MThd\0\0\0\x06\0\1")
        conductor, *tracks = midi.split(b"MTrk")[1:]
        self.assertIn(b"\xff\x51\x03\x07\xa1\x20", conductor, "120BPM")
        out = {}
        for track in tracks:
            length = track[track.index(b"\xff\x03") + 2]
            title = track[track.index(b"\xff\x03") + 3:][:length].decode()
            out[title] = [(track[i + 1], track[i + 2]) for i in range(len(track) - 2)
                          if track[i] & 0xF0 == 0x90 and track[i + 1] < 128 and 0 < track[i + 2] < 128]
        return out

    def test_export_midi(self):
        """ドラムとベースは、採譜していなければ採譜してから MIDI に入れる。ミュートは関係しない。"""
        results = {"drums.py": {"notes": [{"start": 1, "pitch": 36, "velocity": 101}, {"start": 1.5, "pitch": 38, "velocity": 64},
                                            {"start": fixture.SECONDS - 0.03, "pitch": 49, "velocity": 90}]},
                   "tab.py": {"instrument": "bass", "tuning": [28, 33, 38, 43], "tuning_name": "standard", "capo": 0, "detected": [],
                              "notes": [{"start": 2, "end": 3, "pitch": 31, "string": 4, "fret": 3}]}}
        ran, fail = [], set()

        def start(command, **options):  # 採譜のモデルの代わり
            name = Path(command[0]).name
            ran.append(name)
            if name not in fail:
                Path(command[2]).write_text(json.dumps(results[name]))
            return mock.Mock(stdout=io.StringIO("失敗の理由\n" if name in fail else "progress 50\n"), wait=lambda: int(name in fail))

        self.open_song()
        for mute in self.page.locator(".lane .mute").all():
            mute.click()
        self.js("changeKey(2)")
        self.page.click("#export")
        self.assertTrue(self.page.is_disabled("#export-start"), "鳴っているパートがないので、音は書き出せない")
        self.assertTrue(self.page.is_hidden("#export-midi"))
        self.page.check("[name=export-format][value=mid]")
        self.assertTrue(self.page.is_hidden("#export-click-row"))
        for part in ("drums", "bass", "guitar", "chords"):
            self.assertTrue(self.page.is_checked(f"#export-midi-{part}"), part)
        self.assertEqual([self.text(f"#export-midi-{part}-note") for part in ("drums", "bass", "guitar")],
                         ["（書き出すときに採譜します）", "（書き出すときに採譜します）", ""])
        with mock.patch.object(separator, "start", start):
            fail.add("drums.py")
            self.page.click("#export-start")
            self.page.wait_for_function("document.getElementById('export-error').textContent")
            self.assertEqual(self.text("#export-error"), "ドラムを採譜できませんでした（失敗の理由）")
            fail.clear()
            tracks = self.midi_tracks("一曲目（キー+2）.mid")
        self.assertEqual(list(tracks), ["Drums", "Bass", "Guitar", "Chords"])
        self.assertEqual(tracks["Drums"], [(36, 101), (38, 64), (49, 90)], "ドラムは、キーを変えても楽器は変わらない。曲の終わりの直前の音も入る")
        self.assertEqual(tracks["Bass"], [(33, 80)], "ほかは、キーのぶんだけ上がる")
        self.assertEqual([pitch for pitch, _ in tracks["Guitar"]], [n["pitch"] + 2 for n in fixture.guitar_notes()])
        self.assertEqual(ran, ["drums.py", "drums.py", "tab.py"], "採譜は、まだのものだけ")

        self.page.uncheck("#export-midi-chords")
        self.page.uncheck("#export-midi-guitar")
        self.assertEqual(list(self.midi_tracks("一曲目（ドラム・ベース・キー+2）.mid")), ["Drums", "Bass"], "2回目は、採譜し直さない")
        self.page.uncheck("#export-midi-drums")
        self.page.uncheck("#export-midi-bass")
        self.assertTrue(self.page.is_disabled("#export-start"), "入れるものがない")
        self.page.check("[name=export-format][value=wav]")
        self.assertTrue(self.page.is_hidden("#export-midi"))

    def test_stage(self):
        self.page.select_option("#setlist", "live")
        self.open_song("song00000003")
        self.page.click("#stage-open")
        self.assertEqual(self.text("#stage-list"), "ライブ\u30001 / 2")
        self.assertEqual(self.text("#stage-next"), "次: 一曲目")
        self.js("player.seek(4.2)")
        self.page.wait_for_function("document.getElementById('stage-lyric-now').textContent === '二行目の歌詞'")
        self.assertIn("Am", self.text("#stage-bar"))
        self.js("changeKey(2)")
        self.page.keyboard.press("PageDown")
        self.page.wait_for_function(f"currentSong().id === '{SONG}' && player.tracks.length")
        self.assertEqual(self.text("#stage-next"), "これが最後の曲です")
        self.assertEqual(self.js("player.key"), 0, "前の曲のキーのまま鳴らさない")
        self.assertTrue(self.page.is_disabled("#stage-following"))
        self.page.keyboard.press("Space")
        self.page.wait_for_function("player.playing")
        self.page.keyboard.press("Space")
        self.page.wait_for_function("!player.playing")
        self.page.keyboard.press("+")
        self.assertEqual(self.js("stage.settings.scale"), 1.1)
        self.page.keyboard.press("Escape")
        self.page.wait_for_selector("#stage", state="hidden")


if __name__ == "__main__":
    unittest.main()
