@echo off
rem Start Tijori Lite locally and open it as a browser app window.
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  py -3.11 -m venv .venv
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -e .
)

".venv\Scripts\python.exe" -m tijori_lite.launcher %*
