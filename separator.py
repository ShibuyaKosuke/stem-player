"""楽曲ライブラリの管理と、Demucsによる分割・拍とコードの解析・歌詞の書き起こし・タブ譜の採譜ジョブの実行。"""
import copy
import hashlib
import json
import os
import platform
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

WINDOWS = sys.platform == "win32"
DEFAULT_LIBRARY = Path.home() / "Music" / "Stem Player"


# ---- このパソコンの設定（ライブラリの場所と、パソコンを見分けるID） ----
# ライブラリを同期フォルダに置くと他のパソコンと共有されるので、設定はライブラリの外（パソコンごと）に置く
def settings_path():
    if os.environ.get("STEM_PLAYER_SETTINGS"):
        return Path(os.environ["STEM_PLAYER_SETTINGS"])
    if WINDOWS:
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "Stem Player" / "settings.json"


def load_settings():
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


_settings_lock = threading.Lock()


def save_settings(**changes):
    with _settings_lock:  # 別々の設定を同時に保存しても、片方が消えないように
        data = {**load_settings(), **changes}
        path = settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)


def library_location():
    """ライブラリの場所。環境変数 STEM_PLAYER_LIBRARY、設定、既定（ミュージックの中）の順。"""
    if os.environ.get("STEM_PLAYER_LIBRARY"):
        return Path(os.environ["STEM_PLAYER_LIBRARY"])
    saved = load_settings().get("library")
    return Path(saved) if saved else DEFAULT_LIBRARY


def this_device():
    """このパソコンのID。同じライブラリを複数のパソコンで使うとき、どのパソコンが処理しているかを見分ける。"""
    settings = load_settings()
    if not settings.get("device"):
        settings["device"] = uuid.uuid4().hex[:12]
        try:
            save_settings(device=settings["device"])
        except OSError:
            pass  # 保存できなくても、起動している間は同じIDを使う
    return settings["device"]


def cloud_folders():
    """このパソコンにある同期フォルダ（iCloud Drive・Dropbox・OneDrive・Google Drive）。[{ name, path }]"""
    home, found = Path.home(), []

    def add(name, folder):
        folder = Path(folder)
        if folder.is_dir() and all(Path(f["root"]) != folder for f in found):
            found.append({"name": name, "root": str(folder), "path": str(folder / "Stem Player")})

    def drive_root(folder):  # Google Drive は「マイドライブ」の中に置く
        return next((folder / n for n in ("My Drive", "マイドライブ") if (folder / n).is_dir()), folder)

    if sys.platform == "darwin":
        add("iCloud Drive", home / "Library" / "Mobile Documents" / "com~apple~CloudDocs")
        storage = home / "Library" / "CloudStorage"
        for folder in sorted(storage.glob("*")) if storage.is_dir() else []:
            for prefix, name in (("Dropbox", "Dropbox"), ("OneDrive", "OneDrive"), ("GoogleDrive", "Google Drive")):
                if folder.name.startswith(prefix):
                    add(name, drive_root(folder) if prefix == "GoogleDrive" else folder)
    if WINDOWS:
        add("iCloud Drive", home / "iCloudDrive")
        for key in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
            if os.environ.get(key):
                add("OneDrive", os.environ[key])
        for letter in "DEFGHIJKLMNOPQRSTUVWXYZ":
            for name in ("My Drive", "マイドライブ"):
                add("Google Drive", f"{letter}:\\{name}")
    add("Dropbox", home / "Dropbox")
    add("OneDrive", home / "OneDrive")
    return [{"name": f["name"], "path": f["path"]} for f in found]


LIBRARY = library_location()
DEVICE = this_device()
DEVICE_NAME = platform.node() or "このパソコン"

# 値は順番に実行されるモデル数（進捗率の計算に使う）
MODELS = {"htdemucs": 1, "htdemucs_ft": 4, "htdemucs_6s": 1}
# 4パートの「最高音質」。Demucs ではなく Stem Fission で分ける（fission.py）
BEST = "stem_fission_small"
BEST_MEMORY = 16 * 2**30  # 約11GB使うので、これより少ない Mac では選べないようにする
# GPU に確保してよいメモリの上限（Metal が勧める最大に対する割合）。PyTorch の既定（1.7 と 1.4）では、実際のメモリより多く確保できてしまう
BEST_ENV = {"PYTORCH_MPS_HIGH_WATERMARK_RATIO": "0.8", "PYTORCH_MPS_LOW_WATERMARK_RATIO": "0.5"}
STEM_ORDER = ["vocals", "drums", "bass", "guitar", "piano", "other"]
PERCENT = re.compile(r"(\d+)%\|")
PROGRESS = re.compile(r"^progress (\d+)$")
DOWNLOAD = re.compile(r"^download (\d+)$")
RESCAN_SECONDS = 3  # 他のパソコンでの変更を読み直す間隔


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
    """著作権保護（DRM）付きの音声か。拡張子と、音声の形式（PyAV で読む）で見分ける。
    ffprobe があれば、保護付きの WMA の警告も見る。"""
    path = Path(path)
    if path.suffix.lower() in DRM_SUFFIXES:
        return True
    try:
        import av
        with av.open(str(path)) as container:
            tags = {str(s.codec_context.codec_tag).lower() for s in container.streams.audio}
        if tags & DRM_TAGS:
            return True
    except Exception:
        pass  # 開けないものは、ffprobe か、分割のときのエラーに任せる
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


# 書き出しの形式: (拡張子, コーデック, コンテナ, ビットレート)。WAVとMIDIは画面で作ったものをそのまま
EXPORT_FORMATS = {"wav": ("wav", None, None, None), "mp3": ("mp3", "libmp3lame", "mp3", 320000),
                  "m4a": ("m4a", "aac", "ipod", 256000), "mid": ("mid", None, None, None)}


def encode(wav, target, fmt, title=None):
    """画面で作った WAV（44.1kHz・ステレオ）を、指定の形式にして target に書く。PyAV（FFmpeg）を使う。
    変換の要らない形式（WAV と MIDI）は、そのまま写す。"""
    _, codec, container, bit_rate = EXPORT_FORMATS[fmt]
    if codec is None:
        shutil.copyfile(wav, target)
        return
    import av
    with av.open(str(wav)) as source, av.open(str(target), "w", format=container) as out:
        if title:
            out.metadata["title"] = title
        stream = out.add_stream(codec, rate=44100, layout="stereo")
        stream.bit_rate = bit_rate
        resampler = av.AudioResampler(format=stream.codec_context.format, layout="stereo", rate=44100)

        def put(frames):
            for frame in frames:
                for packet in stream.encode(frame):
                    out.mux(packet)
        for frame in source.decode(audio=0):
            put(resampler.resample(frame))
        put(resampler.resample(None))
        for packet in stream.encode(None):
            out.mux(packet)


