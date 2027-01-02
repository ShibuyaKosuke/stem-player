"""Windows のメニューバー（ウインドウの上の「ファイル」「再生」など）。

pywebview のメニューにはショートカットの表示やチェック印がないので、WinForms の MenuStrip で作る。
何ができるか・入っているかは画面（web/app.js の「メニューバー」）が知っているので、変わるたびに
/api/menu で受け取って update() に渡し、選ばれた項目は画面の runMenu() に渡す。

入力のフォーカスは WebView2 にあり、そこで押したキーはウインドウに届かない。そこで Ctrl などのショートカットは
画面が受け取る（KEYS を connectMenu() に渡す）。メニューには、キーの案内として出しているだけにする。
"""
import json
import webbrowser
from threading import Thread
from urllib.parse import quote

import language

SITE = "https://github.com/ShibuyaKosuke/stem-player"
LINE = None

# 名前は日本語で書き、英語のときは出すときに置き換える（language.menu）。& のあとは、Alt と一緒に押すキー
# (名前, 画面に渡す番号, キー)。番号が「window:」で始まるものはウインドウの操作、https で始まるものはブラウザで開く
MENUS = [
    ("ファイル(&F)", [
        ("曲を追加(&O)…", "add", "Ctrl+O"),
        ("フォルダの曲を追加…", "add-folder", "Ctrl+Shift+O"),
        LINE,
        ("新しいセットリスト(&N)…", "setlist-new", "Ctrl+N"),
        LINE,
        ("書き出す(&E)…", "export", "Ctrl+E"),
        ("印刷・PDF(&P)…", "print", "Ctrl+P"),
        LINE,
        ("終了(&X)", "window:close", "Alt+F4"),
    ]),
    ("編集(&E)", [
        ("曲を検索(&F)", "search", "Ctrl+F"),
        LINE,
        ("設定(&S)…", "settings", "Ctrl+,"),
    ]),
    ("曲(&S)", [
        ("名前を変更(&M)…", "rename"),
        ("セットリストに入れる…", "song-setlists"),
        ("エクスプローラーで表示", "reveal", "Ctrl+Shift+R"),
        LINE,
        ("ここを1小節目にする", "set-first"),
        ("小節の補正を戻す", "reset-bars"),
        ("コードを直す…", "chord-edit"),
        LINE,
        ("歌詞を書き起こす", "transcribe"),
        ("歌詞を直す…", "lyrics-edit"),
        LINE,
        ("採譜する", "tab-start"),
        ("タブ譜を直す", "tab-edit"),
        LINE,
        ("削除(&D)…", "delete"),
    ]),
    ("再生(&P)", [
        ("再生", "play", "Space"),
        ("先頭に戻る", "rewind", "Home"),
        ("前の小節", "bar-back", "←"),
        ("次の小節", "bar-forward", "→"),
        ("5秒戻る", "back", "Shift+←"),
        ("5秒進む", "forward", "Shift+→"),
        LINE,
        ("区間リピート", "loop", "L"),
        ("リピートの前に毎回カウント", "loop-count", "Shift+C"),
        ("保存した区間", []),  # 中身は曲ごとに変わる
        ("今の区間を保存…", "section-save"),
        ("区間の管理…", "section-manage"),
        LINE,
        ("カウントイン", "count-in", "C"),
        ("クリック", "metronome", "K"),
        LINE,
        ("速度", [
            ("遅くする", "slower", "Ctrl+["),
            ("速くする", "faster", "Ctrl+]"),
            ("100%に戻す", "speed-reset"),
        ]),
        ("キー", [
            ("半音下げる", "key-down", "Ctrl+Shift+["),
            ("半音上げる", "key-up", "Ctrl+Shift+]"),
            ("元のキーに戻す", "key-reset"),
        ]),
    ]),
    ("表示(&V)", [
        ("歌詞", "lyrics-toggle", "Ctrl+Shift+L"),
        ("歌詞の全文", "lyrics-all"),
        LINE,
        ("タブ譜", "tab-toggle", "Ctrl+Shift+T"),
        ("ギターのタブ譜", "tab-guitar"),
        ("ベースのタブ譜", "tab-bass"),
        LINE,
        ("ステージ", "stage", "Ctrl+Shift+S"),
        ("全画面表示", "window:fullscreen", "F11"),
    ]),
    ("ヘルプ(&H)", [
        ("Stem Player の使い方", f"{SITE}/wiki"),
        ("キーボードの操作", f"{SITE}/wiki/再生と練習#キーボード"),
        ("困ったとき", f"{SITE}/wiki/困ったとき"),
        LINE,
        ("新しい版を確かめる…", "check-update"),
        LINE,
        ("Stem Player について", "window:about"),
    ]),
]


def _items(specs):
    for spec in specs:
        if spec is LINE:
            continue
        if isinstance(spec[1], list):
            yield from _items(spec[1])
        else:
            yield spec


def _keys():
    """画面が受け取るショートカット { "Ctrl+O": "add" }。修飾キーのないキーと Alt+F4 は、もとから画面や Windows が受け取る。"""
    specs = [spec for _, menu in MENUS for spec in menu]
    return {spec[2]: spec[1] for spec in _items(specs) if len(spec) == 3 and spec[2].startswith(("Ctrl+", "F1"))}


KEYS = _keys()


def names():
    """画面の操作の番号（ブラウザで開くものと、ウインドウの操作は除く）。"""
    specs = [spec for _, menu in MENUS for spec in menu]
    return {spec[1] for spec in _items(specs) if not spec[1].startswith(("https:", "window:"))}

_state = {}      # 画面から受け取った状態 { 番号: { can, on, title } }
_sections = []   # 今の曲の保存した区間 [{ name, on }]
_window = None
_version = ""


