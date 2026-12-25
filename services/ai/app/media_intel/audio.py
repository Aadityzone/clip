"""Real FFmpeg audio extraction + deterministic RMS/dBFS energy & event profiling."""

import array
import math
import shutil
import statistics
import subprocess
import wave
from pathlib import Path

from app.media_intel.schema import AudioEnergyWindow, AudioEvent, AudioSummary

MIN_DBFS = -96.0


def _amp_to_dbfs(value: float) -> float:
    if value <= 1e-9:
        return MIN_DBFS
    db = 20.0 * math.log10(value)
    return round(max(MIN_DBFS, min(0.0, db)), 2)


def extract_mono_wav(
    media_path: Path,
    output_wav: Path,
    *,
    sample_rate_hz: int = 16000,
    ffmpeg_bin: str = "ffmpeg",
    timeout_sec: int = 120,
) -> Path:
    """Extract a normalized 16-bit PCM mono WAV suitable for analysis and ASR providers."""
    resolved = shutil.which(ffmpeg_bin)
    if resolved is None:
        raise RuntimeError(f"FFmpeg binary not found: {ffmpeg_bin}")

    cmd = [
        resolved,
        "-y",
        "-v",
        "error",
        "-i",
        str(media_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate_hz),
        "-c:a",
        "pcm_s16le",
        str(output_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_sec, check=False)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"FFmpeg audio extract exited {proc.returncode}")
    return output_wav


def _merge_intervals(
    windows: list[AudioEnergyWindow],
    predicate: list[bool],
    *,
    kind: str,
    provider: str,
    min_duration_ms: int,
) -> list[AudioEvent]:
    events: list[AudioEvent] = []
    idx = 0
    total = len(windows)
    event_num = 0
    while idx < total:
        if not predicate[idx]:
            idx += 1
            continue
        start_i = idx
        while idx < total and predicate[idx]:
            idx += 1
        end_i = idx - 1
        start_ms = windows[start_i].start_ms
        end_ms = windows[end_i].end_ms
        if end_ms - start_ms < min_duration_ms:
            continue
        mean_db = statistics.fmean(w.rms_dbfs for w in windows[start_i : end_i + 1])
        event_num += 1
        confidence = 0.72 if kind == "loudness_spike" else 0.85
        events.append(
            AudioEvent(
                event_id=f"{kind}_{event_num:04d}",
                kind=kind,  # type: ignore[arg-type]
                start_ms=start_ms,
                end_ms=end_ms,
                source_pts_ms=windows[start_i].source_pts_ms,
                confidence=confidence,
                intensity_dbfs=round(mean_db, 2),
                provider=provider,
                signal_basis="energy_rms",
            )
        )
    return events


def analyze_wav_energy(
    wav_path: Path,
    *,
    audio_start_pts_ms: int = 0,
    reference_start_ms: int = 0,
    window_ms: int = 250,
    spike_delta_db: float = 9.0,
    silence_offset_db: float = 8.0,
) -> tuple[AudioSummary, list[AudioEnergyWindow], list[AudioEvent]]:
    """Compute real RMS/dBFS windows, silence intervals, speech activity, and loudness spikes."""
    windows: list[AudioEnergyWindow] = []
    provider = "ffmpeg_pcm_rms_v1"

    with wave.open(str(wav_path), "rb") as wf:
        sample_rate = wf.getframerate()
        sample_width = wf.getsampwidth()
        channels = wf.getnchannels()
        if sample_width != 2 or channels != 1:
            raise ValueError("Expected 16-bit mono PCM WAV input.")

        frames_per_win = max(1, int(sample_rate * window_ms / 1000))
        frame_offset = 0
        while True:
            raw = wf.readframes(frames_per_win)
            if not raw:
                break
            samples = array.array("h")
            samples.frombytes(raw)
            if not samples:
                break

            n = len(samples)
            sum_sq = 0.0
            peak = 0
            for s in samples:
                a = -s if s < 0 else s
                if a > peak:
                    peak = a
                norm = s / 32768.0
                sum_sq += norm * norm

            rms = math.sqrt(sum_sq / n)
            rel_start_ms = int(round((frame_offset / sample_rate) * 1000.0))
            rel_end_ms = int(round(((frame_offset + n) / sample_rate) * 1000.0))
            src_pts_ms = audio_start_pts_ms + rel_start_ms
            norm_start_ms = max(0, src_pts_ms - reference_start_ms)
            norm_end_ms = max(norm_start_ms, audio_start_pts_ms + rel_end_ms - reference_start_ms)

            windows.append(
                AudioEnergyWindow(
                    start_ms=norm_start_ms,
                    end_ms=norm_end_ms,
                    source_pts_ms=src_pts_ms,
                    rms_dbfs=_amp_to_dbfs(rms),
                    peak_dbfs=_amp_to_dbfs(peak / 32768.0),
                )
            )
            frame_offset += n

    if not windows:
        return (
            AudioSummary(
                sample_rate_hz=sample_rate,
                window_ms=window_ms,
                mean_dbfs=None,
                noise_floor_dbfs=None,
                max_peak_dbfs=None,
                silence_ratio=None,
                active_ratio=None,
            ),
            [],
            [],
        )

    rms_values = sorted(w.rms_dbfs for w in windows)
    p15_idx = min(len(rms_values) - 1, max(0, int(len(rms_values) * 0.15)))
    noise_floor = rms_values[p15_idx]
    mean_db = statistics.fmean(rms_values)
    max_peak = max(w.peak_dbfs for w in windows)

    # Adaptive thresholds bounded to sensible physical dBFS ranges
    silence_threshold = max(-55.0, min(-30.0, noise_floor + silence_offset_db))
    spike_threshold = max(-24.0, mean_db + spike_delta_db)

    is_silence = [w.rms_dbfs <= silence_threshold for w in windows]
    is_active = [w.rms_dbfs > silence_threshold for w in windows]
    is_spike = [w.rms_dbfs >= spike_threshold and w.rms_dbfs > silence_threshold for w in windows]

    silence_events = _merge_intervals(
        windows,
        is_silence,
        kind="silence",
        provider=provider,
        min_duration_ms=max(window_ms, 500),
    )
    speech_events = _merge_intervals(
        windows,
        is_active,
        kind="speech_activity",
        provider=provider,
        min_duration_ms=window_ms,
    )
    spike_events = _merge_intervals(
        windows,
        is_spike,
        kind="loudness_spike",
        provider=provider,
        min_duration_ms=window_ms,
    )

    events = sorted(
        [*silence_events, *speech_events, *spike_events],
        key=lambda e: (e.start_ms, e.kind),
    )

    total_win = len(windows)
    silence_ratio = round(sum(1 for flag in is_silence if flag) / total_win, 4)
    active_ratio = round(1.0 - silence_ratio, 4)

    summary = AudioSummary(
        sample_rate_hz=sample_rate,
        window_ms=window_ms,
        mean_dbfs=round(mean_db, 2),
        noise_floor_dbfs=round(noise_floor, 2),
        max_peak_dbfs=round(max_peak, 2),
        silence_ratio=silence_ratio,
        active_ratio=active_ratio,
    )
    return summary, windows, events
