"""Real FFprobe/FFmpeg integration tests for Media Intelligence (Agent 1)."""

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.media_intel.metadata import detect_vfr
from app.media_intel.pipeline import AnalysisConfig, MediaIntelligencePipeline
from app.media_intel.schema import SCHEMA_VERSION, MediaTimelineV1


def _has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _build_fixture_video(target: Path) -> Path:
    """Create a real 6-second MP4 with 3 hard scene cuts and silence/tone segments.

    Visual timeline:
      0s-2s: solid dark slate
      2s-4s: solid bright orange (hard scene cut at ~2.0s)
      4s-6s: solid white (hard scene cut at ~4.0s)

    Audio timeline:
      0s-2s: silence
      2s-4s: 440Hz tone at 0.35 amplitude (active + loudness spike)
      4s-6s: silence
    """
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=#111111:s=320x240:r=24:d=2",
        "-f",
        "lavfi",
        "-i",
        "color=c=#e85d2a:s=320x240:r=24:d=2",
        "-f",
        "lavfi",
        "-i",
        "color=c=#ffffff:s=320x240:r=24:d=2",
        "-f",
        "lavfi",
        "-i",
        "aevalsrc=0:s=16000:d=2",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=16000:duration=2",
        "-f",
        "lavfi",
        "-i",
        "aevalsrc=0:s=16000:d=2",
        "-filter_complex",
        "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v];[3:a][4:a][5:a]concat=n=3:v=0:a=1[a]",
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(target),
    ]
    subprocess.run(cmd, check=True)
    return target


def _build_silent_video_no_audio(target: Path) -> Path:
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=#222222:s=320x240:r=24:d=2",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(target),
    ]
    subprocess.run(cmd, check=True)
    return target


def test_vfr_detection_logic() -> None:
    assert detect_vfr(30.0, 30.0) is False
    assert detect_vfr(30.0, 29.97) is False
    assert detect_vfr(30.0, 24.5) is True
    assert detect_vfr(None, 30.0) is False


@pytest.mark.skipif(not _has_ffmpeg(), reason="FFmpeg/FFprobe required")
def test_pipeline_analyzes_real_video_with_cuts_and_audio_events(tmp_path: Path) -> None:
    video = _build_fixture_video(tmp_path / "fixture.mp4")
    pipeline = MediaIntelligencePipeline()
    result = pipeline.analyze_file(
        video,
        project_id="proj-test",
        source_id="src-test",
        creator_id="creator-1",
        config=AnalysisConfig(scene_threshold=0.30, max_visual_samples=12, energy_window_ms=250),
    )

    assert isinstance(result, MediaTimelineV1)
    assert result.schema_version == SCHEMA_VERSION
    assert result.metadata.has_video is True
    assert result.metadata.has_audio is True
    assert 5500 <= result.metadata.duration_ms <= 6500
    assert result.metadata.video is not None
    assert result.metadata.video.width == 320
    assert result.metadata.video.height == 240

    # Real scene cuts should be detected near 2000ms and 4000ms
    assert len(result.scene_boundaries) >= 3
    cut_times = [s.start_ms for s in result.scene_boundaries]
    assert any(1700 <= t <= 2300 for t in cut_times)
    assert any(3700 <= t <= 4300 for t in cut_times)

    # Real audio energy should show both silence and active speech/tone segments
    assert result.audio_summary is not None
    assert result.audio_summary.silence_ratio is not None
    assert result.audio_summary.silence_ratio > 0.3
    event_kinds = {e.kind for e in result.audio_events}
    assert "silence" in event_kinds
    assert "speech_activity" in event_kinds

    # Optional ML providers MUST honestly report unavailable with zero fabricated records
    assert result.stages["asr"].status == "unavailable"
    assert result.stages["diarization"].status == "unavailable"
    assert result.stages["visual"].status == "unavailable"
    assert result.transcript == []
    assert result.speakers == []
    assert result.visual_observations == []
    assert "asr_unavailable" in result.reliability.warnings
    assert len(result.sampled_frames) > 0


@pytest.mark.skipif(not _has_ffmpeg(), reason="FFmpeg/FFprobe required")
def test_pipeline_handles_video_without_audio_stream(tmp_path: Path) -> None:
    video = _build_silent_video_no_audio(tmp_path / "no_audio.mp4")
    pipeline = MediaIntelligencePipeline()
    result = pipeline.analyze_file(video, project_id="p1", source_id="s-no-audio")

    assert result.metadata.has_video is True
    assert result.metadata.has_audio is False
    assert result.stages["audio_energy"].status == "skipped"
    assert result.stages["asr"].status == "skipped"
    assert "missing_audio_stream" in result.reliability.warnings
    assert result.audio_events == []


def test_media_intel_api_endpoints() -> None:
    client = TestClient(app)
    caps = client.get("/api/v1/media-intel/capabilities")
    assert caps.status_code == 200
    assert caps.json()["schema_version"] == SCHEMA_VERSION

    schema_res = client.get("/api/v1/media-intel/schema")
    assert schema_res.status_code == 200
    assert "properties" in schema_res.json()

    missing = client.post(
        "/api/v1/media-intel/analyze",
        json={
            "project_id": "p1",
            "source_id": "s1",
            "media_path": "D:/definitely-does-not-exist.mp4",
        },
    )
    # Fail-closed when MEDIA_STAGING_DIR is not configured
    assert missing.status_code == 503


