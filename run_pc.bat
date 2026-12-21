@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Creating Python virtual environment...
    python -m venv .venv
)

call ".venv\Scripts\activate.bat"
echo Installing Python dependencies...
python -m pip install -q -r requirements.txt

set STUDIO_STATE=%CD%\state
set PUBLIC_ORIGIN=http://127.0.0.1:3000
set BIND=127.0.0.1
set PORT=3000
set MAIL_MODE=file
set STUDIO_TIMEZONE=Asia/Dhaka

echo.
echo Starting AI Reels Studio v2.7 on http://127.0.0.1:3000 ...
echo (Note: Install ffmpeg and espeak on your PC for full video rendering)
echo.
python gateway.py
pause
