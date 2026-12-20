"""新しい版が出ているかを確かめる。

GitHub の「最新のリリース」のページが、どの版へ転送されるかだけを見る。曲や使い方の情報は送らない。
自動の確認は1日1回までで、設定で切れる。ダウンロードと入れ替えは、利用者が行う。
"""
import re
import threading
import time
import urllib.request
from pathlib import Path

from separator import load_settings, save_settings

RELEASES = "https://github.com/ShibuyaKosuke/stem-player/releases"
EVERY = 24 * 3600        # 自動で確かめる間隔（秒）
RETRY = 3600             # つながらなかったとき、次に自動で確かめるまで（秒）
TAG = re.compile(r"/releases/tag/v(\d+\.\d+\.\d+)$")
_lock = threading.Lock()
_failed = None           # 最後につながらなかった時刻（time.monotonic）


def version():
    """アプリの版。Mac の配布用のアプリでは Info.plist、ほかは pyproject.toml にある。"""
    here = Path(__file__).resolve().parent
    for file, pattern in ((here.parent.parent / "Info.plist", r"<key>CFBundleShortVersionString</key>\s*<string>(.*?)</string>"),
                          (here / "pyproject.toml", r'(?m)^version = "(.*)"')):
        try:
            if found := re.search(pattern, file.read_text(encoding="utf-8")):
                return found[1]
        except OSError:
            pass
    return ""


def fetch_latest():
    """公開されている最新の版（「0.2.4」など）。つながらなければ OSError。"""
    request = urllib.request.Request(f"{RELEASES}/latest", method="HEAD", headers={"User-Agent": "Stem-Player"})
    with urllib.request.urlopen(request, timeout=10) as response:
        found = TAG.search(response.geturl())
    if not found:
        raise OSError("最新の版がわかりませんでした")
    return found[1]


def newer(a, b):
    """版 a が b より新しいか。どちらかがわからなければ False。"""
    try:
        return tuple(map(int, a.split("."))) > tuple(map(int, b.split(".")))
    except (AttributeError, ValueError):
        return False


def status(now=False):
    """版の状態。自動の確認は、前に確かめてから1日たっていれば行う。now なら、設定や間隔によらず確かめる（失敗なら OSError）。"""
    global _failed
    with _lock:
        settings = load_settings()
        enabled = settings.get("update_check") is not False
        checked = settings.get("update_checked")
        # 時計が戻されたときも確かめる
        fresh = isinstance(checked, (int, float)) and 0 <= time.time() - checked < EVERY
        waiting = _failed is not None and time.monotonic() - _failed < RETRY
        if now or (enabled and not fresh and not waiting):
            try:
                latest = fetch_latest()
                _failed = None
                settings.update(update_latest=latest)
                save_settings(update_checked=time.time(), update_latest=latest)
            except OSError:
                _failed = time.monotonic()
                if now:
                    raise
        current, latest = version(), settings.get("update_latest")
        available = newer(latest, current)
        return {"current": current, "latest": latest, "enabled": enabled, "available": available,
                "notify": available and enabled and latest != settings.get("update_skip")}


def skip(latest):
    """この版は知らせない（次の版が出たら、また知らせる）。"""
    if not re.fullmatch(r"\d+\.\d+\.\d+", str(latest)):
        raise ValueError("版の指定が正しくありません")
    save_settings(update_skip=latest)


def enable(on):
    if type(on) is not bool:
        raise ValueError("設定の値が正しくありません")
    save_settings(update_check=on)
