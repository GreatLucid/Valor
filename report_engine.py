"""
VALOR REPORT ENGINE — TEAM HUB INTERACTIVE REPORTS

Builds local, printable HTML reports for Team Hub comparison work.
The report is intentionally browser-native: no CDN, no external JS, no cloud calls.
"""
from __future__ import annotations

import html
import json
import math
import os
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

try:
    import pandas as pd
except Exception:  # pragma: no cover
    pd = None

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None


class ValorReportEngine:
    """Printable + interactive report builder.

    Compatibility contract kept:
    - ValorReportEngine(config=None)
    - generate_team_report(context, output_path="") -> dict

    New optional dependencies:
    - baseline_engine: used to load .valorbase.zip trace packs.
    - app: used only for official Valor baseline / geometry context when passed
      by ValorTeamHubController.
    """

    INPUT_COLORS = {
        "speed": "#ffcc66",
        "brake": "#ff3b5f",
        "throttle": "#2ee08f",
        "steering": "#7dd3fc",
        "timing": "#ffffff",
    }
    DRIVER_A = {"key": "A", "name": "Comparison A", "color": "#b18cff", "soft": "rgba(177,140,255,.18)"}
    DRIVER_B = {"key": "B", "name": "Comparison B", "color": "#20d9ff", "soft": "rgba(32,217,255,.18)"}

    def __init__(self, config=None, baseline_engine=None, app=None):
        self.config = config
        self.baseline_engine = baseline_engine
        self.app = app
        self.report_dir = self._runtime_path("reports")
        try:
            os.makedirs(self.report_dir, exist_ok=True)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Small helpers
    # ------------------------------------------------------------------
    def _runtime_path(self, rel: str) -> str:
        try:
            runtime_path = getattr(self.config, "runtime_path", None)
            if callable(runtime_path):
                return runtime_path(rel)
        except Exception:
            pass
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "Valor Sim Racing", "Valor", rel)

    @staticmethod
    def _safe_float(value, default=None):
        try:
            if value in [None, "", "--", "Unknown", "Unavailable", "None"]:
                return default
            out = float(value)
            if not math.isfinite(out):
                return default
            return out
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
        sec = ValorReportEngine._safe_float(value, None)
        if sec is None or sec <= 0:
            return "--"
        mins = int(sec // 60)
        rem = sec - mins * 60
        return f"{mins}:{rem:06.3f}" if mins else f"{rem:.3f}"

    @staticmethod
    def _esc(value):
        return html.escape(str(value if value is not None else ""))

    @staticmethod
    def _slug(value, fallback="report"):
        text = str(value or fallback).strip().lower()
        text = re.sub(r"[^a-z0-9_.-]+", "_", text).strip("_")
        return text or fallback

    @staticmethod
    def _norm_id(value: Any) -> str:
        return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())

    @staticmethod
    def _wrap_delta(a: float, b: float) -> float:
        d = float(a) - float(b)
        while d > 0.5:
            d -= 1.0
        while d < -0.5:
            d += 1.0
        return d

    @staticmethod
    def _dist_pct(start: float, end: float) -> float:
        d = float(end) - float(start)
        return d if d >= 0 else d + 1.0

    @staticmethod
    def _in_span(pct: float, start: float, end: float) -> bool:
        pct = float(pct) % 1.0
        start = float(start) % 1.0
        end = float(end) % 1.0
        if end >= start:
            return start <= pct <= end
        return pct >= start or pct <= end

    @classmethod
    def _phase_in_span(cls, pct: Optional[float], start: float, end: float) -> Optional[float]:
        if pct is None:
            return None
        span = cls._dist_pct(start, end)
        if span <= 1e-9:
            return None
        return max(0.0, min(1.0, cls._dist_pct(start, float(pct) % 1.0) / span))

    @classmethod
    def _fmt_pct(cls, value, digits=1, suffix="%") -> str:
        v = cls._safe_float(value, None)
        if v is None:
            return "--"
        if abs(v - round(v)) < 0.05:
            return f"{int(round(v))}{suffix}"
        return f"{v:.{digits}f}{suffix}"

    @classmethod
    def _fmt_lappct(cls, value) -> str:
        v = cls._safe_float(value, None)
        if v is None:
            return "--"
        return f"{(v % 1.0) * 100.0:.1f}% lap"

    @classmethod
    def _fmt_delta_pct(cls, value) -> str:
        v = cls._safe_float(value, None)
        if v is None:
            return "--"
        sign = "+" if v >= 0 else ""
        return f"{sign}{v:.1f}% lap"

    @classmethod
    def _fmt_speed(cls, value) -> str:
        v = cls._safe_float(value, None)
        return "--" if v is None else f"{v:.1f} mph"

    @classmethod
    def _fmt_deg(cls, value) -> str:
        v = cls._safe_float(value, None)
        return "--" if v is None else f"{v:.1f}°"

    # ------------------------------------------------------------------
    # Data normalization/loading
    # ------------------------------------------------------------------
    def _normalize_trace_df(self, df):
        if pd is None or df is None or not hasattr(df, "columns") or getattr(df, "empty", True):
            return None
        try:
            if self.baseline_engine is not None and hasattr(self.baseline_engine, "normalize_trace_df"):
                out = self.baseline_engine.normalize_trace_df(df)
            else:
                out = df.copy()
                col_map = {}
                for col in list(out.columns):
                    c = str(col or "").strip()
                    cl = c.lower().replace(" ", "_").replace("-", "_")
                    compact = re.sub(r"[^a-z0-9]", "", cl)
                    if compact in {"lapdistpct", "lapdist", "lapdistancepct", "lapdistancepercent", "pct"} or re.search(r"(lap.*dist|dist.*pct|lap.*pct)", cl):
                        col_map[col] = "lap_dist_pct"
                    elif re.search(r"speed|velocity|mph|kph", cl):
                        col_map[col] = "speed"
                    elif re.search(r"brake|brk", cl):
                        col_map[col] = "brake"
                    elif re.search(r"throttle|gas|thr", cl):
                        col_map[col] = "throttle"
                    elif re.search(r"steeringwheelangle|steering|steer|wheel.*angle|angle.*steer", compact):
                        col_map[col] = "steering"
                    elif compact in {"x", "worldx", "posx", "positionx", "trackx", "carx"}:
                        col_map[col] = "x"
                    elif compact in {"y", "worldy", "posy", "positiony", "tracky", "cary"}:
                        col_map[col] = "y"
                    elif re.search(r"gear", cl):
                        col_map[col] = "gear"
                    elif re.search(r"rpm", cl):
                        col_map[col] = "rpm"
                if col_map:
                    out = out.rename(columns=col_map)
            if out is None or getattr(out, "empty", True):
                return None
            out = out.loc[:, ~out.columns.duplicated()].copy()
            if "lap_dist_pct" not in out.columns:
                return None
            for col in ["lap_dist_pct", "speed", "brake", "throttle", "steering", "x", "y"]:
                if col in out.columns:
                    out[col] = pd.to_numeric(out[col], errors="coerce")
            out = out.dropna(subset=["lap_dist_pct"]).copy()
            if out.empty:
                return None
            if float(out["lap_dist_pct"].max(skipna=True) or 0.0) > 2.0:
                mx = float(out["lap_dist_pct"].max(skipna=True) or 1.0)
                out["lap_dist_pct"] = out["lap_dist_pct"] / mx
            out["lap_dist_pct"] = out["lap_dist_pct"].astype(float) % 1.0
            if "speed" in out.columns:
                mx = float(out["speed"].max(skipna=True) or 0.0)
                if 0 < mx < 110:
                    out["speed"] = out["speed"] * 2.23694
                elif 180 < mx < 380:
                    out["speed"] = out["speed"] * 0.621371
            for col in ["brake", "throttle"]:
                if col in out.columns:
                    mx = float(out[col].max(skipna=True) or 0.0)
                    if 0.0 < mx <= 1.05:
                        out[col] = out[col] * 100.0
                    out[col] = out[col].clip(lower=0.0, upper=100.0)
            if "steering" in out.columns:
                try:
                    mx_abs = float(out["steering"].abs().max(skipna=True) or 0.0)
                    if 0 < mx_abs <= 6.5:
                        out["steering"] = out["steering"].apply(lambda v: math.degrees(float(v)) if pd.notna(v) else v)
                    out["steering"] = out["steering"].clip(lower=-540.0, upper=540.0)
                except Exception:
                    pass
            out = out.sort_values("lap_dist_pct").drop_duplicates(subset=["lap_dist_pct"], keep="first").reset_index(drop=True)
            return out
        except Exception:
            return None

    def _detect_binary_channel(self, df, col: str) -> bool:
        try:
            if df is None or col not in df.columns:
                return False
            vals = pd.to_numeric(df[col], errors="coerce").dropna()
            if len(vals) < 20:
                return False
            rounded = sorted(set(int(round(float(v) / 5.0) * 5) for v in vals.sample(min(len(vals), 600), random_state=1)))
            # 0/100 only means it is an on/off switch, not measured pressure.
            nonzero = [v for v in rounded if abs(v) > 2]
            return bool(len(rounded) <= 3 and (not nonzero or max(nonzero) >= 95))
        except Exception:
            return False

    def _load_pack_item(self, row: Dict[str, Any]) -> Dict[str, Any]:
        row = dict(row or {})
        path = str(row.get("file_path") or row.get("path") or row.get("pack_path") or "").strip()
        manifest = dict(row)
        df = None
        turns = []
        if path and os.path.exists(path) and self.baseline_engine is not None and hasattr(self.baseline_engine, "load_pack"):
            loaded = self.baseline_engine.load_pack(path)
            if loaded.get("ok"):
                manifest.update(loaded.get("manifest") or {})
                manifest.setdefault("file_path", path)
                df = loaded.get("trace_df")
                turns = loaded.get("turn_profiles") or []
        return self._make_item(
            key=str(row.get("baseline_id") or row.get("baselineId") or row.get("pack_id") or row.get("packId") or row.get("_id") or path or uuid.uuid4()),
            label=str(row.get("display_name") or row.get("label") or row.get("baseline_slot") or row.get("slot") or row.get("driver_name") or "Team Baseline"),
            driver=str(row.get("driver_name") or row.get("driverName") or manifest.get("driver_name") or "Driver"),
            source=str(row.get("source") or manifest.get("source") or "team"),
            lap_time=self._safe_float(row.get("lap_time_seconds") or manifest.get("lap_time_seconds"), None),
            df=df,
            manifest=manifest,
            turn_profiles=turns,
        )

    def _make_item(self, *, key: str, label: str, driver: str, source: str, lap_time, df, manifest=None, turn_profiles=None) -> Dict[str, Any]:
        df = self._normalize_trace_df(df)
        flags = {
            "brake_binary": self._detect_binary_channel(df, "brake") if df is not None else False,
            "throttle_binary": self._detect_binary_channel(df, "throttle") if df is not None else False,
        }
        lap_display = self._fmt_time(lap_time)
        nice = label
        if lap_display != "--" and lap_display not in nice:
            nice = f"{nice} {lap_display}"
        return {
            "key": str(key or uuid.uuid4()),
            "label": nice,
            "driver": str(driver or label or "Driver"),
            "source": str(source or "baseline"),
            "lap_time_seconds": lap_time,
            "lap_time_display": lap_display,
            "df": df,
            "manifest": dict(manifest or {}),
            "turn_profiles": [dict(t) for t in (turn_profiles or []) if isinstance(t, dict)],
            "flags": flags,
        }

    def _official_item(self, context: Dict[str, Any]) -> Dict[str, Any]:
        runtime = context.get("_runtime") or {}
        df = runtime.get("official_trace_df")
        if df is None and self.app is not None:
            try:
                combo = str(getattr(self.app, "current_combo_key", "") or "")
                rel = (getattr(self.app, "baselines", {}) or {}).get(combo)
                path = self.app._resource_path(rel) if rel and hasattr(self.app, "_resource_path") else ""
                if path and os.path.exists(path) and pd is not None:
                    df = pd.read_csv(path)
            except Exception:
                df = None
        lap_time = runtime.get("official_lap_time_seconds")
        if lap_time is None and self.app is not None:
            lap_time = self._parse_time(getattr(self.app, "optimal_lap_time_str", ""))
        turns = runtime.get("turn_profiles") or []
        return self._make_item(
            key="VALOR_OFFICIAL",
            label="Valor Official Baseline",
            driver="Valor Official",
            source="valor_official",
            lap_time=lap_time,
            df=df,
            manifest={"source": "valor_official", "driver_name": "Valor Official"},
            turn_profiles=turns,
        )

    @staticmethod
    def _parse_time(value) -> Optional[float]:
        try:
            text = str(value or "").strip()
            if not text or text.lower() == "unavailable":
                return None
            if ":" in text:
                a, b = text.split(":", 1)
                return int(a) * 60.0 + float(b)
            return float(text)
        except Exception:
            return None

    def _baseline_choices(self, context: Dict[str, Any]) -> List[Dict[str, Any]]:
        choices = [self._official_item(context)]
        for row in context.get("active_baselines") or []:
            if isinstance(row, dict):
                item = self._load_pack_item(row)
                choices.append(item)
        return choices

    def _selection_blob(self, context: Dict[str, Any], report_inputs: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        src = {}
        for blob in [context.get("report_inputs"), context.get("report"), report_inputs]:
            if isinstance(blob, dict):
                src.update(blob)
        return src

    def _select_item_pair(self, context: Dict[str, Any], choices: List[Dict[str, Any]], report_inputs: Optional[Dict[str, Any]] = None):
        sel = self._selection_blob(context, report_inputs)
        a_req = (
            sel.get("comparison_a") or sel.get("compare_a") or sel.get("report_compare_a")
            or sel.get("a") or sel.get("comparisonA") or sel.get("comparison_a_id")
        )
        b_req = (
            sel.get("comparison_b") or sel.get("compare_b") or sel.get("report_compare_b")
            or sel.get("b") or sel.get("comparisonB") or sel.get("comparison_b_id")
        )

        def fastest_team_item():
            team_items = [c for c in choices if c.get("key") != "VALOR_OFFICIAL"]
            if not team_items:
                return choices[0]
            def k(item):
                sec = self._safe_float(item.get("lap_time_seconds"), None)
                return sec if sec is not None and sec > 0 else 999999.0
            return sorted(team_items, key=k)[0]

        def match(req, default_idx):
            if req in [None, ""]:
                return choices[min(default_idx, max(0, len(choices)-1))]
            raw = str(req or "").strip()
            r = self._norm_id(raw)
            if r in {"valorofficial", "valorofficialbaseline", "valorbaseline", "officialvalorbaseline", "valor", "official", "valorofficialbaseline"}:
                return choices[0]
            if r in {"fastestteambaseline", "fastestteam", "teamfastest", "fastest"}:
                return fastest_team_item()

            # Exact ID matching first. Report UI sends baseline IDs, not labels;
            # this prevents stale/fuzzy label matching from selecting the same two rows.
            for item in choices:
                manifest = item.get("manifest", {}) if isinstance(item.get("manifest"), dict) else {}
                exact_probes = [
                    item.get("key"), manifest.get("pack_id"), manifest.get("baseline_id"),
                    manifest.get("baselineId"), manifest.get("packId"), manifest.get("cloud_id"),
                    manifest.get("cloudId"), manifest.get("file_id"), manifest.get("fileId"),
                    manifest.get("_id"), manifest.get("id"), manifest.get("file_path"),
                ]
                if any(r and r == self._norm_id(p) for p in exact_probes):
                    return item

            # Then exact visible label/driver/lap matches.
            for item in choices:
                probes = [item.get("label"), item.get("driver"), item.get("source"), item.get("lap_time_display")]
                if any(r and r == self._norm_id(p) for p in probes):
                    return item

            # Last-resort fuzzy label match for older report UI builds.
            for item in choices:
                probes = [item.get("label"), item.get("driver"), item.get("lap_time_display")]
                if any(r and r in self._norm_id(p) for p in probes if p):
                    return item
            return choices[min(default_idx, max(0, len(choices)-1))]

        a = match(a_req, 0)
        b = match(b_req, 1 if len(choices) > 1 else 0)
        if len(choices) > 1 and a.get("key") == b.get("key"):
            # Only auto-separate when the user did not explicitly request the same row twice.
            if not (a_req and b_req and self._norm_id(a_req) == self._norm_id(b_req)):
                b = choices[1] if choices[0].get("key") == a.get("key") else choices[0]
        return a, b

    # ------------------------------------------------------------------
    # Track map / turns
    # ------------------------------------------------------------------
    def _runtime_geometry_points(self, context: Dict[str, Any]) -> List[Dict[str, float]]:
        runtime = context.get("_runtime") or {}
        points = runtime.get("geometry_points") or runtime.get("track_geometry_points") or []
        if not points and self.app is not None:
            try:
                fn = getattr(self.app, "_build_overlay_map_geometry_points", None)
                if callable(fn):
                    points = fn(max_points=620)
            except Exception:
                points = []
        if not points:
            df = runtime.get("track_geometry_df")
            if df is None and self.app is not None:
                try:
                    fn = getattr(self.app, "_resolve_map_geometry", None)
                    if callable(fn):
                        df = fn()
                except Exception:
                    df = None
            if df is not None and hasattr(df, "columns") and all(c in df.columns for c in ["lap_dist_pct", "x", "y"]):
                try:
                    work = df[["lap_dist_pct", "x", "y"]].copy().dropna()
                    if len(work) > 620 and np is not None:
                        work = work.iloc[np.linspace(0, len(work)-1, 620).astype(int)]
                    points = [{"p": float(r.lap_dist_pct) % 1.0, "x": float(r.x), "y": float(r.y)} for r in work.itertuples(index=False)]
                except Exception:
                    points = []
        out = []
        for p in points or []:
            if not isinstance(p, dict):
                continue
            pp = self._safe_float(p.get("p", p.get("lap_dist_pct")), None)
            x = self._safe_float(p.get("x"), None)
            y = self._safe_float(p.get("y"), None)
            if pp is None or x is None or y is None:
                continue
            out.append({"p": pp % 1.0, "x": x, "y": y})
        out = sorted(out, key=lambda r: r["p"])
        return out

    def _geometry_from_items(self, *items) -> List[Dict[str, float]]:
        """Fallback real-map source from selected baseline traces.

        If the Team Hub registry geometry is unavailable but a selected baseline
        pack contains x/y coordinates, use that trace as the map centerline. This
        keeps reports from falling back to the generic circle when a pack carries
        real Data Manager/iRacing position channels.
        """
        for item in items:
            try:
                df = (item or {}).get("df") if isinstance(item, dict) else None
                if df is None or getattr(df, "empty", True) or not hasattr(df, "columns"):
                    continue
                if not all(c in df.columns for c in ["lap_dist_pct", "x", "y"]):
                    continue
                work = df[["lap_dist_pct", "x", "y"]].copy().dropna()
                if len(work) < 20:
                    continue
                if len(work) > 720 and np is not None:
                    work = work.iloc[np.linspace(0, len(work)-1, 720).astype(int)]
                pts = []
                for r in work.itertuples(index=False):
                    try:
                        pts.append({"p": float(r.lap_dist_pct) % 1.0, "x": float(r.x), "y": float(r.y)})
                    except Exception:
                        pass
                if len(pts) >= 20:
                    return sorted(pts, key=lambda r: r["p"])
            except Exception:
                pass
        return []

    def _svg_geometry(self, points: List[Dict[str, float]]) -> List[Dict[str, float]]:
        if not points:
            # fallback: simple oval-ish lap map, still pct-correct
            out = []
            for i in range(180):
                a = (i / 180.0) * math.tau
                out.append({"p": i / 180.0, "x": 500 + math.cos(a) * 360, "y": 350 + math.sin(a) * 235})
            return out
        xs = [p["x"] for p in points]
        ys = [p["y"] for p in points]
        x_min, x_max = min(xs), max(xs)
        y_min, y_max = min(ys), max(ys)
        tw = max(1e-9, x_max - x_min)
        th = max(1e-9, y_max - y_min)
        pad = 52
        max_w, max_h = 1000 - pad * 2, 700 - pad * 2
        scale = min(max_w / tw, max_h / th)
        cx = 500 - ((x_min + x_max) / 2.0) * scale
        cy = 350 + ((y_min + y_max) / 2.0) * scale  # + because we draw -y below
        out = []
        for p in points:
            out.append({"p": round(float(p["p"]) % 1.0, 6), "x": round(float(p["x"]) * scale + cx, 3), "y": round((-float(p["y"])) * scale + cy, 3)})
        return out

    def _point_at_pct(self, geom: List[Dict[str, float]], pct: Optional[float]) -> Dict[str, float]:
        if not geom:
            return {"x": 500.0, "y": 350.0}
        p = 0.0 if pct is None else float(pct) % 1.0
        rows = sorted(geom, key=lambda r: r["p"])
        prev = rows[-1]
        for cur in rows:
            if cur["p"] >= p:
                p0 = prev["p"]
                p1 = cur["p"]
                if p1 < p0:
                    p1 += 1.0
                pp = p
                if pp < p0:
                    pp += 1.0
                span = max(1e-9, p1 - p0)
                t = max(0.0, min(1.0, (pp - p0) / span))
                return {"x": prev["x"] + (cur["x"] - prev["x"]) * t, "y": prev["y"] + (cur["y"] - prev["y"]) * t}
            prev = cur
        return {"x": rows[-1]["x"], "y": rows[-1]["y"]}

    def _turn_profiles(self, context: Dict[str, Any], item_a: Dict[str, Any], item_b: Dict[str, Any]) -> List[Dict[str, Any]]:
        runtime = context.get("_runtime") or {}
        candidates = [
            runtime.get("turn_profiles"),
            getattr(getattr(self.app, "analyzer", None), "active_turn_profiles", None) if self.app is not None else None,
            item_a.get("turn_profiles"),
            item_b.get("turn_profiles"),
        ]
        for turns in candidates:
            rows = []
            for i, t in enumerate(turns or []):
                if not isinstance(t, dict):
                    continue
                start = self._safe_float(t.get("start"), None)
                end = self._safe_float(t.get("end"), None)
                if start is None or end is None:
                    continue
                name = str(t.get("name") or t.get("turn_name") or t.get("label") or f"Turn {i+1}").strip()
                rows.append({
                    "idx": len(rows),
                    "name": name,
                    "start": start % 1.0,
                    "end": end % 1.0,
                    "apex": self._safe_float(t.get("apex_center", t.get("apex")), None),
                    "raw": dict(t),
                })
            if rows:
                return rows
        return [{"idx": i, "name": f"Turn {i+1}", "start": i/12.0, "end": (i+1)/12.0, "apex": (i+0.5)/12.0, "raw": {}} for i in range(12)]

    # ------------------------------------------------------------------
    # Metrics
    # ------------------------------------------------------------------
    def _segment(self, df, start: float, end: float):
        if pd is None or df is None or getattr(df, "empty", True) or "lap_dist_pct" not in df.columns:
            return None
        try:
            work = df.copy()
            pct = work["lap_dist_pct"].astype(float) % 1.0
            if end >= start:
                seg = work[(pct >= start) & (pct <= end)].copy()
                seg["_sort_pct"] = seg["lap_dist_pct"].astype(float) % 1.0
            else:
                seg = work[(pct >= start) | (pct <= end)].copy()
                seg["_sort_pct"] = seg["lap_dist_pct"].astype(float).apply(lambda x: (x % 1.0) if (x % 1.0) >= start else (x % 1.0) + 1.0)
            if seg.empty:
                return None
            return seg.sort_values("_sort_pct").reset_index(drop=True)
        except Exception:
            return None

    def _approach_segment(self, df, prev_end: float, turn_start: float):
        return self._segment(df, prev_end, turn_start)

    def _row_pct(self, row) -> Optional[float]:
        try:
            return float(row.get("lap_dist_pct")) % 1.0
        except Exception:
            return None

    def _row_value(self, row, col: str, default=None):
        try:
            v = row.get(col, default)
            return self._safe_float(v, default)
        except Exception:
            return default

    def _first_after_index(self, seg, start_idx: int, predicate):
        if seg is None:
            return None
        try:
            for i in range(max(0, int(start_idx)), len(seg)):
                row = seg.iloc[i]
                if predicate(row):
                    return i, row
        except Exception:
            pass
        return None

    def _metrics_for_item(self, item: Dict[str, Any], turn: Dict[str, Any], prev_end: float) -> Dict[str, Any]:
        df = item.get("df")
        start, end = float(turn["start"]), float(turn["end"])
        seg = self._segment(df, start, end)
        app = self._approach_segment(df, float(prev_end) % 1.0, start)
        flags = item.get("flags") or {}
        out = {
            "driver": item.get("driver"),
            "label": item.get("label"),
            "has_trace": bool(seg is not None and len(seg) >= 2),
            "no_brake": True,
            "no_lift": False,
        }
        if seg is None or len(seg) < 2:
            return out

        # Brake
        if "brake" in seg.columns:
            try:
                brake_vals = pd.to_numeric(seg["brake"], errors="coerce").fillna(0.0)
                peak = float(brake_vals.max())
                peak_idx = int(brake_vals.idxmax()) if hasattr(brake_vals, "idxmax") else 0
                # after reset_index, idx equals row index most of the time; guard it.
                if peak_idx not in seg.index:
                    peak_idx = int(brake_vals.to_numpy().argmax())
                peak_row = seg.loc[peak_idx]
                brake_threshold = 5.0
                binary = bool(flags.get("brake_binary"))
                if peak >= brake_threshold:
                    out["no_brake"] = False
                    out["brake_binary"] = binary
                    out["peak_brake_value"] = peak
                    out["peak_brake_pct"] = self._row_pct(peak_row)
                    release_threshold = 3.0 if not binary else 2.0
                    found = self._first_after_index(seg, list(seg.index).index(peak_idx) if peak_idx in seg.index else 0, lambda r: self._safe_float(r.get("brake"), 0.0) <= release_threshold)
                    if found:
                        _i, rel_row = found
                        out["brake_release_pct"] = self._row_pct(rel_row)
                    else:
                        out["brake_release_pct"] = self._row_pct(seg.iloc[-1])
            except Exception:
                pass

        # Throttle
        if "throttle" in seg.columns:
            try:
                thr = pd.to_numeric(seg["throttle"], errors="coerce").fillna(0.0).clip(0, 100)
                min_thr = float(thr.min())
                max_thr = float(thr.max())
                start_thr = float(thr.iloc[0]) if len(thr) else 0.0
                out["min_throttle"] = min_thr
                out["max_throttle"] = max_thr
                if min_thr >= 92.0 and start_thr >= 92.0:
                    out["no_lift"] = True
                    out["throttle_note"] = "Stayed full throttle"
                else:
                    min_pos = int(thr.to_numpy().argmin())
                    pickup_threshold = max(8.0, min(85.0, min_thr + 8.0))
                    found_pickup = self._first_after_index(seg, min_pos, lambda r: self._safe_float(r.get("throttle"), 0.0) >= pickup_threshold)
                    if found_pickup:
                        pickup_idx, pickup_row = found_pickup
                        out["throttle_pickup_pct"] = self._row_pct(pickup_row)
                        out["throttle_pickup_value"] = self._safe_float(pickup_row.get("throttle"), None)
                        found_full = self._first_after_index(seg, pickup_idx, lambda r: self._safe_float(r.get("throttle"), 0.0) >= 95.0)
                        if found_full:
                            _fidx, full_row = found_full
                            out["full_throttle_pct"] = self._row_pct(full_row)
                        elif max_thr >= 90.0:
                            max_idx = int(thr.to_numpy().argmax())
                            out["full_throttle_pct"] = self._row_pct(seg.iloc[max_idx])
            except Exception:
                pass

        # Speed: min in corner and top speed on approach to the braking/turn-in zone.
        if "speed" in seg.columns:
            try:
                sp = pd.to_numeric(seg["speed"], errors="coerce").dropna()
                if len(sp):
                    out["min_speed"] = float(sp.min())
                    min_row = seg.loc[sp.idxmin()] if sp.idxmin() in seg.index else seg.iloc[int(sp.to_numpy().argmin())]
                    out["min_speed_pct"] = self._row_pct(min_row)
            except Exception:
                pass
        speed_source = app if app is not None and len(app) >= 2 else seg
        if speed_source is not None and "speed" in speed_source.columns:
            try:
                sp2 = pd.to_numeric(speed_source["speed"], errors="coerce").dropna()
                if len(sp2):
                    out["top_speed"] = float(sp2.max())
                    top_row = speed_source.loc[sp2.idxmax()] if sp2.idxmax() in speed_source.index else speed_source.iloc[int(sp2.to_numpy().argmax())]
                    out["top_speed_pct"] = self._row_pct(top_row)
            except Exception:
                pass

        # Steering: peak absolute steering and unwind point.
        if "steering" in seg.columns:
            try:
                st = pd.to_numeric(seg["steering"], errors="coerce").dropna()
                if len(st):
                    abs_st = st.abs()
                    peak_abs = float(abs_st.max())
                    if peak_abs >= 2.0:
                        peak_idx = abs_st.idxmax()
                        peak_row = seg.loc[peak_idx] if peak_idx in seg.index else seg.iloc[int(abs_st.to_numpy().argmax())]
                        peak_val = float(peak_row.get("steering"))
                        out["peak_steering"] = peak_val
                        out["peak_steering_abs"] = abs(peak_val)
                        out["peak_steering_pct"] = self._row_pct(peak_row)
                        try:
                            peak_pos = list(seg.index).index(peak_idx) if peak_idx in seg.index else int(abs_st.to_numpy().argmax())
                        except Exception:
                            peak_pos = 0
                        unwind_threshold = max(2.0, peak_abs * 0.28)
                        found_unwind = self._first_after_index(seg, peak_pos, lambda r: abs(self._safe_float(r.get("steering"), 0.0)) <= unwind_threshold)
                        if found_unwind:
                            _ui, unwind_row = found_unwind
                            out["steering_unwind_pct"] = self._row_pct(unwind_row)
                            out["steering_unwind_value"] = self._safe_float(unwind_row.get("steering"), None)
            except Exception:
                pass

        # Turn segment timing if session_time is available.
        if "session_time" in seg.columns:
            try:
                t0 = self._safe_float(seg.iloc[0].get("session_time"), None)
                t1 = self._safe_float(seg.iloc[-1].get("session_time"), None)
                if t0 is not None and t1 is not None and 0 < (t1 - t0) < 120:
                    out["turn_time"] = t1 - t0
            except Exception:
                pass
        return out

    def _build_comparison(self, item_a, item_b, turns):
        rows = []
        prev_end = turns[-1]["end"] if turns else 0.0
        for idx, turn in enumerate(turns):
            a = self._metrics_for_item(item_a, turn, prev_end)
            b = self._metrics_for_item(item_b, turn, prev_end)
            row = {"idx": idx, "turn": turn, "a": a, "b": b}
            # Deltas: positive means A value/timing is greater/later/faster than B.
            def delta_val(key):
                av = self._safe_float(a.get(key), None)
                bv = self._safe_float(b.get(key), None)
                return None if av is None or bv is None else av - bv
            def delta_pct(key):
                av = self._safe_float(a.get(key), None)
                bv = self._safe_float(b.get(key), None)
                return None if av is None or bv is None else self._wrap_delta(av, bv) * 100.0
            row["deltas"] = {
                "peak_brake": delta_val("peak_brake_value"),
                "brake_release": delta_pct("brake_release_pct"),
                "throttle_pickup": delta_pct("throttle_pickup_pct"),
                "full_throttle": delta_pct("full_throttle_pct"),
                "top_speed": delta_val("top_speed"),
                "min_speed": delta_val("min_speed"),
                "peak_steering": delta_val("peak_steering_abs"),
                "steering_unwind": delta_pct("steering_unwind_pct"),
                "turn_time": delta_val("turn_time"),
            }
            rows.append(row)
            prev_end = turn["end"]
        return rows

    def _marker(self, geom, driver_key, mode, event, turn_idx, pct, label, value=None):
        if pct is None:
            return None
        pt = self._point_at_pct(geom, pct)
        return {
            "driver": driver_key,
            "mode": mode,
            "event": event,
            "turn": int(turn_idx),
            "pct": round(float(pct) % 1.0, 6),
            "x": round(float(pt["x"]), 2),
            "y": round(float(pt["y"]), 2),
            "label": str(label or event),
            "value": str(value or ""),
        }

    def _build_markers(self, geom, comparison_rows):
        markers = []
        for row in comparison_rows:
            idx = row["idx"]
            for driver_key, met in [("A", row["a"]), ("B", row["b"])]:
                if not met.get("no_brake"):
                    label = "Peak Brake"
                    val = "Brake active" if met.get("brake_binary") else self._fmt_pct(met.get("peak_brake_value"))
                    m = self._marker(geom, driver_key, "brake", "peak_brake", idx, met.get("peak_brake_pct"), label, val)
                    if m: markers.append(m)
                    m = self._marker(geom, driver_key, "brake", "brake_release", idx, met.get("brake_release_pct"), "Brake Release", self._fmt_lappct(met.get("brake_release_pct")))
                    if m: markers.append(m)
                if met.get("throttle_pickup_pct") is not None:
                    m = self._marker(geom, driver_key, "throttle", "throttle_pickup", idx, met.get("throttle_pickup_pct"), "Throttle Starts", self._fmt_pct(met.get("throttle_pickup_value")))
                    if m: markers.append(m)
                if met.get("full_throttle_pct") is not None and not met.get("no_lift"):
                    m = self._marker(geom, driver_key, "throttle", "full_throttle", idx, met.get("full_throttle_pct"), "Full Throttle", self._fmt_lappct(met.get("full_throttle_pct")))
                    if m: markers.append(m)
                if met.get("top_speed_pct") is not None:
                    m = self._marker(geom, driver_key, "speed", "top_speed", idx, met.get("top_speed_pct"), "Approach Top Speed", self._fmt_speed(met.get("top_speed")))
                    if m: markers.append(m)
                if met.get("min_speed_pct") is not None:
                    m = self._marker(geom, driver_key, "speed", "min_speed", idx, met.get("min_speed_pct"), "Minimum Speed", self._fmt_speed(met.get("min_speed")))
                    if m: markers.append(m)
                if met.get("peak_steering_pct") is not None:
                    m = self._marker(geom, driver_key, "steering", "peak_steering", idx, met.get("peak_steering_pct"), "Peak Steering", self._fmt_deg(met.get("peak_steering")))
                    if m: markers.append(m)
                if met.get("steering_unwind_pct") is not None:
                    m = self._marker(geom, driver_key, "steering", "steering_unwind", idx, met.get("steering_unwind_pct"), "Steering Unwind", self._fmt_lappct(met.get("steering_unwind_pct")))
                    if m: markers.append(m)
        return markers

    def _trace_payload(self, item: Dict[str, Any]) -> List[Dict[str, Any]]:
        df = item.get("df")
        if pd is None or df is None or getattr(df, "empty", True) or "lap_dist_pct" not in df.columns:
            return []
        try:
            cols = ["lap_dist_pct"] + [c for c in ["speed", "brake", "throttle", "steering"] if c in df.columns]
            work = df[cols].copy().dropna(subset=["lap_dist_pct"])
            if len(work) > 900 and np is not None:
                work = work.iloc[np.linspace(0, len(work)-1, 900).astype(int)]
            out = []
            for r in work.itertuples(index=False):
                row = {"pct": round(float(getattr(r, "lap_dist_pct")) % 1.0, 6)}
                for c in ["speed", "brake", "throttle", "steering"]:
                    if c in work.columns:
                        v = self._safe_float(getattr(r, c), None)
                        if v is not None:
                            row[c] = round(v, 4)
                out.append(row)
            return out
        except Exception:
            return []

    def _human_table_rows(self, rows: List[Dict[str, Any]]) -> str:
        out = []
        for row in rows:
            t = row["turn"]["name"]
            a, b, d = row["a"], row["b"], row["deltas"]
            def cell(primary, secondary, delta, good_unit=""):
                return f"<td><div class='a-line'>{self._esc(primary)}</div><div class='b-line'>{self._esc(secondary)}</div><div class='delta-line'>{self._esc(delta)}</div></td>"
            peak_a = "No brake" if a.get("no_brake") else ("Brake active" if a.get("brake_binary") else self._fmt_pct(a.get("peak_brake_value")))
            peak_b = "No brake" if b.get("no_brake") else ("Brake active" if b.get("brake_binary") else self._fmt_pct(b.get("peak_brake_value")))
            peak_d = "Δ --" if d.get("peak_brake") is None else f"Δ {d['peak_brake']:+.1f}%"
            br_a = "No brake zone" if a.get("no_brake") else self._fmt_lappct(a.get("brake_release_pct"))
            br_b = "No brake zone" if b.get("no_brake") else self._fmt_lappct(b.get("brake_release_pct"))
            br_d = "Δ --" if d.get("brake_release") is None else f"Δ {d['brake_release']:+.1f}% lap"
            th_a = "No lift / stayed full" if a.get("no_lift") else self._fmt_lappct(a.get("throttle_pickup_pct"))
            th_b = "No lift / stayed full" if b.get("no_lift") else self._fmt_lappct(b.get("throttle_pickup_pct"))
            th_d = "Δ --" if d.get("throttle_pickup") is None else f"Δ {d['throttle_pickup']:+.1f}% lap"
            ft_a = "Already full" if a.get("no_lift") else self._fmt_lappct(a.get("full_throttle_pct"))
            ft_b = "Already full" if b.get("no_lift") else self._fmt_lappct(b.get("full_throttle_pct"))
            ft_d = "Δ --" if d.get("full_throttle") is None else f"Δ {d['full_throttle']:+.1f}% lap"
            speed_d = "Δ --" if d.get("top_speed") is None else f"Δ {d['top_speed']:+.1f} mph"
            min_d = "Δ --" if d.get("min_speed") is None else f"Δ {d['min_speed']:+.1f} mph"
            steer_d = "Δ --" if d.get("peak_steering") is None else f"Δ {d['peak_steering']:+.1f}°"
            out.append("<tr>" +
                       f"<th>{self._esc(t)}</th>" +
                       cell(peak_a, peak_b, peak_d) +
                       cell(br_a, br_b, br_d) +
                       cell(th_a, th_b, th_d) +
                       cell(ft_a, ft_b, ft_d) +
                       cell(self._fmt_speed(a.get("top_speed")), self._fmt_speed(b.get("top_speed")), speed_d) +
                       cell(self._fmt_speed(a.get("min_speed")), self._fmt_speed(b.get("min_speed")), min_d) +
                       cell(self._fmt_deg(a.get("peak_steering")), self._fmt_deg(b.get("peak_steering")), steer_d) +
                       "</tr>")
        return "\n".join(out)

    # ------------------------------------------------------------------
    # Main generation
    # ------------------------------------------------------------------
    def generate_team_report(self, context: Dict[str, Any], *, output_path: str = "", report_inputs: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        context = dict(context or {})
        team = context.get("team_name") or "Valor Team"
        session = context.get("track_session_name") or "Track Session"
        report_id = "report_" + uuid.uuid4().hex[:10]

        choices = self._baseline_choices(context)
        item_a, item_b = self._select_item_pair(context, choices, report_inputs)
        sel_blob = self._selection_blob(context, report_inputs)
        report_type_label = str(sel_blob.get("report_type") or sel_blob.get("type") or "Visual Input Map").strip() or "Visual Input Map"

        missing = []
        for label, item in (("Comparison A", item_a), ("Comparison B", item_b)):
            df = item.get("df")
            if df is None or getattr(df, "empty", True):
                missing.append(f"{label} ({item.get('label') or item.get('driver') or item.get('key')})")
        if missing and not ("summary" in report_type_label.lower() and len(choices) > 0):
            return {
                "ok": False,
                "error": "Report cannot generate accurate telemetry because trace data is missing for: " + ", ".join(missing) + ". Sync Team, choose a baseline with a local/cloud .valorbase.zip pack, or confirm the Valor Official baseline exists for this combo.",
                "missing_traces": missing,
            }

        if not output_path:
            a_slug = self._slug(item_a.get("label") or item_a.get("key") or "a")[:42]
            b_slug = self._slug(item_b.get("label") or item_b.get("key") or "b")[:42]
            output_path = os.path.join(
                self.report_dir,
                f"{self._slug(team)}_{self._slug(session)}_{self._slug(report_type_label)}_{a_slug}_vs_{b_slug}_{report_id}.html"
            )
        turns = self._turn_profiles(context, item_a, item_b)
        raw_geom = self._runtime_geometry_points(context)
        if not raw_geom:
            raw_geom = self._geometry_from_items(item_a, item_b)
        geom = self._svg_geometry(raw_geom)
        comparison_rows = self._build_comparison(item_a, item_b, turns)
        markers = self._build_markers(geom, comparison_rows)
        trace_a = self._trace_payload(item_a)
        trace_b = self._trace_payload(item_b)

        runtime = context.get("_runtime") or {}
        track_label = runtime.get("human_track_name") or context.get("track_name") or context.get("track_key") or "Track"
        car_label = runtime.get("car_name") or context.get("car_name") or context.get("car_key") or context.get("combo_key") or "Car / combo"

        report_data = {
            "team": team,
            "session": session,
            "goal": context.get("goal") or "",
            "track": track_label,
            "car": car_label,
            "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
            "driverA": {"label": item_a.get("label"), "driver": item_a.get("driver"), "lap": item_a.get("lap_time_display"), "color": self.DRIVER_A["color"]},
            "driverB": {"label": item_b.get("label"), "driver": item_b.get("driver"), "lap": item_b.get("lap_time_display"), "color": self.DRIVER_B["color"]},
            "geometry": geom,
            "turns": [{"idx": t["idx"], "name": t["name"], "start": round(t["start"], 6), "end": round(t["end"], 6), "apex": None if t.get("apex") is None else round(float(t.get("apex")) % 1.0, 6)} for t in turns],
            "markers": markers,
            "comparison": [self._json_safe_row(r) for r in comparison_rows],
            "traces": {"A": trace_a, "B": trace_b},
            "inputColors": self.INPUT_COLORS,
            "warnings": list(context.get("report_warnings") or []) + self._report_data_warnings(context, item_a, item_b, raw_geom, turns),
            "source": {
                "offlineContext": bool((context.get("_runtime") or {}).get("offline_context")),
                "scope": (context.get("_runtime") or {}).get("report_scope") or "team_hub",
            },
        }
        data_json = json.dumps(report_data, ensure_ascii=False, separators=(",", ":"), default=str)
        table_rows = self._human_table_rows(comparison_rows)
        choices_rows = "".join(f"<option>{self._esc(c.get('label'))}</option>" for c in choices)

        html_doc = self._interactive_html(
            data_json=data_json,
            table_rows=table_rows,
            choices_rows=choices_rows,
            title=f"{team} — {session}",
        )
        try:
            os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
            with open(output_path, "w", encoding="utf-8") as f:
                f.write(html_doc)
            return {"ok": True, "report_id": report_id, "path": output_path, "type": "interactive_input_map", "team_name": team, "track_session_name": session}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "path": output_path}


    def _report_data_warnings(self, context: Dict[str, Any], item_a: Dict[str, Any], item_b: Dict[str, Any], raw_geom, turns) -> List[str]:
        warnings = []
        runtime = context.get("_runtime") or {}
        if not raw_geom:
            warnings.append("Track map geometry was not found in the local registry; map is using a percentage-based fallback shape.")
        if not turns:
            warnings.append("Turn profiles were not found for this combo; report is using fallback turn windows.")
        if item_a.get("flags", {}).get("brake_binary") or item_b.get("flags", {}).get("brake_binary"):
            warnings.append("One selected trace has binary brake data, so brake is shown as active/off instead of exact pressure percentage.")
        # Pandas DataFrames cannot be used directly in boolean expressions.
        # V4.3: use an explicit empty/None check so offline reports do not crash
        # with: "The truth value of a DataFrame is ambiguous."
        official_df = runtime.get("official_trace_df")
        official_missing = (official_df is None) or bool(getattr(official_df, "empty", False))
        if official_missing and (item_a.get("key") == "VALOR_OFFICIAL" or item_b.get("key") == "VALOR_OFFICIAL"):
            warnings.append("Valor Official baseline trace was not found offline for this combo.")
        return warnings

    def _json_safe_row(self, row: Dict[str, Any]) -> Dict[str, Any]:
        def clean(v):
            if isinstance(v, dict):
                return {k: clean(val) for k, val in v.items() if k != "raw"}
            if isinstance(v, list):
                return [clean(x) for x in v]
            if isinstance(v, float):
                return round(v, 6) if math.isfinite(v) else None
            return v
        return clean(row)

    def _interactive_html(self, *, data_json: str, table_rows: str, choices_rows: str, title: str) -> str:
        # Static HTML/JS. No external resources. SVG/canvas are created from embedded JSON.
        return f"""<!doctype html>
<html><head><meta charset='utf-8'><meta http-equiv='Cache-Control' content='no-store, no-cache, must-revalidate, max-age=0'><meta http-equiv='Pragma' content='no-cache'><meta name='viewport' content='width=device-width, initial-scale=1'>
<title>{self._esc(title)} — Valor Interactive Report</title>
<style>
:root {{ --bg:#05080f; --panel:#0d1320; --panel2:#121a2a; --line:#263246; --text:#edf5ff; --muted:#91a3bd; --ghost:#617187; --a:#b18cff; --b:#20d9ff; --brake:#ff3b5f; --rel:#ffb347; --thr:#2ee08f; --full:#30a2ff; --speed:#ffcc66; --steer:#7dd3fc; }}
* {{ box-sizing:border-box; }} body {{ margin:0; background:var(--bg); color:var(--text); font-family:Segoe UI,Arial,sans-serif; }}
.page {{ padding:26px; max-width:1760px; margin:0 auto; }} .hero {{ border:1px solid var(--line); border-radius:22px; background:linear-gradient(135deg,#121a2c,#070a12); padding:24px; }}
h1 {{ margin:0; font-size:30px; letter-spacing:.04em; }} h2 {{ margin:28px 0 12px; color:#22d3ee; font-size:16px; letter-spacing:.18em; text-transform:uppercase; }}
.sub {{ color:var(--muted); margin-top:8px; line-height:1.5; }} .cards {{ display:grid; grid-template-columns:repeat(4,minmax(180px,1fr)); gap:12px; margin-top:18px; }}
.card {{ background:var(--panel); border:1px solid var(--line); border-radius:14px; padding:14px; }} .label {{ color:var(--ghost); text-transform:uppercase; font-size:11px; letter-spacing:.14em; }} .value {{ margin-top:6px; font-size:18px; font-weight:700; }}
.controls {{ display:flex; flex-wrap:wrap; gap:10px; align-items:center; margin:18px 0; padding:12px; background:var(--panel); border:1px solid var(--line); border-radius:16px; position:sticky; top:0; z-index:5; }}
.group {{ display:flex; align-items:center; gap:6px; flex-wrap:wrap; padding-right:10px; border-right:1px solid var(--line); }} .group:last-child {{ border-right:0; }}
button, select {{ background:#10192a; color:var(--text); border:1px solid #334057; border-radius:10px; padding:8px 10px; font-weight:700; cursor:pointer; }} button:hover {{ border-color:#5c789f; }} button.active {{ border-color:#22d3ee; box-shadow:0 0 0 1px #22d3ee55 inset; }}
button.a.active {{ border-color:var(--a); color:var(--a); }} button.b.active {{ border-color:var(--b); color:var(--b); }}
.layout {{ display:grid; grid-template-columns:minmax(620px,1.55fr) minmax(360px,.65fr); gap:18px; }} .map-card,.side-card,.graph-card {{ background:var(--panel); border:1px solid var(--line); border-radius:18px; padding:16px; }}
.map-wrap {{ width:100%; min-height:680px; border-radius:16px; overflow:hidden; background:#050910; border:1px solid #1b2738; }} svg {{ width:100%; height:680px; display:block; user-select:none; cursor:grab; }} svg.dragging {{ cursor:grabbing; }}
.track-base {{ fill:none; stroke:#1e314c; stroke-width:18; stroke-linecap:round; stroke-linejoin:round; opacity:.95; }} .track-inner {{ fill:none; stroke:#07111e; stroke-width:10; stroke-linecap:round; stroke-linejoin:round; }} .track-center {{ fill:none; stroke:#375579; stroke-width:2; stroke-linecap:round; stroke-dasharray:6 12; opacity:.55; }}
.turn-dot {{ fill:#111827; stroke:#5f7292; stroke-width:2; }} .turn-dot.selected {{ stroke:#22d3ee; stroke-width:5; fill:#06141c; }} .turn-label {{ fill:#dbeafe; font-size:15px; font-weight:900; paint-order:stroke; stroke:#02050a; stroke-width:5px; }}
.marker .stem {{ stroke-width:3; opacity:.9; }} .marker .driver-ring-a {{ stroke:var(--a); stroke-width:6; fill:#05080f; }} .marker .driver-ring-b {{ stroke:var(--b); stroke-width:6; fill:#05080f; }} .marker .event-fill {{ stroke:#07111e; stroke-width:1.5; }}
.marker text {{ font-size:17px; font-weight:900; paint-order:stroke; stroke:#02050a; stroke-width:5px; }} .marker .value-text {{ font-size:15px; font-weight:800; }} .label-pill {{ fill:rgba(5,8,15,.82); stroke:rgba(255,255,255,.15); stroke-width:1; }}
.legend {{ display:flex; flex-wrap:wrap; gap:8px; margin-top:12px; color:var(--muted); }} .chip {{ border:1px solid var(--line); border-radius:999px; padding:6px 10px; font-size:12px; }}
.side-card h3,.graph-card h3 {{ margin:0 0 8px; color:#ffb74a; letter-spacing:.12em; text-transform:uppercase; font-size:13px; }} .detail {{ color:var(--muted); line-height:1.55; }} .detail strong {{ color:var(--text); }}
.statgrid {{ display:grid; grid-template-columns:1fr 1fr; gap:8px; margin-top:12px; }} .stat {{ background:#08111d; border:1px solid #1d2a3d; border-radius:12px; padding:10px; }} .a-line {{ color:var(--a); font-weight:800; }} .b-line {{ color:var(--b); font-weight:800; }} .delta-line {{ color:#f8fafc; font-size:12px; margin-top:3px; }}
.graph-card {{ margin-top:18px; }} canvas {{ width:100%; height:460px; background:#050910; border:1px solid #1b2738; border-radius:14px; }}
table {{ width:100%; border-collapse:collapse; background:var(--panel); border:1px solid var(--line); border-radius:16px; overflow:hidden; }} th,td {{ border-bottom:1px solid var(--line); padding:12px; vertical-align:top; text-align:left; }} thead th {{ color:#ffb74a; font-size:11px; letter-spacing:.12em; text-transform:uppercase; }} tbody th {{ color:#f8fafc; min-width:90px; }}
.footer {{ color:var(--ghost); font-size:12px; margin:28px 0; }} .warn {{ color:#ffcc66; }}
@media print {{ .controls {{ display:none; }} body {{ background:white; color:#111; }} .page {{ max-width:none; padding:12px; }} .hero,.card,.map-card,.side-card,.graph-card,table {{ background:white; border-color:#999; }} svg {{ height:560px; }} .map-wrap, canvas {{ background:white; }} .track-inner {{ stroke:#f5f5f5; }} .track-base {{ stroke:#bbb; }} .track-center {{ stroke:#777; }} .label,.sub,.detail,.footer {{ color:#333; }} h2,.value,tbody th {{ color:#111; }} }}
</style></head><body><div class='page'>
<div class='hero'><div class='label'>VALOR TEAM HUB / INTERACTIVE INPUT MAP</div><h1>Driver comparison report</h1><div class='sub'>Explore one input layer at a time. Zoom, pan, select turns, then print the exact current view with the full comparison table below.</div><div id='warnBox' class='sub warn'></div><div class='cards'><div class='card'><div class='label'>Comparison A / Purple</div><div class='value' id='heroA'></div></div><div class='card'><div class='label'>Comparison B / Cyan</div><div class='value' id='heroB'></div></div><div class='card'><div class='label'>Track</div><div class='value' id='heroTrack'></div></div><div class='card'><div class='label'>Car / Combo</div><div class='value' id='heroCar'></div></div></div></div>
<div class='controls'>
  <div class='group'><span class='label'>Map layer</span><button data-mode='brake' class='mode active'>Brake</button><button data-mode='throttle' class='mode'>Throttle</button><button data-mode='speed' class='mode'>Speed</button><button data-mode='steering' class='mode'>Steering</button><button data-mode='timing' class='mode'>Timing</button></div>
  <div class='group'><span class='label'>Drivers</span><button id='toggleA' class='a active'>A</button><button id='toggleB' class='b active'>B</button></div>
  <div class='group'><span class='label'>Turns</span><select id='turnSelect'><option value='all'>All turns</option></select><button id='focusTurn'>Focus selected</button></div>
  <div class='group'><span class='label'>Labels</span><select id='labelMode'><option value='full'>Full labels</option><option value='compact'>Compact</option><option value='markers'>Markers only</option></select></div>
  <div class='group'><button id='zoomIn'>Zoom in</button><button id='zoomOut'>Zoom out</button><button id='resetView'>Reset view</button><button onclick='window.print()'>Print current view</button></div>
</div>
<div class='layout'><div class='map-card'><h2>Track map input overlay</h2><div class='map-wrap'><svg id='mapSvg' viewBox='0 0 1000 700' preserveAspectRatio='xMidYMid meet'></svg></div><div class='legend'><span class='chip' style='color:var(--a)'>Purple outline = Comparison A</span><span class='chip' style='color:var(--b)'>Cyan outline = Comparison B</span><span class='chip' style='color:var(--brake)'>Red = Peak Brake</span><span class='chip' style='color:var(--rel)'>Orange = Brake Release</span><span class='chip' style='color:var(--thr)'>Green = Throttle Starts</span><span class='chip' style='color:var(--full)'>Blue = Full Throttle</span><span class='chip' style='color:var(--speed)'>Yellow = Speed</span><span class='chip' style='color:var(--steer)'>Light Blue = Steering</span></div></div>
<div><div class='side-card'><h3>Selected turn detail</h3><div id='detail' class='detail'>Choose a turn or click a marker.</div></div><div class='side-card' style='margin-top:18px'><h3>Readable map rules</h3><div class='detail'>Brake markers are hidden when the turn has no meaningful brake zone. Full-throttle turns are labeled as no-lift instead of pretending there was a throttle pickup.</div></div></div></div>
<div class='graph-card'><h3>Dynamic horizontal telemetry graphs</h3><div class='controls' style='position:static;margin:0 0 12px;padding:8px'><div class='group'><span class='label'>Graph inputs</span><button data-input='speed' class='ginput active'>Speed</button><button data-input='brake' class='ginput active'>Brake</button><button data-input='throttle' class='ginput active'>Throttle</button><button data-input='steering' class='ginput active'>Steering</button></div></div><canvas id='teleCanvas' width='1400' height='520'></canvas></div>
<h2>Every turn — exact input comparison</h2><table><thead><tr><th>Turn</th><th>Peak Brake</th><th>Brake Released</th><th>Throttle Starts</th><th>Full Throttle</th><th>Approach Top Speed</th><th>Minimum Speed</th><th>Peak Steering</th></tr></thead><tbody>{table_rows}</tbody></table>
<div class='footer'>Generated by Valor Team Hub. Report source choices available in this session: <select>{choices_rows}</select></div>
</div>
<script id='reportData' type='application/json'>{data_json}</script>
<script>
const DATA = JSON.parse(document.getElementById('reportData').textContent);
const NS = 'http://www.w3.org/2000/svg';
const svg = document.getElementById('mapSvg');
let state = {{ mode:'brake', showA:true, showB:true, turn:'all', labelMode:'full', viewBox:{{x:0,y:0,w:1000,h:700}}, dragging:false, dragStart:null, selectedMarker:null, graphInputs:new Set(['speed','brake','throttle','steering']) }};
const eventStyle = {{ peak_brake:{{fill:'var(--brake)',shape:'circle'}}, brake_release:{{fill:'var(--rel)',shape:'square'}}, throttle_pickup:{{fill:'var(--thr)',shape:'tri'}}, full_throttle:{{fill:'var(--full)',shape:'diamond'}}, top_speed:{{fill:'var(--speed)',shape:'hex'}}, min_speed:{{fill:'var(--speed)',shape:'circle'}}, peak_steering:{{fill:'var(--steer)',shape:'star'}}, steering_unwind:{{fill:'var(--steer)',shape:'square'}} }};
document.getElementById('heroA').textContent = DATA.driverA.label || 'Comparison A';
document.getElementById('heroB').textContent = DATA.driverB.label || 'Comparison B';
document.getElementById('heroTrack').textContent = DATA.track || '--';
document.getElementById('heroCar').textContent = DATA.car || '--';
const warnBox = document.getElementById('warnBox'); if (DATA.warnings && DATA.warnings.length) {{ warnBox.innerHTML = 'Report data notes: ' + DATA.warnings.map(x => String(x)).join(' · '); }} else {{ warnBox.textContent = 'Offline report context loaded: selected Team Hub session, baseline traces, turn profiles, and track map registry.'; }}
const turnSelect = document.getElementById('turnSelect'); DATA.turns.forEach(t=>{{ const o=document.createElement('option'); o.value=String(t.idx); o.textContent=t.name; turnSelect.appendChild(o); }});
function setViewBox(){{ svg.setAttribute('viewBox', `${{state.viewBox.x}} ${{state.viewBox.y}} ${{state.viewBox.w}} ${{state.viewBox.h}}`); }}
function pathD(points){{ return points.map((p,i)=>(i?'L':'M')+p.x.toFixed(1)+' '+p.y.toFixed(1)).join(' '); }}
function clearSvg(){{ while(svg.firstChild) svg.removeChild(svg.firstChild); }}
function add(tag, attrs, parent=svg){{ const el=document.createElementNS(NS, tag); for(const [k,v] of Object.entries(attrs||{{}})) el.setAttribute(k,v); parent.appendChild(el); return el; }}
function markerVisible(m){{ if(m.mode!==state.mode) return false; if(state.turn!=='all' && String(m.turn)!==String(state.turn)) return false; if(m.driver==='A' && !state.showA) return false; if(m.driver==='B' && !state.showB) return false; return true; }}
function eventLabel(m){{ if(state.labelMode==='markers') return ''; if(state.labelMode==='compact') return (m.event==='peak_brake'?'PB':m.event==='brake_release'?'BR':m.event==='throttle_pickup'?'T+':m.event==='full_throttle'?'T100':m.event==='top_speed'?'Top':m.event==='min_speed'?'Min':m.event==='peak_steering'?'Steer':'Unwind') + (m.value?' '+m.value:''); return m.label + (m.value?' '+m.value:''); }}
function shape(g,m){{ const st=eventStyle[m.event]||{{fill:'#fff',shape:'circle'}}; const cls=m.driver==='A'?'driver-ring-a':'driver-ring-b'; const r=10; if(st.shape==='square') add('rect',{{x:m.x-r,y:m.y-r,width:r*2,height:r*2,rx:4,class:cls}},g); else if(st.shape==='diamond') add('rect',{{x:m.x-r,y:m.y-r,width:r*2,height:r*2,transform:`rotate(45 ${{m.x}} ${{m.y}})`,class:cls}},g); else if(st.shape==='tri') add('polygon',{{points:`${{m.x}},${{m.y-r-2}} ${{m.x-r-2}},${{m.y+r}} ${{m.x+r+2}},${{m.y+r}}`,class:cls}},g); else if(st.shape==='hex') add('polygon',{{points:`${{m.x-r}},${{m.y}} ${{m.x-r/2}},${{m.y-r}} ${{m.x+r/2}},${{m.y-r}} ${{m.x+r}},${{m.y}} ${{m.x+r/2}},${{m.y+r}} ${{m.x-r/2}},${{m.y+r}}`,class:cls}},g); else if(st.shape==='star') add('text',{{x:m.x,y:m.y+7,'text-anchor':'middle',fill:st.fill,'font-size':28,'font-weight':900}},g).textContent='✦'; else add('circle',{{cx:m.x,cy:m.y,r:r,class:cls}},g); add('circle',{{cx:m.x,cy:m.y,r:6,fill:st.fill,class:'event-fill'}},g); }}
function addMarker(m,ord){{ const g=add('g',{{class:'marker',tabindex:'0'}}); const driverColor=m.driver==='A'?'var(--a)':'var(--b)'; const dir=m.driver==='A'?-1:1; const offY=((ord%4)-1.5)*18; const lx=m.x + dir*(34 + (ord%3)*14); const ly=m.y + offY; add('line',{{x1:m.x,y1:m.y,x2:lx-8*dir,y2:ly,stroke:driverColor,class:'stem'}},g); shape(g,m); const txt=eventLabel(m); if(txt){{ const t=add('text',{{x:lx,y:ly,fill:driverColor,'text-anchor':dir<0?'end':'start'}},g); t.textContent=txt; const v=add('text',{{x:lx,y:ly+18,fill:driverColor,'text-anchor':dir<0?'end':'start',class:'value-text'}},g); v.textContent=(m.driver==='A'?'A':'B')+' • '+DATA.turns[m.turn].name; }} g.addEventListener('click',()=>{{ state.turn=String(m.turn); turnSelect.value=state.turn; state.selectedMarker=m; renderAll(); }}); }}
function renderMap(){{ clearSvg(); setViewBox(); const d=pathD(DATA.geometry); add('path',{{d, class:'track-base'}}); add('path',{{d, class:'track-inner'}}); add('path',{{d, class:'track-center'}}); DATA.turns.forEach(t=>{{ const p=pointAt(t.apex ?? midPct(t.start,t.end)); const sel=(state.turn!=='all' && String(t.idx)===String(state.turn)); add('circle',{{cx:p.x,cy:p.y,r:sel?11:6,class:'turn-dot'+(sel?' selected':'')}}); const tx=add('text',{{x:p.x+12,y:p.y-12,class:'turn-label'}}); tx.textContent=t.name.replace('Turn ','T'); }}); const visible=DATA.markers.filter(markerVisible); visible.forEach((m,i)=>addMarker(m,i)); }}
function midPct(s,e){{ let d=e-s; if(d<0)d+=1; return (s+d/2)%1; }}
function pointAt(pct){{ const arr=DATA.geometry; if(!arr.length) return {{x:500,y:350}}; pct=((pct%1)+1)%1; let prev=arr[arr.length-1]; for(const cur of arr){{ let p0=prev.p, p1=cur.p, pp=pct; if(p1<p0)p1+=1; if(pp<p0)pp+=1; if(pp<=p1){{ const t=(pp-p0)/Math.max(1e-9,p1-p0); return {{x:prev.x+(cur.x-prev.x)*t,y:prev.y+(cur.y-prev.y)*t}}; }} prev=cur; }} return arr[arr.length-1]; }}
function zoom(factor,cx=500,cy=350){{ const vb=state.viewBox; const nx=cx-(cx-vb.x)*factor, ny=cy-(cy-vb.y)*factor; state.viewBox={{x:nx,y:ny,w:vb.w*factor,h:vb.h*factor}}; renderMap(); }}
svg.addEventListener('wheel',e=>{{ e.preventDefault(); const pt=svg.createSVGPoint(); pt.x=e.clientX; pt.y=e.clientY; const p=pt.matrixTransform(svg.getScreenCTM().inverse()); zoom(e.deltaY<0?.82:1.22,p.x,p.y); }},{{passive:false}});
svg.addEventListener('mousedown',e=>{{ state.dragging=true; svg.classList.add('dragging'); state.dragStart={{x:e.clientX,y:e.clientY,vb:{{...state.viewBox}}}}; }});
window.addEventListener('mousemove',e=>{{ if(!state.dragging)return; const scaleX=state.viewBox.w/svg.clientWidth, scaleY=state.viewBox.h/svg.clientHeight; state.viewBox.x=state.dragStart.vb.x-(e.clientX-state.dragStart.x)*scaleX; state.viewBox.y=state.dragStart.vb.y-(e.clientY-state.dragStart.y)*scaleY; setViewBox(); }});
window.addEventListener('mouseup',()=>{{ state.dragging=false; svg.classList.remove('dragging'); }});
function focusSelectedTurn(){{ if(state.turn==='all') return; const t=DATA.turns[Number(state.turn)]; const p=pointAt(t.apex ?? midPct(t.start,t.end)); state.viewBox={{x:p.x-210,y:p.y-145,w:420,h:290}}; renderMap(); }}
function resetView(){{ state.viewBox={{x:0,y:0,w:1000,h:700}}; renderMap(); }}
function renderDetail(){{ const detail=document.getElementById('detail'); if(state.turn==='all'){{ detail.innerHTML='Showing <strong>all turns</strong>. Pick a turn to see exact driver values and deltas. Use the map layer buttons to keep the map readable.'; return; }} const row=DATA.comparison.find(r=>String(r.idx)===String(state.turn)); if(!row) return; function v(x,f=''){{ return (x===null||x===undefined)?'--':x; }} const a=row.a,b=row.b,d=row.deltas; detail.innerHTML=`<strong>${{row.turn.name}}</strong><div class='statgrid'><div class='stat'><div class='label'>A Peak Brake</div><div class='a-line'>${{a.no_brake?'No brake':(a.brake_binary?'Brake active':fmt(a.peak_brake_value,'%'))}}</div></div><div class='stat'><div class='label'>B Peak Brake</div><div class='b-line'>${{b.no_brake?'No brake':(b.brake_binary?'Brake active':fmt(b.peak_brake_value,'%'))}}</div></div><div class='stat'><div class='label'>A Throttle</div><div class='a-line'>${{a.no_lift?'No lift / stayed full':pct(a.throttle_pickup_pct)}}</div></div><div class='stat'><div class='label'>B Throttle</div><div class='b-line'>${{b.no_lift?'No lift / stayed full':pct(b.throttle_pickup_pct)}}</div></div><div class='stat'><div class='label'>Approach top speed</div><div class='a-line'>A ${{mph(a.top_speed)}}</div><div class='b-line'>B ${{mph(b.top_speed)}}</div></div><div class='stat'><div class='label'>Peak steering</div><div class='a-line'>A ${{deg(a.peak_steering)}}</div><div class='b-line'>B ${{deg(b.peak_steering)}}</div></div></div>`; }}
function fmt(v,suf=''){{ if(v===null||v===undefined) return '--'; return (Math.abs(v-Math.round(v))<.05?Math.round(v):v.toFixed(1))+suf; }} function pct(v){{ return v===null||v===undefined?'--':(v*100).toFixed(1)+'% lap'; }} function mph(v){{ return v===null||v===undefined?'--':Number(v).toFixed(1)+' mph'; }} function deg(v){{ return v===null||v===undefined?'--':Number(v).toFixed(1)+'°'; }}
function selectedSpans(){{ if(state.turn==='all') return DATA.turns.map(t=>[t.start,t.end]); const t=DATA.turns[Number(state.turn)]; return [[t.start,t.end]]; }}
function inAnySpan(p,spans){{ return spans.some(([s,e])=> e>=s ? p>=s&&p<=e : p>=s||p<=e); }}
function renderGraph(){{ const c=document.getElementById('teleCanvas'); const ctx=c.getContext('2d'); const W=c.width,H=c.height; ctx.clearRect(0,0,W,H); ctx.fillStyle='#050910'; ctx.fillRect(0,0,W,H); const inputs=[...state.graphInputs]; if(!inputs.length) return; const spans=selectedSpans(); const traces={{A:DATA.traces.A.filter(r=>inAnySpan(r.pct,spans)),B:DATA.traces.B.filter(r=>inAnySpan(r.pct,spans))}}; const all=[...traces.A,...traces.B]; if(!all.length){{ ctx.fillStyle='#91a3bd'; ctx.font='22px Segoe UI'; ctx.fillText('No trace data available for selected view.',40,80); return; }} let pcts=all.map(r=>r.pct); let minP=Math.min(...pcts), maxP=Math.max(...pcts); if(state.turn==='all'){{minP=0;maxP=1}} if(maxP-minP<.002) maxP=minP+.01; const padL=92,padR=28,padT=34,padB=28; const laneH=(H-padT-padB)/inputs.length; ctx.font='18px Segoe UI'; inputs.forEach((inp,idx)=>{{ const y0=padT+idx*laneH, y1=y0+laneH-20; ctx.strokeStyle='#1b2738'; ctx.strokeRect(padL,y0,W-padL-padR,y1-y0); ctx.fillStyle=DATA.inputColors[inp]||'#fff'; ctx.font='bold 20px Segoe UI'; ctx.fillText(inp.toUpperCase(),16,y0+28); let vals=all.map(r=>r[inp]).filter(v=>v!==undefined&&v!==null&&isFinite(v)); if(!vals.length) return; let mn=Math.min(...vals), mx=Math.max(...vals); if(inp==='brake'||inp==='throttle'){{mn=0;mx=100}} if(inp==='steering'){{ const a=Math.max(Math.abs(mn),Math.abs(mx),5); mn=-a; mx=a; }} if(Math.abs(mx-mn)<1e-6) mx=mn+1; function x(p){{ return padL + ((p-minP)/(maxP-minP))*(W-padL-padR); }} function y(v){{ return y1 - ((v-mn)/(mx-mn))*(y1-y0); }} for(const key of ['A','B']){{ const arr=traces[key].filter(r=>r[inp]!==undefined&&r[inp]!==null); if(arr.length<2) continue; ctx.beginPath(); arr.forEach((r,i)=>{{ const xx=x(r.pct), yy=y(r[inp]); if(i===0)ctx.moveTo(xx,yy); else ctx.lineTo(xx,yy); }}); ctx.strokeStyle=key==='A'?DATA.driverA.color:DATA.driverB.color; ctx.lineWidth=key==='A'?4:3; if(key==='B') ctx.setLineDash([10,8]); else ctx.setLineDash([]); ctx.stroke(); ctx.setLineDash([]); }} ctx.fillStyle='#91a3bd'; ctx.font='14px Segoe UI'; ctx.fillText(`${{fmt(mn)}} - ${{fmt(mx)}}`, padL, y1+17); }}); }}
function renderAll(){{ renderMap(); renderDetail(); renderGraph(); }}
document.querySelectorAll('.mode').forEach(b=>b.onclick=()=>{{ document.querySelectorAll('.mode').forEach(x=>x.classList.remove('active')); b.classList.add('active'); state.mode=b.dataset.mode; renderAll(); }});
document.querySelectorAll('.ginput').forEach(b=>b.onclick=()=>{{ b.classList.toggle('active'); if(b.classList.contains('active')) state.graphInputs.add(b.dataset.input); else state.graphInputs.delete(b.dataset.input); renderGraph(); }});
document.getElementById('toggleA').onclick=()=>{{ state.showA=!state.showA; document.getElementById('toggleA').classList.toggle('active',state.showA); renderAll(); }}; document.getElementById('toggleB').onclick=()=>{{ state.showB=!state.showB; document.getElementById('toggleB').classList.toggle('active',state.showB); renderAll(); }};
turnSelect.onchange=()=>{{ state.turn=turnSelect.value; renderAll(); }}; document.getElementById('labelMode').onchange=e=>{{ state.labelMode=e.target.value; renderAll(); }}; document.getElementById('focusTurn').onclick=focusSelectedTurn; document.getElementById('resetView').onclick=resetView; document.getElementById('zoomIn').onclick=()=>zoom(.82); document.getElementById('zoomOut').onclick=()=>zoom(1.22);
renderAll();
</script></body></html>"""


# ---------------------------------------------------------------------------
# Compatibility aliases
# ---------------------------------------------------------------------------
try:
    ReportEngine
except NameError:
    ReportEngine = ValorReportEngine

__all__ = ["ValorReportEngine", "ReportEngine"]
