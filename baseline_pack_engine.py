
"""
VALOR BASELINE PACK ENGINE
Portable baseline capture/import/export layer for Team Hub.

Scope guard:
- Does not read iRacing directly.
- Does not alter live coaching unless main.py explicitly loads a pack as the active reference.
- Stores driver/team baseline candidates in Valor's writable AppData folders.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import time
import uuid
import zipfile
from typing import Any, Dict, Iterable, List, Optional, Tuple

try:
    import pandas as pd
except Exception:  # pragma: no cover
    pd = None


PACK_SCHEMA_VERSION = 1
PACK_EXTENSION = ".valorbase.zip"


class ValorBaselinePackEngine:
    REQUIRED_CHANNELS = ("lap_dist_pct", "speed", "brake", "throttle")
    PREFERRED_CHANNELS = (
        "lap_dist_pct", "session_time", "speed", "brake", "throttle", "steering",
        "gear", "rpm", "lat_accel", "long_accel", "yaw_rate",
    )

    def __init__(self, config=None):
        self.config = config
        self.root_dir = self._runtime_path("baseline_packs")
        self.candidate_dir = self._runtime_path("baseline_candidates")
        self.import_dir = self._runtime_path("baseline_imports")
        self.report_dir = self._runtime_path("reports")
        for folder in (self.root_dir, self.candidate_dir, self.import_dir, self.report_dir):
            try:
                os.makedirs(folder, exist_ok=True)
            except Exception:
                pass

    def _runtime_path(self, name: str) -> str:
        try:
            runtime_path = getattr(self.config, "runtime_path", None)
            if callable(runtime_path):
                return runtime_path(str(name or ""))
        except Exception:
            pass
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "Valor Sim Racing", "Valor", str(name or ""))

    @staticmethod
    def _safe_text(value: Any, default: str = "") -> str:
        text = str(value if value is not None else "").strip()
        return text if text else default

    @staticmethod
    def _safe_float(value: Any, default: Optional[float] = None) -> Optional[float]:
        try:
            if value in [None, "", "--", "Unknown", "Unavailable", "None"]:
                return default
            return float(value)
        except Exception:
            return default

    @staticmethod
    def _safe_int(value: Any, default: int = 0) -> int:
        try:
            return int(float(value))
        except Exception:
            return default

    @staticmethod
    def _slug(value: Any, fallback: str = "baseline") -> str:
        text = str(value or fallback).strip().lower()
        text = re.sub(r"[^a-z0-9_.-]+", "_", text).strip("_")
        return text or fallback

    @staticmethod
    def _fmt_lap(seconds: Any) -> str:
        sec = ValorBaselinePackEngine._safe_float(seconds, None)
        if sec is None or sec <= 0:
            return "--"
        mins = int(sec // 60)
        rem = sec - mins * 60
        return f"{mins}:{rem:06.3f}" if mins else f"{rem:.3f}"


    @classmethod
    def _compact_turn_summary(cls, all_turns):
        rows = []
        try:
            items = all_turns.items() if isinstance(all_turns, dict) else []
            for turn_name, result in items:
                if not isinstance(result, dict):
                    continue
                base_time = cls._safe_float(result.get("baseline_turn_time_seconds"), None)
                loss = cls._safe_float(result.get("time_loss_seconds"), 0.0) or 0.0
                driver_time = cls._safe_float(result.get("driver_turn_time_seconds") or result.get("turn_time_seconds"), None)
                if driver_time is None and base_time is not None:
                    driver_time = base_time + max(0.0, loss)
                rows.append({
                    "turn": str(turn_name or result.get("turn_name") or "Unknown"),
                    "turn_name": str(turn_name or result.get("turn_name") or "Unknown"),
                    "driver_turn_time_seconds": round(driver_time, 3) if driver_time is not None else None,
                    "baseline_turn_time_seconds": round(base_time, 3) if base_time is not None else None,
                    "time_loss_seconds": round(loss, 3),
                    "entry_time_loss_seconds": cls._safe_float(result.get("entry_time_loss_seconds"), None),
                    "mid_time_loss_seconds": cls._safe_float(result.get("mid_time_loss_seconds"), None),
                    "exit_time_loss_seconds": cls._safe_float(result.get("exit_time_loss_seconds"), None),
                    "driver_entry_speed": cls._safe_float(result.get("driver_entry_speed"), None),
                    "driver_min_speed": cls._safe_float(result.get("driver_min_speed"), None),
                    "driver_exit_speed": cls._safe_float(result.get("driver_exit_speed"), None),
                    "driver_max_brake_pct": cls._safe_float(result.get("driver_max_brake_pct"), None),
                    "driver_avg_brake_pct": cls._safe_float(result.get("driver_avg_brake_pct"), None),
                    "driver_brake_phase": result.get("driver_brake_phase"),
                    "driver_brake_release_phase": result.get("driver_brake_release_phase"),
                    "driver_throttle_phase": result.get("driver_throttle_phase"),
                    "driver_full_throttle_phase": result.get("driver_full_throttle_phase"),
                    "driver_gear": result.get("driver_gear"),
                    "visible_loss_stage": result.get("visible_loss_stage"),
                    "root_cause_stage": result.get("root_cause_stage"),
                })
        except Exception:
            return []
        return rows

    @classmethod
    def normalize_trace_df(cls, df):
        if pd is None or df is None:
            return None
        try:
            out = df.copy()
        except Exception:
            return None
        if out.empty:
            return out
        col_map: Dict[str, str] = {}
        for col in list(out.columns):
            c_low = str(col).strip().lower().replace(" ", "_")
            compact = re.sub(r"[^a-z0-9]+", "", c_low)
            if c_low in {"lap_dist_pct", "lapdistpct", "lap_pct", "distance_pct"} or re.search(r"(lap.*dist.*pct|dist.*pct|lap_pct)", c_low):
                col_map[col] = "lap_dist_pct"
            elif compact in {"sessiontime", "time", "timestamp", "t"} or re.search(r"session.*time", c_low):
                col_map[col] = "session_time"
            elif re.search(r"(speed|velocity|mph|kph)", c_low):
                col_map[col] = "speed"
            elif re.search(r"(brake|brk)", c_low):
                col_map[col] = "brake"
            elif re.search(r"(throttle|gas|thr)", c_low):
                col_map[col] = "throttle"
            elif re.search(r"(steeringwheelangle|steering|steer|wheel.*angle|angle.*steer)", compact):
                col_map[col] = "steering"
            elif re.search(r"(gear)", c_low):
                col_map[col] = "gear"
            elif re.search(r"(^rpm$|engine.*rpm|rpm_)", c_low):
                col_map[col] = "rpm"
            elif re.search(r"(lataccel|g_lat|lat_accel)", c_low):
                col_map[col] = "lat_accel"
            elif re.search(r"(longaccel|g_long|long_accel)", c_low):
                col_map[col] = "long_accel"
            elif re.search(r"(yawrate|yaw_rate)", c_low):
                col_map[col] = "yaw_rate"
        if col_map:
            out = out.rename(columns=col_map)
        # Remove duplicate columns after rename by keeping first valid occurrence.
        try:
            out = out.loc[:, ~out.columns.duplicated()].copy()
        except Exception:
            pass
        for col in list(out.columns):
            if col in set(cls.PREFERRED_CHANNELS) or col in set(cls.REQUIRED_CHANNELS):
                try:
                    out[col] = pd.to_numeric(out[col], errors="coerce")
                except Exception:
                    pass
        try:
            if "lap_dist_pct" in out.columns and out["lap_dist_pct"].max(skipna=True) > 2.0:
                mx = out["lap_dist_pct"].max(skipna=True)
                if mx and mx > 0:
                    out["lap_dist_pct"] = out["lap_dist_pct"] / float(mx)
        except Exception:
            pass
        try:
            if "speed" in out.columns:
                max_speed = float(out["speed"].max(skipna=True) or 0.0)
                if 0 < max_speed < 110:
                    out["speed"] = out["speed"] * 2.23694  # m/s -> mph
                elif 180 < max_speed < 380:
                    out["speed"] = out["speed"] * 0.621371  # kph -> mph
        except Exception:
            pass
        for pct_col in ("brake", "throttle"):
            try:
                if pct_col in out.columns and float(out[pct_col].max(skipna=True) or 0.0) <= 1.05:
                    out[pct_col] = out[pct_col] * 100.0
            except Exception:
                pass
        try:
            req = [c for c in cls.REQUIRED_CHANNELS if c in out.columns]
            if req:
                out = out.dropna(subset=req)
            if "lap_dist_pct" in out.columns:
                out = out.sort_values("lap_dist_pct")
        except Exception:
            pass
        keep = [c for c in cls.PREFERRED_CHANNELS if c in out.columns]
        other = [c for c in out.columns if c not in keep]
        return out[keep + other].copy() if keep else out

    def validate_trace(self, df, *, combo_key: str = "", manifest: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        warnings: List[str] = []
        errors: List[str] = []
        if pd is None:
            errors.append("pandas unavailable")
            return {"state": "REJECTED", "score": 0, "warnings": warnings, "errors": errors}
        if df is None or getattr(df, "empty", True):
            errors.append("trace is empty")
        else:
            missing = [c for c in self.REQUIRED_CHANNELS if c not in df.columns]
            if missing:
                errors.append("missing required channels: " + ", ".join(missing))
            try:
                if len(df) < 100:
                    errors.append("too few telemetry samples")
                elif len(df) < 240:
                    warnings.append("low sample count")
            except Exception:
                errors.append("sample count unavailable")
            try:
                if "speed" in df.columns and float(df["speed"].max(skipna=True) or 0.0) < 10.0:
                    errors.append("speed channel looks invalid")
            except Exception:
                pass
            try:
                dist_span = float(df["lap_dist_pct"].max(skipna=True) - df["lap_dist_pct"].min(skipna=True)) if "lap_dist_pct" in df.columns else 0.0
                if dist_span < 0.80:
                    warnings.append("lap distance span is short")
            except Exception:
                pass
        if manifest:
            if combo_key and manifest.get("combo_key") and str(manifest.get("combo_key")) != str(combo_key):
                errors.append("combo mismatch")
            if bool(manifest.get("lap_valid") is False):
                errors.append("lap marked invalid")
            inc = manifest.get("incident_count", 0)
            try:
                if int(float(inc or 0)) > 0:
                    errors.append("lap has incidents")
            except Exception:
                pass
        if errors:
            state = "REJECTED"
            score = max(0, 35 - len(errors) * 12)
        elif warnings:
            state = "WARNING"
            score = max(55, 85 - len(warnings) * 8)
        else:
            state = "VALID"
            score = 96
        return {"state": state, "score": int(score), "warnings": warnings, "errors": errors}

    def _checksum_file(self, path: str) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()

    def _write_json(self, path: str, payload: Any):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, default=str)

    def _read_json_from_zip(self, zf: zipfile.ZipFile, name: str, default=None):
        try:
            with zf.open(name, "r") as f:
                return json.loads(f.read().decode("utf-8", errors="replace"))
        except Exception:
            return default

    @classmethod
    def export_filename(cls, payload: Dict[str, Any], *, include_id: bool = False) -> str:
        """Return the customer-facing baseline pack filename.

        Format target:
        Track-Car-LapTime-Driver.valorbase.zip

        The pack itself is still validated by manifest.json; the filename is only
        for humans sharing/importing baselines between teams.
        """
        src = dict(payload or {}) if isinstance(payload, dict) else {}
        track = cls._safe_text(src.get("track_name") or src.get("trackName") or src.get("track_key") or src.get("trackKey"), "track")
        car = cls._safe_text(src.get("car_name") or src.get("carName") or src.get("car_key") or src.get("carKey") or src.get("combo_key") or src.get("comboKey"), "car")
        lap = cls._safe_text(src.get("lap_time_display") or src.get("lapTimeDisplay") or cls._fmt_lap(src.get("lap_time_seconds") or src.get("lapTimeSeconds")), "lap")
        driver = cls._safe_text(src.get("driver_name") or src.get("driverName"), "driver")
        bits = [track, car, lap, driver]
        if include_id:
            ident = cls._safe_text(src.get("pack_id") or src.get("baseline_id") or src.get("baselineId"), "")[:8]
            if ident:
                bits.append(ident)
        name = "__".join(cls._slug(x, "baseline") for x in bits if cls._safe_text(x, ""))
        if not name:
            name = "valor_baseline"
        if not name.lower().endswith(PACK_EXTENSION):
            name += PACK_EXTENSION
        return name

    def validate_pack_file(self, path: str) -> Dict[str, Any]:
        """Strict import gate for Team Hub baseline packs."""
        if not path or not os.path.exists(path):
            return {"ok": False, "error": "file not found"}
        if not str(path).lower().endswith(PACK_EXTENSION):
            return {"ok": False, "error": "Only .valorbase.zip files created by Valor can be imported."}
        inspected = self.inspect_pack(path)
        if not inspected.get("ok"):
            return inspected
        manifest = inspected.get("manifest") or {}
        if str(manifest.get("schema") or "").strip() != "valor.baseline_pack":
            return {"ok": False, "error": "That ZIP is not a Valor Baseline Pack."}
        try:
            with zipfile.ZipFile(path, "r") as zf:
                names = set(zf.namelist())
            required = {"manifest.json", "trace.csv", "quality.json"}
            missing = sorted(required - names)
            if missing:
                return {"ok": False, "error": "Baseline pack is missing: " + ", ".join(missing)}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return {"ok": True, "manifest": manifest, "path": path, "quality": inspected.get("quality") or {}}

    def build_pack_from_lap_record(
        self,
        lap_record: Dict[str, Any],
        *,
        driver_name: str = "",
        team_name: str = "",
        source: str = "candidate",
        destination_dir: Optional[str] = None,
        notes: str = "",
    ) -> Dict[str, Any]:
        if pd is None:
            return {"ok": False, "error": "pandas unavailable"}
        if not isinstance(lap_record, dict):
            return {"ok": False, "error": "lap_record missing"}
        df = lap_record.get("lap_df")
        if df is None or not hasattr(df, "columns"):
            return {"ok": False, "error": "lap trace dataframe missing"}
        trace = self.normalize_trace_df(df)
        combo_key = self._safe_text(lap_record.get("combo_key"), "unknown_combo")
        lap_time = self._safe_float(lap_record.get("lap_time_seconds"), None)
        pack_id = str(uuid.uuid4())
        turn_summary = self._compact_turn_summary(lap_record.get("all_turns") or {})
        manifest = {
            "schema": "valor.baseline_pack",
            "schema_version": PACK_SCHEMA_VERSION,
            "pack_id": pack_id,
            "created_at": time.time(),
            "created_at_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "source": source,
            "driver_name": self._safe_text(driver_name, "Driver"),
            "team_name": self._safe_text(team_name, ""),
            "track_key": self._safe_text(lap_record.get("track_key"), "unknown_track"),
            "track_name": self._safe_text(lap_record.get("track_name") or lap_record.get("human_track_name"), ""),
            "car_key": self._safe_text(lap_record.get("car_key") or lap_record.get("car_name") or lap_record.get("car"), ""),
            "car_name": self._safe_text(lap_record.get("car_name") or lap_record.get("car"), ""),
            "combo_key": combo_key,
            "session_type": self._safe_text(lap_record.get("session_type"), "Session"),
            "session_uid": self._safe_text(lap_record.get("session_uid"), ""),
            "lap": lap_record.get("lap"),
            "sim_lap": lap_record.get("sim_lap"),
            "lap_time_seconds": lap_time,
            "lap_time_display": self._fmt_lap(lap_time),
            "lap_valid": bool(lap_record.get("lap_valid", True)),
            "incident_count": len(lap_record.get("incidents") or []) + len(lap_record.get("incident_markers") or []),
            "track_length_m": self._safe_float(lap_record.get("track_length_m"), None),
            "channels": list(trace.columns) if trace is not None else [],
            "sample_count": int(len(trace)) if trace is not None else 0,
            "turn_summary": turn_summary,
            "app_version": self._safe_text(getattr(self.config, "APP_VERSION", ""), ""),
            "notes": notes,
            "export_permission": "team_share_allowed",
        }
        quality = self.validate_trace(trace, combo_key=combo_key, manifest=manifest)
        manifest["quality_state"] = quality.get("state")
        manifest["quality_score"] = quality.get("score")
        safe_name = self.export_filename(manifest, include_id=True)
        dest_dir = destination_dir or (self.candidate_dir if source == "candidate" else self.root_dir)
        os.makedirs(dest_dir, exist_ok=True)
        out_path = os.path.join(dest_dir, safe_name)
        tmp_dir = os.path.join(dest_dir, ".tmp_" + pack_id)
        os.makedirs(tmp_dir, exist_ok=True)
        try:
            trace_path = os.path.join(tmp_dir, "trace.csv")
            manifest_path = os.path.join(tmp_dir, "manifest.json")
            quality_path = os.path.join(tmp_dir, "quality.json")
            turns_path = os.path.join(tmp_dir, "turn_profiles.json")
            tk_path = os.path.join(tmp_dir, "track_knowledge.json")
            summary_path = os.path.join(tmp_dir, "lap_summary.json")
            if trace is None or trace.empty:
                raise RuntimeError("normalized trace empty")
            trace.to_csv(trace_path, index=False)
            turn_profiles = []
            try:
                turns = lap_record.get("all_turns") or {}
                if isinstance(turns, dict):
                    for name, result in turns.items():
                        if isinstance(result, dict):
                            base = result.get("baseline") if isinstance(result.get("baseline"), dict) else {}
                            row = dict(base or {})
                            row.setdefault("name", name)
                            row.setdefault("turn_name", name)
                            turn_profiles.append(row)
            except Exception:
                turn_profiles = []
            lap_summary = {k: v for k, v in lap_record.items() if k not in {"lap_df", "all_turns"}}
            lap_summary["all_turns"] = lap_record.get("all_turns") or {}
            lap_summary["turn_summary"] = turn_summary
            self._write_json(manifest_path, manifest)
            self._write_json(quality_path, quality)
            self._write_json(turns_path, turn_profiles)
            self._write_json(tk_path, {"turns": turn_profiles, "combo_key": combo_key, "source": "baseline_pack"})
            self._write_json(summary_path, lap_summary)
            with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for file_name in ("manifest.json", "trace.csv", "turn_profiles.json", "track_knowledge.json", "lap_summary.json", "quality.json"):
                    zf.write(os.path.join(tmp_dir, file_name), arcname=file_name)
            checksum = self._checksum_file(out_path)
            with zipfile.ZipFile(out_path, "a", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("checksum.sha256", checksum)
            manifest["file_path"] = out_path
            manifest["sha256"] = checksum
            return {"ok": True, "path": out_path, "manifest": manifest, "quality": quality}
        except Exception as exc:
            try:
                if os.path.exists(out_path):
                    os.remove(out_path)
            except Exception:
                pass
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        finally:
            try:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            except Exception:
                pass

    def inspect_pack(self, path: str) -> Dict[str, Any]:
        try:
            if not path or not os.path.exists(path):
                return {"ok": False, "error": "file not found", "path": path}
            with zipfile.ZipFile(path, "r") as zf:
                manifest = self._read_json_from_zip(zf, "manifest.json", {}) or {}
                quality = self._read_json_from_zip(zf, "quality.json", {}) or {}
                manifest["file_path"] = path
                manifest["quality"] = quality
                manifest.setdefault("quality_state", quality.get("state"))
                manifest.setdefault("quality_score", quality.get("score"))
                return {"ok": True, "path": path, "manifest": manifest, "quality": quality}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "path": path}

    def import_pack(self, source_path: str, *, destination: str = "imports") -> Dict[str, Any]:
        strict = self.validate_pack_file(source_path)
        if not strict.get("ok"):
            return strict
        inspected = self.inspect_pack(source_path)
        if not inspected.get("ok"):
            return inspected
        dest_dir = self.import_dir if destination == "imports" else self.root_dir
        os.makedirs(dest_dir, exist_ok=True)
        manifest = inspected.get("manifest") or {}
        safe_name = self.export_filename(manifest, include_id=True)
        dest_path = os.path.join(dest_dir, safe_name)
        if os.path.abspath(source_path) != os.path.abspath(dest_path):
            base, ext = os.path.splitext(dest_path)
            if dest_path.endswith(".valorbase.zip"):
                base = dest_path[:-len(".valorbase.zip")]
                ext = ".valorbase.zip"
            i = 1
            candidate = dest_path
            while os.path.exists(candidate):
                candidate = f"{base}_{i}{ext}"
                i += 1
            dest_path = candidate
            shutil.copy2(source_path, dest_path)
        result = self.inspect_pack(dest_path)
        result["imported"] = True
        return result

    def load_pack(self, path: str) -> Dict[str, Any]:
        if pd is None:
            return {"ok": False, "error": "pandas unavailable"}
        try:
            with zipfile.ZipFile(path, "r") as zf:
                manifest = self._read_json_from_zip(zf, "manifest.json", {}) or {}
                quality = self._read_json_from_zip(zf, "quality.json", {}) or {}
                turn_profiles = self._read_json_from_zip(zf, "turn_profiles.json", []) or []
                track_knowledge = self._read_json_from_zip(zf, "track_knowledge.json", {}) or {}
                with zf.open("trace.csv", "r") as f:
                    df = pd.read_csv(f)
            df = self.normalize_trace_df(df)
            validation = self.validate_trace(df, combo_key=str(manifest.get("combo_key") or ""), manifest=manifest)
            manifest["file_path"] = path
            return {
                "ok": True,
                "path": path,
                "manifest": manifest,
                "quality": quality or validation,
                "validation": validation,
                "trace_df": df,
                "turn_profiles": [dict(t) for t in turn_profiles if isinstance(t, dict)],
                "track_knowledge": track_knowledge,
            }
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "path": path}

    def list_packs(self, include_candidates: bool = True, combo_key: str = "") -> List[Dict[str, Any]]:
        folders = [self.root_dir, self.import_dir]
        if include_candidates:
            folders.append(self.candidate_dir)
        rows: List[Dict[str, Any]] = []
        seen = set()
        for folder in folders:
            try:
                for name in os.listdir(folder):
                    if not name.endswith(PACK_EXTENSION):
                        continue
                    path = os.path.join(folder, name)
                    if path in seen:
                        continue
                    seen.add(path)
                    info = self.inspect_pack(path)
                    if not info.get("ok"):
                        continue
                    manifest = info.get("manifest") or {}
                    if combo_key and manifest.get("combo_key") and str(manifest.get("combo_key")) != str(combo_key):
                        continue
                    rows.append(manifest)
            except Exception:
                continue
        rows.sort(key=lambda r: (float(r.get("lap_time_seconds") or 999999), -float(r.get("created_at") or 0)))
        return rows

    def delete_pack(self, path: str) -> Dict[str, Any]:
        try:
            if not path or not os.path.exists(path):
                return {"ok": False, "error": "file not found"}
            os.remove(path)
            return {"ok": True, "path": path}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

# ---------------------------------------------------------------------------
# Compatibility aliases
# ---------------------------------------------------------------------------
try:
    BaselinePackEngine
except NameError:
    BaselinePackEngine = ValorBaselinePackEngine

__all__ = [
    "ValorBaselinePackEngine",
    "BaselinePackEngine",
    "PACK_SCHEMA_VERSION",
    "PACK_EXTENSION",
]
