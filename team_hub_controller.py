
"""
VALOR TEAM HUB CONTROLLER
Bridges main.py, Team Hub storage, Baseline Packs, reports, and Team PTT.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import webbrowser
import html
from pathlib import Path
from typing import Any, Dict, Optional

try:
    import pandas as pd
except Exception:
    pd = None

from team_hub_semantics import TeamHubSemanticsBuilder
from report_engine import ValorReportEngine


class ValorTeamHubController:
    def __init__(self, app, team_engine, baseline_engine):
        self.app = app
        self.team_engine = team_engine
        self.baseline_engine = baseline_engine
        self.report_engine = ValorReportEngine(getattr(app, "config", None) or getattr(app, "Config", None), baseline_engine=baseline_engine, app=app)

    def context(self) -> Dict[str, Any]:
        active = getattr(self.app, "active_reference", {}) or {}
        ctx = self.team_engine.build_context(active_reference=active)
        # Team Games can use the latest overlay field packet for live teammate
        # awareness, but it never reads the SDK directly. Main owns field truth.
        try:
            live_field = getattr(self.app, "_last_overlay_field_packet", {}) or {}
            if hasattr(self.team_engine, "build_team_games_packet"):
                ctx["team_games"] = self.team_engine.build_team_games_packet(ctx, live_field=live_field)
        except Exception:
            ctx.setdefault("team_games", {})
        return ctx

    def handle_ui_action(self, action: str) -> Dict[str, Any]:
        action = str(action or "").strip()
        if not action:
            return {"ok": False, "message": "No Team Hub action."}
        if action == "team_hub_refresh":
            return {"ok": True, "message": "Team Hub refreshed.", "context": self.context()}
        if action == "team_hub_default":
            driver = self._driver_name()
            result = self.team_engine.ensure_default_session(team_name="Local Valor Team", driver_name=driver, track_key=getattr(self.app, "current_track_key", ""), car_key=getattr(self.app, "current_car_name", ""), combo_key=getattr(self.app, "current_combo_key", ""))
            return {"ok": bool(result.get("ok")), "message": "Team Hub default session ready.", "context": self.context()}
        if action.startswith("team_set_reference:"):
            bid = action.split(":", 1)[1].strip()
            return self.set_reference(bid)
        if action == "team_restore_valor_reference":
            fn = getattr(self.app, "_restore_valor_official_reference", None)
            if callable(fn):
                ok, msg = fn()
                return {"ok": bool(ok), "message": msg, "context": self.context()}
            return {"ok": False, "message": "Valor reference restore unavailable."}
        if action.startswith("team_generate_report"):
            # V4.0: Report actions carry the selected report type and exact
            # Comparison A/B baseline IDs:
            #   team_generate_report:<report_type>:<a_id>:<b_id>
            # Older builds emitted malformed variants, so keep compatibility
            # while making the explicit selector IDs win over any stale UI text.
            parsed = self._parse_report_action(action)
            return self.generate_report(
                report_type_hint=parsed.get("report_type", ""),
                report_inputs_override=parsed,
            )
        if action.startswith("team_game_member:"):
            # team_game_member:<member_id>:<urlencoded iracing name>:<color>
            try:
                import urllib.parse
                parts = action.split(":", 3)
                member_id = urllib.parse.unquote(parts[1]) if len(parts) > 1 else ""
                iracing_name = urllib.parse.unquote(parts[2]) if len(parts) > 2 else ""
                color = urllib.parse.unquote(parts[3]) if len(parts) > 3 else ""
                result = self.team_engine.update_team_game_member(member_id, iracing_name=iracing_name, color=color)
                return {"ok": bool(result.get("ok")), "message": result.get("error") or "Roster live-awareness settings saved.", "context": self.context()}
            except Exception as e:
                return {"ok": False, "message": f"Roster update failed: {type(e).__name__}: {e}", "context": self.context()}
        if action.startswith("team_games_settings:"):
            try:
                import urllib.parse, json
                raw = urllib.parse.unquote(action.split(":", 1)[1])
                data = json.loads(raw) if raw else {}
                result = self.team_engine.update_team_game_settings(**(data if isinstance(data, dict) else {}))
                return {"ok": bool(result.get("ok")), "message": result.get("error") or "Team game settings saved.", "context": self.context()}
            except Exception as e:
                return {"ok": False, "message": f"Team game settings failed: {type(e).__name__}: {e}", "context": self.context()}
        if action.startswith("team_tow_start:"):
            try:
                import urllib.parse
                raw = action.split(":", 1)[1]
                parts = raw.split(":", 1)
                lead = urllib.parse.unquote(parts[0]) if len(parts) > 0 else ""
                chase = urllib.parse.unquote(parts[1]) if len(parts) > 1 else ""
                result = self.team_engine.start_tow_control(lead, chase)
                return {"ok": bool(result.get("ok")), "message": result.get("error") or "Tow Control started.", "context": self.context()}
            except Exception as e:
                return {"ok": False, "message": f"Tow Control failed: {type(e).__name__}: {e}", "context": self.context()}
        if action == "team_tow_stop":
            result = self.team_engine.stop_tow_control()
            return {"ok": bool(result.get("ok")), "message": result.get("error") or "Tow Control stopped.", "context": self.context()}
        return {"ok": False, "message": f"Unknown Team Hub action: {action}"}

    def _driver_name(self) -> str:
        try:
            fn = getattr(self.app, "_team_driver_name", None)
            if callable(fn):
                name = str(fn() or "").strip()
                if name:
                    return name
        except Exception:
            pass
        try:
            gui = getattr(self.app, "gui", None)
            if gui is not None and hasattr(gui, "driver_name"):
                val = gui.driver_name.get()
                if val:
                    return str(val).strip()
        except Exception:
            pass
        return "Driver"

    def add_pack_to_current_session(self, manifest: Dict[str, Any], path: str, active: bool = True) -> Dict[str, Any]:
        manifest = dict(manifest or {})
        manifest["driver_name"] = self._driver_name()
        ctx = self.context()
        if ctx.get("team_name") and ctx.get("team_name") != "No team selected":
            manifest.setdefault("team_name", ctx.get("team_name"))
        self.team_engine.ensure_default_session(
            team_name=ctx.get("team_name") or "Local Valor Team",
            driver_name=self._driver_name(),
            track_key=manifest.get("track_key") or getattr(self.app, "current_track_key", ""),
            car_key=getattr(self.app, "current_car_name", ""),
            combo_key=manifest.get("combo_key") or getattr(self.app, "current_combo_key", ""),
        )
        return self.team_engine.add_baseline_pack(manifest, pack_path=path, active=active)

    def set_reference(self, baseline_id: str) -> Dict[str, Any]:
        result = self.team_engine.set_active_reference(baseline_id)
        if not result.get("ok"):
            return {"ok": False, "message": result.get("error", "Baseline not found."), "context": self.context()}
        baseline = result.get("baseline") or {}
        loader = getattr(self.app, "_apply_team_reference_baseline", None)
        if callable(loader):
            ok, msg = loader(baseline)
            return {"ok": bool(ok), "message": msg, "context": self.context()}
        return {"ok": False, "message": "Team reference loader unavailable.", "context": self.context()}


    def export_baseline(self, baseline_id: str, destination_path: str = "") -> Dict[str, Any]:
        result = self.team_engine.export_baseline_file(baseline_id, destination_path)
        return {"ok": bool(result.get("ok")), "message": result.get("error") or f"Baseline exported: {result.get('path')}", "export": result, "context": self.context()}

    def delete_baseline(self, baseline_id: str) -> Dict[str, Any]:
        result = self.team_engine.delete_baseline(baseline_id)
        return {"ok": bool(result.get("ok")), "message": result.get("message") or result.get("error") or "Baseline deleted.", "context": self.context()}

    def answer_ptt(self, text: str) -> Optional[str]:
        context = self.context()
        return TeamHubSemanticsBuilder.answer_question(text, context)

    def generate_report(self, report_type_hint: str = "", report_inputs_override: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        context = self.context()
        report_inputs = self._report_inputs_from_gui()
        override = dict(report_inputs_override or {}) if isinstance(report_inputs_override, dict) else {}
        report_type_hint = str(report_type_hint or override.get("report_type") or "").strip()
        if report_type_hint:
            report_inputs["report_type"] = self._normalize_report_type_hint(report_type_hint)
        # Explicit IDs from the Generate Report button must override stale
        # combobox text. This fixes reports repeatedly using the same cached
        # comparison pair after the user changes selectors.
        for key in ("comparison_a", "comparison_b", "comparisonA", "comparisonB", "a", "b"):
            val = str(override.get(key) or "").strip()
            if val:
                report_inputs[key] = val
        if report_inputs:
            context["report_inputs"] = report_inputs
        context = self._hydrate_report_context_for_offline_use(context, report_inputs)
        context["_runtime"] = self._build_report_runtime_context(context, report_inputs)
        try:
            result = self.report_engine.generate_team_report(context, report_inputs=report_inputs)
        except Exception as exc:
            result = {"ok": False, "error": f"Report generation crashed: {type(exc).__name__}: {exc}"}

        if result.get("ok"):
            self.team_engine.add_report(result)
            path = os.path.abspath(str(result.get("path") or ""))
            open_result = self._open_report_file(path)
            result["open_result"] = open_result
            if open_result.get("ok"):
                self._log_to_gui(f"TEAM HUB: Report opened — {path}", "#22d3ee")
                message = f"Team report generated and opened: {path}"
            else:
                self._log_to_gui(f"TEAM HUB: Report saved but did not open automatically — {path}", "#ffaa00")
                err = str(open_result.get("error") or "open failed")
                self._log_to_gui(f"TEAM HUB: Report open detail — {err}", "#ffaa00")
                message = f"Team report generated but did not open automatically: {path}"
            return {"ok": True, "message": message, "report": result, "context": context}

        # Do not fail silently. If the accurate telemetry report cannot be built
        # offline, open a readable diagnostic report that lists exactly which
        # trace/selector/registry piece is missing. This keeps the Generate
        # Report button visibly useful while protecting telemetry truth.
        err = str(result.get("error") or "Report generation failed.")
        diag = self._write_report_diagnostic_html(err, context, report_inputs, result)
        if diag.get("path"):
            open_result = self._open_report_file(diag.get("path"))
            result["diagnostic_report"] = diag
            result["open_result"] = open_result
            self._log_to_gui(f"TEAM HUB: Report diagnostic opened — {diag.get('path')}", "#ffaa00")
            return {"ok": False, "message": err + f" Diagnostic opened: {diag.get('path')}", "report": result, "context": context}
        return {"ok": False, "message": err, "context": context}


    def _write_report_diagnostic_html(self, error: str, context: Dict[str, Any], report_inputs: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
        try:
            report_dir = getattr(getattr(self, "report_engine", None), "report_dir", "") or ""
            if not report_dir:
                try:
                    report_dir = self.team_engine._runtime_path("reports")
                except Exception:
                    report_dir = os.path.join(os.getcwd(), "reports")
            os.makedirs(report_dir, exist_ok=True)
            path = os.path.join(report_dir, f"team_hub_report_diagnostic_{int(__import__('time').time())}.html")
            ctx = context if isinstance(context, dict) else {}
            runtime = ctx.get("_runtime") or {}
            rows = ctx.get("active_baselines") or []
            def esc(v):
                return html.escape(str(v if v is not None else ""))
            baseline_rows = []
            for b in rows:
                if not isinstance(b, dict):
                    continue
                baseline_rows.append(
                    "<tr>" +
                    f"<td>{esc(b.get('driver_name') or b.get('driverName'))}</td>" +
                    f"<td>{esc(b.get('baseline_slot') or b.get('baselineSlot') or b.get('slot'))}</td>" +
                    f"<td>{esc(b.get('lap_time_display') or b.get('lapTimeDisplay') or b.get('lap_time_seconds'))}</td>" +
                    f"<td>{esc(b.get('baseline_id') or b.get('baselineId') or b.get('pack_id') or b.get('packId') or b.get('_id'))}</td>" +
                    f"<td>{esc(b.get('file_path') or b.get('path') or b.get('pack_path'))}</td>" +
                    f"<td>{esc(b.get('report_warning') or '')}</td>" +
                    "</tr>"
                )
            if not baseline_rows:
                baseline_rows.append("<tr><td colspan='6'>No active baseline rows were available in this Team Hub session.</td></tr>")
            html_doc = f"""<!doctype html><html><head><meta charset='utf-8'><title>Valor Team Hub Report Diagnostic</title>
