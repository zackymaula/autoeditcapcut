"""CustomTkinter desktop GUI for CapCut Auto Editor."""

from __future__ import annotations

import logging
import queue
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional

import customtkinter as ctk

from app import __app_name__, __version__
from app.config import (
    ALLOCATION_MODES,
    ASPECT_RATIOS,
    FOOTAGE_TRIM_MODES,
    TTS_VOICES,
    AppConfig,
    check_ffmpeg_tools,
    detect_capcut_drafts_dir,
    detect_capcut_exe,
    detect_capcut_version,
    parse_mmss,
)
from app.logger import setup_logging
from app.pipeline import ScriptItemStatus, prepare_video_plan, process_batch, scan_scripts_status
from app.planner import VideoTimelinePlan
from app.tts import EdgeTTSProvider


RATIO_LABELS = {
    "9:16 (1080x1920)": "9:16",
    "16:9 (1920x1080)": "16:9",
    "1:1 (1080x1080)": "1:1",
}
RATIO_TO_LABEL = {v: k for k, v in RATIO_LABELS.items()}

ALLOC_LABELS = {
    "Proporsional": "proporsional",
    "Bagi rata": "bagi_rata",
}
ALLOC_TO_LABEL = {v: k for k, v in ALLOC_LABELS.items()}

TRIM_LABELS = {
    "Dari awal": "awal",
    "Dari tengah": "tengah",
    "Acak": "acak",
}
TRIM_TO_LABEL = {v: k for k, v in TRIM_LABELS.items()}


