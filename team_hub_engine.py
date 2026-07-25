"""
VALOR TEAM HUB ENGINE — V2
Cloud-first Team Hub store for Wix-created teams, roster seats, Track Sessions,
PB + last-four baselines, shared Team Drive references, reports, and owner review flow.

Design:
- Wix is the source of truth for real teams, seats, join codes, and entitlements.
- Valor keeps a local cache so Team Hub remains readable if sync is temporarily down.
- Team Drive only changes live coaching when main.py explicitly loads a selected baseline.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import time
import uuid
import urllib.request
from typing import Any, Dict, List, Optional

from team_hub_semantics import TeamHubSemanticsBuilder

try:
    from team_games_engine import TeamGamesEngine
except Exception:  # pragma: no cover
    TeamGamesEngine = None


def _json_loads_safe(value, default=None):
    if default is None:
        default = {}
    if isinstance(value, dict):
        return dict(value)
    try:
        return json.loads(str(value or ""))
    except Exception:
        return default


class ValorTeamHubEngine:
    STORE_VERSION = 2

    def __init__(self, config=None):
        self.config = config
        # Cloud/auth fields must exist before _load_store(), because
        # _default_store() records whether cloud sync is enabled.
        self.api_url = str(getattr(config, "TEAM_HUB_API_URL", "") or "").strip().rstrip("/")
        self.timeout_sec = float(getattr(config, "TEAM_HUB_API_TIMEOUT_SEC", 20.0) or 20.0)
        self.backend_session_key = ""
        self.backend_device_headers = {}
        self.backend_app_version = str(getattr(config, "APP_VERSION", "0.1.0-alpha") or "0.1.0-alpha").strip()

        self.store_path = self._runtime_path("team_hub/valor_team_hub.json")
        self.files_dir = self._runtime_path("team_hub/files")
        self.reports_dir = self._runtime_path("team_hub/reports")
        for path in (os.path.dirname(self.store_path), self.files_dir, self.reports_dir):
            try:
                os.makedirs(path, exist_ok=True)
            except Exception:
                pass
        self.store = self._load_store()

    # ------------------------------------------------------------------
    # Storage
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

    def _default_store(self) -> Dict[str, Any]:
        return {
            "version": self.STORE_VERSION,
            "updated_at": 0.0,
            "current_team_id": "",
            "current_track_session_id": "",
            "selected_reference_baseline_id": "",
            "teams": {},
            "members": {},
            "track_sessions": {},
            "baselines": {},
            "runs": [],
            "reports": {},
            "team_games": {"defaults": {}, "session_settings": {}, "member_meta": {}, "tow_control": {}, "tow_leaderboard": {}},
            "sync": {"last_sync_at": 0.0, "last_error": "", "cloud_enabled": bool(self.api_url), "joined": False},
        }

    def _load_store(self) -> Dict[str, Any]:
        base = self._default_store()
        try:
            if os.path.exists(self.store_path):
                with open(self.store_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    base.update(raw)
        except Exception:
            pass
        for key, value in self._default_store().items():
            base.setdefault(key, value)
        for key in ("teams", "members", "track_sessions", "baselines", "reports"):
            base.setdefault(key, {})
        base.setdefault("runs", [])
        base.setdefault("team_games", {"defaults": {}, "session_settings": {}, "member_meta": {}, "tow_control": {}, "tow_leaderboard": {}})
        if not isinstance(base.get("team_games"), dict):
            base["team_games"] = {"defaults": {}, "session_settings": {}, "member_meta": {}, "tow_control": {}, "tow_leaderboard": {}}
        for _k, _v in {"defaults": {}, "session_settings": {}, "member_meta": {}, "tow_control": {}, "tow_leaderboard": {}}.items():
            base["team_games"].setdefault(_k, _v)
        base.setdefault("sync", {"last_sync_at": 0.0, "last_error": "", "cloud_enabled": bool(self.api_url), "joined": False})
        base["version"] = self.STORE_VERSION
        return base

    def save(self) -> bool:
        try:
            self.store["updated_at"] = time.time()
            os.makedirs(os.path.dirname(self.store_path), exist_ok=True)
            with open(self.store_path, "w", encoding="utf-8") as f:
                json.dump(self.store, f, indent=2, default=str)
            return True
        except Exception:
            return False

    @staticmethod
    def _safe_text(value: Any, default: str = "") -> str:
        text = str(value if value is not None else "").strip()
        return text if text else default

    @staticmethod
    def _safe_float(value: Any, default=None):
        try:
            if value in [None, "", "--", "Unknown", "Unavailable", "None"]:
                return default
            return float(value)
        except Exception:
            return default

    @staticmethod
    def _safe_int(value: Any, default=0):
        try:
            return int(float(value))
        except Exception:
            return default

    @staticmethod
    def _slug(value: Any, fallback: str = "valor-team") -> str:
        import re
        text = str(value or fallback).strip().lower()
        out = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
        return out or fallback

    @staticmethod
    def _fmt_lap(seconds: Any) -> str:
        sec = ValorTeamHubEngine._safe_float(seconds, None)
        if sec is None or sec <= 0:
            return "--"
        mins = int(sec // 60)
        rem = sec - mins * 60
        return f"{mins}:{rem:06.3f}" if mins else f"{rem:.3f}"

    @classmethod
    def _valid_store_lap_seconds(cls, value: Any):
        sec = cls._safe_float(value, None)
        if sec is None or sec <= 0:
            return None
        # Reject impossible partial/pit/transition rows. Existing UI math applies
        # deeper combo/reference filtering; storage just blocks obvious junk like 6s.
        if sec < 10.0:
            return None
        return round(sec, 3)

    @staticmethod
    def _pretty_token(value: Any) -> str:
        text = str(value or "").strip()
        if not text or text.lower() in {"unknown", "waiting", "--", "none"}:
            return ""
        text = text.replace("_", " ").replace("-", " ")
        text = " ".join(part for part in text.split() if part)
        return text.title()

    @classmethod
    def _combo_session_name(cls, *, track_name: str = "", track_key: str = "", car_name: str = "", car_key: str = "", combo_key: str = "") -> str:
        track = cls._safe_text(track_name, "") or cls._pretty_token(track_key) or "Track"
        car = cls._safe_text(car_name, "") or cls._pretty_token(car_key)
        if (not car or car.lower() in {"unknown", "--", "waiting", "none"}) and combo_key:
            combo_pretty = cls._pretty_token(combo_key)
            track_pretty = cls._pretty_token(track_key)
            if combo_pretty and track_pretty and combo_pretty.lower().startswith(track_pretty.lower()):
                car = combo_pretty[len(track_pretty):].strip(" -—")
            elif combo_pretty and combo_pretty.lower() != track.lower():
                car = combo_pretty
        if car and car.lower() not in track.lower():
            return f"{track} — {car}"
        return track

    @staticmethod
    def _filename_piece(value: Any, fallback: str = "baseline") -> str:
        import re
        text = str(value or fallback).strip()
        if not text or text.lower() in {"unknown", "waiting", "--", "none"}:
            text = fallback
        text = re.sub(r"[^A-Za-z0-9_. -]+", "", text).strip()
        text = re.sub(r"\s+", "_", text)
        text = text.replace("-", "_")
        return text[:70] or fallback

    def baseline_export_filename(self, baseline: Dict[str, Any]) -> str:
        row = dict(baseline or {}) if isinstance(baseline, dict) else {}
        sid = self._safe_text(row.get("track_session_id") or row.get("trackSessionId") or self.store.get("current_track_session_id"), "")
        session = (self.store.get("track_sessions") or {}).get(sid) or {}
        track = self._safe_text(row.get("track_name") or row.get("trackName") or session.get("track_name") or session.get("trackName"), "")
        if not track:
            track = self._pretty_token(row.get("track_key") or row.get("trackKey") or session.get("track_key") or session.get("trackKey")) or "Track"
        car = self._safe_text(row.get("car_name") or row.get("carName") or session.get("car_name") or session.get("carName"), "")
        if not car:
            car = self._pretty_token(row.get("car_key") or row.get("carKey") or session.get("car_key") or session.get("carKey"))
        if not car:
            combo = self._safe_text(row.get("combo_key") or row.get("comboKey") or session.get("combo_key") or session.get("comboKey"), "")
            car = self._pretty_token(combo) or "Car"
        lap = self._safe_text(row.get("lap_time_display") or row.get("lapTimeDisplay"), "") or self._fmt_lap(row.get("lap_time_seconds") or row.get("lapTimeSeconds"))
        driver = self._safe_text(row.get("driver_name") or row.get("driverName"), "Driver")
        name = "__".join([
            self._filename_piece(track, "track"),
            self._filename_piece(car, "car"),
            self._filename_piece(lap, "lap"),
            self._filename_piece(driver, "driver"),
        ])
        if not name.lower().endswith(".valorbase.zip"):
            name += ".valorbase.zip"
        return name

    def _set_sync(self, ok: bool, error: str = "", joined: Optional[bool] = None):
        self.store.setdefault("sync", {})["cloud_enabled"] = bool(self.api_url)
        if ok:
            self.store["sync"]["last_sync_at"] = time.time()
            self.store["sync"]["last_error"] = ""
        else:
            self.store["sync"]["last_error"] = str(error or "")
        if joined is not None:
            self.store["sync"]["joined"] = bool(joined)
        self.save()

    # ------------------------------------------------------------------
    # Backend auth / requests
    # ------------------------------------------------------------------
    def set_backend_auth(self, session_key: str = "", device_headers=None, app_version: str = ""):
        self.backend_session_key = str(session_key or "").strip()
        self.backend_device_headers = dict(device_headers or {}) if isinstance(device_headers, dict) else {}
        if app_version:
            self.backend_app_version = str(app_version or "").strip()

    def _headers(self) -> Dict[str, str]:
        app_version = self.backend_app_version or str(getattr(self.config, "APP_VERSION", "0.1.0-alpha") or "0.1.0-alpha").strip()
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"ValorDesktop/{app_version}",
            "X-Valor-App-Version": app_version,
        }
        if self.backend_session_key:
            headers["X-Valor-Session-Key"] = self.backend_session_key
        for key, value in (self.backend_device_headers or {}).items():
            if value not in [None, ""]:
                headers[str(key)] = str(value)
        token = str(getattr(self.config, "TEAM_HUB_API_TOKEN", "") or "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def _cloud_post(self, action: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not self.api_url:
            return {"ok": False, "skipped": True, "error": "TEAM_HUB_API_URL not configured"}
        if not self.backend_session_key:
            return {"ok": False, "error": "Team Hub access key auth is not ready. Click Connect with a valid access key first."}
        try:
            body_payload = dict(payload or {})
            body_payload["action"] = str(action or "").strip()
            body = json.dumps(body_payload, default=str).encode("utf-8")
            req = urllib.request.Request(self.api_url, data=body, headers=self._headers(), method="POST")
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw else {"ok": True}
            if isinstance(parsed, dict) and parsed.get("ok", False):
                self._set_sync(True)
                return parsed
            err = parsed.get("error") if isinstance(parsed, dict) else str(parsed)
            self._set_sync(False, err)
            return parsed if isinstance(parsed, dict) else {"ok": False, "error": err}
        except Exception as exc:
            msg = f"{type(exc).__name__}: {exc}"
            self._set_sync(False, msg)
            return {"ok": False, "error": msg}

    # ------------------------------------------------------------------
    # Cloud context ingest
    # ------------------------------------------------------------------
    def _ingest_context(self, cloud: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(cloud, dict) or not cloud.get("ok"):
            return cloud if isinstance(cloud, dict) else {"ok": False, "error": "bad cloud context"}
        team = cloud.get("team") or {}
        member = cloud.get("member") or {}
        team_id = self._safe_text(team.get("teamId") or team.get("team_id") or team.get("_id"), "")
        team_slug = self._safe_text(team.get("teamSlug") or team.get("team_slug"), self._slug(team.get("teamName") or team.get("team_name") or "Valor Team"))
        team_name = self._safe_text(team.get("teamName") or team.get("team_name"), "Valor Team")
        if team_id:
            self.store.setdefault("teams", {})[team_id] = {
                "team_id": team_id,
                "cloud_id": team_id,
                "team_slug": team_slug,
                "team_name": team_name,
                "plan_name": self._safe_text(team.get("planName") or team.get("plan_name"), ""),
                "plan_code": self._safe_text(team.get("planCode") or team.get("plan_code"), ""),
                "seat_limit": self._safe_int(team.get("seatLimit") or team.get("seat_limit"), 0),
                "session_limit": self._safe_int(team.get("sessionLimit") or team.get("session_limit"), 0),
                "baseline_limit": self._safe_int(team.get("baselineLimit") or team.get("baseline_limit"), 5),
                "seats_used": self._safe_int(team.get("seatsUsed") or team.get("seats_used"), 0),
                "status": "cloud",
                "updated_at": time.time(),
            }
            self.store["current_team_id"] = team_id
        if member and team_id:
            session_key = self._safe_text(member.get("sessionKey") or member.get("session_key") or self.backend_session_key, "")
            member_id = f"{team_id}:{session_key or member.get('driverName') or 'member'}"
            self.store.setdefault("members", {})[member_id] = {
                "member_id": member_id,
                "team_id": team_id,
                "session_key": session_key,
                "driver_name": self._safe_text(member.get("driverName") or member.get("driver_name"), "Driver"),
                "role": self._safe_text(member.get("role"), "driver"),
                "seat_number": self._safe_int(member.get("seatNumber") or member.get("seat_number"), 0),
                "updated_at": time.time(),
            }
        # Roster members: purge stale local rows for this team before
        # ingesting the cloud roster. This prevents old duplicate names from
        # surviving locally after the backend has de-duped the CMS rows.
        try:
            incoming_keys = set()
            if member and team_id:
                _sk = self._safe_text(member.get("sessionKey") or member.get("session_key") or self.backend_session_key, "")
                incoming_keys.add(f"{team_id}:{_sk or member.get('driverName') or 'member'}")
            for _m in cloud.get("members") or []:
                if isinstance(_m, dict) and team_id:
                    _sk = self._safe_text(_m.get("sessionKey") or _m.get("session_key") or _m.get("_id"), "")
                    incoming_keys.add(f"{team_id}:{_sk or _m.get('_id') or _m.get('driverName') or 'member'}")
            if incoming_keys:
                members_store = self.store.setdefault("members", {})
                for _key, _row in list(members_store.items()):
                    if isinstance(_row, dict) and _row.get("team_id") == team_id and _key not in incoming_keys:
                        members_store.pop(_key, None)
        except Exception:
            pass

        # Roster members
        for m in cloud.get("members") or []:
            if not isinstance(m, dict) or not team_id:
                continue
            sk = self._safe_text(m.get("sessionKey") or m.get("session_key") or m.get("_id"), "")
            mid = f"{team_id}:{sk or m.get('_id') or uuid.uuid4().hex[:8]}"
            self.store.setdefault("members", {})[mid] = {
                "member_id": mid,
                "team_id": team_id,
                "session_key": sk,
                "driver_name": self._safe_text(m.get("driverName") or m.get("driver_name"), "Driver"),
                "role": self._safe_text(m.get("role"), "driver"),
                "status": self._safe_text(m.get("status"), "active"),
                "updated_at": time.time(),
            }
        # Track sessions
        active_sid = self._safe_text(cloud.get("activeTrackSessionId") or cloud.get("active_track_session_id"), "")
        for s in cloud.get("trackSessions") or cloud.get("track_sessions") or []:
            if not isinstance(s, dict):
                continue
            sid = self._safe_text(s.get("trackSessionId") or s.get("track_session_id") or s.get("_id"), "")
            if not sid:
                continue
            _track_key = self._safe_text(s.get("trackKey") or s.get("track_key"), "")
            _car_key = self._safe_text(s.get("carKey") or s.get("car_key"), "")
            _combo_key = self._safe_text(s.get("comboKey") or s.get("combo_key"), "")
            _track_name = self._safe_text(s.get("trackName") or s.get("track_name"), "")
            _car_name = self._safe_text(s.get("carName") or s.get("car_name"), "")
            _raw_name = self._safe_text(s.get("sessionName") or s.get("session_name") or s.get("name"), "")
            _combo_name = self._combo_session_name(track_name=_track_name, track_key=_track_key, car_name=_car_name, car_key=_car_key, combo_key=_combo_key)
            _car_probe = (_car_name or self._pretty_token(_car_key)).lower()
            _display_name = _raw_name or _combo_name or f"Session {self._safe_int(s.get('sessionIndex'), 1)}"
            if _car_probe and _car_probe not in _display_name.lower():
                _display_name = _combo_name
            self.store.setdefault("track_sessions", {})[sid] = {
                "track_session_id": sid,
                "cloud_id": s.get("_id") or sid,
                "team_id": team_id,
                "team_slug": team_slug,
                "session_index": self._safe_int(s.get("sessionIndex") or s.get("session_index"), 0),
                "name": _display_name,
                "track_key": _track_key,
                "car_key": _car_key,
                "combo_key": _combo_key,
                "track_name": _track_name,
                "car_name": _car_name,
                "goal": self._safe_text(s.get("goal"), ""),
                "locked": bool(s.get("locked") or s.get("sessionLocked") or s.get("isLocked") or False),
                "memory_status": self._safe_text(s.get("memoryStatus") or s.get("memory_status"), "locked" if bool(s.get("locked") or s.get("sessionLocked") or s.get("isLocked") or False) else "rolling"),
                "last_used_at": self._safe_text(s.get("lastUsedAt") or s.get("last_used_at") or s.get("updatedAt") or s.get("updated_at"), ""),
                "status": "cloud",
                "updated_at": time.time(),
            }
        try:
            _incoming_sessions = set()
            for _s in cloud.get("trackSessions") or cloud.get("track_sessions") or []:
                if isinstance(_s, dict):
                    _sid = self._safe_text(_s.get("trackSessionId") or _s.get("track_session_id") or _s.get("_id"), "")
                    if _sid:
                        _incoming_sessions.add(_sid)
            if team_id and ("trackSessions" in cloud or "track_sessions" in cloud):
                for _sid, _row in list((self.store.get("track_sessions") or {}).items()):
                    if isinstance(_row, dict) and _row.get("team_id") == team_id and _sid not in _incoming_sessions:
                        self.store.setdefault("track_sessions", {}).pop(_sid, None)
        except Exception:
            pass
        if active_sid and active_sid in self.store.get("track_sessions", {}):
            self.store["current_track_session_id"] = active_sid
        elif not self.store.get("current_track_session_id") and self.store.get("track_sessions"):
            self.store["current_track_session_id"] = next(iter(self.store["track_sessions"].keys()))
        # Baselines. Replace the active session's baseline view from cloud so old
        # archived rows do not linger in the local cache as duplicate LAST_4 rows.
        incoming_baseline_ids = set()
        active_for_baselines = self._safe_text(cloud.get("activeTrackSessionId") or cloud.get("active_track_session_id") or self.store.get("current_track_session_id"), "")
        for _b in cloud.get("baselines") or []:
            if isinstance(_b, dict):
                _bid = self._safe_text(_b.get("baselineId") or _b.get("baseline_id") or _b.get("_id"), "")
                if _bid:
                    incoming_baseline_ids.add(_bid)
        if active_for_baselines and team_id:
            for _key, _row in list((self.store.get("baselines") or {}).items()):
                if not isinstance(_row, dict):
                    continue
                if _row.get("team_id") == team_id and _row.get("track_session_id") == active_for_baselines:
                    _bid = self._safe_text(_row.get("baseline_id") or _row.get("cloud_id") or _key, "")
                    if incoming_baseline_ids and _bid not in incoming_baseline_ids:
                        self.store.setdefault("baselines", {}).pop(_key, None)
        for b in cloud.get("baselines") or []:
            if not isinstance(b, dict):
                continue
            row = self._baseline_from_cloud_row(b, team_id=team_id)
            bid = row.get("baseline_id")
            if bid:
                existing_path = (self.store.get("baselines") or {}).get(bid, {}).get("file_path") or ""
                if existing_path and os.path.exists(existing_path):
                    row["file_path"] = existing_path
                self.store.setdefault("baselines", {})[bid] = row
        try:
            self._repair_local_baseline_slots_for_session(active_for_baselines)
        except Exception:
            pass
        # Runs. Preserve session_key so name changes update one driver card
        # instead of creating one card per historical display name. Older local
        # cached run rows are updated in-place when the cloud row comes back.
        run_rows = [x for x in (self.store.get("runs") or []) if isinstance(x, dict)]
        run_by_id = {str(r.get("run_id") or ""): i for i, r in enumerate(run_rows) if str(r.get("run_id") or "")}
        for r in cloud.get("runs") or []:
            if not isinstance(r, dict):
                continue
            rid = self._safe_text(r.get("runId") or r.get("run_id") or r.get("_id"), "") or f"cloud_run_{uuid.uuid4().hex[:12]}"
            row = {
                "run_id": rid,
                "team_id": team_id,
                "track_session_id": self._safe_text(r.get("trackSessionId") or r.get("track_session_id"), self.store.get("current_track_session_id") or ""),
                "session_key": self._safe_text(r.get("sessionKey") or r.get("session_key"), ""),
                "driver_name": self._safe_text(r.get("driverName") or r.get("driver_name"), "Driver"),
                "track_key": self._safe_text(r.get("trackKey") or r.get("track_key"), ""),
                "car_key": self._safe_text(r.get("carKey") or r.get("car_key"), ""),
                "combo_key": self._safe_text(r.get("comboKey") or r.get("combo_key"), ""),
                "best_lap_seconds": self._valid_store_lap_seconds(r.get("bestLapSeconds") or r.get("best_lap_seconds")),
                "clean_avg_seconds": self._valid_store_lap_seconds(r.get("cleanAvgSeconds") or r.get("clean_avg_seconds")),
                "incidents": self._safe_int(r.get("incidentCount") or r.get("incidents"), 0),
                "turn_summary": _json_loads_safe(r.get("turnSummaryJson"), []),
                "progression": _json_loads_safe(r.get("progressionJson"), {}),
                "created_at": r.get("createdAt") or r.get("created_at") or "",
                "status": "cloud",
            }
            if rid in run_by_id:
                run_rows[run_by_id[rid]].update(row)
            else:
                run_by_id[rid] = len(run_rows)
                run_rows.append(row)
        self.store["runs"] = run_rows[-800:]
        self._set_sync(True, joined=bool(team_id))
        self.save()
        return {"ok": True, "team_id": team_id, "track_session_id": self.store.get("current_track_session_id") or "", "cloud": cloud}

    def _baseline_from_cloud_row(self, b: Dict[str, Any], *, team_id: str = "") -> Dict[str, Any]:
        manifest = _json_loads_safe(b.get("manifestJson") or b.get("manifest_json"), {})
        bid = self._safe_text(b.get("baselineId") or b.get("baseline_id") or manifest.get("pack_id") or b.get("_id"), "")
        driver = self._safe_text(b.get("driverName") or b.get("driver_name") or manifest.get("driver_name"), "Driver")
        lap = self._safe_float(b.get("lapTimeSeconds") or b.get("lap_time_seconds") or manifest.get("lap_time_seconds"), None)
        row = dict(manifest if isinstance(manifest, dict) else {})
        row.update({
            "baseline_id": bid,
            "pack_id": row.get("pack_id") or bid,
            "cloud_id": b.get("_id") or "",
            "team_id": self._safe_text(b.get("teamId") or b.get("team_id"), team_id),
            "team_slug": self._safe_text(b.get("teamSlug") or b.get("team_slug"), ""),
            "track_session_id": self._safe_text(b.get("trackSessionId") or b.get("track_session_id"), ""),
            "session_key": self._safe_text(b.get("sessionKey") or b.get("session_key"), ""),
            "driver_name": driver,
            "baseline_slot": self._safe_text(b.get("baselineSlot") or b.get("baseline_slot"), row.get("baseline_slot") or ""),
            "baseline_rank": self._safe_int(b.get("baselineRank") or b.get("baseline_rank"), 0),
            "track_key": self._safe_text(b.get("trackKey") or b.get("track_key"), row.get("track_key") or ""),
            "car_key": self._safe_text(b.get("carKey") or b.get("car_key"), row.get("car_key") or ""),
            "combo_key": self._safe_text(b.get("comboKey") or b.get("combo_key"), row.get("combo_key") or ""),
            "lap_time_seconds": lap,
            "lap_time_display": self._safe_text(b.get("lapTimeDisplay") or b.get("lap_time_display") or row.get("lap_time_display"), self._fmt_lap(lap)),
            "quality_state": self._safe_text(b.get("qualityState") or b.get("quality_state") or row.get("quality_state"), ""),
            "quality_score": self._safe_float(b.get("qualityScore") or b.get("quality_score") or row.get("quality_score"), 0.0) or 0.0,
            "incident_count": self._safe_int(b.get("incidentCount") or b.get("incident_count") or row.get("incident_count"), 0),
            "created_at": b.get("createdAt") or row.get("created_at") or "",
            "file_ref": self._safe_text(b.get("fileRef") or b.get("file_ref") or b.get("filename"), ""),
            "status": "cloud",
        })
        return row

    # ------------------------------------------------------------------
    # Public Team Hub operations
    # ------------------------------------------------------------------
    def create_or_join_team(self, team_name: str, password: str = "", driver_name: str = "Driver", role: str = "driver") -> Dict[str, Any]:
        name = self._safe_text(team_name, "")
        if not name:
            return {"ok": False, "error": "Enter the Team Name from the purchase email."}
        driver = self._safe_text(driver_name, "Driver")
        payload = {
            "team_name": name,
            "team_password_join_code": str(password or ""),
            "driver_name": driver,
        }
        cloud = self._cloud_post("join_team", payload)
        if cloud.get("ok"):
            return self._ingest_context(cloud)
        # Local fallback is allowed only when no endpoint/auth exists, so source testing still works.
        if self.api_url and self.backend_session_key:
            return cloud
        return self._local_join(name, password, driver, role)

    def _local_join(self, team_name: str, password: str = "", driver_name: str = "Driver", role: str = "driver") -> Dict[str, Any]:
        team_id = "local_" + self._slug(team_name)
        self.store.setdefault("teams", {})[team_id] = {
            "team_id": team_id,
            "team_name": team_name,
            "team_slug": self._slug(team_name),
            "plan_name": "Local Team Hub",
            "plan_code": "local",
            "seat_limit": 5,
            "session_limit": 3,
            "baseline_limit": 5,
            "status": "local",
        }
        self.store["current_team_id"] = team_id
        member_id = f"{team_id}:{driver_name}"
        self.store.setdefault("members", {})[member_id] = {"member_id": member_id, "team_id": team_id, "driver_name": driver_name, "role": role, "status": "active"}
        self.save()
        return {"ok": True, "team_id": team_id, "team": self.store["teams"][team_id], "local": True}

    def ensure_default_session(self, *, team_name="Local Valor Team", driver_name="Driver", track_key="", car_key="", combo_key="") -> Dict[str, Any]:
        if not self.store.get("current_team_id"):
            joined = self.create_or_join_team(team_name, "", driver_name, "owner")
            if not joined.get("ok"):
                return joined
        sid = self.store.get("current_track_session_id") or ""
        if sid and sid in self.store.get("track_sessions", {}):
            return {"ok": True, "track_session_id": sid, "session": self.store["track_sessions"][sid]}
        # Prefer cloud-created Session 1 after a join.
        for maybe_sid, row in (self.store.get("track_sessions") or {}).items():
            if row.get("team_id") == self.store.get("current_team_id"):
                self.store["current_track_session_id"] = maybe_sid
                self.save()
                return {"ok": True, "track_session_id": maybe_sid, "session": row}
        return self.create_track_session(name="Session 1", track_key=track_key, car_key=car_key, combo_key=combo_key, goal="")

    def create_track_session(self, *, name: str, track_key: str = "", car_key: str = "", combo_key: str = "", goal: str = "", team_id: str = "", locked: bool = False, track_name: str = "", car_name: str = "") -> Dict[str, Any]:
        team_id = team_id or self.store.get("current_team_id") or ""
        if not team_id:
            return {"ok": False, "error": "Join a Team Hub team before creating a Track Session."}
        session_name = self._combo_session_name(track_name=track_name, track_key=track_key, car_name=car_name, car_key=car_key, combo_key=combo_key)
        if not session_name or session_name == "Track":
            session_name = self._safe_text(name, "Session")
        cloud = self._cloud_post("track_session_create", {
            "session_name": session_name,
            "track_key": track_key,
            "car_key": car_key,
            "combo_key": combo_key,
            "track_name": track_name,
            "car_name": car_name,
            "goal": goal,
            "locked": bool(locked),
            "memory_status": "locked" if bool(locked) else "rolling",
        })
        if cloud.get("ok") and isinstance(cloud.get("trackSession"), dict):
            self._ingest_context({"ok": True, "team": (self.store.get("teams") or {}).get(team_id, {}), "trackSessions": [cloud.get("trackSession")], "activeTrackSessionId": cloud.get("trackSession", {}).get("trackSessionId")})
            return {"ok": True, "track_session_id": self.store.get("current_track_session_id"), "session": (self.store.get("track_sessions") or {}).get(self.store.get("current_track_session_id") or ""), "cloud": cloud}
        if self.api_url and self.backend_session_key:
            return cloud
        sid = "local_ts_" + uuid.uuid4().hex[:10]
        row = {"track_session_id": sid, "team_id": team_id, "name": session_name, "track_key": track_key, "car_key": car_key, "combo_key": combo_key, "goal": goal, "locked": bool(locked), "memory_status": "locked" if bool(locked) else "rolling", "status": "local", "updated_at": time.time()}
        self.store.setdefault("track_sessions", {})[sid] = row
        self.store["current_track_session_id"] = sid
        self.save()
        return {"ok": True, "track_session_id": sid, "session": row, "local": True}

    def select_track_session(self, track_session_id: str) -> Dict[str, Any]:
        sid = self._safe_text(track_session_id, "")
        if sid not in self.store.get("track_sessions", {}):
            return {"ok": False, "error": "Track Session not found."}
        self.store["current_track_session_id"] = sid
        self.save()
        try:
            self.sync_current_context(track_session_id=sid)
        except Exception:
            pass
        return {"ok": True, "track_session_id": sid}


    def reset_team_sign_in(self) -> Dict[str, Any]:
        """Clear local Team Hub cache/sign-in state only.

        This does not delete the Wix team, seats, baselines, or access keys. It
        only makes this desktop re-verify before showing sessions/baselines.
        """
        self.store = self._default_store()
        self._set_sync(False, "", joined=False)
        self.save()
        return {"ok": True, "message": "Team sign-in reset on this PC."}

    def _track_car_combo_ready(self, track_key: str = "", car_key: str = "", combo_key: str = "") -> bool:
        track = self._safe_text(track_key, "").lower()
        car = self._safe_text(car_key, "").lower()
        combo = self._safe_text(combo_key, "").lower()
        bad = {"", "unknown", "waiting", "--", "none"}
        return (track not in bad and car not in bad) or combo not in bad

    def _session_combo_key(self, track_key: str = "", car_key: str = "", combo_key: str = "") -> str:
        combo = self._safe_text(combo_key, "")
        if combo and combo.lower() not in {"unknown", "waiting", "--", "none"}:
            return combo
        track = self._safe_text(track_key, "")
        car = self._safe_text(car_key, "")
        if track and car and track.lower() not in {"unknown", "waiting", "--", "none"} and car.lower() not in {"unknown", "waiting", "--", "none"}:
            return f"{track}::{car}"
        return ""

    def _find_local_combo_session(self, combo_key: str = "", track_key: str = "", car_key: str = "") -> str:
        """Find a Team Hub session for the exact track+car combo.

        Track+car is preferred over a loose combo string so two cars at the same
        track never share a Team Hub session accidentally.
        """
        combo = self._safe_text(combo_key, "")
        track = self._safe_text(track_key, "")
        car = self._safe_text(car_key, "")
        team_id = self.store.get("current_team_id") or ""
        if not combo and not track and not car:
            return ""
        exact_track_car = []
        loose_combo = []
        for sid, row in (self.store.get("track_sessions") or {}).items():
            if not isinstance(row, dict):
                continue
            if str(row.get("status") or "").lower() in {"archived", "deleted", "inactive"}:
                continue
            if team_id and row.get("team_id") not in ["", team_id]:
                continue
            row_track = self._safe_text(row.get("track_key"), "")
            row_car = self._safe_text(row.get("car_key"), "")
            row_combo = self._safe_text(row.get("combo_key"), "")
            if track and car and row_track == track and row_car == car:
                exact_track_car.append((sid, row, 0))
            elif combo and row_combo == combo:
                loose_combo.append((sid, row, 1))
        candidates = exact_track_car or loose_combo
        if not candidates:
            return ""
        candidates.sort(key=lambda x: (0 if bool(x[1].get("locked")) else 1, -float(x[1].get("updated_at") or 0)))
        return str(candidates[0][0] or "")

    def ensure_combo_session(self, *, track_key: str = "", car_key: str = "", combo_key: str = "", track_name: str = "", car_name: str = "", goal: str = "") -> Dict[str, Any]:
        """Select or create the rolling Track Session for the exact track+car combo.

        A combo session should mean this car on this track, not just the track.
        Locked/saved sessions are preserved by the backend; unlocked sessions live
        in the rolling memory window.
        """
        combo = self._session_combo_key(track_key=track_key, car_key=car_key, combo_key=combo_key)
        if not self._track_car_combo_ready(track_key=track_key, car_key=car_key, combo_key=combo):
            return {"ok": False, "error": "combo not ready"}
        if not self.store.get("current_team_id"):
            return {"ok": False, "error": "team not verified"}

        local_sid = self._find_local_combo_session(combo_key=combo, track_key=track_key, car_key=car_key)
        if local_sid:
            self.store["current_track_session_id"] = local_sid
            try:
                row = self.store.get("track_sessions", {}).get(local_sid) or {}
                row["updated_at"] = time.time()
                row["last_used_at"] = time.time()
                self.store.setdefault("track_sessions", {})[local_sid] = row
            except Exception:
                pass
            self.save()
            try:
                self.sync_current_context(track_session_id=local_sid)
            except Exception:
                pass
            return {"ok": True, "track_session_id": local_sid, "selected_existing": True}

        session_name = self._combo_session_name(
            track_name=track_name,
            track_key=track_key,
            car_name=car_name,
            car_key=car_key,
            combo_key=combo,
        )

        cloud = self._cloud_post("track_session_ensure_combo", {
            "track_key": track_key,
            "car_key": car_key,
            "combo_key": combo,
            "track_name": track_name,
            "car_name": car_name,
            "session_name": session_name,
            "goal": goal,
        })
        if cloud.get("ok"):
            self._ingest_context(cloud)
            return {"ok": True, "track_session_id": self.store.get("current_track_session_id") or "", "cloud": cloud}
        if self.api_url and self.backend_session_key:
            return cloud
        return self.create_track_session(name=session_name, track_key=track_key, car_key=car_key, combo_key=combo, goal=goal, track_name=track_name, car_name=car_name)

    def toggle_current_session_lock(self, locked: Optional[bool] = None) -> Dict[str, Any]:
        sid = self.store.get("current_track_session_id") or ""
        row = (self.store.get("track_sessions") or {}).get(sid) or {}
        if not sid or not row:
            return {"ok": False, "error": "No Track Session selected."}
        next_locked = (not bool(row.get("locked"))) if locked is None else bool(locked)
        cloud = self._cloud_post("track_session_lock", {"track_session_id": sid, "locked": next_locked})
        if cloud.get("ok"):
            self._ingest_context(cloud)
            return {"ok": True, "locked": next_locked, "track_session_id": sid, "cloud": cloud}
        if self.api_url and self.backend_session_key:
            return cloud
        row["locked"] = next_locked
        row["memory_status"] = "locked" if next_locked else "rolling"
        row["updated_at"] = time.time()
        self.store.setdefault("track_sessions", {})[sid] = row
        self.save()
        return {"ok": True, "locked": next_locked, "track_session_id": sid, "local": True}

    def update_current_session_goal(self, goal: str = "") -> Dict[str, Any]:
        sid = self.store.get("current_track_session_id") or ""
        row = (self.store.get("track_sessions") or {}).get(sid) or {}
        if not sid or not row:
            return {"ok": False, "error": "No Track Session selected."}
        clean_goal = self._safe_text(goal, "")
        cloud = self._cloud_post("track_session_goal", {"track_session_id": sid, "goal": clean_goal})
        if cloud.get("ok"):
            self._ingest_context(cloud)
            return {"ok": True, "track_session_id": sid, "goal": clean_goal, "cloud": cloud}
        if self.api_url and self.backend_session_key:
            return cloud
        row["goal"] = clean_goal
        row["updated_at"] = time.time()
        self.store.setdefault("track_sessions", {})[sid] = row
        self.save()
        return {"ok": True, "track_session_id": sid, "goal": clean_goal, "local": True}

    def delete_current_session(self) -> Dict[str, Any]:
        sid = self.store.get("current_track_session_id") or ""
        row = (self.store.get("track_sessions") or {}).get(sid) or {}
        if not sid or not row:
            return {"ok": False, "error": "No Track Session selected."}
        cloud = self._cloud_post("track_session_delete", {"track_session_id": sid})
        if cloud.get("ok"):
            try:
                self.store.setdefault("track_sessions", {}).pop(sid, None)
                for bid, brow in list((self.store.get("baselines") or {}).items()):
                    if isinstance(brow, dict) and brow.get("track_session_id") == sid:
                        self.store.setdefault("baselines", {}).pop(bid, None)
                self.store["runs"] = [r for r in (self.store.get("runs") or []) if not (isinstance(r, dict) and r.get("track_session_id") == sid)]
            except Exception:
                pass
            self._ingest_context(cloud)
            next_sid = self._safe_text(cloud.get("activeTrackSessionId") or cloud.get("active_track_session_id"), "")
            if sid == self.store.get("current_track_session_id") or self.store.get("current_track_session_id") not in (self.store.get("track_sessions") or {}):
                self.store["current_track_session_id"] = next_sid if next_sid in (self.store.get("track_sessions") or {}) else ""
            self.save()
            return {"ok": True, "track_session_id": sid, "next_track_session_id": self.store.get("current_track_session_id") or "", "cloud": cloud, "message": "Track Session deleted."}
        if self.api_url and self.backend_session_key:
            return cloud
        row["status"] = "archived"
        row["memory_status"] = "deleted"
        row["deleted_at"] = time.time()
        row["updated_at"] = time.time()
        self.store.setdefault("track_sessions", {})[sid] = row
        # Move selection to another active session for the same team if possible.
        team_id = self.store.get("current_team_id") or ""
        next_sid = ""
        for maybe_sid, maybe in (self.store.get("track_sessions") or {}).items():
            if maybe_sid == sid or not isinstance(maybe, dict):
                continue
            if team_id and maybe.get("team_id") not in ["", team_id]:
                continue
            if str(maybe.get("status") or "").lower() in {"archived", "deleted", "inactive"}:
                continue
            next_sid = maybe_sid
            break
        self.store["current_track_session_id"] = next_sid
        self.save()
        return {"ok": True, "track_session_id": sid, "next_track_session_id": next_sid, "local": True, "message": "Track Session deleted."}

    def _repair_local_baseline_slots_for_session(self, track_session_id: str = "") -> None:
        """Keep local Team Hub display to PB + last four per driver/seat.

        This is a client-side safety net for old CMS rows or stale cache. Wix is
        still the source of truth, but the UI should never show endless LAST_4 rows.
        """
        sid = track_session_id or self.store.get("current_track_session_id") or ""
        if not sid:
            return
        baselines = self.store.setdefault("baselines", {})
        groups = {}
        for key, row in list(baselines.items()):
            if not isinstance(row, dict):
                continue
            if row.get("track_session_id") != sid:
                continue
            if str(row.get("status") or "").lower() in {"archived", "deleted", "inactive", "local_archived"}:
                continue
            ident = self._safe_text(row.get("session_key"), "") or self._safe_text(row.get("driver_name"), "Driver")
            groups.setdefault(ident, []).append((key, row))
        now = time.time()
        for _ident, items in groups.items():
            if not items:
                continue
            def lap_key(item):
                row = item[1]
                return self._safe_float(row.get("lap_time_seconds"), 999999) or 999999
            pb_key, pb_row = min(items, key=lap_key)
            remaining = [(k, r) for k, r in items if k != pb_key]
            def recent_key(item):
                row = item[1]
                created = row.get("created_at") or row.get("createdAt") or row.get("updated_at") or row.get("updatedAt") or 0
                try:
                    if isinstance(created, (int, float)):
                        return float(created)
                    # ISO-ish strings sort poorly in local cache; use parse fallback.
                    import datetime as _dt
                    return _dt.datetime.fromisoformat(str(created).replace("Z", "+00:00")).timestamp()
                except Exception:
                    return 0.0
            remaining.sort(key=recent_key, reverse=True)
            keep = [(pb_key, pb_row)] + remaining[:4]
            keep_keys = {k for k, _r in keep}
            for idx, (key, row) in enumerate(keep):
                row["baseline_slot"] = "PB" if idx == 0 else f"LAST_{idx}"
                row["baseline_rank"] = 0 if idx == 0 else idx
                row["status"] = row.get("status") or "cloud"
                row["updated_at"] = row.get("updated_at") or now
                baselines[key] = row
            for key, row in items:
                if key not in keep_keys:
                    row["status"] = "local_archived"
                    row["baseline_slot"] = row.get("baseline_slot") or "ARCHIVED"
                    row["updated_at"] = now
                    baselines[key] = row

    def add_baseline_pack(self, manifest: Dict[str, Any], *, pack_path: str, track_session_id: str = "", active: bool = True) -> Dict[str, Any]:
        if not manifest:
            return {"ok": False, "error": "baseline manifest missing"}
        sid = track_session_id or self.store.get("current_track_session_id") or ""
        manifest_track = self._safe_text(manifest.get("track_key"), "")
        manifest_car = self._safe_text(manifest.get("car_key") or manifest.get("car_name"), "")
        manifest_combo = self._safe_text(manifest.get("combo_key"), "")
        if not sid or manifest_combo:
            existing_sid = self._find_local_combo_session(combo_key=manifest_combo, track_key=manifest_track, car_key=manifest_car)
            if existing_sid:
                sid = existing_sid
                self.store["current_track_session_id"] = sid
        if not sid:
            created = self.ensure_combo_session(track_key=manifest_track, car_key=manifest_car, combo_key=manifest_combo)
            if not created.get("ok"):
                return created
            sid = created.get("track_session_id") or self.store.get("current_track_session_id") or ""
        baseline_id = self._safe_text(manifest.get("pack_id") or manifest.get("baseline_id"), "") or ("base_" + uuid.uuid4().hex[:12])
        team_id = (self.store.get("track_sessions", {}).get(sid) or {}).get("team_id") or self.store.get("current_team_id") or ""
        row = dict(manifest)
        session_row = (self.store.get("track_sessions") or {}).get(sid) or {}
        if not row.get("car_key") and session_row.get("car_key"):
            row["car_key"] = session_row.get("car_key")
        if not row.get("car_name") and session_row.get("car_name"):
            row["car_name"] = session_row.get("car_name")
        if not row.get("track_name") and session_row.get("track_name"):
            row["track_name"] = session_row.get("track_name")
        row.update({
            "baseline_id": baseline_id,
            "track_session_id": sid,
            "team_id": team_id,
            "file_path": pack_path,
            "driver_name": self._safe_text(manifest.get("driver_name"), "Driver"),
            "baseline_slot": manifest.get("baseline_slot") or "LAST_1",
            "session_key": self.backend_session_key,
            "car_key": row.get("car_key") or manifest.get("car_key") or "",
            "car_name": row.get("car_name") or manifest.get("car_name") or "",
            "track_name": row.get("track_name") or manifest.get("track_name") or "",
            "updated_at": time.time(),
            "status": "local",
            "imported": bool(manifest.get("imported")),
        })
        self.store.setdefault("baselines", {})[baseline_id] = row
        try:
            self._repair_local_baseline_slots_for_session(sid)
        except Exception:
            pass
        if active:
            self.store["selected_reference_baseline_id"] = baseline_id
        self.save()
        cloud = self._cloud_upload_baseline(row, pack_path)
        if cloud.get("ok"):
            # The backend relabels PB/LAST_1..LAST_4. Pull fresh state immediately.
            try:
                self.sync_current_context(track_session_id=sid)
            except Exception:
                pass
            try:
                self._repair_local_baseline_slots_for_session(sid)
                self.save()
            except Exception:
                pass
            self._set_sync(True)
        return {"ok": True, "baseline_id": baseline_id, "baseline": self.store.get("baselines", {}).get(baseline_id, row), "cloud": cloud}

    def _resolve_baseline_key(self, baseline_id: str) -> str:
        """Return the local store key for a baseline id, cloud id, pack id, or row id."""
        bid = self._safe_text(baseline_id, "")
        if not bid:
            return ""

        baselines = self.store.get("baselines") or {}
        if bid in baselines:
            return bid

        for key, row in baselines.items():
            if not isinstance(row, dict):
                continue
            aliases = [
                row.get("baseline_id"),
                row.get("baselineId"),
                row.get("pack_id"),
                row.get("packId"),
                row.get("cloud_id"),
                row.get("cloudId"),
                row.get("_id"),
            ]
            if bid in [self._safe_text(x, "") for x in aliases]:
                return key

        return ""

    def set_active_reference(self, baseline_id: str) -> Dict[str, Any]:
        bid = self._safe_text(baseline_id, "")
        key = self._resolve_baseline_key(bid)
        if not key:
            return {"ok": False, "error": f"baseline not found: {bid}"}

        row = self.store.get("baselines", {}).get(key) or {}
        path = str(row.get("file_path") or row.get("path") or "").strip()

        if not path or not os.path.exists(path):
            downloaded = self.ensure_baseline_file(key)
            if not downloaded.get("ok"):
                return {
                    "ok": False,
                    "error": downloaded.get("error") or "Could not download baseline file from Team Hub.",
                    "details": downloaded,
                }
            row = downloaded.get("baseline") or self.store.get("baselines", {}).get(key, row)
            path = str(downloaded.get("path") or row.get("file_path") or "").strip()

        if not path or not os.path.exists(path):
            return {"ok": False, "error": "Team baseline file is missing locally after download."}

        self.store["selected_reference_baseline_id"] = key
        self.save()
        return {"ok": True, "baseline_id": key, "baseline": row}

    def ensure_baseline_file(self, baseline_id: str) -> Dict[str, Any]:
        key = self._resolve_baseline_key(baseline_id)
        if not key:
            return {"ok": False, "error": "baseline not found"}

        row = (self.store.get("baselines") or {}).get(key)
        if not row:
            return {"ok": False, "error": "baseline not found"}

        path = str(row.get("file_path") or row.get("path") or "")
        if path and os.path.exists(path):
            return {"ok": True, "path": path, "baseline": row}

        cloud_baseline_id = self._safe_text(
            row.get("baseline_id") or row.get("baselineId") or row.get("pack_id") or row.get("packId") or key,
            key,
        )
        cloud = self._cloud_post("baseline_download", {"baseline_id": cloud_baseline_id})
        if not cloud.get("ok"):
            return cloud

        file_b64 = str(cloud.get("file_base64") or cloud.get("fileBase64") or "")
        filename = self._safe_text(
            cloud.get("filename") or row.get("file_ref") or row.get("fileRef") or f"{cloud_baseline_id}.valorbase.zip",
            f"{cloud_baseline_id}.valorbase.zip",
        )
        if not file_b64:
            return {"ok": False, "error": "baseline file missing from cloud"}

        safe_name = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in filename)
        path = os.path.join(self.files_dir, safe_name)
        try:
            os.makedirs(self.files_dir, exist_ok=True)
            with open(path, "wb") as f:
                f.write(base64.b64decode(file_b64.encode("ascii")))
            row["file_path"] = path
            self.store.setdefault("baselines", {})[key] = row
            self.save()
            return {"ok": True, "path": path, "baseline": row}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def export_baseline_file(self, baseline_id: str, destination_path: str = "") -> Dict[str, Any]:
        key = self._resolve_baseline_key(baseline_id)
        if not key:
            return {"ok": False, "error": "Baseline not found."}
        ensured = self.ensure_baseline_file(key)
        if not ensured.get("ok"):
            return ensured
        row = ensured.get("baseline") or (self.store.get("baselines") or {}).get(key) or {}
        src_path = str(ensured.get("path") or row.get("file_path") or "").strip()
        if not src_path or not os.path.exists(src_path):
            return {"ok": False, "error": "Baseline file is missing locally."}
        filename = self.baseline_export_filename(row)
        dest = str(destination_path or "").strip()
        if not dest:
            dest = os.path.join(self.files_dir, filename)
        if os.path.isdir(dest):
            dest = os.path.join(dest, filename)
        if not dest.lower().endswith(".valorbase.zip"):
            dest += ".valorbase.zip"
        try:
            os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
            shutil.copy2(src_path, dest)
            return {"ok": True, "path": dest, "filename": os.path.basename(dest), "baseline": row}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def delete_baseline(self, baseline_id: str) -> Dict[str, Any]:
        key = self._resolve_baseline_key(baseline_id)
        if not key:
            return {"ok": False, "error": "Baseline not found."}
        row = (self.store.get("baselines") or {}).get(key) or {}
        cloud_baseline_id = self._safe_text(row.get("baseline_id") or row.get("baselineId") or row.get("pack_id") or key, key)
        cloud = self._cloud_post("baseline_delete", {"baseline_id": cloud_baseline_id})
        if cloud.get("ok") or (not self.api_url or not self.backend_session_key):
            try:
                self.store.setdefault("baselines", {}).pop(key, None)
                if self.store.get("selected_reference_baseline_id") in {key, cloud_baseline_id}:
                    self.store["selected_reference_baseline_id"] = ""
                self.save()
                try:
                    self.sync_current_context()
                except Exception:
                    pass
            except Exception:
                pass
            return {"ok": True, "baseline_id": key, "cloud": cloud, "message": "Baseline deleted from this Track Session."}
        return cloud

    def record_run(self, run: Dict[str, Any]) -> Dict[str, Any]:
        row = dict(run or {})
        if not row:
            return {"ok": False, "error": "run missing"}
        row.setdefault("run_id", "run_" + uuid.uuid4().hex[:12])
        row.setdefault("team_id", self.store.get("current_team_id") or "")
        row.setdefault("track_session_id", self.store.get("current_track_session_id") or "")
        row.setdefault("session_key", self._safe_text(getattr(self, "backend_session_key", ""), ""))
        row.setdefault("created_at", time.time())
        best_sec = self._valid_store_lap_seconds(row.get("best_lap_seconds") or row.get("lap_time_seconds"))
        clean_sec = self._valid_store_lap_seconds(row.get("clean_avg_seconds"))
        if best_sec is None and self._safe_float(row.get("best_lap_seconds") or row.get("lap_time_seconds"), None) is not None:
            row["timing_rejected_reason"] = "impossible lap time"
        row["best_lap_seconds"] = best_sec
        row["clean_avg_seconds"] = clean_sec
        self.store.setdefault("runs", []).append(row)
        self.store["runs"] = self.store["runs"][-800:]
        self.save()
        cloud = self._cloud_post("run_upsert", {"run": row, "track_session_id": row.get("track_session_id") or ""})
        if cloud.get("ok"):
            self._set_sync(True)
        return {"ok": True, "run": row, "cloud": cloud}

    def add_report(self, report: Dict[str, Any]) -> Dict[str, Any]:
        row = dict(report or {})
        row.setdefault("report_id", "report_" + uuid.uuid4().hex[:12])
        row.setdefault("team_id", self.store.get("current_team_id") or "")
        row.setdefault("track_session_id", self.store.get("current_track_session_id") or "")
        row.setdefault("session_key", self._safe_text(getattr(self, "backend_session_key", ""), ""))
        row.setdefault("created_at", time.time())
        self.store.setdefault("reports", {})[row["report_id"]] = row
        self.save()
        cloud = self._cloud_post("report_upsert", {"report": row})
        if cloud.get("ok"):
            self._set_sync(True)
        return {"ok": True, "report": row, "cloud": cloud}

    def sync_current_context(self, track_session_id: str = "") -> Dict[str, Any]:
        sid = track_session_id or self.store.get("current_track_session_id") or ""
        cloud = self._cloud_post("sync_team", {"track_session_id": sid})
        if cloud.get("ok"):
            return self._ingest_context(cloud)
        return cloud

    def _cloud_upload_baseline(self, row: Dict[str, Any], pack_path: str) -> Dict[str, Any]:
        if not pack_path or not os.path.exists(pack_path):
            return {"ok": False, "error": "baseline pack file missing"}
        try:
            with open(pack_path, "rb") as f:
                encoded = base64.b64encode(f.read()).decode("ascii")
            baseline = dict(row or {})
            baseline.update({
                "baseline_id": row.get("baseline_id") or row.get("pack_id") or "",
                "track_session_id": row.get("track_session_id") or self.store.get("current_track_session_id") or "",
                "driver_name": row.get("driver_name") or "Driver",
                "lap_time_seconds": row.get("lap_time_seconds"),
                "lap_time_display": row.get("lap_time_display"),
                "baseline_slot": row.get("baseline_slot") or "LAST_1",
                "track_key": row.get("track_key") or "",
                "car_key": row.get("car_key") or "",
                "combo_key": row.get("combo_key") or "",
                "quality_state": row.get("quality_state") or "",
                "quality_score": row.get("quality_score") or 0,
                "incident_count": row.get("incident_count") or 0,
            })
            filename = self.baseline_export_filename(baseline)
            baseline["export_filename"] = filename
            return self._cloud_post("baseline_upload", {"baseline": baseline, "filename": filename, "file_base64": encoded})
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    # ------------------------------------------------------------------
    # Read helpers for UI / controller
    # ------------------------------------------------------------------
    def selected_reference(self) -> Optional[Dict[str, Any]]:
        bid = self.store.get("selected_reference_baseline_id") or ""
        key = self._resolve_baseline_key(bid) if bid else ""
        return (self.store.get("baselines") or {}).get(key or bid)

    def active_baselines(self, track_session_id: str = "") -> List[Dict[str, Any]]:
        sid = track_session_id or self.store.get("current_track_session_id") or ""
        try:
            self._repair_local_baseline_slots_for_session(sid)
        except Exception:
            pass
        rows = [b for b in (self.store.get("baselines") or {}).values() if (not sid or b.get("track_session_id") == sid) and str(b.get("status") or "").lower() not in {"archived", "deleted", "inactive", "local_archived"}]
        def key(row):
            driver = str(row.get("driver_name") or "Driver").lower()
            slot = str(row.get("baseline_slot") or "LAST_9").upper()
            order = 0 if slot == "PB" else self._safe_int(slot.replace("LAST_", ""), 9)
            lap = self._safe_float(row.get("lap_time_seconds"), 999999) or 999999
            return (driver, order, lap)
        return sorted(rows, key=key)

    def build_context(self, active_reference=None) -> Dict[str, Any]:
        current_team_id = self.store.get("current_team_id") or ""
        try:
            self.store["_current_session_key"] = self._safe_text(getattr(self, "backend_session_key", ""), "")
        except Exception:
            pass
        ctx = TeamHubSemanticsBuilder.build_context(
            self.store,
            current_team_id=current_team_id,
            current_session_id=self.store.get("current_track_session_id") or "",
            active_reference=active_reference or self.selected_reference() or {},
        )
        ctx["sync"] = dict(self.store.get("sync") or {})
        try:
            current_key = self._safe_text(getattr(self, "backend_session_key", ""), "")
            current_member = {}
            if current_team_id and current_key:
                for row in (self.store.get("members") or {}).values():
                    if not isinstance(row, dict):
                        continue
                    if str(row.get("team_id") or "") != str(current_team_id):
                        continue
                    if self._safe_text(row.get("session_key") or row.get("sessionKey"), "") == current_key:
                        current_member = dict(row)
                        break
            ctx["current_member"] = current_member
        except Exception:
            ctx["current_member"] = {}
        try:
            ctx["team_games"] = self.build_team_games_packet(ctx)
        except Exception:
            ctx["team_games"] = {}
        return ctx

    def update_tow_control_live(self, live_field: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Advance the active Tow Control scoring state from main.py's field packet.

        This does not read the SDK. It only consumes the already-built overlay
        field packet and the selected roster pair stored in Team Hub.
        """
        try:
            live_field = live_field if isinstance(live_field, dict) else {}
            sid = self.store.get("current_track_session_id") or ""
            if not sid:
                return {"ok": False, "error": "No Track Session selected."}
            games = self.store.setdefault("team_games", {})
            tow_store = games.setdefault("tow_control", {})
            state = dict(tow_store.get(sid) or {})
            if not state.get("active"):
                return {"ok": True, "active": False, "tow_control": state}
            now = time.time()
            members = self.store.get("members") or {}
            meta = games.get("member_meta") if isinstance(games.get("member_meta"), dict) else {}

            def _member(mid):
                row = members.get(mid) if isinstance(members, dict) else {}
                if not isinstance(row, dict):
                    row = {}
                m = meta.get(mid) if isinstance(meta, dict) else {}
                if not isinstance(m, dict):
                    m = {}
                out = dict(row)
                out.update({k: v for k, v in m.items() if v not in [None, ""]})
                return out

            def _name(row):
                return self._safe_text(row.get("iracing_name") or row.get("iracingName") or row.get("iracing_display_name") or row.get("driver_name") or row.get("driverName"), "")

            def _norm(value):
                import re
                return re.sub(r"\s+", " ", str(value or "").strip()).lower()

            lead_id = self._safe_text(state.get("lead_driver_id"), "")
            chase_id = self._safe_text(state.get("chase_driver_id"), "")
            lead_member = _member(lead_id)
            chase_member = _member(chase_id)
            lead_name = _name(lead_member) or self._safe_text(state.get("lead_name"), "Lead")
            chase_name = _name(chase_member) or self._safe_text(state.get("chase_name"), "Chase")
            rows = [r for r in (live_field.get("standings") or []) if isinstance(r, dict)]
            by_name = {}
            for r in rows:
                name = self._safe_text(r.get("name") or r.get("driver_name") or r.get("driverName"), "")
                if name:
                    by_name[_norm(name)] = r
            lead = by_name.get(_norm(lead_name))
            chase = by_name.get(_norm(chase_name))
            state["lead_name"] = lead_member.get("driver_name") or lead_name or "Lead"
            state["chase_name"] = chase_member.get("driver_name") or chase_name or "Chase"
            state.setdefault("current_run_points", 0)
            state.setdefault("best_run_points", 0)
            state.setdefault("out_of_zone_since", None)
            last_update = float(state.get("last_update_at") or now)
            dt = max(0.0, min(1.0, now - last_update))
            state["last_update_at"] = now
            if not lead or not chase:
                state["zone"] = "waiting"
                state["last_reset_reason"] = "Waiting for both selected teammates to be matched live."
                tow_store[sid] = state
                self.save()
                return {"ok": True, "active": True, "tow_control": state}

            def _float(row, key, default=None):
                try:
                    val = row.get(key)
                    if val in [None, "", "--"]:
                        return default
                    return float(val)
                except Exception:
                    return default

            lead_prog = _float(lead, "absolute_progress", None)
            chase_prog = _float(chase, "absolute_progress", None)
            ref_lap = _float(chase, "last_lap", None) or _float(chase, "best_lap", None) or _float(lead, "last_lap", None) or _float(lead, "best_lap", None) or 90.0
            if lead_prog is None or chase_prog is None:
                state["zone"] = "waiting"
                state["last_reset_reason"] = "Waiting for usable live track position."
            else:
                delta = float(lead_prog) - float(chase_prog)
                while delta < 0.0:
                    delta += 1.0
                while delta > 1.0:
                    delta -= 1.0
                gap = max(0.0, float(delta) * max(20.0, float(ref_lap)))
                state["current_gap"] = round(gap, 3)
                if delta > 0.50:
                    zone = "wrong_order"
                    rate = 0
                elif gap < 0.10:
                    zone = "too_close"
                    rate = 0
                elif gap <= 0.19:
                    zone = "perfect"
                    rate = 4
                elif gap <= 0.29:
                    zone = "great"
                    rate = 3
                elif gap <= 0.39:
                    zone = "good"
                    rate = 2
                elif gap <= 0.50:
                    zone = "in_zone"
                    rate = 1
                else:
                    zone = "too_far"
                    rate = 0
                state["zone"] = zone
                if rate > 0:
                    state["out_of_zone_since"] = None
                    state["current_run_points"] = int(float(state.get("current_run_points") or 0) + max(1.0, rate * max(0.25, dt)))
                    state["best_run_points"] = max(int(state.get("best_run_points") or 0), int(state.get("current_run_points") or 0))
                    state["last_reset_reason"] = "Scoring in tow zone."
                else:
                    if not state.get("out_of_zone_since"):
                        state["out_of_zone_since"] = now
                    if now - float(state.get("out_of_zone_since") or now) >= 0.5:
                        prior = int(state.get("current_run_points") or 0)
                        state["best_run_points"] = max(int(state.get("best_run_points") or 0), prior)
                        state["current_run_points"] = 0
                        state["last_reset_reason"] = f"Run reset: {zone.replace('_', ' ')}."
            # Update a simple leaderboard for this session.
            lb_store = games.setdefault("tow_leaderboard", {})
            lb = [r for r in (lb_store.get(sid) or []) if isinstance(r, dict)]
            chase_display = state.get("chase_name") or chase_name or "Chase"
            found = False
            for row in lb:
                if self._safe_text(row.get("driver_id"), "") == chase_id:
                    row["driver_name"] = chase_display
                    row["best_score"] = max(int(row.get("best_score") or 0), int(state.get("best_run_points") or 0))
                    row["updated_at"] = now
                    found = True
                    break
            if not found:
                lb.append({"driver_id": chase_id, "driver_name": chase_display, "best_score": int(state.get("best_run_points") or 0), "updated_at": now})
            lb_store[sid] = sorted(lb, key=lambda r: -int(r.get("best_score") or 0))[:20]
            tow_store[sid] = state
            # Save gently; this only runs while Tow Control is active.
            self.save()
            return {"ok": True, "active": True, "tow_control": state}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def build_team_games_packet(self, context: Optional[Dict[str, Any]] = None, *, live_field: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        try:
            if TeamGamesEngine is None:
                return {}
            ctx = dict(context or {})
            if not ctx:
                ctx = TeamHubSemanticsBuilder.build_context(
                    self.store,
                    current_team_id=self.store.get("current_team_id") or "",
                    current_session_id=self.store.get("current_track_session_id") or "",
                    active_reference=self.selected_reference() or {},
                )
                ctx["sync"] = dict(self.store.get("sync") or {})
            return TeamGamesEngine.build_packet(ctx, self.store.get("team_games") or {}, live_field=live_field if isinstance(live_field, dict) else None)
        except Exception:
            return {}

    def update_team_game_member(self, member_id: str, *, iracing_name: str = "", color: str = "") -> Dict[str, Any]:
        mid = self._safe_text(member_id, "")
        if not mid:
            return {"ok": False, "error": "member missing"}
        games = self.store.setdefault("team_games", {})
        meta = games.setdefault("member_meta", {})
        row = dict(meta.get(mid) or {})
        if iracing_name not in [None, ""]:
            row["iracing_name"] = self._safe_text(iracing_name, "")
        if color not in [None, ""]:
            row["color"] = self._safe_text(color, "")
        meta[mid] = row
        # Mirror onto the member row when possible so cloud/local context remains self-describing.
        try:
            if mid in (self.store.get("members") or {}):
                if iracing_name not in [None, ""]:
                    self.store["members"][mid]["iracing_name"] = self._safe_text(iracing_name, "")
                if color not in [None, ""]:
                    self.store["members"][mid]["color"] = self._safe_text(color, "")
        except Exception:
            pass
        self.save()
        return {"ok": True, "member_id": mid, "meta": row}

    def update_team_game_settings(self, **kwargs) -> Dict[str, Any]:
        sid = self.store.get("current_track_session_id") or ""
        if not sid:
            return {"ok": False, "error": "No Track Session selected."}
        games = self.store.setdefault("team_games", {})
        session_settings = games.setdefault("session_settings", {})
        cfg = dict(session_settings.get(sid) or {})
        if kwargs.get("reset_target") or kwargs.get("clear_target"):
            for key in (
                "target_time_seconds", "target_locked",
                "pace_box_min_seconds", "pace_box_max_seconds",
                "license_min_seconds", "license_max_seconds",
            ):
                cfg.pop(key, None)
        for key, value in kwargs.items():
            if key in {"reset_target", "clear_target"}:
                continue
            if value in [None, ""]:
                continue
            cfg[str(key)] = value
        session_settings[sid] = cfg
        self.save()
        return {"ok": True, "track_session_id": sid, "settings": cfg}

    def start_tow_control(self, lead_driver_id: str, chase_driver_id: str) -> Dict[str, Any]:
        sid = self.store.get("current_track_session_id") or ""
        if not sid:
            return {"ok": False, "error": "No Track Session selected."}
        lead = self._safe_text(lead_driver_id, "")
        chase = self._safe_text(chase_driver_id, "")
        if not lead or not chase:
            return {"ok": False, "error": "Select both Tow Control drivers."}
        if lead == chase:
            return {"ok": False, "error": "Lead and chase driver must be different."}
        games = self.store.setdefault("team_games", {})
        tow = games.setdefault("tow_control", {})
        tow[sid] = {
            "active": True,
            "lead_driver_id": lead,
            "chase_driver_id": chase,
            "started_at": time.time(),
            "current_run_points": 0,
            "best_run_points": 0,
            "zone": "waiting",
            "last_reset_reason": "Tow Control started. Waiting for live gap.",
        }
        self.save()
        return {"ok": True, "track_session_id": sid, "tow_control": tow[sid]}

    def stop_tow_control(self) -> Dict[str, Any]:
        sid = self.store.get("current_track_session_id") or ""
        games = self.store.setdefault("team_games", {})
        tow = games.setdefault("tow_control", {})
        state = dict(tow.get(sid) or {})
        state["active"] = False
        state["zone"] = "idle"
        state["last_reset_reason"] = "Tow Control stopped."
        if sid:
            tow[sid] = state
        self.save()
        return {"ok": True, "track_session_id": sid, "tow_control": state}

# ---------------------------------------------------------------------------
# Compatibility aliases
# ---------------------------------------------------------------------------
try:
    TeamHubEngine
except NameError:
    TeamHubEngine = ValorTeamHubEngine

__all__ = [
    "ValorTeamHubEngine",
    "TeamHubEngine",
]
