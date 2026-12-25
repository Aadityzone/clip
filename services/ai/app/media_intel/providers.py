"""Swappable provider interfaces for optional ML media intelligence stages.

When a provider is not configured, the pipeline records status="unavailable"
and emits empty lists — never fabricating transcripts, speakers, or visuals.
"""

from pathlib import Path
from typing import Protocol

from app.media_intel.schema import (
    AudioEvent,
    SampledFrameSpec,
    SpeakerTurn,
    TranscriptSegment,
    VisualObservation,
)


class ASRProvider(Protocol):
    name: str
    model: str | None

    def transcribe(
        self,
        wav_path: Path,
        *,
        audio_start_pts_ms: int,
    ) -> list[TranscriptSegment]: ...


class DiarizationProvider(Protocol):
    name: str
    model: str | None

    def diarize(
        self,
        wav_path: Path,
        *,
        audio_start_pts_ms: int,
    ) -> list[SpeakerTurn]: ...


class AudioEventProvider(Protocol):
    name: str
    model: str | None

    def detect(
        self,
        wav_path: Path,
        *,
        audio_start_pts_ms: int,
    ) -> list[AudioEvent]: ...


class VisualUnderstandingProvider(Protocol):
    name: str
    model: str | None

    def describe_frames(
        self,
        media_path: Path,
        frames: list[SampledFrameSpec],
    ) -> list[VisualObservation]: ...
