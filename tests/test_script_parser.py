"""Unit tests for script encoding reader, paragraph parser, and subtitle splitter."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.script_parser import (
    count_words,
    parse_paragraphs,
    read_text_with_fallback,
    split_subtitle_cues,
)


def test_parse_paragraphs_with_blank_lines() -> None:
    text = "First line\ncontinued here.\n\nSecond paragraph.\r\n\r\nThird line one\r\nThird line two."
    result = parse_paragraphs(text)
    assert result == [
        "First line continued here.",
        "Second paragraph.",
        "Third line one Third line two.",
    ]


def test_parse_paragraphs_without_blank_lines() -> None:
    text = "Line one.\nLine two.\nLine three."
    result = parse_paragraphs(text)
    assert result == ["Line one.", "Line two.", "Line three."]


def test_parse_paragraphs_empty_or_whitespace() -> None:
    assert parse_paragraphs("") == []
    assert parse_paragraphs("   \n\n  \t ") == []


def test_read_text_with_fallback_encodings(tmp_path: Path) -> None:
    utf8_file = tmp_path / "utf8.txt"
    utf8_file.write_text("Hello world!", encoding="utf-8")
    assert read_text_with_fallback(utf8_file) == "Hello world!"

    cp1252_file = tmp_path / "cp1252.txt"
    cp1252_file.write_bytes("Smart quote \u201chello\u201d".encode("cp1252"))
    assert "hello" in read_text_with_fallback(cp1252_file)

    utf16_file = tmp_path / "utf16.txt"
    utf16_file.write_bytes("UTF16 test".encode("utf-16"))
    assert read_text_with_fallback(utf16_file) == "UTF16 test"


def test_read_text_rejects_binary_file(tmp_path: Path) -> None:
    bad = tmp_path / "bad.txt"
    bad.write_bytes(b"\x00\x01\x02\x03\x00\xff")
    with pytest.raises(ValueError):
        read_text_with_fallback(bad)


def test_split_subtitle_cues_max_two_lines_and_proportional() -> None:
    paragraph = (
        "Short sentence. "
        "This is a much longer sentence with many words designed to exceed eighty characters "
        "so that it must be split cleanly into multiple two-line displays."
    )
    cues = split_subtitle_cues(paragraph, total_duration=10.0, max_chars_per_line=38)
    assert len(cues) >= 2
    for cue in cues:
        lines = cue.text.splitlines()
        assert 1 <= len(lines) <= 2
        assert cue.duration > 0

    total = sum(c.duration for c in cues)
    assert total == pytest.approx(10.0, rel=1e-4)
    # First short sentence should take less duration than remaining longer text
    assert cues[0].duration < sum(c.duration for c in cues[1:])


def test_count_words() -> None:
    assert count_words("One two  three\nfour") == 4
