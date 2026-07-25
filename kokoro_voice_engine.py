"""
VALOR KOKORO VOICE ENGINE
Local Kokoro-ONNX TTS bridge for Valor.

Contract:
- generate_wav_bytes(text, voice) -> bytes containing mono 16-bit WAV audio
- no telemetry/PTT/coaching/UI side effects
- lazy-loads Kokoro so cached lines never pay model startup cost
"""
from __future__ import annotations

import io
import os
import sys
import threading
import traceback
import wave
from typing import Optional

import numpy as np


class KokoroVoiceEngine:
    def __init__(self, config, diag_callback=None):
        self.config = config
        self.diag_callback = diag_callback
        self._lock = threading.RLock()
        self._kokoro = None
        self._model_path = None
        self._voices_path = None
        self._sample_rate = int(getattr(config, "KOKORO_SAMPLE_RATE", 24000) or 24000)
        self._speed = float(getattr(config, "KOKORO_SPEED", 1.0) or 1.0)
        self._lang = str(getattr(config, "KOKORO_LANG", "en-us") or "en-us").strip()
        self._threads = int(getattr(config, "KOKORO_CPU_THREADS", 2) or 2)
        self._threads = max(1, min(4, self._threads))
        self._apply_thread_caps()
        self._configure_espeak_runtime()

    def _emit(self, event, payload=None):
        cb = self.diag_callback
        if callable(cb):
            try:
                cb(str(event), payload if isinstance(payload, dict) else {})
            except Exception:
                pass

    def _debug_log(self, message):
        """Write frozen Kokoro diagnostics to Valor's AppData folder."""
        try:
            import time as _time
            base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
            folder = os.path.join(base, "Valor Sim Racing", "Valor")
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, "valor_tts_route_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{_time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
        except Exception:
            pass

    def _safe_path_add(self, path):
        try:
            path = os.path.abspath(str(path or ""))
            if not path or not os.path.exists(path):
                return False
            current = os.environ.get("PATH", "")
            parts = current.split(os.pathsep) if current else []
            if path not in parts:
                os.environ["PATH"] = path + os.pathsep + current
            return True
        except Exception:
            return False

    def _configure_espeak_runtime(self):
        """Make eSpeak-NG/phonemizer resources visible inside PyInstaller.

        Kokoro-ONNX can rely on a phonemizer/eSpeak loader before ONNX
        inference. Source runs may find this through the developer Python or
        system PATH, while the frozen app must find the bundled package files.
        """
        try:
            for root in self._candidate_roots():
                self._safe_path_add(root)
                self._safe_path_add(os.path.join(root, "espeakng_loader"))
                self._safe_path_add(os.path.join(root, "espeakng_loader", "espeak-ng"))
                self._safe_path_add(os.path.join(root, "espeak-ng"))
                self._safe_path_add(os.path.join(root, "bin"))

            try:
                import espeakng_loader  # type: ignore
                info = {"module_file": getattr(espeakng_loader, "__file__", None)}
                try:
                    get_library_path = getattr(espeakng_loader, "get_library_path", None)
                    if callable(get_library_path):
                        lib_path = get_library_path()
                        info["library_path"] = lib_path
                        if lib_path:
                            self._safe_path_add(os.path.dirname(os.path.abspath(lib_path)))
                            os.environ.setdefault("PHONEMIZER_ESPEAK_LIBRARY", str(lib_path))
                            os.environ.setdefault("ESPEAK_LIBRARY", str(lib_path))
                            os.environ.setdefault("ESPEAKNG_LIBRARY", str(lib_path))
                except Exception:
                    info["get_library_path_error"] = traceback.format_exc()

                try:
                    make_available = getattr(espeakng_loader, "make_library_available", None)
                    if callable(make_available):
                        make_available()
                        info["make_library_available"] = "ok"
                except Exception:
                    info["make_library_available_error"] = traceback.format_exc()

                try:
                    load_library = getattr(espeakng_loader, "load_library", None)
                    if callable(load_library):
                        load_library()
                        info["load_library"] = "ok"
                except Exception:
                    info["load_library_error"] = traceback.format_exc()

                self._debug_log(f"espeak_runtime_configured {info!r}")
            except Exception:
                self._debug_log("espeak_runtime_import_failed\n" + traceback.format_exc())
        except Exception:
            self._debug_log("espeak_runtime_configure_outer_failed\n" + traceback.format_exc())

    def _diagnostic_snapshot(self):
        try:
            roots = self._candidate_roots()
            hits = []
            for root in roots:
                try:
                    for name in ("espeakng_loader", "phonemizer", "misaki", "kokoro_onnx", "models"):
                        p = os.path.join(root, name)
                        if os.path.exists(p):
                            hits.append(p)
                except Exception:
                    pass
            return {
                "cwd": os.getcwd(),
                "executable": sys.executable,
                "frozen": bool(getattr(sys, "frozen", False)),
                "meipass": getattr(sys, "_MEIPASS", None),
                "module_file": __file__,
                "roots": roots,
                "model": self._model_path,
                "voices": self._voices_path,
                "path_hits": hits[:50],
                "PATH_head": os.environ.get("PATH", "").split(os.pathsep)[:16],
                "PHONEMIZER_ESPEAK_LIBRARY": os.environ.get("PHONEMIZER_ESPEAK_LIBRARY"),
                "ESPEAK_LIBRARY": os.environ.get("ESPEAK_LIBRARY"),
                "ESPEAKNG_LIBRARY": os.environ.get("ESPEAKNG_LIBRARY"),
            }
        except Exception as e:
            return {"snapshot_error": repr(e)}

    def _apply_thread_caps(self):
        # Set before onnxruntime is imported by the lazy loader. This keeps Kokoro
        # from grabbing too many CPU threads while iRacing is running.
        for key in (
            "OMP_NUM_THREADS",
            "OPENBLAS_NUM_THREADS",
            "MKL_NUM_THREADS",
            "NUMEXPR_NUM_THREADS",
            "VECLIB_MAXIMUM_THREADS",
        ):
            os.environ.setdefault(key, str(self._threads))

    def normalize_voice(self, voice):
        """Return a Kokoro voice id no matter what the UI/config sends.

        This is deliberately defensive because the UI may pass a driver-facing
        label such as "Eric - clean / direct", an old OpenAI id such as
        "cedar", or a real Kokoro id such as "am_eric". Kokoro only accepts
        ids like am_eric/af_heart, so never let a display label kill uncached
        speech.
        """
        raw = str(voice or "").strip()
        low = raw.lower().strip()
        valid = {
            "am_eric", "am_liam", "am_michael", "am_fenrir",
            "af_river", "af_alloy", "af_aoede", "af_heart",
        }
        if low in valid:
            return low
        aliases = {
            "eric": "am_eric",
            "liam": "am_liam",
            "michael": "am_michael",
            "fenrir": "am_fenrir",
            "river": "af_river",
            "alloy": "af_alloy",
            "aoede": "af_aoede",
            "aeode": "af_aoede",
            "heart": "af_heart",
            # Legacy/OpenAI ids should not break the Kokoro route. Use the
            # Valor default instead of passing invalid ids into kokoro.create().
            "cedar": "am_eric",
            "onyx": "am_michael",
            "echo": "am_eric",
            "nova": "af_river",
            "shimmer": "af_heart",
            "sage": "am_liam",
            "verse": "am_fenrir",
            "marin": "af_river",
            "coral": "af_aoede",
            "fable": "am_liam",
            "ballad": "af_heart",
            "ash": "am_eric",
        }
        # Match either the whole label or a readable label with personality text.
        probe = low.replace("_", " ").replace("|", " ").replace("-", " ")
        for key, val in aliases.items():
            if key in probe.split() or probe.startswith(key + " ") or (key in probe and len(key) >= 5):
                return val
        default = str(getattr(self.config, "VOICE_ACTOR", "am_eric") or "am_eric").strip().lower()
        return default if default in valid else "am_eric"

    def _candidate_roots(self):
        roots = []
        try:
            if hasattr(sys, "_MEIPASS"):
                roots.append(getattr(sys, "_MEIPASS"))
        except Exception:
            pass
        try:
            roots.append(os.path.dirname(os.path.abspath(sys.executable)))
        except Exception:
            pass
        try:
            roots.append(os.path.dirname(os.path.abspath(__file__)))
        except Exception:
            pass
        try:
            roots.append(os.getcwd())
        except Exception:
            pass
        out = []
        for root in roots:
            if root and root not in out:
                out.append(root)
        return out

    def _resolve_path(self, configured, filename):
        candidates = []
        configured = str(configured or "").strip()
        if configured:
            if os.path.isabs(configured):
                candidates.append(configured)
            else:
                for root in self._candidate_roots():
                    candidates.append(os.path.join(root, configured))
        for root in self._candidate_roots():
            candidates.append(os.path.join(root, "models", "kokoro", filename))
            candidates.append(os.path.join(root, "_internal", "models", "kokoro", filename))
        # Typical installed onedir root is ...\Valor and PyInstaller internals are ...\Valor\_internal.
        # Typical frozen module __file__ root may already be ...\_internal.
        for path in candidates:
            try:
                if path and os.path.exists(path):
                    return os.path.abspath(path)
            except Exception:
                pass
        return os.path.abspath(candidates[0]) if candidates else filename

    def _resolve_assets(self):
        model_config = getattr(self.config, "KOKORO_MODEL_PATH", "models/kokoro/kokoro-v1.0.onnx")
        voices_config = getattr(self.config, "KOKORO_VOICES_PATH", "models/kokoro/voices-v1.0.bin")
        model_path = self._resolve_path(model_config, "kokoro-v1.0.onnx")
        voices_path = self._resolve_path(voices_config, "voices-v1.0.bin")
        if not os.path.exists(model_path):
            raise FileNotFoundError(f"Kokoro model file not found: {model_path}")
        if not os.path.exists(voices_path):
            raise FileNotFoundError(f"Kokoro voices file not found: {voices_path}")
        self._model_path = model_path
        self._voices_path = voices_path
        return model_path, voices_path

    def _load(self):
        if self._kokoro is not None:
            return self._kokoro
        with self._lock:
            if self._kokoro is not None:
                return self._kokoro
            model_path, voices_path = self._resolve_assets()
            self._debug_log(f"kokoro_load_start model={model_path!r} voices={voices_path!r} snapshot={self._diagnostic_snapshot()!r}")
            try:
                from kokoro_onnx import Kokoro
            except Exception:
                self._debug_log("kokoro_import_failed\n" + traceback.format_exc() + f"\nsnapshot={self._diagnostic_snapshot()!r}")
                raise
            try:
                self._kokoro = Kokoro(model_path, voices_path)
            except Exception:
                self._debug_log("kokoro_init_failed\n" + traceback.format_exc() + f"\nsnapshot={self._diagnostic_snapshot()!r}")
                raise
            self._debug_log("kokoro_load_ok")
            self._emit("kokoro_loaded", {"model": model_path, "voices": voices_path})
            return self._kokoro

    def _to_wav_bytes(self, samples, sample_rate):
        arr = np.asarray(samples)
        if arr.ndim > 1:
            try:
                arr = arr[:, 0]
            except Exception:
                arr = arr.reshape(-1)
        if arr.dtype != np.int16:
            arr = arr.astype(np.float32, copy=False)
            arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
            arr = np.clip(arr, -1.0, 1.0)
            arr = (arr * 32767.0).astype(np.int16)
        bio = io.BytesIO()
        with wave.open(bio, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(int(sample_rate or self._sample_rate or 24000))
            wf.writeframes(arr.tobytes())
        return bio.getvalue()

    def generate_wav_bytes(self, text, voice: Optional[str] = None):
        text = str(text or "").strip()
        if not text:
            return b""
        chosen_voice = self.normalize_voice(voice or getattr(self.config, "VOICE_ACTOR", "am_eric") or "am_eric")
        speed = max(0.65, min(1.35, float(getattr(self.config, "KOKORO_SPEED", self._speed) or self._speed)))
        lang = str(getattr(self.config, "KOKORO_LANG", self._lang) or self._lang).strip()

        kokoro = self._load()
        try:
            with self._lock:
                # kokoro-onnx create API returns (samples, sample_rate).
                samples, sample_rate = kokoro.create(text, voice=chosen_voice, speed=speed, lang=lang)
        except Exception:
            self._debug_log(
                "kokoro_create_failed\n"
                + traceback.format_exc()
                + f"\nvoice={chosen_voice!r} speed={speed!r} lang={lang!r} text={text[:240]!r}"
                + f"\nsnapshot={self._diagnostic_snapshot()!r}"
            )
            raise
        try:
            wav = self._to_wav_bytes(samples, sample_rate)
        except Exception:
            self._debug_log("kokoro_wav_convert_failed\n" + traceback.format_exc() + f"\nsnapshot={self._diagnostic_snapshot()!r}")
            raise
        self._emit("kokoro_generated", {"voice": chosen_voice, "chars": len(text), "bytes": len(wav)})
        return wav
