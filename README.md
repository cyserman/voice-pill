# **Executive Summary**  
## **Purpose**  
Voice Pill is a local-first Linux voice assistant that delivers a macOS-style dictation experience — analogous to Superwhisper or Wispr Flow — as a lightweight, always-on-top GTK3 "golden pill." It converts speech into polished text and pastes it into the currently focused window, with no telemetry, no subscription, and no Electron runtime. This summary is a self-contained project brief for contributors, reviewers, and AI coding agents.  
## **Key Capabilities**  
- Draggable, always-on-top floating pill for capture, transcription, polishing, and readback.  
- End-to-end pipeline: 16 kHz capture via sounddevice → faster-whisper STT (CUDA or CPU, int8) → LLM polish (local Ollama by default; cloud fallback via OpenRouter or OpenAI-compatible endpoints) → paste into the active window without stealing focus.  
- Focus-preserving paste on both X11 and Wayland, with automatic detection of terminals (Ctrl+Shift+V) versus GUI applications (Ctrl+V).  
- Text-to-speech via Kokoro-ONNX, with click-to-reposition playback via AT-SPI (X11 only), speed cycling from 0.75x to 2.0x, and a progress meter.  
- Hotkeys: Alt+X dictate, Alt+R read, Alt+Esc stop.  
- Unix socket IPC at /tmp/voicepill.sock, bindable in Cinnamon, GNOME, KDE, i3, Sway, and Hyprland.  
- Configuration in \~/voice-pill/config.json; MIT licensed.  
## **Architecture & Configuration**  
The application is a single GTK3 process orchestrating four stages: audio capture, transcription, optional LLM polishing, and output injection. Model selection, device (CUDA/CPU), compute type, polisher backend, cloud fallback credentials, hotkeys, and socket path are all driven by config.json. No background daemon or privileged helper is required beyond the socket listener used for desktop-environment keybind integration.  
## **Major Findings (Strengths)**  
- Fully local by default; dictation text never leaves the device unless cloud fallback is explicitly used.  
- Accurate, low-overhead STT via faster-whisper with int8 quantization on both CUDA and CPU paths.  
- Clean separation between capture, transcription, polishing, and paste, making each stage independently testable and replaceable.  
- Robust paste path that distinguishes terminals from GUI apps and works on both X11 and Wayland.  
- TTS readback with fine-grained playback control (reposition, speed, progress) is uncommon in comparable tools and is a genuine differentiator.  
## **Limitations**  
- Click-to-reposition TTS playback depends on AT-SPI and is therefore X11-only; Wayland users lose that interaction.  
- The floating pill is not sticky across workspaces and does not follow the user when switching workspaces or monitors.  
- Whisper latency remains noticeable on CPU and when a local LLM is resident alongside STT on a 4 GB VRAM GPU.  
- Default polisher/model choices are not yet tuned for low-VRAM GPUs that must host both STT and the LLM.  
## **Conclusions**  
Voice Pill is a credible, privacy-preserving dictation layer for Linux with a sound architecture and a differentiated TTS feature set. The highest-leverage improvements are desktop integration (sticky, above, skip-taskbar window state), latency tuning of the STT and polisher defaults for 4 GB VRAM class hardware, and Wayland parity for TTS repositioning. None of these require architectural change; all are incremental and well-scoped.  
## **Recommended Next Steps**  
1. **Sticky floating pill.** Set \_NET_WM_STATE_STICKY, \_NET_WM_STATE_ABOVE, and \_NET_WM_STATE_SKIP_TASKBAR on the pill window so it remains visible across all workspaces and monitors and never appears in taskbars or pagers.  
2. **Reduce dictation latency.** Default beam_size to 1–2, keep int8 compute, and select base.en automatically (or by config) when VRAM is 4 GB and an LLM is resident.  
3. **Default local polisher.** Use qwen3:4b as the default Ollama polisher (fits 4 GB VRAM) with gemma2:2b as the lightweight always-resident option.  
4. **Cloud fallback policy.** Keep local processing the default so text stays on-device; retain OpenAI-compatible / OpenRouter fallback (for example gpt-4o-mini) for long or complex dictations, triggered by length, timeout, or explicit user choice.  
5. **Wayland parity for TTS.** Implement click-to-reposition without AT-SPI (for example via a Wayland layer-shell overlay or in-pill scrub control) so playback repositioning works on Sway, Hyprland, and GNOME Wayland.  
**🎙️ Voice Pill**  
*A snappy, local, hardware-efficient voice assistant that rivals commercial macOS apps, without telemetry, subscription fees, or Electron bloat.*  
Voice Pill brings a smooth, macOS-like voice experience (Superwhisper / Wispr Flow) to Linux. It sits on your screen as a non-intrusive, draggable golden pill, transcribes your speech locally using **Faster-Whisper**, polishes grammar and formatting with an LLM (**Ollama** or **OpenRouter**), and types the result directly into your active window. It also reads selected text aloud using **Kokoro-ONNX**.  
  
