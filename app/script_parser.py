"""Script file reader (encoding fallback), paragraph splitter, and subtitle cue splitter."""

from __future__ import annotations

import re
import textwrap
from dataclasses import dataclass
from pathlib import Path
from typing import List


FALLBACK_ENCODINGS = ("utf-8-sig", "utf-8", "utf-16", "cp1252", "latin-1")


@dataclass(frozen=True)
class SubtitleCue:
    """Single subtitle display segment within a paragraph slot."""

    text: str
    start_offset: float  # seconds relative to slot start
    duration: float      # seconds


def read_text_with_fallback(path: Path) -> str:
    """Read a text script file trying UTF-8 first, then fallback encodings."""
    raw = path.read_bytes()
    if b"\x00" in raw and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise ValueError(f"File script tampak rusak atau biner: {path.name}")

    last_exc: Exception | None = None
    for enc in FALLBACK_ENCODINGS:
        try:
            return raw.decode(enc)
        except UnicodeDecodeError as exc:
            last_exc = exc
            continue
    raise ValueError(f"Gagal membaca encoding script {path.name}: {last_exc}")


def parse_paragraphs(text: str) -> List[str]:
    """Split script text into paragraphs.

    Rule:
    - Paragraphs are blocks separated by one or more blank lines.
    - If no blank lines exist, each non-empty line is treated as one paragraph.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []

    if re.search(r"\n[ \t]*\n", normalized):
        raw_blocks = re.split(r"\n(?:[ \t]*\n)+", normalized)
        paragraphs: List[str] = []
        for block in raw_blocks:
            joined = " ".join(line.strip() for line in block.splitlines() if line.strip())
            if joined:
                paragraphs.append(joined)
        return paragraphs

    return [line.strip() for line in normalized.splitlines() if line.strip()]


def count_words(text: str) -> int:
    """Count words in an English paragraph."""
    return len(re.findall(r"\S+", text))


def _wrap_max_two_lines(chunk: str, max_chars_per_line: int) -> List[str]:
    """Split a sentence/phrase into formatted blocks where each block has at most 2 lines."""
    words = chunk.split()
    if not words:
        return []

    max_block_chars = max_chars_per_line * 2
    # Try balanced 1-2 line wrap directly if short enough
    wrapped = textwrap.wrap(
        chunk,
        width=max_chars_per_line,
        break_long_words=True,
        break_on_hyphens=True,
    )
    if len(wrapped) <= 2:
        return ["\n".join(wrapped)]

    # Split long sentence into sub-chunks (prefer comma/semicolon clauses)
    sub_pieces: List[str] = []
    clauses = re.split(r"(?<=[,;:])\s+", chunk)
    for clause in clauses:
        clause_wrapped = textwrap.wrap(
            clause,
            width=max_chars_per_line,
            break_long_words=True,
            break_on_hyphens=True,
        )
        if len(clause_wrapped) <= 2:
            sub_pieces.append("\n".join(clause_wrapped))
        else:
            # Chunk lines in pairs so each display has max 2 lines
            for idx in range(0, len(clause_wrapped), 2):
                pair = clause_wrapped[idx : idx + 2]
                sub_pieces.append("\n".join(pair))

    # Merge adjacent 1-line pieces if they fit together within max_block_chars and <=2 lines
    merged: List[str] = []
    for piece in sub_pieces:
        flat = piece.replace("\n", " ")
        if merged:
            prev_flat = merged[-1].replace("\n", " ")
            combined = f"{prev_flat} {flat}"
            if len(combined) <= max_block_chars:
                comb_wrapped = textwrap.wrap(
                    combined,
                    width=max_chars_per_line,
                    break_long_words=True,
                    break_on_hyphens=True,
                )
                if len(comb_wrapped) <= 2:
                    merged[-1] = "\n".join(comb_wrapped)
                    continue
        merged.append(piece)
    return merged


def split_subtitle_cues(
    paragraph: str,
    total_duration: float,
    max_chars_per_line: int = 38,
) -> List[SubtitleCue]:
    """Split a paragraph by sentences (and max 2 lines/cue) with character-proportional durations."""
    cleaned = " ".join(paragraph.split())
    if not cleaned or total_duration <= 0:
        return []

    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
    display_blocks: List[str] = []
    for sentence in sentences:
        display_blocks.extend(_wrap_max_two_lines(sentence, max_chars_per_line))

    if not display_blocks:
        return []

    weights = [max(1, len(block.replace("\n", "").strip())) for block in display_blocks]
    total_weight = sum(weights)

    cues: List[SubtitleCue] = []
    cursor = 0.0
    for idx, (block, weight) in enumerate(zip(display_blocks, weights)):
        if idx == len(display_blocks) - 1:
            dur = max(0.05, total_duration - cursor)
        else:
            dur = total_duration * (weight / total_weight)
        cues.append(SubtitleCue(text=block, start_offset=cursor, duration=dur))
        cursor += dur
    return cues
