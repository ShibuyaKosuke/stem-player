"""Stem Player: ローカルサーバーを立て、ネイティブウィンドウで表示する。

--serve を付けるとウィンドウを開かず、ブラウザ確認用にURLだけ表示する。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, quote, unquote, urlparse

if sys.platform == "darwin":  # Finderから起動するとHomebrewのパスが通っていない
    os.environ["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", "")

import language  # noqa: E402

if __name__ == "__main__" and "--serve" not in sys.argv:
    language.match_macos()  # 起動し直すことがあるので、ほかの用意より先に

import paper  # noqa: E402
import updates  # noqa: E402
from separator import EXPORT_FORMATS, TABS, ChangedElsewhere, Library, encode, usable_models  # noqa: E402
from share import ABOUT, Share  # noqa: E402
from updates import version  # noqa: E402

MAX_EXPORT = 2 << 30  # 書き出す WAV の上限（2GB。44.1kHz・16bit・ステレオで3時間ほど）

WEB = Path(__file__).parent / "web"
# 歌詞・タブ譜の手直しを捨てる操作と、その種類
DISCARDS = {"transcribe": "lyrics", "reset-lyrics": "lyrics", "tab": "tab", "reset-tab": "tab",
            "bass-tab": "bass_tab", "reset-bass-tab": "bass_tab"}
PAGES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
         "/i18n.js": ("i18n.js", "text/javascript"),
         "/bars.js": ("bars.js", "text/javascript"),
         "/chords.js": ("chords.js", "text/javascript"),
         "/sheet.js": ("sheet.js", "text/javascript"),
         "/tabedit.js": ("tabedit.js", "text/javascript"),
         "/midi.js": ("midi.js", "text/javascript"),
         "/lyricfit.js": ("lyricfit.js", "text/javascript"),
         "/engine.js": ("engine.js", "text/javascript"),
         "/render.js": ("render.js", "text/javascript"),
         "/style.css": ("style.css", "text/css")}
library = Library()
share = Share(lambda: library)  # スマホ・タブレットに曲を渡す、LAN のサーバー（画面を開いている間だけ）
chosen_folder = None  # 曲をまとめて追加するために、画面で選んだフォルダ。この中のファイルだけを、場所の指定で追加できる
menu = None  # メニューバー（Mac は macmenu、Windows は winmenu モジュール。ほかの OS と --serve のときはなし）
window = None  # ネイティブのウィンドウ（--serve のときはなし）。フォルダを選ぶ画面に使う


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def allowed(self):
        # 他のWebサイトからこのサーバーを操作されないようにする
        host = self.headers.get("Host", "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return False
        return self.command == "GET" or self.headers.get("X-Stem-Player") == "1"

    def reply(self, data, status=200):
        self.send_body(json.dumps(data, ensure_ascii=False).encode(), "application/json", status)

    def send_body(self, body, mime, status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime + ("; charset=utf-8" if "audio" not in mime else ""))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.allowed():
            return self.reply({"error": "forbidden"}, 403)
        path = urlparse(self.path).path
        if path in PAGES:
            name, mime = PAGES[path]
            return self.send_body((WEB / name).read_bytes(), mime)
        if path == "/language.js":
            return self.send_body(language.script().encode(), "text/javascript")
        if path == "/api/songs":
            return self.reply(library.list())
        parts = path.strip("/").split("/")
        if path == "/api/setlists":
            return self.reply(library.list_setlists())
        if path == "/api/update":
            return self.reply(updates.status())
        if path == "/api/share":
            return self.reply(share.status())
        if path == "/api/models":
            return self.reply({"models": usable_models()})
        if path == "/api/library":
            return self.reply({"unavailable": library.unavailable})
        if path == "/api/settings":
            return self.reply({**library.settings(), "can_choose": window is not None, "language": language.choice()})
        if len(parts) == 5 and parts[:2] == ["api", "songs"] and parts[3] == "stems":
            file = library.stem_path(parts[2], parts[4])
            if file and file.exists():
                return self.send_audio(file)
        if len(parts) == 4 and parts[:2] == ["api", "songs"] and parts[3] == "beats":
            file = library.beats_path(parts[2])
            if file and file.exists():
                return self.send_body(file.read_bytes(), "application/json")
        if len(parts) == 4 and parts[:2] == ["api", "songs"] and parts[3] == "lyrics":
            return self.reply_edited(parts[2], "lyrics", lambda: library.lyrics(parts[2]))
        if path == "/api/tunings":
            import tab
            return self.reply({"tunings": {i: [{"id": k, "name": name, "tuning": t} for k, (name, t) in tunings.items()]
                                           for i, tunings in tab.TUNINGS.items()}, "max_capo": tab.MAX_CAPO})
        if len(parts) == 4 and parts[:2] == ["api", "songs"] and parts[3] in ("tab", "bass-tab"):
            instrument = "bass" if parts[3] == "bass-tab" else "guitar"
            return self.reply_edited(parts[2], TABS[instrument], lambda: library.tab(parts[2], instrument))
        if len(parts) == 4 and parts[:2] == ["api", "songs"] and parts[3] == "drums":
            try:
                if data := library.drums(parts[2]):
                    return self.reply(data)
            except ValueError as e:  # 同期の途中などで読めない
                return self.reply({"error": str(e)}, 503)
        if len(parts) == 4 and parts[:2] == ["api", "songs"] and parts[3] == "sections":
            try:
                if (data := library.sections(parts[2])) is not None:
                    return self.reply({"sections": data})
            except ValueError as e:  # 同期の途中などで読めない
                return self.reply({"error": str(e)}, 503)
        if len(parts) == 4 and parts[:2] == ["api", "songs"] and parts[3] == "mixer" and library.folder(parts[2]):
            error = library.mixer_error(parts[2])
            return self.reply({"mixer": library.mixer(parts[2]), **({"error": error} if error else {})})
        if len(parts) == 4 and parts[:2] == ["api", "songs"] and parts[3] == "chords":
            if data := library.chords(parts[2]):
                return self.reply(data)
        self.reply({"error": "見つかりません"}, 404)

    def reply_edited(self, song_id, kind, read):
        """歌詞・タブ譜を返す。revision は、手直しを保存するときに送り返してもらい、その間に変わったかを見分ける。"""
        revision = library.revision(song_id, kind)  # 先に求める（読む間に変わったら、保存のときに確かめることになる）
        try:
            if data := read():
                return self.reply({**data, "revision": revision})
        except ValueError as e:  # 同期の途中などで読めない
            return self.reply({"error": str(e)}, 503)
        self.reply({"error": "見つかりません"}, 404)

    def send_audio(self, file):
        self.send_response(200)
        self.send_header("Content-Type", "audio/flac")
        self.send_header("Content-Length", str(file.stat().st_size))
        self.end_headers()
        try:
            with file.open("rb") as f:
                shutil.copyfileobj(f, self.wfile)
        except (BrokenPipeError, ConnectionResetError):
            pass  # 読み込み中に別の曲へ切り替えた

    def do_POST(self):
        if not self.allowed():
            return self.reply({"error": "forbidden"}, 403)
        url = urlparse(self.path)
        parts = url.path.strip("/").split("/")
        if url.path == "/api/export":
            return self.export(parse_qs(url.query))
        if url.path in ("/api/print", "/api/pdf"):
            return self.print_sheet(url.path == "/api/pdf", parse_qs(url.query))
        if url.path == "/api/songs":
            query = parse_qs(url.query)
            try:
                song = library.create(query["name"][0], query["model"][0], self.rfile,
                                      int(self.headers["Content-Length"]))
            except (KeyError, TypeError, ValueError, OSError) as e:
                self.close_connection = True
                return self.reply({"error": str(e)}, 400)
            return self.reply(song, 201)
        if url.path == "/api/menu":
            try:
                if menu:
                    menu.update(self.read_json())
                    return self.reply({"ok": True})
            except (KeyError, TypeError, ValueError) as e:
                return self.reply({"error": str(e)}, 400)
        if url.path == "/api/window":  # 画面で押した F11 など（Windows）
            action = getattr(menu, "window_action", None)
            if action:
                try:
                    action(self.read_json()["action"])
                    return self.reply({"ok": True})
                except (KeyError, TypeError, ValueError) as e:
                    return self.reply({"error": str(e)}, 400)
        if url.path.startswith("/api/update/"):
            return self.update_action(url.path.removeprefix("/api/update/"))
        if url.path == "/api/share/start":
            try:
                return self.reply(share.start())
            except (OSError, ValueError) as e:
                return self.reply({"error": str(e)}, 400)
        if url.path == "/api/share/stop":
            share.stop()
            return self.reply({"ok": True})
        if url.path == "/api/share/about":  # 紹介ページの、アプリの説明を開く
            webbrowser.open(ABOUT)
            return self.reply({"ok": True})
        if url.path == "/api/folder/choose":
            return self.choose_song_folder()
        if url.path == "/api/folder/add":
            try:
                body = self.read_json()
                return self.reply(add_from_folder(body["path"], body["model"]), 201)
            except (AttributeError, KeyError, TypeError, ValueError, OSError) as e:
                return self.reply({"error": str(e)}, 400)
        if parts[:2] == ["api", "setlists"]:
            return self.setlist_action(parts[2:])
        if url.path == "/api/settings/library":
            try:
                body = self.read_json()
                return self.reply(library.change_library(body["path"], bool(body.get("move"))))
            except (AttributeError, KeyError, TypeError, ValueError) as e:
                return self.reply({"error": str(e)}, 400)
            except OSError as e:
                return self.reply({"error": f"フォルダを使えませんでした: {e}"}, 400)
        if url.path == "/api/settings/language":  # 画面は、このあと自分で読み込み直す
            try:
                language.choose(self.read_json()["language"])
            except (KeyError, TypeError, ValueError) as e:
                return self.reply({"error": str(e)}, 400)
            except OSError:
                return self.reply({"error": "設定を保存できませんでした"}, 400)
            if menu:
                menu.rebuild()
            return self.reply({"ok": True})
        if url.path == "/api/settings/choose":
            return self.reply({"path": choose_folder()})
        if len(parts) == 4 and parts[:2] == ["api", "songs"]:
            song_id, action = unquote(parts[2]), parts[3]
            if action == "rename":
                try:
                    body = self.read_json()
                    if library.rename(song_id, body["title"], body.get("artist", ""), body.get("base")):
                        return self.reply({"ok": True})
                except (AttributeError, KeyError, TypeError, ValueError, OSError) as e:
                    return self.reply({"error": str(e)}, 400)
            if action == "stem-order":
                try:
                    if library.order_stems(song_id, self.read_json()["stems"]):
                        return self.reply({"ok": True})
                except (KeyError, TypeError, ValueError, OSError) as e:
                    return self.reply({"error": str(e)}, 400)
            if action == "cancel":  # ちょうど終わったところなら、止めるものがないだけなので、エラーにはしない
                return self.reply({"cancelled": library.cancel(song_id, parse_qs(url.query).get("job", [""])[0])})
            if action == "retry" and library.retry(song_id):
                return self.reply({"ok": True})
            if action == "analyze" and library.analyze(song_id):
                return self.reply({"ok": True})
            if action == "analyze-chords" and library.analyze_chords(song_id):
                return self.reply({"ok": True})
            if action == "chords":
                try:
                    if self.edit_chords(song_id, parse_qs(url.query, keep_blank_values=True)):
                        return self.reply({"ok": True})
                except (KeyError, ValueError) as e:
                    return self.reply({"error": str(e)}, 400)
            if action == "key":  # mode: set（root と minor のキーにする）/ reset（推定に戻す）
                try:
                    query = {k: v[0] for k, v in parse_qs(url.query).items()}
                    if query["mode"] not in ("set", "reset"):
                        raise ValueError("不明な操作です")
                    key = {"root": int(query["root"]), "minor": query["minor"] == "1"} if query["mode"] == "set" else None
                    if library.edit_key(song_id, key):
                        return self.reply({"ok": True})
                except (KeyError, ValueError) as e:
                    return self.reply({"error": str(e)}, 400)
            if action == "lyrics":
                try:
                    body = self.read_json()
                    if library.edit_lyrics(song_id, body.get("lines"), body.get("revision")):
                        return self.reply({"ok": True})
                except ChangedElsewhere as e:
                    return self.reply({"error": str(e), "revision": e.revision}, 409)
                except (AttributeError, ValueError, OSError) as e:
                    return self.reply({"error": str(e)}, 400)
            if action == "sections":
                try:
                    if library.save_sections(song_id, self.read_json().get("sections")):
                        return self.reply({"ok": True})
                except (AttributeError, ValueError, OSError) as e:
                    return self.reply({"error": str(e)}, 400)
            if action == "mixer":
                try:
                    if library.save_mixer(song_id, self.read_json()):
                        return self.reply({"ok": True})
                except (ValueError, OSError) as e:
                    return self.reply({"error": str(e)}, 400)
            if action in DISCARDS:
                try:
                    body = self.read_json() if int(self.headers.get("Content-Length") or 0) else {}
                    # 結果に戻す操作は、手直しが画面に出ているときだけできるので、値がなければ確かめない
                    if not action.startswith("reset-") or "revision" in body:
                        library.check_discard(song_id, DISCARDS[action], body.get("revision"))
                except ChangedElsewhere as e:
                    return self.reply({"error": str(e), "revision": e.revision}, 409)
                except (AttributeError, TypeError, ValueError) as e:
                    return self.reply({"error": str(e)}, 400)
            if action == "reset-lyrics" and library.reset_lyrics(song_id):
                return self.reply({"ok": True})
            if action == "transcribe" and library.transcribe(song_id):
                return self.reply({"ok": True})
            if action in ("edit-tab", "edit-bass-tab"):
                try:
                    body = self.read_json()
                    if library.edit_tab(song_id, "bass" if action == "edit-bass-tab" else "guitar",
                                        body.get("notes"), body.get("revision")):
                        return self.reply({"ok": True})
                except ChangedElsewhere as e:
                    return self.reply({"error": str(e), "revision": e.revision}, 409)
                except (AttributeError, ValueError, OSError) as e:
                    return self.reply({"error": str(e)}, 400)
            if action == "tab-tuning":
                try:
                    body = self.read_json()
                    if body.get("instrument") in TABS:
                        library.check_discard(song_id, TABS[body["instrument"]], body.get("revision"))
                    if library.retune_tab(song_id, body.get("instrument"), body.get("tuning"), body.get("capo")):
                        return self.reply({"ok": True})
                except ChangedElsewhere as e:
                    return self.reply({"error": str(e), "revision": e.revision}, 409)
                except (AttributeError, ValueError, OSError) as e:
                    return self.reply({"error": str(e)}, 400)
            if action in ("reset-tab", "reset-bass-tab") and library.reset_tab(
                    song_id, "bass" if action == "reset-bass-tab" else "guitar"):
                return self.reply({"ok": True})
            if action in ("tab", "bass-tab") and library.transcribe_tab(song_id, "bass" if action == "bass-tab" else "guitar"):
                return self.reply({"ok": True})
            if action == "drums" and library.transcribe_drums(song_id):
                return self.reply({"ok": True})
            if action == "adjust":
                query = parse_qs(url.query)
                try:
                    first = float(query["first"][0]) if "first" in query else None
                    if library.adjust(song_id, first, float(query["scale"][0])):
                        return self.reply({"ok": True})
                except (KeyError, ValueError, OSError) as e:
                    return self.reply({"error": str(e)}, 400)
            if action == "delete" and library.delete(song_id):
                return self.reply({"ok": True})
            if action == "reveal" and (folder := library.folder(song_id)):
                stems = folder / "stems"
                reveal(stems if stems.exists() else folder)
                return self.reply({"ok": True})
        self.reply({"error": "見つかりません"}, 404)

    def export(self, query):
        """画面で作った WAV か MIDI（本文）を、指定の形式にして保存する。
        アプリの画面なら保存先を選ばせて保存し、Finder で表示する。ブラウザで開いているときは、ファイルを返す。"""
        try:
            fmt, name = query["format"][0], safe_name(query["name"][0])
            length = int(self.headers["Content-Length"])
            if fmt not in EXPORT_FORMATS or not 44 < length <= MAX_EXPORT:
                raise ValueError("書き出しの値が正しくありません")
        except (KeyError, TypeError, ValueError) as e:
            self.close_connection = True
            return self.reply({"error": str(e)}, 400)
        filename = f"{name}.{EXPORT_FORMATS[fmt][0]}"
        with tempfile.TemporaryDirectory(prefix="stem-player-export-") as work:
            source, out = Path(work) / "source", Path(work) / filename
            with source.open("wb") as f:
                left = length
                while left > 0:
                    chunk = self.rfile.read(min(left, 1 << 20))
                    if not chunk:
                        raise ConnectionError("書き出すデータを受け取れませんでした")
                    f.write(chunk)
                    left -= len(chunk)
            try:
                encode(source, out, fmt, query.get("title", [None])[0])
            except Exception as e:
                return self.reply({"error": f"書き出せませんでした（{e}）"}, 500)
            if window is None:
                return self.send_file(out, filename)
            target = choose_save_path(filename)
            if not target:
                return self.reply({"cancelled": True})
            shutil.move(str(out), target)
        reveal_file(target)
        return self.reply({"saved": target})

    def print_sheet(self, pdf, query):
        """画面に用意した譜面を印刷するか、保存先を選ばせて PDF に保存し、Finder で表示する。
        アプリのウィンドウでないときと、印刷を画面の側に任せるときは { browser: true } を返す（画面が window.print() を使う）。"""
        try:
            name = safe_name(query["name"][0])
        except KeyError as e:
            return self.reply({"error": str(e)}, 400)
        try:
            if window is None or (not pdf and not paper.print_page(window, name)):
                return self.reply({"browser": True})
            if not pdf:
                return self.reply({"ok": True})
            target = choose_save_path(f"{name}.pdf")
            if not target:
                return self.reply({"cancelled": True})
            with tempfile.TemporaryDirectory(prefix="stem-player-pdf-") as work:  # できてから、選んだ場所に置く
                file = Path(work) / "sheet.pdf"
                paper.save_pdf(window, name, file)
                shutil.move(str(file), target)
        except OSError as e:
            return self.reply({"error": f"{'保存' if pdf else '印刷'}できませんでした（{e}）"}, 500)
        reveal_file(target)
        return self.reply({"saved": target})

    def send_file(self, file, filename):
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(file.stat().st_size))
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(filename)}")
        self.end_headers()
        with file.open("rb") as f:
            shutil.copyfileobj(f, self.wfile)

    def update_action(self, action):
        """POST /api/update/check（今すぐ確かめる）、open（リリースのページを開く）、skip（この版は知らせない）、enable（知らせるか）"""
        try:
            if action == "check":
                return self.reply(updates.status(now=True))
            if action == "open":
                webbrowser.open(f"{updates.RELEASES}/latest")
                return self.reply({"ok": True})
            if action == "skip":
                updates.skip(self.read_json()["version"])
                return self.reply({"ok": True})
            if action == "enable":
                updates.enable(self.read_json()["on"])
                return self.reply({"ok": True})
        except (KeyError, TypeError, ValueError) as e:
            return self.reply({"error": str(e)}, 400)
        except OSError:
            return self.reply({"error": "確かめられませんでした。インターネットにつながっているか確認してください" if action == "check"
                               else "設定を保存できませんでした"}, 502 if action == "check" else 400)
        return self.reply({"error": "見つかりません"}, 404)

    def setlist_action(self, rest):
        """POST /api/setlists（作る）、/api/setlists/<id>（名前・曲を変える）、/api/setlists/<id>/delete"""
        try:
            if not rest:
                return self.reply(library.create_setlist(self.read_json().get("name")), 201)
            setlist_id = unquote(rest[0])
            if rest[1:] == ["delete"]:
                if library.delete_setlist(setlist_id):
                    return self.reply({"ok": True})
            elif len(rest) == 1:
                body = self.read_json()
                if library.update_setlist(setlist_id, body.get("name"), body.get("songs")):
                    return self.reply({"ok": True})
        except (AttributeError, TypeError, ValueError) as e:
            return self.reply({"error": str(e)}, 400)
        return self.reply({"error": "見つかりません"}, 404)

    def choose_song_folder(self):
        """曲をまとめて追加するフォルダを選ぶ画面を出し、中のファイルの一覧を返す。"""
        global chosen_folder
        if window is None:  # ブラウザで開いているときは、ブラウザの画面で選ぶ
            return self.reply({"can_choose": False, "folder": None})
        path = choose_folder()
        if not path:
            return self.reply({"can_choose": True, "folder": None})
        chosen_folder = Path(path).resolve()
        return self.reply({"can_choose": True, "folder": {"name": chosen_folder.name or str(chosen_folder),
                                                          "files": list_files(chosen_folder)}})

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= 2 << 20:
            raise ValueError("送られたデータが大きすぎるか、空です")
        return json.loads(self.rfile.read(length))

    def edit_chords(self, song_id, query):
        """mode: set（root, suffix, bassのコードにする）/ none（コードなし）/ reset（検出結果に戻す）"""
        mode, chord = query["mode"][0], None
        if mode not in ("set", "none", "reset"):
            raise ValueError("不明な操作です")
        if mode == "set":
            chord = {"root": int(query["root"][0]), "suffix": query["suffix"][0],
                     "bass": int(query["bass"][0]) if "bass" in query else None}
        return library.edit_chords(song_id, int(query["from"][0]), int(query["to"][0]), chord, mode == "reset")


def reveal(folder):
    """フォルダをFinder（Windowsではエクスプローラー）で開く。"""
    if sys.platform == "win32":
        os.startfile(folder)
    else:
        subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", folder])


def choose_save_path(name):
    """保存先を選ぶ画面を出し、選んだパスを返す（キャンセルならNone）。"""
    import webview
    kind = webview.FileDialog.SAVE if hasattr(webview, "FileDialog") else webview.SAVE_DIALOG
    result = window.create_file_dialog(kind, save_filename=name)
    if isinstance(result, (list, tuple)):
        result = result[0] if result else None
    return str(result) if result else None


def reveal_file(path):
    """ファイルを選んだ状態で、Finder（Windowsではエクスプローラー）を開く。"""
    if sys.platform == "win32":
        subprocess.run(["explorer", "/select,", str(path)])
    elif sys.platform == "darwin":
        subprocess.run(["open", "-R", str(path)])
    else:
        subprocess.run(["xdg-open", str(Path(path).parent)])


def safe_name(name):
    """ファイル名に使えない文字を除く。"""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    return name[:150] or "Stem Player"


def choose_folder():
    """フォルダを選ぶ画面を出し、選んだフォルダを返す（キャンセルならNone）。"""
    if window is None:
        return None
    import webview
    kind = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
    result = window.create_file_dialog(kind)
    return str(result[0]) if result else None


def list_files(folder):
    """フォルダの中のファイルを、サブフォルダも含めて相対パスで返す。どれが曲かは画面側（folderSongs）で決める。"""
    files = []
    for root, folders, names in os.walk(folder):
        folders[:] = [f for f in folders if not f.startswith(".")]
        files += [(Path(root) / name).relative_to(folder).as_posix() for name in names if not name.startswith(".")]
    return files


def add_from_folder(path, model):
    """選んだフォルダの中のファイルを曲として追加する。path はフォルダからの相対パス。"""
    if chosen_folder is None:
        raise ValueError("フォルダを選び直してください")
    file = (chosen_folder / path).resolve()
    if not file.is_relative_to(chosen_folder) or not file.is_file():
        raise ValueError("ファイルが見つかりません")
    with file.open("rb") as f:
        return library.create(file.name, model, f, file.stat().st_size)


def set_dock_icon():
    """実行中のプロセスはPythonなので、Dockのアイコンは自分で設定する。"""
    from AppKit import NSApplication, NSImage
    image = NSImage.alloc().initWithContentsOfFile_(str(Path(__file__).parent / "icon" / "icon.icns"))
    if image:
        NSApplication.sharedApplication().setApplicationIconImage_(image)


def set_windows_icon():
    """Windowsで、タスクバーにPythonではなくアプリのアイコンを出す（ウィンドウが開いてから呼ぶ）。"""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    # 64ビットではハンドルが切り詰められないよう、型を決めておく
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    hwnd = user32.FindWindowW(None, "Stem Player")
    path = str(Path(__file__).parent / "icon" / "icon.ico")
    for kind, size in ((0, 16), (1, 32)):  # WM_SETICON の ICON_SMALL / ICON_BIG
        icon = user32.LoadImageW(None, path, 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
        if hwnd and icon:
            user32.SendMessageW(hwnd, 0x80, kind, icon)


def main():
    global menu, window
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    url = f"http://127.0.0.1:{server.server_port}/"
    try:
        if "--serve" in sys.argv:
            print(url, flush=True)
            server.serve_forever()
        else:
            if sys.platform == "darwin":
                import macmenu as menu
                menu.prepare()
            import webview
            Thread(target=server.serve_forever, daemon=True).start()
            if sys.platform == "win32":
                # Pythonとは別のアプリとしてタスクバーにまとめる
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("StemPlayer.App")
                # インストーラが、起動中かどうかを見分けるための印（アプリが終わると消える）
                ctypes.windll.kernel32.CreateMutexW(None, False, "StemPlayer.App")
            window = webview.create_window("Stem Player", url, width=1180, height=760, min_size=(820, 520),
                                           background_color="#16191d")
            if sys.platform == "darwin":
                set_dock_icon()
                window.events.shown += lambda: menu.install(window, version(), library.shutdown)
                window.events.loaded += lambda: window.evaluate_js("connectMenu()")  # 読み込み直したときも、つなぎ直す
            elif sys.platform == "win32":
                import winmenu as menu
                window.events.shown += set_windows_icon
                window.events.shown += lambda: menu.install(window, version())
                # Ctrl のショートカットは画面が受け取る（WebView2 で押したキーは、メニューに届かない）
                window.events.loaded += lambda: window.evaluate_js(f"connectMenu({json.dumps(menu.KEYS)})")
            webview.start()
    except KeyboardInterrupt:
        pass
    finally:
        share.stop()
        library.shutdown()


if __name__ == "__main__":
    main()
