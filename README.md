# 🎙️ Voice Pill

> A snappy, local, hardware-efficient voice assistant that rivals commercial macOS apps, without telemetry, subscription fees, or Electron bloat.

Voice Pill brings a smooth, macOS-like voice experience (Superwhisper / Wispr Flow) to Linux. It sits on your screen as a non-intrusive, draggable golden pill, transcribes your speech locally using **Faster-Whisper**, polishes grammar and formatting with an LLM (**Ollama** or **OpenRouter**), and types the result directly into your active window. It also reads selected text aloud using **Kokoro-ONNX**.

---

## ✨ Features

- **Local Fast Speech-to-Text**: Powered by `faster-whisper` (runs fast on CUDA or CPU int8).
- **AI Text Polish**: Cleans verbal clutter ("um", "uh", repetitions) and fixes punctuation using either a local LLM (via **Ollama**) or cloud models (via **OpenRouter** / OpenAI-compatible APIs).
- **Human-Grade TTS**: High-fidelity text-to-speech reading powered by `kokoro-onnx`.
- **Draggable, Always-On UI**: Minimalist GTK3 floating pill that you can drag anywhere across multi-monitor setups. It remembers where you dock it.
- **Non-Focus-Stealing**: Never steals keyboard focus from your active text field, browser, IDE, or terminal.
- **Smart Pasting**: Works across both **X11** and **Wayland**, automatically detecting terminals (`Ctrl+Shift+V`) vs GUI apps (`Ctrl+V`).
- **Unix Socket IPC**: Scriptable with simple shell commands (`nc -U /tmp/voicepill.sock`). Easily binds to Cinnamon, GNOME, KDE, i3, Sway, or Hyprland.

---

## ⚡ Quickstart

### 1. Clone & Run the Installer
```bash
git clone https://github.com/<your-username>/voice-pill.git ~/voice-pill
cd ~/voice-pill
chmod +x install.sh
./install.sh
```
The installer automatically:
- Installs necessary audio and system libraries (`portaudio`, `xclip`, `xdotool`, `python3-gi`).
- Sets up an isolated Python virtual environment with system GTK bindings.
- Downloads the Kokoro TTS models (~330 MB).
- Registers a Desktop Launcher in your application menu.

### 2. Configure Your AI Engine (Optional)

Copy the example environment file:
```bash
cp .env.example .env
```

- **For Local AI (Ollama)**: Ensure Ollama is running (`ollama serve`). Voice Pill auto-detects it!
- **For Cloud AI (OpenRouter)**: Edit `.env`:
  ```bash
  OPENROUTER_API_KEY="sk-or-v1-..."
  VOICE_PILL_AI="openrouter"
  ```

### 3. Start Voice Pill
```bash
~/voice-pill/start.sh
```
*(Or launch **Voice Pill** from your application menu).*

---

## ⌨️ Hotkeys & Shortcuts Cheat Sheet

Voice Pill is designed to be operated entirely from your keyboard:

| Action | Recommended Hotkey | Socket Command |
| :--- | :--- | :--- |
| **Dictate (Toggle)** | `Alt + X` | `sh -c 'echo DICTATE \| nc -U -w 1 /tmp/voicepill.sock'` |
| **Read Selection (TTS)**| `Alt + R` | `sh -c 'echo READ \| nc -U -w 1 /tmp/voicepill.sock'` |
| **Emergency Stop** | `Alt + Esc` | `sh -c 'echo STOP \| nc -U -w 1 /tmp/voicepill.sock'` |

### How to Bind the Shortcuts:

#### Linux Mint (Cinnamon):
1. Open **System Settings** &rarr; **Keyboard** &rarr; **Shortcuts** &rarr; **Custom Shortcuts**.
2. Click **Add custom shortcut**.
3. Name: `Voice Pill Dictate`, Command: `sh -c 'echo DICTATE | nc -U -w 1 /tmp/voicepill.sock'`, Binding: `Alt+X`.

#### GNOME / Ubuntu:
1. Open **Settings** &rarr; **Keyboard** &rarr; **Keyboard Shortcuts** &rarr; **Custom Shortcuts**.
2. Add a new shortcut with the command above.

#### i3 / Sway / Hyprland:
Add to your config:
```text
# i3 / sway
bindsym Mod1+x exec --no-startup-id sh -c 'echo DICTATE | nc -U -w 1 /tmp/voicepill.sock'
bindsym Mod1+r exec --no-startup-id sh -c 'echo READ | nc -U -w 1 /tmp/voicepill.sock'

# hyprland
bind = ALT, X, exec, sh -c 'echo DICTATE | nc -U -w 1 /tmp/voicepill.sock'
bind = ALT, R, exec, sh -c 'echo READ | nc -U -w 1 /tmp/voicepill.sock'
```

---

## 🖱️ Floating Pill Controls

- **Click & Drag**: Click anywhere on the pill or the `⋮⋮` handle to drag it around your screens. Its coordinates are automatically remembered.
- **`● Rec` / `■ Stop`**: Click to manually start or stop recording without using a hotkey.
- **`✨ AI: ON` / `⚡ Raw`**: Toggle between AI-cleaned dictation and raw verbatim Whisper output.

---

## ⚙️ Configuration (`config.json`)

Settings are stored in `~/voice-pill/config.json`:

```json
{
  "always_on": true,
  "ai_cleanup": true,
  "ai_model": "google/gemini-2.5-flash",
  "whisper_model": "small.en",
  "device": "auto",
  "compute_type": "int8",
  "beam_size": 5,
  "tts_voice": "af_heart",
  "tts_speed": 1.1
}
```

- **`whisper_model`**: `tiny.en`, `base.en`, `small.en`, `medium.en`, or multilingual models like `small`.
- **`device`**: `auto`, `cuda`, or `cpu`.
- **`ai_model`**: Any model supported by your provider (e.g. `google/gemini-2.5-flash`, `openai/gpt-4o-mini`, or local `gemma2:2b`).
- **`tts_voice`**: Kokoro voices such as `af_heart`, `af_bella`, `am_adam`, `bf_emma`, etc.

---

## 🛠️ Architecture Overview

```text
[ Microphone ] ──> sounddevice (16kHz)
                         │
                         ▼
                faster-whisper (STT)
                         │
                         ▼
               Ollama / OpenRouter (LLM)
                         │
                         ▼
         [ Target Window Reactivation & Paste ]
                 (xdotool / wl-copy)
```

---

## 📄 License

MIT License. Feel free to fork, modify, and improve!
