@echo off
rem First run on Windows: install the tools, ask for the settings, then open the app.
chcp 65001 >nul
cd /d "%~dp0"
if not exist "windows\install.ps1" (
  echo 请先把压缩包全部解压出来，再双击我。
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "windows\install.ps1"
if not defined NO_PAUSE pause
