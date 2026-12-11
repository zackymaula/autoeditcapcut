"""Edge-TTS provider with paragraph-level disk caching."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from typing import Sequence

import aiohttp
import edge_tts

from app.config import TTS_VOICES
from app.media import MediaToolError, probe_audio_duration
from app.tts.base import TTSError, TTSProvider, TTSResult


def format_edge_rate(rate: float) -> str:
    """Convert numeric speed multiplier (e.g. 1.0, 1.25, 0.9) to Edge-TTS rate string."""
    pct = int(round((rate - 1.0) * 100))
    return f"{pct:+d}%"


class EdgeTTSProvider(TTSProvider):
    """External TTS provider powered by Microsoft Edge-TTS."""

    def __init__(self, cache_dir: Path, timeout_seconds: float = 30.0) -> None:
        self._cache_dir = cache_dir
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._timeout_seconds = timeout_seconds

    @property
    def name(self) -> str:
        return "edge-tts"

    @property
    def voices(self) -> Sequence[str]:
        return TTS_VOICES

    def _cache_path(self, text: str, voice: str, rate: float) -> Path:
        normalized = " ".join(text.split())
        digest = hashlib.sha256(
            f"{self.name}|{voice}|{rate:.4f}|{normalized}".encode("utf-8")
        ).hexdigest()[:24]
        return self._cache_dir / f"tts_{digest}.mp3"

    async def _save_async(self, text: str, voice: str, rate_str: str, tmp_path: Path) -> None:
        communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate_str)
        await asyncio.wait_for(communicate.save(str(tmp_path)), timeout=self._timeout_seconds)

    def synthesize(self, text: str, voice: str, rate: float = 1.0) -> TTSResult:
        cleaned = " ".join(text.split())
        if not cleaned:
            raise TTSError("Teks paragraf kosong, tidak dapat membuat voiceover.")

        cache_file = self._cache_path(cleaned, voice, rate)
        if cache_file.is_file() and cache_file.stat().st_size > 0:
            try:
                dur = probe_audio_duration(cache_file)
                return TTSResult(audio_path=cache_file, duration=dur, from_cache=True)
            except MediaToolError:
                # Re-synthesize if cached file was corrupted
                cache_file.unlink(missing_ok=True)

        tmp_file = cache_file.with_suffix(".tmp.mp3")
        rate_str = format_edge_rate(rate)
        try:
            asyncio.run(self._save_async(cleaned, voice, rate_str, tmp_file))
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
            tmp_file.unlink(missing_ok=True)
            raise TTSError(
                f"Gagal membuat TTS (periksa koneksi internet Anda): {exc}"
            ) from exc
        except Exception as exc:
            tmp_file.unlink(missing_ok=True)
            raise TTSError(f"Error Edge-TTS ({voice}): {exc}") from exc

        if not tmp_file.is_file() or tmp_file.stat().st_size == 0:
            tmp_file.unlink(missing_ok=True)
            raise TTSError("Edge-TTS tidak menghasilkan file audio.")

        tmp_file.replace(cache_file)
        try:
            dur = probe_audio_duration(cache_file)
        except MediaToolError as exc:
            cache_file.unlink(missing_ok=True)
            raise TTSError(f"Output TTS rusak atau tidak terbaca ffprobe: {exc}") from exc

        return TTSResult(audio_path=cache_file, duration=dur, from_cache=False)
