@echo off
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
  echo Brakuje folderu .venv. Supporter nie jest jeszcze zainstalowany na tym komputerze.
  pause
  exit /b 1
)
start "" /D "%~dp0" "%~dp0.venv\Scripts\pythonw.exe" -m eu4_supporter
