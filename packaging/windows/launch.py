"""インストーラで入れた Stem Player を起動する（スタートメニューのショートカットから、pythonw.exe で動かす）。

利用者のパソコンの Python の設定（PYTHONPATH など）に影響されないよう、このプロセスと、ここから起動する
子プロセス（分割や採譜）の環境変数を整えてから、app.py を動かす。Mac の packaging/launcher.c にあたる。
"""
import os
import runpy
import sys
from pathlib import Path

for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP"):
    os.environ.pop(name, None)
os.environ["PYTHONNOUSERSITE"] = "1"
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"  # .pyc は作るときにまとめて作ってある

APP = Path(__file__).resolve().parent / "app"
sys.path[0] = str(APP)
runpy.run_path(str(APP / "app.py"), run_name="__main__")
