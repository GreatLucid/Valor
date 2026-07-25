"""
VALOR STRATEGY ENGINE
Builds a deterministic strategy packet from live race state so Valor can answer
race-plan, fuel-margin, pit, and stint questions without pretending to have a
full opponent- or caution-aware pit wall model yet.
"""
import json


class StrategyEngineBuilder:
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
    def _fuel_model(cls, live):
        fuel_level = cls._safe_float(live.get("fuel_level"), None)
        fuel_per_lap = cls._safe_float(live.get("fuel_per_lap_avg"), None)
        laps_remaining = cls._safe_float(live.get("laps_remaining"), None)
        fuel_laps_left = None
        fuel_margin_laps = None
        fuel_status = "unknown"
        need_stop = None
        if fuel_level is not None and fuel_per_lap not in [None, 0.0] and fuel_per_lap > 0.01:
            fuel_laps_left = round(fuel_level / fuel_per_lap, 2)
            if laps_remaining is not None:
                fuel_margin_laps = round(fuel_laps_left - laps_remaining, 2)
                if fuel_margin_laps < -0.25:
                    fuel_status = "short"
                    need_stop = True
                elif fuel_margin_laps < 0.75:
                    fuel_status = "tight"
                    need_stop = False
                else:
                    fuel_status = "comfortable"
                    need_stop = False
            else:
                fuel_status = "monitor"
                need_stop = None
        return {
            "fuel_level": round(fuel_level, 2) if fuel_level is not None else None,
            "fuel_per_lap_avg": round(fuel_per_lap, 3) if fuel_per_lap is not None else None,
            "fuel_laps_left": fuel_laps_left,
            "fuel_margin_laps": fuel_margin_laps,
            "fuel_status": fuel_status,
            "need_stop": need_stop,
        }

    @classmethod
    def _stint_phase(cls, tire_age_laps):
        age = cls._safe_int(tire_age_laps, None)
        if age is None:
            return "unknown"
        if age <= 2:
            return "opening"
        if age <= 7:
            return "early"
        if age <= 14:
            return "mid"
        return "late"

    @classmethod
    def _race_phase(cls, *, current_lap, laps_remaining, time_remaining, pre_green=False):
        if pre_green:
            return "pre_green"
        lap_num = cls._safe_int(current_lap, None)
        laps_left = cls._safe_float(laps_remaining, None)
        time_left = cls._safe_float(time_remaining, None)
        if laps_left is not None:
            if laps_left <= 2.0:
                return "finish"
            if laps_left <= 6.0:
                return "closing"
        if time_left is not None:
            if time_left <= 180:
                return "finish"
            if time_left <= 600:
                return "closing"
        if lap_num is not None and lap_num <= 2:
            return "opening"
        return "mid_race"

    @classmethod
    def _position_context(cls, live):
        position = cls._safe_int(live.get("position"), None)
        start_position = cls._safe_int(live.get("start_position"), None)
        class_position = cls._safe_int(live.get("class_position"), None)
        position_delta = None
        if position is not None and start_position is not None and position > 0 and start_position > 0:
            position_delta = int(start_position - position)
        return {
            "position": position,
            "start_position": start_position,
            "class_position": class_position,
            "position_delta": position_delta,
        }

    @classmethod
    def _risk_model(cls, live, fuel_blob, race_phase, position_blob):
        caution_active = cls._safe_bool(live.get("caution_active"), False)
        local_yellow_active = cls._safe_bool(live.get("local_yellow_active"), False)
        blue_flag_active = cls._safe_bool(live.get("blue_flag_active"), False)
        pre_green = cls._safe_bool(live.get("pre_green_race_state"), False)
        position_delta = position_blob.get("position_delta")

        if pre_green:
            result_mode = "survive_launch"
            adaptation_reason = "pre_green"
        elif caution_active:
            result_mode = "reset_under_caution"
            adaptation_reason = "caution_active"
        elif local_yellow_active:
            result_mode = "risk_off"
            adaptation_reason = "local_yellow"
        elif fuel_blob.get("fuel_status") == "short":
            result_mode = "save_or_stop"
            adaptation_reason = "fuel_short"
        elif fuel_blob.get("fuel_status") == "tight":
            result_mode = "controlled_save"
            adaptation_reason = "fuel_tight"
        elif race_phase in {"closing", "finish"} and position_delta is not None and position_delta >= 2:
            result_mode = "bank_result"
            adaptation_reason = "protect_gain"
        elif race_phase in {"closing", "finish"} and position_delta is not None and position_delta <= -1:
            result_mode = "attack_result"
            adaptation_reason = "recover_loss"
        elif race_phase in {"closing", "finish"} and position_blob.get("position") is not None and position_blob.get("position") <= 3:
            result_mode = "bank_result"
            adaptation_reason = "protect_front_position"
        else:
            result_mode = "build_race"
            adaptation_reason = "stable_run"

        if result_mode in {"save_or_stop", "controlled_save"}:
            save_priority = "high"
            push_priority = "low"
        elif result_mode in {"bank_result", "risk_off", "reset_under_caution", "survive_launch"}:
            save_priority = "medium"
            push_priority = "low"
        elif result_mode == "attack_result":
            save_priority = "low"
            push_priority = "high"
        else:
            save_priority = "low"
            push_priority = "medium"

        if blue_flag_active and result_mode == "build_race":
            adaptation_reason = "blue_flag_context"

        return {
            "caution_active": caution_active,
            "local_yellow_active": local_yellow_active,
            "blue_flag_active": blue_flag_active,
            "result_mode": result_mode,
            "adaptation_reason": adaptation_reason,
            "save_priority": save_priority,
            "push_priority": push_priority,
        }

    @classmethod
    def _build_headline_and_plan(cls, *, pre_green, fuel_blob, race_phase, risk_blob, focus_turn):
        result_mode = risk_blob.get("result_mode")
        if pre_green:
            headline = "Pre-green strategy is simple: survive lap one and protect the first brake zone."
            short_plan = "Launch clean, bank the opening laps, and avoid forcing the first big move."
        elif risk_blob.get("caution_active"):
            headline = "Caution changes the picture. Reset, save what you can, and prepare for the restart."
            short_plan = "Use the caution to reset the rhythm and be ready to switch back on for green."
        elif fuel_blob.get("fuel_status") == "short":
            headline = "Fuel is short. Plan for a stop or start saving now."
            short_plan = "Short-save immediately and be ready to box when the race picture allows it."
        elif fuel_blob.get("fuel_status") == "tight":
            headline = "Fuel margin is tight."
            short_plan = "Run clean, avoid wheelspin, and trim waste until the margin opens back up."
        elif result_mode == "bank_result":
            headline = "Closing phase now. Protect the result first."
            short_plan = "Keep the risk low, defend the clean exits, and only attack where the move is high percentage."
        elif result_mode == "attack_result":
            headline = "Closing phase now. You still need to go forward."
            short_plan = "Prioritize the cleanest attack zones and keep the pressure on without forcing low-percentage moves."
        elif fuel_blob.get("fuel_status") == "comfortable":
            headline = "Fuel is comfortable right now."
            short_plan = "No need to panic-save. Prioritize pace and clean exits."
        elif race_phase == "opening":
            headline = "Opening phase now. Bank the race before you chase it."
            short_plan = "Settle the car in, hit your marks, and let the race come to you."
        elif race_phase in {"closing", "finish"}:
            headline = "Closing phase now."
            short_plan = "Protect the result first, then attack only where it is clean."
        else:
            headline = "Strategy picture is stable right now."
            short_plan = "Keep the run clean and re-check the numbers as the race develops."
        if focus_turn and result_mode in {"build_race", "bank_result", "attack_result"}:
            short_plan += f" Live focus stays {focus_turn}."
        return headline, short_plan

    @classmethod
    def build_pre_race_strategy_line(cls, strategy_packet):
        pkt = cls._parse(strategy_packet)
        if not pkt:
            return ""
        fuel_status = str(pkt.get("fuel_status") or "").strip().lower()
        focus_turn = str(pkt.get("current_focus_turn") or "").strip()
        result_mode = str(pkt.get("result_mode") or "").strip().lower()
        if bool(pkt.get("pre_green_race_state", False)):
            line = "Race plan is simple off the line: survive the first brake zone and bank a clean opening lap."
        elif fuel_status == "short":
            line = "Fuel starts tight. Avoid waste early and be ready to save from the opening run."
        elif fuel_status == "tight":
            line = "Fuel margin is tight enough that a clean run matters more than forcing the pace early."
        elif result_mode == "bank_result":
            line = "Opening plan is low-risk and tidy. Bank the result first and let the race settle."
        else:
            line = "Opening plan is clean launch, strong exits, and no wasted energy in the first laps."
        if focus_turn and focus_turn.lower() not in {"none", "unknown"}:
            line += f" Primary live focus is {focus_turn}."
        return line

    @classmethod
    def build_mid_race_radio_line(cls, strategy_packet):
        pkt = cls._parse(strategy_packet)
        if not pkt:
            return ""
        fuel_status = str(pkt.get("fuel_status") or "").strip().lower()
        race_phase = str(pkt.get("race_phase") or "").strip().lower()
        result_mode = str(pkt.get("result_mode") or "").strip().lower()
        adaptation_reason = str(pkt.get("adaptation_reason") or "").strip().lower()
        urgency = str(pkt.get("urgency") or "").strip().lower()
        laps_remaining = cls._safe_float(pkt.get("laps_remaining"), None)
        margin = cls._safe_float(pkt.get("fuel_margin_laps"), None)
        stint_phase = str(pkt.get("stint_phase") or "").strip().lower()
        caution_active = cls._safe_bool(pkt.get("caution_active"), False)

        if caution_active:
            base = "Caution is active. Reset, save what you can, and be ready to switch back on for the restart."
        elif fuel_status == "short":
            base = "Fuel is short now. Save immediately or plan for a stop."
        elif fuel_status == "tight":
            base = "Fuel margin is tight. Keep the short-save on and stay clean on throttle."
        elif result_mode == "bank_result":
            base = "You are in protect mode now. Bank the result and only defend where it is clean."
        elif result_mode == "attack_result":
            base = "You still need to attack the result. Use the cleanest zones and keep the pressure on."
        elif urgency == "high" and laps_remaining is not None and laps_remaining <= 3:
            base = "Closing phase now. Protect the result first and only attack where it is clean."
        elif race_phase == "opening":
            base = "Opening phase still. Bank a clean race before you start forcing it."
        elif urgency == "high":
            base = "Race is compressing now. Prioritize clean exits and low-risk decisions."
        elif stint_phase in {"mid", "late"}:
            base = "Mid-stint now. Keep the run tidy and protect the tires on exit."
        else:
            base = "Strategy is stable right now. Keep building the race cleanly."

        if margin is not None and fuel_status in {"short", "tight"}:
            base += f" Fuel margin is {margin:+.1f} laps."
        elif adaptation_reason == "protect_gain":
            base += " You have already gained track position."
        elif adaptation_reason == "recover_loss":
            base += " You still need to recover places."
        return base

    @classmethod
    def build_packet(cls, *, track_name, session_type, live_packet, progression_packet=None, current_focus_turn=None):
        live = cls._parse(live_packet)
        prog = cls._parse(progression_packet)
        fuel_blob = cls._fuel_model(live)
        laps_remaining = cls._safe_float(live.get("laps_remaining"), None)
        time_remaining = cls._safe_float(live.get("session_time_remaining_seconds"), None)
        tire_age = cls._safe_int(live.get("estimated_tire_age_laps"), None)
        stint_phase = cls._stint_phase(tire_age)
        pre_green = bool(live.get("pre_green_race_state", False))
        focus_turn = str(current_focus_turn or prog.get("next_focus") or live.get("focus_turn") or "").strip()
        current_lap = cls._safe_int(live.get("current_lap"), None)
        race_phase = cls._race_phase(current_lap=current_lap, laps_remaining=laps_remaining, time_remaining=time_remaining, pre_green=pre_green)
        position_blob = cls._position_context(live)
        risk_blob = cls._risk_model(live, fuel_blob, race_phase, position_blob)

        urgency = "low"
        if risk_blob.get("caution_active"):
            urgency = "medium"
        elif fuel_blob.get("fuel_status") == "short":
            urgency = "high"
        elif fuel_blob.get("fuel_status") == "tight":
            urgency = "medium"
        elif race_phase in {"closing", "finish"}:
            urgency = "high"
        elif time_remaining is not None and time_remaining <= 900:
            urgency = "medium"

        headline, short_plan = cls._build_headline_and_plan(
            pre_green=pre_green,
            fuel_blob=fuel_blob,
            race_phase=race_phase,
            risk_blob=risk_blob,
            focus_turn=focus_turn,
        )

        packet = {
            "track_name": str(track_name or "the track"),
            "session_type": str(session_type or "Unknown"),
            "current_lap": current_lap,
            "laps_remaining": laps_remaining,
            "session_time_remaining_seconds": round(time_remaining, 1) if time_remaining is not None else None,
            "estimated_tire_age_laps": tire_age,
            "stint_phase": stint_phase,
            "pre_green_race_state": pre_green,
            "current_focus_turn": focus_turn or None,
            "urgency": urgency,
            "race_phase": race_phase,
            "headline": headline,
            "short_plan": short_plan,
            **position_blob,
            **risk_blob,
            **fuel_blob,
        }
        state_key = "|".join([
            str(packet.get("fuel_status") or "unknown"),
            str(packet.get("race_phase") or "unknown"),
            str(packet.get("result_mode") or "neutral"),
            str(packet.get("adaptation_reason") or "stable"),
            str(int(round(float(packet.get("laps_remaining") or 0.0)))) if packet.get("laps_remaining") not in [None, "Unknown"] else "u",
        ])
        packet["state_key"] = state_key
        return json.dumps(packet, default=str)