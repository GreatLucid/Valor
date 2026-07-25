# ai_brain.py
"""
VALOR AI BRAIN
Manages OpenAI API interactions, filters driver intent,
maintains chat history, and routes deterministic radio queries.
"""
import json
import random
import re
import urllib.request
import urllib.error
from openai import OpenAI
from racecraft_advisor import RacecraftAdvisor
from opponent_model import OpponentModelBuilder
from strategy_engine import StrategyEngineBuilder
from rain_engine import RainIntelligenceBuilder
from valor_time_speech import lap_time_to_speech, lap_time_to_display, delta_to_speech, clean_spoken_time_text, normalize_time_text_for_speech


class AIBrain:
    def __init__(self, api_key, config):
        self.client = OpenAI(api_key=api_key) if api_key else None
        self.text_proxy_url = str(getattr(config, "TEXT_PROXY_URL", "") or "").strip()
        self.text_proxy_timeout_sec = float(getattr(config, "TEXT_PROXY_TIMEOUT_SEC", 20.0))
        self.text_proxy_auth_header = str(getattr(config, "TEXT_PROXY_AUTH_HEADER", "X-Valor-Session-Key") or "X-Valor-Session-Key")
        # Public release security: no shared proxy secret is bundled in Valor.
        # main.py injects the active Driver Access Key/session key and device
        # identity after bootstrap succeeds.
        self.text_proxy_token = ""
        self.backend_session_key = ""
        self.backend_device_headers = {}
        self.backend_app_version = str(getattr(config, "APP_VERSION", "0.1.0-alpha") or "0.1.0-alpha").strip()
        self.text_model = config.TEXT_MODEL
        self.max_tokens = getattr(config, "MAX_TOKENS", 180)
        self.ptt_max_tokens = getattr(config, "PTT_MAX_TOKENS", 110)
        self.temperature = getattr(config, "TEMPERATURE", 0.35)
        self.history_turns_to_keep = getattr(config, "HISTORY_TURNS_TO_KEEP", 6)
        self.film_room_history_turns_to_keep = getattr(config, "FILM_ROOM_HISTORY_TURNS_TO_KEEP", 2)
        self.film_room_lap_memory_to_keep = getattr(config, "FILM_ROOM_LAP_MEMORY_TO_KEEP", 4)
        self.film_room_max_tokens = getattr(config, "FILM_ROOM_MAX_TOKENS", 240)

        self.voice_actor = getattr(config, "VOICE_ACTOR", "echo")
        self.available_voices = list(getattr(config, "AVAILABLE_TTS_VOICES", ["echo"]))

        self.driver_name = getattr(config, "DEFAULT_DRIVER_NAME", "").strip()
        self.use_driver_name = bool(getattr(config, "USE_DRIVER_NAME_DEFAULT", False))

        self.radio_rng = random.Random()
        self.last_phrase_memory = {}
        self.session_history = []

        self.phrase_banks = {
            "pit_outlap": {
                "practice": ["Out lap. Build the tires.", "Out lap. Settle in.", "Out lap. Clean launch."],
                "qual": ["Out lap. Clean launch.", "Out lap. Prep the tires.", "Out lap. Build it up."],
                "race": ["Out lap. Build what you need.", "Out lap. Stay composed.", "Out lap. Keep it clean."],
            },
            "outlap_complete": {
                "practice": ["Out lap complete. Let's push.", "Prep done. Let's work.", "Out lap done. Build a lap."],
                "qual": ["Prep done. Commit.", "Out lap complete. Be exact.", "This one counts. Let's go."],
                "race": ["Prep phase done. Settle in.", "We're live now. Stay sharp.", "Out lap complete. Head down."],
            },
            "pre_race_formation": {
                "practice": ["Build tire temp and stay sharp.", "Keep it clean and get settled.", "Bring the car in smoothly."],
                "qual": ["Get heat in it and stay tidy.", "Calm build lap. Stay exact.", "Bring the tires in cleanly."],
                "race": ["Formation lap. Build tire temp and stay sharp.", "Formation lap. Stay composed and look after the tires.", "Pace lap. Calm hands, clean launch, eyes forward."],
            },
            "grid_ready": {
                "practice": ["Be ready when you roll.", "Settle in and be exact.", "Get set for the lap."],
                "qual": ["Ready for the run. Commit to the first brake zone.", "Be ready. Clean launch, clean first sector.", "This lap starts now. Be precise."],
                "race": ["Grid up. Be ready for the start.", "Ready for green. Nail the launch and first brake zone.", "Get set. Eyes up for lights out."],
            },
            "midlap_focus": {
                "practice": ["{turn}. {technique_cap}.", "Focus {turn}. {technique_cap}."],
                "qual": ["{turn}. {technique_cap}.", "Precision at {turn}. {technique_cap}."],
                "race": ["{turn}. {technique_cap}.", "Coming to {turn}. {technique_cap}."],
            },
            "progress_passed": {
                "practice": ["Good fix in {turn}.", "Better at {turn}.", "Clean on {turn}."],
                "qual": ["Good correction {turn}.", "Better. {turn} is matched.", "Clean on {turn}."],
                "race": ["Good fix {turn}.", "Better at {turn}.", "Cleaned up {turn}."],
            },
            "progress_improved": {
                "practice": ["Better at {turn}.", "Improved {turn}.", "{turn} is moving the right way."],
                "qual": ["Better at {turn}.", "Improved {turn}.", "{turn} is sharper."],
                "race": ["Better at {turn}.", "Improved {turn}.", "{turn} is cleaner."],
            },
            "progress_maintained": {
                "practice": ["Same at {turn}.", "Maintained {turn}.", "Keep working {turn}."],
                "qual": ["Same at {turn}.", "Tighten up {turn}.", "Be exact in {turn}."],
                "race": ["Same at {turn}.", "Keep working {turn}.", "Chip away at {turn}."],
            },
            "progress_failed": {
                "practice": ["Lost {turn} again.", "{turn} slipped away.", "Reset {turn}."],
                "qual": ["Missed {turn}.", "Lost {turn}.", "Reset {turn}."],
                "race": ["Cost us in {turn}.", "Lost time {turn}.", "Reset {turn}."],
            },
            "invalid_lap": {
                "practice": ["Clean lap needed.", "Incidents first.", "Get a clean lap."],
                "qual": ["Clean lap needed.", "Keep it clean.", "Incidents cost us."],
                "race": ["Clean lap needed.", "Incidents first.", "Clear the incidents."],
            },
            "comparison_incomplete": {
                "practice": ["I'm live now. Reading the first full comparison.", "Telemetry is up. I'm locking the first coaching target now.", "I've got the car live. Closing the first clean comparison now."],
                "qual": ["I'm live now. Reading the first full comparison.", "Telemetry is up. I'm locking the first coaching target now.", "I've got the car live. Closing the first clean comparison now."],
                "race": ["I'm live now. Reading the first full comparison.", "Telemetry is up. I'm locking the first coaching target now.", "I've got the car live. Closing the first clean comparison now."],
            },
            "next_target_intro": {
                "practice": ["Target {turn}.", "Loss is {turn}.", "Gain is {turn}."],
                "qual": ["Target {turn}.", "Fix {turn}.", "Gain is {turn}."],
                "race": ["Target {turn}.", "Loss is {turn}.", "Gain is {turn}."],
            },
            "lap_summary_intro": {
                "practice": ["Lap {lap}, {lap_time}.", "Lap {lap} done, {lap_time}."],
                "qual": ["Lap {lap}, {lap_time}.", "Across the line. Lap {lap}, {lap_time}."],
                "race": ["P{position}. Lap {lap}, {lap_time}.", "Lap {lap}, {lap_time}, P{position}."],
            },
            "qual_result": [
                "Qualifying done. P{position}.",
                "Session done. P{position}.",
                "P{position} on the grid.",
            ],
            "race_result_good": [
                "Race over. P{position}. Great drive.",
                "Finished. P{position}. Strong work.",
                "That's it. P{position}. Solid drive.",
            ],
            "race_result_neutral": [
                "Race complete. P{position}.",
                "Finished. P{position}. Bank it.",
                "That's the race. P{position}.",
            ],
            "race_result_bad": [
                "Race over. P{position}. Tough one.",
                "Finished. P{position}. We'll review it.",
                "That's it. P{position}. Reset and review.",
            ],
            "motivation": {
                "practice": [
                    "You're fine. One clean corner at a time.",
                    "Stay patient. Build the lap properly.",
                    "Trust the process. Clean inputs.",
                ],
                "qual": [
                    "Breathe. Commit to the references.",
                    "Stay sharp. One exact lap.",
                    "Trust your marks and send it cleanly.",
                ],
                "race": [
                    "Stay in it. Clean exits and good decisions.",
                    "Keep your head down. Make him earn it.",
                    "You're in this. Stay composed and execute.",
                ],
            },
            "attack_hint": {
                "race": [
                    "Good run. Prioritize the next straight.",
                    "You're close enough now. Protect the exit.",
                    "Build the exit here and pressure him into the brake zone.",
                ]
            },
            "defend_hint": {
                "race": [
                    "Protect the inside if he gets overlap.",
                    "Make him go the long way around.",
                    "Be predictable and strong on corner entry.",
                ]
            },
            "radio_engaged_log": [
                "VALOR: Radio open.",
                "VALOR: Driver radio engaged.",
            ],
        }

    # ---------- Session / personalization ----------
    def clear_session_history(self):
        self.session_history = []

    def reset_session_history(self):
        self.clear_session_history()

    def set_driver_profile(self, driver_name="", use_driver_name=False):
        self.driver_name = (driver_name or "").strip()
        self.use_driver_name = bool(use_driver_name)

    def set_voice_actor(self, voice_actor):
        if voice_actor:
            self.voice_actor = voice_actor

    def get_available_voice_options(self):
        return list(self.available_voices)

    def _maybe_address(self):
        if self.use_driver_name and self.driver_name:
            return f"{self.driver_name}, "
        return ""

    def set_backend_auth(self, session_key="", device_headers=None, app_version=""):
        """Inject per-driver backend auth after bootstrap.

        The desktop no longer carries a shared proxy token. Wix text/TTS proxy
        endpoints should validate X-Valor-Session-Key plus the device headers
        already used by bootstrap.
        """
        self.backend_session_key = str(session_key or "").strip()
        self.backend_device_headers = dict(device_headers or {}) if isinstance(device_headers, dict) else {}
        if app_version:
            self.backend_app_version = str(app_version or "").strip()

    def _build_backend_headers(self):
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"ValorDesktop/{self.backend_app_version or '0.1.0-alpha'}",
        }
        if not self.backend_session_key:
            raise RuntimeError("driver access key missing for text proxy")
        headers["X-Valor-Session-Key"] = self.backend_session_key
        headers["X-Valor-App-Version"] = self.backend_app_version or "0.1.0-alpha"
        for key, value in (self.backend_device_headers or {}).items():
            if value not in [None, ""]:
                headers[str(key)] = str(value)
        return headers

    def _query_backend_text_proxy(self, messages, *, max_tokens, film_room_state=False):
        if not self.text_proxy_url:
            raise RuntimeError("text proxy URL missing")

        payload = {
            "messages": messages,
            "model": self.text_model,
            "temperature": self.temperature,
            "max_tokens": int(max_tokens),
            "film_room_state": bool(film_room_state),
        }

        headers = self._build_backend_headers()

        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.text_proxy_url, data=body, headers=headers, method="POST")

        with urllib.request.urlopen(req, timeout=self.text_proxy_timeout_sec) as resp:
            raw = resp.read().decode("utf-8", errors="replace")

        parsed = json.loads(raw)
        if not isinstance(parsed, dict) or not parsed.get("ok", False):
            raise RuntimeError(parsed.get("error", "text proxy rejected request") if isinstance(parsed, dict) else "text proxy rejected request")

        content = parsed.get("content")
        if not content and isinstance(parsed.get("response"), dict):
            content = parsed["response"].get("content") or parsed["response"].get("spoken_response")
        if not content and parsed.get("spoken_response"):
            content = json.dumps({"spoken_response": parsed.get("spoken_response")})
        if not content:
            raise RuntimeError("text proxy response missing content")

        return str(content)

    # ---------- Phrase helpers ----------
    def pick_phrase(self, bank_key, tone="practice"):
        if bank_key not in self.phrase_banks:
            return ""
        bank = self.phrase_banks[bank_key]
        choices = bank.get(tone, []) if isinstance(bank, dict) else bank
        if not choices:
            return ""
        last = self.last_phrase_memory.get(bank_key)
        filtered = [c for c in choices if c != last] or choices
        chosen = self.radio_rng.choice(filtered)
        self.last_phrase_memory[bank_key] = chosen
        return chosen

    def build_pre_race_line(self, tone="race"):
        return f"{self._maybe_address()}{self.pick_phrase('pre_race_formation', tone)}".strip()

    def build_grid_ready_line(self, tone="race"):
        return f"{self._maybe_address()}{self.pick_phrase('grid_ready', tone)}".strip()

    def build_motivation_line(self, tone="race"):
        return f"{self._maybe_address()}{self.pick_phrase('motivation', tone)}".strip()

    def build_attack_hint(self):
        return self.pick_phrase("attack_hint", "race")

    def build_defend_hint(self):
        return self.pick_phrase("defend_hint", "race")

    def capitalize_first(self, text):
        if not text:
            return ""
        text_str = str(text)
        return text_str[0].upper() + text_str[1:]

    def format_engineer_target_time(self, time_str):
        """Speak target lap times like a human race engineer.

        Examples:
        - 1:31.200 -> one minute thirty one seconds and two tenths
        - 1:31.210 -> one minute thirty one seconds point two one
        - 59.717 -> fifty nine seconds point seven one seven
        """
        if not time_str or time_str == "Unavailable":
            return "Unavailable"
        return clean_spoken_time_text(lap_time_to_speech(time_str, fallback=str(time_str)))

    def format_turn_loss_call(self, time_loss_seconds):
        if time_loss_seconds is None:
            return "unknown"
        return delta_to_speech(time_loss_seconds)

    def format_time_readout(self, value, decimals=3):
        """PTT-facing lap/pace readout, not UI display text."""
        if value in [None, "", "--", "Unknown", "Unavailable"]:
            return "--"
        return normalize_time_text_for_speech(lap_time_to_speech(value, fallback=str(value)))

    def format_time_display(self, value, decimals=3):
        """UI/log display version kept separate from spoken readouts."""
        return lap_time_to_display(value, decimals=decimals, fallback="--")

    def build_progress_line(self, report, tone="practice"):
        """Compact previous-target progress for lap summary radio.

        Race pace needs this to be short. The analyzer can return detailed
        engineering text, but the spoken report should simply tell the driver
        whether the last target was fixed, improved, maintained, or missed.
        """
        if not report:
            return ""
        text = str(report or "").strip()
        if not text:
            return ""

        # Pull the turn name from common analyzer wording: "Passed Turn 5..."
        m = re.search(r"\b(Passed|Improved|Maintained|Failed)\s+([^\.]+)", text, re.IGNORECASE)
        status = None
        turn = None
        if m:
            status = m.group(1).lower()
            turn = re.sub(r"\s+", " ", m.group(2)).strip()

        if "comparison was thin" in text.lower() or "need another pass" in text.lower():
            return "Need another look at the target."

        if status == "passed":
            return f"Nice. {turn} matched." if turn else "Nice. Target matched."
        if status == "improved":
            return f"Better. {turn} improved." if turn else "Better. Target improved."
        if status == "maintained":
            return f"Same issue at {turn}." if turn else "Same issue at the target."
        if status == "failed":
            return f"Missed {turn}." if turn else "Missed the target."

        # Last-resort cleanup: remove detailed delta sentences and cap length.
        text = re.sub(r"\s+(Shaved|Lost)\s+[0-9.]+s\s+there\.?", "", text, flags=re.IGNORECASE).strip()
        parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text) if p.strip()]
        out = parts[0] if parts else text
        if len(out) > 70:
            out = out[:67].rstrip() + "..."
        return out

    def build_comparison_arming_line(self, tone="practice", lap_num=None, out_lap=False):
        tone = str(tone or "practice")
        if out_lap:
            lines = [
                "I'm live now. Reading the out lap and getting the first comparison ready.",
                "Telemetry is up. I'm building the opening reference now.",
                "I'm already on the run. Closing the first clean comparison now.",
            ]
        else:
            lines = list((self.phrase_banks.get("comparison_incomplete") or {}).get(tone, []))
            if not lines:
                lines = [
                    "I'm live now. Reading the first full comparison.",
                    "Telemetry is up. I'm locking the first coaching target now.",
                    "I've got the car live. Closing the first clean comparison now.",
                ]
            if lap_num is not None:
                try:
                    lap_num = int(lap_num)
                except Exception:
                    lap_num = None
            if lap_num is not None and lap_num >= 2:
                lines = [
                    "I'm still live on the run. Tightening the first honest coaching target now.",
                    "I've got the inputs. One more clean comparison and I'll call the first real job.",
                    "Telemetry is stable. I'm finalizing the first coaching target now.",
                ]
        return self.radio_rng.choice(lines)

    # ---------- Intent filtering ----------
    def _normalize_query_text(self, text):
        return re.sub(r"[^\w\s:.-]", "", str(text).lower()).strip()

    def _build_offtopic_refusal(self):
        refusals = [
            "I did not catch a racing question there. Ask me about the car, the lap, a turn, traffic, fuel, weather, replay, or the session.",
            "I’m staying on the radio work. Give me a race question: pace, opponent, turn, baseline, strategy, weather, or replay.",
            "That does not sound session-related yet. Try it like: what matters right now, where am I losing, where is he slower, or can we make it on fuel.",
            "Keep it on the run and I’ve got you. Track advice, turn help, opponent pace, traffic, replay, weather, and fuel all work.",
            "I need a racing anchor. Ask about the track, the car, the opponent, the lap, strategy, or Film Room.",
        ]
        return self.radio_rng.choice(refusals)

    def _build_film_room_refusal(self):
        refusals = [
            "Keep it on the replay. Ask about this frame, the turn, the lap, baseline comparison, an incident, the debrief, the summary, or a replay command.",
            "Film Room stays on the replay. Ask what happened here, compare it to baseline, jump to a lap or turn, pull the summary, or run the debrief.",
            "Stay with the review. I can help with the current frame, a turn, a lap, an incident, baseline comparison, replay controls, or the session summary.",
            "Keep Film Room focused on the replay. Ask about this moment, a specific turn or lap, the baseline comparison, an incident, or the race debrief.",
        ]
        return self.radio_rng.choice(refusals)

    def _contains_any_phrase(self, text, phrases):
        lowered = str(text or "").lower()
        return any(p in lowered for p in phrases)

    def _has_explicit_turn_reference(self, text):
        return bool(re.search(r"(?:turn|corner|t)\s*(\d+[a-zA-Z]?)", str(text or "").lower()))

    def _track_phrase_hits(self, norm_text):
        phrases = [
            "how should i take", "how do i take", "how should i drive", "how do i drive",
            "walk me through", "talk me through", "take me through", "take me around", "run me through", "coach me through", "tell me about",
            "what should i do in", "what should i do through", "what am i doing wrong in",
            "what did i do wrong in", "why am i slow in", "why am i losing in",
            "where am i losing", "what part of the track", "what turns am i weak in",
            "what corners am i weak in", "where should i focus", "how do i attack this track",
            "how should i attack this track", "how do i drive this track", "what should i focus on around the track",
            "through the first sector", "through the second sector", "through the third sector",
            "through the hairpin", "through the chicane", "through the esses", "through the kink",
            "brake marker", "turn in", "trail brake", "minimum speed", "apex speed", "exit speed",
            "back to power", "free up the steering", "unwind the wheel", "rotation", "curb", "kerb",
        ]
        return sum(1 for p in phrases if p in norm_text)

    def _looks_like_track_question(self, norm_text, words):
        track_words = {
            "track", "turn", "corner", "sector", "entry", "apex", "exit", "line", "brake", "braking",
            "throttle", "rotate", "rotation", "gear", "curb", "kerb", "trail", "marker", "minimum",
            "speed", "hairpin", "chicane", "esses", "kink", "straight", "curbing", "reference", "references",
            "balance", "understeer", "oversteer", "camber", "bump", "bumps", "surface", "grip", "section",
            "through", "attack", "drive", "flow", "commit", "unwind", "steering", "wheel",
        }
        if self._has_explicit_turn_reference(norm_text):
            return True
        if self._is_track_walk_request(norm_text):
            return True
        if self._track_phrase_hits(norm_text) > 0:
            return True
        hit_count = sum(1 for w in words if w in track_words)
        return hit_count >= 2

    def _is_track_walk_request(self, norm_text):
        phrases = [
            "walk me around the lap", "walk me through the lap", "walk me through the track",
            "take me through the lap", "take me around the lap", "take me through this lap",
            "take me through this track", "take me through the track", "talk me through the lap",
            "talk me around the lap", "talk me through this lap", "talk me through this track",
            "run me through the lap", "run me around the lap", "guide me around the lap",
            "guide me through the lap", "guide me through this track", "teach me the lap",
            "teach me this track", "full rundown of the lap", "full rundown of the track",
            "track walk", "track guide", "lap guide", "full track guide", "full lap guide",
            "how do i attack this track", "how should i attack this track", "how should i drive this track",
            "track rundown", "lap rundown", "learn this track", "learn the track", "learn the lap",
        ]
        return self._contains_any_phrase(norm_text, phrases)

    def classify_intent(self, text, has_context=True):
        norm_text = self._normalize_query_text(text)
        words = set(norm_text.split())

        high_value_phrases = [
            "talk to me", "what do you see", "what matters right now", "what's the job", "whats the job",
            "give me the race picture", "give me the picture", "what should i know", "what am i missing",
            "what is hurting us", "what's hurting us", "what is saving us", "what's saving us",
            "where is he slow", "where is he slower", "where is he weak", "where is he faster", "where is he quicker",
            "where is he strong", "where am i faster", "where am i better", "where do i defend", "where should i defend",
            "where can i attack", "where should i attack", "where can i pressure", "compare me to",
            "how fast is", "what pace", "what lap time", "what is p1 running", "what's p1 running",
            "set auto ffb", "auto force feedback", "show black box", "show relative", "show standings",
            "show fuel", "show tires", "show tire info", "show in car adjustments", "show in-car adjustments",
            "guided debrief", "story of the race", "debrief the race", "race debrief", "race summary", "session summary", "summarize the race", "summarize the session",
            "what did i do wrong here", "what did i do wrong right here", "compare this to baseline", "what should i do here", "how should i take this", "what do i do here",
            "show my best lap", "jump to best lap", "best lap", "show lap", "jump to lap", "go to lap", "previous lap", "next lap", "go to the start of lap",
            "go to turn", "jump to turn", "show turn", "show me turn", "show this turn", "show that turn",
            "show that incident", "show the incident", "last incident", "last overtake",
            "pause replay", "play replay", "resume replay",
            "fuel prediction", "make it to the end", "will i catch", "catch him by the end", "catch them by the end", "catch by the end", "will he catch me", "will they catch me", "will the car behind catch me", "will i get caught", "before the end", "by the end of the race", "who is in front", "who is ahead", "who is behind",
            "walk me around the lap", "walk me through the lap", "take me through the lap", "talk me through the lap",
            "take me through this lap", "take me through this track", "guide me around the lap", "guide me through the lap",
            "track walk", "track guide", "lap guide", "full track guide", "run me through the lap", "learn this track",
            "what's the strategy", "what is the strategy", "what's the plan", "what is the plan", "race plan", "stint plan",
            "pit window", "box this lap", "do we need to pit", "do i need to save fuel", "fuel margin", "can i push",
            "attack or bank it", "bank the result", "protect the result", "risk mode", "what changed", "caution plan",
            "restart plan", "late race plan", "closing plan", "bring it home", "push or save",
            "motivate me", "hype me up", "calm me down", "good luck", "replay", "film room", "back to live",
        ]
        if self._contains_any_phrase(norm_text, high_value_phrases):
            return {"allowed": True, "category": "session_control", "reason": "High-value session intent", "response_override": None}

        # Human racecraft/opponent questions often sound loose: “where is he slower”,
        # “where is Carlos weak”, “what pace is P1 running”. Let them through as
        # racing intent, then the deterministic opponent route can answer or explain
        # what data is missing.
        if re.search(r"\b(where|what|how|compare|can|will|is|are)\b.*\b(slow|slower|weak|weaker|faster|quicker|strong|stronger|better|beating|killing|pace|lap time|running|defend|attack|pressure|catch)\b", norm_text):
            return {"allowed": True, "category": "traffic", "reason": "Opponent/racecraft intent", "response_override": None}
        if re.search(r"\b(p\s*\d+|leader|car ahead|car behind|guy ahead|guy behind|ahead|behind)\b.*\b(pace|lap time|faster|quicker|slow|slower|weak|strong|defend|attack|pressure|catch|running)\b", norm_text):
            return {"allowed": True, "category": "traffic", "reason": "Opponent target intent", "response_override": None}
        if re.search(r"\b(how fast|what pace|what lap time|what is .* running|what's .* running)\b", norm_text):
            return {"allowed": True, "category": "traffic", "reason": "Opponent pace intent", "response_override": None}

        off_topic_phrases = [
            "taylor swift", "pizza", "movie", "recipe", "celebrity", "birthday", "trivia", "history", "politics",
            "tv show", "shopping", "actor", "actress", "music", "song", "album", "election", "basketball",
            "capital", "netflix", "wwii", "restaurant", "world war", "stock market", "bitcoin", "crypto",
            "news headline", "president", "prime minister", "war", "earthquake", "oscars", "grammys",
        ]
        racing_words = {
            "turn", "lap", "pit", "fuel", "gas", "tire", "tyre", "strategy", "track", "corner", "entry",
            "mid", "exit", "apex", "race", "qual", "practice", "overtake", "defend", "traffic", "draft",
            "tow", "steer", "wheel", "pedal", "session", "position", "gap", "ahead", "behind", "car",
            "setup", "run", "marks", "line", "push", "box", "stint", "green", "checkered", "grid",
            "formation", "weather", "rain", "forecast", "front", "back", "brake", "throttle", "speed",
            "gear", "pace", "target", "time", "replay", "film", "debrief", "leader", "baseline",
            "compare", "incident", "focus", "coach", "coaching", "hairpin", "chicane", "esses", "kink",
            "curb", "kerb", "rotate", "rotation", "trail", "marker", "understeer", "oversteer", "grip",
            "sector", "trackmap", "telemetry", "engineer", "crew", "chief", "cornering", "flow", "catch", "catching", "caught", "closing",
            "faster", "quicker", "slower", "slow", "weak", "weaker", "strong", "stronger", "better", "beating", "running", "threat", "opponent",
        }
        mental_words = {
            "motivate", "motivation", "settle", "calm", "focus", "confidence", "reset", "mindset",
            "pressure", "breathe", "nerves", "help", "good", "luck", "hype", "pump",
        }
        contextual_markers = {"here", "this", "that", "there", "section", "frame"}

        scores = {"racing": 0.0, "off_topic": 0.0, "mental": 0.0, "weather": 0.0, "fuel": 0.0, "traffic": 0.0, "target": 0.0}
        for phrase in off_topic_phrases:
            if phrase in norm_text:
                scores["off_topic"] += 5.0

        for w in words:
            if w in racing_words:
                scores["racing"] += 1.0
            if w in mental_words:
                scores["mental"] += 0.8
            if w in {"weather", "rain", "forecast", "wet", "dry", "humidity", "wind", "temp", "temperature"}:
                scores["weather"] += 1.0
            if w in {"fuel", "gas", "liters", "litres", "stint"}:
                scores["fuel"] += 1.0
            if w in {"ahead", "behind", "front", "position", "pass", "passed", "overtake", "defend", "traffic", "leader", "catch", "catching", "caught", "closing"}:
                scores["traffic"] += 1.0
            if w in {"target", "lap", "time", "pace", "goal"}:
                scores["target"] += 0.5

        if self._looks_like_track_question(norm_text, words):
            scores["racing"] += 4.0
        if any(p in norm_text for p in ["was that better", "how am i doing", "what do you think", "what am i doing wrong"]):
            scores["racing"] += 2.0
        if any(p in norm_text for p in ["who is in front", "whos in front", "who is ahead", "who is behind", "car in front", "car behind", "ahead of me", "behind me", "will i catch", "catch him by the end", "catch them by the end", "will he catch me", "will they catch me", "will the car behind catch me", "will i get caught", "am i catching", "is he catching me"]):
            scores["traffic"] += 3.0
            scores["racing"] += 2.0
        if any(p in norm_text for p in ["target lap", "target time", "goal lap", "what lap time"]):
            scores["target"] += 3.0
            scores["racing"] += 2.0
        if any(p in norm_text for p in ["motivate me", "hype me up", "calm me down", "good luck", "settle me down"]):
            scores["mental"] += 3.0
            scores["racing"] += 1.5
        if any(p in norm_text for p in ["fuel", "gas", "make it to the end", "finish on fuel", "need to finish", "fuel prediction"]):
            scores["fuel"] += 2.5
            scores["racing"] += 2.0
        if any(p in norm_text for p in ["weather", "rain", "will it rain", "going to rain", "track wet"]):
            scores["weather"] += 3.0
            scores["racing"] += 2.0

        if has_context:
            scores["racing"] *= 1.15
            scores["mental"] *= 1.1

        if scores["off_topic"] >= 5.0 and scores["racing"] < 1.0:
            return {"allowed": False, "category": "blocked", "reason": "High off-topic intent without racing anchor", "response_override": self._build_offtopic_refusal()}
        if self._is_track_walk_request(norm_text):
            return {"allowed": True, "category": "track_walk", "reason": "Whole-lap track-guide intent detected", "response_override": None}
        if self._looks_like_track_question(norm_text, words):
            return {"allowed": True, "category": "track_turn", "reason": "Track or turn coaching intent detected", "response_override": None}
        if any(p in norm_text for p in ["weekend engineer", "session summary", "summarize the session", "how did the session go", "what went well", "what went badly", "top three things", "action plan", "debrief me", "next steps", "how did i do this race", "how did i do this session", "how am i doing this race"]):
            return {"allowed": True, "category": "weekend_engineer", "reason": "Weekend engineer intent detected", "response_override": None}
        if any(p in norm_text for p in ["what do i usually", "what do i keep repeating", "what am i repeating", "what improved", "am i improving", "how am i trending", "next session", "next focus", "mastery", "progress here", "last race", "last practice", "last qualifying", "previous race", "previous practice", "compared to last race", "compare to last race", "worst 3", "worst three", "worst turns", "best laps", "pace window", "driver memory", "constantly doing wrong"]):
            return {"allowed": True, "category": "progression", "reason": "Progression intent detected", "response_override": None}
        if any(p in norm_text for p in ["what's the strategy", "what is the strategy", "what's the plan", "what is the plan", "race plan", "stint plan", "pit window", "box this lap", "do we need to pit", "do i need to save fuel", "fuel margin", "can i push", "push or save", "need a stop", "strategy right now", "attack or bank it", "bank the result", "protect the result", "risk mode", "what changed", "caution plan", "restart plan", "late race plan", "closing plan", "bring it home"]):
            return {"allowed": True, "category": "strategy", "reason": "Strategy intent detected", "response_override": None}
        if scores["weather"] > 0:
            return {"allowed": True, "category": "weather", "reason": "Weather intent detected", "response_override": None}
        if scores["fuel"] > 0:
            return {"allowed": True, "category": "fuel", "reason": "Fuel intent detected", "response_override": None}
        if scores["traffic"] > 0:
            return {"allowed": True, "category": "traffic", "reason": "Traffic intent detected", "response_override": None}
        if scores["target"] > 1.5:
            return {"allowed": True, "category": "target_time", "reason": "Target time intent detected", "response_override": None}
        if scores["mental"] > 0 and (has_context or scores["racing"] > 0):
            return {"allowed": True, "category": "motivation", "reason": "Motivation intent detected", "response_override": None}
        if scores["racing"] > 0:
            return {"allowed": True, "category": "racing", "reason": "Racing intent detected", "response_override": None}
        if has_context and (words & contextual_markers):
            return {"allowed": True, "category": "track_turn", "reason": "Contextual track reference detected", "response_override": None}
        return {"allowed": False, "category": "blocked", "reason": "No recognizable racing intent", "response_override": self._build_offtopic_refusal()}


    def classify_film_room_intent(self, text, has_packet=False):
        norm_text = self._normalize_query_text(text)
        words = set(norm_text.split())

        replay_control_phrases = [
            "guided debrief", "story of the race", "debrief the race", "race debrief",
            "race summary", "session summary", "summarize the race", "summarize the session",
            "show my best lap", "jump to best lap", "go to best lap", "show best lap",
            "show lap", "jump to lap", "go to lap", "previous lap", "next lap", "start of lap",
            "go to turn", "jump to turn", "show turn", "show me turn", "show this turn", "show that turn",
            "show that incident", "show the incident", "last incident", "show my last incident",
            "pause replay", "play replay", "resume replay", "next incident", "previous incident",
            "back to live", "leave film room",
        ]
        if self._contains_any_phrase(norm_text, replay_control_phrases):
            return {"allowed": True, "category": "film_room_control", "reason": "Replay control intent", "response_override": None}

        frame_phrases = [
            "what did i do wrong here", "what did i do wrong right here", "what am i doing wrong right here",
            "why am i slow right here", "whats wrong right here", "what's wrong right here",
            "compare this to baseline", "compare that to baseline", "compare it to baseline",
            "what should i do here", "how should i take this", "what do i do here",
            "what lap is this", "which lap is this", "what lap am i on",
            "what turn is this", "which turn is this", "what corner is this",
            "what camera is this", "which camera is this",
            "is this the same mistake", "what do i keep doing here", "what do i keep repeating here",
            "compare my best and worst", "best vs worst", "show me my bad exits", "show me repeated bad exits",
            "take me through this", "talk me through this", "walk me through this", "talk me through what happened here",
            "take me through what happened here", "what happened here", "where am i losing time here", "where do i lose time here",
            "what phase is wrong here", "what should i change here", "how do i fix this", "what is the fix here",
        ]
        if self._contains_any_phrase(norm_text, frame_phrases):
            return {"allowed": True, "category": "film_room_frame", "reason": "Current replay frame intent", "response_override": None}

        replay_words = {
            "film", "room", "replay", "frame", "pause", "paused", "moment", "section", "camera",
            "baseline", "compare", "incident", "debrief", "summary", "lap", "turn", "corner", "entry",
            "mid", "exit", "apex", "brake", "throttle", "steering", "gear", "speed", "minimum",
            "telemetry", "trace", "traces", "mistake", "mistakes", "why", "slow", "where", "losing",
            "line", "rotation", "trail", "marker", "focus", "review", "analysis", "analyze", "fix",
            "phase", "repeating", "same", "best", "worst", "walk", "talk", "take", "through", "happened",
        }
        contextual_markers = {"here", "this", "that", "there", "section", "frame", "moment"}

        replay_score = 0.0
        for w in words:
            if w in replay_words:
                replay_score += 1.0
        if self._has_explicit_turn_reference(norm_text):
            replay_score += 3.0
        if self._looks_like_track_question(norm_text, words):
            replay_score += 2.5
        if words & contextual_markers:
            replay_score += 1.5
        if any(p in norm_text for p in [
            "best lap", "worst turn", "biggest mistakes", "most lost turn", "best and worst",
            "best vs worst", "same mistake", "repeating here", "bad exits", "what happened here",
            "where am i losing time here", "where do i lose time here", "what phase is wrong",
            "what should i change here", "how do i fix this", "take me through", "talk me through",
            "walk me through"
        ]):
            replay_score += 2.0
        if has_packet:
            replay_score += 0.75

        off_topic_phrases = [
            "taylor swift", "pizza", "movie", "recipe", "celebrity", "birthday", "trivia", "history", "politics",
            "tv show", "shopping", "actor", "actress", "music", "song", "album", "election", "basketball",
            "capital", "netflix", "wwii", "restaurant", "world war", "stock market", "bitcoin", "crypto",
            "news headline", "president", "prime minister", "war", "earthquake", "oscars", "grammys",
        ]
        off_topic_score = 0.0
        for phrase in off_topic_phrases:
            if phrase in norm_text:
                off_topic_score += 5.0

        if off_topic_score >= 5.0 and replay_score < 1.0:
            return {"allowed": False, "category": "blocked", "reason": "High off-topic intent in film room", "response_override": self._build_film_room_refusal()}
        if replay_score >= 1.5:
            return {"allowed": True, "category": "film_room", "reason": "Film room replay intent", "response_override": None}
        return {"allowed": False, "category": "blocked", "reason": "No replay or film-room intent", "response_override": self._build_film_room_refusal()}


    def extract_direct_action(self, text):
        norm_text = self._normalize_query_text(text)

        if any(p in norm_text for p in ["set auto ffb", "auto ffb", "set auto force feedback", "auto force feedback"]):
            return {"type": "auto_ffb"}

        box_phrases = {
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
            "radio": "radio",
            "weather": "weather",
        }
        for phrase, box in box_phrases.items():
            if phrase in norm_text and ("show" in norm_text or "black box" in norm_text):
                return {"type": "black_box", "box": box}
        if "next black box" in norm_text:
            return {"type": "black_box_cycle", "direction": "next"}
        if "previous black box" in norm_text or "last black box" in norm_text:
            return {"type": "black_box_cycle", "direction": "previous"}

        if any(p in norm_text for p in ["run the guided debrief", "guided debrief", "story of the race", "debrief the race", "race debrief"]):
            return {"type": "guided_debrief"}

        # Film Room replay navigation: lap and turn examples first, before summary-style intents.
        turn_on_lap_match = re.search(
            r'(?:show(?:\s+me)?|go\s+to|jump\s+to|take\s+me\s+to|pull\s+up)\s+(?:turn|corner|t)\s*(\d+[a-zA-Z]?)\s+(?:on|in|from)\s+lap\s+(\d+)',
            norm_text,
        )
        if not turn_on_lap_match:
            turn_on_lap_match = re.search(
                r'(?:show(?:\s+me)?|go\s+to|jump\s+to|take\s+me\s+to|pull\s+up)\s+lap\s+(\d+)\s+(?:turn|corner|t)\s*(\d+[a-zA-Z]?)',
                norm_text,
            )
            if turn_on_lap_match:
                return {"type": "show_turn_on_lap", "lap": int(turn_on_lap_match.group(1)), "turn_query": f"turn {turn_on_lap_match.group(2)}"}
        if turn_on_lap_match:
            return {"type": "show_turn_on_lap", "turn_query": f"turn {turn_on_lap_match.group(1)}", "lap": int(turn_on_lap_match.group(2))}

        if any(p in norm_text for p in ["show my best lap", "jump to best lap", "go to best lap", "show best lap"]):
            return {"type": "best_lap_replay"}
        if any(p in norm_text for p in ["show my worst lap", "jump to worst lap", "go to worst lap", "show worst lap"]):
            return {"type": "worst_lap_replay"}

        best_worst_turn_match = re.search(
            r'(?:show(?:\s+me)?|go\s+to|jump\s+to|take\s+me\s+to|pull\s+up)\s+(?:my\s+)?(best|worst)\s+(?:(?:turn|corner|t)\s*(\d+[a-zA-Z]?))?',
            norm_text,
        )
        if best_worst_turn_match and "lap" not in norm_text:
            mode = best_worst_turn_match.group(1)
            turn_num = best_worst_turn_match.group(2)
            return {"type": f"{mode}_turn_replay", "turn_query": f"turn {turn_num}" if turn_num else None}

        if any(p in norm_text for p in [
            "show my mistakes", "biggest mistakes",
            "race summary", "session summary", "summarize the race", "summarize the session", "give me the race summary"
        ]):
            return {"type": "film_room_summary"}

        if any(p in norm_text for p in ["back to live", "go back to live", "return to live", "leave film room"]):
            return {"type": "ui_mode", "mode": "live"}

        start_lap_match = re.search(r'(?:go\s+to|jump\s+to|take\s+me\s+to|show(?:\s+me)?|pull\s+up)\s+the\s+start\s+of\s+lap\s+(\d+)', norm_text)
        if start_lap_match:
            return {"type": "show_specific_lap", "lap": int(start_lap_match.group(1)), "anchor": "start"}

        lap_match = re.search(r'(?:show(?:\s+me)?|go\s+to|jump\s+to|take\s+me\s+to|pull\s+up)\s+lap\s+(\d+)', norm_text)
        if not lap_match:
            lap_match = re.search(r'^lap\s+(\d+)$', norm_text)
        if lap_match:
            return {"type": "show_specific_lap", "lap": int(lap_match.group(1))}

        turn_ref_match = re.search(r'(?:turn|corner|t)\s*(\d+[a-zA-Z]?)', norm_text)
        turn_query = f"turn {turn_ref_match.group(1)}" if turn_ref_match else None

        if turn_query and (("compare" in norm_text or "comparison" in norm_text or "versus" in norm_text or "vs" in norm_text) and "baseline" in norm_text):
            return {"type": "compare_turn_to_baseline", "turn_query": turn_query}

        howto_phrases = [
            "how should i take", "how do i take", "how should i drive", "how do i drive",
            "walk me through", "talk me through", "coach me through", "what should i do",
            "help with", "advice for", "advice on", "run me through",
        ]
        if turn_query and self._contains_any_phrase(norm_text, howto_phrases):
            return {"type": "film_room_turn_howto", "turn_query": turn_query}

        analysis_words = [
            "what did i do wrong", "what am i doing wrong", "why am i slow", "advice", "help with",
            "what should i do", "tell me about", "coach me", "how do i fix", "why am i losing",
            "where am i losing", "what is wrong", "talk me through",
        ]
        if turn_query and self._contains_any_phrase(norm_text, analysis_words):
            return {"type": "jump_to_turn_analysis", "turn_query": turn_query}

        turn_match = re.search(r'(?:show(?:\s+me)?|go\s+to|jump\s+to|take\s+me\s+to|pull\s+up|rewind\s+to)\s+(?:turn|corner|t)\s*(\d+[a-zA-Z]?)', norm_text)
        if turn_match:
            return {"type": "jump_to_turn", "turn_query": f"turn {turn_match.group(1)}"}

        if any(p in norm_text for p in ["show that overtake", "show the overtake", "go to my last overtake", "show my last overtake"]):
            return {"type": "replay_event", "event_kind": "overtake"}
        if any(p in norm_text for p in ["show that incident", "show the incident", "go to my last incident", "show my last incident"]):
            return {"type": "replay_event", "event_kind": "incident"}

        if any(p in norm_text for p in ["what did i do wrong right here", "what am i doing wrong right here", "why am i slow right here", "what's wrong right here", "what did i do wrong here", "what did i do wrong on this turn", "what did i do wrong on this corner", "compare this to baseline"]):
            return {"type": "pause_analysis"}

        if "pause replay" in norm_text or ("pause" in norm_text and "replay" in norm_text):
            return {"type": "replay_control", "action": "pause"}
        if "play replay" in norm_text or "resume replay" in norm_text:
            return {"type": "replay_control", "action": "play"}
        if "next incident" in norm_text:
            return {"type": "replay_control", "action": "next_incident"}
        if "previous incident" in norm_text or "last incident" in norm_text:
            return {"type": "replay_control", "action": "prev_incident"}
        if "next lap" in norm_text:
            return {"type": "replay_control", "action": "next_lap"}
        if "previous lap" in norm_text:
            return {"type": "replay_control", "action": "prev_lap"}
        return None

    def _build_turn_aliases(self, turn_name):
        n = turn_name.lower().strip()
        aliases = {n, n.replace(" ", "")}
        m = re.fullmatch(r"turn\s*(\d+[a-z]?)", n)
        if m:
            aliases.add(f"turn {m.group(1)}")
            aliases.add(f"t{m.group(1)}")
        m2 = re.fullmatch(r"t\s*(\d+[a-z]?)", n)
        if m2:
            aliases.add(f"turn {m2.group(1)}")
            aliases.add(f"t{m2.group(1)}")
        return aliases

    def _find_turn_in_query(self, text, last_turn_analysis, school_focus):
        t_lower = text.lower()
        all_turns = list((last_turn_analysis or {}).items())

        number_words = {
            "zero": 0, "one": 1, "won": 1, "two": 2, "to": 2, "too": 2,
            "three": 3, "tree": 3, "free": 3, "four": 4, "for": 4, "fore": 4,
            "five": 5, "six": 6, "sex": 6, "seven": 7, "eight": 8, "ate": 8,
            "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
            "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
            "eighteen": 18, "nineteen": 19, "twenty": 20,
        }
        words_by_num = {v: k for k, v in number_words.items() if k not in {"won", "to", "too", "tree", "free", "for", "fore", "sex", "ate"}}
        number_alt = r"(\d{1,2}|zero|one|won|two|to|too|three|tree|free|four|for|fore|five|six|sex|seven|eight|ate|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)"

        m = re.search(rf"\b(?:turn|corner|t)\s*{number_alt}\b", t_lower)
        explicit_turn = None
        explicit_num = None
        query_aliases = set()

        if m:
            token = str(m.group(1)).lower()
            try:
                explicit_num = int(token) if token.isdigit() else number_words.get(token)
            except Exception:
                explicit_num = None
            if explicit_num is not None:
                word = words_by_num.get(explicit_num)
                explicit_turn = f"turn {explicit_num}"
                query_aliases = {
                    f"turn {explicit_num}", f"turn{explicit_num}", f"t{explicit_num}",
                    f"corner {explicit_num}", f"corner{explicit_num}", str(explicit_num),
                }
                if word:
                    query_aliases.update({f"turn {word}", f"turn{word}", f"t{word}", f"corner {word}", f"corner{word}"})

        if explicit_turn:
            compact_query_aliases = {re.sub(r"[^a-z0-9]+", "", a.lower()) for a in query_aliases}
            for name, data in all_turns:
                aliases = self._build_turn_aliases(name)
                compact_aliases = {re.sub(r"[^a-z0-9]+", "", a.lower()) for a in aliases}
                if compact_query_aliases.intersection(compact_aliases):
                    return name, data
                m_name = re.search(r"\b(?:turn|corner|t)\s*(\d{1,2})\b", str(name or "").lower())
                if m_name:
                    try:
                        if int(m_name.group(1)) == int(explicit_num):
                            return name, data
                    except Exception:
                        pass
            if school_focus:
                sf_name = school_focus.get("turn_name", school_focus.get("corner"))
                if sf_name:
                    aliases = self._build_turn_aliases(sf_name)
                    compact_aliases = {re.sub(r"[^a-z0-9]+", "", a.lower()) for a in aliases}
                    if compact_query_aliases.intersection(compact_aliases):
                        return sf_name, (last_turn_analysis or {}).get(sf_name, school_focus)
            # Critical routing guard: if the driver explicitly asked for a
            # different turn and we cannot find that turn, do NOT fall back to
            # the active coaching target. Let the caller say that packet is not
            # ready instead of answering the wrong corner.
            return None, None

        for name, data in all_turns:
            for alias in self._build_turn_aliases(name):
                if re.search(rf"\b{re.escape(alias)}\b", t_lower):
                    return name, data

        if school_focus:
            name = school_focus.get("turn_name", school_focus.get("corner"))
            if name:
                return name, (last_turn_analysis or {}).get(name, school_focus)

        return None, None

    def _safe_diff(self, a, b):
        return float(a) - float(b) if a is not None and b is not None else None

    def _normalize_packet_key(self, key):
        return re.sub(r"[^a-z0-9]+", "", str(key).lower())

    def _parse_packet_obj(self, packet):
        if packet is None:
            return {}

        if isinstance(packet, dict):
            return packet

        if isinstance(packet, (list, tuple)):
            return {"items": list(packet)}

        text = str(packet).strip()
        if not text or text in {"None", "null", "{}", "[]"}:
            return {}

        def _coerce_value(raw):
            if raw is None:
                return None

            val = str(raw).strip().strip(",")

            if len(val) >= 2 and (
                (val[0] == '"' and val[-1] == '"') or
                (val[0] == "'" and val[-1] == "'")
            ):
                val = val[1:-1].strip()

            low = val.lower()
            if low in {"none", "null", "unknown", "unavailable"}:
                return None
            if low == "true":
                return True
            if low == "false":
                return False

            try:
                if re.fullmatch(r"[-+]?\d+", val):
                    return int(val)
                if re.fullmatch(r"[-+]?\d*\.\d+", val):
                    return float(val)
            except Exception:
                pass

            return val

        for candidate in [text, re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()]:
            if not candidate:
                continue
            try:
                obj = json.loads(candidate)
                if isinstance(obj, dict):
                    return obj
                if isinstance(obj, list):
                    return {"items": obj}
            except Exception:
                pass

        parsed = {}
        lines = re.split(r"[\r\n|]+", text)
        for line in lines:
            line = line.strip().strip(",")
            if not line or ":" not in line:
                continue

            key, value = line.split(":", 1)
            key = key.strip().strip('"').strip("'")
            value = value.strip()
            if not key:
                continue

            parsed[key] = _coerce_value(value)

        return parsed

    def _packet_get(self, packet_obj, *keys, default="Unknown"):
        if packet_obj in [None, "", {}]:
            return default

        wanted = [self._normalize_packet_key(k) for k in keys if k]
        if not wanted:
            return default

        missing = object()

        def _search(obj):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    nk = self._normalize_packet_key(k)
                    if nk in wanted:
                        if v not in [None, "", "Unknown", "Unavailable", "None"]:
                            return v

                for v in obj.values():
                    found = _search(v)
                    if found is not missing:
                        return found

            elif isinstance(obj, (list, tuple)):
                for item in obj:
                    found = _search(item)
                    if found is not missing:
                        return found

            return missing

        found = _search(packet_obj)
        return default if found is missing else found


    # ---------- Turn-coaching polish helpers ----------
    def _safe_num(self, value, default=None):
        try:
            if value in [None, "", "--", "Unknown", "Unavailable", "None"]:
                return default
            return float(value)
        except Exception:
            return default

    def _fmt_pct_compact(self, value):
        v = self._safe_num(value, None)
        return "--" if v is None else f"{int(round(v))}%"

    def _fmt_mph_compact(self, value):
        v = self._safe_num(value, None)
        return "--" if v is None else f"{int(round(v))} mph"

    def _fmt_gear_compact(self, value):
        v = self._safe_num(value, None)
        if v is None or v <= 0:
            return "gear unknown"
        n = int(round(v))
        suffix = "th"
        if n % 100 not in (11, 12, 13):
            suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
        return f"{n}{suffix} gear"

    def _phase_word(self, phase, *, early=0.36, late=0.66):
        p = self._safe_num(phase, None)
        if p is None:
            return "controlled"
        if p <= early:
            return "fast"
        if p >= late:
            return "slow"
        return "medium"

    def _baseline_trail_style(self, data):
        peak = self._safe_num(data.get("baseline_max_brake_pct"), 0.0) or 0.0
        if peak <= 4.0:
            return "no trail"
        rel = self._safe_num(data.get("baseline_brake_release_phase"), None)
        if rel is not None:
            if rel <= 0.38:
                return "fast trail"
            if rel >= 0.64:
                return "slow trail"
            return "medium trail"
        return "controlled trail"

    def _driver_trail_read(self, data):
        state = str(data.get("trail_brake_state") or "").strip().lower()
        release = str(data.get("brake_release_state") or "").strip().lower()
        if "correct" in state or "good" in release:
            return "trailed right"
        if "not enough" in state or "too early" in state or "early" in release:
            return "trailed too fast"
        if "too long" in state or "holding" in state or "late" in release:
            return "trailed too slow"
        return "trail was unclear"

    def _baseline_throttle_style(self, data):
        base_prof = data.get("baseline_profile") or {}
        min_thr = self._safe_num(base_prof.get("min_throttle_pct"), None)
        peak_brake = self._safe_num(data.get("baseline_max_brake_pct"), 0.0) or 0.0
        if min_thr is not None and min_thr >= 92.0 and peak_brake <= 4.0:
            return "stay full throttle"
        pickup = self._safe_num(data.get("baseline_throttle_phase"), None)
        full = self._safe_num(data.get("baseline_full_throttle_phase"), None)
        if pickup is None and full is None:
            return "clean throttle out"
        ref = full if full is not None else pickup
        style = self._phase_word(ref, early=0.62, late=0.84)
        return f"{style} throttle out"

    def _driver_throttle_read(self, data):
        d = self._safe_num(data.get("driver_throttle_phase"), None)
        b = self._safe_num(data.get("baseline_throttle_phase"), None)
        df = self._safe_num(data.get("driver_full_throttle_phase"), None)
        bf = self._safe_num(data.get("baseline_full_throttle_phase"), None)
        if d is None or b is None:
            return "throttle timing unclear"
        diff = d - b
        full_diff = (df - bf) if df is not None and bf is not None else diff
        if diff > 0.05 or full_diff > 0.06:
            return "throttled out too slow"
        if diff < -0.05 or full_diff < -0.06:
            return "throttled out too fast"
        return "throttled out on target"

    def _main_fix_text(self, data):
        if not data:
            return "match the baseline timing"

        b_brake = self._safe_num(data.get("baseline_max_brake_pct"), None)
        d_brake = self._safe_num(data.get("driver_max_brake_pct"), None)
        if b_brake is not None and d_brake is not None:
            diff = d_brake - b_brake
            if diff >= 10.0:
                return "take peak brake out and stop over-slowing entry"
            if diff <= -10.0:
                return "add the missing peak brake before you release"

        trail = self._driver_trail_read(data)
        if b_brake is not None and b_brake > 4.0:
            if "too fast" in trail:
                return "trail the brake longer into the corner"
            if "too slow" in trail:
                return "release the brake sooner so the car can rotate"

        d_thr = self._safe_num(data.get("driver_throttle_phase"), None)
        b_thr = self._safe_num(data.get("baseline_throttle_phase"), None)
        d_full = self._safe_num(data.get("driver_full_throttle_phase"), None)
        b_full = self._safe_num(data.get("baseline_full_throttle_phase"), None)
        if d_thr is not None and b_thr is not None:
            diff = d_thr - b_thr
            full_diff = (d_full - b_full) if d_full is not None and b_full is not None else diff
            if diff > 0.05 or full_diff > 0.06:
                return "restart throttle sooner once the car is pointed"
            if diff < -0.05 or full_diff < -0.06:
                return "wait for rotation before adding throttle"

        b_gear = self._safe_num(data.get("recommended_gear"), None)
        d_gear = self._safe_num(data.get("driver_gear"), None)
        if b_gear not in [None, 0] and d_gear not in [None, 0] and int(round(b_gear)) != int(round(d_gear)):
            return f"use {self._fmt_gear_compact(b_gear)} at the slow point"

        b_min = self._safe_num(data.get("baseline_min_speed"), None)
        d_min = self._safe_num(data.get("driver_min_speed"), None)
        if b_min is not None and d_min is not None:
            if d_min < b_min - 1.5:
                return "carry more minimum speed"
            if d_min > b_min + 2.5:
                return "slow the car enough before rotation"

        exact = str(data.get("technique_exact") or data.get("technique") or "").strip().rstrip(".")
        if exact:
            return exact[0].lower() + exact[1:] if len(exact) > 1 else exact.lower()
        root = str(data.get("root_cause_stage") or "").strip().lower()
        if root == "hard_braking":
            return "clean up the peak brake and stop over-slowing entry"
        if root == "early_entry":
            return "set the brake pressure correctly before turn-in"
        if root == "late_entry":
            return "fix the trail release through late entry"
        if root == "early_exit":
            return "restart throttle sooner once the car is pointed"
        if root == "late_exit":
            return "open the hands and commit to throttle sooner"
        return "match the baseline timing"

    def _turn_memory_note(self, name, data, progression_packet=None):
        pkt = self._parse_packet_obj(progression_packet)
        if not isinstance(pkt, dict) or not pkt:
            return ""
        try:
            sessions = int(float(pkt.get("combo_sessions") or pkt.get("sessions_completed") or 0))
        except Exception:
            sessions = 0
        if sessions < 2:
            return ""
        target = re.sub(r"\s+", " ", str(name or "").strip().lower())
        root = str(data.get("root_cause_stage") or "").strip().lower()
        visible = str(data.get("visible_loss_stage") or "").strip().lower()
        for weak in list(pkt.get("weak_turns") or []):
            if not isinstance(weak, dict):
                continue
            cand = re.sub(r"\s+", " ", str(weak.get("turn") or "").strip().lower())
            if cand != target:
                continue
            rc = str(weak.get("root_cause") or "").strip().lower()
            vv = str(weak.get("visible_loss") or "").strip().lower()
            if rc:
                label = self._stage_label(rc)
                if rc == "hard_braking":
                    return "You normally over-brake here."
                if rc in {"early_entry", "late_entry"}:
                    return f"This is a recurring {label} issue here."
                if rc in {"early_exit", "late_exit"}:
                    return f"This is a recurring throttle-out issue here."
                return f"This is a recurring {label} issue here."
            if vv:
                return f"You normally lose it in {self._stage_label(vv)} here."
        top_root = str(pkt.get("top_root_cause") or pkt.get("top_recurring_root_cause") or "").strip().lower()
        top_visible = str(pkt.get("top_visible_loss") or "").strip().lower()
        if root and top_root and root == top_root:
            return f"This matches your recurring {self._stage_label(root)} pattern."
        if visible and top_visible and visible == top_visible:
            return f"This matches your recurring {self._stage_label(visible)} trend."
        if root:
            return "This looks more like a one-off than your normal pattern."
        return ""

    def _turn_question_mode(self, text):
        t = str(text or "").lower()
        personal_cues = [
            "what am i", "what i'm", "what im", "what did i", "what was i", "why am i", "why did i",
            "how am i", "how was i", "was i", "did i", "my brake", "my braking", "my throttle",
            "my gear", "my speed", "compare", "wrong", "fix", "losing", "slow in", "doing wrong",
        ]
        baseline_cues = [
            "how do i take", "how should i take", "how do i drive", "how should i drive", "what should i",
            "where should", "when should", "what gear should", "what speed should", "what brake should",
            "baseline", "target", "reference",
        ]
        if any(c in t for c in personal_cues):
            return "personal"
        if any(c in t for c in baseline_cues):
            return "baseline"
        if self._has_explicit_turn_reference(t) and any(w in t for w in ["gear", "speed", "brake", "throttle", "trail"]):
            return "baseline"
        return "baseline"

    def _asked_specific_channel(self, text):
        t = str(text or "").lower()
        channels = set()
        if any(w in t for w in ["brake", "braking", "trail", "trail braking", "trail brake"]):
            channels.add("brake")
        if "gear" in t:
            channels.add("gear")
        if any(w in t for w in ["speed", "minimum", "min speed", "apex speed", "entry speed", "exit speed"]):
            channels.add("speed")
        if any(w in t for w in ["throttle", "power", "gas"]):
            channels.add("throttle")
        return channels

    def build_polished_turn_answer(self, text, name, data, *, mode=None, progression_packet=None, force_compare=False):
        if not name or not data:
            return None
        mode = mode or self._turn_question_mode(text)
        channels = self._asked_specific_channel(text)
        full = force_compare or not channels or any(p in str(text or "").lower() for p in ["how do i take", "how should i take", "what am i doing wrong", "what did i do wrong", "why am i slow", "why am i losing", "compare"])

        b_brake = self._safe_num(data.get("baseline_max_brake_pct"), None)
        d_brake = self._safe_num(data.get("driver_max_brake_pct"), None)
        b_gear = self._safe_num(data.get("recommended_gear"), None)
        d_gear = self._safe_num(data.get("driver_gear"), None)
        b_min = self._safe_num(data.get("baseline_min_speed"), None)
        d_min = self._safe_num(data.get("driver_min_speed"), None)
        trail_base = self._baseline_trail_style(data)
        trail_driver = self._driver_trail_read(data)
        throttle_base = self._baseline_throttle_style(data)
        throttle_driver = self._driver_throttle_read(data)

        if mode == "baseline":
            parts = [f"For {name},"]
            if not channels or "brake" in channels or full:
                if b_brake is not None and b_brake <= 4.0:
                    parts.append("no brake")
                elif b_brake is not None:
                    parts.append(f"brake {self._fmt_pct_compact(b_brake)}")
                else:
                    parts.append("brake at the reference")
                if b_brake is not None and b_brake > 4.0:
                    parts.append(trail_base)
            if not channels or "gear" in channels or full:
                if b_gear not in [None, 0]:
                    parts.append(f"down to {self._fmt_gear_compact(b_gear)}")
            if not channels or "speed" in channels or full:
                if b_min is not None:
                    parts.append(f"at {self._fmt_mph_compact(b_min)}")
            if not channels or "throttle" in channels or full:
                parts.append(throttle_base)
            return self._post_process_response(" ".join([p for p in parts if p]).replace(" ,", ",").strip().rstrip(".") + ".")

        # Personal / comparison answer. Keep it compact and compare only what matters.
        pieces = [f"{name}:"]
        brake_diff = (d_brake - b_brake) if d_brake is not None and b_brake is not None else None
        if not channels or "brake" in channels or full:
            if d_brake is not None:
                if brake_diff is not None and abs(brake_diff) >= 6.0:
                    pieces.append(f"you braked {self._fmt_pct_compact(d_brake)}, should be {self._fmt_pct_compact(b_brake)}")
                else:
                    pieces.append(f"you braked {self._fmt_pct_compact(d_brake)}")
            if b_brake is not None and b_brake > 4.0:
                if trail_driver == "trailed right":
                    pieces.append(f"trailed right down to {self._fmt_gear_compact(b_gear)}" if b_gear else "trailed right")
                else:
                    pieces.append(f"{trail_driver} down to {self._fmt_gear_compact(b_gear)}" if b_gear else trail_driver)
        if (not channels or "gear" in channels or full) and d_gear not in [None, 0]:
            if b_gear not in [None, 0] and int(round(d_gear)) != int(round(b_gear)):
                pieces.append(f"you used {self._fmt_gear_compact(d_gear)}, should be {self._fmt_gear_compact(b_gear)}")
            elif channels == {"gear"}:
                pieces.append(f"gear was right at {self._fmt_gear_compact(d_gear)}")
        if not channels or "speed" in channels or full:
            if d_min is not None and b_min is not None:
                speed_diff = d_min - b_min
                if abs(speed_diff) >= 1.5:
                    pieces.append(f"min speed was {self._fmt_mph_compact(d_min)}, should be {self._fmt_mph_compact(b_min)}")
                elif channels == {"speed"}:
                    pieces.append(f"min speed matched at {self._fmt_mph_compact(d_min)}")
        if not channels or "throttle" in channels or full:
            if throttle_driver != "throttle timing unclear":
                if throttle_driver == "throttled out on target" and channels == {"throttle"}:
                    pieces.append("throttle timing matched")
                elif throttle_driver != "throttled out on target":
                    pieces.append(throttle_driver)

        memory = self._turn_memory_note(name, data, progression_packet=progression_packet)
        if memory:
            pieces.append(memory.rstrip("."))
        pieces.append(f"Main fix is {self._main_fix_text(data)}")
        clean_parts = [p.strip().rstrip(".") for p in pieces if p and str(p).strip()]
        if clean_parts and clean_parts[0].endswith(":") and len(clean_parts) > 1:
            out = clean_parts[0] + " " + ", ".join(clean_parts[1:]) + "."
        else:
            out = ", ".join(clean_parts) + "."
        return self._post_process_response(out)

    def _answer_polished_turn_query(self, text, last_turn_analysis, school_focus, progression_packet=None):
        name, data = self._find_turn_in_query(text, last_turn_analysis, school_focus)
        if not name or not data:
            return None
        t = str(text or "").lower()
        turnish = self._has_explicit_turn_reference(t) or any(w in t for w in ["turn", "corner", "brake", "gear", "speed", "throttle", "trail", "apex", "entry", "exit"])
        if not turnish:
            return None
        mode = self._turn_question_mode(text)
        force_compare = any(p in t for p in ["what am i doing wrong", "what did i do wrong", "why am i slow", "why am i losing", "compare", "how do i fix"])
        return self.build_polished_turn_answer(text, name, data, mode=mode, progression_packet=progression_packet, force_compare=force_compare)

    def _answer_was_that_better(self, last_live_turn_feedback):
        if last_live_turn_feedback:
            f = last_live_turn_feedback
            delta = f.get("delta_vs_last", 0.0)
            synth = f.get("technique_synthesis", "")
            tech_cap = f.get("technique_exact", "")
            if tech_cap:
                tech_cap = tech_cap[0].upper() + tech_cap[1:]

            if f.get("status") == "passed":
                return f"Yes, perfect in {f['turn']}."
            if delta > 0.02:
                return f"Improved by {delta_to_speech(delta)}. Still losing {delta_to_speech(f.get('current_time_loss', 0))}."
            if delta < -0.02:
                return f"No, lost {delta_to_speech(abs(delta))} there."
            return f"About the same. {tech_cap}. {synth}".strip()
        return "Need another pass."

    def _answer_turn_time_loss(self, text, last_turn_analysis, school_focus):
        name, data = self._find_turn_in_query(text, last_turn_analysis, school_focus)
        if name and data:
            loss = data.get("time_loss_seconds")
            if loss is None:
                return "Need another pass."
            return f"Losing {delta_to_speech(loss)} in {name}. {data.get('technique_synthesis', '')} {self._brake_timing_clause(data, name)}".strip()
        return None

    def _answer_turn_gear(self, text, last_turn_analysis, school_focus, progression_packet=None):
        name, data = self._find_turn_in_query(text, last_turn_analysis, school_focus)
        if name and data:
            return self.build_polished_turn_answer(text, name, data, mode=self._turn_question_mode(text), progression_packet=progression_packet)
        return None

    def _stage_label(self, key):
        return {
            "hard_braking": "hard braking",
            "early_entry": "early entry",
            "late_entry": "late entry",
            "early_exit": "early exit",
            "late_exit": "late exit",
        }.get(key, str(key).replace("_", " "))

    def _brake_timing_clause(self, data, name=None):
        if not data:
            return ""
        feedback = str(data.get("brake_timing_feedback") or "").strip()
        if feedback:
            return feedback
        state = str(data.get("brake_timing_state") or "").strip().lower()
        turn_name = f" in {name}" if name else ""
        if state == "early":
            return f"Brake timing is early{turn_name}."
        if state == "late":
            return f"Brake timing is late{turn_name}."
        if state == "right":
            return f"Brake timing is right{turn_name}."
        return ""

    def _phase_pct_to_words(self, phase):
        try:
            if phase in [None, "", "--"]:
                return ""
            return f"around {int(round(float(phase) * 100))} percent of the corner"
        except Exception:
            return ""

    def _corner_framework_response(self, name, data, film_room=False, include_problem=True):
        if not name or not data:
            return None
        mode = "personal" if include_problem else "baseline"
        prompt = f"what am I doing wrong on {name}" if include_problem else f"how do I take {name}"
        return self.build_polished_turn_answer(prompt, name, data, mode=mode, progression_packet=None, force_compare=include_problem)

    def _answer_turn_diagnosis_framework(self, text, last_turn_analysis, school_focus):
        name, data = self._find_turn_in_query(text, last_turn_analysis, school_focus)
        if not name or not data:
            return None
        t = text.lower()
        if any(k in t for k in ["what am i doing wrong", "what im doing wrong", "what i am doing wrong", "what did i do wrong", "why am i slow", "why am i losing", "how do i fix", "how should i take", "how do i take", "tell me about", "coach me through", "walk me through", "talk me through", "how should i drive", "how should i run"]):
            return self._corner_framework_response(name, data, include_problem=True)
        return None

    def _answer_turn_phase_loss(self, text, last_turn_analysis, school_focus):
        name, data = self._find_turn_in_query(text, last_turn_analysis, school_focus)
        if name and data:
            visible = data.get("visible_loss_stage")
            root = data.get("root_cause_stage")
            chain = data.get("stage_chain_summary", "")
            synth = data.get("technique_synthesis", "")
            if visible and root:
                if visible == root:
                    return f"Biggest loss in {name} is {self._stage_label(visible)}. {synth} {self._brake_timing_clause(data, name)}".strip()
                return f"Biggest visible loss in {name} is {self._stage_label(visible)}, but the root cause is {self._stage_label(root)}. {synth} {self._brake_timing_clause(data, name)}".strip()

            e = data.get("entry_time_loss_seconds")
            m = data.get("mid_time_loss_seconds")
            x = data.get("exit_time_loss_seconds")
            if e is None or m is None or x is None:
                return "Need another pass."
            mx = max(e, m, x)
            if mx == e:
                return f"Mostly entry in {name}. Losing {delta_to_speech(e)} there. {chain or synth} {self._brake_timing_clause(data, name)}".strip()
            if mx == m:
                return f"Mostly mid-corner in {name}. Losing {delta_to_speech(m)} there. {chain or synth} {self._brake_timing_clause(data, name)}".strip()
            return f"Mostly exit in {name}. Losing {delta_to_speech(x)} there. {chain or synth} {self._brake_timing_clause(data, name)}".strip()
        return None

    def _answer_turn_root_cause(self, text, last_turn_analysis, school_focus):
        name, data = self._find_turn_in_query(text, last_turn_analysis, school_focus)
        if not name or not data:
            return None
        t = text.lower()
        root = data.get("root_cause_stage")
        visible = data.get("visible_loss_stage")
        trail_primary = data.get("trail_brake_is_primary", False)
        exact = data.get("technique_exact", data.get("technique", ""))
        synth = data.get("technique_synthesis", "")

        asks_stage = any(k in t for k in ["stage", "phase", "part of the corner", "root cause", "real problem", "messing up the most", "whole problem", "biggest issue"]) 
        if not asks_stage:
            return None

        if root and visible:
            if trail_primary:
                return f"In {name}, trail braking is the main issue. Root cause is {self._stage_label(root)}. {exact.capitalize()}. {synth} {self._brake_timing_clause(data, name)}".strip()
            if root != visible:
                return f"In {name}, biggest visible loss is {self._stage_label(visible)}, but the root cause is {self._stage_label(root)}. {exact.capitalize()}. {synth} {self._brake_timing_clause(data, name)}".strip()
            return f"In {name}, the main issue is {self._stage_label(root)}. {exact.capitalize()}. {synth} {self._brake_timing_clause(data, name)}".strip()

        return None

    def _answer_turn_brake_pressure(self, text, last_turn_analysis, school_focus, progression_packet=None):
        name, data = self._find_turn_in_query(text, last_turn_analysis, school_focus)
        if name and data:
            return self.build_polished_turn_answer(text, name, data, mode=self._turn_question_mode(text), progression_packet=progression_packet)
        return None


    def _answer_turn_speeds(self, text, last_turn_analysis, school_focus, progression_packet=None):
        name, data = self._find_turn_in_query(text, last_turn_analysis, school_focus)
        if name and data:
            return self.build_polished_turn_answer(text, name, data, mode=self._turn_question_mode(text), progression_packet=progression_packet)
        return None


    def _answer_turn_steering(self, text, last_turn_analysis, school_focus):
        name, data = self._find_turn_in_query(text, last_turn_analysis, school_focus)
        if name and data:
            b_steer = data.get("baseline_steer_peak", 0.0)
            u_steer = data.get("driver_steer_peak", 0.0)
            state = data.get("steering_state", "unknown")
            t_lower = text.lower()
            if "too much" in t_lower:
                if state == "too much":
                    return f"Yes, too much steering in {name}. Peak was {u_steer:.2f} radians."
                if state == "too little":
                    return f"No, actually too little wheel in {name}."
                return f"Steering input is fine in {name}."
            if "did i" in t_lower or "was my" in t_lower or "what was" in t_lower:
                return f"You used {u_steer:.2f} radians peak steering in {name}."
            return f"Peak steering should be about {b_steer:.2f} radians in {name}."
        return None

    def _answer_trail_braking(self, text, last_turn_analysis, school_focus, progression_packet=None):
        name, data = self._find_turn_in_query(text, last_turn_analysis, school_focus)
        if name and data:
            return self.build_polished_turn_answer(text, name, data, mode=self._turn_question_mode(text), progression_packet=progression_packet)
        return None


    def _answer_turn_technique_specific(self, text, last_turn_analysis, school_focus):
        name, data = self._find_turn_in_query(text, last_turn_analysis, school_focus)
        if not name or not data:
            return None
        t = text.lower()
        synth = data.get("technique_synthesis", "")

        if "braking too early" in t or "brake too early" in t:
            gap = self._safe_diff(data.get("baseline_brake_phase"), data.get("driver_brake_phase"))
            if gap is None:
                return "Need another pass."
            ans = (
                f"Yes, braking early in {name}."
                if gap > 0.04
                else f"No, braking later than baseline in {name}."
                if gap < -0.04
                else f"Brake point matched in {name}."
            )
            return f"{ans} {synth}".strip()

        if "late to throttle" in t and "full" not in t:
            gap = self._safe_diff(data.get("driver_throttle_phase"), data.get("baseline_throttle_phase"))
            if gap is None:
                return "Need another pass."
            ans = (
                f"Yes, late to throttle in {name}."
                if gap > 0.04
                else f"No, sooner to throttle in {name}."
                if gap < -0.04
                else f"Throttle timing is good in {name}."
            )
            return f"{ans} {synth}".strip()

        if "late to full throttle" in t or "full power" in t:
            gap = self._safe_diff(data.get("driver_full_throttle_phase"), data.get("baseline_full_throttle_phase"))
            if gap is None:
                return "Need another pass."
            ans = (
                f"Yes, late to full power in {name}."
                if gap > 0.04
                else f"No, committing sooner in {name}."
                if gap < -0.04
                else f"Full throttle is right there in {name}."
            )
            return f"{ans} {synth}".strip()

        if "over-slowing" in t or "parking it" in t:
            gap = self._safe_diff(data.get("baseline_min_speed"), data.get("driver_min_speed"))
            if gap is None:
                return "Need another pass."
            ans = (
                f"Yes, over-slowing {name} by {gap:.1f} mph."
                if gap > 1.5
                else f"No, rolling more speed in {name}."
                if gap < -1.5
                else f"Minimum speed matched in {name}."
            )
            return f"{ans} {synth}".strip()

        if "what is the real problem" in t or "why am i slow" in t or "make that turn faster" in t:
            root = data.get("root_cause_stage")
            visible = data.get("visible_loss_stage")
            exact = data.get("technique_exact", data.get("technique", ""))
            exact_cap = exact[0].upper() + exact[1:] if exact else ""
            if root and visible and root != visible:
                return f"Biggest visible loss is {self._stage_label(visible)}, but the root cause is {self._stage_label(root)} in {name}. {exact_cap}. {synth} {self._brake_timing_clause(data, name)}".strip()
            if root:
                return f"Root cause in {name} is {self._stage_label(root)}. {exact_cap}. {synth} {self._brake_timing_clause(data, name)}".strip()
            return f"{exact_cap}. {synth} {self._brake_timing_clause(data, name)}".strip()

        return None

    def _summarize_top_track_issues(self, last_turn_analysis, school_focus):
        turns = []
        for name, data in (last_turn_analysis or {}).items():
            if not isinstance(data, dict):
                continue
            try:
                loss_val = float(data.get("time_loss_seconds"))
            except Exception:
                loss_val = -1.0
            turns.append((loss_val, name, data))
        turns.sort(reverse=True)

        if turns:
            summaries = []
            for _loss, name, data in turns[:3]:
                problem = str(data.get("diagnosis") or data.get("technique_synthesis") or data.get("stage_chain_summary") or "").strip()
                fix = str(data.get("technique_exact") or data.get("technique") or "").strip()
                if problem:
                    line = f"{name}: {problem.rstrip('.')}"
                elif fix:
                    line = f"{name}: {fix.rstrip('.')}"
                else:
                    line = f"{name}: main loss there needs another clean pass"
                summaries.append(line.rstrip('.') + ".")
            return self._post_process_response(" ".join(summaries).strip())

        if school_focus:
            focus_name = school_focus.get("turn_name", school_focus.get("corner"))
            if focus_name:
                framework = self._corner_framework_response(focus_name, school_focus, include_problem=True)
                if framework:
                    return framework
        return None

    def _answer_track_focus_question(self, text, last_turn_analysis, school_focus):
        t = text.lower()
        plural_track_phrases = [
            "what turns", "what corners", "where am i losing", "where should i focus", "what part of the track",
            "what are my weak spots", "what are my weak points", "where am i weak", "biggest losses on the track",
            "which corners matter most", "which turns matter most", "where is the lap getting away",
            "how do i attack this track", "how should i drive this track", "what should i focus on around the track",
            "what should i focus on this track", "where should i work on the track",
        ]
        if self._contains_any_phrase(t, plural_track_phrases):
            return self._summarize_top_track_issues(last_turn_analysis, school_focus)
        return None

    def _answer_fuel_status(self, pit_strategy_snapshot):
        snap = pit_strategy_snapshot or {}
        if snap.get("fuel_needed_to_finish"):
            return f"You need {snap['fuel_needed_to_finish']:.1f} liters to finish. Margin is {snap.get('fuel_margin', 0):.1f}."
        return "Fuel calculation not ready yet."

    def answer_structured_driver_query(
        self,
        text,
        last_turn_analysis,
        school_focus,
        pit_strategy_snapshot,
        last_live_turn_feedback,
        live_packet=None,
        track_knowledge_packet=None,
        rain_packet=None,
        progression_packet=None,
        weekend_engineer_packet=None,
        event_journal_packet=None,
        opponent_packet=None,
        track_name="the track",
    ):
        t = text.lower()
        word_set = set(self._normalize_query_text(text).split())

        if any(k in t for k in ["how many laps left", "laps left", "what lap are we on", "what position am i in", "what place am i in", "how much time is left", "how much time remains", "how many incidents", "how many xs", "incident points", "what class is the car ahead", "what class is the car behind", "am i catching him", "am i gaining on him", "will i catch", "catch him by the end", "catch them by the end", "catch by the end", "will he catch me", "will they catch me", "will the car behind catch me", "will i get caught", "can i hold him", "can i hold position", "is the car behind catching me", "average pace", "avg pace", "how are my tires", "which tire is wearing the most", "walk me around the lap", "walk me through the lap", "take me through the lap", "talk me through the lap", "track walk", "track guide", "lap guide", "full track guide", "will it rain", "going to rain", "rain coming", "is it wet", "track wet", "trust the baseline", "baseline in the wet", "wet line", "how do i drive in the wet", "last race", "last practice", "last qualifying", "previous race", "previous practice", "compared to last race", "compare to last race", "worst 3", "worst three", "worst turns", "best laps", "pace window", "driver memory", "constantly doing wrong", "what do i usually", "what am i repeating", "what did i fix", "am i improving"]):
            packet_answer = self._answer_packet_query(text, live_packet or "{}", json.dumps(pit_strategy_snapshot or {}, default=str), "", track_knowledge_packet=track_knowledge_packet, progression_packet=progression_packet, weekend_engineer_packet=weekend_engineer_packet, event_journal_packet=event_journal_packet, opponent_packet=opponent_packet, rain_packet=rain_packet, track_name=track_name)
            if packet_answer:
                return packet_answer

        track_overview = self._answer_track_focus_question(text, last_turn_analysis, school_focus)
        if track_overview:
            return track_overview

        if "was that better" in t or "better that time" in t:
            return self._answer_was_that_better(last_live_turn_feedback)
        polished_turn = self._answer_polished_turn_query(text, last_turn_analysis, school_focus, progression_packet=progression_packet)
        if polished_turn:
            return polished_turn
        if "how much" in t and "brake" in t:
            return self._answer_turn_brake_pressure(text, last_turn_analysis, school_focus, progression_packet=progression_packet)
        if "brake pressure" in t or "max brake" in t or "peak brake" in t:
            return self._answer_turn_brake_pressure(text, last_turn_analysis, school_focus, progression_packet=progression_packet)
        if "speed" in t and ("entry" in t or "minimum" in t or "min" in t or "exit" in t or "apex" in t):
            return self._answer_turn_speeds(text, last_turn_analysis, school_focus, progression_packet=progression_packet)
        if any(k in t for k in ["trail braking", "trail brake", "trailing", "holding the brake", "coming off the brake"]):
            return self._answer_trail_braking(text, last_turn_analysis, school_focus, progression_packet=progression_packet)
        if any(k in t for k in ["root cause", "real problem", "what phase", "what stage", "part of the corner", "messing up the most", "biggest issue"]):
            ans = self._answer_turn_root_cause(text, last_turn_analysis, school_focus)
            if ans:
                return ans
        if "steering" in t or "wheel" in t:
            ans = self._answer_turn_steering(text, last_turn_analysis, school_focus)
            if ans:
                return ans
        if "how much time" in t and "turn" in t:
            return self._answer_turn_time_loss(text, last_turn_analysis, school_focus)
        if "what gear" in t and ("turn" in t or "corner" in t or self._has_explicit_turn_reference(t)):
            return self._answer_turn_gear(text, last_turn_analysis, school_focus, progression_packet=progression_packet)

        diagnosis_framework = self._answer_turn_diagnosis_framework(text, last_turn_analysis, school_focus)
        if diagnosis_framework:
            return diagnosis_framework

        turn_help_words = [
            "advice", "help", "what should i do", "tell me about", "how do i fix", "coach me through",
            "how should i take", "how do i take", "how should i drive", "walk me through", "talk me through",
            "what am i doing wrong", "what im doing wrong", "what i am doing wrong", "what did i do wrong",
            "why am i slow", "why am i losing", "how do i attack", "how should i attack", "where should i brake",
            "what line", "what line should i use", "what should i be doing",
        ]
        if self._contains_any_phrase(t, turn_help_words) and (self._looks_like_track_question(self._normalize_query_text(text), word_set) or any(k in t for k in ["turn", "corner", "entry", "apex", "exit", "gear", "speed", "brake", "throttle", "track", "section", "sector"])):
            name, data = self._find_turn_in_query(text, last_turn_analysis, school_focus)
            if name and data:
                framework = self._corner_framework_response(name, data, include_problem=True)
                if framework:
                    return framework
            # If the driver explicitly named a turn, do not answer with the
            # current target or top-track summary. Returning None lets main.py
            # give the honest requested-turn-not-found response instead.
            if self._has_explicit_turn_reference(t):
                return None
            focus_answer = self._summarize_top_track_issues(last_turn_analysis, school_focus)
            if focus_answer:
                return focus_answer

        if any(k in t for k in ["what gear", "what speed", "what brake", "what throttle", "what minimum speed", "what apex speed", "what entry speed", "what exit speed", "when do i go back to power", "where do i brake"]) and (self._looks_like_track_question(self._normalize_query_text(text), word_set) or self._has_explicit_turn_reference(t)):
            name, data = self._find_turn_in_query(text, last_turn_analysis, school_focus)
            if name and data:
                framework = self._corner_framework_response(name, data, include_problem=False)
                if framework:
                    return framework

        technique_specific = self._answer_turn_technique_specific(text, last_turn_analysis, school_focus)
        if technique_specific:
            return technique_specific

        if (("entry" in t or "mid" in t or "exit" in t or "phase" in t or "stage" in t) and ("turn" in t or "corner" in t) and ("where am i losing" in t or "where am i slow" in t)):
            return self._answer_turn_phase_loss(text, last_turn_analysis, school_focus)
        if "fuel" in t and ("finish" in t or "pit" in t or "end" in t):
            return self._answer_fuel_status(pit_strategy_snapshot)
        return None

    # ---------- Packet-based deterministic helpers ----------
    def _build_film_room_system_prompt(self, track_name, baseline_loaded, live_packet, focus_packet, all_turn_packet, pit_strategy_packet, fact_sheet, history_context, film_room_packet):
        return f"""
    You are Valor in FILM ROOM mode: a high-end sports broadcaster mixed with a deterministic data engineer.
    Return strict JSON only: {{"spoken_response":"text"}}

    Verified session context:
    Track: {track_name}
    Baseline loaded: {baseline_loaded}
    Film room active: True

    Live race status:
    {live_packet}

    Active coaching packet:
    {focus_packet}

    Last-lap turn timing packet:
    {all_turn_packet}

    Pit strategy packet:
    {pit_strategy_packet}

    Verified baseline facts:
    {fact_sheet}

    Recent lap memory:
    {history_context}

    Film room packet:
    {film_room_packet}

    Rules:
    1. You are in Film Room only. Stay strictly on replay review, lap review, turn review, incident review, baseline comparison, debrief, summary, or replay control context.
    2. NEVER invent telemetry or replay facts. Only use the verified packets.
    3. For a guided debrief, tell the story of the race using starting position, finishing position, overtakes/losses, biggest cumulative gain, and biggest cumulative loss.
    4. When a pause-analysis packet is present, explain exactly what the driver is doing at that frame using speed, brake, throttle, steering, gear, and nearest-turn context.
    5. When stage/root-cause data is present, distinguish symptom from source clearly.
    6. Explicitly tell the driver what you are showing them, for example: 'I'm pulling up Lap 12 now...' or 'Freeze it here...'.
    7. Keep tone premium, sharp, technical, and confident, but never fabricate numbers.
    8. Do not mention exact turn-loss seconds unless the driver explicitly asks for them.
    9. If the request is outside replay review, politely redirect back to the replay moment, a lap, a turn, an incident, the debrief, the summary, or a replay command.
    """

    def _extract_named_value(self, text, labels, default=None):
        packet_obj = self._parse_packet_obj(text)
        if packet_obj:
            for label in labels:
                if label in packet_obj and packet_obj[label] not in [None, "", "Unknown", "Unavailable", "None"]:
                    return str(packet_obj[label])
        if not text:
            return default
        for label in labels:
            pattern = rf"[\"']?{re.escape(label)}[\"']?\s*[:=]\s*[\"']?([^\n|,}}]+)"
            m = re.search(pattern, str(text), re.IGNORECASE)
            if m:
                return m.group(1).strip().strip('"').strip("'")
        return default

    def _extract_time_like(self, text, labels):
        packet_obj = self._parse_packet_obj(text)
        if packet_obj:
            for label in labels:
                if label in packet_obj and packet_obj[label] not in [None, "", "Unknown", "Unavailable", "None"]:
                    return str(packet_obj[label])
        if not text:
            return None
        for label in labels:
            pattern = rf"[\"']?{re.escape(label)}[\"']?\s*[:=]\s*[\"']?(\d+:\d{{2}}\.\d{{3}}|\d+\.\d{{3}})"
            m = re.search(pattern, str(text), re.IGNORECASE)
            if m:
                return m.group(1)
        return None

    def _extract_weather_lines(self, text):
        packet_obj = self._parse_packet_obj(text)
        if packet_obj:
            bits = []
            for k in ["weather_summary", "track_wetness", "weather_declared_wet", "air_temp_c", "track_temp_c", "wind_kph", "humidity_pct"]:
                if k in packet_obj and packet_obj[k] not in [None, "", "Unknown", "Unavailable"]:
                    bits.append(f"{k.replace('_', ' ')}: {packet_obj[k]}")
            return bits[:6]
        if not text:
            return []
        lines = []
        for line in str(text).splitlines():
            lower = line.lower()
            if any(k in lower for k in ["weather", "rain", "wet", "track", "temp", "temperature", "humidity", "wind", "forecast"]):
                lines.append(line.strip())
        return lines[:4]


    def _answer_opponent_query(self, user_text, live_packet, track_knowledge_packet=None, strategy_packet=None, opponent_packet=None):
        t = self._normalize_query_text(user_text)
        catch_ahead_phrases = [
            "will i catch", "can i catch", "am i going to catch", "do i catch",
            "catch him by the end", "catch them by the end", "catch the car ahead by the end",
            "catch by the end", "before the end", "by the end of the race", "by race end",
            "how long until i catch", "when do i catch", "am i catching him", "am i gaining on him",
            "will i get to him", "can i get to him", "can i reach him", "will i reach him",
        ]
        catch_behind_phrases = [
            "will he catch me", "will they catch me", "will the car behind catch me",
            "is he going to catch me", "are they going to catch me", "am i going to get caught",
            "will i get caught", "do i get caught", "before the end will he catch",
            "by the end will he catch", "how long until he catches me", "when does he catch me",
            "is the car behind catching me", "is he catching me", "car behind catching me",
            "can i hold him", "can i hold them", "can i hold position", "can i hold this",
        ]
        wants_catch_ahead = any(k in t for k in catch_ahead_phrases)
        wants_catch_behind = any(k in t for k in catch_behind_phrases)
        wants_end_window = any(k in t for k in [
            "by the end", "end of the race", "race end", "to the end", "before the end",
            "last lap", "finish", "hold him", "hold them", "hold position", "hold this",
        ])
        natural_opponent_query = bool(re.search(
            r"\b(where|what|how|compare|can|will|is|are)\b.*\b(slow|slower|weak|weaker|faster|quicker|strong|stronger|better|beating|killing|pace|lap time|running|defend|attack|pressure|catch)\b",
            t,
        ))
        explicit_opponent_terms = [
            "who matters right now", "what matters right now", "main threat", "biggest threat",
            "who should i worry about", "who should i watch", "who should i race", "main opponent",
            "who should i attack", "who should i defend from", "am i under attack", "can i pressure ahead",
            "where is the car ahead weak", "where is he weak", "where is he slow", "where is he slower", "where is he vulnerable",
            "where can i pressure him", "where should i pressure", "where do i attack", "where should i attack", "where can i attack",
            "where is the car behind dangerous", "where is he dangerous", "where is the threat",
            "who is the danger", "who is the biggest danger", "where do i defend", "where should i defend", "where should i protect",
            "how do i defend this", "how do i attack this",
            "will i catch", "can i catch", "catch him", "catch them", "catch the car ahead", "catch by the end",
            "how long until i catch", "when do i catch", "will he catch me", "will they catch me", "will the car behind catch me",
            "will i get caught", "how long until he catches me", "when does he catch me", "can i hold him", "can i hold position",
            "am i catching him", "is he catching me", "is the car behind catching me", "am i gaining on him",
            "who is fastest through", "who is quickest through", "fastest through turn", "quickest through turn",
            "who is fastest in turn", "who is quickest in turn", "who is best through",
            "where am i better", "where am i faster", "where is he faster", "where is he quicker",
            "where is he beating me", "where is he killing me", "where is the car ahead faster", "where is the car behind faster",
            "where am i beating him", "where can i beat him", "where is he stronger", "what pace", "how fast is", "what lap time", "last lap", "best lap", "p1 running", "leader running",
        ]
        if not any(k in t for k in explicit_opponent_terms) and not natural_opponent_query:
            return None
        packet = opponent_packet or OpponentModelBuilder.build_packet(
            live_packet=live_packet,
            track_knowledge_packet=track_knowledge_packet,
            strategy_packet=strategy_packet,
        )
        if wants_catch_behind and not wants_catch_ahead:
            return OpponentModelBuilder.build_caught_by_behind_answer(packet, end_of_race=wants_end_window)
        if wants_catch_ahead and not wants_catch_behind:
            return OpponentModelBuilder.build_catch_ahead_answer(packet, end_of_race=wants_end_window)
        if wants_catch_ahead and wants_catch_behind:
            ahead = OpponentModelBuilder.build_catch_ahead_answer(packet, end_of_race=wants_end_window)
            behind = OpponentModelBuilder.build_caught_by_behind_answer(packet, end_of_race=wants_end_window)
            return f"Forward: {ahead} Behind: {behind}"
        pace_answer = OpponentModelBuilder.build_opponent_pace_answer(packet, query_text=user_text)
        if pace_answer:
            return pace_answer
        if any(k in t for k in ["who is fastest through", "who is quickest through", "fastest through turn", "quickest through turn", "who is fastest in turn", "who is quickest in turn", "who is best through"]):
            return OpponentModelBuilder.build_fastest_turn_answer(packet, query_text=user_text)
        if any(k in t for k in ["where is he slow", "where is he slower", "where is he weak", "where is he weaker", "where is he vulnerable", "where is he strong", "where is he faster", "where is he quicker", "where is he beating", "where is he killing", "where am i faster", "where am i better", "where am i beating", "where do i defend", "where should i defend", "where should i protect", "where do i attack", "where should i attack", "where can i pressure", "compare me to", "leader weak", "leader strong"]) or (natural_opponent_query and any(w in t for w in ["slow", "slower", "weak", "weaker", "faster", "quicker", "strong", "stronger", "better", "beating", "defend", "attack", "pressure", "compare", "killing"])):
            return OpponentModelBuilder.build_opponent_turn_delta_answer(packet, query_text=user_text)
        if any(k in t for k in ["where is the car behind dangerous", "where is he dangerous", "am i under attack", "who is the danger", "biggest danger", "main threat", "who should i defend from", "how do i defend this"]):
            return OpponentModelBuilder.build_risk_answer(packet) if "under attack" in t else OpponentModelBuilder.build_defend_answer(packet)
        if any(k in t for k in ["who should i attack", "can i pressure ahead", "how do i attack this"]):
            return OpponentModelBuilder.build_attack_answer(packet)
        return OpponentModelBuilder.build_focus_answer(packet)

    def _answer_packet_racecraft(self, user_text, live_packet, track_knowledge_packet=None, progression_packet=None, strategy_packet=None, track_name="the track"):
        t = self._normalize_query_text(user_text)
        if not any(k in t for k in [
            "brief me", "pre race", "race brief", "race briefing", "what should i know before the start",
            "best pass zone", "best passing zone", "where should i pass", "where can i pass",
            "best attack zone", "attack zone", "where should i attack", "where can i attack", "best place to attack", "best attack place",
            "where should i defend", "where do i defend", "best defend zone", "defend zone", "where should i protect", "best defend place",
            "danger zone", "where should i be careful", "what should i watch for", "risky section", "danger area",
            "who matters right now", "what matters right now"
        ]):
            return None
        if any(k in t for k in ["brief me", "pre race", "race brief", "race briefing", "what should i know before the start"]):
            return RacecraftAdvisor.build_pre_race_briefing(
                track_name=track_name or "the track",
                live_packet=live_packet,
                track_knowledge_packet=track_knowledge_packet,
                progression_packet=progression_packet,
            )
        if any(k in t for k in ["best pass zone", "best passing zone", "where should i pass", "where can i pass", "best attack zone", "attack zone", "where should i attack", "where can i attack", "best place to attack", "best attack place"]):
            return RacecraftAdvisor.build_pass_zone_answer(track_knowledge_packet)
        if any(k in t for k in ["where should i defend", "where do i defend", "best defend zone", "defend zone", "where should i protect", "best defend place"]):
            return RacecraftAdvisor.build_defend_zone_answer(track_knowledge_packet)
        if any(k in t for k in ["danger zone", "where should i be careful", "what should i watch for", "risky section", "danger area"]):
            return RacecraftAdvisor.build_danger_zone_answer(track_knowledge_packet)
        if any(k in t for k in ["who matters right now", "what matters right now"]):
            return RacecraftAdvisor.build_live_focus_answer(live_packet=live_packet, progression_packet=progression_packet)
        return None

    def _safe_bool_value(self, value):
        if isinstance(value, bool):
            return value
        text = str(value or "").strip().lower()
        if text in {"true", "1", "yes", "y", "wet"}:
            return True
        if text in {"false", "0", "no", "n", "dry"}:
            return False
        return None

    def _safe_float_value(self, value, default=None):
        try:
            if value in [None, "", "Unknown", "Unavailable", "None"]:
                return default
            return float(value)
        except Exception:
            return default

    def _describe_wetness(self, wetness):
        val = self._safe_float_value(wetness, default=None)
        if val is None:
            return None
        if val <= 0.0:
            return "track looks dry right now"
        return f"track wetness is {val:g}"

    def _answer_rain_query(self, user_text, rain_packet, live_packet=None, track_knowledge_packet=None):
        t = self._normalize_query_text(user_text)
        if not any(k in t for k in ["rain", "wet", "slippery", "surface", "baseline in the wet", "trust baseline", "where do i need to be careful", "where will it bite", "where is it risky", "getting wetter", "getting drier", "drying", "conditions changing", "what changed in the rain", "is it getting worse", "surface coming back"]):
            return None
        pkt = self._parse_packet_obj(rain_packet)
        if not pkt:
            return None

        turn = None
        if track_knowledge_packet is not None:
            try:
                turn = self._find_turn_in_track_knowledge(user_text, track_knowledge_packet)
            except Exception:
                turn = None

        if turn and any(k in t for k in [
            "how do i take", "how should i take", "how do i drive", "how should i drive",
            "what changes in", "how do i adjust in", "how do i fix", "talk me through",
            "take me through", "wet line", "in the wet", "if it rains"
        ]):
            base = self._turn_howto_from_track_knowledge(turn) or ""
            rain_note = RainIntelligenceBuilder.build_turn_coaching_note(pkt, turn_name=turn.get("name"), spoken=False)
            if rain_note:
                if base:
                    return self._post_process_response(base.rstrip(".") + ". " + rain_note.rstrip(".") + ".")
                return self._post_process_response(rain_note)

        if any(k in t for k in ["getting wetter", "getting drier", "drying", "conditions changing", "what changed", "is it getting worse", "surface coming back", "track coming back", "is it improving"]):
            return RainIntelligenceBuilder.build_changing_conditions_line(pkt)
        if any(k in t for k in ["will it rain", "going to rain", "forecast", "rain coming", "chance of rain"]):
            return RainIntelligenceBuilder.build_forecast_line(pkt)
        if any(k in t for k in ["trust baseline", "use baseline", "baseline in the wet", "dry baseline"]):
            return RainIntelligenceBuilder.build_baseline_line(pkt)
        if any(k in t for k in ["how do i adjust", "what do i change", "what changes in the wet", "wet adjustment", "how should i drive in the wet"]):
            return RainIntelligenceBuilder.build_adjustment_line(pkt)
        if any(k in t for k in ["where do i need to be careful", "where is it risky", "where will it bite", "what corners are risky", "what turns are risky"]):
            return RainIntelligenceBuilder.build_risk_line(pkt)
        return RainIntelligenceBuilder.build_surface_line(pkt)

    def _answer_packet_weather(self, user_text, live_packet):
        t = user_text.lower()
        if not any(k in t for k in ["weather", "conditions", "condition", "surface", "rain", "wet", "forecast", "track wet"]):
            return None
        packet_obj = self._parse_packet_obj(live_packet)
        weather_summary = self._packet_get(packet_obj, "weather_summary")
        wetness = self._packet_get(packet_obj, "track_wetness")
        declared_wet = self._packet_get(packet_obj, "weather_declared_wet")
        forecast_available = self._safe_bool_value(self._packet_get(packet_obj, "rain_forecast_available"), default=False)
        truth_scope = self._packet_get(packet_obj, "weather_truth_scope", default=None)
        wet_text = self._describe_wetness(wetness)
        declared_bool = self._safe_bool_value(declared_wet)
        if declared_bool is False:
            try:
                _wet_val = self._safe_float_value(wetness, default=None)
                if _wet_val is not None and _wet_val <= 1.0:
                    wet_text = "track looks dry right now"
            except Exception:
                pass

        if any(k in t for k in ["will it rain", "going to rain", "is it going to rain", "rain coming", "chance of rain", "forecast"]):
            if forecast_available:
                base = "A live rain forecast is available in the packet."
            elif declared_bool is True:
                base = "Declared wet is on right now. That is current surface state, not a forward forecast."
            elif wet_text and wet_text != "track looks dry right now":
                base = f"Current surface readout only: {wet_text}. I do not have a forward rain forecast in the live packet."
            elif wet_text == "track looks dry right now":
                base = "Track looks dry right now. I do not have a forward rain forecast in the live packet."
            else:
                base = "I do not have a forward rain forecast in the live packet."
            if weather_summary not in [None, "", "Unknown", "Unavailable"]:
                base += f" Conditions: {weather_summary}."
            if declared_bool is False and wet_text and wet_text != "track looks dry right now":
                base += " Declared wet is off right now."
            elif declared_bool is False and wet_text == "track looks dry right now":
                base += " Declared wet is off right now."
            return base

        parts = []
        if weather_summary not in [None, "", "Unknown", "Unavailable"]:
            parts.append(f"conditions {weather_summary}")
        if wet_text:
            parts.append(wet_text)
        if declared_bool is True:
            parts.append("declared wet is on")
        elif declared_bool is False:
            parts.append("declared wet is off")
        if truth_scope not in [None, "", "Unknown", "Unavailable"]:
            parts.append(str(truth_scope).replace("_", " "))
        if parts:
            return "Current conditions: " + ", ".join(parts) + "."
        lines = self._extract_weather_lines(live_packet)
        if lines:
            return "Current conditions: " + " ".join(lines)
        return "Live conditions are not fully available from the packet right now."

    def _answer_packet_target_time(self, user_text, live_packet, fact_sheet):
        t = user_text.lower()
        if not any(k in t for k in ["target lap", "target time", "lap target", "goal lap", "what lap time"]):
            return None
        packet_obj = self._parse_packet_obj(live_packet)
        target = self._packet_get(packet_obj, "target_lap_time", "optimal_lap_time", "goal_lap", default=None)
        if target not in [None, "Unavailable", "Unknown"]:
            return f"Target pace is roughly {self.format_engineer_target_time(str(target))}."
        target = self._extract_time_like(
            f"{live_packet}\n{fact_sheet}",
            ["target lap time", "target time", "optimal lap time", "optimal lap", "goal lap", "best achievable"],
        )
        if target:
            return f"Target pace is roughly {self.format_engineer_target_time(str(target))}."
        return "Target time data isn't fully resolved yet, but I can still coach the biggest loss area."

    def _answer_packet_damage(self, user_text, live_packet):
        t = str(user_text or "").lower()
        if not any(k in t for k in [
            "damage", "damaged", "repair", "meatball", "black flag", "car hurt",
            "car broken", "is the car okay", "is my car okay", "what's wrong with the car", "whats wrong with the car"
        ]):
            return None
        live_obj = self._parse_packet_obj(live_packet)
        repair = str(self._packet_get(live_obj, "repair_flag_active", default=False)).strip().lower() in {"true", "1", "yes"}
        service = str(self._packet_get(live_obj, "serviceable_flag_active", default=False)).strip().lower() in {"true", "1", "yes"}
        black = str(self._packet_get(live_obj, "black_flag_active", default=False)).strip().lower() in {"true", "1", "yes"}
        dtype = self._packet_get(live_obj, "damage_type", default=None)
        note = self._packet_get(live_obj, "damage_note", default=None)
        if repair:
            return "Repair flag is active. The car needs repairs; box or tow depending on whether it is still controllable. I cannot prove the exact damage type from live telemetry yet."
        if service:
            return "A serviceable black flag is active. Follow the sim instruction and get it handled before it becomes a bigger problem."
        if black:
            return "Black flag is active. Serve the penalty or required service shown by iRacing."
        if dtype not in [None, "", "Unknown", "unknown"]:
            return f"Damage status is {dtype}. {note or 'Specific damage type is not cleanly resolved from live telemetry.'}"
        return "I do not see a repair flag active right now. If the wheel is crooked, the car is pulling, or top speed is down, treat it as suspected damage and nurse it back."

    def _answer_packet_fuel(self, user_text, pit_strategy_packet, live_packet):
        t = user_text.lower()
        if not any(k in t for k in ["fuel", "gas", "finish on fuel", "make it to the end", "fuel prediction"]):
            return None
        pit_obj = self._parse_packet_obj(pit_strategy_packet)
        live_obj = self._parse_packet_obj(live_packet)
        need = self._packet_get(pit_obj, "fuel_needed_to_finish", "fuel to finish", "fuel needed")
        margin = self._packet_get(pit_obj, "fuel_margin", "margin")
        current = self._packet_get(pit_obj, "fuel_level", default=None) or self._packet_get(live_obj, "current_fuel", "fuel_level", default=None)
        if need is not None and margin is not None:
            return f"You need about {need} to finish. Margin is {margin}."
        if need is not None:
            return f"You need about {need} to finish."
        if current is not None:
            return f"Current fuel is {current}."
        return "Fuel prediction isn't ready yet."

    def _answer_packet_traffic(self, user_text, live_packet):
        t = user_text.lower()
        wants_ahead = any(k in t for k in ["who is in front", "whos in front", "who is ahead", "car in front", "ahead of me", "whos ahead", "who's ahead"])
        wants_behind = any(k in t for k in ["who is behind", "car behind", "behind me", "whos behind", "who's behind"])
        wants_position = "position" in t or "what place" in t or "what p am i" in t
        wants_ahead_class = any(k in t for k in ["what class is the car ahead", "class of the car ahead", "what class is ahead"])
        wants_behind_class = any(k in t for k in ["what class is the car behind", "class of the car behind", "what class is behind"])
        wants_generic_traffic = any(k in t for k in ["traffic", "cars around me", "what's around me", "whats around me", "who is around me"])
        if not (wants_ahead or wants_behind or wants_position or wants_ahead_class or wants_behind_class or wants_generic_traffic):
            return None

        live_obj = self._parse_packet_obj(live_packet)
        pos = self._packet_get(live_obj, "position", "overall_position", "p")
        pos_delta = self._packet_get(live_obj, "position_delta", default=None)

        ahead = self._packet_get(live_obj, "car_ahead", "ahead", "ahead_driver", default=None)
        ahead_gap = self._packet_get(live_obj, "gap_to_car_ahead_seconds", default=None)
        ahead_class = self._packet_get(live_obj, "car_ahead_class", default=None)
        ahead_trend = self._packet_get(live_obj, "gap_trend_ahead", default=None)
        ahead_reason = self._packet_get(live_obj, "car_ahead_reason", default=None)
        ahead_same_class = self._packet_get(live_obj, "car_ahead_same_class", default=None)

        behind = self._packet_get(live_obj, "car_behind", "behind", "behind_driver", default=None)
        behind_gap = self._packet_get(live_obj, "gap_to_car_behind_seconds", default=None)
        behind_class = self._packet_get(live_obj, "car_behind_class", default=None)
        behind_trend = self._packet_get(live_obj, "gap_trend_behind", default=None)
        behind_reason = self._packet_get(live_obj, "car_behind_reason", default=None)
        behind_same_class = self._packet_get(live_obj, "car_behind_same_class", default=None)

        def _valid_name(name):
            text = str(name or "").strip()
            if not text or text.lower() in {"clear", "unknown", "none", "--"}:
                return None
            return text

        def _gap_text(gap):
            try:
                if gap in [None, "", "Unknown", "Unavailable", "None"]:
                    return None
                return f"{float(gap):.2f}"
            except Exception:
                text = str(gap or "").strip()
                return text if text else None

        def _relation_text(reason, same_class):
            rs = str(reason or "").strip().lower()
            same = str(same_class).strip().lower() in {"true", "1", "yes"}
            if rs == "position":
                return "for position"
            if rs == "multiclass":
                return "multiclass traffic"
            if rs == "lapped":
                return "a lapped-car context"
            if same:
                return "same class"
            return None

        pieces = []
        if wants_position and pos not in [None, "Unknown", 0]:
            line = f"You're P{pos}"
            try:
                pd = int(pos_delta)
                if pd > 0:
                    line += f", up {pd}"
                elif pd < 0:
                    line += f", down {abs(pd)}"
            except Exception:
                pass
            pieces.append(line + ".")

        if wants_ahead or wants_ahead_class or wants_generic_traffic:
            ahead_name = _valid_name(ahead)
            if ahead_name:
                line = f"Ahead is {ahead_name}"
                rel = _relation_text(ahead_reason, ahead_same_class)
                gap_txt = _gap_text(ahead_gap)
                if rel:
                    line += f", {rel}"
                if wants_ahead_class and ahead_class not in [None, "", "Unknown"]:
                    line += f", class {ahead_class}"
                elif ahead_class not in [None, "", "Unknown"] and str(ahead_same_class).strip().lower() in {"false", "0", "no"}:
                    line += f", class {ahead_class}"
                if gap_txt:
                    line += f", gap {gap_txt}"
                if ahead_trend not in [None, "", "Unknown"]:
                    line += f", trend {str(ahead_trend).lower()}"
                pieces.append(line + ".")
            elif wants_ahead or wants_ahead_class:
                pieces.append("No car directly ahead is resolved right now.")

        if wants_behind or wants_behind_class or wants_generic_traffic:
            behind_name = _valid_name(behind)
            if behind_name:
                line = f"Behind is {behind_name}"
                rel = _relation_text(behind_reason, behind_same_class)
                gap_txt = _gap_text(behind_gap)
                if rel:
                    line += f", {rel}"
                if wants_behind_class and behind_class not in [None, "", "Unknown"]:
                    line += f", class {behind_class}"
                elif behind_class not in [None, "", "Unknown"] and str(behind_same_class).strip().lower() in {"false", "0", "no"}:
                    line += f", class {behind_class}"
                if gap_txt:
                    line += f", gap {gap_txt}"
                if behind_trend not in [None, "", "Unknown"]:
                    line += f", trend {str(behind_trend).lower()}"
                pieces.append(line + ".")
            elif wants_behind or wants_behind_class:
                pieces.append("No car directly behind is resolved right now.")

        if pieces:
            return " ".join(pieces).strip()
        return "Position or nearby traffic isn't resolved cleanly enough right now."

    def _answer_packet_tires(self, user_text, pit_strategy_packet, live_packet=None):
        t = user_text.lower()
        if not any(k in t for k in ["tire", "tyre", "wear", "wearing", "which tire", "degradation", "deg", "life left"]):
            return None
        pit_obj = self._parse_packet_obj(pit_strategy_packet)
        live_obj = self._parse_packet_obj(live_packet)

        avg_wear = self._packet_get(pit_obj, "avg_tire_wear_remaining")
        front = self._packet_get(pit_obj, "front_tire_wear_remaining")
        rear = self._packet_get(pit_obj, "rear_tire_wear_remaining")
        tire_condition = self._packet_get(pit_obj, "tire_condition", default=None)
        tire_ready = self._packet_get(live_obj, "tire_data_ready", default=None)
        tire_truth_scope = self._packet_get(live_obj, "tire_truth_scope", default=None)

        if avg_wear in [None, "Unknown", "Unavailable"]:
            avg_wear = self._packet_get(live_obj, "avg_tire_wear_remaining")
        if front in [None, "Unknown", "Unavailable"]:
            front = self._packet_get(live_obj, "front_tire_wear_remaining")
        if rear in [None, "Unknown", "Unavailable"]:
            rear = self._packet_get(live_obj, "rear_tire_wear_remaining")
        if tire_condition in [None, "Unknown", "Unavailable"]:
            tire_condition = self._packet_get(live_obj, "tire_condition", default=None)
        worst_tire = self._packet_get(live_obj, "worst_tire")
        worst_tire_wear = self._packet_get(live_obj, "worst_tire_wear_remaining")

        lf = self._safe_float_value(self._packet_get(live_obj, "lf_tire_wear_remaining"), default=None)
        rf = self._safe_float_value(self._packet_get(live_obj, "rf_tire_wear_remaining"), default=None)
        lr = self._safe_float_value(self._packet_get(live_obj, "lr_tire_wear_remaining"), default=None)
        rr = self._safe_float_value(self._packet_get(live_obj, "rr_tire_wear_remaining"), default=None)
        f = self._safe_float_value(front, default=None)
        r = self._safe_float_value(rear, default=None)
        avg = self._safe_float_value(avg_wear, default=None)
        worst = self._safe_float_value(worst_tire_wear, default=None)

        if tire_ready is False and avg is None and f is None and r is None:
            return "Live tire wear channels are not resolved cleanly enough right now."

        if any(k in t for k in ["left front", "lf"]):
            return f"Left front wear remaining is about {lf:.0f} percent." if lf is not None else "Left front wear is not resolved cleanly yet."
        if any(k in t for k in ["right front", "rf"]):
            return f"Right front wear remaining is about {rf:.0f} percent." if rf is not None else "Right front wear is not resolved cleanly yet."
        if any(k in t for k in ["left rear", "lr"]):
            return f"Left rear wear remaining is about {lr:.0f} percent." if lr is not None else "Left rear wear is not resolved cleanly yet."
        if any(k in t for k in ["right rear", "rr"]):
            return f"Right rear wear remaining is about {rr:.0f} percent." if rr is not None else "Right rear wear is not resolved cleanly yet."

        if "which tire" in t or "wearing the most" in t or "worst tire" in t or "biggest hit" in t:
            if worst_tire not in [None, "", "Unknown", "Unavailable"] and worst is not None:
                return f"{worst_tire} is taking the biggest hit at about {worst:.0f} percent remaining."
            if f is not None and r is not None:
                if f < r - 0.5:
                    return f"Fronts are taking the bigger hit. Front wear remaining is {f:.0f} percent, rears {r:.0f}."
                if r < f - 0.5:
                    return f"Rears are taking the bigger hit. Rear wear remaining is {r:.0f} percent, fronts {f:.0f}."
                return f"Wear is balanced. Fronts {f:.0f}, rears {r:.0f}."

        if avg is not None:
            msg = f"Tire condition is {str(tire_condition or 'stable').lower()}. Average wear remaining is {avg:.0f} percent."
            if f is not None and r is not None:
                msg += f" Fronts {f:.0f}, rears {r:.0f}."
            if all(v is not None for v in [lf, rf, lr, rr]):
                msg += f" LF {lf:.0f}, RF {rf:.0f}, LR {lr:.0f}, RR {rr:.0f}."
            if worst_tire not in [None, "", "Unknown", "Unavailable"] and worst is not None:
                msg += f" Worst tire is {worst_tire} at about {worst:.0f}."
            if tire_truth_scope not in [None, "", "Unknown", "Unavailable"]:
                msg += f" Source {str(tire_truth_scope).replace('_', ' ')}."
            return msg
        return "Tire wear is not resolved cleanly enough yet."

    def _answer_packet_trends(self, user_text, live_packet):
        t = user_text.lower()
        live_obj = self._parse_packet_obj(live_packet)
        if any(k in t for k in ["am i catching him", "am i gaining on him", "closing on the car ahead", "car ahead"]):
            trend = self._packet_get(live_obj, "gap_trend_ahead")
            delta = self._packet_get(live_obj, "gap_delta_ahead_last_lap_seconds")
            gap = self._packet_get(live_obj, "gap_to_car_ahead_seconds")
            if trend == "Catching":
                return f"Yes. You took about {delta_to_speech(abs(float(delta)))} out of the car ahead last lap. Gap is {gap}."
            if trend == "Dropping":
                return f"No. The car ahead pulled about {delta_to_speech(abs(float(delta)))} last lap. Gap is {gap}."
            if gap not in [None, "Unknown", "None"]:
                return f"Gap ahead is {gap}. Trend is {trend or 'unknown'}."
        if any(k in t for k in ["is the car behind catching me", "is he catching me", "car behind catching me"]):
            trend = self._packet_get(live_obj, "gap_trend_behind")
            delta = self._packet_get(live_obj, "gap_delta_behind_last_lap_seconds")
            gap = self._packet_get(live_obj, "gap_to_car_behind_seconds")
            if trend == "Catching":
                return f"Yes. The car behind took about {delta_to_speech(abs(float(delta)))} out of you last lap. Gap is {gap}."
            if trend == "Dropping":
                return f"No. You pulled about {delta_to_speech(abs(float(delta)))} last lap. Gap behind is {gap}."
            if gap not in [None, "Unknown", "None"]:
                return f"Gap behind is {gap}. Trend is {trend or 'unknown'}."
        if any(k in t for k in ["average pace", "avg pace", "recent pace", "pace average"]):
            avg = self._packet_get(live_obj, "recent_avg_lap_time_seconds")
            if avg not in [None, "Unknown"]:
                try:
                    sec = float(avg)
                    mins = int(sec // 60)
                    rem = sec - mins * 60
                    return f"Recent average pace is {self.format_time_readout(sec)}."
                except Exception:
                    return f"Recent average pace is {avg}."
        return None

    def _answer_packet_logistics(self, user_text, live_packet):
        t = user_text.lower()
        live_obj = self._parse_packet_obj(live_packet)
        if any(k in t for k in ["fastest lap", "best lap", "quickest lap", "fastest route", "best route", "quickest route"]):
            best = self._packet_get(live_obj, "best_lap_seconds", "session_best_lap_seconds", "personal_best_lap_seconds")
            if best not in [None, "", "Unknown", "Unavailable", "--"]:
                return f"Your fastest lap is {lap_time_to_display(best, decimals=3, fallback=str(best))}."
            return "I do not have a clean fastest lap recorded yet."
        if any(k in t for k in ["last lap time", "what was my last lap", "my last lap"]):
            last = self._packet_get(live_obj, "last_lap_seconds", "last_lap_time_seconds")
            if last not in [None, "", "Unknown", "Unavailable", "--"]:
                return f"Your last lap was {lap_time_to_display(last, decimals=3, fallback=str(last))}."
            return "I do not have a clean last lap recorded yet."
        if "laps left" in t:
            laps_left = self._packet_get(live_obj, "laps_remaining")
            if laps_left not in [None, "Unknown"]:
                return f"{laps_left} laps left."
        if "time is left" in t or "time remains" in t or "time left" in t:
            remain = self._packet_get(live_obj, "session_time_remaining_seconds")
            if remain not in [None, "Unknown"]:
                try:
                    sec = float(remain)
                    mins = int(sec // 60)
                    rem = int(sec % 60)
                    return f"{mins} minutes {rem} seconds remaining." if mins > 0 else f"{rem} seconds remaining."
                except Exception:
                    return f"{remain} remaining."
        if "position" in t or "what place" in t or "what p am i" in t:
            pos = self._packet_get(live_obj, "position")
            if pos not in [None, "Unknown", 0]:
                return f"You're P{pos}."
        if any(k in t for k in ["incident", "x's", "xs", "xs"]):
            inc = self._packet_get(live_obj, "incident_count", "last_incident_count")
            if inc not in [None, "Unknown"]:
                return f"You're on {inc} incident points."
        if "class is the car ahead" in t:
            c = self._packet_get(live_obj, "car_ahead_class")
            if c not in [None, "Unknown"]:
                return f"Car ahead class ID is {c}."
        if "class is the car behind" in t:
            c = self._packet_get(live_obj, "car_behind_class")
            if c not in [None, "Unknown"]:
                return f"Car behind class ID is {c}."
        return None

    def _answer_packet_motivation(self, user_text):
        t = user_text.lower()
        if any(k in t for k in ["motivate me", "motivation", "hype me up", "calm me down", "good luck", "settle me down"]):
            return self.build_motivation_line("race")
        return None

    def _parse_track_knowledge_packet(self, packet):
        pkt = self._parse_packet_obj(packet)
        if not isinstance(pkt, dict):
            return {}
        turns = pkt.get("turns") or []
        if not isinstance(turns, list):
            turns = []
        pkt["turns"] = [t for t in turns if isinstance(t, dict)]
        return pkt

    def _find_turn_in_track_knowledge(self, text, packet):
        pkt = self._parse_track_knowledge_packet(packet)
        turns = pkt.get("turns") or []
        t_lower = str(text or "").lower()
        m = re.search(r"\b(?:turn\s*|corner\s*|t\s*)(\d+[a-zA-Z]?)\b", t_lower)
        query_aliases = set()
        if m:
            idx = m.group(1).lower()
            query_aliases = {f"turn {idx}", f"t{idx}", f"turn{idx}", idx}
        for turn in turns:
            name = str(turn.get("name") or "")
            aliases = self._build_turn_aliases(name) | {str(turn.get("turn_index") or "").lower()}
            if query_aliases and query_aliases.intersection(aliases):
                return turn
        if query_aliases:
            return None
        for turn in turns:
            name = str(turn.get("name") or "").lower()
            if name and name in t_lower:
                return turn
        return None

    def _turn_style_phrase(self, turn):
        shape = str(turn.get("shape_label") or "").strip()
        brake_label = str(turn.get("brake_label") or "").strip()
        direction = str(turn.get("turn_direction") or "").strip().lower()
        corner_type = str(turn.get("corner_type") or "corner").replace("_", " ").strip().lower()
        bucket = str(turn.get("corner_bucket") or "").lower()

        if shape:
            return f"{brake_label}, {shape}" if brake_label else shape

        side = "left-hander" if direction == "left" else "right-hander" if direction == "right" else corner_type
        if bucket == "heavy_brake":
            return f"big brake, slow {side}"
        if bucket == "brush_brake":
            return f"firm brake, medium-speed {side}"
        if bucket == "light_brake":
            return f"light brake, flowing {side}"
        return f"lift or no brake, fast {side}"

    def _turn_reference_phrase(self, turn):
        bits = []
        gear = turn.get("recommended_gear")
        min_speed = turn.get("min_speed_mph")
        entry_speed = turn.get("entry_speed_mph")
        exit_speed = turn.get("exit_speed_mph")
        brake = turn.get("peak_brake_pct")
        if gear not in [None, "", 0]:
            bits.append(f"gear {gear}")
        if entry_speed not in [None, ""]:
            bits.append(f"entry {float(entry_speed):.0f}")
        if min_speed not in [None, ""]:
            bits.append(f"min {float(min_speed):.0f}")
        if exit_speed not in [None, ""]:
            bits.append(f"exit {float(exit_speed):.0f}")
        if brake not in [None, ""] and float(brake) > 0.0:
            bits.append(f"peak brake {float(brake):.0f} percent")
        return ", ".join(bits)

    def _phase_pct_words(self, phase):
        try:
            if phase in [None, "", "Unknown", "Unavailable"]:
                return None
            return int(round(float(phase) * 100.0))
        except Exception:
            return None

    def _turn_walk_line(self, turn):
        if not turn:
            return ""
        name = str(turn.get("name") or "that turn")
        guide_summary = str(turn.get("guide_summary") or "").strip()
        if guide_summary:
            lower_summary = guide_summary.lower()
            lower_prefix = (name + " is a ").lower()
            if lower_summary.startswith(lower_prefix):
                trimmed = guide_summary[len(name + " is a "):].strip()
                return f"{name}: {trimmed.rstrip('.')}"
            return f"{name}: {guide_summary.rstrip('.')}"

        style = self._turn_style_phrase(turn)
        brake_phase = self._phase_pct_words(turn.get("brake_on_phase"))
        apex_phase = self._phase_pct_words(turn.get("apex_phase"))
        throttle_phase = self._phase_pct_words(turn.get("throttle_pickup_phase"))
        refs = []
        gear = turn.get("recommended_gear")
        if gear not in [None, "", 0]:
            refs.append(f"gear {gear}")
        ms = turn.get("min_speed_mph")
        if ms not in [None, ""]:
            refs.append(f"{float(ms):.0f} minimum")
        if brake_phase is not None:
            refs.append(f"brake around {brake_phase} percent")
        if apex_phase is not None:
            refs.append(f"apex around {apex_phase} percent")
        if throttle_phase is not None:
            refs.append(f"power around {throttle_phase} percent")
        ref_text = ", ".join(refs)
        return f"{name}: {style}" + (f", {ref_text}" if ref_text else "")

    def _turn_howto_from_track_knowledge(self, turn):
        if not turn:
            return None
        guide_summary = str(turn.get("guide_summary") or "").strip()
        if guide_summary:
            return self._post_process_response(guide_summary)

        name = turn.get("name") or "that turn"
        bucket = str(turn.get("corner_bucket") or "").lower()
        shape = str(turn.get("shape_label") or self._turn_style_phrase(turn)).strip()
        gear = turn.get("recommended_gear")
        min_speed = turn.get("min_speed_mph")
        brake_phase = self._phase_pct_words(turn.get("brake_on_phase"))
        apex_phase = self._phase_pct_words(turn.get("apex_phase"))
        throttle_label = str(turn.get("throttle_label") or "").strip()

        opening = f"{name} is a {shape}."
        if bucket == "heavy_brake":
            action = "Get it slowed in a straight line, release it cleanly, and have it rotated by apex."
        elif bucket == "brush_brake":
            action = "It wants a controlled brake release into the nose, then a clean build to power."
        elif bucket == "light_brake":
            action = "It wants a small set on entry, no excess speed scrub, then a tidy throttle pickup."
        else:
            action = "Keep it flowing on entry, do not over-slow it, and be clean going back to power."

        refs = []
        if brake_phase is not None:
            refs.append(f"brake around {brake_phase} percent")
        if gear not in [None, "", 0]:
            refs.append(f"gear {gear}")
        if min_speed not in [None, ""]:
            refs.append(f"about {float(min_speed):.0f} minimum")
        if apex_phase is not None:
            refs.append(f"apex around {apex_phase} percent")
        ref_text = (" Baseline is " + ", ".join(refs) + ".") if refs else ""
        throttle_text = (" " + throttle_label.capitalize().rstrip('.') + ".") if throttle_label else ""
        return self._post_process_response(opening + " " + action + ref_text + throttle_text)

    def _answer_track_walk_query(self, user_text, track_name, track_knowledge_packet):
        pkt = self._parse_track_knowledge_packet(track_knowledge_packet)
        turns = pkt.get("turns") or []
        t = str(user_text or "").lower()
        wants_track_walk = self._is_track_walk_request(self._normalize_query_text(user_text)) or any(
            k in t for k in [
                "walk me around", "walk me through the lap", "walk me through the track",
                "take me through the lap", "take me around the lap", "take me through this lap",
                "take me through this track", "talk me through the lap", "talk me around the lap",
                "talk me through this lap", "talk me through this track", "run me through the lap",
                "guide me around the lap", "guide me through the lap", "guide me through this track",
                "teach me the lap", "teach me this track", "track walk", "lap guide", "track guide",
                "full track guide", "full lap guide", "track rundown", "lap rundown", "all the turns",
                "every turn", "full rundown of the lap", "full rundown of the track", "learn this track",
                "learn the track", "learn the lap"
            ]
        )
        if wants_track_walk and not turns:
            return self._post_process_response("Track guide is not armed yet. I need the track map or turn profile loaded before I can walk you through the lap.")
        if not turns:
            return None

        if any(k in t for k in ["gear for every turn", "gear each turn", "list the gear", "recommended gear turn by turn", "what gear for every turn"]):
            parts = []
            for turn in turns:
                gear = turn.get("recommended_gear")
                if gear in [None, "", 0]:
                    continue
                ms = turn.get("min_speed_mph")
                tail = f", {float(ms):.0f} minimum" if ms not in [None, ""] else ""
                parts.append(f"{turn.get('name')}: gear {gear}{tail}")
            if parts:
                return self._post_process_response(f"{track_name}: " + "; ".join(parts) + ".")

        if any(k in t for k in ["minimum speed for every turn", "min speed for every turn", "minimum speed each turn"]):
            parts = []
            for turn in turns:
                ms = turn.get("min_speed_mph")
                if ms in [None, ""]:
                    continue
                gear = turn.get("recommended_gear")
                tail = f", gear {gear}" if gear not in [None, "", 0] else ""
                parts.append(f"{turn.get('name')}: {float(ms):.0f}{tail}")
            if parts:
                return self._post_process_response(f"{track_name}: " + "; ".join(parts) + " minimums.")


        if any(k in t for k in ["brake for every turn", "brake pressure for every turn", "peak brake for every turn", "brake percentage for every turn", "brake percent for every turn", "braking for every turn"]):
            parts = []
            for turn in turns:
                brake = turn.get("peak_brake_pct")
                label = str(turn.get("brake_label") or "").strip()
                if brake in [None, ""]:
                    continue
                try:
                    b = float(brake)
                except Exception:
                    continue
                if b > 0.0:
                    parts.append(f"{turn.get('name')}: {b:.0f} percent peak")
                elif label:
                    parts.append(f"{turn.get('name')}: {label}")
            if parts:
                return self._post_process_response(f"{track_name}: " + "; ".join(parts) + ".")

        if wants_track_walk:
            # Short radio story only. Specific turn questions carry the deep data.
            turn_list = [turn for turn in turns if isinstance(turn, dict)]
            if not turn_list:
                return self._post_process_response("Track guide is not armed yet. I need the turn profile loaded before I can walk you through the lap.")

            def _safe_brake(turn):
                try:
                    return float(turn.get("peak_brake_pct") or 0.0)
                except Exception:
                    return 0.0

            heavy = [t for t in turn_list if _safe_brake(t) >= 55.0]
            flow = [t for t in turn_list if _safe_brake(t) < 12.0]
            key_turns = []
            if heavy:
                key_turns.append(heavy[0])
            if len(heavy) > 1:
                key_turns.append(heavy[-1])
            if flow:
                key_turns.append(flow[-1])
            for cand in turn_list:
                if len(key_turns) >= 3:
                    break
                if cand not in key_turns:
                    key_turns.append(cand)

            phrases = []
            for turn in key_turns[:3]:
                name = str(turn.get("name") or "that turn")
                gear = turn.get("recommended_gear")
                brake = _safe_brake(turn)
                if brake >= 55:
                    core = f"{name} is the committed brake zone, about {brake:.0f} percent peak"
                elif brake >= 18:
                    core = f"{name} is a firm brush and release"
                elif brake >= 7:
                    core = f"{name} just needs a small settle"
                else:
                    core = f"{name} is flow and exit speed"
                if gear not in [None, "", 0]:
                    core += f", gear {gear}"
                phrases.append(core)

            body = "; ".join(phrases)
            line = (
                f"Here’s {track_name} in one lap. Think smooth and fast: brake clean, rotate once, "
                f"and make the exits count. {body}. Do not overthink the whole lap. "
                f"Pick one turn, and ask me for the exact fix."
            )
            return self._post_process_response(line)

        explicit_turn = self._find_turn_in_track_knowledge(user_text, track_knowledge_packet)
        if explicit_turn and self._contains_any_phrase(t, ["how should i take", "how do i take", "tell me about", "talk me through", "how should i drive", "what should i do in", "what should i do through", "advice for", "advice on", "help with", "coach me", "walk me through"]):
            return self._turn_howto_from_track_knowledge(explicit_turn)

        if explicit_turn and any(k in t for k in ["what gear", "what should i use", "recommended gear"]):
            gear = explicit_turn.get("recommended_gear")
            if gear not in [None, "", 0]:
                ms = explicit_turn.get("min_speed_mph")
                brake = explicit_turn.get("peak_brake_pct")
                tail = []
                if ms not in [None, ""]:
                    tail.append(f"about {float(ms):.0f} minimum")
                if brake not in [None, ""] and float(brake) > 0.0:
                    tail.append(f"peak brake {float(brake):.0f} percent")
                tail_text = (" Baseline is " + ", ".join(tail) + ".") if tail else ""
                return self._post_process_response(f"Use about {gear} gear in {explicit_turn.get('name')}.{tail_text}")

        if explicit_turn and any(k in t for k in ["how much brake", "brake pressure", "peak brake", "max brake", "brake percentage", "brake percent", "how hard do i brake"]):
            brake = explicit_turn.get("peak_brake_pct")
            label = str(explicit_turn.get("brake_label") or "").strip()
            phase = self._phase_pct_words(explicit_turn.get("brake_on_phase"))
            if brake not in [None, ""]:
                try:
                    b = float(brake)
                    if b > 0.0:
                        return self._post_process_response(f"{explicit_turn.get('name')} wants about {b:.0f} percent peak brake. Use your brake marker and release feel, not percent-of-turn timing.")
                    return self._post_process_response(f"{explicit_turn.get('name')} is basically {label or 'a roll or lift corner'}; no meaningful brake pressure target.")
                except Exception:
                    pass

        if explicit_turn and any(k in t for k in ["what speed", "minimum speed", "min speed", "apex speed", "entry speed", "exit speed"]):
            entry_speed = explicit_turn.get("entry_speed_mph")
            min_speed = explicit_turn.get("min_speed_mph")
            exit_speed = explicit_turn.get("exit_speed_mph")
            refs = []
            if entry_speed not in [None, ""]:
                refs.append(f"entry about {float(entry_speed):.0f}")
            if min_speed not in [None, ""]:
                refs.append(f"minimum about {float(min_speed):.0f}")
            if exit_speed not in [None, ""]:
                refs.append(f"exit about {float(exit_speed):.0f}")
            if refs:
                return self._post_process_response(f"{explicit_turn.get('name')}: " + ", ".join(refs) + ".")
        return None

    def _parse_progression_packet(self, packet):
        try:
            if isinstance(packet, dict):
                return packet
            return json.loads(str(packet or "{}"))
        except Exception:
            return {}

    def _progression_stage_label(self, value):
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

    def _progression_turn_match(self, user_text, weak_turns):
        norm = self._normalize_query_text(user_text)
        explicit = re.search(r"(?:turn\s*|t\s*)(\d+[a-zA-Z]?)", norm)
        aliases = set()
        if explicit:
            aliases = {f"turn {explicit.group(1)}", f"turn{explicit.group(1)}", f"t{explicit.group(1)}"}
        for blob in list(weak_turns or []):
            if not isinstance(blob, dict):
                continue
            name = str(blob.get("turn") or "").strip()
            if not name:
                continue
            name_lower = name.lower()
            name_aliases = self._build_turn_aliases(name)
            if aliases and aliases.intersection(name_aliases):
                return blob
            if name_lower in norm:
                return blob
        return None


    def _progression_format_session_summary(self, session, prefix="Session"):
        if not isinstance(session, dict):
            return None
        label = str(session.get("label") or session.get("session_type") or prefix).strip() or prefix
        best = session.get("best_lap_seconds")
        avg = session.get("avg_lap_seconds")
        med = session.get("median_lap_seconds")
        valid = int(session.get("valid_lap_count") or 0)
        inc = int(session.get("incidents_total") or 0)
        weak = session.get("weak_turn") if isinstance(session.get("weak_turn"), dict) else None
        bits = [f"{label}:"]
        if best not in [None, ""]:
            bits.append(f"best {self.format_time_readout(best)}")
        if avg not in [None, ""]:
            bits.append(f"average {self.format_time_readout(avg)}")
        elif med not in [None, ""]:
            bits.append(f"median {self.format_time_readout(med)}")
        if valid:
            bits.append(f"{valid} usable laps")
        if weak and weak.get("turn"):
            try:
                bits.append(f"main loss {weak.get('turn')} at {float(weak.get('avg_loss') or 0.0):.3f}s")
            except Exception:
                bits.append(f"main loss {weak.get('turn')}")
        if inc:
            bits.append(f"{inc} incidents")
        return ", ".join(bits) + "."

    def _progression_type_session(self, pkt, session_type):
        blob = pkt.get("last_sessions_by_type") or {}
        if not isinstance(blob, dict):
            return None
        keys = [session_type]
        if session_type == "qualify":
            keys += ["qual", "qualifying"]
        for key in keys:
            row = blob.get(key)
            if isinstance(row, dict):
                return row
        return None

    def _progression_answer_worst_three(self, pkt):
        worst = [w for w in (pkt.get("worst_3_turns") or pkt.get("weak_turns") or []) if isinstance(w, dict)][:3]
        if not worst:
            return None
        ordinals = ["First", "Second", "Third"]
        bits = []
        for i, w in enumerate(worst, 1):
            turn = str(w.get("turn") or f"Turn {i}")
            try:
                avg = f"about {delta_to_speech(float(w.get('avg_loss') or 0.0))} average"
            except Exception:
                avg = "a repeat loss"
            worst_blob = w.get("worst") if isinstance(w.get("worst"), dict) else {}
            tail = ""
            if worst_blob:
                lbl = str(worst_blob.get("session_label") or "a recent session").strip() or "a recent session"
                # Voice-safe radio wording. Exact archive date/time remains visible
                # in UI/logs; the radio only needs the useful context.
                lbl = re.sub(r"\s+\d{1,2}/\d{1,2}\s+\d{1,2}:\d{2}", "", lbl).strip() or "a recent session"
                lbl = re.sub(r"\bLone\s+Qualify\b", "lone qualifying", lbl, flags=re.IGNORECASE)
                lbl = re.sub(r"\bQualify\b", "qualifying", lbl, flags=re.IGNORECASE)
                lap = worst_blob.get("lap")
                try:
                    loss = float(worst_blob.get("loss") or 0.0)
                    if lap not in [None, "", "--"]:
                        tail = f" Worst was {lbl}, lap {lap}, at {delta_to_speech(loss)}."
                    else:
                        tail = f" Worst was {lbl}, at {delta_to_speech(loss)}."
                except Exception:
                    if lap not in [None, "", "--"]:
                        tail = f" Worst was {lbl}, lap {lap}."
                    else:
                        tail = f" Worst was {lbl}."
            label = ordinals[i - 1] if i - 1 < len(ordinals) else f"Number {i}"
            bits.append(f"{label}, {turn}: {avg}.{tail}".strip())
        return "Last five sessions. " + " ".join(bits) + " Ask about one turn and I’ll give the fix."

    def _progression_answer_pace_window(self, pkt):
        pace = pkt.get("pace_window") if isinstance(pkt.get("pace_window"), dict) else {}
        bests = [x for x in (pkt.get("last_five_best_laps") or []) if isinstance(x, dict)]
        bits = []
        if bests:
            parts = []
            for b in bests[-5:]:
                label = str(b.get("session_type") or b.get("label") or "Session")
                best = b.get("best_lap_seconds")
                if best not in [None, ""]:
                    parts.append(f"{label} {self.format_time_readout(best)}")
            if parts:
                bits.append("Best laps: " + ", ".join(parts) + ".")
        if pace:
            pw = []
            if pace.get("best_lap_seconds") not in [None, ""]:
                pw.append(f"window best {self.format_time_readout(pace.get('best_lap_seconds'))}")
            if pace.get("average_lap_seconds") not in [None, ""]:
                pw.append(f"average {self.format_time_readout(pace.get('average_lap_seconds'))}")
            if pace.get("median_lap_seconds") not in [None, ""]:
                pw.append(f"median {self.format_time_readout(pace.get('median_lap_seconds'))}")
            if pace.get("usable_laps"):
                pw.append(f"{int(pace.get('usable_laps') or 0)} usable laps")
            if pace.get("trend"):
                pw.append(str(pace.get("trend")))
            if pw:
                bits.append("Pace window: " + ", ".join(pw) + ".")
        return " ".join(bits) if bits else None

    def _answer_progression_query(self, user_text, progression_packet):
        pkt = self._parse_progression_packet(progression_packet)
        if not pkt:
            return None
        t = self._normalize_query_text(user_text)
        weak_turns = list(pkt.get("weak_turns") or pkt.get("worst_3_turns") or [])
        worst3 = [w for w in (pkt.get("worst_3_turns") or weak_turns) if isinstance(w, dict)][:3]
        notes = [n for n in (pkt.get("progression_notes") or []) if isinstance(n, dict)]
        next_focus = str(pkt.get("next_focus") or "").strip()
        coaching_emphasis = str(pkt.get("coaching_emphasis") or "").strip()
        combo_sessions = int(pkt.get("combo_sessions") or pkt.get("recent_session_count") or 0)
        turn_match = self._progression_turn_match(user_text, worst3 or weak_turns)

        def _fix_phrase(stage_text):
            stage_text = str(stage_text or "").strip().lower()
            mapping = {
                "entry over-slowing": "Brake clean, release earlier, and let the car roll to apex.",
                "brake timing": "Move the brake reference in small steps and keep the release smooth.",
                "brake release": "Trail it in lightly, then bleed off before throttle.",
                "mid-corner speed": "Trust the minimum speed and stop adding extra steering.",
                "rotation": "Get the car turned once, then open your hands.",
                "exit timing": "Wait for rotation, then commit to throttle without pinching exit.",
                "late exit": "Open the wheel sooner and get back to power earlier.",
            }
            return mapping.get(stage_text, "Fix one phase first, then ask for speed.")

        if any(k in t for k in ["last five", "last 5", "best laps", "pace window", "pace across", "average pace", "avg pace", "my pace"]):
            ans = self._progression_answer_pace_window(pkt)
            if ans:
                return ans

        if any(k in t for k in ["worst 3", "worst three", "worst turns", "weakest turns", "bad turns", "where am i losing", "where do i lose"]):
            ans = self._progression_answer_worst_three(pkt)
            if ans:
                return ans

        if any(k in t for k in ["last race", "previous race"]):
            row = self._progression_type_session(pkt, "race")
            ans = self._progression_format_session_summary(row, "Last race")
            return ans or "I do not have a saved race for this combo yet."

        if any(k in t for k in ["last practice", "previous practice"]):
            row = self._progression_type_session(pkt, "practice")
            ans = self._progression_format_session_summary(row, "Last practice")
            return ans or "I do not have a saved practice for this combo yet."

        if any(k in t for k in ["last qualifying", "last qualify", "last qual", "previous qual"]):
            row = self._progression_type_session(pkt, "qualify")
            ans = self._progression_format_session_summary(row, "Last qualifying")
            return ans or "I do not have a saved qualifying session for this combo yet."

        if any(k in t for k in ["compared to last race", "compare to last race", "versus last race", "vs last race"]):
            race = self._progression_type_session(pkt, "race")
            pace = pkt.get("pace_window") if isinstance(pkt.get("pace_window"), dict) else {}
            if not race:
                return "I do not have a saved last race for this combo yet."
            bits = [self._progression_format_session_summary(race, "Last race") or "Last race is saved."]
            if pace.get("trend"):
                bits.append(f"Across the last five, pace trend is {pace.get('trend')}.")
            if worst3:
                bits.append(f"Current repeat focus is {worst3[0].get('turn')}.")
            return " ".join(bits[:3])

        if turn_match and any(k in t for k in ["constantly", "usually", "keep", "repeating", "average", "across sessions", "all sessions"]):
            turn = str(turn_match.get("turn") or "that turn")
            try:
                avg = float(turn_match.get("avg_loss") or 0.0)
                msg = f"Across the last five sessions, {turn} is costing about {avg:.3f}s on average."
            except Exception:
                msg = f"Across the last five sessions, {turn} is one of the repeat losses."
            rc = self._progression_stage_label(turn_match.get("root_cause"))
            vv = self._progression_stage_label(turn_match.get("visible_loss"))
            if rc and rc != "unknown":
                msg += f" The repeat pattern is {rc}."
            elif vv and vv != "unknown":
                msg += f" The loss usually shows up in {vv}."
            msg += f" Ask me how to fix {turn} and I’ll give the corner plan."
            return msg

        if turn_match and any(k in t for k in ["how do i fix", "how should i fix", "what's the fix", "what is the fix", "how do i stop", "fix this turn"]):
            rc = self._progression_stage_label(turn_match.get("root_cause"))
            vv = self._progression_stage_label(turn_match.get("visible_loss"))
            stage = rc or vv
            if stage:
                return f"For {turn_match.get('turn')}, the repeat issue is {stage}. {_fix_phrase(stage)}"
            return f"{turn_match.get('turn')} is a repeat weak spot. Slow the corner down mentally and fix one phase at a time."

        if any(k in t for k in ["what did i fix", "what have i fixed", "did i fix", "what improved", "am i improving", "did i improve", "progress", "improvement"]):
            if notes:
                messages = [str(n.get("message") or "").strip() for n in notes if str(n.get("message") or "").strip()]
                if messages:
                    return " ".join(messages[:2])
            pace = pkt.get("pace_window") if isinstance(pkt.get("pace_window"), dict) else {}
            if pace.get("trend"):
                return f"Across the last five sessions, pace trend is {pace.get('trend')}."
            return next_focus or None

        if any(k in t for k in ["what do i usually do wrong", "what do i keep repeating", "what am i repeating", "my recurring issue", "my usual issue"]):
            bits = []
            if worst3:
                lead = worst3[0]
                bits.append(f"Your main repeat loss is {lead.get('turn')} at about {float(lead.get('avg_loss') or 0.0):.3f}s average.")
                rc = self._progression_stage_label(lead.get("root_cause"))
                if rc and rc != "unknown":
                    bits.append(f"The repeat pattern is {rc}.")
            if notes:
                bits.append(str(notes[0].get("message") or "").strip())
            return " ".join([b for b in bits if b]) or next_focus or None

        if any(k in t for k in ["coaching priority", "main priority", "what should i focus on next", "next session", "next focus", "what should i work on", "what do i need to fix"]):
            if coaching_emphasis:
                return coaching_emphasis
            if next_focus:
                return next_focus
            if worst3:
                return f"Start with {worst3[0].get('turn')}. That is the biggest last-five-session loss."
            return None

        if any(k in t for k in ["how am i trending", "trend", "am i getting faster", "am i faster"]):
            ans = self._progression_answer_pace_window(pkt)
            if ans:
                return ans
            return next_focus or None

        if any(k in t for k in ["memory", "driver memory", "what do you know about me here"]):
            ans = self._progression_answer_pace_window(pkt)
            wt = self._progression_answer_worst_three(pkt)
            if ans or wt:
                return " ".join([x for x in [ans, wt] if x])[:650]
            if combo_sessions <= 0:
                return "I do not have saved sessions for this combo yet."

        return None

    def _parse_weekend_engineer_packet(self, packet):
        try:
            if isinstance(packet, dict):
                return packet
            return json.loads(str(packet or '{}'))
        except Exception:
            return {}

    def _answer_weekend_engineer_query(self, user_text, weekend_engineer_packet):
        pkt = self._parse_weekend_engineer_packet(weekend_engineer_packet)
        if not pkt:
            return None
        t = self._normalize_query_text(user_text)
        weak_turns = list(pkt.get('weak_turns') or [])
        top_root = str(pkt.get('top_root_cause') or '').replace('_', ' ').strip()
        top_visible = str(pkt.get('top_visible_loss') or '').replace('_', ' ').strip()
        best_lap = pkt.get('best_lap_seconds')
        good_note = str(pkt.get('good_note') or '').strip()
        action_plan = [str(x).strip() for x in (pkt.get('action_plan') or []) if str(x).strip()]
        coaching_emphasis = str(pkt.get('coaching_emphasis') or '').strip()
        incidents_total = int(pkt.get('incidents_total') or 0)
        strongest_area = str(pkt.get('strongest_area') or '').strip()
        coaching_priority = str(pkt.get('coaching_priority') or '').strip()

        current_session_phrases = ['this race', 'current race', 'this session', 'current session', 'how did i do', 'how am i doing', 'debrief me', 'session summary', 'summarize the session', 'how did the session go']
        if any(k in t for k in current_session_phrases):
            bits = []
            if good_note:
                bits.append(good_note)
            if best_lap not in [None, '']:
                bits.append(f'Best lap was {self.format_time_readout(best_lap)}.')
            if weak_turns:
                try:
                    bits.append(f'Main current loss is {weak_turns[0]["turn"]} at about {float(weak_turns[0]["avg_loss"]):.3f}s average.')
                except Exception:
                    bits.append(f'Main current loss is {weak_turns[0].get("turn")}.')
            if coaching_priority:
                bits.append(coaching_priority)
            elif coaching_emphasis:
                bits.append(coaching_emphasis)
            elif top_root:
                bits.append(f'Recurring root cause is {top_root}.')
            if incidents_total:
                bits.append(f'Incidents: {incidents_total}.')
            return ' '.join(bits[:4]) if bits else None

        if any(k in t for k in ['what went well', 'what was good', 'what did i do well']):
            bits = []
            if good_note:
                bits.append(good_note)
            if strongest_area:
                bits.append(f'Strongest area was {strongest_area}.')
            if best_lap not in [None, '']:
                bits.append(f'Best lap was {self.format_time_readout(best_lap)}.')
            return ' '.join(bits[:3]) if bits else None

        if any(k in t for k in ['what went badly', 'what was bad', 'where did i lose', 'what did i mess up']):
            bits = []
            if weak_turns:
                try:
                    bits.append(f'Biggest loss was {weak_turns[0]["turn"]}, about {float(weak_turns[0]["avg_loss"]):.3f}s average.')
                except Exception:
                    bits.append(f'Biggest loss was {weak_turns[0].get("turn")}.')
            if top_root:
                bits.append(f'Root pattern was {top_root}.')
            if top_visible:
                bits.append(f'Visible loss showed up in {top_visible}.')
            return ' '.join(bits[:3]) if bits else None

        if any(k in t for k in ['action plan', 'top three things', 'next steps']):
            if action_plan:
                return ' '.join(action_plan[:3])
            if coaching_priority:
                return coaching_priority
            return coaching_emphasis or None

        return None

    def _answer_strategy_query(self, user_text, strategy_packet):
        pkt = self._parse_packet_obj(strategy_packet)
        if not pkt:
            return None
        t = self._normalize_query_text(user_text)
        headline = str(self._packet_get(pkt, "headline", default=None) or "").strip()
        short_plan = str(self._packet_get(pkt, "short_plan", default=None) or "").strip()
        fuel_status = str(self._packet_get(pkt, "fuel_status", default=None) or "").strip().lower()
        fuel_margin = self._safe_float_value(self._packet_get(pkt, "fuel_margin_laps", default=None), default=None)
        fuel_laps_left = self._safe_float_value(self._packet_get(pkt, "fuel_laps_left", default=None), default=None)
        laps_remaining = self._safe_float_value(self._packet_get(pkt, "laps_remaining", default=None), default=None)
        need_stop = self._safe_bool_value(self._packet_get(pkt, "need_stop", default=None))
        tire_age = self._safe_float_value(self._packet_get(pkt, "estimated_tire_age_laps", default=None), default=None)
        stint_phase = str(self._packet_get(pkt, "stint_phase", default=None) or "").strip().lower()
        urgency = str(self._packet_get(pkt, "urgency", default=None) or "").strip().lower()
        focus_turn = str(self._packet_get(pkt, "current_focus_turn", default=None) or "").strip()
        race_phase = str(self._packet_get(pkt, "race_phase", default=None) or "").strip().lower()
        result_mode = str(self._packet_get(pkt, "result_mode", default=None) or "").strip().lower()
        adaptation_reason = str(self._packet_get(pkt, "adaptation_reason", default=None) or "").strip().lower()
        position_delta = self._safe_float_value(self._packet_get(pkt, "position_delta", default=None), default=None)
        caution_active = self._safe_bool_value(self._packet_get(pkt, "caution_active", default=None))
        save_priority = str(self._packet_get(pkt, "save_priority", default=None) or "").strip().lower()
        push_priority = str(self._packet_get(pkt, "push_priority", default=None) or "").strip().lower()

        if any(k in t for k in ["pit window", "box this lap", "do we need to pit", "need a stop", "do i need to pit", "should i box", "should we box", "do i box this lap"]):
            if caution_active and need_stop is True:
                return "Under caution the stop becomes easier to take, but you are still short on fuel. Be ready to box when the lane is clean."
            if need_stop is True:
                return "You are short on fuel. Plan for a stop unless you save immediately."
            if need_stop is False and fuel_status == "comfortable":
                return "No clean need to box right now. Fuel is comfortable."
            if need_stop is False and fuel_status == "tight":
                return "No forced stop yet, but the fuel margin is tight. Keep the save switched on."
            return "I do not have a true pit window model yet. Right now the fuel picture still needs monitoring."

        if any(k in t for k in ["fuel margin", "do i need to save fuel", "save fuel", "can i push", "push or save", "fuel picture", "should i save", "can i lean on it", "can i attack", "fuel plan"]):
            bits = []
            if fuel_laps_left is not None:
                bits.append(f"Fuel projects to about {fuel_laps_left:.1f} laps")
            if laps_remaining is not None:
                bits.append(f"with {laps_remaining:.1f} to go")
            if fuel_margin is not None:
                bits.append(f"margin is {fuel_margin:+.1f} laps")
            if fuel_status == "short":
                bits.append("You need a save or a stop")
            elif fuel_status == "tight":
                bits.append("Short-save now")
            elif fuel_status == "comfortable":
                bits.append("You can push")
            return ". ".join(bits) + "." if bits else (short_plan or headline or None)

        if any(k in t for k in ["opening plan", "plan off the line", "pre race strategy", "brief me for strategy", "strategy for the start"]):
            line = StrategyEngineBuilder.build_pre_race_strategy_line(strategy_packet)
            return line or short_plan or headline or None

        if any(k in t for k in ["attack or bank it", "bank the result", "protect the result", "risk mode", "bring it home", "how do i bring this home"]):
            if result_mode == "bank_result":
                return "Bank the result. Protect the clean exits and do not force low-percentage moves."
            if result_mode == "attack_result":
                return "You still need to attack the result. Use the cleanest zones and keep the pressure on."
            if result_mode == "save_or_stop":
                return "Priority is fuel first. Save immediately or prepare to stop."
            if result_mode == "controlled_save":
                return "Controlled save right now. Stay tidy and do not waste the exits."
            if result_mode == "reset_under_caution":
                return "Use the caution to reset. Save what you can and prepare for the restart."
            return short_plan or headline or None

        if any(k in t for k in ["what changed", "why did the plan change", "what changed now", "why are we changing the plan", "what is the change"]):
            reason_map = {
                "caution_active": "The caution changed the race picture.",
                "fuel_short": "The fuel picture turned short.",
                "fuel_tight": "The fuel margin tightened up.",
                "protect_gain": "You have gained track position, so the plan shifts toward protecting it.",
                "recover_loss": "You still need to recover places, so the plan stays more aggressive.",
                "protect_front_position": "Track position near the front makes risk management more valuable now.",
                "blue_flag_context": "Traffic context is changing the decision-making right now.",
                "local_yellow": "A local yellow means the plan shifts toward risk-off decisions.",
                "stable_run": "The core race picture is stable; the plan has not swung dramatically.",
                "pre_green": "The race has not gone green yet, so the plan is still launch-first.",
            }
            base = reason_map.get(adaptation_reason, headline or short_plan or "The strategy picture is still forming.")
            if race_phase:
                base += f" Race phase is {race_phase.replace('_', ' ')}."
            return base

        if any(k in t for k in ["caution plan", "what if we get a caution", "under caution", "restart plan", "how does the caution change it", "what do i do on the restart"]):
            if caution_active:
                return "Under caution, reset the rhythm, save what you can, and be ready to switch back on for the restart."
            return "If a caution comes out, use it to reset the run, trim waste, and be ready to attack the restart cleanly."

        if any(k in t for k in ["mid race plan", "strategy update", "what's our race plan now", "what's the plan now", "what is the plan now", "strategy right now", "what's the strategy", "what is the strategy", "what's the plan", "what is the plan", "race plan", "stint plan", "late race plan", "closing plan", "end of race plan"]):
            line = StrategyEngineBuilder.build_mid_race_radio_line(strategy_packet)
            bits = [line, short_plan, f"Current live focus is {focus_turn}." if focus_turn else None]
            bits = [b for b in bits if b]
            return " ".join(bits[:3]) if bits else None

        if any(k in t for k in ["how old are the tires", "tire age", "stint age", "where are we in the stint", "what phase is the stint", "what part of the stint are we in"]):
            bits = []
            if tire_age is not None:
                bits.append(f"Tire age is about {int(tire_age)} laps")
            if stint_phase:
                bits.append(f"stint phase is {stint_phase}")
            if urgency:
                bits.append(f"urgency is {urgency}")
            return ". ".join(bits) + "." if bits else None

        if any(k in t for k in ["how risky should i be", "what's the risk level", "how aggressive should i be"]):
            bits = []
            if result_mode:
                bits.append(f"Mode is {result_mode.replace('_', ' ')}")
            if save_priority:
                bits.append(f"save priority is {save_priority}")
            if push_priority:
                bits.append(f"push priority is {push_priority}")
            if position_delta is not None:
                bits.append(f"position delta is {position_delta:+.0f}")
            return ". ".join(bits) + "." if bits else (short_plan or headline or None)

        return None

    def _parse_event_journal_packet(self, packet):
        try:
            if isinstance(packet, dict):
                return packet
            return json.loads(str(packet or "{}"))
        except Exception:
            return {}

    def _answer_event_journal_query(self, user_text, event_journal_packet):
        """Answer only explicit session/moment-memory questions.

        This deliberately does not answer turn how-to, baseline comparison, or
        current driving questions. Those existing PTT routes stay in front.
        """
        t = self._normalize_query_text(user_text)
        raw = str(user_text or "").lower()
        if not t:
            return None
        # Do not steal turn execution/baseline comparison questions.
        if re.search(r"\b(how|brake|gear|speed|throttle|line|apex|trail|compare|baseline)\b", raw) and re.search(r"\b(turn|corner|t\s*\d+)\b", raw):
            return None
        wants = self._contains_any_phrase(t, [
            "what happened", "what just happened", "what happened in that race", "what happened in this race",
            "race story", "session story", "tell me the story", "big moments", "key moments",
            "what were the moments", "what did valor see", "what did you see", "what should i review",
            "what do i review", "what should we review", "review first", "what mattered", "where did the race change",
            "did i fix anything", "did i improve anything", "what did i fix", "what went well", "what went bad",
        ])
        if not wants:
            return None
        pkt = self._parse_event_journal_packet(event_journal_packet)
        if not pkt or int(pkt.get("event_count") or 0) <= 0:
            return None
        key_moments = [m for m in (pkt.get("key_moments") or []) if isinstance(m, dict)]
        story = str(pkt.get("story_text") or "").strip()
        if self._contains_any_phrase(t, ["what should i review", "what do i review", "what should we review", "review first"]):
            review = [m for m in (pkt.get("film_room_moments") or []) if isinstance(m, dict)]
            if review:
                bits = []
                for m in review[:3]:
                    label = str(m.get("label") or m.get("kind") or "moment")
                    lap = m.get("lap")
                    turn = str(m.get("turn_name") or "").strip()
                    piece = label
                    if lap not in [None, "", "--"]:
                        piece += f" on lap {lap}"
                    if turn:
                        piece += f" at {turn}"
                    bits.append(piece)
                return "Review these first: " + "; ".join(bits) + "."
            return story or "I do not have a strong review moment logged yet. Give me a few more laps or open Film Room after the run."
        if self._contains_any_phrase(t, ["did i fix anything", "did i improve anything", "what did i fix", "what went well"]):
            positives = []
            for m in key_moments:
                ev = str(m.get("event") or "")
                if ev in {"target_fixed", "personal_best", "session_best", "fastest_lobby", "clean_opening", "pass_completed", "defense_held", "side_by_side_survived"}:
                    label = str(m.get("spoken_text") or m.get("candidate_text") or ev.replace("_", " "))
                    positives.append(label)
            if positives:
                return "Yes. " + " ".join(positives[:3])
            return "Nothing major logged as fixed yet. I have the session context, but I need a cleaner repeat or a completed target improvement before I call it progress."
        if story:
            return story
        if key_moments:
            bits = []
            for m in key_moments[-5:]:
                label = str(m.get("spoken_text") or m.get("candidate_text") or m.get("event") or "moment").strip()
                if label:
                    bits.append(label)
            if bits:
                return "Key moments: " + " ".join(bits[:5])
        return "I have the session journal running, but there is not enough meaningful race story logged yet."

    def _answer_packet_query(self, user_text, live_packet, pit_strategy_packet, fact_sheet, track_knowledge_packet=None, progression_packet=None, weekend_engineer_packet=None, event_journal_packet=None, strategy_packet=None, opponent_packet=None, rain_packet=None, track_name="the track"):
        for helper in [
            lambda: self._answer_event_journal_query(user_text, event_journal_packet),
            lambda: self._answer_weekend_engineer_query(user_text, weekend_engineer_packet),
            lambda: self._answer_progression_query(user_text, progression_packet),
            lambda: self._answer_strategy_query(user_text, strategy_packet),
            lambda: self._answer_track_walk_query(user_text, track_name, track_knowledge_packet),
            lambda: self._answer_opponent_query(user_text, live_packet, track_knowledge_packet=track_knowledge_packet, strategy_packet=strategy_packet, opponent_packet=opponent_packet),
            lambda: self._answer_packet_racecraft(user_text, live_packet, track_knowledge_packet=track_knowledge_packet, progression_packet=progression_packet, strategy_packet=strategy_packet, track_name=track_name),
            lambda: self._answer_rain_query(user_text, rain_packet, live_packet, track_knowledge_packet=track_knowledge_packet),
            lambda: self._answer_packet_weather(user_text, live_packet),
            lambda: self._answer_packet_target_time(user_text, live_packet, fact_sheet),
            lambda: self._answer_packet_damage(user_text, live_packet),
            lambda: self._answer_packet_fuel(user_text, pit_strategy_packet, live_packet),
            lambda: self._answer_packet_tires(user_text, pit_strategy_packet, live_packet),
            lambda: self._answer_packet_trends(user_text, live_packet),
            lambda: self._answer_packet_logistics(user_text, live_packet),
            lambda: self._answer_packet_traffic(user_text, live_packet),
            lambda: self._answer_packet_motivation(user_text),
        ]:
            answer = helper()
            if answer:
                return self._post_process_response(answer)
        return None

    def _post_process_response(self, text):
        if not text:
            return "Copy."

        cleaned = str(text).strip()
        rude = [
            "cut the chatter",
            "i'm your engineer, not a trivia desk",
            "im your engineer, not a trivia desk",
            "not a trivia desk",
        ]
        for bad in rude:
            cleaned = re.sub(re.escape(bad), "keep it on the session", cleaned, flags=re.IGNORECASE)

        replacements = {
            "open exit": "free up the steering on exit",
            "open the exit": "unwind the wheel earlier on exit",
        }
        for old, new in replacements.items():
            cleaned = re.sub(re.escape(old), new, cleaned, flags=re.IGNORECASE)

        cleaned = normalize_time_text_for_speech(cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned or "Copy."

    def _append_history(self, user_text, spoken_response):
        self.session_history.append({"role": "user", "content": user_text})
        self.session_history.append({"role": "assistant", "content": spoken_response})
        max_items = max(2, self.history_turns_to_keep * 2)
        self.session_history = self.session_history[-max_items:]

    def _serialize_lap_memory(self, lap_memory):
        safe = []
        for lap in lap_memory or []:
            if not isinstance(lap, dict):
                continue
            row = {}
            for key, value in lap.items():
                if key == "lap_df":
                    continue
                if isinstance(value, dict):
                    row[key] = json.loads(json.dumps(value, default=str))
                elif isinstance(value, (list, tuple)):
                    row[key] = json.loads(json.dumps(list(value), default=str))
                else:
                    row[key] = value
            safe.append(row)
        return safe

    def _film_room_mistake_response(self, packet):
        turn = packet.get("turn") or "this section"
        lap = packet.get("lap")
        replay_time = packet.get("replay_time")
        exact = str(packet.get("technique_exact") or packet.get("technique") or "").strip()
        diagnosis = str(packet.get("diagnosis") or packet.get("technique_synthesis") or packet.get("stage_chain_summary") or "").strip()
        phase = packet.get("frame_phase") or "this point"

        speed = packet.get("speed_mph")
        throttle = packet.get("throttle_pct")
        brake = packet.get("brake_pct")
        steer = packet.get("steering_deg")
        gear = packet.get("gear")

        base_speed = packet.get("baseline_speed_mph")
        base_throttle = packet.get("baseline_throttle_pct")
        base_brake = packet.get("baseline_brake_pct")
        base_steer = packet.get("baseline_steering_deg")
        base_gear = packet.get("baseline_gear") or packet.get("recommended_gear")
        brake_feedback = str(packet.get("brake_timing_feedback") or "").strip()

        pieces = ["Pause it there."]
        if lap not in [None, "--"]:
            if replay_time not in [None, "--"]:
                pieces.append(f"Lap {lap}, {turn}, {phase}.")
            else:
                pieces.append(f"Lap {lap}, {turn}, {phase}.")
        else:
            pieces.append(f"{turn}, {phase}.")

        cues = []
        try:
            if brake not in [None, "--"] and base_brake not in [None, "--"]:
                diff = float(brake) - float(base_brake)
                if diff >= 6.0:
                    cues.append("You still have too much brake in the car here.")
                elif diff <= -6.0:
                    cues.append("You are coming off the brake too early here.")
        except Exception:
            pass
        try:
            if throttle not in [None, "--"] and base_throttle not in [None, "--"]:
                diff = float(throttle) - float(base_throttle)
                if diff <= -6.0:
                    cues.append("You are waiting too long to carry throttle back into it.")
                elif diff >= 6.0:
                    cues.append("You are asking for throttle a bit too early here.")
        except Exception:
            pass
        try:
            if steer not in [None, "--"] and base_steer not in [None, "--"]:
                diff = abs(float(steer)) - abs(float(base_steer))
                if diff >= 0.06:
                    cues.append("You have more steering load in it than baseline.")
        except Exception:
            pass
        try:
            if speed not in [None, "--"] and base_speed not in [None, "--"]:
                diff = float(speed) - float(base_speed)
                if diff <= -2.0:
                    cues.append(f"You are giving away roughly {abs(diff):.1f} miles an hour here.")
                elif diff >= 2.0:
                    cues.append(f"You are arriving with roughly {diff:.1f} extra miles an hour here.")
        except Exception:
            pass

        if cues:
            pieces.append(" ".join(cues[:2]))
        elif diagnosis:
            pieces.append(diagnosis.rstrip('.') + '.')

        setup_bits = []
        try:
            if base_brake not in [None, "--"]:
                setup_bits.append(f"about {int(round(float(base_brake)))} percent brake")
        except Exception:
            pass
        try:
            if base_gear not in [None, "--", "", 0, "0"]:
                setup_bits.append(f"gear {int(float(base_gear))}")
        except Exception:
            pass
        if setup_bits:
            pieces.append("Baseline shape here is " + ", ".join(setup_bits) + ".")

        if exact:
            pieces.append(f"Main fix: {exact.rstrip('.')}.")
        elif brake_feedback:
            pieces.append(brake_feedback.rstrip('.') + '.')
        elif diagnosis:
            pieces.append(diagnosis.rstrip('.') + '.')
        return self._post_process_response(" ".join(pieces).strip())

    def _film_room_compare_response(self, packet):
        turn = packet.get("turn") or "this section"
        entry_loss = packet.get("entry_loss")
        mid_loss = packet.get("mid_loss")
        exit_loss = packet.get("exit_loss")
        exact = str(packet.get("technique_exact") or packet.get("technique") or "").strip()
        synth = str(packet.get("technique_synthesis") or packet.get("stage_chain_summary") or "").strip()
        brake_feedback = str(packet.get("brake_timing_feedback") or "").strip()

        ranked = []
        for label, value in [("entry", entry_loss), ("middle", mid_loss), ("exit", exit_loss)]:
            try:
                ranked.append((float(value), label))
            except Exception:
                continue
        ranked.sort(reverse=True)

        pieces = [f"Compared to baseline in {turn},"]
        if ranked:
            if len(ranked) == 1:
                pieces.append(f"most of the give-up is on {ranked[0][1]}.")
            else:
                pieces.append(f"most of the give-up starts on {ranked[0][1]}, then carries into {ranked[1][1]}.")
        if synth:
            pieces.append(synth.rstrip('.') + '.')
        if exact:
            pieces.append(f"Big fix is {exact.rstrip('.')}.")
        elif brake_feedback:
            pieces.append(brake_feedback.rstrip('.') + '.')
        return self._post_process_response(" ".join(pieces).strip())

    def _find_turn_name_in_film_room_semantics(self, text, packet):
        pkt = self._parse_packet_obj(packet)
        turn_map = pkt.get("turn_semantics_map") or {}
        if not isinstance(turn_map, dict):
            return None
        t_lower = str(text or "").lower()
        m = re.search(r"(?:turn\s*|corner\s*|t\s*)(\d+[a-zA-Z]?)", t_lower)
        query_aliases = set()
        if m:
            idx = m.group(1).lower()
            query_aliases = {f"turn {idx}", f"t{idx}", f"turn{idx}", idx}
        for name in turn_map.keys():
            aliases = self._build_turn_aliases(str(name))
            if query_aliases and query_aliases.intersection(aliases):
                return str(name)
        if query_aliases:
            return None
        return str(pkt.get("turn") or pkt.get("focused_turn") or "") or None

    def _film_room_repetition_response(self, packet, turn_name=None):
        pkt = self._parse_packet_obj(packet)
        turn_map = pkt.get("turn_semantics_map") or {}
        focused = pkt.get("focused_turn_semantics") or {}
        turn_name = turn_name or pkt.get("turn") or pkt.get("focused_turn")
        sem = dict(turn_map.get(turn_name) or focused or {})
        if not sem:
            return None
        count = sem.get("sample_count") or 0
        root = sem.get("repeated_root_cause") or sem.get("turn_repeated_root_cause") or "Unknown"
        stage = sem.get("repeated_visible_stage") or sem.get("turn_repeated_visible_stage") or "Unknown"
        avg_loss = sem.get("avg_loss") or sem.get("turn_avg_loss")
        trend = sem.get("trend_label") or sem.get("turn_trend_label") or "stable"
        pieces = [f"In {turn_name},"]
        if count:
            pieces.append(f"you've shown this pattern across {int(count)} saved laps.")
        if root not in [None, "", "Unknown"]:
            pieces.append(f"The recurring root issue is {root}.")
        if stage not in [None, "", "Unknown"]:
            pieces.append(f"It usually shows up on {stage}.")
        if avg_loss not in [None, ""]:
            try:
                pieces.append(f"Average give-up there is about {delta_to_speech(float(avg_loss))}.")
            except Exception:
                pass
        if trend == "improving":
            pieces.append("Trend is improving.")
        elif trend == "worsening":
            pieces.append("Trend is getting worse.")
        return self._post_process_response(" ".join(pieces).strip())

    def _film_room_best_worst_response(self, packet, turn_name=None):
        pkt = self._parse_packet_obj(packet)
        turn_map = pkt.get("turn_semantics_map") or {}
        focused = pkt.get("focused_turn_semantics") or {}
        turn_name = turn_name or pkt.get("turn") or pkt.get("focused_turn")
        sem = dict(turn_map.get(turn_name) or focused or {})
        if not sem:
            return None
        best_lap = sem.get("best_turn_lap") or sem.get("turn_best_lap")
        best_loss = sem.get("best_turn_loss") or sem.get("turn_best_loss")
        worst_lap = sem.get("worst_turn_lap") or sem.get("turn_worst_lap")
        worst_loss = sem.get("worst_turn_loss") or sem.get("turn_worst_loss")
        root = sem.get("repeated_root_cause") or sem.get("turn_repeated_root_cause") or "Unknown"
        pieces = [f"For {turn_name},"]
        if best_lap not in [None, ""] and best_loss not in [None, ""]:
            try:
                pieces.append(f"best example was lap {best_lap} with about {delta_to_speech(float(best_loss))} given away.")
            except Exception:
                pieces.append(f"best example was lap {best_lap}.")
        if worst_lap not in [None, ""] and worst_loss not in [None, ""]:
            try:
                pieces.append(f"Worst was lap {worst_lap} at about {delta_to_speech(float(worst_loss))}.")
            except Exception:
                pieces.append(f"Worst was lap {worst_lap}.")
        if root not in [None, "", "Unknown"]:
            pieces.append(f"The repeated pattern between them is {root}.")
        return self._post_process_response(" ".join(pieces).strip())


    def _answer_film_room_packet_query(self, user_text, film_room_packet):
        packet = self._parse_packet_obj(film_room_packet)
        if not packet:
            return None

        t = (user_text or "").lower()
        mode = str(packet.get("mode", "")).lower()

        wants_compare = (("compare" in t or "comparison" in t or "versus" in t or "vs" in t) and "baseline" in t)
        wants_mistake = any(p in t for p in [
            "what did i do wrong here", "what did i do wrong right here", "what am i doing wrong right here",
            "why am i slow right here", "whats wrong right here", "what's wrong right here", "what happened here",
            "talk me through what happened here", "take me through what happened here"
        ])
        wants_repetition = any(p in t for p in [
            "same mistake", "keep doing here", "keep repeating here", "recurring here", "do i always do this",
            "what do i keep doing", "what do i keep repeating", "what mistake do i keep making",
            "show me repeated bad exits", "show me repeated mistakes", "where do i keep missing"
        ])
        wants_best_worst = any(p in t for p in [
            "best and worst", "best vs worst", "compare my best and worst", "show me my bad exits",
            "show me repeated bad exits", "best exit", "worst exit", "compare the good and bad laps",
            "compare the clean and messy laps"
        ])
        wants_walkthrough = any(p in t for p in [
            "take me through this", "talk me through this", "walk me through this",
            "talk me through what happened", "take me through what happened",
            "walk me through this turn", "talk me through this turn", "take me through this turn",
            "walk me through this corner", "talk me through this corner", "take me through this corner",
        ])
        wants_where_loss = any(p in t for p in [
            "where am i losing time here", "where do i lose time here", "where is the time loss here",
            "what phase is wrong here", "what phase am i losing", "what part is hurting me here"
        ])
        wants_fix = any(p in t for p in [
            "what should i change here", "how do i fix this", "what is the fix here", "what should i fix here"
        ])
        explicit_semantics_turn = self._find_turn_name_in_film_room_semantics(t, packet)

        if any(p in t for p in ["what lap is this", "which lap is this", "what lap am i on"]):
            lap = packet.get("lap", "--")
            replay_time = packet.get("replay_time", "--")
            if replay_time not in [None, "--"]:
                return self._post_process_response(f"This is lap {lap} at {replay_time}.")
            return self._post_process_response(f"This is lap {lap}.")

        if any(p in t for p in ["what turn is this", "which turn is this", "what corner is this"]):
            turn = packet.get("turn") or packet.get("focused_turn") or "--"
            phase = packet.get("frame_phase") or "this point"
            return self._post_process_response(f"This is {turn}, and the frame is in {phase}.")

        if any(p in t for p in ["what camera is this", "which camera is this"]):
            camera = packet.get("camera") or "Replay"
            return self._post_process_response(f"Camera is {camera}.")

        if wants_walkthrough:
            compare = self._film_room_compare_response(packet)
            mistake = self._film_room_mistake_response(packet)
            turn = packet.get("turn") or packet.get("focused_turn") or "this section"
            phase = packet.get("frame_phase") or packet.get("phase") or "this point"
            pieces = [f"Here is the walkthrough for {turn} at {phase}."]
            if compare:
                pieces.append(str(compare).strip())
            elif mistake:
                pieces.append(str(mistake).strip())
            framework = self._corner_framework_response(packet.get("turn") or packet.get("focused_turn"), packet, film_room=True)
            if framework:
                pieces.append(str(framework).strip())
            return self._post_process_response(" ".join([p for p in pieces if p]).strip())

        if any(k in t for k in ["how should i take", "how do i take", "how should i drive", "walk me through", "talk me through"]) and any(k in t for k in ["turn", "corner", "this", "here", "section"]):
            framework = self._corner_framework_response(packet.get("turn") or packet.get("focused_turn"), packet, film_room=True)
            if framework:
                return framework

        if any(k in t for k in ["trail brake", "trail braking", "what gear", "what throttle", "when throttle", "what brake", "what steering", "entry speed", "minimum speed", "apex speed", "exit speed"]):
            framework = self._corner_framework_response(packet.get("turn") or packet.get("focused_turn"), packet, film_room=True)
            if framework:
                return framework

        if wants_repetition:
            repeat_resp = self._film_room_repetition_response(packet, explicit_semantics_turn)
            if repeat_resp:
                return repeat_resp

        if wants_best_worst:
            bw_resp = self._film_room_best_worst_response(packet, explicit_semantics_turn)
            if bw_resp:
                return bw_resp

        if wants_where_loss:
            compare = self._film_room_compare_response(packet)
            if compare:
                return compare
            return self._film_room_mistake_response(packet)

        if wants_fix:
            framework = self._corner_framework_response(packet.get("turn") or packet.get("focused_turn"), packet, film_room=True)
            if framework:
                return framework
            return self._film_room_mistake_response(packet)

        if mode == "pause_analysis" or wants_compare or wants_mistake:
            if wants_compare:
                return self._film_room_compare_response(packet)
            return self._film_room_mistake_response(packet)

        if mode in {"guided_debrief", "film_room_summary"} or any(p in t for p in [
            "guided debrief", "debrief the race", "story of the race", "run the guided debrief",
            "show my worst turn", "show my mistakes", "biggest mistakes", "worst turn", "best lap",
            "race summary", "session summary", "summarize the race", "summarize the session"
        ]):
            start_pos = packet.get("start_position")
            finish_pos = packet.get("finish_position")
            net = packet.get("net_positions")
            best_lap = packet.get("best_lap")
            worst_turn = packet.get("most_lost_turn")
            root = packet.get("root_cause_trend")
            incidents = packet.get("incidents")
            lap_count = packet.get("lap_count")
            clean_laps = packet.get("clean_laps")
            best_loss = packet.get("best_lap_turn")
            top_three = packet.get("top_loss_turns") or []

            is_summary_mode = mode == "film_room_summary" or any(p in t for p in [
                "race summary", "session summary", "summarize the race", "summarize the session"
            ])

            if is_summary_mode:
                story = ["Here comes the session summary."]
                if start_pos not in [None, "--"] and finish_pos not in [None, "--"]:
                    opening = f"You rolled off from P{start_pos} and came home P{finish_pos}."
                    if net not in [None, "--", ""]:
                        opening += f" Net {net} positions."
                    story.append(opening)
                elif finish_pos not in [None, "--"]:
                    story.append(f"You finished P{finish_pos}.")
                if best_lap not in [None, "--"]:
                    story.append(f"Best lap was {best_lap}.")
                if lap_count not in [None, "--"]:
                    line = f"You logged {lap_count} analyzed laps"
                    if clean_laps not in [None, "--"]:
                        line += f", with {clean_laps} clean."
                    line += "."
                    story.append(line)
                if worst_turn not in [None, "--"]:
                    story.append(f"The biggest time drain across the run was {worst_turn}.")
                repeated = packet.get("repeated_mistakes") or []
                if repeated:
                    top = repeated[0]
                    if isinstance(top, dict) and top.get("turn"):
                        story.append(f"Most repeated weak pattern was {top.get('turn')} with {top.get('root_cause', 'Unknown')}.")
                if incidents not in [None, "--"]:
                    story.append(f"Incidents ended at {incidents}.")
                return self._post_process_response(" ".join(story).strip())

            story = ["Here is the coach debrief."]
            if start_pos not in [None, "--"] and finish_pos not in [None, "--"]:
                story.append(f"You went from P{start_pos} to P{finish_pos}.")
            elif finish_pos not in [None, "--"]:
                story.append(f"You finished P{finish_pos}.")
            if net not in [None, "--", ""]:
                story.append(f"Net positions {net}.")
            if lap_count not in [None, "--"]:
                line = f"Logged {lap_count} analyzed laps"
                if clean_laps not in [None, "--"]:
                    line += f", {clean_laps} of them clean."
                else:
                    line += "."
                story.append(line)
            if best_lap not in [None, "--"]:
                if best_loss not in [None, "--"]:
                    story.append(f"Best lap was {best_lap}, and the strongest lap still pointed at {best_loss}.")
                else:
                    story.append(f"Best lap was {best_lap}.")
            if worst_turn not in [None, "--"]:
                story.append(f"The main loss point was {worst_turn}.")
            if root not in [None, "--", "Unknown"]:
                story.append(f"Root trend was {root}.")
            repeated = packet.get("repeated_mistakes") or []
            if repeated:
                top = repeated[0]
                if isinstance(top, dict) and top.get("turn"):
                    story.append(f"The repeated weak pattern stayed around {top.get('turn')}.")
            if top_three:
                labels = []
                for item in top_three[:3]:
                    if isinstance(item, dict):
                        turn = item.get("turn")
                        loss = item.get("avg_loss")
                        if turn:
                            try:
                                labels.append(f"{turn} ({delta_to_speech(float(loss))})")
                            except Exception:
                                labels.append(str(turn))
                if labels:
                    story.append("Top loss turns were " + ", ".join(labels) + ".")
            if incidents not in [None, "--"]:
                story.append(f"Incidents ended at {incidents}.")
            return self._post_process_response(" ".join(story).strip())

        return None


    def _trim_to_sentence_limit(self, text, max_sentences=3):
        cleaned = str(text or "").strip()
        if not cleaned:
            return "Copy."
        parts = re.split(r'(?<=[.!?])\s+', cleaned)
        kept = []
        for part in parts:
            part = part.strip()
            if not part:
                continue
            kept.append(part)
            if len(kept) >= max_sentences:
                break
        return " ".join(kept).strip() or cleaned

    def _condense_lap_history(self, lap_memory, keep):
        return json.dumps(self._serialize_lap_memory(lap_memory[-keep:] if lap_memory else []), default=str)

    def _build_live_system_prompt(self, *, category, track_name, baseline_loaded, live_packet, focus_packet, all_turn_packet, pit_strategy_packet, fact_sheet, track_knowledge_packet, progression_packet, weekend_engineer_packet, strategy_packet, opponent_packet=None, rain_packet=None, history_context=None):
        category = str(category or "racing")
        response_rule = "Keep the reply to one or two short sentences."
        live_context = live_packet
        focus_context = focus_packet
        turn_context = all_turn_packet
        pit_context = pit_strategy_packet
        fact_context = fact_sheet
        history_block = history_context
        knowledge_context = track_knowledge_packet
        progression_context = progression_packet
        weekend_context = weekend_engineer_packet
        strategy_context = strategy_packet
        opponent_context = opponent_packet or OpponentModelBuilder.build_packet(live_packet=live_packet, track_knowledge_packet=track_knowledge_packet, strategy_packet=strategy_packet)
        rain_context = rain_packet or RainIntelligenceBuilder.build_packet(track_name=track_name, live_packet=live_packet, track_knowledge_packet=track_knowledge_packet, strategy_packet=strategy_packet)

        if category == "track_walk":
            response_rule = "If the driver asks for the whole lap, you may use up to six concise sentences. Use real turn references from the track knowledge packet."
            pit_context = "Only mention pit strategy if the driver explicitly asks."
        elif category == "track_turn":
            response_rule = "Keep the reply to two or three short engineer-like sentences. Use the verified turn packet and baseline facts."
            pit_context = "Only mention pit strategy if the driver explicitly asks."
        elif category == "traffic":
            response_rule = "Keep the reply to one or two short radio sentences."
            focus_context = "Use only if it directly helps explain racecraft context."
            turn_context = "Use only if a turn-specific traffic question comes up."
            fact_context = "Use only if needed."
            history_block = "Use only if needed."
        elif category == "fuel":
            response_rule = "Keep the reply to one or two short radio sentences and prioritize the strategy packet."
            focus_context = "Use only if it directly affects the answer."
            turn_context = "Use only if it directly affects the answer."
            fact_context = "Use only if needed."
            history_block = "Use only if needed."
        elif category == "weather":
            response_rule = "Keep the reply to one or two short radio sentences and only use verified weather/live packet facts. Be explicit about current wetness versus not having a real forward forecast."
            focus_context = "Do not use unless directly relevant."
            turn_context = "Do not use unless directly relevant."
            pit_context = "Use only if it directly affects the answer."
            fact_context = "Use only if needed."
            history_block = "Use only if needed."
        elif category == "motivation":
            response_rule = "Keep the reply to one or two short motivating engineer-style sentences."
            turn_context = "Use only if it helps keep the message grounded."
            pit_context = "Use only if it helps keep the message grounded."
            fact_context = "Use only if it helps keep the message grounded."
            history_block = "Use only if it helps keep the message grounded."
        elif category == "progression":
            response_rule = "Keep the reply to two or three short coach-like sentences and use the progression packet directly."
            pit_context = "Use only if it directly supports the answer."
            turn_context = "Use only if it directly supports the answer."
        elif category == "weekend_engineer":
            response_rule = "Keep the reply to two or three short weekend-engineer sentences. Prioritize the weekend engineer packet and progression packet."
            pit_context = "Use only if it directly supports the answer."
            turn_context = "Use only if it directly supports the answer."
        elif category == "strategy":
            response_rule = "Keep the reply to one or two short strategy-engineer sentences. Prioritize the strategy packet and be honest if a true pit window is not modeled yet."
            focus_context = "Use only if it helps explain the current plan."
            turn_context = "Use only if it helps explain the current focus turn."
            history_block = "Use only if it directly sharpens the answer."
        elif category == "target_time":
            response_rule = "Keep the reply to one or two short engineer-style sentences and prioritize pace and target facts."
            pit_context = "Use only if it directly affects the answer."
            history_block = "Use only if needed."
        else:
            response_rule = "Keep the reply to two short engineer-like sentences unless a track explanation truly needs a third."

        return f"""
    You are Valor, an elite iRacing race engineer.
    Return strict JSON only: {{"spoken_response":"text"}}

    Verified session context:
    Track: {track_name}
    Baseline loaded: {baseline_loaded}
    Driver request category: {category}

    Live race status:
    {live_context}

    Active coaching packet:
    {focus_context}

    Last-lap turn timing packet:
    {turn_context}

    Pit strategy packet:
    {pit_context}

    Verified baseline facts:
    {fact_context}

    Track knowledge packet:
    {knowledge_context}

    Driver progression packet:
    {progression_context}

    Weekend engineer packet:
    {weekend_context}

    Strategy packet:
    {strategy_context}

    Opponent model packet:
    {opponent_context}

    Rain intelligence packet:
    {rain_context}

    Recent lap memory:
    {history_block}

    Rules:
    1. Stay strictly within race engineering, telemetry, strategy, weather, motivation, traffic, replay, or lap execution.
    2. If the request is about the track or a turn, assume the driver wants real coaching about line, brake timing, rotation, minimum speed, steering release, throttle timing, and gear where available.
    3. Use the verified turn packet and baseline facts when they are available. Do not invent numbers.
    4. If baseline data is missing, say that clearly and answer with only what live telemetry supports.
    5. {response_rule}
    6. Track and turn questions are high priority. Give direct coaching, not generic advice.
    7. Never answer celebrity, trivia, politics, or unrelated outside-world questions.
    8. Use human engineer phrasing. Avoid robotic wording.
    9. If the driver asks a simple status question, answer that directly before adding anything else.
    10. If the driver name is available, you may use it sparingly, but do not overdo it.
    11. For turn advice, distinguish the main visible loss from the root cause when the packet supports it.
    12. Limit the answer to what is useful over the radio right now.
    13. If the driver asks about recurring habits, improvement, mastery, or next-session focus, use the progression packet directly.
    14. If the driver asks for a session summary, top three actions, what went well, what went badly, or a weekend engineer take, use the weekend engineer packet directly.
    15. If the driver asks who matters, who is the threat, who to attack, or where pressure is highest, use the opponent model packet directly and do not pretend you have corner-by-corner opponent telemetry if you do not.
    16. If the driver asks about rain, wetness, changing conditions, wet driving adjustments, or whether the dry baseline still applies, use the rain intelligence packet directly and be honest about what is current state versus true forecast.
    17. Road-course turn/coaching fallback safety: answer in this order when the packets support it — brake, trail/release, gear, speed, throttle, memory/progression, then one main fix. Do not give broad generic advice.
    18. If the driver asks what they did wrong, where they are losing time, or to compare to baseline, and no fresh driver-vs-baseline turn packet is available, say that one more clean lap is needed before diagnosing driver mistakes. Baseline-only how-to guidance is allowed, but label it as baseline guidance.
    """

    def query_llm(
        self,
        user_text,
        track_name,
        baseline_loaded,
        live_packet,
        focus_packet,
        all_turn_packet,
        pit_strategy_packet,
        fact_sheet,
        track_knowledge_packet=None,
        progression_packet=None,
        weekend_engineer_packet=None,
        event_journal_packet=None,
        strategy_packet=None,
        opponent_packet=None,
        rain_packet=None,
        lap_memory=None,
        film_room_state=False,
        film_room_packet=None,
        intent_hint=None,
    ):
        if not self.text_proxy_url and not self.client:
            return {"spoken_response": "Text proxy unavailable."}

        has_ctx = film_room_state or baseline_loaded or ("active" in str(focus_packet).lower() and "no active" not in str(focus_packet).lower()) or bool(film_room_packet)
        if film_room_state:
            intent = self.classify_film_room_intent(user_text, has_packet=bool(film_room_packet))
            if not intent.get("allowed", False) and intent.get("response_override"):
                return {"spoken_response": intent["response_override"]}
            film_room_direct = self._answer_film_room_packet_query(user_text, film_room_packet)
            if film_room_direct:
                self._append_history(user_text, film_room_direct)
                return {"spoken_response": film_room_direct}
        else:
            intent = intent_hint if isinstance(intent_hint, dict) else self.classify_intent(user_text, has_context=has_ctx)
            if not intent.get("allowed", False) and intent.get("response_override"):
                return {"spoken_response": intent["response_override"]}

        if not film_room_state:
            packet_answer = self._answer_packet_query(user_text, live_packet, pit_strategy_packet, fact_sheet, track_knowledge_packet=track_knowledge_packet, progression_packet=progression_packet, weekend_engineer_packet=weekend_engineer_packet, event_journal_packet=event_journal_packet, strategy_packet=strategy_packet, opponent_packet=opponent_packet, rain_packet=rain_packet, track_name=track_name)
            if packet_answer:
                self._append_history(user_text, packet_answer)
                return {"spoken_response": packet_answer}

        category = str(intent.get("category") or ("film_room" if film_room_state else "racing"))
        if film_room_state:
            history_context = self._condense_lap_history(lap_memory, self.film_room_lap_memory_to_keep)
            system_prompt = self._build_film_room_system_prompt(
                track_name,
                baseline_loaded,
                live_packet,
                focus_packet,
                all_turn_packet,
                pit_strategy_packet,
                fact_sheet,
                history_context,
                json.dumps(film_room_packet, default=str) if isinstance(film_room_packet, dict) else str(film_room_packet),
            )
            max_tokens = max(self.max_tokens, self.film_room_max_tokens)
            max_sentences = None
        else:
            if category == "track_walk":
                lap_keep = 3
                max_tokens = max(self.ptt_max_tokens, 260)
                max_sentences = 8
            elif category == "track_turn":
                lap_keep = 6
                max_tokens = max(self.ptt_max_tokens, 160)
                max_sentences = 3
            elif category == "progression":
                lap_keep = 5
                max_tokens = max(self.ptt_max_tokens, 150)
                max_sentences = 3
            elif category == "weekend_engineer":
                lap_keep = 5
                max_tokens = max(self.ptt_max_tokens, 170)
                max_sentences = 3
            elif category == "strategy":
                lap_keep = 4
                max_tokens = max(self.ptt_max_tokens, 150)
                max_sentences = 2
            elif category in {"traffic", "fuel", "weather", "target_time", "motivation", "session_control"}:
                lap_keep = 3
                max_tokens = max(90, min(130, self.ptt_max_tokens))
                max_sentences = 2
            else:
                lap_keep = 4
                max_tokens = max(self.ptt_max_tokens, 130)
                max_sentences = 3
            history_context = self._condense_lap_history(lap_memory, lap_keep)
            system_prompt = self._build_live_system_prompt(
                category=category,
                track_name=track_name,
                baseline_loaded=baseline_loaded,
                live_packet=live_packet,
                focus_packet=focus_packet,
                all_turn_packet=all_turn_packet,
                pit_strategy_packet=pit_strategy_packet,
                fact_sheet=fact_sheet,
                track_knowledge_packet=track_knowledge_packet,
                progression_packet=progression_packet,
                weekend_engineer_packet=weekend_engineer_packet,
                strategy_packet=strategy_packet,
                opponent_packet=opponent_packet,
                rain_packet=rain_packet,
                history_context=history_context,
            )

        messages = [{"role": "system", "content": system_prompt}]
        turns_to_keep = self.film_room_history_turns_to_keep if film_room_state else self.history_turns_to_keep
        messages.extend(self.session_history[-(turns_to_keep * 2):])
        messages.append({"role": "user", "content": user_text})

        try:
            raw = self._query_backend_text_proxy(
                messages,
                max_tokens=max_tokens,
                film_room_state=film_room_state,
            )
            parsed = json.loads(raw)
            spoken = parsed.get("spoken_response", "Copy.")
            spoken = self._post_process_response(spoken)
            if not film_room_state and max_sentences:
                spoken = self._trim_to_sentence_limit(spoken, max_sentences=max_sentences)

            if self.use_driver_name and self.driver_name and "motivate" in user_text.lower():
                if not spoken.lower().startswith(self.driver_name.lower()):
                    spoken = f"{self.driver_name}, {spoken[0].lower() + spoken[1:]}" if spoken else f"{self.driver_name}, copy."

            self._append_history(user_text, spoken)
            return {"spoken_response": spoken}

        except Exception:
            fallback = "Copy. Ask me about the track, a turn, pace, fuel, weather, traffic, targets, or the replay." if not film_room_state else "Film room is up. Ask for the story of the race, your repeated mistakes, best versus worst turn examples, or what went wrong at this frame."
            fallback = self._post_process_response(fallback)
            self._append_history(user_text, fallback)
            return {"spoken_response": fallback}