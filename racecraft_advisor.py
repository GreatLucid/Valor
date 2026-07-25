"""
VALOR RACECRAFT ADVISOR
Deterministic helpers for pre-race briefing and smarter live racecraft phrasing.
Uses track knowledge and progression context to surface practical pass, defend,
and danger zones without relying on generic LLM wording.
"""
import json
from valor_time_speech import lap_time_to_speech, normalize_time_text_for_speech, clean_spoken_time_text


class RacecraftAdvisor:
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
        return cls._sort_pass_candidates(turns)[0] if turns else None

    @classmethod
    def _pick_danger_turn(cls, track_knowledge_packet):
        turns = cls._turns(track_knowledge_packet)
        return cls._sort_danger_candidates(turns)[0] if turns else None

    @classmethod
    def _pick_progression_focus(cls, progression_packet):
        pkt = cls._parse(progression_packet)
        weak_turns = pkt.get("weak_turns") or []
        if isinstance(weak_turns, list) and weak_turns and isinstance(weak_turns[0], dict):
            turn = str(weak_turns[0].get("turn") or "").strip()
            if turn:
                return turn
        focus = str(pkt.get("next_focus") or "").strip()
        return focus or None

    @classmethod
    def _turn_summary_bits(cls, turn):
        if not turn:
            return None, None
        shape = str(turn.get("shape_label") or "").strip()
        brake = str(turn.get("brake_label") or "").strip()
        gear = cls._safe_float(turn.get("recommended_gear"), None)
        min_speed = cls._safe_float(turn.get("min_speed_mph"), None)
        refs = []
        if brake:
            refs.append(brake)
        if gear not in [None, 0]:
            refs.append(f"gear {int(gear)}")
        if min_speed is not None:
            refs.append(f"{min_speed:.0f} minimum")
        return shape, refs

    @classmethod
    def _relation_phrase(cls, live, key_prefix):
        reason = str(live.get(f"{key_prefix}_reason") or "").strip().lower()
        same_class = bool(live.get(f"{key_prefix}_same_class"))
        if reason == "position":
            return "for position"
        if reason == "multiclass":
            return "multiclass traffic"
        if reason == "lapped":
            return "a lapped-car context"
        if same_class:
            return "same class"
        return ""

    @classmethod
    def build_pre_race_briefing(cls, *, track_name, live_packet, track_knowledge_packet, progression_packet=None, current_focus_turn=None):
        live = cls._parse(live_packet)
        pass_turn = cls._pick_pass_turn(track_knowledge_packet)
        danger_turn = cls._pick_danger_turn(track_knowledge_packet)
        focus_turn = current_focus_turn or cls._pick_progression_focus(progression_packet)
        weather = str(live.get("weather_summary") or "").strip()
        target = str(live.get("target_lap_time") or "").strip()
        bits = [f"Race ready at {track_name}."]
        if target and target not in {"Unavailable", "Unknown", "None"}:
            target_speech = normalize_time_text_for_speech(lap_time_to_speech(target, fallback=target))
            bits.append(f"Target lap is {target_speech}.")
        if pass_turn:
            bits.append(f"Best passing shot looks like {pass_turn.get('name')}.")
        if danger_turn:
            bits.append(f"Big danger zone is {danger_turn.get('name')}.")
        if focus_turn and str(focus_turn).lower() not in {'none', 'unknown'}:
            bits.append(f"Primary focus is {focus_turn}.")
        if weather and weather not in {"Unavailable", "Unknown", "None"}:
            bits.append(f"Weather {weather}.")
        bits.append("Priority is a clean launch and disciplined first brake zone.")
        return clean_spoken_time_text(" ".join(bits))

    @classmethod
    def build_pass_zone_answer(cls, track_knowledge_packet):
        turn = cls._pick_pass_turn(track_knowledge_packet)
        if not turn:
            return "Pass zone is not mapped cleanly enough yet."
        shape, refs = cls._turn_summary_bits(turn)
        refs_text = f" Baseline there is {', '.join(refs)}." if refs else ""
        shape_text = f" It is a {shape}." if shape else ""
        return f"Best attack zone is {turn.get('name')}.{shape_text}{refs_text}"

    @classmethod
    def build_defend_zone_answer(cls, track_knowledge_packet):
        turn = cls._pick_pass_turn(track_knowledge_packet)
        if not turn:
            return "Defend zone is not mapped cleanly enough yet."
        shape, refs = cls._turn_summary_bits(turn)
        refs_text = f" Baseline there is {', '.join(refs)}." if refs else ""
        shape_text = f" It is a {shape}." if shape else ""
        return f"Main defend zone is the entry to {turn.get('name')}.{shape_text} Protect the inside early and prioritize a stable exit.{refs_text}"

    @classmethod
    def build_danger_zone_answer(cls, track_knowledge_packet):
        turn = cls._pick_danger_turn(track_knowledge_packet)
        if not turn:
            return "Danger zone is not mapped cleanly enough yet."
        shape = str(turn.get("shape_label") or "").strip()
        bucket = str(turn.get("corner_bucket") or "corner").replace("_", " ")
        throttle = str(turn.get("throttle_label") or "").strip()
        tail = []
        if shape:
            tail.append(shape)
        elif bucket:
            tail.append(bucket)
        if throttle:
            tail.append(throttle)
        detail = " ".join(tail).strip()
        if detail:
            return f"Biggest danger zone is {turn.get('name')}. It is a {detail}, so stay tidy on entry and protect the car balance there."
        return f"Biggest danger zone is {turn.get('name')}. Stay tidy on entry and do not give away the car balance there."

    @classmethod
    def build_live_focus_answer(cls, *, live_packet, progression_packet=None):
        live = cls._parse(live_packet)
        ahead = str(live.get("car_ahead") or "").strip()
        behind = str(live.get("car_behind") or "").strip()
        ga = live.get("gap_to_car_ahead_seconds")
        gb = live.get("gap_to_car_behind_seconds")
        focus = cls._pick_progression_focus(progression_packet)
        pos_delta = live.get("position_delta")
        bits = []
        if ahead and ahead.lower() != 'clear':
            rel = cls._relation_phrase(live, "car_ahead")
            suffix = f", {rel}" if rel else ""
            bits.append(f"Ahead is {ahead}{suffix}, gap {ga}.")
        if behind and behind.lower() != 'clear':
            rel = cls._relation_phrase(live, "car_behind")
            suffix = f", {rel}" if rel else ""
            bits.append(f"Behind is {behind}{suffix}, gap {gb}.")
        if pos_delta not in [None, "", "Unknown"]:
            try:
                pd = int(pos_delta)
                if pd > 0:
                    bits.append(f"You're up {pd} on the start.")
                elif pd < 0:
                    bits.append(f"You're down {abs(pd)} on the start.")
            except Exception:
                pass
        if focus:
            bits.append(f"Main self-focus is still {focus}.")
        return " ".join(bits) if bits else "No immediate racecraft focus is standing out yet."

    @classmethod
    def build_live_racecraft_hint(cls, *, action, context, live_packet, track_knowledge_packet, progression_packet=None, current_focus_turn=None):
        context = context or {}
        reason = str(context.get("reason") or "generic")
        pass_turn = cls._pick_pass_turn(track_knowledge_packet)
        danger_turn = cls._pick_danger_turn(track_knowledge_packet)
        focus_turn = current_focus_turn or cls._pick_progression_focus(progression_packet)
        attack_turn = pass_turn.get("name") if pass_turn else focus_turn or "the next brake zone"
        defend_turn = danger_turn.get("name") if danger_turn else (pass_turn.get("name") if pass_turn else focus_turn or "the next brake zone")
        if action == "attack":
            if reason == "position":
                return f"Reeling him in for position. Best attack zone is {attack_turn}. Build the exit before it."
            if reason == "multiclass":
                return f"Traffic ahead. Best place to clear them is {attack_turn}."
            if reason == "lapped":
                return f"Lapped car ahead. Clear it clean into {attack_turn}."
            return f"Car ahead. Build the run into {attack_turn}."
        if reason == "position":
            return f"Car closing for position. Protect the entry to {defend_turn}."
        if reason == "multiclass":
            return f"Faster class closing. Stay predictable through {defend_turn}."
        if reason == "lapped":
            return f"Lapped car behind. Stay predictable through {defend_turn}."
        return f"Car closing behind. Be tidy through {defend_turn}."