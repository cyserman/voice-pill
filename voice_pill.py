#!/usr/bin/env python3
"""
Voice Pill - Movable, Always-On Desktop Dictation & TTS Overlay
"""

import os
import sys
import json
import time
import fcntl
import socket
import threading
import subprocess
import re

import numpy as np
import requests
import sounddevice as sd

try:
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gtk, Gdk, GLib
    HAVE_GTK = True
except Exception:
    HAVE_GTK = False

from faster_whisper import WhisperModel
try:
    from kokoro_onnx import Kokoro
    HAVE_KOKORO = True
except ImportError:
    HAVE_KOKORO = False

SOCK_PATH = "/tmp/voicepill.sock"
LOCK_PATH = "/tmp/voicepill.lock"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.path.join(BASE_DIR, "models")
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")

os.makedirs(MODEL_DIR, exist_ok=True)

# ---- AI Provider Resolution ----
AI_PROVIDER_ENV = os.environ.get("VOICE_PILL_AI", "").lower().strip() or None

def _resolve_urls():
    """Pick AI provider: check explicit configuration first, then local Ollama."""
    if AI_PROVIDER_ENV == "openrouter" or os.environ.get("OPENROUTER_API_KEY"):
        return ("https://openrouter.ai/api/v1/chat/completions", "openrouter")
    if AI_PROVIDER_ENV == "kilo" or os.environ.get("KILO_API_KEY"):
        return ("https://api.kilodevs.com/v1/chat/completions", "openai_compatible")
    try:
        r = requests.get("http://localhost:11434/api/tags", timeout=1.5)
        if r.status_code == 200:
            return ("http://localhost:11434/api/chat", "ollama_chat")
    except Exception:
        pass
    return (None, None)

API_BASE, API_FORMAT = _resolve_urls()

DEFAULTS = {
    "always_on": True,
    "ai_cleanup": True,
    "ai_model": "google/gemini-2.5-flash" if API_FORMAT == "openrouter" else "gemma2:2b",
    "whisper_model": "small.en",
    "device": "auto",
    "compute_type": "int8",
    "beam_size": 5,
    "cpu_threads": 0,
    "tts_voice": "af_heart",
    "tts_speed": 1.1,
    "pos_x": None,
    "pos_y": None,
}

CSS = b"""
window {
    background-color: #121216;
    border-radius: 26px;
    border: 2px solid #D4AF37;
}
eventbox {
    background: transparent;
}
label#drag-handle {
    color: rgba(212, 175, 55, 0.5);
    font-size: 14px;
    padding-left: 6px;
    padding-right: 2px;
}
label#status {
    color: #FFF3D1;
    font-family: "Ubuntu", "DejaVu Sans", "Inter", sans-serif;
    font-weight: 700;
    font-size: 14px;
    padding: 0 8px;
}
button {
    background: rgba(212, 175, 55, 0.18);
    color: #F8E29E;
    border: 1.5px solid rgba(212, 175, 55, 0.5);
    border-radius: 14px;
    padding: 2px 10px;
    font-size: 12px;
    font-weight: 700;
}
button:hover {
    background: rgba(212, 175, 55, 0.38);
    color: #FFFFFF;
}
button#rec-btn {
    background: rgba(239, 68, 68, 0.25);
    color: #FCA5A5;
    border: 1.5px solid #EF4444;
}
button#rec-btn.recording {
    background: #DC2626;
    color: #FFFFFF;
    border: 1.5px solid #FCA5A5;
}
button#ai-on {
    background: #D4AF37;
    color: #121216;
    border: 1.5px solid #F8E29E;
}
button#ai-off {
    background: rgba(255, 255, 255, 0.08);
    color: #888;
    border: 1px solid #444;
}
"""

def log(msg):
    print(f"[VoicePill] {msg}", flush=True)