<style>body{{background:#05080f;color:#edf5ff;font-family:Segoe UI,Arial,sans-serif;padding:28px}}.card{{background:#0d1320;border:1px solid #263246;border-radius:16px;padding:18px;margin:16px 0}}h1{{color:#ffb74a}}h2{{color:#22d3ee}}code,pre{{background:#10192a;border:1px solid #263246;border-radius:10px;padding:10px;display:block;white-space:pre-wrap}}table{{width:100%;border-collapse:collapse}}td,th{{border-bottom:1px solid #263246;padding:8px;text-align:left;vertical-align:top}}th{{color:#ffb74a}}</style></head><body>
<h1>Valor Team Hub Report Diagnostic</h1>
<div class='card'><h2>Why the report did not generate</h2><p>{esc(error)}</p></div>
<div class='card'><h2>Selected report inputs</h2><pre>{esc(__import__('json').dumps(report_inputs or {}, indent=2, default=str))}</pre></div>
<div class='card'><h2>Offline combo context</h2><pre>{esc(__import__('json').dumps({{'team':ctx.get('team_name'),'session':ctx.get('track_session_name'),'track_session_id':ctx.get('track_session_id'),'combo_key':ctx.get('combo_key'),'track_key':ctx.get('track_key'),'car_key':ctx.get('car_key'),'runtime_combo':runtime.get('current_combo_key'),'runtime_track':runtime.get('current_track_key'),'runtime_car':runtime.get('car_name'),'turn_profiles':len(runtime.get('turn_profiles') or []),'geometry_points':len(runtime.get('geometry_points') or []),'official_trace_loaded':bool(runtime.get('official_trace_df') is not None)}}, indent=2, default=str))}</pre></div>
<div class='card'><h2>Session baselines available</h2><table><thead><tr><th>Driver</th><th>Slot</th><th>Lap</th><th>ID</th><th>File path</th><th>Warning</th></tr></thead><tbody>{''.join(baseline_rows)}</tbody></table></div>
<div class='card'><h2>What to fix</h2><ol><li>Click Sync Team once.</li><li>Make sure the selected Team Session is the correct track + car combo.</li><li>Choose a baseline that has a local/cloud .valorbase.zip trace.</li><li>If using Valor Official offline, confirm that combo exists in valor_baselines.json and the baseline CSV is bundled.</li></ol></div>
</body></html>"""
            with open(path, "w", encoding="utf-8") as f:
                f.write(html_doc)
            return {"ok": True, "path": path}
        except Exception as exc:
            return {"ok": False, "error": f"diagnostic write failed: {type(exc).__name__}: {exc}"}

    @staticmethod
    def _parse_report_action(action: str) -> Dict[str, Any]:
        raw = str(action or "").strip()
        payload = {"report_type": "", "comparison_a": "", "comparison_b": ""}
        prefix = "team_generate_report"
        if not raw.startswith(prefix):
            return payload

        # Preferred V4.2 format:
        #   team_generate_report|report_type|comparison_a_id|comparison_b_id
        # This avoids colon collisions from Windows file paths and makes selector
        # routing deterministic.
        if raw.startswith(prefix + "|"):
            parts = raw.split("|", 3)
            if len(parts) >= 2:
                payload["report_type"] = parts[1].strip()
            if len(parts) >= 3:
                payload["comparison_a"] = parts[2].strip()
                payload["a"] = parts[2].strip()
            if len(parts) >= 4:
                payload["comparison_b"] = parts[3].strip()
                payload["b"] = parts[3].strip()
            return payload

        tail = raw[len(prefix):]
        # Older format: team_generate_report:<type>:<a_id>:<b_id>
        # Split at most 3 times so a later colon in a Windows path does not
        # destroy the route.
        if tail.startswith(":"):
            parts = tail[1:].split(":", 2)
            if len(parts) >= 1:
                payload["report_type"] = parts[0].strip()
            if len(parts) >= 2:
                payload["comparison_a"] = parts[1].strip()
                payload["a"] = parts[1].strip()
            if len(parts) >= 3:
                payload["comparison_b"] = parts[2].strip()
                payload["b"] = parts[2].strip()
            return payload

        # Compatibility for accidental variants like team_generate_reportvisual.
        tail = tail.strip(":|_- ")
        if tail:
            payload["report_type"] = tail
        return payload

    @staticmethod
    def _normalize_report_type_hint(value: str) -> str:
        text = str(value or "").strip().lower().replace("_", " ").replace("-", " ")
        if not text:
            return "Visual Input Map"
        if "horizontal" in text or "graph" in text or "telemetry" in text:
            return "Horizontal Telemetry Graphs"
        if "summary" in text or "team" in text:
            return "Team Summary"
        if "visual" in text or "input" in text or "map" in text or text in {"vis", "v"}:
            return "Visual Input Map"
        return value

    def _open_report_file(self, path: str) -> Dict[str, Any]:
        """Open a generated HTML report with explicit browser fallbacks.

        V4.2 keeps the V3.6 direct-browser behavior because Windows can accept
        a .html handoff, flicker, and still not show the file. Always copy the
        report path to the clipboard and fall back to Explorer selection.
        """
        raw_path = str(path or "").strip()
        if not raw_path:
            return {"ok": False, "error": "empty report path"}
        abs_path = os.path.abspath(raw_path)
        if not os.path.exists(abs_path):
            return {"ok": False, "error": f"report file missing: {abs_path}", "path": abs_path}

        errors = []
        try:
            uri = Path(abs_path).resolve().as_uri()
        except Exception as exc:
            errors.append(f"as_uri: {type(exc).__name__}: {exc}")
            uri = "file:///" + abs_path.replace("\\", "/")

        try:
            self._copy_text_to_clipboard(abs_path)
        except Exception as exc:
            errors.append(f"clipboard: {type(exc).__name__}: {exc}")

        for name, exe in self._browser_candidates():
            try:
                if not exe or not os.path.exists(exe):
                    continue
                args = [exe]
                lname = name.lower()
                if "edge" in lname or "chrome" in lname:
                    args.append("--new-window")
                elif "firefox" in lname:
                    args.append("-new-window")
                args.append(uri)
                kwargs = {}
                if sys.platform.startswith("win"):
                    flags = 0
                    for attr in ("CREATE_NEW_PROCESS_GROUP", "DETACHED_PROCESS", "CREATE_NO_WINDOW"):
                        try:
                            flags |= int(getattr(subprocess, attr))
                        except Exception:
                            pass
                    if flags:
                        kwargs["creationflags"] = flags
                subprocess.Popen(args, **kwargs)
                return {"ok": True, "method": f"explicit browser: {name}", "path": abs_path, "uri": uri}
            except Exception as exc:
                errors.append(f"{name}: {type(exc).__name__}: {exc}")

        try:
            if sys.platform.startswith("win"):
                subprocess.Popen(["rundll32.exe", "url.dll,FileProtocolHandler", uri])
                return {"ok": True, "method": "rundll32 FileProtocolHandler", "path": abs_path, "uri": uri}
        except Exception as exc:
            errors.append(f"rundll32: {type(exc).__name__}: {exc}")

        try:
            opened = webbrowser.open_new_tab(uri)
            if opened:
                return {"ok": True, "method": "webbrowser.open_new_tab", "path": abs_path, "uri": uri}
            errors.append("webbrowser.open_new_tab returned False")
        except Exception as exc:
            errors.append(f"webbrowser: {type(exc).__name__}: {exc}")

        for candidate in (uri, abs_path):
            try:
                if hasattr(os, "startfile"):
                    os.startfile(candidate)  # type: ignore[attr-defined]
                    return {"ok": True, "method": f"os.startfile({candidate[:12]})", "path": abs_path, "uri": uri}
            except Exception as exc:
                errors.append(f"os.startfile: {type(exc).__name__}: {exc}")

        try:
            if sys.platform.startswith("win"):
                subprocess.Popen(["explorer.exe", "/select,", abs_path])
            else:
                webbrowser.open(Path(os.path.dirname(abs_path)).resolve().as_uri())
            return {"ok": False, "method": "explorer_select_fallback", "path": abs_path, "uri": uri, "error": "; ".join(errors)}
        except Exception as exc:
            errors.append(f"explorer fallback: {type(exc).__name__}: {exc}")

        return {"ok": False, "path": abs_path, "uri": uri, "error": "; ".join(errors) or "unknown open failure"}

    def _browser_candidates(self):
        candidates = []
        def add(name, path):
            if path and path not in [p for _n, p in candidates]:
                candidates.append((name, path))
        for exe_name, label in [
            ("msedge", "Microsoft Edge"),
            ("chrome", "Google Chrome"),
            ("firefox", "Firefox"),
        ]:
            try:
                found = shutil.which(exe_name)
                if found:
                    add(label, found)
            except Exception:
                pass
        env = os.environ
        pf = env.get("PROGRAMFILES", r"C:\Program Files")
        pfx86 = env.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        local = env.get("LOCALAPPDATA", "")
        known = [
            ("Microsoft Edge", os.path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe")),
            ("Microsoft Edge", os.path.join(pfx86, "Microsoft", "Edge", "Application", "msedge.exe")),
            ("Google Chrome", os.path.join(pf, "Google", "Chrome", "Application", "chrome.exe")),
            ("Google Chrome", os.path.join(pfx86, "Google", "Chrome", "Application", "chrome.exe")),
            ("Google Chrome", os.path.join(local, "Google", "Chrome", "Application", "chrome.exe")) if local else ("", ""),
            ("Firefox", os.path.join(pf, "Mozilla Firefox", "firefox.exe")),
            ("Firefox", os.path.join(pfx86, "Mozilla Firefox", "firefox.exe")),
        ]
        for name, path in known:
            add(name, path)
        return [(n, p) for n, p in candidates if n and p]

    def _copy_text_to_clipboard(self, text: str) -> bool:
        try:
            root = getattr(getattr(self.app, "gui", None), "root", None) or getattr(self.app, "root", None)
            if root is not None:
                root.clipboard_clear()
                root.clipboard_append(str(text or ""))
                try:
                    root.update_idletasks()
                except Exception:
                    pass
                return True
        except Exception:
            pass
        return False

    def _log_to_gui(self, message: str, color: str = "#22d3ee"):
        try:
            gui = getattr(self.app, "gui", None)
            log = getattr(gui, "log_message", None)
            if callable(log):
                log(str(message or ""), color)
        except Exception:
            pass

    def _report_inputs_from_gui(self) -> Dict[str, Any]:
        gui = getattr(self.app, "gui", None)
        out: Dict[str, Any] = {}
        try:
            getter = getattr(gui, "get_team_report_inputs", None)
            if callable(getter):
                data = getter() or {}
                if isinstance(data, dict):
                    out.update(data)
        except Exception:
            pass
        # Compatibility with earlier Team Hub report UI passes that used
        # Tk StringVars directly on the GUI. Missing attrs are ignored.
        for attr, key in [
            ("team_report_type_var", "report_type"),
            ("team_report_compare_a_var", "comparison_a"),
            ("team_report_compare_b_var", "comparison_b"),
            ("team_report_a_var", "comparison_a"),
            ("team_report_b_var", "comparison_b"),
        ]:
            try:
                var = getattr(gui, attr, None)
                if var is not None and hasattr(var, "get"):
                    val = str(var.get() or "").strip()
                    if val:
                        out[key] = val
            except Exception:
                pass
        return out

    def _hydrate_report_context_for_offline_use(self, context: Dict[str, Any], report_inputs: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Make Team Hub report generation independent of the live iRacing session.

        Reports should be review tools: they must work from the selected Team
        Hub track session, local/cloud baseline packs, and Valor's local registry
        files even when iRacing is closed. This method downloads/repairs the
        baseline pack paths needed by the report, and keeps the context scoped to
        the selected Team Hub session instead of current live SDK state.
        """
        ctx = dict(context or {})
        rows = [dict(x) for x in (ctx.get("active_baselines") or []) if isinstance(x, dict)]
        selected_ids = self._selected_report_baseline_ids(report_inputs or {})

        # If the selected dropdown contains Fastest Team Baseline, the GUI usually
        # sends the fastest row id. Keep a fallback here so older UI states still
        # hydrate the fastest candidate.
        if any(str(v or "").strip().lower().replace(" ", "") in {"fastestteambaseline", "fastestteam", "fastest"} for v in selected_ids):
            fastest = self._fastest_baseline_row(rows)
            if fastest:
                selected_ids.append(self._baseline_identity(fastest))

        # Hydrate the selected rows first. Then opportunistically hydrate any row
        # that already has a local path, so teammate selections and the dropdown
        # remain stable without forcing every cloud file to download.
        wanted = {self._norm_identity(x) for x in selected_ids if x and str(x).upper() not in {"VALOR_OFFICIAL", "VALOR"}}
        hydrated = []
        for row in rows:
            bid = self._baseline_identity(row)
            should_ensure = bool(self._norm_identity(bid) in wanted)
            local_path = str(row.get("file_path") or row.get("path") or row.get("pack_path") or "").strip()
            if local_path:
                should_ensure = True
            if should_ensure and bid and hasattr(self.team_engine, "ensure_baseline_file"):
                try:
                    ensured = self.team_engine.ensure_baseline_file(bid)
                    if ensured.get("ok"):
                        fixed = dict(ensured.get("baseline") or row)
                        if ensured.get("path"):
                            fixed["file_path"] = ensured.get("path")
                        row.update(fixed)
                    else:
                        row.setdefault("report_warning", ensured.get("error") or "baseline file unavailable")
                except Exception as exc:
                    row.setdefault("report_warning", f"baseline file unavailable: {type(exc).__name__}")
            hydrated.append(row)
        ctx["active_baselines"] = hydrated

        # Add explicit offline review wording for the report engine/HTML.
        warnings = list(ctx.get("report_warnings") or [])
        if not ctx.get("combo_key"):
            warnings.append("Selected Team Hub session has no combo key. Report may fall back to trace percentage instead of verified combo data.")
        ctx["report_warnings"] = warnings
        return ctx

    @staticmethod
    def _norm_identity(value: Any) -> str:
        import re
        return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())

    def _baseline_identity(self, row: Dict[str, Any]) -> str:
        row = row or {}
        for key in ("baseline_id", "baselineId", "pack_id", "packId", "cloud_id", "cloudId", "_id", "id"):
            val = str(row.get(key) or "").strip()
            if val:
                return val
        return str(row.get("file_path") or row.get("path") or "").strip()

    def _selected_report_baseline_ids(self, report_inputs: Dict[str, Any]) -> list:
        ids = []
        src = report_inputs if isinstance(report_inputs, dict) else {}
        for key in ("comparison_a", "comparison_b", "comparisonA", "comparisonB", "a", "b", "comparison_a_id", "comparison_b_id"):
            val = str(src.get(key) or "").strip()
            if val:
                ids.append(val)
        return ids

    def _fastest_baseline_row(self, rows):
        best = None
        best_sec = None
        for row in rows or []:
            try:
                sec = float(row.get("lap_time_seconds") or row.get("lapTimeSeconds") or 999999.0)
            except Exception:
                sec = 999999.0
            if sec <= 0:
                continue
            if best is None or sec < best_sec:
                best = row
                best_sec = sec
        return best

    def _session_combo_context(self, context: Dict[str, Any]) -> Dict[str, str]:
        ctx = context if isinstance(context, dict) else {}
        store = getattr(self.team_engine, "store", {}) if getattr(self, "team_engine", None) is not None else {}
        session = {}
        try:
            sid = str(ctx.get("track_session_id") or (store.get("current_track_session_id") if isinstance(store, dict) else "") or "").strip()
            session = dict(((store.get("track_sessions") or {}).get(sid) or {})) if sid and isinstance(store, dict) else {}
        except Exception:
            session = {}

        def pick(*vals):
            for val in vals:
                text = str(val or "").strip()
                if text and text.lower() not in {"unknown", "--", "none"}:
                    return text
            return ""

        combo_key = pick(ctx.get("combo_key"), session.get("combo_key"))
        track_key = pick(ctx.get("track_key"), session.get("track_key"))
        car_key = pick(ctx.get("car_key"), session.get("car_key"))
        track_name = pick(ctx.get("track_name"), session.get("track_name"), session.get("name"))
        car_name = pick(ctx.get("car_name"), session.get("car_name"))

        # Baseline manifests can carry the combo even when the cloud session row
        # was created before track/car fields were filled. Use those as fallback.
        for b in ctx.get("active_baselines") or []:
            if not isinstance(b, dict):
                continue
            combo_key = combo_key or pick(b.get("combo_key"), b.get("comboKey"))
            track_key = track_key or pick(b.get("track_key"), b.get("trackKey"))
            car_key = car_key or pick(b.get("car_key"), b.get("carKey"))
            track_name = track_name or pick(b.get("track_name"), b.get("trackName"))
            car_name = car_name or pick(b.get("car_name"), b.get("carName"))
            if combo_key and (track_key or track_name) and (car_key or car_name):
                break

        return {
            "combo_key": combo_key,
            "track_key": track_key,
            "car_key": car_key,
            "track_name": track_name,
            "car_name": car_name,
        }

    def _build_report_runtime_context(self, context: Optional[Dict[str, Any]] = None, report_inputs: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        app = self.app
        ctx = context if isinstance(context, dict) else {}
        combo_ctx = self._session_combo_context(ctx)
        runtime: Dict[str, Any] = {
            "current_combo_key": combo_ctx.get("combo_key", ""),
            "current_track_key": combo_ctx.get("track_key", ""),
            "human_track_name": combo_ctx.get("track_name", ""),
            "car_name": combo_ctx.get("car_name", "") or combo_ctx.get("car_key", ""),
            "offline_context": True,
            "report_scope": "team_hub_selected_session",
        }

        # Only use live app state as a fallback. The selected Team Hub session is
        # the truth for report generation, so reports work with iRacing closed.
        try:
            runtime["current_combo_key"] = runtime.get("current_combo_key") or str(getattr(app, "current_combo_key", "") or "")
            runtime["current_track_key"] = runtime.get("current_track_key") or str(getattr(app, "current_track_key", "") or "")
            runtime["human_track_name"] = runtime.get("human_track_name") or str(getattr(app, "human_track_name", "") or "")
            runtime["car_name"] = runtime.get("car_name") or str(getattr(app, "current_car_name", "") or "")
        except Exception:
            pass

        combo_key = runtime.get("current_combo_key") or ""
        track_key = runtime.get("current_track_key") or ""
        car_key = combo_ctx.get("car_key") or ""

        runtime["combo_meta"] = self._lookup_registry_row(getattr(app, "combo_meta", {}) or {}, combo_key, track_key, car_key) or {}
        runtime["official_lap_time_seconds"] = self._official_lap_time_seconds(runtime, combo_key, track_key, car_key)

        # Offline geometry from Valor registry first. Live overlay geometry is a
        # fallback only. This keeps the true track map available in Team Hub review.
        runtime["geometry_points"] = self._load_offline_geometry_points(combo_key, track_key, car_key)
        if not runtime.get("geometry_points"):
            try:
                fn = getattr(app, "_build_overlay_map_geometry_points", None)
                if callable(fn):
                    runtime["geometry_points"] = fn(max_points=720) or []
            except Exception:
                runtime["geometry_points"] = []
        if not runtime.get("geometry_points"):
            try:
                fn = getattr(app, "_resolve_map_geometry", None)
                if callable(fn):
                    runtime["track_geometry_df"] = fn()
            except Exception:
                pass

        runtime["turn_profiles"] = self._load_offline_turn_profiles(combo_key, track_key, car_key, ctx)
        if not runtime.get("turn_profiles"):
            try:
                runtime["turn_profiles"] = [dict(t) for t in (getattr(getattr(app, "analyzer", None), "active_turn_profiles", []) or []) if isinstance(t, dict)]
            except Exception:
                runtime["turn_profiles"] = []

        runtime["official_trace_df"] = self._load_official_baseline_df(combo_key=combo_key, track_key=track_key, car_key=car_key)
        runtime["official_source"] = "registry" if runtime.get("official_trace_df") is not None else "unavailable"
        return runtime

    def _alias_keys(self, *values):
        aliases = []
        for value in values:
            text = str(value or "").strip()
            if not text:
                continue
            aliases.append(text)
            aliases.append(text.lower())
            aliases.append(text.replace(" ", "_"))
            aliases.append(text.replace("-", "_"))
            aliases.append(self._norm_identity(text))
        # preserve order, remove blanks/dupes
        out = []
        seen = set()
        for a in aliases:
            if a and a not in seen:
                out.append(a)
                seen.add(a)
        return out

    def _lookup_registry_row(self, registry, combo_key="", track_key="", car_key=""):
        if not isinstance(registry, dict):
            return None
        for key in self._alias_keys(combo_key, track_key, f"{track_key}_{car_key}", f"{track_key}__{car_key}"):
            if key in registry:
                return registry.get(key)
        wanted = {self._norm_identity(x) for x in [combo_key, f"{track_key}_{car_key}", f"{track_key}__{car_key}"] if x}
        for key, val in registry.items():
            nk = self._norm_identity(key)
            if nk in wanted or any(w and w in nk for w in wanted):
                return val
        return None

    def _official_lap_time_seconds(self, runtime, combo_key="", track_key="", car_key=""):
        for val in [
            (runtime.get("combo_meta") or {}).get("baseline_lap_time_seconds") if isinstance(runtime.get("combo_meta"), dict) else None,
            (runtime.get("combo_meta") or {}).get("optimal_lap_time_seconds") if isinstance(runtime.get("combo_meta"), dict) else None,
            (runtime.get("combo_meta") or {}).get("lap_time_seconds") if isinstance(runtime.get("combo_meta"), dict) else None,
        ]:
            sec = self._parse_lap_time_seconds(val)
            if sec:
                return sec
        try:
            # Only use the live optimal string if it matches the same combo or no
            # better offline value exists.
            if combo_key and combo_key == str(getattr(self.app, "current_combo_key", "") or ""):
                return self._parse_lap_time_seconds(getattr(self.app, "optimal_lap_time_str", ""))
        except Exception:
            pass
        return None

    def _load_offline_turn_profiles(self, combo_key="", track_key="", car_key="", context: Optional[Dict[str, Any]] = None):
        app = self.app
        rows = self._lookup_registry_row(getattr(app, "turn_profiles", {}) or {}, combo_key, track_key, car_key)
        if not rows:
            rows = self._lookup_registry_row(getattr(app, "corner_maps", {}) or {}, track_key, track_key, car_key)
        out = [dict(t) for t in (rows or []) if isinstance(t, dict)] if isinstance(rows, list) else []
        if out:
            return out
        for b in (context or {}).get("active_baselines") or []:
            path = str((b or {}).get("file_path") or "").strip() if isinstance(b, dict) else ""
            if not path or not os.path.exists(path) or self.baseline_engine is None:
                continue
            try:
                loaded = self.baseline_engine.load_pack(path)
                turns = [dict(t) for t in (loaded.get("turn_profiles") or []) if isinstance(t, dict)]
                if turns:
                    return turns
            except Exception:
                pass
        return []

    def _load_offline_geometry_points(self, combo_key="", track_key="", car_key=""):
        registry = getattr(self.app, "track_geometries", {}) or {}
        row = self._lookup_registry_row(registry, combo_key, track_key, car_key)
        points = self._extract_geometry_points(row)
        if points:
            return points
        # Some registries are nested by track, then variants/layouts. Search one
        # level down before falling back.
        if isinstance(row, dict):
            for val in row.values():
                points = self._extract_geometry_points(val)
                if points:
                    return points
        return []

    def _extract_geometry_points(self, value):
        """Extract real track geometry from every known Valor/Data Manager shape.

        V4.4 fixes the circle-map report bug. Data Manager geometry may be
        stored as {pct:[...], x:[...], y:[...]}, as a list of point dicts, as a
        DataFrame, or as nested dictionaries. Earlier report builds only handled
        list/dict point rows, so valid registry geometry was missed and the
        report fell back to a circle.
        """
        if value is None:
            return []

        def _as_num(v):
            try:
                if v in [None, "", "--", "Unknown", "Unavailable"]:
                    return None
                return float(v)
            except Exception:
                return None

        def _from_parallel_arrays(blob):
            if not isinstance(blob, dict):
                return []
            p_arr = None
            for key in ("pct", "p", "lap_dist_pct", "lapDistPct", "lap_distance_pct", "lapDistancePct", "lap_pct"):
                if key in blob:
                    p_arr = blob.get(key)
                    break
            x_arr = None
            for key in ("x", "X", "world_x", "worldX", "pos_x", "position_x", "track_x"):
                if key in blob:
                    x_arr = blob.get(key)
                    break
            y_arr = None
            for key in ("y", "Y", "world_y", "worldY", "pos_y", "position_y", "track_y"):
                if key in blob:
                    y_arr = blob.get(key)
                    break
            if not isinstance(p_arr, (list, tuple)) or not isinstance(x_arr, (list, tuple)) or not isinstance(y_arr, (list, tuple)):
                return []
            n = min(len(p_arr), len(x_arr), len(y_arr))
            out = []
            for i in range(n):
                pp = _as_num(p_arr[i]); x = _as_num(x_arr[i]); y = _as_num(y_arr[i])
                if pp is None or x is None or y is None:
                    continue
                # Some Data Manager exports store pct as 0-100. Normalize.
                if abs(pp) > 2.0:
                    pp = pp / 100.0
                out.append({"p": pp % 1.0, "x": x, "y": y})
            return sorted(out, key=lambda r: r["p"])

        if hasattr(value, "columns"):
            try:
                cols = {str(c).lower(): c for c in value.columns}
                pcol = cols.get("lap_dist_pct") or cols.get("p") or cols.get("pct") or cols.get("lapdistpct") or cols.get("lap_distance_pct")
                xcol = cols.get("x") or cols.get("world_x") or cols.get("pos_x") or cols.get("position_x") or cols.get("track_x")
                ycol = cols.get("y") or cols.get("world_y") or cols.get("pos_y") or cols.get("position_y") or cols.get("track_y")
                if pcol and xcol and ycol:
                    out = []
                    for _, r in value.iterrows():
                        pp = _as_num(r[pcol]); x = _as_num(r[xcol]); y = _as_num(r[ycol])
                        if pp is None or x is None or y is None:
                            continue
                        if abs(pp) > 2.0:
                            pp = pp / 100.0
                        out.append({"p": pp % 1.0, "x": x, "y": y})
                    return sorted(out, key=lambda r: r["p"])
            except Exception:
                return []

        if isinstance(value, list):
            out = []
            for i, p in enumerate(value):
                if isinstance(p, dict):
                    pp = p.get("p", p.get("lap_dist_pct", p.get("pct", p.get("lapPct", p.get("lap_distance_pct")))))
                    x = p.get("x", p.get("X", p.get("world_x", p.get("worldX", p.get("pos_x", p.get("position_x"))))))
                    y = p.get("y", p.get("Y", p.get("world_y", p.get("worldY", p.get("pos_y", p.get("position_y"))))))
                elif isinstance(p, (list, tuple)) and len(p) >= 3:
                    pp, x, y = p[0], p[1], p[2]
                else:
                    continue
                try:
                    pp = float(pp)
                    if abs(pp) > 2.0:
                        pp = pp / 100.0
                    out.append({"p": pp % 1.0, "x": float(x), "y": float(y)})
                except Exception:
                    pass
            return sorted(out, key=lambda r: r["p"])

        if isinstance(value, dict):
            # Data Manager's most common geometry artifact: three parallel arrays.
            pts = _from_parallel_arrays(value)
            if pts:
                return pts
            for key in ("points", "geometry_points", "track_geometry_points", "geometry", "map_points", "track_map", "path", "centerline", "center_line", "racing_line"):
                pts = self._extract_geometry_points(value.get(key))
                if pts:
                    return pts
            # Some registries are nested by layout/config. Search children before
            # treating the dictionary as p -> {x,y}.
            for child_key, child_val in value.items():
                if isinstance(child_val, (dict, list)):
                    pts = self._extract_geometry_points(child_val)
                    if pts:
                        return pts
            # Dict of p -> {x,y} or p -> [x,y].
            out = []
            for k, v in value.items():
                try:
                    pp = float(k)
                    if abs(pp) > 2.0:
                        pp = pp / 100.0
                    pp = pp % 1.0
                except Exception:
                    continue
                try:
                    if isinstance(v, dict):
                        x, y = float(v.get("x")), float(v.get("y"))
                    elif isinstance(v, (list, tuple)) and len(v) >= 2:
                        x, y = float(v[0]), float(v[1])
                    else:
                        continue
                    out.append({"p": pp, "x": x, "y": y})
                except Exception:
                    pass
            return sorted(out, key=lambda r: r["p"])
        return []

    def _parse_lap_time_seconds(self, value):
        try:
            text = str(value or "").strip()
            if not text or text.lower() == "unavailable":
                return None
            if ":" in text:
                mins, secs = text.split(":", 1)
                return int(mins) * 60.0 + float(secs)
            return float(text)
        except Exception:
            return None

    def _load_official_baseline_df(self, combo_key: str = "", track_key: str = "", car_key: str = ""):
        if pd is None:
            return None
        app = self.app
        try:
            baselines = getattr(app, "baselines", {}) or {}
            rel = self._lookup_registry_row(baselines, combo_key, track_key, car_key)
            if isinstance(rel, dict):
                rel = rel.get("path") or rel.get("file") or rel.get("csv") or rel.get("baseline") or rel.get("baseline_path")
            path = ""
            if rel and hasattr(app, "_resource_path"):
                try:
                    path = app._resource_path(rel)
                except Exception:
                    path = str(rel or "")
            elif rel:
                path = str(rel or "")
            if path and os.path.exists(path):
                return pd.read_csv(path)
        except Exception:
            pass

        # Last offline fallback: search bundled/runtime baseline folders for a
        # CSV whose filename matches the selected combo/track/car. This keeps
        # Team Hub reports independent of the live iRacing session when the
        # registry stores a relative path differently than the packaged app.
        try:
            candidates = []
            roots = []
            for rel_root in ["baselines", "data", "", "_internal/baselines"]:
                try:
                    if hasattr(app, "_resource_path"):
                        roots.append(app._resource_path(rel_root))
                except Exception:
                    pass
                try:
                    roots.append(os.path.join(os.getcwd(), rel_root))
                except Exception:
                    pass
            wanted = [self._norm_identity(x) for x in [combo_key, f"{track_key}_{car_key}", f"{track_key}__{car_key}", track_key, car_key] if x]
            seen = set()
            for root in roots:
                root = os.path.abspath(str(root or ""))
                if not root or root in seen or not os.path.isdir(root):
                    continue
                seen.add(root)
                for dirpath, _dirs, files in os.walk(root):
                    for name in files:
                        if not str(name).lower().endswith(".csv"):
                            continue
                        n = self._norm_identity(name)
                        score = sum(1 for w in wanted if w and w in n)
                        if score > 0:
                            candidates.append((score, os.path.join(dirpath, name)))
            if candidates:
                candidates.sort(key=lambda x: (-x[0], len(x[1])))
                return pd.read_csv(candidates[0][1])
        except Exception:
            pass

        # Fallback: if the analyzer still has the official context for this same
        # combo, use it. Never require iRacing for this path.
        try:
            active_ref = getattr(app, "active_reference", {}) or {}
            current_combo = str(getattr(app, "current_combo_key", "") or "")
            if active_ref.get("source") == "valor_official" and (not combo_key or combo_key == current_combo):
                return getattr(getattr(app, "analyzer", None), "active_baseline_data", None)
        except Exception:
            pass
        return None


# ---------------------------------------------------------------------------
# Compatibility aliases
# ---------------------------------------------------------------------------
try:
    TeamHubController
except NameError:
    TeamHubController = ValorTeamHubController

__all__ = [
    "ValorTeamHubController",
    "TeamHubController",
]
