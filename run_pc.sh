#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
    echo "Creating Python virtual environment..."
    python3 -m venv .venv
fi

. .venv/bin/activate
echo "Installing Python dependencies..."
python -m pip install -q -r requirements.txt

export STUDIO_STATE="$PWD/state"
export PUBLIC_ORIGIN="http://127.0.0.1:3000"
export BIND="127.0.0.1"
export PORT="3000"
export MAIL_MODE="file"
export STUDIO_TIMEZONE="Asia/Dhaka"

echo ""
echo "Starting AI Reels Studio v2.7 on http://127.0.0.1:3000 ..."
echo "(Note: Install ffmpeg and espeak on your PC for full video rendering)"
echo ""
python gateway.py
