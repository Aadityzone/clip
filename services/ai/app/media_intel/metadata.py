"""Real FFprobe metadata extraction with VFR, offset, and rotation detection."""

import json
import math
import shutil
import subprocess
from pathlib import Path
from typing import Any

from app.media_intel.schema import AudioStreamInfo, MediaMetadata, VideoStreamInfo

VFR_RATIO_THRESHOLD = 0.01  # >1% divergence between r_frame_rate and avg_frame_rate


def _parse_rate(value: str | None) -> float | None:
    if not value or value in ("0/0", "N/A"):
        return None
    if "/" in value:
        num_s, den_s = value.split("/", 1)
        try:
            num = float(num_s)
            den = float(den_s)
            if den <= 0.0 or num <= 0.0:
                return None
            rate = num / den
            return round(rate, 4) if math.isfinite(rate) else None
        except ValueError:
            return None
    try:
        rate = float(value)
        return round(rate, 4) if rate > 0.0 and math.isfinite(rate) else None
    except ValueError:
        return None


def _to_ms(value: Any) -> int | None:
    if value is None or value == "N/A":
        return None
    try:
        sec = float(value)
        if not math.isfinite(sec):
            return None
        return int(round(sec * 1000.0))
    except (TypeError, ValueError):
        return None


def _extract_rotation(video_stream: dict[str, Any]) -> int:
    tags = video_stream.get("tags") or {}
    if "rotate" in tags:
        try:
            return int(float(tags["rotate"])) % 360
        except (TypeError, ValueError):
            pass
    for side in video_stream.get("side_data_list") or []:
        if "rotation" in side:
            try:
                return int(float(side["rotation"])) % 360
            except (TypeError, ValueError):
                pass
    return 0


def detect_vfr(nominal_fps: float | None, avg_fps: float | None) -> bool:
    if not nominal_fps or not avg_fps or nominal_fps <= 0 or avg_fps <= 0:
        return False
    return abs(nominal_fps - avg_fps) / max(nominal_fps, avg_fps) > VFR_RATIO_THRESHOLD


def probe_media_metadata(
    media_path: Path,
    *,
    ffprobe_bin: str = "ffprobe",
    timeout_sec: int = 30,
) -> MediaMetadata:
    """Inspect a real local media file via FFprobe and return structured MediaMetadata."""
    if not media_path.is_file():
        raise FileNotFoundError(f"Media file not found: {media_path}")

    resolved = shutil.which(ffprobe_bin)
    if resolved is None:
        raise RuntimeError(f"FFprobe binary not found: {ffprobe_bin}")

    cmd = [
        resolved,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(media_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_sec, check=False)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"FFprobe exited with code {proc.returncode}")

    raw: dict[str, Any] = json.loads(proc.stdout)
    streams: list[dict[str, Any]] = raw.get("streams") or []
    fmt: dict[str, Any] = raw.get("format") or {}

    v_raw = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_raw = next((s for s in streams if s.get("codec_type") == "audio"), None)

    video_info: VideoStreamInfo | None = None
    if v_raw is not None:
        nom_fps = _parse_rate(v_raw.get("r_frame_rate"))
        avg_fps = _parse_rate(v_raw.get("avg_frame_rate"))
        nb_frames_raw = v_raw.get("nb_frames")
        frame_count: int | None = None
        if nb_frames_raw and str(nb_frames_raw).isdigit():
            frame_count = int(nb_frames_raw)
        video_info = VideoStreamInfo(
            codec=v_raw.get("codec_name"),
            width=int(v_raw["width"]) if v_raw.get("width") is not None else None,
            height=int(v_raw["height"]) if v_raw.get("height") is not None else None,
            nominal_fps=nom_fps,
            avg_fps=avg_fps,
            is_vfr=detect_vfr(nom_fps, avg_fps),
            start_time_ms=_to_ms(v_raw.get("start_time")) or 0,
            duration_ms=_to_ms(v_raw.get("duration")),
            pix_fmt=v_raw.get("pix_fmt"),
            rotation_deg=_extract_rotation(v_raw),
            frame_count=frame_count,
        )

    audio_info: AudioStreamInfo | None = None
    if a_raw is not None:
        sr_raw = a_raw.get("sample_rate")
        br_raw = a_raw.get("bit_rate")
        audio_info = AudioStreamInfo(
            codec=a_raw.get("codec_name"),
            sample_rate_hz=int(sr_raw) if sr_raw and str(sr_raw).isdigit() else None,
            channels=int(a_raw["channels"]) if a_raw.get("channels") is not None else None,
            channel_layout=a_raw.get("channel_layout"),
            bit_rate_bps=int(br_raw) if br_raw and str(br_raw).isdigit() else None,
            start_time_ms=_to_ms(a_raw.get("start_time")) or 0,
            duration_ms=_to_ms(a_raw.get("duration")),
        )

    duration_ms = (
        _to_ms(fmt.get("duration"))
        or (video_info.duration_ms if video_info and video_info.duration_ms is not None else None)
        or (audio_info.duration_ms if audio_info and audio_info.duration_ms is not None else None)
        or 0
    )

    candidate_starts: list[int] = []
    if video_info is not None:
        candidate_starts.append(video_info.start_time_ms)
    if audio_info is not None:
        candidate_starts.append(audio_info.start_time_ms)
    ref_start = min(candidate_starts) if candidate_starts else 0

    raw_size = fmt.get("size", "")
    size_bytes = int(raw_size) if str(raw_size).isdigit() else media_path.stat().st_size

    return MediaMetadata(
        filename=media_path.name,
        size_bytes=size_bytes,
        format_name=fmt.get("format_name"),
        duration_ms=max(0, duration_ms),
        reference_start_ms=ref_start,
        has_video=video_info is not None,
        has_audio=audio_info is not None,
        video=video_info,
        audio=audio_info,
    )
