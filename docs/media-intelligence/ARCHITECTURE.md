# Media Intelligence — Architecture Proposal

**Owner:** Agent 1 — Media Intelligence Architect  
**Schema Version:** `media_timeline.v1`  
**Service Path:** `services/ai/app/media_intel/`  
**Non-Goal:** Does *not* rank clips, detect viral hooks, learn creator preferences, or render final vertical exports.

---

## 1. Mission & Responsibility Boundary

Convert arbitrary supported long-form video files (VODs, streams, podcasts, interviews, IRL, educational videos) into a **deterministic, timestamp-accurate, provenance-tracked `MediaTimelineV1` JSON document**.

Every downstream group consumes this single contract:
- **Group 2 (Moment Discovery / Reasoning):** reads `transcript`, `speakers`, `audio_events`, `scene_boundaries`, `visual_observations`, and `reliability`.
- **Group 3 (Ranking & Creator Learning):** reads evidence pointers and confidence/provenance without re-decoding media.
- **Group 4 (Rendering & Captions):** reads `metadata` (VFR flags, offsets, rotation, sample rates) and word-level `transcript` timestamps.

---

## 2. System Architecture & Data Flow

```text
Local Media File (from Ingestion)
        │
        ▼
┌───────────────────────────────────────────┐
│ 1. Metadata & Clock Probe (FFprobe)       │
│    • Container & stream codecs            │
│    • r_frame_rate vs avg_frame_rate (VFR) │
│    • PTS start_time offsets & rotation    │
│    • Audio sample rate, channels, layout  │
└───────────────────┬───────────────────────┘
                    │
        ┌───────────┴───────────┐
        ▼                       ▼
┌───────────────────┐   ┌───────────────────────┐
│ 2. Audio Track    │   │ 3. Video Track        │
│    (FFmpeg PCM)   │   │    (FFmpeg Scene Det) │
│ • 16kHz mono WAV  │   │ • select='gt(scene,T)'│
│ • RMS/dBFS windows│   │ • Exact PTS cuts      │
│ • Peak & dynamic  │   │ • Confidence scores   │
│   energy baseline │   │ • Budgeted keyframe   │
│ • Silence & active│   │   sampling plan       │
│   segments        │   └───────────┬───────────┘
│ • Loudness spikes │               │
└─────────┬─────────┘               │
          │                         │
          ▼                         ▼
┌───────────────────────────────────────────────┐
│ 4. Pluggable ML Providers (Optional / Swappable)
│ • ASR Provider        (word timestamps, punct)│
│ • Diarization Provider (speaker turns, conf)  │
│ • Audio Event Provider (laugh/cheer/shout)    │
│ • Visual Provider      (sampled frame VLM/CV) │
│   → Missing provider = explicit "unavailable" │
│     provenance (ZERO fabricated outputs)      │
└───────────────────────┬───────────────────────┘
                        ▼
┌───────────────────────────────────────────────┐
│ 5. Timeline Synchronizer                      │
│ • Normalizes all times to integer ms          │
│ • Preserves raw source_pts_ms + clock offsets │
│ • Detects VFR, A/V start skew, missing audio  │
│ • Emits reliability flags & warnings          │
└───────────────────────┬───────────────────────┘
                        ▼
             MediaTimelineV1 (JSON)
```

---

## 3. Timebase & Synchronization Rules

1. **Canonical unit:** Integer milliseconds (`start_ms`, `end_ms`, `pts_ms`).
2. **Two clock views preserved when offsets exist:**
   - `source_pts_ms`: original presentation timestamp from the container/stream.
   - `start_ms` / `end_ms`: normalized zero-based timeline relative to `reference_start_ms = min(video_start_ms, audio_start_ms)`.
3. **VFR detection:** If `r_frame_rate` and `avg_frame_rate` diverge by more than `1%`, `metadata.video.is_vfr = true` and a `vfr_detected` reliability warning is emitted so Group 4 uses PTS-accurate seeking/CFR conversion on export.
4. **A/V offset skew:** If `abs(video.start_time_ms - audio.start_time_ms) > 40 ms`, a `av_start_offset_skew` warning is recorded.
5. **Missing / silent / corrupted media:** Never crash silently and never invent speech. If no audio stream exists, `metadata.has_audio = false`, audio stages return empty arrays with explicit `status = "skipped"`, and downstream groups see `missing_audio_stream`.

---

## 4. Failure Handling & Long-Video Design

- **Subprocess isolation & timeouts:** Every FFprobe/FFmpeg invocation has an explicit timeout, captures `stderr`, and raises typed errors rather than hanging workers.
- **Temporary workspace cleanup:** Extracted WAV/artifact scratch files live in a scoped `TemporaryDirectory` (or caller-provided cache dir) and are cleaned up on exit.
- **Budgeted visual sampling:** Instead of decoding every frame of a 4-hour VOD (432,000+ frames at 30fps), frame sampling anchors on detected scene cuts plus uniform fallback intervals capped by `max_visual_samples`.
- **Stage-level provenance:** Each subsystem records `StageProvenance` (`status`: `completed` | `unavailable` | `skipped` | `failed`, `provider`, `version`, `duration_ms`, `warning`). Partial success never disguises a failed stage as empty data.
- **Idempotency & determinism:** Given identical input file + config, deterministic stages (metadata, energy profile, scene cuts, keyframe plan) produce identical `MediaTimelineV1` structures.

---

## 5. Security, Privacy & Creator Isolation

- **No cross-creator state:** The pipeline is strictly stateless per invocation; all artifacts are keyed by caller-supplied `project_id` and `source_id` (and future `creator_id` tenant scoping at the DB/storage layer).
- **No arbitrary URL fetching inside Media Intelligence:** This subsystem operates on validated local/staged media files provided by the Ingestion layer, preventing SSRF from analysis workers.
- **No secrets in logs or timeline JSON:** API keys live only in environment variables inside provider adapters.
- **Input validation:** File paths are checked for existence and regular-file status before invoking FFmpeg/FFprobe.

---

## 6. Database & Storage Requirements (For Shared Integration)

Persist `MediaTimelineV1` as:
- **Object storage (S3-compatible):** Full JSON artifact (`media-intel/{creator_id}/{source_id}/timeline.v1.json`) and optional extracted PCM/keyframes with lifecycle TTL.
- **PostgreSQL metadata index:**
  - `media_timelines(id, creator_id, source_id, schema_version, duration_ms, is_vfr, has_audio, artifact_uri, reliability_score, created_at)`
  - `media_stage_runs(id, timeline_id, stage_name, provider, status, duration_ms, error_code, cost_usd, created_at)`
- Strict row-level tenant scoping by `creator_id` on every read/write.
