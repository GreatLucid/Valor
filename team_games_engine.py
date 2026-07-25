"""
VALOR TEAM GAMES ENGINE — V1

Deterministic Team Hub game/awareness packet builder.

Scope guard:
- Does not read iRacing directly.
- Does not alter live coaching or baseline comparison.
- Consumes Team Hub context, completed run/baseline summaries, and an optional
  live field packet already built by main.py.
- Every result is bound to the active Team Hub track_session_id/combo_key.
"""
from __future__ import annotations

import re
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple


class TeamGamesEngine:
    VERSION = 1

    DEFAULT_COLORS = [
        "#22d3ee", "#2ee08f", "#a78bfa", "#ffb74a", "#ff4858",
        "#7dd3fc", "#c87bff", "#00ffa3", "#ffcc66", "#f472b6",
    ]

    HELP = {
        "roster": {
            "title": "Roster / Live Awareness",
            "text": "Valor matches teammates in a live iRacing session by exact iRacing display name. Put the name in the roster exactly as it appears in the iRacing field. Driver colors are reused across Team Hub widgets, track maps, teammate dots, and Tow Control.",
        },
        "track_map_war": {
            "title": "Track Map War",
            "text": "Track Map War colors every turn by the teammate who owns the fastest clean turn segment in this exact Team Hub Track Session. It uses the same data as the Turn Fastest Board, so the map is the visual version of the turn leaderboard. The goal is to take more corners from your teammates.",
        },
        "sector_war": {
            "title": "Sector War",
            "text": "Sector War turns the same Track Map War data into three larger zones. A sector is owned by the teammate who controls the most turns inside that sector. This keeps big tracks readable and shows which teammate is strongest in each part of the lap.",
        },
        "pace_box": {
            "title": "Pace Box",
            "text": "Pace Box counts clean laps at or faster than the locked Team Games target time. The main score is Clean Target Laps: how many clean laps the driver has completed at target pace or better. Best Streak is their longest consecutive run of target laps. Counted-Lap Average is the average of only the laps that counted, not every lap they drove.",
        },
        "license_ready": {
            "title": "5-Lap License Ready",
            "text": "5-Lap License Ready is the team race checklist. A driver gets the green check only after five consecutive clean laps at or faster than the locked Team Games target time. Any incident, invalid lap, or slower-than-target lap resets the current streak.",
        },
        "tow_control": {
            "title": "Tow Control",
            "text": "Tow Control is the only manual-start Team Game. Select a lead driver and a chase driver, then click Start. Valor scores the chase driver only while they are behind the selected lead driver within 0.50 seconds. The closer they sit in the tow window, the faster the score builds. Leaving the zone, reversing the order, pit road, contact, or an unsafe gap resets the current run.",
        },
        "badges": {
            "title": "Badges",
            "text": "Badges are session and team awards earned from real Team Hub data. They summarize who is fastest, cleanest, most consistent, strongest in Pace Box, controlling the map, winning sectors, race ready, or leading Tow Control. They are not fake XP; they reflect what happened in the active track/car combo.",
        },
    }

    @staticmethod
    def _safe_text(value: Any, default: str = "") -> str:
        text = str(value if value is not None else "").strip()
        return text if text else default

    @staticmethod
    def _safe_float(value: Any, default: Optional[float] = None) -> Optional[float]:
        try:
            if value in [None, "", "--", "Unknown", "Unavailable", "None"]:
                return default
            out = float(value)
            return out if out == out else default
        except Exception:
            return default

    @staticmethod
    def _safe_int(value: Any, default: int = 0) -> int:
        try:
            return int(float(value))
        except Exception:
            return default

    @classmethod
    def _fmt_time(cls, value: Any) -> str:
        sec = cls._safe_float(value, None)
        if sec is None or sec <= 0:
            return "--"
        mins = int(sec // 60)
        rem = sec - mins * 60
        return f"{mins}:{rem:06.3f}" if mins else f"{rem:.3f}"

    @classmethod
    def _fmt_margin(cls, value: Any, *, short: bool = False) -> str:
        margin = cls._safe_float(value, None)
        if margin is None:
            return "--"
        if margin >= 0:
            return f"{margin:.3f}s faster" if short else f"{margin:.3f}s faster than target"
        return f"{abs(margin):.3f}s slower" if short else f"{abs(margin):.3f}s slower than target"


    MIN_VALID_LAP_SECONDS = 10.0
    MIN_REFERENCE_LAP_RATIO = 0.65

    @classmethod
    def _reference_lap_seconds(cls, context: Dict[str, Any], cfg: Optional[Dict[str, Any]] = None) -> Optional[float]:
        refs = []
        cfg = cfg if isinstance(cfg, dict) else {}
        for key in ("pace_box_max_seconds", "license_max_seconds", "target_lap_seconds"):
            val = cls._safe_float(cfg.get(key), None)
            if val and val > cls.MIN_VALID_LAP_SECONDS:
                refs.append(val)
        active = context.get("active_reference") if isinstance(context.get("active_reference"), dict) else {}
        val = cls._safe_float((active or {}).get("lap_time_seconds") or (active or {}).get("best_lap_seconds"), None)
        if val and val > cls.MIN_VALID_LAP_SECONDS:
            refs.append(val)
        for b in context.get("active_baselines") or []:
            if not isinstance(b, dict):
                continue
            val = cls._safe_float(b.get("lap_time_seconds") or b.get("best_lap_seconds"), None)
            if val and val > cls.MIN_VALID_LAP_SECONDS:
                refs.append(val)
        for card in context.get("driver_cards") or []:
            if not isinstance(card, dict):
                continue
            for key in ("pb_seconds", "best_lap_seconds"):
                val = cls._safe_float(card.get(key), None)
                if val and val > cls.MIN_VALID_LAP_SECONDS:
                    refs.append(val)
        return min(refs) if refs else None

    @classmethod
    def _lap_time_is_plausible(cls, sec: Any, reference_seconds: Optional[float] = None) -> bool:
        sec = cls._safe_float(sec, None)
        if sec is None or sec <= 0:
            return False
        if sec < cls.MIN_VALID_LAP_SECONDS:
            return False
        ref = cls._safe_float(reference_seconds, None)
        if ref and ref > cls.MIN_VALID_LAP_SECONDS and sec < ref * cls.MIN_REFERENCE_LAP_RATIO:
            return False
        return True

    @staticmethod
    def _lap_marked_valid(row: Dict[str, Any]) -> bool:
        if not isinstance(row, dict):
            return True
        value = row.get("lap_valid")
        if value is None:
            return True
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() not in {"0", "false", "no", "invalid"}

    @classmethod
    def _run_lap_seconds(cls, context: Dict[str, Any], row: Dict[str, Any], cfg: Optional[Dict[str, Any]] = None) -> Optional[float]:
        raw = cls._safe_float((row or {}).get("best_lap_seconds") or (row or {}).get("lap_time_seconds") or (row or {}).get("clean_avg_seconds"), None)
        ref = cls._reference_lap_seconds(context or {}, cfg or {})
        return raw if cls._lap_time_is_plausible(raw, ref) else None

    @staticmethod
    def _norm_name(value: Any) -> str:
        return re.sub(r"\s+", " ", str(value or "").strip()).lower()

    @staticmethod
    def _norm_key(value: Any) -> str:
        return re.sub(r"[^a-z0-9]+", "", str(value or "").strip().lower())

    @classmethod
    def _driver(cls, row: Dict[str, Any]) -> str:
        return cls._safe_text((row or {}).get("driver_name") or (row or {}).get("driverName"), "Driver")

    @classmethod
    def _member_id(cls, row: Dict[str, Any]) -> str:
        row = row or {}
        for key in ("member_id", "memberId", "_id", "session_key", "sessionKey", "seat_key", "seatKey"):
            val = cls._safe_text(row.get(key), "")
            if val:
                return val
        return "driver:" + cls._norm_key(cls._driver(row) or "driver")

    @classmethod
    def _driver_color(cls, idx: int, row: Dict[str, Any], meta: Dict[str, Any]) -> str:
        direct = cls._safe_text(row.get("color") or row.get("driver_color") or row.get("driverColor"), "")
        if direct.startswith("#") and len(direct) in {4, 7}:
            return direct
        mid = cls._member_id(row)
        m = meta.get(mid) if isinstance(meta, dict) else {}
        color = cls._safe_text((m or {}).get("color"), "")
        if color.startswith("#") and len(color) in {4, 7}:
            return color
        return cls.DEFAULT_COLORS[idx % len(cls.DEFAULT_COLORS)]

    @classmethod
    def _iracing_name(cls, row: Dict[str, Any], meta: Dict[str, Any]) -> str:
        direct = cls._safe_text(row.get("iracing_name") or row.get("iracingName") or row.get("iracing_display_name") or row.get("iracingDisplayName"), "")
        if direct:
            return direct
        mid = cls._member_id(row)
        m = meta.get(mid) if isinstance(meta, dict) else {}
        return cls._safe_text((m or {}).get("iracing_name") or (m or {}).get("iracingName"), "")

    @classmethod
    def _roster(cls, context: Dict[str, Any], settings: Dict[str, Any], live_field: Optional[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        members = [m for m in (context.get("member_roster") or []) if isinstance(m, dict)]
        # Driver cards are useful fallback when a local team cache has laps but no cloud roster yet.
        if not members:
            for card in context.get("driver_cards") or []:
                if isinstance(card, dict):
                    members.append({"driver_name": card.get("driver_name") or "Driver", "member_id": "card:" + cls._norm_key(card.get("driver_name"))})
        member_meta = settings.get("member_meta") if isinstance(settings.get("member_meta"), dict) else {}
        live_by_name = {}
        for car in (live_field or {}).get("standings") or []:
            if not isinstance(car, dict):
                continue
            name = cls._safe_text(car.get("name") or car.get("driver_name") or car.get("driverName"), "")
            if name:
                live_by_name[cls._norm_name(name)] = car
        for car in (live_field or {}).get("relative") or []:
            if not isinstance(car, dict):
                continue
            name = cls._safe_text(car.get("name") or car.get("driver_name") or car.get("driverName"), "")
            if name and cls._norm_name(name) not in live_by_name:
                live_by_name[cls._norm_name(name)] = car

        roster = []
        by_driver = {}
        seen = set()
        for idx, row in enumerate(members):
            mid = cls._member_id(row)
            if mid in seen:
                continue
            seen.add(mid)
            driver = cls._driver(row)
            ir_name = cls._iracing_name(row, member_meta)
            color = cls._driver_color(idx, row, member_meta)
            live = live_by_name.get(cls._norm_name(ir_name)) if ir_name else None
            status = "matched" if live else ("not_on_track" if ir_name else "needs_exact_name")
            out = {
                "member_id": mid,
                "driver_name": driver,
                "iracing_name": ir_name,
                "color": color,
                "live_status": status,
                "live_car_idx": (live or {}).get("car_idx") or (live or {}).get("carIdx"),
                "live_position": (live or {}).get("position"),
                "live_gap": (live or {}).get("gap_seconds") or (live or {}).get("gap"),
            }
            roster.append(out)
            by_driver[cls._norm_name(driver)] = out
            if ir_name:
                by_driver[cls._norm_name(ir_name)] = out
        return roster, by_driver

    @classmethod
    def _current_settings(cls, settings: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        settings = settings if isinstance(settings, dict) else {}
        sid = cls._safe_text(context.get("track_session_id"), "")
        session_settings = {}
        if isinstance(settings.get("session_settings"), dict) and sid:
            session_settings = settings.get("session_settings", {}).get(sid) or {}
        merged = dict(settings.get("defaults") or {}) if isinstance(settings.get("defaults"), dict) else {}
        merged.update(session_settings if isinstance(session_settings, dict) else {})

        # Team Games V2 target rule:
        # Do NOT auto-derive a pace window from a random fastest lap. That created
        # nonsense targets like 6.867–7.767 when partial/buggy lap records leaked in.
        # The team must manually lock one target lap time per Track Session.
        target = cls._safe_float(merged.get("target_time_seconds"), None)
        # Do not reuse old pace_box_max/license_max values as the locked target.
        # Earlier builds could save partial-lap bugs there; only the explicit
        # target_time_seconds field counts as a real locked target.
        if target is not None and target <= 1.0:
            target = None
        merged["target_time_seconds"] = target
        merged["target_locked"] = bool(target)
        # All mini-games consume the same locked target as a max lap time: clean
        # laps at or faster than the target count. No lower bound, so a great lap
        # is never rejected as "too fast."
        merged["pace_box_min_seconds"] = None
        merged["pace_box_max_seconds"] = target
        merged["license_min_seconds"] = None
        merged["license_max_seconds"] = target
        merged.setdefault("license_required_laps", 5)
        merged.setdefault("license_consecutive", True)
        return merged

    @classmethod
    def _runs_by_driver(cls, context: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
        out: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for r in context.get("session_runs") or []:
            if not isinstance(r, dict):
                continue
            name = cls._driver(r)
            out[name].append(r)
        for name in list(out.keys()):
            out[name].sort(key=lambda r: (cls._safe_float(r.get("created_at"), 0.0) or 0.0, cls._safe_int(r.get("lap"), 0)))
        return out

    @classmethod
    def _track_map_war(cls, context: Dict[str, Any], by_driver: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        board = [r for r in context.get("team_turn_board") or [] if isinstance(r, dict)]
        control = defaultdict(int)
        turns = []
        last_takeover = None
        for row in board:
            driver = cls._safe_text(row.get("fastest_driver"), "Driver")
            roster = by_driver.get(cls._norm_name(driver), {})
            color = roster.get("color") or "#22d3ee"
            control[driver] += 1
            turn = {
                "turn": row.get("turn") or "Turn",
                "owner": driver,
                "color": color,
                "time_seconds": row.get("time_seconds"),
                "display": row.get("display") or cls._fmt_time(row.get("time_seconds")),
                "next_best_driver": row.get("next_best_driver") or "--",
                "next_best_gap": row.get("next_best_gap"),
                "ranking": row.get("ranking") or [],
            }
            turns.append(turn)
            last_takeover = turn
        leader = None
        if control:
            leader_name, count = max(control.items(), key=lambda kv: (kv[1], kv[0]))
            leader = {"driver_name": leader_name, "turns_owned": count, "control_pct": round((count / max(1, len(turns))) * 100.0, 1)}
        return {
            "available": bool(turns),
            "summary": f"{leader['driver_name']} controls {leader['turns_owned']} of {len(turns)} turns." if leader else "Track Map War needs turn data.",
            "leader": leader,
            "turns": turns,
            "control": [{"driver_name": k, "turns_owned": v, "color": (by_driver.get(cls._norm_name(k), {}) or {}).get("color", "#22d3ee")} for k, v in sorted(control.items(), key=lambda kv: (-kv[1], kv[0]))],
            "last_takeover": last_takeover,
        }

    @staticmethod
    def _turn_number(turn_name: Any) -> int:
        m = re.search(r"(\d+)", str(turn_name or ""))
        return int(m.group(1)) if m else 999

    @classmethod
    def _sector_war(cls, context: Dict[str, Any], by_driver: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        board = [r for r in context.get("team_turn_board") or [] if isinstance(r, dict)]
        if not board:
            return {"available": False, "summary": "Sector War needs turn or sector data.", "sectors": [], "leaderboard": []}
        board = sorted(board, key=lambda r: (cls._turn_number(r.get("turn")), str(r.get("turn") or "")))
        n = len(board)
        sector_rows = []
        by_owner = defaultdict(int)
        for sidx in range(3):
            start = int(round(sidx * n / 3.0))
            end = int(round((sidx + 1) * n / 3.0))
            chunk = board[start:end] or []
            counts = defaultdict(int)
            turn_names = []
            for row in chunk:
                driver = cls._safe_text(row.get("fastest_driver"), "Driver")
                counts[driver] += 1
                turn_names.append(str(row.get("turn") or "Turn"))
            if counts:
                owner, count = max(counts.items(), key=lambda kv: (kv[1], kv[0]))
                by_owner[owner] += 1
                roster = by_driver.get(cls._norm_name(owner), {})
                sector_rows.append({
                    "sector": f"Sector {sidx + 1}",
                    "owner": owner,
                    "color": roster.get("color") or "#22d3ee",
                    "turns": turn_names,
                    "owned_turns": count,
                    "samples": len(chunk),
                    "note": "Sector ownership is currently derived from turn-control majority for this combo.",
                })
        leaderboard = [{"driver_name": k, "sectors_owned": v, "color": (by_driver.get(cls._norm_name(k), {}) or {}).get("color", "#22d3ee")} for k, v in sorted(by_owner.items(), key=lambda kv: (-kv[1], kv[0]))]
        return {
            "available": bool(sector_rows),
            "summary": f"{leaderboard[0]['driver_name']} leads Sector War with {leaderboard[0]['sectors_owned']} sector(s)." if leaderboard else "Sector War needs data.",
            "sectors": sector_rows,
            "leaderboard": leaderboard,
        }

    @classmethod
    def _lap_window_result(cls, sec: Optional[float], lo: Optional[float], hi: Optional[float]) -> Tuple[bool, str]:
        if sec is None or sec <= 1:
            return False, "no lap time"
        if hi is None:
            return False, "target time not locked"
        # A goal lap is a maximum allowed clean lap time. Faster laps still count.
        if sec > hi:
            return False, "slower than target"
        return True, "at or faster than target"

    @classmethod
    def _pace_box(cls, context: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
        lo = cls._safe_float(cfg.get("pace_box_min_seconds"), None)
        hi = cls._safe_float(cfg.get("pace_box_max_seconds"), None)
        rows = []
        for driver, runs in cls._runs_by_driver(context).items():
            total = 0
            current = 0
            best = 0
            clean_laps = []
            box_laps = []
            last_reset = "No laps yet."
            incidents = 0
            ignored_timing_laps = 0
            for r in runs:
                raw_sec = cls._safe_float(r.get("best_lap_seconds") or r.get("lap_time_seconds") or r.get("clean_avg_seconds"), None)
                sec = cls._run_lap_seconds(context, r, cfg)
                inc = cls._safe_int(r.get("incidents"), 0)
                incidents += max(0, inc)
                if raw_sec is not None and sec is None:
                    ignored_timing_laps += 1
                    last_reset = "ignored impossible lap time"
                    current = 0
                    continue
                marked_valid = cls._lap_marked_valid(r)
                is_clean = inc <= 0 and bool(sec) and marked_valid
                if is_clean:
                    clean_laps.append(sec)
                inside, reason = cls._lap_window_result(sec, lo, hi)
                if is_clean and inside:
                    total += 1
                    current += 1
                    best = max(best, current)
                    box_laps.append(sec)
                    last_reset = "Active streak inside Pace Box."
                else:
                    if inc > 0:
                        last_reset = f"reset by {inc}x incident"
                    elif not marked_valid:
                        last_reset = "invalid lap"
                    elif raw_sec is not None:
                        last_reset = reason
                    current = 0
            avg = sum(box_laps) / len(box_laps) if box_laps else None
            best_lap = min(box_laps) if box_laps else None
            last_box_lap = box_laps[-1] if box_laps else None
            # Keep the old spread field for compatibility, but do not lead with it.
            # For drivers, the meaningful stat is how much their average target laps
            # are under the locked goal time.
            spread = (max(box_laps) - min(box_laps)) if len(box_laps) >= 2 else 0.0 if box_laps else None
            avg_margin = (hi - avg) if (hi is not None and avg is not None) else None
            best_margin = (hi - best_lap) if (hi is not None and best_lap is not None) else None
            rows.append({
                "driver_name": driver,
                "box_laps": total,
                "current_streak": current,
                "best_streak": best,
                "avg_seconds": round(avg, 3) if avg is not None else None,
                "avg_display": cls._fmt_time(avg),
                "best_lap_seconds": round(best_lap, 3) if best_lap is not None else None,
                "best_lap_display": cls._fmt_time(best_lap),
                "last_box_lap_seconds": round(last_box_lap, 3) if last_box_lap is not None else None,
                "last_box_lap_display": cls._fmt_time(last_box_lap),
                "avg_margin_to_target_seconds": round(avg_margin, 3) if avg_margin is not None else None,
                "avg_margin_display": cls._fmt_margin(avg_margin),
                "avg_margin_short": cls._fmt_margin(avg_margin, short=True),
                "best_margin_to_target_seconds": round(best_margin, 3) if best_margin is not None else None,
                "best_margin_display": cls._fmt_margin(best_margin),
                "best_margin_short": cls._fmt_margin(best_margin, short=True),
                "spread_seconds": round(spread, 3) if spread is not None else None,
                "incidents": incidents,
                "ignored_timing_laps": ignored_timing_laps,
                "last_reset_reason": last_reset,
                "explanation": "Counted-lap average uses only clean laps that were at or faster than the locked target.",
            })
        rows.sort(key=lambda r: (-r.get("box_laps", 0), -r.get("best_streak", 0), r.get("avg_seconds") or 999999, r.get("driver_name") or ""))
        return {
            "available": bool(rows),
            "target_min_seconds": None,
            "target_max_seconds": hi,
            "target_time_seconds": hi,
            "target_locked": bool(hi),
            "target_display": f"{cls._fmt_time(hi)} or faster" if hi else "Set target time",
            "leaderboard": rows,
            "summary": f"{rows[0]['driver_name']} leads Pace Box with {rows[0]['box_laps']} clean target laps." if rows else "Pace Box needs team run laps.",
        }

    @classmethod
    def _license_ready(cls, context: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
        lo = cls._safe_float(cfg.get("license_min_seconds"), None)
        hi = cls._safe_float(cfg.get("license_max_seconds"), None)
        req = max(1, cls._safe_int(cfg.get("license_required_laps"), 5))
        rows = []
        for driver, runs in cls._runs_by_driver(context).items():
            current = 0
            best = 0
            last_failure = "No attempt yet."
            ignored_timing_laps = 0
            for r in runs:
                raw_sec = cls._safe_float(r.get("best_lap_seconds") or r.get("lap_time_seconds") or r.get("clean_avg_seconds"), None)
                sec = cls._run_lap_seconds(context, r, cfg)
                inc = cls._safe_int(r.get("incidents"), 0)
                if raw_sec is not None and sec is None:
                    ignored_timing_laps += 1
                    last_failure = "ignored impossible lap time"
                    current = 0
                    continue
                inside, reason = cls._lap_window_result(sec, lo, hi)
                marked_valid = cls._lap_marked_valid(r)
                if inc <= 0 and marked_valid and inside:
                    current += 1
                    best = max(best, current)
                    last_failure = "Ready streak active."
                else:
                    if inc > 0:
                        last_failure = f"reset by {inc}x incident"
                    elif not marked_valid:
                        last_failure = "invalid lap"
                    elif raw_sec is not None:
                        last_failure = reason
                    current = 0
            ready = current >= req or best >= req
            rows.append({
                "driver_name": driver,
                "ready": bool(ready),
                "current_streak": min(current, req),
                "best_streak": best,
                "required_laps": req,
                "ignored_timing_laps": ignored_timing_laps,
                "progress_display": f"{min(current, req)}/{req}" if not ready else f"{req}/{req}",
                "last_failure_reason": "Race Ready." if ready else last_failure,
            })
        rows.sort(key=lambda r: (not r.get("ready"), -r.get("current_streak", 0), r.get("driver_name") or ""))
        ready_count = len([r for r in rows if r.get("ready")])
        return {
            "available": bool(rows),
            "required_laps": req,
            "target_time_seconds": hi,
            "target_locked": bool(hi),
            "target_display": f"{cls._fmt_time(hi)} or faster" if hi else "Set target time",
            "ready_count": ready_count,
            "total_drivers": len(rows),
            "drivers": rows,
            "summary": f"{ready_count}/{len(rows)} drivers are Race Ready." if rows else "Race Ready needs consecutive clean laps.",
        }

    @classmethod
    def _badges(cls, context: Dict[str, Any], track_map: Dict[str, Any], sector_war: Dict[str, Any], pace_box: Dict[str, Any], license_ready: Dict[str, Any], tow: Dict[str, Any]) -> Dict[str, Any]:
        badges = []
        best_lap = ((context.get("leaderboards") or {}).get("best_lap") or [])
        if best_lap:
            badges.append({"badge": "Fastest", "driver_name": best_lap[0].get("driver_name"), "detail": best_lap[0].get("display")})
        clean = ((context.get("leaderboards") or {}).get("fewest_incidents") or [])
        if clean:
            badges.append({"badge": "Cleanest Driver", "driver_name": clean[0].get("driver_name"), "detail": clean[0].get("display")})
        pb = pace_box.get("leaderboard") or []
        if pb:
            badges.append({"badge": "Pace Box King", "driver_name": pb[0].get("driver_name"), "detail": f"{pb[0].get('box_laps', 0)} target laps"})
        if track_map.get("leader"):
            leader = track_map["leader"]
            badges.append({"badge": "Track Map Warlord", "driver_name": leader.get("driver_name"), "detail": f"{leader.get('turns_owned')} turns owned"})
        sw = sector_war.get("leaderboard") or []
        if sw:
            badges.append({"badge": "Sector Boss", "driver_name": sw[0].get("driver_name"), "detail": f"{sw[0].get('sectors_owned')} sectors owned"})
        lr = license_ready.get("drivers") or []
        for row in lr:
            if row.get("ready"):
                badges.append({"badge": "Race Ready", "driver_name": row.get("driver_name"), "detail": "5 consecutive clean laps"})
        tow_best = (tow.get("leaderboard") or [])[:1]
        if tow_best:
            badges.append({"badge": "Tow Master", "driver_name": tow_best[0].get("driver_name"), "detail": f"{tow_best[0].get('best_score', 0)} points"})
        # Most laps driven from runs.
        counts = defaultdict(int)
        for r in context.get("session_runs") or []:
            if isinstance(r, dict):
                counts[cls._driver(r)] += 1
        if counts:
            name, count = max(counts.items(), key=lambda kv: (kv[1], kv[0]))
            badges.append({"badge": "Most Laps Driven", "driver_name": name, "detail": f"{count} synced lap(s)"})
        return {"available": bool(badges), "badges": badges, "summary": f"{len(badges)} active badge(s) in this Track Session." if badges else "Badges need team data."}

    @classmethod
    def _tow_control(cls, context: Dict[str, Any], settings: Dict[str, Any], roster: List[Dict[str, Any]], live_field: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        sid = cls._safe_text(context.get("track_session_id"), "")
        tow_store = settings.get("tow_control") if isinstance(settings.get("tow_control"), dict) else {}
        state = dict((tow_store.get(sid) or {}) if sid else {})
        leaderboard_store = settings.get("tow_leaderboard") if isinstance(settings.get("tow_leaderboard"), dict) else {}
        leaderboard = list((leaderboard_store.get(sid) or []) if sid else [])
        active = bool(state.get("active"))
        lead_id = cls._safe_text(state.get("lead_driver_id"), "")
        chase_id = cls._safe_text(state.get("chase_driver_id"), "")
        by_id = {r.get("member_id"): r for r in roster}
        lead = by_id.get(lead_id, {})
        chase = by_id.get(chase_id, {})
        # Live gap is best-effort because main's field packet may not expose every pair gap yet.
        gap = cls._safe_float(state.get("current_gap"), None)
        zone = cls._safe_text(state.get("zone"), "waiting" if active else "idle")
        return {
            "available": bool(roster),
            "active": active,
            "lead_driver_id": lead_id,
            "chase_driver_id": chase_id,
            "lead_name": lead.get("driver_name") or state.get("lead_name") or "Lead",
            "chase_name": chase.get("driver_name") or state.get("chase_name") or "Chase",
            "current_gap_seconds": gap,
            "zone": zone,
            "current_run_points": cls._safe_int(state.get("current_run_points"), 0),
            "best_run_points": cls._safe_int(state.get("best_run_points"), 0),
            "last_reset_reason": cls._safe_text(state.get("last_reset_reason"), "Select a pair and start Tow Control." if not active else "Waiting for live gap."),
            "leaderboard": sorted([r for r in leaderboard if isinstance(r, dict)], key=lambda r: -cls._safe_int(r.get("best_score"), 0))[:10],
        }

    @classmethod
    def build_packet(cls, context: Dict[str, Any], settings: Optional[Dict[str, Any]] = None, *, live_field: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        context = dict(context or {})
        settings = dict(settings or {})
        session_id = cls._safe_text(context.get("track_session_id"), "")
        combo_key = cls._safe_text(context.get("combo_key"), "")
        cfg = cls._current_settings(settings, context)
        roster, by_driver = cls._roster(context, settings, live_field)
        track = cls._track_map_war(context, by_driver)
        sector = cls._sector_war(context, by_driver)
        pace = cls._pace_box(context, cfg)
        license_ready = cls._license_ready(context, cfg)
        tow = cls._tow_control(context, settings, roster, live_field)
        badges = cls._badges(context, track, sector, pace, license_ready, tow)
        matched = [r for r in roster if r.get("live_status") == "matched"]
        live_awareness = {
            "available": bool(roster),
            "matched_count": len(matched),
            "total_roster": len(roster),
            "drivers": roster,
            "summary": f"{len(matched)}/{len(roster)} roster driver(s) matched live." if roster else "Roster is empty.",
            "warning": "Exact iRacing names are required for live teammate awareness.",
        }
        return {
            "version": cls.VERSION,
            "available": bool(session_id),
            "team_id": cls._safe_text(context.get("team_id"), ""),
            "track_session_id": session_id,
            "combo_key": combo_key,
            "settings": cfg,
            "roster": roster,
            "live_awareness": live_awareness,
            "track_map_war": track,
            "sector_war": sector,
            "pace_box": pace,
            "license_ready": license_ready,
            "tow_control": tow,
            "badges": badges,
            "help": cls.HELP,
            "speech_events": [],
            "updated_at": time.time(),
        }
