"""
VALOR RAIN INTELLIGENCE
Deterministic helpers that turn live wetness and weather context into honest,
race-usable rain guidance without pretending we have a real forward forecast.
"""
import json
import re


class RainIntelligenceBuilder:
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
            if isinstance(value, str):
                m = re.search(r"-?\d+(?:\.\d+)?", value)
                if m:
                    return float(m.group(0))
            return float(value)
        except Exception:
            return default

    @staticmethod
    def _safe_bool(value, default=False):
        if isinstance(value, bool):
            return value
        if value in [None, "", "Unknown", "Unavailable", "None"]:
            return default
        text = str(value).strip().lower()
        if text in {"1", "true", "yes", "on"}:
            return True
        if text in {"0", "false", "no", "off"}:
            return False
        return bool(value)

    @classmethod
    def _turns(cls, track_knowledge_packet):
        pkt = cls._parse(track_knowledge_packet)
        turns = pkt.get("turns") or []
        return [t for t in turns if isinstance(t, dict)]

    @classmethod
    def _surface_state(cls, wetness, declared_wet=False):
        txt = str(wetness or "").strip().lower()
        val = cls._safe_float(wetness, None)
        if any(k in txt for k in ["soaked", "very wet", "flooded"]):
            return "soaked"
        if any(k in txt for k in ["wet", "rain"]):
            return "wet"
        if any(k in txt for k in ["damp", "moist"]):
            return "damp"
        if any(k in txt for k in ["dry"]):
            return "dry"
        if val is not None:
            # Treat small enum-like wetness values as dry unless the sim declares wet.
            # This prevents dry sessions from being called damp spots over radio.
            if val <= 0.1:
                return "dry"
            if val <= 1.0:
                return "damp_spots" if declared_wet else "dry"
            if val <= 2.0:
                return "damp" if declared_wet else "dry"
            if val <= 3.5:
                return "wet"
            return "soaked"
        return "wet" if declared_wet else "unknown"

    @classmethod
    def _baseline_mode(cls, surface_state):
        if surface_state in {"wet", "soaked"}:
            return "suppress_dry_baseline"
        if surface_state in {"damp", "damp_spots"}:
            return "soften_dry_baseline"
        if surface_state == "dry":
            return "normal"
        return "unknown"

    @classmethod
    def _surface_rank(cls, state):
        order = {"dry": 0, "damp_spots": 1, "damp": 2, "wet": 3, "soaked": 4}
        return order.get(str(state or "").strip().lower(), -1)

    @classmethod
    def _condition_trend(cls, current_state, previous_state=None, current_wetness=None, previous_wetness=None):
        cur_rank = cls._surface_rank(current_state)
        prev_rank = cls._surface_rank(previous_state)
        if previous_state in [None, "", "unknown", "Unavailable"]:
            return "new_reading", "first_reading"
        if cur_rank > prev_rank:
            return "worsening", "surface_state_up"
        if cur_rank < prev_rank:
            return "drying", "surface_state_down"
        cur_w = cls._safe_float(current_wetness, None)
        prev_w = cls._safe_float(previous_wetness, None)
        if cur_w is not None and prev_w is not None:
            delta = cur_w - prev_w
            if delta >= 0.35:
                return "worsening", "wetness_rising"
            if delta <= -0.35:
                return "drying", "wetness_falling"
            if abs(delta) >= 0.15:
                return "stabilizing", "wetness_moving_small"
        return "stable", "surface_state_steady"


    @classmethod
    def _brake_risk_turns(cls, turns):
        def score(turn):
            brake = cls._safe_float(turn.get("peak_brake_pct"), 0.0) or 0.0
            entry = cls._safe_float(turn.get("entry_speed_mph"), 0.0) or 0.0
            min_speed = cls._safe_float(turn.get("min_speed_mph"), 0.0) or 0.0
            bucket = str(turn.get("corner_bucket") or "").lower()
            bucket_bonus = 18 if bucket == "heavy_brake" else 10 if bucket == "brush_brake" else 0
            return bucket_bonus + brake * 0.9 + max(0.0, entry - min_speed) * 0.25 + entry * 0.08
        ranked = sorted(turns, key=score, reverse=True)
        return [str(t.get("name") or "").strip() for t in ranked if str(t.get("name") or "").strip()][:2]

    @classmethod
    def _throttle_risk_turns(cls, turns):
        def score(turn):
            bucket = str(turn.get("corner_bucket") or "").lower()
            throttle = cls._safe_float(turn.get("throttle_pickup_phase"), None)
            full_throttle = cls._safe_float(turn.get("full_throttle_phase"), None)
            min_speed = cls._safe_float(turn.get("min_speed_mph"), 0.0) or 0.0
            exit_speed = cls._safe_float(turn.get("exit_speed_mph"), 0.0) or 0.0
            bucket_bonus = 16 if bucket in {"no_brake", "light_brake"} else 6
            if throttle is None:
                throttle_score = 8
            else:
                throttle_score = max(0.0, 0.65 - throttle) * 18.0
            if full_throttle is None:
                throttle_score += 4
            else:
                throttle_score += max(0.0, 0.8 - full_throttle) * 10.0
            return bucket_bonus + throttle_score + exit_speed * 0.08 + min_speed * 0.05
        ranked = sorted(turns, key=score, reverse=True)
        return [str(t.get("name") or "").strip() for t in ranked if str(t.get("name") or "").strip()][:2]

    @classmethod
    def build_packet(cls, *, track_name, live_packet, track_knowledge_packet=None, strategy_packet=None, previous_rain_packet=None):
        live = cls._parse(live_packet)
        strategy = cls._parse(strategy_packet)
        turns = cls._turns(track_knowledge_packet)
        declared_wet = cls._safe_bool(live.get("weather_declared_wet"), False)
        wetness = live.get("track_wetness")
        surface_state = cls._surface_state(wetness, declared_wet=declared_wet)
        baseline_mode = cls._baseline_mode(surface_state)
        prev = cls._parse(previous_rain_packet)
        previous_state = str(prev.get("surface_state") or "").strip().lower() or None
        previous_wetness = prev.get("track_wetness")
        condition_trend, transition_reason = cls._condition_trend(surface_state, previous_state=previous_state, current_wetness=wetness, previous_wetness=previous_wetness)
        brake_risk_turns = cls._brake_risk_turns(turns)
        throttle_risk_turns = cls._throttle_risk_turns(turns)
        skies = str(live.get("skies") or "").strip()
        humidity = cls._safe_float(live.get("humidity_pct"), None)
        wind = cls._safe_float(live.get("wind_kph"), None)
        air = cls._safe_float(live.get("air_temp_c"), None)
        track = cls._safe_float(live.get("track_temp_c"), None)

        if baseline_mode == "suppress_dry_baseline":
            headline = "Dry baseline is no longer a true target."
            plan = "Brake earlier, open the hands sooner, and treat traction as the main limit."
        elif baseline_mode == "soften_dry_baseline":
            headline = "Dry baseline is only a soft reference right now."
            plan = "Add braking margin and be patient to power in the risk turns."
        elif baseline_mode == "normal":
            headline = "Surface looks dry enough for normal baseline use."
            plan = "Use the dry references normally unless the live grip picture changes."
        else:
            headline = "Rain state is not fully resolved yet."
            plan = "Use live feel first and treat dry baseline as reference only."

        if condition_trend == "worsening":
            headline = "Conditions are getting worse now."
            plan = "Add margin immediately, especially in the brake and traction risk turns."
        elif condition_trend == "drying" and baseline_mode != "suppress_dry_baseline":
            headline = "Surface is coming back toward you."
            plan = "Tighten back toward the dry references gradually, not all at once."
        elif condition_trend == "stabilizing" and baseline_mode in {"soften_dry_baseline", "suppress_dry_baseline"}:
            headline = "Conditions are moving but not settled yet."
            plan = "Keep using margin and wait for the grip picture to stabilize before committing more."

        if surface_state in {"wet", "soaked"}:
            grip_warning = "Expect lower braking grip, less rotation security, and earlier traction limits."
        elif surface_state in {"damp", "damp_spots"}:
            grip_warning = "Grip is mixed. The car can feel normal one corner and low-confidence in the next."
        else:
            grip_warning = "No strong live wetness warning right now."

        packet = {
            "track_name": str(track_name or "the track"),
            "weather_summary": str(live.get("weather_summary") or "").strip() or None,
            "skies": skies or None,
            "humidity_pct": round(humidity, 1) if humidity is not None else None,
            "wind_kph": round(wind, 1) if wind is not None else None,
            "air_temp_c": round(air, 1) if air is not None else None,
            "track_temp_c": round(track, 1) if track is not None else None,
            "track_wetness": wetness,
            "weather_declared_wet": declared_wet,
            "surface_state": surface_state,
            "previous_surface_state": previous_state,
            "condition_trend": condition_trend,
            "transition_reason": transition_reason,
            "rain_now": bool(declared_wet or surface_state in {"wet", "soaked"}),
            "baseline_mode": baseline_mode,
            "brake_risk_turns": brake_risk_turns,
            "throttle_risk_turns": throttle_risk_turns,
            "grip_warning": grip_warning,
            "strategy_overlap": str(strategy.get("result_mode") or "").strip() or None,
            "headline": headline,
            "short_plan": plan,
        }
        packet["condition_key"] = "|".join([
            str(packet.get("surface_state") or "unknown"),
            str(packet.get("baseline_mode") or "unknown"),
            str(packet.get("condition_trend") or "unknown"),
        ])
        return json.dumps(packet, default=str)

    @classmethod
    def build_pre_race_line(cls, rain_packet):
        pkt = cls._parse(rain_packet)
        if not pkt:
            return ""
        baseline_mode = str(pkt.get("baseline_mode") or "").strip().lower()
        brake_turns = pkt.get("brake_risk_turns") or []
        throttle_turns = pkt.get("throttle_risk_turns") or []
        if baseline_mode == "suppress_dry_baseline":
            line = "Wet plan now. Dry baseline is not the target."
        elif baseline_mode == "soften_dry_baseline":
            line = "Surface is mixed. Use the dry baseline as reference only, not as a hard target."
        else:
            return ""
        if brake_turns:
            line += f" Be careful into {brake_turns[0]}."
        if throttle_turns:
            line += f" Biggest traction risk is out of {throttle_turns[0]}."
        return line

    @classmethod
    def build_mid_race_line(cls, rain_packet):
        pkt = cls._parse(rain_packet)
        if not pkt:
            return ""
        baseline_mode = str(pkt.get("baseline_mode") or "").strip().lower()
        if baseline_mode == "normal":
            return ""
        plan = str(pkt.get("short_plan") or "").strip()
        return plan or "Surface is changing. Keep margin in the car."


    @classmethod
    def build_transition_radio_line(cls, rain_packet):
        pkt = cls._parse(rain_packet)
        if not pkt:
            return ""
        trend = str(pkt.get("condition_trend") or "").strip().lower()
        baseline_mode = str(pkt.get("baseline_mode") or "").strip().lower()
        brake_turns = pkt.get("brake_risk_turns") or []
        throttle_turns = pkt.get("throttle_risk_turns") or []
        if trend == "worsening":
            line = "Grip is getting worse now. Add margin."
            if brake_turns:
                line += f" Watch the brake into {brake_turns[0]}."
            if throttle_turns:
                line += f" Biggest traction risk is out of {throttle_turns[0]}."
            return line
        if trend == "drying":
            line = "Surface is coming back now."
            if baseline_mode == "soften_dry_baseline":
                line += " Tighten back toward the dry marks gradually."
            else:
                line += " Build the pace back in step by step."
            return line
        if trend == "stabilizing" and baseline_mode in {"soften_dry_baseline", "suppress_dry_baseline"}:
            return "Conditions are moving around. Keep the margin in until the grip picture settles."
        return ""

    @classmethod
    def build_changing_conditions_line(cls, rain_packet):
        pkt = cls._parse(rain_packet)
        if not pkt:
            return "I do not have a reliable changing-conditions read yet."
        trend = str(pkt.get("condition_trend") or "").strip().lower()
        reason = str(pkt.get("transition_reason") or "").strip().replace("_", " ")
        state = str(pkt.get("surface_state") or "unknown").replace("_", " ")
        base = f"Surface reads {state}."
        if trend == "worsening":
            base += " Conditions are getting worse now."
        elif trend == "drying":
            base += " The surface is drying back up."
        elif trend == "stabilizing":
            base += " Conditions are moving but not settled yet."
        else:
            base += " Conditions look fairly stable right now."
        detail = str(pkt.get("short_plan") or "").strip()
        if detail:
            base += f" {detail}"
        if reason and reason not in {"surface state steady", "first reading"}:
            base += f" Trigger is {reason}."
        return base

    @classmethod
    def build_surface_line(cls, rain_packet):
        pkt = cls._parse(rain_packet)
        if not pkt:
            return "Rain state is not resolved yet."
        raw_state = str(pkt.get("surface_state") or "unknown")
        state = raw_state.replace("_", " ")
        weather = str(pkt.get("weather_summary") or "").strip()
        if raw_state in {"dry", "damp_spots"} and pkt.get("weather_declared_wet") is not True:
            base = "Surface looks dry enough right now."
        else:
            base = f"Surface reads {state}."
        if weather:
            base += f" Conditions {weather}."
        return base

    @classmethod
    def build_forecast_line(cls, rain_packet):
        pkt = cls._parse(rain_packet)
        if not pkt:
            return "I do not have a real forward rain forecast in the live packet."
        if pkt.get("weather_declared_wet") is True:
            return "Declared wet is on right now. That is current wet-condition data, not a forward forecast."
        state = str(pkt.get("surface_state") or "unknown")
        if state in {"wet", "soaked", "damp"}:
            return f"Current surface reads {state.replace(chr(95), chr(32))}, but I do not have a true forward rain forecast."
        return "I do not have a true forward rain forecast in the live packet. Current surface looks dry right now."

    @classmethod
    def build_baseline_line(cls, rain_packet):
        pkt = cls._parse(rain_packet)
        if not pkt:
            return "Baseline trust is not resolved yet."
        mode = str(pkt.get("baseline_mode") or "unknown")
        if mode == "suppress_dry_baseline":
            return "Do not trust the dry baseline as a target right now. Use it only as a loose map reference."
        if mode == "soften_dry_baseline":
            return "Dry baseline is only a soft reference right now. Give yourself extra brake and traction margin."
        if mode == "normal":
            return "Dry baseline still looks usable right now."
        return "Use live grip feel first. The dry baseline is only a reference until wetness is clearer."

    @classmethod
    def build_adjustment_line(cls, rain_packet):
        pkt = cls._parse(rain_packet)
        if not pkt:
            return "Add margin on brake and throttle until the surface is clearer."
        brake_turns = pkt.get("brake_risk_turns") or []
        throttle_turns = pkt.get("throttle_risk_turns") or []
        base = str(pkt.get("short_plan") or "Add margin on brake and throttle.").strip()
        trend = str(pkt.get("condition_trend") or "").strip().lower()
        if trend == "worsening":
            base = "Conditions are getting worse. " + base[0].lower() + base[1:] if base else "Conditions are getting worse. Add margin on brake and throttle."
        elif trend == "drying":
            base = "Surface is coming back. Tighten toward the dry references gradually."
        extras = []
        if brake_turns:
            extras.append(f"Brake-risk turn is {brake_turns[0]}")
        if throttle_turns:
            extras.append(f"traction-risk turn is {throttle_turns[0]}")
        if extras:
            base += " " + "; ".join(extras) + "."
        return base

    @classmethod
    def build_risk_line(cls, rain_packet):
        pkt = cls._parse(rain_packet)
        if not pkt:
            return "The biggest wet-risk turns are not mapped yet."
        brake_turns = pkt.get("brake_risk_turns") or []
        throttle_turns = pkt.get("throttle_risk_turns") or []
        bits = []
        if brake_turns:
            bits.append(f"be careful on brake into {brake_turns[0]}")
        if throttle_turns:
            bits.append(f"protect traction out of {throttle_turns[0]}")
        if bits:
            return "In the wet, " + " and ".join(bits) + "."
        return str(pkt.get("grip_warning") or "Grip is reduced where the surface is weakest.")


    @classmethod
    def build_turn_coaching_note(cls, rain_packet, turn_name=None, spoken=False):
        pkt = cls._parse(rain_packet)
        if not pkt:
            return ""
        mode = str(pkt.get("baseline_mode") or "").strip().lower()
        if mode == "normal":
            return ""
        turn_norm = cls._normalize_name(turn_name)
        brake_turns = [str(x).strip() for x in (pkt.get("brake_risk_turns") or []) if str(x).strip()]
        throttle_turns = [str(x).strip() for x in (pkt.get("throttle_risk_turns") or []) if str(x).strip()]
        is_brake_turn = turn_norm and any(cls._normalize_name(x) == turn_norm for x in brake_turns)
        is_throttle_turn = turn_norm and any(cls._normalize_name(x) == turn_norm for x in throttle_turns)

        if mode == "suppress_dry_baseline":
            if is_brake_turn and is_throttle_turn:
                return "Wet corner here — brake earlier, release cleaner, and be patient to power." if spoken else "Dry numbers are gone here. Brake earlier, release cleaner, and be patient to power."
            if is_brake_turn:
                return "Wet brake zone here — brake earlier and release with more margin." if spoken else "Dry brake marks are not the target here. Brake earlier and release with more margin."
            if is_throttle_turn:
                return "Traction is the limit here — wait on the power and open the hands sooner." if spoken else "Traction is the limit here. Wait on the power and open the hands sooner."
            return "Wet plan now — dry numbers are not the target." if spoken else "Dry baseline is not the target right now. Add braking margin and be patient to power."

        if mode == "soften_dry_baseline":
            if is_brake_turn and is_throttle_turn:
                return "Mixed grip here — add a little brake margin and stay patient to power." if spoken else "Grip is mixed here. Add a little brake margin and stay patient to power."
            if is_brake_turn:
                return "Mixed grip on entry here — give the brake phase more margin." if spoken else "Grip is mixed on entry here. Give the brake phase more margin."
            if is_throttle_turn:
                return "Mixed grip on exit here — be patient to power." if spoken else "Grip is mixed on exit here. Be patient to power."
            return "Surface is mixed — use the dry line as reference only." if spoken else "Surface is mixed. Use the dry baseline as a soft reference only."

        return ""