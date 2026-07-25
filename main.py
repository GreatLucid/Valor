# main.py
"""
VALOR COMMAND CENTER (v2 Modular)
UI-hardened controller with live dashboard refresh and Film Room presentation.
Deterministic logic remains in controller/analyzer; GUI only reflects real state.
"""
import json
import os
import re
import hashlib
import shutil
import tempfile
import zipfile
import sys
import threading
import time
import tkinter as tk
import traceback
import urllib.request
import urllib.error

import pandas as pd
import numpy as np

from config import Config
from telemetry_engine import TelemetryEngine
from audio_engine import AudioEngine
from ai_brain import AIBrain
from race_analyzer import RaceAnalyzer
from track_knowledge import TrackKnowledgeBuilder
from driver_model import DriverProgressionEngine
from film_room_semantics import FilmRoomSemanticsBuilder
from film_room_controller import FilmRoomController
from racecraft_advisor import RacecraftAdvisor
from opponent_model import OpponentModelBuilder
from session_summary import WeekendEngineerSummaryBuilder
from rain_engine import RainIntelligenceBuilder
from gui import ValorGUI
from input_engine import PTTInputEngine
from valor_time_speech import lap_time_to_speech, lap_time_to_display, delta_to_speech, clean_spoken_time_text, normalize_time_text_for_speech, normalize_time_text_for_display

try:
    from valor_tutorial import ValorTutorial
except Exception:
    ValorTutorial = None

try:
    from device_identity import ValorDeviceIdentity
except Exception:
    ValorDeviceIdentity = None

try:
    from app_update_engine import AppUpdateEngine
except Exception:
    AppUpdateEngine = None

try:
    from valor_event_journal import ValorEventJournal
except Exception:
    ValorEventJournal = None

RADIO_FLAVOR_IMPORT_ERROR = None
try:
    from radio_flavor_engine import RadioFlavorEngine, FlavorCall
except Exception as _radio_flavor_import_error:
    RADIO_FLAVOR_IMPORT_ERROR = _radio_flavor_import_error
    RadioFlavorEngine = None
    FlavorCall = None

try:
    from oval_semantics import (
        build_oval_semantic_packet,
        compute_oval_segment_metrics,
        summarize_oval_packet_for_radio,
    )
except Exception:
    # Development/export builds sometimes carry the module with its versioned
    # filename. Prefer the production import above, but fall back safely so
    # Oval Mode cannot silently lose its semantic layer during local testing.
    try:
        from oval_semantics_v17_lingo_polish import (
            build_oval_semantic_packet,
            compute_oval_segment_metrics,
            summarize_oval_packet_for_radio,
        )
    except Exception:
        build_oval_semantic_packet = None
        compute_oval_segment_metrics = None
        summarize_oval_packet_for_radio = None

try:
    from overlay_engine import OverlayEngine
except Exception:
    OverlayEngine = None

try:
    from baseline_pack_engine import ValorBaselinePackEngine
except Exception:
    ValorBaselinePackEngine = None

try:
    from team_hub_engine import ValorTeamHubEngine
    from team_hub_controller import ValorTeamHubController
except Exception:
    ValorTeamHubEngine = None
    ValorTeamHubController = None


UPDATER_PATCH_BUILD = "U4_FINAL_2026_05_13_TEAM_HUB"

IRSDK_FLAG_BITS = {
    "checkered": 0x0001,
    "white": 0x0002,
    "green": 0x0004,
    "yellow": 0x0008,
    "red": 0x0010,
    "blue": 0x0020,
    "debris": 0x0040,
    "crossed": 0x0080,
    "yellow_waving": 0x0100,
    "one_to_green": 0x0200,
    "green_held": 0x0400,
    "ten_to_go": 0x0800,
    "five_to_go": 0x1000,
    "random_waving": 0x2000,
    "caution": 0x4000,
    "caution_waving": 0x8000,
    "black": 0x10000,
    "disqualify": 0x20000,
    "servicible": 0x40000,
    "furled": 0x80000,
    "repair": 0x100000,
    "dq_scoring_invalid": 0x200000,
}

IRSDK_FLAG_SPECS = {
    "checkered": {"label": "Checkered", "speech": "Checkered flag.", "color": "white", "priority": 0.55, "interrupt": True, "max_age_sec": 4.0, "dedupe": 8.0},
    "white": {"label": "White", "speech": "White flag.", "color": "white", "priority": 0.95, "interrupt": False, "max_age_sec": 3.0, "dedupe": 3.0},
    "green": {"label": "Green", "speech": "Green flag!", "color": "#33ff33", "priority": 0.7, "interrupt": True, "max_age_sec": 2.6, "dedupe": 3.0},
    "yellow": {"label": "Local Yellow", "speech": "Local yellow.", "color": "#ffff00", "priority": 0.45, "interrupt": True, "max_age_sec": 2.5, "dedupe": 2.5},
    "red": {"label": "Red", "speech": "Red flag. Stop with caution.", "color": "#ff3333", "priority": 0.25, "interrupt": True, "max_age_sec": 4.0, "dedupe": 6.0},
    "blue": {"label": "Blue", "speech": "Blue flag.", "color": "#55aaff", "priority": 0.95, "interrupt": False, "max_age_sec": 3.0, "dedupe": 4.0},
    "debris": {"label": "Debris", "speech": "Debris on track.", "color": "#ffaa00", "priority": 0.9, "interrupt": False, "max_age_sec": 3.5, "dedupe": 5.0},
    "crossed": {"label": "Crossed", "speech": "Crossed flags.", "color": "#cccccc", "priority": 1.0, "interrupt": False, "max_age_sec": 3.5, "dedupe": 5.0},
    "yellow_waving": {"label": "Waving Yellow", "speech": "Waving yellow.", "color": "#ffff00", "priority": 0.4, "interrupt": True, "max_age_sec": 2.5, "dedupe": 2.5},
    "one_to_green": {"label": "One To Green", "speech": "One to green.", "color": "#33ff99", "priority": 0.9, "interrupt": False, "max_age_sec": 4.0, "dedupe": 8.0},
    "green_held": {"label": "Green Held", "speech": "Green held.", "color": "#66ff66", "priority": 0.95, "interrupt": False, "max_age_sec": 3.5, "dedupe": 5.0},
    "ten_to_go": {"label": "Ten To Go", "speech": "Ten to go.", "color": "#cccccc", "priority": 1.0, "interrupt": False, "max_age_sec": 4.0, "dedupe": 20.0},
    "five_to_go": {"label": "Five To Go", "speech": "Five to go.", "color": "#cccccc", "priority": 1.0, "interrupt": False, "max_age_sec": 4.0, "dedupe": 20.0},
    "random_waving": {"label": "Waving Flags", "speech": "Waving flags.", "color": "#ffaa00", "priority": 1.0, "interrupt": False, "max_age_sec": 3.5, "dedupe": 6.0},
    "caution": {"label": "Caution", "speech": "Caution. Full course yellow.", "color": "#ffff00", "priority": 0.35, "interrupt": True, "max_age_sec": 3.0, "dedupe": 4.0},
    "caution_waving": {"label": "Caution Waving", "speech": "Caution. Full course yellow, waving.", "color": "#ffff00", "priority": 0.3, "interrupt": True, "max_age_sec": 3.0, "dedupe": 4.0},
    "black": {"label": "Black", "speech": "Black flag.", "color": "#bbbbbb", "priority": 0.3, "interrupt": True, "max_age_sec": 4.0, "dedupe": 6.0},
    "disqualify": {"label": "Disqualify", "speech": "Disqualified.", "color": "#ff5555", "priority": 0.2, "interrupt": True, "max_age_sec": 4.0, "dedupe": 8.0},
    "servicible": {"label": "Serviceable", "speech": "Black flag, serviceable.", "color": "#aaaaaa", "priority": 0.55, "interrupt": False, "max_age_sec": 4.0, "dedupe": 8.0},
    "furled": {"label": "Furled Black", "speech": "Furled black flag.", "color": "#aaaaaa", "priority": 0.45, "interrupt": True, "max_age_sec": 4.0, "dedupe": 8.0},
    "repair": {"label": "Repair", "speech": "Repair flag. Box for repairs.", "color": "#ff8800", "priority": 0.22, "interrupt": True, "max_age_sec": 4.0, "dedupe": 8.0},
    "dq_scoring_invalid": {"label": "Scoring Invalid", "speech": "Disqualified. Scoring invalid.", "color": "#ff4444", "priority": 0.18, "interrupt": True, "max_age_sec": 4.0, "dedupe": 8.0},
}

IRSDK_FLAG_ACTIVE_ORDER = [
    "checkered", "red", "disqualify", "dq_scoring_invalid", "repair", "black", "furled", "servicible",
    "caution_waving", "caution", "yellow_waving", "yellow", "green", "green_held", "one_to_green",
    "white", "blue", "debris", "crossed", "random_waving", "five_to_go", "ten_to_go",
]


class ValorController:
    def __init__(self, root):
        self.root = root
        try:
            Config.ensure_runtime_dirs()
        except Exception:
            pass

        self.telemetry = TelemetryEngine()
        self.analyzer = RaceAnalyzer()
        self.ai = None

        self.gui = ValorGUI(
            root=self.root,
            start_callback=self.start_system,
            stop_callback=self.stop_system,
            copy_keys_callback=self.copy_keys,
            map_click_callback=self._handle_ui_map_click,
            quick_action_callback=self._handle_ui_quick_action,
            suggested_question_callback=self._handle_ui_suggested_question
        )

        # Valor Tutorial is UI-only: first-run onboarding, permanent help center,
        # and section highlighting. It must not touch telemetry, PTT routing,
        # analyzer math, or overlay drawing.
        self.tutorial = None
        try:
            if ValorTutorial is not None and bool(getattr(Config, "TUTORIAL_ENABLED", True)):
                self.tutorial = ValorTutorial(
                    root=self.root,
                    gui=self.gui,
                    config=Config,
                    quick_action_callback=self._handle_ui_quick_action,
                )
        except Exception as _tutorial_error:
            self.tutorial = None
            try:
                self.gui.log_message(f"SYSTEM: Tutorial unavailable -> {type(_tutorial_error).__name__} {_tutorial_error}", "#ffaa00")
            except Exception:
                pass

        # Film Room voice/replay flow lives outside main.py. main remains the
        # switchboard: it passes active replay context into this controller only
        # when Film Room is active.
        self.film_room_controller = FilmRoomController()

        initial_audio_settings = self._read_local_audio_settings_payload()
        initial_tts_volume = self._read_local_tts_volume_value(default=getattr(Config, "TTS_VOLUME", 1.0))
        initial_mic_ref = initial_audio_settings.get("microphone_device") if isinstance(initial_audio_settings, dict) else None
        self.spoken_coaching_loop_enabled = bool(initial_audio_settings.get(
            "spoken_coaching_loop_enabled",
            getattr(Config, "COACHING_LOOP_SPOKEN_ENABLED_DEFAULT", True),
        )) if isinstance(initial_audio_settings, dict) else bool(getattr(Config, "COACHING_LOOP_SPOKEN_ENABLED_DEFAULT", True))
        self.audio = AudioEngine(
            tts_volume=initial_tts_volume,
            on_speak_start=lambda: self.gui.set_state("SPEAKING"),
            on_speak_end=lambda: self.gui.set_state("READY", is_speaking=self.audio.is_speaking),
            diag_callback=self._on_audio_diagnostic,
        )
        if initial_mic_ref:
            try:
                self.audio.set_microphone_device(initial_mic_ref)
            except Exception:
                pass
        self._apply_tts_volume(initial_tts_volume, persist=False, update_gui=True, source="startup")
        self._apply_spoken_coaching_loop_state(self.spoken_coaching_loop_enabled, persist=False, update_gui=True, source="startup")
        self._refresh_microphone_ui()

        # Pulse Coach: optional, lightweight braking-by-sound cues. This is
        # deliberately separate from TTS so beeps never block Kokoro/PTT audio.
        self.pulse_coach_enabled = bool(initial_audio_settings.get("pulse_coach_enabled", False)) if isinstance(initial_audio_settings, dict) else False
        self.pulse_coach_style = self._normalize_pulse_coach_style(initial_audio_settings.get("pulse_coach_style", "Clean") if isinstance(initial_audio_settings, dict) else "Clean")
        self.pulse_coach_volume = self._normalize_pulse_coach_volume(initial_audio_settings.get("pulse_coach_volume", "Normal") if isinstance(initial_audio_settings, dict) else "Normal")
        self._pulse_sound_cache = {}
        self._pulse_channel = None
        self._pulse_last_play_at = {}
        self._pulse_preview_last_at = 0.0
        self._pulse_play_lock = threading.RLock()
        self._pulse_coach_state = self._new_pulse_coach_runtime_state()
        self._apply_pulse_coach_settings(
            enabled=self.pulse_coach_enabled,
            style=self.pulse_coach_style,
            volume=self.pulse_coach_volume,
            persist=False,
            update_gui=True,
            source="startup",
        )

        # Event-based personality layer. This is deterministic and isolated: it
        # receives already-known facts and returns optional short flavor lines.
        self.radio_flavor = RadioFlavorEngine(Config) if RadioFlavorEngine is not None else None
        try:
            if self.radio_flavor is not None and bool(getattr(Config, "RADIO_FLAVOR_ENABLED", True)):
                self.gui.log_message("SYSTEM: Radio Flavor active.", "#66ddff")
            elif RADIO_FLAVOR_IMPORT_ERROR is not None:
                self.gui.log_message(f"SYSTEM: Radio Flavor unavailable -> {type(RADIO_FLAVOR_IMPORT_ERROR).__name__} {RADIO_FLAVOR_IMPORT_ERROR}", "#ffaa00")
            else:
                self.gui.log_message("SYSTEM: Radio Flavor disabled.", "#888888")
        except Exception:
            pass

        # Radio flavor bridge memory lives in main because main owns event timing.
        # The flavor engine still owns line choice/cooldowns and never reads telemetry.
        self._flavor_event_state = {}
        self._last_race_result_for_film = None

        # PASS O1: lightweight external overlay. The overlay never reads iRacing
        # directly; it only mirrors Valor's already-built radio call text.
        self.overlay = None
        self._audio_speak_original = None
        self._overlay_layout_existed_on_start = False
        try:
            self._overlay_layout_existed_on_start = os.path.exists(Config.runtime_path("valor_overlay_layout.json"))
        except Exception:
            self._overlay_layout_existed_on_start = False
        try:
            if OverlayEngine is not None and bool(getattr(Config, "OVERLAY_ENABLED", True)):
                self.overlay = OverlayEngine(root=self.root, config=Config)
        except Exception:
            self.overlay = None
        self._apply_fresh_install_overlay_defaults()
        self._sync_overlay_profile_to_gui()
        self._install_overlay_audio_tap()
        self._last_overlay_delta_update = 0.0
        self._last_overlay_map_update = 0.0
        self._last_overlay_coach_update = 0.0
        self._last_overlay_radar_update = 0.0
        self._last_overlay_aura_update = 0.0
        # O12/O13: latch the brake-coach turn so close corners do not steal the overlay
        # before the driver is at least halfway through the current turn exit.
        self._overlay_coach_latched_turn_key = None
        self._overlay_coach_latched_at = 0.0
        self._overlay_map_cache_key = None
        self._overlay_map_geometry_cache = []
        self._overlay_map_car_cache = []
        self._last_overlay_car_cache_refresh = 0.0
        self._overlay_radar_gap_history = {}
        self._last_overlay_radar_packet = {}
        self._last_overlay_coach_packet = {}
        self._last_overlay_aura_packet = {}
        # Aura baseline steering cache: built from the loaded baseline CSV/dataframe
        # so the purple steering trace is a live sampled reference every tick,
        # not a best-effort dataframe lookup inside the draw loop.
        self._aura_baseline_steering_cache = None
        self._aura_baseline_steering_cache_key = ""
        self._aura_baseline_steering_cache_logged_key = ""
        # Race Board / Battle Board field model cache. The overlay still never
        # reads the SDK directly; main builds a compact field packet from the
        # same telemetry/racecraft arrays already used by radar.
        self._last_overlay_field_update = 0.0
        self._overlay_field_gap_history = {}

        # Main Tk UI refresh governor. Telemetry/coaching/overlay packet building
        # can keep running fast, but the large dashboard/map/Film Room widgets do
        # not need to be reflowed every passive-loop tick.
        self._last_main_gui_snapshot_refresh = 0.0
        self._last_main_gui_interaction_refresh = 0.0
        self._last_ui_stability_debug_log = 0.0
        # O38: timing-board stale-row and standings V-column memory. These are
        # packet-side only; the overlay still never reads the SDK directly.
        self._overlay_field_seen_rows = {}
        self._overlay_field_seen_session_key = None
        self._overlay_field_pair_gap_history = {}
        # Opponent Model 2.0: session-local field/turn intelligence.
        # The overlay field packet is also a perfect all-cars source for PTT,
        # flavor calls, and future Valor Aura. Keep this independent of whether
        # the visual overlay window is open.
        self._last_overlay_field_packet = {}
        self._opponent_turn_timing_memory = {
            "session_key": "",
            "prev": {},
            "active": {},
            "samples": {},
        }
        self.last_opponent_turn_packet = "{}"
        self.last_opponent_model_packet = "{}"
        self._last_opponent_model_update = 0.0
        # O14: true delta trace state. Data Manager still owns baseline truth;
        # Valor only consumes the already-loaded baseline and completed lap traces.
        self._baseline_delta_trace_key = None
        self._baseline_delta_trace = []
        self._delta_trace_store = None
        self._delta_trace_store_loaded = False

        # Wheel/controller PTT replaces continuous global keyboard polling.
        self.ptt_input = None
        self._ptt_bind_in_progress = False
        self._last_ptt_status_text = ""

        self.data_lock = threading.RLock()
        self.is_running = False
        self.session_context_ready = False
        self.in_film_room_state = False
        self.in_team_hub_state = False
        self.current_car_name = "--"

        # Course mode architecture (Pass 1 only). Road remains the safe default;
        # oval physics/semantics are intentionally isolated to later passes.
        self.selected_course_mode = str(getattr(Config, "DEFAULT_COURSE_MODE", "Auto") or "Auto").strip().title()
        if self.selected_course_mode not in {"Auto", "Road", "Oval"}:
            self.selected_course_mode = "Auto"
        self.detected_course_mode = "Unknown"
        self.detected_course_mode_confidence = 0.0
        self.detected_course_mode_reason = "startup"
        self.effective_course_mode = "Road"
        self._last_course_mode_log_key = ""
        self._last_course_mode_log_time = 0.0
        # Oval Pass 4: PTT/AI routing context. In Road mode these fields stay
        # inert and are never injected into road packets.
        self.last_oval_semantic_packet = None
        self.last_oval_context_text = ""
        self._last_oval_context_log_key = ""
        self._last_oval_context_log_time = 0.0

        # Registries
        self.driver_profile = {}
        self.baselines = {}
        self.corner_maps = {}
        self.turn_profiles = {}
        self.combo_meta = {}
        self.driver_classes = {}
        self.track_geometries = {}

        # State Variables
        self.current_track_key = "unknown"
        self.current_combo_key = "unknown"
        self.human_track_name = "the track"
        self.optimal_lap_time_str = "Unavailable"
        self.session_type = "Practice"
        self.last_session_num = -1

        self.last_lap_num = -1
        self.last_lap_completed_count = -1
        self.last_lap_dist_pct = 0.0
        self.current_lap_data = []
        self.lap_memory = []
        self.session_lap_archive = []

        self.school_focus = None
        self.lap_triggers = {}
        self.lap_incident_events = []
        self.lap_is_valid = True
        self.last_turn_analysis = {}
        self.last_live_turn_feedback = None

        self.live_focus_checkpoint_fired = False
        self.live_focus_lap_number = -1
        self.live_focus_turn_name = None

        # Racecraft & Incident state
        self.traffic_grade = "Clear"
        self.last_incident_count = 0
        self.last_flags = 0
        self.last_f2_time = -1.0
        self.last_b2_time = -1.0
        self.last_attack_call_time = 0.0
        self.last_defend_call_time = 0.0
        # PASS 4D: preserve original racecraft logic, but prevent attack/defend chatter from repeating more than once per lap.
        self.last_racecraft_auto_call_lap = -999
        # PASS 4F: wall-clock timestamp of the last completed lap. Used to keep
        # automatic racecraft from stepping on lap-summary/coaching audio without
        # muting valid battle calls at tracks where the final sector is a real
        # attack/defend zone.
        self.last_lap_completed_wall_time = 0.0
        self.car_ahead_name = "Clear"
        self.car_behind_name = "Clear"
        self.car_ahead_class = "Unknown"
        self.car_behind_class = "Unknown"
        self.gap_trend_ahead = "Unknown"
        self.gap_trend_behind = "Unknown"
        self.gap_delta_ahead_last_lap = 0.0
        self.gap_delta_behind_last_lap = 0.0
        self.last_ahead_context = {}
        self.last_behind_context = {}
        self.player_class_label = "Unknown"
        self.prev_lap_f2_time = -1.0
        self.prev_lap_b2_time = -1.0
        self.last_spotter_state = 1
        self.last_spotter_call_time = 0.0
        self.last_incident_call_time = 0.0
        self.last_overtake_call_time = 0.0
        self.last_lostpos_call_time = 0.0
        self.pending_position = -1
        self.position_stable_time = 0.0
        self.last_pit_exit_time = 0.0
        self.was_on_pit_road = True
        self.last_speed = 0.0
        self.raw_position = 0
        self.last_confirmed_position = 0
        self.session_start_position = None
        self.race_finished = False
        self.checkered_seen = False
        self.checkered_seen_time = 0.0
        self.checkered_reference_lap = -1
        self.awaiting_player_finish_call = False
        self.finish_announcement_done = False
        # True when checkered is raised at/just after the player's line crossing.
        # iRacing can publish the flag in the same tick as LapCompleted changes,
        # so the normal "wait for a future crossing" path would never fire.
        self.finish_crossing_seen_after_checkered = False
        self.pre_race_formation_called = False
        self.pre_race_grid_ready_called = False
        self.green_seen = False

        self.last_crossing_session_time = None
        self.out_lap_start_lap = None
        self.out_lap_start_completed_laps = None
        # Display lap offset keeps practice/qualifying drive-outs honest:
        # the out lap is suppressed, and the first full timed lap after it
        # becomes Valor Lap 1 even if iRacing's completed-lap counter includes
        # the drive-out. Race grid launches leave this at zero.
        self.analysis_lap_number_offset = 0
        self.out_lap_active = False
        self.skip_next_lap_analysis = False
        self.reset_pending = False

        self.pit_strategy_snapshot = {}
        self.last_fuel_level = None
        self.current_stint_start_lap = None
        self.current_stint_start_fuel = None
        self.fuel_per_lap_avg = 0.0
        self.estimated_tire_age_laps = 0
        self.session_time_remain = 0.0
        self.spotter_pending_state = 1
        self.spotter_debounce_timer = 0.0
        self.baseline_fact_sheet = "No verified baseline data loaded."
        self.track_knowledge_packet = "No verified track knowledge packet available."
        self.progression_packet = "No verified progression packet available."
        self.weekend_engineer_packet = "No verified weekend engineer packet available."
        self.current_weather_summary = ""
        self.current_rain_packet = ""
        self.previous_rain_packet = ""
        self.last_film_room_payload = {}
        self.last_replay_df = None
        self.last_focused_turn = None
        self.last_film_room_packet = None
        self.last_film_room_target_car_idx = None
        self.current_lap_incident_markers = []
        self.player_incident_memory = []
        self.review_requires_fresh_lap = False
        self.review_reference_lap = -1
        self.prev_film_room_state = False
        self.pre_race_rundown_called = False
        self.last_target_turn_name = None
        self.same_target_turn_count = 0
        self.manual_live_screen_override = False
        self.checkered_seen_lap_pct = 0.0
        self._deferred_lap_info = None   # holds lap data waiting for LapLastLapTime to settle
        self._last_film_room_refresh = 0.0  # wall time of last film room payload build
        self._last_film_room_ui_refresh = 0.0
        self._last_film_room_build_key = None
        self._last_replay_pct = None
        self._last_current_lap_time = None
        self._last_current_lap_session_time = None
        self._last_replay_pct = None

        # Product / account bootstrap state
        self.bootstrap_payload = {}
        self.remote_config = {}
        self.device_info = {}
        self.entitlements = {
            "planName": "Unknown",
            "planCode": "",
            "automationEnabled": False,
            "pttEnabled": False,
            "filmRoomEnabled": False,
            "alphaTester": False,
            "status": "inactive",
        }
        self.release_info = {}
        self.data_release_info = {}
        self._data_update_in_progress = False
        self.bootstrap_ok = False

        # App updater is product/account-layer only. It is deliberately separate
        # from DataReleases and the baseline/data updater.
        self.app_update_status = {}
        self._app_update_in_progress = False
        self._app_update_engine = None
        try:
            if AppUpdateEngine is not None and bool(getattr(Config, "APP_UPDATE_ENABLED", True)):
                self._app_update_engine = AppUpdateEngine(Config)
        except Exception:
            self._app_update_engine = None

        self.device_identity = None
        try:
            if ValorDeviceIdentity is not None and bool(getattr(Config, "DEVICE_ID_ENABLED", True)):
                self.device_identity = ValorDeviceIdentity(Config)
        except Exception:
            self.device_identity = None

        # Race Ready Check state. This is a local setup/readiness panel only; it
        # deliberately does not depend on iRacing being open or a baseline being
        # loaded for the current combo.
        self.registry_file_status = {}
        self._race_ready_refresh_job = None

        self._radio_diag_lock = threading.RLock()
        self._radio_diag = {}
        self._tactical_audio_debug_times = {}
        self.progression_session_finalized = False
        self._progression_store_ready_logged = False
        # Progression lifecycle guards. These prevent duplicate saves while still
        # allowing short Practice/Qual/Race state changes to become real memory.
        self._finalized_progression_session_keys = set()
        self.current_session_identity_key = None
        # Temporarily set while finalizing a session from a saved last-known
        # live context. This lets progression memory keys include the true
        # iRacing event identity even after live-facing fields have been
        # cleared during a transition.
        self._progression_finalize_context = None

        # Session lifecycle hardening. These flags keep disconnects,
        # no-session periods, and combo/session changes from spamming errors
        # or carrying stale live state into a new run.
        self.connection_state = "offline"
        self._sim_wait_logged = False
        self._last_no_session_log_time = 0.0
        # Cold-start no-iRacing guard: when Valor is armed before the sim exists,
        # apply the waiting-state visual clear once and then poll quietly. Repeating
        # a hard overlay/map clear every passive-loop tick can hit Tk before a live
        # session has ever initialized.
        self._waiting_for_iracing_visuals_applied = False
        self._waiting_for_iracing_visuals_reason = ""
        self._waiting_for_iracing_visuals_at = 0.0
        self._last_session_ready_log_time = 0.0
        self._last_seen_session_signature = None
        # Private lifecycle memory. This is deliberately separate from
        # current_track_key/current_combo_key because those are live-facing and
        # must be blanked during transition standby.
        self._last_known_live_context = None
        self._transition_started_at = 0.0
        self._transition_visual_cleared = False
        self._hard_disconnect_finalized = False
        self._pending_reconnect_signature = None
        self._pending_reconnect_signature_key = ""
        self._pending_reconnect_first_seen_at = 0.0
        self._pending_reconnect_poll_count = 0
        self._last_lifecycle_log_times = {}
        self._lifecycle_last_applied_key = ""
        self._lifecycle_last_applied_at = 0.0
        self._last_passive_error_signature = None
        self._last_passive_error_time = 0.0
        # Session-change SDK refresh guard. iRacing can briefly keep old
        # WeekendInfo/DriverInfo alive while PlayerCarIdx/session variables have
        # already changed. One controlled SDK refresh prevents Valor from
        # classifying a new event with the previous track/car identity.
        self._last_sdk_identity_refresh_at = 0.0
        self._last_sdk_identity_refresh_key = ""
        # Live-session clock guard: catches the iRacing transition case where
        # WeekendInfo/DriverInfo stays stale but live timing has clearly reset.
        self._last_live_clock_snapshot = None
        self._last_live_clock_transition_key = ""
        self._last_live_clock_transition_at = 0.0

        self.driver_model = DriverProgressionEngine(Config.runtime_path("valor_progression.json"))

        # Team Hub / Baseline Packs: local-first, cloud-capable shared reference layer.
        # These engines are isolated from live coaching until a driver explicitly
        # chooses a Team Drive reference.
        self.baseline_pack_engine = None
        self.team_hub_engine = None
        self.team_hub_controller = None
        self.active_reference = {
            "source": "valor_official",
            "baseline_id": "valor_official",
            "display_name": "Valor Official Baseline",
            "driver_name": "Valor",
            "team_name": "",
            "lap_time_seconds": None,
            "combo_key": "",
            "file_path": "",
        }
        self._last_candidate_baseline_key = ""
        self.team_context_packet = "{}"
        self._team_hub_lap_sync_active = False
        self._last_team_hub_lap_sync_key = ""
        try:
            if ValorBaselinePackEngine is not None and bool(getattr(Config, "TEAM_HUB_ENABLED", True)):
                self.baseline_pack_engine = ValorBaselinePackEngine(Config)
            if ValorTeamHubEngine is not None and ValorTeamHubController is not None and bool(getattr(Config, "TEAM_HUB_ENABLED", True)):
                self.team_hub_engine = ValorTeamHubEngine(Config)
                self.team_hub_controller = ValorTeamHubController(self, self.team_hub_engine, self.baseline_pack_engine)
        except Exception as _team_hub_error:
            self.baseline_pack_engine = self.baseline_pack_engine if 'self' in locals() else None
            self.team_hub_engine = None
            self.team_hub_controller = None
            try:
                self.gui.log_message(f"SYSTEM: Team Hub unavailable -> {type(_team_hub_error).__name__} {_team_hub_error}", "#ffaa00")
            except Exception:
                pass

        self.event_journal = None
        try:
            if ValorEventJournal is not None and bool(getattr(Config, "EVENT_JOURNAL_ENABLED", True)):
                self.event_journal = ValorEventJournal(Config)
                self._ensure_event_journal_session(reason="startup")
                self.gui.log_message("SYSTEM: Event Journal active.", "#8899ff")
        except Exception as _event_journal_error:
            self.event_journal = None
            try:
                self.gui.log_message(f"SYSTEM: Event Journal unavailable -> {type(_event_journal_error).__name__} {_event_journal_error}", "#ffaa00")
            except Exception:
                pass
        self.load_registries()
        try:
            self._update_team_hub_ui(reason="startup")
        except Exception:
            pass
        self.gui.set_status_ribbon(session="--", track="--", car="--", baseline="Missing", sdk="Offline", mic="Armed" if self.audio.mic_available else "Unavailable", voice=self.gui.get_selected_voice())
        self._load_local_access_state()
        self._refresh_course_mode_state(reason="startup", force=True)
        self._refresh_race_ready_check(reason="startup")
        try:
            delay_ms = int(getattr(Config, "TUTORIAL_FIRST_RUN_DELAY_MS", 950) or 950)
            self.root.after(max(250, delay_ms), self._maybe_launch_tutorial_first_run)
        except Exception:
            pass

    # ---------- Team Hub / Baseline Pack helpers ----------
    def _team_hub_modules_ready(self):
        return bool(getattr(self, "team_hub_controller", None) is not None and getattr(self, "baseline_pack_engine", None) is not None and getattr(self, "team_hub_engine", None) is not None)

    def _team_hub_entitled(self):
        """True only after bootstrap confirms this access key includes Team Hub.

        Team Hub should not run in the background for Film Room / PTT / Automation
        plans that do not include the team entitlement.  We intentionally use the
        account entitlement as the gate, not the local module presence.
        """
        try:
            ent = self.entitlements if isinstance(getattr(self, "entitlements", None), dict) else {}
            if bool(ent.get("teamEnabled") or ent.get("teamHubEnabled") or ent.get("team_hub_enabled")):
                return True
            plan_code = str(ent.get("planCode") or ent.get("plan_code") or "").strip().lower()
            plan_name = str(ent.get("planName") or ent.get("plan_name") or "").strip().lower()
            if plan_code.startswith("team_hub") or "team hub" in plan_name:
                return True
        except Exception:
            pass
        return False

    def _team_hub_available(self):
        return bool(self._team_hub_modules_ready() and self._team_hub_entitled())

    def _team_hub_ready_for_background_sync(self):
        try:
            if not self._team_hub_available():
                return False
            engine = getattr(self, "team_hub_engine", None)
            store = getattr(engine, "store", {}) or {}
            sync = store.get("sync") if isinstance(store.get("sync"), dict) else {}
            return bool(sync.get("joined") and store.get("current_team_id") and store.get("current_track_session_id"))
        except Exception:
            return False

    def _team_hub_ui_after(self, reason="refresh"):
        try:
            root = getattr(self, "root", None)
            if root is not None:
                root.after(0, lambda: self._update_team_hub_ui(reason=reason))
                return True
        except Exception:
            pass
        try:
            self._update_team_hub_ui(reason=reason)
            return True
        except Exception:
            return False

    def _team_hub_log_after(self, text, color="#22d3ee"):
        try:
            root = getattr(self, "root", None)
            gui = getattr(self, "gui", None)
            if root is not None and gui is not None:
                root.after(0, lambda: gui.log_message(str(text), color))
                return True
        except Exception:
            pass
        try:
            self.gui.log_message(str(text), color)
            return True
        except Exception:
            return False

    def _team_driver_name(self):
        try:
            getter = getattr(getattr(self, "gui", None), "get_team_hub_inputs", None)
            if callable(getter):
                data = getter() or {}
                name = str(data.get("driver_name") or "").strip()
                if name and name.lower() != "driver":
                    return name
        except Exception:
            pass
        try:
            name = self.gui.driver_name.get() if hasattr(self.gui, "driver_name") else ""
            return str(name or "Driver").strip() or "Driver"
        except Exception:
            return "Driver"

    def _team_context(self):
        try:
            if getattr(self, "team_hub_controller", None) is not None:
                ctx = self.team_hub_controller.context()
                self.team_context_packet = json.dumps(ctx, default=str)
                return ctx
        except Exception:
            pass
        return {}

    def _update_team_hub_ui(self, reason="refresh"):
        try:
            ctx = self._team_context()
            updater = getattr(getattr(self, "gui", None), "update_team_hub_ui", None)
            if callable(updater):
                updater(ctx)
            return ctx
        except Exception:
            return {}


    def _maybe_ensure_team_combo_session(self, reason="combo_ready"):
        """Make Team Hub sessions follow the active iRacing combo.

        After the team is verified, Valor keeps the active Track Session tied to
        the current track+car combo. If the combo has no session yet, Wix creates
        a rolling session for it; locked sessions are preserved by the backend.
        """
        try:
            if not self._team_hub_available():
                return False
            engine = getattr(self, "team_hub_engine", None)
            if engine is None or not hasattr(engine, "ensure_combo_session"):
                return False
            store = getattr(engine, "store", {}) or {}
            sync = store.get("sync") if isinstance(store.get("sync"), dict) else {}
            if not bool(sync.get("joined")):
                return False
            combo_key = str(getattr(self, "current_combo_key", "") or "").strip()
            track_key = str(getattr(self, "current_track_key", "") or "").strip()
            raw_car_name = str(getattr(self, "current_car_name", "") or "").strip()
            bad = {"", "unknown", "waiting", "--", "none"}
            car_name = "" if raw_car_name.lower() in bad else raw_car_name
            car_key = car_name
            if not car_key and combo_key.lower() not in bad:
                car_key = combo_key
            if combo_key.lower() in bad and (track_key.lower() in bad or car_key.lower() in bad):
                return False
            result = engine.ensure_combo_session(
                track_key=track_key,
                car_key=car_key,
                combo_key=combo_key,
                track_name=str(getattr(self, "human_track_name", "") or track_key),
                car_name=car_name,
                goal="",
            )
            if result.get("ok"):
                self._team_hub_log_after(f"TEAM HUB: Combo session ready for {self.human_track_name} / {self.current_car_name}.", "#22d3ee")
                self._team_hub_ui_after(reason=f"combo_session_{reason}")
                return True
            return False
        except Exception as e:
            self._team_hub_log_after(f"TEAM HUB: Combo session check skipped: {type(e).__name__} {e}", "#ffaa00")
            return False

    def _is_team_hub_question(self, text):
        t = f" {str(text or '').lower()} "
        if not t.strip():
            return False
        terms = [
            "team hub", "team baseline", "teammate", "team optimal", "team reference",
            "team session", "track session", "what baseline", "which baseline", "what reference",
            "driving against", "use carlos", "use daniel", "compare me to", "who is fastest",
            "who is quickest", "who is cleanest", "fewest incidents", "most consistent",
            "team weakness", "team losing", "team homework", "generate my report", "print my comparison",
            "track map war", "sector war", "pace box", "tow control", "race ready",
            "license ready", "5 lap", "five lap", "team badge", "badges",
            "who is on track", "team on track", "live awareness",
        ]
        return any(term in t for term in terms)

    def _answer_team_hub_ptt(self, driver_text):
        try:
            if not self._team_hub_available():
                return None
            answer = self.team_hub_controller.answer_ptt(driver_text)
            return answer
        except Exception as e:
            return f"Team Hub could not answer that safely: {type(e).__name__}."

    def _official_reference_label(self):
        try:
            return f"Valor Official Baseline — {self.optimal_lap_time_str}" if getattr(self, "optimal_lap_time_str", "Unavailable") != "Unavailable" else "Valor Official Baseline"
        except Exception:
            return "Valor Official Baseline"

    def _restore_valor_official_reference(self):
        try:
            self.active_reference = {
                "source": "valor_official",
                "baseline_id": "valor_official",
                "display_name": self._official_reference_label(),
                "driver_name": "Valor",
                "team_name": "",
                "lap_time_seconds": None,
                "combo_key": getattr(self, "current_combo_key", ""),
                "file_path": "",
            }
            # Re-load the current official baseline through the normal session path.
            self.session_context_ready = False
            self.check_track_and_baseline()
            self._update_team_hub_ui(reason="restore_valor_reference")
            try:
                self.gui.log_message("TEAM HUB: Driving reference restored to Valor Official Baseline.", "#22d3ee")
            except Exception:
                pass
            return True, "Driving reference restored to Valor Official Baseline."
        except Exception as e:
            return False, f"Could not restore Valor Official Baseline: {e}"

    def _apply_team_reference_baseline(self, baseline):
        if not isinstance(baseline, dict):
            return False, "Team baseline missing."
        engine = getattr(self, "baseline_pack_engine", None)
        if engine is None:
            return False, "Baseline Pack engine unavailable."
        path = str(baseline.get("file_path") or baseline.get("path") or "").strip()
        if not path or not os.path.exists(path):
            try:
                bid = str(baseline.get("baseline_id") or baseline.get("baselineId") or baseline.get("pack_id") or baseline.get("packId") or baseline.get("cloud_id") or "").strip()
                team_engine = getattr(self, "team_hub_engine", None)
                if bid and team_engine is not None and hasattr(team_engine, "ensure_baseline_file"):
                    downloaded = team_engine.ensure_baseline_file(bid)
                    if downloaded.get("ok"):
                        baseline = downloaded.get("baseline") or baseline
                        path = str(downloaded.get("path") or baseline.get("file_path") or "").strip()
                    else:
                        return False, f"Team baseline could not download: {downloaded.get('error') or downloaded}"
            except Exception as e:
                return False, f"Team baseline download failed: {type(e).__name__}: {e}"
        if not path or not os.path.exists(path):
            return False, "Team baseline file is missing locally. Sync or import it first."
        loaded = engine.load_pack(path)
        if not loaded.get("ok"):
            return False, loaded.get("error", "Could not load Team Baseline Pack.")
        manifest = loaded.get("manifest") or {}
        combo_key = str(manifest.get("combo_key") or "")
        if getattr(self, "current_combo_key", "") and combo_key and combo_key != getattr(self, "current_combo_key", ""):
            return False, f"Combo mismatch. Pack is {combo_key}; current combo is {self.current_combo_key}."
        df = loaded.get("trace_df")
        turns = loaded.get("turn_profiles") or []
        if not turns:
            turns = list(getattr(self.analyzer, "active_turn_profiles", []) or [])
        track_length_m = None
        try:
            track_length_m = float(manifest.get("track_length_m") or getattr(self.analyzer, "track_length_m", 5000.0) or 5000.0)
        except Exception:
            track_length_m = 5000.0
        try:
            lap_sec = float(manifest.get("lap_time_seconds") or 0.0)
        except Exception:
            lap_sec = 0.0
        if df is None or getattr(df, "empty", True):
            return False, "Team baseline trace is empty."
        try:
            if lap_sec > 1.0 and "baseline_elapsed_seconds" not in df.columns:
                n = max(1, len(df))
                df = df.copy()
                df["baseline_elapsed_seconds"] = np.linspace(0.0, float(lap_sec), num=n, endpoint=False, dtype=float)
        except Exception:
            pass
        self.analyzer.set_context(df, [dict(t) for t in turns if isinstance(t, dict)], track_length_m)
        try:
            self._rebuild_aura_baseline_steering_cache(df, "team_baseline_pack")
        except Exception:
            pass
        if lap_sec > 1.0:
            self.optimal_lap_time_str = f"{int(lap_sec // 60)}:{round(lap_sec % 60, 3):06.3f}"
        self.active_reference = {
            "source": "team_baseline",
            "baseline_id": str(baseline.get("baseline_id") or manifest.get("pack_id") or ""),
            "display_name": f"{manifest.get('driver_name') or baseline.get('driver_name') or 'Team'} Baseline",
            "driver_name": manifest.get("driver_name") or baseline.get("driver_name") or "Team",
            "team_name": manifest.get("team_name") or baseline.get("team_name") or "",
            "lap_time_seconds": lap_sec if lap_sec > 1.0 else None,
            "combo_key": combo_key,
            "file_path": path,
            "quality_state": manifest.get("quality_state") or baseline.get("quality_state"),
            "quality_score": manifest.get("quality_score") or baseline.get("quality_score"),
        }
        self._generate_baseline_fact_sheet()
        self._generate_track_knowledge_packet()
        self._update_team_hub_ui(reason="reference_applied")
        try:
            self.gui.update_track_session({
                "track_name": self.human_track_name,
                "car_name": self.current_car_name,
                "session_name": self.session_type,
                "baseline": self.active_reference.get("display_name") or "Team Baseline",
                "target_pace": self._estimate_target_band(self.optimal_lap_time_str).title() if self._estimate_target_band(self.optimal_lap_time_str) else "--",
            })
            self.gui.log_message(f"TEAM HUB: Driving against {self.active_reference.get('display_name')} ({self.optimal_lap_time_str}).", "#22d3ee")
        except Exception:
            pass
        return True, f"Driving against {self.active_reference.get('display_name')} at {self.optimal_lap_time_str}."

    def _maybe_reapply_team_reference_after_session_load(self):
        try:
            ref = getattr(self, "active_reference", {}) or {}
            if ref.get("source") != "team_baseline" or not ref.get("file_path"):
                return False
            ok, msg = self._apply_team_reference_baseline(ref)
            if ok:
                try:
                    self.gui.log_message("TEAM HUB: Re-applied selected Team Drive reference after session load.", "#22d3ee")
                except Exception:
                    pass
            return bool(ok)
        except Exception:
            return False

    def _maybe_capture_candidate_baseline(self, lap_record, ui_update=True):
        try:
            if not bool(getattr(Config, "TEAM_HUB_AUTO_SAVE_CANDIDATES", True)):
                return False
            if not self._team_hub_ready_for_background_sync() or not isinstance(lap_record, dict):
                return False
            if not bool(lap_record.get("lap_valid", False)):
                return False
            if (lap_record.get("incidents") or []) or (lap_record.get("incident_markers") or []):
                return False
            lap_sec = self._safe_scalar_float(lap_record.get("lap_time_seconds", 0.0), 0.0)
            if lap_sec <= 1.0:
                return False
            lap_df = lap_record.get("lap_df")
            if lap_df is None or not hasattr(lap_df, "columns") or len(lap_df) < int(getattr(Config, "TEAM_HUB_MIN_BASELINE_SAMPLES", 240) or 240):
                return False
            key = f"{lap_record.get('session_uid')}:{lap_record.get('lap')}:{lap_sec:.3f}"
            if key == getattr(self, "_last_candidate_baseline_key", ""):
                return False
            self._last_candidate_baseline_key = key
            lap_record = dict(lap_record)
            lap_record.setdefault("track_name", getattr(self, "human_track_name", ""))
            lap_record.setdefault("car_name", getattr(self, "current_car_name", ""))
            lap_record.setdefault("car_key", getattr(self, "current_car_name", ""))
            result = self.baseline_pack_engine.build_pack_from_lap_record(
                lap_record,
                driver_name=self._team_driver_name(),
                team_name=str((self._team_context() or {}).get("team_name") or getattr(Config, "TEAM_HUB_DEFAULT_TEAM_NAME", "Local Valor Team") or "Local Valor Team"),
                source="candidate",
            )
            if not result.get("ok"):
                if ui_update:
                    self._team_hub_log_after(f"TEAM HUB: Candidate baseline not saved -> {result.get('error')}", "#ffaa00")
                return False
            manifest = result.get("manifest") or {}
            quality = result.get("quality") or {}
            if quality.get("state") == "REJECTED":
                if ui_update:
                    self._team_hub_log_after(f"TEAM HUB: Candidate baseline rejected -> {', '.join(quality.get('errors') or [])}", "#ffaa00")
                return False
            try:
                try:
                    self._maybe_ensure_team_combo_session(reason="candidate_baseline")
                except Exception:
                    pass
                add_result = self.team_hub_controller.add_pack_to_current_session(manifest, result.get("path"), active=True)
                if add_result.get("ok"):
                    if ui_update:
                        self._team_hub_log_after(f"TEAM HUB: Candidate Baseline saved — {manifest.get('driver_name')} {manifest.get('lap_time_display')} ({quality.get('state')}).", "#22d3ee")
                        self._team_hub_ui_after(reason="candidate_saved")
            except Exception:
                pass
            return True
        except Exception as e:
            if ui_update:
                self._team_hub_log_after(f"TEAM HUB: Candidate baseline capture failed -> {type(e).__name__} {e}", "#ffaa00")
            return False

    def _record_team_run_from_lap(self, lap_record, ui_update=True):
        try:
            if not self._team_hub_ready_for_background_sync() or not isinstance(lap_record, dict):
                return False
            all_turns = lap_record.get("all_turns") or {}
            weak_turns = []
            if isinstance(all_turns, dict):
                for turn, row in all_turns.items():
                    if isinstance(row, dict):
                        loss = self._safe_scalar_float(row.get("time_loss_seconds", 0.0), 0.0)
                        if loss > 0.02:
                            weak_turns.append({"turn": turn, "avg_loss": round(loss, 3), "root_cause": row.get("root_cause_stage"), "visible_stage": row.get("visible_loss_stage")})
            weak_turns.sort(key=lambda r: -float(r.get("avg_loss") or 0.0))
            lap_sec = self._safe_scalar_float(lap_record.get("lap_time_seconds", 0.0), 0.0)
            # Guard Team Hub against partial/pit/transition rows. A 6-second
            # "lap" can happen during session transitions or bad lap capture; it
            # should never become a PB, Pace Box lap, or driver-card best.
            if not lap_sec or lap_sec < 10.0:
                return False
            lap_valid = bool(lap_record.get("lap_valid"))
            run = {
                "driver_name": self._team_driver_name(),
                "combo_key": lap_record.get("combo_key"),
                "track_key": lap_record.get("track_key"),
                "session_uid": lap_record.get("session_uid"),
                "lap": lap_record.get("lap"),
                "lap_valid": lap_valid,
                "best_lap_seconds": lap_sec,
                "clean_avg_seconds": lap_sec if lap_valid else None,
                "incidents": len(lap_record.get("incidents") or []) + len(lap_record.get("incident_markers") or []),
                "weak_turns": weak_turns[:5],
                "created_at": time.time(),
            }
            try:
                self.team_hub_engine.ensure_combo_session(
                    track_key=lap_record.get("track_key") or getattr(self, "current_track_key", ""),
                    car_key=getattr(self, "current_car_name", ""),
                    combo_key=lap_record.get("combo_key") or getattr(self, "current_combo_key", ""),
                    track_name=getattr(self, "human_track_name", ""),
                    car_name=getattr(self, "current_car_name", ""),
                )
            except Exception:
                pass
            self.team_hub_engine.record_run(run)
            if ui_update:
                self._team_hub_ui_after(reason="team_run_recorded")
            return True
        except Exception:
            return False

    def _queue_team_hub_lap_sync(self, lap_record):
        """Run Team Hub lap upload/candidate capture after the live lap call.

        This keeps the coaching loop responsive at the line.  Cloud upload, PB/last-four
        baseline rotation, and team UI refresh happen in a background worker and then
        refresh the UI once when finished.
        """
        try:
            if not self._team_hub_ready_for_background_sync() or not isinstance(lap_record, dict):
                return False
            lap_sec = self._safe_scalar_float(lap_record.get("lap_time_seconds", 0.0), 0.0)
            key = f"{lap_record.get('session_uid')}:{lap_record.get('lap')}:{lap_sec:.3f}"
            if not key or key == getattr(self, "_last_team_hub_lap_sync_key", ""):
                return False
            self._last_team_hub_lap_sync_key = key
            # Do not stack cloud uploads if the driver crosses the line while a slow
            # network request is still finishing. The next completed lap will queue.
            if bool(getattr(self, "_team_hub_lap_sync_active", False)):
                return False
            payload = dict(lap_record)

            def _worker():
                self._team_hub_lap_sync_active = True
                saved = False
                recorded = False
                try:
                    recorded = bool(self._record_team_run_from_lap(payload, ui_update=False))
                    saved = bool(self._maybe_capture_candidate_baseline(payload, ui_update=False))
                except Exception as exc:
                    self._team_hub_log_after(f"TEAM HUB: Background lap sync skipped: {type(exc).__name__} {exc}", "#ffaa00")
                finally:
                    self._team_hub_lap_sync_active = False
                    if recorded or saved:
                        self._team_hub_ui_after(reason="lap_background_sync_done")
                        if saved:
                            try:
                                self._team_hub_log_after("TEAM HUB: Clean lap saved to team baselines in the background.", "#22d3ee")
                            except Exception:
                                pass
                return None

            threading.Thread(target=_worker, daemon=True).start()
            return True
        except Exception:
            return False

    def _maybe_launch_tutorial_first_run(self):
        try:
            tutorial = getattr(self, "tutorial", None)
            if tutorial is not None and bool(getattr(Config, "TUTORIAL_ENABLED", True)):
                return bool(tutorial.maybe_launch_first_run())
        except Exception as e:
            try:
                self.gui.log_message(f"SYSTEM: Tutorial first-run prompt skipped -> {type(e).__name__} {e}", "#ffaa00")
            except Exception:
                pass
        return False

    def _open_tutorial(self, topic_id=None):
        try:
            tutorial = getattr(self, "tutorial", None)
            if tutorial is None:
                opener = getattr(getattr(self, "gui", None), "open_help_drawer", None)
                if callable(opener):
                    opener(initial_section=topic_id or "start")
                    return True, "Help Center opened."
                return False, "Tutorial is unavailable."
            tutorial.open(topic_id=topic_id)
            return True, "Tutorial opened."
        except Exception as e:
            try:
                opener = getattr(getattr(self, "gui", None), "open_help_drawer", None)
                if callable(opener):
                    opener(initial_section=topic_id or "start")
                    return True, "Help Center opened."
            except Exception:
                pass
            return False, f"Tutorial could not open: {e}"

    def _apply_fresh_install_overlay_defaults(self):
        """Fresh installs start with no overlay assets selected.

        Existing users/testers are protected by _overlay_layout_existed_on_start.
        This only writes the launcher profile when there was no saved overlay
        layout file before OverlayEngine was constructed.
        """
        try:
            if not bool(getattr(Config, "OVERLAY_FRESH_INSTALL_DEFAULTS_OFF", True)):
                return False
            if bool(getattr(self, "_overlay_layout_existed_on_start", False)):
                return False
            overlay = getattr(self, "overlay", None)
            gui = getattr(self, "gui", None)
            if overlay is None or gui is None:
                return False
            for asset_id, _label in getattr(gui, "overlay_asset_defs", []) or []:
                try:
                    setter = getattr(overlay, "set_launcher_enabled", None)
                    if callable(setter):
                        setter(asset_id, False)
                    closer = getattr(overlay, "close_asset", None)
                    if callable(closer):
                        closer(asset_id)
                except Exception:
                    pass
            try:
                gui.set_overlay_profile({asset_id: False for asset_id, _label in getattr(gui, "overlay_asset_defs", []) or []})
            except Exception:
                pass
            return True
        except Exception:
            return False

    # ---------- Helpers ----------
    def _normalize_course_mode(self, value, default="Auto"):
        try:
            mode = str(value or default or "Auto").strip().title()
        except Exception:
            mode = str(default or "Auto").strip().title()
        return mode if mode in {"Auto", "Road", "Oval", "Unknown"} else str(default or "Auto").strip().title()

    def _get_gui_selected_course_mode(self):
        getter = getattr(self.gui, "get_selected_course_mode", None)
        if callable(getter):
            try:
                return self._normalize_course_mode(getter(), default="Auto")
            except Exception:
                pass
        return self._normalize_course_mode(getattr(self, "selected_course_mode", "Auto"), default="Auto")

    def _set_selected_course_mode(self, selected_mode, source="ui"):
        selected = self._normalize_course_mode(selected_mode, default="Auto")
        if selected == "Unknown":
            selected = "Auto"
        previous = getattr(self, "selected_course_mode", "Auto")
        self.selected_course_mode = selected
        try:
            setter = getattr(self.gui, "set_course_mode_selector", None)
            if callable(setter):
                setter(selected)
        except Exception:
            pass
        self._refresh_course_mode_state(reason=f"selected:{source}", force=True)
        if previous != selected:
            try:
                self.gui.log_message(f"SYSTEM: Course mode selector set to {selected}.", "#ffaa00")
            except Exception:
                pass
        return selected

    def _course_mode_metadata_vote(self, meta):
        if not isinstance(meta, dict):
            return None
        try:
            for key in ("is_oval", "oval", "isOval", "is_oval_track"):
                if key in meta:
                    value = meta.get(key)
                    if isinstance(value, bool):
                        return ("Oval", 0.98, f"metadata:{key}") if value else ("Road", 0.90, f"metadata:{key}")
                    text = str(value or "").strip().lower()
                    if text in {"true", "yes", "1", "oval"}:
                        return ("Oval", 0.96, f"metadata:{key}")
                    if text in {"false", "no", "0", "road", "roadcourse", "road_course"}:
                        return ("Road", 0.90, f"metadata:{key}")
            for key in ("course_type", "track_type", "track_category", "discipline", "layout_type", "category"):
                if key in meta:
                    text = str(meta.get(key) or "").strip().lower().replace("-", "_").replace(" ", "_")
                    if not text:
                        continue
                    if any(token in text for token in ("road", "road_course", "roval", "circuit")):
                        return ("Road", 0.92, f"metadata:{key}")
                    if any(token in text for token in ("oval", "superspeedway", "short_oval", "speedway")):
                        return ("Oval", 0.95, f"metadata:{key}")
        except Exception:
            return None
        return None

    def _detect_course_mode(self, context=None):
        """Conservative Road/Oval detection for mode selection only.

        Pass 1 intentionally does not change coaching math. If Auto is uncertain,
        effective mode remains Road. Priority: metadata/config, track key/name,
        then geometry/turn-profile fallback.
        """
        ctx = dict(context or {}) if isinstance(context, dict) else {}
        track_key = str(ctx.get("track_key") or getattr(self, "current_track_key", "") or "").strip().lower()
        combo_key = str(ctx.get("combo_key") or getattr(self, "current_combo_key", "") or "").strip().lower()
        track_name = str(ctx.get("human_track_name") or ctx.get("track_name") or getattr(self, "human_track_name", "") or "").strip().lower()
        car_name = str(ctx.get("car_name") or getattr(self, "current_car_name", "") or "").strip().lower()
        weekend = ctx.get("weekend") if isinstance(ctx.get("weekend"), dict) else {}
        raw_track = str(ctx.get("raw_track") or weekend.get("TrackName") or "").strip().lower()
        raw_config = str(ctx.get("raw_config") or weekend.get("TrackConfigName") or "").strip().lower()
        hay = " ".join([track_key, combo_key, track_name, raw_track, raw_config, car_name]).replace("_", " ").replace("-", " ")
        compact = re.sub(r"[^a-z0-9]+", "", hay)

        # 1) Metadata/config from Data Manager registries gets first say.
        meta_candidates = []
        try:
            if combo_key and isinstance(getattr(self, "combo_meta", None), dict):
                meta_candidates.append(self.combo_meta.get(combo_key) or {})
            if track_key and isinstance(getattr(self, "combo_meta", None), dict):
                meta_candidates.append(self.combo_meta.get(track_key) or {})
            if isinstance(ctx.get("combo_meta"), dict):
                meta_candidates.append(ctx.get("combo_meta") or {})
            if isinstance(weekend, dict):
                meta_candidates.append(weekend)
        except Exception:
            pass
        for meta in meta_candidates:
            vote = self._course_mode_metadata_vote(meta)
            if vote:
                return vote

        # Explicit road layouts override oval facility names. This avoids Daytona
        # Road, Charlotte Roval, Indy road, etc. being auto-promoted to Oval.
        road_markers = (
            " road ", " roadcourse", "road course", " roval", " grand prix", " grandprix",
            " gp ", " infield", " sportscar", " circuit", " boot", " combined", " moto",
        )
        padded = f" {hay} "
        if any(marker in padded for marker in road_markers) or any(marker.strip().replace(" ", "") in compact for marker in ("roadcourse", "grandprix", "roval", "sportscar")):
            return ("Road", 0.88, "track/layout heuristic")

        # 2) Conservative track-key/name heuristics.
        explicit_oval_terms = (" oval ", " speedway oval", " short oval", " dirt oval", " superspeedway")
        if any(term in padded for term in explicit_oval_terms) or "oval" in compact or "superspeedway" in compact:
            return ("Oval", 0.88, "track/name heuristic")

        known_oval_facilities = (
            "talladega", "martinsville", "bristol", "richmond", "darlington", "dover",
            "iowa", "homestead", "lasvegas", "vegas", "texas", "atlanta", "kansas",
            "michigan", "pocono", "phoenix", "gateway", "worldwide", "wwtraceway",
            "newhampshire", "northwilkesboro", "nashville", "milwaukee", "chicagoland",
            "kentucky", "rockingham", "stafford", "southboston", "lanier", "oxford",
            "langley", "irwindale", "fiveflags", "newsmyrna", "southernnational",
            "concord", "kern", "eldora", "knoxville", "williamsgrove", "volusia",
            "motegi", "lucasoil", "autoclub", "legacyphoenix", "legacytexas",
            "legacydaytona", "legacycharlotte", "usa", "usainternational",
        )
        if any(name in compact for name in known_oval_facilities):
            return ("Oval", 0.84, "known oval facility")

        multi_layout_oval_facilities = ("daytona", "indianapolis", "charlotte")
        if any(name in compact for name in multi_layout_oval_facilities) and not any(marker.strip().replace(" ", "") in compact for marker in ("roadcourse", "grandprix", "roval", "infield")):
            return ("Oval", 0.78, "known oval facility")

        # 3) Geometry/turn-profile fallback only when it supports an already oval-ish facility name.
        try:
            turns = []
            if combo_key and isinstance(getattr(self, "turn_profiles", None), dict):
                turns = list(self.turn_profiles.get(combo_key) or [])
            if not turns and track_key and isinstance(getattr(self, "corner_maps", None), dict):
                turns = list(self.corner_maps.get(track_key) or [])
            if not turns and getattr(self, "analyzer", None) is not None:
                turns = list(getattr(self.analyzer, "active_turn_profiles", []) or [])
            if 0 < len(turns) <= 4 and ("speedway" in hay or "oval" in hay):
                return ("Oval", 0.74, "geometry fallback")
        except Exception:
            pass

        return ("Unknown", 0.0, "uncertain")

    def _refresh_course_mode_state(self, context=None, reason="", force=False):
        selected = self._get_gui_selected_course_mode()
        if selected == "Unknown":
            selected = "Auto"
        detected, confidence, detect_reason = self._detect_course_mode(context or {})
        detected = self._normalize_course_mode(detected, default="Unknown")
        try:
            confidence = float(confidence or 0.0)
        except Exception:
            confidence = 0.0

        if selected == "Road":
            effective = "Road"
        elif selected == "Oval":
            effective = "Oval"
        else:
            # Auto is intentionally conservative: uncertain means Road.
            effective = "Oval" if detected == "Oval" and confidence >= 0.74 else "Road"

        old_key = "|".join([
            str(getattr(self, "selected_course_mode", "Auto")),
            str(getattr(self, "detected_course_mode", "Unknown")),
            str(getattr(self, "effective_course_mode", "Road")),
            str(getattr(self, "detected_course_mode_reason", "")),
        ])
        self.selected_course_mode = selected
        self.detected_course_mode = detected
        self.detected_course_mode_confidence = confidence
        self.detected_course_mode_reason = str(detect_reason or reason or "")
        self.effective_course_mode = effective
        new_key = "|".join([selected, detected, effective, self.detected_course_mode_reason])

        try:
            updater = getattr(self.gui, "update_course_mode_status", None)
            if callable(updater):
                updater(selected=selected, detected=detected, effective=effective, confidence=confidence if detected != "Unknown" else None)
        except Exception:
            pass

        if force or old_key != new_key:
            now = time.time()
            log_key = f"{selected}|{detected}|{effective}|{self.detected_course_mode_reason}"
            if force or log_key != getattr(self, "_last_course_mode_log_key", "") or (now - float(getattr(self, "_last_course_mode_log_time", 0.0) or 0.0) > 10.0):
                self._last_course_mode_log_key = log_key
                self._last_course_mode_log_time = now
                try:
                    self.gui.log_message(
                        f"SYSTEM: Course mode -> selected {selected}, detected {detected} ({confidence:.0%}, {self.detected_course_mode_reason}), effective {effective}.",
                        "#ffaa00" if effective == "Road" else "#ff3333",
                    )
                except Exception:
                    pass
        return {"selected": selected, "detected": detected, "effective": effective, "confidence": confidence, "reason": self.detected_course_mode_reason}

    def _is_oval_mode_active(self):
        return str(getattr(self, "effective_course_mode", "Road") or "Road").strip().lower() == "oval"

    def get_course_mode_state(self):
        return {
            "selected": getattr(self, "selected_course_mode", "Auto"),
            "detected": getattr(self, "detected_course_mode", "Unknown"),
            "effective": getattr(self, "effective_course_mode", "Road"),
            "confidence": getattr(self, "detected_course_mode_confidence", 0.0),
            "reason": getattr(self, "detected_course_mode_reason", ""),
        }

    def _safe_scalar_float(self, value, default=0.0):
        if isinstance(value, (list, tuple)):
            value = value[0] if value else default
        try:
            return float(value)
        except Exception:
            return float(default)

    def _safe_scalar_int(self, value, default=0):
        if isinstance(value, (list, tuple)):
            value = value[0] if value else default
        try:
            return int(value)
        except Exception:
            return int(default)

    def _is_lap_walk_query_text(self, text):
        probe = str(text or "").lower()
        phrases = (
            "walk me around the lap", "walk me through the lap", "walk me through the track",
            "take me through the lap", "take me around the lap", "talk me through the lap",
            "talk me around the lap", "run me through the lap", "guide me around the lap",
            "guide me through the lap", "track walk", "track guide", "lap guide",
            "full track guide", "full lap guide", "track rundown", "lap rundown",
        )
        return any(p in probe for p in phrases)

    def _compact_track_walk_for_radio(self, text, max_turns=3):
        """Return a true radio-safe lap walk.

        Goal: 30-ish seconds, idea-sparking only. Full turn data stays available
        through specific turn questions.
        """
        raw = str(text or "").strip()
        try:
            raw = re.sub(r"\s*around\s+\d+\s+percent\s+of\s+the\s+turn", "", raw, flags=re.IGNORECASE)
            raw = re.sub(r"\s*brake\s+around\s+\d+\s+percent", " brake at the reference", raw, flags=re.IGNORECASE)
            raw = re.sub(r"\s*apex\s+around\s+\d+\s+percent", "", raw, flags=re.IGNORECASE)
            raw = re.sub(r"\s*power\s+around\s+\d+\s+percent", "", raw, flags=re.IGNORECASE)
        except Exception:
            pass
        if not raw:
            return raw
        try:
            words = raw.replace(";", ". ").split()
            if len(words) <= 95:
                return raw
            compact = " ".join(words[:88]).rstrip(" ,;.")
            return compact + ". Ask me about one turn and I’ll go deeper."
        except Exception:
            return raw[:520]

    def _compact_radio_display_text(self, text, driver_text=None):
        """Keep the UI log/status from being dominated by huge PTT responses."""
        raw = str(text or "").strip()
        try:
            raw = re.sub(r"\s*around\s+\d+\s+percent\s+of\s+the\s+turn", "", raw, flags=re.IGNORECASE)
            raw = re.sub(r"\s*brake\s+around\s+\d+\s+percent", " brake at the reference", raw, flags=re.IGNORECASE)
            raw = re.sub(r"\s*apex\s+around\s+\d+\s+percent", "", raw, flags=re.IGNORECASE)
            raw = re.sub(r"\s*power\s+around\s+\d+\s+percent", "", raw, flags=re.IGNORECASE)
        except Exception:
            pass
        if not raw:
            return raw
        if self._is_lap_walk_query_text(driver_text) or len(raw) > 700:
            words = raw.split()
            if len(words) > 90:
                return " ".join(words[:80]).rstrip(" ,;.") + "... Ask about a specific turn for exact brake, gear, and fix."
            return raw
        return raw

    def _progression_store_path(self):
        try:
            raw_path = str(getattr(self.driver_model, "file_path", "valor_progression.json") or "valor_progression.json")
            return os.path.abspath(raw_path)
        except Exception:
            return os.path.abspath("valor_progression.json")

    def _parse_packet_json(self, packet):
        try:
            if isinstance(packet, dict):
                return dict(packet)
            return json.loads(str(packet or '{}'))
        except Exception:
            return {}

    # ---------- True delta trace helpers ----------
    def _delta_trace_store_path(self):
        return Config.runtime_path("valor_delta_traces.json")

    def _ensure_delta_trace_store(self):
        """Load the small persistent PB trace store lazily.

        This is Valor-side memory, not Data Manager output. Data Manager continues
        to own baseline/corner/geometry truth. The store only lets the overlay
        compare against a personal-best lap trace after Valor has seen one.
        """
        if bool(getattr(self, "_delta_trace_store_loaded", False)) and isinstance(getattr(self, "_delta_trace_store", None), dict):
            return self._delta_trace_store
        path = self._delta_trace_store_path()
        base = {"version": 1, "updated_at": 0.0, "combos": {}}
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    base.update(raw)
                    base.setdefault("combos", {})
        except Exception:
            pass
        self._delta_trace_store = base
        self._delta_trace_store_loaded = True
        return self._delta_trace_store

    def _save_delta_trace_store(self):
        try:
            store = self._ensure_delta_trace_store()
            store["updated_at"] = time.time()
            with open(self._delta_trace_store_path(), "w", encoding="utf-8") as f:
                json.dump(store, f, indent=2)
            return True
        except Exception:
            return False

    def _overlay_normalized_lap_pct_values(self, values):
        """Normalize lap distance columns to 0.0-1.0 without destroying 0-100 exports.

        Valor sees both native iRacing-style normalized lap distance and some
        Data Manager / CSV exports that store lap_dist_pct as real percent
        values. A blind ``% 1.0`` turns 42.7 into 0.7, which makes overlays
        sample the wrong baseline point. This helper keeps the baseline truth
        source deterministic before any interpolation happens.
        """
        try:
            raw = pd.to_numeric(values, errors="coerce").astype(float)
            arr = raw.to_numpy(dtype=float) if hasattr(raw, "to_numpy") else np.asarray(raw, dtype=float)
            finite = arr[np.isfinite(arr)]
            if len(finite):
                max_v = float(np.nanmax(finite))
                min_v = float(np.nanmin(finite))
                # 0-100 percentage exports are common. Normalize them once before
                # wrapping at the start/finish seam. Slightly-over-1.0 values are
                # treated as seam jitter, not as percentages.
                if max_v > 1.5 or min_v < -0.25:
                    arr = arr / 100.0
            return np.mod(arr, 1.0)
        except Exception:
            try:
                return (pd.to_numeric(values, errors="coerce").astype(float).to_numpy(dtype=float) % 1.0)
            except Exception:
                return np.asarray([], dtype=float)

    def _delta_trace_has_full_lap_coverage(self, trace, *, start_tol=0.055, end_tol=0.940):
        """True when a delta reference can survive the full lap without cutting out."""
        try:
            rows = [r for r in (trace or []) if isinstance(r, dict)]
            if len(rows) < 8:
                return False
            xs = np.asarray([float(r.get("p")) for r in rows], dtype=float)
            xs = xs[np.isfinite(xs)]
            if len(xs) < 8:
                return False
            return bool(float(np.nanmin(xs)) <= float(start_tol) and float(np.nanmax(xs)) >= float(end_tol))
        except Exception:
            return False

    def _normalise_delta_trace_rows(self, df, *, lap_seconds=None, generated_time=False):
        """Return sorted [{p,t}] trace rows suitable for true lap-distance delta.

        Handles the Garage61/Data Manager seam: many baseline files include one
        or more rows after the start/finish wrap. Those rows must not be sorted
        into the beginning of the lap, or the reference time near 0% becomes the
        end-of-lap time and delta becomes nonsense.
        """
        try:
            if df is None or not hasattr(df, "columns") or getattr(df, "empty", True):
                return []
            if "lap_dist_pct" not in df.columns:
                return []
            work = df.copy()
            if len(work) < 8:
                return []

            pct = self._overlay_normalized_lap_pct_values(work["lap_dist_pct"])
            valid = np.isfinite(pct)
            work = work.loc[valid].copy()
            pct = pct[valid]
            if len(work) < 8:
                return []

            # Trim the post-S/F wrap when present. This is common in exported
            # reference laps and prevents a final sample near 0.000 from being
            # interpreted as the start of the lap.
            try:
                diffs = np.diff(pct)
                wrap_idx = np.where(diffs < -0.50)[0]
                if len(wrap_idx):
                    keep_n = int(wrap_idx[0]) + 1
                    work = work.iloc[:keep_n].copy()
                    pct = pct[:keep_n]
            except Exception:
                pass
            if len(work) < 8:
                return []

            time_col = None
            for cand in (
                "lap_elapsed_seconds", "baseline_elapsed_seconds", "elapsed_time_seconds",
                "lap_elapsed", "current_lap_time", "lap_time", "session_time", "time"
            ):
                if cand in work.columns:
                    time_col = cand
                    break

            if time_col:
                ts = pd.to_numeric(work[time_col], errors="coerce").to_numpy(dtype=float)
                ok = np.isfinite(pct) & np.isfinite(ts)
                pct = pct[ok]
                ts = ts[ok]
                if len(pct) < 8:
                    return []
                # SessionTime/time exported as absolute time needs to become lap elapsed.
                if time_col in {"session_time", "time"} or (len(ts) and float(np.nanmax(ts) - np.nanmin(ts)) > 180.0):
                    ts = ts - float(ts[0])
            else:
                sec = self._safe_scalar_float(lap_seconds, 0.0)
                if sec <= 1.0:
                    return []
                # Do not assume 60 Hz. Scale row position across the known lap time.
                ts = np.linspace(0.0, float(sec), num=len(pct), endpoint=False, dtype=float)

            if lap_seconds not in [None, "", 0, 0.0]:
                # Clamp bad/generated traces into a sane lap window but do not
                # distort live SessionTime traces that are already trustworthy.
                sec = self._safe_scalar_float(lap_seconds, 0.0)
                if sec > 1.0 and generated_time:
                    ts = np.linspace(0.0, float(sec), num=len(pct), endpoint=False, dtype=float)

            rows = []
            for p, t in zip(pct, ts):
                try:
                    p = float(p) % 1.0
                    t = float(t)
                    if not (0.0 <= p < 1.0) or not (0.0 <= t < 10000.0):
                        continue
                    rows.append((p, t))
                except Exception:
                    continue
            if len(rows) < 8:
                return []

            rows.sort(key=lambda x: x[0])
            dedup = []
            last_p = None
            for p, t in rows:
                if last_p is not None and abs(p - last_p) < 0.000002:
                    continue
                dedup.append({"p": round(float(p), 6), "t": round(float(t), 4)})
                last_p = p
            return dedup if len(dedup) >= 8 else []
        except Exception:
            return []

    def _downsample_delta_trace(self, trace, max_points=720):
        try:
            rows = [r for r in (trace or []) if isinstance(r, dict)]
            if len(rows) <= int(max_points):
                return rows
            idxs = np.linspace(0, len(rows) - 1, num=int(max_points), dtype=int)
            out = [rows[int(i)] for i in idxs]
            # Preserve the final trace point for end-of-lap interpolation.
            if out and rows[-1] is not out[-1]:
                out[-1] = rows[-1]
            return out
        except Exception:
            return list(trace or [])[:max_points]

    def _delta_elapsed_at_pct(self, trace, lap_pct):
        try:
            rows = [r for r in (trace or []) if isinstance(r, dict)]
            if len(rows) < 8:
                return None
            xs = np.asarray([float(r.get("p")) for r in rows], dtype=float)
            ts = np.asarray([float(r.get("t")) for r in rows], dtype=float)
            ok = np.isfinite(xs) & np.isfinite(ts)
            xs = xs[ok]
            ts = ts[ok]
            if len(xs) < 8:
                return None
            order = np.argsort(xs)
            xs = xs[order]
            ts = ts[order]
            p = float(lap_pct) % 1.0
            lo, hi = float(xs[0]), float(xs[-1])
            # Clamp only at the tiny start/end gaps caused by first/last sample jitter.
            if p < lo:
                if lo <= 0.015:
                    p = lo
                else:
                    return None
            if p > hi:
                if hi >= 0.985:
                    p = hi
                else:
                    return None
            val = float(np.interp(p, xs, ts))
            return val if 0.0 <= val < 10000.0 else None
        except Exception:
            return None

    def _lap_record_delta_trace(self, record):
        try:
            if not isinstance(record, dict):
                return []
            cached = record.get("_delta_trace")
            if isinstance(cached, list) and len(cached) >= 8:
                return cached
            df = record.get("lap_df")
            sec = self._safe_scalar_float(record.get("lap_time_seconds", 0.0), 0.0)
            trace = self._normalise_delta_trace_rows(df, lap_seconds=sec if sec > 1.0 else None, generated_time=False)
            if trace:
                trace = self._downsample_delta_trace(trace, max_points=900)
                record["_delta_trace"] = trace
            return trace
        except Exception:
            return []

    def _baseline_delta_trace_for_current_combo(self):
        try:
            key = str(getattr(self, "current_combo_key", "unknown") or "unknown")
            cached_key = getattr(self, "_baseline_delta_trace_key", None)
            cached = getattr(self, "_baseline_delta_trace", None)
            if cached_key == key and isinstance(cached, list) and len(cached) >= 8:
                return cached
            df = getattr(self.analyzer, "active_baseline_data", None)
            base_sec = self._parse_lap_time_to_seconds(getattr(self, "optimal_lap_time_str", None))
            trace = self._normalise_delta_trace_rows(df, lap_seconds=base_sec, generated_time=("baseline_elapsed_seconds" not in getattr(df, "columns", [])))
            trace = self._downsample_delta_trace(trace, max_points=900)
            self._baseline_delta_trace_key = key
            self._baseline_delta_trace = trace
            return trace
        except Exception:
            return []

    def _parse_lap_time_to_seconds(self, value):
        try:
            if value in [None, "", "--", "Unknown", "Unavailable"]:
                return None
            if isinstance(value, (int, float)):
                out = float(value)
                return out if out > 1.0 else None
            text_val = str(value).strip()
            if text_val.lower().endswith("s") and text_val.count(":") == 0:
                text_val = text_val[:-1].strip()
            if ":" in text_val:
                mins, secs = text_val.split(":", 1)
                out = int(float(mins)) * 60.0 + float(secs)
            else:
                out = float(text_val)
            return out if out > 1.0 else None
        except Exception:
            return None

    def _personal_best_delta_record(self):
        try:
            store = self._ensure_delta_trace_store()
            combo_key = str(getattr(self, "current_combo_key", "unknown") or "unknown")
            rec = (store.get("combos") or {}).get(combo_key)
            return rec if isinstance(rec, dict) else None
        except Exception:
            return None

    def _maybe_update_personal_best_delta_trace(self, lap_record):
        try:
            if not isinstance(lap_record, dict):
                return False
            if not bool(lap_record.get("lap_valid", True)):
                return False
            sec = self._safe_scalar_float(lap_record.get("lap_time_seconds", 0.0), 0.0)
            if sec <= 1.0:
                return False
            trace = self._lap_record_delta_trace(lap_record)
            if len(trace) < 8:
                return False
            combo_key = str(lap_record.get("combo_key") or getattr(self, "current_combo_key", "unknown") or "unknown")
            store = self._ensure_delta_trace_store()
            combos = store.setdefault("combos", {})
            current = combos.get(combo_key) if isinstance(combos.get(combo_key), dict) else None
            current_sec = self._safe_scalar_float((current or {}).get("best_lap_seconds", 0.0), 0.0)
            if current_sec > 1.0 and sec >= current_sec - 0.0005:
                return False
            combos[combo_key] = {
                "combo_key": combo_key,
                "track_key": str(lap_record.get("track_key") or getattr(self, "current_track_key", "unknown") or "unknown"),
                "track_name": str(getattr(self, "human_track_name", "") or ""),
                "best_lap_seconds": round(float(sec), 3),
                "lap": lap_record.get("lap"),
                "session_type": lap_record.get("session_type"),
                "updated_at": time.time(),
                "trace": self._downsample_delta_trace(trace, max_points=900),
            }
            self._save_delta_trace_store()
            return True
        except Exception:
            return False

    def _build_live_progression_preview(self):
        try:
            # Live preview must never pull weak turns from an old combo after an
            # automatic session reset. Keep same-combo archived laps available
            # for weekend continuity, but filter out any stale track/car data.
            laps = list(self._progression_lap_pool_for_current_combo(include_archive=True))
            if not laps:
                return {}
            summary = self.driver_model._summarize_lap_memory(laps)
            if not isinstance(summary, dict) or int(summary.get("lap_count", 0) or 0) <= 0:
                return {}

            top_root = max(summary.get("root_counts", {}).items(), key=lambda kv: kv[1])[0] if summary.get("root_counts") else None
            top_visible = max(summary.get("visible_counts", {}).items(), key=lambda kv: kv[1])[0] if summary.get("visible_counts") else None
            weak_turns = list(summary.get("weak_turns") or [])[:4]

            coaching_emphasis = ""
            next_focus = ""
            if weak_turns:
                lead = weak_turns[0]
                turn_name = str(lead.get("turn") or "that area")
                avg_loss = lead.get("avg_loss")
                rc = str(lead.get("root_cause") or "").replace("_", " ").strip()
                vv = str(lead.get("visible_loss") or "").replace("_", " ").strip()
                if rc:
                    coaching_emphasis = f"Current session keeps pointing to {turn_name} with a recurring {rc} pattern."
                elif vv:
                    coaching_emphasis = f"Current session keeps pointing to {turn_name} with loss showing up in {vv}."
                else:
                    coaching_emphasis = f"Current session keeps pointing to {turn_name}."
                if avg_loss not in [None, ""]:
                    try:
                        next_focus = f"Session preview: {turn_name} is the main live focus at about {float(avg_loss):.3f}s average loss."
                    except Exception:
                        next_focus = f"Session preview: {turn_name} is the main live focus."
                else:
                    next_focus = f"Session preview: {turn_name} is the main live focus."
            elif top_root:
                nice_root = str(top_root).replace("_", " ")
                coaching_emphasis = f"Current session keeps trending toward {nice_root}."
                next_focus = f"Session preview: the main live pattern is {nice_root}."

            return {
                "lap_count": int(summary.get("lap_count", 0) or 0),
                "valid_lap_count": int(summary.get("valid_lap_count", 0) or 0),
                "best_lap_seconds": summary.get("best_lap_seconds"),
                "median_lap_seconds": summary.get("median_lap_seconds"),
                "top_root_cause": top_root,
                "top_visible_loss": top_visible,
                "weak_turns": weak_turns,
                "coaching_emphasis": coaching_emphasis,
                "next_focus": next_focus,
            }
        except Exception:
            return {}

    def _ensure_progression_store_ready(self, reason="startup"):
        path = self._progression_store_path()
        exists_before = os.path.exists(path)
        if exists_before:
            if not self._progression_store_ready_logged:
                try:
                    self.gui.log_message(f"SYSTEM: Progression store ready -> {path}", "#8899ff")
                except Exception:
                    pass
                self._progression_store_ready_logged = True
            return True

        try:
            ok = bool(self.driver_model.save())
        except Exception as e:
            ok = False
            try:
                self.gui.log_message(f"SYSTEM: Progression store create failed [{reason}] -> {e}", "#ffaa00")
            except Exception:
                pass

        exists_after = os.path.exists(path)
        if exists_after:
            try:
                self.gui.log_message(f"SYSTEM: Progression store created [{reason}] -> {path}", "#8899ff")
            except Exception:
                pass
            self._progression_store_ready_logged = True
            return True

        if not ok:
            try:
                self.gui.log_message(f"SYSTEM: Progression store unavailable [{reason}] -> {path}", "#ffaa00")
            except Exception:
                pass
        return False

    def _ensure_ptt_input_engine(self):
        try:
            if self.ptt_input is None:
                self.ptt_input = PTTInputEngine(
                    config=Config,
                    binding_path=Config.runtime_path("valor_input_bindings.json"),
                )
            return self.ptt_input
        except Exception as e:
            try:
                self.gui.log_message(f"SYSTEM: PTT input unavailable: {type(e).__name__} {e}", "#ffaa00")
            except Exception:
                pass
            return None

    def _update_ptt_input_status(self, log=False):
        engine = self._ensure_ptt_input_engine()
        if engine is None:
            text = "Wheel PTT: unavailable"
        else:
            try:
                text = engine.describe_status()
            except Exception:
                text = "Wheel PTT: status unavailable"
        try:
            if hasattr(self.gui, "set_ptt_input_status"):
                self.gui.set_ptt_input_status(text)
        except Exception:
            pass
        if log and text != self._last_ptt_status_text:
            try:
                self.gui.log_message(f"SYSTEM: {text}", "#33ff99" if "button" in text.lower() else "#ffaa00")
            except Exception:
                pass
        self._last_ptt_status_text = text
        return text

    def _bind_wheel_ptt_thread(self):
        if self._ptt_bind_in_progress:
            return
        self._ptt_bind_in_progress = True
        try:
            engine = self._ensure_ptt_input_engine()
            if engine is None:
                self.gui.log_message("SYSTEM: Wheel PTT bind failed. Input engine unavailable.", "#ff3333")
                return
            try:
                if hasattr(self.gui, "set_ptt_input_status"):
                    self.gui.set_ptt_input_status("Wheel PTT: binding... press a wheel/controller button")
            except Exception:
                pass
            self.gui.log_message("SYSTEM: Wheel PTT bind armed. Press the wheel/controller button you want to use.", "#00ffcc")
            ok, msg = engine.bind_next_button(timeout=float(getattr(Config, "PTT_BIND_TIMEOUT_SEC", 10.0)))
            if ok:
                self.gui.log_message(f"SYSTEM: {msg}", "#33ff99")
            else:
                self.gui.log_message(f"SYSTEM: {msg}", "#ffaa00")
            self._update_ptt_input_status(log=False)
            self._schedule_race_ready_check_refresh(reason="ptt_bind")
        except Exception as e:
            self.gui.log_message(f"SYSTEM ERROR (Wheel PTT Bind): {type(e).__name__} {e}", "#ff3333")
        finally:
            self._ptt_bind_in_progress = False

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

    def _resource_path(self, relative_path):
        rel = str(relative_path or "").strip()
        if not rel:
            return ""
        normalized = os.path.normpath(rel)
        if os.path.isabs(normalized) and os.path.exists(normalized):
            return normalized

        candidates = []
        seen = set()

        def _add_candidate(path_value):
            if not path_value:
                return
            norm_value = os.path.normpath(path_value)
            if norm_value in seen:
                return
            seen.add(norm_value)
            candidates.append(norm_value)

        bundle_base = self._bundle_base_dir()
        cwd = os.getcwd()
        exe_dir = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else ""
        try:
            runtime_data_dir = Config.live_data_dir()
            runtime_root_dir = Config.runtime_dir()
        except Exception:
            runtime_data_dir = ""
            runtime_root_dir = ""

        # Live downloaded data wins first. Bundled _internal data remains the
        # safe installer fallback when no data pack has been installed yet.
        _add_candidate(os.path.join(runtime_data_dir, normalized))
        _add_candidate(os.path.join(runtime_root_dir, normalized))
        _add_candidate(normalized)
        _add_candidate(os.path.join(bundle_base, normalized))
        _add_candidate(os.path.join(cwd, normalized))
        if exe_dir:
            _add_candidate(os.path.join(exe_dir, normalized))
            _add_candidate(os.path.join(exe_dir, "_internal", normalized))

        parts = [part for part in normalized.replace("\\", "/").split("/") if part and part != "."]
        if parts and parts[0].lower() == "_internal":
            stripped = os.path.join(*parts[1:]) if len(parts) > 1 else ""
            if stripped:
                _add_candidate(os.path.join(runtime_data_dir, stripped))
                _add_candidate(os.path.join(runtime_root_dir, stripped))
                _add_candidate(stripped)
                _add_candidate(os.path.join(bundle_base, stripped))
                _add_candidate(os.path.join(cwd, stripped))
                if exe_dir:
                    _add_candidate(os.path.join(exe_dir, stripped))
                    _add_candidate(os.path.join(exe_dir, "_internal", stripped))
        else:
            with_internal = os.path.join("_internal", *parts) if parts else "_internal"
            _add_candidate(os.path.join(runtime_data_dir, with_internal))
            _add_candidate(os.path.join(runtime_root_dir, with_internal))
            _add_candidate(with_internal)
            _add_candidate(os.path.join(bundle_base, with_internal))
            _add_candidate(os.path.join(cwd, with_internal))
            if exe_dir:
                _add_candidate(os.path.join(exe_dir, with_internal))

        for candidate in candidates:
            if os.path.exists(candidate):
                return candidate

        return os.path.join(bundle_base, normalized)

    def _load_json_resource(self, relative_path, default=None):
        resolved = self._resource_path(relative_path)
        if not resolved or not os.path.exists(resolved):
            return (default.copy() if isinstance(default, dict) else list(default) if isinstance(default, list) else default), resolved, False
        with open(resolved, "r", encoding="utf-8") as f:
            return json.load(f), resolved, True

    def _access_file_path(self):
        return Config.runtime_path("valor_access.json")

    def _audio_settings_file_path(self):
        return Config.runtime_path(getattr(Config, "AUDIO_SETTINGS_FILE", "valor_audio_settings.json"))

    def _read_local_audio_settings_payload(self):
        try:
            path = self._audio_settings_file_path()
            if not os.path.exists(path):
                return {}
            with open(path, "r", encoding="utf-8") as f:
                payload = json.load(f)
            return payload if isinstance(payload, dict) else {}
        except Exception:
            return {}

    def _save_local_audio_settings_payload(self, **updates):
        payload = self._read_local_audio_settings_payload()
        payload.update({k: v for k, v in dict(updates or {}).items()})
        path = self._audio_settings_file_path()
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        return payload

    def _clamp_tts_volume(self, value):
        try:
            volume = float(value)
        except Exception:
            volume = float(getattr(Config, "TTS_VOLUME", 1.0))
        if volume > 1.0:
            volume = volume / 100.0
        try:
            min_v = float(getattr(Config, "TTS_VOLUME_MIN", 0.0))
            max_v = float(getattr(Config, "TTS_VOLUME_MAX", 1.0))
        except Exception:
            min_v, max_v = 0.0, 1.0
        if max_v < min_v:
            min_v, max_v = max_v, min_v
        return max(min_v, min(max_v, volume))

    def _read_local_tts_volume_value(self, default=None):
        fallback = self._clamp_tts_volume(getattr(Config, "TTS_VOLUME", 1.0) if default is None else default)
        try:
            payload = self._read_local_audio_settings_payload()
            if not isinstance(payload, dict) or "tts_volume" not in payload:
                return fallback
            return self._clamp_tts_volume(payload.get("tts_volume"))
        except Exception:
            return fallback

    def _save_local_audio_settings(self, tts_volume):
        self._save_local_audio_settings_payload(tts_volume=self._clamp_tts_volume(tts_volume))

    def _apply_tts_volume(self, value, persist=True, update_gui=True, source=""):
        volume = self._clamp_tts_volume(value)
        audio = getattr(self, "audio", None)
        if audio is not None:
            setter = getattr(audio, "set_tts_volume", None)
            if callable(setter):
                try:
                    volume = self._clamp_tts_volume(setter(volume))
                except Exception:
                    try:
                        audio.tts_volume = volume
                    except Exception:
                        pass
            else:
                try:
                    audio.tts_volume = volume
                except Exception:
                    pass
        if update_gui:
            gui_setter = getattr(getattr(self, "gui", None), "set_tts_volume_display", None)
            if callable(gui_setter):
                try:
                    gui_setter(volume)
                except Exception:
                    pass
        if persist:
            try:
                self._save_local_audio_settings(volume)
            except Exception as e:
                try:
                    self.gui.log_message(f"SYSTEM: Could not save Valor volume setting: {e}", "#ffaa00")
                except Exception:
                    pass
        return volume

    def _prepare_microphone_for_connect(self):
        """Fail-open microphone preparation for Connect.

        A missing/broken Windows default input device should disable STT/PTT
        capture only. It must not prevent telemetry, overlays, coaching, or
        session monitoring from starting.
        """
        audio = getattr(self, "audio", None)
        if audio is None:
            return False
        ok = False
        try:
            ensure = getattr(audio, "ensure_microphone_available", None)
            if callable(ensure):
                ensure(force=True)
            adjust = getattr(audio, "adjust_for_noise", None)
            ok = bool(adjust()) if callable(adjust) else bool(getattr(audio, "mic_available", False))
        except Exception as e:
            ok = False
            try:
                marker = getattr(audio, "_mark_mic_unavailable", None)
                if callable(marker):
                    marker(f"{type(e).__name__}: {e}")
                else:
                    audio.mic_available = False
            except Exception:
                pass
        try:
            self.gui.set_status_ribbon(mic="Armed" if ok else "Unavailable")
        except Exception:
            pass
        if ok:
            try:
                self.gui.log_message("SYSTEM: Microphone armed.", "#33ff99")
            except Exception:
                pass
            return True
        try:
            status_fn = getattr(audio, "mic_status_message", None)
            detail = status_fn() if callable(status_fn) else "Unavailable — check Windows default input device"
            self.gui.log_message(
                "SYSTEM: Microphone unavailable. Set a valid Windows default input device if you want PTT voice capture. Valor will continue without mic input.",
                "#ffaa00",
            )
            if detail and str(detail).lower() not in {"unavailable", "mic: unavailable"}:
                self.gui.log_message(f"SYSTEM: Mic detail: {detail}", "#888888")
        except Exception:
            pass
        return False

    def _get_driver_access_key(self):
        getter = getattr(self.gui, "get_driver_access_key", None)
        if callable(getter):
            try:
                return str(getter() or "").strip()
            except Exception:
                pass
        for attr_name in ("driver_access_key", "api_key"):
            var = getattr(self.gui, attr_name, None)
            if hasattr(var, "get"):
                try:
                    return str(var.get() or "").strip()
                except Exception:
                    pass
        return ""

    def _set_driver_access_key(self, value):
        value = str(value or "").strip()
        setter = getattr(self.gui, "set_driver_access_key", None)
        if callable(setter):
            try:
                setter(value)
                return
            except Exception:
                pass
        for attr_name in ("driver_access_key", "api_key"):
            var = getattr(self.gui, attr_name, None)
            if hasattr(var, "set"):
                try:
                    var.set(value)
                    return
                except Exception:
                    pass

    def _load_local_access_state(self):
        try:
            path = self._access_file_path()
            if not os.path.exists(path):
                return
            with open(path, "r", encoding="utf-8") as f:
                payload = json.load(f)
            session_key = str((payload or {}).get("session_key", "") or "").strip()
            if session_key:
                self._set_driver_access_key(session_key)
        except Exception as e:
            try:
                self.gui.log_message(f"SYSTEM: Could not load saved access key: {e}", "#ffaa00")
            except Exception:
                pass

    def _save_local_access_state(self, session_key):
        session_key = str(session_key or "").strip()
        if not session_key:
            return
        payload = {"session_key": session_key}
        path = self._access_file_path()
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)

    def _clear_local_access_state(self):
        try:
            path = self._access_file_path()
            if os.path.exists(path):
                os.remove(path)
        except Exception:
            pass

    def _get_gui_ptt_key(self):
        getter = getattr(self.gui, "get_ptt_key", None)
        if callable(getter):
            try:
                return str(getter() or "").strip()
            except Exception:
                pass
        var = getattr(self.gui, "ptt_key", None)
        if hasattr(var, "get"):
            try:
                return str(var.get() or "").strip()
            except Exception:
                pass
        return str(getattr(Config, "DEFAULT_PTT_KEY", "") or "").strip()

    def _saved_wheel_ptt_binding_ready(self):
        try:
            path = Config.runtime_path("valor_input_bindings.json")
            if not os.path.exists(path):
                return False
            with open(path, "r", encoding="utf-8") as f:
                payload = json.load(f)
            joy = payload.get("joystick") if isinstance(payload, dict) else None
            if not isinstance(joy, dict):
                joy = payload if isinstance(payload, dict) else {}
            ctype = str(joy.get("control_type") or "button").strip().lower()
            if ctype.startswith("axis") and not bool(getattr(Config, "PTT_ALLOW_AXIS_BINDING", False)):
                return False
            idx = joy.get("control_index", joy.get("button", -1))
            try:
                return int(idx) >= 0
            except Exception:
                return False
        except Exception:
            return False

    def _build_race_ready_items(self):
        access_key = self._get_driver_access_key()
        voice = ""
        voice_label = ""
        try:
            voice = str(self.gui.get_selected_voice() or "").strip()
            label_getter = getattr(self.gui, "get_selected_voice_label", None)
            voice_label = str(label_getter() if callable(label_getter) else voice).strip()
        except Exception:
            voice = str(getattr(Config, "VOICE_ACTOR", "") or "").strip()
            voice_label = str((getattr(Config, "VOICE_LABELS", {}) or {}).get(voice, voice)).strip()

        ptt_key = self._get_gui_ptt_key()
        wheel_bound = self._saved_wheel_ptt_binding_ready()
        keyboard_fallback = bool(
            getattr(Config, "PTT_KEYBOARD_FALLBACK_ENABLED", False)
            or getattr(Config, "ENABLE_GLOBAL_KEYBOARD_PTT", False)
            or str(getattr(Config, "PTT_INPUT_MODE", "joystick") or "").strip().lower() == "keyboard"
        )
        ptt_ok = bool(wheel_bound or (keyboard_fallback and ptt_key))
        if wheel_bound:
            ptt_detail = "Saved wheel/controller PTT binding found."
        elif keyboard_fallback and ptt_key:
            ptt_detail = f"Keyboard fallback '{ptt_key}' ready."
        elif keyboard_fallback:
            ptt_detail = "Enter a PTT key or bind a wheel/controller button."
        else:
            ptt_detail = "Bind a wheel/controller button before using PTT."

        registry_status = getattr(self, "registry_file_status", {}) or {}
        required_core = [
            getattr(Config, "DRIVER_PROFILE_FILE", "valor_driver_profile.json"),
            getattr(Config, "CORNER_MAP_FILE", "valor_corner_maps.json"),
            getattr(Config, "TURN_PROFILE_FILE", "valor_turn_profiles.json"),
            getattr(Config, "COMBO_META_FILE", "valor_combo_meta.json"),
            "valor_track_geometry.json",
        ]
        missing_core = []
        for file_name in required_core:
            rec = registry_status.get(file_name, {}) if isinstance(registry_status, dict) else {}
            if not bool((rec or {}).get("found", False)):
                missing_core.append(file_name)
        core_ok = not missing_core
        if core_ok:
            core_detail = "Required local Valor data files are present."
        else:
            core_detail = "Missing: " + ", ".join(missing_core[:3]) + ("..." if len(missing_core) > 3 else "")

        selected_mode = "Auto"
        try:
            selected_mode = str(self.gui.get_selected_course_mode() or "Auto").strip().title()
        except Exception:
            selected_mode = str(getattr(self, "selected_course_mode", "Auto") or "Auto").strip().title()
        course_ok = selected_mode in {"Auto", "Road", "Oval"}

        mic_ok = bool(getattr(getattr(self, "audio", None), "mic_available", False))

        return [
            {
                "label": "Driver Access Key",
                "ok": bool(access_key),
                "detail": "Saved or entered." if access_key else "Paste the key from your Valor account before Connect.",
                "blocking": True,
            },
            {
                "label": "Voice",
                "ok": bool(voice),
                "detail": f"Selected: {voice_label or voice}" if voice else "Select a Valor voice.",
                "blocking": True,
            },
            {
                "label": "PTT",
                "ok": ptt_ok,
                "detail": ptt_detail,
                "blocking": True,
            },
            {
                "label": "Microphone",
                "ok": mic_ok,
                "detail": "Mic detected." if mic_ok else "Microphone unavailable. Check Windows input permissions/device.",
                "blocking": True,
            },
            {
                "label": "Core Valor Data",
                "ok": core_ok,
                "detail": core_detail,
                "blocking": True,
            },
            {
                "label": "Course Mode",
                "ok": course_ok,
                "detail": f"Selected: {selected_mode}" if course_ok else "Choose Auto, Road, or Oval.",
                "blocking": True,
            },
        ]

    def _refresh_race_ready_check(self, reason=""):
        try:
            updater = getattr(self.gui, "update_race_ready_check", None)
            if not callable(updater):
                return
            items = self._build_race_ready_items()
            updater(items)
        except Exception:
            pass

    def _schedule_race_ready_check_refresh(self, reason=""):
        try:
            if self._race_ready_refresh_job is not None:
                self.root.after_cancel(self._race_ready_refresh_job)
        except Exception:
            pass
        def _run():
            self._race_ready_refresh_job = None
            self._refresh_race_ready_check(reason=reason)
        try:
            self._race_ready_refresh_job = self.root.after(180, _run)
        except Exception:
            self._refresh_race_ready_check(reason=reason)

    def _fetch_bootstrap_payload(self, session_key=""):
        url = getattr(Config, "BOOTSTRAP_URL", "").strip()
        if not url:
            return False, "Missing bootstrap URL.", None

        try:
            app_version = str(getattr(Config, "APP_VERSION", "0.1.0-alpha") or "0.1.0-alpha").strip()
            headers = {
                "User-Agent": f"ValorDesktop/{app_version}",
                "Accept": "application/json",
                "X-Valor-Session-Key": str(session_key or "").strip(),
                "X-Valor-App-Version": app_version,
            }

            try:
                if getattr(self, "device_identity", None) is not None:
                    headers.update(self.device_identity.headers())
            except Exception:
                pass

            req = urllib.request.Request(
                url,
                headers=headers,
                method="GET",
            )
            timeout = float(getattr(Config, "BOOTSTRAP_TIMEOUT_SEC", 8.0))
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            payload = json.loads(raw)

            if not isinstance(payload, dict):
                return False, "Bootstrap returned invalid payload.", None
            if not payload.get("ok", False):
                return False, payload.get("error", "Bootstrap rejected request."), payload

            return True, "Bootstrap OK.", payload

        except urllib.error.HTTPError as e:
            try:
                body = e.read().decode("utf-8", errors="replace")
            except Exception:
                body = str(e)

            try:
                parsed = json.loads(body)
                if isinstance(parsed, dict):
                    msg = parsed.get("message") or parsed.get("error") or body
                    return False, str(msg), parsed
            except Exception:
                pass

            return False, f"Bootstrap HTTP {e.code}: {body}", None
        except urllib.error.URLError as e:
            return False, f"Bootstrap URL error: {e}", None
        except json.JSONDecodeError as e:
            return False, f"Bootstrap JSON parse failed: {e}", None
        except Exception as e:
            return False, f"Bootstrap failed: {type(e).__name__} {e}", None

    def _apply_bootstrap_payload(self, payload):
        payload = payload if isinstance(payload, dict) else {}
        self.bootstrap_payload = dict(payload)
        self.release_info = dict(payload.get("release") or {})
        self.data_release_info = dict(payload.get("dataRelease") or {})
        self.remote_config = dict(payload.get("remoteConfig") or {})
        self.entitlements = dict(payload.get("entitlements") or {})
        self.device_info = dict(payload.get("device") or {})

        self.bootstrap_ok = bool(payload.get("ok", False))

        try:
            if self.bootstrap_ok and self.device_info:
                locked = "locked" if self.device_info.get("locked") else "not locked"
                label = str(self.device_info.get("label") or "").strip()
                if label:
                    self.gui.log_message(f"SYSTEM: Device {locked}: {label}", "#888888")
                else:
                    self.gui.log_message(f"SYSTEM: Device {locked}.", "#888888")
        except Exception:
            pass

        env_name = str(payload.get("environment", "alpha")).upper()
        plan_name = str(self.entitlements.get("planName", "Unknown"))
        voice_name = self.gui.get_selected_voice()

        self.gui.set_status_ribbon(
            session=env_name,
            track="--",
            car=f"Plan: {plan_name}",
            baseline="Missing",
            sdk="Offline",
            mic="Armed" if self.audio.mic_available else "Unavailable",
            voice=voice_name,
        )

    def _feature_enabled(self, key_name):
        if not self.bootstrap_ok:
            return False
        rc = bool((self.remote_config or {}).get(key_name, False))
        ent = bool((self.entitlements or {}).get(key_name, False))
        return rc and ent

    def _film_room_enabled(self):
        return bool(self._feature_enabled("filmRoomEnabled"))

    def _deny_film_room_access(self, source="film_room", speak=False):
        msg = "Film Room is not included in your current plan."
        try:
            self.manual_live_screen_override = True
            self.in_film_room_state = False
            self.prev_film_room_state = False
            self.gui.set_app_mode("live")
        except Exception:
            pass
        try:
            self.gui.log_message(f"SYSTEM: {msg} [{source}]", "#ffaa00")
        except Exception:
            pass
        if speak:
            return msg
        return msg

    def _require_film_room_access(self, source="film_room", speak=False):
        if self._film_room_enabled():
            return True, None
        return False, self._deny_film_room_access(source=source, speak=speak)

    def _overlay_priority_from_audio(self, text, category="general", priority=3):
        cat = str(category or "general").strip().lower()
        if cat in {"ptt", "coaching", "spotter", "racecraft", "flag", "system"}:
            return cat
        try:
            p = float(priority)
            if p <= 0:
                return "ptt"
            if p <= 1:
                return "critical"
            if p <= 2:
                return "warning"
        except Exception:
            pass
        probe = str(text or "").lower()
        if any(k in probe for k in ["yellow", "black flag", "red flag", "box, box", "box this lap", "repair flag"]):
            return "warning"
        return "info"

    def _estimate_overlay_radio_duration_sec(self, text):
        """Small deterministic speech-duration estimate for the overlay ticker."""
        try:
            raw = str(text or "").strip()
            if not raw:
                return 1.5
            words = re.findall(r"[A-Za-z0-9']+", raw)
            word_count = max(1, len(words))
            char_count = max(1, len(raw))
            punctuation_pause = (
                raw.count(",") * 0.14
                + raw.count(";") * 0.18
                + raw.count(":") * 0.16
                + (raw.count(".") + raw.count("!") + raw.count("?")) * 0.24
            )
            estimate = max(word_count / 2.45, char_count / 15.0) + punctuation_pause + 0.35
            return max(1.35, min(18.0, float(estimate)))
        except Exception:
            return 3.0

    def _update_overlay_radio_call(self, text, category="general", priority=3, *, playback_state="queued", speech_started_at=None, speech_duration_sec=None):
        try:
            overlay = getattr(self, "overlay", None)
            if overlay is None:
                return
            if not str(text or "").strip():
                return
            display_text = normalize_time_text_for_display(text, decimals=3)
            duration = speech_duration_sec
            if duration in [None, "", 0, 0.0]:
                duration = self._estimate_overlay_radio_duration_sec(text)
            overlay.update_radio_call(
                display_text,
                priority=self._overlay_priority_from_audio(text, category=category, priority=priority),
                category=category,
                speech_started_at=speech_started_at,
                speech_duration_sec=duration,
                playback_state=playback_state,
            )
        except Exception:
            pass

    def _update_overlay_radio_playback_start(self, payload=None):
        """Start the O8 radio ticker when the audio engine reports real playback."""
        try:
            payload = payload if isinstance(payload, dict) else {}
            audio = getattr(self, "audio", None)
            text = str(payload.get("text") or getattr(audio, "current_audio_text", "") or "").strip()
            if not text:
                return
            category = str(payload.get("category") or getattr(audio, "current_audio_category", "general") or "general")
            priority = payload.get("priority", 3)
            self._update_overlay_radio_call(
                text,
                category=category,
                priority=priority,
                playback_state="speaking",
                speech_started_at=time.time(),
                speech_duration_sec=self._estimate_overlay_radio_duration_sec(text),
            )
        except Exception:
            pass

    def _build_overlay_delta_packet(self, tel):
        """Build true lap-distance delta for the external overlay.

        O14 uses the Valor architecture correctly:
        - Data Manager builds baseline/corner truth.
        - Valor loads that truth into analyzer.active_baseline_data.
        - This method only consumes the loaded baseline and completed live lap traces.

        Delta is calculated at the same lap_dist_pct:
            current lap elapsed - reference lap elapsed at this lap percentage
        """
        try:
            tel = tel if isinstance(tel, dict) else {}
            current_lap_time = self._canonical_current_lap_time(tel)
            current_lap_time = self._safe_scalar_float(current_lap_time, 0.0) if current_lap_time not in [None, "--"] else 0.0
            lap_pct = self._safe_scalar_float(tel.get("lap_dist_pct", self.last_lap_dist_pct), 0.0)
            lap_pct = max(0.0, min(0.999999, float(lap_pct) % 1.0))

            last_lap_time = self._safe_scalar_float(tel.get("last_lap_time", 0.0), 0.0)
            laps_current_session = [lap for lap in list(getattr(self, "lap_memory", []) or []) if isinstance(lap, dict)]

            def _best_lap_record(laps):
                best = None
                best_sec = None
                for rec in list(laps or []):
                    sec = self._safe_scalar_float(rec.get("lap_time_seconds", 0.0), 0.0)
                    if sec <= 1.0:
                        continue
                    trace = self._lap_record_delta_trace(rec)
                    if len(trace) < 8:
                        continue
                    if best_sec is None or sec < best_sec:
                        best = rec
                        best_sec = sec
                return best, best_sec

            last_record = laps_current_session[-1] if laps_current_session else None
            session_best_record, session_best_lap = _best_lap_record(laps_current_session)
            baseline_lap = self._parse_lap_time_to_seconds(getattr(self, "optimal_lap_time_str", None)) or 0.0

            pb_store_record = self._personal_best_delta_record()
            pb_store_lap = self._safe_scalar_float((pb_store_record or {}).get("best_lap_seconds", 0.0), 0.0)

            # Display a PB target even before a persistent PB trace exists. If the
            # current session best is the only traceable PB candidate, use that trace.
            progression_pb = 0.0
            try:
                progression = self._parse_packet_json(getattr(self, "progression_packet", "{}"))
                progression_pb = self._safe_scalar_float(progression.get("best_lap_seconds", 0.0), 0.0)
            except Exception:
                progression_pb = 0.0
            personal_best_lap = pb_store_lap if pb_store_lap > 1.0 else progression_pb
            if personal_best_lap <= 1.0 and session_best_lap and session_best_lap > 1.0:
                personal_best_lap = session_best_lap

            live_deltas = {}
            ref_elapsed = {}
            ref_trace_ready = {
                "last_lap": False,
                "session_best": False,
                "personal_best": False,
                "valor_baseline": False,
            }
            trace_labels = {}

            def _apply_trace(mode, trace, label=""):
                if len(trace or []) < 8:
                    return
                # Avoid the PB/session delta behavior where a partial stored trace
                # looks live for the first few corners and then disappears mid-lap.
                if not self._delta_trace_has_full_lap_coverage(trace):
                    return
                ref = self._delta_elapsed_at_pct(trace, lap_pct)
                if ref is None:
                    return
                ref_trace_ready[mode] = True
                ref_elapsed[mode] = round(float(ref), 3)
                if current_lap_time > 0.03 and lap_pct >= 0.0005:
                    live_deltas[mode] = round(float(current_lap_time - ref), 3)
                if label:
                    trace_labels[mode] = label

            # Last lap and session best are current-session traces.
            if last_record is not None:
                _apply_trace("last_lap", self._lap_record_delta_trace(last_record), "current session")
            if session_best_record is not None:
                _apply_trace("session_best", self._lap_record_delta_trace(session_best_record), "current session")

            # Personal best trace can come from persistent Valor PB trace store, or
            # fall back to session best when that is the only traceable PB candidate.
            pb_trace = []
            if isinstance(pb_store_record, dict):
                raw_trace = pb_store_record.get("trace")
                if isinstance(raw_trace, list):
                    pb_trace = [r for r in raw_trace if isinstance(r, dict)]
            if (len(pb_trace) < 8 or not self._delta_trace_has_full_lap_coverage(pb_trace)) and session_best_record is not None:
                # If PB has no trustworthy full-lap trace yet, let PERSONAL BEST
                # work with the best complete trace Valor has in this session.
                # This prevents the PB delta from starting and then cutting out
                # after a couple turns because an older saved PB trace was partial.
                if personal_best_lap <= 1.0 or (session_best_lap and abs(float(session_best_lap) - float(personal_best_lap or session_best_lap)) <= 0.050) or not self._delta_trace_has_full_lap_coverage(pb_trace):
                    fallback_trace = self._lap_record_delta_trace(session_best_record)
                    if self._delta_trace_has_full_lap_coverage(fallback_trace):
                        pb_trace = fallback_trace
                        personal_best_lap = session_best_lap or personal_best_lap
                        if pb_store_lap > 1.0:
                            trace_labels["personal_best"] = "session best fallback"
            _apply_trace("personal_best", pb_trace, trace_labels.get("personal_best") or ("valor pb" if pb_store_lap > 1.0 else "session pb"))

            # Valor baseline trace comes from the already-loaded baseline dataframe.
            base_trace = self._baseline_delta_trace_for_current_combo()
            _apply_trace("valor_baseline", base_trace, "valor baseline")

            target_turn = None
            try:
                if self.school_focus:
                    target_turn = self.school_focus.get("turn_name") or self.school_focus.get("corner")
            except Exception:
                target_turn = None

            legacy_delta = live_deltas.get("session_best")
            return {
                "enabled": True,
                "mode": "true_live_delta" if live_deltas else "building_trace",
                "delta_seconds": legacy_delta,
                "live_delta_seconds_by_mode": live_deltas,
                "reference_elapsed_seconds_by_mode": ref_elapsed,
                "reference_trace_ready_by_mode": ref_trace_ready,
                "reference_trace_label_by_mode": trace_labels,
                "current_lap_seconds": round(current_lap_time, 3) if current_lap_time > 0 else None,
                "last_lap_seconds": round(last_lap_time, 3) if last_lap_time > 1.0 else None,
                "best_lap_seconds": round(session_best_lap, 3) if session_best_lap and session_best_lap > 1.0 else None,
                "session_best_lap_seconds": round(session_best_lap, 3) if session_best_lap and session_best_lap > 1.0 else None,
                "personal_best_lap_seconds": round(personal_best_lap, 3) if personal_best_lap and personal_best_lap > 1.0 else None,
                "baseline_lap_seconds": round(baseline_lap, 3) if baseline_lap > 1.0 else None,
                "predicted_lap_seconds": None,
                "lap_dist_pct": round(lap_pct, 5),
                "lap": self._safe_scalar_int(tel.get("lap", self.last_lap_num), self.last_lap_num),
                "target_turn": target_turn or "--",
            }
        except Exception:
            return {"enabled": True, "mode": "unavailable", "delta_seconds": None}

    def _safe_overlay_pct(self, value, default=None):
        try:
            if value in [None, "", "--", "Unknown", "Unavailable"]:
                return default
            out = float(value) % 1.0
            return max(0.0, min(0.99999, out))
        except Exception:
            return default

    def _turn_number_for_overlay(self, turn, fallback_index=0):
        try:
            raw = turn.get("index", None) if isinstance(turn, dict) else None
            if raw not in [None, "", "Unknown", "Unavailable"]:
                return str(raw)
            name = str((turn or {}).get("name") or (turn or {}).get("turn_name") or "")
            m = re.search(r"(\d+[A-Za-z]?)", name)
            if m:
                return m.group(1)
        except Exception:
            pass
        return str(int(fallback_index) + 1)

    def _baseline_target_gear_for_turn_window(self, start_pct=None, end_pct=None, apex_pct=None):
        """Derive target gear from the loaded Valor baseline when turn metadata lacks it.

        Data Manager/corner maps may define the corner windows but not always a
        recommended gear. The live app already has the baseline dataframe loaded,
        so this stays inside Valor's architecture: consume loaded truth, do not
        ask the overlay to infer anything.
        """
        try:
            df = getattr(self.analyzer, "active_baseline_data", None)
            if df is None or getattr(df, "empty", True):
                return None
            if "gear" not in df.columns or "lap_dist_pct" not in df.columns:
                return None

            apex = self._safe_overlay_pct(apex_pct, None)
            start = self._safe_overlay_pct(start_pct, None)
            end = self._safe_overlay_pct(end_pct, None)
            if apex is None and start is None and end is None:
                return None
            if apex is None:
                if start is not None and end is not None:
                    span = self._overlay_forward_pct(start, end)
                    apex = (float(start) + span * 0.5) % 1.0
                else:
                    apex = start if start is not None else end

            # Prefer the actual corner window. If it is invalid/tiny, use a small
            # apex-centered window so the target gear reflects the gear through
            # the corner, not the gear before the braking zone.
            if start is None or end is None:
                start = (float(apex) - 0.018) % 1.0
                end = (float(apex) + 0.018) % 1.0
            span = self._overlay_forward_pct(start, end)
            if span <= 0.0005 or span > 0.18:
                start = (float(apex) - 0.018) % 1.0
                end = (float(apex) + 0.018) % 1.0

            pcts_arr = self._overlay_normalized_lap_pct_values(df["lap_dist_pct"])
            pcts = pd.Series(pcts_arr, index=df.index)
            if float(start) <= float(end):
                mask = (pcts >= float(start)) & (pcts <= float(end))
            else:
                mask = (pcts >= float(start)) | (pcts <= float(end))
            gears = pd.to_numeric(df.loc[mask, "gear"], errors="coerce")
            gears = gears.dropna()
            gears = gears[(gears >= 1) & (gears <= 9)]
            if len(gears) < 2:
                # Last fallback: nearest samples around apex.
                delta = (pcts - float(apex)).abs()
                delta = delta.where(delta <= 0.5, 1.0 - delta)
                nearest_idx = delta.nsmallest(min(24, len(delta))).index
                gears = pd.to_numeric(df.loc[nearest_idx, "gear"], errors="coerce").dropna()
                gears = gears[(gears >= 1) & (gears <= 9)]
            if len(gears) == 0:
                return None
            # Use the lowest stable gear in the window. That matches the driver
            # expectation for corner target gear better than a pre-brake mode.
            return int(round(float(gears.min())))
        except Exception:
            return None


    def _baseline_target_pedals_at_pct(self, lap_pct):
        """Return baseline brake/throttle targets at the current lap percentage.

        This is the brake-coach truth source. The HUD should visualize the loaded
        Valor baseline pedals at the driver's current lap distance whenever the
        baseline dataframe is available, instead of inventing a generic throttle
        ramp from corner phase. That prevents full-throttle/no-lift corners from
        showing a fake 60-70% throttle target.
        """
        try:
            df = getattr(self.analyzer, "active_baseline_data", None)
            if df is None or getattr(df, "empty", True):
                return None
            raw_cols = getattr(df, "columns", None)
            cols = list(raw_cols) if raw_cols is not None else []
            pct_col = None
            for _name in ("lap_dist_pct", "LapDistPct", "lapDistPct", "lap_dist", "LapDist", "pct", "Pct"):
                if _name in cols:
                    pct_col = _name
                    break
            if pct_col is None:
                for _col in cols:
                    _probe = re.sub(r"[^a-z0-9]+", "", str(_col or "").lower())
                    if _probe in {"lapdistpct", "lapdist", "lapdistancepct", "lapdistancepercent", "pct"}:
                        pct_col = _col
                        break
            if pct_col is None:
                return None
            p = self._safe_overlay_pct(lap_pct, None)
            if p is None:
                return None


            def _pick_col(exact_names=(), patterns=()):
                for name in exact_names:
                    if name in cols:
                        return name
                for col in cols:
                    probe = str(col or "").strip().lower().replace(" ", "_").replace("-", "_")
                    for pat in patterns:
                        try:
                            if re.search(pat, probe):
                                return col
                        except Exception:
                            continue
                return None

            brake_col = _pick_col(
                ("brake", "Brake", "brake_pct", "brake_percent", "brakePressure"),
                (r"^brake$", r"brake.*(pct|percent|pressure|input)", r"brakepressure"),
            )
            throttle_col = _pick_col(
                ("throttle", "Throttle", "throttle_pct", "throttle_percent"),
                (r"^throttle$", r"throttle.*(pct|percent|input)", r"gas.*(pct|percent|input)"),
            )
            steering_col = _pick_col(
                (
                    "steering", "Steering", "steer", "Steer",
                    "steering_deg", "steering_angle", "steer_angle",
                    "steering_angle_deg", "steering_angle_rad", "steer_angle_deg", "steer_angle_rad",
                    "SteeringWheelAngle", "steering_wheel_angle", "steeringWheelAngle",
                    "SteeringWheelAngleDeg", "SteeringWheelAngleRad", "steering_wheel_angle_deg", "steering_wheel_angle_rad",
                    "wheel_angle", "WheelAngle", "wheel_angle_deg", "wheel_angle_rad",
                    "driver_steering", "DriverSteering", "driver_steering_deg", "driver_steering_rad",
                ),
                (
                    r"^steering$",
                    r"^steer$",
                    r"steering.*(angle|wheel|deg|degree|rad|radian|input)?$",
                    r"steer.*(angle|wheel|deg|degree|rad|radian|input)?$",
                    r"wheel.*(angle|steer|deg|rad|radian|degree)",
                    r"(angle|deg|rad|radian|degree).*(steer|steering|wheel)",
                    r"steeringwheelangle",
                    r"steerangle",
                    r"driver.*steer",
                ),
            )
            if not brake_col and not throttle_col and not steering_col:
                return None

            work_cols = [pct_col] + [c for c in [brake_col, throttle_col, steering_col] if c]
            work = df[work_cols].copy()
            work["_pct"] = self._overlay_normalized_lap_pct_values(work[pct_col])
            work = work[np.isfinite(work["_pct"].to_numpy(dtype=float))].copy()
            if len(work) < 4:
                return None
            work = work.sort_values("_pct")
            # Duplicate lap-distance rows can happen at export seams. Average them
            # so interpolation stays stable and deterministic.
            agg = {"_pct": "first"}
            steering_unit = "unknown"
            if brake_col:
                work["_brake"] = pd.to_numeric(work[brake_col], errors="coerce")
                agg["_brake"] = "mean"
            if throttle_col:
                work["_throttle"] = pd.to_numeric(work[throttle_col], errors="coerce")
                agg["_throttle"] = "mean"
            if steering_col:
                work["_steering"] = pd.to_numeric(work[steering_col], errors="coerce")
                agg["_steering"] = "mean"
                try:
                    vals = work["_steering"].to_numpy(dtype=float)
                    vals = vals[np.isfinite(vals)]
                    steering_unit = self._aura_steering_unit_for_column(steering_col, vals)
                except Exception:
                    steering_unit = "unknown"
            work = work.groupby("_pct", as_index=False).agg(agg).sort_values("_pct")
            xs = work["_pct"].to_numpy(dtype=float)
            if len(xs) < 4:
                return None

            def interp_col(col_name, *, pedal=False):
                if not col_name or col_name not in work.columns:
                    return None
                vals = work[col_name].to_numpy(dtype=float)
                mask = np.isfinite(xs) & np.isfinite(vals)
                x = xs[mask]
                y = vals[mask]
                if len(x) < 4:
                    return None
                order = np.argsort(x)
                x = x[order]
                y = y[order]
                # Scale normalized pedal exports to 0-100 if needed.
                # Do not scale steering; it may be radians, degrees, or wheel units.
                finite_y = y[np.isfinite(y)]
                if pedal and len(finite_y) and np.nanmax(finite_y) <= 1.5 and np.nanmin(finite_y) >= -0.05:
                    y = y * 100.0
                # Circular interpolation across start/finish seam.
                x_ext = np.concatenate(([x[-1] - 1.0], x, [x[0] + 1.0]))
                y_ext = np.concatenate(([y[-1]], y, [y[0]]))
                val = float(np.interp(float(p), x_ext, y_ext))
                if pedal:
                    return max(0.0, min(100.0, val))
                return val

            b = interp_col("_brake" if brake_col else None, pedal=True)
            t = interp_col("_throttle" if throttle_col else None, pedal=True)
            s = interp_col("_steering" if steering_col else None, pedal=False)
            if b is None and t is None and s is None:
                return None
            if b is None:
                b = 0.0
            if t is None:
                t = 100.0 if b <= 1.0 else 0.0
            out = {
                "brake_pct": round(float(b), 1),
                "throttle_pct": round(float(t), 1),
                "source": "baseline",
                "full_throttle": bool(float(b) <= 2.0 and float(t) >= 95.0),
            }
            if s is not None:
                # Baseline exports may store wheel angle as radians, degrees, or
                # normalized input. Send the unit hint so Aura does not misread
                # low-degree values as radians and spike the purple trace.
                out["steering"] = round(float(s), 4)
                out["steering_unit"] = steering_unit
                out["steering_column"] = str(steering_col or "")
            return out
        except Exception:
            return None


    def _aura_steering_unit_for_column(self, column_name, values=None):
        """Return the steering unit used by Valor/Garage61 baseline columns.

        iRacing/Garage61 ``SteeringWheelAngle`` and Valor's normalized
        ``steering`` baseline column are radians. Do not infer those as
        normalized input just because the absolute values are below 1.25 on a
        low-steering lap; that was the source of the purple Aura target either
        disappearing or looking wrong between straights and corners.
        """
        try:
            probe = re.sub(r"[^a-z0-9]+", "", str(column_name or "").lower())
        except Exception:
            probe = str(column_name or "").strip().lower()

        # Exact truth from iRacing/Garage61 and Valor Data Manager:
        # raw CSV: SteeringWheelAngle; processed baseline dataframe: steering.
        if probe in {
            "steering", "steer", "steeringwheelangle", "steeringangle",
            "steerangle", "wheelangle", "steeringwheelanglerad",
            "steeringanglerad", "steeranglerad", "wheelanglerad",
        }:
            return "radians"
        if "rad" in probe or "radian" in probe:
            return "radians"
        if "deg" in probe or "degree" in probe:
            return "degrees"
        if "percent" in probe or "pct" in probe or "normalized" in probe or "norm" in probe:
            return "normalized"

        # Conservative fallback for unknown steering-looking columns only.
        try:
            if values is not None:
                arr = np.asarray(values, dtype=float)
                arr = arr[np.isfinite(arr)]
                if len(arr):
                    p95 = float(np.nanpercentile(np.abs(arr), 95))
                    if p95 <= 6.5:
                        return "radians"
                    return "degrees"
        except Exception:
            pass
        return "radians"


    def _aura_find_pct_and_steering_columns(self, df):
        """Return (pct_col, steering_col) for active baseline/Garage61 data."""
        try:
            if df is None or getattr(df, "empty", True):
                return None, None
            raw_cols = getattr(df, "columns", None)
            cols = list(raw_cols) if raw_cols is not None else []
            def _norm(name):
                return re.sub(r"[^a-z0-9]+", "", str(name or "").lower())

            pct_col = None
            for name in ("lap_dist_pct", "LapDistPct", "lapDistPct", "lap_dist", "LapDist", "pct", "Pct"):
                if name in cols:
                    pct_col = name
                    break
            if pct_col is None:
                for col in cols:
                    if _norm(col) in {"lapdistpct", "lapdist", "lapdistancepct", "lapdistancepercent", "pct"}:
                        pct_col = col
                        break

            steering_col = None
            # Critical order: Data Manager processed baseline first, raw Garage61 second.
            exact_priority = [
                "steering", "Steering",
                "SteeringWheelAngle", "steeringWheelAngle", "steering_wheel_angle",
                "SteeringWheelAngleRad", "steering_wheel_angle_rad",
                "steering_angle", "steer_angle", "wheel_angle",
                "steering_deg", "steering_angle_deg", "SteeringWheelAngleDeg",
            ]
            for wanted in exact_priority:
                if wanted in cols:
                    steering_col = wanted
                    break
            if steering_col is None:
                for col in cols:
                    n = _norm(col)
                    if n in {"steering", "steer", "steeringwheelangle", "steeringangle", "steerangle", "wheelangle"}:
                        steering_col = col
                        break
                    if ("steer" in n or "steering" in n or ("wheel" in n and "angle" in n)) and not any(bad in n for bad in ("rate", "speed", "velocity", "torque")):
                        steering_col = col
                        break
            return pct_col, steering_col
        except Exception:
            return None, None

    def _rebuild_aura_baseline_steering_cache(self, source_df=None, source_name="baseline_df"):
        """Build a fast sampled baseline steering-degree cache for Aura.

        The purple Aura steering trace must be live at every lap-distance point.
        The active baseline/data-manager truth is radians in either the processed
        ``steering`` column or raw Garage61 ``SteeringWheelAngle`` column, so we
        convert once here and then only interpolate degrees during driving.
        """
        try:
            df = source_df if source_df is not None else getattr(self.analyzer, "active_baseline_data", None)
            if df is None or getattr(df, "empty", True):
                self._aura_baseline_steering_cache = None
                return None
            pct_col, steering_col = self._aura_find_pct_and_steering_columns(df)
            if not pct_col or not steering_col:
                self._aura_baseline_steering_cache = None
                return None

            work = df[[pct_col, steering_col]].copy()
            work["_pct"] = self._overlay_normalized_lap_pct_values(work[pct_col])
            work["_steer_raw"] = pd.to_numeric(work[steering_col], errors="coerce")
            work = work[np.isfinite(work["_pct"].to_numpy(dtype=float)) & np.isfinite(work["_steer_raw"].to_numpy(dtype=float))].copy()
            if len(work) < 4:
                self._aura_baseline_steering_cache = None
                return None
            unit = self._aura_steering_unit_for_column(steering_col, work["_steer_raw"].to_numpy(dtype=float))
            raw = work["_steer_raw"].to_numpy(dtype=float)
            unit_l = str(unit or "radians").lower()
            if unit_l.startswith("deg"):
                deg = raw.astype(float)
            elif unit_l.startswith("norm"):
                deg = raw.astype(float) * 180.0
            else:
                deg = np.degrees(raw.astype(float))
            work["_steer_deg"] = np.clip(deg, -540.0, 540.0)
            work = work[np.isfinite(work["_steer_deg"].to_numpy(dtype=float))].copy()
            if len(work) < 4:
                self._aura_baseline_steering_cache = None
                return None
            work = work.groupby("_pct", as_index=False).agg({"_steer_deg": "mean"}).sort_values("_pct")
            xs = work["_pct"].to_numpy(dtype=float)
            ys = work["_steer_deg"].to_numpy(dtype=float)
            mask = np.isfinite(xs) & np.isfinite(ys)
            xs = xs[mask]
            ys = ys[mask]
            if len(xs) < 4:
                self._aura_baseline_steering_cache = None
                return None
            order = np.argsort(xs)
            xs = xs[order]
            ys = ys[order]
            cache = {
                "pct": xs,
                "deg": ys,
                "source": str(source_name or "baseline_df"),
                "column": str(steering_col),
                "unit": str(unit or "radians"),
                "samples": int(len(xs)),
                "min_deg": float(np.nanmin(ys)),
                "max_deg": float(np.nanmax(ys)),
            }
            self._aura_baseline_steering_cache = cache
            return cache
        except Exception:
            self._aura_baseline_steering_cache = None
            return None

    def _aura_baseline_steering_from_cache(self, lap_pct):
        try:
            p = self._safe_overlay_pct(lap_pct, None)
            if p is None:
                return None

            def _cache_sample_count(blob):
                try:
                    if not isinstance(blob, dict):
                        return 0
                    pct_values = blob.get("pct")
                    if pct_values is None:
                        return 0
                    return int(len(pct_values))
                except Exception:
                    return 0

            cache = getattr(self, "_aura_baseline_steering_cache", None)
            if _cache_sample_count(cache) < 4:
                rebuilt = self._rebuild_aura_baseline_steering_cache(
                    getattr(self.analyzer, "active_baseline_data", None),
                    "active_baseline_data",
                )
                cache = rebuilt if isinstance(rebuilt, dict) else getattr(self, "_aura_baseline_steering_cache", None)

            if _cache_sample_count(cache) < 4:
                return None

            xs = np.asarray(cache.get("pct"), dtype=float)
            ys = np.asarray(cache.get("deg"), dtype=float)
            mask = np.isfinite(xs) & np.isfinite(ys)
            xs = xs[mask]
            ys = ys[mask]
            if len(xs) < 4:
                return None

            order = np.argsort(xs)
            xs = xs[order]
            ys = ys[order]
            x_ext = np.concatenate(([xs[-1] - 1.0], xs, [xs[0] + 1.0]))
            y_ext = np.concatenate(([ys[-1]], ys, [ys[0]]))
            deg = float(np.interp(float(p), x_ext, y_ext))
            return {
                "value": deg,
                "unit": "degrees",
                "source": str(cache.get("source") or "baseline_steering_cache"),
                "column": str(cache.get("column") or "steering"),
            }
        except Exception:
            return None


    def _baseline_steering_for_aura_at_pct(self, lap_pct):
        """Return exact baseline steering for Aura at the current lap percent.

        This is intentionally steering-only and dataframe-first. Aura's purple
        chase trace should be the baseline wheel angle at this exact point on
        the lap, not a derived track-bend guess and not a turn-transition
        heuristic. Returns None if the loaded baseline has no usable steering.
        """
        try:
            p = self._safe_overlay_pct(lap_pct, None)
            if p is None:
                return None

            cached = self._aura_baseline_steering_from_cache(p)
            if isinstance(cached, dict) and cached.get("value") not in [None, "", "--", "Unknown", "Unavailable"]:
                return cached

            # The pedal sampler already knows the common baseline aliases. Use
            # it first, but do not depend on brake/throttle columns existing.
            try:
                pedals = self._baseline_target_pedals_at_pct(p)
                if isinstance(pedals, dict) and pedals.get("steering") not in [None, "", "--", "Unknown", "Unavailable"]:
                    return {
                        "value": float(pedals.get("steering")),
                        "unit": str(pedals.get("steering_unit") or "unknown"),
                        "source": "baseline_df",
                        "column": str(pedals.get("steering_column") or "steering"),
                    }
            except Exception:
                pass

            df = getattr(self.analyzer, "active_baseline_data", None)
            if df is None or getattr(df, "empty", True):
                return None

            raw_cols = getattr(df, "columns", None)
            cols = list(raw_cols) if raw_cols is not None else []
            def _norm(name):
                return re.sub(r"[^a-z0-9]+", "", str(name or "").lower())

            pct_col = None
            for _name in ("lap_dist_pct", "LapDistPct", "lapDistPct", "lap_dist", "LapDist", "pct", "Pct"):
                if _name in cols:
                    pct_col = _name
                    break
            if pct_col is None:
                for _col in cols:
                    if _norm(_col) in {"lapdistpct", "lapdist", "lapdistancepct", "lapdistancepercent", "pct"}:
                        pct_col = _col
                        break
            if pct_col is None:
                return None

            # Prefer Valor's normalized baseline column first, then raw Garage61.
            exact_priority = [
                "steering", "Steering", "SteeringWheelAngle", "steeringWheelAngle",
                "steering_wheel_angle", "steering_angle", "steer_angle", "wheel_angle",
            ]
            candidates = []
            for wanted in exact_priority:
                if wanted in cols and wanted not in candidates:
                    candidates.append(wanted)
            for col in cols:
                n = _norm(col)
                if col in candidates:
                    continue
                if n in {"steering", "steer", "steeringwheelangle", "steeringangle", "steerangle", "wheelangle"}:
                    candidates.append(col)
                elif ("steer" in n or "steering" in n or ("wheel" in n and "angle" in n)) and not any(bad in n for bad in ("rate", "speed", "velocity", "torque")):
                    candidates.append(col)
            if not candidates:
                return None
            steering_col = candidates[0]

            work = df[[pct_col, steering_col]].copy()
            work["_pct"] = self._overlay_normalized_lap_pct_values(work[pct_col])
            work["_steering"] = pd.to_numeric(work[steering_col], errors="coerce")
            work = work[np.isfinite(work["_pct"].to_numpy(dtype=float)) & np.isfinite(work["_steering"].to_numpy(dtype=float))].copy()
            if len(work) < 4:
                return None
            work = work.groupby("_pct", as_index=False).agg({"_steering": "mean"}).sort_values("_pct")
            xs = work["_pct"].to_numpy(dtype=float)
            ys = work["_steering"].to_numpy(dtype=float)
            mask = np.isfinite(xs) & np.isfinite(ys)
            xs = xs[mask]; ys = ys[mask]
            if len(xs) < 4:
                return None
            order = np.argsort(xs); xs = xs[order]; ys = ys[order]
            x_ext = np.concatenate(([xs[-1] - 1.0], xs, [xs[0] + 1.0]))
            y_ext = np.concatenate(([ys[-1]], ys, [ys[0]]))
            value = float(np.interp(float(p), x_ext, y_ext))

            finite = ys[np.isfinite(ys)]
            unit = self._aura_steering_unit_for_column(steering_col, finite)
            return {"value": round(value, 4), "unit": unit, "source": "baseline_df", "column": str(steering_col)}
        except Exception:
            return None

    def _build_overlay_map_turns(self):
        turns_out = []
        try:
            for i, turn in enumerate(list(self._current_turns_for_map() or [])):
                if not isinstance(turn, dict):
                    continue
                name = str(turn.get("name") or turn.get("turn_name") or f"Turn {i + 1}").strip() or f"Turn {i + 1}"
                start = self._safe_overlay_pct(turn.get("start"), None)
                end = self._safe_overlay_pct(turn.get("end"), None)
                apex = self._safe_overlay_pct(turn.get("apex_center", turn.get("apex")), None)
                if apex is None and start is not None and end is not None:
                    span = (end - start) if end >= start else ((1.0 - start) + end)
                    apex = (start + span * 0.5) % 1.0
                if start is None and apex is not None:
                    start = apex
                if end is None and apex is not None:
                    end = apex
                brake_start = self._safe_overlay_pct(
                    turn.get("brake_start", turn.get("entry_start", turn.get("start"))),
                    start,
                )
                if apex is None:
                    continue
                throttle_pickup = self._safe_overlay_pct(
                    turn.get("throttle_pickup", turn.get("full_throttle_start", turn.get("exit_start", turn.get("end")))),
                    end,
                )
                throttle_out = self._safe_overlay_pct(
                    turn.get("track_out_end", turn.get("exit_end", turn.get("full_throttle_end", turn.get("end")))),
                    end,
                )
                peak_brake = self._safe_scalar_float(
                    turn.get("peak_brake_pct", turn.get("max_brake_pct", turn.get("brake_peak_pct", 0.0))),
                    0.0,
                )
                target_gear = self._safe_scalar_int(
                    turn.get("recommended_gear", turn.get("target_gear", turn.get("corner_gear", turn.get("gear", turn.get("min_gear", 0))))),
                    0,
                )
                if not target_gear:
                    target_gear = self._baseline_target_gear_for_turn_window(brake_start, throttle_out, apex) or 0
                turns_out.append({
                    "name": name,
                    "num": self._turn_number_for_overlay(turn, i),
                    "start": round(float(start if start is not None else apex), 5),
                    "apex": round(float(apex), 5),
                    "end": round(float(end if end is not None else apex), 5),
                    "brake_start": round(float(brake_start if brake_start is not None else start if start is not None else apex), 5),
                    "throttle_pickup": round(float(throttle_pickup if throttle_pickup is not None else apex), 5),
                    "throttle_out": round(float(throttle_out if throttle_out is not None else end if end is not None else apex), 5),
                    "peak_brake_pct": round(float(peak_brake), 1),
                    "recommended_gear": int(target_gear) if target_gear else None,
                    "dir": str(turn.get("dir") or turn.get("direction") or "").strip(),
                })
        except Exception:
            return []
        return turns_out

    def _build_overlay_map_geometry_points(self, max_points=180):
        """Return cached track geometry points for the overlay.

        No new SDK reads happen here. This uses the same loaded geometry/baseline
        resources already used by the Valor UI map.
        """
        try:
            cache_key = f"{self.current_track_key}|{self.current_combo_key}|{max_points}"
            if cache_key == getattr(self, "_overlay_map_cache_key", None) and getattr(self, "_overlay_map_geometry_cache", None):
                return list(self._overlay_map_geometry_cache or [])

            df = self._resolve_map_geometry()
            if df is None or getattr(df, "empty", True):
                self._overlay_map_cache_key = cache_key
                self._overlay_map_geometry_cache = []
                return []
            if not all(col in df.columns for col in ["lap_dist_pct", "x", "y"]):
                self._overlay_map_cache_key = cache_key
                self._overlay_map_geometry_cache = []
                return []

            work = df[["lap_dist_pct", "x", "y"]].copy()
            work = work.dropna()
            if work.empty:
                return []
            work["lap_dist_pct"] = work["lap_dist_pct"].astype(float) % 1.0
            work["x"] = work["x"].astype(float)
            work["y"] = work["y"].astype(float)
            work = work.sort_values("lap_dist_pct").drop_duplicates(subset=["lap_dist_pct"], keep="first")
            if len(work) > int(max_points):
                idxs = np.linspace(0, len(work) - 1, int(max_points)).astype(int)
                work = work.iloc[idxs]

            points = []
            for row in work.itertuples(index=False):
                points.append({
                    "p": round(float(row.lap_dist_pct), 5),
                    "x": round(float(row.x), 3),
                    "y": round(float(row.y), 3),
                })
            self._overlay_map_cache_key = cache_key
            self._overlay_map_geometry_cache = list(points)
            return points
        except Exception:
            return []

    def _refresh_overlay_map_car_cache(self, tel, max_cars=12):
        """Build nearby-car dots for the overlay map from existing iRacing arrays.

        O33: pass/got-passed handoff hardening.
        The map is most fragile exactly when a car crosses our relative zero point:
        behind -> alongside -> ahead, or ahead -> alongside -> behind. During that
        moment iRacing can briefly flip order, surface values, or gap arrays. Keep
        a short validated handoff cache so the maps do not freeze/drop cars during
        the pass transition.
        """
        try:
            now = time.time()
            if (now - float(getattr(self, "_last_overlay_car_cache_refresh", 0.0) or 0.0)) < 0.05:
                return list(getattr(self, "_overlay_map_car_cache", []) or [])
            self._last_overlay_car_cache_refresh = now

            tel = tel if isinstance(tel, dict) else {}
            my_idx = self._safe_scalar_int(tel.get("player_car_idx", -1), -1)
            if my_idx < 0:
                try:
                    my_idx = self._safe_scalar_int(self.telemetry.safe_get('PlayerCarIdx', -1), -1)
                except Exception:
                    my_idx = -1

            rc = self.telemetry.get_racecraft_data()
            dist_pcts = rc.get('CarIdxLapDistPct') or []
            laps = rc.get('CarIdxLap') or []
            track_surfaces = rc.get('CarIdxTrackSurface') or []
            positions = rc.get('CarIdxPosition') or []
            class_positions = rc.get('CarIdxClassPosition') or []
            on_pit = rc.get('CarIdxOnPitRoad') or []

            if not dist_pcts or my_idx < 0 or my_idx >= len(dist_pcts):
                self._overlay_map_car_cache = []
                return []

            handoff = getattr(self, "_overlay_map_handoff_cache", None)
            if not isinstance(handoff, dict):
                handoff = {}
                self._overlay_map_handoff_cache = handoff

            my_pct = self._safe_overlay_pct(dist_pcts[my_idx], self._safe_overlay_pct(tel.get("lap_dist_pct"), 0.0)) or 0.0
            my_lap = self._safe_scalar_int(laps[my_idx], self._safe_scalar_int(tel.get("lap", 0), 0)) if my_idx < len(laps) else self._safe_scalar_int(tel.get("lap", 0), 0)
            my_class = self.driver_classes.get(my_idx, -1)

            def _surface_value(idx):
                try:
                    surf = track_surfaces[idx] if idx < len(track_surfaces) else None
                    if isinstance(surf, (list, tuple)):
                        surf = surf[0] if surf else None
                    return int(surf) if surf is not None else None
                except Exception:
                    return None

            def _recent_handoff(idx, ttl=1.25):
                try:
                    row = handoff.get(int(idx))
                    if not isinstance(row, dict):
                        return None
                    if now - float(row.get("_t", 0.0) or 0.0) <= float(ttl):
                        return dict(row)
                except Exception:
                    pass
                return None

            def _active(idx):
                if idx == my_idx:
                    return False
                try:
                    if idx < len(on_pit) and bool(on_pit[idx]):
                        return False
                except Exception:
                    pass
                surf = _surface_value(idx)
                # Surface can flicker during a side-by-side pass. Reject obvious
                # non-world values only when we do not have a recent validated row.
                if surf in {-1, 0, 1} and _recent_handoff(idx) is None:
                    return False
                return True

            def _signed_local_delta(other_pct):
                d = float(other_pct) - float(my_pct)
                if d > 0.5:
                    d -= 1.0
                elif d < -0.5:
                    d += 1.0
                return d

            rows = []
            present = set()
            for idx in range(len(dist_pcts)):
                try:
                    if not _active(idx):
                        continue
                    other_pct = self._safe_overlay_pct(dist_pcts[idx], None)
                    if other_pct is None:
                        continue
                    other_lap = self._safe_scalar_int(laps[idx], my_lap) if idx < len(laps) else my_lap
                    raw_lap_delta = int(other_lap) - int(my_lap)
                    local_delta = _signed_local_delta(other_pct)
                    if abs(raw_lap_delta) > 2 and _recent_handoff(idx) is None:
                        continue
                    same_class = bool(my_class not in [None, -1] and self.driver_classes.get(idx, -2) == my_class)
                    abs_local = abs(float(local_delta))
                    if abs_local <= 0.008:
                        role = "battle"
                    else:
                        role = "ahead" if local_delta > 0 else "behind"
                    if same_class and abs_local <= 0.065 and abs(raw_lap_delta) <= 1:
                        role = "battle"
                    elif not same_class:
                        role = "traffic"
                    pos = self._safe_scalar_int(positions[idx], 0) if idx < len(positions) else 0
                    class_pos = self._safe_scalar_int(class_positions[idx], 0) if idx < len(class_positions) else 0
                    row = {
                        "car_idx": int(idx),
                        "lap_dist_pct": round(float(other_pct), 5),
                        "local_delta_laps": round(float(local_delta), 5),
                        "raw_lap_delta": int(raw_lap_delta),
                        "same_class": bool(same_class),
                        "role": role,
                        "position": int(pos) if pos else None,
                        "class_position": int(class_pos) if class_pos else None,
                        "handoff": bool(abs_local <= 0.010),
                    }
                    rows.append(row)
                    present.add(int(idx))
                    cached = dict(row)
                    cached["_t"] = now
                    handoff[int(idx)] = cached
                except Exception:
                    stale = _recent_handoff(idx)
                    if stale is not None:
                        stale["handoff"] = True
                        stale["stale"] = True
                        rows.append(stale)
                        present.add(int(idx))
                    continue

            # Keep recently valid cars alive through the relative handoff. This is
            # short enough to avoid inventing traffic, but long enough to cover the
            # pass/got-passed transition where the SDK arrays can briefly wobble.
            for idx, stale in list(handoff.items()):
                try:
                    if idx in present:
                        continue
                    age = now - float(stale.get("_t", 0.0) or 0.0)
                    if age <= 1.25:
                        row = dict(stale)
                        row["handoff"] = True
                        row["stale"] = True
                        rows.append(row)
                    elif age > 3.0:
                        handoff.pop(idx, None)
                except Exception:
                    continue

            rows.sort(key=lambda r: (
                0 if r.get("role") == "battle" else 1 if r.get("same_class") else 2,
                abs(float(r.get("local_delta_laps") or 0.0)),
                1 if r.get("stale") else 0,
            ))
            out = rows[:max(0, int(max_cars))]
            for r in out:
                r.pop("_t", None)
            self._overlay_map_car_cache = list(out)
            return out
        except Exception:
            return list(getattr(self, "_overlay_map_car_cache", []) or [])

    def _build_overlay_map_packet(self, tel):
        try:
            tel = tel if isinstance(tel, dict) else {}
            # Keep the normal track-map packet independent from Aura/Coach.
            # The previous Aura pedal pass accidentally referenced ``coach`` here,
            # which can break the standalone track map before the coach packet exists.
            lap_pct = self._safe_overlay_pct(tel.get("lap_dist_pct", getattr(self, "last_lap_dist_pct", 0.0)), 0.0) or 0.0
            turns = self._build_overlay_map_turns()
            target_turn = "--"
            try:
                if self.school_focus:
                    target_turn = str(self.school_focus.get("turn_name") or self.school_focus.get("corner") or "--")
            except Exception:
                target_turn = "--"
            current_turn = None
            try:
                if turns:
                    for t in turns:
                        st = float(t.get("start", 0.0)); en = float(t.get("end", 0.0))
                        if (st <= en and st <= lap_pct <= en) or (st > en and (lap_pct >= st or lap_pct <= en)):
                            current_turn = t.get("name")
                            break
            except Exception:
                current_turn = None

            target_fix = ""
            try:
                if self.school_focus and target_turn and target_turn != "--":
                    target_fix = str(self._main_fix_call(dict(self.school_focus)) or "").strip()
                    if target_fix:
                        target_fix = target_fix[0].upper() + target_fix[1:] if len(target_fix) > 1 else target_fix.upper()
            except Exception:
                target_fix = ""

            player_car_idx = self._safe_scalar_int(tel.get("player_car_idx", -1), -1)
            if player_car_idx < 0:
                try:
                    player_car_idx = self._safe_scalar_int(self.telemetry.safe_get('PlayerCarIdx', -1), -1)
                except Exception:
                    player_car_idx = -1

            return {
                "enabled": True,
                "track_name": str(getattr(self, "human_track_name", "the track") or "the track"),
                "track_key": str(getattr(self, "current_track_key", "unknown") or "unknown"),
                "combo_key": str(getattr(self, "current_combo_key", "unknown") or "unknown"),
                "player_car_idx": int(player_car_idx) if player_car_idx >= 0 else None,
                "lap_dist_pct": round(float(lap_pct), 5),
                "lap": self._safe_scalar_int(tel.get("lap", self.last_lap_num), self.last_lap_num),
                "target_turn": target_turn or "--",
                "target_fix": target_fix or "",
                "current_turn": current_turn or "--",
                "turns": turns,
                "geometry": self._build_overlay_map_geometry_points(max_points=180),
                "cars": self._refresh_overlay_map_car_cache(
                    tel,
                    max_cars=(24 if any(k in str(getattr(self, "session_type", "") or "").lower() for k in ("practice", "warmup", "test", "qual")) else 12),
                ),
            }
        except Exception:
            return {"enabled": True, "track_name": "the track", "turns": [], "geometry": [], "cars": []}

    def _update_overlay_map(self, tel):
        """Push map state into the overlay using already-loaded Valor map data.

        O30: packets can move faster because the overlay map no longer full-redraws every packet.
        """
        try:
            overlay = getattr(self, "overlay", None)
            if overlay is None or not hasattr(overlay, "update_map_packet"):
                return
            now = time.time()
            # O12: smoother external map cursor. This still does not add SDK reads;
            # it only republishes the current telemetry snapshot that Valor already has.
            if (now - float(getattr(self, "_last_overlay_map_update", 0.0) or 0.0)) < 0.033:
                return
            self._last_overlay_map_update = now
            overlay.update_map_packet(self._build_overlay_map_packet(tel))
        except Exception:
            pass

    def _build_overlay_radar_packet(self, tel):
        """Build the Threat Radar packet from validated relative data plus iRacing spotter side state.

        O19 rule:
        - Radar is no longer just a vertical ahead/behind line.
        - Multiple nearby cars are sent when validated by CarIdxEstTime/LapDistPct.
        - Left/right/space comes from iRacing CarLeftRight/spotter state, not guessed from lap distance.
        - If exact lateral identity is not available, the overlay shows side occupancy as a cockpit-space layer
          while the rival icons remain longitudinal/gap-based.
        """
        try:
            tel = tel if isinstance(tel, dict) else {}
            lap_pct = self._safe_overlay_pct(tel.get("lap_dist_pct", self.last_lap_dist_pct), 0.0) or 0.0

            def _spotter_side_packet():
                raw = tel.get("spotter", None)
                if raw in [None, ""]:
                    try:
                        raw = self.telemetry.safe_get("CarLeftRight", 1)
                    except Exception:
                        raw = 1
                try:
                    state = int(raw[0] if isinstance(raw, (list, tuple)) and raw else raw)
                except Exception:
                    state = 1

                # iRacing common mapping: 1 clear, 2 left, 3 right, 4 both.
                # Some wrappers/enums may expose extra two-cars-left/right states; keep those meaningful.
                left = state in {2, 4, 5}
                right = state in {3, 4, 6}
                if left and right:
                    label = "BOTH SIDES"
                    callout = "CARS BOTH SIDES"
                elif left:
                    label = "LEFT OCCUPIED"
                    callout = "CAR LEFT"
                elif right:
                    label = "RIGHT OCCUPIED"
                    callout = "CAR RIGHT"
                else:
                    label = "CLEAR"
                    callout = "SPACE CLEAR"
                return {
                    "raw": state,
                    "left": bool(left),
                    "right": bool(right),
                    "clear_left": not bool(left),
                    "clear_right": not bool(right),
                    "label": label,
                    "callout": callout,
                }

            side_state = _spotter_side_packet()

            def _empty(summary="Radar waiting for relative data", source="none"):
                return {
                    "enabled": True,
                    "mode": "cruise",
                    "lap_dist_pct": round(float(lap_pct), 5),
                    "lap": self._safe_scalar_int(tel.get("lap", self.last_lap_num), self.last_lap_num),
                    "position": self._safe_scalar_int(tel.get("position", 0), 0) or None,
                    "class_position": self._safe_scalar_int(tel.get("position_class", 0), 0) or None,
                    "rivals": [],
                    "corner_mode": None,
                    "summary": summary,
                    "truth_mode": "validated_relative_space",
                    "source": source,
                    "identity_known": False,
                    "side_state": side_state,
                }

            if not bool(tel.get("is_on_track", False)):
                return _empty("Radar waiting for on-track state", "on_track_gate")

            try:
                rc = self.telemetry.get_racecraft_data() or {}
            except Exception:
                rc = {}

            def _get_array(name):
                arr = rc.get(name)
                if arr is None or arr == []:
                    try:
                        arr = self.telemetry.safe_get(name, []) or []
                    except Exception:
                        arr = []
                try:
                    return list(arr)
                except Exception:
                    return []

            my_idx = self._safe_scalar_int(tel.get("player_car_idx", -1), -1)
            if my_idx < 0:
                try:
                    my_idx = self._safe_scalar_int(self.telemetry.safe_get("PlayerCarIdx", -1), -1)
                except Exception:
                    my_idx = -1
            if my_idx < 0:
                return _empty("Radar waiting for player car index", "player_idx")

            dist_pcts = _get_array("CarIdxLapDistPct")
            laps = _get_array("CarIdxLap")
            est_times = _get_array("CarIdxEstTime")
            surfaces = _get_array("CarIdxTrackSurface")
            positions = _get_array("CarIdxPosition")
            class_positions = _get_array("CarIdxClassPosition")
            on_pit = _get_array("CarIdxOnPitRoad")
            f2_arr = _get_array("CarIdxF2Time")
            b2_arr = _get_array("CarIdxB2Time")

            if my_idx >= max(len(dist_pcts), len(est_times), len(f2_arr), len(b2_arr), 1):
                return _empty("Radar waiting for valid relative arrays", "array_bounds")

            # Estimate lap duration only for converting physical separation into seconds when EstTime is not populated.
            ref_lap = 0.0
            for candidate in (
                tel.get("last_lap_time"),
                getattr(self, "last_lap_time", 0.0),
                getattr(self, "best_lap_time", 0.0),
            ):
                try:
                    val = float(candidate)
                    if 20.0 <= val <= 600.0:
                        ref_lap = val
                        break
                except Exception:
                    pass
            if ref_lap <= 0.0:
                try:
                    trace = self._baseline_delta_trace_for_current_combo()
                    if trace:
                        ref_lap = float(trace[-1].get("t", 0.0) or 0.0)
                except Exception:
                    ref_lap = 0.0
            if ref_lap <= 0.0:
                ref_lap = 90.0

            my_pct = self._safe_overlay_pct(tel.get("lap_dist_pct", None), None)
            if my_pct is None and my_idx < len(dist_pcts):
                my_pct = self._safe_overlay_pct(dist_pcts[my_idx], None)
            if my_pct is None:
                return _empty("Radar waiting for player lap position", "player_pct")
            my_pct = float(my_pct)
            my_est = self._safe_scalar_float(est_times[my_idx], 0.0) if my_idx < len(est_times) else 0.0
            my_lap = self._safe_scalar_int(tel.get("lap", self.last_lap_num), self.last_lap_num)
            if my_idx < len(laps):
                my_lap = self._safe_scalar_int(laps[my_idx], my_lap)
            my_class = self.driver_classes.get(my_idx, -1)

            def _safe_gap_from_array(arr):
                try:
                    if my_idx < 0 or my_idx >= len(arr):
                        return -1.0
                    g = self._safe_scalar_float(arr[my_idx], -1.0)
                    if 0.05 <= float(g) <= 12.0:
                        return float(g)
                except Exception:
                    pass
                return -1.0

            def _surface_value(idx):
                try:
                    if idx >= len(surfaces):
                        return None
                    v = surfaces[idx]
                    if isinstance(v, (list, tuple)) and v:
                        v = v[0]
                    return int(v)
                except Exception:
                    return None

            def _is_car_active(idx):
                if idx == my_idx:
                    return False
                try:
                    if idx < len(on_pit) and bool(on_pit[idx]):
                        return False
                except Exception:
                    pass
                pct = self._safe_overlay_pct(dist_pcts[idx], None) if idx < len(dist_pcts) else None
                est = self._safe_scalar_float(est_times[idx], 0.0) if idx < len(est_times) else 0.0
                if pct is None and est <= 0.0:
                    return False
                surf = _surface_value(idx)
                # Keep permissive enough for live sessions, but reject obvious not-in-world values.
                if surf is not None and surf in {-1, 0, 1}:
                    return False
                return True

            def _local_delta_pct(other_pct):
                d = float(other_pct) - float(my_pct)
                if d > 0.5:
                    d -= 1.0
                elif d < -0.5:
                    d += 1.0
                return d

            def _gap_from_est_or_pct(idx, other_pct):
                """Return signed gap: negative = ahead, positive = behind."""
                try:
                    if my_est > 0.0 and idx < len(est_times):
                        other_est = self._safe_scalar_float(est_times[idx], 0.0)
                        if other_est > 0.0:
                            delta = float(other_est) - float(my_est)
                            half = max(20.0, float(ref_lap) * 0.5)
                            if delta > half:
                                delta -= float(ref_lap)
                            elif delta < -half:
                                delta += float(ref_lap)
                            return -float(delta), "est_time"
                except Exception:
                    pass
                try:
                    d_pct = _local_delta_pct(other_pct)
                    return -float(d_pct) * float(ref_lap), "lap_dist"
                except Exception:
                    return 0.0, "none"

            def _trend_for(key, abs_gap):
                now = time.time()
                trend = "stable"
                closure_rate = 0.0
                try:
                    hist = self._overlay_radar_gap_history.get(key) if isinstance(getattr(self, "_overlay_radar_gap_history", None), dict) else None
                    if hist:
                        prev_abs = float(hist.get("abs_gap", abs_gap) or abs_gap)
                        prev_t = float(hist.get("t", now) or now)
                        dt = max(0.25, now - prev_t)
                        closure_rate = (prev_abs - float(abs_gap)) / dt
                        if closure_rate > 0.035:
                            trend = "closing"
                        elif closure_rate < -0.035:
                            trend = "falling"
                    self._overlay_radar_gap_history[key] = {"abs_gap": float(abs_gap), "t": now}
                except Exception:
                    pass
                return trend, closure_rate

            def _label_for(idx, fallback):
                try:
                    pos = self._safe_scalar_int(positions[idx], 0) if idx < len(positions) else 0
                    if pos > 0:
                        return f"P{pos}"
                    cpos = self._safe_scalar_int(class_positions[idx], 0) if idx < len(class_positions) else 0
                    if cpos > 0:
                        return f"C{cpos}"
                except Exception:
                    pass
                return fallback

            candidates = []
            n = max(len(dist_pcts), len(est_times), len(positions), len(class_positions))
            for idx in range(n):
                if not _is_car_active(idx):
                    continue
                other_pct = self._safe_overlay_pct(dist_pcts[idx], None) if idx < len(dist_pcts) else None
                if other_pct is None:
                    continue
                signed_gap, source = _gap_from_est_or_pct(idx, other_pct)
                if source == "none":
                    continue
                abs_gap = abs(float(signed_gap))
                if not (0.05 <= abs_gap <= 8.0):
                    continue

                try:
                    other_lap = self._safe_scalar_int(laps[idx], my_lap) if idx < len(laps) else my_lap
                    raw_lap_delta = int(other_lap) - int(my_lap)
                except Exception:
                    raw_lap_delta = 0

                same_class = bool(my_class not in [None, -1] and self.driver_classes.get(idx, -2) == my_class)
                # Keep lapped/multiclass cars only when they are physically relevant.
                lapped = bool(abs(raw_lap_delta) >= 1 and not same_class)
                if lapped and abs_gap > 3.0:
                    continue

                if abs_gap <= 0.65 and (side_state.get("left") or side_state.get("right")):
                    role = "alongside"
                else:
                    role = "ahead" if float(signed_gap) < 0.0 else "behind"

                trend, closure = _trend_for(f"car_{int(idx)}", abs_gap)
                threat = "none"
                if role == "alongside":
                    threat = "side"
                elif role == "behind" and not lapped:
                    if abs_gap <= 0.80 and trend == "closing":
                        threat = "high"
                    elif abs_gap <= 1.35:
                        threat = "medium"

                pos = self._safe_scalar_int(positions[idx], 0) if idx < len(positions) else 0
                class_pos = self._safe_scalar_int(class_positions[idx], 0) if idx < len(class_positions) else 0
                candidates.append({
                    "car_idx": int(idx),
                    "label": _label_for(idx, "CAR"),
                    "gap_signed_sec": round(float(signed_gap), 3),
                    "gap_abs_sec": round(float(abs_gap), 3),
                    "role": role,
                    "same_class": bool(same_class),
                    "lapped": bool(lapped),
                    "trend": trend,
                    "closure_rate": round(float(closure), 3),
                    "threat_level": threat,
                    "side": 0.0,
                    "side_label": "",
                    "position": int(pos) if pos else None,
                    "class_position": int(class_pos) if class_pos else None,
                    "stint_label": "REL",
                    "identity_known": True,
                    "source": source,
                    "raw_lap_delta": int(raw_lap_delta),
                })

            # Assign side display ONLY from the spotter state. Do not infer lateral position from lap distance.
            alongside = [c for c in candidates if c.get("role") == "alongside"]
            alongside.sort(key=lambda r: float(r.get("gap_abs_sec") or 99.0))
            if side_state.get("left") and side_state.get("right"):
                for i, c in enumerate(alongside):
                    c["side"] = -1.0 if i % 2 == 0 else 1.0
                    c["side_label"] = "LEFT" if c["side"] < 0 else "RIGHT"
            elif side_state.get("left"):
                for c in alongside:
                    c["side"] = -1.0
                    c["side_label"] = "LEFT"
            elif side_state.get("right"):
                for c in alongside:
                    c["side"] = 1.0
                    c["side_label"] = "RIGHT"

            # If array candidate path is empty, fall back to official F2/B2 markers.
            if not candidates:
                f2 = _safe_gap_from_array(f2_arr)
                b2 = _safe_gap_from_array(b2_arr)
                for role, gap in (("ahead", f2), ("behind", b2)):
                    if gap <= 0.0:
                        continue
                    signed = -gap if role == "ahead" else gap
                    trend, closure = _trend_for(f"official_{role}", gap)
                    threat = "none"
                    if role == "behind":
                        if gap <= 0.80 and trend == "closing":
                            threat = "high"
                        elif gap <= 1.35:
                            threat = "medium"
                    candidates.append({
                        "car_idx": None,
                        "label": "AHEAD" if role == "ahead" else "BEHIND",
                        "gap_signed_sec": round(float(signed), 3),
                        "gap_abs_sec": round(float(gap), 3),
                        "role": role,
                        "same_class": None,
                        "lapped": False,
                        "trend": trend,
                        "closure_rate": round(float(closure), 3),
                        "threat_level": threat,
                        "side": 0.0,
                        "side_label": "",
                        "position": None,
                        "class_position": None,
                        "stint_label": "REL",
                        "identity_known": False,
                        "source": "official_f2_b2",
                    })

            if not candidates:
                return _empty("No validated nearby car", "validated_relative")

            # Keep multiple cars: closest physical threats first, but preserve a spread of ahead/behind/side.
            candidates.sort(key=lambda r: (
                0 if r.get("role") == "alongside" else 1,
                float(r.get("gap_abs_sec") or 99.0),
                0 if r.get("same_class") else 1,
            ))
            rivals = []
            for bucket in ("alongside", "behind", "ahead"):
                for r in candidates:
                    if r.get("role") == bucket and r not in rivals:
                        rivals.append(r)
                    if len(rivals) >= 8:
                        break
                if len(rivals) >= 8:
                    break
            if len(rivals) < 8:
                for r in candidates:
                    if r not in rivals:
                        rivals.append(r)
                    if len(rivals) >= 8:
                        break

            # Corner warning from closest validated rear/side threat.
            corner_mode = None
            try:
                rear_pool = [r for r in rivals if r.get("role") in {"behind", "alongside"} and r.get("threat_level") in {"high", "medium", "side"}]
                rear_pool.sort(key=lambda r: float(r.get("gap_abs_sec") or 99.0))
                rear_threat = rear_pool[0] if rear_pool else None
                if rear_threat:
                    turns = self._build_overlay_map_turns()
                    for t in turns or []:
                        bs = self._safe_overlay_pct(t.get("brake_start", t.get("start")), None)
                        if bs is None:
                            continue
                        dist = self._overlay_forward_pct(lap_pct, bs)
                        brake_required = float(t.get("target_brake_pct") or t.get("peak_brake_pct") or 0.0) > 4.0 or bool(t.get("brake_required", False))
                        if brake_required and 0.0 <= dist <= 0.075:
                            turn_num = t.get("num") or t.get("name") or "--"
                            corner_mode = {
                                "turn": turn_num,
                                "turn_name": t.get("name") or f"Turn {turn_num}",
                                "attacker": rear_threat.get("label") or "CAR BEHIND",
                                "gap_sec": rear_threat.get("gap_abs_sec"),
                                "advice": "HOLD SPACE" if rear_threat.get("role") == "alongside" else "DEFEND CLEAN" if rear_threat.get("threat_level") == "high" else "WATCH MIRRORS",
                                "source": rear_threat.get("source"),
                            }
                            rear_threat["attack_turn"] = turn_num
                            break
            except Exception:
                corner_mode = None

            mode = "side" if (side_state.get("left") or side_state.get("right")) else "corner" if corner_mode else "cruise"
            closest = sorted(rivals, key=lambda r: float(r.get("gap_abs_sec") or 99.0))[0]
            if side_state.get("left") or side_state.get("right"):
                summary = side_state.get("callout", "SIDE")
            else:
                role = str(closest.get("role") or "car").upper()
                trend = str(closest.get("trend") or "stable").upper()
                summary = f"{closest.get('label', 'CAR')} {role} · {closest.get('gap_abs_sec', 0):.1f}s · {trend}"

            return {
                "enabled": True,
                "mode": mode,
                "lap_dist_pct": round(float(lap_pct), 5),
                "lap": self._safe_scalar_int(tel.get("lap", self.last_lap_num), self.last_lap_num),
                "position": self._safe_scalar_int(tel.get("position", 0), 0) or None,
                "class_position": self._safe_scalar_int(tel.get("position_class", 0), 0) or None,
                "rivals": rivals[:8],
                "corner_mode": corner_mode,
                "summary": summary,
                "truth_mode": "validated_relative_space",
                "source": "caridx_esttime_lapdist_spotter",
                "identity_known": any(bool(r.get("identity_known")) for r in rivals),
                "side_state": side_state,
            }
        except Exception:
            return {
                "enabled": True,
                "mode": "cruise",
                "rivals": [],
                "corner_mode": None,
                "summary": "Radar unavailable",
                "truth_mode": "validated_relative_space",
                "side_state": {"raw": 1, "left": False, "right": False, "clear_left": True, "clear_right": True, "label": "CLEAR", "callout": "SPACE CLEAR"},
            }

    def _update_overlay_radar(self, tel):
        """Push threat radar state into the overlay without direct overlay SDK reads."""
        try:
            overlay = getattr(self, "overlay", None)
            if overlay is None or not hasattr(overlay, "update_radar_packet"):
                return
            now = time.time()
            # Radar can be fluid, but the racecraft packet does not need pedal-level cadence.
            # O32: feed radar at about 30 Hz. This keeps the truth/filtering logic
            # unchanged while making the HUD feel more immediate.
            if (now - float(getattr(self, "_last_overlay_radar_update", 0.0) or 0.0)) < (1.0 / 30.0):
                return
            self._last_overlay_radar_update = now
            packet = self._build_overlay_radar_packet(tel)
            self._last_overlay_radar_packet = packet if isinstance(packet, dict) else {}
            overlay.update_radar_packet(packet)
        except Exception:
            pass


    def _build_overlay_field_packet(self, tel):
        """Build the Valor Race Board / Battle Board field packet.

        This follows the Claude mockup concept without making the overlay touch
        iRacing directly. Lap-distance road order is the primary Race Board
        truth because official iRacing scoring can lag until line crossings.
        Official scoring is preserved separately for diagnostics/tags.
        """
        try:
            tel = tel if isinstance(tel, dict) else {}
            session_type_text = str(getattr(self, "session_type", "") or "")
            session_l = session_type_text.strip().lower()
            practice_like = bool(any(k in session_l for k in ("practice", "warmup", "test")))
            qual_like = bool("qual" in session_l)
            race_like = bool("race" in session_l)
            time_rank_session = bool(practice_like or qual_like)
            pre_green = bool(race_like and self._is_pre_green_race_state(tel))
            # Do not blank the field overlays just because the player is not actively
            # driving. In online practice and Film Room, iRacing can still expose
            # live DriverInfo/CarIdx arrays, and the Timing Board should keep showing
            # the lobby's fastest laps and relative cars. If the arrays are missing,
            # the normal row-building path below will return a waiting summary.

            try:
                rc = self.telemetry.get_racecraft_data() or {}
            except Exception:
                rc = {}

            def _get_array(name):
                arr = rc.get(name)
                if arr is None or arr == []:
                    try:
                        arr = self.telemetry.safe_get(name, []) or []
                    except Exception:
                        arr = []
                try:
                    return list(arr)
                except Exception:
                    return []

            def _driver_map():
                """Return DriverInfo keyed by CarIdx with true iRacing iR/SR when available."""
                try:
                    info = self.telemetry.safe_get("DriverInfo", {}) or {}
                    drivers = info.get("Drivers", []) if isinstance(info, dict) else []
                except Exception:
                    drivers = []

                def _parse_irating(value):
                    try:
                        if value in [None, "", "--", "Unknown", "Unavailable"]:
                            return None
                        txt = re.sub(r"[^0-9]", "", str(value))
                        if not txt:
                            return None
                        out = int(txt)
                        return out if out > 0 else None
                    except Exception:
                        return None

                def _license_class_from_level(level):
                    try:
                        lvl = int(float(level))
                    except Exception:
                        return ""
                    if lvl >= 21:
                        return "P"
                    if lvl >= 17:
                        return "A"
                    if lvl >= 13:
                        return "B"
                    if lvl >= 9:
                        return "C"
                    if lvl >= 5:
                        return "D"
                    if lvl >= 1:
                        return "R"
                    return ""

                def _license_string(d):
                    try:
                        # iRacing usually exposes a ready-made string like "A 4.12".
                        for key in ("LicString", "LicenseString"):
                            text = str(d.get(key) or "").strip()
                            if text and text.lower() not in {"none", "unknown", "unavailable"}:
                                return text[:8]

                        cls = _license_class_from_level(d.get("LicLevel"))
                        if not cls:
                            return ""
                        sub = d.get("LicSubLevel")
                        try:
                            sub_val = float(sub)
                            # SDK sublevel is commonly 0-499. Convert to 0.00-4.99.
                            if sub_val > 10.0:
                                sub_val = sub_val / 100.0
                            sub_val = max(0.0, min(4.99, sub_val))
                            return f"{cls} {sub_val:.2f}"
                        except Exception:
                            return cls
                    except Exception:
                        return ""

                out = {}
                for d in drivers or []:
                    try:
                        idx = self._safe_scalar_int(d.get("CarIdx", -1), -1)
                        if idx < 0:
                            continue
                        name = str(d.get("AbbrevName") or d.get("Initials") or d.get("UserName") or f"CAR {idx}").strip()
                        name = re.sub(r"\s+", " ", name)
                        if not name:
                            name = f"CAR {idx}"
                        number = str(d.get("CarNumber") or d.get("CarNumberRaw") or idx).strip()
                        irating = None
                        for ir_key in ("IRating", "iRating", "Irating", "IRatingStr", "iRatingStr"):
                            irating = _parse_irating(d.get(ir_key))
                            if irating is not None:
                                break
                        class_id = d.get("CarClassID")
                        name_probe = " ".join(str(d.get(k) or "") for k in ("UserName", "AbbrevName", "Initials", "CarClassName", "CarClassShortName", "CarScreenName", "CarPath"))
                        pace_probe = name_probe.lower()
                        is_pace_car = bool(
                            d.get("IsPaceCar") or d.get("CarIsPaceCar") or d.get("PaceCar")
                            or "pace car" in pace_probe
                            or "safety car" in pace_probe
                        )
                        out[idx] = {
                            "car_idx": idx,
                            "name": name,
                            "car_number": number,
                            "irating": irating,
                            "license": _license_string(d),
                            "license_level": d.get("LicLevel"),
                            "license_sub_level": d.get("LicSubLevel"),
                            "class_id": class_id,
                            "car_class": str(d.get("CarClassShortName") or d.get("CarClassName") or "").strip(),
                            "club": str(d.get("ClubName") or "").strip(),
                            "division": str(d.get("DivisionName") or "").strip(),
                            "is_pace_car": bool(is_pace_car),
                        }
                    except Exception:
                        continue
                return out

            my_idx = self._safe_scalar_int(tel.get("player_car_idx", -1), -1)
            if my_idx < 0:
                try:
                    my_idx = self._safe_scalar_int(self.telemetry.safe_get("PlayerCarIdx", -1), -1)
                except Exception:
                    my_idx = -1

            dist_pcts = _get_array("CarIdxLapDistPct")
            laps = _get_array("CarIdxLap")
            positions = _get_array("CarIdxPosition")
            class_positions = _get_array("CarIdxClassPosition")
            on_pit = _get_array("CarIdxOnPitRoad")
            surfaces = _get_array("CarIdxTrackSurface")
            best_laps = _get_array("CarIdxBestLapTime")
            last_laps = _get_array("CarIdxLastLapTime")
            est_times = _get_array("CarIdxEstTime")
            drivers_by_idx = _driver_map()

            # O38: separate true current-session memory from stale iRacing
            # DriverInfo shells. This lets a departed driver with a real lap stay
            # on the board, while old untimed names from before Valor connected
            # disappear.
            try:
                seen_session_key = "|".join([
                    str(getattr(self, "last_session_num", -1)),
                    str(getattr(self, "current_track_key", "unknown") or "unknown"),
                    str(getattr(self, "current_combo_key", "unknown") or "unknown"),
                    str(session_type_text or ""),
                ])
                if seen_session_key != getattr(self, "_overlay_field_seen_session_key", None):
                    self._overlay_field_seen_rows = {}
                    self._overlay_field_pair_gap_history = {}
                    self._overlay_field_seen_session_key = seen_session_key
                seen_rows = getattr(self, "_overlay_field_seen_rows", {})
                if not isinstance(seen_rows, dict):
                    seen_rows = {}
                    self._overlay_field_seen_rows = seen_rows
            except Exception:
                seen_rows = {}

            if my_idx < 0:
                return {"enabled": True, "mode": "waiting", "standings": [], "relative": [], "summary": "Race Board waiting for player car index"}

            my_pct = self._safe_overlay_pct(tel.get("lap_dist_pct", None), None)
            if my_pct is None and my_idx < len(dist_pcts):
                my_pct = self._safe_overlay_pct(dist_pcts[my_idx], None)
            if my_pct is None:
                my_pct = 0.0
            my_lap = self._safe_scalar_int(tel.get("lap", self.last_lap_num), self.last_lap_num)
            if 0 <= my_idx < len(laps):
                my_lap = self._safe_scalar_int(laps[my_idx], my_lap)
            my_progress = float(my_lap) + float(my_pct)
            my_class = self.driver_classes.get(my_idx, None)
            my_position = self._safe_scalar_int(tel.get("position", 0), 0)
            if my_position <= 0 and my_idx < len(positions):
                my_position = self._safe_scalar_int(positions[my_idx], 0)
            my_class_position = self._safe_scalar_int(tel.get("position_class", 0), 0)
            if my_class_position <= 0 and my_idx < len(class_positions):
                my_class_position = self._safe_scalar_int(class_positions[my_idx], 0)

            ref_lap = 0.0
            for candidate in (tel.get("last_lap_time"), getattr(self, "last_lap_time", 0.0), getattr(self, "best_lap_time", 0.0)):
                try:
                    val = float(candidate)
                    if 20.0 <= val <= 600.0:
                        ref_lap = val
                        break
                except Exception:
                    pass
            if ref_lap <= 0.0:
                try:
                    trace = self._baseline_delta_trace_for_current_combo()
                    if trace:
                        ref_lap = float(trace[-1].get("t", 0.0) or 0.0)
                except Exception:
                    ref_lap = 0.0
            if ref_lap <= 0.0:
                ref_lap = 90.0

            def _scalar(arr, idx, default=None):
                try:
                    if idx < 0 or idx >= len(arr):
                        return default
                    v = arr[idx]
                    if isinstance(v, (list, tuple)):
                        v = v[0] if v else default
                    return v
                except Exception:
                    return default

            def _safe_time(arr, idx):
                try:
                    v = self._safe_scalar_float(_scalar(arr, idx, 0.0), 0.0)
                    return round(float(v), 3) if v and v > 0.0 and v < 1000.0 else None
                except Exception:
                    return None

            def _surface(idx):
                try:
                    return int(self._safe_scalar_int(_scalar(surfaces, idx, -1), -1))
                except Exception:
                    return -1

            def _has_timing_idx(idx):
                try:
                    return _safe_time(best_laps, idx) is not None or _safe_time(last_laps, idx) is not None
                except Exception:
                    return False

            def _live_surface_idx(idx):
                try:
                    # SDK wrappers differ: 2/3/4 can represent pit stall,
                    # approaching pit/track, and on-track. Treat all useful
                    # in-world values as live so practice cars do not vanish.
                    return _surface(idx) in {2, 3, 4} or bool(_scalar(on_pit, idx, False))
                except Exception:
                    return False

            def _active_for_board(idx, position):
                if idx < 0:
                    return False
                live_now = _live_surface_idx(idx)
                has_timing = _has_timing_idx(idx)
                if live_now or has_timing:
                    return True
                # Race/gridding can legitimately have scoring before useful lap
                # timing. Practice/qual DriverInfo can carry stale shells, so do
                # not keep position-only rows there.
                if (race_like or pre_green) and position and int(position) > 0:
                    return True
                try:
                    seen = seen_rows.get(int(idx), {}) if isinstance(seen_rows, dict) else {}
                    if time_rank_session:
                        return bool(seen.get("had_timing"))
                    return bool(seen.get("seen_live") or seen.get("had_timing"))
                except Exception:
                    return False

            def _progress_for(idx):
                pct = self._safe_overlay_pct(_scalar(dist_pcts, idx, None), None)
                lap = self._safe_scalar_int(_scalar(laps, idx, my_lap), my_lap)
                if pct is None:
                    pct = 0.0
                return float(lap) + float(pct), float(pct), int(lap)

            def _relative_gap_seconds(idx):
                try:
                    progress, pct, lap = _progress_for(idx)
                    raw = float(progress) - float(my_progress)
                    # Nearest physical gap on track. Positive = ahead, negative = behind.
                    while raw > 0.5:
                        raw -= 1.0
                    while raw < -0.5:
                        raw += 1.0
                    return float(raw) * float(ref_lap), int(lap) - int(my_lap)
                except Exception:
                    return None, 0

            def _leader_gap(row, leader_progress=None, leader_lap=None, leader_best=None):
                try:
                    if time_rank_session:
                        if int(row.get("live_position") or row.get("position") or 0) == 1:
                            return "FASTEST"
                        best = row.get("best_lap")
                        if best not in [None, "", 0, 0.0] and leader_best not in [None, "", 0, 0.0]:
                            return f"+{max(0.0, float(best) - float(leader_best)):.3f}"
                        return "NO TIME"
                    if int(row.get("live_position") or row.get("position") or 0) == 1:
                        return "LEADER"
                    if leader_progress is None:
                        return "--"
                    progress = float(row.get("absolute_progress") or 0.0)
                    lap_delta = int(row.get("lap") or 0) - int(leader_lap or 0)
                    if lap_delta < 0:
                        return f"+{abs(lap_delta)}L"
                    gap = max(0.0, (float(leader_progress) - progress) * float(ref_lap))
                    if gap > ref_lap * 0.92:
                        return f"+{max(1, int(round(gap / ref_lap)))}L"
                    return f"+{gap:.1f}"
                except Exception:
                    return "--"

            def _trend_for(idx, abs_gap):
                now = time.time()
                trend = "stable"
                closure_rate = 0.0
                try:
                    hist_store = getattr(self, "_overlay_field_gap_history", None)
                    if not isinstance(hist_store, dict):
                        hist_store = {}
                        self._overlay_field_gap_history = hist_store
                    hist = hist_store.get(int(idx))
                    if hist:
                        prev_abs = float(hist.get("abs_gap", abs_gap) or abs_gap)
                        prev_t = float(hist.get("t", now) or now)
                        dt = max(0.25, now - prev_t)
                        closure_rate = (prev_abs - float(abs_gap)) / dt
                        if closure_rate > 0.035:
                            trend = "closing"
                        elif closure_rate < -0.035:
                            trend = "falling"
                    hist_store[int(idx)] = {"abs_gap": float(abs_gap), "t": now}
                except Exception:
                    pass
                return trend, closure_rate

            def _read_for(row):
                try:
                    if bool(row.get("is_player")):
                        return {"icon": "●", "label": "YOU", "color": "cyan"}
                    if bool(row.get("on_pit")):
                        return {"icon": "P", "label": "PIT", "color": "amber"}
                    if bool(row.get("off_track")):
                        return {"icon": "!", "label": "OFF", "color": "red"}

                    gap = abs(float(row.get("gap_to_player_sec") or 99.0))
                    role = str(row.get("relative_role") or "").lower()
                    trend = str(row.get("trend") or "").lower()
                    road_delta = int(row.get("road_delta") or 0)

                    # Highest-value race read first: the car is physically ahead/behind
                    # the official order in a way the driver needs to know now.
                    if road_delta > 0 and gap <= 3.0:
                        return {"icon": "↥", "label": "ROAD+", "color": "green"}
                    if road_delta < 0 and gap <= 3.0:
                        return {"icon": "↧", "label": "ROAD-", "color": "amber"}

                    if bool(row.get("for_position")) and gap <= 2.5:
                        return {"icon": "◉", "label": "BATTLE", "color": "cyan"}
                    if role == "behind" and gap <= 1.4:
                        return {"icon": "▼", "label": "DEFEND", "color": "red" if trend == "closing" else "amber"}
                    if role == "ahead" and gap <= 1.8:
                        return {"icon": "▲", "label": "ATTACK", "color": "green"}
                    if bool(row.get("lapped")):
                        return {"icon": "T", "label": "TRAFFIC", "color": "amber"}
                    if trend == "closing" and gap <= 4.0:
                        return {"icon": "↑", "label": "CLOSING", "color": "amber"}
                    ir = row.get("irating")
                    if isinstance(ir, (int, float)) and ir >= 5500:
                        return {"icon": "★", "label": "PACE", "color": "purple"}
                except Exception:
                    pass
                return {}

            n = max(len(positions), len(class_positions), len(dist_pcts), len(laps), len(drivers_by_idx), my_idx + 1)
            rows = []
            ir_sum = 0
            ir_count = 0
            for idx in range(n):
                try:
                    info = dict(drivers_by_idx.get(idx, {}))
                    if bool(info.get("is_pace_car")):
                        continue
                    pos = self._safe_scalar_int(_scalar(positions, idx, 0), 0)
                    cpos = self._safe_scalar_int(_scalar(class_positions, idx, 0), 0)
                    best_lap_val = _safe_time(best_laps, idx)
                    last_lap_val = _safe_time(last_laps, idx)
                    has_timing = bool(best_lap_val is not None or last_lap_val is not None)
                    live_now = _live_surface_idx(idx)
                    if not _active_for_board(idx, pos):
                        continue
                    if live_now or has_timing:
                        try:
                            prior = dict(seen_rows.get(int(idx), {})) if isinstance(seen_rows, dict) else {}
                            seen_rows[int(idx)] = {
                                "seen_live": bool(prior.get("seen_live") or live_now),
                                "had_timing": bool(prior.get("had_timing") or has_timing),
                                "last_seen": time.time(),
                            }
                        except Exception:
                            pass
                    progress, pct, lap = _progress_for(idx)
                    gap_sec, raw_lap_delta = _relative_gap_seconds(idx)
                    same_class = bool(my_class not in [None, -1] and self.driver_classes.get(idx, info.get("class_id")) == my_class)
                    is_player = bool(idx == my_idx)
                    on_pit_flag = bool(_scalar(on_pit, idx, False))
                    surf = _surface(idx)
                    off_track = bool(surf not in {-1, 2, 3} and not on_pit_flag)
                    irating = info.get("irating")
                    if isinstance(irating, int) and irating > 0:
                        ir_sum += int(irating)
                        ir_count += 1
                    role = "you" if is_player else "ahead" if (gap_sec is not None and gap_sec > 0) else "behind"
                    abs_gap = abs(float(gap_sec)) if gap_sec is not None else 99.0
                    trend, closure = _trend_for(idx, abs_gap) if not is_player and gap_sec is not None else ("stable", 0.0)
                    for_position = bool((not pre_green) and same_class and abs(raw_lap_delta) == 0 and (
                        (pos and my_position and abs(int(pos) - int(my_position)) == 1)
                        or abs_gap <= 2.0
                    ))
                    lapped = bool(abs(raw_lap_delta) >= 1)
                    row = {
                        "car_idx": int(idx),
                        "name": info.get("name") or f"CAR {idx}",
                        "car_number": info.get("car_number") or str(idx),
                        "irating": int(irating) if isinstance(irating, int) and irating > 0 else None,
                        "license": info.get("license") or "",
                        "class_id": info.get("class_id", self.driver_classes.get(idx, None)),
                        "car_class": info.get("car_class") or self._class_label(self.driver_classes.get(idx, -1)),
                        # Official iRacing scoring is preserved, but the visible Race Board
                        # position is overwritten below with live road order.
                        "official_position": int(pos) if pos > 0 else None,
                        "official_class_position": int(cpos) if cpos > 0 else None,
                        "position": int(pos) if pos > 0 else None,
                        "class_position": int(cpos) if cpos > 0 else None,
                        "lap": int(lap),
                        "lap_dist_pct": round(float(pct), 5),
                        "absolute_progress": round(float(progress), 5),
                        "is_player": is_player,
                        "same_class": bool(same_class),
                        "for_position": bool(for_position),
                        "lapped": bool(lapped),
                        "on_pit": bool(on_pit_flag),
                        "off_track": bool(off_track),
                        "best_lap": best_lap_val,
                        "last_lap": last_lap_val,
                        "observed_by_valor": bool((seen_rows.get(int(idx), {}) or {}).get("seen_live") or (seen_rows.get(int(idx), {}) or {}).get("had_timing")) if isinstance(seen_rows, dict) else False,
                        "gap_to_player_sec": round(float(gap_sec), 3) if gap_sec is not None else None,
                        "gap_to_player": "YOU" if is_player else (f"{float(gap_sec):+.1f}" if gap_sec is not None else "--"),
                        "relative_role": role,
                        "trend": trend,
                        "closure_rate": round(float(closure), 3),
                        "raw_lap_delta": int(raw_lap_delta),
                        "track_surface": int(surf),
                        "threat": "high" if (role == "behind" and abs_gap <= 0.8 and trend == "closing") else "medium" if (role == "behind" and abs_gap <= 1.4) else "none",
                    }
                    rows.append(row)
                except Exception:
                    continue

            if not rows:
                return {"enabled": True, "mode": "waiting", "standings": [], "relative": [], "summary": "Race Board waiting for usable field rows"}

            # Board ordering:
            # - Race: live road order by physical progress, because official scoring can lag.
            # - Online Practice/Warmup/Qual: timing order by best lap, because that is the lobby truth.
            physical_road_order = sorted(
                rows,
                key=lambda r: (
                    -float(r.get("absolute_progress") or -9999.0),
                    9999 if r.get("official_position") is None else int(r.get("official_position")),
                    int(r.get("car_idx") or 0),
                ),
            )

            timed_rows = [r for r in rows if r.get("best_lap") not in [None, "", 0, 0.0]]
            untimed_rows = [r for r in rows if r.get("best_lap") in [None, "", 0, 0.0]]
            if pre_green:
                # Before green in double-file starts, physical lap-distance order is
                # not an overtake truth source. Use official grid/scoring order until
                # the green has actually flown, and suppress road-delta tags below.
                official_rows = [r for r in rows if r.get("official_position") not in [None, "", 0]]
                unofficial_rows = [r for r in rows if r.get("official_position") in [None, "", 0]]
                official_rows.sort(key=lambda r: (int(r.get("official_position") or 9999), int(r.get("car_idx") or 0)))
                physical_rank = {int(r.get("car_idx") or -1): i for i, r in enumerate(physical_road_order)}
                unofficial_rows.sort(key=lambda r: (physical_rank.get(int(r.get("car_idx") or -1), 9999), int(r.get("car_idx") or 0)))
                board_order = official_rows + unofficial_rows
                board_order_type = "pre_green_grid_order"
            elif time_rank_session and timed_rows:
                timed_rows.sort(key=lambda r: (float(r.get("best_lap") or 9999.0), 9999 if r.get("official_position") is None else int(r.get("official_position")), int(r.get("car_idx") or 0)))
                # Untimed cars still appear, but after the timed board, sorted by live road position.
                physical_rank = {int(r.get("car_idx") or -1): i for i, r in enumerate(physical_road_order)}
                untimed_rows.sort(key=lambda r: (physical_rank.get(int(r.get("car_idx") or -1), 9999), int(r.get("car_idx") or 0)))
                board_order = timed_rows + untimed_rows
                board_order_type = "practice_time_order"
            else:
                board_order = list(physical_road_order)
                board_order_type = "live_road_order"

            for board_pos, rr in enumerate(board_order, start=1):
                try:
                    official_pos = rr.get("official_position")
                    rr["live_position"] = int(board_pos)
                    rr["road_position"] = int(board_pos)
                    rr["display_position"] = int(board_pos)
                    # From this point on, row["position"] means displayed board position.
                    # In practice this is fastest-lap rank. In race it is live road order.
                    rr["position"] = int(board_pos)
                    if official_pos not in [None, "", 0] and not time_rank_session and not pre_green:
                        rr["road_delta"] = int(official_pos) - int(board_pos)
                    else:
                        rr["road_delta"] = 0
                except Exception:
                    rr["live_position"] = None
                    rr["road_position"] = None
                    rr["display_position"] = rr.get("official_position")
                    rr["road_delta"] = 0

            # Also compute live class/timed class order. Class mode should move immediately
            # in races and rank by fastest lap in practice/warmup/qual.
            class_rank = {}
            for rr in board_order:
                try:
                    cid = rr.get("class_id")
                    class_rank[cid] = int(class_rank.get(cid, 0)) + 1
                    rr["live_class_position"] = int(class_rank[cid])
                    rr["class_position"] = int(class_rank[cid])
                except Exception:
                    rr["live_class_position"] = rr.get("official_class_position")

            leader = board_order[0] if board_order else None
            leader_progress = float(leader.get("absolute_progress") or 0.0) if leader else None
            leader_lap = int(leader.get("lap") or 0) if leader else None
            purple_row = None
            best_candidates = [r for r in rows if r.get("best_lap") not in [None, 0, 0.0]]
            if best_candidates:
                purple_row = min(best_candidates, key=lambda r: float(r.get("best_lap") or 9999.0))
            leader_best = purple_row.get("best_lap") if purple_row else None

            player_live_pos = None
            try:
                player_live_pos = int(next((r.get("live_position") for r in rows if r.get("is_player")), None) or 0)
            except Exception:
                player_live_pos = None

            def _gap_to_ahead_seconds(row, ahead_row):
                try:
                    if not isinstance(row, dict) or not isinstance(ahead_row, dict):
                        return None
                    progress = float(row.get("absolute_progress") or 0.0)
                    ahead_progress = float(ahead_row.get("absolute_progress") or 0.0)
                    delta = ahead_progress - progress
                    # Convert to the shortest positive road gap to the car ahead.
                    while delta < 0.0:
                        delta += 1.0
                    while delta > 1.5:
                        delta -= 1.0
                    if delta < 0.0:
                        delta += 1.0
                    gap = float(delta) * float(ref_lap)
                    return gap if 0.0 <= gap < (float(ref_lap) * 1.25) else None
                except Exception:
                    return None

            def _v_read_for(row, ahead_row):
                try:
                    if bool(row.get("is_player")):
                        return {"icon": "●", "label": "YOU", "color": "cyan"}
                    if bool(row.get("on_pit")):
                        return {"icon": "P", "label": "PIT", "color": "amber"}
                    if bool(row.get("off_track")):
                        return {"icon": "!", "label": "OFF", "color": "red"}
                    if not ahead_row:
                        return {"icon": "—", "label": "—", "color": "muted"}
                    gap = _gap_to_ahead_seconds(row, ahead_row)
                    if gap is None:
                        return {"icon": "—", "label": "—", "color": "muted"}

                    now = time.time()
                    pair_key = f"{int(row.get('car_idx') or -1)}>{int(ahead_row.get('car_idx') or -1)}"
                    hist_store = getattr(self, "_overlay_field_pair_gap_history", None)
                    if not isinstance(hist_store, dict):
                        hist_store = {}
                        self._overlay_field_pair_gap_history = hist_store
                    prev = hist_store.get(pair_key)
                    rate = 0.0
                    label = "—"
                    icon = "—"
                    color = "muted"
                    if isinstance(prev, dict):
                        prev_gap = float(prev.get("gap", gap) or gap)
                        prev_t = float(prev.get("t", now) or now)
                        dt = max(0.25, now - prev_t)
                        # Positive means this row is gaining on the car ahead.
                        rate = (prev_gap - float(gap)) / dt
                        if rate > 0.035:
                            label, icon, color = "GAIN", "↑", "green"
                        elif rate < -0.035:
                            label, icon, color = "LOSS", "↓", "red"
                    hist_store[pair_key] = {"gap": float(gap), "t": now}
                    return {
                        "icon": icon,
                        "label": label,
                        "color": color,
                        "rate": round(float(rate), 3),
                        "gap_to_ahead_sec": round(float(gap), 3),
                        "ahead_car_idx": ahead_row.get("car_idx"),
                    }
                except Exception:
                    return {"icon": "—", "label": "—", "color": "muted"}

            ahead_by_car_idx = {}
            try:
                for i, rr in enumerate(board_order):
                    ahead_by_car_idx[int(rr.get("car_idx") or -1)] = board_order[i - 1] if i > 0 else None
            except Exception:
                ahead_by_car_idx = {}

            for r in rows:
                try:
                    gap = r.get("gap_to_player_sec")
                    abs_gap = abs(float(gap)) if gap not in [None, ""] else 99.0
                    same_class = bool(r.get("same_class"))
                    live_pos = int(r.get("live_position") or r.get("position") or 9999)
                    r["for_position"] = bool(
                        (not pre_green)
                        and not r.get("is_player")
                        and same_class
                        and abs(int(r.get("raw_lap_delta") or 0)) == 0
                        and (
                            (player_live_pos is not None and abs(live_pos - int(player_live_pos)) == 1)
                            or abs_gap <= 2.0
                        )
                    )
                except Exception:
                    pass
                r["gap_to_leader"] = _leader_gap(r, leader_progress=leader_progress, leader_lap=leader_lap, leader_best=leader_best)
                r["purple"] = bool(purple_row and r.get("car_idx") == purple_row.get("car_idx"))
                r["valor_read"] = _read_for(r)
                try:
                    ahead_row = ahead_by_car_idx.get(int(r.get("car_idx") or -1))
                except Exception:
                    ahead_row = None
                r["standings_v"] = _v_read_for(r, ahead_row)

            rows_by_position = list(board_order)

            # Relative board: three ahead, player, three behind by physical road gap.
            player_row = next((r for r in rows if r.get("is_player")), None)
            ahead = [r for r in rows if not r.get("is_player") and r.get("gap_to_player_sec") is not None and float(r.get("gap_to_player_sec")) > 0]
            behind = [r for r in rows if not r.get("is_player") and r.get("gap_to_player_sec") is not None and float(r.get("gap_to_player_sec")) < 0]
            ahead.sort(key=lambda r: float(r.get("gap_to_player_sec") or 999.0))
            behind.sort(key=lambda r: abs(float(r.get("gap_to_player_sec") or -999.0)))
            relative_rows = list(reversed(ahead[:3]))
            if player_row:
                relative_rows.append(player_row)
            relative_rows.extend(behind[:3])

            summary = "PRACTICE ORDER BY BEST LAP · RELATIVE BY ROAD GAP" if time_rank_session else "GRID ORDER PRE-GREEN · RELATIVE BY ROAD GAP" if pre_green else "SORTED BY LIVE ROAD ORDER · RELATIVE BY ROAD GAP"
            if player_row and not pre_green:
                close = [r for r in relative_rows if not r.get("is_player") and r.get("gap_to_player_sec") is not None and abs(float(r.get("gap_to_player_sec"))) <= 1.5]
                if close:
                    close.sort(key=lambda r: abs(float(r.get("gap_to_player_sec") or 99.0)))
                    c = close[0]
                    summary = f"{c.get('name', 'CAR')} · {c.get('gap_to_player')}s · {str(c.get('trend') or 'stable').upper()}"

            return {
                "enabled": True,
                "mode": "live",
                "track_name": str(getattr(self, "human_track_name", "the track") or "the track"),
                "session_type": session_type_text or "--",
                "time_rank_session": bool(time_rank_session),
                "pre_green": bool(pre_green),
                "board_order_type": board_order_type,
                "lap": int(my_lap) if my_lap not in [None, -1] else None,
                "field_count": len(rows),
                "sof": int(round(ir_sum / ir_count)) if ir_count else None,
                "player_position": int(player_row.get("live_position") or my_position) if player_row else (int(my_position) if my_position else None),
                "player_class_position": int(player_row.get("live_class_position") or my_class_position) if player_row else (int(my_class_position) if my_class_position else None),
                "purple_time": purple_row.get("best_lap") if purple_row else None,
                "purple_car_idx": purple_row.get("car_idx") if purple_row else None,
                "standings": rows_by_position[:64],
                "relative": relative_rows[:7],
                "road_order": physical_road_order[:64],
                "summary": summary,
                "source": "practice_time_order_grid_order_or_live_road_order_driverinfo",
            }
        except Exception as e:
            try:
                self.gui.log_message(f"SYSTEM: Race Board packet unavailable -> {type(e).__name__} {e}", "#ffaa00")
            except Exception:
                pass
            return {"enabled": True, "mode": "unavailable", "standings": [], "relative": [], "summary": "Race Board unavailable"}

    def _opponent_turn_session_key(self, field_packet=None):
        try:
            fp = field_packet if isinstance(field_packet, dict) else {}
            return "|".join([
                str(getattr(self, "last_session_num", -1)),
                str(getattr(self, "current_combo_key", "unknown") or "unknown"),
                str((fp.get("session_type") or getattr(self, "session_type", "Unknown"))),
                str((fp.get("track_name") or getattr(self, "human_track_name", "the track"))),
            ])
        except Exception:
            return "unknown"

    def _reset_opponent_turn_memory_if_needed(self, field_packet=None):
        try:
            key = self._opponent_turn_session_key(field_packet)
            mem = getattr(self, "_opponent_turn_timing_memory", None)
            if not isinstance(mem, dict) or mem.get("session_key") != key:
                self._opponent_turn_timing_memory = {"session_key": key, "prev": {}, "active": {}, "samples": {}}
            return self._opponent_turn_timing_memory
        except Exception:
            self._opponent_turn_timing_memory = {"session_key": "unknown", "prev": {}, "active": {}, "samples": {}}
            return self._opponent_turn_timing_memory

    def _opponent_turn_defs(self):
        try:
            pkt = self._parse_packet_json(getattr(self, "track_knowledge_packet", None))
            turns = pkt.get("turns") or []
        except Exception:
            turns = []
        out = []
        for i, turn in enumerate(list(turns or []), start=1):
            try:
                if not isinstance(turn, dict):
                    continue
                start = self._safe_scalar_float(turn.get("start_pct", turn.get("start", None)), None)
                end = self._safe_scalar_float(turn.get("end_pct", turn.get("end", None)), None)
                if start is None or end is None:
                    continue
                start = float(start) % 1.0
                end = float(end) % 1.0
                name = str(turn.get("name") or f"Turn {i}").strip() or f"Turn {i}"
                turn_index = str(turn.get("turn_index") or i).strip() or str(i)
                # Timing start/end must preserve wrap. end_abs is always after start_abs.
                span = end - start
                if span <= 0.0:
                    span += 1.0
                if span < 0.001 or span > 0.25:
                    # Avoid timing a broken mapping that spans most of the lap.
                    continue
                key = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip() or f"turn {i}"
                out.append({
                    "turn": name,
                    "turn_key": key,
                    "turn_index": turn_index,
                    "start_pct": start,
                    "end_pct": end,
                    "span_pct": span,
                    "order": int(turn.get("turn_order") or i),
                })
            except Exception:
                continue
        return out

    @staticmethod
    def _interp_crossing_time(prev_progress, curr_progress, prev_t, curr_t, boundary):
        try:
            prev_progress = float(prev_progress)
            curr_progress = float(curr_progress)
            prev_t = float(prev_t)
            curr_t = float(curr_t)
            boundary = float(boundary)
            span = curr_progress - prev_progress
            if span <= 1e-9:
                return curr_t
            ratio = max(0.0, min(1.0, (boundary - prev_progress) / span))
            return prev_t + ratio * (curr_t - prev_t)
        except Exception:
            return curr_t

    def _update_opponent_turn_memory_from_field_packet(self, field_packet):
        """Time every visible car through mapped turns using lap-distance crossings.

        This is intentionally honest: it creates segment timing only. It does not
        infer opponent brake, throttle, steering, or line.
        """
        try:
            if not isinstance(field_packet, dict) or field_packet.get("mode") != "live":
                return
            turns = self._opponent_turn_defs()
            if not turns:
                return
            rows = [r for r in (field_packet.get("road_order") or field_packet.get("standings") or []) if isinstance(r, dict)]
            if not rows:
                return
            now = time.time()
            mem = self._reset_opponent_turn_memory_if_needed(field_packet)
            prev_store = mem.setdefault("prev", {})
            active_store = mem.setdefault("active", {})
            samples_store = mem.setdefault("samples", {})

            for row in rows:
                try:
                    idx = self._safe_scalar_int(row.get("car_idx"), -1)
                    if idx < 0 or bool(row.get("on_pit")) or bool(row.get("off_track")):
                        continue
                    lap = self._safe_scalar_int(row.get("lap"), None)
                    pct = self._safe_scalar_float(row.get("lap_dist_pct"), None)
                    if lap is None or pct is None:
                        continue
                    curr_progress = float(lap) + (float(pct) % 1.0)
                    key = str(idx)
                    prev = prev_store.get(key)
                    prev_store[key] = {"progress": curr_progress, "t": now, "name": row.get("name"), "is_player": bool(row.get("is_player"))}
                    if not isinstance(prev, dict):
                        continue
                    prev_progress = self._safe_scalar_float(prev.get("progress"), None)
                    prev_t = self._safe_scalar_float(prev.get("t"), None)
                    if prev_progress is None or prev_t is None:
                        continue
                    # Ignore jumps backwards or huge replay/teleport leaps.
                    if curr_progress <= prev_progress or (curr_progress - prev_progress) > 0.20:
                        active_store.pop(key, None)
                        continue
                    car_active = active_store.setdefault(key, {})
                    for turn in turns:
                        try:
                            start_pct = float(turn.get("start_pct"))
                            end_pct = float(turn.get("end_pct"))
                            base_lap = int(prev_progress // 1)
                            # Check current and next lap boundaries in case the update crosses S/F.
                            for lap_base in (base_lap, base_lap + 1):
                                start_abs = float(lap_base) + start_pct
                                end_abs = float(lap_base) + end_pct
                                if end_abs <= start_abs:
                                    end_abs += 1.0
                                tkey = str(turn.get("turn_key"))
                                if prev_progress < start_abs <= curr_progress:
                                    start_t = self._interp_crossing_time(prev_progress, curr_progress, prev_t, now, start_abs)
                                    car_active[tkey] = {"start_t": start_t, "lap": lap_base, "turn": turn}
                                if prev_progress < end_abs <= curr_progress:
                                    active = car_active.get(tkey)
                                    if not isinstance(active, dict):
                                        continue
                                    start_t = self._safe_scalar_float(active.get("start_t"), None)
                                    if start_t is None:
                                        continue
                                    end_t = self._interp_crossing_time(prev_progress, curr_progress, prev_t, now, end_abs)
                                    seg_time = float(end_t) - float(start_t)
                                    if 0.25 <= seg_time <= 30.0:
                                        turn_bucket = samples_store.setdefault(tkey, {})
                                        car_samples = turn_bucket.setdefault(key, [])
                                        car_samples.append({
                                            "time": round(seg_time, 3),
                                            "lap": int(lap_base),
                                            "name": row.get("name") or f"CAR {idx}",
                                            "car_idx": int(idx),
                                            "is_player": bool(row.get("is_player")),
                                            "class_id": row.get("class_id"),
                                            "same_class": bool(row.get("same_class")),
                                            "position": row.get("position"),
                                            "sampled_at": round(float(now), 3),
                                        })
                                        del car_samples[:-5]
                                    car_active.pop(tkey, None)
                        except Exception:
                            continue
                except Exception:
                    continue
        except Exception:
            pass

    def _build_opponent_turn_packet_from_memory(self, field_packet=None):
        try:
            field_packet = field_packet if isinstance(field_packet, dict) else getattr(self, "_last_overlay_field_packet", {})
            mem = self._reset_opponent_turn_memory_if_needed(field_packet if isinstance(field_packet, dict) else {})
            samples_store = mem.get("samples") or {}
            turns = self._opponent_turn_defs()
            if not turns:
                packet = {"enabled": False, "reason": "no_turn_map", "turns": [], "cars": {}, "sample_count": 0}
                self.last_opponent_turn_packet = json.dumps(packet, default=str)
                return self.last_opponent_turn_packet

            rows = []
            if isinstance(field_packet, dict):
                rows = [r for r in (field_packet.get("standings") or field_packet.get("road_order") or []) if isinstance(r, dict)]
            row_by_idx = {}
            player_idx = None
            for r in rows:
                try:
                    idx = self._safe_scalar_int(r.get("car_idx"), -1)
                    if idx >= 0:
                        row_by_idx[idx] = r
                        if bool(r.get("is_player")):
                            player_idx = idx
                except Exception:
                    pass

            total_samples = 0
            turn_packets = []
            car_profiles = {}
            for turn in turns:
                tkey = str(turn.get("turn_key"))
                car_map = samples_store.get(tkey) if isinstance(samples_store, dict) else {}
                if not isinstance(car_map, dict):
                    car_map = {}
                entries = []
                player_avg = None
                for idx_key, samples in list(car_map.items()):
                    try:
                        clean = [s for s in list(samples or []) if isinstance(s, dict) and self._safe_scalar_float(s.get("time"), None) is not None]
                        if not clean:
                            continue
                        recent = clean[-3:]
                        avg = sum(float(s.get("time")) for s in recent) / max(1, len(recent))
                        best = min(float(s.get("time")) for s in clean)
                        idx = self._safe_scalar_int(idx_key, self._safe_scalar_int((recent[-1] or {}).get("car_idx"), -1))
                        row = row_by_idx.get(idx, {})
                        name = row.get("name") or (recent[-1] or {}).get("name") or f"CAR {idx}"
                        is_player = bool(row.get("is_player")) or bool((recent[-1] or {}).get("is_player")) or (player_idx is not None and idx == player_idx)
                        entry = {
                            "car_idx": int(idx),
                            "name": str(name),
                            "avg_time": round(float(avg), 3),
                            "best_time": round(float(best), 3),
                            "samples": len(clean),
                            "is_player": bool(is_player),
                            "position": row.get("position"),
                            "same_class": bool(row.get("same_class")) if row else bool((recent[-1] or {}).get("same_class")),
                        }
                        entries.append(entry)
                        total_samples += len(clean)
                        if is_player:
                            player_avg = float(avg)
                    except Exception:
                        continue
                entries.sort(key=lambda e: float(e.get("avg_time") or 999.0))
                if not entries:
                    continue
                for rank, entry in enumerate(entries, start=1):
                    entry["rank"] = int(rank)
                    if player_avg is not None:
                        entry["delta_to_player"] = round(float(entry.get("avg_time") or 0.0) - float(player_avg), 3)
                fastest = entries[0] if entries else None
                player_entry = next((e for e in entries if e.get("is_player")), None)
                player_rank = player_entry.get("rank") if player_entry else None
                player_gap = None
                if player_entry and fastest:
                    try:
                        player_gap = round(float(player_entry.get("avg_time")) - float(fastest.get("avg_time")), 3)
                    except Exception:
                        player_gap = None
                turn_packet = {
                    "turn": turn.get("turn"),
                    "name": turn.get("turn"),
                    "turn_key": tkey,
                    "turn_index": turn.get("turn_index"),
                    "order": turn.get("order"),
                    "start_pct": turn.get("start_pct"),
                    "end_pct": turn.get("end_pct"),
                    "fastest": fastest,
                    "player_rank": player_rank,
                    "player_gap_to_best": player_gap,
                    "entries": entries[:16],
                }
                turn_packets.append(turn_packet)

                if player_avg is not None:
                    for entry in entries:
                        try:
                            if entry.get("is_player"):
                                continue
                            delta_to_player = self._safe_scalar_float(entry.get("delta_to_player"), None)
                            if delta_to_player is None:
                                continue
                            cid = str(entry.get("car_idx"))
                            prof = car_profiles.setdefault(cid, {
                                "car_idx": int(entry.get("car_idx")),
                                "name": entry.get("name"),
                                "strong_turns": [],
                                "weak_turns": [],
                                "timed_turn_count": 0,
                            })
                            prof["timed_turn_count"] = int(prof.get("timed_turn_count", 0)) + 1
                            row = {
                                "turn": turn.get("turn"),
                                "turn_key": tkey,
                                "delta_to_player": round(float(delta_to_player), 3),
                                "opponent_time": entry.get("avg_time"),
                                "player_time": round(float(player_avg), 3),
                            }
                            # delta_to_player = opponent - player. Negative means opponent faster.
                            if delta_to_player <= -0.035:
                                prof.setdefault("strong_turns", []).append(row)
                            elif delta_to_player >= 0.035:
                                prof.setdefault("weak_turns", []).append(row)
                        except Exception:
                            continue

            for prof in car_profiles.values():
                try:
                    prof["strong_turns"] = sorted(prof.get("strong_turns") or [], key=lambda r: float(r.get("delta_to_player") or 0.0))[:3]
                    prof["weak_turns"] = sorted(prof.get("weak_turns") or [], key=lambda r: -float(r.get("delta_to_player") or 0.0))[:3]
                except Exception:
                    pass

            turn_packets.sort(key=lambda t: int(t.get("order") or 999))
            packet = {
                "enabled": True,
                "mode": "session_turn_timing",
                "track_name": str(getattr(self, "human_track_name", "the track") or "the track"),
                "combo_key": str(getattr(self, "current_combo_key", "unknown") or "unknown"),
                "session_key": mem.get("session_key"),
                "player_car_idx": player_idx,
                "sample_count": int(total_samples),
                "turns": turn_packets,
                "cars": car_profiles,
                "honesty_note": "Opponent strengths are based on lap-distance segment timing only; no opponent brake/throttle/steering telemetry is inferred.",
            }
            self.last_opponent_turn_packet = json.dumps(packet, default=str)
            return self.last_opponent_turn_packet
        except Exception as e:
            packet = {"enabled": False, "reason": f"turn_packet_error:{type(e).__name__}", "turns": [], "cars": {}, "sample_count": 0}
            try:
                self.last_opponent_turn_packet = json.dumps(packet, default=str)
            except Exception:
                self.last_opponent_turn_packet = "{}"
            return self.last_opponent_turn_packet

    def _build_aura_track_preview(self, lap_pct, *, horizon_pct=0.075, samples=34):
        """Backward-compatible Aura track preview.

        Older Aura draw code consumed this as a forward preview. The current Aura
        uses ``local_track_map`` below, but keep this returning the same point list
        so any stale overlay packet consumer remains safe.
        """
        try:
            blob = self._build_aura_local_track_map(lap_pct, horizon_pct=horizon_pct, behind_pct=0.025, samples=max(24, int(samples)))
            return list((blob or {}).get("points") or [])
        except Exception:
            return []

    def _build_aura_local_track_map(self, lap_pct, *, map_cars=None, horizon_pct=0.080, behind_pct=0.028, samples=72):
        """Build the local bird's-eye Aura map.

        This is a packet-side projection of Valor's loaded track geometry. It
        shows the current piece of track, a little behind, a usable look-ahead,
        the player marker, nearby cars by lap-distance position, and upcoming
        brake/gear signs. The overlay still does not read iRacing or files.
        """
        try:
            p0 = self._safe_overlay_pct(lap_pct, None)
            if p0 is None:
                return {"points": [], "cars": [], "turn_signs": []}

            geom = self._build_overlay_map_geometry_points(max_points=520)
            rows = []
            for g in (geom or []):
                if not isinstance(g, dict):
                    continue
                p = self._safe_overlay_pct(g.get("p"), None)
                x = self._safe_scalar_float(g.get("x"), None)
                y = self._safe_scalar_float(g.get("y"), None)
                if p is None or x is None or y is None:
                    continue
                rows.append((float(p), float(x), float(y)))
            if len(rows) < 8:
                return {"points": [], "cars": [], "turn_signs": []}
            rows.sort(key=lambda r: r[0])
            xs = np.asarray([r[0] for r in rows], dtype=float)
            gx = np.asarray([r[1] for r in rows], dtype=float)
            gy = np.asarray([r[2] for r in rows], dtype=float)

            # Unwrap x/y across the lap-distance seam so local chunks near S/F
            # do not draw a giant line across the map.
            x_ext = np.concatenate(([xs[-1] - 1.0], xs, [xs[0] + 1.0]))
            gx_ext = np.concatenate(([gx[-1]], gx, [gx[0]]))
            gy_ext = np.concatenate(([gy[-1]], gy, [gy[0]]))

            def _rel_delta(pct):
                d = (float(pct) % 1.0) - float(p0)
                if d > 0.5:
                    d -= 1.0
                elif d < -0.5:
                    d += 1.0
                return d

            def _interp_pct(pct):
                pct = float(pct) % 1.0
                return float(np.interp(pct, x_ext, gx_ext)), float(np.interp(pct, x_ext, gy_ext))

            total = float(behind_pct) + float(horizon_pct)
            sample_rows = []
            for i in range(max(16, int(samples))):
                u = i / max(1, int(samples) - 1)
                rel = -float(behind_pct) + total * u
                pct = (float(p0) + rel) % 1.0
                x, y = _interp_pct(pct)
                sample_rows.append({"p": round(pct, 5), "rel": round(rel, 5), "raw_x": x, "raw_y": y})

            car_rows = []
            for car in (map_cars or []):
                if not isinstance(car, dict):
                    continue
                cp = self._safe_overlay_pct(car.get("lap_dist_pct"), None)
                if cp is None:
                    continue
                rel = _rel_delta(cp)
                if rel < -float(behind_pct) - 0.006 or rel > float(horizon_pct) + 0.006:
                    continue
                x, y = _interp_pct(cp)
                pos = self._safe_scalar_int(car.get("position"), 0)
                cpos = self._safe_scalar_int(car.get("class_position"), 0)
                label = f"P{pos}" if pos else f"C{cpos}" if cpos else "CAR"
                gap_laps = self._safe_scalar_float(car.get("local_delta_laps"), rel)
                car_rows.append({
                    "car_idx": car.get("car_idx"),
                    "p": round(float(cp), 5),
                    "rel": round(float(rel), 5),
                    "raw_x": x,
                    "raw_y": y,
                    "role": str(car.get("role") or ("ahead" if rel > 0 else "behind" if rel < 0 else "battle")),
                    "label": label,
                    "position": int(pos) if pos else None,
                    "class_position": int(cpos) if cpos else None,
                    "same_class": bool(car.get("same_class")),
                    "stale": bool(car.get("stale")),
                    "gap_laps": round(float(gap_laps), 5),
                })

            player_x, player_y = _interp_pct(p0)
            all_x = [r["raw_x"] for r in sample_rows] + [player_x] + [r["raw_x"] for r in car_rows]
            all_y = [r["raw_y"] for r in sample_rows] + [player_y] + [r["raw_y"] for r in car_rows]
            if not all_x or not all_y:
                return {"points": [], "cars": [], "turn_signs": []}
            min_x, max_x = min(all_x), max(all_x)
            min_y, max_y = min(all_y), max(all_y)
            span_x = max(1e-6, max_x - min_x)
            span_y = max(1e-6, max_y - min_y)
            # Preserve the segment's real aspect ratio by using the larger span.
            pad = 0.18 * max(span_x, span_y)
            min_x -= pad; max_x += pad; min_y -= pad; max_y += pad
            span = max(max_x - min_x, max_y - min_y, 1e-6)
            cx_raw = (min_x + max_x) * 0.5
            cy_raw = (min_y + max_y) * 0.5
            min_x = cx_raw - span * 0.5; max_x = cx_raw + span * 0.5
            min_y = cy_raw - span * 0.5; max_y = cy_raw + span * 0.5

            def _norm(x, y):
                nx = ((float(x) - min_x) / max(1e-6, max_x - min_x)) * 2.0 - 1.0
                ny = ((float(y) - min_y) / max(1e-6, max_y - min_y)) * 2.0 - 1.0
                # Invert y for screen coordinates; keep values clamped to the HUD viewport.
                return max(-1.25, min(1.25, nx)), max(-1.25, min(1.25, -ny))

            def _heading_for_pct(pct):
                try:
                    a = (float(pct) - 0.0018) % 1.0
                    b = (float(pct) + 0.0018) % 1.0
                    ax, ay = _interp_pct(a)
                    bx, by = _interp_pct(b)
                    nax, nay = _norm(ax, ay)
                    nbx, nby = _norm(bx, by)
                    return round(float(np.degrees(np.arctan2(nby - nay, nbx - nax))), 2)
                except Exception:
                    return -90.0

            points = []
            for row in sample_rows:
                nx, ny = _norm(row["raw_x"], row["raw_y"])
                points.append({"x": round(nx, 4), "y": round(ny, 4), "p": row["p"], "rel": row["rel"]})

            px, py = _norm(player_x, player_y)
            player = {"x": round(px, 4), "y": round(py, 4), "p": round(float(p0), 5), "heading": _heading_for_pct(p0)}

            cars = []
            for row in car_rows:
                nx, ny = _norm(row["raw_x"], row["raw_y"])
                row_out = dict(row)
                row_out.pop("raw_x", None); row_out.pop("raw_y", None)
                row_out["x"] = round(nx, 4)
                row_out["y"] = round(ny, 4)
                row_out["heading"] = _heading_for_pct(row_out.get("p", p0))
                cars.append(row_out)
            cars.sort(key=lambda r: (0 if r.get("role") == "battle" else 1 if r.get("same_class") else 2, abs(float(r.get("rel") or 0.0))))

            turn_signs = []
            try:
                for turn in self._build_overlay_map_turns() or []:
                    if not isinstance(turn, dict):
                        continue
                    sign_pct = self._safe_overlay_pct(turn.get("brake_start", turn.get("start")), None)
                    if sign_pct is None:
                        continue
                    rel = _rel_delta(sign_pct)
                    if rel < -0.002 or rel > float(horizon_pct) + 0.004:
                        continue
                    sx, sy = _interp_pct(sign_pct)
                    nx, ny = _norm(sx, sy)
                    brake = self._safe_scalar_float(turn.get("peak_brake_pct"), 0.0)
                    gear = self._safe_scalar_int(turn.get("recommended_gear"), 0)
                    if brake <= 3 and not gear:
                        continue
                    turn_signs.append({
                        "x": round(nx, 4), "y": round(ny, 4), "p": round(float(sign_pct), 5),
                        "rel": round(float(rel), 5), "brake_pct": round(float(brake), 1),
                        "gear": int(gear) if gear else None,
                    })
                turn_signs.sort(key=lambda r: float(r.get("rel") or 0.0))
            except Exception:
                turn_signs = []

            return {
                "mode": "local_birds_eye",
                "lap_dist_pct": round(float(p0), 5),
                "behind_pct": round(float(behind_pct), 5),
                "horizon_pct": round(float(horizon_pct), 5),
                "points": points,
                "player": player,
                "cars": cars[:16],
                "turn_signs": turn_signs[:3],
                "truth_mode": "track_geometry_lap_distance",
                "lateral_note": "car dots use lap-distance centerline unless future world-position data is available",
            }
        except Exception:
            return {"points": [], "cars": [], "turn_signs": []}

    def _derive_aura_baseline_steering_from_preview(self, track_preview):
        """Fallback baseline steering cue for Aura when the baseline dataframe has
        no steering column. This does not pretend to be wheel telemetry; it uses
        the loaded track geometry ahead to create a stable purple steering cue
        so the HUD still shows where the baseline/road is bending. Exact
        baseline dataframe steering always wins before this fallback is used.
        """
        try:
            rows = [r for r in (track_preview or []) if isinstance(r, dict)]
            if len(rows) < 6:
                return None
            rows.sort(key=lambda r: float(r.get("z", r.get("u", 0.0)) or 0.0))

            def _row_at(target_z):
                best = None
                best_d = None
                for r in rows:
                    z = self._safe_scalar_float(r.get("z", r.get("u", 0.0)), 0.0)
                    d = abs(float(z) - float(target_z))
                    if best is None or d < best_d:
                        best = r
                        best_d = d
                return best or rows[0]

            near = _row_at(0.10)
            mid = _row_at(0.42)
            far = _row_at(0.70)
            # Lateral bend of the real track preview ahead. Positive means the
            # road is moving to the driver's right in the car-relative preview.
            n = self._safe_scalar_float(near.get("x"), 0.0)
            m = self._safe_scalar_float(mid.get("x"), 0.0)
            f = self._safe_scalar_float(far.get("x"), m)
            bend = (m - n) * 0.75 + (f - n) * 0.25
            # Convert the visual road bend into a steering-like degree value for
            # the Aura gauge. Keep it modest so it never overwhelms exact data.
            deg = max(-32.0, min(32.0, float(bend) * 42.0))
            if abs(deg) < 0.35:
                return 0.0
            return round(deg, 4)
        except Exception:
            return None

    def _fmt_aura_eta(self, value):
        try:
            v = float(value)
            if v < 0.05:
                return "NOW"
            if v < 1.05:
                return "1L"
            return f"{v:.1f}L"
        except Exception:
            return ""

    def _aura_steering_degrees_for_display(self, value, unit_hint="unknown"):
        """Normalize a steering sample into degrees for Aura display.

        Valor/Garage61 baseline steering is usually radians in either the raw
        ``SteeringWheelAngle`` column or the processed ``steering`` column.
        Aura stores an explicit degree value so the overlay no longer has to
        guess whether the purple trace is radians, degrees, or normalized input.
        """
        try:
            if value in [None, "", "--", "Unknown", "Unavailable"]:
                return None
            raw = float(value)
            unit = str(unit_hint or "unknown").strip().lower()
            if unit.startswith("deg"):
                deg = raw
            elif unit.startswith("norm"):
                deg = raw * 180.0
            elif unit.startswith("rad"):
                deg = math.degrees(raw)
            else:
                deg = math.degrees(raw) if abs(raw) <= 6.5 else raw
            if not np.isfinite(deg):
                return None
            return max(-540.0, min(540.0, float(deg)))
        except Exception:
            return None


    def _build_overlay_aura_packet(self, tel=None, *, field_packet=None, opponent_packet=None, radar_packet=None, coach_packet=None):
        """Build the fused Valor Aura packet.

        This is a packet combiner only. It does not read the SDK. It reuses:
        - radar_packet for validated relative/side truth,
        - coach_packet for brake/throttle glow,
        - opponent_model packet for target/threat/ETA/turn hints,
        - field_packet for optional identity/position labels.
        """
        try:
            tel = tel if isinstance(tel, dict) else {}
            radar = radar_packet if isinstance(radar_packet, dict) else dict(getattr(self, "_last_overlay_radar_packet", {}) or {})
            coach = coach_packet if isinstance(coach_packet, dict) else dict(getattr(self, "_last_overlay_coach_packet", {}) or {})
            field = field_packet if isinstance(field_packet, dict) else dict(getattr(self, "_last_overlay_field_packet", {}) or {})
            opp = self._parse_packet_json(opponent_packet if opponent_packet is not None else getattr(self, "last_opponent_model_packet", "{}"))

            side_state = radar.get("side_state") if isinstance(radar.get("side_state"), dict) else {
                "left": False, "right": False, "label": "CLEAR", "callout": "SPACE CLEAR"
            }
            mode = "side" if (side_state.get("left") or side_state.get("right")) else "cruise"
            action = "BUILD"
            summary = str(radar.get("summary") or "Aura online")

            ahead = opp.get("ahead") if isinstance(opp.get("ahead"), dict) else {}
            behind = opp.get("behind") if isinstance(opp.get("behind"), dict) else {}
            battle = opp.get("battle_window") if isinstance(opp.get("battle_window"), dict) else {}
            primary_role = str(opp.get("primary_role") or "self_focus").lower()

            if side_state.get("left") or side_state.get("right"):
                mode = "side"
                action = "HOLD"
                summary = str(side_state.get("callout") or "CAR ALONGSIDE")
            elif primary_role == "defend_behind" or battle.get("behind_catches_player_by_end") is True:
                mode = "defend"
                action = "DEFEND"
                nm = str(behind.get("name") or "car behind")
                eta = (behind.get("catch_projection") or {}).get("laps_to_catch")
                summary = f"{nm} threat"
                if eta not in [None, ""]:
                    summary += f" · ETA {self._fmt_aura_eta(eta)}"
            elif primary_role == "attack_ahead" or battle.get("player_catches_ahead_by_end") is True:
                mode = "attack"
                action = "TARGET"
                nm = str(ahead.get("name") or "car ahead")
                eta = (ahead.get("catch_projection") or {}).get("laps_to_catch")
                summary = f"{nm} target"
                if eta not in [None, ""]:
                    summary += f" · ETA {self._fmt_aura_eta(eta)}"

            # Map car index/name from field rows when the radar packet only has position labels.
            row_by_idx = {}
            nearest_field_by_role = {"ahead": None, "behind": None}
            try:
                field_rows = list(field.get("relative") or []) + list(field.get("standings") or []) + list(field.get("road_order") or [])
                for row in field_rows:
                    if not isinstance(row, dict):
                        continue
                    idx = self._safe_scalar_int(row.get("car_idx"), -1)
                    if idx >= 0 and idx not in row_by_idx:
                        row_by_idx[idx] = row
                    role = str(row.get("relative_role") or "").strip().lower()
                    if role in nearest_field_by_role and not bool(row.get("is_player")):
                        try:
                            gap_val = row.get("gap_to_player_sec")
                            if gap_val in [None, ""]:
                                continue
                            abs_gap = abs(float(gap_val))
                            old_row = nearest_field_by_role.get(role)
                            old_gap = abs(float(old_row.get("gap_to_player_sec"))) if isinstance(old_row, dict) and old_row.get("gap_to_player_sec") not in [None, ""] else 999.0
                            if abs_gap < old_gap:
                                nearest_field_by_role[role] = row
                        except Exception:
                            pass
            except Exception:
                row_by_idx = {}
                nearest_field_by_role = {"ahead": None, "behind": None}

            def _apply_field_bits(car, row):
                """Use Battle/Relative board gap truth for Aura labels and timing."""
                if not isinstance(car, dict) or not isinstance(row, dict):
                    return car
                try:
                    pos = self._safe_scalar_int(row.get("live_position", row.get("position")), None)
                    cpos = self._safe_scalar_int(row.get("live_class_position", row.get("class_position")), None)
                    car["label"] = f"P{pos}" if pos else f"C{cpos}" if cpos else str(car.get("label") or "CAR")[:12]
                    car["position"] = pos or car.get("position")
                    car["class_position"] = cpos or car.get("class_position")
                    if row.get("name"):
                        car["name"] = str(row.get("name"))
                    gap = row.get("gap_to_player_sec")
                    if gap not in [None, ""]:
                        g = float(gap)
                        car["gap_signed_sec"] = round(g, 3)
                        car["gap_abs_sec"] = round(abs(g), 3)
                        car["gap_display"] = str(row.get("gap_to_player") or (f"{g:+.1f}"))
                    role = str(row.get("relative_role") or "").strip().lower()
                    if role in {"ahead", "behind"} and str(car.get("role") or "").lower() not in {"alongside"}:
                        car["role"] = role
                    if row.get("trend") not in [None, ""]:
                        car["trend"] = row.get("trend")
                    if row.get("same_class") is not None:
                        car["same_class"] = bool(row.get("same_class"))
                except Exception:
                    pass
                return car

            def _clean_turn_hint(rows):
                try:
                    if not rows:
                        return ""
                    first = rows[0] if isinstance(rows[0], dict) else {}
                    return str(first.get("turn") or first.get("name") or "")[:10]
                except Exception:
                    return ""

            def _apply_model_bits(car, model_blob, *, target_tag):
                if not isinstance(model_blob, dict) or str(model_blob.get("name") or "Clear").lower() == "clear":
                    return car
                proj = model_blob.get("catch_projection") if isinstance(model_blob.get("catch_projection"), dict) else {}
                profile = model_blob.get("turn_profile") if isinstance(model_blob.get("turn_profile"), dict) else {}
                car["name"] = str(model_blob.get("name") or car.get("name") or car.get("label") or "CAR")
                car["label"] = str(car.get("label") or car.get("name") or "CAR")[:12]
                car["tag"] = target_tag
                car["eta_laps"] = proj.get("laps_to_catch")
                car["by_end"] = proj.get("will_catch_by_end")
                if target_tag == "TARGET":
                    car["zone"] = str(opp.get("attack_zone") or opp.get("attack_zone_detail") or "")[:12]
                    car["turn_hint"] = _clean_turn_hint(profile.get("weak_turns") or []) or str(opp.get("attack_zone") or "")[:10]
                else:
                    car["zone"] = str(opp.get("defend_zone") or opp.get("defend_zone_detail") or "")[:12]
                    car["turn_hint"] = _clean_turn_hint(profile.get("strong_turns") or []) or str(opp.get("defend_zone") or "")[:10]
                return car

            cars = []
            used_roles = set()
            for r in [x for x in (radar.get("rivals") or []) if isinstance(x, dict)]:
                role = str(r.get("role") or "").lower()
                label = str(r.get("label") or r.get("position_label") or "CAR")[:12]
                idx = self._safe_scalar_int(r.get("car_idx"), -1)
                field_row_for_car = row_by_idx.get(idx) if idx in row_by_idx else None
                if field_row_for_car is not None:
                    pos = self._safe_scalar_int(field_row_for_car.get("live_position", field_row_for_car.get("position")), None)
                    cpos = self._safe_scalar_int(field_row_for_car.get("live_class_position", field_row_for_car.get("class_position")), None)
                    label = f"P{pos}" if pos else f"C{cpos}" if cpos else label
                elif role in nearest_field_by_role and isinstance(nearest_field_by_role.get(role), dict):
                    field_row_for_car = nearest_field_by_role.get(role)
                    pos = self._safe_scalar_int(field_row_for_car.get("live_position", field_row_for_car.get("position")), None)
                    cpos = self._safe_scalar_int(field_row_for_car.get("live_class_position", field_row_for_car.get("class_position")), None)
                    label = f"P{pos}" if pos else f"C{cpos}" if cpos else label
                car = {
                    "car_idx": idx if idx >= 0 else None,
                    "label": label,
                    "name": label,
                    "role": role or "car",
                    "gap_signed_sec": r.get("gap_signed_sec"),
                    "gap_abs_sec": r.get("gap_abs_sec"),
                    "side": r.get("side", 0.0),
                    "side_label": r.get("side_label", ""),
                    "trend": r.get("trend"),
                    "threat_level": r.get("threat_level"),
                    "same_class": r.get("same_class"),
                    "lapped": r.get("lapped"),
                    "tag": "SIDE" if role == "alongside" else "",
                }
                if field_row_for_car is not None:
                    car = _apply_field_bits(car, field_row_for_car)
                if role == "ahead" and str(ahead.get("name") or "Clear").lower() != "clear":
                    car = _apply_model_bits(car, ahead, target_tag="TARGET")
                    if field_row_for_car is not None:
                        car = _apply_field_bits(car, field_row_for_car)
                    used_roles.add("ahead")
                elif role == "behind" and str(behind.get("name") or "Clear").lower() != "clear":
                    car = _apply_model_bits(car, behind, target_tag="THREAT")
                    if field_row_for_car is not None:
                        car = _apply_field_bits(car, field_row_for_car)
                    used_roles.add("behind")
                elif role == "alongside":
                    car["tag"] = "OVERLAP"
                cars.append(car)

            # Add main target/threat even if the radar packet did not identify them in the nearby pool.
            if "ahead" not in used_roles and str(ahead.get("name") or "Clear").lower() != "clear":
                gap = self._safe_scalar_float(ahead.get("gap_seconds"), None)
                car = _apply_model_bits({
                    "label": "AHEAD", "name": ahead.get("name"), "role": "ahead",
                    "gap_signed_sec": abs(gap) if gap is not None else None,
                    "gap_abs_sec": gap, "side": 0.0, "threat_level": "target",
                }, ahead, target_tag="TARGET")
                if isinstance(nearest_field_by_role.get("ahead"), dict):
                    car = _apply_field_bits(car, nearest_field_by_role.get("ahead"))
                cars.append(car)
            if "behind" not in used_roles and str(behind.get("name") or "Clear").lower() != "clear":
                gap = self._safe_scalar_float(behind.get("gap_seconds"), None)
                car = _apply_model_bits({
                    "label": "BEHIND", "name": behind.get("name"), "role": "behind",
                    "gap_signed_sec": -abs(gap) if gap is not None else None,
                    "gap_abs_sec": gap, "side": 0.0, "threat_level": "high" if battle.get("behind_catches_player_by_end") else "medium",
                }, behind, target_tag="THREAT")
                if isinstance(nearest_field_by_role.get("behind"), dict):
                    car = _apply_field_bits(car, nearest_field_by_role.get("behind"))
                cars.append(car)

            def _priority(car):
                role = str(car.get("role") or "").lower()
                tag = str(car.get("tag") or "").upper()
                p = 0.0
                if role == "alongside": p -= 100.0
                if tag == "THREAT": p -= 60.0
                if tag == "TARGET": p -= 50.0
                try: p += float(car.get("gap_abs_sec") or 99.0)
                except Exception: p += 99.0
                return p
            cars = sorted(cars, key=_priority)[:6]

            lap_pct = self._safe_overlay_pct(
                tel.get("lap_dist_pct", coach.get("lap_dist_pct", getattr(self, "last_lap_dist_pct", 0.0))),
                0.0,
            ) or 0.0
            # Aura is back to pure 360 awareness. Do not send/paint a track map,
            # brake signs, gear signs, or fake road geometry into the windshield HUD.
            local_track_map = {}
            track_preview = []

            # Exact baseline steering target for the purple top trace. This comes
            # from the loaded baseline dataframe at the current lap-distance point.
            # No derived track-bend fallback: if a baseline has steering, show it;
            # if it does not, do not invent it.
            baseline_steering = None
            baseline_steering_source = "none"
            baseline_steering_unit = "unknown"
            baseline_steering_column = ""
            steer_info = self._baseline_steering_for_aura_at_pct(lap_pct)
            baseline_steering_deg = None
            if isinstance(steer_info, dict) and steer_info.get("value") not in [None, "", "--", "Unknown", "Unavailable"]:
                try:
                    baseline_steering = float(steer_info.get("value"))
                    baseline_steering_source = str(steer_info.get("source") or "baseline_df")
                    baseline_steering_unit = str(steer_info.get("unit") or "unknown")
                    baseline_steering_column = str(steer_info.get("column") or "")
                    baseline_steering_deg = self._aura_steering_degrees_for_display(baseline_steering, baseline_steering_unit)
                except Exception:
                    baseline_steering = None
                    baseline_steering_deg = None
                    baseline_steering_source = "none"
                    baseline_steering_unit = "unknown"
                    baseline_steering_column = ""

            target_brake_pct = self._safe_scalar_float(coach.get("target_brake_pct"), 0.0)
            target_throttle_pct = self._safe_scalar_float(coach.get("target_throttle_pct"), 100.0)
            baseline_brake_pct = self._safe_scalar_float(coach.get("baseline_brake_pct"), target_brake_pct)
            baseline_throttle_pct = self._safe_scalar_float(coach.get("baseline_throttle_pct"), target_throttle_pct)

            # Aura all-in-one driver hints. These come from the existing brake-coach
            # packet so Aura does not duplicate turn-selection or baseline logic.
            upcoming_peak_brake_pct = self._safe_scalar_float(
                coach.get("peak_brake_pct", coach.get("target_brake_pct", target_brake_pct)),
                None,
            )
            if upcoming_peak_brake_pct is None:
                upcoming_peak_brake_pct = 0.0
            upcoming_peak_brake_pct = max(0.0, min(100.0, float(upcoming_peak_brake_pct)))
            upcoming_gear = self._safe_scalar_int(coach.get("target_gear", coach.get("recommended_gear", None)), None)
            current_gear = self._safe_scalar_int(coach.get("gear", tel.get("gear", 0)), 0)
            brake_marker_time_sec = self._safe_scalar_float(coach.get("time_to_brake_sec"), None)
            brake_marker_distance_m = self._safe_scalar_float(coach.get("distance_to_brake_m"), None)
            brake_marker_required = bool(coach.get("braking_required", upcoming_peak_brake_pct >= 8.0))
            next_turn_label = str(coach.get("next_turn") or "").strip()
            next_turn_num = str(coach.get("next_turn_num") or "").strip()

            controls = {
                "phase": str(coach.get("phase") or "cruise"),
                "brake_pct": self._safe_scalar_float(coach.get("driver_brake_pct", coach.get("brake_pct", tel.get("brake", 0.0))), 0.0),
                "throttle_pct": self._safe_scalar_float(coach.get("driver_throttle_pct", coach.get("throttle_pct", tel.get("throttle", 0.0))), 0.0),
                "target_brake_pct": target_brake_pct,
                "target_throttle_pct": target_throttle_pct,
                "baseline_brake_pct": baseline_brake_pct,
                "baseline_throttle_pct": baseline_throttle_pct,
                "steering": self._safe_scalar_float(coach.get("steering", coach.get("steering_deg", tel.get("steering", 0.0))), 0.0),
                "baseline_steering": round(float(baseline_steering), 4) if baseline_steering is not None else None,
                "baseline_steering_deg": round(float(baseline_steering_deg), 3) if baseline_steering_deg is not None else None,
                "baseline_steering_source": baseline_steering_source,
                "baseline_steering_unit": baseline_steering_unit,
                "baseline_steering_column": baseline_steering_column,
                "baseline_steering_valid": bool(baseline_steering_deg is not None),
                "next_turn": next_turn_label or None,
                "next_turn_num": next_turn_num or None,
                "upcoming_peak_brake_pct": round(float(upcoming_peak_brake_pct), 1),
                "upcoming_gear": int(upcoming_gear) if upcoming_gear not in [None, 0] else None,
                "current_gear": int(current_gear or 0),
                "brake_marker_time_sec": round(float(brake_marker_time_sec), 2) if brake_marker_time_sec is not None else None,
                "brake_marker_distance_m": round(float(brake_marker_distance_m), 1) if brake_marker_distance_m is not None else None,
                "brake_marker_required": bool(brake_marker_required),
                "brake_start_pct": coach.get("brake_start_pct"),
                "apex_pct": coach.get("apex_pct"),
            }
            return {
                "enabled": True,
                "mode": mode,
                "action": action,
                "summary": summary,
                "footer": "360 awareness",
                "lap": self._safe_scalar_int(tel.get("lap", self.last_lap_num), self.last_lap_num),
                "lap_dist_pct": round(float(lap_pct), 5),
                "position": self._safe_scalar_int(tel.get("position", 0), 0) or None,
                "side_state": side_state,
                "controls": controls,
                "track_preview": [],
                "local_track_map": {},
                "cars": cars,
                "opponent_primary_role": primary_role,
                "truth_mode": "radar_plus_opponent_model_packet",
            }
        except Exception:
            return {
                "enabled": True,
                "mode": "unavailable",
                "summary": "Aura unavailable",
                "action": "AURA",
                "cars": [],
                "side_state": {"left": False, "right": False, "label": "CLEAR", "callout": "SPACE CLEAR"},
                "controls": {"phase": "cruise", "brake_pct": 0.0, "throttle_pct": 0.0, "target_brake_pct": 0.0, "target_throttle_pct": 100.0},
            }

    def _update_overlay_aura(self, tel, *, field_packet=None, opponent_packet=None):
        """Push Valor Aura state into overlay without direct SDK reads."""
        try:
            overlay = getattr(self, "overlay", None)
            if overlay is None or not hasattr(overlay, "update_aura_packet"):
                return
            now = time.time()
            if (now - float(getattr(self, "_last_overlay_aura_update", 0.0) or 0.0)) < (1.0 / 30.0):
                return
            self._last_overlay_aura_update = now
            packet = self._build_overlay_aura_packet(
                tel,
                field_packet=field_packet,
                opponent_packet=opponent_packet,
                radar_packet=getattr(self, "_last_overlay_radar_packet", {}),
                coach_packet=getattr(self, "_last_overlay_coach_packet", {}),
            )
            self._last_overlay_aura_packet = packet if isinstance(packet, dict) else {}
            overlay.update_aura_packet(packet)
        except Exception:
            pass

    def _build_opponent_model_packet(self, live_packet=None, field_packet=None, strategy_packet=None):
        try:
            if live_packet is None:
                live_packet = self._build_live_status_packet()
            if field_packet is None:
                field_packet = getattr(self, "_last_overlay_field_packet", {})
            turn_packet = self._build_opponent_turn_packet_from_memory(field_packet if isinstance(field_packet, dict) else None)
            if strategy_packet is None:
                try:
                    strategy_packet = StrategyEngineBuilder.build_packet(
                        track_name=self.human_track_name if self.session_context_ready else "the track",
                        session_type=self.session_type,
                        live_packet=live_packet,
                        progression_packet=self.progression_packet,
                        current_focus_turn=(self.school_focus or {}).get("turn_name") if isinstance(self.school_focus, dict) else None,
                    )
                except Exception:
                    strategy_packet = "{}"
            packet = OpponentModelBuilder.build_packet(
                live_packet=live_packet,
                track_knowledge_packet=self.track_knowledge_packet,
                strategy_packet=strategy_packet,
                field_packet=field_packet,
                opponent_turn_packet=turn_packet,
            )
            self.last_opponent_model_packet = packet or "{}"
            self._last_opponent_model_update = time.time()
            return self.last_opponent_model_packet
        except Exception:
            self.last_opponent_model_packet = self.last_opponent_model_packet or "{}"
            return self.last_opponent_model_packet

    def _update_overlay_field(self, tel):
        """Push Valor Race Board / Battle Board state into the overlay and opponent model."""
        try:
            now = time.time()
            # Standings are dense; do the model at 10 Hz. The same packet now
            # feeds PTT/opponent intelligence even if the visual overlay is closed.
            if (now - float(getattr(self, "_last_overlay_field_update", 0.0) or 0.0)) < 0.10:
                return
            self._last_overlay_field_update = now
            field_packet = self._build_overlay_field_packet(tel)
            if isinstance(field_packet, dict):
                self._last_overlay_field_packet = field_packet
                self._update_opponent_turn_memory_from_field_packet(field_packet)
                try:
                    live_packet = self._build_live_status_packet()
                except Exception:
                    live_packet = None
                opponent_packet = self._build_opponent_model_packet(live_packet=live_packet, field_packet=field_packet)
                self._update_overlay_aura(tel, field_packet=field_packet, opponent_packet=opponent_packet)
            overlay = getattr(self, "overlay", None)
            if overlay is not None and hasattr(overlay, "update_field_packet"):
                overlay.update_field_packet(field_packet)
            try:
                if self._team_hub_available() and getattr(self, "team_hub_engine", None) is not None:
                    self.team_hub_engine.update_tow_control_live(field_packet)
                    if overlay is not None and hasattr(overlay, "update_tow_packet"):
                        ctx = self._team_context() or {}
                        tow = ((ctx.get("team_games") or {}).get("tow_control") or {}) if isinstance(ctx, dict) else {}
                        overlay.update_tow_packet(tow)
            except Exception:
                pass
        except Exception:
            pass

    def _overlay_forward_pct(self, a, b):
        try:
            a = float(a) % 1.0
            b = float(b) % 1.0
            d = b - a
            if d < 0:
                d += 1.0
            return d
        except Exception:
            return 0.0

    def _overlay_pct_in_span(self, pct, start, end):
        try:
            pct = float(pct) % 1.0
            start = float(start) % 1.0
            end = float(end) % 1.0
            if start <= end:
                return start <= pct <= end
            return pct >= start or pct <= end
        except Exception:
            return False

    def _build_overlay_coach_packet(self, tel):
        """Build Valor's brake/throttle coach overlay packet.

        This is display-only. It uses the same telemetry snapshot and turn
        profiles Valor already has; the overlay does not read iRacing or run
        analysis on its own.
        """
        try:
            tel = tel if isinstance(tel, dict) else {}
            lap_pct = self._safe_overlay_pct(tel.get("lap_dist_pct", self.last_lap_dist_pct), 0.0) or 0.0
            speed = self._safe_scalar_float(tel.get("speed", 0.0), 0.0)
            brake = self._safe_scalar_float(tel.get("brake", 0.0), 0.0)
            throttle = self._safe_scalar_float(tel.get("throttle", 0.0), 0.0)
            steering = self._safe_scalar_float(tel.get("steering", 0.0), 0.0)
            gear = self._safe_scalar_int(tel.get("gear", 0), 0)
            turns = self._build_overlay_map_turns()
            if not turns:
                return {
                    "enabled": True,
                    "phase": "cruise",
                    "lap_dist_pct": round(float(lap_pct), 5),
                    "speed_mph": round(speed, 1),
                    "brake_pct": round(brake, 1),
                    "throttle_pct": round(throttle, 1),
                    "steering": round(steering, 4),
                    "gear": gear,
                    "next_turn": "--",
                }

            # Prefer the turn that is already latched. This prevents close corners
            # from stealing the coach display right as you enter the brake zone.
            # The coach does not switch to the next turn until at least halfway
            # through the current turn's exit/throttle-out phase.
            rows = []
            for t in turns:
                bs = self._safe_overlay_pct(t.get("brake_start", t.get("start")), None)
                apex = self._safe_overlay_pct(t.get("apex"), None)
                throttle_pickup = self._safe_overlay_pct(t.get("throttle_pickup"), None)
                exit_pct = self._safe_overlay_pct(t.get("throttle_out", t.get("end")), None)
                if bs is None or apex is None:
                    continue
                if throttle_pickup is None:
                    throttle_pickup = apex
                if exit_pct is None:
                    exit_pct = self._safe_overlay_pct(t.get("end"), throttle_pickup) or throttle_pickup

                arm = (bs - 0.035) % 1.0
                exit_span = self._overlay_forward_pct(throttle_pickup, exit_pct)
                # Release after half the exit/throttle-out window. If the profile's
                # exit window is tiny, use track-out/end as the release instead.
                if exit_span > 0.0015:
                    release_pct = (float(throttle_pickup) + exit_span * 0.55) % 1.0
                else:
                    release_pct = exit_pct
                in_hold_window = self._overlay_pct_in_span(lap_pct, arm, release_pct)
                dist_to_brake = self._overlay_forward_pct(lap_pct, bs)
                key = f"{str(t.get('name') or '')}|{str(t.get('num') or '')}"
                rows.append({
                    "key": key,
                    "turn": t,
                    "arm": arm,
                    "bs": bs,
                    "apex": apex,
                    "throttle_pickup": throttle_pickup,
                    "exit_pct": exit_pct,
                    "release_pct": release_pct,
                    "in_hold_window": bool(in_hold_window),
                    "dist_to_brake": dist_to_brake,
                })

            if not rows:
                self._overlay_coach_latched_turn_key = None
                return {"enabled": True, "phase": "cruise", "lap_dist_pct": round(float(lap_pct), 5)}

            latched_key = str(getattr(self, "_overlay_coach_latched_turn_key", "") or "")
            latched_row = None
            if latched_key:
                for row in rows:
                    if row["key"] == latched_key and row.get("in_hold_window"):
                        latched_row = row
                        break
                if latched_row is None:
                    self._overlay_coach_latched_turn_key = None

            if latched_row is not None:
                selected = latched_row
            else:
                rows.sort(key=lambda row: (-1.0 if row.get("in_hold_window") else row.get("dist_to_brake", 1.0), row.get("dist_to_brake", 1.0)))
                selected = rows[0]
                if selected.get("in_hold_window"):
                    self._overlay_coach_latched_turn_key = selected.get("key")
                    self._overlay_coach_latched_at = time.time()

            dist_to_brake_pct = selected["dist_to_brake"]
            turn = selected["turn"]
            arm = selected["arm"]
            bs = selected["bs"]
            apex = selected["apex"]
            throttle_pickup = selected["throttle_pickup"]
            exit_pct = selected["exit_pct"]
            release_pct = selected["release_pct"]

            phase = "cruise"
            target_brake = 0.0
            target_throttle = 100.0
            peak = max(0.0, self._safe_scalar_float(turn.get("peak_brake_pct", 0.0), 0.0))
            braking_required = bool(peak >= 8.0)
            distance_to_exit_pct = self._overlay_forward_pct(lap_pct, exit_pct)
            if self._overlay_pct_in_span(lap_pct, arm, bs):
                phase = "armed" if braking_required else "approach"
                target_throttle = 100.0
            elif self._overlay_pct_in_span(lap_pct, bs, apex):
                if braking_required:
                    phase = "brake"
                    span = max(0.0001, self._overlay_forward_pct(bs, apex))
                    progress = max(0.0, min(1.0, self._overlay_forward_pct(bs, lap_pct) / span))
                    # O13: target brake releases to zero by apex. The peak is still
                    # shown separately, but the center target no longer implies 40%
                    # brake at apex when the baseline is actually released.
                    target_brake = peak * (1.0 - progress)
                    target_throttle = 0.0
                else:
                    phase = "roll"
                    target_brake = 0.0
                    target_throttle = 100.0
            elif self._overlay_pct_in_span(lap_pct, apex, throttle_pickup):
                target_brake = 0.0
                if braking_required:
                    phase = "trail"
                    span = max(0.0001, self._overlay_forward_pct(apex, throttle_pickup))
                    progress = max(0.0, min(1.0, self._overlay_forward_pct(apex, lap_pct) / span))
                    target_throttle = min(65.0, 12.0 + progress * 53.0)
                else:
                    # No-brake / no-lift corners must stay flat. The old generic
                    # throttle ramp could show a fake 60-70% target as the HUD
                    # crossed a turn boundary when baseline pedals were absent.
                    phase = "flat"
                    target_throttle = 100.0
            elif self._overlay_pct_in_span(lap_pct, throttle_pickup, exit_pct):
                target_brake = 0.0
                if braking_required:
                    phase = "throttle"
                    span = max(0.0001, self._overlay_forward_pct(throttle_pickup, exit_pct))
                    progress = max(0.0, min(1.0, self._overlay_forward_pct(throttle_pickup, lap_pct) / span))
                    target_throttle = min(100.0, 65.0 + progress * 35.0)
                else:
                    phase = "flat"
                    target_throttle = 100.0
            else:
                phase = "cruise"
                target_brake = 0.0
                target_throttle = 100.0

            target_source = "heuristic"
            baseline_pedals = self._baseline_target_pedals_at_pct(lap_pct)
            baseline_full_throttle = False
            baseline_steering = None
            if isinstance(baseline_pedals, dict):
                # Baseline truth wins over the generic phase ramp. This is the key
                # fix for high-speed no-lift corners like Watkins Glen Boot T2/T3/T4,
                # where the old visualization could incorrectly ask for 60-70%
                # throttle even though the baseline is flat.
                target_brake = self._safe_scalar_float(baseline_pedals.get("brake_pct"), target_brake)
                target_throttle = self._safe_scalar_float(baseline_pedals.get("throttle_pct"), target_throttle)
                target_source = "baseline"
                baseline_full_throttle = bool(baseline_pedals.get("full_throttle", False))
                baseline_steering = baseline_pedals.get("steering")
                if baseline_full_throttle and not braking_required:
                    phase = "flat"
                    target_brake = 0.0
                    target_throttle = 100.0

            # Convert lap percentage distance into an approximate real value.
            track_len = self._safe_scalar_float(getattr(self.analyzer, "track_length_m", 0.0), 0.0)
            if track_len <= 100.0:
                track_len = 5000.0
            dist_to_brake_m = dist_to_brake_pct * track_len
            dist_to_exit_m = distance_to_exit_pct * track_len
            speed_mps = max(1.0, speed * 0.44704)
            time_to_brake = dist_to_brake_m / speed_mps if phase in {"cruise", "armed"} else 0.0
            target_gear = self._safe_scalar_int(turn.get("recommended_gear", 0), 0)
            if not target_gear:
                target_gear = self._baseline_target_gear_for_turn_window(bs, exit_pct, apex) or 0

            return {
                "enabled": True,
                "phase": phase,
                "lap_dist_pct": round(float(lap_pct), 5),
                "speed_mph": round(speed, 1),
                "brake_pct": round(brake, 1),
                "throttle_pct": round(throttle, 1),
                "steering": round(steering, 4),
                "baseline_steering": round(float(baseline_steering), 4) if baseline_steering is not None else None,
                "gear": gear,
                "next_turn": str(turn.get("name") or "--"),
                "next_turn_num": str(turn.get("num") or "--"),
                "brake_start_pct": round(float(bs), 5),
                "apex_pct": round(float(apex), 5),
                "throttle_pickup_pct": round(float(throttle_pickup), 5),
                "exit_pct": round(float(exit_pct), 5),
                "release_pct": round(float(release_pct), 5),
                "arm_pct": round(float(arm), 5),
                "peak_brake_pct": round(max(0.0, min(100.0, self._safe_scalar_float(turn.get("peak_brake_pct", 0.0), 0.0))), 1),
                "braking_required": bool(braking_required),
                "target_brake_pct": round(max(0.0, min(100.0, target_brake)), 1),
                "target_throttle_pct": round(max(0.0, min(100.0, target_throttle)), 1),
                "baseline_brake_pct": round(max(0.0, min(100.0, target_brake)), 1) if target_source == "baseline" else None,
                "baseline_throttle_pct": round(max(0.0, min(100.0, target_throttle)), 1) if target_source == "baseline" else None,
                "driver_brake_pct": round(brake, 1),
                "driver_throttle_pct": round(throttle, 1),
                "target_source": target_source,
                "baseline_pedal_truth": bool(target_source == "baseline"),
                "baseline_full_throttle": bool(baseline_full_throttle),
                "target_gear": int(target_gear) if target_gear else None,
                "time_to_brake_sec": round(max(0.0, time_to_brake), 2) if time_to_brake is not None else None,
                "distance_to_brake_m": round(max(0.0, dist_to_brake_m), 1),
                "distance_to_exit_m": round(max(0.0, dist_to_exit_m), 1),
                "track_length_m": round(track_len, 1),
            }
        except Exception:
            return {"enabled": True, "phase": "cruise"}

    def _update_overlay_coach(self, tel):
        """Push brake/throttle coach state into the overlay without new SDK reads."""
        try:
            now = time.time()
            # Faster HUD refresh for brake/throttle bars. This still does not add
            # any iRacing SDK reads; it only republishes the already captured telemetry snapshot.
            # O12: maximum practical HUD cadence. This does not read iRacing again;
            # it just forwards the telemetry snapshot already captured by the passive loop.
            if (now - float(getattr(self, "_last_overlay_coach_update", 0.0) or 0.0)) < 0.016:
                return
            self._last_overlay_coach_update = now
            packet = self._build_overlay_coach_packet(tel)
            self._last_overlay_coach_packet = packet if isinstance(packet, dict) else {}
            self._pulse_coach_update(packet, tel)
            overlay = getattr(self, "overlay", None)
            if overlay is None or not hasattr(overlay, "update_coach_packet"):
                return
            overlay.update_coach_packet(packet)
        except Exception:
            pass

    def _update_overlay_delta(self, tel):
        """Push live timing data into the overlay without increasing SDK reads."""
        try:
            overlay = getattr(self, "overlay", None)
            if overlay is None or not hasattr(overlay, "update_delta_packet"):
                return
            now = time.time()
            # Keep overlay updates light. The overlay redraw loop is 4 Hz; this
            # packet refresh at ~10 Hz is enough for a smooth HUD without adding
            # noise to the passive loop.
            if (now - float(getattr(self, "_last_overlay_delta_update", 0.0) or 0.0)) < 0.05:
                return
            self._last_overlay_delta_update = now
            overlay.update_delta_packet(self._build_overlay_delta_packet(tel))
        except Exception:
            pass

    def _install_overlay_audio_tap(self):
        """Mirror every Valor speech call into the overlay without changing audio behavior."""
        try:
            if getattr(self, "audio", None) is None:
                return
            original = getattr(self.audio, "speak", None)
            if not callable(original):
                return
            if getattr(original, "_valor_overlay_wrapped", False):
                return
            self._audio_speak_original = original

            def _speak_with_overlay(text, client=None, *args, **kwargs):
                category = str(kwargs.get("category", "general") or "general").lower()
                if category != "flavor":
                    try:
                        self._update_overlay_radio_call(
                            text,
                            category=kwargs.get("category", "general"),
                            priority=kwargs.get("priority", 3),
                        )
                    except Exception:
                        pass
                    return original(normalize_time_text_for_speech(text), client, *args, **kwargs)

                accepted = original(normalize_time_text_for_speech(text), client, *args, **kwargs)
                if accepted is not False:
                    try:
                        self._update_overlay_radio_call(
                            text,
                            category=kwargs.get("category", "flavor"),
                            priority=kwargs.get("priority", 3),
                        )
                    except Exception:
                        pass
                return accepted

            try:
                _speak_with_overlay._valor_overlay_wrapped = True
            except Exception:
                pass
            self.audio.speak = _speak_with_overlay
        except Exception:
            pass

    def _start_radio_diag(self, driver_text):
        with self._radio_diag_lock:
            self._radio_diag = {
                "active": True,
                "driver_text": str(driver_text or ""),
                "started_at": time.time(),
                "listen_started_at": None,
                "listen_finished_at": None,
                "transcribe_started_at": None,
                "transcribe_finished_at": None,
                "process_started_at": None,
                "spoken_enqueued_at": None,
                "tts_playback_started_at": None,
                "tts_route": None,
            }

    def _mark_radio_diag(self, key, value=None):
        with self._radio_diag_lock:
            if not self._radio_diag.get("active"):
                return
            self._radio_diag[key] = time.time() if value is None else value

    def _emit_radio_diag_summary(self, status="ok"):
        with self._radio_diag_lock:
            diag = dict(self._radio_diag or {})
            self._radio_diag = {}
        if not diag.get("active"):
            return

        def _ms(start_key, end_key):
            s = diag.get(start_key)
            e = diag.get(end_key)
            if s is None or e is None:
                return None
            return round((float(e) - float(s)) * 1000.0, 1)

        listen_ms = _ms("listen_started_at", "listen_finished_at")
        transcribe_ms = _ms("transcribe_started_at", "transcribe_finished_at")
        think_ms = _ms("process_started_at", "spoken_enqueued_at")
        tts_start_ms = _ms("spoken_enqueued_at", "tts_playback_started_at")
        total_to_audio_ms = _ms("listen_started_at", "tts_playback_started_at")
        route = diag.get("tts_route") or "pending"
        ptt_route = diag.get("ptt_route") or "unresolved"

        parts = [f"RADIO LATENCY [{status}]"]
        if listen_ms is not None:
            parts.append(f"listen={listen_ms}ms")
        if transcribe_ms is not None:
            parts.append(f"transcribe={transcribe_ms}ms")
        if think_ms is not None:
            parts.append(f"think={think_ms}ms")
        if tts_start_ms is not None:
            parts.append(f"tts_start={tts_start_ms}ms")
        if total_to_audio_ms is not None:
            parts.append(f"total_to_audio={total_to_audio_ms}ms")
        parts.append(f"tts_route={route}")
        if ptt_route:
            parts.append(f"ptt_route={ptt_route}")
        try:
            self.gui.log_message("SYSTEM: " + " | ".join(parts), "#8888ff")
        except Exception:
            pass

    def _on_audio_diagnostic(self, event_name, payload):
        payload = payload if isinstance(payload, dict) else {}
        # O8 overlay ticker: this must run for every Valor speech call, not only
        # active PTT diagnostics. It starts the one-line radio ticker when audio
        # playback actually begins.
        try:
            if event_name == "tts_playback_start":
                self._update_overlay_radio_playback_start(payload)
        except Exception:
            pass

        try:
            if str(event_name) in {"mic_available", "mic_unavailable"}:
                self._refresh_microphone_ui()
        except Exception:
            pass

        with self._radio_diag_lock:
            if not self._radio_diag.get("active"):
                return
            if event_name == "tts_enqueued" and self._radio_diag.get("spoken_enqueued_at") is None:
                self._radio_diag["spoken_enqueued_at"] = time.time()
            elif event_name == "tts_playback_start" and self._radio_diag.get("tts_playback_started_at") is None:
                self._radio_diag["tts_playback_started_at"] = time.time()
                self._radio_diag["tts_route"] = payload.get("route") or self._radio_diag.get("tts_route")
                threading.Thread(target=self._emit_radio_diag_summary, kwargs={"status": "ok"}, daemon=True).start()
            elif event_name == "tts_route_error":
                self._radio_diag["tts_route"] = payload.get("route") or self._radio_diag.get("tts_route")
    
    def _data_manifest_path(self):
        try:
            return Config.live_data_path("valor_data_manifest.json")
        except Exception:
            return os.path.join(os.getcwd(), "valor_data_manifest.json")

    def _read_local_data_manifest(self):
        try:
            path = self._data_manifest_path()
            if path and os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                return raw if isinstance(raw, dict) else {}
        except Exception:
            pass
        return {}

    def _current_local_data_version(self):
        manifest = self._read_local_data_manifest()
        version = str(manifest.get("dataVersion") or "").strip()
        if version:
            return version
        return str(getattr(Config, "LOCAL_DATA_VERSION", "") or "").strip()

    def _data_version_key(self, value):
        try:
            parts = re.findall(r"\d+", str(value or ""))
            return tuple(int(p) for p in parts) if parts else tuple()
        except Exception:
            return tuple()

    def _is_remote_data_newer(self, remote_version, local_version=None):
        remote_version = str(remote_version or "").strip()
        local_version = str(local_version if local_version is not None else self._current_local_data_version() or "").strip()
        if not remote_version:
            return False
        if not local_version:
            return True
        if remote_version == local_version:
            return False
        remote_key = self._data_version_key(remote_version)
        local_key = self._data_version_key(local_version)
        if remote_key and local_key and remote_key != local_key:
            return remote_key > local_key
        return remote_version != local_version


    def _safe_gui_after(self, callback, *args, **kwargs):
        try:
            if callable(callback):
                self.root.after(0, lambda: callback(*args, **kwargs))
                return True
        except Exception:
            pass
        try:
            if callable(callback):
                callback(*args, **kwargs)
                return True
        except Exception:
            pass
        return False

    def _refresh_app_update_status(self, source="bootstrap"):
        """Check Wix AppReleases after bootstrap and show the app update card.

        This is intentionally separate from baseline/data updates. It does not
        touch DataReleases, LOCAL_DATA_VERSION, or the baseline auto-updater.
        """
        try:
            if not bool(getattr(Config, "APP_UPDATE_ENABLED", True)):
                try:
                    self.gui.clear_app_update_notice()
                except Exception:
                    pass
                return False

            engine = getattr(self, "_app_update_engine", None)
            if engine is None:
                try:
                    self.gui.log_message("SYSTEM: App updater unavailable.", "#ffaa00")
                except Exception:
                    pass
                return False

            release = dict(getattr(self, "release_info", {}) or {})
            status = engine.build_status(release)
            self.app_update_status = dict(status or {})

            local_version = str(status.get("local_version") or getattr(Config, "APP_VERSION", "missing"))
            remote_version = str(status.get("remote_version") or release.get("latestVersion") or release.get("version") or "")
            url = str(status.get("download_url") or status.get("installer_url") or "").strip()
            sha = str(status.get("sha256") or "").strip()

            try:
                self.gui.log_message(f"SYSTEM: Local app version = {local_version}", "#ffaa00")
                self.gui.log_message(
                    "SYSTEM: App release check -> "
                    f"active={release.get('active')} remote={remote_version or '--'} "
                    f"state={status.get('state')} url={'yes' if url else 'no'} sha={'yes' if sha else 'no'}",
                    "#ffaa00" if status.get("available") else "#888888"
                )
            except Exception:
                pass

            if status.get("available") or status.get("ready") or status.get("state") in {"available", "ready", "downloading", "failed"}:
                try:
                    self.gui.update_app_update_notice(status)
                except Exception as e:
                    try:
                        self.gui.log_message(f"SYSTEM: Could not show update card: {e}", "#ff3333")
                    except Exception:
                        pass
                try:
                    if status.get("available") or status.get("ready"):
                        version = str(status.get("remote_version") or status.get("version") or remote_version or "update").strip() or "update"
                        st = self._flavor_state()
                        key = f"app_update_available:{version}"
                        if not st.get(key):
                            if self._emit_flavor_event(
                                "app_update_available",
                                {"now": time.time(), "version": version, "remote_version": version, "dedupe_key": f"flavor_app_update_available_{version}"},
                                source="app_update_available",
                            ):
                                st[key] = True
                except Exception:
                    pass
                return True

            try:
                self.gui.clear_app_update_notice()
            except Exception:
                pass
            return False

        except Exception as e:
            try:
                self.gui.log_message(f"SYSTEM: App update check failed: {e}", "#ff3333")
            except Exception:
                pass
            return False

    def _start_app_update_download(self):
        if bool(getattr(self, "_app_update_in_progress", False)):
            try:
                self.gui.log_message("SYSTEM: App update download already in progress.", "#ffaa00")
            except Exception:
                pass
            return

        engine = getattr(self, "_app_update_engine", None)
        if engine is None:
            try:
                self.gui.log_message("SYSTEM: App updater unavailable.", "#ff3333")
            except Exception:
                pass
            return

        release = dict(getattr(self, "release_info", {}) or {})
        status = engine.build_status(release)
        self.app_update_status = dict(status or {})

        if not status.get("available") and not status.get("ready"):
            try:
                self.gui.log_message("SYSTEM: No app update is available.", "#888888")
                self.gui.clear_app_update_notice()
            except Exception:
                pass
            return

        if status.get("ready") and status.get("installer_path"):
            try:
                self.gui.update_app_update_notice(status)
            except Exception:
                pass
            return

        status["state"] = "downloading"
        self.app_update_status = status
        try:
            self.gui.update_app_update_notice(status)
        except Exception:
            pass

        self._app_update_in_progress = True
        threading.Thread(target=self._app_update_download_worker, args=(release,), daemon=True).start()

    def _app_update_download_worker(self, release):
        try:
            engine = getattr(self, "_app_update_engine", None)
            if engine is None:
                raise RuntimeError("app updater unavailable")

            result = engine.download_installer(release)
            installer_path = str(result.get("installerPath") or result.get("installer_path") or "").strip()

            status = engine.build_status(release)
            status.update({
                "state": "ready",
                "available": True,
                "downloaded": True,
                "ready": True,
                "installer_path": installer_path,
                "error": "",
            })
            self.app_update_status = status

            self._safe_gui_after(self.gui.update_app_update_notice, status)
            self._safe_gui_after(
                self.gui.log_message,
                f"SYSTEM: App update downloaded and verified: {status.get('remote_version') or status.get('version')}",
                "#33ff99"
            )

        except Exception as e:
            status = dict(getattr(self, "app_update_status", {}) or {})
            status.update({
                "state": "failed",
                "available": True,
                "downloaded": False,
                "ready": False,
                "error": str(e),
            })
            self.app_update_status = status
            self._safe_gui_after(self.gui.update_app_update_notice, status)
            self._safe_gui_after(self.gui.log_message, f"SYSTEM: App update failed: {e}", "#ff3333")

        finally:
            self._app_update_in_progress = False

    def _install_verified_app_update(self):
        engine = getattr(self, "_app_update_engine", None)
        if engine is None:
            try:
                self.gui.log_message("SYSTEM: App updater unavailable.", "#ff3333")
            except Exception:
                pass
            return

        status = dict(getattr(self, "app_update_status", {}) or {})
        installer_path = str(status.get("installer_path") or "").strip()

        if not installer_path:
            cached = engine.get_verified_cached_update(getattr(self, "release_info", {}) or {})
            installer_path = str(cached or "").strip()

        if not installer_path:
            try:
                self.gui.log_message("SYSTEM: No verified installer is ready. Download the update first.", "#ffaa00")
            except Exception:
                pass
            return

        try:
            self.gui.log_message(f"SYSTEM: Launching verified update installer: {installer_path}", "#ffaa00")
        except Exception:
            pass

        # Launch the installer BEFORE shutting Valor down. This avoids the source-run
        # race where the GUI closes but the shell handoff never surfaces. Only close
        # Valor after Windows confirms a launch path was accepted.
        ok, msg = engine.launch_installer_after_delay(installer_path, delay_sec=1)
        if not ok:
            try:
                self.gui.log_message(f"SYSTEM: Could not launch installer: {msg}", "#ff3333")
            except Exception:
                pass
            return

        try:
            self.gui.log_message(f"SYSTEM: Installer launch accepted ({msg}). Valor will close after the installer has time to surface.", "#33ff99")
        except Exception:
            pass

        def _close_after_installer_launch():
            try:
                if getattr(self, "overlay", None) is not None:
                    self.overlay.stop()
            except Exception:
                pass
            try:
                self.audio.interrupt()
            except Exception:
                pass
            try:
                self.is_running = False
            except Exception:
                pass
            try:
                self.telemetry.shutdown()
            except Exception:
                pass
            try:
                self.root.destroy()
            except Exception:
                try:
                    sys.exit(0)
                except Exception:
                    pass

        try:
            self.root.after(12000, _close_after_installer_launch)
        except Exception:
            _close_after_installer_launch()

    def _log_data_release_status(self):
        local_version = self._current_local_data_version()
        data_release = dict(self.data_release_info or {})

        remote_version = str(data_release.get("dataVersion", "") or "").strip()
        remote_active = bool(data_release.get("active", False))
        remote_required = bool(data_release.get("required", False))
        remote_notes = str(data_release.get("notes", "") or "").strip()

        if not remote_active:
            return False
        if not local_version or not remote_version:
            return False
        if not self._is_remote_data_newer(remote_version, local_version):
            self.gui.log_message(
                f"SYSTEM: Data package current. Local={local_version}",
                "#33ff99"
            )
            return False

        self.gui.log_message(
            f"SYSTEM: New data package available. Local={local_version} Remote={remote_version}",
            "#ffaa00"
        )

        if remote_notes:
            self.gui.log_message(
                f"SYSTEM: Data release notes: {remote_notes}",
                "#ffaa00"
            )

        if remote_required:
            self.gui.log_message(
                "SYSTEM: Data update is marked required. Valor will download and install the data pack now.",
                "#ffaa00"
            )
        return True

    def _safe_extract_zip(self, zip_obj, target_dir):
        target_dir_abs = os.path.abspath(target_dir)
        for member in zip_obj.infolist():
            member_name = str(member.filename or "")
            if not member_name or member_name.startswith(("/", "\\")):
                raise ValueError(f"Unsafe zip entry: {member_name}")
            target_path = os.path.abspath(os.path.join(target_dir_abs, member_name))
            if target_path != target_dir_abs and not target_path.startswith(target_dir_abs + os.sep):
                raise ValueError(f"Unsafe zip path: {member_name}")
        zip_obj.extractall(target_dir_abs)

    def _download_data_pack_to_cache(self, download_url, remote_version):
        download_url = str(download_url or "").strip()
        if not download_url:
            return None, "missing downloadUrl"
        cache_dir = Config.cache_path("data_updates")
        os.makedirs(cache_dir, exist_ok=True)
        safe_version = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(remote_version or "data"))
        out_path = os.path.join(cache_dir, f"valor_data_{safe_version}.zip")
        max_bytes = int(getattr(Config, "DATA_UPDATE_MAX_BYTES", 250 * 1024 * 1024) or 250 * 1024 * 1024)
        timeout = float(getattr(Config, "DATA_UPDATE_TIMEOUT_SEC", 45.0) or 45.0)
        req = urllib.request.Request(
            download_url,
            headers={"User-Agent": "ValorDesktop/0.1", "Accept": "application/zip,application/octet-stream,*/*"},
            method="GET",
        )
        total = 0
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            with open(out_path, "wb") as f:
                while True:
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise RuntimeError("data pack download exceeded size limit")
                    f.write(chunk)
        if total <= 0:
            return None, "download produced empty file"
        return out_path, "ok"

    def _install_data_release_now(self, data_release=None):
        data_release = dict(data_release or self.data_release_info or {})
        remote_version = str(data_release.get("dataVersion") or "").strip()
        download_url = str(data_release.get("downloadUrl") or data_release.get("packUrl") or "").strip()
        expected_sha = str(data_release.get("sha256") or "").strip().lower()
        if not remote_version:
            return False, "data release missing dataVersion"
        if not download_url:
            return False, "data release missing downloadUrl"

        zip_path, msg = self._download_data_pack_to_cache(download_url, remote_version)
        if not zip_path:
            return False, msg

        if expected_sha:
            h = hashlib.sha256()
            with open(zip_path, "rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
            actual_sha = h.hexdigest().lower()
            if actual_sha != expected_sha:
                return False, f"SHA256 mismatch. expected={expected_sha} actual={actual_sha}"

        cache_dir = Config.cache_path("data_updates")
        temp_dir = tempfile.mkdtemp(prefix="extract_", dir=cache_dir)
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                self._safe_extract_zip(zf, temp_dir)

            required = [
                "valor_baselines.json",
                "valor_corner_maps.json",
                "valor_turn_profiles.json",
                "valor_combo_meta.json",
                "valor_track_geometry.json",
            ]
            missing = [name for name in required if not os.path.exists(os.path.join(temp_dir, name))]
            if missing:
                return False, "data pack missing required files: " + ", ".join(missing)

            live_dir = Config.live_data_dir()
            os.makedirs(live_dir, exist_ok=True)
            for name in os.listdir(temp_dir):
                src = os.path.join(temp_dir, name)
                dst = os.path.join(live_dir, name)
                if os.path.isdir(src):
                    shutil.copytree(src, dst, dirs_exist_ok=True)
                else:
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(src, dst)

            manifest_path = os.path.join(live_dir, "valor_data_manifest.json")
            manifest = {}
            try:
                if os.path.exists(manifest_path):
                    with open(manifest_path, "r", encoding="utf-8") as f:
                        loaded = json.load(f)
                    manifest = loaded if isinstance(loaded, dict) else {}
            except Exception:
                manifest = {}
            manifest.update({
                "dataVersion": remote_version,
                "downloadUrl": download_url,
                "sha256": expected_sha,
                "notes": str(data_release.get("notes") or ""),
                "installedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
            })
            with open(manifest_path, "w", encoding="utf-8") as f:
                json.dump(manifest, f, indent=2)

            try:
                Config.LOCAL_DATA_VERSION = remote_version
            except Exception:
                pass
            return True, f"installed data pack {remote_version}"
        finally:
            try:
                shutil.rmtree(temp_dir, ignore_errors=True)
            except Exception:
                pass

    def _data_update_worker(self):
        try:
            data_release = dict(self.data_release_info or {})
            remote_version = str(data_release.get("dataVersion") or "").strip()
            self.gui.log_message(f"SYSTEM: Downloading data package {remote_version}...", "#ffaa00")
            ok, msg = self._install_data_release_now(data_release)
            if ok:
                self.gui.log_message(f"SYSTEM: Data package update complete: {msg}", "#33ff99")
                try:
                    self.load_registries()
                    self.gui.log_message("SYSTEM: Live data registries reloaded from AppData.", "#33ff99")
                except Exception as e:
                    self.gui.log_message(f"SYSTEM: Data installed, but registry reload failed: {type(e).__name__} {e}", "#ffaa00")
            else:
                self.gui.log_message(f"SYSTEM: Data package update failed: {msg}", "#ff3333")
        except Exception as e:
            self.gui.log_message(f"SYSTEM: Data package update failed: {type(e).__name__} {e}", "#ff3333")
        finally:
            self._data_update_in_progress = False

    def _maybe_start_data_update(self):
        try:
            if not bool(getattr(Config, "DATA_UPDATE_AUTO_INSTALL", True)):
                return False
            data_release = dict(self.data_release_info or {})
            if not bool(data_release.get("active", False)):
                return False
            remote_version = str(data_release.get("dataVersion") or "").strip()
            if not self._is_remote_data_newer(remote_version):
                return False
            if self._data_update_in_progress:
                return True
            self._data_update_in_progress = True
            threading.Thread(target=self._data_update_worker, daemon=True).start()
            return True
        except Exception as e:
            self._data_update_in_progress = False
            try:
                self.gui.log_message(f"SYSTEM: Could not start data update: {type(e).__name__} {e}", "#ffaa00")
            except Exception:
                pass
            return False

    def _session_tone(self):
        s = (self.session_type or "").lower()
        if "race" in s: return "race"
        if "qual" in s: return "qual"
        return "practice"

    def _estimate_target_band(self, time_str):
        if not time_str or time_str == "Unavailable": return None
        try:
            if isinstance(time_str, (int, float)): total = float(time_str)
            else:
                text = str(time_str).strip()
                if ":" in text:
                    mins, secs = text.split(":", 1)
                    total = int(mins) * 60 + float(secs)
                else: total = float(text)
            mins = int(total // 60)
            secs = total - mins * 60
            sec_int = int(secs)
            tenth = int((secs - sec_int) * 10)
            if mins == 0:
                if tenth <= 2: return f"low {sec_int}s"
                if tenth <= 6: return f"mid {sec_int}s"
                # Only call something "flat" if truly within 0.2s of the whole second
                # — never round 59.9 up to "59 flat"
                return f"high {sec_int}s"
            if sec_int == 59 and tenth >= 7: return f"high {mins}:{sec_int:02d}s"
            if tenth <= 2: return f"low {mins}:{sec_int:02d}s"
            if tenth <= 6: return f"mid {mins}:{sec_int:02d}s"
            return f"high {mins}:{sec_int:02d}s"
        except Exception:
            return None

    def _target_turn_time_loss(self, turn_result):
        try:
            return max(0.0, float(turn_result.get("time_loss_seconds", 0.0) or 0.0))
        except Exception:
            return 0.0

    def _target_turn_is_trustworthy(self, turn_result):
        if not turn_result or not turn_result.get("usable_for_coaching", False):
            return False
        if turn_result.get("turn_map_valid") is False:
            return False
        conf = str(turn_result.get("confidence", turn_result.get("mapping_confidence", "high")) or "high").lower()
        if conf == "low":
            return False
        return True

    def _target_turn_debug_line(self, chosen, reason, top_loss, top_score):
        def _fmt(turn_result):
            if not turn_result:
                return "--"
            return (
                f"{turn_result.get('turn_name', '--')} "
                f"loss={self._target_turn_time_loss(turn_result):.3f} "
                f"score={self.analyzer._score_turn_for_coaching(turn_result):.3f} "
                f"conf={turn_result.get('confidence', turn_result.get('mapping_confidence', '--'))}"
            )
        return (
            "SYSTEM: Target selection "
            f"[reason={reason}] | chosen={_fmt(chosen)} | "
            f"top_loss={_fmt(top_loss)} | top_score={_fmt(top_score)}"
        )

    def _select_focus_result(self, all_turn_results):
        usable = [r for r in (all_turn_results or []) if r.get("usable_for_coaching", False)]
        if not usable:
            return None

        trustworthy = [r for r in usable if self._target_turn_is_trustworthy(r)]
        top_loss_pool = trustworthy or usable
        top_loss = max(top_loss_pool, key=lambda r: self._target_turn_time_loss(r))
        top_score = max(usable, key=lambda r: (self.analyzer._score_turn_for_coaching(r), self._target_turn_time_loss(r)))

        chosen = top_score
        reason = "score_default"
        top_loss_val = self._target_turn_time_loss(top_loss)
        top_score_val = self._target_turn_time_loss(top_score)
        loss_gap = top_loss_val - top_score_val

        # If the largest trustworthy loss is materially larger than the coaching-score
        # winner, choose the honest bigger opportunity unless the bigger-loss turn is
        # explicitly untrustworthy.
        if self._target_turn_is_trustworthy(top_loss):
            if top_score is None:
                chosen = top_loss
                reason = "largest_trustworthy_loss"
            elif top_loss.get("turn_name") == top_score.get("turn_name"):
                chosen = top_loss
                reason = "score_and_loss_align"
            elif top_loss_val >= 0.10 and (loss_gap >= 0.08 or top_score_val <= max(0.02, top_loss_val * 0.60)):
                chosen = top_loss
                reason = "largest_trustworthy_loss_forced"
            elif top_loss_val >= 0.20 and loss_gap >= 0.05:
                chosen = top_loss
                reason = "largest_trustworthy_loss_bias"
            else:
                chosen = top_score
                reason = "score_kept_close_losses"
        else:
            chosen = top_score
            reason = "score_kept_untrustworthy_loss"

        try:
            self.gui.log_message(self._target_turn_debug_line(chosen, reason, top_loss, top_score), "#8888ff")
        except Exception:
            pass
        return chosen

    def _format_gap(self, val):
        if val is None or val == "Unknown": return "--"
        try:
            f = float(val)
            if f <= 0: return "--"
            return f"+{f:.2f}"
        except Exception:
            return str(val)

    def _format_time_value(self, value, decimals=3, fallback="--"):
        """UI/log display formatter. Speech uses _time_to_speech_text."""
        return lap_time_to_display(value, decimals=decimals, fallback=fallback)

    def _time_to_speech_text(self, value):
        if value in [None, "", "--", "Unknown", "Unavailable"]:
            return "--"
        return normalize_time_text_for_speech(lap_time_to_speech(value, fallback=str(value)))

    def _delta_to_speech_text(self, value):
        if value in [None, "", "--", "Unknown", "Unavailable"]:
            return "unknown"
        return delta_to_speech(value)


    def _canonical_display_position(self, tel=None):
        candidates = []
        if isinstance(tel, dict):
            candidates.extend([
                tel.get("position"),
                tel.get("position_overall"),
            ])
        candidates.extend([
            self.raw_position,
            self.last_confirmed_position,
            self.pending_position,
        ])
        for cand in candidates:
            pos = self._safe_scalar_int(cand, 0)
            if pos > 0:
                return pos
        return 0

    def _canonical_current_lap_time(self, tel):
        raw_current = None
        if isinstance(tel, dict):
            raw_current = tel.get("current_lap_time")
        try:
            current_val = self._safe_scalar_float(raw_current, -1.0)
            if 0.0 <= current_val < 10000.0:
                return current_val
        except Exception:
            pass

        try:
            if (
                self.last_crossing_session_time is not None
                and tel.get("session_time") is not None
                and float(tel["session_time"]) >= float(self.last_crossing_session_time)
            ):
                derived_current = float(tel["session_time"]) - float(self.last_crossing_session_time)
                if 0.0 <= derived_current < 10000.0:
                    return derived_current
        except Exception:
            pass
        return None

    def _is_valid_lap_time_candidate(self, value):
        try:
            v = float(value)
            return 1.0 < v < 10000.0
        except Exception:
            return False

    def _derive_lap_time_from_buffer(self, lap_rows, crossing_session_time=None):
        try:
            rows = lap_rows if isinstance(lap_rows, list) else []
            if len(rows) < 2:
                return None

            start_time = None
            end_time = None
            for row in rows:
                try:
                    val = float(row.get("session_time"))
                    if start_time is None:
                        start_time = val
                    end_time = val
                except Exception:
                    continue

            if start_time is None:
                return None

            if crossing_session_time not in [None, ""]:
                try:
                    cross_val = float(crossing_session_time)
                    if cross_val >= start_time:
                        span = cross_val - start_time
                        if 1.0 < span < 10000.0:
                            return round(span, 3)
                except Exception:
                    pass

            if end_time is not None and end_time >= start_time:
                span = end_time - start_time
                if 1.0 < span < 10000.0:
                    return round(span, 3)
        except Exception:
            pass
        return None

    def _log_lap_timing_capture(self, tel, cached_lap, derived_lap_time, pre_cross_lap_time, buffer_lap_time):
        try:
            self.gui.log_message(
                "SYSTEM: Lap timing capture "
                f"(live_lap={self._safe_scalar_int(tel.get('lap', 0), 0)}, "
                f"lap_completed={self._safe_scalar_int(tel.get('lap_completed', 0), 0)}, "
                f"target_lap={self._safe_scalar_int(cached_lap, 0)}, "
                f"llt={self._format_time_value(tel.get('last_lap_time'))}, "
                f"curr={self._format_time_value(tel.get('current_lap_time'))}, "
                f"pre={self._format_time_value(pre_cross_lap_time)}, "
                f"derived={self._format_time_value(derived_lap_time)}, "
                f"buffer={self._format_time_value(buffer_lap_time)})",
                "#6666ff"
            )
        except Exception:
            pass

    def _choose_deferred_lap_time(self, deferred_info, current_llt, *, force_fallback=False):
        def _as_float(val):
            try:
                return float(val)
            except Exception:
                return 0.0

        current_llt = _as_float(current_llt)
        snapshot_llt = _as_float(deferred_info.get("llt_snapshot"))
        derived_time = _as_float(deferred_info.get("derived_time"))
        pre_cross_time = _as_float(deferred_info.get("pre_cross_time"))
        buffer_time = _as_float(deferred_info.get("buffer_time"))

        has_llt = self._is_valid_lap_time_candidate(current_llt)
        has_derived = self._is_valid_lap_time_candidate(derived_time)
        has_pre = self._is_valid_lap_time_candidate(pre_cross_time)
        has_buffer = self._is_valid_lap_time_candidate(buffer_time)

        llt_changed = has_llt and abs(current_llt - snapshot_llt) > 0.001
        llt_matches_pre = has_llt and has_pre and abs(current_llt - pre_cross_time) <= 0.12
        llt_matches_derived = has_llt and has_derived and abs(current_llt - derived_time) <= 0.18
        llt_matches_buffer = has_llt and has_buffer and abs(current_llt - buffer_time) <= 0.25
        pre_matches_derived = has_pre and has_derived and abs(pre_cross_time - derived_time) <= 0.18
        buffer_matches_derived = has_buffer and has_derived and abs(buffer_time - derived_time) <= 0.25
        buffer_matches_pre = has_buffer and has_pre and abs(buffer_time - pre_cross_time) <= 0.25

        # Primary truth: delayed LapLastLapTime. Use it once it has either changed
        # from the crossing snapshot or agrees with an independent lap estimate.
        if has_llt and (llt_changed or llt_matches_buffer or llt_matches_derived or llt_matches_pre):
            if llt_changed:
                return round(current_llt, 3), "delayed_llt"
            return round(current_llt, 3), "delayed_llt_confirmed"

        if not force_fallback:
            return 0.0, "waiting_for_llt"

        # Fallbacks only after the max settle window. These keep Valor alive if the
        # SDK never publishes LLT, but they are lower confidence than delayed LLT.
        if has_buffer:
            if buffer_matches_derived or buffer_matches_pre:
                return round(buffer_time, 3), "fallback_buffer"
            return round(buffer_time, 3), "fallback_buffer_only"

        if has_derived and pre_matches_derived:
            return round(derived_time, 3), "fallback_derived"
        if has_derived:
            return round(derived_time, 3), "fallback_derived_only"
        if has_pre:
            return round(pre_cross_time, 3), "fallback_pre_cross"
        if has_llt:
            return round(current_llt, 3), "fallback_llt_unchanged"

        return 0.0, "none"

    def _resolve_deferred_lap_analysis(self, tel, current_time):
        if self._deferred_lap_info is None:
            return

        dl = dict(self._deferred_lap_info)
        current_llt = self._safe_scalar_float(tel.get("last_lap_time", 0.0), 0.0)
        lap_completed_now = self._safe_scalar_int(tel.get("lap_completed", 0), 0)
        target_lap = self._safe_scalar_int(dl.get("lap", 0), 0)
        sim_lap = self._safe_scalar_int(dl.get("sim_lap", dl.get("iracing_completed_lap", target_lap)), target_lap)
        age = max(0.0, current_time - float(dl.get("wall_time", current_time) or current_time))

        min_wait = float(getattr(self, "lap_time_settle_min_sec", 1.5) or 1.5)
        target_wait = float(getattr(self, "lap_time_settle_target_sec", 2.0) or 2.0)
        max_wait = float(getattr(self, "lap_time_settle_max_sec", 3.0) or 3.0)

        # Do not finalize immediately at the line. LLT commonly settles about a beat
        # later, and finalizing early is what caused the wrong lap times.
        if age < min_wait:
            return

        has_llt = self._is_valid_lap_time_candidate(current_llt)
        llt_changed = False
        try:
            llt_changed = has_llt and abs(float(current_llt) - float(dl.get("llt_snapshot", 0.0) or 0.0)) > 0.001
        except Exception:
            llt_changed = False

        force_fallback = age >= max_wait

        # Between 1.5s and 2.0s, only finish early if LLT clearly changed.
        if age < target_wait and not llt_changed and not force_fallback:
            return

        final_time, source = self._choose_deferred_lap_time(dl, current_llt, force_fallback=force_fallback)
        if final_time <= 1.0 and not force_fallback:
            return

        self._deferred_lap_info = None

        # Resolve any lap we already captured at the line even if the checkered
        # flag/result latch has fired. iRacing can raise checkered at the same
        # moment the driver crosses, and blocking here causes the final qualifying
        # or race lap to be lost. New lap capture is still stopped by race_finished;
        # this only protects an already-deferred completed lap.
        if final_time > 1.0 and not self.out_lap_active and self.ai:
            try:
                self.gui.log_message(
                    "SYSTEM: Official lap time resolved "
                    f"(lap {target_lap}, sim_lap={sim_lap}, age={age:.2f}s, source={source}, "
                    f"lap_completed_now={lap_completed_now}, "
                    f"llt={self._format_time_value(current_llt)}, "
                    f"llt_snapshot={self._format_time_value(dl.get('llt_snapshot'))}, "
                    f"pre={self._format_time_value(dl.get('pre_cross_time'))}, "
                    f"derived={self._format_time_value(dl.get('derived_time'))}, "
                    f"buffer={self._format_time_value(dl.get('buffer_time'))}, "
                    f"chosen={self._format_time_value(final_time)})",
                    "#8888ff"
                )
            except Exception:
                pass

            self.trigger_lap_analysis(
                target_lap,
                final_time,
                self.traffic_grade,
                position=dl.get("position", 0),
                lap_data_override=dl.get("lap_data_snapshot"),
                incidents_override=dl.get("incidents_snapshot"),
                incident_markers_override=dl.get("incident_markers_snapshot"),
                lap_valid_override=dl.get("lap_valid_snapshot"),
                timing_source=source,
                sim_lap_num=sim_lap,
            )


    def _is_low_brake_corner(self, turn_data):
        if not turn_data:
            return False
        try:
            base_prof = turn_data.get("baseline_profile") or {}
            user_prof = turn_data.get("user") or {}
            base_peak = float(turn_data.get("baseline_max_brake_pct", 0.0) or 0.0)
            user_peak = float(turn_data.get("driver_max_brake_pct", 0.0) or 0.0)
            return bool(
                base_prof.get("low_brake_corner")
                or user_prof.get("low_brake_corner")
                or (base_peak <= 12.0 and user_peak <= 18.0)
            )
        except Exception:
            return False

    def _build_target_card_summary(self, turn_data):
        if not turn_data:
            return "Need one clean comparison lap"

        bits = self._corner_framework_bits(turn_data)
        problem = bits.get("problem") or ""
        fix = self._main_fix_call(turn_data)
        brake_call = bits.get("brake_call") or ""
        coaching_note = self._progression_coaching_note(turn_data, spoken=False)

        pieces = []
        if brake_call and bits.get("low_brake"):
            pieces.append(brake_call)
        if problem:
            pieces.append(problem)
        if coaching_note:
            pieces.append(coaching_note)
        if fix:
            pieces.append(fix[0].upper() + fix[1:] if len(fix) > 1 else fix.upper())

        if not pieces:
            return "Need one clean comparison lap"
        return ". ".join([p.strip().rstrip('.') for p in pieces if p]).strip() + "."

    def _parse_progression_packet_obj(self):
        try:
            packet = getattr(self, "progression_packet", None)
            if isinstance(packet, dict):
                return packet
            text = str(packet or "").strip()
            if not text or text in {"None", "null", "{}", "[]"}:
                return {}
            return json.loads(text)
        except Exception:
            return {}

    def _coaching_stage_label(self, value):
        key = str(value or "").strip().lower()
        mapping = {
            "hard_braking": "entry over-slowing",
            "early_entry": "entry timing",
            "late_entry": "late entry",
            "mid_corner": "mid-corner speed",
            "early_exit": "early exit",
            "late_exit": "exit timing",
            "weak_exit": "exit timing",
            "under_rotating": "rotation",
            "brake_early": "brake timing",
            "trail_brake_missing": "brake release",
            "trail_brake_held_too_long": "brake release",
        }
        return mapping.get(key, key.replace("_", " ").strip()) if key else ""

    def _progression_matching_weak_turn(self, turn_name, pkt=None):
        pkt = pkt or self._parse_progression_packet_obj()
        target = re.sub(r"\s+", " ", str(turn_name or "").strip().lower())
        if not target:
            return None
        for blob in list(pkt.get("weak_turns") or []):
            if not isinstance(blob, dict):
                continue
            cand = re.sub(r"\s+", " ", str(blob.get("turn") or "").strip().lower())
            if cand == target:
                return blob
        return None

    def _progression_coaching_note(self, turn_data, spoken=False):
        if not turn_data:
            return ""
        pkt = self._parse_progression_packet_obj()
        if int(pkt.get("combo_sessions") or 0) < 2:
            return ""
        turn_name = str(turn_data.get("turn_name") or "").strip()
        weak_turn = self._progression_matching_weak_turn(turn_name, pkt)
        if weak_turn:
            rc = self._coaching_stage_label(weak_turn.get("root_cause"))
            vv = self._coaching_stage_label(weak_turn.get("visible_loss"))
            if rc:
                return f"This has been a repeat {rc} issue here"
            if vv:
                return f"This has been a repeat {vv} loss here"
            return "This has been a repeat weak spot"

        top_root = str(pkt.get("top_recurring_root_cause") or "").strip().lower()
        root = str(turn_data.get("root_cause_stage") or "").strip().lower()
        if top_root and root and top_root == root:
            label = self._coaching_stage_label(root)
            if label:
                return f"This matches your recurring {label} pattern"

        top_visible = str(pkt.get("top_visible_loss") or "").strip().lower()
        visible = str(turn_data.get("visible_loss_stage") or "").strip().lower()
        if top_visible and visible and top_visible == visible:
            label = self._coaching_stage_label(visible)
            if label:
                return f"This matches your recurring {label} trend"

        return ""

    def _human_brake_call(self, turn_data):
        try:
            brake_peak = turn_data.get("baseline_max_brake_pct", turn_data.get("baseline_brake_peak_pct"))
            if brake_peak in [None, "", "--"]:
                brake_peak = turn_data.get("driver_max_brake_pct")
            brake_peak = float(brake_peak)
        except Exception:
            brake_peak = None

        low_brake = self._is_low_brake_corner(turn_data)
        if low_brake:
            if brake_peak is not None and brake_peak >= 4.0:
                return "Just a brush of brake there"
            return "No real brake there"

        if brake_peak is None:
            return ""
        if brake_peak <= 12.0:
            return "Light brake on entry"
        if brake_peak <= 35.0:
            return "Brake, then release it clean"
        if brake_peak <= 65.0:
            return "Firm brake on entry"
        return "Big brake zone"

    def _throttle_style_call(self, turn_data):
        low_brake = self._is_low_brake_corner(turn_data)
        try:
            throttle_phase = turn_data.get("baseline_throttle_phase")
            full_phase = turn_data.get("baseline_full_throttle_phase")
            if throttle_phase in [None, "", "--"]:
                return "Be tidy getting back to power"
            throttle_phase = float(throttle_phase)
            full_phase = float(full_phase) if full_phase not in [None, "", "--"] else None
        except Exception:
            return "Be tidy getting back to power"

        if low_brake:
            if throttle_phase <= 0.28:
                base = "Stay in maintenance throttle longer"
            elif throttle_phase <= 0.48:
                base = "Roll back to maintenance throttle through the middle"
            else:
                base = "Wait for rotation, then go back to power"
        else:
            if throttle_phase <= 0.30:
                base = "Go back to power early"
            elif throttle_phase <= 0.48:
                base = "Go back to power just after apex"
            elif throttle_phase <= 0.62:
                base = "Be patient to apex, then go back to power"
            else:
                base = "Wait for rotation, then go back to power"

        if full_phase is None:
            return base
        if full_phase <= 0.68:
            return f"{base} and commit early"
        if full_phase <= 0.84:
            return f"{base} and be fully committed by exit"
        return f"{base} and build to full throttle on exit"

    def _main_fix_call(self, turn_data):
        if not turn_data:
            return ""

        diag = str(turn_data.get("diagnosis") or "").strip().lower()
        exact = str(turn_data.get("technique_exact") or turn_data.get("technique") or "").strip()
        root = str(turn_data.get("root_cause_stage") or "").strip().lower()
        visible = str(turn_data.get("visible_loss_stage") or "").strip().lower()
        trail_state = str(turn_data.get("trail_brake_state") or "").strip().lower()
        low_brake = self._is_low_brake_corner(turn_data)

        if low_brake:
            if diag == "lift_too_early":
                return "stay in it longer before the lift"
            if diag == "lift_too_much":
                return "make the lift smaller and cleaner"
            if diag == "off_throttle_too_long":
                return "go back to maintenance throttle sooner"
            if diag in {"throttle_pickup_too_late", "throttle_late"}:
                return "go back to power sooner once it is pointed"
            if diag in {"full_throttle_late"}:
                return "commit to full throttle sooner"
            if diag in {"too_much_wheel_for_speed", "too_much_wheel"}:
                return "use less wheel and let it roll more"
            if diag == "over_slow_mid":
                return "carry more minimum speed through the middle"
            if diag == "under_rotating":
                return "finish the rotation before asking for power"
            if diag == "weak_exit":
                return "open the hands earlier and commit sooner"

        if "not enough" in trail_state or "releasing the brake too early" in trail_state:
            return "carry the brake a touch longer to the apex"
        if "too long" in trail_state or "holding the brake too long" in trail_state:
            return "bleed off the brake sooner so the car can release"

        if diag == "brake_early":
            return "brake a touch deeper"
        if diag == "brake_release_late":
            return "come off the brake a touch sooner"
        if diag == "trail_brake_missing":
            return "carry the brake a touch longer into entry"
        if diag == "trail_brake_held_too_long":
            return "bleed off the brake sooner through entry"
        if diag == "over_slow_mid":
            return "carry more minimum speed through the middle"
        if diag == "throttle_late" or diag == "throttle_pickup_too_late":
            return "go back to power sooner once it is pointed"
        if diag == "full_throttle_late":
            return "commit to full throttle sooner"
        if diag == "compromised_exit_from_entry":
            return "free the middle first so the exit can open"
        if diag == "weak_exit":
            return "open the hands earlier and commit sooner"
        if diag in {"too_much_wheel", "too_much_wheel_for_speed"}:
            return "use less wheel and free the car up"
        if diag == "under_rotating":
            return "finish the rotation before power"

        if root == "hard_braking":
            return "shorten the brake phase and keep more minimum speed"
        if root == "early_entry":
            return "release the brake into the nose and let it rotate"
        if root == "late_entry":
            return "slow it earlier and have it turned by apex"
        if root == "early_exit":
            return "get back to power sooner once it is pointed"
        if root == "late_exit":
            return "open the hands earlier and commit sooner"

        if visible == "mid_corner":
            return "carry more speed through the middle"
        if visible in {"early_exit", "late_exit"}:
            return "restart the exit sooner"

        if exact:
            clean = exact.strip().rstrip('.')
            replacements = {
                "pick up throttle": "go back to power",
                "pick the throttle up": "go back to power",
                "maintenance throttle": "maintenance throttle",
                "throttle sooner": "power sooner",
            }
            for old, new in replacements.items():
                clean = clean.replace(old, new)
            clean = clean[0].lower() + clean[1:] if len(clean) > 1 else clean.lower()
            return clean

        return "match the baseline timing"

    def _brake_timing_note(self, turn_data, spoken=False):
        if not turn_data:
            return ""

        feedback = str(turn_data.get("brake_timing_feedback") or "").strip()
        state = str(turn_data.get("brake_timing_state") or "").strip().lower()
        low_brake = self._is_low_brake_corner(turn_data)

        if low_brake:
            brake_call = self._human_brake_call(turn_data)
            return f"{brake_call}." if brake_call else ""

        if not feedback:
            if state == "early":
                feedback = "Brake timing is early."
            elif state == "late":
                feedback = "Brake timing is late."
            elif state == "right":
                feedback = "Brake timing is right."

        if not feedback:
            return ""

        if spoken:
            feedback = re.sub(
                r"This is basically a no-brake or brush-brake corner\.?",
                "This is basically a no-brake corner.",
                feedback,
                flags=re.IGNORECASE,
            )
        return feedback.strip()

    def _problem_label(self, turn_data):
        if not turn_data:
            return ""

        diag = str(turn_data.get("diagnosis") or "").strip().lower()
        root = str(turn_data.get("root_cause_stage") or "").strip().lower()
        visible = str(turn_data.get("visible_loss_stage") or "").strip().lower()
        trail_state = str(turn_data.get("trail_brake_state") or "").strip().lower()
        low_brake = self._is_low_brake_corner(turn_data)

        if low_brake:
            mapping = {
                "lift_too_early": "You're lifting too early",
                "lift_too_much": "You're taking too much speed out",
                "off_throttle_too_long": "You're out of throttle too long",
                "throttle_pickup_too_late": "Exit is starting too late",
                "throttle_late": "Exit is starting too late",
                "full_throttle_late": "You're waiting too long to commit on exit",
                "too_much_wheel_for_speed": "Too much wheel is slowing it down",
                "too_much_wheel": "Too much wheel is slowing it down",
                "over_slow_mid": "Mid-corner speed is costing you",
                "under_rotating": "The car is not finishing rotation",
                "weak_exit": "Exit is costing you",
            }
            if diag in mapping:
                return mapping[diag]

        mapping = {
            "brake_early": "You're over-slowing the entry",
            "brake_release_late": "You're staying on the brake too long",
            "trail_brake_missing": "You're coming off the brake too early",
            "trail_brake_held_too_long": "You're staying on the brake too long",
            "over_slow_mid": "Mid-corner speed is costing you",
            "throttle_late": "Exit is costing you",
            "throttle_pickup_too_late": "Exit is costing you",
            "full_throttle_late": "You're waiting too long to commit on exit",
            "compromised_exit_from_entry": "The middle is hurting the exit",
            "weak_exit": "Exit is costing you",
            "too_much_wheel": "Too much wheel is slowing it down",
            "too_much_wheel_for_speed": "Too much wheel is slowing it down",
            "under_rotating": "The car is not finishing rotation",
        }
        if diag in mapping:
            return mapping[diag]

        if "not enough" in trail_state or "releasing the brake too early" in trail_state:
            return "You're coming off the brake too early"
        if "too long" in trail_state or "holding the brake too long" in trail_state:
            return "You're staying on the brake too long"

        if root == "hard_braking":
            return "You're over-slowing the entry"
        if root == "early_entry":
            return "Entry is costing you"
        if root == "late_entry":
            return "The middle is not coming to you"
        if root == "early_exit":
            return "Exit is starting too late"
        if root == "late_exit":
            return "Exit is costing you"

        if visible == "mid_corner":
            return "Mid-corner speed is costing you"
        if visible in {"early_exit", "late_exit"}:
            return "Exit is costing you"

        return "This is the biggest loss on the lap"

    def _corner_framework_bits(self, turn_data):
        if not turn_data:
            return {}

        def _clean_num(val, digits=0):
            try:
                if val in [None, "", "--"]:
                    return None
                num = float(val)
                return int(round(num)) if digits == 0 else round(num, digits)
            except Exception:
                return None

        brake_peak = _clean_num(turn_data.get("baseline_max_brake_pct", turn_data.get("baseline_brake_peak_pct")))
        rec_gear = _clean_num(turn_data.get("recommended_gear"))
        min_speed = _clean_num(turn_data.get("baseline_min_speed", turn_data.get("baseline_min_speed_mph")))
        exact = str(turn_data.get("technique_exact") or turn_data.get("technique") or "").strip()
        synth = str(turn_data.get("technique_synthesis") or turn_data.get("stage_chain_summary") or "").strip()
        low_brake = self._is_low_brake_corner(turn_data)

        return {
            "brake_peak": brake_peak,
            "gear": rec_gear,
            "min_speed": min_speed,
            "exact": exact,
            "synth": synth,
            "low_brake": low_brake,
            "problem": self._problem_label(turn_data),
            "brake_call": self._human_brake_call(turn_data),
            "throttle_call": self._throttle_style_call(turn_data),
        }

    def _build_oval_fast_corner_call(self, turn_name, turn_data, include_problem=True, reminder=False):
        """Oval-only lap target phrasing.

        Uses the same analyzed turn result, but translates the radio line into
        oval language so the automated coaching loop does not sound like a road
        apex/brake-point coach when effective mode is Oval. Road mode never calls
        this helper.
        """
        if not turn_name or not turn_data:
            return ""
        name = str(turn_name or "that turn").strip()
        diag = str(turn_data.get("diagnosis") or "").strip().lower()
        root = str(turn_data.get("root_cause_stage") or "").strip().lower()
        visible = str(turn_data.get("visible_loss_stage") or "").strip().lower()
        issue = " ".join([diag, root, visible])

        if reminder:
            return f"{name}. Keep the wheel quiet through center and make exit speed the priority."

        loss = self._safe_scalar_float(turn_data.get("time_loss_seconds", 0.0), 0.0)
        header = f"{name}."
        if include_problem and loss >= 0.03:
            header = f"{name}, about {loss:.2f} seconds available."

        if any(k in issue for k in ("too_much_wheel", "wheel", "scrub", "center_scrub")):
            cue = "You're asking too much from the right front through center; take a little wheel out and let it roll."
        elif any(k in issue for k in ("throttle_late", "full_throttle_late", "weak_exit", "exit")):
            cue = "The exit is the money. Open your hands sooner so you can pick up throttle without binding the car."
        elif any(k in issue for k in ("over_slow_mid", "minimum", "mid", "center")):
            cue = "Protect center speed. Do not slow it more than the baseline needs; keep the platform calm."
        elif any(k in issue for k in ("entry_overdrive", "overdrive", "brake_late")):
            cue = "Entry is a little forced. Back the entry up just enough to keep the center free."
        elif any(k in issue for k in ("brake_early", "lift_too_early", "off_throttle_too_long")):
            cue = "You are giving up entry momentum. Stay committed a touch longer, then make one clean release."
        elif any(k in issue for k in ("trail", "brake_release")):
            cue = "Keep the release smooth. Do not trap the car on the nose through the middle."
        else:
            cue = "Main job: keep the car free through center, open the wheel early, and build the exit."

        coaching_note = ""
        try:
            coaching_note = self._progression_coaching_note(turn_data, spoken=True) if include_problem else ""
        except Exception:
            coaching_note = ""
        parts = [header, cue]
        if coaching_note:
            # Keep this after the oval cue; if the note contains road-ish text, the
            # primary instruction still stays oval-first and concise.
            parts.append(str(coaching_note).strip().rstrip('.') + ".")
        return re.sub(r"\s+", " ", " ".join(filter(None, parts))).strip()

    def _build_fast_corner_call(self, turn_name, turn_data, include_problem=True, reminder=False):
        if not turn_name or not turn_data:
            return ""

        bits = self._corner_framework_bits(turn_data)
        fix = self._main_fix_call(turn_data)
        throttle_call = bits.get("throttle_call") or ""

        if reminder:
            reminder_fix = fix or throttle_call or "Be tidy with it"
            reminder_fix = reminder_fix.strip().rstrip('.')
            return f"{turn_name}. {reminder_fix}."

        # Coaching-loop speech now uses the same polished turn-comparison format
        # as PTT "what am I doing wrong on Turn X" routes. This keeps the lap
        # target loop, driver-requested comparisons, and turn-specific coaching
        # all speaking the same brake/trail/gear/min-speed/throttle language.
        try:
            if self.ai and hasattr(self.ai, "build_polished_turn_answer"):
                prompt = f"what am I doing wrong on {turn_name}" if include_problem else f"how do I take {turn_name}"
                spoken = self.ai.build_polished_turn_answer(
                    prompt,
                    turn_name,
                    turn_data,
                    mode="personal" if include_problem else "baseline",
                    progression_packet=getattr(self, "progression_packet", None),
                    force_compare=bool(include_problem),
                )
                if spoken:
                    return re.sub(r"\s+", " ", str(spoken)).strip()
        except Exception:
            pass

        # Fallback preserves the previous short target call if the AI helper is unavailable.
        problem = bits.get("problem") or ""
        brake_call = bits.get("brake_call") or ""
        low_brake = bool(bits.get("low_brake"))
        spoken_parts = [f"{turn_name}."]
        if low_brake and brake_call:
            spoken_parts.append(brake_call.rstrip('.') + ".")
        if include_problem and problem:
            spoken_parts.append(problem.rstrip('.') + ".")
        coaching_note = self._progression_coaching_note(turn_data, spoken=True)
        if include_problem and coaching_note:
            spoken_parts.append(coaching_note.rstrip('.') + ".")
        primary_action = fix or throttle_call
        if primary_action:
            spoken_parts.append(primary_action.rstrip('.') + ".")
        elif brake_call and not low_brake:
            spoken_parts.append(brake_call.rstrip('.') + ".")
        return re.sub(r"\s+", " ", " ".join(spoken_parts)).strip()

    def _driver_requested_turn_analysis(self, text):
        t = str(text or "").lower()
        return any(p in t for p in [
            "what did i do wrong", "what am i doing wrong", "why am i slow", "why am i losing",
            "advice", "help with", "what should i do", "coach me", "compare", "baseline", "how do i fix",
            "tell me about", "make that turn faster",
        ])

    def _refresh_film_room_packet_from_current_replay(self):
        try:
            self.telemetry._sleep_and_refresh(0.18)
        except Exception:
            time.sleep(0.18)
        tel = self.telemetry.get_telemetry_snapshot()
        payload, current_replay_df, focused_turn, frame_row, replay_pct = self._build_film_room_payload(tel)
        with self.data_lock:
            self.last_film_room_payload = dict(payload or {})
            self.last_replay_df = current_replay_df.copy() if current_replay_df is not None else None
            self.last_focused_turn = dict(focused_turn) if focused_turn else None
            self.last_film_room_packet = self._build_current_frame_packet(current_replay_df, frame_row, focused_turn, payload)
        return self.last_film_room_packet or (payload if payload else None)

    def _nearest_row_by_pct(self, df, pct):
        if df is None or df.empty or "lap_dist_pct" not in df.columns:
            return None
        try:
            pct_series = df["lap_dist_pct"].astype(float)
            idx = min(
                pct_series.index,
                key=lambda i: abs(((float(pct_series.loc[i]) - float(pct) + 0.5) % 1.0) - 0.5),
            )
            return df.loc[idx]
        except Exception:
            return None

    def _turn_phase_label(self, turn_def, lap_pct):
        if not turn_def:
            return "this point"
        start = float(turn_def.get("start", 0.0))
        end = float(turn_def.get("end", start))
        span = (end - start) if end >= start else (1.0 - start + end)
        if span <= 1e-9:
            return "this point"
        dist = (float(lap_pct) - start) if float(lap_pct) >= start else (1.0 - start + float(lap_pct))
        phase = max(0.0, min(1.0, dist / span))
        if phase <= 0.33:
            return "entry"
        if phase <= 0.70:
            return "mid-corner"
        return "exit"

    def _active_audio_category(self):
        return str(getattr(self.audio, "current_audio_category", "") or "").strip().lower()

    def _log_tactical_audio_event(self, event_key, message, color="#666666", min_gap_sec=1.0):
        now = time.time()
        last = float(self._tactical_audio_debug_times.get(event_key, 0.0) or 0.0)
        if (now - last) < float(min_gap_sec):
            return
        self._tactical_audio_debug_times[event_key] = now
        try:
            self.gui.log_message(message, color)
        except Exception:
            pass

    def _tactical_cache_key(self, lane, text):
        clean = re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")
        return f"{lane}:{clean}" if clean else f"{lane}:empty"

    def _speak_tactical(
        self,
        text,
        *,
        lane="spotter",
        priority=1,
        max_age_sec=1.2,
        dedupe_key=None,
        min_gap_sec=0.0,
        interrupt_current=False,
        allow_over_coaching=False,
        allow_over_ptt=False,
        client=None,
    ):
        if not text:
            return False

        active_category = self._active_audio_category()
        active_audio = bool(getattr(self.audio, "is_speaking", False))
        lane_label = str(lane or "tactical")

        if active_audio and active_category == "ptt" and not allow_over_ptt:
            self._log_tactical_audio_event(
                f"block:{lane_label}:ptt:{text}",
                f"SYSTEM: Tactical {lane_label} held behind PTT: {text}",
                "#666666",
                min_gap_sec=0.8,
            )
            return False

        if active_audio and active_category == "coaching" and not allow_over_coaching:
            self._log_tactical_audio_event(
                f"block:{lane_label}:coaching:{text}",
                f"SYSTEM: Tactical {lane_label} held behind coaching: {text}",
                "#666666",
                min_gap_sec=0.8,
            )
            return False

        category = "flag" if lane_label == "flag" else lane_label
        cache_key = self._tactical_cache_key(lane_label, text)
        self.audio.speak(
            text,
            client if client is not None else (self.ai.client if self.ai else None),
            priority=priority,
            max_age_sec=max_age_sec,
            dedupe_key=dedupe_key,
            min_gap_sec=min_gap_sec,
            interrupt_current=bool(interrupt_current),
            chunk_for_latency=False,
            category=category,
            cache_key=cache_key,
        )
        return True

    def _speak_spotter(self, text, max_age_sec=1.2, dedupe_key=None, min_gap_sec=0.0):
        return self._speak_tactical(
            text,
            lane="spotter",
            priority=1,
            max_age_sec=max_age_sec,
            dedupe_key=dedupe_key,
            min_gap_sec=min_gap_sec,
            interrupt_current=False,
            allow_over_coaching=False,
            allow_over_ptt=False,
        )


    def _refresh_progression_packet(self, reason="refresh"):
        try:
            raw_packet = self.driver_model.build_packet(
                combo_key=self.current_combo_key,
                track_key=self.current_track_key,
                track_name=self.human_track_name,
            )
            packet = self._parse_packet_json(raw_packet)
            store_path = self._progression_store_path()
            store_exists = os.path.exists(store_path)
            preview = self._build_live_progression_preview()

            packet["progression_store_path"] = store_path
            packet["progression_store_exists"] = bool(store_exists)
            packet["progression_session_finalized"] = bool(self.progression_session_finalized)

            if preview:
                packet["session_preview"] = preview
                packet["session_preview_ready"] = True
                packet["session_preview_lap_count"] = int(preview.get("lap_count", 0) or 0)
                packet["session_preview_valid_lap_count"] = int(preview.get("valid_lap_count", 0) or 0)
                # UI fallback: before the first stored session exists, make the
                # progression strip show that Valor is reading the current run
                # instead of looking dead/empty.
                if int(packet.get("combo_sessions") or 0) <= 0:
                    packet.setdefault("mastery", min(28, 10 + int(preview.get("valid_lap_count", 0) or 0) * 4))
                    packet.setdefault("consistency_score", 45 if int(preview.get("valid_lap_count", 0) or 0) >= 1 else 0)
                    packet.setdefault("cleanliness_score", 70)
                    packet.setdefault("braking_discipline", 55)
                    packet.setdefault("exit_execution", 55)
                    packet.setdefault("mid_corner_speed", 55)
                    packet.setdefault("pace_trend", "Live Preview")
                    packet.setdefault("strongest_area", "Building")
                    packet.setdefault("weakest_area", "Need Stored Sessions")
            else:
                packet["session_preview_ready"] = False

            combo_sessions = int(packet.get("combo_sessions") or 0)
            if preview and combo_sessions <= 0:
                if not packet.get("top_recurring_root_cause") and preview.get("top_root_cause"):
                    packet["top_recurring_root_cause"] = preview.get("top_root_cause")
                if not packet.get("top_visible_loss") and preview.get("top_visible_loss"):
                    packet["top_visible_loss"] = preview.get("top_visible_loss")
                if not list(packet.get("weak_turns") or []):
                    packet["weak_turns"] = list(preview.get("weak_turns") or [])
                if not str(packet.get("coaching_emphasis") or "").strip() and preview.get("coaching_emphasis"):
                    packet["coaching_emphasis"] = preview.get("coaching_emphasis")
                next_focus_text = str(packet.get("next_focus") or "").strip().lower()
                if not next_focus_text or "build a driver model" in next_focus_text:
                    packet["next_focus"] = preview.get("next_focus") or packet.get("next_focus")
                packet["memory_scope"] = "session_preview"
            else:
                packet["memory_scope"] = "persistent_combo" if combo_sessions > 0 else "empty_store"

            self.progression_packet = json.dumps(packet, default=str)
            try:
                updater = getattr(self.gui, "update_progression_ui", None)
                if callable(updater):
                    updater(packet)
            except Exception:
                pass
        except Exception:
            self.progression_packet = "No verified progression packet available."

    def _refresh_weekend_engineer_packet(self, reason="refresh"):
        try:
            focus = None
            try:
                focus = self.gui.target_turn_var.get() if hasattr(self.gui, 'target_turn_var') else None
            except Exception:
                focus = None
            raw_packet = WeekendEngineerSummaryBuilder.build_packet(
                track_name=self.human_track_name,
                combo_key=self.current_combo_key,
                session_type=self.session_type,
                lap_memory=self._progression_lap_pool_for_current_combo(include_archive=True),
                progression_packet=self.progression_packet,
                current_focus=focus,
                incidents_total=len(self.player_incident_memory or []),
                event_journal_packet=self._event_journal_packet(limit=12, include_events=False),
            )
            packet = self._parse_packet_json(raw_packet)
            progression = self._parse_packet_json(self.progression_packet)
            packet["progression_memory_scope"] = progression.get("memory_scope")
            packet["progression_combo_sessions"] = int(progression.get("combo_sessions") or 0)
            packet["progression_session_preview_ready"] = bool(progression.get("session_preview_ready", False))
            packet["weekend_packet_reason"] = str(reason or "refresh")
            self.weekend_engineer_packet = json.dumps(packet, default=str)
        except Exception:
            self.weekend_engineer_packet = "No verified weekend engineer packet available."

    def _progression_context_for_key(self, ctx=None):
        """Best available iRacing identity for progression/session memory.

        Live-facing track fields are intentionally blanked during transition
        standby, so progression keys must prefer the private finalize context
        and last-known live signature when available.
        """
        for candidate in (
            ctx,
            getattr(self, "_progression_finalize_context", None),
            getattr(self, "_last_known_live_context", None),
            getattr(self, "_last_seen_session_signature", None),
        ):
            if isinstance(candidate, dict) and candidate:
                return dict(candidate)
        return {}

    def _progression_event_identity(self, ctx=None):
        """Return stable iRacing event identity fields for memory bookkeeping."""
        ctx = self._progression_context_for_key(ctx)
        out = {}
        for key in ("subsession_id", "session_id", "season_id", "race_week", "track_id", "car_path"):
            try:
                value = self._session_sig_text(ctx.get(key), "")
            except Exception:
                value = str(ctx.get(key) or "") if isinstance(ctx, dict) else ""
            if self._sig_has_value(value):
                out[key] = value
        return out

    def _progression_event_prefix(self, ctx=None):
        ident = self._progression_event_identity(ctx)
        parts = []
        labels = (
            ("subsession_id", "sub"),
            ("session_id", "event"),
            ("season_id", "season"),
            ("race_week", "week"),
            ("track_id", "trackid"),
            ("car_path", "car"),
        )
        for key, label in labels:
            value = ident.get(key)
            if value:
                parts.append(f"{label}:{value}")
        return "|".join(parts)

    def _progression_session_key(self, session_num=None, session_type=None, combo_key=None, track_key=None, ctx=None):
        """Stable identity for one iRacing session at one combo.

        The old key used combo/track/session type/session number only. That made
        two separate Practice sessions at the same combo both look like
        ``practice|session:0`` and could duplicate-skip the second save. Include
        iRacing SubSessionID/SessionID when available, with the old key retained
        as the fallback for SDKs that do not provide event IDs.
        """
        ctx = self._progression_context_for_key(ctx)
        try:
            sn = self._safe_scalar_int(self.last_session_num if session_num is None else session_num, -1)
        except Exception:
            sn = -1
        st = str(self.session_type if session_type is None else session_type or "Unknown").strip() or "Unknown"
        ck = str(self.current_combo_key if combo_key is None else combo_key or "unknown").strip() or "unknown"
        tk = str(getattr(self, "current_track_key", "unknown") if track_key is None else track_key or "unknown").strip() or "unknown"

        # If live-facing fields are temporarily blank but ctx is valid, recover
        # combo/track from ctx so session finalization never lands as unknown.
        if ck.lower() in {"", "unknown", "none", "unavailable"} and isinstance(ctx, dict):
            ck = str(ctx.get("combo_key") or ck or "unknown").strip() or "unknown"
        if tk.lower() in {"", "unknown", "none", "unavailable"} and isinstance(ctx, dict):
            tk = str(ctx.get("track_key") or tk or "unknown").strip() or "unknown"

        base = f"{ck}|{tk}|{st.lower()}|session:{sn}"
        prefix = self._progression_event_prefix(ctx)
        return f"{prefix}|{base}" if prefix else base

    def _progression_combo_ready(self):
        ck = str(getattr(self, "current_combo_key", "") or "").strip().lower()
        tk = str(getattr(self, "current_track_key", "") or "").strip().lower()
        if ck in {"", "unknown", "none", "unavailable"}:
            return False
        if tk in {"", "unknown", "none", "unavailable"}:
            return False
        return True

    def _progression_lap_matches_current_combo(self, lap, *, strict_session=False):
        if not isinstance(lap, dict):
            return False
        ck = str(getattr(self, "current_combo_key", "") or "").strip().lower()
        tk = str(getattr(self, "current_track_key", "") or "").strip().lower()
        bad = {"", "unknown", "none", "unavailable", "waiting", "--"}
        lap_ck = str(lap.get("combo_key") or "").strip().lower()
        lap_tk = str(lap.get("track_key") or "").strip().lower()
        if ck not in bad and lap_ck and lap_ck not in bad and lap_ck != ck:
            return False
        if tk not in bad and lap_tk and lap_tk not in bad and lap_tk != tk:
            return False
        if strict_session:
            try:
                session_num = self._safe_scalar_int(getattr(self, "last_session_num", -1), -1)
                lap_sn = self._safe_scalar_int(lap.get("session_num", session_num), session_num)
                if session_num not in [-1, None] and lap_sn not in [-1, session_num]:
                    return False
            except Exception:
                pass
            session_type = str(getattr(self, "session_type", "") or "").strip().lower()
            lap_st = str(lap.get("session_type", self.session_type) or "").strip().lower()
            if session_type and lap_st and lap_st != session_type:
                return False
        return True

    def _progression_lap_pool_for_current_combo(self, *, include_archive=True, strict_session=False):
        try:
            pool = list(self._lap_memory_pool()) if include_archive else list(getattr(self, "lap_memory", []) or [])
        except Exception:
            pool = list(getattr(self, "lap_memory", []) or [])
        return [lap for lap in pool if self._progression_lap_matches_current_combo(lap, strict_session=strict_session)]

    def _progression_laps_for_finalize(self):
        """Return only current-session lap records suitable for persistent memory."""
        laps = []
        try:
            session_num = self._safe_scalar_int(getattr(self, "last_session_num", -1), -1)
        except Exception:
            session_num = -1
        session_type = str(getattr(self, "session_type", "") or "").strip().lower()
        for lap in list(getattr(self, "lap_memory", []) or []):
            if not isinstance(lap, dict):
                continue
            # Keep current active session clean. If older records somehow remain,
            # do not let them bleed into the saved summary.
            if not self._progression_lap_matches_current_combo(lap, strict_session=False):
                continue
            lap_sn = self._safe_scalar_int(lap.get("session_num", session_num), session_num)
            lap_st = str(lap.get("session_type", self.session_type) or "").strip().lower()
            if session_num not in [-1, None] and lap_sn not in [-1, session_num]:
                continue
            if session_type and lap_st and lap_st != session_type:
                continue
            if self._safe_scalar_float(lap.get("lap_time_seconds", 0.0), 0.0) <= 0.0:
                continue
            laps.append(lap)
        return laps

    def _set_current_session_identity(self, session_num=None, session_type=None):
        try:
            self.current_session_identity_key = self._progression_session_key(
                session_num=self.last_session_num if session_num is None else session_num,
                session_type=self.session_type if session_type is None else session_type,
                combo_key=self.current_combo_key,
            )
        except Exception:
            self.current_session_identity_key = None
        return self.current_session_identity_key

    def _finalize_progression_session(self, reason="session_end"):
        """Commit the current iRacing session into valor_progression.json.

        A Valor memory session is an iRacing state/run boundary, not only a full
        long race. Practice -> Qualify -> Race, checkered, stop, combo drift, and
        hard session reset can all finalize the current run as long as at least
        one analyzed lap exists.
        """
        try:
            self._ensure_progression_store_ready(reason=f"pre_finalize:{reason}")

            session_key = self._progression_session_key()
            if session_key in getattr(self, "_finalized_progression_session_keys", set()):
                self.progression_session_finalized = True
                self._refresh_progression_packet(reason=f"duplicate_skip:{reason}")
                self._refresh_weekend_engineer_packet(reason=f"duplicate_skip:{reason}")
                return None

            if self.progression_session_finalized:
                self._refresh_progression_packet(reason=f"already_finalized:{reason}")
                self._refresh_weekend_engineer_packet(reason=f"already_finalized:{reason}")
                return None

            if not self._progression_combo_ready():
                try:
                    self.gui.log_message(
                        f"SYSTEM: Progression finalize skipped [{reason}] -> combo not ready ({self.current_combo_key}/{self.current_track_key}).",
                        "#8899ff",
                    )
                except Exception:
                    pass
                self._refresh_progression_packet(reason=f"combo_not_ready:{reason}")
                self._refresh_weekend_engineer_packet(reason=f"combo_not_ready:{reason}")
                return None

            laps = self._progression_laps_for_finalize()
            if not laps:
                try:
                    self.gui.log_message(f"SYSTEM: Progression finalize skipped [{reason}] -> no analyzed laps yet.", "#8899ff")
                except Exception:
                    pass
                self._refresh_progression_packet(reason=f"no_laps:{reason}")
                self._refresh_weekend_engineer_packet(reason=f"no_laps:{reason}")
                return None

            focus = None
            try:
                focus = self.gui.target_turn_var.get() if hasattr(self.gui, "target_turn_var") else None
            except Exception:
                focus = None

            progression_ctx = self._progression_context_for_key()
            session_uid = self._progression_session_key(ctx=progression_ctx)
            event_identity = self._progression_event_identity(progression_ctx)
            summary = self.driver_model.ingest_session(
                combo_key=self.current_combo_key,
                track_key=self.current_track_key,
                track_name=self.human_track_name,
                session_type=self.session_type,
                lap_memory=laps,
                current_focus=focus,
                incidents_total=len(self.player_incident_memory or []),
                session_uid=session_uid,
                event_identity=event_identity,
                event_summary=self._event_journal_packet(limit=20, include_events=False),
            )

            if summary and summary.get("combo_key"):
                self.progression_session_finalized = True
                self._finalized_progression_session_keys.add(session_key)
                self.current_session_identity_key = session_key
            else:
                self.progression_session_finalized = False

            store_path = self._progression_store_path()
            if self.progression_session_finalized and not os.path.exists(store_path):
                try:
                    self.driver_model.save()
                except Exception:
                    pass

            self._refresh_progression_packet(reason=f"finalized:{reason}")
            self._refresh_weekend_engineer_packet(reason=f"finalized:{reason}")

            if summary and summary.get("combo_key"):
                best = summary.get("best_lap_seconds")
                best_txt = self._format_time_value(best) if best else "--"
                persisted = os.path.exists(store_path)
                session_type = str(summary.get("session_type") or self.session_type or "Unknown")
                lap_count = int(summary.get("lap_count") or len(laps) or 0)
                valid_count = int(summary.get("valid_lap_count") or lap_count or 0)
                weak = summary.get("weak_turn") or {}
                self.gui.log_message(
                    f"SYSTEM: Progression updated [{reason}] | {session_type} | laps={lap_count} valid={valid_count} | combo={summary.get('combo_key')} | best={best_txt} | root={summary.get('top_root_cause')} | weak_turn={weak.get('turn', '--')} | persisted={'YES' if persisted else 'NO'}",
                    "#8899ff",
                )
            return summary
        except Exception as e:
            try:
                self.gui.log_message(f"SYSTEM: Progression finalize failed: {e}", "#ffaa00")
            except Exception:
                pass
            return None


    def _finalize_progression_session_with_context(self, ctx=None, reason="session_end"):
        """Finalize lap progression using the last valid private combo context.

        Transition standby intentionally blanks live-facing track/combo fields so
        stale UI/copy-key data cannot leak through. If lap_memory is finalized
        after that blanking, the normal progression finalizer can see
        unknown/unknown and skip the session. This helper temporarily restores
        the private last-known context only for the existing finalization path,
        then restores the visible live fields exactly as they were.
        """
        try:
            ctx = dict(ctx or getattr(self, "_last_known_live_context", None) or {})
        except Exception:
            ctx = {}

        if not self._signature_has_live_combo(ctx):
            return self._finalize_progression_session(reason=reason)

        saved = {
            "current_track_key": getattr(self, "current_track_key", "unknown"),
            "current_combo_key": getattr(self, "current_combo_key", "unknown"),
            "human_track_name": getattr(self, "human_track_name", "the track"),
            "current_car_name": getattr(self, "current_car_name", "--"),
            "session_type": getattr(self, "session_type", "Practice"),
            "last_session_num": getattr(self, "last_session_num", -1),
            "session_context_ready": getattr(self, "session_context_ready", False),
            "current_session_identity_key": getattr(self, "current_session_identity_key", None),
        }

        try:
            self.current_track_key = str(ctx.get("track_key") or saved["current_track_key"] or "unknown")
            self.current_combo_key = str(ctx.get("combo_key") or saved["current_combo_key"] or "unknown")
            self.human_track_name = str(ctx.get("human_track_name") or saved["human_track_name"] or "the track")
            self.current_car_name = str(ctx.get("car_name") or saved["current_car_name"] or "--")
            self.session_type = str(ctx.get("session_type") or saved["session_type"] or "Practice")
            self.last_session_num = self._safe_scalar_int(ctx.get("session_num", saved["last_session_num"]), saved["last_session_num"])
            self.session_context_ready = True
            prior_finalize_ctx = getattr(self, "_progression_finalize_context", None)
            self._progression_finalize_context = dict(ctx or {})
            try:
                self._set_current_session_identity(session_num=self.last_session_num, session_type=self.session_type)
            except Exception:
                pass
            return self._finalize_progression_session(reason=reason)
        finally:
            self._progression_finalize_context = prior_finalize_ctx if 'prior_finalize_ctx' in locals() else None
            self.current_track_key = saved["current_track_key"]
            self.current_combo_key = saved["current_combo_key"]
            self.human_track_name = saved["human_track_name"]
            self.current_car_name = saved["current_car_name"]
            self.session_type = saved["session_type"]
            self.last_session_num = saved["last_session_num"]
            self.session_context_ready = saved["session_context_ready"]
            self.current_session_identity_key = saved["current_session_identity_key"]

    def load_registries(self):
        pairs = [
            (Config.DRIVER_PROFILE_FILE, 'driver_profile', {}),
            (Config.BASELINE_REGISTRY_FILE, 'baselines', {}),
            (Config.CORNER_MAP_FILE, 'corner_maps', {}),
            (Config.TURN_PROFILE_FILE, 'turn_profiles', {}),
            (Config.COMBO_META_FILE, 'combo_meta', {}),
            ("valor_track_geometry.json", 'track_geometries', {}),
        ]
        for file_path, attr_name, default_value in pairs:
            try:
                payload, resolved_path, found = self._load_json_resource(file_path, default_value)
                setattr(self, attr_name, payload if payload is not None else default_value.copy())
                try:
                    self.registry_file_status[str(file_path)] = {
                        "found": bool(found),
                        "path": str(resolved_path or ""),
                        "attr": str(attr_name),
                    }
                except Exception:
                    pass
                if found:
                    self.gui.log_message(f"SYSTEM: Loaded {file_path} -> {resolved_path}", "#33ff99")
                else:
                    self.gui.log_message(f"SYSTEM: Missing resource {file_path}", "#ffaa00")
            except Exception as e:
                setattr(self, attr_name, default_value.copy())
                try:
                    self.registry_file_status[str(file_path)] = {
                        "found": False,
                        "path": "",
                        "attr": str(attr_name),
                        "error": f"{type(e).__name__} {e}",
                    }
                except Exception:
                    pass
                self.gui.log_message(f"SYSTEM: Failed to load {file_path}: {e}", "#ffaa00")

    def perform_hard_session_reset(self, session_num, session_type):
        with self.data_lock:
            if getattr(self, "lap_memory", None):
                ctx = getattr(self, "_last_known_live_context", None)
                self._finalize_progression_session_with_context(ctx, reason="session_reset")
            # Hard resets mean a new track/car/combo or unreliable live identity.
            # Do not keep archived laps for live preview/weekend packets; the
            # persistent progression save above is the correct long-term memory.
            self.session_lap_archive = []
            try:
                if getattr(self, "audio", None):
                    self.audio.interrupt(flush_queue=True)
            except Exception:
                pass
            self.session_context_ready = False
            self.out_lap_active = False
            self.skip_next_lap_analysis = False
            self.reset_pending = False
            self.out_lap_start_completed_laps = None
            self.analysis_lap_number_offset = 0
            self.session_type = session_type
            self.last_session_num = session_num
            self._set_current_session_identity(session_num=session_num, session_type=session_type)
            self.last_lap_num = -1
            self.last_lap_completed_count = -1
            self.last_lap_dist_pct = 0.0
            self.lap_memory = []
            if self.ai: self.ai.session_history = []
            self.current_lap_data = []
            self.last_turn_analysis = {}
            self.last_live_turn_feedback = None
            self.live_focus_checkpoint_fired = False
            self.live_focus_lap_number = -1
            self.live_focus_turn_name = None
            self.school_focus = None
            self.lap_triggers = {}
            self.lap_incident_events = []
            self.current_lap_incident_markers = []
            self.lap_is_valid = True
            self.traffic_grade = "Clear"
            self.last_incident_count = 0
            self.last_flags = 0
            self.last_f2_time = -1.0
            self.last_b2_time = -1.0
            self.car_ahead_name = "Clear"
            self.car_behind_name = "Clear"
            self.car_ahead_class = "Unknown"
            self.car_behind_class = "Unknown"
            self.gap_trend_ahead = "Unknown"
            self.gap_trend_behind = "Unknown"
            self.gap_delta_ahead_last_lap = 0.0
            self.gap_delta_behind_last_lap = 0.0
            self.last_ahead_context = {}
            self.last_behind_context = {}
            self.player_class_label = "Unknown"
            self.prev_lap_f2_time = -1.0
            self.prev_lap_b2_time = -1.0
            self.last_pit_exit_time = 0.0
            self.was_on_pit_road = False if "race" in str(session_type or "").lower() else True
            self.last_speed = 0.0
            self.raw_position = 0
            self.last_confirmed_position = 0
            self.current_track_key = "unknown"
            self.current_combo_key = "unknown"
            self.current_car_name = "--"
            self.human_track_name = "the track"
            self.optimal_lap_time_str = "Unavailable"
            self.driver_classes.clear()
            self.current_weather_summary = ""
            self.last_film_room_payload = {}
            self.last_replay_df = None
            self.last_focused_turn = None
            self.last_film_room_packet = None
            self.last_film_room_target_car_idx = None
            self._last_film_room_build_key = None
            self.current_lap_incident_markers = []
            self.player_incident_memory = []
            self.last_crossing_session_time = None
            self.manual_live_screen_override = False
            self.checkered_seen_lap_pct = 0.0
            self._deferred_lap_info = None
            self._last_film_room_refresh = 0.0
            self._last_film_room_build_key = None
            self._last_replay_pct = None
            self._last_current_lap_time = None
            self._last_current_lap_session_time = None
            self.out_lap_start_lap = None
            self.out_lap_start_completed_laps = None
            self.analysis_lap_number_offset = 0
            self.session_start_position = None
            self.checkered_seen = False
            self.checkered_seen_time = 0.0
            self.checkered_reference_lap = -1
            self.awaiting_player_finish_call = False
            self.finish_announcement_done = False
            self.finish_crossing_seen_after_checkered = False
            self.pre_race_formation_called = False
            self.pre_race_grid_ready_called = False
            self.green_seen = False
            self.pit_strategy_snapshot = {}
            self.last_fuel_level = None
            self.current_stint_start_lap = None
            self.current_stint_start_fuel = None
            self.fuel_per_lap_avg = 0.0
            self.estimated_tire_age_laps = 0
            self.race_finished = False
            self.review_requires_fresh_lap = False
            self.review_reference_lap = -1
            self.prev_film_room_state = False
            self.pre_race_rundown_called = False
            self.last_target_turn_name = None
            self.same_target_turn_count = 0
            self.progression_session_finalized = False
            self.baseline_fact_sheet = "No verified baseline data loaded."
            self.track_knowledge_packet = "No verified track knowledge packet available."
            self.progression_packet = "No verified progression packet available."
            self.weekend_engineer_packet = "No verified weekend engineer packet available."
            self.analyzer.set_context(None, [], Config.DEFAULT_TRACK_LENGTH_M)
            self.in_film_room_state = False
            try:
                if getattr(self, "radio_flavor", None) is not None:
                    self.radio_flavor.reset_for_new_session(reason="hard_session_reset")
                self._flavor_event_state = {}
                self._last_race_result_for_film = None
            except Exception:
                pass
        self.gui.set_app_mode("live")
        self.gui.set_live_keys(self.current_track_key, self.current_combo_key)
        self.gui.update_target_ui(None)
        self.gui.update_track_session({"track_name": "--", "car_name": "--", "session_name": session_type, "baseline": "Missing", "target_pace": "--"})
        self.gui.log_message(f"SYSTEM: Hard Session Reset -> {session_type.upper()} MODE", "#33ff99")

    def _resolve_session_type_from_num(self, session_num, fallback="Practice"):
        try:
            session_info = self.telemetry.safe_get('SessionInfo', {}) or {}
            sessions = session_info.get('Sessions', []) if isinstance(session_info, dict) else []
            sn = self._safe_scalar_int(session_num, -1)
            if sessions and 0 <= sn < len(sessions):
                return str(sessions[sn].get('SessionType', fallback) or fallback)
        except Exception:
            pass
        return str(fallback or "Practice")

    def _lifecycle_log(self, key, message, color="#ffaa00", min_gap_sec=5.0):
        now = time.time()
        try:
            last = float((getattr(self, "_last_lifecycle_log_times", {}) or {}).get(key, 0.0) or 0.0)
        except Exception:
            last = 0.0
        if now - last < float(min_gap_sec or 0.0):
            return
        try:
            self._last_lifecycle_log_times[key] = now
        except Exception:
            self._last_lifecycle_log_times = {key: now}
        try:
            self.gui.log_message(message, color)
        except Exception:
            pass

    def _session_transition_debug_path(self):
        try:
            name = str(getattr(Config, "SESSION_TRANSITION_DEBUG_FILE", "valor_session_transition_debug.jsonl") or "valor_session_transition_debug.jsonl")
            return Config.runtime_path(name)
        except Exception:
            return os.path.abspath("valor_session_transition_debug.jsonl")

    def _session_transition_debug(self, event, **payload):
        if not bool(getattr(Config, "SESSION_TRANSITION_DEBUG_ENABLED", True)):
            return
        try:
            row = {
                "ts": round(time.time(), 3),
                "event": str(event or "transition"),
                "connection_state": str(getattr(self, "connection_state", "") or ""),
                "session_context_ready": bool(getattr(self, "session_context_ready", False)),
                "last_seen": self._session_signature_key(getattr(self, "_last_seen_session_signature", None)),
                "last_known": self._session_signature_key(getattr(self, "_last_known_live_context", None)),
                "pending": str(getattr(self, "_pending_reconnect_signature_key", "") or ""),
            }
            try:
                status_fn = getattr(getattr(self, "telemetry", None), "sdk_transition_status", None)
                if callable(status_fn):
                    row["sdk"] = status_fn()
            except Exception:
                pass
            for k, v in (payload or {}).items():
                try:
                    json.dumps(v)
                    row[str(k)] = v
                except Exception:
                    row[str(k)] = str(v)
            path = self._session_transition_debug_path()
            folder = os.path.dirname(os.path.abspath(path))
            if folder:
                os.makedirs(folder, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, sort_keys=True) + "\n")
        except Exception:
            pass

    def _telemetry_sdk_status(self):
        try:
            fn = getattr(getattr(self, "telemetry", None), "sdk_transition_status", None)
            return fn() if callable(fn) else {}
        except Exception:
            return {}

    def _maybe_rebuild_sdk_after_varbuf_stall(self, *, reason="varbuf_transition"):
        status = self._telemetry_sdk_status()
        try:
            count = int(status.get("varbuf_error_count") or 0)
        except Exception:
            count = 0
        if count <= 0:
            return False
        now = time.time()
        started = float(getattr(self, "_transition_started_at", 0.0) or now)
        transition_age = max(0.0, now - started)
        rebuild_after = max(0.5, float(getattr(Config, "IRACING_VARBUF_REBUILD_AFTER_SEC", 2.5) or 2.5))
        if transition_age < rebuild_after:
            return False
        min_gap = max(1.0, float(getattr(Config, "IRACING_VARBUF_REBUILD_MIN_GAP_SEC", 4.0) or 4.0))
        last_age = status.get("last_sdk_rebuild_age_sec")
        if last_age is not None:
            try:
                if float(last_age) < min_gap:
                    return False
            except Exception:
                pass
        try:
            rebuild_fn = getattr(getattr(self, "telemetry", None), "request_sdk_rebuild", None)
            if not callable(rebuild_fn):
                return False
            self._session_transition_debug("main_owned_sdk_rebuild_start", reason=reason, transition_age=round(transition_age, 3), sdk=status)
            ok = bool(rebuild_fn(reason=reason))
            self._session_transition_debug("main_owned_sdk_rebuild_done", ok=ok, reason=reason)
            if ok:
                self._clear_reconnect_stability()
            return ok
        except Exception as e:
            self._session_transition_debug("main_owned_sdk_rebuild_error", reason=reason, error=f"{type(e).__name__}: {e}")
            return False

    def _signature_has_live_combo(self, sig):
        if not isinstance(sig, dict):
            return False
        track_key = str(sig.get("track_key") or "").strip().lower()
        combo_key = str(sig.get("combo_key") or "").strip().lower()
        return bool(track_key and combo_key and track_key not in {"unknown", "waiting", "--"} and combo_key not in {"unknown", "waiting", "--"})

    def _capture_last_known_live_context(self, sig=None, reason=""):
        """Remember the last valid combo privately before live-facing state is blanked."""
        try:
            sig = dict(sig or self._build_live_session_signature({}) or {})
        except Exception:
            sig = dict(sig or {}) if isinstance(sig, dict) else {}
        if not self._signature_has_live_combo(sig):
            try:
                if self._signature_has_live_combo(getattr(self, "_last_seen_session_signature", None)):
                    sig = dict(self._last_seen_session_signature or {})
            except Exception:
                pass
        if not self._signature_has_live_combo(sig):
            return None
        ctx = dict(sig)
        try:
            ctx["human_track_name"] = str(sig.get("human_track_name") or getattr(self, "human_track_name", "") or "")
            ctx["car_name"] = str(sig.get("car_name") or getattr(self, "current_car_name", "") or "")
            ctx["session_type"] = str(sig.get("session_type") or getattr(self, "session_type", "Practice") or "Practice")
            ctx["session_num"] = self._safe_scalar_int(sig.get("session_num", getattr(self, "last_session_num", -1)), -1)
            ctx["captured_at"] = time.time()
            ctx["reason"] = str(reason or "")
            self._last_known_live_context = ctx
            return ctx
        except Exception:
            return None

    def _clear_reconnect_stability(self):
        self._pending_reconnect_signature = None
        self._pending_reconnect_signature_key = ""
        self._pending_reconnect_first_seen_at = 0.0
        self._pending_reconnect_poll_count = 0

    def _reconnect_signature_is_stable(self, sig):
        """Require a few matching polls before trusting a reappearing SDK identity."""
        now = time.time()
        key = self._session_signature_key(sig)
        if not key:
            return False
        if key != getattr(self, "_pending_reconnect_signature_key", ""):
            self._pending_reconnect_signature = dict(sig or {})
            self._pending_reconnect_signature_key = key
            self._pending_reconnect_first_seen_at = now
            self._pending_reconnect_poll_count = 1
            self.connection_state = "reconnect_verifying"
            self._lifecycle_log("reconnect_verifying", f"SYSTEM: Reconnect verifying -> {key}", "#ffaa00", min_gap_sec=2.0)
            return False
        self._pending_reconnect_poll_count = int(getattr(self, "_pending_reconnect_poll_count", 0) or 0) + 1
        stable_polls = max(1, int(getattr(Config, "IRACING_RECONNECT_STABLE_POLLS", 3) or 3))
        stable_sec = max(0.0, float(getattr(Config, "IRACING_RECONNECT_STABLE_SEC", 1.0) or 1.0))
        age = now - float(getattr(self, "_pending_reconnect_first_seen_at", now) or now)
        return bool(self._pending_reconnect_poll_count >= stable_polls and age >= stable_sec)

    def _same_combo_signature(self, a, b):
        if not self._signature_has_live_combo(a) or not self._signature_has_live_combo(b):
            return False
        return (
            str((a or {}).get("track_key") or "").strip().lower() == str((b or {}).get("track_key") or "").strip().lower()
            and str((a or {}).get("combo_key") or "").strip().lower() == str((b or {}).get("combo_key") or "").strip().lower()
        )

    def _same_exact_session_signature(self, a, b):
        if not self._same_combo_signature(a, b):
            return False
        # If iRacing gives both old/new event IDs and any of them changes, this
        # is not a same-session resume. Same-combo new subsessions must reset
        # lap/target/race state instead of keeping stale context alive.
        if self._sig_event_identity_changed(a or {}, b or {}):
            return False
        for key in ("track_id", "car_path"):
            if self._sig_values_differ_when_present((a or {}).get(key), (b or {}).get(key)):
                return False
        return (
            self._safe_scalar_int((a or {}).get("session_num", -1), -1) == self._safe_scalar_int((b or {}).get("session_num", -1), -1)
            and str((a or {}).get("session_type") or "").strip().lower() == str((b or {}).get("session_type") or "").strip().lower()
            and self._safe_scalar_int((a or {}).get("player_car_idx", -1), -1) == self._safe_scalar_int((b or {}).get("player_car_idx", -1), -1)
        )

    def _clear_overlay_live_state(self, *, hard_map=False, reason="transition"):
        """Reset overlay packet/cache state without drawing Tk widgets off-thread.

        This method is called from both the main/UI path and the passive telemetry
        thread during SDK disconnect, session transition, and cold-start waiting.
        Keep Valor-side caches immediate, but marshal the overlay packet clear to
        Tk's event queue. The overlay's normal tick will redraw the latest packets.
        """
        try:
            self._overlay_coach_latched_turn_key = None
            self._overlay_coach_latched_at = 0.0
            self._overlay_map_car_cache = []
            self._last_overlay_car_cache_refresh = 0.0
            self._overlay_radar_gap_history = {}
            self._overlay_field_gap_history = {}
            self._overlay_field_seen_rows = {}
            self._overlay_field_seen_session_key = None
            self._overlay_field_pair_gap_history = {}
            self._last_overlay_field_packet = {}
            self._opponent_turn_timing_memory = {"session_key": "", "prev": {}, "active": {}, "samples": {}}
            self.last_opponent_turn_packet = "{}"
            self.last_opponent_model_packet = "{}"
            if hard_map:
                self._overlay_map_cache_key = None
                self._overlay_map_geometry_cache = []
                self._baseline_delta_trace_key = None
                self._baseline_delta_trace = []
        except Exception:
            pass

        def _apply_overlay_clear():
            try:
                overlay = getattr(self, "overlay", None)
                if overlay is not None and hasattr(overlay, "clear_live_packets"):
                    overlay.clear_live_packets(hard_map=bool(hard_map), reason=reason)
                elif overlay is not None:
                    if hasattr(overlay, "update_delta_packet"):
                        overlay.update_delta_packet({"mode": "waiting", "delta_seconds": None, "lap": None, "target_turn": "--"})
                    if hasattr(overlay, "update_map_packet"):
                        overlay.update_map_packet({"track_name": "Waiting for iRacing", "track_key": "unknown", "combo_key": "unknown", "turns": [], "geometry": [], "cars": [], "target_turn": "--", "current_turn": "--"})
                    if hasattr(overlay, "update_coach_packet"):
                        overlay.update_coach_packet({"phase": "waiting", "next_turn": "--", "target_brake_pct": 0.0, "target_throttle_pct": 0.0})
                    if hasattr(overlay, "update_radar_packet"):
                        overlay.update_radar_packet({"mode": "waiting", "rivals": [], "summary": "Waiting for iRacing"})
                    if hasattr(overlay, "update_field_packet"):
                        overlay.update_field_packet({"mode": "waiting", "standings": [], "relative": [], "summary": "Waiting for iRacing"})
                    if hasattr(overlay, "update_aura_packet"):
                        overlay.update_aura_packet({"mode": "waiting", "cars": [], "summary": "Waiting for iRacing", "action": "WAIT"})
            except Exception:
                pass

        try:
            root = getattr(self, "root", None)
            if root is not None and hasattr(root, "after"):
                root.after(0, _apply_overlay_clear)
            else:
                _apply_overlay_clear()
        except Exception:
            # Last-resort fallback keeps non-UI/test runs functional. In normal
            # Valor runs the root.after path above is used.
            try:
                _apply_overlay_clear()
            except Exception:
                pass

    def _clear_live_context_for_transition(self, reason="iRacing transition"):
        """Blank only live-facing state. Private last-known context remains intact."""
        with self.data_lock:
            self.session_context_ready = False
            self.current_track_key = "unknown"
            self.current_combo_key = "unknown"
            self.current_car_name = "--"
            self.human_track_name = "the track"
            self.optimal_lap_time_str = "Unavailable"
            self.school_focus = None
            self.last_target_turn_name = None
            self.same_target_turn_count = 0
            self.last_live_turn_feedback = None
            self.last_turn_analysis = {}
            self.live_focus_checkpoint_fired = False
            self.live_focus_lap_number = -1
            self.live_focus_turn_name = None
            self.lap_triggers = {}
            self.current_lap_data = []
            self.lap_incident_events = []
            self.current_lap_incident_markers = []
            self.lap_is_valid = True
            self.out_lap_active = False
            self.out_lap_start_lap = None
            self.out_lap_start_completed_laps = None
            self.skip_next_lap_analysis = False
            self.reset_pending = False
            self.last_lap_num = -1
            self.last_lap_completed_count = -1
            self.last_lap_dist_pct = 0.0
            self._last_current_lap_time = None
            self._last_current_lap_session_time = None
            self.traffic_grade = "Clear"
            self.last_f2_time = -1.0
            self.last_b2_time = -1.0
            self.car_ahead_name = "Clear"
            self.car_behind_name = "Clear"
            self.car_ahead_class = "Unknown"
            self.car_behind_class = "Unknown"
            self.gap_trend_ahead = "Unknown"
            self.gap_trend_behind = "Unknown"
            self.gap_delta_ahead_last_lap = 0.0
            self.gap_delta_behind_last_lap = 0.0
            self.last_ahead_context = {}
            self.last_behind_context = {}
            self.last_spotter_state = 1
            self.last_flags = 0
            self.last_incident_count = 0
            self.raw_position = 0
            self.last_confirmed_position = 0
            self.session_start_position = None
            self.race_finished = False
            self.checkered_seen = False
            self.awaiting_player_finish_call = False
            self.finish_announcement_done = False
            self.finish_crossing_seen_after_checkered = False
            self.pre_race_formation_called = False
            self.pre_race_grid_ready_called = False
            self.green_seen = False
            self.pit_strategy_snapshot = {}
            self.last_fuel_level = None
            self.current_stint_start_lap = None
            self.current_stint_start_fuel = None
            self.fuel_per_lap_avg = 0.0
            self.estimated_tire_age_laps = 0
            self.last_film_room_payload = {}
            self.last_replay_df = None
            self.last_focused_turn = None
            self.last_film_room_packet = None
            self.last_film_room_target_car_idx = None
            self._last_film_room_build_key = None
            self._last_replay_pct = None
            self.in_film_room_state = False
            self.prev_film_room_state = False
            self.review_requires_fresh_lap = False
            self.review_reference_lap = -1
            self.baseline_fact_sheet = "No verified baseline data loaded."
            self.track_knowledge_packet = "No verified track knowledge packet available."
            self.progression_packet = "No verified progression packet available."
            self.weekend_engineer_packet = "No verified weekend engineer packet available."
            try:
                self.analyzer.set_context(None, [], Config.DEFAULT_TRACK_LENGTH_M)
            except Exception:
                pass
        try:
            self._refresh_course_mode_state(context={}, reason="transition_standby")
        except Exception:
            pass
        try:
            self.gui.set_app_mode("live")
            self.gui.set_live_keys("waiting", "waiting")
            if hasattr(self.gui, "clear_live_session_display"):
                self.gui.clear_live_session_display(reason="Waiting for iRacing session...")
            else:
                self.gui.update_target_ui(None)
                self.gui.update_track_session({"track_name": "--", "car_name": "--", "session_name": "Waiting", "baseline": "Missing", "target_pace": "--"})
                self.gui.update_map_widget([], current_pct=None, target_turn=None, selected_turn=None, replay_pct=None, mode="live", geometry_df=None)
            self.gui.set_status_ribbon(session="Waiting", track="--", car="--", baseline="Missing", sdk="Waiting")
        except Exception:
            pass
        self._clear_overlay_live_state(hard_map=True, reason=reason)

    def _reset_active_session_runtime_state(self, session_num, session_type, *, preserve_combo=True, reason="session_rollover"):
        """Reset lap/race/fuel/spotter state without unnecessarily dropping combo assets."""
        with self.data_lock:
            if getattr(self, "lap_memory", None):
                ctx = getattr(self, "_last_known_live_context", None)
                self._finalize_progression_session_with_context(ctx, reason=reason)
                self._archive_current_session_laps()
            try:
                if getattr(self, "audio", None):
                    self.audio.interrupt(flush_queue=True)
            except Exception:
                pass
            self.session_type = str(session_type or "Practice")
            self.last_session_num = self._safe_scalar_int(session_num, -1)
            self._set_current_session_identity(session_num=self.last_session_num, session_type=self.session_type)
            self.was_on_pit_road = False if "race" in self.session_type.lower() else True
            self.last_lap_num = -1
            self.last_lap_completed_count = -1
            self.last_lap_dist_pct = 0.0
            self.current_lap_data = []
            self.lap_memory = []
            self.session_lap_archive = list(getattr(self, "session_lap_archive", []) or []) if preserve_combo else []
            if self.ai:
                self.ai.session_history = []
            self.school_focus = None
            self.last_target_turn_name = None
            self.same_target_turn_count = 0
            self.lap_triggers = {}
            self.lap_incident_events = []
            self.current_lap_incident_markers = []
            self.lap_is_valid = True
            self.last_turn_analysis = {}
            self.last_live_turn_feedback = None
            self.live_focus_checkpoint_fired = False
            self.live_focus_lap_number = -1
            self.live_focus_turn_name = None
            self.out_lap_active = False
            self.skip_next_lap_analysis = False
            self.reset_pending = False
            self.out_lap_start_lap = None
            self.out_lap_start_completed_laps = None
            self.analysis_lap_number_offset = 0
            self.last_crossing_session_time = None
            self._deferred_lap_info = None
            self._last_current_lap_time = None
            self._last_current_lap_session_time = None
            self.traffic_grade = "Clear"
            self.last_incident_count = 0
            self.last_flags = 0
            self.last_f2_time = -1.0
            self.last_b2_time = -1.0
            self.last_attack_call_time = 0.0
            self.last_defend_call_time = 0.0
            self.last_racecraft_auto_call_lap = -999
            self.last_lap_completed_wall_time = 0.0
            self.car_ahead_name = "Clear"
            self.car_behind_name = "Clear"
            self.car_ahead_class = "Unknown"
            self.car_behind_class = "Unknown"
            self.gap_trend_ahead = "Unknown"
            self.gap_trend_behind = "Unknown"
            self.gap_delta_ahead_last_lap = 0.0
            self.gap_delta_behind_last_lap = 0.0
            self.last_ahead_context = {}
            self.last_behind_context = {}
            self.prev_lap_f2_time = -1.0
            self.prev_lap_b2_time = -1.0
            self.last_spotter_state = 1
            self.last_spotter_call_time = 0.0
            self.last_incident_call_time = 0.0
            self.pending_position = -1
            self.position_stable_time = 0.0
            self.raw_position = 0
            self.last_confirmed_position = 0
            self.session_start_position = None
            self.race_finished = False
            self.checkered_seen = False
            self.checkered_seen_time = 0.0
            self.checkered_reference_lap = -1
            self.awaiting_player_finish_call = False
            self.finish_announcement_done = False
            self.finish_crossing_seen_after_checkered = False
            self.pre_race_formation_called = False
            self.pre_race_grid_ready_called = False
            self.green_seen = False
            self.pit_strategy_snapshot = {}
            self.last_fuel_level = None
            self.current_stint_start_lap = None
            self.current_stint_start_fuel = None
            self.fuel_per_lap_avg = 0.0
            self.estimated_tire_age_laps = 0
            self.review_requires_fresh_lap = False
            self.review_reference_lap = -1
            self.prev_film_room_state = False
            self.in_film_room_state = False
            self.last_film_room_payload = {}
            self.last_replay_df = None
            self.last_focused_turn = None
            self.last_film_room_packet = None
            self.last_film_room_target_car_idx = None
            self._last_film_room_build_key = None
            self._last_replay_pct = None
            self.progression_session_finalized = False
            try:
                if getattr(self, "radio_flavor", None) is not None:
                    self.radio_flavor.reset_for_new_session(reason=reason)
                self._flavor_event_state = {}
                self._last_race_result_for_film = None
            except Exception:
                pass
            if not preserve_combo:
                self.session_context_ready = False
                self.current_track_key = "unknown"
                self.current_combo_key = "unknown"
                self.current_car_name = "--"
                self.human_track_name = "the track"
                self.optimal_lap_time_str = "Unavailable"
                self.driver_classes.clear()
                self.baseline_fact_sheet = "No verified baseline data loaded."
                self.track_knowledge_packet = "No verified track knowledge packet available."
                self.progression_packet = "No verified progression packet available."
                self.weekend_engineer_packet = "No verified weekend engineer packet available."
                try:
                    self.analyzer.set_context(None, [], Config.DEFAULT_TRACK_LENGTH_M)
                except Exception:
                    pass
        try:
            self.gui.set_app_mode("live")
            self.gui.update_target_ui(None)
            if preserve_combo and self.session_context_ready:
                baseline_status = "Loaded" if self.analyzer.active_baseline_data is not None else "Missing"
                pace_text = self._estimate_target_band(self.optimal_lap_time_str)
                self.gui.set_live_keys(self.current_track_key, self.current_combo_key)
                self.gui.update_track_session({
                    "track_name": self.human_track_name,
                    "car_name": self.current_car_name,
                    "session_name": self.session_type,
                    "baseline": baseline_status,
                    "target_pace": pace_text.title() if pace_text else "--",
                })
            else:
                if hasattr(self.gui, "clear_live_session_display"):
                    self.gui.clear_live_session_display(reason="Loading session context...")
        except Exception:
            pass
        self._clear_overlay_live_state(hard_map=not preserve_combo, reason=reason)

    def _perform_session_rollover_reset(self, sig, reason="session_rollover"):
        session_num = self._safe_scalar_int((sig or {}).get("session_num", -1), -1)
        session_type = str((sig or {}).get("session_type") or "Practice")
        self._lifecycle_log(
            f"session_rollover_{self._session_signature_key(sig)}",
            f"SYSTEM: Session rollover reset -> {session_type} / session {session_num}. Same combo preserved.",
            "#33ff99",
            min_gap_sec=2.0,
        )
        private_old = getattr(self, "_last_known_live_context", None) or getattr(self, "_last_seen_session_signature", None)
        preserve_combo = bool(self._same_combo_signature(private_old, sig))
        self._reset_active_session_runtime_state(session_num, session_type, preserve_combo=preserve_combo, reason=reason)

    def _perform_hard_event_reset(self, sig, reason="hard_event_reset"):
        session_num = self._safe_scalar_int((sig or {}).get("session_num", -1), -1)
        session_type = str((sig or {}).get("session_type") or "Practice")
        self._lifecycle_log(
            f"hard_event_{self._session_signature_key(sig)}",
            f"SYSTEM: Hard event reset -> new track/car detected. Loading {str((sig or {}).get('combo_key') or 'new combo')}",
            "#ffaa00",
            min_gap_sec=2.0,
        )
        self.perform_hard_session_reset(session_num, session_type)
        try:
            if hasattr(self.gui, "clear_live_session_display"):
                self.gui.clear_live_session_display(reason="Loading new event...")
        except Exception:
            pass
        self._clear_overlay_live_state(hard_map=True, reason=reason)

    def _apply_confirmed_live_signature(self, new_sig):
        old_sig = dict(getattr(self, "_last_seen_session_signature", None) or {})
        private_old = dict(getattr(self, "_last_known_live_context", None) or old_sig or {})
        new_sig = dict(new_sig or {})
        old_txt = self._session_signature_key(private_old)
        new_txt = self._session_signature_key(new_sig)
        self._session_transition_debug("apply_confirmed_live_signature_start", old=old_txt, new=new_txt)

        # BLOCK 2B SESSION GUARD:
        # A confirmed iRacing identity change is the most sensitive handoff in
        # Valor. Practice→Qualifying→Race and track/car changes can arrive while
        # the SDK is still hydrating supporting arrays. Keep the existing reset
        # knowledge, but make the application step fail-closed instead of letting
        # one reset exception kill Connect/passive monitoring.
        try:
            self._refresh_course_mode_state(context=new_sig, reason="live_signature")

            if not self._signature_has_live_combo(private_old):
                self._session_transition_debug("apply_path", path="initial_live_context", new=new_txt)
                self._lifecycle_log("initial_live_context", f"SYSTEM: Active iRacing session stable -> {new_txt}", "#33ff99", min_gap_sec=2.0)
                self.session_type = str(new_sig.get("session_type") or self.session_type or "Practice")
                self.last_session_num = self._safe_scalar_int(new_sig.get("session_num", self.last_session_num), self.last_session_num)
                self._set_current_session_identity(session_num=self.last_session_num, session_type=self.session_type)
            elif self._same_exact_session_signature(private_old, new_sig):
                self._session_transition_debug("apply_path", path="same_session_resume", old=old_txt, new=new_txt)
                self._lifecycle_log("same_session_resume", f"SYSTEM: Same-session SDK resume -> {new_txt}", "#33ff99", min_gap_sec=6.0)
                self.session_type = str(new_sig.get("session_type") or self.session_type or "Practice")
                self.last_session_num = self._safe_scalar_int(new_sig.get("session_num", self.last_session_num), self.last_session_num)
                self._set_current_session_identity(session_num=self.last_session_num, session_type=self.session_type)
            elif self._same_combo_signature(private_old, new_sig):
                self._session_transition_debug("apply_path", path="same_combo_rollover", old=old_txt, new=new_txt)
                self._lifecycle_log("same_combo_rollover", f"SYSTEM: Same combo session change. {old_txt or 'none'} -> {new_txt}", "#ffaa00", min_gap_sec=2.0)
                self._perform_session_rollover_reset(new_sig, reason="session_rollover")
            else:
                self._session_transition_debug("apply_path", path="hard_event_reset", old=old_txt, new=new_txt)
                self._lifecycle_log("hard_event_classified", f"SYSTEM: New event classified. {old_txt or 'none'} -> {new_txt}", "#ffaa00", min_gap_sec=2.0)
                self._perform_hard_event_reset(new_sig, reason="new_combo_or_track")
        except Exception as e:
            self._session_transition_debug("apply_confirmed_live_signature_error", old=old_txt, new=new_txt, error=f"{type(e).__name__}: {e}")
            try:
                self._lifecycle_log(
                    "confirmed_signature_apply_error",
                    f"SYSTEM: Session handoff guard caught {type(e).__name__}: {e}. Holding standby instead of crashing.",
                    "#ff3333",
                    min_gap_sec=1.0,
                )
            except Exception:
                pass
            try:
                traceback.print_exc()
            except Exception:
                pass
            try:
                self.connection_state = "transition_standby"
                self.session_context_ready = False
                self._transition_started_at = time.time()
                self._transition_visual_cleared = True
                self._clear_reconnect_stability()
                self.gui.set_status_ribbon(sdk="Standby")
                self.gui.set_state("SESSION HANDOFF STANDBY")
            except Exception:
                pass
            return False

        self._session_transition_debug("apply_confirmed_live_signature_success", new=new_txt)
        self._last_seen_session_signature = dict(new_sig or {})
        self._capture_last_known_live_context(new_sig, reason="confirmed_live_signature")
        self._transition_started_at = 0.0
        self._transition_visual_cleared = False
        self._hard_disconnect_finalized = False
        self._clear_reconnect_stability()
        self._mark_iracing_session_ready()
        return True

    def _handle_connected_lifecycle(self, tel):
        """Classify current SDK identity before live coaching/map work runs."""
        live_sig = self._build_live_session_signature(tel)
        if not self._signature_has_live_combo(live_sig):
            self._mark_waiting_for_iracing_session(reason="identity_unresolved")
            return False

        if self._live_clock_transition_detected(tel, live_sig):
            if self._force_iracing_sdk_identity_refresh(reason="live_clock_reset", sig=live_sig):
                try:
                    self.gui.set_status_ribbon(sdk="Refreshing")
                    self.gui.set_state("REFRESHING IRACING")
                except Exception:
                    pass
                return False

        state = str(getattr(self, "connection_state", "") or "")
        needs_verify = False
        if state in {"offline", "waiting_for_iracing", "connected_no_session", "disconnected", "iracing_transition", "transition_standby", "reconnect_verifying"}:
            needs_verify = True
        elif self._last_seen_session_signature is None:
            needs_verify = True
        elif self._session_signature_changed(self._last_seen_session_signature, live_sig):
            if self._should_refresh_sdk_for_possible_stale_identity(self._last_seen_session_signature, live_sig):
                if self._force_iracing_sdk_identity_refresh(reason="player_index_changed_with_same_yaml", sig=live_sig):
                    try:
                        self.gui.set_status_ribbon(sdk="Refreshing")
                        self.gui.set_state("REFRESHING IRACING")
                    except Exception:
                        pass
                    return False
            needs_verify = True

        if needs_verify:
            if not self._reconnect_signature_is_stable(live_sig):
                try:
                    self.gui.set_status_ribbon(sdk="Verifying")
                    self.gui.set_state("VERIFYING IRACING")
                except Exception:
                    pass
                return False
            return self._apply_confirmed_live_signature(live_sig)

        self._clear_reconnect_stability()
        self._capture_last_known_live_context(live_sig, reason="steady_live")
        self._mark_iracing_session_ready()
        return True

    def _mark_waiting_for_iracing_session(self, reason="no_session"):
        """Clean waiting state when Valor starts before a sim session exists."""
        now = time.time()
        self.connection_state = "waiting_for_iracing"
        try:
            self.gui.set_status_ribbon(sdk="Waiting")
        except Exception:
            pass
        try:
            self.gui.set_state("WAITING FOR IRACING")
        except Exception:
            pass
        try:
            wait_reason = str(reason or "")
            should_clear_waiting_visuals = bool(
                not self.session_context_ready
                and wait_reason in {"startup", "no_active_session", "identity_unresolved"}
            )
            if should_clear_waiting_visuals:
                already_applied = bool(getattr(self, "_waiting_for_iracing_visuals_applied", False))
                # Apply the cold waiting visual reset once per waiting window. The
                # passive loop can hit this branch every 0.5s while iRacing is not
                # open; repeated hard map/overlay clears add risk and no benefit.
                if not already_applied:
                    self._waiting_for_iracing_visuals_applied = True
                    self._waiting_for_iracing_visuals_reason = wait_reason
                    self._waiting_for_iracing_visuals_at = now
                    self.current_track_key = "unknown"
                    self.current_combo_key = "unknown"
                    self.current_car_name = "--"
                    self.human_track_name = "the track"
                    self.gui.set_live_keys("waiting", "waiting")
                    if hasattr(self.gui, "clear_live_session_display"):
                        self.gui.clear_live_session_display(reason="Waiting for iRacing session...")
                    self._clear_overlay_live_state(hard_map=True, reason="waiting_for_iracing")
        except Exception:
            pass
        try:
            st = self._flavor_state()
            if not st.get("waiting_for_iracing_spoken"):
                if self._emit_flavor_event(
                    "waiting_for_iracing",
                    {"now": now, "reason": str(reason or "waiting"), "dedupe_key": f"flavor_waiting_for_iracing_{int(now // 300)}"},
                    source="waiting_for_iracing",
                ):
                    st["waiting_for_iracing_spoken"] = True
        except Exception:
            pass
        if (not self._sim_wait_logged) or (now - float(getattr(self, "_last_no_session_log_time", 0.0) or 0.0) > 30.0):
            try:
                self.gui.log_message("SYSTEM: Valor armed. Waiting for an active iRacing session.", "#ffaa00")
            except Exception:
                pass
            self._sim_wait_logged = True
            self._last_no_session_log_time = now

    def _mark_iracing_session_ready(self):
        now = time.time()
        was_waiting = self.connection_state in {"offline", "waiting_for_iracing", "disconnected", "connected_no_session", "iracing_transition", "transition_standby", "reconnect_verifying"}
        self.connection_state = "session_ready"
        self._sim_wait_logged = False
        self._waiting_for_iracing_visuals_applied = False
        self._waiting_for_iracing_visuals_reason = ""
        self._waiting_for_iracing_visuals_at = 0.0
        try:
            self._flavor_state().pop("waiting_for_iracing_spoken", None)
        except Exception:
            pass
        if was_waiting and (now - float(getattr(self, "_last_session_ready_log_time", 0.0) or 0.0) > 3.0):
            try:
                self.gui.log_message("SYSTEM: Active iRacing session detected. Loading live context.", "#33ff99")
            except Exception:
                pass
            self._last_session_ready_log_time = now

    def _session_sig_text(self, value, default=""):
        """Normalize SDK/YAML identity values without treating missing IDs as changes."""
        try:
            if isinstance(value, (list, tuple)):
                value = value[0] if value else default
            if value is None:
                return str(default or "")
            text = str(value).strip()
            if text.lower() in {"none", "null", "nan"}:
                return str(default or "")
            return text
        except Exception:
            return str(default or "")

    def _sig_has_value(self, value):
        text = self._session_sig_text(value, "")
        return bool(text and text.strip().lower() not in {"", "0", "-1", "unknown", "--", "n/a", "na"})

    def _sig_values_differ_when_present(self, old_value, new_value):
        """Return True only when both sides provide a real identity value and they differ."""
        if not self._sig_has_value(old_value) or not self._sig_has_value(new_value):
            return False
        return self._session_sig_text(old_value).strip().lower() != self._session_sig_text(new_value).strip().lower()

    def _sig_event_identity_changed(self, old_sig, new_sig):
        """Detect a true iRacing event/subsession change without reacting to missing SDK fields."""
        if not isinstance(old_sig, dict) or not isinstance(new_sig, dict):
            return False
        for key in ("subsession_id", "session_id", "season_id", "race_week"):
            if self._sig_values_differ_when_present(old_sig.get(key), new_sig.get(key)):
                return True
        return False

    def _sig_change_reasons(self, old_sig, new_sig):
        """Human-readable keys that changed between two trusted SDK signatures."""
        reasons = []
        if not isinstance(old_sig, dict) or not isinstance(new_sig, dict):
            return reasons
        for key in ("subsession_id", "session_id", "season_id", "race_week", "track_id", "car_path"):
            if self._sig_values_differ_when_present(old_sig.get(key), new_sig.get(key)):
                reasons.append(key)
        for key in ("session_num", "session_type", "track_key", "combo_key", "player_car_idx"):
            ov = old_sig.get(key)
            nv = new_sig.get(key)
            if key == "session_type":
                changed = str(ov or "").strip().lower() != str(nv or "").strip().lower()
            else:
                changed = str(ov) != str(nv)
            if changed:
                reasons.append(key)
        return reasons

    def _should_refresh_sdk_for_possible_stale_identity(self, old_sig, new_sig):
        """Detect the iRacing transition case where YAML identity is stale.

        Symptom seen in live testing: PlayerCarIdx/session variables update for a
        new event, but WeekendInfo/DriverInfo still report the previous
        Virginia/Porsche combo for a few polls. If we accept that signature, Valor
        performs a same-combo rollover and keeps old overlays. Force one SDK
        identity refresh before trusting player-index-only combo changes.
        """
        if not isinstance(old_sig, dict) or not isinstance(new_sig, dict):
            return False
        if not self._signature_has_live_combo(old_sig) or not self._signature_has_live_combo(new_sig):
            return False
        reasons = set(self._sig_change_reasons(old_sig, new_sig))
        if not reasons:
            return False
        # Strong identity changes are already enough to classify normally.
        if reasons.intersection({"subsession_id", "session_id", "season_id", "race_week", "track_id", "car_path", "track_key", "combo_key"}):
            return False
        # If only the player index or session number changed while WeekendInfo is
        # still the exact same combo, this is the stale-YAML danger zone. A real
        # same-combo new session will survive a refresh and then roll over cleanly.
        return bool(reasons.issubset({"player_car_idx", "session_num", "session_type"}) and "player_car_idx" in reasons)

    def _force_iracing_sdk_identity_refresh(self, reason="stale_identity", sig=None):
        """One-shot safe SDK refresh used only when iRacing appears to mix old YAML with new live vars."""
        now = time.time()
        key = self._session_signature_key(sig or {}) or str(reason or "stale_identity")
        self._session_transition_debug("force_sdk_identity_refresh_requested", reason=reason, key=key)
        status = self._telemetry_sdk_status()
        if bool(status.get("unstable")):
            # A dead var_buf transition is already in progress. Do not stack a
            # second shutdown/startup path on top of telemetry; let the normal
            # transition cooldown/reconnect verifier own the next stable identity.
            self.connection_state = "iracing_transition"
            self._clear_reconnect_stability()
            self._session_transition_debug("force_sdk_identity_refresh_deferred_varbuf", reason=reason, key=key, sdk=status)
            return True
        last_key = str(getattr(self, "_last_sdk_identity_refresh_key", "") or "")
        last_at = float(getattr(self, "_last_sdk_identity_refresh_at", 0.0) or 0.0)
        # Do not loop-refresh the SDK if the wrapper continues to report the same
        # stale identity. After one recent attempt, let normal lifecycle handling
        # continue so Valor does not get stuck verifying forever.
        if key == last_key and (now - last_at) < 12.0:
            self._session_transition_debug("force_sdk_identity_refresh_rate_limited", reason=reason, key=key)
            return False
        self._last_sdk_identity_refresh_key = key
        self._last_sdk_identity_refresh_at = now
        try:
            self._capture_last_known_live_context(getattr(self, "_last_seen_session_signature", None), reason="sdk_identity_refresh")
        except Exception:
            pass
        try:
            self.gui.log_message("SYSTEM: iRacing session identity looks stale. Refreshing SDK identity before loading new context.", "#ffaa00")
        except Exception:
            pass
        try:
            self._clear_live_context_for_transition(reason="sdk_identity_refresh")
        except Exception:
            pass
        try:
            self._clear_reconnect_stability()
        except Exception:
            pass
        self.connection_state = "iracing_transition"
        self._session_transition_debug("force_sdk_identity_refresh_start", reason=reason, key=key)
        try:
            self.telemetry.shutdown()
        except Exception:
            pass
        try:
            time.sleep(0.15)
        except Exception:
            pass
        try:
            self.telemetry.startup()
            try:
                self.telemetry.ir.freeze_var_buffer_latest()
            except Exception:
                pass
        except Exception:
            pass
        self._session_transition_debug("force_sdk_identity_refresh_done", reason=reason, key=key)
        return True

    def _live_clock_transition_detected(self, tel=None, sig=None):
        """Detect a true iRacing session load even when YAML identity is stale.

        iRacing can briefly keep WeekendInfo/DriverInfo from the prior event while
        live variables such as SessionTime, LapCompleted, SessionNum, or
        PlayerCarIdx have already reset. If the signature still says the old
        track/car, the normal signature-change path never runs. This guard forces
        the same safe SDK refresh/reset path used by the stale-identity fix.
        """
        tel = tel or {}
        now = time.time()
        try:
            snap = {
                "session_time": self._safe_scalar_float(tel.get("session_time", self.telemetry.safe_get("SessionTime", 0.0)), 0.0),
                "lap_completed": self._safe_scalar_int(tel.get("lap_completed", self.telemetry.safe_get("LapCompleted", 0)), 0),
                "lap": self._safe_scalar_int(tel.get("lap", self.telemetry.safe_get("Lap", 0)), 0),
                "session_num": self._safe_scalar_int(tel.get("session_num", self.telemetry.safe_get("SessionNum", -1)), -1),
                "player_car_idx": self._safe_scalar_int(tel.get("player_car_idx", self.telemetry.safe_get("PlayerCarIdx", -1)), -1),
                "combo_key": str((sig or {}).get("combo_key") or getattr(self, "current_combo_key", "unknown") or "unknown"),
                "track_key": str((sig or {}).get("track_key") or getattr(self, "current_track_key", "unknown") or "unknown"),
            }
        except Exception:
            return False

        prev = getattr(self, "_last_live_clock_snapshot", None)
        self._last_live_clock_snapshot = dict(snap)
        if not isinstance(prev, dict):
            return False

        prev_time = self._safe_scalar_float(prev.get("session_time", 0.0), 0.0)
        cur_time = self._safe_scalar_float(snap.get("session_time", 0.0), 0.0)
        prev_lc = self._safe_scalar_int(prev.get("lap_completed", 0), 0)
        cur_lc = self._safe_scalar_int(snap.get("lap_completed", 0), 0)
        prev_lap = self._safe_scalar_int(prev.get("lap", 0), 0)
        cur_lap = self._safe_scalar_int(snap.get("lap", 0), 0)
        prev_sess = self._safe_scalar_int(prev.get("session_num", -1), -1)
        cur_sess = self._safe_scalar_int(snap.get("session_num", -1), -1)
        prev_idx = self._safe_scalar_int(prev.get("player_car_idx", -1), -1)
        cur_idx = self._safe_scalar_int(snap.get("player_car_idx", -1), -1)

        time_reset = bool(prev_time > 45.0 and cur_time >= 0.0 and (prev_time - cur_time) > 30.0)
        lap_reset = bool((prev_lc >= 2 and cur_lc <= 0) or (prev_lap >= 2 and cur_lap <= 0))
        session_changed = bool(prev_sess != -1 and cur_sess != -1 and prev_sess != cur_sess)
        player_changed = bool(prev_idx != -1 and cur_idx != -1 and prev_idx != cur_idx)

        if not (time_reset or lap_reset or session_changed or player_changed):
            return False

        # Avoid repeated refresh loops on the same transition. If iRacing is still
        # stale after one refresh, normal reconnect verification gets another pass.
        key = f"{prev_sess}->{cur_sess}|{prev_lc}->{cur_lc}|{prev_lap}->{cur_lap}|{prev_idx}->{cur_idx}|{snap.get('track_key')}|{snap.get('combo_key')}"
        if key == getattr(self, "_last_live_clock_transition_key", "") and (now - float(getattr(self, "_last_live_clock_transition_at", 0.0) or 0.0)) < 12.0:
            return False
        self._last_live_clock_transition_key = key
        self._last_live_clock_transition_at = now
        try:
            self.gui.log_message(
                f"SYSTEM: Live timing reset detected -> refreshing iRacing identity ({'time' if time_reset else ''}{' lap' if lap_reset else ''}{' session' if session_changed else ''}{' caridx' if player_changed else ''}).",
                "#ffaa00",
            )
        except Exception:
            pass
        return True

    def _raw_weekend_identity_differs_from_last_seen(self, raw_track="", raw_config="", track_id="", session_id="", subsession_id="", car_path=""):
        """Return True when WeekendInfo says a new event but live combo did not resolve.

        This prevents Valor from keeping old Virginia/Porsche UI state while
        iRacing is loading Donington/F4 and DriverInfo has not hydrated yet.
        """
        old = dict(getattr(self, "_last_seen_session_signature", None) or getattr(self, "_last_known_live_context", None) or {})
        if not old:
            return False
        try:
            probe = {
                "raw_track": self._session_sig_text(raw_track, ""),
                "raw_config": self._session_sig_text(raw_config, ""),
                "track_id": self._session_sig_text(track_id, ""),
                "session_id": self._session_sig_text(session_id, ""),
                "subsession_id": self._session_sig_text(subsession_id, ""),
                "car_path": self._session_sig_text(car_path, ""),
            }
            for key in ("subsession_id", "session_id", "track_id", "car_path"):
                if self._sig_values_differ_when_present(old.get(key), probe.get(key)):
                    return True
            old_raw = self._session_sig_text(old.get("raw_track"), "")
            old_cfg = self._session_sig_text(old.get("raw_config"), "")
            if old_raw and probe.get("raw_track") and self._normalize_string(old_raw) != self._normalize_string(probe.get("raw_track")):
                return True
            if old_cfg and probe.get("raw_config") and self._normalize_string(old_cfg) != self._normalize_string(probe.get("raw_config")):
                return True
        except Exception:
            return False
        return False

    def _build_live_session_signature(self, tel=None):
        """Stable identity for the current sim session and combo.

        The old signature only watched combo/session/car-index. That missed some
        iRacing event changes because the SDK can stay connected while loading a
        new subsession. This signature keeps the original fields, then adds
        WeekendInfo IDs when iRacing provides them. Missing IDs are treated as
        unknown, not as proof of a new event.
        """
        tel = tel or {}
        try:
            session_info = self.telemetry.get_session_info() if hasattr(self.telemetry, "get_session_info") else (self.telemetry.safe_get('SessionInfo', {}) or {})
        except Exception:
            session_info = self.telemetry.safe_get('SessionInfo', {}) or {}
        if not isinstance(session_info, dict):
            session_info = {}
        weekend = session_info.get('WeekendInfo', {}) if isinstance(session_info.get('WeekendInfo', {}), dict) else {}
        driver_info = session_info.get('DriverInfo', {}) if isinstance(session_info.get('DriverInfo', {}), dict) else {}

        try:
            session_num = self._safe_scalar_int(tel.get('session_num', self.telemetry.safe_get('SessionNum', -1)), -1)
        except Exception:
            session_num = -1
        session_type = self._resolve_session_type_from_num(session_num, fallback=getattr(self, "session_type", "Practice"))
        try:
            player_idx = self._safe_scalar_int(tel.get('player_car_idx', self.telemetry.safe_get('PlayerCarIdx', -1)), -1)
        except Exception:
            player_idx = -1
        if player_idx in [None, -1]:
            try:
                player_idx = self._safe_scalar_int(driver_info.get('DriverCarIdx', -1), -1)
            except Exception:
                player_idx = -1

        track_key = str(getattr(self, "current_track_key", "unknown") or "unknown")
        combo_key = str(getattr(self, "current_combo_key", "unknown") or "unknown")
        human_track_name = str(getattr(self, "human_track_name", "") or "")
        car_name = str(getattr(self, "current_car_name", "") or "")
        car_path = ""
        raw_track = self._session_sig_text(weekend.get('TrackName', ''), "")
        raw_config = self._session_sig_text(weekend.get('TrackConfigName', ''), "")
        track_id = self._session_sig_text(weekend.get('TrackID', weekend.get('TrackId', '')), "")
        session_id = self._session_sig_text(weekend.get('SessionID', weekend.get('SessionId', '')), "")
        subsession_id = self._session_sig_text(weekend.get('SubSessionID', weekend.get('SubSessionId', '')), "")
        season_id = self._session_sig_text(weekend.get('SeasonID', weekend.get('SeasonId', '')), "")
        race_week = self._session_sig_text(weekend.get('RaceWeek', ''), "")

        live = None
        try:
            live = self._resolve_live_combo()
            if live:
                track_key = str(live.get("track_key") or track_key)
                combo_key = str(live.get("combo_key") or combo_key)
                human_track_name = str(live.get("human_track_name") or human_track_name)
                car_name = str(live.get("car_name") or car_name)
                car_path = self._session_sig_text(live.get("car_path", car_path), car_path)
                raw_track = self._session_sig_text(live.get("raw_track", raw_track), raw_track)
                raw_config = self._session_sig_text(live.get("raw_config", raw_config), raw_config)
                track_id = self._session_sig_text(live.get("track_id", track_id), track_id)
                session_id = self._session_sig_text(live.get("session_id", session_id), session_id)
                subsession_id = self._session_sig_text(live.get("subsession_id", subsession_id), subsession_id)
                season_id = self._session_sig_text(live.get("season_id", season_id), season_id)
                race_week = self._session_sig_text(live.get("race_week", race_week), race_week)
        except Exception:
            live = None

        if not live and self._raw_weekend_identity_differs_from_last_seen(raw_track, raw_config, track_id, session_id, subsession_id, car_path):
            # WeekendInfo already indicates a new event but the driver/car list has
            # not hydrated. Do not reuse the old combo key; force waiting/refresh.
            track_key = "unknown"
            combo_key = "unknown"
            car_name = "--"
            try:
                human_track_name = self._generate_human_track_name(raw_track, raw_config) if raw_track else "the track"
            except Exception:
                human_track_name = "the track"

        return {
            "session_num": int(session_num),
            "session_type": str(session_type or "Practice"),
            "track_key": track_key,
            "combo_key": combo_key,
            "human_track_name": human_track_name,
            "car_name": car_name,
            "car_path": car_path,
            "player_car_idx": int(player_idx),
            "raw_track": raw_track,
            "raw_config": raw_config,
            "track_id": track_id,
            "session_id": session_id,
            "subsession_id": subsession_id,
            "season_id": season_id,
            "race_week": race_week,
        }

    def _session_signature_key(self, sig):
        if not isinstance(sig, dict):
            return ""
        parts = []
        # Event IDs first when available. This makes same-track/same-car new
        # subsessions verify as a new signature instead of silently reusing old
        # overlays/lap state.
        for key, label in (
            ("subsession_id", "sub"),
            ("session_id", "event"),
            ("season_id", "season"),
            ("race_week", "week"),
        ):
            value = self._session_sig_text(sig.get(key), "")
            if self._sig_has_value(value):
                parts.append(f"{label}:{value}")
        parts.extend([
            str(sig.get("combo_key") or "unknown"),
            str(sig.get("track_key") or "unknown"),
            str(sig.get("session_type") or "unknown").lower(),
            f"session:{self._safe_scalar_int(sig.get('session_num', -1), -1)}",
            f"caridx:{self._safe_scalar_int(sig.get('player_car_idx', -1), -1)}",
        ])
        track_id = self._session_sig_text(sig.get("track_id"), "")
        if self._sig_has_value(track_id):
            parts.append(f"trackid:{track_id}")
        car_path = self._session_sig_text(sig.get("car_path"), "")
        if self._sig_has_value(car_path):
            parts.append(f"car:{car_path}")
        return "|".join(parts)

    def _session_signature_changed(self, old_sig, new_sig):
        if not isinstance(old_sig, dict) or not isinstance(new_sig, dict):
            return False
        if self._sig_event_identity_changed(old_sig, new_sig):
            return True
        # TrackID/car path are useful when present but are not treated as hard
        # proof if either side is missing during a loading frame.
        for key in ("track_id", "car_path"):
            if self._sig_values_differ_when_present(old_sig.get(key), new_sig.get(key)):
                return True
        important = ("session_num", "session_type", "track_key", "combo_key", "player_car_idx")
        for key in important:
            ov = old_sig.get(key)
            nv = new_sig.get(key)
            if key == "session_type":
                if str(ov or "").strip().lower() != str(nv or "").strip().lower():
                    return True
            else:
                if str(ov) != str(nv):
                    return True
        return False

    def _handle_live_session_signature_change(self, old_sig, new_sig):
        # Backward-compatible entry point for any remaining call sites. The new
        # lifecycle path verifies stability first and then delegates here only
        # after the signature is trusted.
        return self._apply_confirmed_live_signature(new_sig)

    def handle_sim_disconnect(self, reason="sim_unavailable"):
        now = time.time()
        self._session_transition_debug("sim_disconnect_poll", reason=reason)
        if self.connection_state not in {"iracing_transition", "transition_standby", "disconnected"}:
            try:
                self._capture_last_known_live_context(getattr(self, "_last_seen_session_signature", None), reason="disconnect_start")
            except Exception:
                pass
            self._transition_started_at = now
            self._transition_visual_cleared = False
            self._hard_disconnect_finalized = False
            self._clear_reconnect_stability()
            self.connection_state = "iracing_transition"
            self._lifecycle_log("suspected_disconnect", "SYSTEM: iRacing unavailable. Holding transition standby briefly before clearing live context.", "#ffaa00", min_gap_sec=2.0)

        # SCG1A: telemetry only detects a dead iRacing var_buf. If it stays dead
        # through the transition window, main owns one controlled SDK rebuild.
        self._maybe_rebuild_sdk_after_varbuf_stall(reason=reason)

        started = float(getattr(self, "_transition_started_at", 0.0) or now)
        age = now - started
        grace = max(0.5, float(getattr(Config, "IRACING_TRANSITION_GRACE_SEC", 3.0) or 3.0))
        hard_timeout = max(grace, float(getattr(Config, "IRACING_HARD_DISCONNECT_SEC", 25.0) or 25.0))

        if age >= grace and not bool(getattr(self, "_transition_visual_cleared", False)):
            self.connection_state = "transition_standby"
            self._session_transition_debug("transition_standby_enter", reason=reason, age=round(age, 3))
            self._clear_live_context_for_transition(reason="iRacing transition standby")
            self._transition_visual_cleared = True
            self._lifecycle_log("transition_standby_entered", "SYSTEM: Transition standby entered. Live track/combo/map cleared; waiting for stable iRacing identity.", "#ffaa00", min_gap_sec=2.0)

        if age >= hard_timeout and not bool(getattr(self, "_hard_disconnect_finalized", False)):
            try:
                if getattr(self, "lap_memory", None):
                    ctx = getattr(self, "_last_known_live_context", None)
                    self._finalize_progression_session_with_context(ctx, reason="hard_disconnect_timeout")
                    self._archive_current_session_laps()
                    self.lap_memory = []
            except Exception:
                pass
            self._session_transition_debug("hard_disconnect_finalize", reason=reason, age=round(age, 3))
            self._hard_disconnect_finalized = True
            self.connection_state = "disconnected"
            self._lifecycle_log("hard_disconnect_timeout", "SYSTEM: iRacing has been unavailable long enough to finalize the old live session. Valor remains open and waiting.", "#ffaa00", min_gap_sec=5.0)

    def handle_reset_to_pits(self):
        with self.data_lock:
            self.current_lap_data = []
            self.lap_incident_events = []
            self.lap_is_valid = True
            self.out_lap_active = False
            self.skip_next_lap_analysis = False if self._is_race_session() else True
            self.school_focus = None
            self.last_live_turn_feedback = None
            self.live_focus_checkpoint_fired = False
            self.lap_triggers = {}
            self.traffic_grade = "Clear"
            self.reset_pending = True
            self.last_crossing_session_time = None
            self.last_lap_num = -1
            self.last_lap_completed_count = -1
            self._last_current_lap_time = None
            self._last_current_lap_session_time = None
            self.out_lap_start_lap = None
            self.last_fuel_level = None
            self.current_stint_start_lap = None
            self.current_stint_start_fuel = None
            self.estimated_tire_age_laps = 0
            self.pending_position = -1
        self.gui.log_message("SYSTEM: Reset to pits detected. Previous lap state flushed.", "#ffaa00")

    def _normalize_string(self, text):
        return re.sub(r'[^a-z0-9]', '', str(text).lower())

    def _generate_human_track_name(self, raw_track, raw_config):
        name = raw_track.replace("_", " ").title()
        if "Fullcourse" in name: name = name.replace("Fullcourse", "").strip()
        if raw_config and raw_config.lower() not in ["full", "grand prix", "unknown"]:
            name += f" {raw_config.replace('_', ' ').title()}"
        return name

    def _update_weather_summary(self, weekend):
        try:
            bits = []
            for key, label in [("TrackAirTemp", "air"), ("TrackSurfaceTemp", "track")]:
                val = weekend.get(key)
                if val not in [None, ""]:
                    bits.append(f"{label} {val}")
            skies = weekend.get("Skies", "")
            if skies:
                bits.append(str(skies).lower())
            self.current_weather_summary = " • ".join(bits)
        except Exception:
            self.current_weather_summary = ""

    def _build_rain_packet(self, live_packet=None, strategy_packet=None):
        """Build a compact deterministic rain/wetness packet for PTT and LLM routing.

        This keeps rain handling honest: current wetness and declared-wet state are
        treated as live state, while forward forecast is only claimed when the packet
        explicitly contains it.
        """
        try:
            if live_packet is None:
                live_packet = self._build_live_status_packet()
            packet = RainIntelligenceBuilder.build_packet(
                track_name=self.human_track_name if self.session_context_ready else "the track",
                live_packet=live_packet,
                track_knowledge_packet=self.track_knowledge_packet,
                strategy_packet=strategy_packet,
                previous_rain_packet=self.previous_rain_packet or None,
            )
            if packet:
                self.previous_rain_packet = self.current_rain_packet or self.previous_rain_packet
                self.current_rain_packet = packet
            return packet or "{}"
        except Exception as e:
            try:
                self.gui.log_message(f"SYSTEM: Rain packet unavailable -> {e}", "#ffaa00")
            except Exception:
                pass
            return "{}"

    def _resolve_live_combo(self):
        session_info = self.telemetry.get_session_info()
        weekend = session_info.get('WeekendInfo', {})
        driver_info = session_info.get('DriverInfo', {})
        if not weekend or not driver_info: return None

        raw_track = weekend.get('TrackName', 'unknown')
        raw_config = weekend.get('TrackConfigName', '')
        my_car_idx = session_info.get('PlayerCarIdx', -1)
        if my_car_idx in [None, -1]: my_car_idx = driver_info.get('DriverCarIdx', -1)

        raw_car = 'unknown'
        raw_car_name = '--'
        temp_classes = {}
        for driver in driver_info.get('Drivers', []):
            c_idx = driver.get('CarIdx')
            c_class = driver.get('CarClassID')
            if c_idx is not None and c_class is not None:
                temp_classes[c_idx] = c_class
            if c_idx == my_car_idx:
                raw_car = self._normalize_string(driver.get('CarPath', 'unknown'))
                raw_car_name = driver.get('CarScreenNameShort') or driver.get('CarScreenName') or driver.get('CarClassShortName') or driver.get('CarPath', '--')

        if raw_track == 'unknown' or raw_car == 'unknown' or not raw_track or not raw_car: return None
        norm_track = self._normalize_string(raw_track)
        norm_config = self._normalize_string(raw_config)
        track_key = f"{norm_track}_{norm_config}" if norm_config else norm_track
        return {
            "track_key": track_key, "combo_key": f"{track_key}_{raw_car}",
            "human_track_name": self._generate_human_track_name(raw_track, raw_config),
            "car_name": raw_car_name, "car_path": raw_car,
            "temp_classes": temp_classes, "weekend": weekend,
            "raw_track": raw_track, "raw_config": raw_config,
            "track_id": weekend.get('TrackID', weekend.get('TrackId', '')),
            "session_id": weekend.get('SessionID', weekend.get('SessionId', '')),
            "subsession_id": weekend.get('SubSessionID', weekend.get('SubSessionId', '')),
            "season_id": weekend.get('SeasonID', weekend.get('SeasonId', '')),
            "race_week": weekend.get('RaceWeek', ''),
        }

    def check_track_and_baseline(self):
        if self.session_context_ready: return
        live = self._resolve_live_combo()
        if not live: return
        with self.data_lock:
            self.session_context_ready = True
            self.driver_classes = live["temp_classes"]
            self.current_track_key = live["track_key"]
            self.current_combo_key = live["combo_key"]
            self.human_track_name = live["human_track_name"]
            self.current_car_name = live["car_name"]

        self.gui.set_live_keys(self.current_track_key, self.current_combo_key)
        self.gui.log_message("--- NEW SESSION IDENTIFIED ---", "#ffaa00")
        self.gui.log_message(f"EXPECTED COMBO KEY: {self.current_combo_key}", "white")

        track_len_str = str(live["weekend"].get('TrackLength', '5.00 km'))
        try:
            numeric_val = float(re.findall(r"[-+]?\d*\.\d+|\d+", track_len_str)[0])
            track_length_m = numeric_val * (1000 if 'km' in track_len_str.lower() else 1609.34)
        except Exception:
            track_length_m = 5000.0

        self._update_weather_summary(live["weekend"])
        self._refresh_course_mode_state(context=live, reason="combo_loaded")
        self._ensure_event_journal_session(reason="session_context_ready", force=True)
        baseline_status = "Missing"
        pace_text = "--"

        baseline_rel_path = self.baselines.get(self.current_combo_key)
        baseline_csv_path = self._resource_path(baseline_rel_path) if baseline_rel_path else ""

        if baseline_rel_path and baseline_csv_path and os.path.exists(baseline_csv_path):
            try:
                df = pd.read_csv(baseline_csv_path)
                col_map = {}
                speed_unit_hint = "mph"
                for col in df.columns:
                    c_low = col.lower()
                    if re.search(r'(dist|lapdist|pct)', c_low): col_map[col] = 'lap_dist_pct'
                    elif re.search(r'(speed|velo|mph|kph)', c_low):
                        col_map[col] = 'speed'
                        if "kph" in c_low: speed_unit_hint = "kph"
                    elif re.search(r'(brake|brk)', c_low): col_map[col] = 'brake'
                    elif re.search(r'(throttle|gas|thr)', c_low): col_map[col] = 'throttle'
                    elif re.search(r'(steeringwheelangle|steering|steer|wheel.*angle|angle.*steer)', c_low.replace(' ', '').replace('_', '')): col_map[col] = 'steering'
                    elif re.search(r'(lataccel|g_lat|lat_accel)', c_low): col_map[col] = 'lat_accel'
                    elif re.search(r'(longaccel|g_long|long_accel)', c_low): col_map[col] = 'long_accel'
                    elif re.search(r'(yawrate)', c_low): col_map[col] = 'yaw_rate'
                    elif re.search(r'(gear)', c_low): col_map[col] = 'gear'
                    elif re.search(r'(^rpm$|engine.*rpm|rpm_)', c_low): col_map[col] = 'rpm'
                df.rename(columns=col_map, inplace=True)

                if 'speed' in df.columns:
                    max_speed = df['speed'].max()
                    if max_speed < 110: df['speed'] *= 2.23694
                    elif speed_unit_hint == "kph" or (180 < max_speed < 380): df['speed'] *= 0.621371
                if 'brake' in df.columns and df['brake'].max() <= 1.0: df['brake'] *= 100.0
                if 'lap_dist_pct' in df and df['lap_dist_pct'].max() > 2.0: df['lap_dist_pct'] /= df['lap_dist_pct'].max()
                df.dropna(subset=['lap_dist_pct', 'speed', 'brake', 'throttle'], inplace=True)

                req_cols = ['lap_dist_pct', 'speed', 'brake', 'throttle']
                if all(c in df.columns for c in req_cols) and len(df) >= 100 and df['speed'].max() >= 10:
                    active_profiles = []
                    if self.current_combo_key in self.turn_profiles:
                        active_profiles = [dict(t) for t in self.turn_profiles[self.current_combo_key]]
                    elif self.current_track_key in self.corner_maps:
                        active_profiles = [dict(c) for c in self.corner_maps[self.current_track_key]]

                    combo_meta = self.combo_meta.get(self.current_combo_key, {})
                    baseline_sec = combo_meta.get("baseline_lap_time_seconds")
                    if baseline_sec is None:
                        # Do not hard-code every file as exactly 60 Hz. Data Manager/Garage61
                        # exports are usually near 60 Hz, but the true reference is the
                        # known baseline lap time when available.
                        baseline_sec = len(df) / 60.0
                    try:
                        baseline_sec = float(baseline_sec)
                    except Exception:
                        baseline_sec = len(df) / 60.0
                    try:
                        # Build a Valor-side elapsed trace for overlay delta. This does not
                        # alter Data Manager; it only annotates the already-loaded baseline.
                        n = max(1, len(df))
                        df = df.copy()
                        df["baseline_elapsed_seconds"] = np.linspace(0.0, float(baseline_sec), num=n, endpoint=False, dtype=float)
                        self._baseline_delta_trace_key = None
                        self._baseline_delta_trace = []
                    except Exception:
                        pass
                    self.analyzer.set_context(df, active_profiles, track_length_m)
                    try:
                        cache = self._rebuild_aura_baseline_steering_cache(df, "baseline_csv")
                        if isinstance(cache, dict):
                            self.gui.log_message(f"SYSTEM: Aura baseline steering armed from {cache.get('column')} ({cache.get('samples')} samples).", "#c87bff")
                        else:
                            self.gui.log_message("SYSTEM: Aura baseline steering unavailable; baseline CSV has no usable steering column.", "#ffaa00")
                    except Exception:
                        pass
                    self.optimal_lap_time_str = f"{int(baseline_sec // 60)}:{round(baseline_sec % 60, 3):06.3f}"
                    pace_band = self._estimate_target_band(self.optimal_lap_time_str)
                    pace_text = pace_band.title() if pace_band else "--"
                    self._generate_baseline_fact_sheet()
                    baseline_status = "Loaded"
                    self.gui.log_message(f"Baseline Linked & Analyzer Armed: {self.current_combo_key}", "#33ff99")
                    self.gui.log_message(f"SYSTEM: Baseline CSV -> {baseline_csv_path}", "#33ff99")
                else:
                    self.analyzer.set_context(None, [], track_length_m)
                    self._aura_baseline_steering_cache = None
                    self.baseline_fact_sheet = "No verified baseline data loaded."
                    self.optimal_lap_time_str = "Unavailable"
                    baseline_status = "Invalid"
                    self.gui.log_message("Baseline validation failed.", "#ffaa00")
            except Exception as e:
                self.gui.log_message(f"Baseline load failed: {e}", "#ff3333")
                baseline_status = "Invalid"
        else:
            if baseline_rel_path:
                self.gui.log_message(f"SYSTEM: Baseline registry entry found but file was not resolved: {baseline_rel_path}", "#ffaa00")
                if baseline_csv_path:
                    self.gui.log_message(f"SYSTEM: Last attempted baseline path: {baseline_csv_path}", "#ffaa00")
            else:
                self.gui.log_message(f"SYSTEM: No baseline registry entry for combo key: {self.current_combo_key}", "#ffaa00")
            self._aura_baseline_steering_cache = None
            self.gui.log_message("No baseline found. Telemetry active, but coaching disabled.", "#ffaa00")

        self._generate_track_knowledge_packet()
        try:
            self._maybe_reapply_team_reference_after_session_load()
        except Exception:
            pass
        try:
            self._maybe_ensure_team_combo_session(reason="session_context_ready")
        except Exception:
            pass
        self._refresh_progression_packet(reason="session_context_ready")
        self._refresh_weekend_engineer_packet(reason="session_context_ready")
        self.gui.update_track_session({
            "track_name": self.human_track_name,
            "car_name": self.current_car_name,
            "session_name": self.session_type,
            "baseline": baseline_status,
            "target_pace": pace_text if pace_text != "--" else "--",
        })

    def _generate_track_knowledge_packet(self):
        try:
            turns = list(getattr(self.analyzer, "active_turn_profiles", []) or [])
            if not turns:
                self.track_knowledge_packet = "No verified track knowledge packet available."
                return
            self.track_knowledge_packet = TrackKnowledgeBuilder.build_packet(
                track_name=self.human_track_name,
                target_lap_time=self.optimal_lap_time_str,
                turn_profiles=turns,
            )
        except Exception:
            self.track_knowledge_packet = "No verified track knowledge packet available."

    def _generate_baseline_fact_sheet(self):
        if self.analyzer.active_baseline_data is None:
            self.baseline_fact_sheet = "No verified baseline data loaded."
            self.track_knowledge_packet = "No verified track knowledge packet available."
            return
        facts = []
        if getattr(self, "optimal_lap_time_str", "Unavailable") != "Unavailable":
            facts.append(f"Target lap time: {self.optimal_lap_time_str}")
        for turn in self.analyzer.active_turn_profiles:
            line = f"[{turn['name']}]"
            if turn.get('entry_speed'):
                line += f" Entry {round(turn['entry_speed'])}mph | Min {round(turn.get('min_speed', 0))}mph | Exit {round(turn.get('exit_speed', 0))}mph"
            if turn.get('max_brake_pct') is not None: line += f" | Peak Brake {round(turn['max_brake_pct'])}%"
            if turn.get('gear_min') is not None: line += f" | Gear {turn['gear_min']}"
            if turn.get('mapping_confidence') == 'low': line += " (Low Conf)"
            facts.append(line)
        self.baseline_fact_sheet = " \n ".join(facts) if facts else "General telemetry loaded, no specific named corners mapped."

    def _is_race_session(self): return "race" in (self.session_type or "").lower()
    def _is_qual_session(self): return "qual" in (self.session_type or "").lower()

    def _is_race_session_context(self, tel=None):
        """Race detection that tolerates a short session_type hydration lag."""
        if self._is_race_session():
            return True
        try:
            current_tel = tel or {}
            sn = self._safe_scalar_int(current_tel.get("session_num", getattr(self, "last_session_num", -1)), -1)
            resolved = self._resolve_session_type_from_num(sn, fallback=getattr(self, "session_type", ""))
            return "race" in str(resolved or "").lower()
        except Exception:
            return False

    def _is_race_lap_one_context(self, tel=None, completed_laps=None, live_lap=None):
        """True while the Race start / first scored lap is still being established."""
        try:
            current_tel = tel or {}
            completed = self._safe_scalar_int(
                completed_laps if completed_laps is not None else current_tel.get("lap_completed", 0), 0
            )
            lap = self._safe_scalar_int(
                live_lap if live_lap is not None else current_tel.get("lap", 0), 0
            )
            return bool(
                self._is_race_session_context(current_tel)
                and completed <= 1
                and lap <= 2
                and not bool(current_tel.get("on_pit_road", False))
            )
        except Exception:
            return False

    def _clear_false_race_outlap_state(self, tel=None, *, reason="race_lap_one"):
        """Undo defensive out-lap suppression when it accidentally arms at race launch."""
        try:
            if not self._is_race_lap_one_context(tel):
                return False
            if not (bool(getattr(self, "out_lap_active", False)) or bool(getattr(self, "skip_next_lap_analysis", False))):
                return False
            self.out_lap_active = False
            self.skip_next_lap_analysis = False
            self.reset_pending = False
            self.out_lap_start_lap = None
            self.out_lap_start_completed_laps = None
            try:
                self.gui.log_message(f"SYSTEM: Race Lap 1 kept live; false out-lap suppression cleared ({reason}).", "#33ff99")
            except Exception:
                pass
            return True
        except Exception:
            return False


    def _build_pre_race_rundown_line(self):
        focus_turn = None
        with self.data_lock:
            if self.school_focus:
                focus_turn = self.school_focus.get("turn_name")
        return RacecraftAdvisor.build_pre_race_briefing(
            track_name=self.human_track_name,
            live_packet=self._build_live_status_packet(),
            track_knowledge_packet=self.track_knowledge_packet,
            progression_packet=self.progression_packet,
            current_focus_turn=focus_turn,
        )

    def _flavor_state(self):
        try:
            if not isinstance(getattr(self, "_flavor_event_state", None), dict):
                self._flavor_event_state = {}
            return self._flavor_event_state
        except Exception:
            self._flavor_event_state = {}
            return self._flavor_event_state

    def _event_journal_meta(self):
        return {
            "combo_key": getattr(self, "current_combo_key", "unknown"),
            "track_key": getattr(self, "current_track_key", "unknown"),
            "track_name": getattr(self, "human_track_name", "the track"),
            "session_type": getattr(self, "session_type", "Unknown"),
            "session_num": getattr(self, "last_session_num", -1),
            "position": getattr(self, "last_confirmed_position", None) or getattr(self, "raw_position", None),
            "start_position": getattr(self, "session_start_position", None),
        }

    def _event_journal_session_key(self):
        try:
            return self._progression_session_key()
        except Exception:
            try:
                return f"{self.current_combo_key}|{self.current_track_key}|{self.session_type}|session:{self.last_session_num}"
            except Exception:
                return "session"

    def _ensure_event_journal_session(self, reason="refresh", *, force=False):
        try:
            journal = getattr(self, "event_journal", None)
            if journal is None:
                return None
            return journal.start_session(self._event_journal_session_key(), self._event_journal_meta(), force=force)
        except Exception:
            return None

    def _record_event_journal(self, event_name, context=None, *, category="event", source="main", severity=None, spoken=None, spoken_text=None, candidate_text=None, accepted=None):
        try:
            journal = getattr(self, "event_journal", None)
            if journal is None:
                return None
            self._ensure_event_journal_session(reason=f"event:{event_name}")
            ctx = dict(context or {}) if isinstance(context, dict) else {}
            for k, v in self._event_journal_meta().items():
                ctx.setdefault(k, v)
            try:
                ctx.setdefault("session_key", self._event_journal_session_key())
            except Exception:
                pass
            return journal.record_event(
                event_name,
                ctx,
                category=category,
                source=source,
                severity=severity,
                spoken=spoken,
                spoken_text=spoken_text,
                candidate_text=candidate_text,
                accepted=accepted,
            )
        except Exception as exc:
            try:
                if bool(getattr(Config, "EVENT_JOURNAL_DEBUG_LOGS", False)):
                    self.gui.log_message(f"SYSTEM: Event Journal record failed [{event_name}] -> {type(exc).__name__} {exc}", "#ffaa00")
            except Exception:
                pass
            return None

    def _event_journal_packet(self, *, limit=20, include_events=True):
        try:
            journal = getattr(self, "event_journal", None)
            if journal is None:
                return {}
            self._ensure_event_journal_session(reason="packet")
            return journal.build_packet(limit=limit, include_events=include_events)
        except Exception:
            return {}

    def _event_journal_film_room_moments(self, *, limit=12):
        try:
            journal = getattr(self, "event_journal", None)
            if journal is None:
                return []
            self._ensure_event_journal_session(reason="film_room_moments")
            return journal.film_room_moments(limit=limit)
        except Exception:
            return []

    def _emit_flavor_event(self, event_name, context=None, *, source="event"):
        """Bridge a detected main.py event into RadioFlavorEngine.

        main owns event detection. RadioFlavorEngine owns wording, cooldowns,
        and dedupe. Event Journal records the moment; it does not influence
        whether the call is selected or spoken.
        """
        try:
            engine = getattr(self, "radio_flavor", None)
            if engine is None or not hasattr(engine, "on_event"):
                self._record_event_journal(event_name, context, category="flavor_trigger", source=source, spoken=False, accepted=False)
                return False
            ctx = dict(context or {}) if isinstance(context, dict) else {}
            ctx.setdefault("now", time.time())
            call = engine.on_event(str(event_name or ""), ctx)
            emitted = self._emit_flavor_call(call, source=source) if call else False
            self._record_event_journal(
                event_name,
                ctx,
                category="flavor_trigger",
                source=source,
                spoken=bool(emitted),
                accepted=bool(emitted),
                spoken_text=(str(getattr(call, "text", "") or "") if emitted else ""),
                candidate_text=(str(getattr(call, "text", "") or "") if call else ""),
            )
            return bool(emitted)
        except Exception as e:
            try:
                self.gui.log_message(f"SYSTEM: Flavor event failed [{event_name}] -> {type(e).__name__} {e}", "#ffaa00")
            except Exception:
                pass
            self._record_event_journal(event_name, context, category="flavor_trigger", source=source, spoken=False, accepted=False)
            return False

    def _current_field_size(self):
        """Best-effort current grid/field size from DriverInfo. No telemetry side effects."""
        try:
            info = self.telemetry.get_session_info() if hasattr(self.telemetry, "get_session_info") else {}
            drivers = (((info or {}).get("DriverInfo") or {}).get("Drivers") or [])
            count = 0
            for row in drivers:
                if not isinstance(row, dict):
                    continue
                try:
                    if bool(row.get("IsPaceCar", False)):
                        continue
                except Exception:
                    pass
                name = str(row.get("UserName") or row.get("Name") or "").strip().lower()
                if name in {"", "pace car", "safety car"}:
                    continue
                count += 1
            return count if count > 0 else 0
        except Exception:
            return 0

    def _is_starting_in_last_three(self, field_size=None, start_position=None):
        try:
            size = int(field_size if field_size is not None else self._current_field_size() or 0)
            pos = int(start_position if start_position is not None else (self.session_start_position or self.raw_position or self.last_confirmed_position or 0))
            return bool(size >= 4 and pos > 0 and pos >= max(1, size - 2))
        except Exception:
            return False

    def _damage_context_from_tel(self, tel=None, *, reason=""):
        tel = tel if isinstance(tel, dict) else {}
        try:
            flags = self._safe_scalar_int(tel.get("flags", getattr(self, "last_flags", 0)), getattr(self, "last_flags", 0))
        except Exception:
            flags = self._safe_scalar_int(getattr(self, "last_flags", 0), 0)
        repair_active = bool(flags & IRSDK_FLAG_BITS.get("repair", 0))
        serviceable_active = bool(flags & IRSDK_FLAG_BITS.get("servicible", 0))
        black_active = bool(flags & IRSDK_FLAG_BITS.get("black", 0))
        damage_type = "repair flag" if repair_active else "serviceable black flag" if serviceable_active else "black flag" if black_active else "suspected damage"
        status = "repair_required" if repair_active else "service_required" if serviceable_active or black_active else "unknown"
        note = "Repair flag active; iRacing is requiring repairs." if repair_active else "Specific damage type is not exposed cleanly from live telemetry."
        return {
            "damage_status": status,
            "damage_type": damage_type,
            "repair_flag_active": repair_active,
            "serviceable_flag_active": serviceable_active,
            "black_flag_active": black_active,
            "damage_note": note,
            "reason": str(reason or ""),
        }

    def _queue_side_by_side_survived_flavor(self, tel, current_time, previous_spotter_state):
        try:
            if previous_spotter_state not in [2, 3, 4]:
                return
            if bool(tel.get("on_pit_road", False)):
                return
            state = self._flavor_state()
            state["pending_side_survived"] = {
                "queued_at": float(current_time),
                "lap": self._safe_scalar_int(tel.get("lap", self.last_lap_num), self.last_lap_num),
                "spotter_state": int(previous_spotter_state),
                "incident_count": self._safe_scalar_int(tel.get("incident_count", self.last_incident_count), self.last_incident_count),
            }
        except Exception:
            pass

    def _queue_incident_reset_flavor(self, tel, current_time, diff=0):
        try:
            if bool(tel.get("on_pit_road", False)):
                return
            state = self._flavor_state()
            state["pending_incident_reset"] = {
                "queued_at": float(current_time),
                "lap": self._safe_scalar_int(tel.get("lap", self.last_lap_num), self.last_lap_num),
                "diff": int(diff or 0),
                "speed_drop": round(max(0.0, float(getattr(self, "last_speed", 0.0) or 0.0) - self._safe_scalar_float(tel.get("speed", 0.0), 0.0)), 1),
            }
        except Exception:
            pass

    def _maybe_emit_passive_flavor_events(self, tel, current_time):
        """Low-priority flavor moments that should never alter core radio logic."""
        try:
            if getattr(self, "radio_flavor", None) is None:
                return
            tel = tel if isinstance(tel, dict) else {}
            state = self._flavor_state()
            lap = self._safe_scalar_int(tel.get("lap", self.last_lap_num), self.last_lap_num)

            # Deferred side-by-side reward: wait briefly so "Clear" spotter audio
            # has first rights. If the lane is still busy, _emit_flavor_call drops it.
            pending_side = state.get("pending_side_survived")
            if isinstance(pending_side, dict):
                age = current_time - float(pending_side.get("queued_at", current_time) or current_time)
                if 0.75 <= age <= 8.0:
                    emitted = self._emit_flavor_event(
                        "side_by_side_survived",
                        {"now": current_time, "lap": pending_side.get("lap"), "dedupe_key": f"flavor_side_survived_{pending_side.get('lap')}_{pending_side.get('spotter_state')}"},
                        source="side_by_side",
                    )
                    if emitted or age > 4.0:
                        state.pop("pending_side_survived", None)
                elif age > 8.0:
                    state.pop("pending_side_survived", None)

            # Deferred incident reset: core incident call still gets priority.
            pending_inc = state.get("pending_incident_reset")
            if isinstance(pending_inc, dict):
                age = current_time - float(pending_inc.get("queued_at", current_time) or current_time)
                if 1.25 <= age <= 8.0:
                    emitted = self._emit_flavor_event(
                        "incident_reset",
                        {"now": current_time, "lap": pending_inc.get("lap"), "dedupe_key": f"flavor_incident_reset_{pending_inc.get('lap')}_{int(float(pending_inc.get('queued_at', current_time)) // 10)}"},
                        source="incident_reset",
                    )
                    if emitted or age > 4.0:
                        state.pop("pending_incident_reset", None)
                elif age > 8.0:
                    state.pop("pending_incident_reset", None)

            on_pit = bool(tel.get("on_pit_road", False))
            speed = self._safe_scalar_float(tel.get("speed", 0.0), 0.0)
            is_on_track = bool(tel.get("is_on_track", False))
            if on_pit and speed < 1.0 and not bool(getattr(self, "race_finished", False)) and self.session_context_ready:
                started = float(state.get("pit_idle_started_at", current_time) or current_time)
                state["pit_idle_started_at"] = started
                initial_delay = float(getattr(Config, "RADIO_FLAVOR_PIT_INITIAL_DELAY_SEC", 1.8) or 1.8)
                ready_delay = float(getattr(Config, "RADIO_FLAVOR_PIT_READY_DELAY_SEC", 6.0) or 6.0)
                long_delay = float(getattr(Config, "RADIO_FLAVOR_PIT_LONG_DELAY_SEC", 120.0) or 120.0)
                if not state.get("pit_initial_hello_emitted") and (current_time - started) >= initial_delay:
                    session_key = str(getattr(self, "current_session_identity_key", "") or getattr(self, "last_session_num", "session") or "session")
                    if self._emit_flavor_event(
                        "pit_initial_hello",
                        {
                            "now": current_time,
                            "lap": lap,
                            "pit_idle_started_at": started,
                            "session_key": session_key,
                            "session_type": getattr(self, "session_type", "Session"),
                            "track": getattr(self, "human_track_name", "the track"),
                            "combo_key": getattr(self, "current_combo_key", "unknown"),
                        },
                        source="pit_initial_hello",
                    ):
                        state["pit_initial_hello_emitted"] = True
                if not state.get("pit_idle_ready_emitted") and (current_time - started) >= ready_delay:
                    if self._emit_flavor_event("pit_idle_ready", {"now": current_time, "lap": lap, "pit_idle_started_at": started}, source="pit_idle"):
                        state["pit_idle_ready_emitted"] = True
                if not state.get("pit_idle_long_emitted") and (current_time - started) >= long_delay:
                    if self._emit_flavor_event("pit_idle_long", {"now": current_time, "lap": lap, "pit_idle_started_at": started}, source="pit_idle_long"):
                        state["pit_idle_long_emitted"] = True
            elif is_on_track and speed > 5.0:
                state.pop("pit_idle_started_at", None)
                state.pop("pit_idle_ready_emitted", None)
                state.pop("pit_idle_long_emitted", None)

            if bool(getattr(self, "race_finished", False)) and speed < 1.0:
                finish_at = float(state.get("race_finish_spoken_at", getattr(self, "checkered_seen_time", current_time) or current_time) or current_time)
                delay = float(getattr(Config, "RADIO_FLAVOR_POST_RACE_IDLE_DELAY_SEC", 12.0) or 12.0)
                if not state.get("post_race_idle_emitted") and (current_time - finish_at) >= delay:
                    if self._emit_flavor_event("post_race_idle", {"now": current_time, "lap": lap}, source="post_race_idle"):
                        state["post_race_idle_emitted"] = True
        except Exception:
            pass

    def _flavor_target_status_from_progress(self, progress_line=""):
        probe = str(progress_line or "").strip().lower()
        if not probe:
            return ""
        if any(k in probe for k in ("passed", "matched", "fixed", "clean on", "good fix")):
            return "passed"
        if any(k in probe for k in ("improved", "better", "cleaner", "moving the right way")):
            return "improved"
        if any(k in probe for k in ("failed", "missed", "lost", "slipped away")):
            return "failed"
        if any(k in probe for k in ("maintained", "same issue", "same at", "keep working")):
            return "maintained"
        return ""

    def _current_session_lap_records(self, *, session_contains=None):
        try:
            current_uid = str(self._progression_session_key() or "")
        except Exception:
            current_uid = ""
        out = []
        for lap in list(getattr(self, "lap_memory", []) or []):
            if not isinstance(lap, dict):
                continue
            if current_uid and str(lap.get("session_uid") or "") != current_uid:
                continue
            if session_contains:
                st = str(lap.get("session_type") or "").lower()
                if str(session_contains).lower() not in st:
                    continue
            out.append(lap)
        return out

    def _field_size_estimate(self):
        try:
            info = self.telemetry.safe_get("DriverInfo", {}) or {}
            drivers = info.get("Drivers", []) if isinstance(info, dict) else []
            rows = []
            for d in drivers if isinstance(drivers, list) else []:
                if not isinstance(d, dict):
                    continue
                name = str(d.get("UserName") or d.get("UserID") or "").strip().lower()
                car_idx = self._safe_scalar_int(d.get("CarIdx", -1), -1)
                if car_idx < 0 or "pace car" in name or "safety" in name:
                    continue
                rows.append(car_idx)
            if rows:
                return len(set(rows))
        except Exception:
            pass
        try:
            arr = self.telemetry.safe_get("CarIdxBestLapTime", []) or []
            return len(arr) if hasattr(arr, "__len__") else 0
        except Exception:
            return 0

    def _build_qual_finish_context(self, position):
        ctx = {}
        try:
            laps = self._current_session_lap_records(session_contains="qual")
            if not laps:
                laps = self._current_session_lap_records()
            valid = []
            for lap in laps:
                if not bool(lap.get("lap_valid", True)):
                    continue
                sec = self._safe_scalar_float(lap.get("lap_time_seconds", 0.0), 0.0)
                if sec > 1.0:
                    valid.append((sec, lap))
            best_sec = None
            best_row = None
            if valid:
                best_sec, best_row = min(valid, key=lambda x: x[0])
            pb = 0.0
            try:
                rec = self._personal_best_delta_record()
                pb = self._safe_scalar_float((rec or {}).get("best_lap_seconds", 0.0), 0.0) if isinstance(rec, dict) else 0.0
            except Exception:
                pb = 0.0
            if pb <= 1.0:
                try:
                    progression = self._parse_packet_json(getattr(self, "progression_packet", "{}"))
                    pb = self._safe_scalar_float(progression.get("best_lap_seconds", 0.0), 0.0)
                except Exception:
                    pb = 0.0
            ctx.update({
                "qual_best_lap_seconds": round(float(best_sec), 3) if best_sec and best_sec > 1.0 else None,
                "self_reference_lap_seconds": round(float(pb), 3) if pb and pb > 1.0 else None,
                "qual_personal_best": bool(best_row and best_row.get("personal_best")),
                "no_valid_lap": not bool(best_sec and best_sec > 1.0),
                "field_size": self._field_size_estimate(),
                "qual_valid_lap_count": len(valid),
            })
        except Exception:
            ctx.update({"no_valid_lap": True, "field_size": self._field_size_estimate()})
        return ctx

    def _build_review_pending_target(self):
        return {
            "turn_name": "Fresh live coaching pending",
            "root_cause_stage": "Needs one more completed lap",
            "technique_synthesis": "I need one more completed lap after film room or replay review before I can give you fresh live coaching again.",
            "time_loss_seconds": 0.0,
            "visible_loss_stage": "--",
            "target_pace_text": (self._estimate_target_band(self.optimal_lap_time_str) or "--").title(),
            "confidence": "Waiting for new lap",
        }

    def _find_turn_def_by_query(self, turn_query):
        raw = str(turn_query or "").lower()
        norm = re.sub(r"[^a-z0-9]+", "", raw)
        if not norm:
            return None

        turns = self._current_turns_for_map()
        explicit_num = None
        try:
            explicit_num = self._extract_turn_number(raw)
        except Exception:
            explicit_num = None
        if explicit_num is None:
            explicit = re.search(r"(?:turn|t)?(\d+[a-z]?)", norm)
            if explicit:
                try:
                    explicit_num = int(re.sub(r"[^0-9]", "", explicit.group(1)) or "0")
                except Exception:
                    explicit_num = None

        if explicit_num is not None:
            token = str(explicit_num)
            word = self._voice_number_word(explicit_num)
            exact_aliases = {f"turn{token}", f"t{token}", token, f"corner{token}"}
            if word:
                exact_aliases.update({f"turn{word}", f"t{word}", f"corner{word}"})
            for turn in turns:
                name = str(turn.get("name", ""))
                aliases = {
                    re.sub(r"[^a-z0-9]+", "", name.lower()),
                    re.sub(r"[^a-z0-9]+", "", name.lower().replace("turn", "t")),
                    re.sub(r"[^a-z0-9]+", "", name.lower().replace("corner", "turn")),
                }
                if aliases.intersection(exact_aliases):
                    return turn
                m = re.search(r"\b(?:turn|t|corner)\s*(\d{1,2})\b", name.lower())
                if m:
                    try:
                        if int(m.group(1)) == int(explicit_num):
                            return turn
                    except Exception:
                        pass

        for turn in turns:
            name = str(turn.get("name", ""))
            aliases = [
                re.sub(r"[^a-z0-9]+", "", name.lower()),
                re.sub(r"[^a-z0-9]+", "", name.lower().replace("turn", "t")),
            ]
            if norm in aliases:
                return turn

        for turn in turns:
            name = str(turn.get("name", "")).lower()
            if name and name in raw:
                return turn
        return None

    def _lap_memory_pool(self):
        with self.data_lock:
            return list(self.session_lap_archive) + list(self.lap_memory)

    def _archive_current_session_laps(self):
        if not getattr(self, "lap_memory", None):
            return
        archived = []
        ctx = self._progression_context_for_key()
        event_identity = self._progression_event_identity(ctx)
        session_uid = self._progression_session_key(ctx=ctx)
        for mem in self.lap_memory:
            record = dict(mem)
            record.setdefault("combo_key", getattr(self, "current_combo_key", "unknown"))
            record.setdefault("track_key", getattr(self, "current_track_key", "unknown"))
            record.setdefault("session_num", self.last_session_num)
            record.setdefault("session_type", self.session_type)
            record.setdefault("session_uid", session_uid)
            record.setdefault("event_identity", event_identity)
            for _k, _v in event_identity.items():
                record.setdefault(f"iracing_{_k}", _v)
            record.setdefault("session_start_position", self.session_start_position)
            archived.append(record)
        self.session_lap_archive.extend(archived)
        if len(self.session_lap_archive) > 320:
            self.session_lap_archive = self.session_lap_archive[-320:]

    def _get_replay_session_context(self):
        replay_session_num = self._safe_scalar_int(self.telemetry.safe_get("ReplaySessionNum", -1), -1)
        replay_session_type = None
        try:
            session_info = self.telemetry.safe_get("SessionInfo", {}) or {}
            sessions = session_info.get("Sessions", []) if isinstance(session_info, dict) else []
            if sessions and 0 <= replay_session_num < len(sessions):
                replay_session_type = sessions[replay_session_num].get("SessionType")
        except Exception:
            replay_session_type = None
        if not replay_session_type:
            replay_session_type = self.session_type
        return replay_session_num, str(replay_session_type or "").lower()

    def _resolve_replay_jump_session_num(self, preferred_session_num=None):
        try:
            if preferred_session_num not in [None, "", -1]:
                return int(preferred_session_num)
        except Exception:
            pass
        try:
            replay_session_num, _replay_session_type = self._get_replay_session_context()
            if replay_session_num not in [None, "", -1]:
                return int(replay_session_num)
        except Exception:
            pass
        try:
            if self.last_session_num not in [None, "", -1]:
                return int(self.last_session_num)
        except Exception:
            pass
        return 0

    def _filter_laps_for_replay_context(self, laps, replay_time=None):
        laps = list(laps or [])
        if not laps:
            return []
        replay_session_num, replay_session_type = self._get_replay_session_context()
        by_num = [l for l in laps if l.get("session_num") == replay_session_num]
        if by_num:
            return by_num
        by_type = [l for l in laps if str(l.get("session_type", "")).lower() == replay_session_type]
        if by_type:
            return by_type
        if replay_time not in [None, 0]:
            timed = [l for l in laps if l.get("lap_start_session_time") is not None or l.get("lap_end_session_time") is not None]
            if timed:
                def dist(rec):
                    st = rec.get("lap_start_session_time")
                    en = rec.get("lap_end_session_time")
                    anchors = [float(v) for v in [st, en] if v is not None]
                    return min([abs(float(replay_time) - a) for a in anchors], default=999999.0)
                timed.sort(key=dist)
                best = dist(timed[0])
                if best < 20.0:
                    preferred_type = str(timed[0].get("session_type", "")).lower()
                    preferred_num = timed[0].get("session_num")
                    scoped = [l for l in laps if l.get("session_num") == preferred_num] if preferred_num not in [None, -1] else []
                    if scoped:
                        return scoped
                    scoped = [l for l in laps if str(l.get("session_type", "")).lower() == preferred_type]
                    if scoped:
                        return scoped
        return laps

    def _find_lap_memory_record(self, lap_number, replay_time=None, session_num=None, session_type=None):
        try:
            lap_number = int(lap_number)
        except Exception:
            return None
        pool = self._lap_memory_pool()
        if session_num in [None, -1] and session_type in [None, ""]:
            scoped = self._filter_laps_for_replay_context(pool, replay_time=replay_time)
        else:
            scoped = []
            if session_num not in [None, -1]:
                scoped = [m for m in pool if m.get("session_num") == session_num]
            if not scoped and session_type:
                scoped = [m for m in pool if str(m.get("session_type", "")).lower() == str(session_type).lower()]
            if not scoped:
                scoped = pool

        def _lap_field_match(record, field_name):
            try:
                return int(record.get(field_name, -9999)) == lap_number
            except Exception:
                return False

        matches = [m for m in scoped if _lap_field_match(m, "lap")]
        # If a replay/SDK action references the raw iRacing lap number, still
        # allow it, but display-lap numbering remains the primary Film Room
        # contract after an out-lap.
        if not matches:
            matches = [m for m in scoped if _lap_field_match(m, "sim_lap") or _lap_field_match(m, "iracing_lap")]
        if not matches and scoped is not pool:
            matches = [m for m in pool if _lap_field_match(m, "lap")]
            if not matches:
                matches = [m for m in pool if _lap_field_match(m, "sim_lap") or _lap_field_match(m, "iracing_lap")]
        if not matches:
            return None
        if replay_time not in [None, 0]:
            def key(rec):
                anchors = [rec.get("lap_start_session_time"), rec.get("lap_end_session_time"), rec.get("lap_apex_session_time")]
                dists = [abs(float(replay_time) - float(v)) for v in anchors if v is not None]
                return min(dists) if dists else 999999.0
            matches.sort(key=key)
            return matches[0]
        return matches[-1]

    def _jump_to_lap_memory_record(self, record, anchor="start"):
        if not record:
            return False, "That lap is not captured in memory yet."
        target_time = record.get("lap_start_session_time") if anchor == "start" else record.get("lap_apex_session_time")
        if target_time is None:
            target_time = record.get("lap_start_session_time") or record.get("lap_end_session_time")
        if target_time is None:
            df = record.get("lap_df")
            if df is not None and not df.empty and "session_time" in df.columns:
                try:
                    target_time = float(df["session_time"].astype(float).iloc[0])
                except Exception:
                    target_time = None
        if target_time is None:
            return False, "I couldn't resolve a replay anchor for that lap."
        session_num = self._resolve_replay_jump_session_num(record.get("session_num"))
        ok, msg = self.telemetry.replay_jump_to_session_time(session_num, float(target_time))
        if ok:
            lap_no = record.get("lap", "--")
            return True, f"Jumped to lap {lap_no}."
        return ok, msg

    def _jump_to_best_lap_record(self):
        replay_time = self._safe_scalar_float(self.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
        valid_laps = [l for l in self._filter_laps_for_replay_context(self._lap_memory_pool(), replay_time=replay_time) if l.get("lap_time_seconds") and l.get("lap_time_seconds") > 0]
        if not valid_laps:
            return False, "No captured lap is available yet for best-lap jump."
        clean_laps = [l for l in valid_laps if not l.get("incidents")]
        target_laps = clean_laps if clean_laps else valid_laps
        best_lap = min(target_laps, key=lambda x: x["lap_time_seconds"])
        return self._jump_to_lap_memory_record(best_lap, anchor="start")

    def _find_adjacent_incident_marker(self, replay_time=None):
        markers = []
        for mem in self._filter_laps_for_replay_context(self._lap_memory_pool(), replay_time=replay_time):
            for marker in mem.get("incident_markers") or []:
                markers.append(dict(marker))
        if not markers:
            return None
        if replay_time is not None and replay_time > 0:
            try:
                return min(
                    [m for m in markers if m.get("session_time") is not None],
                    key=lambda m: abs(float(m.get("session_time")) - float(replay_time)),
                    default=None,
                )
            except Exception:
                pass
        return markers[-1]

    def _jump_to_turn_center(self, turn_query):
        turn_def = self._find_turn_def_by_query(turn_query)
        if not turn_def:
            return False, f"I couldn't resolve {turn_query}."
        replay_time = self._safe_scalar_float(self.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
        target_df, mapped_lap, is_exact, dt, match_record, match_conf = self._find_lap_for_replay_time(replay_time)
        if match_record is None and mapped_lap >= 0:
            match_record = self._find_lap_memory_record(mapped_lap, replay_time=replay_time)
        if target_df is None and match_record is not None:
            target_df = match_record.get("lap_df")
        if target_df is None or target_df.empty or "session_time" not in target_df.columns or "lap_dist_pct" not in target_df.columns:
            return False, "I don't have a confident replay lap match to target that turn."
        start = float(turn_def.get("start", 0.0))
        end = float(turn_def.get("end", start))
        apex = float(turn_def.get("apex_center", turn_def.get("apex", start)))
        if end >= start:
            seg = target_df[(target_df["lap_dist_pct"] >= start) & (target_df["lap_dist_pct"] <= end)].copy()
        else:
            seg = target_df[(target_df["lap_dist_pct"] >= start) | (target_df["lap_dist_pct"] <= end)].copy()
        if seg.empty:
            return False, f"I matched lap {mapped_lap}, but I couldn't isolate {turn_def.get('name', 'that turn')} inside it."
        try:
            idx = (seg["lap_dist_pct"].astype(float) - apex).abs().idxmin()
            row = seg.loc[idx]
            target_time = float(row["session_time"])
        except Exception:
            try:
                target_time = float(seg["session_time"].astype(float).iloc[0])
            except Exception:
                return False, "I couldn't resolve a replay anchor inside that turn."
        session_num = self._resolve_replay_jump_session_num(match_record.get("session_num") if match_record else None)
        ok, msg = self.telemetry.replay_jump_to_session_time(session_num, target_time)
        if ok:
            lap_text = mapped_lap if mapped_lap >= 0 else "--"
            return True, f"Jumped to {turn_def.get('name', 'that turn')} on lap {lap_text}."
        return ok, msg


    def _emit_pre_race_calls(self, tel, current_time):
        if not self.ai or not self._is_race_session() or self.race_finished:
            return
        green_is_out = bool(tel['flags'] & 0x0004)
        if green_is_out:
            self.green_seen = True
            return
        if self.green_seen:
            return

        countdown_to_start = self._safe_scalar_float(
            self.telemetry.safe_get('SessionTimeRemain', self.session_time_remain or 0.0),
            self.session_time_remain or 0.0,
        )
        countdown_valid = countdown_to_start > 0.0

        if tel['is_on_track'] and not self.pre_race_formation_called:
            if tel['speed'] > 5 or (countdown_valid and countdown_to_start <= 120.0):
                line = self.ai.build_pre_race_line("race")
                self.gui.log_message(f"VALOR (Pre Race): {line}", "#00ffcc")
                self.audio.speak(
                    line,
                    self.ai.client,
                    priority=2,
                    dedupe_key="pre_race_formation",
                    min_gap_sec=Config.PRE_RACE_CALL_COOLDOWN_SEC,
                    max_age_sec=getattr(Config, "PRE_RACE_AUDIO_MAX_AGE_SEC", 45.0),
                    category="coaching",
                )
                self.pre_race_formation_called = True

        rundown_window_hit = countdown_valid and 0.0 < countdown_to_start <= 45.0
        rundown_fallback_hit = self.pre_race_formation_called and tel['is_on_track'] and tel['speed'] > 15
        if not self.pre_race_rundown_called and tel['is_on_track'] and (rundown_window_hit or rundown_fallback_hit):
            line = self._build_pre_race_rundown_line()
            self.gui.log_message(f"VALOR (Rundown): {line}", "#00ffcc")
            self.audio.speak(
                line,
                self.ai.client,
                priority=2,
                dedupe_key="pre_race_rundown",
                min_gap_sec=Config.PRE_RACE_CALL_COOLDOWN_SEC,
                max_age_sec=getattr(Config, "PRE_RACE_AUDIO_MAX_AGE_SEC", 45.0),
                category="coaching",
            )
            self.pre_race_rundown_called = True

        if (
            tel['is_on_track']
            and not tel['on_pit_road']
            and tel['speed'] < 2.0
            and self.pre_race_formation_called
            and not self.pre_race_grid_ready_called
        ):
            field_size = self._current_field_size()
            start_pos = self.session_start_position or self.raw_position or self.last_confirmed_position or 0
            if self._is_starting_in_last_three(field_size=field_size, start_position=start_pos):
                emitted = self._emit_flavor_event(
                    "back_grid_ready",
                    {
                        "now": current_time,
                        "position": start_pos,
                        "field_size": field_size,
                        "session_key": str(getattr(self, "current_session_identity_key", "") or getattr(self, "last_session_num", "grid") or "grid"),
                    },
                    source="back_grid_ready",
                )
                if emitted:
                    self.pre_race_grid_ready_called = True
                    return
            line = self.ai.build_grid_ready_line("race")
            self.gui.log_message(f"VALOR (Grid Ready): {line}", "#00ffcc")
            self.audio.speak(
                line,
                self.ai.client,
                priority=2,
                dedupe_key="pre_race_grid_ready",
                min_gap_sec=Config.PRE_RACE_CALL_COOLDOWN_SEC,
                max_age_sec=getattr(Config, "PRE_RACE_AUDIO_MAX_AGE_SEC", 45.0),
                category="coaching",
            )
            self.pre_race_grid_ready_called = True

    def _build_finish_call(self, position):
        pos = position or self.raw_position or self.last_confirmed_position or 0
        try:
            engine = getattr(self, "radio_flavor", None)
            if engine is not None:
                finish_context = {
                    "now": time.time(),
                    "position": pos,
                    "start_position": self.session_start_position or pos,
                    "is_qual": self._is_qual_session(),
                    "is_race": self._is_race_session(),
                    "close_pressure": bool((self.last_b2_time or 99.0) > 0 and (self.last_b2_time or 99.0) <= 1.2),
                }
                if finish_context.get("is_qual"):
                    finish_context.update(self._build_qual_finish_context(pos))
                call = engine.on_finish(finish_context)
                if call and str(call.text or "").strip():
                    return str(call.text).strip()
        except Exception:
            pass
        delta = (self.session_start_position or pos) - pos
        if self._is_qual_session(): return self.ai.pick_phrase("qual_result").format(position=pos)
        if self._is_race_session():
            if pos <= 5 or delta >= 3: return self.ai.pick_phrase("race_result_good").format(position=pos)
            if pos <= 12 or delta >= 0: return self.ai.pick_phrase("race_result_neutral").format(position=pos)
            return self.ai.pick_phrase("race_result_bad").format(position=pos)
        return "Checkered flag."

    def _mark_checkered_seen(self, tel, current_time):
        self.checkered_seen = True
        self.checkered_seen_time = current_time
        self.checkered_reference_lap = tel['lap']
        self.checkered_seen_lap_pct = self._safe_scalar_float(tel.get('lap_dist_pct', 0.0), 0.0)
        # If checkered is raised at the same moment as the player's line
        # crossing, there may not be another crossing for _maybe_finalize_* to
        # observe. Remember that the finish crossing has effectively happened,
        # but still let the deferred LLT resolver finish the lap before the
        # result call/finalization.
        try:
            pct = self._safe_scalar_float(tel.get('lap_dist_pct', 0.0), 0.0)
            last_cross_wall = float(getattr(self, "last_lap_completed_wall_time", 0.0) or 0.0)
            pending_lap = getattr(self, "_deferred_lap_info", None) is not None
            crossed_this_tick = bool(pending_lap or (pct <= 0.12 and last_cross_wall > 0 and (current_time - last_cross_wall) <= 4.0))
            if crossed_this_tick:
                self.finish_crossing_seen_after_checkered = True
                try:
                    self.gui.log_message("SYSTEM: Checkered arrived at line; finish held for final lap timing.", "#8899ff")
                except Exception:
                    pass
        except Exception:
            pass
        self.awaiting_player_finish_call = True
        self.gui.log_message("FLAG: Checkered", "white")

    def _maybe_finalize_race_finish(self, tel, current_time):
        if not self.awaiting_player_finish_call or self.finish_announcement_done:
            return
        curr_pct = self._safe_scalar_float(tel.get('lap_dist_pct', 0.0), 0.0)
        crossed_line_after_flag = self.last_lap_dist_pct > 0.92 and curr_pct < 0.08 and (current_time - self.checkered_seen_time) > 0.10
        player_finished = False
        if bool(getattr(self, "finish_crossing_seen_after_checkered", False)):
            player_finished = True
        elif tel['lap'] > self.checkered_reference_lap:
            player_finished = True
        elif crossed_line_after_flag:
            player_finished = True
        elif tel['on_pit_road'] and tel['speed'] < 1.0 and (current_time - self.checkered_seen_time) > 20.0:
            player_finished = True
        if not player_finished:
            return

        # Do not announce/finalize the result while the crossing lap is still
        # waiting for delayed LapLastLapTime. This is critical for qualifying
        # and race finishes: iRacing often raises checkered right at/just before
        # the line, while LLT settles a beat later. Finalizing before the
        # deferred lap resolves skips the last lap and can use a stale position.
        pending_lap = getattr(self, "_deferred_lap_info", None)
        if pending_lap is not None:
            try:
                pending_age = max(0.0, current_time - float((pending_lap or {}).get("wall_time", current_time) or current_time))
            except Exception:
                pending_age = 0.0
            max_wait = float(getattr(self, "lap_time_settle_max_sec", 3.0) or 3.0) + 0.75
            if pending_age <= max_wait:
                last_log = float(getattr(self, "_finish_waiting_for_lap_log_time", 0.0) or 0.0)
                if current_time - last_log > 1.0:
                    self._finish_waiting_for_lap_log_time = current_time
                    try:
                        self.gui.log_message(
                            "SYSTEM: Finish held until final lap time resolves at the line.",
                            "#8899ff",
                        )
                    except Exception:
                        pass
                return

        finish_call = self._build_finish_call(tel['position'])
        try:
            self._record_event_journal(
                "qual_result" if self._is_qual_session() else "race_finish" if self._is_race_session() else "finish",
                {
                    "lap": tel.get("lap"),
                    "session_time": tel.get("session_time") or self.telemetry.safe_get("SessionTime", None),
                    "position": tel.get("position"),
                    "start_position": self.session_start_position,
                    "field_size": self._current_field_size(),
                    "best_lap": self._safe_scalar_float(self.telemetry.safe_get("LapBestLapTime", 0.0), 0.0),
                },
                category="result",
                source="finish",
                severity="high",
                spoken=True,
                accepted=True,
                spoken_text=finish_call,
            )
        except Exception:
            pass
        self.race_finished = True
        self.awaiting_player_finish_call = False
        self.finish_announcement_done = True
        self.finish_crossing_seen_after_checkered = False
        try:
            state = self._flavor_state()
            state["race_finish_spoken_at"] = float(current_time)
            pos_for_result = self._safe_scalar_int(tel.get("position", self.raw_position or self.last_confirmed_position), 0)
            start_for_result = self._safe_scalar_int(getattr(self, "session_start_position", 0), 0)
            delta_for_result = (start_for_result - pos_for_result) if start_for_result and pos_for_result else 0
            self._last_race_result_for_film = {
                "position": pos_for_result,
                "start_position": start_for_result,
                "delta": delta_for_result,
                "good": bool(pos_for_result in [1, 2, 3] or delta_for_result >= 2),
                "bad": bool(delta_for_result <= -2 or (pos_for_result and pos_for_result > 12)),
                "session_type": self.session_type,
            }
        except Exception:
            pass
        try:
            self._finalize_progression_session(reason="race_finish")
        except Exception:
            pass
        self.audio.speak(finish_call, self.ai.client, priority=1, dedupe_key="finish_call", min_gap_sec=30.0)
        self.gui.log_message(f"VALOR (Finish): {finish_call}", "#00ffcc")


    def _decode_active_flags(self, flags_value):
        flags_value = self._safe_scalar_int(flags_value, 0)
        labels = []
        for key in IRSDK_FLAG_ACTIVE_ORDER:
            bit = IRSDK_FLAG_BITS.get(key, 0)
            if bit and (flags_value & bit):
                labels.append(IRSDK_FLAG_SPECS[key]["label"])
        return labels

    def _speak_flag_message(self, flag_key, *, client=None):
        spec = IRSDK_FLAG_SPECS.get(flag_key) or {}
        speech = str(spec.get("speech") or "").strip()
        if not speech:
            return False

        coaching_interrupt_flags = {
            "checkered", "red", "yellow", "yellow_waving", "caution", "caution_waving",
            "repair", "black", "furled", "disqualify", "dq_scoring_invalid",
        }
        return self._speak_tactical(
            speech,
            lane="flag",
            priority=float(spec.get("priority", 1.0)),
            max_age_sec=float(spec.get("max_age_sec", 3.0)),
            dedupe_key=f"flag_{flag_key}",
            min_gap_sec=float(spec.get("dedupe", 4.0)),
            interrupt_current=bool(spec.get("interrupt", False)),
            allow_over_coaching=flag_key in coaching_interrupt_flags,
            allow_over_ptt=False,
            client=client,
        )


    def _flavor_audio_status(self):
        try:
            qdepth = 0
            qfn = getattr(self.audio, "_queue_depth", None)
            if callable(qfn):
                qdepth = int(qfn() or 0)
            current_cat = str(getattr(self.audio, "current_audio_category", "idle") or "idle").strip().lower()
            return {
                "speaking": bool(getattr(self.audio, "is_speaking", False)),
                "queue_depth": qdepth,
                "current_category": current_cat,
            }
        except Exception:
            return {"speaking": bool(getattr(self.audio, "is_speaking", False)), "queue_depth": 0, "current_category": "unknown"}

    def _flavor_audio_is_busy(self):
        status = self._flavor_audio_status()
        return bool(status.get("speaking")) or int(status.get("queue_depth") or 0) > 0

    def _flavor_queue_limit_for_call(self, call):
        try:
            category = str(getattr(call, "category", "") or "").lower()
            base = int(getattr(Config, "RADIO_FLAVOR_MAX_QUEUE_DEPTH", 2) or 2)
            critical = int(getattr(Config, "RADIO_FLAVOR_MAX_QUEUE_DEPTH_BEHIND_CRITICAL", 1) or 1)
            if category in {"pit_idle_ready", "pit_idle_long", "pit_exit", "post_race_idle", "film_room_opened", "film_room_good", "film_room_bad"}:
                return max(1, base), max(1, critical)
            return max(0, base if base >= 0 else 0), max(0, critical)
        except Exception:
            return 1, 1

    def _flavor_audio_can_queue(self, call):
        """Allow a tiny personality queue without letting flavor crowd radio safety calls."""
        try:
            if not bool(getattr(Config, "RADIO_FLAVOR_ENABLED", True)):
                return False
            status = self._flavor_audio_status()
            qdepth = int(status.get("queue_depth") or 0)
            current_cat = str(status.get("current_category") or "idle").lower()
            speaking = bool(status.get("speaking"))
            normal_limit, critical_limit = self._flavor_queue_limit_for_call(call)
            critical_cats = {"ptt", "spotter", "flag", "critical", "warning"}
            limit = critical_limit if speaking and current_cat in critical_cats else normal_limit
            return qdepth < int(limit)
        except Exception:
            return False

    def _release_flavor_candidate(self, call):
        try:
            engine = getattr(self, "radio_flavor", None)
            releaser = getattr(engine, "release_call", None)
            if callable(releaser):
                releaser(call)
        except Exception:
            pass

    def _emit_flavor_call(self, call, *, source="live"):
        """Queue one optional flavor call with a short, bounded personality lane.

        Flavor still loses to PTT, spotter, flags, and core coaching through
        priority and queue limits, but it is no longer an instant one-shot drop
        just because another short radio item is already playing.
        """
        try:
            if not call or not getattr(call, "text", None):
                return False
            if not bool(getattr(Config, "RADIO_FLAVOR_ENABLED", True)):
                return False
            spoken = str(call.text).strip()
            if not spoken:
                return False

            if not self._flavor_audio_can_queue(call):
                self._release_flavor_candidate(call)
                self._log_tactical_audio_event(
                    f"block:flavor_queue_full:{str(getattr(call, 'category', 'flavor'))}:{spoken}",
                    f"SYSTEM: Flavor skipped; radio queue is full: {spoken}",
                    "#666666",
                    min_gap_sec=1.0,
                )
                return False

            expires = max(
                float(getattr(call, "expires_sec", 3.0) or 3.0),
                float(getattr(Config, "RADIO_FLAVOR_MIN_EXPIRES_SEC", 6.0) or 6.0),
            )
            if str(getattr(call, "category", "") or "").lower() in {"pit_idle_ready", "pit_idle_long", "pit_exit"}:
                expires = max(expires, float(getattr(Config, "RADIO_FLAVOR_PIT_MIN_EXPIRES_SEC", 12.0) or 12.0))

            accepted = self.audio.speak(
                spoken,
                self.ai.client if self.ai else None,
                priority=float(getattr(call, "priority", 5.0) or 5.0),
                dedupe_key=str(getattr(call, "dedupe_key", "") or ""),
                min_gap_sec=float(getattr(call, "cooldown_sec", 45.0) or 45.0),
                max_age_sec=expires,
                category="flavor",
                cache_key=self._tactical_cache_key("flavor", spoken),
            )
            if accepted is False:
                self._release_flavor_candidate(call)
                try:
                    if str(source or "").lower() in {"racecraft", "white_flag", "incident_survived"}:
                        self._record_event_journal(
                            str(getattr(call, "category", "flavor") or "flavor"),
                            {"dedupe_key": str(getattr(call, "dedupe_key", "") or "")},
                            category="flavor_audio",
                            source=source,
                            spoken=False,
                            accepted=False,
                            candidate_text=spoken,
                        )
                except Exception:
                    pass
                return False
            self.gui.log_message(f"VALOR (Flavor): {spoken}", getattr(call, "log_color", "#66ddff"))
            try:
                if str(source or "").lower() in {"racecraft", "white_flag", "incident_survived"}:
                    self._record_event_journal(
                        str(getattr(call, "category", "flavor") or "flavor"),
                        {"dedupe_key": str(getattr(call, "dedupe_key", "") or "")},
                        category="flavor_audio",
                        source=source,
                        spoken=True,
                        accepted=True,
                        spoken_text=spoken,
                        candidate_text=spoken,
                    )
            except Exception:
                pass
            return True
        except Exception as e:
            try:
                self.gui.log_message(f"SYSTEM: Flavor call failed -> {type(e).__name__} {e}", "#ffaa00")
            except Exception:
                pass
            try:
                self._release_flavor_candidate(call)
            except Exception:
                pass
            return False

    def _flavor_fastest_status(self, lap_time_seconds):
        """Return conservative timing-sheet proof for fastest-lap flavor."""
        try:
            lap_time = self._safe_scalar_float(lap_time_seconds, 0.0)
            if lap_time <= 1.0:
                return {"is_fastest": False}
            best_laps = self.telemetry.safe_get("CarIdxBestLapTime", []) or []
            if not best_laps:
                return {"is_fastest": False}
            my_idx = self._safe_scalar_int(self.telemetry.safe_get("PlayerCarIdx", -1), -1)
            if my_idx < 0:
                return {"is_fastest": False}
            classes = self.telemetry.safe_get("CarIdxClass", []) or []
            my_class = self.driver_classes.get(my_idx, None)
            if my_class in [None, -1] and my_idx < len(classes):
                my_class = self._safe_scalar_int(classes[my_idx], -1)

            def _time_at(idx):
                try:
                    if idx == my_idx:
                        # iRacing may publish CarIdxBestLapTime a tick late at the line.
                        sdk_best = self._safe_scalar_float(best_laps[idx], 0.0) if idx < len(best_laps) else 0.0
                        if sdk_best > 1.0:
                            return min(float(sdk_best), float(lap_time))
                        return float(lap_time)
                    val = self._safe_scalar_float(best_laps[idx], 0.0) if idx < len(best_laps) else 0.0
                    return float(val) if 1.0 < val < 1000.0 else None
                except Exception:
                    return None

            timed_all = []
            timed_class = []
            n = len(best_laps)
            for idx in range(n):
                bt = _time_at(idx)
                if bt is None:
                    continue
                timed_all.append((idx, bt))
                other_class = self.driver_classes.get(idx, None)
                if other_class in [None, -1] and idx < len(classes):
                    other_class = self._safe_scalar_int(classes[idx], -1)
                if my_class not in [None, -1] and other_class == my_class:
                    timed_class.append((idx, bt))
            scope_rows = timed_class if len(timed_class) >= 2 else timed_all
            if len(scope_rows) < 2:
                return {"is_fastest": False}
            best_idx, best_time = min(scope_rows, key=lambda x: x[1])
            is_fastest = bool(best_idx == my_idx or lap_time <= best_time + 0.001)
            return {
                "is_fastest": bool(is_fastest),
                "scope": "class" if scope_rows is timed_class else "lobby",
                "field_count": len(scope_rows),
                "best_time": round(float(best_time), 3),
                "lap_time": round(float(lap_time), 3),
                "uncertain": bool(len(scope_rows) < 4),
            }
        except Exception:
            return {"is_fastest": False}

    def _build_lap_flavor_call(self, lap_record, focus_result=None, progress_line=""):
        try:
            engine = getattr(self, "radio_flavor", None)
            if engine is None:
                return None
            start_pos = lap_record.get("session_start_position") if isinstance(lap_record, dict) else None
            finish_pos = lap_record.get("position") if isinstance(lap_record, dict) else None
            delta = 0
            if isinstance(start_pos, int) and isinstance(finish_pos, int) and start_pos > 0 and finish_pos > 0:
                delta = start_pos - finish_pos
            target_turn = ""
            if isinstance(focus_result, dict):
                target_turn = str(focus_result.get("turn_name") or "").strip()
            target_improved = False
            try:
                probe = str(progress_line or "").lower()
                target_improved = any(k in probe for k in ("passed", "improved", "better", "good", "cleaner"))
            except Exception:
                target_improved = False
            ctx = {
                "now": time.time(),
                "lap": lap_record.get("lap"),
                "race_lap_index": lap_record.get("analyzed_lap_index", lap_record.get("lap")),
                "lap_time_seconds": lap_record.get("lap_time_seconds"),
                "lap_valid": bool(lap_record.get("lap_valid", True)),
                "incidents": lap_record.get("incidents") or [],
                "session_type": str(lap_record.get("session_type") or getattr(self, "session_type", "") or ""),
                "is_race": bool(
                    self._is_race_session()
                    or self._is_race_session_context({"session_num": lap_record.get("session_num", getattr(self, "last_session_num", -1))})
                    or ("race" in str(lap_record.get("session_type") or getattr(self, "session_type", "") or "").lower())
                ),
                "is_qual": bool(
                    self._is_qual_session()
                    or ("qual" in str(lap_record.get("session_type") or getattr(self, "session_type", "") or "").lower())
                ),
                "position": finish_pos,
                "start_position": start_pos,
                "position_delta": delta,
                "personal_best": bool(lap_record.get("personal_best", False)),
                "fastest_status": self._flavor_fastest_status(lap_record.get("lap_time_seconds")),
                "target_improved": bool(target_improved),
                "target_status": self._flavor_target_status_from_progress(progress_line),
                "target_streak": int(getattr(self, "same_target_turn_count", 0) or 0),
                "target_turn": target_turn,
            }
            calls = engine.on_lap_complete(ctx)
            if not calls and bool(getattr(Config, "RADIO_FLAVOR_DEBUG_LOGS", False)):
                try:
                    dbg = getattr(engine, "last_lap_debug", {}) or {}
                    reason = str(dbg.get("reason", "no_call"))
                    self.gui.log_message(
                        f"SYSTEM: Flavor lap check -> reason={reason}, session={dbg.get('session_type')}, is_race={dbg.get('is_race')}, lap={dbg.get('lap')}, race_index={dbg.get('race_lap_index')}, valid={dbg.get('valid')}, incidents={dbg.get('incidents')}, fastest={dbg.get('fastest')}, pb={dbg.get('personal_best')}, session_best={dbg.get('is_session_best')}",
                        "#666666"
                    )
                except Exception:
                    pass
            return calls[0] if calls else None
        except Exception as e:
            try:
                self.gui.log_message(f"SYSTEM: Lap flavor unavailable -> {type(e).__name__} {e}", "#ffaa00")
            except Exception:
                pass
            return None

    def _maybe_emit_white_flag_flavor(self, tel, current_time):
        try:
            engine = getattr(self, "radio_flavor", None)
            if engine is None:
                return False
            call = engine.on_white_flag({
                "now": current_time,
                "lap": tel.get("lap", self.last_lap_num),
                "position": self._canonical_display_position(tel),
                "ahead_gap": self.last_f2_time if self.last_f2_time and self.last_f2_time > 0 else None,
                "behind_gap": self.last_b2_time if self.last_b2_time and self.last_b2_time > 0 else None,
            })
            return self._emit_flavor_call(call, source="white_flag") if call else False
        except Exception:
            return False

    def _maybe_emit_incident_survived_flavor(self, tel, current_time):
        try:
            engine = getattr(self, "radio_flavor", None)
            if engine is None:
                return False
            call = engine.on_yellow_cleared({
                "now": current_time,
                "lap": tel.get("lap", self.last_lap_num),
                "incident_count": self._safe_scalar_int(tel.get("incident_count", self.last_incident_count), self.last_incident_count),
                "on_pit_road": bool(tel.get("on_pit_road", False)),
            })
            return self._emit_flavor_call(call, source="incident_survived") if call else False
        except Exception:
            return False

    def _build_flag_raise_events(self, new_flags):
        new_flags = self._safe_scalar_int(new_flags, 0)
        events = []
        suppressed = set()

        def _raised(key):
            return bool(new_flags & IRSDK_FLAG_BITS.get(key, 0))

        if _raised("checkered"):
            events.append("checkered")

        if _raised("dq_scoring_invalid"):
            events.append("dq_scoring_invalid")
            suppressed.update({"disqualify", "black", "servicible", "furled"})
        elif _raised("disqualify"):
            events.append("disqualify")
            suppressed.update({"black", "servicible", "furled"})

        if _raised("repair"):
            events.append("repair")
            suppressed.update({"black", "servicible"})
        elif _raised("furled"):
            events.append("furled")
            suppressed.add("black")
        elif _raised("servicible"):
            # iRacing can raise the serviceable/furled-black companion bit in
            # noisy ways. Keep it useful for the active flag log, but do not
            # create a spoken flag event unless a real black/repair/DQ flag is
            # also raised.
            suppressed.add("black")

        if _raised("black") and "black" not in suppressed:
            events.append("black")

        if _raised("red"):
            events.append("red")

        if _raised("caution_waving"):
            events.append("caution_waving")
            suppressed.update({"caution", "yellow_waving", "yellow"})
        elif _raised("caution"):
            events.append("caution")
            suppressed.update({"yellow_waving", "yellow"})

        if _raised("yellow_waving") and "yellow_waving" not in suppressed:
            events.append("yellow_waving")
            suppressed.add("yellow")
        elif _raised("yellow") and "yellow" not in suppressed:
            events.append("yellow")

        if _raised("green"):
            events.append("green")
        elif _raised("green_held"):
            events.append("green_held")

        if _raised("one_to_green"):
            events.append("one_to_green")
        if _raised("white"):
            events.append("white")
        if _raised("blue"):
            events.append("blue")
        if _raised("debris"):
            events.append("debris")
        if _raised("crossed"):
            events.append("crossed")
        if _raised("random_waving"):
            events.append("random_waving")
        if _raised("five_to_go"):
            events.append("five_to_go")
        if _raised("ten_to_go"):
            events.append("ten_to_go")

        deduped = []
        for key in events:
            if key not in deduped:
                deduped.append(key)
        return deduped

    def _is_pre_green_race_state(self, tel=None):
        try:
            if str(self.session_type or "").strip().lower() != "race":
                return False
            if self.race_finished or self.green_seen or self.checkered_seen:
                return False
            current_tel = tel or {}
            if bool(current_tel.get('on_pit_road', False)):
                return True
            if self.pre_race_formation_called and not self.pre_race_grid_ready_called:
                return True
            if self.pre_race_grid_ready_called:
                return True
            flags_val = self._safe_scalar_int(current_tel.get('flags', 0), 0)
            if flags_val & IRSDK_FLAG_BITS.get("one_to_green", 0):
                return True
            if self._safe_scalar_float(current_tel.get('speed', 0.0), 0.0) < 80.0 and self._safe_scalar_int(current_tel.get('lap_completed', 0), 0) <= 0:
                return True
        except Exception:
            return False
        return False

    def _should_suppress_flag_announcement(self, flag_key, tel=None):
        if not flag_key:
            return False
        key = str(flag_key or "").strip().lower()
        current_tel = tel or {}
        try:
            # Blue flags are useful once racing is live, but they are noisy during
            # pre-green, pit exit, and out-lap states. Keep this suppression narrow
            # so it cannot silence normal coaching or other race calls.
            if key == "blue":
                if self._is_pre_green_race_state(current_tel):
                    return True
                if bool(getattr(self, "out_lap_active", False)):
                    return True
                if bool(current_tel.get('on_pit_road', False)):
                    return True
                if self._is_race_session():
                    completed = self._safe_scalar_int(current_tel.get('lap_completed', 0), 0)
                    speed = self._safe_scalar_float(current_tel.get('speed', 0.0), 0.0)
                    if not bool(getattr(self, "green_seen", False)) and completed <= 0 and speed < 80.0:
                        return True

            if self._is_pre_green_race_state(current_tel):
                if key in {"black", "furled", "servicible", "repair", "disqualify", "dq_scoring_invalid"}:
                    return True
        except Exception:
            return False
        return False

    def _process_flag_update(self, tel, current_time):
        current_flags = self._safe_scalar_int(tel.get('flags', 0), 0)
        previous_flags = self._safe_scalar_int(self.last_flags, 0)
        if current_flags == previous_flags:
            if current_flags & IRSDK_FLAG_BITS["green"]:
                self.green_seen = True
            return

        new_flags = current_flags & ~previous_flags
        cleared_flags = previous_flags & ~current_flags
        self.last_flags = current_flags

        if current_flags & IRSDK_FLAG_BITS["green"]:
            self.green_seen = True

        active_labels = self._decode_active_flags(current_flags)
        raised_labels = self._decode_active_flags(new_flags)
        cleared_labels = self._decode_active_flags(cleared_flags)

        if raised_labels:
            self.gui.log_message(f"FLAG RAISED: {', '.join(raised_labels)}", "#ffaa00")
        if cleared_labels:
            self.gui.log_message(f"FLAG CLEARED: {', '.join(cleared_labels)}", "#888888")
        self.gui.log_message(
            f"FLAG STATE: {', '.join(active_labels) if active_labels else 'Clear'}",
            "#aaaaaa" if active_labels else "#666666",
        )

        try:
            yellow_bits = (
                IRSDK_FLAG_BITS.get("yellow", 0)
                | IRSDK_FLAG_BITS.get("yellow_waving", 0)
                | IRSDK_FLAG_BITS.get("caution", 0)
                | IRSDK_FLAG_BITS.get("caution_waving", 0)
            )
            if new_flags & yellow_bits and getattr(self, "radio_flavor", None) is not None:
                self.radio_flavor.note_yellow_started(
                    incident_count=self._safe_scalar_int(tel.get("incident_count", self.last_incident_count), self.last_incident_count),
                    now=current_time,
                )
            if (cleared_flags & yellow_bits) and not (current_flags & yellow_bits):
                self._maybe_emit_incident_survived_flavor(tel, current_time)
        except Exception:
            pass

        flag_events = self._build_flag_raise_events(new_flags)
        for flag_key in flag_events:
            if flag_key == "checkered":
                self._mark_checkered_seen(tel, current_time)
            spec = IRSDK_FLAG_SPECS.get(flag_key) or {}
            label = str(spec.get("label") or flag_key).strip()
            color = spec.get("color") or "white"
            if self._should_suppress_flag_announcement(flag_key, tel):
                self.gui.log_message(f"FLAG SUPPRESSED (pre-green): {label}", "#888888")
                continue
            if flag_key == "white" and self._maybe_emit_white_flag_flavor(tel, current_time):
                pass
            else:
                self._speak_flag_message(flag_key)
            if flag_key in {"repair", "servicible"}:
                try:
                    dmg_ctx = self._damage_context_from_tel(tel, reason=f"flag:{flag_key}")
                    dmg_ctx.update({"now": current_time, "lap": self._safe_scalar_int(tel.get("lap", self.last_lap_num), self.last_lap_num)})
                    self._emit_flavor_event("damage_detected", dmg_ctx, source="damage_detected")
                except Exception:
                    pass
            self.gui.log_message(f"FLAG: {label}", color)

    def _get_recent_avg_lap_seconds(self):
        recent_valid = []
        for lap in reversed(self.lap_memory):
            if lap.get("incidents"): continue
            sec = lap.get("lap_time_seconds")
            if sec is not None and sec > 1.0: recent_valid.append(sec)
            if len(recent_valid) >= 3: break
        if recent_valid:
            return round(sum(recent_valid) / len(recent_valid), 3)
        return "Unknown"

    def _build_live_status_packet(self):
        with self.data_lock:
            recent_avg = self._get_recent_avg_lap_seconds()
            best_lap_seconds = None
            last_lap_seconds = None
            try:
                valid_laps_for_status = [
                    l for l in list(getattr(self, "lap_memory", []) or [])
                    if isinstance(l, dict) and self._safe_scalar_float(l.get("lap_time_seconds", 0.0), 0.0) > 1.0
                ]
                if valid_laps_for_status:
                    best_lap_seconds = min(self._safe_scalar_float(l.get("lap_time_seconds", 0.0), 0.0) for l in valid_laps_for_status)
                    last_lap_seconds = self._safe_scalar_float(valid_laps_for_status[-1].get("lap_time_seconds", 0.0), 0.0)
            except Exception:
                best_lap_seconds = None
                last_lap_seconds = None
            focus_turn = None
            if self.school_focus:
                focus_turn = self.school_focus.get("turn_name")
            try:
                laps_remaining = self.telemetry.safe_get('SessionLapsRemainEx', None)
                if laps_remaining in [None, '', -1, 32767]:
                    laps_remaining = "Unknown"
            except Exception:
                laps_remaining = "Unknown"

            display_pos = self._canonical_display_position()
            start_pos = self.session_start_position if isinstance(self.session_start_position, int) and self.session_start_position > 0 else "Unknown"
            position_delta = "Unknown"
            if isinstance(start_pos, int) and start_pos > 0 and display_pos > 0:
                position_delta = start_pos - display_pos

            player_class = self.player_class_label
            if not player_class or str(player_class).lower() == "unknown":
                try:
                    my_idx = self._safe_scalar_int(self.telemetry.safe_get('PlayerCarIdx', -1), -1)
                    if my_idx not in [None, -1]:
                        player_class = self._class_label(self.driver_classes.get(my_idx, -1))
                except Exception:
                    player_class = self.player_class_label or "Unknown"

            ahead_ctx = dict(self.last_ahead_context or {})
            behind_ctx = dict(self.last_behind_context or {})
            live_status = {
                "track_name": self.human_track_name or "the track",
                "session_type": self.session_type,
                "position": display_pos or self.raw_position,
                "class_position": self._safe_scalar_int(self.telemetry.safe_get('PlayerCarClassPosition', 0), 0),
                "start_position": start_pos,
                "position_delta": position_delta,
                "current_lap": self.last_lap_num,
                "laps_remaining": laps_remaining,
                "target_lap_time": self.optimal_lap_time_str,
                "session_time_remaining_seconds": round(self.session_time_remain, 1) if self.session_time_remain else "Unknown",
                "traffic_state": self.traffic_grade,
                "player_class": player_class or "Unknown",
                "car_ahead": self.car_ahead_name,
                "car_ahead_class": self.car_ahead_class,
                "car_ahead_reason": ahead_ctx.get("reason", "unknown"),
                "car_ahead_same_class": bool(ahead_ctx.get("same_class", False)),
                "car_ahead_position_battle": bool(ahead_ctx.get("is_position_battle", False)),
                "car_ahead_lapped_context": bool(ahead_ctx.get("is_lapped_context", False)),
                "gap_to_car_ahead_seconds": round(self.last_f2_time, 2) if self.last_f2_time > 0 else "None",
                "gap_trend_ahead": self.gap_trend_ahead,
                "gap_delta_ahead_last_lap_seconds": round(float(self.gap_delta_ahead_last_lap), 2) if self.gap_delta_ahead_last_lap not in [None, ""] else 0.0,
                "car_behind": self.car_behind_name,
                "car_behind_class": self.car_behind_class,
                "car_behind_reason": behind_ctx.get("reason", "unknown"),
                "car_behind_same_class": bool(behind_ctx.get("same_class", False)),
                "car_behind_position_battle": bool(behind_ctx.get("is_position_battle", False)),
                "car_behind_lapped_context": bool(behind_ctx.get("is_lapped_context", False)),
                "gap_to_car_behind_seconds": round(self.last_b2_time, 2) if self.last_b2_time > 0 else "None",
                "gap_trend_behind": self.gap_trend_behind,
                "gap_delta_behind_last_lap_seconds": round(float(self.gap_delta_behind_last_lap), 2) if self.gap_delta_behind_last_lap not in [None, ""] else 0.0,
                "recent_avg_lap_time_seconds": recent_avg,
                "best_lap_seconds": round(float(best_lap_seconds), 3) if best_lap_seconds else "Unknown",
                "session_best_lap_seconds": round(float(best_lap_seconds), 3) if best_lap_seconds else "Unknown",
                "last_lap_seconds": round(float(last_lap_seconds), 3) if last_lap_seconds else "Unknown",
                "incident_count": self.last_incident_count,
                "weather_summary": self.current_weather_summary or "Unavailable",
                "track_wetness": self.telemetry.safe_get('TrackWetness', -1),
                "weather_declared_wet": self.telemetry.safe_get('WeatherDeclaredWet', False),
                "skies": (self.telemetry.get_session_info().get('WeekendInfo', {}) or {}).get('Skies', "Unknown") if hasattr(self.telemetry, 'get_session_info') else "Unknown",
                "air_temp_c": (self.telemetry.get_session_info().get('WeekendInfo', {}) or {}).get('TrackAirTemp', "Unknown") if hasattr(self.telemetry, 'get_session_info') else "Unknown",
                "track_temp_c": (self.telemetry.get_session_info().get('WeekendInfo', {}) or {}).get('TrackSurfaceTemp', "Unknown") if hasattr(self.telemetry, 'get_session_info') else "Unknown",
                "fuel_per_lap_avg": round(self.fuel_per_lap_avg, 3) if self.fuel_per_lap_avg else "Unknown",
                "focus_turn": focus_turn or "None",
                "pre_green_race_state": bool(self._is_pre_green_race_state(None)),
            }
            try:
                live_status.update(self._damage_context_from_tel({"flags": self.last_flags}, reason="live_packet"))
            except Exception:
                pass
        return json.dumps(live_status, default=str)

    def _display_lap_for_completed_lap(self, completed_lap):
        """Return the driver-facing lap number for completed-lap analysis.

        iRacing counts the pit drive-out as a completed lap in many online
        practice/qualifying contexts. Valor suppresses that drive-out, so the
        first full timed lap after pit exit should be shown and searchable as
        Lap 1 in the live UI and Film Room.
        """
        try:
            completed = int(completed_lap)
        except Exception:
            return completed_lap
        try:
            offset = int(getattr(self, "analysis_lap_number_offset", 0) or 0)
        except Exception:
            offset = 0
        if offset > 0:
            return max(1, completed - offset)
        return max(1, completed)

    def _film_room_display_lap_for_record(self, record, fallback=None):
        """Lap label Film Room should show to the driver.

        For replay review, matching iRacing's own lap number matters more than
        Valor's internal analysis-lap counter. Lap memory still keeps the internal
        `lap` for exact lookup, but Film Room UI/speech prefers `iracing_lap` /
        `sim_lap` when present so practice out-laps do not make the visible lap
        labels feel one lap off.
        """
        if not isinstance(record, dict):
            return fallback if fallback not in [None, "", "--"] else "--"
        for key in ("display_lap", "iracing_lap", "sim_lap"):
            val = record.get(key)
            if val not in [None, "", "--"]:
                return val
        val = record.get("lap")
        if val not in [None, "", "--"]:
            return val
        return fallback if fallback not in [None, "", "--"] else "--"

    def _film_room_record_for_analysis_lap(self, laps, lap_number):
        """Find a lap-memory record by Valor's internal analysis lap."""
        try:
            needle = int(lap_number)
        except Exception:
            return None
        for rec in list(laps or []):
            try:
                if int(rec.get("lap", -9999)) == needle:
                    return rec
            except Exception:
                continue
        return None

    def _with_film_room_display_laps(self, rows, replay_scoped_laps):
        """Copy semantic rows and add iRacing-facing lap labels for the UI.

        We keep the original best_turn_lap/worst_turn_lap fields untouched because
        they are the internal lookup anchors. New *_display_lap fields are only
        for labels/speech.
        """
        out = []
        for row in list(rows or []):
            if not isinstance(row, dict):
                continue
            r = dict(row)
            for src_key, dst_key in (("best_lap", "best_display_lap"), ("best_turn_lap", "best_display_lap"), ("worst_lap", "worst_display_lap"), ("worst_turn_lap", "worst_display_lap")):
                if r.get(dst_key) not in [None, "", "--"]:
                    continue
                rec = self._film_room_record_for_analysis_lap(replay_scoped_laps, r.get(src_key))
                if rec:
                    r[dst_key] = self._film_room_display_lap_for_record(rec, fallback=r.get(src_key))
            out.append(r)
        return out

    def _with_film_room_display_moment_laps(self, rows, replay_scoped_laps):
        out = []
        for row in list(rows or []):
            if not isinstance(row, dict):
                continue
            r = dict(row)
            rec = self._film_room_record_for_analysis_lap(replay_scoped_laps, r.get("lap"))
            if rec:
                r["display_lap"] = self._film_room_display_lap_for_record(rec, fallback=r.get("lap"))
            out.append(r)
        return out

    def _maybe_lock_outlap_lap_offset(self, completed_lap):
        """Lock the session lap display offset after the first drive-out only.

        This is intentionally conservative: if Valor has already captured a
        timed lap in this session, a later pit exit must not renumber the rest
        of the run.
        """
        try:
            if getattr(self, "lap_memory", None):
                return
            if int(getattr(self, "analysis_lap_number_offset", 0) or 0) > 0:
                return
            completed = int(completed_lap)
            if completed > 0:
                self.analysis_lap_number_offset = completed
                try:
                    self.gui.log_message(
                        f"SYSTEM: Out-lap offset locked at iRacing completed lap {completed}. First timed lap will display as Lap 1.",
                        "#8899ff",
                    )
                except Exception:
                    pass
        except Exception:
            pass

    def _outlap_completion_ready(self, tel, current_time):
        if not self.out_lap_active:
            return False

        current_completed = self._safe_scalar_int(tel.get('lap_completed', 0), 0)
        start_completed = getattr(self, "out_lap_start_completed_laps", None)
        try:
            if start_completed is not None and current_completed > int(start_completed):
                return True
        except Exception:
            pass

        # Fallback for SDK edge cases where LapCompleted is not reliable but
        # Lap advances after a pit drive-out. Do not require the car to spend an
        # entire timed lap in out-lap suppression.
        try:
            start_lap = int(getattr(self, "out_lap_start_lap", -9999))
            current_lap = self._safe_scalar_int(tel.get('lap', 0), 0)
            if current_lap > start_lap:
                return True
        except Exception:
            pass

        # Last-resort safety: if the car has been out long enough and is back
        # near the start/finish seam, clear the out-lap state instead of letting
        # it bleed through the first timed lap.
        outlap_elapsed = current_time - float(getattr(self, "last_pit_exit_time", current_time) or current_time)
        lap_pct = self._safe_scalar_float(tel.get('lap_dist_pct', 0.0), 0.0)
        return bool(outlap_elapsed >= getattr(Config, "OUTLAP_MIN_SECONDS", 12.0) and lap_pct <= 0.08)

    def _complete_outlap_transition_without_lapcompleted(self, tel, current_time, *, reason="live_lap_advanced"):
        """Finish practice/qualifying out-lap suppression when iRacing advances
        the live lap at the timing line but delays LapCompleted until the next
        full timed lap.

        Without this guard Valor can keep ``out_lap_active`` through the first
        actual timed lap, then suppress that real lap as if it were the drive-out.
        Race starts are excluded by design; the race Lap 1 guard handles those.
        """
        try:
            if not (bool(getattr(self, "out_lap_active", False)) or bool(getattr(self, "skip_next_lap_analysis", False))):
                return False
            if self._is_race_session_context(tel):
                return False
            if bool(tel.get("on_pit_road", False)) or not bool(tel.get("is_on_track", False)):
                return False

            current_completed = self._safe_scalar_int(tel.get("lap_completed", 0), 0)
            # If LapCompleted already advanced, let the existing crossing path
            # suppress the drive-out and lock the display offset.
            if getattr(self, "last_lap_completed_count", -1) not in [-1, None]:
                if current_completed > self._safe_scalar_int(getattr(self, "last_lap_completed_count", current_completed), current_completed):
                    return False

            elapsed = current_time - float(getattr(self, "last_pit_exit_time", current_time) or current_time)
            if elapsed < float(getattr(Config, "OUTLAP_MIN_SECONDS", 12.0) or 12.0):
                return False

            current_lap = self._safe_scalar_int(tel.get("lap", 0), 0)
            start_lap = getattr(self, "out_lap_start_lap", None)
            lap_pct = self._safe_scalar_float(tel.get("lap_dist_pct", 0.0), 0.0)
            prev_pct = self._safe_scalar_float(getattr(self, "last_lap_dist_pct", 0.0), 0.0)

            live_lap_advanced = False
            try:
                live_lap_advanced = start_lap is not None and current_lap > int(start_lap)
            except Exception:
                live_lap_advanced = False
            seam_crossed = bool(prev_pct > 0.85 and lap_pct < 0.15)

            if not (live_lap_advanced or seam_crossed):
                return False

            # This is the start of the first timed lap. Clear drive-out data and
            # set the crossing time so the following completed lap can resolve
            # with the correct derived/buffer timing.
            self.skip_next_lap_analysis = False
            self.out_lap_active = False
            self.reset_pending = False
            self.out_lap_start_lap = None
            self.out_lap_start_completed_laps = None
            self.current_lap_data = []
            self.lap_incident_events = []
            self.current_lap_incident_markers = []
            self.last_live_turn_feedback = None
            self.lap_is_valid = True
            self.traffic_grade = "Clear"
            self.live_focus_checkpoint_fired = False
            self.live_focus_lap_number = -1
            self.live_focus_turn_name = None
            self.last_crossing_session_time = self._safe_scalar_float(tel.get("session_time", 0.0), 0.0)
            self._last_current_lap_time = None
            self._last_current_lap_session_time = None
            for t in self.lap_triggers.values():
                t["fired"] = False
            try:
                self.gui.log_message(
                    f"SYSTEM: Out lap complete at timing line ({reason}). Lap 1 timing starts now; live coaching re-armed.",
                    "#33ff99",
                )
            except Exception:
                pass
            try:
                if self.ai:
                    self.trigger_outlap_complete_motivation()
            except Exception:
                pass
            return True
        except Exception as exc:
            try:
                self.gui.log_message(f"SYSTEM: Out-lap transition guard skipped: {type(exc).__name__} {exc}", "#ffaa00")
            except Exception:
                pass
            return False

    def _handle_live_combo_drift(self):
        if not self.session_context_ready: return False
        try:
            live = self._resolve_live_combo()
            if not live: return False
            if live["combo_key"] != self.current_combo_key or live["track_key"] != self.current_track_key:
                self.gui.log_message("SYSTEM: Combo change detected. Re-initializing session context.", "#ffaa00")
                self.perform_hard_session_reset(self.last_session_num, self.session_type)
                return True
        except Exception as e:
            self.gui.log_message(f"SYSTEM: Combo drift check error -> {e}", "#ff3333")
        return False

    def _class_label(self, class_id):
        if class_id in [None, -1]: return "Unknown"
        return str(class_id)

    def _local_lap_progress_delta(self, other_idx, my_idx, laps, dist_pcts):
        try:
            if other_idx in [None, -1] or my_idx in [None, -1]:
                return None
            if other_idx >= len(laps) or my_idx >= len(laps) or other_idx >= len(dist_pcts) or my_idx >= len(dist_pcts):
                return None
            other_lap = self._safe_scalar_int(laps[other_idx], 0)
            my_lap = self._safe_scalar_int(laps[my_idx], 0)
            other_pct = self._safe_scalar_float(dist_pcts[other_idx], 0.0)
            my_pct = self._safe_scalar_float(dist_pcts[my_idx], 0.0)
            delta = (other_lap + other_pct) - (my_lap + my_pct)
            while delta > 0.5:
                delta -= 1.0
            while delta < -0.5:
                delta += 1.0
            return float(delta)
        except Exception:
            return None

    def _racecraft_context(self, other_idx, my_idx, laps, dist_pcts, positions, class_positions, my_class):
        ctx = {
            "same_class": False,
            "raw_lap_diff": 0,
            "local_delta_laps": None,
            "class_pos_gap": None,
            "overall_pos_gap": None,
            "is_position_battle": False,
            "is_lapped_context": False,
            "is_multiclass_traffic": False,
            "reason": "unknown",
        }
        try:
            if other_idx in [None, -1] or my_idx in [None, -1]:
                ctx["reason"] = "no_other_car"
                return ctx

            other_class = self.driver_classes.get(other_idx, -1)
            same_class = (other_class == my_class and my_class not in [None, -1])
            my_lap = self._safe_scalar_int(laps[my_idx], 0) if my_idx < len(laps) else 0
            other_lap = self._safe_scalar_int(laps[other_idx], 0) if other_idx < len(laps) else 0
            raw_lap_diff = other_lap - my_lap
            local_delta = self._local_lap_progress_delta(other_idx, my_idx, laps, dist_pcts)
            my_class_pos = self._safe_scalar_int(class_positions[my_idx], -1) if my_idx < len(class_positions) else -1
            other_class_pos = self._safe_scalar_int(class_positions[other_idx], -1) if other_idx < len(class_positions) else -1
            my_pos = self._safe_scalar_int(positions[my_idx], -1) if my_idx < len(positions) else -1
            other_pos = self._safe_scalar_int(positions[other_idx], -1) if other_idx < len(positions) else -1
            class_pos_gap = (other_class_pos - my_class_pos) if (same_class and my_class_pos > 0 and other_class_pos > 0) else None
            overall_pos_gap = (other_pos - my_pos) if (my_pos > 0 and other_pos > 0) else None

            near_line_wrap_position_fight = bool(
                same_class
                and abs(raw_lap_diff) <= 1
                and class_pos_gap in (-1, 1)
                and local_delta is not None
                and abs(local_delta) <= 0.18
            )
            clean_same_lap_position_fight = bool(same_class and raw_lap_diff == 0 and class_pos_gap in (-1, 1))
            is_position_battle = clean_same_lap_position_fight or near_line_wrap_position_fight
            is_multiclass_traffic = bool(other_class not in [None, -1] and my_class not in [None, -1] and other_class != my_class)
            is_lapped_context = bool(same_class and not is_position_battle and abs(raw_lap_diff) >= 1)

            if is_position_battle:
                reason = "position"
            elif is_multiclass_traffic:
                reason = "multiclass"
            elif is_lapped_context:
                reason = "lapped"
            else:
                reason = "generic"

            ctx.update({
                "same_class": same_class,
                "raw_lap_diff": raw_lap_diff,
                "local_delta_laps": local_delta,
                "class_pos_gap": class_pos_gap,
                "overall_pos_gap": overall_pos_gap,
                "is_position_battle": is_position_battle,
                "is_lapped_context": is_lapped_context,
                "is_multiclass_traffic": is_multiclass_traffic,
                "reason": reason,
            })
            return ctx
        except Exception:
            return ctx

    def _build_racecraft_tactical_line(self, action, ctx):
        try:
            live_packet = self._build_live_status_packet()
            try:
                opponent_packet = OpponentModelBuilder.build_packet(
                    live_packet=live_packet,
                    track_knowledge_packet=self.track_knowledge_packet,
                    strategy_packet=None,
                )
                opponent_line = OpponentModelBuilder.build_live_advice_line(
                    opponent_packet,
                    action=action,
                    reason=(ctx or {}).get("reason"),
                )
                if opponent_line:
                    return opponent_line
            except Exception:
                pass
            return RacecraftAdvisor.build_live_racecraft_hint(
                action=action,
                context=ctx,
                live_packet=live_packet,
                track_knowledge_packet=self.track_knowledge_packet,
                progression_packet=self.progression_packet,
                current_focus_turn=(self.school_focus or {}).get("turn_name") if self.school_focus else None,
            )
        except Exception:
            return None

    def _update_racecraft_state(self, tel, current_time):
        if self.session_type != "Race" or not tel['is_on_track']:
            return
        try:
            rc = self.telemetry.get_racecraft_data()
            my_idx = self._safe_scalar_int(self.telemetry.safe_get('PlayerCarIdx', -1), -1)
            dist_pcts = rc.get('CarIdxLapDistPct') or []
            laps = rc.get('CarIdxLap') or []
            track_surfaces = rc.get('CarIdxTrackSurface') or []
            positions = rc.get('CarIdxPosition') or []
            est_times = self.telemetry.safe_get('CarIdxEstTime', []) or []
            class_positions = self.telemetry.safe_get('CarIdxClassPosition', []) or []
            on_pit = self.telemetry.safe_get('CarIdxOnPitRoad', []) or []
            car_f2_time = rc.get('CarIdxF2Time') or []
            car_b2_time = rc.get('CarIdxB2Time') or []

            fallback_f2 = self._safe_scalar_float(car_f2_time[my_idx], -1.0) if 0 <= my_idx < len(car_f2_time) else -1.0
            fallback_b2 = self._safe_scalar_float(car_b2_time[my_idx], -1.0) if 0 <= my_idx < len(car_b2_time) else -1.0

            if not dist_pcts or my_idx < 0 or my_idx >= len(dist_pcts):
                self.last_ahead_context = {}
                self.last_behind_context = {}
                self.player_class_label = "Unknown"
                self.last_f2_time = fallback_f2 if fallback_f2 > 0 else self.last_f2_time
                self.last_b2_time = fallback_b2 if fallback_b2 > 0 else self.last_b2_time
                return

            my_class = self.driver_classes.get(my_idx, -1)
            self.player_class_label = self._class_label(my_class)
            my_lap = self._safe_scalar_int(laps[my_idx], -1) if my_idx < len(laps) else -1
            my_pos = self._safe_scalar_int(positions[my_idx], -1) if my_idx < len(positions) else -1
            my_class_pos = self._safe_scalar_int(class_positions[my_idx], -1) if my_idx < len(class_positions) else -1
            my_est = self._safe_scalar_float(est_times[my_idx], 0.0) if my_idx < len(est_times) else 0.0

            def _is_active_car(i):
                if i == my_idx:
                    return False
                if i < len(on_pit) and bool(on_pit[i]):
                    return False
                surf = track_surfaces[i] if i < len(track_surfaces) else -1
                try:
                    surf = int(surf[0] if isinstance(surf, (list, tuple)) else surf)
                except Exception:
                    surf = -1
                return surf in {2, 3}

            active = [i for i in range(len(dist_pcts)) if _is_active_car(i)]
            ahead_idx, behind_idx = -1, -1

            # 1) Prefer live neighbors by estimated track-time delta so overtakes update immediately.
            if my_est > 0:
                best_ahead = None
                best_behind = None
                for same_class_only in (True, False):
                    cand = [i for i in active if (not same_class_only) or self.driver_classes.get(i, -1) == my_class]
                    for i in cand:
                        other_est = self._safe_scalar_float(est_times[i], 0.0) if i < len(est_times) else 0.0
                        if other_est <= 0:
                            continue
                        delta = other_est - my_est
                        # Wrap estimated time around the lap so deltas stay local.
                        if delta > 0.5 * 300.0:
                            delta -= 300.0
                        elif delta < -0.5 * 300.0:
                            delta += 300.0
                        same_lapish = True
                        if i < len(laps):
                            other_lap = self._safe_scalar_int(laps[i], -1)
                            same_lapish = abs(other_lap - my_lap) <= 1
                        if not same_lapish:
                            continue
                        if delta > 0:
                            if best_ahead is None or delta < best_ahead[0]:
                                best_ahead = (delta, i)
                        elif delta < 0:
                            if best_behind is None or delta > best_behind[0]:
                                best_behind = (delta, i)
                    if best_ahead and ahead_idx == -1:
                        ahead_idx = best_ahead[1]
                    if best_behind and behind_idx == -1:
                        behind_idx = best_behind[1]
                    if ahead_idx != -1 and behind_idx != -1:
                        break

            # 2) Fall back to class / overall race order neighbors.
            if ahead_idx == -1 or behind_idx == -1:
                same_class_active = [i for i in active if self.driver_classes.get(i, -1) == my_class]
                if my_class_pos > 0 and same_class_active:
                    for i in same_class_active:
                        cp = self._safe_scalar_int(class_positions[i], -1) if i < len(class_positions) else -1
                        if ahead_idx == -1 and cp == my_class_pos - 1:
                            ahead_idx = i
                        elif behind_idx == -1 and cp == my_class_pos + 1:
                            behind_idx = i

            if (ahead_idx == -1 or behind_idx == -1) and my_pos > 0:
                for i in active:
                    pos_i = self._safe_scalar_int(positions[i], -1) if i < len(positions) else -1
                    if ahead_idx == -1 and pos_i == my_pos - 1:
                        ahead_idx = i
                    elif behind_idx == -1 and pos_i == my_pos + 1:
                        behind_idx = i

            # 3) Last resort: wrapped lap-distance neighbor.
            if ahead_idx == -1 or behind_idx == -1:
                my_dist = self._safe_scalar_float(dist_pcts[my_idx], 0.0)
                min_dist_ahead = 1.0
                min_dist_behind = -1.0
                for i in active:
                    raw_d = self._safe_scalar_float(dist_pcts[i], 0.0) - my_dist
                    if raw_d < -0.5:
                        raw_d += 1.0
                    if raw_d > 0.5:
                        raw_d -= 1.0
                    if ahead_idx == -1 and 0.0 < raw_d < min_dist_ahead:
                        min_dist_ahead = raw_d
                        ahead_idx = i
                    elif behind_idx == -1 and raw_d < 0.0 and raw_d > min_dist_behind:
                        min_dist_behind = raw_d
                        behind_idx = i

            driver_info = self.telemetry.safe_get('DriverInfo', {}) or {}
            drivers = driver_info.get('Drivers', []) if isinstance(driver_info, dict) else []
            drivers_by_idx = {}
            for d in drivers:
                try:
                    drivers_by_idx[int(d.get('CarIdx', -1))] = d
                except Exception:
                    pass

            def _driver_name(idx):
                d = drivers_by_idx.get(int(idx), {})
                return re.sub(r'[^a-zA-Z0-9 ]', '', str(d.get('UserName', 'Unknown'))).strip() or 'Unknown'

            if ahead_idx != -1:
                self.car_ahead_name = _driver_name(ahead_idx)
                self.car_ahead_class = self._class_label(self.driver_classes.get(ahead_idx, -1))
            else:
                self.car_ahead_name = 'Clear'
                self.car_ahead_class = 'Unknown'

            if behind_idx != -1:
                self.car_behind_name = _driver_name(behind_idx)
                self.car_behind_class = self._class_label(self.driver_classes.get(behind_idx, -1))
            else:
                self.car_behind_name = 'Clear'
                self.car_behind_class = 'Unknown'

            ahead_ctx = self._racecraft_context(ahead_idx, my_idx, laps, dist_pcts, positions, class_positions, my_class)
            behind_ctx = self._racecraft_context(behind_idx, my_idx, laps, dist_pcts, positions, class_positions, my_class)
            self.last_ahead_context = dict(ahead_ctx or {})
            self.last_behind_context = dict(behind_ctx or {})

            def _live_gap(idx, fallback):
                if idx == -1:
                    return -1.0
                try:
                    other_est = self._safe_scalar_float(est_times[idx], 0.0) if idx < len(est_times) else 0.0
                    if my_est > 0 and other_est > 0:
                        gap = abs(other_est - my_est)
                        if 0.0 <= gap < 60.0:
                            return gap
                except Exception:
                    pass
                return fallback if fallback > 0 else -1.0

            current_f2 = _live_gap(ahead_idx, fallback_f2)
            current_b2 = _live_gap(behind_idx, fallback_b2)

            if 0 < current_f2 < 1.5 and (tel['flags'] & 0x08) and (current_time - self.last_incident_call_time > 10):
                self._speak_tactical("Caution, slow car ahead in the yellow.", lane="racecraft", priority=1, max_age_sec=2.0, dedupe_key="racecraft_slow_car_yellow", min_gap_sec=4.0)
                self.gui.log_message("SPOTTER: Slow car ahead in local yellow.", "#ffff00")
                self.last_incident_call_time = current_time

            # PASS 4F: original attack/defend trigger behavior, with one automatic racecraft call allowed per lap.
            # Audio safety: do NOT suppress by track position. Some tracks, like Tsukuba, have real
            # attack/defend moments in the final corner/front-straight window. Instead, suppress only
            # when lap-summary/coaching is actually pending or audio is already speaking.
            current_racecraft_lap = self._safe_scalar_int(tel.get('lap', self.last_lap_num), self.last_lap_num)
            racecraft_audio_busy = bool(getattr(self.audio, "is_speaking", False))
            racecraft_lap_summary_pending = bool(getattr(self, "_deferred_lap_info", None) is not None)
            try:
                last_completed_wall = float(getattr(self, "last_lap_completed_wall_time", 0.0) or 0.0)
            except Exception:
                last_completed_wall = 0.0
            racecraft_post_crossing_quiet = bool(last_completed_wall > 0.0 and (current_time - last_completed_wall) < 4.0)
            racecraft_auto_available = bool(
                current_racecraft_lap != self.last_racecraft_auto_call_lap
                and not racecraft_audio_busy
                and not racecraft_lap_summary_pending
                and not racecraft_post_crossing_quiet
            )

            if racecraft_auto_available and 0 < current_b2 < 1.0 and (self.last_b2_time < 0 or current_b2 < self.last_b2_time - 0.03) and (current_time - self.last_defend_call_time > 20) and not (tel['flags'] & 0x08):
                if behind_ctx.get("is_position_battle"):
                    self.traffic_grade = "Defend"
                    self._speak_tactical(self._build_racecraft_tactical_line("defend", behind_ctx) or "Car closing for position. Defend.", lane="racecraft", priority=4, max_age_sec=1.0, dedupe_key="racecraft_defend_position", min_gap_sec=8.0)
                    self.gui.log_message(f"SPOTTER: Position Defend. Gap ({round(current_b2, 1)}s)", "#ffaa00")
                elif behind_ctx.get("is_multiclass_traffic"):
                    self.traffic_grade = "Traffic"
                    self._speak_tactical(self._build_racecraft_tactical_line("defend", behind_ctx) or "Faster class closing. Predictable.", lane="racecraft", priority=4, max_age_sec=1.0, dedupe_key="racecraft_defend_fast_class", min_gap_sec=8.0)
                    self.gui.log_message(f"SPOTTER: Faster class behind ({round(current_b2, 1)}s)", "#ffaa00")
                elif behind_ctx.get("is_lapped_context"):
                    self.traffic_grade = "Traffic"
                    self._speak_tactical(self._build_racecraft_tactical_line("defend", behind_ctx) or "Lapped car behind. Stay predictable.", lane="racecraft", priority=4, max_age_sec=1.0, dedupe_key="racecraft_defend_lapped", min_gap_sec=8.0)
                    self.gui.log_message(f"SPOTTER: Lapped car behind ({round(current_b2, 1)}s)", "#ffaa00")
                else:
                    self.traffic_grade = "Traffic"
                    self._speak_tactical(self._build_racecraft_tactical_line("defend", behind_ctx) or "Car closing behind. Stay predictable.", lane="racecraft", priority=4, max_age_sec=1.0, dedupe_key="racecraft_defend_generic", min_gap_sec=8.0)
                    self.gui.log_message(f"SPOTTER: Closing behind ({round(current_b2, 1)}s) [{behind_ctx.get('reason', 'generic')} ]", "#ffaa00")
                self.last_defend_call_time = current_time
                self.last_racecraft_auto_call_lap = current_racecraft_lap
            elif racecraft_auto_available and 0 < current_f2 < 1.0 and (self.last_f2_time < 0 or current_f2 < self.last_f2_time - 0.03) and (current_time - self.last_attack_call_time > 20) and not (tel['flags'] & 0x08):
                if ahead_ctx.get("is_position_battle"):
                    self.traffic_grade = "Attack"
                    self._speak_tactical(self._build_racecraft_tactical_line("attack", ahead_ctx) or "Reeling him in for position. Attack.", lane="racecraft", priority=4, max_age_sec=1.0, dedupe_key="racecraft_attack_position", min_gap_sec=8.0)
                    self.gui.log_message(f"SPOTTER: Position Attack. Gap ({round(current_f2, 1)}s)", "#33ff99")
                elif ahead_ctx.get("is_multiclass_traffic"):
                    self.traffic_grade = "Traffic"
                    self._speak_tactical(self._build_racecraft_tactical_line("attack", ahead_ctx) or "Traffic ahead, clear them.", lane="racecraft", priority=4, max_age_sec=1.0, dedupe_key="racecraft_attack_traffic", min_gap_sec=8.0)
                    self.gui.log_message(f"SPOTTER: Catching Traffic ({round(current_f2, 1)}s)", "#33ff99")
                elif ahead_ctx.get("is_lapped_context"):
                    self.traffic_grade = "Traffic"
                    self._speak_tactical(self._build_racecraft_tactical_line("attack", ahead_ctx) or "Lapped car ahead. Clear it clean.", lane="racecraft", priority=4, max_age_sec=1.0, dedupe_key="racecraft_attack_lapped", min_gap_sec=8.0)
                    self.gui.log_message(f"SPOTTER: Lapped car ahead ({round(current_f2, 1)}s)", "#33ff99")
                else:
                    self.traffic_grade = "Traffic"
                    self._speak_tactical(self._build_racecraft_tactical_line("attack", ahead_ctx) or "Car ahead. Build the run.", lane="racecraft", priority=4, max_age_sec=1.0, dedupe_key="racecraft_attack_generic", min_gap_sec=8.0)
                    self.gui.log_message(f"SPOTTER: Closing ahead ({round(current_f2, 1)}s) [{ahead_ctx.get('reason', 'generic')}]", "#33ff99")
                self.last_attack_call_time = current_time
                self.last_racecraft_auto_call_lap = current_racecraft_lap

            if 0 < current_b2 < 1.2 and behind_ctx.get("is_position_battle"):
                self.traffic_grade = "Defend"
            elif 0 < current_f2 < 1.2 and ahead_ctx.get("is_position_battle"):
                self.traffic_grade = "Attack"
            elif ((0 < current_f2 < 1.5 and ahead_ctx.get("reason") in {"multiclass", "lapped"}) or (0 < current_b2 < 1.5 and behind_ctx.get("reason") in {"multiclass", "lapped"})):
                self.traffic_grade = "Traffic"
            elif current_f2 <= 0 and current_b2 <= 0:
                self.traffic_grade = "Clear"

            try:
                engine = getattr(self, "radio_flavor", None)
                if engine is not None:
                    flavor_calls = engine.on_racecraft_update({
                        "now": current_time,
                        "lap": current_racecraft_lap,
                        "position": my_pos,
                        "class_position": my_class_pos,
                        "ahead_idx": ahead_idx,
                        "behind_idx": behind_idx,
                        "ahead_gap": current_f2,
                        "behind_gap": current_b2,
                        "ahead_for_position": bool(ahead_ctx.get("is_position_battle")),
                        "behind_for_position": bool(behind_ctx.get("is_position_battle")),
                        "ahead_same_class": bool(ahead_ctx.get("same_class")),
                        "behind_same_class": bool(behind_ctx.get("same_class")),
                        "flags": self._safe_scalar_int(tel.get("flags", 0), 0),
                        "yellow_active": bool(self._safe_scalar_int(tel.get("flags", 0), 0) & IRSDK_FLAG_BITS.get("yellow", 0)),
                        "on_pit_road": bool(tel.get("on_pit_road", False)),
                        "incident_active": bool(self._safe_scalar_int(tel.get("incident_count", self.last_incident_count), self.last_incident_count) > self.last_incident_count),
                    })
                    for call in flavor_calls or []:
                        self._emit_flavor_call(call, source="racecraft")
                        break
            except Exception as flavor_err:
                self._log_tactical_audio_event("flavor_racecraft_error", f"SYSTEM: Racecraft flavor unavailable -> {flavor_err}", "#ffaa00", min_gap_sec=5.0)

            self.last_f2_time = current_f2
            self.last_b2_time = current_b2
        except Exception as e:
            self.gui.log_message(f"SYSTEM: Racecraft update error -> {e}", "#ff3333")
    def trigger_pit_exit_motivation(self):
        with self.data_lock:
            ready = self.session_context_ready
            target_time = getattr(self, 'optimal_lap_time_str', 'Unavailable')
        tone = self._session_tone()
        speech = self.ai.pick_phrase("pit_outlap", tone)
        if ready and target_time != "Unavailable":
            target_speech = self._time_to_speech_text(target_time)
            if target_speech and target_speech != "--":
                speech = f"{speech} Target pace is {target_speech}."
        self.gui.log_message(f"VALOR (Pit Exit): {speech}", "#00ffcc")
        self.audio.speak(speech, self.ai.client, priority=2, category="coaching")

    def trigger_outlap_complete_motivation(self):
        speech = self.ai.pick_phrase("outlap_complete", self._session_tone())
        self.gui.log_message(f"VALOR (Lap Start): {speech}", "#00ffcc")
        self.audio.speak(speech, self.ai.client, priority=2, category="coaching")

    def _build_midlap_micro_reminder(self, focus):
        """Ultra-short radio cue before the active coaching corner.

        This is intentionally not a data call. The driver is mid-lap, so the cue
        should be a quick mental trigger, not an explanation. Detail belongs in
        the lap summary or PTT.
        """
        try:
            if not isinstance(focus, dict):
                return "Heads up."
            turn = str(focus.get("turn_name") or focus.get("corner") or "Target").strip() or "Target"
            diag = str(focus.get("diagnosis") or focus.get("metric") or "").strip().lower()
            root = str(focus.get("root_cause_stage") or "").strip().lower()
            visible = str(focus.get("visible_loss_stage") or "").strip().lower()
            probe = " ".join([diag, root, visible])

            if any(k in probe for k in ["brake_early", "late_entry", "early_entry"]):
                cue = "Brake clean."
            elif any(k in probe for k in ["brake_release", "trail_brake", "under_rotating"]):
                cue = "Smooth release."
            elif any(k in probe for k in ["over_slow", "middle", "mid"]):
                cue = "Carry speed."
            elif any(k in probe for k in ["throttle", "exit", "weak_exit", "full_throttle"]):
                cue = "Open it early."
            elif any(k in probe for k in ["steering", "wheel"]):
                cue = "Free the wheel."
            elif any(k in probe for k in ["lift"]):
                cue = "Stay committed."
            else:
                cue = "Hit your mark."
            return f"{turn}. {cue}"
        except Exception:
            return "Target corner. Hit your mark."

    def trigger_mid_lap_update(self, trigger_dist, tel, trigger_type):
        with self.data_lock:
            focus = dict(self.school_focus) if self.school_focus else None
        if not focus:
            return
        if not self._is_spoken_coaching_loop_enabled():
            return
        turn_def = focus.get("baseline") or focus.get("turn_def") or {}
        try:
            curr_pct = float(tel.get("lap_dist_pct", 0.0))
            turn_start = float(turn_def.get("start", curr_pct))
            passed_turn = (((curr_pct - turn_start) + 1.0) % 1.0) > 0.08
            if passed_turn:
                return
        except Exception:
            pass
        reminder = self._build_midlap_micro_reminder(focus)
        self.gui.log_message(f"VALOR (Approaching Turn): {reminder}", "#33ff99")
        self.audio.speak(reminder, self.ai.client, priority=2, max_age_sec=2.0, category="coaching")


    def trigger_lap_analysis(
        self,
        lap_num,
        lap_time_raw,
        traffic_context,
        position=0,
        lap_data_override=None,
        incidents_override=None,
        incident_markers_override=None,
        lap_valid_override=None,
        timing_source=None,
        sim_lap_num=None,
    ):
        with self.data_lock:
            if lap_data_override is not None:
                was_lap_valid = bool(self.lap_is_valid if lap_valid_override is None else lap_valid_override)
                lap_data_snapshot = list(lap_data_override or [])
                incidents_this_lap = list(incidents_override or [])
                incident_markers_this_lap = list(incident_markers_override or [])
            else:
                was_lap_valid = self.lap_is_valid
                lap_data_snapshot = self.current_lap_data.copy()
                incidents_this_lap = self.lap_incident_events.copy()
                incident_markers_this_lap = self.current_lap_incident_markers.copy()
                self.current_lap_data, self.lap_incident_events, self.current_lap_incident_markers, self.last_live_turn_feedback, self.lap_is_valid = [], [], [], None, True
                self.live_focus_checkpoint_fired, self.live_focus_lap_number, self.live_focus_turn_name = False, -1, None

        def worker():
            self.gui.set_state("THINKING (LAP DATA)", is_speaking=self.audio.is_speaking)
            # Truncate to 3dp at source — float drift from session_time subtraction or
            # LapLastLapTime representation can add noise beyond the millisecond.
            lap_time_clean = round(float(lap_time_raw), 3)
            lap_time_str = f"{int(lap_time_clean // 60)}:{lap_time_clean % 60:06.3f}"
            lap_time_speech = self._time_to_speech_text(lap_time_clean)
            lap_df = pd.DataFrame(lap_data_snapshot) if len(lap_data_snapshot) > 50 else pd.DataFrame()
            tone = self._session_tone()

            lap_start_session_time = None
            lap_end_session_time = None
            lap_apex_session_time = None
            if not lap_df.empty and "session_time" in lap_df.columns:
                try:
                    lap_times = lap_df["session_time"].astype(float)
                    lap_start_session_time = round(float(lap_times.iloc[0]), 3)
                    lap_end_session_time = round(float(lap_times.iloc[-1]), 3)
                except Exception:
                    pass

            progress_line, all_turn_results, focus_result = "", [], None
            if self.school_focus and not lap_df.empty and was_lap_valid:
                report, passed = self.analyzer.evaluate_school_progress(lap_df, self.school_focus)
                progress_line = self.ai.build_progress_line(report, tone)
                if passed:
                    with self.data_lock:
                        self.school_focus = None

            if was_lap_valid and not lap_df.empty and self.session_context_ready and self.analyzer.active_baseline_data is not None:
                all_turn_results = self.analyzer.analyze_all_turns(lap_df)
                if all_turn_results:
                    focus_result = self._select_focus_result(all_turn_results)
                    if focus_result:
                        focus_result["target_pace_text"] = (self._estimate_target_band(self.optimal_lap_time_str) or "--").title()
                        try:
                            focus_turn = focus_result.get("baseline") or {}
                            start = float(focus_turn.get("start", 0.0))
                            end = float(focus_turn.get("end", start))
                            if end >= start:
                                seg = lap_df[(lap_df["lap_dist_pct"] >= start) & (lap_df["lap_dist_pct"] <= end)]
                            else:
                                seg = lap_df[(lap_df["lap_dist_pct"] >= start) | (lap_df["lap_dist_pct"] <= end)]
                            if not seg.empty and "session_time" in seg.columns:
                                apex = float(focus_turn.get("apex_center", focus_turn.get("apex", start)))
                                idx = (seg["lap_dist_pct"].astype(float) - apex).abs().idxmin()
                                lap_apex_session_time = round(float(seg.loc[idx]["session_time"]), 3)
                        except Exception:
                            lap_apex_session_time = None

            with self.data_lock:
                self.last_turn_analysis = {r["turn_name"]: r for r in all_turn_results} if all_turn_results else {}

            if focus_result:
                focus_result["coach_summary_short"] = self._build_target_card_summary(focus_result)
            self.gui.update_target_ui(focus_result)

            next_target = ""
            if focus_result:
                with self.data_lock:
                    self.school_focus = dict(focus_result)
                    self.school_focus.update({
                        "corner": focus_result["turn_name"],
                        "metric": focus_result["diagnosis"],
                        "target_value": focus_result["baseline_profile"],
                        "user_value": focus_result["user"],
                        "turn_def": focus_result["baseline"],
                    })
                    focus_dist = focus_result["baseline"]["start"] - 0.05
                    if focus_dist < 0:
                        focus_dist += 1.0
                    self.lap_triggers = {focus_dist: {"type": "focus", "fired": False}}
                    if self.last_target_turn_name == focus_result["turn_name"]:
                        self.same_target_turn_count += 1
                    else:
                        self.last_target_turn_name = focus_result["turn_name"]
                        self.same_target_turn_count = 1

                if self._is_oval_mode_active():
                    fast_target = self._build_oval_fast_corner_call(focus_result['turn_name'], focus_result, include_problem=True, reminder=False)
                else:
                    fast_target = self._build_fast_corner_call(focus_result['turn_name'], focus_result, include_problem=True, reminder=False)
                supportive_lines = [
                    f"Come on, you've got this. {fast_target}",
                    f"Stay with it. {fast_target}",
                    f"Keep leaning on it. {fast_target}",
                ]
                if self.same_target_turn_count >= 3:
                    short_speech_target = supportive_lines[(self.same_target_turn_count - 3) % len(supportive_lines)]
                    next_target = short_speech_target
                else:
                    short_speech_target = fast_target
                    next_target = fast_target
            else:
                with self.data_lock:
                    self.school_focus, self.lap_triggers = None, {}
                    self.last_target_turn_name = None
                    self.same_target_turn_count = 0
                if not was_lap_valid:
                    next_target, short_speech_target = self.ai.pick_phrase("invalid_lap", tone), "Clean lap needed."
                elif self.analyzer.active_baseline_data is None or not self.analyzer.active_turn_profiles:
                    next_target = short_speech_target = "No valid turn comparison available."
                else:
                    next_target, short_speech_target = self.ai.pick_phrase("comparison_incomplete", tone), "Comparison thin."

            intro = self.ai.pick_phrase("lap_summary_intro", tone).format(lap=lap_num, lap_time=lap_time_speech, position=position)
            intro = clean_spoken_time_text(intro)
            spoken_coaching_enabled = self._is_spoken_coaching_loop_enabled()
            if spoken_coaching_enabled:
                if focus_result:
                    # Always report the previous target result before assigning the next job.
                    # This restores the driver feedback loop: reminder -> attempt -> pass/improve/maintain/fail.
                    speech_parts = [intro]
                    if progress_line:
                        speech_parts.append(progress_line)
                    speech_parts.append(short_speech_target)
                else:
                    speech_parts = [intro]
                    if progress_line:
                        speech_parts.append(progress_line)
                    speech_parts.append(short_speech_target)
            else:
                # Race-quiet mode: keep all analysis/UI/progression active, but do
                # not speak the automatic target-turn coaching loop. PTT turn help
                # and baseline comparison routes are untouched.
                speech_parts = [intro]
                speech = " ".join(filter(None, speech_parts))

            with self.data_lock:
                self.review_requires_fresh_lap = False
                self.review_reference_lap = lap_num
                # Count analyzed laps inside the current live event. This is more
                # reliable than raw iRacing lap numbers for opening-lap flavor because
                # grid/out-lap semantics can make the first completed race lap show up
                # as lap 2, 3, or higher.
                try:
                    _this_uid = self._progression_session_key()
                    _analyzed_lap_index = 1 + sum(
                        1 for _r in (self.lap_memory or [])
                        if isinstance(_r, dict)
                        and str(_r.get("session_uid") or "") == str(_this_uid or "")
                        and self._safe_scalar_float(_r.get("lap_time_seconds", 0.0), 0.0) > 1.0
                    )
                except Exception:
                    _analyzed_lap_index = len(self.lap_memory or []) + 1
                lap_record = {
                    "lap": lap_num,
                    "sim_lap": sim_lap_num if sim_lap_num is not None else lap_num,
                    "iracing_lap": sim_lap_num if sim_lap_num is not None else lap_num,
                    "time": lap_time_str,
                    "combo_key": self.current_combo_key,
                    "track_key": self.current_track_key,
                    "session_num": self.last_session_num,
                    "session_type": self.session_type,
                    "session_uid": self._progression_session_key(),
                    "event_identity": self._progression_event_identity(),
                    "analyzed_lap_index": int(_analyzed_lap_index),
                    "iracing_subsession_id": self._progression_event_identity().get("subsession_id"),
                    "iracing_session_id": self._progression_event_identity().get("session_id"),
                    "iracing_season_id": self._progression_event_identity().get("season_id"),
                    "iracing_race_week": self._progression_event_identity().get("race_week"),
                    "session_start_position": self.session_start_position,
                    "lap_time_seconds": round(lap_time_clean, 3),
                    "lap_time_source": str(timing_source or "unknown"),
                    "lap_time_confidence": "high" if str(timing_source or "").startswith("delayed_llt") else "medium",
                    "lap_valid": bool(was_lap_valid),
                    "lap_df": lap_df,
                    "lap_start_session_time": lap_start_session_time,
                    "lap_end_session_time": lap_end_session_time,
                    "lap_apex_session_time": lap_apex_session_time,
                    "school_focus_at_start": dict(self.school_focus) if self.school_focus else None,
                    "incidents": incidents_this_lap,
                    "incident_markers": incident_markers_this_lap,
                    "focus": next_target,
                    "traffic": traffic_context,
                    "position": position,
                    "turn_loss_seconds": focus_result["time_loss_seconds"] if focus_result else None,
                    "turn_name": focus_result["turn_name"] if focus_result else None,
                    "baseline_turn_time": focus_result["baseline_turn_time_seconds"] if focus_result else None,
                    "user_turn_time": focus_result["driver_turn_time_seconds"] if focus_result else None,
                    "visible_loss_stage": focus_result.get("visible_loss_stage") if focus_result else None,
                    "root_cause_stage": focus_result.get("root_cause_stage") if focus_result else None,
                    "stage_chain_summary": focus_result.get("stage_chain_summary") if focus_result else None,
                    "brake_timing_state": focus_result.get("brake_timing_state") if focus_result else None,
                    "brake_timing_feedback": focus_result.get("brake_timing_feedback") if focus_result else None,
                    "all_turns": {r["turn_name"]: r for r in all_turn_results},
                }
                self.lap_memory.append(lap_record)
                prior_pb_record = self._personal_best_delta_record()
                prior_pb_seconds = self._safe_scalar_float((prior_pb_record or {}).get("best_lap_seconds", 0.0), 0.0) if isinstance(prior_pb_record, dict) else 0.0
                updated_pb = self._maybe_update_personal_best_delta_trace(lap_record)
                lap_record["personal_best"] = bool(updated_pb and prior_pb_seconds > 1.0)
                if len(self.lap_memory) > 120:
                    self.lap_memory = self.lap_memory[-120:]
                self._set_current_session_identity()
                self.progression_session_finalized = False

            # Team Hub sync must never block the live coaching call at the start/finish line.
            # Queue the cloud/run/baseline work in the background, then build the spoken
            # lap response immediately.
            try:
                self._queue_team_hub_lap_sync(lap_record)
            except Exception:
                pass

            lap_flavor_call = self._build_lap_flavor_call(lap_record, focus_result=focus_result, progress_line=progress_line)
            if lap_flavor_call and getattr(lap_flavor_call, "text", None) and (spoken_coaching_enabled or str(getattr(lap_flavor_call, "category", "") or "").lower() not in {"target_fixed", "target_streak", "repeated_target_miss"}):
                try:
                    speech_parts.insert(1, str(lap_flavor_call.text).strip())
                    speech = " ".join(filter(None, speech_parts))
                    self.gui.log_message(f"VALOR (Flavor): {lap_flavor_call.text}", getattr(lap_flavor_call, "log_color", "#66ddff"))
                    self._record_event_journal(
                        str(getattr(lap_flavor_call, "category", "lap_flavor") or "lap_flavor"),
                        {
                            "lap": lap_record.get("lap"),
                            "session_time": lap_record.get("lap_end_session_time"),
                            "turn_name": lap_record.get("turn_name"),
                            "position": lap_record.get("position"),
                            "dedupe_key": str(getattr(lap_flavor_call, "dedupe_key", "") or ""),
                        },
                        category="lap_flavor",
                        source="lap_analysis",
                        spoken=True,
                        accepted=True,
                        spoken_text=str(lap_flavor_call.text).strip(),
                    )
                except Exception:
                    pass

            self._refresh_progression_packet(reason="lap_analysis")
            self._refresh_weekend_engineer_packet(reason="lap_analysis")

            # Keep the driver-facing radio log to one line. The UI target card is
            # already updated above; logging both UI and audio copies made the same
            # coaching packet appear twice in the comm log.
            self.gui.log_message(f"SYSTEM: End-lap UI updated -> Lap {lap_num}, target={focus_result['turn_name'] if focus_result else '--'}", "#666666")
            self.gui.log_message(f"VALOR (End Lap Audio): {speech}", "#00ffcc")
            self.audio.speak(
                speech,
                self.ai.client,
                priority=2.6,
                category="lap_coaching",
                max_age_sec=float(getattr(Config, "LAP_COACHING_AUDIO_MAX_AGE_SEC", 45.0)),
                cache_key=self._tactical_cache_key("lap_coaching", speech),
            )
            self.gui.set_state("READY", is_speaking=self.audio.is_speaking)

        threading.Thread(target=worker, daemon=True).start()

    def _current_turns_for_map(self):
        if self.analyzer.active_turn_profiles: return self.analyzer.active_turn_profiles
        if self.current_combo_key in self.turn_profiles: return self.turn_profiles[self.current_combo_key]
        return self.corner_maps.get(self.current_track_key, [])

    def _detect_film_room_state(self, tel):
        try:
            is_replay_playing = bool(self.telemetry.safe_get("IsReplayPlaying", False))
            replay_time = self._safe_scalar_float(self.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
            return is_replay_playing or (replay_time > 0.0 and not tel.get("is_on_track", False))
        except Exception:
            return False


    def _find_lap_for_replay_time(self, replay_time):
        """Prefer lap number plus saved time window, then nearest row fallback with confidence."""
        if replay_time <= 0:
            return None, -1, False, 0.0, None, "none"

        window_matches = []
        nearest_matches = []
        replay_session_num, replay_session_type = self._get_replay_session_context()
        memory_snapshot = self._lap_memory_pool()

        for mem in reversed(memory_snapshot):
            df = mem.get("lap_df")
            if df is None or df.empty or "session_time" not in df.columns:
                continue
            try:
                session_times = df["session_time"].astype(float)
                row_idx = (session_times - float(replay_time)).abs().idxmin()
                local_diff = float(abs(float(df.loc[row_idx]["session_time"]) - float(replay_time)))
            except Exception:
                continue

            start_anchor = mem.get("lap_start_session_time")
            end_anchor = mem.get("lap_end_session_time")
            if start_anchor is None or end_anchor is None:
                try:
                    start_anchor = float(session_times.iloc[0])
                    end_anchor = float(session_times.iloc[-1])
                except Exception:
                    start_anchor = None
                    end_anchor = None

            record = dict(mem)
            session_num_match = record.get("session_num") == replay_session_num
            session_type_match = str(record.get("session_type", "")).lower() == replay_session_type
            scope_rank = 0 if session_num_match else 1 if session_type_match else 2
            nearest_matches.append((scope_rank, local_diff, record, df))

            if start_anchor is not None and end_anchor is not None:
                in_window = (float(start_anchor) - 0.35) <= float(replay_time) <= (float(end_anchor) + 0.35)
                if in_window:
                    window_matches.append((scope_rank, local_diff, record, df))
                    if scope_rank <= 1 and local_diff <= 0.20:
                        return df, int(mem.get("lap", -1)), True, round(local_diff, 3), record, "exact"

        if window_matches:
            scope_rank, local_diff, record, df = min(window_matches, key=lambda item: (item[0], item[1]))
            return df, int(record.get("lap", -1)), False, round(local_diff, 3), record, "window"

        if nearest_matches:
            scope_rank, local_diff, record, df = min(nearest_matches, key=lambda item: (item[0], item[1]))
            if local_diff <= 3.0:
                return df, int(record.get("lap", -1)), False, round(local_diff, 3), record, "nearest"

        return None, -1, False, 0.0, None, "none"

    def _get_replay_focused_turn(self, curr_pct):
        """Deterministically identify the specific turn containing or strictly nearest to the replay frame."""
        turns = self._current_turns_for_map()
        if not turns: return None
        
        best_turn = None
        min_dist = float('inf')
        
        for turn in turns:
            st, en = float(turn.get("start", 0.0)), float(turn.get("end", 0.0))
            
            # 1. Exact Boundary Match
            in_span = False
            if st <= en: in_span = (st <= curr_pct <= en)
            else: in_span = (curr_pct >= st or curr_pct <= en)
            
            if in_span:
                return turn
                
            # 2. Distance to Turn Center Match
            center = st + ((en - st) if en >= st else (1.0 - st + en)) / 2.0
            if center >= 1.0: center -= 1.0
            
            dist = min(abs(curr_pct - center), abs((curr_pct + 1.0) - center), abs((curr_pct - 1.0) - center))
            if dist < min_dist:
                min_dist = dist
                best_turn = turn
                
        # Strict 5% track length tolerance for nearest match fallback
        if min_dist <= 0.05:
            return best_turn
            
        return None

    def _resolve_map_geometry(self):
        """Ensure we load explicitly generated geometry, or fall back to verified baseline."""
        # Dedicated geometry lookup from Data Manager artifact
        geom_data = self.track_geometries.get(self.current_track_key)
        if geom_data and all(k in geom_data for k in ["pct", "x", "y"]):
            df = pd.DataFrame({"lap_dist_pct": geom_data["pct"], "x": geom_data["x"], "y": geom_data["y"]})
            return df
            
        # Fallback to verified baseline dataframe if it truly contains coords
        df = self.analyzer.active_baseline_data
        if df is not None and not df.empty and all(col in df.columns for col in ['x', 'y', 'lap_dist_pct']):
            return df
            
        return None


    def _build_film_room_payload(self, tel):
        replay_state_snap = self.telemetry.get_replay_state_snapshot()
        replay_state = "Playing" if self.telemetry._replay_is_actively_playing(replay_state_snap) else "Paused"
        replay_time = self._safe_scalar_float(self.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)

        target_df, mapped_lap, is_exact, dt, match_record, match_conf = self._find_lap_for_replay_time(replay_time)

        frame_row = None
        replay_pct = None
        if target_df is not None and not target_df.empty:
            if "session_time" in target_df.columns:
                try:
                    diffs = (target_df["session_time"].astype(float) - float(replay_time)).abs()
                    row_idx = diffs.idxmin()
                    frame_row = target_df.loc[row_idx]
                except Exception:
                    frame_row = target_df.iloc[-1]
            else:
                frame_row = target_df.iloc[-1]

            if frame_row is not None:
                try:
                    raw_pct = frame_row.get("lap_dist_pct", None) if hasattr(frame_row, "get") else None
                    if raw_pct is not None and not pd.isna(raw_pct):
                        replay_pct = float(raw_pct) % 1.0
                except Exception:
                    replay_pct = None

        # Never substitute live lap distance into film room. That causes the replay
        # marker to blink back to the live car when replay matching is temporarily thin.
        if replay_pct is None and self._last_replay_pct is not None:
            replay_pct = self._last_replay_pct

        focused_turn = self._get_replay_focused_turn(replay_pct) if replay_pct is not None else None
        internal_lap_str = str(mapped_lap) if mapped_lap >= 0 else "--"
        display_lap_value = self._film_room_display_lap_for_record(match_record, fallback=internal_lap_str) if match_record else internal_lap_str
        lap_str = str(display_lap_value) if display_lap_value not in [None, "", "--"] else "--"

        replay_scoped_laps = self._filter_laps_for_replay_context(self._lap_memory_pool(), replay_time=replay_time)
        valid_laps = [l for l in replay_scoped_laps if l.get("lap_time_seconds") and l.get("lap_time_seconds") > 0]
        clean_laps = [l for l in valid_laps if not l.get("incidents")]
        best_lap_record = None
        if valid_laps:
            target_laps = clean_laps if clean_laps else valid_laps
            best_lap_record = min(target_laps, key=lambda x: x["lap_time_seconds"])
        best_lap_val = best_lap_record.get("lap_time_seconds") if best_lap_record else None
        best_lap_text = self._format_time_value(best_lap_val, decimals=3) if best_lap_val not in [None, "--"] else "--"

        best_lap_turn = "--"
        if best_lap_record:
            try:
                best_turns = best_lap_record.get("all_turns") or {}
                if best_turns:
                    best_lap_turn = max(best_turns.items(), key=lambda kv: float(kv[1].get("time_loss_seconds", 0.0) or 0.0))[0]
            except Exception:
                best_lap_turn = "--"

        cumulative = {}
        root_counts = {}
        for lap in replay_scoped_laps:
            all_turns = lap.get("all_turns") or {}
            for turn_name, data in all_turns.items():
                loss = data.get("time_loss_seconds")
                if loss is None:
                    continue
                try:
                    loss_f = float(loss)
                except Exception:
                    continue
                cumulative[turn_name] = cumulative.get(turn_name, 0.0) + loss_f
                root = data.get("root_cause_stage") or data.get("diagnosis") or "Unknown"
                bucket = root_counts.setdefault(turn_name, {})
                bucket[root] = bucket.get(root, 0) + 1

        sorted_losses = sorted(cumulative.items(), key=lambda kv: kv[1], reverse=True)
        most_lost = sorted_losses[0][0] if sorted_losses else None
        root_trend = "--"
        if most_lost and most_lost in root_counts and root_counts[most_lost]:
            root_trend = max(root_counts[most_lost].items(), key=lambda kv: kv[1])[0]
        top_loss_turns = [{"turn": turn_name, "loss_seconds": round(float(loss_seconds), 3)} for turn_name, loss_seconds in sorted_losses[:3]]

        net_positions = "--"
        # Use the stored session_start_position from lap memory as the source of truth.
        # Fall back to self.session_start_position only if lap memory has nothing.
        # Avoid using current telemetry position which reflects replay-focused car, not player.
        session_start_position = next(
            (l.get("session_start_position") for l in replay_scoped_laps
             if isinstance(l.get("session_start_position"), int) and l["session_start_position"] > 0),
            None,
        )
        if session_start_position is None and isinstance(self.session_start_position, int) and self.session_start_position > 0:
            session_start_position = self.session_start_position

        # Finish position: use position field from last lap memory entry with a valid value
        session_finish_position = next(
            (l.get("position") for l in reversed(replay_scoped_laps)
             if isinstance(l.get("position"), int) and l["position"] > 0),
            None,
        )
        if session_finish_position is None and isinstance(self.last_confirmed_position, int) and self.last_confirmed_position > 0:
            session_finish_position = self.last_confirmed_position

        start_position = session_start_position if session_start_position else "--"
        finish_position = session_finish_position if session_finish_position else "--"
        if isinstance(start_position, int) and isinstance(finish_position, int) and start_position > 0 and finish_position > 0:
            net_positions = f"{start_position - finish_position:+d}"

        incidents_total = len(self.player_incident_memory) if self.player_incident_memory else int(self.last_incident_count or 0)
        camera_text = "Replay"
        try:
            cam_group = self._safe_scalar_int(self.telemetry.safe_get("CamGroupNumber", 0), 0)
            cam_num = self._safe_scalar_int(self.telemetry.safe_get("CamCameraNumber", 0), 0)
            for cam_name, cam_tuple in getattr(self.telemetry, "camera_presets", {}).items():
                try:
                    if int(cam_tuple[0]) == cam_group and int(cam_tuple[1]) == cam_num:
                        camera_text = cam_name.replace("_", " ").title()
                        break
                except Exception:
                    continue
        except Exception:
            pass

        event_label = focused_turn.get("name") if focused_turn else (most_lost or "Replay review")
        if match_conf == "none":
            headline = "Replay match is not confident yet."
            subtext = "I could not confidently match this replay frame to a captured lap. Finish or capture another lap, then try again."
        else:
            if replay_state == "Paused":
                if focused_turn:
                    headline = f"Film Room paused at {focused_turn.get('name', 'this section')}."
                elif mapped_lap >= 0:
                    headline = f"Film Room paused on lap {lap_str}."
                else:
                    headline = "Replay paused. Ask what went wrong here."
            else:
                if focused_turn:
                    headline = f"Film Room active. Reviewing {focused_turn.get('name', 'this section')}."
                else:
                    headline = "Film Room active. Ask for a replay moment or debrief."
            sub_bits = []
            if mapped_lap >= 0:
                if is_exact:
                    sub_bits.append(f"Matched replay to lap {lap_str}.")
                elif match_conf == "window":
                    sub_bits.append(f"Matched replay into lap {lap_str} using saved lap anchors.")
                else:
                    sub_bits.append(f"Nearest replay match is lap {lap_str} ({dt:.2f}s offset).")
            if focused_turn:
                sub_bits.append(f"Focused turn: {focused_turn.get('name', '--')}.")
            if most_lost:
                sub_bits.append(f"Biggest repeated loss: {most_lost}.")
            if root_trend not in [None, "--", "Unknown"]:
                sub_bits.append(f"Root cause trend: {root_trend}.")
            if not sub_bits:
                sub_bits.append("Use guided debrief, race summary, compare to baseline, or ask about the current frame.")
            subtext = " ".join(sub_bits).strip()

        semantics_packet = FilmRoomSemanticsBuilder.build_packet(
            replay_scoped_laps,
            focused_turn.get("name") if isinstance(focused_turn, dict) else None,
            incident_memory=list(getattr(self, "player_incident_memory", []) or []),
        )
        focused_turn_semantics = dict((semantics_packet or {}).get("focused_turn_semantics") or {})
        worst_3_turns = self._with_film_room_display_laps(list((semantics_packet or {}).get("worst_3_turns") or top_loss_turns or [])[:3], replay_scoped_laps)
        base_moments = list((semantics_packet or {}).get("moment_index") or [])
        try:
            base_moments.extend(self._event_journal_film_room_moments(limit=12))
            seen_moment_keys = set()
            deduped_moments = []
            for _m in sorted(base_moments, key=lambda x: (int(x.get("priority") or 99), str(x.get("label") or "")) if isinstance(x, dict) else (99, "")):
                if not isinstance(_m, dict):
                    continue
                _key = (_m.get("kind"), _m.get("lap"), _m.get("turn_name"), _m.get("session_time"))
                if _key in seen_moment_keys:
                    continue
                seen_moment_keys.add(_key)
                deduped_moments.append(_m)
            base_moments = deduped_moments[:30]
        except Exception:
            pass
        moment_index = self._with_film_room_display_moment_laps(base_moments, replay_scoped_laps)
        oval_film_packet = None
        if self._is_oval_mode_active():
            try:
                oval_seed_packet = {
                    "lap": lap_str,
                    "display_lap": lap_str,
                    "valor_lap": internal_lap_str,
                    "focused_turn": focused_turn.get("name") if isinstance(focused_turn, dict) else None,
                    "turn": focused_turn.get("name") if isinstance(focused_turn, dict) else None,
                    "replay_time": replay_time,
                }
                oval_film_packet = self._build_oval_film_room_context_packet(
                    oval_seed_packet,
                    replay_df=target_df,
                    focused_turn=focused_turn if isinstance(focused_turn, dict) else None,
                    selector="current",
                )
            except Exception as exc:
                oval_film_packet = {
                    "mode": "oval",
                    "film_room": True,
                    "available": False,
                    "summary": f"Oval Film Room context failed safely: {type(exc).__name__}.",
                    "coaching_cue": "Use the normal replay view and try again after another captured lap.",
                }
            if isinstance(oval_film_packet, dict):
                oval_summary = str(oval_film_packet.get("summary") or "").strip()
                oval_cue = str(oval_film_packet.get("coaching_cue") or "").strip()
                oval_bits = []
                if oval_summary:
                    oval_bits.append(f"Oval read: {oval_summary}")
                if oval_cue and oval_cue not in oval_summary:
                    oval_bits.append(oval_cue)
                if oval_bits:
                    # In Oval mode, make the Film Room subtext momentum/scrub/line
                    # focused while leaving Road mode completely untouched.
                    subtext = " ".join(oval_bits).strip()
        review_focus_text = "Viewing: --"
        if focused_turn:
            review_focus_text = f"Viewing: Lap {lap_str} · {focused_turn.get('name', '--')} · current"
        elif mapped_lap >= 0:
            review_focus_text = f"Viewing: Lap {lap_str}"
        if focused_turn and focused_turn_semantics and focused_turn_semantics.get("repeated_root_count", 0) >= 2:
            repeated_root = focused_turn_semantics.get("repeated_root_cause")
            if repeated_root not in [None, "", "Unknown"] and f"Repeated issue:" not in subtext:
                subtext = (subtext + f" Repeated issue: {repeated_root}.").strip()

        payload = {
            "headline": headline,
            "subtext": subtext,
            "replay_state": replay_state,
            "lap": lap_str,
            "valor_lap": internal_lap_str,
            "display_lap": lap_str,
            "replay_time": self._format_time_value(replay_time, decimals=1) if replay_time > 0 else "--",
            "event": event_label,
            "car": self.current_car_name,
            "camera": camera_text,
            "best_lap": best_lap_text,
            "best_lap_turn": best_lap_turn,
            "most_lost_turn": most_lost or "--",
            "root_cause_trend": root_trend,
            "net_positions": net_positions,
            "incidents": f"{incidents_total}x",
            "lap_count": len(valid_laps),
            "clean_laps": len(clean_laps),
            "start_position": start_position,
            "finish_position": finish_position,
            "top_loss_turns": top_loss_turns,
            "worst_3_turns": worst_3_turns,
            "worst_3_text": (semantics_packet or {}).get("worst_3_text"),
            "review_focus": review_focus_text,
            "moment_index": moment_index,
            "moment_index_text": (semantics_packet or {}).get("moment_index_text"),
            "replay_match_exact": bool(is_exact),
            "replay_match_offset_sec": round(float(dt), 3),
            "replay_match_confidence": match_conf,
            "focused_turn": focused_turn.get("name") if focused_turn else "--",
            "focused_turn_semantics": focused_turn_semantics,
            "turn_semantics_map": (semantics_packet or {}).get("turn_semantics_map") or {},
            "repeated_mistakes": (semantics_packet or {}).get("repeated_mistakes") or [],
            "course_mode": self.get_course_mode_state() if hasattr(self, "get_course_mode_state") else {},
            "film_room_semantic_mode": "oval" if self._is_oval_mode_active() else "road",
            "oval_film_room": oval_film_packet if isinstance(oval_film_packet, dict) else {},
        }
        return payload, target_df, focused_turn, frame_row, replay_pct

    def _is_main_ui_interacting(self):
        try:
            gui_checker = getattr(getattr(self, "gui", None), "_is_ui_interacting", None)
            if callable(gui_checker) and gui_checker():
                return True
        except Exception:
            pass
        try:
            return time.time() < float(getattr(self.root, "_valor_main_ui_interacting_until", 0.0) or 0.0)
        except Exception:
            return False

    def _main_gui_snapshot_due(self):
        try:
            now = time.time()
            interacting = self._is_main_ui_interacting()
            interval = (
                float(getattr(Config, "GUI_INTERACTION_REFRESH_INTERVAL_SEC", 0.60))
                if interacting
                else float(getattr(Config, "GUI_REFRESH_INTERVAL_SEC", 0.20))
            )
            last = float(getattr(self, "_last_main_gui_snapshot_refresh", 0.0) or 0.0)
            if (now - last) >= max(0.05, interval):
                self._last_main_gui_snapshot_refresh = now
                return True
            return False
        except Exception:
            return True

    def _refresh_overlay_packets_only(self, tel):
        """Keep overlay packets current without forcing the main Tk dashboard to redraw."""
        try:
            self._update_overlay_delta(tel)
            self._update_overlay_map(tel)
            self._update_overlay_coach(tel)
            self._update_overlay_radar(tel)
            self._update_overlay_field(tel)
            self._update_overlay_aura(tel)
        except Exception:
            pass



    def _refresh_gui_snapshot(self, tel):
        if not self._main_gui_snapshot_due():
            self._refresh_overlay_packets_only(tel)
            return

        baseline_status = "Loaded" if self.analyzer.active_baseline_data is not None else "Missing"
        mic_state = "Armed" if self.audio.mic_available else "Unavailable"
        self.gui.set_status_ribbon(
            session=self.session_type, track=self.human_track_name if self.session_context_ready else "--",
            car=self.current_car_name, baseline=baseline_status,
            sdk="Connected" if self.telemetry.last_ir_connected else "Offline",
            mic=mic_state, voice=self.gui.get_selected_voice(),
        )

        pace_text = self._estimate_target_band(self.optimal_lap_time_str)
        self.gui.update_track_session({
            "track_name": self.human_track_name if self.session_context_ready else "--",
            "car_name": self.current_car_name, "session_name": self.session_type,
            "baseline": baseline_status, "target_pace": pace_text.title() if pace_text else "--",
        })

        prev_film_room_state = bool(self.prev_film_room_state)
        detected_film_room_state = self._detect_film_room_state(tel)
        replay_time_now = self._safe_scalar_float(self.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
        if self.manual_live_screen_override and (tel.get("is_on_track", False) or replay_time_now <= 0.0):
            self.manual_live_screen_override = False
        self.in_film_room_state = detected_film_room_state and not self.manual_live_screen_override and self._film_room_enabled()
        self.prev_film_room_state = self.in_film_room_state
        if prev_film_room_state and not self.in_film_room_state:
            self.review_requires_fresh_lap = True
            self.review_reference_lap = self.last_lap_num

        # Do not let the live telemetry refresh steal the Team Hub page while
        # the driver is on track. Team Hub is a live-driving mode, not a static
        # settings page, so it must stay visible until the driver explicitly
        # returns to Live or opens Film Room.
        if self.in_film_room_state:
            self.in_team_hub_state = False
            self.gui.set_app_mode("film_room")
        elif bool(getattr(self, "in_team_hub_state", False)):
            self.gui.set_app_mode("team_hub")
        else:
            self.gui.set_app_mode("live")

        current_lap_time_val = self._canonical_current_lap_time(tel)

        snapshot = {
            "position": f"P{self._canonical_display_position(tel)}" if self._canonical_display_position(tel) > 0 else "P--",
            "gap_ahead": self._format_gap(self.last_f2_time), "gap_behind": self._format_gap(self.last_b2_time),
            "trend_ahead": self.gap_trend_ahead, "trend_behind": self.gap_trend_behind,
            "avg_pace": self._format_time_value(current_lap_time_val, decimals=3) if current_lap_time_val not in [None, "--"] else "--",
            "incidents": f"{self.last_incident_count}x",
        }
        self.gui.update_session_snapshot(snapshot)

        turns = self._current_turns_for_map()
        live_target_turn = self.school_focus.get("turn_name") if self.school_focus else None
        current_replay_df = None
        focused_turn = None
        payload = {}
        frame_row = None
        replay_pct = None
        replay_playing = False

        film_room_ui_should_refresh = False
        if self.in_film_room_state:
            # Rebuild film-room state only when replay state actually moves enough to matter.
            # That keeps the screen from feeling like it is constantly reloading itself.
            now_wall = time.time()
            replay_state_snap = self.telemetry.get_replay_state_snapshot()
            replay_playing = self.telemetry._replay_is_actively_playing(replay_state_snap)
            replay_time_key = round(float(replay_time_now), 1 if replay_playing else 2)
            build_key = (
                bool(replay_playing),
                replay_time_key,
                int(replay_state_snap.get("cam_car_idx", -1) or -1),
                int(replay_state_snap.get("cam_group", 0) or 0),
                int(replay_state_snap.get("cam_camera", 0) or 0),
            )
            min_refresh = 0.35 if replay_playing else 0.20
            if build_key != self._last_film_room_build_key and (now_wall - self._last_film_room_refresh) >= min_refresh:
                payload, current_replay_df, focused_turn, frame_row, replay_pct = self._build_film_room_payload(tel)
                self._last_film_room_refresh = now_wall
                self._last_film_room_build_key = build_key
                self.last_film_room_payload = dict(payload)
                self.last_replay_df = current_replay_df
                self.last_focused_turn = dict(focused_turn) if focused_turn else None
                self.last_film_room_target_car_idx = self.telemetry.get_player_car_idx() if hasattr(self.telemetry, "get_player_car_idx") else None
                self.last_film_room_packet = self._build_current_frame_packet(current_replay_df, frame_row, focused_turn, payload)
                if replay_pct is not None:
                    self._last_replay_pct = replay_pct
                film_room_ui_should_refresh = True
            else:
                payload = self.last_film_room_payload or {}
                current_replay_df = self.last_replay_df
                focused_turn = self.last_focused_turn
                replay_pct = self._last_replay_pct
        else:
            self.last_film_room_payload = {}
            self.last_replay_df = None
            self.last_focused_turn = None
            self.last_film_room_packet = None
            self.last_film_room_target_car_idx = None
            self._last_film_room_build_key = None
            if self.review_requires_fresh_lap:
                self.gui.update_target_ui(self._build_review_pending_target())
                live_target_turn = None

        self.gui.update_map_widget(
            turns=turns,
            current_pct=self._safe_scalar_float(tel.get("lap_dist_pct", None), 0.0) if not self.in_film_room_state else None,
            target_turn=live_target_turn,
            selected_turn=(focused_turn.get("name") if focused_turn else None),
            replay_pct=replay_pct if self.in_film_room_state else None,
            mode="film_room" if self.in_film_room_state else "live",
            geometry_df=self._resolve_map_geometry()
        )

        # O33: keep the built-in UI map ahead of overlay/radar work. Passing
        # another car is the heaviest racecraft transition; updating the UI map
        # first prevents overlay validation from making the live map appear frozen.
        self._refresh_overlay_packets_only(tel)

        if self.in_film_room_state and film_room_ui_should_refresh:
            self.gui.update_film_room_ui(payload, user_df=current_replay_df, base_df=self.analyzer.active_baseline_data, turn_def=focused_turn if isinstance(focused_turn, dict) else None)

        # FR05: Film Room Coaching Eyes. This is opt-in and delegated to the
        # Film Room controller so main remains a thin switchboard. It never
        # runs in live mode and does not mutate live coaching state.
        if self.in_film_room_state and getattr(self, "film_room_controller", None) is not None:
            try:
                eyes_packet = self.last_film_room_packet or payload or {}
                eyes_line = self.film_room_controller.maybe_coaching_eyes(
                    self,
                    eyes_packet,
                    replay_playing=bool(replay_playing),
                    replay_time=replay_time_now,
                )
                if eyes_line:
                    self.gui.log_message(f"VALOR (Film Room Eyes): {eyes_line}", "#00ffcc")
                    # Coaching Eyes is intentionally silent: the ding tells the
                    # driver a new insight is available, while the UI log keeps
                    # the analysis readable and askable without stealing the radio.
                    try:
                        if getattr(self, "audio", None) is not None and hasattr(self.audio, "play_beep"):
                            self.audio.play_beep("insight")
                    except Exception:
                        pass
            except Exception:
                pass

    def passive_monitoring_loop(self):
        while self.is_running:
            try:
                was_connected = bool(self.telemetry.last_ir_connected)
                if not self.telemetry.is_connected():
                    sdk_status = self._telemetry_sdk_status()
                    disconnect_reason = "sdk_varbuf_unstable" if (sdk_status.get("unstable") or sdk_status.get("unstable_reason")) else "sim_unavailable"
                    if was_connected or self.session_context_ready or self.last_session_num not in [-1, None] or disconnect_reason == "sdk_varbuf_unstable":
                        self.handle_sim_disconnect(reason=disconnect_reason)
                    else:
                        self._mark_waiting_for_iracing_session(reason="no_active_session")
                    time.sleep(0.5)
                    continue

                tel = self.telemetry.get_telemetry_snapshot()
                if not self._handle_connected_lifecycle(tel):
                    time.sleep(0.2)
                    continue
                current_time = time.time()
                self.session_time_remain = self._safe_scalar_float(self.telemetry.safe_get('SessionTimeRemain', 0.0), 0.0)

                try:
                    live_lap_timer = self._safe_scalar_float(self.telemetry.safe_get('LapCurrentLapTime', -1.0), -1.0)
                    if 0.0 <= live_lap_timer < 10000.0 and bool(tel.get('is_on_track', False)):
                        self._last_current_lap_time = live_lap_timer
                        self._last_current_lap_session_time = float(tel.get('session_time', 0.0) or 0.0)
                except Exception:
                    pass                # ── Deferred lap timing resolution ───────────────────────────────────────
                self._resolve_deferred_lap_analysis(tel, current_time)
                # ─────────────────────────────────────────────────────────────────────────

                # Session identity changes are handled above by the lifecycle
                # verifier. Do not hard-reset here; Practice→Qualifying→Race and
                # SDK reconnects must be classified before any state is cleared.

                current_display_pos = self._canonical_display_position(tel)
                if self.session_start_position is None and current_display_pos > 0: self.session_start_position = current_display_pos

                if not self.session_context_ready: self.check_track_and_baseline()
                elif self._handle_live_combo_drift():
                    time.sleep(0.2)
                    continue

                if tel['on_pit_road'] and tel['speed'] < 1.0 and self.last_lap_dist_pct > 0.10 and tel['lap_dist_pct'] < 0.05:
                    self.handle_reset_to_pits()

                self._emit_pre_race_calls(tel, current_time)

                with self.data_lock:
                    current_spotter = tel['spotter']
                    if current_spotter != self.spotter_pending_state:
                        self.spotter_pending_state, self.spotter_debounce_timer = current_spotter, current_time

                    pending_age = current_time - self.spotter_debounce_timer
                    side_ready_sec = 0.35
                    clear_ready_sec = 0.18

                    if current_spotter != self.last_spotter_state:
                        spoken = False
                        if current_spotter in [2, 3, 4] and pending_age >= side_ready_sec:
                            if current_spotter == 2:
                                spoken = self._speak_spotter("Car left.", max_age_sec=1.6, dedupe_key="spotter_left", min_gap_sec=1.2)
                            elif current_spotter == 3:
                                spoken = self._speak_spotter("Car right.", max_age_sec=1.6, dedupe_key="spotter_right", min_gap_sec=1.2)
                            elif current_spotter == 4:
                                spoken = self._speak_spotter("Cars both sides.", max_age_sec=1.8, dedupe_key="spotter_both", min_gap_sec=1.2)
                            if spoken:
                                self.last_spotter_state, self.last_spotter_call_time = current_spotter, current_time
                        elif current_spotter == 1 and self.last_spotter_state in [2, 3, 4] and pending_age >= clear_ready_sec:
                            spoken = self._speak_spotter(
                                "Clear left." if self.last_spotter_state == 2 else "Clear right." if self.last_spotter_state == 3 else "Clear all around.",
                                max_age_sec=1.0,
                                dedupe_key="spotter_clear",
                                min_gap_sec=0.8,
                            )
                            if spoken:
                                previous_side_state = self.last_spotter_state
                                self.last_spotter_state, self.last_spotter_call_time = current_spotter, current_time
                                self._queue_side_by_side_survived_flavor(tel, current_time, previous_side_state)
                            elif self._active_audio_category() in {"coaching", "ptt"}:
                                previous_side_state = self.last_spotter_state
                                self.last_spotter_state, self.last_spotter_call_time = current_spotter, current_time
                                self._queue_side_by_side_survived_flavor(tel, current_time, previous_side_state)
                    elif current_spotter in [2, 3, 4] and (current_time - self.last_spotter_call_time) > 2.25:
                        spoken = self._speak_spotter(
                            "Still there left." if current_spotter == 2 else "Still there right." if current_spotter == 3 else "Still there both sides.",
                            max_age_sec=1.2,
                            dedupe_key=f"spotter_still_{current_spotter}",
                            min_gap_sec=2.0,
                        )
                        if spoken:
                            self.last_spotter_call_time = current_time

                    self._process_flag_update(tel, current_time)
                    self._maybe_emit_passive_flavor_events(tel, current_time)

                    if tel['incidents'] > self.last_incident_count:
                        diff = tel['incidents'] - self.last_incident_count
                        self.lap_is_valid = False
                        incident_pct = self._safe_scalar_float(tel.get('lap_dist_pct', 0.0), 0.0)
                        incident_loc = self.analyzer.describe_incident_location(incident_pct)
                        self.lap_incident_events.append(f"{diff}x {incident_loc}")
                        incident_marker = {
                            "session_time": round(float(tel.get('session_time', 0.0) or 0.0), 3),
                            "session_num": int(self.last_session_num if self.last_session_num not in [None, -1] else tel.get('session_num', -1) or -1),
                            "session_type": self.session_type,
                            "lap": int(tel.get('lap', 0) or 0),
                            "lap_dist_pct": round(incident_pct, 6),
                            "location": incident_loc,
                            "incidents_added": int(diff),
                        }
                        self.current_lap_incident_markers.append(incident_marker)
                        self.player_incident_memory.append(dict(incident_marker))
                        if len(self.player_incident_memory) > 200:
                            self.player_incident_memory = self.player_incident_memory[-200:]
                        if current_time - self.last_incident_call_time > 10 and self.ai:
                            self._speak_tactical("Big one. Reset and refocus." if (self.last_speed - tel['speed']) > 35 else f"Copy that, {diff}x.", lane="racecraft", priority=1, max_age_sec=2.5, dedupe_key="racecraft_incident", min_gap_sec=6.0)
                            self.last_incident_call_time = current_time
                        self._queue_incident_reset_flavor(tel, current_time, diff=diff)
                        self.gui.log_message(f"INCIDENT: {diff}x recorded {incident_loc}. Total {tel['incidents']}x.", "#ff3333")
                        self.last_incident_count = tel['incidents']

                    current_pos = self._canonical_display_position(tel)
                    self.raw_position = current_pos
                    if current_pos != self.pending_position:
                        self.pending_position, self.position_stable_time = current_pos, current_time
                    if current_pos > 0 and current_pos != self.last_confirmed_position and (current_time - self.position_stable_time > 1.5):
                        self.last_confirmed_position = current_pos

                    if tel['on_pit_road']:
                        self.was_on_pit_road = True
                    elif self.was_on_pit_road and tel['is_on_track'] and tel['speed'] > 5:
                        self.was_on_pit_road = False
                        self.last_pit_exit_time = current_time
                        self.current_stint_start_lap, self.current_stint_start_fuel = tel['lap'], tel['fuel_level']

                        # Race grid starts can look like a pit-road transition because
                        # was_on_pit_road starts True defensively. Do not arm out-lap
                        # suppression for a real race launch on lap 1. This is deliberately
                        # narrow and leaves practice/qualifying pit exits unchanged.
                        current_completed_laps_for_start = self._safe_scalar_int(tel.get('lap_completed', 0), 0)
                        current_live_lap_for_start = self._safe_scalar_int(tel.get('lap', 0), 0)
                        # Race starts often look like a pit-exit transition because
                        # Valor defensively initializes was_on_pit_road=True while
                        # the SDK is settling. Do not require the green flag bit here:
                        # during grid/formation/green transitions the flag can lag,
                        # and arming out-lap suppression would incorrectly throw away
                        # race Lap 1. Real mid-race pit exits have completed_laps > 0.
                        race_grid_launch = bool(
                            self._is_race_session_context(tel)
                            and current_completed_laps_for_start <= 0
                            and current_live_lap_for_start <= 1
                            and not tel.get('on_pit_road', False)
                        )

                        if race_grid_launch:
                            self.out_lap_active = False
                            self.skip_next_lap_analysis = False
                            self.reset_pending = False
                            self.out_lap_start_lap = None
                            self.out_lap_start_completed_laps = None
                            self.gui.log_message("SYSTEM: Race launch detected. Lap 1 kept live; out-lap suppression bypassed.", "#33ff99")
                        else:
                            self.out_lap_active, self.skip_next_lap_analysis, self.reset_pending = True, True, False
                            self.current_lap_data, self.lap_incident_events, self.current_lap_incident_markers, self.last_live_turn_feedback, self.lap_is_valid, self.traffic_grade, self.last_turn_analysis = [], [], [], None, True, "Clear", {}
                            self.live_focus_checkpoint_fired, self.live_focus_lap_number, self.live_focus_turn_name, self.last_crossing_session_time = False, -1, None, None
                            self.out_lap_start_lap = tel['lap']
                            self.out_lap_start_completed_laps = current_completed_laps_for_start
                            if self.ai:
                                self.trigger_pit_exit_motivation()
                            self._emit_flavor_event("pit_exit", {"now": current_time, "lap": tel.get('lap', self.last_lap_num)}, source="pit_exit")

                    current_live_lap = self._safe_scalar_int(tel.get('lap', 0), 0)
                    current_completed_laps = self._safe_scalar_int(tel.get('lap_completed', 0), 0)

                    # Some practice/qualifying sessions advance Lap at the start/finish
                    # line but do not advance LapCompleted until the next full timed lap.
                    # Clear the out-lap latch on that live-lap transition so the first
                    # actual timed lap is analyzed instead of being thrown away.
                    self._complete_outlap_transition_without_lapcompleted(tel, current_time, reason="live_lap_transition")

                    if self.last_lap_completed_count == -1 or current_completed_laps < self.last_lap_completed_count:
                        self.last_lap_completed_count = current_completed_laps
                        self.last_lap_num = current_live_lap
                        self.lap_incident_events = []
                        self.last_crossing_session_time = None
                    elif current_completed_laps > self.last_lap_completed_count:
                        # Race Lap 1 is a scored lap, not an out-lap. If the
                        # defensive pit-exit/out-lap latch was armed while the
                        # SDK/session identity was settling, clear it before the
                        # lap-crossing suppression check so Lap 1 still analyzes.
                        self._clear_false_race_outlap_state(
                            tel,
                            reason="before_lap_crossing",
                        )
                        outlap_ready = self._outlap_completion_ready(tel, current_time)
                        race_lap_one_completion = bool(
                            self._is_race_session_context(tel)
                            and current_completed_laps <= 1
                            and self._safe_scalar_int(getattr(self, "out_lap_start_completed_laps", 0), 0) <= 0
                        )
                        if race_lap_one_completion and (self.out_lap_active or self.skip_next_lap_analysis):
                            self._clear_false_race_outlap_state(tel, reason="lap_one_completion")
                            outlap_ready = False
                        outlap_suppressed_crossing = bool((not race_lap_one_completion) and outlap_ready and (self.out_lap_active or self.skip_next_lap_analysis))
                        completed_lap = current_completed_laps
                        derived_lap_time = tel['session_time'] - self.last_crossing_session_time if self.last_crossing_session_time and tel['session_time'] >= self.last_crossing_session_time else None
                        pre_cross_lap_time = float(self._last_current_lap_time) if self._last_current_lap_time not in [None, ''] else None
                        buffer_lap_time = self._derive_lap_time_from_buffer(self.current_lap_data, tel.get('session_time'))
                        cached_lap = completed_lap
                        self.last_crossing_session_time = tel['session_time']
                        self.last_lap_completed_wall_time = current_time
                        self.last_lap_num = current_live_lap
                        self.last_lap_completed_count = current_completed_laps
                        self._last_current_lap_time = None
                        self._last_current_lap_session_time = None

                        current_f2 = self.last_f2_time
                        current_b2 = self.last_b2_time
                        if self.prev_lap_f2_time > 0 and current_f2 > 0:
                            delta_ahead = current_f2 - self.prev_lap_f2_time
                            self.gap_delta_ahead_last_lap = round(delta_ahead, 2)
                            self.gap_trend_ahead = "Catching" if delta_ahead < -0.1 else "Dropping" if delta_ahead > 0.1 else "Steady"
                        else: self.gap_trend_ahead, self.gap_delta_ahead_last_lap = "Unknown", 0.0
                        
                        if self.prev_lap_b2_time > 0 and current_b2 > 0:
                            delta_behind = current_b2 - self.prev_lap_b2_time
                            self.gap_delta_behind_last_lap = round(delta_behind, 2)
                            self.gap_trend_behind = "Catching" if delta_behind < -0.1 else "Dropping" if delta_behind > 0.1 else "Steady"
                        else: self.gap_trend_behind, self.gap_delta_behind_last_lap = "Unknown", 0.0
                        
                        self.prev_lap_f2_time = current_f2
                        self.prev_lap_b2_time = current_b2

                        self._log_lap_timing_capture(tel, cached_lap, derived_lap_time, pre_cross_lap_time, buffer_lap_time)

                        if self.out_lap_active and outlap_ready:
                            self._maybe_lock_outlap_lap_offset(current_completed_laps)
                            if self.ai:
                                self.trigger_outlap_complete_motivation()
                            self.out_lap_active = False
                            self.out_lap_start_lap = None
                            self.out_lap_start_completed_laps = None

                        if outlap_suppressed_crossing:
                            self.skip_next_lap_analysis, self.current_lap_data, self.lap_incident_events, self.current_lap_incident_markers, self.last_live_turn_feedback, self.lap_is_valid, self.traffic_grade, self.live_focus_checkpoint_fired = False, [], [], [], None, True, "Clear", False
                            self.out_lap_start_lap = None
                            self.out_lap_start_completed_laps = None
                            for t in self.lap_triggers.values(): t["fired"] = False
                            self.gui.log_message("SYSTEM: Out lap complete. Lap 1 timing starts now; live coaching re-armed.", "#33ff99")
                        else:
                            if not self.race_finished and not self.out_lap_active and self.ai:
                                # Freeze the completed lap immediately, then start a fresh live
                                # buffer for the new lap. The speech/analysis waits for settled
                                # LapLastLapTime, but the telemetry rows must remain scoped to
                                # the lap that just ended.
                                completed_lap_rows = list(self.current_lap_data or [])
                                completed_incidents = list(self.lap_incident_events or [])
                                completed_markers = list(self.current_lap_incident_markers or [])
                                completed_valid = bool(self.lap_is_valid)
                                display_lap = self._display_lap_for_completed_lap(cached_lap)
                                self._deferred_lap_info = {
                                    'lap': display_lap,
                                    'sim_lap': cached_lap,
                                    'iracing_completed_lap': cached_lap,
                                    'position': self.last_confirmed_position if self.last_confirmed_position > 0 else current_pos,
                                    'wall_time': current_time,
                                    'llt_snapshot': float(tel.get('last_lap_time') or 0.0),
                                    'derived_time': derived_lap_time,
                                    'pre_cross_time': pre_cross_lap_time,
                                    'buffer_time': buffer_lap_time,
                                    'lap_data_snapshot': completed_lap_rows,
                                    'incidents_snapshot': completed_incidents,
                                    'incident_markers_snapshot': completed_markers,
                                    'lap_valid_snapshot': completed_valid,
                                }
                                self.current_lap_data = []
                                self.lap_incident_events = []
                                self.current_lap_incident_markers = []
                                self.last_live_turn_feedback = None
                                self.lap_is_valid = True
                                self.live_focus_checkpoint_fired = False
                                self.live_focus_lap_number = -1
                                self.live_focus_turn_name = None
                            self.traffic_grade = "Clear"
                            for t in self.lap_triggers.values(): t["fired"] = False
                    else:
                        self.last_lap_num = current_live_lap

                    if tel['is_on_track']:
                        self.current_lap_data.append(tel)
                        if self.school_focus and self.last_live_turn_feedback is None:
                            live_res, lf_cf, lf_ln, lf_tn = self.analyzer.evaluate_active_turn_immediately(tel, self.current_lap_data, self.school_focus, self.live_focus_checkpoint_fired, self.live_focus_lap_number)
                            self.live_focus_checkpoint_fired, self.live_focus_lap_number, self.live_focus_turn_name = lf_cf, lf_ln, lf_tn
                            if live_res:
                                self.last_live_turn_feedback = live_res
                        if len(self.current_lap_data) > 6000: self.current_lap_data = self.current_lap_data[-6000:]
                        if not self.out_lap_active and not self.race_finished:
                            curr = tel['lap_dist_pct']
                            prev = self.last_lap_dist_pct
                            if curr < 0.2 and prev > 0.8: prev -= 1.0
                            for t_dist, t_info in self.lap_triggers.items():
                                if not t_info["fired"]:
                                    t = t_dist
                                    if t > 0.8 and curr < 0.2: t -= 1.0
                                    if prev < t <= curr and self.ai:
                                        t_info["fired"] = True
                                        self.trigger_mid_lap_update(t_dist, tel, t_info["type"])
                    self.last_lap_dist_pct = tel['lap_dist_pct']

                self._maybe_finalize_race_finish(tel, current_time)
                self._update_racecraft_state(tel, current_time)
                self.last_speed = tel['speed']
                self._refresh_gui_snapshot(tel)
            except Exception as e:
                self.gui.log_message(f"SYSTEM ERROR (Passive Loop): {type(e).__name__} {e}", "#ff3333")
                time.sleep(0.5)
            time.sleep(0.016)


    def _get_active_focus_packet(self):
        with self.data_lock:
            focus = self.school_focus
            ready = self.session_context_ready
            baseline_loaded = self.analyzer.active_baseline_data is not None
            review_pending = bool(self.review_requires_fresh_lap)
        if review_pending:
            return json.dumps({
                "needs_fresh_lap_after_review": True,
                "message": "I need one more completed lap after replay review before I can give you fresh live coaching."
            }, default=str)
        if not ready or not baseline_loaded or not focus:
            return "No active turn assignment."
        return json.dumps({
            "current_target_turn": focus.get("turn_name"), "issue": focus.get("diagnosis"), "technique": focus.get("technique_combined"),
            "time_loss_seconds": focus.get("time_loss_seconds"), "reported_time_loss": self.ai.format_turn_loss_call(focus.get("time_loss_seconds")) if self.ai else focus.get("time_loss_seconds"),
            "visible_loss_stage": focus.get("visible_loss_stage"), "root_cause_stage": focus.get("root_cause_stage"),
            "stage_chain_summary": focus.get("stage_chain_summary"), "trail_brake_is_primary": focus.get("trail_brake_is_primary"),
        }, default=str)

    def _get_last_turn_analysis_packet(self):
        with self.data_lock:
            if not self.last_turn_analysis: return "No full turn timing packet available."
            return json.dumps({
                name: {
                    "time_loss_seconds": data.get("time_loss_seconds"), "visible_loss_stage": data.get("visible_loss_stage"),
                    "root_cause_stage": data.get("root_cause_stage"), "stage_chain_summary": data.get("stage_chain_summary"),
                    "trail_brake_is_primary": data.get("trail_brake_is_primary"), "technique": data.get("technique_combined"),
                } for name, data in self.last_turn_analysis.items()
            }, default=str)

    def _is_spoken_coaching_loop_enabled(self):
        try:
            return bool(getattr(self, "spoken_coaching_loop_enabled", getattr(Config, "COACHING_LOOP_SPOKEN_ENABLED_DEFAULT", True)))
        except Exception:
            return bool(getattr(Config, "COACHING_LOOP_SPOKEN_ENABLED_DEFAULT", True))

    def _apply_spoken_coaching_loop_state(self, enabled=True, *, persist=True, update_gui=True, source=""):
        enabled = bool(enabled)
        self.spoken_coaching_loop_enabled = enabled
        if update_gui:
            try:
                setter = getattr(getattr(self, "gui", None), "set_coaching_loop_display", None)
                if callable(setter):
                    setter(enabled)
            except Exception:
                pass
        if persist:
            try:
                self._save_local_audio_settings_payload(spoken_coaching_loop_enabled=enabled)
            except Exception as e:
                try:
                    self.gui.log_message(f"SYSTEM: Could not save coaching loop setting: {e}", "#ffaa00")
                except Exception:
                    pass
        if str(source or "").lower() != "startup":
            try:
                self.gui.log_message(
                    "SYSTEM: Spoken coaching loop ON." if enabled else "SYSTEM: Spoken coaching loop QUIET. Analysis, overlays, Film Room, and PTT stay active.",
                    "#33ff99" if enabled else "#ffaa00",
                )
            except Exception:
                pass
        return enabled

    def _toggle_spoken_coaching_loop(self):
        current = self._is_spoken_coaching_loop_enabled()
        return self._apply_spoken_coaching_loop_state(not current, persist=True, update_gui=True, source="gui")

    def _normalize_pulse_coach_style(self, value):
        text = str(value or "Clean").strip().lower()
        if text in {"race", "race engineer", "engineer"}:
            return "Race"
        if text in {"arcade", "game", "synth"}:
            return "Arcade"
        return "Clean"

    def _normalize_pulse_coach_volume(self, value):
        text = str(value or "Normal").strip().lower()
        if text in {"low", "quiet", "subtle", "0.25", "0.28", "25", "28"}:
            return "Low"
        if text in {"high", "loud", "max", "0.7", "0.70", "70"}:
            return "High"
        return "Normal"

    def _pulse_volume_scalar(self, volume_label=None):
        label = self._normalize_pulse_coach_volume(volume_label or getattr(self, "pulse_coach_volume", "Normal"))
        return {"Low": 0.24, "Normal": 0.42, "High": 0.68}.get(label, 0.42)

    def _new_pulse_coach_runtime_state(self):
        return {
            "key": "",
            "lap": None,
            "turn": "",
            "brake_now_fired": False,
            "entered_brake_zone": False,
            "reported": False,
            "first_brake_signed_m": None,
            "max_brake_pct": 0.0,
            "fast_release_hits": 0,
            "slow_release_hits": 0,
            "peak_hold_count": 0,
            "last_peak_hold_at": 0.0,
            "trail_started": False,
            "release_complete_fired": False,
            "result_event": "",
            "trail_ticks": set(),
            "created_at": time.time(),
        }

    def _apply_pulse_coach_settings(self, *, enabled=None, style=None, volume=None, persist=True, update_gui=True, source=""):
        if enabled is not None:
            self.pulse_coach_enabled = bool(enabled)
        if style not in [None, ""]:
            self.pulse_coach_style = self._normalize_pulse_coach_style(style)
        if volume not in [None, ""]:
            self.pulse_coach_volume = self._normalize_pulse_coach_volume(volume)
        if update_gui:
            try:
                setter = getattr(getattr(self, "gui", None), "set_pulse_coach_settings", None)
                if callable(setter):
                    setter({
                        "enabled": bool(getattr(self, "pulse_coach_enabled", False)),
                        "style": str(getattr(self, "pulse_coach_style", "Clean") or "Clean"),
                        "volume": str(getattr(self, "pulse_coach_volume", "Normal") or "Normal"),
                    })
            except Exception:
                pass
        if persist:
            try:
                self._save_local_audio_settings_payload(
                    pulse_coach_enabled=bool(getattr(self, "pulse_coach_enabled", False)),
                    pulse_coach_style=str(getattr(self, "pulse_coach_style", "Clean") or "Clean"),
                    pulse_coach_volume=str(getattr(self, "pulse_coach_volume", "Normal") or "Normal"),
                )
            except Exception as e:
                try:
                    self.gui.log_message(f"SYSTEM: Could not save Pulse Coach setting: {e}", "#ffaa00")
                except Exception:
                    pass
        if str(source or "").lower() not in {"startup", "silent"}:
            try:
                if bool(getattr(self, "pulse_coach_enabled", False)):
                    self.gui.log_message(f"SYSTEM: Pulse Coach ON — {self.pulse_coach_volume} / {self.pulse_coach_style}.", "#33ff99")
                else:
                    self.gui.log_message("SYSTEM: Pulse Coach OFF.", "#ffaa00")
            except Exception:
                pass
        return {
            "enabled": bool(getattr(self, "pulse_coach_enabled", False)),
            "style": str(getattr(self, "pulse_coach_style", "Clean") or "Clean"),
            "volume": str(getattr(self, "pulse_coach_volume", "Normal") or "Normal"),
        }

    def _pulse_event_specs(self, event_key, *, trail_index=None):
        style = self._normalize_pulse_coach_style(getattr(self, "pulse_coach_style", "Clean"))
        key = str(event_key or "").strip().lower()

        # Pulse Coach sound language, revised for usefulness:
        # - Mostly steady tones, not flashy sweeps.
        # - Brake/hold/trail/release all share a recognizable family.
        # - Result tones are obvious but short so they do not annoy the driver.
        # Spec tuple: (frequency_hz or (start_hz, end_hz), duration_sec, gap_after_sec)
        trail_banks = {
            "Clean": [(880, 0.052, 0.0), (720, 0.052, 0.0), (560, 0.054, 0.0), (420, 0.058, 0.0)],
            "Race":  [(740, 0.050, 0.0), (620, 0.052, 0.0), (500, 0.054, 0.0), (380, 0.060, 0.0)],
            "Arcade": [(980, 0.048, 0.0), (780, 0.050, 0.0), (600, 0.052, 0.0), (440, 0.056, 0.0)],
        }
        if key == "trail_release" and trail_index is not None:
            bank = trail_banks.get(style, trail_banks["Clean"])
            idx = max(0, min(len(bank) - 1, int(trail_index)))
            return [bank[idx]]

        clean = {
            # Live brake sentence.
            # Brake marker: clear double cue. Not fancy, just unmistakable.
            "brake_now": [(1040, 0.060, 0.030), (1040, 0.060, 0.0)],
            # Peak hold: same family as marker, softer/single so it reads as "stay here".
            "peak_hold": [(920, 0.048, 0.0)],
            # Trail start: one clear lower handoff tone.
            "trail_start": [(740, 0.070, 0.0)],
            # Full preview fallback if the help menu plays trail_release directly.
            "trail_release": [(880, 0.052, 0.050), (720, 0.052, 0.050), (560, 0.054, 0.050), (420, 0.058, 0.0)],
            # Release complete: final soft confirm, different but not goofy.
            "release_complete": [(620, 0.050, 0.018), (840, 0.060, 0.0)],
            # Diagnostics.
            "missed_marker": [(260, 0.115, 0.045), (260, 0.115, 0.0)],
            "missed_peak": [(520, 0.060, 0.035), (380, 0.090, 0.0)],
            "release_fast": [(1260, 0.035, 0.030), (1260, 0.035, 0.030), (1260, 0.035, 0.0)],
            "release_slow": [(340, 0.150, 0.030), (300, 0.150, 0.0)],
            "clean_zone": [(720, 0.055, 0.030), (960, 0.065, 0.0)],
        }
        race = {
            "brake_now": [(860, 0.060, 0.030), (860, 0.060, 0.0)],
            "peak_hold": [(760, 0.048, 0.0)],
            "trail_start": [(620, 0.070, 0.0)],
            "trail_release": [(740, 0.050, 0.048), (620, 0.052, 0.048), (500, 0.054, 0.048), (380, 0.060, 0.0)],
            "release_complete": [(520, 0.050, 0.018), (700, 0.060, 0.0)],
            "missed_marker": [(220, 0.125, 0.045), (220, 0.125, 0.0)],
            "missed_peak": [(440, 0.060, 0.035), (320, 0.095, 0.0)],
            "release_fast": [(1080, 0.035, 0.030), (1080, 0.035, 0.030), (1080, 0.035, 0.0)],
            "release_slow": [(300, 0.155, 0.030), (265, 0.155, 0.0)],
            "clean_zone": [(600, 0.055, 0.030), (820, 0.065, 0.0)],
        }
        arcade = {
            # Still brighter than Clean/Race, but no more wild sci-fi sweeps.
            "brake_now": [(1180, 0.055, 0.026), (1180, 0.055, 0.0)],
            "peak_hold": [(1040, 0.044, 0.0)],
            "trail_start": [(820, 0.062, 0.0)],
            "trail_release": [(980, 0.048, 0.044), (780, 0.050, 0.044), (600, 0.052, 0.044), (440, 0.056, 0.0)],
            "release_complete": [(700, 0.048, 0.016), (1040, 0.058, 0.0)],
            "missed_marker": [(240, 0.105, 0.040), (240, 0.105, 0.040), (200, 0.120, 0.0)],
            "missed_peak": [(620, 0.050, 0.030), (440, 0.080, 0.0)],
            "release_fast": [(1420, 0.030, 0.026), (1420, 0.030, 0.026), (1420, 0.030, 0.0)],
            "release_slow": [(380, 0.135, 0.030), (320, 0.145, 0.0)],
            "clean_zone": [(820, 0.045, 0.024), (1080, 0.055, 0.0)],
        }
        bank = arcade if style == "Arcade" else race if style == "Race" else clean
        return bank.get(key, clean.get(key, clean.get("brake_now")))

    def _pulse_make_sound(self, freq, duration, volume):
        try:
            import pygame
            if not pygame.mixer.get_init():
                return None
            init = pygame.mixer.get_init() or (24000, -16, 1)
            sample_rate = int(init[0] or 24000)
            channels = int(init[2] or 1) if len(init) >= 3 else 1
            duration = max(0.015, min(0.35, float(duration)))
            n = max(32, int(sample_rate * duration))
            t = np.linspace(0.0, duration, n, endpoint=False)

            try:
                if isinstance(freq, (tuple, list)) and len(freq) >= 2:
                    f0 = float(freq[0])
                    f1 = float(freq[1])
                    inst = np.linspace(f0, f1, n, endpoint=False)
                    phase = 2.0 * np.pi * np.cumsum(inst) / float(sample_rate)
                else:
                    phase = 2.0 * np.pi * float(freq) * t
            except Exception:
                phase = 2.0 * np.pi * 800.0 * t

            # Keep the cue practical: mostly a clean sine wave with a tiny
            # harmonic edge so it remains audible over engine noise without
            # sounding like a toy notification.
            wave = (0.96 * np.sin(phase)) + (0.04 * np.sin(phase * 2.0))
            env = np.ones_like(wave)
            edge = max(4, int(sample_rate * 0.006))
            if edge * 2 < n:
                env[:edge] = np.linspace(0.0, 1.0, edge)
                env[-edge:] = np.linspace(1.0, 0.0, edge)
            arr = (wave * env * max(0.0, min(1.0, float(volume))) * 32767.0).astype(np.int16)
            if channels >= 2:
                arr = np.repeat(arr[:, None], channels, axis=1)
            return pygame.sndarray.make_sound(arr)
        except Exception:
            return None

    def _pulse_channel_obj(self):
        try:
            import pygame
            if not pygame.mixer.get_init():
                return None
            if self._pulse_channel is None:
                self._pulse_channel = pygame.mixer.Channel(1)
            return self._pulse_channel
        except Exception:
            return None

    def _pulse_play_event(self, event_key, *, preview=False, trail_index=None):
        try:
            key = str(event_key or "").strip().lower()
            if not key:
                return False
            now = time.time()
            if preview:
                if now - float(getattr(self, "_pulse_preview_last_at", 0.0) or 0.0) < 0.12:
                    return False
                self._pulse_preview_last_at = now
            else:
                last = float((getattr(self, "_pulse_last_play_at", {}) or {}).get(key, 0.0) or 0.0)
                min_gap_by_key = {
                    "peak_hold": 0.19,
                    "trail_release": 0.10,
                    "trail_start": 0.22,
                    "release_complete": 0.28,
                    "brake_now": 0.45,
                }
                min_gap = float(min_gap_by_key.get(key, 0.35))
                if now - last < min_gap:
                    return False
                self._pulse_last_play_at[key] = now
            specs = self._pulse_event_specs(key, trail_index=trail_index)
            volume = self._pulse_volume_scalar() * (0.85 if not preview else 1.0)
            threading.Thread(target=self._pulse_play_specs_thread, args=(specs, volume), daemon=True).start()
            return True
        except Exception:
            return False

    def _pulse_play_specs_thread(self, specs, volume):
        try:
            channel = self._pulse_channel_obj()
            if channel is None:
                return
            lock = getattr(self, "_pulse_play_lock", None)
            if lock is None:
                self._pulse_play_lock = threading.RLock()
                lock = self._pulse_play_lock
            with lock:
                for freq, dur, gap in list(specs or []):
                    sound = self._pulse_make_sound(freq, dur, volume)
                    if sound is not None:
                        channel.play(sound)
                        time.sleep(max(0.0, float(dur)) + max(0.0, float(gap)))
        except Exception:
            pass

    def _pulse_play_event_after_delay(self, event_key, delay_sec=0.25):
        try:
            key = str(event_key or "").strip().lower()
            delay = max(0.0, min(1.25, float(delay_sec)))
            def _run():
                try:
                    time.sleep(delay)
                    self._pulse_play_event(key)
                except Exception:
                    pass
            threading.Thread(target=_run, daemon=True).start()
            return True
        except Exception:
            return False

    def _pulse_coach_runtime_key(self, coach_packet, tel):
        try:
            lap = self._safe_scalar_int((tel or {}).get("lap", coach_packet.get("lap")), getattr(self, "last_lap_num", 0))
            turn = str(coach_packet.get("next_turn") or coach_packet.get("next_turn_num") or "turn").strip()
            bs = self._safe_scalar_float(coach_packet.get("brake_start_pct"), None)
            if bs is None:
                bs = 0.0
            return f"{lap}|{turn}|{float(bs):.5f}"
        except Exception:
            return ""

    def _pulse_coach_update(self, coach_packet, tel=None):
        """Dynamic brake-coaching tone state machine.

        Pulse Coach now plays the braking zone as one continuous audio sentence:
        marker -> peak-hold pulse -> trail-start tone -> descending release ->
        release-complete tick -> one delayed diagnostic result.
        """
        try:
            if not bool(getattr(self, "pulse_coach_enabled", False)):
                return
            if getattr(self, "in_film_room_state", False):
                return
            tel = tel if isinstance(tel, dict) else {}
            pkt = coach_packet if isinstance(coach_packet, dict) else {}
            if not pkt or not bool(pkt.get("enabled", True)):
                return
            if bool(tel.get("on_pit_road", False)) or bool(tel.get("is_on_pit_road", False)):
                return

            peak = self._safe_scalar_float(pkt.get("peak_brake_pct", pkt.get("target_brake_pct", 0.0)), 0.0)
            braking_required = bool(pkt.get("braking_required", peak >= 8.0)) and peak >= 8.0
            if not braking_required:
                self._pulse_coach_state = self._new_pulse_coach_runtime_state()
                return

            key = self._pulse_coach_runtime_key(pkt, tel)
            state = getattr(self, "_pulse_coach_state", None)
            if not isinstance(state, dict) or state.get("key") != key:
                state = self._new_pulse_coach_runtime_state()
                state["key"] = key
                state["lap"] = self._safe_scalar_int(tel.get("lap"), getattr(self, "last_lap_num", None))
                state["turn"] = str(pkt.get("next_turn") or pkt.get("next_turn_num") or "")
                self._pulse_coach_state = state

            phase = str(pkt.get("phase") or "cruise").strip().lower()
            lap_pct = self._safe_overlay_pct(pkt.get("lap_dist_pct", tel.get("lap_dist_pct", getattr(self, "last_lap_dist_pct", 0.0))), 0.0) or 0.0
            brake_pct = self._safe_scalar_float(pkt.get("driver_brake_pct", pkt.get("brake_pct", tel.get("brake", 0.0))), 0.0)
            target_brake = self._safe_scalar_float(pkt.get("baseline_brake_pct", pkt.get("target_brake_pct", 0.0)), 0.0)
            time_to_brake = self._safe_scalar_float(pkt.get("time_to_brake_sec"), None)
            dist_to_brake = self._safe_scalar_float(pkt.get("distance_to_brake_m"), None)
            track_len = self._safe_scalar_float(pkt.get("track_length_m", getattr(self.analyzer, "track_length_m", 5000.0)), 5000.0)
            bs = self._safe_overlay_pct(pkt.get("brake_start_pct"), None)

            if brake_pct > float(state.get("max_brake_pct", 0.0) or 0.0):
                state["max_brake_pct"] = float(brake_pct)

            if brake_pct >= 8.0 and state.get("first_brake_signed_m") is None:
                signed_m = None
                try:
                    if bs is not None and track_len:
                        if phase in {"cruise", "armed", "approach"} and dist_to_brake is not None:
                            signed_m = float(dist_to_brake)  # positive means before marker
                        else:
                            signed_m = -float(self._overlay_forward_pct(bs, lap_pct) * track_len)  # negative means after marker
                except Exception:
                    signed_m = 0.0
                state["first_brake_signed_m"] = signed_m

            brake_now_due = False
            if time_to_brake is not None and float(time_to_brake) <= 0.10:
                brake_now_due = True
            if dist_to_brake is not None and float(dist_to_brake) <= 7.5:
                brake_now_due = True
            if phase in {"brake", "trail"}:
                brake_now_due = True
            if brake_now_due and not bool(state.get("brake_now_fired")):
                state["brake_now_fired"] = True
                self._pulse_play_event("brake_now")

            peak_safe = max(1.0, float(peak or 0.0))
            in_zone = phase in {"brake", "trail"}
            if in_zone:
                state["entered_brake_zone"] = True

                # Peak-hold: repeat the marker family tone while the baseline/target
                # is still asking the driver to hold near peak brake pressure.
                near_peak_floor = max(10.0, peak_safe * 0.84)
                near_peak = target_brake >= near_peak_floor
                if bool(state.get("brake_now_fired")) and near_peak and not bool(state.get("trail_started")):
                    now = time.time()
                    last_hold = float(state.get("last_peak_hold_at", 0.0) or 0.0)
                    hold_count = int(state.get("peak_hold_count", 0) or 0)
                    if (now - last_hold) >= 0.22 and hold_count < 9:
                        state["last_peak_hold_at"] = now
                        state["peak_hold_count"] = hold_count + 1
                        self._pulse_play_event("peak_hold")

                # Trail-start: the moment the target trace leaves the peak shelf.
                trail_started_now = bool(state.get("brake_now_fired")) and (phase == "trail" or target_brake < peak_safe * 0.82) and target_brake > max(4.0, peak_safe * 0.08)
                if trail_started_now and not bool(state.get("trail_started")):
                    state["trail_started"] = True
                    self._pulse_play_event("trail_start")

                # Descending release: a pressure ladder tied to the baseline brake
                # trace, only after the trail has actually begun.
                if bool(state.get("trail_started")):
                    thresholds = [0.68, 0.48, 0.28, 0.12]
                    for idx, ratio in enumerate(thresholds):
                        if idx in state.get("trail_ticks", set()):
                            continue
                        if target_brake <= peak_safe * ratio:
                            state.setdefault("trail_ticks", set()).add(idx)
                            self._pulse_play_event("trail_release", trail_index=idx)
                            break

                # Compare driver brake against target in the release window. Avoid
                # scoring the initial stomp as trail quality.
                if target_brake > 4.0 and target_brake < (peak_safe * 0.88):
                    err = brake_pct - target_brake
                    if err <= -12.0:
                        state["fast_release_hits"] = int(state.get("fast_release_hits", 0) or 0) + 1
                    elif err >= 12.0:
                        state["slow_release_hits"] = int(state.get("slow_release_hits", 0) or 0) + 1

            release_done = bool(state.get("entered_brake_zone")) and (
                target_brake <= max(4.0, peak_safe * 0.08) or phase in {"throttle", "flat", "cruise"}
            )
            if release_done and not bool(state.get("release_complete_fired")):
                state["release_complete_fired"] = True
                self._pulse_play_event("release_complete")

            should_report = bool(state.get("entered_brake_zone")) and not bool(state.get("reported")) and phase in {"throttle", "flat", "cruise"}
            if should_report:
                state["reported"] = True
                result = self._pulse_coach_result_event(state, peak)
                state["result_event"] = result
                # Keep the grade separated from the release cue so it reads as
                # feedback, not another release instruction.
                self._pulse_play_event_after_delay(result, 0.42)
        except Exception:
            pass

    def _pulse_coach_result_event(self, state, peak_brake_pct):
        try:
            first_signed = state.get("first_brake_signed_m")
            max_brake = float(state.get("max_brake_pct", 0.0) or 0.0)
            peak = max(0.0, float(peak_brake_pct or 0.0))
            fast_hits = int(state.get("fast_release_hits", 0) or 0)
            slow_hits = int(state.get("slow_release_hits", 0) or 0)
            if first_signed is None or float(first_signed) < -13.0:
                return "missed_marker"
            peak_tol = max(8.0, peak * 0.16)
            if peak >= 12.0 and max_brake < max(6.0, peak - peak_tol):
                return "missed_peak"
            if fast_hits >= 3 and fast_hits >= slow_hits:
                return "release_fast"
            if slow_hits >= 3 and slow_hits > fast_hits:
                return "release_slow"
            return "clean_zone"
        except Exception:
            return "clean_zone"

    def _refresh_microphone_ui(self):
        try:
            audio = getattr(self, "audio", None)
            state_fn = getattr(audio, "microphone_selection_state", None)
            state = state_fn() if callable(state_fn) else {}
            setter = getattr(getattr(self, "gui", None), "set_microphone_options", None)
            if callable(setter):
                setter(
                    devices=state.get("devices") or [],
                    selected=state.get("selected") or "Windows Default Input",
                    status=state.get("status") or "Mic: --",
                )
            try:
                self.gui.set_status_ribbon(mic=(state.get("status") or "Mic: --"))
            except Exception:
                pass
            return state
        except Exception:
            return {}

    def _set_microphone_device_from_ui(self, device_ref):
        audio = getattr(self, "audio", None)
        setter = getattr(audio, "set_microphone_device", None)
        if not callable(setter):
            return False, "Audio engine cannot change microphone devices."
        ok, msg = setter(device_ref)
        try:
            self._save_local_audio_settings_payload(microphone_device=str(device_ref or "default"))
        except Exception:
            pass
        self._refresh_microphone_ui()
        return bool(ok), str(msg or "")

    def _get_pit_strategy_packet(self):
        with self.data_lock: snap = dict(self.pit_strategy_snapshot) if self.pit_strategy_snapshot else {}
        return json.dumps(snap, default=str) if snap else "No pit strategy packet available."

    def _handle_ui_map_click(self, turn_name):
        if not self.ai: return
        self.gui.log_message(f"Driver [Clicked Map]: 'Tell me about {turn_name}'", color="white")
        threading.Thread(target=self._process_radio_input, args=(f"Tell me about {turn_name}",), daemon=True).start()
        
    def _handle_ui_suggested_question(self, question_text):
        if not self.ai: return
        threading.Thread(target=self._process_radio_input, args=(question_text,), daemon=True).start()
        

    def _sync_overlay_profile_to_gui(self):
        try:
            overlay = getattr(self, "overlay", None)
            getter = getattr(overlay, "get_launcher_profile", None)
            setter = getattr(getattr(self, "gui", None), "set_overlay_profile", None)
            if callable(getter) and callable(setter):
                setter(getter())
        except Exception:
            pass

    def _overlay_status_message_from_profile(self):
        try:
            profile = {}
            overlay = getattr(self, "overlay", None)
            getter = getattr(overlay, "get_launcher_profile", None)
            if callable(getter):
                profile = getter() or {}
            enabled = [k for k, v in profile.items() if isinstance(v, dict) and bool(v.get("enabled", True))]
            if enabled:
                return "Overlay set saved: " + ", ".join(enabled) + "."
            return "Overlay set saved: none selected."
        except Exception:
            return "Overlay set saved."

    def _handle_ui_quick_action(self, action):
        ok, msg = False, None
        try:
            if action == "open_team_hub":
                try:
                    if not self._team_hub_modules_ready():
                        ok, msg = False, "Team Hub is unavailable in this build."
                    elif not self._team_hub_entitled():
                        ok, msg = False, "Team Hub is not included with this Driver Access Key."
                    else:
                        # Open the Team Hub page without forcing a default local
                        # team. The page now starts with Create / Join Team, then
                        # keeps the live driving essentials visible while the
                        # driver is in cockpit.
                        self.in_team_hub_state = True
                        self.manual_live_screen_override = False
                        self._update_team_hub_ui(reason="open_team_hub")
                        self.gui.set_app_mode("team_hub")
                        ok, msg = True, "Team Hub opened. Create or join a team to start syncing baselines."
                except Exception as e:
                    ok, msg = False, f"Team Hub could not open: {e}"
            elif action == "team_hub_refresh":
                self.in_team_hub_state = True
                try:
                    sync = self.team_hub_engine.sync_current_context() if self._team_hub_available() else {}
                    if sync.get("ok"):
                        msg = f"Team Hub synced: {sync.get('imported_baselines', 0)} baselines, {sync.get('runs', 0)} runs."
                    else:
                        msg = "Team Hub refreshed locally."
                except Exception:
                    msg = "Team Hub refreshed locally."
                try:
                    self._maybe_ensure_team_combo_session(reason="manual_refresh")
                except Exception:
                    pass
                self._update_team_hub_ui(reason="manual_refresh")
                ok = True
            elif action == "team_join_create":
                if self._team_hub_available():
                    try:
                        getter = getattr(getattr(self, "gui", None), "get_team_hub_inputs", None)
                        form = getter() if callable(getter) else {}
                        team_name = str(form.get("team_name") or getattr(Config, "TEAM_HUB_DEFAULT_TEAM_NAME", "Local Valor Team") or "Local Valor Team").strip()
                        password = str(form.get("password") or "")
                        driver_name = str(form.get("driver_name") or self._team_driver_name() or "Driver").strip()
                        session_name = str(form.get("track_session_name") or "Team Track Session").strip()
                        goal = str(form.get("goal") or "").strip()
                        joined = self.team_hub_engine.create_or_join_team(team_name, password, driver_name, "driver")
                        if not joined.get("ok"):
                            ok, msg = False, joined.get("error", "Could not join/create team.")
                        else:
                            # Keep Track Sessions combo-specific. If iRacing is
                            # already on a known combo, select/create that combo's
                            # rolling session. Otherwise the team verifies now and
                            # the combo session is created when live context loads.
                            try:
                                ensured = self._maybe_ensure_team_combo_session(reason="join")
                                if not ensured:
                                    self.team_hub_engine.sync_current_context()
                            except Exception:
                                try:
                                    self.team_hub_engine.sync_current_context()
                                except Exception:
                                    pass
                            self.in_team_hub_state = True
                            self._update_team_hub_ui(reason="team_join_create")
                            self.gui.set_app_mode("team_hub")
                            ok, msg = True, f"Team Hub connected: {team_name}."
                    except Exception as e:
                        ok, msg = False, f"Team join/create failed: {e}"
                else:
                    ok, msg = False, "Team Hub unavailable."
            elif str(action).startswith("team_select_session:"):
                self.in_team_hub_state = True
                if self._team_hub_available():
                    try:
                        sid = str(action).split(":", 1)[1].strip()
                        if not sid:
                            ok, msg = False, "No Track Session selected."
                        else:
                            result = self.team_hub_engine.select_track_session(sid)
                            try:
                                self.team_hub_engine.sync_current_context(track_session_id=sid)
                            except Exception:
                                pass
                            self._update_team_hub_ui(reason="team_select_session")
                            self.gui.set_app_mode("team_hub")
                            ok, msg = bool(result.get("ok")), "Track Session selected."
                    except Exception as e:
                        ok, msg = False, f"Track Session selection failed: {e}"
                else:
                    ok, msg = False, "Team Hub unavailable."
            elif action == "team_create_track_session":
                # Manual session creation is intentionally retired. Sessions are
                # track+car specific and are created/selected automatically when
                # Valor sees the active iRacing combo.
                if self._team_hub_available():
                    try:
                        ensured = self._maybe_ensure_team_combo_session(reason="manual_combo_request")
                        self._update_team_hub_ui(reason="team_create_track_session_retired")
                        self.gui.set_app_mode("team_hub")
                        ok, msg = bool(ensured), "Combo Track Session ready." if ensured else "Join an iRacing track+car combo and Valor will create the Team Session automatically."
                    except Exception as e:
                        ok, msg = False, f"Combo session check failed: {e}"
                else:
                    ok, msg = False, "Team Hub unavailable."
            elif action == "team_update_goal":
                self.in_team_hub_state = True
                if self._team_hub_available():
                    try:
                        getter = getattr(getattr(self, "gui", None), "get_team_hub_inputs", None)
                        form = getter() if callable(getter) else {}
                        goal = str(form.get("goal") or "").strip()
                        result = self.team_hub_engine.update_current_session_goal(goal) if hasattr(self.team_hub_engine, "update_current_session_goal") else {"ok": False, "error": "Goal update unavailable."}
                        try:
                            self.team_hub_engine.sync_current_context()
                        except Exception:
                            pass
                        self._update_team_hub_ui(reason="team_update_goal")
                        self.gui.set_app_mode("team_hub")
                        ok = bool(result.get("ok"))
                        msg = "Session goal updated." if ok else result.get("error", "Could not update session goal.")
                    except Exception as e:
                        ok, msg = False, f"Session goal update failed: {e}"
                else:
                    ok, msg = False, "Team Hub unavailable."
            elif action == "team_delete_session":
                self.in_team_hub_state = True
                if self._team_hub_available():
                    try:
                        result = self.team_hub_engine.delete_current_session() if hasattr(self.team_hub_engine, "delete_current_session") else {"ok": False, "error": "Delete unavailable."}
                        self._update_team_hub_ui(reason="team_delete_session")
                        self.gui.set_app_mode("team_hub")
                        ok = bool(result.get("ok"))
                        msg = result.get("message") or ("Track Session deleted." if ok else result.get("error", "Could not delete Track Session."))
                    except Exception as e:
                        ok, msg = False, f"Track Session delete failed: {e}"
                else:
                    ok, msg = False, "Team Hub unavailable."
            elif action == "team_reset_sign_in":
                self.in_team_hub_state = True
                if self._team_hub_available():
                    try:
                        result = self.team_hub_engine.reset_team_sign_in() if hasattr(self.team_hub_engine, "reset_team_sign_in") else {"ok": False, "error": "Reset unavailable."}
                        self._restore_valor_official_reference()
                        self._update_team_hub_ui(reason="team_reset_sign_in")
                        self.gui.set_app_mode("team_hub")
                        ok, msg = bool(result.get("ok")), result.get("message") or result.get("error") or "Team sign-in reset."
                    except Exception as e:
                        ok, msg = False, f"Team sign-in reset failed: {e}"
                else:
                    ok, msg = False, "Team Hub unavailable."
            elif action == "team_toggle_session_lock":
                self.in_team_hub_state = True
                if self._team_hub_available():
                    try:
                        result = self.team_hub_engine.toggle_current_session_lock() if hasattr(self.team_hub_engine, "toggle_current_session_lock") else {"ok": False, "error": "Session lock unavailable."}
                        try:
                            self.team_hub_engine.sync_current_context()
                        except Exception:
                            pass
                        self._update_team_hub_ui(reason="team_toggle_session_lock")
                        locked = bool(result.get("locked"))
                        ok = bool(result.get("ok"))
                        msg = ("Track Session saved. It will be preserved." if locked else "Track Session unsaved. It is back in rolling memory.") if ok else result.get("error", "Could not update saved session state.")
                    except Exception as e:
                        ok, msg = False, f"Session lock failed: {e}"
                else:
                    ok, msg = False, "Team Hub unavailable."
            elif action == "team_hub_default":
                self.in_team_hub_state = True
                if self._team_hub_available():
                    result = self.team_hub_controller.handle_ui_action("team_hub_default")
                    self._update_team_hub_ui(reason="default_session")
                    ok, msg = bool(result.get("ok")), result.get("message")
                else:
                    ok, msg = False, "Team Hub unavailable."
            elif str(action).startswith("team_generate_report"):
                self.in_team_hub_state = True
                if self._team_hub_available():
                    action_text = str(action)
                    result = self.team_hub_controller.handle_ui_action(action_text)
                    self._update_team_hub_ui(reason="report")
                    ok, msg = bool(result.get("ok")), result.get("message")
                    try:
                        status_var = getattr(getattr(self, "gui", None), "team_report_status_var", None)
                        if status_var is not None:
                            status_var.set(("Reports: generated and opened." if ok else f"Reports: {msg or 'generation failed.'}"))
                    except Exception:
                        pass
                    # The Team Hub controller owns report opening. Do not call
                    # os.startfile here too, or Windows opens duplicate tabs/windows
                    # and can appear to reuse the same cached report.
                else:
                    ok, msg = False, "Team Hub unavailable."
            elif action == "team_restore_valor_reference":
                ok, msg = self._restore_valor_official_reference()
            elif action == "team_import_baseline":
                self.in_team_hub_state = True
                ok, msg = False, "Import unavailable."
                if self._team_hub_available():
                    try:
                        from tkinter import filedialog
                        path = filedialog.askopenfilename(
                            title="Import Valor Baseline Pack",
                            filetypes=[("Valor Baseline Pack", "*.valorbase.zip")],
                        )
                        if path:
                            result = self.baseline_pack_engine.import_pack(path)
                            if result.get("ok"):
                                manifest = dict(result.get("manifest") or {})
                                manifest["imported"] = True
                                manifest["source"] = "imported"
                                # Strict session safety: do not let a baseline pack from another track+car live in this session.
                                ctx = self._team_context() or {}
                                active_combo = str(ctx.get("combo_key") or self.current_combo_key or "").strip()
                                pack_combo = str(manifest.get("combo_key") or "").strip()
                                if active_combo and pack_combo and active_combo != pack_combo:
                                    ok, msg = False, f"Import rejected: this pack is for {pack_combo}, but the active Team Session is {active_combo}."
                                else:
                                    add = self.team_hub_controller.add_pack_to_current_session(manifest, result.get("path"), active=True)
                                    try:
                                        self.team_hub_engine.sync_current_context()
                                    except Exception:
                                        pass
                                    self._update_team_hub_ui(reason="import_baseline")
                                    ok, msg = bool(add.get("ok")), "Valor Baseline Pack imported into this Team Session." if add.get("ok") else add.get("error", "Import failed.")
                            else:
                                ok, msg = False, result.get("error", "Import failed.")
                        else:
                            ok, msg = True, None
                    except Exception as e:
                        ok, msg = False, f"Import failed: {e}"
            elif str(action).startswith("team_export_baseline:"):
                self.in_team_hub_state = True
                ok, msg = False, "Export unavailable."
                if self._team_hub_available():
                    try:
                        from tkinter import filedialog
                        bid = str(action).split(":", 1)[1].strip()
                        row = (self.team_hub_engine.store.get("baselines") or {}).get(self.team_hub_engine._resolve_baseline_key(bid) or bid) or {}
                        default_name = self.team_hub_engine.baseline_export_filename(row) if hasattr(self.team_hub_engine, "baseline_export_filename") else "valor_baseline.valorbase.zip"
                        dest = filedialog.asksaveasfilename(
                            title="Export Valor Baseline Pack",
                            defaultextension=".valorbase.zip",
                            initialfile=default_name,
                            filetypes=[("Valor Baseline Pack", "*.valorbase.zip")],
                        )
                        if dest:
                            result = self.team_hub_controller.export_baseline(bid, dest)
                            ok = bool(result.get("ok"))
                            msg = f"Baseline exported: {((result.get('export') or {}).get('filename') or os.path.basename(dest))}" if ok else result.get("message", "Export failed.")
                        else:
                            ok, msg = True, None
                    except Exception as e:
                        ok, msg = False, f"Export failed: {e}"
                else:
                    ok, msg = False, "Team Hub unavailable."
            elif str(action).startswith("team_delete_baseline:"):
                self.in_team_hub_state = True
                if self._team_hub_available():
                    try:
                        bid = str(action).split(":", 1)[1].strip()
                        result = self.team_hub_controller.delete_baseline(bid)
                        try:
                            active_bid = str((getattr(self, "active_reference", {}) or {}).get("baseline_id") or "")
                            if active_bid and active_bid == bid:
                                self._restore_valor_official_reference()
                        except Exception:
                            pass
                        try:
                            self.team_hub_engine.sync_current_context()
                        except Exception:
                            pass
                        self._update_team_hub_ui(reason="delete_baseline")
                        ok = bool(result.get("ok"))
                        msg = result.get("message") or ("Baseline deleted from this Team Session." if ok else "Could not delete baseline.")
                    except Exception as e:
                        ok, msg = False, f"Delete baseline failed: {e}"
                else:
                    ok, msg = False, "Team Hub unavailable."
            elif action == "team_use_selected_reference":
                self.in_team_hub_state = True
                if self._team_hub_available():
                    selected = self.team_hub_engine.selected_reference()
                    if selected:
                        ok, msg = self._apply_team_reference_baseline(selected)
                    else:
                        ok, msg = False, "No Team Baseline selected yet."
                else:
                    ok, msg = False, "Team Hub unavailable."
            elif str(action).startswith("team_set_reference:"):
                self.in_team_hub_state = True
                if self._team_hub_available():
                    result = self.team_hub_controller.handle_ui_action(str(action))
                    self._update_team_hub_ui(reason="set_reference")
                    ok, msg = bool(result.get("ok")), result.get("message")
                else:
                    ok, msg = False, "Team Hub unavailable."
            elif str(action).startswith(("team_game_member:", "team_games_settings:", "team_tow_start:")) or str(action) == "team_tow_stop":
                self.in_team_hub_state = True
                if self._team_hub_available():
                    try:
                        result = self.team_hub_controller.handle_ui_action(str(action))
                        self._update_team_hub_ui(reason="team_games")
                        self.gui.set_app_mode("team_hub")
                        ok, msg = bool(result.get("ok")), result.get("message")
                        try:
                            if str(action).startswith("team_tow_start:") and getattr(self, "overlay", None) is not None:
                                self.overlay.show_asset("tow", force=True)
                        except Exception:
                            pass
                    except Exception as e:
                        ok, msg = False, f"Team Games action failed: {type(e).__name__}: {e}"
                else:
                    ok, msg = False, "Team Hub unavailable."
            elif action == "open_tutorial":
                ok, msg = self._open_tutorial()
            elif action == "open_help":
                opener = getattr(getattr(self, "gui", None), "open_help_drawer", None)
                if callable(opener):
                    opener(initial_section="start")
                    ok, msg = True, "Help Center opened."
                else:
                    ok, msg = False, "Help Center unavailable."
            elif str(action).startswith("open_tutorial:"):
                topic_id = str(action).split(":", 1)[1] if ":" in str(action) else None
                ok, msg = self._open_tutorial(topic_id=topic_id)
            elif action == "race_ready_changed":
                self._schedule_race_ready_check_refresh(reason="field_change")
                ok, msg = True, None
            elif action == "app_update_download":
                self._start_app_update_download()
                ok, msg = True, "App update download started."
            elif action == "app_update_install":
                self._install_verified_app_update()
                ok, msg = True, "App update installer starting."
            elif str(action).startswith("set_tts_volume:"):
                raw_value = str(action).split(":", 1)[1] if ":" in str(action) else getattr(Config, "TTS_VOLUME", 1.0)
                self._apply_tts_volume(raw_value, persist=True, update_gui=True, source="gui")
                ok, msg = True, None
            elif str(action) == "toggle_coaching_loop":
                enabled = self._toggle_spoken_coaching_loop()
                ok, msg = True, "Spoken coaching loop on." if enabled else "Spoken coaching loop quiet."
            elif str(action).startswith("pulse_coach_enabled:"):
                raw = str(action).split(":", 1)[1] if ":" in str(action) else "0"
                settings = self._apply_pulse_coach_settings(enabled=raw.strip().lower() in {"1", "true", "yes", "on"}, persist=True, update_gui=True, source="gui")
                ok, msg = True, "Pulse Coach on." if settings.get("enabled") else "Pulse Coach off."
            elif str(action).startswith("pulse_coach_volume:"):
                raw = str(action).split(":", 1)[1] if ":" in str(action) else "Normal"
                settings = self._apply_pulse_coach_settings(volume=raw, persist=True, update_gui=True, source="gui")
                ok, msg = True, f"Pulse Coach volume set to {settings.get('volume', 'Normal')}."
            elif str(action).startswith("pulse_coach_style:"):
                raw = str(action).split(":", 1)[1] if ":" in str(action) else "Clean"
                settings = self._apply_pulse_coach_settings(style=raw, persist=True, update_gui=True, source="gui")
                ok, msg = True, f"Pulse Coach style set to {settings.get('style', 'Clean')}."
            elif str(action).startswith("pulse_preview:"):
                key = str(action).split(":", 1)[1] if ":" in str(action) else "brake_now"
                ok = bool(self._pulse_play_event(key, preview=True))
                msg = None if ok else "Pulse Coach preview could not play."
            elif str(action).startswith("set_microphone:"):
                raw_mic = str(action).split(":", 1)[1] if ":" in str(action) else "default"
                ok, msg = self._set_microphone_device_from_ui(raw_mic)
            elif str(action) == "refresh_microphones":
                state = self._refresh_microphone_ui()
                ok, msg = True, state.get("status") or "Microphone list refreshed."
            elif str(action) == "test_microphone":
                tester = getattr(getattr(self, "audio", None), "test_microphone_device", None)
                if callable(tester):
                    ok, msg = tester()
                else:
                    ok, msg = False, "Microphone test is unavailable."
                self._refresh_microphone_ui()
            elif action == "bind_wheel_ptt":
                threading.Thread(target=self._bind_wheel_ptt_thread, daemon=True).start()
                ok, msg = True, "Wheel PTT bind started. Press your wheel/controller button."
            elif str(action).startswith("set_course_mode:"):
                selected = str(action).split(":", 1)[1] if ":" in str(action) else "Auto"
                selected = self._set_selected_course_mode(selected, source="gui")
                self._schedule_race_ready_check_refresh(reason="course_mode")
                ok, msg = True, f"Course mode set to {selected}. Effective mode: {getattr(self, 'effective_course_mode', 'Road')}."
            elif str(action).startswith("overlay_profile_set:"):
                overlay = getattr(self, "overlay", None)
                if overlay is None:
                    ok, msg = False, "Overlay engine is unavailable."
                else:
                    parts = str(action).split(":")
                    asset_id = parts[1] if len(parts) > 1 else ""
                    enabled = str(parts[2] if len(parts) > 2 else "1").strip().lower() in {"1", "true", "yes", "on"}
                    setter = getattr(overlay, "set_launcher_enabled", None)
                    if callable(setter):
                        ok = bool(setter(asset_id, enabled))
                        if ok and not enabled and hasattr(overlay, "close_asset"):
                            try:
                                overlay.close_asset(asset_id)
                            except Exception:
                                pass
                        msg = self._overlay_status_message_from_profile() if ok else f"Overlay set could not update {asset_id}."
                        self._sync_overlay_profile_to_gui()
                    else:
                        ok, msg = False, "Overlay profile settings are unavailable in this overlay engine."
            elif str(action) == "overlay_open_selected":
                overlay = getattr(self, "overlay", None)
                if overlay is None:
                    ok, msg = False, "Overlay engine is unavailable."
                else:
                    try:
                        selected_profile = {}
                        try:
                            selected_profile = self.gui.get_overlay_profile() or {}
                        except Exception:
                            selected_profile = {}
                        if selected_profile and not any(bool(v) for v in selected_profile.values()):
                            ok, msg = True, "No overlays selected. Turn on the overlays you want, or open Tutorial → Overlays to learn what each one does."
                        else:
                            if not bool(getattr(overlay, "_started", False)):
                                overlay.start()
                            opener = getattr(overlay, "open_launcher_profile", None)
                            if callable(opener):
                                result = opener(force=True) or {}
                                ok = bool(result.get("ok", False))
                                opened = int(result.get("opened", 0) or 0)
                                closed = int(result.get("closed", 0) or 0)
                                if ok and opened <= 0:
                                    msg = "No overlays selected. Turn on the overlays you want, or open Tutorial → Overlays to learn what each one does."
                                else:
                                    msg = f"Opened {opened} selected overlay asset{'s' if opened != 1 else ''}; kept {closed} disabled." if ok else f"Overlay set failed: {result.get('error', 'unknown error')}"
                            else:
                                opened = overlay.show_all(force=False) if hasattr(overlay, "show_all") else False
                                ok, msg = bool(opened), "Overlay set opened." if opened else "Overlay set could not be opened."
                        self._sync_overlay_profile_to_gui()
                    except Exception as e:
                        ok, msg = False, f"Overlay set open failed: {e}"
            elif str(action) == "overlay_close_all":
                overlay = getattr(self, "overlay", None)
                if overlay is None:
                    ok, msg = False, "Overlay engine is unavailable."
                else:
                    try:
                        hider = getattr(overlay, "hide_all_assets", None)
                        ok = bool(hider()) if callable(hider) else bool(getattr(overlay, "hide", lambda: True)() or True)
                        msg = "Overlay assets hidden. Your selected set is still saved."
                    except Exception as e:
                        ok, msg = False, f"Overlay hide failed: {e}"
            elif str(action) == "overlay_toggle_edit":
                overlay = getattr(self, "overlay", None)
                if overlay is None:
                    ok, msg = False, "Overlay engine is unavailable."
                else:
                    toggler = getattr(overlay, "toggle_edit_mode", None)
                    if callable(toggler):
                        state = bool(toggler())
                        ok, msg = True, "Overlay edit handles on." if state else "Overlay edit handles off."
                    else:
                        ok, msg = False, "Overlay edit mode is unavailable."
            elif action in {"open_overlay_all", "open_overlay_delta", "open_overlay_radio", "open_overlay_map", "open_overlay_coach", "open_overlay_radar", "open_overlay_aura", "open_overlay_battle"}:
                overlay = getattr(self, "overlay", None)
                if overlay is None:
                    ok, msg = False, "Overlay engine is unavailable."
                else:
                    try:
                        if not bool(getattr(overlay, "_started", False)):
                            overlay.start()
                        if action == "open_overlay_delta":
                            opened = overlay.show_asset("delta", force=True) if hasattr(overlay, "show_asset") else False
                            msg = "Delta overlay opened." if opened else "Delta overlay could not be opened."
                            ok = bool(opened)
                        elif action == "open_overlay_radio":
                            opened = overlay.show_asset("radio", force=True) if hasattr(overlay, "show_asset") else False
                            msg = "Radio overlay opened." if opened else "Radio overlay could not be opened."
                            ok = bool(opened)
                        elif action == "open_overlay_map":
                            opened = overlay.show_asset("map", force=True) if hasattr(overlay, "show_asset") else False
                            msg = "Map overlay opened." if opened else "Map overlay could not be opened."
                            ok = bool(opened)
                        elif action == "open_overlay_coach":
                            opened = overlay.show_asset("coach", force=True) if hasattr(overlay, "show_asset") else False
                            msg = "Brake coach overlay opened." if opened else "Brake coach overlay could not be opened."
                            ok = bool(opened)
                        elif action == "open_overlay_radar":
                            opened = overlay.show_asset("radar", force=True) if hasattr(overlay, "show_asset") else False
                            msg = "Space radar overlay opened." if opened else "Space radar overlay could not be opened."
                            ok = bool(opened)
                        elif action == "open_overlay_aura":
                            opened = overlay.show_asset("aura", force=True) if hasattr(overlay, "show_asset") else False
                            msg = "Valor Aura overlay opened." if opened else "Valor Aura overlay could not be opened."
                            ok = bool(opened)
                        elif action == "open_overlay_battle":
                            opened = overlay.show_asset("battle", force=True) if hasattr(overlay, "show_asset") else False
                            msg = "Battle knowledge overlay opened." if opened else "Battle knowledge overlay could not be opened."
                            ok = bool(opened)
                        else:
                            opened = overlay.show_all(force=True) if hasattr(overlay, "show_all") else False
                            msg = "Overlay assets opened." if opened else "Overlay assets could not be opened."
                            ok = bool(opened)
                    except Exception as e:
                        ok, msg = False, f"Overlay open failed: {e}"
            elif str(action).startswith("film_turn_show_current:"):
                allowed, deny_msg = self._require_film_room_access(source="quick_action:film_turn_show_current")
                if not allowed:
                    ok, msg = False, deny_msg
                elif getattr(self, "film_room_controller", None) is None:
                    ok, msg = False, "Film Room controller is unavailable."
                else:
                    self.manual_live_screen_override = False
                    self.in_film_room_state = True
                    self.gui.set_app_mode("film_room")
                    result = self.film_room_controller.handle_ui_action(
                        self,
                        str(action),
                        film_room_packet=self.last_film_room_packet if isinstance(self.last_film_room_packet, dict) else self.last_film_room_payload,
                    )
                    if isinstance(result, dict):
                        ok = bool(result.get("ok", result.get("handled", False)))
                        msg = result.get("spoken") or result.get("message") or "Showing that turn on this lap."
                        if isinstance(result.get("film_room_packet"), dict):
                            self.last_film_room_packet = result.get("film_room_packet")
                    else:
                        ok, msg = False, "Turn view action did not return a result."
            elif str(action).startswith("film_eyes_dive:"):
                allowed, deny_msg = self._require_film_room_access(source="quick_action:film_eyes_dive")
                if not allowed:
                    ok, msg = False, deny_msg
                elif getattr(self, "film_room_controller", None) is None:
                    ok, msg = False, "Film Room controller is unavailable."
                else:
                    self.manual_live_screen_override = False
                    self.in_film_room_state = True
                    self.gui.set_app_mode("film_room")
                    result = self.film_room_controller.handle_ui_action(
                        self,
                        str(action),
                        film_room_packet=self.last_film_room_packet if isinstance(self.last_film_room_packet, dict) else self.last_film_room_payload,
                    )
                    if isinstance(result, dict):
                        ok = bool(result.get("ok", result.get("handled", False)))
                        msg = result.get("spoken") or result.get("message") or "Coaching Eyes insight opened."
                        if isinstance(result.get("film_room_packet"), dict):
                            self.last_film_room_packet = result.get("film_room_packet")
                        # Dive Deeper is an analysis button, not just navigation.
                        # Speak the returned baseline-vs-you comparison just like a
                        # PTT Film Room answer, while still keeping Coaching Eyes
                        # itself silent until the driver asks/buttons in.
                        if ok and msg:
                            try:
                                self.gui.log_message(f"VALOR (PTT): {self._compact_radio_display_text(msg, 'dive deeper')}", color="#00ffcc")
                                self.audio.speak(
                                    str(msg),
                                    self.ai.client if self.ai else None,
                                    priority=0,
                                    interrupt_current=True,
                                    flush=True,
                                    voice_actor=self.gui.get_selected_voice(),
                                    chunk_for_latency=True,
                                    category="ptt",
                                )
                            except Exception:
                                pass
                    else:
                        ok, msg = False, "Coaching Eyes insight action did not return a result."
            elif action == "open_film_room":
                self.in_team_hub_state = False
                allowed, deny_msg = self._require_film_room_access(source="quick_action:open_film_room")
                if not allowed:
                    ok, msg = False, deny_msg
                else:
                    self.manual_live_screen_override = False
                    self.gui.set_app_mode("film_room")
                    ok, msg = True, "Film room view armed."
            elif action == "back_to_live":
                self.manual_live_screen_override = True
                self.in_film_room_state = False
                self.in_team_hub_state = False
                self.gui.set_app_mode("live")
                ok, msg = True, "Returned to live dashboard view."
            elif action == "guided_debrief":
                allowed, deny_msg = self._require_film_room_access(source="quick_action:guided_debrief")
                if not allowed:
                    ok, msg = False, deny_msg
                elif not self.ai:
                    ok, msg = False, "Connect Valor first."
                else:
                    self.manual_live_screen_override = False
                    self.in_film_room_state = True
                    self.gui.set_app_mode("film_room")
                    threading.Thread(target=self._process_radio_input, args=("Run the guided debrief",), daemon=True).start()
                    ok, msg = True, "Running guided debrief."
            elif action == "race_summary":
                allowed, deny_msg = self._require_film_room_access(source="quick_action:race_summary")
                if not allowed:
                    ok, msg = False, deny_msg
                elif not self.ai:
                    ok, msg = False, "Connect Valor first."
                else:
                    self.manual_live_screen_override = False
                    self.in_film_room_state = True
                    self.gui.set_app_mode("film_room")
                    threading.Thread(target=self._process_radio_input, args=("Give me the race summary",), daemon=True).start()
                    ok, msg = True, "Running race summary."
            elif action == "show_incident":
                allowed, deny_msg = self._require_film_room_access(source="quick_action:show_incident")
                if not allowed:
                    ok, msg = False, deny_msg
                else:
                    self.manual_live_screen_override = False
                    ok, msg = self._jump_to_player_last_incident()
            elif action == "pause_play":
                allowed, deny_msg = self._require_film_room_access(source="quick_action:pause_play")
                if not allowed:
                    ok, msg = False, deny_msg
                else:
                    self.manual_live_screen_override = False
                    ok, msg = self.telemetry.replay_pause_toggle()
            elif action == "jump_back":
                allowed, deny_msg = self._require_film_room_access(source="quick_action:jump_back")
                if not allowed:
                    ok, msg = False, deny_msg
                else:
                    self.manual_live_screen_override = False
                    ok, msg = self.telemetry.replay_jump_seconds(-5)
            elif action == "jump_fwd":
                allowed, deny_msg = self._require_film_room_access(source="quick_action:jump_fwd")
                if not allowed:
                    ok, msg = False, deny_msg
                else:
                    self.manual_live_screen_override = False
                    ok, msg = self.telemetry.replay_jump_seconds(5)
            elif action == "jump_best":
                allowed, deny_msg = self._require_film_room_access(source="quick_action:jump_best")
                if not allowed:
                    ok, msg = False, deny_msg
                else:
                    self.manual_live_screen_override = False
                    ok, msg = self._jump_to_best_lap_record()
            else:
                ok, msg = False, f"Unknown quick action: {action}"
        except Exception as e:
            ok, msg = False, f"Quick action failed: {e}"
        if msg:
            if str(action).startswith("open_overlay") or str(action).startswith("overlay_"):
                prefix = "OVERLAY ACTION"
            elif str(action) == "bind_wheel_ptt" or str(action).startswith("set_course_mode:") or str(action).startswith("set_tts_volume:") or str(action).startswith("set_microphone:") or str(action) in {"refresh_microphones", "test_microphone", "toggle_coaching_loop"}:
                prefix = "SYSTEM ACTION"
            else:
                prefix = "FILM ROOM ACTION"
            self.gui.log_message(f"{prefix}: {msg}", "#3399ff" if ok else "#ff3333")

    def _build_current_frame_packet(self, replay_df, frame_row, focused_turn, payload):
        if replay_df is None or replay_df.empty:
            return None
        row = frame_row
        if row is None:
            try:
                replay_time_text = (payload or {}).get("replay_time", "0")
                replay_time = float(str(replay_time_text).replace("s", ""))
                idx = (replay_df["session_time"].astype(float) - replay_time).abs().idxmin()
                row = replay_df.loc[idx]
            except Exception:
                row = replay_df.iloc[-1]
        if row is None:
            return None
        current_pct = round(self._safe_scalar_float(row.get("lap_dist_pct", 0.0), 0.0), 6)
        packet = {
            "mode": "pause_analysis",
            "lap": (payload or {}).get("lap", "--"),
            "display_lap": (payload or {}).get("display_lap", (payload or {}).get("lap", "--")),
            "valor_lap": (payload or {}).get("valor_lap", (payload or {}).get("lap", "--")),
            "replay_time": (payload or {}).get("replay_time", "--"),
            "turn": focused_turn.get("name") if focused_turn else "--",
            "lap_dist_pct": current_pct,
            "frame_phase": self._turn_phase_label(focused_turn, current_pct) if focused_turn else "this point",
            "speed_mph": round(self._safe_scalar_float(row.get("speed", 0.0), 0.0), 2),
            "brake_pct": round(self._safe_scalar_float(row.get("brake", 0.0), 0.0), 1),
            "throttle_pct": round(self._safe_scalar_float(row.get("throttle", 0.0), 0.0), 1),
            "steering_deg": round(self._safe_scalar_float(row.get("steering", 0.0), 0.0), 3),
            "gear": self._safe_scalar_int(row.get("gear", 0), 0),
            "rpm": round(self._safe_scalar_float(row.get("rpm", 0.0), 0.0), 1),
            "recommended_gear": self._safe_scalar_int((focused_turn or {}).get("gear_min", 0), 0),
            "baseline_corner_type": (focused_turn or {}).get("corner_type", ""),
            "baseline_min_speed_mph": round(self._safe_scalar_float((focused_turn or {}).get("min_speed", 0.0), 0.0), 2) if focused_turn else None,
            "baseline_brake_peak_pct": round(self._safe_scalar_float((focused_turn or {}).get("brake_peak_val", 0.0), 0.0), 1) if focused_turn else None,
        }

        focused_turn_semantics = dict((payload or {}).get("focused_turn_semantics") or {})
        if focused_turn_semantics:
            packet.update({
                "turn_avg_loss": focused_turn_semantics.get("avg_loss"),
                "turn_best_lap": focused_turn_semantics.get("best_turn_lap"),
                "turn_best_loss": focused_turn_semantics.get("best_turn_loss"),
                "turn_worst_lap": focused_turn_semantics.get("worst_turn_lap"),
                "turn_worst_loss": focused_turn_semantics.get("worst_turn_loss"),
                "turn_repeat_count": focused_turn_semantics.get("repeated_root_count"),
                "turn_repeated_root_cause": focused_turn_semantics.get("repeated_root_cause"),
                "turn_repeated_visible_stage": focused_turn_semantics.get("repeated_visible_stage"),
                "turn_trend_label": focused_turn_semantics.get("trend_label"),
            })
        packet["focused_turn_semantics"] = focused_turn_semantics
        packet["turn_semantics_map"] = dict((payload or {}).get("turn_semantics_map") or {})
        packet["repeated_mistakes"] = list((payload or {}).get("repeated_mistakes") or [])
        packet["course_mode"] = (payload or {}).get("course_mode") or (self.get_course_mode_state() if hasattr(self, "get_course_mode_state") else {})
        packet["film_room_semantic_mode"] = (payload or {}).get("film_room_semantic_mode") or ("oval" if self._is_oval_mode_active() else "road")
        if isinstance((payload or {}).get("oval_film_room"), dict):
            packet["oval_film_room"] = dict((payload or {}).get("oval_film_room") or {})

        base_row = self._nearest_row_by_pct(self.analyzer.active_baseline_data, current_pct)
        if base_row is not None:
            base_speed = round(self._safe_scalar_float(base_row.get("speed", 0.0), 0.0), 2)
            base_brake = round(self._safe_scalar_float(base_row.get("brake", 0.0), 0.0), 1)
            base_throttle = round(self._safe_scalar_float(base_row.get("throttle", 0.0), 0.0), 1)
            base_steer = round(self._safe_scalar_float(base_row.get("steering", 0.0), 0.0), 3)
            packet.update({
                "baseline_speed_mph": base_speed,
                "baseline_brake_pct": base_brake,
                "baseline_throttle_pct": base_throttle,
                "baseline_steering_deg": base_steer,
                "delta_speed_mph": round(packet["speed_mph"] - base_speed, 2),
                "delta_brake_pct": round(packet["brake_pct"] - base_brake, 1),
                "delta_throttle_pct": round(packet["throttle_pct"] - base_throttle, 1),
                "delta_steering_deg": round(packet["steering_deg"] - base_steer, 3),
            })
        if focused_turn and hasattr(self.analyzer, "evaluate_turn_statically"):
            static_result = self.analyzer.evaluate_turn_statically(replay_df, packet["lap_dist_pct"])
            if static_result:
                packet.update({
                    "current_time_loss": static_result.get("current_time_loss"),
                    "entry_loss": static_result.get("entry_loss"),
                    "mid_loss": static_result.get("mid_loss"),
                    "exit_loss": static_result.get("exit_loss"),
                    "technique_exact": static_result.get("technique_exact"),
                    "technique_synthesis": static_result.get("technique_synthesis"),
                    "technique": static_result.get("technique"),
                    "visible_loss_stage": static_result.get("visible_loss_stage"),
                    "root_cause_stage": static_result.get("root_cause_stage"),
                    "stage_chain_summary": static_result.get("stage_chain_summary"),
                    "brake_timing_state": static_result.get("brake_timing_state"),
                    "brake_timing_feedback": static_result.get("brake_timing_feedback"),
                    "diagnosis": static_result.get("diagnosis"),
                    "trail_brake_is_primary": static_result.get("trail_brake_is_primary"),
                })
        return packet

    def _build_guided_debrief_packet(self):
        payload = dict(self.last_film_room_payload or {})
        payload["mode"] = "guided_debrief"
        return payload

    def _build_film_room_summary_packet(self):
        payload = dict(self.last_film_room_payload or {})
        payload["mode"] = "film_room_summary"
        return payload


    def _jump_to_player_last_incident(self):
        marker = self.player_incident_memory[-1] if self.player_incident_memory else None
        if marker and marker.get("session_time") is not None:
            session_num = self._resolve_replay_jump_session_num(marker.get("session_num"))
            ok, msg = self.telemetry.replay_jump_to_session_time(session_num, float(marker["session_time"]))
            self.telemetry.focus_on_player("cockpit")
            if ok:
                return True, f"Jumped to your last incident at {marker.get('location', 'track position')} on lap {marker.get('lap', '--')}."
        replay_time = self._safe_scalar_float(self.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
        fallback_marker = self._find_adjacent_incident_marker(replay_time=replay_time)
        if fallback_marker and fallback_marker.get("session_time") is not None:
            session_num = self._resolve_replay_jump_session_num(fallback_marker.get("session_num"))
            ok, msg = self.telemetry.replay_jump_to_session_time(session_num, float(fallback_marker["session_time"]))
            self.telemetry.focus_on_player("cockpit")
            if ok:
                return True, f"Jumped to the nearest captured incident at {fallback_marker.get('location', 'track position')} on lap {fallback_marker.get('lap', '--')}."
        ok, msg = self.telemetry.replay_search("prev_incident")
        if ok:
            self.telemetry.focus_on_player("cockpit")
        return ok, msg



    def _is_weekend_memory_query_text(self, text):
        t = str(text or "").lower()
        phrases = [
            "last race", "last practice", "last qualifying", "last qual", "this race", "this session",
            "how did i do", "how am i doing", "debrief", "session summary", "race summary",
            "worst 3 turns", "worst three turns", "best laps", "pace window", "am i improving",
            "usually do wrong", "constantly doing wrong", "what went well", "what went badly",
            "weekend engineer", "compare this", "compared to last race", "compare to last race",
        ]
        return any(p in t for p in phrases)

    def _turn_name_matches_query(self, turn_name, turn_query):
        if not turn_name or not turn_query:
            return False
        name = str(turn_name).strip().lower()
        query = str(turn_query).strip().lower()
        try:
            aliases = self.ai._build_turn_aliases(name) if self.ai and hasattr(self.ai, "_build_turn_aliases") else {name, name.replace(" ", "")}
        except Exception:
            aliases = {name, name.replace(" ", "")}
        query_clean = query.replace("corner", "turn").replace(" ", "")
        return query.lower() in aliases or query_clean in {a.replace(" ", "") for a in aliases}

    def _find_best_or_worst_lap_record(self, mode="best"):
        replay_time = self._safe_scalar_float(self.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
        valid_laps = [
            l for l in self._filter_laps_for_replay_context(self._lap_memory_pool(), replay_time=replay_time)
            if l.get("lap_time_seconds") and self._safe_scalar_float(l.get("lap_time_seconds"), 0.0) > 0.0
        ]
        if not valid_laps:
            return None
        clean_laps = [l for l in valid_laps if not l.get("incidents")]
        pool = clean_laps if clean_laps else valid_laps
        if str(mode).lower() == "worst":
            return max(pool, key=lambda x: self._safe_scalar_float(x.get("lap_time_seconds"), 0.0))
        return min(pool, key=lambda x: self._safe_scalar_float(x.get("lap_time_seconds"), 999999.0))

    def _jump_to_worst_lap_record(self):
        record = self._find_best_or_worst_lap_record("worst")
        if not record:
            return False, "No captured lap is available yet for worst-lap jump."
        return self._jump_to_lap_memory_record(record, anchor="start")

    def _find_best_or_worst_turn_example(self, turn_query=None, mode="worst"):
        replay_time = self._safe_scalar_float(self.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
        scoped_laps = self._filter_laps_for_replay_context(self._lap_memory_pool(), replay_time=replay_time)
        candidates = []
        for rec in scoped_laps:
            all_turns = rec.get("all_turns") or {}
            if not isinstance(all_turns, dict):
                continue
            for tname, data in all_turns.items():
                if not isinstance(data, dict):
                    continue
                if turn_query and not self._turn_name_matches_query(tname, turn_query):
                    continue
                loss = self._safe_scalar_float(data.get("time_loss_seconds"), None)
                if loss is None:
                    continue
                candidates.append((float(loss), rec, str(tname), dict(data)))
        if not candidates:
            return None, None, None, None
        if str(mode).lower() == "best":
            candidates.sort(key=lambda x: (abs(x[0]), x[0]))
            chosen = candidates[0]
        else:
            candidates.sort(key=lambda x: x[0], reverse=True)
            chosen = candidates[0]
        loss, record, turn_name, data = chosen
        turn_def = self._find_turn_def_by_query(turn_query or turn_name)
        if not turn_def:
            turn_def = self._find_turn_def_by_query(turn_name)
        return record, turn_def, turn_name, data

    def _jump_to_turn_record_on_lap(self, record, turn_def=None, turn_query=None):
        if not record:
            return False, "That lap is not captured in memory yet."
        if not turn_def:
            turn_def = self._find_turn_def_by_query(turn_query)
        if not turn_def:
            return False, f"I couldn't resolve {turn_query or 'that turn'}."
        target_df = record.get("lap_df")
        if target_df is None or getattr(target_df, "empty", True) or "session_time" not in target_df.columns or "lap_dist_pct" not in target_df.columns:
            return self._jump_to_lap_memory_record(record, anchor="start")
        start = float(turn_def.get("start", 0.0))
        end = float(turn_def.get("end", start))
        apex = float(turn_def.get("apex_center", turn_def.get("apex", start)))
        if end >= start:
            seg = target_df[(target_df["lap_dist_pct"] >= start) & (target_df["lap_dist_pct"] <= end)].copy()
        else:
            seg = target_df[(target_df["lap_dist_pct"] >= start) | (target_df["lap_dist_pct"] <= end)].copy()
        if seg.empty:
            return False, f"I found lap {record.get('lap', '--')}, but could not isolate {turn_def.get('name', 'that turn')} inside it."
        try:
            idx = (seg["lap_dist_pct"].astype(float) - apex).abs().idxmin()
            target_time = float(seg.loc[idx]["session_time"])
        except Exception:
            target_time = float(seg["session_time"].astype(float).iloc[0])
        session_num = self._resolve_replay_jump_session_num(record.get("session_num"))
        ok, msg = self.telemetry.replay_jump_to_session_time(session_num, target_time)
        if ok:
            return True, f"Jumped to {turn_def.get('name', 'that turn')} on lap {record.get('lap', '--')}."
        return ok, msg

    def _jump_to_turn_on_specific_lap(self, turn_query, lap_number):
        replay_time = self._safe_scalar_float(self.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
        replay_session_num, replay_session_type = self._get_replay_session_context()
        record = self._find_lap_memory_record(lap_number, replay_time=replay_time, session_num=replay_session_num, session_type=replay_session_type)
        if not record:
            return False, f"I do not have lap {lap_number} captured for this replay context."
        turn_def = self._find_turn_def_by_query(turn_query)
        return self._jump_to_turn_record_on_lap(record, turn_def=turn_def, turn_query=turn_query)

    def _jump_to_best_or_worst_turn(self, turn_query=None, mode="worst"):
        record, turn_def, turn_name, data = self._find_best_or_worst_turn_example(turn_query=turn_query, mode=mode)
        if not record:
            label = turn_query or "a turn"
            return False, f"I do not have enough captured turn data to find the {mode} example for {label}."
        ok, msg = self._jump_to_turn_record_on_lap(record, turn_def=turn_def, turn_query=turn_query or turn_name)
        if ok:
            loss = self._safe_scalar_float((data or {}).get("time_loss_seconds"), None)
            if loss is not None:
                qualifier = "best" if str(mode).lower() == "best" else "worst"
                msg = f"Jumped to your {qualifier} {turn_name} example on lap {record.get('lap', '--')}, {loss:.2f} seconds loss."
        return ok, msg

    def _handle_film_room_action(self, extracted_action, driver_text):
        if not extracted_action:
            return None, None
        action_type = extracted_action.get("type")
        if action_type != "ui_mode" or extracted_action.get("mode") != "live":
            allowed, deny_msg = self._require_film_room_access(source=f"voice:{action_type}", speak=True)
            if not allowed:
                return deny_msg, None
        if action_type == "guided_debrief":
            return None, self._build_guided_debrief_packet()
        if action_type == "film_room_summary":
            return None, self._build_film_room_summary_packet()
        if action_type == "pause_analysis":
            return None, self.last_film_room_packet or self._build_film_room_summary_packet()
        if action_type == "ui_mode":
            mode = extracted_action.get("mode", "live")
            if mode == "live":
                self.manual_live_screen_override = True
                self.in_film_room_state = False
                self.gui.set_app_mode("live")
                return "Back on the live dashboard now.", None
        if action_type == "worst_lap_replay":
            self.manual_live_screen_override = False
            ok, msg = self._jump_to_worst_lap_record()
            if msg:
                self.gui.log_message(f"FILM ROOM ACTION: {msg}", "#3399ff" if ok else "#ff3333")
            return msg, None
        if action_type == "show_turn_on_lap":
            self.manual_live_screen_override = False
            ok, msg = self._jump_to_turn_on_specific_lap(extracted_action.get("turn_query"), extracted_action.get("lap"))
            if msg:
                self.gui.log_message(f"FILM ROOM ACTION: {msg}", "#3399ff" if ok else "#ff3333")
            if ok and self._driver_requested_turn_analysis(driver_text):
                packet = self._refresh_film_room_packet_from_current_replay()
                return None, packet
            return msg, None
        if action_type in {"best_turn_replay", "worst_turn_replay"}:
            self.manual_live_screen_override = False
            mode = "best" if action_type == "best_turn_replay" else "worst"
            ok, msg = self._jump_to_best_or_worst_turn(extracted_action.get("turn_query"), mode=mode)
            if msg:
                self.gui.log_message(f"FILM ROOM ACTION: {msg}", "#3399ff" if ok else "#ff3333")
            if ok and self._driver_requested_turn_analysis(driver_text):
                packet = self._refresh_film_room_packet_from_current_replay()
                return None, packet
            return msg, None
        if action_type == "best_lap_replay":
            self.manual_live_screen_override = False
            ok, msg = self._jump_to_best_lap_record()
            if msg:
                self.gui.log_message(f"FILM ROOM ACTION: {msg}", "#3399ff" if ok else "#ff3333")
            if ok and self._driver_requested_turn_analysis(driver_text):
                packet = self._refresh_film_room_packet_from_current_replay()
                return None, packet
            return msg, None
        if action_type == "show_specific_lap":
            replay_time = self._safe_scalar_float(self.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
            replay_session_num, replay_session_type = self._get_replay_session_context()
            record = self._find_lap_memory_record(extracted_action.get("lap"), replay_time=replay_time, session_num=replay_session_num, session_type=replay_session_type)
            ok, msg = self._jump_to_lap_memory_record(record, anchor=extracted_action.get("anchor", "start"))
            if msg:
                self.gui.log_message(f"FILM ROOM ACTION: {msg}", "#3399ff" if ok else "#ff3333")
            if ok and self._driver_requested_turn_analysis(driver_text):
                packet = self._refresh_film_room_packet_from_current_replay()
                return None, packet
            return msg, None
        if action_type in {"jump_to_turn", "jump_to_turn_analysis", "compare_turn_to_baseline", "film_room_turn_howto"}:
            self.manual_live_screen_override = False
            ok, msg = self._jump_to_turn_center(extracted_action.get("turn_query"))
            if msg:
                self.gui.log_message(f"FILM ROOM ACTION: {msg}", "#3399ff" if ok else "#ff3333")
            if ok:
                packet = self._refresh_film_room_packet_from_current_replay()
                return None, packet
            return msg, None
        if action_type == "replay_event":
            kind = extracted_action.get("event_kind")
            if kind == "incident":
                ok, msg = self._jump_to_player_last_incident()
                if msg:
                    self.gui.log_message(f"FILM ROOM ACTION: {msg}", "#3399ff" if ok else "#ff3333")
                return msg, None
            if kind == "overtake":
                return "I do not have a dedicated overtake event anchor stored yet. I can still move you by lap or turn.", None
        if action_type == "replay_control":
            act = extracted_action.get("action")
            if act == "pause":
                ok, msg = self.telemetry.replay_set_playing(False)
            elif act == "play":
                ok, msg = self.telemetry.replay_set_playing(True)
            elif act == "next_incident":
                ok, msg = self.telemetry.replay_search("next_incident")
            elif act == "prev_incident":
                ok, msg = self._jump_to_player_last_incident()
            elif act == "next_lap":
                ok, msg = self.telemetry.replay_search("next_lap")
            elif act == "prev_lap":
                ok, msg = self.telemetry.replay_search("prev_lap")
            else:
                ok, msg = False, None
            if msg:
                self.gui.log_message(f"FILM ROOM ACTION: {msg}", "#3399ff" if ok else "#ff3333")
            return msg, None
        if action_type == "camera_cycle":
            self.manual_live_screen_override = False
            ok, msg = self.telemetry.cycle_camera(extracted_action.get("direction", "next"))
            if msg:
                self.gui.log_message(f"FILM ROOM ACTION: {msg}", "#3399ff" if ok else "#ff3333")
            return msg, None
        if action_type == "camera_switch":
            self.manual_live_screen_override = False
            ok, msg = self.telemetry.focus_on_player(extracted_action.get("camera", "cockpit"))
            if msg:
                self.gui.log_message(f"FILM ROOM ACTION: {msg}", "#3399ff" if ok else "#ff3333")
            return msg, None
        if action_type == "spy_cam":
            self.manual_live_screen_override = False
            ok, msg = self.telemetry.focus_leader("tv")
            if msg:
                self.gui.log_message(f"FILM ROOM ACTION: {msg}", "#3399ff" if ok else "#ff3333")
            return ("Showing the leader now." if ok else msg), None
        return None, None



    def _voice_number_word(self, value):
        """Return the spoken word for small command numbers Valor routes by voice."""
        words = {
            0: "zero", 1: "one", 2: "two", 3: "three", 4: "four", 5: "five",
            6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten",
            11: "eleven", 12: "twelve", 13: "thirteen", 14: "fourteen", 15: "fifteen",
            16: "sixteen", 17: "seventeen", 18: "eighteen", 19: "nineteen", 20: "twenty",
        }
        try:
            n = int(value)
        except Exception:
            return None
        return words.get(n)

    def _voice_number_value(self, token):
        """Parse spoken/digit command numbers one through twenty."""
        if token is None:
            return None
        t = str(token or "").strip().lower()
        t = re.sub(r"[^a-z0-9]", "", t)
        if not t:
            return None
        if t.isdigit():
            try:
                n = int(t)
                return n if 0 <= n <= 20 else None
            except Exception:
                return None
        numbers = {
            "zero": 0, "one": 1, "won": 1, "on": 1, "own": 1, "wan": 1,
            "two": 2, "to": 2, "too": 2, "tree": 3, "three": 3, "free": 3,
            "four": 4, "for": 4, "fore": 4, "five": 5, "hive": 5,
            "six": 6, "sex": 6, "seven": 7, "eight": 8, "ate": 8,
            "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
            "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
            "eighteen": 18, "nineteen": 19, "twenty": 20,
        }
        return numbers.get(t)

    def _is_racing_voice_context(self, text):
        """True when a transcript looks like a racing/PTT command, not normal laptop talk."""
        t = f" {str(text or '').lower()} "
        triggers = (
            " lap ", " turn ", " corner ", " brake", " braking", " breaking", " throttle", " apex",
            " delta", " sector", " racing line", " line ", " film room", " replay",
            " compare", " show me", " show ", " pull up", " bring up", " open up",
            " go to", " jump to", " take me to", " what did i do", " what did i do wrong",
            " how was", " how do i take", " how did i take", " where am i losing",
            " qualifying", " qualify", " race", " practice", " stint", " fuel", " tire", " tyre",
            " tires", " tyres", " black box", " relative", " standings", " gap ", " defend",
            " attack", " pass ", " passing", " overtake", " pit ", " pit lane", " spotter",
            " car left", " car right", " clear", " best lap", " worst lap", " laptop", " lab ",
            " lupone", " lapon", " lapwan", " break point", " breaking zone", " trail break",
            " full bottle", " dealt a", " black bucks", " blackbacks",
        )
        return any(x in t for x in triggers)

    def _is_laptop_lap_context(self, text):
        """Only treat laptop/lap-top as lap two inside lap/replay/Film Room command wording."""
        t = f" {str(text or '').lower()} "
        protected = (
            " my laptop", " laptop is", " laptop's", " laptop mic", " laptop microphone",
            " laptop audio", " laptop keyboard", " laptop performance", " laptop lag", " laptop is lagging",
            " slowing my laptop", " on my laptop", " from my laptop", " this laptop", " the laptop",
        )
        if any(p in t for p in protected):
            return False
        command_triggers = (
            "show", "show me", "pull up", "bring up", "open", "open up", "go to", "jump to",
            "take me to", "replay", "compare", "how was", "what did i do", "what happened",
            "film room", "review", "analyze", "analysis",
        )
        return any(p in t for p in command_triggers)

    def _apply_voice_regex(self, text, pattern, replacement, flags=0):
        try:
            return re.sub(pattern, replacement, text, flags=flags)
        except Exception:
            return text

    def _normalize_command_numbers(self, text):
        """Normalize lap/turn/corner/T-number forms into consistent spoken words."""
        t = str(text or "")
        ordinals = {
            "first": "one", "second": "two", "third": "three", "fourth": "four", "fifth": "five",
            "sixth": "six", "seventh": "seven", "eighth": "eight", "ninth": "nine", "tenth": "ten",
        }
        for ordinal, word in ordinals.items():
            t = re.sub(rf"\b{ordinal}\s+lap\b", f"lap {word}", t)
            t = re.sub(rf"\b{ordinal}\s+turn\b", f"turn {word}", t)
            t = re.sub(rf"\b{ordinal}\s+corner\b", f"corner {word}", t)

        number_alt = r"(\d{1,2}|zero|one|won|on|own|wan|two|to|too|three|tree|free|four|for|fore|five|hive|six|sex|seven|eight|ate|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)"

        def num_repl(prefix):
            def _r(m):
                n = self._voice_number_value(m.group(1))
                w = self._voice_number_word(n)
                return f"{prefix} {w}" if w else m.group(0)
            return _r

        t = re.sub(rf"\blap\s+number\s+{number_alt}\b", num_repl("lap"), t)
        t = re.sub(rf"\blap\s+{number_alt}\b", num_repl("lap"), t)
        t = re.sub(rf"\bturn\s+{number_alt}\b", num_repl("turn"), t)
        t = re.sub(rf"\bcorner\s+{number_alt}\b", num_repl("corner"), t)
        t = re.sub(rf"\bt\s*{number_alt}\b", num_repl("turn"), t)
        return t

    def _normalize_racing_transcript(self, raw_text):
        """
        Convert common racing/STT mishears into the command text Valor should route.
        The raw transcript is kept by the caller for logging and diagnostics.
        """
        raw = str(raw_text or "").strip()
        if not raw:
            return ""
        t = raw.lower()
        t = t.replace("’", "'").replace("`", "'")
        # Keep letters/numbers/spaces. Voice routing does not need punctuation, and this
        # prevents STT comma/period noise from blocking phrase corrections.
        t = re.sub(r"[^a-z0-9\s']+", " ", t)
        t = re.sub(r"\s+", " ", t).strip()
        if not t:
            return ""

        racing_context = self._is_racing_voice_context(t)

        # Navigation language normalization. Safe even outside racing because these are
        # only used downstream as Valor command phrases.
        nav_replacements = [
            (r"\bpull up\b", "show me"),
            (r"\bbring up\b", "show me"),
            (r"\bopen up\b", "show me"),
            (r"\btake me to\b", "go to"),
            (r"\bjump to\b", "go to"),
            (r"\breplay\s+(lap\b)", r"show me \1"),
            (r"\bfilm room\s+(lap\b)", r"show me \1"),
        ]
        for pat, repl in nav_replacements:
            t = re.sub(pat, repl, t)

        # Laptop is the dangerous correction: only convert it in clear lap/replay context.
        if self._is_laptop_lap_context(t):
            t = re.sub(r"\b(?:laptop|lap\s+top|lab\s+top)\b", "lap two", t)

        if racing_context:
            phrase_replacements = [
                # Lap one/two/three common STT meshes.
                (r"\blupone\b", "lap one"),
                (r"\blapon\b", "lap one"),
                (r"\blapwan\b", "lap one"),
                (r"\blab\s+won\b", "lap one"),
                (r"\blab\s+one\b", "lap one"),
                (r"\blap\s+won\b", "lap one"),
                (r"\blap\s+on\b", "lap one"),
                (r"\blap\s+own\b", "lap one"),
                (r"\blab\s+two\b", "lap two"),
                (r"\blap\s+to\b", "lap two"),
                (r"\blap\s+too\b", "lap two"),
                (r"\bleft\s+two\b", "lap two"),
                (r"\blaughed\s+two\b", "lap two"),
                (r"\blapped\s+two\b", "lap two"),
                (r"\blap\s+tube\b", "lap two"),
                (r"\blept\s+two\b", "lap two"),
                (r"\blab\s+three\b", "lap three"),
                (r"\blap\s+tree\b", "lap three"),
                (r"\blap\s+free\b", "lap three"),
                (r"\blab\s+four\b", "lap four"),
                (r"\blap\s+for\b", "lap four"),
                (r"\blab\s+five\b", "lap five"),
                (r"\blap\s+hive\b", "lap five"),
                (r"\blab\s+six\b", "lap six"),
                (r"\blap\s+sex\b", "lap six"),
                (r"\blab\s+seven\b", "lap seven"),
                (r"\blab\s+eight\b", "lap eight"),
                (r"\blap\s+ate\b", "lap eight"),
                (r"\blab\s+nine\b", "lap nine"),
                (r"\blab\s+ten\b", "lap ten"),
                # Turn/corner command homophones.
                (r"\btorn\s+two\b", "turn two"),
                (r"\bterm\s+two\b", "turn two"),
                (r"\bturn\s+won\b", "turn one"),
                (r"\bturn\s+to\b", "turn two"),
                (r"\bturn\s+too\b", "turn two"),
                (r"\bturn\s+tree\b", "turn three"),
                (r"\bturn\s+free\b", "turn three"),
                (r"\bturn\s+for\b", "turn four"),
                (r"\bturn\s+fore\b", "turn four"),
                (r"\bturn\s+sex\b", "turn six"),
                (r"\bturn\s+ate\b", "turn eight"),
                (r"\bcorner\s+won\b", "corner one"),
                (r"\bcorner\s+to\b", "corner two"),
                (r"\bcorner\s+too\b", "corner two"),
                (r"\bcorner\s+for\b", "corner four"),
                (r"\bcorner\s+fore\b", "corner four"),
                (r"\bcorner\s+sex\b", "corner six"),
                # Racing vocabulary.
                (r"\bbreak\s+point\b", "brake point"),
                (r"\bbreaking\s+zone\b", "braking zone"),
                (r"\btrail\s+break\b", "trail brake"),
                (r"\btrial\s+brake\b", "trail brake"),
                (r"\bfull\s+bottle\b", "full throttle"),
                (r"\bthrotle\b", "throttle"),
                (r"\bapecs\b", "apex"),
                (r"\bdealt\s+a\b", "delta"),
                (r"\bblackbacks\b", "black box"),
                (r"\bblack\s+bucks\b", "black box"),
                (r"\bblackbox\b", "black box"),
                (r"\bpitlane\b", "pit lane"),
                (r"\bspider\b", "spotter"),
                (r"\ba\s+tack\b", "attack"),
                (r"\bover\s+take\b", "overtake"),
            ]
            for pat, repl in phrase_replacements:
                t = re.sub(pat, repl, t)

            # Contextual single-word racing corrections.
            t = re.sub(r"\bbreaks\b", "brakes", t)
            t = re.sub(r"\bbreaking\b", "braking", t)
            if re.search(r"\b(point|zone|pedal|earlier|early|later|late|trail|pressure|marker)\b", t):
                t = re.sub(r"\bbreak\b", "brake", t)
            if re.search(r"\b(on|off|early|late|pickup|pick\s+up|full|partial|through|exit)\b", t):
                t = re.sub(r"\bbottle\b", "throttle", t)
            if re.search(r"\b(lap|time|sector|delta)\b", t):
                t = re.sub(r"\bdealer\b", "delta", t)
            if re.search(r"\b(one|two|three|1|2|3|time|lap|delta)\b", t):
                t = re.sub(r"\bsucker\b", "sector", t)
            if re.search(r"\b(lap|timing|time|delta)\b", t):
                t = re.sub(r"\bsection\b", "sector", t)
            if re.search(r"\b(session|race|grid|practice|q|qual)\b", t):
                t = re.sub(r"\bquality\b", "qualifying", t)
                t = re.sub(r"\bqualify\b", "qualifying", t)
            if re.search(r"\b(wear|temp|temps|temperature|temperatures|grip|pressure|pressures)\b", t):
                t = re.sub(r"\btired\b", "tires", t)
                t = re.sub(r"\btyres\b", "tires", t)
                t = re.sub(r"\btyre\b", "tire", t)
            if re.search(r"\b(laps|left|save|saving|burn|window|stop|pit)\b", t):
                t = re.sub(r"\bfew\s+all\b", "fuel", t)
                t = re.sub(r"\bfool\b", "fuel", t)
            if re.search(r"\b(black box|gap|cars|ahead|behind|relative)\b", t):
                t = re.sub(r"\brelatives\b", "relative", t)
            if re.search(r"\b(turn|corner|brake|throttle)\b", t):
                t = re.sub(r"\baffects\b", "apex", t)

        t = self._normalize_command_numbers(t)
        t = re.sub(r"\s+", " ", t).strip()
        return t

    def _extract_lap_number(self, text):
        """Lightweight lap-number extractor for normalized or raw PTT text."""
        t = self._normalize_racing_transcript(text)
        m = re.search(r"\blap\s+(\d{1,2}|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)\b", t)
        if not m:
            m = re.search(r"\b(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\s+lap\b", t)
        if not m:
            return None
        token = m.group(1)
        ordinal = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10}
        return ordinal.get(token) if token in ordinal else self._voice_number_value(token)

    def _extract_turn_number(self, text):
        """Lightweight turn-number extractor for normalized or raw PTT text."""
        t = self._normalize_racing_transcript(text)
        m = re.search(r"\b(?:turn|corner)\s+(\d{1,2}|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)\b", t)
        if not m:
            m = re.search(r"\bt\s*(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)\b", t)
        if not m:
            return None
        return self._voice_number_value(m.group(1))


    # ------------------------------------------------------------------
    # Road PTT route lock / diagnostics
    # ------------------------------------------------------------------
    def _is_road_mode_active(self):
        """Road is the default effective mode. Oval-specific routes must opt in."""
        return not self._is_oval_mode_active()

    def _ptt_route_log_line(self, *, mode=None, raw=None, normalized=None, route=None, fresh=None, baseline_only=None, turn=None):
        """Log the exact PTT route used without changing the spoken answer."""
        try:
            mode = str(mode or ("Oval" if self._is_oval_mode_active() else "Road"))
            route = str(route or "unresolved")
            bits = [f"[PTT ROUTE] mode={mode}"]
            if raw is not None:
                bits.append(f"raw={str(raw)!r}")
            if normalized is not None:
                bits.append(f"normalized={str(normalized)!r}")
            bits.append(f"route={route}")
            if turn not in [None, "", "--"]:
                bits.append(f"turn={turn}")
            if fresh is not None:
                bits.append(f"fresh={bool(fresh)}")
            if baseline_only is not None:
                bits.append(f"baseline_only={bool(baseline_only)}")
            self.gui.log_message("SYSTEM: " + " ".join(bits), "#888888")
            try:
                self._mark_radio_diag("ptt_route", route)
            except Exception:
                pass
            self._record_ptt_route_audit(
                mode=mode,
                raw=raw,
                normalized=normalized,
                route=route,
                fresh=fresh,
                baseline_only=baseline_only,
                turn=turn,
            )
        except Exception:
            pass

    def _ptt_route_family(self, route):
        """Coarse route grouping for the runtime audit sheet. Does not affect routing."""
        text = str(route or "").strip().lower()
        if not text:
            return "unknown"
        if "baseline" in text or "howto" in text or "how_to" in text or "track_guide" in text:
            return "baseline_how_to"
        if "comparison" in text or "compare" in text or "fresh" in text or "analysis" in text:
            return "personal_comparison"
        if "film" in text or "replay" in text:
            return "film_room"
        if "pit" in text or "black_box" in text or "sim_command" in text:
            return "sim_control"
        if "racecraft" in text or "opponent" in text or "strategy" in text:
            return "race_context"
        if "llm" in text or "fallback" in text:
            return "ai_fallback"
        if "intent_block" in text:
            return "intent_guard"
        return "deterministic"

    def _record_ptt_route_audit(self, *, mode=None, raw=None, normalized=None, route=None, fresh=None, baseline_only=None, turn=None):
        """Append one JSONL row per PTT route for QA. Never changes spoken behavior."""
        try:
            if not bool(getattr(Config, "PTT_ROUTE_AUDIT_ENABLED", True)):
                return
            file_name = str(getattr(Config, "PTT_ROUTE_AUDIT_FILE", "valor_ptt_route_audit.jsonl") or "valor_ptt_route_audit.jsonl")
            try:
                path = Config.runtime_path(file_name)
            except Exception:
                path = os.path.abspath(file_name)

            payload = {
                "ts": time.time(),
                "mode": str(mode or ("Oval" if self._is_oval_mode_active() else "Road")),
                "route": str(route or "unresolved"),
                "route_family": self._ptt_route_family(route),
                "raw": str(raw or ""),
                "normalized": str(normalized or ""),
                "turn": turn if turn not in [None, "", "--"] else None,
                "fresh_comparison_available": None if fresh is None else bool(fresh),
                "baseline_only": None if baseline_only is None else bool(baseline_only),
                "film_room_state": bool(getattr(self, "in_film_room_state", False)),
                "session_ready": bool(getattr(self, "session_context_ready", False)),
                "track": str(getattr(self, "human_track_name", "") or ""),
                "combo_key": str(getattr(self, "current_combo_key", "") or ""),
            }

            def _writer():
                try:
                    folder = os.path.dirname(os.path.abspath(path))
                    if folder:
                        os.makedirs(folder, exist_ok=True)
                    max_bytes = int(getattr(Config, "PTT_ROUTE_AUDIT_MAX_BYTES", 2 * 1024 * 1024) or 0)
                    if max_bytes > 0 and os.path.exists(path) and os.path.getsize(path) > max_bytes:
                        backup = path + ".1"
                        try:
                            if os.path.exists(backup):
                                os.remove(backup)
                            os.replace(path, backup)
                        except Exception:
                            pass
                    with open(path, "a", encoding="utf-8") as f:
                        f.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
                except Exception:
                    pass

            threading.Thread(target=_writer, daemon=True).start()
        except Exception:
            pass

    def _road_ptt_text(self, text):
        return re.sub(r"\s+", " ", str(text or "").strip().lower())

    def _road_has_explicit_turn_reference(self, text):
        t = self._road_ptt_text(text)
        number_alt = r"(?:\d{1,2}|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)"
        if re.search(rf"\b(?:turn|corner|t)\s*{number_alt}[a-z]?\b", t):
            return True
        if re.search(r"\bt\d+[a-z]?\b", t):
            return True
        return False

    def _road_requested_turn_label(self, text):
        try:
            n = self._extract_turn_number(text)
        except Exception:
            n = None
        if n is None:
            return None
        return f"Turn {n}"

    def _road_turn_packet_ready(self, data):
        """True when a turn dict is a real driver-vs-baseline comparison packet."""
        if not isinstance(data, dict) or not data:
            return False
        if data.get("turn_name") in [None, "", "Fresh live coaching pending"] and data.get("baseline") is None:
            return False
        if data.get("time_loss_seconds") not in [None, "", "--"] and data.get("driver_turn_time_seconds") not in [None, "", "--"]:
            return True
        if data.get("time_loss_seconds") not in [None, "", "--"] and any(k in data for k in (
            "driver_max_brake_pct", "driver_min_speed", "driver_throttle_phase", "driver_gear", "driver_exit_speed"
        )):
            return True
        return False

    def _road_turn_name_matches_number(self, name, number):
        """Robust Turn/T/corner number matcher for dict keys and embedded names."""
        try:
            n = int(number)
        except Exception:
            return False
        raw = str(name or "").strip().lower()
        if not raw:
            return False
        compact = re.sub(r"[^a-z0-9]+", "", raw)
        spaced = re.sub(r"[^a-z0-9]+", " ", raw).strip()
        word = None
        try:
            word = self._voice_number_word(n)
        except Exception:
            word = None
        aliases = {str(n), f"turn{n}", f"turn {n}", f"corner{n}", f"corner {n}", f"t{n}", f"t {n}"}
        if word:
            aliases.update({f"turn{word}", f"turn {word}", f"corner{word}", f"corner {word}", f"t{word}", f"t {word}"})
        compact_aliases = {re.sub(r"[^a-z0-9]+", "", a.lower()) for a in aliases}
        spaced_aliases = {re.sub(r"[^a-z0-9]+", " ", a.lower()).strip() for a in aliases}
        if compact in compact_aliases or spaced in spaced_aliases:
            return True
        m = re.search(r"\b(?:turn|corner|t)\s*(\d{1,2})\b", spaced)
        if m:
            try:
                return int(m.group(1)) == n
            except Exception:
                return False
        # Some maps name turns as just "7" or "07".
        m2 = re.fullmatch(r"0*(\d{1,2})[a-z]?", compact)
        if m2:
            try:
                return int(m2.group(1)) == n
            except Exception:
                return False
        return False

    def _road_turn_sources_latest_first(self, last_turn_analysis=None):
        """Yield all known completed-lap turn maps newest first.

        The live target is only one chosen priority. PTT must be able to hydrate
        any requested turn from the completed lap's all-turn packet, or from the
        newest lap memory if last_turn_analysis was cleared/rebuilt.
        """
        seen_ids = set()
        primary = last_turn_analysis or getattr(self, "last_turn_analysis", None) or {}
        if isinstance(primary, dict) and primary:
            seen_ids.add(id(primary))
            yield "last_turn_analysis", primary
        try:
            pool = []
            pool.extend(list(getattr(self, "lap_memory", []) or []))
            pool.extend(list(getattr(self, "session_lap_archive", []) or []))
            for rec in reversed(pool):
                if not isinstance(rec, dict):
                    continue
                if rec.get("combo_key") not in [None, "", "unknown"] and getattr(self, "current_combo_key", "unknown") not in [None, "", "unknown"]:
                    if str(rec.get("combo_key")) != str(getattr(self, "current_combo_key", "unknown")):
                        continue
                turns = rec.get("all_turns") or rec.get("turns") or rec.get("last_turn_analysis")
                if isinstance(turns, dict) and turns and id(turns) not in seen_ids:
                    seen_ids.add(id(turns))
                    yield f"lap_memory:L{rec.get('lap', '?')}", turns
        except Exception:
            return

    def _road_find_turn_packet_by_number(self, number, last_turn_analysis=None):
        """Find a requested turn packet without substituting the current target."""
        label = f"Turn {number}"
        for source_name, turns in self._road_turn_sources_latest_first(last_turn_analysis):
            if not isinstance(turns, dict):
                continue
            for key, data in turns.items():
                candidate_names = [key]
                if isinstance(data, dict):
                    candidate_names.extend([
                        data.get("turn_name"), data.get("corner"), data.get("name"), data.get("display_name")
                    ])
                if any(self._road_turn_name_matches_number(cn, number) for cn in candidate_names if cn not in [None, ""]):
                    if isinstance(data, dict) and self._road_turn_packet_ready(data):
                        try:
                            self.gui.log_message(f"SYSTEM: [PTT ROUTE] hydrated requested Turn {number} from {source_name}.", "#888888")
                        except Exception:
                            pass
                        return str(data.get("turn_name") or key or label), data
                    return str(key or label), None
        return label, None

    def _road_resolve_requested_turn_analysis(self, text, last_turn_analysis=None):
        """Resolve an explicit requested turn without falling back to the active target.

        Target-turn selection is a coaching priority, not the only available turn.
        If the driver asks for Turn 7 while the target is Turn 4, this function
        searches the completed all-turn packets for Turn 7 first. It only uses
        school_focus when the explicit number actually matches the target.
        """
        try:
            n = self._extract_turn_number(text)
        except Exception:
            n = None
        if n is None:
            return None, None

        name, data = self._road_find_turn_packet_by_number(n, last_turn_analysis)
        if isinstance(data, dict) and data:
            return name, data

        # School focus is valid only when the driver explicitly asked for that same turn.
        try:
            focus = dict(getattr(self, "school_focus", None) or {})
        except Exception:
            focus = {}
        focus_names = [focus.get("turn_name"), focus.get("corner"), focus.get("name")]
        if focus and any(self._road_turn_name_matches_number(fn, n) for fn in focus_names if fn):
            if self._road_turn_packet_ready(focus):
                return str(focus.get("turn_name") or f"Turn {n}"), focus

        # Turn exists in the map/profile but no driver-vs-baseline packet is available.
        try:
            turn_def = self._find_turn_def_by_query(f"turn {n}")
            if isinstance(turn_def, dict) and turn_def.get("name"):
                return str(turn_def.get("name")), None
        except Exception:
            pass
        return f"Turn {n}", None

    def _road_coaching_query_kind(self, text):
        """Classify only road-course coaching/turn questions.

        Returns:
            baseline_turn      -> baseline-only how-to / references are allowed before a lap
            compare_turn       -> driver-vs-baseline for a named turn, requires fresh comparison
            compare_summary    -> driver-vs-baseline overall issue, requires fresh comparison
            None               -> not a road coaching query, let normal routing continue
        """
        t = self._road_ptt_text(text)
        if not t:
            return None
        # Keep cockpit/black-box/race-status commands out of the coaching lock.
        if any(p in t for p in [
            "black box", "relative", "standings", "pit limiter", "tear off", "auto fuel", "fuel to",
            "next black", "previous black", "look left", "look right", "recenter", "mute", "volume",
            "what position", "what place", "laps left", "time left", "incidents", "incident points",
        ]):
            return None

        explicit_turn = self._road_has_explicit_turn_reference(t)
        baseline_phrases = [
            "how do i take", "how should i take", "how to take", "how would i take",
            "how do i drive", "how should i drive", "how to drive", "how would i drive",
            "walk me through", "talk me through", "coach me through", "teach me", "guide me",
            "tell me how to", "show me how to", "baseline guide", "baseline guidance",
            "how do i attack", "how should i attack", "how to attack",
            "where should i brake", "where do i brake", "where to brake",
            "when should i brake", "how much brake", "what gear", "what speed", "what throttle",
            "what line", "what racing line", "how should i run", "how do i run", "how to run",
        ]
        compare_phrases = [
            "what did i do wrong", "what am i doing wrong", "what im doing wrong", "what i am doing wrong",
            "where am i losing", "where am i slow", "why am i slow", "why am i losing",
            "compare me", "compare my", "compare to baseline", "compare this", "how do i fix",
            "what should i fix", "biggest mistake", "main mistake", "what is wrong", "what's wrong",
            "how was", "how did i do", "how'd i do", "review", "check", "look at",
            "was i good", "was it good", "was that good", "was i bad", "was it bad",
            "what happened", "what was wrong", "did i improve", "was that better",
        ]
        # Baseline/how-to phrases win only for explicit instruction requests.
        if any(p in t for p in baseline_phrases):
            if explicit_turn or any(w in t for w in ["track", "sector", "corner", "turn", "entry", "apex", "exit", "brake", "gear", "speed", "throttle"]):
                return "baseline_turn"
        if any(p in t for p in compare_phrases):
            return "compare_turn" if explicit_turn else "compare_summary"
        # If the user names a road turn, keep instruction/how-to questions baseline-only.
        # The v18/v20 guard was too broad here: phrases like "how to take Turn 7"
        # missed the exact baseline phrase list and fell into compare_turn, which
        # incorrectly demanded a clean driver-vs-baseline lap.
        if explicit_turn and any(w in t for w in ["take", "drive", "run", "attack", "guide", "teach", "line", "where should", "where do", "when should", "what gear", "what speed", "what throttle", "how much brake"]):
            return "baseline_turn"
        # If the user names a road turn and asks anything review-like, force
        # requested-turn hydration instead of letting generic AI summarize target.
        if explicit_turn and any(w in t for w in ["turn", "corner", "entry", "apex", "exit", "brake", "trail", "gear", "speed", "throttle", "line"]):
            return "compare_turn"
        return None

    def _road_fresh_comparison_available(self, last_turn_analysis=None, school_focus=None):
        """Fresh means a completed live lap/turn comparison is available now.

        Baseline-loaded alone is not enough for mistake diagnosis. This prevents
        the old broad LLM fallback from inventing driver-vs-baseline claims while
        the UI is still saying the first live coaching packet is pending.
        """
        try:
            if bool(getattr(self, "review_requires_fresh_lap", False)):
                return False
        except Exception:
            pass
        try:
            focus = dict(school_focus or getattr(self, "school_focus", None) or {})
        except Exception:
            focus = {}
        focus_probe = " ".join(str(focus.get(k) or "") for k in ("turn_name", "root_cause_stage", "technique_synthesis", "confidence")).lower()
        if any(p in focus_probe for p in ["fresh live coaching pending", "needs one more", "waiting for new lap", "first coaching target"]):
            return False
        try:
            sources = list(self._road_turn_sources_latest_first(last_turn_analysis))
        except Exception:
            sources = [("last_turn_analysis", last_turn_analysis or getattr(self, "last_turn_analysis", None) or {})]
        for _source_name, turns in sources:
            if not isinstance(turns, dict):
                continue
            for _name, data in turns.items():
                if self._road_turn_packet_ready(data):
                    return True
        if focus and focus.get("time_loss_seconds") not in [None, "", "--"] and "fresh live coaching pending" not in focus_probe:
            return True
        return False

    def _road_pick_primary_turn_analysis(self, text, last_turn_analysis=None, school_focus=None):
        """Pick the single best road turn packet for a summary diagnosis."""
        try:
            turns = dict(last_turn_analysis or {})
        except Exception:
            turns = {}
        if not turns:
            try:
                for _source_name, source_turns in self._road_turn_sources_latest_first(last_turn_analysis):
                    if isinstance(source_turns, dict) and source_turns:
                        turns = dict(source_turns)
                        break
            except Exception:
                pass
        # Explicit turn wins.
        try:
            turn_def = self._find_turn_def_by_query(text)
            turn_name = str((turn_def or {}).get("name") or "").strip()
        except Exception:
            turn_name = ""
        if turn_name:
            for name, data in turns.items():
                if str(name).strip().lower() == turn_name.lower() and isinstance(data, dict):
                    return name, data
        # Active school focus next.
        if isinstance(school_focus, dict) and school_focus:
            name = str(school_focus.get("turn_name") or school_focus.get("corner") or "").strip()
            if name and "fresh live coaching pending" not in name.lower():
                return name, dict(turns.get(name) or school_focus)
        # Otherwise, top time loss.
        best = None
        for name, data in turns.items():
            if not isinstance(data, dict):
                continue
            try:
                loss = float(data.get("time_loss_seconds") or 0.0)
            except Exception:
                loss = 0.0
            if best is None or loss > best[0]:
                best = (loss, name, data)
        if best is not None:
            return best[1], best[2]
        return None, None

    def _road_answer_needs_clean_lap(self, ans):
        """Detect comparison-not-ready responses so baseline/how-to routes never speak them."""
        t = str(ans or "").strip().lower()
        if not t:
            return False
        return any(p in t for p in (
            "need one more clean lap",
            "one more clean lap before",
            "need another clean lap",
            "need one more completed lap",
            "before i can compare",
            "before i can diagnose",
            "clean comparison lap",
        ))

    def _road_baseline_answer_from_fact_sheet(self, driver_text):
        """Baseline-only road how-to from the loaded baseline fact sheet.

        This is intentionally baseline-only. It exists so a driver can ask
        "how do I take Turn X?" before any fresh driver-vs-baseline lap exists.
        It must not depend on current target or school_focus.
        """
        try:
            n = self._extract_turn_number(driver_text)
        except Exception:
            n = None
        if n is None:
            return None
        fact_sheet = str(getattr(self, "baseline_fact_sheet", "") or "")
        if not fact_sheet or "no verified baseline" in fact_sheet.lower():
            return None
        word = None
        try:
            word = self._voice_number_word(n)
        except Exception:
            word = None
        line = None
        for raw_line in fact_sheet.splitlines():
            clean = str(raw_line or "").strip()
            if not clean:
                continue
            low = clean.lower()
            compact = re.sub(r"[^a-z0-9]+", "", low)
            aliases = {f"turn{n}", f"t{n}", f"corner{n}", str(n)}
            if word:
                aliases.update({f"turn{word}", f"t{word}", f"corner{word}"})
            if any(a in compact for a in aliases):
                line = clean
                break
        if not line:
            return None
        name = f"Turn {n}"
        m_name = re.search(r"\[([^\]]+)\]", line)
        if m_name:
            name = m_name.group(1).strip() or name
        # Keep the answer short and in Valor's road order. The fact-sheet line is
        # already generated from verified baseline/profile data.
        entry = re.search(r"Entry\s+([0-9.]+)\s*mph", line, re.I)
        min_spd = re.search(r"Min\s+([0-9.]+)\s*mph", line, re.I)
        exit_spd = re.search(r"Exit\s+([0-9.]+)\s*mph", line, re.I)
        brake = re.search(r"Peak\s+Brake\s+([0-9.]+)\s*%", line, re.I)
        gear = re.search(r"Gear\s+([^|]+)", line, re.I)
        bits = [f"Baseline guide for {name}."]
        if brake:
            try:
                b = float(brake.group(1))
                bits.append("No brake." if b <= 4.0 else f"Brake about {b:.0f} percent, then release smoothly.")
            except Exception:
                bits.append("Brake at the reference, then release smoothly.")
        else:
            bits.append("Brake at the reference if the baseline calls for it, then release smoothly.")
        if gear:
            g = str(gear.group(1)).strip().rstrip(".")
            if g:
                bits.append(f"Gear {g}.")
        if min_spd:
            bits.append(f"Carry about {min_spd.group(1)} mph minimum.")
        if exit_spd:
            bits.append(f"Build toward {exit_spd.group(1)} mph at exit.")
        return " ".join(bits).strip()

    def _road_baseline_answer_from_turn_profile(self, driver_text):
        """Fallback baseline-only road how-to from verified turn-profile fields."""
        try:
            turn_def = self._find_turn_def_by_query(driver_text)
        except Exception:
            turn_def = None
        if not isinstance(turn_def, dict) or not turn_def:
            return self._road_baseline_answer_from_fact_sheet(driver_text)
        name = str(turn_def.get("name") or self._road_requested_turn_label(driver_text) or "that turn").strip()
        bits = [f"Baseline guide for {name}."]
        brake = turn_def.get("max_brake_pct")
        gear = turn_def.get("gear_min") or turn_def.get("recommended_gear")
        min_speed = turn_def.get("min_speed") or turn_def.get("min_speed_mph")
        exit_speed = turn_def.get("exit_speed") or turn_def.get("exit_speed_mph")
        try:
            b = float(brake)
            bits.append("No brake." if b <= 4.0 else f"Brake about {b:.0f} percent, then release smoothly.")
        except Exception:
            bits.append("Brake at the reference if the baseline calls for it, then release smoothly.")
        if gear not in [None, "", 0, "0"]:
            bits.append(f"Gear {gear}.")
        try:
            if min_speed not in [None, "", "--"]:
                bits.append(f"Carry about {float(min_speed):.0f} mph minimum.")
        except Exception:
            pass
        try:
            if exit_speed not in [None, "", "--"]:
                bits.append(f"Build toward {float(exit_speed):.0f} mph at exit.")
        except Exception:
            pass
        return " ".join(bits).strip()

    def _road_build_structured_answer(self, driver_text, kind, *, last_turn_analysis_snap=None, school_focus_snap=None, pit_strategy_snapshot=None, last_live_turn_feedback=None, live_packet=None, rain_packet=None):
        """Road-only deterministic coaching answer.

        It intentionally reuses AIBrain's existing structured road helpers instead
        of changing telemetry math or prompt architecture.
        """
        if not self.ai:
            return None, None, None
        fresh = self._road_fresh_comparison_available(last_turn_analysis_snap, school_focus_snap)
        baseline_only = (kind == "baseline_turn")
        turn_num = None
        try:
            turn_num = self._extract_turn_number(driver_text)
        except Exception:
            turn_num = None
        explicit_turn_requested = bool(self._road_has_explicit_turn_reference(driver_text))
        requested_turn_name, requested_turn_data = (None, None)
        if explicit_turn_requested:
            try:
                requested_turn_name, requested_turn_data = self._road_resolve_requested_turn_analysis(driver_text, last_turn_analysis_snap)
            except Exception:
                requested_turn_name, requested_turn_data = (self._road_requested_turn_label(driver_text), None)

        if kind == "compare_turn" and explicit_turn_requested:
            # Requested-turn data wins over the active coaching target. This is
            # allowed even if the global freshness probe was false, because the
            # packet may have been hydrated from lap_memory/all_turns.
            if requested_turn_name and isinstance(requested_turn_data, dict) and requested_turn_data:
                try:
                    ans = self.ai.build_polished_turn_answer(
                        f"what did I do wrong in {requested_turn_name}",
                        requested_turn_name,
                        requested_turn_data,
                        mode="personal",
                        progression_packet=self.progression_packet,
                        force_compare=True,
                    )
                    if ans:
                        return ans, "road_structured_turn", False
                except Exception:
                    pass
            if not fresh:
                return "I need one more clean lap before I can compare you to the baseline.", "road_needs_fresh_lap", False
            label = requested_turn_name or self._road_requested_turn_label(driver_text) or "that turn"
            return f"I do not have a current completed-lap comparison for {label}. I will not answer the target turn instead. Give me one more valid lap, or ask 'how do I take {label}' for baseline guidance.", "road_requested_turn_not_ready", False

        if kind == "compare_summary" and not fresh:
            return "I need one more clean lap before I can compare you to the baseline.", "road_needs_fresh_lap", False

        if kind == "baseline_turn":
            # Baseline-only guidance is allowed before driver comparison exists.
            # If the driver names a turn, never let the current target turn answer
            # instead. Start with verified turn-profile/map data for that request.
            ans = None
            if explicit_turn_requested:
                ans = self._road_baseline_answer_from_turn_profile(driver_text)
            if not ans:
                try:
                    ans = self.ai.answer_structured_driver_query(
                        driver_text,
                        last_turn_analysis_snap or {},
                        None if explicit_turn_requested else school_focus_snap,
                        pit_strategy_snapshot or {},
                        last_live_turn_feedback,
                        live_packet=live_packet,
                        track_knowledge_packet=self.track_knowledge_packet,
                        opponent_packet=self._build_opponent_model_packet(live_packet=live_packet),
                        rain_packet=rain_packet,
                        progression_packet=self.progression_packet,
                        weekend_engineer_packet=self.weekend_engineer_packet,
                        track_name=self.human_track_name if self.session_context_ready else "the track",
                    )
                except Exception:
                    ans = None
            if self._road_answer_needs_clean_lap(ans):
                ans = None
            if not ans:
                try:
                    ans = self.ai._answer_packet_query(
                        driver_text,
                        live_packet or "{}",
                        json.dumps(pit_strategy_snapshot or {}, default=str),
                        self.baseline_fact_sheet,
                        track_knowledge_packet=self.track_knowledge_packet,
                        progression_packet=self.progression_packet,
                        weekend_engineer_packet=self.weekend_engineer_packet,
                        opponent_packet=self._build_opponent_model_packet(live_packet=live_packet),
                        rain_packet=rain_packet,
                        track_name=self.human_track_name if self.session_context_ready else "the track",
                    )
                except Exception:
                    ans = None
            if self._road_answer_needs_clean_lap(ans):
                ans = None
            if not ans and explicit_turn_requested:
                ans = self._road_baseline_answer_from_turn_profile(driver_text)
            if ans:
                # Make the data boundary explicit if no driver comparison is available yet,
                # but never turn a how-to/baseline question into a clean-lap refusal.
                if not fresh and not str(ans).lower().startswith("baseline"):
                    ans = "Baseline-only until I get one clean comparison lap: " + str(ans).strip()
                return ans, "road_structured_turn", True
            label = self._road_requested_turn_label(driver_text) or "that turn"
            return f"Baseline guide for {label}: I have the track loaded, but I could not find a verified turn-profile entry for that exact turn name yet. Ask by the mapped turn name or run one clean lap for driver-vs-baseline comparison.", "road_baseline_not_found", True

        # Fresh driver-vs-baseline comparison.
        if kind == "compare_summary":
            name, data = self._road_pick_primary_turn_analysis(driver_text, last_turn_analysis_snap, school_focus_snap)
            if name and data:
                try:
                    ans = self.ai.build_polished_turn_answer(
                        f"what did I do wrong on {name}",
                        name,
                        data,
                        mode="personal",
                        progression_packet=self.progression_packet,
                        force_compare=True,
                    )
                    if ans:
                        return ans, "road_structured_summary", False
                except Exception:
                    pass
        try:
            ans = self.ai.answer_structured_driver_query(
                driver_text,
                last_turn_analysis_snap or {},
                school_focus_snap,
                pit_strategy_snapshot or {},
                last_live_turn_feedback,
                live_packet=live_packet,
                track_knowledge_packet=self.track_knowledge_packet,
                opponent_packet=self._build_opponent_model_packet(live_packet=live_packet),
                rain_packet=rain_packet,
                progression_packet=self.progression_packet,
                weekend_engineer_packet=self.weekend_engineer_packet,
                track_name=self.human_track_name if self.session_context_ready else "the track",
            )
        except Exception:
            ans = None
        if ans:
            route = "road_structured_turn" if kind == "compare_turn" else "road_structured_summary"
            return ans, route, False
        return None, "road_llm_fallback", False

    # ------------------------------------------------------------------
    # Oval Pass 4 — PTT/AI context routing
    # Road isolation rule: every helper below is inert unless effective mode
    # is Oval. Existing road PTT packets remain byte-for-byte routed through
    # the old paths because callers only use these helpers behind
    # _is_oval_mode_active().
    # ------------------------------------------------------------------

    def _oval_ptt_text(self, text):
        try:
            return re.sub(r"\s+", " ", str(text or "").strip().lower())
        except Exception:
            return ""

    def _oval_ptt_terms_present(self, text):
        t = f" {self._oval_ptt_text(text)} "
        phrases = (
            " tire", " tyre", "right front", "rf", "grip fade", "grip", "wear",
            "momentum", "bleeding", "bleed", "scrub", "scrubbing", "center",
            "centre", " turn ", " corner ", "how do i take", "how did i take",
            "line", "lane", "high", "low", "outside", "inside",
            "pinching", "pinch", "wash up", "free up", "free the wheel",
            "overdriving", "over driving", "overdrive", "entry", "exit",
            "leader", "car ahead", "pass", "passing", "overtake", "where can i pass",
            "throttle pickup", "lift", "dirty air", "save the right front",
        )
        return any(p in t for p in phrases)

    def _is_oval_baseline_guidance_query(self, text):
        """Oval-only baseline/how-to intent. Never runs in Road mode.

        This is the protection for generic oval questions like "how do I take
        Turn 1?" They should receive oval guidance, not road-course brake/apex
        routing and not a completed-lap diagnosis requirement.
        """
        if not self._is_oval_mode_active():
            return False
        t = f" {self._oval_ptt_text(text)} "
        explicit_turn = False
        try:
            explicit_turn = bool(self._road_has_explicit_turn_reference(t) or self._extract_turn_number(t) is not None)
        except Exception:
            explicit_turn = bool(re.search(r"\b(?:turn|corner|t)\s*\d{1,2}\b", t))
        baseline_phrases = (
            "how do i take", "how should i take", "how to take", "how would i take",
            "how do i run", "how should i run", "how to run", "how would i run",
            "what line", "which line", "where should i run", "where do i run",
            "walk me through", "talk me through", "coach me through", "teach me",
            "guide me", "tell me how", "show me how", "baseline guide", "baseline guidance",
            "run high", "run low", "high or low", "inside or outside",
        )
        compare_phrases = (
            "what did i do wrong", "what am i doing wrong", "where am i losing",
            "where am i slow", "why am i slow", "why am i losing", "compare me",
            "compare my", "review", "check", "look at", "was i", "what happened",
        )
        if any(p in t for p in compare_phrases):
            return False
        if explicit_turn and any(p in t for p in baseline_phrases):
            return True
        if any(p in t for p in ("save the right front", "free the wheel", "scrubbing center", "scrub center")):
            return True
        return False

    def _is_oval_turn_guidance_query(self, text):
        """True for oval turn/lane/momentum questions that must not route road.

        Manual Oval mode is an absolute lock: any explicit turn guidance or
        oval-lingo coaching question stays inside the oval path. Auto mode only
        reaches here when effective mode is already Oval.
        """
        if not self._is_oval_mode_active():
            return False
        t = f" {self._oval_ptt_text(text)} "
        if not t.strip():
            return False
        try:
            explicit_turn = bool(self._road_has_explicit_turn_reference(t) or self._extract_turn_number(t) is not None)
        except Exception:
            explicit_turn = bool(re.search(r"\b(?:turn|corner|t)\s*\d{1,2}\b", t))
        guidance_triggers = (
            "how do i", "how should i", "how to", "how would i", "what line",
            "which line", "where should", "where do", "walk me", "talk me",
            "coach me", "teach me", "guide me", "tell me", "show me",
            "what did", "what am i", "where am i", "why am i", "compare",
            "review", "check", "look at", "was i", "should i", "am i",
            "do i", "can i",
        )
        oval_lingo = (
            "right front", "rf", "scrub", "scrubbing", "center", "centre",
            "momentum", "bleeding", "bleed", "lane", "line", "run high",
            "run low", "high or low", "inside", "outside", "pinch", "pinching",
            "wash up", "free up", "free the wheel", "overdrive", "overdriving",
            "entry", "exit", "dirty air", "lift", "throttle pickup", "save tire",
            "save the right front",
        )
        if explicit_turn and any(p in t for p in guidance_triggers):
            return True
        if any(p in t for p in oval_lingo) and any(p in t for p in guidance_triggers):
            return True
        if any(p in t for p in ("am i scrubbing", "scrubbing center", "save the right front", "pinching exit", "bleeding momentum")):
            return True
        return False

    def _is_oval_ptt_question(self, text):
        """Return True only for oval-style coaching questions.

        This intentionally does not run in Road mode. It is a gate for the
        deterministic oval answer path, not an off-topic classifier.
        """
        if not self._is_oval_mode_active():
            return False
        if self._is_oval_turn_guidance_query(text):
            return True
        t = f" {self._oval_ptt_text(text)} "
        if not self._oval_ptt_terms_present(t):
            return False
        question_triggers = (
            "how are", "how is", "where am i", "where are", "what line", "which line",
            "should i", "am i", "do i", "can i", "what is", "what's", "what are",
            "what should", "how do i", "where can", "what did", "tell me", "coach",
            "save the right front", "bleeding momentum", "scrubbing the center",
            "pinching exit", "leader doing", "run high", "run low",
        )
        return any(p in t for p in question_triggers)

    def _oval_turn_def_from_query(self, text=None, fallback_focus=True):
        """Resolve an oval turn definition without changing road turn lookup."""
        try:
            turn_no = self._extract_turn_number(text or "")
        except Exception:
            turn_no = None
        if turn_no:
            found = self._find_turn_def_by_query(f"Turn {turn_no}")
            if found:
                return found

        # If the text names a mapped turn directly, reuse the existing Film Room
        # / map resolver.
        found = self._find_turn_def_by_query(text or "")
        if found:
            return found

        # Prefer the current live coaching focus when it exists. This keeps
        # "am I scrubbing center?" aimed at the turn Valor is already coaching.
        if fallback_focus:
            with self.data_lock:
                focus = dict(self.school_focus) if self.school_focus else None
            if focus:
                name = focus.get("turn_name") or focus.get("corner")
                found = self._find_turn_def_by_query(name or "")
                if found:
                    return found
                turn_def = focus.get("baseline") or focus.get("turn_def")
                if isinstance(turn_def, dict) and turn_def.get("start") is not None:
                    return turn_def

        # If there is no requested/focused turn, use the biggest last-lap loss.
        with self.data_lock:
            last_turns = dict(self.last_turn_analysis) if self.last_turn_analysis else {}
        best_name = None
        best_loss = -999999.0
        for name, data in last_turns.items():
            try:
                loss = float((data or {}).get("time_loss_seconds", -999999.0) or 0.0)
            except Exception:
                loss = -999999.0
            if loss > best_loss:
                best_loss = loss
                best_name = name
        if best_name:
            found = self._find_turn_def_by_query(best_name)
            if found:
                return found

        # Last fallback: identify the turn containing the current lap distance.
        try:
            pct = float(getattr(self, "last_lap_dist_pct", 0.0) or 0.0)
            for turn in self._current_turns_for_map():
                st = float(turn.get("start", 0.0) or 0.0)
                en = float(turn.get("end", st) or st)
                in_span = (st <= pct <= en) if en >= st else (pct >= st or pct <= en)
                if in_span:
                    return turn
        except Exception:
            pass
        return None

    def _oval_slice_segment(self, df, turn_def):
        if df is None or turn_def is None:
            return None
        try:
            if getattr(df, "empty", True) or "lap_dist_pct" not in df.columns:
                return None
            start = float(turn_def.get("start", 0.0) or 0.0)
            end = float(turn_def.get("end", start) or start)
            pct = pd.to_numeric(df["lap_dist_pct"], errors="coerce")
            try:
                if float(pct.max()) > 1.5:
                    pct = pct / 100.0
            except Exception:
                pass
            if end >= start:
                mask = (pct >= start) & (pct <= end)
            else:
                mask = (pct >= start) | (pct <= end)
            seg = df.loc[mask].copy()
            if seg is None or seg.empty or len(seg) < 3:
                return None
            seg["lap_dist_pct"] = pct.loc[seg.index].astype(float)
            return seg
        except Exception:
            return None

    def _oval_latest_lap_record(self, driver_text=None):
        """Choose the lap record an oval PTT question should reference."""
        lap_num = None
        try:
            lap_num = self._extract_lap_number(driver_text or "")
        except Exception:
            lap_num = None
        if lap_num:
            rec = self._find_lap_memory_record(lap_num)
            if rec and rec.get("lap_df") is not None:
                return rec

        pool = self._lap_memory_pool()
        try:
            pool = self._filter_laps_for_replay_context(pool)
        except Exception:
            pass
        current_combo = str(getattr(self, "current_combo_key", "") or "").strip()
        current_track = str(getattr(self, "current_track_key", "") or "").strip()
        current_uid = str(self._progression_session_key() or "")

        def _usable(rec):
            if not isinstance(rec, dict):
                return False
            if current_combo and str(rec.get("combo_key") or "").strip() not in {"", current_combo}:
                return False
            if current_track and str(rec.get("track_key") or "").strip() not in {"", current_track}:
                return False
            df = rec.get("lap_df")
            return bool(df is not None and not getattr(df, "empty", True) and "lap_dist_pct" in getattr(df, "columns", []))

        # Prefer the current live event/session first. This prevents stale road or
        # prior-track lap memory from making an oval PTT query say it needs a lap.
        if current_uid:
            for rec in reversed(pool or []):
                if str((rec or {}).get("session_uid") or "") == current_uid and _usable(rec):
                    return rec
        for rec in reversed(pool or []):
            if _usable(rec):
                return rec
        return None

    def _oval_track_lane_meta(self):
        """Return only metadata-backed lane hints; never invent lane geometry."""
        track_width_m = None
        lane_count = None
        try:
            meta = dict((self.combo_meta or {}).get(self.current_combo_key) or {})
        except Exception:
            meta = {}
        try:
            geo = dict((self.track_geometries or {}).get(self.current_track_key) or {})
        except Exception:
            geo = {}
        sources = [meta, geo]
        for src in sources:
            for key in ("track_width_m", "trackWidthM", "track_width", "width_m", "oval_track_width_m"):
                val = src.get(key) if isinstance(src, dict) else None
                try:
                    if val not in [None, "", 0] and float(val) > 2.0:
                        track_width_m = float(val)
                        break
                except Exception:
                    pass
            if track_width_m is not None:
                break
        for src in sources:
            for key in ("lane_count", "lanes", "oval_lane_count"):
                val = src.get(key) if isinstance(src, dict) else None
                try:
                    if val not in [None, "", 0] and 1 <= int(float(val)) <= 8:
                        lane_count = int(float(val))
                        break
                except Exception:
                    pass
            if lane_count is not None:
                break
        return track_width_m, lane_count

    def _oval_turn_number_from_def(self, turn_def):
        try:
            return self._turn_number_for_overlay(turn_def, 0) or None
        except Exception:
            pass
        try:
            name = str((turn_def or {}).get("name") or (turn_def or {}).get("turn_name") or "")
            m = re.search(r"(\d+)", name)
            if m:
                return int(m.group(1))
        except Exception:
            pass
        return None

    def _oval_context_unavailable_packet(self, reason, driver_text=None):
        packet = {
            "mode": "oval",
            "available": False,
            "course_mode": self.get_course_mode_state() if hasattr(self, "get_course_mode_state") else {},
            "reason": str(reason or "unavailable"),
            "summary": str(reason or "Oval context is not available yet."),
            "coaching_cue": "I need a usable completed segment for that oval turn before I compare it; baseline how-to can still work from the mapped profile.",
            "query": str(driver_text or ""),
        }
        self.last_oval_semantic_packet = packet
        self.last_oval_context_text = json.dumps(packet, default=str)
        return packet

    def _build_oval_ptt_context_packet(self, driver_text=None, *, force=False):
        """Build the oval-only context packet for PTT/AI.

        This consumes already-loaded Data Manager baselines and live lap memory.
        It never generates baselines and never runs for Road mode unless force is
        explicitly used by a future oval-only caller.
        """
        if (not force) and not self._is_oval_mode_active():
            return None
        if build_oval_semantic_packet is None:
            return self._oval_context_unavailable_packet("Oval semantics module is unavailable.", driver_text)
        if not self.session_context_ready:
            return self._oval_context_unavailable_packet("Waiting for a valid oval session before answering oval coaching questions.", driver_text)
        baseline_df = getattr(self.analyzer, "active_baseline_data", None)
        if baseline_df is None or getattr(baseline_df, "empty", True):
            return self._oval_context_unavailable_packet("Oval mode is active, but the verified baseline is not loaded for this combo.", driver_text)

        turn_def = self._oval_turn_def_from_query(driver_text, fallback_focus=True)
        if not turn_def:
            return self._oval_context_unavailable_packet("Oval mode is active, but I could not resolve a turn to compare yet.", driver_text)

        record = self._oval_latest_lap_record(driver_text)
        driver_df = record.get("lap_df") if isinstance(record, dict) else None
        driver_seg = self._oval_slice_segment(driver_df, turn_def)

        # If no completed lap exists yet, cautiously use the current lap buffer
        # only when it already contains enough rows inside the requested turn.
        if driver_seg is None:
            try:
                live_df = pd.DataFrame(list(self.current_lap_data or []))
                live_seg = self._oval_slice_segment(live_df, turn_def)
                if live_seg is not None and len(live_seg) >= 6:
                    driver_seg = live_seg
                    record = {"lap": self.last_lap_num, "sim_lap": self.last_lap_num, "source": "current_lap_buffer"}
            except Exception:
                pass
        if driver_seg is None:
            return self._oval_context_unavailable_packet("I need a completed or sufficiently sampled lap through that oval turn before I can compare it.", driver_text)

        baseline_seg = self._oval_slice_segment(baseline_df, turn_def)
        if baseline_seg is None:
            return self._oval_context_unavailable_packet("The loaded baseline does not expose a clean segment for that oval turn.", driver_text)

        history_metrics = []
        if compute_oval_segment_metrics is not None:
            try:
                scoped = self._filter_laps_for_replay_context(self._lap_memory_pool())
            except Exception:
                scoped = self._lap_memory_pool()
            for rec in list(scoped or [])[-10:]:
                try:
                    hist_seg = self._oval_slice_segment(rec.get("lap_df"), turn_def)
                    if hist_seg is not None:
                        metrics = compute_oval_segment_metrics(hist_seg)
                        if metrics:
                            history_metrics.append(metrics)
                except Exception:
                    pass

        track_width_m, lane_count = self._oval_track_lane_meta()
        turn_number = self._oval_turn_number_from_def(turn_def)
        turn_name = str(turn_def.get("name") or turn_def.get("turn_name") or (f"Turn {turn_number}" if turn_number else "oval turn"))
        try:
            packet = build_oval_semantic_packet(
                driver_seg,
                baseline_seg,
                turn_number=turn_number,
                turn_name=turn_name,
                track_width_m=track_width_m,
                lane_count=lane_count,
                tire_stress_history=history_metrics,
                tire_wear_data=None,
                extra_context={
                    "query": str(driver_text or ""),
                    "lap": (record or {}).get("lap"),
                    "sim_lap": (record or {}).get("sim_lap", (record or {}).get("iracing_lap")),
                    "session_type": self.session_type,
                    "track_name": self.human_track_name,
                    "combo_key": self.current_combo_key,
                    "source": (record or {}).get("source", "lap_memory"),
                    "lane_metadata_available": bool(track_width_m is not None or lane_count is not None),
                },
            )
        except Exception as exc:
            return self._oval_context_unavailable_packet(f"Oval comparison failed safely: {type(exc).__name__}.", driver_text)

        packet["available"] = True
        packet["course_mode"] = self.get_course_mode_state() if hasattr(self, "get_course_mode_state") else {}
        self.last_oval_semantic_packet = packet
        self.last_oval_context_text = json.dumps(packet, default=str)
        return packet

    def _oval_history_metrics_for_turn(self, turn_def, *, replay_time=None, limit=10):
        """Build oval-only steering/momentum history for a mapped turn.

        This reads existing lap-memory traces only. It never creates baselines
        and is inert unless callers are already inside Oval mode.
        """
        history_metrics = []
        if compute_oval_segment_metrics is None or turn_def is None:
            return history_metrics
        try:
            scoped = self._filter_laps_for_replay_context(self._lap_memory_pool(), replay_time=replay_time)
        except Exception:
            scoped = self._lap_memory_pool()
        for rec in list(scoped or [])[-int(limit or 10):]:
            try:
                hist_seg = self._oval_slice_segment(rec.get("lap_df"), turn_def)
                if hist_seg is not None:
                    metrics = compute_oval_segment_metrics(hist_seg)
                    if metrics:
                        history_metrics.append(metrics)
            except Exception:
                pass
        return history_metrics

    def _build_oval_film_room_context_packet(
        self,
        film_room_packet=None,
        *,
        replay_df=None,
        focused_turn=None,
        driver_text=None,
        turn_name=None,
        lap_record=None,
        selector=None,
        force=False,
    ):
        """Build an oval-only Film Room semantic packet for the current replay frame.

        Road isolation: callers only use this behind _is_oval_mode_active(). The
        helper also returns None unless Oval mode is active or force=True. It
        compares captured driver traces to the already-loaded baseline only; it
        never generates or mutates baseline data.
        """
        if (not force) and not self._is_oval_mode_active():
            return None
        packet_in = film_room_packet if isinstance(film_room_packet, dict) else {}
        if build_oval_semantic_packet is None:
            return {
                "mode": "oval",
                "film_room": True,
                "available": False,
                "reason": "Oval semantics module is unavailable.",
                "summary": "Oval Film Room semantics are unavailable because the oval module did not load.",
                "coaching_cue": "Use the normal Film Room comparison until the oval module is available.",
                "course_mode": self.get_course_mode_state() if hasattr(self, "get_course_mode_state") else {},
            }
        baseline_df = getattr(self.analyzer, "active_baseline_data", None)
        if baseline_df is None or getattr(baseline_df, "empty", True):
            return {
                "mode": "oval",
                "film_room": True,
                "available": False,
                "reason": "baseline_missing",
                "summary": "Oval mode is active, but the verified baseline is not loaded for this combo.",
                "coaching_cue": "Load the combo baseline before using oval Film Room comparisons.",
                "course_mode": self.get_course_mode_state() if hasattr(self, "get_course_mode_state") else {},
            }

        turn_def = focused_turn if isinstance(focused_turn, dict) and focused_turn.get("start") is not None else None
        if turn_def is None:
            query = turn_name or packet_in.get("turn") or packet_in.get("focused_turn") or driver_text or ""
            turn_def = self._oval_turn_def_from_query(query, fallback_focus=False)
        if turn_def is None:
            return {
                "mode": "oval",
                "film_room": True,
                "available": False,
                "reason": "turn_unresolved",
                "summary": "Oval Film Room is active, but I could not resolve the focused turn yet.",
                "coaching_cue": "Pause inside a mapped turn or ask for a specific turn.",
                "course_mode": self.get_course_mode_state() if hasattr(self, "get_course_mode_state") else {},
            }

        driver_df = replay_df
        source = "replay_df" if driver_df is not None else "lap_memory"
        if driver_df is None and isinstance(lap_record, dict):
            driver_df = lap_record.get("lap_df")
            source = str(lap_record.get("source") or "lap_memory")
        if driver_df is None:
            lap_num = packet_in.get("valor_lap") or packet_in.get("lap")
            try:
                if lap_num not in [None, "", "--"]:
                    replay_time = self._safe_scalar_float(self.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
                    replay_session_num, replay_session_type = self._get_replay_session_context()
                    rec = self._find_lap_memory_record(int(float(str(lap_num).replace("Lap", "").strip())), replay_time=replay_time, session_num=replay_session_num, session_type=replay_session_type)
                    if isinstance(rec, dict):
                        lap_record = rec
                        driver_df = rec.get("lap_df")
                        source = "lap_memory"
            except Exception:
                pass

        driver_seg = self._oval_slice_segment(driver_df, turn_def)
        if driver_seg is None:
            return {
                "mode": "oval",
                "film_room": True,
                "available": False,
                "reason": "driver_segment_missing",
                "summary": "I do not have a clean captured driver segment for this oval turn yet.",
                "coaching_cue": "Use a completed replay lap with enough samples through the turn.",
                "turn_name": str((turn_def or {}).get("name") or turn_name or "oval turn"),
                "course_mode": self.get_course_mode_state() if hasattr(self, "get_course_mode_state") else {},
            }

        baseline_seg = self._oval_slice_segment(baseline_df, turn_def)
        if baseline_seg is None:
            return {
                "mode": "oval",
                "film_room": True,
                "available": False,
                "reason": "baseline_segment_missing",
                "summary": "The loaded baseline does not expose a clean segment for this oval turn.",
                "coaching_cue": "Use a combo with a verified oval baseline segment.",
                "turn_name": str((turn_def or {}).get("name") or turn_name or "oval turn"),
                "course_mode": self.get_course_mode_state() if hasattr(self, "get_course_mode_state") else {},
            }

        try:
            replay_time = self._safe_scalar_float(self.telemetry.safe_get("ReplaySessionTime", 0.0), None)
        except Exception:
            replay_time = None
        history_metrics = self._oval_history_metrics_for_turn(turn_def, replay_time=replay_time)
        track_width_m, lane_count = self._oval_track_lane_meta()
        turn_number = self._oval_turn_number_from_def(turn_def)
        resolved_turn = str(turn_def.get("name") or turn_def.get("turn_name") or turn_name or (f"Turn {turn_number}" if turn_number else "oval turn"))
        extra_context = {
            "query": str(driver_text or ""),
            "film_room": True,
            "selector": selector or packet_in.get("selector") or "current",
            "lap": packet_in.get("lap") or (lap_record or {}).get("lap"),
            "display_lap": packet_in.get("display_lap") or (lap_record or {}).get("display_lap"),
            "valor_lap": packet_in.get("valor_lap") or (lap_record or {}).get("lap"),
            "session_type": self.session_type,
            "track_name": self.human_track_name,
            "combo_key": self.current_combo_key,
            "source": source,
            "lane_metadata_available": bool(track_width_m is not None or lane_count is not None),
        }
        try:
            oval_packet = build_oval_semantic_packet(
                driver_seg,
                baseline_seg,
                turn_number=turn_number,
                turn_name=resolved_turn,
                track_width_m=track_width_m,
                lane_count=lane_count,
                tire_stress_history=history_metrics,
                tire_wear_data=None,
                extra_context=extra_context,
            )
        except Exception as exc:
            return {
                "mode": "oval",
                "film_room": True,
                "available": False,
                "reason": f"oval_film_room_failed:{type(exc).__name__}",
                "summary": f"Oval Film Room comparison failed safely: {type(exc).__name__}.",
                "coaching_cue": "Use the normal replay view and try again after another captured lap.",
                "turn_name": resolved_turn,
                "course_mode": self.get_course_mode_state() if hasattr(self, "get_course_mode_state") else {},
            }
        oval_packet["available"] = True
        oval_packet["film_room"] = True
        oval_packet["course_mode"] = self.get_course_mode_state() if hasattr(self, "get_course_mode_state") else {}
        return oval_packet

    def _oval_context_text_for_ai(self, packet=None):
        if not self._is_oval_mode_active():
            return ""
        if packet is None:
            packet = getattr(self, "last_oval_semantic_packet", None)
        if not isinstance(packet, dict):
            return ""
        safe = {
            "course_mode": packet.get("course_mode"),
            "available": packet.get("available"),
            "turn_number": packet.get("turn_number"),
            "turn_name": packet.get("turn_name"),
            "confidence": packet.get("confidence"),
            "summary": packet.get("summary"),
            "coaching_cue": packet.get("coaching_cue"),
            "primary_issue": packet.get("primary_issue"),
            "metrics": packet.get("metrics"),
            "baseline_metrics": packet.get("baseline_metrics"),
            "deltas": packet.get("deltas"),
            "lane": packet.get("lane"),
            "tire_stress": packet.get("tire_stress"),
            "honesty": packet.get("honesty"),
            "extra_context": packet.get("extra_context"),
        }
        return "OVAL MODE CONTEXT — use this instead of road brake-point assumptions when relevant:\n" + json.dumps(safe, default=str)

    def _append_oval_context_block(self, existing, packet=None):
        if not self._is_oval_mode_active():
            return existing
        oval_text = self._oval_context_text_for_ai(packet)
        if not oval_text:
            return existing
        base = str(existing or "")
        return base + "\n\n" + oval_text

    def _oval_baseline_howto_answer_from_turn_profile(self, driver_text):
        """Baseline-only oval guidance for generic "how do I take Turn X" PTT.

        This uses already-loaded/mapped turn profile fields only. It does not
        compare the driver, does not invent tire data, and never runs in Road
        mode.
        """
        if not self._is_oval_mode_active():
            return None
        try:
            turn_def = self._oval_turn_def_from_query(driver_text, fallback_focus=True)
        except Exception:
            turn_def = None
        if not isinstance(turn_def, dict) or not turn_def:
            return None

        name = str(turn_def.get("name") or turn_def.get("turn_name") or self._road_requested_turn_label(driver_text) or "that oval turn").strip()
        bits = [f"Oval baseline guide for {name}:"]

        brake = turn_def.get("max_brake_pct")
        gear = turn_def.get("gear_min") or turn_def.get("recommended_gear")
        min_speed = turn_def.get("min_speed") or turn_def.get("min_speed_mph")
        exit_speed = turn_def.get("exit_speed") or turn_def.get("exit_speed_mph")

        try:
            b = float(brake)
            if b <= 4.0:
                bits.append("do not create a big brake event; use lift/maintenance throttle only if the baseline calls for it")
            else:
                bits.append(f"keep the brake/lift phase disciplined, around {b:.0f} percent peak if the baseline calls for brake")
        except Exception:
            bits.append("protect entry speed first; do not add steering and brake just to force rotation")

        if gear not in [None, "", 0, "0"]:
            bits.append(f"use gear {gear}")
        try:
            if min_speed not in [None, "", "--"]:
                bits.append(f"carry about {float(min_speed):.0f} mph minimum through center")
        except Exception:
            pass
        try:
            if exit_speed not in [None, "", "--"]:
                bits.append(f"build toward {float(exit_speed):.0f} mph on exit")
        except Exception:
            pass

        bits.append("protect entry, keep the wheel quiet through center, and open your hands before you ask for exit throttle")
        return " ".join(bits).strip().rstrip(".") + "."

    def _answer_oval_ptt_query(self, driver_text, packet):
        """Deterministic oval answer layer for oval-specific PTT questions."""
        if not self._is_oval_mode_active() or self.in_film_room_state:
            return None
        if not self._is_oval_ptt_question(driver_text):
            return None
        t = f" {str(driver_text or '').lower()} "
        if not isinstance(packet, dict) or not packet.get("available"):
            # Generic oval how-to questions should still get oval baseline guidance
            # when a mapped turn profile is available. Comparison/review questions
            # still honestly require a completed/sampled lap.
            if self._is_oval_baseline_guidance_query(driver_text):
                baseline_ans = self._oval_baseline_howto_answer_from_turn_profile(driver_text)
                if baseline_ans:
                    return baseline_ans
            reason = str((packet or {}).get("summary") or (packet or {}).get("reason") or "I do not have enough oval data yet.").strip()
            cue = str((packet or {}).get("coaching_cue") or "Give me one clean completed lap, then ask again.").strip()
            return f"{reason} {cue}".strip()

        summary = str(packet.get("summary") or "").strip()
        cue = str(packet.get("coaching_cue") or "").strip()
        primary = packet.get("primary_issue") if isinstance(packet.get("primary_issue"), dict) else {}
        code = str(primary.get("code") or "").lower()
        lane = packet.get("lane") if isinstance(packet.get("lane"), dict) else {}
        tire = packet.get("tire_stress") if isinstance(packet.get("tire_stress"), dict) else {}
        honesty = [str(x) for x in (packet.get("honesty") or []) if str(x).strip()]
        turn_name = str(packet.get("turn_name") or "that corner").strip() or "that corner"

        if any(k in t for k in ["tire", "tyre", "right front", "rf", "grip fade", "wear", "save the right front"]):
            if tire.get("supported"):
                tire_summary = str(tire.get("summary") or "Tire stress trend is available.").strip()
                tire_cue = str(tire.get("cue") or cue or "Free the wheel — open the steering sooner through center and protect exit speed.").strip()
                if any("not a tire-life percentage" in h.lower() or "tire-life" in h.lower() for h in honesty):
                    return f"{tire_summary} This is a stress trend, not a tire-life percentage. {tire_cue}".strip()
                return f"{tire_summary} {tire_cue}".strip()
            return "I do not have true tire-wear data here, so I won't fake a percentage. From the available oval trace, calm the steering through center and open the wheel before throttle."

        if any(k in t for k in ["leader", "car ahead", "what is the leader", "what's the leader"]):
            base = summary or "I can compare you to the oval baseline, but I cannot verify the leader's exact lane from this packet."
            return f"I can't verify the leader's exact lane unless opponent line data is available. Against the baseline, {base[0].lower() + base[1:] if base else 'your main read is momentum and steering load.'} {cue}".strip()

        if any(k in t for k in ["line", "lane", "run high", "run low", "high or low", "inside", "outside"]):
            if lane.get("supported"):
                phrase = str(lane.get("phrase") or "Your line estimate is available but approximate.").strip()
                if float(lane.get("confidence") or 0.0) >= 0.60:
                    return f"{phrase} {cue or 'Use the line that lets the steering open earliest on exit.'}".strip()
                return f"{phrase} Treat the lane call as approximate. {cue or 'Prioritize the line that keeps center speed without extra wheel.'}".strip()
            return f"I do not have validated lane telemetry, so I won't fake high-versus-low certainty. Use the line that lets you open the wheel through center and build exit speed. Current baseline comparison says: {summary or cue}".strip()

        if any(k in t for k in ["where can i pass", "where do i pass", "overtake", "passing"]):
            pass_line = summary or "the current oval comparison points to momentum retention more than a specific passing lane."
            return f"I don't have enough opponent lane telemetry to call a guaranteed passing lane. Set it up where you can exit with less wheel and more speed down the straight; {pass_line[0].lower() + pass_line[1:] if pass_line else ''}"

        if any(k in t for k in ["scrub", "scrubbing", "center", "centre"]):
            if "center_scrub" in code:
                return f"Yes — {turn_name}. {summary} {cue}".strip()
            if "momentum" in code or "overdrive" in code:
                return f"Not pure center scrub, but the pattern is close in {turn_name}: {summary} {cue}".strip()
            return f"I don't see a clean high-confidence center-scrub call yet. {summary or cue}".strip()

        if any(k in t for k in ["overdriving", "over driving", "overdrive", "entry"]):
            if "entry_overdrive" in code:
                return f"Yes — {turn_name}. {summary} {cue}".strip()
            return f"Entry overdrive is not the clearest read right now. {summary or cue}".strip()

        if any(k in t for k in ["pinch", "pinching", "exit", "wash up", "wash-up"]):
            if "exit_pinch" in code:
                return f"Yes — {turn_name}. {summary} {cue}".strip()
            if lane.get("supported"):
                return f"The line read does not make exit pinch the top issue yet. {summary or cue}".strip()
            return f"I can't validate exact exit lane yet, so I won't fake a pinch call. {summary or cue}".strip()

        if any(k in t for k in ["momentum", "bleeding", "bleed", "where am i"]):
            if summarize_oval_packet_for_radio is not None:
                try:
                    return summarize_oval_packet_for_radio(packet, max_sentences=2)
                except Exception:
                    pass
            return f"{summary} {cue}".strip()

        return f"{summary} {cue}".strip()

    def _process_radio_input(self, driver_text):
        raw_driver_text = str(driver_text or "").strip()
        normalized_driver_text = self._normalize_racing_transcript(raw_driver_text)
        self._start_radio_diag(raw_driver_text)
        self._mark_radio_diag("process_started_at")
        self.gui.set_state("THINKING (VOICE)")
        try:
            if normalized_driver_text and normalized_driver_text != raw_driver_text:
                try:
                    self.gui.log_message(f"SYSTEM: [VOICE] raw={raw_driver_text!r} normalized={normalized_driver_text!r}", "#888888")
                except Exception:
                    pass
            driver_text = normalized_driver_text or raw_driver_text
            # Pull the current UI selector immediately before routing. This makes
            # manual Oval mode absolute for PTT even if the previous live-session
            # detection pass was stale during a transition.
            try:
                self._refresh_course_mode_state(reason="ptt_pre_route", force=False)
            except Exception:
                pass
            ptt_mode_label = "Oval" if self._is_oval_mode_active() else "Road"
            ptt_route = "unresolved"
            ptt_fresh = None
            ptt_baseline_only = None
            ptt_turn = None
            state = str(getattr(self, "connection_state", "") or "").lower()
            live_ready = bool(self.session_context_ready and state == "session_ready")
            if (not self.in_film_room_state) and self._is_team_hub_question(driver_text):
                team_spoken = self._answer_team_hub_ptt(driver_text)
                if team_spoken:
                    self._ptt_route_log_line(
                        mode="TeamHub",
                        raw=raw_driver_text,
                        normalized=driver_text,
                        route="team_hub_deterministic",
                        fresh=True,
                        baseline_only=False,
                    )
                    self.gui.log_message(f"VALOR (TEAM HUB): {team_spoken}", color="#22d3ee")
                    try:
                        self.audio.speak(team_spoken, self.ai.client if self.ai else None, priority=0, interrupt_current=True, flush=True, voice_actor=self.gui.get_selected_voice(), chunk_for_latency=True, category="ptt")
                    except Exception:
                        pass
                    self.gui.set_state("READY", is_speaking=self.audio.is_speaking)
                    return
            if (not self.in_film_room_state) and not live_ready:
                spoken = "I'm waiting for a valid iRacing session. Once the sim finishes loading, I'll pick up the new track and car."
                self._ptt_route_log_line(
                    mode=ptt_mode_label,
                    raw=raw_driver_text,
                    normalized=driver_text,
                    route="road_needs_live_session" if ptt_mode_label == "Road" else "oval_needs_live_session",
                    fresh=False,
                    baseline_only=False,
                )
                self.gui.log_message(f"VALOR (PTT): {spoken}", color="#00ffcc")
                try:
                    self.audio.speak(spoken, self.ai.client if self.ai else None, priority=0, interrupt_current=True, flush=True, voice_actor=self.gui.get_selected_voice(), chunk_for_latency=True, category="ptt")
                except Exception:
                    pass
                self.gui.set_state("READY", is_speaking=self.audio.is_speaking)
                return

            with self.data_lock:
                last_turn_analysis_snap = dict(self.last_turn_analysis) if self.last_turn_analysis else {}
                school_focus_snap = dict(self.school_focus) if self.school_focus else None
                pit_strategy_snapshot = dict(self.pit_strategy_snapshot) if self.pit_strategy_snapshot else {}
                last_live_turn_feedback = dict(self.last_live_turn_feedback) if self.last_live_turn_feedback else None
                live_packet = self._build_live_status_packet()
                rain_packet = self._build_rain_packet(live_packet)
                film_room_packet = dict(self.last_film_room_packet) if isinstance(self.last_film_room_packet, dict) else self.last_film_room_packet

            spoken = None
            structured = None
            film_room_controller_continue = False

            road_kind = None
            if (not spoken) and (not self.in_film_room_state) and self._is_road_mode_active():
                road_kind = self._road_coaching_query_kind(driver_text)
                if road_kind:
                    try:
                        ptt_turn = self._extract_turn_number(driver_text)
                    except Exception:
                        ptt_turn = None
                    ptt_fresh = self._road_fresh_comparison_available(last_turn_analysis_snap, school_focus_snap)
                    road_spoken, road_route, road_baseline_only = self._road_build_structured_answer(
                        driver_text,
                        road_kind,
                        last_turn_analysis_snap=last_turn_analysis_snap,
                        school_focus_snap=school_focus_snap,
                        pit_strategy_snapshot=pit_strategy_snapshot,
                        last_live_turn_feedback=last_live_turn_feedback,
                        live_packet=live_packet,
                        rain_packet=rain_packet,
                    )
                    if road_route:
                        ptt_route = road_route
                    if road_baseline_only is not None:
                        ptt_baseline_only = bool(road_baseline_only)
                    if road_spoken:
                        spoken = road_spoken
                        structured = road_spoken

            oval_packet = None
            oval_route_lock = False
            if (not self.in_film_room_state) and self._is_oval_mode_active():
                try:
                    oval_route_lock = bool(self._is_oval_turn_guidance_query(driver_text) or self._is_oval_ptt_question(driver_text))
                except Exception:
                    oval_route_lock = False
                try:
                    # Build once per PTT request. If the driver asks an oval-specific
                    # question, this packet answers directly; otherwise it is only
                    # appended to the AI packets in Oval mode.
                    oval_packet = self._build_oval_ptt_context_packet(driver_text, force=oval_route_lock)
                except Exception as e:
                    oval_packet = self._oval_context_unavailable_packet(f"Oval context routing failed safely: {type(e).__name__}.", driver_text)

            if self.in_film_room_state and getattr(self, "film_room_controller", None) is not None:
                try:
                    film_room_control = self.film_room_controller.handle(self, driver_text, film_room_packet=film_room_packet)
                except Exception as e:
                    film_room_control = {
                        "handled": True,
                        "continue_to_ai": False,
                        "spoken": f"Film Room control had a routing error: {type(e).__name__}.",
                    }
                if isinstance(film_room_control, dict) and film_room_control.get("handled"):
                    if film_room_control.get("film_room_packet") is not None:
                        film_room_packet = film_room_control.get("film_room_packet")
                    if film_room_control.get("continue_to_ai"):
                        film_room_controller_continue = True
                    else:
                        spoken = film_room_control.get("spoken") or "Copy."
                        structured = spoken
                        ptt_route = "film_room_controller"

            # Weekend engineer / progression questions should work inside Film Room too.
            # Replay navigation still gets handled below; this branch is only for memory/debrief style questions.
            if (not spoken) and self.ai and self.in_film_room_state and self._is_weekend_memory_query_text(driver_text):
                structured = self.ai.answer_structured_driver_query(
                    driver_text,
                    last_turn_analysis_snap,
                    school_focus_snap,
                    pit_strategy_snapshot,
                    last_live_turn_feedback,
                    live_packet=live_packet,
                    track_knowledge_packet=self.track_knowledge_packet,
                    opponent_packet=self._build_opponent_model_packet(live_packet=live_packet),
                    rain_packet=rain_packet,
                    progression_packet=self.progression_packet,
                    weekend_engineer_packet=self.weekend_engineer_packet,
                    track_name=self.human_track_name if self.session_context_ready else "the track",
                )

            if (not spoken) and oval_packet is not None and self._is_oval_mode_active() and not self.in_film_room_state:
                spoken = self._answer_oval_ptt_query(driver_text, oval_packet)
                if spoken:
                    structured = spoken
                    if oval_route_lock and self._is_oval_baseline_guidance_query(driver_text) and not bool((oval_packet or {}).get("available", False)):
                        ptt_route = "oval_baseline_howto"
                        ptt_baseline_only = True
                    elif oval_route_lock:
                        ptt_route = "oval_turn_guidance"
                        ptt_baseline_only = False
                    else:
                        ptt_route = "oval_semantic"
                        ptt_baseline_only = False
                    ptt_fresh = bool((oval_packet or {}).get("available", False))
                    try:
                        ptt_turn = self._extract_turn_number(driver_text)
                    except Exception:
                        pass

            # High-confidence cockpit / pit commands should execute before the general
            # racing Q&A router. This keeps phrases like "next black box",
            # "show in-car adjustments", "no auto fuel", and "change tires" from
            # being swallowed by broader track/weather/strategy intent handling.
            if (not spoken) and not self.in_film_room_state:
                direct_pit_first = self.telemetry.parse_direct_pit_voice_command(driver_text, pit_strategy_snapshot)
                if direct_pit_first:
                    spoken = direct_pit_first
                    ptt_route = "direct_pit_command"
                    ptt_baseline_only = False
                else:
                    sim_direct_first = self.telemetry.parse_direct_sim_command(
                        driver_text,
                        command_context={"target_car_idx": self.telemetry.get_player_car_idx() if hasattr(self.telemetry, "get_player_car_idx") else None},
                    )
                    if sim_direct_first:
                        spoken = sim_direct_first
                        ptt_route = "direct_sim_command"
                        ptt_baseline_only = False

            if (not spoken) and self.ai and not self.in_film_room_state:
                # In Oval mode, do not let the legacy road-course structured
                # turn/brake-point helpers swallow oval-style questions. They will
                # either be answered above or routed to the LLM with an oval packet.
                if self._is_oval_mode_active() and (oval_route_lock or self._oval_ptt_terms_present(driver_text)):
                    structured = None
                else:
                    structured = self.ai.answer_structured_driver_query(
                        driver_text,
                        last_turn_analysis_snap,
                        school_focus_snap,
                        pit_strategy_snapshot,
                        last_live_turn_feedback,
                        live_packet=live_packet,
                        track_knowledge_packet=self.track_knowledge_packet,
                        opponent_packet=self._build_opponent_model_packet(live_packet=live_packet),
                        rain_packet=rain_packet,
                        progression_packet=self.progression_packet,
                        weekend_engineer_packet=self.weekend_engineer_packet,
                        track_name=self.human_track_name if self.session_context_ready else "the track",
                    )

            if structured:
                spoken = structured
                if ptt_route == "unresolved":
                    ptt_route = "film_room_structured" if self.in_film_room_state else ("road_structured_summary" if self._is_road_mode_active() else "oval_structured")
                    if ptt_fresh is None and self._is_road_mode_active() and not self.in_film_room_state:
                        ptt_fresh = self._road_fresh_comparison_available(last_turn_analysis_snap, school_focus_snap)
                    if ptt_baseline_only is None:
                        ptt_baseline_only = False
            else:
                direct_pit_response = self.telemetry.parse_direct_pit_voice_command(driver_text, pit_strategy_snapshot)
                if direct_pit_response:
                    spoken = direct_pit_response
                    ptt_route = "direct_pit_command"
                    ptt_baseline_only = False
                else:
                    extracted_action = None if film_room_controller_continue else (self.ai.extract_direct_action(driver_text) if self.ai else None)
                    action_only_confirmation = None

                    film_room_action_types = {
                        "guided_debrief", "film_room_summary", "pause_analysis", "ui_mode", "best_lap_replay", "worst_lap_replay",
                        "best_turn_replay", "worst_turn_replay", "show_turn_on_lap",
                        "show_specific_lap", "jump_to_turn", "replay_event", "replay_control",
                    }
                    film_room_only_types = {
                        "jump_to_turn_analysis", "compare_turn_to_baseline", "film_room_turn_howto",
                    }
                    if extracted_action and extracted_action.get("type") in film_room_action_types:
                        if extracted_action.get("type") != "ui_mode" or extracted_action.get("mode") != "live":
                            allowed, deny_msg = self._require_film_room_access(source=f"voice:{extracted_action.get('type')}", speak=True)
                            if not allowed:
                                action_only_confirmation = deny_msg
                                extracted_action = None
                            else:
                                self.manual_live_screen_override = False
                                self.in_film_room_state = True
                                self.gui.set_app_mode("film_room")
                        if extracted_action is not None:
                            action_spoken, action_packet = self._handle_film_room_action(extracted_action, driver_text)
                        else:
                            action_spoken, action_packet = None, None
                        if action_packet is not None:
                            film_room_packet = action_packet
                        if action_spoken and action_packet is None:
                            action_only_confirmation = action_spoken
                    elif self.in_film_room_state and extracted_action and extracted_action.get("type") in film_room_only_types:
                        allowed, deny_msg = self._require_film_room_access(source=f"voice:{extracted_action.get('type')}", speak=True)
                        if not allowed:
                            action_spoken, action_packet = deny_msg, None
                        else:
                            action_spoken, action_packet = self._handle_film_room_action(extracted_action, driver_text)
                        if action_packet is not None:
                            film_room_packet = action_packet
                        if action_spoken and action_packet is None:
                            action_only_confirmation = action_spoken
                    elif self.in_film_room_state:
                        allowed, deny_msg = self._require_film_room_access(source="voice:film_room_context", speak=True)
                        if not allowed:
                            action_spoken, action_packet = deny_msg, None
                        else:
                            action_spoken, action_packet = self._handle_film_room_action(extracted_action, driver_text)
                        if action_packet is not None:
                            film_room_packet = action_packet
                        if action_spoken and action_packet is None:
                            action_only_confirmation = action_spoken
                    else:
                        sim_direct = self.telemetry.parse_direct_sim_command(
                            driver_text,
                            command_context={"target_car_idx": self.telemetry.get_player_car_idx() if hasattr(self.telemetry, "get_player_car_idx") else None},
                        )
                        if sim_direct:
                            spoken = sim_direct
                            ptt_route = "direct_sim_command"
                            ptt_baseline_only = False

                    if not spoken and action_only_confirmation:
                        spoken = action_only_confirmation
                        if ptt_route == "unresolved":
                            ptt_route = "film_room_action" if self.in_film_room_state else "direct_action"

                    if not spoken:
                        if self.ai and not self.in_film_room_state:
                            domain_check = self.ai.classify_intent(
                                driver_text,
                                has_context=(self.session_context_ready or bool(school_focus_snap) or len(last_turn_analysis_snap) > 0 or self.out_lap_active),
                            )
                            if not domain_check["allowed"] and domain_check["response_override"]:
                                spoken = domain_check["response_override"]
                                ptt_route = "intent_block"
                        if not spoken:
                            self._refresh_weekend_engineer_packet()
                            focus_packet_for_ai = self._get_active_focus_packet()
                            all_turn_packet_for_ai = self._get_last_turn_analysis_packet()
                            fact_sheet_for_ai = self.baseline_fact_sheet
                            if self._is_oval_mode_active() and oval_packet is not None and not self.in_film_room_state:
                                focus_packet_for_ai = self._append_oval_context_block(focus_packet_for_ai, oval_packet)
                                all_turn_packet_for_ai = self._append_oval_context_block(all_turn_packet_for_ai, oval_packet)
                                fact_sheet_for_ai = self._append_oval_context_block(fact_sheet_for_ai, oval_packet)
                            ai_payload = self.ai.query_llm(
                                user_text=driver_text,
                                track_name=self.human_track_name if self.session_context_ready else "UNRESOLVED",
                                baseline_loaded=(self.analyzer.active_baseline_data is not None),
                                live_packet=live_packet,
                                focus_packet=focus_packet_for_ai,
                                all_turn_packet=all_turn_packet_for_ai,
                                pit_strategy_packet=self._get_pit_strategy_packet(),
                                fact_sheet=fact_sheet_for_ai,
                                track_knowledge_packet=self.track_knowledge_packet,
                                progression_packet=self.progression_packet,
                                weekend_engineer_packet=self.weekend_engineer_packet,
                                event_journal_packet=self._event_journal_packet(limit=20, include_events=True),
                                opponent_packet=self._build_opponent_model_packet(live_packet=live_packet),
                                rain_packet=rain_packet,
                                lap_memory=self._lap_memory_pool(),
                                film_room_state=self.in_film_room_state,
                                film_room_packet=film_room_packet,
                                intent_hint=domain_check if (self.ai and not self.in_film_room_state) else None,
                            )
                            spoken = ai_payload.get("spoken_response", "Copy.")
                            if ptt_route == "unresolved":
                                if self._is_oval_mode_active() and oval_route_lock:
                                    ptt_route = "oval_turn_guidance_llm"
                                else:
                                    ptt_route = "oval_llm_fallback" if self._is_oval_mode_active() else "road_llm_fallback"

            if ptt_route == "unresolved":
                ptt_route = "oval_unknown" if self._is_oval_mode_active() else "road_unknown"
            if ptt_fresh is None and self._is_road_mode_active() and not self.in_film_room_state:
                ptt_fresh = self._road_fresh_comparison_available(last_turn_analysis_snap, school_focus_snap)
            if ptt_baseline_only is None:
                ptt_baseline_only = False
            self._ptt_route_log_line(
                mode=ptt_mode_label,
                raw=raw_driver_text,
                normalized=driver_text,
                route=ptt_route,
                fresh=ptt_fresh,
                baseline_only=ptt_baseline_only,
                turn=ptt_turn,
            )

            display_spoken = self._compact_radio_display_text(spoken, driver_text)
            display_spoken = normalize_time_text_for_display(display_spoken, decimals=3)
            speak_spoken = self._compact_track_walk_for_radio(spoken) if self._is_lap_walk_query_text(driver_text) else str(spoken or "")
            speak_spoken = normalize_time_text_for_speech(speak_spoken)

            self.gui.log_message(f"VALOR (PTT): {display_spoken}", color="#00ffcc")
            self.audio.speak(speak_spoken, self.ai.client if self.ai else None, priority=0, interrupt_current=True, flush=True, voice_actor=self.gui.get_selected_voice(), chunk_for_latency=True, category="ptt")
            self.gui.set_state("READY", is_speaking=self.audio.is_speaking)

        except Exception as e:
            self.gui.log_message(f"SYSTEM ERROR (Radio Processing): {type(e).__name__} {e}", "#ff3333")
            self._emit_radio_diag_summary(status="error")
            self.gui.set_state("READY", is_speaking=self.audio.is_speaking)

    def active_radio_loop(self):
        """PTT loop using wheel/controller input instead of continuous global keyboard polling."""
        logged_unbound = False
        last_status_refresh = 0.0
        while self.is_running:
            try:
                engine = self._ensure_ptt_input_engine()
                now = time.time()
                if now - last_status_refresh > 5.0:
                    status = self._update_ptt_input_status(log=False)
                    last_status_refresh = now
                    if engine is not None and not getattr(engine, "is_ready", False) and not logged_unbound:
                        self.gui.log_message(
                            "SYSTEM: Wheel PTT is not bound. Click BIND WHEEL PTT and press a wheel/controller button.",
                            "#ffaa00",
                        )
                        logged_unbound = True

                ptt_pressed = bool(engine and engine.is_ptt_pressed())
                if ptt_pressed and self.audio.mic_available:
                    self.audio.interrupt(flush_queue=True)
                    self.gui.log_message(self.ai.pick_phrase("radio_engaged_log") if self.ai else "VALOR: Radio open.", "#33ff99")
                    self.gui.set_state("LISTENING")
                    self.audio.play_beep("start")
                    self._mark_radio_diag("listen_started_at")
                    audio_data = self.audio.listen(timeout=4, phrase_time_limit=18)
                    self._mark_radio_diag("listen_finished_at")
                    self.audio.play_beep("stop")
                    if audio_data:
                        self._mark_radio_diag("transcribe_started_at")
                        driver_text = self.audio.transcribe(audio_data)
                        self._mark_radio_diag("transcribe_finished_at")
                        if driver_text:
                            self.gui.log_message(f"Driver: '{driver_text}'", color="white")
                            self._process_radio_input(driver_text)
                        else:
                            self._emit_radio_diag_summary(status="no_transcript")
                            self.gui.set_state("READY", is_speaking=self.audio.is_speaking)
                    else:
                        self._emit_radio_diag_summary(status="no_audio")
                        self.gui.set_state("READY", is_speaking=self.audio.is_speaking)
                    if engine:
                        engine.wait_for_release(timeout=10.0)
                time.sleep(float(getattr(Config, "PTT_JOYSTICK_POLL_INTERVAL_SEC", 0.025)))
            except Exception as e:
                self.gui.log_message(f"SYSTEM ERROR (Radio Loop): {type(e).__name__} {e}", "#ff3333")
                time.sleep(0.5)

    def start_system(self):
        if bool(getattr(self, "is_running", False)):
            try:
                self.gui.log_message("SYSTEM: Valor is already armed.", "#ffaa00")
                self.gui.set_state("WAITING FOR IRACING" if str(getattr(self, "connection_state", "")).lower() == "waiting_for_iracing" else "READY")
            except Exception:
                pass
            return

        session_key = self._get_driver_access_key()
        if not session_key:
            self.gui.log_message("SYSTEM: Driver Access Key required.", "#ff3333")
            self.gui.set_state("ACCESS REQUIRED")
            self._refresh_race_ready_check(reason="connect_missing_access_key")
            return

        ok_boot, msg_boot, payload = self._fetch_bootstrap_payload(session_key=session_key)
        if not ok_boot:
            self.gui.log_message(f"SYSTEM: {msg_boot}", "#ff3333")
            self.gui.set_state("BOOTSTRAP FAILED")
            self._refresh_race_ready_check(reason="bootstrap_failed")
            return

        try:
            self._save_local_access_state(session_key)
        except Exception as e:
            self.gui.log_message(f"SYSTEM: Could not save Driver Access Key locally: {e}", "#ffaa00")

        self._apply_bootstrap_payload(payload)
        self._refresh_race_ready_check(reason="bootstrap_ok")

        if bool((self.remote_config or {}).get("killSwitch", False)):
            self.gui.log_message("SYSTEM: Valor is temporarily disabled by remote config.", "#ff3333")
            self.gui.set_state("SERVICE DISABLED")
            return

        status = str((self.entitlements or {}).get("status", "inactive")).lower()
        if status not in {"active", "comped", "trial"}:
            self.gui.log_message(f"SYSTEM: Account not active. Status = {status}", "#ff3333")
            self.gui.set_state("ACCOUNT INACTIVE")
            return

        if not self._feature_enabled("automationEnabled"):
            self.gui.log_message("SYSTEM: Automation is not enabled for this account.", "#ff3333")
            self.gui.set_state("PLAN RESTRICTED")
            return

        # Step 8: local OpenAI key is optional. Driver Access Key is not an OpenAI key.
        api_key = ""
        device_headers = {}
        try:
            if getattr(self, "device_identity", None) is not None:
                device_headers = dict(self.device_identity.headers() or {})
        except Exception:
            device_headers = {}

        self.ai = AIBrain(api_key=api_key, config=Config)
        try:
            if hasattr(self.ai, "set_backend_auth"):
                self.ai.set_backend_auth(
                    session_key=session_key,
                    device_headers=device_headers,
                    app_version=str(getattr(Config, "APP_VERSION", "0.1.0-alpha") or "0.1.0-alpha"),
                )
        except Exception as e:
            self.gui.log_message(f"SYSTEM: AI auth context setup warning: {e}", "#ffaa00")
        try:
            if hasattr(self.audio, "set_backend_auth"):
                self.audio.set_backend_auth(
                    session_key=session_key,
                    device_headers=device_headers,
                    app_version=str(getattr(Config, "APP_VERSION", "0.1.0-alpha") or "0.1.0-alpha"),
                )
        except Exception as e:
            self.gui.log_message(f"SYSTEM: Audio auth context setup warning: {e}", "#ffaa00")
        try:
            if getattr(self, "team_hub_engine", None) is not None and hasattr(self.team_hub_engine, "set_backend_auth"):
                self.team_hub_engine.set_backend_auth(
                    session_key=session_key,
                    device_headers=device_headers,
                    app_version=str(getattr(Config, "APP_VERSION", "0.1.0-alpha") or "0.1.0-alpha"),
                )
        except Exception as e:
            self.gui.log_message(f"SYSTEM: Team Hub auth context setup warning: {e}", "#ffaa00")

        self.ai.set_driver_profile(self.gui.get_driver_name(), self.gui.get_use_driver_name())
        self.ai.set_voice_actor(self.gui.get_selected_voice())
        self.audio.set_default_voice(self.gui.get_selected_voice())
        self._prepare_microphone_for_connect()

        self._ensure_progression_store_ready(reason="startup")
        self._refresh_progression_packet(reason="startup")
        self._refresh_weekend_engineer_packet(reason="startup")

        self.is_running = True
        self.gui.toggle_buttons(is_running=True)
        self.gui.set_state("CONNECTING...")
        self.telemetry.startup()
        try:
            if self.overlay is not None:
                self.overlay.start()
                self.overlay.update_radio_call("Valor overlay armed.", priority="system", category="system")
        except Exception:
            pass

        plan_name = str((self.entitlements or {}).get("planName", "Unknown"))
        ptt_on = self._feature_enabled("pttEnabled")
        film_on = self._feature_enabled("filmRoomEnabled")
        proxy_on = bool(getattr(self.ai, "text_proxy_url", ""))

        self.gui.log_message(f"SYSTEM: Bootstrap OK. Plan = {plan_name}", "#33ff99")
        self.gui.log_message(
            f"SYSTEM: Entitlements -> automation=ON, ptt={'ON' if ptt_on else 'OFF'}, film_room={'ON' if film_on else 'OFF'}",
            "#33ff99"
        )
        tts_route = 'backend proxy' if bool(getattr(self.audio, 'tts_proxy_url', '')) else ('local OpenAI' if api_key else 'unavailable')
        self.gui.log_message(
            f"SYSTEM: Text route = {'backend proxy' if proxy_on else 'local OpenAI'}. TTS route = {tts_route}.",
            "#33ff99"
        )

        self._refresh_app_update_status(source="startup")

        self._log_data_release_status()
        self._maybe_start_data_update()

        try:
            startup_has_session = bool(self.telemetry.is_connected())
        except Exception:
            startup_has_session = False
        startup_line = "Valor connected, ready to race." if startup_has_session else "Valor armed. Waiting for iRacing."
        self.audio.speak(
            startup_line,
            self.ai.client,
            priority=1,
            voice_actor=self.gui.get_selected_voice(),
            category="system"
        )
        self.gui.log_message(f"VALOR: {startup_line}", color="#00ffcc")
        if not startup_has_session:
            self._mark_waiting_for_iracing_session(reason="startup")

        threading.Thread(target=self.passive_monitoring_loop, daemon=True).start()

        if ptt_on:
            self._update_ptt_input_status(log=True)
            threading.Thread(target=self.active_radio_loop, daemon=True).start()
        else:
            self.gui.log_message("SYSTEM: PTT disabled for current plan.", "#ffaa00")

    def stop_system(self):
        try:
            ctx = getattr(self, "_last_known_live_context", None)
            self._finalize_progression_session_with_context(ctx, reason="stop_system")
        except Exception:
            pass
        self.is_running = False
        self._waiting_for_iracing_visuals_applied = False
        self._waiting_for_iracing_visuals_reason = ""
        self._waiting_for_iracing_visuals_at = 0.0
        try:
            self.audio.interrupt(flush_queue=True)
        except Exception:
            pass
        try:
            if self.overlay is not None:
                self.overlay.stop()
        except Exception:
            pass
        self.telemetry.shutdown()
        self.gui.toggle_buttons(is_running=False)
        self.gui.set_state("SYSTEM OFFLINE", is_running=False)
        self.gui.set_app_mode("live")
        self.gui.log_message("SYSTEM: Valor disconnected.", "#ff3333")

    def copy_keys(self):
        state = str(getattr(self, "connection_state", "") or "").lower()
        track_key = str(getattr(self, "current_track_key", "unknown") or "unknown").strip()
        combo_key = str(getattr(self, "current_combo_key", "unknown") or "unknown").strip()
        live_ready = bool(
            self.session_context_ready
            and state == "session_ready"
            and track_key.lower() not in {"", "unknown", "waiting", "--"}
            and combo_key.lower() not in {"", "unknown", "waiting", "--"}
        )
        self.root.clipboard_clear()
        if not live_ready:
            clip_text = "TRACK KEY: WAITING_FOR_IRACING\nCOMBO KEY: WAITING_FOR_IRACING"
            self.root.clipboard_append(clip_text)
            self.gui.log_message("SYSTEM: No valid live keys yet. Valor is waiting for a stable iRacing session.", "#ffaa00")
            return
        clip_text = f"TRACK KEY: {track_key}\nCOMBO KEY: {combo_key}"
        self.root.clipboard_append(clip_text)
        self.gui.log_message("Live Keys copied to clipboard!", "#33ff99")


if __name__ == "__main__":
    root = tk.Tk()
    app = ValorController(root)
    root.mainloop()
    