"""Unit tests for script <-> footage matching and validation."""

from __future__ import annotations

from pathlib import Path

from app.matcher import match_script_with_footage


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"dummy")
    return path


def test_match_success_mixed_numbering_and_extensions(tmp_path: Path) -> None:
    script = _touch(tmp_path / "scripts" / "demo.txt")
    script.write_text("Para 1.\n\nPara 2.\n\nPara 3.", encoding="utf-8")

    footage_dir = tmp_path / "footage"
    _touch(footage_dir / "demo" / "01.mp4")
    _touch(footage_dir / "demo" / "2.mov")
    _touch(footage_dir / "demo" / "003.mkv")
    _touch(footage_dir / "demo" / "notes.txt")  # non-video ignored

    res = match_script_with_footage(script, footage_dir)
    assert res.is_valid is True
    assert res.error_message is None
    assert [p.name for p in res.footage_paths] == ["01.mp4", "2.mov", "003.mkv"]


def test_match_missing_and_extra_numbers(tmp_path: Path) -> None:
    script = _touch(tmp_path / "scripts" / "story.txt")
    script.write_text("One\nTwo\nThree", encoding="utf-8")

    footage_dir = tmp_path / "footage"
    _touch(footage_dir / "story" / "01.mp4")
    _touch(footage_dir / "story" / "04.mp4")

    res = match_script_with_footage(script, footage_dir)
    assert res.is_valid is False
    assert res.error_message is not None
    assert "[2, 3]" in res.error_message
    assert "[4]" in res.error_message


def test_match_duplicate_number_rejected(tmp_path: Path) -> None:
    script = _touch(tmp_path / "scripts" / "dup.txt")
    script.write_text("One\nTwo", encoding="utf-8")

    footage_dir = tmp_path / "footage"
    _touch(footage_dir / "dup" / "01.mp4")
    _touch(footage_dir / "dup" / "1.mov")
    _touch(footage_dir / "dup" / "02.mp4")

    res = match_script_with_footage(script, footage_dir)
    assert res.is_valid is False
    assert res.error_message is not None
    assert "ganda" in res.error_message.lower()


def test_match_missing_subfolder(tmp_path: Path) -> None:
    script = _touch(tmp_path / "scripts" / "missing_dir.txt")
    script.write_text("Hello", encoding="utf-8")

    res = match_script_with_footage(script, tmp_path / "footage")
    assert res.is_valid is False
    assert "tidak ditemukan" in (res.error_message or "").lower()
