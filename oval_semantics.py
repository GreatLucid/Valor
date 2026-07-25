"""Valor oval semantics.

Pass 3 scope:
- Own oval-only baseline comparison math.
- Own oval-only lane/momentum interpretation.
- Add oval tire-stress / steering-creep tracking without claiming exact tire life.
- Degrade honestly when telemetry/data does not support lane, tire, or exact claims.

This module is intentionally isolated. Importing it must not change road-course
behavior. Main/PTT/Film Room routing is wired in later passes only when Valor's
effective course mode is Oval.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
import math
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Public data containers
# ---------------------------------------------------------------------------

@dataclass
class OvalLaneEstimate:
    supported: bool = False
    confidence: float = 0.0
    band: str = "unknown"                    # inside / lower middle / upper middle / outside / unknown
    exit_band: str = "unknown"
    approximate_lane: Optional[int] = None    # only populated when lane_count + trusted lateral data exist
    baseline_delta: str = "unknown"          # lower / higher / similar / unknown
    phrase: str = "Lane data is not validated for this segment."
    evidence: Dict[str, Any] = field(default_factory=dict)


@dataclass
class OvalIssue:
    code: str
    label: str
    severity: float
    confidence: float
    cue: str
    evidence: Dict[str, Any] = field(default_factory=dict)


@dataclass
class OvalTireStressPacket:
    supported: bool = False
    confidence: float = 0.0
    trend: str = "unknown"                   # building / stable / easing / unknown
    right_front_warning: str = "unknown"     # none / low / moderate / high / unknown
    summary: str = "Tire-stress trend is not available yet."
    cue: str = "Keep the wheel calm and build a cleaner trend sample."
    metrics: Dict[str, Any] = field(default_factory=dict)
    indicators: List[str] = field(default_factory=list)
    evidence: Dict[str, Any] = field(default_factory=dict)
    honesty: List[str] = field(default_factory=list)


@dataclass
class OvalSemanticPacket:
    mode: str = "oval"
    turn_number: Optional[int] = None
    turn_name: str = ""
    confidence: float = 0.0
    primary_issue: Optional[Dict[str, Any]] = None
    issues: List[Dict[str, Any]] = field(default_factory=list)
    metrics: Dict[str, Any] = field(default_factory=dict)
    baseline_metrics: Dict[str, Any] = field(default_factory=dict)
    deltas: Dict[str, Any] = field(default_factory=dict)
    lane: Dict[str, Any] = field(default_factory=dict)
    tire_stress: Dict[str, Any] = field(default_factory=dict)
    summary: str = "Oval semantics were unable to build a confident comparison."
    coaching_cue: str = "Keep it smooth and wait for a stronger oval comparison."
    honesty: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Channel names Valor may encounter from session traces, baselines, or future
# Data Manager exports. This module never generates baselines; it only consumes
# already-existing traces/data.
# ---------------------------------------------------------------------------

SPEED_KEYS = (
    "speed", "Speed", "velocity", "Velocity", "car_speed", "CarSpeed",
)
TIME_KEYS = (
    "time", "Time", "session_time", "SessionTime", "timestamp", "Timestamp", "t",
)
DIST_KEYS = (
    "lap_dist_pct", "LapDistPct", "lapDistPct", "lap_pct", "distance_pct",
)
STEERING_KEYS = (
    "steering", "Steering", "steering_angle", "SteeringAngle", "steer", "Steer",
    "steeringWheelAngle", "SteeringWheelAngle",
)
THROTTLE_KEYS = (
    "throttle", "Throttle", "throttle_pct", "ThrottlePct", "ThrottleRaw",
)
BRAKE_KEYS = (
    "brake", "Brake", "brake_pct", "BrakePct", "BrakeRaw",
)
LATERAL_KEYS = (
    # Only true lateral/line-position style fields belong here. Do not add
    # lateral acceleration or yaw-rate channels; those cannot identify lane.
    "lateral_position", "LateralPosition", "lateral_m", "LateralM",
    "track_offset_m", "TrackOffsetM", "track_position_lateral", "TrackPositionLateral",
    "lane_position", "LanePosition", "lane_fraction", "LaneFraction",
    "normalized_lateral", "NormalizedLateral", "inside_fraction", "InsideFraction",
    "track_lateral_fraction", "TrackLateralFraction", "line_offset_m", "LineOffsetM",
)
YAW_KEYS = ("yaw_rate", "YawRate", "YawRate_ST", "yawRate")


# ---------------------------------------------------------------------------
# Basic utilities
# ---------------------------------------------------------------------------

def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    try:
        return max(low, min(high, float(value)))
    except Exception:
        return low


def safe_float(value: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        if value is None:
            return default
        out = float(value)
        if not math.isfinite(out):
            return default
        return out
    except Exception:
        return default


def safe_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    try:
        if value is None:
            return default
        if isinstance(value, str):
            m = re.search(r"-?\d+", value)
            if not m:
                return default
            return int(m.group(0))
        out = int(float(value))
        return out
    except Exception:
        return default


def _finite_values(values: Iterable[Any]) -> List[float]:
    out: List[float] = []
    for v in values or []:
        f = safe_float(v, None)
        if f is not None:
            out.append(f)
    return out


def _mean(values: Sequence[float]) -> Optional[float]:
    vals = _finite_values(values)
    if not vals:
        return None
    return sum(vals) / float(len(vals))


def _median(values: Sequence[float]) -> Optional[float]:
    vals = sorted(_finite_values(values))
    if not vals:
        return None
    mid = len(vals) // 2
    if len(vals) % 2:
        return vals[mid]
    return (vals[mid - 1] + vals[mid]) / 2.0


def _min(values: Sequence[float]) -> Optional[float]:
    vals = _finite_values(values)
    return min(vals) if vals else None


def _max(values: Sequence[float]) -> Optional[float]:
    vals = _finite_values(values)
    return max(vals) if vals else None


def _abs_mean(values: Sequence[float]) -> Optional[float]:
    vals = _finite_values(values)
    if not vals:
        return None
    return sum(abs(v) for v in vals) / float(len(vals))


def _stddev(values: Sequence[float]) -> Optional[float]:
    vals = _finite_values(values)
    if len(vals) < 2:
        return None
    avg = sum(vals) / float(len(vals))
    return math.sqrt(sum((v - avg) ** 2 for v in vals) / float(len(vals)))


def _slope(values: Sequence[Any]) -> Optional[float]:
    vals = _finite_values(values)
    if len(vals) < 2:
        return None
    n = len(vals)
    xs = list(range(n))
    x_avg = sum(xs) / float(n)
    y_avg = sum(vals) / float(n)
    denom = sum((x - x_avg) ** 2 for x in xs)
    if denom <= 0:
        return None
    return sum((x - x_avg) * (y - y_avg) for x, y in zip(xs, vals)) / denom


def _steering_correction_count(values: Sequence[float]) -> Optional[int]:
    """Conservative correction detector from steering trace shape.

    This does not claim exact saves or tire life. It only counts clear, sudden
    steering reversals/spikes as a stress signal when the channel supports it.
    """
    vals = _finite_values(values)
    if len(vals) < 8:
        return None
    diffs = [vals[i] - vals[i - 1] for i in range(1, len(vals))]
    abs_diffs = [abs(d) for d in diffs]
    med_step = _median(abs_diffs) or 0.0
    span = (max(vals) - min(vals)) if vals else 0.0
    threshold = max(med_step * 3.0, span * 0.10, 0.015)
    count = 0
    for i in range(1, len(diffs)):
        a, b = diffs[i - 1], diffs[i]
        if abs(a) >= threshold and abs(b) >= threshold and (a > 0) != (b > 0):
            count += 1
    return count


def _coerce_rows(segment: Any) -> List[Dict[str, Any]]:
    """Coerce a segment into list-of-dicts without requiring pandas at import time."""
    if segment is None:
        return []

    # pandas DataFrame-like
    if hasattr(segment, "to_dict"):
        try:
            records = segment.to_dict("records")
            if isinstance(records, list):
                return [dict(r) for r in records if isinstance(r, dict)]
        except Exception:
            pass

    # dict of columns
    if isinstance(segment, dict):
        keys = list(segment.keys())
        column_lengths = []
        for key in keys:
            val = segment.get(key)
            if isinstance(val, (list, tuple)):
                column_lengths.append(len(val))
        if column_lengths:
            n = max(column_lengths)
            rows: List[Dict[str, Any]] = []
            for i in range(n):
                row: Dict[str, Any] = {}
                for key in keys:
                    val = segment.get(key)
                    if isinstance(val, (list, tuple)):
                        row[key] = val[i] if i < len(val) else None
                    else:
                        row[key] = val
                rows.append(row)
            return rows
        return [dict(segment)]

    # list/tuple of dict-like rows
    if isinstance(segment, (list, tuple)):
        rows = []
        for item in segment:
            if isinstance(item, dict):
                rows.append(dict(item))
            elif hasattr(item, "_asdict"):
                try:
                    rows.append(dict(item._asdict()))
                except Exception:
                    pass
            elif hasattr(item, "__dict__"):
                try:
                    rows.append(dict(item.__dict__))
                except Exception:
                    pass
        return rows

    return []


def _channel(rows: Sequence[Dict[str, Any]], keys: Sequence[str]) -> List[float]:
    if not rows:
        return []
    for key in keys:
        vals = _finite_values(row.get(key) for row in rows if isinstance(row, dict))
        if vals:
            return vals
    return []


def _channel_name(rows: Sequence[Dict[str, Any]], keys: Sequence[str]) -> Optional[str]:
    if not rows:
        return None
    sample_keys = set()
    for row in rows[:8]:
        if isinstance(row, dict):
            sample_keys.update(row.keys())
    for key in keys:
        if key in sample_keys:
            vals = _finite_values(row.get(key) for row in rows if isinstance(row, dict))
            if vals:
                return key
    return None


def _normalize_pedal(values: Sequence[float]) -> List[float]:
    vals = _finite_values(values)
    if not vals:
        return []
    mx = max(vals)
    # iRacing live channels often come 0..1; many baseline CSVs are 0..100.
    if mx <= 1.2:
        return [clamp(v, 0.0, 1.0) * 100.0 for v in vals]
    return [clamp(v, 0.0, 100.0) for v in vals]


def _third(values: Sequence[float], which: str) -> List[float]:
    vals = _finite_values(values)
    n = len(vals)
    if n <= 0:
        return []
    a = max(0, int(round(n * 0.25)))
    b = max(a + 1, int(round(n * 0.40)))
    c = max(b + 1, int(round(n * 0.60)))
    d = max(c + 1, int(round(n * 0.75)))
    if which == "entry":
        return vals[:max(1, a)]
    if which == "center":
        return vals[b:c] or vals[n // 3: max(n // 3 + 1, (2 * n) // 3)]
    if which == "exit":
        return vals[d:] or vals[-max(1, n // 4):]
    if which == "entry_center":
        return vals[:c]
    if which == "center_exit":
        return vals[b:]
    return vals


def _segment_time_seconds(rows: Sequence[Dict[str, Any]]) -> Optional[float]:
    times = _channel(rows, TIME_KEYS)
    if len(times) >= 2:
        dt = times[-1] - times[0]
        if math.isfinite(dt) and dt > 0:
            return float(dt)
    return None


def _first_fraction_where(values: Sequence[float], threshold: float, start_fraction: float = 0.0) -> Optional[float]:
    vals = _finite_values(values)
    if not vals:
        return None
    n = len(vals)
    start = max(0, min(n - 1, int(round(n * start_fraction))))
    for i in range(start, n):
        if vals[i] >= threshold:
            return i / float(max(1, n - 1))
    return None


def _duration_fraction_below(values: Sequence[float], threshold: float) -> Optional[float]:
    vals = _finite_values(values)
    if not vals:
        return None
    below = sum(1 for v in vals if v < threshold)
    return below / float(len(vals))


def _delta(driver_value: Optional[float], baseline_value: Optional[float]) -> Optional[float]:
    if driver_value is None or baseline_value is None:
        return None
    return float(driver_value) - float(baseline_value)


def _relative_threshold(reference: Optional[float], pct: float, floor: float) -> float:
    ref = abs(float(reference or 0.0))
    return max(float(floor), ref * float(pct))


# ---------------------------------------------------------------------------
# Oval metrics
# ---------------------------------------------------------------------------

def compute_oval_segment_metrics(segment: Any) -> Dict[str, Any]:
    """Return telemetry-backed oval metrics for one turn/segment.

    No baseline generation happens here. The caller supplies the driver's segment
    and, separately, the existing gold-standard baseline segment.
    """
    rows = _coerce_rows(segment)
    speeds = _channel(rows, SPEED_KEYS)
    steering = _channel(rows, STEERING_KEYS)
    throttle = _normalize_pedal(_channel(rows, THROTTLE_KEYS))
    brake = _normalize_pedal(_channel(rows, BRAKE_KEYS))
    times = _channel(rows, TIME_KEYS)

    entry_speed = _mean(_third(speeds, "entry"))
    center_speed = _mean(_third(speeds, "center"))
    exit_speed = _mean(_third(speeds, "exit"))
    min_speed = _min(speeds)

    entry_steer = _abs_mean(_third(steering, "entry"))
    center_steer = _abs_mean(_third(steering, "center"))
    exit_steer = _abs_mean(_third(steering, "exit"))
    peak_steer = _max([abs(v) for v in _finite_values(steering)])
    mean_steer = _abs_mean(steering)
    steering_variability = _stddev(steering)
    center_steering_variability = _stddev(_third(steering, "center"))
    steering_correction_count = _steering_correction_count(steering)

    entry_throttle = _mean(_third(throttle, "entry"))
    center_throttle = _mean(_third(throttle, "center"))
    exit_throttle = _mean(_third(throttle, "exit"))
    min_throttle = _min(throttle)
    full_throttle_fraction = None
    if throttle:
        full_throttle_fraction = sum(1 for v in throttle if v >= 98.0) / float(len(throttle))

    lift_duration_fraction = _duration_fraction_below(throttle, 98.0) if throttle else None
    brake_usage_fraction = _duration_fraction_below([100.0 - v for v in brake], 99.0) if brake else None

    # Pickup timing: oval context cares about when the driver recommits from
    # center to exit. Use a commitment threshold but do not force exact claims.
    throttle_pickup_fraction = None
    if throttle:
        peak_thr = _max(throttle) or 0.0
        threshold = max(70.0, min(95.0, peak_thr * 0.85))
        throttle_pickup_fraction = _first_fraction_where(throttle, threshold, start_fraction=0.35)
        if min_throttle is not None and min_throttle >= threshold:
            throttle_pickup_fraction = 0.0

    speed_loss_entry_to_center = None
    if entry_speed is not None and center_speed is not None:
        speed_loss_entry_to_center = entry_speed - center_speed

    speed_recovery_center_to_exit = None
    if center_speed is not None and exit_speed is not None:
        speed_recovery_center_to_exit = exit_speed - center_speed

    return {
        "sample_count": len(rows),
        "turn_time": _segment_time_seconds(rows),
        "has_time_channel": bool(len(times) >= 2),
        "entry_speed": entry_speed,
        "center_speed": center_speed,
        "exit_speed": exit_speed,
        "min_speed": min_speed,
        "speed_loss_entry_to_center": speed_loss_entry_to_center,
        "speed_recovery_center_to_exit": speed_recovery_center_to_exit,
        "entry_steering": entry_steer,
        "center_steering": center_steer,
        "exit_steering": exit_steer,
        "mean_steering": mean_steer,
        "peak_steering": peak_steer,
        "steering_variability": steering_variability,
        "center_steering_variability": center_steering_variability,
        "steering_correction_count": steering_correction_count,
        "entry_throttle": entry_throttle,
        "center_throttle": center_throttle,
        "exit_throttle": exit_throttle,
        "min_throttle": min_throttle,
        "full_throttle_fraction": full_throttle_fraction,
        "lift_duration_fraction": lift_duration_fraction,
        "throttle_pickup_fraction": throttle_pickup_fraction,
        "brake_usage_fraction": brake_usage_fraction,
    }


def compare_metric_dict(driver: Dict[str, Any], baseline: Dict[str, Any]) -> Dict[str, Any]:
    keys = sorted(set(driver.keys()) | set(baseline.keys()))
    out: Dict[str, Any] = {}
    for key in keys:
        d = safe_float(driver.get(key), None)
        b = safe_float(baseline.get(key), None)
        if d is not None and b is not None:
            out[key] = d - b
    return out


def oval_metric_confidence(driver_metrics: Dict[str, Any], baseline_metrics: Dict[str, Any]) -> Tuple[float, List[str]]:
    honesty: List[str] = []
    score = 0.0

    sample_count = int(driver_metrics.get("sample_count") or 0)
    base_sample_count = int(baseline_metrics.get("sample_count") or 0)
    if sample_count >= 12 and base_sample_count >= 12:
        score += 0.25
    elif sample_count >= 6 and base_sample_count >= 6:
        score += 0.12
        honesty.append("Oval segment has a small sample count; interpretation is lower confidence.")
    else:
        honesty.append("Oval segment does not have enough samples for a strong comparison.")

    speed_keys = ("entry_speed", "center_speed", "exit_speed", "min_speed")
    if all(driver_metrics.get(k) is not None and baseline_metrics.get(k) is not None for k in speed_keys):
        score += 0.25
    else:
        honesty.append("Speed comparison is incomplete for this segment.")

    steering_keys = ("center_steering", "exit_steering", "peak_steering")
    if any(driver_metrics.get(k) is not None and baseline_metrics.get(k) is not None for k in steering_keys):
        score += 0.20
    else:
        honesty.append("Steering comparison is unavailable; scrub calls are limited.")

    throttle_keys = ("throttle_pickup_fraction", "exit_throttle", "lift_duration_fraction")
    if any(driver_metrics.get(k) is not None and baseline_metrics.get(k) is not None for k in throttle_keys):
        score += 0.18
    else:
        honesty.append("Throttle pickup comparison is unavailable.")

    if driver_metrics.get("turn_time") is not None and baseline_metrics.get("turn_time") is not None:
        score += 0.12
    else:
        honesty.append("Turn-time comparison needs a valid time channel; using speed/steering/throttle evidence instead.")

    return clamp(score, 0.0, 1.0), honesty


# ---------------------------------------------------------------------------
# Lane knowledge
# ---------------------------------------------------------------------------

def _classify_lane_band(frac: Optional[float]) -> str:
    if frac is None:
        return "unknown"
    f = clamp(frac, 0.0, 1.0)
    if f < 0.25:
        return "inside"
    if f < 0.50:
        return "lower middle"
    if f < 0.75:
        return "upper middle"
    return "outside"


def _lateral_fraction(values: Sequence[float], track_width_m: Optional[float], channel_name: Optional[str]) -> Tuple[Optional[float], float, str]:
    vals = _finite_values(values)
    if not vals:
        return None, 0.0, "no lateral samples"

    med = _median(vals)
    if med is None:
        return None, 0.0, "no finite lateral samples"

    mn, mx = min(vals), max(vals)
    name = str(channel_name or "").lower()

    # Strongest case: field explicitly says it is a fraction or normalized.
    if "fraction" in name or "normalized" in name or name in {"laneposition", "lane_position"}:
        if -0.05 <= mn <= 1.05 and -0.05 <= mx <= 1.05:
            return clamp(med, 0.0, 1.0), 0.72, f"{channel_name} treated as normalized lateral fraction"

    # Values already look normalized even if the name is generic.
    if -0.02 <= mn <= 1.02 and -0.02 <= mx <= 1.02:
        return clamp(med, 0.0, 1.0), 0.55, f"{channel_name or 'lateral'} looks normalized"

    width = safe_float(track_width_m, None)
    if width is not None and width > 5.0:
        # Support both 0..width and centered -width/2..width/2 style offsets.
        if -0.10 * width <= mn and mx <= 1.10 * width:
            if mn < 0.0:
                frac = (med + width / 2.0) / width
                return clamp(frac, 0.0, 1.0), 0.58, f"{channel_name or 'lateral'} treated as centered meter offset"
            frac = med / width
            return clamp(frac, 0.0, 1.0), 0.62, f"{channel_name or 'lateral'} treated as meter offset across known track width"

    return None, 0.0, "lateral channel exists but track width/origin is not trustworthy"


def estimate_oval_lane(
    driver_segment: Any,
    baseline_segment: Any = None,
    track_width_m: Optional[float] = None,
    car_width_m: float = 1.9,
    lane_count: Optional[int] = None,
) -> Dict[str, Any]:
    """Estimate broad oval lane band only when telemetry/data supports it.

    The output intentionally avoids exact leader/opponent lane claims. Opponent
    lane comparison is reserved for later routing only if opponent position data
    exists and is validated.
    """
    rows = _coerce_rows(driver_segment)
    lateral_name = _channel_name(rows, LATERAL_KEYS)
    lateral = _channel(rows, LATERAL_KEYS)

    estimate = OvalLaneEstimate()
    estimate.evidence["channel"] = lateral_name
    estimate.evidence["track_width_m"] = track_width_m
    estimate.evidence["car_width_m"] = car_width_m
    estimate.evidence["lane_count"] = lane_count

    if not lateral_name or not lateral:
        estimate.phrase = "Lane data is not validated here, so I will not fake exact lane numbers."
        return asdict(estimate)

    frac, confidence, reason = _lateral_fraction(lateral, track_width_m, lateral_name)
    estimate.evidence["validation_reason"] = reason
    if frac is None or confidence <= 0.0:
        estimate.phrase = "A lateral channel was present, but it is not trustworthy enough for an exact lane call."
        return asdict(estimate)

    exit_lateral = _third(lateral, "exit") or lateral
    exit_frac, exit_conf, exit_reason = _lateral_fraction(exit_lateral, track_width_m, lateral_name)

    estimate.supported = True
    estimate.confidence = clamp(max(confidence, exit_conf * 0.9), 0.0, 0.82)
    estimate.band = _classify_lane_band(frac)
    estimate.exit_band = _classify_lane_band(exit_frac if exit_frac is not None else frac)
    estimate.evidence["median_fraction"] = frac
    estimate.evidence["exit_fraction"] = exit_frac
    estimate.evidence["exit_validation_reason"] = exit_reason

    lc = safe_int(lane_count, None)
    width = safe_float(track_width_m, None)
    if lc is not None and lc >= 2 and width is not None and width > 5.0 and estimate.confidence >= 0.60:
        estimate.approximate_lane = int(clamp((exit_frac if exit_frac is not None else frac), 0.0, 0.999) * lc) + 1
        estimate.evidence["approximate_lane_note"] = "Approximate only; depends on validated lateral origin and lane count."

    baseline_rows = _coerce_rows(baseline_segment)
    baseline_lateral = _channel(baseline_rows, LATERAL_KEYS)
    baseline_name = _channel_name(baseline_rows, LATERAL_KEYS)
    if baseline_lateral:
        base_exit = _third(baseline_lateral, "exit") or baseline_lateral
        base_frac, base_conf, _ = _lateral_fraction(base_exit, track_width_m, baseline_name or lateral_name)
        if base_frac is not None and exit_frac is not None and min(base_conf, estimate.confidence) >= 0.45:
            diff = exit_frac - base_frac
            estimate.evidence["exit_fraction_vs_baseline"] = diff
            if abs(diff) < 0.05:
                estimate.baseline_delta = "similar"
            elif diff < 0:
                estimate.baseline_delta = "lower"
            else:
                estimate.baseline_delta = "higher"

    if estimate.baseline_delta in {"lower", "higher"}:
        estimate.phrase = f"Your exit line is trending {estimate.baseline_delta} than the baseline, so focus on whether the car can open up cleanly. Exact lane numbering is approximate."
    else:
        estimate.phrase = f"Your line is roughly {estimate.exit_band} at exit, based on the available lateral channel. Use this as a line trend, not an exact lane claim."

    return asdict(estimate)


# ---------------------------------------------------------------------------
# Tire stress / steering creep
# ---------------------------------------------------------------------------

def _metric_series(history_metrics: Sequence[Dict[str, Any]], key: str) -> List[float]:
    vals: List[float] = []
    for item in history_metrics or []:
        if isinstance(item, dict):
            val = safe_float(item.get(key), None)
            if val is not None:
                vals.append(val)
    return vals


def _has_actual_tire_wear_data(tire_wear_data: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(tire_wear_data, dict) or not tire_wear_data:
        return False
    keys = {str(k).lower() for k in tire_wear_data.keys()}
    wear_tokens = ("wear", "life", "remaining", "tread")
    tire_tokens = ("rf", "right_front", "rightfront", "right front", "front_right")
    return any(any(w in k for w in wear_tokens) and any(t in k for t in tire_tokens) for k in keys)


def compute_oval_tire_stress_trend(
    current_metrics: Dict[str, Any],
    baseline_metrics: Optional[Dict[str, Any]] = None,
    history_metrics: Optional[Sequence[Dict[str, Any]]] = None,
    *,
    lane: Optional[Dict[str, Any]] = None,
    tire_wear_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Return a telemetry-honest oval tire-stress / grip-fade trend.

    This is not a tire-life estimator. Without actual tire wear channels, the
    output is phrased as stress/grip trend from steering, speed, throttle, and
    lane signals only.
    """
    baseline_metrics = baseline_metrics or {}
    lane = lane or {}
    honesty: List[str] = []
    indicators: List[str] = []

    metric_history: List[Dict[str, Any]] = [dict(m) for m in (history_metrics or []) if isinstance(m, dict)]
    current_copy = dict(current_metrics or {})
    if current_copy:
        if not metric_history or metric_history[-1] is not current_metrics:
            # If the caller already included an equal current snapshot, this
            # duplicate has negligible effect and avoids fragile equality checks.
            metric_history.append(current_copy)

    if not current_copy:
        packet = OvalTireStressPacket(
            supported=False,
            confidence=0.0,
            trend="unknown",
            right_front_warning="unknown",
            summary="Tire-stress trend is unavailable because no current oval metrics were provided.",
            cue="Get a clean oval segment sample first.",
            honesty=["No current metrics available for tire-stress trend."],
        )
        return asdict(packet)

    sample_count = len(metric_history)
    center_steer_series = _metric_series(metric_history, "center_steering")
    center_speed_series = _metric_series(metric_history, "center_speed")
    exit_speed_series = _metric_series(metric_history, "exit_speed")
    pickup_series = _metric_series(metric_history, "throttle_pickup_fraction")
    exit_steer_series = _metric_series(metric_history, "exit_steering")
    correction_series = _metric_series(metric_history, "steering_correction_count")

    steering_creep = None
    speed_trend = None
    exit_speed_trend = None
    throttle_delay_trend = None
    exit_steer_creep = None
    correction_trend = None

    if len(center_steer_series) >= 2:
        steering_creep = center_steer_series[-1] - center_steer_series[0]
    if len(center_speed_series) >= 2:
        speed_trend = center_speed_series[-1] - center_speed_series[0]
    if len(exit_speed_series) >= 2:
        exit_speed_trend = exit_speed_series[-1] - exit_speed_series[0]
    if len(pickup_series) >= 2:
        throttle_delay_trend = pickup_series[-1] - pickup_series[0]
    if len(exit_steer_series) >= 2:
        exit_steer_creep = exit_steer_series[-1] - exit_steer_series[0]
    if len(correction_series) >= 2:
        correction_trend = correction_series[-1] - correction_series[0]

    steer_vs_baseline = _delta(current_metrics.get("center_steering"), baseline_metrics.get("center_steering"))
    speed_vs_baseline = _delta(current_metrics.get("center_speed"), baseline_metrics.get("center_speed"))
    exit_speed_vs_baseline = _delta(current_metrics.get("exit_speed"), baseline_metrics.get("exit_speed"))
    pickup_vs_baseline = _delta(current_metrics.get("throttle_pickup_fraction"), baseline_metrics.get("throttle_pickup_fraction"))

    current_center_steer = safe_float(current_metrics.get("center_steering"), None)
    current_center_speed = safe_float(current_metrics.get("center_speed"), None)
    steer_floor = _relative_threshold(current_center_steer, 0.06, 0.012)
    speed_floor = _relative_threshold(current_center_speed, 0.004, 0.20)

    stress_score = 0.0
    easing_score = 0.0

    if steering_creep is not None:
        if steering_creep > steer_floor:
            stress_score += 0.28
            indicators.append("center steering demand is creeping up")
        elif steering_creep < -steer_floor:
            easing_score += 0.20
            indicators.append("center steering demand is easing")
    if exit_steer_creep is not None and exit_steer_creep > steer_floor:
        stress_score += 0.14
        indicators.append("exit steering load is building")
    if speed_trend is not None:
        if speed_trend < -speed_floor:
            stress_score += 0.18
            indicators.append("center speed is trending down")
        elif speed_trend > speed_floor:
            easing_score += 0.12
            indicators.append("center speed is holding or improving")
    if exit_speed_trend is not None:
        if exit_speed_trend < -speed_floor:
            stress_score += 0.16
            indicators.append("exit speed is fading")
        elif exit_speed_trend > speed_floor:
            easing_score += 0.10
            indicators.append("exit speed is recovering")
    if throttle_delay_trend is not None:
        if throttle_delay_trend > 0.035:
            stress_score += 0.15
            indicators.append("throttle pickup is getting later")
        elif throttle_delay_trend < -0.035:
            easing_score += 0.08
            indicators.append("throttle pickup is getting cleaner")
    if correction_trend is not None and correction_trend > 0.5:
        stress_score += 0.09
        indicators.append("steering corrections are increasing")

    if steer_vs_baseline is not None and speed_vs_baseline is not None:
        if steer_vs_baseline > steer_floor and speed_vs_baseline <= speed_floor:
            stress_score += 0.20
            indicators.append("more steering than baseline for no center-speed gain")
    if exit_speed_vs_baseline is not None and exit_speed_vs_baseline < -speed_floor and steer_vs_baseline is not None and steer_vs_baseline > steer_floor:
        stress_score += 0.12
        indicators.append("exit speed is down while steering load is high")
    if pickup_vs_baseline is not None and pickup_vs_baseline > 0.05:
        stress_score += 0.06
        indicators.append("pickup is later than baseline")

    lane_conf = float(lane.get("confidence") or 0.0) if isinstance(lane, dict) else 0.0
    if isinstance(lane, dict) and lane.get("supported") and lane.get("baseline_delta") in {"lower", "higher"}:
        stress_score += min(0.06, lane_conf * 0.08)
        indicators.append("line is drifting away from the baseline shape")

    exact_wear_supported = _has_actual_tire_wear_data(tire_wear_data)
    if exact_wear_supported:
        indicators.append("actual tire-wear channel is present")
    else:
        honesty.append("No actual tire-wear channel was provided; this is a tire-stress/grip-fade trend, not a tire-life percentage.")

    # Confidence is based on signal support, not how severe the warning is.
    confidence = 0.0
    if current_metrics.get("center_steering") is not None:
        confidence += 0.22
    if current_metrics.get("center_speed") is not None:
        confidence += 0.18
    if current_metrics.get("exit_speed") is not None:
        confidence += 0.12
    if current_metrics.get("throttle_pickup_fraction") is not None:
        confidence += 0.10
    if current_metrics.get("steering_correction_count") is not None:
        confidence += 0.06
    if baseline_metrics and baseline_metrics.get("center_steering") is not None:
        confidence += 0.12
    if sample_count >= 5:
        confidence += 0.18
    elif sample_count >= 3:
        confidence += 0.12
    elif sample_count >= 2:
        confidence += 0.06
    else:
        honesty.append("Only one oval sample is available; lap-over-lap grip-fade confidence is limited.")
    if lane_conf >= 0.55:
        confidence += 0.04
    if exact_wear_supported:
        confidence += 0.08

    confidence = clamp(confidence, 0.0, 0.92)
    supported = confidence >= 0.25

    stress_score = clamp(stress_score, 0.0, 1.0)
    easing_score = clamp(easing_score, 0.0, 1.0)
    if not supported:
        trend = "unknown"
        rf_warning = "unknown"
        summary = "Tire-stress trend is not supported by the available oval channels yet."
        cue = "Gather another clean lap before making tire-stress calls."
    elif stress_score >= 0.52 and stress_score >= easing_score + 0.15:
        trend = "building"
        rf_warning = "high" if stress_score >= 0.72 else "moderate"
        summary = "Right-front stress is building — you are asking the front tire for more steering without getting more speed."
        cue = "Save the right front by using less wheel through center and waiting until the steering opens before throttle."
    elif stress_score >= 0.28 and stress_score >= easing_score + 0.08:
        trend = "building"
        rf_warning = "moderate"
        summary = "Right-front stress is starting to build — steering load is bleeding speed through the middle."
        cue = "Clean up the center first; too much wheel is killing center speed, so do not chase throttle yet."
    elif easing_score > stress_score + 0.10:
        trend = "easing"
        rf_warning = "low"
        summary = "Tire stress is easing; steering demand and speed trend are moving in the right direction."
        cue = "Keep that release pattern and avoid holding the car too tight off the corner."
    else:
        trend = "stable"
        rf_warning = "low" if stress_score < 0.22 else "moderate"
        summary = "Tire stress looks mostly stable from the available traces."
        cue = "Stay disciplined with steering load and protect middle-to-exit momentum."

    metrics = {
        "sample_count": sample_count,
        "stress_score": stress_score,
        "easing_score": easing_score,
        "center_steering_creep": steering_creep,
        "exit_steering_creep": exit_steer_creep,
        "center_speed_trend": speed_trend,
        "exit_speed_trend": exit_speed_trend,
        "throttle_pickup_delay_trend": throttle_delay_trend,
        "steering_correction_trend": correction_trend,
        "center_steering_delta_vs_baseline": steer_vs_baseline,
        "center_speed_delta_vs_baseline": speed_vs_baseline,
        "exit_speed_delta_vs_baseline": exit_speed_vs_baseline,
        "throttle_pickup_delta_vs_baseline": pickup_vs_baseline,
    }

    if not indicators:
        indicators.append("no strong tire-stress indicator isolated yet")

    packet = OvalTireStressPacket(
        supported=supported,
        confidence=confidence,
        trend=trend,
        right_front_warning=rf_warning,
        summary=summary,
        cue=cue,
        metrics=metrics,
        indicators=list(dict.fromkeys(indicators)),
        evidence={
            "uses_actual_tire_wear": exact_wear_supported,
            "lane_supported": bool(lane.get("supported")) if isinstance(lane, dict) else False,
            "lane_confidence": lane_conf,
        },
        honesty=list(dict.fromkeys(honesty)),
    )
    return asdict(packet)


