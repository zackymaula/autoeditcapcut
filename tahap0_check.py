"""Tahap 0 environment & CapCut Draft compatibility verification script.

Checks:
1. Dynamically detects CapCut Desktop version and drafts directory (no hardcoded user path).
2. Verifies existing CapCut draft_content.json files are plain JSON (not encrypted).
3. Verifies ffmpeg & ffprobe availability.
4. Generates minimal local test media in ./tahap0_assets/ and creates a test draft
   in the CapCut drafts folder containing:
   - 2 video clips (clip 1 at 1.0x, clip 2 at 2.0x speed)
   - 1 transition between the 2 clips
   - 1 text segment
   - 1 audio segment
5. Prints a clear report so the user can open the draft in CapCut and confirm.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import uuid
import winreg
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pycapcut as cc
from pycapcut import (
    AudioSegment,
    ClipSettings,
    DraftFolder,
    TextSegment,
    TextStyle,
    TrackType,
    TransitionType,
    VideoSegment,
    trange,
)


def detect_capcut_version() -> Tuple[Optional[str], str]:
    """Detect installed CapCut version from Windows Registry and ProductInfo.xml."""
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
                                return str(ver), f"Registry ({sub_name})"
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
                return full_ver.attrib["value"], str(product_info)
            app_ver = tree.find(".//appver")
            if app_ver is not None and app_ver.attrib.get("value"):
                return app_ver.attrib["value"], str(product_info)
        except ET.ParseError:
            pass

    return None, "Not detected"


def detect_capcut_drafts_dir() -> Tuple[Optional[Path], str]:
    """Detect CapCut drafts folder dynamically from CapCut config or standard LOCALAPPDATA path."""
    local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    capcut_user_data = Path(local_app_data) / "CapCut" / "User Data"

    global_setting = capcut_user_data / "Config" / "globalSetting"
    if global_setting.is_file():
        try:
            text = global_setting.read_text(encoding="utf-8", errors="ignore")
            for line in text.splitlines():
                if line.startswith("currentCustomDraftPath="):
                    raw_path = line.split("=", 1)[1].strip()
                    # CapCut stores escaped backslashes in globalSetting
                    cleaned = raw_path.replace("\\\\", "\\")
                    candidate = Path(cleaned)
                    if candidate.is_dir():
                        return candidate, f"globalSetting ({global_setting})"
        except OSError:
            pass

    default_drafts = capcut_user_data / "Projects" / "com.lveditor.draft"
    if default_drafts.is_dir():
        return default_drafts, "Default LOCALAPPDATA path"

    return None, "Not found"


def check_existing_drafts_plain_json(drafts_dir: Path) -> List[Dict[str, Any]]:
    """Inspect existing drafts to confirm draft_content.json is unencrypted plain JSON."""
    results: List[Dict[str, Any]] = []
    for entry in sorted(drafts_dir.iterdir()):
        if not entry.is_dir():
            continue
        dc_path = entry / "draft_content.json"
        if not dc_path.is_file():
            continue
        info: Dict[str, Any] = {"name": entry.name, "path": str(dc_path), "plain_json": False}
        try:
            raw = dc_path.read_bytes()
            text = raw.decode("utf-8")
            parsed = json.loads(text)
            if isinstance(parsed, dict) and "tracks" in parsed and "materials" in parsed:
                info["plain_json"] = True
                info["new_version"] = parsed.get("new_version", "")
                info["tracks"] = len(parsed.get("tracks", []))
            else:
                info["error"] = "Valid JSON but unexpected CapCut schema"
        except Exception as exc:
            info["error"] = str(exc)
        results.append(info)
    return results


def ensure_test_assets(assets_dir: Path) -> Tuple[Path, Path, Path]:
    """Create 2 tiny MP4 test clips and 1 WAV test audio using ffmpeg."""
    assets_dir.mkdir(parents=True, exist_ok=True)
    clip1 = assets_dir / "test_clip1.mp4"
    clip2 = assets_dir / "test_clip2.mp4"
    audio1 = assets_dir / "test_audio.wav"

    cmds = [
        (
            clip1,
            [
                "ffmpeg", "-y", "-f", "lavfi",
                "-i", "testsrc=duration=4:size=1280x720:rate=30",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                str(clip1),
            ],
        ),
        (
            clip2,
            [
                "ffmpeg", "-y", "-f", "lavfi",
                "-i", "testsrc2=duration=6:size=1280x720:rate=30",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                str(clip2),
            ],
        ),
        (
            audio1,
            [
                "ffmpeg", "-y", "-f", "lavfi",
                "-i", "sine=frequency=440:duration=5",
                "-af", "volume=0.25",
                str(audio1),
            ],
        ),
    ]

    for target, cmd in cmds:
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0 or not target.is_file():
            raise RuntimeError(f"FFmpeg failed creating {target.name}: {proc.stderr[-500:]}")

    return clip1, clip2, audio1


def create_tahap0_test_draft(
    drafts_dir: Path,
    clip1: Path,
    clip2: Path,
    audio1: Path,
) -> Tuple[str, Path]:
    """Create the Tahap 0 verification draft using pycapcut."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    draft_name = f"Tahap0_Test_{timestamp}"

    draft_folder = DraftFolder(str(drafts_dir))
    script = draft_folder.create_draft(draft_name, 1920, 1080, fps=30, allow_replace=False)

    script.add_track(TrackType.video, "video_main")
    script.add_track(TrackType.audio, "audio_main")
    script.add_track(TrackType.text, "text_main")

    # Clip 1: 4s at normal speed (1.0x), with transition on cut to Clip 2
    seg1 = VideoSegment(str(clip1), trange("0s", "4s"), speed=1.0, volume=0.0)
    seg1.add_transition(TransitionType.White_Flash, duration="0.5s")
    script.add_segment(seg1, "video_main")

    # Clip 2: 6s source played at 2.0x speed -> 3s on timeline (4s..7s)
    seg2 = VideoSegment(
        str(clip2),
        trange("4s", "3s"),
        source_timerange=trange("0s", "6s"),
        speed=2.0,
        volume=0.0,
    )
    script.add_segment(seg2, "video_main")

    # 1 Audio clip (0s..5s)
    audio_seg = AudioSegment(str(audio1), trange("0s", "5s"), volume=0.8)
    script.add_segment(audio_seg, "audio_main")

    # 1 Text overlay (0s..7s)
    text_seg = TextSegment(
        "Tahap 0 Test: Transition + 2x Speed",
        trange("0s", "7s"),
        style=TextStyle(size=8.0, color=(1.0, 1.0, 0.2), align=1),
        clip_settings=ClipSettings(transform_y=-0.7),
    )
    script.add_segment(text_seg, "text_main")

    script.save()

    # Populate draft_meta_info.json metadata cleanly
    draft_path = drafts_dir / draft_name
    meta_path = draft_path / "draft_meta_info.json"
    if meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        now_us = int(time.time() * 1_000_000)
        meta["draft_id"] = str(uuid.uuid4()).upper()
        meta["draft_name"] = draft_name
        meta["draft_fold_path"] = draft_path.as_posix()
        meta["draft_root_path"] = drafts_dir.as_posix()
        meta["tm_draft_create"] = now_us
        meta["tm_draft_modified"] = now_us
        meta["tm_duration"] = script.duration
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    return draft_name, draft_path


