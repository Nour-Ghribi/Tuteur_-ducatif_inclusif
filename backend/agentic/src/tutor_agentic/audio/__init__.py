"""Audio generation module for the agentic tutor layer."""

from .extractor import extract_text_for_tts
from .tts import (
    SpeechServiceTTS,
    TTSAdapter,
    TTSResult,
    WordTimestamp,
    make_tts_from_settings,
)

__all__ = [
    "SpeechServiceTTS",
    "TTSAdapter",
    "TTSResult",
    "WordTimestamp",
    "extract_text_for_tts",
    "make_tts_from_settings",
]
