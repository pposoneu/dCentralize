@echo off
rem profBOT - automated tests (pytest), nothing is sent to Telegram
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
".python\python.exe" -m pytest -q
echo.
pause