def update(data):
    """画面の状態を受け取る。メニューを開いたときに使う。"""
    global _state, _sections
    items, sections = data["items"], data["sections"]
    if not isinstance(items, dict) or not isinstance(sections, list):
        raise ValueError("メニューの状態が正しくありません")
    _state, _sections = items, sections


def run(name):
    """選ばれた項目を行う。window.evaluate_js は結果を待つので、メニューの操作（画面のスレッド）からは別のスレッドで呼ぶ。"""
    if name.startswith("https:"):
        webbrowser.open(quote(name, safe=":/#"))
    elif name.startswith("window:"):
        Thread(target=window_action, args=(name.removeprefix("window:"),), daemon=True).start()
    elif _window:
        Thread(target=_window.evaluate_js, args=(f"runMenu({json.dumps(name)})",), daemon=True).start()


def window_action(action):
    """ウインドウの操作（メニューと、画面で押した F11 から）。画面のスレッドではないところで呼ぶ。"""
    if action not in ("fullscreen", "close", "about"):
        raise ValueError(f"ウインドウの操作が正しくありません: {action}")
    if not _window:
        return
    form = _form()
    if action == "fullscreen":
        _window.toggle_fullscreen()  # 全画面のあいだは、メニューバーをしまう
        form.Invoke(_action(lambda: setattr(form.MainMenuStrip, "Visible", not form.is_fullscreen)))
    elif action == "close":
        _window.destroy()
    else:
        form.Invoke(_action(lambda: _forms().MessageBox.Show(
            form, f"Stem Player {_version}\n\nMIT License © Kosuke Shibuya", language.menu("Stem Player について"))))


def _forms():
    try:  # pywebview と同じ読み込み方（.NET Framework がなければ .NET）
        import clr
    except Exception:
        import os
        os.environ["PYTHONNET_RUNTIME"] = "coreclr"
        import clr
    clr.AddReference("System.Windows.Forms")
    import System.Windows.Forms as WinForms
    return WinForms


def _action(fn):
    from System import Action
    return Action(fn)


def _form():
    from webview.platforms.winforms import BrowserView
    return BrowserView.instances[_window.uid]


def _refresh(menu):
    """開いたメニューの項目を、今の画面に合わせる（できない操作は灰色、入っているものにはチェック）。"""
    for item in menu.DropDownItems:
        name = "" if item.Tag is None else str(item.Tag)  # 区切り線と、下にメニューのある項目にはない
        if not name or name.startswith(("https:", "window:")):
            continue
        state = _state.get(name, {})
        item.Enabled = bool(state.get("can"))
        item.Checked = bool(state.get("on"))
        item.Text = state.get("title") or item.AccessibleName


def _fill_sections(WinForms, menu):
    """「保存した区間」の中身を、今の曲のものにする。"""
    menu.DropDownItems.Clear()
    for i, section in enumerate(_sections):
        item = _item(WinForms, ("", f"section:{i}", str(i + 1) if i < 9 else ""))
        item.Text = item.AccessibleName = str(section["name"])  # 利用者が付けた名前は訳さない
        item.Checked = bool(section.get("on"))
        item.Enabled = bool(_state.get("section", {}).get("can"))
        menu.DropDownItems.Add(item)
    if not _sections:
        empty = WinForms.ToolStripMenuItem(language.menu("保存した区間はありません"))
        empty.Enabled = False
        menu.DropDownItems.Add(empty)


def _item(WinForms, spec):
    title, name, key = (*spec, "")[:3]
    title = language.menu(title)
    item = WinForms.ToolStripMenuItem(title)
    item.Tag = name
    item.AccessibleName = title  # 画面が名前を変えたあと、元に戻すため
    if key:
        item.ShortcutKeyDisplayString = key
    item.Click += lambda sender, args: run(str(sender.Tag))
    return item


def _menu(WinForms, title, specs):
    menu = WinForms.ToolStripMenuItem(language.menu(title))
    for spec in specs:
        if spec is LINE:
            menu.DropDownItems.Add(WinForms.ToolStripSeparator())
        elif isinstance(spec[1], list):
            sub = _menu(WinForms, spec[0], spec[1])
            if not spec[1]:
                sub.DropDownItems.Add(WinForms.ToolStripMenuItem(""))  # 中身がないと、開けるしるし（▶）が出ない
                sub.DropDownOpening += lambda sender, args: _fill_sections(WinForms, sender)
            menu.DropDownItems.Add(sub)
        else:
            menu.DropDownItems.Add(_item(WinForms, spec))
    menu.DropDownOpening += lambda sender, args: _refresh(sender)
    return menu


def build():
    """メニューバー（MenuStrip）を作る。画面のスレッドで呼ぶ。"""
    WinForms = _forms()
    strip = WinForms.MenuStrip()
    for title, specs in MENUS:
        strip.Items.Add(_menu(WinForms, title, specs))
    return strip


def install(window, version):
    """メニューバーを付ける（ウィンドウが開いてから、どのスレッドから呼んでもよい）。"""
    global _window, _version
    _window, _version = window, version
    rebuild()


def rebuild():
    """メニューバーを作って付ける。前のものがあれば外す（言葉を変えたとき）。"""
    if not _window:
        return

    def setup():
        form = _form()
        strip, old = build(), form.MainMenuStrip
        if old:
            strip.Visible = old.Visible  # 全画面のあいだは、しまってある
            form.Controls.Remove(old)
            old.Dispose()
        form.Controls.Add(strip)  # あとに足したものが先に場所を取るので、WebView2 の上に付く
        form.MainMenuStrip = strip

    _form().Invoke(_action(setup))
