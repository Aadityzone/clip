"""Versioned structured contract for Clip Finder Media Intelligence output.

Schema: media_timeline.v1
All timestamps use integer milliseconds. Normalized start_ms/end_ms are relative
to reference_start_ms; source_pts_ms preserves the original container clock.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION: Literal["media_timeline.v1"] = "media_timeline.v1"

StageStatus = Literal["completed", "unavailable", "skipped", "failed"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VideoStreamInfo(StrictModel):
    codec: str | None = None
    width: int | None = Field(default=None, ge=0)
    height: int | None = Field(default=None, ge=0)
    nominal_fps: float | None = Field(default=None, ge=0.0)
    avg_fps: float | None = Field(default=None, ge=0.0)
    is_vfr: bool = False
    start_time_ms: int = 0
    duration_ms: int | None = Field(default=None, ge=0)
    pix_fmt: str | None = None
    rotation_deg: int = 0
    frame_count: int | None = Field(default=None, ge=0)


class AudioStreamInfo(StrictModel):
    codec: str | None = None
    sample_rate_hz: int | None = Field(default=None, ge=0)
    channels: int | None = Field(default=None, ge=0)
    channel_layout: str | None = None
    bit_rate_bps: int | None = Field(default=None, ge=0)
    start_time_ms: int = 0
    duration_ms: int | None = Field(default=None, ge=0)


class MediaMetadata(StrictModel):
    filename: str
    size_bytes: int = Field(..., ge=0)
    format_name: str | None = None
    duration_ms: int = Field(..., ge=0)
    reference_start_ms: int = 0
    has_video: bool
    has_audio: bool
    video: VideoStreamInfo | None = None
    audio: AudioStreamInfo | None = None


class StageProvenance(StrictModel):
    stage: str
    status: StageStatus
    provider: str
    model: str | None = None
    version: str | None = None
    duration_ms: int = Field(default=0, ge=0)
    warning: str | None = None
    error: str | None = None
    estimated_cost_usd: float | None = Field(default=None, ge=0.0)


class WordTimestamp(StrictModel):
    word: str
    start_ms: int = Field(..., ge=0)
    end_ms: int = Field(..., ge=0)
    source_pts_ms: int
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    speaker_id: str | None = None


class TranscriptSegment(StrictModel):
    segment_id: str
    start_ms: int = Field(..., ge=0)
    end_ms: int = Field(..., ge=0)
    source_pts_ms: int
    text: str
    language: str | None = None
    speaker_id: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    words: list[WordTimestamp] = Field(default_factory=list)


class SpeakerTurn(StrictModel):
    speaker_id: str
    start_ms: int = Field(..., ge=0)
    end_ms: int = Field(..., ge=0)
    source_pts_ms: int
    overlap: bool = False
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class AudioEnergyWindow(StrictModel):
    start_ms: int = Field(..., ge=0)
    end_ms: int = Field(..., ge=0)
    source_pts_ms: int
    rms_dbfs: float
    peak_dbfs: float


class AudioEvent(StrictModel):
    event_id: str
    kind: Literal[
        "speech_activity",
        "silence",
        "loudness_spike",
        "laughter",
        "cheering",
        "applause",
        "shouting",
        "music",
        "other",
    ]
    start_ms: int = Field(..., ge=0)
    end_ms: int = Field(..., ge=0)
    source_pts_ms: int
    confidence: float = Field(..., ge=0.0, le=1.0)
    intensity_dbfs: float | None = None
    provider: str
    signal_basis: Literal["energy_rms", "neural_vad", "ml_classifier", "unspecified"] = (
        "unspecified"
    )


class AudioSummary(StrictModel):
    sample_rate_hz: int | None = None
    window_ms: int = Field(..., gt=0)
    mean_dbfs: float | None = None
    noise_floor_dbfs: float | None = None
    max_peak_dbfs: float | None = None
    silence_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    active_ratio: float | None = Field(default=None, ge=0.0, le=1.0)


class SceneBoundary(StrictModel):
    scene_index: int = Field(..., ge=0)
    start_ms: int = Field(..., ge=0)
    end_ms: int = Field(..., ge=0)
    source_pts_ms: int
    transition_score: float = Field(..., ge=0.0, le=1.0)
    detector: str


class SampledFrameSpec(StrictModel):
    sample_index: int = Field(..., ge=0)
    pts_ms: int = Field(..., ge=0)
    source_pts_ms: int
    reason: Literal["scene_boundary", "audio_spike", "uniform_fallback"]
    scene_index: int | None = None


class VisualObservation(StrictModel):
    pts_ms: int = Field(..., ge=0)
    source_pts_ms: int
    summary: str
    tags: list[str] = Field(default_factory=list)
    on_screen_text: list[str] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    provider: str


class ReliabilityReport(StrictModel):
    av_start_skew_ms: int = 0
    is_vfr: bool = False
    has_missing_audio: bool = False
    has_missing_transcript: bool = False
    has_missing_diarization: bool = False
    has_missing_visual_observations: bool = False
    warnings: list[str] = Field(default_factory=list)


class MediaTimelineV1(StrictModel):
    schema_version: Literal["media_timeline.v1"] = SCHEMA_VERSION
    project_id: str = Field(..., min_length=1)
    source_id: str = Field(..., min_length=1)
    creator_id: str | None = None
    created_at_iso: str
    metadata: MediaMetadata
    transcript: list[TranscriptSegment] = Field(default_factory=list)
    speakers: list[SpeakerTurn] = Field(default_factory=list)
    audio_summary: AudioSummary | None = None
    audio_energy: list[AudioEnergyWindow] = Field(default_factory=list)
    audio_events: list[AudioEvent] = Field(default_factory=list)
    scene_boundaries: list[SceneBoundary] = Field(default_factory=list)
    sampled_frames: list[SampledFrameSpec] = Field(default_factory=list)
    visual_observations: list[VisualObservation] = Field(default_factory=list)
    reliability: ReliabilityReport
    stages: dict[str, StageProvenance] = Field(default_factory=dict)
