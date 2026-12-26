"""Real FFmpeg scene change detection and budgeted intelligent frame sampling."""

import re
import shutil
import subprocess
from pathlib import Path
from typing import Literal

from app.media_intel.schema import AudioEvent, SampledFrameSpec, SceneBoundary

_PTS_RE = re.compile(r"pts_time:(-?[0-9]+(?:\.[0-9]+)?)")
_SCENE_SCORE_RE = re.compile(r"(?:lavfi\.)?scene(?:_score)?[:=]([0-9]+(?:\.[0-9]+)?)")


def detect_scene_boundaries(
    media_path: Path,
    *,
    duration_ms: int,
    video_start_pts_ms: int = 0,
    reference_start_ms: int = 0,
    threshold: float = 0.30,
    min_scene_gap_ms: int = 500,
    ffmpeg_bin: str = "ffmpeg",
    timeout_sec: int = 180,
) -> list[SceneBoundary]:
    """Detect real scene cuts via FFmpeg select='gt(scene,T)' with -copyts.

    Passing -copyts preserves the true container PTS across MP4, MKV, and MPEG-TS
    (including when video and audio start_time differ), avoiding FFmpeg's default
    format-start-relative shift.
    """
    resolved = shutil.which(ffmpeg_bin)
    if resolved is None:
        raise RuntimeError(f"FFmpeg binary not found: {ffmpeg_bin}")

    clamped_t = max(0.05, min(0.95, threshold))
    filter_expr = f"select='gt(scene,{clamped_t:.2f})',metadata=print:file=-"
    cmd = [
        resolved,
        "-v",
        "error",
        "-copyts",
        "-i",
        str(media_path),
        "-vf",
        filter_expr,
        "-an",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_sec, check=False)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"FFmpeg scene detect exited {proc.returncode}")

    raw_cuts: list[tuple[int, float]] = []
    pending_pts_ms: int | None = None
    output_text = f"{proc.stdout}\n{proc.stderr}"
    for line in output_text.splitlines():
        pts_m = _PTS_RE.search(line)
        if pts_m:
            pending_pts_ms = round(float(pts_m.group(1)) * 1000.0)
            continue
        score_m = _SCENE_SCORE_RE.search(line)
        if score_m and pending_pts_ms is not None:
            score = max(0.0, min(1.0, float(score_m.group(1))))
            raw_cuts.append((pending_pts_ms, round(score, 4)))
            pending_pts_ms = None

    raw_cuts.sort(key=lambda item: item[0])

    # Keep only monotonically ordered cuts strictly after the first frame and inside media bounds
    max_src_pts_ms = reference_start_ms + duration_ms if duration_ms > 0 else None
    cuts: list[tuple[int, float]] = []
    last_src_pts_ms = video_start_pts_ms
    for src_pts_ms, score in raw_cuts:
        if src_pts_ms <= video_start_pts_ms:
            continue
        if max_src_pts_ms is not None and src_pts_ms >= max_src_pts_ms:
            continue
        if (src_pts_ms - last_src_pts_ms) < min_scene_gap_ms:
            continue
        cuts.append((src_pts_ms, score))
        last_src_pts_ms = src_pts_ms

    boundaries: list[SceneBoundary] = []
    detector = f"ffmpeg_scene_gt_{clamped_t:.2f}"
    start_points: list[tuple[int, float]] = [(video_start_pts_ms, 1.0), *cuts]

    for idx, (src_pts_ms, score) in enumerate(start_points):
        norm_start = max(0, src_pts_ms - reference_start_ms)
        if duration_ms > 0:
            norm_start = min(norm_start, duration_ms)
        if idx > 0 and duration_ms > 0 and norm_start >= duration_ms:
            continue
        if idx + 1 < len(start_points):
            next_norm = max(norm_start, start_points[idx + 1][0] - reference_start_ms)
            if duration_ms > 0:
                next_norm = min(next_norm, duration_ms)
        else:
            next_norm = max(norm_start, duration_ms)
        boundaries.append(
            SceneBoundary(
                scene_index=len(boundaries),
                start_ms=norm_start,
                end_ms=next_norm,
                source_pts_ms=src_pts_ms,
                transition_score=score,
                detector=detector,
            )
        )
    return boundaries


def build_frame_sampling_plan(
    *,
    duration_ms: int,
    reference_start_ms: int,
    scenes: list[SceneBoundary],
    audio_events: list[AudioEvent],
    max_samples: int = 24,
) -> list[SampledFrameSpec]:
    """Select an intelligent, budget-capped set of timestamps for visual inspection.

    Priority:
    1. Scene boundaries (capturing each visual transition).
    2. Audio loudness spikes (capturing visual reactions / action peaks).
    3. Uniform fallback timestamps for static/long talking-head footage.
    """
    if max_samples <= 0 or duration_ms <= 0:
        return []

    SampleReason = Literal["scene_boundary", "audio_spike", "uniform_fallback"]
    chosen: list[tuple[int, int, SampleReason, int | None]] = []
    seen_buckets: set[int] = set()
    bucket_ms = 500

    def add_candidate(
        pts_ms: int,
        src_pts_ms: int,
        reason: SampleReason,
        scene_index: int | None,
    ) -> None:
        if len(chosen) >= max_samples:
            return
        clamped = max(0, min(duration_ms, pts_ms))
        bucket = clamped // bucket_ms
        if bucket in seen_buckets:
            return
        seen_buckets.add(bucket)
        chosen.append((clamped, src_pts_ms, reason, scene_index))

    for sc in scenes:
        # Sample slightly after the cut to avoid transition blur frames
        offset_ms = min(200, max(0, (sc.end_ms - sc.start_ms) // 3))
        add_candidate(
            sc.start_ms + offset_ms,
            sc.source_pts_ms + offset_ms,
            "scene_boundary",
            sc.scene_index,
        )

    for ev in audio_events:
        if ev.kind == "loudness_spike":
            mid = (ev.start_ms + ev.end_ms) // 2
            add_candidate(mid, ev.source_pts_ms + (mid - ev.start_ms), "audio_spike", None)

    if len(chosen) < max_samples:
        target_uniform = min(max_samples, max(4, min(12, duration_ms // 15_000 + 2)))
        step = max(1, duration_ms // max(1, target_uniform))
        for t in range(0, duration_ms, step):
            if len(chosen) >= max_samples:
                break
            add_candidate(t, reference_start_ms + t, "uniform_fallback", None)

    chosen.sort(key=lambda item: item[0])
    return [
        SampledFrameSpec(
            sample_index=i,
            pts_ms=pts_ms,
            source_pts_ms=src_pts_ms,
            reason=reason,
            scene_index=scene_idx,
        )
        for i, (pts_ms, src_pts_ms, reason, scene_idx) in enumerate(chosen)
    ]
