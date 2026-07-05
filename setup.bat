@echo off
cd /d "%~dp0"
echo ============================================
echo   Setting up Jarvis - this may take a minute
echo ============================================
echo.

python -m venv venv
if not exist venv\Scripts\python.exe (
    echo.
    echo SOMETHING WENT WRONG creating the environment.
    echo Common cause: this folder is inside OneDrive.
    echo Move the whole folder to somewhere like C:\JarvisBot
    echo by dragging it in File Explorer, then run this again.
    echo.
    pause
    exit /b 1
)

call venv\Scripts\activate.bat
pip install -r requirements.txt

if not exist .env (
    copy .env.example .env
    echo.
    echo A file called .env was just created in this folder.
    echo Right-click it, choose "Open with" then "Notepad",
    echo and fill in your bot token, Gemini API key, and Telegram ID.
)

echo.
echo ============================================
echo   Setup finished!
echo   Next: edit the .env file, then double-click run.bat
echo ============================================
pause