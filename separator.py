"""楽曲ライブラリの管理と、Demucsによる分割・拍とコードの解析・歌詞の書き起こし・タブ譜の採譜ジョブの実行。"""
import json
import os
import platform
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

LIBRARY = Path(os.environ.get("STEM_PLAYER_LIBRARY", Path.home() / "Music" / "Stem Player"))

# 値は順番に実行されるモデル数（進捗率の計算に使う）
MODELS = {"htdemucs": 1, "htdemucs_ft": 4, "htdemucs_6s": 1}
STEM_ORDER = ["vocals", "drums", "bass", "guitar", "piano", "other"]
PERCENT = re.compile(r"(\d+)%\|")
PROGRESS = re.compile(r"^progress (\d+)$")
WINDOWS = sys.platform == "win32"


def python():
    """子プロセスに使うPython。Windowsでpythonw（画面なし）から起動すると、ffmpegなどの黒い画面が出るので、
    コンソール用のpython.exeを使い、ウィンドウを出さない設定で起動する（start参照）。"""
    exe = Path(sys.executable)
    if WINDOWS and exe.stem.lower() == "pythonw" and exe.with_name("python.exe").exists():
        return str(exe.with_name("python.exe"))
    return sys.executable


def start(command, env=None, **options):
    """子プロセスを起動する。出力はUTF-8に揃え（Windowsの既定はShift-JIS）、Windowsではウィンドウを出さない。"""
    env = {**os.environ, **(env or {}), "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}
    if WINDOWS:
        options["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.Popen([python(), *command], env=env, **options)


# 著作権保護（DRM）付きの音声。拡張子（iTunes Store の旧保護付き・Apple Music の曲、Audible）と、
# ffprobe が報告するストリームの形式（FairPlay の drms など、暗号化されたもの）で見分ける
DRM_SUFFIXES = {".m4p", ".aa", ".aax"}
DRM_TAGS = {"drms", "drmi", "enca", "encv"}
DRM_MESSAGE = ("著作権保護（DRM）付きのファイルは分割できません。CDから取り込んだ曲や、"
               "保護のない形式で購入した曲（iTunes Storeの.m4aなど）を使ってください")


def is_protected(path):
    """著作権保護（DRM）付きの音声か。ffprobeがなければ拡張子だけで見分ける。"""
    path = Path(path)
    if path.suffix.lower() in DRM_SUFFIXES:
        return True
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return False
    try:
        result = subprocess.run(
            [ffprobe, "-v", "warning", "-show_entries", "stream=codec_tag_string", "-of", "json", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}))
        streams = json.loads(result.stdout or "{}").get("streams", [])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False
    tags = {str(s.get("codec_tag_string", "")).lower() for s in streams}
    # WMAの保護は、ffprobeが「DRM protected stream detected」と警告する
    return bool(tags & DRM_TAGS) or "drm protected" in result.stderr.lower()


def device():
    """Demucsの分割に使うGPU。Apple シリコンならMPS、NVIDIAのGPUとGPU用のPyTorchがあればCUDA、なければCPU（None）。"""
    if os.environ.get("STEM_PLAYER_CPU"):
        return None
    import torch
    if sys.platform == "darwin" and platform.machine() == "arm64" and torch.backends.mps.is_available():
        return "mps"
    if torch.cuda.is_available():
        return "cuda"
    return None
# 楽器ごとのタブ譜の項目名（曲の情報のキーと、結果のファイル名）。ギターは以前の版との互換のため "tab"
TABS = {"guitar": "tab", "bass": "bass_tab"}
CHORD_SUFFIX = re.compile(r"(?:maj|min|dim|aug|sus|add|omit|alt|m|[0-9♭♯+\-ø°△(),])*")


class Library:
    def __init__(self):
        LIBRARY.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.songs = {}
        self.setlists = []  # [{ id, name, songs: [曲のid（並び順）] }]
        self.pending = queue.Queue()
        self.process = None
        self.running_id = None
        self._load()
        threading.Thread(target=self._worker, daemon=True).start()

    # ---- 参照 ----
    def list(self):
        with self.lock:
            return sorted((dict(s) for s in self.songs.values()),
                          key=lambda s: s["created"], reverse=True)

    def list_setlists(self):
        with self.lock:
            return [dict(s, songs=list(s["songs"])) for s in self.setlists]

    def stem_path(self, song_id, stem):
        with self.lock:
            song = self.songs.get(song_id)
            if not song or stem not in song["stems"]:
                return None
        return LIBRARY / song_id / "stems" / f"{stem}.flac"

    def folder(self, song_id):
        with self.lock:
            return LIBRARY / song_id if song_id in self.songs else None

    def beats_path(self, song_id):
        with self.lock:
            song = self.songs.get(song_id)
            return LIBRARY / song_id / "beats.json" if song and song["beats"] == "done" else None

    def lyrics_path(self, song_id):
        with self.lock:
            song = self.songs.get(song_id)
            return LIBRARY / song_id / "lyrics.json" if song and song["lyrics"] == "done" else None

    def lyrics(self, song_id):
        """歌詞。手で直していれば直したものを返す（editedがTrue）。"""
        with self.lock:
            path = self.lyrics_path(song_id)
            if not path or not path.exists():
                return None
            edits = path.with_name("lyrics_edits.json")
            data = json.loads(path.read_text(encoding="utf-8"))
            if edits.exists():
                data["lines"] = json.loads(edits.read_text(encoding="utf-8"))
            data["edited"] = edits.exists()
            return data

    def edit_lyrics(self, song_id, lines):
        """手で直した歌詞の全体を保存する。各行は { start, end, text }（秒）。"""
        if not isinstance(lines, list) or len(lines) > 5000:
            raise ValueError("歌詞の値が正しくありません")
        clean = []
        for line in lines:
            try:
                start, end, text = float(line["start"]), float(line["end"]), str(line["text"]).strip()
            except (KeyError, TypeError, ValueError):
                raise ValueError("歌詞の値が正しくありません")
            if not (0 <= start <= end < 1e6) or len(text) > 1000:
                raise ValueError("歌詞の値が正しくありません")
            if text:
                clean.append({"start": round(start, 2), "end": round(end, 2), "text": text})
        clean.sort(key=lambda l: l["start"])
        with self.lock:
            path = self.lyrics_path(song_id)
            if not path:
                return False
            self._write(path.with_name("lyrics_edits.json"), clean)
        return True

    def reset_lyrics(self, song_id):
        """手で直した歌詞を捨て、書き起こした結果に戻す。"""
        with self.lock:
            path = self.lyrics_path(song_id)
            if not path:
                return False
            path.with_name("lyrics_edits.json").unlink(missing_ok=True)
        return True

    def tab_path(self, song_id, instrument="guitar"):
        kind = TABS[instrument]
        with self.lock:
            song = self.songs.get(song_id)
            return LIBRARY / song_id / f"{kind}.json" if song and song[kind] == "done" else None

    def chords(self, song_id):
        """拍ごとのコード。手で直した拍は、検出結果と置き換えて返す。"""
        with self.lock:
            song = self.songs.get(song_id)
            if not song or song["chords"] != "done":
                return None
            data = json.loads((LIBRARY / song_id / "chords.json").read_text(encoding="utf-8"))
            edits = self._chord_edits(song_id)
        for i, chord in edits.items():
            if i < len(data["chords"]):
                data["chords"][i] = chord
        data["edited"] = sorted(i for i in edits if i < len(data["chords"]))
        return data

    # ---- 操作 ----
    def create(self, filename, model, stream, length):
        if model not in MODELS:
            raise ValueError("不明なモデルです")
        name = Path(filename).name
        if Path(name).suffix.lower() in DRM_SUFFIXES:  # 受け取る前に断る
            raise ValueError(DRM_MESSAGE)
        song_id = uuid.uuid4().hex[:12]
        folder = LIBRARY / song_id
        folder.mkdir()
        source = folder / ("source" + Path(name).suffix.lower())
        try:
            with source.open("wb") as out:
                while length > 0:
                    chunk = stream.read(min(1 << 20, length))
                    if not chunk:
                        raise ValueError("ファイルの受信が途中で切れました")
                    out.write(chunk)
                    length -= len(chunk)
            if is_protected(source):
                raise ValueError(DRM_MESSAGE)
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        song = {"id": song_id, "title": Path(name).stem, "artist": "", "model": model,
                "source": source.name, "created": time.time(), "stems": [],
                "status": "queued", "progress": 0, "error": None,
                "beats": None, "first_beat": None, "bar_scale": 1, "chords": None,
                "lyrics": None, "lyrics_progress": 0, "tab": None, "tab_progress": 0,
                "bass_tab": None, "bass_tab_progress": 0}
        with self.lock:
            self.songs[song_id] = song
            self._save(song)
        self.pending.put((song_id, "separate"))
        return dict(song)

    def retry(self, song_id):
        with self.lock:
            song = self.songs.get(song_id)
            if not song or song["status"] != "error":
                return False
            song.update(status="queued", progress=0, error=None)
            self._save(song)
        self.pending.put((song_id, "separate"))
        return True

    def analyze(self, song_id):
        """拍の解析を予約する。"""
        with self.lock:
            song = self.songs.get(song_id)
            if not song or song["status"] != "done" or song["beats"] == "queued":
                return False
            song["beats"] = "queued"
            self._save(song)
        self.pending.put((song_id, "beats"))
        return True

    def analyze_chords(self, song_id):
        """コードの解析を予約する。拍ごとに求めるので、拍の解析が済んでいる必要がある。"""
        with self.lock:
            song = self.songs.get(song_id)
            if not song or song["beats"] != "done" or song["chords"] == "queued":
                return False
            song["chords"] = "queued"
            self._save(song)
        self.pending.put((song_id, "chords"))
        return True

    def edit_chords(self, song_id, first, last, chord=None, reset=False):
        """first〜last番目の拍（両端を含む）のコードを手で直す。chordがNoneならコードなし、resetなら検出結果に戻す。"""
        if chord is not None:
            root, suffix, bass = chord["root"], chord["suffix"], chord["bass"]
            if (root not in range(12) or not (bass is None or bass in range(12))
                    or len(suffix) > 16 or not CHORD_SUFFIX.fullmatch(suffix)):
                raise ValueError("コードの値が正しくありません")
        with self.lock:
            data = self.chords(song_id)
            if data is None:
                return False
            if not 0 <= first <= last < len(data["chords"]):
                raise ValueError("拍の範囲が正しくありません")
            edits = self._chord_edits(song_id)
            for i in range(first, last + 1):
                if reset:
                    edits.pop(i, None)
                else:
                    edits[i] = chord
            self._write(LIBRARY / song_id / "chord_edits.json", edits)
        return True

    def transcribe(self, song_id):
        """ボーカルのステムから歌詞を書き起こす予約をする。"""
        return self._reserve(song_id, "lyrics", "vocals")

    def transcribe_tab(self, song_id, instrument="guitar"):
        """ギターかベースのステムからタブ譜を採譜する予約をする。"""
        return self._reserve(song_id, TABS[instrument], instrument)

    def _reserve(self, song_id, kind, stem):
        with self.lock:
            song = self.songs.get(song_id)
            if (not song or song["status"] != "done" or stem not in song["stems"]
                    or song[kind] in ("queued", "processing")):
                return False
            song.update({kind: "queued", f"{kind}_progress": 0})
            self._save(song)
        self.pending.put((song_id, kind))
        return True

    def adjust(self, song_id, first_beat, bar_scale):
        """小節の数え方の手動補正を保存する。first_beatは1小節目の頭の秒数。"""
        if bar_scale not in (0.5, 1, 2) or not (first_beat is None or 0 <= first_beat < 1e6):
            raise ValueError("補正の値が正しくありません")
        with self.lock:
            song = self.songs.get(song_id)
            if not song:
                return False
            song.update(first_beat=first_beat, bar_scale=bar_scale)
            self._save(song)
        return True

    def rename(self, song_id, title, artist=""):
        """曲名とアーティスト名を変える。"""
        title, artist = str(title).strip(), str(artist or "").strip()
        if not title or len(title) > 200 or len(artist) > 200:
            raise ValueError("曲名は1〜200文字、アーティスト名は200文字までにしてください")
        with self.lock:
            song = self.songs.get(song_id)
            if not song:
                return False
            song.update(title=title, artist=artist)
            self._save(song)
        return True

    # ---- セットリスト ----
    def create_setlist(self, name):
        with self.lock:
            setlist = {"id": uuid.uuid4().hex[:12], "name": self._setlist_name(name), "songs": []}
            self.setlists.append(setlist)
            self._save_setlists()
            return dict(setlist, songs=[])

    def update_setlist(self, setlist_id, name=None, songs=None):
        """名前か、入っている曲（並び順のとおり）を変える。"""
        with self.lock:
            setlist = next((s for s in self.setlists if s["id"] == setlist_id), None)
            if not setlist:
                return False
            # 両方を確かめてから変える（片方だけ変わったまま残らないように）
            if name is not None:
                name = self._setlist_name(name)
            if songs is not None and (not isinstance(songs, list) or len(set(songs)) != len(songs)
                                      or any(i not in self.songs for i in songs)):
                raise ValueError("曲の指定が正しくありません")
            if name is not None:
                setlist["name"] = name
            if songs is not None:
                setlist["songs"] = list(songs)
            self._save_setlists()
        return True

    def delete_setlist(self, setlist_id):
        """セットリストを消す。中の曲は消さない。"""
        with self.lock:
            kept = [s for s in self.setlists if s["id"] != setlist_id]
            if len(kept) == len(self.setlists):
                return False
            self.setlists = kept
            self._save_setlists()
        return True

    def _setlist_name(self, name):
        name = str(name or "").strip()
        if not name or len(name) > 100:
            raise ValueError("セットリストの名前は1〜100文字にしてください")
        return name

    def _save_setlists(self):
        self._write(LIBRARY / "setlists.json", self.setlists)

    def delete(self, song_id):
        with self.lock:
            if not self.songs.pop(song_id, None):
                return False
            for setlist in self.setlists:  # セットリストからも外す
                if song_id in setlist["songs"]:
                    setlist["songs"].remove(song_id)
                    self._save_setlists()
            if self.running_id == song_id and self.process:
                self.process.terminate()
        folder = LIBRARY / song_id
        try:  # ゴミ箱（Windowsではごみ箱）に入れる。入れられなければ消す
            from send2trash import send2trash
            send2trash(folder)
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
        return True

    def shutdown(self):
        with self.lock:
            if self.process:
                self.process.terminate()

    # ---- 内部 ----
    def _load(self):
        self._load_songs()
        try:
            setlists = json.loads((LIBRARY / "setlists.json").read_text(encoding="utf-8"))
            self.setlists = [{"id": str(s["id"]), "name": str(s["name"]),
                              "songs": [i for i in s["songs"] if i in self.songs]} for s in setlists]
        except (OSError, ValueError, KeyError, TypeError):
            self.setlists = []

    def _load_songs(self):
        for meta in LIBRARY.glob("*/meta.json"):
            try:
                song = json.loads(meta.read_text(encoding="utf-8"))
                if song["id"] != meta.parent.name:
                    continue
            except (ValueError, KeyError, TypeError):
                continue
            if song["status"] in ("queued", "processing"):
                song.update(status="error", error="前回の終了時に分割が中断されました")
            for key, value in (("artist", ""), ("beats", None), ("first_beat", None), ("bar_scale", 1), ("chords", None),
                               ("lyrics", None), ("lyrics_progress", 0), ("tab", None), ("tab_progress", 0),
                               ("bass_tab", None), ("bass_tab_progress", 0)):
                song.setdefault(key, value)
            self.songs[song["id"]] = song
            # 小節機能の追加前に分割した曲や、解析が中断された曲
            if song["status"] == "done" and song["beats"] in (None, "queued"):
                song["beats"] = None
                self.analyze(song["id"])
            # コード機能の追加前に解析した曲や、解析が中断された曲
            elif song["beats"] == "done" and song["chords"] in (None, "queued"):
                song["chords"] = None
                self.analyze_chords(song["id"])
            # 書き起こしや採譜が中断された曲は、続けて行う
            if song["lyrics"] in ("queued", "processing"):
                song["lyrics"] = None
                self.transcribe(song["id"])
            for instrument, kind in TABS.items():
                if song[kind] in ("queued", "processing"):
                    song[kind] = None
                    self.transcribe_tab(song["id"], instrument)

    def _save(self, song):
        self._write(LIBRARY / song["id"] / "meta.json", song)

    def _write(self, path, data):
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def _chord_edits(self, song_id):
        """手で直したコード。{ 拍の番号: コード }"""
        path = LIBRARY / song_id / "chord_edits.json"
        return {int(i): chord for i, chord in json.loads(path.read_text(encoding="utf-8")).items()} if path.exists() else {}

    def _worker(self):
        while True:
            song_id, job = self.pending.get()
            with self.lock:
                song = self.songs.get(song_id)
                if not song:
                    continue
                self.running_id = song_id
                if job == "separate":
                    song["status"] = "processing"
            folder = LIBRARY / song_id
            if job == "beats":
                self._run_analysis(song, "beats", folder / "stems")
                self.analyze_chords(song_id)
                continue
            if job == "chords":
                self._run_analysis(song, "chords", folder / "stems", folder / "beats.json")
                continue
            if job == "lyrics":
                self._run_with_progress(song, "lyrics", folder / "stems" / "vocals.flac")
                continue
            if job in TABS.values():
                instrument = next(i for i, k in TABS.items() if k == job)
                self._run_with_progress(song, job, folder / "stems" / f"{instrument}.flac", "tab", instrument)
                continue
            error, stems = None, []
            try:
                stems = self._separate(song)
            except Exception as e:
                error = str(e)
            with self.lock:
                self.process = self.running_id = None
                if song_id not in self.songs:  # 処理中に削除された
                    continue
                if error:
                    song.update(status="error", error=error)
                else:
                    song.update(status="done", progress=100, stems=stems)
                self._save(song)
            if not error:
                self.analyze(song_id)

    def _run_analysis(self, song, kind, *inputs):
        """{kind}.py を別プロセスで実行し、結果を {kind}.json に書き出させる。"""
        output = LIBRARY / song["id"] / f"{kind}.json"
        ok = False
        try:
            with self.lock:
                if song["id"] in self.songs:
                    self.process = start(
                        [str(Path(__file__).with_name(f"{kind}.py")), *map(str, inputs), str(output)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if self.process:
                ok = self.process.wait() == 0 and output.exists()
        except OSError:
            pass
        with self.lock:
            self.process = self.running_id = None
            if song["id"] in self.songs:
                song[kind] = "done" if ok else "error"
                self._save(song)

    def _run_with_progress(self, song, kind, source, script=None, *options):
        """{script}.py（省略時は{kind}.py）を別プロセスで実行し、結果を {kind}.json に書き出させる。
        進捗を song[f"{kind}_progress"] に、失敗の理由を song[f"{kind}_error"] に残す。"""
        output = LIBRARY / song["id"] / f"{kind}.json"
        output.unlink(missing_ok=True)
        log, code = [], None
        try:
            with self.lock:
                if song["id"] in self.songs:
                    song[kind] = "processing"
                    self.process = start(
                        [str(Path(__file__).with_name(f"{script or kind}.py")), str(source), str(output), *options],
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
            if self.process:
                with self.process.stdout as lines:
                    for text in lines:
                        if match := PROGRESS.match(text.strip()):
                            song[f"{kind}_progress"] = int(match[1])
                        elif text.strip():
                            log = (log + [text.strip()])[-20:]
                code = self.process.wait()
        except OSError as e:
            log.append(str(e))
        with self.lock:
            self.process = self.running_id = None
            if song["id"] in self.songs:
                ok = code == 0 and output.exists()
                if ok:  # 書き起こし直したら、前の結果に対する手直しは捨てる
                    output.with_name(f"{kind}_edits.json").unlink(missing_ok=True)
                song.update({kind: "done" if ok else "error", f"{kind}_progress": 100 if ok else 0,
                             f"{kind}_error": None if ok else (log[-1] if log else f"終了コード {code}")})
                self._save(song)

    def _separate(self, song):
        folder = LIBRARY / song["id"]
        work = folder / "work"
        shutil.rmtree(work, ignore_errors=True)
        command = [
            "-m", "demucs", "-n", song["model"], "--flac",
            # 既定のrescaleはステムごとに音量を変え、元のバランスが崩れる
            "--clip-mode", "clamp",
            "--filename", "{stem}.{ext}", "-o", str(work),
            str(folder / song["source"]),
        ]
        # 指定しないとDemucsはCUDAがあれば使うので、CPUのときも明示する（STEM_PLAYER_CPU で確実にCPUにできるように）
        command[2:2] = ["-d", device() or "cpu"]
        with self.lock:
            if song["id"] not in self.songs:
                raise RuntimeError("削除されました")
            self.process = process = start(command, env={"PYTORCH_ENABLE_MPS_FALLBACK": "1"},
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        code, log = self._follow(process, song)
        if code != 0:
            shutil.rmtree(work, ignore_errors=True)
            lines = [l for l in log if l.strip() and "%|" not in l]
            if any("Could not load file" in l for l in lines):
                raise RuntimeError("音声として読み込めませんでした。対応形式のファイルか確認してください")
            raise RuntimeError("分割に失敗しました: " + (lines[-1].strip() if lines else f"終了コード {code}"))
        stems_dir = folder / "stems"
        shutil.rmtree(stems_dir, ignore_errors=True)
        (work / song["model"]).rename(stems_dir)
        shutil.rmtree(work, ignore_errors=True)
        found = {p.stem for p in stems_dir.glob("*.flac")}
        if not found:
            raise RuntimeError("音声を読み込めませんでした。対応形式のファイルか確認してください")
        return [s for s in STEM_ORDER if s in found]

    def _follow(self, process, song):
        """tqdmの出力（\\r区切り）から進捗を読み取る。"""
        log, line, separating, finished, last = [], b"", False, 0, 0
        while byte := process.stdout.read(1):
            if byte not in b"\r\n":
                line += byte
                continue
            text, line = line.decode(errors="replace"), b""
            if text.strip():
                log = (log + [text])[-40:]
            if text.startswith("Separating track"):
                separating = True
            match = PERCENT.search(text)
            # 分割開始前の%はモデルのダウンロードなので数えない
            if separating and match:
                percent = int(match[1])
                if percent < last:
                    finished += 1
                last = percent
                total = (finished * 100 + percent) / MODELS[song["model"]]
                song["progress"] = min(99, int(total))
        if line:
            log.append(line.decode(errors="replace"))
        return process.wait(), log
