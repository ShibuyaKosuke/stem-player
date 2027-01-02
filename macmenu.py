"""Mac のメニューバー（画面の上の「ファイル」「再生」など）。

pywebview のメニューにはショートカットやチェック印がないので、AppKit で作る。
何ができるか・入っているかは画面（web/app.js の「メニューバー」）が知っているので、変わるたびに
/api/menu で受け取って update() に渡し、選ばれた項目は画面の runMenu() に渡す。
"""
import json
import webbrowser
from urllib.parse import quote

import AppKit
from AppKit import NSMenu, NSMenuItem
from Foundation import NSArgumentDomain, NSBundle, NSObject, NSUserDefaults
from PyObjCTools import AppHelper

import language

CMD, SHIFT = AppKit.NSEventModifierFlagCommand, AppKit.NSEventModifierFlagShift
ALT, CTRL = AppKit.NSEventModifierFlagOption, AppKit.NSEventModifierFlagControl
LEFT, RIGHT, HOME = "\uf702", "\uf703", "\uf729"
SITE = "https://github.com/ShibuyaKosuke/stem-player"
LINE = None

# 名前は日本語で書き、英語のときは出すときに置き換える（language.menu）
# (名前, 画面に渡す番号, キー, 修飾キー)。番号が「:」で終わるものは macOS が行う操作、https で始まるものはブラウザで開く
MENUS = [
    ("ファイル", [
        ("曲を追加…", "add", "o", CMD),
        ("フォルダの曲を追加…", "add-folder", "o", CMD | SHIFT),
        LINE,
        ("新しいセットリスト…", "setlist-new", "n", CMD),
        LINE,
        ("書き出す…", "export", "e", CMD),
        ("印刷・PDF…", "print", "p", CMD),
        LINE,
        ("ウインドウを閉じる", "performClose:", "w", CMD),
    ]),
    ("編集", [
        ("取り消す", "undo:", "z", CMD),
        ("やり直す", "redo:", "z", CMD | SHIFT),
        LINE,
        ("カット", "cut:", "x", CMD),
        ("コピー", "copy:", "c", CMD),
        ("ペースト", "paste:", "v", CMD),
        ("すべてを選択", "selectAll:", "a", CMD),
        LINE,
        ("曲を検索", "search", "f", CMD),
    ]),
    ("曲", [
        ("名前を変更…", "rename"),
        ("セットリストに入れる…", "song-setlists"),
        ("Finderで表示", "reveal", "r", CMD | SHIFT),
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
        ("削除…", "delete"),
    ]),
    ("再生", [
        ("再生", "play", " ", 0),
        ("先頭に戻る", "rewind", HOME, 0),
        ("前の小節", "bar-back", LEFT, 0),
        ("次の小節", "bar-forward", RIGHT, 0),
        ("5秒戻る", "back", LEFT, SHIFT),
        ("5秒進む", "forward", RIGHT, SHIFT),
        LINE,
        ("区間リピート", "loop", "l", 0),
        ("リピートの前に毎回カウント", "loop-count", "c", SHIFT),
        ("保存した区間", []),  # 中身は曲ごとに変わる（SectionMenu）
        ("今の区間を保存…", "section-save"),
        ("区間の管理…", "section-manage"),
        LINE,
        ("カウントイン", "count-in", "c", 0),
        ("クリック", "metronome", "k", 0),
        LINE,
        ("速度", [
            ("遅くする", "slower", "[", CMD),
            ("速くする", "faster", "]", CMD),
            ("100%に戻す", "speed-reset"),
        ]),
        ("キー", [
            ("半音下げる", "key-down", "[", CMD | ALT),
            ("半音上げる", "key-up", "]", CMD | ALT),
            ("元のキーに戻す", "key-reset"),
        ]),
    ]),
    ("表示", [
        ("歌詞", "lyrics-toggle", "l", CMD | ALT),
        ("歌詞の全文", "lyrics-all"),
        LINE,
        ("タブ譜", "tab-toggle", "t", CMD | ALT),
        ("ギターのタブ譜", "tab-guitar"),
        ("ベースのタブ譜", "tab-bass"),
        LINE,
        ("ステージ", "stage", "s", CMD | ALT),
        ("フルスクリーン", "toggleFullScreen:", "f", CMD | CTRL),
    ]),
    ("ウインドウ", [
        ("しまう", "performMiniaturize:", "m", CMD),
        ("拡大／縮小", "performZoom:"),
    ]),
    ("ヘルプ", [
        ("Stem Player の使い方", f"{SITE}/wiki"),
        ("キーボードの操作", f"{SITE}/wiki/再生と練習#キーボード"),
        ("困ったとき", f"{SITE}/wiki/困ったとき"),
        LINE,
        ("新しい版を確かめる…", "check-update"),
    ]),
]