---  
**✨ Features**  
- **Local Fast Speech-to-Text**: Powered by `faster-whisper` (runs fast on CUDA or CPU int8).  
- **AI Text Polish**: Cleans verbal clutter ("um", "uh", repetitions) and fixes punctuation using either a local LLM (via **Ollama**) or cloud models (via **OpenRouter** / OpenAI-compatible APIs).  
- **Human-Grade TTS**: High-fidelity text-to-speech reading powered by `kokoro-onnx`, with pre-buffered playback for smooth long documents.  
- **Click-to-Reposition**: While reading, click anywhere in the text to jump the voice to that spot (uses AT-SPI accessibility on X11).  
- **Live Speed & Progress**: Cycle playback speed from the pill and watch the built-in reading-progress meter.  
- **Draggable, Always-On UI**: Minimalist GTK3 floating pill that you can drag anywhere across multi-monitor setups. It remembers where you dock it.  
- **Non-Focus-Stealing**: Never steals keyboard focus from your active text field, browser, IDE, or terminal.  
- **Smart Pasting**: Works across both **X11** and **Wayland**, automatically detecting terminals (`Ctrl+Shift+V`) vs GUI apps (`Ctrl+V`).  
- **Unix Socket IPC**: Scriptable with simple shell commands (`nc -U /tmp/voicepill.sock`). Easily binds to Cinnamon, GNOME, KDE, i3, Sway, or Hyprland.  
  
---  
**⚡ Quickstart**  
**1. Clone & Run the Installer**  
```  
git clone https://github.com/<your-username>/voice-pill.git ~/voice-pill  
 cd ~/voice-pill  
 chmod +x install.sh  
 ./install.sh  
   
```  
The installer automatically:  
- Installs necessary audio and system libraries (`portaudio`, `xclip`, `xdotool`, `python3-gi`, `pynput`, AT-SPI).  
- Sets up an isolated Python virtual environment with system GTK bindings.  
- Downloads the Kokoro TTS models (\~330 MB).  
- Registers a Desktop Launcher in your application menu.  
**2. Configure Your AI Engine (Optional)**  
By default Voice Pill prefers **local Ollama** (text never leaves the machine). If no local model is reachable and a cloud key is present, it falls back to that cloud provider. Set `VOICE_PILL_AI` to force a specific engine.  
Copy the example environment file:  
```  
cp .env.example .env  
   
```  
- **Local (recommended)**: Ensure Ollama is running (`ollama serve`) with a small model such as `gemma2:2b`. Voice Pill auto-detects it.  
- **Cloud (OpenRouter)**: Dictation text is sent off-device to the cloud model:  
-   
```  
OPENROUTER_API_KEY="sk-or-v1-..."  
 VOICE_PILL_AI="openrouter"  
   
```  
**3. Start Voice Pill**  
```  
~/voice-pill/start.sh  
   
```  
*(Or launch* ***Voice Pill*** *from your application menu).*  
  
---  
**⌨️ Hotkeys & Shortcuts Cheat Sheet**  
Voice Pill is designed to be operated entirely from your keyboard:  
  
