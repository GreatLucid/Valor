"""
VALOR OVERLAY ENGINE — PASS O38
Separate movable/resizable/closable overlay assets for Valor radio, delta, track map, and brake coach.

Design goals:
- Separate from the main Valor GUI.
- No direct iRacing SDK reads.
- No telemetry polling.
- Each overlay asset is independently movable, resizable, and closable.
- Closed assets stay closed until Valor UI reopens them.
- Delta target can be selected from the overlay itself.
- Layout persists to valor_overlay_layout.json.
- Pass O9: compact/transparent track-map asset with no large surrounding card.
- Pass O10: brake/throttle coach asset, Valor's FE-style imagination of the racing line.
- Pass O11: HUD-style brake coach polish, peak-brake badge, full turn strip, quicker pedal bars.
- Pass O12: fast coach redraw loop and smoother map/coach cursor cadence.
- Pass O14: true delta traces for baseline, last lap, session best, and PB.
- Pass O15: threat radar asset fed by Valor racecraft context.
- Pass O20: split battle knowledge into a separate movable asset and simplify radar side-space chrome.
- Pass O22: HUD-style radar, no large card, no clear-side pips until a car is alongside.
- Pass O23: correct radar visual regression; return to centerline gap radar with side-only signals.
- Pass O24: limit centerline radar to 2 ahead / 2 behind and label only closest ahead/behind.
- Pass O30: static map renderer; move traffic/driver markers instead of full-redrawing the track.
- Pass O34: compact readable overlays; petite delta; clearer Race/Relative boards.
- Pass O36: standings column priority: Last+Gap core, compact full-value expansion.
- Pass O35: class-colored track map, start/finish stripe, entry turn labels, numbered dots.
- Pass O38: timing-board stale-row cleanup, real V trend column, purple fastest treatment, iRacing SR colors, no map legend.

Public contract used by main.py:
- OverlayEngine(root, config=None)
- start()
- stop()
- update_radio_call(text, priority="info", category="general", speech_started_at=None, speech_duration_sec=None, playback_state="queued")
- update_delta_packet(packet)
- update_map_packet(packet)
- update_coach_packet(packet)
- update_radar_packet(packet)
- update_aura_packet(packet)
- update_steer_packet(packet)
- update_field_packet(packet)
- update_tow_packet(packet)
- update_status(**kwargs)
- show_asset(asset_id, force=True)
- show_all(force=True)
"""

import json
import math
import os
import re
import time
import tkinter as tk
import tkinter.font as tkfont


_C = {
    "bg": "#03060a",
    "card": "#060b12",
    "card_2": "#08121d",
    "card_3": "#0a1724",
    "hair": "#1b2b3d",
    "hair_bright": "#355575",
    "accent": "#5DE2FF",
    "accent_dim": "#143344",
    "text": "#E8F4FF",
    "muted": "#6B8499",
    "dim": "#3A4D5E",
    "green": "#00FFA3",
    "red": "#FF4060",
    "amber": "#FFB800",
    "purple": "#C87BFF",
    "purple_dim": "#2a1638",
    "threat": "#FF2D55",
    "threat_dim": "#7a1a32",
    "purple": "#c87bff",
    "purple_dim": "#231238",
}

_TRANSPARENT_BG = "#010203"  # chroma key for the map-only overlay on Windows

_PRIORITY_STYLE = {
    "info": {"color": _C["accent"], "label": "INFO"},
    "coaching": {"color": _C["green"], "label": "COACH"},
    "ptt": {"color": _C["accent"], "label": "PTT"},
    "spotter": {"color": _C["amber"], "label": "SPOT"},
    "racecraft": {"color": _C["amber"], "label": "RACE"},
    "flag": {"color": _C["amber"], "label": "FLAG"},
    "warning": {"color": _C["amber"], "label": "WARN"},
    "critical": {"color": _C["red"], "label": "CRIT"},
    "system": {"color": _C["muted"], "label": "SYS"},
}

_DELTA_TARGETS = [
    ("session_best", "SESSION BEST"),
    ("last_lap", "LAST LAP"),
    ("valor_baseline", "VALOR BASELINE"),
    ("personal_best", "PERSONAL BEST"),
]
_DELTA_LABELS = dict(_DELTA_TARGETS)

_STANDINGS_MODES = [
    ("overall", "OVERALL"),
    ("class", "CLASS"),
    ("battle", "BATTLE"),
]
_STANDINGS_LABELS = dict(_STANDINGS_MODES)

_RELATIVE_MODES = [
    ("battle", "BATTLE"),
    ("threat", "THREAT"),
    ("compact", "COMPACT"),
]
_RELATIVE_LABELS = dict(_RELATIVE_MODES)


