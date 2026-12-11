"""Unit tests for duration allocation, voiceover speed limits, and footage fitting."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from app.config import AppConfig, parse_mmss
from app.matcher import MatchResult
from app.media import VideoMetadata
from app.planner import (
    PlanningError,
    TransitionSpec,
    allocate_slots,
    build_video_plan,
    compute_cover_scale,
    compute_footage_fit,
    compute_transition_duration,
    compute_voice_fit,
)


def test_parse_mmss_valid_and_bounds() -> None:
    assert parse_mmss("00:15") == 15.0
    assert parse_mmss("01:30") == 90.0
    assert parse_mmss("30:00") == 1800.0

    with pytest.raises(ValueError):
        parse_mmss("00:14")
    with pytest.raises(ValueError):
        parse_mmss("30:01")
    with pytest.raises(ValueError):
        parse_mmss("123")


def test_allocate_slots_proportional_and_equal() -> None:
    # Equal: 20s / 4 clips = 5s each
    slots_eq = allocate_slots(20.0, [2.0, 4.0, 2.0, 2.0], "bagi_rata")
    assert slots_eq == [pytest.approx(5.0)] * 4

    # Proportional: voice 2s + 6s = 8s -> target 16s gives 4s + 12s
    slots_prop = allocate_slots(16.0, [2.0, 6.0], "proporsional")
    assert slots_prop[0] == pytest.approx(4.0)
    assert slots_prop[1] == pytest.approx(12.0)


def test_allocate_slots_rejects_under_minimum_1_5s() -> None:
    with pytest.raises(PlanningError, match="1.50s|1,50s|minimum"):
        allocate_slots(15.0, [1.0] * 12, "bagi_rata")  # 15 / 12 = 1.25s < 1.5s


def test_voice_fit_within_and_over_limit() -> None:
    spd, dur = compute_voice_fit(3.0, 5.0, 1.25, paragraph_index=1, word_count=7)
    assert spd == 1.0
    assert dur == 3.0

    spd2, dur2 = compute_voice_fit(6.0, 5.0, 1.25, paragraph_index=2, word_count=15)
    assert spd2 == pytest.approx(1.2)
    assert dur2 == 5.0

    with pytest.raises(PlanningError) as exc_info:
        compute_voice_fit(7.0, 5.0, 1.25, paragraph_index=3, word_count=20)
    msg = str(exc_info.value)
    assert "#3" in msg
    assert "20 kata" in msg
    assert "7.00s" in msg and "5.00s" in msg
    assert "kurangi teks" in msg.lower()


def test_footage_fit_rejects_shorter_clip() -> None:
    with pytest.raises(PlanningError, match="lebih pendek"):
        compute_footage_fit(
            footage_duration=4.5,
            slot_duration=5.0,
            max_footage_speed=2.0,
            trim_mode="awal",
            paragraph_index=1,
            footage_name="01.mp4",
        )


def test_footage_fit_example_60s_in_5s_slot() -> None:
    # Example from spec: slot 5s, footage 60s, max_speed 2x -> speed 2x, 10s source
    spd, start, used = compute_footage_fit(
        footage_duration=60.0,
        slot_duration=5.0,
        max_footage_speed=2.0,
        trim_mode="awal",
        paragraph_index=1,
        footage_name="01.mp4",
    )
    assert spd == pytest.approx(2.0)
    assert start == pytest.approx(0.0)
    assert used == pytest.approx(10.0)


def test_footage_fit_trim_modes_center_and_random() -> None:
    # Slot 5s, max_speed 2x -> uses 10s out of 30s -> excess 20s -> tengah starts at 10s
    spd, start, used = compute_footage_fit(30.0, 5.0, 2.0, "tengah", 1, "01.mp4")
    assert spd == pytest.approx(2.0)
    assert used == pytest.approx(10.0)
    assert start == pytest.approx(10.0)

    rng = random.Random(42)
    spd_r, start_r, used_r = compute_footage_fit(30.0, 5.0, 2.0, "acak", 1, "01.mp4", rng=rng)
    assert spd_r == pytest.approx(2.0)
    assert used_r == pytest.approx(10.0)
    assert 0.0 <= start_r <= 20.0


def test_footage_fit_intermediate_speed() -> None:
    # Slot 5s, footage 7.5s, max_speed 2x -> speed 1.5x, uses all 7.5s starting at 0
    spd, start, used = compute_footage_fit(7.5, 5.0, 2.0, "tengah", 1, "01.mp4")
    assert spd == pytest.approx(1.5)
    assert start == pytest.approx(0.0)
    assert used == pytest.approx(7.5)


def test_cover_scale_and_transition_cap() -> None:
    # 16:9 in 9:16 -> (16/9) / (9/16) = 256/81
    assert compute_cover_scale(1920, 1080, 1080, 1920) == pytest.approx(256 / 81)
    assert compute_cover_scale(1920, 1080, 1920, 1080) == pytest.approx(1.0)

    # 20% of shorter slot (min(2.0, 4.0) * 0.2 = 0.4s < 0.5s configured)
    assert compute_transition_duration(0.5, 2.0, 4.0, 0.20) == pytest.approx(0.4)
    assert compute_transition_duration(0.5, 5.0, 6.0, 0.20) == pytest.approx(0.5)


def test_build_video_plan_integration(tmp_path: Path) -> None:
    match = MatchResult(
        script_path=tmp_path / "demo.txt",
        script_name="demo",
        paragraphs=["Hello world.", "Second sentence here."],
        footage_paths=[tmp_path / "01.mp4", tmp_path / "02.mp4"],
        is_valid=True,
    )
    cfg = AppConfig(target_duration="00:20", allocation_mode="bagi_rata", aspect_ratio="9:16")
    plan = build_video_plan(
        match=match,
        config=cfg,
        voice_files=[(tmp_path / "v1.mp3", 3.0), (tmp_path / "v2.mp3", 4.0)],
        video_metas=[VideoMetadata(15.0, 1920, 1080), VideoMetadata(12.0, 1080, 1920)],
        available_transitions=[TransitionSpec("White_Flash", "White Flash")],
        music_candidates=[(tmp_path / "bgm.wav", 10.0)],
        sfx_candidates=[(tmp_path / "whoosh.wav", 0.4)],
        rng=random.Random(1),
    )
    assert len(plan.segments) == 2
    assert plan.segments[0].slot_duration == pytest.approx(10.0)
    assert plan.segments[0].transition_name == "White Flash"
    assert plan.segments[0].sfx_path == tmp_path / "whoosh.wav"
    assert plan.segments[1].transition_enum_name is None
    assert plan.music_path == tmp_path / "bgm.wav"
