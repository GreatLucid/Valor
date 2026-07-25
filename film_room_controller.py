# film_room_controller.py
"""
VALOR FILM ROOM CONTROLLER

Film Room-only voice flow layer. This module does not read iRacing directly and
never touches live coaching state. main.py passes the active Valor controller in;
this module calls existing replay/Film Room helpers and keeps the review focus
state that makes follow-up questions feel natural.
"""
import re
import time

from film_room_semantics import FilmRoomSemanticsBuilder

try:
    from oval_semantics import summarize_oval_packet_for_radio
except Exception:
    summarize_oval_packet_for_radio = None


_NUMBER_WORDS = {
    "zero": 0, "oh": 0,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20,
}


class FilmRoomController:
    """Voice/replay controller for Film Room only.

    Contract:
    - handle(app, driver_text, film_room_packet=None) returns None or a dict.
    - If handled=True and continue_to_ai=False, main.py should speak `spoken`.
    - If continue_to_ai=True, main.py should keep routing to the existing AI path
      using the returned `film_room_packet`.
    """

    def __init__(self):
        self.review_focus = {
            "turn_name": None,
            "turn_num": None,
            "lap": None,
            "selector": None,
            "source": None,
            "updated_at": 0.0,
        }
        self.last_best_worst_pair = None
        self.last_command_feedback = "Viewing: --"
        # FR05: Coaching Eyes is opt-in. It reacts while replay plays, but only
        # to meaningful Film Room moments and with strict cooldowns.
        self.coaching_eyes_mode = "off"  # off | quiet | on
        self._eyes_last_spoken_at = 0.0
        self._eyes_seen_keys = set()
        self._eyes_last_key = None
        # UI-facing silent insight log. Entries are created only when Coaching
        # Eyes emits a real insight. The UI can use the stable id for Dive Deeper.
        self.coaching_eyes_log = []
        self._eyes_next_id = 1

    # ------------------------------------------------------------------
    # Public entry
    # ------------------------------------------------------------------
    def handle(self, app, driver_text, film_room_packet=None):
        text = str(driver_text or "").strip()
        if not text:
            return None
        t = self._norm(text)

        packet = self._packet(app, film_room_packet)
        if packet:
            self._push_worst_three_to_gui(app, packet)
            self._push_moments_to_gui(app, packet)
            self._push_coaching_eyes_to_gui(app)

        # 0) Coaching Eyes mode control. Opt-in only; never runs outside Film Room.
        eyes_cmd = self._handle_coaching_eyes_command(app, text, t)
        if eyes_cmd:
            return eyes_cmd

        # 0b) Coaching Eyes follow-up. This is how PTT can act on a silent
        # insight after the ding: "dive deeper", "compare that insight", etc.
        eyes_dive = self._handle_coaching_eyes_dive_text(app, text, t, packet)
        if eyes_dive:
            return eyes_dive

        # 1) Pure replay controls first. These should not go through LLM.
        control = self._handle_replay_control(app, text, t)
        if control:
            return control

        # 2) Race-moment index navigation: start, finish, incidents, passes,
        # lost positions, pressure moments, and big delta swings.
        moment = self._handle_race_moment_requests(app, text, t, packet)
        if moment:
            return moment

        # 3) Worst-three knowledge / session review navigation.
        worst = self._handle_worst_turn_requests(app, text, t, packet)
        if worst:
            return worst

        # 3) Best/worst versions of a turn. This uses FilmRoomSemanticsBuilder,
        # not a new fake memory structure.
        version = self._handle_best_worst_version(app, text, t, packet)
        if version:
            return version

        # 4) Explicit Film Room turn questions move the replay and answer from
        # Valor's existing turn-analysis data. This stays Film Room-only and does
        # not update live target-turn state.
        turn_query = self._explicit_turn_query(text)
        if turn_query and self._is_turn_analysis_question(t):
            ok, msg = app._jump_to_turn_center(turn_query)
            if msg:
                try:
                    app.gui.log_message(f"FILM ROOM ACTION: {msg}", "#3399ff" if ok else "#ff3333")
                except Exception:
                    pass
            if not ok:
                return {"handled": True, "continue_to_ai": False, "spoken": msg or "I couldn't get to that turn."}
            refreshed = self._safe_refresh_packet(app) or packet
            focused_name = self._turn_name_from_query(app, turn_query) or turn_query
            self._set_focus(app, turn_name=focused_name, selector="current", source="turn_question", packet=refreshed)
            spoken = self._build_turn_spoken_answer(app, text, focused_name, packet=refreshed, selector="current")
            return {"handled": True, "continue_to_ai": False, "spoken": spoken or "I'm on that turn. Ask me what you want to compare." , "film_room_packet": refreshed}

        # 5) Follow-up questions use current Film Room review focus.
        if self._is_context_followup(t):
            refreshed = self._safe_refresh_packet(app) or packet
            spoken = self._build_turn_spoken_answer(app, text, self.review_focus.get("turn_name"), packet=refreshed, selector=self.review_focus.get("selector"))
            if spoken:
                return {"handled": True, "continue_to_ai": False, "spoken": spoken, "film_room_packet": refreshed}
            return {"handled": True, "continue_to_ai": True, "film_room_packet": refreshed}

        return None

    # ------------------------------------------------------------------
    # UI action entry
    # ------------------------------------------------------------------
    def handle_ui_action(self, app, action, film_room_packet=None):
        """Handle Film Room UI-only buttons without touching live mode.

        Current actions:
        - film_eyes_dive:<insight_id>  -> jump to the insight turn/moment,
          pause replay, and produce the same best-vs-worst coaching comparison
          PTT can produce.
        """
        raw = str(action or "").strip()
        if not raw:
            return {"handled": False, "ok": False, "spoken": "No Film Room action was provided."}
        if raw.startswith("film_eyes_dive:"):
            ident = raw.split(":", 1)[1].strip()
            row = self._find_coaching_eyes_log_row(ident)
            if not row:
                return {"handled": True, "ok": False, "spoken": "That Coaching Eyes insight is no longer in the active log."}
            return self._dive_deeper_on_insight(app, row, packet=self._packet(app, film_room_packet))
        if raw.startswith("film_turn_show_current:"):
            turn_query = raw.split(":", 1)[1].strip()
            if not turn_query:
                return {"handled": True, "ok": False, "spoken": "No turn was provided."}
            ok, msg = app._jump_to_turn_center(turn_query)
            packet = self._safe_refresh_packet(app) if ok else self._packet(app, film_room_packet)
            resolved = self._turn_name_from_query(app, turn_query) or turn_query
            if ok:
                self._set_focus(app, turn_name=resolved, selector="current", source="worst_three_show_current", packet=packet)
            return {
                "handled": True,
                "ok": bool(ok),
                "spoken": msg or (f"Showing {resolved} on this lap." if ok else f"I couldn't jump to {resolved} on this lap."),
                "film_room_packet": packet,
            }
        return {"handled": False, "ok": False, "spoken": f"Unknown Film Room action: {raw}"}

    # ------------------------------------------------------------------
    # FR05: Coaching Eyes mode
    # ------------------------------------------------------------------
    def _handle_coaching_eyes_command(self, app, text, t):
        """Enable/disable Film Room auto-insights. This is Film Room-only and
        does not touch live coaching state."""
        if not re.search(r"\b(coaching eyes|coach eyes|engineer eyes|watch with me|talk through|review with me)\b", t):
            return None

        if re.search(r"\b(off|stop|disable|shut|quiet down)\b", t) and not re.search(r"\bquiet\b", t):
            self.coaching_eyes_mode = "off"
            self._push_coaching_eyes_to_gui(app)
            return self._action_result(app, "Coaching Eyes off. I’ll stay quiet unless you ask.", ok=True, review_line="Coaching Eyes: off")

        if re.search(r"\b(quiet|light|minimal)\b", t):
            self.coaching_eyes_mode = "quiet"
            self._eyes_seen_keys.clear()
            self._push_coaching_eyes_to_gui(app)
            return self._action_result(app, "Coaching Eyes quiet. I’ll only call the major Film Room moments.", ok=True, review_line="Coaching Eyes: quiet")

        if re.search(r"\b(full|active|more|on|enable|start|watch|talk)\b", t):
            self.coaching_eyes_mode = "on"
            self._eyes_seen_keys.clear()
            self._push_coaching_eyes_to_gui(app)
            return self._action_result(app, "Coaching Eyes on. I’ll react only when the replay reaches something worth studying.", ok=True, review_line="Coaching Eyes: on")

        return self._action_result(
            app,
            "Coaching Eyes is the Film Room watch-with-me mode. Say coaching eyes quiet, coaching eyes on, or coaching eyes off.",
            ok=True,
            review_line=f"Coaching Eyes: {self.coaching_eyes_mode}",
        )

    def maybe_coaching_eyes(self, app, film_room_packet=None, *, replay_playing=False, replay_time=None):
        """Return one short auto-insight while replay is playing, or None.

        Guardrails:
        - opt-in only
        - Film Room packet only
        - cooldowns
        - no speech while PTT/coaching audio is already active
        - meaningful moments only
        """
        mode = str(getattr(self, "coaching_eyes_mode", "off") or "off").lower().strip()
        if mode not in {"quiet", "on"}:
            return None
        if not bool(replay_playing):
            return None
        packet = self._packet(app, film_room_packet)
        if not isinstance(packet, dict) or not packet:
            return None

        try:
            if bool(getattr(app.audio, "is_speaking", False)):
                return None
            active_cat = ""
            if hasattr(app, "_active_audio_category"):
                active_cat = str(app._active_audio_category() or "").lower()
            if active_cat in {"ptt", "coaching", "spotter", "racecraft", "flag"}:
                return None
        except Exception:
            pass

        now = time.time()
        cooldown = 18.0 if mode == "quiet" else 12.0
        if (now - float(getattr(self, "_eyes_last_spoken_at", 0.0) or 0.0)) < cooldown:
            return None

        try:
            rt = float(replay_time) if replay_time not in [None, "", "--"] else None
        except Exception:
            rt = None
        if rt is None:
            rt = self._packet_replay_time(packet)

        candidate = self._coaching_eyes_candidate(app, packet, replay_time=rt, mode=mode)
        if not candidate:
            return None
        try:
            key, spoken, focus_line, meta = candidate
        except Exception:
            key, spoken, focus_line, meta = None, None, None, {}
        if not key or not spoken:
            return None
        if key in self._eyes_seen_keys:
            return None
        self._eyes_seen_keys.add(key)
        # Keep the seen set bounded for long replay watches.
        if len(self._eyes_seen_keys) > 80:
            self._eyes_seen_keys = set(list(self._eyes_seen_keys)[-40:])
        self._eyes_last_key = key
        self._eyes_last_spoken_at = now
        row = self._remember_coaching_eyes_insight(app, key, spoken, focus_line, meta or {}, packet)
        if focus_line:
            self._set_gui_focus(app, focus_line)
        if row:
            # Return the human-readable line for the console log. Main plays a
            # ding only; it does not speak Coaching Eyes automatically.
            return row.get("text") or spoken
        return spoken

    def _coaching_eyes_candidate(self, app, packet, *, replay_time=None, mode="quiet"):
        # 1) Race/key moments from FR04. These are safest because they point at
        # information Valor already indexed from lap memory.
        moment = self._nearest_active_moment(app, packet, replay_time=replay_time, window=3.25 if mode == "quiet" else 4.5)
        if moment:
            key = self._moment_key(moment)
            spoken = self._coaching_eyes_moment_line(moment)
            line = self._moment_focus_line(moment)
            meta = self._coaching_eyes_meta_from_moment(moment)
            return key, spoken, line, meta

        # 2) Oval Film Room semantics, only when the app is explicitly in Oval mode.
        turn_name = str(packet.get("turn") or packet.get("focused_turn") or "").strip()
        if self._is_oval_film_room_active(app) and turn_name and turn_name not in {"--", "None"}:
            oval_packet = self._oval_packet_for_turn_answer(app, "coaching eyes", turn_name, packet=packet, selector="current")
            if isinstance(oval_packet, dict) and oval_packet.get("available"):
                confidence = self._safe_float(oval_packet.get("confidence"), 0.0) or 0.0
                summary = str(oval_packet.get("summary") or "").strip()
                cue = str(oval_packet.get("coaching_cue") or "").strip()
                primary = oval_packet.get("primary_issue") if isinstance(oval_packet.get("primary_issue"), dict) else {}
                code = str(primary.get("code") or "oval").strip() or "oval"
                if confidence >= 0.34 and (summary or cue):
                    lap = packet.get("lap")
                    key = f"oval_weak_turn:{turn_name}:lap:{lap}:issue:{code}"
                    spoken = f"Oval read at {turn_name}: {summary or cue}"
                    meta = {
                        "source": "oval_film_room",
                        "turn_name": turn_name,
                        "lap": lap,
                        "selector": "current",
                        "root_cause": code,
                        "oval_summary": summary,
                    }
                    return key, spoken, f"Coaching Eyes: {turn_name}", meta

        # 3) Worst-three / repeated-turn insight when the replay is inside a known weak turn.
        if turn_name and turn_name not in {"--", "None"}:
            sem = self._turn_semantics(packet, turn_name)
            if isinstance(sem, dict) and sem:
                avg = self._safe_float(sem.get("avg_loss"), 0.0) or 0.0
                root = str(sem.get("repeated_root_cause") or sem.get("root_cause") or "").strip()
                repeat_count = int(self._safe_float(sem.get("repeated_root_count"), 0) or 0)
                worst_lap = sem.get("worst_turn_lap")
                lap = packet.get("lap")
                is_worst_three = any(
                    FilmRoomSemanticsBuilder._turn_key(row.get("turn")) == FilmRoomSemanticsBuilder._turn_key(turn_name)
                    for row in self._worst_turns(packet)
                    if isinstance(row, dict)
                )
                if is_worst_three and (avg >= 0.08 or repeat_count >= 2):
                    key = f"weak_turn:{turn_name}:lap:{lap}:root:{root or 'loss'}"
                    if root and root not in {"Unknown", "--"}:
                        spoken = f"This is one of the weak spots: {turn_name}. Watch the {root}; that pattern shows up more than once."
                    else:
                        spoken = f"This is one of the weak spots: {turn_name}. Watch the input trace through the middle and exit."
                    selector = "current"
                    if worst_lap not in [None, "", "--"] and str(worst_lap) == str(lap):
                        selector = "worst"
                        spoken = f"This is the worst saved version of {turn_name}. Watch the inputs here; this is where the loss is built."
                    meta = {
                        "source": "weak_turn",
                        "turn_name": turn_name,
                        "lap": lap,
                        "selector": selector,
                        "root_cause": root,
                        "avg_loss": avg,
                    }
                    return key, spoken, f"Coaching Eyes: {turn_name}", meta

        # 3) Full Coaching Eyes mode can also react to a clear static analysis frame,
        # but quiet mode deliberately skips these to avoid over-talking.
        if mode == "on":
            tech = str(packet.get("technique_synthesis") or packet.get("stage_chain_summary") or packet.get("technique_exact") or "").strip()
            loss = self._safe_float(packet.get("current_time_loss"), None)
            turn = str(packet.get("turn") or "this turn")
            if tech and (loss is None or loss >= 0.10):
                key = f"frame:{turn}:{packet.get('lap')}:{round(float(loss or 0.0), 2)}:{tech[:24]}"
                spoken = f"Pause here if you want to study it. {tech[:150]}"
                meta = {
                    "source": "analysis_frame",
                    "turn_name": turn,
                    "lap": packet.get("lap"),
                    "selector": "current",
                    "loss": loss,
                }
                return key, spoken, f"Coaching Eyes: {turn}", meta
        return None

    def _packet_replay_time(self, packet):
        try:
            raw = packet.get("replay_time")
            if isinstance(raw, (int, float)):
                return float(raw)
            text = str(raw or "").replace("s", "").strip()
            if ":" in text:
                mins, secs = text.split(":", 1)
                return float(mins) * 60.0 + float(secs)
            return float(text)
        except Exception:
            return None

    def _nearest_active_moment(self, app, packet, *, replay_time=None, window=3.25):
        moments = self._moment_index(app, packet)
        if not moments:
            return None
        # If exact session time is unavailable, use the lap/turn identity for
        # worst-turn/big-loss moments. This still prevents random narration.
        best = None
        best_dt = None
        for m in moments:
            if not isinstance(m, dict):
                continue
            st = self._safe_float(m.get("session_time"), None)
            if st is not None and replay_time is not None:
                dt = abs(float(st) - float(replay_time))
                if dt <= float(window) and (best is None or dt < best_dt):
                    best, best_dt = m, dt
        if best is not None:
            return best

        lap = str(packet.get("lap") or "").strip()
        turn = FilmRoomSemanticsBuilder._turn_key(packet.get("turn") or packet.get("focused_turn"))
        if lap and turn:
            for m in moments:
                kind = str(m.get("kind") or "").lower()
                if kind not in {"worst_turn", "biggest_loss", "biggest_gain"}:
                    continue
                mlap = str(m.get("lap") or "").strip()
                mturn = FilmRoomSemanticsBuilder._turn_key(m.get("turn_name"))
                if mlap == lap and mturn and mturn == turn:
                    return m
        return None

    def _moment_key(self, m):
        return f"moment:{m.get('kind')}:{m.get('session_time')}:{m.get('lap')}:{m.get('turn_name')}:{m.get('label')}"

    def _moment_focus_line(self, m):
        label = str(m.get("label") or m.get("kind") or "Moment")
        lap = m.get("lap")
        turn = str(m.get("turn_name") or "").strip()
        bits = [label]
        if lap not in [None, "", "--"]:
            bits.append(f"Lap {lap}")
        if turn:
            bits.append(turn)
        return "Coaching Eyes: " + " · ".join(bits)

    def _coaching_eyes_moment_line(self, m):
        kind = str(m.get("kind") or "moment").lower()
        label = str(m.get("label") or "moment")
        lap = m.get("lap")
        turn = str(m.get("turn_name") or "").strip()
        detail = str(m.get("detail") or "").strip()
        where = ""
        if lap not in [None, "", "--"]:
            where += f", lap {lap}"
        if turn:
            where += f", {turn}"
        if kind == "incident":
            return f"Important moment here{where}. Pause if you want to inspect the car placement and inputs before the incident."
        if kind == "overtake":
            return f"This is the pass window{where}. Watch where the run starts, not just where the move finishes."
        if kind == "lost_position":
            return f"This is where the position gets away{where}. Look at the exit and whether you had to compromise the next straight."
        if kind == "pressure":
            return f"Traffic pressure moment{where}. This is a good spot to review whether the defense hurt the lap."
        if kind == "biggest_loss":
            return f"Biggest loss moment{where}. Pause here if you want the detailed turn comparison."
        if kind == "biggest_gain":
            return f"Good reference moment{where}. This is one of the cleaner versions to compare against."
        if kind == "worst_turn":
            extra = f" {detail}." if detail and detail not in {"Unknown", "--"} else ""
            return f"Worst-turn reference here{where}.{extra} Ask me to compare this to your best version."
        if kind == "best_lap":
            return f"Best lap window{where}. Use this as the rhythm reference."
        if kind == "start":
            return f"Start of the run{where}. Watch the launch, traffic, and first braking reference."
        if kind == "finish":
            return f"Final lap window{where}. Good place to review how the run ended."
        return f"Key Film Room moment here: {label}{where}."

    def _push_coaching_eyes_to_gui(self, app):
        try:
            if hasattr(app.gui, "update_film_coaching_eyes_status"):
                app.gui.update_film_coaching_eyes_status(str(self.coaching_eyes_mode or "off"))
        except Exception:
            pass
        try:
            if hasattr(app.gui, "update_film_coaching_eyes_log"):
                app.gui.update_film_coaching_eyes_log(list(getattr(self, "coaching_eyes_log", []) or []))
        except Exception:
            pass

    def _handle_coaching_eyes_dive_text(self, app, text, t, packet):
        wants = any(p in str(t or "") for p in [
            "dive deeper", "dig deeper", "go deeper", "open that insight", "show that insight",
            "compare that insight", "what about that insight", "tell me about that insight",
            "explain that insight", "coaching eyes insight", "coach eyes insight",
        ])
        if not wants:
            return None
        row = None
        # "insight 2" or "second insight" can target an older row; otherwise use latest.
        m = re.search(r"\binsight\s+(\d+)\b", t)
        if m:
            try:
                idx = int(m.group(1)) - 1
                rows = list(getattr(self, "coaching_eyes_log", []) or [])
                if 0 <= idx < len(rows):
                    row = rows[idx]
            except Exception:
                row = None
        if row is None:
            rows = list(getattr(self, "coaching_eyes_log", []) or [])
            row = rows[0] if rows else None
        if not row:
            return {"handled": True, "continue_to_ai": False, "spoken": "I do not have a Coaching Eyes insight in the log yet."}
        result = self._dive_deeper_on_insight(app, row, packet=packet)
        if not isinstance(result, dict):
            return None
        return {
            "handled": True,
            "continue_to_ai": False,
            "spoken": result.get("spoken") or "I'm on that insight.",
            "film_room_packet": result.get("film_room_packet") or packet,
        }

    def _coaching_eyes_meta_from_moment(self, moment):
        m = dict(moment or {})
        return {
            "source": "moment",
            "moment_kind": m.get("kind"),
            "label": m.get("label"),
            "turn_name": m.get("turn_name"),
            "lap": m.get("lap"),
            "selector": m.get("kind") or "moment",
            "session_time": m.get("session_time"),
            "session_num": m.get("session_num"),
            "detail": m.get("detail"),
        }

    def _remember_coaching_eyes_insight(self, app, key, spoken, focus_line, meta, packet):
        meta = dict(meta or {})
        packet = packet if isinstance(packet, dict) else {}
        turn_name = str(meta.get("turn_name") or packet.get("turn") or packet.get("focused_turn") or "").strip()
        if turn_name in {"", "--", "None"}:
            turn_name = None
        lap = meta.get("lap")
        if lap in [None, "", "--"]:
            lap = packet.get("lap")
        turn_num = self._turn_num_for_turn(app, turn_name, packet=packet, meta=meta) if turn_name else None
        source = str(meta.get("source") or "coaching_eyes")
        selector = str(meta.get("selector") or meta.get("moment_kind") or "current")
        try:
            insight_id = int(getattr(self, "_eyes_next_id", 1) or 1)
            self._eyes_next_id = insight_id + 1
        except Exception:
            insight_id = int(time.time() * 1000)
        title_bits = []
        if turn_num:
            title_bits.append(f"T{turn_num}")
        elif turn_name:
            title_bits.append(turn_name)
        if lap not in [None, "", "--"]:
            title_bits.append(f"Lap {lap}")
        label = str(meta.get("label") or meta.get("moment_kind") or source).replace("_", " ").title()
        if label and label not in {"None", "--"}:
            title_bits.append(label)
        title = " · ".join(title_bits) if title_bits else "Coaching Eyes"
        text = str(spoken or "").strip()
        if turn_num and not re.search(r"\bturn\s+" + re.escape(str(turn_num)) + r"\b|\bt" + re.escape(str(turn_num)) + r"\b", text.lower()):
            text = f"Turn {turn_num}: {text}"
        elif turn_name and turn_name.lower() not in text.lower():
            text = f"{turn_name}: {text}"
        row = {
            "id": insight_id,
            "key": key,
            "title": title,
            "text": text,
            "focus_line": focus_line or self._focus_line(packet=packet),
            "turn_name": turn_name,
            "turn_num": turn_num,
            "lap": lap,
            "selector": selector,
            "source": source,
            "moment_kind": meta.get("moment_kind"),
            "session_time": meta.get("session_time"),
            "session_num": meta.get("session_num"),
            "root_cause": meta.get("root_cause"),
            "created_at": time.time(),
        }
        # Newest first, but do not duplicate the same underlying insight key.
        existing = [r for r in list(getattr(self, "coaching_eyes_log", []) or []) if r.get("key") != key]
        self.coaching_eyes_log = [row] + existing[:7]
        self._push_coaching_eyes_to_gui(app)
        return row

    def _find_coaching_eyes_log_row(self, ident=None):
        rows = list(getattr(self, "coaching_eyes_log", []) or [])
        if not rows:
            return None
        if ident in [None, "", "latest", "last"]:
            return rows[0]
        ident_text = str(ident).strip()
        for row in rows:
            if str(row.get("id")) == ident_text or str(row.get("key")) == ident_text:
                return row
        try:
            idx = int(ident_text)
            if 0 <= idx < len(rows):
                return rows[idx]
        except Exception:
            pass
        return None

    def _dive_deeper_on_insight(self, app, row, packet=None):
        row = dict(row or {})
        packet = packet if isinstance(packet, dict) else (self._safe_refresh_packet(app) or {})
        turn_name = row.get("turn_name")
        lap = row.get("lap")
        selector = str(row.get("selector") or "current").lower().strip()
        ok = False
        msg = ""
        refreshed = packet

        # Jump to the exact turn/lap if the insight has a lap anchor. This is the
        # most honest replay target because it reopens the same moment that dinged.
        try:
            if turn_name and lap not in [None, "", "--"]:
                replay_time = app._safe_scalar_float(app.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
                replay_session_num, replay_session_type = app._get_replay_session_context()
                record = app._find_lap_memory_record(lap, replay_time=replay_time, session_num=replay_session_num, session_type=replay_session_type)
                if record:
                    ok, msg = self._jump_to_turn_on_lap_record(app, record, turn_name)
                    if ok:
                        self._set_focus(app, turn_name=turn_name, lap=lap, selector=selector or "insight", source="coaching_eyes_dive", packet=packet)
            if (not ok) and turn_name and selector in {"best", "worst"}:
                ok, msg = self._jump_to_turn_version(app, turn_name, selector=selector, preferred_lap=lap)
                if ok:
                    self._set_focus(app, turn_name=turn_name, lap=lap, selector=selector, source="coaching_eyes_dive", packet=packet)
            if (not ok) and row.get("session_time") not in [None, "", "--"]:
                session_num = app._resolve_replay_jump_session_num(row.get("session_num"))
                ok, msg = app.telemetry.replay_jump_to_session_time(session_num, float(row.get("session_time")))
            if (not ok) and turn_name:
                ok, msg = app._jump_to_turn_center(turn_name)
                if ok:
                    self._set_focus(app, turn_name=turn_name, selector="current", source="coaching_eyes_dive", packet=packet)
        except Exception as e:
            ok, msg = False, f"Coaching Eyes dive failed: {e}"
            # If the exact lap anchor path fails, still try the normal current
            # replay turn jump before giving up. This keeps Dive Deeper useful
            # even when a saved lap dataframe is incomplete.
            try:
                if turn_name:
                    ok, msg = app._jump_to_turn_center(turn_name)
                    if ok:
                        self._set_focus(app, turn_name=turn_name, selector="current", source="coaching_eyes_dive_fallback", packet=packet)
            except Exception:
                pass

        try:
            if ok:
                app.telemetry.replay_set_playing(False)
                refreshed = self._safe_refresh_packet(app) or packet
        except Exception:
            refreshed = packet

        spoken = None
        if turn_name:
            # Dive Deeper should sound like a direct baseline-vs-you coaching
            # comparison for the exact moment that dinged. Best-vs-worst is only
            # a fallback if the frame-level answer is unavailable.
            try:
                spoken = self._build_turn_spoken_answer(
                    app,
                    "compare this insight to baseline",
                    turn_name,
                    packet=refreshed or packet,
                    selector=selector if selector in {"best", "worst"} else None,
                    force_compare=True,
                )
            except Exception:
                spoken = None
            if not spoken:
                try:
                    compare = self._compare_best_worst_summary(app, refreshed or packet, turn_name)
                    if isinstance(compare, dict):
                        spoken = compare.get("spoken")
                        refreshed = compare.get("film_room_packet") or refreshed
                except Exception:
                    spoken = None
        if not spoken:
            spoken = "I'm on that Coaching Eyes moment. Ask me what you want to inspect."
        if not ok:
            spoken = msg or "I found that insight, but I could not jump the replay to it."
        try:
            app.gui.log_message(f"FILM ROOM ACTION: {spoken}", "#3399ff" if ok else "#ff3333")
        except Exception:
            pass
        return {"handled": True, "ok": bool(ok), "spoken": spoken, "film_room_packet": refreshed}

    @staticmethod
    def _safe_float(value, default=None):
        try:
            if value in [None, "", "--", "Unknown", "Unavailable"]:
                return default
            return float(value)
        except Exception:
            return default

    # ------------------------------------------------------------------
    # Replay controls
    # ------------------------------------------------------------------
    def _handle_replay_control(self, app, text, t):
        # Avoid treating “how do I play this corner” as replay play.
        if self._is_analysis_heavy(t):
            return None

        if re.search(r"\b(play|roll|resume)\b", t) and not re.search(r"\bplay back|playback|playing\b", t):
            ok, msg = app.telemetry.replay_set_playing(True)
            spoken = "Rolling replay." if ok else (msg or "Replay play did not take.")
            return self._action_result(app, spoken, ok=ok, review_line="Viewing: replay rolling")

        if re.search(r"\b(pause|freeze|stop here|hold it|stop it|pause it|freeze it)\b", t):
            ok, msg = app.telemetry.replay_set_playing(False)
            spoken = "Freeze it here." if ok else (msg or "Replay pause did not take.")
            return self._action_result(app, spoken, ok=ok, review_line="Viewing: frozen frame")

        m = re.search(r"\b(?:go|jump|move|skip)\s+(forward|ahead|back|backward)\s+(?:(\d+(?:\.\d+)?)\s*)?(?:seconds?|secs?|s)?\b", t)
        if not m:
            m = re.search(r"\b(?:forward|ahead|back|backward)\s+(?:(\d+(?:\.\d+)?)\s*)?(?:seconds?|secs?|s)\b", t)
            if m:
                direction = m.group(1)
                amount = m.group(2)
            else:
                direction = amount = None
        else:
            direction, amount = m.group(1), m.group(2)
        if direction:
            sec = float(amount) if amount not in [None, ""] else 5.0
            delta = sec if direction in {"forward", "ahead"} else -sec
            ok, msg = app.telemetry.replay_jump_seconds(delta)
            spoken = (f"Forward {sec:g}." if delta > 0 else f"Back {sec:g}.") if ok else (msg or "Replay time jump did not take.")
            return self._action_result(app, spoken, ok=ok, review_line=f"Viewing: {'+' if delta > 0 else '-'}{sec:g}s")

        if re.search(r"\b(next|forward)\s+lap\b", t):
            ok, msg = app.telemetry.replay_search("next_lap")
            return self._action_result(app, "Next lap." if ok else (msg or "Next lap failed."), ok=ok, review_line="Viewing: next lap")

        if re.search(r"\b(previous|prev|last|back)\s+lap\b", t) and not re.search(r"\bfinal\s+lap\b", t):
            ok, msg = app.telemetry.replay_search("prev_lap")
            return self._action_result(app, "Previous lap." if ok else (msg or "Previous lap failed."), ok=ok, review_line="Viewing: previous lap")

        if re.search(r"\b(?:go to|jump to|show me|take me to)?\s*(?:my\s+)?best\s+lap\b", t):
            ok, msg = app._jump_to_best_lap_record()
            packet = self._safe_refresh_packet(app) if ok else None
            return self._action_result(app, "Best lap." if ok else (msg or "No best lap captured yet."), ok=ok, packet=packet, review_line="Viewing: best lap")

        if re.search(r"\b(?:go to|jump to|show me|take me to)?\s*(?:my\s+)?worst\s+lap\b", t):
            record = self._select_lap_record(app, selector="worst")
            ok, msg = app._jump_to_lap_memory_record(record, anchor="start") if record else (False, "No captured worst lap yet.")
            packet = self._safe_refresh_packet(app) if ok else None
            lap = record.get("lap") if isinstance(record, dict) else "--"
            return self._action_result(app, f"Worst lap, lap {lap}." if ok else msg, ok=ok, packet=packet, review_line=f"Viewing: worst lap {lap}")

        if re.search(r"\b(?:first|opening)\s+lap\b", t):
            record = self._select_lap_record(app, selector="first")
            ok, msg = app._jump_to_lap_memory_record(record, anchor="start") if record else (False, "No first lap captured yet.")
            packet = self._safe_refresh_packet(app) if ok else None
            lap = record.get("lap") if isinstance(record, dict) else "--"
            return self._action_result(app, f"First lap, lap {lap}." if ok else msg, ok=ok, packet=packet, review_line=f"Viewing: first lap {lap}")

        if re.search(r"\b(?:final|last)\s+lap\b", t):
            record = self._select_lap_record(app, selector="final")
            ok, msg = app._jump_to_lap_memory_record(record, anchor="start") if record else (False, "No final lap captured yet.")
            packet = self._safe_refresh_packet(app) if ok else None
            lap = record.get("lap") if isinstance(record, dict) else "--"
            return self._action_result(app, f"Final lap, lap {lap}." if ok else msg, ok=ok, packet=packet, review_line=f"Viewing: final lap {lap}")

        # “go to lap 7” / “show lap seven”
        m = re.search(r"\b(?:go to|jump to|show(?: me)?|take me to|review)\s+lap\s+(\d+|[a-z]+)\b", t)
        if m:
            lap_num = self._parse_number(m.group(1))
            if lap_num is None:
                return None
            replay_time = app._safe_scalar_float(app.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
            replay_session_num, replay_session_type = app._get_replay_session_context()
            record = app._find_lap_memory_record(lap_num, replay_time=replay_time, session_num=replay_session_num, session_type=replay_session_type)
            ok, msg = app._jump_to_lap_memory_record(record, anchor="start") if record else (False, f"I don't have lap {lap_num} captured.")
            packet = self._safe_refresh_packet(app) if ok else None
            return self._action_result(app, f"Lap {lap_num}." if ok else msg, ok=ok, packet=packet, review_line=f"Viewing: lap {lap_num}")

        # Pure turn jump on the current lap. Turn-one protection is handled by
        # _explicit_turn_query(): “turn one” is always Turn 1, never a pronoun.
        turn_query = self._explicit_turn_query(text)
        if turn_query and re.search(r"\b(go|jump|show|take|move|review)\b", t) and not self._is_turn_analysis_question(t):
            ok, msg = app._jump_to_turn_center(turn_query)
            packet = self._safe_refresh_packet(app) if ok else None
            turn_name = self._turn_name_from_query(app, turn_query) or turn_query
            if ok:
                self._set_focus(app, turn_name=turn_name, selector="current", source="turn_jump", packet=packet)
            return self._action_result(app, f"{turn_name}." if ok else (msg or "I couldn't jump to that turn."), ok=ok, packet=packet, review_line=f"Viewing: {turn_name}")

        return None

    # ------------------------------------------------------------------
    # FR04: Race moment index
    # ------------------------------------------------------------------
    def _handle_race_moment_requests(self, app, text, t, packet):
        # Do not steal turn-coaching questions.
        if self._explicit_turn_query(text) and self._is_turn_analysis_question(t):
            return None

        wants_list = bool(re.search(r"\b(key moments|race moments|important moments|what moments|show moments|moment list|review moments)\b", t))
        kind = None
        selector = "first"
        if re.search(r"\b(race start|the start|start of (the )?(race|session|run)|opening lap|first moment)\b", t):
            kind = "start"
        elif re.search(r"\b(finish|checkered|checker|end of (the )?(race|session|run)|last moment)\b", t):
            kind = "finish"
        elif re.search(r"\b(incident|incidents|wreck|spin|off track|offtrack|1x|2x|4x|contact)\b", t):
            kind = "incident"
            selector = "last" if re.search(r"\b(last|latest|most recent)\b", t) else "first"
        elif re.search(r"\b(overtake|pass him|passed him|made the pass|position gained|gained position|where did i pass)\b", t):
            kind = "overtake"
            selector = "last" if re.search(r"\b(last|latest|most recent)\b", t) else "first"
        elif re.search(r"\b(lost position|got passed|he passed me|passed me|where did i lose position)\b", t):
            kind = "lost_position"
            selector = "last" if re.search(r"\b(last|latest|most recent)\b", t) else "first"
        elif re.search(r"\b(pressure moment|battle moment|attack moment|defend moment|traffic moment|show pressure|show battle)\b", t):
            kind = "pressure"
            selector = "last" if re.search(r"\b(last|latest|most recent)\b", t) else "first"
        elif re.search(r"\b(biggest loss|lost the most|where did i lose most|largest loss|big delta loss|biggest delta loss)\b", t):
            kind = "biggest_loss"
        elif re.search(r"\b(biggest gain|gained the most|where did i gain most|best swing|big delta gain|biggest delta gain)\b", t):
            kind = "biggest_gain"

        if not wants_list and not kind:
            return None

        packet = packet or self._safe_refresh_packet(app) or {}
        moments = self._moment_index(app, packet)
        self._push_moments_to_gui(app, {**packet, "moment_index": moments})
        if not moments:
            return {"handled": True, "continue_to_ai": False, "spoken": "I do not have enough indexed race moments in Film Room yet."}

        if wants_list and not kind:
            spoken = FilmRoomSemanticsBuilder.format_moment_summary(moments)
            return {"handled": True, "continue_to_ai": False, "spoken": spoken}

        moment = self._select_moment(moments, kind, selector=selector)
        if not moment:
            readable = kind.replace("_", " ") if kind else "moment"
            return {"handled": True, "continue_to_ai": False, "spoken": f"I do not have a {readable} indexed for this replay yet."}

        ok, msg, refreshed = self._jump_to_moment(app, moment)
        label = str(moment.get("label") or moment.get("kind") or "Moment")
        spoken = str(moment.get("spoken") or label)
        if ok:
            spoken = f"{spoken} I'm on it."
        else:
            spoken = msg or f"I found {label}, but could not jump there."
        return self._action_result(app, spoken, ok=ok, packet=refreshed or packet, review_line=self._moment_focus_line(moment))

    def _moment_index(self, app, packet=None):
        packet = packet if isinstance(packet, dict) else {}
        moments = packet.get("moment_index") if isinstance(packet.get("moment_index"), list) else None
        if moments:
            return list(moments)
        try:
            replay_time = app._safe_scalar_float(app.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
            laps = app._filter_laps_for_replay_context(app._lap_memory_pool(), replay_time=replay_time)
            return FilmRoomSemanticsBuilder.build_moment_index(
                laps,
                incident_memory=list(getattr(app, "player_incident_memory", []) or []),
                turn_semantics_map=(packet.get("turn_semantics_map") or {}),
            )
        except Exception:
            return []

    def _select_moment(self, moments, kind, selector="first"):
        pool = [m for m in list(moments or []) if str(m.get("kind") or "") == str(kind or "")]
        if not pool:
            return None
        try:
            if selector == "last":
                return max(pool, key=lambda m: float(m.get("session_time") if m.get("session_time") is not None else -1.0))
            return min(pool, key=lambda m: float(m.get("session_time") if m.get("session_time") is not None else 999999.0))
        except Exception:
            return pool[-1] if selector == "last" else pool[0]

    def _moment_focus_line(self, moment):
        label = str((moment or {}).get("label") or (moment or {}).get("kind") or "Moment")
        lap = (moment or {}).get("lap")
        turn = (moment or {}).get("turn_name")
        bits = [label]
        if lap not in [None, "", "--"]:
            bits.append(f"Lap {lap}")
        if turn not in [None, "", "--"]:
            bits.append(str(turn))
        return "Viewing: " + " · ".join(bits)

    def _jump_to_moment(self, app, moment):
        moment = dict(moment or {})
        packet = None
        try:
            turn = moment.get("turn_name")
            lap = moment.get("lap")
            if turn and lap not in [None, "", "--"]:
                replay_time = app._safe_scalar_float(app.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
                replay_session_num, replay_session_type = app._get_replay_session_context()
                record = app._find_lap_memory_record(lap, replay_time=replay_time, session_num=replay_session_num, session_type=replay_session_type)
                if record:
                    ok, msg = self._jump_to_turn_on_lap_record(app, record, turn)
                    packet = self._safe_refresh_packet(app) if ok else None
                    if ok:
                        self._set_focus(app, turn_name=turn, lap=lap, selector=str(moment.get("kind") or "moment"), source="race_moment", packet=packet)
                    return bool(ok), msg, packet
            st = moment.get("session_time")
            if st not in [None, "", "--"]:
                session_num = app._resolve_replay_jump_session_num(moment.get("session_num"))
                ok, msg = app.telemetry.replay_jump_to_session_time(session_num, float(st))
                packet = self._safe_refresh_packet(app) if ok else None
                return bool(ok), msg, packet
            if lap not in [None, "", "--"]:
                replay_time = app._safe_scalar_float(app.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
                replay_session_num, replay_session_type = app._get_replay_session_context()
                record = app._find_lap_memory_record(lap, replay_time=replay_time, session_num=replay_session_num, session_type=replay_session_type)
                ok, msg = app._jump_to_lap_memory_record(record, anchor="start") if record else (False, "I found the moment, but that lap is not captured now.")
                packet = self._safe_refresh_packet(app) if ok else None
                return bool(ok), msg, packet
        except Exception as e:
            return False, f"Moment jump failed: {e}", None
        return False, "I found the moment, but I do not have a replay anchor for it.", None

    # ------------------------------------------------------------------
    # Worst turns / best-worst versions
    # ------------------------------------------------------------------
    def _handle_worst_turn_requests(self, app, text, t, packet):
        if not any(p in t for p in ["worst turn", "worst turns", "three worst", "3 worst", "biggest losses", "where do i need work", "what do i need to work on"]):
            return None
        packet = packet or self._safe_refresh_packet(app) or {}
        worst = self._worst_turns(packet)
        if not worst:
            return {"handled": True, "spoken": "I do not have enough saved turn data in Film Room yet."}

        # Jump request to the worst turn.
        if re.search(r"\b(go|jump|show|take|review)\b", t) and not re.search(r"\bwhat|which|list|tell\b", t):
            target = worst[0]
            turn_name = target.get("turn") or target.get("name")
            lap = target.get("worst_lap") or target.get("worst_turn_lap")
            ok, msg = self._jump_to_turn_version(app, turn_name, selector="worst", preferred_lap=lap)
            refreshed = self._safe_refresh_packet(app) if ok else packet
            jump_meta = getattr(self, "_last_turn_version_jump", {}) if isinstance(getattr(self, "_last_turn_version_jump", {}), dict) else {}
            display_lap = jump_meta.get("display_lap") or target.get("worst_display_lap") or lap
            resolved_turn = jump_meta.get("turn_name") or turn_name
            if ok:
                self._set_focus(app, turn_name=resolved_turn, lap=display_lap, selector="worst", source="worst_turn", packet=refreshed)
            spoken = f"Worst turn is {resolved_turn}. Showing the worst version" + (f", lap {display_lap}." if display_lap not in [None, "", "--"] else ".") if ok else (msg or "I couldn't jump to the worst turn.")
            return self._action_result(app, spoken, ok=ok, packet=refreshed, review_line=f"Viewing: worst {resolved_turn}")

        spoken = FilmRoomSemanticsBuilder.format_worst_three(worst)
        return {"handled": True, "spoken": spoken}

    def _handle_best_worst_version(self, app, text, t, packet):
        wants_best = bool(re.search(r"\b(best|cleanest|good|better)\b", t))
        wants_worst = bool(re.search(r"\b(worst|bad|messy|slowest)\b", t))
        version_cue = bool(re.search(r"\b(version|example|one|turn|corner|t\d+)\b", t))
        compare_cue = bool(re.search(r"\b(compare|versus|vs|difference|what changed|between them|compare them|compare those|what is different|what's different)\b", t))

        # FR03: "compare them" / "what changed" is a valid Film Room follow-up
        # even without the word turn/version. Turn 1 protection still lives in
        # _explicit_turn_query; bare "one" only resolves through review_focus.
        if compare_cue:
            packet = packet or self._safe_refresh_packet(app) or {}
            turn_query = self._explicit_turn_query(text)
            turn_name = self._turn_name_from_query(app, turn_query) if turn_query else None
            if not turn_name:
                turn_name = self.review_focus.get("turn_name")
            if not turn_name and isinstance(self.last_best_worst_pair, dict):
                turn_name = self.last_best_worst_pair.get("turn_name")
            if not turn_name:
                return None
            return self._compare_best_worst_summary(app, packet, turn_name)

        if not ((wants_best or wants_worst) and version_cue):
            return None

        packet = packet or self._safe_refresh_packet(app) or {}
        turn_query = self._explicit_turn_query(text)
        turn_name = self._turn_name_from_query(app, turn_query) if turn_query else None
        if not turn_name and self._pronoun_reference(t):
            turn_name = self.review_focus.get("turn_name")
        if not turn_name:
            return None

        selector = "best" if wants_best and not wants_worst else "worst"
        ok, msg = self._jump_to_turn_version(app, turn_name, selector=selector)
        refreshed = self._safe_refresh_packet(app) if ok else packet
        sem = self._turn_semantics(packet, turn_name)
        jump_meta = getattr(self, "_last_turn_version_jump", {}) if isinstance(getattr(self, "_last_turn_version_jump", {}), dict) else {}
        resolved_turn = jump_meta.get("turn_name") or turn_name
        lap = jump_meta.get("display_lap")
        if lap in [None, "", "--"]:
            lap = sem.get("best_display_lap") if selector == "best" else sem.get("worst_display_lap")
        if lap in [None, "", "--"]:
            lap = sem.get("best_turn_lap") if selector == "best" else sem.get("worst_turn_lap")
        if ok:
            self._set_focus(app, turn_name=resolved_turn, lap=lap, selector=selector, source=f"{selector}_version", packet=refreshed)
            # Warm the paired comparison context so the next "compare them" is fluent.
            try:
                best_record, _bd, best_name, best_data = self._find_turn_example(app, resolved_turn, mode="best")
                worst_record, _wd, worst_name, worst_data = self._find_turn_example(app, resolved_turn, mode="worst")
                best_lap = self._display_lap_for_record(app, best_record, fallback=(sem.get("best_display_lap") or sem.get("best_turn_lap"))) if isinstance(best_record, dict) else (sem.get("best_display_lap") or sem.get("best_turn_lap"))
                worst_lap = self._display_lap_for_record(app, worst_record, fallback=(sem.get("worst_display_lap") or sem.get("worst_turn_lap"))) if isinstance(worst_record, dict) else (sem.get("worst_display_lap") or sem.get("worst_turn_lap"))
                self.last_best_worst_pair = {
                    "turn_name": best_name or worst_name or resolved_turn,
                    "best_lap": best_lap,
                    "worst_lap": worst_lap,
                    "best_data": dict(best_data or {}) if isinstance(best_data, dict) else {},
                    "worst_data": dict(worst_data or {}) if isinstance(worst_data, dict) else {},
                }
            except Exception:
                pass
        spoken = f"{selector.title()} {resolved_turn}" + (f", lap {lap}." if lap not in [None, "", "--"] else ".") if ok else (msg or f"I couldn't find the {selector} version of {turn_name}.")
        return self._action_result(app, spoken, ok=ok, packet=refreshed, review_line=f"Viewing: {selector} {resolved_turn}")

    def _compare_best_worst_summary(self, app, packet, turn_name):
        packet = packet or self._safe_refresh_packet(app) or {}
        sem = self._turn_semantics(packet, turn_name)
        best_record, _best_def, best_name, best_data = self._find_turn_example(app, turn_name, mode="best")
        worst_record, _worst_def, worst_name, worst_data = self._find_turn_example(app, turn_name, mode="worst")
        resolved = best_name or worst_name or turn_name
        best_lap = self._display_lap_for_record(app, best_record, fallback=(sem.get("best_display_lap") or sem.get("best_turn_lap"))) if isinstance(best_record, dict) else (sem.get("best_display_lap") or sem.get("best_turn_lap"))
        worst_lap = self._display_lap_for_record(app, worst_record, fallback=(sem.get("worst_display_lap") or sem.get("worst_turn_lap"))) if isinstance(worst_record, dict) else (sem.get("worst_display_lap") or sem.get("worst_turn_lap"))
        if isinstance(best_data, dict):
            best_data = dict(best_data)
            best_data.setdefault("lap", best_lap)
        else:
            best_data = {}
        if isinstance(worst_data, dict):
            worst_data = dict(worst_data)
            worst_data.setdefault("lap", worst_lap)
        else:
            worst_data = {}

        # If the app lookup is missing one side but the prior jump warmed the pair,
        # use it only for the same resolved turn. This keeps follow-ups fluent.
        try:
            pair = self.last_best_worst_pair if isinstance(self.last_best_worst_pair, dict) else {}
            pair_turn = pair.get("turn_name")
            if pair_turn and FilmRoomSemanticsBuilder._turn_key(pair_turn) == FilmRoomSemanticsBuilder._turn_key(resolved):
                if not best_data and isinstance(pair.get("best_data"), dict):
                    best_data = dict(pair.get("best_data") or {})
                    best_lap = best_lap or pair.get("best_lap")
                if not worst_data and isinstance(pair.get("worst_data"), dict):
                    worst_data = dict(pair.get("worst_data") or {})
                    worst_lap = worst_lap or pair.get("worst_lap")
        except Exception:
            pass

        if self._is_oval_film_room_active(app):
            oval_spoken = self._compare_oval_best_worst_summary(
                app,
                packet,
                resolved,
                best_record=best_record,
                worst_record=worst_record,
                best_lap=best_lap,
                worst_lap=worst_lap,
            )
            if oval_spoken:
                spoken = oval_spoken
            else:
                spoken = FilmRoomSemanticsBuilder.build_best_worst_comparison(
                    resolved,
                    best_data or {},
                    worst_data or {},
                    best_lap=best_lap,
                    worst_lap=worst_lap,
                    semantics=sem,
                    progression_packet=getattr(app, "progression_packet", None),
                )
        else:
            spoken = FilmRoomSemanticsBuilder.build_best_worst_comparison(
                resolved,
                best_data or {},
                worst_data or {},
                best_lap=best_lap,
                worst_lap=worst_lap,
                semantics=sem,
                progression_packet=getattr(app, "progression_packet", None),
            )
        if not spoken:
            return None
        self.last_best_worst_pair = {
            "turn_name": resolved,
            "best_lap": best_lap,
            "worst_lap": worst_lap,
            "best_data": best_data,
            "worst_data": worst_data,
        }
        self._set_gui_focus(app, f"Viewing: comparing best/worst {resolved}")
        return {"handled": True, "continue_to_ai": False, "spoken": spoken}

    # ------------------------------------------------------------------
    # Data helpers
    # ------------------------------------------------------------------
    def _packet(self, app, packet):
        if isinstance(packet, dict) and packet:
            return packet
        try:
            payload = getattr(app, "last_film_room_payload", None)
            if isinstance(payload, dict) and payload:
                return payload
        except Exception:
            pass
        return {}

    def _safe_refresh_packet(self, app):
        try:
            pkt = app._refresh_film_room_packet_from_current_replay()
            if isinstance(pkt, dict):
                return pkt
        except Exception:
            pass
        try:
            pkt = getattr(app, "last_film_room_packet", None)
            if isinstance(pkt, dict):
                return pkt
        except Exception:
            pass
        return None

    def _select_lap_record(self, app, selector="best"):
        try:
            replay_time = app._safe_scalar_float(app.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
            laps = [l for l in app._filter_laps_for_replay_context(app._lap_memory_pool(), replay_time=replay_time) if l.get("lap_time_seconds") and l.get("lap_time_seconds") > 0]
            if not laps:
                return None
            if selector == "first":
                return min(laps, key=lambda l: (l.get("lap_start_session_time") if l.get("lap_start_session_time") is not None else 999999.0, l.get("lap") or 999999))
            if selector == "final":
                return max(laps, key=lambda l: (l.get("lap_end_session_time") if l.get("lap_end_session_time") is not None else -1.0, l.get("lap") or -1))
            clean = [l for l in laps if not l.get("incidents")]
            pool = clean if clean else laps
            if selector == "worst":
                return max(pool, key=lambda l: float(l.get("lap_time_seconds") or 0.0))
            return min(pool, key=lambda l: float(l.get("lap_time_seconds") or 999999.0))
        except Exception:
            return None

    def _worst_turns(self, packet):
        try:
            rows = packet.get("worst_3_turns") or packet.get("top_loss_turns") or []
            if rows:
                normalized = []
                for r in rows:
                    if not isinstance(r, dict):
                        continue
                    turn = r.get("turn") or r.get("name")
                    if not turn:
                        continue
                    normalized.append(dict(r, turn=str(turn)))
                if normalized:
                    return normalized[:3]
            turn_map = packet.get("turn_semantics_map") or {}
            return FilmRoomSemanticsBuilder.worst_three_from_map(turn_map)
        except Exception:
            return []

    def _turn_semantics(self, packet, turn_name):
        try:
            turn_map = packet.get("turn_semantics_map") or {}
            if not isinstance(turn_map, dict):
                return {}
            match = FilmRoomSemanticsBuilder.resolve_turn_name(turn_name, turn_map.keys())
            return dict(turn_map.get(match) or {})
        except Exception:
            return {}

    def _display_lap_for_record(self, app, record, fallback=None):
        """Return the lap number Film Room should show to the driver.

        The lap-memory record keeps multiple lap identities: Valor's internal
        analysis lap, plus the raw iRacing/sim lap. Film Room buttons should
        jump by the record itself, but the UI/speech should use the iRacing
        number when it is available so replay labels match what the driver sees
        in iRacing after practice out-laps.
        """
        try:
            if hasattr(app, "_film_room_display_lap_for_record"):
                val = app._film_room_display_lap_for_record(record, fallback=fallback)
                if val not in [None, "", "--"]:
                    return val
        except Exception:
            pass
        if isinstance(record, dict):
            for key in ("display_lap", "iracing_lap", "sim_lap", "lap"):
                val = record.get(key)
                if val not in [None, "", "--"]:
                    return val
        return fallback

    def _jump_to_turn_version(self, app, turn_name, selector="worst", preferred_lap=None):
        """Jump to the exact saved best/worst example for a turn.

        Earlier versions used the semantic lap number first, then looked that lap
        back up. That can land on the current replay lap when practice out-lap
        numbering differs from iRacing. The safer source of truth is the actual
        best/worst record selected from lap memory by app._find_best_or_worst_turn_example.
        """
        self._last_turn_version_jump = {}
        selector = "best" if str(selector or "").lower().strip() == "best" else "worst"
        record, turn_def, resolved_name, data = self._find_turn_example(app, turn_name, mode=selector)

        # If a caller supplied a lap anchor and the direct example lookup failed,
        # use the anchor as a fallback. Direct example lookup remains preferred.
        if not isinstance(record, dict) and preferred_lap not in [None, "", "--"]:
            try:
                replay_time = app._safe_scalar_float(app.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
                replay_session_num, replay_session_type = app._get_replay_session_context()
                record = app._find_lap_memory_record(preferred_lap, replay_time=replay_time, session_num=replay_session_num, session_type=replay_session_type)
                if isinstance(record, dict):
                    turn_def = app._find_turn_def_by_query(turn_name)
                    resolved_name = turn_name
                    _resolved, data = self._turn_data_from_record(app, record, turn_name)
                    if _resolved:
                        resolved_name = _resolved
            except Exception:
                record = None

        if not isinstance(record, dict):
            label = turn_name or "that turn"
            return False, f"I do not have enough captured turn data to find the {selector} version of {label}."

        jump_turn = resolved_name or turn_name
        ok, msg = self._jump_to_turn_on_lap_record(app, record, jump_turn)
        display_lap = self._display_lap_for_record(app, record, fallback=record.get("lap"))
        self._last_turn_version_jump = {
            "selector": selector,
            "record": record,
            "turn_def": turn_def,
            "turn_name": jump_turn,
            "data": dict(data or {}) if isinstance(data, dict) else {},
            "lap": record.get("lap"),
            "display_lap": display_lap,
        }
        if ok:
            loss = self._safe_float((data or {}).get("time_loss_seconds"), None)
            if loss is not None:
                msg = f"Jumped to your {selector} {jump_turn} example on lap {display_lap}, {loss:.2f} seconds loss."
            else:
                msg = f"Jumped to your {selector} {jump_turn} example on lap {display_lap}."
        return ok, msg

    def _jump_to_turn_on_lap_record(self, app, record, turn_query):
        turn_def = app._find_turn_def_by_query(turn_query)
        if not turn_def:
            return False, f"I couldn't resolve {turn_query}."
        df = record.get("lap_df") if isinstance(record, dict) else None
        if df is None or getattr(df, "empty", True) or "session_time" not in df.columns or "lap_dist_pct" not in df.columns:
            return app._jump_to_lap_memory_record(record, anchor="start")
        try:
            start = float(turn_def.get("start", 0.0))
            end = float(turn_def.get("end", start))
            apex = float(turn_def.get("apex_center", turn_def.get("apex", start)))
            if end >= start:
                seg = df[(df["lap_dist_pct"] >= start) & (df["lap_dist_pct"] <= end)].copy()
            else:
                seg = df[(df["lap_dist_pct"] >= start) | (df["lap_dist_pct"] <= end)].copy()
            if seg.empty:
                return app._jump_to_lap_memory_record(record, anchor="start")
            idx = (seg["lap_dist_pct"].astype(float) - apex).abs().idxmin()
            target_time = float(seg.loc[idx]["session_time"])
            session_num = app._resolve_replay_jump_session_num(record.get("session_num"))
            ok, msg = app.telemetry.replay_jump_to_session_time(session_num, target_time)
            if ok:
                return True, f"Jumped to {turn_def.get('name', turn_query)} on lap {record.get('lap', '--')}."
            return ok, msg
        except Exception as e:
            return False, f"Turn jump failed: {e}"


    def _find_turn_example(self, app, turn_name, mode="worst"):
        try:
            record, turn_def, resolved_name, data = app._find_best_or_worst_turn_example(turn_query=turn_name, mode=mode)
            return record, turn_def, resolved_name, data
        except Exception:
            return None, None, None, None

    def _current_replay_lap_record(self, app, packet=None):
        packet = packet if isinstance(packet, dict) else {}
        # Film Room may display iRacing-facing lap numbers while the lap-memory
        # lookup still needs Valor's internal analysis lap. Prefer valor_lap for
        # data lookup; fall back to the display lap only when no internal anchor
        # is available.
        lap = packet.get("valor_lap") or packet.get("lap") or self.review_focus.get("lap")
        if lap in [None, "", "--"]:
            try:
                payload = getattr(app, "last_film_room_payload", {}) or {}
                lap = payload.get("valor_lap") or payload.get("lap")
            except Exception:
                pass
        try:
            if lap in [None, "", "--"]:
                return None
            lap_num = int(float(str(lap).replace("Lap", "").strip()))
            replay_time = app._safe_scalar_float(app.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
            replay_session_num, replay_session_type = app._get_replay_session_context()
            return app._find_lap_memory_record(lap_num, replay_time=replay_time, session_num=replay_session_num, session_type=replay_session_type)
        except Exception:
            return None

    def _turn_data_from_record(self, app, record, turn_name):
        try:
            if not isinstance(record, dict):
                return None, None
            all_turns = record.get("all_turns") or {}
            if not isinstance(all_turns, dict) or not all_turns:
                return None, None
            names = list(all_turns.keys())
            resolved = FilmRoomSemanticsBuilder.resolve_turn_name(turn_name, names) or turn_name
            data = all_turns.get(resolved)
            if isinstance(data, dict):
                out = dict(data)
                out.setdefault("lap", record.get("lap"))
                return resolved, out
        except Exception:
            pass
        return None, None

    def _any_turn_data(self, app, turn_name):
        try:
            replay_time = app._safe_scalar_float(app.telemetry.safe_get("ReplaySessionTime", 0.0), 0.0)
            laps = app._filter_laps_for_replay_context(app._lap_memory_pool(), replay_time=replay_time)
            for rec in laps:
                resolved, data = self._turn_data_from_record(app, rec, turn_name)
                if data:
                    return resolved, data
        except Exception:
            pass
        return None, None

    def _turn_data_for_answer(self, app, turn_name, *, packet=None, selector=None):
        packet = packet if isinstance(packet, dict) else {}
        selector = str(selector or "").lower().strip()
        # Best/worst review focus should use the exact stored lap/turn example.
        if selector in {"best", "worst"}:
            record, _turn_def, resolved, data = self._find_turn_example(app, turn_name, mode=selector)
            if isinstance(data, dict):
                out = dict(data)
                if isinstance(record, dict):
                    out.setdefault("lap", record.get("lap"))
                return resolved or turn_name, out
        # If we are on a captured replay lap, use that lap's all_turns entry.
        record = self._current_replay_lap_record(app, packet=packet)
        resolved, data = self._turn_data_from_record(app, record, turn_name)
        if data:
            return resolved or turn_name, data
        # Fall back to packet fields if paused on an exact frame.
        if packet and (packet.get("turn") not in [None, "", "--"]):
            resolved = FilmRoomSemanticsBuilder.resolve_turn_name(turn_name or packet.get("turn"), (packet.get("turn_semantics_map") or {}).keys()) or str(turn_name or packet.get("turn"))
            data = dict(packet)
            # Normalize frame packet aliases into the analyzer field names where possible.
            if "baseline_brake_peak_pct" in data and "baseline_max_brake_pct" not in data:
                data["baseline_max_brake_pct"] = data.get("baseline_brake_peak_pct")
            if "baseline_min_speed_mph" in data and "baseline_min_speed" not in data:
                data["baseline_min_speed"] = data.get("baseline_min_speed_mph")
            if "brake_pct" in data and "driver_max_brake_pct" not in data:
                data["driver_max_brake_pct"] = data.get("brake_pct")
            if "speed_mph" in data and "driver_min_speed" not in data:
                data["driver_min_speed"] = data.get("speed_mph")
            if "gear" in data and "driver_gear" not in data:
                data["driver_gear"] = data.get("gear")
            return resolved, data
        return self._any_turn_data(app, turn_name)

    def _build_turn_spoken_answer(self, app, text, turn_name, *, packet=None, selector=None, force_compare=None):
        if not turn_name:
            return None
        packet = packet if isinstance(packet, dict) else (self._safe_refresh_packet(app) or {})
        resolved, data = self._turn_data_for_answer(app, turn_name, packet=packet, selector=selector)
        if not data:
            return None
        sem = self._turn_semantics(packet, resolved or turn_name)
        if force_compare is None:
            force_compare = self._is_personal_analysis_question(self._norm(text))
        if self._is_oval_film_room_active(app):
            oval_spoken = self._build_oval_turn_spoken_answer(
                app,
                text,
                resolved or turn_name,
                packet=packet,
                selector=selector,
                force_compare=bool(force_compare),
            )
            if oval_spoken:
                return oval_spoken
        return FilmRoomSemanticsBuilder.build_deep_turn_answer(
            text,
            resolved or turn_name,
            data,
            semantics=sem,
            progression_packet=getattr(app, "progression_packet", None),
            force_compare=bool(force_compare),
        )

    def _is_oval_film_room_active(self, app):
        try:
            return bool(getattr(app, "_is_oval_mode_active")())
        except Exception:
            return False

    def _oval_packet_for_turn_answer(self, app, text, turn_name, *, packet=None, selector=None, lap_record=None):
        if not self._is_oval_film_room_active(app):
            return None
        packet = packet if isinstance(packet, dict) else {}
        existing = packet.get("oval_film_room") if isinstance(packet.get("oval_film_room"), dict) else None
        # Reuse the packet attached to the current replay frame only for current
        # frame/current-selector answers. Best/worst comparisons must rebuild
        # from the exact lap records or both sides would accidentally compare
        # the same current-frame packet.
        selector_key = str(selector or self.review_focus.get("selector") or "current").lower().strip()
        may_reuse_current = lap_record is None and selector_key not in {"best", "worst"}
        if may_reuse_current and existing and existing.get("turn_name") and FilmRoomSemanticsBuilder._turn_key(existing.get("turn_name")) == FilmRoomSemanticsBuilder._turn_key(turn_name):
            return existing
        try:
            if hasattr(app, "_build_oval_film_room_context_packet"):
                return app._build_oval_film_room_context_packet(
                    packet,
                    driver_text=text,
                    turn_name=turn_name,
                    lap_record=lap_record,
                    selector=selector or self.review_focus.get("selector") or "current",
                )
        except Exception as exc:
            return {
                "mode": "oval",
                "film_room": True,
                "available": False,
                "summary": f"Oval Film Room context failed safely: {type(exc).__name__}.",
                "coaching_cue": "Use the replay view and try again after another captured lap.",
                "turn_name": str(turn_name or "oval turn"),
            }
        return existing

    def _fmt_oval_mph(self, value):
        v = self._safe_float(value, None)
        return None if v is None else f"{int(round(v))} mph"

    def _fmt_oval_delta(self, value, *, unit="mph", threshold=0.0):
        v = self._safe_float(value, None)
        if v is None or abs(v) < float(threshold or 0.0):
            return None
        if unit == "mph":
            return f"{abs(v):.0f} mph {'higher' if v > 0 else 'lower'} than baseline"
        if unit == "pct":
            return f"{abs(v) * 100.0:.0f}% {'later/more' if v > 0 else 'earlier/less'} than baseline"
        return f"{abs(v):.2f} {'higher' if v > 0 else 'lower'} than baseline"

    def _build_oval_turn_spoken_answer(self, app, text, turn_name, *, packet=None, selector=None, force_compare=False):
        oval_packet = self._oval_packet_for_turn_answer(app, text, turn_name, packet=packet, selector=selector)
        if not isinstance(oval_packet, dict):
            return None
        if not oval_packet.get("available"):
            summary = str(oval_packet.get("summary") or "I do not have enough oval Film Room data for that turn yet.").strip()
            cue = str(oval_packet.get("coaching_cue") or "Pause on a captured lap through the turn and try again.").strip()
            return f"{summary} {cue}".strip()

        t = self._norm(text)
        personal = force_compare or self._is_personal_analysis_question(t)
        summary = str(oval_packet.get("summary") or "").strip()
        cue = str(oval_packet.get("coaching_cue") or "").strip()
        lane = oval_packet.get("lane") if isinstance(oval_packet.get("lane"), dict) else {}
        tire = oval_packet.get("tire_stress") if isinstance(oval_packet.get("tire_stress"), dict) else {}
        deltas = oval_packet.get("deltas") if isinstance(oval_packet.get("deltas"), dict) else {}
        metrics = oval_packet.get("metrics") if isinstance(oval_packet.get("metrics"), dict) else {}
        baseline = oval_packet.get("baseline_metrics") if isinstance(oval_packet.get("baseline_metrics"), dict) else {}
        honesty = [str(x) for x in (oval_packet.get("honesty") or []) if str(x).strip()]

        if any(k in t for k in ["tire", "tyre", "right front", "grip", "wear", "save"]):
            tire_summary = str(tire.get("summary") or "I do not have true tire-wear data, so I won't fake a percentage.").strip()
            tire_cue = str(tire.get("cue") or cue or "Calm the steering through center and open the wheel before throttle.").strip()
            if any("not a tire-life percentage" in h.lower() or "tire-life" in h.lower() for h in honesty):
                return f"{turn_name}: {tire_summary} This is a stress trend, not a tire-life percentage. {tire_cue}".strip()
            return f"{turn_name}: {tire_summary} {tire_cue}".strip()

        if any(k in t for k in ["line", "lane", "high", "low", "outside", "inside", "pinch", "wash"]):
            if lane.get("supported"):
                phrase = str(lane.get("phrase") or "Lane read is approximate.").strip()
                return f"{turn_name}: {phrase} {cue or 'Pick the line that lets the steering open first on exit.'}".strip()
            return f"{turn_name}: I do not have validated lane telemetry here, so I won't fake an exact lane. {summary or cue}".strip()

        details = []
        for key, label, thresh in [
            ("center_speed", "center speed", 1.0),
            ("exit_speed", "exit speed", 1.0),
            ("center_steering", "center steering", 0.08),
            ("speed_recovery_center_to_exit", "middle-to-exit recovery", 1.0),
            ("throttle_pickup_fraction", "throttle pickup", 0.035),
            ("lift_duration_fraction", "lift duration", 0.035),
        ]:
            dval = self._safe_float(deltas.get(key), None)
            if dval is None or abs(dval) < thresh:
                continue
            if key in {"center_speed", "exit_speed", "speed_recovery_center_to_exit"}:
                details.append(f"{label} is {abs(dval):.0f} mph {'up' if dval > 0 else 'down'} versus baseline")
            elif key == "center_steering":
                details.append(f"center steering is {'higher' if dval > 0 else 'lower'} than baseline — that means {'more wheel is dragging speed' if dval > 0 else 'you are freeing the wheel better'}")
            elif key == "throttle_pickup_fraction":
                details.append(f"throttle pickup is {'later' if dval > 0 else 'earlier'} than baseline")
            elif key == "lift_duration_fraction":
                details.append(f"lift duration is {'longer' if dval > 0 else 'shorter'} than baseline")

        if not personal:
            base_center = self._fmt_oval_mph(baseline.get("center_speed"))
            base_exit = self._fmt_oval_mph(baseline.get("exit_speed"))
            bits = [f"{turn_name} oval reference:"]
            if base_center:
                bits.append(f"keep center speed near {base_center}")
            if base_exit:
                bits.append(f"build exit speed near {base_exit}")
            bits.append(cue or "free the wheel — open the steering through center before throttle")
            return ", ".join([b.strip().rstrip('.') for b in bits if b]) + "."

        pieces = [f"{turn_name}: {summary or 'oval Film Room is reading momentum bleed, steering load, throttle pickup, and exit speed'}"]
        if details:
            pieces.append("; ".join(details[:3]))
        if tire.get("supported") and str(tire.get("trend") or "").lower() in {"building", "easing"}:
            pieces.append(str(tire.get("summary") or ""))
        if cue:
            pieces.append(f"Next action: {cue[0].lower() + cue[1:] if len(cue) > 1 else cue.lower()}")
        out = ", ".join([p.strip().rstrip('.') for p in pieces if p and str(p).strip()]) + "."
        return re.sub(r"\s+", " ", out)

    def _compare_oval_best_worst_summary(self, app, packet, turn_name, *, best_record=None, worst_record=None, best_lap=None, worst_lap=None):
        if not self._is_oval_film_room_active(app):
            return None
        best_packet = self._oval_packet_for_turn_answer(app, "compare best oval film room", turn_name, packet=packet, selector="best", lap_record=best_record)
        worst_packet = self._oval_packet_for_turn_answer(app, "compare worst oval film room", turn_name, packet=packet, selector="worst", lap_record=worst_record)
        if not isinstance(best_packet, dict) or not isinstance(worst_packet, dict):
            return None
        if not best_packet.get("available") and not worst_packet.get("available"):
            return str(worst_packet.get("summary") or best_packet.get("summary") or "I do not have enough oval segment data to compare those examples yet.")

        bm = best_packet.get("metrics") if isinstance(best_packet.get("metrics"), dict) else {}
        wm = worst_packet.get("metrics") if isinstance(worst_packet.get("metrics"), dict) else {}
        bi = best_packet.get("primary_issue") if isinstance(best_packet.get("primary_issue"), dict) else {}
        wi = worst_packet.get("primary_issue") if isinstance(worst_packet.get("primary_issue"), dict) else {}

        bits = [f"{turn_name} oval best versus worst"]
        if best_lap not in [None, "", "--"] or worst_lap not in [None, "", "--"]:
            bits[0] += f": best lap {best_lap if best_lap not in [None, '', '--'] else '--'}, worst lap {worst_lap if worst_lap not in [None, '', '--'] else '--'}"
        else:
            bits[0] += ":"

        def diff_line(key, label, unit="mph", threshold=0.0):
            bv = self._safe_float(bm.get(key), None)
            wv = self._safe_float(wm.get(key), None)
            if bv is None or wv is None:
                return None
            diff = bv - wv
            if abs(diff) < float(threshold or 0.0):
                return None
            if unit == "mph":
                return f"{label}: best was {abs(diff):.0f} mph {'higher' if diff > 0 else 'lower'}"
            if unit == "steer":
                return f"{label}: worst needed {'more' if wv > bv else 'less'} wheel through the same phase"
            if unit == "phase":
                return f"{label}: best was {'later' if diff > 0 else 'earlier'} by about {abs(diff) * 100.0:.0f}% of the turn"
            return f"{label}: best changed by {diff:.2f}"

        for line in [
            diff_line("center_speed", "center speed", "mph", 1.0),
            diff_line("exit_speed", "exit speed", "mph", 1.0),
            diff_line("speed_recovery_center_to_exit", "middle-to-exit recovery", "mph", 1.0),
            diff_line("center_steering", "center steering", "steer", 0.08),
            diff_line("exit_steering", "exit steering", "steer", 0.08),
            diff_line("throttle_pickup_fraction", "throttle pickup", "phase", 0.035),
            diff_line("lift_duration_fraction", "lift duration", "phase", 0.035),
        ]:
            if line:
                bits.append(line)

        worst_label = str(wi.get("label") or worst_packet.get("summary") or "momentum loss").strip()
        if worst_label:
            bits.append(f"worst pattern: {worst_label[0].lower() + worst_label[1:] if len(worst_label) > 1 else worst_label.lower()}")
        cue = str(worst_packet.get("coaching_cue") or best_packet.get("coaching_cue") or "free the wheel through center and protect exit speed").strip()
        bits.append(f"Next action: {cue[0].lower() + cue[1:] if len(cue) > 1 else cue.lower()}")
        out = ", ".join([b.strip().rstrip('.') for b in bits if b and str(b).strip()]) + "."
        return re.sub(r"\s+", " ", out)

    def _is_personal_analysis_question(self, t):
        return any(p in str(t or "") for p in [
            "what did i", "what am i", "why did i", "why am i", "compare", "wrong", "fix",
            "losing", "slow", "there", "here", "my brake", "my braking", "my throttle", "my gear", "my speed",
        ])

    # ------------------------------------------------------------------
    # Focus / UI helpers
    # ------------------------------------------------------------------
    def _set_focus(self, app, *, turn_name=None, lap=None, selector=None, source=None, packet=None):
        if turn_name:
            self.review_focus["turn_name"] = str(turn_name)
            self.review_focus["turn_num"] = self._turn_num_from_name(turn_name)
        if lap not in [None, ""]:
            self.review_focus["lap"] = lap
        if selector:
            self.review_focus["selector"] = selector
        if source:
            self.review_focus["source"] = source
        self.review_focus["updated_at"] = time.time()
        line = self._focus_line(packet=packet)
        self._set_gui_focus(app, line)

    def _focus_line(self, packet=None):
        turn = self.review_focus.get("turn_name") or "--"
        lap = self.review_focus.get("lap")
        selector = self.review_focus.get("selector") or "current"
        lap_txt = f"Lap {lap} · " if lap not in [None, "", "--"] else ""
        return f"Viewing: {lap_txt}{turn} · {selector}"

    def _set_gui_focus(self, app, line):
        self.last_command_feedback = str(line or "Viewing: --")
        try:
            if hasattr(app.gui, "update_film_review_focus"):
                app.gui.update_film_review_focus(self.last_command_feedback)
        except Exception:
            pass

    def _push_worst_three_to_gui(self, app, packet):
        try:
            if hasattr(app.gui, "update_film_worst_turns"):
                app.gui.update_film_worst_turns(self._worst_turns(packet), review_focus=self.last_command_feedback)
        except Exception:
            pass

    def _push_moments_to_gui(self, app, packet):
        try:
            if hasattr(app.gui, "update_film_moments"):
                app.gui.update_film_moments(self._moment_index(app, packet), review_focus=self.last_command_feedback)
        except Exception:
            pass

    def _action_result(self, app, spoken, *, ok=True, packet=None, review_line=None):
        if review_line:
            self._set_gui_focus(app, review_line)
        try:
            app.gui.log_message(f"FILM ROOM ACTION: {spoken}", "#3399ff" if ok else "#ff3333")
        except Exception:
            pass
        return {"handled": True, "continue_to_ai": False, "spoken": spoken, "film_room_packet": packet}

    # ------------------------------------------------------------------
    # Text helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _norm(text):
        t = str(text or "").lower()
        t = t.replace("’", "'")
        t = re.sub(r"[^a-z0-9'\s\.]+", " ", t)
        t = re.sub(r"\s+", " ", t).strip()
        return t

    def _parse_number(self, token):
        token = str(token or "").strip().lower()
        if token.isdigit():
            return int(token)
        return _NUMBER_WORDS.get(token)

    def _explicit_turn_query(self, text):
        raw = str(text or "").strip().lower()
        # Explicit turn/corner/T syntax wins. This is the Turn 1 protection.
        m = re.search(r"\b(?:turn|corner)\s+(\d+[a-z]?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b", raw)
        if m:
            n = self._parse_number(m.group(1))
            return f"Turn {n}" if n is not None else f"Turn {m.group(1)}"
        m = re.search(r"\bt\s*(\d+[a-z]?)\b", raw)
        if m:
            return f"Turn {m.group(1)}"
        # Do not treat bare “one” as a turn. That belongs to pronoun context.
        return None

    def _pronoun_reference(self, t):
        return bool(re.search(r"\b(that one|this one|the one|best one|worst one|same one|compare them|there|here)\b", t))

    def _is_turn_analysis_question(self, t):
        return any(p in t for p in [
            "what did i do wrong", "what am i doing wrong", "why did i", "why am i", "what happened",
            "compare", "baseline", "how do i take", "how should i take", "how do i drive", "how should i drive",
            "what gear", "what brake", "how much brake", "trail", "minimum speed", "min speed", "throttle", "steering",
            "how do i fix", "what is the fix", "what should i fix", "where did i lose",
            "show me turn", "show me corner", "show turn", "show corner", "show me t",
            "jump to turn", "jump to corner", "take me to turn", "take me to corner", "on this lap",
        ])

    def _is_context_followup(self, t):
        return any(p in t for p in [
            "what did i do there", "what did i do here", "what happened there", "what happened here",
            "how do i fix it", "how should i fix it", "compare this", "compare that", "show me the best one", "show me the worst one",
            "why was that slow", "why is that slow", "what was wrong there",
        ])

    def _is_analysis_heavy(self, t):
        return any(p in t for p in ["how do i", "what did i", "what am i", "why did", "why am", "compare", "baseline"])

    def _turn_name_from_query(self, app, turn_query):
        try:
            turn_def = app._find_turn_def_by_query(turn_query)
            if turn_def:
                return str(turn_def.get("name") or turn_query)
        except Exception:
            pass
        return str(turn_query or "").strip() or None

    def _turn_num_for_turn(self, app, turn_name, *, packet=None, meta=None):
        """Best-effort turn number resolver for Coaching Eyes UI/log rows.

        Prefer explicit metadata, then the turn name, then Valor's active turn map.
        This keeps the insight label human-readable even when the corner is named
        instead of literally being called "Turn 4".
        """
        packet = packet if isinstance(packet, dict) else {}
        meta = meta if isinstance(meta, dict) else {}
        for source in (meta, packet):
            for key in ("turn_num", "turn_number", "corner_num", "corner_number", "num", "index"):
                raw = source.get(key) if isinstance(source, dict) else None
                if raw not in [None, "", "--", "Unknown", "Unavailable"]:
                    m = re.search(r"(\d+[a-z]?)", str(raw).lower())
                    if m:
                        return m.group(1)
                    try:
                        return str(int(raw))
                    except Exception:
                        pass
        parsed = self._turn_num_from_name(turn_name)
        if parsed:
            return parsed
        try:
            turn_def = app._find_turn_def_by_query(turn_name) if hasattr(app, "_find_turn_def_by_query") else None
        except Exception:
            turn_def = None
        if isinstance(turn_def, dict):
            for key in ("index", "num", "turn_num", "turn_number", "corner_num", "corner_number"):
                raw = turn_def.get(key)
                if raw not in [None, "", "--", "Unknown", "Unavailable"]:
                    m = re.search(r"(\d+[a-z]?)", str(raw).lower())
                    if m:
                        return m.group(1)
                    try:
                        return str(int(raw))
                    except Exception:
                        pass
            parsed = self._turn_num_from_name(turn_def.get("name") or turn_def.get("turn_name"))
            if parsed:
                return parsed
        try:
            turns = app._current_turns_for_map() if hasattr(app, "_current_turns_for_map") else []
            target_key = FilmRoomSemanticsBuilder._turn_key(turn_name)
            for i, turn in enumerate(list(turns or [])):
                if not isinstance(turn, dict):
                    continue
                name = turn.get("name") or turn.get("turn_name")
                if FilmRoomSemanticsBuilder._turn_key(name) != target_key:
                    continue
                for key in ("index", "num", "turn_num", "turn_number", "corner_num", "corner_number"):
                    raw = turn.get(key)
                    if raw not in [None, "", "--", "Unknown", "Unavailable"]:
                        m = re.search(r"(\d+[a-z]?)", str(raw).lower())
                        if m:
                            return m.group(1)
                        try:
                            return str(int(raw))
                        except Exception:
                            pass
                return str(i + 1)
        except Exception:
            pass
        return None

    @staticmethod
    def _turn_num_from_name(name):
        m = re.search(r"(\d+[a-z]?)", str(name or "").lower())
        return m.group(1) if m else None