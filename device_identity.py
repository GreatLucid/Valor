# device_identity.py
"""
VALOR DEVICE IDENTITY

Creates and stores a stable local Valor device ID in the user's writable AppData
runtime folder. The raw device ID never leaves the machine. Wix receives only a
SHA-256 fingerprint plus a friendly device label.

Scope guard:
- No telemetry access
- No baseline/data update access
- No overlay/audio/PTT behavior changes
- Used only to enrich the bootstrap request headers
"""

# UPDATER_PATCH_BUILD_DEVICE_U4_FINAL_2026_05_13

import hashlib
import json
import os
import platform
import socket
import time
import uuid


class ValorDeviceIdentity:
    def __init__(self, config):
        self.config = config
        self.file_name = str(getattr(config, "DEVICE_ID_FILE", "valor_device.json") or "valor_device.json")
        self.file_path = self._resolve_path()
        self.device_id = self._load_or_create_device_id()

    def _resolve_path(self):
        try:
            runtime_path = getattr(self.config, "runtime_path", None)
            if callable(runtime_path):
                return runtime_path(self.file_name)
        except Exception:
            pass

        try:
            base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
            fallback_dir = os.path.join(base, "Valor Sim Racing", "Valor")
            os.makedirs(fallback_dir, exist_ok=True)
            return os.path.join(fallback_dir, self.file_name)
        except Exception:
            return os.path.abspath(self.file_name)

    def _load_json(self):
        try:
            if os.path.exists(self.file_path):
                with open(self.file_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                return raw if isinstance(raw, dict) else {}
        except Exception:
            pass
        return {}

    def _save_json(self, data):
        try:
            folder = os.path.dirname(os.path.abspath(self.file_path))
            os.makedirs(folder, exist_ok=True)
            with open(self.file_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            return True
        except Exception:
            return False

    def _load_or_create_device_id(self):
        data = self._load_json()
        existing = str(data.get("device_id") or "").strip()

        if existing and len(existing) >= 16:
            return existing

        new_id = str(uuid.uuid4())
        payload = {
            "device_id": new_id,
            "created_at": time.time(),
            "version": 1,
        }
        self._save_json(payload)
        return new_id

    def fingerprint(self):
        raw = str(self.device_id or "").strip() or "unknown-valor-device"
        return hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()

    def label(self):
        try:
            host = socket.gethostname() or "Windows PC"
        except Exception:
            host = "Windows PC"

        try:
            system = platform.system() or "Windows"
            release = platform.release() or ""
            machine = platform.machine() or ""
        except Exception:
            system, release, machine = "Windows", "", ""

        bits = [str(host).strip()]
        os_bits = " ".join([str(system).strip(), str(release).strip(), str(machine).strip()]).strip()
        if os_bits:
            bits.append(os_bits)

        label = " / ".join([b for b in bits if b])
        return label[:160] if label else "Unknown device"

    def app_version(self):
        return str(getattr(self.config, "APP_VERSION", "0.1.0-alpha") or "0.1.0-alpha").strip()

    def headers(self):
        return {
            "X-Valor-Device-Fingerprint": self.fingerprint(),
            "X-Valor-Device-Label": self.label(),
            "X-Valor-App-Version": self.app_version(),
        }
