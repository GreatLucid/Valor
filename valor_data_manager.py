import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import pandas as pd
import numpy as np
import json
import os
import re
from datetime import datetime

# Matplotlib for Visual Map Editor
import matplotlib
matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection

# ==========================================
# PIPELINE CONFIGURATION CONSTANTS
# ==========================================
RAW_PEAK_THRESHOLD = 0.25
RAW_MIN_GAP_PCT = 0.03
MIN_CORNER_SPAN_PCT = 0.005
MICRO_CORNER_SPAN_PCT = 0.015
COMPLEX_CORNER_SPAN_PCT = 0.04
MAX_BOUNDARY_SHIFT_PCT = 0.015

# Dynamic Heuristic Floors
NOISE_FLOOR_STEER = 0.5
NOISE_FLOOR_LATG = 0.05
NOISE_FLOOR_BRAKE = 2.0
NOISE_FLOOR_THROTTLE = 2.0

# ==========================================
# TRACK / CAR DICTIONARIES
# ==========================================
IRACING_TRACKS = {
    "Laguna Seca - Full Course": "weathertechracewaylagunaseca_fullcourse",
    "Road Atlanta - Full Course": "michelinracewayroadatlanta_fullcourse",
    "Spa-Francorchamps - Grand Prix": "circuitdespafrancorchamps_grandprix",
    "Monza - Grand Prix": "autodromonazionalemonza_grandprix",
    "Interlagos - Grand Prix": "autodromojosecarlospace_grandprix",
    "Sebring - International": "sebringinternationalraceway_international",
    "Mount Panorama (Bathurst)": "mountpanoramamotorracingcircuit",
    "Road America - Full Course": "roadamerica_fullcourse",
    "Watkins Glen - Boot": "watkinsgleninternational_boot",
    "Watkins Glen - Classic Boot": "watkinsgleninternational_classicboot",
    "Suzuka - Grand Prix": "suzukainternationalracingcourse_grandprix",
    "Daytona - Road Course": "daytonainternationalspeedway_roadcourse",
    "Le Mans - 24 Heures": "circuitdes24heuresdumans_24heures",
    "Imola - Grand Prix": "autodromointernazionaleenzoedininoferrari_grandprix",
    "Virginia Int. Raceway - Full Course": "virginiainternationalraceway_fullcourse",
    "Circuit of the Americas - Grand Prix": "circuitoftheamericas_grandprix",
    "Silverstone - Grand Prix": "silverstonecircuit_grandprix",
    "Zandvoort - Grand Prix": "cmcomcircuitzandvoort_grandprix",
    "Red Bull Ring - Grand Prix": "redbullringspielberg_grandprix",
    "Fuji - Grand Prix": "fujiinternationalspeedway_grandprix",
    "Mobility Resort Motegi - Grand Prix": "mobilityresortmotegi_grandprix"
}

OFFICIAL_TURN_COUNTS = {
    "weathertechracewaylagunaseca_fullcourse": 11,
    "michelinracewayroadatlanta_fullcourse": 12,
    "circuitdespafrancorchamps_grandprix": 19,
    "autodromonazionalemonza_grandprix": 11,
    "autodromojosecarlospace_grandprix": 15,
    "sebringinternationalraceway_international": 17,
    "mountpanoramamotorracingcircuit": 23,
    "roadamerica_fullcourse": 14,
    "watkinsgleninternational_boot": 11,
    "watkinsgleninternational_classicboot": 10,
    "suzukainternationalracingcourse_grandprix": 18,
    "daytonainternationalspeedway_roadcourse": 12,
    "circuitdes24heuresdumans_24heures": 38,
    "autodromointernazionaleenzoedininoferrari_grandprix": 19,
    "virginiainternationalraceway_fullcourse": 17,
    "circuitoftheamericas_grandprix": 20,
    "silverstonecircuit_grandprix": 18,
    "cmcomcircuitzandvoort_grandprix": 14,
    "redbullringspielberg_grandprix": 10,
    "fujiinternationalspeedway_grandprix": 16,
    "mobilityresortmotegi_grandprix": 14
}

IRACING_CARS = {
    "Ferrari 296 GT3": "ferrari296gt3",
    "Porsche 911 GT3 R (992)": "porsche992rgt3",
    "BMW M4 GT3": "bmwm4gt3",
    "Mercedes-AMG GT3 2020": "mercedesamgevogt3",
    "Audi R8 LMS EVO II GT3": "audir8lmsevo2gt3",
    "Lamborghini Huracán GT3 EVO": "lamborghinievogt3",
    "Chevrolet Corvette Z06 GT3.R": "chevycorvettez06rgt3",
    "McLaren 720S GT3 EVO": "mclaren720sgt3",
    "Ford Mustang GT3": "fordmustanggt3",
    "Dallara P217 LMP2": "dallarap217",
    "Porsche 963 GTP": "porsche963gtp",
    "BMW M Hybrid V8 GTP": "bmwlmdh",
    "Cadillac V-Series.R GTP": "cadillacvseriesgtp",
    "Acura ARX-06 GTP": "acuraarx06gtp",
    "Global Mazda MX-5 Cup": "mx5mx52016",
    "Toyota GR86": "toyotagr86",
    "FIA F4": "formulair04",
    "Super Formula SF23 - Honda": "superformulasf23honda",
    "Super Formula SF23 - Toyota": "superformulasf23toyota",
    "Formula Vee": "formulavee",
    "Ray FF1600": "raygr22",
    "Porsche 911 GT3 Cup (992)": "porsche992cup"
}

# ==========================================
# MATH & SIGNAL HELPERS
# ==========================================
def wrap_dist(a, b, max_val=1.0):
    d = abs(a - b)
    return min(d, max_val - d)

def lap_dist_diff(a, b):
    diff = b - a
    if diff > 0.5:
        diff -= 1.0
    elif diff < -0.5:
        diff += 1.0
    return diff

def forward_dist(a, b):
    """Strictly positive forward distance on a 0.0-1.0 track."""
    d = b - a
    if d < 0:
        d += 1.0
    return d

def normalize_signal(arr, pct=95):
    arr = np.asarray(arr, dtype=float)
    scale = np.percentile(np.abs(arr), pct)
    if scale <= 1e-9:
        return np.zeros_like(arr)
    return np.clip(np.abs(arr) / scale, 0.0, 1.0)

def moving_average(arr, window):
    arr = np.asarray(arr, dtype=float)
    if window <= 1 or len(arr) == 0:
        return arr.copy()
    if window % 2 == 0:
        window += 1
    pad = window // 2
    padded = np.pad(arr, (pad, pad), mode="wrap")
    kernel = np.ones(window, dtype=float) / window
    return np.convolve(padded, kernel, mode="valid")

def latlon_to_xy(lat_deg, lon_deg):
    R = 6371000.0
    lat = np.radians(np.asarray(lat_deg, dtype=float))
    lon = np.radians(np.asarray(lon_deg, dtype=float))
    lat0 = np.mean(lat)
    lon0 = np.mean(lon)
    x = (lon - lon0) * np.cos(lat0) * R
    y = (lat - lat0) * R
    return x, y

def extract_segment(df, start_pct, end_pct):
    if start_pct <= end_pct:
        return df[(df["lap_dist_pct"] >= start_pct) & (df["lap_dist_pct"] <= end_pct)].copy().sort_values("lap_dist_pct")
    seg = df[(df["lap_dist_pct"] >= start_pct) | (df["lap_dist_pct"] <= end_pct)].copy()
    if seg.empty:
        return seg
    seg["_sort_key"] = seg["lap_dist_pct"].apply(lambda x: x if x >= start_pct else x + 1.0)
    return seg.sort_values("_sort_key").drop(columns=["_sort_key"])

def get_seam_safe_mask(arr, start_pct, end_pct):
    if start_pct <= end_pct:
        return (arr >= start_pct) & (arr <= end_pct)
    else:
        return (arr >= start_pct) | (arr <= end_pct)

def safe_phase(uw_val, uw_end):
    if uw_val is None or uw_end is None or uw_end < 1e-6:
        return None
    return max(0.0, min(1.0, round(uw_val / uw_end, 4)))

def find_dynamic_threshold_idx(signal, peak_idx, threshold_ratio, noise_floor, search_direction=-1):
    peak_val = signal[peak_idx]
    target_val = max(peak_val * threshold_ratio, noise_floor)
    curr = peak_idx
    n = len(signal)
    while 0 <= curr < n:
        if signal[curr] <= target_val:
            return curr
        curr += search_direction
    return 0 if search_direction == -1 else n - 1

def count_local_minima(arr, window=5):
    smoothed = moving_average(arr, window)
    minima = 0
    for i in range(1, len(smoothed) - 1):
        if smoothed[i] < smoothed[i-1] and smoothed[i] < smoothed[i+1]:
            minima += 1
    return minima

