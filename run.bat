@echo off
cd /d "%~dp0"

if not exist venv\Scripts\python.exe (
    echo Setup hasn't been run yet - double-click setup.bat first.
    pause
    exit /b 1
)

if not exist .env (
    echo No .env file found. Run setup.bat first, then fill in .env
    pause
    exit /b 1
)

call venv\Scripts\activate.bat
echo Starting Jarvis... this window must stay open for the bot to run.
echo Close this window any time to stop the bot.
echo.
python bot.py

echo.
echo Bot stopped. If this was a crash, scroll up to read the error.
pause