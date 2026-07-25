"""
VALOR OPPONENT MODEL
Deterministic nearby-opponent packet builder for live racecraft questions.

Scope:
- Keeps the original nearby-opponent contract intact.
- Adds compact race-window intelligence for catch / defend-to-end PTT calls.
- Adds session-local opponent turn knowledge from verified lap-distance timing.
- Does not pretend to know opponent telemetry. Catch projections are based only on
  verified gaps, last-lap gap delta, recent lap pace, and remaining race window.
  Opponent corner strength is segment timing only, not brake/throttle inference.
"""
import json
import re
from valor_time_speech import delta_to_speech, lap_time_to_speech


class OpponentModelBuilder:
    @staticmethod
    def _parse(packet):
        try:
            if isinstance(packet, dict):
                return dict(packet)
            if packet in [None, "", "Unknown", "Unavailable"]:
                return {}
            return json.loads(str(packet))
        except Exception:
            return {}

    @staticmethod
    def _safe_float(value, default=None):
        try:
            if value in [None, "", "Unknown", "Unavailable", "None"]:
                return default
            return float(value)
        except Exception:
            return default

    @staticmethod
    def _safe_int(value, default=None):
        try:
            if value in [None, "", "Unknown", "Unavailable", "None"]:
                return default
            return int(float(value))
        except Exception:
            return default

    @staticmethod
    def _safe_text(value, default=""):
        text = str(value or "").strip()
        return text if text else default

    @staticmethod
    def _unknown(value):
        return value in [None, "", "Unknown", "Unavailable", "None", "--"]

    @classmethod
    def _fmt_lap_time_human(cls, value):
        try:
            return lap_time_to_speech(value, fallback="unknown")
        except Exception:
            return str(value)

    @classmethod
    def _confidence_from_samples(cls, samples):
        try:
            n = int(samples or 0)
        except Exception:
            n = 0
        if n >= 4:
            return "high"
        if n >= 2:
            return "medium"
        if n >= 1:
            return "low"
        return "none"

    @classmethod
    def _turns(cls, track_knowledge_packet):
        pkt = cls._parse(track_knowledge_packet)
        turns = pkt.get("turns") or []
        return [t for t in turns if isinstance(t, dict)]

    @classmethod
    def _sort_pass_candidates(cls, turns):
        def score(turn):
            brake = cls._safe_float(turn.get("peak_brake_pct"), 0.0) or 0.0
            gear = cls._safe_float(turn.get("recommended_gear"), 9) or 9
            min_speed = cls._safe_float(turn.get("min_speed_mph"), 999.0) or 999.0
            confidence = str(turn.get("confidence") or "").lower()
            conf_bonus = 8 if confidence == "high" else 3 if confidence == "medium" else 0
            return brake + max(0.0, 6.0 - gear) * 6.0 + max(0.0, 70.0 - min_speed) * 0.2 + conf_bonus
        return sorted(turns, key=score, reverse=True)

    @classmethod
    def _sort_danger_candidates(cls, turns):
        def score(turn):
            bucket = str(turn.get("corner_bucket") or "").lower()
            min_speed = cls._safe_float(turn.get("min_speed_mph"), 0.0) or 0.0
            brake = cls._safe_float(turn.get("peak_brake_pct"), 0.0) or 0.0
            confidence = str(turn.get("confidence") or "").lower()
            conf_penalty = 0 if confidence == "high" else 3
            bucket_bonus = 20 if bucket == "no_brake" else 14 if bucket in {"light_brake", "brush_brake"} else 5
            return bucket_bonus + min_speed * 0.35 - brake * 0.08 - conf_penalty
        return sorted(turns, key=score, reverse=True)

    @classmethod
    def _pick_pass_turn(cls, track_knowledge_packet):
        turns = cls._turns(track_knowledge_packet)
        ranked = cls._sort_pass_candidates(turns)
        return ranked[0] if ranked else None

    @classmethod
    def _pick_danger_turn(cls, track_knowledge_packet):
        turns = cls._turns(track_knowledge_packet)
        ranked = cls._sort_danger_candidates(turns)
        return ranked[0] if ranked else None

    @classmethod
    def _same_class(cls, live, other_class):
        player_class = cls._safe_text(live.get("player_class"), "")
        return bool(player_class and other_class and player_class == other_class)

    @classmethod
    def _gap_bucket(cls, gap):
        gap = cls._safe_float(gap, None)
        if gap is None:
            return "unknown"
        if gap <= 0.5:
            return "overlap_window"
        if gap <= 1.0:
            return "direct_threat"
        if gap <= 2.0:
            return "pressure_window"
        if gap <= 3.0:
            return "monitor"
        return "distant"

    @classmethod
    def _race_window(cls, live, strat):
        laps_remaining = cls._safe_float(live.get("laps_remaining"), None)
        if laps_remaining is None:
            laps_remaining = cls._safe_float(strat.get("laps_remaining"), None)
        if laps_remaining is not None and laps_remaining < 0:
            laps_remaining = None

        time_remaining = cls._safe_float(live.get("session_time_remaining_seconds"), None)
        if time_remaining is None:
            time_remaining = cls._safe_float(strat.get("time_remaining"), None)
        if time_remaining is not None and time_remaining <= 0:
            time_remaining = None

        recent_avg = cls._safe_float(live.get("recent_avg_lap_time_seconds"), None)
        if recent_avg is None:
            recent_avg = cls._safe_float(strat.get("recent_avg_lap_time_seconds"), None)
        if recent_avg is not None and recent_avg <= 1.0:
            recent_avg = None

        # Time-limited races sometimes have better time remaining than lap remaining.
        # Convert only when the driver has enough recent laps to make the estimate usable.
        estimated_from_time = False
        if laps_remaining is None and time_remaining is not None and recent_avg is not None:
            laps_remaining = max(0.0, time_remaining / recent_avg)
            estimated_from_time = True

        return {
            "laps_remaining": round(laps_remaining, 2) if laps_remaining is not None else None,
            "session_time_remaining_seconds": round(time_remaining, 1) if time_remaining is not None else None,
            "recent_avg_lap_time_seconds": round(recent_avg, 3) if recent_avg is not None else None,
            "laps_remaining_estimated_from_time": bool(estimated_from_time),
        }

    @classmethod
    def _catch_projection(cls, *, name, role, gap_seconds, delta_last_lap, trend, race_window):
        """Return deterministic catch ETA for the immediate car ahead/behind.

        role="ahead": player is trying to catch the car ahead.
        role="behind": car behind is trying to catch the player.

        In both Valor gap-delta fields, negative means the gap shrank last lap.
        Therefore positive closure rate is ``-delta_last_lap``.
        """
        name = cls._safe_text(name, "Clear")
        if name.lower() == "clear":
            return {
                "status": "no_car",
                "role": role,
                "name": "Clear",
                "will_catch_by_end": None,
                "confidence": "none",
            }

        gap = cls._safe_float(gap_seconds, None)
        delta = cls._safe_float(delta_last_lap, None)
        laps_remaining = cls._safe_float((race_window or {}).get("laps_remaining"), None)
        recent_avg = cls._safe_float((race_window or {}).get("recent_avg_lap_time_seconds"), None)
        trend_text = cls._safe_text(trend, "Unknown")
        trend_l = trend_text.lower()

        if gap is None or gap <= 0:
            return {
                "status": "insufficient_gap",
                "role": role,
                "name": name,
                "gap_seconds": None,
                "will_catch_by_end": None,
                "confidence": "low",
            }

        if gap <= 0.75:
            return {
                "status": "already_in_range",
                "role": role,
                "name": name,
                "gap_seconds": round(gap, 2),
                "rate_seconds_per_lap": None,
                "laps_to_catch": 0.0,
                "seconds_to_catch": 0.0,
                "laps_remaining": round(laps_remaining, 2) if laps_remaining is not None else None,
                "will_catch_by_end": True,
                "confidence": "high" if laps_remaining is not None else "medium",
            }

        if delta is None:
            return {
                "status": "insufficient_delta",
                "role": role,
                "name": name,
                "gap_seconds": round(gap, 2),
                "trend": trend_text,
                "will_catch_by_end": None,
                "confidence": "low",
            }

        rate = max(0.0, -float(delta))
        if rate < 0.05:
            status = "not_closing" if trend_l in {"dropping", "steady", "unknown"} or delta >= 0 else "too_slow"
            return {
                "status": status,
                "role": role,
                "name": name,
                "gap_seconds": round(gap, 2),
                "gap_delta_last_lap_seconds": round(delta, 2),
                "rate_seconds_per_lap": round(rate, 2),
                "laps_remaining": round(laps_remaining, 2) if laps_remaining is not None else None,
                "will_catch_by_end": False if laps_remaining is not None else None,
                "confidence": "medium" if laps_remaining is not None else "low",
            }

        laps_to_catch = gap / rate if rate > 0 else None
        seconds_to_catch = laps_to_catch * recent_avg if laps_to_catch is not None and recent_avg is not None else None
        by_end = None
        margin = None
        if laps_to_catch is not None and laps_remaining is not None:
            by_end = bool(laps_to_catch <= laps_remaining)
            margin = laps_remaining - laps_to_catch

        confidence = "medium"
        if laps_remaining is not None and recent_avg is not None and rate >= 0.10:
            confidence = "high"
        elif laps_remaining is None:
            confidence = "low"

        return {
            "status": "closing",
            "role": role,
            "name": name,
            "gap_seconds": round(gap, 2),
            "gap_delta_last_lap_seconds": round(delta, 2),
            "rate_seconds_per_lap": round(rate, 2),
            "laps_to_catch": round(laps_to_catch, 2) if laps_to_catch is not None else None,
            "seconds_to_catch": round(seconds_to_catch, 1) if seconds_to_catch is not None else None,
            "laps_remaining": round(laps_remaining, 2) if laps_remaining is not None else None,
            "margin_laps": round(margin, 2) if margin is not None else None,
            "will_catch_by_end": by_end,
            "confidence": confidence,
        }

    @classmethod
    def _ahead_blob(cls, live, race_window=None):
        name = cls._safe_text(live.get("car_ahead"), "Clear")
        other_class = cls._safe_text(live.get("car_ahead_class"), "Unknown")
        gap = cls._safe_float(live.get("gap_to_car_ahead_seconds"), None)
        trend = cls._safe_text(live.get("gap_trend_ahead"), "Unknown")
        delta = cls._safe_float(live.get("gap_delta_ahead_last_lap_seconds"), None)
        same_class = cls._same_class(live, other_class)
        if name.lower() == "clear":
            return {
                "name": "Clear",
                "gap_seconds": None,
                "gap_bucket": "clear",
                "trend": "Unknown",
                "same_class": False,
                "class_label": other_class or "Unknown",
                "pressure_score": 0.0,
                "fight_type": "clear",
                "catch_projection": cls._catch_projection(name="Clear", role="ahead", gap_seconds=None, delta_last_lap=None, trend=None, race_window=race_window or {}),
            }
        score = 0.0
        if gap is not None:
            score += max(0.0, 3.0 - gap) * 18.0
        score += 28.0 if same_class else 8.0
        if trend.lower() == "catching":
            score += 14.0
        elif trend.lower() == "dropping":
            score -= 8.0
        if delta is not None and delta < 0:
            score += min(12.0, abs(delta) * 10.0)
        fight_type = "same_class_attack" if same_class else "traffic_ahead"
        return {
            "name": name,
            "gap_seconds": round(gap, 2) if gap is not None else None,
            "gap_bucket": cls._gap_bucket(gap),
            "trend": trend or "Unknown",
            "same_class": bool(same_class),
            "class_label": other_class or "Unknown",
            "pressure_score": round(max(0.0, score), 1),
            "fight_type": fight_type,
            "lap_delta_last_lap": round(delta, 2) if delta is not None else None,
            "catch_projection": cls._catch_projection(name=name, role="ahead", gap_seconds=gap, delta_last_lap=delta, trend=trend, race_window=race_window or {}),
        }

    @classmethod
    def _behind_blob(cls, live, race_window=None):
        name = cls._safe_text(live.get("car_behind"), "Clear")
        other_class = cls._safe_text(live.get("car_behind_class"), "Unknown")
        gap = cls._safe_float(live.get("gap_to_car_behind_seconds"), None)
        trend = cls._safe_text(live.get("gap_trend_behind"), "Unknown")
        delta = cls._safe_float(live.get("gap_delta_behind_last_lap_seconds"), None)
        same_class = cls._same_class(live, other_class)
        if name.lower() == "clear":
            return {
                "name": "Clear",
                "gap_seconds": None,
                "gap_bucket": "clear",
                "trend": "Unknown",
                "same_class": False,
                "class_label": other_class or "Unknown",
                "threat_score": 0.0,
                "fight_type": "clear",
                "catch_projection": cls._catch_projection(name="Clear", role="behind", gap_seconds=None, delta_last_lap=None, trend=None, race_window=race_window or {}),
            }
        score = 0.0
        if gap is not None:
            score += max(0.0, 3.0 - gap) * 20.0
        score += 30.0 if same_class else 10.0
        if trend.lower() == "catching":
            score += 16.0
        elif trend.lower() == "dropping":
            score -= 10.0
        if delta is not None and delta < 0:
            score += min(12.0, abs(delta) * 10.0)
        fight_type = "same_class_defend" if same_class else "traffic_behind"
        return {
            "name": name,
            "gap_seconds": round(gap, 2) if gap is not None else None,
            "gap_bucket": cls._gap_bucket(gap),
            "trend": trend or "Unknown",
            "same_class": bool(same_class),
            "class_label": other_class or "Unknown",
            "threat_score": round(max(0.0, score), 1),
            "fight_type": fight_type,
            "lap_delta_last_lap": round(delta, 2) if delta is not None else None,
            "catch_projection": cls._catch_projection(name=name, role="behind", gap_seconds=gap, delta_last_lap=delta, trend=trend, race_window=race_window or {}),
        }

    @classmethod
    def _zone_blurb(cls, turn):
        if not isinstance(turn, dict):
            return None
        name = cls._safe_text(turn.get("name"), "")
        if not name:
            return None
        gear = cls._safe_float(turn.get("recommended_gear"), None)
        min_speed = cls._safe_float(turn.get("min_speed_mph"), None)
        bucket = cls._safe_text(turn.get("corner_bucket"), "corner").replace("_", " ")
        detail = []
        if gear not in [None, 0]:
            detail.append(f"gear {int(gear)}")
        if min_speed is not None:
            detail.append(f"{min_speed:.0f} min")
        if bucket:
            detail.append(bucket)
        return f"{name} ({', '.join(detail[:2])})" if detail else name

    @staticmethod
    def _norm_key(value):
        try:
            import re
            return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())
        except Exception:
            return str(value or "").lower().strip()

    @classmethod
    def _turn_key(cls, value):
        try:
            import re
            txt = str(value or "").strip().lower()
            txt = re.sub(r"[^a-z0-9]+", " ", txt)
            txt = re.sub(r"\s+", " ", txt).strip()
            return txt
        except Exception:
            return str(value or "").strip().lower()

    @classmethod
    def _extract_turn_query_key(cls, query_text):
        try:
            import re
            q = cls._turn_key(query_text)
            if not q:
                return ""
            patterns = [
                r"(?:turn|corner|t)\s*(\d+[a-z]?)",
                r"\b(\d+[a-z]?)\b",
            ]
            for pat in patterns:
                m = re.search(pat, q)
                if m:
                    return str(m.group(1)).lower()
            return q
        except Exception:
            return ""

    @classmethod
    def _find_turn_entry(cls, turn_packet, query_text=None, turn_name=None):
        pkt = cls._parse(turn_packet)
        turns = [t for t in (pkt.get("turns") or []) if isinstance(t, dict)]
        if not turns:
            return None
        if turn_name:
            q = cls._turn_key(turn_name)
        else:
            q = cls._extract_turn_query_key(query_text)
        if not q:
            return turns[0] if len(turns) == 1 else None
        qn = cls._norm_key(q)
        for turn in turns:
            names = [turn.get("turn"), turn.get("name"), turn.get("turn_key"), turn.get("turn_index")]
            for name in names:
                if not name:
                    continue
                tk = cls._turn_key(name)
                if tk == q or cls._norm_key(tk) == qn:
                    return turn
        # Number-only query like "4" should match Turn 4 / T4.
        try:
            import re
            m = re.search(r"(\d+[a-z]?)", q)
            if m:
                needle = m.group(1).lower()
                for turn in turns:
                    hay = " ".join(str(turn.get(k) or "") for k in ("turn", "name", "turn_key", "turn_index"))
                    hm = re.search(r"(\d+[a-z]?)", hay.lower())
                    if hm and hm.group(1).lower() == needle:
                        return turn
        except Exception:
            pass
        for turn in turns:
            hay = cls._norm_key(" ".join(str(turn.get(k) or "") for k in ("turn", "name", "turn_key")))
            if qn and (qn in hay or hay in qn):
                return turn
        return None

    @classmethod
    def _car_turn_profile_for_name(cls, turn_packet, name):
        pkt = cls._parse(turn_packet)
        if not pkt:
            return {}
        cars = pkt.get("cars") or {}
        if not isinstance(cars, dict):
            return {}
        wanted = cls._norm_key(name)
        if not wanted or wanted == "clear":
            return {}
        best = None
        for _idx, profile in cars.items():
            if not isinstance(profile, dict):
                continue
            pname = cls._norm_key(profile.get("name"))
            if not pname:
                continue
            if pname == wanted or pname in wanted or wanted in pname:
                best = dict(profile)
                break
        return best or {}

    @staticmethod
    def _fmt_signed_delta(value):
        try:
            v = float(value)
            if abs(v) < 0.005:
                return "even"
            return f"{delta_to_speech(abs(v))} {'better' if v > 0 else 'worse'}"
        except Exception:
            return "unknown"

    @classmethod
    def _format_turn_list(cls, rows, *, positive_means_player_better=True, max_items=3):
        bits = []
        for row in list(rows or [])[:max_items]:
            if not isinstance(row, dict):
                continue
            turn = row.get("turn") or row.get("name") or "that turn"
            delta = row.get("delta_to_player")
            try:
                d = float(delta)
                # delta_to_player = opponent_avg - player_avg. Positive means opponent slower/player better.
                if positive_means_player_better:
                    txt = f"{turn} by about {delta_to_speech(abs(d))}"
                else:
                    txt = f"{turn} by about {delta_to_speech(abs(d))}"
            except Exception:
                txt = str(turn)
            bits.append(txt)
        return "; ".join(bits)

    @classmethod
    def build_packet(cls, *, live_packet, track_knowledge_packet=None, strategy_packet=None, field_packet=None, opponent_turn_packet=None):
        live = cls._parse(live_packet)
        strat = cls._parse(strategy_packet)
        race_window = cls._race_window(live, strat)
        ahead = cls._ahead_blob(live, race_window=race_window)
        behind = cls._behind_blob(live, race_window=race_window)
        field = cls._parse(field_packet)
        turn_knowledge = cls._parse(opponent_turn_packet)
        if isinstance(turn_knowledge, dict) and turn_knowledge:
            try:
                ahead_profile = cls._car_turn_profile_for_name(turn_knowledge, ahead.get("name"))
                behind_profile = cls._car_turn_profile_for_name(turn_knowledge, behind.get("name"))
                if ahead_profile:
                    ahead["turn_profile"] = ahead_profile
                if behind_profile:
                    behind["turn_profile"] = behind_profile
            except Exception:
                pass
        attack_turn = cls._pick_pass_turn(track_knowledge_packet)
        defend_turn = cls._pick_danger_turn(track_knowledge_packet)
        attack_zone = str((attack_turn or {}).get("name") or "")
        defend_zone = str((defend_turn or {}).get("name") or "")

        ahead_score = float(ahead.get("pressure_score") or 0.0)
        behind_score = float(behind.get("threat_score") or 0.0)
        primary_role = "self_focus"
        primary_opponent = ""
        if ahead_score >= 35.0 and behind_score >= 35.0 and abs(ahead_score - behind_score) <= 10.0:
            primary_role = "split_attention"
            primary_opponent = f"{ahead.get('name', 'ahead')} / {behind.get('name', 'behind')}"
        elif behind_score > ahead_score and behind_score >= 30.0:
            primary_role = "defend_behind"
            primary_opponent = str(behind.get("name") or "")
        elif ahead_score >= 25.0:
            primary_role = "attack_ahead"
            primary_opponent = str(ahead.get("name") or "")

        field_cars = []
        try:
            src_rows = []
            if isinstance(field, dict):
                src_rows = field.get("standings") or field.get("road_order") or field.get("relative") or []
            for r in list(src_rows or []):
                if not isinstance(r, dict) or bool(r.get("is_player")):
                    continue
                field_cars.append({
                    "car_idx": r.get("car_idx"),
                    "name": r.get("name"),
                    "position": r.get("position") or r.get("live_position") or r.get("official_position"),
                    "class_position": r.get("class_position") or r.get("live_class_position") or r.get("official_class_position"),
                    "gap_to_player_sec": r.get("gap_to_player_sec"),
                    "relative_role": r.get("relative_role"),
                    "trend": r.get("trend"),
                    "best_lap": r.get("best_lap"),
                    "last_lap": r.get("last_lap"),
                    "same_class": r.get("same_class"),
                    "for_position": r.get("for_position"),
                })
            field_cars = field_cars[:64]
        except Exception:
            field_cars = []

        result_mode = cls._safe_text(strat.get("result_mode"), "unknown")
        if result_mode in {"bank_result", "controlled_save"} and behind_score >= max(18.0, ahead_score - 4.0):
            primary_role = "defend_behind"
            primary_opponent = str(behind.get("name") or primary_opponent)
        elif result_mode == "attack_result" and ahead_score >= 15.0:
            primary_role = "attack_ahead"
            primary_opponent = str(ahead.get("name") or primary_opponent)

        # End-race fight decision is deliberately separate from the immediate role.
        # A car 3 seconds back may not be a live radar threat yet, but can still
        # be a finish threat if it is gaining a second per lap with five to go.
        ahead_projection = ahead.get("catch_projection") or {}
        behind_projection = behind.get("catch_projection") or {}
        battle_window = {
            "main_target": ahead if ahead.get("name") != "Clear" else None,
            "main_threat": behind if behind.get("name") != "Clear" else None,
            "player_catches_ahead_by_end": ahead_projection.get("will_catch_by_end"),
            "behind_catches_player_by_end": behind_projection.get("will_catch_by_end"),
            "target_eta_laps": ahead_projection.get("laps_to_catch"),
            "threat_eta_laps": behind_projection.get("laps_to_catch"),
        }

        pkt = {
            "player_class": cls._safe_text(live.get("player_class"), "Unknown"),
            "track_name": cls._safe_text(live.get("track_name"), "the track"),
            "session_type": cls._safe_text(live.get("session_type"), "Unknown"),
            "result_mode": result_mode,
            "race_window": race_window,
            "attack_zone": attack_zone or None,
            "attack_zone_detail": cls._zone_blurb(attack_turn),
            "defend_zone": defend_zone or None,
            "defend_zone_detail": cls._zone_blurb(defend_turn),
            "ahead": ahead,
            "behind": behind,
            "battle_window": battle_window,
            "primary_role": primary_role,
            "primary_opponent": primary_opponent or None,
            "field_summary": {
                "field_count": field.get("field_count"),
                "player_position": field.get("player_position"),
                "purple_car_idx": field.get("purple_car_idx"),
                "purple_time": field.get("purple_time"),
            } if isinstance(field, dict) and field else {},
            "field_cars": field_cars,
            "opponent_turn_knowledge": turn_knowledge if isinstance(turn_knowledge, dict) else {},
        }
        return json.dumps(pkt, default=str)

    @staticmethod
    def _fmt_gap(value):
        try:
            return f"{float(value):.1f} seconds"
        except Exception:
            return "unknown gap"

    @staticmethod
    def _fmt_laps(value):
        try:
            v = float(value)
            if v < 0.05:
                return "now"
            if v < 1.05:
                return "about one lap"
            return f"about {v:.1f} laps"
        except Exception:
            return "unknown laps"

    @staticmethod
    def _fmt_rate(value):
        try:
            return f"{delta_to_speech(abs(float(value)))} a lap"
        except Exception:
            return "unknown pace"

    @staticmethod
    def _fmt_margin(value):
        try:
            v = float(value)
            if abs(v) < 0.15:
                return "right at the end"
            if v > 0:
                return f"with about {v:.1f} laps spare"
            return f"short by about {abs(v):.1f} laps"
        except Exception:
            return ""

    @classmethod
    def build_focus_answer(cls, packet):
        pkt = cls._parse(packet)
        role = str(pkt.get("primary_role") or "self_focus")
        ahead = pkt.get("ahead") or {}
        behind = pkt.get("behind") or {}
        attack_zone = pkt.get("attack_zone")
        defend_zone = pkt.get("defend_zone")
        if role == "attack_ahead":
            name = ahead.get("name") or "the car ahead"
            gap = ahead.get("gap_seconds")
            tail = f" Gap is {gap}." if gap not in [None, "Unknown"] else ""
            zone = f" Best pressure point is {attack_zone}." if attack_zone else ""
            return f"Main opponent is {name} ahead.{tail}{zone}"
        if role == "defend_behind":
            name = behind.get("name") or "the car behind"
            gap = behind.get("gap_seconds")
            tail = f" Gap is {gap}." if gap not in [None, "Unknown"] else ""
            zone = f" Main defend point is {defend_zone}." if defend_zone else ""
            return f"Main threat is {name} behind.{tail}{zone}"
        if role == "split_attention":
            an = ahead.get("name") or "ahead"
            bn = behind.get("name") or "behind"
            zone_bits = []
            if attack_zone:
                zone_bits.append(f"attack at {attack_zone}")
            if defend_zone:
                zone_bits.append(f"protect {defend_zone}")
            tail = f" Priority is {' and '.join(zone_bits)}." if zone_bits else ""
            return f"You have pressure both ways now — {an} ahead and {bn} behind.{tail}"
        return "No single opponent is standing out more than your own execution right now."

    @classmethod
    def build_attack_answer(cls, packet):
        pkt = cls._parse(packet)
        ahead = pkt.get("ahead") or {}
        name = ahead.get("name") or "the car ahead"
        if name == "Clear":
            return "No immediate car ahead is sitting in range to pressure."
        projection = ahead.get("catch_projection") or {}
        eta = projection.get("laps_to_catch")
        eta_tail = f" At current pace, you reach him in {cls._fmt_laps(eta)}." if eta not in [None, "Unknown"] else ""
        zone = pkt.get("attack_zone")
        zone_detail = pkt.get("attack_zone_detail") or zone
        if zone:
            if ahead.get("same_class"):
                return f"Best pressure point on {name} is {zone_detail}. Build the exit before it and commit in the clean brake zone.{eta_tail}"
            return f"Best place to clear {name} is {zone_detail}. Keep the run tidy and make it a clean traffic pass.{eta_tail}"
        return f"The car to work on is {name}. Build the run off the strongest exit you have.{eta_tail}"

    @classmethod
    def build_defend_answer(cls, packet):
        pkt = cls._parse(packet)
        behind = pkt.get("behind") or {}
        name = behind.get("name") or "the car behind"
        if name == "Clear":
            return "No immediate car behind is close enough to treat as the main threat."
        projection = behind.get("catch_projection") or {}
        eta = projection.get("laps_to_catch")
        eta_tail = f" At current pace, he reaches you in {cls._fmt_laps(eta)}." if eta not in [None, "Unknown"] else ""
        zone = pkt.get("defend_zone")
        zone_detail = pkt.get("defend_zone_detail") or zone
        if zone:
            if behind.get("same_class"):
                return f"The biggest danger from {name} is into {zone_detail}. Protect the entry and do not give away the inside.{eta_tail}"
            return f"The faster traffic risk from {name} is around {zone_detail}. Stay predictable and keep the line clean.{eta_tail}"
        return f"The main thing behind is {name}. Stay predictable and protect the critical entries.{eta_tail}"

    @classmethod
    def build_risk_answer(cls, packet):
        pkt = cls._parse(packet)
        role = str(pkt.get("primary_role") or "self_focus")
        if role == "defend_behind":
            return "Yes. You are in a defend-first window right now."
        if role == "split_attention":
            return "Yes. You need to manage both the car ahead and the car behind right now."
        if role == "attack_ahead":
            return "Not under major threat right now. The main opportunity is forward."
        return "No major opponent threat is standing out right now."

    @classmethod
    def build_catch_ahead_answer(cls, packet, *, end_of_race=False):
        pkt = cls._parse(packet)
        ahead = pkt.get("ahead") or {}
        name = ahead.get("name") or "the car ahead"
        if name == "Clear":
            return "No car ahead is resolved cleanly enough to project a catch."
        proj = ahead.get("catch_projection") or {}
        gap = proj.get("gap_seconds") if proj.get("gap_seconds") is not None else ahead.get("gap_seconds")
        zone = pkt.get("attack_zone") or "the next clean attack zone"
        status = str(proj.get("status") or "unknown")
        if status == "already_in_range":
            return f"You are already there on {name}. Gap is {cls._fmt_gap(gap)} — this is an active fight, not an end-of-race projection."
        if status in {"insufficient_delta", "insufficient_gap", "unknown"}:
            return f"I do not have enough gap trend yet to call the catch. Current gap to {name} is {cls._fmt_gap(gap)}."
        if status == "not_closing":
            rate_delta = proj.get("gap_delta_last_lap_seconds")
            if rate_delta is not None and rate_delta > 0:
                return f"No. At current pace you are not catching {name}; he pulled about {delta_to_speech(abs(float(rate_delta)))} last lap. Gap is {cls._fmt_gap(gap)}."
            return f"No. At current pace you are not taking enough out of {name}. Gap is {cls._fmt_gap(gap)}."
        if status != "closing":
            return f"I can see {name} ahead, but the catch projection is not stable enough yet. Gap is {cls._fmt_gap(gap)}."

        eta = proj.get("laps_to_catch")
        rate = proj.get("rate_seconds_per_lap")
        laps_left = proj.get("laps_remaining")
        by_end = proj.get("will_catch_by_end")
        margin = proj.get("margin_laps")
        if end_of_race:
            if laps_left is None:
                return f"You are catching {name} by about {cls._fmt_rate(rate)}, but I do not have a clean laps-remaining number to call the finish. ETA is {cls._fmt_laps(eta)}."
            if by_end is True:
                margin_txt = cls._fmt_margin(margin)
                margin_tail = f" {margin_txt.capitalize()}." if margin_txt else ""
                return f"Yes. At current pace you catch {name} in {cls._fmt_laps(eta)}, with {float(laps_left):.1f} laps to go.{margin_tail} Set it up for {zone}."
            if by_end is False:
                margin_txt = cls._fmt_margin(margin)
                margin_tail = f" You are {margin_txt}." if margin_txt else ""
                return f"Not by the end at current pace. You need {cls._fmt_laps(eta)} to reach {name}, but there are {float(laps_left):.1f} laps left.{margin_tail}"
        return f"At current pace, you catch {name} in {cls._fmt_laps(eta)}. You are taking about {cls._fmt_rate(rate)} out of him."

    @classmethod
    def build_caught_by_behind_answer(cls, packet, *, end_of_race=False):
        pkt = cls._parse(packet)
        behind = pkt.get("behind") or {}
        name = behind.get("name") or "the car behind"
        if name == "Clear":
            return "No car behind is resolved cleanly enough to project a threat."
        proj = behind.get("catch_projection") or {}
        gap = proj.get("gap_seconds") if proj.get("gap_seconds") is not None else behind.get("gap_seconds")
        zone = pkt.get("defend_zone") or "the next defend zone"
        status = str(proj.get("status") or "unknown")
        if status == "already_in_range":
            return f"He is already there. {name} is {cls._fmt_gap(gap)} back, so this is an active defend window now. Protect {zone}."
        if status in {"insufficient_delta", "insufficient_gap", "unknown"}:
            return f"I do not have enough gap trend yet to call whether {name} catches you. Gap behind is {cls._fmt_gap(gap)}."
        if status == "not_closing":
            rate_delta = proj.get("gap_delta_last_lap_seconds")
            if rate_delta is not None and rate_delta > 0:
                return f"No. At current pace {name} is not catching you; you pulled about {delta_to_speech(abs(float(rate_delta)))} last lap. Gap behind is {cls._fmt_gap(gap)}."
            return f"No. At current pace {name} is not taking enough out of you. Gap behind is {cls._fmt_gap(gap)}."
        if status != "closing":
            return f"I can see {name} behind, but the catch projection is not stable enough yet. Gap is {cls._fmt_gap(gap)}."

        eta = proj.get("laps_to_catch")
        rate = proj.get("rate_seconds_per_lap")
        laps_left = proj.get("laps_remaining")
        by_end = proj.get("will_catch_by_end")
        margin = proj.get("margin_laps")
        if end_of_race:
            if laps_left is None:
                return f"{name} is catching you by about {cls._fmt_rate(rate)}, but I do not have a clean laps-remaining number to call the finish. ETA is {cls._fmt_laps(eta)}."
            if by_end is True:
                margin_txt = cls._fmt_margin(margin)
                margin_tail = f" {margin_txt.capitalize()}." if margin_txt else ""
                return f"Yes. At current pace {name} reaches you in {cls._fmt_laps(eta)}, with {float(laps_left):.1f} laps to go.{margin_tail} Protect {zone}."
            if by_end is False:
                margin_txt = cls._fmt_margin(margin)
                margin_tail = f" He is {margin_txt}." if margin_txt else ""
                return f"No, not by the end at current pace. {name} needs {cls._fmt_laps(eta)} to reach you, with {float(laps_left):.1f} laps left.{margin_tail}"
        return f"At current pace, {name} reaches you in {cls._fmt_laps(eta)}. He is taking about {cls._fmt_rate(rate)} out of you."

    @classmethod
    def build_live_advice_line(cls, packet, *, action=None, reason=None):
        pkt = cls._parse(packet)
        action = str(action or "").strip().lower()
        reason = str(reason or "").strip().lower()
        ahead = pkt.get("ahead") or {}
        behind = pkt.get("behind") or {}
        attack_zone = pkt.get("attack_zone") or pkt.get("attack_zone_detail") or "the next brake zone"
        defend_zone = pkt.get("defend_zone") or pkt.get("defend_zone_detail") or attack_zone
        role = str(pkt.get("primary_role") or "self_focus").lower()

        if action == "attack":
            name = ahead.get("name") or "the car ahead"
            if name == "Clear":
                return None
            projection = ahead.get("catch_projection") or {}
            eta = projection.get("laps_to_catch")
            eta_tail = f" ETA {cls._fmt_laps(eta)}." if eta not in [None, "Unknown"] else ""
            if reason == "position" or ahead.get("same_class") or role == "attack_ahead":
                return f"{name} is vulnerable into {attack_zone}. Build the exit and pressure him there.{eta_tail}"
            if reason == "multiclass":
                return f"Traffic ahead. Clear {name} clean into {attack_zone}."
            if reason == "lapped":
                return f"Lapped car ahead. Clear {name} clean into {attack_zone}."
            return f"Car ahead. Best pressure point is {attack_zone}. Build the run.{eta_tail}"

        if action == "defend":
            name = behind.get("name") or "the car behind"
            if name == "Clear":
                return None
            projection = behind.get("catch_projection") or {}
            eta = projection.get("laps_to_catch")
            eta_tail = f" ETA {cls._fmt_laps(eta)}." if eta not in [None, "Unknown"] else ""
            if reason == "position" or behind.get("same_class") or role == "defend_behind":
                return f"{name} is most dangerous into {defend_zone}. Protect the entry and exit clean.{eta_tail}"
            if reason == "multiclass":
                return f"Faster class behind. Stay predictable through {defend_zone}."
            if reason == "lapped":
                return f"Lapped traffic behind. Hold a clean line through {defend_zone}."
            return f"Car closing behind. Main defend point is {defend_zone}.{eta_tail}"

        if role == "attack_ahead":
            return cls.build_attack_answer(packet)
        if role == "defend_behind":
            return cls.build_defend_answer(packet)
        if role == "split_attention":
            return cls.build_focus_answer(packet)
        return None

    @classmethod
    def _all_target_candidates(cls, pkt):
        out = []
        for role in ("ahead", "behind"):
            blob = pkt.get(role) if isinstance(pkt.get(role), dict) else {}
            name = cls._safe_text(blob.get("name"), "")
            if name and name != "Clear":
                row = dict(blob)
                row["role"] = role
                out.append(row)
        for r in list(pkt.get("field_cars") or []):
            if not isinstance(r, dict):
                continue
            name = cls._safe_text(r.get("name"), "")
            if not name:
                continue
            row = dict(r)
            row.setdefault("role", str(r.get("relative_role") or "field"))
            out.append(row)
        turn_pkt = pkt.get("opponent_turn_knowledge") or {}
        cars = turn_pkt.get("cars") if isinstance(turn_pkt, dict) else {}
        if isinstance(cars, dict):
            for cid, prof in cars.items():
                if not isinstance(prof, dict):
                    continue
                row = dict(prof)
                row.setdefault("car_idx", prof.get("car_idx") or cid)
                row.setdefault("role", "timed")
                out.append(row)
        dedup = {}
        for row in out:
            key = str(row.get("car_idx") if row.get("car_idx") not in [None, ""] else cls._norm_key(row.get("name")))
            if not key:
                continue
            prev = dedup.get(key, {})
            merged = dict(prev)
            merged.update({k: v for k, v in row.items() if v not in [None, "", "Unknown", "Unavailable"]})
            dedup[key] = merged
        return list(dedup.values())

    @classmethod
    def resolve_opponent_target(cls, packet, query_text="", default_role="ahead"):
        pkt = cls._parse(packet)
        q = " " + re.sub(r"[^a-z0-9]+", " ", str(query_text or "").lower()).strip() + " "
        candidates = cls._all_target_candidates(pkt)

        def by_role(role):
            for c in candidates:
                if str(c.get("role") or "").lower() == role and cls._safe_text(c.get("name"), "") != "Clear":
                    return c
            blob = pkt.get(role) if isinstance(pkt.get(role), dict) else {}
            return blob if cls._safe_text(blob.get("name"), "") and blob.get("name") != "Clear" else None

        if any(k in q for k in [" car behind ", " guy behind ", " behind me ", " catching me ", " defend from ", " protect from "]):
            return by_role("behind")
        if any(k in q for k in [" car ahead ", " guy ahead ", " in front ", " ahead of me ", " i am catching ", " attack him ", " pressure him "]):
            return by_role("ahead")
        m = re.search(r"\bp\s*(\d{1,2})\b|\bposition\s*(\d{1,2})\b", q)
        if m:
            pos = cls._safe_int(m.group(1) or m.group(2), None)
            if pos is not None:
                for c in candidates:
                    if cls._safe_int(c.get("position"), None) == pos or cls._safe_int(c.get("class_position"), None) == pos:
                        return c
        if any(k in q for k in [" leader ", " p1 ", " first place "]):
            for c in candidates:
                if cls._safe_int(c.get("position"), None) == 1 or cls._safe_int(c.get("class_position"), None) == 1:
                    return c
        stop = {"where","what","who","when","can","will","is","are","he","him","his","they","them","the","car","guy","ahead","behind","faster","quicker","slower","slow","weak","strong","me","than","compare","to","am","i","defend","attack","leader","position","p","pace","lap","time","running"}
        tokens = [x for x in re.findall(r"[a-z0-9]+", q) if x not in stop and len(x) >= 2]
        if tokens:
            best = None
            best_score = 0
            for c in candidates:
                name_key = cls._norm_key(c.get("name"))
                score = 0
                for tok in tokens:
                    if tok and tok in name_key:
                        score += len(tok)
                if score > best_score:
                    best = c
                    best_score = score
            if best is not None and best_score >= 2:
                return best
        if any(k in q for k in [" he ", " him ", " that guy ", " that car ", " they ", " them "]):
            return by_role(default_role) or by_role("behind")
        return by_role(default_role) or by_role("behind")

    @classmethod
    def _profile_for_target(cls, pkt, target):
        if not isinstance(target, dict):
            return {}
        profile = target.get("turn_profile") if isinstance(target.get("turn_profile"), dict) else None
        if profile:
            return profile
        turn_pkt = pkt.get("opponent_turn_knowledge") or {}
        cars = turn_pkt.get("cars") if isinstance(turn_pkt, dict) else {}
        if isinstance(cars, dict):
            car_idx = target.get("car_idx")
            if car_idx not in [None, ""] and str(car_idx) in cars and isinstance(cars.get(str(car_idx)), dict):
                return cars[str(car_idx)]
            name = cls._safe_text(target.get("name"), "")
            if name:
                return cls._car_turn_profile_for_name(turn_pkt, name)
        return {}

    @classmethod
    def build_opponent_turn_delta_answer(cls, packet, query_text=""):
        pkt = cls._parse(packet)
        q = str(query_text or '').lower()
        default_role = "behind" if any(k in q for k in ["behind", "defend", "protect", "catch me", "catches me"]) else "ahead"
        target = cls.resolve_opponent_target(pkt, query_text, default_role=default_role)
        if not target:
            return "I do not have a clean opponent target yet. Ask about the car ahead, car behind, a position like P3, or a driver name."
        name = cls._safe_text(target.get("name"), "that car")
        profile = cls._profile_for_target(pkt, target)
        if not profile:
            return f"I can see {name}, but I need one completed timed turn from both of you before I can compare turn deltas."
        strong = list(profile.get("strong_turns") or [])  # opponent faster than player
        weak = list(profile.get("weak_turns") or [])      # player faster than opponent
        timed = cls._safe_int(profile.get("timed_turn_count"), 0) or 0
        sample_hint = "Low confidence from the first completed samples. " if timed <= 1 else ""
        asks_my_advantage = any(k in q for k in ["where am i faster", "where am i better", "where am i beating", "where can i beat", "where can i attack", "where should i attack", "where can i pressure"])
        asks_his_weakness = any(k in q for k in ["slow", "slower", "weak", "weaker", "vulnerable", "attack", "pressure"]) and not any(k in q for k in ["faster than me", "quicker than me", "stronger than me"])
        asks_his_advantage = any(k in q for k in ["where is he faster", "where is he quicker", "where is he stronger", "where is he beating", "where is p", "where do i defend", "where should i defend", "where should i protect", "where is the leader strong", "where is the car behind faster"])
        if any(k in q for k in ["faster", "quicker", "strong", "stronger", "beating", "killing me"]) and not asks_my_advantage and not asks_his_weakness:
            asks_his_advantage = True
        wants_player_faster = bool(asks_my_advantage or asks_his_weakness)
        wants_opp_faster = bool(asks_his_advantage)
        wants_attack = any(k in q for k in ["attack", "pressure", "weak", "weaker", "slow", "slower", "vulnerable"])
        wants_defend = any(k in q for k in ["defend", "protect", "danger", "stronger", "faster than me", "killing me"])
        if wants_player_faster and weak:
            turns = cls._format_turn_list(weak, positive_means_player_better=True, max_items=3)
            tail = " That is your pressure point." if wants_attack else ""
            return f"{sample_hint}You are faster than {name} through {turns}.{tail}"
        if wants_opp_faster and strong:
            turns = cls._format_turn_list(strong, positive_means_player_better=False, max_items=3)
            tail = " Protect those exits and do not over-defend early." if wants_defend else ""
            return f"{sample_hint}{name} is faster than you through {turns}.{tail}"
        if weak and strong:
            return f"{sample_hint}Against {name}, your best turn is {cls._format_turn_list(weak, max_items=1)}. His best turn is {cls._format_turn_list(strong, positive_means_player_better=False, max_items=1)}."
        if weak:
            return f"{sample_hint}You are faster than {name} through {cls._format_turn_list(weak, max_items=3)}."
        if strong:
            return f"{sample_hint}{name} is faster than you through {cls._format_turn_list(strong, positive_means_player_better=False, max_items=3)}."
        return f"{name} is roughly even with you in the timed turns I have so far."

    @classmethod
    def build_opponent_pace_answer(cls, packet, query_text=""):
        pkt = cls._parse(packet)
        q = str(query_text or '').lower()
        if not any(k in q for k in ["pace", "lap time", "lap times", "what time", "how fast", "best lap", "last lap", "leader running", "p1 running", "running"]):
            return None
        target = cls.resolve_opponent_target(pkt, query_text, default_role="ahead")
        if not target:
            return "I do not have a clean opponent target for pace yet. Ask by driver name, car ahead, car behind, leader, or P number."
        name = cls._safe_text(target.get("name"), "that car")
        best = target.get("best_lap")
        last = target.get("last_lap")
        if best in [None, "", 0, 0.0, "Unknown", "Unavailable"] or last in [None, "", 0, 0.0, "Unknown", "Unavailable"]:
            try:
                all_rows = cls._all_target_candidates(pkt)
                target_idx = str(target.get("car_idx")) if target.get("car_idx") not in [None, ""] else ""
                target_name = cls._norm_key(name)
                for row in all_rows:
                    same_idx = target_idx and str(row.get("car_idx")) == target_idx
                    same_name = target_name and cls._norm_key(row.get("name")) == target_name
                    if same_idx or same_name:
                        if best in [None, "", 0, 0.0, "Unknown", "Unavailable"] and row.get("best_lap") not in [None, "", 0, 0.0, "Unknown", "Unavailable"]:
                            best = row.get("best_lap")
                        if last in [None, "", 0, 0.0, "Unknown", "Unavailable"] and row.get("last_lap") not in [None, "", 0, 0.0, "Unknown", "Unavailable"]:
                            last = row.get("last_lap")
            except Exception:
                pass
        bits = []
        if best not in [None, "", 0, 0.0, "Unknown", "Unavailable"]:
            bits.append(f"best {cls._fmt_lap_time_human(best)}")
        if last not in [None, "", 0, 0.0, "Unknown", "Unavailable"]:
            bits.append(f"last lap {cls._fmt_lap_time_human(last)}")
        if not bits:
            return f"I can see {name}, but iRacing has not given me a clean best or last lap for him yet."
        gap = target.get("gap_to_player_sec")
        tail = ""
        try:
            if gap not in [None, "", "Unknown"]:
                role = str(target.get("relative_role") or target.get("role") or "").lower()
                tail = f" Gap is {cls._fmt_gap(abs(float(gap)))} {'ahead' if role == 'ahead' or float(gap) > 0 else 'behind'}."
        except Exception:
            pass
        return f"{name}: " + ", ".join(bits) + "." + tail

    @classmethod
    def build_fastest_turn_answer(cls, packet, query_text=""):
        pkt = cls._parse(packet)
        turn_packet = pkt.get("opponent_turn_knowledge") or {}
        turn = cls._find_turn_entry(turn_packet, query_text=query_text)
        if not turn:
            sample_count = (turn_packet or {}).get("sample_count") if isinstance(turn_packet, dict) else None
            if sample_count:
                return "I am building opponent turn timing, but I need a clearer turn number in the question."
            return "I do not have enough completed opponent turn timing yet. I can time them once cars cross mapped turn start and exit points."
        entries = [e for e in (turn.get("entries") or []) if isinstance(e, dict)]
        if not entries:
            return f"I do not have a clean timed sample for {turn.get('turn') or 'that turn'} yet."
        fastest = turn.get("fastest") if isinstance(turn.get("fastest"), dict) else entries[0]
        fname = fastest.get("name") or "the fastest car"
        ftime = fastest.get("avg_time") or fastest.get("best_time")
        player_rank = turn.get("player_rank")
        player_gap = turn.get("player_gap_to_best")
        turn_name = turn.get("turn") or turn.get("name") or "that turn"
        try:
            time_txt = f" at {float(ftime):.2f} seconds" if ftime not in [None, ""] else ""
        except Exception:
            time_txt = ""
        tail = ""
        if player_rank not in [None, "", 0]:
            try:
                tail += f" You are P{int(player_rank)} in that segment"
                if player_gap not in [None, ""]:
                    tail += f", about {delta_to_speech(float(player_gap))} off."
                else:
                    tail += "."
            except Exception:
                pass
        return f"{fname} is fastest through {turn_name}{time_txt}.{tail}".strip()

    @classmethod
    def build_turn_strength_answer(cls, packet, *, target="ahead"):
        pkt = cls._parse(packet)
        blob = pkt.get("behind") if str(target).lower() == "behind" else pkt.get("ahead")
        blob = blob or {}
        name = blob.get("name") or ("the car behind" if target == "behind" else "the car ahead")
        if name == "Clear":
            return f"No {'car behind' if target == 'behind' else 'car ahead'} is resolved clearly enough for opponent turn strengths."
        profile = blob.get("turn_profile") or {}
        if not profile:
            return f"I can see {name}, but I do not have enough completed turn timing yet to call where he is stronger or weaker."
        strong = profile.get("strong_turns") or []  # opponent faster than player
        weak = profile.get("weak_turns") or []      # player faster than opponent
        bits = []
        if strong:
            bits.append(f"{name} is better through {cls._format_turn_list(strong, positive_means_player_better=False)}")
        if weak:
            bits.append(f"you are better through {cls._format_turn_list(weak, positive_means_player_better=True)}")
        if not bits:
            return f"{name} is roughly even with you in the timed turns I have so far."
        return ". ".join(bits) + "."

    @classmethod
    def build_where_weak_answer(cls, packet):
        pkt = cls._parse(packet)
        ahead = pkt.get("ahead") or {}
        name = ahead.get("name") or "the car ahead"
        zone = pkt.get("attack_zone_detail") or pkt.get("attack_zone") or "the next brake zone"
        if name == "Clear":
            return "There is no car ahead close enough to map a real pressure point right now."
        profile = ahead.get("turn_profile") or {}
        weak = profile.get("weak_turns") or []
        if weak:
            turns = cls._format_turn_list(weak, positive_means_player_better=True)
            return f"{name} is weakest versus you at {turns}. Pressure him there; do not force the turns where he is quicker."
        projection = ahead.get("catch_projection") or {}
        eta = projection.get("laps_to_catch")
        eta_tail = f" Current catch ETA is {cls._fmt_laps(eta)}." if eta not in [None, "Unknown"] else ""
        return f"{name} is most attackable into {zone}. That is the cleanest place to build pressure.{eta_tail}"

    @classmethod
    def build_where_dangerous_answer(cls, packet):
        pkt = cls._parse(packet)
        behind = pkt.get("behind") or {}
        name = behind.get("name") or "the car behind"
        zone = pkt.get("defend_zone_detail") or pkt.get("defend_zone") or "the next brake zone"
        if name == "Clear":
            return "No immediate car behind is close enough to map a real danger point right now."
        profile = behind.get("turn_profile") or {}
        strong = profile.get("strong_turns") or []
        if strong:
            turns = cls._format_turn_list(strong, positive_means_player_better=False)
            return f"{name} is strongest versus you at {turns}. Protect those zones and prioritize clean exits."
        projection = behind.get("catch_projection") or {}
        eta = projection.get("laps_to_catch")
        eta_tail = f" Current threat ETA is {cls._fmt_laps(eta)}." if eta not in [None, "Unknown"] else ""
        return f"{name} is most dangerous into {zone}. Protect the entry and do not hand over the inside.{eta_tail}"
