"""Configuration management, validation, and environment auto-detection."""

from __future__ import annotations

import json
import os
import re
import shutil
import winreg
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple


ASPECT_RATIOS: Dict[str, Tuple[int, int]] = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "1:1": (1080, 1080),
}

TTS_VOICES: List[str] = [
    "en-US-GuyNeural",
    "en-US-JennyNeural",
]

FOOTAGE_TRIM_MODES: List[str] = ["awal", "tengah", "acak"]
ALLOCATION_MODES: List[str] = ["proporsional", "bagi_rata"]

MIN_TARGET_SECONDS = 15.0
MAX_TARGET_SECONDS = 30 * 60.0  # 30 minutes = 1800 seconds
MIN_SLOT_SECONDS = 1.5


def detect_capcut_version() -> Optional[str]:
    """Detect installed CapCut Desktop version from Windows Registry or ProductInfo.xml."""
    uninstall_roots = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, subkey_path in uninstall_roots:
        try:
            with winreg.OpenKey(hive, subkey_path) as root_key:
                idx = 0
                while True:
                    try:
                        sub_name = winreg.EnumKey(root_key, idx)
                        idx += 1
                    except OSError:
                        break
                    try:
                        with winreg.OpenKey(root_key, sub_name) as item_key:
                            name, _ = winreg.QueryValueEx(item_key, "DisplayName")
                            if "capcut" in str(name).lower():
                                ver, _ = winreg.QueryValueEx(item_key, "DisplayVersion")
                                return str(ver)
                    except OSError:
                        continue
        except OSError:
            continue

    local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    product_info = Path(local_app_data) / "CapCut" / "Apps" / "ProductInfo.xml"
    if product_info.is_file():
        try:
            tree = ET.parse(product_info)
            full_ver = tree.find(".//full_appver")
            if full_ver is not None and full_ver.attrib.get("value"):
                return full_ver.attrib["value"]
        except ET.ParseError:
            pass
    return None


def detect_capcut_drafts_dir() -> Optional[Path]:
    """Detect CapCut Desktop drafts folder dynamically."""
    local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    capcut_user_data = Path(local_app_data) / "CapCut" / "User Data"

    global_setting = capcut_user_data / "Config" / "globalSetting"
    if global_setting.is_file():
        try:
            text = global_setting.read_text(encoding="utf-8", errors="ignore")
            for line in text.splitlines():
                if line.startswith("currentCustomDraftPath="):
                    raw_path = line.split("=", 1)[1].strip()
                    cleaned = raw_path.replace("\\\\", "\\")
                    candidate = Path(cleaned)
                    if candidate.is_dir():
                        return candidate
        except OSError:
            pass

    default_drafts = capcut_user_data / "Projects" / "com.lveditor.draft"
    if default_drafts.is_dir():
        return default_drafts
    return None


