#!/usr/bin/env python3
"""
Voice Pill - Movable, Always-On Desktop Dictation & TTS Overlay
"""

import os
import sys
import json
import time
import fcntl
import queue
import socket
import threading
import subprocess
import re

import numpy as np
import requests
import sounddevice as sd

try:
    from pynput import keyboard as _pynput_keyboard
    HAVE_PYNPUT = True
except Exception:
    HAVE_PYNPUT = False

try:
    from pynput import mouse as _pynput_mouse
    HAVE_PYNPUT_MOUSE = True
except Exception:
    HAVE_PYNPUT_MOUSE = False

try:
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gtk, Gdk, GLib
    HAVE_GTK = True
except Exception:
    HAVE_GTK = False

try:
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi
    HAVE_ATSPI = True
except Exception:
    HAVE_ATSPI = False

from faster_whisper import WhisperModel
try:
    from kokoro_onnx import Kokoro
    HAVE_KOKORO = True
except ImportError:
    HAVE_KOKORO = False

SOCK_PATH = "/tmp/voicepill.sock"
LOCK_PATH = "/tmp/voicepill.lock"
MAX_RECORD_SECONDS = 300
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.path.join(BASE_DIR, "models")
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")

os.makedirs(MODEL_DIR, exist_ok=True)

# ---- AI Provider Resolution ----
AI_PROVIDER_ENV = os.environ.get("VOICE_PILL_AI", "").lower().strip() or None


def _ollama_available():
    try:
        r = requests.get("http://localhost:11434/api/tags", timeout=1.5)
        return r.status_code == 200
    except Exception:
        return False


def _resolve_cloud_fallback():
    if os.environ.get("OPENROUTER_API_KEY"):
        return ("https://openrouter.ai/api/v1/chat/completions", "openrouter")
    if os.environ.get("OPENAI_API_KEY"):
        base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1/chat/completions").strip()
        return (base, "openai_compatible")
    if os.environ.get("KILO_API_KEY"):
        return ("https://api.kilodevs.com/v1/chat/completions", "openai_compatible")
    return (None, None)


def _resolve_urls():
    if AI_PROVIDER_ENV == "openrouter":
        return ("https://openrouter.ai/api/v1/chat/completions", "openrouter")
    if AI_PROVIDER_ENV == "openai":
        base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1/chat/completions").strip()
        return (base, "openai_compatible")
    if AI_PROVIDER_ENV == "kilo":
        return ("https://api.kilodevs.com/v1/chat/completions", "openai_compatible")
    if AI_PROVIDER_ENV == "ollama":
        return ("http://localhost:11434/api/chat", "ollama_chat")
    if _ollama_available():
        return ("http://localhost:11434/api/chat", "ollama_chat")
    return _resolve_cloud_fallback()


API_BASE, API_FORMAT = _resolve_urls()
FALLBACK_API_BASE, FALLBACK_API_FORMAT = _resolve_cloud_fallback()

DEFAULT_LOCAL_MODEL = "qwen3:4b"
DEFAULT_LIGHT_LOCAL_MODEL = "gemma2:2b"

