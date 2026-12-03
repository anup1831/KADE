from __future__ import annotations

import hashlib
import json
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageOps, ImageTk

from kade.core.paths import CONFIG, DATA, ensure_directories
from kade.modules.image_studio.engine import ImageStudioEngine


class KADEApp(tk.Tk):
    CROP_OUTPUT_PRESETS = {
        "Square 1:1 — 2000 × 2000": (2000, 2000),
        "Portrait 4:5 — 1600 × 2000": (1600, 2000),
        "Landscape 4:3 — 2000 × 1500": (2000, 1500),
    }
    PREVIEW_MAX_WIDTH = 420
    PREVIEW_MAX_HEIGHT = 480

    def __init__(self):
        super().__init__()

        ensure_directories()

        self.engine = ImageStudioEngine()
        self.captures = []
        self.preview_photo = None
        self._preview_request = 0
        self._slider_preview_job = None
        self._preview_in_progress = False
        self.preview_image_size = None
        self.preview_image_box = None
        self.crop_editing = False
        self.crop_drag_mode = None
        self.crop_drag_start = None
        self.crop_start_rect = None
        self.crop_before_edit = None
        self.eraser_editing = False
        self.eraser_active_stroke = None
        self.preview_index = 0
        self.image_settings = {}
        self.review_window = None
        self.review_files = []
        self.review_index = 0
        self.review_photo = None

        self.title("KADE — Kiditors")
        self.geometry("1140x900")
        self.minsize(980, 780)

        self.input_folder = tk.StringVar(value=str(DATA / "inbox"))
        self.background_choice = tk.StringVar(value="Plain neutral")
        self.remove_background = tk.BooleanVar(value=False)
        self.mode = tk.StringVar(value="fast")
        self.status_text = tk.StringVar(value="Ready")
        self.preview_caption = tk.StringVar(value="No sample loaded")

        self.scale_percent = tk.DoubleVar(value=100)
        self.vertical_percent = tk.DoubleVar(value=0)
        self.horizontal_percent = tk.DoubleVar(value=0)
        self.rotation_degrees = tk.DoubleVar(value=0)
        self.brightness_boost = tk.DoubleVar(value=0)
        self.lighting_balance = tk.DoubleVar(value=0)
        self.highlights = tk.DoubleVar(value=0)
        self.shadows = tk.DoubleVar(value=0)
        self.saturation = tk.DoubleVar(value=0)
        self.vibrance = tk.DoubleVar(value=0)
        self.corner_light = tk.DoubleVar(value=0)

        self.crop_enabled = tk.BooleanVar(value=False)
        self.crop_left = tk.DoubleVar(value=0)
        self.crop_right = tk.DoubleVar(value=0)
        self.crop_top = tk.DoubleVar(value=0)
        self.crop_bottom = tk.DoubleVar(value=0)

        self.resize_enabled = tk.BooleanVar(value=False)
        self.resize_width = tk.StringVar(value="1600")
        self.resize_height = tk.StringVar(value="2000")
        self.resize_mode = tk.StringVar(value="Fit")
        self.crop_output_preset = tk.StringVar(value="Free crop")
        self.eraser_enabled = tk.BooleanVar(value=False)
        self.eraser_size = tk.DoubleVar(value=4)
        self.eraser_strokes = []

        self._build_ui()
        self._load_backgrounds()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(150, self._restore_last_session)

    def _build_ui(self):
        header = ttk.Frame(self)
        header.pack(fill="x", padx=22, pady=(10, 4))

        ttk.Label(
            header,
            text="KADE",
            font=("Helvetica", 24, "bold"),
        ).pack(side="left")

        ttk.Label(
            header,
            text="Kiditors Image Studio",
        ).pack(side="left", padx=12)

        body = ttk.Panedwindow(self, orient="horizontal")
        body.pack(fill="both", expand=True, padx=18, pady=5)

        left_outer = ttk.Frame(body)
        right = ttk.Frame(body)

        body.add(left_outer, weight=3)
        body.add(right, weight=2)

        control_canvas = tk.Canvas(
            left_outer,
            highlightthickness=0,
            borderwidth=0,
        )
        control_scroll = ttk.Scrollbar(
            left_outer,
            orient="vertical",
            command=control_canvas.yview,
        )
        control_canvas.configure(yscrollcommand=control_scroll.set)

        control_scroll.pack(side="right", fill="y")
        control_canvas.pack(side="left", fill="both", expand=True)

        left = ttk.Frame(control_canvas)
        controls_window = control_canvas.create_window(
            (0, 0),
            window=left,
            anchor="nw",
        )

        left.bind(
            "<Configure>",
            lambda event: control_canvas.configure(
                scrollregion=control_canvas.bbox("all")
            ),
        )
        control_canvas.bind(
            "<Configure>",
            lambda event: control_canvas.itemconfigure(
                controls_window,
                width=event.width,
            ),
        )

        def _scroll_controls(event):
            try:
                delta = int(-1 * (event.delta / 120))
                control_canvas.yview_scroll(delta, "units")
            except Exception:
                pass

        control_canvas.bind_all("<MouseWheel>", _scroll_controls)

        settings = ttk.LabelFrame(left, text="Batch setup")
        settings.pack(fill="x", padx=4, pady=3)

        ttk.Label(settings, text="Input folder").grid(
            row=0, column=0, sticky="w", padx=10, pady=4
        )

        ttk.Entry(
            settings,
            textvariable=self.input_folder,
        ).grid(row=0, column=1, sticky="ew", padx=8)

        ttk.Button(
            settings,
            text="Choose",
            command=self._choose_input,
        ).grid(row=0, column=2, padx=8)

        ttk.Label(settings, text="Background preset").grid(
            row=1, column=0, sticky="w", padx=10, pady=4
        )

        self.background_combo = ttk.Combobox(
            settings,
            textvariable=self.background_choice,
            state="readonly",
        )
        self.background_combo.grid(
            row=1,
            column=1,
            sticky="ew",
            padx=8,
        )

        ttk.Button(
            settings,
            text="Open preset folder",
            command=self._open_background_folder,
        ).grid(row=1, column=2, padx=8)

        ttk.Label(settings, text="Mode").grid(
            row=2,
            column=0,
            sticky="w",
            padx=10,
            pady=4,
        )

        mode_frame = ttk.Frame(settings)
        mode_frame.grid(
            row=2,
            column=1,
            sticky="w",
            padx=8,
        )

        for value, label in [
            ("fast", "Fast"),
            ("balanced", "Balanced"),
            ("premium", "Premium"),
        ]:
            ttk.Radiobutton(
                mode_frame,
                text=label,
                variable=self.mode,
                value=value,
            ).pack(side="left", padx=(0, 12))

        ttk.Checkbutton(
            settings,
            text="Remove original background automatically",
            variable=self.remove_background,
        ).grid(
            row=3,
            column=1,
            sticky="w",
            padx=8,
            pady=4,
        )

        self.ai_status = ttk.Label(settings)
        self.ai_status.grid(
            row=4,
            column=1,
            sticky="w",
            padx=8,
            pady=(0, 4),
        )

        settings.columnconfigure(1, weight=1)

        tuning = ttk.LabelFrame(left, text="Live image tuning")
        tuning.pack(fill="x", padx=4, pady=3)

        self._slider(
            tuning, 0, "Product scale",
            self.scale_percent, 75, 115, "%"
        )
        self._slider(
            tuning, 1, "Vertical position",
            self.vertical_percent, -15, 15, "%"
        )
        self._slider(
            tuning, 2, "Horizontal position",
            self.horizontal_percent, -15, 15, "%"
        )
        self._slider(
            tuning, 3, "Rotation",
            self.rotation_degrees, 0, 360, "°"
        )

        rotate_buttons = ttk.Frame(tuning)
        rotate_buttons.grid(
            row=3,
            column=1,
            sticky="ew",
            padx=8,
            pady=(0, 2),
        )

        ttk.Button(
            rotate_buttons,
            text="↶ Rotate 90° Left",
            command=lambda: self._rotate_quick(90),
        ).pack(side="left", expand=True, fill="x", padx=(0, 4))

        ttk.Button(
            rotate_buttons,
            text="Rotate 90° Right ↷",
            command=lambda: self._rotate_quick(-90),
        ).pack(side="left", expand=True, fill="x", padx=(4, 0))
        self._slider(
            tuning, 5, "Brightness",
            self.brightness_boost, -20, 100, "%"
        )
        self._slider(
            tuning, 6, "Lighting balance",
            self.lighting_balance, 0, 100, "%"
        )
        self._slider(
            tuning, 7, "Highlights",
            self.highlights, -100, 100, ""
        )
        self._slider(
            tuning, 8, "Shadows",
            self.shadows, -100, 100, ""
        )
        self._slider(
            tuning, 9, "Saturation",
            self.saturation, -100, 100, ""
        )
        self._slider(
            tuning, 10, "Vibrance",
            self.vibrance, -100, 100, ""
        )
        self._slider(
            tuning, 11, "Radial correction",
            self.corner_light, 0, 100, "%"
        )

        helper_buttons = ttk.Frame(tuning)
        helper_buttons.grid(
            row=12,
            column=1,
            sticky="ew",
            padx=8,
            pady=(2, 2),
        )

        ttk.Button(
            helper_buttons,
            text="Auto Straighten",
            command=self._auto_straighten,
        ).pack(side="left", expand=True, fill="x", padx=(0, 4))

        ttk.Button(
            helper_buttons,
            text="Reset Tuning",
            command=self._reset_tuning,
        ).pack(side="left", expand=True, fill="x", padx=4)

        ttk.Button(
            helper_buttons,
            text="Apply Current to All",
            command=self._apply_current_to_all,
        ).pack(side="left", expand=True, fill="x", padx=(4, 0))

        ttk.Button(
            tuning,
            text="Auto Product Finish",
            command=self._auto_product_finish,
        ).grid(
            row=13,
            column=1,
            sticky="ew",
            padx=6,
            pady=(2, 4),
        )

        ttk.Button(
            tuning,
            text="Refresh preview",
            command=self._preview_sample,
        ).grid(
            row=14,
            column=1,
            sticky="ew",
            padx=8,
            pady=6,
        )

        tuning.columnconfigure(1, weight=1)

        geometry = ttk.LabelFrame(left, text="Optional Crop & Resize")
        geometry.pack(fill="x", padx=4, pady=3)

        ttk.Checkbutton(
            geometry,
            text="Enable crop",
            variable=self.crop_enabled,
            command=self._crop_enabled_changed,
        ).grid(row=0, column=0, sticky="w", padx=8, pady=(5, 2))

        crop_buttons = ttk.Frame(geometry)
        crop_buttons.grid(row=1, column=0, columnspan=3, sticky="ew", padx=8, pady=4)
        ttk.Button(crop_buttons, text="Crop image", command=self._start_crop).pack(side="left", padx=(0, 5))
        ttk.Button(crop_buttons, text="Apply crop", command=self._apply_crop).pack(side="left", padx=5)
        ttk.Button(crop_buttons, text="Cancel", command=self._cancel_crop).pack(side="left", padx=5)
        ttk.Button(crop_buttons, text="Reset crop", command=self._reset_crop).pack(side="left", padx=5)

        ttk.Label(
            geometry,
            text="Drag the crop line, a corner, or inside the box to move it.",
        ).grid(row=2, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 6))

        ttk.Checkbutton(
            geometry,
            text="Enable resize",
            variable=self.resize_enabled,
        ).grid(row=3, column=0, sticky="w", padx=8, pady=(8, 3))

        size_row = ttk.Frame(geometry)
        size_row.grid(row=3, column=1, sticky="w", padx=8, pady=(8, 3))

        ttk.Label(size_row, text="W").pack(side="left")
        ttk.Entry(size_row, textvariable=self.resize_width, width=7).pack(
            side="left", padx=(4, 10)
        )
        ttk.Label(size_row, text="H").pack(side="left")
        ttk.Entry(size_row, textvariable=self.resize_height, width=7).pack(
            side="left", padx=(4, 10)
        )
        ttk.Label(size_row, text="px").pack(side="left")

        ttk.Label(geometry, text="Resize mode").grid(
            row=4, column=0, sticky="w", padx=8, pady=(2, 6)
        )
        ttk.Combobox(
            geometry,
            textvariable=self.resize_mode,
            values=("Fit", "Fill"),
            state="readonly",
            width=12,
        ).grid(row=4, column=1, sticky="w", padx=8, pady=(2, 6))

        ttk.Label(
            geometry,
            text="Fit keeps the whole image. Fill uses the full target size and may crop edges.",
        ).grid(
            row=5, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 6)
        )

        ttk.Label(geometry, text="Crop output").grid(
            row=6, column=0, sticky="w", padx=8, pady=(4, 2)
        )
        crop_output = ttk.Combobox(
            geometry,
            textvariable=self.crop_output_preset,
            values=("Free crop", *self.CROP_OUTPUT_PRESETS),
            state="readonly",
            width=28,
        )
        crop_output.grid(row=6, column=1, columnspan=2, sticky="w", padx=8, pady=(4, 2))
        crop_output.bind("<<ComboboxSelected>>", self._crop_output_changed)
        ttk.Label(
            geometry,
            text="Presets update the preview immediately and center-trim without stretching.",
            wraplength=350,
        ).grid(row=7, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 6))

        geometry.columnconfigure(1, weight=1)

        eraser = ttk.LabelFrame(left, text="Retouch Brushes")
        eraser.pack(fill="x", padx=4, pady=3)

        eraser_buttons = ttk.Frame(eraser)
        eraser_buttons.grid(row=0, column=0, columnspan=3, sticky="ew", padx=8, pady=(6, 3))
        ttk.Button(eraser_buttons, text="Pick Eraser", command=self._start_eraser).pack(side="left", padx=(0, 5))
        ttk.Button(eraser_buttons, text="Blur text", command=lambda: self._start_eraser("blur")).pack(side="left", padx=5)
        ttk.Button(eraser_buttons, text="Apply", command=self._apply_eraser).pack(side="left", padx=5)
        ttk.Button(eraser_buttons, text="Undo", command=self._undo_eraser).pack(side="left", padx=5)
        ttk.Button(eraser_buttons, text="Reset", command=self._reset_eraser).pack(side="left", padx=5)
        self._slider(eraser, 1, "Brush size", self.eraser_size, 1, 15, "%")
        ttk.Label(eraser, text="Choose a brush and paint in the preview. Undo and Reset affect both brushes.", wraplength=350).grid(
            row=2, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 6)
        )
        eraser.columnconfigure(1, weight=1)

        actions = ttk.Frame(left)
        actions.pack(fill="x", padx=4, pady=4)

        buttons = [
            ("1. Scan", self._scan),
            ("2. Preview sample", self._preview_sample),
            ("3. Process batch", self._process),
            ("Review Batch", self._open_review_window),
            ("Open processed", lambda: self._open(DATA / "work/processed")),
            ("Open review", lambda: self._open(DATA / "work/review")),
            ("Open approved", lambda: self._open(DATA / "work/approved")),
            ("Approve selected file", self._approve_file),
            ("Send file to review", self._review_file),
            ("Export approved", self._export),
        ]

        for i, (label, command) in enumerate(buttons):
            ttk.Button(
                actions,
                text=label,
                command=command,
            ).grid(
                row=i // 3,
                column=i % 3,
                sticky="ew",
                padx=4,
                pady=3,
            )

            actions.columnconfigure(i % 3, weight=1)

        self.progress = ttk.Progressbar(
            left,
            mode="determinate",
        )
        self.progress.pack(
            fill="x",
            padx=4,
            pady=(5, 2),
        )

        ttk.Label(
            left,
            textvariable=self.status_text,
        ).pack(anchor="w", padx=4)

        self.log = tk.Text(
            left,
            height=7,
            state="disabled",
        )
        self.log.pack(
            fill="both",
            expand=True,
            padx=4,
            pady=3,
        )

        preview = ttk.LabelFrame(
            right,
            text="Sample preview",
        )
        preview.pack(
            fill="both",
            expand=True,
            padx=8,
            pady=3,
        )

        self.preview_frame = ttk.Frame(
            preview,
            width=self.PREVIEW_MAX_WIDTH,
            height=self.PREVIEW_MAX_HEIGHT,
        )
        self.preview_frame.pack(
            fill="both",
            expand=True,
            padx=10,
            pady=(10, 4),
        )
        self.preview_frame.pack_propagate(False)

        self.preview_label = tk.Canvas(
            self.preview_frame,
            background="#202124",
            highlightthickness=0,
            cursor="crosshair",
        )
        self.preview_label.pack(
            fill="both",
            expand=True,
        )
        self.preview_label.bind("<ButtonPress-1>", self._crop_press)
        self.preview_label.bind("<B1-Motion>", self._crop_drag)
        self.preview_label.bind("<ButtonRelease-1>", self._crop_release)
        self.preview_label.bind("<Configure>", lambda _event: self._draw_preview_canvas())

        ttk.Label(
            preview,
            textvariable=self.preview_caption,
            anchor="center",
        ).pack(
            fill="x",
            padx=10,
            pady=(2, 6),
        )

        nav = ttk.Frame(preview)
        nav.pack(
            fill="x",
            padx=10,
            pady=(0, 10),
        )

        ttk.Button(
            nav,
            text="← Previous",
            command=self._previous_preview,
        ).pack(side="left")

        ttk.Button(
            nav,
            text="Next →",
            command=self._next_preview,
        ).pack(side="right")

        self._update_ai_status()

    def _slider(self, parent, row, label, variable, low, high, suffix):
        ttk.Label(
            parent,
            text=label,
        ).grid(
            row=row,
            column=0,
            sticky="w",
            padx=10,
            pady=2,
        )

        scale = tk.Scale(
            parent,
            variable=variable,
            from_=low,
            to=high,
            orient="horizontal",
            resolution=1,
            showvalue=True,
            length=320,
        )
        if variable is not self.eraser_size:
            scale.configure(command=self._schedule_slider_preview)
        scale.grid(
            row=row,
            column=1,
            sticky="ew",
            padx=8,
        )

        ttk.Label(
            parent,
            text=suffix,
        ).grid(
            row=row,
            column=2,
            sticky="w",
        )

    def _rotate_quick(self, degrees):
        current = float(self.rotation_degrees.get())
        new_value = current + float(degrees)

        new_value = new_value % 360

        self.rotation_degrees.set(new_value)

        if self.captures:
            self._preview_sample()

    def _auto_product_finish(self):
        if not self.captures:
            self._scan()

        if not self.captures:
            return

        capture = self.captures[self.preview_index]
        self.status_text.set("Analyzing product finish…")

        def worker():
            try:
                suggested = self.engine.suggest_auto_finish(capture)

                def apply():
                    if not self.captures or self.captures[self.preview_index] is not capture:
                        return
                    self.brightness_boost.set(suggested.get("brightness_boost", 0))
                    self.lighting_balance.set(suggested.get("lighting_balance", 0))
                    self.highlights.set(suggested.get("highlights", 0))
                    self.shadows.set(suggested.get("shadows", 0))

                    if hasattr(self, "vibrance"):
                        self.vibrance.set(suggested.get("vibrance", 0))
                    if hasattr(self, "saturation"):
                        self.saturation.set(suggested.get("saturation", 0))
                    if hasattr(self, "corner_light"):
                        self.corner_light.set(suggested.get("corner_light", 0))

                    if hasattr(self, "_save_current_settings"):
                        self._save_current_settings()

                    self._write("Auto Finish applied to current image.")
                    self._preview_sample()

                self.after(0, apply)

            except Exception as exc:
                self.after(
                    0,
                    lambda err=str(exc): messagebox.showerror("KADE", err),
                )
            finally:
                self.after(0, lambda: self.status_text.set("Ready"))

        threading.Thread(target=worker, daemon=True).start()

    def _auto_straighten(self):
        if not self.captures:
            self._scan()
        if not self.captures:
            return

        capture = self.captures[self.preview_index]
        self.status_text.set("Analyzing garment angle…")

        def worker():
            try:
                correction = self.engine.estimate_straighten_angle(
                    capture,
                    self.mode.get(),
                    self.remove_background.get(),
                )

                def apply():
                    current = float(self.rotation_degrees.get())
                    new_value = current + correction

                    new_value = new_value % 360

                    self.rotation_degrees.set(round(new_value, 1))
                    self._write(
                        f"Auto Straighten: {correction:+.1f}° correction"
                    )
                    self._preview_sample()

                self.after(0, apply)

            except Exception as exc:
                self.after(
                    0,
                    lambda err=str(exc): messagebox.showerror("KADE", err),
                )
            finally:
                self.after(0, lambda: self.status_text.set("Ready"))

        threading.Thread(target=worker, daemon=True).start()

    def _session_key(self, folder: Path):
        try:
            resolved = str(folder.expanduser().resolve())
        except Exception:
            resolved = str(folder.expanduser())
        return hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:16]

    def _session_file_path(self, folder: Path | None = None):
        if folder is None:
            folder = Path(self.input_folder.get())
        session_dir = DATA / "sessions"
        session_dir.mkdir(parents=True, exist_ok=True)
        return session_dir / f"{self._session_key(folder)}_tuning.json"

    def _last_session_path(self):
        session_dir = DATA / "sessions"
        session_dir.mkdir(parents=True, exist_ok=True)
        return session_dir / "last_session.json"

    def _session_payload(self):
        return {
            "version": 2,
            "input_folder": self.input_folder.get(),
            "background_choice": self.background_choice.get(),
            "remove_background": bool(self.remove_background.get()),
            "mode": self.mode.get(),
            "preview_index": int(self.preview_index),
            "image_settings": self.image_settings,
        }

    def _save_session(self):
        folder = Path(self.input_folder.get()).expanduser()
        if not str(folder):
            return
        payload = self._session_payload()
        try:
            self._session_file_path(folder).write_text(
                json.dumps(payload, indent=2), encoding="utf-8"
            )
            self._last_session_path().write_text(
                json.dumps(payload, indent=2), encoding="utf-8"
            )
        except Exception as exc:
            self._write(f"Session save warning: {exc}")

    def _read_session_for_folder(self, folder: Path):
        path = self._session_file_path(folder)
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else None
        except Exception as exc:
            self._write(f"Session load warning: {exc}")
            return None

    def _restore_last_session(self):
        path = self._last_session_path()
        if not path.exists():
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            folder = Path(payload.get("input_folder", "")).expanduser()
            if not folder.exists() or not folder.is_dir():
                return
            self.input_folder.set(str(folder))
            self.background_choice.set(payload.get("background_choice", "Plain neutral"))
            self.remove_background.set(bool(payload.get("remove_background", False)))
            mode = payload.get("mode", "fast")
            if mode in {"fast", "balanced", "premium"}:
                self.mode.set(mode)
            self.image_settings = payload.get("image_settings", {}) or {}
            restore_index = int(payload.get("preview_index", 0) or 0)
            self._scan(restore_index=restore_index, auto_preview=True)
            self._write("Previous KADE session restored.")
        except Exception as exc:
            self._write(f"Session restore warning: {exc}")

    def _on_close(self):
        try:
            self._save_current_settings()
            self._save_session()
        finally:
            self.destroy()

    def _default_settings(self):
        return {
            "scale_percent": 100.0,
            "vertical_percent": 0.0,
            "horizontal_percent": 0.0,
            "rotation_degrees": 0.0,
            "brightness_boost": 0.0,
            "lighting_balance": 0.0,
            "highlights": 0.0,
            "shadows": 0.0,
            "saturation": 0.0,
            "vibrance": 0.0,
            "corner_light": 0.0,
            "crop_enabled": False,
            "crop_left": 0.0,
            "crop_right": 0.0,
            "crop_top": 0.0,
            "crop_bottom": 0.0,
            "resize_enabled": False,
            "resize_width": 1600,
            "resize_height": 2000,
            "resize_mode": "Fit",
            "eraser_enabled": False,
            "eraser_size": 4.0,
            "eraser_strokes": [],
        }

    def _current_settings(self):
        return {
            "scale_percent": float(self.scale_percent.get()),
            "vertical_percent": float(self.vertical_percent.get()),
            "horizontal_percent": float(self.horizontal_percent.get()),
            "rotation_degrees": float(self.rotation_degrees.get()),
            "brightness_boost": float(self.brightness_boost.get()),
            "lighting_balance": float(self.lighting_balance.get()),
            "highlights": float(self.highlights.get()),
            "shadows": float(self.shadows.get()),
            "saturation": float(self.saturation.get()),
            "vibrance": float(self.vibrance.get()),
            "corner_light": float(self.corner_light.get()),
            "crop_enabled": bool(self.crop_enabled.get()),
            "crop_left": float(self.crop_left.get()),
            "crop_right": float(self.crop_right.get()),
            "crop_top": float(self.crop_top.get()),
            "crop_bottom": float(self.crop_bottom.get()),
            "resize_enabled": bool(self.resize_enabled.get()),
            "resize_width": self.resize_width.get(),
            "resize_height": self.resize_height.get(),
            "resize_mode": str(self.resize_mode.get() or "Fit"),
            "eraser_enabled": bool(self.eraser_enabled.get()),
            "eraser_size": float(self.eraser_size.get()),
            "eraser_strokes": list(self.eraser_strokes),
        }

    def _save_current_settings(self):
        if not self.captures:
            return
        capture = self.captures[self.preview_index]
        self.image_settings[capture.photo_id] = self._current_settings()
        self._save_session()

    def _load_settings_for_current(self):
        if not self.captures:
            return
        capture = self.captures[self.preview_index]
        self.crop_editing = False
        self.crop_drag_mode = None
        self.crop_before_edit = None
        self.eraser_editing = False
        self.eraser_active_stroke = None
        self.preview_image_box = None
        self.preview_label.configure(cursor="crosshair")
        settings = self._default_settings()
        saved = self.image_settings.get(capture.photo_id, {})
        if isinstance(saved, dict):
            settings.update(saved)
        self.scale_percent.set(settings["scale_percent"])
        self.vertical_percent.set(settings["vertical_percent"])
        self.horizontal_percent.set(settings["horizontal_percent"])
        self.rotation_degrees.set(settings["rotation_degrees"])
        self.brightness_boost.set(settings["brightness_boost"])
        self.lighting_balance.set(settings["lighting_balance"])
        self.highlights.set(settings["highlights"])
        self.shadows.set(settings["shadows"])
        self.saturation.set(settings["saturation"])
        self.vibrance.set(settings["vibrance"])
        self.corner_light.set(settings["corner_light"])
        self.crop_enabled.set(settings["crop_enabled"])
        self.crop_left.set(settings["crop_left"])
        self.crop_right.set(settings["crop_right"])
        self.crop_top.set(settings["crop_top"])
        self.crop_bottom.set(settings["crop_bottom"])
        self.resize_enabled.set(settings["resize_enabled"])
        self.resize_width.set(str(settings["resize_width"]))
        self.resize_height.set(str(settings["resize_height"]))
        self.resize_mode.set(settings["resize_mode"])
        self.eraser_enabled.set(settings.get("eraser_enabled", False))
        self.eraser_size.set(settings.get("eraser_size", 4.0))
        self.eraser_strokes = list(settings.get("eraser_strokes", []))

    def _apply_current_to_all(self):
        if not self.captures:
            return
        settings = self._current_settings()
        for capture in self.captures:
            self.image_settings[capture.photo_id] = dict(settings)
        self._save_session()
        self._write(f"Applied current tuning to all {len(self.captures)} images.")

    def _reset_tuning(self):
        self.scale_percent.set(100)
        self.vertical_percent.set(0)
        self.horizontal_percent.set(0)
        self.rotation_degrees.set(0)
        self.brightness_boost.set(0)
        self.lighting_balance.set(0)
        self.highlights.set(0)
        self.shadows.set(0)

        if hasattr(self, "vibrance"):
            self.vibrance.set(0)
        if hasattr(self, "saturation"):
            self.saturation.set(0)
        if hasattr(self, "corner_light"):
            self.corner_light.set(0)

        self.crop_enabled.set(False)
        self.crop_editing = False
        self.crop_before_edit = None
        self.crop_left.set(0)
        self.crop_right.set(0)
        self.crop_top.set(0)
        self.crop_bottom.set(0)

        self.resize_enabled.set(False)
        self.resize_width.set("1600")
        self.resize_height.set("2000")
        self.resize_mode.set("Fit")
        self.eraser_enabled.set(False)
        self.eraser_editing = False
        self.eraser_strokes = []
        self.eraser_size.set(4)

        if hasattr(self, "_save_current_settings"):
            self._save_current_settings()

        self._write("Tuning reset: neutral source preview restored.")

        if self.captures:
            self._preview_sample()


    def _load_backgrounds(self):
        values = ["Plain neutral"] + [
            p.name for p in self.engine.available_backgrounds()
        ]

        self.background_combo["values"] = values

        if self.background_choice.get() not in values:
            self.background_choice.set("Plain neutral")

    def _selected_background(self):
        if self.background_choice.get() == "Plain neutral":
            return None

        path = (
            CONFIG
            / "background_presets"
            / self.background_choice.get()
        )

        return path if path.exists() else None

    def _update_ai_status(self):
        self.ai_status.config(
            text=(
                "Background AI: installed"
                if self.engine.rembg_available()
                else "Background AI: not installed"
            )
        )

    def _choose_input(self):
        if self.captures:
            self._save_current_settings()
        folder = filedialog.askdirectory(initialdir=self.input_folder.get())
        if folder:
            self.input_folder.set(folder)
            self.captures = []
            self.preview_index = 0
            self.image_settings = {}
            self._scan()

    def _open_background_folder(self):
        folder = CONFIG / "background_presets"
        folder.mkdir(parents=True, exist_ok=True)

        subprocess.run(["open", str(folder)])
        self.after(1000, self._load_backgrounds)

    def _scan(self, restore_index=None, auto_preview=False):
        try:
            folder = Path(self.input_folder.get()).expanduser()
            self.captures = self.engine.scan_folder(folder)

            payload = self._read_session_for_folder(folder)
            if payload:
                saved_settings = payload.get("image_settings", {})
                if isinstance(saved_settings, dict):
                    self.image_settings.update(saved_settings)
                self.background_choice.set(payload.get("background_choice", self.background_choice.get()))
                self.remove_background.set(bool(payload.get("remove_background", self.remove_background.get())))
                saved_mode = payload.get("mode", self.mode.get())
                if saved_mode in {"fast", "balanced", "premium"}:
                    self.mode.set(saved_mode)
                if restore_index is None:
                    restore_index = int(payload.get("preview_index", 0) or 0)

            for capture in self.captures:
                self.image_settings.setdefault(capture.photo_id, self._default_settings())

            if self.captures:
                idx = 0 if restore_index is None else int(restore_index)
                self.preview_index = max(0, min(idx, len(self.captures) - 1))
                self._load_settings_for_current()
            else:
                self.preview_index = 0

            raw = sum(c.status == "raw" for c in self.captures)
            paired = sum(c.status == "raw+jpeg" for c in self.captures)
            standard = sum(c.status == "standard" for c in self.captures)
            self._write(
                f"Found {len(self.captures)} captures — RAW: {raw}, paired: {paired}, standard: {standard}"
            )
            self._save_session()

            if auto_preview and self.captures:
                self._render_capture(self.preview_index)
        except Exception as exc:
            messagebox.showerror("KADE", str(exc))

    def _schedule_slider_preview(self, _value):
        if not self.captures:
            return
        self._cancel_slider_preview()
        capture = self.captures[self.preview_index]
        self._slider_preview_job = self.after(
            120, self._refresh_slider_preview, capture
        )

    def _cancel_slider_preview(self):
        if self._slider_preview_job is not None:
            self.after_cancel(self._slider_preview_job)
            self._slider_preview_job = None

    def _refresh_slider_preview(self, capture):
        self._slider_preview_job = None
        if not self.captures or self.captures[self.preview_index] is not capture:
            return
        if self._preview_in_progress:
            self._slider_preview_job = self.after(
                120, self._refresh_slider_preview, capture
            )
            return
        self._render_capture(self.preview_index)

    def _preview_sample(self):
        if not self.captures:
            self._scan()

        if self.captures:
            self._save_current_settings()
            self._render_capture(
                self.preview_index
            )

    def _render_capture(self, index):
        self._cancel_slider_preview()
        self.preview_index = index % len(self.captures)
        self._preview_request += 1
        self._preview_in_progress = True
        request = self._preview_request
        background = self._selected_background()
        remove_background = self.remove_background.get()
        mode = self.mode.get()

        capture = self.captures[
            self.preview_index
        ]

        self.status_text.set(
            "Building preview…"
        )

        values = (
            self.scale_percent.get(),
            self.vertical_percent.get(),
            self.horizontal_percent.get(),
            self.brightness_boost.get(),
            self.lighting_balance.get(),
            self.highlights.get(),
            self.shadows.get(),
            self.rotation_degrees.get(),
            self.saturation.get(),
            self.vibrance.get(),
            self.corner_light.get(),
            self.crop_enabled.get(),
            self.crop_left.get(),
            self.crop_right.get(),
            self.crop_top.get(),
            self.crop_bottom.get(),
            self.resize_enabled.get(),
            self.resize_width.get(),
            self.resize_height.get(),
            self.resize_mode.get(),
            self.eraser_enabled.get(),
            list(self.eraser_strokes),
        )

        # While the crop box is being adjusted, show the uncropped image under
        # the overlay. The saved percentages are still used for processing.
        if self.crop_editing:
            values = values[:11] + (False,) + values[12:16] + (False,) + values[17:]

        if self.eraser_editing:
            values = list(values)
            values[11] = False
            values[16] = False
            values = tuple(values)

        def worker():
            try:
                image = self.engine.make_preview(
                    capture,
                    background,
                    remove_background,
                    mode,
                    *values,
                )

                self.after(
                    0,
                    lambda: self._show_preview(
                        image,
                        capture,
                    ) if request == self._preview_request else None,
                )

            except Exception as exc:
                self.after(
                    0,
                    lambda err=str(exc): messagebox.showerror(
                        "KADE",
                        err,
                    ) if request == self._preview_request else None,
                )

            finally:
                self.after(
                    0,
                    lambda: self._finish_preview(request),
                )

        threading.Thread(
            target=worker,
            daemon=True,
        ).start()

    def _finish_preview(self, request):
        if request == self._preview_request:
            self._preview_in_progress = False
            self.status_text.set("Ready")

    def _show_preview(self, image, capture):
        fitted = image.copy()

        fitted.thumbnail(
            (
                self.PREVIEW_MAX_WIDTH,
                self.PREVIEW_MAX_HEIGHT,
            ),
            Image.Resampling.LANCZOS,
        )

        self.preview_photo = ImageTk.PhotoImage(
            fitted
        )
        self.preview_image_size = fitted.size
        self._draw_preview_canvas()

        self.preview_caption.set(
            f"{self.preview_index + 1} of {len(self.captures)} • "
            f"{capture.photo_id} • {capture.status}"
        )

    def _draw_preview_canvas(self):
        if not hasattr(self, "preview_label"):
            return
        canvas = self.preview_label
        canvas.delete("all")
        if not self.preview_photo or not self.preview_image_size:
            canvas.create_text(
                max(1, canvas.winfo_width()) / 2,
                max(1, canvas.winfo_height()) / 2,
                text="Scan a folder, then click Preview sample.",
                fill="white",
            )
            return

        width, height = self.preview_image_size
        x0 = (max(1, canvas.winfo_width()) - width) / 2
        y0 = (max(1, canvas.winfo_height()) - height) / 2
        self.preview_image_box = (x0, y0, x0 + width, y0 + height)
        canvas.create_image(x0, y0, image=self.preview_photo, anchor="nw", tags="preview")
        if self.crop_editing:
            self._draw_crop_overlay()

    def _crop_rect(self):
        if not self.preview_image_box:
            return None
        x0, y0, x1, y1 = self.preview_image_box
        width, height = x1 - x0, y1 - y0
        return (
            x0 + width * float(self.crop_left.get()) / 100.0,
            y0 + height * float(self.crop_top.get()) / 100.0,
            x1 - width * float(self.crop_right.get()) / 100.0,
            y1 - height * float(self.crop_bottom.get()) / 100.0,
        )

    def _draw_crop_overlay(self):
        rect = self._crop_rect()
        if not rect or not self.preview_image_box:
            return
        canvas = self.preview_label
        ix0, iy0, ix1, iy1 = self.preview_image_box
        x0, y0, x1, y1 = rect
        shade = "#111111"
        canvas.create_rectangle(ix0, iy0, ix1, y0, fill=shade, stipple="gray50", outline="", tags="crop")
        canvas.create_rectangle(ix0, y1, ix1, iy1, fill=shade, stipple="gray50", outline="", tags="crop")
        canvas.create_rectangle(ix0, y0, x0, y1, fill=shade, stipple="gray50", outline="", tags="crop")
        canvas.create_rectangle(x1, y0, ix1, y1, fill=shade, stipple="gray50", outline="", tags="crop")
        canvas.create_rectangle(x0, y0, x1, y1, outline="#ffffff", width=2, tags="crop")

        # Rule-of-thirds guides make product alignment easier.
        for fraction in (1 / 3, 2 / 3):
            gx = x0 + (x1 - x0) * fraction
            gy = y0 + (y1 - y0) * fraction
            canvas.create_line(gx, y0, gx, y1, fill="#dddddd", dash=(4, 4), tags="crop")
            canvas.create_line(x0, gy, x1, gy, fill="#dddddd", dash=(4, 4), tags="crop")

        handle = 5
        for hx, hy in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
            canvas.create_rectangle(
                hx - handle, hy - handle, hx + handle, hy + handle,
                fill="white", outline="#222222", tags="crop",
            )

    def _crop_enabled_changed(self):
        if self.crop_enabled.get():
            self._start_crop()
            self.crop_before_edit = (
                False, float(self.crop_left.get()), float(self.crop_right.get()),
                float(self.crop_top.get()), float(self.crop_bottom.get()),
            )
        else:
            self.crop_editing = False
            self._reset_crop_values()
            self._save_current_settings()
            self._preview_sample()

    def _start_crop(self):
        if self.eraser_editing:
            self.eraser_editing = False
            self.eraser_active_stroke = None
            self.preview_label.configure(cursor="crosshair")
        if not self.captures:
            self._scan()
        if not self.captures:
            return
        self.crop_before_edit = (
            bool(self.crop_enabled.get()), float(self.crop_left.get()),
            float(self.crop_right.get()), float(self.crop_top.get()),
            float(self.crop_bottom.get()),
        )
        self.crop_enabled.set(True)
        self.crop_editing = True
        self._render_capture(self.preview_index)
        self._write("Crop mode: drag edges, corners, or the crop area.")

    def _set_crop_output_size(self):
        size = self.CROP_OUTPUT_PRESETS.get(self.crop_output_preset.get())
        if size is not None:
            width, height = size
            self.resize_width.set(str(width))
            self.resize_height.set(str(height))
            self.resize_mode.set("Fill")
            self.resize_enabled.set(True)

    def _crop_output_changed(self, _event):
        if not self.captures:
            return
        self._set_crop_output_size()
        if self.crop_output_preset.get() == "Free crop":
            self.resize_enabled.set(False)
        if self.crop_editing:
            self.crop_editing = False
            self.crop_before_edit = None
        if self.eraser_editing:
            self.eraser_editing = False
            self.eraser_active_stroke = None
            self.preview_label.configure(cursor="crosshair")
        self._preview_sample()

    def _apply_crop(self):
        if not self.captures or not self.crop_enabled.get():
            return
        self._set_crop_output_size()
        self.crop_editing = False
        self.crop_before_edit = None
        self._save_current_settings()
        self._render_capture(self.preview_index)
        self._write("Crop applied to this image.")

    def _cancel_crop(self):
        if not self.crop_editing:
            return
        if self.crop_before_edit:
            enabled, left, right, top, bottom = self.crop_before_edit
            self.crop_enabled.set(enabled)
            self.crop_left.set(left)
            self.crop_right.set(right)
            self.crop_top.set(top)
            self.crop_bottom.set(bottom)
        self.crop_editing = False
        self.crop_before_edit = None
        self._save_current_settings()
        self._render_capture(self.preview_index)
        self._write("Crop changes cancelled.")

    def _reset_crop_values(self):
        self.crop_left.set(0)
        self.crop_right.set(0)
        self.crop_top.set(0)
        self.crop_bottom.set(0)

    def _reset_crop(self):
        self.crop_enabled.set(False)
        self.crop_editing = False
        self.crop_before_edit = None
        self._reset_crop_values()
        self._save_current_settings()
        if self.captures:
            self._render_capture(self.preview_index)
        self._write("Crop reset to the full image.")

    def _start_eraser(self, effect="erase"):
        if not self.captures:
            self._scan()
        if not self.captures:
            return
        self.crop_editing = False
        self._retouch_effect = effect
        self.eraser_active_stroke = None
        self.preview_image_box = None
        self.eraser_enabled.set(True)
        self.eraser_editing = True
        self.preview_label.configure(cursor="circle")
        self._render_capture(self.preview_index)
        self._write("Blur brush selected: paint over text." if effect == "blur" else "Eraser selected: paint over the unwanted area.")

    def _apply_eraser(self):
        if not self.eraser_enabled.get():
            return
        self.eraser_editing = False
        self.eraser_active_stroke = None
        self.preview_label.configure(cursor="crosshair")
        self._save_current_settings()
        self._render_capture(self.preview_index)
        self._write("Eraser changes applied to this image.")

    def _undo_eraser(self):
        if self.eraser_strokes:
            self.eraser_strokes.pop()
            self.eraser_enabled.set(bool(self.eraser_strokes))
            self._save_current_settings()
            self._render_capture(self.preview_index)
            self._write("Last eraser stroke removed.")

    def _reset_eraser(self):
        self.eraser_strokes = []
        self.eraser_enabled.set(False)
        self.eraser_editing = False
        self.eraser_active_stroke = None
        self.preview_label.configure(cursor="crosshair")
        self._save_current_settings()
        if self.captures:
            self._render_capture(self.preview_index)
        self._write("Eraser reset for this image.")

    def _eraser_point(self, x, y):
        if not self.preview_image_box:
            return None
        x0, y0, x1, y1 = self.preview_image_box
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            return None
        return [
            round((x - x0) / max(1.0, x1 - x0), 5),
            round((y - y0) / max(1.0, y1 - y0), 5),
        ]

    def _eraser_press(self, event):
        point = self._eraser_point(event.x, event.y)
        if point is None:
            return
        stroke = {"size": float(self.eraser_size.get()), "points": [point], "effect": self._retouch_effect}
        self.eraser_strokes.append(stroke)
        self.eraser_active_stroke = stroke

    def _eraser_drag(self, event):
        if self.eraser_active_stroke is None:
            return
        point = self._eraser_point(event.x, event.y)
        if point is None:
            return
        points = self.eraser_active_stroke["points"]
        previous = points[-1]
        points.append(point)
        if self.preview_image_box:
            x0, y0, x1, _ = self.preview_image_box
            px = x0 + previous[0] * (x1 - x0)
            py = y0 + previous[1] * (self.preview_image_box[3] - y0)
            width = max(2, int(float(self.eraser_size.get()) * (x1 - x0) / 100.0))
            self.preview_label.create_line(
                px, py, event.x, event.y,
                fill="#ff4f7b", width=width, capstyle=tk.ROUND, tags="eraser_live",
            )

    def _eraser_release(self):
        if self.eraser_active_stroke is None:
            return
        self.eraser_active_stroke = None
        self.eraser_enabled.set(bool(self.eraser_strokes))
        self._save_current_settings()
        self._render_capture(self.preview_index)

    def _crop_hit_test(self, x, y):
        rect = self._crop_rect()
        if not rect:
            return None
        x0, y0, x1, y1 = rect
        tolerance = 12
        near_left = abs(x - x0) <= tolerance
        near_right = abs(x - x1) <= tolerance
        near_top = abs(y - y0) <= tolerance
        near_bottom = abs(y - y1) <= tolerance
        if near_left and near_top:
            return "nw"
        if near_right and near_top:
            return "ne"
        if near_left and near_bottom:
            return "sw"
        if near_right and near_bottom:
            return "se"
        if near_left and y0 <= y <= y1:
            return "w"
        if near_right and y0 <= y <= y1:
            return "e"
        if near_top and x0 <= x <= x1:
            return "n"
        if near_bottom and x0 <= x <= x1:
            return "s"
        if x0 < x < x1 and y0 < y < y1:
            return "move"
        return None

    def _crop_press(self, event):
        if self.eraser_editing:
            self._eraser_press(event)
            return
        if not self.crop_editing:
            return
        mode = self._crop_hit_test(event.x, event.y)
        if mode:
            self.crop_drag_mode = mode
            self.crop_drag_start = (event.x, event.y)
            self.crop_start_rect = self._crop_rect()

    def _crop_drag(self, event):
        if self.eraser_editing:
            self._eraser_drag(event)
            return
        if not self.crop_drag_mode or not self.crop_start_rect or not self.preview_image_box:
            return
        ix0, iy0, ix1, iy1 = self.preview_image_box
        x0, y0, x1, y1 = self.crop_start_rect
        dx = event.x - self.crop_drag_start[0]
        dy = event.y - self.crop_drag_start[1]
        mode = self.crop_drag_mode
        minimum = 30

        if mode == "move":
            dx = max(ix0 - x0, min(dx, ix1 - x1))
            dy = max(iy0 - y0, min(dy, iy1 - y1))
            x0, x1 = x0 + dx, x1 + dx
            y0, y1 = y0 + dy, y1 + dy
        else:
            if "w" in mode:
                x0 = max(ix0, min(x0 + dx, x1 - minimum))
            if "e" in mode:
                x1 = min(ix1, max(x1 + dx, x0 + minimum))
            if "n" in mode:
                y0 = max(iy0, min(y0 + dy, y1 - minimum))
            if "s" in mode:
                y1 = min(iy1, max(y1 + dy, y0 + minimum))

        width, height = ix1 - ix0, iy1 - iy0
        self.crop_left.set(round((x0 - ix0) * 100.0 / width, 2))
        self.crop_right.set(round((ix1 - x1) * 100.0 / width, 2))
        self.crop_top.set(round((y0 - iy0) * 100.0 / height, 2))
        self.crop_bottom.set(round((iy1 - y1) * 100.0 / height, 2))
        self._draw_preview_canvas()

    def _crop_release(self, _event):
        if self.eraser_editing:
            self._eraser_release()
            return
        if self.crop_drag_mode:
            self.crop_drag_mode = None
            self.crop_drag_start = None
            self.crop_start_rect = None
            self._save_current_settings()

    def _previous_preview(self):
        if self.captures:
            self._save_current_settings()
            self.preview_index = (self.preview_index - 1) % len(self.captures)
            self._load_settings_for_current()
            self._render_capture(self.preview_index)

    def _next_preview(self):
        if self.captures:
            self._save_current_settings()
            self.preview_index = (self.preview_index + 1) % len(self.captures)
            self._load_settings_for_current()
            self._render_capture(self.preview_index)

    def _process(self):
        self._save_current_settings()
        folder = Path(self.input_folder.get()).expanduser()
        background = self._selected_background()
        remove_background = self.remove_background.get()
        mode = self.mode.get()
        settings = json.loads(json.dumps(self.image_settings))
        self._background_job(
            lambda: self._run_process(folder, background, remove_background, mode, settings),
            "Processing batch…",
        )

    def _run_process(self, folder, background, remove_background, mode, settings):
        rows = self.engine.process_batch(
            folder,
            background,
            remove_background,
            mode,
            self._progress,
            per_image_settings=settings,
            resume=True,
        )

        success = sum(row.status == "success" for row in rows)
        skipped = sum(row.status == "skipped" for row in rows)
        review = sum(row.queue == "review" and row.status == "success" for row in rows)
        failed = len(rows) - success - skipped

        self.after(
            0,
            lambda: self._write(
                f"Batch complete — success: {success}, skipped: {skipped}, review: {review}, failed: {failed}"
            ),
        )

    def _approve_file(self):
        source = filedialog.askopenfilename(
            initialdir=DATA / "work/processed"
        )

        if source:
            target = self.engine.approve(
                Path(source)
            )

            self._write(
                f"Approved: {target.name}"
            )

    def _review_file(self):
        source = filedialog.askopenfilename(
            initialdir=DATA / "work/processed"
        )

        if source:
            target = self.engine.send_to_review(
                Path(source)
            )

            self._write(
                f"Sent to review: {target.name}"
            )

    def _export(self):
        self._background_job(
            lambda: self.engine.export_approved(
                self._progress
            ),
            "Exporting approved images…",
        )

    def _background_job(self, function, status):
        self.status_text.set(status)

        def worker():
            try:
                function()

            except Exception as exc:
                self.after(
                    0,
                    lambda err=str(exc): messagebox.showerror(
                        "KADE",
                        err,
                    ),
                )

            finally:
                self.after(
                    0,
                    lambda: self.status_text.set("Ready"),
                )

        threading.Thread(
            target=worker,
            daemon=True,
        ).start()

    def _progress(self, current, total, message):
        self.after(
            0,
            lambda: self._update_progress(
                current,
                total,
                message,
            ),
        )

    def _update_progress(self, current, total, message):
        self.progress["maximum"] = max(
            total,
            1,
        )

        self.progress["value"] = current

        self._write(
            f"[{current}/{total}] {message}"
        )

    def _write(self, message):
        self.log.configure(
            state="normal"
        )

        self.log.insert(
            "end",
            message + "\n",
        )

        self.log.see("end")

        self.log.configure(
            state="disabled"
        )

    def _open_review_window(self):
        self.review_files = self.engine.review_queue_files()
        self.review_index = 0
        if not self.review_files:
            messagebox.showinfo("KADE Review", "No processed or review images are waiting.")
            return
        if self.review_window is not None:
            try:
                if self.review_window.winfo_exists():
                    self.review_window.destroy()
            except Exception:
                pass
        window = tk.Toplevel(self)
        self.review_window = window
        window.title("KADE — Batch Review")
        window.geometry("900x720")
        window.minsize(760, 620)
        top = ttk.Frame(window)
        top.pack(fill="x", padx=12, pady=(10, 4))
        self.review_status = tk.StringVar(value="")
        self.review_filename = tk.StringVar(value="")
        ttk.Label(top, text="Batch Review", font=("Helvetica", 18, "bold")).pack(side="left")
        ttk.Label(top, textvariable=self.review_status).pack(side="right")
        preview_frame = ttk.LabelFrame(window, text="Processed image")
        preview_frame.pack(fill="both", expand=True, padx=12, pady=6)
        self.review_preview_label = ttk.Label(preview_frame, anchor="center", justify="center")
        self.review_preview_label.pack(fill="both", expand=True, padx=10, pady=10)
        ttk.Label(window, textvariable=self.review_filename, anchor="center").pack(fill="x", padx=12, pady=(0, 6))
        action_row = ttk.Frame(window)
        action_row.pack(fill="x", padx=12, pady=6)
        ttk.Button(action_row, text="← Previous", command=self._review_previous).pack(side="left")
        ttk.Button(action_row, text="Approve", command=self._review_approve_current).pack(side="left", expand=True, fill="x", padx=6)
        ttk.Button(action_row, text="Send to Review", command=self._review_send_current).pack(side="left", expand=True, fill="x", padx=6)
        ttk.Button(action_row, text="Reject", command=self._review_reject_current).pack(side="left", expand=True, fill="x", padx=6)
        ttk.Button(action_row, text="Next →", command=self._review_next).pack(side="right")
        second_row = ttk.Frame(window)
        second_row.pack(fill="x", padx=12, pady=(0, 10))
        ttk.Button(second_row, text="Open Approved Folder", command=lambda: self._open(DATA / "work/approved")).pack(side="left")
        ttk.Button(second_row, text="Open Rejected Folder", command=lambda: self._open(DATA / "work/rejected")).pack(side="left", padx=6)
        ttk.Button(second_row, text="Refresh Queue", command=self._review_refresh_queue).pack(side="right")
        self._show_review_current()

    def _show_review_current(self):
        if not self.review_files:
            self.review_filename.set("Review complete")
            self.review_status.set("0 images remaining")
            self.review_preview_label.configure(image="", text="No images remaining in the review queue.")
            return
        self.review_index %= len(self.review_files)
        path = self.review_files[self.review_index]
        with Image.open(path) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")
            image.thumbnail((720, 540), Image.Resampling.LANCZOS)
        self.review_photo = ImageTk.PhotoImage(image)
        self.review_preview_label.configure(image=self.review_photo, text="")
        self.review_filename.set(f"{path.name}  •  queue: {path.parent.name}")
        self.review_status.set(f"{self.review_index + 1} of {len(self.review_files)}")

    def _review_refresh_queue(self):
        self.review_files = self.engine.review_queue_files()
        self.review_index = 0
        self._show_review_current()

    def _review_previous(self):
        if self.review_files:
            self.review_index = (self.review_index - 1) % len(self.review_files)
            self._show_review_current()

    def _review_next(self):
        if self.review_files:
            self.review_index = (self.review_index + 1) % len(self.review_files)
            self._show_review_current()

    def _review_remove_current(self):
        if not self.review_files:
            return
        self.review_files.pop(self.review_index)
        if self.review_files:
            self.review_index %= len(self.review_files)
        else:
            self.review_index = 0
        self._show_review_current()

    def _review_approve_current(self):
        if not self.review_files:
            return
        path = self.review_files[self.review_index]
        try:
            target = self.engine.approve_move(path)
            self._write(f"Approved from review: {target.name}")
            self._review_remove_current()
        except Exception as exc:
            messagebox.showerror("KADE Review", str(exc))

    def _review_send_current(self):
        if not self.review_files:
            return
        path = self.review_files[self.review_index]
        try:
            target = self.engine.send_to_review_move(path)
            self._write(f"Sent to review: {target.name}")
            self.review_files = self.engine.review_queue_files()
            self.review_index = 0
            self._show_review_current()
        except Exception as exc:
            messagebox.showerror("KADE Review", str(exc))

    def _review_reject_current(self):
        if not self.review_files:
            return
        path = self.review_files[self.review_index]
        try:
            target = self.engine.reject(path)
            self._write(f"Rejected: {target.name}")
            self._review_remove_current()
        except Exception as exc:
            messagebox.showerror("KADE Review", str(exc))

    @staticmethod
    def _open(path):
        path.mkdir(
            parents=True,
            exist_ok=True,
        )

        subprocess.run(
            ["open", str(path)]
        )
