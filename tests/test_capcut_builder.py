"""Integration test for CapCut draft generation using sample_data (offline)."""

from __future__ import annotations

import json
import random
import subprocess
from pathlib import Path

from app.capcut_builder import build_capcut_draft, get_supported_transitions
from app.config import AppConfig
from app.matcher import match_script_with_footage, scan_audio_files
from app.media import probe_audio_duration, probe_video_info
from app.planner import build_video_plan


def test_build_capcut_draft_from_sample_data(tmp_path: Path) -> None:
    project_root = Path(__file__).resolve().parent.parent
    sample_scripts = project_root / "sample_data" / "scripts"
    sample_footage = project_root / "sample_data" / "footage"
    sample_music = project_root / "sample_data" / "music"
    sample_sfx = project_root / "sample_data" / "sfx"

    drafts_dir = tmp_path / "drafts"
    drafts_dir.mkdir()
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()

    # Generate 3 short local dummy voice WAV files (offline)
    voice_files = []
    for idx in range(1, 4):
        wav = tmp_path / f"voice_{idx}.wav"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=330:duration=4", str(wav)],
            check=True,
            capture_output=True,
        )
        voice_files.append((wav, probe_audio_duration(wav)))

    script_path = sample_scripts / "morning_routine.txt"
    match = match_script_with_footage(script_path, sample_footage)
    assert match.is_valid

    cfg = AppConfig(
        scripts_dir=str(sample_scripts),
        footage_dir=str(sample_footage),
        music_dir=str(sample_music),
        sfx_dir=str(sample_sfx),
        drafts_dir=str(drafts_dir),
        target_duration="00:24",
        aspect_ratio="9:16",
        allocation_mode="proporsional",
    )
    metas = [probe_video_info(p) for p in match.footage_paths]
    music_pool = [(p, probe_audio_duration(p)) for p in scan_audio_files(sample_music)]
    sfx_pool = [(p, probe_audio_duration(p)) for p in scan_audio_files(sample_sfx)]

    plan = build_video_plan(
        match=match,
        config=cfg,
        voice_files=voice_files,
        video_metas=metas,
        available_transitions=get_supported_transitions(),
        music_candidates=music_pool,
        sfx_candidates=sfx_pool,
        rng=random.Random(7),
    )

    draft_name, draft_path = build_capcut_draft(plan, cfg, cache_dir)
    assert draft_name.startswith("morning_routine_")
    dc_file = draft_path / "draft_content.json"
    meta_file = draft_path / "draft_meta_info.json"
    assert dc_file.is_file()
    assert meta_file.is_file()

    dc = json.loads(dc_file.read_text(encoding="utf-8"))
    assert dc["canvas_config"]["width"] == 1080
    assert dc["canvas_config"]["height"] == 1920
    assert len(dc["materials"]["videos"]) == 3
    assert len(dc["materials"]["transitions"]) == 2
    assert len(dc["materials"]["texts"]) >= 3
    assert len(dc["materials"]["audio_fades"]) >= 1
    assert dc["duration"] > 20_000_000

    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    assert meta["draft_name"] == draft_name
