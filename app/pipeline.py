"""Batch orchestration pipeline: scan, validate, TTS, plan preview, and CapCut draft export."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from app.capcut_builder import build_capcut_draft, get_supported_transitions
from app.config import AppConfig
from app.matcher import MatchResult, match_script_with_footage, scan_audio_files, scan_script_files
from app.media import MediaToolError, VideoMetadata, probe_audio_duration, probe_video_info, require_ffmpeg
from app.planner import PlanningError, VideoTimelinePlan, build_video_plan
from app.tts import EdgeTTSProvider, TTSError, TTSProvider


@dataclass
class ScriptItemStatus:
    """State of a single script file shown in the GUI list."""

    match: MatchResult
    status: str         # "Siap", "Ditolak", "Memproses", "Selesai"
    reason: str = ""
    plan: Optional[VideoTimelinePlan] = None
    draft_name: Optional[str] = None

    @property
    def display_status(self) -> str:
        if self.reason:
            return f"{self.status}: {self.reason}"
        return self.status


@dataclass
class BatchSummary:
    """Result counts after running batch processing."""

    total: int
    succeeded: int
    rejected: int
    created_drafts: List[str]


def scan_scripts_status(config: AppConfig) -> List[ScriptItemStatus]:
    """Scan scripts_dir and validate script <-> footage matching for each script."""
    scripts_dir = Path(config.scripts_dir)
    footage_dir = Path(config.footage_dir)
    script_files = scan_script_files(scripts_dir)

    items: List[ScriptItemStatus] = []
    for sp in script_files:
        match = match_script_with_footage(sp, footage_dir)
        if match.is_valid:
            items.append(
                ScriptItemStatus(
                    match=match,
                    status="Siap",
                    reason=f"{len(match.paragraphs)} paragraf cocok",
                )
            )
        else:
            items.append(
                ScriptItemStatus(
                    match=match,
                    status="Ditolak",
                    reason=match.error_message or "Validasi gagal",
                )
            )
    return items


def _probe_audio_pool(
    folder: Path,
    label: str,
    logger: logging.Logger,
) -> List[Tuple[Path, float]]:
    candidates = scan_audio_files(folder)
    if not candidates:
        logger.warning("%s kosong atau tidak memiliki file audio valid: %s", label, folder)
        return []

    valid: List[Tuple[Path, float]] = []
    for path in candidates:
        try:
            dur = probe_audio_duration(path)
            valid.append((path, dur))
        except MediaToolError as exc:
            logger.warning("File %s rusak dilewati (%s): %s", label, path.name, exc)
    if not valid:
        logger.warning("Semua file di %s rusak atau tidak terbaca.", label)
    return valid


def prepare_video_plan(
    match: MatchResult,
    config: AppConfig,
    tts_provider: TTSProvider,
    logger: logging.Logger,
    progress_cb: Optional[Callable[[float, str], None]] = None,
) -> VideoTimelinePlan:
    """Generate/cache TTS, probe media, and build a validated VideoTimelinePlan."""
    require_ffmpeg()
    if not match.is_valid:
        raise PlanningError(match.error_message or "Script tidak valid.")

    total_steps = len(match.paragraphs) + 2
    completed = 0

    def report(msg: str) -> None:
        if progress_cb:
            progress_cb(min(1.0, completed / max(1, total_steps)), msg)

    # 1. TTS per paragraph (cached)
    voice_files: List[Tuple[Path, float]] = []
    for idx, paragraph in enumerate(match.paragraphs, start=1):
        report(f"Membuat/memuat TTS paragraf {idx}/{len(match.paragraphs)}...")
        res = tts_provider.synthesize(paragraph, config.tts_voice, config.tts_base_speed)
        cache_tag = "cache" if res.from_cache else "baru"
        logger.info("[%s] TTS P#%d (%s): %.2fs", match.script_name, idx, cache_tag, res.duration)
        voice_files.append((res.audio_path, res.duration))
        completed += 1

    # 2. Probe footage metadata
    report("Memeriksa metadata footage...")
    video_metas: List[VideoMetadata] = []
    for idx, f_path in enumerate(match.footage_paths, start=1):
        try:
            meta = probe_video_info(f_path)
            video_metas.append(meta)
        except MediaToolError as exc:
            raise PlanningError(
                f"Paragraf #{idx}: footage '{f_path.name}' rusak atau tidak terbaca ({exc})."
            ) from exc
    completed += 1

    # 3. Probe music & SFX candidates
    report("Menghitung alokasi timeline...")
    music_pool = _probe_audio_pool(Path(config.music_dir), "Folder Musik", logger)
    sfx_pool = _probe_audio_pool(Path(config.sfx_dir), "Folder SFX", logger)
    transitions = get_supported_transitions()

    plan = build_video_plan(
        match=match,
        config=config,
        voice_files=voice_files,
        video_metas=video_metas,
        available_transitions=transitions,
        music_candidates=music_pool,
        sfx_candidates=sfx_pool,
    )
    completed += 1
    report("Rencana timeline siap.")
    return plan


def process_batch(
    items: List[ScriptItemStatus],
    config: AppConfig,
    tts_cache_dir: Path,
    logger: logging.Logger,
    on_video_start: Optional[Callable[[int, ScriptItemStatus], None]] = None,
    on_video_progress: Optional[Callable[[int, float, str], None]] = None,
    on_video_done: Optional[Callable[[int, ScriptItemStatus], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> BatchSummary:
    """Process all valid scripts into separate CapCut drafts without stopping on per-video errors."""
    tts_provider = EdgeTTSProvider(cache_dir=tts_cache_dir)
    created_drafts: List[str] = []
    succeeded = 0
    rejected = 0

    for idx, item in enumerate(items):
        if cancel_check and cancel_check():
            logger.warning("Proses batch dihentikan oleh pengguna.")
            break

        if on_video_start:
            on_video_start(idx, item)

        if not item.match.is_valid:
            item.status = "Ditolak"
            item.reason = item.match.error_message or "Validasi pencocokan gagal"
            rejected += 1
            logger.error("[%s] Ditolak: %s", item.match.script_name, item.reason)
            if on_video_done:
                on_video_done(idx, item)
            continue

        try:
            def _plan_cb(frac: float, msg: str, row_idx: int = idx) -> None:
                if on_video_progress:
                    on_video_progress(row_idx, frac * 0.70, msg)

            plan = prepare_video_plan(
                item.match, config, tts_provider, logger, progress_cb=_plan_cb
            )
            item.plan = plan

            if on_video_progress:
                on_video_progress(idx, 0.80, "Menulis draft CapCut...")

            draft_name, draft_path = build_capcut_draft(plan, config, tts_cache_dir)
            item.status = "Selesai"
            item.reason = f"Draft: {draft_name}"
            item.draft_name = draft_name
            succeeded += 1
            created_drafts.append(draft_name)
            logger.info("[%s] Sukses membuat draft: %s (%s)", item.match.script_name, draft_name, draft_path)
            if on_video_progress:
                on_video_progress(idx, 1.0, "Selesai")
        except (PlanningError, TTSError, MediaToolError, FileNotFoundError, ValueError) as exc:
            item.status = "Ditolak"
            item.reason = str(exc)
            rejected += 1
            logger.error("[%s] Ditolak: %s", item.match.script_name, exc)
            if on_video_progress:
                on_video_progress(idx, 0.0, "Ditolak")
        except Exception as exc:
            item.status = "Ditolak"
            item.reason = f"Kesalahan tak terduga: {exc}"
            rejected += 1
            logger.exception("[%s] Error tak terduga", item.match.script_name)
            if on_video_progress:
                on_video_progress(idx, 0.0, "Error")

        if on_video_done:
            on_video_done(idx, item)

    return BatchSummary(
        total=len(items),
        succeeded=succeeded,
        rejected=rejected,
        created_drafts=created_drafts,
    )
