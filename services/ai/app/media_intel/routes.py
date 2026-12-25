"""FastAPI routes for the Media Intelligence subsystem."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.config import get_settings
from app.media import check_media_binary
from app.media_intel.pipeline import AnalysisConfig, MediaIntelligencePipeline
from app.media_intel.schema import SCHEMA_VERSION, MediaTimelineV1
from app.media_intel.security import (
    ALLOWED_MEDIA_EXTENSIONS,
    MediaPathError,
    get_staging_dir,
    resolve_staged_media_path,
)

router = APIRouter(prefix="/api/v1/media-intel", tags=["media-intelligence"])


class AnalyzeMediaRequest(BaseModel):
    project_id: str = Field(..., min_length=1, max_length=120)
    source_id: str = Field(..., min_length=1, max_length=120)
    creator_id: str | None = Field(default=None, max_length=120)
    media_path: str = Field(..., min_length=1, max_length=1000)
    scene_threshold: float = Field(default=0.30, ge=0.05, le=0.95)
    max_visual_samples: int = Field(default=24, ge=1, le=200)
    energy_window_ms: int = Field(default=250, ge=50, le=2000)


@router.get("/capabilities")
def capabilities() -> dict[str, object]:
    settings = get_settings()
    ffmpeg = check_media_binary(settings.ffmpeg_bin)
    ffprobe = check_media_binary(settings.ffprobe_bin)
    staging = get_staging_dir()
    return {
        "schema_version": SCHEMA_VERSION,
        "staging_configured": staging is not None,
        "allowed_extensions": sorted(ALLOWED_MEDIA_EXTENSIONS),
        "deterministic_stages": {
            "metadata": ffprobe.available,
            "audio_energy": ffmpeg.available,
            "scene_detection": ffmpeg.available,
            "frame_sampling_plan": ffmpeg.available,
        },
        "optional_providers": {
            "asr": "unavailable",
            "diarization": "unavailable",
            "audio_events_ml": "unavailable",
            "visual_understanding": "unavailable",
        },
    }


@router.get("/schema")
def schema() -> dict[str, object]:
    return MediaTimelineV1.model_json_schema()


@router.post("/analyze", response_model=MediaTimelineV1)
def analyze_media(payload: AnalyzeMediaRequest) -> MediaTimelineV1:
    settings = get_settings()
    try:
        target = resolve_staged_media_path(payload.media_path)
    except MediaPathError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    pipeline = MediaIntelligencePipeline()
    try:
        return pipeline.analyze_file(
            target,
            project_id=payload.project_id,
            source_id=payload.source_id,
            creator_id=payload.creator_id,
            config=AnalysisConfig(
                scene_threshold=payload.scene_threshold,
                max_visual_samples=payload.max_visual_samples,
                energy_window_ms=payload.energy_window_ms,
                ffmpeg_bin=settings.ffmpeg_bin,
                ffprobe_bin=settings.ffprobe_bin,
            ),
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
