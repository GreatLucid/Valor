# input_engine.py
"""
VALOR INPUT ENGINE — wheel/controller PTT path.

Pass 16F: input backend self-healing + throttled physical polling.

Why this exists:
- The driver observed that rebinding the wheel PTT button can stop steering/FFB
  skipping. That points to device enumeration or a stale input backend state,
  not raw Valor feature load.
- The prior WinMM/pygame binder was still allowed to re-enumerate devices during
  normal PTT polling. Re-enumerating wheel devices while iRacing and G HUB are
  also using them can cause visible input hitches.
- This version keeps the working WinMM button backend, ignores axes, locks
  onto the cached device during driving, throttles direct physical device reads,
  and performs controlled startup/periodic soft resets. This copies the practical
  effect of rebinding without making the driver rebind mid-session.

Public contract used by main.py/gui.py:
- PTTInputEngine(config)
- bind_next_button(timeout)
- is_ptt_pressed()
- describe_status()
- describe_binding()
- list_devices()
"""
from __future__ import annotations

import ctypes
import json
import os
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


# ---------------- Windows WinMM joystick support ----------------
# No third-party dependency. This is Windows' legacy joystick API. It often sees
# wheel/button-box buttons that pygame/SDL misses.
_WINMM_AVAILABLE = False
try:
    from ctypes import wintypes

    _winmm = ctypes.windll.winmm
    _WINMM_AVAILABLE = True
except Exception:  # pragma: no cover - non-Windows or inaccessible winmm
    wintypes = None
    _winmm = None
    _WINMM_AVAILABLE = False


if _WINMM_AVAILABLE:
    MAXPNAMELEN = 32
    MAX_JOYSTICKOEMVXDNAME = 260
    JOYERR_NOERROR = 0
    JOY_RETURNX = 0x00000001
    JOY_RETURNY = 0x00000002
    JOY_RETURNZ = 0x00000004
    JOY_RETURNR = 0x00000008
    JOY_RETURNU = 0x00000010
    JOY_RETURNV = 0x00000020
    JOY_RETURNPOV = 0x00000040
    JOY_RETURNBUTTONS = 0x00000080
    JOY_RETURNALL = (
        JOY_RETURNX
        | JOY_RETURNY
        | JOY_RETURNZ
        | JOY_RETURNR
        | JOY_RETURNU
        | JOY_RETURNV
        | JOY_RETURNPOV
        | JOY_RETURNBUTTONS
    )
    JOY_POVCENTERED = 0xFFFF

    class JOYCAPSW(ctypes.Structure):
        _fields_ = [
            ("wMid", wintypes.WORD),
            ("wPid", wintypes.WORD),
            ("szPname", wintypes.WCHAR * MAXPNAMELEN),
            ("wXmin", wintypes.UINT),
            ("wXmax", wintypes.UINT),
            ("wYmin", wintypes.UINT),
            ("wYmax", wintypes.UINT),
            ("wZmin", wintypes.UINT),
            ("wZmax", wintypes.UINT),
            ("wNumButtons", wintypes.UINT),
            ("wPeriodMin", wintypes.UINT),
            ("wPeriodMax", wintypes.UINT),
            ("wRmin", wintypes.UINT),
            ("wRmax", wintypes.UINT),
            ("wUmin", wintypes.UINT),
            ("wUmax", wintypes.UINT),
            ("wVmin", wintypes.UINT),
            ("wVmax", wintypes.UINT),
            ("wCaps", wintypes.UINT),
            ("wMaxAxes", wintypes.UINT),
            ("wNumAxes", wintypes.UINT),
            ("wMaxButtons", wintypes.UINT),
            ("szRegKey", wintypes.WCHAR * MAXPNAMELEN),
            ("szOEMVxD", wintypes.WCHAR * MAX_JOYSTICKOEMVXDNAME),
        ]

    class JOYINFOEX(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("dwXpos", wintypes.DWORD),
            ("dwYpos", wintypes.DWORD),
            ("dwZpos", wintypes.DWORD),
            ("dwRpos", wintypes.DWORD),
            ("dwUpos", wintypes.DWORD),
            ("dwVpos", wintypes.DWORD),
            ("dwButtons", wintypes.DWORD),
            ("dwButtonNumber", wintypes.DWORD),
            ("dwPOV", wintypes.DWORD),
            ("dwReserved1", wintypes.DWORD),
            ("dwReserved2", wintypes.DWORD),
        ]
else:
    JOYERR_NOERROR = 0
    JOY_RETURNALL = 0
    JOY_POVCENTERED = 0xFFFF
    JOYCAPSW = object  # type: ignore
    JOYINFOEX = object  # type: ignore