class _OverlayAsset:
    """One independently movable/resizable overlay asset window."""

    def __init__(self, owner, asset_id, title, default_geometry, min_size, draw_callback, controls_callback=None):
        self.owner = owner
        self.asset_id = str(asset_id)
        self.title = str(title)
        self.default_geometry = dict(default_geometry)
        self.min_w, self.min_h = int(min_size[0]), int(min_size[1])
        self.draw_callback = draw_callback
        self.controls_callback = controls_callback

        self.window = None
        self.canvas = None
        self.close_button = None
        self.controls = []
        self._last_canvas_size = (None, None)
        self._resize_draw_at = 0.0
        self._drag = {"mode": None, "x": 0, "y": 0, "win_x": 0, "win_y": 0, "w": 0, "h": 0}
        # Overlay edit/resize affordance state. The HUD assets stay clean while
        # driving, but become visibly grabbable whenever the mouse is over them
        # or the user is moving/resizing them.
        self._hover = False
        self._chrome_visible_until = 0.0
        self._last_cursor = ""

    def geometry(self):
        layout = self.owner._asset_layout(self.asset_id, self.default_geometry)
        w = max(self.min_w, int(layout.get("w", self.default_geometry.get("w", self.min_w))))
        h = max(self.min_h, int(layout.get("h", self.default_geometry.get("h", self.min_h))))
        x = int(layout.get("x", self.default_geometry.get("x", 80)))
        y = int(layout.get("y", self.default_geometry.get("y", 80)))
        try:
            x, y, w, h = self.owner._clamp_overlay_geometry(
                self.asset_id, x, y, w, h,
                min_w=self.min_w,
                min_h=self.min_h,
                default_geometry=self.default_geometry,
            )
        except Exception:
            pass
        return x, y, w, h

    def exists(self):
        try:
            return bool(self.window and self.window.winfo_exists())
        except Exception:
            return False

    def is_closed(self):
        try:
            blob = self.owner._layout.setdefault("assets", {}).setdefault(self.asset_id, {})
            return bool(blob.get("closed", False))
        except Exception:
            return False

    def _persist_geometry(self):
        try:
            if not self.exists():
                return
            w, h = self.size()
            x, y = int(self.window.winfo_x()), int(self.window.winfo_y())
            try:
                x, y, w, h = self.owner._clamp_overlay_geometry(
                    self.asset_id, x, y, int(w), int(h),
                    min_w=self.min_w,
                    min_h=self.min_h,
                    default_geometry=self.default_geometry,
                )
            except Exception:
                pass
            self.owner._layout.setdefault("assets", {}).setdefault(self.asset_id, {})
            self.owner._layout["assets"][self.asset_id].update({
                "x": int(x),
                "y": int(y),
                "w": int(w),
                "h": int(h),
            })
        except Exception:
            pass

    def set_closed(self, closed=True):
        try:
            if self.exists():
                self._persist_geometry()
            self.owner._layout.setdefault("assets", {}).setdefault(self.asset_id, {})
            self.owner._layout["assets"][self.asset_id]["closed"] = bool(closed)
            self.owner._save_layout()
        except Exception:
            pass

    def close_persistent(self):
        self.set_closed(True)
        self.hide()

    def build(self):
        if self.exists():
            return
        x, y, w, h = self.geometry()
        win = tk.Toplevel(self.owner.root)
        win.title(self.title)
        bg_color = _TRANSPARENT_BG if self.asset_id in {"map", "coach", "radar", "aura", "steer"} else _C["bg"]
        win.configure(bg=bg_color)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        try:
            win.attributes("-alpha", max(0.35, min(1.0, float(self.owner.opacity))))
        except Exception:
            pass
        if self.asset_id in {"map", "coach", "radar", "aura", "steer"}:
            try:
                win.attributes("-transparentcolor", bg_color)
            except Exception:
                # Unsupported on some platforms; the map will still use the compact frame.
                pass
        win.geometry(f"{w}x{h}+{x}+{y}")
        try:
            win.resizable(False, False)
        except Exception:
            pass

        canvas = tk.Canvas(win, width=w, height=h, bg=bg_color, highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)

        for widget in (win, canvas):
            widget.bind("<Enter>", self._on_enter)
            widget.bind("<Leave>", self._on_leave)
            widget.bind("<Motion>", self._on_hover_motion)
            widget.bind("<ButtonPress-1>", self._on_press)
            widget.bind("<B1-Motion>", self._on_motion)
            widget.bind("<ButtonRelease-1>", self._on_release)
            widget.bind("<Button-3>", self._on_right_click)
            widget.bind("<Double-Button-1>", self._on_double_click)

        self.window = win
        self.canvas = canvas
        self._build_controls()
        self.draw()

    def _build_controls(self):
        if not self.exists():
            return
        controls = []
        try:
            self.close_button = tk.Button(
                self.window,
                text="×",
                command=self.close_persistent,
                bg="#07101a" if self.asset_id in {"map", "coach", "radar", "aura", "steer"} else "#08121d",
                fg=_C["accent"] if self.asset_id in {"map", "coach", "radar", "aura", "steer"} else _C["muted"],
                activebackground=_C["red"],
                activeforeground=_C["text"],
                font=("Consolas", 10, "bold"),
                relief="flat",
                bd=0,
                padx=0,
                pady=0,
                cursor="hand2",
                highlightthickness=0,
            )
            controls.append({
                "widget": self.close_button,
                "place": lambda w, h: {"x": max(0, int(w) - 25), "y": 7, "width": 18, "height": 18},
            })
        except Exception:
            self.close_button = None
        try:
            if callable(self.controls_callback):
                controls.extend(list(self.controls_callback(self) or []))
        except Exception:
            pass
        self.controls = controls

    def show(self, force=False):
        if force:
            self.set_closed(False)
        elif self.is_closed():
            return False
        if not self.exists():
            self.build()
        try:
            self.window.deiconify()
            self.window.lift()
            self.window.attributes("-topmost", True)
            self.draw()
            return True
        except Exception:
            return False

    def hide(self):
        try:
            if self.exists():
                self.window.withdraw()
        except Exception:
            pass

    def destroy(self):
        try:
            if self.exists():
                self.window.destroy()
        except Exception:
            pass
        self.window = None
        self.canvas = None
        self.close_button = None
        self.controls = []

    def size(self):
        try:
            if self.exists():
                return max(self.min_w, int(self.window.winfo_width())), max(self.min_h, int(self.window.winfo_height()))
        except Exception:
            pass
        _x, _y, w, h = self.geometry()
        return w, h

    def draw(self):
        if not self.exists() or self.canvas is None:
            return
        try:
            w, h = self.size()
            if self._last_canvas_size != (int(w), int(h)):
                self.canvas.config(width=w, height=h)
                self._last_canvas_size = (int(w), int(h))

            # O30: the track map owns its own canvas invalidation. It keeps the
            # static circuit layer alive and only moves/redraws marker items.
            # Every other overlay keeps the original safe full-redraw path.
            if self.asset_id == "map":
                self.draw_callback(self, self.canvas, w, h)
                try:
                    self.canvas.delete("map_resize_handle")
                    self.canvas.delete("overlay_chrome")
                except Exception:
                    pass
            else:
                self.canvas.delete("all")
                self.draw_callback(self, self.canvas, w, h)
            self._draw_overlay_chrome(self.canvas, w, h)
            self._place_controls(w, h)
        except Exception:
            pass

    def _place_controls(self, w, h):
        # Controls are normal Tk widgets placed over the canvas. For transparent
        # HUD assets, keep the close button hidden until the asset is actually
        # hovered/edited so the map does not look permanently selected.
        try:
            chrome_visible = bool(self._chrome_visible())
            for item in self.controls:
                widget = item.get("widget")
                if widget is None:
                    continue
                if widget is self.close_button and self.asset_id in {"map", "coach", "radar", "aura", "steer"} and not chrome_visible:
                    try:
                        widget.place_forget()
                    except Exception:
                        pass
                    continue
                place_fn = item.get("place")
                opts = place_fn(w, h) if callable(place_fn) else item.get("place_opts", {})
                widget.place(**opts)
        except Exception:
            pass

    def _resize_hitbox_px(self):
        try:
            # Transparent HUD assets need a generous practical target because
            # there is no OS chrome and transparent pixels may not reliably
            # receive mouse events. The visual handle stays subtle; the hit zone
            # is intentionally larger so resizing is easy from a sim rig.
            cfg = getattr(self.owner, "config", None)
            if self.asset_id == "map":
                return max(64, int(getattr(cfg, "OVERLAY_MAP_RESIZE_EDGE_PX", 90) or 90))
            if self.asset_id in {"coach", "radar", "aura", "steer"}:
                return max(58, int(getattr(cfg, "OVERLAY_HUD_RESIZE_EDGE_PX", 78) or 78))
            return max(42, int(getattr(cfg, "OVERLAY_RESIZE_EDGE_PX", 52) or 52))
        except Exception:
            return 72 if self.asset_id in {"coach", "radar", "aura", "steer", "map"} else 48

    def _resize_grab_pad_px(self):
        try:
            cfg = getattr(self.owner, "config", None)
            if self.asset_id == "map":
                return max(48, int(getattr(cfg, "OVERLAY_MAP_MIN_GRAB_PAD_PX", 64) or 64))
            if self.asset_id in {"coach", "radar", "aura", "steer"}:
                return max(44, int(getattr(cfg, "OVERLAY_HUD_MIN_GRAB_PAD_PX", 58) or 58))
            return max(34, int(getattr(cfg, "OVERLAY_MIN_GRAB_PAD_PX", 42) or 42))
        except Exception:
            return 54 if self.asset_id in {"coach", "radar", "aura", "steer", "map"} else 38

    def _is_in_resize_zone(self, x, y, w=None, h=None):
        try:
            if w is None or h is None:
                w, h = self.size()
            hit = max(1, int(self._resize_hitbox_px()))
            # Primary bottom-right corner target. This is intentionally much
            # larger than the visible icon.
            x = int(x)
            y = int(y)
            if x >= int(w) - hit and y >= int(h) - hit:
                return True
            # Secondary edge catch: if the driver lands on the extreme right or
            # bottom edge near the corner, still treat it as resize. This makes
            # HUD windows feel like they have a real resize grip instead of a
            # pixel-perfect icon.
            edge = max(12, min(26, hit // 3))
            near_corner = max(30, hit)
            if x >= int(w) - edge and y >= int(h) - near_corner:
                return True
            if y >= int(h) - edge and x >= int(w) - near_corner:
                return True
            return False
        except Exception:
            return False

    def _pointer_inside_window(self):
        try:
            if not self.exists():
                return False
            px = int(self.window.winfo_pointerx())
            py = int(self.window.winfo_pointery())
            wx = int(self.window.winfo_rootx())
            wy = int(self.window.winfo_rooty())
            ww = int(self.window.winfo_width())
            wh = int(self.window.winfo_height())
            return wx <= px <= wx + ww and wy <= py <= wy + wh
        except Exception:
            return False

    def _chrome_visible(self):
        try:
            if bool(getattr(self.owner, "_overlay_edit_mode", False)):
                return True
            if self._drag.get("mode"):
                return True
            # Transparent/chroma-key windows can occasionally miss a Leave
            # event, which made the map look permanently hovered. Verify the
            # real pointer bounds before honoring the hover flag/timer.
            pointer_inside = self._pointer_inside_window()
            if bool(getattr(self, "_hover", False)) and pointer_inside:
                return True
            return pointer_inside and time.time() < float(getattr(self, "_chrome_visible_until", 0.0) or 0.0)
        except Exception:
            return False

    def _draw_chrome_only(self):
        """Refresh only the overlay edit chrome without redrawing HUD content.

        Hover/leave events happen on the Tk UI thread. Redrawing the whole Aura,
        radar, brake coach, or map just to show a border can make high-cadence
        overlays feel like they dropped frames. Keep the data layer intact and
        redraw only the chrome tag.
        """
        try:
            if not self.exists() or self.canvas is None:
                return
            w, h = self.size()
            try:
                self.canvas.delete("overlay_chrome")
                self.canvas.delete("map_resize_handle")
            except Exception:
                pass
            self._draw_overlay_chrome(self.canvas, w, h)
            self._place_controls(w, h)
        except Exception:
            pass

    def _draw_resize_handle(self, c, w, h, tag=None):
        try:
            visible = self._chrome_visible()
            tags = (str(tag), "overlay_chrome") if tag else ("overlay_chrome",)
            pad = max(20, int(self._resize_grab_pad_px()))
            hud_asset = self.asset_id in {"map", "coach", "radar", "aura", "steer"}

            if visible:
                # Large practical resize pad, but draw it cheaply. Aura gets no
                # outer frame; the hover/edit color lives only in the resize
                # grip so it can stay centered on the driving view.
                if self.asset_id == "aura":
                    visual_pad = max(54, min(pad + 10, 92))
                    c.create_polygon(
                        w - visual_pad, h, w, h - visual_pad, w, h,
                        fill=_C["accent_dim"], outline="", tags=tags,
                    )
                    for off in (14, 28, 42, 56):
                        if off < visual_pad - 4:
                            c.create_line(w - off, h - 7, w - 7, h - off, fill=_C["accent"], width=1, tags=tags)
                    return

                visual_pad = max(46, min(pad + 6, 78)) if hud_asset else max(36, min(pad + 2, 58))
                c.create_polygon(
                    w - visual_pad, h, w, h - visual_pad, w, h,
                    fill=_C["accent_dim"], outline="", tags=tags,
                )
                for off in (12, 24, 36):
                    if off < visual_pad - 4:
                        c.create_line(w - off, h - 6, w - 6, h - off, fill=_C["accent"], width=1, tags=tags)
                return

            # Transparent/chroma-key HUD overlays only receive mouse events over
            # non-transparent pixels. Aura cannot use a filled triangle because
            # it lives in the driver's center view. Keep the practical clickable
            # pixels, but make the idle state an outline/lattice that is almost
            # invisible; hover/edit draws the real color above.
            if hud_asset:
                quiet_pad = max(40, min(pad, 62))
                if self.asset_id == "aura":
                    quiet_pad = max(54, min(pad + 10, 86))
                    quiet = "#010304"  # near the chroma key: clickable, barely visible
                    # Outer triangle outline only. No filled wedge in the center view.
                    c.create_line(w - quiet_pad, h - 1, w - 1, h - quiet_pad, fill=quiet, width=2, tags=tags)
                    c.create_line(w - quiet_pad, h - 1, w - 1, h - 1, fill=quiet, width=2, tags=tags)
                    c.create_line(w - 1, h - quiet_pad, w - 1, h - 1, fill=quiet, width=2, tags=tags)
                    # A few near-invisible internal grab lines preserve easy mouse
                    # capture without drawing a solid triangle over the road.
                    for off in (18, 34, 50, 66):
                        if off < quiet_pad - 5:
                            c.create_line(w - off, h - 3, w - 3, h - off, fill=quiet, width=2, tags=tags)
                    return

                fill = "#02070d" if self.asset_id == "map" else "#061424"
                c.create_polygon(
                    w - quiet_pad, h, w, h - quiet_pad, w, h,
                    fill=fill, outline="", tags=tags,
                )
                for off in (14, 28):
                    if off < quiet_pad - 4:
                        c.create_line(w - off, h - 6, w - 6, h - off, fill=_C["hair_bright"], width=1, tags=tags)
                return

            x0, y0 = max(0, w - 30), max(0, h - 30)
            c.create_polygon(w - 36, h, w, h - 36, w, h, fill=_C["card_2"], outline="", tags=tags)
            c.create_line(x0 + 7, h - 5, w - 5, y0 + 7, fill=_C["hair_bright"], width=1, tags=tags)
            c.create_line(x0 + 17, h - 5, w - 5, y0 + 17, fill=_C["hair_bright"], width=1, tags=tags)
        except Exception:
            pass

    def _draw_overlay_chrome(self, c, w, h):
        """Draw low-noise hover/edit chrome.

        The previous pass made the overlay easy to edit, but the instructional
        drag/resize text crowded the top of the HUD. Keep the usability win:
        bigger hitboxes, hover border, resize pad. Remove the explanation bar.
        """
        try:
            visible = self._chrome_visible()
            tags = ("overlay_chrome",)
            if visible and self.asset_id != "aura":
                accent = _C["amber"] if self.asset_id in {"relative", "radar", "battle"} else _C["accent"]
                c.create_rectangle(1, 1, max(2, w - 2), max(2, h - 2), outline=accent, width=1, tags=tags)
                # Tiny corner ticks are enough to show this is editable without
                # adding a top instruction strip over the overlay content.
                tick = 14
                c.create_line(4, 4, 4 + tick, 4, fill=accent, width=1, tags=tags)
                c.create_line(4, 4, 4, 4 + tick, fill=accent, width=1, tags=tags)
                c.create_line(w - 4, 4, w - 4 - tick, 4, fill=accent, width=1, tags=tags)
                c.create_line(w - 4, 4, w - 4, 4 + tick, fill=accent, width=1, tags=tags)
            self._draw_resize_handle(c, w, h, tag="map_resize_handle" if self.asset_id == "map" else None)
        except Exception:
            try:
                self._draw_resize_handle(c, w, h)
            except Exception:
                pass

    def _on_enter(self, _event=None):
        try:
            self._hover = True
            self._chrome_visible_until = time.time() + 0.75
            self._draw_chrome_only()
        except Exception:
            pass

    def _on_leave(self, _event=None):
        try:
            self._hover = False
            self._chrome_visible_until = time.time() + 0.35
            self._set_cursor("")
            self._draw_chrome_only()
        except Exception:
            pass

    def _set_cursor(self, cursor_name):
        try:
            cursor_name = str(cursor_name or "")
            if cursor_name == getattr(self, "_last_cursor", ""):
                return
            self._last_cursor = cursor_name
            if self.exists():
                self.window.configure(cursor=cursor_name)
                if self.canvas is not None:
                    self.canvas.configure(cursor=cursor_name)
        except Exception:
            pass

    def _on_hover_motion(self, event):
        try:
            if self._drag.get("mode"):
                return
            w, h = self.size()
            self._hover = True
            self._chrome_visible_until = time.time() + 0.75
            if self._is_in_resize_zone(getattr(event, "x", 0), getattr(event, "y", 0), w, h):
                self._set_cursor("size_nw_se")
            else:
                self._set_cursor("fleur")
            # Do not redraw every mouse pixel; just keep the chrome alive.
            now = time.time()
            if now >= float(getattr(self, "_hover_draw_at", 0.0) or 0.0):
                try:
                    cfg = getattr(self.owner, "config", None)
                    redraw_sec = float(getattr(cfg, "OVERLAY_HOVER_REDRAW_SEC", 0.20) or 0.20)
                except Exception:
                    redraw_sec = 0.20
                self._hover_draw_at = now + max(0.08, redraw_sec)
                self._draw_chrome_only()
        except Exception:
            pass

    def _on_press(self, event):
        try:
            w, h = self.size()
            self._hover = True
            self._chrome_visible_until = time.time() + 1.0
            mode = "resize" if self._is_in_resize_zone(event.x, event.y, w, h) else "drag"
            self._set_cursor("size_nw_se" if mode == "resize" else "fleur")
            self._drag = {
                "mode": mode,
                "x": int(event.x_root),
                "y": int(event.y_root),
                "win_x": int(self.window.winfo_x()),
                "win_y": int(event.y_root),
                "w": int(w),
                "h": int(h),
            }
            # Correct the stored window Y separately; event root Y is only for drag delta.
            try:
                self._drag["win_y"] = int(self.window.winfo_y())
            except Exception:
                pass
            try:
                self.owner._begin_overlay_interaction()
            except Exception:
                pass
        except Exception:
            self._drag["mode"] = None

    def _on_motion(self, event):
        try:
            mode = self._drag.get("mode")
            if not mode:
                return
            dx = int(event.x_root) - int(self._drag.get("x", 0))
            dy = int(event.y_root) - int(self._drag.get("y", 0))
            try:
                self.owner._poke_overlay_interaction()
            except Exception:
                pass
            self._hover = True
            self._chrome_visible_until = time.time() + 1.0
            if mode == "resize":
                nw = max(self.min_w, int(self._drag.get("w", self.min_w)) + dx)
                nh = max(self.min_h, int(self._drag.get("h", self.min_h)) + dy)
                nx = int(self._drag.get('win_x', 0))
                ny = int(self._drag.get('win_y', 0))
                try:
                    nx, ny, nw, nh = self.owner._clamp_overlay_geometry(
                        self.asset_id, nx, ny, nw, nh,
                        min_w=self.min_w,
                        min_h=self.min_h,
                        default_geometry=self.default_geometry,
                    )
                except Exception:
                    pass
                self.window.geometry(f"{int(nw)}x{int(nh)}+{int(nx)}+{int(ny)}")
                # Redrawing every mouse-motion event is expensive in Tkinter,
                # especially for map/radar-style assets. During resize, draw a
                # throttled preview and do the final redraw on release.
                now = time.time()
                if now >= float(getattr(self, "_resize_draw_at", 0.0) or 0.0):
                    try:
                        cfg = getattr(self.owner, "config", None)
                        preview_sec = float(getattr(cfg, "OVERLAY_RESIZE_PREVIEW_DRAW_SEC", 0.10) or 0.10)
                    except Exception:
                        preview_sec = 0.10
                    self._resize_draw_at = now + max(0.06, preview_sec)
                    self.draw()
            else:
                nx = int(self._drag.get("win_x", 0)) + dx
                ny = int(self._drag.get("win_y", 0)) + dy
                w, h = self.size()
                try:
                    nx, ny, w, h = self.owner._clamp_overlay_geometry(
                        self.asset_id, nx, ny, int(w), int(h),
                        min_w=self.min_w,
                        min_h=self.min_h,
                        default_geometry=self.default_geometry,
                    )
                except Exception:
                    pass
                self.window.geometry(f"{int(w)}x{int(h)}+{int(nx)}+{int(ny)}")
        except Exception:
            pass

    def _on_release(self, _event=None):
        try:
            self._drag["mode"] = None
            if not self.exists():
                return
            try:
                self.owner._end_overlay_interaction()
            except Exception:
                pass
            self._persist_geometry()
            self.owner._save_layout()
            self._set_cursor("size_nw_se" if self._hover else "")
            self.draw()
        except Exception:
            pass

    def _on_right_click(self, _event=None):
        self.hide()

    def _on_double_click(self, _event=None):
        """Double-click the asset shell to reset only that asset's size."""
        try:
            if not self.exists():
                return
            x = int(self.window.winfo_x())
            y = int(self.window.winfo_y())
            w = max(self.min_w, int(self.default_geometry.get("w", self.min_w)))
            h = max(self.min_h, int(self.default_geometry.get("h", self.min_h)))
            self.window.geometry(f"{w}x{h}+{x}+{y}")
            self.owner._layout.setdefault("assets", {}).setdefault(self.asset_id, {})
            self.owner._layout["assets"][self.asset_id].update({"x": x, "y": y, "w": w, "h": h})
            self.owner._save_layout()
            self.draw()
        except Exception:
            pass


class OverlayEngine:
    def __init__(self, root, config=None, layout_path="valor_overlay_layout.json"):
        self.root = root
        self.config = config
        raw_layout_path = str(layout_path or "valor_overlay_layout.json")
        try:
            if config is not None and not os.path.isabs(raw_layout_path):
                runtime_path = getattr(config, "runtime_path", None)
                if callable(runtime_path):
                    raw_layout_path = runtime_path(raw_layout_path)
        except Exception:
            pass
        self.layout_path = raw_layout_path

        self.enabled = bool(getattr(config, "OVERLAY_ENABLED", True)) if config is not None else True
        self.opacity = float(getattr(config, "OVERLAY_OPACITY", 0.92)) if config is not None else 0.92
        self.auto_hide_sec = float(getattr(config, "OVERLAY_RADIO_AUTO_HIDE_SEC", 10.0)) if config is not None else 10.0
        self._overlay_edit_mode = False

        self._layout = self._load_layout()
        self._layout.setdefault("version", 22)
        self._layout.setdefault("assets", {})

        self.delta_target_var = tk.StringVar(value=str(self._layout.get("delta_target_mode", "session_best") or "session_best"))
        if self.delta_target_var.get() not in _DELTA_LABELS:
            self.delta_target_var.set("session_best")
        try:
            self.delta_target_var.trace_add("write", lambda *_: self._on_delta_target_changed())
        except Exception:
            pass

        # Race Board / Battle Board modes inspired by the Claude mockup.
        # Persisted in the overlay layout so drivers can keep their preferred view.
        self.standings_mode_var = tk.StringVar(value=str(self._layout.get("standings_mode", "overall") or "overall"))
        if self.standings_mode_var.get() not in _STANDINGS_LABELS:
            self.standings_mode_var.set("overall")
        self.relative_mode_var = tk.StringVar(value=str(self._layout.get("relative_mode", "battle") or "battle"))
        if self.relative_mode_var.get() not in _RELATIVE_LABELS:
            self.relative_mode_var.set("battle")
        try:
            self.standings_mode_var.trace_add("write", lambda *_: self._on_standings_mode_changed())
            self.relative_mode_var.trace_add("write", lambda *_: self._on_relative_mode_changed())
        except Exception:
            pass

        self.last_text = "Valor overlay armed."
        self.last_category = "system"
        self.last_priority = "system"
        self.last_updated_at = 0.0
        self.last_visible_at = 0.0
        # O8 radio ticker state. The radio card stays fixed-size and the text
        # scrolls inside one clipped line while speech is actively playing.
        self.radio_playback_state = "idle"     # idle | queued | speaking
        self.radio_speech_started_at = 0.0
        self.radio_duration_sec = 0.0
        # Long calls must remain visible until the ticker has physically
        # scrolled the whole sentence. This guard is extended per call and the
        # draw pass may extend it again from measured text width.
        self.radio_visible_until = 0.0
        # Block 2D: radio/spotter calls can originate from Valor's passive
        # telemetry thread. Never force a Tk show/draw directly from that path;
        # mark the radio card dirty and let the normal Tk overlay tick render it.
        self._radio_show_pending = False
        # Packet clears can originate from main's passive telemetry thread. The
        # overlay tick is the only place that should draw Tk/Toplevel canvases.
        self._packets_dirty = False
        self._overlay_draw_error_times = {}
        self.status = {}

        self.delta_packet = {
            "enabled": True,
            "mode": "waiting",
            "delta_seconds": None,
            "current_lap_seconds": None,
            "last_lap_seconds": None,
            "best_lap_seconds": None,
            "session_best_lap_seconds": None,
            "personal_best_lap_seconds": None,
            "baseline_lap_seconds": None,
            "predicted_lap_seconds": None,
            "lap_dist_pct": 0.0,
            "lap": None,
            "target_turn": "--",
        }
        self.delta_updated_at = 0.0
        self.map_packet = {
            "enabled": True,
            "track_name": "Track map",
            "track_key": "unknown",
            "combo_key": "unknown",
            "lap_dist_pct": 0.0,
            "lap": None,
            "target_turn": "--",
            "current_turn": "--",
            "turns": [],
            "geometry": [],
            "cars": [],
        }
        self.map_updated_at = 0.0
        self.coach_packet = {
            "enabled": True,
            "phase": "cruise",
            "lap_dist_pct": 0.0,
            "speed_mph": 0.0,
            "brake_pct": 0.0,
            "throttle_pct": 0.0,
            "gear": 0,
            "next_turn": "--",
            "next_turn_num": "--",
            "brake_start_pct": None,
            "apex_pct": None,
            "exit_pct": None,
            "release_pct": None,
            "arm_pct": None,
            "target_brake_pct": 0.0,
            "target_throttle_pct": 0.0,
            "target_gear": None,
            "time_to_brake_sec": None,
            "distance_to_brake_m": None,
            "distance_to_exit_m": None,
            "track_length_m": None,
        }
        self.coach_updated_at = 0.0
        self.radar_packet = {
            "enabled": True,
            "mode": "cruise",
            "lap_dist_pct": 0.0,
            "lap": None,
            "position": None,
            "class_position": None,
            "rivals": [],
            "corner_mode": None,
            "summary": "No nearby threat",
        }
        self.radar_updated_at = 0.0
        self.aura_packet = {
            "enabled": True,
            "mode": "waiting",
            "summary": "Aura waiting for race data",
            "action": "build",
            "cars": [],
            "side_state": {"left": False, "right": False, "label": "CLEAR", "callout": "SPACE CLEAR"},
            "controls": {
                "phase": "cruise",
                "brake_pct": 0.0,
                "throttle_pct": 0.0,
                "target_brake_pct": 0.0,
                "target_throttle_pct": 100.0,
            },
        }
        self.aura_updated_at = 0.0
        self.steer_packet = {
            "enabled": True,
            "mode": "waiting",
            "summary": "Steering trace waiting for race data",
            "controls": {},
        }
        self.steer_updated_at = 0.0
        self.field_packet = {
            "enabled": True,
            "mode": "waiting",
            "track_name": "the track",
            "session_type": "--",
            "lap": None,
            "field_count": 0,
            "sof": None,
            "player_position": None,
            "player_class_position": None,
            "purple_time": None,
            "purple_car_idx": None,
            "standings": [],
            "relative": [],
            "summary": "Waiting for field data",
        }
        self.field_updated_at = 0.0
        self.tow_packet = {
            "enabled": True,
            "active": False,
            "lead_name": "Lead",
            "chase_name": "Chase",
            "current_gap_seconds": None,
            "zone": "idle",
            "current_run_points": 0,
            "best_run_points": 0,
            "last_reset_reason": "Tow Control idle.",
        }
        self.tow_updated_at = 0.0
        self._started = False
        self._tick_job = None
        self._overlay_interacting = False
        self._overlay_interaction_until = 0.0
        self._main_ui_overlay_pause_until = 0.0
        self._main_ui_paused_ticks = 0
        # O12: draw the fast HUD asset at racing cadence without forcing every
        # overlay panel to redraw at the same rate.
        self._last_draw_delta = 0.0
        self._last_draw_map = 0.0
        self._last_draw_radio = 0.0
        self._last_draw_tow = 0.0
        self._last_draw_radar = 0.0
        self._last_draw_aura = 0.0
        self._last_draw_steer = 0.0
        self._last_draw_battle = 0.0
        self._last_draw_standings = 0.0
        self._last_draw_relative = 0.0
        # O30 static track-map renderer state. The expensive circuit/turn layer
        # is rebuilt only when the map size, combo, geometry, or target changes.
        self._map_static_signature = None
        self._map_cached_points = []
        self._map_cached_bounds = None
        self._map_cached_scale = 1.0
        self._map_cached_small_font = None

        self.delta_asset = _OverlayAsset(
            self,
            "delta",
            "Valor Delta Overlay",
            default_geometry={"x": 80, "y": 80, "w": 470, "h": 78},
            min_size=(280, 66),
            draw_callback=self._draw_delta_asset,
            controls_callback=self._build_delta_controls,
        )
        self.map_asset = _OverlayAsset(
            self,
            "map",
            "Valor Track Map Overlay",
            default_geometry={"x": 655, "y": 80, "w": 300, "h": 210},
            min_size=(150, 110),
            draw_callback=self._draw_map_asset,
        )
        self.coach_asset = _OverlayAsset(
            self,
            "coach",
            "Valor Brake Coach Overlay",
            default_geometry={"x": 520, "y": 330, "w": 460, "h": 178},
            min_size=(300, 120),
            draw_callback=self._draw_coach_asset,
        )
        self.radar_asset = _OverlayAsset(
            self,
            "radar",
            "Valor Threat Radar Overlay",
            default_geometry={"x": 1000, "y": 80, "w": 320, "h": 320},
            min_size=(235, 235),
            draw_callback=self._draw_radar_asset,
        )
        self.aura_asset = _OverlayAsset(
            self,
            "aura",
            "Valor Aura Overlay",
            default_geometry={"x": 1000, "y": 80, "w": 400, "h": 400},
            min_size=(300, 300),
            draw_callback=self._draw_aura_asset,
        )
        self.steer_asset = _OverlayAsset(
            self,
            "steer",
            "Valor Steering Trace Overlay",
            default_geometry={"x": 700, "y": 735, "w": 590, "h": 112},
            min_size=(340, 86),
            draw_callback=self._draw_steer_asset,
        )
        self.battle_asset = _OverlayAsset(
            self,
            "battle",
            "Valor Battle Knowledge Overlay",
            default_geometry={"x": 1000, "y": 420, "w": 380, "h": 138},
            min_size=(300, 104),
            draw_callback=self._draw_battle_asset,
        )
        self.standings_asset = _OverlayAsset(
            self,
            "standings",
            "Valor Race Board Overlay",
            default_geometry={"x": 40, "y": 80, "w": 560, "h": 330},
            min_size=(340, 190),
            draw_callback=self._draw_standings_asset,
            controls_callback=self._build_standings_controls,
        )
        self.relative_asset = _OverlayAsset(
            self,
            "relative",
            "Valor Battle Board Overlay",
            default_geometry={"x": 620, "y": 80, "w": 370, "h": 290},
            min_size=(285, 180),
            draw_callback=self._draw_relative_asset,
            controls_callback=self._build_relative_controls,
        )
        self.radio_asset = _OverlayAsset(
            self,
            "radio",
            "Valor Radio Overlay",
            default_geometry={"x": 80, "y": 226, "w": 430, "h": 132},
            min_size=(300, 96),
            draw_callback=self._draw_radio_asset,
        )
        self.tow_asset = _OverlayAsset(
            self,
            "tow",
            "Valor Tow Control Overlay",
            default_geometry={"x": 80, "y": 370, "w": 360, "h": 150},
            min_size=(260, 106),
            draw_callback=self._draw_tow_asset,
        )
        self._sanitize_layout_assets()

    def _begin_overlay_interaction(self):
        try:
            self._overlay_interacting = True
            self._overlay_interaction_until = time.time() + 0.25
        except Exception:
            pass

    def _poke_overlay_interaction(self):
        try:
            self._overlay_interacting = True
            self._overlay_interaction_until = time.time() + 0.20
        except Exception:
            pass

    def _end_overlay_interaction(self):
        try:
            self._overlay_interacting = False
            self._overlay_interaction_until = time.time() + 0.06
        except Exception:
            pass

    def _is_overlay_interacting(self):
        try:
            return bool(getattr(self, "_overlay_interacting", False)) or time.time() < float(getattr(self, "_overlay_interaction_until", 0.0) or 0.0)
        except Exception:
            return False

    def _is_main_ui_interacting(self):
        """Return True while the main Valor window is being moved/resized/scrolled."""
        try:
            until = float(getattr(self.root, "_valor_main_ui_interacting_until", 0.0) or 0.0)
            return time.time() < until
        except Exception:
            return False

    def set_edit_mode(self, enabled=True):
        """Show or hide visible edit chrome on every overlay asset."""
        try:
            self._overlay_edit_mode = bool(enabled)
            for asset in self._all_assets():
                try:
                    asset.draw()
                except Exception:
                    pass
            return True
        except Exception:
            return False

    def toggle_edit_mode(self):
        try:
            return self.set_edit_mode(not bool(getattr(self, "_overlay_edit_mode", False)))
        except Exception:
            return False

    def _all_assets(self):
        return [
            self.delta_asset, self.map_asset, self.coach_asset, self.radar_asset, self.aura_asset, self.steer_asset,
            self.battle_asset, self.standings_asset, self.relative_asset, self.radio_asset, self.tow_asset,
        ]

    def _asset_by_id(self, asset_id):
        asset_key = str(asset_id or "").strip().lower()
        return (
            self.delta_asset if asset_key in {"delta", "timing"}
            else self.map_asset if asset_key in {"map", "track", "trackmap", "track_map"}
            else self.coach_asset if asset_key in {"coach", "brake", "brakecoach", "brake_coach", "line", "racing_line"}
            else self.radar_asset if asset_key in {"radar", "threat", "threat_radar", "race_radar", "traffic"}
            else self.aura_asset if asset_key in {"aura", "valor_aura", "awareness", "combat_radar"}
            else self.steer_asset if asset_key in {"steer", "steering", "steering_trace", "trace", "wheel", "wheel_trace"}
            else self.battle_asset if asset_key in {"battle", "battlebox", "battle_box", "defend", "racecraft_box"}
            else self.standings_asset if asset_key in {"standings", "leaderboard", "race_board", "raceboard", "field"}
            else self.relative_asset if asset_key in {"relative", "battle_board", "battleboard", "rel"}
            else self.tow_asset if asset_key in {"tow", "tow_control", "towcontrol", "draft", "drafting"}
            else self.radio_asset if asset_key in {"radio", "call", "calls"}
            else None
        )

    def get_launcher_profile(self):
        profile = {}
        try:
            assets = self._layout.setdefault("assets", {})
            for asset in self._all_assets():
                blob = assets.setdefault(asset.asset_id, {})
                profile[asset.asset_id] = {
                    "enabled": bool(blob.get("launcher_enabled", True)),
                    "closed": bool(blob.get("closed", False)),
                }
        except Exception:
            pass
        return profile

    def set_launcher_enabled(self, asset_id, enabled=True):
        asset = self._asset_by_id(asset_id)
        if asset is None:
            return False
        try:
            blob = self._layout.setdefault("assets", {}).setdefault(asset.asset_id, {})
            blob["launcher_enabled"] = bool(enabled)
            self._save_layout()
            return True
        except Exception:
            return False

    def open_launcher_profile(self, force=True):
        """Open only the UI-selected overlay set and keep disabled assets closed."""
        opened = 0
        closed = 0
        try:
            assets = self._layout.setdefault("assets", {})
            for asset in self._all_assets():
                blob = assets.setdefault(asset.asset_id, {})
                enabled = bool(blob.get("launcher_enabled", True))
                if enabled:
                    if asset.show(force=bool(force)):
                        opened += 1
                else:
                    try:
                        asset.close_persistent()
                        closed += 1
                    except Exception:
                        pass
            self._save_layout()
            return {"ok": True, "opened": opened, "closed": closed}
        except Exception as e:
            return {"ok": False, "opened": opened, "closed": closed, "error": str(e)}

    def hide_all_assets(self):
        try:
            self.hide()
            return True
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start(self):
        if not self.enabled or self._started:
            return False
        try:
            self._started = True
            # Fresh-user onboarding: starting the overlay engine should not
            # automatically flood the screen. When enabled, startup respects the
            # launcher profile that the main UI owns; disabled assets remain
            # closed. Existing layouts/profiles still work because missing
            # launcher_enabled values default to True in get/open profile logic.
            if bool(getattr(self.config, "OVERLAY_START_RESPECTS_LAUNCHER_PROFILE", True)):
                try:
                    self.open_launcher_profile(force=False)
                except Exception:
                    self.show()
            else:
                self.show()
            self._schedule_tick()
            return True
        except Exception:
            self._started = False
            return False

    def stop(self):
        self._started = False
        try:
            if self._tick_job is not None:
                self.root.after_cancel(self._tick_job)
        except Exception:
            pass
        self._tick_job = None
        try:
            self.delta_asset.destroy()
            self.map_asset.destroy()
            self.coach_asset.destroy()
            self.radar_asset.destroy()
            self.aura_asset.destroy()
            self.steer_asset.destroy()
            self.battle_asset.destroy()
            self.standings_asset.destroy()
            self.relative_asset.destroy()
            self.radio_asset.destroy()
            self.tow_asset.destroy()
        except Exception:
            pass

    def show(self):
        # Normal show respects assets the driver closed with X.
        try:
            self.delta_asset.show(force=False)
            self.map_asset.show(force=False)
            self.coach_asset.show(force=False)
            self.radar_asset.show(force=False)
            self.aura_asset.show(force=False)
            self.steer_asset.show(force=False)
            self.battle_asset.show(force=False)
            self.standings_asset.show(force=False)
            self.relative_asset.show(force=False)
            self.radio_asset.show(force=False)
            self.tow_asset.show(force=False)
        except Exception:
            pass

    def show_all(self, force=True):
        try:
            self.delta_asset.show(force=bool(force))
            self.map_asset.show(force=bool(force))
            self.coach_asset.show(force=bool(force))
            self.radar_asset.show(force=bool(force))
            self.aura_asset.show(force=bool(force))
            self.steer_asset.show(force=bool(force))
            self.battle_asset.show(force=bool(force))
            self.standings_asset.show(force=bool(force))
            self.relative_asset.show(force=bool(force))
            self.radio_asset.show(force=bool(force))
            self.tow_asset.show(force=bool(force))
            return True
        except Exception:
            return False

    def show_asset(self, asset_id, force=True):
        asset = self._asset_by_id(asset_id)
        if asset is None:
            return False
        try:
            return bool(asset.show(force=bool(force)))
        except Exception:
            return False

    def close_asset(self, asset_id):
        asset = self._asset_by_id(asset_id)
        if asset is None:
            return False
        try:
            asset.close_persistent()
            return True
        except Exception:
            return False

    def hide(self):
        # Temporary hide only. X close is persistent.
        try:
            self.delta_asset.hide()
            self.map_asset.hide()
            self.coach_asset.hide()
            self.radar_asset.hide()
            self.aura_asset.hide()
            self.steer_asset.hide()
            self.battle_asset.hide()
            self.standings_asset.hide()
            self.relative_asset.hide()
            self.radio_asset.hide()
            self.tow_asset.hide()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Public updates
    # ------------------------------------------------------------------
    def _estimate_speech_duration_sec(self, text):
        """Deterministic radio-duration estimate used for the O8 ticker.

        We deliberately do not ask the overlay or a second audio system to inspect
        the audio clip. The overlay only receives one tiny display packet and
        scrolls based on this safe estimate.
        """
        try:
            raw = str(text or "").strip()
            if not raw:
                return 1.5
            words = re.findall(r"[A-Za-z0-9']+", raw)
            word_count = max(1, len(words))
            char_count = max(1, len(raw))
            punctuation_pause = (
                raw.count(",") * 0.14
                + raw.count(";") * 0.18
                + raw.count(":") * 0.16
                + (raw.count(".") + raw.count("!") + raw.count("?")) * 0.24
            )
            # TTS/radio delivery normally lands around 2.3-2.8 words/sec.
            # Use the slower of char and word estimates so long technical calls
            # do not finish scrolling too early.
            estimated = max(word_count / 2.25, char_count / 12.5) + punctuation_pause + 0.75
            return max(1.35, min(90.0, float(estimated)))
        except Exception:
            return 3.0

    def update_radio_call(self, text, priority="info", category="general", speech_started_at=None, speech_duration_sec=None, playback_state="queued"):
        text = self._clean_text(text)
        if not text:
            return
        self.last_text = text
        self.last_category = str(category or "general").lower().strip() or "general"
        self.last_priority = str(priority or self._priority_from_category(self.last_category)).lower().strip()
        if self.last_priority not in _PRIORITY_STYLE:
            self.last_priority = self._priority_from_category(self.last_category)
        now = time.time()
        self.last_updated_at = now
        self.last_visible_at = now

        try:
            state = str(playback_state or "queued").lower().strip()
            if state not in {"idle", "queued", "speaking"}:
                state = "queued"
            self.radio_playback_state = state
            if speech_started_at not in [None, "", 0, 0.0]:
                self.radio_speech_started_at = float(speech_started_at)
                self.radio_playback_state = "speaking"
            elif state == "speaking":
                self.radio_speech_started_at = now
            elif state == "queued":
                self.radio_speech_started_at = 0.0

            duration = None
            if speech_duration_sec not in [None, "", 0, 0.0]:
                duration = float(speech_duration_sec)
            if duration is None or duration <= 0.0:
                duration = self._estimate_speech_duration_sec(text)
            self.radio_duration_sec = max(1.0, min(90.0, float(duration)))
            # Reset this per call. A newer call replaces the old scroll window.
            self.radio_visible_until = now + max(float(self.auto_hide_sec or 0.0), float(self.radio_duration_sec) + 1.25)
        except Exception:
            self.radio_playback_state = "queued"
            self.radio_speech_started_at = 0.0
            self.radio_duration_sec = self._estimate_speech_duration_sec(text)
            self.radio_visible_until = now + max(float(self.auto_hide_sec or 0.0), float(self.radio_duration_sec) + 1.25)

        try:
            # Do not call Tk draw/show synchronously here. update_radio_call is
            # commonly triggered by spotter calls from the passive telemetry
            # thread (car left/right/still there). Forcing a Toplevel/canvas draw
            # from that path can stall or kill the overlay tick exactly when the
            # radar needs to stay alive. The scheduled Tk tick below will show and
            # render this card within one frame.
            self._radio_show_pending = True
        except Exception:
            pass

    def update_delta_packet(self, packet):
        try:
            if not isinstance(packet, dict):
                return
            merged = dict(self.delta_packet or {})
            merged.update(packet)
            self.delta_packet = merged
            self.delta_updated_at = time.time()
        except Exception:
            pass

    def update_map_packet(self, packet):
        try:
            if not isinstance(packet, dict):
                return
            merged = dict(self.map_packet or {})
            merged.update(packet)
            self.map_packet = merged
            self.map_updated_at = time.time()
        except Exception:
            pass

    def update_coach_packet(self, packet):
        try:
            if not isinstance(packet, dict):
                return
            merged = dict(self.coach_packet or {})
            merged.update(packet)
            self.coach_packet = merged
            self.coach_updated_at = time.time()
        except Exception:
            pass

    def update_radar_packet(self, packet):
        try:
            if not isinstance(packet, dict):
                return
            merged = dict(self.radar_packet or {})
            merged.update(packet)
            self.radar_packet = merged
            self.radar_updated_at = time.time()
        except Exception:
            pass

    def update_aura_packet(self, packet):
        """Update Valor Aura: compact target/threat/ETA awareness packet.

        The overlay does not calculate race logic. Main builds this from the
        existing radar, brake coach, field board, and opponent model packets.
        """
        try:
            if not isinstance(packet, dict):
                return
            merged = dict(self.aura_packet or {})
            merged.update(packet)
            self.aura_packet = merged
            self.aura_updated_at = time.time()
        except Exception:
            pass

    def update_steer_packet(self, packet):
        """Update the standalone steering trace overlay packet.

        The steering overlay can run from Aura data alone, but this hook lets
        main.py send a narrower packet later without changing the overlay UI.
        """
        try:
            if not isinstance(packet, dict):
                return
            merged = dict(self.steer_packet or {})
            merged.update(packet)
            if isinstance(packet.get("controls"), dict):
                controls = dict((self.steer_packet or {}).get("controls") or {})
                controls.update(packet.get("controls") or {})
                merged["controls"] = controls
            self.steer_packet = merged
            self.steer_updated_at = time.time()
        except Exception:
            pass

    def update_field_packet(self, packet):
        """Update the Valor Race Board / Battle Board packet.

        The overlay does not read iRacing directly. Main builds this packet from
        the same telemetry snapshot/racecraft arrays used by radar.
        """
        try:
            if not isinstance(packet, dict):
                return
            merged = dict(self.field_packet or {})
            merged.update(packet)
            self.field_packet = merged
            self.field_updated_at = time.time()
        except Exception:
            pass

    def update_tow_packet(self, packet):
        """Update the Tow Control overlay packet.

        The overlay does not read iRacing directly. Main/Team Hub builds this
        packet from selected roster pair and already-known live field gaps.
        """
        try:
            if not isinstance(packet, dict):
                return
            merged = dict(self.tow_packet or {})
            merged.update(packet)
            self.tow_packet = merged
            self.tow_updated_at = time.time()
            if merged.get("active"):
                try:
                    self.tow_asset.show(force=True)
                except Exception:
                    pass
        except Exception:
            pass

    def clear_live_packets(self, *, hard_map=False, reason="transition"):
        """Clear live/session packets without changing overlay layout.

        Main calls this when iRacing is unavailable or a new event is loading.
        It prevents the overlay from carrying an old track map, stale radar, or
        old brake-coach state across SDK disconnect/reconnect boundaries.
        """
        try:
            now = time.time()
            self.delta_packet = {
                "enabled": True,
                "mode": "waiting",
                "delta_seconds": None,
                "current_lap_seconds": None,
                "last_lap_seconds": None,
                "best_lap_seconds": None,
                "session_best_lap_seconds": None,
                "personal_best_lap_seconds": None,
                "baseline_lap_seconds": None,
                "predicted_lap_seconds": None,
                "lap_dist_pct": 0.0,
                "lap": None,
                "target_turn": "--",
                "summary": "Waiting for iRacing",
            }
            self.coach_packet = {
                "enabled": True,
                "phase": "waiting",
                "lap_dist_pct": 0.0,
                "speed_mph": 0.0,
                "brake_pct": 0.0,
                "throttle_pct": 0.0,
                "gear": 0,
                "next_turn": "--",
                "next_turn_num": "--",
                "brake_start_pct": None,
                "apex_pct": None,
                "exit_pct": None,
                "release_pct": None,
                "arm_pct": None,
                "target_brake_pct": 0.0,
                "target_throttle_pct": 0.0,
                "target_gear": None,
                "time_to_brake_sec": None,
                "distance_to_brake_m": None,
                "distance_to_exit_m": None,
                "track_length_m": None,
                "summary": "Waiting for iRacing",
            }
            self.radar_packet = {
                "enabled": True,
                "mode": "waiting",
                "lap_dist_pct": 0.0,
                "lap": None,
                "position": None,
                "class_position": None,
                "rivals": [],
                "corner_mode": None,
                "summary": "Waiting for iRacing",
            }
            self.aura_packet = {
                "enabled": True,
                "mode": "waiting",
                "summary": "Waiting for iRacing",
                "action": "wait",
                "cars": [],
                "side_state": {"left": False, "right": False, "label": "CLEAR", "callout": "SPACE CLEAR"},
                "controls": {"phase": "waiting", "brake_pct": 0.0, "throttle_pct": 0.0, "target_brake_pct": 0.0, "target_throttle_pct": 100.0},
            }
            self.steer_packet = {
                "enabled": True,
                "mode": "waiting",
                "summary": "Waiting for iRacing",
                "controls": {"phase": "waiting", "brake_pct": 0.0, "throttle_pct": 0.0, "target_brake_pct": 0.0, "target_throttle_pct": 100.0},
            }
            self.field_packet = {
                "enabled": True,
                "mode": "waiting",
                "track_name": "--",
                "session_type": "--",
                "lap": None,
                "field_count": 0,
                "sof": None,
                "player_position": None,
                "player_class_position": None,
                "purple_time": None,
                "purple_car_idx": None,
                "standings": [],
                "relative": [],
                "summary": "Waiting for iRacing",
            }
            if hard_map:
                self.map_packet = {
                    "enabled": True,
                    "track_name": "Waiting for iRacing",
                    "track_key": "unknown",
                    "combo_key": "unknown",
                    "lap_dist_pct": 0.0,
                    "lap": None,
                    "target_turn": "--",
                    "current_turn": "--",
                    "turns": [],
                    "geometry": [],
                    "cars": [],
                    "summary": str(reason or "Waiting for iRacing"),
                }
                self._map_static_signature = None
                self._map_cached_points = []
                self._map_cached_bounds = None
                self._map_cached_scale = 1.0
                self._map_cached_small_font = None
            else:
                merged = dict(self.map_packet or {})
                merged.update({
                    "lap_dist_pct": 0.0,
                    "lap": None,
                    "target_turn": "--",
                    "current_turn": "--",
                    "cars": [],
                })
                self.map_packet = merged
            self.delta_updated_at = now
            self.map_updated_at = now
            self.coach_updated_at = now
            self.radar_updated_at = now
            self.aura_updated_at = now
            self.field_updated_at = now
            # Do not draw here. clear_live_packets may be called while main.py is
            # inside the passive telemetry thread during cold-start/no-sim wait.
            # The scheduled overlay tick will render the cleared packets on the
            # Tk thread, matching the existing safe radio-call pattern.
            self._packets_dirty = True
        except Exception:
            pass

    def update_status(self, **kwargs):
        try:
            self.status.update({str(k): v for k, v in kwargs.items()})
            self.delta_asset.draw()
            self.map_asset.draw()
            self.coach_asset.draw()
            self.radar_asset.draw()
            self.aura_asset.draw()
            self.battle_asset.draw()
            self.standings_asset.draw()
            self.relative_asset.draw()
            self.radio_asset.draw()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Layout / controls
    # ------------------------------------------------------------------
    def _overlay_virtual_bounds(self):
        """Return the current virtual desktop bounds in Tk coordinates."""
        try:
            self.root.update_idletasks()
        except Exception:
            pass
        try:
            x = int(self.root.winfo_vrootx())
            y = int(self.root.winfo_vrooty())
            w = int(self.root.winfo_vrootwidth())
            h = int(self.root.winfo_vrootheight())
            if w > 300 and h > 200:
                return x, y, w, h
        except Exception:
            pass
        try:
            return 0, 0, int(self.root.winfo_screenwidth()), int(self.root.winfo_screenheight())
        except Exception:
            return 0, 0, 1920, 1080

    def _overlay_monitor_signature(self):
        try:
            vx, vy, vw, vh = self._overlay_virtual_bounds()
            scaling = None
            try:
                scaling = round(float(self.root.tk.call("tk", "scaling")), 3)
            except Exception:
                scaling = None
            return {
                "vroot": [int(vx), int(vy), int(vw), int(vh)],
                "screen": [int(self.root.winfo_screenwidth()), int(self.root.winfo_screenheight())],
                "tk_scaling": scaling,
            }
        except Exception:
            return {}

    def _asset_max_size(self, asset_id, min_w=100, min_h=80):
        try:
            _vx, _vy, vw, vh = self._overlay_virtual_bounds()
        except Exception:
            vw, vh = 1920, 1080
        try:
            frac = float(getattr(self.config, "OVERLAY_MAX_SCREEN_FRACTION", 0.92) or 0.92)
        except Exception:
            frac = 0.92
        frac = max(0.45, min(0.98, frac))
        base_w = max(int(min_w), int(vw * frac))
        base_h = max(int(min_h), int(vh * frac))
        caps = {
            "delta": (900, 240),
            "map": (900, 720),
            "coach": (960, 420),
            "radar": (820, 820),
            "battle": (820, 260),
            "standings": (1100, 860),
            "relative": (900, 760),
            "radio": (780, 260),
        }
        cw, ch = caps.get(str(asset_id), (1000, 800))
        return max(int(min_w), min(base_w, int(cw))), max(int(min_h), min(base_h, int(ch)))

    def _clamp_overlay_geometry(self, asset_id, x, y, w, h, *, min_w=100, min_h=80, default_geometry=None):
        if not bool(getattr(self.config, "OVERLAY_GEOMETRY_SAFETY_ENABLED", True)):
            return int(x), int(y), int(w), int(h)
        try:
            x, y, w, h = int(x), int(y), int(w), int(h)
        except Exception:
            dg = dict(default_geometry or {})
            x, y, w, h = int(dg.get("x", 80)), int(dg.get("y", 80)), int(dg.get("w", min_w)), int(dg.get("h", min_h))
        vx, vy, vw, vh = self._overlay_virtual_bounds()
        margin = int(getattr(self.config, "OVERLAY_GEOMETRY_MARGIN_PX", 24) or 24)
        max_w, max_h = self._asset_max_size(asset_id, min_w=min_w, min_h=min_h)
        w = max(int(min_w), min(int(w), int(max_w)))
        h = max(int(min_h), min(int(h), int(max_h)))
        # If a stale layout is completely off the current virtual desktop, reset
        # this asset near its default instead of preserving a poisoned position.
        offscreen = (x + w < vx + margin) or (y + h < vy + margin) or (x > vx + vw - margin) or (y > vy + vh - margin)
        if offscreen and isinstance(default_geometry, dict):
            x = int(default_geometry.get("x", vx + margin))
            y = int(default_geometry.get("y", vy + margin))
        min_x = vx + margin
        min_y = vy + margin
        max_x = vx + max(margin, vw - w - margin)
        max_y = vy + max(margin, vh - h - margin)
        if max_x < min_x:
            max_x = min_x
        if max_y < min_y:
            max_y = min_y
        x = max(min_x, min(int(x), int(max_x)))
        y = max(min_y, min(int(y), int(max_y)))
        return int(x), int(y), int(w), int(h)

    def _sanitize_layout_assets(self):
        try:
            assets = self._layout.setdefault("assets", {})
            for asset in self._all_assets():
                if asset is None:
                    continue
                current = assets.get(asset.asset_id) or dict(asset.default_geometry)
                x = current.get("x", asset.default_geometry.get("x", 80))
                y = current.get("y", asset.default_geometry.get("y", 80))
                w = current.get("w", asset.default_geometry.get("w", asset.min_w))
                h = current.get("h", asset.default_geometry.get("h", asset.min_h))
                nx, ny, nw, nh = self._clamp_overlay_geometry(
                    asset.asset_id, x, y, w, h,
                    min_w=asset.min_w,
                    min_h=asset.min_h,
                    default_geometry=asset.default_geometry,
                )
                assets.setdefault(asset.asset_id, {})
                assets[asset.asset_id].update({"x": nx, "y": ny, "w": nw, "h": nh})
                if "launcher_enabled" not in assets[asset.asset_id]:
                    assets[asset.asset_id]["launcher_enabled"] = bool(current.get("launcher_enabled", True)) if isinstance(current, dict) else True
            if bool(getattr(self.config, "OVERLAY_LAYOUT_MONITOR_SIGNATURE_ENABLED", True)):
                self._layout["monitor_signature"] = self._overlay_monitor_signature()
            self._save_layout()
        except Exception:
            pass

    def _asset_layout(self, asset_id, default_geometry):
        try:
            assets = self._layout.setdefault("assets", {})
            current = assets.setdefault(str(asset_id), dict(default_geometry))
            merged = dict(default_geometry or {})
            merged.update(current if isinstance(current, dict) else {})
            try:
                min_w = int((default_geometry or {}).get("min_w", 80))
                min_h = int((default_geometry or {}).get("min_h", 60))
                x, y, w, h = self._clamp_overlay_geometry(
                    str(asset_id),
                    merged.get("x", 80), merged.get("y", 80),
                    merged.get("w", min_w), merged.get("h", min_h),
                    min_w=min_w, min_h=min_h,
                    default_geometry=default_geometry,
                )
                merged.update({"x": x, "y": y, "w": w, "h": h})
                assets[str(asset_id)].update({"x": x, "y": y, "w": w, "h": h})
            except Exception:
                pass
            return merged
        except Exception:
            return dict(default_geometry or {})

    def _on_delta_target_changed(self):
        try:
            mode = str(self.delta_target_var.get() or "session_best")
            if mode not in _DELTA_LABELS:
                mode = "session_best"
                self.delta_target_var.set(mode)
            self._layout["delta_target_mode"] = mode
            self._save_layout()
            self.delta_asset.draw()
        except Exception:
            pass

    def _build_delta_controls(self, asset):
        try:
            menu = tk.OptionMenu(asset.window, self.delta_target_var, *[k for k, _label in _DELTA_TARGETS])
            menu.configure(
                bg="#07111b",
                fg=_C["text"],
                activebackground="#0b1d2b",
                activeforeground=_C["accent"],
                highlightthickness=1,
                highlightbackground=_C["hair"],
                bd=0,
                font=("Consolas", 8, "bold"),
                relief="flat",
            )
            try:
                menu["menu"].configure(bg="#07111b", fg=_C["text"], activebackground="#0b1d2b", activeforeground=_C["accent"], font=("Consolas", 8))
                # Replace visible menu labels by rewriting the entries with friendlier labels.
                menu["menu"].delete(0, "end")
                for key, label in _DELTA_TARGETS:
                    menu["menu"].add_command(label=label, command=lambda v=key: self.delta_target_var.set(v))
            except Exception:
                pass
            return [{
                "widget": menu,
                "place": lambda w, h: {
                    "x": max(74, min(int(w * 0.30), max(74, int(w) - 190))),
                    "y": 7,
                    "width": 132 if w >= 420 else max(104, int(w * 0.34)),
                    "height": 22,
                }
            }]
        except Exception:
            return []

    def _on_standings_mode_changed(self):
        try:
            mode = str(self.standings_mode_var.get() or "overall")
            if mode not in _STANDINGS_LABELS:
                mode = "overall"
                self.standings_mode_var.set(mode)
            self._layout["standings_mode"] = mode
            self._save_layout()
            self.standings_asset.draw()
        except Exception:
            pass

    def _on_relative_mode_changed(self):
        try:
            mode = str(self.relative_mode_var.get() or "battle")
            if mode not in _RELATIVE_LABELS:
                mode = "battle"
                self.relative_mode_var.set(mode)
            self._layout["relative_mode"] = mode
            self._save_layout()
            self.relative_asset.draw()
        except Exception:
            pass

    def _build_field_mode_menu(self, asset, variable, modes, accent):
        """Reliable compact mode control for Race/Battle boards.

        Tk OptionMenu can be finicky on borderless topmost overlay windows. These
        boards only have three modes, so a wide one-click cycle button is faster
        and more reliable in a sim rig.
        """
        try:
            mode_keys = [k for k, _label in modes]
            labels = dict(modes)
            label_var = tk.StringVar(value=labels.get(str(variable.get() or mode_keys[0]), str(variable.get() or mode_keys[0]).upper()))

            def sync_label(*_):
                try:
                    cur = str(variable.get() or mode_keys[0])
                    label_var.set(labels.get(cur, cur.upper()))
                except Exception:
                    pass

            def cycle_mode():
                try:
                    cur = str(variable.get() or mode_keys[0])
                    idx = mode_keys.index(cur) if cur in mode_keys else 0
                    variable.set(mode_keys[(idx + 1) % len(mode_keys)])
                    sync_label()
                except Exception:
                    pass

            try:
                variable.trace_add("write", sync_label)
            except Exception:
                pass

            btn = tk.Button(
                asset.window,
                textvariable=label_var,
                command=cycle_mode,
                bg="#07111b",
                fg=accent,
                activebackground="#0b1d2b",
                activeforeground=_C["text"],
                highlightthickness=1,
                highlightbackground=accent,
                bd=0,
                font=("Consolas", 8, "bold"),
                relief="flat",
                cursor="hand2",
                takefocus=0,
            )
            return btn
        except Exception:
            return None

    def _build_standings_controls(self, asset):
        menu = self._build_field_mode_menu(asset, self.standings_mode_var, _STANDINGS_MODES, _C["accent"])
        if menu is None:
            return []
        return [{
            "widget": menu,
            "place": lambda w, h: {
                "x": max(10, int(w) - 112),
                "y": max(8, int(h) - 30),
                "width": 94,
                "height": 20,
            }
        }]

    def _build_relative_controls(self, asset):
        menu = self._build_field_mode_menu(asset, self.relative_mode_var, _RELATIVE_MODES, _C["amber"])
        if menu is None:
            return []
        return [{
            "widget": menu,
            "place": lambda w, h: {
                "x": max(10, int(w) - 112),
                "y": max(8, int(h) - 30),
                "width": 94,
                "height": 20,
            }
        }]

    # ------------------------------------------------------------------
    # Drawing primitives
    # ------------------------------------------------------------------
    def _draw_shell(self, c, w, h, accent=None, title="VALOR"):
        accent = accent or _C["accent"]
        c.create_rectangle(0, 0, w, h, fill=_C["bg"], outline="")
        c.create_rectangle(6, 6, w - 6, h - 6, fill="#000000", outline="", stipple="gray25")
        c.create_polygon(
            0, 0, w - 16, 0, w, 16, w, h, 16, h, 0, h - 16,
            fill=_C["card"], outline=_C["hair"], width=1,
        )
        c.create_line(16, 0, w - 18, 0, fill=accent, width=1)
        c.create_line(0, 0, 14, 0, fill=accent, width=1)
        c.create_line(0, 0, 0, 14, fill=accent, width=1)
        c.create_line(w, h, w - 14, h, fill=accent, width=1)
        c.create_line(w, h, w, h - 14, fill=accent, width=1)
        if title:
            c.create_text(14, 16, text=title, anchor="w", fill=accent, font=("Segoe UI", 9, "bold"))


    def _delta_ready_detail(self, mode, *, ref_available=False, trace_ready=False, delta_ready=False, ref_label="", trace_label="", lap_no=None, lap_pct=0.0):
        """Driver-facing readiness copy for each true-delta reference mode.

        The math can be correct while still feeling confusing to a tester.  This
        helper makes the overlay explicit about what is ready now, what needs a
        completed lap, and what is missing entirely.
        """
        mode = str(mode or "session_best")
        label = _DELTA_LABELS.get(mode, mode.replace("_", " ").upper())
        source = str(trace_label or "").strip()
        if delta_ready:
            suffix = f" · {source.upper()}" if source else ""
            return "READY", f"{label} delta is live{suffix}", _C["green"]
        if not ref_available:
            if mode == "last_lap":
                return "WAITING", "LAST LAP needs one completed timed lap", _C["amber"]
            if mode == "session_best":
                return "WAITING", "SESSION BEST starts after your first valid timed lap", _C["amber"]
            if mode == "personal_best":
                return "NO PB", "PERSONAL BEST needs a saved PB trace or a session-best fallback", _C["amber"]
            if mode == "valor_baseline":
                return "MISSING", "VALOR BASELINE needs a loaded baseline for this combo", _C["red"]
            return "WAITING", f"{label} reference is not available yet", _C["amber"]
        if not trace_ready:
            if mode == "last_lap":
                return "BUILDING", "LAST LAP time exists; building lap-distance trace", _C["amber"]
            if mode == "session_best":
                return "BUILDING", "SESSION BEST time exists; building lap-distance trace", _C["amber"]
            if mode == "personal_best":
                return "BUILDING", "PB time exists; waiting for a usable PB trace", _C["amber"]
            if mode == "valor_baseline":
                return "BUILDING", "Baseline loaded; building true baseline trace", _C["amber"]
            return "BUILDING", f"{label} reference exists; building trace", _C["amber"]
        if lap_no in [None, "", "--"] or float(lap_pct or 0.0) < 0.0005:
            return "ARMED", f"{label} trace ready; delta starts once the lap begins", _C["green"]
        return "ARMED", f"{label} trace ready; waiting for live lap timing", _C["green"]

    def _draw_delta_asset(self, asset, c, w, h):
        pkt = dict(self.delta_packet or {})
        mode = str(self.delta_target_var.get() or "session_best")
        label = _DELTA_LABELS.get(mode, "SESSION BEST")

        current = self._safe_float(pkt.get("current_lap_seconds"), None)
        last_lap = self._safe_float(pkt.get("last_lap_seconds"), None)
        session_best = self._safe_float(pkt.get("session_best_lap_seconds", pkt.get("best_lap_seconds")), None)
        personal_best = self._safe_float(pkt.get("personal_best_lap_seconds"), None)
        baseline = self._safe_float(pkt.get("baseline_lap_seconds"), None)
        lap_pct = self._safe_float(pkt.get("lap_dist_pct"), 0.0) or 0.0
        lap_no = pkt.get("lap")

        ref_seconds, ref_label, ref_available = self._select_delta_reference(mode, session_best, last_lap, baseline, personal_best)
        live_map = pkt.get("live_delta_seconds_by_mode") if isinstance(pkt.get("live_delta_seconds_by_mode"), dict) else {}
        ref_elapsed_map = pkt.get("reference_elapsed_seconds_by_mode") if isinstance(pkt.get("reference_elapsed_seconds_by_mode"), dict) else {}
        trace_ready_map = pkt.get("reference_trace_ready_by_mode") if isinstance(pkt.get("reference_trace_ready_by_mode"), dict) else {}
        trace_label_map = pkt.get("reference_trace_label_by_mode") if isinstance(pkt.get("reference_trace_label_by_mode"), dict) else {}
        delta = self._safe_float(live_map.get(mode), None)
        ref_elapsed = self._safe_float(ref_elapsed_map.get(mode), None)
        trace_ready = bool(trace_ready_map.get(mode, False))
        trace_label = str(trace_label_map.get(mode, "") or "")
        ready_state, ready_detail, ready_color = self._delta_ready_detail(
            mode,
            ref_available=bool(ref_available),
            trace_ready=bool(trace_ready),
            delta_ready=delta is not None,
            ref_label=ref_label,
            trace_label=trace_label,
            lap_no=lap_no,
            lap_pct=lap_pct,
        )

        if delta is None:
            accent = ready_color if ready_state in {"ARMED", "READY"} else _C["muted"]
            delta_text = "--"
            state_text = ready_state
        else:
            accent = _C["green"] if float(delta) < 0 else _C["red"]
            delta_text = f"{float(delta):+0.3f}"
            state_text = "GAIN" if float(delta) < 0 else "LOSS"

        # Petite delta: one compact shell, one thin truth rail, no bulky block.
        self._draw_shell(c, w, h, accent=accent, title="")
        compact = bool(w < 380 or h < 76)
        scale = max(0.86, min(1.14, min(w / 470.0, h / 78.0)))
        tiny = ("Consolas", max(7, int(8 * scale)))
        tiny_b = ("Consolas", max(7, int(8 * scale)), "bold")
        value_font = ("Consolas", max(15, int(22 * scale)), "bold")
        head_font = ("Segoe UI", max(8, int(10 * scale)), "bold")

        c.create_oval(12, 12, 18, 18, fill=accent, outline="")
        c.create_text(25, 15, text="DELTA", anchor="w", fill=accent, font=head_font)
        if w >= 390:
            c.create_text(w - 14, 15, text=f"LAP {lap_no if lap_no not in [None, ''] else '--'}", anchor="e", fill=_C["muted"], font=tiny_b)
        c.create_text(w - 16, 39 if not compact else 37, text=delta_text, anchor="e", fill=accent, font=value_font)

        rail_x = 14
        rail_y = 45 if not compact else 43
        rail_w = max(110, w - 92)
        rail_h = max(7, min(12, h - rail_y - 14))
        center = rail_x + rail_w / 2.0
        c.create_rectangle(rail_x, rail_y, rail_x + rail_w, rail_y + rail_h, fill="#050b12", outline=_C["hair"])
        c.create_line(center, rail_y - 3, center, rail_y + rail_h + 3, fill=_C["hair_bright"], width=1)
        for tick in (-1.0, -0.5, 0.5, 1.0):
            tx = center + tick * (rail_w / 2.0)
            c.create_line(tx, rail_y, tx, rail_y + rail_h, fill=_C["hair"], width=1)
        if delta is not None:
            clamped = max(-1.0, min(1.0, float(delta)))
            end_x = center + clamped * (rail_w / 2.0)
            c.create_rectangle(min(center, end_x), rail_y + 1, max(center, end_x), rail_y + rail_h - 1, fill=accent, outline="")
            c.create_line(end_x, rail_y - 4, end_x, rail_y + rail_h + 4, fill=accent, width=2)

        # Status line is concise so the overlay can live where a normal delta bar lives.
        left_status = f"VS {label} · {state_text}"
        c.create_text(14, h - 10, text=left_status[:34], anchor="w", fill=_C["muted"], font=tiny)
        if ref_elapsed is not None and w >= 410:
            c.create_text(w - 18, h - 10, text=f"REF {self._fmt_lap(ref_elapsed)} @ {int(lap_pct * 100)}%", anchor="e", fill=_C["muted"], font=tiny)
        elif ready_detail and h >= 76 and w >= 430:
            c.create_text(w - 18, h - 10, text=str(ready_detail)[:38], anchor="e", fill=ready_color, font=tiny)

        # Tiny lap progress underline.
        pct_w = max(0.0, min(1.0, lap_pct)) * (w - 28)
        c.create_rectangle(14, h - 4, w - 14, h - 3, fill="#07101a", outline="")
        c.create_rectangle(14, h - 4, 14 + pct_w, h - 3, fill=_C["accent"], outline="")

    def _select_delta_reference(self, mode, session_best, last_lap, baseline, personal_best):
        mode = str(mode or "session_best")
        if mode == "last_lap":
            return last_lap, f"LAST {self._fmt_lap(last_lap)}", last_lap is not None and last_lap > 1.0
        if mode == "valor_baseline":
            return baseline, f"BASE {self._fmt_lap(baseline)}", baseline is not None and baseline > 1.0
        if mode == "personal_best":
            return personal_best, f"PB {self._fmt_lap(personal_best)}", personal_best is not None and personal_best > 1.0
        return session_best, f"BEST {self._fmt_lap(session_best)}", session_best is not None and session_best > 1.0

    def _draw_map_asset(self, asset, c, w, h):
        """Draw the track map using a static layer plus fast marker movement.

        O35 map redesign:
        - Track remains static/cheap after first draw.
        - Start/finish stripe is visible at lap_dist_pct 0.
        - Turn numbers sit at turn entry/brake-start, not apex.
        - Traffic dots use class/position truth where available.
        - Player is always red; overall leader is purple; same class is white;
          different classes get stable per-class colors.
        """
        pkt = dict(self.map_packet or {})
        track_name = str(pkt.get("track_name") or "TRACK MAP")
        lap_pct = self._safe_pct(pkt.get("lap_dist_pct"), 0.0) or 0.0
        target_turn = str(pkt.get("target_turn") or "--")
        target_fix = str(pkt.get("target_fix") or "").strip()
        current_turn = str(pkt.get("current_turn") or "--")
        turns = [t for t in (pkt.get("turns") or []) if isinstance(t, dict)]
        geometry = [g for g in (pkt.get("geometry") or []) if isinstance(g, dict)]
        cars = [car for car in (pkt.get("cars") or []) if isinstance(car, dict)]

        scale = max(0.60, min(1.40, min(w / 300.0, h / 210.0)))
        head_font = ("Segoe UI", max(7, int(8 * scale)), "bold")
        small_font = ("Consolas", max(6, int(7 * scale)))
        label_font = ("Consolas", max(6, int(7 * scale)), "bold")

        x0, y0 = 1, 1
        x1, y1 = w - 1, h - 1
        if x1 <= x0 + 20 or y1 <= y0 + 20:
            return

        static_sig = self._build_map_static_signature(pkt, w, h, turns, geometry, target_turn, target_fix)
        cached_points = list(getattr(self, "_map_cached_points", []) or [])
        must_rebuild = bool(static_sig != getattr(self, "_map_static_signature", None) or len(cached_points) < 3)

        if must_rebuild:
            try:
                c.delete("all")
            except Exception:
                pass

            try:
                c.create_rectangle(0, 0, w, h, fill=_TRANSPARENT_BG, outline="", tags=("map_static",))
            except Exception:
                c.create_rectangle(0, 0, w, h, fill=_C["bg"], outline="", tags=("map_static",))

            # Tiny MAP chip — provides a visible drag anchor without eating map area.
            chip_h = max(14, int(17 * scale))
            chip_w = max(48, int(58 * scale))
            c.create_rectangle(4, 4, 4 + chip_w, 4 + chip_h, fill="#06101a", outline=_C["accent"], width=1, tags=("map_static",))
            c.create_oval(9, 9, 14, 14, fill=_C["accent"], outline="", tags=("map_static",))
            c.create_text(19, 4 + chip_h / 2, text="MAP", anchor="w", fill=_C["accent"], font=head_font, tags=("map_static",))
            if w >= 260:
                name = (track_name[:20] + "…") if len(track_name) > 21 else track_name
                c.create_text(w - 32, 12, text=name, anchor="e", fill=_C["muted"], font=small_font, tags=("map_static",))

            points = self._map_points_scaled(geometry, turns, x0, y0, x1, y1, pad_override=max(8, int(10 * scale)))
            self._map_cached_points = list(points)
            self._map_cached_bounds = (x0, y0, x1, y1)
            self._map_cached_scale = float(scale)
            self._map_cached_small_font = small_font
            self._map_static_signature = static_sig

            if len(points) < 3:
                c.create_text((x0 + x1) / 2, (y0 + y1) / 2, text="Map building", anchor="center",
                              fill=_C["muted"], font=head_font, tags=("map_static",))
                return

            flat = []
            for _p, px, py in points:
                flat.extend([px, py])
            if len(flat) >= 4:
                flat_closed = flat + [points[0][1], points[0][2]]
                # Track surface: dark gutter glow then a bright tarmac strip.
                c.create_line(*flat_closed, fill="#0a1e30", width=max(14, int(16 * scale)), smooth=True,
                              capstyle="round", joinstyle="round", tags=("map_static",))
                c.create_line(*flat_closed, fill="#dde8f0", width=max(5, int(6 * scale)), smooth=True,
                              capstyle="round", joinstyle="round", tags=("map_static",))
                c.create_line(*flat_closed, fill="#ffffff", width=max(2, int(2.5 * scale)), smooth=True,
                              capstyle="round", joinstyle="round", tags=("map_static",))

            # Start / finish stripe at lap_dist_pct 0. This makes orientation obvious.
            try:
                sf_x, sf_y = self._point_at_pct(points, 0.0)
                ahead_x, ahead_y = self._point_at_pct(points, 0.015)
                behind_x, behind_y = self._point_at_pct(points, 0.985)
                dir_x = ahead_x - behind_x
                dir_y = ahead_y - behind_y
                mag = math.sqrt(dir_x * dir_x + dir_y * dir_y) or 1.0
                dir_x /= mag
                dir_y /= mag
                perp_x = -dir_y
                perp_y = dir_x
                sf_half = max(8, int(10 * scale))
                lx0 = sf_x - perp_x * sf_half
                ly0 = sf_y - perp_y * sf_half
                lx1 = sf_x + perp_x * sf_half
                ly1 = sf_y + perp_y * sf_half
                c.create_line(lx0, ly0, lx1, ly1, fill="#ffffff",
                              width=max(5, int(6 * scale)), capstyle="round", tags=("map_static",))
                c.create_line(lx0, ly0, lx1, ly1, fill="#000000",
                              width=max(3, int(3.5 * scale)), capstyle="round", tags=("map_static",))
                label_offset = max(14, int(16 * scale))
                lbx, lby = self._offset_from_center(sf_x, sf_y, x0, y0, x1, y1, label_offset)
                c.create_text(lbx, lby, text="S/F", anchor="center",
                              fill="#ffffff", font=("Consolas", max(6, int(7 * scale)), "bold"),
                              tags=("map_static",))
            except Exception:
                pass

            # Target turn highlight and optional fix badge.
            if target_turn and target_turn != "--":
                target = self._find_turn_by_name(turns, target_turn)
                if target:
                    seg = self._segment_points(points, self._safe_pct(target.get("start"), None),
                                               self._safe_pct(target.get("end"), None))
                    if len(seg) >= 2:
                        sf = []
                        for _p, px, py in seg:
                            sf.extend([px, py])
                        c.create_line(*sf, fill=_C["green"], width=max(7, int(8 * scale)), smooth=True,
                                      capstyle="round", joinstyle="round", tags=("map_static",))
                        c.create_line(*sf, fill="#dfffee", width=max(2, int(2 * scale)), smooth=True,
                                      capstyle="round", joinstyle="round", tags=("map_static",))
                        if target_fix and w >= 220 and h >= 145:
                            try:
                                mid = seg[len(seg) // 2]
                                mx, my = float(mid[1]), float(mid[2])
                                bx, by = self._offset_from_center(mx, my, x0, y0, x1, y1,
                                                                   max(22, int(28 * scale)))
                                fix_text = target_fix.strip().rstrip(".")
                                if len(fix_text) > 34:
                                    fix_text = fix_text[:31].rstrip() + "…"
                                badge_text = f"FIX · {fix_text}"
                                badge_font = ("Segoe UI", max(7, int(8 * scale)), "bold")
                                text_w = tkfont.Font(font=badge_font).measure(badge_text)
                                bw = min(max(74, int(text_w + 14)), max(88, int(w - 16)))
                                bh = max(16, int(18 * scale))
                                bx = max(7 + bw / 2, min(w - 25 - bw / 2, bx))
                                by = max(26 + bh / 2, min(h - 24 - bh / 2, by))
                                c.create_rectangle(bx - bw / 2, by - bh / 2, bx + bw / 2, by + bh / 2,
                                                   fill="#06101a", outline=_C["green"], width=1,
                                                   tags=("map_static",))
                                c.create_text(bx, by, text=badge_text, anchor="center", fill=_C["green"],
                                              font=badge_font, tags=("map_static",))
                            except Exception:
                                pass

            # Turn number labels at ENTRY. Use brake_start if present, then start pct.
            show_all_labels = w >= 190 and h >= 145
            for turn in turns[:40]:
                entry_pct = self._safe_pct(turn.get("brake_start"), None)
                if entry_pct is None:
                    entry_pct = self._safe_pct(turn.get("start"), None)
                if entry_pct is not None and show_all_labels:
                    px, py = self._point_at_pct(points, entry_pct)
                    cx, cy = self._offset_from_center(px, py, x0, y0, x1, y1,
                                                      max(11, int(13 * scale)))
                    r = max(6, int(7 * scale))
                    is_target = self._turn_name_match(str(turn.get("name") or ""), target_turn)
                    fill = _C["green"] if is_target else "#0a1820"
                    outline = _C["green"] if is_target else "#3a6080"
                    c.create_line(px, py, cx, cy, fill="#2a4060", width=1, tags=("map_static",))
                    c.create_oval(cx - r, cy - r, cx + r, cy + r,
                                  fill=fill, outline=outline, width=1, tags=("map_static",))
                    c.create_text(cx, cy, text=str(turn.get("num") or ""),
                                  anchor="center", fill="#ffffff" if is_target else _C["text"],
                                  font=label_font, tags=("map_static",))

            # O38: no map legend. The car colors are now self-evident in use, and
            # the legend was stealing space / sizing poorly on compact overlays.
        else:
            points = cached_points
            cached_bounds = getattr(self, "_map_cached_bounds", None)
            if isinstance(cached_bounds, (tuple, list)) and len(cached_bounds) == 4:
                x0, y0, x1, y1 = cached_bounds
            small_font = getattr(self, "_map_cached_small_font", None) or small_font
            scale = float(getattr(self, "_map_cached_scale", scale) or scale)

        self._draw_map_dynamic_items(c, w, h, pkt, points, x0, y0, x1, y1, scale, small_font)

    def _build_map_static_signature(self, pkt, w, h, turns, geometry, target_turn, target_fix):
        """Return a compact signature for the expensive static map layer."""
        try:
            parts = [
                int(w), int(h),
                str((pkt or {}).get("track_key") or ""),
                str((pkt or {}).get("combo_key") or ""),
                str((pkt or {}).get("track_name") or ""),
                str(target_turn or ""),
                str(target_fix or ""),
                len(turns or []),
                len(geometry or []),
            ]
            if geometry:
                for row in (geometry[0], geometry[len(geometry) // 2], geometry[-1]):
                    if isinstance(row, dict):
                        parts.extend([
                            round(float(row.get("p", row.get("lap_dist_pct", 0.0)) or 0.0), 5),
                            round(float(row.get("x", 0.0) or 0.0), 4),
                            round(float(row.get("y", 0.0) or 0.0), 4),
                        ])
            if turns:
                sample = []
                for t in turns[:40]:
                    if not isinstance(t, dict):
                        continue
                    sample.append((
                        str(t.get("name") or ""),
                        str(t.get("num") or ""),
                        round(float(t.get("start", 0.0) or 0.0), 5),
                        round(float(t.get("end", 0.0) or 0.0), 5),
                        round(float(t.get("apex", 0.0) or 0.0), 5),
                        round(float(t.get("brake_start", 0.0) or 0.0), 5),
                    ))
                parts.append(tuple(sample))
            return tuple(parts)
        except Exception:
            return (int(w), int(h), time.time())

    @staticmethod
    def _pct_short_delta(current, target):
        try:
            current = float(current) % 1.0
            target = float(target) % 1.0
            delta = target - current
            if delta > 0.5:
                delta -= 1.0
            elif delta < -0.5:
                delta += 1.0
            return delta
        except Exception:
            return 0.0

    def _smooth_map_pct(self, key, target, speed=20.0, snap_delta=0.080):
        """Ease map markers between packet updates so dots travel fluently.

        The overlay still draws true lap-distance positions from main.py; this
        only removes the visual step between 30 Hz packets. Large jumps, session
        changes, and reconnects snap immediately.
        """
        try:
            if target is None:
                return None
            target = float(target) % 1.0
            now = time.time()
            store = getattr(self, "_map_smooth_pcts", None)
            if not isinstance(store, dict):
                store = {}
                self._map_smooth_pcts = store
            row = store.get(str(key))
            if not isinstance(row, dict):
                store[str(key)] = {"pct": target, "t": now}
                return target
            cur = float(row.get("pct", target)) % 1.0
            last_t = float(row.get("t", now) or now)
            dt = max(0.0, min(0.12, now - last_t))
            delta = self._pct_short_delta(cur, target)
            if dt <= 0.0001 or abs(delta) >= float(snap_delta):
                smoothed = target
            else:
                alpha = 1.0 - math.exp(-float(speed) * dt)
                smoothed = (cur + delta * max(0.0, min(1.0, alpha))) % 1.0
            store[str(key)] = {"pct": smoothed, "t": now}
            return smoothed
        except Exception:
            try:
                return float(target) % 1.0
            except Exception:
                return target

    def _draw_map_dynamic_items(self, c, w, h, pkt, points, x0, y0, x1, y1, scale, small_font=None):
        """Update only the fast-changing map layer: traffic, driver marker, and status chips.

        Map-dot truth rules:
        - Player is always red and drawn from live lap_dist_pct.
        - Overall leader is purple when known from field_packet/standings.
        - Same-class traffic is white; lapped same-class traffic is dim grey.
        - Different classes get a stable color per class for the current combo.
        - Position numbers are shown only when Valor has a real position/rank.
        """
        try:
            try:
                c.delete("map_dynamic")
            except Exception:
                pass
            if not points:
                return
            pkt = dict(pkt or {})
            raw_lap_pct = self._safe_pct(pkt.get("lap_dist_pct"), 0.0) or 0.0
            target_turn = str(pkt.get("target_turn") or "--")
            current_turn = str(pkt.get("current_turn") or "--")
            cars = [car for car in (pkt.get("cars") or []) if isinstance(car, dict)]
            if small_font is None:
                small_font = ("Consolas", max(6, int(7 * scale)))

            try:
                player_car_idx = int(pkt.get("player_car_idx"))
            except Exception:
                player_car_idx = -1

            combo_key = str(pkt.get("combo_key") or (self.field_packet or {}).get("combo_key") or "")
            smooth_key = f"{pkt.get('track_key') or ''}|{combo_key}|{player_car_idx}"
            if getattr(self, "_map_smooth_session_key", None) != smooth_key:
                self._map_smooth_session_key = smooth_key
                self._map_smooth_pcts = {}
            lap_pct = self._smooth_map_pct("player", raw_lap_pct, speed=14.0, snap_delta=0.115) or raw_lap_pct

            # Field packet is the most accurate source for displayed position/rank,
            # player position, and class names. If it is stale during reconnect,
            # ignore it so the map cannot borrow an old driver/position label.
            try:
                field_age = time.time() - float(getattr(self, "field_updated_at", 0.0) or 0.0)
            except Exception:
                field_age = 999.0
            try:
                standings = [r for r in ((self.field_packet or {}).get("standings") or []) if isinstance(r, dict)] if field_age <= 2.5 else []
                idx_to_row = {}
                for row in standings:
                    ci = row.get("car_idx")
                    if ci is not None:
                        idx_to_row[int(ci)] = row
            except Exception:
                standings = []
                idx_to_row = {}

            # O40: resilient map traffic source. O39 correctly prevented the
            # player from being drawn twice, but on some practice screens the
            # raw map-car cache can be empty while the field packet still has
            # live CarIdx rows. Merge live field rows back into the map traffic
            # list so the map keeps showing other cars on track. Timing-only or
            # departed rows stay on the standings board, not on the map.
            try:
                known_car_idxs = set()
                for car in cars:
                    try:
                        known_car_idxs.add(int(car.get("car_idx")))
                    except Exception:
                        pass
                for row in standings:
                    try:
                        ci = int(row.get("car_idx"))
                    except Exception:
                        continue
                    if ci in known_car_idxs:
                        continue
                    if player_car_idx >= 0 and ci == player_car_idx:
                        continue
                    pct = self._safe_pct(row.get("lap_dist_pct"), None)
                    if pct is None:
                        continue
                    try:
                        surf = int(row.get("track_surface", -1))
                    except Exception:
                        surf = -1
                    # Useful on-world/on-track values vary by SDK wrapper.
                    # Common iRacing enum values include 2/3/4 for pit/approach/on-track.
                    # Reject only obvious not-in-world/off-world stale rows here.
                    if surf in {-1, 0, 1}:
                        continue
                    cars.append({
                        "car_idx": ci,
                        "lap_dist_pct": round(float(pct), 5),
                        "position": row.get("position") or row.get("live_position"),
                        "class_position": row.get("class_position"),
                        "same_class": row.get("same_class", True),
                        "raw_lap_delta": row.get("raw_lap_delta", 0),
                        "from_field_packet": True,
                    })
                    known_car_idxs.add(ci)
            except Exception:
                pass

            if getattr(self, "_map_class_color_combo", None) != combo_key:
                self._map_class_color_combo = combo_key
                self._map_class_color_pool = {}
            if not isinstance(getattr(self, "_map_class_color_pool", None), dict):
                self._map_class_color_pool = {}

            _DIFF_POOL = ["#4488FF", "#FFD700", "#FF69B4"]
            _class_colors = self._map_class_color_pool

            def _assign_diff_class_color(cls_str):
                cls_str = str(cls_str or "diff_class").strip() or "diff_class"
                if cls_str in _class_colors:
                    return _class_colors[cls_str]
                next_color = _DIFF_POOL[len(_class_colors) % len(_DIFF_POOL)]
                _class_colors[cls_str] = next_color
                return next_color

            def _row_for_car(car):
                try:
                    ci = int(car.get("car_idx"))
                    return idx_to_row.get(ci) or {}
                except Exception:
                    return {}

            def _display_pos(car, row=None):
                row = row if isinstance(row, dict) else {}
                for key in ("display_position", "live_position", "road_position", "position", "class_position"):
                    val = row.get(key)
                    if val not in [None, "", 0, "0", "--"]:
                        try:
                            return int(val)
                        except Exception:
                            return str(val)
                for key in ("position", "class_position"):
                    val = car.get(key)
                    if val not in [None, "", 0, "0", "--"]:
                        try:
                            return int(val)
                        except Exception:
                            return str(val)
                return None

            player_row = None
            try:
                player_row = next((r for r in standings if bool(r.get("is_player")) and (player_car_idx < 0 or int(r.get("car_idx") or -999) == int(player_car_idx))), None)
            except Exception:
                player_row = None
            try:
                player_pos = int((player_row or {}).get("live_position") or (player_row or {}).get("position") or 0) or None
            except Exception:
                player_pos = None
            if player_pos is None and player_row is not None:
                try:
                    player_pos = int((self.field_packet or {}).get("player_position") or 0) or None
                except Exception:
                    player_pos = None

            leader_idx = None
            try:
                leader_row = next((r for r in standings if int(r.get("position") or r.get("live_position") or 0) == 1), None)
                if leader_row and leader_row.get("car_idx") is not None:
                    leader_idx = int(leader_row.get("car_idx"))
            except Exception:
                leader_idx = None
            if leader_idx is None:
                for car in cars:
                    try:
                        if int(car.get("position") or 0) == 1:
                            leader_idx = int(car.get("car_idx") or -1)
                            break
                    except Exception:
                        pass

            player_is_leader = bool(player_pos == 1)
            tag = "map_dynamic"
            dot_r = max(8, int(9 * scale))
            pos_font = ("Consolas", max(6, int(7 * scale)), "bold")

            # Other cars.
            for car in cars[:24]:
                cp = self._safe_pct(car.get("lap_dist_pct"), None)
                if cp is None:
                    continue
                row = _row_for_car(car)
                car_idx_int = int(car.get("car_idx") or row.get("car_idx") or -1)
                if player_car_idx >= 0 and car_idx_int == player_car_idx:
                    continue
                cp = self._smooth_map_pct(f"car:{car_idx_int}", cp, speed=12.0, snap_delta=0.115) or cp
                px, py = self._point_at_pct(points, cp)
                is_leader = bool(leader_idx is not None and car_idx_int == leader_idx)
                same_class = bool(row.get("same_class", car.get("same_class", True)))
                raw_lap_delta = int(row.get("raw_lap_delta", car.get("raw_lap_delta", 0)) or 0)
                lapped = bool(row.get("lapped", abs(raw_lap_delta) >= 1))
                pos_val = _display_pos(car, row)
                pos_str = str(pos_val) if pos_val not in [None, "", 0, "0", "--"] else ""

                if is_leader:
                    dot_fill = _C.get("purple", _C["accent"])
                    dot_outline = "#000000"
                    text_fill = "#ffffff"
                elif same_class and lapped:
                    dot_fill = "#606060"
                    dot_outline = "#000000"
                    text_fill = "#cccccc"
                elif same_class:
                    dot_fill = "#ffffff"
                    dot_outline = "#000000"
                    text_fill = "#000000"
                else:
                    cls_name = row.get("car_class") or row.get("class_id") or f"cls_{car_idx_int % 3}"
                    dot_fill = _assign_diff_class_color(cls_name)
                    dot_outline = "#000000"
                    text_fill = "#000000"

                c.create_oval(px - dot_r, py - dot_r, px + dot_r, py + dot_r,
                              fill=dot_fill, outline=dot_outline,
                              width=max(1, int(1.5 * scale)), tags=(tag,))
                if pos_str:
                    c.create_text(px, py, text=pos_str[:3], anchor="center",
                                  fill=text_fill, font=pos_font, tags=(tag,))

            # Player car.
            car_x, car_y = self._point_at_pct(points, lap_pct)
            player_r = max(9, int(10 * scale))
            player_pos_str = str(player_pos) if player_pos else "P"
            if player_is_leader:
                ring_r = player_r + max(3, int(3 * scale))
                c.create_oval(car_x - ring_r, car_y - ring_r, car_x + ring_r, car_y + ring_r,
                              fill="", outline=_C.get("purple", _C["accent"]), width=max(2, int(2.5 * scale)),
                              tags=(tag,))
                c.create_oval(car_x - player_r, car_y - player_r, car_x + player_r, car_y + player_r,
                              fill="#FF3333", outline="#000000",
                              width=max(1, int(1.5 * scale)), tags=(tag,))
            else:
                c.create_oval(car_x - player_r, car_y - player_r, car_x + player_r, car_y + player_r,
                              fill="#FF3333", outline="#000000",
                              width=max(1, int(1.5 * scale)), tags=(tag,))
            c.create_text(car_x, car_y, text=player_pos_str[:3], anchor="center",
                          fill="#ffffff", font=pos_font, tags=(tag,))

            # Status chip.
            if w >= 210 and h >= 130:
                status = f"{int(lap_pct * 100):02d}%"
                if target_turn and target_turn != "--":
                    status += f"  ·  {target_turn[:10]}"
                c.create_rectangle(4, h - 20, min(w - 28, 112), h - 5,
                                   fill="#04090e", outline=_C["hair_bright"], width=1, tags=(tag,))
                c.create_text(10, h - 12, text=status, anchor="w", fill=_C["muted"],
                              font=small_font, tags=(tag,))
            if current_turn and current_turn != "--" and w >= 240 and h >= 155:
                c.create_rectangle(4, 24, min(w - 28, 130), 40,
                                   fill="#04090e", outline=_C["hair"], width=1, tags=(tag,))
                c.create_text(10, 32, text=f"NOW {current_turn[:14]}", anchor="w",
                              fill=_C["muted"], font=small_font, tags=(tag,))
        except Exception:
            pass

    def _draw_map_dynamic_only(self):
        """Fast map update: repaint only traffic + driver dot layer.

        If the static layer signature changed, fall back to the full map draw once.
        """
        try:
            asset = self.map_asset
            if asset is None or not asset.exists() or asset.canvas is None:
                return False
            c = asset.canvas
            w, h = asset.size()
            pkt = dict(self.map_packet or {})
            turns = [t for t in (pkt.get("turns") or []) if isinstance(t, dict)]
            geometry = [g for g in (pkt.get("geometry") or []) if isinstance(g, dict)]
            target_turn = str(pkt.get("target_turn") or "--")
            target_fix = str(pkt.get("target_fix") or "").strip()
            static_sig = self._build_map_static_signature(pkt, w, h, turns, geometry, target_turn, target_fix)
            if static_sig != getattr(self, "_map_static_signature", None) or not getattr(self, "_map_cached_points", None):
                asset.draw()
                return True
            bounds = getattr(self, "_map_cached_bounds", None)
            if not isinstance(bounds, (tuple, list)) or len(bounds) != 4:
                asset.draw()
                return True
            x0, y0, x1, y1 = bounds
            points = list(getattr(self, "_map_cached_points", []) or [])
            if len(points) < 3:
                asset.draw()
                return True
            scale = float(getattr(self, "_map_cached_scale", 1.0) or 1.0)
            small_font = getattr(self, "_map_cached_small_font", None) or ("Consolas", max(6, int(7 * scale)))
            self._draw_map_dynamic_items(c, w, h, pkt, points, x0, y0, x1, y1, scale, small_font)
            return True
        except Exception:
            return False

    def _map_points_scaled(self, geometry, turns, x0, y0, x1, y1, pad_override=None):
        raw = []
        try:
            for row in geometry:
                p = self._safe_pct(row.get("p", row.get("lap_dist_pct")), None)
                x = self._safe_float(row.get("x"), None)
                y = self._safe_float(row.get("y"), None)
                if p is None or x is None or y is None:
                    continue
                raw.append((p, x, y))
        except Exception:
            raw = []
        if len(raw) < 3:
            # Fallback synthetic loop. It is only used until geometry data is available.
            count = max(72, len(turns) * 10 if turns else 72)
            raw = []
            for i in range(count):
                p = i / float(count)
                ang = p * math.tau - math.pi / 2
                r = 1.0 + 0.18 * math.sin(ang * 3.0 + 0.5) + 0.08 * math.cos(ang * 5.0)
                raw.append((p, math.cos(ang) * r, math.sin(ang) * r * 0.72))
        raw.sort(key=lambda item: item[0])
        xs = [v[1] for v in raw]
        ys = [v[2] for v in raw]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        span_x = max(1e-9, max_x - min_x)
        span_y = max(1e-9, max_y - min_y)
        pad = 22 if pad_override is None else max(0, float(pad_override))
        box_w = max(1.0, (x1 - x0) - pad * 2)
        box_h = max(1.0, (y1 - y0) - pad * 2)
        scale = min(box_w / span_x, box_h / span_y)
        cx = (min_x + max_x) / 2.0
        cy = (min_y + max_y) / 2.0
        out = []
        mid_x = (x0 + x1) / 2.0
        mid_y = (y0 + y1) / 2.0
        for p, x, y in raw:
            # Canvas Y increases downward, while the map geometry is built in a
            # normal Cartesian track space. Invert Y so the overlay matches the
            # Valor UI / real track orientation instead of appearing mirrored.
            out.append((p, mid_x + (x - cx) * scale, mid_y - (y - cy) * scale))
        return out

    def _point_at_pct(self, points, pct):
        if not points:
            return 0.0, 0.0
        pct = self._safe_pct(pct, 0.0) or 0.0
        pts = sorted(points, key=lambda item: item[0])
        if pct <= pts[0][0]:
            # Interpolate over seam from last to first.
            p0, x0, y0 = pts[-1]
            p1, x1, y1 = pts[0]
            p1 += 1.0
            pp = pct + 1.0
        else:
            for i in range(len(pts) - 1):
                if pts[i][0] <= pct <= pts[i + 1][0]:
                    p0, x0, y0 = pts[i]
                    p1, x1, y1 = pts[i + 1]
                    break
            else:
                p0, x0, y0 = pts[-1]
                p1, x1, y1 = pts[0]
                p1 += 1.0
                pp = pct if pct >= p0 else pct + 1.0
                den = max(1e-9, p1 - p0)
                t = max(0.0, min(1.0, (pp - p0) / den))
                return x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
        pp = pct if 'pp' not in locals() else pp
        den = max(1e-9, p1 - p0)
        t = max(0.0, min(1.0, (pp - p0) / den))
        return x0 + (x1 - x0) * t, y0 + (y1 - y0) * t

    def _segment_points(self, points, start, end):
        if start is None or end is None:
            return []
        out = []
        try:
            out.append((start, *self._point_at_pct(points, start)))
            for p, x, y in points:
                if self._pct_in_span(p, start, end):
                    out.append((p, x, y))
            out.append((end, *self._point_at_pct(points, end)))
            if start > end:
                out.sort(key=lambda item: item[0] if item[0] >= start else item[0] + 1.0)
            else:
                out.sort(key=lambda item: item[0])
        except Exception:
            return []
        return out

    @staticmethod
    def _pct_in_span(pct, start, end):
        try:
            pct = float(pct) % 1.0
            start = float(start) % 1.0
            end = float(end) % 1.0
            if start <= end:
                return start <= pct <= end
            return pct >= start or pct <= end
        except Exception:
            return False

    @staticmethod
    def _safe_pct(value, default=None):
        try:
            if value in [None, "", "--", "Unknown", "Unavailable"]:
                return default
            return float(value) % 1.0
        except Exception:
            return default

    @staticmethod
    def _turn_name_match(a, b):
        def norm(x):
            return re.sub(r"[^a-z0-9]", "", str(x or "").lower())
        return bool(norm(a) and norm(a) == norm(b))

    def _find_turn_by_name(self, turns, name):
        try:
            for turn in turns:
                if self._turn_name_match(turn.get("name"), name):
                    return turn
            # Fallback: match turn number inside the name.
            m = re.search(r"(\d+[A-Za-z]?)", str(name or ""))
            if m:
                needle = m.group(1).lower()
                for turn in turns:
                    if str(turn.get("num") or "").lower() == needle:
                        return turn
        except Exception:
            pass
        return None

    @staticmethod
    def _offset_from_center(px, py, x0, y0, x1, y1, amount):
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        dx, dy = px - cx, py - cy
        ln = math.sqrt(dx * dx + dy * dy) or 1.0
        return px + (dx / ln) * amount, py + (dy / ln) * amount


    def _forward_pct(self, a, b):
        try:
            a = float(a) % 1.0
            b = float(b) % 1.0
            d = b - a
            if d < 0:
                d += 1.0
            return d
        except Exception:
            return 0.0

    def _coach_phase(self, pkt):
        phase = str(pkt.get("phase") or "cruise").strip().lower()
        if phase in {"armed", "brake", "braking", "trail", "exit", "throttle", "flat"}:
            return "brake" if phase == "braking" else phase
        return "cruise"

    def _draw_coach_asset(self, asset, c, w, h):
        pkt = dict(self.coach_packet or {})
        enabled = bool(pkt.get("enabled", True))
        phase = self._coach_phase(pkt)
        if not enabled:
            phase = "cruise"

        speed = self._safe_float(pkt.get("speed_mph"), 0.0) or 0.0
        brake = max(0.0, min(100.0, self._safe_float(pkt.get("brake_pct"), 0.0) or 0.0))
        throttle = max(0.0, min(100.0, self._safe_float(pkt.get("throttle_pct"), 0.0) or 0.0))
        gear = pkt.get("gear", 0)
        next_turn = str(pkt.get("next_turn") or "--")
        next_num = str(pkt.get("next_turn_num") or "") or next_turn.replace("Turn", "").strip()
        target_brake = max(0.0, min(100.0, self._safe_float(pkt.get("target_brake_pct"), 0.0) or 0.0))
        peak_brake = max(0.0, min(100.0, self._safe_float(pkt.get("peak_brake_pct"), target_brake) or 0.0))
        braking_required = bool(pkt.get("braking_required", peak_brake >= 8.0)) and peak_brake >= 8.0
        target_throttle = max(0.0, min(100.0, self._safe_float(pkt.get("target_throttle_pct"), 0.0) or 0.0))
        target_gear = pkt.get("target_gear")
        target_source = str(pkt.get("target_source") or "heuristic").strip().lower()
        baseline_full_throttle = bool(pkt.get("baseline_full_throttle", False))
        time_to_brake = self._safe_float(pkt.get("time_to_brake_sec"), None)
        dist_to_brake = self._safe_float(pkt.get("distance_to_brake_m"), None)

        if phase == "flat" or (baseline_full_throttle and target_throttle >= 95.0 and target_brake <= 2.0):
            accent = _C["green"]
            label = "FULL THR"
            center_big = "100%"
        elif phase == "brake" and braking_required:
            accent = _C["red"]
            label = "BRAKE"
            center_big = "NOW" if target_brake <= 1 else f"{int(round(target_brake))}%"
        elif phase in {"trail", "exit", "throttle"}:
            accent = _C["amber"] if phase == "trail" else _C["green"]
            label = "RELEASE" if phase == "trail" else "THROTTLE"
            center_big = f"{int(round(target_throttle))}%"
        elif phase == "armed":
            urgent = bool(braking_required and time_to_brake is not None and time_to_brake < 0.45)
            accent = _C["red"] if urgent else _C["accent"]
            label = "BRAKE" if urgent else "ARMED"
            center_big = f"{max(0.0, time_to_brake or 0.0):.1f}s" if time_to_brake is not None else "ARM"
        elif phase in {"roll", "approach"} or not braking_required:
            accent = _C["accent"] if phase in {"approach", "armed"} else _C["green"]
            label = "ROLL" if phase == "roll" else "NO BRAKE"
            center_big = "ROLL" if dist_to_brake is None or dist_to_brake < 35 else f"{int(round(dist_to_brake))}m"
        else:
            accent = _C["muted"]
            label = "CLEAR"
            center_big = f"{int(round(dist_to_brake))}m" if dist_to_brake is not None and dist_to_brake < 999 else "--"

        try:
            c.create_rectangle(0, 0, w, h, fill=_TRANSPARENT_BG, outline="")
        except Exception:
            c.create_rectangle(0, 0, w, h, fill=_C["bg"], outline="")

        scale = max(0.62, min(1.22, min(w / 460.0, h / 158.0)))
        tiny = ("Consolas", max(6, int(6 * scale)))
        small = ("Consolas", max(6, int(7 * scale)), "bold")
        head = ("Segoe UI", max(8, int(9 * scale)), "bold")
        big = ("Consolas", max(15, int(25 * scale)), "bold")
        badge_font = ("Consolas", max(8, int(10 * scale)), "bold")

        chip_h = max(17, int(19 * scale))
        chip_w = max(116, int(134 * scale))
        c.create_rectangle(5, 5, 5 + chip_w, 5 + chip_h, fill="#06101a", outline=accent, width=1)
        c.create_oval(12, 10, 19, 17, fill=accent, outline="")
        c.create_text(25, 5 + chip_h / 2, text="BRAKE COACH", anchor="w", fill=accent, font=head)
        if target_source == "baseline" and w >= 260:
            c.create_text(5 + chip_w + 8, 5 + chip_h / 2, text="BASE PEDALS", anchor="w", fill=_C["muted"], font=tiny)
        if w >= 330:
            c.create_text(w - 34, 14, text=f"{int(round(speed))} MPH  ·  G{gear}", anchor="e", fill=_C["muted"], font=small)

        # Main ring only. O13 removes the turn-life bar to avoid apex/exit clutter.
        ring_size = max(78, min(int(h * 0.64), int(w * 0.30)))
        cx = max(58, int(w * 0.22))
        cy = max(66, int(h * 0.53))
        r = ring_size / 2
        stroke = max(3, int(5 * scale))
        c.create_oval(cx - r, cy - r, cx + r, cy + r, outline="#193044", width=max(2, int(3 * scale)))

        if phase == "armed" and braking_required and time_to_brake is not None:
            prog = max(0.0, min(1.0, 1.0 - (float(time_to_brake) / 3.5)))
        elif phase == "brake" and braking_required:
            prog = max(0.10, min(1.0, target_brake / max(1.0, peak_brake or 100.0)))
        elif phase in {"trail", "exit", "throttle", "flat"}:
            prog = max(0.10, min(1.0, target_throttle / 100.0))
        elif phase in {"roll", "approach"}:
            prog = 0.35
        else:
            prog = 0.0
        if prog > 0:
            c.create_arc(cx - r, cy - r, cx + r, cy + r, start=-90, extent=max(4, int(360 * prog)), outline=accent, width=stroke, style="arc")
        if braking_required and phase in {"brake", "armed"} and (phase == "brake" or (time_to_brake is not None and time_to_brake < 0.45)):
            pulse = 1.0 + (0.10 if int(time.time() * 5) % 2 == 0 else 0.0)
            c.create_oval(cx - r * pulse, cy - r * pulse, cx + r * pulse, cy + r * pulse, outline=_C["red"], width=1)

        turn_label = f"T{next_num}" if next_num and next_num != "--" else next_turn[:8]
        c.create_text(cx, cy - int(15 * scale), text=turn_label, anchor="center", fill=_C["muted"], font=tiny)
        c.create_text(cx, cy + 1, text=center_big, anchor="center", fill=accent, font=big)
        c.create_text(cx, cy + int(23 * scale), text=label, anchor="center", fill=accent, font=small)

        # Peak brake and target gear badges beside the ring.
        badge_x = cx + r + max(12, int(15 * scale))
        badge_y = cy - max(30, int(31 * scale))
        badge_w = max(82, int(96 * scale))
        badge_h = max(32, int(36 * scale))
        br_outline = _C["red"] if braking_required else _C["hair_bright"]
        br_text = f"{int(round(peak_brake))}%" if braking_required else "NO BRK"
        c.create_rectangle(badge_x, badge_y, badge_x + badge_w, badge_y + badge_h, fill="#06101a", outline=br_outline, width=1)
        c.create_text(badge_x + 7, badge_y + 10, text="PEAK BRK", anchor="w", fill=_C["muted"], font=tiny)
        c.create_text(badge_x + badge_w - 7, badge_y + 24, text=br_text, anchor="e", fill=_C["red"] if braking_required else _C["accent"], font=badge_font)

        gear_y = badge_y + badge_h + 7
        c.create_rectangle(badge_x, gear_y, badge_x + badge_w, gear_y + badge_h, fill="#06101a", outline=_C["hair_bright"], width=1)
        c.create_text(badge_x + 7, gear_y + 10, text="TARGET", anchor="w", fill=_C["muted"], font=tiny)
        gtxt = f"GEAR {target_gear}" if target_gear not in [None, "", 0, "0"] else "GEAR --"
        c.create_text(badge_x + badge_w - 7, gear_y + 24, text=gtxt, anchor="e", fill=_C["text"], font=badge_font)

        # Right-side live telemetry only.
        bar_top = max(38, int(h * 0.28))
        bar_h = max(54, h - bar_top - 25)
        br_x = w - max(82, int(96 * scale))
        th_x = w - max(38, int(48 * scale))
        is_base_truth = bool(target_source == "baseline")
        self._draw_vertical_pressure(
            c, br_x, bar_top, bar_h, "BRK", brake, target_brake, _C["red"], small, tiny,
            target_is_baseline=is_base_truth, show_target=True,
        )
        self._draw_vertical_pressure(
            c, th_x, bar_top, bar_h, "THR", throttle, target_throttle, _C["green"], small, tiny,
            target_is_baseline=is_base_truth, show_target=True,
        )

    def _draw_vertical_pressure(self, c, x, y, h, label, value, target, color, small_font, tiny_font, target_is_baseline=False, show_target=True):
        """Draw a true pedal comparison bar.

        Wide purple hologram = the loaded Valor baseline input at this exact
        lap-distance point. Narrow bright bar = the driver's live telemetry.
        The old white target tick is intentionally gone because it looked like
        an invented instruction instead of baseline truth.
        """
        slot_w = 18
        live_w = 10
        base_x = x - 4
        live_x = x
        c.create_text(base_x + slot_w / 2, y - 9, text=label, anchor="center", fill=_C["muted"], font=tiny_font)
        c.create_rectangle(base_x, y, base_x + slot_w, y + h, fill="#07101a", outline=_C["hair"], width=1)

        tgt = max(0.0, min(100.0, float(target or 0.0)))
        val = max(0.0, min(100.0, float(value or 0.0)))

        if show_target:
            tgt_h = (tgt / 100.0) * h
            if tgt_h > 0.5:
                # Tk does not support real alpha on canvas rectangles. Stipple gives
                # the hologram effect while keeping the baseline visibly wider than
                # the live input that overlays it.
                c.create_rectangle(
                    base_x + 1, y + h - tgt_h, base_x + slot_w - 1, y + h - 1,
                    fill=_C.get("purple_soft", "#8E4DCC"), outline=_C.get("purple", "#C87BFF"),
                    width=1, stipple="gray50" if target_is_baseline else "gray75",
                )

        val_h = (val / 100.0) * h
        if val_h > 0.5:
            c.create_rectangle(live_x + 1, y + h - val_h, live_x + live_w - 1, y + h - 1, fill=color, outline="")

        # Tiny numeric truth readout: B## is baseline, number below is driver live.
        c.create_text(base_x + slot_w / 2, y + h + 8, text=f"B{int(round(tgt))}", anchor="center", fill=_C.get("purple", "#C87BFF") if show_target else _C["muted"], font=tiny_font)
        c.create_text(base_x + slot_w / 2, y + h + 19, text=str(int(round(val))), anchor="center", fill=color, font=small_font)

    def _draw_approach_strip(self, c, x, y, w, h, pkt, lap_pct, accent, small_font, tiny_font):
        brake_pct = self._safe_pct(pkt.get("brake_start_pct"), None)
        apex_pct = self._safe_pct(pkt.get("apex_pct"), None)
        throttle_pct = self._safe_pct(pkt.get("throttle_pickup_pct"), None)
        exit_pct = self._safe_pct(pkt.get("exit_pct"), None)
        arm_pct = self._safe_pct(pkt.get("arm_pct"), None)
        phase = self._coach_phase(pkt)

        def in_span(pct, start, end):
            if pct is None or start is None or end is None:
                return False
            pct, start, end = float(pct) % 1.0, float(start) % 1.0, float(end) % 1.0
            if start <= end:
                return start <= pct <= end
            return pct >= start or pct <= end

        if brake_pct is None:
            arm_rel, brake_rel, apex_rel, throttle_rel, exit_rel = 0.12, 0.34, 0.56, 0.74, 0.91
            car_rel = 0.06
        else:
            start = arm_pct if arm_pct is not None else (brake_pct - 0.035) % 1.0
            end = exit_pct if exit_pct is not None else (brake_pct + 0.080) % 1.0
            span = max(0.0001, self._forward_pct(start, end))
            def rel(p, default):
                if p is None:
                    return default
                return max(0.0, min(1.0, self._forward_pct(start, p) / span))
            arm_rel = rel(arm_pct, 0.12)
            brake_rel = rel(brake_pct, 0.34)
            apex_rel = rel(apex_pct, 0.56)
            throttle_rel = rel(throttle_pct, min(0.78, max(apex_rel + 0.10, 0.72)))
            exit_rel = rel(exit_pct, 0.92)
            # If we are not yet inside this turn-life window, hold the cursor at the start
            # instead of wrapping it to the end. After exit, main switches to the next turn.
            car_rel = rel(lap_pct, 0.06) if in_span(lap_pct, start, end) else 0.04
            if phase == "cruise" and not in_span(lap_pct, start, end):
                car_rel = 0.04

        # Rail.
        c.create_rectangle(x, y, x + w, y + h, fill="#06101a", outline=_C["hair"], width=1)
        bx = x + w * brake_rel
        ax = x + w * apex_rel
        tx = x + w * throttle_rel
        ex = x + w * exit_rel

        # Brake zone, trail zone, and throttle-out zone.
        c.create_rectangle(bx, y + 1, max(bx + 2, ax), y + h - 1, fill=_C["red"], outline="", stipple="gray50")
        c.create_rectangle(ax, y + 1, max(ax + 2, tx), y + h - 1, fill=_C["amber"], outline="", stipple="gray50")
        c.create_rectangle(tx, y + 1, max(tx + 2, ex), y + h - 1, fill=_C["green"], outline="", stipple="gray50")
        c.create_line(bx, y, bx, y + h, fill=_C["red"], width=2)
        c.create_polygon(ax, y + 3, ax + 5, y + h / 2, ax, y + h - 3, ax - 5, y + h / 2, fill=_C["amber"], outline="")
        c.create_line(tx, y + 2, tx, y + h - 2, fill=_C["green"], width=1)
        c.create_line(ex, y, ex, y + h, fill=_C["green"], width=2)

        carx = x + w * max(0.0, min(1.0, car_rel))
        c.create_polygon(carx, y + 3, carx + 7, y + h - 3, carx - 7, y + h - 3, fill=_C["text"], outline=_C["accent"])

        if w >= 190:
            c.create_text(x, y + h + 9, text="NOW", anchor="w", fill=_C["dim"], font=tiny_font)
            c.create_text(bx, y + h + 9, text="BRAKE", anchor="center", fill=_C["red"], font=tiny_font)
            c.create_text(ax, y + h + 9, text="APEX", anchor="center", fill=_C["amber"], font=tiny_font)
            c.create_text(tx, y + h + 9, text="THR", anchor="center", fill=_C["green"], font=tiny_font)
            c.create_text(ex, y + h + 9, text="OUT", anchor="e", fill=_C["green"], font=tiny_font)

    def _draw_battle_asset(self, asset, c, w, h):
        pkt = dict(self.radar_packet or {})
        rivals = list(pkt.get("rivals") or [])
        corner = pkt.get("corner_mode") if isinstance(pkt.get("corner_mode"), dict) else None
        side_state = pkt.get("side_state") if isinstance(pkt.get("side_state"), dict) else {}
        side_active = bool(side_state.get("left") or side_state.get("right"))
        accent = _C["threat"] if side_active or corner else _C["amber"]
        self._draw_shell(c, w, h, accent=accent, title="")

        scale = max(0.76, min(1.22, min(w / 380.0, h / 138.0)))
        tiny = ("Consolas", max(6, int(8 * scale)))
        small = ("Consolas", max(7, int(9 * scale)), "bold")
        head = ("Segoe UI", max(8, int(10 * scale)), "bold")

        c.create_oval(14, 14, 22, 22, fill=accent, outline="")
        c.create_text(30, 18, text="BATTLE KNOWLEDGE", anchor="w", fill=accent, font=head)
        mode_label = "SIDE" if side_active else "DEFEND" if corner else "WATCH"
        c.create_text(w - 34, 18, text=mode_label, anchor="e", fill=accent, font=tiny)

        def _fmt_rival(role):
            pool = [r for r in rivals if str(r.get("role") or "").lower() == role]
            pool.sort(key=lambda r: float(r.get("gap_abs_sec") or 99.0))
            if not pool:
                return "--", _C["dim"]
            r = pool[0]
            label = str(r.get("label") or role.upper())[:8]
            gap = r.get("gap_abs_sec")
            trend = str(r.get("trend") or "stable").upper()
            try:
                gap_s = f"{float(gap):.1f}s"
            except Exception:
                gap_s = "--"
            col = _C["threat"] if (role == "behind" and str(r.get("threat_level") or "none") in {"high", "medium", "side"}) else _C["green"] if trend in {"FALLING", "PULLING"} else _C["muted"]
            return f"{label} · {gap_s} · {trend}", col

        ahead_text, ahead_col = _fmt_rival("ahead")
        behind_text, behind_col = _fmt_rival("behind")
        alongside_text, alongside_col = _fmt_rival("alongside")

        y = 42
        side_call = str(side_state.get("callout") or "SPACE CLEAR").upper()
        side_col = _C["threat"] if side_active else _C["green"]
        c.create_text(18, y, text="SPACE", anchor="w", fill=_C["muted"], font=tiny)
        c.create_text(76, y, text=side_call[:26], anchor="w", fill=side_col, font=small)

        y += max(20, int(22 * scale))
        if corner:
            turn_label = str(corner.get("turn") or "NEXT")
            attacker = str(corner.get("attacker") or "THREAT")[:12]
            advice = str(corner.get("advice") or "HOLD LINE").upper()[:18]
            gap = corner.get("gap_sec")
            try:
                gap_s = f" +{float(gap):.2f}s"
            except Exception:
                gap_s = ""
            c.create_rectangle(14, y - 10, w - 14, min(h - 34, y + 18), fill="#170912", outline=_C["threat"], width=1)
            c.create_text(22, y, text=f"T{turn_label} · {attacker}{gap_s}", anchor="w", fill=_C["threat"], font=small)
            c.create_text(w - 22, y, text=advice, anchor="e", fill=_C["text"], font=tiny)
            y += max(30, int(32 * scale))
        elif side_active and alongside_text != "--":
            c.create_text(18, y, text="ALONGSIDE", anchor="w", fill=_C["muted"], font=tiny)
            c.create_text(104, y, text=alongside_text[:28], anchor="w", fill=alongside_col, font=small)
            y += max(22, int(24 * scale))

        # Compact battle readout: closest ahead and behind, separate from the clean radar picture.
        if y < h - 22:
            c.create_text(18, y, text="AHEAD", anchor="w", fill=_C["muted"], font=tiny)
            c.create_text(76, y, text=ahead_text[:30], anchor="w", fill=ahead_col, font=tiny)
        if y + 18 < h - 14:
            c.create_text(18, y + 18, text="BEHIND", anchor="w", fill=_C["muted"], font=tiny)
            c.create_text(76, y + 18, text=behind_text[:30], anchor="w", fill=behind_col, font=tiny)


    def _field_color(self, name, fallback=None):
        key = str(name or "").strip().lower()
        if key in {"red", "threat", "danger"}:
            return _C["threat"]
        if key in {"amber", "yellow", "pit"}:
            return _C["amber"]
        if key in {"green", "good"}:
            return _C["green"]
        if key in {"purple", "fast"}:
            return _C.get("purple", _C["accent"])
        if key in {"cyan", "blue", "direct", "you"}:
            return _C["accent"]
        if key in {"muted", "grey", "gray"}:
            return _C["muted"]
        return fallback or _C["text"]

    def _clip_text(self, text, max_chars):
        text = str(text or "")
        try:
            max_chars = int(max_chars)
        except Exception:
            max_chars = 12
        if max_chars <= 3:
            return text[:max_chars]
        return text if len(text) <= max_chars else text[:max_chars - 1].rstrip() + "…"

    def _draw_small_chip(self, c, x, y, text, fill=None, bg=None, outline=None, font=None, anchor="center"):
        fill = fill or _C["text"]
        bg = bg or "#06101a"
        outline = outline or ""
        font = font or ("Consolas", 8, "bold")
        tid = c.create_text(x, y, text=str(text), anchor=anchor, fill=fill, font=font)
        try:
            bb = c.bbox(tid)
            if bb:
                rect = c.create_rectangle(bb[0] - 4, bb[1] - 2, bb[2] + 4, bb[3] + 2, fill=bg, outline=outline, width=1)
                c.tag_lower(rect, tid)
        except Exception:
            pass
        return tid

    def _row_has_meaningful_timing_data(self, row):
        """True when a standings row has real value after the driver leaves.

        This intentionally does not treat an old DriverInfo/position shell as
        meaningful. That was the source of the 30+ dead-name practice board.
        """
        row = row if isinstance(row, dict) else {}
        try:
            if bool(row.get("is_player") or row.get("purple")):
                return True
            for key in ("best_lap", "last_lap"):
                val = row.get(key)
                if val not in [None, "", 0, 0.0, "--"]:
                    if float(val) > 0.0:
                        return True
            gap = str(row.get("gap_to_leader") or "").strip().upper()
            if gap in {"FASTEST", "LEADER"}:
                return True
        except Exception:
            pass
        return False

    def _filter_dead_timing_rows(self, rows):
        """Hide stale untimed practice rows while preserving real timing history."""
        rows = [r for r in (rows or []) if isinstance(r, dict)]
        filtered = []
        for r in rows:
            try:
                if self._row_has_meaningful_timing_data(r):
                    filtered.append(r)
                    continue
                surf = int(r.get("track_surface") or -1)
                # Keep cars that are actually live on track/pit lane now, even if
                # they have not completed a timed lap yet.
                if surf in {2, 3} or bool(r.get("on_pit")):
                    filtered.append(r)
                    continue
            except Exception:
                continue
        if filtered:
            return filtered
        # Never make the board look broken if the only usable row is the driver.
        return [r for r in rows if bool(r.get("is_player"))]

    def _license_color(self, lic_text):
        """iRacing-style safety-license colors for the SR column."""
        lic = str(lic_text or "").strip().upper()
        head = lic[:1]
        if head == "R":
            return _C["red"]
        if head == "D":
            return "#FF9A3D"   # orange
        if head == "C":
            return "#FFD24A"   # yellow
        if head == "B":
            return "#43D66B"   # green
        if head == "A":
            return "#57A9FF"   # blue
        if head == "P":
            return _C.get("purple", _C["accent"])
        return _C["muted"]

    def _row_is_fastest_timing_row(self, row, pkt=None):
        row = row if isinstance(row, dict) else {}
        pkt = pkt if isinstance(pkt, dict) else {}
        try:
            if bool(row.get("purple")):
                return True
            purple_idx = pkt.get("purple_car_idx")
            car_idx = row.get("car_idx")
            if purple_idx not in [None, "", -1] and car_idx not in [None, "", -1] and int(purple_idx) == int(car_idx):
                return True
        except Exception:
            pass
        try:
            if str(row.get("gap_to_leader") or "").strip().upper() == "FASTEST":
                return True
        except Exception:
            pass
        try:
            purple_time = pkt.get("purple_time")
            best = row.get("best_lap")
            if purple_time not in [None, "", 0, 0.0] and best not in [None, "", 0, 0.0]:
                if abs(float(best) - float(purple_time)) <= 0.002:
                    return True
        except Exception:
            pass
        return False

    def _standings_v_read(self, row):
        """Return the real standings V column read: gaining/losing to the car ahead."""
        row = row if isinstance(row, dict) else {}
        for key in ("standings_v", "v_read", "trend_to_ahead"):
            val = row.get(key)
            if isinstance(val, dict):
                return val
        # Backward-compatible fallback for older packets.
        try:
            if bool(row.get("is_player")):
                return {"label": "YOU", "color": "cyan"}
            trend = str(row.get("trend") or "").strip().lower()
            role = str(row.get("relative_role") or "").strip().lower()
            if trend == "closing":
                return {"label": "GAIN" if role == "ahead" else "THREAT", "color": "green" if role == "ahead" else "red"}
            if trend == "falling":
                return {"label": "LOSS" if role == "ahead" else "SAFE", "color": "red" if role == "ahead" else "green"}
        except Exception:
            pass
        return {"label": "—", "color": "muted"}

    def _filter_standings_rows(self, rows, mode):
        rows = [r for r in (rows or []) if isinstance(r, dict)]
        mode = str(mode or "overall").lower()
        if mode == "class":
            filtered = [r for r in rows if bool(r.get("is_player")) or bool(r.get("same_class"))]
            return filtered if filtered else rows
        if mode == "battle":
            player = next((r for r in rows if r.get("is_player")), None)
            player_pos = None
            try:
                player_pos = int(player.get("position")) if player and player.get("position") not in [None, ""] else None
            except Exception:
                player_pos = None
            filtered = []
            for r in rows:
                try:
                    gap = r.get("gap_to_player_sec")
                    abs_gap = abs(float(gap)) if gap not in [None, ""] else 99.0
                    pos = int(r.get("position") or 9999)
                    near_pos = player_pos is not None and abs(pos - int(player_pos)) <= 5
                    important = bool(r.get("is_player") or r.get("for_position") or r.get("on_pit") or r.get("off_track") or r.get("purple"))
                    road_delta = int(r.get("road_delta") or 0)
                    if important or abs_gap <= 8.0 or near_pos or road_delta != 0:
                        filtered.append(r)
                except Exception:
                    continue
            return filtered if filtered else rows
        return rows

    def _filter_relative_rows(self, rows, mode):
        rows = [r for r in (rows or []) if isinstance(r, dict)]
        mode = str(mode or "battle").lower()
        if mode == "compact":
            if len(rows) <= 5:
                return rows
            player_i = next((i for i, r in enumerate(rows) if r.get("is_player")), len(rows)//2)
            lo = max(0, player_i - 2)
            hi = min(len(rows), player_i + 3)
            return rows[lo:hi]
        if mode == "threat":
            filtered = []
            for r in rows:
                try:
                    if r.get("is_player"):
                        filtered.append(r); continue
                    read = r.get("valor_read") if isinstance(r.get("valor_read"), dict) else {}
                    label = str(read.get("label") or "").lower()
                    threat = str(r.get("threat") or "").lower()
                    gap = r.get("gap_to_player_sec")
                    abs_gap = abs(float(gap)) if gap not in [None, ""] else 99.0
                    if threat in {"high", "medium", "side"} or label in {"attack", "defend", "battle", "off"} or abs_gap <= 2.0:
                        filtered.append(r)
                except Exception:
                    continue
            return filtered if len(filtered) >= 3 else rows
        return rows

    def _field_alerts(self, pkt, rows):
        alerts = []
        rows = [r for r in (rows or []) if isinstance(r, dict) and not r.get("is_player")]
        try:
            behind = [r for r in rows if str(r.get("relative_role") or "") == "behind" and r.get("gap_to_player_sec") not in [None, ""]]
            behind.sort(key=lambda r: abs(float(r.get("gap_to_player_sec") or 99.0)))
            if behind:
                r = behind[0]
                read = r.get("valor_read") if isinstance(r.get("valor_read"), dict) else {}
                tag = str(read.get("label") or "DEFEND").upper()
                alerts.append((tag, f"{self._clip_text(r.get('name'), 14)} {r.get('gap_to_player')}", self._field_color(read.get("color"), _C["threat"])))
        except Exception:
            pass
        try:
            ahead = [r for r in rows if str(r.get("relative_role") or "") == "ahead" and r.get("gap_to_player_sec") not in [None, ""]]
            ahead.sort(key=lambda r: abs(float(r.get("gap_to_player_sec") or 99.0)))
            if ahead:
                r = ahead[0]
                read = r.get("valor_read") if isinstance(r.get("valor_read"), dict) else {}
                tag = str(read.get("label") or "ATTACK").upper()
                alerts.append((tag, f"{self._clip_text(r.get('name'), 14)} {r.get('gap_to_player')}", self._field_color(read.get("color"), _C["green"])))
        except Exception:
            pass
        try:
            pits = [r for r in rows if r.get("on_pit")]
            if pits:
                alerts.append(("PIT", f"{len(pits)} car{'s' if len(pits) != 1 else ''} on pit road", _C["amber"]))
        except Exception:
            pass
        return alerts[:3]

    def _draw_standings_asset(self, asset, c, w, h):
        pkt = dict(self.field_packet or {})
        raw_rows = list(pkt.get("standings") or [])
        timing_board = bool(pkt.get("time_rank_session"))
        pre_green = bool(pkt.get("pre_green"))
        base_rows = self._filter_dead_timing_rows(raw_rows) if timing_board else list(raw_rows)
        mode = str(self.standings_mode_var.get() or "overall")
        rows = self._filter_standings_rows(base_rows, mode)
        display_field_count = len(base_rows) if timing_board else int(pkt.get("field_count") or len(rows) or 0)
        accent = _C["accent"]
        self._draw_shell(c, w, h, accent=accent, title="")

        # O42: standings density pass. Keep Valor's look, but move toward
        # iOverlay-style row density: compact rows, no wasted alert band unless
        # the board is tall, and optional columns appear in the order drivers
        # will actually resize for: BEST -> IR -> SR -> PIT -> V.
        scale = max(0.82, min(1.06, min(w / 560.0, h / 330.0)))
        meta_font = ("Consolas", max(6, int(7 * scale)), "bold")
        header_font = ("Segoe UI", max(8, int(9 * scale)), "bold")
        value_font = ("Segoe UI", max(8, int(10 * scale)), "bold")
        name_font = ("Segoe UI", max(8, int(10 * scale)), "bold")
        head = ("Segoe UI", max(9, int(11 * scale)), "bold")
        pos_font = ("Segoe UI", max(10, int(13 * scale)), "bold")

        title = "TIMING BOARD" if timing_board else "GRID BOARD" if pre_green else "RACE BOARD"
        c.create_oval(12, 12, 19, 19, fill=accent, outline="")
        c.create_text(26, 16, text=title, anchor="w", fill=accent, font=head)
        meta = []
        if display_field_count:
            meta.append(f"{int(display_field_count or 0)} CARS")
        lap = pkt.get("lap")
        if lap not in [None, "", "--"] and not pre_green:
            meta.append(f"LAP {lap}")
        session = str(pkt.get("session_type") or "").upper()
        if session:
            meta.append(session[:9])
        if pre_green:
            meta.append("PRE-GREEN")
        if w >= 430:
            c.create_text(max(122, int(w * 0.33)), 16, text=" · ".join(meta)[:36], anchor="w", fill=_C["muted"], font=meta_font)
        sof = pkt.get("sof")
        purple = pkt.get("purple_time")
        if sof not in [None, "", "--"] and w >= 500:
            self._draw_small_chip(c, w - 102, 16, f"SoF {sof}", fill=accent, bg=_C["accent_dim"], outline="#1d596c", font=meta_font)
        if purple not in [None, "", "--"] and w >= 430:
            self._draw_small_chip(c, w - 14, 16, f"P {self._fmt_lap(purple)}", fill=_C.get("purple", accent), bg=_C.get("purple_dim", "#111323"), outline=_C.get("purple", accent), font=meta_font, anchor="e")

        y0 = 34
        alerts = self._field_alerts(pkt, base_rows)
        # Alerts are useful, but they cost two rows. Only spend that vertical
        # budget when the timing board is tall enough that density is not hurt.
        if alerts and h >= 360 and w >= 500:
            ax = 14
            ay = 36
            for label, text, col in alerts[:2]:
                self._draw_small_chip(c, ax, ay, label, fill=col, bg="#06101a", outline=col, font=meta_font, anchor="w")
                ax += max(42, min(66, 8 * len(str(label)) + 16))
                c.create_text(ax, ay, text=str(text)[:22], anchor="w", fill=_C["text"], font=meta_font)
                ax += min(150, max(84, 7 * len(str(text)) + 18))
                if ax > w - 120:
                    break
            y0 = 52
        c.create_line(10, y0 - 6, w - 10, y0 - 6, fill=_C["hair"], width=1)

        # Fixed left identifiers.
        x_pos = 18
        x_num = 54
        x_name = 92
        right_edge = max(170, w - 14)

        # O41: keep the same readable font size, but give time/gap columns
        # enough real width so 1:22.678 and FASTEST never collide. If the
        # board is too narrow, optional columns drop before text overlaps.
        col_w = {
            "ir": 42,
            "sr": 46,
            "pit": 34,
            "valor": 48,
            "best": 82,
            "last": 82,
            "gap": 88,
        }
        min_name_w = max(72, min(104, int(w * 0.21)))
        must_have = ["gap", "last"]
        expansion = ["best", "ir", "sr", "pit", "valor"]
        visible = set(must_have)

        def _need(keys):
            return sum(int(col_w.get(k, 0)) for k in keys)

        available = max(0, int(right_edge - (x_name + min_name_w + 8)))
        active_keys = list(must_have)
        for key in expansion:
            if _need(active_keys + [key]) <= available:
                active_keys.append(key)
                visible.add(key)

        full_order = ["ir", "sr", "pit", "valor", "best", "last", "gap"]
        shown_order = [k for k in full_order if k in visible]
        total_cols_w = _need(shown_order)
        start_x = max(x_name + min_name_w + 8, right_edge - total_cols_w)
        name_right = max(x_name + 46, start_x - 8)

        col_x = {}
        col_left = {}
        col_right = {}
        cursor = start_x
        for key in shown_order:
            width = int(col_w[key])
            col_left[key] = cursor
            col_right[key] = cursor + width
            col_x[key] = cursor + width / 2.0
            cursor += width

        def _draw_col_text(key, y, text, fill=None, font=None, header=False):
            if key not in col_x:
                return
            # Headers stay centered. Numeric/time columns are right-aligned
            # inside their cell for better separation between BEST/LAST/TO P1.
            if header:
                x = col_x[key]
                anchor = "center"
            elif key in {"ir", "best", "last", "gap"}:
                x = col_right[key] - 5
                anchor = "e"
            else:
                x = col_x[key]
                anchor = "center"
            c.create_text(x, y, text=str(text), anchor=anchor, fill=fill or _C["text"], font=font or value_font)

        c.create_text(x_pos, y0, text=("RANK" if timing_board else "GRID" if pre_green else "LIVE"), anchor="w", fill=_C["dim"], font=header_font)
        c.create_text(x_num, y0, text="#", anchor="w", fill=_C["dim"], font=header_font)
        c.create_text(x_name, y0, text="DRIVER", anchor="w", fill=_C["dim"], font=header_font)
        headers = {
            "ir": "IR",
            "sr": "SR",
            "pit": "PIT",
            "valor": "V",
            "best": "BEST",
            "last": "LAST",
            "gap": "TO P1" if timing_board else "GAP",
        }
        for key in shown_order:
            _draw_col_text(key, y0, headers.get(key, key.upper()), fill=_C["dim"], font=header_font, header=True)

        row_h = max(18, int(20 * scale))
        start_y = y0 + 15
        max_rows = max(4, int((h - start_y - 18) / row_h))
        if not rows:
            c.create_text(w / 2, h / 2, text=str(pkt.get("summary") or "Waiting for standings data"), anchor="center", fill=_C["muted"], font=value_font)
            return

        for i, row in enumerate(rows[:max_rows]):
            y = start_y + i * row_h
            is_player = bool(row.get("is_player"))
            read = row.get("valor_read") if isinstance(row.get("valor_read"), dict) else {}
            read_col = self._field_color(read.get("color"), _C["muted"])
            if is_player:
                c.create_rectangle(8, y - 10, w - 8, y + row_h - 10, fill="#071a24", outline=_C["accent"], width=1)
            elif i % 2:
                c.create_rectangle(8, y - 10, w - 8, y + row_h - 10, fill="#050b12", outline="")
            c.create_line(10, y + row_h - 10, w - 10, y + row_h - 10, fill="#0b1722", width=1)

            pos = row.get("position") or row.get("class_position") or "--"
            c.create_text(x_pos, y, text=str(pos), anchor="w", fill=accent if is_player else _C["text"], font=pos_font)
            c.create_text(x_num, y, text=f"#{row.get('car_number') or '--'}", anchor="w", fill=_C["muted"], font=value_font)
            try:
                px_width = max(42, int(name_right - x_name))
                name_chars = max(8, min(24, int(px_width / max(6.3, 7.0 * scale))))
            except Exception:
                name_chars = 13
            c.create_text(x_name, y, text=self._clip_text(row.get("name") or "Unknown", name_chars), anchor="w", fill=accent if is_player else _C["text"], font=name_font)
            if is_player and name_right - x_name > 110:
                self._draw_small_chip(c, min(x_name + max(58, int((name_right - x_name) * 0.70)), name_right - 16), y, "YOU", fill=accent, bg=_C["accent_dim"], outline="#1d596c", font=("Consolas", max(6, int(7 * scale)), "bold"))

            if "ir" in visible:
                ir = row.get("irating")
                ir_text = f"{float(ir)/1000:.1f}K" if isinstance(ir, (int, float)) and ir > 0 else "--"
                _draw_col_text("ir", y, ir_text, fill=accent if isinstance(ir, (int, float)) and ir >= 4000 else _C["text"])

            row_fastest = self._row_is_fastest_timing_row(row, pkt)
            best_lap_val = self._safe_float(row.get("best_lap"), None)
            last_lap_val = self._safe_float(row.get("last_lap"), None)
            purple_time_val = self._safe_float(pkt.get("purple_time"), None)

            if "sr" in visible:
                lic = str(row.get("license") or "--")[:6]
                _draw_col_text("sr", y, lic, fill=self._license_color(lic))

            if "pit" in visible:
                if bool(row.get("on_pit")):
                    self._draw_small_chip(c, col_x["pit"], y, "PIT", fill=_C["amber"], bg="#241a00", outline=_C["amber"], font=("Consolas", max(7, int(8 * scale)), "bold"))
                else:
                    _draw_col_text("pit", y, "—", fill=_C["dim"])

            if "valor" in visible:
                v_read = self._standings_v_read(row)
                v_text = str(v_read.get("label") or v_read.get("icon") or "—").upper()
                # The column is deliberately short: GAIN / LOSS / YOU / PIT / OFF / —.
                v_text = self._clip_text(v_text, 5)
                v_col = self._field_color(v_read.get("color"), _C["dim"])
                _draw_col_text("valor", y, v_text, fill=v_col)

            if "best" in visible:
                best_col = _C.get("purple", accent) if row_fastest else _C["text"]
                _draw_col_text("best", y, self._fmt_lap(row.get("best_lap")), fill=best_col)

            if "last" in visible:
                last_is_fastest = False
                try:
                    if row_fastest and last_lap_val is not None:
                        if best_lap_val is not None and abs(float(last_lap_val) - float(best_lap_val)) <= 0.002:
                            last_is_fastest = True
                        elif purple_time_val is not None and abs(float(last_lap_val) - float(purple_time_val)) <= 0.002:
                            last_is_fastest = True
                except Exception:
                    last_is_fastest = False
                _draw_col_text("last", y, self._fmt_lap(row.get("last_lap")), fill=_C.get("purple", accent) if last_is_fastest else _C["text"])

            # GAP is always part of the standings core.
            gap_text = str(row.get("gap_to_leader") or row.get("gap_to_player") or "--")[:9]
            gap_upper = gap_text.upper()
            if gap_upper == "FASTEST":
                gap_col = _C.get("purple", accent)
            elif gap_upper == "LEADER":
                gap_col = _C["green"]
            else:
                gap_col = _C["text"]
            _draw_col_text("gap", y, gap_text, fill=gap_col)

        footer = str(pkt.get("summary") or ("SORTED BY BEST LAP" if timing_board else "GRID ORDER PRE-GREEN" if pre_green else "SORTED BY LIVE ROAD ORDER"))[:70]
        c.create_text(14, h - 12, text=footer, anchor="w", fill=_C["muted"], font=meta_font)
        if w >= 255:
            c.create_text(max(120, w - 120), h - 12, text="● LIVE", anchor="e", fill=_C["green"], font=meta_font)

    def _draw_relative_asset(self, asset, c, w, h):
        pkt = dict(self.field_packet or {})
        raw_rows = list(pkt.get("relative") or [])
        timing_board = bool(pkt.get("time_rank_session"))
        mode = str(self.relative_mode_var.get() or "battle")
        rows = self._filter_relative_rows(raw_rows, mode)
        accent = _C["amber"]
        self._draw_shell(c, w, h, accent=accent, title="")

        # O42 Battle Board: use dead space for useful driver info instead of
        # putting iR/SR below the name. The highlighted row already means YOU,
        # so no extra YOU chip is drawn here.
        scale = max(0.88, min(1.12, min(w / 370.0, h / 290.0)))
        tiny = ("Consolas", max(6, int(7 * scale)))
        tiny_b = ("Consolas", max(6, int(7 * scale)), "bold")
        small = ("Consolas", max(7, int(9 * scale)), "bold")
        name_font = ("Segoe UI", max(8, int(10 * scale)), "bold")
        metric_font = name_font
        head = ("Segoe UI", max(9, int(11 * scale)), "bold")
        gap_font = ("Consolas", max(13, int(17 * scale)), "bold")

        c.create_oval(12, 12, 19, 19, fill=accent, outline="")
        c.create_text(26, 16, text="BATTLE BOARD", anchor="w", fill=accent, font=head)
        pos = pkt.get("player_position") or "--"
        c.create_text(w - 14, 16, text=f"P{pos} · {'PRACTICE' if timing_board else 'RELATIVE'}", anchor="e", fill=_C["muted"], font=tiny_b)
        c.create_line(10, 28, w - 10, 28, fill=_C["hair"], width=1)

        if not rows:
            c.create_text(w / 2, h / 2, text="Waiting for relative field data", anchor="center", fill=_C["muted"], font=small)
            return

        alerts = self._field_alerts(pkt, raw_rows)
        y0 = 40
        if alerts and h >= 285 and w >= 360:
            label, text, col = alerts[0]
            c.create_rectangle(10, 34, w - 10, 52, fill="#050b12", outline=col, width=1)
            self._draw_small_chip(c, 18, 43, label, fill=col, bg="#06101a", outline=col, font=tiny_b, anchor="w")
            c.create_text(70, 43, text=str(text)[:28], anchor="w", fill=_C["text"], font=tiny_b)
            y0 = 60

        visible_count = max(4, min(7, len(rows)))
        row_h = max(26, int((h - y0 - 16) / visible_count))
        row_h = min(row_h, max(31, int(34 * scale)))

        def _sr_letter(raw_license):
            lic = str(raw_license or "").strip().upper()
            return lic[:1] if lic[:1] in {"R", "D", "C", "B", "A", "P"} else "-"

        def _draw_sr_box(cx, cy, license_text):
            letter = _sr_letter(license_text)
            color = self._license_color(letter)
            box_w = max(16, int(18 * scale))
            box_h = max(14, int(16 * scale))
            c.create_rectangle(cx - box_w / 2, cy - box_h / 2, cx + box_w / 2, cy + box_h / 2,
                               fill=color, outline=color, width=1)
            text_col = "#06101a" if letter in {"C", "D", "B", "A"} else "#ffffff"
            c.create_text(cx, cy, text=letter, anchor="center", fill=text_col, font=metric_font)

        for i, row in enumerate(rows[:7]):
            y = y0 + i * row_h
            is_player = bool(row.get("is_player"))
            read = row.get("valor_read") if isinstance(row.get("valor_read"), dict) else {}
            gap = row.get("gap_to_player_sec")
            role = str(row.get("relative_role") or "").lower()
            trend = str(row.get("trend") or "stable").upper()
            threat = str(row.get("threat") or "none").lower()
            border_col = _C["accent"] if is_player else _C["threat"] if threat in {"high", "side"} else _C["amber"] if threat == "medium" else _C["accent"] if role == "ahead" else _C["muted"]

            row_top = y - 10
            row_bottom = y + row_h - 10
            if is_player:
                c.create_rectangle(8, row_top, w - 8, row_bottom, fill="#071a24", outline=_C["accent"], width=1)
            else:
                c.create_rectangle(8, row_top, 11, row_bottom, fill=border_col, outline="")
                if i % 2:
                    c.create_rectangle(11, row_top, w - 8, row_bottom, fill="#050b12", outline="")
            c.create_line(10, row_bottom, w - 10, row_bottom, fill="#0b1722", width=1)

            x_pos = 18
            x_name = 58
            x_gap = w - 16
            read_x = max(184, w - 118) if w >= 318 else None
            metric_right = (read_x - 12) if read_x is not None else (x_gap - 78)
            sr_x = metric_right
            ir_x = sr_x - max(38, int(42 * scale))
            name_right = max(x_name + 58, ir_x - 8)

            c.create_text(x_pos, y, text=f"P{row.get('position') or '--'}", anchor="w", fill=_C["accent"] if is_player else _C["text"], font=small)
            c.create_text(x_name, y - 7, text=f"#{row.get('car_number') or '--'}", anchor="w", fill=_C["muted"], font=tiny_b)
            try:
                name_chars = max(8, min(20, int((name_right - x_name) / max(5.8, 6.4 * scale))))
            except Exception:
                name_chars = 12
            c.create_text(x_name, y + 6, text=self._clip_text(row.get("name") or "Unknown", name_chars), anchor="w", fill=_C["accent"] if is_player else _C["text"], font=name_font)

            # Inline iRating + SR class box. No titles; no second line.
            ir = row.get("irating")
            ir_text = f"{float(ir)/1000:.1f}k" if isinstance(ir, (int, float)) and ir > 0 else "--"
            c.create_text(ir_x, y + 6, text=ir_text, anchor="e", fill=_C["text"], font=metric_font)
            _draw_sr_box(sr_x, y + 6, row.get("license"))

            if is_player:
                c.create_text(x_gap, y + 5, text="━━━━", anchor="e", fill=_C["accent"], font=small)
            else:
                try:
                    g = float(gap)
                    gap_text = f"{g:+.1f}"
                except Exception:
                    gap_text = "--"
                gap_col = border_col if threat != "none" else _C["text"]
                c.create_text(x_gap, y - 3, text=gap_text, anchor="e", fill=gap_col, font=gap_font)
                closure = row.get("closure_rate")
                try:
                    cr = float(closure)
                    cr_text = f"▲{abs(cr):.2f}/s" if cr > 0.035 else f"▼{abs(cr):.2f}/s" if cr < -0.035 else trend
                    cr_col = _C["threat"] if cr > 0.035 and role == "behind" else _C["green"] if cr < -0.035 else _C["muted"]
                except Exception:
                    cr_text, cr_col = trend, _C["muted"]
                c.create_text(x_gap, y + 16, text=cr_text[:11], anchor="e", fill=cr_col, font=tiny_b)

            if read and not is_player and read_x is not None:
                read_col = self._field_color(read.get("color"), border_col)
                self._draw_small_chip(c, read_x, y + 6, str(read.get("label") or read.get("icon") or "READ")[:9].upper(), fill=read_col, bg="#06101a", outline=read_col, font=tiny_b)

        c.create_text(14, h - 12, text=("TRACK GAP · PRACTICE LIVE" if timing_board else "SORTED BY TRACK GAP"), anchor="w", fill=_C["muted"], font=tiny)
        if w >= 250:
            c.create_text(max(120, w - 116), h - 12, text="● LIVE", anchor="e", fill=_C["green"], font=tiny_b)

    def _draw_radar_asset(self, asset, c, w, h):
        """O23 radar correction.

        Keeps the O20/O21 truth view behavior: cars stay on a clean centerline by
        gap, and only official side/spotter state creates left/right side signals.
        This avoids the O22 visual regression where normal rear cars looked spread
        across the cone as if their lateral position was known.
        """
        pkt = dict(self.radar_packet or {})
        rivals = list(pkt.get("rivals") or [])
        corner = pkt.get("corner_mode") if isinstance(pkt.get("corner_mode"), dict) else None
        mode = str(pkt.get("mode") or ("corner" if corner else "cruise")).lower()
        side_state = pkt.get("side_state") if isinstance(pkt.get("side_state"), dict) else {}
        left_occ = bool(side_state.get("left"))
        right_occ = bool(side_state.get("right"))
        side_active = bool(left_occ or right_occ or mode == "side")
        accent = _C["threat"] if mode in {"corner", "side"} or side_active else _C["accent"]

        scale = max(0.75, min(1.25, min(w / 360.0, h / 360.0)))
        tiny = ("Consolas", max(6, int(8 * scale)))
        small = ("Consolas", max(7, int(9 * scale)), "bold")
        head = ("Segoe UI", max(8, int(10 * scale)), "bold")
        label_font = ("Consolas", max(7, int(8 * scale)), "bold")
        side_font = ("Consolas", max(8, int(10 * scale)), "bold")

        def text_chip(x, y, text, fill=None, font=None, anchor="center", pad_x=4, pad_y=2, bg="#02070d", outline=""):
            fill = fill or _C["text"]
            font = font or tiny
            tid = c.create_text(x, y, text=str(text), anchor=anchor, fill=fill, font=font)
            try:
                bb = c.bbox(tid)
                if bb:
                    rect = c.create_rectangle(bb[0]-pad_x, bb[1]-pad_y, bb[2]+pad_x, bb[3]+pad_y,
                                              fill=bg, outline=outline)
                    c.tag_lower(rect, tid)
            except Exception:
                pass
            return tid

        # Minimal HUD chrome only. No large radar card.
        c.create_line(16, 10, min(w - 42, 126), 10, fill=accent, width=1)
        c.create_line(16, 10, 16, 25, fill=accent, width=1)
        c.create_oval(22, 15, 28, 21, fill=accent, outline="")
        text_chip(34, 18, "VALOR RADAR", fill=accent, font=head, anchor="w", bg="#02070d")
        mode_text = "SIDE" if side_active else "CORNER" if mode == "corner" else "RADAR"
        text_chip(w - 35, 18, mode_text, fill=accent if side_active or mode == "corner" else _C["muted"], font=tiny, anchor="e", bg="#02070d")

        cx, cy = w / 2.0, h / 2.0 + 6
        top = 38
        bottom = h - 34
        if bottom <= top + 72:
            bottom = h - 22
        cone_w_top = max(70, w * 0.35)
        cone_w_mid = max(16, w * 0.075)

        # Cone outlines only. This is a visual frame, not a lateral truth source.
        cone_outline = _C["hair_bright"] if side_active else _C["hair"]
        c.create_polygon(cx - cone_w_top, top, cx + cone_w_top, top, cx + cone_w_mid, cy, cx - cone_w_mid, cy,
                         fill="", outline=cone_outline, width=1)
        c.create_polygon(cx - cone_w_mid, cy, cx + cone_w_mid, cy, cx + cone_w_top, bottom, cx - cone_w_top, bottom,
                         fill="", outline=cone_outline, width=1)
        c.create_line(cx, top, cx, bottom, fill=_C["hair_bright"], dash=(2, 7))
        text_chip(cx, top - 11, "AHEAD", fill=_C["muted"], font=tiny, bg="#02070d")
        text_chip(cx, bottom + 12, "BEHIND", fill=_C["muted"], font=tiny, bg="#02070d")

        # Range lines stay unlabeled because they are visual spacing cues only.
        max_gap = 5.0
        for g in (1, 2, 3, 4):
            frac = (g / max_gap) ** 0.7
            ya = cy - frac * (cy - top - 12)
            yb = cy + frac * (bottom - cy - 12)
            ring_w = 38 + g * max(14, w * 0.050)
            c.create_line(cx - ring_w, ya, cx + ring_w, ya, fill=_C["hair"], dash=(2, 6))
            c.create_line(cx - ring_w, yb, cx + ring_w, yb, fill=_C["hair"], dash=(2, 6))

        def _rival_display(r, fallback="CAR"):
            if isinstance(r, dict):
                try:
                    pos = r.get("position") or r.get("class_position")
                    if pos not in [None, "", 0, "0"]:
                        return f"P{int(pos)}"
                except Exception:
                    pass
                return str(r.get("label") or r.get("position_label") or fallback)[:7]
            return fallback

        def _first_side_rival(side_name):
            side_name = side_name.upper()
            pool = []
            for rr in rivals:
                try:
                    if str(rr.get("role") or "").lower() != "alongside":
                        continue
                    label = str(rr.get("side_label") or "").upper()
                    side_val = float(rr.get("side") or 0.0)
                    if side_name == "LEFT" and (label == "LEFT" or side_val < 0):
                        pool.append(rr)
                    elif side_name == "RIGHT" and (label == "RIGHT" or side_val > 0):
                        pool.append(rr)
                except Exception:
                    pass
            pool.sort(key=lambda rr: float(rr.get("gap_abs_sec") or 99.0))
            return pool[0] if pool else None

        # Player marker.
        c.create_oval(cx - 22, cy - 22, cx + 22, cy + 22, fill="#071a24", outline=_C["accent_dim"], width=1)
        c.create_polygon(cx, cy - 15, cx + 12, cy + 11, cx, cy + 5, cx - 12, cy + 11,
                         fill=_C["accent"], outline=_C["text"], width=1)
        text_chip(cx, cy + 31, "YOU", fill=_C["text"], font=tiny, bg="#02070d")

        # Side indicators appear only when a car is officially alongside.
        side_r = max(9, int(11 * scale))
        side_dx = max(43, min(64, int(w * 0.15)))
        for side_name, occ, sx, arrow in (
            ("LEFT", left_occ, cx - side_dx, "◀"),
            ("RIGHT", right_occ, cx + side_dx, "▶"),
        ):
            if not occ:
                continue
            rr = _first_side_rival(side_name)
            pos_label = _rival_display(rr, "CAR") if rr else "CAR"
            col = _C["threat"]
            pulse = 2.5 + 1.5 * math.sin(time.time() * 7.0)
            c.create_oval(sx - side_r - pulse, cy - side_r - pulse, sx + side_r + pulse, cy + side_r + pulse, outline=col, width=1)
            c.create_oval(sx - side_r, cy - side_r, sx + side_r, cy + side_r, fill=_C["threat_dim"], outline=col, width=2)
            c.create_text(sx, cy, text=arrow, anchor="center", fill=col, font=side_font)
            label_x = sx - side_r - 6 if side_name == "LEFT" else sx + side_r + 6
            anchor = "e" if side_name == "LEFT" else "w"
            text_chip(label_x, cy - 10, pos_label, fill=col, font=small, anchor=anchor, bg="#02070d", outline=_C["threat_dim"])

        def gap_to_y(gap):
            try:
                g = max(-max_gap, min(max_gap, float(gap)))
            except Exception:
                g = 0.0
            t = math.copysign(abs(g / max_gap) ** 0.7, g) if g else 0.0
            return cy + t * ((bottom - top) * 0.43)

        def color_for(r):
            role = str(r.get("role") or "").lower()
            trend = str(r.get("trend") or "stable").lower()
            level = str(r.get("threat_level") or "none").lower()
            if bool(r.get("lapped")):
                return _C["dim"]
            if role == "alongside" or level in {"high", "attack", "defend", "side"} or (role == "behind" and trend == "closing"):
                return _C["threat"]
            if trend in {"closing", "target"}:
                return _C["green"] if role == "ahead" else _C["threat"]
            if trend in {"falling", "pulling"}:
                return _C["green"]
            return _C["muted"]

        # Draw validated nearby rivals as a clean relative line. Do not treat side
        # estimate as real lateral position. Only official side state uses side pips.
        # O24: Keep the center radar readable: max 2 ahead and 2 behind. Only the
        # closest car ahead and closest car behind get text labels/gaps. The second
        # car in either direction is an unlabeled context marker.
        ahead = []
        behind = []
        for rr in rivals:
            try:
                gap_val = float(rr.get("gap_signed_sec", 0.0) or 0.0)
            except Exception:
                continue
            role_val = str(rr.get("role") or "").lower()
            if role_val == "alongside":
                # Alongside truth is represented by the official side pips, not by
                # a guessed centerline gap icon.
                continue
            if abs(gap_val) > 5.25:
                continue
            if gap_val < -0.05 or role_val == "ahead":
                ahead.append(rr)
            elif gap_val > 0.05 or role_val == "behind":
                behind.append(rr)

        ahead.sort(key=lambda rr: abs(float(rr.get("gap_signed_sec", 99.0) or 99.0)))
        behind.sort(key=lambda rr: abs(float(rr.get("gap_signed_sec", 99.0) or 99.0)))
        closest_ahead_id = id(ahead[0]) if ahead else None
        closest_behind_id = id(behind[0]) if behind else None
        visible = list(ahead[:2]) + list(behind[:2])
        visible.sort(key=lambda rr: float(rr.get("gap_signed_sec", 0.0) or 0.0))

        used_slots = {}
        for r in visible:
            try:
                gap = float(r.get("gap_signed_sec", 0.0) or 0.0)
            except Exception:
                gap = 0.0
            role = str(r.get("role") or "").lower()
            y = gap_to_y(gap)
            slot = int(round(y / max(15, 18 * scale)))
            offset_i = used_slots.get(slot, 0)
            used_slots[slot] = offset_i + 1
            # Very small de-overlap only; still reads as a centerline radar, not
            # invented left/right track position.
            x = cx
            if offset_i:
                x += (10 if offset_i % 2 else -10) * scale
            color = color_for(r)
            level = str(r.get("threat_level") or "none").lower()
            label = _rival_display(r)
            gap_txt = (("+" if gap > 0 else "") + f"{gap:.1f}")
            tire = str(r.get("stint_label") or "").upper()[:10]
            should_label = id(r) in {closest_ahead_id, closest_behind_id}

            radius = max(8, int((10 if should_label else 8) * scale))
            if level in {"high", "attack", "defend", "side"} and should_label:
                pulse = 3.5 + 1.5 * math.sin(time.time() * 6.0)
                c.create_oval(x - radius - pulse, y - radius - pulse, x + radius + pulse, y + radius + pulse,
                              outline=color, width=1)
            dash = (2, 3) if tire in {"LONG", "OLD", "PACE DROP"} else None
            line_w = 2 if should_label else 1
            c.create_oval(x - radius, y - radius, x + radius, y + radius, outline=color, width=line_w, dash=dash or ())
            c.create_polygon(x, y - radius * 0.58, x + radius * 0.45, y + radius * 0.35, x, y + radius * 0.10, x - radius * 0.45, y + radius * 0.35,
                             fill=color, outline="")
            if should_label and r.get("attack_turn") and level in {"high", "attack", "defend", "side"}:
                c.create_polygon(x, y - radius - 4, x - 4, y - radius - 12, x + 4, y - radius - 12,
                                 fill=color, outline="")

            if should_label:
                text_chip(x, y + radius + 9, label, fill=color, font=label_font, bg="#02070d")
                text_chip(x, y + radius + 21, gap_txt, fill=_C["muted"], font=tiny, bg="#02070d")

        # Minimal footer. Detailed defend/attack information lives in BATTLE.
        summary = str(side_state.get("callout") or pkt.get("summary") or "")[:28]
        if side_active and summary:
            text_chip(16, h - 16, summary, anchor="w", fill=_C["threat"], font=tiny, bg="#02070d")
        elif corner and w >= 290:
            text_chip(w - 16, h - 16, "BATTLE BOX →", anchor="e", fill=_C["amber"], font=tiny, bg="#02070d")

    def _draw_steer_asset(self, asset, c, w, h):
        """Standalone steering chase overlay.

        Narrow HUD intended to sit above the physical wheel. It mirrors Aura's
        steering language: purple is live baseline wheel angle, white is driver
        wheel angle. A quiet brake ribbon/rail glow shows upcoming and active
        brake demand without turning this into another full brake-coach panel.
        """
        aura = dict(self.aura_packet or {})
        steer = dict(self.steer_packet or {}) if isinstance(getattr(self, "steer_packet", None), dict) else {}
        pkt = dict(aura)
        pkt.update(steer)
        controls = {}
        try:
            controls.update(aura.get("controls") if isinstance(aura.get("controls"), dict) else {})
            controls.update(steer.get("controls") if isinstance(steer.get("controls"), dict) else {})
        except Exception:
            controls = pkt.get("controls") if isinstance(pkt.get("controls"), dict) else {}
        coach = self.coach_packet if isinstance(getattr(self, "coach_packet", None), dict) else {}

        scale = max(0.72, min(1.35, min(w / 560.0, h / 96.0)))
        left = 18 * scale
        right = w - 18 * scale
        cx = w / 2.0
        rail_w = max(90.0, (right - left) * 0.78)
        x_min = cx - rail_w / 2.0
        x_max = cx + rail_w / 2.0
        y_base = h * 0.36
        y_user = h * 0.60
        baseline_col = _C.get("purple", "#c87bff")
        baseline_dim = _C.get("purple_dim", "#231238")
        accent = _C.get("accent", "#5DE2FF")

        def _num(value, default=0.0):
            try:
                if value in [None, "", "--", "Unknown", "Unavailable"]:
                    return float(default)
                return float(value)
            except Exception:
                return float(default)

        def _has_num(value):
            try:
                if value in [None, "", "--", "Unknown", "Unavailable"]:
                    return False
                float(value)
                return True
            except Exception:
                return False

        def _clamp(v, lo, hi):
            return max(float(lo), min(float(hi), float(v)))

        def _dim(color):
            text = str(color or "").lower()
            if "ff40" in text or "ff2d" in text:
                return "#220610"
            if "ffb8" in text:
                return "#211605"
            if "00ff" in text:
                return "#03170f"
            if "c87bff" in text or "a78bfa" in text:
                return "#150721"
            return "#031017"

        def _steer_degrees(value, unit_hint="unknown"):
            raw = _num(value, 0.0)
            unit = str(unit_hint or "unknown").strip().lower()
            if unit.startswith("deg"):
                deg = raw
            elif unit.startswith("norm"):
                deg = raw * 180.0
            elif unit.startswith("rad"):
                deg = math.degrees(raw)
            else:
                deg = math.degrees(raw) if abs(raw) <= 6.5 else raw
            return _clamp(deg, -540.0, 540.0)

        def _steer_norm(value, unit_hint="unknown"):
            # Same convention as Aura: left input moves left, right input moves right.
            deg = _steer_degrees(value, unit_hint)
            return -_clamp(deg / 180.0, -1.0, 1.0)

        def _rail_y(x, y_mid):
            # Slight cockpit-arc shape; center sits a touch lower than the edges.
            t = ((float(x) - cx) / max(1.0, rail_w / 2.0))
            return float(y_mid) + (1.0 - min(1.0, abs(t))) * 5.0 * scale

        def _curve_points(y_mid, x1=None, x2=None, steps=34):
            x1 = x_min if x1 is None else max(x_min, min(x_max, x1))
            x2 = x_max if x2 is None else max(x_min, min(x_max, x2))
            if x2 < x1:
                x1, x2 = x2, x1
            pts = []
            for i in range(max(2, int(steps))):
                t = i / float(max(1, int(steps) - 1))
                x = x1 + (x2 - x1) * t
                pts.extend([x, _rail_y(x, y_mid)])
            return pts

        def _trace_segment(x, y_mid, half_width, color, width, glow=True):
            x1 = _clamp(x - half_width, x_min, x_max)
            x2 = _clamp(x + half_width, x_min, x_max)
            if glow:
                c.create_line(*_curve_points(y_mid, x1, x2, 12), fill=_dim(color), width=max(1, int(width + 6)), smooth=True, capstyle="round")
                c.create_line(*_curve_points(y_mid, x1, x2, 12), fill=self._hex_with_dim(color), width=max(1, int(width + 2)), smooth=True, capstyle="round")
            c.create_line(*_curve_points(y_mid, x1, x2, 12), fill=color, width=max(1, int(width)), smooth=True, capstyle="round")

        def _pointer(x, y_mid, color, size=7):
            y = _rail_y(x, y_mid)
            c.create_polygon(
                x, y - size,
                x + size * 0.72, y + size * 0.62,
                x - size * 0.72, y + size * 0.62,
                fill=color,
                outline="",
            )

        def _shadow_text(x, y, text, fill, font, anchor="center"):
            if not text:
                return
            for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                c.create_text(x + ox, y + oy, text=text, fill="#010407", font=font, anchor=anchor)
            c.create_text(x, y, text=text, fill=fill, font=font, anchor=anchor)

        # Pull steering from Aura controls; this keeps the standalone overlay
        # using the same proven baseline sampler as Aura.
        driver_raw = controls.get("steering", 0.0)
        baseline_raw = controls.get("baseline_steering_deg", controls.get("baseline_steering", None))
        baseline_unit = "degrees" if controls.get("baseline_steering_deg") not in [None, "", "--", "Unknown", "Unavailable"] else str(controls.get("baseline_steering_unit") or "unknown")
        baseline_valid = _has_num(baseline_raw) and bool(controls.get("baseline_steering_valid", True))
        driver_norm = _steer_norm(driver_raw, "radians")
        baseline_norm = _steer_norm(baseline_raw, baseline_unit) if baseline_valid else 0.0
        x_driver = cx + driver_norm * (rail_w / 2.0)
        x_base = cx + baseline_norm * (rail_w / 2.0)

        live_brake = _clamp(_num(controls.get("brake_pct"), 0.0), 0.0, 100.0)
        base_brake = _clamp(_num(controls.get("baseline_brake_pct", controls.get("target_brake_pct", coach.get("target_brake_pct", 0.0))), 0.0), 0.0, 100.0)
        upcoming_brake = _clamp(_num(controls.get("upcoming_peak_brake_pct", controls.get("peak_brake_pct", coach.get("target_brake_pct", base_brake))), 0.0), 0.0, 100.0)
        ttb = controls.get("brake_marker_time_sec", controls.get("time_to_brake_sec", coach.get("time_to_brake_sec")))
        dist = controls.get("brake_marker_distance_m", controls.get("distance_to_brake_m", coach.get("distance_to_brake_m")))
        phase = str(controls.get("phase") or coach.get("phase") or "").lower()
        braking_now = live_brake > 2.0 or base_brake > 2.0 or phase in {"brake", "trail", "entry", "rotation"}
        armed = bool(upcoming_brake >= 8.0 and (not _has_num(ttb) or _num(ttb, 9.0) <= 5.0 or (_has_num(dist) and _num(dist, 999.0) <= 220.0)))
        brake_col = _C["red"] if braking_now else _C["amber"] if armed else _C["hair_bright"]

        # Transparent HUD rails.
        c.create_line(*_curve_points(y_base), fill=baseline_dim if not armed else _dim(brake_col), width=max(2, int(3 * scale)), smooth=True, capstyle="round")
        c.create_line(*_curve_points(y_user), fill=_C["hair_bright"], width=max(2, int(2 * scale)), smooth=True, capstyle="round")
        c.create_line(cx, y_base - 16 * scale, cx, y_user + 14 * scale, fill=self._hex_with_dim(accent), width=1)
        for pct in (-1.0, -0.5, 0.0, 0.5, 1.0):
            x = cx + pct * (rail_w / 2.0)
            c.create_line(x, _rail_y(x, y_base) - 4 * scale, x, _rail_y(x, y_user) + 4 * scale, fill=_C["hair"], width=1)

        # Brake pressure ruler / graph: the steering overlay doubles as a compact
        # brake-placement ruler. 0-100 is drawn inside the trace area, the armed
        # brake target highlights in amber, and the active/trailing baseline
        # pressure bleeds from deep red down to a faded red as target brake goes
        # toward zero.
        def _hex_to_rgb(color, fallback=(255, 64, 96)):
            try:
                txt = str(color or "").strip().lstrip("#")
                if len(txt) == 3:
                    txt = "".join(ch * 2 for ch in txt)
                return tuple(int(txt[i:i+2], 16) for i in (0, 2, 4))
            except Exception:
                return tuple(fallback)

        def _rgb_to_hex(rgb):
            try:
                r, g, b = [max(0, min(255, int(v))) for v in rgb]
                return f"#{r:02x}{g:02x}{b:02x}"
            except Exception:
                return "#ff4060"

        def _blend_hex(a, b, t):
            t = _clamp(t, 0.0, 1.0)
            ar, ag, ab = _hex_to_rgb(a)
            br, bg, bb = _hex_to_rgb(b)
            return _rgb_to_hex((ar + (br-ar)*t, ag + (bg-ag)*t, ab + (bb-ab)*t))

        def _pct_x(pct):
            return x_min + rail_w * _clamp(float(pct) / 100.0, 0.0, 1.0)

        graph_y = h * 0.505
        graph_h = max(12.0 * scale, min(21.0 * scale, h * 0.22))
        graph_top = graph_y - graph_h / 2.0
        graph_bot = graph_y + graph_h / 2.0
        graph_mid = graph_y
        ruler_font = ("Consolas", max(5, int(6 * scale)), "bold")
        pct_font = ("Consolas", max(8, int(10 * scale)), "bold")

        c.create_rectangle(x_min, graph_top, x_max, graph_bot, fill="#03070c", outline=_C["hair"], width=1)
        c.create_line(x_min, graph_mid, x_max, graph_mid, fill=_C["hair_bright"], width=1)
        for pct in (0, 25, 50, 75, 100):
            x = _pct_x(pct)
            major = pct in (0, 50, 100)
            tick_top = graph_top - (2 * scale if major else 0)
            tick_bot = graph_bot + (2 * scale if major else 0)
            c.create_line(x, tick_top, x, tick_bot, fill=_C["hair_bright"] if major else _C["hair"], width=1)
            c.create_text(x, graph_bot + 7 * scale, text=str(pct), fill=_C["muted"] if major else _C["dim"], font=ruler_font)

        peak_pressure = _clamp(max(upcoming_brake, base_brake), 0.0, 100.0)

        # Approach fill timing: before the braking zone, the amber highlighter
        # does NOT jump straight to the peak target. It grows toward the fixed
        # PEAK marker as the brake marker approaches. When the amber fill reaches
        # the PEAK marker, that is the visual "brake now" moment. Once baseline
        # brake becomes active, the graph switches to the red trail-down language.
        approach_progress = 0.0
        if armed and not braking_now:
            if _has_num(ttb):
                t = max(0.0, _num(ttb, 0.0))
                lead_sec = 4.0
                approach_progress = 1.0 if t <= 0.12 else (1.0 - _clamp(t / lead_sec, 0.0, 1.0))
            elif _has_num(dist):
                d = max(0.0, _num(dist, 0.0))
                lead_m = 220.0
                approach_progress = 1.0 if d <= 8.0 else (1.0 - _clamp(d / lead_m, 0.0, 1.0))
            else:
                # Last-resort armed state when no distance/time marker is present:
                # show a small amber pre-fill, but do not pretend we know the exact
                # countdown to the marker.
                approach_progress = 0.22
            approach_progress = _clamp(approach_progress, 0.0, 1.0)

        active_pressure = base_brake if braking_now else (peak_pressure * approach_progress)
        active_pressure = _clamp(active_pressure, 0.0, 100.0)
        if armed or braking_now or active_pressure >= 1.0 or peak_pressure >= 8.0:
            fill_x = _pct_x(active_pressure)
            peak_x = _pct_x(peak_pressure)
            if braking_now:
                # Deep red at high brake, progressively faded as baseline trails away.
                fill_color = _blend_hex("#7a1624", "#ff2d55", active_pressure / 100.0)
                fill_dim = _blend_hex("#18050a", "#4a0816", active_pressure / 100.0)
            else:
                fill_color = _C["amber"]
                fill_dim = "#2a1c05"

            # Transparent highlighter fill. In approach mode this grows toward the
            # peak marker; during the active brake zone it becomes the live target
            # brake/trail fill.
            if fill_x > x_min + 2:
                c.create_rectangle(x_min, graph_top + 1, fill_x, graph_bot - 1, fill=fill_dim, outline="")
                try:
                    c.create_rectangle(x_min, graph_top + 1, fill_x, graph_bot - 1, fill=fill_color, outline="", stipple="gray50")
                except Exception:
                    pass
                c.create_line(x_min, graph_mid, fill_x, graph_mid, fill=fill_color, width=max(4, int(5 * scale)), capstyle="round")

            # Peak marker stays visible. Before the zone, the amber fill chasing
            # this marker is the brake-timing animation. During trail, it remains
            # as the max brake reference that started the phase.
            if peak_pressure >= 2.0:
                c.create_line(peak_x, graph_top - 7 * scale, peak_x, graph_bot + 7 * scale, fill=_C["amber"], width=max(1, int(2 * scale)))
                peak_txt = f"PEAK {peak_pressure:.0f}%"
                text_w = tkfont.Font(font=pct_font).measure(peak_txt)
                label_x = _clamp(peak_x + 8 * scale + text_w / 2.0, x_min + text_w / 2.0, x_max - text_w / 2.0)
                c.create_rectangle(label_x - text_w/2 - 4*scale, graph_top - 20*scale, label_x + text_w/2 + 4*scale, graph_top - 6*scale, fill="#050a10", outline=_dim(_C["amber"]), width=1)
                c.create_text(label_x, graph_top - 13*scale, text=peak_txt, fill=_C["amber"], font=pct_font)

            # Current target/fill edge label. Before the marker, show timing intent
            # instead of implying the driver should already be at that brake pct.
            if active_pressure >= 1.0:
                if braking_now:
                    pct_txt = f"{active_pressure:.0f}%"
                elif approach_progress >= 0.985:
                    pct_txt = "BRAKE"
                elif _has_num(ttb):
                    pct_txt = f"{max(0.0, _num(ttb, 0.0)):.1f}s"
                elif _has_num(dist):
                    pct_txt = f"{max(0.0, _num(dist, 0.0)):.0f}m"
                else:
                    pct_txt = "ARM"
                edge_x = _clamp(fill_x + 15 * scale, x_min + 18 * scale, x_max - 18 * scale)
                c.create_text(edge_x, graph_mid, text=pct_txt, fill=fill_color, font=pct_font)

            # Live brake reference: a thin white ruler marker under the graph.
            live_x = _pct_x(live_brake)
            if live_brake > 1.0:
                c.create_line(live_x, graph_bot + 4 * scale, live_x, graph_bot + 13 * scale, fill=_C["text"], width=max(1, int(2 * scale)))
                c.create_text(live_x, graph_bot + 20 * scale, text=f"YOU {live_brake:.0f}%", fill=_C["text"], font=ruler_font)

        # Baseline/user traces. Trace size subtly grows in braking zones because
        # that is where steering/brake blending matters most.
        trace_hw = max(15.0, 22.0 * scale)
        base_width = max(6, int((8 + min(5.0, base_brake / 20.0)) * scale))
        if baseline_valid:
            _trace_segment(x_base, y_base, trace_hw, baseline_col, base_width, glow=True)
            _pointer(x_base, y_base, baseline_col, max(7, int(8 * scale)))
        else:
            _trace_segment(cx, y_base, max(7.0, 9.0 * scale), baseline_dim, max(3, int(4 * scale)), glow=False)
        _trace_segment(x_driver, y_user, trace_hw, _C["text"], max(5, int(6 * scale)), glow=False)
        _pointer(x_driver, y_user, _C["text"], max(7, int(8 * scale)))

        # Minimal labels / brake marker chip.
        label_font = ("Consolas", max(7, int(8 * scale)), "bold")
        small_font = ("Consolas", max(6, int(7 * scale)), "bold")
        _shadow_text(left, 9 * scale, "STEERING TRACE", accent, label_font, anchor="w")
        _shadow_text(right, 9 * scale, "BASE", baseline_col, small_font, anchor="e")
        _shadow_text(right, 27 * scale, "YOU", _C["text"], small_font, anchor="e")

        if armed or braking_now:
            if _has_num(ttb):
                t = max(0.0, _num(ttb, 0.0))
                brake_txt = "BRAKE NOW" if t <= 0.12 else f"BRAKE {t:.1f}s"
            elif _has_num(dist):
                brake_txt = f"BRAKE {_num(dist, 0.0):.0f}m"
            else:
                brake_txt = "BRAKE ARMED"
            chip_x = cx
            chip_y = h - 12 * scale
            chip_w = max(116 * scale, tkfont.Font(font=small_font).measure(brake_txt) + 20 * scale)
            c.create_rectangle(chip_x-chip_w/2, chip_y-9*scale, chip_x+chip_w/2, chip_y+9*scale,
                               fill="#050b12", outline=_dim(brake_col), width=1)
            c.create_text(chip_x, chip_y, text=brake_txt, fill=brake_col, font=small_font)

    def _draw_aura_asset(self, asset, c, w, h):
        """Valor Aura — pure 360 awareness HUD.

        No track map. No 3D road. The center is the driver marker, the ring shows
        nearby cars in driver-relative space, the top steering chase gauge shows
        purple baseline steering from the loaded baseline dataframe, and the
        compact center hints show upcoming brake/gear/marker timing.
        """
        pkt = dict(self.aura_packet or {})
        controls = pkt.get("controls") if isinstance(pkt.get("controls"), dict) else {}
        side_state = pkt.get("side_state") if isinstance(pkt.get("side_state"), dict) else {}
        cars = [r for r in (pkt.get("cars") or []) if isinstance(r, dict)]

        now = time.time()
        pulse = 0.5 + 0.5 * math.sin(now * 3.0)
        scale = max(0.74, min(1.32, min(w, h) / 400.0))
        cx, cy = w / 2.0, h / 2.0 + 4 * scale
        outer = max(86.0, min(w, h) * 0.335)
        mid = outer * 0.66
        accent = _C["accent"]
        baseline_col = _C.get("purple", "#c87bff")
        baseline_dim = _C.get("purple_dim", "#231238")

        def _num(value, default=0.0):
            try:
                if value in [None, "", "--", "Unknown", "Unavailable"]:
                    return float(default)
                return float(value)
            except Exception:
                return float(default)

        def _has_num(value):
            try:
                if value in [None, "", "--", "Unknown", "Unavailable"]:
                    return False
                float(value)
                return True
            except Exception:
                return False

        def _clamp(v, lo, hi):
            return max(float(lo), min(float(hi), float(v)))

        def _dim(color):
            text = str(color or "").lower()
            if "ff40" in text or "ff2d" in text:
                return "#230611"
            if "ffb8" in text:
                return "#201404"
            if "00ff" in text or "5de" in text:
                return "#031017"
            if "c87bff" in text or "a78bfa" in text:
                return "#140720"
            return "#031017"

        def _tag_fill(color):
            text = str(color or "").lower()
            if "ff40" in text or "ff2d" in text:
                return "#1b050b"
            if "ffb8" in text:
                return "#171104"
            if "c87bff" in text or "a78bfa" in text:
                return "#13071e"
            if "00ff" in text or "5de" in text:
                return "#041116"
            return "#061018"

        def _steer_degrees(value, unit_hint="unknown"):
            raw = _num(value, 0.0)
            unit = str(unit_hint or "unknown").strip().lower()
            if unit.startswith("deg"):
                deg = raw
            elif unit.startswith("norm"):
                deg = raw * 180.0
            elif unit.startswith("rad"):
                deg = math.degrees(raw)
            else:
                deg = math.degrees(raw) if abs(raw) <= 6.5 else raw
            return _clamp(deg, -540.0, 540.0)

        def _steer_display_angle(value, unit_hint="unknown"):
            deg = _steer_degrees(value, unit_hint)
            # Use the driver's visual convention directly: left steering moves
            # the top trace left, right steering moves it right. Baseline and
            # live steering share the same convention so the white trace can
            # chase the purple target without reversal.
            # iRacing/Garage61 sign convention is opposite the Aura top gauge.
            # Visual rule: left steering must move the trace left, right steering
            # must move it right. Invert once here for both live and baseline.
            return -_clamp(deg / 180.0, -1.0, 1.0) * 115.0

        def _arc_start(display_angle, span):
            return 90.0 - float(display_angle) - float(span) / 2.0

        def polar(cx0, cy0, r, deg):
            a = math.radians(float(deg) - 90.0)
            return cx0 + math.cos(a) * r, cy0 + math.sin(a) * r

        def draw_arc(cx0, cy0, r, center_angle, span, color, width=2, glow=True):
            span = max(5.0, float(span or 0.0))
            if glow:
                c.create_arc(cx0-r-5, cy0-r-5, cx0+r+5, cy0+r+5,
                             start=_arc_start(center_angle, span), extent=span,
                             style="arc", outline=_dim(color), width=max(1, int(width + 2)))
                c.create_arc(cx0-r-2, cy0-r-2, cx0+r+2, cy0+r+2,
                             start=_arc_start(center_angle, span), extent=span,
                             style="arc", outline=self._hex_with_dim(color), width=max(1, int(width)))
            c.create_arc(cx0-r, cy0-r, cx0+r, cy0+r,
                         start=_arc_start(center_angle, span), extent=span,
                         style="arc", outline=color, width=max(1, int(width)))

        def draw_pointer(cx0, cy0, r, display_angle, color, size=7):
            x, y = polar(cx0, cy0, r, display_angle)
            a = math.radians(display_angle - 90.0)
            tx, ty = -math.sin(a), math.cos(a)
            rx, ry = math.cos(a), math.sin(a)
            pts = [
                x + rx * size, y + ry * size,
                x - rx * size * 0.75 + tx * size * 0.72, y - ry * size * 0.75 + ty * size * 0.72,
                x - rx * size * 0.75 - tx * size * 0.72, y - ry * size * 0.75 - ty * size * 0.72,
            ]
            c.create_polygon(*pts, fill=color, outline="")

        def draw_shadow_text(tx, ty, text, fill, font, anchor="center"):
            if not text:
                return
            for ox, oy in ((-1,0),(1,0),(0,-1),(0,1),(-1,-1),(1,1)):
                c.create_text(tx + ox, ty + oy, text=text, fill="#010407", font=font, anchor=anchor)
            c.create_text(tx, ty, text=text, fill=fill, font=font, anchor=anchor)

        def draw_glow_text(tx, ty, text, fill, glow, font, anchor="center"):
            """Small HUD text with a readable color halo.

            Used for Aura micro labels that sit over the center arrow/telemetry.
            Keep it text-only so Aura stays borderless, but add enough glow to
            make brake/gear hints readable against the sim windshield.
            """
            if not text:
                return
            dim = _dim(glow)
            for ox, oy in ((-3,0),(3,0),(0,-3),(0,3),(-2,-2),(2,-2),(-2,2),(2,2)):
                c.create_text(tx + ox, ty + oy, text=text, fill=dim, font=font, anchor=anchor)
            for ox, oy in ((-1,0),(1,0),(0,-1),(0,1),(-1,-1),(1,1)):
                c.create_text(tx + ox, ty + oy, text=text, fill="#010407", font=font, anchor=anchor)
            c.create_text(tx, ty, text=text, fill=fill, font=font, anchor=anchor)

        # Borderless transparent HUD shell: only the radar geometry, no panel/map.
        for r, col, wid, dash in (
            (outer, self._hex_with_dim(accent), 1, None),
            (mid, _C["hair_bright"], 1, (3, 10)),
            (outer * 0.38, _C["hair"], 1, (2, 8)),
        ):
            c.create_oval(cx-r, cy-r, cx+r, cy+r, outline=col, width=wid, dash=dash)
        # Crosshair ticks, not labels.
        for ang in (0, 90, 180, 270):
            x1, y1 = polar(cx, cy, outer * 0.90, ang)
            x2, y2 = polar(cx, cy, outer * 1.00, ang)
            c.create_line(x1, y1, x2, y2, fill=self._hex_with_dim(accent), width=1)

        # Top steering chase gauge: two equal live traces.
        driver_raw = controls.get("steering", 0.0)
        baseline_raw = controls.get("baseline_steering_deg", controls.get("baseline_steering", None))
        baseline_unit = "degrees" if controls.get("baseline_steering_deg") not in [None, "", "--", "Unknown", "Unavailable"] else str(controls.get("baseline_steering_unit") or "unknown")
        # Treat a numeric baseline steering value as valid even if an older packet
        # forgot to set the boolean. This prevents the purple trace from silently
        # disappearing when the sampler is working.
        baseline_valid = _has_num(baseline_raw) and bool(controls.get("baseline_steering_valid", True))
        driver_angle = _steer_display_angle(driver_raw, "radians")
        baseline_angle = _steer_display_angle(baseline_raw, baseline_unit) if baseline_valid else None
        steer_span = max(12.0, 23.0 * scale)
        base_r = outer + 18 * scale
        user_r = outer + 34 * scale
        # Static rails across the top sweep so the driver can chase purple with white.
        c.create_arc(cx-base_r, cy-base_r, cx+base_r, cy+base_r, start=90-115, extent=230, style="arc", outline=baseline_dim, width=1)
        c.create_arc(cx-user_r, cy-user_r, cx+user_r, cy+user_r, start=90-115, extent=230, style="arc", outline=_C["hair_bright"], width=1)
        if baseline_valid:
            # Purple baseline trace uses the same top-gauge language as the white
            # driver trace. It is the live baseline wheel angle at this lap pct.
            draw_arc(cx, cy, base_r, baseline_angle, max(14.0, steer_span), baseline_col, width=max(8, int(9 * scale)), glow=True)
            draw_pointer(cx, cy, base_r, baseline_angle, baseline_col, size=max(8, int(9 * scale)))
            bx1, by1 = polar(cx, cy, base_r - 11 * scale, baseline_angle)
            bx2, by2 = polar(cx, cy, base_r + 11 * scale, baseline_angle)
            c.create_line(bx1, by1, bx2, by2, fill=baseline_col, width=max(3, int(4 * scale)))
        else:
            # Very faint purple rail only; no fake target value.
            c.create_arc(cx-base_r, cy-base_r, cx+base_r, cy+base_r, start=90-8, extent=16, style="arc", outline=baseline_dim, width=max(2, int(3 * scale)))
        draw_arc(cx, cy, user_r, driver_angle, steer_span, _C["text"], width=max(5, int(6 * scale)), glow=False)
        draw_pointer(cx, cy, user_r, driver_angle, _C["text"], size=max(7, int(8 * scale)))
        ux1, uy1 = polar(cx, cy, user_r - 11 * scale, driver_angle)
        ux2, uy2 = polar(cx, cy, user_r + 11 * scale, driver_angle)
        c.create_line(ux1, uy1, ux2, uy2, fill=_C["text"], width=max(3, int(4 * scale)))

        # Inner pedal chase gauges. Colored outer arcs are baseline/target
        # brake/throttle; bright inner arcs are the driver's live inputs. No
        # labels or side bars — just match the white input against the colored
        # baseline shape.
        brake = _clamp(_num(controls.get("brake_pct"), 0.0), 0.0, 100.0)
        throttle = _clamp(_num(controls.get("throttle_pct"), 0.0), 0.0, 100.0)
        baseline_brake = _clamp(_num(controls.get("baseline_brake_pct", controls.get("target_brake_pct", 0.0)), 0.0), 0.0, 100.0)
        baseline_throttle = _clamp(_num(controls.get("baseline_throttle_pct", controls.get("target_throttle_pct", 100.0)), 100.0), 0.0, 100.0)

        def draw_pedal_pair(center_angle, value_live, value_base, color, reverse=False):
            max_span = 74.0
            rail_r_base = outer * 0.76
            rail_r_live = outer * 0.64
            start_angle = _arc_start(center_angle, max_span)
            rail_start = start_angle + (max_span if reverse else 0.0)
            rail_extent = -max_span if reverse else max_span
            c.create_arc(cx-rail_r_base, cy-rail_r_base, cx+rail_r_base, cy+rail_r_base,
                         start=rail_start, extent=rail_extent,
                         style="arc", outline=_dim(color), width=max(1, int(2 * scale)))
            c.create_arc(cx-rail_r_live, cy-rail_r_live, cx+rail_r_live, cy+rail_r_live,
                         start=rail_start, extent=rail_extent,
                         style="arc", outline=_C["hair"], width=max(1, int(2 * scale)))
            # Fill/empty from the bottom end of the gauge. Brake uses the
            # reverse direction so it fills from the same visual bottom anchor
            # as throttle instead of growing backward from the top.
            base_extent = max_span * (value_base / 100.0)
            live_extent = max_span * (value_live / 100.0)
            base_extent = -base_extent if reverse else base_extent
            live_extent = -live_extent if reverse else live_extent
            if value_base > 1.0:
                c.create_arc(cx-rail_r_base, cy-rail_r_base, cx+rail_r_base, cy+rail_r_base,
                             start=rail_start, extent=base_extent if abs(base_extent) >= 5.0 else (-5.0 if reverse else 5.0), style="arc",
                             outline=color, width=max(5, int(6 * scale)))
            if value_live > 1.0:
                c.create_arc(cx-rail_r_live, cy-rail_r_live, cx+rail_r_live, cy+rail_r_live,
                             start=rail_start, extent=live_extent if abs(live_extent) >= 5.0 else (-5.0 if reverse else 5.0), style="arc",
                             outline=_C["text"], width=max(4, int(5 * scale)))

        draw_pedal_pair(225.0, brake, baseline_brake, _C["red"], reverse=True)
        draw_pedal_pair(135.0, throttle, baseline_throttle, _C["green"], reverse=False)

        # Center driver arrow only.
        battle_mode = bool(side_state.get("left") or side_state.get("right") or str(pkt.get("mode") or "").lower() in {"side", "defend", "attack"})
        core_glow = _C["threat"] if battle_mode else _C["green"] if throttle > 65 and brake < 4 else _C["red"] if brake > 12 else accent
        car_len = max(23, int(28 * scale))
        car_w = max(13, int(16 * scale))
        c.create_polygon(cx, cy-car_len, cx+car_w, cy+car_len*0.58, cx, cy+car_len*0.28, cx-car_w, cy+car_len*0.58,
                         fill="", outline=_dim(core_glow), width=6)
        c.create_polygon(cx, cy-car_len, cx+car_w, cy+car_len*0.58, cx, cy+car_len*0.28, cx-car_w, cy+car_len*0.58,
                         fill="#031217", outline=core_glow, width=max(2, int(2 * scale)))
        c.create_polygon(cx, cy-car_len*0.48, cx+car_w*0.45, cy+car_len*0.26, cx, cy+car_len*0.14, cx-car_w*0.45, cy+car_len*0.26,
                         fill=core_glow, outline="")

        # Aura all-in-one micro hints: upcoming baseline brake demand, target
        # gear, and a compact brake-marker countdown. Keep these grey/quiet so
        # they support the center arrow without turning the HUD into another box.
        upcoming_brake = controls.get("upcoming_peak_brake_pct", controls.get("peak_brake_pct", controls.get("target_brake_pct", None)))
        upcoming_gear = controls.get("upcoming_gear", controls.get("target_gear", None))
        marker_time = controls.get("brake_marker_time_sec", controls.get("time_to_brake_sec", None))
        marker_dist = controls.get("brake_marker_distance_m", controls.get("distance_to_brake_m", None))
        marker_required = bool(controls.get("brake_marker_required", _num(upcoming_brake, 0.0) >= 8.0))
        hint_font = ("Consolas", max(8, int(9 * scale)), "bold")
        hint_fill = _C["muted"]
        hint_dim = _C["dim"]
        if _has_num(upcoming_brake):
            brake_txt = f"B : {_clamp(_num(upcoming_brake), 0, 100):.0f}%"
        else:
            brake_txt = "B : --"
        if _has_num(upcoming_gear) and int(_num(upcoming_gear, 0)) != 0:
            gear_txt = f"G : {int(_num(upcoming_gear, 0))}"
        else:
            gear_txt = "G : --"
        # Slight color-coded glow for readability: brake demand reads red,
        # gear/drive hint reads green. Keep the text compact around the driver
        # arrow so Aura still feels like a windshield HUD, not a box.
        brake_label_col = _C["red"] if _has_num(upcoming_brake) and _num(upcoming_brake, 0.0) >= 4.0 else _C["muted"]
        gear_label_col = _C["green"] if _has_num(upcoming_gear) and int(_num(upcoming_gear, 0)) != 0 else _C["muted"]
        draw_glow_text(cx - car_w - 30 * scale, cy + 2 * scale, brake_txt, brake_label_col, _C["red"], hint_font, anchor="e")
        draw_glow_text(cx + car_w + 30 * scale, cy + 2 * scale, gear_txt, gear_label_col, _C["green"], hint_font, anchor="w")

        if marker_required:
            # Nudge the brake timer up/right so it does not sit directly on top
            # of the brake telemetry arc.
            timer_x = cx - outer * 0.37
            timer_y = cy + outer * 0.30
            timer_r = max(14.0, 17.0 * scale)
            if _has_num(marker_time):
                tsec = max(0.0, _num(marker_time, 0.0))
                if tsec <= 0.12:
                    timer_txt = "NOW"
                    timer_col = _C["red"]
                else:
                    timer_txt = f"{tsec:.1f}s" if tsec < 10.0 else f"{tsec:.0f}s"
                    timer_col = _C["amber"] if tsec <= 1.5 else _C["muted"]
                timer_norm = _clamp(tsec / 3.0, 0.0, 1.0)
            else:
                timer_txt = "--"
                timer_col = _C["muted"]
                timer_norm = 0.0
            c.create_oval(timer_x-timer_r-3, timer_y-timer_r-3, timer_x+timer_r+3, timer_y+timer_r+3,
                          outline=_dim(timer_col), width=max(2, int(3 * scale)))
            c.create_oval(timer_x-timer_r, timer_y-timer_r, timer_x+timer_r, timer_y+timer_r,
                          outline=hint_dim, width=max(1, int(1 * scale)))
            if timer_norm > 0.01:
                c.create_arc(timer_x-timer_r, timer_y-timer_r, timer_x+timer_r, timer_y+timer_r,
                             start=90, extent=-360.0 * timer_norm, style="arc",
                             outline=timer_col, width=max(2, int(3 * scale)))
            draw_shadow_text(timer_x, timer_y - 1 * scale, timer_txt, timer_col if timer_txt == "NOW" else _C["text"],
                             ("Consolas", max(7, int(8 * scale)), "bold"))
            if _has_num(marker_dist):
                dist = max(0.0, _num(marker_dist, 0.0))
                dist_txt = f"{dist:.0f}m" if dist < 999.0 else ">999m"
                draw_shadow_text(timer_x, timer_y + timer_r + 8 * scale, dist_txt, hint_fill,
                                 ("Consolas", max(6, int(7 * scale)), "bold"))
            else:
                draw_shadow_text(timer_x, timer_y + timer_r + 8 * scale, "MARK", hint_fill,
                                 ("Consolas", max(6, int(7 * scale)), "bold"))

        def _gap_txt(car, role):
            txt = str(car.get("gap_display") or "").strip()
            if txt and txt not in {"--", "YOU"}:
                return txt.replace("s", "")[:7]
            if _has_num(car.get("gap_abs_sec")):
                gv = abs(_num(car.get("gap_abs_sec"), 0.0))
                if role == "ahead": return f"+{gv:.1f}"
                if role == "behind": return f"-{gv:.1f}"
                return f"{gv:.1f}"
            if _has_num(car.get("eta_laps")):
                return f"{_num(car.get('eta_laps'),0.0):.1f}L"
            return ""

        def _label(car):
            raw = str(car.get("label") or "").upper().strip()
            if raw and raw not in {"AHEAD", "BEHIND", "CAR"}:
                return raw[:4]
            # If label was generic, use tag-neutral P? fallback if position fields exist.
            pos = car.get("position") or car.get("class_position")
            try:
                if pos not in [None, "", 0]: return f"P{int(float(pos))}"
            except Exception:
                pass
            return "CAR"

        def _car_color(car, role):
            tag = str(car.get("tag") or "").upper()
            if role == "alongside" or tag in {"SIDE", "OVERLAP"}:
                return _C["threat"]
            if tag == "THREAT" or role == "behind":
                return _C["threat"]
            if tag == "TARGET" or role == "ahead":
                return _C["amber"]
            return _C["accent"]

        def _relative_xy(car):
            role = str(car.get("role") or "").lower()
            tag = str(car.get("tag") or "").upper()
            gap_abs = abs(_num(car.get("gap_abs_sec"), 3.0)) if _has_num(car.get("gap_abs_sec")) else 3.0
            gap_signed = _num(car.get("gap_signed_sec"), 0.0) if _has_num(car.get("gap_signed_sec")) else None
            side_raw = _num(car.get("side"), 0.0) if _has_num(car.get("side")) else 0.0
            # Normalize side labels if the packet has them but no numeric side.
            side_label = str(car.get("side_label") or "").lower()
            if abs(side_raw) < 0.01:
                if "left" in side_label: side_raw = -1.0
                elif "right" in side_label: side_raw = 1.0
            if role == "alongside" or tag in {"SIDE", "OVERLAP"} or abs(side_raw) > 0.45:
                x = cx + _clamp(side_raw, -1.0, 1.0) * outer * 0.55
                # Use signed gap so the side marker can pass fully from rear to front.
                if gap_signed is None:
                    y = cy
                else:
                    y = cy - _clamp(gap_signed / 1.8, -1.0, 1.0) * outer * 0.45
                return x, y, "alongside"
            # Ahead = up, behind = down. Keep a little side bias if available.
            dist = _clamp(gap_abs / 4.0, 0.0, 1.0)
            ymag = outer * (0.24 + 0.58 * dist)
            x = cx + _clamp(side_raw, -1.0, 1.0) * outer * 0.25
            if role == "behind":
                return x, cy + ymag, "behind"
            return x, cy - ymag, "ahead"

        def marker_triangle(x, y, size, color):
            # All moving cars face forward/up in the driver's awareness frame.
            pts = [x, y-size, x+size*0.76, y+size*0.72, x, y+size*0.34, x-size*0.76, y+size*0.72]
            c.create_polygon(*pts, fill="", outline=_dim(color), width=5)
            try:
                c.create_polygon(*pts, fill=_tag_fill(color), outline=color, width=1, stipple="gray50")
            except Exception:
                c.create_polygon(*pts, fill="", outline=color, width=1)
            return pts

        def marker_rect(x, y, size, color):
            # Side-by-side car: vertical car-length rectangle so overlap is obvious.
            hw = size * 0.48; hh = size * 1.18
            c.create_rectangle(x-hw-3, y-hh-3, x+hw+3, y+hh+3, fill="", outline=_dim(color), width=5)
            try:
                c.create_rectangle(x-hw, y-hh, x+hw, y+hh, fill=_tag_fill(color), outline=color, width=1, stipple="gray50")
            except Exception:
                c.create_rectangle(x-hw, y-hh, x+hw, y+hh, fill="", outline=color, width=1)
            c.create_line(x-hw, y-hh*0.45, x+hw, y-hh*0.45, fill=self._hex_with_dim(color), width=1)

        # Draw closest / highest-value cars only. Side-by-side always wins.
        def _priority(car):
            role = str(car.get("role") or "").lower()
            tag = str(car.get("tag") or "").upper()
            p = 0.0
            if role == "alongside" or tag in {"SIDE", "OVERLAP"}: p -= 100
            if tag == "THREAT": p -= 50
            if tag == "TARGET": p -= 45
            p += abs(_num(car.get("gap_abs_sec"), 9.0))
            return p
        for car in sorted(cars, key=_priority)[:6]:
            try:
                x, y, visual_role = _relative_xy(car)
                col = _car_color(car, visual_role)
                hot = visual_role == "alongside" or str(car.get("tag") or "").upper() in {"THREAT", "OVERLAP", "SIDE"}
                if hot:
                    rr = max(16, int(19 * scale))
                    c.create_oval(x-rr, y-rr, x+rr, y+rr, outline=_dim(col), width=2)
                size = max(14, int(16 * scale))
                if visual_role == "alongside":
                    marker_rect(x, y, size, col)
                else:
                    marker_triangle(x, y, size, col)
                label = _label(car)
                gap = _gap_txt(car, visual_role)
                pos_font = ("Consolas", max(9, int(10 * scale)), "bold")
                gap_font = ("Consolas", max(8, int(9 * scale)), "bold")
                draw_shadow_text(x, y - 3*scale, label, _C["text"], pos_font)
                if gap:
                    draw_shadow_text(x, y + 9*scale, gap, _C["text"], gap_font)
            except Exception:
                continue

    def _draw_tow_asset(self, asset, c, w, h):
        try:
            pkt = dict(getattr(self, "tow_packet", {}) or {})
            active = bool(pkt.get("active"))
            zone = str(pkt.get("zone") or ("active" if active else "idle")).upper()
            lead = str(pkt.get("lead_name") or "Lead")
            chase = str(pkt.get("chase_name") or "Chase")
            gap = pkt.get("current_gap_seconds")
            try:
                gap_txt = f"{float(gap):.2f}s"
            except Exception:
                gap_txt = "--"
            run_pts = int(float(pkt.get("current_run_points") or 0))
            best_pts = int(float(pkt.get("best_run_points") or 0))
            reset = str(pkt.get("last_reset_reason") or "Tow Control idle.")
            bg = _C["bg"]
            c.create_rectangle(0, 0, w, h, fill=bg, outline=_C["hair"], width=1)
            accent = _C["green"] if active and zone in {"GOOD", "PERFECT", "IN_ZONE"} else _C["amber"] if active else _C["muted"]
            c.create_rectangle(0, 0, 4, h, fill=accent, outline="")
            c.create_text(14, 12, text="TOW CONTROL", anchor="nw", fill=accent, font=("Consolas", 11, "bold"))
            c.create_text(w - 12, 12, text=zone, anchor="ne", fill=accent, font=("Consolas", 10, "bold"))
            c.create_text(14, 38, text=f"{chase}  →  {lead}", anchor="nw", fill=_C["text"], font=("Segoe UI", 12, "bold"), width=max(120, w - 28))
            c.create_text(14, 68, text=f"GAP {gap_txt}", anchor="nw", fill=_C["text"], font=("Consolas", 18, "bold"))
            c.create_text(w - 14, 72, text=f"RUN {run_pts}\nBEST {best_pts}", anchor="ne", fill=_C["green"] if active else _C["muted"], font=("Consolas", 10, "bold"), justify="right")
            c.create_text(14, h - 26, text=reset[:90], anchor="nw", fill=_C["muted"], font=("Segoe UI", 9), width=max(120, w - 28))
        except Exception:
            pass

    def _draw_radio_asset(self, asset, c, w, h):
        style = _PRIORITY_STYLE.get(self.last_priority) or _PRIORITY_STYLE["info"]
        accent = style["color"]
        label = style["label"]
        self._draw_shell(c, w, h, accent=accent, title="")

        scale = max(0.78, min(1.25, min(w / 430.0, h / 132.0)))
        header_font = ("Segoe UI", max(8, int(10 * scale)), "bold")
        small_font = ("Consolas", max(7, int(8 * scale)))
        body_font = ("Segoe UI", max(10, int(12 * scale)), "bold")

        pulse_on = int(time.time() * 2) % 2 == 0
        dot_color = accent if pulse_on else _C["dim"]
        c.create_oval(14, 14, 22, 22, fill=dot_color, outline="")
        c.create_text(30, 18, text="VALOR", anchor="w", fill=accent, font=header_font)
        if w >= 360:
            c.create_text(92, 18, text="RACE ENGINEER", anchor="w", fill=_C["muted"], font=small_font)
        c.create_rectangle(w - 62, 10, w - 17, 27, fill=self._hex_with_dim(accent), outline=accent, width=1)
        c.create_text(w - 39, 18, text=label, anchor="center", fill=accent, font=("Consolas", max(7, int(8 * scale)), "bold"))

        now = time.time()
        age = max(0.0, now - float(self.last_updated_at or now))
        raw_text = str(self.last_text or "")

        # O8/v7: fixed-size, single-line ticker, but visibility is driven by
        # measured scroll completion instead of a hard auto-hide timer. A long
        # engineer call must finish crossing the viewport unless a newer call
        # replaces it.
        text_y = 50 if h >= 118 else 45
        text_left = 14
        text_right = max(text_left + 40, w - 16)
        viewport_w = max(40, text_right - text_left)
        try:
            text_px = tkfont.Font(font=body_font).measure(raw_text)
        except Exception:
            text_px = int(len(raw_text) * max(7, int(7 * scale)))

        playback_state = str(getattr(self, "radio_playback_state", "queued") or "queued").lower()
        duration = max(1.0, float(getattr(self, "radio_duration_sec", 0.0) or self._estimate_speech_duration_sec(raw_text)))
        start_at = float(getattr(self, "radio_speech_started_at", 0.0) or 0.0)
        scroll_start_at = start_at if start_at > 0.0 else float(self.last_updated_at or now)
        if playback_state == "queued" and start_at <= 0.0:
            # If audio-start diagnostics never arrive, do not freeze forever on
            # the first words. Begin a deterministic visual scroll shortly after
            # the call is queued.
            scroll_start_at += 0.70

        lead_hold = min(0.65, max(0.20, duration * 0.08))
        tail_hold = min(1.10, max(0.35, duration * 0.12))
        max_offset = max(0.0, float(text_px - viewport_w + 22))
        px_per_sec = max(34.0, min(74.0, 48.0 * scale))
        pixel_scroll_time = (max_offset / px_per_sec) if max_offset > 0.0 else 0.0
        travel_time = max(0.45, duration - lead_hold - tail_hold, pixel_scroll_time)
        required_visible = lead_hold + travel_time + tail_hold
        visible_until = max(
            float(getattr(self, "radio_visible_until", 0.0) or 0.0),
            float(self.last_updated_at or now) + max(float(self.auto_hide_sec or 0.0), required_visible + 0.75),
        )
        try:
            self.radio_visible_until = visible_until
        except Exception:
            pass

        stale = bool(raw_text and now > visible_until)
        if stale or not raw_text:
            display_text = "Ready for next radio call"
            text_fill = _C["muted"]
            text_x = text_left
        else:
            display_text = raw_text
            text_fill = _C["text"]
            text_x = text_left
            if text_px > viewport_w:
                elapsed = max(0.0, now - scroll_start_at)
                progress = (elapsed - lead_hold) / max(0.45, travel_time)
                progress = max(0.0, min(1.0, progress))
                text_x = text_left - int(max_offset * progress)

        c.create_text(text_x, text_y, text=display_text, anchor="w", fill=text_fill, font=body_font)
        # Mask overflow so the text behaves like a clipped radio ticker line.
        mask_fill = _C["card"]
        c.create_rectangle(0, text_y - 17, text_left - 1, text_y + 18, fill=mask_fill, outline="")
        c.create_rectangle(text_right + 1, text_y - 17, w, text_y + 18, fill=mask_fill, outline="")
        # Restore small left accent dot if the mask touched its visual band.
        c.create_oval(14, 14, 22, 22, fill=dot_color, outline="")

        base_x = 14
        base_y = max(72, h - 25)
        bar_w = max(2, int(4 * scale))
        gap = max(2, int(3 * scale))
        for i in range(64):
            phase = age * 5.5 + i * 0.55
            amp = 0.25 + 0.75 * abs(math.sin(phase) * math.cos(phase * 0.35))
            bh = 3 + int(max(8, h * 0.11) * amp)
            x0 = base_x + i * (bar_w + gap)
            if x0 > w - 95:
                break
            c.create_rectangle(x0, base_y - bh, x0 + bar_w, base_y, fill=accent, outline="")

        ts = self._format_age(age)
        c.create_text(14, h - 9, text="CH 02 · ENG", anchor="w", fill=_C["muted"], font=small_font)
        c.create_text(w - 14, h - 9, text=f"T+{ts}", anchor="e", fill=_C["text"], font=small_font)

    def _note_draw_error(self, asset_name):
        try:
            now = time.time()
            last = float((self._overlay_draw_error_times or {}).get(str(asset_name), 0.0) or 0.0)
            if (now - last) >= 1.0:
                self._overlay_draw_error_times[str(asset_name)] = now
        except Exception:
            pass

    def _safe_draw_asset(self, asset, asset_name):
        try:
            if asset is None:
                return False
            asset.draw()
            return True
        except Exception:
            self._note_draw_error(asset_name)
            return False

    def _safe_show_pending_radio(self):
        try:
            if not bool(getattr(self, "_radio_show_pending", False)):
                return
            self._radio_show_pending = False
            if getattr(self, "radio_asset", None) is not None and not self.radio_asset.is_closed():
                self.radio_asset.show(force=False)
        except Exception:
            pass

    def _cadence_sec(self, config_name, default_hz):
        try:
            hz = float(getattr(self.config, str(config_name), default_hz) or default_hz)
            if hz <= 0:
                return 999.0
            return 1.0 / max(1.0, hz)
        except Exception:
            return 1.0 / max(1.0, float(default_hz or 1.0))

    def _schedule_tick(self):
        if not self._started:
            return
        try:
            next_delay = int(getattr(self.config, "OVERLAY_TICK_MS", 16) or 16)
        except Exception:
            next_delay = 16
        try:
            now = time.time()
            # While the driver is moving/resizing an overlay OR the main Valor
            # window is being moved/resized/scrolled, pause overlay canvas redraw
            # churn. Packets still update in memory; the next normal tick redraws
            # the latest state after Tk/Windows has settled.
            if self._is_overlay_interacting() or self._is_main_ui_interacting():
                try:
                    self._main_ui_paused_ticks = int(getattr(self, "_main_ui_paused_ticks", 0) or 0) + 1
                except Exception:
                    pass
                next_delay = 33 if self._is_overlay_interacting() else 66
                return

            # Any queued radio/spotter card show happens on this Tk tick, never
            # inside the passive telemetry/spotter thread.
            self._safe_show_pending_radio()

            if bool(getattr(self, "_packets_dirty", False)):
                self._packets_dirty = False
                # Let the next lines redraw every visible asset immediately with
                # the latest packet state instead of waiting for each cadence gate.
                self._last_draw_map = 0.0
                self._last_draw_radar = 0.0
                self._last_draw_aura = 0.0
                self._last_draw_battle = 0.0
                self._last_draw_standings = 0.0
                self._last_draw_relative = 0.0
                self._last_draw_delta = 0.0
                self._last_draw_radio = 0.0
                self._last_draw_tow = 0.0

            # Coach needs to feel nearly immediate because the cursor, brake bar,
            # and throttle bar are driver-facing timing signals.
            self._safe_draw_asset(self.coach_asset, "coach")

            # O30 map rendering: the expensive track/turn layer stays static.
            # The fast path only repaints driver/traffic marker items. If the
            # combo/target/size changed, _draw_map_dynamic_only() triggers one
            # full rebuild and then returns to the cheap marker path.
            if now - float(getattr(self, "_last_draw_map", 0.0) or 0.0) >= self._cadence_sec("OVERLAY_MAP_DRAW_HZ", 60):
                self._last_draw_map = now
                try:
                    if not self._draw_map_dynamic_only():
                        self._safe_draw_asset(self.map_asset, "map")
                except Exception:
                    self._note_draw_error("map_dynamic")
                    self._safe_draw_asset(self.map_asset, "map_fallback")

            # Radar must not die during side-by-side/spotter call transitions.
            # Keep its cadence independent of radio and text-heavy boards.
            if now - float(getattr(self, "_last_draw_radar", 0.0) or 0.0) >= self._cadence_sec("OVERLAY_RADAR_DRAW_HZ", 30):
                self._last_draw_radar = now
                self._safe_draw_asset(self.radar_asset, "radar")

            # Aura is the compact fused awareness HUD. It runs at racing cadence
            # from packets already built by main.py.
            if now - float(getattr(self, "_last_draw_aura", 0.0) or 0.0) >= self._cadence_sec("OVERLAY_AURA_DRAW_HZ", 60):
                self._last_draw_aura = now
                self._safe_draw_asset(self.aura_asset, "aura")

            # Steering Trace is a narrow high-cadence chase gauge for placement above the wheel.
            if now - float(getattr(self, "_last_draw_steer", 0.0) or 0.0) >= self._cadence_sec("OVERLAY_STEER_DRAW_HZ", 30):
                self._last_draw_steer = now
                self._safe_draw_asset(self.steer_asset, "steer")

            # Battle knowledge is text-heavy and can update slower than the space radar.
            if now - float(getattr(self, "_last_draw_battle", 0.0) or 0.0) >= self._cadence_sec("OVERLAY_BOARD_DRAW_HZ", 10):
                self._last_draw_battle = now
                self._safe_draw_asset(self.battle_asset, "battle")

            # Race Board is dense: redraw slower than radar but fast enough to feel live.
            if now - float(getattr(self, "_last_draw_standings", 0.0) or 0.0) >= self._cadence_sec("OVERLAY_BOARD_DRAW_HZ", 10):
                self._last_draw_standings = now
                self._safe_draw_asset(self.standings_asset, "standings")
            if now - float(getattr(self, "_last_draw_relative", 0.0) or 0.0) >= self._cadence_sec("OVERLAY_RELATIVE_DRAW_HZ", 16):
                self._last_draw_relative = now
                self._safe_draw_asset(self.relative_asset, "relative")

            # Delta and radio are lower-motion panels; keep them cheap.
            if now - float(getattr(self, "_last_draw_delta", 0.0) or 0.0) >= self._cadence_sec("OVERLAY_DELTA_DRAW_HZ", 10):
                self._last_draw_delta = now
                self._safe_draw_asset(self.delta_asset, "delta")
            if now - float(getattr(self, "_last_draw_tow", 0.0) or 0.0) >= self._cadence_sec("OVERLAY_BOARD_DRAW_HZ", 10):
                self._last_draw_tow = now
                self._safe_draw_asset(self.tow_asset, "tow")
            if now - float(getattr(self, "_last_draw_radio", 0.0) or 0.0) >= self._cadence_sec("OVERLAY_RADIO_DRAW_HZ", 10):
                self._last_draw_radio = now
                self._safe_draw_asset(self.radio_asset, "radio")
        except Exception:
            # Never let a transient Tk/overlay exception permanently stop the
            # scheduler. A dead tick is what makes every overlay appear frozen.
            self._note_draw_error("tick")
        finally:
            try:
                if self._started:
                    self._tick_job = self.root.after(int(next_delay), self._schedule_tick)
            except Exception:
                self._tick_job = None

    # ------------------------------------------------------------------
    # Persistence/helpers
    # ------------------------------------------------------------------
    def _load_layout(self):
        try:
            if os.path.exists(self.layout_path):
                with open(self.layout_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    # Upgrade O1/O2 single-window layout into O3 asset layout.
                    if "assets" not in raw:
                        x = int(raw.get("x", 80))
                        y = int(raw.get("y", 80))
                        w = int(raw.get("w", raw.get("width", 560)) or 560)
                        h = int(raw.get("h", raw.get("height", 224)) or 224)
                        raw = {
                            "version": 22,
                            "delta_target_mode": raw.get("delta_target_mode", "session_best"),
                            "standings_mode": raw.get("standings_mode", "overall"),
                            "relative_mode": raw.get("relative_mode", "battle"),
                            "assets": {
                                "delta": {"x": x, "y": y, "w": max(360, w), "h": 136},
                                "map": {"x": x + 575, "y": y, "w": 300, "h": 210},
                                "coach": {"x": x + 440, "y": y + 245, "w": 460, "h": 178},
                                "radar": {"x": x + 910, "y": y, "w": 320, "h": 320},
                                "aura": {"x": x + 910, "y": y, "w": 400, "h": 400},
                                "battle": {"x": x + 910, "y": y + 335, "w": 380, "h": 138},
                                "standings": {"x": x, "y": y + 500, "w": 560, "h": 390},
                                "relative": {"x": x + 575, "y": y + 500, "w": 390, "h": 340},
                                "radio": {"x": x, "y": y + 150, "w": min(max(300, w), 470), "h": 132},
                            },
                        }
                    return dict(raw)
        except Exception:
            pass
        return {
            "version": 22,
            "delta_target_mode": "session_best",
            "standings_mode": "overall",
            "relative_mode": "battle",
            "assets": {
                "delta": {"x": 80, "y": 80, "w": 560, "h": 136},
                "map": {"x": 655, "y": 80, "w": 300, "h": 210},
                "coach": {"x": 520, "y": 330, "w": 460, "h": 178},
                "radar": {"x": 1000, "y": 80, "w": 320, "h": 320},
                "aura": {"x": 1000, "y": 80, "w": 400, "h": 400},
                "battle": {"x": 1000, "y": 420, "w": 380, "h": 138},
                "standings": {"x": 40, "y": 80, "w": 560, "h": 390},
                "relative": {"x": 620, "y": 80, "w": 390, "h": 340},
                "radio": {"x": 80, "y": 226, "w": 430, "h": 132},
            },
        }

    def _save_layout(self):
        try:
            payload = dict(self._layout or {})
            payload["version"] = 22
            payload["delta_target_mode"] = str(self.delta_target_var.get() or "session_best")
            payload["standings_mode"] = str(self.standings_mode_var.get() or "overall")
            payload["relative_mode"] = str(self.relative_mode_var.get() or "battle")
            payload["updated_at"] = time.time()
            if bool(getattr(self.config, "OVERLAY_LAYOUT_MONITOR_SIGNATURE_ENABLED", True)):
                payload["monitor_signature"] = self._overlay_monitor_signature()
            with open(self.layout_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            return True
        except Exception:
            return False

    @staticmethod
    def _clean_text(text):
        text = str(text or "").strip()
        if not text:
            return ""
        text = re.sub(r"\s+", " ", text)
        text = re.sub(r"^VALOR\s*\([^)]*\):\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"^VALOR:\s*", "", text, flags=re.IGNORECASE)
        if len(text) > 145:
            text = text[:142].rstrip() + "..."
        return text

    @staticmethod
    def _priority_from_category(category):
        cat = str(category or "general").strip().lower()
        if cat in {"ptt", "coaching", "spotter", "racecraft", "flag", "system"}:
            return cat
        return "info"

    @staticmethod
    def _wrap_text(text, max_chars=58, max_lines=2):
        words = str(text or "").split()
        lines = []
        line = ""
        for word in words:
            cand = word if not line else f"{line} {word}"
            if len(cand) <= max_chars:
                line = cand
            else:
                if line:
                    lines.append(line)
                line = word
            if len(lines) >= max_lines:
                break
        if len(lines) < max_lines and line:
            lines.append(line)
        if len(lines) > max_lines:
            lines = lines[:max_lines]
        if len(lines) == max_lines and len(" ".join(words)) > len(" ".join(lines)):
            lines[-1] = lines[-1].rstrip(" .,") + "..."
        return lines or [""]

    @staticmethod
    def _format_age(age):
        total = max(0, int(age))
        mins = total // 60
        secs = total % 60
        return f"{mins:02d}:{secs:02d}"

    @staticmethod
    def _safe_float(value, default=None):
        try:
            if value in [None, "", "--", "Unknown", "Unavailable"]:
                return default
            return float(value)
        except Exception:
            return default

    @staticmethod
    def _fmt_lap(value):
        try:
            if value in [None, "", "--", "Unknown", "Unavailable"]:
                return "--"
            total = float(value)
            if total <= 0:
                return "--"
            mins = int(total // 60)
            secs = total - mins * 60
            if mins > 0:
                return f"{mins}:{secs:06.3f}"
            return f"{secs:.3f}"
        except Exception:
            return "--"

    @staticmethod
    def _hex_with_dim(hex_color):
        hc = str(hex_color or "").lower()
        if "ff4060" in hc:
            return "#261017"
        if "ffb800" in hc:
            return "#241a00"
        if "00ffa3" in hc:
            return "#082117"
        return "#071a24"