def verify_generated_draft(draft_path: Path) -> Dict[str, Any]:
    """Read back the generated draft_content.json to verify schema, transition, and 2x speed."""
    dc_path = draft_path / "draft_content.json"
    data = json.loads(dc_path.read_text(encoding="utf-8"))

    speeds = [s.get("speed") for s in data.get("materials", {}).get("speeds", [])]
    transitions = [t.get("name") for t in data.get("materials", {}).get("transitions", [])]
    texts = len(data.get("materials", {}).get("texts", []))
    audios = len(data.get("materials", {}).get("audios", []))
    videos = len(data.get("materials", {}).get("videos", []))

    return {
        "duration_s": data.get("duration", 0) / 1_000_000,
        "videos": videos,
        "audios": audios,
        "texts": texts,
        "transitions": transitions,
        "speeds": speeds,
        "has_2x_speed": any(abs(float(s) - 2.0) < 1e-6 for s in speeds if s is not None),
    }


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    print("=== TAHAP 0: CAPCUT ENVIRONMENT & DRAFT CHECK ===")

    # 1. Detect CapCut version & drafts folder
    version, ver_src = detect_capcut_version()
    print(f"CapCut Version : {version or 'NOT FOUND'} (source: {ver_src})")

    drafts_dir, dir_src = detect_capcut_drafts_dir()
    print(f"Drafts Folder  : {drafts_dir or 'NOT FOUND'} (source: {dir_src})")

    if not version or not drafts_dir:
        print("FAIL: Could not detect CapCut installation or drafts folder.")
        return 1

    # 2. Check FFmpeg / FFprobe
    ffmpeg_path = shutil.which("ffmpeg")
    ffprobe_path = shutil.which("ffprobe")
    print(f"FFmpeg         : {ffmpeg_path or 'NOT FOUND'}")
    print(f"FFprobe        : {ffprobe_path or 'NOT FOUND'}")
    if not ffmpeg_path or not ffprobe_path:
        print("FAIL: ffmpeg and ffprobe must be installed and on PATH.")
        return 1

    # 3. Verify existing drafts are plain JSON (not encrypted)
    existing = check_existing_drafts_plain_json(drafts_dir)
    print(f"\nExisting drafts inspected: {len(existing)}")
    all_plain = True
    for item in existing:
        status = "PLAIN JSON OK" if item["plain_json"] else f"FAIL ({item.get('error')})"
        ver = item.get("new_version", "?")
        print(f"  - {item['name']} [new_version={ver}]: {status}")
        if not item["plain_json"]:
            all_plain = False

    if existing and not all_plain:
        print("\nFAIL: One or more drafts are encrypted or unreadable as plain JSON.")
        return 1

    # 4. Generate test assets & create test draft
    project_root = Path(__file__).resolve().parent
    assets_dir = project_root / "tahap0_assets"
    print(f"\nGenerating test media in: {assets_dir}")
    clip1, clip2, audio1 = ensure_test_assets(assets_dir)

    print("Creating Tahap 0 test draft via pycapcut...")
    draft_name, draft_path = create_tahap0_test_draft(drafts_dir, clip1, clip2, audio1)
    summary = verify_generated_draft(draft_path)

    print("\n=== TEST DRAFT CREATED ===")
    print(f"Draft Name   : {draft_name}")
    print(f"Draft Path   : {draft_path}")
    print(f"Summary      : {json.dumps(summary, ensure_ascii=False)}")
    print("\nNEXT ACTION (USER VERIFICATION):")
    print(f"1. Buka aplikasi CapCut Desktop (tutup & buka ulang jika sudah terbuka).")
    print(f"2. Buka draft '{draft_name}'.")
    print("3. Konfirmasikan bahwa: (a) draft terbaca, (b) transisi White Flash muncul di antara 2 klip, dan (c) klip ke-2 berjalan pada kecepatan 2x (durasi 3 detik dari sumber 6 detik).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
