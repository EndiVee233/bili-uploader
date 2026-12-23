@echo off
rem Bilibili uploader launcher - always runs from this project directory
cd /d "%~dp0"
if exist "Y:\Program Files\Python31210\python.exe" (
  set "PY=Y:\Program Files\Python31210\python.exe"
) else (
  set "PY=python"
)
echo Starting bili-uploader from %CD% ...
"%PY%" app.py
if errorlevel 1 pause
