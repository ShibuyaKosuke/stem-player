"""アプリの使うライブラリを読み込み、Visual C++ の DLL がアプリの中のものかを確かめる（test_installer.ps1 用）。

パソコンに入っているものを読んでいると、Visual C++ の再頒布パッケージがないパソコンで動かない。
"""
import ctypes
import re
import sys
from ctypes import wintypes
from pathlib import Path

import av  # noqa: F401
import beat_this  # noqa: F401
import demucs  # noqa: F401
import faster_whisper  # noqa: F401
import onnxruntime  # noqa: F401
import send2trash  # noqa: F401
import soundfile  # noqa: F401
import torch
import torchaudio  # noqa: F401
import webview  # noqa: F401

app = Path(sys.argv[1]).resolve()
kernel32 = ctypes.WinDLL("kernel32")
kernel32.GetCurrentProcess.restype = wintypes.HANDLE
kernel32.K32EnumProcessModules.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.HMODULE), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
kernel32.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
modules, needed = (wintypes.HMODULE * 4096)(), wintypes.DWORD()
assert kernel32.K32EnumProcessModules(kernel32.GetCurrentProcess(), modules, ctypes.sizeof(modules), ctypes.byref(needed))
paths = []
for module in modules[:needed.value // ctypes.sizeof(wintypes.HMODULE)]:
    name = ctypes.create_unicode_buffer(32768)
    kernel32.GetModuleFileNameW(module, name, len(name))
    paths.append(Path(name.value))
runtime = [p for p in paths if re.match(r"(msvcp|vcruntime|vcomp|concrt)\d", p.name.lower())]
outside = [p for p in runtime if not p.resolve().is_relative_to(app)]
print("torch", torch.__version__, "DLL", len(paths), "個")
print(*runtime, sep="\n")
if not runtime or outside:
    sys.exit(f"アプリの外のライブラリを使っています: {[str(p) for p in outside]}")
