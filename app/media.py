"""FFprobe metadata inspection and FFmpeg pitch-preserving audio speed adjustment."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List


class MediaToolError(RuntimeError):
    """Raised when ffmpeg/ffprobe is missing or fails to process a media file."""


@dataclass(frozen=True)
class VideoMetadata:
    """Video stream metadata returned by ffprobe."""

    duration: float
    width: int
    height: int


def require_ffmpeg() -> None:
    """Ensure ffmpeg and ffprobe are available on PATH."""
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise MediaToolError(
            "FFmpeg / FFprobe tidak ditemukan di PATH. Silakan pasang FFmpeg terlebih dahulu."
        )


def _run_ffprobe_json(path: Path) -> dict:
    if not shutil.which("ffprobe"):
        raise MediaToolError("FFprobe tidak ditemukan di PATH.")
    if not path.is_file():
        raise MediaToolError(f"File media tidak ditemukan: {path}")

    cmd = [
        "ffprobe",
        "-v", "error",
        "-show_format",
        "-show_streams",
        "-of", "json",
        str(path),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0:
        detail = proc.stderr.strip() or "exit code non-zero"
        raise MediaToolError(f"File rusak atau tidak terbaca ({path.name}): {detail}")

    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise MediaToolError(f"Output ffprobe tidak valid untuk {path.name}: {exc}") from exc


def probe_audio_duration(path: Path) -> float:
    """Measure audio duration in seconds using ffprobe."""
    data = _run_ffprobe_json(path)
    audio_streams = [s for s in data.get("streams", []) if s.get("codec_type") == "audio"]
    if not audio_streams:
        raise MediaToolError(f"File audio tidak memiliki stream audio valid: {path.name}")

    dur_raw = data.get("format", {}).get("duration") or audio_streams[0].get("duration")
    try:
        duration = float(dur_raw)
    except (TypeError, ValueError) as exc:
        raise MediaToolError(f"Durasi audio tidak terbaca pada {path.name}") from exc

    if duration <= 0:
        raise MediaToolError(f"Durasi audio tidak valid ({duration}s) pada {path.name}")
    return duration


def probe_video_info(path: Path) -> VideoMetadata:
    """Measure video duration and display dimensions (accounting for rotation) using ffprobe."""
    data = _run_ffprobe_json(path)
    video_streams = [s for s in data.get("streams", []) if s.get("codec_type") == "video"]
    if not video_streams:
        raise MediaToolError(f"File video tidak memiliki stream video valid: {path.name}")

    vs = video_streams[0]
    dur_raw = vs.get("duration") or data.get("format", {}).get("duration")
    try:
        duration = float(dur_raw)
        width = int(vs.get("width", 0))
        height = int(vs.get("height", 0))
    except (TypeError, ValueError) as exc:
        raise MediaToolError(f"Metadata video tidak lengkap pada {path.name}") from exc

    if duration <= 0 or width <= 0 or height <= 0:
        raise MediaToolError(
            f"Metadata video tidak valid pada {path.name} (dur={duration}, {width}x{height})"
        )

    rotation = 0
    tags_rot = vs.get("tags", {}).get("rotate")
    if tags_rot is not None:
        try:
            rotation = int(float(tags_rot))
        except ValueError:
            rotation = 0
    for side in vs.get("side_data_list", []):
        if "rotation" in side:
            try:
                rotation = int(float(side["rotation"]))
            except (TypeError, ValueError):
                pass

    if abs(rotation) % 180 == 90:
        width, height = height, width

    return VideoMetadata(duration=duration, width=width, height=height)


def build_atempo_filter(speed: float) -> str:
    """Build chained FFmpeg atempo filter expression keeping each stage within [0.5, 2.0]."""
    if speed <= 0:
        raise ValueError(f"Kecepatan audio harus positif, bukan {speed}")

    stages: List[float] = []
    remaining = speed
    while remaining > 2.0:
        stages.append(2.0)
        remaining /= 2.0
    while remaining < 0.5:
        stages.append(0.5)
        remaining /= 0.5
    stages.append(remaining)
    return ",".join(f"atempo={val:.6f}" for val in stages)


def adjust_audio_speed(input_path: Path, output_path: Path, speed: float) -> Path:
    """Create a pitch-preserved speed-adjusted audio file via FFmpeg atempo."""
    if abs(speed - 1.0) < 1e-4:
        return input_path

    if not shutil.which("ffmpeg"):
        raise MediaToolError("FFmpeg tidak ditemukan di PATH.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.is_file() and output_path.stat().st_size > 0:
        return output_path

    atempo_expr = build_atempo_filter(speed)
    tmp_path = output_path.with_suffix(f".tmp{output_path.suffix}")
    cmd = [
        "ffmpeg",
        "-y",
        "-i", str(input_path),
        "-filter:a", atempo_expr,
        "-vn",
        str(tmp_path),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0 or not tmp_path.is_file():
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        detail = proc.stderr.strip()[-400:] if proc.stderr else "exit code non-zero"
        raise MediaToolError(f"FFmpeg gagal mengubah kecepatan audio {input_path.name}: {detail}")

    tmp_path.replace(output_path)
    return output_path