@dataclass
class DeviceSnapshot:
    buttons_mask: int = 0
    pov: int = JOY_POVCENTERED
    buttons: Optional[Dict[int, bool]] = None
    hats: Optional[Dict[int, Tuple[int, int]]] = None


class PTTInputEngine:
    def __init__(self, config=None, binding_path: str = "valor_input_bindings.json"):
        self.config = config
        raw_binding_path = str(binding_path or "valor_input_bindings.json")
        try:
            if config is not None and not os.path.isabs(raw_binding_path):
                runtime_path = getattr(config, "runtime_path", None)
                if callable(runtime_path):
                    raw_binding_path = runtime_path(raw_binding_path)
        except Exception:
            pass
        self.binding_path = raw_binding_path
        self.mode = str(getattr(config, "PTT_INPUT_MODE", "joystick") or "joystick").strip().lower()
        self.enable_global_keyboard = bool(getattr(config, "ENABLE_GLOBAL_KEYBOARD_PTT", False))
        self.keyboard_fallback_enabled = bool(getattr(config, "PTT_KEYBOARD_FALLBACK_ENABLED", False))
        self.keyboard_fallback_key = str(
            getattr(config, "PTT_KEYBOARD_FALLBACK_KEY", getattr(config, "DEFAULT_PTT_KEY", "v")) or "v"
        ).strip().lower()
        self.poll_interval_sec = float(getattr(config, "PTT_JOYSTICK_POLL_INTERVAL_SEC", 0.025))

        # Runtime safety: do not re-enumerate wheel devices during normal driving.
        # Re-enumeration is the likely source of the steering/FFB hitch that disappears
        # after rebinding. Forced refresh still happens at startup and during binding.
        self.device_refresh_sec = float(getattr(config, "PTT_JOYSTICK_REFRESH_SEC", 30.0))
        self.background_device_refresh = bool(getattr(config, "PTT_BACKGROUND_DEVICE_REFRESH", False))
        self.include_pygame_backend = bool(getattr(config, "PTT_INCLUDE_PYGAME_BACKEND", False))
        self.prefer_winmm_backend = bool(getattr(config, "PTT_PREFER_WINMM_BACKEND", True))

        # Axis PTT is intentionally off by default. Steering/pedal axes are not valid PTT binds.
        self.allow_axis_binding = bool(getattr(config, "PTT_ALLOW_AXIS_BINDING", False))

        # PASS 16F: the main radio loop may call is_ptt_pressed() every 25 ms.
        # Do not touch WinMM/SDL that often. The wheel button is hold-to-talk, so
        # a 60-90 ms physical read cadence is still responsive while being much
        # friendlier to G HUB / iRacing / USB timing.
        self.physical_poll_interval_sec = float(getattr(config, "PTT_PHYSICAL_POLL_INTERVAL_SEC", 0.075))

        # Controlled self-heal. The user observed that rebinding the same wheel
        # button clears steering/FFB skip. This performs the same kind of backend
        # refresh automatically: once shortly after startup, then occasionally
        # while idle. It never changes the saved binding.
        self.auto_self_heal_enabled = bool(getattr(config, "PTT_AUTO_SELF_HEAL_ENABLED", True))
        self.startup_self_heal_delay_sec = float(getattr(config, "PTT_STARTUP_SELF_HEAL_DELAY_SEC", 1.25))
        self.startup_self_heal_count = int(getattr(config, "PTT_STARTUP_SELF_HEAL_COUNT", 2))
        self.startup_self_heal_gap_sec = float(getattr(config, "PTT_STARTUP_SELF_HEAL_GAP_SEC", 0.75))
        self.periodic_self_heal_sec = float(getattr(config, "PTT_PERIODIC_SELF_HEAL_SEC", 25.0))

        self._created_at = time.time()
        self._last_physical_read_time = 0.0
        self._last_cached_pressed = False
        self._last_cached_device_key = ""
        self._startup_self_heals_done = 0
        self._last_self_heal_time = 0.0
        self._last_self_heal_reason = ""
        self._self_heal_in_progress = False

        self.binding: Dict[str, Any] = {
            "backend": "auto",             # pygame | winmm
            "device_index": int(getattr(config, "PTT_JOYSTICK_DEVICE_INDEX", 0) or 0),
            "device_name": "",
            "device_guid": "",
            "button": int(getattr(config, "PTT_JOYSTICK_BUTTON", -1) if getattr(config, "PTT_JOYSTICK_BUTTON", -1) is not None else -1),
            "control_type": "button",      # button | hat | pov
            "control_index": int(getattr(config, "PTT_JOYSTICK_BUTTON", -1) if getattr(config, "PTT_JOYSTICK_BUTTON", -1) is not None else -1),
            "control_value": None,
        }

        self.devices: List[Dict[str, Any]] = []
        self._pygame = None
        self._pygame_error = ""
        self._winmm_error = ""
        self._last_refresh = 0.0
        self._last_keyboard_import_error = ""
        self._keyboard = None

        self._load_binding()
        self._discard_axis_binding_if_needed(save=True)
        self.refresh_devices(force=True)

    # ---------------- Persistence ----------------
    def _load_binding(self):
        try:
            if not os.path.exists(self.binding_path):
                return
            with open(self.binding_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict):
                return
            ptt = raw.get("ptt") if isinstance(raw.get("ptt"), dict) else raw
            if not isinstance(ptt, dict):
                return
            self.mode = str(ptt.get("mode") or self.mode or "joystick").strip().lower()
            joy = ptt.get("joystick") if isinstance(ptt.get("joystick"), dict) else ptt
            if not isinstance(joy, dict):
                return

            for key in ("backend", "device_name", "device_guid", "control_type"):
                if joy.get(key) is not None:
                    self.binding[key] = str(joy.get(key))
            for key in ("device_index", "button", "control_index"):
                if joy.get(key) is not None:
                    self.binding[key] = int(joy.get(key))
            if joy.get("control_value") is not None:
                self.binding["control_value"] = joy.get("control_value")

            # Backward compatibility: old bindings only had button.
            if not self.binding.get("control_type"):
                self.binding["control_type"] = "button"
            if self._safe_int(self.binding.get("control_index"), -1) < 0 and self._safe_int(self.binding.get("button"), -1) >= 0:
                self.binding["control_type"] = "button"
                self.binding["control_index"] = self._safe_int(self.binding.get("button"), -1)
        except Exception:
            pass

    def _discard_axis_binding_if_needed(self, save=False):
        ctype = str(self.binding.get("control_type") or "").lower()
        if ctype.startswith("axis") and not self.allow_axis_binding:
            self.binding["control_type"] = "button"
            self.binding["control_index"] = -1
            self.binding["button"] = -1
            self.binding["control_value"] = None
            self.binding["backend"] = "auto"
            if save:
                self.save_binding()

    def save_binding(self):
        try:
            payload = {
                "version": 4,
                "updated_at": time.time(),
                "ptt": {
                    "mode": self.mode,
                    "joystick": dict(self.binding),
                },
            }
            with open(self.binding_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            return True
        except Exception:
            return False

    # ---------------- pygame / SDL backend ----------------
    def _ensure_pygame(self):
        if self._pygame is not None:
            return True
        try:
            os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
            import pygame  # type: ignore
            self._pygame = pygame
            try:
                if not pygame.get_init():
                    pygame.init()
            except Exception:
                pass
            try:
                if hasattr(pygame, "display") and not pygame.display.get_init():
                    pygame.display.init()
            except Exception:
                pass
            try:
                if hasattr(pygame, "display"):
                    pygame.display.set_mode((1, 1), flags=0)
            except Exception:
                pass
            try:
                if not pygame.joystick.get_init():
                    pygame.joystick.init()
            except Exception:
                pygame.joystick.init()
            self._pygame_error = ""
            return True
        except Exception as e:
            self._pygame = None
            self._pygame_error = f"pygame joystick unavailable: {type(e).__name__} {e}"
            return False

    def _pump(self):
        pg = self._pygame
        if pg is None:
            return
        try:
            pg.event.pump()
        except Exception:
            try:
                pg.event.get()
            except Exception:
                pass

    def _refresh_pygame_devices(self) -> List[Dict[str, Any]]:
        devices = []
        if not self._ensure_pygame():
            return devices
        pg = self._pygame
        try:
            try:
                if not pg.joystick.get_init():
                    pg.joystick.init()
            except Exception:
                pg.joystick.init()
            self._pump()
            count = int(pg.joystick.get_count() or 0)
            for idx in range(count):
                try:
                    joy = pg.joystick.Joystick(idx)
                    try:
                        joy.init()
                    except Exception:
                        pass
                    name = self._joy_name(joy, idx)
                    guid = self._joy_guid(joy)
                    buttons = self._joy_count(joy, "get_numbuttons")
                    hats = self._joy_count(joy, "get_numhats")
                    axes = self._joy_count(joy, "get_numaxes")
                    devices.append({
                        "backend": "pygame",
                        "index": idx,
                        "name": name,
                        "guid": guid,
                        "buttons": buttons,
                        "hats": hats,
                        "axes": axes,
                        "handle": joy,
                    })
                except Exception:
                    continue
            self._pygame_error = "" if devices else self._pygame_error
        except Exception as e:
            self._pygame_error = f"pygame refresh failed: {type(e).__name__} {e}"
        return devices

    def _joy_name(self, joy, idx):
        try:
            return str(joy.get_name() or f"Joystick {idx}")
        except Exception:
            return f"Joystick {idx}"

    def _joy_guid(self, joy):
        try:
            return str(joy.get_guid() or "")
        except Exception:
            return ""

    def _joy_count(self, joy, method_name):
        try:
            fn = getattr(joy, method_name)
            return int(fn() or 0)
        except Exception:
            return 0

    def _pygame_button_pressed(self, device, button_index):
        try:
            handle = device.get("handle")
            b = int(button_index)
            if handle is None or b < 0 or b >= int(device.get("buttons") or 0):
                return False
            return bool(handle.get_button(b))
        except Exception:
            return False

    def _pygame_hat_value(self, device, hat_index):
        try:
            handle = device.get("handle")
            h = int(hat_index)
            if handle is None or h < 0 or h >= int(device.get("hats") or 0):
                return (0, 0)
            val = handle.get_hat(h)
            if isinstance(val, (list, tuple)) and len(val) >= 2:
                return (int(val[0]), int(val[1]))
        except Exception:
            pass
        return (0, 0)

    def _snapshot_pygame_device(self, device) -> DeviceSnapshot:
        buttons = {}
        hats = {}
        try:
            for b in range(int(device.get("buttons") or 0)):
                buttons[b] = bool(self._pygame_button_pressed(device, b))
            for h in range(int(device.get("hats") or 0)):
                hats[h] = self._pygame_hat_value(device, h)
        except Exception:
            pass
        return DeviceSnapshot(buttons=buttons, hats=hats)

    # ---------------- WinMM backend ----------------
    def _winmm_pos(self, joy_id: int) -> Optional[Any]:
        if not _WINMM_AVAILABLE:
            self._winmm_error = "WinMM unavailable on this system"
            return None
        try:
            info = JOYINFOEX()  # type: ignore
            info.dwSize = ctypes.sizeof(JOYINFOEX)  # type: ignore
            info.dwFlags = JOY_RETURNALL
            result = _winmm.joyGetPosEx(int(joy_id), ctypes.byref(info))
            if int(result) != JOYERR_NOERROR:
                return None
            return info
        except Exception as e:
            self._winmm_error = f"WinMM read failed: {type(e).__name__} {e}"
            return None

    def _refresh_winmm_devices(self) -> List[Dict[str, Any]]:
        devices = []
        if not _WINMM_AVAILABLE:
            self._winmm_error = "WinMM unavailable"
            return devices
        try:
            max_devs = int(_winmm.joyGetNumDevs() or 0)
            for joy_id in range(max_devs):
                caps = JOYCAPSW()  # type: ignore
                result = _winmm.joyGetDevCapsW(int(joy_id), ctypes.byref(caps), ctypes.sizeof(caps))
                if int(result) != JOYERR_NOERROR:
                    continue
                pos = self._winmm_pos(joy_id)
                if pos is None:
                    continue
                name = str(getattr(caps, "szPname", "") or f"WinMM Joystick {joy_id}").strip()
                buttons = int(getattr(caps, "wNumButtons", 0) or 0)
                axes = int(getattr(caps, "wNumAxes", 0) or 0)
                # WinMM exposes one POV hat value; call it 1 hat when present.
                # Some devices report caps ambiguously, but dwPOV still works.
                hats = 1
                guid = f"winmm:{int(getattr(caps, 'wMid', 0) or 0):04x}:{int(getattr(caps, 'wPid', 0) or 0):04x}:{joy_id}"
                devices.append({
                    "backend": "winmm",
                    "index": joy_id,
                    "name": name or f"WinMM Joystick {joy_id}",
                    "guid": guid,
                    "buttons": buttons,
                    "hats": hats,
                    "axes": axes,
                    "handle": None,
                })
            self._winmm_error = "" if devices else self._winmm_error
        except Exception as e:
            self._winmm_error = f"WinMM refresh failed: {type(e).__name__} {e}"
        return devices

    def _winmm_button_pressed(self, device, button_index: int) -> bool:
        try:
            joy_id = int(device.get("index") or 0)
            b = int(button_index)
            if b < 0:
                return False
            info = self._winmm_pos(joy_id)
            if info is None:
                return False
            return bool(int(info.dwButtons) & (1 << b))
        except Exception:
            return False

    def _winmm_pov_value(self, device) -> int:
        try:
            joy_id = int(device.get("index") or 0)
            info = self._winmm_pos(joy_id)
            if info is None:
                return JOY_POVCENTERED
            return int(info.dwPOV)
        except Exception:
            return JOY_POVCENTERED

    def _snapshot_winmm_device(self, device) -> DeviceSnapshot:
        try:
            joy_id = int(device.get("index") or 0)
            info = self._winmm_pos(joy_id)
            if info is None:
                return DeviceSnapshot()
            return DeviceSnapshot(buttons_mask=int(info.dwButtons), pov=int(info.dwPOV))
        except Exception:
            return DeviceSnapshot()

    # ---------------- Device resolution ----------------
    def refresh_devices(self, force=False):
        """Enumerate input devices.

        Runtime rule: normal is_ptt_pressed() calls must not re-enumerate the wheel.
        They should read only the cached device. Force refresh is reserved for startup,
        binding, and manual reset_backend(). This avoids the intermittent wheel/FFB
        hitch that can happen when Windows / G HUB / iRacing are touched by another
        device enumerator mid-session.
        """
        now = time.time()

        if not force and self.devices and not self.background_device_refresh:
            return list(self.devices)

        if not force and self.devices and (now - self._last_refresh) < self.device_refresh_sec:
            return list(self.devices)

        self._last_refresh = now
        devices = []

        # Prefer WinMM first on Windows because it can see Logitech/G HUB wheel
        # buttons that SDL/pygame sometimes misses.
        if self.prefer_winmm_backend:
            devices.extend(self._refresh_winmm_devices())

        # Do not initialize SDL/pygame unless needed. Pygame can touch the same
        # controller stack as the sim. Keep it as a fallback only unless the user
        # explicitly enables it or the saved binding uses pygame.
        bind_backend = str(self.binding.get("backend") or "auto").lower()
        need_pygame = bool(
            self.include_pygame_backend
            or bind_backend == "pygame"
            or not devices
            or not self.prefer_winmm_backend
        )
        if need_pygame:
            devices.extend(self._refresh_pygame_devices())

        if not self.prefer_winmm_backend:
            devices.extend(self._refresh_winmm_devices())

        # Deduplicate by backend/index/guid/name while preserving order.
        deduped = []
        seen = set()
        for d in devices:
            key = (str(d.get("backend") or ""), int(d.get("index") or 0), str(d.get("guid") or d.get("name") or ""))
            if key in seen:
                continue
            seen.add(key)
            deduped.append(d)

        self.devices = deduped
        return list(self.devices)

    def list_devices(self):
        self.refresh_devices(force=True)
        return [
            {
                "backend": d.get("backend"),
                "index": d.get("index"),
                "name": d.get("name"),
                "guid": d.get("guid"),
                "buttons": d.get("buttons"),
                "hats": d.get("hats"),
                "axes": d.get("axes"),
            }
            for d in self.devices
        ]

    def reset_backend(self, force=True):
        """Soft reset the input backend without changing the saved binding.

        This gives Valor the same practical effect as rebinding — stale device
        state is cleared and devices are re-read — without forcing the driver to
        choose the button again. main.py does not need to call this for normal use,
        but it is safe for future UI/diagnostic hooks.
        """
        try:
            # Drop SDL handles if they exist. WinMM has no persistent handle.
            if self._pygame is not None:
                try:
                    if hasattr(self._pygame, "joystick") and self._pygame.joystick.get_init():
                        self._pygame.joystick.quit()
                except Exception:
                    pass
                try:
                    if hasattr(self._pygame, "display") and self._pygame.display.get_init():
                        self._pygame.display.quit()
                except Exception:
                    pass
                try:
                    if self._pygame.get_init():
                        self._pygame.quit()
                except Exception:
                    pass
            self._pygame = None
            self.devices = []
            self._last_refresh = 0.0
            self._discard_axis_binding_if_needed(save=True)
            self.refresh_devices(force=bool(force))
            self._last_physical_read_time = 0.0
            self._last_cached_pressed = False
            self._last_cached_device_key = ""
            self._last_self_heal_time = time.time()
            return True, self.describe_status()
        except Exception as e:
            return False, f"PTT input reset failed: {type(e).__name__} {e}"

    def _resolve_device(self):
        # Do not refresh here during normal runtime. PTT polling calls this often.
        # Only refresh if no cached device exists. Bind/reset paths call force=True.
        if not self.devices:
            self.refresh_devices(force=True)
        if not self.devices:
            return None

        bind_backend = str(self.binding.get("backend") or "auto").lower()
        bind_guid = str(self.binding.get("device_guid") or "")
        bind_name = str(self.binding.get("device_name") or "")
        bind_index = self._safe_int(self.binding.get("device_index"), 0)

        if bind_backend not in {"", "auto"} and bind_guid:
            for d in self.devices:
                if str(d.get("backend") or "").lower() == bind_backend and str(d.get("guid") or "") == bind_guid:
                    return d
        if bind_guid:
            for d in self.devices:
                if str(d.get("guid") or "") == bind_guid:
                    return d
        if bind_backend not in {"", "auto"} and bind_name:
            for d in self.devices:
                if str(d.get("backend") or "").lower() == bind_backend and str(d.get("name") or "") == bind_name:
                    return d
        if bind_name:
            for d in self.devices:
                if str(d.get("name") or "") == bind_name:
                    return d
        if bind_backend not in {"", "auto"}:
            for d in self.devices:
                if str(d.get("backend") or "").lower() == bind_backend and self._safe_int(d.get("index"), -1) == bind_index:
                    return d
        for d in self.devices:
            if self._safe_int(d.get("index"), -1) == bind_index:
                return d
        return self.devices[0] if self.devices else None

    # ---------------- Public status / binding ----------------
    @property
    def is_ready(self):
        if self.mode == "joystick":
            joystick_ready = bool(self._resolve_device() is not None and self._binding_has_control())
            return bool(joystick_ready or self.keyboard_fallback_enabled)
        if self.mode == "keyboard":
            return bool(self.enable_global_keyboard or self.keyboard_fallback_enabled)
        return bool(self.keyboard_fallback_enabled)

    def _binding_has_control(self):
        self._discard_axis_binding_if_needed(save=False)
        ctype = str(self.binding.get("control_type") or "button").lower()
        if ctype == "button":
            return self._safe_int(self.binding.get("control_index", self.binding.get("button", -1)), -1) >= 0
        if ctype in {"hat", "pov"}:
            return self._safe_int(self.binding.get("control_index"), -1) >= 0
        return False

    def describe_binding(self):
        fallback_text = f"Keyboard fallback '{self.keyboard_fallback_key or 'v'}' ready — map wheel button to this key"
        if self.mode == "keyboard":
            if self.enable_global_keyboard or self.keyboard_fallback_enabled:
                key = self.keyboard_fallback_key or str(getattr(self.config, "DEFAULT_PTT_KEY", "v") or "v")
                return f"Keyboard '{key}'"
            return "Keyboard PTT disabled"
        device = self._resolve_device()
        if not device:
            if self.keyboard_fallback_enabled:
                return fallback_text
            err = self._winmm_error or self._pygame_error
            return err or "No wheel/controller detected"
        if not self._binding_has_control():
            if self.keyboard_fallback_enabled:
                return fallback_text
            return "Wheel PTT not bound"
        ctype = str(self.binding.get("control_type") or "button").lower()
        idx = self._safe_int(self.binding.get("control_index", self.binding.get("button", -1)), -1)
        name = str(device.get("name") or "Wheel")
        backend = str(device.get("backend") or "").upper()
        if ctype == "button":
            return f"{name} [{backend}] button {idx}"
        if ctype == "hat":
            return f"{name} [{backend}] hat {idx} {self.binding.get('control_value')}"
        if ctype == "pov":
            return f"{name} [{backend}] POV {self.binding.get('control_value')}"
        return f"{name} [{backend}] control {idx}"

    def describe_status(self):
        if self.mode != "joystick":
            return f"PTT: {self.describe_binding()}"
        return f"Wheel PTT: {self.describe_binding()}"

    def _snapshot_device(self, device) -> DeviceSnapshot:
        if not device:
            return DeviceSnapshot()
        backend = str(device.get("backend") or "pygame").lower()
        if backend == "winmm":
            return self._snapshot_winmm_device(device)
        return self._snapshot_pygame_device(device)

    def bind_next_button(self, timeout=12.0):
        """Blocking bind helper. Buttons / hats / POV only. Axes are ignored."""
        timeout = max(1.0, float(timeout or 12.0))
        self.mode = "joystick"
        self._discard_axis_binding_if_needed(save=True)
        self.refresh_devices(force=True)
        if not self.devices:
            err = self._winmm_error or self._pygame_error
            return False, f"No wheel/controller detected. {err}" if err else "No wheel/controller detected. Make sure the wheel is on and visible to Windows."

        for _ in range(4):
            self._pump()
            time.sleep(0.03)

        baseline_by_key: Dict[Tuple[str, int, str], DeviceSnapshot] = {}
        for d in self.devices:
            key = (str(d.get("backend") or "pygame"), int(d.get("index") or 0), str(d.get("guid") or d.get("name") or ""))
            baseline_by_key[key] = self._snapshot_device(d)

        start = time.time()
        last_refresh_force = start
        while (time.time() - start) <= timeout:
            now = time.time()
            if now - last_refresh_force > 1.0:
                self.refresh_devices(force=True)
                last_refresh_force = now
            else:
                self.refresh_devices(force=False)
            self._pump()

            for d in self.devices:
                backend = str(d.get("backend") or "pygame").lower()
                idx = int(d.get("index") or 0)
                key = (backend, idx, str(d.get("guid") or d.get("name") or ""))
                base = baseline_by_key.get(key) or DeviceSnapshot()

                if backend == "winmm":
                    snap = self._snapshot_winmm_device(d)
                    changed = int(snap.buttons_mask) & ~int(base.buttons_mask)
                    if changed:
                        for b in range(32):
                            if changed & (1 << b):
                                return self._commit_binding(d, "button", b, button=b)
                    if snap.pov != JOY_POVCENTERED and snap.pov != base.pov:
                        return self._commit_binding(d, "pov", 0, control_value=int(snap.pov))
                    continue

                # pygame/SDL buttons.
                base_buttons = base.buttons or {}
                for b in range(int(d.get("buttons") or 0)):
                    pressed = bool(self._pygame_button_pressed(d, b))
                    was = bool(base_buttons.get(b, False))
                    if pressed and not was:
                        return self._commit_binding(d, "button", b, button=b)

                # pygame/SDL hats / D-pad / funky switch.
                base_hats = base.hats or {}
                for h in range(int(d.get("hats") or 0)):
                    val = self._pygame_hat_value(d, h)
                    was = base_hats.get(h, (0, 0))
                    if val != (0, 0) and val != was:
                        return self._commit_binding(d, "hat", h, control_value=list(val))

                # No axis binding here. Steering/pedals must never become PTT.

            time.sleep(max(0.01, min(0.05, self.poll_interval_sec)))

        dev_summary = "; ".join(
            f"{d.get('backend')}:{d.get('index')}:{d.get('name')} b{d.get('buttons')} h{d.get('hats')} a{d.get('axes')}"
            for d in self.devices
        ) or "no devices"
        return (
            False,
            "PTT bind timed out. Detected: "
            + dev_summary
            + ". Axes are intentionally ignored. If your wheel buttons still do not show as buttons/hats/POV, map one wheel button to a joystick/button-box output in G HUB or tell me the detected line."
        )

    def _commit_binding(self, device, control_type, control_index, *, button=None, control_value=None):
        idx = int(device.get("index") or 0)
        ctype = str(control_type).lower()
        if ctype.startswith("axis") and not self.allow_axis_binding:
            return False, "Axis controls are ignored for PTT. Press a wheel button, D-pad, funky switch, or button-box button."
        self.binding = {
            "backend": str(device.get("backend") or "pygame"),
            "device_index": idx,
            "device_name": str(device.get("name") or f"Joystick {idx}"),
            "device_guid": str(device.get("guid") or ""),
            "button": int(button) if button is not None else -1,
            "control_type": ctype,
            "control_index": int(control_index),
            "control_value": control_value,
        }
        self._discard_axis_binding_if_needed(save=False)
        self.save_binding()
        # Lock onto the freshly resolved device after binding. Do not let the
        # normal poll path re-enumerate it a few seconds later.
        self._last_refresh = time.time()
        self._last_physical_read_time = 0.0
        self._last_cached_pressed = False
        self._last_cached_device_key = ""
        self._last_self_heal_time = time.time()
        self._startup_self_heals_done = max(self._startup_self_heals_done, self.startup_self_heal_count)
        return True, f"Wheel PTT bound to {self.describe_binding()}."

    # ---------------- Public press state ----------------
    def _keyboard_pressed(self):
        if not (self.enable_global_keyboard or self.keyboard_fallback_enabled):
            return False
        try:
            if self._keyboard is None:
                import keyboard  # type: ignore
                self._keyboard = keyboard
            key = self.keyboard_fallback_key or str(getattr(self.config, "DEFAULT_PTT_KEY", "v") or "v")
            return bool(self._keyboard.is_pressed(key))
        except Exception as e:
            self._last_keyboard_import_error = f"keyboard PTT unavailable: {type(e).__name__} {e}"
            return False

    def _device_key(self, device) -> str:
        if not device:
            return ""
        return f"{device.get('backend')}:{device.get('index')}:{device.get('guid') or device.get('name') or ''}"

    def _soft_self_heal_backend(self, reason="auto"):
        """Refresh the active input backend without changing the saved button.

        This is intentionally similar to the reset/rebind side effect that the
        driver observed clears the steering skip, but it is controlled and quiet.
        """
        if self._self_heal_in_progress:
            return False
        self._self_heal_in_progress = True
        try:
            # Do not tear down pygame unless it was actually used. WinMM has no
            # persistent handle, so for the normal Logitech path this is only a
            # device-list refresh plus state-cache clear.
            if self._pygame is not None:
                try:
                    if hasattr(self._pygame, "joystick") and self._pygame.joystick.get_init():
                        self._pygame.joystick.quit()
                except Exception:
                    pass
                try:
                    if hasattr(self._pygame, "display") and self._pygame.display.get_init():
                        self._pygame.display.quit()
                except Exception:
                    pass
                try:
                    if self._pygame.get_init():
                        self._pygame.quit()
                except Exception:
                    pass
                self._pygame = None

            self.devices = []
            self._last_refresh = 0.0
            self._last_physical_read_time = 0.0
            self._last_cached_pressed = False
            self._last_cached_device_key = ""
            self._discard_axis_binding_if_needed(save=True)
            self.refresh_devices(force=True)
            self._last_self_heal_time = time.time()
            self._last_self_heal_reason = str(reason or "auto")
            return True
        except Exception:
            return False
        finally:
            self._self_heal_in_progress = False

    def _maybe_auto_self_heal(self):
        if not self.auto_self_heal_enabled:
            return False
        if self.mode != "joystick" or not self._binding_has_control():
            return False
        if self._last_cached_pressed:
            return False
        now = time.time()

        # Startup settle: do two short backend refreshes after the app is running.
        # This targets the exact symptom: Valor can start in a skippy input state,
        # but a bind/reset clears it.
        if self._startup_self_heals_done < max(0, self.startup_self_heal_count):
            due = self._created_at + self.startup_self_heal_delay_sec + (self._startup_self_heals_done * self.startup_self_heal_gap_sec)
            if now >= due and (now - self._last_self_heal_time) >= 0.50:
                self._startup_self_heals_done += 1
                return self._soft_self_heal_backend(reason=f"startup_{self._startup_self_heals_done}")

        # Periodic idle refresh. This is the automatic version of switching binds
        # back and forth when the random mid-session skip returns. Keep it slow so
        # it does not become another constant poll/enumeration source.
        if self.periodic_self_heal_sec > 0 and (now - self._last_self_heal_time) >= self.periodic_self_heal_sec:
            return self._soft_self_heal_backend(reason="periodic_idle")
        return False

    def _read_ptt_pressed_uncached(self, device) -> bool:
        if not device or not self._binding_has_control():
            return False
        self._pump()
        ctype = str(self.binding.get("control_type") or "button").lower()
        idx = self._safe_int(self.binding.get("control_index", self.binding.get("button", -1)), -1)
        backend = str(device.get("backend") or "pygame").lower()

        if backend == "winmm":
            if ctype == "button":
                return self._winmm_button_pressed(device, idx)
            if ctype == "pov":
                expected = self._safe_int(self.binding.get("control_value"), JOY_POVCENTERED)
                val = self._winmm_pov_value(device)
                return bool(val != JOY_POVCENTERED and val == expected)
            return False

        if ctype == "button":
            return self._pygame_button_pressed(device, idx)
        if ctype == "hat":
            expected = self.binding.get("control_value")
            if isinstance(expected, list):
                expected = tuple(expected[:2])
            elif isinstance(expected, tuple):
                expected = tuple(expected[:2])
            else:
                expected = None
            val = self._pygame_hat_value(device, idx)
            return bool(val != (0, 0) and (expected is None or val == expected))
        return False

    def is_ptt_pressed(self):
        if self.mode == "keyboard":
            return self._keyboard_pressed()

        # Emergency fallback: allows Logitech G HUB / wheel software to map a
        # wheel button to V when Windows/joy.cpl does not expose the wheel as a
        # joystick. This path avoids device enumeration and does not change the
        # saved wheel binding.
        if self.keyboard_fallback_enabled and self._keyboard_pressed():
            return True

        if self.mode != "joystick":
            return False

        self._discard_axis_binding_if_needed(save=False)
        if not self._binding_has_control():
            self._last_cached_pressed = False
            return False

        # Auto self-heal can replace the manual bind-switch trick. It is checked
        # before resolving the device so a forced refresh actually takes effect.
        self._maybe_auto_self_heal()

        device = self._resolve_device()
        if not device:
            self._last_cached_pressed = False
            return False

        now = time.time()
        dkey = self._device_key(device)
        interval = max(0.02, float(self.physical_poll_interval_sec or 0.075))
        if (
            dkey == self._last_cached_device_key
            and (now - self._last_physical_read_time) < interval
        ):
            return bool(self._last_cached_pressed)

        pressed = bool(self._read_ptt_pressed_uncached(device))
        self._last_cached_pressed = pressed
        self._last_cached_device_key = dkey
        self._last_physical_read_time = now
        return pressed

    def wait_for_release(self, timeout=10.0):
        end = time.time() + max(0.25, float(timeout or 10.0))
        while time.time() < end:
            if not self.is_ptt_pressed():
                return True
            time.sleep(0.05)
        return False

    # ---------------- Utilities ----------------
    def _safe_int(self, value, default=0):
        try:
            if value in [None, "", "Unknown", "Unavailable"]:
                return int(default)
            return int(float(value))
        except Exception:
            return int(default)

    def _safe_float(self, value, default=0.0):
        try:
            if value in [None, "", "Unknown", "Unavailable"]:
                return float(default)
            return float(value)
        except Exception:
            return float(default)