|  |  |  |  
| - | - | - |  
| **Action** |  **Recommended Hotkey** |  **Socket Command** |  
| **Dictate (Toggle)** |  `Alt + X` |  `sh -c 'echo DICTATE \| nc -U -w 1 /tmp/voicepill.sock'` |  
| **Read Selection (TTS)** |  `Alt + R` |  `sh -c 'echo READ \| nc -U -w 1 /tmp/voicepill.sock'` |  
| **Emergency Stop** |  `Alt + Esc` |  `sh -c 'echo STOP \| nc -U -w 1 /tmp/voicepill.sock'` |  
  
   
**How to Bind the Shortcuts:**  
***Linux Mint (Cinnamon):***  
1. Open **System Settings** → **Keyboard** → **Shortcuts** → **Custom Shortcuts**.  
2. Click **Add custom shortcut**.  
3. Name: `Voice Pill Dictate`, Command: `sh -c 'echo DICTATE | nc -U -w 1 /tmp/voicepill.sock'`, Binding: `Alt+X`.  
***GNOME / Ubuntu:***  
1. Open **Settings** → **Keyboard** → **Keyboard Shortcuts** → **Custom Shortcuts**.  
2. Add a new shortcut with the command above.  
***i3 / Sway / Hyprland:***  
Add to your config:  
```  
# i3 / sway  
 bindsym Mod1+x exec --no-startup-id sh -c 'echo DICTATE | nc -U -w 1 /tmp/voicepill.sock'  
 bindsym Mod1+r exec --no-startup-id sh -c 'echo READ | nc -U -w 1 /tmp/voicepill.sock'  
   
 # hyprland  
 bind = ALT, X, exec, sh -c 'echo DICTATE | nc -U -w 1 /tmp/voicepill.sock'  
 bind = ALT, R, exec, sh -c 'echo READ | nc -U -w 1 /tmp/voicepill.sock'  
   
```  
  
---  
**🖱️ Floating Pill Controls**  
- **Click & Drag**: Click anywhere on the pill or the `⋮⋮` handle to drag it around your screens. Its coordinates are automatically remembered.  
- **`● Rec` / `■ Stop`**: Click to manually start or stop recording without using a hotkey.  
- **`🔊 Read`**: Click to read the current selection aloud (same as `Alt + R`). Click again while speaking to stop.  
- **Click during playback**: Click a word or paragraph in the document to stop the current audio and continue reading from that point (X11 + AT-SPI).  
- **Speed button** (`1.1x`): Click to cycle playback speed through `0.75x`, `1.0x`, `1.1x`, `1.25x`, `1.5x`, `1.75x`, and `2.0x`. The new speed applies as soon as the next chunk is synthesized.  
- **Progress meter**: The thin gold bar under the pill shows how far through the current text the reader has gotten. Click anywhere on the bar to jump playback to that position (works on both X11 and Wayland).  
- **`✨ AI: ON` / `⚡ Raw`**: Toggle between AI-cleaned dictation and raw verbatim Whisper output.  
  
---  
**⚙️ Configuration (**`config.json`**)**  
Settings are stored in `~/voice-pill/config.json`:  
```json
{
  "always_on": true,
  "ai_cleanup": true,
  "ai_model": "qwen3:4b",
  "ai_fallback_model": "openai/gpt-4o-mini",
  "ai_fallback_char_threshold": 800,
  "whisper_model": "small.en",
  "auto_low_vram": true,
  "device": "auto",
  "compute_type": "int8",
  "beam_size": 2,
  "cpu_threads": 0,
  "tts_voice": "af_heart",
  "tts_speed": 1.1,
  "tts_click_to_move": true,
  "global_hotkeys": true,
  "hotkey_dictate": "<alt>+x",
  "hotkey_read": "<alt>+r",
  "hotkey_stop": "<alt>+<esc>"
}
```
- **`whisper_model`**: `tiny.en`, `base.en`, `small.en`, `medium.en`, or multilingual models like `small`.
- **`auto_low_vram`**: When `true` (default), automatically selects `base.en` on CUDA GPUs with ≤ 4 GB VRAM when local Ollama is reachable.
- **`beam_size`**: Whisper beam size (`1`–`2` recommended for low latency; default `2`).
- **`device`**: `auto`, `cuda`, or `cpu`.
- **`ai_model`**: Primary model (default local `qwen3:4b`; use `gemma2:2b` for a lighter always-resident option, or a cloud model when using OpenRouter/OpenAI).
- **`ai_fallback_model`** / **`ai_fallback_char_threshold`**: Optional cloud fallback (OpenRouter, OpenAI via `OPENAI_API_KEY`, or Kilo) used when local Ollama fails/times out or when a dictation exceeds the character threshold (set `0` to disable length-based fallback).
- **`tts_voice`**: Kokoro voices such as `af_heart`, `af_bella`, `am_adam`, `bf_emma`, etc.
- **`tts_speed`**: Starting playback speed (the pill's speed button updates this live).
- **`tts_click_to_move`**: Jump to the clicked text while reading. Requires X11 and an app that exposes text through AT-SPI; set to `false` to disable. On Wayland (and X11), clicking the progress meter under the pill always seeks playback.
  
---  
**🛠️ Architecture Overview**  
```  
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
**📄 License**  
MIT License. Feel free to fork, modify, and improve!  
