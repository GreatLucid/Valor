"""
VALOR TEAM HUB SEMANTICS — V2
Deterministic multi-driver insights for Team Hub:
- roster-aware driver cards
- PB + last-four baseline display
- turn-by-turn fastest teammate board
- Team Optimal insight baseline
- Team Hub PTT answers
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Optional


class TeamHubSemanticsBuilder:
    @staticmethod
    def _safe_float(value, default=None):
        try:
            if value in [None, "", "--", "Unknown", "Unavailable", "None"]:
                return default
            return float(value)
        except Exception:
            return default

    @staticmethod
    def _safe_int(value, default=0):
        try:
            return int(float(value))
        except Exception:
            return default

    @staticmethod
    def _fmt_time(value):
        sec = TeamHubSemanticsBuilder._safe_float(value, None)
        if sec is None or sec <= 0:
            return "--"
        mins = int(sec // 60)
        rem = sec - mins * 60
        return f"{mins}:{rem:06.3f}" if mins else f"{rem:.3f}"

    MIN_VALID_LAP_SECONDS = 10.0
    MIN_REFERENCE_LAP_RATIO = 0.65

    @classmethod
    def _valid_lap_time(cls, value, reference=None):
        sec = cls._safe_float(value, None)
        if sec is None or sec <= 0:
            return None
        if sec < cls.MIN_VALID_LAP_SECONDS:
            return None
        ref = cls._safe_float(reference, None)
        if ref and ref > cls.MIN_VALID_LAP_SECONDS and sec < ref * cls.MIN_REFERENCE_LAP_RATIO:
            return None
        return sec

    @classmethod
    def _filter_lap_times(cls, values, reference=None):
        raw = [cls._safe_float(v, None) for v in values or []]
        raw = [x for x in raw if x is not None and x > 0]
        ref = cls._safe_float(reference, None)
        if ref is None:
            large = sorted([x for x in raw if x >= cls.MIN_VALID_LAP_SECONDS])
            if len(large) >= 3:
                ref = large[len(large) // 2]
        return [x for x in raw if cls._valid_lap_time(x, ref) is not None]

    @staticmethod
    def _driver(row):
        return str((row or {}).get("driver_name") or (row or {}).get("driverName") or "Driver").strip() or "Driver"

    @staticmethod
    def _identity(row):
        row = row or {}
        session_key = str(row.get("session_key") or row.get("sessionKey") or "").strip()
        if session_key:
            return f"session:{session_key}"
        seat_key = str(row.get("seat_key") or row.get("seatKey") or "").strip()
        if seat_key:
            return f"seat:{seat_key}"
        member_id = str(row.get("member_id") or row.get("memberId") or row.get("_id") or "").strip()
        if member_id:
            return f"member:{member_id}"
        return f"driver:{TeamHubSemanticsBuilder._driver(row).lower()}"

    @classmethod
    def build_context(cls, team_store: Dict[str, Any], *, current_team_id: str = "", current_session_id: str = "", active_reference: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        store = team_store if isinstance(team_store, dict) else {}
        teams = store.get("teams") or {}
        sessions = store.get("track_sessions") or {}
        baselines = store.get("baselines") or {}
        members = store.get("members") or {}
        runs = store.get("runs") or []
        current_session_key = str(store.get("_current_session_key") or store.get("current_session_key") or "").strip()

        team = teams.get(current_team_id) if current_team_id else None
        if not team and teams:
            current_team_id, team = next(iter(teams.items()))
        session = sessions.get(current_session_id) if current_session_id else None
        if session and str(session.get("status") or "").lower() in {"archived", "deleted", "inactive"}:
            session = None
            current_session_id = ""
        if not session:
            for sid, s in sessions.items():
                if not isinstance(s, dict):
                    continue
                if str(s.get("status") or "").lower() in {"archived", "deleted", "inactive"}:
                    continue
                if not current_team_id or s.get("team_id") == current_team_id:
                    current_session_id, session = sid, s
                    break

        session_baselines = [b for b in baselines.values() if isinstance(b, dict) and str(b.get("status") or "").lower() not in {"archived", "deleted", "inactive", "local_archived"} and (not current_session_id or b.get("track_session_id") == current_session_id)]
        session_baselines = cls._sort_baselines(session_baselines)
        session_runs = [r for r in runs if isinstance(r, dict) and (not current_session_id or r.get("track_session_id") == current_session_id)]
        roster = [m for m in members.values() if isinstance(m, dict) and (not current_team_id or m.get("team_id") == current_team_id)]
        track_sessions = cls._sort_track_sessions([s for s in sessions.values() if isinstance(s, dict) and str(s.get("status") or "").lower() not in {"archived", "deleted", "inactive"} and (not current_team_id or s.get("team_id") == current_team_id)])

        # Keep driver identity seat/access-key based. If old baselines/runs were
        # saved as "Driver" before the owner entered a real name, relabel them
        # in the UI packet from the verified roster session key instead of
        # creating a separate fake Driver card.
        try:
            by_session = {}
            for m in roster:
                if isinstance(m, dict):
                    sk = str(m.get("session_key") or m.get("sessionKey") or "").strip()
                    dn = str(m.get("driver_name") or m.get("driverName") or "").strip()
                    if sk and dn and dn.lower() != "driver":
                        by_session[sk] = dn
            def _identity_rows(rows):
                out = []
                for row in rows or []:
                    if not isinstance(row, dict):
                        continue
                    nr = dict(row)
                    sk = str(nr.get("session_key") or nr.get("sessionKey") or "").strip()
                    if sk in by_session:
                        nr["driver_name"] = by_session[sk]
                        nr["driverName"] = by_session[sk]
                    out.append(nr)
                return out
            session_baselines = _identity_rows(session_baselines)
            session_runs = _identity_rows(session_runs)
        except Exception:
            pass

        cards = cls.driver_cards(session_baselines, session_runs, roster, current_session_key=current_session_key)
        leaderboards = cls.leaderboards(session_baselines, session_runs)
        turn_board = cls.team_turn_board(session_baselines, session_runs)
        team_optimal = cls.team_optimal(turn_board, session_baselines)
        insights = cls.team_insights(session_baselines, session_runs, cards, turn_board, team_optimal)

        return {
            "available": bool(team or session or session_baselines),
            "team_id": current_team_id,
            "team_name": (team or {}).get("team_name") or "No team selected",
            "team_slug": (team or {}).get("team_slug") or "",
            "plan_name": (team or {}).get("plan_name") or "",
            "plan_code": (team or {}).get("plan_code") or "",
            "seat_limit": (team or {}).get("seat_limit") or 0,
            "session_limit": (team or {}).get("session_limit") or 0,
            "baseline_limit": (team or {}).get("baseline_limit") or 5,
            "seats_used": (team or {}).get("seats_used") or len(roster),
            "member_roster": roster,
            "track_sessions": track_sessions,
            "track_session_id": current_session_id,
            "track_session_name": (session or {}).get("name") or "No Track Session selected",
            "track_key": (session or {}).get("track_key") or "",
            "car_key": (session or {}).get("car_key") or "",
            "combo_key": (session or {}).get("combo_key") or "",
            "goal": (session or {}).get("goal") or "",
            "active_reference": active_reference or {},
            "active_baselines": session_baselines,
            "session_runs": session_runs,
            "driver_cards": cards,
            "leaderboards": leaderboards,
            "team_turn_board": turn_board,
            "team_optimal": team_optimal,
            "team_insights": insights,
        }

    @classmethod
    def _sort_track_sessions(cls, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return sorted(rows or [], key=lambda r: (cls._safe_int(r.get("session_index"), 999), str(r.get("name") or "")))

    @classmethod
    def _sort_baselines(cls, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        def key(r):
            driver = cls._driver(r).lower()
            slot = str(r.get("baseline_slot") or "LAST_9").upper()
            order = 0 if slot == "PB" else cls._safe_int(slot.replace("LAST_", ""), 9)
            lap = cls._safe_float(r.get("lap_time_seconds"), 999999) or 999999
            return (driver, order, lap)
        return sorted(rows or [], key=key)

    @classmethod
    def driver_cards(cls, baselines: List[Dict[str, Any]], runs: List[Dict[str, Any]], roster: Optional[List[Dict[str, Any]]] = None, current_session_key: str = "") -> List[Dict[str, Any]]:
        """Build driver cards by seat/access-key identity, not by display name.

        The important rule: changing your display name must rename the same seat,
        not create a second driver. Older cached/cloud rows may not have a
        sessionKey because early Team Hub builds did not preserve it on runs; if
        there is only one known active identity in the roster, those orphan rows
        are safely folded into that identity instead of creating a fake driver.
        """
        current_session_key = str(current_session_key or "").strip()
        by_identity: Dict[str, Dict[str, Any]] = {}
        alias_by_session: Dict[str, str] = {}
        active_identities = set()
        current_identity = ""

        def _clean_name(value):
            return str(value or "").strip() or "Driver"

        for m in roster or []:
            if not isinstance(m, dict):
                continue
            if str(m.get("status") or "active").lower() in {"archived", "deleted", "inactive"}:
                continue
            ident = cls._identity(m)
            driver = cls._driver(m)
            role = m.get("role") or "driver"
            sk = str(m.get("session_key") or m.get("sessionKey") or "").strip()
            if sk:
                alias_by_session[sk] = ident
                if sk == current_session_key:
                    current_identity = ident
            active_identities.add(ident)
            by_identity.setdefault(ident, {
                "identity": ident,
                "driver_name": driver,
                "baselines": [],
                "runs": [],
                "role": role,
                "session_key": sk,
                "roster_only": True,
            })
            # Prefer server-confirmed current display name.
            by_identity[ident]["driver_name"] = driver
            by_identity[ident]["role"] = role

        sole_identity = ""
        if len(active_identities) == 1:
            sole_identity = next(iter(active_identities))

        def identity_for(row):
            row = row or {}
            sk = str(row.get("session_key") or row.get("sessionKey") or "").strip()
            if sk and sk in alias_by_session:
                return alias_by_session[sk]
            if sk:
                return cls._identity(row)
            # Early V2.7/V2.8 run rows could arrive without sessionKey. In a
            # one-driver/team-owner test, fold those old rows into the verified
            # seat instead of showing a stale driver-name card.
            if current_identity:
                return current_identity
            if sole_identity:
                return sole_identity
            return cls._identity(row)

        for b in baselines or []:
            if not isinstance(b, dict):
                continue
            ident = identity_for(b)
            driver = cls._driver(b)
            card = by_identity.setdefault(ident, {"identity": ident, "driver_name": driver, "baselines": [], "runs": [], "role": "driver", "session_key": "", "roster_only": False})
            # Once data lands on a roster identity, keep the roster/current name.
            if str(card.get("driver_name") or "").strip().lower() in {"", "driver"}:
                card["driver_name"] = driver
            card["baselines"].append(b)
            card["roster_only"] = False

        for r in runs or []:
            if not isinstance(r, dict):
                continue
            ident = identity_for(r)
            driver = cls._driver(r)
            card = by_identity.setdefault(ident, {"identity": ident, "driver_name": driver, "baselines": [], "runs": [], "role": "driver", "session_key": "", "roster_only": False})
            if str(card.get("driver_name") or "").strip().lower() in {"", "driver"}:
                card["driver_name"] = driver
            card["runs"].append(r)
            card["roster_only"] = False

        cards = []
        for ident, card in by_identity.items():
            # Driver Cards are data cards, not a raw roster list. Hide stale
            # roster-only rows that were left behind by older name-change builds.
            if not card.get("baselines") and not card.get("runs") and ident != current_identity:
                continue
            baseline_laps = cls._filter_lap_times([b.get("lap_time_seconds") for b in card["baselines"]])
            pb_rows = [b for b in card["baselines"] if str(b.get("baseline_slot") or "").upper() == "PB"]
            pb_candidates = cls._filter_lap_times([b.get("lap_time_seconds") for b in pb_rows])
            ref_lap = min(pb_candidates or baseline_laps) if (pb_candidates or baseline_laps) else None
            run_laps = cls._filter_lap_times([r.get("best_lap_seconds") or r.get("lap_time_seconds") or r.get("clean_avg_seconds") for r in card["runs"]], reference=ref_lap)
            best = min(baseline_laps + run_laps) if (baseline_laps or run_laps) else None
            pb = min(pb_candidates, default=best)
            inc = sum(cls._safe_int(r.get("incidents") or r.get("incident_count"), 0) for r in card["runs"])
            weak = cls._weakest_turn_from_runs(card["runs"])
            strongest = cls._strongest_turn_from_baselines(card["baselines"])
            cards.append({
                "identity": ident,
                "driver_name": _clean_name(card.get("driver_name")),
                "role": card.get("role") or "driver",
                "is_current": bool(ident == current_identity),
                "best_lap_seconds": round(best, 3) if best else None,
                "best_lap": cls._fmt_time(best),
                "pb_seconds": round(pb, 3) if pb else None,
                "pb": cls._fmt_time(pb),
                "baseline_count": len(card["baselines"]),
                "run_count": len(card["runs"]),
                "incidents": inc,
                "weakest_turn": weak or "--",
                "strongest_turn": strongest or "--",
                "trend": "building" if len(card["runs"]) < 2 else "tracking",
            })
        cards.sort(key=lambda r: (0 if r.get("is_current") else 1, cls._safe_float(r.get("best_lap_seconds"), 999999) or 999999))
        return cards

    @classmethod
    def _weakest_turn_from_runs(cls, runs):
        turn_loss = defaultdict(float)
        for r in runs or []:
            rows = r.get("weak_turns") or r.get("turn_summary") or []
            if isinstance(rows, dict):
                rows = rows.values()
            for row in rows or []:
                if isinstance(row, dict):
                    t = str(row.get("turn") or row.get("turn_name") or "").strip()
                    loss = cls._safe_float(row.get("avg_loss") or row.get("loss") or row.get("time_loss_seconds"), 0.0) or 0.0
                    if t and loss > 0:
                        turn_loss[t] += loss
        return max(turn_loss.items(), key=lambda kv: kv[1])[0] if turn_loss else None

    @classmethod
    def _strongest_turn_from_baselines(cls, baselines):
        # Strongest means the driver owns at least one fastest turn in Team Turn Board; filled in later by board when rendered.
        return "--"

    @classmethod
    def leaderboards(cls, baselines: List[Dict[str, Any]], runs: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
        by_identity = {}
        baseline_reference_values = cls._filter_lap_times([b.get("lap_time_seconds") for b in baselines or []])
        baseline_reference = min(baseline_reference_values) if baseline_reference_values else None
        for b in baselines or []:
            sec = cls._valid_lap_time(b.get("lap_time_seconds"), baseline_reference)
            if not sec:
                continue
            ident = cls._identity(b)
            driver = cls._driver(b)
            current = by_identity.get(ident)
            if current is None or sec < current["value"]:
                by_identity[ident] = {
                    "identity": ident,
                    "driver_name": driver,
                    "value": round(sec, 3),
                    "display": cls._fmt_time(sec),
                    "baseline_id": b.get("baseline_id") or b.get("pack_id"),
                    "slot": "PB" if str(b.get("baseline_slot") or "").upper() == "PB" else "BEST",
                }
        pace = list(by_identity.values())
        pace.sort(key=lambda r: r["value"])

        clean_best = {}
        per_identity_inc = defaultdict(int)
        for r in runs or []:
            ident = cls._identity(r)
            driver = cls._driver(r)
            inc = cls._safe_int(r.get("incidents") or r.get("incident_count"), 0)
            per_identity_inc[ident] += inc
            avg = cls._valid_lap_time(r.get("clean_avg_seconds") or r.get("best_lap_seconds") or r.get("lap_time_seconds"), baseline_reference)
            if avg:
                cur = clean_best.get(ident)
                if cur is None or (inc, avg) < (cur.get("incidents", 999), cur.get("value", 999999)):
                    clean_best[ident] = {"identity": ident, "driver_name": driver, "value": round(avg, 3), "display": cls._fmt_time(avg), "incidents": inc}
        clean = list(clean_best.values())
        clean.sort(key=lambda r: (r.get("incidents", 0), r["value"]))
        # Choose a display name for incident rows from clean or pace, falling back to identity.
        names = {r.get("identity"): r.get("driver_name") for r in pace + clean if r.get("identity")}
        incidents = [{"identity": ident, "driver_name": names.get(ident) or ident.replace("session:", "Driver ")[:32], "value": v, "display": f"{v}x"} for ident, v in per_identity_inc.items()]
        incidents.sort(key=lambda r: r["value"])
        return {"best_lap": pace[:20], "clean_average": clean[:20], "fewest_incidents": incidents[:20]}

    @classmethod
    def _turn_rows_from_baseline(cls, baseline: Dict[str, Any]) -> List[Dict[str, Any]]:
        rows = baseline.get("turn_summary") or baseline.get("turns") or []
        if isinstance(rows, dict):
            rows = list(rows.values())
        if not rows and isinstance(baseline.get("lap_summary"), dict):
            rows = baseline["lap_summary"].get("turn_summary") or []
        out = []
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            name = str(row.get("turn") or row.get("turn_name") or row.get("name") or "").strip()
            if not name:
                continue
            # Prefer actual driver turn time. Fall back to baseline time + loss when only comparison output exists.
            turn_time = cls._safe_float(row.get("driver_turn_time_seconds") or row.get("turn_time_seconds"), None)
            if turn_time is None:
                base_time = cls._safe_float(row.get("baseline_turn_time_seconds"), None)
                loss = cls._safe_float(row.get("time_loss_seconds"), 0.0) or 0.0
                if base_time:
                    turn_time = base_time + max(0.0, loss)
            out.append({**row, "turn": name, "turn_time_seconds": turn_time})
        return out

    @classmethod
    def team_turn_board(cls, baselines: List[Dict[str, Any]], runs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        by_turn: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for b in baselines or []:
            driver = cls._driver(b)
            for row in cls._turn_rows_from_baseline(b):
                sec = cls._safe_float(row.get("turn_time_seconds"), None)
                if sec is None:
                    continue
                by_turn[row["turn"]].append({
                    "turn": row["turn"],
                    "driver_name": driver,
                    "time_seconds": round(sec, 3),
                    "display": cls._fmt_time(sec),
                    "baseline_id": b.get("baseline_id") or b.get("pack_id"),
                    "baseline_slot": b.get("baseline_slot") or "",
                    "note": cls._turn_note(row),
                    "row": row,
                })
        board = []
        for turn, rows in by_turn.items():
            rows.sort(key=lambda r: r.get("time_seconds") or 999999)
            best = rows[0]
            leader_time = cls._safe_float(best.get("time_seconds"), None)
            next_best = rows[1] if len(rows) > 1 else None
            gap = None
            if next_best:
                gap = round((next_best.get("time_seconds") or 0) - (best.get("time_seconds") or 0), 3)
            ranking = []
            seen_driver_slots = set()
            for i, rr in enumerate(rows):
                sec = cls._safe_float(rr.get("time_seconds"), None)
                loss = None
                if sec is not None and leader_time is not None:
                    loss = round(max(0.0, sec - leader_time), 3)
                key = (str(rr.get("driver_name") or "").lower(), str(rr.get("baseline_slot") or ""), str(rr.get("baseline_id") or ""))
                if key in seen_driver_slots:
                    continue
                seen_driver_slots.add(key)
                ranking.append({
                    "rank": len(ranking) + 1,
                    "driver_name": rr.get("driver_name") or "Driver",
                    "time_seconds": sec,
                    "display": rr.get("display") or cls._fmt_time(sec),
                    "loss_to_leader": loss,
                    "loss_display": "+0.000" if not loss else f"+{loss:.3f}",
                    "baseline_id": rr.get("baseline_id"),
                    "baseline_slot": rr.get("baseline_slot") or "",
                    "note": rr.get("note") or "",
                })
            board.append({
                "turn": turn,
                "fastest_driver": best.get("driver_name"),
                "time_seconds": best.get("time_seconds"),
                "display": best.get("display"),
                "baseline_id": best.get("baseline_id"),
                "next_best_driver": next_best.get("driver_name") if next_best else "--",
                "next_best_gap": gap,
                "note": best.get("note") or "Fastest verified team segment.",
                "samples": len(rows),
                "ranking": ranking,
            })
        def turn_key(row):
            import re
            m = re.search(r"(\d+)", str(row.get("turn") or ""))
            return (int(m.group(1)) if m else 999, str(row.get("turn") or ""))
        board.sort(key=turn_key)
        return board

    @classmethod
    def _turn_note(cls, row):
        root = row.get("root_cause_stage") or row.get("root_cause") or ""
        vis = row.get("visible_loss_stage") or ""
        if root:
            return f"Reference issue marker: {root}."
        if vis:
            return f"Visible phase: {vis}."
        brake = cls._safe_float(row.get("driver_max_brake_pct"), None)
        throttle = row.get("driver_throttle_phase")
        if brake is not None:
            return f"Peak brake {brake:.0f}%."
        if throttle not in [None, ""]:
            return f"Throttle pickup phase {throttle}."
        return "Fastest verified team segment."

    @classmethod
    def team_optimal(cls, turn_board: List[Dict[str, Any]], baselines: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """Estimate a practical team-optimal lap from real full-lap anchors.

        V4.4 makes this deliberately less fantasy-based. The old estimate used
        the fastest full lap as an anchor, then subtracted every teammate's best
        turn improvement. That is directionally useful, but still a little too
        optimistic because drivers cannot always combine every isolated best
        segment without transition cost, tire state differences, traffic, or
        rhythm changes.

        New rules:
        - Start from the fastest verified full lap.
        - Only count turn gains where the anchor driver has a matching turn time.
        - Ignore noise-level gains below 0.015s.
        - Cap each turn gain to a realistic slice of that turn.
        - Apply a transition/rhythm penalty and a practical realization factor.
        The UI still calls this an estimate/insight, not a driveable baseline.
        """
        baselines = [b for b in (baselines or []) if isinstance(b, dict)]
        if not baselines or not turn_board:
            return {"available": False, "lap_time_seconds": None, "lap_time_display": "--", "turns": [], "mode": "practical_full_lap_anchor"}

        fastest = min(baselines, key=lambda b: cls._safe_float(b.get("lap_time_seconds"), 999999) or 999999)
        anchor_lap = cls._safe_float(fastest.get("lap_time_seconds"), None)
        if not anchor_lap:
            return {"available": False, "lap_time_seconds": None, "lap_time_display": "--", "turns": [], "mode": "practical_full_lap_anchor"}

        anchor_driver = cls._driver(fastest)
        anchor_turns = {}
        for row in cls._turn_rows_from_baseline(fastest):
            t = str(row.get("turn") or "").strip()
            sec = cls._safe_float(row.get("turn_time_seconds"), None)
            if t and sec:
                anchor_turns[t] = sec

        used = []
        raw_gain = 0.0
        capped_raw_gain = 0.0
        contributing_drivers = set()
        for row in turn_board or []:
            turn = str(row.get("turn") or "").strip()
            best_sec = cls._safe_float(row.get("time_seconds"), None)
            anchor_sec = cls._safe_float(anchor_turns.get(turn), None)
            if not turn or best_sec is None or anchor_sec is None:
                continue
            gain = max(0.0, anchor_sec - best_sec)
            # Timing noise / rounding can make a fake optimal look too perfect.
            if gain <= 0.015:
                continue
            # A single corner cannot realistically donate half its segment time.
            # This protects against bad turn windows or mixed segment definitions.
            turn_cap = max(0.03, min(0.75, anchor_sec * 0.25))
            usable_gain = min(gain, turn_cap)
            raw_gain += gain
            capped_raw_gain += usable_gain
            driver = str(row.get("fastest_driver") or "Driver").strip() or "Driver"
            contributing_drivers.add(driver)
            used.append({
                "turn": turn,
                "driver_name": driver,
                "time_seconds": round(best_sec, 3),
                "display": cls._fmt_time(best_sec),
                "gain_vs_anchor": round(usable_gain, 3),
                "raw_gain_vs_anchor": round(gain, 3),
                "gain_capped": bool(usable_gain < gain - 0.0005),
            })

        if not used:
            return {
                "available": False,
                "anchor_driver": anchor_driver,
                "anchor_lap_seconds": round(anchor_lap, 3),
                "anchor_lap_display": cls._fmt_time(anchor_lap),
                "lap_time_seconds": None,
                "lap_time_display": "--",
                "estimated_gain_seconds": 0.0,
                "raw_gain_seconds": 0.0,
                "turns": [],
                "mode": "practical_full_lap_anchor",
            }

        # Transition/rhythm penalty: more borrowed turns and more drivers means
        # a theoretical lap is less directly repeatable. This is intentionally
        # conservative so the number looks like a practical target, not fantasy.
        transition_penalty = 0.025 * len(used) + 0.075 * max(0, len(contributing_drivers) - 1)
        practical_gain = max(0.0, capped_raw_gain - transition_penalty)
        practical_gain *= 0.88

        # Absolute guardrail: even if segment math is dirty, never claim a team
        # optimal gain bigger than a believable window for a full lap.
        max_gain = max(0.0, min(anchor_lap * 0.04, 4.0))
        capped = practical_gain > max_gain
        practical_gain = min(practical_gain, max_gain)
        estimated = max(0.0, anchor_lap - practical_gain)

        confidence = "medium"
        if raw_gain > capped_raw_gain + 0.10 or len(contributing_drivers) > 2:
            confidence = "conservative"
        if len(used) <= 2 and practical_gain < 0.25:
            confidence = "high"

        return {
            "available": bool(used),
            "anchor_driver": anchor_driver,
            "anchor_lap_seconds": round(anchor_lap, 3),
            "anchor_lap_display": cls._fmt_time(anchor_lap),
            "lap_time_seconds": round(estimated, 3),
            "lap_time_display": cls._fmt_time(estimated),
            "estimated_gain_seconds": round(practical_gain, 3),
            "raw_gain_seconds": round(raw_gain, 3),
            "capped_raw_gain_seconds": round(capped_raw_gain, 3),
            "transition_penalty_seconds": round(transition_penalty, 3),
            "capped": bool(capped),
            "confidence": confidence,
            "turns": used,
            "mode": "practical_full_lap_anchor",
            "note": "Practical estimate from fastest full lap plus usable teammate turn gains, with transition/rhythm penalty applied.",
        }

    @classmethod
    def team_insights(cls, baselines, runs, cards, turn_board, team_optimal):
        insights: Dict[str, Any] = {"summary": "Team Hub is waiting for shared baselines.", "bullets": []}
        if baselines:
            best = min(baselines, key=lambda b: cls._safe_float(b.get("lap_time_seconds"), 999999) or 999999)
            insights["best_baseline"] = best
            insights["bullets"].append(f"Fastest baseline is {cls._driver(best)} at {cls._fmt_time(best.get('lap_time_seconds'))}.")
        if cards:
            cleanest = min(cards, key=lambda c: (cls._safe_int(c.get("incidents"), 0), cls._safe_float(c.get("best_lap_seconds"), 999999) or 999999))
            insights["bullets"].append(f"Cleanest current card is {cleanest.get('driver_name')} with {cleanest.get('incidents',0)}x incidents recorded.")
        if turn_board:
            owners = defaultdict(int)
            for row in turn_board:
                owners[row.get("fastest_driver") or "Driver"] += 1
            leader, count = max(owners.items(), key=lambda kv: kv[1])
            insights["bullets"].append(f"{leader} owns the most fastest-turn references right now: {count} turn(s).")
        if team_optimal and team_optimal.get("available"):
            gain = team_optimal.get("estimated_gain_seconds")
            anchor = team_optimal.get("anchor_lap_display") or "the fastest full lap"
            insights["bullets"].append(f"Team Optimal is estimated from {anchor}, with about {gain:.3f}s available from teammate-owned turns." if isinstance(gain, (int, float)) else "Team Optimal is estimated from the fastest full lap plus teammate-owned turns.")
        if insights["bullets"]:
            insights["summary"] = " ".join(insights["bullets"][:2])
        return insights

    @classmethod
    def _answer_team_games_question(cls, t: str, games: Dict[str, Any]) -> Optional[str]:
        if not isinstance(games, dict) or not games:
            return None
        if any(p in t for p in ["track map war", "map war", "turn war", "own the track", "owns the track", "turns do i own", "turns should i steal"]):
            tm = games.get("track_map_war") or {}
            if not tm.get("available"):
                return "Track Map War needs verified turn-board data for this Team Hub Track Session."
            leader = tm.get("leader") or {}
            if "steal" in t:
                turns = tm.get("turns") or []
                if turns:
                    row = turns[0]
                    return f"Track Map War target: steal {row.get('turn')} from {row.get('owner')}. Their reference is {row.get('display')}."
            return tm.get("summary") or f"{leader.get('driver_name', 'A teammate')} controls {leader.get('turns_owned', 0)} turns."
        if any(p in t for p in ["sector war", "sector owns", "owns sector", "who owns sector"]):
            sw = games.get("sector_war") or {}
            if not sw.get("available"):
                return "Sector War needs turn or sector data for this Team Hub Track Session."
            return sw.get("summary") or "Sector War is live."
        if any(p in t for p in ["pace box", "box laps", "inside the box", "pace streak"]):
            pb = games.get("pace_box") or {}
            if not pb.get("available"):
                return "Pace Box needs clean synced laps in this Team Hub Track Session."
            rows = pb.get("leaderboard") or []
            if "why" in t or "reset" in t:
                row = rows[0] if rows else {}
                return f"Pace Box target is {pb.get('target_display')}. Current leading reset reason: {row.get('last_reset_reason', 'no reset reason yet')}."
            if rows:
                row = rows[0]
                return f"Pace Box leader is {row.get('driver_name')} with {row.get('box_laps', 0)} clean in-window lap(s). Best streak is {row.get('best_streak', 0)}. Target window is {pb.get('target_display')}."
            return pb.get("summary") or "Pace Box is waiting for laps."
        if any(p in t for p in ["license", "race ready", "five lap", "5 lap", "ready test"]):
            lr = games.get("license_ready") or {}
            if not lr.get("available"):
                return "The 5-lap License Ready test needs clean consecutive laps inside the target window."
            rows = lr.get("drivers") or []
            not_ready = [r for r in rows if not r.get("ready")]
            if not_ready:
                r = not_ready[0]
                return f"Race Ready: {lr.get('ready_count', 0)}/{lr.get('total_drivers', 0)} drivers are ready. {r.get('driver_name')} is at {r.get('progress_display')} and last reset was {r.get('last_failure_reason')}."
            return f"Race Ready complete. {lr.get('ready_count', 0)}/{lr.get('total_drivers', 0)} drivers have passed the 5 consecutive lap test."
        if any(p in t for p in ["tow control", "tow score", "tow master", "tow target"]):
            tow = games.get("tow_control") or {}
            if not tow.get("available"):
                return "Tow Control needs at least two roster drivers in this Team Hub session."
            if tow.get("active"):
                gap = tow.get("current_gap_seconds")
                gap_txt = f" Gap is {gap:.2f}s." if isinstance(gap, (int, float)) else ""
                return f"Tow Control is active: {tow.get('chase_name')} chasing {tow.get('lead_name')}. Zone is {tow.get('zone')}.{gap_txt} Current run is {tow.get('current_run_points', 0)} points."
            return "Tow Control is idle. Select a lead driver and chase driver from the roster, then start the challenge."
        if any(p in t for p in ["badge", "badges", "who has fastest", "cleanest badge"]):
            bd = games.get("badges") or {}
            badges = bd.get("badges") or []
            if not badges:
                return "Badges need team laps, turn ownership, Pace Box results, or License Ready progress."
            top = badges[:4]
            return "Active Team Hub badges: " + "; ".join([f"{b.get('badge')}: {b.get('driver_name')} ({b.get('detail')})" for b in top]) + "."
        if any(p in t for p in ["who is on track", "team on track", "live awareness", "teammates on track"]):
            live = games.get("live_awareness") or {}
            drivers = live.get("drivers") or []
            matched = [d for d in drivers if d.get("live_status") == "matched"]
            if matched:
                return "Live team awareness: " + ", ".join([d.get("driver_name") or "Driver" for d in matched]) + " matched on track."
            return live.get("warning") or "No teammates are matched live. Check exact iRacing names in the roster."
        return None

    @classmethod
    def answer_question(cls, text: str, context: Dict[str, Any]) -> Optional[str]:
        t = f" {str(text or '').lower()} "
        if not context or not context.get("available"):
            return "Team Hub is not joined yet. Enter the team name, team password, and driver name, then join the team."
        ref = context.get("active_reference") or {}
        games = context.get("team_games") if isinstance(context.get("team_games"), dict) else {}
        game_answer = cls._answer_team_games_question(t, games)
        if game_answer:
            return game_answer
        if any(p in t for p in ["what baseline", "which baseline", "what reference", "driving against"]):
            label = ref.get("display_name") or ref.get("driver_name") or ref.get("baseline_slot") or "Valor Official Baseline"
            lap = cls._fmt_time(ref.get("lap_time_seconds")) if ref.get("lap_time_seconds") else ""
            return f"You are driving against {label}{(' at ' + lap) if lap and lap != '--' else ''}."
        if "turn" in t and any(p in t for p in ["fastest", "best", "quickest"]):
            import re
            m = re.search(r"turn\s*(\d+[a-z]?)", t)
            board = context.get("team_turn_board") or []
            if m:
                needle = m.group(1).lower()
                for row in board:
                    if needle in str(row.get("turn") or "").lower():
                        return f"Fastest in {row.get('turn')} is {row.get('fastest_driver')} at {row.get('display')}. {row.get('note')}"
            if board:
                row = board[0]
                return f"The Team Turn Board is live. First listed fastest segment is {row.get('turn')}: {row.get('fastest_driver')} at {row.get('display')}."
            return "I do not have turn-by-turn baseline data synced yet."
        if "team optimal" in t:
            opt = context.get("team_optimal") or {}
            if opt.get("available"):
                return f"Team Optimal is {opt.get('lap_time_display')} as an insight baseline, built from the fastest verified team turns. It is not driveable yet."
            return "Team Optimal needs turn-by-turn baseline data before I can build it."
        if "who" in t and any(p in t for p in ["fastest", "best lap", "quickest"]):
            board = (context.get("leaderboards") or {}).get("best_lap") or []
            if board:
                row = board[0]
                return f"Fastest team baseline is {row.get('driver_name')} at {row.get('display')}."
            return "No team baseline has a valid lap time yet."
        if any(p in t for p in ["most consistent", "cleanest", "fewest incidents"]):
            board = (context.get("leaderboards") or {}).get("fewest_incidents") or []
            if board:
                row = board[0]
                return f"Cleanest driver in this Track Session is {row.get('driver_name')} with {row.get('display')}."
            return "I need synced runs with incident data before ranking consistency."
        if any(p in t for p in ["team losing", "team weakness", "weakest"]):
            ins = context.get("team_insights") or {}
            return ins.get("summary") or "I need more team laps before calling a team weakness."
        if any(p in t for p in ["homework", "practice plan", "what should we practice"]):
            board = context.get("team_turn_board") or []
            focus = board[0].get("turn") if board else "the biggest repeated loss turn"
            return f"Team homework: run a clean 10-lap block focused on {focus}. Compare brake point, release shape, minimum speed, and throttle pickup against the selected reference."
        if any(p in t for p in ["compare me", "where am i losing", "losing to"]):
            label = ref.get("display_name") or ref.get("driver_name") or "the selected reference"
            return f"Use the selected reference, {label}. After one clean Team Drive lap, I can compare turn losses, brake timing, trail release, minimum speed, and throttle pickup against it."
        return None
