# telemetry_engine.py
"""
VALOR TELEMETRY ENGINE
Handles direct communication with the iRacing SDK.
Extracts raw data, packages it into dictionaries, and manages direct pit voice commands,
advanced live sim controls, and replay/camera control hooks.
"""
import irsdk
import re
import keyboard
import time

try:
    from config import Config
except Exception:
    class Config:
        DISABLE_KEYBOARD_HOOKS = False


class TelemetryEngine:
    def __init__(self):
        self.ir = irsdk.IRSDK()
        self.last_ir_connected = False
        self.black_box_hotkeys = {
            "lap_timing": "f1",
            "standings": "f2",
            "relative": "f3",
            "fuel": "f4",
            "tires": "f5",
            "tire_info": "f6",
            "pit_adjustments": "f7",
            "incar_adjustments": "f8",
            "mirror": "f9",
            "radio": "f10",
            "weather": "f11",
            "graphics_adjustments": "f12",
            "graphics": "f12",
            "splits": "tab",
            "next": "]",
            "previous": "[",
            "reset": "home",
            "select_previous": "down",
            "increment": "right",
            "decrement": "left",
            "toggle": "space",
        }
        self.camera_presets = {
            "cockpit": (0, 0),
            "driver": (0, 0),
            "tv": (1, 0),
            "far_chase": (2, 0),
            "roll_bar": (0, 1),
            "nose": (0, 2),
            "gearbox": (0, 3),
            "chopper": (4, 0),
            "blimp": (4, 1),
            "scenic": (5, 0),
        }
        self._last_verified_camera = None
        self.camera_cycle_order = ["cockpit", "tv", "far_chase", "chopper", "blimp", "scenic", "driver", "nose", "roll_bar", "gearbox"]
        # iRacing can briefly leave the SDK object initialized while its internal
        # var buffer is None during event/session loads. Any direct freeze/read in
        # that window used to raise: AttributeError: 'NoneType' object has no
        # attribute 'var_buf'. Keep recovery state here so the passive loop can
        # wait/reconnect instead of getting trapped by repeated exceptions.
        self._last_varbuf_error_time = 0.0
        self._last_sdk_rebuild_time = 0.0
        self._varbuf_error_count = 0
        # SCG1A: when iRacing briefly exposes a dead var_buf during a
        # session/event load, telemetry only reports an unsafe SDK window.
        # Main owns the reconnect/rebuild decision so we do not have two
        # different paths shutting down/restarting the SDK at the same time.
        self._sdk_unstable_until = 0.0
        self._sdk_unstable_reason = ""

    def _keyboard_hooks_disabled(self):
        try:
            return bool(getattr(Config, "DISABLE_KEYBOARD_HOOKS", False))
        except Exception:
            return False

    def startup(self):
        try:
            if self.ir is None:
                self.ir = irsdk.IRSDK()
            if not getattr(self.ir, "is_initialized", False):
                self.ir.startup()
        except Exception:
            self.last_ir_connected = False

    def shutdown(self):
        try:
            if self.ir is not None and getattr(self.ir, "is_initialized", False):
                self.ir.shutdown()
        except Exception:
            pass
        self.last_ir_connected = False

    def _note_varbuf_error(self):
        now = time.time()
        self._last_varbuf_error_time = now
        self._varbuf_error_count += 1
        self.last_ir_connected = False
        try:
            cooldown = float(getattr(Config, "IRACING_VARBUF_COOLDOWN_SEC", 1.25) or 1.25)
        except Exception:
            cooldown = 1.25
        self._sdk_unstable_until = max(float(getattr(self, "_sdk_unstable_until", 0.0) or 0.0), now + max(0.25, cooldown))
        self._sdk_unstable_reason = "var_buf_none"

    def _sdk_unstable_remaining(self):
        try:
            return max(0.0, float(getattr(self, "_sdk_unstable_until", 0.0) or 0.0) - time.time())
        except Exception:
            return 0.0

    def sdk_transition_status(self):
        """Small diagnostic packet for main.py session lifecycle logging."""
        now = time.time()
        try:
            last_err = float(getattr(self, "_last_varbuf_error_time", 0.0) or 0.0)
        except Exception:
            last_err = 0.0
        try:
            last_rebuild = float(getattr(self, "_last_sdk_rebuild_time", 0.0) or 0.0)
        except Exception:
            last_rebuild = 0.0
        unstable_until = float(getattr(self, "_sdk_unstable_until", 0.0) or 0.0)
        return {
            "unstable": bool(unstable_until > now),
            "unstable_remaining_sec": round(max(0.0, unstable_until - now), 3),
            "unstable_reason": str(getattr(self, "_sdk_unstable_reason", "") or ""),
            "varbuf_error_count": int(getattr(self, "_varbuf_error_count", 0) or 0),
            "last_varbuf_error_age_sec": round(now - last_err, 3) if last_err else None,
            "last_sdk_rebuild_age_sec": round(now - last_rebuild, 3) if last_rebuild else None,
            "last_ir_connected": bool(getattr(self, "last_ir_connected", False)),
        }

    def request_sdk_rebuild(self, reason="main_transition_owner"):
        """Main-owned recovery hook for a var_buf stall.

        TelemetryEngine no longer rebuilds itself from inside the read/freeze
        call. main.py may call this after the session lifecycle has entered a
        controlled transition window.
        """
        ok = self._rebuild_sdk_after_dead_buffer()
        if ok:
            self._sdk_unstable_until = 0.0
            self._sdk_unstable_reason = ""
        return bool(ok)

    def _rebuild_sdk_after_dead_buffer(self):
        """Recover from iRacing SDK's transient/dead var buffer during session loads.

        During a track/session transition the SDK wrapper can remain initialized
        while its internal var_buf is None. Repeated reads then throw before Valor
        can finish the reconnect lifecycle. Rebuilding the wrapper is safer than
        letting the passive loop spin on AttributeError. Rate-limit so a loading
        screen does not thrash the SDK.
        """
        now = time.time()
        if (now - float(getattr(self, "_last_sdk_rebuild_time", 0.0) or 0.0)) < 1.5:
            return False
        self._last_sdk_rebuild_time = now
        try:
            if self.ir is not None and getattr(self.ir, "is_initialized", False):
                self.ir.shutdown()
        except Exception:
            pass
        try:
            self.ir = irsdk.IRSDK()
            self.ir.startup()
            self._varbuf_error_count = 0
            return True
        except Exception:
            self.last_ir_connected = False
            return False

    def _freeze_latest_safe(self):
        try:
            if self._sdk_unstable_remaining() > 0.0:
                return False
            if self.ir is None:
                return False
            if not getattr(self.ir, "is_initialized", False):
                return False
            self.ir.freeze_var_buffer_latest()
            return True
        except AttributeError as e:
            if "var_buf" in str(e):
                self._note_varbuf_error()
                # SCG1A: do not rebuild here. Returning False lets main.py own
                # transition cooldown/rebuild sequencing and preserves session
                # memory instead of racing two SDK restart paths.
                return False
            return False
        except Exception:
            return False

    def is_connected(self):
        if self._sdk_unstable_remaining() > 0.0:
            self.last_ir_connected = False
            return False
        if self.ir is None or not getattr(self.ir, "is_initialized", False):
            self.startup()
        if not self._freeze_latest_safe():
            self.last_ir_connected = False
            return False
        connected = bool(getattr(self.ir, "is_initialized", False) and self.safe_get('SessionInfo') and self.safe_get('DriverInfo'))
        self.last_ir_connected = connected
        return connected

    def safe_get(self, key, default=None):
        try:
            if self.ir is None or not getattr(self.ir, "is_initialized", False):
                return default
            val = self.ir[key]
            return val if val is not None else default
        except AttributeError as e:
            if "var_buf" in str(e):
                self._note_varbuf_error()
            return default
        except Exception:
            return default

    def _enum_value(self, enum_cls_name, attr_name, fallback=None):
        enum_cls = getattr(irsdk, enum_cls_name, None)
        if enum_cls is None:
            return fallback
        for cand in [attr_name, attr_name.lower(), attr_name.upper()]:
            if hasattr(enum_cls, cand):
                return getattr(enum_cls, cand)
        return fallback

    def _call_or_broadcast(self, helper_name, broadcast_mode_name=None, fallback_mode=None, a=0, b=0, c=0):
        if hasattr(self.ir, helper_name):
            helper = getattr(self.ir, helper_name)
            try:
                return helper(a, b, c) if helper_name in {"cam_switch_pos", "cam_switch_num"} else helper(a, b) if helper_name in {"replay_search_session_time"} else helper(a)
            except TypeError:
                try:
                    return helper(a, b)
                except TypeError:
                    return helper(a)
        if broadcast_mode_name:
            mode = self._enum_value("BroadcastMsg", broadcast_mode_name, fallback_mode)
            if mode is None:
                return False
            if hasattr(self.ir, "broadcast_msg"):
                self.ir.broadcast_msg(mode, a, b, c)
                return True
        return False

    def _first_scalar(self, value, default=None):
        """Coerce iRacing SDK values that sometimes arrive as single-item lists/tuples into scalars."""
        if value is None:
            return default
        if isinstance(value, (list, tuple)):
            if not value:
                return default
            return self._first_scalar(value[0], default)
        return value

    def _to_float(self, value, default=0.0):
        value = self._first_scalar(value, default)
        try:
            return float(value)
        except Exception:
            return float(default)

    def _to_int(self, value, default=0):
        value = self._first_scalar(value, default)
        try:
            return int(value)
        except Exception:
            return int(default)

    def _to_bool(self, value, default=False):
        value = self._first_scalar(value, default)
        try:
            return bool(value)
        except Exception:
            return bool(default)

    def get_replay_state_snapshot(self):
        return {
            "is_playing": self._to_bool(self.safe_get("IsReplayPlaying", False), False),
            "session_time": self._to_float(self.safe_get("ReplaySessionTime", 0.0), 0.0),
            "session_num": self._to_int(self.safe_get("ReplaySessionNum", 0), 0),
            "play_speed": self._to_int(self.safe_get("ReplayPlaySpeed", 0), 0),
            "slow_motion": self._to_bool(self.safe_get("ReplayPlaySlowMotion", False), False),
            "cam_car_idx": self._to_int(self.safe_get("CamCarIdx", -1), -1),
            "cam_group": self._to_int(self.safe_get("CamGroupNumber", 0), 0),
            "cam_camera": self._to_int(self.safe_get("CamCameraNumber", 0), 0),
        }

    def _sleep_and_refresh(self, delay=0.12):
        try:
            import time
            time.sleep(delay)
            self._freeze_latest_safe()
        except Exception:
            pass

    def _camera_matches(self, car_idx, group, camera):
        snap = self.get_replay_state_snapshot()
        return (
            int(snap.get("cam_car_idx", -1)) == int(car_idx)
            and int(snap.get("cam_group", -1)) == int(group)
            and int(snap.get("cam_camera", -1)) == int(camera)
        )

    def _replay_is_actively_playing(self, snapshot=None):
        snap = snapshot or self.get_replay_state_snapshot()
        try:
            play_speed = int(snap.get("play_speed", 0) or 0)
        except Exception:
            play_speed = 0
        try:
            slow_motion = bool(snap.get("slow_motion", False))
        except Exception:
            slow_motion = False
        return play_speed != 0 or slow_motion

    def _resolve_camera_position(self, car_idx):
        try:
            if car_idx is None or int(car_idx) < 0:
                return None
            positions = self.safe_get('CarIdxPosition', []) or []
            idx = int(car_idx)
            if idx < len(positions):
                pos = self._to_int(positions[idx], 0)
                if pos > 0:
                    return pos
            player_idx = self.get_player_car_idx()
            if idx == player_idx:
                pos = self._to_int(self.safe_get('PlayerCarPosition', 0), 0)
                if pos > 0:
                    return pos
        except Exception:
            pass
        return None

    def _resolve_camera_number(self, car_idx):
        try:
            idx = int(car_idx)
        except Exception:
            return None
        try:
            driver_info = self.safe_get('DriverInfo', {}) or {}
            for driver in driver_info.get('Drivers', []) or []:
                if self._to_int(driver.get('CarIdx', -1), -1) != idx:
                    continue
                for key in ('CarNumberRaw', 'CarNumber'):
                    raw = driver.get(key)
                    if raw not in [None, '']:
                        digits = re.sub(r'[^0-9]', '', str(raw))
                        if digits:
                            return int(digits)
        except Exception:
            pass
        return None

    def _resolve_player_positions(self):
        overall_pos = 0
        class_pos = 0
        player_idx = self.get_player_car_idx()
        try:
            positions = self.safe_get('CarIdxPosition', []) or []
            class_positions = self.safe_get('CarIdxClassPosition', []) or []
            if 0 <= player_idx < len(positions):
                overall_pos = self._to_int(positions[player_idx], 0)
            if 0 <= player_idx < len(class_positions):
                class_pos = self._to_int(class_positions[player_idx], 0)
        except Exception:
            pass

        if overall_pos <= 0:
            overall_pos = self._to_int(self.safe_get('PlayerCarPosition', 0), 0)
        if class_pos <= 0:
            class_pos = self._to_int(self.safe_get('PlayerCarClassPosition', 0), 0)
        return overall_pos, class_pos

    def get_telemetry_snapshot(self):
        laps_left_raw = self.safe_get('SessionLapsRemainEx', -1)
        if laps_left_raw in [32767, -1]:
            laps_left_raw = None

        overall_pos, class_pos = self._resolve_player_positions()

        raw_current_lap_time = self.safe_get('LapCurrentLapTime', None)
        current_lap_time = self._to_float(raw_current_lap_time, 0.0) if raw_current_lap_time not in [None, '', -1] else 0.0
        raw_last_lap_time = self.safe_get('LapLastLapTime', None)
        last_lap_time = self._to_float(raw_last_lap_time, 0.0) if raw_last_lap_time not in [None, '', -1] else 0.0

        tel = {
            'session_num': self._to_int(self.safe_get('SessionNum', 0), 0),
            'session_time': self._to_float(self.safe_get('SessionTime', 0.0)),
            # iRacing SDK values can briefly arrive as one-item sequences during
            # session loads/reconnects. Always coerce through the scalar helpers
            # before arithmetic so the passive loop cannot crash on stale buffers.
            'speed': round(self._to_float(self.safe_get('Speed', 0.0), 0.0) * 2.23694, 1),
            'brake': round(self._to_float(self.safe_get('Brake', 0.0), 0.0) * 100.0, 1),
            'throttle': round(self._to_float(self.safe_get('Throttle', 0.0), 0.0) * 100.0, 1),
            'lap_dist_pct': self._to_float(self.safe_get('LapDistPct', 0.0), 0.0),
            'lap': self._to_int(self.safe_get('Lap', 0), 0),
            'lap_completed': self._to_int(self.safe_get('LapCompleted', 0), 0),
            'current_lap_time': current_lap_time,
            'last_lap_time': last_lap_time,
            'is_on_track': self._to_bool(self.safe_get('IsOnTrack', False), False),
            'incidents': self._to_int(self.safe_get('PlayerCarMyIncidentCount', 0), 0),
            'on_pit_road': self._to_bool(self.safe_get('OnPitRoad', False), False),
            'spotter': self._to_int(self.safe_get('CarLeftRight', 1), 1),
            'flags': self._to_int(self.safe_get('SessionFlags', 0), 0),
            'position': overall_pos,
            'position_overall': overall_pos,
            'position_class': class_pos,
            'laps_left': laps_left_raw,
            'steering': self._to_float(self.safe_get('SteeringWheelAngle', 0.0)),
            'yaw_rate': self._to_float(self.safe_get('YawRate', 0.0)),
            'lat_accel': self._to_float(self.safe_get('LatAccel', 0.0)),
            'long_accel': self._to_float(self.safe_get('LongAccel', 0.0)),
            'gear': self._to_int(self.safe_get('Gear', 0)),
            'rpm': self._to_float(self.safe_get('RPM', 0.0)),
            'fuel_level': self._to_float(self.safe_get('FuelLevel', 0.0)),
            'pits_open': self.safe_get('PitsOpen', False),
            'pitstop_active': self.safe_get('PitstopActive', False),
            'pit_sv_flags': self.safe_get('PitSvFlags', 0),
            'pit_sv_fuel': self._to_float(self.safe_get('PitSvFuel', 0.0)),
            'pit_tire_compound': self.safe_get('PitSvTireCompound', -1),
            'player_tire_compound': self.safe_get('PlayerTireCompound', -1),
            'player_fast_repairs_used': self.safe_get('PlayerFastRepairsUsed', 0),
            'tire_sets_available': self.safe_get('TireSetsAvailable', -1),
            'right_tire_sets_available': self.safe_get('RightTireSetsAvailable', -1),
            'rear_tire_sets_available': self.safe_get('RearTireSetsAvailable', -1),
            'track_wetness': self.safe_get('TrackWetness', -1),
            'weather_declared_wet': self.safe_get('WeatherDeclaredWet', False),
            'steering_wheel_torque': self._to_float(self.safe_get('SteeringWheelTorque', 0.0), 0.0),
            'steering_wheel_torque_st': self._to_float(self.safe_get('SteeringWheelTorque_ST', 0.0), 0.0),
            'steering_wheel_peak_force_nm': self._to_float(self.safe_get('SteeringWheelPeakForceNm', 0.0), 0.0),
            'steering_wheel_pct_torque': self._to_float(self.safe_get('SteeringWheelPctTorque', 0.0), 0.0),
            'is_replay_playing': self._to_bool(self.safe_get('IsReplayPlaying', False)),
            'replay_session_time': self._to_float(self.safe_get('ReplaySessionTime', 0.0), 0.0),
            'replay_session_num': self._to_int(self.safe_get('ReplaySessionNum', 0), 0),
            'replay_frame_num': self._to_int(self.safe_get('ReplayFrameNum', 0), 0),
            'replay_frame_num_end': self._to_int(self.safe_get('ReplayFrameNumEnd', 0), 0),
            'replay_play_speed': self._to_int(self.safe_get('ReplayPlaySpeed', 0), 0),
            'replay_play_slow_motion': self._to_bool(self.safe_get('ReplayPlaySlowMotion', False)),
            'cam_car_idx': self._to_int(self.safe_get('CamCarIdx', -1), -1),
            'cam_group_number': self._to_int(self.safe_get('CamGroupNumber', 0), 0),
            'cam_camera_number': self._to_int(self.safe_get('CamCameraNumber', 0), 0),
            'cam_camera_state': self._to_int(self.safe_get('CamCameraState', 0), 0),
            'player_car_idx': self._to_int(self.safe_get('PlayerCarIdx', -1), -1),
            'LFwearL': self.safe_get('LFwearL'), 'LFwearM': self.safe_get('LFwearM'), 'LFwearR': self.safe_get('LFwearR'),
            'RFwearL': self.safe_get('RFwearL'), 'RFwearM': self.safe_get('RFwearM'), 'RFwearR': self.safe_get('RFwearR'),
            'LRwearL': self.safe_get('LRwearL'), 'LRwearM': self.safe_get('LRwearM'), 'LRwearR': self.safe_get('LRwearR'),
            'RRwearL': self.safe_get('RRwearL'), 'RRwearM': self.safe_get('RRwearM'), 'RRwearR': self.safe_get('RRwearR'),
        }
        return tel

    def _pit_command_mode(self, name):
        candidates = {
            "clear": ["Clear", "clear"], "ws": ["WS", "ws"], "fuel": ["Fuel", "fuel"],
            "lf": ["LF", "lf"], "rf": ["RF", "rf"], "lr": ["LR", "lr"], "rr": ["RR", "rr"],
            "clear_tires": ["ClearTires", "clear_tires"], "fr": ["FR", "fr"],
            "clear_ws": ["ClearWS", "clear_ws"], "clear_fr": ["ClearFR", "clear_fr"],
            "clear_fuel": ["ClearFuel", "clear_fuel"],
        }
        for cand in candidates.get(name, [name]):
            if hasattr(irsdk.PitCommandMode, cand):
                return getattr(irsdk.PitCommandMode, cand)
        return None

    def issue_pit_command(self, command_name, value=0):
        try:
            if not self.ir or not self.ir.is_initialized:
                return False, "iRacing not connected."
            mode = self._pit_command_mode(command_name)
            if mode is None:
                return False, f"Unknown pit command {command_name}."
            self.ir.pit_command(mode, int(value))
            return True, f"Pit command sent: {command_name} {value}".strip()
        except Exception as e:
            return False, f"Pit command failed: {e}"

    # --- Advanced sim control helpers ---
    def set_max_force_ffb(self, max_force_nm):
        try:
            if not self.ir or not self.ir.is_initialized:
                return False, "iRacing not connected."
            if max_force_nm is None or max_force_nm <= 0:
                return False, "Need a valid max force target."
            if hasattr(self.ir, "ffb_command"):
                mode = self._enum_value("FFBCommandMode", "ffb_command_max_force", 0)
                self.ir.ffb_command(mode, float(max_force_nm))
                return True, f"FFB max force set to {max_force_nm:.2f} Nm."
            mode = self._enum_value("BroadcastMsg", "ffb_command", 11)
            sub = self._enum_value("FFBCommandMode", "ffb_command_max_force", 0)
            if hasattr(self.ir, "broadcast_msg"):
                self.ir.broadcast_msg(mode, sub, int(float(max_force_nm) * 65536), 0)
                return True, f"FFB max force set to {max_force_nm:.2f} Nm."
            return False, "FFB broadcast is unavailable in this SDK wrapper."
        except Exception as e:
            return False, f"Failed to set FFB max force: {e}"

    def show_black_box(self, box_name):
        if self._keyboard_hooks_disabled():
            return False, "Keyboard hook sends disabled by performance isolation toggle."
        key = self.black_box_hotkeys.get((box_name or "").lower())
        if not key:
            return False, f"Unknown black box '{box_name}'."
        try:
            keyboard.press_and_release(key)
            return True, f"Showing {box_name.replace('_', ' ').title()} black box."
        except Exception as e:
            return False, f"Black box switch failed: {e}"

    def cycle_black_box(self, direction="next"):
        if self._keyboard_hooks_disabled():
            return False, "Keyboard hook sends disabled by performance isolation toggle."
        key = self.black_box_hotkeys["next" if str(direction).lower() != "previous" else "previous"]
        try:
            keyboard.press_and_release(key)
            return True, f"Black box {direction}."
        except Exception as e:
            return False, f"Black box cycle failed: {e}"

    def black_box_adjust(self, action):
        if self._keyboard_hooks_disabled():
            return False, "Keyboard hook sends disabled by performance isolation toggle."
        key = self.black_box_hotkeys.get(action)
        if not key:
            return False, f"Unknown black box action '{action}'."
        try:
            keyboard.press_and_release(key)
            return True, f"Black box action {action}."
        except Exception as e:
            return False, f"Black box action failed: {e}"

    def replay_jump_to_session_time(self, session_num=0, session_time_seconds=0.0):
        try:
            target = max(0.0, float(session_time_seconds))
            try:
                resolved_session_num = int(session_num)
            except Exception:
                resolved_session_num = -1
            if resolved_session_num < 0:
                snap = self.get_replay_state_snapshot()
                resolved_session_num = int(snap.get("session_num", 0) or 0)

            if hasattr(self.ir, "replay_search_session_time"):
                self.ir.replay_search_session_time(int(resolved_session_num), int(round(target * 1000.0)))
            else:
                mode = self._enum_value("BroadcastMsg", "replay_search_session_time", 12)
                if hasattr(self.ir, "broadcast_msg"):
                    self.ir.broadcast_msg(mode, int(resolved_session_num), int(round(target * 1000.0)), 0)
                else:
                    return False, "Replay session-time jump is unavailable in this SDK wrapper."
            self._sleep_and_refresh(0.18)
            snap = self.get_replay_state_snapshot()
            actual = float(snap.get("session_time", 0.0))
            diff = abs(actual - target)
            if diff <= 1.0:
                return True, f"Replay jumped to {actual:.2f}s."
            return True, f"Replay jump sent toward {target:.2f}s. Current replay time is {actual:.2f}s."
        except Exception as e:
            return False, f"Replay jump failed: {e}"

    def replay_search(self, search_mode_name="next_incident"):
        try:
            mode = self._enum_value("RpySrchMode", search_mode_name, None)
            if mode is None:
                return False, f"Unknown replay search mode '{search_mode_name}'."
            before = self.get_replay_state_snapshot()
            if hasattr(self.ir, "replay_search"):
                self.ir.replay_search(mode)
            else:
                mode_id = self._enum_value("BroadcastMsg", "replay_search", 5)
                if hasattr(self.ir, "broadcast_msg"):
                    self.ir.broadcast_msg(mode_id, int(mode), 0, 0)
                else:
                    return False, "Replay search unavailable in this SDK wrapper."
            self._sleep_and_refresh(0.15)
            after = self.get_replay_state_snapshot()
            before_time = float(before.get("session_time", 0.0))
            after_time = float(after.get("session_time", 0.0))
            if abs(after_time - before_time) > 0.05:
                return True, f"Replay search: {search_mode_name}."
            return True, f"Replay search sent: {search_mode_name}."
        except Exception as e:
            return False, f"Replay search failed: {e}"

    def replay_set_playing(self, play=True):
        try:
            target_speed = 1 if play else 0
            sent = False
            if hasattr(self.ir, "replay_set_play_speed"):
                self.ir.replay_set_play_speed(int(target_speed), 0)
                sent = True
            else:
                mode_id = self._enum_value("BroadcastMsg", "replay_set_play_speed", 3)
                if hasattr(self.ir, "broadcast_msg"):
                    self.ir.broadcast_msg(mode_id, int(target_speed), 0, 0)
                    sent = True
                else:
                    return False, "Replay play control unavailable in this SDK wrapper."

            for _ in range(3):
                self._sleep_and_refresh(0.20)
                snap = self.get_replay_state_snapshot()
                state = self._replay_is_actively_playing(snap)
                if play and state:
                    return True, "Replay playing."
                if (not play) and (not state):
                    return True, "Replay paused."
                if sent and play and hasattr(self.ir, "replay_set_play_speed"):
                    self.ir.replay_set_play_speed(int(target_speed), 0)
                elif sent and play and hasattr(self.ir, "broadcast_msg"):
                    mode_id = self._enum_value("BroadcastMsg", "replay_set_play_speed", 3)
                    self.ir.broadcast_msg(mode_id, int(target_speed), 0, 0)
            return True, "Replay play command sent." if play else "Replay pause command sent."
        except Exception as e:
            return False, f"Replay play control failed: {e}"

    def replay_pause_toggle(self):
        snap = self.get_replay_state_snapshot()
        return self.replay_set_playing(not self._replay_is_actively_playing(snap))

    def replay_jump_seconds(self, delta_seconds):
        try:
            snap = self.get_replay_state_snapshot()
            current = float(snap.get("session_time", 0.0))
            target = max(0.0, current + float(delta_seconds))
            return self.replay_jump_to_session_time(int(snap.get("session_num", 0)), target)
        except Exception as e:
            return False, f"Replay time jump failed: {e}"

    def replay_jump_to_lap(self, lap_number, car_idx=None):
        try:
            current_lap = self._to_int(self.safe_get("Lap", 0), 0)
            if not hasattr(self.ir, "replay_search"):
                return False, "Replay lap jump is unavailable in this SDK wrapper."
            direction = "next_lap" if int(lap_number) >= current_lap else "prev_lap"
            mode = self._enum_value("RpySrchMode", direction, None)
            if mode is None:
                return False, "Replay lap search mode is unavailable in this SDK wrapper."
            steps = max(0, abs(int(lap_number) - current_lap))
            for _ in range(min(steps, 50)):
                self.ir.replay_search(mode)
                self._sleep_and_refresh(0.03)
            return True, f"Replay moved toward lap {lap_number}."
        except Exception as e:
            return False, f"Replay lap jump failed: {e}"

    def get_player_car_idx(self):
        return self._to_int(self.safe_get("PlayerCarIdx", -1), -1)

    def focus_on_player(self, camera_name="cockpit"):
        player_idx = self.get_player_car_idx()
        if player_idx < 0:
            return False, "Player car index is not available."
        return self.switch_camera(camera_name=camera_name, car_idx=player_idx)

    def get_current_camera_name(self):
        try:
            snap = self.get_replay_state_snapshot()
            group = int(snap.get("cam_group", -1))
            camera = int(snap.get("cam_camera", -1))
            for name, (g, c) in self.camera_presets.items():
                if int(g) == group and int(c) == camera:
                    self._last_verified_camera = name
                    return name
        except Exception:
            pass
        return self._last_verified_camera or "cockpit"

    def cycle_camera(self, direction="next", car_idx=None):
        direction = str(direction or "next").lower().strip()
        order = list(self.camera_cycle_order or ["cockpit", "tv", "chopper"])
        if not order:
            order = ["cockpit"]
        current = self.get_current_camera_name()
        try:
            idx = order.index(current)
        except ValueError:
            idx = 0
        step = 1 if direction == "next" else -1
        next_name = order[(idx + step) % len(order)]
        if car_idx is None:
            car_idx = self.get_player_car_idx()
        return self.switch_camera(camera_name=next_name, car_idx=car_idx)

    def switch_camera(self, camera_name="cockpit", car_idx=None):
        try:
            camera_name = (camera_name or "cockpit").lower().strip().replace(" ", "_")
            group, camera = self.camera_presets.get(camera_name, self.camera_presets["cockpit"])
            if car_idx is None:
                car_idx = int(self.safe_get("CamCarIdx", self.safe_get("PlayerCarIdx", 0)) or 0)

            focus_position = self._resolve_camera_position(car_idx)
            focus_number = self._resolve_camera_number(car_idx)
            attempts = []
            if focus_position is not None:
                attempts.append(("pos", int(focus_position)))
            if focus_number is not None:
                attempts.append(("num", int(focus_number)))
            if not attempts and car_idx is not None and int(car_idx) >= 0:
                attempts.append(("num", int(car_idx)))

            sent = False
            for mode, target in attempts:
                try:
                    if mode == "pos" and hasattr(self.ir, "cam_switch_pos"):
                        self.ir.cam_switch_pos(int(target), int(group), int(camera))
                        sent = True
                    elif mode == "num" and hasattr(self.ir, "cam_switch_num"):
                        self.ir.cam_switch_num(int(target), int(group), int(camera))
                        sent = True
                    elif mode == "pos" and hasattr(self.ir, "broadcast_msg"):
                        mode_id = self._enum_value("BroadcastMsg", "cam_switch_pos", 0)
                        self.ir.broadcast_msg(mode_id, int(target), int(group), int(camera))
                        sent = True
                    elif mode == "num" and hasattr(self.ir, "broadcast_msg"):
                        mode_id = self._enum_value("BroadcastMsg", "cam_switch_num", 1)
                        self.ir.broadcast_msg(mode_id, int(target), int(group), int(camera))
                        sent = True
                except Exception:
                    continue

                self._sleep_and_refresh(0.16)
                snap = self.get_replay_state_snapshot()
                cam_ok = int(snap.get("cam_group", -1)) == int(group) and int(snap.get("cam_camera", -1)) == int(camera)
                if cam_ok:
                    self._last_verified_camera = camera_name
                    return True, f"Camera switched to {camera_name.replace('_', ' ')}."

            if not sent:
                return False, "Camera switch unavailable because focus target could not be resolved."

            self._last_verified_camera = camera_name
            return True, f"Camera switch sent to {camera_name.replace('_', ' ')}."
        except Exception as e:
            return False, f"Camera switch failed: {e}"

    def focus_car_idx(self, car_idx, camera_name="cockpit"):
        return self.switch_camera(camera_name=camera_name, car_idx=car_idx)

    def focus_leader(self, camera_name="cockpit"):
        try:
            positions = self.safe_get('CarIdxPosition', []) or []
            track_surface = self.safe_get('CarIdxTrackSurface', []) or []
            best_idx = None
            best_pos = 10**9
            for idx, pos in enumerate(positions):
                if pos is None or pos <= 0:
                    continue
                if track_surface and idx < len(track_surface) and track_surface[idx] == 0:
                    continue
                if int(pos) < best_pos:
                    best_pos = int(pos)
                    best_idx = idx
            if best_idx is None:
                return False, "Leader car index is not available."
            return self.focus_car_idx(best_idx, camera_name=camera_name)
        except Exception as e:
            return False, f"Leader focus failed: {e}"

    def _issue_multiple_pit_commands(self, commands, value=0):
        """Send a small batch of pit commands and return (ok, failed_message)."""
        failures = []
        for command_name in list(commands or []):
            ok, msg = self.issue_pit_command(command_name, value)
            if not ok:
                failures.append(msg)
        if failures:
            return False, failures[0]
        return True, "Pit service commands sent."

    def parse_direct_pit_voice_command(self, text, pit_strategy_snapshot):
        t = text.lower().strip()
        t = t.replace("tyres", "tires").replace("tyre", "tire")

        # Fuel: explicit OFF/CLEAR must be checked before generic auto-fuel wording.
        if any(x in t for x in [
            "no auto fuel", "auto fuel off", "turn off auto fuel", "disable auto fuel",
            "clear auto fuel", "stop auto fuel", "do not auto fuel", "don't auto fuel",
        ]):
            ok, msg = self.issue_pit_command("clear_fuel")
            return "Auto fuel cleared." if ok else msg

        if any(x in t for x in ["auto fuel", "fuel to the end", "fuel me to the end"]):
            if pit_strategy_snapshot and pit_strategy_snapshot.get("fuel_needed_to_finish"):
                req = pit_strategy_snapshot["fuel_needed_to_finish"] + 2.0
                ok, msg = self.issue_pit_command("fuel", int(round(req)))
                return f"Auto fuel calculated. Adding {req:.1f} liters." if ok else msg
            return "Cannot calculate auto fuel. Need valid fuel average and laps remaining."

        if any(x in t for x in ["clear all pit", "clear pit", "clear service"]):
            ok, msg = self.issue_pit_command("clear")
            return "Pit service cleared." if ok else msg

        if any(x in t for x in [
            "clear tires", "no tires", "don't change tires", "do not change tires",
            "leave tires", "skip tires", "no tire change",
        ]):
            ok, msg = self.issue_pit_command("clear_tires")
            return "Tire service cleared." if ok else msg

        if any(x in t for x in ["windshield on", "tear off", "clean windshield"]):
            ok, msg = self.issue_pit_command("ws")
            return "Windshield service requested." if ok else msg
        if any(x in t for x in ["windshield off", "clear windshield"]):
            ok, msg = self.issue_pit_command("clear_ws")
            return "Windshield service cleared." if ok else msg
        if any(x in t for x in ["fast repair on", "use fast repair", "i need a fast repair"]):
            ok, msg = self.issue_pit_command("fr")
            return "Fast repair requested." if ok else msg
        if any(x in t for x in ["fast repair off", "clear fast repair"]):
            ok, msg = self.issue_pit_command("clear_fr")
            return "Fast repair cleared." if ok else msg

        fuel_match = re.search(r'(?:add|set)\s+fuel\s+(?:to\s+)?(\d+(?:\.\d+)?)', t)
        if fuel_match:
            liters = float(fuel_match.group(1))
            ok, msg = self.issue_pit_command("fuel", int(round(liters)))
            return f"Pit fuel request updated to {liters:.1f} liters." if ok else msg
        if any(x in t for x in ["clear fuel", "no fuel", "don't refuel", "do not refuel"]):
            ok, msg = self.issue_pit_command("clear_fuel")
            return "Fuel service cleared." if ok else msg

        # Tire requests. iRacing pit_command uses LF/RF/LR/RR service commands; value 0 preserves current setup/default.
        pressure_match = re.search(r'(?:to\s+)?(\d+(?:\.\d+)?)\s*(?:kpa|psi)?', t)
        pressure_value = int(round(float(pressure_match.group(1)))) if pressure_match else 0

        tire_groups = [
            (["change all tires", "take all tires", "all four tires", "four tires", "change tires", "let's change tires", "lets change tires"], ["lf", "rf", "lr", "rr"], "Four tires requested."),
            (["left side tires", "left tires"], ["lf", "lr"], "Left side tires requested."),
            (["right side tires", "right tires"], ["rf", "rr"], "Right side tires requested."),
            (["front tires"], ["lf", "rf"], "Front tires requested."),
            (["rear tires"], ["lr", "rr"], "Rear tires requested."),
            (["left front tire", "change left front", "lf tire"], ["lf"], "Left front requested."),
            (["right front tire", "change right front", "rf tire"], ["rf"], "Right front requested."),
            (["left rear tire", "change left rear", "lr tire"], ["lr"], "Left rear requested."),
            (["right rear tire", "change right rear", "rr tire"], ["rr"], "Right rear requested."),
        ]
        for phrases, commands, confirmation in tire_groups:
            if any(phrase in t for phrase in phrases):
                ok, msg = self._issue_multiple_pit_commands(commands, pressure_value)
                return confirmation if ok else msg

        return None

    def parse_direct_sim_command(self, text, command_context=None):
        t = (text or "").lower().strip()
        ctx = command_context or {}

        # Auto FFB (SDK can set max force directly; UI Auto button itself is not exposed in pyirsdk)
        if "auto ffb" in t or "set auto force feedback" in t or "set auto force" in t:
            target = ctx.get("ffb_target_nm")
            if target is None:
                return "Need a few loaded corners first before I can set a deterministic FFB target."
            ok, msg = self.set_max_force_ffb(float(target))
            return msg if ok else msg

        # Black box routing
        if "show black box" in t or "show the black box" in t or any(k in t for k in ["show relative", "show standings", "show fuel", "show in car adjustments", "show in-car adjustments", "show tires", "show tire info", "show lap timing", "show radio", "show graphics", "show graphic", "show graphics adjustments", "show graphic adjustments"]):
            box_aliases = {
                "relative": "relative",
                "standings": "standings",
                "fuel": "fuel",
                "lap timing": "lap_timing",
                "tires": "tires",
                "tire info": "tire_info",
                "pit adjustments": "pit_adjustments",
                "pit stop adjustments": "pit_adjustments",
                "in car adjustments": "incar_adjustments",
                "in-car adjustments": "incar_adjustments",
                "mirror": "mirror",
                "radio": "radio",
                "weather": "weather",
                "graphics": "graphics_adjustments",
                "graphic": "graphics_adjustments",
                "graphics adjustments": "graphics_adjustments",
                "graphic adjustments": "graphics_adjustments",
            }
            for phrase, box in box_aliases.items():
                if phrase in t:
                    ok, msg = self.show_black_box(box)
                    return msg
            # explicit black box name after command
            m = re.search(r'show(?: the)? black box\s+([a-z0-9 \-]+)', t)
            if m:
                raw = m.group(1).strip().replace('-', ' ')
                if raw in box_aliases:
                    ok, msg = self.show_black_box(box_aliases[raw])
                    return msg
            return None

        if any(x in t for x in ["next black box", "black box next", "next page", "next blackbox"]):
            return self.cycle_black_box("next")[1]
        if any(x in t for x in ["previous black box", "last black box", "black box previous", "black box back", "previous page", "prev black box"]):
            return self.cycle_black_box("previous")[1]

        if any(x in t for x in ["black box up", "select previous black box", "move up black box"]):
            return self.black_box_adjust("select_previous")[1]
        if any(x in t for x in ["increase black box", "increment black box", "black box increase"]):
            return self.black_box_adjust("increment")[1]
        if any(x in t for x in ["decrease black box", "decrement black box", "black box decrease"]):
            return self.black_box_adjust("decrement")[1]
        if any(x in t for x in ["toggle black box", "select black box", "black box toggle"]):
            return self.black_box_adjust("toggle")[1]

        # Replay controls
        if "pause replay" in t or ("pause" in t and "replay" in t):
            return self.replay_set_playing(False)[1]
        if "play replay" in t or ("resume replay" in t):
            return self.replay_set_playing(True)[1]
        if "next incident" in t:
            return self.replay_search("next_incident")[1]
        if "previous incident" in t or "last incident" in t:
            return self.replay_search("prev_incident")[1]
        if "next lap" in t and "replay" in t:
            return self.replay_search("next_lap")[1]
        if "previous lap" in t and "replay" in t:
            return self.replay_search("prev_lap")[1]
        return None

    def get_session_info(self):
        return {
            'WeekendInfo': self.safe_get('WeekendInfo', {}),
            'DriverInfo': self.safe_get('DriverInfo', {}),
            'PlayerCarIdx': self._to_int(self.safe_get('PlayerCarIdx', -1), -1),
            'SessionLapsRemainEx': self.safe_get('SessionLapsRemainEx', -1),
            'SessionTimeRemain': self._to_float(self.safe_get('SessionTimeRemain', 0.0), 0.0)
        }

    def get_racecraft_data(self):
        return {
            'CarIdxLapDistPct': self.safe_get('CarIdxLapDistPct', []),
            'CarIdxLap': self.safe_get('CarIdxLap', []),
            'CarIdxTrackSurface': self.safe_get('CarIdxTrackSurface', []),
            'CarIdxF2Time': self.safe_get('CarIdxF2Time', []),
            'CarIdxB2Time': self.safe_get('CarIdxB2Time', []),
            'CarIdxPosition': self.safe_get('CarIdxPosition', []),
            'CarIdxClassPosition': self.safe_get('CarIdxClassPosition', []),
            'CarIdxOnPitRoad': self.safe_get('CarIdxOnPitRoad', []),
            'CarIdxClass': self.safe_get('CarIdxClass', []),
        }