class VoicePillApp:
    def __init__(self):
        self.state = "IDLE"
        self.state_lock = threading.Lock()
        self.audio_frames = []
        self.sample_rate = 16000
        self.stop_tts_flag = threading.Event()
        self.config = self._load_config()
        self.ai_cleanup = bool(self.config.get("ai_cleanup", True))
        self.always_on = bool(self.config.get("always_on", True))
        self.last_saved_pos = (self.config.get("pos_x"), self.config.get("pos_y"))
        self.target_window = None

        self.stt, self.device_label = self._load_whisper()
        log(f"Whisper ready ({self.device_label}).")

        self.tts = self._load_kokoro()

        if HAVE_GTK:
            self._build_ui()
        threading.Thread(target=self._socket_server, daemon=True).start()
        threading.Thread(target=self._warm_ai, daemon=True).start()

    def _load_config(self):
        cfg = dict(DEFAULTS)
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH) as f:
                    cfg.update(json.load(f) or {})
            except Exception as e:
                log(f"Ignoring invalid config.json: {e}")
        return cfg

    def _save_config(self):
        data = dict(self.config)
        data["ai_cleanup"] = self.ai_cleanup
        data["always_on"] = self.always_on
        if self.last_saved_pos[0] is not None:
            data["pos_x"] = self.last_saved_pos[0]
            data["pos_y"] = self.last_saved_pos[1]
        try:
            with open(CONFIG_PATH, "w") as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            log(f"Could not save config: {e}")

    def _cuda_available(self, min_free_mb=900):
        try:
            out = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                text=True, timeout=3, stderr=subprocess.DEVNULL,
            )
            free = max(int(float(x)) for x in out.split() if x.strip())
            if free < min_free_mb:
                return False
            libs = subprocess.check_output(["ldconfig", "-p"], text=True, timeout=3, stderr=subprocess.DEVNULL)
            return "libcublas.so.12" in libs or "libcublas.so.11" in libs
        except Exception:
            return False

    def _load_whisper(self):
        model = self.config["whisper_model"]
        compute_type = self.config["compute_type"]
        threads = self.config["cpu_threads"] or max(1, (os.cpu_count() or 4) // 2)

        want = self.config.get("device", "auto")
        device = "cuda" if want == "cuda" or (want == "auto" and self._cuda_available()) else "cpu"

        attempts = [
            (model, device, compute_type, f"{model} on {device}/{compute_type}"),
            (model, "cpu", compute_type, f"{model} on cpu/{compute_type}"),
            ("base.en", "cpu", "int8", "base.en on cpu/int8 (fallback)"),
        ]

        for name, dev, ct, label in attempts:
            try:
                log(f"Loading Whisper: {label}...")
                m = WhisperModel(name, device=dev, compute_type=ct, cpu_threads=threads)
                if dev == "cuda":
                    list(m.transcribe(np.zeros(8000, dtype=np.float32), beam_size=1)[0])
                return m, label
            except Exception as e:
                log(f"  Attempt failed ({label}): {e}")
        raise RuntimeError("Could not load any Whisper model.")

    def _load_kokoro(self):
        if not HAVE_KOKORO:
            log("Warning: kokoro-onnx package not installed; TTS disabled.")
            return None
        model_path = os.path.join(MODEL_DIR, "kokoro-v1.0.onnx")
        voices_path = os.path.join(MODEL_DIR, "voices-v1.0.bin")
        if not (os.path.exists(model_path) and os.path.exists(voices_path)):
            log("Kokoro models not found in ~/voice-pill/models/.")
            return None
        log("Loading Kokoro TTS...")
        return Kokoro(model_path, voices_path)

    def _transcribe(self, audio):
        segments, _ = self.stt.transcribe(
            audio,
            beam_size=int(self.config["beam_size"]),
            vad_filter=True,
            language="en",
            condition_on_previous_text=False,
        )
        return " ".join(s.text.strip() for s in segments).strip()

    def _get_provider_headers(self):
        if API_FORMAT == "openrouter":
            key = os.environ.get("OPENROUTER_API_KEY", "").strip()
            return {"Authorization": f"Bearer {key}"}
        if API_FORMAT == "openai_compatible":
            key = os.environ.get("KILO_API_KEY", "").strip()
            return {"Authorization": f"Bearer {key}"}
        return {}

    def _warm_ai(self):
        if not self.ai_cleanup or not API_BASE:
            return
        try:
            r = requests.post(API_BASE, timeout=5, headers=self._get_provider_headers(), json={
                "model": self.config["ai_model"],
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": 5,
                "stream": False,
            })
            r.raise_for_status()
            log(f"AI provider warmed up ({API_FORMAT}): {self.config['ai_model']}")
        except Exception as e:
            log(f"AI warm-up skipped ({API_FORMAT}): {e}")

    def _clean_with_ollama(self, raw_text):
        if not raw_text or not API_BASE:
            return raw_text
        prompt = (
            "Rewrite the following spoken transcription into clear, professional written text. "
            "Correct capitalization, punctuation, and grammar. "
            "Remove filler words (um, uh, you know, like) without altering the author's meaning. "
            "Do NOT summarize, comment, or explain. Output ONLY the cleaned text:\n\n" + raw_text
        )
        messages = [
            {"role": "system", "content": "You are a fast, silent dictation cleaner. Output only the polished transcript."},
            {"role": "user", "content": prompt},
        ]
        try:
            if API_FORMAT == "ollama_chat":
                payload = {
                    "model": self.config["ai_model"],
                    "stream": False,
                    "keep_alive": "30m",
                    "messages": messages,
                }
                resp = requests.post(API_BASE, json=payload, timeout=25)
                resp.raise_for_status()
                cleaned = (resp.json().get("message") or {}).get("content", "").strip()
            else:
                max_tokens = min(600, max(80, len(raw_text) // 2 + 64))
                payload = {
                    "model": self.config["ai_model"],
                    "messages": messages,
                    "temperature": 0.2,
                    "max_tokens": max_tokens,
                    "stream": False,
                }
                resp = requests.post(API_BASE, headers=self._get_provider_headers(), json=payload, timeout=25)
                resp.raise_for_status()
                cleaned = (resp.json()["choices"][0].get("message", {}) or {}).get("content", "").strip()

            cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.DOTALL).strip()
            cleaned = cleaned.strip('"').strip("'").strip()

            if not cleaned or self._looks_like_reasoning(cleaned, raw_text):
                raise ValueError("Model produced conversational chatter instead of text.")
            return cleaned
        except Exception as e:
            log(f"AI cleanup bypassed ({e}); using raw transcript.")
            return raw_text

    @staticmethod
    def _looks_like_reasoning(out, raw):
        low = out.lower().strip()
        bad_starters = (
            "sure", "certainly", "here is", "here's", "the user wants", 
            "i have corrected", "step 1", "output:"
        )
        if any(low.startswith(b) for b in bad_starters):
            return True
        return len(out) > max(250, len(raw) * 3.5)

    # ---------- GTK Movable UI (Non-Focus-Stealing) ----------

    def _build_ui(self):
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        # Frameless TOPLEVEL window configured to NEVER steal focus
        self.win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        self.win.set_keep_above(True)
        self.win.set_decorated(False)
        self.win.set_skip_taskbar_hint(True)
        self.win.set_skip_pager_hint(True)
        self.win.set_accept_focus(False)      # CRITICAL: Do not take keyboard focus!
        self.win.set_focus_on_map(False)      # CRITICAL: Do not steal focus on show!
        self.win.set_can_focus(False)
        self.win.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.win.set_app_paintable(True)
        self.win.set_resizable(False)

        screen = self.win.get_screen()
        visual = screen.get_rgba_visual()
        if visual:
            self.win.set_visual(visual)

        # Enable mouse events for dragging
        self.win.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK)
        self.win.connect("button-press-event", self._on_window_press)
        self.win.connect("configure-event", self._on_configure)

        self.event_box = Gtk.EventBox()
        self.event_box.set_can_focus(False)
        self.event_box.connect("button-press-event", self._on_window_press)

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.set_can_focus(False)
        box.set_margin_top(7)
        box.set_margin_bottom(7)
        box.set_margin_start(10)
        box.set_margin_end(10)

        # Drag handle icon
        self.drag_handle = Gtk.Label(label="⋮⋮")
        self.drag_handle.set_can_focus(False)
        self.drag_handle.set_name("drag-handle")
        box.pack_start(self.drag_handle, False, False, 0)

        # Status text
        self.label = Gtk.Label(label="🎙️ Ready")
        self.label.set_can_focus(False)
        self.label.set_name("status")
        box.pack_start(self.label, True, True, 2)

        # Record / Stop toggle button
        self.rec_btn = Gtk.Button(label="● Rec")
        self.rec_btn.set_can_focus(False)
        self.rec_btn.set_name("rec-btn")
        self.rec_btn.connect("clicked", lambda _: self.handle_command("DICTATE"))
        box.pack_start(self.rec_btn, False, False, 0)

        # AI cleanup toggle button
        self.ai_btn = Gtk.Button()
        self.ai_btn.set_can_focus(False)
        self.ai_btn.connect("clicked", self._toggle_ai)
        self._sync_ai_button()
        box.pack_start(self.ai_btn, False, False, 0)

        self.event_box.add(box)
        self.win.add(self.event_box)

        self.win.show_all()
        GLib.idle_add(self._restore_or_center_pos)

    def _on_window_press(self, widget, event):
        if event.button == 1:
            self.win.begin_move_drag(event.button, int(event.x_root), int(event.y_root), event.time)
            return True
        return False

    def _on_configure(self, widget, event):
        self.last_saved_pos = (event.x, event.y)
        return False

    def _restore_or_center_pos(self):
        saved_x, saved_y = self.last_saved_pos
        if saved_x is not None and saved_y is not None:
            self.win.move(saved_x, saved_y)
        else:
            self._center_on_active_monitor()
        return False

    def _center_on_active_monitor(self):
        display = Gdk.Display.get_default()
        if not display:
            return
        seat = display.get_default_seat()
        pointer = seat.get_pointer() if seat else None
        if pointer:
            _, x, y = pointer.get_position()
            monitor = display.get_monitor_at_point(x, y)
        else:
            monitor = display.get_primary_monitor() or display.get_monitor(0)

        if not monitor:
            monitor = display.get_monitor(0)

        geom = monitor.get_geometry()
        alloc = self.win.get_allocation()
        w = max(alloc.width, 240)
        self.win.move(geom.x + (geom.width - w) // 2, geom.y + 45)

    def _sync_ai_button(self):
        if self.ai_cleanup:
            self.ai_btn.set_label("✨ AI: ON")
            self.ai_btn.set_name("ai-on")
        else:
            self.ai_btn.set_label("⚡ Raw")
            self.ai_btn.set_name("ai-off")

    def _toggle_ai(self, _):
        self.ai_cleanup = not self.ai_cleanup
        self._save_config()
        self._sync_ai_button()

    def _set_pill_ui(self, text, is_recording=False, revert_to_ready_ms=0):
        if not HAVE_GTK:
            log(text)
            return

        def _update():
            self.label.set_text(text)
            if is_recording:
                self.rec_btn.set_label("■ Stop")
                self.rec_btn.get_style_context().add_class("recording")
            else:
                self.rec_btn.set_label("● Rec")
                self.rec_btn.get_style_context().remove_class("recording")

            if revert_to_ready_ms > 0:
                GLib.timeout_add(revert_to_ready_ms, self._reset_to_ready)
            return False

        GLib.idle_add(_update)

    def _reset_to_ready(self):
        if self.state == "IDLE":
            self.label.set_text("🎙️ Ready")
            self.rec_btn.set_label("● Rec")
            self.rec_btn.get_style_context().remove_class("recording")
        return False

    # ---------- IPC Socket Server ----------

    @staticmethod
    def _socket_is_live():
        if not os.path.exists(SOCK_PATH):
            return False
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(0.5)
        try:
            probe.connect(SOCK_PATH)
            return True
        except OSError:
            return False
        finally:
            probe.close()

    def _socket_server(self):
        if self._socket_is_live():
            log("Another instance owns /tmp/voicepill.sock; IPC disabled.")
            return
        if os.path.exists(SOCK_PATH):
            try:
                os.remove(SOCK_PATH)
            except OSError:
                pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(SOCK_PATH)
        os.chmod(SOCK_PATH, 0o660)
        srv.listen(5)
        while True:
            try:
                conn, _ = srv.accept()
                with conn:
                    cmd = conn.recv(64).decode(errors="replace").strip().upper()
                    if cmd == "STATUS":
                        conn.sendall(self.state.encode())
                    elif cmd:
                        self.handle_command(cmd)
                        try:
                            conn.sendall(b"OK")
                        except OSError:
                            pass
            except Exception as e:
                log(f"Socket error: {e}")

    def _set_state(self, state):
        with self.state_lock:
            if state != self.state:
                log(f"State: {self.state} -> {state}")
            self.state = state

    def handle_command(self, cmd):
        with self.state_lock:
            curr = self.state

        if cmd == "DICTATE":
            if curr == "IDLE":
                # Snapshot the window the user was actively typing into
                try:
                    self.target_window = subprocess.check_output(
                        ["xdotool", "getactivewindow"], stderr=subprocess.DEVNULL, text=True
                    ).strip()
                except Exception:
                    self.target_window = None

                threading.Thread(target=self._record_loop, daemon=True).start()
            elif curr == "LISTENING":
                self._set_state("TRANSCRIBING")
        elif cmd == "READ":
            if curr == "SPEAKING":
                self.stop_tts_flag.set()
            elif curr == "IDLE":
                threading.Thread(target=self._read_selection, daemon=True).start()
        elif cmd == "STOP":
            self.stop_tts_flag.set()
            if curr == "LISTENING":
                self._set_state("TRANSCRIBING")

    # ---------- Dictation Routine ----------

    def _record_loop(self):
        self._set_state("LISTENING")
        self.audio_frames = []
        self._set_pill_ui("🔴 Listening...", is_recording=True)

        def callback(indata, frames, time, status):
            if self.state == "LISTENING":
                self.audio_frames.append(indata.copy())

        try:
            with sd.InputStream(
                samplerate=self.sample_rate, channels=1, dtype="float32", callback=callback
            ):
                while self.state == "LISTENING":
                    sd.sleep(50)
        except Exception as e:
            log(f"Microphone capture error: {e}")
            self._set_state("IDLE")
            self._set_pill_ui("❌ Mic Error", revert_to_ready_ms=2500)
            return

        self._set_pill_ui("⚡ Transcribing...")
        if not self.audio_frames:
            self._set_state("IDLE")
            self._set_pill_ui("🎙️ Ready")
            return

        audio = np.concatenate(self.audio_frames, axis=0).flatten()
        self.audio_frames = []
        if len(audio) < self.sample_rate // 3:
            log("Audio snippet too brief (<0.33s); ignoring.")
            self._set_state("IDLE")
            self._set_pill_ui("🎙️ Ready")
            return

        try:
            text = self._transcribe(audio)
            log(f"Raw transcript: '{text}'")
        except Exception as e:
            log(f"Transcription error: {e}")
            text = ""

        if not text:
            log("No speech recognized.")
            self._set_state("IDLE")
            self._set_pill_ui("⚠️ No speech heard", revert_to_ready_ms=2000)
            return

        if self.ai_cleanup:
            self._set_pill_ui("✨ Polishing...")
            polished = self._clean_with_ollama(text)
            if polished:
                log(f"Polished transcript: '{polished}'")
                text = polished

        # Show brief preview on the pill
        preview = (text[:28] + "...") if len(text) > 28 else text
        self._set_pill_ui(f"✓ {preview}", revert_to_ready_ms=2500)
        self._set_state("IDLE")

        self._insert_text(text)
        self._save_config()

    def _insert_text(self, text):
        """Pastes text seamlessly back into the target window."""
        is_wayland = os.environ.get("XDG_SESSION_TYPE") == "wayland"

        try:
            subprocess.run(["notify-send", "-t", "2000", "-a", "Voice Pill", "Dictated", text], timeout=1, check=False)
        except Exception:
            pass

        try:
            if is_wayland:
                subprocess.run(["wl-copy"], input=text.encode(), timeout=2, check=False)
                time.sleep(0.05)
                subprocess.run(["wtype", "-M", "ctrl", "v", "-m", "ctrl"], timeout=2, check=False)
            else:
                # 1. Restore focus to the window the user was typing into before recording
                if self.target_window:
                    subprocess.run(["xdotool", "windowactivate", "--sync", self.target_window], timeout=1, check=False)
                    time.sleep(0.08)

                # 2. Write to both clipboard and primary selections
                for sel in ("clipboard", "primary"):
                    subprocess.run(["xclip", "-selection", sel], input=text.encode(), timeout=2, check=False)
                time.sleep(0.06)

                # 3. Detect window class
                try:
                    win_id = subprocess.check_output(["xdotool", "getactivewindow"], text=True).strip()
                    cls = subprocess.check_output(["xprop", "-id", win_id, "WM_CLASS"], text=True).lower()
                except Exception:
                    cls = ""

                is_terminal = any(t in cls for t in ("terminal", "konsole", "kitty", "alacritty", "xterm", "tilix"))
                if is_terminal:
                    subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+shift+v"], timeout=2, check=False)
                else:
                    subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+v"], timeout=2, check=False)
        except Exception as e:
            log(f"Failed to paste text: {e}")

    # ---------- TTS Routine ----------

    def _read_selection(self):
        if not self.tts:
            log("TTS unavailable.")
            return

        is_wayland = os.environ.get("XDG_SESSION_TYPE") == "wayland"
        try:
            if is_wayland:
                text = subprocess.check_output(
                    ["wl-paste", "--primary"], stderr=subprocess.DEVNULL, timeout=2
                ).decode(errors="replace").strip()
            else:
                text = subprocess.check_output(
                    ["xclip", "-o", "-selection", "primary"], stderr=subprocess.DEVNULL, timeout=2
                ).decode(errors="replace").strip()
        except Exception:
            text = ""

        if not text:
            log("No text selected to read.")
            self._set_pill_ui("⚠️ Select text first", revert_to_ready_ms=2000)
            return

        self._set_state("SPEAKING")
        self.stop_tts_flag.clear()
        self._set_pill_ui("🔊 Reading selection...")

        chunks = [c.strip() for c in re.split(r'(?<=[.!?])\s+', text) if c.strip()]
        voice = self.config.get("tts_voice", "af_heart")
        speed = float(self.config.get("tts_speed", 1.1))

        for chunk in chunks:
            if self.stop_tts_flag.is_set():
                break
            try:
                samples, sr = self.tts.create(chunk, voice=voice, speed=speed, lang="en-us")
                self._play_blocking(samples, sr)
            except Exception as e:
                log(f"TTS synth error: {e}")
                break

        try:
            sd.stop()
        except Exception:
            pass
        self._set_state("IDLE")
        self._set_pill_ui("🎙️ Ready")

    def _play_blocking(self, samples, sr):
        sd.play(samples, sr)
        stream = sd.get_stream()
        while stream is not None and stream.active:
            if self.stop_tts_flag.is_set():
                sd.stop()
                return
            sd.sleep(40)


def acquire_single_instance():
    fd = open(LOCK_PATH, "w")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("Voice Pill is already running (/tmp/voicepill.lock locked).", file=sys.stderr)
        sys.exit(1)
    fd.write(str(os.getpid()))
    fd.flush()
    return fd


if __name__ == "__main__":
    lock = acquire_single_instance()
    app = VoicePillApp()
    if HAVE_GTK:
        Gtk.main()
    else:
        log("GTK unavailable; running headless socket mode.")
        threading.Event().wait()
