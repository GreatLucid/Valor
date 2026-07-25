# config.py
"""
VALOR CONFIGURATION & INTERFACE CONTRACT
Centralized settings and shared schema paths for Valor and Data Manager.
"""
import os


class Config:
    # Updater patch: U4_FINAL_2026_05_13
    # --- UI SETTINGS ---
    APP_TITLE = "Valor AI Race Engineer"
    WINDOW_GEOMETRY = "1040x820"
    MIN_SIZE = (760, 620)
    BG_COLOR = "#0a0a0f"
    APP_ICON_FILE = "assets/valor_icon.ico"
    WINDOW_ICON_FILE = "assets/valor_icon.ico"
    UI_LOGO_FILE = "assets/valor_logo.png"
    UI_CORNER_LOGO_FILE = "assets/valor_logo_corner.png"


    # --- MAIN TK UI STABILITY / REPAINT GOVERNOR ---
    # The telemetry/coaching loop can run fast, but the main Tk dashboard should
    # not be forced through expensive layout/map redraws at 60 Hz, especially
    # while the user is moving, scrolling, or resizing the window.
    GUI_REFRESH_INTERVAL_SEC = 0.20
    GUI_INTERACTION_REFRESH_INTERVAL_SEC = 0.60
    GUI_INTERACTION_HOLD_SEC = 0.45
    GUI_RESIZE_SETTLE_SEC = 0.30
    GUI_SCROLL_DEBOUNCE_SEC = 0.08
    GUI_SCROLL_INTERACTION_DEBOUNCE_SEC = 0.20
    GUI_MAP_REFRESH_SEC = 0.12
    GUI_MAP_INTERACTION_REFRESH_SEC = 0.50
    OVERLAY_MAIN_UI_INTERACTION_PAUSE_SEC = 0.35

    # --- OVERLAY MONITOR SAFETY ---
    # Protect movable overlay windows from stale multi-monitor layouts, mixed
    # resolutions, and accidental DPI/coordinate jumps while dragging/resizing.
    OVERLAY_GEOMETRY_SAFETY_ENABLED = True
    OVERLAY_LAYOUT_MONITOR_SIGNATURE_ENABLED = True
    OVERLAY_LAYOUT_RESET_ON_SCREEN_MISMATCH = False
    OVERLAY_GEOMETRY_MARGIN_PX = 24
    OVERLAY_MAX_SCREEN_FRACTION = 0.92
    # Overlay grab/resize safety. HUD-style overlays use transparent/chroma-key
    # windows, so the bottom-right resize area must be physically larger than
    # the tiny visual handle. Otherwise the mouse can land on transparent pixels
    # and feel like the overlay is impossible to grab in a sim rig.
    OVERLAY_RESIZE_EDGE_PX = 52
    OVERLAY_HUD_RESIZE_EDGE_PX = 78
    OVERLAY_MAP_RESIZE_EDGE_PX = 90
    # Keep the physical clickable pad large enough for transparent HUD windows,
    # but do not draw expensive stippled chrome every frame.
    OVERLAY_MIN_GRAB_PAD_PX = 42
    OVERLAY_HUD_MIN_GRAB_PAD_PX = 58
    OVERLAY_MAP_MIN_GRAB_PAD_PX = 64

    # --- OVERLAY DRAW CADENCE ---
    # The overlay scheduler runs on Tk's event loop. Keep high-motion HUD assets
    # at racing cadence and text-heavy boards slower so Aura/Map stay smooth.
    OVERLAY_TICK_MS = 16
    OVERLAY_COACH_DRAW_HZ = 60
    OVERLAY_MAP_DRAW_HZ = 60
    OVERLAY_AURA_DRAW_HZ = 60
    OVERLAY_RADAR_DRAW_HZ = 30
    OVERLAY_STEER_DRAW_HZ = 30
    OVERLAY_RELATIVE_DRAW_HZ = 16
    OVERLAY_BOARD_DRAW_HZ = 10
    OVERLAY_DELTA_DRAW_HZ = 10
    OVERLAY_RADIO_DRAW_HZ = 10
    OVERLAY_HOVER_REDRAW_SEC = 0.20
    OVERLAY_RESIZE_PREVIEW_DRAW_SEC = 0.10

    # --- RUNTIME STORAGE PATHS ---
    # Installed apps should never write user state into Program Files.
    # These helpers keep access keys, bindings, progression, overlays, audio cache,
    # and downloaded data packs in the user's writable AppData folder.
    APPDATA_VENDOR_FOLDER = "Valor Sim Racing"
    APPDATA_PRODUCT_FOLDER = "Valor"

    @staticmethod
    def _local_appdata_root():
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.abspath(base)

    @staticmethod
    def runtime_dir():
        return os.path.join(Config._local_appdata_root(), Config.APPDATA_VENDOR_FOLDER, Config.APPDATA_PRODUCT_FOLDER)

    @staticmethod
    def live_data_dir():
        return os.path.join(Config.runtime_dir(), "data")

    @staticmethod
    def cache_dir():
        return os.path.join(Config.runtime_dir(), "cache")

    @staticmethod
    def ensure_runtime_dirs():
        for path in (Config.runtime_dir(), Config.live_data_dir(), Config.cache_dir()):
            try:
                os.makedirs(path, exist_ok=True)
            except Exception:
                pass

    @staticmethod
    def runtime_path(filename):
        Config.ensure_runtime_dirs()
        return os.path.join(Config.runtime_dir(), str(filename or "").strip())

    @staticmethod
    def live_data_path(relative_path):
        Config.ensure_runtime_dirs()
        return os.path.join(Config.live_data_dir(), os.path.normpath(str(relative_path or "").strip()))

    @staticmethod
    def cache_path(relative_path=""):
        Config.ensure_runtime_dirs()
        rel = str(relative_path or "").strip()
        return os.path.join(Config.cache_dir(), os.path.normpath(rel)) if rel else Config.cache_dir()

    # --- VALOR TUTORIAL / ONBOARDING SETTINGS ---
    # UI-only first-run tutorial and permanent in-app help center. This must stay
    # isolated from telemetry, PTT routing, baseline math, and overlay drawing.
    TUTORIAL_ENABLED = True
    TUTORIAL_FIRST_RUN_ENABLED = True
    TUTORIAL_STATE_FILE = "valor_tutorial_state.json"
    TUTORIAL_FIRST_RUN_DELAY_MS = 950

    # Fresh installs should not flood the driver's screen with overlay windows.
    # Existing saved overlay layouts/profiles are preserved by main.py.
    OVERLAY_FRESH_INSTALL_DEFAULTS_OFF = True
    OVERLAY_START_RESPECTS_LAUNCHER_PROFILE = True

    # --- PRODUCT / BOOTSTRAP SETTINGS ---
    BOOTSTRAP_URL = "https://www.valorsimracing.com/_functions/bootstrap"

    # --- TEAM HUB / BASELINE PACK CLOUD SYNC ---
    # Local-first: if the endpoint is unavailable, Team Hub remains usable offline.
    TEAM_HUB_ENABLED = True
    TEAM_HUB_API_URL = "https://www.valorsimracing.com/_functions/teamhub"
    TEAM_HUB_API_TIMEOUT_SEC = 20.0
    TEAM_HUB_ACTIVE_BASELINE_LIMIT = 5
    TEAM_HUB_API_TOKEN = ""
    BOOTSTRAP_TIMEOUT_SEC = 8.0

    # --- APP / DEVICE IDENTITY SETTINGS ---
    # APP_VERSION is the installed desktop build version. Keep this separate
    # from LOCAL_DATA_VERSION, which belongs to baseline/data packs.
    APP_VERSION = "1.0.16"
    APP_CHANNEL = "alpha"
    DEVICE_ID_FILE = "valor_device.json"
    DEVICE_ID_ENABLED = True

    # --- APP UPDATE SETTINGS ---
    # Phase 2 update flow: notify, download, verify SHA-256, then launch installer.
    # This is intentionally separate from LOCAL_DATA_VERSION/DataReleases.
    APP_UPDATE_ENABLED = True
    APP_UPDATE_TIMEOUT_SEC = 60.0
    APP_UPDATE_MAX_BYTES = 1024 * 1024 * 1024
    APP_UPDATE_REQUIRE_SHA256 = True
    APP_UPDATE_CACHE_FOLDER = "app_updates"
    APP_UPDATE_INSTALLER_BASENAME = "Valor_Setup"

    # --- BACKEND TEXT PROXY SETTINGS (STEP 7) ---
    # Public release security: text/TTS proxy requests are authenticated with
    # the driver's session key + device identity headers, not a bundled shared
    # proxy token. Keep these endpoint URLs only; do not ship backend secrets in
    # the desktop app.
    TEXT_PROXY_URL = "https://www.valorsimracing.com/_functions/textproxy"
    TEXT_PROXY_TIMEOUT_SEC = 20.0
    TEXT_PROXY_AUTH_HEADER = "X-Valor-Session-Key"
    TEXT_PROXY_TOKEN = ""
    LOCAL_DATA_VERSION = "2026.04.17.1"
    DATA_UPDATE_AUTO_INSTALL = True
    DATA_UPDATE_TIMEOUT_SEC = 45.0
    DATA_UPDATE_MAX_BYTES = 350 * 1024 * 1024
    
    # --- BACKEND TTS PROXY SETTINGS (STEP 8) ---
    TTS_PROXY_URL = "https://www.valorsimracing.com/_functions/ttsproxy"
    TTS_PROXY_TIMEOUT_SEC = 12.0
    TTS_PROXY_AUTH_HEADER = "X-Valor-Session-Key"
    TTS_PROXY_TOKEN = ""

    TTS_PROXY_CONNECT_TIMEOUT_SEC = 3.5


    # --- INTERFACE CONTRACT (DATA MANAGER CONNECTION) ---
    DRIVER_PROFILE_FILE = "valor_driver_profile.json"
    BASELINE_REGISTRY_FILE = "valor_baselines.json"
    CORNER_MAP_FILE = "valor_corner_maps.json"
    TURN_PROFILE_FILE = "valor_turn_profiles.json"
    COMBO_META_FILE = "valor_combo_meta.json"


    # --- PTT INPUT SETTINGS ---
    # Use wheel/controller PTT by default. Global keyboard PTT is intentionally off
    # because continuous keyboard polling can cause frame/FFB hitches on some rigs.
    PTT_INPUT_MODE = "joystick"          # "joystick" or "keyboard"
    ENABLE_GLOBAL_KEYBOARD_PTT = False   # risky fallback only; keep False for alpha

    # Emergency fallback for wheels that are not exposed to Windows joystick APIs.
    # Tester setup: map a wheel button to keyboard key V in Logitech G HUB.
    # This does NOT turn on broad keyboard PTT mode; it only gives Valor a safe
    # backup when direct wheel/controller binding is unavailable.
    PTT_KEYBOARD_FALLBACK_ENABLED = True
    PTT_KEYBOARD_FALLBACK_KEY = "v"

    PTT_JOYSTICK_DEVICE_INDEX = 0
    PTT_JOYSTICK_BUTTON = -1             # -1 means unbound; use the UI bind button
    # Keep False by default. Steering wheel rotation is an axis and should not bind as PTT.
    # Only turn this on if your desired PTT control is a trigger/paddle that reports as an axis.
    PTT_ALLOW_AXIS_BINDING = False
    PTT_BIND_TIMEOUT_SEC = 10.0
    PTT_JOYSTICK_POLL_INTERVAL_SEC = 0.025
    PTT_JOYSTICK_REFRESH_SEC = 2.0

    # --- AUDIO SETTINGS ---
    TTS_VOLUME = 1.0
    TTS_VOLUME_MIN = 0.0
    TTS_VOLUME_MAX = 1.0
    TTS_VOLUME_STEP = 0.05
    AUDIO_SETTINGS_FILE = "valor_audio_settings.json"
    UI_SETTINGS_FILE = "valor_ui_settings.json"

    # --- MICROPHONE INPUT SETTINGS ---
    # None/default means use Windows default input. Users can choose a specific
    # SpeechRecognition/PyAudio device from the UI; Valor must fail open if it is missing.
    MICROPHONE_DEVICE_INDEX = None
    MICROPHONE_DEVICE_NAME = ""
    DEFAULT_PTT_KEY = "v"
    # --- KOKORO COLD SWITCH 1A ---
    # TTS_PROVIDER="kokoro" sends all Valor speech through local Kokoro ONNX.
    # OpenAI/Text Proxy remains the brain/text layer; this only swaps voice generation.
    TTS_PROVIDER = "kokoro"
    VOICE_MODEL = "kokoro-v1.0-onnx"
    VOICE_ACTOR = "am_eric"
    AVAILABLE_TTS_VOICES = [
        "am_eric",
        "am_liam",
        "am_michael",
        "am_fenrir",
        "af_river",
        "af_alloy",
        "af_aoede",
        "af_heart",
    ]
    KOKORO_MODEL_FILE = "models/kokoro/kokoro-v1.0.onnx"
    KOKORO_VOICES_FILE = "models/kokoro/voices-v1.0.bin"
    KOKORO_SPEED = 1.0
    KOKORO_CPU_THREADS = 2
    KOKORO_MAX_CHARS = 1200

    # Cache every final spoken line by exact text/voice/provider. This protects
    # iRacing from repeated local inference and makes repeated calls instant.
    TTS_AUTO_CACHE_ALL_ENABLED = True
    TTS_CACHE_TTL_DAYS = 21.0
    TTS_CACHE_MAX_MB = 1500.0
    TTS_CACHE_CLEANUP_ON_STARTUP = True

    AUDIO_MAX_AGE_SEC = 30.0
    CONNECTED_AUDIO_MAX_AGE_SEC = 20.0
    PRE_RACE_AUDIO_MAX_AGE_SEC = 45.0

    # --- SPOKEN COACHING LOOP CONTROL ---
    # When False, Valor still analyzes laps, updates target UI/overlays, stores
    # progression, Film Room, and answers PTT. Only automatic spoken target-turn
    # coaching is quieted.
    COACHING_LOOP_SPOKEN_ENABLED_DEFAULT = True
    COACHING_LOOP_QUIET_KEEP_LAP_HEADER = True
    # PTT voice latency: when the desktop is using the Wix TTS proxy, true byte-stream
    # playback cannot start until the proxy returns audio. Split only PTT answers
    # into small radio-safe chunks so the first spoken sentence starts sooner.
    # Kokoro is local, so first test disables cloud-latency chunking.
    # This avoids multi-part local inference and protects against mid-answer gaps.
    PTT_TTS_CHUNKING_ENABLED = False
    PTT_TTS_CHUNK_CHARS = 90
    PTT_TTS_CHUNK_MAX_SEGMENTS = 3

    # PTT route audit: runtime-only logging for testing/debugging. This does not
    # change routing; it records which deterministic/AI route answered each PTT.
    PTT_ROUTE_AUDIT_ENABLED = True
    PTT_ROUTE_AUDIT_FILE = "valor_ptt_route_audit.jsonl"
    PTT_ROUTE_AUDIT_MAX_BYTES = 2 * 1024 * 1024
    PTT_MAX_TOKENS = 110

    AUDIO_PTT_IMMEDIATE = True
    AUDIO_DROP_NON_PTT_WHEN_BUSY = True
    AUDIO_DROP_BUSY_QUEUE_DEPTH = 1
    AUDIO_MIXER_BUFFER = 2048
    ENABLE_TTS_STREAMING = True
    TTS_STREAM_RESPONSE_FORMAT = "pcm"
    TTS_STREAM_SAMPLE_RATE = 24000
    TTS_STREAM_CHANNELS = 1
    TTS_STREAM_SEGMENT_MS = 180
    TTS_STREAM_HTTP_CHUNK_BYTES = 8192
    TTS_HTTP_TIMEOUT_SEC = 12.0


    VOICE_LABELS = {
        "am_eric": "Eric - clean / direct",
        "am_liam": "Liam - race engineer",
        "am_michael": "Michael - deeper / crew chief",
        "am_fenrir": "Fenrir - intense / aggressive",
        "af_river": "River - smooth / calm",
        "af_alloy": "Alloy - neutral / sharp",
        "af_aoede": "Aoede - expressive / premium",
        "af_heart": "Heart - natural / warm",
    }

    # --- PERSONALIZATION ---
    DEFAULT_DRIVER_NAME = ""
    USE_DRIVER_NAME_DEFAULT = False

    # --- AI SETTINGS ---
    TEXT_MODEL = "gpt-4o-mini"
    MAX_TOKENS = 180
    TEMPERATURE = 0.35
    HISTORY_TURNS_TO_KEEP = 6
    FILM_ROOM_HISTORY_TURNS_TO_KEEP = 2
    FILM_ROOM_LAP_MEMORY_TO_KEEP = 4
    FILM_ROOM_MAX_TOKENS = 240

    # --- RADIO / EVENT COOL DOWNS ---
    MOTIVATION_COOLDOWN_SEC = 45
    PRE_RACE_CALL_COOLDOWN_SEC = 25
    PASS_EVENT_DEBOUNCE_SEC = 3.0
    BATTLE_SUMMARY_MIN_DURATION_SEC = 4.0


    # --- VALOR EVENT JOURNAL / SESSION MOMENT MEMORY ---
    # Records important trigger moments so Film Room, debriefs, PTT session-story
    # questions, and progression summaries can use the same live-event plumbing.
    # This does not change turn how-to routing, baseline comparison logic, or coaching math.
    EVENT_JOURNAL_ENABLED = True
    EVENT_JOURNAL_PERSIST_ENABLED = False
    EVENT_JOURNAL_FILE = "valor_event_journal.jsonl"
    EVENT_JOURNAL_MAX_EVENTS_PER_SESSION = 300
    EVENT_JOURNAL_PERSIST_MIN_SEVERITY = "medium"
    EVENT_JOURNAL_DEBUG_LOGS = False

    # --- RADIO FLAVOR / PERSONALITY SETTINGS ---
    # Deterministic event-based flavor. This never changes coaching math or PTT routing.
    RADIO_FLAVOR_ENABLED = True
    RADIO_FLAVOR_LEVEL = "subtle"  # "off", "subtle", or "full"
    RADIO_FLAVOR_MIN_GAP_SEC = 30.0
    RADIO_FLAVOR_MAX_PER_LAP = 2
    RADIO_FLAVOR_DROP_IF_AUDIO_BUSY = False
    RADIO_FLAVOR_ALLOW_FINISH_CALLS = True
    RADIO_FLAVOR_ALLOW_PASS_CALLS = True
    RADIO_FLAVOR_ALLOW_DEFENSE_CALLS = True
    RADIO_FLAVOR_ALLOW_PB_CALLS = True
    RADIO_FLAVOR_ALLOW_FASTEST_LOBBY_CALLS = True
    RADIO_FLAVOR_ALLOW_OPENING_LAP_CALLS = True
    RADIO_FLAVOR_ALLOW_TARGET_STREAK_CALLS = True
    RADIO_FLAVOR_ALLOW_RECOVERY_CALLS = True
    RADIO_FLAVOR_ALLOW_WHITE_FLAG_CALLS = True
    RADIO_FLAVOR_ALLOW_PRESSURE_CALLS = True
    RADIO_FLAVOR_ALLOW_ATTACK_CALLS = True
    RADIO_FLAVOR_ALLOW_INCIDENT_SURVIVAL_CALLS = True
    RADIO_FLAVOR_ALLOW_PIT_LANE_CALLS = True
    RADIO_FLAVOR_ALLOW_FORMATION_CALLS = True
    RADIO_FLAVOR_ALLOW_GREEN_PERSONALITY_CALLS = True
    RADIO_FLAVOR_ALLOW_SIDE_BY_SIDE_SURVIVAL_CALLS = True
    RADIO_FLAVOR_ALLOW_INCIDENT_RESET_CALLS = True
    RADIO_FLAVOR_ALLOW_TARGET_FIXED_CALLS = True
    RADIO_FLAVOR_ALLOW_REPEATED_TARGET_MISS_CALLS = True
    RADIO_FLAVOR_ALLOW_LONG_BATTLE_CALLS = True
    RADIO_FLAVOR_ALLOW_POST_RACE_CALLS = True
    RADIO_FLAVOR_ALLOW_FILM_ROOM_PERSONALITY_CALLS = True
    RADIO_FLAVOR_ALLOW_QUAL_RESULT_CALLS = True
    RADIO_FLAVOR_ALLOW_WAITING_FOR_IRACING_CALLS = True
    RADIO_FLAVOR_ALLOW_UPDATE_AVAILABLE_CALLS = True
    RADIO_FLAVOR_ALLOW_BACK_GRID_CALLS = True
    RADIO_FLAVOR_ALLOW_DAMAGE_CALLS = True

    RADIO_FLAVOR_PIT_INITIAL_DELAY_SEC = 1.8
    RADIO_FLAVOR_PIT_READY_DELAY_SEC = 6.0
    RADIO_FLAVOR_PIT_LONG_DELAY_SEC = 120.0
    RADIO_FLAVOR_POST_RACE_IDLE_DELAY_SEC = 12.0
    RADIO_FLAVOR_LONG_BATTLE_MIN_SEC = 45.0
    RADIO_FLAVOR_LONG_BATTLE_CLOSE_GAP_SEC = 1.6

    # Flavor Audio Reliability Pass:
    # Allow a tiny flavor queue so earned personality calls can actually speak
    # instead of only flashing on the radio overlay. Critical lanes still keep
    # priority through lower numeric priority values and interrupt rules.
    RADIO_FLAVOR_MAX_QUEUE_DEPTH = 3
    RADIO_FLAVOR_MAX_QUEUE_DEPTH_BEHIND_CRITICAL = 1
    RADIO_FLAVOR_MIN_EXPIRES_SEC = 6.0
    RADIO_FLAVOR_PIT_MIN_EXPIRES_SEC = 12.0
    RADIO_FLAVOR_PIT_INITIAL_COOLDOWN_SEC = 9999.0
    RADIO_FLAVOR_PIT_READY_COOLDOWN_SEC = 45.0
    RADIO_FLAVOR_PIT_LONG_COOLDOWN_SEC = 90.0
    RADIO_FLAVOR_PIT_EXIT_COOLDOWN_SEC = 45.0
    RADIO_FLAVOR_WAITING_FOR_IRACING_COOLDOWN_SEC = 300.0
    RADIO_FLAVOR_UPDATE_AVAILABLE_COOLDOWN_SEC = 9999.0
    RADIO_FLAVOR_DAMAGE_COOLDOWN_SEC = 75.0
    # Alpha diagnostic: logs one compact reason when lap flavor does not fire.
    # Safe to set False for release builds after flavor is validated.
    RADIO_FLAVOR_DEBUG_LOGS = True


    # --- PTT / RACECRAFT TUNE ---
    # Human radio phrases like "talk to me" should route to the live race picture,
    # not the off-topic guard. Opponent turn-delta answers can speak after one
    # completed timed segment, with confidence language improving as samples build.
    PTT_ALLOW_LOOSE_SESSION_TALK = True
    OPPONENT_TURN_DELTA_MIN_SAMPLES = 1
    OPPONENT_TURN_DELTA_MEDIUM_CONFIDENCE_SAMPLES = 2
    OPPONENT_TURN_DELTA_HIGH_CONFIDENCE_SAMPLES = 4
    RACECRAFT_REQUIRE_GREEN_FOR_PRAISE = True

    # --- TRACK / PHYSICS DEFAULTS ---
    DEFAULT_TRACK_LENGTH_M = 5000.0

    # --- ROAD / OVAL MODE CONTROL ---
    # Pass 1 only: this controls architecture/state. Oval physics/semantics are
    # intentionally introduced in later passes. Auto is conservative and defaults
    # to Road when uncertain.
    DEFAULT_COURSE_MODE = "Auto"          # "Auto", "Road", or "Oval"
    COURSE_MODE_CHOICES = ["Auto", "Road", "Oval"]

    # --- IRACING SESSION LIFECYCLE ---
    # Short SDK/UI flickers happen during loading and session transitions.
    # Valor should not hard-reset on the first missing poll, but it should stop
    # showing stale live context quickly if iRacing stays unavailable.
    IRACING_TRANSITION_GRACE_SEC = 3.0
    IRACING_HARD_DISCONNECT_SEC = 25.0
    IRACING_RECONNECT_STABLE_POLLS = 3
    IRACING_RECONNECT_STABLE_SEC = 1.0

    # Session Crash Guard 1A: iRacing can briefly expose a dead SDK var_buf
    # while changing sessions/events. Telemetry reports the unsafe window;
    # main.py owns any controlled SDK rebuild so session memory is not lost.
    IRACING_VARBUF_COOLDOWN_SEC = 1.25
    IRACING_VARBUF_REBUILD_AFTER_SEC = 2.5
    IRACING_VARBUF_REBUILD_MIN_GAP_SEC = 4.0
    SESSION_TRANSITION_DEBUG_ENABLED = True
    SESSION_TRANSITION_DEBUG_FILE = "valor_session_transition_debug.jsonl"

    # --- OUT LAP GATES (for main.py patch next) ---
    OUTLAP_MIN_SECONDS = 12.0
    OUTLAP_MIN_LAPDIST_PCT = 0.18
