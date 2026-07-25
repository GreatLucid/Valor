"""
VALOR TUTORIAL

In-app first-run onboarding and permanent help center for Valor.

Scope guard:
- No telemetry access
- No PTT routing changes
- No baseline/analyzer changes
- No overlay drawing changes
- UI-only tutorial content, state, and highlighting hooks
"""
from __future__ import annotations

import json
import os
import time
import tkinter as tk
from tkinter import scrolledtext


_C = {
    "bg": "#070a12",
    "panel": "#0e131e",
    "panel2": "#121826",
    "void": "#04060c",
    "hair": "#1a2230",
    "hair_hot": "#2a3650",
    "red": "#ff2230",
    "red_hot": "#ff4858",
    "cyan": "#22d3ee",
    "green": "#2ee08f",
    "amber": "#ffb74a",
    "white": "#eef2f9",
    "slate": "#9aabc4",
    "steel": "#6a7c95",
    "ghost": "#465468",
}


class ValorTutorial:
    """Driver-facing Tutorial / Help Center.

    The Tutorial is intentionally a UI layer. It highlights existing Valor UI
    sections and teaches the driver what each visible surface does without
    touching live telemetry, audio routing, Film Room logic, or overlays.
    """

    def __init__(self, root, gui, config, quick_action_callback=None):
        self.root = root
        self.gui = gui
        self.config = config
        self.quick_action_callback = quick_action_callback
        self.state_path = self._resolve_state_path()
        self.state = self._load_state()
        self.window = None
        self.prompt_window = None
        self.topic_list_frame = None
        self.title_var = tk.StringVar(value="Valor Tutorial")
        self.subtitle_var = tk.StringVar(value="Choose a topic or start the full walkthrough.")
        self.step_counter_var = tk.StringVar(value="")
        self.try_title_var = tk.StringVar(value="Try it")
        self.try_body_var = tk.StringVar(value="Click an example button to see what Valor is teaching.")
        self.current_steps = []
        self.current_index = 0
        self.current_topic_id = "quick_start"
        self.guided_mode = False
        self._content_text = None
        self._example_frame = None
        self._toc_buttons = {}
        self.sections = self._build_sections()
        self.steps_by_topic = {s["id"]: s.get("steps", []) for s in self.sections}

    # ------------------------------------------------------------------
    # State
    # ------------------------------------------------------------------
    def _resolve_state_path(self):
        name = str(getattr(self.config, "TUTORIAL_STATE_FILE", "valor_tutorial_state.json") or "valor_tutorial_state.json")
        try:
            runtime_path = getattr(self.config, "runtime_path", None)
            if callable(runtime_path):
                return runtime_path(name)
        except Exception:
            pass
        try:
            base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
            folder = os.path.join(base, "Valor Sim Racing", "Valor")
            os.makedirs(folder, exist_ok=True)
            return os.path.join(folder, name)
        except Exception:
            return os.path.abspath(name)

    def _default_state(self):
        return {
            "version": 1,
            "first_run_prompt_seen": False,
            "full_tutorial_status": "not_started",
            "last_topic_id": "quick_start",
            "last_step_id": "welcome",
            "completed_topics": {},
            "updated_at": 0.0,
        }

    def _load_state(self):
        base = self._default_state()
        try:
            if os.path.exists(self.state_path):
                with open(self.state_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    base.update(raw)
                    base.setdefault("completed_topics", {})
        except Exception:
            pass
        return base

    def _save_state(self):
        try:
            self.state["updated_at"] = time.time()
            os.makedirs(os.path.dirname(os.path.abspath(self.state_path)), exist_ok=True)
            with open(self.state_path, "w", encoding="utf-8") as f:
                json.dump(self.state, f, indent=2)
            return True
        except Exception:
            return False

    def mark_first_run_seen(self, status="seen"):
        self.state["first_run_prompt_seen"] = True
        if status:
            self.state["full_tutorial_status"] = status
        self._save_state()

    # ------------------------------------------------------------------
    # First run / open
    # ------------------------------------------------------------------
    def maybe_launch_first_run(self):
        if not bool(getattr(self.config, "TUTORIAL_FIRST_RUN_ENABLED", True)):
            return False
        if bool(self.state.get("first_run_prompt_seen", False)):
            return False
        return self.open_first_run_prompt()

    def open_first_run_prompt(self):
        try:
            if self.prompt_window is not None and self.prompt_window.winfo_exists():
                self.prompt_window.lift()
                return True
        except Exception:
            pass
        try:
            win = tk.Toplevel(self.root)
            self.prompt_window = win
            win.title("Valor Tutorial")
            win.configure(bg=_C["bg"])
            win.attributes("-topmost", True)
            try:
                win.transient(self.root)
            except Exception:
                pass
            shell = tk.Frame(win, bg=_C["bg"], padx=22, pady=20)
            shell.pack(fill="both", expand=True)
            tk.Label(shell, text="WELCOME TO VALOR", bg=_C["bg"], fg=_C["red"], font=("Segoe UI", 19, "bold")).pack(anchor="w")
            tk.Label(
                shell,
                text="Valor can coach, answer PTT questions, run overlays, and review Film Room. The Tutorial walks you through the visible UI before anything feels crowded.",
                bg=_C["bg"], fg=_C["slate"], font=("Segoe UI", 11), wraplength=560, justify="left",
            ).pack(anchor="w", fill="x", pady=(8, 14))
            tk.Label(
                shell,
                text="Fresh installs start with overlays off. Learn what each overlay does, then turn on only the ones you want.",
                bg=_C["panel"], fg=_C["cyan"], font=("Segoe UI", 10, "bold"), wraplength=540, justify="left", padx=12, pady=10,
            ).pack(anchor="w", fill="x", pady=(0, 16))
            btns = tk.Frame(shell, bg=_C["bg"])
            btns.pack(fill="x")
            self._button(btns, "START FULL TUTORIAL", lambda: self._first_run_start(win), _C["green"], primary=True).pack(side="left", padx=(0, 8))
            self._button(btns, "TABLE OF CONTENTS", lambda: self._first_run_toc(win), _C["cyan"]).pack(side="left", padx=(0, 8))
            self._button(btns, "SKIP FOR NOW", lambda: self._first_run_skip(win), _C["slate"]).pack(side="right")
            win.protocol("WM_DELETE_WINDOW", lambda: self._first_run_skip(win))
            win.geometry("660x300")
            self._center(win, 660, 300)
            return True
        except Exception:
            return False

    def _first_run_start(self, win):
        try:
            win.destroy()
        except Exception:
            pass
        self.mark_first_run_seen("started")
        self.start_full_tutorial()

    def _first_run_toc(self, win):
        try:
            win.destroy()
        except Exception:
            pass
        self.mark_first_run_seen("toc_opened")
        self.open()

    def _first_run_skip(self, win):
        try:
            win.destroy()
        except Exception:
            pass
        self.mark_first_run_seen("skipped")
        self._clear_highlight()

    def open(self, topic_id=None):
        self._ensure_window()
        if topic_id:
            self.open_topic(topic_id)
        else:
            last = str(self.state.get("last_topic_id") or "quick_start")
            self.open_topic(last if last in self.steps_by_topic else "quick_start")
        return True

    def start_full_tutorial(self):
        self._ensure_window()
        steps = []
        for section in self.sections:
            for step in section.get("steps", []):
                row = dict(step)
                row.setdefault("topic_id", section["id"])
                row.setdefault("topic_title", section["title"])
                steps.append(row)
        self.guided_mode = True
        self.current_steps = steps
        self.current_index = 0
        self._show_current_step()
        return True

    def open_topic(self, topic_id):
        topic_id = str(topic_id or "quick_start")
        section = next((s for s in self.sections if s.get("id") == topic_id), None)
        if section is None:
            section = self.sections[0]
        self.guided_mode = False
        self.current_topic_id = section["id"]
        self.current_steps = [dict(s, topic_id=section["id"], topic_title=section["title"]) for s in section.get("steps", [])]
        self.current_index = 0
        self._show_current_step()
        self._select_toc_button(section["id"])

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------
    def _ensure_window(self):
        try:
            if self.window is not None and self.window.winfo_exists():
                self.window.deiconify()
                self.window.lift()
                return
        except Exception:
            pass
        win = tk.Toplevel(self.root)
        self.window = win
        win.title("Valor Tutorial")
        win.configure(bg=_C["bg"])
        try:
            win.transient(self.root)
        except Exception:
            pass
        win.protocol("WM_DELETE_WINDOW", self.close)

        shell = tk.Frame(win, bg=_C["bg"])
        shell.pack(fill="both", expand=True)

        top = tk.Frame(shell, bg=_C["void"], padx=16, pady=12)
        top.pack(fill="x")
        tk.Label(top, textvariable=self.title_var, bg=_C["void"], fg=_C["white"], font=("Segoe UI", 17, "bold")).pack(side="left")
        tk.Label(top, textvariable=self.step_counter_var, bg=_C["void"], fg=_C["cyan"], font=("Consolas", 9, "bold")).pack(side="left", padx=(12, 0))
        self._button(top, "START FULL", self.start_full_tutorial, _C["green"]).pack(side="right", padx=(8, 0))
        self._button(top, "CLOSE", self.close, _C["slate"]).pack(side="right")

        main = tk.Frame(shell, bg=_C["bg"])
        main.pack(fill="both", expand=True, padx=12, pady=12)
        main.grid_columnconfigure(0, minsize=260, weight=0)
        main.grid_columnconfigure(1, weight=1)
        main.grid_rowconfigure(0, weight=1)

        left = tk.Frame(main, bg=_C["panel"], highlightthickness=1, highlightbackground=_C["hair"])
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        tk.Label(left, text="TABLE OF CONTENTS", bg=_C["panel"], fg=_C["cyan"], font=("Segoe UI", 10, "bold"), padx=12, pady=10).pack(fill="x", anchor="w")
        toc_canvas = tk.Canvas(left, bg=_C["panel"], highlightthickness=0)
        toc_scroll = tk.Scrollbar(left, orient="vertical", command=toc_canvas.yview)
        self.topic_list_frame = tk.Frame(toc_canvas, bg=_C["panel"])
        toc_canvas.configure(yscrollcommand=toc_scroll.set)
        toc_canvas.pack(side="left", fill="both", expand=True)
        toc_scroll.pack(side="right", fill="y")
        toc_canvas.create_window((0, 0), window=self.topic_list_frame, anchor="nw")
        self.topic_list_frame.bind("<Configure>", lambda _e: toc_canvas.configure(scrollregion=toc_canvas.bbox("all")))
        self._build_toc_buttons()

        right = tk.Frame(main, bg=_C["panel2"], highlightthickness=1, highlightbackground=_C["hair"])
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_rowconfigure(2, weight=1)
        right.grid_columnconfigure(0, weight=1)

        tk.Label(right, textvariable=self.subtitle_var, bg=_C["panel2"], fg=_C["slate"], font=("Segoe UI", 10), padx=14, pady=8, anchor="w", justify="left").grid(row=0, column=0, sticky="ew")

        self._content_text = scrolledtext.ScrolledText(right, bg=_C["void"], fg=_C["white"], font=("Segoe UI", 11), wrap="word", relief="flat", bd=0, padx=14, pady=12, insertbackground=_C["cyan"], height=18)
        self._content_text.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 8))
        self._content_text.configure(state="disabled")
        self._content_text.tag_config("h", foreground=_C["cyan"], font=("Segoe UI", 13, "bold"))
        self._content_text.tag_config("sub", foreground=_C["amber"], font=("Segoe UI", 11, "bold"))
        self._content_text.tag_config("body", foreground=_C["white"], font=("Segoe UI", 11))
        self._content_text.tag_config("muted", foreground=_C["slate"], font=("Segoe UI", 10))
        self._content_text.tag_config("example", foreground=_C["green"], font=("Consolas", 10))

        demo = tk.Frame(right, bg=_C["panel2"], padx=12, pady=8)
        demo.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 8))
        self._example_frame = tk.Frame(demo, bg=_C["panel2"])
        self._example_frame.pack(fill="x")
        tk.Label(demo, textvariable=self.try_title_var, bg=_C["panel2"], fg=_C["green"], font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x", pady=(8, 2))
        tk.Label(demo, textvariable=self.try_body_var, bg=_C["panel2"], fg=_C["slate"], font=("Segoe UI", 10), anchor="w", justify="left", wraplength=650).pack(fill="x")

        nav = tk.Frame(right, bg=_C["panel2"], padx=12, pady=10)
        nav.grid(row=3, column=0, sticky="ew")
        self._button(nav, "◀ BACK", self.previous_step, _C["slate"]).pack(side="left", padx=(0, 6))
        self._button(nav, "NEXT ▶", self.next_step, _C["cyan"], primary=True).pack(side="left", padx=(0, 6))
        self._button(nav, "TABLE OF CONTENTS", lambda: self.open(), _C["amber"]).pack(side="left", padx=(0, 6))
        self._button(nav, "SKIP / CLOSE", self.close, _C["red_hot"]).pack(side="right")

        win.geometry("1040x740")
        self._center(win, 1040, 740)

    def _build_toc_buttons(self):
        self._toc_buttons = {}
        if self.topic_list_frame is None:
            return
        for child in self.topic_list_frame.winfo_children():
            try:
                child.destroy()
            except Exception:
                pass
        for i, section in enumerate(self.sections, start=1):
            sid = section["id"]
            text = f"{i:02d}. {section['title']}"
            btn = tk.Button(
                self.topic_list_frame, text=text, command=lambda t=sid: self.open_topic(t),
                bg=_C["panel"], fg=_C["slate"], activebackground=_C["void"], activeforeground=_C["white"],
                relief="flat", bd=0, highlightthickness=1, highlightbackground=_C["hair"],
                font=("Segoe UI", 9, "bold"), anchor="w", padx=10, pady=7, cursor="hand2",
            )
            btn.pack(fill="x", padx=8, pady=(0, 4))
            self._toc_buttons[sid] = btn

    def _select_toc_button(self, topic_id):
        for sid, btn in list(self._toc_buttons.items()):
            try:
                active = sid == topic_id
                btn.configure(bg=_C["void"] if active else _C["panel"], fg=_C["cyan"] if active else _C["slate"], highlightbackground=_C["cyan"] if active else _C["hair"])
            except Exception:
                pass

    def _show_current_step(self):
        if not self.current_steps:
            return
        self.current_index = max(0, min(int(self.current_index), len(self.current_steps) - 1))
        step = self.current_steps[self.current_index]
        topic_title = step.get("topic_title") or "Valor Tutorial"
        self.title_var.set("Valor Tutorial")
        self.subtitle_var.set(f"{topic_title} · {step.get('title', '')}")
        self.step_counter_var.set(f"Step {self.current_index + 1} / {len(self.current_steps)}")
        self.state["last_topic_id"] = step.get("topic_id") or self.current_topic_id
        self.state["last_step_id"] = step.get("id") or ""
        self._save_state()
        self._select_toc_button(step.get("topic_id") or "")
        self._render_step(step)
        self._apply_step_highlight(step)

    def _render_step(self, step):
        text = self._content_text
        if text is None:
            return
        try:
            text.configure(state="normal")
            text.delete("1.0", "end")
            text.insert("end", f"{step.get('title', 'Tutorial')}\n", "h")
            why = step.get("why")
            if why:
                text.insert("end", f"\nWhy this matters\n", "sub")
                text.insert("end", f"{why}\n", "body")
            body = step.get("body") or []
            if isinstance(body, str):
                body = [body]
            for block in body:
                text.insert("end", "\n")
                text.insert("end", str(block).strip() + "\n", "body")
            examples = step.get("examples") or []
            if examples:
                text.insert("end", "\nExamples\n", "sub")
                for ex in examples:
                    text.insert("end", f"• {ex}\n", "example")
            note = step.get("note")
            if note:
                text.insert("end", "\n")
                text.insert("end", str(note).strip() + "\n", "muted")
            text.configure(state="disabled")
        except Exception:
            pass
        self._render_examples(step)

    def _render_examples(self, step):
        frame = self._example_frame
        if frame is None:
            return
        for child in frame.winfo_children():
            try:
                child.destroy()
            except Exception:
                pass
        examples = list(step.get("try_examples") or step.get("examples") or [])[:6]
        if not examples:
            self.try_title_var.set("Try it")
            self.try_body_var.set(step.get("try_text") or "This lesson is informational. Use Next to continue or choose a specific topic from the table of contents.")
            return
        self.try_title_var.set(step.get("try_title") or "Try it")
        self.try_body_var.set(step.get("try_text") or "Click an example to see how Valor classifies it.")
        for ex in examples:
            self._button(frame, str(ex), lambda e=ex, s=step: self._example_clicked(s, e), _C["cyan"]).pack(side="left", padx=(0, 6), pady=(0, 4))

    def _example_clicked(self, step, example):
        responses = step.get("example_responses") or {}
        msg = responses.get(example)
        if not msg:
            msg = step.get("try_response") or "This is a valid Tutorial example. In live use, ask it through PTT or use the matching UI control."
        self.try_title_var.set(str(example))
        self.try_body_var.set(str(msg))

    def _apply_step_highlight(self, step):
        target = str(step.get("target") or "").strip()
        mode = str(step.get("mode") or "").strip().lower()
        if mode == "film":
            try:
                self.gui.set_app_mode("film_room")
            except Exception:
                pass
        elif mode == "live":
            try:
                self.gui.set_app_mode("live")
            except Exception:
                pass
        if target:
            try:
                self.gui.highlight_tutorial_target(target)
                return
            except Exception:
                pass
        self._clear_highlight()

    def _clear_highlight(self):
        try:
            self.gui.clear_tutorial_highlight()
        except Exception:
            pass

    def next_step(self):
        if not self.current_steps:
            return
        if self.current_index >= len(self.current_steps) - 1:
            self.state["full_tutorial_status"] = "completed" if self.guided_mode else self.state.get("full_tutorial_status", "seen")
            topic = (self.current_steps[self.current_index] or {}).get("topic_id")
            if topic:
                self.state.setdefault("completed_topics", {})[topic] = True
            self._save_state()
            self.close()
            return
        self.current_index += 1
        self._show_current_step()

    def previous_step(self):
        if not self.current_steps:
            return
        self.current_index = max(0, self.current_index - 1)
        self._show_current_step()

    def close(self):
        self._clear_highlight()
        try:
            if self.window is not None and self.window.winfo_exists():
                self.window.withdraw()
        except Exception:
            pass

    def _button(self, parent, text, command, accent, primary=False):
        return tk.Button(
            parent, text=str(text), command=command,
            bg=accent if primary else _C["void"], fg=_C["void"] if primary else accent,
            activebackground=accent, activeforeground=_C["void"],
            relief="flat", bd=0, highlightthickness=1, highlightbackground=accent,
            font=("Segoe UI", 9, "bold"), padx=10, pady=7, cursor="hand2",
        )

    def _center(self, win, w, h):
        try:
            self.root.update_idletasks()
            rx = int(self.root.winfo_rootx())
            ry = int(self.root.winfo_rooty())
            rw = max(1, int(self.root.winfo_width()))
            rh = max(1, int(self.root.winfo_height()))
            x = rx + max(20, (rw - int(w)) // 2)
            y = ry + max(20, (rh - int(h)) // 2)
            win.geometry(f"{int(w)}x{int(h)}+{int(x)}+{int(y)}")
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Content
    # ------------------------------------------------------------------
    def _build_sections(self):
        return [
            self._section("quick_start", "Quick Start", "welcome", "Welcome to Valor", "header", "live", [
                "Valor is your race engineer, coach, overlay suite, PTT assistant, and Film Room in one desktop app.",
                "The mental model is simple: Live Mode helps while you drive, PTT answers questions, overlays keep information visible, and Film Room reviews what happened after the lap or race.",
                "You do not need to understand every number before driving. The Tutorial teaches the visible UI first so the app feels familiar before the first session.",
            ], why="A comfortable first five minutes is the difference between a driver trusting Valor and feeling overwhelmed."),
            self._section("access_key", "Driver Access Key", "access_key", "Driver Access Key", "access_key", "live", [
                "The Driver Access Key connects the desktop app to the driver’s Valor account, plan, and device lock.",
                "Paste the key here before connecting. SHOW reveals it temporarily so the driver can verify what they pasted.",
                "A missing or rejected key affects account features, but the Tutorial stays available so the driver can still learn the app.",
            ]),
            self._section("connect", "Connect / Stop", "connect", "Connect, Disconnect, and waiting for iRacing", "settings", "live", [
                "CONNECT arms Valor. Valor can be opened before iRacing and should wait safely until the sim session is available.",
                "DISCONNECT stops live monitoring. It should not erase saved tutorial progress, overlay layout, or local driver settings.",
                "The top status changes from offline/waiting/ready so the driver knows whether Valor is waiting on iRacing, account bootstrap, audio, or telemetry.",
            ]),
            self._section("status_ribbon", "Status Ribbon", "ribbon", "The top status ribbon", "ribbon", "live", [
                "The ribbon is the quick truth line: session, track, car, baseline, SDK, mic, voice, course mode, track key, and combo key.",
                "Baseline Missing means Valor can still run, but baseline coaching/comparison is limited. SDK Offline means iRacing data is not available yet.",
                "Track key and combo key are mostly diagnostic. They prove which exact track/car data Valor believes it loaded.",
            ]),
            self._section("race_ready", "Race Ready Check", "race_ready", "Race Ready Check", "race_ready", "live", [
                "Race Ready Check is a local setup check. It is not grading the current lap and it does not require iRacing to be open.",
                "It should surface missing local setup items like access key, PTT bind, mic readiness, data files, or available updates.",
                "When everything is ready, the card hides so the UI stays clean.",
            ]),
            self._section("audio", "Audio, Voice, Mic & Volume", "audio", "Voice, mic, and volume", "audio", "live", [
                "Voice controls how Valor speaks. Valor Volume controls spoken TTS loudness. The microphone selector controls which Windows input Valor listens to for PTT.",
                "Refresh Mic rebuilds the available input list. Test verifies the selected microphone path without needing to enter a session.",
                "Mic unavailable should not stop the app. It only limits voice/PTT input until the audio device is fixed.",
            ]),
            self._ptt_section(),
            self._section("live_coaching", "Live Coaching Loop", "live_coaching", "The live coaching loop", "coaching", "live", [
                "Valor watches the lap, finds the most recoverable corner, picks one target turn, gives a fix, reminds the driver, and checks whether the next attempt improved.",
                "The point is not to dump data. The point is one useful job at a time: target, cause, action, review, repeat.",
            ]),
            self._section("target_turn", "Target Turn Panel", "target_turn", "Target Turn, root cause, loss, and action", "target", "live", [
                "Target Turn is where Valor wants the driver’s attention right now.",
                "Root Cause is what started the loss. Visible Loss is where the loss showed up. Those are not always the same thing.",
                "Action is the next-lap instruction. Goal Pace gives the target window when the data is available.",
            ]),
            self._section("race_snapshot", "Race Snapshot", "race_snapshot", "Race Snapshot", "status_rail", "live", [
                "Race Snapshot summarizes position, timing, incidents, and live context without making the driver stare at black boxes.",
                "Gap trend matters as much as raw gap. A car two seconds back but closing fast can be more important than a car closer but falling away.",
            ]),
            self._section("track_map", "Track Map", "track_map", "Track Map", "track_map", "live", [
                "The Track Map shows lap structure, current position, selected turn, and target turn context.",
                "In Live Mode it is awareness. In Film Room it becomes a navigation surface for replay review.",
            ]),
            self._overlay_section(),
            self._section("pulse", "Pulse Coach", "pulse", "Pulse Coach", "pulse_coach", "live", [
                "Pulse Coach is brake timing by sound. It is separate from Valor’s speaking voice.",
                "It can cue marker, hold, trail, release, and result tones so the driver can feel brake rhythm without a long radio call.",
                "Start with it off until the driver understands the sounds. Use the ? help button and Play buttons to learn the tones.",
            ]),
            self._film_section(),
            self._section("three_worst", "Three Worst Turns", "three_worst", "Driver 3 Worst Turns", "film_worst", "film", [
                "Three Worst Turns are the fastest review path after a session. They are not an insult; they rank where the most useful time is hiding.",
                "Worst Turn 1 is the biggest opportunity, then 2 and 3. SHOW THIS LAP moves the current replay focus to that turn. COMPARE asks Valor to compare best and worst versions.",
                "This is where a driver should start when they do not know what to review first.",
            ]),
            self._section("race_moments", "Race Moments", "moments", "Key Moments", "film_moments", "film", [
                "Race Moments are replay bookmarks: starts, finishes, incidents, passes, lost positions, pressure moments, and big delta swings.",
                "They make Film Room useful for racecraft, not just pure lap time.",
            ]),
            self._section("coaching_eyes", "Coaching Eyes", "eyes", "Coaching Eyes", "film_eyes", "film", [
                "Coaching Eyes is Film Room’s watch-with-me mode. It is off by default and only runs in Film Room.",
                "Quiet calls only major review moments. On is more active, but still only reacts to meaningful moments. Off keeps it silent unless the driver asks.",
                "Dive Deeper jumps into a Coaching Eyes insight and asks Valor to explain the moment like an engineer.",
            ]),
            self._section("progression", "Progression", "progression", "Progression", "progression", "live", [
                "Progression is Valor’s memory across sessions. One lap tells what happened; progression tells what is becoming a pattern.",
                "The footer summarizes recent sessions, best laps, usable pace, worst turns, losses, notes, and next focus.",
                "This is how Valor becomes a long-term driver development tool instead of only a lap-by-lap coach.",
            ]),
            self._section("updates", "Updates & Baselines", "updates", "Updates and baselines", "settings", "live", [
                "App updates and baseline/data updates are separate. App updates change the Valor desktop program. Data updates change available track/car reference data.",
                "Baseline Missing does not mean Valor is broken. It means the exact reference for that combo is not loaded, so comparison quality is limited.",
            ]),
            self._section("troubleshooting", "Troubleshooting", "troubleshooting", "Fast troubleshooting", "settings", "live", [
                "No mic: refresh mic, select Windows Default Input or the exact microphone, then Test.",
                "No overlays: turn on the overlay checkboxes you want, then click OPEN SET. Fresh installs intentionally start with none selected.",
                "SDK Offline: open iRacing, enter a session, then let Valor wait until the SDK is ready.",
                "Baseline Missing: update data/baselines or use the app without baseline comparison until the combo is supported.",
                "Film Room empty: complete or load a usable session/replay first.",
            ]),
        ]

    def _section(self, sid, title, step_id, step_title, target, mode, body, why=None, examples=None, try_examples=None, example_responses=None, note=None):
        return {
            "id": sid,
            "title": title,
            "steps": [{
                "id": step_id,
                "title": step_title,
                "target": target,
                "mode": mode,
                "why": why,
                "body": body,
                "examples": examples or [],
                "try_examples": try_examples or examples or [],
                "example_responses": example_responses or {},
                "note": note,
            }],
        }

    def _ptt_section(self):
        examples = [
            "How do I take Turn 4?",
            "What am I losing in Turn 4?",
            "Compare Turn 4 to baseline.",
            "Where can I pass this guy?",
            "Can we make fuel?",
            "Jump to my best lap.",
        ]
        responses = {
            "How do I take Turn 4?": "How-to question. Valor should answer with ideal method: brake reference, gear, apex/min speed idea, throttle pickup, and corner priority.",
            "What am I losing in Turn 4?": "Baseline comparison question. Valor should compare your recent execution against the reference and tell you the real loss pattern.",
            "Compare Turn 4 to baseline.": "Detailed execution comparison. Valor should talk entry, brake timing, minimum speed, rotation, throttle pickup, and exit.",
            "Where can I pass this guy?": "Racecraft question. Valor uses gap, pressure, class context, and track knowledge. It does not pretend to know the opponent’s telemetry.",
            "Can we make fuel?": "Strategy question. Valor uses fuel level, fuel per lap, laps/time remaining, and margin.",
            "Jump to my best lap.": "Film Room command. Valor moves replay focus instead of giving a live driving answer.",
        }
        return self._section(
            "ptt", "PTT Masterclass", "ptt_masterclass", "PTT Masterclass", "ptt", "live",
            [
                "PTT is Valor’s driver-radio command system. It is not just generic AI chat.",
                "Hold your PTT button, ask one clear question, then release. While driving, shorter is safer. In Film Room, detailed follow-ups are fine.",
                "How-to questions ask for the ideal method: ‘How do I take Turn 4?’ Baseline questions ask what your telemetry lost: ‘What am I losing in Turn 4?’",
                "Live coaching questions ask for the current job: ‘What should I fix next?’ Racecraft questions ask about attack, defense, pressure, and passing. Strategy questions ask fuel, stint, pit, and race phase. Awareness questions ask gaps and nearby cars. Film Room commands move replay focus or compare examples.",
                "Good while driving: ‘Turn 4, one fix?’ ‘Where can I pass?’ ‘Can we make fuel?’ Better for Film Room: ‘Compare my entry, apex, and exit against baseline in Turn 4.’",
            ],
            why="PTT is one of Valor’s biggest differentiators. Drivers need to know what they can ask and why different question types produce different answers.",
            examples=examples,
            try_examples=examples,
            example_responses=responses,
            note="The Tutorial examples do not send real PTT commands. They teach the routing categories so the driver knows how to speak to Valor.",
        )

    def _overlay_section(self):
        examples = ["Aura", "Brake", "Radar", "Delta", "Relative", "Radio"]
        responses = {
            "Aura": "Compact driving HUD. Useful when the driver wants Valor’s most important live signal without staring at the main app.",
            "Brake": "Brake Coach. Shows brake timing, peak brake, release shape, throttle return, and corner rhythm references.",
            "Radar": "Nearby-car awareness. Helps with overlap, pressure, and side-by-side confidence.",
            "Delta": "Time gain/loss against the selected reference such as last lap, session best, personal best, or Valor baseline.",
            "Relative": "Cars around you and useful gap context. Helpful for traffic, pressure, and multiclass awareness.",
            "Radio": "Visual copy of Valor’s spoken calls. Useful if cockpit audio is loud or a call is missed.",
        }
        return self._section(
            "overlays", "Overlay Masterclass", "overlay_masterclass", "Overlay Masterclass", "overlays", "live",
            [
                "Overlays are optional. They are Valor’s quiet information layer. PTT is for questions, voice is for important calls, and overlays are for information the driver wants visible without asking.",
                "Fresh installs start with no overlays selected so the screen does not get crowded before the driver understands them.",
                "OPEN SET opens selected overlays only. HIDE ALL hides overlay windows but keeps the selected set saved. EDIT shows movement/resize handles when supported.",
                "Hover an overlay to reveal controls. Drag to move. Use the resize corner to resize. X closes that asset. Reopen it from the main Valor UI.",
                "Valor does not choose a layout for the driver. Learn what each overlay does, then manually turn on only the ones that fit your screen and driving style.",
                "Overlay meanings: Aura = compact coaching HUD. Steer = steering behavior/reference. Brake = braking rhythm and release. Radar = nearby cars. Map = track position. Delta = time gain/loss. Race = timing board. Relative = nearby gaps. Battle = immediate fight. Radio = spoken calls visually.",
            ],
            why="Overlays can make Valor feel powerful or crowded. Starting off and teaching each asset first keeps the first impression clean.",
            examples=examples,
            try_examples=examples,
            example_responses=responses,
        )

    def _film_section(self):
        examples = ["Show me Turn 4", "What were my three worst turns?", "Compare best and worst Turn 2", "Coaching Eyes quiet", "Dive deeper"]
        responses = {
            "Show me Turn 4": "Film Room navigation command. Valor should move replay/map focus to that turn when data is available.",
            "What were my three worst turns?": "Session review question. Valor summarizes the three biggest Film Room opportunities.",
            "Compare best and worst Turn 2": "Best/worst version comparison. Valor explains why one example worked better than the other.",
            "Coaching Eyes quiet": "Mode command. Valor watches replay and only calls major review moments.",
            "Dive deeper": "Follow-up command. Valor expands the currently selected Coaching Eyes insight or review focus.",
        }
        return self._section(
            "film_room", "Film Room", "film_room", "Film Room", "film_room", "film",
            [
                "Film Room is where Valor stops being a live coach and becomes a replay engineer.",
                "The visible fields show review context, replay state, lap, time, focused event, focused car, camera, best lap, most lost, root trend, net position, incidents, and viewing focus.",
                "Use the replay controls to move around. Use Ask Valor for follow-ups. Use Three Worst Turns when you do not know where to start.",
                "Film Room PTT is different from live PTT: it can move replay context, compare examples, answer follow-ups, and use Coaching Eyes insights.",
            ],
            why="Drivers should leave the Tutorial knowing that Film Room is not a dead data screen. It is the review cockpit.",
            examples=examples,
            try_examples=examples,
            example_responses=responses,
        )
