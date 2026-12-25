"""Moment Discovery checks against serialized outputs from the real media pipeline."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.discovery import discover_from_timeline
from app.media_intel.pipeline import MediaIntelligencePipeline
from app.media_intel.schema import MediaTimelineV1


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