DEFAULTS = {
    "always_on": True,
    "ai_cleanup": True,
    "ai_model": "google/gemini-2.5-flash" if API_FORMAT == "openrouter" else DEFAULT_LOCAL_MODEL,
    "ai_fallback_model": "openai/gpt-4o-mini" if FALLBACK_API_FORMAT == "openrouter" else "gpt-4o-mini",
    "ai_fallback_char_threshold": 800,
    "whisper_model": "small.en",
    "auto_low_vram": True,
    "device": "auto",
    "compute_type": "int8",
    "beam_size": 2,
    "cpu_threads": 0,
    "tts_voice": "af_heart",
    "tts_speed": 1.1,
    "tts_click_to_move": True,
    "global_hotkeys": True,
    "hotkey_dictate": "<alt>+x",
    "hotkey_read": "<alt>+r",
    "hotkey_stop": "<alt>+<esc>",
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
    color: rgba(212, 175, 55, 0.85);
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
button#rec-btn:hover {
    background: rgba(239, 68, 68, 0.45);
    color: #FFFFFF;
}
button#rec-btn.recording {
    background: #DC2626;
    color: #FFFFFF;
    border: 1.5px solid #FCA5A5;
}
button#rec-btn.recording:hover {
    background: #B91C1C;
    color: #FFFFFF;
}
button#tts-btn {
    background: rgba(56, 189, 248, 0.22);
    color: #BAE6FD;
    border: 1.5px solid #38BDF8;
}
button#tts-btn:hover {
    background: rgba(56, 189, 248, 0.42);
    color: #FFFFFF;
}
button#speed-btn {
    background: rgba(168, 85, 247, 0.22);
    color: #E9D5FF;
    border: 1.5px solid #A855F7;
    padding: 2px 8px;
    min-width: 38px;
}
button#speed-btn:hover {
    background: rgba(168, 85, 247, 0.42);
    color: #FFFFFF;
}
progressbar trough {
    min-height: 4px;
    border-radius: 2px;
    background: rgba(255, 255, 255, 0.09);
}
progressbar progress {
    min-height: 4px;
    border-radius: 2px;
    background: #D4AF37;
}
button#ai-on {
    background: #D4AF37;
    color: #121216;
    border: 1.5px solid #F8E29E;
}
button#ai-on:hover {
    background: #E5C454;
    color: #121216;
}
button#ai-off {
    background: rgba(255, 255, 255, 0.12);
    color: #D4D4D8;
    border: 1.5px solid #71717A;
}
button#ai-off:hover {
    background: rgba(255, 255, 255, 0.22);
    color: #FFFFFF;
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
        self.tts_cond = threading.Condition()
        self.tts_synth_lock = threading.Lock()
        self.tts_slot = None
        self.tts_generation = 0
        self.tts_current_text = ""
        self.tts_current_chunks = []
        self.pill_rect = None
        self.mouse_listener = None
        self.config = self._load_config()
        self.ai_cleanup = bool(self.config.get("ai_cleanup", True))
        self.always_on = bool(self.config.get("always_on", True))
        self.last_saved_pos = (self.config.get("pos_x"), self.config.get("pos_y"))
        self.target_window = None

        self.ai_model = self._resolve_model()
        self._log_ai_mode()

        self.stt, self.device_label = self._load_whisper()
        log(f"Whisper ready ({self.device_label}).")

        self.tts = self._load_kokoro()
        if self.tts:
            threading.Thread(target=self._tts_worker, daemon=True).start()

        if HAVE_GTK:
            self._build_ui()
        threading.Thread(target=self._socket_server, daemon=True).start()
        threading.Thread(target=self._warm_ai, daemon=True).start()
        self._start_hotkeys()
        self._start_click_watcher()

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

    @staticmethod
    def _is_cloud_model(model):
        m = (model or "").lower()
        return "/" in m or m.startswith(("gemini", "gpt-", "claude", "grok", "command", "mistral-", "llama-3"))

    def _resolve_model(self):
        model = self.config.get("ai_model") or DEFAULTS["ai_model"]
        if API_FORMAT == "ollama_chat" and self._is_cloud_model(model):
            log(f"ai_model '{model}' is cloud-only; falling back to local '{DEFAULT_LOCAL_MODEL}'.")
            return DEFAULT_LOCAL_MODEL
        return model

    def _log_ai_mode(self):
        if not API_BASE:
            log("AI cleanup off: no provider configured and Ollama not reachable.")
        elif API_FORMAT == "ollama_chat":
            log(f"AI cleanup: LOCAL Ollama ({self.ai_model}) - dictation stays on this machine.")
            if FALLBACK_API_BASE:
                fb_model = self.config.get("ai_fallback_model") or DEFAULTS["ai_fallback_model"]
                thresh = int(self.config.get("ai_fallback_char_threshold", 800))
                log(f"AI cloud fallback ready: {FALLBACK_API_FORMAT} ({fb_model}) on error/timeout or >= {thresh} chars.")
        else:
            log(f"AI cleanup: CLOUD {API_FORMAT} ({self.ai_model}) - dictation leaves this machine.")

    @staticmethod
    def _gpu_total_vram_mb():
        try:
            out = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                text=True, timeout=3, stderr=subprocess.DEVNULL,
            )
            return max(int(float(x)) for x in out.split() if x.strip())
        except Exception:
            return None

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

        if (
            self.config.get("auto_low_vram", True)
            and device == "cuda"
            and model in ("small.en", "small", "medium.en", "medium")
            and API_FORMAT == "ollama_chat"
        ):
            total_vram = self._gpu_total_vram_mb()
            if total_vram is not None and total_vram <= 4200:
                log(f"Low VRAM ({total_vram} MiB) with local Ollama; auto-selecting base.en.")
                model = "base.en"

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

    @staticmethod
    def _get_provider_headers(api_format):
        if api_format == "openrouter":
            key = os.environ.get("OPENROUTER_API_KEY", "").strip()
            return {"Authorization": f"Bearer {key}"}
        if api_format == "openai_compatible":
            key = (os.environ.get("OPENAI_API_KEY") or os.environ.get("KILO_API_KEY") or "").strip()
            return {"Authorization": f"Bearer {key}"}
        return {}

    def _warm_ai(self):
        if not self.ai_cleanup or not API_BASE or API_FORMAT != "ollama_chat":
            return
        try:
            payload = {
                "model": self.ai_model,
                "messages": [{"role": "user", "content": "ping"}],
                "options": {"num_predict": 5, "num_ctx": 2048},
                "keep_alive": "10m",
                "stream": False,
            }
            if "qwen3" in self.ai_model.lower():
                payload["think"] = False
            r = requests.post(API_BASE, timeout=8, json=payload)
            r.raise_for_status()
            log(f"Local Ollama warmed up ({self.ai_model}).")
        except Exception as e:
            log(f"AI warm-up skipped ({API_FORMAT}): {e}")

    def _call_ai_endpoint(self, api_base, api_format, model, messages, raw_text, timeout=25):
        if api_format == "ollama_chat":
            payload = {
                "model": model,
                "stream": False,
                "keep_alive": "10m",
                "messages": messages,
                "options": {
                    "num_ctx": 2048,
                    "num_predict": max(96, int(len(raw_text) * 0.4) + 96),
                },
            }
            if "qwen3" in (model or "").lower():
                payload["think"] = False
            resp = requests.post(api_base, json=payload, timeout=timeout)
            resp.raise_for_status()
            cleaned = (resp.json().get("message") or {}).get("content", "").strip()
        else:
            max_tokens = min(1024, max(96, int(len(raw_text) * 0.4) + 96))
            payload = {
                "model": model,
                "messages": messages,
                "temperature": 0.2,
                "max_tokens": max_tokens,
                "stream": False,
            }
            resp = requests.post(api_base, headers=self._get_provider_headers(api_format), json=payload, timeout=timeout)
            resp.raise_for_status()
            cleaned = (resp.json()["choices"][0].get("message", {}) or {}).get("content", "").strip()

        cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.DOTALL).strip()
        cleaned = cleaned.strip('"').strip("'").strip()
        if not cleaned or self._looks_like_reasoning(cleaned, raw_text):
            raise ValueError("Model produced conversational chatter instead of text.")
        return cleaned

    def _clean_with_ai(self, raw_text):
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

        use_fallback_first = False
        if API_FORMAT == "ollama_chat" and FALLBACK_API_BASE:
            thresh = int(self.config.get("ai_fallback_char_threshold", 800))
            if thresh > 0 and len(raw_text) >= thresh:
                use_fallback_first = True

        fb_model = self.config.get("ai_fallback_model") or DEFAULTS["ai_fallback_model"]

        if use_fallback_first:
            try:
                log(f"Long dictation ({len(raw_text)} chars); using cloud fallback ({FALLBACK_API_FORMAT}/{fb_model}).")
                return self._call_ai_endpoint(FALLBACK_API_BASE, FALLBACK_API_FORMAT, fb_model, messages, raw_text)
            except Exception as e:
                log(f"Cloud fallback failed ({e}); trying local Ollama.")

        try:
            return self._call_ai_endpoint(API_BASE, API_FORMAT, self.ai_model, messages, raw_text)
        except Exception as e:
            if API_FORMAT == "ollama_chat" and FALLBACK_API_BASE and not use_fallback_first:
                try:
                    log(f"Local Ollama failed ({e}); retrying with cloud fallback ({FALLBACK_API_FORMAT}/{fb_model}).")
                    return self._call_ai_endpoint(FALLBACK_API_BASE, FALLBACK_API_FORMAT, fb_model, messages, raw_text)
                except Exception as fb_err:
                    log(f"AI cloud fallback also failed ({fb_err}); using raw transcript.")
                    return raw_text
            log(f"AI cleanup bypassed ({e}); using raw transcript.")
            return raw_text

    @staticmethod
    def _looks_like_reasoning(out, raw):
        low = out.lower().strip()
        raw_low = (raw or "").lower().strip()
        bad_starters = (
            "sure", "certainly", "here is", "here's", "the user wants",
            "i have corrected", "step 1", "output:",
        )
        for b in bad_starters:
            if low.startswith(b) and not raw_low.startswith(b):
                return True
        return len(out) > max(250, len(raw) * 3.5)

    # ---------- Global Hotkeys ----------

    def _start_hotkeys(self):
        if not self.config.get("global_hotkeys", True):
            log("Global hotkeys disabled (config global_hotkeys=false).")
            return
        if not HAVE_PYNPUT:
            log("Global hotkeys unavailable: pynput not installed; use the pill buttons or socket.")
            return
        mapping = {
            self.config.get("hotkey_dictate", "<alt>+x"): lambda: self.handle_command("DICTATE"),
            self.config.get("hotkey_read", "<alt>+r"): lambda: self.handle_command("READ"),
            self.config.get("hotkey_stop", "<alt>+<esc>"): lambda: self.handle_command("STOP"),
        }
        try:
            self._hotkey_listener = _pynput_keyboard.GlobalHotKeys(mapping)
            self._hotkey_listener.daemon = True
            self._hotkey_listener.start()
            log("Global hotkeys active: " + ", ".join(k for k in mapping if k))
        except Exception as e:
            log(f"Global hotkeys failed to start: {e}")

    # ---------- Click-to-Reposition (AT-SPI + global mouse) ----------

    def _start_click_watcher(self):
        if os.environ.get("XDG_SESSION_TYPE") == "wayland":
            log("Click-to-move disabled on Wayland (needs X11/AT-SPI).")
            return
        if not self.config.get("tts_click_to_move", True):
            log("Click-to-move disabled (config tts_click_to_move=false).")
            return
        if not HAVE_PYNPUT_MOUSE:
            log("Click-to-move unavailable: pynput mouse not installed.")
            return
        if not HAVE_ATSPI:
            log("AT-SPI unavailable; click-to-move will fall back to the primary selection.")
        try:
            self.mouse_listener = _pynput_mouse.Listener(on_click=self._on_mouse_click)
            self.mouse_listener.daemon = True
            self.mouse_listener.start()
            log("Click-to-move active: click during playback to jump to that text.")
        except Exception as e:
            log(f"Click-to-move failed to start: {e}")

    def _on_mouse_click(self, x, y, button, pressed):
        if not pressed or button != _pynput_mouse.Button.left:
            return
        if not self.config.get("tts_click_to_move", True):
            return
        if self._get_state() != "SPEAKING":
            return
        if self._point_in_pill(x, y):
            return
        pid = self._pid_at_pointer()
        threading.Thread(target=self._jump_to_point, args=(x, y, pid), daemon=True).start()

    def _point_in_pill(self, x, y):
        rect = self.pill_rect
        if not rect:
            return False
        px, py, w, h = rect
        return (px - 4) <= x <= (px + w + 4) and (py - 4) <= y <= (py + h + 4)

    def _pid_at_pointer(self):
        try:
            out = subprocess.check_output(
                ["xdotool", "getmouselocation", "--shell"],
                text=True, stderr=subprocess.DEVNULL, timeout=1,
            )
            loc = dict(line.split("=", 1) for line in out.strip().splitlines() if "=" in line)
            wid = loc.get("WINDOW")
            if wid:
                pid = subprocess.check_output(
                    ["xdotool", "getwindowpid", wid],
                    text=True, stderr=subprocess.DEVNULL, timeout=1,
                ).strip()
                if pid:
                    return int(pid)
        except Exception:
            pass
        try:
            wid = subprocess.check_output(
                ["xdotool", "getactivewindow"], text=True, stderr=subprocess.DEVNULL, timeout=1
            ).strip()
            pid = subprocess.check_output(
                ["xdotool", "getwindowpid", wid], text=True, stderr=subprocess.DEVNULL, timeout=1
            ).strip()
            return int(pid) if pid else None
        except Exception:
            return None

    def _jump_to_point(self, x, y, pid=None):
        time.sleep(0.12)
        if self._get_state() != "SPEAKING":
            return
        if HAVE_GTK:
            GLib.idle_add(self._jump_to_point_ui, x, y, pid)
        else:
            self._jump_to_point_ui(x, y, pid)

    def _jump_to_point_ui(self, x, y, pid=None):
        if self._get_state() != "SPEAKING":
            return False
        text = self._text_from_point(x, y, pid)
        from_point = bool(text)
        if not text:
            text = self._get_primary_selection()
        text = (text or "").strip()
        if not text:
            return False
        with self.tts_cond:
            unchanged = text == self.tts_current_text
        if (from_point or not unchanged) and self._get_state() == "SPEAKING":
            log(f"Click-to-read: jumping to cursor ({len(text)} chars).")
            self._request_read(text)
        return False

    def _find_atspi_app(self, pid):
        if pid is None or not HAVE_ATSPI:
            return None
        try:
            desk = Atspi.get_desktop(0)
            for i in range(desk.get_child_count()):
                app = desk.get_child_at_index(i)
                if not app:
                    continue
                try:
                    if app.get_process_id() == pid:
                        return app
                except Exception:
                    continue
        except Exception:
            pass
        return None

    def _collect_text_nodes(self, node, x, y, hits, depth=0):
        if depth > 40:
            return
        try:
            count = node.get_child_count()
        except Exception:
            return
        for i in range(count):
            try:
                child = node.get_child_at_index(i)
            except Exception:
                continue
            if child is None:
                continue
            try:
                comp = child.get_component_iface()
            except Exception:
                comp = None
            if comp is None:
                continue
            try:
                if not comp.contains(x, y, Atspi.CoordType.SCREEN):
                    continue
            except Exception:
                continue
            try:
                ti = child.get_text_iface()
            except Exception:
                ti = None
            if ti is not None:
                hits.append(ti)
            self._collect_text_nodes(child, x, y, hits, depth + 1)

    def _text_from_point(self, x, y, pid=None):
        if not HAVE_ATSPI:
            return ""
        try:
            app = self._find_atspi_app(pid) or self._find_atspi_app(self._pid_at_pointer())
            if app is None:
                return ""
            hits = []
            self._collect_text_nodes(app, x, y, hits)
            best = None
            for ti in hits:
                try:
                    count = ti.get_character_count()
                    if count <= 0:
                        continue
                    offset = ti.get_offset_at_point(x, y, Atspi.CoordType.SCREEN)
                    if offset is None or offset < 0 or offset >= count:
                        continue
                    # Snap to the start of the word under the pointer instead of
                    # beginning mid-word.
                    prefix_start = max(0, offset - 80)
                    prefix = Atspi.Text.get_text(ti, prefix_start, offset)
                    cut = max(prefix.rfind(" "), prefix.rfind("\n"), prefix.rfind("\t"))
                    if cut != -1:
                        offset = prefix_start + cut + 1
                    text = Atspi.Text.get_text(ti, offset, count)
                    if not text or not text.strip():
                        continue
                    if best is None or count > best[0]:
                        best = (count, text)
                except Exception:
                    continue
            return best[1] if best else ""
        except Exception as e:
            log(f"AT-SPI read-from-point failed: {e}")
            return ""

    def _get_primary_selection(self):
        is_wayland = os.environ.get("XDG_SESSION_TYPE") == "wayland"
        cmd = ["wl-paste", "--primary"] if is_wayland else ["xclip", "-o", "-selection", "primary"]
        try:
            return subprocess.check_output(
                cmd, stderr=subprocess.DEVNULL, timeout=2
            ).decode(errors="replace").strip()
        except Exception:
            return ""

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
        self.win.stick()                      # Visible across all workspaces (_NET_WM_STATE_STICKY)
        self.win.set_decorated(False)
        self.win.set_skip_taskbar_hint(True)
        self.win.set_skip_pager_hint(True)
        self.win.set_accept_focus(False)      # CRITICAL: Do not take keyboard focus!
        self.win.set_focus_on_map(False)      # CRITICAL: Do not steal focus on show!
        self.win.set_can_focus(False)
        self.win.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.win.set_app_paintable(True)
        self.win.set_resizable(False)
        self.win.connect("map-event", self._on_map_event)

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

        # Text-to-speech (read selection) button
        self.tts_btn = Gtk.Button(label="🔊 Read")
        self.tts_btn.set_can_focus(False)
        self.tts_btn.set_name("tts-btn")
        self.tts_btn.connect("clicked", lambda _: self.handle_command("READ"))
        box.pack_start(self.tts_btn, False, False, 0)

        # Playback speed button (cycles 0.75x -> 2.0x)
        self.speed_btn = Gtk.Button()
        self.speed_btn.set_can_focus(False)
        self.speed_btn.set_name("speed-btn")
        self.speed_btn.connect("clicked", self._cycle_speed)
        self._sync_speed_button()
        box.pack_start(self.speed_btn, False, False, 0)

        # AI cleanup toggle button
        self.ai_btn = Gtk.Button()
        self.ai_btn.set_can_focus(False)
        self.ai_btn.connect("clicked", self._toggle_ai)
        self._sync_ai_button()
        box.pack_start(self.ai_btn, False, False, 0)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        outer.set_can_focus(False)
        outer.pack_start(box, False, False, 0)

        # Thin clickable reading-progress meter (works on both X11 and Wayland)
        self.progress = Gtk.ProgressBar()
        self.progress.set_can_focus(False)
        self.progress.set_fraction(0.0)
        self.progress.set_hexpand(True)
        self.progress.set_size_request(-1, 6)
        self.progress_box = Gtk.EventBox()
        self.progress_box.set_can_focus(False)
        self.progress_box.set_visible_window(False)
        self.progress_box.set_tooltip_text("Reading progress (click to seek)")
        self.progress_box.set_margin_start(12)
        self.progress_box.set_margin_end(12)
        self.progress_box.set_margin_bottom(6)
        self.progress_box.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.progress_box.connect("button-press-event", self._on_progress_press)
        self.progress_box.add(self.progress)
        outer.pack_start(self.progress_box, False, True, 0)

        self.event_box.add(outer)
        self.win.add(self.event_box)

        self.win.show_all()
        GLib.idle_add(self._restore_or_center_pos)
        GLib.idle_add(self._cache_pill_rect)

    def _on_map_event(self, widget, event):
        # Re-apply window manager state hints after mapping so X11 WMs honor them
        self.win.stick()
        self.win.set_keep_above(True)
        self.win.set_skip_taskbar_hint(True)
        self.win.set_skip_pager_hint(True)
        return False

    def _on_progress_press(self, widget, event):
        if event.button != 1:
            return False
        if self._get_state() != "SPEAKING":
            return False
        alloc = widget.get_allocation()
        if alloc.width <= 0:
            return True
        fraction = max(0.0, min(1.0, event.x / float(alloc.width)))
        self._seek_tts(fraction)
        return True

    def _on_window_press(self, widget, event):
        if event.button == 1:
            self.win.begin_move_drag(event.button, int(event.x_root), int(event.y_root), event.time)
            return True
        return False

    def _on_configure(self, widget, event):
        self.last_saved_pos = (event.x, event.y)
        alloc = self.win.get_allocation()
        self.pill_rect = (event.x, event.y, alloc.width, alloc.height)
        return False

    def _cache_pill_rect(self):
        try:
            x, y = self.win.get_position()
            alloc = self.win.get_allocation()
            self.pill_rect = (x, y, alloc.width, alloc.height)
        except Exception:
            pass
        return False

    @staticmethod
    def _pos_on_active_monitor(x, y):
        display = Gdk.Display.get_default()
        if not display:
            return True
        for i in range(display.get_n_monitors()):
            mon = display.get_monitor(i)
            if not mon:
                continue
            g = mon.get_geometry()
            if g.x <= x < g.x + g.width - 20 and g.y <= y < g.y + g.height - 20:
                return True
        return False

    def _restore_or_center_pos(self):
        saved_x, saved_y = self.last_saved_pos
        if saved_x is not None and saved_y is not None and self._pos_on_active_monitor(saved_x, saved_y):
            self.win.move(saved_x, saved_y)
        else:
            if saved_x is not None and saved_y is not None:
                log(f"Saved position ({saved_x}, {saved_y}) is off-screen; recentering.")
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

    @staticmethod
    def _speed_steps():
        return [0.75, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0]

    def _sync_speed_button(self):
        if not hasattr(self, "speed_btn"):
            return
        try:
            speed = float(self.config.get("tts_speed", 1.1))
        except (TypeError, ValueError):
            speed = 1.1
        self.speed_btn.set_label(f"{speed:g}x")
        self.speed_btn.set_tooltip_text("Playback speed (click to change)")

    def _cycle_speed(self, _=None):
        try:
            current = float(self.config.get("tts_speed", 1.1))
        except (TypeError, ValueError):
            current = 1.1

        steps = self._speed_steps()
        nxt = steps[0]
        for step in steps:
            if step > current + 1e-6:
                nxt = step
                break

        self.config["tts_speed"] = nxt
        self._save_config()
        self._sync_speed_button()
        if self._get_state() == "SPEAKING":
            self._set_pill_ui(f"🔊 {nxt:g}x")
        log(f"TTS speed: {nxt:g}x")

    def _set_progress(self, fraction):
        if not HAVE_GTK or not hasattr(self, "progress"):
            return
        fraction = max(0.0, min(1.0, float(fraction)))

        def _update():
            self.progress.set_fraction(fraction)
            return False

        GLib.idle_add(_update)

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
        if self._get_state() == "IDLE":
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

    def _get_state(self):
        with self.state_lock:
            return self.state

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
        self._set_progress(0.0)
        self._set_pill_ui("🔴 Listening...", is_recording=True)

        # Hard cap: never allow the pill to wedge in LISTENING (e.g. if the
        # audio device open blocks or the capture callback stalls).
        watchdog = threading.Timer(MAX_RECORD_SECONDS, self._record_timeout)
        watchdog.daemon = True
        watchdog.start()

        def callback(indata, frames, time, status):
            if self._get_state() == "LISTENING":
                self.audio_frames.append(indata.copy())

        try:
            with sd.InputStream(
                samplerate=self.sample_rate, channels=1, dtype="float32", callback=callback
            ):
                started = time.monotonic()
                while self._get_state() == "LISTENING":
                    if time.monotonic() - started > MAX_RECORD_SECONDS:
                        log("Max recording length reached; transcribing.")
                        self._set_state("TRANSCRIBING")
                        break
                    sd.sleep(50)
        except Exception as e:
            log(f"Microphone capture error: {e}")
            self._set_state("IDLE")
            self._set_pill_ui("❌ Mic Error", revert_to_ready_ms=2500)
            return
        finally:
            watchdog.cancel()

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
            polished = self._clean_with_ai(text)
            if polished:
                log(f"Polished transcript: '{polished}'")
                text = polished

        # Show brief preview on the pill
        preview = (text[:28] + "...") if len(text) > 28 else text
        self._set_pill_ui(f"✓ {preview}", revert_to_ready_ms=2500)
        self._set_state("IDLE")

        self._insert_text(text)
        self._save_config()

    def _record_timeout(self):
        if self._get_state() != "LISTENING":
            return
        log("Recording watchdog fired; forcing transcribe.")
        self._set_state("TRANSCRIBING")
        try:
            sd.stop()
        except Exception:
            pass

    def _insert_text(self, text):
        """Pastes text seamlessly back into the target window."""
        is_wayland = os.environ.get("XDG_SESSION_TYPE") == "wayland"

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
                self._x11_set_clipboard(text)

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

        try:
            subprocess.Popen(
                ["notify-send", "-t", "2000", "-a", "Voice Pill", "Dictated", text],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass

    @staticmethod
    def _x11_set_clipboard(text):
        for attempt in range(3):
            for sel in ("clipboard", "primary"):
                subprocess.run(["xclip", "-selection", sel], input=text.encode(), timeout=2, check=False)
            time.sleep(0.05)
            try:
                check = subprocess.check_output(
                    ["xclip", "-o", "-selection", "clipboard"], timeout=1, stderr=subprocess.DEVNULL, text=True
                )
            except Exception:
                check = ""
            if check == text:
                return True
            log(f"Clipboard verify retry {attempt + 1}/3.")
        return False

    # ---------- TTS Routine ----------

    @staticmethod
    def _split_tts_chunks(text, max_len=180):
        parts = re.split(r'(?<=[.!?])\s+|\n+', text)
        chunks = []
        for part in parts:
            part = part.strip()
            if not part:
                continue
            while len(part) > max_len:
                cut = part.rfind(" ", 0, max_len)
                if cut < max_len // 2:
                    cut = max_len
                chunks.append(part[:cut].strip())
                part = part[cut:].strip()
            if part:
                chunks.append(part)
        return chunks

    def _read_selection(self):
        if not self.tts:
            log("TTS unavailable.")
            return

        text = self._get_primary_selection()
        if not text:
            log("No text selected to read.")
            self._set_pill_ui("⚠️ Select text first", revert_to_ready_ms=2000)
            return

        self._request_read(text)

    def _request_read(self, text, start_chunk=0):
        text = (text or "").strip()
        if not text or not self.tts:
            return False
        chunks = self._split_tts_chunks(text)
        if not chunks:
            return False
        start_chunk = max(0, min(len(chunks) - 1, int(start_chunk)))
        with self.tts_cond:
            self.tts_generation += 1
            self.tts_slot = (chunks, start_chunk)
            self.tts_current_text = text
            self.tts_current_chunks = chunks
            self.tts_cond.notify()
        self._set_state("SPEAKING")
        return True

    def _seek_tts(self, fraction):
        with self.tts_cond:
            text = self.tts_current_text
            chunks = list(self.tts_current_chunks)
        if not text or not chunks:
            return False
        total = max(1, sum(len(c) for c in chunks))
        target_char = fraction * total
        acc = 0
        chosen = 0
        for idx, c in enumerate(chunks):
            if acc + len(c) >= target_char:
                chosen = idx
                break
            acc += len(c)
        else:
            chosen = len(chunks) - 1
        log(f"Progress scrub: seeking to chunk {chosen + 1}/{len(chunks)} ({fraction:.0%}).")
        return self._request_read(text, start_chunk=chosen)

    def _tts_worker(self):
        while True:
            with self.tts_cond:
                while self.tts_slot is None:
                    self.tts_cond.wait()
                item = self.tts_slot
                self.tts_slot = None
                gen = self.tts_generation
            try:
                chunks, start_chunk = item
                self._speak_chunks(chunks, start_chunk, gen)
            except Exception as e:
                log(f"TTS worker error: {e}")
                self._finish_tts(gen)

    def _tts_superseded(self, gen):
        with self.tts_cond:
            return gen != self.tts_generation or self.stop_tts_flag.is_set()

    def _tts_producer(self, chunks, gen, audio_q):
        voice = self.config.get("tts_voice", "af_heart")
        for idx, chunk in enumerate(chunks):
            if self._tts_superseded(gen):
                return
            try:
                speed = float(self.config.get("tts_speed", 1.1))
            except (TypeError, ValueError):
                speed = 1.1
            with self.tts_synth_lock:
                if self._tts_superseded(gen):
                    return
                try:
                    samples, sr = self.tts.create(chunk, voice=voice, speed=speed, lang="en-us")
                except Exception as e:
                    log(f"TTS synth error: {e}")
                    return
            if self._tts_superseded(gen):
                return
            while not self._tts_superseded(gen):
                try:
                    audio_q.put((idx, chunk, samples, sr), timeout=0.2)
                    break
                except queue.Full:
                    continue

    def _speak_chunks(self, chunks, start_chunk, gen):
        self._set_state("SPEAKING")
        with self.tts_cond:
            self.stop_tts_flag.clear()
        self._set_pill_ui("🔊 Reading...")

        total = max(1, sum(len(c) for c in chunks))
        played = sum(len(c) for c in chunks[:start_chunk])
        self._set_progress(played / total)

        active_chunks = chunks[start_chunk:]
        if not active_chunks:
            self._finish_tts(gen)
            return

        audio_q = queue.Queue(maxsize=4)
        producer = threading.Thread(
            target=self._tts_producer, args=(active_chunks, gen, audio_q), daemon=True
        )
        producer.start()

        while True:
            with self.tts_cond:
                superseded = gen != self.tts_generation
                stopped = self.stop_tts_flag.is_set()
            if superseded:
                return
            if stopped:
                break
            try:
                item = audio_q.get(timeout=0.15)
            except queue.Empty:
                if not producer.is_alive() and audio_q.empty():
                    break
                continue

            with self.tts_cond:
                if gen != self.tts_generation:
                    return
            _, chunk, samples, sr = item
            progress_start = played / total
            progress_end = (played + len(chunk)) / total
            try:
                status = self._play_blocking(samples, sr, gen, progress_start, progress_end)
            except Exception as e:
                log(f"TTS playback error: {e}")
                break
            if status == "superseded":
                return
            if status == "stop":
                break
            played += len(chunk)
            self._set_progress(progress_end)

        try:
            while True:
                audio_q.get_nowait()
        except queue.Empty:
            pass
        self._finish_tts(gen)

    def _finish_tts(self, gen):
        with self.tts_cond:
            if gen != self.tts_generation or self.tts_slot is not None:
                return
            self._set_state("IDLE")
        try:
            sd.stop()
        except Exception:
            pass
        self._set_pill_ui("🎙️ Ready")

    def _play_blocking(self, samples, sr, gen, progress_start=0.0, progress_end=1.0):
        duration = max(0.001, len(samples) / float(sr))
        started = time.monotonic()
        sd.play(samples, sr)
        stream = sd.get_stream()
        while stream is not None and stream.active:
            with self.tts_cond:
                if gen != self.tts_generation:
                    sd.stop()
                    return "superseded"
                if self.stop_tts_flag.is_set():
                    sd.stop()
                    return "stop"
            elapsed = min(duration, time.monotonic() - started)
            self._set_progress(
                progress_start + (progress_end - progress_start) * (elapsed / duration)
            )
            sd.sleep(40)
        if stream is not None:
            self._set_progress(progress_end)
        return "done"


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
