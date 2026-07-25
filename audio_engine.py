"""
VALOR AUDIO ENGINE
Handles speech recognition, priority-based TTS audio queuing,
and thread-safe audio interruption synced with GUI callbacks.

Primary path:
- Kokoro local TTS for Valor's standard voice path
- Exact-text WAV cache before generation

Legacy fallback path:
- Proxy/OpenAI streaming/file TTS code is retained, but Kokoro voices route locally
"""
import base64
import hashlib
import io
import os
import queue
import re
import tempfile
import threading
import time
import traceback
from collections import deque
from typing import Optional, Tuple

try:
    import httpx
except Exception:
    httpx = None

import pygame
import speech_recognition as sr

from config import Config

try:
    from kokoro_voice_engine import KokoroVoiceEngine
except Exception:
    KokoroVoiceEngine = None

try:
    import winsound
    HAS_WINSOUND = True
except Exception:
    HAS_WINSOUND = False


class AudioEngine:
    def __init__(self, tts_volume=1.0, on_speak_start=None, on_speak_end=None, diag_callback=None):
        self.tts_volume = self._clamp_tts_volume(tts_volume)
        self.on_speak_start = on_speak_start
        self.on_speak_end = on_speak_end
        self.diag_callback = diag_callback
        self.default_voice = Config.VOICE_ACTOR
        self.default_max_age_sec = float(getattr(Config, "AUDIO_MAX_AGE_SEC", 30.0))
        self.connected_message_max_age_sec = float(getattr(Config, "CONNECTED_AUDIO_MAX_AGE_SEC", 20.0))

        self.ptt_chunking_enabled = bool(getattr(Config, "PTT_TTS_CHUNKING_ENABLED", False))
        self.ptt_chunk_chars = int(getattr(Config, "PTT_TTS_CHUNK_CHARS", 140))
        self.ptt_chunk_max_segments = int(getattr(Config, "PTT_TTS_CHUNK_MAX_SEGMENTS", 4))
        # Chunking should improve perceived latency, not create dead air after
        # short technical phrases like "brake at 32 percent."  Keep the first
        # chunk long enough to buy the proxy prefetch thread time to prepare
        # the continuation, while still chunking longer PTT answers.
        self.ptt_no_chunk_under_chars = int(getattr(Config, "PTT_TTS_NO_CHUNK_UNDER_CHARS", 175))
        self.ptt_first_chunk_min_chars = int(getattr(Config, "PTT_TTS_FIRST_CHUNK_MIN_CHARS", 175))
        self.ptt_first_chunk_max_chars = int(getattr(Config, "PTT_TTS_FIRST_CHUNK_MAX_CHARS", 245))

        self.enable_streaming_tts = bool(getattr(Config, "ENABLE_TTS_STREAMING", True))
        self.stream_response_format = str(getattr(Config, "TTS_STREAM_RESPONSE_FORMAT", "pcm")).lower()
        self.stream_sample_rate = int(getattr(Config, "TTS_STREAM_SAMPLE_RATE", 24000))
        self.stream_channels = int(getattr(Config, "TTS_STREAM_CHANNELS", 1))
        self.stream_segment_ms = int(getattr(Config, "TTS_STREAM_SEGMENT_MS", 180))
        self.stream_http_chunk_bytes = int(getattr(Config, "TTS_STREAM_HTTP_CHUNK_BYTES", 8192))
        self.mixer_buffer = int(getattr(Config, "AUDIO_MIXER_BUFFER", 1024))
        self.http_timeout_sec = float(getattr(Config, "TTS_HTTP_TIMEOUT_SEC", 45.0))
        self.tts_proxy_url = str(getattr(Config, "TTS_PROXY_URL", "") or "").strip()
        self.tts_proxy_timeout_sec = float(getattr(Config, "TTS_PROXY_TIMEOUT_SEC", self.http_timeout_sec))
        self.tts_proxy_auth_header = str(getattr(Config, "TTS_PROXY_AUTH_HEADER", "X-Valor-Session-Key") or "X-Valor-Session-Key")
        # Public release security: no shared proxy token is bundled. main.py
        # injects the Driver Access Key/session key and device identity after
        # bootstrap. Kokoro remains the primary local TTS route.
        self.tts_proxy_token = ""
        self.backend_session_key = ""
        self.backend_device_headers = {}
        self.backend_app_version = str(getattr(Config, "APP_VERSION", "0.1.0-alpha") or "0.1.0-alpha").strip()

        self.audio_ptt_immediate = bool(getattr(Config, "AUDIO_PTT_IMMEDIATE", True))
        self.drop_non_ptt_when_busy = bool(getattr(Config, "AUDIO_DROP_NON_PTT_WHEN_BUSY", True))
        self.drop_busy_queue_depth = int(getattr(Config, "AUDIO_DROP_BUSY_QUEUE_DEPTH", 1))
        self.proxy_connect_timeout_sec = float(getattr(Config, "TTS_PROXY_CONNECT_TIMEOUT_SEC", 3.5))

        # Kokoro Cold Switch / Merge Repair:
        # Keep Valor's queue/playback/cache logic, but route uncached speech
        # through local Kokoro generation before any legacy cloud TTS path.
        self.tts_provider = str(getattr(Config, "TTS_PROVIDER", "kokoro") or "kokoro").strip().lower()
        self.kokoro_enabled = bool(getattr(Config, "KOKORO_ENABLED", True))
        self.kokoro_fallback_to_cloud = bool(getattr(Config, "KOKORO_FALLBACK_TO_CLOUD", False))
        self.kokoro_engine = None
        self._kokoro_engine_lock = threading.RLock()

        self.current_audio_token = 0
        self.audio_interrupt_requested = False
        self.is_speaking = False
        self.data_lock = threading.RLock()
        self.last_spoken_by_key = {}
        self.stream_channel = None
        self.streaming_runtime_ready = False
        self._stream_sound_refs = deque(maxlen=512)
        self.current_audio_category = "idle"
        self.current_audio_text = ""
        self.current_audio_started_at = 0.0
        try:
            self.audio_cache_dir = Config.cache_path("valor_audio_cache")
        except Exception:
            self.audio_cache_dir = os.path.join(tempfile.gettempdir(), "valor_audio_cache")
        try:
            os.makedirs(self.audio_cache_dir, exist_ok=True)
        except Exception:
            self.audio_cache_dir = tempfile.gettempdir()

        # PTT chunking can start speech fast, but sequential chunk generation can
        # create a mid-answer pause. Keep a tiny prefetch registry so later PTT
        # chunks can be requested while the first chunk is already playing.
        self._tts_prefetch_lock = threading.RLock()
        self._tts_prefetch_inflight = {}

        self.audio_available = False
        # Driver-selectable microphone state. None means Windows default input.
        self.selected_mic_device_index = self._coerce_optional_mic_index(getattr(Config, "MICROPHONE_DEVICE_INDEX", None))
        self.selected_mic_device_name = str(getattr(Config, "MICROPHONE_DEVICE_NAME", "") or "").strip()
        self.active_mic_device_index = None
        self.active_mic_device_name = ""
        try:
            try:
                pygame.mixer.quit()
            except Exception:
                pass
            try:
                pygame.mixer.init(
                    frequency=self.stream_sample_rate,
                    size=-16,
                    channels=self.stream_channels,
                    buffer=self.mixer_buffer,
                    allowedchanges=0,
                )
            except TypeError:
                pygame.mixer.init(
                    frequency=self.stream_sample_rate,
                    size=-16,
                    channels=self.stream_channels,
                    buffer=self.mixer_buffer,
                )
            self.stream_channel = pygame.mixer.Channel(0)
            self.audio_available = True
            actual = pygame.mixer.get_init()
            if actual and len(actual) >= 3:
                actual_rate, _actual_size, actual_channels = actual
                self.streaming_runtime_ready = int(actual_rate) == int(self.stream_sample_rate) and int(actual_channels) == int(self.stream_channels)
            else:
                self.streaming_runtime_ready = False
        except Exception as e:
            print(f"Audio init failed: {e}")

        self.mic_available = False
        self.mic = None
        self.mic_error_message = ""
        self.recognizer = sr.Recognizer()
        self.ensure_microphone_available(force=True)

        self.audio_queue = queue.PriorityQueue()
        self.worker_thread = threading.Thread(target=self._audio_worker, daemon=True)
        self.worker_thread.start()

    def _emit_diag(self, event_name, payload=None):
        callback = getattr(self, "diag_callback", None)
        if not callable(callback):
            return
        try:
            callback(str(event_name), payload if isinstance(payload, dict) else {})
        except Exception:
            pass

    def set_backend_auth(self, session_key="", device_headers=None, app_version=""):
        """Inject per-driver backend auth for legacy cloud TTS fallback.

        Standard Valor speech uses local Kokoro. This keeps the retained proxy
        fallback safe without shipping a shared Wix/OpenAI proxy token.
        """
        self.backend_session_key = str(session_key or "").strip()
        self.backend_device_headers = dict(device_headers or {}) if isinstance(device_headers, dict) else {}
        if app_version:
            self.backend_app_version = str(app_version or "").strip()

    def _build_backend_headers(self):
        if not self.backend_session_key:
            raise RuntimeError("driver access key missing for tts proxy")
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-Valor-Session-Key": self.backend_session_key,
            "X-Valor-App-Version": self.backend_app_version or "0.1.0-alpha",
        }
        for key, value in (self.backend_device_headers or {}).items():
            if value not in [None, ""]:
                headers[str(key)] = str(value)
        return headers

    def _coerce_optional_mic_index(self, value):
        try:
            if value in [None, "", "None", "default", "Default", -1]:
                return None
            idx = int(float(value))
            return idx if idx >= 0 else None
        except Exception:
            return None

    def _looks_like_non_driver_mic(self, name):
        """Filter PyAudio endpoints that are not useful driver microphones.

        Windows often exposes output, mapper, loopback, and monitor endpoints in
        the same device table SpeechRecognition uses. Showing all of those makes
        the Valor mic selector look broken even when the driver has one real mic.
        """
        text = str(name or "").strip().lower()
        if not text:
            return True
        bad_terms = (
            "loopback", "stereo mix", "what u hear", "wave out",
            "output", "speaker", "headphones", "hdmi", "display audio",
            "sound mapper", "microsoft sound mapper",
        )
        return any(term in text for term in bad_terms)

    def _mic_group_key(self, name):
        text = self._normalize_mic_label(name)
        # Strip common endpoint/interface decoration so repeated Windows host API
        # variants collapse into one driver-facing choice.
        text = re.sub(r"\([^)]*\)", " ", text)
        text = re.sub(r"\b(input|microphone|mic|array|communications|default)\b", " ", text)
        text = re.sub(r"\b(wasapi|mme|directsound|wdm ks|ks|usb audio|high definition audio device)\b", " ", text)
        text = re.sub(r"[^a-z0-9]+", " ", text).strip()
        return text or self._normalize_mic_label(name)

    def _mic_preference_score(self, row, default_index=None):
        try:
            if default_index is not None and int(row.get("index", -999)) == int(default_index):
                return 1000
        except Exception:
            pass
        name = str(row.get("name") or "").lower()
        host = str(row.get("host_api") or "").lower()
        score = 0
        # Prefer modern Windows shared endpoints over legacy duplicates when all
        # rows have the same friendly device name.
        if "wasapi" in host:
            score += 40
        if "directsound" in host:
            score += 20
        if "mme" in host:
            score += 5
        if "default" in name or "communications" in name:
            score += 15
        # Penalize virtual/aggregate routes unless they are the only matching
        # option. They may still appear if explicitly selected by name.
        if any(term in name for term in ("virtual", "cable", "voicemeeter", "sonar", "broadcast")):
            score -= 25
        try:
            score -= int(row.get("index", 0)) * 0.001
        except Exception:
            pass
        return score

    def list_microphone_devices(self, include_advanced=False):
        """Return clean driver-facing microphone choices.

        Rows use a hidden ``value`` like ``"5: Logitech Mic"`` for selection,
        while ``display`` stays friendly. By default this hides non-input audio
        endpoints and collapses duplicate Windows/PyAudio entries with the same
        effective mic name.
        """
        include_advanced = bool(include_advanced)
        rows = []
        try:
            pyaudio_module = sr.Microphone.get_pyaudio()
            audio = pyaudio_module.PyAudio()
            try:
                default_index = None
                try:
                    default_info = audio.get_default_input_device_info()
                    default_index = int(default_info.get("index"))
                except Exception:
                    default_index = None

                count = int(audio.get_device_count() or 0)
                raw_rows = []
                for i in range(count):
                    try:
                        info = audio.get_device_info_by_index(i) or {}
                    except Exception:
                        continue
                    try:
                        channels = int(info.get("maxInputChannels") or 0)
                    except Exception:
                        channels = 0
                    if channels <= 0:
                        continue
                    label = str(info.get("name") or f"Input {i}").strip() or f"Input {i}"
                    if not include_advanced and self._looks_like_non_driver_mic(label):
                        continue
                    host_name = ""
                    try:
                        host_info = audio.get_host_api_info_by_index(int(info.get("hostApi") or 0)) or {}
                        host_name = str(host_info.get("name") or "").strip()
                    except Exception:
                        host_name = ""
                    row = {
                        "index": int(i),
                        "name": label,
                        "display": label,
                        "value": f"{int(i)}: {label}",
                        "host_api": host_name,
                        "input_channels": channels,
                        "is_default": bool(default_index is not None and int(i) == int(default_index)),
                    }
                    raw_rows.append(row)

                # Collapse duplicate names caused by Windows exposing the same
                # physical mic through several host APIs/endpoints. Keep the
                # default input when possible, otherwise the best host API row.
                grouped = {}
                for row in raw_rows:
                    key = self._mic_group_key(row.get("name"))
                    current = grouped.get(key)
                    if current is None or self._mic_preference_score(row, default_index) > self._mic_preference_score(current, default_index):
                        grouped[key] = row

                rows = sorted(
                    grouped.values(),
                    key=lambda r: (not bool(r.get("is_default")), str(r.get("display") or "").lower(), int(r.get("index", 9999))),
                )

                # If duplicate friendly labels survive, expose just enough detail
                # to let the driver pick without showing the full noisy index list.
                seen = {}
                for row in rows:
                    display = str(row.get("display") or row.get("name") or "").strip()
                    seen[display.lower()] = seen.get(display.lower(), 0) + 1
                for row in rows:
                    display = str(row.get("display") or row.get("name") or "").strip()
                    suffix = []
                    if row.get("is_default"):
                        suffix.append("Default")
                    if seen.get(display.lower(), 0) > 1 and row.get("host_api"):
                        suffix.append(str(row.get("host_api")))
                    row["display"] = display + (f" ({' / '.join(suffix)})" if suffix else "")

            finally:
                try:
                    audio.terminate()
                except Exception:
                    pass
        except Exception:
            rows = []

        # Conservative fallback for systems where PyAudio device-info probing is
        # blocked. This preserves old behavior instead of leaving the selector
        # empty.
        if not rows:
            try:
                names = sr.Microphone.list_microphone_names() or []
            except Exception:
                names = []
            for i, name in enumerate(names):
                label = str(name or f"Input {i}").strip() or f"Input {i}"
                if not include_advanced and self._looks_like_non_driver_mic(label):
                    continue
                rows.append({"index": i, "name": label, "display": label, "value": f"{i}: {label}"})

        return rows

    def _normalize_mic_label(self, value):
        """Normalize PyAudio/SpeechRecognition device labels for stable matching.

        Windows can reorder input devices after controller/headset/virtual audio
        changes. A saved device like ``5: Real Mic`` is only safe if the current
        device at index 5 still looks like ``Real Mic``.
        """
        try:
            text = str(value or "").strip().lower()
            text = re.sub(r"^\s*\d+\s*:\s*", "", text)
            text = re.sub(r"\s+", " ", text)
            return text
        except Exception:
            return ""

    def _mic_label_matches(self, wanted, candidate):
        wanted = self._normalize_mic_label(wanted)
        candidate = self._normalize_mic_label(candidate)
        if not wanted or not candidate:
            return False
        if wanted == candidate:
            return True
        # Allow modest label decoration differences, for example Windows adding
        # endpoint/interface text around the same physical microphone name.
        if wanted in candidate or candidate in wanted:
            return True
        wanted_compact = re.sub(r"[^a-z0-9]+", "", wanted)
        candidate_compact = re.sub(r"[^a-z0-9]+", "", candidate)
        if wanted_compact and candidate_compact:
            return wanted_compact == candidate_compact or wanted_compact in candidate_compact or candidate_compact in wanted_compact
        return False

    def _find_microphone_row_by_index(self, devices, idx):
        try:
            wanted_idx = int(idx)
        except Exception:
            return None
        for d in devices or []:
            try:
                if int(d.get("index", -1)) == wanted_idx:
                    return d
            except Exception:
                continue
        return None

    def _find_microphone_row_by_name(self, devices, wanted_name):
        wanted = str(wanted_name or "").strip()
        if not wanted:
            return None
        for d in devices or []:
            if self._mic_label_matches(wanted, d.get("name")) or self._mic_label_matches(wanted, d.get("display")):
                return d
        return None

    def _resolve_microphone_index(self):
        devices = self.list_microphone_devices()
        idx = self._coerce_optional_mic_index(getattr(self, "selected_mic_device_index", None))
        wanted_name = str(getattr(self, "selected_mic_device_name", "") or "").strip()

        # Critical stale-device guard: when we saved both an index and a name
        # from the UI (for example "5: Logitech Mic"), never trust the index
        # unless the current device at that index still matches the saved name.
        # Windows/PyAudio can reorder input indexes after controllers, webcams,
        # virtual cables, or headsets connect/disconnect.
        if wanted_name:
            indexed_row = self._find_microphone_row_by_index(devices, idx) if idx is not None else None
            if indexed_row and (self._mic_label_matches(wanted_name, indexed_row.get("name")) or self._mic_label_matches(wanted_name, indexed_row.get("display"))):
                return int(indexed_row.get("index"))

            named_row = self._find_microphone_row_by_name(devices, wanted_name)
            if named_row is not None:
                try:
                    resolved_idx = int(named_row.get("index"))
                    if indexed_row is not None and resolved_idx != idx:
                        self._emit_diag("mic_selection_index_repaired", {
                            "saved_index": idx,
                            "saved_name": wanted_name,
                            "current_index_name": str(indexed_row.get("name") or ""),
                            "resolved_index": resolved_idx,
                            "resolved_name": str(named_row.get("name") or ""),
                        })
                    return resolved_idx
                except Exception:
                    pass

            if indexed_row is not None:
                self._emit_diag("mic_selection_index_mismatch", {
                    "saved_index": idx,
                    "saved_name": wanted_name,
                    "current_index_name": str(indexed_row.get("name") or ""),
                    "fallback": "windows_default",
                })
            return None

        # Legacy/index-only selection. No saved name exists to validate against,
        # so preserve the old behavior for users/configs that intentionally store
        # only a numeric PyAudio index.
        if idx is not None and self._find_microphone_row_by_index(devices, idx) is not None:
            return idx
        return None

    def current_microphone_label(self):
        if self.mic_available and self.active_mic_device_name:
            return self.active_mic_device_name
        idx = self._coerce_optional_mic_index(getattr(self, "selected_mic_device_index", None))
        if idx is not None:
            return f"Device {idx}"
        wanted = str(getattr(self, "selected_mic_device_name", "") or "").strip()
        if wanted:
            return wanted
        return "Windows Default Input"

    def set_microphone_device(self, device_ref=None):
        """Select a mic by index/display/name. Returns (ok, message)."""
        raw = str(device_ref if device_ref is not None else "default").strip()
        if not raw or raw.lower() in {"default", "windows default", "windows default input", "none"}:
            self.selected_mic_device_index = None
            self.selected_mic_device_name = ""
        else:
            m = re.match(r"^\s*(\d+)\s*:", raw)
            if m:
                self.selected_mic_device_index = int(m.group(1))
                self.selected_mic_device_name = raw.split(":", 1)[1].strip()
            else:
                try:
                    self.selected_mic_device_index = int(float(raw))
                    self.selected_mic_device_name = ""
                except Exception:
                    self.selected_mic_device_index = None
                    self.selected_mic_device_name = raw
        ok = self.ensure_microphone_available(force=True)
        label = self.current_microphone_label()
        if ok:
            return True, f"Microphone set to {label}."
        return False, self.mic_status_message()

    def microphone_selection_state(self):
        devices = self.list_microphone_devices()
        selected = self.current_microphone_label()
        if self.active_mic_device_index is not None and self.active_mic_device_name:
            row = self._find_microphone_row_by_index(devices, self.active_mic_device_index)
            if row is None:
                row = self._find_microphone_row_by_name(devices, self.active_mic_device_name)
            selected = str(row.get("display") or row.get("name") or selected) if row else f"{self.active_mic_device_index}: {self.active_mic_device_name}"
        elif self.selected_mic_device_index is None and not self.selected_mic_device_name:
            selected = "Windows Default Input"
        else:
            row = self._find_microphone_row_by_name(devices, self.selected_mic_device_name)
            if row is not None:
                selected = str(row.get("display") or row.get("name") or selected)
        return {
            "devices": devices,
            "selected": selected,
            "active_index": self.active_mic_device_index,
            "active_name": self.active_mic_device_name,
            "available": bool(self.mic_available),
            "status": self.mic_status_message(),
        }

    def test_microphone_device(self):
        ok = self.ensure_microphone_available(force=True)
        if ok:
            return True, f"Microphone ready: {self.current_microphone_label()}."
        return False, self.mic_status_message()

    def _mark_mic_unavailable(self, reason=""):
        """Put the microphone path into a fail-open state.

        Windows can temporarily point the default input at a disconnected
        controller/headset. That must never stop Valor from connecting,
        reading telemetry, showing overlays, or using non-STT features.
        """
        msg = str(reason or "Windows default input device is unavailable.").strip()
        self.mic_available = False
        self.mic = None
        self.mic_error_message = msg
        try:
            self._emit_diag("mic_unavailable", {"reason": msg})
        except Exception:
            pass
        return False

    def ensure_microphone_available(self, force=False):
        """Best-effort microphone probe. Returns False instead of raising."""
        if self.mic_available and self.mic is not None and not force:
            return True
        try:
            idx = self._resolve_microphone_index()
            self.mic = sr.Microphone(device_index=idx) if idx is not None else sr.Microphone()
            self.mic_available = True
            self.mic_error_message = ""
            self.active_mic_device_index = idx
            if idx is not None:
                try:
                    names = sr.Microphone.list_microphone_names() or []
                    self.active_mic_device_name = str(names[idx] or f"Input {idx}").strip()
                except Exception:
                    self.active_mic_device_name = f"Input {idx}"
            else:
                self.active_mic_device_name = "Windows Default Input"
            try:
                self._emit_diag("mic_available", {"device_index": idx, "device_name": self.active_mic_device_name})
            except Exception:
                pass
            return True
        except Exception as e:
            print(f"Mic init failed: {e}")
            self.active_mic_device_index = None
            self.active_mic_device_name = ""
            return self._mark_mic_unavailable(f"{type(e).__name__}: {e}")

    def mic_status_message(self):
        if self.mic_available:
            return f"Armed — {self.current_microphone_label()}"
        detail = str(getattr(self, "mic_error_message", "") or "").strip()
        selected = self.current_microphone_label()
        if detail:
            return f"Unavailable — {selected} ({detail})"
        return f"Unavailable — {selected}"

    def _clamp_tts_volume(self, value):
        """Return a safe Valor voice volume in the 0.0-1.0 range."""
        try:
            volume = float(value)
        except Exception:
            volume = float(getattr(Config, "TTS_VOLUME", 1.0))
        try:
            min_v = float(getattr(Config, "TTS_VOLUME_MIN", 0.0))
            max_v = float(getattr(Config, "TTS_VOLUME_MAX", 1.0))
        except Exception:
            min_v, max_v = 0.0, 1.0
        if max_v < min_v:
            min_v, max_v = max_v, min_v
        return max(min_v, min(max_v, volume))

    def set_tts_volume(self, value):
        """Set Valor TTS playback volume without interrupting active speech."""
        volume = self._clamp_tts_volume(value)
        with self.data_lock:
            self.tts_volume = volume
        if self.audio_available:
            try:
                pygame.mixer.music.set_volume(volume)
            except Exception:
                pass
            try:
                if self.stream_channel:
                    self.stream_channel.set_volume(volume)
            except Exception:
                pass
        return volume

    def get_tts_volume(self):
        with self.data_lock:
            return self._clamp_tts_volume(self.tts_volume)


    def _normalized_category(self, category):
        return str(category or "general").strip().lower()

    def _is_noncritical_busy_drop_category(self, category):
        cat = self._normalized_category(category)
        return cat in {"general", "system", "coaching", "lap_coaching"}

    def _is_coaching_audio_category(self, category):
        return self._normalized_category(category) in {"coaching", "lap_coaching"}

    def _queue_depth(self):
        try:
            return int(self.audio_queue.qsize())
        except Exception:
            return 0

    def _should_drop_new_item(self, category):
        if not self.drop_non_ptt_when_busy:
            return False
        cat = self._normalized_category(category)
        if not self._is_noncritical_busy_drop_category(cat):
            return False
        try:
            with self.data_lock:
                speaking = bool(self.is_speaking)
                current_cat = self._normalized_category(self.current_audio_category)
            queue_depth = self._queue_depth()
            if self._is_coaching_audio_category(cat):
                # Coaching is the core product loop. Routine racecraft/flavor/system
                # audio may finish naturally, but it should not make an approaching
                # corner cue or lap-coaching packet disappear just because the radio
                # was busy for a non-critical line. Still respect PTT, spotter, flags,
                # and active coaching so safety and explicit driver requests stay first.
                if speaking:
                    if current_cat in {"racecraft", "flavor", "general", "system"}:
                        return False
                    return current_cat != "idle"
                return queue_depth >= max(3, self.drop_busy_queue_depth + 2)
            if speaking and current_cat != "idle":
                return True
            return queue_depth >= max(1, self.drop_busy_queue_depth)
        except Exception:
            return False

    def _begin_playback_state(self, text, category):
        with self.data_lock:
            self.is_speaking = True
            self.current_audio_category = self._normalized_category(category)
            self.current_audio_text = str(text or "")
            self.current_audio_started_at = time.time()
        if self.on_speak_start:
            self.on_speak_start()

    def _end_playback_state(self):
        with self.data_lock:
            self.is_speaking = False
            self.audio_interrupt_requested = False
            self.current_audio_category = "idle"
            self.current_audio_text = ""
            self.current_audio_started_at = 0.0

    def _play_music_bytes(self, audio_bytes, mime_type, token, category="general", route="proxy", cache_key=None):
        if not self.audio_available or not audio_bytes:
            return False

        mime_lower = str(mime_type or "").lower()
        namehint = "audio.wav" if ("wav" in mime_lower or "wave" in mime_lower) else ("audio.mp3" if ("mpeg" in mime_lower or "mp3" in mime_lower) else "audio.bin")
        bio = io.BytesIO(audio_bytes)
        temp_name = None
        loaded = False

        try:
            try:
                pygame.mixer.music.load(bio, namehint)
                loaded = True
            except TypeError:
                pygame.mixer.music.load(bio)
                loaded = True
            except Exception:
                loaded = False

            if not loaded:
                suffix = ".wav" if ("wav" in mime_lower or "wave" in mime_lower) else (".mp3" if ("mpeg" in mime_lower or "mp3" in mime_lower) else ".bin")
                temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
                temp_file.write(audio_bytes)
                temp_file.close()
                temp_name = temp_file.name
                pygame.mixer.music.load(temp_name)

            pygame.mixer.music.set_volume(self.tts_volume)
            pygame.mixer.music.play()
            self._emit_diag("tts_playback_start", {"route": route, "category": str(category or "general"), "cache_key": cache_key})

            while pygame.mixer.music.get_busy():
                if self._should_interrupt(token):
                    self._stop_all_playback()
                    break
                time.sleep(0.01)

            try:
                pygame.mixer.music.unload()
            except Exception:
                pass
            return True
        finally:
            if temp_name:
                try:
                    os.remove(temp_name)
                except Exception:
                    pass

    def set_default_voice(self, voice_actor):
        if voice_actor:
            self.default_voice = voice_actor

    def play_beep(self, beep_type):
        """Play a short local UI cue.

        This is intentionally separate from TTS so lightweight Film Room alerts
        do not enter the radio/voice queue. Keep this method small and best-effort:
        a failed beep should never block coaching, PTT, spotting, or Film Room.
        """
        if not HAS_WINSOUND:
            return
        try:
            kind = str(beep_type or "").strip().lower()
            if kind == "start":
                winsound.Beep(800, 100)
            elif kind == "stop":
                winsound.Beep(600, 100)
            elif kind == "error":
                winsound.Beep(300, 250)
            elif kind in {"insight", "film_insight", "coaching_eyes", "ding"}:
                # Film Room Coaching Eyes cue: short, light, and non-verbal.
                # Two quick ascending tones are easier to notice than a single
                # system beep, but still stay well under the length of a radio call.
                winsound.Beep(880, 45)
                winsound.Beep(1320, 55)
        except Exception:
            return

    def adjust_for_noise(self):
        if not self.ensure_microphone_available(force=False):
            return False
        try:
            with self.mic as source:
                self.recognizer.adjust_for_ambient_noise(source, duration=1)
                self.recognizer.pause_threshold = 1.0
                self.recognizer.non_speaking_duration = 0.6
                self.recognizer.phrase_threshold = 0.25
            return True
        except Exception as e:
            print(f"Mic calibration failed: {e}")
            return self._mark_mic_unavailable(f"{type(e).__name__}: {e}")

    def listen(self, timeout=4, phrase_time_limit=18):
        if not self.ensure_microphone_available(force=False):
            return None
        try:
            with self.mic as source:
                return self.recognizer.listen(source, timeout=timeout, phrase_time_limit=phrase_time_limit)
        except sr.WaitTimeoutError:
            return None
        except Exception as e:
            print(f"Mic listen failed: {e}")
            self._mark_mic_unavailable(f"{type(e).__name__}: {e}")
            return None

    def transcribe(self, audio_data):
        try:
            import array as _array
            silence_frames = int(audio_data.sample_rate * 0.30)
            silence_bytes = (_array.array("h", [0] * silence_frames)).tobytes()
            padded = sr.AudioData(
                audio_data.frame_data + silence_bytes,
                audio_data.sample_rate,
                audio_data.sample_width,
            )
            return self.recognizer.recognize_google(padded)
        except sr.WaitTimeoutError:
            return None
        except Exception as e:
            print(f"Transcription error: {e}")
            return None

    def _stop_all_playback(self):
        if not self.audio_available:
            return
        try:
            if pygame.mixer.music.get_busy():
                pygame.mixer.music.stop()
        except Exception:
            pass
        try:
            pygame.mixer.music.unload()
        except Exception:
            pass
        try:
            if self.stream_channel:
                self.stream_channel.stop()
        except Exception:
            pass
        self._stream_sound_refs.clear()

    def interrupt(self, flush_queue=True):
        with self.data_lock:
            self.audio_interrupt_requested = True
            self.current_audio_token += 1
            self.is_speaking = False

        self._stop_all_playback()

        if flush_queue:
            while True:
                try:
                    self.audio_queue.get_nowait()
                    self.audio_queue.task_done()
                except queue.Empty:
                    break
                except Exception:
                    break

    def _should_interrupt(self, token):
        with self.data_lock:
            return self.audio_interrupt_requested or token < self.current_audio_token

    def _is_item_stale(self, created_at, max_age_sec):
        if max_age_sec is None:
            return False
        try:
            return (time.time() - float(created_at)) > float(max_age_sec)
        except Exception:
            return False

    def _split_text_for_latency(self, text, max_chars=140, max_segments=4, min_first_chars=None, max_first_chars=None):
        clean = re.sub(r"\s+", " ", str(text or "")).strip()
        if not clean:
            return []
        if len(clean) <= max_chars:
            return [clean]

        sentence_bits = [s.strip() for s in re.split(r'(?<=[.!?])\s+', clean) if s.strip()]
        if len(sentence_bits) <= 1:
            sentence_bits = [s.strip() for s in re.split(r'(?<=[,;:])\s+', clean) if s.strip()] or [clean]

        chunks = []
        current = ""
        for bit in sentence_bits:
            if not current:
                current = bit
                continue
            candidate = f"{current} {bit}".strip()
            if len(candidate) <= max_chars:
                current = candidate
            else:
                chunks.append(current)
                current = bit
        if current:
            chunks.append(current)

        normalized = []
        for chunk in chunks:
            if len(chunk) <= max_chars:
                normalized.append(chunk)
                continue
            words = chunk.split()
            buf = ""
            for word in words:
                candidate = f"{buf} {word}".strip()
                if buf and len(candidate) > max_chars:
                    normalized.append(buf)
                    buf = word
                else:
                    buf = candidate
            if buf:
                normalized.append(buf)

        # Avoid the exact failure mode Daniel heard: a tiny first chunk ends
        # after the brake-percent sentence, then Valor waits for the next proxy
        # TTS file.  Widen only the first chunk; later chunks can stay short.
        try:
            min_first = int(min_first_chars or 0)
            max_first = int(max_first_chars or 0)
        except Exception:
            min_first, max_first = 0, 0
        if min_first > 0 and len(normalized) > 1 and len(normalized[0]) < min_first:
            if max_first <= 0:
                max_first = max(min_first, int(max_chars) * 3)
            merged_first = normalized[0]
            consumed = 1
            while consumed < len(normalized) and len(merged_first) < min_first:
                candidate = f"{merged_first} {normalized[consumed]}".strip()
                if len(candidate) > max_first and len(merged_first) >= max(1, int(max_chars)):
                    break
                merged_first = candidate
                consumed += 1
            normalized = [merged_first] + normalized[consumed:]

        if len(normalized) > max_segments:
            head = normalized[: max_segments - 1]
            tail = " ".join(normalized[max_segments - 1:]).strip()
            normalized = head + ([tail] if tail else [])

        return [chunk for chunk in normalized if chunk]

    def _spoken_lap_time(self, minutes_text: str, sec_text: str) -> str:
        minutes = int(minutes_text)
        if "." in sec_text:
            sec_whole_text, frac = sec_text.split(".", 1)
        else:
            sec_whole_text, frac = sec_text, ""
        seconds_whole = int(sec_whole_text)
        frac = re.sub(r"[^0-9]", "", frac)

        if seconds_whole == 0 and (not frac or set(frac) == {"0"}):
            return f"{minutes} minute{'s' if minutes != 1 else ''} flat"

        pieces = [f"{minutes} minute{'s' if minutes != 1 else ''}"]
        if frac:
            pieces.append(f"{seconds_whole} point {' '.join(list(frac))} seconds")
        else:
            pieces.append(f"{seconds_whole} second{'s' if seconds_whole != 1 else ''}")
        return " ".join(pieces)

    def _spoken_clock_datetime(self, month_text, day_text, hour_text, minute_text):
        try:
            months = [
                "January", "February", "March", "April", "May", "June",
                "July", "August", "September", "October", "November", "December"
            ]
            m = int(month_text)
            d = int(day_text)
            h = int(hour_text)
            mn = int(minute_text)
            if not (1 <= m <= 12 and 1 <= d <= 31 and 0 <= h <= 23 and 0 <= mn <= 59):
                return f"{month_text}/{day_text} {hour_text}:{minute_text}"
            ampm = "AM" if h < 12 else "PM"
            hh = h % 12 or 12
            return f"{months[m-1]} {d} at {hh}:{mn:02d} {ampm}"
        except Exception:
            return f"{month_text}/{day_text} {hour_text}:{minute_text}"

    def _spoken_decimal_seconds(self, value_text):
        try:
            value = float(value_text)
            if value < 1.0:
                return f"{value:.2f} seconds"
            return f"{value:.2f} seconds"
        except Exception:
            return f"{value_text} seconds"

    def _prepare_tts_text(self, text):
        prepared = re.sub(r"\s+", " ", str(text or "")).strip()
        if not prepared:
            return prepared

        # Kokoro is much more literal than the cloud voices. These are audio-only
        # cleanup rules: they do not change the AI answer, PTT route, coaching
        # state, Film Room, overlays, or telemetry. They only make the final
        # spoken string breathe like a race-radio call.
        prepared = prepared.replace(";", ". ")
        prepared = re.sub(r"\b(\d{1,2})/(\d{1,2})\s+(\d{1,2}):(\d{2})\b", lambda m: self._spoken_clock_datetime(m.group(1), m.group(2), m.group(3), m.group(4)), prepared)
        prepared = re.sub(r"\b([0-9]+\.[0-9]{1,3})\s*s\b", lambda m: self._spoken_decimal_seconds(m.group(1)), prepared, flags=re.IGNORECASE)
        prepared = re.sub(r"\b([0-9]+)\s*s\b", r"\1 seconds", prepared, flags=re.IGNORECASE)

        # Numbered lists read badly as raw symbols. Make the first few obvious.
        list_words = {"1": "First", "2": "Second", "3": "Third", "4": "Fourth", "5": "Fifth"}
        prepared = re.sub(r"(?:(?<=\s)|^)([1-5])\)\s*", lambda m: f"{list_words.get(m.group(1), m.group(1))}, ", prepared)

        # Common Valor turn-guide run-ons. The road helper already tries to
        # build the right order: brake, trail/release, gear, throttle/exit.
        # This makes those clauses speak as clauses instead of one breath.
        prepared = re.sub(r"\bthen release smoothly\s+use gear\s+(\d+)\b", r"then release smoothly. Gear \1", prepared, flags=re.IGNORECASE)
        prepared = re.sub(r"\brelease smoothly\s+use gear\s+(\d+)\b", r"release smoothly. Gear \1", prepared, flags=re.IGNORECASE)
        prepared = re.sub(r"\buse gear\s+(\d+)\b", r"Gear \1", prepared, flags=re.IGNORECASE)
        prepared = re.sub(r"\bgear\s+(\d+)\s+carry\b", r"Gear \1. Carry", prepared, flags=re.IGNORECASE)
        prepared = re.sub(r"\bminimum\s+build toward\b", "minimum. Build toward", prepared, flags=re.IGNORECASE)
        prepared = re.sub(r"\bminimum\s+and build toward\b", "minimum, and build toward", prepared, flags=re.IGNORECASE)
        prepared = re.sub(r"\bexit\.\s*Ask\b", "exit. Ask", prepared, flags=re.IGNORECASE)
        prepared = re.sub(r"\bmph\b", "miles per hour", prepared, flags=re.IGNORECASE)

        # Better pause after labels like "Baseline guide for Turn 1:".
        prepared = re.sub(r"\b(Baseline guide for Turn\s+\w+)\s*:\s*", r"\1. ", prepared, flags=re.IGNORECASE)
        prepared = re.sub(r"\b(Turn\s+\w+)\s*:\s*", r"\1. ", prepared, flags=re.IGNORECASE)

        # Lap times like 1:40.123 should be read as a lap time, not clock time.
        prepared = re.sub(
            r'(?<!\d)(\d{1,2}):([0-5]\d(?:\.\d{1,3})?)(?!\d)',
            lambda m: self._spoken_lap_time(m.group(1), m.group(2)),
            prepared,
        )

        prepared = re.sub(r"\s+", " ", prepared).strip()
        # Give Kokoro a final stop when a generated line forgets punctuation.
        if prepared and prepared[-1] not in ".!?":
            prepared += "."
        return prepared

    def _enqueue_item(self, priority, created_at, text, token, client, voice_actor, max_age_sec, category, cache_key):
        self.audio_queue.put((priority, created_at, text, token, client, voice_actor, max_age_sec, category, cache_key))

    def _auto_tts_cache_key(self, category, voice_actor, prepared_text):
        """Stable exact-text audio cache key.

        The key is based on final spoken text. Valor still thinks fresh every
        time; this only avoids regenerating identical audio.
        """
        try:
            cat = self._normalized_category(category)
            provider = str(getattr(Config, "TTS_PROVIDER", "kokoro") or "kokoro").strip().lower()
            model = str(getattr(Config, "VOICE_MODEL", "local") or "local").strip()
            version = str(getattr(Config, "TTS_CACHE_VERSION", "kokoro_audio_route_1b") or "kokoro_audio_route_1b").strip()
            speed = str(getattr(Config, "KOKORO_SPEED", "1.0") or "1.0").strip()
            digest = hashlib.sha1(
                f"{version}|{provider}|{model}|{voice_actor}|{speed}|{cat}|{prepared_text}".encode("utf-8", errors="ignore")
            ).hexdigest()[:28]
            return f"auto_{cat}_{digest}"
        except Exception:
            return None

    def _prefetch_proxy_tts_cache(self, text, voice_actor, cache_key, token, created_at, max_age_sec, category="general", part_index=0):
        if not cache_key or not self._tts_proxy_available():
            return
        try:
            if self._cached_audio_exists(voice_actor, cache_key):
                return
        except Exception:
            pass

        with self._tts_prefetch_lock:
            if cache_key in self._tts_prefetch_inflight:
                return
            done = threading.Event()
            self._tts_prefetch_inflight[cache_key] = done

        def _worker():
            try:
                if self._should_interrupt(token) or self._is_item_stale(created_at, max_age_sec):
                    return
                # This writes to the normal Valor audio cache. Playback will use
                # the cached bytes if ready by the time the audio worker reaches
                # this chunk. If it is not ready yet, normal playback still works.
                self._request_proxy_tts_audio(text, voice_actor, cache_key=cache_key)
                self._emit_diag(
                    "tts_prefetch_ready",
                    {
                        "route": "proxy_prefetch",
                        "category": str(category or "general"),
                        "part_index": int(part_index),
                        "cache_key": cache_key,
                    },
                )
            except Exception as e:
                self._emit_diag(
                    "tts_prefetch_error",
                    {
                        "route": "proxy_prefetch",
                        "category": str(category or "general"),
                        "part_index": int(part_index),
                        "cache_key": cache_key,
                        "error": str(e),
                    },
                )
            finally:
                try:
                    done.set()
                except Exception:
                    pass
                with self._tts_prefetch_lock:
                    self._tts_prefetch_inflight.pop(cache_key, None)

        try:
            threading.Thread(target=_worker, daemon=True, name=f"ValorTTSPrefetch-{part_index}").start()
        except Exception:
            with self._tts_prefetch_lock:
                self._tts_prefetch_inflight.pop(cache_key, None)

    def speak(
        self,
        text,
        client,
        priority=3,
        interrupt_current=False,
        flush=False,
        voice_actor=None,
        dedupe_key=None,
        min_gap_sec=0.0,
        interrupt=None,
        max_age_sec=None,
        chunk_for_latency=True,
        chunk_chars=None,
        max_chunks=None,
        category="general",
        cache_key=None,
        immediate=False,
    ):
        if not text:
            return

        if interrupt is not None:
            interrupt_current = bool(interrupt)

        if dedupe_key and min_gap_sec > 0:
            now = time.time()
            last_time = self.last_spoken_by_key.get(dedupe_key, 0.0)
            if now - last_time < min_gap_sec:
                return
            self.last_spoken_by_key[dedupe_key] = now

        if interrupt_current:
            self.interrupt(flush_queue=flush)

        with self.data_lock:
            token = self.current_audio_token

        chosen_voice = voice_actor or self.default_voice or Config.VOICE_ACTOR
        if self._kokoro_should_handle(chosen_voice):
            chosen_voice = self._normalize_kokoro_voice_actor(chosen_voice)
        explicit_max_age = max_age_sec is not None
        if max_age_sec is None:
            max_age_sec = self.connected_message_max_age_sec if "connected" in str(text).lower() else self.default_max_age_sec

        prepared_text = self._prepare_tts_text(text)
        if not cache_key:
            cache_key = self._auto_tts_cache_key(category, chosen_voice, prepared_text)

        if self._should_drop_new_item(category):
            self._emit_diag(
                "tts_dropped_busy",
                {
                    "text": prepared_text,
                    "voice": chosen_voice,
                    "priority": float(priority),
                    "category": str(category or "general"),
                },
            )
            return

        if immediate and self.audio_ptt_immediate and self._normalized_category(category) == "ptt":
            created_at = time.time()
            self._run_tts_item(
                text=prepared_text,
                token=token,
                client=client,
                voice_actor=chosen_voice,
                created_at=created_at,
                max_age_sec=max_age_sec,
                category=str(category or "general"),
                cache_key=cache_key,
            )
            return

        local_streaming_ready = bool(
            client
            and self.enable_streaming_tts
            and self.audio_available
            and self.streaming_runtime_ready
            and self.stream_response_format == "pcm"
            and not self._tts_proxy_available()
        )
        use_chunking = bool(
            chunk_for_latency
            and self.ptt_chunking_enabled
            and not local_streaming_ready
        )
        if use_chunking:
            chunk_chars = int(chunk_chars or self.ptt_chunk_chars)
            max_chunks = int(max_chunks or self.ptt_chunk_max_segments)
            if self._normalized_category(category) == "ptt" and len(prepared_text) <= int(getattr(self, "ptt_no_chunk_under_chars", 175) or 175):
                # Short PTT answers do not need chunking; a one-shot request avoids
                # a mid-sentence boundary with almost no practical latency penalty.
                parts = [prepared_text]
            else:
                min_first = int(getattr(self, "ptt_first_chunk_min_chars", 175) or 175) if self._normalized_category(category) == "ptt" else None
                max_first = int(getattr(self, "ptt_first_chunk_max_chars", 245) or 245) if self._normalized_category(category) == "ptt" else None
                parts = self._split_text_for_latency(
                    prepared_text,
                    max_chars=chunk_chars,
                    max_segments=max_chunks,
                    min_first_chars=min_first,
                    max_first_chars=max_first,
                )
            if len(parts) > 1 and not explicit_max_age:
                max_age_sec = max(float(max_age_sec), 45.0)
            if len(parts) > 1 and not cache_key and self._normalized_category(category) == "ptt":
                cache_key = self._auto_tts_cache_key(category, chosen_voice, prepared_text)
        else:
            parts = [prepared_text]
            if not explicit_max_age:
                max_age_sec = max(float(max_age_sec), 20.0 if priority <= 1 else float(max_age_sec))

        # For proxy-backed PTT chunking, prefetch later chunks now. The audio
        # worker still owns playback order, so wording/order cannot change. This
        # only removes the dead-air gap between chunk one and the continuation.
        if use_chunking and len(parts) > 1 and self._normalized_category(category) == "ptt" and self._tts_proxy_available():
            for pre_idx, pre_part in enumerate(parts[1:], start=1):
                if not pre_part:
                    continue
                pre_cache_key = f"{cache_key}:part{pre_idx}" if cache_key else None
                if pre_cache_key:
                    self._prefetch_proxy_tts_cache(
                        pre_part,
                        chosen_voice,
                        pre_cache_key,
                        token,
                        time.time(),
                        max_age_sec,
                        category=str(category or "general"),
                        part_index=pre_idx,
                    )

        for idx, part in enumerate(parts):
            if not part:
                continue
            prio = float(priority) + (idx * 0.001)
            created_at = time.time()
            part_cache_key = None
            if cache_key:
                part_cache_key = f"{cache_key}:part{idx}" if len(parts) > 1 else str(cache_key)
            self._enqueue_item(prio, created_at, part, token, client, chosen_voice, max_age_sec, str(category or "general"), part_cache_key)
            self._emit_diag(
                "tts_enqueued",
                {
                    "text": part,
                    "voice": chosen_voice,
                    "priority": prio,
                    "route": "pending",
                    "part_index": idx,
                    "category": str(category or "general"),
                    "cache_key": part_cache_key,
                },
            )

    def _tts_debug_log(self, message):
        try:
            base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
            folder = os.path.join(base, "Valor Sim Racing", "Valor")
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, "valor_tts_route_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
        except Exception:
            pass

    def _normalize_kokoro_voice_actor(self, voice_actor):
        try:
            engine = self._get_kokoro_engine()
            normalizer = getattr(engine, "normalize_voice", None)
            if callable(normalizer):
                return normalizer(voice_actor)
        except Exception:
            pass
        raw = str(voice_actor or "").strip().lower()
        if re.match(r"^[ab][fm]_[a-z0-9_]+$", raw):
            return raw
        probe = raw.replace("_", " ").replace("|", " ").replace("-", " ")
        aliases = {
            "eric": "am_eric", "liam": "am_liam", "michael": "am_michael", "fenrir": "am_fenrir",
            "river": "af_river", "alloy": "af_alloy", "aoede": "af_aoede", "aeode": "af_aoede", "heart": "af_heart",
            "cedar": "am_eric", "onyx": "am_michael", "echo": "am_eric", "nova": "af_river",
            "shimmer": "af_heart", "sage": "am_liam", "verse": "am_fenrir", "marin": "af_river",
            "coral": "af_aoede", "fable": "am_liam", "ballad": "af_heart", "ash": "am_eric",
        }
        for key, val in aliases.items():
            if key in probe.split() or probe.startswith(key + " ") or (key in probe and len(key) >= 5):
                return val
        default = str(getattr(Config, "VOICE_ACTOR", "am_eric") or "am_eric").strip().lower()
        return default if re.match(r"^[ab][fm]_[a-z0-9_]+$", default) else "am_eric"

    def _is_kokoro_voice(self, voice_actor):
        text = str(voice_actor or "").strip().lower()
        return bool(re.match(r"^[ab][fm]_[a-z0-9_]+$", text))

    def _kokoro_should_handle(self, voice_actor):
        if not bool(getattr(self, "kokoro_enabled", True)):
            return False
        provider = str(getattr(self, "tts_provider", "kokoro") or "kokoro").strip().lower()
        return provider == "kokoro" or self._is_kokoro_voice(voice_actor)

    def _get_kokoro_engine(self):
        if KokoroVoiceEngine is None:
            raise RuntimeError("kokoro_voice_engine import failed")
        with self._kokoro_engine_lock:
            if self.kokoro_engine is None:
                self.kokoro_engine = KokoroVoiceEngine(Config, diag_callback=self._emit_diag)
            return self.kokoro_engine

    def _request_kokoro_tts_audio(self, text, voice_actor, cache_key=None):
        voice_actor = self._normalize_kokoro_voice_actor(voice_actor)
        cached_audio = self._load_cached_audio(voice_actor, cache_key) if cache_key else None
        if cached_audio:
            try:
                path = self._audio_cache_path(voice_actor, cache_key)
                if path:
                    os.utime(path, None)
            except Exception:
                pass
            return cached_audio, "audio/wav", True

        engine = self._get_kokoro_engine()
        self._tts_debug_log(f"kokoro_generate_start voice={voice_actor!r} chars={len(str(text or ''))} cache_key={cache_key!r}")
        audio_bytes = engine.generate_wav_bytes(text=text, voice=voice_actor)
        self._tts_debug_log(f"kokoro_generate_ok voice={voice_actor!r} bytes={len(audio_bytes or b'')} cache_key={cache_key!r}")
        if cache_key and audio_bytes:
            self._save_cached_audio(voice_actor, cache_key, audio_bytes)
        return audio_bytes, "audio/wav", False

    def _play_kokoro_file_tts(self, text, voice_actor, token, created_at, max_age_sec, cache_key=None, category="general"):
        if not self.audio_available:
            return False

        audio_bytes, mime_type, from_cache = self._request_kokoro_tts_audio(text, voice_actor, cache_key=cache_key)

        if self._should_interrupt(token):
            return True
        if self._is_item_stale(created_at, max_age_sec):
            return True

        return self._play_music_bytes(
            audio_bytes,
            mime_type,
            token,
            category=category,
            route="kokoro_cache" if from_cache else "kokoro",
            cache_key=cache_key,
        )

    def _tts_proxy_available(self):
        return bool(self.tts_proxy_url and self.tts_proxy_token and httpx is not None)


    def _audio_cache_path(self, voice_actor, cache_key):
        if not cache_key:
            return None
        raw_key = f"{voice_actor}|{cache_key}".encode("utf-8", errors="ignore")
        digest = hashlib.sha1(raw_key).hexdigest()
        return os.path.join(self.audio_cache_dir, f"{digest}.wav")

    def _cached_audio_exists(self, voice_actor, cache_key):
        path = self._audio_cache_path(voice_actor, cache_key)
        return bool(path and os.path.exists(path))

    def _load_cached_audio(self, voice_actor, cache_key):
        path = self._audio_cache_path(voice_actor, cache_key)
        if not path or not os.path.exists(path):
            return None
        try:
            with open(path, "rb") as f:
                return f.read()
        except Exception:
            return None

    def _save_cached_audio(self, voice_actor, cache_key, audio_bytes):
        path = self._audio_cache_path(voice_actor, cache_key)
        if not path or not audio_bytes:
            return
        try:
            with open(path, "wb") as f:
                f.write(audio_bytes)
        except Exception:
            pass
    
    def _request_proxy_tts_audio(self, text, voice_actor, cache_key=None):
        cached_audio = self._load_cached_audio(voice_actor, cache_key) if cache_key else None
        if cached_audio:
            return cached_audio, "audio/wav", True

        if httpx is None:
            raise RuntimeError("httpx not available for proxy TTS")
        if not self.tts_proxy_url:
            raise RuntimeError("tts proxy URL missing")
        headers = self._build_backend_headers()
        payload = {
            "model": Config.VOICE_MODEL,
            "voice": voice_actor,
            "input": text,
            "response_format": "wav",
        }

        timeout = httpx.Timeout(self.tts_proxy_timeout_sec, connect=self.proxy_connect_timeout_sec)
        last_err = None
        for attempt in range(2):
            try:
                with httpx.Client(timeout=timeout) as session:
                    response = session.post(self.tts_proxy_url, headers=headers, json=payload)
                    response.raise_for_status()
                    parsed = response.json()
                if not isinstance(parsed, dict) or not parsed.get("ok", False):
                    raise RuntimeError((parsed or {}).get("error", "tts proxy rejected request") if isinstance(parsed, dict) else "tts proxy rejected request")
                audio_b64 = parsed.get("audio_base64")
                if not audio_b64:
                    raise RuntimeError("tts proxy response missing audio")
                mime_type = str(parsed.get("mime_type") or "audio/mpeg")
                audio_bytes = base64.b64decode(audio_b64)
                if cache_key and audio_bytes:
                    self._save_cached_audio(voice_actor, cache_key, audio_bytes)
                return audio_bytes, mime_type, False
            except Exception as e:
                last_err = e
                if attempt == 0:
                    time.sleep(0.12)
                    continue
                raise last_err

    def _play_proxy_file_tts(self, text, voice_actor, token, created_at, max_age_sec, cache_key=None, category="general"):
        if not self.audio_available:
            return False

        audio_bytes, mime_type, from_cache = self._request_proxy_tts_audio(text, voice_actor, cache_key=cache_key)

        if self._should_interrupt(token):
            return True
        if self._is_item_stale(created_at, max_age_sec):
            return True

        return self._play_music_bytes(
            audio_bytes,
            mime_type,
            token,
            category=category,
            route="proxy_cache" if from_cache else "proxy",
            cache_key=cache_key,
        )

    def _extract_client_connection(self, client) -> Tuple[Optional[str], str, Optional[str], Optional[str]]:
        api_key = getattr(client, "api_key", None) or os.getenv("OPENAI_API_KEY")
        base_url = getattr(client, "base_url", None) or "https://api.openai.com/v1/"
        organization = getattr(client, "organization", None)
        project = getattr(client, "project", None)

        try:
            base_url = str(base_url)
        except Exception:
            base_url = "https://api.openai.com/v1/"

        if not base_url.endswith("/"):
            base_url += "/"
        if not base_url.rstrip("/").endswith("/v1"):
            if "/v1/" not in base_url and not base_url.endswith("/v1/"):
                base_url = base_url.rstrip("/") + "/v1/"

        return api_key, base_url, organization, project

    def _stream_tts_bytes(self, client, text, voice_actor):
        if httpx is None:
            raise RuntimeError("httpx not available for streaming TTS")

        api_key, base_url, organization, project = self._extract_client_connection(client)
        if not api_key:
            raise RuntimeError("missing OpenAI API key for streaming TTS")

        endpoint = base_url.rstrip("/") + "/audio/speech"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/octet-stream",
            "Content-Type": "application/json",
        }
        if organization:
            headers["OpenAI-Organization"] = str(organization)
        if project:
            headers["OpenAI-Project"] = str(project)

        payload = {
            "model": Config.VOICE_MODEL,
            "voice": voice_actor,
            "input": text,
            "response_format": self.stream_response_format,
        }

        timeout = httpx.Timeout(self.http_timeout_sec, connect=10.0)
        with httpx.Client(timeout=timeout) as session:
            with session.stream("POST", endpoint, headers=headers, json=payload) as response:
                response.raise_for_status()
                for chunk in response.iter_bytes(chunk_size=self.stream_http_chunk_bytes):
                    if chunk:
                        yield chunk

    def _queue_pcm_segment(self, segment: bytes, token) -> bool:
        if not self.audio_available or not self.stream_channel or not segment:
            return False

        frame_bytes = 2 * max(1, self.stream_channels)
        seg_len = len(segment) - (len(segment) % frame_bytes)
        if seg_len <= 0:
            return False
        segment = segment[:seg_len]

        try:
            sound = pygame.mixer.Sound(buffer=segment)
            sound.set_volume(self.tts_volume)
        except Exception:
            return False

        self._stream_sound_refs.append(sound)
        while True:
            if self._should_interrupt(token):
                return False
            try:
                if not self.stream_channel.get_busy():
                    self.stream_channel.play(sound)
                    return True
                queued = self.stream_channel.get_queue()
                if queued is None:
                    self.stream_channel.queue(sound)
                    return True
            except Exception:
                try:
                    self.stream_channel.play(sound)
                    return True
                except Exception:
                    return False
            time.sleep(0.002)

    def _wait_for_stream_channel(self, token):
        if not self.audio_available or not self.stream_channel:
            return
        while True:
            if self._should_interrupt(token):
                self._stop_all_playback()
                return
            try:
                queued = self.stream_channel.get_queue()
                busy = self.stream_channel.get_busy()
                if not busy and queued is None:
                    self._stream_sound_refs.clear()
                    return
            except Exception:
                self._stream_sound_refs.clear()
                return
            time.sleep(0.01)

    def _play_streamed_tts(self, text, client, voice_actor, token) -> bool:
        if not self.enable_streaming_tts or not self.audio_available or not self.streaming_runtime_ready:
            return False
        if self.stream_response_format != "pcm":
            return False

        bytes_per_sample = 2
        bytes_per_second = self.stream_sample_rate * max(1, self.stream_channels) * bytes_per_sample
        target_segment_bytes = max(4096, int(bytes_per_second * (self.stream_segment_ms / 1000.0)))

        if len(text) > 250:
            target_segment_bytes = max(target_segment_bytes * 3, 24576)
            initial_buffer_bytes = max(target_segment_bytes * 3, 49152)
        else:
            initial_buffer_bytes = max(target_segment_bytes * 2, 8192)
        frame_bytes = bytes_per_sample * max(1, self.stream_channels)

        pcm_buffer = bytearray()
        received_any = False
        header_checked = False
        started_playback = False

        for chunk in self._stream_tts_bytes(client, text, voice_actor):
            if self._should_interrupt(token):
                self._stop_all_playback()
                return True

            if not header_checked:
                header_checked = True
                if chunk[:4] in {b"RIFF", b"OggS", b"fLaC", b"ID3"}:
                    self._stop_all_playback()
                    self._stream_sound_refs.clear()
                    return False

            pcm_buffer.extend(chunk)
            received_any = True

            if not started_playback and len(pcm_buffer) < initial_buffer_bytes:
                continue

            while len(pcm_buffer) >= target_segment_bytes:
                take = target_segment_bytes - (target_segment_bytes % frame_bytes)
                segment = bytes(pcm_buffer[:take])
                del pcm_buffer[:take]
                if not self._queue_pcm_segment(segment, token):
                    self._stop_all_playback()
                    self._stream_sound_refs.clear()
                    return True
                if not started_playback:
                    self._emit_diag("tts_playback_start", {"route": "stream"})
                started_playback = True

        if not received_any:
            return False

        if pcm_buffer:
            final_len = len(pcm_buffer) - (len(pcm_buffer) % frame_bytes)
            if final_len > 0:
                final_segment = bytes(pcm_buffer[:final_len])
                if not self._queue_pcm_segment(final_segment, token):
                    self._stop_all_playback()
                    self._stream_sound_refs.clear()
                    return True
                if not started_playback:
                    self._emit_diag("tts_playback_start", {"route": "stream"})
                    started_playback = True

        self._wait_for_stream_channel(token)
        return True

    def _play_fallback_file_tts(self, text, client, voice_actor, token, created_at, max_age_sec, category="general"):
        response = client.audio.speech.create(
            model=Config.VOICE_MODEL,
            voice=voice_actor,
            input=text,
        )

        if self._should_interrupt(token):
            return

        if self._is_item_stale(created_at, max_age_sec):
            return

        temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3")
        response.stream_to_file(temp_file.name)
        temp_file.close()

        try:
            if self.audio_available:
                with self.data_lock:
                    is_valid = token >= self.current_audio_token and not self._is_item_stale(created_at, max_age_sec)
                    if is_valid:
                        self.audio_interrupt_requested = False

                if is_valid:
                    pygame.mixer.music.load(temp_file.name)
                    pygame.mixer.music.set_volume(self.tts_volume)
                    pygame.mixer.music.play()
                    self._emit_diag("tts_playback_start", {"route": "fallback", "category": str(category or "general")})

                    while pygame.mixer.music.get_busy():
                        if self._should_interrupt(token):
                            self._stop_all_playback()
                            break
                        time.sleep(0.03)

                    try:
                        pygame.mixer.music.unload()
                    except Exception:
                        pass
        finally:
            try:
                os.remove(temp_file.name)
            except Exception:
                pass


    def _run_tts_item(self, text, token, client, voice_actor, created_at, max_age_sec, category="general", cache_key=None):
        if token < self.current_audio_token:
            return False
        if self._is_item_stale(created_at, max_age_sec):
            return False

        with self.data_lock:
            if token < self.current_audio_token:
                return False
            self.audio_interrupt_requested = False

        proxy_ready = self._tts_proxy_available()
        cache_ready = bool(cache_key and self._cached_audio_exists(voice_actor, cache_key))
        kokoro_ready = self._kokoro_should_handle(voice_actor)
        if kokoro_ready:
            voice_actor = self._normalize_kokoro_voice_actor(voice_actor)
        self._tts_debug_log(f"tts_item route_check voice={voice_actor!r} kokoro_ready={kokoro_ready} cache_ready={cache_ready} proxy_ready={proxy_ready} category={category!r} cache_key={cache_key!r}")

        # Kokoro cold switch: uncached speech must not silently die just because
        # no OpenAI client/proxy is present. If Kokoro owns the route, it is a
        # valid generation path by itself.
        if not client and not proxy_ready and not cache_ready and not kokoro_ready and "connected" not in str(text).lower():
            return False

        self._begin_playback_state(text, category)
        try:
            played = False

            # Cache first. Existing AppData cached WAVs remain playable even if
            # generation is temporarily broken.
            if cache_ready:
                try:
                    played = self._play_proxy_file_tts(
                        text,
                        voice_actor,
                        token,
                        created_at,
                        max_age_sec,
                        cache_key=cache_key,
                        category=category,
                    )
                except Exception as cache_err:
                    self._emit_diag("tts_route_error", {"route": "cache", "error": str(cache_err), "category": str(category or "general")})
                    played = False

            # Primary route for the Kokoro build. This is the missing merge path:
            # cache miss -> local Kokoro generation -> save WAV -> play.
            if not played and kokoro_ready:
                try:
                    played = self._play_kokoro_file_tts(
                        text,
                        voice_actor,
                        token,
                        created_at,
                        max_age_sec,
                        cache_key=cache_key,
                        category=category,
                    )
                except Exception as kokoro_err:
                    tb = traceback.format_exc()
                    self._emit_diag("tts_route_error", {"route": "kokoro", "error": str(kokoro_err), "category": str(category or "general")})
                    self._tts_debug_log(f"kokoro_generate_failed voice={voice_actor!r} error={kokoro_err!r} text={str(text or '')[:240]!r}\n{tb}")
                    print(f"Kokoro TTS failed: {kokoro_err}")
                    played = False
                    if not bool(getattr(self, "kokoro_fallback_to_cloud", False)):
                        return False

            # Legacy cloud paths are retained for non-Kokoro builds or explicit
            # fallback, but Kokoro voices should not normally go here.
            if not played and proxy_ready:
                try:
                    played = self._play_proxy_file_tts(
                        text,
                        voice_actor,
                        token,
                        created_at,
                        max_age_sec,
                        cache_key=cache_key,
                        category=category,
                    )
                except Exception as proxy_err:
                    self._emit_diag("tts_route_error", {"route": "proxy", "error": str(proxy_err), "category": str(category or "general")})
                    print(f"Proxy TTS fallback engaged: {proxy_err}")
                    played = False

            if not played and client and self.enable_streaming_tts:
                try:
                    played = self._play_streamed_tts(text, client, voice_actor, token)
                except Exception as stream_err:
                    self._emit_diag("tts_route_error", {"route": "stream", "error": str(stream_err), "category": str(category or "general")})
                    print(f"Streaming TTS fallback engaged: {stream_err}")
                    played = False

            if not played and client and not self._should_interrupt(token):
                self._play_fallback_file_tts(text, client, voice_actor, token, created_at, max_age_sec, category=category)

            return True
        finally:
            self._end_playback_state()

    def _audio_worker(self):
        while True:
            item_pulled = False
            try:
                priority, created_at, text, token, client, voice_actor, max_age_sec, category, cache_key = self.audio_queue.get()
                item_pulled = True

                with self.data_lock:
                    if token < self.current_audio_token:
                        continue
                    self.audio_interrupt_requested = False

                self._run_tts_item(
                    text=text,
                    token=token,
                    client=client,
                    voice_actor=voice_actor,
                    created_at=created_at,
                    max_age_sec=max_age_sec,
                    category=category,
                    cache_key=cache_key,
                )

            except Exception as e:
                print(f"Audio worker error: {e}")
                self._end_playback_state()
                if self.on_speak_end:
                    self.on_speak_end()
            finally:
                if item_pulled:
                    try:
                        self.audio_queue.task_done()
                    except Exception:
                        pass
                if self.audio_queue.empty() and self.on_speak_end:
                    try:
                        self.on_speak_end()
                    except Exception:
                        pass