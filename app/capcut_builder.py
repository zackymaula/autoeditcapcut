"""CapCut Desktop draft builder powered by pycapcut."""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from pycapcut import (
    AudioMaterial,
    AudioSegment,
    ClipSettings,
    DraftFolder,
    TextBorder,
    TextSegment,
    TextStyle,
    Timerange,
    TrackType,
    TransitionType,
    VideoMaterial,
    VideoSegment,
)

from app.config import AppConfig
from app.media import adjust_audio_speed
from app.planner import TransitionSpec, VideoTimelinePlan


def get_supported_transitions() -> List[TransitionSpec]:
    """Return built-in pycapcut transitions with clean ASCII names (excluding 'undefined')."""
    specs: List[TransitionSpec] = []
    for item in TransitionType:
        display = item.value.name.strip()
        if not display or display.lower() == "undefined":
            continue
        if display.isascii():
            specs.append(TransitionSpec(enum_name=item.name, display_name=display))
    return specs


def _unique_draft_name(drafts_dir: Path, script_name: str) -> str:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = f"{script_name}_{timestamp}"
    candidate = base
    suffix = 1
    while (drafts_dir / candidate).exists():
        candidate = f"{base}_{suffix}"
        suffix += 1
    return candidate


def _update_draft_meta(draft_path: Path, drafts_dir: Path, draft_name: str, duration_us: int) -> None:
    meta_path = draft_path / "draft_meta_info.json"
    if not meta_path.is_file():
        return
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    now_us = int(time.time() * 1_000_000)
    meta["draft_id"] = str(uuid.uuid4()).upper()
    meta["draft_name"] = draft_name
    meta["draft_fold_path"] = draft_path.as_posix()
    meta["draft_root_path"] = drafts_dir.as_posix()
    meta["tm_draft_create"] = now_us
    meta["tm_draft_modified"] = now_us
    meta["tm_duration"] = duration_us
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def build_capcut_draft(
    plan: VideoTimelinePlan,
    config: AppConfig,
    tts_cache_dir: Path,
) -> Tuple[str, Path]:
    """Create a new CapCut Desktop draft from a validated VideoTimelinePlan."""
    drafts_dir = Path(config.drafts_dir)
    if not drafts_dir.is_dir():
        raise FileNotFoundError(f"Folder drafts CapCut tidak ditemukan: {drafts_dir}")

    draft_name = _unique_draft_name(drafts_dir, plan.script_name)
    draft_folder = DraftFolder(str(drafts_dir))
    script = draft_folder.create_draft(
        draft_name,
        plan.canvas_width,
        plan.canvas_height,
        fps=30,
        allow_replace=False,
    )

    script.add_track(TrackType.video, "video_main")
    script.add_track(TrackType.audio, "voiceover")
    script.add_track(TrackType.text, "subtitles")
    if plan.music_path:
        script.add_track(TrackType.audio, "music")

    # 1. Video track (exact slot progression)
    slot_bounds_us: List[Tuple[int, int]] = []
    video_cursor_us = 0
    for seg in plan.segments:
        v_mat = VideoMaterial(str(seg.footage_path))
        target_dur_us = max(100_000, round(seg.slot_duration * 1_000_000))
        src_start_us = max(0, min(round(seg.footage_source_start * 1_000_000), max(0, v_mat.duration - 100_000)))
        src_dur_us = round(target_dur_us * seg.footage_speed)
        max_avail_us = max(100_000, v_mat.duration - src_start_us)
        if src_dur_us > max_avail_us:
            src_dur_us = max_avail_us

        vol = 0.0 if config.mute_footage_audio else 1.0
        clip_settings = ClipSettings(scale_x=seg.footage_scale, scale_y=seg.footage_scale)

        v_seg = VideoSegment(
            v_mat,
            Timerange(video_cursor_us, target_dur_us),
            source_timerange=Timerange(src_start_us, src_dur_us),
            speed=seg.footage_speed,
            volume=vol,
            clip_settings=clip_settings,
        )
        if seg.transition_enum_name and seg.transition_duration > 0:
            tr_enum = TransitionType[seg.transition_enum_name]
            tr_us = max(100_000, round(seg.transition_duration * 1_000_000))
            v_seg.add_transition(tr_enum, duration=tr_us)

        script.add_segment(v_seg, "video_main")
        actual_start = v_seg.target_timerange.start
        actual_end = v_seg.target_timerange.end
        slot_bounds_us.append((actual_start, actual_end))
        video_cursor_us = actual_end

    total_video_us = video_cursor_us

    # 2. Voiceover + Subtitles (locked to exact slot_start_us)
    last_sub_end_us = 0
    for seg, (slot_start_us, slot_end_us) in zip(plan.segments, slot_bounds_us):
        slot_len_us = slot_end_us - slot_start_us
        voice_path = seg.base_voice_path
        if seg.voice_speed > 1.0001:
            adjusted_name = f"{voice_path.stem}_spd_{seg.voice_speed:.4f}{voice_path.suffix}"
            voice_path = adjust_audio_speed(
                voice_path,
                tts_cache_dir / adjusted_name,
                seg.voice_speed,
            )

        a_mat = AudioMaterial(str(voice_path))
        voice_dur_us = min(a_mat.duration, slot_len_us)
        if voice_dur_us >= 50_000:
            a_seg = AudioSegment(
                a_mat,
                Timerange(slot_start_us, voice_dur_us),
                source_timerange=Timerange(0, voice_dur_us),
                speed=1.0,
                volume=1.0,
            )
            script.add_segment(a_seg, "voiceover")

        # Subtitle cues inside this slot
        for idx_c, cue in enumerate(seg.subtitle_cues):
            cue_start_us = max(last_sub_end_us, slot_start_us + round(cue.start_offset * 1_000_000))
            if idx_c == len(seg.subtitle_cues) - 1:
                cue_end_us = min(slot_end_us, slot_start_us + voice_dur_us)
            else:
                cue_end_us = min(slot_end_us, cue_start_us + round(cue.duration * 1_000_000))
            cue_dur_us = cue_end_us - cue_start_us
            if cue_dur_us < 50_000:
                continue

            t_seg = TextSegment(
                cue.text,
                Timerange(cue_start_us, cue_dur_us),
                style=TextStyle(
                    size=6.5,
                    color=(1.0, 1.0, 1.0),
                    align=1,
                    auto_wrapping=False,
                ),
                clip_settings=ClipSettings(transform_y=-0.75),
                border=TextBorder(alpha=1.0, color=(0.0, 0.0, 0.0), width=40.0),
            )
            script.add_segment(t_seg, "subtitles")
            last_sub_end_us = cue_end_us

    # 3. Background music (loop or trim to total_video_us, 15% vol, fade in 1s, fade out 2s)
    if plan.music_path and total_video_us > 0:
        m_mat = AudioMaterial(str(plan.music_path))
        if m_mat.duration > 0:
            music_segments_info: List[Tuple[int, int]] = []
            m_cursor = 0
            while m_cursor < total_video_us:
                chunk_dur = min(m_mat.duration, total_video_us - m_cursor)
                if chunk_dur < 50_000:
                    break
                music_segments_info.append((m_cursor, chunk_dur))
                m_cursor += chunk_dur

            fade_in_target = round(config.music_fade_in * 1_000_000)
            fade_out_target = round(config.music_fade_out * 1_000_000)
            for idx_m, (m_start, m_dur) in enumerate(music_segments_info):
                m_seg = AudioSegment(
                    m_mat,
                    Timerange(m_start, m_dur),
                    source_timerange=Timerange(0, m_dur),
                    speed=1.0,
                    volume=config.music_volume,
                )
                fi = fade_in_target if idx_m == 0 else 0
                fo = fade_out_target if idx_m == len(music_segments_info) - 1 else 0
                if fi > 0 or fo > 0:
                    if fi + fo > m_dur:
                        ratio = m_dur / max(1, fi + fo)
                        fi = int(fi * ratio)
                        fo = int(fo * ratio)
                    m_seg.add_fade(fi, fo)
                script.add_segment(m_seg, "music")

    # 4. SFX at each transition cut point (auto-lane to prevent overlap errors)
    sfx_tracks_end: Dict[str, int] = {}
    for seg, (_, slot_end_us) in zip(plan.segments[:-1], slot_bounds_us[:-1]):
        if not seg.sfx_path:
            continue
        remaining_us = total_video_us - slot_end_us
        if remaining_us < 50_000:
            continue
        s_mat = AudioMaterial(str(seg.sfx_path))
        s_dur_us = min(s_mat.duration, remaining_us)
        if s_dur_us < 50_000:
            continue

        chosen_track: Optional[str] = None
        for track_name, last_end in sfx_tracks_end.items():
            if slot_end_us >= last_end:
                chosen_track = track_name
                break
        if chosen_track is None:
            chosen_track = f"sfx_{len(sfx_tracks_end) + 1}"
            script.add_track(TrackType.audio, chosen_track)
            sfx_tracks_end[chosen_track] = 0

        s_seg = AudioSegment(
            s_mat,
            Timerange(slot_end_us, s_dur_us),
            source_timerange=Timerange(0, s_dur_us),
            speed=1.0,
            volume=0.85,
        )
        script.add_segment(s_seg, chosen_track)
        sfx_tracks_end[chosen_track] = slot_end_us + s_dur_us

    script.save()
    draft_path = drafts_dir / draft_name
    _update_draft_meta(draft_path, drafts_dir, draft_name, script.duration)
    return draft_name, draft_path