def decode(source, wav):
    """曲を、分割に使う 44.1kHz ステレオの WAV にする。PyAV（FFmpeg を同梱）で読むので、ffmpeg を別に入れなくてよい。"""
    import av
    import soundfile
    try:
        with av.open(str(source)) as container, soundfile.SoundFile(
                str(wav), "w", samplerate=44100, channels=2, subtype="FLOAT") as out:
            if not container.streams.audio:
                raise ValueError("音声がありません")
            resampler = av.AudioResampler(format="fltp", layout="stereo", rate=44100)
            for frame in container.decode(audio=0):
                for converted in resampler.resample(frame):
                    out.write(converted.to_ndarray().T)
            for converted in resampler.resample(None):
                out.write(converted.to_ndarray().T)
            if out.frames == 0:
                raise ValueError("音声がありません")
    except Exception as e:
        raise RuntimeError("音声として読み込めませんでした。対応形式のファイルか確認してください") from e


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


def best_unavailable():
    """このパソコンで「最高音質」（BEST）を使えない理由。使えるなら None。"""
    if (sys.platform != "darwin" or platform.machine() != "arm64" or os.environ.get("STEM_PLAYER_CPU")
            or os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") < BEST_MEMORY):
        return "「最高音質」で分けられるのは、メモリが16GB以上の Apple シリコンの Mac だけです。このパソコンでは、ほかの分け方で追加してください"
    return None


def usable_models():
    """このパソコンで選べる分け方。"""
    return [*MODELS, *([] if best_unavailable() else [BEST])]


# 楽器ごとのタブ譜の項目名（曲の情報のキーと、結果のファイル名）。ギターは以前の版との互換のため "tab"
TABS = {"guitar": "tab", "bass": "bass_tab"}
MAX_SECTIONS = 100
MAX_KEY = 6  # app.js の MAX_KEY と同じ
TAB_FRETS = {"guitar": 22, "bass": 20}  # tab.py の INSTRUMENTS と同じ
MAX_TAB_NOTES = 20000
CHORD_SUFFIX = re.compile(r"(?:maj|min|dim|aug|sus|add|omit|alt|m|[0-9♭♯+\-ø°△(),])*")


class ChangedElsewhere(ValueError):
    """画面で開いたあとに、ほかのパソコンで変わっていた。revision は今の内容を表す値。"""
    def __init__(self, revision):
        super().__init__("ほかのパソコンで変更されています")
        self.revision = revision


def read_json(path, label, kind):
    """曲のフォルダのファイルを読む。なければ None。同期の途中などで読めなければ ValueError
    （「ない」とみなすと、次の保存で前の内容を消してしまう）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, kind):
            return data
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        pass
    raise ValueError(f"{label}のファイル（{path.name}）を読めません。同期の途中なら、終わってからもう一度試してください")


def is_key(key):
    """曲のキー（{ root, minor }）として正しい値か。"""
    root = key.get("root")
    return isinstance(root, int) and not isinstance(root, bool) and 0 <= root < 12 and isinstance(key.get("minor"), bool)


def clean_mixer(data):
    """ミキサーの値を確かめる。{ rate, key, tracks: { パート: { volume, pan, mute } } }"""
    try:
        rate, key = float(data["rate"]), data["key"]
        tracks = {stem: {"volume": float(t["volume"]), "pan": float(t["pan"]), "mute": t["mute"]}
                  for stem, t in data["tracks"].items()}
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ValueError("ミキサーの値が正しくありません")
    if (not 0.5 <= rate <= 1.5 or type(key) is not int or not -MAX_KEY <= key <= MAX_KEY or not set(tracks) <= set(STEM_ORDER)
            or not all(0 <= t["volume"] <= 1 and -1 <= t["pan"] <= 1 and type(t["mute"]) is bool for t in tracks.values())):
        raise ValueError("ミキサーの値が正しくありません")
    return {"rate": rate, "key": key, "tracks": tracks}


def merge_mixer(current, base, new):
    """new のうち、画面で開いたとき（base）から変えた値だけを、保存されている current に入れる。"""
    pick = lambda now, was, value: {k: v if v != was[k] else now[k] for k, v in value.items()}
    tracks = {stem: pick(current["tracks"][stem], base["tracks"][stem], t) if stem in current["tracks"] and stem in base["tracks"] else t
              for stem, t in new["tracks"].items()}
    top = ("rate", "key")
    return {**pick(current, base, {k: new[k] for k in top}), "tracks": {**current["tracks"], **tracks}}


def move_folder(source, target):
    """曲のフォルダを移す。別のディスクへは、一時的な名前でコピーし、そろってから名前を変える
    （失敗したときに、途中までのコピーを「移動済みの曲」と間違えないように）。"""
    try:
        os.rename(source, target)
        return
    except OSError:
        pass  # 別のディスクなので、コピーして移す
    partial = target.with_name(f".moving-{target.name}")
    shutil.rmtree(partial, ignore_errors=True)
    try:
        shutil.copytree(source, partial)
        if target.is_dir():  # 戻すとき、消しきれなかった元のフォルダが残っていることがある
            shutil.rmtree(target)
        partial.replace(target)
    except OSError:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    shutil.rmtree(source, ignore_errors=True)


CANCELLABLE = ("separate", "lyrics", "drums", *TABS.values())  # 中止できる処理。拍とコードの解析は短く、ほかの機能の前提になるので止めない
# 中止した分割。以前の版でも「失敗」として扱えて、やり直せるようにする
CANCELLED = {"status": "error", "error": "分割を中止しました。", "progress": 0, "cancelled": True}


class Library:
    def __init__(self):
        self.lock = threading.RLock()
        self.unavailable = None  # ライブラリの場所を使えないとき（外付けディスクを外したなど）の説明
        self._reset()
        self.pending = queue.Queue()
        self.queued = set()     # 順番待ちの曲（このパソコンの処理）
        self.scanned = 0
        self.process = None
        self.running_id = self.running_job = None
        self.stopping = False   # 実行中の処理の中止を頼まれたか
        if self._open():
            self._load()
        threading.Thread(target=self._worker, daemon=True).start()

    def _reset(self):
        self.songs = {}
        self.setlists = []  # [{ id, name, songs: [曲のid（並び順）] }]。まだ同期されていない曲のidも入っている
        self.setlists_unreadable = False  # setlists.json はあるが読めない（同期の途中など）
        self.mtimes = {}        # meta.json の更新時刻。他のパソコンでの変更を見つけるのに使う
        self.stored = {}        # 最後に読んだか書いた meta.json の内容。このパソコンで変えたところを見分けるのに使う
        self.unsaved = set()    # meta.json を読めず、変更をまだ保存していない曲
        self.setlists_raw = None  # 前回読んだ setlists.json の中身。変わったかを見分けるのに使う
        self.syncing = set()    # ステムがまだ同期されていない曲

    def _open(self):
        """ライブラリの場所を使えるか確かめる。使えなければ、説明を unavailable に入れて False を返す。"""
        try:
            # 設定で選んだ場所は、上のフォルダがなければ作らない（外したディスクや、起動前の同期フォルダの場所に別のものを作らない）
            chosen = load_settings().get("library") == str(LIBRARY)
            LIBRARY.mkdir(parents=not chosen, exist_ok=True)
            self.unavailable = None
        except OSError:
            self.unavailable = (f"ライブラリの場所（{LIBRARY}）を使えません。外付けディスクや同期フォルダなら、"
                                "つながっているか確かめてください。つながると、自動で読み込みます。")
        return self.unavailable is None

    def _check_available(self):
        if not LIBRARY.is_dir() and not self._open():
            raise ValueError(self.unavailable)

    # ---- 参照 ----
    def list(self):
        self.rescan()
        with self.lock:
            return sorted(({**s, "syncing": s["id"] in self.syncing,
                            "elsewhere": s.get("worker") not in (None, DEVICE)} for s in self.songs.values()),
                          key=lambda s: s["created"], reverse=True)

    def settings(self):
        """設定画面に出す内容。"""
        return {"library": str(LIBRARY), "default": str(DEFAULT_LIBRARY), "clouds": cloud_folders(),
                "unavailable": self.unavailable, "device": DEVICE, "device_name": DEVICE_NAME, "songs": len(self.songs),
                "fixed": bool(os.environ.get("STEM_PLAYER_LIBRARY"))}

    def list_setlists(self):
        with self.lock:
            self._refresh_setlists()
            # 手元にない曲（同期の途中など）は、保存した内容には残したまま、画面には出さない
            return [dict(s, songs=[i for i in s["songs"] if i in self.songs]) for s in self.setlists]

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
            data = read_json(path, "歌詞", dict)
            edits = self._read_edits(song_id, "lyrics")
            if edits is not None:
                data["lines"] = edits
            data["edited"] = edits is not None
            return data

    def drums(self, song_id):
        """ドラムの採譜の結果（{ notes: [{ start, pitch, velocity }] }）。"""
        with self.lock:
            song = self.songs.get(song_id)
            if not song or song["drums"] != "done":
                return None
            return read_json(LIBRARY / song_id / "drums.json", "ドラムの採譜の結果", dict)

    def _read_edits(self, song_id, kind):
        """手直し（{kind}_edits.json）。直していなければ None、読めなければ ValueError。"""
        return read_json(LIBRARY / song_id / f"{kind}_edits.json", "手直し", list)

    def revision(self, song_id, kind):
        """歌詞・タブ譜（kind は lyrics・tab・bass_tab）の、今の結果と手直しの内容を表す値。
        画面で開いたあとに、ほかのパソコンで変わったかを見分けるのに使う。"""
        digest = hashlib.sha256()
        for name in (f"{kind}.json", f"{kind}_edits.json"):
            try:
                raw = (LIBRARY / song_id / name).read_bytes()
            except OSError:
                raw = None
            digest.update(repr(raw).encode())
        return digest.hexdigest()[:16]

    def _check_edits(self, song_id, kind, revision):
        """手直しを上書きしてよいか確かめる。今のファイルを読めないときと、revision（画面で開いたときの値）から
        変わっているときは断る。revision が None なら、変わったかは見ない。"""
        self._read_edits(song_id, kind)
        now = self.revision(song_id, kind)
        if revision is not None and revision != now:
            raise ChangedElsewhere(now)

    def check_discard(self, song_id, kind, revision):
        """手直しを捨てる操作（書き起こし直し・採譜し直し・チューニングの変更など）の前に、画面に出ていない手直しが
        届いていないか確かめる。revision は画面に出ている内容の値で、今と違えば ChangedElsewhere。"""
        if song_id in self.songs and self._edits_mark(song_id, kind) is not None:
            now = self.revision(song_id, kind)
            if revision != now:
                raise ChangedElsewhere(now)

    def _edits_mark(self, song_id, kind):
        """手直しのファイルの中身を表す値。なければ None。捨てる手直しが、確かめたときのままかを見分ける。"""
        try:
            return hashlib.sha256((LIBRARY / song_id / f"{kind}_edits.json").read_bytes()).hexdigest()[:16]
        except FileNotFoundError:
            return None
        except OSError:
            return "unreadable"

    def edit_lyrics(self, song_id, lines, revision=None):
        """手で直した歌詞の全体を保存する。各行は { start, end, text }（秒）。revision は _check_edits を参照。"""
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
            self._check_edits(song_id, "lyrics", revision)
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

    def sections(self, song_id):
        """名前を付けて保存した区間（ブックマーク）。[{ name, start, end }]（秒、始まりの順）。
        曲がなければNone。ファイルがあるのに読めなければ ValueError。"""
        with self.lock:
            if song_id not in self.songs:
                return None
            return self._read_sections(song_id)

    def _read_sections(self, song_id):
        return read_json(LIBRARY / song_id / "sections.json", "保存した区間", list) or []

    def save_sections(self, song_id, sections):
        """区間の一覧の全体を保存する。"""
        if not isinstance(sections, list) or len(sections) > MAX_SECTIONS:
            raise ValueError("区間の値が正しくありません")
        clean = []
        for section in sections:
            try:
                name, start, end = str(section["name"]).strip(), float(section["start"]), float(section["end"])
            except (KeyError, TypeError, ValueError):
                raise ValueError("区間の値が正しくありません")
            if not name or len(name) > 40 or not (0 <= start < end < 1e6):
                raise ValueError("区間の名前は1〜40文字で、終わりは始まりより後にしてください")
            clean.append({"name": name, "start": round(start, 3), "end": round(end, 3)})
        clean.sort(key=lambda s: (s["start"], s["end"]))
        with self.lock:
            if song_id not in self.songs:
                return False
            self._read_sections(song_id)  # 今のファイルを読めないときは、上書きして消さないよう断る
            self._write(LIBRARY / song_id / "sections.json", clean)
        return True

    def mixer(self, song_id):
        """曲ごとに保存した速度・キーと、パートの音量・パン・ミュート。保存していないか、読めなければNone（初期値で開く）。"""
        path = self.folder(song_id)
        try:
            return clean_mixer(json.loads((path / "mixer.json").read_text(encoding="utf-8"))) if path else None
        except (OSError, ValueError):
            return None

    def _read_mixer(self, song_id):
        return read_json(LIBRARY / song_id / "mixer.json", "音量や速度の設定", dict)

    def mixer_error(self, song_id):
        """mixer.json があるのに読めないときの説明。読めるか、なければ None。"""
        try:
            self._read_mixer(song_id)
        except ValueError as e:
            return str(e)

    def save_mixer(self, song_id, data):
        """ミキサーの値を保存する。data に base（画面で最後に読み込んだか保存した値）があれば、そこから変えたところだけを、
        保存されている内容に入れる（開いたあとに、ほかのパソコンの設定が届いていても消さない）。"""
        new = clean_mixer(data)
        base = clean_mixer(data["base"]) if "base" in data else None
        with self.lock:
            if song_id not in self.songs:
                return False
            current = self._read_mixer(song_id)
            if current is not None and base:
                try:
                    new = merge_mixer(clean_mixer(current), base, new)
                except ValueError:
                    pass  # 読めても値が使えない。今の画面の値で保存し直す
            self._write(LIBRARY / song_id / "mixer.json", new)
        return True

    def tab_path(self, song_id, instrument="guitar"):
        kind = TABS[instrument]
        with self.lock:
            song = self.songs.get(song_id)
            return LIBRARY / song_id / f"{kind}.json" if song and song[kind] == "done" else None

    def tab(self, song_id, instrument="guitar"):
        """タブ譜。手で直していれば直した音符を返す（editedがTrue）。
        直した音符のうち、採譜の結果にないもの（変えた・足したもの）には edited: True を付ける。"""
        with self.lock:
            path = self.tab_path(song_id, instrument)
            if not path or not path.exists():
                return None
            data = read_json(path, "タブ譜", dict)
            notes = self._read_edits(song_id, TABS[instrument])
        data.pop("detected", None)  # 割り当て直し用。画面には要らない
        data.setdefault("tuning_name", "standard")  # 以前の版の結果はレギュラー・カポなし
        data.setdefault("capo", 0)
        data["edited"] = notes is not None
        if notes is not None:
            key = lambda n: (n["start"], n["end"], n["string"], n["fret"])
            original = {key(n) for n in data["notes"]}
            data["notes"] = [{**n, "edited": True} if key(n) not in original else n for n in notes]
        return data

    def edit_tab(self, song_id, instrument, notes, revision=None):
        """手で直したタブ譜の音符の全体を保存する。各音符は { start, end, string, fret }（秒、1弦が1）。
        音の高さ（pitch）は、弦とフレットからこちらで計算する。revision は _check_edits を参照。"""
        if instrument not in TABS or not isinstance(notes, list) or len(notes) > MAX_TAB_NOTES:
            raise ValueError("タブ譜の値が正しくありません")
        with self.lock:
            path = self.tab_path(song_id, instrument)
            if not path or not path.exists():
                return False
            data = read_json(path, "タブ譜", dict)
            tuning, capo = data["tuning"], data.get("capo", 0)
            clean = []
            for note in notes:
                try:
                    start, end = float(note["start"]), float(note["end"])
                    string, fret = note["string"], note["fret"]
                    amplitude = float(note.get("amplitude", 0.5))
                except (KeyError, TypeError, ValueError, AttributeError):
                    raise ValueError("タブ譜の値が正しくありません")
                if (not (0 <= start < end < 1e6) or type(string) is not int or type(fret) is not int
                        or not 1 <= string <= len(tuning) or not 0 <= fret <= TAB_FRETS[instrument] - capo
                        or not 0 <= amplitude <= 1):
                    raise ValueError("タブ譜の値が正しくありません")
                clean.append({"start": round(start, 3), "end": round(end, 3),
                              "pitch": tuning[len(tuning) - string] + capo + fret, "amplitude": round(amplitude, 3),
                              "string": string, "fret": fret})
            clean.sort(key=lambda n: (n["start"], n["string"]))
            self._check_edits(song_id, TABS[instrument], revision)
            self._write(path.with_name(f"{TABS[instrument]}_edits.json"), clean)
        return True

    def retune_tab(self, song_id, instrument, tuning_name, capo):
        """チューニングとカポを変え、聞き取った音を弦とフレットに割り当て直す（採譜し直さない）。
        手で直したタブ譜は捨てる。"""
        import tab  # numpy を使うので、必要になってから読み込む
        if instrument not in TABS:
            raise ValueError("不明な楽器です")
        tab.tuned(instrument, tuning_name, capo)  # 値を確かめる（正しくなければ ValueError）
        with self.lock:
            path = self.tab_path(song_id, instrument)
            if not path or not path.exists():
                return False
            data = json.loads(path.read_text(encoding="utf-8"))
            mark = self._edits_mark(song_id, TABS[instrument])
        # 以前の版の結果には聞き取った音の一覧がないので、タブ譜の音を使う
        detected = data.get("detected") or [{"start": n["start"], "end": n["end"], "pitch": n["pitch"],
                                             "amplitude": n.get("amplitude", 0.5)} for n in data["notes"]]
        notes = tab.arrange(detected, instrument, tuning_name, capo)
        with self.lock:
            if self.tab_path(song_id, instrument) != path:  # 割り当て中に採譜し直しが始まった
                return False
            if self._edits_mark(song_id, TABS[instrument]) != mark:  # 割り当て中に、ほかのパソコンの手直しが届いた
                raise ChangedElsewhere(self.revision(song_id, TABS[instrument]))
            self._write(path, {**data, "tuning": tab.TUNINGS[instrument][tuning_name][1], "tuning_name": tuning_name,
                               "capo": capo, "detected": detected, "notes": notes})
            path.with_name(f"{TABS[instrument]}_edits.json").unlink(missing_ok=True)
        return True

    def tab_setting(self, song_id, instrument):
        """今のタブ譜のチューニングとカポ。採譜し直すときに引き継ぐ。"""
        path = LIBRARY / song_id / f"{TABS[instrument]}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data.get("tuning_name", "standard"), int(data.get("capo", 0))
        except (OSError, ValueError, TypeError):
            return "standard", 0

    def reset_tab(self, song_id, instrument="guitar"):
        """手で直したタブ譜を捨て、採譜した結果に戻す。"""
        with self.lock:
            path = self.tab_path(song_id, instrument)
            if not path:
                return False
            path.with_name(f"{TABS[instrument]}_edits.json").unlink(missing_ok=True)
        return True

    def chords(self, song_id):
        """拍ごとのコード。手で直した拍は、検出結果と置き換えて返す。"""
        with self.lock:
            song = self.songs.get(song_id)
            if not song or song["chords"] != "done":
                return None
            data = json.loads((LIBRARY / song_id / "chords.json").read_text(encoding="utf-8"))
            edits = self._chord_edits(song_id)
            key = self._key_edit(song_id)
        for i, chord in edits.items():
            if i < len(data["chords"]):
                data["chords"][i] = chord
        data["edited"] = sorted(i for i in edits if i < len(data["chords"]))
        data["key_edited"] = key is not None
        if key:
            data["key"] = key
        return data

    # ---- 操作 ----
    def create(self, filename, model, stream, length):
        if model == BEST and (reason := best_unavailable()):
            raise ValueError(reason)
        if model not in MODELS and model != BEST:
            raise ValueError("不明なモデルです")
        name = Path(filename).name
        if Path(name).suffix.lower() in DRM_SUFFIXES:  # 受け取る前に断る
            raise ValueError(DRM_MESSAGE)
        self._check_available()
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
                "bass_tab": None, "bass_tab_progress": 0, "drums": None, "drums_progress": 0}
        with self.lock:
            self.songs[song_id] = song
            self._save(song)
        self._enqueue(song_id, "separate")
        return dict(song)

    def retry(self, song_id):
        with self.lock:
            song = self.songs.get(song_id)
            if not song or song["status"] != "error":
                return False
            song.update(status="queued", progress=0, error=None, cancelled=False)
            song.pop("download_progress", None)  # ダウンロードの途中でアプリを終了したときの残り
            self._save(song)
        self._enqueue(song_id, "separate")
        return True

    def analyze(self, song_id):
        """拍の解析を予約する。"""
        with self.lock:
            song = self.songs.get(song_id)
            if not song or song["status"] != "done" or song["beats"] == "queued":
                return False
            song["beats"] = "queued"
            self._save(song)
        self._enqueue(song_id, "beats")
        return True

    def analyze_chords(self, song_id):
        """コードの解析を予約する。拍ごとに求めるので、拍の解析が済んでいる必要がある。"""
        with self.lock:
            song = self.songs.get(song_id)
            if not song or song["beats"] != "done" or song["chords"] == "queued":
                return False
            song["chords"] = "queued"
            self._save(song)
        self._enqueue(song_id, "chords")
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

    def edit_key(self, song_id, key=None):
        """曲のキー（{ root, minor }）を手で直す。Noneなら推定したキーに戻す。"""
        if key is not None and not is_key(key):
            raise ValueError("キーの値が正しくありません")
        with self.lock:
            if self.chords(song_id) is None:
                return False
            path = LIBRARY / song_id / "key_edit.json"
            if key is None:
                path.unlink(missing_ok=True)
            else:
                self._write(path, key)
        return True

    def transcribe(self, song_id, resume=False):
        """ボーカルのステムから歌詞を書き起こす予約をする。"""
        return self._reserve(song_id, "lyrics", "vocals", resume)

    def transcribe_tab(self, song_id, instrument="guitar", resume=False):
        """ギターかベースのステムからタブ譜を採譜する予約をする。"""
        return self._reserve(song_id, TABS[instrument], instrument, resume)

    def transcribe_drums(self, song_id, resume=False):
        """ドラムのステムから、打った音を聞き取る予約をする（MIDI の書き出しに使う）。"""
        return self._reserve(song_id, "drums", "drums", resume)

    def _reserve(self, song_id, kind, stem, resume):
        """終わったら捨てる手直し（今あるもの）を song[f"{kind}_discards"] に覚える。途中で届いた手直しは残す。
        resume は、前回の終了で中断されたものの続き（覚えたものを変えない）。"""
        with self.lock:
            song = self.songs.get(song_id)
            if (not song or song["status"] != "done" or stem not in song["stems"]
                    or song[kind] in ("queued", "processing")):
                return False
            song.update({kind: "queued", f"{kind}_progress": 0, f"{kind}_error": None})
            if not resume:
                song[f"{kind}_discards"] = self._edits_mark(song_id, kind)
            self._save(song)
        self._enqueue(song_id, kind)
        return True

    def cancel(self, song_id, job):
        """このパソコンで順番待ちか実行中の、分割（separate）・書き起こし（lyrics）・採譜（tab / bass_tab / drums）を中止する。"""
        with self.lock:
            song = self.songs.get(song_id)
            if not song or job not in CANCELLABLE or song.get("worker") not in (None, DEVICE):
                return False
            if (self.running_id, self.running_job) == (song_id, job):
                self.stopping = True  # 状態は、止まったのを確かめてからワーカーが直す
                if self.process:
                    self.process.terminate()
                return True
            if song["status" if job == "separate" else job] != "queued":
                return False
            with self.pending.mutex:  # ワーカーがちょうど取り出していれば、ここにはない（_run_job が状態を見て飛ばす）
                if (song_id, job) in self.pending.queue:
                    self.pending.queue.remove((song_id, job))
                waiting = any(i == song_id for i, _ in self.pending.queue)
            if not waiting:
                self.queued.discard(song_id)
            if job == "separate":
                song.update(CANCELLED)
            else:
                self._keep_previous(song, job)
            self._save(song)
        return True

    def _keep_previous(self, song, kind, error=None):
        """書き起こし・採譜を終えられなかったとき、前の結果があればそれに戻す。なければ、error があれば失敗、なければ未実行にする。"""
        previous = (LIBRARY / song["id"] / f"{kind}.json").exists()
        song.update({kind: "done" if previous else "error" if error else None,
                     f"{kind}_progress": 100 if previous else 0, f"{kind}_error": error})

    def adjust(self, song_id, first_beat, bar_scale):
        """小節の数え方の手動補正を保存する。first_beatは1小節目の頭の秒数。"""
        if bar_scale not in (0.5, 1, 2) or not (first_beat is None or 0 <= first_beat < 1e6):
            raise ValueError("補正の値が正しくありません")
        with self.lock:
            song = self.songs.get(song_id)
            if not song:
                return False
            self._check_meta(song_id)
            song.update(first_beat=first_beat, bar_scale=bar_scale)
            self._save(song)
        return True

    def order_stems(self, song_id, order):
        """画面に並べるパートの順を、曲ごとに保存する。stems（分割の結果の順）は変えない。"""
        with self.lock:
            song = self.songs.get(song_id)
            if not song:
                return False
            if not isinstance(order, list) or not all(isinstance(s, str) for s in order) or sorted(order) != sorted(song["stems"]):
                raise ValueError("パートの並びが正しくありません")
            self._check_meta(song_id)
            song["stem_order"] = order
            self._save(song)
        return True

    def rename(self, song_id, title, artist="", base=None):
        """曲名とアーティスト名を変える。base は、名前を入れ始めたときの { title, artist }。あれば、そこから変えた欄だけを変える
        （入れている間に届いた、ほかのパソコンでの変更を消さない）。"""
        title, artist = str(title).strip(), str(artist or "").strip()
        if not title or len(title) > 200 or len(artist) > 200:
            raise ValueError("曲名は1〜200文字、アーティスト名は200文字までにしてください")
        with self.lock:
            song = self.songs.get(song_id)
            if not song:
                return False
            self._check_meta(song_id)
            base = base or {}
            song.update({k: v for k, v in (("title", title), ("artist", artist)) if v != base.get(k)})
            self._save(song)
        return True

    # ---- セットリスト ----
    def create_setlist(self, name):
        with self.lock:
            self._check_setlists()
            setlist = {"id": uuid.uuid4().hex[:12], "name": self._setlist_name(name), "songs": []}
            self.setlists.append(setlist)
            self._save_setlists()
            return dict(setlist, songs=[])

    def update_setlist(self, setlist_id, name=None, songs=None):
        """名前か、入っている曲（並び順のとおり）を変える。"""
        with self.lock:
            self._check_setlists()
            setlist = next((s for s in self.setlists if s["id"] == setlist_id), None)
            if not setlist:
                return False
            # 両方を確かめてから変える（片方だけ変わったまま残らないように）
            if name is not None:
                name = self._setlist_name(name)
            if songs is not None and (not isinstance(songs, list) or len(set(songs)) != len(songs)
                                      or any(i not in self.songs and i not in setlist["songs"] for i in songs)):
                raise ValueError("曲の指定が正しくありません")
            if name is not None:
                setlist["name"] = name
            if songs is not None:
                setlist["songs"] = self._keep_hidden(setlist["songs"], songs)
            self._save_setlists()
        return True

    def delete_setlist(self, setlist_id):
        """セットリストを消す。中の曲は消さない。"""
        with self.lock:
            self._check_setlists()
            kept = [s for s in self.setlists if s["id"] != setlist_id]
            if len(kept) == len(self.setlists):
                return False
            self.setlists = kept
            self._save_setlists()
        return True

    def _keep_hidden(self, old, new):
        """画面から届いた並び new に、画面に出していない曲（まだ同期されていない曲）を、元の並び old の位置のまま残す。"""
        merged = list(new)
        for k, song_id in enumerate(old):
            if song_id in self.songs or song_id in merged:
                continue
            before = next((i for i in reversed(old[:k]) if i in merged), None)
            merged.insert(merged.index(before) + 1 if before else 0, song_id)
        return merged

    def _check_setlists(self):
        """変える前に、最新の内容を読み直す。読めないときは、上書きして消さないよう断る。"""
        self._check_available()
        self._refresh_setlists()
        if self.setlists_unreadable:
            raise ValueError("セットリストのファイル（setlists.json）を読めないため、変更できません。"
                             "同期の途中なら、終わってからもう一度試してください")

    def _setlist_name(self, name):
        name = str(name or "").strip()
        if not name or len(name) > 100:
            raise ValueError("セットリストの名前は1〜100文字にしてください")
        return name

    def _save_setlists(self):
        self.setlists_raw = None  # 保存に失敗しても、直後にほかのパソコンの変更が届いても、次に必ず読み直す
        self._write(LIBRARY / "setlists.json", self.setlists)

    def delete(self, song_id):
        with self.lock:
            if not self.songs.pop(song_id, None):
                return False
            self._refresh_setlists()
            listed = [s for s in self.setlists if song_id in s["songs"]]  # セットリストからも外す
            for setlist in listed:
                setlist["songs"].remove(song_id)
            if listed and not self.setlists_unreadable:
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
        for meta in LIBRARY.glob("*/meta.json"):
            if song := self._read_meta(meta):
                self._keep(song)
                self._resume(song)
        self._refresh_setlists()
        self._check_synced()
        self.scanned = time.monotonic()

    def _refresh_setlists(self):
        """setlists.json を読み、前に読んだときから変わっていれば取り込む。
        更新時刻や大きさでは、続けて変わったときや並べ替えただけのときに見落とすので、中身で比べる（小さなファイルなので負担は少ない）。"""
        try:
            raw = (LIBRARY / "setlists.json").read_bytes()
            if raw == self.setlists_raw:
                return
            self.setlists = [{"id": str(s["id"]), "name": str(s["name"]), "songs": list(s["songs"])}
                             for s in json.loads(raw.decode("utf-8"))]
            self.setlists_raw, self.setlists_unreadable = raw, False
        except FileNotFoundError:
            self.setlists, self.setlists_raw, self.setlists_unreadable = [], None, False
        except (OSError, ValueError, KeyError, TypeError):
            # 同期の途中などで読めない。「0件」とはみなさず、前の内容を保って、次の機会に読み直す
            self.setlists_raw, self.setlists_unreadable = None, True

    def _read_meta(self, meta):
        try:
            mtime = meta.stat().st_mtime
            song = json.loads(meta.read_text(encoding="utf-8"))
            if song["id"] != meta.parent.name:
                return None
        except (OSError, ValueError, KeyError, TypeError):
            return None
        for key, value in (("artist", ""), ("beats", None), ("first_beat", None), ("bar_scale", 1), ("chords", None),
                           ("lyrics", None), ("lyrics_progress", 0), ("tab", None), ("tab_progress", 0),
                           ("bass_tab", None), ("bass_tab_progress", 0), ("drums", None), ("drums_progress", 0)):
            song.setdefault(key, value)
        self.mtimes[song["id"]] = mtime
        return song

    def _keep(self, song):
        """読んだ曲の情報を使う。"""
        self.songs[song["id"]] = song
        self.stored[song["id"]] = copy.deepcopy(song)

    def _check_meta(self, song_id):
        """曲の情報を変える前に、今のファイルを読めるか確かめる。読めなければ、画面の内容も変えずに断る。"""
        read_json(LIBRARY / song_id / "meta.json", "曲の情報", dict)

    def _resume(self, song):
        """中断された処理を片付ける。ほかのパソコンが処理している曲には触らない（そのパソコンが続ける）。"""
        if song.get("worker") not in (None, DEVICE):
            return
        if song["status"] in ("queued", "processing"):
            song.update(status="error", error="前回の終了時に分割が中断されました")
            self._save(song)
            return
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
            self.transcribe(song["id"], resume=True)
        if song["drums"] in ("queued", "processing"):
            song["drums"] = None
            self.transcribe_drums(song["id"], resume=True)
        for instrument, kind in TABS.items():
            if song[kind] in ("queued", "processing"):
                song[kind] = None
                self.transcribe_tab(song["id"], instrument, resume=True)

    def rescan(self, force=False):
        """ほかのパソコンで追加・変更・削除された曲とセットリストを取り込む（同期フォルダで共有するとき）。"""
        if not force and time.monotonic() - self.scanned < RESCAN_SECONDS:
            return
        with self.lock:
            self.scanned = time.monotonic()
            if not LIBRARY.is_dir() or self.unavailable:
                self._open()  # 使えなければ、曲は下で一覧から外れる。つなぎ直したら読み込む
            for song_id in list(self.unsaved):  # 同期が終わって読めるようになっていれば、待っていた変更を保存する
                self.unsaved.discard(song_id)
                if song_id in self.songs and (LIBRARY / song_id / "meta.json").exists():
                    try:
                        self._save(self.songs[song_id])
                    except OSError:
                        self.unsaved.add(song_id)
            seen = set()
            for meta in LIBRARY.glob("*/meta.json"):
                song_id = meta.parent.name
                seen.add(song_id)
                try:
                    changed = meta.stat().st_mtime != self.mtimes.get(song_id)
                except OSError:
                    continue
                # このパソコンが処理中の曲と、変更をまだ保存していない曲は、手元の状態を正とする（保存するときに合わせる）
                if not changed or self._busy(song_id) or song_id in self.unsaved:
                    continue
                if song := self._read_meta(meta):
                    new = song_id not in self.songs
                    self._keep(song)
                    if new:
                        self._resume(song)
            for song_id in [i for i in self.songs if i not in seen and not self._busy(i)]:
                del self.songs[song_id]  # ほかのパソコンで削除された
                self.mtimes.pop(song_id, None)
            self._refresh_setlists()
            self._check_synced()

    def _check_synced(self):
        """ステムのファイルがそろっていない曲（ほかのパソコンからの同期の途中）を調べる。"""
        self.syncing = {s["id"] for s in self.songs.values() if s["status"] == "done"
                        and not all((LIBRARY / s["id"] / "stems" / f"{stem}.flac").exists() for stem in s["stems"])}

    def change_library(self, path, move=False):
        """ライブラリの場所を変える。moveなら、今の曲とセットリストを新しい場所へ移す（新しい場所の曲とまとめる）。"""
        global LIBRARY
        target = Path(str(path)).expanduser()
        if not str(path).strip() or not target.is_absolute():
            raise ValueError("フォルダの場所を、/ やドライブ名から始まる形で指定してください")
        with self.lock:
            if self.running_id or self.queued:
                raise ValueError("このパソコンで処理中の曲があるので、終わってから変えてください")
            source = LIBRARY
            if target.resolve() == source.resolve():
                return {"library": str(target), "moved": 0}
            if source.resolve() in target.resolve().parents:
                raise ValueError("今のライブラリの中のフォルダは選べません")
            target.mkdir(parents=True, exist_ok=True)
            moved, kept = [], 0
            if move:
                # セットリストは、新しい場所にあるものに、まだないものを足す。読めなければ、曲を移す前にやめる
                self._check_setlists()
                try:
                    there = json.loads((target / "setlists.json").read_text(encoding="utf-8"))
                    ids = {s["id"] for s in there}
                except FileNotFoundError:
                    there, ids = [], set()
                except (OSError, ValueError, KeyError, TypeError):
                    raise ValueError("移動先のセットリスト（setlists.json）を読めません。同期の途中なら、終わってからもう一度試してください")
                merged = there + [s for s in self.setlists if s["id"] not in ids]
            try:
                if move:
                    for song_id in list(self.songs):
                        if (target / song_id).exists():
                            kept += 1
                        elif (source / song_id).is_dir():
                            move_folder(source / song_id, target / song_id)
                            moved.append(song_id)
                    self._write(target / "setlists.json", merged)
                save_settings(library=str(target))
            except OSError as e:
                # 途中で失敗したら（容量不足など）、移した曲を元に戻し、場所も変えない
                left = 0
                for song_id in moved:
                    try:
                        move_folder(target / song_id, source / song_id)
                    except OSError:
                        left += 1
                if left:
                    raise OSError(f"{e}（{left}曲は元に戻せず、{target} にあります）") from e
                raise
            if move:
                try:
                    (source / "setlists.json").unlink(missing_ok=True)
                except OSError:
                    pass  # 新しい場所に写してあるので、残っていてもよい
            LIBRARY = target
            self.unavailable = None
            self._reset()
            self._load()
        return {"library": str(target), "moved": len(moved), "kept": kept}

    def _enqueue(self, song_id, job):
        """このパソコンの順番待ちに入れる。ほかのパソコンが同じ曲を重ねて処理しないよう、処理するパソコンを記録する。"""
        with self.lock:
            self.queued.add(song_id)
            song = self.songs.get(song_id)
            if song:
                song.update(worker=DEVICE, worker_name=DEVICE_NAME)
                self._save(song)
        self.pending.put((song_id, job))

    def _busy(self, song_id):
        """このパソコンが処理中か、順番待ちにしている曲か。"""
        return song_id == self.running_id or song_id in self.queued

    def _save(self, song):
        """曲の情報を保存する。このパソコンで変えていない項目は、ファイルの今の内容（ほかのパソコンでの変更）に合わせる。
        同期の途中で読めなければ、上書きせずに待ち、読めるようになってから保存する（rescan）。"""
        meta = LIBRARY / song["id"] / "meta.json"
        if meta.exists():
            now = self._read_meta(meta)
            if now is None:
                self.unsaved.add(song["id"])
                return
            self._take_changes(song, now)
            self.stored[song["id"]] = now  # 書けなくても、次はここからの違いで合わせる
        self._write(meta, song)
        self.stored[song["id"]] = copy.deepcopy(song)
        self.unsaved.discard(song["id"])
        try:
            self.mtimes[song["id"]] = meta.stat().st_mtime
        except OSError:
            pass

    def _take_changes(self, song, now):
        """now（ファイルの今の内容）のうち、このパソコンで変えていない項目を song に入れる。"""
        missing = object()
        before = self.stored.get(song["id"], {})
        mine = ("worker", "worker_name") if self._busy(song["id"]) else ()  # このパソコンが処理しているので、譲らない
        for key in {*song, *now} - {*mine}:
            theirs = now.get(key, missing)
            if song.get(key, missing) != before.get(key, missing):
                continue  # このパソコンで変えた
            if theirs is missing:
                song.pop(key, None)
            else:
                song[key] = theirs

    def _write(self, path, data):
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        for wait in (0.05, 0.1, 0.2, 0.4, None):
            try:
                tmp.replace(path)
                return
            except PermissionError:  # Windowsでは、同期アプリなどが開いている間は置き換えられない
                if wait is None:
                    raise
                time.sleep(wait)

    def _chord_edits(self, song_id):
        """手で直したコード。{ 拍の番号: コード }"""
        path = LIBRARY / song_id / "chord_edits.json"
        return {int(i): chord for i, chord in json.loads(path.read_text(encoding="utf-8")).items()} if path.exists() else {}

    def _key_edit(self, song_id):
        """手で直したキー。なければ None。読めなければ（同期の途中など）、推定したキーを出せるので、ないものとする。"""
        try:
            key = read_json(LIBRARY / song_id / "key_edit.json", "キー", dict)
        except ValueError:
            return None
        return {"root": key["root"], "minor": key["minor"]} if key and is_key(key) else None

    def _worker(self):
        while True:
            song_id, job = self.pending.get()
            try:
                self._run_job(song_id, job)
            except Exception as e:  # 保存できないなど。ここで止まると、後の処理がすべて進まなくなる
                self._job_failed(song_id, job, e)

    def _run_job(self, song_id, job):
        with self.lock:
            self.queued.discard(song_id)
            song = self.songs.get(song_id)
            if not song:
                return
            if job in CANCELLABLE and song["status" if job == "separate" else job] != "queued":
                return  # 始める直前に中止された
            self.running_id, self.running_job, self.stopping = song_id, job, False
            if job == "separate":
                song["status"] = "processing"
        folder = LIBRARY / song_id
        if job == "beats":
            self._run_analysis(song, "beats", folder / "stems")
            self.analyze_chords(song_id)
            return
        if job == "chords":
            self._run_analysis(song, "chords", folder / "stems", folder / "beats.json")
            return
        if job == "lyrics":
            self._run_with_progress(song, "lyrics", folder / "stems" / "vocals.flac")
            return
        if job == "drums":
            self._run_with_progress(song, "drums", folder / "stems" / "drums.flac")
            return
        if job in TABS.values():
            instrument = next(i for i, k in TABS.items() if k == job)
            tuning_name, capo = self.tab_setting(song["id"], instrument)
            self._run_with_progress(song, job, folder / "stems" / f"{instrument}.flac", "tab", instrument,
                                    tuning_name, str(capo))
            return
        error, stems = None, []
        try:
            stems = self._separate(song)
        except Exception as e:
            error = str(e)
        with self.lock:
            self.process = self.running_id = None
            if song_id not in self.songs:  # 処理中に削除された
                return
            if error and self.stopping:
                song.update(CANCELLED)
            elif error:
                song.update(status="error", error=error)
            else:
                song.update(status="done", progress=100, stems=stems)
            self._save(song)
        if not error:
            self.analyze(song_id)

    def _job_failed(self, song_id, job, error):
        """処理の途中で思わぬ失敗をしたとき、終わっていないものを「失敗」にして、やり直せるようにする。"""
        with self.lock:
            self.process = self.running_id = None
            song = self.songs.get(song_id)
            if not song:
                return
            if job == "separate":
                if song["status"] != "done":
                    song.update(status="error", error=f"分割の結果を保存できませんでした: {error}")
                else:
                    song["beats"] = "error"  # 分割はできた。続く解析を予約できなかった
            elif job == "beats" and song["beats"] == "done":
                song["chords"] = "error"  # 拍は解析できた。続くコードの解析を予約できなかった
            elif song[job] != "done":
                if job in ("beats", "chords"):
                    song[job] = "error"
                else:
                    self._keep_previous(song, job, str(error))
            try:
                self._save(song)
            except OSError:
                pass  # 次に保存できたときに残る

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
        """{script}.py（省略時は{kind}.py）を別プロセスで実行し、結果を {kind}.json に置く。
        途中で失敗・中止しても前の結果が残るよう、一時フォルダに書き出させ、できてから置き換える。
        進捗を song[f"{kind}_progress"] に、失敗の理由を song[f"{kind}_error"] に残す。"""
        log, code, result = [], None, None
        try:
            with tempfile.TemporaryDirectory(prefix="stem-player-", ignore_cleanup_errors=True) as work:
                output = Path(work) / f"{kind}.json"
                with self.lock:
                    if song["id"] in self.songs and not self.stopping:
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
                if code == 0:
                    result = json.loads(output.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            log.append(str(e))
        with self.lock:
            self.process = self.running_id = None
            if song["id"] not in self.songs:
                return
            discards = song.pop(f"{kind}_discards", None)
            if self.stopping:
                self._keep_previous(song, kind)
            elif result is None:
                self._keep_previous(song, kind, log[-1] if log else f"終了コード {code}")
            else:
                path = LIBRARY / song["id"] / f"{kind}.json"
                self._write(path, result)
                if self._edits_mark(song["id"], kind) == discards:  # 前の結果に対する手直しは捨てる
                    path.with_name(f"{kind}_edits.json").unlink(missing_ok=True)
                song.update({kind: "done", f"{kind}_progress": 100, f"{kind}_error": None})
            self._save(song)

    def _separate(self, song):
        folder = LIBRARY / song["id"]
        # 作業ファイルは同期フォルダに置くと途中のものまで同期されるので、パソコンの一時フォルダに置く
        work = Path(tempfile.mkdtemp(prefix="stem-player-"))
        try:
            return self._separate_in(work, song, folder)
        finally:
            shutil.rmtree(work, ignore_errors=True)
            with self.lock:
                song.pop("download_progress", None)

    def _separate_in(self, work, song, folder):
        best = song["model"] == BEST
        if best and (reason := best_unavailable()):  # ほかのパソコンで追加した曲を、ここでやり直したとき
            raise RuntimeError(reason)
        source = work / "input.wav"
        decode(folder / song["source"], source)
        if best:
            (work / BEST).mkdir()
            command = [str(Path(__file__).with_name("fission.py")), str(source), str(work / BEST)]
        else:
            command = [
                # 指定しないとDemucsはCUDAがあれば使うので、CPUのときも明示する（STEM_PLAYER_CPU で確実にCPUにできるように）
                "-m", "demucs", "-d", device() or "cpu", "-n", song["model"], "--flac",
                # 既定のrescaleはステムごとに音量を変え、元のバランスが崩れる
                "--clip-mode", "clamp",
                "--filename", "{stem}.{ext}", "-o", str(work),
                str(source),
            ]
        with self.lock:
            if song["id"] not in self.songs or self.stopping:
                raise RuntimeError("中止または削除されました")
            self.process = process = start(command, env={"PYTORCH_ENABLE_MPS_FALLBACK": "1", **(BEST_ENV if best else {})},
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        code, log = self._follow(process, song)
        if code != 0:
            lines = [l for l in log if l.strip() and "%|" not in l]
            if any("Could not load file" in l for l in lines):
                raise RuntimeError("音声として読み込めませんでした。対応形式のファイルか確認してください")
            raise RuntimeError("分割に失敗しました: " + (lines[-1].strip() if lines else f"終了コード {code}"))
        stems_dir = folder / "stems"
        shutil.rmtree(stems_dir, ignore_errors=True)
        shutil.move(str(work / song["model"]), str(stems_dir))
        found = {p.stem for p in stems_dir.glob("*.flac")}
        if not found:
            raise RuntimeError("音声を読み込めませんでした。対応形式のファイルか確認してください")
        return [s for s in STEM_ORDER if s in found]

    def _follow(self, process, song):
        """tqdmの出力（\\r区切り）か、fission.py の「download 数字」「progress 数字」の行から進捗を読み取る。"""
        log, line, separating, finished, last = [], b"", False, 0, 0
        while byte := process.stdout.read(1):
            if byte not in b"\r\n":
                line += byte
                continue
            text, line = line.decode(errors="replace"), b""
            if match := DOWNLOAD.match(text) or PROGRESS.match(text):  # fission.py の進み具合
                with self.lock:
                    if match.re is DOWNLOAD:
                        song["download_progress"] = int(match[1])
                    else:
                        song.pop("download_progress", None)
                        song["progress"] = int(match[1])
                continue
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
