"""
VALOR EVENT JOURNAL
Session-scoped moment memory for live triggers, radio flavor, Film Room bookmarks,
PTT "what happened" questions, debrief story, and selected progression patterns.

Scope guard:
- Does not read iRacing directly.
- Does not alter coaching, baseline comparison, PTT turn routing, or audio timing.
- main.py owns event detection; this module only records and summarizes events.
"""
from __future__ import annotations

import json
import os
import time
from collections import Counter
from typing import Any, Dict, List, Optional


class ValorEventJournal:
    SEVERITY_ORDER = {"debug": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}

    IMPORTANT_EVENTS = {
        "pit_initial_hello", "pit_idle_ready", "pit_idle_long", "pit_exit",
        "waiting_for_iracing", "app_update_available", "damage_detected",
        "back_grid_ready", "side_by_side_survived", "incident_reset",
        "long_battle_ended", "post_race_idle", "film_room_opened",
        "film_room_after_good_race", "film_room_after_bad_race",
        "lap_flavor", "target_fixed", "repeated_target_miss", "target_streak",
        "personal_best", "session_best", "fastest_lobby", "clean_opening",
        "recovery", "white_flag", "qual_result", "race_finish",
        "finish", "pass_completed", "defense_held", "defense_released",
    }

    FILM_ROOM_EVENT_PRIORITY = {
        "damage_detected": 18,
        "incident_reset": 21,
        "side_by_side_survived": 28,
        "long_battle_ended": 29,
        "pass_completed": 32,
        "defense_held": 34,
        "defense_released": 35,
        "target_fixed": 38,
        "repeated_target_miss": 39,
        "personal_best": 42,
        "session_best": 43,
        "fastest_lobby": 44,
        "clean_opening": 46,
        "qual_result": 50,
        "race_finish": 52,
        "finish": 52,
        "post_race_idle": 70,
    }

    LONG_TERM_PATTERN_EVENTS = {
        "damage_detected", "incident_reset", "side_by_side_survived", "long_battle_ended",
        "target_fixed", "repeated_target_miss", "personal_best", "session_best",
        "clean_opening", "pass_completed", "defense_held", "defense_released",
        "qual_result", "race_finish", "finish",
    }

    def __init__(self, config=None, file_path: Optional[str] = None):
        self.config = config
        self.session_uid = "startup"
        self.session_meta: Dict[str, Any] = {}
        self.events: List[Dict[str, Any]] = []
        self._last_event_key = ""
        self._last_event_at = 0.0
        self.file_path = file_path or self._default_path()
        self.enabled = bool(getattr(config, "EVENT_JOURNAL_ENABLED", True)) if config is not None else True
        self.persist = bool(getattr(config, "EVENT_JOURNAL_PERSIST_ENABLED", False)) if config is not None else False
        self.max_events = int(getattr(config, "EVENT_JOURNAL_MAX_EVENTS_PER_SESSION", 300) or 300) if config is not None else 300
        self.persist_min_severity = str(getattr(config, "EVENT_JOURNAL_PERSIST_MIN_SEVERITY", "medium") or "medium").lower()

    def _default_path(self):
        try:
            runtime_path = getattr(self.config, "runtime_path", None)
            name = str(getattr(self.config, "EVENT_JOURNAL_FILE", "valor_event_journal.jsonl") or "valor_event_journal.jsonl")
            if callable(runtime_path):
                return runtime_path(name)
        except Exception:
            pass
        try:
            base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
            folder = os.path.join(base, "Valor Sim Racing", "Valor")
            os.makedirs(folder, exist_ok=True)
            return os.path.join(folder, "valor_event_journal.jsonl")
        except Exception:
            return os.path.abspath("valor_event_journal.jsonl")

    def start_session(self, session_uid: Optional[str] = None, meta: Optional[Dict[str, Any]] = None, *, force: bool = False):
        uid = str(session_uid or "session").strip() or "session"
        if force or uid != self.session_uid:
            self.session_uid = uid
            self.events = []
            self._last_event_key = ""
            self._last_event_at = 0.0
        if isinstance(meta, dict):
            self.session_meta = self._safe_dict(meta, max_depth=1)
        return self.session_uid

    def _safe_scalar(self, value: Any):
        if value in [None, "", "--", "Unknown", "Unavailable"]:
            return None
        if isinstance(value, (str, int, float, bool)):
            return value
        try:
            return str(value)
        except Exception:
            return None

    def _safe_dict(self, data: Any, *, max_depth: int = 2):
        if max_depth < 0:
            return str(type(data).__name__)
        if not isinstance(data, dict):
            return {}
        out: Dict[str, Any] = {}
        for key, value in list(data.items())[:80]:
            k = str(key or "").strip()
            if not k or k.startswith("_"):
                continue
            if k in {"lap_df", "df", "baseline_df", "user_df", "audio", "root", "canvas"}:
                continue
            if isinstance(value, dict):
                out[k] = self._safe_dict(value, max_depth=max_depth - 1)
            elif isinstance(value, (list, tuple)):
                cleaned = []
                for item in list(value)[:12]:
                    if isinstance(item, dict):
                        cleaned.append(self._safe_dict(item, max_depth=max_depth - 1))
                    else:
                        cleaned.append(self._safe_scalar(item))
                out[k] = cleaned
            else:
                out[k] = self._safe_scalar(value)
        return out

    def _severity_rank(self, value: str) -> int:
        return int(self.SEVERITY_ORDER.get(str(value or "low").lower(), 1))

    def _infer_severity(self, event_name: str, context: Dict[str, Any]) -> str:
        event = str(event_name or "").lower()
        if event in {"damage_detected", "incident_reset", "race_finish", "finish", "qual_result"}:
            return "high"
        if event in {"target_fixed", "repeated_target_miss", "personal_best", "session_best", "fastest_lobby", "long_battle_ended", "side_by_side_survived", "pass_completed", "defense_held"}:
            return "medium"
        if event in {"waiting_for_iracing", "app_update_available", "pit_initial_hello", "pit_idle_ready", "pit_idle_long", "pit_exit"}:
            return "low"
        return "medium" if event in self.IMPORTANT_EVENTS else "low"

    def record_event(
        self,
        event_name: str,
        context: Optional[Dict[str, Any]] = None,
        *,
        category: str = "event",
        source: str = "main",
        severity: Optional[str] = None,
        spoken: Optional[bool] = None,
        spoken_text: Optional[str] = None,
        candidate_text: Optional[str] = None,
        accepted: Optional[bool] = None,
    ):
        if not self.enabled:
            return None
        event = str(event_name or "").strip().lower()
        if not event:
            return None
        ctx = self._safe_dict(context or {}, max_depth=2)
        now = time.time()
        sev = str(severity or self._infer_severity(event, ctx) or "low").lower()
        dedupe_key = str(ctx.get("dedupe_key") or ctx.get("event_key") or "").strip()
        key = "|".join([self.session_uid, event, dedupe_key, str(ctx.get("lap") or ""), str(ctx.get("turn") or ctx.get("turn_name") or "")])
        # Prevent one noisy loop from flooding the journal with identical low-value events.
        if key and key == self._last_event_key and (now - self._last_event_at) < 0.75:
            return None
        self._last_event_key = key
        self._last_event_at = now
        row = {
            "ts": round(now, 3),
            "session_uid": self.session_uid,
            "event": event,
            "category": str(category or "event"),
            "source": str(source or "main"),
            "severity": sev,
            "spoken": bool(spoken) if spoken is not None else None,
            "accepted": bool(accepted) if accepted is not None else None,
            "spoken_text": str(spoken_text or "").strip(),
            "candidate_text": str(candidate_text or "").strip(),
            "lap": ctx.get("lap"),
            "position": ctx.get("position"),
            "start_position": ctx.get("start_position"),
            "field_size": ctx.get("field_size"),
            "turn_name": ctx.get("turn_name") or ctx.get("turn") or ctx.get("target_turn"),
            "session_type": ctx.get("session_type") or self.session_meta.get("session_type"),
            "combo_key": ctx.get("combo_key") or self.session_meta.get("combo_key"),
            "track_key": ctx.get("track_key") or self.session_meta.get("track_key"),
            "track_name": ctx.get("track_name") or self.session_meta.get("track_name"),
            "session_time": ctx.get("session_time") or ctx.get("replay_time"),
            "context": ctx,
        }
        self.events.append(row)
        if len(self.events) > self.max_events:
            self.events = self.events[-self.max_events:]
        self._persist_if_needed(row)
        return row

    def _persist_if_needed(self, row: Dict[str, Any]):
        if not self.persist or not row:
            return False
        if self._severity_rank(row.get("severity")) < self._severity_rank(self.persist_min_severity):
            return False
        try:
            folder = os.path.dirname(os.path.abspath(self.file_path))
            os.makedirs(folder, exist_ok=True)
            with open(self.file_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
            return True
        except Exception:
            return False

    def recent_events(self, *, limit: int = 40, min_severity: str = "low", include_low_personality: bool = True):
        rank = self._severity_rank(min_severity)
        rows = []
        for row in self.events:
            if self._severity_rank(row.get("severity")) < rank:
                continue
            if not include_low_personality and row.get("severity") == "low" and str(row.get("event")) not in self.IMPORTANT_EVENTS:
                continue
            rows.append(dict(row))
        return rows[-int(limit or 40):]

    def _label_event(self, row: Dict[str, Any]) -> str:
        event = str(row.get("event") or "moment").replace("_", " ").title()
        mapping = {
            "pit_initial_hello": "Pit hello",
            "pit_idle_ready": "Pit lane reset",
            "pit_idle_long": "Long pit stop",
            "pit_exit": "Pit exit",
            "waiting_for_iracing": "Waiting for iRacing",
            "app_update_available": "Update available",
            "damage_detected": "Damage detected",
            "back_grid_ready": "Back of grid",
            "side_by_side_survived": "Side-by-side survived",
            "incident_reset": "Incident reset",
            "long_battle_ended": "Long battle ended",
            "target_fixed": "Target fixed",
            "repeated_target_miss": "Repeated target miss",
            "personal_best": "Personal best",
            "session_best": "Session best",
            "fastest_lobby": "Fastest lap",
            "clean_opening": "Clean opening lap",
            "pass_completed": "Pass completed",
            "defense_held": "Defense held",
            "defense_released": "Pressure released",
            "qual_result": "Qualifying result",
            "race_finish": "Race finish",
            "finish": "Finish",
        }
        return mapping.get(str(row.get("event") or ""), event)

    def film_room_moments(self, *, limit: int = 12):
        moments = []
        for row in self.recent_events(limit=80, min_severity="medium"):
            event = str(row.get("event") or "")
            if event not in self.FILM_ROOM_EVENT_PRIORITY:
                continue
            spoken_text = str(row.get("spoken_text") or row.get("candidate_text") or "").strip()
            label = self._label_event(row)
            item = {
                "kind": f"journal_{event}",
                "label": label,
                "spoken": spoken_text or label,
                "priority": int(self.FILM_ROOM_EVENT_PRIORITY.get(event, 65)),
                "event_journal": True,
                "severity": row.get("severity"),
                "detail": spoken_text or row.get("context", {}).get("detail") or "",
            }
            for key in ("lap", "session_time", "turn_name", "session_type"):
                if row.get(key) not in [None, "", "--"]:
                    item[key] = row.get(key)
            moments.append(item)
        # De-dupe exact labels/lap/turn.
        deduped = []
        seen = set()
        for m in sorted(moments, key=lambda x: (int(x.get("priority") or 99), str(x.get("label") or ""))):
            key = (m.get("kind"), m.get("lap"), m.get("turn_name"), m.get("session_time"))
            if key in seen:
                continue
            seen.add(key)
            deduped.append(m)
        return deduped[:int(limit or 12)]

    def progression_patterns(self):
        rows = [r for r in self.events if str(r.get("event") or "") in self.LONG_TERM_PATTERN_EVENTS]
        counts = Counter(str(r.get("event") or "") for r in rows)
        by_turn = Counter()
        for row in rows:
            turn = str(row.get("turn_name") or "").strip()
            if turn:
                by_turn[f"{row.get('event')}:{turn}"] += 1
        return {
            "event_counts": dict(counts),
            "turn_event_counts": dict(by_turn),
            "notable_event_count": len(rows),
        }

    def build_packet(self, *, limit: int = 20, include_events: bool = True):
        important = self.recent_events(limit=80, min_severity="medium")
        low = self.recent_events(limit=20, min_severity="low")
        counts = Counter(str(r.get("event") or "") for r in self.events)
        spoken_counts = Counter(str(r.get("event") or "") for r in self.events if r.get("spoken") is True)
        key_rows = important[-int(limit or 20):]
        story_bits = []
        for row in key_rows[-5:]:
            label = self._label_event(row)
            lap = row.get("lap")
            turn = row.get("turn_name")
            piece = label
            if lap not in [None, "", "--"]:
                piece += f" on lap {lap}"
            if turn:
                piece += f" at {turn}"
            story_bits.append(piece)
        story = "; ".join(story_bits)
        if story:
            story = "Key moments: " + story + "."
        elif low:
            story = "No major moments logged yet. Valor has mostly seen setup, pit-lane, or waiting-state events."
        else:
            story = "No session moments logged yet."
        packet = {
            "session_uid": self.session_uid,
            "session_meta": dict(self.session_meta),
            "event_count": len(self.events),
            "counts": dict(counts),
            "spoken_counts": dict(spoken_counts),
            "key_moments": key_rows,
            "story_text": story,
            "film_room_moments": self.film_room_moments(limit=12),
            "progression_patterns": self.progression_patterns(),
        }
        if include_events:
            packet["recent_events"] = self.recent_events(limit=limit, min_severity="low")
        return packet
