"""画面とメニューの言葉（日本語・英語）を決める。

元の文はすべて日本語で、英語は web/en.json にある（screen: 画面、server: Python から届くエラーなど、menu: メニューバー）。
設定で選んでいなければ、OS の言葉に合わせる（日本語なら日本語、ほかは英語）。
エラーの文は曲の情報にも保存するので、Python の側では訳さず、画面に出すときに web/i18n.js が訳す。
"""
import json
import os
import sys
from functools import lru_cache
from pathlib import Path

from separator import load_settings, save_settings

CHOICES = ("auto", "ja", "en")


OS_LANGUAGE = "STEM_PLAYER_OS_LANGUAGE"  # match_macos が起動し直す前に調べた、OS の言葉


@lru_cache(maxsize=1)
def system():
    """OS の言葉。"ja" か "en"。"""
    try:
        if sys.platform == "darwin":
            name = os.environ.get(OS_LANGUAGE) or _preferred()
        elif sys.platform == "win32":
            import ctypes
            name = "ja" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x11 else "en"  # LANG_JAPANESE
        else:
            name = next((os.environ[key] for key in ("LC_ALL", "LC_MESSAGES", "LANG") if os.environ.get(key)), "")
    except Exception:
        return "ja"  # 調べられなければ、もとの言葉
    return "ja" if name.lower().startswith("ja") else "en"


def _preferred():
    """macOS で、いちばん優先する言葉（"ja-JP" など）。"""
    from Foundation import NSLocale
    return str(NSLocale.preferredLanguages()[0])


def match_macos():
    """Mac で、macOS が出す言葉（ファイルを選ぶ画面など）を、画面の言葉にそろえる。

    macOS が言葉を決めるのはプロセスの最初の1回だけなので、違うときは、言葉を引数で渡して起動し直す。起動のいちばん初めに呼ぶ。
    """
    if sys.platform != "darwin" or OS_LANGUAGE in os.environ:
        return
    try:
        preferred = _preferred()
        if preferred.split("-")[0] != current():
            os.environ[OS_LANGUAGE] = preferred
            os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:], "-AppleLanguages", f"({current()})"])
    except Exception as e:
        print(f"AppleLanguages: {e}", file=sys.stderr)


def choice():
    """設定で選んだ言葉。選んでいなければ "auto"（OS に合わせる）。"""
    saved = load_settings().get("language")
    return saved if saved in CHOICES else "auto"


def current():
    chosen = choice()
    return system() if chosen == "auto" else chosen


def choose(lang):
    if lang not in CHOICES:
        raise ValueError("言語の指定が正しくありません")
    save_settings(language=lang)


@lru_cache(maxsize=1)
def _english():
    return json.loads((Path(__file__).with_name("web") / "en.json").read_text(encoding="utf-8"))


def script():
    """画面に渡す言葉（/language.js）。日本語のときは、言葉の種類だけ。"""
    words = {"lang": current()}
    if words["lang"] == "en":
        words.update({part: _english()[part] for part in ("screen", "server")})
    return f"const LANGUAGE = {json.dumps(words, ensure_ascii=False)};\ndocument.documentElement.lang = LANGUAGE.lang;\n"


def menu(text, part="menu"):
    """メニューバーの言葉。part が menubar なら、いちばん上の段（「再生」が、項目の「再生」とは違う英語になる）。"""
    return _english()[part].get(text, text) if current() == "en" else text
