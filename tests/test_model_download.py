"""歌詞のモデルの保存と読み込み（lyrics.load_model）のテスト。

本物の huggingface_hub を、このパソコンの中に立てた Hugging Face の代わりのサーバーにつなぎ、どんな通信をしたかを確かめる。
Whisper は、モデルのファイルの中身だけを確かめる偽物に置き換える。
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = Path(os.environ.get("STEM_PLAYER_APP_DIR") or ROOT)  # 配布用のアプリの中のコードを確かめるときは、その場所

REPO = "test/model"
COMMIT = "1" * 40
FILES = {"config.json": b'{"a": 1}', "preprocessor_config.json": b'{"b": 2}', "tokenizer.json": b'{"c": 3}',
         "vocabulary.json": b'["d"]', "model.bin": b"model" * 1000, "README.md": b"readme"}
USED = set(FILES) - {"README.md"}

# lyrics.py を読み込んで、モデルを開くところまで動かす。FAIL があれば、ファイルが正しくても開けないことにする
CODE = f"""
import os, sys, types
from pathlib import Path
class WhisperModel:
    def __init__(self, folder, **options):
        if Path(folder, "model.bin").read_bytes() != b"model" * 1000 or os.environ.get("FAIL"):
            raise RuntimeError("モデルを読み込めません")
        for name in {sorted(USED)!r}:
            assert Path(folder, name).is_file(), name
sys.modules["faster_whisper"] = types.ModuleType("faster_whisper")
sys.modules["faster_whisper"].WhisperModel = WhisperModel
import lyrics
lyrics.load_model({REPO!r})
"""


def git_id(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class Hub(BaseHTTPRequestHandler):
    """モデルの一覧とファイルを返す、Hugging Face の代わり。model.bin は、本物と同じように Git LFS のファイルとして返す。"""
    requests, refuse = [], set()

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = self.path.split("?")[0]
        name = path.rsplit("/", 1)[-1]
        self.requests.append((self.command, path, self.headers.get("User-Agent", "")))
        if path == f"/api/models/{REPO}/revision/main":
            self.reply(json.dumps({"id": REPO, "sha": COMMIT, "siblings": []}).encode())
        elif path == f"/api/models/{REPO}/tree/{COMMIT}":
            self.reply(json.dumps([self.entry(name, data) for name, data in FILES.items()]).encode())
        elif path == f"/{REPO}/resolve/{COMMIT}/{name}" and name in FILES and name not in self.refuse:
            self.reply(FILES[name], hashlib.sha256(FILES[name]).hexdigest() if name == "model.bin" else git_id(FILES[name]))
        else:
            self.send_response(403)
            self.send_header("Content-Length", "0")
            self.end_headers()

    @staticmethod
    def entry(name, data):
        entry = {"type": "file", "path": name, "size": len(data), "oid": git_id(data)}
        if name == "model.bin":
            sha256 = hashlib.sha256(data).hexdigest()
            pointer = f"version https://git-lfs.github.com/spec/v1\noid sha256:{sha256}\nsize {len(data)}\n".encode()
            entry.update(oid=git_id(pointer), lfs={"oid": sha256, "size": len(data), "pointerSize": len(pointer)})
        return entry

    def reply(self, body, etag=None):
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Repo-Commit", COMMIT)
        if etag:
            self.send_header("ETag", f'"{etag}"')
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(body)

    def log_message(self, *args):
        pass


@unittest.skipUnless(find_spec("huggingface_hub"), "huggingface_hub がないため")
class ModelDownloadTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        Hub.requests, Hub.refuse = [], set()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Hub)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def run_python(self, code=CODE, ok=True, **extra):
        """別のプロセスで動かし、その間の通信 [(メソッド, パス)] を返す。"""
        Hub.requests.clear()
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("HF_", "HUGGINGFACE_")) and k.upper() != "PYTHONPATH"}
        env.update(HF_HOME=str(self.home), HF_ENDPOINT=f"http://127.0.0.1:{self.server.server_port}", NO_PROXY="127.0.0.1",
                   HF_HUB_DISABLE_TELEMETRY="0",  # 利用者の設定があっても止める
                   PYTHONPATH=str(APP), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", **extra)
        result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, encoding="utf-8", timeout=120)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        self.error = result.stderr
        return [(method, path) for method, path, _ in Hub.requests]

    def saved(self, name):
        return self.home / "hub" / "models--test--model" / "snapshots" / COMMIT / name

    def fetched(self, requests):
        return {path.rsplit("/", 1)[-1] for method, path in requests if method == "GET" and "/resolve/" in path}

    def test_no_requests_once_saved(self):
        self.assertEqual(self.fetched(self.run_python()), USED, "初めては、使うファイルだけを取ってくる")
        self.assertEqual(self.run_python(), [], "保存済みなら、何も通信しない")

    def test_sends_no_telemetry(self):
        paths = {path for _, path in self.run_python()}
        self.assertEqual({p for p in paths if REPO not in p}, set(), "モデルを取ってくる以外の通信をしない")
        self.assertFalse([agent for *_, agent in Hub.requests if "torch" in agent])
        self.run_python("import sys, types\n"
                        "sys.modules['faster_whisper'] = types.SimpleNamespace(WhisperModel=None)\n"
                        "import lyrics, huggingface_hub, hf_xet\n"
                        "assert huggingface_hub.constants.HF_HUB_DISABLE_TELEMETRY\n"
                        # 実際にダウンロードする部品（hf_xet）が、速さなどを送らない設定になっているか
                        "assert hf_xet.XetConfig().get('telemetry.enabled') is False")

    def test_interrupted_download(self):
        Hub.refuse = {"model.bin"}
        self.run_python(ok=False)
        self.assertFalse(self.saved("model.bin").exists())
        Hub.refuse = set()
        self.assertIn("model.bin", self.fetched(self.run_python()), "途中で切れたら、次に残りを取ってくる")
        self.assertEqual(self.run_python(), [])

    def test_missing_file(self):
        self.run_python()
        for name in ("tokenizer.json", "model.bin"):
            file = self.saved(name)
            file.resolve().unlink()  # Windows ではリンクではなく、ファイルそのもの
            file.unlink(missing_ok=True)
            self.assertEqual(self.fetched(self.run_python()), {name}, "足りないファイルだけを取ってくる")
            self.assertEqual(self.run_python(), [])

    def test_broken_file(self):
        self.run_python()
        for name, data in (("model.bin", b"model" * 10), ("model.bin", bytes(5000)),  # 途中までと、大きさは合うが中身が空
                           ("preprocessor_config.json", bytes(8)), ("config.json", b"")):
            self.saved(name).write_bytes(data)
            self.assertEqual(self.fetched(self.run_python()), {name}, "壊れたファイルだけを取り直す")
            self.assertEqual(self.saved(name).read_bytes(), FILES[name])
            self.assertEqual(self.run_python(), [])

    def test_other_errors_do_not_download_again(self):
        self.run_python()
        self.assertEqual(self.run_python(ok=False, FAIL="1"), [], "ファイルが正しければ、取り直さない")
        self.assertIn("モデルを読み込めません", self.error.strip().splitlines()[-1])

    def test_saved_without_a_list_of_files(self):
        """ほかのアプリが保存したなどで、そろっているかわからないときは、一度だけ確かめに行く。"""
        self.run_python()
        for file in (self.home / "hub" / "models--test--model" / "trees").iterdir():
            file.unlink()
        self.assertEqual(self.fetched(self.run_python()), set(), "あるファイルは取り直さない")
        self.assertEqual(self.run_python(), [])


if __name__ == "__main__":
    unittest.main()
