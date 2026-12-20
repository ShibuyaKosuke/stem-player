"""スマホ・タブレットのアプリに、同じ Wi-Fi の中で曲を渡す。

画面用のサーバー（app.py、127.0.0.1 だけ）とは別に、読み取り専用のサーバーを LAN に出す。
試験中の機能で、設定ファイル（settings.json）に "share": true と書いたときだけ使える。
出すのは「スマホ・タブレットに送る」の画面を開いている間だけ。開くたびに合言葉（token）を作り直し、
QR コードで渡す。合言葉のない要求は、何があるかも教えずに断る。
"""
import hmac
import io
import json
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlencode, urlparse

from separator import load_settings

# 渡すファイル。元の曲（source.*）は渡さない。ここにないものは、要求されても断る
FILES = ("meta.json", "beats.json", "chords.json", "chord_edits.json", "lyrics.json", "lyrics_edits.json",
         "tab.json", "tab_edits.json", "bass_tab.json", "bass_tab_edits.json", "sections.json", "mixer.json")
IDLE = 600  # 画面からの確認も、アプリからの要求も、この秒数なければ閉じる（画面が閉じられずに消えたとき）


def enabled():
    """設定ファイルで有効にしてあるか。"""
    return load_settings().get("share") is True


def addresses():
    """このパソコンの、LAN でのアドレス。インターネットに出るときに使うものを先頭にする。"""
    found = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # 経路を調べるだけで、何も送らない（UDP）
            found.append(s.getsockname()[0])
        except OSError:
            pass
    try:
        found += [info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    return [a for a in dict.fromkeys(found) if not a.startswith(("127.", "169.254.", "0."))]


def song_files(library, song):
    """渡すファイルの { 名前: { size, modified } }。アプリは、前に取り込んだものと比べて、変わったものだけを取る。"""
    folder = library.folder(song["id"])
    names = [*FILES, *(f"stems/{stem}.flac" for stem in song["stems"])]
    files = {}
    for name in names:
        try:
            info = (folder / name).stat()
        except (OSError, TypeError):
            continue
        files[name] = {"size": info.st_size, "modified": int(info.st_mtime)}
    return files


class Share:
    """library は、今のライブラリを返す関数。"""

    def __init__(self, library):
        self.library = library
        self.lock = threading.Lock()
        self.server = None
        self.token = None
        self.seen = 0
        self.sent = {}  # 送った曲 { id: 曲名 }

    def start(self):
        """共有を始めて、アプリで開く URL と QR コード（SVG）を返す。"""
        if not enabled():
            raise ValueError("この機能は有効になっていません")
        import segno
        hosts = addresses()
        if not hosts:
            raise ValueError("ネットワークにつながっていません。Wi-Fi につないでから、もう一度開いてください")
        self.stop()
        with self.lock:
            self.token = secrets.token_urlsafe(24)
            self.sent = {}
            self.seen = time.monotonic()
            self.server = ThreadingHTTPServer(("0.0.0.0", 0), self._handler(self.token))
            self.server.daemon_threads = True
            server = self.server
            threading.Thread(target=server.serve_forever, daemon=True).start()
            threading.Thread(target=self._watch, args=(server,), daemon=True).start()
            query = urlencode({"hosts": ",".join(hosts), "port": server.server_port, "token": self.token})
        url = f"stemplayer://import?{query}"
        svg = io.BytesIO()
        segno.make(url, error="m").save(svg, kind="svg", border=4, scale=1, light="#fff", xmldecl=False, svgclass=None,
                                        lineclass=None, omitsize=True)
        return {"url": url, "svg": svg.getvalue().decode()}

    def stop(self):
        with self.lock:
            server, self.server, self.token = self.server, None, None
        if server:
            server.shutdown()
            server.server_close()

    def status(self):
        """画面からの確認。呼ばれている間は、閉じずに続ける。"""
        with self.lock:
            self.seen = time.monotonic()
            return {"active": self.server is not None, "sent": list(self.sent.values())}

    def _watch(self, server):
        while self.server is server:
            if time.monotonic() - self.seen > IDLE:
                return self.stop()
            time.sleep(min(5, IDLE))

    def _handler(self, token):
        share = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 60  # 途中で切れた相手を待ち続けない

            def log_message(self, *args):
                pass

            def reply(self, data, status=200):
                body = json.dumps(data, ensure_ascii=False).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                given = self.headers.get("Authorization", "").encode("utf-8", "replace")
                # 閉じたあとも、つながったままの相手に渡さないよう、今の合言葉かも見る
                if not hmac.compare_digest(given, f"Bearer {token}".encode()) or share.token != token:
                    return self.reply({"error": "forbidden"}, 403)
                share.seen = time.monotonic()
                library = share.library()
                songs = {s["id"]: s for s in library.list() if s["status"] == "done" and not s["syncing"]}
                path = unquote(urlparse(self.path).path).strip("/")
                if path == "library":
                    return self.reply({"songs": [{"id": s["id"], "title": s["title"], "artist": s.get("artist") or "",
                                                  "files": song_files(library, s)} for s in songs.values()],
                                       "setlists": library.list_setlists()})
                parts = path.split("/", 2)
                song = songs.get(parts[1]) if len(parts) == 3 and parts[0] == "songs" else None
                if not song or parts[2] not in song_files(library, song):
                    return self.reply({"error": "見つかりません"}, 404)
                self.send_file(library.folder(song["id"]) / parts[2])
                share.sent[song["id"]] = song["title"]

            def send_file(self, file):
                try:
                    with file.open("rb") as f:
                        size = file.stat().st_size
                        self.send_response(200)
                        self.send_header("Content-Type", "application/octet-stream")
                        self.send_header("Content-Length", str(size))
                        self.end_headers()
                        while chunk := f.read(1 << 20):
                            share.seen = time.monotonic()
                            self.wfile.write(chunk)
                except (ConnectionError, TimeoutError):
                    self.close_connection = True  # アプリ側で取り消した

        return Handler
