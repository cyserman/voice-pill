#!/usr/bin/env bash
set -e

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
echo "=== Installing Voice Pill ==="

# 1. System packages
echo "[1/4] Installing system dependencies (sudo apt)..."
sudo apt update
sudo apt install -y portaudio19-dev xclip xdotool python3-gi gir1.2-gtk-3.0 gir1.2-atspi-2.0 python3-pynput netcat-openbsd wget

# 2. Virtual environment
echo "[2/4] Setting up Python virtual environment..."
if [ ! -d "$DIR/venv" ]; then
    python3 -m venv --system-site-packages "$DIR/venv"
fi
"$DIR/venv/bin/pip" install --upgrade pip
"$DIR/venv/bin/pip" install faster-whisper kokoro-onnx sounddevice numpy requests pynput

# 3. Model downloads
echo "[3/4] Downloading Kokoro TTS models..."
mkdir -p "$DIR/models"
if [ ! -f "$DIR/models/kokoro-v1.0.onnx" ]; then
    wget -c "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx" -O "$DIR/models/kokoro-v1.0.onnx"
fi
if [ ! -f "$DIR/models/voices-v1.0.bin" ]; then
    wget -c "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin" -O "$DIR/models/voices-v1.0.bin"
fi

# 4. Desktop entry
echo "[4/4] Registering Desktop Launcher..."
mkdir -p "$HOME/.local/share/applications"
cat << EOF > "$HOME/.local/share/applications/voice-pill.desktop"
[Desktop Entry]
Version=1.0
Type=Application
Name=Voice Pill
Comment=Floating AI Dictation and Speech Assistant
Exec=$DIR/start.sh
Icon=audio-input-microphone
Terminal=false
Categories=Utility;Audio;AudioVideo;
StartupNotify=false
EOF
chmod +x "$HOME/.local/share/applications/voice-pill.desktop"
chmod +x "$DIR/start.sh"

echo "=== Voice Pill Installation Complete! ==="
echo "Run: $DIR/start.sh"