_state = {}      # 画面から受け取った状態 { 番号: { can, on, title } }
_sections = []   # 今の曲の保存した区間 [{ name, on }]
_target = None   # メニューは対象を保持しないので、ここで持っておく


def update(data):
    """画面の状態を受け取る。メニューを開いたときと、ショートカットを押したときに使う。"""
    global _state, _sections
    items, sections = data["items"], data["sections"]
    if not isinstance(items, dict) or not isinstance(sections, list):
        raise ValueError("メニューの状態が正しくありません")
    _state, _sections = items, sections


class MenuTarget(NSObject):
    def initWithRun_version_(self, run, version):
        self = self.init()
        self.run, self.version = run, version
        return self

    def choose_(self, item):
        # 修飾キーのないキー（スペースや L など）は、画面が先に受け取って処理する。ここまで届くのは、曲の一覧などを
        # 操作していて、画面がわざと使わなかったとき。メニューには、キーの案内として出しているだけにする
        event = AppKit.NSApp.currentEvent()
        if (event and event.type() == AppKit.NSEventTypeKeyDown and item.keyEquivalent()
                and not item.keyEquivalentModifierMask() & CMD
                and event.charactersIgnoringModifiers().lower() == item.keyEquivalent()):
            return
        self.run(item.representedObject())

    def openLink_(self, item):
        webbrowser.open(quote(item.representedObject(), safe=":/#"))

    def about_(self, _):
        options = {"ApplicationName": "Stem Player", "ApplicationVersion": self.version, "Version": "",
                   "ApplicationIcon": AppKit.NSApp.applicationIconImage(), "Copyright": "MIT License © Kosuke Shibuya"}
        AppKit.NSApp.orderFrontStandardAboutPanelWithOptions_(options)
        AppKit.NSApp.activateIgnoringOtherApps_(True)

    def validateMenuItem_(self, item):
        if item.action() != "choose:":
            return True
        name = item.representedObject()
        if name.startswith("section:"):
            return bool(_state.get("section", {}).get("can"))
        state = _state.get(name, {})
        item.setState_(1 if state.get("on") else 0)
        if state.get("title"):
            item.setTitle_(state["title"])
        return bool(state.get("can"))

    def menuNeedsUpdate_(self, menu):
        """「保存した区間」の中身を、今の曲のものにする。"""
        menu.removeAllItems()
        for i, section in enumerate(_sections):
            item = _item(self, ("", f"section:{i}", str(i + 1) if i < 9 else "", 0))
            item.setTitle_(str(section["name"]))
            item.setState_(1 if section.get("on") else 0)
            menu.addItem_(item)
        if not _sections:
            menu.addItem_(NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(language.menu("保存した区間はありません"), None, ""))


def _item(target, spec):
    title, name, key, mask = (*spec, "", 0)[:4] if len(spec) == 2 else spec
    title = language.menu(title)
    if name.endswith(":"):
        item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, name, key)
    else:
        item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, "openLink:" if name.startswith("https:") else "choose:", key)
        item.setTarget_(target)
        item.setRepresentedObject_(name)
    item.setKeyEquivalentModifierMask_(mask)
    return item


def _menu(target, title, specs):
    menu = NSMenu.alloc().initWithTitle_(title)
    for spec in specs:
        if spec is LINE:
            menu.addItem_(NSMenuItem.separatorItem())
        elif isinstance(spec[1], list):
            sub = _menu(target, language.menu(spec[0]), spec[1])
            if not spec[1]:
                sub.setDelegate_(target)
            _attach(menu, sub)
        else:
            menu.addItem_(_item(target, spec))
    return menu


