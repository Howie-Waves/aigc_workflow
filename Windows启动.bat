@echo off
rem Open the app on Windows. Closing this window stops everything.
chcp 65001 >nul
cd /d "%~dp0"
if not exist "windows\start.ps1" (
  echo 请先把压缩包全部解压出来，再双击我。
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "windows\start.ps1"
if not defined NO_PAUSE pause
