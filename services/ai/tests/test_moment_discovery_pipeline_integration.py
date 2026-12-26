"""Moment Discovery checks against serialized outputs from the real media pipeline."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.discovery import discover_from_timeline
from app.discovery.generator import DURATION_ROUNDING_TOLERANCE_MS
from app.media_intel.pipeline import MediaIntelligencePipeline
from app.media_intel.schema import MediaTimelineV1, ReliabilityReport


def _build_video(path: Path, *, include_audio: bool) -> Path:
    command = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=#204060:s=320x240:r=24:d=4",
    ]
    if include_audio:
        command.extend(["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=4"])
    command.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p"])
    if include_audio:
        command.extend(["-c:a", "aac", "-shortest"])
    command.append(str(path))
    subprocess.run(command, check=True, capture_output=True)
    return path


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg/FFprobe are required for a real media_timeline.v1 integration fixture",
)
def test_discovery_reads_real_pipeline_json_and_keeps_unavailable_states_explicit(
    tmp_path: Path,
) -> None:
    pipeline = MediaIntelligencePipeline()
    av_path = _build_video(tmp_path / "av.mp4", include_audio=True)
    av_timeline = pipeline.analyze_file(
        av_path,
        project_id="integration-project",
        source_id="integration-av",
    )
    serialized = av_timeline.model_dump_json()
    parsed = MediaTimelineV1.model_validate_json(serialized)
    result = discover_from_timeline(parsed, min_clip_sec=1, max_clip_sec=12)

    assert result.source_id == "integration-av"
    assert result.evidence_availability.transcript == "unavailable"
    assert result.evidence_availability.diarization == "unavailable"
    assert result.evidence_availability.visual_understanding == "unavailable"
    assert result.evidence_availability.audio_analysis == "available"
    assert result.candidates  # scene proposals survive absent transcript/model understanding

    unreliable_payload = json.loads(serialized)
    unreliable_payload["reliability"]["av_start_skew_ms"] = 450
    unreliable_payload["reliability"]["has_missing_visual_observations"] = True
    unreliable_payload["stages"]["visual"]["status"] = "failed"
    unreliable = discover_from_timeline(
        MediaTimelineV1.model_validate_json(json.dumps(unreliable_payload)),
        min_clip_sec=1,
        max_clip_sec=12,
    )
    assert unreliable.evidence_availability.timestamp_alignment == "warning"
    assert unreliable.evidence_availability.visual_understanding == "failed"
    assert "timestamp_av_start_skew_ms:450" in unreliable.timeline_warnings
    assert unreliable.candidates

    no_audio_path = _build_video(tmp_path / "video-only.mp4", include_audio=False)
    no_audio_timeline = pipeline.analyze_file(
        no_audio_path,
        project_id="integration-project",
        source_id="integration-video-only",
    )
    no_audio = discover_from_timeline(
        MediaTimelineV1.model_validate_json(no_audio_timeline.model_dump_json()),
        min_clip_sec=1,
        max_clip_sec=12,
    )
    assert no_audio.evidence_availability.audio_analysis == "unavailable"
    assert no_audio.candidates  # missing audio does not veto visual scene proposals


def _minimal_timeline(
    *,
    duration_ms: int = 4_000,
    audio_events: list[dict[str, object]] | None = None,
    transcript: list[dict[str, object]] | None = None,
    visual_observations: list[dict[str, object]] | None = None,
) -> MediaTimelineV1:
    return MediaTimelineV1(
        project_id="compat-project",
        source_id="compat-source",
        created_at_iso="2026-12-25T00:00:00+00:00",
        metadata={
            "filename": "compat.mp4",
            "size_bytes": 1024,
            "duration_ms": duration_ms,
            "has_video": True,
            "has_audio": True,
        },
        transcript=transcript or [],  # type: ignore[arg-type]
        audio_events=audio_events or [],  # type: ignore[arg-type]
        scene_boundaries=[
            {
                "scene_index": 0,
                "start_ms": 0,
                "end_ms": duration_ms,
                "source_pts_ms": 0,
                "transition_score": 1.0,
                "detector": "fixture-scene",
            }
        ],
        visual_observations=visual_observations or [],  # type: ignore[arg-type]
        reliability=ReliabilityReport(),
        stages={
            "audio_energy": {"stage": "audio_energy", "status": "completed", "provider": "rms"},
            "scenes": {"stage": "scenes", "status": "completed", "provider": "fixture-scene"},
        },
    )


@pytest.mark.parametrize("overflow_ms", [10, 100])
def test_duration_rounding_overflow_within_tolerance_is_clamped_and_warned(
    overflow_ms: int,
) -> None:
    tl = _minimal_timeline(
        duration_ms=4_000,
        audio_events=[
            {
                "event_id": "spike_tail",
                "kind": "loudness_spike",
                "start_ms": 2_000,
                "end_ms": 4_000 + overflow_ms,
                "source_pts_ms": 2_000,
                "confidence": 0.72,
                "provider": "ffmpeg_pcm_rms_v1",
                "signal_basis": "energy_rms",
            }
        ],
    )
    res = discover_from_timeline(tl, min_clip_sec=1, max_clip_sec=10)
    expected_warn = f"timestamp_clamped_rounding_overflow:audio_event:spike_tail:{overflow_ms}ms"
    assert expected_warn in res.timeline_warnings
    cand = next(
        c for c in res.candidates if "spike_tail" in {e.evidence_id for e in c.audio_evidence}
    )
    assert cand.end_sec <= 4.0
    assert expected_warn in cand.context_requirements.boundary_warnings


def test_duration_overflow_exceeding_tolerance_is_rejected() -> None:
    tl_audio = _minimal_timeline(
        duration_ms=4_000,
        audio_events=[
            {
                "event_id": "spike_invalid",
                "kind": "loudness_spike",
                "start_ms": 2_000,
                "end_ms": 4_000 + DURATION_ROUNDING_TOLERANCE_MS + 1,
                "source_pts_ms": 2_000,
                "confidence": 0.72,
                "provider": "ffmpeg_pcm_rms_v1",
                "signal_basis": "energy_rms",
            }
        ],
    )
    with pytest.raises(ValueError, match="exceeds .* tolerance"):
        discover_from_timeline(tl_audio, min_clip_sec=1, max_clip_sec=10)

    tl_transcript = _minimal_timeline(
        duration_ms=4_000,
        transcript=[
            {
                "segment_id": "seg_bad",
                "start_ms": 1_000,
                "end_ms": 6_000,
                "source_pts_ms": 1_000,
                "text": "Past end of video.",
            }
        ],
    )
    with pytest.raises(ValueError, match="transcript:seg_bad"):
        discover_from_timeline(tl_transcript, min_clip_sec=1, max_clip_sec=10)

    tl_visual = _minimal_timeline(
        duration_ms=4_000,
        visual_observations=[
            {
                "pts_ms": 5_500,
                "source_pts_ms": 5_500,
                "summary": "Out of range frame",
                "provider": "vlm",
            }
        ],
    )
    with pytest.raises(ValueError, match="visual_observation:0"):
        discover_from_timeline(tl_visual, min_clip_sec=1, max_clip_sec=10)


def test_interval_starting_at_or_after_duration_within_tolerance_is_dropped() -> None:
    tl = _minimal_timeline(
        duration_ms=4_000,
        audio_events=[
            {
                "event_id": "spike_after_end",
                "kind": "loudness_spike",
                "start_ms": 4_010,
                "end_ms": 4_080,
                "source_pts_ms": 4_010,
                "confidence": 0.72,
                "provider": "ffmpeg_pcm_rms_v1",
                "signal_basis": "energy_rms",
            }
        ],
    )
    res = discover_from_timeline(tl, min_clip_sec=1, max_clip_sec=10)
    assert "timestamp_clamped_rounding_overflow:audio_event:spike_after_end:80ms" in res.timeline_warnings
    assert all(
        "spike_after_end" not in {e.evidence_id for e in c.audio_evidence}
        for c in res.candidates
    )


def test_rms_and_ml_audio_evidence_semantics_are_preserved_and_distinguished() -> None:
    tl = _minimal_timeline(
        duration_ms=10_000,
        audio_events=[
            {
                "event_id": "rms_spike",
                "kind": "loudness_spike",
                "start_ms": 1_000,
                "end_ms": 2_000,
                "source_pts_ms": 1_000,
                "confidence": 0.72,
                "provider": "ffmpeg_pcm_rms_v1",
                "signal_basis": "energy_rms",
            },
            {
                "event_id": "unspec_spike",
                "kind": "loudness_spike",
                "start_ms": 3_000,
                "end_ms": 4_000,
                "source_pts_ms": 3_000,
                "confidence": 0.5,
                "provider": "legacy_audio",
                "signal_basis": "unspecified",
            },
            {
                "event_id": "ml_spike",
                "kind": "loudness_spike",
                "start_ms": 5_000,
                "end_ms": 6_000,
                "source_pts_ms": 5_000,
                "confidence": 0.85,
                "provider": "ast_classifier",
                "signal_basis": "ml_classifier",
            },
            {
                "event_id": "rms_laugh_unverified",
                "kind": "laughter",
                "start_ms": 6_500,
                "end_ms": 7_500,
                "source_pts_ms": 6_500,
                "confidence": 0.4,
                "provider": "heuristic",
                "signal_basis": "energy_rms",
            },
            {
                "event_id": "ml_laugh",
                "kind": "laughter",
                "start_ms": 8_000,
                "end_ms": 9_000,
                "source_pts_ms": 8_000,
                "confidence": 0.9,
                "provider": "ast_classifier",
                "signal_basis": "ml_classifier",
            },
            {
                "event_id": "vad_loudness",
                "kind": "loudness_spike",
                "start_ms": 9_200,
                "end_ms": 9_800,
                "source_pts_ms": 9_200,
                "confidence": 0.8,
                "provider": "vad_provider",
                "signal_basis": "neural_vad",
            },
        ],
    )
    res = discover_from_timeline(tl, min_clip_sec=1, max_clip_sec=12)
    by_id = {
        e.evidence_id: e
        for c in res.candidates
        for e in c.audio_evidence
    }

    assert by_id["rms_spike"].category == "audio_energy_spike"
    assert by_id["rms_spike"].signal_basis == "energy_rms"
    assert "not confirmed surprise" in (by_id["rms_spike"].details or "")

    assert by_id["unspec_spike"].category == "audio_energy_spike"
    assert by_id["unspec_spike"].signal_basis == "unspecified"

    assert by_id["ml_spike"].category == "surprise"
    assert by_id["ml_spike"].signal_basis == "ml_classifier"

    assert by_id["rms_laugh_unverified"].category == "audio_energy_spike"
    assert by_id["rms_laugh_unverified"].signal_basis == "energy_rms"

    assert by_id["ml_laugh"].category == "humor"
    assert by_id["ml_laugh"].signal_basis == "ml_classifier"

    assert by_id["vad_loudness"].category == "audio_energy_spike"
    assert by_id["vad_loudness"].signal_basis == "neural_vad"
    assert "not confirmed surprise" in (by_id["vad_loudness"].details or "")