def detect_capcut_exe() -> Optional[Path]:
    """Detect CapCut.exe executable path dynamically."""
    local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    candidates = [
        Path(local_app_data) / "CapCut" / "Apps" / "CapCut.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "CapCut" / "CapCut.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "CapCut" / "CapCut.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def check_ffmpeg_tools() -> Tuple[Optional[str], Optional[str]]:
    """Return (ffmpeg_path, ffprobe_path) if available on PATH."""
    return shutil.which("ffmpeg"), shutil.which("ffprobe")


def parse_mmss(value: str) -> float:
    """Parse 'mm:ss' string into total seconds and validate [15s, 30:00]."""
    if not isinstance(value, str):
        raise ValueError("Format durasi harus mm:ss (contoh: 00:30)")
    cleaned = value.strip()
    match = re.fullmatch(r"(\d{1,3}):([0-5]\d)", cleaned)
    if not match:
        raise ValueError(
            f"Format durasi '{value}' tidak valid. Gunakan format mm:ss (contoh: 00:30 atau 01:30)."
        )
    minutes = int(match.group(1))
    seconds = int(match.group(2))
    total = float(minutes * 60 + seconds)
    if total < MIN_TARGET_SECONDS or total > MAX_TARGET_SECONDS:
        raise ValueError(
            f"Durasi target {cleaned} ({total:.0f} detik) di luar rentang yang diizinkan (00:15 sampai 30:00)."
        )
    return total


@dataclass
class AppConfig:
    """Application settings persisted in config.json."""

    scripts_dir: str = ""
    footage_dir: str = ""
    music_dir: str = ""
    sfx_dir: str = ""
    drafts_dir: str = field(default_factory=lambda: str(detect_capcut_drafts_dir() or ""))

    tts_provider: str = "edge-tts"
    tts_voice: str = "en-US-GuyNeural"
    tts_base_speed: float = 1.0
    max_voice_speed: float = 1.25

    max_footage_speed: float = 2.0
    footage_trim_mode: str = "awal"
    mute_footage_audio: bool = True

    music_volume: float = 0.15
    music_fade_in: float = 1.0
    music_fade_out: float = 2.0

    transition_duration: float = 0.5
    transition_max_slot_ratio: float = 0.20

    aspect_ratio: str = "9:16"
    target_duration: str = "00:30"
    allocation_mode: str = "proporsional"

    def validate(self, require_folders_exist: bool = True) -> List[str]:
        """Validate configuration values and folders, returning human-readable errors."""
        errors: List[str] = []

        folder_labels = [
            ("scripts_dir", "Folder Script"),
            ("footage_dir", "Folder Footage"),
            ("music_dir", "Folder Musik"),
            ("sfx_dir", "Folder SFX"),
            ("drafts_dir", "Folder Drafts CapCut"),
        ]
        if require_folders_exist:
            for attr, label in folder_labels:
                raw = getattr(self, attr, "").strip()
                if not raw:
                    errors.append(f"{label} belum dipilih.")
                elif not Path(raw).is_dir():
                    errors.append(f"{label} tidak ditemukan: {raw}")

        if self.tts_voice not in TTS_VOICES:
            errors.append(f"Suara TTS tidak didukung: {self.tts_voice}")

        if not (0.5 <= self.tts_base_speed <= 2.0):
            errors.append("Kecepatan dasar TTS harus di antara 0.50x dan 2.00x.")

        if not (1.0 <= self.max_voice_speed <= 2.0):
            errors.append("Batas percepatan suara harus di antara 1.00x dan 2.00x.")

        if not (1.0 <= self.max_footage_speed <= 8.0):
            errors.append("Max speed footage harus di antara 1.00x dan 8.00x.")

        if self.footage_trim_mode not in FOOTAGE_TRIM_MODES:
            errors.append(f"Posisi potong footage tidak valid: {self.footage_trim_mode}")

        if not (0.0 <= self.music_volume <= 1.0):
            errors.append("Volume musik harus di antara 0% dan 100%.")

        if not (0.1 <= self.transition_duration <= 3.0):
            errors.append("Durasi transisi harus di antara 0.1 dan 3.0 detik.")

        if self.aspect_ratio not in ASPECT_RATIOS:
            errors.append(f"Rasio canvas tidak valid: {self.aspect_ratio}")

        if self.allocation_mode not in ALLOCATION_MODES:
            errors.append(f"Mode alokasi tidak valid: {self.allocation_mode}")

        try:
            parse_mmss(self.target_duration)
        except ValueError as exc:
            errors.append(str(exc))

        return errors

    @classmethod
    def load(cls, config_path: Path) -> "AppConfig":
        """Load config from JSON file, filling defaults if missing or partial."""
        default_cfg = cls()
        if not config_path.is_file():
            return default_cfg

        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
        except Exception:
            return default_cfg

        if not isinstance(raw, dict):
            return default_cfg

        valid_fields = asdict(default_cfg)
        merged = {k: raw.get(k, v) for k, v in valid_fields.items()}
        cfg = cls(**merged)
        if not cfg.drafts_dir:
            detected = detect_capcut_drafts_dir()
            if detected:
                cfg.drafts_dir = str(detected)
        return cfg

    def save(self, config_path: Path) -> None:
        """Persist configuration to JSON file."""
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
