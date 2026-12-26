# Media Intelligence — Benchmark Results

**Environment**
- OS: Windows 11 (`10.0.26300`)
- CPU: Intel64 Family 6 Model 191 Stepping 2 (16 logical cores)
- Python: `3.13.7` (`services/ai/.venv`)
- Media binaries: `ffmpeg 9.0.1` / `ffprobe 9.0.1`

## Measured Deterministic Pipeline Run

**Fixture:** Synthetic 60-second MP4 generated via FFmpeg (`640×360 @ 30fps`, H.264 `yuv420p` + AAC `16kHz`), 4 distinct visual scenes (cuts at `15s`, `30s`, `45s`), alternating 15s silence and 15s tone blocks (`225,068 bytes`).

| Stage | Status | Measured Time | Output |
| --- | --- | ---: | --- |
| `metadata` (`ffprobe`) | `completed` | `90 ms` | Stream codecs, VFR check, start offsets |
| `audio_energy` (`ffmpeg_pcm_rms_v1`) | `completed` | `206 ms` | `240` RMS/dBFS windows, `6` events |
| `scenes` (`ffmpeg_scene_gt_0.30`) | `completed` | `244 ms` | `4` scene boundaries, `10` sampled frames |
| `asr` | `unavailable` | `0 ms` | Intentionally empty (no provider) |
| `diarization` | `unavailable` | `0 ms` | Intentionally empty (no provider) |
| `audio_events_ml` | `unavailable` | `0 ms` | Intentionally empty (no provider) |
| `visual` | `unavailable` | `0 ms` | Intentionally empty (no provider) |
| **Total wall clock** | — | **`546.1 ms`** | **`109.9x` real-time** |

## Honest Limitations & Next Benchmarks Needed
- **Real-world 1080p/4K footage:** Higher-resolution, high-bitrate long-form VODs (1–4 hours, gaming/IRL/podcasts) will decode slower than synthetic `640×360` frames; benchmark against a representative real corpus before setting SLA targets.
- **ML stages not yet benchmarked:** `faster-whisper` (WER & RTF), `pyannote.audio` (DER), `AST`/`BEATs` (mAP on reaction sounds), and VLM visual tagging require installing optional model weights and evaluating on labeled real videos.
- **Non-goal respected:** No clip ranking scores or creator-learning models were measured or added.
