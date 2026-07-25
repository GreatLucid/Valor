"""
VALOR DRIVER MODEL / PROGRESSION ENGINE
Human-facing progression memory for Valor.

Core contract:
- Store deterministic session summaries locally in valor_progression.json.
- Bind every session to the active combo_key.
- Driver-facing progression is a rolling last-5-session window per combo.
- The UI should show lap times, pace, worst turns, and fixed/improved notes —
  not abstract game-like scores as the primary truth.
"""
import json
import os
import statistics
import time
from collections import Counter, defaultdict


class DriverProgressionEngine:
    FIXED_TOLERANCE_SEC = 0.05
    IMPROVED_RATIO = 0.50
    RECENT_WINDOW = 5

    def __init__(self, file_path="valor_progression.json"):
        self.file_path = str(file_path or "valor_progression.json")
        self.data = self._default_data()
        self.load()

    def _default_data(self):
        return {
            "version": 2,
            "updated_at": 0.0,
            "sessions": [],
            "combos": {},
            "overall": {
                "sessions_completed": 0,
                "recurring_root_causes": {},
                "recurring_visible_losses": {},
                "common_weak_turns": {},
            },
        }

    def load(self):
        try:
            if os.path.exists(self.file_path):
                with open(self.file_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    base = self._default_data()
                    base.update(raw)
                    base.setdefault("sessions", [])
                    base.setdefault("combos", {})
                    base.setdefault("overall", {})
                    base["overall"].setdefault("sessions_completed", len(base.get("sessions") or []))
                    self.data = base
                    self._repair_counts()
        except Exception:
            self.data = self._default_data()

    def save(self):
        try:
            self._repair_counts()
            self.data["updated_at"] = time.time()
            with open(self.file_path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
            return True
        except Exception:
            return False

    def _repair_counts(self):
        sessions = [s for s in (self.data.get("sessions") or []) if isinstance(s, dict)]
        self.data["sessions"] = sessions[-120:]
        self.data.setdefault("overall", {})["sessions_completed"] = len(self.data["sessions"])
        for combo_key, combo_store in list((self.data.get("combos") or {}).items()):
            if not isinstance(combo_store, dict):
                continue
            recent = [s for s in (combo_store.get("recent_sessions") or []) if isinstance(s, dict)]
            combo_store["recent_sessions"] = recent[-self.RECENT_WINDOW:]
            # Total sessions for this combo comes from the global archive, not only rolling window.
            total = len([s for s in self.data["sessions"] if str(s.get("combo_key") or "") == str(combo_key)])
            combo_store["sessions_completed"] = total

    def _clean_stage(self, value, fallback="unknown"):
        text = str(value or "").strip().lower()
        return text if text else fallback

    def _safe_float(self, value, default=None):
        try:
            if value in [None, "", "--", "Unknown", "Unavailable"]:
                return default
            return float(value)
        except Exception:
            return default

    def _safe_int(self, value, default=0):
        try:
            return int(float(value))
        except Exception:
            return default

    def _fmt_time(self, value):
        value = self._safe_float(value, None)
        if value is None or value <= 0:
            return "--"
        mins = int(value // 60)
        secs = value - mins * 60
        if mins > 0:
            return f"{mins}:{secs:06.3f}"
        return f"{secs:.3f}"

    def _session_label(self, session_type, ts=None):
        st = str(session_type or "Session").strip() or "Session"
        ts = self._safe_float(ts, time.time()) or time.time()
        try:
            stamp = time.strftime("%m/%d %H:%M", time.localtime(ts))
        except Exception:
            stamp = "recent"
        return f"{st} {stamp}"

    def _lap_turn_details(self, lap_memory):
        details = []
        lap_times = []
        root_counts = Counter()
        visible_counts = Counter()
        incident_total = 0

        for i, lap in enumerate([x for x in (lap_memory or []) if isinstance(x, dict)]):
            lap_num = self._safe_int(lap.get("lap"), i + 1)
            lap_time = self._safe_float(lap.get("lap_time_seconds"), None)
            if lap_time and lap_time > 0:
                lap_times.append(round(lap_time, 3))
            try:
                incident_total += int(lap.get("incidents") or 0)
            except Exception:
                pass

            all_turns = lap.get("all_turns") or {}
            items = all_turns.items() if isinstance(all_turns, dict) else []
            for turn_name, result in items:
                if not isinstance(result, dict):
                    continue
                loss = self._safe_float(result.get("time_loss_seconds"), None)
                if loss is None:
                    continue
                tname = str(turn_name or result.get("turn_name") or "Unknown").strip() or "Unknown"
                root = self._clean_stage(result.get("root_cause_stage") or result.get("diagnosis"))
                visible = self._clean_stage(result.get("visible_loss_stage"))
                if loss > 0.02:
                    root_counts[root] += 1
                    visible_counts[visible] += 1
                details.append({
                    "lap": lap_num,
                    "turn": tname,
                    "loss": round(float(loss), 3),
                    "root_cause": root,
                    "visible_loss": visible,
                })
        return details, lap_times, dict(root_counts), dict(visible_counts), incident_total

    def _summarize_lap_memory(self, lap_memory):
        laps = [lap for lap in (lap_memory or []) if isinstance(lap, dict)]
        details, lap_times, root_counts, visible_counts, incident_total = self._lap_turn_details(lap_memory)
        valid_laps = [v for v in lap_times if v and v > 0.0]
        best_lap = min(valid_laps) if valid_laps else None
        median_lap = statistics.median(valid_laps) if valid_laps else None
        avg_lap = statistics.mean(valid_laps) if valid_laps else None

        turn_loss_total = defaultdict(float)
        turn_loss_count = Counter()
        turn_root_counts = defaultdict(Counter)
        turn_visible_counts = defaultdict(Counter)
        for row in details:
            loss = self._safe_float(row.get("loss"), 0.0) or 0.0
            if loss <= 0.02:
                continue
            tname = str(row.get("turn") or "Unknown")
            turn_loss_total[tname] += loss
            turn_loss_count[tname] += 1
            turn_root_counts[tname][self._clean_stage(row.get("root_cause"))] += 1
            turn_visible_counts[tname][self._clean_stage(row.get("visible_loss"))] += 1

        weak_turns = []
        for turn_name, total_loss in turn_loss_total.items():
            count = max(1, int(turn_loss_count.get(turn_name, 1)))
            weak_turns.append({
                "turn": turn_name,
                "avg_loss": round(total_loss / count, 3),
                "samples": count,
                "root_cause": (turn_root_counts[turn_name].most_common(1)[0][0] if turn_root_counts[turn_name] else "unknown"),
                "visible_loss": (turn_visible_counts[turn_name].most_common(1)[0][0] if turn_visible_counts[turn_name] else "unknown"),
            })
        weak_turns.sort(key=lambda x: (-float(x["avg_loss"]), -int(x["samples"]), x["turn"]))

        return {
            "lap_count": len(laps),
            "valid_lap_count": len(valid_laps),
            "best_lap_seconds": round(best_lap, 3) if best_lap else None,
            "median_lap_seconds": round(median_lap, 3) if median_lap else None,
            "avg_lap_seconds": round(avg_lap, 3) if avg_lap else None,
            "lap_times": valid_laps,
            "incidents_total": incident_total,
            "root_counts": root_counts,
            "visible_counts": visible_counts,
            "weak_turns": weak_turns[:8],
            "turn_details": details,
        }

    def _rebuild_combo_rollup(self, combo_key):
        combo_store = (self.data.get("combos") or {}).get(combo_key) or {}
        recent = [s for s in (combo_store.get("recent_sessions") or []) if isinstance(s, dict)][-self.RECENT_WINDOW:]

        combo_store["recent_sessions"] = recent
        combo_store["sessions_completed"] = len([s for s in (self.data.get("sessions") or []) if str(s.get("combo_key") or "") == str(combo_key)])

        bests = [self._safe_float(s.get("best_lap_seconds"), None) for s in recent]
        bests = [b for b in bests if b and b > 0]
        combo_store["last_best_lap_seconds"] = bests[-1] if bests else None
        combo_store["best_lap_seconds"] = min(bests) if bests else combo_store.get("best_lap_seconds")

        root_counts = Counter()
        visible_counts = Counter()
        weak_counts = {}
        for session in recent:
            for k, v in (session.get("root_counts") or {}).items():
                root_counts[k] += int(v or 0)
            for k, v in (session.get("visible_counts") or {}).items():
                visible_counts[k] += int(v or 0)
            for row in (session.get("turn_details") or []):
                if not isinstance(row, dict):
                    continue
                loss = self._safe_float(row.get("loss"), 0.0) or 0.0
                if loss <= 0.02:
                    continue
                t = str(row.get("turn") or "Unknown")
                blob = weak_counts.setdefault(t, {"hits": 0, "avg_loss_accum": 0.0, "root_cause_counts": {}, "visible_loss_counts": {}})
                blob["hits"] += 1
                blob["avg_loss_accum"] += loss
                root = self._clean_stage(row.get("root_cause"))
                vis = self._clean_stage(row.get("visible_loss"))
                blob["root_cause_counts"][root] = int(blob["root_cause_counts"].get(root, 0)) + 1
                blob["visible_loss_counts"][vis] = int(blob["visible_loss_counts"].get(vis, 0)) + 1

        event_pattern_counts = Counter()
        for session in recent:
            patterns = session.get("event_patterns") if isinstance(session.get("event_patterns"), dict) else {}
            for k, v in (patterns.get("event_counts") or {}).items():
                try:
                    event_pattern_counts[str(k)] += int(v or 0)
                except Exception:
                    pass

        combo_store["recurring_root_causes"] = dict(root_counts)
        combo_store["recurring_visible_losses"] = dict(visible_counts)
        combo_store["common_weak_turns"] = weak_counts
        combo_store["event_pattern_counts"] = dict(event_pattern_counts)
        self.data.setdefault("combos", {})[combo_key] = combo_store
        return combo_store

    def ingest_session(self, *, combo_key, track_key, track_name, session_type, lap_memory, current_focus=None, incidents_total=0, session_uid=None, event_identity=None, event_summary=None):
        combo_key = str(combo_key or "unknown")
        track_key = str(track_key or "unknown")
        summary = self._summarize_lap_memory(lap_memory)
        if summary["lap_count"] <= 0:
            return None

        now = time.time()
        label = self._session_label(session_type, now)
        combo_store = self.data.setdefault("combos", {}).setdefault(combo_key, {
            "track_key": track_key,
            "track_name": track_name,
            "sessions_completed": 0,
            "best_lap_seconds": None,
            "last_best_lap_seconds": None,
            "recent_sessions": [],
            "recurring_root_causes": {},
            "recurring_visible_losses": {},
            "common_weak_turns": {},
            "current_focus_history": [],
        })

        previous_best = self._safe_float(combo_store.get("best_lap_seconds"), None)
        current_best = self._safe_float(summary.get("best_lap_seconds"), None)
        delta_to_pb = None
        improved_pb = False
        if current_best and previous_best:
            delta_to_pb = round(previous_best - current_best, 3)
            improved_pb = current_best < previous_best
        elif current_best and previous_best is None:
            improved_pb = True

        session_uid = str(session_uid or "").strip()
        event_identity = dict(event_identity or {}) if isinstance(event_identity, dict) else {}
        event_summary = dict(event_summary or {}) if isinstance(event_summary, dict) else {}
        event_patterns = dict(event_summary.get("progression_patterns") or {}) if isinstance(event_summary.get("progression_patterns"), dict) else {}
        session_entry = {
            "ts": now,
            "session_id": session_uid or f"{combo_key}:{int(now)}",
            "session_uid": session_uid,
            "event_identity": event_identity,
            "label": label,
            "combo_key": combo_key,
            "track_key": track_key,
            "track_name": track_name,
            "session_type": str(session_type or "Unknown"),
            "lap_count": summary["lap_count"],
            "valid_lap_count": summary["valid_lap_count"],
            "best_lap_seconds": current_best,
            "median_lap_seconds": summary.get("median_lap_seconds"),
            "avg_lap_seconds": summary.get("avg_lap_seconds"),
            "lap_times": list(summary.get("lap_times") or []),
            "incidents_total": int(incidents_total or summary.get("incidents_total") or 0),
            "root_counts": dict(summary.get("root_counts") or {}),
            "visible_counts": dict(summary.get("visible_counts") or {}),
            "top_root_cause": max(summary["root_counts"].items(), key=lambda kv: kv[1])[0] if summary["root_counts"] else "unknown",
            "top_visible_loss": max(summary["visible_counts"].items(), key=lambda kv: kv[1])[0] if summary["visible_counts"] else "unknown",
            "weak_turn": summary["weak_turns"][0] if summary["weak_turns"] else None,
            "weak_turns": list(summary.get("weak_turns") or [])[:8],
            "turn_details": list(summary.get("turn_details") or []),
            "delta_to_pb": delta_to_pb,
            "improved_pb": bool(improved_pb),
            "focus_at_finish": str(current_focus or "").strip(),
            "event_summary": {
                "story_text": str(event_summary.get("story_text") or ""),
                "counts": dict(event_summary.get("counts") or {}),
                "key_moments": list(event_summary.get("key_moments") or [])[:8],
            },
            "event_patterns": event_patterns,
        }

        self.data.setdefault("sessions", []).append(session_entry)
        self.data["sessions"] = self.data["sessions"][-120:]

        combo_store.setdefault("recent_sessions", []).append(session_entry)
        combo_store["recent_sessions"] = combo_store["recent_sessions"][-self.RECENT_WINDOW:]

        focus = str(current_focus or "").strip()
        if focus:
            combo_store.setdefault("current_focus_history", []).append(focus)
            combo_store["current_focus_history"] = combo_store["current_focus_history"][-20:]

        self._rebuild_combo_rollup(combo_key)
        self.save()
        return session_entry

    def _recent_session_cards(self, recent_sessions, limit=5):
        cards = []
        rows = [r for r in list(recent_sessions or []) if isinstance(r, dict)][-int(limit):]
        for row in rows:
            weak = row.get("weak_turn") or {}
            if not isinstance(weak, dict):
                weak = {}
            cards.append({
                "label": str(row.get("label") or self._session_label(row.get("session_type"), row.get("ts"))),
                "session_type": str(row.get("session_type") or "Unknown"),
                "best_lap_seconds": self._safe_float(row.get("best_lap_seconds"), None),
                "avg_lap_seconds": self._safe_float(row.get("avg_lap_seconds"), None),
                "median_lap_seconds": self._safe_float(row.get("median_lap_seconds"), None),
                "lap_count": int(row.get("lap_count") or 0),
                "valid_lap_count": int(row.get("valid_lap_count") or 0),
                "incidents_total": int(row.get("incidents_total") or 0),
                "top_root_cause": str(row.get("top_root_cause") or "unknown"),
                "top_visible_loss": str(row.get("top_visible_loss") or "unknown"),
                "weak_turn": weak,
                "delta_to_pb": self._safe_float(row.get("delta_to_pb"), None),
                "improved_pb": bool(row.get("improved_pb", False)),
                "ts": self._safe_float(row.get("ts"), None),
            })
        return cards

    def _last_sessions_by_type(self, recent_sessions):
        out = {}
        for row in reversed([r for r in list(recent_sessions or []) if isinstance(r, dict)]):
            st = str(row.get("session_type") or "Unknown").strip().lower()
            if "race" in st and "race" not in out:
                out["race"] = row
            if "qual" in st and "qualify" not in out:
                out["qualify"] = row
            if "practice" in st and "practice" not in out:
                out["practice"] = row
        return out

    def _build_pace_window(self, recent_sessions):
        lap_times = []
        best_laps = []
        for s in recent_sessions:
            best = self._safe_float(s.get("best_lap_seconds"), None)
            if best and best > 0:
                best_laps.append(best)
            for lt in (s.get("lap_times") or []):
                v = self._safe_float(lt, None)
                if v and v > 0:
                    lap_times.append(v)
            # Compatibility with older saved sessions.
            if not s.get("lap_times"):
                for key in ("best_lap_seconds", "median_lap_seconds"):
                    v = self._safe_float(s.get(key), None)
                    if v and v > 0:
                        lap_times.append(v)

        trend = "No Data"
        trend_delta = None
        if len(best_laps) >= 2:
            trend_delta = round(best_laps[0] - best_laps[-1], 3)
            if trend_delta > 0.05:
                trend = f"Improving by {trend_delta:.3f}s"
            elif trend_delta < -0.05:
                trend = f"Slipping by {abs(trend_delta):.3f}s"
            else:
                trend = "Stable"
        elif best_laps:
            trend = "First stored session"

        return {
            "best_lap_seconds": round(min(lap_times), 3) if lap_times else (round(min(best_laps), 3) if best_laps else None),
            "average_lap_seconds": round(statistics.mean(lap_times), 3) if lap_times else None,
            "median_lap_seconds": round(statistics.median(lap_times), 3) if lap_times else None,
            "usable_laps": len(lap_times),
            "trend": trend,
            "trend_delta_seconds": trend_delta,
        }

    def _turn_average_map(self, sessions):
        store = {}
        for s in sessions:
            label = str(s.get("label") or self._session_label(s.get("session_type"), s.get("ts")))
            for row in (s.get("turn_details") or []):
                if not isinstance(row, dict):
                    continue
                loss = self._safe_float(row.get("loss"), None)
                if loss is None or loss <= 0.02:
                    continue
                turn = str(row.get("turn") or "Unknown")
                blob = store.setdefault(turn, {
                    "turn": turn,
                    "losses": [],
                    "samples": 0,
                    "root_counts": Counter(),
                    "visible_counts": Counter(),
                    "worst": None,
                    "fixed_hits": [],
                })
                blob["losses"].append(loss)
                blob["samples"] += 1
                blob["root_counts"][self._clean_stage(row.get("root_cause"))] += 1
                blob["visible_counts"][self._clean_stage(row.get("visible_loss"))] += 1
                candidate = {
                    "session_label": label,
                    "session_type": s.get("session_type"),
                    "lap": self._safe_int(row.get("lap"), None),
                    "loss": round(loss, 3),
                    "root_cause": self._clean_stage(row.get("root_cause")),
                    "visible_loss": self._clean_stage(row.get("visible_loss")),
                }
                if blob["worst"] is None or loss > float(blob["worst"].get("loss") or 0):
                    blob["worst"] = candidate
        out = {}
        for turn, blob in store.items():
            losses = blob["losses"]
            if not losses:
                continue
            root = blob["root_counts"].most_common(1)[0][0] if blob["root_counts"] else "unknown"
            vis = blob["visible_counts"].most_common(1)[0][0] if blob["visible_counts"] else "unknown"
            out[turn] = {
                "turn": turn,
                "avg_loss": round(statistics.mean(losses), 3),
                "samples": int(blob["samples"]),
                "root_cause": root,
                "visible_loss": vis,
                "worst": blob["worst"],
            }
        return out

    def _build_worst_turns_and_notes(self, recent_sessions):
        recent_sessions = [s for s in recent_sessions if isinstance(s, dict)][-self.RECENT_WINDOW:]
        turn_map = self._turn_average_map(recent_sessions)
        worst3 = sorted(turn_map.values(), key=lambda x: (-float(x.get("avg_loss") or 0), -int(x.get("samples") or 0), str(x.get("turn"))))[:3]

        notes = []
        latest = recent_sessions[-1] if recent_sessions else None
        previous = recent_sessions[:-1]
        prev_map = self._turn_average_map(previous)
        latest_rows = latest.get("turn_details") if isinstance(latest, dict) else []
        latest_label = str(latest.get("label") or self._session_label(latest.get("session_type"), latest.get("ts"))) if isinstance(latest, dict) else "Latest session"

        for wt in worst3:
            turn = str(wt.get("turn") or "")
            if not turn:
                continue
            rows = [r for r in (latest_rows or []) if isinstance(r, dict) and str(r.get("turn") or "") == turn]
            fixed = None
            for r in rows:
                loss = self._safe_float(r.get("loss"), None)
                if loss is not None and loss <= self.FIXED_TOLERANCE_SEC:
                    fixed = {
                        "type": "fixed",
                        "turn": turn,
                        "session_label": latest_label,
                        "lap": self._safe_int(r.get("lap"), None),
                        "loss": round(loss, 3),
                        "message": f"Fixed {turn}: matched baseline on {latest_label} lap {self._safe_int(r.get('lap'), '--')}.",
                    }
                    break
            if fixed:
                notes.append(fixed)
                continue

            if turn in prev_map and rows:
                prev_avg = self._safe_float(prev_map[turn].get("avg_loss"), None)
                latest_losses = [self._safe_float(r.get("loss"), None) for r in rows]
                latest_losses = [x for x in latest_losses if x is not None]
                if prev_avg and latest_losses:
                    latest_avg = statistics.mean(latest_losses)
                    if latest_avg <= prev_avg * self.IMPROVED_RATIO and latest_avg > self.FIXED_TOLERANCE_SEC:
                        pct = int(round((1.0 - latest_avg / prev_avg) * 100))
                        notes.append({
                            "type": "improved",
                            "turn": turn,
                            "session_label": latest_label,
                            "lap": None,
                            "previous_avg_loss": round(prev_avg, 3),
                            "current_avg_loss": round(latest_avg, 3),
                            "improvement_pct": pct,
                            "message": f"Improved {turn}: loss cut {pct}% in {latest_label}. Ask about {turn} to chase the rest.",
                        })

        return worst3, notes[:5]

    def _legacy_area_scores(self, recent_sessions):
        # Kept for backward compatibility with existing main/UI/AI packet readers.
        rows = [r for r in list(recent_sessions or [])[-5:] if isinstance(r, dict)]
        if not rows:
            return {
                "mastery": 0,
                "consistency_score": 0,
                "cleanliness_score": 0,
                "braking_discipline": 0,
                "exit_execution": 0,
                "mid_corner_speed": 0,
                "pace_trend": "No Data",
                "strongest_area": "No Data",
                "weakest_area": "No Data",
            }
        pace = self._build_pace_window(rows)
        incidents = sum(int(r.get("incidents_total") or 0) for r in rows)
        clean = max(0, min(100, 100 - incidents * 6))
        usable = int(pace.get("usable_laps") or 0)
        consistency = 55
        lap_times = []
        for r in rows:
            lap_times.extend([self._safe_float(x, None) for x in (r.get("lap_times") or [])])
        lap_times = [x for x in lap_times if x and x > 0]
        if len(lap_times) >= 2:
            spread = max(lap_times) - min(lap_times)
            med = statistics.median(lap_times)
            consistency = 100 - min(60, int(round((spread / med) * 650))) if med else 55
        mastery = max(1, min(100, 20 + len(rows) * 8 + min(20, usable)))
        return {
            "mastery": int(mastery),
            "consistency_score": int(max(0, min(100, consistency))),
            "cleanliness_score": int(clean),
            "braking_discipline": 0,
            "exit_execution": 0,
            "mid_corner_speed": 0,
            "pace_trend": pace.get("trend") or "Stable",
            "strongest_area": "Pace" if usable else "No Data",
            "weakest_area": "See Worst Turns",
        }

    def build_packet(self, *, combo_key, track_key, track_name):
        combo_key = str(combo_key or "unknown")
        combo_store = (self.data.get("combos") or {}).get(combo_key) or {}
        overall = dict(self.data.get("overall") or {})
        self._repair_counts()

        if not combo_store:
            packet = {
                "track_name": track_name,
                "combo_key": combo_key,
                "track_key": track_key,
                "sessions_completed": len(self.data.get("sessions") or []),
                "combo_sessions": 0,
                "recent_sessions": [],
                "recent_session_count": 0,
                "last_five_best_laps": [],
                "pace_window": {},
                "worst_3_turns": [],
                "progression_notes": [],
                "weak_turns": [],
                "last_sessions_by_type": {},
                "current_focus_trend": [],
                "event_pattern_counts": {},
                "coaching_emphasis": "",
                "next_focus": "Complete a few sessions at this combo to build a driver model.",
                "mastery": 0,
                "consistency_score": 0,
                "cleanliness_score": 0,
                "braking_discipline": 0,
                "exit_execution": 0,
                "mid_corner_speed": 0,
                "pace_trend": "No Data",
                "strongest_area": "No Data",
                "weakest_area": "No Data",
            }
            return json.dumps(packet, default=str)

        combo_store = self._rebuild_combo_rollup(combo_key)
        recent_sessions = [s for s in (combo_store.get("recent_sessions") or []) if isinstance(s, dict)][-self.RECENT_WINDOW:]
        recent_cards = self._recent_session_cards(recent_sessions, limit=self.RECENT_WINDOW)
        pace_window = self._build_pace_window(recent_sessions)
        worst3, notes = self._build_worst_turns_and_notes(recent_sessions)

        last_five_best_laps = []
        for row in recent_sessions:
            last_five_best_laps.append({
                "label": str(row.get("label") or self._session_label(row.get("session_type"), row.get("ts"))),
                "session_type": str(row.get("session_type") or "Session"),
                "best_lap_seconds": self._safe_float(row.get("best_lap_seconds"), None),
                "valid_lap_count": int(row.get("valid_lap_count") or 0),
            })

        weak_turns = []
        for wt in worst3:
            weak_turns.append({
                "turn": wt.get("turn"),
                "hits": wt.get("samples"),
                "samples": wt.get("samples"),
                "avg_loss": wt.get("avg_loss"),
                "root_cause": wt.get("root_cause"),
                "visible_loss": wt.get("visible_loss"),
            })

        next_focus = "Keep building clean laps for a stronger progression profile."
        coaching_emphasis = ""
        if worst3:
            lead = worst3[0]
            root = str(lead.get("root_cause") or "").replace("_", " ").strip()
            next_focus = f"{lead['turn']} is the main last-5-session loss: {lead['avg_loss']:.3f}s average."
            coaching_emphasis = f"Progression focus is {lead['turn']}; ask about that turn for the fix."
            if root and root != "unknown":
                coaching_emphasis = f"Progression focus is {lead['turn']} with {root} showing up most often."

        metrics = self._legacy_area_scores(recent_sessions)
        packet = {
            "track_name": track_name,
            "combo_key": combo_key,
            "track_key": track_key,
            "sessions_completed": len(self.data.get("sessions") or []),
            "combo_sessions": int(combo_store.get("sessions_completed", 0) or 0),
            "recent_window_size": self.RECENT_WINDOW,
            "recent_session_count": len(recent_sessions),
            "best_lap_seconds": self._safe_float(combo_store.get("best_lap_seconds"), None),
            "last_best_lap_seconds": self._safe_float(combo_store.get("last_best_lap_seconds"), None),
            "recent_sessions": recent_cards,
            "last_five_best_laps": last_five_best_laps,
            "pace_window": pace_window,
            "worst_3_turns": worst3,
            "progression_notes": notes,
            "weak_turns": weak_turns,
            "last_sessions_by_type": self._last_sessions_by_type(recent_sessions),
            "current_focus_trend": list(combo_store.get("current_focus_history") or [])[-4:],
            "event_pattern_counts": dict(combo_store.get("event_pattern_counts") or {}),
            "recent_event_stories": [str((row.get("event_summary") or {}).get("story_text") or "") for row in recent_sessions if isinstance(row.get("event_summary"), dict) and str((row.get("event_summary") or {}).get("story_text") or "").strip()][-3:],
            "coaching_emphasis": coaching_emphasis,
            "next_focus": next_focus,
        }
        packet.update(metrics)
        return json.dumps(packet, default=str)