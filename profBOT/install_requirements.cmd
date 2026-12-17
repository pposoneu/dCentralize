@echo off
rem profBOT - (re)install packages from requirements.txt into .python
cd /d "%~dp0"
set PYTHONUTF8=1
".python\python.exe" -m pip install -r requirements.txt
echo.
pause
