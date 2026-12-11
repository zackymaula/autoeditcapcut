"""Timeline planning: duration allocation, voice/footage fitting, transitions, and preview data."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from app.config import (
    ASPECT_RATIOS,
    MAX_TARGET_SECONDS,
    MIN_SLOT_SECONDS,
    MIN_TARGET_SECONDS,
    AppConfig,
    parse_mmss,
)
from app.matcher import MatchResult
from app.media import VideoMetadata
from app.script_parser import SubtitleCue, count_words, split_subtitle_cues


class PlanningError(ValueError):
    """Raised when a video fails duration, voice-fit, or footage-fit validation."""


@dataclass(frozen=True)
class TransitionSpec:
    """Selected transition enum member name and display label."""

    enum_name: str
    display_name: str


@dataclass
class SegmentPlan:
    """Planned timeline parameters for paragraph/footage N (1-indexed)."""

    paragraph_index: int
    paragraph_text: str
    word_count: int

    slot_start: float
    slot_duration: float

    base_voice_path: Path
    base_voice_duration: float
    voice_speed: float
    fitted_voice_duration: float

    footage_path: Path
    footage_duration: float
    footage_width: int
    footage_height: int
    footage_speed: float
    footage_source_start: float
    footage_source_duration: float
    footage_scale: float
    trim_mode: str

    subtitle_cues: List[SubtitleCue] = field(default_factory=list)

    # Cut point at the end of this segment (if not last segment)
    transition_name: str = "-"
    transition_enum_name: Optional[str] = None
    transition_duration: float = 0.0
    sfx_path: Optional[Path] = None
    sfx_duration: float = 0.0

    @property
    def footage_range_label(self) -> str:
        end_t = self.footage_source_start + self.footage_source_duration
        return f"{self.footage_source_start:.2f}s - {end_t:.2f}s ({self.trim_mode})"

    @property
    def sfx_label(self) -> str:
        return self.sfx_path.name if self.sfx_path else "-"

    @property
    def transition_label(self) -> str:
        if not self.transition_enum_name:
            return "-"
        return f"{self.transition_name} ({self.transition_duration:.2f}s)"


@dataclass
class VideoTimelinePlan:
    """Complete verified timeline plan for one script/video."""

    script_name: str
    script_path: Path
    aspect_ratio: str
    canvas_width: int
    canvas_height: int
    target_duration: float
    allocation_mode: str
    segments: List[SegmentPlan]
    music_path: Optional[Path] = None
    music_duration: float = 0.0


def allocate_slots(
    target_seconds: float,
    voice_durations: Sequence[float],
    mode: str,
) -> List[float]:
    """Allocate target_seconds across N clips using 'proporsional' or 'bagi_rata'."""
    count = len(voice_durations)
    if count == 0:
        raise PlanningError("Tidak ada paragraf untuk dialokasikan.")

    if target_seconds < MIN_TARGET_SECONDS or target_seconds > MAX_TARGET_SECONDS:
        raise PlanningError(
            f"Durasi target {target_seconds:.1f}s berada di luar rentang 15 detik - 30 menit."
        )

    avg_slot = target_seconds / count
    if avg_slot < MIN_SLOT_SECONDS - 1e-9:
        raise PlanningError(
            f"Slot rata-rata terlalu pendek ({avg_slot:.2f}s < minimum {MIN_SLOT_SECONDS:.2f}s) "
            f"untuk target {target_seconds:.1f}s dan {count} footage. "
            f"Naikkan durasi target minimal menjadi {count * MIN_SLOT_SECONDS:.1f} detik atau kurangi paragraf."
        )

    if mode == "bagi_rata":
        return [avg_slot] * count

    if mode == "proporsional":
        total_v = sum(voice_durations)
        if total_v <= 0:
            raise PlanningError("Total durasi voiceover tidak valid (<= 0).")
        return [target_seconds * (v / total_v) for v in voice_durations]

    raise PlanningError(f"Mode alokasi tidak dikenal: {mode}")


def compute_voice_fit(
    voice_duration: float,
    slot_duration: float,
    max_voice_speed: float,
    paragraph_index: int,
    word_count: int,
) -> Tuple[float, float]:
    """Return (voice_speed, fitted_duration) or raise PlanningError if exceeds max_voice_speed."""
    if voice_duration <= slot_duration + 1e-6:
        return 1.0, min(voice_duration, slot_duration)

    needed_speed = voice_duration / slot_duration
    if needed_speed > max_voice_speed + 1e-6:
        raise PlanningError(
            f"Paragraf #{paragraph_index} ({word_count} kata) tidak muat di slot: "
            f"durasi suara {voice_duration:.2f}s vs slot {slot_duration:.2f}s "
            f"(butuh kecepatan {needed_speed:.2f}x, melebihi batas {max_voice_speed:.2f}x). "
            f"Saran: kurangi teks pada paragraf #{paragraph_index} atau naikkan durasi target."
        )
    return needed_speed, slot_duration


def compute_footage_fit(
    footage_duration: float,
    slot_duration: float,
    max_footage_speed: float,
    trim_mode: str,
    paragraph_index: int,
    footage_name: str,
    rng: Optional[random.Random] = None,
) -> Tuple[float, float, float]:
    """Return (footage_speed, source_start, source_duration) or raise PlanningError if too short."""
    if footage_duration < slot_duration - 1e-4:
        raise PlanningError(
            f"Paragraf #{paragraph_index}: durasi footage '{footage_name}' ({footage_duration:.2f}s) "
            f"lebih pendek dari slot ({slot_duration:.2f}s). Video ditolak (tidak di-loop atau freeze frame)."
        )

    raw_ratio = footage_duration / slot_duration
    footage_speed = min(max(1.0, raw_ratio), max_footage_speed)
    source_used = min(footage_duration, slot_duration * footage_speed)
    excess = max(0.0, footage_duration - source_used)

    if excess <= 1e-6 or trim_mode == "awal":
        source_start = 0.0
    elif trim_mode == "tengah":
        source_start = excess / 2.0
    elif trim_mode == "acak":
        generator = rng if rng is not None else random
        source_start = generator.uniform(0.0, excess)
    else:
        raise PlanningError(f"Mode posisi potong footage tidak dikenal: {trim_mode}")

    return footage_speed, source_start, source_used


def compute_cover_scale(
    src_width: int,
    src_height: int,
    dst_width: int,
    dst_height: int,
) -> float:
    """Compute CapCut uniform scale factor so footage fills canvas (scale-to-fill, center crop)."""
    if src_width <= 0 or src_height <= 0 or dst_width <= 0 or dst_height <= 0:
        return 1.0
    src_ar = src_width / src_height
    dst_ar = dst_width / dst_height
    if abs(src_ar - dst_ar) < 1e-4:
        return 1.0
    return max(src_ar / dst_ar, dst_ar / src_ar)


def compute_transition_duration(
    configured_duration: float,
    left_slot: float,
    right_slot: float,
    max_slot_ratio: float = 0.20,
) -> float:
    """Cap transition duration at max_slot_ratio (default 20%) of the shorter adjacent slot."""
    max_allowed = min(left_slot, right_slot) * max_slot_ratio
    return max(0.0, min(configured_duration, max_allowed))


def build_video_plan(
    match: MatchResult,
    config: AppConfig,
    voice_files: Sequence[Tuple[Path, float]],
    video_metas: Sequence[VideoMetadata],
    available_transitions: Sequence[TransitionSpec],
    music_candidates: Sequence[Tuple[Path, float]],
    sfx_candidates: Sequence[Tuple[Path, float]],
    rng: Optional[random.Random] = None,
) -> VideoTimelinePlan:
    """Assemble and validate the full VideoTimelinePlan for one video."""
    if not match.is_valid:
        raise PlanningError(match.error_message or "Validasi pencocokan gagal.")

    generator = rng if rng is not None else random
    target_seconds = parse_mmss(config.target_duration)
    dst_w, dst_h = ASPECT_RATIOS[config.aspect_ratio]

    voice_durations = [dur for _, dur in voice_files]
    slots = allocate_slots(target_seconds, voice_durations, config.allocation_mode)

    segments: List[SegmentPlan] = []
    cursor = 0.0
    n = len(match.paragraphs)

    for idx in range(n):
        p_num = idx + 1
        paragraph = match.paragraphs[idx]
        words = count_words(paragraph)
        slot_dur = slots[idx]
        v_path, v_dur = voice_files[idx]
        f_path = match.footage_paths[idx]
        v_meta = video_metas[idx]

        v_speed, fitted_v_dur = compute_voice_fit(
            v_dur, slot_dur, config.max_voice_speed, p_num, words
        )
        f_speed, f_start, f_used = compute_footage_fit(
            v_meta.duration,
            slot_dur,
            config.max_footage_speed,
            config.footage_trim_mode,
            p_num,
            f_path.name,
            rng=generator,
        )
        scale = compute_cover_scale(v_meta.width, v_meta.height, dst_w, dst_h)
        cues = split_subtitle_cues(paragraph, fitted_v_dur)

        seg = SegmentPlan(
            paragraph_index=p_num,
            paragraph_text=paragraph,
            word_count=words,
            slot_start=cursor,
            slot_duration=slot_dur,
            base_voice_path=v_path,
            base_voice_duration=v_dur,
            voice_speed=v_speed,
            fitted_voice_duration=fitted_v_dur,
            footage_path=f_path,
            footage_duration=v_meta.duration,
            footage_width=v_meta.width,
            footage_height=v_meta.height,
            footage_speed=f_speed,
            footage_source_start=f_start,
            footage_source_duration=f_used,
            footage_scale=scale,
            trim_mode=config.footage_trim_mode,
            subtitle_cues=cues,
        )
        segments.append(seg)
        cursor += slot_dur

    # Assign transitions and SFX at each cut point between clip i and clip i+1
    for idx in range(n - 1):
        left_seg = segments[idx]
        right_seg = segments[idx + 1]
        t_dur = compute_transition_duration(
            config.transition_duration,
            left_seg.slot_duration,
            right_seg.slot_duration,
            config.transition_max_slot_ratio,
        )
        if available_transitions and t_dur > 0:
            chosen_tr = generator.choice(available_transitions)
            left_seg.transition_name = chosen_tr.display_name
            left_seg.transition_enum_name = chosen_tr.enum_name
            left_seg.transition_duration = t_dur

        if sfx_candidates:
            chosen_sfx, sfx_dur = generator.choice(sfx_candidates)
            left_seg.sfx_path = chosen_sfx
            left_seg.sfx_duration = sfx_dur

    music_path: Optional[Path] = None
    music_dur = 0.0
    if music_candidates:
        music_path, music_dur = generator.choice(music_candidates)

    return VideoTimelinePlan(
        script_name=match.script_name,
        script_path=match.script_path,
        aspect_ratio=config.aspect_ratio,
        canvas_width=dst_w,
        canvas_height=dst_h,
        target_duration=target_seconds,
        allocation_mode=config.allocation_mode,
        segments=segments,
        music_path=music_path,
        music_duration=music_dur,
    )
