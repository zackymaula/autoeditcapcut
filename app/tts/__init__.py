"""Modular TTS provider package."""

from app.tts.base import TTSError, TTSProvider, TTSResult
from app.tts.edge_provider import EdgeTTSProvider

__all__ = ["TTSProvider", "TTSResult", "TTSError", "EdgeTTSProvider"]