@pytest.mark.skipif(not _has_ffmpeg(), reason="FFmpeg/FFprobe required")
def test_scene_timestamps_zero_offset_mp4(tmp_path: Path) -> None:
    video = _build_fixture_video(tmp_path / "zero_offset.mp4")
    result = MediaIntelligencePipeline().analyze_file(
        video,
        project_id="p-reg",
        source_id="zero-mp4",
        config=AnalysisConfig(scene_threshold=0.30, max_visual_samples=8),
    )
    assert result.metadata.reference_start_ms == 0
    assert [s.scene_index for s in result.scene_boundaries] == [0, 1, 2]
    assert result.scene_boundaries[0].start_ms == 0
    assert result.scene_boundaries[0].source_pts_ms == 0
    assert 1800 <= result.scene_boundaries[1].start_ms <= 2200
    assert result.scene_boundaries[1].source_pts_ms == result.scene_boundaries[1].start_ms
    assert 3800 <= result.scene_boundaries[2].start_ms <= 4200
    assert result.scene_boundaries[-1].end_ms == result.metadata.duration_ms


@pytest.mark.skipif(not _has_ffmpeg(), reason="FFmpeg/FFprobe required")
def test_scene_timestamps_nonzero_offset_mpegts(tmp_path: Path) -> None:
    base = _build_fixture_video(tmp_path / "base_for_ts.mp4")
    ts_path = tmp_path / "offset.ts"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(base),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-output_ts_offset",
            "10.5",
            str(ts_path),
        ],
        check=True,
    )
    result = MediaIntelligencePipeline().analyze_file(
        ts_path,
        project_id="p-reg",
        source_id="offset-ts",
        config=AnalysisConfig(scene_threshold=0.30, max_visual_samples=8),
    )
    assert result.metadata.reference_start_ms > 10_000
    assert result.metadata.video is not None
    scenes = result.scene_boundaries
    assert len(scenes) == 3
    assert [s.scene_index for s in scenes] == [0, 1, 2]
    # Strictly ordered and within [0, duration_ms]
    assert all(0 <= s.start_ms <= s.end_ms <= result.metadata.duration_ms for s in scenes)
    assert all(scenes[i].start_ms < scenes[i + 1].start_ms for i in range(len(scenes) - 1))
    # True container source_pts_ms matches normalized start_ms + reference_start_ms
    for s in scenes:
        assert abs(s.source_pts_ms - (s.start_ms + result.metadata.reference_start_ms)) <= 2
    assert 1800 <= scenes[1].start_ms <= 2300
    assert 3800 <= scenes[2].start_ms <= 4300


@pytest.mark.skipif(not _has_ffmpeg(), reason="FFmpeg/FFprobe required")
def test_scene_timestamps_vfr_mp4(tmp_path: Path) -> None:
    vfr = tmp_path / "vfr_scenes.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=#111111:s=320x240:r=15:d=2",
            "-f",
            "lavfi",
            "-i",
            "color=c=#e85d2a:s=320x240:r=30:d=2",
            "-f",
            "lavfi",
            "-i",
            "aevalsrc=0:s=16000:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=16000:duration=2",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0[v];[2:a][3:a]concat=n=2:v=0:a=1[a]",
            "-map",
            "[v]",
            "-map",
            "[a]",
            "-fps_mode",
            "vfr",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(vfr),
        ],
        check=True,
    )
    result = MediaIntelligencePipeline().analyze_file(
        vfr,
        project_id="p-reg",
        source_id="vfr-mp4",
        config=AnalysisConfig(scene_threshold=0.30, max_visual_samples=8),
    )
    assert result.metadata.video is not None
    assert result.metadata.video.is_vfr is True
    assert "vfr_detected" in result.reliability.warnings
    assert len(result.scene_boundaries) == 2
    assert 1800 <= result.scene_boundaries[1].start_ms <= 2200
    assert result.scene_boundaries[-1].end_ms == result.metadata.duration_ms


@pytest.mark.skipif(not _has_ffmpeg(), reason="FFmpeg/FFprobe required")
def test_scene_timestamps_near_media_boundaries_are_clamped_and_filtered(
    tmp_path: Path,
) -> None:
    """Short 0.3s trailing flash near EOF must not create out-of-bounds or duplicate cuts."""
    boundary_vid = tmp_path / "boundary.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=#111111:s=320x240:r=24:d=2",
            "-f",
            "lavfi",
            "-i",
            "color=c=#ffffff:s=320x240:r=24:d=0.3",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map",
            "[v]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(boundary_vid),
        ],
        check=True,
    )
    result = MediaIntelligencePipeline().analyze_file(
        boundary_vid,
        project_id="p-reg",
        source_id="boundary-mp4",
        config=AnalysisConfig(scene_threshold=0.30, max_visual_samples=8),
    )
    scenes = result.scene_boundaries
    assert scenes[0].scene_index == 0
    assert all(0 <= s.start_ms <= s.end_ms <= result.metadata.duration_ms for s in scenes)
    assert scenes[-1].end_ms == result.metadata.duration_ms
    assert [s.scene_index for s in scenes] == list(range(len(scenes)))
