"""
VALOR TRACK KNOWLEDGE
Builds a structured, deterministic track knowledge packet from enriched turn profiles.
Pass 5: turn-shape truth + brake-field alias hardening.
"""
import json
import re


class TrackKnowledgeBuilder:
    @staticmethod
    def _safe_float(value, default=None, digits=2):
        try:
            if value in [None, "", "Unknown", "Unavailable", "None"]:
                return default
            out = float(value)
            if digits is None:
                return out
            return round(out, digits)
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

    @classmethod
    def _first_float(cls, source, keys, default=None, digits=2):
        for key in keys:
            if not isinstance(source, dict):
                continue
            if key in source and source.get(key) not in [None, "", "Unknown", "Unavailable", "None"]:
                val = cls._safe_float(source.get(key), default=None, digits=digits)
                if val is not None:
                    return val
        return default

    @classmethod
    def _first_int(cls, source, keys, default=None):
        for key in keys:
            if not isinstance(source, dict):
                continue
            if key in source and source.get(key) not in [None, "", "Unknown", "Unavailable", "None"]:
                val = cls._safe_int(source.get(key), default=None)
                if val is not None:
                    return val
        return default

    @staticmethod
    def _extract_index(turn_name, fallback=None):
        m = re.search(r"(\d+[A-Za-z]?)", str(turn_name or ""))
        if m:
            return m.group(1)
        return fallback

    @staticmethod
    def _normalize_pct(value):
        try:
            return float(value) % 1.0
        except Exception:
            return None

    @staticmethod
    def _dist_pct(start, end):
        if start is None or end is None:
            return 0.0
        d = float(end) - float(start)
        return d if d >= 0.0 else d + 1.0

    @classmethod
    def _phase_in_turn(cls, start, end, landmark):
        start = cls._normalize_pct(start)
        end = cls._normalize_pct(end)
        landmark = cls._normalize_pct(landmark)
        if start is None or end is None or landmark is None:
            return None
        span = cls._dist_pct(start, end)
        if span <= 1e-9:
            return None
        dist = cls._dist_pct(start, landmark)
        return round(max(0.0, min(1.0, dist / span)), 3)

    @classmethod
    def _speed_phase(cls, entry_speed, min_speed, exit_speed):
        vals = [v for v in [entry_speed, min_speed, exit_speed] if v is not None]
        if not vals:
            return "unknown"
        slowest = min(vals)
        if slowest <= 38:
            return "slow"
        if slowest <= 58:
            return "medium_slow"
        if slowest <= 82:
            return "medium"
        return "fast"

    @staticmethod
    def _direction_label(dir_value, name, corner_type):
        d = str(dir_value or "").strip().lower()
        if d in {"l", "left"}:
            return "left"
        if d in {"r", "right"}:
            return "right"
        probe = f"{name} {corner_type}".lower()
        if "left" in probe:
            return "left"
        if "right" in probe:
            return "right"
        return "unknown"

    @classmethod
    def _corner_bucket(cls, corner_type, brake_peak, gear=None, min_speed=None, entry_speed=None, exit_speed=None):
        # Bucket is about the control demand, not the corner name. Avoid letting bad generated
        # corner_type values (for example every turn marked slow_hairpin) contaminate the guide.
        bp = cls._safe_float(brake_peak, default=0.0, digits=1) or 0.0
        gear = cls._safe_int(gear)
        min_speed = cls._safe_float(min_speed, default=None, digits=1)
        entry_speed = cls._safe_float(entry_speed, default=None, digits=1)

        if bp >= 65.0:
            return "heavy_brake"
        if bp >= 32.0:
            return "firm_brake"
        if bp >= 12.0:
            return "brush_brake"
        if bp >= 4.0:
            return "light_brake"

        # If the profile says no brake, call it no brake/roll even when the minimum speed is low.
        # Some small tracks have slow corners that are rotation/throttle limited, not brake zones.
        return "no_brake"

    @staticmethod
    def _brake_label(bucket, brake_peak):
        bp = TrackKnowledgeBuilder._safe_float(brake_peak, default=0.0, digits=1) or 0.0
        if bucket == "heavy_brake":
            return "big brake"
        if bucket == "firm_brake":
            return "firm brake"
        if bucket == "brush_brake":
            return "brush brake"
        if bucket == "light_brake":
            return "small brake or settle"
        if bp > 0:
            return "tiny settle"
        return "roll or lift"

    @staticmethod
    def _side_word(direction):
        return "left-hander" if direction == "left" else "right-hander" if direction == "right" else "corner"

    @classmethod
    def _shape_label(cls, corner_type, bucket, gear, min_speed, direction, *, brake_peak=None, span=None, entry_speed=None, exit_speed=None):
        c = str(corner_type or "").replace("_", " ").strip().lower()
        side = cls._side_word(direction)
        gear = cls._safe_int(gear)
        min_speed = cls._safe_float(min_speed, default=None, digits=1)
        bp = cls._safe_float(brake_peak, default=0.0, digits=1) or 0.0
        span = cls._safe_float(span, default=None, digits=4)
        speed_phase = cls._speed_phase(entry_speed, min_speed, exit_speed)

        # Only call something a hairpin if multiple signals agree. This prevents a generated
        # corner_type like slow_hairpin from making the whole track sound like hairpins.
        true_hairpin = bool(
            "hairpin" in c
            and bp >= 55.0
            and min_speed is not None and min_speed <= 42.0
            and (span is None or span >= 0.025)
        )
        if true_hairpin:
            return f"slow {side} hairpin" if side != "corner" else "slow hairpin"

        if "chicane" in c or "esses" in c:
            if speed_phase in {"slow", "medium_slow"}:
                return f"technical {side} chicane" if side != "corner" else "technical chicane"
            return f"flowing {side} chicane" if side != "corner" else "flowing chicane"

        if bucket == "heavy_brake":
            return f"heavy-brake {side}" if side != "corner" else "heavy-brake corner"
        if bucket == "firm_brake":
            return f"slow rotation {side}" if side != "corner" else "slow rotation corner"
        if bucket == "brush_brake":
            return f"medium-speed {side}" if side != "corner" else "medium-speed corner"
        if bucket == "light_brake":
            return f"flowing {side}" if side != "corner" else "flowing corner"

        if speed_phase == "slow":
            return f"slow roll-speed {side}" if side != "corner" else "slow roll-speed corner"
        if speed_phase == "medium_slow":
            return f"medium-slow {side}" if side != "corner" else "medium-slow corner"
        if speed_phase == "medium":
            return f"flowing {side}" if side != "corner" else "flowing corner"
        return f"fast {side}" if side != "corner" else "fast corner"

    @staticmethod
    def _throttle_label(throttle_pickup, full_throttle):
        tp = TrackKnowledgeBuilder._safe_float(throttle_pickup, default=None, digits=3)
        fp = TrackKnowledgeBuilder._safe_float(full_throttle, default=None, digits=3)
        if tp is None:
            return "build the throttle cleanly"
        if tp <= 0.28:
            base = "go back to power early"
        elif tp <= 0.56:
            base = "go back to power just after apex"
        else:
            base = "be patient to power"
        if fp is None:
            return base
        if fp <= 0.68:
            return f"{base} and commit early"
        if fp <= 0.84:
            return f"{base} and be fully committed by exit"
        return f"{base} and build to full throttle on exit"

    @staticmethod
    def _phase_pct_text(phase):
        val = TrackKnowledgeBuilder._safe_float(phase, default=None, digits=3)
        if val is None:
            return None
        return int(round(val * 100.0))

    @classmethod
    def _guide_summary(cls, *, name, shape_label, brake_label, gear, min_speed, brake_peak, brake_phase, apex_phase, throttle_label):
        bits = [f"{name} is a {shape_label}."]
        detail = []
        if brake_label:
            if brake_peak not in [None, ""] and float(brake_peak) > 0.0:
                detail.append(f"{brake_label}, peaking near {float(brake_peak):.0f} percent")
            else:
                detail.append(brake_label)
        if gear not in [None, "", 0]:
            detail.append(f"gear {gear}")
        if min_speed not in [None, ""]:
            detail.append(f"about {float(min_speed):.0f} minimum")
        if detail:
            bits.append("Baseline wants " + ", ".join(detail) + ".")
        if throttle_label:
            bits.append(throttle_label.capitalize().rstrip(".") + ".")
        return " ".join(bits)

    @classmethod
    def build_packet(cls, track_name, target_lap_time, turn_profiles):
        turns = []
        bucket_counts = {"heavy_brake": 0, "firm_brake": 0, "brush_brake": 0, "light_brake": 0, "no_brake": 0}
        for idx, turn in enumerate(turn_profiles or [], start=1):
            if not isinstance(turn, dict):
                continue
            name = str(turn.get("name") or f"Turn {idx}")
            turn_index = cls._extract_index(name, fallback=str(idx))
            gear = cls._first_int(turn, ["recommended_gear", "gear_min", "gear", "target_gear"])
            min_speed = cls._first_float(turn, ["min_speed_mph", "baseline_min_speed", "min_speed", "apex_speed"], digits=1)
            entry_speed = cls._first_float(turn, ["entry_speed_mph", "baseline_entry_speed", "entry_speed"], digits=1)
            exit_speed = cls._first_float(turn, ["exit_speed_mph", "baseline_exit_speed", "exit_speed"], digits=1)
            brake_peak = cls._first_float(turn, ["peak_brake_pct", "brake_peak_pct", "max_brake_pct", "baseline_max_brake_pct", "brake_peak_val", "brake_peak"], digits=1)
            if brake_peak is None:
                brake_peak = 0.0
            corner_type = str(turn.get("corner_type") or "corner")
            direction = cls._direction_label(turn.get("dir"), name, corner_type)
            start = turn.get("start")
            end = turn.get("end")
            span = cls._dist_pct(cls._normalize_pct(start), cls._normalize_pct(end)) if start is not None and end is not None else None
            bucket = cls._corner_bucket(corner_type, brake_peak, gear=gear, min_speed=min_speed, entry_speed=entry_speed, exit_speed=exit_speed)
            bucket_counts[bucket] = bucket_counts.get(bucket, 0) + 1

            brake_on_phase = cls._first_float(turn, ["brake_on_phase", "baseline_brake_phase"], default=None, digits=3)
            if brake_on_phase is None:
                brake_on_phase = cls._phase_in_turn(start, end, turn.get("brake_start"))
            turn_in_phase = cls._first_float(turn, ["turn_in_phase"], default=None, digits=3)
            if turn_in_phase is None:
                turn_in_phase = cls._phase_in_turn(start, end, turn.get("turn_in"))
            apex_phase = cls._first_float(turn, ["apex_phase"], default=None, digits=3)
            if apex_phase is None:
                apex_phase = cls._phase_in_turn(start, end, turn.get("apex_center", turn.get("apex")))
            throttle_pickup_phase = cls._first_float(turn, ["throttle_pickup_phase", "baseline_throttle_phase"], default=None, digits=3)
            if throttle_pickup_phase is None:
                throttle_pickup_phase = cls._phase_in_turn(start, end, turn.get("throttle_pickup"))
            full_throttle_phase = cls._first_float(turn, ["full_throttle_phase"], default=None, digits=3)
            if full_throttle_phase is None:
                full_throttle_phase = cls._phase_in_turn(start, end, turn.get("full_throttle", turn.get("track_out_end")))

            shape_label = cls._shape_label(corner_type, bucket, gear, min_speed, direction, brake_peak=brake_peak, span=span, entry_speed=entry_speed, exit_speed=exit_speed)
            brake_label = cls._brake_label(bucket, brake_peak)
            throttle_label = cls._throttle_label(throttle_pickup_phase, full_throttle_phase)

            guide_summary = cls._guide_summary(
                name=name,
                shape_label=shape_label,
                brake_label=brake_label,
                gear=gear,
                min_speed=min_speed,
                brake_peak=brake_peak,
                brake_phase=cls._phase_pct_text(brake_on_phase),
                apex_phase=cls._phase_pct_text(apex_phase),
                throttle_label=throttle_label,
            )

            start_pct = cls._normalize_pct(start)
            end_pct = cls._normalize_pct(end)
            apex_pct = cls._normalize_pct(turn.get("apex_center", turn.get("apex")))
            brake_start_pct = cls._normalize_pct(turn.get("brake_start"))
            turn_in_pct = cls._normalize_pct(turn.get("turn_in"))
            throttle_pickup_pct = cls._normalize_pct(turn.get("throttle_pickup"))

            turns.append({
                "name": name,
                "turn_index": turn_index,
                "turn_order": idx,
                "dir": turn.get("dir"),
                "turn_direction": direction,
                "corner_type": corner_type,
                "corner_bucket": bucket,
                "shape_label": shape_label,
                "brake_label": brake_label,
                "throttle_label": throttle_label,
                "guide_summary": guide_summary,
                "recommended_gear": gear,
                "gear_min": gear,
                "min_speed_mph": min_speed,
                "entry_speed_mph": entry_speed,
                "exit_speed_mph": exit_speed,
                "peak_brake_pct": brake_peak,
                "brake_peak_pct": brake_peak,
                "brake_peak_val": brake_peak,
                "brake_on_phase": brake_on_phase,
                "turn_in_phase": turn_in_phase,
                "apex_phase": apex_phase,
                "throttle_pickup_phase": throttle_pickup_phase,
                "full_throttle_phase": full_throttle_phase,
                "start_pct": start_pct,
                "end_pct": end_pct,
                "apex_pct": apex_pct,
                "brake_start_pct": brake_start_pct,
                "turn_in_pct": turn_in_pct,
                "throttle_pickup_pct": throttle_pickup_pct,
                "confidence": turn.get("profile_confidence") or turn.get("mapping_confidence") or turn.get("confidence") or "Unknown",
            })

        packet = {
            "track_name": track_name or "the track",
            "target_lap_time": target_lap_time or "Unavailable",
            "turn_count": len(turns),
            "bucket_counts": bucket_counts,
            "turns": turns,
            "schema": "track_knowledge.v2.shape_truth",
        }
        return json.dumps(packet, default=str)