@echo off
rem Double-click to create the "Stem Player" shortcuts on Windows (runs make_app.ps1).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0make_app.ps1"
pause