def _attach(menu, sub):
    item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(sub.title(), None, "")
    item.setSubmenu_(sub)
    menu.addItem_(item)
    return sub


def build(target):
    bar = NSMenu.alloc().initWithTitle_("")
    app = _attach(bar, NSMenu.alloc().initWithTitle_("Stem Player"))
    about = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(language.menu("Stem Player について"), "about:", "")
    about.setTarget_(target)
    services = NSMenu.alloc().initWithTitle_(language.menu("サービス"))
    for entry in (about, LINE, ("設定…", "settings", ",", CMD), LINE, services, LINE,
                  ("Stem Player を隠す", "hide:", "h", CMD), ("ほかを隠す", "hideOtherApplications:", "h", CMD | ALT),
                  ("すべてを表示", "unhideAllApplications:"), LINE, ("Stem Player を終了", "terminate:", "q", CMD)):
        if entry is LINE:
            app.addItem_(NSMenuItem.separatorItem())
        elif entry is services:
            _attach(app, services)
        else:
            app.addItem_(entry if entry is about else _item(target, entry))
    AppKit.NSApp.setServicesMenu_(services)
    for title, specs in MENUS:
        menu = _attach(bar, _menu(target, language.menu(title, "menubar"), specs))
        if title == "ウインドウ":
            AppKit.NSApp.setWindowsMenu_(menu)
        elif title == "ヘルプ":
            AppKit.NSApp.setHelpMenu_(menu)
    return bar


def prepare():
    """ウィンドウを作る前に呼ぶ。メニューバーの名前を Python ではなく Stem Player にし、自動で足される項目を減らす。

    macOS が出す言葉（「取り消す」やファイルを選ぶ画面など）は、Python の隣に ja.lproj と en.lproj があると、そのどちらかになる
    （make_app.sh と packaging/build_app.sh が作る）。設定で言葉を選んでいれば、それに合わせる。起動している間は変わらない。
    """
    language.system()  # 下で変える前に調べておく
    if language.choice() != "auto":  # この起動の間だけ。利用者の設定には書かない
        defaults = NSUserDefaults.standardUserDefaults()
        given = dict(defaults.volatileDomainForName_(NSArgumentDomain) or {})
        defaults.setVolatileDomain_forName_({**given, "AppleLanguages": [language.current()]}, NSArgumentDomain)
    NSBundle.mainBundle().infoDictionary()["CFBundleName"] = "Stem Player"
    NSUserDefaults.standardUserDefaults().registerDefaults_({
        "NSDisabledDictationMenuItem": True, "NSDisabledCharacterPaletteMenuItem": True})
    AppKit.NSWindow.setAllowsAutomaticWindowTabbing_(False)


def rebuild():
    """言葉を変えたときに、メニューバーを作り直す（どのスレッドから呼んでもよい）。"""
    if _target:
        AppHelper.callAfter(lambda: AppKit.NSApp.setMainMenu_(build(_target)))


def install(window, version, on_quit):
    """メニューバーを付ける（ウィンドウが開いてから、どのスレッドから呼んでもよい）。"""
    def run(name):
        # メニューの操作はメインスレッドに来る。window.evaluate_js は結果を待つので、ここで使うと止まってしまう
        from webview.platforms.cocoa import BrowserView
        view = BrowserView.instances.get(window.uid)
        if view:
            view.webview.evaluateJavaScript_completionHandler_(f"runMenu({json.dumps(name)})", None)

    def setup():
        global _target
        _target = MenuTarget.alloc().initWithRun_version_(run, version)
        AppKit.NSApp.setMainMenu_(build(_target))
        # ⌘Q や Dock からの終了では、app.py の後片付け（finally）まで進まない
        AppKit.NSNotificationCenter.defaultCenter().addObserverForName_object_queue_usingBlock_(
            AppKit.NSApplicationWillTerminateNotification, None, None, lambda _: on_quit())
    AppHelper.callAfter(setup)