# ==========================================
# MAIN APPLICATION CLASS
# ==========================================
class ValorDataManager:
    def __init__(self, root):
        self.root = root
        self.root.title("Valor Data Manager: Map Architect & Measurement Engine")
        self.root.geometry("1800x1000")
        self.root.configure(bg="#0a0a0f")

        self.baselines_dir = "baselines"
        self.imports_dir = "imports"
        self.registry_file = "valor_baselines.json"
        self.map_file = "valor_corner_maps.json"
        self.turn_profile_file = "valor_turn_profiles.json"
        self.combo_meta_file = "valor_combo_meta.json"
        
        # Explicit Track Geometry Contract Addition
        self.track_geometry_file = "valor_track_geometry.json"

        for d in [self.baselines_dir, self.imports_dir]:
            os.makedirs(d, exist_ok=True)

        self.csv_path = tk.StringVar()
        self.selected_track = tk.StringVar()
        self.selected_car = tk.StringVar()
        self.override_track = tk.StringVar()
        self.override_combo = tk.StringVar()

        self.preview_key = tk.StringVar(value="Target Key: [Select Track & Car]")
        self.status_map = tk.StringVar(value="Canonical Map: Not Loaded")
        
        # Visual Map Overlay control
        self.overlay_mode = tk.StringVar(value="None")

        self.raw_df = None
        self.vis_df = None # Stable, sorted, deduplicated reference for interpolation and plotting
        
        self.structural_map = []
        self.combo_profiles = []
        self.generation_report = {}
        self.ui_turn_refs = []
        self.selected_turn_var = tk.IntVar(value=-1)
        self.selected_turn_var.trace_add("write", lambda *args: self.redraw_map(reset_view=False))

        # Interaction State
        self.drag_marker_type = None  # 'start', 'apex', 'end'
        self.drag_tolerance = 15.0  # Pixel distance tolerance for clicking markers safely at any zoom
        self._is_syncing_ui = False
        self._redraw_job = None

        self.build_ui()
        self.override_track.trace_add("write", self.update_preview)
        self.override_combo.trace_add("write", self.update_preview)

    def build_ui(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TCombobox", fieldbackground="#333", background="#1a1a24", foreground="white")

        header = tk.Frame(self.root, bg="#0a0a0f")
        header.pack(fill="x", pady=5)
        tk.Label(header, text="VALOR DATA MANAGER", font=("Impact", 20), bg="#0a0a0f", fg="#33ff99").pack()

        # Input Frame
        input_frame = tk.Frame(self.root, bg="#1a1a24", bd=2, relief="groove")
        input_frame.pack(fill="x", padx=10, pady=5)

        # Row 0: Track & Car
        tk.Label(input_frame, text="1. Track:", bg="#1a1a24", fg="white", font=("Consolas", 10, "bold")).grid(row=0, column=0, sticky="w", padx=10, pady=5)
        track_cb = ttk.Combobox(input_frame, textvariable=self.selected_track, values=list(IRACING_TRACKS.keys()), width=35, state="readonly")
        track_cb.grid(row=0, column=1, padx=5, sticky="w")
        track_cb.bind("<<ComboboxSelected>>", self.update_preview)

        tk.Label(input_frame, text="Car:", bg="#1a1a24", fg="white", font=("Consolas", 10, "bold")).grid(row=0, column=2, sticky="e", padx=10, pady=5)
        car_cb = ttk.Combobox(input_frame, textvariable=self.selected_car, values=list(IRACING_CARS.keys()), width=35, state="readonly")
        car_cb.grid(row=0, column=3, padx=5, sticky="w")
        car_cb.bind("<<ComboboxSelected>>", self.update_preview)

        # Row 1: Overrides
        tk.Label(input_frame, text="Overrides:", bg="#1a1a24", fg="#ffaa00", font=("Consolas", 10, "bold")).grid(row=1, column=0, sticky="w", padx=10)
        tk.Entry(input_frame, textvariable=self.override_track, width=25, bg="#333", fg="#ffaa00").grid(row=1, column=1, sticky="w", padx=5)
        tk.Label(input_frame, text="Map Key", bg="#1a1a24", fg="#aaaaaa").grid(row=1, column=1, sticky="e", padx=(0, 20))
        tk.Entry(input_frame, textvariable=self.override_combo, width=25, bg="#333", fg="#ffaa00").grid(row=1, column=3, sticky="w", padx=5)
        tk.Label(input_frame, text="Combo Key", bg="#1a1a24", fg="#aaaaaa").grid(row=1, column=3, sticky="e", padx=(0, 20))

        # Row 2: CSV
        tk.Label(input_frame, text="2. CSV:", bg="#1a1a24", fg="white", font=("Consolas", 10, "bold")).grid(row=2, column=0, sticky="w", padx=10, pady=5)
        tk.Entry(input_frame, textvariable=self.csv_path, width=70, bg="#333", fg="white").grid(row=2, column=1, columnspan=3, padx=5, sticky="w")
        tk.Button(input_frame, text="Browse", command=self.browse_csv, bg="#444", fg="white").grid(row=2, column=3, sticky="e", padx=5)

        # Status Bar
        status_frame = tk.Frame(input_frame, bg="#0a0a0f", bd=1, relief="sunken")
        status_frame.grid(row=3, column=0, columnspan=4, pady=10, padx=10, sticky="ew")
        tk.Label(status_frame, textvariable=self.preview_key, bg="#0a0a0f", fg="#33ff99", font=("Consolas", 11, "bold")).pack(pady=2)
        tk.Label(status_frame, textvariable=self.status_map, bg="#0a0a0f", fg="#aaaaaa", font=("Consolas", 9)).pack(side="bottom", pady=2)

        # Action Buttons
        action_frame = tk.Frame(input_frame, bg="#1a1a24")
        action_frame.grid(row=4, column=0, columnspan=4, pady=5)

        tk.Button(action_frame, text="1A. LOAD SAVED MAP", command=self.load_canonical_map, bg="#4444ff", fg="white", font=("Arial", 10, "bold"), width=22).pack(side="left", padx=5)
        tk.Button(action_frame, text="1B. DRAFT NEW MAP (From CSV)", command=self.draft_new_map, bg="#aa44ff", fg="white", font=("Arial", 10, "bold"), width=28).pack(side="left", padx=5)
        tk.Frame(action_frame, width=2, bg="#555").pack(side="left", fill="y", padx=15)
        tk.Button(action_frame, text="2. MEASURE TELEMETRY INSIDE MAP", command=self.measure_telemetry, bg="#00ffcc", fg="black", font=("Arial", 10, "bold"), width=32).pack(side="left", padx=5)

        # Work Area (Paned Window)
        work_area = tk.PanedWindow(self.root, orient="horizontal", bg="#0a0a0f", sashwidth=5)
        work_area.pack(fill="both", expand=True, padx=10, pady=5)

        # Left Pane: Map Viewer & Turn List
        left_split = tk.PanedWindow(work_area, orient="vertical", bg="#0a0a0f", sashwidth=5)
        work_area.add(left_split, minsize=1100)

        # --- VISUAL MAP EDITOR ---
        map_container = tk.Frame(left_split, bg="#111", bd=2, relief="groove")
        left_split.add(map_container, minsize=400)
        
        map_toolbar = tk.Frame(map_container, bg="#222")
        map_toolbar.pack(fill="x", side="top")
        tk.Label(map_toolbar, text="Visual Map Editor", bg="#222", fg="#33ff99", font=("Consolas", 11, "bold")).pack(side="left", padx=10, pady=5)
        
        # Overlays Menu
        tk.Label(map_toolbar, text="Overlay Data:", bg="#222", fg="#fff").pack(side="left", padx=(20, 5))
        overlay_options = ["None", "Speed", "Brake", "Throttle", "LatG", "Steering", "RPM"]
        overlay_cb = ttk.Combobox(map_toolbar, textvariable=self.overlay_mode, values=overlay_options, state="readonly", width=12)
        overlay_cb.pack(side="left", padx=5)
        overlay_cb.bind("<<ComboboxSelected>>", lambda e: self.redraw_map(reset_view=False))
        
        tk.Label(map_toolbar, text="[Drag Map Markers to Edit Boundaries]", bg="#222", fg="#ffaa00", font=("Consolas", 9)).pack(side="left", padx=20)
        
        # Export Button
        tk.Button(map_toolbar, text="Export/Save Visual", command=self.export_visual, bg="#aa44ff", fg="white", font=("Arial", 9, "bold")).pack(side="right", padx=10, pady=2)
        
        # Matplotlib Figure
        self.fig, self.ax = plt.subplots(figsize=(10, 4), facecolor='#111')
        self.fig.subplots_adjust(left=0.02, right=0.98, top=0.95, bottom=0.05)
        self.ax.set_facecolor('#111')
        self.ax.set_aspect('equal', adjustable='datalim')
        self.ax.axis('off')
        
        self.canvas_plot = FigureCanvasTkAgg(self.fig, master=map_container)
        self.canvas_plot.get_tk_widget().pack(fill="both", expand=True)
        
        # Matplotlib Navigation Toolbar (Zoom, Pan)
        self.nav_toolbar = NavigationToolbar2Tk(self.canvas_plot, map_container)
        self.nav_toolbar.update()
        
        # Event binding for dragging markers
        self.canvas_plot.mpl_connect("button_press_event", self.on_map_click)
        self.canvas_plot.mpl_connect("motion_notify_event", self.on_map_drag)
        self.canvas_plot.mpl_connect("button_release_event", self.on_map_release)

        # --- TURN LIST ---
        list_container = tk.Frame(left_split, bg="#0a0a0f")
        left_split.add(list_container, minsize=300)

        list_header = tk.Frame(list_container, bg="#222")
        list_header.pack(fill="x")
        tk.Label(list_header, text="Canonical Track Map & Manual Review", bg="#222", fg="#fff", font=("Consolas", 11, "bold")).pack(side="left", padx=5, pady=5)

        btn_frame = tk.Frame(list_header, bg="#222")
        btn_frame.pack(side="right", padx=5)
        tk.Button(btn_frame, text="Mark All Reviewed", command=self.mark_all_reviewed, bg="#444", fg="white", font=("Arial", 8)).pack(side="left", padx=2)
        tk.Button(btn_frame, text="Renumber", command=self.renumber_turns, bg="#444", fg="white", font=("Arial", 8)).pack(side="left", padx=2)
        tk.Button(btn_frame, text="Merge Next", command=self.merge_selected_turn, bg="#aa5500", fg="white", font=("Arial", 8)).pack(side="left", padx=2)
        tk.Button(btn_frame, text="Split Turn", command=self.split_selected_turn, bg="#aa5500", fg="white", font=("Arial", 8)).pack(side="left", padx=2)
        tk.Button(btn_frame, text="Recalculate Bounds", command=self.recalculate_from_ui, bg="#ffaa00", fg="black", font=("Arial", 8, "bold")).pack(side="left", padx=2)

        self.canvas = tk.Canvas(list_container, bg="#111", highlightthickness=0)
        self.scrollbar = ttk.Scrollbar(list_container, orient="vertical", command=self.canvas.yview)
        self.scroll_frame = tk.Frame(self.canvas, bg="#111")
        self.scroll_frame.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.create_window((0, 0), window=self.scroll_frame, anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")

        # Right Pane: QA Report
        report_container = tk.Frame(work_area, bg="#0a0a0f")
        work_area.add(report_container, minsize=450)

        rep_header = tk.Frame(report_container, bg="#222")
        rep_header.pack(fill="x")
        tk.Label(rep_header, text="Engineering QA Report", bg="#222", fg="#fff", font=("Consolas", 11, "bold")).pack(side="left", padx=5)
        tk.Button(rep_header, text="Refresh Report", command=self.refresh_report, bg="#444", fg="white", font=("Arial", 8)).pack(side="right", padx=5, pady=2)

        self.report_text = tk.Text(report_container, bg="#1a1a24", fg="#00ffcc", font=("Consolas", 9), state="disabled", wrap="word")
        self.report_text.pack(fill="both", expand=True, padx=5, pady=5)

        # Save Button
        self.save_btn = tk.Button(self.root, text="SAVE MAP & MEASUREMENTS TO REGISTRY", command=self.save_to_registry, bg="#ff3333", fg="white", font=("Impact", 14), state="disabled")
        self.save_btn.pack(fill="x", padx=10, pady=10)

    # ==========================================
    # VISUAL MAP EDITOR METHODS
    # ==========================================
    def _safe_interp(self, target_pct, pct_arr, x_arr, y_arr):
        """True seam-safe interpolation using duplicated axis (pct-1, pct, pct+1)."""
        if len(pct_arr) == 0:
            return 0.0, 0.0
        
        t = target_pct % 1.0
        
        # Create extended arrays to safely interpolate across the 0.0/1.0 boundary
        ext_pct = np.concatenate([pct_arr - 1.0, pct_arr, pct_arr + 1.0])
        ext_x = np.concatenate([x_arr, x_arr, x_arr])
        ext_y = np.concatenate([y_arr, y_arr, y_arr])
        
        return np.interp(t, ext_pct, ext_x), np.interp(t, ext_pct, ext_y)

    def export_visual(self):
        """Export map visualization to PNG/PDF cleanly"""
        if self.vis_df is None:
            messagebox.showwarning("Warning", "No data loaded to export.")
            return
            
        file_path = filedialog.asksaveasfilename(
            defaultextension=".png", 
            filetypes=[("PNG Image", "*.png"), ("PDF Document", "*.pdf")],
            title="Save Map Visual"
        )
        if file_path:
            track_key, combo_key = self._get_keys()
            t_title = track_key if track_key else "Unknown Track"
            c_title = f" | {combo_key}" if combo_key else ""
            self.ax.set_title(f"Valor Track Map - {t_title}{c_title}\nGenerated: {datetime.now().strftime('%Y-%m-%d %H:%M')}", color="white")
            self.fig.savefig(file_path, facecolor=self.fig.get_facecolor(), bbox_inches='tight', dpi=150)
            self.ax.set_title("") # Clear title after save to restore clean UI look
            self.canvas_plot.draw_idle()
            messagebox.showinfo("Export Successful", f"Visual saved to {file_path}")

    def redraw_map(self, reset_view=False):
        """Redraw map while preserving user zoom/pan unless reset_view is requested."""
        self._redraw_job = None

        had_valid_view = False
        old_xlim = None
        old_ylim = None

        if not reset_view and self.vis_df is not None:
            try:
                old_xlim = self.ax.get_xlim()
                old_ylim = self.ax.get_ylim()

                if (
                    old_xlim is not None and old_ylim is not None and
                    np.isfinite(old_xlim).all() and np.isfinite(old_ylim).all() and
                    abs(old_xlim[1] - old_xlim[0]) > 1e-9 and
                    abs(old_ylim[1] - old_ylim[0]) > 1e-9
                ):
                    had_valid_view = True
            except Exception:
                had_valid_view = False

        self.ax.clear()
        self.ax.set_facecolor('#111')
        self.ax.set_aspect('equal', adjustable='datalim')
        self.ax.axis('off')

        if self.vis_df is None or "x" not in self.vis_df.columns:
            self.canvas_plot.draw_idle()
            return

        x = self.vis_df["x"].values
        y = self.vis_df["y"].values
        pct = self.vis_df["lap_dist_pct"].values

        overlay = self.overlay_mode.get()

        overlay_map = {
            "Speed": "speed",
            "Brake": "brake",
            "Throttle": "throttle",
            "LatG": "lat_accel",
            "Steering": "steering",
            "RPM": "rpm"
        }
        overlay_col = overlay_map.get(overlay)

        if overlay != "None":
            if overlay_col in self.vis_df.columns:
                z = np.abs(self.vis_df[overlay_col].values)

                if z.max() == z.min():
                    norm = plt.Normalize(vmin=z.min() - 0.1, vmax=z.max() + 0.1)
                else:
                    norm = plt.Normalize(vmin=z.min(), vmax=z.max())

                points = np.array([x, y]).T.reshape(-1, 1, 2)
                segments = np.concatenate([points[:-1], points[1:]], axis=1)

                cmap_choice = (
                    'plasma' if overlay == "Speed"
                    else 'Reds' if overlay == "Brake"
                    else 'Greens' if overlay == "Throttle"
                    else 'viridis'
                )

                lc = LineCollection(segments, cmap=cmap_choice, norm=norm)
                lc.set_array(z[:-1] if len(z) > 1 else z)
                lc.set_linewidth(3)
                self.ax.add_collection(lc)
                self.ax.plot(x, y, color="grey", alpha=0.1)
            else:
                self.ax.text(
                    0.5, 0.5,
                    f"Overlay Data '{overlay}' Not Found in CSV",
                    transform=self.ax.transAxes,
                    ha='center', va='center',
                    color='#ff3333',
                    fontsize=12, weight='bold',
                    bbox=dict(facecolor='#111111', alpha=0.9, edgecolor='#ff3333', boxstyle='round,pad=0.5'),
                    zorder=10
                )
                self.ax.plot(x, y, color="#555555", linewidth=2, zorder=1)
        else:
            self.ax.plot(x, y, color="#555555", linewidth=2, zorder=1)

        idx = self.selected_turn_var.get()
        if 0 <= idx < len(self.structural_map):
            t = self.structural_map[idx]
            self._draw_turn_highlight(idx, t, x, y, pct)

        if had_valid_view:
            try:
                self.ax.set_xlim(old_xlim)
                self.ax.set_ylim(old_ylim)
            except Exception:
                self.ax.relim()
                self.ax.autoscale_view()
        else:
            self.ax.relim()
            self.ax.autoscale_view()

        self.canvas_plot.draw_idle()

    def _draw_turn_highlight(self, idx, t, x, y, pct):
        """Safe highlighted turn drawing passing idx context cleanly."""
        start, apex, end = t.get("start", 0.0), t.get("apex", 0.0), t.get("end", 0.0)
        
        # Seam-safe track highlight extraction
        if start <= end:
            mask = (pct >= start) & (pct <= end)
            if np.any(mask):
                self.ax.plot(x[mask], y[mask], color="#00ffcc", linewidth=4, zorder=2)
        else:
            # Draw in two pieces to prevent bridging the seam
            mask1 = pct >= start
            mask2 = pct <= end
            if np.any(mask1):
                self.ax.plot(x[mask1], y[mask1], color="#00ffcc", linewidth=4, zorder=2)
            if np.any(mask2):
                self.ax.plot(x[mask2], y[mask2], color="#00ffcc", linewidth=4, zorder=2)
        
        # Seam-safe marker interpolation
        sx, sy = self._safe_interp(start, pct, x, y)
        ax_x, ax_y = self._safe_interp(apex, pct, x, y)
        ex, ey = self._safe_interp(end, pct, x, y)

        # Base Markers
        self.ax.scatter(sx, sy, c="#33ff99", s=100, marker='o', edgecolors='white', zorder=3, label="Start")
        self.ax.scatter(ax_x, ax_y, c="#ffaa00", s=150, marker='*', edgecolors='white', zorder=3, label="Apex")
        self.ax.scatter(ex, ey, c="#ff3333", s=100, marker='s', edgecolors='white', zorder=3, label="End")

        # Telemetry Markers & UI Box Summaries
        if idx < len(self.combo_profiles):
            p = self.combo_profiles[idx]
            
            if p.get("brake_start") is not None:
                bx, by = self._safe_interp(p["brake_start"], pct, x, y)
                self.ax.scatter(bx, by, c="red", s=60, marker='X', zorder=4, label="Brk Start")
                
            if p.get("throttle_pickup") is not None:
                tx, ty = self._safe_interp(p["throttle_pickup"], pct, x, y)
                self.ax.scatter(tx, ty, c="#00ff00", s=60, marker='^', zorder=4, label="Thr Pickup")
                
            if p.get("full_throttle") is not None:
                fx, fy = self._safe_interp(p["full_throttle"], pct, x, y)
                self.ax.scatter(fx, fy, c="#00cc00", s=60, marker='D', zorder=4, label="Full Thr")
            
            if p.get("min_speed") is not None:
                ms_pct = p.get("p_min_speed")
                if ms_pct is None and p.get("min_speed_phase") is not None:
                    ms_pct = (start + p.get("min_speed_phase", 0) * forward_dist(start, end)) % 1.0
                if ms_pct is not None:
                    mx, my = self._safe_interp(ms_pct, pct, x, y)
                    self.ax.scatter(mx, my, c="cyan", s=60, marker='P', zorder=4, label="Min Speed")
            
            if p.get("boundary_cutoff_warning"):
                self.ax.text(sx, sy + 20, "⚠ BRAKE/THR CUTOFF", color="red", fontsize=10, weight='bold', ha='center')

            # Render Telemetry Summary Text Box if data is available
            summary = [f"Turn: {p.get('name', 'N/A')}"]
            if p.get("min_speed") is not None: summary.append(f"Min Spd: {p.get('min_speed'):.1f} mph")
            if p.get("latg_peak") is not None: summary.append(f"LatG: {p.get('latg_peak')}g")
            if p.get("brake_peak_val") is not None: summary.append(f"Brake: {p.get('brake_peak_val'):.0f}%")
            if p.get("gear_min") is not None: summary.append(f"Min Gear: {p.get('gear_min')}")
            
            text_str = "\n".join(summary)
            self.ax.text(0.02, 0.98, text_str, transform=self.ax.transAxes, verticalalignment='top',
                         color='#00ffcc', fontsize=10, weight='bold',
                         bbox=dict(facecolor='#111111', alpha=0.8, edgecolor='#333333', boxstyle='round,pad=0.5'))

        # Safe Legend Deduplication
        handles, labels = self.ax.get_legend_handles_labels()
        by_label = dict(zip(labels, handles))
        if by_label:
            self.ax.legend(by_label.values(), by_label.keys(), loc="upper right", facecolor="#111", edgecolor="grey", labelcolor="white")

    def _get_nearest_track_pct(self, event_x, event_y):
        if self.vis_df is None: return None
        dx = self.vis_df["x"].values - event_x
        dy = self.vis_df["y"].values - event_y
        dist = dx**2 + dy**2
        min_idx = dist.argmin()
        return self.vis_df["lap_dist_pct"].iloc[min_idx]

    def _get_px_dist_to_marker(self, m_pct, event_px_x, event_px_y):
        """Measures marker proximity strictly in display pixels for zoom-independent tolerance."""
        mx, my = self._safe_interp(m_pct, self.vis_df["lap_dist_pct"].values, self.vis_df["x"].values, self.vis_df["y"].values)
        marker_px = self.ax.transData.transform((mx, my))
        return np.sqrt((marker_px[0] - event_px_x)**2 + (marker_px[1] - event_px_y)**2)

    def on_map_click(self, event):
        if event.inaxes != self.ax or self.vis_df is None: return
        idx = self.selected_turn_var.get()
        if not (0 <= idx < len(self.structural_map)): return
        if self.nav_toolbar.mode != "": return  # Disable dragging if zooming/panning

        t = self.structural_map[idx]
        
        d_start = self._get_px_dist_to_marker(t["start"], event.x, event.y)
        d_apex = self._get_px_dist_to_marker(t["apex"], event.x, event.y)
        d_end = self._get_px_dist_to_marker(t["end"], event.x, event.y)

        min_d = min(d_start, d_apex, d_end)
        if min_d < self.drag_tolerance:
            if min_d == d_start: self.drag_marker_type = "start"
            elif min_d == d_apex: self.drag_marker_type = "apex"
            else: self.drag_marker_type = "end"

    def on_map_drag(self, event):
        if self.drag_marker_type is None or event.inaxes != self.ax: return
        if event.xdata is None or event.ydata is None: return  # Guard for out-of-bounds drag
        idx = self.selected_turn_var.get()
        proposed = self._get_nearest_track_pct(event.xdata, event.ydata)
        
        t = self.structural_map[idx]
        
        # Clamp Logic: Prevent impossible geometries and reverse direction drags
        start = proposed if self.drag_marker_type == "start" else t["start"]
        apex  = proposed if self.drag_marker_type == "apex" else t["apex"]
        end   = proposed if self.drag_marker_type == "end" else t["end"]
        
        d_sa = forward_dist(start, apex)
        d_ae = forward_dist(apex, end)
        d_se = forward_dist(start, end)
        
        if d_sa < 0.001 or d_ae < 0.001 or d_se > 0.35:
            return  # Refuse update if dragging creates mathematically invalid boundaries
        
        # Sync Map and UI safely
        self.structural_map[idx][self.drag_marker_type] = proposed
        self._is_syncing_ui = True
        ui_refs = self.ui_turn_refs[idx]
        ui_refs[f"var_{self.drag_marker_type}"].set(f"{proposed:.4f}")
        self._is_syncing_ui = False
        
        self.redraw_map(reset_view=False)

    def on_map_release(self, event):
        if self.drag_marker_type is not None:
            self.drag_marker_type = None
            self.recalculate_from_ui()

    # ==========================================
    # FILE I/O AND NORMALIZE
    # ==========================================
    def browse_csv(self):
        file = filedialog.askopenfilename(filetypes=[("CSV Files", "*.csv")])
        if file:
            self.csv_path.set(file)

    def _get_keys(self):
        track_or = self.override_track.get().strip()
        combo_or = self.override_combo.get().strip()
        if track_or or combo_or:
            return track_or, combo_or
        track = self.selected_track.get()
        car = self.selected_car.get()
        if track and car:
            t_key = IRACING_TRACKS[track]
            return t_key, f"{t_key}_{IRACING_CARS[car]}"
        return None, None

    def update_preview(self, *args):
        track_key, combo_key = self._get_keys()
        if not track_key or not combo_key:
            self.preview_key.set("Target Key: [Select Track & Car]")
            return

        self.preview_key.set(f"Map: {track_key} | Combo: {combo_key}")

        map_exists = False
        if os.path.exists(self.map_file):
            try:
                with open(self.map_file, "r") as f:
                    corner_maps = json.load(f)
                map_exists = track_key in corner_maps
            except Exception:
                pass

        self.status_map.set(f"Canonical Map Status: {'AVAILABLE IN REGISTRY (Ready to Load)' if map_exists else 'NOT FOUND (Draft New Map needed)'}")

    def append_report(self, text):
        self.report_text.config(state="normal")
        self.report_text.insert(tk.END, text + "\n")
        self.report_text.config(state="disabled")
        self.report_text.see(tk.END)

    def clear_report(self):
        self.report_text.config(state="normal")
        self.report_text.delete(1.0, tk.END)
        self.report_text.config(state="disabled")

    # ==========================================
    # STAGE 1: MAP ARCHITECT
    # ==========================================
    def load_canonical_map(self):
        track_key, _ = self._get_keys()
        if not track_key:
            messagebox.showwarning("Warning", "Select a track first.")
            return

        if not os.path.exists(self.map_file):
            messagebox.showerror("Error", "No map registry file found.")
            return

        try:
            with open(self.map_file, "r") as f:
                maps = json.load(f)

            if track_key not in maps:
                messagebox.showinfo("Not Found", f"No saved map found for {track_key}. Please draft a new one.")
                return

            self.structural_map = []
            for t in maps[track_key]:
                norm_t = {
                    "name": t.get("name", "Unknown Turn"),
                    "index": t.get("index", 0),
                    "dir": t.get("dir", "L"),
                    "start": t.get("start", 0.0),
                    "apex": t.get("apex", 0.0),
                    "end": t.get("end", 0.0),
                    "manual_review": t.get("manual_review", False),
                    "map_quality_flags": t.get("map_quality_flags", []),
                    "repair_notes": t.get("repair_notes", []),
                    "validation_notes": t.get("validation_notes", []),
                    "geometry_flags": t.get("geometry_flags", []),
                    "continuity_flags": t.get("continuity_flags", []),
                    "requires_manual_review": t.get("requires_manual_review", True),
                    "confidence_score": t.get("confidence_score", 0),
                    "confidence": t.get("confidence", "Low")
                }
                self.structural_map.append(norm_t)

            self._validate_structural_map()

            self.combo_profiles = []
            self.generation_report = {
                "mode": "loaded_map",
                "final_count": len(self.structural_map),
                "target_count": OFFICIAL_TURN_COUNTS.get(track_key, "N/A"),
                "map_key": track_key
            }

            path = self.csv_path.get()
            if path and os.path.exists(path):
                self._load_and_normalize(path)
                self.redraw_map(reset_view=True)

            self.clear_report()
            self.append_report("=== CANONICAL MAP LOADED ===")
            self.append_report(f"Track: {track_key}")
            self.append_report(f"Turns Loaded: {len(self.structural_map)}")
            self.append_report("Ready for Stage 2: Telemetry Measurement.")

            self.render_ui_list()
            self.save_btn.config(state="normal")
            self.refresh_report()

        except Exception as e:
            messagebox.showerror("Error", f"Failed to load map: {e}")

    def draft_new_map(self):
        path = self.csv_path.get()
        if not path or not os.path.exists(path):
            messagebox.showerror("Error", "Select a CSV to draft the map from.")
            return

        self.clear_report()
        self.append_report("=== STAGE 1: DRAFTING NEW MAP ===")
        self.append_report("Warning: Map is generated from smoothed helper data. Review required.")

        try:
            df = self._load_and_normalize(path)
            if df is None:
                return
            helper_df = self._resample_data(df)

            raw_corners = self._detect_raw_corners(helper_df)
            refined_corners, split_count, amb_splits = self._refine_and_split(raw_corners, helper_df)
            merged_corners, merges, seam_merges = self._merge_kinks_and_seams(refined_corners)
            final_corners, overlap_repairs = self._repair_continuity(merged_corners)

            self.structural_map = []
            for i, c in enumerate(final_corners):
                struct = {
                    "name": f"Turn {i+1}",
                    "index": i + 1,
                    "dir": c["dir"],
                    "start": round(c["start"], 4),
                    "apex": round(c["apex"], 4),
                    "end": round(c["end"], 4),
                    "manual_review": False,
                    "map_quality_flags": c.get("map_quality_flags", []),
                    "repair_notes": c.get("repair_notes", [])
                }
                self.structural_map.append(struct)

            self._validate_structural_map()

            self.combo_profiles = []
            track_key, _ = self._get_keys()
            target_count = OFFICIAL_TURN_COUNTS.get(track_key, "N/A")

            self.generation_report = {
                "mode": "drafted_map",
                "raw_candidates": len(raw_corners),
                "post_refine_count": len(refined_corners),
                "splits": split_count,
                "ambiguous_splits": amb_splits,
                "post_merge_count": len(merged_corners),
                "merges": merges,
                "seam_merges": seam_merges,
                "overlap_repairs": overlap_repairs,
                "final_count": len(final_corners),
                "target_count": target_count
            }

            self.render_ui_list()
            self.save_btn.config(state="normal")
            self.refresh_report()
            self.redraw_map(reset_view=True)

        except Exception as e:
            messagebox.showerror("Pipeline Error", str(e))

    # ==========================================
    # VALIDATION PASS
    # ==========================================
    def _validate_structural_map(self):
        n = len(self.structural_map)
        for i, t in enumerate(self.structural_map):
            geom_flags = []
            cont_flags = []
            val_notes = []
            repair_notes = t.get("repair_notes", [])

            start, apex, end = t["start"], t["apex"], t["end"]

            uw_apex = forward_dist(start, apex)
            uw_end = forward_dist(start, end)

            if uw_end <= uw_apex or uw_apex == 0 or uw_end == 0:
                geom_flags.append("impossible_ordering")
                val_notes.append("Impossible start/apex/end ordering.")

            if uw_end < 0.005:
                geom_flags.append("suspicious_tiny_span")
                val_notes.append("Turn span is suspiciously tiny (< 0.5%).")
            elif uw_end > 0.15:
                geom_flags.append("suspicious_huge_span")
                val_notes.append("Turn span is suspiciously huge (> 15%).")

            if n > 1:
                next_t = self.structural_map[(i + 1) % n]
                gap = lap_dist_diff(end, next_t["start"])

                if gap < -0.002:
                    cont_flags.append("unresolved_overlap")
                    val_notes.append("Unresolved overlap with the next turn.")
                elif gap > 0.15:
                    cont_flags.append("suspicious_huge_gap")
                    val_notes.append("Suspiciously huge gap to the next turn.")

            map_q_flags = t.get("map_quality_flags", [])
            if not t.get("manual_review", False):
                val_notes.append("Draft turn requires manual review.")

            t["geometry_flags"] = geom_flags
            t["continuity_flags"] = cont_flags
            t["validation_notes"] = list(dict.fromkeys(val_notes))
            t["repair_notes"] = repair_notes

            c_score, c_level, req_rev = self._score_structural_confidence(t, map_q_flags, geom_flags, cont_flags)
            t["confidence_score"] = c_score
            t["confidence"] = c_level
            t["requires_manual_review"] = (not t.get("manual_review", False)) or req_rev

    def _score_structural_confidence(self, t, map_q_flags, geom_flags, cont_flags):
        score = 100
        req_rev = False

        if not t.get("manual_review", False):
            score -= 15

        if "impossible_ordering" in geom_flags:
            score -= 50
            req_rev = True
        if "suspicious_tiny_span" in geom_flags:
            score -= 20
            req_rev = True
        if "suspicious_huge_span" in geom_flags:
            score -= 20
            req_rev = True

        if "unresolved_overlap" in cont_flags:
            score -= 40
            req_rev = True
        if "suspicious_huge_gap" in cont_flags:
            score -= 15

        if "ambiguous_complex" in map_q_flags:
            score -= 15
            req_rev = True
        if "double_apex_candidate" in map_q_flags:
            score -= 10
        if "chicane_element" in map_q_flags:
            score -= 5
        if "complex_split" in map_q_flags:
            score -= 5

        for note in t.get("repair_notes", []):
            if "Severe" in note:
                score -= 25
                req_rev = True
            else:
                score -= 5

        score = max(0, min(100, score))
        level = "High" if score >= 90 else "Medium" if score >= 70 else "Low"
        return score, level, req_rev

    def _score_profile_confidence(self, p, map_t):
        score = 100
        req_rev = False

        if not map_t.get("manual_review", False):
            score -= 15

        snap_flags = p.get("snap_flags", [])
        if "collapsed_start_apex" in snap_flags or "collapsed_apex_end" in snap_flags:
            score -= 40
            req_rev = True
        if "extremely_short_segment" in snap_flags:
            score -= 30
            req_rev = True
        if "fallback_snap_used" in snap_flags:
            score -= 20
            req_rev = True
        if "seam_sensitive_snap" in snap_flags:
            score -= 10
        if "large_start_snap_error" in snap_flags:
            score -= 15
            req_rev = True
        if "large_apex_snap_error" in snap_flags:
            score -= 15
        if "large_end_snap_error" in snap_flags:
            score -= 15
            req_rev = True

        if len(snap_flags) >= 2:
            score -= 20

        if p.get("zones_are_approximate"):
            score -= 40
            req_rev = True

        if p.get("boundary_cutoff_warning"):
            score -= 20
            req_rev = True

        notes = p.get("validation_notes", [])
        if "brake_channel_missing" in notes:
            score -= 15
        if "throttle_channel_missing" in notes:
            score -= 15
        if "steering_channel_missing" in notes:
            score -= 15

        measured = p.get("measured_fields", [])
        if "min_speed" not in measured:
            score -= 25

        score = max(0, min(100, score))
        level = "High" if score >= 90 else "Medium" if score >= 70 else "Low"
        return score, level, req_rev

    # ==========================================
    # STAGE 2: MEASUREMENT ENGINE
    # ==========================================
    def _validate_post_snap(self, t_start, t_apex, t_end, s_start, s_apex, s_end):
        flags, warns = [], []
        uw_apex = forward_dist(s_start, s_apex)
        uw_end = forward_dist(s_start, s_end)

        if uw_apex <= 0:
            flags.append("invalid_post_snap_ordering")
            warns.append("Post-snap apex is not strictly after start.")
        if uw_end <= uw_apex:
            flags.append("invalid_post_snap_ordering")
            warns.append("Post-snap end is not strictly after apex.")

        if forward_dist(s_start, s_end) < 0.005:
            flags.append("extremely_short_segment")
            warns.append("Post-snap segment is extremely short (< 0.5%).")

        if abs(lap_dist_diff(t_start, s_start)) > 0.05:
            flags.append("large_start_snap_error")
            warns.append("Snapped start is far (>5%) from canonical start.")

        if abs(lap_dist_diff(t_apex, s_apex)) > 0.05:
            flags.append("large_apex_snap_error")
            warns.append("Snapped apex is far (>5%) from canonical apex.")

        if abs(lap_dist_diff(t_end, s_end)) > 0.05:
            flags.append("large_end_snap_error")
            warns.append("Snapped end is far (>5%) from canonical end.")

        return flags, warns

    def _get_snapped_turn_bounds(self, t, df):
        warnings = []
        flags = []
        if df is None or df.empty:
            return t["start"], t["apex"], t["end"], ["missing_raw_df"], ["Raw DataFrame missing."]

        pcts = df["lap_dist_pct"].to_numpy()
        n = len(pcts)

        diffs = np.abs([lap_dist_diff(t["start"], p) for p in pcts])
        start_idx = int(np.argmin(diffs))

        expected_apex_uw = forward_dist(t["start"], t["apex"])
        expected_end_uw = forward_dist(t["start"], t["end"])

        if expected_end_uw <= expected_apex_uw:
            expected_end_uw = expected_apex_uw + 0.001

        apex_idx = start_idx
        min_apex_diff = 2.0
        max_search = min(n, int(n * 0.4))

        for i in range(1, max_search):
            idx = (start_idx + i) % n
            d = forward_dist(pcts[start_idx], pcts[idx])
            if d > expected_end_uw + 0.05:
                break
            diff = abs(d - expected_apex_uw)
            if diff < min_apex_diff:
                min_apex_diff = diff
                apex_idx = idx

        end_idx = apex_idx
        min_end_diff = 2.0
        expected_rem = forward_dist(t["apex"], t["end"])

        for i in range(1, max_search):
            idx = (apex_idx + i) % n
            d = forward_dist(pcts[apex_idx], pcts[idx])
            if d > expected_rem + 0.05:
                break
            diff = abs(d - expected_rem)
            if diff < min_end_diff:
                min_end_diff = diff
                end_idx = idx

        def next_valid_idx(curr_idx):
            for i in range(1, 20):
                nx = (curr_idx + i) % n
                if forward_dist(pcts[curr_idx], pcts[nx]) > 1e-6:
                    return nx
            return (curr_idx + 1) % n

        if start_idx == apex_idx or forward_dist(pcts[start_idx], pcts[apex_idx]) < 1e-6:
            flags.append("collapsed_start_apex")
            flags.append("fallback_snap_used")
            warnings.append("Start and Apex collapsed onto same point. Used forward search fallback.")
            apex_idx = next_valid_idx(start_idx)
            if apex_idx == end_idx:
                end_idx = next_valid_idx(apex_idx)

        if apex_idx == end_idx or forward_dist(pcts[apex_idx], pcts[end_idx]) < 1e-6:
            flags.append("collapsed_apex_end")
            flags.append("fallback_snap_used")
            warnings.append("Apex and End collapsed onto same point. Used forward search fallback.")
            end_idx = next_valid_idx(apex_idx)

        s_start, s_apex, s_end = float(pcts[start_idx]), float(pcts[apex_idx]), float(pcts[end_idx])
        vs_flags, vs_warns = self._validate_post_snap(t["start"], t["apex"], t["end"], s_start, s_apex, s_end)
        flags.extend(vs_flags)
        warnings.extend(vs_warns)

        if abs(lap_dist_diff(t["start"], s_start)) > 0.05 or abs(lap_dist_diff(t["end"], s_end)) > 0.05:
            flags.append("seam_sensitive_snap")

        flags = list(dict.fromkeys(flags))
        warnings = list(dict.fromkeys(warnings))

        return s_start, s_apex, s_end, flags, warnings

    def measure_telemetry(self, reset_view=True):
        path = self.csv_path.get()
        if not path or not os.path.exists(path):
            messagebox.showerror("Error", "Select a CSV to measure.")
            return

        if not self.structural_map:
            messagebox.showerror("Error", "Load or Draft a Canonical Map first.")
            return

        self._sync_ui_to_map()

        try:
            if self.raw_df is None:
                self._load_and_normalize(path)
            df = self.raw_df
            self.combo_profiles = []

            approx_count = 0
            snapping_warnings = 0

            for t in self.structural_map:
                snap_start, snap_apex, snap_end, snap_flags, snap_warns = self._get_snapped_turn_bounds(t, df)
                seg = extract_segment(df, snap_start, snap_end)

                prof = {
                    "name": t["name"],
                    "start": snap_start,
                    "apex": snap_apex,
                    "end": snap_end,
                    "dir": t["dir"],
                    "profile_source": "raw_csv",
                    "boundary_source": "reviewed_canonical_map" if t.get("manual_review") else "unreviewed_draft_map",
                    "measured_fields": [],
                    "derived_fields": [],
                    "snap_flags": snap_flags,
                    "validation_notes": list(snap_warns),
                    "repair_notes": [],
                    "zones_are_approximate": False,
                    "boundary_cutoff_warning": False
                }

                if snap_warns:
                    snapping_warnings += len(snap_warns)

                if "brake" not in df.columns:
                    prof["validation_notes"].append("brake_channel_missing")
                if "throttle" not in df.columns:
                    prof["validation_notes"].append("throttle_channel_missing")
                if "steering" not in df.columns:
                    prof["validation_notes"].append("steering_channel_missing")

                if seg.empty or len(seg) < 5:
                    prof["validation_notes"].append("Raw segment almost empty. Measurements severely compromised.")
                    prof["zones_are_approximate"] = True
                    approx_count += 1

                    c_score, c_level, req_rev = self._score_profile_confidence(prof, t)
                    prof["profile_confidence_score"] = c_score
                    prof["profile_confidence"] = c_level
                    prof["requires_manual_review"] = req_rev
                    self.combo_profiles.append(prof)
                    continue

                lap = seg["lap_dist_pct"].to_numpy()
                speed = seg["speed"].to_numpy()
                steer = seg["steering"].abs().to_numpy() if "steering" in seg.columns else np.zeros_like(speed)
                latg = seg["lat_accel"].abs().to_numpy() if "lat_accel" in seg.columns else np.zeros_like(speed)
                brake = seg["brake"].to_numpy() if "brake" in seg.columns else np.zeros_like(speed)
                throttle = seg["throttle"].to_numpy() if "throttle" in seg.columns else np.zeros_like(speed)

                peak_latg_idx = latg.argmax()
                peak_steer_idx = steer.argmax() if "steering" in seg.columns else peak_latg_idx
                core_dyn_idx = peak_latg_idx if latg[peak_latg_idx] > 0.3 else peak_steer_idx

                idx_turn_in = find_dynamic_threshold_idx(latg, core_dyn_idx, 0.10, NOISE_FLOOR_LATG, -1)
                idx_track_out = find_dynamic_threshold_idx(latg, core_dyn_idx, 0.10, NOISE_FLOOR_LATG, 1)

                p_turn_in = float(lap[idx_turn_in])
                p_track_out = float(lap[idx_track_out])
                
                # --- PRE-COMPUTE BRAKE PEAK FOR CONTEXT CHECKING ---
                p_brk_start, p_brk_peak, p_brk_rel = None, None, None
                brk_peak_val = 0.0
                if "brake" in seg.columns and np.any(brake > NOISE_FLOOR_BRAKE):
                    peak_brk_idx = brake.argmax()
                    brk_peak_val = float(brake[peak_brk_idx])
                    start_brk_idx = find_dynamic_threshold_idx(brake, peak_brk_idx, 0.05, NOISE_FLOOR_BRAKE, -1)
                    rel_brk_idx = find_dynamic_threshold_idx(brake, peak_brk_idx, 0.05, NOISE_FLOOR_BRAKE, 1)

                    p_brk_start = float(lap[start_brk_idx])
                    p_brk_peak = float(lap[peak_brk_idx])
                    p_brk_rel = float(lap[rel_brk_idx])

                # --- MINIMUM SPEED ACCURACY & VALIDATION FIX ---
                core_mask = get_seam_safe_mask(lap, p_turn_in, p_track_out)

                if snap_start > snap_end:
                    prof["validation_notes"].append("Seam-sensitive ambiguity in segment bounds.")

                if forward_dist(p_turn_in, p_track_out) < 0.005 or idx_turn_in == idx_track_out:
                    min_spd_idx = speed.argmin() # Fallback
                    prof["validation_notes"].append("Core bounds invalid/collapsed; min speed measured across full wide segment.")
                elif np.any(core_mask) and np.sum(core_mask) >= 3:
                    core_speed = speed[core_mask]
                    min_spd_val = core_speed.min()
                    min_spd_idx = np.where((speed == min_spd_val) & core_mask)[0][0]

                    if min_spd_val == core_speed[0] or min_spd_val == core_speed[-1]:
                        prof["validation_notes"].append("Min speed possibly outside realistic corner core (found on core boundary).")
                        
                    # Advanced context verification
                    if p_brk_peak is not None:
                        ctx_min_spd = float(lap[min_spd_idx])
                        if forward_dist(p_brk_peak, ctx_min_spd) > 0.2:
                            prof["validation_notes"].append("Context: Min speed is suspiciously far from brake peak.")
                else:
                    min_spd_idx = speed.argmin() # Fallback
                    prof["validation_notes"].append("Tiny core region; min speed measured across full wide segment.")

                p_min_speed = float(lap[min_spd_idx])

                p_thr_pickup, p_thr_full = None, None
                if "throttle" in seg.columns and np.any(throttle > NOISE_FLOOR_THROTTLE):
                    post_apex_thr = throttle[min_spd_idx:]
                    if len(post_apex_thr) > 0 and np.any(post_apex_thr > NOISE_FLOOR_THROTTLE):
                        pickup_offset = np.where(post_apex_thr > NOISE_FLOOR_THROTTLE)[0][0]
                        p_thr_pickup = float(lap[min_spd_idx + pickup_offset])
                    if len(post_apex_thr) > 0 and np.any(post_apex_thr > 95.0):
                        full_offset = np.where(post_apex_thr > 95.0)[0][0]
                        p_thr_full = float(lap[min_spd_idx + full_offset])

                if p_brk_start is not None and abs(lap_dist_diff(snap_start, p_brk_start)) < 0.005:
                    prof["boundary_cutoff_warning"] = True
                    prof["validation_notes"].append("Start boundary cuts off brake zone.")
                
                if p_thr_full is not None and abs(lap_dist_diff(snap_end, p_thr_full)) < 0.005:
                    prof["boundary_cutoff_warning"] = True
                    prof["validation_notes"].append("End boundary cuts off full throttle zone.")

                uw_end = forward_dist(snap_start, snap_end)

                def make_phase(val):
                    if val is None:
                        return None
                    d = forward_dist(snap_start, val)
                    return safe_phase(d, uw_end)

                prof["turn_in"] = p_turn_in
                prof["track_out_end"] = p_track_out
                prof["brake_start"] = p_brk_start
                prof["brake_peak"] = p_brk_peak
                prof["brake_release"] = p_brk_rel
                prof["throttle_pickup"] = p_thr_pickup
                prof["full_throttle"] = p_thr_full

                # Extremely safe absolute coordinate storage for robust minimum speed rendering
                prof["p_min_speed"] = p_min_speed

                prof["brake_on_phase"] = make_phase(p_brk_start)
                prof["turn_in_phase"] = make_phase(p_turn_in)
                prof["min_speed_phase"] = make_phase(p_min_speed)
                prof["throttle_pickup_phase"] = make_phase(p_thr_pickup)
                prof["track_out_phase"] = make_phase(p_track_out)

                prof["derived_fields"] = ["turn_in", "track_out_end"]
                if "brake" in df.columns:
                    prof["derived_fields"].extend(["brake_start", "brake_peak", "brake_release"])
                if "throttle" in df.columns:
                    prof["derived_fields"].extend(["throttle_pickup", "full_throttle"])

                prof["min_speed"] = round(float(speed[min_spd_idx]), 2)
                prof["brake_peak_val"] = round(brk_peak_val, 2) if "brake" in df.columns else None
                prof["steer_peak"] = round(float(steer.max()), 4) if "steering" in df.columns else None
                prof["latg_peak"] = round(float(latg.max()), 4)
                prof["corner_type"] = "high_speed" if prof["min_speed"] > 85 else "medium_speed" if prof["min_speed"] > 55 else "slow_hairpin"

                prof["measured_fields"] = ["min_speed", "latg_peak", "corner_type"]
                if "brake" in df.columns:
                    prof["measured_fields"].append("brake_peak_val")
                if "steering" in df.columns:
                    prof["measured_fields"].append("steer_peak")

                if "rpm" in seg.columns:
                    prof["rpm_peak"] = int(seg["rpm"].max())
                    prof["measured_fields"].append("rpm_peak")
                if "gear" in seg.columns:
                    prof["gear_min"] = int(seg["gear"].min())
                    prof["measured_fields"].append("gear_min")

                c_score, c_level, req_rev = self._score_profile_confidence(prof, t)
                prof["profile_confidence_score"] = c_score
                prof["profile_confidence"] = c_level
                prof["requires_manual_review"] = req_rev

                self.combo_profiles.append(prof)

            target = OFFICIAL_TURN_COUNTS.get(self._get_keys()[0], "N/A")
            self.generation_report["mode"] = "measurement_pass"
            self.generation_report["approximate_profiles"] = approx_count
            self.generation_report["snapping_warnings"] = snapping_warnings
            self.generation_report["target_count"] = target

            self.render_ui_list()
            self.refresh_report()
            self.redraw_map(reset_view=reset_view)

        except Exception as e:
            import traceback
            traceback.print_exc()
            messagebox.showerror("Pipeline Error", str(e))

    # ==========================================
    # DATA PIPELINE BACKEND
    # ==========================================
    def _load_and_normalize(self, path):
        df = pd.read_csv(path)
        col_map = {}
        for col in df.columns:
            c_low = col.lower()
            if re.search(r"^(lapdistpct|lap_dist_pct|lapdist|dist|pct)$", c_low):
                col_map[col] = "lap_dist_pct"
            elif re.search(r"^(speed|velo|mph|kph)$", c_low):
                col_map[col] = "speed"
            elif re.search(r"^(brake|brk)$", c_low):
                col_map[col] = "brake"
            elif re.search(r"^(throttle|gas|thr)$", c_low):
                col_map[col] = "throttle"
            elif re.search(r"^(lataccel|g_lat|lat_accel)$", c_low):
                col_map[col] = "lat_accel"
            elif c_low == "lat":
                col_map[col] = "gps_lat"
            elif c_low == "lon":
                col_map[col] = "gps_lon"
            elif re.search(r"(steeringwheelangle|steering)", c_low):
                col_map[col] = "steering"
            elif re.search(r"(^rpm$|engine.*rpm|rpm_)", c_low):
                col_map[col] = "rpm"
            elif re.search(r"(^gear$|gearpos|gear_position)", c_low):
                col_map[col] = "gear"
        df.rename(columns=col_map, inplace=True)

        req_cols = ["lap_dist_pct", "speed", "gps_lat", "gps_lon", "lat_accel"]
        missing = [c for c in req_cols if c not in df.columns]
        if missing:
            messagebox.showerror("Validation Error", f"CSV missing required columns: {missing}")
            return None

        opt_cols = ["brake", "throttle", "steering", "rpm", "gear"]
        keep = req_cols + [c for c in opt_cols if c in df.columns]
        df = df[keep].dropna().copy()

        if "brake" in df.columns and df["brake"].max() <= 1.1:
            df["brake"] *= 100.0
        if "throttle" in df.columns and df["throttle"].max() <= 1.1:
            df["throttle"] *= 100.0
        if df["lap_dist_pct"].max() > 2.0:
            df["lap_dist_pct"] /= df["lap_dist_pct"].max()

        # Generate X/Y map coordinates
        x, y = latlon_to_xy(df["gps_lat"], df["gps_lon"])
        df["x"] = x
        df["y"] = y

        self.raw_df = df
        
        # Build stable, deduped, monotonically sorted reference for visual interpolation
        self.vis_df = df.sort_values("lap_dist_pct").drop_duplicates("lap_dist_pct").copy()

        return df

    def _resample_data(self, df, n_points=3500):
        df2 = df.sort_values("lap_dist_pct").drop_duplicates("lap_dist_pct").copy()
        lap = df2["lap_dist_pct"].to_numpy(dtype=float)
        target = np.linspace(0.0, 1.0, n_points)
        out = {"lap_dist_pct": target}
        for col in df2.columns:
            if col != "lap_dist_pct":
                out[col] = np.interp(target, lap, df2[col].to_numpy(dtype=float))
        return pd.DataFrame(out)

    def _detect_raw_corners(self, df):
        lap_pct = df["lap_dist_pct"].to_numpy(dtype=float)
        x, y = latlon_to_xy(df["gps_lat"], df["gps_lon"])
        dx, dy = np.gradient(moving_average(x, 15)), np.gradient(moving_average(y, 15))
        ddx, ddy = np.gradient(dx), np.gradient(dy)
        denom = np.power(dx * dx + dy * dy, 1.5) + 1e-9
        signed_curv = moving_average((dx * ddy - dy * ddx) / denom, 21)

        norm_curv = normalize_signal(np.abs(signed_curv))
        norm_latg = normalize_signal(moving_average(np.abs(df["lat_accel"]), 11))
        inv_speed = 1.0 - normalize_signal(df["speed"])

        score = 0.6 * norm_curv + 0.2 * norm_latg + 0.2 * inv_speed

        peak_cands = [
            i for i in range(len(score))
            if score[i] > score[i - 1] and score[i] >= score[(i + 1) % len(score)] and score[i] >= RAW_PEAK_THRESHOLD
        ]

        selected_peaks = []
        min_gap = max(10, int(len(score) * RAW_MIN_GAP_PCT))
        for idx in sorted(peak_cands, key=lambda k: score[k], reverse=True):
            if all(wrap_dist(lap_pct[idx], lap_pct[s]) > (min_gap / len(score)) for s in selected_peaks):
                selected_peaks.append(idx)
        selected_peaks.sort()

        corners = []
        for i, p_idx in enumerate(selected_peaks):
            left_val = self._find_valley(score, selected_peaks[i - 1], p_idx)
            right_val = self._find_valley(score, p_idx, selected_peaks[(i + 1) % len(selected_peaks)])
            span = wrap_dist(float(lap_pct[right_val]), float(lap_pct[left_val]))
            if span >= MIN_CORNER_SPAN_PCT:
                corners.append({
                    "start": float(lap_pct[left_val]),
                    "apex": float(lap_pct[p_idx]),
                    "end": float(lap_pct[right_val]),
                    "dir": "L" if signed_curv[p_idx] > 0 else "R",
                    "map_quality_flags": []
                })
        return corners

    def _find_valley(self, score, p1, p2):
        if p1 == p2:
            return p1
        idxs = []
        curr = p1
        while curr != p2:
            idxs.append(curr)
            curr = (curr + 1) % len(score)
        idxs.append(p2)
        return idxs[int(np.argmin([score[i] for i in idxs]))]

    def _refine_and_split(self, corners, df):
        refined = []
        splits = 0
        ambiguous_splits = 0

        for c in corners:
            span = wrap_dist(c["end"], c["start"])
            c["validation_notes"] = c.get("validation_notes", [])
            c["map_quality_flags"] = c.get("map_quality_flags", [])

            if span >= COMPLEX_CORNER_SPAN_PCT:
                seg = extract_segment(df, c["start"], c["end"])
                if len(seg) > 10:
                    speed = moving_average(seg["speed"].to_numpy(), 5)
                    speed_minima = count_local_minima(speed, 5)

                    steer = moving_average(seg["steering"].to_numpy(), 5) if "steering" in seg.columns else np.zeros(len(seg))
                    steer_sign = np.sign(steer)
                    crossings = np.where(np.diff(steer_sign) != 0)[0]

                    valid_splits = []
                    for cr in crossings:
                        pct = float(seg["lap_dist_pct"].iloc[cr])
                        if wrap_dist(pct, c["start"]) > 0.015 and wrap_dist(c["end"], pct) > 0.015:
                            if not valid_splits or wrap_dist(pct, valid_splits[-1]) > 0.015:
                                valid_splits.append(pct)

                    if len(valid_splits) == 1 and speed_minima > 1:
                        mid = valid_splits[0]
                        c1, c2 = c.copy(), c.copy()
                        c1["end"] = mid
                        c2["start"] = mid
                        c1["map_quality_flags"].append("complex_split")
                        c2["map_quality_flags"].append("complex_split")

                        seg1 = extract_segment(df, c1["start"], c1["end"])
                        seg2 = extract_segment(df, c2["start"], c2["end"])
                        if not seg1.empty:
                            c1["apex"] = float(seg1.loc[seg1["speed"].idxmin(), "lap_dist_pct"])
                        if not seg2.empty:
                            c2["apex"] = float(seg2.loc[seg2["speed"].idxmin(), "lap_dist_pct"])

                        refined.extend([c1, c2])
                        splits += 1
                        continue
                    elif speed_minima <= 1 and len(valid_splits) > 0:
                        c["map_quality_flags"].append("double_apex_candidate")
                    elif len(valid_splits) > 1:
                        c["map_quality_flags"].append("ambiguous_complex")
                        ambiguous_splits += 1

            refined.append(c)
        return refined, splits, ambiguous_splits

    def _merge_kinks_and_seams(self, corners):
        if not corners:
            return [], 0, 0
        merged = [corners[0]]
        merges, seam_merges = 0, 0
        for c in corners[1:]:
            prev = merged[-1]
            span_prev = wrap_dist(prev["end"], prev["start"])
            span_curr = wrap_dist(c["end"], c["start"])
            dist_between = wrap_dist(prev["end"], c["start"])

            if (span_curr < MICRO_CORNER_SPAN_PCT or span_prev < MICRO_CORNER_SPAN_PCT) or (prev["dir"] == c["dir"] and wrap_dist(c["apex"], prev["apex"]) < 0.012):
                prev["end"] = c["end"]
                if span_curr > span_prev:
                    prev["apex"] = c["apex"]
                merges += 1
            elif prev["dir"] != c["dir"] and dist_between < 0.015:
                prev["map_quality_flags"].append("chicane_element")
                c["map_quality_flags"].append("chicane_element")
                merged.append(c)
            else:
                merged.append(c)

        if len(merged) >= 2:
            first = merged[0]
            last = merged[-1]
            dist_seam = forward_dist(last["apex"], first["apex"])
            if first["dir"] == last["dir"] and dist_seam < 0.02:
                last["end"] = first["end"]
                if wrap_dist(first["end"], first["start"]) > wrap_dist(last["end"], last["start"]):
                    last["apex"] = first["apex"]
                merged = [last] + merged[1:-1]
                seam_merges += 1

        return merged, merges, seam_merges

    def _repair_continuity(self, corners):
        repairs = 0
        n = len(corners)
        if n < 2:
            return corners, repairs

        for _ in range(5):
            pass_repairs = 0
            for i in range(n):
                c1 = corners[i]
                c2 = corners[(i + 1) % n]
                gap = lap_dist_diff(c1["end"], c2["start"])

                if gap < -0.002:
                    ref = c1["start"]
                    uw_c1_end = forward_dist(ref, c1["end"])
                    uw_c2_start = forward_dist(ref, c2["start"])
                    if uw_c2_start > uw_c1_end:
                        uw_c2_start -= 1.0

                    mid = (uw_c1_end + uw_c2_start) / 2.0

                    uw_c1_apex = forward_dist(ref, c1["apex"])
                    uw_c2_apex = forward_dist(ref, c2["apex"])
                    if uw_c2_apex < uw_c1_apex:
                        uw_c2_apex += 1.0

                    if mid < uw_c1_apex + 0.001:
                        mid = uw_c1_apex + 0.001
                    if mid > uw_c2_apex - 0.001:
                        mid = uw_c2_apex - 0.001

                    new_bound = (ref + mid) % 1.0
                    c1["end"] = new_bound
                    c2["start"] = new_bound

                    if gap < -0.02:
                        c1.setdefault("repair_notes", []).append("Severe Overlap safely split.")
                        c2.setdefault("repair_notes", []).append("Severe Overlap safely split.")
                    else:
                        c1.setdefault("repair_notes", []).append("Minor Overlap safely split.")
                        c2.setdefault("repair_notes", []).append("Minor Overlap safely split.")

                    pass_repairs += 1

            repairs += pass_repairs
            if pass_repairs == 0:
                break

        return corners, repairs

    # ==========================================
    # UI ACTIONS & SAVING
    # ==========================================
    def renumber_turns(self):
        self._sync_ui_to_map()
        for i, t in enumerate(self.structural_map):
            t["index"] = i + 1
            if t["name"].lower().startswith("turn "):
                t["name"] = f"Turn {i + 1}"
        self._validate_structural_map()
        self.render_ui_list()

    def mark_all_reviewed(self):
        for ref in self.ui_turn_refs:
            ref["var_rev"].set(True)
        self._sync_ui_to_map()
        self._validate_structural_map()
        self.render_ui_list()

    def merge_selected_turn(self):
        idx = self.selected_turn_var.get()
        if idx < 0 or idx >= len(self.structural_map) - 1:
            return
        self._sync_ui_to_map()
        c1 = self.structural_map[idx]
        c2 = self.structural_map[idx + 1]

        span_c1 = forward_dist(c1["start"], c1["end"])
        span_c2 = forward_dist(c2["start"], c2["end"])

        c1["end"] = c2["end"]
        if span_c2 > span_c1:
            c1["apex"] = c2["apex"]

        self.structural_map.pop(idx + 1)
        self.selected_turn_var.set(-1)
        self._validate_structural_map()
        self.render_ui_list()
        self.redraw_map(reset_view=False)

    def split_selected_turn(self):
        idx = self.selected_turn_var.get()
        if idx < 0:
            return
        self._sync_ui_to_map()
        c = self.structural_map[idx]
        mid = (c["start"] + forward_dist(c["start"], c["end"]) / 2.0) % 1.0
        c1, c2 = c.copy(), c.copy()
        c1["end"] = mid
        c2["start"] = mid
        self.structural_map[idx] = c1
        self.structural_map.insert(idx + 1, c2)
        self.selected_turn_var.set(-1)
        self._validate_structural_map()
        self.render_ui_list()
        self.redraw_map(reset_view=False)

    def recalculate_from_ui(self):
        self._sync_ui_to_map()
        self._validate_structural_map()
        if self.combo_profiles:
            self.measure_telemetry(reset_view=False)
        else:
            self.render_ui_list()
            self.refresh_report()
            self.redraw_map(reset_view=False)

    def _sync_ui_to_map(self):
        for idx, ref in enumerate(self.ui_turn_refs):
            try:
                self.structural_map[idx]["start"] = float(ref["var_start"].get())
                self.structural_map[idx]["apex"] = float(ref["var_apex"].get())
                self.structural_map[idx]["end"] = float(ref["var_end"].get())
                self.structural_map[idx]["dir"] = ref["var_dir"].get()
                self.structural_map[idx]["name"] = ref["var_name"].get().strip()
                self.structural_map[idx]["manual_review"] = ref["var_rev"].get()
            except ValueError:
                pass # Fail silently if user clears the text box, will recalculate when valid

    def render_ui_list(self):
        for widget in self.scroll_frame.winfo_children():
            widget.destroy()
        self.ui_turn_refs = []
        for idx, t in enumerate(self.structural_map):
            bg_color = "#2a2a35" if t.get("manual_review") else "#4a1515"
            frame = tk.LabelFrame(self.scroll_frame, text=f"Index: {t['index']}", bg=bg_color, fg="#aaaaaa", font=("Consolas", 9), padx=10, pady=5)
            frame.pack(fill="x", padx=10, pady=5, expand=True)

            tk.Radiobutton(frame, variable=self.selected_turn_var, value=idx, bg=bg_color, selectcolor="#444").grid(row=0, column=0, sticky="w", rowspan=2)

            var_name = tk.StringVar(value=t["name"])
            var_dir = tk.StringVar(value=t["dir"])
            var_rev = tk.BooleanVar(value=t.get("manual_review", False))

            tk.Label(frame, text="Name:", bg=bg_color, fg="white").grid(row=0, column=1, sticky="e")
            tk.Entry(frame, textvariable=var_name, width=15, bg="#333", fg="#00ffcc", font=("Consolas", 10, "bold")).grid(row=0, column=2, sticky="w", padx=5)

            ttk.Combobox(frame, textvariable=var_dir, values=["L", "R"], width=3, state="readonly").grid(row=0, column=3, sticky="w", padx=5)
            tk.Checkbutton(frame, text="Reviewed (Canonical)", variable=var_rev, bg=bg_color, fg="#33ff99", selectcolor="#333").grid(row=0, column=7, sticky="e", padx=10)

            conf_color = "#33ff99" if t.get("confidence") == "High" else "#ffaa00" if t.get("confidence") == "Medium" else "#ff3333"
            conf_text = f"Map Conf: {t.get('confidence', 'Unk')} ({t.get('confidence_score', 0)})"
            tk.Label(frame, text=conf_text, bg=bg_color, fg=conf_color, font=("Consolas", 8, "bold")).grid(row=0, column=5, columnspan=2, sticky="w")

            var_start = tk.StringVar(value=f"{t['start']:.4f}")
            var_apex = tk.StringVar(value=f"{t['apex']:.4f}")
            var_end = tk.StringVar(value=f"{t['end']:.4f}")
            
            # Trace variables so manual typing updates the map in real-time safely
            var_start.trace_add("write", lambda *args: self._sync_and_draw())
            var_apex.trace_add("write", lambda *args: self._sync_and_draw())
            var_end.trace_add("write", lambda *args: self._sync_and_draw())
            
            tk.Label(frame, text="Start:", bg=bg_color, fg="white").grid(row=1, column=1, sticky="e")
            tk.Entry(frame, textvariable=var_start, width=8, bg="#222", fg="white").grid(row=1, column=2, sticky="w", padx=5)
            tk.Label(frame, text="Apex:", bg=bg_color, fg="white").grid(row=1, column=3, sticky="e")
            tk.Entry(frame, textvariable=var_apex, width=8, bg="#222", fg="white").grid(row=1, column=4, sticky="w", padx=5)
            tk.Label(frame, text="End:", bg=bg_color, fg="white").grid(row=1, column=5, sticky="e")
            tk.Entry(frame, textvariable=var_end, width=8, bg="#222", fg="white").grid(row=1, column=6, sticky="w", padx=5)

            p = self.combo_profiles[idx] if idx < len(self.combo_profiles) else {}
            if p:
                ms_str = f"{p.get('min_speed'):.1f} mph" if p.get("min_speed") is not None else "N/A"
                bp_str = f"{p.get('brake_peak_val'):.0f}%" if p.get("brake_peak_val") is not None else "N/A"
                bs_str = f"{p.get('brake_start') * 100:.2f}% lap" if p.get("brake_start") is not None else "N/A"
                ti_str = f"{p.get('turn_in') * 100:.2f}% lap" if p.get("turn_in") is not None else "N/A"
                tp_str = f"{p.get('throttle_pickup') * 100:.2f}% lap" if p.get("throttle_pickup") is not None else "N/A"

                prof_color = "#33ff99" if p.get("profile_confidence") == "High" else "#ffaa00" if p.get("profile_confidence") == "Medium" else "#ff3333"
                pconf_str = f"Prof Conf: {p.get('profile_confidence', 'Unk')} ({p.get('profile_confidence_score', 0)})"

                inf_str1 = f"[{pconf_str}] MEASURED: Min Speed: {ms_str} | Peak Brake: {bp_str} | Max LatG: {p.get('latg_peak', 0)}g"
                inf_str2 = f"           DERIVED : Brk Start: {bs_str} | Turn-In: {ti_str} | Thr Pickup: {tp_str}"

                tk.Label(frame, text=inf_str1, bg=bg_color, fg=prof_color, font=("Consolas", 8, "bold")).grid(row=3, column=1, columnspan=7, sticky="w", pady=(2, 0))
                tk.Label(frame, text=inf_str2, bg=bg_color, fg="#aaaaaa", font=("Consolas", 8)).grid(row=4, column=1, columnspan=7, sticky="w", pady=(2, 0))

            warns = t.get("geometry_flags", []) + t.get("continuity_flags", []) + t.get("map_quality_flags", []) + p.get("snap_flags", []) + p.get("validation_notes", [])
            if warns:
                tk.Label(frame, text=" | ".join(list(dict.fromkeys(warns))), bg=bg_color, fg="#ffaa00", font=("Consolas", 8)).grid(row=5, column=1, columnspan=7, sticky="w", pady=(2, 0))

            self.ui_turn_refs.append({
                "var_name": var_name,
                "var_start": var_start,
                "var_apex": var_apex,
                "var_end": var_end,
                "var_dir": var_dir,
                "var_rev": var_rev
            })
            
    def _sync_and_draw(self):
        if not self._is_syncing_ui:
            self._sync_ui_to_map()
            if self._redraw_job is not None:
                self.root.after_cancel(self._redraw_job)
            self._redraw_job = self.root.after(300, lambda: self.redraw_map(reset_view=False))

    def refresh_report(self):
        self.clear_report()
        self.append_report("=== ENGINEERING QA REPORT ===")

        mode = self.generation_report.get("mode", "UNKNOWN")

        self.append_report(f"\n1. ACTIVE MODE: {mode.upper().replace('_', ' ')}\n")

        self.append_report("2. STRUCTURAL METRICS")
        if mode in ["drafted_map"]:
            self.append_report(f"  - Raw Candidates Detected: {self.generation_report.get('raw_candidates', 0)}")
            self.append_report(f"  - Post-Refinement Count:   {self.generation_report.get('post_refine_count', 0)}")
            self.append_report(f"  - Complex Splits Done:     {self.generation_report.get('splits', 0)}")
            self.append_report(f"  - Ambiguous Splits Left:   {self.generation_report.get('ambiguous_splits', 0)}")
            self.append_report(f"  - Post-Merge Count:        {self.generation_report.get('post_merge_count', 0)}")
            self.append_report(f"  - Seam Merges Done:        {self.generation_report.get('seam_merges', 0)}")
            self.append_report(f"  - Overlap Repairs Made:    {self.generation_report.get('overlap_repairs', 0)}")

        final_count = len(self.structural_map)
        target = self.generation_report.get("target_count", "N/A")
        self.append_report(f"  - Final Turn Count:        {final_count}")
        if target != "N/A":
            self.append_report(f"  - Ref Target Count:        {target} (Info Only)")

        self.append_report("\n3. STRUCTURAL ANOMALIES")
        overlaps, huge_gaps, impossible_order, tiny_spans, huge_spans = 0, 0, 0, 0, 0
        unreviewed = sum(1 for t in self.structural_map if not t.get("manual_review"))

        for t in self.structural_map:
            if "unresolved_overlap" in t.get("continuity_flags", []):
                overlaps += 1
            if "suspicious_huge_gap" in t.get("continuity_flags", []):
                huge_gaps += 1
            if "impossible_ordering" in t.get("geometry_flags", []):
                impossible_order += 1
            if "suspicious_tiny_span" in t.get("geometry_flags", []):
                tiny_spans += 1
            if "suspicious_huge_span" in t.get("geometry_flags", []):
                huge_spans += 1

        self.append_report(f"  - Unresolved Overlaps:     {overlaps}")
        self.append_report(f"  - Suspicious Huge Gaps:    {huge_gaps}")
        self.append_report(f"  - Impossible Ordering:     {impossible_order}")
        self.append_report(f"  - Tiny Span Warnings:      {tiny_spans}")
        self.append_report(f"  - Huge Span Warnings:      {huge_spans}")
        self.append_report(f"  - Turns Missing Review:    {unreviewed}")

        if mode == "measurement_pass" or self.combo_profiles:
            large_snap_errs = 0
            fallback_snaps = 0
            missing_brake = 0
            missing_throttle = 0
            missing_steering = 0

            for p in self.combo_profiles:
                sf = p.get("snap_flags", [])
                vn = p.get("validation_notes", [])
                if any(x in sf for x in ["large_start_snap_error", "large_apex_snap_error", "large_end_snap_error"]):
                    large_snap_errs += 1
                if "fallback_snap_used" in sf:
                    fallback_snaps += 1
                if "brake_channel_missing" in vn:
                    missing_brake += 1
                if "throttle_channel_missing" in vn:
                    missing_throttle += 1
                if "steering_channel_missing" in vn:
                    missing_steering += 1

            self.append_report("\n4. RAW MEASUREMENT METRICS")
            self.append_report(f"  - Profiles Generated:      {len(self.combo_profiles)}")
            self.append_report(f"  - Approximate Profiles:    {self.generation_report.get('approximate_profiles', 0)}")
            self.append_report(f"  - Snapping Warnings:       {self.generation_report.get('snapping_warnings', 0)}")
            self.append_report(f"  - Large Snap Errors:       {large_snap_errs}")
            self.append_report(f"  - Fallback Snaps Used:     {fallback_snaps}")

            boundary_cutoffs = sum(1 for p in self.combo_profiles if p.get("boundary_cutoff_warning"))
            self.append_report(f"  - Boundary Cutoffs:        {boundary_cutoffs}")
            self.append_report(f"  - Missing Brake Profiles:  {missing_brake}")
            self.append_report(f"  - Missing Throttle Profs:  {missing_throttle}")
            self.append_report(f"  - Missing Steering Profs:  {missing_steering}")

        self.append_report("\n5. CONFIDENCE SUMMARY")
        low_map_conf = sum(1 for t in self.structural_map if t.get("confidence") == "Low")
        self.append_report(f"  - Low Confidence Map Turns: {low_map_conf}")
        if self.combo_profiles:
            low_prof_conf = sum(1 for p in self.combo_profiles if p.get("profile_confidence") == "Low")
            self.append_report(f"  - Low Confidence Profiles:  {low_prof_conf}")

        self.append_report("\n6. SAVE READINESS SUMMARY")
        if unreviewed > 0:
            self.append_report("  >>> REVIEW MAP BOUNDARIES FIRST <<<")
        elif overlaps > 0 or impossible_order > 0:
            self.append_report("  >>> FIX GEOMETRY ERRORS BEFORE SAVING <<<")
        elif low_map_conf > 0:
            self.append_report("  >>> WARNING: SOME TURNS HAVE VERY LOW CONFIDENCE <<<")
        else:
            self.append_report("  >>> READY TO SAVE <<<")

        self.append_report("\n7. NEEDS ATTENTION LIST")
        weak_turns = []
        for i, t in enumerate(self.structural_map):
            notes = t.get("validation_notes", []) + t.get("geometry_flags", []) + t.get("continuity_flags", [])
            p = self.combo_profiles[i] if i < len(self.combo_profiles) else {}
            notes += p.get("validation_notes", []) + p.get("snap_flags", [])

            needs_attn = bool(notes) or t.get("requires_manual_review") or t.get("confidence") == "Low" or p.get("profile_confidence") == "Low"
            if needs_attn:
                weak_turns.append((t["name"], notes, t.get("requires_manual_review")))

        if weak_turns:
            for name, notes, unrev in weak_turns:
                flag = "[NEEDS REVIEW] " if unrev else ""
                self.append_report(f"  {flag}{name}:")
                for n in list(dict.fromkeys(notes)):
                    self.append_report(f"    - {n}")
        else:
            self.append_report("  None. Everything looks clean and reviewed.")

    def save_to_registry(self):
        self._sync_ui_to_map()
        self._validate_structural_map()

        track_key, combo_key = self._get_keys()
        if not track_key:
            messagebox.showerror("Validation Error", "Track Key missing.")
            return

        self._update_json_file(self.map_file, track_key, self.structural_map)

        # --- NEW: EXPLICIT TRACK GEOMETRY CONTRACT ---
        if self.vis_df is not None and not self.vis_df.empty:
            # Downsample to ~500 points for a lightweight, decoupled UI map artifact
            step = max(1, len(self.vis_df) // 500)
            geom_df = self.vis_df.iloc[::step]
            geom_data = {
                "pct": np.round(geom_df["lap_dist_pct"].to_numpy(), 5).tolist(),
                "x": np.round(geom_df["x"].to_numpy(), 3).tolist(),
                "y": np.round(geom_df["y"].to_numpy(), 3).tolist()
            }
            self._update_json_file(self.track_geometry_file, track_key, geom_data)
        # ---------------------------------------------

        if self.combo_profiles and combo_key and self.raw_df is not None:
            new_csv_path = os.path.join(self.baselines_dir, f"{combo_key}.csv")
            self.raw_df.to_csv(new_csv_path, index=False)
            self._update_json_file(self.registry_file, combo_key, new_csv_path)
            self._update_json_file(self.turn_profile_file, combo_key, self.combo_profiles)

            avg_prof_conf = np.mean([p.get("profile_confidence_score", 0) for p in self.combo_profiles])
            low_prof_count = sum(1 for p in self.combo_profiles if p.get("profile_confidence") == "Low")
            unrev_map_count = sum(1 for t in self.structural_map if not t.get("manual_review"))
            approx_count = sum(1 for p in self.combo_profiles if p.get("zones_are_approximate"))

            large_snap_errs = 0
            fallback_snaps = 0
            missing_brake = 0
            missing_throttle = 0
            missing_steering = 0

            for p in self.combo_profiles:
                sf = p.get("snap_flags", [])
                vn = p.get("validation_notes", [])
                if any(x in sf for x in ["large_start_snap_error", "large_apex_snap_error", "large_end_snap_error"]):
                    large_snap_errs += 1
                if "fallback_snap_used" in sf:
                    fallback_snaps += 1
                if "brake_channel_missing" in vn:
                    missing_brake += 1
                if "throttle_channel_missing" in vn:
                    missing_throttle += 1
                if "steering_channel_missing" in vn:
                    missing_steering += 1

            meta = {
                "generation_timestamp": datetime.now().isoformat(),
                "map_key": track_key,
                "combo_key": combo_key,
                "turn_count": len(self.combo_profiles),
                "target_count_reference": OFFICIAL_TURN_COUNTS.get(track_key, "N/A"),
                "profile_source": "raw_csv",
                "boundary_source": "reviewed_canonical_map" if unrev_map_count == 0 else "mixed_map",
                "average_profile_confidence_score": round(avg_prof_conf, 1),
                "low_confidence_profile_count": low_prof_count,
                "unreviewed_map_turn_count": unrev_map_count,
                "snapping_warning_count": self.generation_report.get("snapping_warnings", 0),
                "approximate_profile_count": approx_count,
                "fallback_snap_profile_count": fallback_snaps,
                "large_snap_error_profile_count": large_snap_errs,
                "missing_brake_profile_count": missing_brake,
                "missing_throttle_profile_count": missing_throttle,
                "missing_steering_profile_count": missing_steering
            }
            self._update_json_file(self.combo_meta_file, combo_key, meta)

            messagebox.showinfo("Success", f"Saved Canonical Map ({track_key})\nSaved Measurements ({combo_key})\nAvg Profile Confidence: {avg_prof_conf:.1f}")
        else:
            messagebox.showinfo("Success", f"Saved Canonical Map ({track_key}).\nNo measurements were active to save.")

    def _update_json_file(self, filepath, key, data):
        content = {}
        if os.path.exists(filepath):
            try:
                with open(filepath, "r") as f:
                    content = json.load(f)
            except Exception:
                pass
        content[key] = data
        with open(filepath, "w") as f:
            json.dump(content, f, indent=4)

if __name__ == "__main__":
    root = tk.Tk()
    app = ValorDataManager(root)
    root.mainloop()