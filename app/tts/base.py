"""Abstract interface for modular TTS providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


class TTSError(RuntimeError):
    """Raised when TTS synthesis fails (e.g., offline, invalid voice, corrupted output)."""


@dataclass(frozen=True)
class TTSResult:
    """Synthesized (or cached) voiceover file metadata."""

    audio_path: Path
    duration: float
    from_cache: bool


class TTSProvider(ABC):
    """Simple modular interface for external TTS engines."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique provider identifier used in cache keys."""

    @property
    @abstractmethod
    def voices(self) -> Sequence[str]:
        """Supported voice identifiers."""

    @abstractmethod
    def synthesize(self, text: str, voice: str, rate: float = 1.0) -> TTSResult:
        """Generate (or retrieve from cache) speech audio for a single paragraph."""
