@echo off
rem profBOT - TEST bot (.env.test) on the project's own Python 3.12 (.python)
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
".python\python.exe" ONEU_Profsouz_Bot.py --env .env.test
echo.
pause