class PreviewWindow(ctk.CTkToplevel):
    """Modal timeline preview table for a single video plan."""

    def __init__(self, master: ctk.CTkBaseClass, plan: VideoTimelinePlan) -> None:
        super().__init__(master)
        self.title(f"Pratinjau Timeline - {plan.script_name}")
        self.geometry("1040x520")
        self.minsize(860, 400)
        self.transient(master)
        self.grab_set()

        header = ctk.CTkFrame(self)
        header.pack(fill="x", padx=14, pady=(12, 8))

        music_name = plan.music_path.name if plan.music_path else "(Tidak ada musik)"
        alloc_text = ALLOC_TO_LABEL.get(plan.allocation_mode, plan.allocation_mode)
        summary_text = (
            f"Script: {plan.script_name}   |   Rasio: {plan.aspect_ratio} ({plan.canvas_width}x{plan.canvas_height})   |   "
            f"Target: {plan.target_duration:.1f}s   |   Mode: {alloc_text}   |   Musik: {music_name}"
        )
        ctk.CTkLabel(header, text=summary_text, font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=10, pady=8
        )

        table_frame = ctk.CTkFrame(self)
        table_frame.pack(fill="both", expand=True, padx=14, pady=(0, 12))

        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "Preview.Treeview",
            background="#1e222a",
            foreground="#e6edf3",
            fieldbackground="#1e222a",
            rowheight=28,
            font=("Segoe UI", 10),
        )
        style.configure(
            "Preview.Treeview.Heading",
            background="#2b313c",
            foreground="#ffffff",
            font=("Segoe UI", 10, "bold"),
        )

        columns = (
            "paragraf",
            "kata",
            "slot",
            "v_speed",
            "f_speed",
            "f_part",
            "transisi",
            "sfx",
        )
        tree = ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            style="Preview.Treeview",
        )
        headings = {
            "paragraf": ("Paragraf", 75, "center"),
            "kata": ("Jumlah Kata", 95, "center"),
            "slot": ("Slot (dtk)", 90, "center"),
            "v_speed": ("Kec. Suara", 95, "center"),
            "f_speed": ("Kec. Footage", 105, "center"),
            "f_part": ("Bagian Footage", 210, "w"),
            "transisi": ("Transisi", 175, "w"),
            "sfx": ("SFX", 150, "w"),
        }
        for col, (title, width, anchor) in headings.items():
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor=anchor)

        y_scroll = ttk.Scrollbar(table_frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=y_scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        y_scroll.pack(side="right", fill="y")

        for seg in plan.segments:
            tree.insert(
                "",
                "end",
                values=(
                    f"#{seg.paragraph_index}",
                    seg.word_count,
                    f"{seg.slot_duration:.2f}s",
                    f"{seg.voice_speed:.2f}x",
                    f"{seg.footage_speed:.2f}x",
                    seg.footage_range_label,
                    seg.transition_label,
                    seg.sfx_label,
                ),
            )

        btn_close = ctk.CTkButton(self, text="Tutup", width=110, command=self.destroy)
        btn_close.pack(pady=(0, 12))


class ScriptRowWidget(ctk.CTkFrame):
    """Single script row with selection highlight, status label, and per-video progress bar."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        index: int,
        item: ScriptItemStatus,
        on_select: callable,
    ) -> None:
        super().__init__(master, corner_radius=8, fg_color="#232730")
        self.index = index
        self._on_select = on_select

        self.grid_columnconfigure(1, weight=1)

        self.radio_btn = ctk.CTkRadioButton(
            self,
            text="",
            width=24,
            command=lambda: self._on_select(self.index),
        )
        self.radio_btn.grid(row=0, column=0, rowspan=2, padx=(10, 4), pady=8, sticky="w")

        self.title_label = ctk.CTkLabel(
            self,
            text=item.match.script_path.name,
            font=ctk.CTkFont(size=13, weight="bold"),
            anchor="w",
        )
        self.title_label.grid(row=0, column=1, padx=4, pady=(6, 0), sticky="ew")

        self.status_label = ctk.CTkLabel(
            self,
            text=item.display_status,
            font=ctk.CTkFont(size=11),
            anchor="w",
            wraplength=540,
            justify="left",
        )
        self.status_label.grid(row=1, column=1, padx=4, pady=(0, 6), sticky="ew")

        self.progress_bar = ctk.CTkProgressBar(self, width=150, height=10)
        self.progress_bar.set(0.0)
        self.progress_bar.grid(row=0, column=2, padx=(8, 12), pady=(10, 2), sticky="e")

        self.progress_text = ctk.CTkLabel(
            self,
            text="0%",
            font=ctk.CTkFont(size=11),
            width=150,
            anchor="e",
        )
        self.progress_text.grid(row=1, column=2, padx=(8, 12), pady=(0, 6), sticky="e")

        self.bind("<Button-1>", lambda _e: self._on_select(self.index))
        self.title_label.bind("<Button-1>", lambda _e: self._on_select(self.index))
        self.status_label.bind("<Button-1>", lambda _e: self._on_select(self.index))
        self.update_status(item)

    def set_selected(self, selected: bool) -> None:
        if selected:
            self.radio_btn.select()
            self.configure(fg_color="#2d3646")
        else:
            self.radio_btn.deselect()
            self.configure(fg_color="#232730")

    def update_status(self, item: ScriptItemStatus) -> None:
        color_map = {
            "Siap": "#6ee7b7",
            "Selesai": "#38bdf8",
            "Memproses": "#fbbf24",
            "Ditolak": "#f87171",
        }
        self.status_label.configure(
            text=item.display_status,
            text_color=color_map.get(item.status, "#cbd5e1"),
        )
        if item.status == "Selesai":
            self.progress_bar.set(1.0)
            self.progress_text.configure(text="100% - Selesai")

    def set_progress(self, fraction: float, label: str = "") -> None:
        clamped = max(0.0, min(1.0, fraction))
        self.progress_bar.set(clamped)
        pct = int(round(clamped * 100))
        self.progress_text.configure(text=f"{pct}% - {label}" if label else f"{pct}%")


class CapCutAutoEditorApp(ctk.CTk):
    """Main desktop window for CapCut Auto Editor."""

    def __init__(self, project_root: Path) -> None:
        super().__init__()
        self.project_root = project_root
        self.config_path = project_root / "config.json"
        self.tts_cache_dir = project_root / "cache" / "tts"
        self.log_dir = project_root / "logs"

        self.config_data = AppConfig.load(self.config_path)
        self._ui_queue: queue.Queue = queue.Queue()
        self.logger = setup_logging(self.log_dir, ui_callback=self._enqueue_log)

        self.script_items: List[ScriptItemStatus] = []
        self.row_widgets: List[ScriptRowWidget] = []
        self.selected_index: Optional[int] = None
        self._is_busy = False
        self._cancel_requested = False

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title(f"{__app_name__} v{__version__}")
        self.geometry("1080x760")
        self.minsize(960, 680)

        self._build_ui()
        self._load_settings_to_widgets()
        self._check_environment_startup()
        self.refresh_scripts()

        self.after(100, self._drain_ui_queue)

    def _enqueue_log(self, message: str) -> None:
        self._ui_queue.put(("log", message))

    def _run_on_ui(self, fn: callable) -> None:
        self._ui_queue.put(("call", fn))

    def _drain_ui_queue(self) -> None:
        while True:
            try:
                kind, payload = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                self._append_log_line(payload)
            elif kind == "call":
                try:
                    payload()
                except Exception:
                    self.logger.exception("Error updating UI callback")
        self.after(100, self._drain_ui_queue)

    def _append_log_line(self, line: str) -> None:
        self.log_textbox.configure(state="normal")
        self.log_textbox.insert("end", line + "\n")
        self.log_textbox.see("end")
        self.log_textbox.configure(state="disabled")

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Top bar
        top_bar = ctk.CTkFrame(self, corner_radius=0, fg_color="#161920")
        top_bar.grid(row=0, column=0, sticky="ew")
        top_bar.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            top_bar,
            text=f"{__app_name__}",
            font=ctk.CTkFont(size=18, weight="bold"),
        ).grid(row=0, column=0, padx=16, pady=10, sticky="w")

        self.env_badge = ctk.CTkLabel(
            top_bar,
            text="",
            font=ctk.CTkFont(size=12),
            text_color="#94a3b8",
        )
        self.env_badge.grid(row=0, column=1, padx=8, pady=10, sticky="w")

        self.btn_open_capcut = ctk.CTkButton(
            top_bar,
            text="Buka CapCut",
            width=130,
            fg_color="#0ea5e9",
            hover_color="#0284c7",
            command=self._on_open_capcut,
        )
        self.btn_open_capcut.grid(row=0, column=2, padx=16, pady=10, sticky="e")

        # Tabs: Halaman Utama & Halaman Pengaturan
        self.tabview = ctk.CTkTabview(self)
        self.tabview.grid(row=1, column=0, padx=12, pady=(6, 12), sticky="nsew")
        self.tab_main = self.tabview.add("Halaman Utama")
        self.tab_settings = self.tabview.add("Pengaturan")

        self._build_main_tab()
        self._build_settings_tab()

    def _build_main_tab(self) -> None:
        self.tab_main.grid_columnconfigure(0, weight=1)
        self.tab_main.grid_rowconfigure(1, weight=3)
        self.tab_main.grid_rowconfigure(3, weight=2)

        # Controls bar
        ctrl = ctk.CTkFrame(self.tab_main)
        ctrl.grid(row=0, column=0, sticky="ew", padx=6, pady=(4, 8))

        ctk.CTkLabel(ctrl, text="Rasio Canvas:").grid(row=0, column=0, padx=(12, 4), pady=10)
        self.ratio_var = ctk.StringVar(value=RATIO_TO_LABEL[self.config_data.aspect_ratio])
        self.ratio_menu = ctk.CTkOptionMenu(
            ctrl,
            values=list(RATIO_LABELS.keys()),
            variable=self.ratio_var,
            width=170,
        )
        self.ratio_menu.grid(row=0, column=1, padx=4, pady=10)

        ctk.CTkLabel(ctrl, text="Durasi Target (mm:ss):").grid(row=0, column=2, padx=(14, 4), pady=10)
        self.target_entry = ctk.CTkEntry(ctrl, width=85, placeholder_text="00:30")
        self.target_entry.grid(row=0, column=3, padx=4, pady=10)

        ctk.CTkLabel(ctrl, text="Mode Alokasi:").grid(row=0, column=4, padx=(14, 4), pady=10)
        self.alloc_var = ctk.StringVar(value=ALLOC_TO_LABEL.get(self.config_data.allocation_mode, "Proporsional"))
        self.alloc_menu = ctk.CTkOptionMenu(
            ctrl,
            values=list(ALLOC_LABELS.keys()),
            variable=self.alloc_var,
            width=140,
        )
        self.alloc_menu.grid(row=0, column=5, padx=4, pady=10)

        self.btn_refresh = ctk.CTkButton(
            ctrl, text="Muat Ulang", width=110, fg_color="#475569", hover_color="#334155",
            command=self.refresh_scripts,
        )
        self.btn_refresh.grid(row=0, column=6, padx=(16, 6), pady=10)

        # Script list section
        list_container = ctk.CTkFrame(self.tab_main)
        list_container.grid(row=1, column=0, sticky="nsew", padx=6, pady=(0, 8))
        list_container.grid_columnconfigure(0, weight=1)
        list_container.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(
            list_container,
            text="Daftar Script Terdeteksi",
            font=ctk.CTkFont(size=14, weight="bold"),
        ).grid(row=0, column=0, padx=12, pady=(8, 4), sticky="w")

        self.scripts_scroll = ctk.CTkScrollableFrame(list_container)
        self.scripts_scroll.grid(row=1, column=0, padx=8, pady=(0, 8), sticky="nsew")
        self.scripts_scroll.grid_columnconfigure(0, weight=1)

        # Action buttons bar
        actions = ctk.CTkFrame(self.tab_main, fg_color="transparent")
        actions.grid(row=2, column=0, sticky="ew", padx=6, pady=(0, 8))
        actions.grid_columnconfigure(3, weight=1)

        self.btn_preview = ctk.CTkButton(
            actions,
            text="Pratinjau",
            width=140,
            fg_color="#6366f1",
            hover_color="#4f46e5",
            command=self._on_preview_clicked,
        )
        self.btn_preview.grid(row=0, column=0, padx=(0, 8))

        self.btn_process = ctk.CTkButton(
            actions,
            text="Proses Semua",
            width=160,
            fg_color="#10b981",
            hover_color="#059669",
            command=self._on_process_all_clicked,
        )
        self.btn_process.grid(row=0, column=1, padx=(0, 8))

        self.btn_cancel = ctk.CTkButton(
            actions,
            text="Hentikan",
            width=110,
            fg_color="#ef4444",
            hover_color="#dc2626",
            state="disabled",
            command=self._on_cancel_clicked,
        )
        self.btn_cancel.grid(row=0, column=2, padx=(0, 12))

        self.batch_status_label = ctk.CTkLabel(
            actions,
            text="Siap memproses.",
            font=ctk.CTkFont(size=12),
            anchor="e",
        )
        self.batch_status_label.grid(row=0, column=3, sticky="e")

        # Log panel
        log_frame = ctk.CTkFrame(self.tab_main)
        log_frame.grid(row=3, column=0, sticky="nsew", padx=6, pady=(0, 4))
        log_frame.grid_columnconfigure(0, weight=1)
        log_frame.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(
            log_frame,
            text="Log Aktivitas",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, padx=12, pady=(6, 2), sticky="w")

        self.log_textbox = ctk.CTkTextbox(log_frame, state="disabled", font=("Consolas", 11))
        self.log_textbox.grid(row=1, column=0, padx=8, pady=(0, 8), sticky="nsew")

    def _build_settings_tab(self) -> None:
        self.tab_settings.grid_columnconfigure(0, weight=1)
        self.tab_settings.grid_rowconfigure(0, weight=1)

        scroll = ctk.CTkScrollableFrame(self.tab_settings)
        scroll.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        scroll.grid_columnconfigure(1, weight=1)

        self.folder_entries: Dict[str, ctk.CTkEntry] = {}
        folder_specs = [
            ("scripts_dir", "Folder Script (.txt)"),
            ("footage_dir", "Folder Footage"),
            ("music_dir", "Folder Musik"),
            ("sfx_dir", "Folder SFX"),
            ("drafts_dir", "Folder Drafts CapCut"),
        ]
        for row_idx, (key, label) in enumerate(folder_specs):
            ctk.CTkLabel(scroll, text=label, width=180, anchor="w").grid(
                row=row_idx, column=0, padx=(12, 8), pady=6, sticky="w"
            )
            entry = ctk.CTkEntry(scroll)
            entry.grid(row=row_idx, column=1, padx=4, pady=6, sticky="ew")
            self.folder_entries[key] = entry
            ctk.CTkButton(
                scroll,
                text="Browse...",
                width=95,
                command=lambda k=key: self._browse_folder(k),
            ).grid(row=row_idx, column=2, padx=(6, 12), pady=6)

        row_cur = len(folder_specs)
        ctk.CTkButton(
            scroll,
            text="Deteksi Ulang Folder CapCut",
            width=200,
            fg_color="#475569",
            hover_color="#334155",
            command=self._redetect_capcut_folder,
        ).grid(row=row_cur, column=1, padx=4, pady=(0, 12), sticky="w")
        row_cur += 1

        # TTS & Editing settings
        ctk.CTkLabel(scroll, text="Suara TTS (Inggris)", anchor="w").grid(
            row=row_cur, column=0, padx=(12, 8), pady=6, sticky="w"
        )
        self.tts_voice_var = ctk.StringVar(value=self.config_data.tts_voice)
        ctk.CTkOptionMenu(scroll, values=TTS_VOICES, variable=self.tts_voice_var, width=240).grid(
            row=row_cur, column=1, padx=4, pady=6, sticky="w"
        )
        row_cur += 1

        self.numeric_entries: Dict[str, ctk.CTkEntry] = {}
        num_specs = [
            ("tts_base_speed", "Kecepatan Dasar TTS (mis. 1.0)"),
            ("max_voice_speed", "Batas Percepatan Suara (maks, mis. 1.25)"),
            ("max_footage_speed", "Max Speed Footage (mis. 2.0)"),
            ("music_volume_pct", "Volume Musik (%) (mis. 15)"),
            ("transition_duration", "Durasi Transisi (detik, mis. 0.5)"),
        ]
        for key, label in num_specs:
            ctk.CTkLabel(scroll, text=label, anchor="w").grid(
                row=row_cur, column=0, padx=(12, 8), pady=6, sticky="w"
            )
            e = ctk.CTkEntry(scroll, width=140)
            e.grid(row=row_cur, column=1, padx=4, pady=6, sticky="w")
            self.numeric_entries[key] = e
            row_cur += 1

        ctk.CTkLabel(scroll, text="Posisi Potong Footage", anchor="w").grid(
            row=row_cur, column=0, padx=(12, 8), pady=6, sticky="w"
        )
        self.trim_mode_var = ctk.StringVar(
            value=TRIM_TO_LABEL.get(self.config_data.footage_trim_mode, "Dari awal")
        )
        ctk.CTkOptionMenu(
            scroll, values=list(TRIM_LABELS.keys()), variable=self.trim_mode_var, width=180
        ).grid(row=row_cur, column=1, padx=4, pady=6, sticky="w")
        row_cur += 1

        self.mute_footage_var = ctk.BooleanVar(value=self.config_data.mute_footage_audio)
        ctk.CTkCheckBox(
            scroll,
            text="Bisukan audio asli footage",
            variable=self.mute_footage_var,
        ).grid(row=row_cur, column=1, padx=4, pady=10, sticky="w")
        row_cur += 1

        ctk.CTkButton(
            scroll,
            text="Simpan Pengaturan",
            width=180,
            height=38,
            fg_color="#10b981",
            hover_color="#059669",
            command=self._save_settings,
        ).grid(row=row_cur, column=1, padx=4, pady=14, sticky="w")

    def _load_settings_to_widgets(self) -> None:
        for key, entry in self.folder_entries.items():
            entry.delete(0, "end")
            entry.insert(0, getattr(self.config_data, key, ""))

        self.target_entry.delete(0, "end")
        self.target_entry.insert(0, self.config_data.target_duration)
        self.ratio_var.set(RATIO_TO_LABEL.get(self.config_data.aspect_ratio, "9:16 (1080x1920)"))
        self.alloc_var.set(ALLOC_TO_LABEL.get(self.config_data.allocation_mode, "Proporsional"))

        self.tts_voice_var.set(self.config_data.tts_voice)
        self.trim_mode_var.set(TRIM_TO_LABEL.get(self.config_data.footage_trim_mode, "Dari awal"))
        self.mute_footage_var.set(self.config_data.mute_footage_audio)

        num_vals = {
            "tts_base_speed": f"{self.config_data.tts_base_speed:.2f}",
            "max_voice_speed": f"{self.config_data.max_voice_speed:.2f}",
            "max_footage_speed": f"{self.config_data.max_footage_speed:.2f}",
            "music_volume_pct": f"{self.config_data.music_volume * 100:.0f}",
            "transition_duration": f"{self.config_data.transition_duration:.2f}",
        }
        for key, val in num_vals.items():
            self.numeric_entries[key].delete(0, "end")
            self.numeric_entries[key].insert(0, val)

    def _sync_main_controls_to_config(self) -> bool:
        """Read main-page controls into config_data and validate target duration."""
        self.config_data.aspect_ratio = RATIO_LABELS.get(self.ratio_var.get(), "9:16")
        self.config_data.allocation_mode = ALLOC_LABELS.get(self.alloc_var.get(), "proporsional")
        raw_dur = self.target_entry.get().strip()
        try:
            parse_mmss(raw_dur)
        except ValueError as exc:
            messagebox.showerror("Durasi Target Tidak Valid", str(exc))
            return False
        self.config_data.target_duration = raw_dur
        self.config_data.save(self.config_path)
        return True

    def _browse_folder(self, key: str) -> None:
        current = self.folder_entries[key].get().strip()
        chosen = filedialog.askdirectory(
            initialdir=current if current and Path(current).is_dir() else str(self.project_root)
        )
        if chosen:
            self.folder_entries[key].delete(0, "end")
            self.folder_entries[key].insert(0, chosen)

    def _redetect_capcut_folder(self) -> None:
        detected = detect_capcut_drafts_dir()
        if detected:
            self.folder_entries["drafts_dir"].delete(0, "end")
            self.folder_entries["drafts_dir"].insert(0, str(detected))
            messagebox.showinfo("CapCut Terdeteksi", f"Folder drafts ditemukan:\n{detected}")
        else:
            messagebox.showwarning(
                "Tidak Ditemukan",
                "Folder drafts CapCut tidak terdeteksi otomatis. Silakan pilih manual dengan Browse.",
            )

    def _save_settings(self) -> None:
        try:
            tts_base = float(self.numeric_entries["tts_base_speed"].get().strip())
            max_v = float(self.numeric_entries["max_voice_speed"].get().strip())
            max_f = float(self.numeric_entries["max_footage_speed"].get().strip())
            mus_pct = float(self.numeric_entries["music_volume_pct"].get().strip())
            tr_dur = float(self.numeric_entries["transition_duration"].get().strip())
        except ValueError:
            messagebox.showerror("Input Tidak Valid", "Pastikan semua nilai angka diisi dengan format numerik yang benar.")
            return

        candidate = AppConfig(
            scripts_dir=self.folder_entries["scripts_dir"].get().strip(),
            footage_dir=self.folder_entries["footage_dir"].get().strip(),
            music_dir=self.folder_entries["music_dir"].get().strip(),
            sfx_dir=self.folder_entries["sfx_dir"].get().strip(),
            drafts_dir=self.folder_entries["drafts_dir"].get().strip(),
            tts_voice=self.tts_voice_var.get(),
            tts_base_speed=tts_base,
            max_voice_speed=max_v,
            max_footage_speed=max_f,
            footage_trim_mode=TRIM_LABELS.get(self.trim_mode_var.get(), "awal"),
            mute_footage_audio=self.mute_footage_var.get(),
            music_volume=mus_pct / 100.0,
            transition_duration=tr_dur,
            aspect_ratio=RATIO_LABELS.get(self.ratio_var.get(), self.config_data.aspect_ratio),
            target_duration=self.target_entry.get().strip() or self.config_data.target_duration,
            allocation_mode=ALLOC_LABELS.get(self.alloc_var.get(), self.config_data.allocation_mode),
        )
        errors = candidate.validate(require_folders_exist=True)
        if errors:
            messagebox.showerror("Validasi Pengaturan Gagal", "\n".join(f"- {e}" for e in errors))
            return

        self.config_data = candidate
        self.config_data.save(self.config_path)
        self.logger.info("Pengaturan disimpan ke %s", self.config_path)
        self.refresh_scripts()
        messagebox.showinfo("Tersimpan", "Pengaturan berhasil disimpan dan divalidasi.")

    def _check_environment_startup(self) -> None:
        cc_ver = detect_capcut_version() or "Tidak terdeteksi"
        ff, fp = check_ffmpeg_tools()
        ff_status = "FFmpeg OK" if (ff and fp) else "FFmpeg TIDAK DITEMUKAN!"
        self.env_badge.configure(text=f"CapCut: {cc_ver}  |  {ff_status}")
        self.logger.info("Startup check — CapCut: %s | %s", cc_ver, ff_status)
        if not ff or not fp:
            self.logger.error("FFmpeg/FFprobe tidak ditemukan di PATH. Pemrosesan video tidak akan berjalan.")

    def refresh_scripts(self) -> None:
        for child in self.scripts_scroll.winfo_children():
            child.destroy()
        self.row_widgets.clear()
        self.script_items.clear()
        self.selected_index = None

        if not self.config_data.scripts_dir or not Path(self.config_data.scripts_dir).is_dir():
            ctk.CTkLabel(
                self.scripts_scroll,
                text="Silakan atur Folder Script & Folder Footage di tab Pengaturan terlebih dahulu.",
                text_color="#94a3b8",
            ).grid(row=0, column=0, padx=12, pady=20)
            return

        items = scan_scripts_status(self.config_data)
        self.script_items = items
        if not items:
            ctk.CTkLabel(
                self.scripts_scroll,
                text="Folder script kosong (tidak ada file .txt ditemukan).",
                text_color="#fbbf24",
            ).grid(row=0, column=0, padx=12, pady=20)
            self.logger.warning("Folder script kosong: %s", self.config_data.scripts_dir)
            return

        for idx, item in enumerate(items):
            row = ScriptRowWidget(self.scripts_scroll, idx, item, on_select=self._select_script_row)
            row.grid(row=idx, column=0, padx=4, pady=4, sticky="ew")
            self.row_widgets.append(row)

        # Select first ready item or index 0
        first_ready = next((i for i, it in enumerate(items) if it.match.is_valid), 0)
        self._select_script_row(first_ready)
        self.logger.info("Terdeteksi %d script (%d siap, %d ditolak).",
                         len(items),
                         sum(1 for i in items if i.match.is_valid),
                         sum(1 for i in items if not i.match.is_valid))

    def _select_script_row(self, index: int) -> None:
        if index < 0 or index >= len(self.row_widgets):
            return
        self.selected_index = index
        for idx, row in enumerate(self.row_widgets):
            row.set_selected(idx == index)

    def _set_busy(self, busy: bool) -> None:
        self._is_busy = busy
        state_normal = "disabled" if busy else "normal"
        self.btn_preview.configure(state=state_normal)
        self.btn_process.configure(state=state_normal)
        self.btn_refresh.configure(state=state_normal)
        self.btn_cancel.configure(state="normal" if busy else "disabled")

    def _validate_before_run(self) -> bool:
        ff, fp = check_ffmpeg_tools()
        if not ff or not fp:
            messagebox.showerror(
                "FFmpeg Tidak Ditemukan",
                "FFmpeg dan FFprobe harus terpasang dan ada di PATH sistem.",
            )
            return False
        if not self._sync_main_controls_to_config():
            return False
        errors = self.config_data.validate(require_folders_exist=True)
        if errors:
            messagebox.showerror(
                "Pengaturan Belum Lengkap",
                "Periksa tab Pengaturan:\n" + "\n".join(f"- {e}" for e in errors),
            )
            return False
        if not self.script_items:
            messagebox.showwarning("Tidak Ada Script", "Tidak ada file script .txt yang terdeteksi.")
            return False
        return True

    def _on_preview_clicked(self) -> None:
        if self._is_busy or not self._validate_before_run():
            return
        if self.selected_index is None:
            messagebox.showinfo("Pilih Script", "Pilih salah satu script dari daftar terlebih dahulu.")
            return

        idx = self.selected_index
        item = self.script_items[idx]
        if not item.match.is_valid:
            messagebox.showerror("Script Ditolak", item.match.error_message or "Validasi gagal.")
            return

        self._set_busy(True)
        self.batch_status_label.configure(text=f"Menyiapkan pratinjau: {item.match.script_name}...")

        def worker() -> None:
            tts_provider = EdgeTTSProvider(cache_dir=self.tts_cache_dir)
            try:
                def cb(frac: float, msg: str) -> None:
                    self._run_on_ui(lambda f=frac, m=msg: self.row_widgets[idx].set_progress(f, m))

                plan = prepare_video_plan(item.match, self.config_data, tts_provider, self.logger, progress_cb=cb)
                item.plan = plan

                def show_ok() -> None:
                    self.row_widgets[idx].set_progress(1.0, "Pratinjau siap")
                    self.batch_status_label.configure(text="Pratinjau selesai.")
                    self._set_busy(False)
                    PreviewWindow(self, plan)

                self._run_on_ui(show_ok)
            except Exception as exc:
                err_msg = str(exc)
                self.logger.error("[%s] Pratinjau gagal: %s", item.match.script_name, err_msg)

                def show_err() -> None:
                    item.status = "Ditolak"
                    item.reason = err_msg
                    self.row_widgets[idx].update_status(item)
                    self.row_widgets[idx].set_progress(0.0, "Ditolak")
                    self.batch_status_label.configure(text="Pratinjau ditolak.")
                    self._set_busy(False)
                    messagebox.showerror("Video Ditolak", err_msg)

                self._run_on_ui(show_err)

        threading.Thread(target=worker, daemon=True).start()

    def _on_process_all_clicked(self) -> None:
        if self._is_busy or not self._validate_before_run():
            return

        self.refresh_scripts()
        if not self.script_items:
            return

        self._cancel_requested = False
        self._set_busy(True)
        self.batch_status_label.configure(text="Memulai pemrosesan batch...")
        total = len(self.script_items)

        def worker() -> None:
            def on_start(idx: int, item: ScriptItemStatus) -> None:
                def ui() -> None:
                    item.status = "Memproses"
                    item.reason = ""
                    self.row_widgets[idx].update_status(item)
                    self.batch_status_label.configure(
                        text=f"Memproses video {idx + 1}/{total}: {item.match.script_name}"
                    )
                self._run_on_ui(ui)

            def on_prog(idx: int, frac: float, msg: str) -> None:
                self._run_on_ui(lambda i=idx, f=frac, m=msg: self.row_widgets[i].set_progress(f, m))

            def on_done(idx: int, item: ScriptItemStatus) -> None:
                self._run_on_ui(lambda i=idx, it=item: self.row_widgets[i].update_status(it))

            summary = process_batch(
                self.script_items,
                self.config_data,
                self.tts_cache_dir,
                self.logger,
                on_video_start=on_start,
                on_video_progress=on_prog,
                on_video_done=on_done,
                cancel_check=lambda: self._cancel_requested,
            )

            def finish() -> None:
                self._set_busy(False)
                self.batch_status_label.configure(
                    text=f"Selesai: {summary.succeeded} berhasil, {summary.rejected} ditolak."
                )
                msg = (
                    f"Pemrosesan selesai.\n"
                    f"Total: {summary.total}\n"
                    f"Berhasil: {summary.succeeded}\n"
                    f"Ditolak: {summary.rejected}"
                )
                if summary.created_drafts:
                    msg += "\n\nDraft dibuat:\n- " + "\n- ".join(summary.created_drafts)
                messagebox.showinfo("Batch Selesai", msg)

            self._run_on_ui(finish)

        threading.Thread(target=worker, daemon=True).start()

    def _on_cancel_clicked(self) -> None:
        self._cancel_requested = True
        self.batch_status_label.configure(text="Menghentikan setelah video aktif selesai...")

    def _on_open_capcut(self) -> None:
        exe = detect_capcut_exe()
        if not exe:
            messagebox.showerror(
                "CapCut Tidak Ditemukan",
                "CapCut.exe tidak ditemukan otomatis di lokasi standar Windows.",
            )
            return
        try:
            subprocess.Popen([str(exe)], creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
            self.logger.info("Membuka CapCut Desktop: %s", exe)
        except Exception as exc:
            messagebox.showerror("Gagal Membuka CapCut", str(exc))
