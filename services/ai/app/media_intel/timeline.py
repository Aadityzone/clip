"""Timeline synchronization and reliability diagnostics."""

from datetime import UTC, datetime

from app.media_intel.schema import (
    AudioEnergyWindow,
    AudioEvent,
    AudioSummary,
    MediaMetadata,
    MediaTimelineV1,
    ReliabilityReport,
    SampledFrameSpec,
    SceneBoundary,
    SpeakerTurn,
    StageProvenance,
    TranscriptSegment,
    VisualObservation,
)

AV_SKEW_WARNING_MS = 40


def build_synchronized_timeline(
    *,
    project_id: str,
    source_id: str,
    creator_id: str | None,
    metadata: MediaMetadata,
    transcript: list[TranscriptSegment],
    speakers: list[SpeakerTurn],
    audio_summary: AudioSummary | None,
    audio_energy: list[AudioEnergyWindow],
    audio_events: list[AudioEvent],
    scene_boundaries: list[SceneBoundary],
    sampled_frames: list[SampledFrameSpec],
    visual_observations: list[VisualObservation],
    stages: dict[str, StageProvenance],
) -> MediaTimelineV1:
    """Assemble and validate a synchronized MediaTimelineV1 with explicit reliability warnings."""
    av_skew_ms = 0
    warnings: list[str] = []

    if metadata.video is not None and metadata.audio is not None:
        av_skew_ms = metadata.video.start_time_ms - metadata.audio.start_time_ms
        if abs(av_skew_ms) > AV_SKEW_WARNING_MS:
            warnings.append(f"av_start_offset_skew:{av_skew_ms}ms")

    is_vfr = bool(metadata.video.is_vfr) if metadata.video is not None else False
    if is_vfr:
        warnings.append("vfr_detected")

    has_missing_audio = not metadata.has_audio
    if has_missing_audio:
        warnings.append("missing_audio_stream")

    has_missing_transcript = len(transcript) == 0
    if stages.get("asr") and stages["asr"].status != "completed":
        warnings.append(f"asr_{stages['asr'].status}")

    has_missing_diarization = len(speakers) == 0
    if stages.get("diarization") and stages["diarization"].status != "completed":
        warnings.append(f"diarization_{stages['diarization'].status}")

    has_missing_visual = len(visual_observations) == 0
    if stages.get("visual") and stages["visual"].status != "completed":
        warnings.append(f"visual_{stages['visual'].status}")

    reliability = ReliabilityReport(
        av_start_skew_ms=av_skew_ms,
        is_vfr=is_vfr,
        has_missing_audio=has_missing_audio,
        has_missing_transcript=has_missing_transcript,
        has_missing_diarization=has_missing_diarization,
        has_missing_visual_observations=has_missing_visual,
        warnings=warnings,
    )

    return MediaTimelineV1(
        project_id=project_id,
        source_id=source_id,
        creator_id=creator_id,
        created_at_iso=datetime.now(UTC).isoformat(),
        metadata=metadata,
        transcript=sorted(transcript, key=lambda s: s.start_ms),
        speakers=sorted(speakers, key=lambda t: t.start_ms),
        audio_summary=audio_summary,
        audio_energy=audio_energy,
        audio_events=sorted(audio_events, key=lambda e: (e.start_ms, e.kind)),
        scene_boundaries=sorted(scene_boundaries, key=lambda s: s.start_ms),
        sampled_frames=sampled_frames,
        visual_observations=sorted(visual_observations, key=lambda v: v.pts_ms),
        reliability=reliability,
        stages=stages,
    )
