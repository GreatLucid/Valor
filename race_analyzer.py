# race_analyzer.py
"""
VALOR RACE ANALYZER
Restores exact legacy parity for corner map validation, sub-zone consistency mapping,
and rigorous deterministic telemetry extraction. No shortcuts.
"""
import pandas as pd
import numpy as np

class RaceAnalyzer:
    def __init__(self):
        self.active_baseline_data = None
        self.active_turn_profiles = []
        self.track_length_m = 5000.0

    def set_context(self, baseline_df, turn_profiles, track_length_m):
        """Loads the current track's baseline data and map into the analyzer."""
        self.active_baseline_data = baseline_df
        self.active_turn_profiles = turn_profiles
        self.track_length_m = track_length_m
        self._enrich_turn_profiles()

    # --- Math & Geometry Helpers ---
    def _normalize_pct(self, val):
        return float(val) % 1.0 if val is not None else 0.0

    def _dist_pct(self, start, end):
        d = end - start
        return d if d >= 0 else d + 1.0

    def _wrap_signed_diff(self, a, b):
        d = a - b
        while d > 0.5: d -= 1.0
        while d < -0.5: d += 1.0
        return d

    def _is_pct_in_span(self, pct, start, end):
        if pct is None: return False
        if end >= start:
            return start <= pct <= end
        return pct >= start or pct <= end

    def _corner_span(self, c):
        return self._dist_pct(c["start"], c["end"])

    def _phase_in_corner(self, lap_pct, start, end):
        span = self._corner_span({"start": start, "end": end})
        if span <= 1e-9: return 0.0
        dist = self._dist_pct(start, lap_pct)
        return max(0.0, min(1.0, dist / span))

    def _median_or_none(self, arr):
        return float(np.median(arr)) if arr is not None and len(arr) > 0 else None

    def _turn_reference_pct(self, turn):
        if turn.get("apex_center") is not None: return float(turn["apex_center"])
        if turn.get("apex") is not None: return float(turn["apex"])
        start, end = float(turn["start"]), float(turn["end"])
        if end >= start: return (start + end) / 2.0
        mid = start + ((1.0 - start) + end) / 2.0
        return mid if mid < 1.0 else mid - 1.0

    def describe_incident_location(self, lap_pct):
        try:
            if not self.active_turn_profiles: return "on track"
            containing_turn, best_turn = None, None
            best_abs_diff, best_signed_diff = None, 0.0
            
            for turn in self.active_turn_profiles:
                if self._is_pct_in_span(lap_pct, float(turn.get("start", 0.0)), float(turn.get("end", 0.0))):
                    containing_turn = turn
                    break
            if containing_turn: return f"at {containing_turn['name']}"
            
            for turn in self.active_turn_profiles:
                ref_pct = self._turn_reference_pct(turn)
                signed_diff = self._wrap_signed_diff(lap_pct, ref_pct)
                abs_diff = abs(signed_diff)
                if best_abs_diff is None or abs_diff < best_abs_diff:
                    best_abs_diff, best_signed_diff, best_turn = abs_diff, signed_diff, turn
                    
            if not best_turn: return "on track"
            if best_abs_diff is not None and best_abs_diff <= 0.01: return f"at {best_turn['name']}"
            return f"before {best_turn['name']}" if best_signed_diff < 0 else f"after {best_turn['name']}"
        except Exception:
            return "on track"

    def _safe_calc_loss(self, user_val, base_val):
        if user_val is None or base_val is None: return 0.0
        return max(0.0, user_val - base_val)

    def _describe_brake_timing(self, base_profile, user_profile):
        base_peak = float(base_profile.get("max_brake_pct") or 0.0)
        user_peak = float(user_profile.get("max_brake_pct") or 0.0)
        base_phase = base_profile.get("brake_on_phase")
        user_phase = user_profile.get("brake_on_phase")
        low_brake_corner = bool(
            base_profile.get("low_brake_corner")
            or user_profile.get("low_brake_corner")
            or ((base_peak <= 12.0) and (user_peak <= 18.0))
        )

        if low_brake_corner and base_phase is None and user_phase is None:
            return "right", "Brake timing is right here. This is basically a no-brake or brush-brake corner."
        if base_phase is None and user_phase is None:
            return "right", "Brake timing is right."
        if base_phase is None:
            if user_peak > max(18.0, base_peak + 6.0):
                return "late", "Brake timing is late. You are adding brake where baseline is basically free rolling."
            return "right", "Brake timing is right."
        if user_phase is None:
            if low_brake_corner:
                return "right", "Brake timing is right here. This is basically a no-brake or brush-brake corner."
            return "late", "Brake timing is late. Baseline is on the brake before you are."

        gap = float(base_phase) - float(user_phase)
        if gap > 0.04:
            return "early", "Brake timing is early."
        if gap < -0.04:
            return "late", "Brake timing is late."
        return "right", "Brake timing is right."

    # --- Data Extraction & Subzone Enrichment ---
    def _extract_turn_segment(self, df, start_pct, end_pct):
        if end_pct >= start_pct:
            seg = df[(df["lap_dist_pct"] >= start_pct) & (df["lap_dist_pct"] <= end_pct)].copy()
            return seg.sort_values("lap_dist_pct")
        seg = df[(df["lap_dist_pct"] >= start_pct) | (df["lap_dist_pct"] <= end_pct)].copy()
        if seg.empty: return seg
        seg["_sort_key"] = seg["lap_dist_pct"].apply(lambda x: x if x >= start_pct else x + 1.0)
        return seg.sort_values("_sort_key")

    def _segment_time_seconds(self, seg):
        if seg.empty or len(seg) < 2: return None
        ordered = seg.sort_values("_sort_key" if "_sort_key" in seg.columns else "lap_dist_pct").copy()
        
        if "session_time" in ordered.columns:
            t_start, t_end = ordered["session_time"].iloc[0], ordered["session_time"].iloc[-1]
            t_diff = float(t_end - t_start)
            # If wrapped across start/finish line on a single lap dataframe, session_time diff becomes negative
            # Safely fall back to speed integral if this happens
            if 0.1 < t_diff < 120.0: return t_diff

        dist_vals = ordered["_sort_key"].to_numpy(dtype=float) if "_sort_key" in ordered.columns else ordered["lap_dist_pct"].to_numpy(dtype=float)
        speed_mps = ordered["speed"].to_numpy(dtype=float) * 0.44704
        if len(dist_vals) < 2 or len(speed_mps) < 2: return None
        
        total_time = 0.0
        for i in range(len(dist_vals) - 1):
            delta_pct = dist_vals[i + 1] - dist_vals[i]
            if delta_pct <= 0: continue
            delta_dist_m = delta_pct * self.track_length_m
            avg_speed = max(0.5, (speed_mps[i] + speed_mps[i + 1]) / 2.0)
            total_time += delta_dist_m / avg_speed
        return total_time if total_time > 0 else None

    def _check_telemetry_completeness(self, seg):
        severe = [c for c in ['speed', 'brake', 'throttle'] if c not in seg.columns or seg[c].isnull().all()]
        useful = [c for c in ['steering', 'rpm', 'gear', 'yaw_rate'] if c not in seg.columns or seg[c].isnull().all()]
        return severe, useful

    def _validate_and_repair_turn(self, turn):
        notes, repair_reason = [], []
        turn['turn_map_valid'] = True
        
        start, end = self._normalize_pct(turn.get('start', 0.0)), self._normalize_pct(turn.get('end', 0.0))
        turn['start'], turn['end'] = start, end
        
        span = self._dist_pct(start, end)
        if span < 0.002:
            turn['turn_map_valid'], turn['mapping_confidence'] = False, 'low'
            notes.append("turn span too small")
            repair_reason.append("span_too_small")
            turn['zone_repair_reason'], turn['validation_notes'] = ", ".join(repair_reason), ", ".join(notes)
            return

        apex = turn.get('apex_center', turn.get('apex'))
        if apex is None or not self._is_pct_in_span(apex, start, end):
            apex = self._normalize_pct(start + span / 2.0)
            repair_reason.append("apex_recalculated"); notes.append("apex repaired")
        turn['apex_center'] = turn['apex'] = apex

        def safe_landmark(key, default_pct, error_label):
            val = turn.get(key)
            if val is None or not self._is_pct_in_span(val, start, end):
                if val is not None: repair_reason.append(f"invalid_{key}"); notes.append(error_label)
                return default_pct
            return val

        bs = safe_landmark('brake_start', start, "brake start out of span")
        ti = safe_landmark('turn_in', self._normalize_pct(start + self._dist_pct(start, apex)*0.4), "turn in repaired")
        tp = safe_landmark('throttle_pickup', apex, "throttle pickup repaired")
        toe = safe_landmark('track_out_end', end, "track out end out of span")

        d_bs, d_apex, d_tp, d_toe = self._dist_pct(start, bs), self._dist_pct(start, apex), self._dist_pct(start, tp), self._dist_pct(start, toe)

        if d_bs > d_apex: bs, d_bs = start, 0.0; repair_reason.append("bs_ordered"); notes.append("brake start repaired")
        if d_tp < d_apex: tp, d_tp = apex, d_apex; repair_reason.append("tp_ordered"); notes.append("throttle pickup repaired")
        if d_toe < d_tp: toe, d_toe = end, span; repair_reason.append("toe_ordered"); notes.append("track out end repaired")

        turn['brake_start'], turn['turn_in'], turn['throttle_pickup'], turn['track_out_end'] = bs, ti, tp, toe
        
        es = safe_landmark('entry_start', bs, "entry start repaired")
        ee = safe_landmark('entry_end', apex, "entry end repaired")
        ms = safe_landmark('mid_start', self._normalize_pct(apex - self._dist_pct(es, apex)*0.2), "mid start repaired")
        me = safe_landmark('mid_end', tp, "mid end repaired")
        xs = safe_landmark('exit_start', me, "exit start repaired")
        xe = safe_landmark('exit_end', toe, "exit end repaired")

        d_es, d_ee, d_ms, d_me, d_xs, d_xe = self._dist_pct(start, es), self._dist_pct(start, ee), self._dist_pct(start, ms), self._dist_pct(start, me), self._dist_pct(start, xs), self._dist_pct(start, xe)

        if d_es > d_ee: es, d_es = start, 0.0; repair_reason.append("zone_order_es"); notes.append("sub-zone overlap repaired")
        if d_ms > d_ee: ms, d_ms = ee, d_ee; repair_reason.append("zone_order_ms"); notes.append("sub-zone overlap repaired")
        
        min_width = 0.001
        if d_me < d_ms + min_width: 
            d_me = min(span, d_ms + min_width)
            me = self._normalize_pct(start + d_me)
            repair_reason.append("zone_order_me"); notes.append("sub-zone overlap repaired")
            
        if d_xs < d_me: xs, d_xs = me, d_me; repair_reason.append("zone_order_xs"); notes.append("sub-zone overlap repaired")
        if d_xe < d_xs + min_width: 
            d_xe = min(span, d_xs + min_width)
            xe = self._normalize_pct(start + d_xe)
            repair_reason.append("zone_order_xe"); notes.append("exit zone expanded")
            
        if d_xe > span: xe = end; repair_reason.append("xe_clipped"); notes.append("exit zone expanded")

        turn['entry_start'], turn['entry_end'], turn['mid_start'], turn['mid_end'], turn['exit_start'], turn['exit_end'] = es, ee, ms, me, xs, xe

        turn['zone_repair_reason'] = ", ".join(list(dict.fromkeys(repair_reason))) if repair_reason else "clean"
        if not repair_reason and 'mapping_confidence' not in turn: turn['mapping_confidence'] = 'high'
        elif len(repair_reason) > 3: turn['mapping_confidence'] = 'low'
        elif repair_reason: turn['mapping_confidence'] = 'medium'
        turn['validation_notes'] = ", ".join(list(dict.fromkeys(notes))) if notes else "ok"

    def _enrich_turn_profiles(self):
        if self.active_baseline_data is None or not self.active_turn_profiles: return
        df = self.active_baseline_data
        for t in self.active_turn_profiles:
            try:
                seg = self._extract_turn_segment(df, t['start'], t['end'])
                if seg.empty or len(seg) < 5:
                    t['mapping_confidence'], t['zone_repair_reason'] = 'low', 'no_baseline_data'
                    self._validate_and_repair_turn(t)
                    continue
                
                dist, speed = seg['lap_dist_pct'].values, seg['speed'].values
                brake = seg['brake'].values if 'brake' in seg.columns else np.zeros(len(seg))
                throttle = seg['throttle'].values if 'throttle' in seg.columns else np.zeros(len(seg))
                
                min_idx = int(np.argmin(speed))
                t['apex_center'] = self._normalize_pct(dist[min_idx])
                
                brake_idxs = np.where(brake > 5)[0]
                pre_apex_brake = [i for i in brake_idxs if i <= min_idx]
                t['brake_start'] = self._normalize_pct(dist[pre_apex_brake[0]]) if len(pre_apex_brake) else self._normalize_pct(t['start'])
                
                t['turn_in'] = self._normalize_pct(t['brake_start'] + (self._dist_pct(t['brake_start'], t['apex_center']) * 0.4))
                
                post_apex_thr = [i for i in np.where(throttle > 5)[0] if i >= min_idx]
                t['throttle_pickup'] = self._normalize_pct(dist[post_apex_thr[0]]) if len(post_apex_thr) else self._normalize_pct(t['apex_center'])
                
                post_apex_f_thr = [i for i in np.where(throttle > 90)[0] if i >= min_idx]
                if len(post_apex_f_thr): t['full_throttle'] = self._normalize_pct(dist[post_apex_f_thr[0]])
                
                t['track_out_end'] = self._normalize_pct(t['end'])

                base_prof = self._build_user_turn_profile(seg, t)
                if base_prof:
                    for k, v in base_prof.items():
                        if v is not None: t[k] = v

            except Exception:
                t['mapping_confidence'], t['zone_repair_reason'] = 'low', 'enrich_failed'
            finally:
                self._validate_and_repair_turn(t)

    # --- Profile Building & State Eval ---
    def _build_user_turn_profile(self, seg, turn):
        if seg.empty or len(seg) < 8:
            return None

        lap = seg["lap_dist_pct"].to_numpy(dtype=float)
        speed = seg["speed"].to_numpy(dtype=float)
        brake = seg["brake"].to_numpy(dtype=float) if "brake" in seg.columns else np.zeros(len(seg))
        throttle = seg["throttle"].to_numpy(dtype=float) if "throttle" in seg.columns else np.zeros(len(seg))
        steering = np.abs(seg["steering"].to_numpy(dtype=float)) if "steering" in seg.columns else np.zeros(len(seg))
        yaw_rate = np.abs(seg["yaw_rate"].to_numpy(dtype=float)) if "yaw_rate" in seg.columns else np.zeros(len(seg))
        gear = seg["gear"].to_numpy(dtype=float) if "gear" in seg.columns else None
        rpm = seg["rpm"].to_numpy(dtype=float) if "rpm" in seg.columns else None

        min_idx = int(np.argmin(speed))
        brake_idxs = np.where(brake > 5)[0]
        after_apex_thr = [i for i in np.where(throttle > 10)[0] if i >= min_idx]
        after_apex_full = [i for i in np.where(throttle > 90)[0] if i >= min_idx]

        def phase_at_idx(idx):
            return self._phase_in_corner(float(lap[idx]), turn["start"], turn["end"])

        gear_min_val = None
        if gear is not None and len(gear) > 0:
            window_start, window_end = max(0, min_idx - 3), min(len(gear), min_idx + 4)
            apex_window_gears = [g for g in gear[window_start:window_end] if g > 0]
            gear_min_val = int(round(np.median(apex_window_gears))) if apex_window_gears else int(round(np.median([g for g in gear if g > 0] or [0])))

        brake_max = float(brake.max()) if len(brake) else 0.0
        brake_avg = float(brake.mean()) if len(brake) else 0.0

        trail_state, brake_rel_state = "not enough trail brake", "early"
        if len(brake_idxs) > 0 and brake_max > 5.0:
            brake_at_apex = brake[min_idx] if min_idx < len(brake) else 0.0
            peak_idx, rel_idx = int(np.argmax(brake)), brake_idxs[-1]
            dist_rel_to_apex = min_idx - rel_idx

            if brake_at_apex > 15.0:
                trail_state, brake_rel_state = "holding the brake too long", "late"
            elif dist_rel_to_apex > max(2, int(len(lap) * 0.15)):
                trail_state, brake_rel_state = "not enough trail brake", "early"
            elif brake_max > 10.0 and brake_at_apex < 2.0 and dist_rel_to_apex > max(1, int(len(lap) * 0.08)):
                trail_state, brake_rel_state = "releasing the brake too early", "early"
            elif peak_idx >= min_idx - max(1, int(len(lap) * 0.05)):
                trail_state, brake_rel_state = "holding the brake too long", "late"
            else:
                trail_state, brake_rel_state = "trailing correctly", "good"

        lift_threshold = max(5.0, min(95.0, float(np.percentile(throttle, 90)) - 2.0)) if len(throttle) else 5.0
        pre_min = throttle[: min_idx + 1] if len(throttle) else np.array([])
        lift_start_idx = None
        if len(pre_min) > 0:
            below = np.where(pre_min < lift_threshold)[0]
            if len(below):
                lift_start_idx = int(below[0])
            else:
                lift_start_idx = int(np.argmin(pre_min))
        throttle_pickup_idx = after_apex_thr[0] if len(after_apex_thr) else min_idx
        full_throttle_idx = after_apex_full[0] if len(after_apex_full) else None

        min_throttle = float(np.min(throttle)) if len(throttle) else 0.0
        apex_window_start = max(0, min_idx - 2)
        apex_window_end = min(len(throttle), min_idx + 3)
        throttle_mid_slice = throttle[apex_window_start:apex_window_end] if len(throttle) else np.array([])
        steer_mid_slice = steering[apex_window_start:apex_window_end] if len(steering) else np.array([])

        low_brake_corner = brake_max <= 12.0
        off_throttle_span = None
        if lift_start_idx is not None and throttle_pickup_idx is not None:
            off_throttle_span = max(0.0, phase_at_idx(throttle_pickup_idx) - phase_at_idx(lift_start_idx))

        return {
            "entry_speed": float(speed[0]),
            "min_speed": float(speed[min_idx]),
            "exit_speed": float(speed[-1]),
            "brake_on_phase": phase_at_idx(brake_idxs[0]) if len(brake_idxs) else None,
            "brake_release_phase": phase_at_idx(brake_idxs[-1]) if len(brake_idxs) else None,
            "throttle_pickup_phase": phase_at_idx(throttle_pickup_idx) if throttle_pickup_idx is not None else None,
            "full_throttle_phase": phase_at_idx(full_throttle_idx) if full_throttle_idx is not None else None,
            "steer_peak": float(steering.max()) if len(steering) else 0.0,
            "yaw_rate_peak": float(yaw_rate.max()) if len(yaw_rate) else 0.0,
            "gear_min": gear_min_val,
            "rpm_peak": float(np.max(rpm)) if rpm is not None and len(rpm) else None,
            "rpm_mid": float(rpm[min_idx]) if rpm is not None and len(rpm) > min_idx else None,
            "rpm_avg": self._median_or_none(rpm),
            "max_brake_pct": brake_max,
            "avg_brake_pct": brake_avg,
            "trail_brake_state": trail_state,
            "brake_release_state": brake_rel_state,
            "min_throttle_pct": min_throttle,
            "throttle_at_min_speed_pct": float(throttle[min_idx]) if len(throttle) > min_idx else None,
            "avg_mid_throttle_pct": float(np.mean(throttle_mid_slice)) if len(throttle_mid_slice) else None,
            "lift_start_phase": phase_at_idx(lift_start_idx) if lift_start_idx is not None else None,
            "lift_min_phase": phase_at_idx(int(np.argmin(throttle))) if len(throttle) else None,
            "off_throttle_span_phase": off_throttle_span,
            "steer_at_min_speed": float(steering[min_idx]) if len(steering) > min_idx else None,
            "avg_mid_steer": float(np.mean(steer_mid_slice)) if len(steer_mid_slice) else None,
            "low_brake_corner": low_brake_corner,
        }

    def _rpm_state_vs_baseline(self, user_rpm, base_rpm):
        if user_rpm is None or base_rpm is None: return "unknown"
        if user_rpm > base_rpm + 400: return "high"
        if user_rpm < base_rpm - 400: return "low"
        return "on target"

    def _steering_state_vs_baseline(self, user_steer, base_steer):
        if user_steer is None or base_steer is None: return "unknown"
        if user_steer > base_steer * 1.10: return "too much"
        if user_steer < base_steer * 0.90: return "too little"
        return "about right"

    # --- Coaching Diagnosis ---
    def _stage_label(self, key):
        return {
            "hard_braking": "hard braking",
            "early_entry": "early entry",
            "late_entry": "late entry",
            "early_exit": "early exit",
            "late_exit": "late exit",
        }.get(key, key.replace("_", " "))

    def _estimate_stage_scores(self, base, user, entry_loss=0.0, mid_loss=0.0, exit_loss=0.0):
        brake_on_gap = max(0.0, (base.get("brake_on_phase") or 0) - (user.get("brake_on_phase") or 0))
        late_brake_release_gap = max(0.0, (user.get("brake_release_phase") or 0) - (base.get("brake_release_phase") or 0))
        early_brake_release_gap = max(0.0, (base.get("brake_release_phase") or 0) - (user.get("brake_release_phase") or 0))
        throttle_gap = max(0.0, (user.get("throttle_pickup_phase") or 0) - (base.get("throttle_pickup_phase") or 0))
        full_throttle_gap = max(0.0, (user.get("full_throttle_phase") or 0) - (base.get("full_throttle_phase") or 0))
        min_speed_gap = max(0.0, (base.get("min_speed") or 0) - (user.get("min_speed") or 0))
        exit_speed_gap = max(0.0, (base.get("exit_speed") or 0) - (user.get("exit_speed") or 0))
        steer_over_gap = max(0.0, (user.get("steer_peak") or 0) - ((base.get("steer_peak") or 0) * 1.08))
        yaw_gap = max(0.0, (base.get("yaw_rate_peak") or 0) - (user.get("yaw_rate_peak") or 0))
        max_brake_gap = max(0.0, (base.get("max_brake_pct") or 0) - (user.get("max_brake_pct") or 0))

        trail_state = (user.get("trail_brake_state") or "unknown").lower()
        trail_missing = 1.0 if ("not enough" in trail_state or "releasing the brake too early" in trail_state) else 0.0
        trail_too_long = 1.0 if ("holding the brake too long" in trail_state or "too much" in trail_state) else 0.0
        trail_good = 1.0 if "correct" in trail_state else 0.0

        low_brake_corner = bool(base.get("low_brake_corner") or user.get("low_brake_corner") or ((base.get("max_brake_pct") or 0.0) <= 12.0 and (user.get("max_brake_pct") or 0.0) <= 18.0))
        lift_early_gap = max(0.0, (base.get("lift_start_phase") or 0) - (user.get("lift_start_phase") or 0))
        lift_depth_gap = max(0.0, (base.get("min_throttle_pct") or 0) - (user.get("min_throttle_pct") or 0))
        off_throttle_gap = max(0.0, (user.get("off_throttle_span_phase") or 0) - (base.get("off_throttle_span_phase") or 0))
        steer_for_speed_gap = max(0.0, (user.get("avg_mid_steer") or 0) - ((base.get("avg_mid_steer") or 0) * 1.08))

        if low_brake_corner:
            scores = {
                "hard_braking": (entry_loss * 0.15) + (0.005 * max_brake_gap),
                "early_entry": (entry_loss * 0.95) + (lift_early_gap * 1.15) + (lift_depth_gap * 0.010) + (steer_for_speed_gap * 0.10),
                "late_entry": (mid_loss * 1.10) + (min_speed_gap * 0.032) + (yaw_gap * 0.22) + (steer_for_speed_gap * 0.16) + (off_throttle_gap * 0.30),
                "early_exit": (exit_loss * 0.76) + (off_throttle_gap * 1.00) + (throttle_gap * 0.92) + (steer_for_speed_gap * 0.08),
                "late_exit": (exit_loss * 0.60) + (full_throttle_gap * 0.95) + (exit_speed_gap * 0.028),
            }
            return {k: round(max(0.0, v), 4) for k, v in scores.items()}

        scores = {
            "hard_braking": ((entry_loss * 0.90) + (brake_on_gap * 0.95) + (max_brake_gap * 0.010) + (0.04 * trail_too_long)),
            "early_entry": ((entry_loss * 1.05) + (early_brake_release_gap * 0.80) + (late_brake_release_gap * 0.35) + (yaw_gap * 0.18) + (steer_over_gap * 0.06) + (0.10 * trail_missing) - (0.03 * trail_good)),
            "late_entry": ((mid_loss * 1.10) + (yaw_gap * 0.28) + (min_speed_gap * 0.030) + (steer_over_gap * 0.08) + (0.07 * trail_too_long) + (0.05 * trail_missing)),
            "early_exit": ((exit_loss * 0.72) + (throttle_gap * 0.95) + (steer_over_gap * 0.05) + (0.05 * trail_too_long)),
            "late_exit": ((exit_loss * 0.58) + (full_throttle_gap * 0.95) + (exit_speed_gap * 0.025)),
        }
        return {k: round(max(0.0, v), 4) for k, v in scores.items()}

    def _choose_root_stage(self, scores):
        visible = max(scores, key=lambda k: scores[k]) if scores else "late_entry"
        root = visible

        hb = scores.get("hard_braking", 0.0)
        ee = scores.get("early_entry", 0.0)
        le = scores.get("late_entry", 0.0)
        ex1 = scores.get("early_exit", 0.0)
        ex2 = scores.get("late_exit", 0.0)
        vis = scores.get(visible, 0.0)

        if visible == "late_exit":
            if ex1 >= vis * 0.72 and ex1 > 0.05:
                root = "early_exit"
            elif le >= vis * 0.62 and le > 0.05:
                root = "late_entry"
            elif ee >= vis * 0.55 and ee > 0.05:
                root = "early_entry"
        elif visible == "early_exit":
            if le >= vis * 0.72 and le > 0.05:
                root = "late_entry"
            elif ee >= vis * 0.60 and ee > 0.05:
                root = "early_entry"
        elif visible == "late_entry":
            if ee >= vis * 0.78 and ee > 0.05:
                root = "early_entry"
            elif hb >= vis * 0.68 and hb > 0.05:
                root = "hard_braking"
        elif visible == "early_entry":
            if hb >= vis * 0.78 and hb > 0.05:
                root = "hard_braking"

        return visible, root

    def _build_turn_synthesis(self, result):
        visible = self._stage_label(result.get("visible_loss_stage", "late_entry"))
        root = self._stage_label(result.get("root_cause_stage", result.get("visible_loss_stage", "late_entry")))
        primary = result.get("primary_issue") or ""
        if primary == "lift_too_early":
            return "The lift starts too soon, so you arrive at the middle already down on speed."
        if primary == "lift_too_much":
            return "You are taking too much throttle out of it and giving away minimum speed."
        if primary == "off_throttle_too_long":
            return "You stay out of the throttle too long, so the exit never really starts on time."
        if primary == "too_much_wheel_for_speed":
            return "You are carrying too much steering lock for the speed you have, which drags the whole corner down."
        if visible != root:
            return f"Biggest visible loss is {visible}, but it starts in {root}."
        if root == "hard braking":
            return "Brake phase is setting the rest of the corner off line."
        if root == "early entry":
            return "Entry load and brake or lift timing are shaping the whole corner."
        if root == "late entry":
            return "The car is not finishing rotation in the middle of the corner."
        if root == "early exit":
            return "The first throttle commitment is limiting the exit."
        return "The final power phase is leaving speed on the table."

    def _diagnose_turn_loss(self, base, user, entry_loss=0.0, mid_loss=0.0, exit_loss=0.0):
        scores = self._estimate_stage_scores(base, user, entry_loss, mid_loss, exit_loss)
        visible_stage, root_stage = self._choose_root_stage(scores)

        brake_early = max(0.0, (base.get("brake_on_phase") or 0) - (user.get("brake_on_phase") or 0))
        late_release = max(0.0, (user.get("brake_release_phase") or 0) - (base.get("brake_release_phase") or 0))
        early_release = max(0.0, (base.get("brake_release_phase") or 0) - (user.get("brake_release_phase") or 0))
        throttle_late = max(0.0, (user.get("throttle_pickup_phase") or 0) - (base.get("throttle_pickup_phase") or 0))
        full_thr_late = max(0.0, (user.get("full_throttle_phase") or 0) - (base.get("full_throttle_phase") or 0))
        mid_speed_loss = max(0.0, (base.get("min_speed") or 0) - (user.get("min_speed") or 0))
        steer_over = (user.get("steer_peak") or 0) > ((base.get("steer_peak") or 0) * 1.10)
        yaw_low = (user.get("yaw_rate_peak") or 0) < ((base.get("yaw_rate_peak") or 0) * 0.90)
        trail_state = (user.get("trail_brake_state") or "unknown").lower()

        low_brake_corner = bool(base.get("low_brake_corner") or user.get("low_brake_corner") or ((base.get("max_brake_pct") or 0.0) <= 12.0 and (user.get("max_brake_pct") or 0.0) <= 18.0))
        lift_early = max(0.0, (base.get("lift_start_phase") or 0) - (user.get("lift_start_phase") or 0))
        lift_too_much = max(0.0, (base.get("min_throttle_pct") or 0) - (user.get("min_throttle_pct") or 0))
        off_throttle_long = max(0.0, (user.get("off_throttle_span_phase") or 0) - (base.get("off_throttle_span_phase") or 0))
        steer_for_speed_over = (user.get("avg_mid_steer") or 0) > ((base.get("avg_mid_steer") or 0) * 1.08 if (base.get("avg_mid_steer") or 0) > 0 else (user.get("avg_mid_steer") or 0) + 999)

        primary = "general_time_loss"
        technique_exact = "match baseline timing"

        if low_brake_corner:
            if root_stage == "early_entry":
                if lift_early > 0.03:
                    primary = "lift_too_early"
                    technique_exact = "delay the lift and carry it deeper before rotation"
                elif lift_too_much > 6.0:
                    primary = "lift_too_much"
                    technique_exact = "carry more maintenance throttle and do not take so much speed out"
                elif steer_for_speed_over:
                    primary = "too_much_wheel_for_speed"
                    technique_exact = "use less wheel for the speed you are carrying on entry"
                else:
                    primary = "unstable_entry"
                    technique_exact = "arrive calmer and keep the platform settled into entry"
            elif root_stage == "late_entry":
                if steer_for_speed_over:
                    primary = "too_much_wheel_for_speed"
                    technique_exact = "free the car up with less steering through the middle"
                elif mid_speed_loss > 1.2:
                    primary = "over_slow_mid"
                    technique_exact = "carry more minimum speed through the middle"
                elif off_throttle_long > 0.04:
                    primary = "off_throttle_too_long"
                    technique_exact = "get back to maintenance throttle sooner through the middle"
                else:
                    primary = "under_rotating"
                    technique_exact = "finish the rotation earlier before asking for power"
            elif root_stage == "early_exit":
                if off_throttle_long > 0.04:
                    primary = "off_throttle_too_long"
                    technique_exact = "stay out of throttle for less time and restart the exit sooner"
                elif throttle_late > 0.03:
                    primary = "throttle_pickup_too_late"
                    technique_exact = "pick the throttle up earlier once the car is pointed"
                else:
                    primary = "weak_exit"
                    technique_exact = "unwind the wheel earlier on exit"
            elif root_stage == "late_exit":
                if full_thr_late > 0.04:
                    primary = "full_throttle_late"
                    technique_exact = "commit to full throttle sooner"
                else:
                    primary = "weak_exit"
                    technique_exact = "finish the exit with less steering lock"
            else:
                primary = "lift_too_much" if lift_too_much > 6.0 else "general_time_loss"
                technique_exact = "carry more speed by making the lift smaller and cleaner"
        else:
            if root_stage == "hard_braking":
                if brake_early > 0.04:
                    primary = "brake_early"
                    technique_exact = "brake deeper into the corner"
                elif late_release > 0.05:
                    primary = "brake_release_late"
                    technique_exact = "release the brake a touch earlier"
                else:
                    primary = "unstable_entry"
                    technique_exact = "make the brake phase cleaner before turn-in"
            elif root_stage == "early_entry":
                if "releasing the brake too early" in trail_state or "not enough trail brake" in trail_state or early_release > 0.05:
                    primary = "trail_brake_missing"
                    technique_exact = "carry the brake deeper into early entry"
                elif steer_over:
                    primary = "too_much_wheel"
                    technique_exact = "use less wheel at turn-in"
                else:
                    primary = "unstable_entry"
                    technique_exact = "arrive calmer and keep front load into entry"
            elif root_stage == "late_entry":
                if "holding the brake too long" in trail_state or late_release > 0.06:
                    primary = "trail_brake_held_too_long"
                    technique_exact = "bleed off the brake sooner through late entry"
                elif yaw_low:
                    primary = "under_rotating"
                    technique_exact = "finish the rotation before power"
                elif mid_speed_loss > 1.5:
                    primary = "over_slow_mid"
                    technique_exact = "carry more minimum speed through the middle"
                elif steer_over:
                    primary = "too_much_wheel"
                    technique_exact = "free the car up with less wheel mid-corner"
                else:
                    primary = "under_rotating"
                    technique_exact = "free the car up earlier in the middle"
            elif root_stage == "early_exit":
                if throttle_late > 0.04:
                    primary = "throttle_late"
                    technique_exact = "pick up throttle earlier once it is pointed"
                elif visible_stage in ["late_exit", "early_exit"] and scores.get("late_entry", 0.0) > scores.get("early_exit", 0.0) * 0.75:
                    primary = "compromised_exit_from_entry"
                    technique_exact = "fix the middle so the exit can open"
                else:
                    primary = "weak_exit"
                    technique_exact = "unwind the wheel earlier on exit"
            elif root_stage == "late_exit":
                if full_thr_late > 0.04:
                    primary = "full_throttle_late"
                    technique_exact = "commit to full throttle sooner"
                else:
                    primary = "weak_exit"
                    technique_exact = "finish the exit with less steering lock"

        visible_label = self._stage_label(visible_stage)
        root_label = self._stage_label(root_stage)
        stage_chain = f"Visible loss is {visible_label}; root cause is {root_label}." if visible_stage != root_stage else f"Biggest issue is {root_label}."
        synthesis = self._build_turn_synthesis({"visible_loss_stage": visible_stage, "root_cause_stage": root_stage, "primary_issue": primary})
        technique_combined = f"{technique_exact.capitalize()}. {stage_chain} {synthesis}".strip()
        return {
            "primary_issue": primary,
            "technique_exact": technique_exact,
            "technique_synthesis": synthesis,
            "technique_combined": technique_combined,
            "technique": technique_exact,
            "visible_loss_stage": visible_stage,
            "root_cause_stage": root_stage,
            "stage_chain_summary": stage_chain,
            "stage_scores": scores,
            "trail_brake_is_primary": primary in {"trail_brake_missing", "trail_brake_held_too_long"},
        }

    def _extract_turn_metrics(self, user_df, turn):
        """Measures a driver's turn performance against the loaded baseline with high strictness."""
        if self.active_baseline_data is None or user_df.empty:
            return None

        user_seg = self._extract_turn_segment(user_df, turn["start"], turn["end"])
        base_seg = self._extract_turn_segment(self.active_baseline_data, turn["start"], turn["end"])
        if len(user_seg) < 8 or len(base_seg) < 8:
            return None

        user_time, base_time = self._segment_time_seconds(user_seg), self._segment_time_seconds(base_seg)
        if user_time is None or base_time is None:
            return None

        actual_time_diff = user_time - base_time
        if actual_time_diff < -0.5 or actual_time_diff > 10.0:
            return None

        timing_conf = telemetry_conf = sample_density_conf = 'high'
        if len(user_seg) < 15 or len(base_seg) < 15:
            sample_density_conf = timing_conf = telemetry_conf = 'low'
        elif len(user_seg) < 30:
            sample_density_conf = 'medium'

        u_sev, u_use = self._check_telemetry_completeness(user_seg)
        b_sev, b_use = self._check_telemetry_completeness(base_seg)
        tel_missing_severe = list(set(u_sev + b_sev))
        tel_missing_useful = list(set(u_use + b_use))

        extra_notes = []
        if turn.get('validation_notes') and turn.get('validation_notes') != 'ok':
            extra_notes.extend([n.strip() for n in turn['validation_notes'].split(',')])

        if tel_missing_severe:
            telemetry_conf = 'low'
            extra_notes.append(f"missing_severe_channels: {'-'.join(tel_missing_severe)}")
        elif tel_missing_useful:
            if telemetry_conf != 'low':
                telemetry_conf = 'medium'
            extra_notes.append(f"missing_useful_channels: {'-'.join(tel_missing_useful)}")

        map_conf = turn.get('mapping_confidence', 'medium')
        zone_integrity_conf = 'high' if turn.get('zone_repair_reason') == 'clean' else ('low' if 'low' in map_conf else 'medium')

        user_profile = self._build_user_turn_profile(user_seg, turn)
        base_profile = self._build_user_turn_profile(base_seg, turn)
        if not user_profile or not base_profile:
            return None

        entry_loss = mid_loss = exit_loss = subzone_consistency_error = 0.0
        subzone_consistency_conf = 'low'
        subzones_usable = True

        if not turn.get('turn_map_valid', True) or timing_conf == 'low' or telemetry_conf == 'low' or zone_integrity_conf == 'low':
            subzones_usable = False

        if turn.get('turn_map_valid', True) and timing_conf != 'low':
            u_ent = self._segment_time_seconds(self._extract_turn_segment(user_df, turn['entry_start'], turn['entry_end']))
            b_ent = self._segment_time_seconds(self._extract_turn_segment(self.active_baseline_data, turn['entry_start'], turn['entry_end']))
            u_mid = self._segment_time_seconds(self._extract_turn_segment(user_df, turn['mid_start'], turn['mid_end']))
            b_mid = self._segment_time_seconds(self._extract_turn_segment(self.active_baseline_data, turn['mid_start'], turn['mid_end']))
            u_ext = self._segment_time_seconds(self._extract_turn_segment(user_df, turn['exit_start'], turn['exit_end']))
            b_ext = self._segment_time_seconds(self._extract_turn_segment(self.active_baseline_data, turn['exit_start'], turn['exit_end']))

            entry_loss = self._safe_calc_loss(u_ent, b_ent)
            mid_loss = self._safe_calc_loss(u_mid, b_mid)
            exit_loss = self._safe_calc_loss(u_ext, b_ext)

            subzone_sum = entry_loss + mid_loss + exit_loss
            raw_time_loss = max(0.0, actual_time_diff)
            subzone_consistency_error = abs(subzone_sum - raw_time_loss)

            if subzone_consistency_error < 0.1:
                subzone_consistency_conf = 'high'
            elif subzone_consistency_error < 0.3:
                subzone_consistency_conf = 'medium'
            else:
                subzone_consistency_conf, subzones_usable = 'low', False
                extra_notes.append('sub-zone timing inconsistent')
                entry_loss = mid_loss = exit_loss = 0.0
        else:
            raw_time_loss = max(0.0, actual_time_diff)
            subzones_usable = False

        confs = [map_conf, timing_conf, telemetry_conf, zone_integrity_conf, sample_density_conf, subzone_consistency_conf]
        overall_conf = 'low' if 'low' in confs else 'medium' if 'medium' in confs else 'high'

        usable_for_coaching, coaching_exclusion_reason = True, 'no_exclusion'
        if not turn.get('turn_map_valid', True):
            usable_for_coaching, coaching_exclusion_reason = False, 'invalid_turn_map'
        elif telemetry_conf == 'low':
            usable_for_coaching, coaching_exclusion_reason = False, 'low_telemetry_confidence'
        elif timing_conf == 'low':
            usable_for_coaching, coaching_exclusion_reason = False, 'low_timing_confidence'
        elif overall_conf == 'low':
            usable_for_coaching, coaching_exclusion_reason = False, 'subzone_unreliable' if not subzones_usable else 'low_overall_confidence'

        diagnosis = self._diagnose_turn_loss(base_profile, user_profile, entry_loss, mid_loss, exit_loss)
        stage_scores = diagnosis.get('stage_scores', {})

        brake_on_gap = max(0.0, (base_profile.get("brake_on_phase") or 0) - (user_profile.get("brake_on_phase") or 0))
        brake_release_gap = max(0.0, (user_profile.get("brake_release_phase") or 0) - (base_profile.get("brake_release_phase") or 0))
        throttle_gap = max(0.0, (user_profile.get("throttle_pickup_phase") or 0) - (base_profile.get("throttle_pickup_phase") or 0))
        full_throttle_gap = max(0.0, (user_profile.get("full_throttle_phase") or 0) - (base_profile.get("full_throttle_phase") or 0))
        min_speed_gap = max(0.0, (base_profile.get("min_speed") or 0) - (user_profile.get("min_speed") or 0))
        exit_speed_gap = max(0.0, (base_profile.get("exit_speed") or 0) - (user_profile.get("exit_speed") or 0))

        conf_multiplier = 1.0 if overall_conf == 'high' else (0.8 if overall_conf == 'medium' else 0.4)
        priority_score = (
            raw_time_loss
            + 0.90 * brake_on_gap
            + 0.70 * brake_release_gap
            + 0.95 * throttle_gap
            + 0.80 * full_throttle_gap
            + 0.040 * min_speed_gap
            + 0.030 * exit_speed_gap
            + 0.45 * stage_scores.get('hard_braking', 0.0)
            + 0.55 * stage_scores.get('early_entry', 0.0)
            + 0.65 * stage_scores.get('late_entry', 0.0)
            + 0.50 * stage_scores.get('early_exit', 0.0)
            + 0.35 * stage_scores.get('late_exit', 0.0)
        ) * conf_multiplier

        steering_state = self._steering_state_vs_baseline(user_profile.get('steer_peak'), base_profile.get('steer_peak'))
        rpm_state = self._rpm_state_vs_baseline(user_profile.get('rpm_mid'), base_profile.get('rpm_mid'))
        brake_timing_state, brake_timing_feedback = self._describe_brake_timing(base_profile, user_profile)
        final_notes = ", ".join(list(dict.fromkeys(extra_notes))) if extra_notes else 'ok'

        return {
            "turn_name": turn["name"],
            "time_loss_seconds": round(raw_time_loss, 3),
            "entry_time_loss_seconds": round(entry_loss, 3),
            "mid_time_loss_seconds": round(mid_loss, 3),
            "exit_time_loss_seconds": round(exit_loss, 3),
            "baseline_turn_time_seconds": round(float(base_time), 3),
            "driver_turn_time_seconds": round(float(user_time), 3),
            "recommended_gear": base_profile.get("gear_min"),
            "driver_gear": user_profile.get("gear_min"),
            "baseline_entry_speed": round(base_profile.get("entry_speed", 0.0), 1),
            "driver_entry_speed": round(user_profile.get("entry_speed", 0.0), 1),
            "baseline_min_speed": round(base_profile.get("min_speed", 0.0), 1),
            "driver_min_speed": round(user_profile.get("min_speed", 0.0), 1),
            "baseline_exit_speed": round(base_profile.get("exit_speed", 0.0), 1),
            "driver_exit_speed": round(user_profile.get("exit_speed", 0.0), 1),
            "baseline_max_brake_pct": round(base_profile.get("max_brake_pct", 0.0), 1),
            "driver_max_brake_pct": round(user_profile.get("max_brake_pct", 0.0), 1),
            "baseline_avg_brake_pct": round(base_profile.get("avg_brake_pct", 0.0), 1),
            "driver_avg_brake_pct": round(user_profile.get("avg_brake_pct", 0.0), 1),
            "baseline_brake_phase": base_profile.get("brake_on_phase"),
            "driver_brake_phase": user_profile.get("brake_on_phase"),
            "baseline_brake_release_phase": base_profile.get("brake_release_phase"),
            "driver_brake_release_phase": user_profile.get("brake_release_phase"),
            "baseline_throttle_phase": base_profile.get("throttle_pickup_phase"),
            "driver_throttle_phase": user_profile.get("throttle_pickup_phase"),
            "baseline_full_throttle_phase": base_profile.get("full_throttle_phase"),
            "driver_full_throttle_phase": user_profile.get("full_throttle_phase"),
            "baseline_steer_peak": round(base_profile.get("steer_peak", 0.0), 3),
            "driver_steer_peak": round(user_profile.get("steer_peak", 0.0), 3),
            "steering_state": steering_state,
            "trail_brake_state": user_profile.get("trail_brake_state", "unknown"),
            "brake_release_state": user_profile.get("brake_release_state", "unknown"),
            "brake_timing_state": brake_timing_state,
            "brake_timing_feedback": brake_timing_feedback,
            "rpm_state": rpm_state,
            "technique": diagnosis["technique_combined"],
            "technique_exact": diagnosis["technique_exact"],
            "technique_synthesis": diagnosis["technique_synthesis"],
            "technique_combined": diagnosis["technique_combined"],
            "visible_loss_stage": diagnosis["visible_loss_stage"],
            "root_cause_stage": diagnosis["root_cause_stage"],
            "stage_chain_summary": diagnosis["stage_chain_summary"],
            "trail_brake_is_primary": diagnosis["trail_brake_is_primary"],
            "hard_braking_score": round(stage_scores.get("hard_braking", 0.0), 4),
            "early_entry_score": round(stage_scores.get("early_entry", 0.0), 4),
            "late_entry_score": round(stage_scores.get("late_entry", 0.0), 4),
            "early_exit_score": round(stage_scores.get("early_exit", 0.0), 4),
            "late_exit_score": round(stage_scores.get("late_exit", 0.0), 4),
            "usable_for_coaching": usable_for_coaching,
            "coaching_exclusion_reason": coaching_exclusion_reason,
            "subzones_usable": subzones_usable,
            "confidence": overall_conf,
            "mapping_confidence": map_conf,
            "timing_confidence": timing_conf,
            "telemetry_confidence": telemetry_conf,
            "zone_integrity_confidence": zone_integrity_conf,
            "sample_density_confidence": sample_density_conf,
            "subzone_consistency_error": round(subzone_consistency_error, 3),
            "subzone_consistency_confidence": subzone_consistency_conf,
            "validation_notes": final_notes,
            "zone_repair_reason": turn.get("zone_repair_reason", "clean"),
            "priority_score": float(priority_score),
            "diagnosis": diagnosis["primary_issue"],
            "baseline": turn,
            "user": user_profile,
            "baseline_profile": base_profile,
            "turn_map_valid": turn.get("turn_map_valid", False),
        }

    def _score_turn_for_coaching(self, turn_result):
        score = turn_result.get('priority_score', 0.0)
        conf = turn_result.get('confidence', 'low')
        if not turn_result.get('usable_for_coaching', False):
            return -5000.0

        if conf == 'low':
            score -= 1000.0
        elif conf == 'medium':
            score -= 10.0

        diag = turn_result.get('diagnosis', '')
        if diag == 'general_time_loss':
            score -= 0.5
        elif diag:
            score += 0.5

        if turn_result.get('turn_map_valid') is False:
            score -= 2000.0
        if turn_result.get('trail_brake_is_primary'):
            score += 0.75
        if turn_result.get('root_cause_stage') in {'early_entry', 'late_entry'}:
            score += 0.25
        return score

    def analyze_all_turns(self, user_df):
        """Scans the entire lap and analyzes every turn against the baseline."""
        if user_df.empty or self.active_baseline_data is None or not self.active_turn_profiles:
            return []
        results = []
        for turn in self.active_turn_profiles:
            metrics = self._extract_turn_metrics(user_df, turn)
            if metrics:
                results.append(metrics)
        return results

    def evaluate_school_progress(self, user_df, school_focus):
        if not school_focus:
            return "No current focus.", False
        try:
            target = school_focus
            metrics = self._extract_turn_metrics(user_df, target['baseline'])
            if not metrics or not metrics.get('usable_for_coaching', False) or metrics.get('confidence') == 'low':
                return "Need another pass.", False

            metric = target['diagnosis']
            if metric in ['brake_early', 'brake_release_late', 'over_slow_mid', 'throttle_late', 'throttle_pickup_too_late', 'full_throttle_late', 'weak_exit', 'compromised_exit_from_entry', 'trail_brake_missing', 'trail_brake_held_too_long', 'lift_too_early', 'lift_too_much', 'off_throttle_too_long', 'too_much_wheel_for_speed'] and not metrics.get('subzones_usable', True):
                return "Comparison was thin that lap.", False

            old_val, base, current = target['user'], target['baseline_profile'], metrics['user']
            time_delta_now = metrics['time_loss_seconds']
            time_delta_old = max(0.0, round(float(target.get('time_loss_seconds', 0.0)), 3))
            diff = round(time_delta_old - time_delta_now, 3)
            delta_line = f" Shaved {diff:.3f}s there." if diff > 0.01 else f" Lost {abs(diff):.3f}s there." if diff < -0.01 else ""

            if metric == 'lift_too_early':
                b_base, b_curr = base.get('lift_start_phase'), current.get('lift_start_phase')
                b_old = old_val.get('lift_start_phase', b_curr)
                if b_curr is None or b_base is None:
                    return 'Comparison was thin that lap.', False
                new_gap, old_gap = b_base - b_curr, b_base - b_old
                if new_gap <= 0.02:
                    return f"Passed {target['turn_name']}. Lift timing matched.{delta_line}", True
                if new_gap < old_gap - 0.01:
                    return f"Improved {target['turn_name']}. Lift is later now.{delta_line}", False
                if abs(new_gap - old_gap) <= 0.01:
                    return f"Maintained {target['turn_name']}. Still lifting a touch early.{delta_line}", False
                return f"Failed {target['turn_name']}. Lift is still starting too early.{delta_line}", False

            if metric == 'lift_too_much':
                b_base, b_curr = base.get('min_throttle_pct'), current.get('min_throttle_pct')
                b_old = old_val.get('min_throttle_pct', b_curr)
                if b_curr is None or b_base is None:
                    return 'Comparison was thin that lap.', False
                new_gap, old_gap = b_base - b_curr, b_base - b_old
                if new_gap <= 3.0:
                    return f"Passed {target['turn_name']}. Lift amount matched.{delta_line}", True
                if new_gap < old_gap - 1.0:
                    return f"Improved {target['turn_name']}. Better throttle carried.{delta_line}", False
                if abs(new_gap - old_gap) <= 1.0:
                    return f"Maintained {target['turn_name']}. Still lifting too much.{delta_line}", False
                return f"Failed {target['turn_name']}. Still taking too much throttle out.{delta_line}", False

            if metric == 'off_throttle_too_long':
                b_base, b_curr = base.get('off_throttle_span_phase'), current.get('off_throttle_span_phase')
                b_old = old_val.get('off_throttle_span_phase', b_curr)
                if b_curr is None or b_base is None:
                    return 'Comparison was thin that lap.', False
                new_gap, old_gap = b_curr - b_base, b_old - b_base
                if new_gap <= 0.02:
                    return f"Passed {target['turn_name']}. Off-throttle time matched.{delta_line}", True
                if new_gap < old_gap - 0.01:
                    return f"Improved {target['turn_name']}. Back to throttle sooner.{delta_line}", False
                if abs(new_gap - old_gap) <= 0.01:
                    return f"Maintained {target['turn_name']}. Still out of throttle too long.{delta_line}", False
                return f"Failed {target['turn_name']}. Still waiting too long to restart the exit.{delta_line}", False

            if metric == 'too_much_wheel_for_speed':
                b_base, b_curr = base.get('avg_mid_steer'), current.get('avg_mid_steer')
                b_old = old_val.get('avg_mid_steer', b_curr)
                if b_curr is None or b_base is None or b_base <= 0:
                    return 'Comparison was thin that lap.', False
                new_gap, old_gap = b_curr - b_base, b_old - b_base
                if new_gap <= 0.03:
                    return f"Passed {target['turn_name']}. Steering load matched.{delta_line}", True
                if new_gap < old_gap - 0.01:
                    return f"Improved {target['turn_name']}. Less wheel for the speed.{delta_line}", False
                if abs(new_gap - old_gap) <= 0.01:
                    return f"Maintained {target['turn_name']}. Still a touch too much steering.{delta_line}", False
                return f"Failed {target['turn_name']}. Steering load is still too high.{delta_line}", False

            if metric in ['brake_early']:
                b_base, b_curr, b_old = base.get('brake_on_phase'), current.get('brake_on_phase', base.get('brake_on_phase')), old_val.get('brake_on_phase', base.get('brake_on_phase'))
                if b_base is not None and b_curr is not None and b_old is not None:
                    new_gap, old_gap = b_base - b_curr, b_base - b_old
                    if new_gap <= 0.02:
                        return f"Passed {target['turn_name']}. Brake point matched.{delta_line}", True
                    if new_gap < old_gap - 0.01:
                        return f"Improved {target['turn_name']}. Braked deeper.{delta_line}", False
                    if abs(new_gap - old_gap) <= 0.01:
                        return f"Maintained {target['turn_name']}. Still early on brake.{delta_line}", False
                    return f"Failed {target['turn_name']}. Still braking early.{delta_line}", False

            if metric == 'brake_release_late':
                b_rel_base, b_rel_curr = base.get('brake_release_phase'), current.get('brake_release_phase')
                b_rel_old = old_val.get('brake_release_phase', b_rel_curr)
                if b_rel_curr is None or b_rel_base is None:
                    return 'Comparison was thin that lap.', False
                new_gap, old_gap = b_rel_curr - b_rel_base, b_rel_old - b_rel_base
                if new_gap <= 0.03:
                    return f"Passed {target['turn_name']}. Brake release matched.{delta_line}", True
                if new_gap < old_gap - 0.01:
                    return f"Improved {target['turn_name']}. Earlier release.{delta_line}", False
                if abs(new_gap - old_gap) <= 0.01:
                    return f"Maintained {target['turn_name']}. Still holding brake.{delta_line}", False
                return f"Failed {target['turn_name']}. Brake release late.{delta_line}", False

            if metric == 'trail_brake_missing':
                b_base, b_curr = base.get('brake_release_phase'), current.get('brake_release_phase')
                b_old = old_val.get('brake_release_phase', b_curr)
                if b_curr is None or b_base is None:
                    return 'Comparison was thin that lap.', False
                new_gap, old_gap = b_base - b_curr, b_base - b_old
                if new_gap <= 0.02:
                    return f"Passed {target['turn_name']}. Brake carry matched.{delta_line}", True
                if new_gap < old_gap - 0.01:
                    return f"Improved {target['turn_name']}. Better brake carry.{delta_line}", False
                if abs(new_gap - old_gap) <= 0.01:
                    return f"Maintained {target['turn_name']}. Still releasing brake too early.{delta_line}", False
                return f"Failed {target['turn_name']}. Brake release still too early.{delta_line}", False

            if metric == 'trail_brake_held_too_long':
                b_rel_base, b_rel_curr = base.get('brake_release_phase'), current.get('brake_release_phase')
                b_rel_old = old_val.get('brake_release_phase', b_rel_curr)
                if b_rel_curr is None or b_rel_base is None:
                    return 'Comparison was thin that lap.', False
                new_gap, old_gap = b_rel_curr - b_rel_base, b_rel_old - b_rel_base
                if new_gap <= 0.02:
                    return f"Passed {target['turn_name']}. Late-entry brake release matched.{delta_line}", True
                if new_gap < old_gap - 0.01:
                    return f"Improved {target['turn_name']}. Coming off brake sooner.{delta_line}", False
                if abs(new_gap - old_gap) <= 0.01:
                    return f"Maintained {target['turn_name']}. Still holding brake too long.{delta_line}", False
                return f"Failed {target['turn_name']}. Still hanging on to the brake.{delta_line}", False

            if metric in ['over_slow_mid', 'under_rotating']:
                new_gap, old_gap = base['min_speed'] - current['min_speed'], base['min_speed'] - old_val['min_speed']
                if new_gap <= 1.2:
                    return f"Passed {target['turn_name']}. Middle speed matched.{delta_line}", True
                if new_gap < old_gap - 0.5:
                    return f"Improved {target['turn_name']}. Better minimum speed.{delta_line}", False
                if abs(new_gap - old_gap) <= 0.5:
                    return f"Maintained {target['turn_name']}. Still giving away the middle.{delta_line}", False
                return f"Failed {target['turn_name']}. Middle still too slow.{delta_line}", False

            if metric in ['throttle_late', 'throttle_pickup_too_late']:
                t_base, t_curr = base.get('throttle_pickup_phase'), current.get('throttle_pickup_phase')
                t_old = old_val.get('throttle_pickup_phase', t_curr)
                if t_curr is None or t_base is None:
                    return 'Comparison was thin that lap.', False
                new_gap, old_gap = t_curr - t_base, t_old - t_base
                if new_gap <= 0.02:
                    return f"Passed {target['turn_name']}. Throttle matched.{delta_line}", True
                if new_gap < old_gap - 0.01:
                    return f"Improved {target['turn_name']}. Earlier throttle.{delta_line}", False
                if abs(new_gap - old_gap) <= 0.01:
                    return f"Maintained {target['turn_name']}. Need earlier throttle.{delta_line}", False
                return f"Failed {target['turn_name']}. Throttle still late.{delta_line}", False

            if metric == 'full_throttle_late':
                ft_base, ft_curr = base.get('full_throttle_phase'), current.get('full_throttle_phase')
                ft_old = old_val.get('full_throttle_phase', ft_curr)
                if ft_curr is None or ft_base is None:
                    return 'Comparison was thin that lap.', False
                new_gap, old_gap = ft_curr - ft_base, ft_old - ft_base
                if new_gap <= 0.03:
                    return f"Passed {target['turn_name']}. Full throttle matched.{delta_line}", True
                if new_gap < old_gap - 0.01:
                    return f"Improved {target['turn_name']}. Full throttle sooner.{delta_line}", False
                if abs(new_gap - old_gap) <= 0.01:
                    return f"Maintained {target['turn_name']}. Still late to full power.{delta_line}", False
                return f"Failed {target['turn_name']}. Full throttle still late.{delta_line}", False

            if metric in ['weak_exit', 'compromised_exit_from_entry']:
                new_gap, old_gap = base['exit_speed'] - current['exit_speed'], base['exit_speed'] - old_val['exit_speed']
                if new_gap <= 1.5:
                    return f"Passed {target['turn_name']}. Exit speed matched.{delta_line}", True
                if new_gap < old_gap - 0.5:
                    return f"Improved {target['turn_name']}. Better exit speed.{delta_line}", False
                if abs(new_gap - old_gap) <= 0.5:
                    return f"Maintained {target['turn_name']}. Exit is still limited.{delta_line}", False
                return f"Failed {target['turn_name']}. Exit still weak.{delta_line}", False

            return f"Maintained {target['turn_name']}. Keep refining.{delta_line}", False
        except Exception:
            return 'Need another pass.', False

    def evaluate_active_turn_immediately(self, tel, lap_data, school_focus, live_focus_checkpoint_fired, live_focus_lap_number):
        if not school_focus or not lap_data:
            return None, live_focus_checkpoint_fired, live_focus_lap_number, None
        curr_lap = tel.get('lap', 0)
        if live_focus_checkpoint_fired and live_focus_lap_number == curr_lap:
            return None, live_focus_checkpoint_fired, live_focus_lap_number, None

        turn = school_focus['baseline']
        track_out = turn.get('track_out_end')
        if track_out is None:
            return None, live_focus_checkpoint_fired, live_focus_lap_number, None

        curr_pct = float(tel.get('lap_dist_pct', 0.0))
        diff = (curr_pct - track_out) % 1.0
        if not (0 <= diff <= 0.15):
            return None, live_focus_checkpoint_fired, live_focus_lap_number, None

        live_focus_checkpoint_fired, live_focus_lap_number, live_focus_turn_name = True, curr_lap, school_focus['turn_name']

        lap_df = pd.DataFrame(lap_data)
        metrics = self._extract_turn_metrics(lap_df, turn)
        if not metrics:
            return {
                'turn': school_focus['turn_name'],
                'status': 'maintained',
                'delta_vs_last': 0.0,
                'current_time_loss': school_focus['time_loss_seconds'],
                'entry_loss': 0,
                'mid_loss': 0,
                'exit_loss': 0,
                'technique_exact': school_focus.get('technique_exact', school_focus['technique']),
                'technique_synthesis': school_focus.get('technique_synthesis', ''),
                'technique': school_focus.get('technique_exact', school_focus['technique']),
                'visible_loss_stage': school_focus.get('visible_loss_stage', 'late_entry'),
                'root_cause_stage': school_focus.get('root_cause_stage', school_focus.get('visible_loss_stage', 'late_entry')),
                'stage_chain_summary': school_focus.get('stage_chain_summary', ''),
                'trail_brake_is_primary': school_focus.get('trail_brake_is_primary', False),
            }, live_focus_checkpoint_fired, live_focus_lap_number, live_focus_turn_name

        report, passed = self.evaluate_school_progress(lap_df, school_focus)
        status = 'passed' if passed else 'improved' if 'Improved' in report else 'failed' if 'Failed' in report else 'maintained'

        return {
            'turn': school_focus['turn_name'],
            'status': status,
            'delta_vs_last': max(0.0, school_focus['time_loss_seconds']) - metrics.get('time_loss_seconds', 0),
            'current_time_loss': metrics.get('time_loss_seconds', 0),
            'entry_loss': metrics.get('entry_time_loss_seconds', 0),
            'mid_loss': metrics.get('mid_time_loss_seconds', 0),
            'exit_loss': metrics.get('exit_time_loss_seconds', 0),
            'technique_exact': metrics.get('technique_exact', school_focus.get('technique_exact', school_focus['technique'])),
            'technique_synthesis': metrics.get('technique_synthesis', school_focus.get('technique_synthesis', '')),
            'technique': metrics.get('technique_exact', school_focus.get('technique_exact', school_focus['technique'])),
            'visible_loss_stage': metrics.get('visible_loss_stage', school_focus.get('visible_loss_stage', 'late_entry')),
            'root_cause_stage': metrics.get('root_cause_stage', school_focus.get('root_cause_stage', 'late_entry')),
            'stage_chain_summary': metrics.get('stage_chain_summary', school_focus.get('stage_chain_summary', '')),
            'trail_brake_is_primary': metrics.get('trail_brake_is_primary', school_focus.get('trail_brake_is_primary', False)),
        }, live_focus_checkpoint_fired, live_focus_lap_number, live_focus_turn_name

    def evaluate_turn_statically(self, lap_df, current_pct):
        """
        Deterministically evaluates a turn for Film Room, enforcing the same
        strict spatial tolerance (5%) as the presentation layer.
        """
        if lap_df is None or lap_df.empty or not self.active_turn_profiles:
            return None
            
        best_turn = None
        min_dist = float('inf')
        
        for turn in self.active_turn_profiles:
            st, en = float(turn.get("start", 0.0)), float(turn.get("end", 0.0))
            
            if self._is_pct_in_span(current_pct, st, en):
                best_turn = turn
                break
                
            center = st + ((en - st) if en >= st else (1.0 - st + en)) / 2.0
            if center >= 1.0: center -= 1.0
            
            dist = min(abs(current_pct - center), abs((current_pct + 1.0) - center), abs((current_pct - 1.0) - center))
            if dist < min_dist:
                min_dist = dist
                best_turn = turn
                
        if not best_turn or (not self._is_pct_in_span(current_pct, float(best_turn.get("start",0)), float(best_turn.get("end",0))) and min_dist > 0.05):
            return None
            
        metrics = self._extract_turn_metrics(lap_df, best_turn)
        if not metrics:
            return None
            
        return {
            'turn': best_turn['name'],
            'status': 'film_room_analysis',
            'delta_vs_last': 0.0,
            'current_time_loss': metrics.get('time_loss_seconds', 0),
            'entry_loss': metrics.get('entry_time_loss_seconds', 0),
            'mid_loss': metrics.get('mid_time_loss_seconds', 0),
            'exit_loss': metrics.get('exit_time_loss_seconds', 0),
            'technique_exact': metrics.get('technique_exact', ''),
            'technique_synthesis': metrics.get('technique_synthesis', ''),
            'technique': metrics.get('technique_combined', ''),
            'visible_loss_stage': metrics.get('visible_loss_stage', 'late_entry'),
            'root_cause_stage': metrics.get('root_cause_stage', 'late_entry'),
            'stage_chain_summary': metrics.get('stage_chain_summary', ''),
            'trail_brake_is_primary': metrics.get('trail_brake_is_primary', False),
            'diagnosis': metrics.get('diagnosis', '')
        }