def compute_oval_tire_stress_from_segments(
    driver_segments: Sequence[Any],
    baseline_segment: Any = None,
    *,
    lane: Optional[Dict[str, Any]] = None,
    tire_wear_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Convenience helper for later live/Film Room integration.

    driver_segments should be ordered oldest -> newest for the same oval turn.
    """
    segments = list(driver_segments or [])
    if not segments:
        return compute_oval_tire_stress_trend({}, {}, [], lane=lane, tire_wear_data=tire_wear_data)
    history = [compute_oval_segment_metrics(seg) for seg in segments[:-1]]
    current = compute_oval_segment_metrics(segments[-1])
    baseline_metrics = compute_oval_segment_metrics(baseline_segment) if baseline_segment is not None else {}
    return compute_oval_tire_stress_trend(
        current,
        baseline_metrics,
        history,
        lane=lane,
        tire_wear_data=tire_wear_data,
    )


class OvalTireStressTracker:
    """Small isolated state holder for oval steering-creep history.

    The app should instantiate/use this only when effective course mode is Oval.
    It stores metrics by turn and never mutates road-course systems.
    """

    def __init__(self, max_history: int = 8) -> None:
        self.max_history = max(2, int(max_history or 8))
        self._history: Dict[str, List[Dict[str, Any]]] = {}

    def clear(self) -> None:
        self._history.clear()

    def get_history(self, turn_key: Any) -> List[Dict[str, Any]]:
        return list(self._history.get(str(turn_key), []))

    def update_from_metrics(
        self,
        turn_key: Any,
        current_metrics: Dict[str, Any],
        baseline_metrics: Optional[Dict[str, Any]] = None,
        *,
        lane: Optional[Dict[str, Any]] = None,
        tire_wear_data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        key = str(turn_key)
        history = self._history.setdefault(key, [])
        packet = compute_oval_tire_stress_trend(
            current_metrics,
            baseline_metrics or {},
            history_metrics=history,
            lane=lane,
            tire_wear_data=tire_wear_data,
        )
        if current_metrics:
            history.append(dict(current_metrics))
            if len(history) > self.max_history:
                del history[:len(history) - self.max_history]
        return packet

    def update_from_segment(
        self,
        turn_key: Any,
        driver_segment: Any,
        baseline_segment: Any = None,
        *,
        lane: Optional[Dict[str, Any]] = None,
        tire_wear_data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        current = compute_oval_segment_metrics(driver_segment)
        baseline = compute_oval_segment_metrics(baseline_segment) if baseline_segment is not None else {}
        return self.update_from_metrics(
            turn_key,
            current,
            baseline,
            lane=lane,
            tire_wear_data=tire_wear_data,
        )


# ---------------------------------------------------------------------------
# Oval issue interpretation
# ---------------------------------------------------------------------------

def _issue(
    code: str,
    label: str,
    severity: float,
    confidence: float,
    cue: str,
    evidence: Optional[Dict[str, Any]] = None,
) -> OvalIssue:
    return OvalIssue(
        code=code,
        label=label,
        severity=clamp(severity, 0.0, 1.0),
        confidence=clamp(confidence, 0.0, 1.0),
        cue=cue,
        evidence=evidence or {},
    )


def interpret_oval_issues(
    driver_metrics: Dict[str, Any],
    baseline_metrics: Dict[str, Any],
    lane: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    lane = lane or {}
    issues: List[OvalIssue] = []

    center_speed_delta = _delta(driver_metrics.get("center_speed"), baseline_metrics.get("center_speed"))
    exit_speed_delta = _delta(driver_metrics.get("exit_speed"), baseline_metrics.get("exit_speed"))
    entry_speed_delta = _delta(driver_metrics.get("entry_speed"), baseline_metrics.get("entry_speed"))
    center_steer_delta = _delta(driver_metrics.get("center_steering"), baseline_metrics.get("center_steering"))
    exit_steer_delta = _delta(driver_metrics.get("exit_steering"), baseline_metrics.get("exit_steering"))
    pickup_delta = _delta(driver_metrics.get("throttle_pickup_fraction"), baseline_metrics.get("throttle_pickup_fraction"))
    lift_delta = _delta(driver_metrics.get("lift_duration_fraction"), baseline_metrics.get("lift_duration_fraction"))
    speed_loss_delta = _delta(driver_metrics.get("speed_loss_entry_to_center"), baseline_metrics.get("speed_loss_entry_to_center"))
    recovery_delta = _delta(driver_metrics.get("speed_recovery_center_to_exit"), baseline_metrics.get("speed_recovery_center_to_exit"))
    turn_time_delta = _delta(driver_metrics.get("turn_time"), baseline_metrics.get("turn_time"))

    center_speed_ref = baseline_metrics.get("center_speed")
    exit_speed_ref = baseline_metrics.get("exit_speed")
    steer_ref = baseline_metrics.get("center_steering")

    slower_center = center_speed_delta is not None and center_speed_delta < -_relative_threshold(center_speed_ref, 0.006, 0.35)
    slower_exit = exit_speed_delta is not None and exit_speed_delta < -_relative_threshold(exit_speed_ref, 0.006, 0.35)
    excess_center_steer = center_steer_delta is not None and center_steer_delta > _relative_threshold(steer_ref, 0.08, 0.015)
    excess_exit_steer = exit_steer_delta is not None and exit_steer_delta > _relative_threshold(baseline_metrics.get("exit_steering"), 0.08, 0.015)

    if slower_center and excess_center_steer:
        sev = min(1.0, 0.35 + abs(center_speed_delta or 0.0) / max(1.0, abs(center_speed_ref or 1.0)) * 8.0 + min(0.25, abs(center_steer_delta or 0.0)))
        issues.append(_issue(
            "center_scrub",
            "center scrub — too much wheel is dragging speed out of the car",
            sev,
            0.78,
            "Free the wheel — start opening the steering sooner through center before you ask for exit drive.",
            {
                "center_speed_delta": center_speed_delta,
                "center_steering_delta": center_steer_delta,
                "logic": "slower center speed with more steering than baseline",
            },
        ))

    if speed_loss_delta is not None and speed_loss_delta > _relative_threshold(baseline_metrics.get("speed_loss_entry_to_center"), 0.15, 0.25):
        sev = min(1.0, 0.30 + abs(speed_loss_delta) / max(1.0, abs(baseline_metrics.get("entry_speed") or 1.0)) * 7.0)
        issues.append(_issue(
            "momentum_bleed_entry_center",
            "momentum bleed — speed is leaking away from entry to center",
            sev,
            0.72,
            "Roll out earlier — ease out of throttle before the car gets tight, then let it roll through center.",
            {
                "speed_loss_delta": speed_loss_delta,
                "entry_speed_delta": entry_speed_delta,
                "center_speed_delta": center_speed_delta,
            },
        ))

    if recovery_delta is not None and recovery_delta < -_relative_threshold(baseline_metrics.get("speed_recovery_center_to_exit"), 0.12, 0.25):
        sev = min(1.0, 0.30 + abs(recovery_delta) / max(1.0, abs(exit_speed_ref or 1.0)) * 7.0)
        issues.append(_issue(
            "weak_center_exit_recovery",
            "weak center-off recovery — middle-to-exit speed is not building",
            sev,
            0.70,
            "Open the wheel sooner so the car can build speed off the corner.",
            {
                "speed_recovery_delta": recovery_delta,
                "exit_speed_delta": exit_speed_delta,
            },
        ))

    if pickup_delta is not None and pickup_delta < -0.06 and (excess_exit_steer or excess_center_steer) and slower_exit:
        issues.append(_issue(
            "early_throttle_exit_scrub",
            "early throttle with the wheel still loaded",
            min(1.0, 0.42 + abs(pickup_delta) + min(0.30, abs(exit_speed_delta or 0.0) / max(1.0, abs(exit_speed_ref or 1.0)) * 5.0)),
            0.74,
            "Wait until the wheel starts opening before throttle, then drive off cleanly.",
            {
                "throttle_pickup_delta": pickup_delta,
                "exit_steering_delta": exit_steer_delta,
                "exit_speed_delta": exit_speed_delta,
            },
        ))

    if pickup_delta is not None and pickup_delta > 0.06 and slower_exit and not excess_center_steer:
        issues.append(_issue(
            "late_throttle_under_commitment",
            "late throttle pickup",
            min(1.0, 0.35 + abs(pickup_delta) + min(0.30, abs(exit_speed_delta or 0.0) / max(1.0, abs(exit_speed_ref or 1.0)) * 4.0)),
            0.70,
            "Trust the center earlier; once the wheel is opening, pick up throttle sooner.",
            {
                "throttle_pickup_delta": pickup_delta,
                "exit_speed_delta": exit_speed_delta,
                "center_steering_delta": center_steer_delta,
            },
        ))

    if entry_speed_delta is not None and center_speed_delta is not None and entry_speed_delta > 0 and slower_center and excess_center_steer:
        issues.append(_issue(
            "entry_overdrive",
            "overdriving entry — charging the corner and paying for it in the middle",
            min(1.0, 0.40 + min(0.30, abs(center_speed_delta) / max(1.0, abs(center_speed_ref or 1.0)) * 6.0)),
            0.72,
            "Back up entry so the car can rotate without grinding speed through the middle.",
            {
                "entry_speed_delta": entry_speed_delta,
                "center_speed_delta": center_speed_delta,
                "center_steering_delta": center_steer_delta,
            },
        ))

    if lift_delta is not None and lift_delta > 0.08 and slower_center:
        issues.append(_issue(
            "extra_lift_duration",
            "extra lift duration",
            min(1.0, 0.30 + abs(lift_delta)),
            0.66,
            "Make the lift cleaner and shorter; roll out smoothly, then get back to rolling speed.",
            {
                "lift_duration_delta": lift_delta,
                "center_speed_delta": center_speed_delta,
            },
        ))

    if lane.get("supported") and lane.get("baseline_delta") == "lower" and slower_exit:
        issues.append(_issue(
            "exit_pinch",
            "pinching exit — holding the car too low instead of letting it open up",
            min(1.0, 0.38 + min(0.35, abs(exit_speed_delta or 0.0) / max(1.0, abs(exit_speed_ref or 1.0)) * 5.0)),
            min(0.70, float(lane.get("confidence") or 0.0) + 0.10),
            "Let it wash up — let the car drift wider on exit instead of holding it too tight.",
            {
                "lane_baseline_delta": lane.get("baseline_delta"),
                "exit_speed_delta": exit_speed_delta,
                "lane_phrase": lane.get("phrase"),
            },
        ))

    if turn_time_delta is not None and turn_time_delta > 0.0 and not issues:
        issues.append(_issue(
            "turn_time_loss_unclear",
            "turn time loss",
            min(1.0, 0.25 + min(0.40, turn_time_delta / max(0.5, baseline_metrics.get("turn_time") or 1.0))),
            0.48,
            "There is time loss here, but the current channels do not isolate one clean oval cause yet.",
            {"turn_time_delta": turn_time_delta},
        ))

    issues.sort(key=lambda i: (i.severity * max(0.15, i.confidence)), reverse=True)
    return [asdict(i) for i in issues]


def _build_summary(primary: Optional[Dict[str, Any]], lane: Dict[str, Any], confidence: float) -> Tuple[str, str]:
    if not primary:
        return (
            "Oval comparison is available, but no single high-confidence loss pattern stands out yet.",
            "Keep the wheel calm through center and build throttle only as the car starts to open up.",
        )

    label = primary.get("label") or primary.get("code") or "oval loss"
    cue = primary.get("cue") or "Clean up the center — use less wheel and protect exit momentum."
    lane_phrase = ""
    if lane.get("supported") and lane.get("phrase"):
        lane_phrase = " " + str(lane.get("phrase"))

    if confidence >= 0.68:
        summary = f"Main oval loss: {label}.{lane_phrase}"
    elif confidence >= 0.45:
        summary = f"Likely oval loss: {label}, but confidence is moderate.{lane_phrase}"
    else:
        summary = f"Possible oval loss: {label}. The available channels are limited, so treat this as a coaching lead."
    return summary.strip(), str(cue)


# ---------------------------------------------------------------------------
# Public packet builders
# ---------------------------------------------------------------------------

def build_oval_semantic_packet(
    driver_segment: Any,
    baseline_segment: Any,
    *,
    turn_number: Optional[int] = None,
    turn_name: str = "",
    track_width_m: Optional[float] = None,
    car_width_m: float = 1.9,
    lane_count: Optional[int] = None,
    tire_stress_history: Optional[Sequence[Dict[str, Any]]] = None,
    tire_wear_data: Optional[Dict[str, Any]] = None,
    extra_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build an oval-only semantic comparison packet.

    This is the main integration point for later passes. It is safe to call only
    when Valor's effective course mode is Oval. It makes no road-course changes.
    """
    driver_metrics = compute_oval_segment_metrics(driver_segment)
    baseline_metrics = compute_oval_segment_metrics(baseline_segment)
    deltas = compare_metric_dict(driver_metrics, baseline_metrics)
    confidence, honesty = oval_metric_confidence(driver_metrics, baseline_metrics)

    lane = estimate_oval_lane(
        driver_segment,
        baseline_segment=baseline_segment,
        track_width_m=track_width_m,
        car_width_m=car_width_m,
        lane_count=lane_count,
    )
    if not lane.get("supported"):
        honesty.append("Lane calls are degraded because validated lateral position/track-width data is unavailable.")
    elif float(lane.get("confidence") or 0.0) < 0.60:
        honesty.append("Lane estimate is approximate; Valor should phrase line advice without exact lane certainty.")

    tire_stress = compute_oval_tire_stress_trend(
        driver_metrics,
        baseline_metrics,
        history_metrics=tire_stress_history,
        lane=lane,
        tire_wear_data=tire_wear_data,
    )
    for msg in tire_stress.get("honesty") or []:
        honesty.append(str(msg))

    issues = interpret_oval_issues(driver_metrics, baseline_metrics, lane=lane)
    primary = issues[0] if issues else None
    summary, cue = _build_summary(primary, lane, confidence)

    if driver_metrics.get("brake_usage_fraction") is None:
        honesty.append("Brake usage channel unavailable; oval advice will not assume braking mattered.")
    elif (driver_metrics.get("brake_usage_fraction") or 0.0) < 0.02 and (baseline_metrics.get("brake_usage_fraction") or 0.0) < 0.02:
        honesty.append("This segment appears no-brake from the available traces; braking advice should stay suppressed unless later evidence changes.")

    packet = OvalSemanticPacket(
        mode="oval",
        turn_number=safe_int(turn_number, None),
        turn_name=str(turn_name or ""),
        confidence=confidence,
        primary_issue=primary,
        issues=issues,
        metrics=driver_metrics,
        baseline_metrics=baseline_metrics,
        deltas=deltas,
        lane=lane,
        tire_stress=tire_stress,
        summary=summary,
        coaching_cue=cue,
        honesty=list(dict.fromkeys(honesty)),
    )
    if extra_context:
        payload = asdict(packet)
        payload["extra_context"] = dict(extra_context)
        return payload
    return asdict(packet)


def compare_oval_turn(*args: Any, **kwargs: Any) -> Dict[str, Any]:
    """Alias kept intentionally simple for future controller integration."""
    return build_oval_semantic_packet(*args, **kwargs)


def _oval_radio_where_phrase(packet: Dict[str, Any]) -> str:
    """Small language helper: WHERE only. No math or threshold changes."""
    turn = str(packet.get("turn_name") or "").strip()
    primary = packet.get("primary_issue") if isinstance(packet.get("primary_issue"), dict) else {}
    code = str(primary.get("code") or "").lower()
    if not turn:
        return ""
    if "entry" in code or "momentum_bleed_entry" in code:
        return f"{turn} entry."
    if "exit" in code or "recovery" in code or "throttle" in code or "pinch" in code:
        return f"{turn} exit."
    if "center" in code or "scrub" in code:
        return f"{turn} center."
    return f"{turn}."


def summarize_oval_packet_for_radio(packet: Dict[str, Any], max_sentences: int = 2) -> str:
    """Create a short radio-safe phrase from an oval semantic packet."""
    if not packet:
        return "I do not have enough oval data for a clean read yet."
    where = _oval_radio_where_phrase(packet)
    summary = str(packet.get("summary") or "").strip()
    cue = str(packet.get("coaching_cue") or "").strip()
    tire = packet.get("tire_stress") if isinstance(packet.get("tire_stress"), dict) else {}
    tire_line = ""
    if tire and tire.get("supported") and tire.get("trend") == "building" and float(tire.get("confidence") or 0.0) >= 0.45:
        tire_line = str(tire.get("summary") or "").strip()
    if max_sentences <= 1:
        core = summary or tire_line or cue or "Keep the car free through center — use less wheel and let it roll."
        return f"{where} {core}".strip() if where else core
    parts = [p for p in (summary, tire_line, cue) if p]
    if parts:
        core = " ".join(parts[:max(1, int(max_sentences))])
        return f"{where} {core}".strip() if where else core
    fallback = "Keep the wheel calm through center and protect exit momentum."
    return f"{where} {fallback}".strip() if where else fallback


__all__ = [
    "OvalLaneEstimate",
    "OvalIssue",
    "OvalTireStressPacket",
    "OvalSemanticPacket",
    "compute_oval_segment_metrics",
    "compare_metric_dict",
    "oval_metric_confidence",
    "estimate_oval_lane",
    "compute_oval_tire_stress_trend",
    "compute_oval_tire_stress_from_segments",
    "OvalTireStressTracker",
    "interpret_oval_issues",
    "build_oval_semantic_packet",
    "compare_oval_turn",
    "summarize_oval_packet_for_radio",
]