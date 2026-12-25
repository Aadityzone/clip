"""End-to-end Media Intelligence orchestrator for Clip Finder."""

import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from app.media_intel.audio import analyze_wav_energy, extract_mono_wav
from app.media_intel.metadata import probe_media_metadata
from app.media_intel.providers import (
    ASRProvider,
    AudioEventProvider,
    DiarizationProvider,
    VisualUnderstandingProvider,
)
from app.media_intel.scenes import build_frame_sampling_plan, detect_scene_boundaries
from app.media_intel.schema import (
    AudioEnergyWindow,
    AudioEvent,
    AudioSummary,
    MediaTimelineV1,
    SampledFrameSpec,
    SceneBoundary,
    SpeakerTurn,
    StageProvenance,
    TranscriptSegment,
    VisualObservation,
)
from app.media_intel.timeline import build_synchronized_timeline


@dataclass(frozen=True)
class AnalysisConfig:
    scene_threshold: float = 0.30
    max_visual_samples: int = 24
    energy_window_ms: int = 250
    sample_rate_hz: int = 16000
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"


def _elapsed_ms(start_ns: int) -> int:
    return max(0, int((time.perf_counter_ns() - start_ns) / 1_000_000))


class MediaIntelligencePipeline:
    """Runs real FFprobe/FFmpeg analysis and optional swappable ML providers."""

    def __init__(
        self,
        *,
        asr: ASRProvider | None = None,
        diarization: DiarizationProvider | None = None,
        audio_events: AudioEventProvider | None = None,
        visual: VisualUnderstandingProvider | None = None,
    ) -> None:
        self._asr = asr
        self._diarization = diarization
        self._audio_events = audio_events
        self._visual = visual

    def analyze_file(
        self,
        media_path: Path,
        *,
        project_id: str,
        source_id: str,
        creator_id: str | None = None,
        config: AnalysisConfig | None = None,
    ) -> MediaTimelineV1:
        cfg = config or AnalysisConfig()
        stages: dict[str, StageProvenance] = {}

        # 1. Metadata & clock probe (required)
        t0 = time.perf_counter_ns()
        metadata = probe_media_metadata(media_path, ffprobe_bin=cfg.ffprobe_bin)
        stages["metadata"] = StageProvenance(
            stage="metadata",
            status="completed",
            provider="ffprobe",
            duration_ms=_elapsed_ms(t0),
        )

        audio_summary: AudioSummary | None = None
        audio_energy: list[AudioEnergyWindow] = []
        audio_event_list: list[AudioEvent] = []
        transcript: list[TranscriptSegment] = []
        speakers: list[SpeakerTurn] = []
        scenes: list[SceneBoundary] = []
        sampled_frames: list[SampledFrameSpec] = []
        visual_obs: list[VisualObservation] = []

        # 2. Audio extraction, deterministic energy profiling, and optional ASR/diarization/AED
        with tempfile.TemporaryDirectory(prefix="clipfinder_mi_") as tmp_dir:
            wav_path: Path | None = None
            audio_start_ms = metadata.audio.start_time_ms if metadata.audio else 0

            if metadata.has_audio:
                t_audio = time.perf_counter_ns()
                try:
                    wav_path = extract_mono_wav(
                        media_path,
                        Path(tmp_dir) / "audio_16k.wav",
                        sample_rate_hz=cfg.sample_rate_hz,
                        ffmpeg_bin=cfg.ffmpeg_bin,
                    )
                    audio_summary, audio_energy, audio_event_list = analyze_wav_energy(
                        wav_path,
                        audio_start_pts_ms=audio_start_ms,
                        reference_start_ms=metadata.reference_start_ms,
                        window_ms=cfg.energy_window_ms,
                    )
                    stages["audio_energy"] = StageProvenance(
                        stage="audio_energy",
                        status="completed",
                        provider="ffmpeg_pcm_rms_v1",
                        duration_ms=_elapsed_ms(t_audio),
                    )
                except Exception as exc:  # noqa: BLE001
                    stages["audio_energy"] = StageProvenance(
                        stage="audio_energy",
                        status="failed",
                        provider="ffmpeg_pcm_rms_v1",
                        duration_ms=_elapsed_ms(t_audio),
                        error=str(exc),
                    )
            else:
                stages["audio_energy"] = StageProvenance(
                    stage="audio_energy",
                    status="skipped",
                    provider="ffmpeg_pcm_rms_v1",
                    warning="Source file has no audio stream.",
                )

            # Optional ASR
            if wav_path is None:
                stages["asr"] = StageProvenance(
                    stage="asr",
                    status="skipped",
                    provider=self._asr.name if self._asr else "none",
                    warning="No audio available for transcription.",
                )
            elif self._asr is None:
                stages["asr"] = StageProvenance(
                    stage="asr",
                    status="unavailable",
                    provider="none",
                    warning="No ASR provider configured; transcript intentionally empty.",
                )
            else:
                t_asr = time.perf_counter_ns()
                try:
                    transcript = self._asr.transcribe(wav_path, audio_start_pts_ms=audio_start_ms)
                    stages["asr"] = StageProvenance(
                        stage="asr",
                        status="completed",
                        provider=self._asr.name,
                        model=self._asr.model,
                        duration_ms=_elapsed_ms(t_asr),
                    )
                except Exception as exc:  # noqa: BLE001
                    stages["asr"] = StageProvenance(
                        stage="asr",
                        status="failed",
                        provider=self._asr.name,
                        model=self._asr.model,
                        duration_ms=_elapsed_ms(t_asr),
                        error=str(exc),
                    )

            # Optional Speaker Diarization
            if wav_path is None:
                stages["diarization"] = StageProvenance(
                    stage="diarization",
                    status="skipped",
                    provider=self._diarization.name if self._diarization else "none",
                    warning="No audio available for speaker diarization.",
                )
            elif self._diarization is None:
                stages["diarization"] = StageProvenance(
                    stage="diarization",
                    status="unavailable",
                    provider="none",
                    warning="No diarization provider configured; speakers intentionally empty.",
                )
            else:
                t_dia = time.perf_counter_ns()
                try:
                    speakers = self._diarization.diarize(
                        wav_path,
                        audio_start_pts_ms=audio_start_ms,
                    )
                    stages["diarization"] = StageProvenance(
                        stage="diarization",
                        status="completed",
                        provider=self._diarization.name,
                        model=self._diarization.model,
                        duration_ms=_elapsed_ms(t_dia),
                    )
                except Exception as exc:  # noqa: BLE001
                    stages["diarization"] = StageProvenance(
                        stage="diarization",
                        status="failed",
                        provider=self._diarization.name,
                        model=self._diarization.model,
                        duration_ms=_elapsed_ms(t_dia),
                        error=str(exc),
                    )

            # Optional Semantic Audio Event Detection (laughter, cheering, etc.)
            if wav_path is not None and self._audio_events is not None:
                t_aed = time.perf_counter_ns()
                try:
                    extra_events = self._audio_events.detect(
                        wav_path,
                        audio_start_pts_ms=audio_start_ms,
                    )
                    audio_event_list.extend(extra_events)
                    stages["audio_events_ml"] = StageProvenance(
                        stage="audio_events_ml",
                        status="completed",
                        provider=self._audio_events.name,
                        model=self._audio_events.model,
                        duration_ms=_elapsed_ms(t_aed),
                    )
                except Exception as exc:  # noqa: BLE001
                    stages["audio_events_ml"] = StageProvenance(
                        stage="audio_events_ml",
                        status="failed",
                        provider=self._audio_events.name,
                        model=self._audio_events.model,
                        duration_ms=_elapsed_ms(t_aed),
                        error=str(exc),
                    )
            else:
                stages["audio_events_ml"] = StageProvenance(
                    stage="audio_events_ml",
                    status="unavailable" if wav_path is not None else "skipped",
                    provider="none",
                    warning="No semantic audio event model configured (RMS energy still active).",
                )

        # 3. Video scene boundaries & intelligent frame sampling plan
        if metadata.has_video:
            t_sc = time.perf_counter_ns()
            try:
                video_start_ms = metadata.video.start_time_ms if metadata.video else 0
                scenes = detect_scene_boundaries(
                    media_path,
                    duration_ms=metadata.duration_ms,
                    video_start_pts_ms=video_start_ms,
                    reference_start_ms=metadata.reference_start_ms,
                    threshold=cfg.scene_threshold,
                    ffmpeg_bin=cfg.ffmpeg_bin,
                )
                sampled_frames = build_frame_sampling_plan(
                    duration_ms=metadata.duration_ms,
                    reference_start_ms=metadata.reference_start_ms,
                    scenes=scenes,
                    audio_events=audio_event_list,
                    max_samples=cfg.max_visual_samples,
                )
                stages["scenes"] = StageProvenance(
                    stage="scenes",
                    status="completed",
                    provider=f"ffmpeg_scene_gt_{cfg.scene_threshold:.2f}",
                    duration_ms=_elapsed_ms(t_sc),
                )
            except Exception as exc:  # noqa: BLE001
                stages["scenes"] = StageProvenance(
                    stage="scenes",
                    status="failed",
                    provider="ffmpeg_scene",
                    duration_ms=_elapsed_ms(t_sc),
                    error=str(exc),
                )
        else:
            stages["scenes"] = StageProvenance(
                stage="scenes",
                status="skipped",
                provider="ffmpeg_scene",
                warning="Source file has no video stream.",
            )

        # 4. Optional visual understanding on sampled frames
        if not metadata.has_video or not sampled_frames:
            stages["visual"] = StageProvenance(
                stage="visual",
                status="skipped",
                provider=self._visual.name if self._visual else "none",
                warning="No video frames available for visual analysis.",
            )
        elif self._visual is None:
            stages["visual"] = StageProvenance(
                stage="visual",
                status="unavailable",
                provider="none",
                warning="No visual understanding provider configured; observations empty.",
            )
        else:
            t_vis = time.perf_counter_ns()
            try:
                visual_obs = self._visual.describe_frames(media_path, sampled_frames)
                stages["visual"] = StageProvenance(
                    stage="visual",
                    status="completed",
                    provider=self._visual.name,
                    model=self._visual.model,
                    duration_ms=_elapsed_ms(t_vis),
                )
            except Exception as exc:  # noqa: BLE001
                stages["visual"] = StageProvenance(
                    stage="visual",
                    status="failed",
                    provider=self._visual.name,
                    model=self._visual.model,
                    duration_ms=_elapsed_ms(t_vis),
                    error=str(exc),
                )

        return build_synchronized_timeline(
            project_id=project_id,
            source_id=source_id,
            creator_id=creator_id,
            metadata=metadata,
            transcript=transcript,
            speakers=speakers,
            audio_summary=audio_summary,
            audio_energy=audio_energy,
            audio_events=audio_event_list,
            scene_boundaries=scenes,
            sampled_frames=sampled_frames,
            visual_observations=visual_obs,
            stages=stages,
        )
