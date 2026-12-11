"""Script-to-footage matching and completeness validation."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from app.script_parser import parse_paragraphs, read_text_with_fallback


VIDEO_EXTENSIONS = {
    ".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v",
    ".wmv", ".flv", ".mpg", ".mpeg", ".ts", ".mts", ".3gp",
}

AUDIO_EXTENSIONS = {
    ".mp3", ".wav", ".aac", ".m4a", ".ogg", ".flac", ".wma", ".opus",
}


@dataclass
class MatchResult:
    """Validation result of matching one script file with its footage subfolder."""

    script_path: Path
    script_name: str
    paragraphs: List[str] = field(default_factory=list)
    footage_paths: List[Path] = field(default_factory=list)
    is_valid: bool = False
    error_message: Optional[str] = None


def scan_script_files(scripts_dir: Path) -> List[Path]:
    """List sorted .txt script files inside scripts_dir."""
    if not scripts_dir.is_dir():
        return []
    return sorted(
        [p for p in scripts_dir.iterdir() if p.is_file() and p.suffix.lower() == ".txt"],
        key=lambda p: p.name.lower(),
    )


def scan_audio_files(folder: Path) -> List[Path]:
    """List sorted valid-extension audio files in a folder."""
    if not folder.is_dir():
        return []
    return sorted(
        [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS],
        key=lambda p: p.name.lower(),
    )


def match_script_with_footage(script_path: Path, footage_root: Path) -> MatchResult:
    """Parse script paragraphs and match 1..N against numbered video files in footage_root/<stem>."""
    script_name = script_path.stem
    try:
        raw_text = read_text_with_fallback(script_path)
    except Exception as exc:
        return MatchResult(
            script_path=script_path,
            script_name=script_name,
            is_valid=False,
            error_message=f"Gagal membaca script: {exc}",
        )

    paragraphs = parse_paragraphs(raw_text)
    if not paragraphs:
        return MatchResult(
            script_path=script_path,
            script_name=script_name,
            paragraphs=[],
            is_valid=False,
            error_message="Script kosong (0 paragraf).",
        )

    footage_sub = footage_root / script_name
    if not footage_sub.is_dir():
        return MatchResult(
            script_path=script_path,
            script_name=script_name,
            paragraphs=paragraphs,
            is_valid=False,
            error_message=f"Subfolder footage '{script_name}' tidak ditemukan di {footage_root}.",
        )

    numbered: Dict[int, Path] = {}
    duplicates: Dict[int, List[str]] = {}
    for entry in sorted(footage_sub.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_file():
            continue
        if entry.suffix.lower() not in VIDEO_EXTENSIONS:
            continue
        if not re.fullmatch(r"\d+", entry.stem):
            continue
        num = int(entry.stem)
        if num in numbered:
            duplicates.setdefault(num, [numbered[num].name]).append(entry.name)
        else:
            numbered[num] = entry

    if duplicates:
        dup_desc = ", ".join(f"#{k}: {v}" for k, v in sorted(duplicates.items()))
        return MatchResult(
            script_path=script_path,
            script_name=script_name,
            paragraphs=paragraphs,
            is_valid=False,
            error_message=f"Terdapat nomor footage ganda ({dup_desc}).",
        )

    expected = set(range(1, len(paragraphs) + 1))
    found = set(numbered.keys())
    missing = sorted(expected - found)
    extra = sorted(found - expected)

    if missing or extra or len(numbered) != len(paragraphs):
        parts = [f"Jumlah paragraf ({len(paragraphs)}) tidak cocok dengan footage bernomor ({len(numbered)})."]
        if missing:
            parts.append(f"Nomor hilang: {missing}.")
        if extra:
            parts.append(f"Nomor berlebih: {extra}.")
        return MatchResult(
            script_path=script_path,
            script_name=script_name,
            paragraphs=paragraphs,
            is_valid=False,
            error_message=" ".join(parts),
        )

    ordered_footage = [numbered[i] for i in range(1, len(paragraphs) + 1)]
    return MatchResult(
        script_path=script_path,
        script_name=script_name,
        paragraphs=paragraphs,
        footage_paths=ordered_footage,
        is_valid=True,
        error_message=None,
    )
