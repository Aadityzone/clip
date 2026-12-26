"""Reliability, edge-case, and fault-injection tests for Media Intelligence."""

import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from app.media_intel.pipeline import AnalysisConfig, MediaIntelligencePipeline
from app.media_intel.scenes import build_frame_sampling_plan
from app.media_intel.schema import (
    AudioEvent,
    SampledFrameSpec,
    SceneBoundary,
    SpeakerTurn,
    TranscriptSegment,
    VisualObservation,
)


def _has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


class _FailingASR:
    name = "failing_asr"
    model = "none"

    def transcribe(self, wav_path: Path, *, audio_start_pts_ms: int) -> list[TranscriptSegment]:
        raise RuntimeError("Simulated ASR failure")


class _FailingDiarization:
    name = "failing_diarization"
    model = "none"

    def diarize(self, wav_path: Path, *, audio_start_pts_ms: int) -> list[SpeakerTurn]:
        raise TimeoutError("Simulated diarization timeout")


class _FailingVisual:
    name = "failing_visual"
    model = "none"

    def describe_frames(
        self,
        media_path: Path,
        frames: list[SampledFrameSpec],
    ) -> list[VisualObservation]:
        raise RuntimeError("Simulated VLM failure")


@pytest.mark.skipif(not _has_ffmpeg(), reason="FFmpeg/FFprobe required")
def test_real_vfr_video_detected(tmp_path: Path) -> None:
    """Build a real VFR MP4 by concatenating 15fps and 30fps segments."""
    vfr = tmp_path / "vfr_sample.mp4"
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=#111111:s=160x120:r=15:d=2",
        "-f",
        "lavfi",
        "-i",
        "color=c=#e85d2a:s=160x120:r=30:d=2",
        "-filter_complex",
        "[0:v][1:v]concat=n=2:v=1:a=0[v]",
        "-map",
        "[v]",
        "-fps_mode",
        "vfr",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(vfr),
    ]
    subprocess.run(cmd, check=True)
    res = MediaIntelligencePipeline().analyze_file(vfr, project_id="p", source_id="vfr")
    assert res.metadata.video is not None
    assert res.metadata.video.nominal_fps is not None
    assert res.metadata.video.avg_fps is not None
    assert res.metadata.video.is_vfr is True
    assert "vfr_detected" in res.reliability.warnings


@pytest.mark.skipif(not _has_ffmpeg(), reason="FFmpeg/FFprobe required")
def test_av_start_offset_skew_reported(tmp_path: Path) -> None:
    skewed = tmp_path / "skewed.mp4"
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=#111111:s=160x120:r=24:d=2",
        "-itsoffset",
        "0.25",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=16000:duration=2",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(skewed),
    ]
    subprocess.run(cmd, check=True)
    res = MediaIntelligencePipeline().analyze_file(skewed, project_id="p", source_id="skew")
    assert abs(res.reliability.av_start_skew_ms) > 40
    assert any(w.startswith("av_start_offset_skew:") for w in res.reliability.warnings)
    assert res.metadata.reference_start_ms == min(
        res.metadata.video.start_time_ms if res.metadata.video else 0,
        res.metadata.audio.start_time_ms if res.metadata.audio else 0,
    )


@pytest.mark.skipif(not _has_ffmpeg(), reason="FFmpeg/FFprobe required")
def test_corrupted_media_raises_clean_error(tmp_path: Path) -> None:
    bad = tmp_path / "corrupt.mp4"
    bad.write_bytes(b"not-a-valid-mp4-container-bytes" * 64)
    with pytest.raises(RuntimeError):
        MediaIntelligencePipeline().analyze_file(bad, project_id="p", source_id="bad")


@pytest.mark.skipif(not _has_ffmpeg(), reason="FFmpeg/FFprobe required")
def test_provider_exceptions_recorded_without_crashing_or_fabricating(tmp_path: Path) -> None:
    vid = tmp_path / "sample.mp4"
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=#111111:s=160x120:r=24:d=2",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=16000:duration=2",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(vid),
    ]
    subprocess.run(cmd, check=True)

    pipeline = MediaIntelligencePipeline(
        asr=_FailingASR(),
        diarization=_FailingDiarization(),
        visual=_FailingVisual(),
    )
    res = pipeline.analyze_file(vid, project_id="p", source_id="fail")
    assert res.stages["asr"].status == "failed"
    assert "Simulated ASR failure" in (res.stages["asr"].error or "")
    assert res.stages["diarization"].status == "failed"
    assert res.stages["visual"].status == "failed"
    assert res.transcript == []
    assert res.speakers == []
    assert res.visual_observations == []


@pytest.mark.skipif(not _has_ffmpeg(), reason="FFmpeg/FFprobe required")
def test_temp_dir_cleaned_up_on_forced_audio_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vid = tmp_path / "cleanup.mp4"
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=#111111:s=160x120:r=24:d=1",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=16000:duration=1",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(vid),
    ]
    subprocess.run(cmd, check=True)

    import app.media_intel.pipeline as pipe_mod

    def _boom(*args: object, **kwargs: object) -> object:
        raise RuntimeError("Forced audio analysis failure")

    monkeypatch.setattr(pipe_mod, "analyze_wav_energy", _boom)

    temp_root = Path(tempfile.gettempdir())
    before = {p.name for p in temp_root.glob("clipfinder_mi_*")}
    res = MediaIntelligencePipeline().analyze_file(
        vid,
        project_id="p",
        source_id="clean",
        config=AnalysisConfig(),
    )
    after = {p.name for p in temp_root.glob("clipfinder_mi_*")}

    assert res.stages["audio_energy"].status == "failed"
    assert after == before


def test_long_video_sampling_plan_respects_budget_cap() -> None:
    """4-hour synthetic timeline (14,400,000 ms) with 1,000 scenes stays capped at max_samples."""
    four_hours_ms = 14_400_000
    scenes = [
        SceneBoundary(
            scene_index=i,
            start_ms=i * 14_000,
            end_ms=(i + 1) * 14_000,
            source_pts_ms=i * 14_000,
            transition_score=0.5,
            detector="synthetic_test",
        )
        for i in range(1000)
    ]
    spikes = [
        AudioEvent(
            event_id=f"spike_{i}",
            kind="loudness_spike",
            start_ms=i * 30_000,
            end_ms=i * 30_000 + 2_000,
            source_pts_ms=i * 30_000,
            confidence=0.72,
            intensity_dbfs=-18.0,
            provider="ffmpeg_pcm_rms_v1",
            signal_basis="energy_rms",
        )
        for i in range(200)
    ]
    sampled = build_frame_sampling_plan(
        duration_ms=four_hours_ms,
        reference_start_ms=0,
        scenes=scenes,
        audio_events=spikes,
        max_samples=24,
    )
    assert len(sampled) == 24
    assert all(0 <= f.pts_ms <= four_hours_ms for f in sampled)
    assert [f.pts_ms for f in sampled] == sorted(f.pts_ms for f in sampled)
