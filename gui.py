# gui.py
"""
VALOR GUI — MISSION BRIEF PASS

Reimagined live UI focused on Valor as the driver's race-engineer voice:
status rail, mission-control transcript, coaching rail, full-width map,
and quiet progression footer.

Drop-in replacement: constructor, public methods, key widget attributes,
and callback wiring are preserved for main.py.
"""
import math
import json
import os
import re
import sys
import time
import tkinter as tk
from tkinter import ttk, scrolledtext
import tkinter.font as tkfont
from datetime import datetime
import numpy as np

from config import Config

# UPDATER_PATCH_BUILD_GUI_U4_FINAL_2026_05_13

# ═══════════════════════════════════════════════
# DESIGN SYSTEM — Mission Brief / Pit Wall
# ═══════════════════════════════════════════════
_C = {
    "void":        "#04060c",
    "bg":          "#080b13",
    "surface":     "#0e131e",
    "surface_2":   "#121826",
    "panel":       "#0e131e",
    "elevated":    "#171f30",
    "tile_alt":    "#0a0f19",

    "hairline":    "#1a2230",
    "hairline_hot":"#2a3650",
    "border":      "#1a2230",
    "border_hot":  "#2a3650",

    "red":         "#ff2230",
    "red_hot":     "#ff4858",
    "red_dim":     "#1c0408",
    "cyan":        "#22d3ee",
    "cyan_dim":    "#04222e",
    "cyan_soft":   "#0c2c3a",
    "green":       "#2ee08f",
    "green_dim":   "#03261a",
    "amber":       "#ffb74a",
    "amber_dim":   "#241906",
    "purple":      "#a78bfa",
    "purple_dim":  "#160d28",

    "white":       "#eef2f9",
    "slate":       "#9aabc4",
    "steel":       "#6a7c95",
    "ghost":       "#465468",
    "ghost_dim":   "#2c3648",
}

# Legacy globals retained because a few drawing helpers still use them.
_FONT_LABEL      = ("Consolas", 9, "bold")
_FONT_LABEL_TINY = ("Consolas", 7)
_FONT_BODY       = ("Segoe UI", 11)
_FONT_BODY_SM    = ("Segoe UI", 10)
_FONT_MONO       = ("Consolas", 10)
_FONT_MONO_SM    = ("Consolas", 9)
_FONT_COACH      = ("Segoe UI", 12)
_FONT_HEADLINE   = ("Segoe UI", 16, "bold")
_FONT_HEADLINE_LG = ("Segoe UI", 20, "bold")

_DISPLAY = None
_BODY = None
_MONO = None
_SERIF = None
_BRAND = None

def _pick_family(candidates):
    try:
        available = set(tkfont.families())
        for family in candidates:
            if family in available:
                return family
    except Exception:
        pass
    return candidates[-1]

def _resolve_fonts():
    global _DISPLAY, _BODY, _MONO, _SERIF, _BRAND
    if _DISPLAY is not None:
        return
    _DISPLAY = _pick_family([
        "Bahnschrift Condensed", "Bahnschrift", "Segoe UI Semibold", "Segoe UI", "Arial"
    ])
    _BODY = _pick_family([
        "Segoe UI Variable Display", "Segoe UI", "Arial", "Helvetica"
    ])
    _MONO = _pick_family([
        "Cascadia Mono", "Consolas", "JetBrains Mono", "Courier New", "Courier"
    ])
    _SERIF = _pick_family([
        "Sitka Display", "Cambria", "Georgia", "Times New Roman", "Times"
    ])
    _BRAND = _pick_family([
        "Impact", "Bahnschrift Condensed", "Segoe UI Black", "Arial Black", "Arial"
    ])

class ValorGUI:
    def __init__(self, root, start_callback, stop_callback, copy_keys_callback,
                 map_click_callback=None, quick_action_callback=None,
                 suggested_question_callback=None):
        self.root = root
        self.root.title(Config.APP_TITLE)
        self.root.geometry(Config.WINDOW_GEOMETRY)
        self.root.minsize(*Config.MIN_SIZE)
        self.root.configure(bg=_C["bg"])
        self._apply_window_icon()

        _resolve_fonts()
        self._init_font_objects()

        self.start_callback = start_callback
        self.stop_callback = stop_callback
        self.copy_keys_callback = copy_keys_callback
        self.map_click_callback = map_click_callback
        self.quick_action_callback = quick_action_callback
        self.suggested_question_callback = suggested_question_callback

        # ── Variables (unchanged contract) ──
        self.api_key = tk.StringVar()
        self.access_key = tk.StringVar()
        self.access_key_visible = tk.BooleanVar(value=False)
        self.ptt_key = tk.StringVar(value=Config.DEFAULT_PTT_KEY)
        self.ptt_input_status_var = tk.StringVar(value="Wheel PTT: Not bound")
        self.selected_voice = tk.StringVar(value=getattr(Config, "VOICE_ACTOR", "onyx"))
        try:
            _initial_tts_percent = int(round(float(getattr(Config, "TTS_VOLUME", 1.0)) * 100.0))
        except Exception:
            _initial_tts_percent = 100
        _initial_tts_percent = max(0, min(100, _initial_tts_percent))
        self.tts_volume_percent_var = tk.DoubleVar(value=_initial_tts_percent)
        self.tts_volume_label_var = tk.StringVar(value=f"{_initial_tts_percent}%")
        self._tts_volume_after_id = None
        self._last_tts_volume_sent = None
        self._suppress_tts_volume_emit = False
        self.coaching_loop_enabled_var = tk.BooleanVar(value=bool(getattr(Config, "COACHING_LOOP_SPOKEN_ENABLED_DEFAULT", True)))
        self.coaching_loop_button = None
        self.mic_device_display_var = tk.StringVar(value="Windows Default Input")
        self.mic_status_detail_var = tk.StringVar(value="Mic: checking")
        self.mic_device_combo = None
        self._mic_device_display_to_value = {}
        self.course_mode_var = tk.StringVar(value=getattr(Config, "DEFAULT_COURSE_MODE", "Auto"))
        self.course_mode_status_var = tk.StringVar(value="Mode: Auto / Detected Unknown / Effective Road")

        # Race Ready Check: a launch-readiness panel that only appears when a
        # required local setup item is missing. It intentionally does not check
        # active iRacing session/baseline state, so it works before Connect.
        self.race_ready_summary_var = tk.StringVar(value="Race Ready Check")
        self.race_ready_subtext_var = tk.StringVar(value="")
        self._race_ready_change_after_id = None
        self._race_ready_rows = []

        # App update card is hidden unless main.py reports a newer verified
        # desktop release. It is intentionally separate from baseline/data
        # update status and does not occupy layout space when hidden.
        self.app_update_shell = None
        self.app_update_card = None
        self.app_update_title_var = tk.StringVar(value="VALOR UPDATE")
        self.app_update_summary_var = tk.StringVar(value="")
        self.app_update_notes_var = tk.StringVar(value="")
        self.app_update_button = None

        self.driver_name = tk.StringVar(value=getattr(Config, "DEFAULT_DRIVER_NAME", ""))
        self.use_driver_name = tk.BooleanVar(value=getattr(Config, "USE_DRIVER_NAME_DEFAULT", False))

        self.app_mode = tk.StringVar(value="LIVE")
        self.ui_state = tk.StringVar(value="SYSTEM OFFLINE")
        self.last_main_message = tk.StringVar(value="Awaiting connection.")
        self.sub_status_message = tk.StringVar(value="Telemetry offline")

        self.track_key_var = tk.StringVar(value="unknown")
        self.combo_key_var = tk.StringVar(value="unknown")

        self.ribbon_session_var  = tk.StringVar(value="Session: --")
        self.ribbon_track_var    = tk.StringVar(value="Track: --")
        self.ribbon_car_var      = tk.StringVar(value="Car: --")
        self.ribbon_baseline_var = tk.StringVar(value="Baseline: Missing")
        self.ribbon_sdk_var      = tk.StringVar(value="SDK: Offline")
        self.ribbon_mic_var      = tk.StringVar(value="Mic: --")
        self.ribbon_voice_var    = tk.StringVar(value="Voice: --")

        self.track_name_var    = tk.StringVar(value="--")
        self.car_name_var      = tk.StringVar(value="--")
        self.session_name_var  = tk.StringVar(value="--")
        self.baseline_var      = tk.StringVar(value="Missing")
        self.target_pace_var   = tk.StringVar(value="--")

        self.target_turn_var       = tk.StringVar(value="No active target")
        self.target_root_cause_var = tk.StringVar(value="--")
        self.target_action_var     = tk.StringVar(value="Live now — first coaching target is arming.")
        self.target_loss_var       = tk.StringVar(value="--")

        self.detail_visible_var    = tk.StringVar(value="--")
        self.detail_root_var       = tk.StringVar(value="--")
        self.detail_reason_var     = tk.StringVar(value="--")
        self.detail_goal_pace_var  = tk.StringVar(value="--")
        # Kept for interface compatibility only. Not displayed in the Mission Brief UI.
        self.detail_confidence_var = tk.StringVar(value="--")

        self.snap_position_var    = tk.StringVar(value="P--")
        self.snap_gap_ahead_var   = tk.StringVar(value="--")
        self.snap_gap_behind_var  = tk.StringVar(value="--")
        self.snap_trend_ahead_var  = tk.StringVar(value="--")
        self.snap_trend_behind_var = tk.StringVar(value="--")
        self.snap_avg_pace_var    = tk.StringVar(value="--")
        self.snap_incidents_var   = tk.StringVar(value="--")

        # Film room
        self.review_headline_var = tk.StringVar(value="Replay not active")
        self.review_subtext_var  = tk.StringVar(value="Open a replay or pause a moment to review it.")
        self.replay_state_var    = tk.StringVar(value="State: --")
        self.replay_lap_var      = tk.StringVar(value="Lap: --")
        self.replay_time_var     = tk.StringVar(value="Time: --")
        self.replay_event_var    = tk.StringVar(value="Focused Event: --")
        self.replay_car_var      = tk.StringVar(value="Focused Car: --")
        self.replay_camera_var   = tk.StringVar(value="Camera: --")

        self.kpi_best_lap_var   = tk.StringVar(value="--")
        self.kpi_most_lost_var  = tk.StringVar(value="--")
        self.kpi_root_trend_var = tk.StringVar(value="--")
        self.kpi_net_var        = tk.StringVar(value="--")
        self.kpi_inc_var        = tk.StringVar(value="--")
        self.film_review_focus_var = tk.StringVar(value="Viewing: --")
        self.film_worst_1_var = tk.StringVar(value="1) --")
        self.film_worst_2_var = tk.StringVar(value="2) --")
        self.film_worst_3_var = tk.StringVar(value="3) --")
        self.film_moment_1_var = tk.StringVar(value="1) --")
        self.film_moment_2_var = tk.StringVar(value="2) --")
        self.film_moment_3_var = tk.StringVar(value="3) --")
        self.film_coaching_eyes_var = tk.StringVar(value="Coaching Eyes: off")
        self.film_eyes_1_var = tk.StringVar(value="No insights yet.")
        self.film_eyes_2_var = tk.StringVar(value="")
        self.film_eyes_3_var = tk.StringVar(value="")

        # Team Hub
        self.team_status_var = tk.StringVar(value="Team Hub: not connected")
        self.team_name_var = tk.StringVar(value="No team selected")
        self.team_session_var = tk.StringVar(value="No Track Session selected")
        self.team_goal_var = tk.StringVar(value="Goal: --")
        self.team_reference_var = tk.StringVar(value="Reference: Valor Official Baseline")
        self.team_sync_var = tk.StringVar(value="Cloud sync: local fallback")
        self.team_baselines_var = tk.StringVar(value="No active team baselines yet.")
        self.team_driver_cards_var = tk.StringVar(value="No driver cards yet.")
        self.team_leaderboard_var = tk.StringVar(value="No leaderboard yet.")
        self.team_insights_var = tk.StringVar(value="Team insights will appear after shared baselines or completed Team Drive laps.")
        self._team_context = {}

        self.prog_mastery_var      = tk.StringVar(value="--")
        self.prog_consistency_var  = tk.StringVar(value="--")
        self.prog_cleanliness_var  = tk.StringVar(value="--")
        self.prog_braking_var      = tk.StringVar(value="--")
        self.prog_exit_var         = tk.StringVar(value="--")
        self.prog_mid_var          = tk.StringVar(value="--")
        self.prog_trend_var        = tk.StringVar(value="Trend: --")
        self.prog_strength_var     = tk.StringVar(value="Strongest: --")
        self.prog_weakness_var     = tk.StringVar(value="Weakest: --")
        self.prog_focus_var        = tk.StringVar(value="Next Focus: --")
        self.prog_recent_var       = tk.StringVar(value="Recent Sessions: --")
        self.prog_best_laps_var    = tk.StringVar(value="--")
        self.prog_pace_window_var  = tk.StringVar(value="--")
        self.prog_worst_turns_var  = tk.StringVar(value="--")
        self.prog_notes_var        = tk.StringVar(value="--")

        self.telemetry_tab_active = tk.StringVar(value="Speed")

        # Overlay launcher profile. These are driver-facing preferences for the
        # main UI controller: OPEN SET opens only enabled assets, while disabled
        # assets stay closed. The real persistence lives in overlay_engine.py's
        # layout file; main.py syncs it into these variables at startup.
        self.overlay_asset_defs = [
            ("aura", "Aura"),
            ("steer", "Steer"),
            ("coach", "Brake"),
            ("radar", "Radar"),
            ("map", "Map"),
            ("delta", "Delta"),
            ("standings", "Race"),
            ("relative", "Relative"),
            ("battle", "Battle"),
            ("radio", "Radio"),
            ("tow", "Tow"),
        ]
        try:
            _overlay_default_enabled = not bool(getattr(Config, "OVERLAY_FRESH_INSTALL_DEFAULTS_OFF", True))
        except Exception:
            _overlay_default_enabled = False
        self.overlay_enabled_vars = {
            asset_id: tk.BooleanVar(value=bool(_overlay_default_enabled))
            for asset_id, _label in self.overlay_asset_defs
        }
        self.overlay_profile_status_var = tk.StringVar(
            value="Overlay set: all armed" if _overlay_default_enabled else "Overlay set: none selected"
        )

        # Pulse Coach: audio braking cues that live with the overlay controller.
        # Main.py owns actual tone playback; GUI only exposes settings/help.
        self.pulse_coach_enabled_var = tk.BooleanVar(value=False)
        self.pulse_coach_style_var = tk.StringVar(value="Clean")
        self.pulse_coach_volume_var = tk.StringVar(value="Normal")
        self.pulse_coach_status_var = tk.StringVar(value="Pulse Coach: off")
        self.pulse_coach_style_choices = ["Clean", "Race", "Arcade"]
        self.pulse_coach_volume_choices = ["Low", "Normal", "High"]

        # Map state
        self._map_turns        = []
        self._map_current_pct  = None
        self._map_replay_pct   = None
        self._map_target_turn  = None
        self._map_selected_turn = None
        self._map_mode         = "live"
        self._geometry_df      = None
        self._map_static_cache = {}
        self._drawn_map_points = []

        # Telemetry state
        self._film_user_df = None
        self._film_base_df = None
        self._film_turn    = None
        self._film_worst_rows = []
        self._film_worst_widgets = []
        self._film_eyes_rows = []
        self._film_eyes_widgets = []

        # Resize / live-GUI coalescing. The overlays are the fast HUD;
        # the main Tk window is deliberately governed so telemetry cannot
        # flood Tk's single UI thread while connected.
        self._scroll_after_id = None
        self._last_vp_w = 0
        self._last_scroll_bbox = None
        self._ui_interaction_until = 0.0
        self._root_last_geometry_sig = None
        self._root_configure_after_id = None
        self._ui_resize_settle_job = None

        self._pending_session_snapshot = None
        self._session_snapshot_job = None
        self._last_session_snapshot_apply = 0.0

        self._pending_ribbon_update = {}
        self._ribbon_update_job = None
        self._last_ribbon_apply = 0.0

        self._pending_track_session = None
        self._track_session_job = None
        self._last_track_session_apply = 0.0

        self._current_app_mode_request = None
        self._last_target_ui_key = None

        # Tutorial / onboarding UI state. The tutorial is a help layer only; it
        # highlights existing widgets without changing telemetry, PTT routing,
        # overlay drawing, or Film Room logic.
        self.tutorial_targets = {}
        self._tutorial_highlight_widget = None
        self._tutorial_highlight_original = None

        self._map_draw_job = None
        self._map_last_draw_at = 0.0
        self._map_last_request_sig = None
        self._pending_map_request = None
        self._map_apply_job = None
        self._map_resize_settle_job = None
        self._map_skipped_interaction_draws = 0
        self._map_debug_last_log = 0.0

        self._build_ui()
        self._bind_race_ready_field_traces()
        self._bind_main_ui_interaction_guards()
        self.set_app_mode("live")

    def _init_font_objects(self):
        self.F = {
            "brand":       (_BRAND, 38),
            "label_xs":    (_DISPLAY, 8),
            "label_sm":    (_DISPLAY, 9),
            "label":       (_DISPLAY, 10),
            "label_lg":    (_DISPLAY, 14),
            "body_xs":     (_BODY, 9),
            "body_sm":     (_BODY, 10),
            "body":        (_BODY, 11),
            "body_md":     (_BODY, 12),
            "body_bold":   (_BODY, 11, "bold"),
            "headline":    (_BODY, 17, "bold"),
            "headline_lg": (_BODY, 22, "bold"),
            "display_lg":  (_DISPLAY, 28, "bold"),
            "display":     (_DISPLAY, 20, "bold"),
            "mono_xs":     (_MONO, 8),
            "mono_sm":     (_MONO, 9),
            "mono":        (_MONO, 10),
            "mono_md":     (_MONO, 12),
            "digit_sm":    (_MONO, 14, "bold"),
            "digit_md":    (_MONO, 22, "bold"),
            "digit_lg":    (_MONO, 36, "bold"),
            "digit_xl":    (_MONO, 48, "bold"),
            "serif_call":  (_SERIF, 19, "italic"),
            "serif_call_lg": (_SERIF, 22, "italic"),
            "serif_attr":  (_SERIF, 10, "italic"),
        }

    # ═══════════════════════════════════════════════
    # HELPERS
    # ═══════════════════════════════════════════════
    # ═══════════════════════════════════════════════
    # TUTORIAL HIGHLIGHT SUPPORT
    # ═══════════════════════════════════════════════
    def _refresh_tutorial_targets(self):
        """Register stable UI targets for Valor Tutorial highlighting.

        This is intentionally best-effort. Missing targets simply mean that a
        tutorial step opens without a spotlight; no racing feature depends on it.
        """
        targets = {}
        mapping = {
            "header": "header_frame",
            "ribbon": "ribbon_frame",
            "settings": "settings_frame",
            "access_key": "access_key_frame",
            "connect": "top_connect_btn",
            "ptt": "ptt_frame",
            "audio": "settings_frame",
            "overlays": "overlay_box_frame",
            "pulse_coach": "pulse_coach_frame",
            "race_ready": "race_ready_shell",
            "status_rail": "status_rail_frame",
            "race_snapshot": "status_rail_frame",
            "mission_control": "mission_control_frame",
            "live_coaching": "coaching_rail_frame",
            "target": "coaching_rail_frame",
            "target_turn": "coaching_rail_frame",
            "coaching": "coaching_rail_frame",
            "track_map": "track_map_frame",
            "progression": "progression_frame",
            "film_room": "film_body_frame",
            "film_context": "film_context_frame",
            "film_telemetry": "film_telemetry_frame",
            "film_map": "film_map_frame",
            "film_debrief": "film_debrief_frame",
            "film_tools": "film_tools_frame",
            "film_worst": "film_worst_frame",
            "three_worst": "film_worst_frame",
            "film_moments": "film_moments_frame",
            "moments": "film_moments_frame",
            "film_eyes": "film_eyes_frame",
            "eyes": "film_eyes_frame",
        }
        for key, attr in mapping.items():
            try:
                widget = getattr(self, attr, None)
                if widget is not None:
                    targets[key] = widget
            except Exception:
                pass
        self.tutorial_targets = targets
        return targets

    def get_tutorial_target(self, key):
        try:
            if not getattr(self, "tutorial_targets", None):
                self._refresh_tutorial_targets()
            return self.tutorial_targets.get(str(key or "").strip())
        except Exception:
            return None

    def clear_tutorial_highlight(self):
        widget = getattr(self, "_tutorial_highlight_widget", None)
        original = getattr(self, "_tutorial_highlight_original", None)
        if widget is not None and isinstance(original, dict):
            try:
                if widget.winfo_exists():
                    for opt, value in original.items():
                        try:
                            widget.configure(**{opt: value})
                        except Exception:
                            pass
            except Exception:
                pass
        self._tutorial_highlight_widget = None
        self._tutorial_highlight_original = None

    def highlight_tutorial_target(self, key):
        try:
            self.clear_tutorial_highlight()
            widget = self.get_tutorial_target(key)
            if widget is None:
                return False
            self._scroll_widget_into_view(widget)
            original = {}
            for opt in ("highlightthickness", "highlightbackground", "highlightcolor"):
                try:
                    original[opt] = widget.cget(opt)
                except Exception:
                    pass
            try:
                widget.configure(highlightthickness=3, highlightbackground=_C["red_hot"], highlightcolor=_C["cyan"])
            except Exception:
                try:
                    widget.configure(highlightbackground=_C["red_hot"])
                except Exception:
                    pass
            try:
                widget.tkraise()
            except Exception:
                pass
            self._tutorial_highlight_widget = widget
            self._tutorial_highlight_original = original
            try:
                self._flash_tutorial_target(widget, 0)
            except Exception:
                pass
            return True
        except Exception:
            return False

    def _flash_tutorial_target(self, widget, count=0):
        try:
            if widget is None or not widget.winfo_exists() or widget is not getattr(self, "_tutorial_highlight_widget", None):
                return
            color = _C["cyan"] if int(count) % 2 else _C["red_hot"]
            try:
                widget.configure(highlightbackground=color, highlightcolor=color)
            except Exception:
                pass
            if int(count) < 5:
                self.root.after(180, lambda: self._flash_tutorial_target(widget, int(count) + 1))
        except Exception:
            pass

    def _scroll_widget_into_view(self, widget):
        try:
            if widget is None:
                return
            self.root.update_idletasks()
            canvas = getattr(self, "scroll_canvas", None)
            viewport = getattr(self, "viewport", None)
            if canvas is None or viewport is None:
                return
            bbox = canvas.bbox("all")
            if not bbox:
                return
            content_h = max(1, int(bbox[3] - bbox[1]))
            canvas_h = max(1, int(canvas.winfo_height()))
            if content_h <= canvas_h:
                return
            widget_top = int(widget.winfo_rooty())
            viewport_top = int(viewport.winfo_rooty())
            current_canvas_y = float(canvas.canvasy(0))
            desired = current_canvas_y + (widget_top - viewport_top) - 90
            frac = max(0.0, min(1.0, desired / float(max(1, content_h - canvas_h))))
            canvas.yview_moveto(frac)
        except Exception:
            pass

    def _format_time_value(self, value, decimals=3):
        if value in [None, "", "--", "Unknown", "Unavailable"]:
            return "--"
        try:
            if isinstance(value, str):
                text = value.strip()
                if text.lower().endswith("s") and text.count(":") == 0:
                    text = text[:-1].strip()
                if ":" in text:
                    mins, secs = text.split(":", 1)
                    total = int(mins) * 60.0 + float(secs)
                else:
                    total = float(text)
            else:
                total = float(value)
            mins = int(total // 60)
            secs = total - mins * 60
            if mins > 0:
                return f"{mins}:{secs:06.{decimals}f}"
            return f"{secs:.{decimals}f}"
        except Exception:
            return str(value)

    def _set_var_if_changed(self, var, value):
        try:
            value = str(value)
            if var.get() != value:
                var.set(value)
                return True
        except Exception:
            try:
                var.set(str(value))
                return True
            except Exception:
                pass
        return False

    def _ui_cfg(self, name, default):
        try:
            return float(getattr(Config, name, default))
        except Exception:
            return float(default)

    def _mark_ui_interaction(self, hold_sec=None):
        try:
            hold = self._ui_cfg("GUI_INTERACTION_HOLD_SEC", 0.45) if hold_sec is None else float(hold_sec)
            until = time.time() + max(0.05, hold)
            self._ui_interaction_until = max(float(getattr(self, "_ui_interaction_until", 0.0) or 0.0), until)
            # OverlayEngine reads this root attribute so overlay canvas redraws can
            # pause while the main Tk window is being moved/resized/scrolled.
            try:
                setattr(self.root, "_valor_main_ui_interacting_until", self._ui_interaction_until)
            except Exception:
                pass
        except Exception:
            pass

    def _is_ui_interacting(self):
        try:
            return time.time() < float(getattr(self, "_ui_interaction_until", 0.0) or 0.0)
        except Exception:
            return False

    def _bind_main_ui_interaction_guards(self):
        """Mark short interaction windows so expensive Tk redraws can debounce.

        These bindings do not consume the events. They only set a timestamp used by
        the map/scroll/update governors. Root <Configure> is filtered to the root
        widget so child configure storms do not keep the app in resize mode.
        """
        try:
            self.root.bind("<Configure>", self._on_root_configure_guard, add="+")
            for seq in ("<ButtonPress-1>", "<B1-Motion>", "<ButtonRelease-1>", "<MouseWheel>", "<Shift-MouseWheel>", "<Button-4>", "<Button-5>"):
                self.root.bind_all(seq, self._on_any_ui_interaction_guard, add="+")
        except Exception:
            pass

    def _on_any_ui_interaction_guard(self, _event=None):
        try:
            self._mark_ui_interaction(self._ui_cfg("GUI_INTERACTION_HOLD_SEC", 0.45))
        except Exception:
            pass

    def _on_root_configure_guard(self, event=None):
        try:
            if event is not None and getattr(event, "widget", None) is not self.root:
                return
            sig = None
            try:
                sig = self.root.winfo_geometry()
            except Exception:
                sig = f"{getattr(event, 'width', 0)}x{getattr(event, 'height', 0)}"
            if sig and sig == getattr(self, "_root_last_geometry_sig", None):
                return
            self._root_last_geometry_sig = sig
            self._mark_ui_interaction(self._ui_cfg("GUI_INTERACTION_HOLD_SEC", 0.45))
            # A root resize/move can invalidate multiple canvases. Defer one final
            # map redraw until the geometry settles instead of redrawing per pixel.
            try:
                if self._ui_resize_settle_job is not None:
                    self.root.after_cancel(self._ui_resize_settle_job)
            except Exception:
                pass
            try:
                delay = int(self._ui_cfg("GUI_RESIZE_SETTLE_SEC", 0.30) * 1000)
                self._ui_resize_settle_job = self.root.after(max(80, delay), self._on_ui_resize_settled)
            except Exception:
                self._ui_resize_settle_job = None
        except Exception:
            pass

    def _on_ui_resize_settled(self):
        try:
            self._ui_resize_settle_job = None
            self._schedule_scroll_update(force=True)
            self._schedule_map_draw(significant=True, settled=True)
        except Exception:
            pass

    def _coalesced_delay_ms(self, last_attr, interval_sec):
        try:
            now = time.time()
            last = float(getattr(self, last_attr, 0.0) or 0.0)
            return max(1, int(max(0.0, float(interval_sec) - (now - last)) * 1000.0))
        except Exception:
            return 1

    # ═══════════════════════════════════════════════
    # VIEWPORT / SCROLL
    # ═══════════════════════════════════════════════
    def _schedule_scroll_update(self, force=False):
        if self._scroll_after_id is not None:
            if not force:
                return
            try:
                self.root.after_cancel(self._scroll_after_id)
            except Exception:
                pass
            self._scroll_after_id = None
        try:
            delay_sec = (
                self._ui_cfg("GUI_SCROLL_INTERACTION_DEBOUNCE_SEC", 0.20)
                if self._is_ui_interacting()
                else self._ui_cfg("GUI_SCROLL_DEBOUNCE_SEC", 0.08)
            )
            self._scroll_after_id = self.root.after(max(1, int(delay_sec * 1000)), self._do_scroll_update)
        except Exception:
            self._scroll_after_id = None

    def _do_scroll_update(self):
        self._scroll_after_id = None
        try:
            bbox = self.scroll_canvas.bbox("all")
            if bbox is None:
                return
            # Do not ask Tk to recalculate/apply the same region over and over
            # while live values are changing. This is a major source of the
            # connected-scroll "reload" feeling.
            bbox = tuple(int(v) for v in bbox)
            if bbox != getattr(self, "_last_scroll_bbox", None):
                self._last_scroll_bbox = bbox
                self.scroll_canvas.configure(scrollregion=bbox)
        except Exception:
            pass

    def _on_viewport_configure(self, _event=None):
        self._mark_ui_interaction(self._ui_cfg("GUI_INTERACTION_HOLD_SEC", 0.45))
        self._schedule_scroll_update()

    def _on_canvas_configure(self, event):
        try:
            self._mark_ui_interaction(self._ui_cfg("GUI_INTERACTION_HOLD_SEC", 0.45))
            new_w = max(int(event.width), int(Config.MIN_SIZE[0]))
            if new_w != self._last_vp_w:
                self._last_vp_w = new_w
                self.scroll_canvas.itemconfigure(self._viewport_window, width=new_w)
            self._schedule_scroll_update()
        except Exception:
            pass

    def _on_mousewheel(self, event):
        """Scroll the main Valor viewport with the mouse wheel from anywhere in the app.
        This intentionally keeps the whole command center easy to use windowed, even
        when the cursor is over nested text/log widgets.
        """
        try:
            self._mark_ui_interaction(0.55)
            if event.state & 0x0001:  # Shift = horizontal scroll
                return self._on_shift_mousewheel(event)
            if getattr(event, "num", None) == 4:
                delta_units = -4
            elif getattr(event, "num", None) == 5:
                delta_units = 4
            else:
                raw_delta = getattr(event, "delta", 0) or 0
                if raw_delta == 0:
                    return "break"
                delta_units = int(-1 * (raw_delta / 120)) if abs(raw_delta) >= 120 else (-1 if raw_delta > 0 else 1)
                delta_units *= 4
            self.scroll_canvas.yview_scroll(delta_units, "units")
            return "break"
        except Exception:
            return "break"

    def _on_shift_mousewheel(self, event):
        try:
            self._mark_ui_interaction(0.55)
            if getattr(event, "num", None) == 4:
                delta_units = -4
            elif getattr(event, "num", None) == 5:
                delta_units = 4
            else:
                raw_delta = getattr(event, "delta", 0) or 0
                if raw_delta == 0:
                    return "break"
                delta_units = int(-1 * (raw_delta / 120)) if abs(raw_delta) >= 120 else (-1 if raw_delta > 0 else 1)
                delta_units *= 4
            self.scroll_canvas.xview_scroll(delta_units, "units")
            return "break"
        except Exception:
            return "break"

    # ═══════════════════════════════════════════════
    # PRIMITIVE BUILDERS
    # ═══════════════════════════════════════════════
    def _hair(self, parent, axis="x", color=None):
        color = color or _C["hairline"]
        if axis == "x":
            f = tk.Frame(parent, bg=color, height=1)
            f.pack(fill="x")
        else:
            f = tk.Frame(parent, bg=color, width=1)
            f.pack(side="left", fill="y")
        return f

    def _section_label(self, parent, text, fg=None, bg=None, pady=(0, 0), padx=0):
        bg = bg or parent.cget("bg")
        return tk.Label(
            parent, text=str(text or "").upper(),
            font=self.F["label_sm"], bg=bg, fg=fg or _C["ghost"], padx=padx,
        )

    def _stamp(self, parent, text, bg=None):
        bg = bg or parent.cget("bg")
        return tk.Label(parent, text=str(text or ""), font=self.F["mono_xs"], bg=bg, fg=_C["ghost_dim"])

    def _flat_button(self, parent, text, command, accent=None, primary=False, font=None, padx=14, pady=8, anchor="center"):
        accent = accent or _C["slate"]
        bg = _C["void"] if primary else _C["surface"]

        # Support StringVar button labels. Without this, Tk renders the variable
        # object name like py_var145 instead of the real label.
        button_kwargs = {}
        try:
            if isinstance(text, tk.Variable):
                button_kwargs["textvariable"] = text
                button_kwargs["text"] = ""
            else:
                button_kwargs["text"] = str(text or "")
        except Exception:
            button_kwargs["text"] = str(text or "")

        btn = tk.Button(
            parent, command=command, bg=bg, fg=accent,
            activebackground=_C["elevated"], activeforeground=_C["white"],
            relief="flat", bd=0, highlightthickness=1,
            highlightbackground=_C["hairline"], highlightcolor=accent,
            font=font or self.F["label"], padx=padx, pady=pady,
            cursor="hand2", anchor=anchor,
            **button_kwargs,
        )
        def _enter(_e=None):
            try: btn.config(highlightbackground=accent, fg=_C["white"], bg=_C["elevated"])
            except Exception: pass
        def _leave(_e=None):
            try: btn.config(highlightbackground=_C["hairline"], fg=accent, bg=bg)
            except Exception: pass
        btn.bind("<Enter>", _enter)
        btn.bind("<Leave>", _leave)
        return btn

    def _bind_wrap(self, label, container, padding=20, minimum=80):
        def _on_config(_e=None):
            try:
                w = int(container.winfo_width()) - int(padding)
                if w >= minimum:
                    label.config(wraplength=w)
            except Exception:
                pass
        try:
            container.bind("<Configure>", _on_config, add="+")
            label.config(wraplength=minimum)
        except Exception:
            pass

    def _glow_bar(self, parent, color=None, height=2):
        color = color or _C["red"]
        bar = tk.Canvas(parent, height=height, bg=_C["bg"], highlightthickness=0)
        bar.pack(fill="x")
        bar.bind("<Configure>", lambda e: self._draw_glow_bar(bar, color, height))
        return bar

    def _draw_glow_bar(self, canvas, color, height):
        canvas.delete("all")
        w = canvas.winfo_width()
        if w < 10:
            return
        cy = max(1, int(height) // 2)
        canvas.create_line(int(w * 0.05), cy, int(w * 0.95), cy, fill=_C["hairline"], width=1)
        canvas.create_line(int(w * 0.20), cy, int(w * 0.80), cy, fill=color, width=max(1, int(height)))

    def _panel(self, parent, title=None, accent=None):
        shell = tk.Frame(parent, bg=_C["surface"], highlightthickness=1, highlightbackground=_C["hairline"])
        if accent:
            tk.Frame(shell, bg=accent, height=2).pack(fill="x")
        if title:
            self._section_label(shell, title, fg=accent or _C["ghost"], bg=_C["surface"]).pack(anchor="w", padx=12, pady=(8, 4))
        return shell

    def _stat_card(self, parent, label_text, value_var, accent=None):
        card = tk.Frame(parent, bg=_C["bg"])
        inner = tk.Frame(card, bg=_C["bg"])
        inner.pack(fill="x", padx=12, pady=6)
        tk.Label(inner, text=str(label_text or "").upper(), font=self.F["label_xs"], bg=_C["bg"], fg=_C["ghost"], anchor="w").pack(anchor="w")
        tk.Label(inner, textvariable=value_var, font=self.F["mono_md"], bg=_C["bg"], fg=accent or _C["white"], anchor="w").pack(anchor="w")
        return card

    def _metric(self, parent, label_text, value_var, accent=None):
        """Compact metric tile used by Team Hub's Live Essentials panel.

        Kept intentionally tiny and dependency-free so Team Hub can reuse the
        existing live StringVars without changing the live dashboard.
        """
        shell = tk.Frame(parent, bg=_C["void"], highlightthickness=1, highlightbackground=_C["hairline"])
        inner = tk.Frame(shell, bg=_C["void"])
        inner.pack(fill="both", expand=True, padx=8, pady=6)
        tk.Label(
            inner,
            text=str(label_text or "").upper(),
            bg=_C["void"],
            fg=_C["ghost"],
            font=self.F.get("label_xs", _FONT_LABEL_TINY),
            anchor="w",
        ).pack(anchor="w", fill="x")
        tk.Label(
            inner,
            textvariable=value_var,
            bg=_C["void"],
            fg=accent or _C["white"],
            font=self.F.get("mono_sm", _FONT_MONO_SM),
            anchor="w",
        ).pack(anchor="w", fill="x")
        return shell

    def _draw_gap_bar(self, canvas, gap_str, color):
        canvas.delete("all")
        w = canvas.winfo_width()
        if w < 10:
            return
        canvas.create_rectangle(0, 1, w, 2, fill=_C["hairline"], outline="")
        try:
            val = float(str(gap_str).replace("+", "").replace("s", "").strip())
            pct = min(1.0, max(0.0, val / 6.0))
        except Exception:
            pct = 0.0
        bar_w = int(w * pct)
        if bar_w > 0:
            canvas.create_rectangle(0, 0, bar_w, 3, fill=color, outline="")

    def _ticker_chip(self, parent, textvar, fg=None):
        lbl = tk.Label(parent, textvariable=textvar, bg=_C["void"], fg=fg or _C["slate"], font=self.F["label_xs"], padx=12, pady=6)
        lbl.pack(side="left")
        tk.Frame(parent, bg=_C["hairline"], width=1).pack(side="left", fill="y", pady=4)
        return lbl

    # ═══════════════════════════════════════════════
    # BUILD UI
    # ═══════════════════════════════════════════════
    def _build_ui(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "TCombobox", fieldbackground=_C["void"], background=_C["surface"],
            foreground=_C["white"], arrowcolor=_C["slate"], borderwidth=0, relief="flat",
        )
        style.map("TCombobox", fieldbackground=[("readonly", _C["void"])], foreground=[("readonly", _C["white"])])
        style.configure("Vertical.TScrollbar", background=_C["surface"], troughcolor=_C["bg"], bordercolor=_C["bg"], arrowcolor=_C["ghost"], lightcolor=_C["surface"], darkcolor=_C["surface"])

        self.scroll_host = tk.Frame(self.root, bg=_C["bg"])
        self.scroll_host.pack(fill="both", expand=True)
        self.v_scroll = ttk.Scrollbar(self.scroll_host, orient="vertical")
        self.scroll_canvas = tk.Canvas(self.scroll_host, bg=_C["bg"], highlightthickness=0, yscrollcommand=self.v_scroll.set)
        self.v_scroll.config(command=self.scroll_canvas.yview)
        self.v_scroll.pack(side="right", fill="y")
        self.scroll_canvas.pack(side="left", fill="both", expand=True)

        self.viewport = tk.Frame(self.scroll_canvas, bg=_C["bg"])
        self._viewport_window = self.scroll_canvas.create_window((0, 0), window=self.viewport, anchor="nw")
        self.viewport.bind("<Configure>", self._on_viewport_configure)
        self.scroll_canvas.bind("<Configure>", self._on_canvas_configure)
        for _seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.root.bind_all(_seq, self._on_mousewheel, add="+")
        self.root.bind_all("<Shift-MouseWheel>", self._on_shift_mousewheel, add="+")

        shell = tk.Frame(self.viewport, bg=_C["bg"])
        shell.pack(fill="both", expand=True)
        self._active_rail = tk.Frame(shell, bg=_C["ghost_dim"], width=4)
        self._active_rail.pack(side="left", fill="y")

        self.main = tk.Frame(shell, bg=_C["bg"])
        self.main.pack(side="left", fill="both", expand=True)

        self._top_glow = self._glow_bar(self.main, _C["red"], 2)
        self._build_header(self.main)
        self._build_ticker(self.main)
        self._build_settings(self.main)
        self._build_race_ready_check(self.main)

        self.content_host = tk.Frame(self.main, bg=_C["bg"])
        self.content_host.pack(fill="both", expand=True)
        self.live_screen = tk.Frame(self.content_host, bg=_C["bg"])
        self.film_screen = tk.Frame(self.content_host, bg=_C["bg"])
        self.team_screen = tk.Frame(self.content_host, bg=_C["bg"])
        self._build_live_screen(self.live_screen)
        self._build_film_screen(self.film_screen)
        self._build_team_hub_screen(self.team_screen)
        self._build_action_bars(self.main)
        self._refresh_tutorial_targets()

        self._bottom_glow = tk.Canvas(self.main, height=1, bg=_C["bg"], highlightthickness=0)
        self._bottom_glow.pack(fill="x", side="bottom")
        self._bottom_glow.bind("<Configure>", lambda e: self._draw_glow_bar(self._bottom_glow, _C["red"], 1))

    def _bundle_base_dir(self):
        try:
            if getattr(sys, "frozen", False):
                meipass = getattr(sys, "_MEIPASS", None)
                if meipass and os.path.isdir(meipass):
                    return meipass
                exe_dir = os.path.dirname(sys.executable)
                internal_dir = os.path.join(exe_dir, "_internal")
                if os.path.isdir(internal_dir):
                    return internal_dir
                return exe_dir
        except Exception:
            pass
        try:
            return os.path.dirname(os.path.abspath(__file__))
        except Exception:
            return os.getcwd()

    def _resolve_ui_asset_path(self, relative_path):
        rel = str(relative_path or "").strip()
        if not rel:
            return ""
        normalized = os.path.normpath(rel)
        if os.path.isabs(normalized) and os.path.exists(normalized):
            return normalized

        candidates = []
        seen = set()

        def _add(path_value):
            if not path_value:
                return
            try:
                norm = os.path.normpath(path_value)
            except Exception:
                return
            if norm in seen:
                return
            seen.add(norm)
            candidates.append(norm)

        bundle_base = self._bundle_base_dir()
        cwd = os.getcwd()
        exe_dir = ""
        try:
            if getattr(sys, "frozen", False):
                exe_dir = os.path.dirname(sys.executable)
        except Exception:
            exe_dir = ""

        try:
            _add(Config.runtime_path(normalized))
        except Exception:
            pass
        try:
            _add(Config.live_data_path(normalized))
        except Exception:
            pass
        _add(os.path.join(bundle_base, normalized))
        _add(os.path.join(bundle_base, "assets", normalized))
        _add(os.path.join(cwd, normalized))
        _add(os.path.join(cwd, "assets", normalized))
        if exe_dir:
            _add(os.path.join(exe_dir, normalized))
            _add(os.path.join(exe_dir, "assets", normalized))
            _add(os.path.join(exe_dir, "_internal", normalized))
            _add(os.path.join(exe_dir, "_internal", "assets", normalized))

        for candidate in candidates:
            try:
                if os.path.exists(candidate) and os.path.isfile(candidate):
                    return candidate
            except Exception:
                continue
        return ""

    def _find_corner_logo_path(self):
        configured = [
            getattr(Config, "UI_CORNER_LOGO_FILE", ""),
            getattr(Config, "UI_LOGO_FILE", ""),
            getattr(Config, "APP_ICON_FILE", ""),
            getattr(Config, "WINDOW_ICON_FILE", ""),
        ]
        default_candidates = [
            "assets/valor_logo_corner.png",
            "assets/valor_logo.png",
            "assets/valor_icon.png",
            "assets/icon.png",
            "assets/valor.ico",
            "assets/icon.ico",
            "valor_logo_corner.png",
            "valor_logo.png",
            "valor_icon.png",
            "icon.png",
            "valor.ico",
            "icon.ico",
        ]
        for candidate in configured + default_candidates:
            path = self._resolve_ui_asset_path(candidate)
            if path:
                return path
        return ""

    def _find_window_icon_path(self, prefer_ico=True):
        configured = [
            getattr(Config, "WINDOW_ICON_FILE", ""),
            getattr(Config, "APP_ICON_FILE", ""),
            getattr(Config, "UI_CORNER_LOGO_FILE", ""),
            getattr(Config, "UI_LOGO_FILE", ""),
        ]
        default_candidates = [
            "assets/valor_icon.ico",
            "assets/valor.ico",
            "assets/icon.ico",
            "assets/valor_icon.png",
            "assets/valor_logo.png",
            "valor_icon.ico",
            "valor.ico",
            "icon.ico",
            "valor_icon.png",
            "valor_logo.png",
        ]
        if not prefer_ico:
            default_candidates = [x for x in default_candidates if not x.lower().endswith(".ico")] + [x for x in default_candidates if x.lower().endswith(".ico")]
        for candidate in configured + default_candidates:
            path = self._resolve_ui_asset_path(candidate)
            if path:
                return path
        return ""

    def _apply_window_icon(self):
        """Best-effort Tk window/taskbar icon restore without changing layout."""
        try:
            ico_path = self._find_window_icon_path(prefer_ico=True)
            if ico_path and ico_path.lower().endswith(".ico"):
                try:
                    self.root.iconbitmap(ico_path)
                    return True
                except Exception:
                    pass
            img_path = self._find_window_icon_path(prefer_ico=False)
            if img_path:
                try:
                    icon = tk.PhotoImage(file=img_path)
                    self._window_icon_image = icon
                    self.root.iconphoto(True, icon)
                    return True
                except Exception:
                    pass
        except Exception:
            pass
        return False

    def _load_corner_logo_image(self, max_size=38):
        path = self._find_corner_logo_path()
        if not path:
            return None

        # Prefer Pillow when available: it supports ICO files and clean resizing.
        try:
            from PIL import Image, ImageTk  # optional dependency; GUI falls back cleanly if absent
            img = Image.open(path)
            try:
                resample = Image.Resampling.LANCZOS
            except Exception:
                resample = Image.LANCZOS
            img.thumbnail((int(max_size), int(max_size)), resample)
            return ImageTk.PhotoImage(img)
        except Exception:
            pass

        # Tk's native PhotoImage supports PNG/GIF reliably. ICO generally needs Pillow.
        try:
            img = tk.PhotoImage(file=path)
            try:
                w, h = int(img.width()), int(img.height())
                factor = max(1, int(math.ceil(max(w, h) / float(max_size))))
                if factor > 1:
                    img = img.subsample(factor, factor)
            except Exception:
                pass
            return img
        except Exception:
            return None

    def _build_header(self, parent):
        header = tk.Frame(parent, bg=_C["bg"])
        self.header_frame = header
        header.pack(fill="x")
        inner = tk.Frame(header, bg=_C["bg"])
        inner.pack(fill="x", padx=22, pady=(16, 14))

        left = tk.Frame(inner, bg=_C["bg"])
        left.pack(side="left")
        brand_row = tk.Frame(left, bg=_C["bg"])
        brand_row.pack(anchor="w")

        # PASS 1B: keep the safe Pass 1A resize/layout rollback, but restore a
        # strong visible Valor brand mark. This touches only the packed header
        # area; the dense settings grid is intentionally unchanged so it cannot
        # reintroduce resize/move geometry thrash.
        self._corner_logo_image = self._load_corner_logo_image(max_size=56)
        logo_or_word = tk.Frame(brand_row, bg=_C["bg"])
        logo_or_word.pack(side="left")
        if self._corner_logo_image is not None:
            tk.Label(
                logo_or_word,
                image=self._corner_logo_image,
                bg=_C["bg"],
                bd=0,
                highlightthickness=0,
                padx=0,
                pady=0,
            ).pack(anchor="w")
            # Keep a visible wordmark even when the image asset is icon-only or
            # visually small inside transparent padding.
            tk.Label(
                logo_or_word,
                text="VALOR",
                font=self.F["label"],
                bg=_C["bg"],
                fg=_C["red"],
            ).pack(anchor="w", pady=(1, 0))
        else:
            tk.Label(logo_or_word, text="VALOR", font=self.F["brand"], bg=_C["bg"], fg=_C["red"]).pack(anchor="w")

        tk.Frame(brand_row, bg=_C["red"], width=2).pack(side="left", fill="y", padx=(12, 12), pady=4)
        info = tk.Frame(brand_row, bg=_C["bg"])
        info.pack(side="left")
        tk.Label(info, text="AI RACE ENGINEER", font=self.F["label"], bg=_C["bg"], fg=_C["slate"]).pack(anchor="w")
        tk.Label(info, text="MISSION BRIEF", font=self.F["label_xs"], bg=_C["bg"], fg=_C["ghost"]).pack(anchor="w", pady=(2, 0))

        right = tk.Frame(inner, bg=_C["bg"])
        self.header_status_frame = right
        right.pack(side="right")
        self.tutorial_btn = self._flat_button(
            right,
            "TUTORIAL",
            command=lambda: self._trigger_quick_action("open_tutorial"),
            accent=_C["amber"],
            primary=False,
            font=self.F["label_xs"],
            padx=12,
            pady=7,
        )
        self.tutorial_btn.pack(side="left", padx=(0, 8))
        # Cheat sheet / command library Help Center is always visible. Tutorial
        # remains the guided first-run walkthrough; Help Center is the permanent
        # reference library drivers can open any time.
        self.help_center_btn = self._flat_button(
            right,
            "HELP CENTER",
            command=lambda: self._trigger_quick_action("open_help"),
            accent=_C["cyan"],
            primary=False,
            font=self.F["label_xs"],
            padx=12,
            pady=7,
        )
        self.help_center_btn.pack(side="left", padx=(0, 8))
        self.mode_badge = tk.Label(right, textvariable=self.app_mode, font=self.F["label"], bg=_C["green_dim"], fg=_C["green"], padx=14, pady=7, highlightthickness=1, highlightbackground=_C["hairline"])
        self.mode_badge.pack(side="left", padx=(0, 8))
        self.status_pill = tk.Label(right, textvariable=self.ui_state, font=self.F["label"], bg=_C["cyan_dim"], fg=_C["cyan"], padx=14, pady=7, highlightthickness=1, highlightbackground=_C["hairline"])
        self.status_pill.pack(side="left")
        self._hair(parent)

    def _build_ticker(self, parent):
        self._build_ribbon(parent)

    def _build_ribbon(self, parent):
        ribbon = tk.Frame(parent, bg=_C["void"])
        self.ribbon_frame = ribbon
        ribbon.pack(fill="x")
        chips = tk.Frame(ribbon, bg=_C["void"])
        chips.pack(fill="x", padx=4)
        for var in [self.ribbon_session_var, self.ribbon_track_var, self.ribbon_car_var, self.ribbon_baseline_var, self.ribbon_sdk_var, self.ribbon_mic_var, self.ribbon_voice_var]:
            self._ticker_chip(chips, var)
        self._ticker_chip(chips, self.course_mode_status_var, fg=_C["amber"])
        self._ticker_chip(chips, self.track_key_var, fg=_C["cyan"])
        self._ticker_chip(chips, self.combo_key_var, fg=_C["cyan"])
        self._hair(parent)

    # ── SETTINGS (compact) ──
    def _build_settings(self, parent):
        shell = tk.Frame(parent, bg=_C["bg"])
        self.settings_frame = shell
        shell.pack(fill="x")
        inner = tk.Frame(shell, bg=_C["bg"])
        inner.pack(fill="x", padx=22, pady=12)

        def _label(master, text, **grid):
            tk.Label(master, text=str(text).upper(), font=self.F["label_xs"], bg=_C["bg"], fg=_C["ghost"]).grid(**grid)

        def _entry(master, textvar, width=18, show=None):
            return tk.Entry(master, textvariable=textvar, width=width, show=show, bg=_C["void"], fg=_C["white"], insertbackground=_C["cyan"], relief="flat", bd=4, font=self.F["mono_sm"], highlightthickness=1, highlightbackground=_C["hairline"], highlightcolor=_C["cyan"])

        _label(inner, "Driver Access Key", row=0, column=0, sticky="w", padx=(0, 8), pady=(0, 4))
        # Pass 1C: keep the original settings-grid columns intact. The extra
        # top Connect button lives inside the access-key cell, so PTT/Voice do
        # not shift into wider columns and resize/move behavior stays stable.
        access_wrap = tk.Frame(inner, bg=_C["bg"])
        self.access_key_frame = access_wrap
        access_wrap.grid(row=0, column=1, sticky="ew", padx=(0, 16), pady=(0, 4))
        access_wrap.grid_columnconfigure(0, weight=1)
        self.access_entry = _entry(access_wrap, self.access_key, width=28, show="•")
        self.access_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8), pady=0)
        self.access_reveal_btn = self._flat_button(
            access_wrap,
            "SHOW",
            command=self.toggle_access_key_visibility,
            accent=_C["cyan"],
            primary=False,
            font=self.F["label_xs"],
            padx=8,
            pady=5,
        )
        self.access_reveal_btn.grid(row=0, column=1, sticky="e", padx=(0, 8), pady=0)
        self.top_connect_btn = self._flat_button(
            access_wrap,
            "CONNECT",
            command=self.start_callback,
            accent=_C["green"],
            primary=True,
            font=self.F["label_xs"],
            padx=10,
            pady=5,
        )
        self.top_connect_btn.grid(row=0, column=2, sticky="e", padx=0, pady=0)

        _label(inner, "PTT", row=0, column=2, sticky="w", padx=(0, 6), pady=(0, 4))
        self.ptt_entry = _entry(inner, self.ptt_key, width=4)
        self.ptt_entry.grid(row=0, column=3, sticky="w", padx=(0, 16), pady=(0, 4))

        _label(inner, "Voice", row=0, column=4, sticky="w", padx=(0, 6), pady=(0, 4))
        voices = getattr(Config, "AVAILABLE_TTS_VOICES", ["onyx"])
        labels = getattr(Config, "VOICE_LABELS", {})
        choices = []
        self.voice_map = {}
        for v in voices:
            label = str(labels.get(v, v)).strip() or str(v)
            # Kokoro voice ids such as am_eric are internal engine names.
            # The UI should show only the driver-facing voice name/personality.
            choices.append(label)
            self.voice_map[label] = v
        default_disp = next((k for k, v in self.voice_map.items() if v == self.selected_voice.get()), next(iter(self.voice_map), "onyx"))
        self.voice_display = tk.StringVar(value=default_disp)
        self.voice_combo = ttk.Combobox(inner, textvariable=self.voice_display, values=choices, state="readonly", width=28)
        self.voice_combo.grid(row=0, column=5, sticky="ew", padx=(0, 16), pady=(0, 4))

        # Driver name controls were intentionally removed from the visible UI.
        # The underlying variables/getters remain for compatibility with main.py
        # and any older local settings, but Valor no longer asks for or displays
        # a driver name in the Mission Brief setup row.
        self.driver_name_entry = None
        self.use_name_check = None

        _label(inner, "Overlay Set", row=1, column=0, sticky="nw", padx=(0, 8), pady=(10, 0))
        overlay_box = tk.Frame(
            inner,
            bg=_C["void"],
            highlightthickness=1,
            highlightbackground=_C["hairline"],
        )
        self.overlay_box_frame = overlay_box
        overlay_box.grid(row=1, column=1, columnspan=8, sticky="ew", padx=(0, 8), pady=(8, 0))
        overlay_box.grid_columnconfigure(1, weight=1)

        overlay_actions = tk.Frame(overlay_box, bg=_C["void"])
        overlay_actions.grid(row=0, column=0, rowspan=2, sticky="nsw", padx=8, pady=8)
        self.open_overlay_profile_btn = self._flat_button(
            overlay_actions,
            "OPEN SET",
            command=lambda: self._trigger_quick_action("overlay_open_selected"),
            accent=_C["green"],
            primary=True,
            font=self.F["label_xs"],
            padx=10,
            pady=5,
        )
        self.open_overlay_profile_btn.pack(side="left", padx=(0, 5))
        self.close_overlay_profile_btn = self._flat_button(
            overlay_actions,
            "HIDE ALL",
            command=lambda: self._trigger_quick_action("overlay_close_all"),
            accent=_C["red_hot"],
            font=self.F["label_xs"],
            padx=10,
            pady=5,
        )
        self.close_overlay_profile_btn.pack(side="left", padx=(0, 5))
        self.overlay_edit_mode_btn = self._flat_button(
            overlay_actions,
            "EDIT",
            command=lambda: self._trigger_quick_action("overlay_toggle_edit"),
            accent=_C["cyan"],
            font=self.F["label_xs"],
            padx=10,
            pady=5,
        )
        self.overlay_edit_mode_btn.pack(side="left")

        overlay_toggles = tk.Frame(overlay_box, bg=_C["void"])
        overlay_toggles.grid(row=0, column=1, sticky="ew", padx=(4, 8), pady=(7, 2))
        self.overlay_toggle_widgets = {}
        for idx, (asset_id, label) in enumerate(self.overlay_asset_defs):
            var = self.overlay_enabled_vars.get(asset_id)
            if var is None:
                try:
                    _default_asset_enabled = not bool(getattr(Config, "OVERLAY_FRESH_INSTALL_DEFAULTS_OFF", True))
                except Exception:
                    _default_asset_enabled = False
                var = tk.BooleanVar(value=bool(_default_asset_enabled))
                self.overlay_enabled_vars[asset_id] = var
            cb = tk.Checkbutton(
                overlay_toggles,
                text=str(label).upper(),
                variable=var,
                command=lambda key=asset_id: self._on_overlay_profile_toggle(key),
                indicatoron=False,
                onvalue=True,
                offvalue=False,
                selectcolor=_C["cyan_dim"],
                bg=_C["surface"],
                fg=_C["slate"],
                activebackground=_C["elevated"],
                activeforeground=_C["white"],
                relief="flat",
                bd=0,
                highlightthickness=1,
                highlightbackground=_C["hairline"],
                highlightcolor=_C["cyan"],
                font=self.F["label_xs"],
                padx=7,
                pady=4,
                cursor="hand2",
            )
            cb.grid(row=0, column=idx, sticky="ew", padx=(0, 4))
            overlay_toggles.grid_columnconfigure(idx, weight=1)
            self.overlay_toggle_widgets[asset_id] = cb
        self.overlay_profile_status_label = tk.Label(
            overlay_box,
            textvariable=self.overlay_profile_status_var,
            bg=_C["void"],
            fg=_C["ghost"],
            font=self.F["mono_xs"],
            anchor="w",
        )
        self.overlay_profile_status_label.grid(row=1, column=1, sticky="ew", padx=(4, 8), pady=(0, 7))

        pulse_frame = tk.Frame(overlay_box, bg=_C["void"])
        self.pulse_coach_frame = pulse_frame
        pulse_frame.grid(row=2, column=0, columnspan=2, sticky="ew", padx=8, pady=(0, 8))
        pulse_frame.grid_columnconfigure(7, weight=1)

        self.pulse_coach_toggle = tk.Checkbutton(
            pulse_frame,
            text="PULSE COACH",
            variable=self.pulse_coach_enabled_var,
            command=self._on_pulse_coach_toggle,
            indicatoron=False,
            onvalue=True,
            offvalue=False,
            selectcolor=_C["green_dim"],
            bg=_C["surface"],
            fg=_C["slate"],
            activebackground=_C["elevated"],
            activeforeground=_C["white"],
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=_C["hairline"],
            highlightcolor=_C["green"],
            font=self.F["label_xs"],
            padx=9,
            pady=4,
            cursor="hand2",
        )
        self.pulse_coach_toggle.grid(row=0, column=0, sticky="w", padx=(0, 6), pady=0)

        tk.Label(pulse_frame, text="VOL", bg=_C["void"], fg=_C["ghost"], font=self.F["label_xs"]).grid(row=0, column=1, sticky="w", padx=(2, 4))
        self.pulse_coach_volume_combo = ttk.Combobox(
            pulse_frame,
            textvariable=self.pulse_coach_volume_var,
            values=self.pulse_coach_volume_choices,
            state="readonly",
            width=8,
        )
        self.pulse_coach_volume_combo.grid(row=0, column=2, sticky="w", padx=(0, 8), pady=0)
        self.pulse_coach_volume_combo.bind("<<ComboboxSelected>>", self._on_pulse_coach_volume_changed)

        tk.Label(pulse_frame, text="STYLE", bg=_C["void"], fg=_C["ghost"], font=self.F["label_xs"]).grid(row=0, column=3, sticky="w", padx=(2, 4))
        self.pulse_coach_style_combo = ttk.Combobox(
            pulse_frame,
            textvariable=self.pulse_coach_style_var,
            values=self.pulse_coach_style_choices,
            state="readonly",
            width=8,
        )
        self.pulse_coach_style_combo.grid(row=0, column=4, sticky="w", padx=(0, 8), pady=0)
        self.pulse_coach_style_combo.bind("<<ComboboxSelected>>", self._on_pulse_coach_style_changed)

        self.pulse_coach_help_btn = self._flat_button(
            pulse_frame,
            "?",
            command=self._open_pulse_coach_help,
            accent=_C["amber"],
            font=self.F["label_xs"],
            padx=8,
            pady=4,
        )
        self.pulse_coach_help_btn.grid(row=0, column=5, sticky="w", padx=(0, 8), pady=0)

        self.pulse_coach_status_label = tk.Label(
            pulse_frame,
            textvariable=self.pulse_coach_status_var,
            bg=_C["void"],
            fg=_C["ghost"],
            font=self.F["mono_xs"],
            anchor="w",
        )
        self.pulse_coach_status_label.grid(row=0, column=6, columnspan=2, sticky="ew", padx=(0, 0), pady=0)

        _label(inner, "Wheel PTT", row=2, column=0, sticky="w", padx=(0, 8), pady=(8, 0))
        self.ptt_input_status_label = tk.Label(inner, textvariable=self.ptt_input_status_var, bg=_C["void"], fg=_C["cyan"], font=self.F["mono_sm"], padx=10, pady=5, anchor="w", highlightthickness=1, highlightbackground=_C["hairline"])
        self.ptt_frame = self.ptt_input_status_label
        self.ptt_input_status_label.grid(row=2, column=1, columnspan=5, sticky="ew", padx=(0, 8), pady=(8, 0))
        self.bind_wheel_ptt_btn = self._flat_button(inner, "BIND WHEEL PTT", command=lambda: self._trigger_quick_action("bind_wheel_ptt"), accent=_C["cyan"], font=self.F["label_xs"], padx=10, pady=5)
        self.bind_wheel_ptt_btn.grid(row=2, column=6, columnspan=3, sticky="w", padx=(0, 8), pady=(8, 0))

        # Pass 1 oval architecture: mode selector only. Road behavior remains the
        # default unless the driver manually selects Oval or Auto detects oval
        # with high confidence in main.py.
        _label(inner, "Course Mode", row=3, column=0, sticky="w", padx=(0, 8), pady=(8, 0))
        mode_choices = list(getattr(Config, "COURSE_MODE_CHOICES", ["Auto", "Road", "Oval"]) or ["Auto", "Road", "Oval"])
        self.course_mode_combo = ttk.Combobox(inner, textvariable=self.course_mode_var, values=mode_choices, state="readonly", width=8)
        self.course_mode_combo.grid(row=3, column=1, sticky="w", padx=(0, 16), pady=(8, 0))
        self.course_mode_combo.bind("<<ComboboxSelected>>", lambda _evt: self._trigger_quick_action(f"set_course_mode:{self.course_mode_var.get()}"))
        self.course_mode_status_label = tk.Label(inner, textvariable=self.course_mode_status_var, bg=_C["void"], fg=_C["amber"], font=self.F["mono_sm"], padx=10, pady=5, anchor="w", highlightthickness=1, highlightbackground=_C["hairline"])
        self.course_mode_status_label.grid(row=3, column=2, columnspan=7, sticky="ew", padx=(0, 8), pady=(8, 0))

        _label(inner, "Valor Volume", row=4, column=0, sticky="w", padx=(0, 8), pady=(8, 0))
        volume_shell = tk.Frame(inner, bg=_C["bg"])
        self.volume_frame = volume_shell
        volume_shell.grid(row=4, column=1, columnspan=5, sticky="ew", padx=(0, 16), pady=(8, 0))
        self.tts_volume_slider = tk.Scale(
            volume_shell,
            from_=0,
            to=100,
            orient="horizontal",
            variable=self.tts_volume_percent_var,
            command=self._on_tts_volume_slider,
            showvalue=False,
            resolution=1,
            bg=_C["white"],
            fg=_C["void"],
            troughcolor=_C["red_dim"],
            activebackground=_C["white"],
            highlightthickness=1,
            highlightbackground=_C["white"],
            highlightcolor=_C["white"],
            bd=0,
            sliderrelief="flat",
            sliderlength=28,
            width=18,
        )
        try:
            self.tts_volume_slider.bind("<Button-1>", self._on_tts_volume_click_jump, add="+")
            self.tts_volume_slider.bind("<B1-Motion>", self._on_tts_volume_click_jump, add="+")
        except Exception:
            pass
        self.tts_volume_slider.pack(fill="x", expand=True)
        self.tts_volume_label = tk.Label(
            inner,
            textvariable=self.tts_volume_label_var,
            bg=_C["white"],
            fg=_C["void"],
            font=self.F["label_sm"],
            padx=12,
            pady=6,
            anchor="center",
            highlightthickness=1,
            highlightbackground=_C["white"],
            width=7,
        )
        self.tts_volume_label.grid(row=4, column=6, sticky="w", padx=(0, 8), pady=(8, 0))

        _label(inner, "Microphone", row=5, column=0, sticky="w", padx=(0, 8), pady=(8, 0))
        self.mic_device_combo = ttk.Combobox(inner, textvariable=self.mic_device_display_var, values=["Windows Default Input"], state="readonly", width=34)
        self.mic_frame = self.mic_device_combo
        self.mic_device_combo.grid(row=5, column=1, columnspan=4, sticky="ew", padx=(0, 8), pady=(8, 0))
        self.mic_device_combo.bind("<<ComboboxSelected>>", lambda _evt: self._on_microphone_selected())
        self.mic_refresh_btn = self._flat_button(inner, "REFRESH MIC", command=lambda: self._trigger_quick_action("refresh_microphones"), accent=_C["cyan"], font=self.F["label_xs"], padx=10, pady=5)
        self.mic_refresh_btn.grid(row=5, column=5, sticky="w", padx=(0, 4), pady=(8, 0))
        self.mic_test_btn = self._flat_button(inner, "TEST", command=lambda: self._trigger_quick_action("test_microphone"), accent=_C["amber"], font=self.F["label_xs"], padx=10, pady=5)
        self.mic_test_btn.grid(row=5, column=6, sticky="w", padx=(0, 4), pady=(8, 0))
        self.mic_status_detail_label = tk.Label(inner, textvariable=self.mic_status_detail_var, bg=_C["void"], fg=_C["slate"], font=self.F["mono_sm"], padx=10, pady=5, anchor="w", highlightthickness=1, highlightbackground=_C["hairline"])
        self.mic_status_detail_label.grid(row=5, column=7, columnspan=2, sticky="ew", padx=(0, 8), pady=(8, 0))

        inner.grid_columnconfigure(1, weight=1)
        inner.grid_columnconfigure(5, weight=1)
        self._hair(parent)

    def _build_race_ready_check(self, parent):
        """Build a compact local setup readiness panel.

        The controller feeds this with required setup items. The shell stays
        packed in the correct location, while the card itself is hidden unless
        a blocking item is missing. That means returning users do not lose
        vertical space when everything is ready.
        """
        self.race_ready_shell = tk.Frame(parent, bg=_C["bg"])
        self._race_ready_parent = parent

        self.race_ready_card = tk.Frame(
            self.race_ready_shell,
            bg=_C["surface"],
            highlightthickness=1,
            highlightbackground=_C["hairline_hot"],
        )

        accent = tk.Frame(self.race_ready_card, bg=_C["amber"], width=4)
        accent.pack(side="left", fill="y")

        body = tk.Frame(self.race_ready_card, bg=_C["surface"])
        body.pack(side="left", fill="both", expand=True, padx=14, pady=10)

        top = tk.Frame(body, bg=_C["surface"])
        top.pack(fill="x")
        tk.Label(
            top, text="RACE READY CHECK", bg=_C["surface"], fg=_C["amber"],
            font=self.F["label"]
        ).pack(side="left")
        tk.Label(
            top, textvariable=self.race_ready_summary_var, bg=_C["surface"],
            fg=_C["white"], font=self.F["mono_sm"]
        ).pack(side="right")

        tk.Label(
            body, textvariable=self.race_ready_subtext_var, bg=_C["surface"],
            fg=_C["slate"], font=self.F["body_sm"], anchor="w", justify="left",
            wraplength=920
        ).pack(anchor="w", fill="x", pady=(4, 8))

        self.race_ready_items_frame = tk.Frame(body, bg=_C["surface"])
        self.race_ready_items_frame.pack(fill="x")
        self.race_ready_card.pack_forget()

    def _bind_race_ready_field_traces(self):
        """Notify main.py when local setup fields change.

        This is debounced so typing an access key does not spam the controller.
        The action is intentionally generic; main.py owns readiness decisions.
        """
        def _schedule(*_args):
            try:
                if self._race_ready_change_after_id is not None:
                    self.root.after_cancel(self._race_ready_change_after_id)
            except Exception:
                pass
            def _fire():
                self._race_ready_change_after_id = None
                try:
                    self._trigger_quick_action("race_ready_changed")
                except Exception:
                    pass
            try:
                self._race_ready_change_after_id = self.root.after(160, _fire)
            except Exception:
                pass

        for var in (
            getattr(self, "access_key", None),
            getattr(self, "ptt_key", None),
            getattr(self, "voice_display", None),
            getattr(self, "course_mode_var", None),
        ):
            try:
                if hasattr(var, "trace_add"):
                    var.trace_add("write", _schedule)
            except Exception:
                pass

    def update_race_ready_check(self, items=None, visible=None):
        """Update/show/hide Race Ready Check.

        items: list of dicts with label, ok, detail, and optional blocking.
        The panel only appears by default when at least one blocking item is not
        ready. No iRacing/baseline requirement belongs here.
        """
        safe_items = []
        try:
            for item in list(items or []):
                if isinstance(item, dict):
                    safe_items.append(dict(item))
        except Exception:
            safe_items = []

        missing = [
            item for item in safe_items
            if bool(item.get("blocking", True)) and not bool(item.get("ok", False))
        ]
        if visible is None:
            visible = bool(missing)

        def _update():
            try:
                if not bool(visible):
                    if hasattr(self, "race_ready_card") and self.race_ready_card.winfo_ismapped():
                        self.race_ready_card.pack_forget()
                    if hasattr(self, "race_ready_shell") and self.race_ready_shell.winfo_ismapped():
                        self.race_ready_shell.pack_forget()
                    try:
                        self.root.update_idletasks()
                        self.scroll_canvas.configure(scrollregion=self.scroll_canvas.bbox("all"))
                    except Exception:
                        pass
                    return

                if hasattr(self, "race_ready_shell") and not self.race_ready_shell.winfo_ismapped():
                    try:
                        if hasattr(self, "content_host"):
                            self.race_ready_shell.pack(fill="x", before=self.content_host)
                        else:
                            self.race_ready_shell.pack(fill="x")
                    except Exception:
                        self.race_ready_shell.pack(fill="x")

                count = len(missing)
                self.race_ready_summary_var.set(f"{count} item{'s' if count != 1 else ''} need attention")
                self.race_ready_subtext_var.set(
                    "Finish these local setup items before running Valor. "
                    "iRacing and baseline status are checked separately once a session is live."
                )

                for child in self.race_ready_items_frame.winfo_children():
                    child.destroy()

                for row_idx, item in enumerate(safe_items):
                    ok = bool(item.get("ok", False))
                    blocking = bool(item.get("blocking", True))
                    label = str(item.get("label", "Setup item") or "Setup item")
                    detail = str(item.get("detail", "") or "")
                    row = tk.Frame(self.race_ready_items_frame, bg=_C["surface"])
                    row.grid(row=row_idx, column=0, sticky="ew", pady=1)
                    row.grid_columnconfigure(2, weight=1)
                    status_txt = "READY" if ok else ("NEEDS SETUP" if blocking else "CHECK")
                    status_fg = _C["green"] if ok else (_C["red_hot"] if blocking else _C["amber"])
                    tk.Label(row, text=status_txt, bg=_C["surface"], fg=status_fg, font=self.F["label_xs"], width=12, anchor="w").grid(row=0, column=0, sticky="w", padx=(0, 8))
                    tk.Label(row, text=label, bg=_C["surface"], fg=_C["white"] if not ok else _C["slate"], font=self.F["body_sm"], anchor="w").grid(row=0, column=1, sticky="w", padx=(0, 10))
                    tk.Label(row, text=detail, bg=_C["surface"], fg=_C["steel"], font=self.F["mono_xs"], anchor="w", justify="left", wraplength=620).grid(row=0, column=2, sticky="ew")

                if not self.race_ready_card.winfo_ismapped():
                    self.race_ready_card.pack(fill="x", padx=22, pady=(0, 12))
                try:
                    self.root.update_idletasks()
                    self.scroll_canvas.configure(scrollregion=self.scroll_canvas.bbox("all"))
                except Exception:
                    pass
            except Exception:
                pass

        try:
            self.root.after(0, _update)
        except Exception:
            pass


    def _ensure_app_update_notice(self):
        """Lazily build the app-update notification card.

        The card is packed in the same high-level area as Race Ready Check, but
        only when an app update exists. Baseline/data updates remain controller
        driven and are not represented here.
        """
        try:
            if self.app_update_shell is not None and self.app_update_card is not None:
                return
        except Exception:
            pass

        self.app_update_shell = tk.Frame(self.main if hasattr(self, "main") else self.root, bg=_C["bg"])
        self.app_update_card = tk.Frame(
            self.app_update_shell,
            bg=_C["surface"],
            highlightthickness=1,
            highlightbackground=_C["cyan"],
        )

        accent = tk.Frame(self.app_update_card, bg=_C["cyan"], width=4)
        accent.pack(side="left", fill="y")

        body = tk.Frame(self.app_update_card, bg=_C["surface"])
        body.pack(side="left", fill="both", expand=True, padx=14, pady=10)

        top = tk.Frame(body, bg=_C["surface"])
        top.pack(fill="x")
        tk.Label(
            top, textvariable=self.app_update_title_var, bg=_C["surface"], fg=_C["cyan"],
            font=self.F["label"]
        ).pack(side="left")
        tk.Label(
            top, text="DESKTOP", bg=_C["surface"], fg=_C["steel"],
            font=self.F["label_xs"]
        ).pack(side="right")

        tk.Label(
            body, textvariable=self.app_update_summary_var, bg=_C["surface"],
            fg=_C["white"], font=self.F["body_bold"], anchor="w", justify="left",
            wraplength=900
        ).pack(anchor="w", fill="x", pady=(4, 2))

        tk.Label(
            body, textvariable=self.app_update_notes_var, bg=_C["surface"],
            fg=_C["slate"], font=self.F["body_sm"], anchor="w", justify="left",
            wraplength=900
        ).pack(anchor="w", fill="x", pady=(0, 8))

        btn_row = tk.Frame(body, bg=_C["surface"])
        btn_row.pack(fill="x")
        self.app_update_button = self._flat_button(
            btn_row,
            "DOWNLOAD UPDATE",
            command=lambda: self._trigger_quick_action("app_update_download"),
            accent=_C["cyan"],
            primary=True,
            font=self.F["label"],
            padx=12,
            pady=7,
        )
        self.app_update_button.pack(side="left")

        self.app_update_card.pack_forget()

    def clear_app_update_notice(self):
        def _clear():
            try:
                if self.app_update_card is not None and self.app_update_card.winfo_ismapped():
                    self.app_update_card.pack_forget()
                if self.app_update_shell is not None and self.app_update_shell.winfo_ismapped():
                    self.app_update_shell.pack_forget()
                try:
                    self.root.update_idletasks()
                    self.scroll_canvas.configure(scrollregion=self.scroll_canvas.bbox("all"))
                except Exception:
                    pass
            except Exception:
                pass
        try:
            self.root.after(0, _clear)
        except Exception:
            pass

    def update_app_update_notice(self, status=None):
        """Show app update state.

        status.state values: available, downloading, ready, failed, hidden.
        Buttons are intentionally single-action: Download Update, then Install
        Update after verification. There is no Later button; ignoring the card
        is the non-action path.
        """
        safe = dict(status or {}) if isinstance(status, dict) else {}
        state = str(safe.get("state") or "hidden").strip().lower()
        if state in {"", "hidden"} or not bool(safe.get("available", state in {"downloading", "ready", "failed"})):
            self.clear_app_update_notice()
            return

        def _apply():
            try:
                self._ensure_app_update_notice()
                version = str(safe.get("remote_version") or safe.get("version") or "").strip()
                notes = str(safe.get("notes") or "").strip()
                error = str(safe.get("error") or "").strip()

                if state == "downloading":
                    self.app_update_title_var.set("DOWNLOADING UPDATE")
                    self.app_update_summary_var.set(f"Version {version} is downloading." if version else "Valor update is downloading.")
                    self.app_update_notes_var.set("Keep Valor open while the installer downloads and verifies.")
                    self.app_update_button.config(text="DOWNLOADING...", state="disabled", command=lambda: None)
                elif state == "ready":
                    self.app_update_title_var.set("VALOR UPDATE READY")
                    self.app_update_summary_var.set(f"Version {version} installer verified." if version else "Installer verified.")
                    self.app_update_notes_var.set("Install Update will close Valor and open the installer.")
                    self.app_update_button.config(text="INSTALL UPDATE", state="normal", command=lambda: self._trigger_quick_action("app_update_install"))
                elif state == "failed":
                    self.app_update_title_var.set("UPDATE FAILED")
                    self.app_update_summary_var.set("Valor could not prepare the update installer.")
                    self.app_update_notes_var.set(error or "Download or verification failed. Check the release URL and SHA-256, then try again.")
                    self.app_update_button.config(text="DOWNLOAD UPDATE", state="normal", command=lambda: self._trigger_quick_action("app_update_download"))
                else:
                    self.app_update_title_var.set("VALOR UPDATE AVAILABLE")
                    self.app_update_summary_var.set(f"Version {version} is ready." if version else "A Valor update is ready.")
                    self.app_update_notes_var.set(notes or "Download the verified installer when you are ready.")
                    self.app_update_button.config(text="DOWNLOAD UPDATE", state="normal", command=lambda: self._trigger_quick_action("app_update_download"))

                if not self.app_update_shell.winfo_ismapped():
                    try:
                        if hasattr(self, "content_host"):
                            self.app_update_shell.pack(fill="x", before=self.content_host)
                        else:
                            self.app_update_shell.pack(fill="x")
                    except Exception:
                        self.app_update_shell.pack(fill="x")
                if not self.app_update_card.winfo_ismapped():
                    self.app_update_card.pack(fill="x", padx=22, pady=(0, 12))
                try:
                    self.root.update_idletasks()
                    self.scroll_canvas.configure(scrollregion=self.scroll_canvas.bbox("all"))
                except Exception:
                    pass
            except Exception:
                pass

        try:
            self.root.after(0, _apply)
        except Exception:
            pass

    # ═══════════════════════════════════════════════
    # LIVE SCREEN
    # ═══════════════════════════════════════════════
    def _build_live_screen(self, parent):
        body = tk.Frame(parent, bg=_C["bg"])
        body.pack(fill="both", expand=True, padx=18, pady=(14, 0))

        cols = tk.Frame(body, bg=_C["bg"])
        cols.pack(fill="both", expand=True)
        cols.grid_columnconfigure(0, minsize=190, weight=0)
        cols.grid_columnconfigure(1, minsize=14, weight=0)
        cols.grid_columnconfigure(2, minsize=260, weight=1)
        cols.grid_columnconfigure(3, minsize=14, weight=0)
        cols.grid_columnconfigure(4, minsize=240, weight=0)
        cols.grid_rowconfigure(0, weight=1)

        status_col = tk.Frame(cols, bg=_C["bg"])
        self.status_rail_frame = status_col
        status_col.grid(row=0, column=0, sticky="nsew")
        tk.Frame(cols, bg=_C["hairline"], width=1).grid(row=0, column=1, sticky="ns", padx=14)
        center_col = tk.Frame(cols, bg=_C["bg"])
        self.mission_control_frame = center_col
        center_col.grid(row=0, column=2, sticky="nsew")
        tk.Frame(cols, bg=_C["hairline"], width=1).grid(row=0, column=3, sticky="ns", padx=14)
        coach_col = tk.Frame(cols, bg=_C["bg"])
        self.coaching_rail_frame = coach_col
        coach_col.grid(row=0, column=4, sticky="nsew")

        self._build_status_rail(status_col)
        self._build_mission_control(center_col)
        self._build_coaching_rail(coach_col)
        self._build_track_map(parent)
        self._build_progression_footer(parent)

    def _build_status_rail(self, col):
        head = tk.Frame(col, bg=_C["bg"])
        head.pack(fill="x", pady=(2, 4))
        self._section_label(head, "Connection", fg=_C["cyan"]).pack(side="left")
        self._stamp(head, "VLR / 01").pack(side="right")

        conn = tk.Frame(col, bg=_C["bg"])
        conn.pack(fill="x", pady=(0, 4))
        self._conn_dot = tk.Canvas(conn, width=10, height=10, bg=_C["bg"], highlightthickness=0)
        self._conn_dot.pack(side="left")
        self._conn_dot.create_oval(2, 2, 9, 9, fill=_C["ghost"], outline="")
        self._conn_text = tk.Label(conn, text="OFFLINE", font=self.F["label"], bg=_C["bg"], fg=_C["slate"])
        self._conn_text.pack(side="left", padx=(8, 0))

        for var in [self.ribbon_track_var, self.ribbon_car_var]:
            lbl = tk.Label(col, textvariable=var, font=self.F["body_sm"], bg=_C["bg"], fg=_C["slate"], anchor="w", justify="left")
            lbl.pack(fill="x")
            self._bind_wrap(lbl, col, padding=12, minimum=120)
        self._hair(col)

        pos_head = tk.Frame(col, bg=_C["bg"])
        pos_head.pack(fill="x", pady=(14, 4))
        self._section_label(pos_head, "Position", fg=_C["ghost"]).pack(side="left")
        self._stamp(pos_head, "POS-01").pack(side="right")
        tk.Label(col, textvariable=self.snap_position_var, font=self.F["digit_xl"], bg=_C["bg"], fg=_C["white"], anchor="w").pack(anchor="w", pady=(0, 6))
        self._hair(col)

        timing_head = tk.Frame(col, bg=_C["bg"])
        timing_head.pack(fill="x", pady=(14, 6))
        self._section_label(timing_head, "Timing", fg=_C["ghost"]).pack(side="left")
        self._stamp(timing_head, "TIM-LIVE").pack(side="right")
        lap_row = tk.Frame(col, bg=_C["bg"])
        lap_row.pack(fill="x", pady=(0, 8))
        tk.Label(lap_row, text="LAP TIME", font=self.F["label_xs"], bg=_C["bg"], fg=_C["ghost"]).pack(side="left")
        tk.Label(lap_row, textvariable=self.snap_avg_pace_var, font=self.F["digit_md"], bg=_C["bg"], fg=_C["green"]).pack(side="right")

        # Gap-ahead / gap-behind live meters were intentionally removed from
        # the main command-center UI. Radar, Battle Board, and Battle Knowledge
        # now own live race spacing. Keep these hidden attributes only for
        # backward compatibility with older code paths.
        self._gap_ahead_trend = tk.Label(col, bg=_C["bg"])
        self._gap_behind_trend = tk.Label(col, bg=_C["bg"])
        self.gap_ahead_bar = tk.Canvas(col, height=1, width=1, bg=_C["bg"], highlightthickness=0)
        self.gap_behind_bar = tk.Canvas(col, height=1, width=1, bg=_C["bg"], highlightthickness=0)
        self._hair(col)

        sys_head = tk.Frame(col, bg=_C["bg"])
        sys_head.pack(fill="x", pady=(14, 6))
        self._section_label(sys_head, "System", fg=_C["ghost"]).pack(side="left")
        self._stamp(sys_head, "SYS").pack(side="right")
        for var in [self.ribbon_mic_var, self.ribbon_voice_var, self.ribbon_baseline_var]:
            lbl = tk.Label(col, textvariable=var, font=self.F["mono_sm"], bg=_C["bg"], fg=_C["steel"], anchor="w", justify="left")
            lbl.pack(fill="x", pady=1)
            self._bind_wrap(lbl, col, padding=12, minimum=120)
        self._inc_label = tk.Label(col, textvariable=self.snap_incidents_var, font=self.F["mono_sm"], bg=_C["bg"], fg=_C["red_hot"], anchor="w")
        self._inc_label.pack(fill="x", pady=(8, 0))

    def _build_mission_control(self, col):
        hero_head = tk.Frame(col, bg=_C["bg"])
        hero_head.pack(fill="x", pady=(2, 4))
        self._section_label(hero_head, "Active Radio Call", fg=_C["red"]).pack(side="left")
        self._radio_dot = tk.Canvas(hero_head, width=10, height=10, bg=_C["bg"], highlightthickness=0)
        self._radio_dot.pack(side="left", padx=(8, 0))
        self._radio_dot.create_oval(2, 2, 9, 9, fill=_C["red"], outline="")
        self._stamp(hero_head, "VLR / COMM-LIVE").pack(side="right")

        hero = tk.Frame(col, bg=_C["bg"])
        hero.pack(fill="x", pady=(0, 4))
        tk.Label(hero, text="\u201C", font=(_SERIF, 44), bg=_C["bg"], fg=_C["red"]).pack(side="left", anchor="n", padx=(0, 6))
        quote_col = tk.Frame(hero, bg=_C["bg"])
        quote_col.pack(side="left", fill="both", expand=True)
        quote_lbl = tk.Label(
            quote_col,
            textvariable=self.last_main_message,
            font=self.F["serif_call"],
            bg=_C["bg"],
            fg=_C["white"],
            anchor="nw",
            justify="left",
            height=4,
        )
        quote_lbl.pack(fill="x", anchor="w")
        self._bind_wrap(quote_lbl, quote_col, padding=10, minimum=160)

        attr_row = tk.Frame(col, bg=_C["bg"])
        attr_row.pack(fill="x", pady=(0, 12))
        tk.Frame(attr_row, bg=_C["red"], height=1, width=24).pack(side="left", padx=(2, 8), pady=8)
        tk.Label(attr_row, text="Valor", font=self.F["serif_attr"], bg=_C["bg"], fg=_C["red"]).pack(side="left")
        tk.Label(attr_row, textvariable=self.sub_status_message, font=self.F["mono_xs"], bg=_C["bg"], fg=_C["steel"], anchor="w", justify="left").pack(side="left", padx=(10, 0), fill="x", expand=True)
        self._hair(col)

        ts_head = tk.Frame(col, bg=_C["bg"])
        ts_head.pack(fill="x", pady=(14, 6))
        self._section_label(ts_head, "Transcript", fg=_C["ghost"]).pack(side="left")
        self._stamp(ts_head, "VLR / COMM-LOG").pack(side="right")

        self.console = scrolledtext.ScrolledText(col, height=18, width=20, bg=_C["bg"], fg=_C["slate"], font=self.F["body"], state="disabled", relief="flat", bd=0, insertbackground=_C["cyan"], padx=0, pady=4, spacing1=2, spacing3=4, wrap="word", takefocus=0)
        self.console.pack(fill="both", expand=True, padx=0, pady=(0, 4))
        self.console.bind("<Key>", lambda e: "break")
        for _seq in ("<MouseWheel>", "<Button-4>", "<Button-5>", "<Shift-MouseWheel>"):
            self.console.bind(_seq, self._on_mousewheel, add="+")
        self.console.tag_config("ts", foreground=_C["ghost"], font=self.F["mono_xs"])
        self.console.tag_config("role_v", foreground=_C["red"], font=self.F["label_sm"])
        self.console.tag_config("role_d", foreground=_C["white"], font=self.F["label_sm"])
        self.console.tag_config("role_s", foreground=_C["cyan"], font=self.F["label_sm"])
        self.console.tag_config("role_f", foreground=_C["amber"], font=self.F["label_sm"])
        self.console.tag_config("role_i", foreground=_C["red_hot"], font=self.F["label_sm"])
        self.console.tag_config("role_p", foreground=_C["green"], font=self.F["label_sm"])
        self.console.tag_config("body_v", foreground=_C["white"], font=self.F["body"])
        self.console.tag_config("body_d", foreground=_C["slate"], font=self.F["body"])
        self.console.tag_config("body_s", foreground=_C["steel"], font=self.F["body_sm"])
        self.console.tag_config("body_f", foreground=_C["amber"], font=self.F["body_sm"])
        self.console.tag_config("body_i", foreground=_C["red_hot"], font=self.F["body_sm"])
        self.console.tag_config("body_p", foreground=_C["slate"], font=self.F["body_sm"])
        for color in ["#ff3333", "#33ff99", "#33ff33", "#00ffcc", "#ffff00", "#3399ff", "#ffaa00", "#8888ff", "#8899ff", "#888888", _C["red"], _C["green"], _C["cyan"], _C["amber"], "white"]:
            self.console.tag_config(color, foreground=color)

    def _build_coaching_rail(self, col):
        head = tk.Frame(col, bg=_C["bg"])
        head.pack(fill="x", pady=(2, 4))
        self._section_label(head, "Current Target", fg=_C["green"]).pack(side="left")
        self._stamp(head, "TGT-01").pack(side="right")
        target_lbl = tk.Label(col, textvariable=self.target_turn_var, font=self.F["headline"], bg=_C["bg"], fg=_C["white"], anchor="w", justify="left")
        target_lbl.pack(fill="x")
        self._bind_wrap(target_lbl, col, padding=12, minimum=140)

        tl_row = tk.Frame(col, bg=_C["bg"])
        tl_row.pack(fill="x", pady=(8, 0))
        tl_left = tk.Frame(tl_row, bg=_C["bg"])
        tl_left.pack(side="left", fill="y")
        tk.Label(tl_left, text="TIME LOSS", font=self.F["label_xs"], bg=_C["bg"], fg=_C["ghost"], anchor="w").pack(anchor="w")
        tk.Label(tl_left, textvariable=self.target_loss_var, font=self.F["digit_md"], bg=_C["bg"], fg=_C["red_hot"], anchor="w").pack(anchor="w")
        tk.Frame(tl_row, bg=_C["hairline"], width=1).pack(side="left", fill="y", padx=14, pady=4)
        tl_right = tk.Frame(tl_row, bg=_C["bg"])
        tl_right.pack(side="left", fill="both", expand=True)
        tk.Label(tl_right, text="ROOT CAUSE", font=self.F["label_xs"], bg=_C["bg"], fg=_C["ghost"], anchor="w").pack(anchor="w")
        root_lbl = tk.Label(tl_right, textvariable=self.target_root_cause_var, font=self.F["body_md"], bg=_C["bg"], fg=_C["amber"], anchor="w", justify="left")
        root_lbl.pack(anchor="w", fill="x")
        self._bind_wrap(root_lbl, tl_right, padding=8, minimum=80)
        self._hair(col)

        coach_head = tk.Frame(col, bg=_C["bg"])
        coach_head.pack(fill="x", pady=(14, 4))
        self._section_label(coach_head, "Coaching", fg=_C["green"]).pack(side="left")
        self._stamp(coach_head, "ACT-01").pack(side="right")
        coach_block = tk.Frame(col, bg=_C["green_dim"])
        coach_block.pack(fill="x", pady=(0, 12))
        tk.Frame(coach_block, bg=_C["green"], width=2).pack(side="left", fill="y")
        coach_lbl = tk.Label(coach_block, textvariable=self.target_action_var, font=self.F["body_md"], bg=_C["green_dim"], fg=_C["green"], anchor="w", justify="left", padx=12, pady=10)
        coach_lbl.pack(fill="x")
        self._bind_wrap(coach_lbl, col, padding=40, minimum=140)

        gp_row = tk.Frame(col, bg=_C["bg"])
        gp_row.pack(fill="x", pady=(0, 0))
        gp_left = tk.Frame(gp_row, bg=_C["bg"])
        gp_left.pack(side="left", fill="both", expand=True)
        tk.Label(gp_left, text="GOAL PACE", font=self.F["label_xs"], bg=_C["bg"], fg=_C["ghost"], anchor="w").pack(anchor="w")
        tk.Label(gp_left, textvariable=self.detail_goal_pace_var, font=self.F["digit_sm"], bg=_C["bg"], fg=_C["cyan"], anchor="w").pack(anchor="w", pady=(6, 0))
        tk.Frame(gp_row, bg=_C["hairline"], width=1).pack(side="left", fill="y", padx=14)
        gp_right = tk.Frame(gp_row, bg=_C["bg"])
        gp_right.pack(side="left", fill="both", expand=True)
        tk.Label(gp_right, text="VISIBLE LOSS", font=self.F["label_xs"], bg=_C["bg"], fg=_C["ghost"], anchor="w").pack(anchor="w")
        vl_lbl = tk.Label(gp_right, textvariable=self.detail_visible_var, font=self.F["mono_sm"], bg=_C["bg"], fg=_C["amber"], anchor="w", justify="left")
        vl_lbl.pack(anchor="w", fill="x", pady=(6, 0))
        self._bind_wrap(vl_lbl, gp_right, padding=8, minimum=80)
        self._hair(col)

        why_head = tk.Frame(col, bg=_C["bg"])
        why_head.pack(fill="x", pady=(14, 4))
        self._section_label(why_head, "Why", fg=_C["ghost"]).pack(side="left")
        self._stamp(why_head, "RSN-01").pack(side="right")
        why_reason = tk.Label(col, textvariable=self.detail_reason_var, font=self.F["body_sm"], bg=_C["bg"], fg=_C["slate"], anchor="w", justify="left")
        why_reason.pack(fill="x", pady=(2, 0))
        self._bind_wrap(why_reason, col, padding=12, minimum=140)
        self._hair(col)

        prog_head = tk.Frame(col, bg=_C["bg"])
        prog_head.pack(fill="x", pady=(14, 4))
        self._section_label(prog_head, "Progress", fg=_C["cyan"]).pack(side="left")
        self._stamp(prog_head, "PRG-01").pack(side="right")
        prog_focus = tk.Label(col, textvariable=self.prog_focus_var, font=self.F["body_sm"], bg=_C["bg"], fg=_C["white"], anchor="w", justify="left")
        prog_focus.pack(fill="x")
        self._bind_wrap(prog_focus, col, padding=12, minimum=140)
        prog_trend = tk.Label(col, textvariable=self.prog_trend_var, font=self.F["mono_sm"], bg=_C["bg"], fg=_C["slate"], anchor="w", justify="left")
        prog_trend.pack(fill="x", pady=(2, 0))
        self._bind_wrap(prog_trend, col, padding=12, minimum=140)

    def _build_track_map(self, parent):
        wrap = tk.Frame(parent, bg=_C["bg"])
        self.track_map_frame = wrap
        wrap.pack(fill="x", padx=18, pady=(18, 0))
        head = tk.Frame(wrap, bg=_C["bg"])
        head.pack(fill="x")
        self._section_label(head, "Track", fg=_C["cyan"]).pack(side="left")
        self.map_footer_1 = tk.StringVar(value="Position: --")
        self.map_footer_2 = tk.StringVar(value="Target: --")
        tk.Label(head, textvariable=self.map_footer_1, font=self.F["mono_sm"], bg=_C["bg"], fg=_C["slate"]).pack(side="left", padx=(14, 0))
        tk.Label(head, textvariable=self.map_footer_2, font=self.F["mono_sm"], bg=_C["bg"], fg=_C["green"]).pack(side="left", padx=(14, 0))
        self._stamp(head, "MAP / LIVE").pack(side="right")
        self.map_canvas = tk.Canvas(wrap, height=240, bg=_C["void"], highlightthickness=0)
        self.map_canvas.pack(fill="x", pady=(8, 0))
        self.map_canvas.bind("<Button-1>", self._handle_map_click)

    def _build_progression_footer(self, parent):
        wrap = tk.Frame(parent, bg=_C["bg"])
        self.progression_frame = wrap
        wrap.pack(fill="x", padx=18, pady=(18, 14))
        head = tk.Frame(wrap, bg=_C["bg"])
        head.pack(fill="x", pady=(0, 6))
        self._section_label(head, "Progression", fg=_C["ghost"]).pack(side="left")
        tk.Label(head, text="LAST 5 SESSIONS", font=self.F["label_xs"], bg=_C["bg"], fg=_C["ghost_dim"]).pack(side="left", padx=(10, 0))
        self._stamp(head, "PRG / 5SES").pack(side="right")
        strip = tk.Frame(wrap, bg=_C["bg"])
        strip.pack(fill="x")
        items = [("BEST", self.prog_mastery_var, _C["green"]), ("AVG", self.prog_consistency_var, _C["cyan"]), ("USABLE", self.prog_cleanliness_var, _C["white"]), ("WORST", self.prog_braking_var, _C["amber"]), ("LOSS", self.prog_exit_var, _C["red_hot"]), ("SESSIONS", self.prog_mid_var, _C["slate"])]
        for i, (lbl, var, fg) in enumerate(items):
            cell = tk.Frame(strip, bg=_C["bg"])
            cell.grid(row=0, column=i * 2, sticky="nsew", padx=0, pady=2)
            inner = tk.Frame(cell, bg=_C["bg"])
            inner.pack(fill="x", padx=14, pady=4)
            tk.Label(inner, text=lbl, font=self.F["label_xs"], bg=_C["bg"], fg=_C["ghost"], anchor="w").pack(anchor="w")
            tk.Label(inner, textvariable=var, font=self.F["mono_md"], bg=_C["bg"], fg=fg, anchor="w").pack(anchor="w", pady=(2, 0))
            strip.grid_columnconfigure(i * 2, weight=1, uniform="prog")
            if i < len(items) - 1:
                tk.Frame(strip, bg=_C["hairline"], width=1).grid(row=0, column=i * 2 + 1, sticky="ns", pady=4)
        notes = tk.Frame(wrap, bg=_C["bg"])
        notes.pack(fill="x", pady=(8, 0))
        for var, fg in [(self.prog_best_laps_var, _C["slate"]), (self.prog_worst_turns_var, _C["steel"]), (self.prog_notes_var, _C["green"]), (self.prog_focus_var, _C["slate"] )]:
            lbl = tk.Label(notes, textvariable=var, font=self.F["mono_sm"], bg=_C["bg"], fg=fg, anchor="w", justify="left")
            lbl.pack(fill="x", pady=1)
            self._bind_wrap(lbl, notes, padding=12, minimum=240)

    # ═══════════════════════════════════════════════
    # FILM ROOM SCREEN
    # ═══════════════════════════════════════════════
    def _build_film_screen(self, parent):
        body = tk.Frame(parent, bg=_C["bg"])
        self.film_body_frame = body
        body.pack(fill="both", expand=True, padx=18, pady=(14, 0))

        hero = tk.Frame(body, bg=_C["bg"])
        self.film_context_frame = hero
        hero.pack(fill="x", pady=(0, 14))
        head = tk.Frame(hero, bg=_C["bg"])
        head.pack(fill="x")
        self._section_label(head, "Review Context", fg=_C["cyan"]).pack(side="left")
        self._stamp(head, "FLM / CTX").pack(side="right")
        hero_top = tk.Frame(hero, bg=_C["bg"])
        hero_top.pack(fill="x", pady=(4, 0))
        hero_left = tk.Frame(hero_top, bg=_C["bg"])
        hero_left.pack(side="left", fill="both", expand=True)
        headline_lbl = tk.Label(hero_left, textvariable=self.review_headline_var, font=self.F["headline_lg"], bg=_C["bg"], fg=_C["white"], anchor="w", justify="left")
        headline_lbl.pack(fill="x", anchor="w")
        self._bind_wrap(headline_lbl, hero_left, padding=20, minimum=260)
        sub_lbl = tk.Label(hero_left, textvariable=self.review_subtext_var, font=self.F["body_sm"], bg=_C["bg"], fg=_C["slate"], anchor="w", justify="left")
        sub_lbl.pack(fill="x", anchor="w", pady=(6, 0))
        self._bind_wrap(sub_lbl, hero_left, padding=20, minimum=260)
        hero_right = tk.Frame(hero_top, bg=_C["bg"])
        hero_right.pack(side="right", anchor="ne")
        meta_grid = tk.Frame(hero_right, bg=_C["bg"])
        meta_grid.pack()
        for i, var in enumerate([self.replay_state_var, self.replay_lap_var, self.replay_time_var, self.replay_camera_var]):
            cell = tk.Frame(meta_grid, bg=_C["void"], highlightthickness=1, highlightbackground=_C["hairline"])
            cell.grid(row=i // 2, column=i % 2, padx=3, pady=3, sticky="ew")
            tk.Label(cell, textvariable=var, bg=_C["void"], fg=_C["white"], font=self.F["label"], padx=12, pady=6).pack()
        self._hair(body)

        cols = tk.Frame(body, bg=_C["bg"])
        cols.pack(fill="both", expand=True, pady=(14, 0))
        left = tk.Frame(cols, bg=_C["bg"])
        self.film_telemetry_frame = left
        left.pack(side="left", fill="both", expand=True)

        tele_head = tk.Frame(left, bg=_C["bg"])
        tele_head.pack(fill="x")
        self._section_label(tele_head, "Telemetry", fg=_C["cyan"]).pack(side="left")
        tab_frame = tk.Frame(tele_head, bg=_C["bg"])
        tab_frame.pack(side="right")
        self._tab_buttons = {}
        for t in ["Speed", "Brake", "Throttle", "Steering"]:
            btn = tk.Button(tab_frame, text=t.upper(), command=lambda tab=t: self._switch_telemetry_tab(tab), bg=_C["cyan_dim"] if t == "Speed" else _C["void"], fg=_C["cyan"] if t == "Speed" else _C["ghost"], activebackground=_C["cyan_soft"], activeforeground=_C["white"], font=self.F["label_xs"], padx=10, pady=4, relief="flat", cursor="hand2", bd=0, highlightthickness=1, highlightbackground=_C["hairline"])
            btn.pack(side="left", padx=2)
            self._tab_buttons[t] = btn
        self.graph_canvas = tk.Canvas(left, height=200, bg=_C["void"], highlightthickness=0)
        self.graph_canvas.pack(fill="x", pady=(8, 14))

        bot = tk.Frame(left, bg=_C["bg"])
        bot.pack(fill="both", expand=True)
        map_wrap = tk.Frame(bot, bg=_C["bg"])
        self.film_map_frame = map_wrap
        map_wrap.pack(side="left", fill="both", expand=True, padx=(0, 10))
        mh = tk.Frame(map_wrap, bg=_C["bg"])
        mh.pack(fill="x")
        self._section_label(mh, "Replay Map", fg=_C["cyan"]).pack(side="left")
        self._stamp(mh, "FLM / MAP").pack(side="right")
        self._film_map_canvas = tk.Canvas(map_wrap, height=200, bg=_C["void"], highlightthickness=0)
        self._film_map_canvas.pack(fill="x", pady=(8, 0))

        # Film-review tools live under the replay map. That uses the dead space
        # below the track map in windowed mode and keeps the debrief log wide.
        right = tk.Frame(map_wrap, bg=_C["bg"])
        self.film_tools_frame = right
        right.pack(fill="both", expand=True, pady=(10, 0))

        chat_wrap = tk.Frame(bot, bg=_C["bg"])
        self.film_debrief_frame = chat_wrap
        chat_wrap.pack(side="left", fill="both", expand=True)
        ch = tk.Frame(chat_wrap, bg=_C["bg"])
        ch.pack(fill="x")
        self._section_label(ch, "Debrief Log", fg=_C["cyan"]).pack(side="left")
        self._stamp(ch, "FLM / LOG").pack(side="right")
        self.film_console = scrolledtext.ScrolledText(chat_wrap, height=8, bg=_C["void"], fg=_C["slate"], font=self.F["body_sm"], state="disabled", relief="flat", bd=0, insertbackground=_C["cyan"], padx=12, pady=8, wrap="word")
        self.film_console.pack(fill="both", expand=True, pady=(8, 0))
        self.film_console.bind("<Key>", lambda e: "break")
        for color in ["#ff3333", "#33ff99", "#00ffcc", "white", _C["red"], _C["green"], _C["cyan"], _C["amber"], _C["slate"]]:
            self.film_console.tag_config(color, foreground=color)

        film_tools_badge = tk.Frame(right, bg=_C["bg"])
        film_tools_badge.pack(fill="x", pady=(0, 6))
        self._section_label(film_tools_badge, "Film Review Tools", fg=_C["amber"]).pack(side="left")
        self._stamp(film_tools_badge, "W3 + EYES ACTIVE").pack(side="right")

        worst_head = tk.Frame(right, bg=_C["bg"])
        self.film_worst_frame = worst_head
        worst_head.pack(fill="x", pady=(8, 4))
        self._section_label(worst_head, "Driver 3 Worst Turns", fg=_C["amber"]).pack(side="left")
        self._stamp(worst_head, "FR / W3").pack(side="right")
        self.film_review_focus_label = tk.Label(
            right, textvariable=self.film_review_focus_var,
            font=self.F["mono_sm"], bg=_C["bg"], fg=_C["cyan"],
            anchor="w", justify="left",
        )
        self.film_review_focus_label.pack(fill="x", pady=(0, 4))
        self._film_worst_widgets = []
        for idx, var in enumerate([self.film_worst_1_var, self.film_worst_2_var, self.film_worst_3_var]):
            row = tk.Frame(right, bg=_C["void"], highlightthickness=1, highlightbackground=_C["hairline"])
            row.pack(fill="x", pady=(0, 5))
            lbl = tk.Label(
                row, textvariable=var, font=self.F["mono_sm"],
                bg=_C["void"], fg=_C["slate"], anchor="w", justify="left",
                wraplength=250,
            )
            lbl.pack(fill="x", padx=8, pady=(6, 3))
            btns = tk.Frame(row, bg=_C["void"])
            btns.pack(fill="x", padx=6, pady=(0, 6))
            # Keep this box honest: BEST/WORST version jumps can be ambiguous
            # when replay lap numbering diverges from iRacing practice laps. The
            # compare action still uses the saved best/worst examples, while
            # SHOW THIS LAP simply moves the current replay lap to this turn.
            for label, mode, accent in [("SHOW THIS LAP", "show_current", _C["amber"]), ("COMPARE", "compare", _C["cyan"])]:
                b = self._flat_button(
                    btns, label,
                    command=lambda m=mode, i=idx: self._trigger_film_worst_turn_action(m, i),
                    accent=accent, font=self.F["label_xs"], padx=4, pady=4,
                )
                b.pack(side="left", fill="x", expand=True, padx=1)
            self._film_worst_widgets.append((row, lbl, btns))

        moment_head = tk.Frame(right, bg=_C["bg"])
        self.film_moments_frame = moment_head
        moment_head.pack(fill="x", pady=(8, 4))
        self._section_label(moment_head, "Key Moments", fg=_C["cyan"]).pack(side="left")
        self._stamp(moment_head, "FR / MOM").pack(side="right")
        for var in [self.film_moment_1_var, self.film_moment_2_var, self.film_moment_3_var]:
            lbl = tk.Label(
                right, textvariable=var, font=self.F["mono_sm"],
                bg=_C["bg"], fg=_C["slate"], anchor="w", justify="left",
            )
            lbl.pack(fill="x", pady=1)

        eyes_head = tk.Frame(right, bg=_C["bg"])
        self.film_eyes_frame = eyes_head
        eyes_head.pack(fill="x", pady=(10, 4))
        self._section_label(eyes_head, "Coaching Eyes", fg=_C["green"]).pack(side="left")
        self._stamp(eyes_head, "FR / EYES").pack(side="right")
        eyes_ctl = tk.Frame(right, bg=_C["bg"])
        eyes_ctl.pack(fill="x", pady=(0, 5))
        self.film_coaching_eyes_label = tk.Label(
            eyes_ctl, textvariable=self.film_coaching_eyes_var,
            font=self.F["mono_sm"], bg=_C["bg"], fg=_C["green"],
            anchor="w", justify="left",
        )
        self.film_coaching_eyes_label.pack(side="left", fill="x", expand=True)
        for label, prompt, accent in [
            ("ON", "coaching eyes on", _C["green"]),
            ("QUIET", "coaching eyes quiet", _C["cyan"]),
            ("OFF", "coaching eyes off", _C["slate"]),
        ]:
            self._flat_button(
                eyes_ctl, label, command=lambda p=prompt: self._trigger_question(p),
                accent=accent, font=self.F["label_xs"], padx=4, pady=4,
            ).pack(side="left", padx=(3, 0))

        self._film_eyes_widgets = []
        for idx, var in enumerate([self.film_eyes_1_var, self.film_eyes_2_var, self.film_eyes_3_var]):
            row = tk.Frame(right, bg=_C["void"], highlightthickness=1, highlightbackground=_C["hairline"])
            row.pack(fill="x", pady=(0, 5))
            lbl = tk.Label(
                row, textvariable=var, font=self.F["mono_sm"],
                bg=_C["void"], fg=_C["slate"], anchor="w", justify="left",
                wraplength=205,
            )
            lbl.pack(side="left", fill="both", expand=True, padx=8, pady=7)
            btn = self._flat_button(
                row, "DIVE DEEPER", command=lambda i=idx: self._trigger_film_eyes_dive(i),
                accent=_C["green"], font=self.F["label_xs"], padx=6, pady=5,
            )
            btn.pack(side="right", padx=(0, 6), pady=6)
            self._film_eyes_widgets.append((row, lbl, btn))
        try:
            self._apply_film_coaching_eyes_log([])
        except Exception:
            pass

        ask_head = tk.Frame(right, bg=_C["bg"])
        ask_head.pack(fill="x")
        self._section_label(ask_head, "Ask Valor", fg=_C["cyan"]).pack(side="left")
        self._stamp(ask_head, "ASK-01").pack(side="right")
        for txt in ["What did I do wrong here?", "Compare this to baseline", "Run the guided debrief", "Give me the race summary"]:
            self._question_row(right, txt)
        self._flat_button(right, "GUIDED DEBRIEF", command=lambda: self._trigger_quick_action("guided_debrief"), accent=_C["red"], primary=True, font=self.F["label_lg"], padx=12, pady=14).pack(fill="x", pady=(12, 6))
        self._flat_button(right, "RACE SUMMARY", command=lambda: self._trigger_quick_action("race_summary"), accent=_C["cyan"], primary=True, font=self.F["label_lg"], padx=12, pady=14).pack(fill="x", pady=(0, 12))

        rc_head = tk.Frame(right, bg=_C["bg"])
        rc_head.pack(fill="x", pady=(4, 4))
        self._section_label(rc_head, "Replay", fg=_C["ghost"]).pack(side="left")
        self._stamp(rc_head, "RPL-CTL").pack(side="right")
        rc_grid = tk.Frame(right, bg=_C["bg"])
        rc_grid.pack(fill="x", pady=(0, 12))
        actions = [("PLAY", "pause_play"), ("-5s", "jump_back"), ("+5s", "jump_fwd"), ("BEST", "jump_best"), ("INCIDENT", "show_incident"), ("LIVE", "back_to_live")]
        for i, (txt, cmd) in enumerate(actions):
            b = self._flat_button(rc_grid, txt, command=lambda c=cmd: self._trigger_quick_action(c), accent=_C["slate"], font=self.F["label_xs"], padx=4, pady=6)
            b.grid(row=i // 3, column=i % 3, sticky="ew", padx=2, pady=2)
        for c in range(3):
            rc_grid.grid_columnconfigure(c, weight=1)

        kpi_head = tk.Frame(right, bg=_C["bg"])
        kpi_head.pack(fill="x", pady=(4, 4))
        self._section_label(kpi_head, "Session Debrief", fg=_C["cyan"]).pack(side="left")
        self._stamp(kpi_head, "DBR-01").pack(side="right")
        kpi_grid = tk.Frame(right, bg=_C["bg"])
        kpi_grid.pack(fill="x", pady=(0, 4))
        kpi_items = [("BEST LAP", self.kpi_best_lap_var, _C["green"]), ("MOST LOST", self.kpi_most_lost_var, _C["red_hot"]), ("ROOT TREND", self.kpi_root_trend_var, _C["amber"]), ("NET POS", self.kpi_net_var, _C["green"]), ("INCIDENTS", self.kpi_inc_var, _C["red_hot"])]
        for i, (lbl, var, fg) in enumerate(kpi_items):
            cell = tk.Frame(kpi_grid, bg=_C["bg"])
            r, c = divmod(i, 2)
            cell.grid(row=r, column=c, sticky="nsew", padx=2, pady=2)
            tk.Label(cell, text=lbl, font=self.F["label_xs"], bg=_C["bg"], fg=_C["ghost"], anchor="w").pack(anchor="w", padx=10, pady=(6, 0))
            tk.Label(cell, textvariable=var, font=self.F["mono"], bg=_C["bg"], fg=fg, anchor="w").pack(anchor="w", padx=10, pady=(2, 6))
        for c in range(2):
            kpi_grid.grid_columnconfigure(c, weight=1)


    def _question_row(self, parent, txt):
        self._flat_button(parent, txt, command=lambda t=txt: self._trigger_question(t), accent=_C["slate"], font=self.F["body_sm"], padx=12, pady=8, anchor="w").pack(fill="x", pady=2)

    def _trigger_film_worst_turn_action(self, mode, idx):
        try:
            rows = list(getattr(self, "_film_worst_rows", []) or [])
            row = rows[int(idx)] if 0 <= int(idx) < len(rows) else None
            if not isinstance(row, dict):
                return
            turn = str(row.get("turn") or row.get("name") or "").strip()
            if not turn or turn == "--":
                return
            mode = str(mode or "compare").lower().strip()
            if mode in {"show_current", "show", "current"}:
                # UI-only replay navigation. This intentionally uses the lap
                # currently being reviewed instead of trying to resolve the
                # stored worst/best lap. The row still displays the saved worst
                # lap as reference.
                self._trigger_quick_action(f"film_turn_show_current:{turn}")
            else:
                self._trigger_question(f"compare best and worst version of {turn}")
        except Exception:
            pass

    def _trigger_film_eyes_dive(self, idx):
        try:
            rows = list(getattr(self, "_film_eyes_rows", []) or [])
            row = rows[int(idx)] if 0 <= int(idx) < len(rows) else None
            if not isinstance(row, dict):
                return
            ident = row.get("id")
            if ident in [None, "", "--"]:
                return
            self._trigger_quick_action(f"film_eyes_dive:{ident}")
        except Exception:
            pass



    def _build_team_hub_screen(self, parent):
        """Build the Team Hub Pit Wall UI.

        This is a Tkinter implementation of the supplied pit-wall HTML concept:
        left-side access/live controls, a cloud-verified gate, track-session
        directory, baseline garage, driver cards, turn board, leaderboard, and
        Team PTT prompts. The dashboard remains locked until Wix verifies the
        access key + team name + join code + driver name.
        """
        try:
            # Stable Team Hub state vars. Keep the original names because main.py
            # and earlier UI updates expect them.
            self.team_status_var = tk.StringVar(value="Team Hub locked. Connect with a Driver Access Key, then create or verify the team.")
            self.team_name_var = tk.StringVar(value="Team: --")
            self.team_session_var = tk.StringVar(value="Session: --")
            self.team_goal_var = tk.StringVar(value="Goal: --")
            self.team_reference_var = tk.StringVar(value="Valor Official Baseline")
            self.team_sync_var = tk.StringVar(value="Cloud sync: waiting")
            self.team_baselines_var = tk.StringVar(value="No active baselines yet.")
            self.team_driver_cards_var = tk.StringVar(value="No driver cards yet.")
            self.team_leaderboard_var = tk.StringVar(value="No leaderboard yet.")
            self.team_insights_var = tk.StringVar(value="Team insights will appear after shared baselines or completed Team Drive laps.")
            self.team_turn_board_var = tk.StringVar(value="No turn-by-turn team board yet.")
            self.team_games_roster_var = tk.StringVar(value="Roster live awareness waiting for Team Hub.")
            self.team_games_track_map_var = tk.StringVar(value="Track Map War waiting for turn data.")
            self.team_games_sector_var = tk.StringVar(value="Sector War waiting for turn data.")
            self.team_games_pace_box_var = tk.StringVar(value="Pace Box waiting for clean laps.")
            self.team_games_license_var = tk.StringVar(value="5-Lap License Ready waiting for clean laps.")
            self.team_games_tow_var = tk.StringVar(value="Tow Control idle.")
            self.team_games_badges_var = tk.StringVar(value="Badges waiting for team data.")
            self.team_tow_lead_var = tk.StringVar(value="")
            self.team_tow_chase_var = tk.StringVar(value="")
            self.team_games_metric_vars = {
                "track_map_war": tk.StringVar(value="CONTROL HUNT"),
                "sector_war": tk.StringVar(value="SECTOR FIGHT"),
                "pace_box": tk.StringVar(value="TARGET WINDOW"),
                "license_ready": tk.StringVar(value="5 CLEAN LAPS"),
                "badges": tk.StringVar(value="LIVE UNLOCKS"),
            }
            self.team_tow_metric_var = tk.StringVar(value="IDLE")
            self.team_games_target_input_var = tk.StringVar(value="")
            self.team_games_target_status_var = tk.StringVar(value="Target not locked — type a lap time and lock it for Pace Box + 5-Lap License.")
            self._team_game_canvases = {}
            self._team_static_geometry_cache = {}
            self._team_game_tow_label_to_id = {}
            self._team_game_roster_vars = {}

            self.team_form_team_name_var = tk.StringVar(value="")
            self.team_form_password_var = tk.StringVar(value="")
            self.team_form_driver_var = tk.StringVar(value="")
            self.team_form_session_var = tk.StringVar(value="")
            self.team_form_goal_var = tk.StringVar(value="")

            self.team_chip_access_var = tk.StringVar(value="TEAM LOCKED")
            self.team_chip_sync_var = tk.StringVar(value="CLOUD WAITING")
            self.team_chip_reference_var = tk.StringVar(value="VALOR BASE")
            self.team_chip_mic_var = tk.StringVar(value="MIC --")
            self.team_roster_count_var = tk.StringVar(value="DRIVERS 0")
            self.team_baseline_count_var = tk.StringVar(value="BASELINES 0")
            self.team_report_type_var = tk.StringVar(value="Team Summary")
            self.team_report_compare_a_var = tk.StringVar(value="Valor Official Baseline")
            self.team_report_compare_b_var = tk.StringVar(value="Fastest Team Baseline")
            self._team_report_label_to_id = {"Valor Official Baseline": "VALOR_OFFICIAL", "Fastest Team Baseline": ""}
            self.team_report_status_var = tk.StringVar(value="Reports: choose a type and comparison pair, then generate a printable Team Hub report.")
            self.team_pit_wall_prompt_var = tk.StringVar(value="Team radio prompts appear here after sign-in. Ask about baselines, turn winners, team optimal, and team homework.")
            self.team_session_lock_var = tk.StringVar(value="SAVE SESSION")
            self.team_access_logged_in_var = tk.StringVar(value="Team sign-in: not verified")
            self._team_access_form_visible = True

            self._team_context = {}
            self._team_baseline_ids = []
            self._team_selected_baseline_id = ""
            self._team_turn_expanded = set()
            self.team_baseline_listbox = None

            # Root grid for this mode.
            outer = tk.Frame(parent, bg=_C["bg"])
            outer.pack(fill="both", expand=True, padx=0, pady=0)
            outer.grid_columnconfigure(0, weight=0, minsize=290)
            outer.grid_columnconfigure(1, weight=1)
            outer.grid_rowconfigure(0, weight=1)

            # ─────────────────────────────────────
            # Sidebar: access gate + live essentials
            # ─────────────────────────────────────
            sidebar = tk.Frame(outer, bg=_C["void"], highlightthickness=1, highlightbackground=_C["hairline"])
            sidebar.grid(row=0, column=0, sticky="nsew")
            self.team_sidebar_frame = sidebar

            brand = tk.Frame(sidebar, bg=_C["void"])
            brand.pack(fill="x", padx=14, pady=(14, 8))
            tk.Label(brand, text="VALOR", bg=_C["void"], fg=_C["green"], font=self.F.get("display_lg", self.F["headline_lg"]), anchor="w").pack(side="left")
            tk.Label(brand, text="TEAM HUB", bg=_C["void"], fg=_C["ghost"], font=self.F["mono_xs"], anchor="w", justify="left").pack(side="left", padx=(12, 0))

            self._team_sidebar_section(sidebar, "Team Access", _C["green"])
            form = tk.Frame(sidebar, bg=_C["void"])
            form.pack(fill="x", padx=14, pady=(4, 10))
            self.team_access_form_frame = form

            def _entry(parent_frame, label, var, show=""):
                wrap = tk.Frame(parent_frame, bg=_C["void"])
                wrap.pack(fill="x", pady=(0, 7))
                tk.Label(wrap, text=str(label).upper(), bg=_C["void"], fg=_C["ghost"], font=self.F["label_xs"], anchor="w").pack(anchor="w", fill="x")
                ent = tk.Entry(
                    wrap, textvariable=var, show=show,
                    bg=_C["tile_alt"], fg=_C["white"], insertbackground=_C["cyan"],
                    relief="flat", bd=5, font=self.F["mono"],
                    highlightthickness=1, highlightbackground=_C["hairline"], highlightcolor=_C["green"],
                )
                ent.pack(fill="x", pady=(2, 0))
                return ent

            _entry(form, "Team Name", self.team_form_team_name_var)
            _entry(form, "Team Password / Join Code", self.team_form_password_var, show="•")
            _entry(form, "Driver Name", self.team_form_driver_var)
            tk.Label(form, text="Use your exact iRacing display name here for live teammate awareness, team dots, and Tow Control matching.", bg=_C["void"], fg=_C["steel"], font=self.F["body_xs"], anchor="w", justify="left", wraplength=250).pack(fill="x", pady=(4, 0))

            btn_row = tk.Frame(form, bg=_C["void"])
            btn_row.pack(fill="x", pady=(4, 0))
            self._flat_button(btn_row, "CREATE / VERIFY", command=self._team_submit_access_form, accent=_C["green"], primary=True, font=self.F["label"], padx=10, pady=8).pack(side="left", fill="x", expand=True, padx=(0, 6))
            self._flat_button(btn_row, "SYNC", command=lambda: self._trigger_quick_action("team_hub_refresh"), accent=_C["cyan"], font=self.F["label"], padx=10, pady=8).pack(side="left", fill="x", expand=True)

            self.team_logged_in_frame = tk.Frame(sidebar, bg=_C["void"])
            tk.Label(self.team_logged_in_frame, textvariable=self.team_access_logged_in_var, bg=_C["tile_alt"], fg=_C["green"], font=self.F["mono_xs"], anchor="w", justify="left", wraplength=250, padx=10, pady=8).pack(fill="x", padx=14, pady=(4, 7))
            self._flat_button(self.team_logged_in_frame, "CHANGE DRIVER NAME", command=self._team_show_access_form, accent=_C["amber"], font=self.F["label"], padx=10, pady=8).pack(fill="x", padx=14, pady=(0, 6))
            self._flat_button(self.team_logged_in_frame, "SYNC", command=lambda: self._trigger_quick_action("team_hub_refresh"), accent=_C["cyan"], font=self.F["label"], padx=10, pady=8).pack(fill="x", padx=14, pady=(0, 6))
            self._flat_button(self.team_logged_in_frame, "RESET SIGN-IN", command=lambda: self._trigger_quick_action("team_reset_sign_in"), accent=_C["slate"], font=self.F["label"], padx=10, pady=8).pack(fill="x", padx=14, pady=(0, 8))

            goal_frame = tk.Frame(sidebar, bg=_C["void"])
            goal_frame.pack(fill="x", padx=14, pady=(0, 10))
            self.team_goal_frame = goal_frame
            _entry(goal_frame, "Session Goal / Homework", self.team_form_goal_var)
            self._flat_button(goal_frame, "UPDATE GOAL", command=lambda: self._trigger_quick_action("team_update_goal"), accent=_C["amber"], font=self.F["label"], padx=10, pady=8).pack(fill="x", pady=(0, 0))

            tk.Label(sidebar, textvariable=self.team_status_var, bg=_C["void"], fg=_C["green"], font=self.F["mono_xs"], anchor="w", justify="left", wraplength=250).pack(fill="x", padx=14, pady=(0, 4))
            tk.Label(sidebar, textvariable=self.team_goal_var, bg=_C["void"], fg=_C["steel"], font=self.F["body_xs"], anchor="w", justify="left", wraplength=250).pack(fill="x", padx=14, pady=(0, 12))

            self._team_sidebar_section(sidebar, "Live Essentials", _C["red"])
            live_grid = tk.Frame(sidebar, bg=_C["void"])
            live_grid.pack(fill="x", padx=14, pady=(4, 12))
            for c in range(2):
                live_grid.grid_columnconfigure(c, weight=1)
            self._team_metric_tile(live_grid, "Track", self.track_name_var, _C["cyan"]).grid(row=0, column=0, sticky="ew", padx=(0, 5), pady=5)
            self._team_metric_tile(live_grid, "Car", self.car_name_var, _C["slate"]).grid(row=0, column=1, sticky="ew", padx=(5, 0), pady=5)
            self._team_metric_tile(live_grid, "Position", self.snap_position_var, _C["green"]).grid(row=1, column=0, sticky="ew", padx=(0, 5), pady=5)
            self._team_metric_tile(live_grid, "Incidents", self.snap_incidents_var, _C["amber"]).grid(row=1, column=1, sticky="ew", padx=(5, 0), pady=5)
            self._team_metric_tile(live_grid, "Gap Ahead", self.snap_gap_ahead_var, _C["cyan"]).grid(row=2, column=0, sticky="ew", padx=(0, 5), pady=5)
            self._team_metric_tile(live_grid, "Gap Behind", self.snap_gap_behind_var, _C["purple"]).grid(row=2, column=1, sticky="ew", padx=(5, 0), pady=5)
            self._team_metric_tile(live_grid, "Avg Pace", self.snap_avg_pace_var, _C["green"]).grid(row=3, column=0, columnspan=2, sticky="ew", padx=0, pady=5)

            self._team_sidebar_section(sidebar, "Current Target", _C["amber"])
            tk.Label(sidebar, textvariable=self.target_turn_var, bg=_C["void"], fg=_C["amber"], font=self.F["headline"], anchor="w", justify="left", wraplength=250).pack(fill="x", padx=14, pady=(4, 0))
            tk.Label(sidebar, textvariable=self.target_action_var, bg=_C["void"], fg=_C["slate"], font=self.F["body_xs"], anchor="w", justify="left", wraplength=250).pack(fill="x", padx=14, pady=(2, 14))

            # ─────────────────────────────────────
            # Main pit-wall area
            # ─────────────────────────────────────
            main = tk.Frame(outer, bg=_C["bg"])
            main.grid(row=0, column=1, sticky="nsew")
            main.grid_columnconfigure(0, weight=1)
            main.grid_rowconfigure(3, weight=1)
            self.team_pitwall_main = main

            # Status strip inspired by the HTML top bar.
            status = tk.Frame(main, bg=_C["void"], highlightthickness=1, highlightbackground=_C["hairline"])
            status.grid(row=0, column=0, sticky="ew")
            tk.Label(status, text="PIT WALL", bg=_C["void"], fg=_C["green"], font=self.F["display"], anchor="w").pack(side="left", padx=(18, 18), pady=12)
            self._team_status_chip(status, self.team_chip_access_var, _C["green"]).pack(side="left", padx=(0, 10), pady=10)
            self._team_status_chip(status, self.team_chip_sync_var, _C["cyan"]).pack(side="left", padx=(0, 10), pady=10)
            self._team_status_chip(status, self.team_chip_reference_var, _C["amber"]).pack(side="left", padx=(0, 10), pady=10)
            self._team_status_chip(status, self.team_chip_mic_var, _C["ghost"]).pack(side="left", padx=(0, 10), pady=10)
            tk.Label(status, textvariable=self.team_roster_count_var, bg=_C["void"], fg=_C["slate"], font=self.F["mono_xs"], anchor="e").pack(side="right", padx=(10, 18))
            tk.Label(status, textvariable=self.team_baseline_count_var, bg=_C["void"], fg=_C["slate"], font=self.F["mono_xs"], anchor="e").pack(side="right", padx=(10, 0))

            # Session directory row. Hidden in locked state by update method.
            session_panel = tk.Frame(main, bg=_C["bg"])
            session_panel.grid(row=1, column=0, sticky="ew", padx=18, pady=(14, 8))
            self.team_session_panel = session_panel
            tk.Label(session_panel, text="TRACK SESSION DIRECTORY", bg=_C["bg"], fg=_C["ghost"], font=self.F["label"], anchor="w").pack(anchor="w")
            session_head_actions = tk.Frame(session_panel, bg=_C["bg"])
            session_head_actions.pack(fill="x", pady=(4, 0))
            self.team_session_tabs_frame = tk.Frame(session_head_actions, bg=_C["bg"])
            self.team_session_tabs_frame.pack(side="left", fill="x", expand=True)
            self._flat_button(session_head_actions, "DELETE SESSION", command=lambda: self._trigger_quick_action("team_delete_session"), accent=_C["red"], font=self.F["label"], padx=12, pady=7).pack(side="right", padx=(8, 0), pady=(0, 4))
            self._flat_button(session_head_actions, self.team_session_lock_var, command=lambda: self._trigger_quick_action("team_toggle_session_lock"), accent=_C["purple"], font=self.F["label"], padx=12, pady=7).pack(side="right", padx=(8, 0), pady=(0, 4))

            # Locked state panel.
            self.team_locked_frame = tk.Frame(main, bg=_C["surface"], highlightthickness=1, highlightbackground=_C["red"])
            self.team_locked_frame.grid(row=2, column=0, sticky="ew", padx=18, pady=(8, 14))
            tk.Label(self.team_locked_frame, text="TEAM HUB LOCKED", bg=_C["surface"], fg=_C["red"], font=self.F["label_lg"], anchor="w").pack(anchor="w", padx=16, pady=(14, 4))
            tk.Label(
                self.team_locked_frame,
                text="Access Key -> Team Name -> Team Password / Join Code -> Driver Name. No valid team login means no sessions, no baselines, no reports, no import/export, and no Team Hub PTT.",
                bg=_C["surface"], fg=_C["white"], font=self.F["body_sm"], anchor="w", justify="left", wraplength=780,
            ).pack(fill="x", padx=16, pady=(0, 14))

            # Dashboard grid. Only packed after cloud verification.
            dashboard = tk.Frame(main, bg=_C["bg"])
            dashboard.grid(row=3, column=0, sticky="nsew", padx=18, pady=(0, 18))
            dashboard.grid_columnconfigure(0, weight=3)
            dashboard.grid_columnconfigure(1, weight=2)
            dashboard.grid_rowconfigure(1, weight=1)
            self.team_dashboard_frame = dashboard

            # Pit wall prompt / PTT examples.
            ptt = self._team_pit_panel(dashboard, "Team PTT Wall", _C["green"])
            ptt.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
            tk.Label(ptt, textvariable=self.team_pit_wall_prompt_var, bg=_C["surface"], fg=_C["slate"], font=self.F["body_sm"], anchor="w", justify="left", wraplength=900).pack(fill="x", padx=14, pady=(8, 12))

            garage = self._team_pit_panel(dashboard, "Baseline Garage", _C["cyan"])
            garage.grid(row=1, column=0, sticky="nsew", padx=(0, 8), pady=(0, 10))
            garage.grid_rowconfigure(1, weight=1)
            tk.Label(garage, text="ACTIVE REFERENCE", bg=_C["surface"], fg=_C["ghost"], font=self.F["label_xs"], anchor="w").pack(fill="x", padx=14, pady=(8, 0))
            tk.Label(garage, textvariable=self.team_reference_var, bg=_C["tile_alt"], fg=_C["cyan"], font=self.F["headline"], anchor="w", justify="left", wraplength=520, padx=12, pady=8).pack(fill="x", padx=14, pady=(4, 10))
            explainer = (
                "Export creates a portable .valorbase.zip named Track-Car-Lap-Driver. "
                "Import only accepts Valor baseline packs. Imported baselines stay in this Track Session until you delete them."
            )
            tk.Label(garage, text=explainer, bg=_C["surface"], fg=_C["slate"], font=self.F["body_xs"], anchor="w", justify="left", wraplength=560).pack(fill="x", padx=14, pady=(0, 8))

            list_wrap = tk.Frame(garage, bg=_C["surface"])
            list_wrap.pack(fill="both", expand=True, padx=14, pady=(0, 8))
            self.team_baseline_listbox = None
            self.team_baseline_canvas = tk.Canvas(list_wrap, bg=_C["tile_alt"], highlightthickness=1, highlightbackground=_C["hairline"], bd=0)
            self.team_baseline_canvas.pack(side="left", fill="both", expand=True)
            baseline_scroll = ttk.Scrollbar(list_wrap, orient="vertical", command=self.team_baseline_canvas.yview)
            baseline_scroll.pack(side="right", fill="y")
            self.team_baseline_canvas.configure(yscrollcommand=baseline_scroll.set)
            self.team_baseline_rows_frame = tk.Frame(self.team_baseline_canvas, bg=_C["tile_alt"])
            self._team_baseline_canvas_window = self.team_baseline_canvas.create_window((0, 0), window=self.team_baseline_rows_frame, anchor="nw")
            def _baseline_scroll_config(_e=None):
                try:
                    self.team_baseline_canvas.configure(scrollregion=self.team_baseline_canvas.bbox("all"))
                    self.team_baseline_canvas.itemconfigure(self._team_baseline_canvas_window, width=self.team_baseline_canvas.winfo_width())
                except Exception:
                    pass
            self.team_baseline_rows_frame.bind("<Configure>", _baseline_scroll_config)
            self.team_baseline_canvas.bind("<Configure>", _baseline_scroll_config)

            def _baseline_mousewheel(event):
                try:
                    delta = int(-1 * (event.delta / 120)) if getattr(event, "delta", 0) else 0
                    if delta:
                        self.team_baseline_canvas.yview_scroll(delta, "units")
                except Exception:
                    pass
            try:
                self.team_baseline_canvas.bind("<MouseWheel>", _baseline_mousewheel)
                self.team_baseline_rows_frame.bind("<MouseWheel>", _baseline_mousewheel)
            except Exception:
                pass

            base_btns = tk.Frame(garage, bg=_C["surface"])
            base_btns.pack(fill="x", padx=14, pady=(0, 12))
            for _txt, _action, _color in [
                ("VALOR BASE", "team_restore_valor_reference", _C["slate"]),
                ("IMPORT VALOR BASELINE", "team_import_baseline", _C["amber"]),
            ]:
                self._flat_button(base_btns, _txt, command=lambda a=_action: self._trigger_quick_action(a), accent=_color, font=self.F["label"], padx=12, pady=8).pack(side="left", fill="x", expand=True, padx=(0, 6))
            tk.Label(garage, textvariable=self.team_sync_var, bg=_C["surface"], fg=_C["amber"], font=self.F["body_xs"], anchor="w", justify="left", wraplength=520).pack(fill="x", padx=14, pady=(0, 10))

            reports = self._team_pit_panel(dashboard, "Reports", _C["amber"])
            reports.grid(row=2, column=0, sticky="ew", padx=(0, 8), pady=(0, 10))
            tk.Label(
                reports,
                text="Build printable Team Hub reports from real Valor baseline traces. Choose the report style, then choose Comparison A and Comparison B: Valor Official, a teammate PB, a teammate last lap, or an imported baseline.",
                bg=_C["surface"], fg=_C["slate"], font=self.F["body_xs"], anchor="w", justify="left", wraplength=720,
            ).pack(fill="x", padx=14, pady=(8, 8))
            report_controls = tk.Frame(reports, bg=_C["surface"])
            report_controls.pack(fill="x", padx=14, pady=(0, 8))
            try:
                combo = ttk.Combobox(
                    report_controls,
                    textvariable=self.team_report_type_var,
                    values=["Team Summary", "Visual Input Map", "Horizontal Telemetry Graphs"],
                    state="readonly",
                    font=self.F["mono_sm"],
                    width=28,
                )
                combo.pack(side="left", fill="x", expand=True, padx=(0, 8))
            except Exception:
                tk.Entry(report_controls, textvariable=self.team_report_type_var, bg=_C["void"], fg=_C["white"], insertbackground=_C["cyan"], relief="flat", bd=4, font=self.F["mono_sm"]).pack(side="left", fill="x", expand=True, padx=(0, 8))
            self._flat_button(report_controls, "GENERATE REPORT", command=self._team_generate_selected_report, accent=_C["amber"], primary=True, font=self.F["label"], padx=12, pady=8).pack(side="left")

            compare_grid = tk.Frame(reports, bg=_C["surface"])
            compare_grid.pack(fill="x", padx=14, pady=(0, 10))
            compare_grid.grid_columnconfigure(0, weight=1)
            compare_grid.grid_columnconfigure(1, weight=1)
            tk.Label(compare_grid, text="COMPARISON A", bg=_C["surface"], fg=_C["purple"], font=self.F["label_xs"], anchor="w").grid(row=0, column=0, sticky="ew", padx=(0, 6))
            tk.Label(compare_grid, text="COMPARISON B", bg=_C["surface"], fg=_C["cyan"], font=self.F["label_xs"], anchor="w").grid(row=0, column=1, sticky="ew", padx=(6, 0))
            try:
                self.team_report_compare_a_combo = ttk.Combobox(compare_grid, textvariable=self.team_report_compare_a_var, values=["Valor Official Baseline"], state="readonly", font=self.F["mono_sm"], width=34)
                self.team_report_compare_b_combo = ttk.Combobox(compare_grid, textvariable=self.team_report_compare_b_var, values=["Fastest Team Baseline"], state="readonly", font=self.F["mono_sm"], width=34)
                self.team_report_compare_a_combo.grid(row=1, column=0, sticky="ew", padx=(0, 6), pady=(3, 0))
                self.team_report_compare_b_combo.grid(row=1, column=1, sticky="ew", padx=(6, 0), pady=(3, 0))
            except Exception:
                tk.Entry(compare_grid, textvariable=self.team_report_compare_a_var, bg=_C["void"], fg=_C["white"], insertbackground=_C["cyan"], relief="flat", bd=4, font=self.F["mono_sm"]).grid(row=1, column=0, sticky="ew", padx=(0, 6), pady=(3, 0))
                tk.Entry(compare_grid, textvariable=self.team_report_compare_b_var, bg=_C["void"], fg=_C["white"], insertbackground=_C["cyan"], relief="flat", bd=4, font=self.F["mono_sm"]).grid(row=1, column=1, sticky="ew", padx=(6, 0), pady=(3, 0))
            tk.Label(reports, textvariable=self.team_report_status_var, bg=_C["surface"], fg=_C["ghost"], font=self.F["body_xs"], anchor="w", justify="left", wraplength=720).pack(fill="x", padx=14, pady=(0, 10))

            games_panel = self._team_pit_panel(dashboard, "Team Games / Race Readiness", _C["green"])
            games_panel.grid(row=3, column=0, columnspan=2, sticky="nsew", pady=(0, 10))
            games_body = tk.Frame(games_panel, bg=_C["surface"])
            games_body.pack(fill="both", expand=True)
            games_body.grid_columnconfigure(0, weight=1)
            games_body.grid_columnconfigure(1, weight=1)

            target_box = tk.Frame(games_body, bg=_C["tile_alt"], highlightthickness=1, highlightbackground=_C["green"])
            target_box.grid(row=0, column=0, columnspan=2, sticky="ew", padx=14, pady=(10, 8))
            target_head = tk.Frame(target_box, bg=_C["tile_alt"])
            target_head.pack(fill="x", padx=10, pady=(8, 2))
            tk.Label(target_head, text="TEAM GAMES TARGET TIME", bg=_C["tile_alt"], fg=_C["green"], font=self.F["label"], anchor="w").pack(side="left")
            tk.Label(target_head, textvariable=self.team_games_target_status_var, bg=_C["tile_alt"], fg=_C["slate"], font=self.F["mono_xs"], anchor="e").pack(side="right")
            target_controls = tk.Frame(target_box, bg=_C["tile_alt"])
            target_controls.pack(fill="x", padx=10, pady=(2, 10))
            tk.Label(target_controls, text="Target lap:", bg=_C["tile_alt"], fg=_C["ghost"], font=self.F["label_xs"]).pack(side="left", padx=(0, 6))
            tk.Entry(target_controls, textvariable=self.team_games_target_input_var, bg=_C["void"], fg=_C["white"], insertbackground=_C["green"], relief="flat", bd=5, font=self.F["mono_sm"], width=16).pack(side="left", padx=(0, 8))
            self._flat_button(target_controls, "LOCK TARGET", command=self._team_lock_games_target, accent=_C["green"], primary=True, font=self.F["label_xs"], padx=10, pady=6).pack(side="left", padx=(0, 6))
            self._flat_button(target_controls, "RESET TARGET TIME", command=self._team_reset_games_target, accent=_C["red"], font=self.F["label_xs"], padx=10, pady=6).pack(side="left", padx=(0, 8))
            tk.Label(target_controls, text="One locked goal drives Pace Box and 5-Lap License. A clean lap must be at or faster than this time.", bg=_C["tile_alt"], fg=_C["steel"], font=self.F["body_xs"], anchor="w").pack(side="left", fill="x", expand=True)

            tow_box = tk.Frame(games_body, bg=_C["tile_alt"], highlightthickness=1, highlightbackground=_C["hairline_hot"])
            tow_box.grid(row=1, column=0, columnspan=2, sticky="nsew", padx=14, pady=(0, 10))
            tow_head = tk.Frame(tow_box, bg=_C["tile_alt"])
            tow_head.pack(fill="x", padx=10, pady=(8, 2))
            tk.Label(tow_head, text="TOW CONTROL", bg=_C["tile_alt"], fg=_C["amber"], font=self.F["label"], anchor="w").pack(side="left")
            tk.Label(tow_head, textvariable=self.team_tow_metric_var, bg=_C["tile_alt"], fg=_C["white"], font=self.F["mono_xs"], anchor="e").pack(side="right")
            self.team_tow_canvas = tk.Canvas(tow_box, bg=_C["surface_2"], highlightthickness=0, bd=0, height=128)
            self.team_tow_canvas.pack(fill="x", padx=10, pady=(0, 6))
            self.team_tow_canvas.bind("<Configure>", lambda e: self._team_render_game_canvases(getattr(self, "_team_context", {})))
            tk.Label(tow_box, textvariable=self.team_games_tow_var, bg=_C["tile_alt"], fg=_C["slate"], font=self.F["mono_xs"], anchor="w", justify="left", wraplength=980).pack(fill="x", padx=10, pady=(0, 6))
            tow_select = tk.Frame(tow_box, bg=_C["tile_alt"])
            tow_select.pack(fill="x", padx=10)
            try:
                self.team_tow_lead_combo = ttk.Combobox(tow_select, textvariable=self.team_tow_lead_var, values=[], state="readonly", font=self.F["mono_sm"], width=24)
                self.team_tow_chase_combo = ttk.Combobox(tow_select, textvariable=self.team_tow_chase_var, values=[], state="readonly", font=self.F["mono_sm"], width=24)
                self.team_tow_lead_combo.pack(side="left", fill="x", expand=True, padx=(0, 4))
                self.team_tow_chase_combo.pack(side="left", fill="x", expand=True, padx=(4, 0))
            except Exception:
                tk.Entry(tow_select, textvariable=self.team_tow_lead_var, bg=_C["void"], fg=_C["white"], insertbackground=_C["cyan"], relief="flat", bd=4, font=self.F["mono_sm"]).pack(side="left", fill="x", expand=True, padx=(0, 4))
                tk.Entry(tow_select, textvariable=self.team_tow_chase_var, bg=_C["void"], fg=_C["white"], insertbackground=_C["cyan"], relief="flat", bd=4, font=self.F["mono_sm"]).pack(side="left", fill="x", expand=True, padx=(4, 0))
            tow_btns = tk.Frame(tow_box, bg=_C["tile_alt"])
            tow_btns.pack(fill="x", padx=10, pady=(7, 10))
            self._flat_button(tow_btns, "START + SHOW", command=self._team_start_tow_control, accent=_C["green"], primary=True, font=self.F["label_xs"], padx=8, pady=6).pack(side="left", fill="x", expand=True, padx=(0, 4))
            self._flat_button(tow_btns, "STOP", command=lambda: self._trigger_quick_action("team_tow_stop"), accent=_C["red"], font=self.F["label_xs"], padx=8, pady=6).pack(side="left", fill="x", expand=True, padx=(4, 4))
            self._flat_button(tow_btns, "SHOW", command=lambda: self._trigger_quick_action("team_tow_show_overlay"), accent=_C["cyan"], font=self.F["label_xs"], padx=8, pady=6).pack(side="left", fill="x", expand=True, padx=(4, 4))
            self._flat_button(tow_btns, "HIDE", command=lambda: self._trigger_quick_action("team_tow_hide_overlay"), accent=_C["ghost"], font=self.F["label_xs"], padx=8, pady=6).pack(side="left", fill="x", expand=True, padx=(4, 4))
            self._flat_button(tow_btns, "?", command=lambda: self._show_team_games_help("tow_control"), accent=_C["amber"], font=self.F["label_xs"], padx=8, pady=6).pack(side="left")

            game_grid = tk.Frame(games_body, bg=_C["surface"])
            game_grid.grid(row=2, column=0, columnspan=2, sticky="nsew", padx=14, pady=(0, 12))
            for c in range(2):
                game_grid.grid_columnconfigure(c, weight=1)
            self._team_game_canvases = {}
            def _game_tile(row, col, title, var, help_key, accent, canvas_height=168, colspan=1):
                tile = tk.Frame(game_grid, bg=_C["tile_alt"], highlightthickness=1, highlightbackground=_C["hairline"])
                tile.grid(row=row, column=col, columnspan=colspan, sticky="nsew", padx=(0 if col == 0 else 6, 6 if col == 0 and colspan == 1 else 0), pady=5)
                head = tk.Frame(tile, bg=_C["tile_alt"])
                head.pack(fill="x", padx=10, pady=(8, 3))
                tk.Label(head, text=title, bg=_C["tile_alt"], fg=accent, font=self.F["label_xs"], anchor="w").pack(side="left")
                metric_var = self.team_games_metric_vars.get(help_key, self.team_games_roster_var)
                tk.Label(head, textvariable=metric_var, bg=_C["tile_alt"], fg=_C["white"], font=self.F["mono_xs"], anchor="e").pack(side="right", padx=(8, 6))
                self._flat_button(head, "?", command=lambda k=help_key: self._show_team_games_help(k), accent=accent, font=self.F["label_xs"], padx=5, pady=2).pack(side="right")
                canvas = tk.Canvas(tile, bg=_C["surface_2"], highlightthickness=0, bd=0, height=canvas_height)
                canvas.pack(fill="x", padx=10, pady=(0, 6))
                self._team_game_canvases[help_key] = canvas
                canvas.bind("<Configure>", lambda e: self._team_render_game_canvases(getattr(self, "_team_context", {})))
                tk.Label(tile, textvariable=var, bg=_C["tile_alt"], fg=_C["slate"], font=self.F["mono_xs"], anchor="w", justify="left", wraplength=520 if colspan > 1 else 420).pack(fill="x", padx=10, pady=(0, 10))
                return tile
            _game_tile(0, 0, "TRACK MAP WAR", self.team_games_track_map_var, "track_map_war", _C["purple"], canvas_height=196)
            _game_tile(0, 1, "SECTOR WAR", self.team_games_sector_var, "sector_war", _C["cyan"], canvas_height=196)
            _game_tile(1, 0, "PACE BOX", self.team_games_pace_box_var, "pace_box", _C["green"], canvas_height=162)
            _game_tile(1, 1, "5-LAP LICENSE READY", self.team_games_license_var, "license_ready", _C["amber"], canvas_height=162)
            _game_tile(2, 0, "BADGE BOARD", self.team_games_badges_var, "badges", _C["red"], canvas_height=138, colspan=2)

            right_col = tk.Frame(dashboard, bg=_C["bg"])
            right_col.grid(row=1, column=1, sticky="nsew", padx=(8, 0), pady=(0, 10))
            right_col.grid_columnconfigure(0, weight=1)
            right_col.grid_rowconfigure(0, weight=1)
            right_col.grid_rowconfigure(1, weight=1)

            turn_panel = self._team_pit_panel(right_col, "Turn Fastest Board", _C["purple"])
            turn_panel.grid(row=0, column=0, sticky="nsew", pady=(0, 10))
            self.team_turn_board_frame = tk.Frame(turn_panel, bg=_C["surface"])
            self.team_turn_board_frame.pack(fill="both", expand=True, padx=14, pady=(8, 12))

            lb_panel = self._team_pit_panel(right_col, "Leaderboard / Insights", _C["amber"])
            lb_panel.grid(row=1, column=0, sticky="nsew")
            self.team_leaderboard_frame = tk.Frame(lb_panel, bg=_C["surface"])
            self.team_leaderboard_frame.pack(fill="both", expand=True, padx=14, pady=(8, 8))
            tk.Label(lb_panel, textvariable=self.team_insights_var, bg=_C["surface"], fg=_C["slate"], font=self.F["body_xs"], anchor="w", justify="left", wraplength=360).pack(fill="x", padx=14, pady=(0, 12))

            cards_panel = self._team_pit_panel(dashboard, "Driver Cards", _C["green"])
            cards_panel.grid(row=4, column=0, columnspan=2, sticky="nsew", pady=(0, 0))
            self.team_driver_cards_frame = tk.Frame(cards_panel, bg=_C["surface"])
            self.team_driver_cards_frame.pack(fill="both", expand=True, padx=14, pady=(8, 12))

            # Start locked until cloud verification says joined.
            try:
                self.team_dashboard_frame.grid_remove()
                self.team_session_panel.grid_remove()
            except Exception:
                pass

        except Exception as e:
            tk.Label(parent, text=f"Team Hub UI failed to build: {type(e).__name__} {e}", bg=_C["bg"], fg=_C["red"], font=self.F["body_sm"]).pack(fill="x", padx=22, pady=20)

    def _team_sidebar_section(self, parent, title, color):
        shell = tk.Frame(parent, bg=_C["void"])
        shell.pack(fill="x", padx=14, pady=(10, 2))
        tk.Frame(shell, bg=color or _C["ghost"], width=3, height=14).pack(side="left", padx=(0, 8))
        tk.Label(shell, text=str(title or "").upper(), bg=_C["void"], fg=color or _C["ghost"], font=self.F["label"], anchor="w").pack(side="left")
        return shell

    def _team_metric_tile(self, parent, label_text, value_var, accent=None):
        shell = tk.Frame(parent, bg=_C["tile_alt"], highlightthickness=1, highlightbackground=_C["hairline"])
        tk.Label(shell, text=str(label_text or "").upper(), bg=_C["tile_alt"], fg=_C["ghost"], font=self.F["label_xs"], anchor="w").pack(fill="x", padx=8, pady=(6, 0))
        tk.Label(shell, textvariable=value_var, bg=_C["tile_alt"], fg=accent or _C["white"], font=self.F["mono_md"], anchor="w").pack(fill="x", padx=8, pady=(1, 7))
        return shell

    def _team_status_chip(self, parent, textvar, color):
        chip = tk.Frame(parent, bg=_C["tile_alt"], highlightthickness=1, highlightbackground=_C["hairline"])
        dot = tk.Canvas(chip, width=10, height=10, bg=_C["tile_alt"], highlightthickness=0)
        dot.pack(side="left", padx=(8, 4), pady=6)
        try:
            dot.create_oval(2, 2, 8, 8, fill=color or _C["ghost"], outline="")
        except Exception:
            pass
        tk.Label(chip, textvariable=textvar, bg=_C["tile_alt"], fg=color or _C["slate"], font=self.F["mono_xs"], anchor="w").pack(side="left", padx=(0, 8), pady=6)
        return chip

    def _team_submit_access_form(self):
        try:
            self._team_name_edit_until = 0.0
            self._team_access_form_visible = False
        except Exception:
            pass
        self._trigger_quick_action("team_join_create")

    def _team_show_access_form(self):
        try:
            self._team_access_form_visible = True
            self._team_name_edit_until = time.time() + 180.0
            logged = getattr(self, "team_logged_in_frame", None)
            form = getattr(self, "team_access_form_frame", None)
            goal = getattr(self, "team_goal_frame", None)
            if logged is not None:
                try:
                    logged.pack_forget()
                except Exception:
                    pass
            if form is not None:
                try:
                    if goal is not None:
                        form.pack(fill="x", padx=14, pady=(4, 10), before=goal)
                    else:
                        form.pack(fill="x", padx=14, pady=(4, 10))
                except Exception:
                    try:
                        form.pack(fill="x", padx=14, pady=(4, 10))
                    except Exception:
                        pass
            try:
                self.team_status_var.set("Change Driver Name: enter the new name and Team Password, then CREATE / VERIFY.")
            except Exception:
                pass
        except Exception:
            pass

    def _team_hide_access_form(self):
        try:
            self._team_access_form_visible = False
            form = getattr(self, "team_access_form_frame", None)
            logged = getattr(self, "team_logged_in_frame", None)
            goal = getattr(self, "team_goal_frame", None)
            if form is not None:
                try:
                    form.pack_forget()
                except Exception:
                    pass
            if logged is not None:
                try:
                    if goal is not None:
                        logged.pack(fill="x", before=goal)
                    else:
                        logged.pack(fill="x")
                except Exception:
                    try:
                        logged.pack(fill="x")
                    except Exception:
                        pass
        except Exception:
            pass

    def _team_pit_panel(self, parent, title, accent=None):
        panel = tk.Frame(parent, bg=_C["surface"], highlightthickness=1, highlightbackground=_C["hairline"])
        head = tk.Frame(panel, bg=_C["surface"])
        head.pack(fill="x")
        tk.Frame(head, bg=accent or _C["ghost"], width=3, height=22).pack(side="left", padx=(14, 8), pady=(10, 6))
        tk.Label(head, text=str(title or "").upper(), bg=_C["surface"], fg=accent or _C["ghost"], font=self.F["label_lg"], anchor="w").pack(side="left", pady=(10, 6))
        tk.Frame(panel, bg=_C["hairline"], height=1).pack(fill="x")
        return panel

    def _team_clear_frame(self, frame):
        try:
            for child in list(frame.winfo_children()):
                child.destroy()
        except Exception:
            pass

    def _team_lap_display(self, value):
        try:
            sec = float(value or 0.0)
            if sec <= 0:
                return "--"
            mins = int(sec // 60)
            rem = sec - mins * 60
            return f"{mins}:{rem:06.3f}" if mins else f"{rem:.3f}"
        except Exception:
            return str(value or "--")

    def _team_initials(self, name):
        parts = [p for p in re.split(r"\s+", str(name or "Driver").strip()) if p]
        if not parts:
            return "DR"
        if len(parts) == 1:
            return parts[0][:2].upper()
        return (parts[0][:1] + parts[-1][:1]).upper()

    def _team_rebuild_sessions(self, ctx, joined=False):
        frame = getattr(self, "team_session_tabs_frame", None)
        if frame is None:
            return
        self._team_clear_frame(frame)
        sessions = list((ctx or {}).get("track_sessions") or [])
        active_sid = str((ctx or {}).get("track_session_id") or "")
        if not joined:
            tk.Label(frame, text="Verify the team to unlock Track Sessions.", bg=_C["bg"], fg=_C["ghost"], font=self.F["body_xs"]).pack(side="left")
            return
        if not sessions:
            tk.Label(frame, text="No Track Sessions yet. Join an iRacing track+car combo and Valor will create/select the rolling session automatically.", bg=_C["bg"], fg=_C["slate"], font=self.F["body_xs"]).pack(side="left")
        for i, s in enumerate(sessions[:12]):
            sid = str(s.get("track_session_id") or s.get("trackSessionId") or s.get("_id") or "")
            name = str(s.get("name") or s.get("session_name") or s.get("sessionName") or f"Session {i+1}").strip()
            is_active = bool(sid and sid == active_sid)
            locked = bool(s.get("locked") or s.get("sessionLocked") or s.get("isLocked"))
            combo = str(s.get("combo_key") or s.get("comboKey") or "").strip()
            lock_mark = " 🔒" if locked else ""
            combo_mark = "" if not combo else " · combo"
            txt = ("● " if is_active else "  ") + name + lock_mark + combo_mark
            color = _C["green"] if is_active else (_C["purple"] if locked else _C["slate"])
            btn = self._flat_button(frame, txt, command=lambda sid=sid: self._trigger_quick_action(f"team_select_session:{sid}"), accent=color, primary=is_active, font=self.F["label"], padx=12, pady=7)
            btn.pack(side="left", padx=(0, 6), pady=(0, 4))

    def _team_rebuild_baselines(self, ctx):
        baselines = list((ctx or {}).get("active_baselines") or [])
        self._team_baseline_ids = []
        frame = getattr(self, "team_baseline_rows_frame", None)
        if frame is None:
            return
        self._team_clear_frame(frame)
        ref = (ctx or {}).get("active_reference") or {}
        selected_id = str(ref.get("baseline_id") or ref.get("pack_id") or ref.get("cloud_id") or "")
        if selected_id:
            self._team_selected_baseline_id = selected_id
        if not baselines:
            tk.Label(
                frame,
                text="No team baselines in this Track Session yet. Run clean laps or import a Valor .valorbase.zip pack for this track+car.",
                bg=_C["tile_alt"], fg=_C["slate"], font=self.F["body_sm"], anchor="w", justify="left", wraplength=560,
            ).pack(fill="x", padx=10, pady=12)
            return
        for idx, b in enumerate(baselines):
            bid = str(b.get("baseline_id") or b.get("baselineId") or b.get("pack_id") or b.get("packId") or b.get("cloud_id") or b.get("_id") or "").strip()
            if not bid:
                continue
            self._team_baseline_ids.append(bid)
            driver = str(b.get("driver_name") or b.get("driverName") or "Driver").strip()
            slot = str(b.get("baseline_slot") or b.get("baselineSlot") or "BASE").upper()
            lap_display = str(b.get("lap_time_display") or b.get("lapTimeDisplay") or self._team_lap_display(b.get("lap_time_seconds") or b.get("lapTimeSeconds")))
            q = str(b.get("quality_state") or b.get("qualityState") or "").upper()[:8] or "--"
            inc = b.get("incident_count") if b.get("incident_count") not in [None, ""] else b.get("incidentCount", "")
            inc_txt = f"{inc}x" if str(inc).strip() not in ["", "0", "0.0"] else "clean"
            source_text = str(b.get("source") or b.get("status") or "").strip().lower()
            is_active = bool(selected_id and bid == selected_id)
            is_pb = slot == "PB"
            is_imported = bool(b.get("imported")) or "import" in source_text or slot in {"IMPORT", "IMPORTED"}
            row_accent = _C["purple"] if is_pb else (_C["cyan"] if is_imported else _C["cyan"])
            title_color = _C["purple"] if is_pb else (_C["cyan"] if is_imported else _C["white"])
            row_bg = _C["purple_dim"] if is_pb and is_active else (_C["cyan_dim"] if is_active else _C["surface"])
            row = tk.Frame(frame, bg=row_bg, highlightthickness=1, highlightbackground=row_accent if (is_active or is_pb or is_imported) else _C["hairline"])
            row.pack(fill="x", padx=6, pady=(6 if idx == 0 else 3, 3))
            text_box = tk.Frame(row, bg=row.cget("bg"))
            text_box.pack(fill="x", expand=True, padx=8, pady=(6, 2))
            title = f"{slot}  {lap_display}  {driver}"
            tk.Label(text_box, text=title, bg=row.cget("bg"), fg=title_color, font=self.F["mono_sm"], anchor="w", justify="left", wraplength=380).pack(anchor="w", fill="x")
            meta_bits = []
            track = str(b.get("track_name") or b.get("trackName") or b.get("track_key") or b.get("trackKey") or "").strip()
            car = str(b.get("car_name") or b.get("carName") or b.get("car_key") or b.get("carKey") or "").strip()
            if track or car:
                meta_bits.append(" / ".join([x for x in [track, car] if x]))
            meta_bits.append(f"{q} · {inc_txt}")
            if is_pb:
                meta_bits.append("PB — purple")
            if is_imported:
                meta_bits.append("imported — cyan")
            tk.Label(text_box, text="  |  ".join(meta_bits), bg=row.cget("bg"), fg=_C["slate"], font=self.F["mono_xs"], anchor="w", justify="left", wraplength=380).pack(anchor="w", fill="x", pady=(1, 0))
            actions = tk.Frame(row, bg=row.cget("bg"))
            actions.pack(fill="x", padx=8, pady=(2, 7))
            self._flat_button(actions, "DRIVE", command=lambda bid=bid: self._team_drive_baseline(bid), accent=_C["green"], primary=is_active, font=self.F["label_xs"], padx=8, pady=5).pack(side="left", fill="x", expand=True, padx=(0, 4))
            self._flat_button(actions, "EXPORT", command=lambda bid=bid: self._team_export_baseline(bid), accent=_C["cyan"], font=self.F["label_xs"], padx=8, pady=5).pack(side="left", fill="x", expand=True, padx=(0, 4))
            self._flat_button(actions, "DELETE", command=lambda bid=bid: self._team_delete_baseline(bid), accent=_C["red"], font=self.F["label_xs"], padx=8, pady=5).pack(side="left", fill="x", expand=True)
        try:
            canvas = getattr(self, "team_baseline_canvas", None)
            if canvas is not None:
                canvas.configure(scrollregion=canvas.bbox("all"))
        except Exception:
            pass

    def _team_drive_baseline(self, baseline_id):
        bid = str(baseline_id or "").strip()
        if bid:
            self._team_selected_baseline_id = bid
            self._trigger_quick_action(f"team_set_reference:{bid}")

    def _team_export_baseline(self, baseline_id):
        bid = str(baseline_id or "").strip()
        if bid:
            self._team_selected_baseline_id = bid
            self._trigger_quick_action(f"team_export_baseline:{bid}")

    def _team_delete_baseline(self, baseline_id):
        bid = str(baseline_id or "").strip()
        if bid:
            self._trigger_quick_action(f"team_delete_baseline:{bid}")

    def _team_rebuild_driver_cards(self, cards):
        frame = getattr(self, "team_driver_cards_frame", None)
        if frame is None:
            return
        self._team_clear_frame(frame)
        cards = list(cards or [])
        if not cards:
            tk.Label(frame, text="No driver cards yet. They appear after drivers verify or upload baselines.", bg=_C["surface"], fg=_C["slate"], font=self.F["body_sm"], anchor="w", justify="left").pack(fill="x", pady=8)
            return
        for c in range(2):
            try:
                frame.grid_columnconfigure(c, weight=1)
            except Exception:
                pass
        try:
            you_name = str(self.team_form_driver_var.get() or "").strip().lower()
        except Exception:
            you_name = ""
        for idx, card in enumerate(cards[:10]):
            driver = str(card.get("driver_name") or "Driver")
            is_you = bool(card.get("is_current")) or bool(you_name and driver.strip().lower() == you_name)
            shell = tk.Frame(frame, bg=_C["tile_alt"], highlightthickness=1, highlightbackground=_C["green"] if is_you else _C["hairline"])
            shell.grid(row=idx // 2, column=idx % 2, sticky="ew", padx=(0 if idx % 2 == 0 else 7, 7 if idx % 2 == 0 else 0), pady=6)
            top = tk.Frame(shell, bg=_C["tile_alt"])
            top.pack(fill="x", padx=10, pady=(10, 6))
            avatar = tk.Label(top, text=self._team_initials(driver), bg=_C["cyan_dim"], fg=_C["cyan"], font=self.F["label_lg"], width=4, anchor="center")
            avatar.pack(side="left", padx=(0, 10))
            title = tk.Frame(top, bg=_C["tile_alt"])
            title.pack(side="left", fill="x", expand=True)
            tk.Label(title, text=driver + ("  YOU" if is_you else ""), bg=_C["tile_alt"], fg=_C["white"], font=self.F["body_bold"], anchor="w").pack(anchor="w")
            tk.Label(title, text=str(card.get("role") or "driver").upper(), bg=_C["tile_alt"], fg=_C["ghost"], font=self.F["mono_xs"], anchor="w").pack(anchor="w")
            grid = tk.Frame(shell, bg=_C["tile_alt"])
            grid.pack(fill="x", padx=10, pady=(0, 8))
            stats = [
                ("PB", card.get("pb") or "--", _C["cyan"]),
                ("BEST", card.get("best_lap") or "--", _C["green"]),
                ("INC", f"{card.get('incidents', 0)}x", _C["amber"]),
                ("BASE", f"{card.get('baseline_count', 0)}/5", _C["purple"]),
            ]
            for i, (lab, val, color) in enumerate(stats):
                box = tk.Frame(grid, bg=_C["surface"])
                box.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 4, 0))
                grid.grid_columnconfigure(i, weight=1)
                tk.Label(box, text=lab, bg=_C["surface"], fg=_C["ghost"], font=self.F["label_xs"]).pack(anchor="w", padx=6, pady=(4, 0))
                tk.Label(box, text=str(val), bg=_C["surface"], fg=color, font=self.F["mono_sm"]).pack(anchor="w", padx=6, pady=(0, 4))
            focus = f"Weak: {card.get('weakest_turn') or '--'}   Strong: {card.get('strongest_turn') or '--'}   Trend: {card.get('trend') or '--'}"
            tk.Label(shell, text=focus, bg=_C["surface"], fg=_C["slate"], font=self.F["body_xs"], anchor="w", justify="left", wraplength=420).pack(fill="x", padx=10, pady=(0, 10))

    def _team_rebuild_turn_board(self, ctx):
        frame = getattr(self, "team_turn_board_frame", None)
        if frame is None:
            return
        self._team_clear_frame(frame)
        board = list((ctx or {}).get("team_turn_board") or [])
        games = (ctx or {}).get("team_games") if isinstance((ctx or {}).get("team_games"), dict) else {}
        roster_colors = {}
        try:
            for _r in games.get("roster") or []:
                roster_colors[str(_r.get("driver_name") or "").strip().lower()] = str(_r.get("color") or "")
                if _r.get("iracing_name"):
                    roster_colors[str(_r.get("iracing_name") or "").strip().lower()] = str(_r.get("color") or "")
        except Exception:
            roster_colors = {}
        opt = (ctx or {}).get("team_optimal") or {}
        if opt.get("available"):
            gain = opt.get("estimated_gain_seconds")
            gain_txt = f" · gain {float(gain):.3f}s" if isinstance(gain, (int, float)) else ""
            anchor = opt.get("anchor_lap_display") or "--"
            tk.Label(frame, text=f"TEAM OPTIMAL ESTIMATE: {opt.get('lap_time_display') or '--'} from {anchor}{gain_txt}", bg=_C["purple_dim"], fg=_C["purple"], font=self.F["mono_sm"], anchor="w", padx=8, pady=6).pack(fill="x", pady=(0, 6))
        if not board:
            tk.Label(frame, text="No turn board yet. New Baseline Packs include turn-by-turn data.", bg=_C["surface"], fg=_C["slate"], font=self.F["body_sm"], anchor="w", justify="left", wraplength=360).pack(fill="x", pady=6)
            return
        expanded = getattr(self, "_team_turn_expanded", set()) or set()
        for r in board[:16]:
            turn = str(r.get("turn") or "Turn")
            outer = tk.Frame(frame, bg=_C["tile_alt"], highlightthickness=1, highlightbackground=_C["purple"] if turn in expanded else _C["hairline"])
            outer.pack(fill="x", pady=3)
            line = tk.Frame(outer, bg=_C["tile_alt"])
            line.pack(fill="x")
            driver = str(r.get("fastest_driver") or "Driver")
            display = str(r.get("display") or self._team_lap_display(r.get("time_seconds")))
            gap = r.get("next_best_gap")
            gap_txt = f" next +{float(gap):.3f}" if isinstance(gap, (int, float)) else ""
            driver_color = roster_colors.get(driver.strip().lower()) or _C["purple"]
            tk.Label(line, text=turn, bg=_C["tile_alt"], fg=driver_color, font=self.F["mono_sm"], width=12, anchor="w").pack(side="left", padx=(8, 4), pady=5)
            arrow = "▾" if turn in expanded else "▸"
            btn = tk.Button(
                line, text=f"{arrow} {driver}",
                command=lambda t=turn: self._team_toggle_turn_detail(t),
                bg=_C["tile_alt"], fg=driver_color if str(driver_color).startswith("#") else _C["white"], activebackground=_C["surface_2"], activeforeground=_C["cyan"],
                relief="flat", bd=0, font=self.F["mono_sm"], anchor="w", cursor="hand2", padx=0, pady=0,
            )
            btn.pack(side="left", fill="x", expand=True, pady=5)
            tk.Label(line, text=f"{display}{gap_txt}", bg=_C["tile_alt"], fg=_C["cyan"], font=self.F["mono_sm"], anchor="e").pack(side="right", padx=8, pady=5)
            if turn in expanded:
                ranks = [x for x in (r.get("ranking") or []) if isinstance(x, dict)]
                if not ranks:
                    tk.Label(outer, text="No teammate ranking detail yet.", bg=_C["surface"], fg=_C["slate"], font=self.F["body_xs"], anchor="w", padx=10, pady=5).pack(fill="x")
                else:
                    detail = tk.Frame(outer, bg=_C["surface"])
                    detail.pack(fill="x", padx=8, pady=(0, 8))
                    tk.Label(detail, text="Turn ranking — time lost to the leader", bg=_C["surface"], fg=_C["ghost"], font=self.F["label_xs"], anchor="w").pack(fill="x", padx=8, pady=(6, 2))
                    for row in ranks[:12]:
                        rr = tk.Frame(detail, bg=_C["surface"])
                        rr.pack(fill="x", padx=8, pady=1)
                        rank = str(row.get("rank") or "")
                        name = str(row.get("driver_name") or "Driver")
                        lap = str(row.get("display") or self._team_lap_display(row.get("time_seconds")))
                        loss = str(row.get("loss_display") or "+0.000")
                        slot = str(row.get("baseline_slot") or "")
                        color = _C["green"] if rank == "1" else _C["cyan"]
                        tk.Label(rr, text=rank, bg=_C["surface"], fg=_C["amber"], font=self.F["mono_xs"], width=3, anchor="w").pack(side="left")
                        tk.Label(rr, text=name, bg=_C["surface"], fg=_C["white"], font=self.F["mono_xs"], anchor="w").pack(side="left", fill="x", expand=True)
                        tk.Label(rr, text=slot, bg=_C["surface"], fg=_C["ghost"], font=self.F["mono_xs"], width=8, anchor="e").pack(side="right", padx=(4, 0))
                        tk.Label(rr, text=loss, bg=_C["surface"], fg=color, font=self.F["mono_xs"], width=9, anchor="e").pack(side="right", padx=(4, 0))
                        tk.Label(rr, text=lap, bg=_C["surface"], fg=_C["cyan"], font=self.F["mono_xs"], width=9, anchor="e").pack(side="right", padx=(4, 0))

    def _team_toggle_turn_detail(self, turn):
        try:
            expanded = getattr(self, "_team_turn_expanded", set()) or set()
            t = str(turn or "")
            if t in expanded:
                expanded.remove(t)
            else:
                expanded.add(t)
            self._team_turn_expanded = expanded
            self._team_rebuild_turn_board(getattr(self, "_team_context", {}) or {})
        except Exception:
            pass

    def _team_rebuild_leaderboard(self, ctx):
        frame = getattr(self, "team_leaderboard_frame", None)
        if frame is None:
            return
        self._team_clear_frame(frame)
        leader = ((ctx or {}).get("leaderboards") or {}).get("best_lap") or []
        if not leader:
            tk.Label(frame, text="No leaderboard yet. PB and clean average appear after baselines/runs sync.", bg=_C["surface"], fg=_C["slate"], font=self.F["body_sm"], anchor="w", justify="left", wraplength=360).pack(fill="x", pady=6)
            return
        for i, row in enumerate(leader[:8]):
            bg = _C["green_dim"] if i == 0 else _C["tile_alt"]
            line = tk.Frame(frame, bg=bg, highlightthickness=1, highlightbackground=_C["hairline"])
            line.pack(fill="x", pady=3)
            tk.Label(line, text=str(i + 1), bg=bg, fg=_C["amber"] if i == 0 else _C["slate"], font=self.F["mono_md"], width=3, anchor="center").pack(side="left", padx=(4, 6), pady=5)
            tk.Label(line, text=str(row.get("driver_name") or "Driver"), bg=bg, fg=_C["white"], font=self.F["body_bold"], anchor="w").pack(side="left", fill="x", expand=True, pady=5)
            slot = str(row.get("slot") or "")
            display = str(row.get("display") or self._team_lap_display(row.get("value")))
            tk.Label(line, text=f"{display} {slot}", bg=bg, fg=_C["cyan"], font=self.F["mono_sm"], anchor="e").pack(side="right", padx=8, pady=5)

    def get_team_hub_inputs(self):
        try:
            driver_default = ""
            try:
                driver_default = str(self.driver_name.get() or "").strip()
            except Exception:
                driver_default = ""
            return {
                "team_name": str(self.team_form_team_name_var.get() or "").strip(),
                "password": str(self.team_form_password_var.get() or ""),
                "driver_name": str(self.team_form_driver_var.get() or driver_default or "Driver").strip(),
                "track_session_name": "",
                "goal": str(self.team_form_goal_var.get() or "").strip(),
            }
        except Exception:
            return {"team_name": "", "password": "", "driver_name": "Driver", "track_session_name": "", "goal": ""}

    def _team_update_report_choices(self, ctx):
        try:
            baselines = list((ctx or {}).get("active_baselines") or [])
            choices = ["Valor Official Baseline"]
            label_to_id = {
                "Valor Official Baseline": "VALOR_OFFICIAL",
                "Valor Baseline": "VALOR_OFFICIAL",
                "Official Valor Baseline": "VALOR_OFFICIAL",
            }
            fastest_label = ""
            fastest_lap = None
            for b in baselines:
                if not isinstance(b, dict):
                    continue
                bid = str(b.get("baseline_id") or b.get("baselineId") or b.get("pack_id") or b.get("packId") or b.get("cloud_id") or b.get("_id") or "").strip()
                if not bid:
                    continue
                driver = str(b.get("driver_name") or b.get("driverName") or "Driver").strip()
                slot = str(b.get("baseline_slot") or b.get("baselineSlot") or "BASE").upper()
                lap = str(b.get("lap_time_display") or b.get("lapTimeDisplay") or self._team_lap_display(b.get("lap_time_seconds") or b.get("lapTimeSeconds")))
                src = str(b.get("source") or "").lower()
                tag = " · imported" if b.get("imported") or "import" in src else ""
                label = f"{driver} — {slot} — {lap}{tag}"
                base_label = label
                n = 2
                while label in label_to_id:
                    label = f"{base_label} ({n})"
                    n += 1
                choices.append(label)
                label_to_id[label] = bid
                try:
                    sec = float(b.get("lap_time_seconds") or b.get("lapTimeSeconds") or 999999)
                except Exception:
                    sec = 999999
                if fastest_lap is None or sec < fastest_lap:
                    fastest_lap = sec
                    fastest_label = label
            if fastest_label:
                choices.insert(1, "Fastest Team Baseline")
                label_to_id["Fastest Team Baseline"] = label_to_id.get(fastest_label, "")
            self._team_report_label_to_id = label_to_id
            for combo_name in ["team_report_compare_a_combo", "team_report_compare_b_combo"]:
                combo = getattr(self, combo_name, None)
                if combo is not None:
                    try:
                        combo.configure(values=choices)
                    except Exception:
                        pass
            cur_a = str(self.team_report_compare_a_var.get() or "").strip()
            cur_b = str(self.team_report_compare_b_var.get() or "").strip()
            # Do not fight the driver if they choose Valor. Canonicalize any
            # Valor-ish label instead of bouncing the combobox back to a team row.
            if "valor" in cur_a.lower():
                self.team_report_compare_a_var.set("Valor Official Baseline")
            elif cur_a not in choices:
                self.team_report_compare_a_var.set("Valor Official Baseline")
            if "valor" in cur_b.lower():
                self.team_report_compare_b_var.set("Valor Official Baseline")
            elif cur_b not in choices:
                self.team_report_compare_b_var.set("Fastest Team Baseline" if "Fastest Team Baseline" in choices else (choices[1] if len(choices) > 1 else "Valor Official Baseline"))
        except Exception:
            pass

    def _team_generate_selected_report(self):
        try:
            label = str(getattr(self, "team_report_type_var", tk.StringVar(value="Team Summary")).get() or "Team Summary").strip().lower()
        except Exception:
            label = "team summary"
        if "visual" in label or "map" in label:
            report_type = "visual_input_map"
        elif "horizontal" in label or "graph" in label or "garage" in label:
            report_type = "horizontal_graphs"
        else:
            report_type = "team_summary"
        try:
            self.team_report_status_var.set("Reports: generating " + report_type.replace("_", " ") + "...")
        except Exception:
            pass
        try:
            label_to_id = getattr(self, "_team_report_label_to_id", {}) or {}
            a_label = str(self.team_report_compare_a_var.get() or "").strip()
            b_label = str(self.team_report_compare_b_var.get() or "").strip()

            def _report_selector_id(label):
                text = str(label or "").strip()
                low = text.lower()
                if "valor" in low:
                    return "VALOR_OFFICIAL"
                if "fastest" in low and "team" in low:
                    return "FASTEST_TEAM_BASELINE"
                # Prefer the explicit baseline id stored by the dropdown, but
                # never send a blank id. A blank comparison made offline reports
                # fall back to stale/default choices and could look like the
                # button did nothing.
                mapped = str(label_to_id.get(text, "") or "").strip()
                return mapped or text

            a_id = _report_selector_id(a_label)
            b_id = _report_selector_id(b_label)
        except Exception:
            a_id, b_id = "VALOR_OFFICIAL", "FASTEST_TEAM_BASELINE"

        # Pipe-delimited route avoids colon/path parsing issues and is still
        # accepted by the Team Hub controller.
        self._trigger_quick_action(f"team_generate_report|{report_type}|{a_id}|{b_id}")

    def _team_use_selected_baseline(self):
        bid = str(getattr(self, "_team_selected_baseline_id", "") or "").strip()
        if bid:
            self._trigger_quick_action(f"team_set_reference:{bid}")
        else:
            self._trigger_quick_action("team_use_selected_reference")

    def _build_action_bars(self, parent):
        self._hair(parent)
        self.live_bar = tk.Frame(parent, bg=_C["bg"])
        self.film_bar = tk.Frame(parent, bg=_C["bg"])
        self.team_bar = tk.Frame(parent, bg=_C["bg"])
        self._populate_bar(self.live_bar, [
            ("CONNECT", self.start_callback, _C["green"]),
            ("DISCONNECT", self.stop_callback, _C["slate"]),
            ("COPY KEYS", self.copy_keys_callback, _C["slate"]),
            ("COACHING ON", lambda: self._trigger_quick_action("toggle_coaching_loop"), _C["green"]),
            ("FILM ROOM", lambda: self._trigger_quick_action("open_film_room"), _C["cyan"]),
            ("TEAM HUB", lambda: self._trigger_quick_action("open_team_hub"), _C["green"]),
            ("TUTORIAL", lambda: self._trigger_quick_action("open_tutorial"), _C["amber"]),
            ("HELP", lambda: self._trigger_quick_action("open_help"), _C["cyan"]),
        ])
        self._populate_bar(self.film_bar, [
            ("BACK TO LIVE", lambda: self._trigger_quick_action("back_to_live"), _C["cyan"]),
            ("TEAM HUB", lambda: self._trigger_quick_action("open_team_hub"), _C["green"]),
            ("TUTORIAL", lambda: self._trigger_quick_action("open_tutorial"), _C["amber"]),
            ("HELP", lambda: self._trigger_quick_action("open_help"), _C["cyan"]),
        ])
        self._populate_bar(self.team_bar, [
            ("BACK TO LIVE", lambda: self._trigger_quick_action("back_to_live"), _C["cyan"]),
            ("SYNC TEAM", lambda: self._trigger_quick_action("team_hub_refresh"), _C["cyan"]),
            ("SAVE SESSION", lambda: self._trigger_quick_action("team_toggle_session_lock"), _C["purple"]),
            ("DELETE SESSION", lambda: self._trigger_quick_action("team_delete_session"), _C["red"]),
            ("RESET SIGN-IN", lambda: self._trigger_quick_action("team_reset_sign_in"), _C["slate"]),
            ("HELP", lambda: self._trigger_quick_action("open_help"), _C["cyan"]),
        ])
        self.live_bar.pack(fill="x", padx=22, pady=(10, 6))

    def _populate_bar(self, bar, items):
        inner = tk.Frame(bar, bg=_C["bg"])
        inner.pack(fill="x", padx=2, pady=2)
        for txt, cmd, color in items:
            btn = self._flat_button(inner, txt, command=cmd, accent=color, font=self.F["label"], padx=18, pady=10)
            btn.pack(side="left", padx=(0, 6))
            if "CONNECT" in txt and "DIS" not in txt:
                self.start_btn = btn
            elif "DISCONNECT" in txt:
                self.stop_btn = btn
            elif "COACHING" in txt:
                self.coaching_loop_button = btn
                self.set_coaching_loop_display(self.coaching_loop_enabled_var.get())
        try:
            self.stop_btn.config(state="disabled")
        except Exception:
            pass

    def _switch_telemetry_tab(self, tab):
        self.telemetry_tab_active.set(tab)
        for t, btn in self._tab_buttons.items():
            btn.config(bg=_C["cyan_dim"] if t == tab else _C["void"], fg=_C["cyan"] if t == tab else _C["ghost"])
        self._draw_telemetry_graph()

    def _on_tts_volume_click_jump(self, event=None):
        """Let the driver click anywhere on the volume bar and jump there.

        Tk Scale normally steps when the trough is clicked. For Valor this needs
        to behave like a modern volume bar: click/drag at a position = set that
        exact percent and immediately send the debounced volume update.
        """
        try:
            if event is None:
                return
            widget = getattr(event, "widget", None) or getattr(self, "tts_volume_slider", None)
            if widget is None:
                return
            width = max(1, int(widget.winfo_width()))
            # Leave a small visual pad so clicks on the rounded slider cap still
            # map naturally to 0/100 instead of overshooting.
            pad = 14
            usable = max(1, width - (pad * 2))
            x = max(pad, min(width - pad, int(getattr(event, "x", 0))))
            pct = int(round(((x - pad) / float(usable)) * 100.0))
            pct = max(0, min(100, pct))
            self.tts_volume_percent_var.set(pct)
            self._on_tts_volume_slider(pct)
            return "break"
        except Exception:
            return None

    def _on_tts_volume_slider(self, value=None):
        try:
            percent = int(round(float(value if value is not None else self.tts_volume_percent_var.get())))
        except Exception:
            percent = 100
        percent = max(0, min(100, percent))
        try:
            self.tts_volume_label_var.set(f"{percent}%")
        except Exception:
            pass
        if bool(getattr(self, "_suppress_tts_volume_emit", False)):
            return

        # Debounce while the driver drags the slider. This keeps the UI smooth
        # and still applies the volume change almost immediately.
        try:
            if self._tts_volume_after_id is not None:
                self.root.after_cancel(self._tts_volume_after_id)
        except Exception:
            pass

        def _send():
            self._tts_volume_after_id = None
            try:
                current_percent = int(round(float(self.tts_volume_percent_var.get())))
            except Exception:
                current_percent = percent
            current_percent = max(0, min(100, current_percent))
            normalized = round(current_percent / 100.0, 3)
            if self._last_tts_volume_sent == normalized:
                return
            self._last_tts_volume_sent = normalized
            self._trigger_quick_action(f"set_tts_volume:{normalized}")

        try:
            self._tts_volume_after_id = self.root.after(90, _send)
        except Exception:
            _send()

    def set_tts_volume_display(self, value):
        try:
            volume = float(value)
        except Exception:
            volume = float(getattr(Config, "TTS_VOLUME", 1.0))
        if volume > 1.0:
            volume = volume / 100.0
        volume = max(0.0, min(1.0, volume))
        percent = int(round(volume * 100.0))
        def _update():
            try:
                self._suppress_tts_volume_emit = True
                self.tts_volume_percent_var.set(percent)
                self.tts_volume_label_var.set(f"{percent}%")
                self._last_tts_volume_sent = round(percent / 100.0, 3)
            except Exception:
                pass
            finally:
                try:
                    self.root.after(0, lambda: setattr(self, "_suppress_tts_volume_emit", False))
                except Exception:
                    self._suppress_tts_volume_emit = False
        try:
            self.root.after(0, _update)
        except Exception:
            _update()

    def get_tts_volume(self):
        try:
            value = float(self.tts_volume_percent_var.get()) / 100.0
        except Exception:
            value = float(getattr(Config, "TTS_VOLUME", 1.0))
        return max(0.0, min(1.0, value))

    def _on_microphone_selected(self):
        try:
            display = str(self.mic_device_display_var.get() or "Windows Default Input")
            value = self._mic_device_display_to_value.get(display, display)
            self._trigger_quick_action(f"set_microphone:{value}")
        except Exception:
            pass

    def set_microphone_options(self, devices=None, selected=None, status=None):
        try:
            values = ["Windows Default Input"]
            mapping = {"Windows Default Input": "default"}
            for row in list(devices or []):
                if not isinstance(row, dict):
                    continue
                display = str(row.get("display") or row.get("name") or row.get("index") or "").strip()
                if not display:
                    continue
                values.append(display)
                mapping[display] = display
            self._mic_device_display_to_value = mapping
            if self.mic_device_combo is not None:
                self.mic_device_combo.configure(values=values)
            chosen = str(selected or "Windows Default Input").strip() or "Windows Default Input"
            if chosen not in values:
                # A selected Windows-default mic may report as a friendly active
                # name; show it in the status while keeping the combo on Default.
                chosen = next((v for v in values if v.lower() == chosen.lower()), "Windows Default Input")
            self.mic_device_display_var.set(chosen)
            if status:
                self.mic_status_detail_var.set(str(status))
        except Exception:
            pass

    def set_microphone_status(self, status):
        try:
            self.mic_status_detail_var.set(str(status or "Mic: --"))
        except Exception:
            pass

    def set_coaching_loop_display(self, enabled=True):
        enabled = bool(enabled)
        try:
            self.coaching_loop_enabled_var.set(enabled)
        except Exception:
            pass
        btn = getattr(self, "coaching_loop_button", None)
        if btn is not None:
            try:
                if enabled:
                    btn.config(text="COACHING ON", fg=_C["green"], highlightcolor=_C["green"])
                else:
                    btn.config(text="COACHING QUIET", fg=_C["amber"], highlightcolor=_C["amber"])
            except Exception:
                pass

    def _trigger_quick_action(self, action):
        if self.quick_action_callback:
            self.quick_action_callback(action)

    def _trigger_question(self, text):
        if self.suggested_question_callback:
            self.log_message(f"Driver: '{text}'", color="white")
            self.suggested_question_callback(text)

    def _handle_map_click(self, event):
        if self._geometry_df is None or not self.map_click_callback:
            return
        if not hasattr(self, "_drawn_map_points") or not self._drawn_map_points:
            return
        min_dist = float("inf")
        closest_pct = 0.0
        for p in self._drawn_map_points:
            dist = math.hypot(p["cx"] - event.x, p["cy"] - event.y)
            if dist < min_dist:
                min_dist = dist
                closest_pct = p["pct"]
        if min_dist < 30:
            for turn in self._map_turns:
                start = float(turn.get("start", 0.0))
                end = float(turn.get("end", start))
                in_span = (
                    (start <= closest_pct <= end)
                    if end >= start
                    else (closest_pct >= start or closest_pct <= end)
                )
                if in_span:
                    self.map_click_callback(turn.get("name", "Turn"))
                    return

    # ═══════════════════════════════════════════════
    # PUBLIC GETTERS
    # ═══════════════════════════════════════════════
    def set_ptt_input_status(self, text):
        try:
            self.ptt_input_status_var.set(str(text or "Wheel PTT: --"))
        except Exception:
            pass

    def _on_overlay_profile_toggle(self, asset_id):
        try:
            enabled = bool(self.overlay_enabled_vars[str(asset_id)].get())
            self._update_overlay_profile_status()
            self._trigger_quick_action(f"overlay_profile_set:{asset_id}:{1 if enabled else 0}")
        except Exception:
            pass

    def _on_pulse_coach_toggle(self):
        try:
            enabled = bool(self.pulse_coach_enabled_var.get())
            self._update_pulse_coach_status()
            self._trigger_quick_action(f"pulse_coach_enabled:{1 if enabled else 0}")
        except Exception:
            pass

    def _on_pulse_coach_volume_changed(self, _event=None):
        try:
            value = str(self.pulse_coach_volume_var.get() or "Normal").strip() or "Normal"
            self._update_pulse_coach_status()
            self._trigger_quick_action(f"pulse_coach_volume:{value}")
        except Exception:
            pass

    def _on_pulse_coach_style_changed(self, _event=None):
        try:
            value = str(self.pulse_coach_style_var.get() or "Clean").strip() or "Clean"
            self._update_pulse_coach_status()
            self._trigger_quick_action(f"pulse_coach_style:{value}")
        except Exception:
            pass

    def get_pulse_coach_settings(self):
        try:
            return {
                "enabled": bool(self.pulse_coach_enabled_var.get()),
                "volume": str(self.pulse_coach_volume_var.get() or "Normal"),
                "style": str(self.pulse_coach_style_var.get() or "Clean"),
            }
        except Exception:
            return {"enabled": False, "volume": "Normal", "style": "Clean"}

    def set_pulse_coach_settings(self, settings=None, *, enabled=None, volume=None, style=None):
        data = settings if isinstance(settings, dict) else {}
        def _apply():
            try:
                val_enabled = data.get("enabled", enabled)
                if val_enabled is not None:
                    self.pulse_coach_enabled_var.set(bool(val_enabled))
                val_volume = data.get("volume", volume)
                if val_volume not in [None, ""]:
                    txt = self._normalize_pulse_volume_label(val_volume)
                    self.pulse_coach_volume_var.set(txt)
                val_style = data.get("style", style)
                if val_style not in [None, ""]:
                    txt = self._normalize_pulse_style_label(val_style)
                    self.pulse_coach_style_var.set(txt)
                self._update_pulse_coach_status()
            except Exception:
                pass
        try:
            self.root.after(0, _apply)
        except Exception:
            _apply()

    def _normalize_pulse_volume_label(self, value):
        text = str(value or "Normal").strip().lower()
        if text in {"low", "quiet", "subtle", "0.25", "0.28", "25", "28"}:
            return "Low"
        if text in {"high", "loud", "max", "0.7", "0.70", "70"}:
            return "High"
        return "Normal"

    def _normalize_pulse_style_label(self, value):
        text = str(value or "Clean").strip().lower()
        if text in {"race", "race engineer", "engineer"}:
            return "Race"
        if text in {"arcade", "game", "synth"}:
            return "Arcade"
        return "Clean"

    def _update_pulse_coach_status(self):
        try:
            if bool(self.pulse_coach_enabled_var.get()):
                self.pulse_coach_status_var.set(
                    f"Pulse Coach: {self.pulse_coach_volume_var.get()} / {self.pulse_coach_style_var.get()}"
                )
            else:
                self.pulse_coach_status_var.set("Pulse Coach: off")
        except Exception:
            pass

    def _pulse_coach_help_rows(self):
        return [
            ("brake_now", "Brake Marker", "Brake now. This is the start of the braking sentence."),
            ("peak_hold", "Peak Hold", "Hold the main brake pressure. Repeats while baseline wants peak brake held."),
            ("trail_start", "Trail Start", "Begin bleeding brake pressure. This tone changes away from the hold pulse."),
            ("trail_release", "Trail Release", "Keep releasing. The live sequence steps downward as baseline brake trails off."),
            ("release_complete", "Release Complete", "Brake should be gone or nearly gone now."),
            ("missed_marker", "Missed Marker", "You missed the brake spot or got to brake pressure too late."),
            ("missed_peak", "Missed Peak", "You braked, but did not reach the baseline peak brake percentage."),
            ("release_fast", "Released Too Fast", "You came off the brake quicker than the baseline trail."),
            ("release_slow", "Released Too Slow", "You held brake longer than the baseline trail."),
            ("clean_zone", "Good Brake Zone", "The marker, peak hold, and release were inside the target window."),
        ]

    def _open_pulse_coach_help(self):
        try:
            win = tk.Toplevel(self.root)
            win.title("Pulse Coach")
            win.configure(bg=_C["bg"])
            win.attributes("-topmost", True)
            try:
                win.transient(self.root)
            except Exception:
                pass
            frame = tk.Frame(win, bg=_C["bg"], padx=16, pady=14)
            frame.pack(fill="both", expand=True)
            tk.Label(
                frame,
                text="PULSE COACH BEEP GUIDE",
                bg=_C["bg"],
                fg=_C["white"],
                font=self.F["headline"],
                anchor="w",
            ).grid(row=0, column=0, columnspan=4, sticky="ew", pady=(0, 4))
            tk.Label(
                frame,
                text="Use Play to learn each sound. In live driving, Pulse Coach plays marker → hold → trail → release, then a separate result tone.",
                bg=_C["bg"],
                fg=_C["slate"],
                font=self.F["body_sm"],
                anchor="w",
                wraplength=640,
                justify="left",
            ).grid(row=1, column=0, columnspan=4, sticky="ew", pady=(0, 12))
            headers = ["BEEP", "PLAY", "MEANING"]
            for col, head in enumerate(headers):
                tk.Label(frame, text=head, bg=_C["bg"], fg=_C["cyan"], font=self.F["label_xs"], anchor="w").grid(row=2, column=col, sticky="ew", padx=(0, 10), pady=(0, 4))
            for i, (key, name, desc) in enumerate(self._pulse_coach_help_rows(), start=3):
                tk.Label(frame, text=name, bg=_C["surface"], fg=_C["white"], font=self.F["mono_sm"], anchor="w", padx=8, pady=6).grid(row=i, column=0, sticky="ew", padx=(0, 8), pady=3)
                btn = self._flat_button(
                    frame,
                    "PLAY",
                    command=lambda k=key: self._trigger_quick_action(f"pulse_preview:{k}"),
                    accent=_C["amber"],
                    font=self.F["label_xs"],
                    padx=10,
                    pady=5,
                )
                btn.grid(row=i, column=1, sticky="ew", padx=(0, 8), pady=3)
                tk.Label(frame, text=desc, bg=_C["surface"], fg=_C["slate"], font=self.F["body_sm"], anchor="w", padx=8, pady=6, wraplength=460, justify="left").grid(row=i, column=2, sticky="ew", pady=3)
            frame.grid_columnconfigure(2, weight=1)
            close_btn = self._flat_button(frame, "CLOSE", command=win.destroy, accent=_C["cyan"], font=self.F["label_xs"], padx=12, pady=6)
            close_btn.grid(row=11, column=0, columnspan=3, sticky="e", pady=(12, 0))
            try:
                win.geometry("760x560")
            except Exception:
                pass
        except Exception:
            pass

    def get_overlay_profile(self):
        out = {}
        try:
            for asset_id, _label in self.overlay_asset_defs:
                var = self.overlay_enabled_vars.get(asset_id)
                out[str(asset_id)] = bool(var.get()) if var is not None else True
        except Exception:
            pass
        return out

    def set_overlay_profile(self, profile):
        data = profile if isinstance(profile, dict) else {}
        def _apply():
            try:
                for asset_id, _label in self.overlay_asset_defs:
                    raw = data.get(asset_id, True)
                    if isinstance(raw, dict):
                        raw = raw.get("enabled", raw.get("launcher_enabled", True))
                    var = self.overlay_enabled_vars.get(asset_id)
                    if var is not None:
                        var.set(bool(raw))
                self._update_overlay_profile_status()
            except Exception:
                pass
        try:
            self.root.after(0, _apply)
        except Exception:
            _apply()

    def _update_overlay_profile_status(self):
        try:
            enabled = [label for asset_id, label in self.overlay_asset_defs if bool(self.overlay_enabled_vars.get(asset_id).get())]
            if enabled:
                text = "Overlay set: " + ", ".join(enabled)
            else:
                text = "Overlay set: none selected"
            self.overlay_profile_status_var.set(text)
        except Exception:
            pass

    def get_selected_voice(self):
        return self.voice_map.get(
            self.voice_display.get(),
            getattr(Config, "VOICE_ACTOR", "onyx"),
        )

    def get_selected_voice_label(self):
        try:
            label = str(self.voice_display.get() or "").strip()
            if label:
                return label
        except Exception:
            pass
        return self._voice_label_for_id(getattr(Config, "VOICE_ACTOR", "onyx"))

    def _voice_label_for_id(self, voice_id):
        try:
            labels = getattr(Config, "VOICE_LABELS", {}) or {}
            voice_id = str(voice_id or "").strip()
            return str(labels.get(voice_id, voice_id)).strip() or voice_id
        except Exception:
            return str(voice_id or "").strip()

    def get_selected_course_mode(self):
        try:
            value = str(self.course_mode_var.get() or "Auto").strip().title()
        except Exception:
            value = "Auto"
        return value if value in {"Auto", "Road", "Oval"} else "Auto"

    def set_course_mode_selector(self, selected_mode):
        selected_mode = str(selected_mode or "Auto").strip().title()
        if selected_mode not in {"Auto", "Road", "Oval"}:
            selected_mode = "Auto"
        def _update():
            try:
                self.course_mode_var.set(selected_mode)
            except Exception:
                pass
        self.root.after(0, _update)

    def update_course_mode_status(self, selected="Auto", detected="Unknown", effective="Road", confidence=None):
        selected = str(selected or "Auto").strip().title()
        detected = str(detected or "Unknown").strip().title()
        effective = str(effective or "Road").strip().title()
        conf_txt = ""
        try:
            if confidence is not None:
                conf_txt = f" / {float(confidence):.0%}"
        except Exception:
            conf_txt = ""
        text = f"Mode: {selected} / Detected {detected}{conf_txt} / Effective {effective}"
        def _update():
            try:
                self.course_mode_status_var.set(text)
                if hasattr(self, "course_mode_status_label"):
                    self.course_mode_status_label.config(fg=_C["red"] if effective.lower() == "oval" else _C["amber"])
            except Exception:
                pass
        self.root.after(0, _update)

    def get_driver_name(self):
        return self.driver_name.get().strip()

    def get_use_driver_name(self):
        return bool(self.use_driver_name.get())

    def get_driver_access_key(self):
        return self.access_key.get().strip()

    def _mask_access_key(self):
        try:
            if hasattr(self, "access_entry"):
                self.access_entry.config(show="•")
            if hasattr(self, "access_reveal_btn") and self.access_reveal_btn is not None:
                self.access_reveal_btn.config(text="SHOW")
            if hasattr(self, "access_key_visible"):
                self.access_key_visible.set(False)
        except Exception:
            pass

    def toggle_access_key_visibility(self):
        try:
            visible = bool(self.access_key_visible.get())
        except Exception:
            visible = False
        try:
            if visible:
                self.access_entry.config(show="•")
                self.access_reveal_btn.config(text="SHOW")
                self.access_key_visible.set(False)
            else:
                self.access_entry.config(show="")
                self.access_reveal_btn.config(text="HIDE")
                self.access_key_visible.set(True)
        except Exception:
            pass

    def get_ptt_key(self):
        try:
            return self.ptt_key.get().strip()
        except Exception:
            return ""

    def set_driver_access_key(self, value):
        self.access_key.set(str(value or ""))
        self._mask_access_key()

    # ═══════════════════════════════════════════════
    # HELP CENTER / CHEAT SHEET
    # ═══════════════════════════════════════════════
    def _help_file_path(self, relative_path):
        try:
            path = self._resolve_ui_asset_path(str(relative_path or ""))
            if path:
                return path
        except Exception:
            pass
        return ""

    def _open_external_file(self, path):
        try:
            path = str(path or "").strip()
            if not path or not os.path.exists(path):
                return False
            if sys.platform.startswith("win"):
                os.startfile(path)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                import subprocess
                subprocess.Popen(["open", path])
            else:
                import subprocess
                subprocess.Popen(["xdg-open", path])
            return True
        except Exception:
            return False

    def _copy_help_text(self, text):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(str(text or ""))
            return True
        except Exception:
            return False

    def open_help_drawer(self, initial_section=None):
        if hasattr(self, "_help_win") and self._help_win and self._help_win.winfo_exists():
            try:
                self._help_win.lift()
                return
            except Exception:
                pass

        try:
            from valor_help_content import VALOR_HELP_SECTIONS, VALOR_HELP_FILES
        except Exception:
            VALOR_HELP_FILES = {"pdf": "help/Valor_Cheat_Sheet.pdf", "commands": "help/Valor_PTT_Command_Library.txt"}
            VALOR_HELP_SECTIONS = [
                {
                    "key": "start",
                    "title": "Start Here",
                    "accent": "cyan",
                    "summary": "Valor Help is available, but the full help library module is missing.",
                    "blocks": [
                        {"type": "bullets", "items": [
                            "Ask direct PTT questions like: What did I do wrong in Turn 5?",
                            "Use Film Room for worst turns, best vs worst comparisons, and replay controls.",
                            "Open the bundled PDF for the full cheat sheet.",
                        ]}
                    ],
                }
            ]

        sections = [s for s in VALOR_HELP_SECTIONS if isinstance(s, dict)]
        if not sections:
            sections = [{"key": "start", "title": "Start Here", "accent": "cyan", "summary": "No help sections were loaded.", "blocks": []}]
        section_by_key = {str(s.get("key") or i): s for i, s in enumerate(sections)}
        active_key = tk.StringVar(value=str(initial_section or sections[0].get("key") or "start"))
        current_text = {"value": ""}
        nav_buttons = {}

        self._help_win = tk.Toplevel(self.root)
        self._help_win.title("Valor - Help Center / Cheat Sheet")
        self._help_win.geometry("1120x760")
        self._help_win.minsize(920, 640)
        self._help_win.configure(bg=_C["bg"])
        try:
            icon_path = self._find_window_icon_path(prefer_ico=True)
            if icon_path and icon_path.lower().endswith(".ico"):
                self._help_win.iconbitmap(icon_path)
        except Exception:
            pass

        root = tk.Frame(self._help_win, bg=_C["bg"])
        root.pack(fill="both", expand=True, padx=18, pady=18)

        top = tk.Frame(root, bg=_C["bg"])
        top.pack(fill="x", pady=(0, 12))
        tk.Label(top, text="VALOR HELP CENTER", bg=_C["bg"], fg=_C["white"], font=self.F["headline_lg"]).pack(side="left")
        tk.Label(
            top,
            text="PTT prompts, Film Room controls, overlay guide, and bundled cheat sheet PDF.",
            bg=_C["bg"], fg=_C["slate"], font=self.F["body_sm"],
        ).pack(side="left", padx=(16, 0), pady=(9, 0))

        action_row = tk.Frame(root, bg=_C["bg"])
        action_row.pack(fill="x", pady=(0, 12))

        status_var = tk.StringVar(value="")
        search_var = tk.StringVar(value="")

        def _set_status(msg, color=None):
            try:
                status_label.config(fg=color or _C["slate"])
                status_var.set(str(msg or ""))
            except Exception:
                pass

        def _open_pdf():
            path = self._help_file_path((VALOR_HELP_FILES or {}).get("pdf", "help/Valor_Cheat_Sheet.pdf"))
            if path and self._open_external_file(path):
                _set_status("Opened bundled Valor Cheat Sheet PDF.", _C["green"])
            else:
                _set_status("PDF was not found. Make sure help/Valor_Cheat_Sheet.pdf is bundled.", _C["amber"])

        def _open_commands():
            path = self._help_file_path((VALOR_HELP_FILES or {}).get("commands", "help/Valor_PTT_Command_Library.txt"))
            if path and self._open_external_file(path):
                _set_status("Opened bundled PTT command library.", _C["green"])
            else:
                _set_status("Command library was not found. Make sure help/Valor_PTT_Command_Library.txt is bundled.", _C["amber"])

        def _copy_current():
            if self._copy_help_text(current_text.get("value", "")):
                _set_status("Copied this help section to clipboard.", _C["green"])
            else:
                _set_status("Could not copy help text.", _C["amber"])

        def _button(parent, text, command, accent):
            return tk.Button(
                parent, text=text, command=command,
                bg="#111827", fg=accent, activebackground="#172033", activeforeground=_C["white"],
                relief="flat", bd=0, padx=12, pady=7, font=self.F["label_xs"], cursor="hand2",
                highlightthickness=1, highlightbackground=_C["hairline"],
            )

        _button(action_row, "OPEN FULL PDF", _open_pdf, _C["red"]).pack(side="left", padx=(0, 8))
        _button(action_row, "OPEN COMMAND LIBRARY", _open_commands, _C["cyan"]).pack(side="left", padx=(0, 8))
        _button(action_row, "COPY SECTION", _copy_current, _C["green"]).pack(side="left", padx=(0, 16))

        search_entry = tk.Entry(
            action_row, textvariable=search_var, bg=_C["surface"], fg=_C["white"], insertbackground=_C["cyan"],
            relief="flat", bd=0, font=self.F["body_sm"], highlightthickness=1, highlightbackground=_C["hairline"],
        )
        search_entry.pack(side="left", fill="x", expand=True, ipady=7, padx=(0, 8))
        _button(action_row, "SEARCH", lambda: _render_search(search_var.get()), _C["amber"]).pack(side="left", padx=(0, 8))
        _button(action_row, "CLEAR", lambda: _select(active_key.get()), _C["slate"]).pack(side="left")

        status_label = tk.Label(action_row, textvariable=status_var, bg=_C["bg"], fg=_C["slate"], font=self.F["body_xs"])
        status_label.pack(side="right", padx=(10, 0))

        body = tk.Frame(root, bg=_C["bg"])
        body.pack(fill="both", expand=True)

        nav = tk.Frame(body, bg=_C["surface"], width=250, highlightthickness=1, highlightbackground=_C["hairline"])
        nav.pack(side="left", fill="y", padx=(0, 12))
        nav.pack_propagate(False)
        tk.Label(nav, text="NAVIGATION", bg=_C["surface"], fg=_C["ghost"], font=self.F["label_xs"]).pack(anchor="w", padx=12, pady=(12, 6))

        content_shell = tk.Frame(body, bg=_C["surface"], highlightthickness=1, highlightbackground=_C["hairline"])
        content_shell.pack(side="left", fill="both", expand=True)

        text = scrolledtext.ScrolledText(
            content_shell,
            wrap="word",
            bg=_C["surface"],
            fg=_C["slate"],
            insertbackground=_C["cyan"],
            relief="flat",
            bd=0,
            padx=18,
            pady=16,
            font=self.F["body"],
        )
        text.pack(fill="both", expand=True)
        text.configure(state="disabled")
        text.tag_configure("title", foreground=_C["white"], font=self.F["headline_lg"], spacing3=8)
        text.tag_configure("summary", foreground=_C["cyan"], font=self.F["body_md"], spacing3=12)
        text.tag_configure("heading", foreground=_C["white"], font=self.F["label_lg"], spacing1=10, spacing3=4)
        text.tag_configure("body", foreground=_C["slate"], font=self.F["body"], spacing3=8)
        text.tag_configure("bullet", foreground=_C["slate"], font=self.F["body"], lmargin1=22, lmargin2=38, spacing2=2)
        text.tag_configure("command", foreground=_C["green"], font=self.F["mono"], lmargin1=24, lmargin2=42, spacing2=3)
        text.tag_configure("step", foreground=_C["amber"], font=self.F["body"], lmargin1=22, lmargin2=42, spacing2=3)
        text.tag_configure("match", foreground=_C["green"], font=self.F["mono"], lmargin1=20, lmargin2=36, spacing2=3)

        def _section_text(section):
            lines = [str(section.get("title") or "Valor Help"), str(section.get("summary") or ""), ""]
            for block in section.get("blocks") or []:
                btype = str(block.get("type") or "paragraph")
                title = str(block.get("title") or "").strip()
                if title:
                    lines.append(title)
                if btype == "paragraph":
                    lines.append(str(block.get("text") or ""))
                else:
                    for i, item in enumerate(block.get("items") or [], start=1):
                        prefix = f"{i}. " if btype == "steps" else "- "
                        lines.append(prefix + str(item))
                lines.append("")
            return "\n".join(lines).strip()

        def _write_section(section):
            text.configure(state="normal")
            text.delete("1.0", "end")
            title = str(section.get("title") or "Valor Help")
            summary = str(section.get("summary") or "")
            text.insert("end", title + "\n", "title")
            if summary:
                text.insert("end", summary + "\n\n", "summary")
            for block in section.get("blocks") or []:
                btype = str(block.get("type") or "paragraph")
                title = str(block.get("title") or "").strip()
                if title:
                    text.insert("end", title + "\n", "heading")
                if btype == "paragraph":
                    text.insert("end", str(block.get("text") or "") + "\n\n", "body")
                elif btype == "bullets":
                    for item in block.get("items") or []:
                        text.insert("end", "•  " + str(item) + "\n", "bullet")
                    text.insert("end", "\n", "body")
                elif btype == "commands":
                    for item in block.get("items") or []:
                        text.insert("end", "›  " + str(item) + "\n", "command")
                    text.insert("end", "\n", "body")
                elif btype == "steps":
                    for idx, item in enumerate(block.get("items") or [], start=1):
                        text.insert("end", f"{idx}.  " + str(item) + "\n", "step")
                    text.insert("end", "\n", "body")
            text.configure(state="disabled")
            current_text["value"] = _section_text(section)

        def _select(key):
            key = str(key or "")
            section = section_by_key.get(key) or sections[0]
            active_key.set(str(section.get("key") or key))
            _write_section(section)
            for k, btn in nav_buttons.items():
                try:
                    if k == active_key.get():
                        btn.configure(bg=_C["red_dim"], fg=_C["white"], highlightbackground=_C["red"])
                    else:
                        btn.configure(bg=_C["surface"], fg=_C["slate"], highlightbackground=_C["hairline"])
                except Exception:
                    pass
            _set_status("")

        def _render_search(term):
            term = str(term or "").strip().lower()
            if not term:
                _select(active_key.get())
                return
            rows = []
            for section in sections:
                hay = _section_text(section)
                if term in hay.lower():
                    rows.append((section, hay))
            text.configure(state="normal")
            text.delete("1.0", "end")
            text.insert("end", f"Search Results: {term}\n", "title")
            text.insert("end", f"{len(rows)} section(s) matched. Click a section on the left to return to normal navigation.\n\n", "summary")
            out_lines = []
            for section, hay in rows:
                title = str(section.get("title") or "Valor Help")
                text.insert("end", title + "\n", "heading")
                out_lines.append(title)
                for line in hay.splitlines():
                    if term in line.lower():
                        clean = line.strip()
                        if clean:
                            text.insert("end", "›  " + clean + "\n", "match")
                            out_lines.append("- " + clean)
                text.insert("end", "\n", "body")
                out_lines.append("")
            text.configure(state="disabled")
            current_text["value"] = "\n".join(out_lines).strip()
            _set_status(f"Search matched {len(rows)} section(s).", _C["cyan"])

        for section in sections:
            key = str(section.get("key") or section.get("title") or len(nav_buttons))
            label = str(section.get("title") or key)
            btn = tk.Button(
                nav,
                text=label,
                command=lambda k=key: _select(k),
                anchor="w",
                bg=_C["surface"], fg=_C["slate"], activebackground=_C["surface_2"], activeforeground=_C["white"],
                relief="flat", bd=0, padx=12, pady=8, font=self.F["body_sm"], cursor="hand2",
                highlightthickness=1, highlightbackground=_C["hairline"],
            )
            btn.pack(fill="x", padx=8, pady=(0, 4))
            nav_buttons[key] = btn

        footer = tk.Label(
            nav,
            text="Tip: start with PTT - Live Driving, then Film Room - PTT Controls.",
            bg=_C["surface"], fg=_C["ghost"], wraplength=210, justify="left", font=self.F["body_xs"],
        )
        footer.pack(side="bottom", fill="x", padx=12, pady=12)

        try:
            search_entry.bind("<Return>", lambda _e=None: _render_search(search_var.get()))
        except Exception:
            pass
        _select(active_key.get())
    def _set_active_rail(self, color):
        try: self._active_rail.config(bg=color)
        except Exception: pass

    def _set_conn_indicator(self, color, label):
        try:
            self._conn_dot.delete("all")
            self._conn_dot.create_oval(2, 2, 9, 9, fill=color, outline="")
            self._conn_text.config(text=str(label or "").upper(), fg=color)
        except Exception:
            pass


    def _show_team_games_help(self, key):
        try:
            games = (getattr(self, "_team_context", {}) or {}).get("team_games") or {}
            help_blob = (games.get("help") or {}).get(str(key or ""), {}) if isinstance(games.get("help"), dict) else {}
            title = str(help_blob.get("title") or str(key or "Team Games").replace("_", " ").title())
            body = str(help_blob.get("text") or "This Team Hub widget explains live team practice and race-readiness data for the active track/car combo.")
            win = tk.Toplevel(self.root)
            win.title(title)
            win.configure(bg=_C["bg"])
            win.geometry("560x320")
            try:
                win.attributes("-topmost", True)
            except Exception:
                pass
            tk.Label(win, text=title.upper(), bg=_C["bg"], fg=_C["green"], font=self.F["headline"], anchor="w").pack(fill="x", padx=18, pady=(18, 6))
            tk.Label(win, text=body, bg=_C["surface"], fg=_C["white"], font=self.F["body_sm"], anchor="nw", justify="left", wraplength=500, padx=14, pady=14).pack(fill="both", expand=True, padx=18, pady=(0, 14))
            self._flat_button(win, "CLOSE", command=win.destroy, accent=_C["green"], primary=True, font=self.F["label"], padx=12, pady=8).pack(anchor="e", padx=18, pady=(0, 16))
        except Exception:
            pass

    def _team_game_line(self, label, value):
        return f"{label}: {value}"

    def _team_game_metric(self, key, value):
        try:
            var = (getattr(self, "team_games_metric_vars", {}) or {}).get(str(key or ""))
            if var is not None:
                var.set(str(value or ""))
        except Exception:
            pass

    def _team_game_preview_text(self, key, ctx=None):
        previews = {
            "track_map_war": "Track Map War: each turn color shows the teammate with the fastest clean turn segment in this Team Session.",
            "sector_war": "Sector War: each sector color shows the teammate who controls the most turns inside that sector.",
            "pace_box": "Pace Box: lock a target time first. Clean laps at or faster than that target count as target laps.",
            "license_ready": "5-Lap License Ready: five consecutive clean laps at or faster than the locked target earns the race-ready check.",
            "tow_control": "Tow Control: pick a lead and chase driver. Score builds only while the chase car is behind the lead car inside 0.50s.",
            "badges": "Badges: quick awards from this Team Session, like fastest, cleanest, Pace Box King, Race Ready, and Track Map control."
        }
        return previews.get(str(key or ""), "Team Games preview waiting for team data.")

    def _hex_to_rgb(self, color, default="#22d3ee"):
        text = str(color or "").strip() or default
        if not text.startswith("#"):
            text = default
        if len(text) == 4:
            text = "#" + "".join(ch * 2 for ch in text[1:])
        if len(text) != 7:
            text = default
        try:
            return tuple(int(text[i:i+2], 16) for i in (1, 3, 5))
        except Exception:
            return (34, 211, 238)

    def _rgb_to_hex(self, rgb):
        try:
            r, g, b = [max(0, min(255, int(v))) for v in rgb]
            return f"#{r:02x}{g:02x}{b:02x}"
        except Exception:
            return "#22d3ee"

    def _mix_color(self, a, b, t=0.5):
        ar, ag, ab = self._hex_to_rgb(a)
        br, bg, bb = self._hex_to_rgb(b)
        return self._rgb_to_hex((ar + (br - ar) * t, ag + (bg - ag) * t, ab + (bb - ab) * t))

    def _team_game_driver_color(self, games, driver_name, default="#22d3ee"):
        key = str(driver_name or "").strip().lower()
        if not key:
            return default
        for row in (games or {}).get("roster") or []:
            if not isinstance(row, dict):
                continue
            if str(row.get("driver_name") or "").strip().lower() == key or str(row.get("iracing_name") or "").strip().lower() == key:
                color = str(row.get("color") or "").strip()
                if color.startswith("#"):
                    return color
        return default

    def _team_game_active_track_key(self):
        try:
            ctx = getattr(self, "_team_context", {}) or {}
            for key in ("track_key", "trackKey", "track_id", "trackId"):
                val = str((ctx or {}).get(key) or "").strip()
                if val and val.lower() not in {"unknown", "waiting", "--", "none"}:
                    return val
            session = (ctx or {}).get("active_track_session") if isinstance((ctx or {}).get("active_track_session"), dict) else {}
            for key in ("track_key", "trackKey", "track_id", "trackId"):
                val = str((session or {}).get(key) or "").strip()
                if val and val.lower() not in {"unknown", "waiting", "--", "none"}:
                    return val
        except Exception:
            pass
        try:
            val = str(self.track_key_var.get() or "").strip()
            if val and val.lower() not in {"unknown", "waiting", "--", "none"}:
                return val
        except Exception:
            pass
        return ""

    def _norm_team_track_key(self, value):
        try:
            return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())
        except Exception:
            return str(value or "").strip().lower()

    def _scale_team_raw_points(self, raw_points, x0, y0, w, h):
        try:
            pts_in = [(float(x), float(y)) for x, y in (raw_points or []) if x is not None and y is not None]
            if len(pts_in) < 10:
                return []
            xs = [p[0] for p in pts_in]
            ys = [p[1] for p in pts_in]
            x_min, x_max = min(xs), max(xs)
            y_min, y_max = min(ys), max(ys)
            tw = max(1e-6, x_max - x_min)
            th = max(1e-6, y_max - y_min)
            pad = 10
            scale = min((w - pad * 2) / tw, (h - pad * 2) / th)
            cx = x0 + w / 2 - ((x_max + x_min) / 2) * scale
            cy = y0 + h / 2 + ((y_max + y_min) / 2) * scale
            step = max(1, int(len(pts_in) / 160))
            return [(x * scale + cx, (-y) * scale + cy) for x, y in pts_in[::step]]
        except Exception:
            return []

    def _extract_team_geometry_points_from_payload(self, payload, track_key=""):
        try:
            payload = payload if isinstance(payload, dict) else {}
            if not payload:
                return []
            candidates = []
            if track_key:
                candidates.append(track_key)
                norm_target = self._norm_team_track_key(track_key)
                for key in payload.keys():
                    if self._norm_team_track_key(key) == norm_target:
                        candidates.append(key)
            candidates.extend(["default", "track", "geometry"])
            data = None
            for key in candidates:
                if isinstance(payload.get(key), dict) or isinstance(payload.get(key), list):
                    data = payload.get(key)
                    break
            if data is None and all(k in payload for k in ("x", "y")):
                data = payload
            if isinstance(data, dict):
                xs = data.get("x") or data.get("xs") or data.get("raw_x")
                ys = data.get("y") or data.get("ys") or data.get("raw_y")
                if isinstance(xs, list) and isinstance(ys, list):
                    return list(zip(xs, ys))
                pts = data.get("points") or data.get("geometry")
                if isinstance(pts, list):
                    out = []
                    for row in pts:
                        if isinstance(row, dict):
                            x = row.get("x") if row.get("x") is not None else row.get("raw_x")
                            y = row.get("y") if row.get("y") is not None else row.get("raw_y")
                            out.append((x, y))
                        elif isinstance(row, (list, tuple)) and len(row) >= 2:
                            out.append((row[0], row[1]))
                    return out
            if isinstance(data, list):
                out = []
                for row in data:
                    if isinstance(row, dict):
                        x = row.get("x") if row.get("x") is not None else row.get("raw_x")
                        y = row.get("y") if row.get("y") is not None else row.get("raw_y")
                        out.append((x, y))
                    elif isinstance(row, (list, tuple)) and len(row) >= 2:
                        out.append((row[0], row[1]))
                return out
        except Exception:
            pass
        return []

    def _team_geometry_cache_paths(self):
        paths = []
        try:
            paths.append(Config.runtime_path("team_hub/team_track_geometry_cache.json"))
        except Exception:
            pass
        try:
            paths.append(Config.live_data_path("valor_track_geometry.json"))
        except Exception:
            pass
        try:
            paths.append(Config.runtime_path("data/valor_track_geometry.json"))
        except Exception:
            pass
        try:
            paths.append(Config.runtime_path("valor_track_geometry.json"))
        except Exception:
            pass
        return [p for p in paths if p]

    def _load_team_static_geometry_points(self, track_key=""):
        track_key = str(track_key or self._team_game_active_track_key() or "").strip()
        cache_key = self._norm_team_track_key(track_key) or "__active__"
        try:
            cache = getattr(self, "_team_static_geometry_cache", {}) or {}
            if cache.get(cache_key):
                return list(cache.get(cache_key) or [])
        except Exception:
            pass
        for path in self._team_geometry_cache_paths():
            try:
                if not path or not os.path.exists(path):
                    continue
                with open(path, "r", encoding="utf-8") as f:
                    payload = json.load(f)
                pts = self._extract_team_geometry_points_from_payload(payload, track_key=track_key)
                if pts and len(pts) >= 10:
                    self._team_static_geometry_cache[cache_key] = pts
                    return list(pts)
            except Exception:
                continue
        return []

    def _remember_team_static_geometry(self, df):
        try:
            track_key = self._team_game_active_track_key()
            if not track_key or df is None or getattr(df, "empty", True):
                return
            if not all(col in df.columns for col in ["x", "y"]):
                return
            cache_key = self._norm_team_track_key(track_key)
            if not cache_key:
                return
            if (getattr(self, "_team_static_geometry_cache", {}) or {}).get(cache_key):
                return
            xs = df["x"].to_numpy(dtype=float)
            ys = df["y"].to_numpy(dtype=float)
            if len(xs) < 10:
                return
            step = max(1, int(len(xs) / 500))
            payload_points = [(float(xs[i]), float(ys[i])) for i in range(0, len(xs), step)]
            self._team_static_geometry_cache[cache_key] = payload_points
            path = Config.runtime_path("team_hub/team_track_geometry_cache.json")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            current = {}
            if os.path.exists(path):
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        current = json.load(f) if os.path.getsize(path) > 0 else {}
                except Exception:
                    current = {}
            current[track_key] = {"x": [p[0] for p in payload_points], "y": [p[1] for p in payload_points]}
            with open(path, "w", encoding="utf-8") as f:
                json.dump(current, f)
        except Exception:
            pass

    def _team_game_track_points(self, x0, y0, w, h):
        try:
            static_pts = self._load_team_static_geometry_points(self._team_game_active_track_key())
            scaled = self._scale_team_raw_points(static_pts, x0, y0, w, h)
            if len(scaled) >= 10:
                return scaled
        except Exception:
            pass
        try:
            df = getattr(self, "_geometry_df", None)
            if df is not None and not getattr(df, "empty", True) and all(col in df.columns for col in ["x", "y"]):
                try:
                    self._remember_team_static_geometry(df)
                except Exception:
                    pass
                raw = list(zip(df["x"].to_numpy(dtype=float), df["y"].to_numpy(dtype=float)))
                scaled = self._scale_team_raw_points(raw, x0, y0, w, h)
                if len(scaled) >= 10:
                    return scaled
        except Exception:
            pass
        pts = []
        count = 140
        cx = x0 + w / 2
        cy = y0 + h / 2
        rx = max(40.0, w * 0.34)
        ry = max(28.0, h * 0.28)
        for i in range(count):
            t = (i / float(count - 1)) * math.pi * 2.0
            wave = 1.0 + 0.14 * math.sin(3.0 * t) + 0.08 * math.cos(5.0 * t)
            x = cx + math.cos(t) * rx * wave + math.cos(2.2 * t) * rx * 0.06
            y = cy + math.sin(t) * ry * (1.0 + 0.11 * math.cos(4.0 * t))
            pts.append((x, y))
        return pts

    def _canvas_poly_segment(self, pts, start_frac, end_frac):
        if not pts:
            return []
        n = len(pts)
        start = max(0, min(n - 1, int(start_frac * (n - 1))))
        end = max(start + 1, min(n, int(end_frac * (n - 1)) + 1))
        seg = pts[start:end]
        flat = []
        for x, y in seg:
            flat.extend([x, y])
        return flat

    def _canvas_center_of_segment(self, pts, start_frac, end_frac):
        if not pts:
            return (0, 0)
        n = len(pts)
        mid = max(0, min(n - 1, int(((start_frac + end_frac) / 2.0) * (n - 1))))
        return pts[mid]

    def _team_game_canvas_backdrop(self, canvas, accent):
        canvas.delete("all")
        w = max(120, int(canvas.winfo_width() or int(canvas.cget("width") or 420)))
        h = max(90, int(canvas.winfo_height() or int(canvas.cget("height") or 140)))
        canvas.create_rectangle(0, 0, w, h, fill=_C["surface_2"], outline="")
        canvas.create_rectangle(0, 0, w, 24, fill=self._mix_color(accent, _C["surface_2"], 0.82), outline="")
        for x in range(0, w, 28):
            canvas.create_line(x, 24, x, h, fill=_C["hairline"], width=1)
        for y in range(24, h, 24):
            canvas.create_line(0, y, w, y, fill=_C["hairline"], width=1)
        return w, h

    def _draw_team_track_map_war(self, canvas, games, tm):
        w, h = self._team_game_canvas_backdrop(canvas, _C["purple"])
        turns = list((tm or {}).get("turns") or [])
        control = list((tm or {}).get("control") or [])
        map_w = int(w * 0.60)
        pts = self._team_game_track_points(12, 34, map_w - 20, h - 46)
        flat = [c for xy in pts for c in xy]
        if len(flat) >= 4:
            canvas.create_line(flat, fill="#07131f", width=20, smooth=True)
            canvas.create_line(flat, fill="#19263c", width=8, smooth=True)
        n = max(1, len(turns) or 8)
        preview = [_C["purple"], _C["cyan"], _C["green"], _C["amber"], _C["red"]]
        for i in range(n):
            row = turns[i] if i < len(turns) else {"color": preview[i % len(preview)]}
            color = str(row.get("color") or preview[i % len(preview)])
            seg = self._canvas_poly_segment(pts, i / float(n), (i + 1) / float(n))
            if len(seg) >= 4:
                canvas.create_line(seg, fill=self._mix_color(color, "#000000", 0.55), width=14, smooth=True)
                canvas.create_line(seg, fill=color, width=8, smooth=True)
            mx, my = self._canvas_center_of_segment(pts, i / float(n), (i + 1) / float(n))
            canvas.create_oval(mx-9, my-9, mx+9, my+9, fill=color, outline=self._mix_color(color, "#ffffff", 0.35), width=1)
            canvas.create_text(mx, my, text=str(i+1), fill=_C["void"], font=self.F["mono_xs"])
        canvas.create_text(12, 12, anchor="w", text="TURN OWNERSHIP", fill=_C["white"], font=self.F["label_xs"])
        side_x = map_w + 10
        canvas.create_text(side_x, 38, anchor="w", text="CONTROL BOARD", fill=_C["ghost"], font=self.F["mono_xs"])
        rows = control[:4]
        max_owned = max([int(r.get("turns_owned") or 0) for r in rows] + [1])
        if rows:
            for idx, row in enumerate(rows):
                y = 60 + idx * 28
                color = str(row.get("color") or self._team_game_driver_color(games, row.get("driver_name"), _C["cyan"]))
                owned = int(row.get("turns_owned") or 0)
                bar_w = int((owned / float(max_owned)) * max(44, w - side_x - 26))
                canvas.create_text(side_x, y, anchor="w", text=str(row.get("driver_name") or "Driver").upper()[:12], fill=color, font=self.F["mono_xs"])
                canvas.create_rectangle(side_x, y+10, side_x + max(18, bar_w), y+18, fill=color, outline="")
                canvas.create_text(w-12, y+14, anchor="e", text=f"{owned} T", fill=_C["white"], font=self.F["mono_xs"])
        else:
            canvas.create_text(side_x, 74, anchor="w", text="Preview loads once\nclean turn data exists.", fill=_C["slate"], font=self.F["mono_xs"])

    def _draw_team_sector_war(self, canvas, games, sw):
        w, h = self._team_game_canvas_backdrop(canvas, _C["cyan"])
        sectors = list((sw or {}).get("sectors") or [])
        pts = self._team_game_track_points(12, 34, int(w * 0.58) - 18, h - 46)
        flat = [c for xy in pts for c in xy]
        if len(flat) >= 4:
            canvas.create_line(flat, fill="#07131f", width=20, smooth=True)
            canvas.create_line(flat, fill="#19263c", width=8, smooth=True)
        colors = [_C["cyan"], _C["green"], _C["purple"]]
        for i in range(3):
            row = sectors[i] if i < len(sectors) else {"sector": f"Sector {i+1}", "owner": "Waiting", "turns": []}
            color = str(row.get("color") or colors[i])
            seg = self._canvas_poly_segment(pts, i / 3.0, (i + 1) / 3.0)
            if len(seg) >= 4:
                canvas.create_line(seg, fill=self._mix_color(color, "#000000", 0.55), width=16, smooth=True)
                canvas.create_line(seg, fill=color, width=10, smooth=True)
            mx, my = self._canvas_center_of_segment(pts, i / 3.0, (i + 1) / 3.0)
            canvas.create_rectangle(mx-24, my-10, mx+24, my+10, fill=self._mix_color(color, _C["surface_2"], 0.22), outline=color, width=1)
            canvas.create_text(mx, my, text=f"S{i+1}", fill=_C["white"], font=self.F["mono_xs"])
        canvas.create_text(12, 12, anchor="w", text="SECTOR CONTROL", fill=_C["white"], font=self.F["label_xs"])
        x0 = int(w * 0.60)
        for i in range(3):
            row = sectors[i] if i < len(sectors) else {"sector": f"Sector {i+1}", "owner": "Preview", "turns": []}
            color = str(row.get("color") or colors[i])
            y = 38 + i * 42
            canvas.create_rectangle(x0, y, w - 12, y + 32, fill=self._mix_color(color, _C["surface_2"], 0.78), outline=color, width=1)
            canvas.create_text(x0 + 8, y + 8, anchor="w", text=str(row.get("sector") or f"Sector {i+1}"), fill=color, font=self.F["mono_xs"])
            turns = ", ".join((row.get("turns") or [])[:3]) or "Map colors update from turn ownership."
            canvas.create_text(x0 + 8, y + 22, anchor="w", text=f"{row.get('owner') or 'Waiting'} · {turns}", fill=_C["white"], font=self.F["mono_xs"])

    def _draw_team_pace_box(self, canvas, games, pb):
        w, h = self._team_game_canvas_backdrop(canvas, _C["green"])
        board = list((pb or {}).get("leaderboard") or [])
        target = str((pb or {}).get("target_display") or "LOCK A TARGET")
        canvas.create_text(12, 12, anchor="w", text="PACE BOX · CLEAN TARGET LAPS", fill=_C["white"], font=self.F["label_xs"])
        canvas.create_rectangle(w-178, 5, w-12, 22, fill=self._mix_color(_C["green"], _C["surface_2"], 0.72), outline=_C["green"])
        canvas.create_text(w-95, 13, text=f"GOAL {target}"[:34], fill=_C["white"], font=self.F["mono_xs"])
        if not board:
            board = [
                {"driver_name": "Daniel", "box_laps": 5, "best_streak": 5, "avg_margin_short": "0.220s faster", "avg_display": "2:02.280"},
                {"driver_name": "Plata", "box_laps": 3, "best_streak": 3, "avg_margin_short": "0.110s faster", "avg_display": "2:02.390"},
                {"driver_name": "Carlos", "box_laps": 2, "best_streak": 2, "avg_margin_short": "0.040s faster", "avg_display": "2:02.460"},
            ]
        max_box = max([int(r.get("box_laps") or 0) for r in board[:4]] + [1])
        stat_x = max(300, w - 480)
        bar_start = 112
        bar_end_max = max(bar_start + 80, stat_x - 22)
        for i, row in enumerate(board[:4]):
            y = 42 + i * 34
            name = str(row.get("driver_name") or "Driver")
            color = self._team_game_driver_color(games, name, [_C["green"], _C["cyan"], _C["purple"], _C["amber"]][i % 4])
            box = int(row.get("box_laps") or 0)
            streak = int(row.get("best_streak") or 0)
            avg_txt = str(row.get("avg_display") or "--")
            margin_txt = str(row.get("avg_margin_short") or row.get("avg_margin_display") or "--")
            canvas.create_text(14, y, anchor="w", text=name.upper()[:13], fill=color, font=self.F["mono_xs"])
            bar_w = int((box / float(max_box)) * max(60, bar_end_max - bar_start))
            canvas.create_rectangle(bar_start, y-9, bar_end_max, y+5, fill=self._mix_color(color, _C["surface_2"], 0.82), outline="")
            canvas.create_rectangle(bar_start, y-9, bar_start + max(10, bar_w), y+5, fill=color, outline="")
            # Right-side stat chips avoid the long one-line clipping seen in wide/odd DPI layouts.
            chip_h = 14
            chip_y0 = y - 13
            ignored = int(row.get("ignored_timing_laps") or 0)
            chips = [
                (f"{box} target laps", color, 96),
                (f"streak {streak}", _C["amber"], 78),
                (f"avg {avg_txt}", _C["white"], 92),
                (margin_txt, _C["green"] if "faster" in margin_txt else _C["red"], 116),
            ]
            if ignored:
                chips.append((f"ignored {ignored} bad", _C["red"], 98))
            x = stat_x
            for label, chip_color, cw in chips:
                if x + cw > w - 10:
                    break
                canvas.create_rectangle(x, chip_y0, x + cw, chip_y0 + chip_h, fill=self._mix_color(chip_color, _C["surface_2"], 0.82), outline=chip_color)
                canvas.create_text(x + 5, chip_y0 + 7, anchor="w", text=str(label)[:18], fill=chip_color, font=self.F["mono_xs"])
                x += cw + 6
        canvas.create_text(14, h - 12, anchor="w", text="Average shown = average of the clean laps that counted in Pace Box.", fill=_C["ghost"], font=self.F["mono_xs"])

    def _draw_team_license_ready(self, canvas, games, lr):
        w, h = self._team_game_canvas_backdrop(canvas, _C["amber"])
        drivers = list((lr or {}).get("drivers") or [])
        req = int((lr or {}).get("required_laps") or 5)
        canvas.create_text(12, 12, anchor="w", text="5-LAP LICENSE", fill=_C["white"], font=self.F["label_xs"])
        if not drivers:
            drivers = [
                {"driver_name": "Daniel", "ready": True, "current_streak": 5},
                {"driver_name": "Plata", "ready": False, "current_streak": 3},
                {"driver_name": "Carlos", "ready": False, "current_streak": 1},
            ]
        for i, row in enumerate(drivers[:4]):
            y = 38 + i * 30
            name = str(row.get("driver_name") or "Driver")
            color = self._team_game_driver_color(games, name, [_C["amber"], _C["green"], _C["cyan"], _C["purple"]][i % 4])
            current = int(row.get("current_streak") or 0)
            ready = bool(row.get("ready"))
            canvas.create_text(14, y, anchor="w", text=name.upper(), fill=color, font=self.F["mono_xs"])
            start_x = 126
            for j in range(req):
                fill = _C["green"] if ready or j < current else _C["ghost_dim"]
                outline = color if (not ready and j == req - 1) else fill
                canvas.create_rectangle(start_x + j * 24, y - 8, start_x + j * 24 + 18, y + 8, fill=fill, outline=outline)
            status = "READY" if ready else f"{min(current, req)}/{req}"
            canvas.create_text(w - 14, y, anchor="e", text=("✅ " if ready else "") + status, fill=_C["white"], font=self.F["mono_xs"])

    def _draw_team_badges(self, canvas, games, bd):
        w, h = self._team_game_canvas_backdrop(canvas, _C["red"])
        badges = list((bd or {}).get("badges") or [])
        canvas.create_text(12, 12, anchor="w", text="LIVE BADGE BOARD", fill=_C["white"], font=self.F["label_xs"])
        if not badges:
            badges = [
                {"badge": "Fastest", "driver_name": "Daniel", "detail": "1:38.4"},
                {"badge": "Cleanest Driver", "driver_name": "Carlos", "detail": "0 incidents"},
                {"badge": "Pace Box King", "driver_name": "Plata", "detail": "6 target laps"},
                {"badge": "Race Ready", "driver_name": "Daniel", "detail": "5/5"},
            ]
        cols = 4 if w >= 800 else 3
        chip_w = int((w - 24 - (cols - 1) * 8) / cols)
        chip_h = 42
        palette = [_C["red"], _C["amber"], _C["purple"], _C["cyan"], _C["green"]]
        for idx, badge in enumerate(badges[:8]):
            col = idx % cols
            row = idx // cols
            x = 12 + col * (chip_w + 8)
            y = 30 + row * (chip_h + 8)
            color = palette[idx % len(palette)]
            canvas.create_rectangle(x, y, x + chip_w, y + chip_h, fill=self._mix_color(color, _C["surface_2"], 0.80), outline=color, width=1)
            canvas.create_text(x + 8, y + 11, anchor="w", text=str(badge.get("badge") or "Badge").upper(), fill=color, font=self.F["mono_xs"])
            canvas.create_text(x + 8, y + 27, anchor="w", text=f"{badge.get('driver_name') or '--'} · {badge.get('detail') or ''}", fill=_C["white"], font=self.F["mono_xs"])

    def _draw_team_tow_visual(self, canvas, games, tow):
        w, h = self._team_game_canvas_backdrop(canvas, _C["amber"])
        active = bool((tow or {}).get("active"))
        lead = str((tow or {}).get("lead_name") or "Lead")
        chase = str((tow or {}).get("chase_name") or "Chase")
        gap = (tow or {}).get("current_gap_seconds")
        zone = str((tow or {}).get("zone") or ("idle" if not active else "waiting"))
        run = int((tow or {}).get("current_run_points") or 0)
        best = int((tow or {}).get("best_run_points") or 0)
        canvas.create_text(12, 12, anchor="w", text="TOW WINDOW", fill=_C["white"], font=self.F["label_xs"])
        gx0, gx1 = 18, w - 18
        gy = 58
        canvas.create_line(gx0, gy, gx1, gy, fill=_C["ghost_dim"], width=16)
        def _x(v):
            v = max(0.0, min(0.50, float(v)))
            return gx1 - (v / 0.50) * (gx1 - gx0)
        spans = [(0.50, 0.40, _C["steel"]), (0.40, 0.30, _C["cyan"]), (0.30, 0.20, _C["green"]), (0.20, 0.10, _C["amber"]), (0.10, 0.00, _C["red"])]
        for hi, lo, color in spans:
            canvas.create_line(_x(hi), gy, _x(lo), gy, fill=color, width=16)
        for mark in [0.50, 0.40, 0.30, 0.20, 0.10]:
            x = _x(mark)
            canvas.create_text(x, gy-14, text=f"{mark:.2f}", fill=_C["ghost"], font=self.F["mono_xs"])
        if isinstance(gap, (int, float)):
            px = _x(gap)
            canvas.create_oval(px-7, gy-7, px+7, gy+7, fill=_C["white"], outline=_C["void"])
            gap_txt = f"{float(gap):.2f}s"
        else:
            gap_txt = "--"
        lead_color = self._team_game_driver_color(games, lead, _C["cyan"])
        chase_color = self._team_game_driver_color(games, chase, _C["green"])
        canvas.create_rectangle(18, 82, 128, 108, fill=self._mix_color(lead_color, _C["surface_2"], 0.74), outline=lead_color)
        canvas.create_text(26, 91, anchor="w", text="LEAD", fill=lead_color, font=self.F["mono_xs"])
        canvas.create_text(26, 102, anchor="w", text=lead.upper()[:14], fill=_C["white"], font=self.F["mono_xs"])
        canvas.create_rectangle(138, 82, 248, 108, fill=self._mix_color(chase_color, _C["surface_2"], 0.74), outline=chase_color)
        canvas.create_text(146, 91, anchor="w", text="CHASE", fill=chase_color, font=self.F["mono_xs"])
        canvas.create_text(146, 102, anchor="w", text=chase.upper()[:14], fill=_C["white"], font=self.F["mono_xs"])
        canvas.create_text(w-150, 94, anchor="w", text=f"RUN {run}", fill=_C["white"], font=self.F["mono_sm"])
        canvas.create_text(w-82, 94, anchor="w", text=f"BEST {best}", fill=_C["amber"], font=self.F["mono_sm"])
        canvas.create_text(w-14, 16, anchor="e", text=zone.upper(), fill=_C["white"], font=self.F["mono_xs"])
        canvas.create_text(w-14, 32, anchor="e", text=f"GAP {gap_txt}", fill=_C["slate"], font=self.F["mono_xs"])
        lb = list((tow or {}).get("leaderboard") or [])[:3]
        if lb:
            for idx, row in enumerate(lb):
                canvas.create_text(266 + idx * 150, 118, anchor="w", text=f"#{idx+1} {row.get('driver_name') or '--'} {row.get('best_score') or 0}", fill=_C["ghost"], font=self.F["mono_xs"])
        elif not active:
            canvas.create_text(w-14, h-10, anchor="e", text="SELECT A LEAD + CHASE PAIR TO START THE MINI-GAME", fill=_C["ghost"], font=self.F["mono_xs"])

    def _team_render_game_canvases(self, ctx, games=None):
        try:
            games = games if isinstance(games, dict) else ((ctx or {}).get("team_games") if isinstance((ctx or {}).get("team_games"), dict) else {})
            can_map = getattr(self, "_team_game_canvases", {}) or {}
            if can_map.get("track_map_war") is not None:
                self._draw_team_track_map_war(can_map.get("track_map_war"), games, games.get("track_map_war") or {})
            if can_map.get("sector_war") is not None:
                self._draw_team_sector_war(can_map.get("sector_war"), games, games.get("sector_war") or {})
            if can_map.get("pace_box") is not None:
                self._draw_team_pace_box(can_map.get("pace_box"), games, games.get("pace_box") or {})
            if can_map.get("license_ready") is not None:
                self._draw_team_license_ready(can_map.get("license_ready"), games, games.get("license_ready") or {})
            if can_map.get("badges") is not None:
                self._draw_team_badges(can_map.get("badges"), games, games.get("badges") or {})
            tow_canvas = getattr(self, "team_tow_canvas", None)
            if tow_canvas is not None:
                self._draw_team_tow_visual(tow_canvas, games, games.get("tow_control") or {})
        except Exception:
            pass

    def _team_rebuild_games(self, ctx):
        games = (ctx or {}).get("team_games") if isinstance((ctx or {}).get("team_games"), dict) else {}
        if not games:
            try:
                self.team_games_track_map_var.set(self._team_game_preview_text("track_map_war", ctx))
                self.team_games_sector_var.set(self._team_game_preview_text("sector_war", ctx))
                self.team_games_pace_box_var.set(self._team_game_preview_text("pace_box", ctx))
                self.team_games_license_var.set(self._team_game_preview_text("license_ready", ctx))
                self.team_games_tow_var.set(self._team_game_preview_text("tow_control", ctx))
                self.team_games_badges_var.set(self._team_game_preview_text("badges", ctx))
                self._team_game_metric("track_map_war", "CONTROL HUNT")
                self._team_game_metric("sector_war", "3 SECTORS")
                self._team_game_metric("pace_box", "TARGET WINDOW")
                self._team_game_metric("license_ready", "5 CLEAN LAPS")
                self._team_game_metric("badges", "LIVE UNLOCKS")
                self.team_tow_metric_var.set("IDLE")
                self.root.after_idle(lambda c=ctx: self._team_render_game_canvases(c, {}))
            except Exception:
                pass
            return
        self._team_rebuild_tow_selectors(games)

        try:
            settings = games.get("settings") if isinstance(games.get("settings"), dict) else {}
            target = settings.get("target_time_seconds")
            if isinstance(target, (int, float)) and float(target) > 1.0:
                display = self._team_fmt_lap_time(float(target))
                if not str(self.team_games_target_input_var.get() or "").strip():
                    self.team_games_target_input_var.set(display)
                self.team_games_target_status_var.set(f"Locked target: {display} or faster")
            else:
                self.team_games_target_status_var.set("Target not locked — type a lap time and lock it for Pace Box + 5-Lap License.")
        except Exception:
            pass

        try:
            tm = games.get("track_map_war") or {}
            control = tm.get("control") or []
            if control:
                lines = [tm.get("summary") or "Track Map War needs turn data.", "Turn ownership = fastest clean turn segment in this Team Session."]
                for row in control[:4]:
                    lines.append(f"{row.get('driver_name')} owns {row.get('turns_owned', 0)} turn(s).")
                self.team_games_track_map_var.set("\n".join(lines))
                leader = tm.get("leader") or {}
                self._team_game_metric("track_map_war", f"{leader.get('control_pct', 0)}% CTRL" if leader else f"{len(tm.get('turns') or [])} TURNS")
            else:
                self.team_games_track_map_var.set(self._team_game_preview_text("track_map_war", ctx))
                self._team_game_metric("track_map_war", "CONTROL HUNT")
        except Exception:
            pass

        try:
            sw = games.get("sector_war") or {}
            sectors = sw.get("sectors") or []
            if sectors:
                lines = [sw.get("summary") or "Sector War needs data.", "Sector ownership = teammate with the most owned turns in that sector."]
                for row in sectors[:3]:
                    turns = ", ".join((row.get("turns") or [])[:4])
                    lines.append(f"{row.get('sector')}: {row.get('owner')} controls {turns}.")
                self.team_games_sector_var.set("\n".join(lines))
                board = sw.get("leaderboard") or []
                self._team_game_metric("sector_war", f"{board[0].get('driver_name')} LEADS" if board else f"{len(sectors)} SECTORS")
            else:
                self.team_games_sector_var.set(self._team_game_preview_text("sector_war", ctx))
                self._team_game_metric("sector_war", "3 SECTORS")
        except Exception:
            pass

        try:
            pb = games.get("pace_box") or {}
            board = pb.get("leaderboard") or []
            if not pb.get("target_locked"):
                self.team_games_pace_box_var.set("Lock a Team Games target time above. Pace Box will then count clean laps at or faster than that target.")
                self._team_game_metric("pace_box", "LOCK TARGET")
            elif board:
                lines = [f"Goal: {pb.get('target_display') or '--'}", pb.get("summary") or "Pace Box waiting for laps.", "Counted-lap average = average of only the clean laps that met the goal."]
                for row in board[:4]:
                    ignored = int(row.get('ignored_timing_laps') or 0)
                    ignored_note = f" | ignored timing junk: {ignored}" if ignored else ""
                    lines.append(f"{row.get('driver_name')} — clean target laps: {row.get('box_laps', 0)} | best consecutive streak: {row.get('best_streak', 0)} | counted-lap avg: {row.get('avg_display', '--')} | avg margin: {row.get('avg_margin_display', '--')}{ignored_note}")
                self.team_games_pace_box_var.set("\n".join(lines))
                self._team_game_metric("pace_box", f"{board[0].get('box_laps', 0)} CLEAN LAPS")
            else:
                self.team_games_pace_box_var.set(self._team_game_preview_text("pace_box", ctx))
                self._team_game_metric("pace_box", pb.get('target_display') or "TARGET WINDOW")
        except Exception:
            pass

        try:
            lr = games.get("license_ready") or {}
            drivers = lr.get("drivers") or []
            if not lr.get("target_locked"):
                self.team_games_license_var.set("Lock a Team Games target time above. 5-Lap License will require five consecutive clean laps at or faster than that target.")
                self._team_game_metric("license_ready", "LOCK TARGET")
            elif drivers:
                lines = [f"Goal: {lr.get('target_display') or '--'}", lr.get("summary") or "License Ready waiting for laps.", "Race Ready requires 5 consecutive clean laps at or faster than the goal."]
                for row in drivers[:6]:
                    mark = "✅" if row.get("ready") else "🟡"
                    lines.append(f"{mark} {row.get('driver_name')} — current streak: {row.get('progress_display')} | best streak: {row.get('best_streak', 0)} | {row.get('last_failure_reason')}")
                self.team_games_license_var.set("\n".join(lines))
                self._team_game_metric("license_ready", f"{lr.get('ready_count', 0)}/{lr.get('total_drivers', 0)} READY")
            else:
                self.team_games_license_var.set(self._team_game_preview_text("license_ready", ctx))
                self._team_game_metric("license_ready", "5 CLEAN LAPS")
        except Exception:
            pass

        try:
            tow = games.get("tow_control") or {}
            if tow.get("active"):
                gap = tow.get("current_gap_seconds")
                gap_txt = f"{float(gap):.2f}s" if isinstance(gap, (int, float)) else "waiting"
                txt = f"ACTIVE · {tow.get('chase_name')} chasing {tow.get('lead_name')}\nGap: {gap_txt} · Zone: {tow.get('zone')}\nRun: {tow.get('current_run_points', 0)} · Best: {tow.get('best_run_points', 0)}\n{tow.get('last_reset_reason') or ''}"
                self.team_tow_metric_var.set(f"{str(tow.get('zone') or 'ACTIVE').upper()} · {gap_txt}")
            else:
                txt = self._team_game_preview_text("tow_control", ctx)
                self.team_tow_metric_var.set("IDLE")
            self.team_games_tow_var.set(txt)
        except Exception:
            pass

        try:
            bd = games.get("badges") or {}
            badges = bd.get("badges") or []
            if badges:
                self.team_games_badges_var.set("\n".join([f"{b.get('badge')} — {b.get('driver_name')} ({b.get('detail')})" for b in badges[:8]]))
                self._team_game_metric("badges", f"{len(badges)} LIVE")
            else:
                self.team_games_badges_var.set(self._team_game_preview_text("badges", ctx))
                self._team_game_metric("badges", "LIVE UNLOCKS")
        except Exception:
            pass

        try:
            self.root.after_idle(lambda c=ctx, g=games: self._team_render_game_canvases(c, g))
        except Exception:
            pass

    def _team_rebuild_roster_games(self, games):
        frame = getattr(self, "team_games_roster_frame", None)
        if frame is None:
            return
        self._team_clear_frame(frame)
        roster = list((games or {}).get("roster") or [])
        self._team_game_roster_vars = {}
        if not roster:
            tk.Label(frame, text="Roster is empty. Verify Team Hub to edit exact iRacing names and driver colors.", bg=_C["surface"], fg=_C["slate"], font=self.F["body_xs"], anchor="w", justify="left", wraplength=420).pack(fill="x")
            return
        for row in roster[:10]:
            mid = str(row.get("member_id") or "").strip()
            name = str(row.get("driver_name") or "Driver")
            status = str(row.get("live_status") or "needs_exact_name").replace("_", " ").upper()
            color = str(row.get("color") or "#22d3ee")
            ir_name = str(row.get("iracing_name") or "")
            shell = tk.Frame(frame, bg=_C["tile_alt"], highlightthickness=1, highlightbackground=color if color.startswith("#") else _C["hairline"])
            shell.pack(fill="x", pady=(0, 5))
            top = tk.Frame(shell, bg=_C["tile_alt"])
            top.pack(fill="x", padx=7, pady=(6, 2))
            tk.Label(top, text=name, bg=_C["tile_alt"], fg=color if color.startswith("#") else _C["cyan"], font=self.F["mono_sm"], anchor="w").pack(side="left")
            tk.Label(top, text=status, bg=_C["tile_alt"], fg=_C["green"] if row.get("live_status") == "matched" else _C["amber"], font=self.F["mono_xs"], anchor="e").pack(side="right")
            edit = tk.Frame(shell, bg=_C["tile_alt"])
            edit.pack(fill="x", padx=7, pady=(0, 7))
            ir_var = tk.StringVar(value=ir_name)
            color_var = tk.StringVar(value=color)
            self._team_game_roster_vars[mid] = (ir_var, color_var)
            tk.Entry(edit, textvariable=ir_var, bg=_C["void"], fg=_C["white"], insertbackground=_C["cyan"], relief="flat", bd=3, font=self.F["mono_xs"]).pack(side="left", fill="x", expand=True, padx=(0, 4))
            tk.Entry(edit, textvariable=color_var, bg=_C["void"], fg=_C["white"], insertbackground=_C["cyan"], relief="flat", bd=3, font=self.F["mono_xs"], width=9).pack(side="left", padx=(0, 4))
            self._flat_button(edit, "SAVE", command=lambda m=mid: self._team_save_game_roster_row(m), accent=_C["green"], font=self.F["label_xs"], padx=7, pady=4).pack(side="left")

    def _team_rebuild_tow_selectors(self, games):
        try:
            roster = list((games or {}).get("roster") or [])
            ctx = getattr(self, "_team_context", {}) or {}
            mapping = {}
            labels = []
            seen = set()
            def _add(member_id, name):
                mid = str(member_id or "").strip()
                nm = str(name or "").strip()
                if not nm:
                    return
                key = mid or ("name:" + nm.lower())
                if key in seen:
                    return
                seen.add(key)
                label = nm if not mid else f"{nm} | {mid}"
                mapping[label] = mid or nm
                labels.append(label)
            for row in roster:
                _add(row.get("member_id"), row.get("driver_name") or row.get("iracing_name"))
            for row in ctx.get("driver_cards") or []:
                if isinstance(row, dict):
                    _add(row.get("member_id") or ("card:" + str(row.get("driver_name") or "").strip().lower()), row.get("driver_name"))
            for row in ctx.get("active_baselines") or []:
                if isinstance(row, dict):
                    _add(row.get("member_id") or row.get("driver_id") or row.get("driver_name"), row.get("driver_name") or row.get("driver"))
            for row in ctx.get("session_runs") or []:
                if isinstance(row, dict):
                    _add(row.get("member_id") or row.get("driver_id") or row.get("driver_name"), row.get("driver_name") or row.get("driver"))
            self._team_game_tow_label_to_id = mapping
            for combo in [getattr(self, "team_tow_lead_combo", None), getattr(self, "team_tow_chase_combo", None)]:
                if combo is not None:
                    combo.configure(values=labels)
            if labels and not self.team_tow_lead_var.get():
                self.team_tow_lead_var.set(labels[0])
            if len(labels) > 1 and not self.team_tow_chase_var.get():
                self.team_tow_chase_var.set(labels[1])
        except Exception:
            pass

    def _team_save_game_roster_row(self, member_id):
        try:
            import urllib.parse
            vals = (getattr(self, "_team_game_roster_vars", {}) or {}).get(str(member_id or ""))
            if not vals:
                return
            ir_var, color_var = vals
            action = "team_game_member:{}:{}:{}".format(
                urllib.parse.quote(str(member_id or ""), safe=""),
                urllib.parse.quote(str(ir_var.get() or ""), safe=""),
                urllib.parse.quote(str(color_var.get() or ""), safe=""),
            )
            self._trigger_quick_action(action)
        except Exception:
            pass

    def _team_parse_lap_time_seconds(self, value):
        text = str(value or "").strip().lower().replace(" ", "")
        if not text:
            return None
        text = text.replace(",", ".")
        try:
            if ":" in text:
                parts = text.split(":")
                if len(parts) == 2:
                    mins = float(parts[0] or 0)
                    sec = float(parts[1] or 0)
                    return max(0.0, mins * 60.0 + sec)
                if len(parts) == 3:
                    hours = float(parts[0] or 0)
                    mins = float(parts[1] or 0)
                    sec = float(parts[2] or 0)
                    return max(0.0, hours * 3600.0 + mins * 60.0 + sec)
            val = float(text)
            # Driver convenience: typing 202.5 probably means 2:02.5, while
            # 122.5 means raw seconds. This avoids common race-lap entry pain.
            if val >= 1000:
                whole = int(val // 1000)
                rem = val - whole * 1000
                return max(0.0, whole * 60.0 + rem)
            return max(0.0, val)
        except Exception:
            return None

    def _team_fmt_lap_time(self, seconds):
        try:
            sec = float(seconds)
            if sec <= 0:
                return "--"
            mins = int(sec // 60)
            rem = sec - mins * 60
            return f"{mins}:{rem:06.3f}" if mins else f"{rem:.3f}"
        except Exception:
            return "--"

    def _team_lock_games_target(self):
        try:
            import json, urllib.parse
            seconds = self._team_parse_lap_time_seconds(self.team_games_target_input_var.get())
            if seconds is None or seconds <= 1.0:
                self.team_games_target_status_var.set("Type a real lap time first, like 2:02.500 or 122.500.")
                return
            data = {
                "target_time_seconds": round(float(seconds), 3),
                "target_locked": True,
                "pace_box_max_seconds": round(float(seconds), 3),
                "license_max_seconds": round(float(seconds), 3),
                "license_required_laps": 5,
            }
            action = "team_games_settings:" + urllib.parse.quote(json.dumps(data), safe="")
            self.team_games_target_status_var.set(f"Locked target: {self._team_fmt_lap_time(seconds)} or faster")
            self._trigger_quick_action(action)
        except Exception as e:
            try:
                self.team_games_target_status_var.set(f"Target lock failed: {type(e).__name__}")
            except Exception:
                pass

    def _team_reset_games_target(self):
        try:
            import json, urllib.parse
            self.team_games_target_input_var.set("")
            self.team_games_target_status_var.set("Target reset — lock a new lap time before consistency games score.")
            data = {"reset_target": True}
            action = "team_games_settings:" + urllib.parse.quote(json.dumps(data), safe="")
            self._trigger_quick_action(action)
        except Exception:
            pass

    def _team_start_tow_control(self):
        try:
            import urllib.parse
            mapping = getattr(self, "_team_game_tow_label_to_id", {}) or {}
            lead = mapping.get(self.team_tow_lead_var.get(), self.team_tow_lead_var.get())
            chase = mapping.get(self.team_tow_chase_var.get(), self.team_tow_chase_var.get())
            action = "team_tow_start:{}:{}".format(urllib.parse.quote(str(lead or ""), safe=""), urllib.parse.quote(str(chase or ""), safe=""))
            self._trigger_quick_action(action)
        except Exception:
            pass

    def update_team_hub_ui(self, context):
        try:
            ctx = dict(context or {})
            self._team_context = ctx

            team_name = str(ctx.get("team_name") or "").strip()
            plan_name = str(ctx.get("plan_name") or "").strip()
            seats_used = ctx.get("seats_used") or 0
            seat_limit = ctx.get("seat_limit") or 0
            baselines = list(ctx.get("active_baselines") or [])
            cards = list(ctx.get("driver_cards") or [])
            session_name = str(ctx.get("track_session_name") or "").strip()
            sync = ctx.get("sync") if isinstance(ctx.get("sync"), dict) else {}
            joined = bool(sync.get("joined"))

            # Strict gate: no dashboard content appears until cloud verification
            # confirms the Team Hub access. A stale cached team name is not enough.
            try:
                if joined:
                    if hasattr(self, "team_locked_frame"):
                        self.team_locked_frame.grid_remove()
                    if hasattr(self, "team_dashboard_frame"):
                        self.team_dashboard_frame.grid()
                    if hasattr(self, "team_session_panel"):
                        self.team_session_panel.grid()
                else:
                    if hasattr(self, "team_dashboard_frame"):
                        self.team_dashboard_frame.grid_remove()
                    if hasattr(self, "team_session_panel"):
                        self.team_session_panel.grid_remove()
                    if hasattr(self, "team_locked_frame"):
                        self.team_locked_frame.grid()
            except Exception:
                pass

            current_member = ctx.get("current_member") if isinstance(ctx.get("current_member"), dict) else {}
            current_driver_name = str(current_member.get("driver_name") or current_member.get("driverName") or "").strip()
            if not current_driver_name:
                try:
                    current_driver_name = str(self.team_form_driver_var.get() or "").strip()
                except Exception:
                    current_driver_name = ""

            if joined:
                seat_txt = f"  Seats {seats_used}/{seat_limit}" if seat_limit else ""
                plan_txt = f"  {plan_name}" if plan_name else ""
                self.team_status_var.set(f"CONNECTED · TEAM: {team_name}{plan_txt}{seat_txt}")
                self.team_chip_access_var.set("TEAM VERIFIED")
                try:
                    display_driver = current_driver_name or "Driver"
                    self.team_access_logged_in_var.set(f"Signed in as {display_driver} · {team_name or 'Team'}. Click Change Driver Name only when you want to rename this seat.")
                    edit_until = float(getattr(self, "_team_name_edit_until", 0.0) or 0.0)
                    if (not bool(getattr(self, "_team_access_form_visible", False))) or time.time() > edit_until:
                        self._team_hide_access_form()
                except Exception:
                    pass
            else:
                self.team_status_var.set("LOCKED · connect with Access Key, then create/verify Team Name, Join Code, and Driver Name.")
                self.team_chip_access_var.set("TEAM LOCKED")
                try:
                    logged = getattr(self, "team_logged_in_frame", None)
                    if logged is not None:
                        logged.pack_forget()
                    form = getattr(self, "team_access_form_frame", None)
                    goal = getattr(self, "team_goal_frame", None)
                    if form is not None and not form.winfo_ismapped():
                        if goal is not None:
                            form.pack(fill="x", padx=14, pady=(4, 10), before=goal)
                        else:
                            form.pack(fill="x", padx=14, pady=(4, 10))
                    self._team_access_form_visible = True
                except Exception:
                    pass

            self.team_name_var.set(f"Team: {team_name or '--'}")
            self.team_session_var.set(f"Session: {session_name or '--'}")
            self.team_goal_var.set(f"Goal: {ctx.get('goal') or '--'}")
            try:
                active_sid = str(ctx.get("track_session_id") or "")
                active_session = None
                for _s in list(ctx.get("track_sessions") or []):
                    _sid = str(_s.get("track_session_id") or _s.get("trackSessionId") or _s.get("_id") or "")
                    if _sid and _sid == active_sid:
                        active_session = _s
                        break
                locked = bool((active_session or {}).get("locked") or (active_session or {}).get("sessionLocked") or (active_session or {}).get("isLocked"))
                self.team_session_lock_var.set("UNSAVE SESSION" if locked else "SAVE SESSION")
            except Exception:
                pass

            try:
                # Do not let pending setup defaults overwrite what the owner typed.
                pending_name = team_name.lower().startswith("team setup pending") or team_name == "No team selected"
                if joined and team_name and not pending_name and not str(self.team_form_team_name_var.get() or "").strip():
                    self.team_form_team_name_var.set(team_name)
                if current_driver_name:
                    # The access-key seat owns identity. A server-confirmed name should
                    # update this local field instead of creating a second driver card.
                    self.team_form_driver_var.set(current_driver_name)
                elif not str(self.team_form_driver_var.get() or "").strip():
                    current_driver = str(self.driver_name.get() or "").strip() if hasattr(self, "driver_name") else ""
                    if current_driver:
                        self.team_form_driver_var.set(current_driver)
                if ctx.get("goal") and not str(self.team_form_goal_var.get() or "").strip():
                    self.team_form_goal_var.set(str(ctx.get("goal") or ""))
            except Exception:
                pass

            ref = ctx.get("active_reference") or {}
            ref_label = str(ref.get("display_name") or ref.get("driver_name") or ref.get("baseline_slot") or "Valor Official Baseline").strip()
            ref_slot = str(ref.get("baseline_slot") or "").strip()
            if ref_slot and ref_slot not in ref_label:
                ref_label = f"{ref.get('driver_name') or ref_label} — {ref_slot}"
            lap_val = ref.get("lap_time_seconds")
            lap_txt = self._team_lap_display(lap_val) if lap_val else ""
            self.team_reference_var.set(f"{ref_label}{(' — ' + lap_txt) if lap_txt and lap_txt != '--' else ''}")
            if str(ref.get("source") or "") == "team_baseline" or ref.get("baseline_slot"):
                self.team_chip_reference_var.set("BASELINE ACTIVE")
            else:
                self.team_chip_reference_var.set("VALOR BASE")

            last_err = sync.get("last_error") or ""
            if sync.get("cloud_enabled") and sync.get("joined") and not last_err:
                self.team_sync_var.set("Cloud sync: joined and synced")
                self.team_chip_sync_var.set("CLOUD SYNC")
            elif sync.get("cloud_enabled") and last_err:
                self.team_sync_var.set(f"Cloud sync: {str(last_err)[:160]}")
                self.team_chip_sync_var.set("SYNC ERROR")
            elif sync.get("cloud_enabled"):
                self.team_sync_var.set("Cloud sync: configured — verify team to unlock")
                self.team_chip_sync_var.set("CLOUD READY")
            else:
                self.team_sync_var.set("Cloud sync: local fallback / endpoint optional")
                self.team_chip_sync_var.set("LOCAL CACHE")

            try:
                mic_txt = str(self.mic_status_detail_var.get() or self.ribbon_mic_var.get() or "Mic --")
            except Exception:
                mic_txt = "Mic --"
            self.team_chip_mic_var.set(mic_txt.upper()[:18])
            self.team_roster_count_var.set(f"DRIVERS {len(cards)}")
            self.team_baseline_count_var.set(f"BASELINES {len(baselines)}")

            self._team_rebuild_sessions(ctx, joined=joined)
            self._team_rebuild_baselines(ctx if joined else {"active_baselines": []})
            self._team_update_report_choices(ctx if joined else {"active_baselines": []})
            self._team_rebuild_driver_cards(cards if joined else [])
            self._team_rebuild_turn_board(ctx if joined else {})
            self._team_rebuild_leaderboard(ctx if joined else {})
            self._team_rebuild_games(ctx if joined else {})

            insights = ctx.get("team_insights") or {}
            bullets = insights.get("bullets") or []
            if joined:
                if bullets:
                    self.team_insights_var.set("\n".join([f"• {b}" for b in bullets[:4]]))
                else:
                    self.team_insights_var.set(insights.get("summary") or "Team insights will appear after shared baselines or completed Team Drive laps.")
                self.team_pit_wall_prompt_var.set("Ask: What baseline am I using?  |  Who is fastest in Turn 4?  |  Compare me to a teammate.  |  Team optimal.  |  Give me team homework.")
                try:
                    self.team_report_status_var.set("Reports: ready. Choose report type plus Comparison A/B. Visual Map uses track geometry when available; Graphs use real trace inputs.")
                except Exception:
                    pass
            else:
                self.team_insights_var.set("Team insights unlock after Team Hub sign-in.")
                self.team_pit_wall_prompt_var.set("Team radio prompts appear here after sign-in. Use Team Name, Join Code, and Driver Name to unlock Team Hub.")
                try:
                    self.team_report_status_var.set("Reports unlock after Team Hub sign-in.")
                except Exception:
                    pass

            # Keep legacy text variables updated for any older UI labels.
            if cards:
                lines = []
                for c in cards[:12]:
                    lines.append(f"{c.get('driver_name') or 'Driver'} — PB {c.get('pb') or '--'} — Baselines {c.get('baseline_count', 0)}/5 — Inc {c.get('incidents', 0)}x")
                self.team_driver_cards_var.set("\n".join(lines))
            else:
                self.team_driver_cards_var.set("No driver cards yet.")

            leader = ((ctx.get("leaderboards") or {}).get("best_lap") or []) if joined else []
            if leader:
                self.team_leaderboard_var.set("BEST LAP\n" + "\n".join([f"{i+1}. {r.get('driver_name')} — {r.get('display')} — {r.get('slot') or ''}" for i, r in enumerate(leader[:8])]))
            else:
                self.team_leaderboard_var.set("No leaderboard yet.")

        except Exception:
            pass

    def set_app_mode(self, mode):
        mode = (mode or "live").lower()
        if mode == getattr(self, "_current_app_mode_request", None):
            return
        self._current_app_mode_request = mode
        def _update():
            if mode == "film_room":
                self._set_var_if_changed(self.app_mode, "FILM ROOM")
                self.mode_badge.config(bg=_C["cyan_dim"], fg=_C["cyan"])
                if self.live_screen.winfo_ismapped(): self.live_screen.pack_forget()
                if hasattr(self, "team_screen") and self.team_screen.winfo_ismapped(): self.team_screen.pack_forget()
                self.film_screen.pack(fill="both", expand=True)
                if self.live_bar.winfo_ismapped(): self.live_bar.pack_forget()
                if hasattr(self, "team_bar") and self.team_bar.winfo_ismapped(): self.team_bar.pack_forget()
                self.film_bar.pack(fill="x", padx=22, pady=(10, 6))
                try: self._draw_glow_bar(self._bottom_glow, _C["cyan"], 1)
                except Exception: pass
            elif mode == "team_hub":
                self._set_var_if_changed(self.app_mode, "TEAM HUB")
                self.mode_badge.config(bg=_C["green_dim"], fg=_C["green"])
                if self.live_screen.winfo_ismapped(): self.live_screen.pack_forget()
                if self.film_screen.winfo_ismapped(): self.film_screen.pack_forget()
                self.team_screen.pack(fill="both", expand=True)
                if self.live_bar.winfo_ismapped(): self.live_bar.pack_forget()
                if self.film_bar.winfo_ismapped(): self.film_bar.pack_forget()
                self.team_bar.pack(fill="x", padx=22, pady=(10, 6))
                try: self._draw_glow_bar(self._bottom_glow, _C["green"], 1)
                except Exception: pass
            else:
                self._set_var_if_changed(self.app_mode, "LIVE")
                self.mode_badge.config(bg=_C["green_dim"], fg=_C["green"])
                if self.film_screen.winfo_ismapped(): self.film_screen.pack_forget()
                if hasattr(self, "team_screen") and self.team_screen.winfo_ismapped(): self.team_screen.pack_forget()
                self.live_screen.pack(fill="both", expand=True)
                if self.film_bar.winfo_ismapped(): self.film_bar.pack_forget()
                if hasattr(self, "team_bar") and self.team_bar.winfo_ismapped(): self.team_bar.pack_forget()
                self.live_bar.pack(fill="x", padx=22, pady=(10, 6))
                try: self._draw_glow_bar(self._bottom_glow, _C["red"], 1)
                except Exception: pass
        self.root.after(0, _update)

    def set_state(self, state, is_speaking=False, is_running=True):
        if state == "READY" and is_speaking:
            return
        if not is_running and state not in ["SYSTEM OFFLINE", "CONNECTING..."]:
            return
        def _update():
            self._set_var_if_changed(self.ui_state, state)
            if "ERROR" in state:
                pill_bg, pill_fg, sub = _C["red_dim"], _C["red_hot"], "System error"
                rail, conn, conn_lbl = _C["red_hot"], _C["red_hot"], "ERROR"
            elif state == "LISTENING":
                pill_bg, pill_fg, sub = _C["green_dim"], _C["green"], "Listening for radio"
                rail, conn, conn_lbl = _C["green"], _C["green"], "CONNECTED"
            elif "THINKING" in state:
                pill_bg, pill_fg, sub = _C["amber_dim"], _C["amber"], "Processing input"
                rail, conn, conn_lbl = _C["amber"], _C["green"], "CONNECTED"
            elif state == "SPEAKING":
                pill_bg, pill_fg, sub = _C["surface_2"], _C["white"], "Engineer responding"
                rail, conn, conn_lbl = _C["white"], _C["green"], "CONNECTED"
            elif state == "CONNECTING...":
                pill_bg, pill_fg, sub = _C["cyan_dim"], _C["cyan"], "Connecting"
                rail, conn, conn_lbl = _C["cyan"], _C["cyan"], "CONNECTING"
            elif state == "SYSTEM OFFLINE":
                pill_bg, pill_fg, sub = _C["surface"], _C["slate"], "Telemetry offline"
                rail, conn, conn_lbl = _C["ghost_dim"], _C["ghost"], "OFFLINE"
            else:
                pill_bg, pill_fg, sub = _C["cyan_dim"], _C["cyan"], "System ready"
                rail, conn, conn_lbl = _C["cyan"], _C["cyan"], "READY"
            self.status_pill.config(bg=pill_bg, fg=pill_fg)
            self._set_active_rail(rail)
            self._set_conn_indicator(conn, conn_lbl)
            if not self.sub_status_message.get() or self.sub_status_message.get() in ["Telemetry offline", "System ready"]:
                self.sub_status_message.set(sub)
        self.root.after(0, _update)

    def set_live_keys(self, track_key, combo_key):
        def _update():
            self.track_key_var.set(track_key or "unknown")
            self.combo_key_var.set(combo_key or "unknown")
        self.root.after(0, _update)

    def clear_live_session_display(self, reason="Waiting for iRacing"):
        """Blank live-facing session UI so old track/combo data is not visible."""
        def _update():
            try:
                self.track_key_var.set("waiting")
                self.combo_key_var.set("waiting")
                self._set_var_if_changed(self.track_name_var, "Track: --")
                self._set_var_if_changed(self.car_name_var, "Car: --")
                self._set_var_if_changed(self.session_name_var, "Session: Waiting")
                self._set_var_if_changed(self.baseline_var, "Baseline: Missing")
                self._set_var_if_changed(self.target_pace_var, "Target Pace: --")
                self._set_var_if_changed(self.target_turn_var, "No active target")
                self._set_var_if_changed(self.target_root_cause_var, "--")
                self._set_var_if_changed(self.target_action_var, str(reason or "Waiting for iRacing"))
                self._set_var_if_changed(self.target_loss_var, "--")
                self._set_var_if_changed(self.snap_position_var, "P--")
                self._set_var_if_changed(self.snap_gap_ahead_var, "--")
                self._set_var_if_changed(self.snap_gap_behind_var, "--")
                self._set_var_if_changed(self.snap_trend_ahead_var, "--")
                self._set_var_if_changed(self.snap_trend_behind_var, "--")
                self._set_var_if_changed(self.snap_avg_pace_var, "--")
                self._set_var_if_changed(self.snap_incidents_var, "--")
                self._map_turns = []
                self._map_current_pct = None
                self._map_replay_pct = None
                self._map_target_turn = None
                self._map_selected_turn = None
                self._geometry_df = None
                self._map_static_cache = {}
                self._map_last_request_sig = None
                try:
                    for canvas in (getattr(self, "map_canvas", None), getattr(self, "film_map_canvas", None)):
                        if canvas is not None:
                            canvas.delete("all")
                except Exception:
                    pass
            except Exception:
                pass
        self.root.after(0, _update)

    def set_status_ribbon(self, session=None, track=None, car=None,
                          baseline=None, sdk=None, mic=None, voice=None):
        pending = dict(getattr(self, "_pending_ribbon_update", {}) or {})
        for key, value in {
            "session": session, "track": track, "car": car,
            "baseline": baseline, "sdk": sdk, "mic": mic, "voice": voice,
        }.items():
            if value is not None:
                pending[key] = value
        self._pending_ribbon_update = pending
        if getattr(self, "_ribbon_update_job", None) is not None:
            return
        delay = self._coalesced_delay_ms("_last_ribbon_apply", 0.50)
        self._ribbon_update_job = self.root.after(delay, self._apply_status_ribbon)

    def _apply_status_ribbon(self):
        self._ribbon_update_job = None
        payload = dict(getattr(self, "_pending_ribbon_update", {}) or {})
        self._pending_ribbon_update = {}
        self._last_ribbon_apply = time.time()
        try:
            if "session"  in payload: self._set_var_if_changed(self.ribbon_session_var,  f"Session: {payload.get('session')}")
            if "track"    in payload: self._set_var_if_changed(self.ribbon_track_var,    f"Track: {payload.get('track')}")
            if "car"      in payload: self._set_var_if_changed(self.ribbon_car_var,      f"Car: {payload.get('car')}")
            if "baseline" in payload: self._set_var_if_changed(self.ribbon_baseline_var, f"Baseline: {payload.get('baseline')}")
            if "sdk"      in payload: self._set_var_if_changed(self.ribbon_sdk_var,      f"SDK: {payload.get('sdk')}")
            if "mic"      in payload: self._set_var_if_changed(self.ribbon_mic_var,      f"Mic: {payload.get('mic')}")
            if "voice"    in payload: self._set_var_if_changed(self.ribbon_voice_var,    f"Voice: {self._voice_label_for_id(payload.get('voice'))}")
        except Exception:
            pass

    def update_track_session(self, info):
        self._pending_track_session = dict(info or {})
        if getattr(self, "_track_session_job", None) is not None:
            return
        delay = self._coalesced_delay_ms("_last_track_session_apply", 0.75)
        self._track_session_job = self.root.after(delay, self._apply_track_session)

    def _apply_track_session(self):
        self._track_session_job = None
        info = dict(getattr(self, "_pending_track_session", None) or {})
        self._pending_track_session = None
        self._last_track_session_apply = time.time()
        try:
            self._set_var_if_changed(self.track_name_var, f"Track: {info.get('track_name', '--')}")
            self._set_var_if_changed(self.car_name_var, f"Car: {info.get('car_name', '--')}")
            self._set_var_if_changed(self.session_name_var, f"Session: {info.get('session_name', '--')}")
            self._set_var_if_changed(self.baseline_var, f"Baseline: {info.get('baseline', '--')}")
            self._set_var_if_changed(self.target_pace_var, f"Target Pace: {info.get('target_pace', '--')}")
        except Exception:
            pass

    def update_target_ui(self, focus_result):
        try:
            if not focus_result:
                key = ("none",)
            else:
                summary_key = (
                    focus_result.get("coach_summary_short")
                    or focus_result.get("stage_chain_summary")
                    or focus_result.get("technique_synthesis")
                    or focus_result.get("technique_exact")
                    or focus_result.get("technique", "")
                )
                key = (
                    str(focus_result.get("turn_name", "--")),
                    str(focus_result.get("root_cause_stage", "--")),
                    str(focus_result.get("visible_loss_stage", "--")),
                    str(summary_key),
                    str(focus_result.get("target_pace_text", "--")),
                    round(float(focus_result.get("time_loss_seconds", 0.0) or 0.0), 3),
                )
            if key == getattr(self, "_last_target_ui_key", None):
                return
            self._last_target_ui_key = key
        except Exception:
            pass

        def _update():
            if not focus_result:
                self._set_var_if_changed(self.target_turn_var, "No active target")
                self._set_var_if_changed(self.target_root_cause_var, "--")
                self._set_var_if_changed(self.target_action_var, "Live now — first coaching target is arming.")
                self._set_var_if_changed(self.target_loss_var, "--")
                self._set_var_if_changed(self.detail_visible_var, "--")
                self._set_var_if_changed(self.detail_root_var, "--")
                self._set_var_if_changed(self.detail_reason_var, "--")
                self._set_var_if_changed(self.detail_goal_pace_var, "--")
                self._set_var_if_changed(self.detail_confidence_var, "--")
                return
            loss_sec = focus_result.get("time_loss_seconds", 0.0) or 0.0
            visible_stage = focus_result.get("visible_loss_stage", "--")
            root_stage = focus_result.get("root_cause_stage", "--")
            summary = (focus_result.get("coach_summary_short") or focus_result.get("stage_chain_summary") or focus_result.get("technique_synthesis") or focus_result.get("technique_exact") or focus_result.get("technique", ""))
            self._set_var_if_changed(self.target_turn_var, f"{focus_result.get('turn_name', '--')}")
            self._set_var_if_changed(self.target_root_cause_var, f"{root_stage}")
            self._set_var_if_changed(self.target_action_var, f"{summary}")
            self._set_var_if_changed(self.target_loss_var, f"~{loss_sec:.2f}s")
            self._set_var_if_changed(self.detail_visible_var, f"{visible_stage}")
            self._set_var_if_changed(self.detail_root_var, f"{root_stage}")
            self._set_var_if_changed(self.detail_reason_var, f"{summary}")
            self._set_var_if_changed(self.detail_goal_pace_var, f"{focus_result.get('target_pace_text', '--')}")
            self._set_var_if_changed(self.detail_confidence_var, "--")
        self.root.after(0, _update)

    def update_progression_ui(self, payload):
        payload = payload or {}
        def _fmt_time(value):
            try:
                value = float(value); mins = int(value // 60); secs = value - mins * 60
                return f"{mins}:{secs:06.3f}" if mins > 0 else f"{secs:.3f}"
            except Exception:
                return "--"
        def _loss(value):
            try: return f"{float(value):.3f}s"
            except Exception: return "--"
        def _short_label(text, max_len=14):
            text = str(text or "").strip()
            if not text: return "Session"
            return text if len(text) <= max_len else text[:max_len - 1] + "…"
        def _best_laps_line():
            rows = payload.get("last_five_best_laps") or []
            if not isinstance(rows, list) or not rows:
                if payload.get("session_preview_ready"):
                    laps = payload.get("session_preview_lap_count") or 0
                    return f"Last 5 best: live preview only — {laps} laps"
                return "Last 5 best: --"
            bits = []
            for row in rows[-5:]:
                if not isinstance(row, dict): continue
                st = str(row.get("session_type") or "Session").strip().title()
                bits.append(f"{st} {_fmt_time(row.get('best_lap_seconds'))}")
            return "Last 5 best: " + "  ·  ".join(bits) if bits else "Last 5 best: --"
        def _pace_line():
            pace = payload.get("pace_window") or {}
            if not isinstance(pace, dict) or not pace: return "Pace window: --"
            return f"Pace window: best {_fmt_time(pace.get('best_lap_seconds'))} · avg {_fmt_time(pace.get('average_lap_seconds'))} · median {_fmt_time(pace.get('median_lap_seconds'))} · usable {int(pace.get('usable_laps') or 0)} · trend {str(pace.get('trend') or '--')}"
        def _worst_line():
            rows = payload.get("worst_3_turns") or []
            if not isinstance(rows, list) or not rows: return "Worst 3: --"
            bits = []
            for i, row in enumerate(rows[:3], start=1):
                if not isinstance(row, dict): continue
                turn = str(row.get("turn") or "--")
                avg = _loss(row.get("avg_loss"))
                worst = row.get("worst") or {}
                where = ""
                if isinstance(worst, dict) and worst:
                    lap = worst.get("lap"); sess = _short_label(worst.get("session_label"), 18)
                    where = f" worst {sess} L{lap} {_loss(worst.get('loss'))}"
                bits.append(f"{i}) {turn} avg {avg}{where}")
            return "Worst 3: " + "  ·  ".join(bits) if bits else "Worst 3: --"
        def _notes_line():
            rows = payload.get("progression_notes") or []
            if not isinstance(rows, list) or not rows:
                return "Notes: no fixed/improved worst-turn note yet"
            bits = [str(row.get("message") or "").strip() for row in rows[:3] if isinstance(row, dict) and str(row.get("message") or "").strip()]
            return "Notes: " + "  ·  ".join(bits) if bits else "Notes: --"
        def _update():
            pace = payload.get("pace_window") or {}
            worst = payload.get("worst_3_turns") or []
            lead = worst[0] if isinstance(worst, list) and worst and isinstance(worst[0], dict) else {}
            self.prog_mastery_var.set(_fmt_time(pace.get("best_lap_seconds") or payload.get("best_lap_seconds")))
            self.prog_consistency_var.set(_fmt_time(pace.get("average_lap_seconds")))
            self.prog_cleanliness_var.set(str(pace.get("usable_laps") or 0))
            self.prog_braking_var.set(str(lead.get("turn") or "--"))
            self.prog_exit_var.set(_loss(lead.get("avg_loss")))
            self.prog_mid_var.set(str(payload.get("recent_session_count") or 0))
            self.prog_best_laps_var.set(_best_laps_line())
            self.prog_pace_window_var.set(_pace_line())
            self.prog_worst_turns_var.set(_worst_line())
            self.prog_notes_var.set(_notes_line())
            self.prog_trend_var.set(f"Trend: {str(pace.get('trend') or payload.get('pace_trend') or '--')}")
            self.prog_strength_var.set(f"Strongest: {str(payload.get('strongest_area') or '--')}")
            self.prog_weakness_var.set(f"Weakest: {str(lead.get('turn') or payload.get('weakest_area') or '--')}")
            self.prog_focus_var.set(f"Next focus: {str(payload.get('next_focus') or '--').strip()}")
            self.prog_recent_var.set(_best_laps_line())
        self.root.after(0, _update)

    def update_session_snapshot(self, snapshot):
        # Latest snapshot wins. This keeps telemetry-frequency calls from
        # creating a backlog of after(0) Tk work while connected.
        self._pending_session_snapshot = dict(snapshot or {})
        if getattr(self, "_session_snapshot_job", None) is not None:
            return
        delay = self._coalesced_delay_ms("_last_session_snapshot_apply", 0.50)
        self._session_snapshot_job = self.root.after(delay, self._apply_session_snapshot)

    def _apply_session_snapshot(self):
        self._session_snapshot_job = None
        snapshot = dict(getattr(self, "_pending_session_snapshot", None) or {})
        self._pending_session_snapshot = None
        self._last_session_snapshot_apply = time.time()
        try:
            self._set_var_if_changed(self.snap_position_var, snapshot.get("position", "P--"))
            self._set_var_if_changed(self.snap_avg_pace_var, self._format_time_value(snapshot.get("avg_pace", "--")))
            inc = snapshot.get("incidents", "--")
            self._set_var_if_changed(
                self.snap_incidents_var,
                f"Incidents: {inc}" if str(inc).strip() not in {"", "--"} else "Incidents: --",
            )
            # Gap text/bars intentionally not updated in the main UI anymore.
            # The overlays are the authoritative live battle surfaces.
        except Exception:
            pass

    def update_film_room_ui(self, payload, user_df=None, base_df=None, turn_def=None):
        payload = payload or {}
        self._film_user_df = user_df
        self._film_base_df = base_df
        self._film_turn    = turn_def
        def _update():
            self.review_headline_var.set(payload.get("headline", "Replay not active"))
            self.review_subtext_var.set(payload.get("subtext", "Open a replay or pause a moment to review it."))
            self.replay_state_var.set(f"State: {payload.get('replay_state', '--')}")
            self.replay_lap_var.set(f"Lap: {payload.get('lap', '--')}")
            self.replay_time_var.set(f"Time: {self._format_time_value(payload.get('replay_time', '--'), decimals=1)}")
            self.replay_event_var.set(f"Event: {payload.get('event', '--')}")
            self.replay_car_var.set(f"Car: {payload.get('car', '--')}")
            self.replay_camera_var.set(f"Cam: {payload.get('camera', '--')}")
            self.kpi_best_lap_var.set(f"{self._format_time_value(payload.get('best_lap', '--'))}")
            self.kpi_most_lost_var.set(f"{payload.get('most_lost_turn', '--')}")
            self.kpi_root_trend_var.set(f"{payload.get('root_cause_trend', '--')}")
            self.kpi_net_var.set(f"{payload.get('net_positions', '--')}")
            self.kpi_inc_var.set(f"{payload.get('incidents', '--')}")
            self._apply_film_worst_turns(payload.get("worst_3_turns") or payload.get("top_loss_turns") or [])
            self._apply_film_moments(payload.get("moment_index") or [])
            if payload.get("coaching_eyes_log") is not None:
                self._apply_film_coaching_eyes_log(payload.get("coaching_eyes_log") or [])
            focus = str(payload.get("review_focus") or "").strip()
            if focus:
                self.film_review_focus_var.set(focus)
            self._draw_telemetry_graph()
        self.root.after(0, _update)

    def _format_film_worst_row(self, idx, row):
        try:
            if not isinstance(row, dict):
                return f"{idx}) --"
            turn = str(row.get("turn") or row.get("name") or "--")
            avg = row.get("avg_loss", row.get("loss_seconds", row.get("max_loss", None)))
            try:
                avg_txt = f"{float(avg):.2f}s"
            except Exception:
                avg_txt = "--"
            lap = row.get("worst_display_lap") or row.get("worst_lap") or row.get("worst_turn_lap")
            root = str(row.get("root_cause") or row.get("repeated_root_cause") or "").strip()
            tail = f" · worst L{lap}" if lap not in [None, "", "--"] else ""
            if root and root not in {"Unknown", "--"}:
                return f"{idx}) {turn} · {avg_txt}{tail} · {root}"
            return f"{idx}) {turn} · {avg_txt}{tail}"
        except Exception:
            return f"{idx}) --"

    def _apply_film_worst_turns(self, rows):
        rows = [r for r in list(rows or [])[:3] if isinstance(r, dict)]
        self._film_worst_rows = rows
        vars_ = [self.film_worst_1_var, self.film_worst_2_var, self.film_worst_3_var]
        for i, var in enumerate(vars_, start=1):
            try:
                has_row = i - 1 < len(rows)
                var.set(self._format_film_worst_row(i, rows[i - 1]) if has_row else f"{i}) --")
                try:
                    row_widgets = getattr(self, "_film_worst_widgets", [])[i - 1]
                    btn_frame = row_widgets[2]
                    state = "normal" if has_row else "disabled"
                    for child in btn_frame.winfo_children():
                        try:
                            child.config(state=state)
                        except Exception:
                            pass
                except Exception:
                    pass
            except Exception:
                pass

    def update_film_worst_turns(self, rows, review_focus=None):
        def _update():
            self._apply_film_worst_turns(rows)
            if review_focus:
                self.film_review_focus_var.set(str(review_focus))
        self.root.after(0, _update)

    def update_film_review_focus(self, text):
        def _update():
            self.film_review_focus_var.set(str(text or "Viewing: --"))
        self.root.after(0, _update)

    def _format_film_moment_row(self, idx, row):
        try:
            if not isinstance(row, dict):
                return f"{idx}) --"
            label = str(row.get("label") or row.get("kind") or "Moment")
            lap = row.get("display_lap") or row.get("lap")
            turn = str(row.get("turn_name") or "").strip()
            detail = str(row.get("detail") or "").strip()
            bits = []
            if lap not in [None, "", "--"]:
                bits.append(f"L{lap}")
            if turn:
                bits.append(turn)
            if detail:
                bits.append(detail)
            tail = " · ".join(bits)
            return f"{idx}) {label}" + (f" · {tail}" if tail else "")
        except Exception:
            return f"{idx}) --"

    def _apply_film_moments(self, rows):
        rows = list(rows or [])[:3]
        vars_ = [self.film_moment_1_var, self.film_moment_2_var, self.film_moment_3_var]
        for i, var in enumerate(vars_, start=1):
            try:
                var.set(self._format_film_moment_row(i, rows[i - 1]) if i - 1 < len(rows) else f"{i}) --")
            except Exception:
                pass

    def update_film_moments(self, rows, review_focus=None):
        def _update():
            self._apply_film_moments(rows)
            if review_focus:
                self.film_review_focus_var.set(str(review_focus))
        self.root.after(0, _update)

    def update_film_coaching_eyes_status(self, mode):
        def _update():
            mode_text = str(mode or "off").strip().lower()
            self.film_coaching_eyes_var.set(f"Coaching Eyes: {mode_text}")
            try:
                self.film_coaching_eyes_label.config(fg=_C["green"] if mode_text in {"on", "quiet"} else _C["steel"])
            except Exception:
                pass
        self.root.after(0, _update)

    def _format_film_eye_row(self, idx, row):
        try:
            if not isinstance(row, dict):
                return "No insights yet." if idx == 1 else ""
            title = str(row.get("title") or "").strip()
            text = str(row.get("text") or "").strip()
            turn_num = str(row.get("turn_num") or "").strip()
            if turn_num and "T" + turn_num not in title and f"Turn {turn_num}" not in title:
                title = (f"T{turn_num} · " + title).strip(" ·")
            if not title:
                title = f"Insight {idx}"
            if len(text) > 110:
                text = text[:107].rstrip() + "..."
            return f"{title} — {text}" if text else title
        except Exception:
            return "No insights yet." if idx == 1 else ""

    def _apply_film_coaching_eyes_log(self, rows):
        rows = [r for r in list(rows or [])[:3] if isinstance(r, dict)]
        self._film_eyes_rows = rows
        vars_ = [self.film_eyes_1_var, self.film_eyes_2_var, self.film_eyes_3_var]
        for i, var in enumerate(vars_, start=1):
            try:
                has_row = i - 1 < len(rows)
                var.set(self._format_film_eye_row(i, rows[i - 1]) if has_row else ("No insights yet." if i == 1 else ""))
                try:
                    row_widgets = getattr(self, "_film_eyes_widgets", [])[i - 1]
                    frame, _label, btn = row_widgets
                    if has_row:
                        frame.pack_configure(fill="x", pady=(0, 5))
                        btn.config(state="normal")
                    else:
                        btn.config(state="disabled")
                        # Keep the first empty row visible as the placeholder, hide the spare empty rows.
                        if i == 1:
                            frame.pack_configure(fill="x", pady=(0, 5))
                        else:
                            frame.pack_forget()
                except Exception:
                    pass
            except Exception:
                pass

    def update_film_coaching_eyes_log(self, rows):
        def _update():
            self._apply_film_coaching_eyes_log(rows)
        self.root.after(0, _update)

    def update_map_widget(self, turns, current_pct=None, target_turn=None,
                          selected_turn=None, replay_pct=None,
                          mode="live", geometry_df=None):
        """Latest-only Tk-thread map update entry point.

        Telemetry can call this at high cadence from the passive loop. The GUI
        keeps only the newest request and applies it on Tk's event queue, so a
        resize/scroll cannot build a backlog of map redraw jobs.
        """
        try:
            self._pending_map_request = {
                "turns": list(turns or []),
                "current_pct": current_pct,
                "target_turn": target_turn,
                "selected_turn": selected_turn,
                "replay_pct": replay_pct,
                "mode": mode or "live",
                "geometry_df": geometry_df,
            }
            if getattr(self, "_map_apply_job", None) is not None:
                return
            delay = 1 if not self._is_ui_interacting() else int(self._ui_cfg("GUI_MAP_INTERACTION_REFRESH_SEC", 0.50) * 1000)
            self._map_apply_job = self.root.after(max(1, delay), self._apply_pending_map_update)
        except Exception:
            pass

    def _apply_pending_map_update(self):
        try:
            self._map_apply_job = None
            req = dict(getattr(self, "_pending_map_request", None) or {})
            self._pending_map_request = None
            if not req:
                return

            turns = req.get("turns") or []
            geometry_df = req.get("geometry_df")
            self._map_turns         = turns
            self._map_current_pct   = req.get("current_pct")
            self._map_replay_pct    = req.get("replay_pct")
            self._map_target_turn   = req.get("target_turn")
            self._map_selected_turn = req.get("selected_turn")
            self._map_mode          = req.get("mode") or "live"
            self._geometry_df       = geometry_df

            try:
                geo_len = len(geometry_df) if geometry_df is not None else 0
            except Exception:
                geo_len = 0
            try:
                turn_sig = tuple(
                    (str(t.get("name", "")), round(float(t.get("start", 0.0) or 0.0), 5), round(float(t.get("end", 0.0) or 0.0), 5))
                    for t in turns[:80]
                    if isinstance(t, dict)
                )
            except Exception:
                turn_sig = ()
            request_sig = (
                str(self._map_mode or "live"),
                str(self._map_target_turn or ""),
                str(self._map_selected_turn or ""),
                int(geo_len),
                turn_sig,
            )
            significant = request_sig != getattr(self, "_map_last_request_sig", None)
            self._map_last_request_sig = request_sig
            self._schedule_map_draw(significant=significant)
        except Exception:
            pass

    def _schedule_map_draw(self, significant=False, settled=False):
        try:
            if getattr(self, "_map_draw_job", None) is not None:
                if not significant:
                    return
                try:
                    self.root.after_cancel(self._map_draw_job)
                except Exception:
                    pass
                self._map_draw_job = None

            now = time.time()
            interval = (
                self._ui_cfg("GUI_MAP_INTERACTION_REFRESH_SEC", 0.50)
                if self._is_ui_interacting() and not settled
                else self._ui_cfg("GUI_MAP_REFRESH_SEC", 0.12)
            )
            delay = 16 if significant and not self._is_ui_interacting() else max(
                1,
                int(max(0.0, interval - (now - float(getattr(self, "_map_last_draw_at", 0.0) or 0.0))) * 1000.0),
            )
            self._map_draw_job = self.root.after(delay, self._draw_map)
        except Exception:
            self._map_draw_job = None

    def _schedule_map_draw_after_settle(self):
        try:
            if getattr(self, "_map_resize_settle_job", None) is not None:
                self.root.after_cancel(self._map_resize_settle_job)
        except Exception:
            pass
        try:
            delay = int(self._ui_cfg("GUI_RESIZE_SETTLE_SEC", 0.30) * 1000)
            self._map_resize_settle_job = self.root.after(max(80, delay), self._run_settled_map_draw)
        except Exception:
            self._map_resize_settle_job = None

    def _run_settled_map_draw(self):
        try:
            self._map_resize_settle_job = None
            if getattr(self, "_map_draw_job", None) is None:
                self._map_draw_job = self.root.after(1, self._draw_map)
        except Exception:
            pass

    # ═══════════════════════════════════════════════
    # TRACK MAP DRAWING
    # ═══════════════════════════════════════════════
    def _draw_map(self):
        try:
            self._map_draw_job = None
            self._map_last_draw_at = time.time()
        except Exception:
            pass
        target_canvas = (
            self._film_map_canvas
            if self._map_mode == "film_room" and hasattr(self, "_film_map_canvas")
            else self.map_canvas
        )
        try:
            canvas_key = str(target_canvas)
            has_static = bool((getattr(self, "_map_static_cache", {}) or {}).get(canvas_key, {}).get("sig"))
            if self._is_ui_interacting() and has_static:
                self._map_skipped_interaction_draws = int(getattr(self, "_map_skipped_interaction_draws", 0) or 0) + 1
                self._schedule_map_draw_after_settle()
                return
        except Exception:
            pass
        self._draw_map_on(target_canvas)

    def _draw_map_on(self, canvas):
        """Draw map with a cached static layer and lightweight moving dot layer.

        O31 keeps the existing UI/Film Room look, but stops deleting and
        rebuilding the entire track map every update.
        """
        if not canvas.winfo_exists():
            return

        w = canvas.winfo_width()
        w = w if w > 10 else 400
        h = canvas.winfo_height()
        h = h if h > 10 else 240

        df = self._geometry_df
        canvas_key = str(canvas)

        if (
            df is None or df.empty
            or "x" not in df.columns
            or "y" not in df.columns
            or "lap_dist_pct" not in df.columns
        ):
            try:
                cache = self._map_static_cache.setdefault(canvas_key, {})
                if cache.get("sig") != ("no_data", int(w), int(h)):
                    canvas.delete("all")
                    cache.clear()
                    cache["sig"] = ("no_data", int(w), int(h))
                    canvas.create_rectangle(0, 0, w, h, fill=_C["void"], outline="")
                    canvas.create_text(
                        w / 2, h / 2,
                        text="No track shape data mapped.",
                        fill=_C["ghost"], font=_FONT_MONO_SM,
                    )
            except Exception:
                pass
            return

        try:
            x_min, x_max = df["x"].min(), df["x"].max()
            y_min, y_max = df["y"].min(), df["y"].max()
            track_w, track_h = x_max - x_min, y_max - y_min
            if track_w == 0 or track_h == 0:
                return

            target_for_sig = self._map_target_turn if self._map_mode == "live" else self._map_selected_turn
            sig = (
                int(w), int(h),
                str(self._map_mode or "live"),
                str(target_for_sig or ""),
                len(df),
                round(float(x_min), 4), round(float(x_max), 4),
                round(float(y_min), 4), round(float(y_max), 4),
                tuple(
                    (
                        str(t.get("name", "")),
                        round(float(t.get("start", 0.0) or 0.0), 5),
                        round(float(t.get("end", 0.0) or 0.0), 5),
                    )
                    for t in (self._map_turns or [])[:80]
                    if isinstance(t, dict)
                ),
            )

            cache = self._map_static_cache.setdefault(canvas_key, {})
            if cache.get("sig") != sig:
                if self._is_ui_interacting() and cache.get("sig") is not None:
                    self._map_skipped_interaction_draws = int(getattr(self, "_map_skipped_interaction_draws", 0) or 0) + 1
                    self._schedule_map_draw_after_settle()
                    return
                canvas.delete("all")
                cache.clear()
                cache["sig"] = sig

                # Background gradient simulation; static.
                for i in range(0, h, 4):
                    shade = max(2, 6 - int(i / h * 4))
                    try:
                        color = f"#0{shade:x}0{shade + 2:x}{shade + 6:x}"
                        canvas.create_line(0, i, w, i, fill=color, tags=("map_static",))
                    except Exception:
                        canvas.create_line(0, i, w, i, fill=_C["void"], tags=("map_static",))

                padding = 35
                scale = min((w - padding * 2) / track_w, (h - padding * 2) / track_h)
                cx = w / 2 - ((x_max + x_min) / 2) * scale
                cy = h / 2 - ((y_max + y_min) / 2) * scale

                x_scaled = (df["x"] * scale + cx).to_numpy()
                y_scaled = ((-df["y"]) * scale + cy).to_numpy()
                pct_array = df["lap_dist_pct"].to_numpy()

                cache["x_scaled"] = x_scaled
                cache["y_scaled"] = y_scaled
                cache["pct_array"] = pct_array

                cache["drawn_map_points"] = [
                    {"cx": x_scaled[i], "cy": y_scaled[i], "pct": pct_array[i]}
                    for i in range(len(x_scaled))
                ]
                self._drawn_map_points = cache["drawn_map_points"]

                flat_points = [p for tup in zip(x_scaled, y_scaled) for p in tup]
                if len(flat_points) >= 4:
                    canvas.create_line(flat_points, fill="#0a1828", width=16, smooth=True, tags=("map_static",))
                    canvas.create_line(flat_points, fill="#1a2a40", width=5, smooth=True, tags=("map_static",))

                for turn in self._map_turns:
                    start = float(turn.get("start", 0))
                    end = float(turn.get("end", 0))
                    name = turn.get("name", "")
                    is_target = (
                        name == self._map_target_turn
                        if self._map_mode == "live"
                        else name == self._map_selected_turn
                    )
                    mask = (df["lap_dist_pct"] >= start) & (df["lap_dist_pct"] <= end)
                    if end < start:
                        mask = (df["lap_dist_pct"] >= start) | (df["lap_dist_pct"] <= end)
                    hl_x, hl_y = x_scaled[mask], y_scaled[mask]
                    if len(hl_x) > 1:
                        hl_pts = [p for tup in zip(hl_x, hl_y) for p in tup]
                        if is_target:
                            hot_glow_outer = "#002a14" if self._map_mode != "film_room" else "#002838"
                            hot_glow_mid   = "#004d22" if self._map_mode != "film_room" else "#003d50"
                            canvas.create_line(hl_pts, fill=hot_glow_outer, width=18, smooth=True, tags=("map_static",))
                            canvas.create_line(hl_pts, fill=hot_glow_mid,   width=10, smooth=True, tags=("map_static",))
                            canvas.create_line(hl_pts, fill=_C["green"], width=5, smooth=True, tags=("map_static",))
                        else:
                            canvas.create_line(hl_pts, fill="#2a3a50", width=4, smooth=True, tags=("map_static",))
                        mid_idx = len(hl_x) // 2
                        if mid_idx < len(hl_x):
                            label_color = _C["green"] if is_target else _C["ghost"]
                            label_font  = ("Consolas", 9, "bold") if is_target else ("Consolas", 7)
                            canvas.create_text(
                                hl_x[mid_idx], hl_y[mid_idx] - 14,
                                text=name, fill=label_color, font=label_font,
                                tags=("map_static",),
                            )

                canvas.create_text(
                    w / 2, 12, text="TRACK MAP",
                    fill=_C["ghost"], font=_FONT_LABEL_TINY,
                    tags=("map_static",),
                )
            else:
                x_scaled = cache.get("x_scaled")
                y_scaled = cache.get("y_scaled")
                pct_array = cache.get("pct_array")
                if x_scaled is None or y_scaled is None or pct_array is None:
                    cache["sig"] = None
                    self._draw_map_on(canvas)
                    return
                self._drawn_map_points = cache.get("drawn_map_points")
                if self._drawn_map_points is None:
                    self._drawn_map_points = [
                        {"cx": x_scaled[i], "cy": y_scaled[i], "pct": pct_array[i]}
                        for i in range(len(x_scaled))
                    ]
                    cache["drawn_map_points"] = self._drawn_map_points

            # Dynamic layer: current/replay dot and trail only.
            try:
                canvas.delete("map_dynamic")
            except Exception:
                pass

            dot_pct = (
                self._map_replay_pct
                if self._map_mode == "film_room"
                else self._map_current_pct
            )
            if dot_pct is not None:
                idx = int((np.abs(pct_array - dot_pct)).argmin())
                dx, dy = x_scaled[idx], y_scaled[idx]
                dot_color = _C["cyan"] if self._map_mode == "film_room" else "#ffffff"
                for t in range(1, 10):
                    trail_idx = max(0, idx - t * 3)
                    tx, ty = x_scaled[trail_idx], y_scaled[trail_idx]
                    alpha = max(30, 180 - t * 18)
                    trail_color = f"#{alpha:02x}{alpha:02x}{alpha:02x}"
                    r = max(1, 4 - t * 0.3)
                    canvas.create_oval(
                        tx - r, ty - r, tx + r, ty + r,
                        fill=trail_color, outline="", tags=("map_dynamic",),
                    )
                canvas.create_oval(dx - 7, dy - 7, dx + 7, dy + 7,
                                   fill=dot_color, outline="", tags=("map_dynamic",))
                canvas.create_oval(dx - 3, dy - 3, dx + 3, dy + 3,
                                   fill=_C["void"], outline="", tags=("map_dynamic",))

            current_desc = self._describe_pct(
                self._map_replay_pct if self._map_mode == "film_room" else self._map_current_pct
            )
            self._set_var_if_changed(self.map_footer_1, f"Current Position: {current_desc or '--'}")
            if self._map_mode == "film_room":
                self._set_var_if_changed(self.map_footer_2, f"Focused Turn: {self._map_selected_turn or '--'}")
            else:
                self._set_var_if_changed(self.map_footer_2, f"Target Turn: {self._map_target_turn or '--'}")
        except Exception:
            try:
                canvas.delete("all")
                canvas.create_text(
                    w / 2, h / 2,
                    text="Map render unavailable.",
                    fill=_C["ghost"], font=_FONT_MONO_SM,
                )
            except Exception:
                pass

    def _describe_pct(self, pct):
        if pct is None:
            return None
        for turn in self._map_turns:
            start, end = float(turn.get("start", 0.0)), float(turn.get("end", 0.0))
            if (start <= end and start <= pct <= end) or (
                start > end and (pct >= start or pct <= end)
            ):
                return turn.get("name")
        return "Between corners"

    # ═══════════════════════════════════════════════
    # TELEMETRY GRAPH
    # ═══════════════════════════════════════════════
    def _draw_telemetry_graph(self):
        c = self.graph_canvas
        if not c.winfo_exists():
            return
        c.delete("all")

        w = c.winfo_width()
        w = w if w > 10 else 400
        h = c.winfo_height()
        h = h if h > 10 else 200

        # Background
        for i in range(0, h, 3):
            shade = max(3, 8 - int(i / h * 5))
            try:
                c.create_line(0, i, w, i, fill=f"#0{shade:x}0{shade + 1:x}{shade + 4:x}")
            except Exception:
                c.create_line(0, i, w, i, fill=_C["void"])

        margin_l, margin_t, margin_r, margin_b = 42, 24, 12, 18
        plot_w = w - margin_l - margin_r
        plot_h = h - margin_t - margin_b

        # Grid lines
        for i in range(5):
            y = margin_t + (plot_h / 4) * i
            c.create_line(margin_l, y, margin_l + plot_w, y, fill="#0e1622")

        metric = self.telemetry_tab_active.get().lower()

        if (
            self._film_user_df is None or self._film_user_df.empty
            or self._film_base_df is None or self._film_base_df.empty
            or not self._film_turn
        ):
            c.create_text(
                w / 2, h / 2,
                text="Awaiting valid turn context.",
                fill=_C["ghost"], font=_FONT_MONO_SM,
            )
            return

        if metric not in self._film_user_df.columns or metric not in self._film_base_df.columns:
            c.create_text(
                w / 2, h / 2,
                text=f"Channel '{metric}' missing.",
                fill=_C["ghost"], font=_FONT_MONO_SM,
            )
            return

        t_start = float(self._film_turn.get("start", 0.0))
        t_end   = float(self._film_turn.get("end",   0.0))

        def _get_seg(df, st, en):
            if en >= st:
                return df[(df["lap_dist_pct"] >= st) & (df["lap_dist_pct"] <= en)]
            return df[(df["lap_dist_pct"] >= st) | (df["lap_dist_pct"] <= en)]

        useg = _get_seg(self._film_user_df, t_start, t_end)
        bseg = _get_seg(self._film_base_df, t_start, t_end)

        if useg.empty or bseg.empty:
            c.create_text(
                w / 2, h / 2,
                text="Data missing for this turn.",
                fill=_C["ghost"], font=_FONT_MONO_SM,
            )
            return

        def _norm_x(pct_arr):
            shifted = pct_arr.copy()
            if t_end < t_start:
                shifted = np.where(shifted < t_start, shifted + 1.0, shifted)
                t_end_adj = t_end + 1.0
            else:
                t_end_adj = t_end
            span = t_end_adj - t_start
            if span <= 1e-9:
                return np.zeros_like(shifted)
            return (shifted - t_start) / span

        ux  = _norm_x(useg["lap_dist_pct"].to_numpy())
        bx  = _norm_x(bseg["lap_dist_pct"].to_numpy())
        uy  = useg[metric].to_numpy()
        by_ = bseg[metric].to_numpy()

        if len(ux) > 1 and len(bx) > 1:
            shared_x = np.linspace(0.0, 1.0, max(len(ux), len(bx), 200))
            uy  = np.interp(shared_x, ux[np.argsort(ux)],  uy[np.argsort(ux)])
            by_ = np.interp(shared_x, bx[np.argsort(bx)], by_[np.argsort(bx)])
            ux, bx = shared_x, shared_x

        y_min = min(uy.min(), by_.min())
        y_max = max(uy.max(), by_.max())
        if y_max == y_min:
            y_max = y_min + 1

        # Reference markers — BRAKE and APEX from turn definition (static),
        # ON THROTTLE computed from the actual driver trace (first rise above 15% after mid-corner)
        span_adj = (t_end + 1.0 - t_start) if t_end < t_start else (t_end - t_start)
        if span_adj > 1e-9:
            # Static markers from turn definition
            for key, color, label in [
                ("brake_start", _C["red"],   "BRAKE"),
                ("apex",        _C["amber"],  "APEX"),
            ]:
                val = self._film_turn.get(key)
                if val is not None:
                    v = float(val)
                    if t_end < t_start and v < t_start:
                        v += 1.0
                    nx = (v - t_start) / span_adj
                    if 0.0 <= nx <= 1.0:
                        px = margin_l + nx * plot_w
                        c.create_line(
                            px, margin_t, px, h - margin_b,
                            fill=color, dash=(3, 5),
                        )
                        c.create_text(
                            px, margin_t - 6, text=label,
                            fill=color, font=("Consolas", 7),
                        )

            # ON THROTTLE — computed from driver trace: first index where throttle
            # rises through 15% in the second half of the corner
            try:
                throttle_col = "throttle"
                if (self._film_user_df is not None and throttle_col in self._film_user_df.columns
                        and len(ux) > 4):
                    # Get throttle values over the same shared_x grid already computed
                    thr_seg = _get_seg(self._film_user_df, t_start, t_end)
                    if not thr_seg.empty and throttle_col in thr_seg.columns:
                        thr_x = _norm_x(thr_seg["lap_dist_pct"].to_numpy())
                        thr_y = thr_seg[throttle_col].to_numpy()
                        if len(thr_x) > 1:
                            thr_y_interp = np.interp(ux, thr_x[np.argsort(thr_x)], thr_y[np.argsort(thr_x)])
                            mid = len(thr_y_interp) // 2
                            on_throttle_nx = None
                            for i in range(mid, len(thr_y_interp) - 1):
                                if thr_y_interp[i] < 15.0 and thr_y_interp[i + 1] >= 15.0:
                                    on_throttle_nx = ux[i]
                                    break
                            if on_throttle_nx is not None and 0.0 <= on_throttle_nx <= 1.0:
                                px = margin_l + on_throttle_nx * plot_w
                                c.create_line(
                                    px, margin_t, px, h - margin_b,
                                    fill=_C["green"], dash=(3, 5),
                                )
                                c.create_text(
                                    px, margin_t - 6, text="ON THROTTLE",
                                    fill=_C["green"], font=("Consolas", 7),
                                )
            except Exception:
                pass

        def _plot(x_arr, y_arr, color, width=2):
            pts = []
            for i in range(len(x_arr)):
                px = margin_l + x_arr[i] * plot_w
                py = (h - margin_b) - ((y_arr[i] - y_min) / (y_max - y_min)) * plot_h
                pts.extend([px, py])
            if len(pts) > 4:
                c.create_line(pts, fill=color, width=width, smooth=True)

        _plot(bx, by_, _C["cyan"], 2)
        _plot(ux, uy,  _C["green"], 2)

        # Legend
        c.create_rectangle(margin_l, 6, margin_l + 10, 9, fill=_C["green"], outline="")
        c.create_text(margin_l + 14, 8, anchor="w", text="DRIVER",
                      fill=_C["slate"], font=("Consolas", 7))
        c.create_rectangle(margin_l + 56, 6, margin_l + 66, 9, fill=_C["cyan"], outline="")
        c.create_text(margin_l + 70, 8, anchor="w", text="BASELINE",
                      fill=_C["slate"], font=("Consolas", 7))

        # Y-axis labels
        for i in range(5):
            y_val = y_min + (y_max - y_min) * (4 - i) / 4
            py = margin_t + (plot_h / 4) * i
            c.create_text(
                margin_l - 4, py, anchor="e",
                text=f"{y_val:.0f}",
                fill=_C["ghost"], font=("Consolas", 7),
            )

    def _active_radio_preview_text(self, text, max_chars=240):
        """Clamp the big Active Radio Call card only.

        The full radio response still goes into the transcript/COMM-LOG. This
        prevents long PTT answers from resizing or visually dominating the main
        dashboard.
        """
        clean = re.sub(r"\s+", " ", str(text or "").strip())
        if not clean:
            return "--"
        if len(clean) <= max_chars:
            return clean
        clipped = clean[:max_chars].rstrip()
        if " " in clipped:
            clipped = clipped.rsplit(" ", 1)[0].rstrip()
        return clipped.rstrip(".,;:") + "…"

    # ═══════════════════════════════════════════════
    # LOG MESSAGE
    # ═══════════════════════════════════════════════
    def log_message(self, message, color="#ff3333"):
        def _insert():
            clean_msg = str(message).strip()
            if clean_msg.startswith("VALOR"):
                radio_body = (
                    clean_msg
                    .replace("VALOR (PTT): ", "")
                    .replace("VALOR (End Lap UI): ", "")
                    .replace("VALOR (End Lap Audio): ", "")
                    .replace("VALOR (Pit Exit): ", "")
                    .replace("VALOR (Lap Start): ", "")
                    .replace("VALOR (Pre Race): ", "")
                    .replace("VALOR (Grid Ready): ", "")
                    .replace("VALOR (Finish): ", "")
                    .replace("VALOR (Rundown): ", "")
                    .replace("VALOR (Approaching Turn): ", "")
                    .replace("VALOR: ", "")
                )
                self.last_main_message.set(self._active_radio_preview_text(radio_body))
            elif clean_msg.startswith(("SYSTEM:", "FLAG:", "INCIDENT:", "SPOTTER:")):
                self.sub_status_message.set(clean_msg)
            target_console = self.film_console if self.app_mode.get() == "FILM ROOM" and clean_msg.startswith(("Driver:", "VALOR")) else self.console
            role_label, role_tag, body_tag, body_text = self._parse_role(clean_msg)
            ts = datetime.now().strftime("%H:%M")
            target_console.config(state="normal")
            try:
                if target_console is self.console:
                    target_console.insert(tk.END, f"{ts}  ", "ts")
                    target_console.insert(tk.END, f"{role_label:<7}", role_tag)
                    target_console.insert(tk.END, f"  {body_text}\n", body_tag)
                else:
                    target_console.insert(tk.END, f"·  {clean_msg}\n", color)
            except tk.TclError:
                target_console.insert(tk.END, f"{clean_msg}\n")
            if not self._is_ui_interacting():
                target_console.see(tk.END)
            target_console.config(state="disabled")
        self.root.after(0, _insert)

    def _parse_role(self, msg):
        if msg.startswith("VALOR"):
            idx = msg.find(":")
            body = msg[idx + 1:].strip() if idx >= 0 else msg
            return ("VALOR", "role_v", "body_v", body)
        if msg.startswith("Driver:"):
            return ("DRIVER", "role_d", "body_d", msg[len("Driver:"):].strip().strip("'\""))
        if msg.startswith("SYSTEM:"):
            return ("SYS", "role_s", "body_s", msg[len("SYSTEM:"):].strip())
        if msg.startswith("FLAG:"):
            return ("FLAG", "role_f", "body_f", msg[len("FLAG:"):].strip())
        if msg.startswith("INCIDENT:"):
            return ("INC", "role_i", "body_i", msg[len("INCIDENT:"):].strip())
        if msg.startswith("SPOTTER:"):
            return ("SPOT", "role_p", "body_p", msg[len("SPOTTER:"):].strip())
        return ("", "ts", "body_d", msg)

    def toggle_buttons(self, is_running):
        def _toggle():
            if is_running:
                self.start_btn.config(state="disabled")
                if getattr(self, "top_connect_btn", None) is not None:
                    self.top_connect_btn.config(state="disabled")
                self.stop_btn.config(state="normal")
                self.ribbon_sdk_var.set("SDK: Connected")
            else:
                self.start_btn.config(state="normal")
                if getattr(self, "top_connect_btn", None) is not None:
                    self.top_connect_btn.config(state="normal")
                self.stop_btn.config(state="disabled")
                self.ribbon_sdk_var.set("SDK: Offline")
        self.root.after(0, _toggle)