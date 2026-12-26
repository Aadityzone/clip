# Media Intelligence — Model Selection Report

**Owner:** Agent 1 — Media Intelligence Architect  
**Status:** Baseline selection for commercial v1 (all providers remain swappable behind `app/media_intel/providers.py`).

> **Note:** Prices, licenses, and hardware figures reflect general published characteristics as of selection time and must be re-verified against vendor terms before production procurement.

---

## 1. Speech Recognition (ASR)

| Option | Word Timestamps | Accuracy (EN / Multi) | Hardware / Runtime | License | Trade-offs |
| --- | --- | --- | --- | --- | --- |
| **`faster-whisper` (`large-v3-turbo` / `medium`)** *(Recommended Self-Hosted)* | Yes (DTW / attention) | High across podcasts, gaming & accents | GPU (4–8 GB VRAM) fast; CPU viable for shorter files | MIT | Best quality-to-cost at scale; no per-minute API fees; strong punctuation |
| **`sherpa-onnx` (Parakeet 0.6B / GigaAM v3)** | Yes | Very good EN; language-specific packs | Fast CPU inference (lightweight ONNX) | Apache-2.0 / per-model | Great for CPU-only workers & low latency; smaller language catalog |
| **Deepgram Nova-2/3 API** *(Recommended Managed Fallback)* | Yes (native) | Very high; strong noisy/stream handling | Cloud API (zero local GPU) | Commercial SaaS | Lowest engineering ops; per-minute cost adds up on 4–8h VODs |
| **OpenAI Whisper API** | Segment/word | High | Cloud API | Commercial SaaS | Simple, but higher cost & slower batch limits for long streams |

**Decision:** Primary self-hosted adapter = **`faster-whisper`**, secondary CPU-friendly adapter = **`sherpa-onnx`**, optional cloud fallback = **Deepgram-compatible API**. Default core pipeline runs without mandatory ML weights and emits `status: "unavailable"` when no ASR provider is configured.

---

## 2. Speaker Diarization

| Option | Overlapping Speech | Compute | License | Trade-offs |
| --- | --- | --- | --- | --- |
| **`pyannote.audio` (v3.1+)** *(Recommended Self-Hosted)* | Strong | GPU preferred | MIT code; gated HuggingFace weights | Industry standard open diarization; requires accepting model terms & HF token |
| **Deepgram Diarization (bundled w/ ASR)** | Good | Cloud API | Commercial SaaS | Zero extra pipeline latency when using cloud ASR |
| **Heuristic energy-only turn split** | None | CPU negligible | N/A | **Rejected** — fails on crosstalk and multi-speaker podcasts |

**Decision:** Keep diarization as a **separate swappable `DiarizationProvider`**. Record `speaker_id`, `confidence`, and `overlap: bool` per turn. When disabled/unavailable, transcripts retain `speaker_id = null` rather than fabricating speaker labels.

---

## 3. Audio Event Detection & Energy Profiling

| Option | Events Covered | Compute | License | Trade-offs |
| --- | --- | --- | --- | --- |
| **Deterministic FFmpeg PCM + RMS/dBFS Analyzer** *(Implemented Now)* | Speech/silence intervals, loudness spikes, dynamic range, peaks | Negligible (CPU) | Built-in | Zero external weights, 100% deterministic, exact timestamps; cannot distinguish laughter vs cheering |
| **BEATs / AST (Audio Spectrogram Transformer)** *(Recommended Next)* | Laughter, cheering, applause, shouting, screaming, music, gunshots | Light GPU / moderate CPU | MIT / Apache-2.0 (verify checkpoint) | High precision for AudioSet reaction events; runs cleanly on short 2–5s windows |
| **YAMNet (TF-Lite / ONNX)** | 521 AudioSet classes | Very light CPU | Apache-2.0 | Fast, easy to deploy, lower accuracy on overlapping game audio |

**Decision:** Ship deterministic **RMS/dBFS + adaptive silence/speech + spike detection** in v1 (implemented & tested now). Layer **`AST` / `BEATs`** via `AudioEventProvider` for semantic reaction labels (`laughter`, `cheering`, `shouting`, `music`).

---

## 4. Scene Change Detection & Frame Sampling

| Option | Accuracy | Speed | License | Trade-offs |
| --- | --- | --- | --- | --- |
| **FFmpeg `select='gt(scene,T)'` + `showinfo`** *(Implemented Now)* | Good for hard cuts & major transitions | Very fast (native C) | LGPL/GPL build | Zero extra Python deps; exact container PTS; misses subtle fades unless threshold lowered |
| **PySceneDetect (`AdaptiveDetector`)** | Stronger on pans/flashes/fades | Fast CPU | BSD-3-Clause | Great upgrade option for gaming/IRL streams with flashing effects |
| **TransNetV2** | Best on fades/dissolves | GPU preferred | MIT | Overkill for most creator podcasts & streams |

**Decision:** Ship native **FFmpeg scene detection + budgeted intelligent frame sampler** (scene-anchored + uniform fallback for static talking-head/podcast videos). Keep detector replaceable behind `scenes.py`.

---

## 5. Visual Understanding (Multimodal)

| Option | Strengths | Cost / Compute | Trade-offs |
| --- | --- | --- | --- |
| **Vision LLM (Gemini Flash / GPT-4o-mini / Claude Haiku)** on *sampled frames only* | OCR, game HUD states, reactions, on-screen text, complex context | Low per-image API cost (bounded by `max_visual_samples`) | Never send raw video frames continuously; only send scene-keyed / event-keyed frames |
| **Local VLM (`Qwen2.5-VL-7B` / `SigLIP`)** | Zero per-frame API cost, high privacy | Requires GPU (8–16 GB VRAM) | Ideal at scale for high-volume creators |

**Decision:** **Budget-first two-stage design**:
1. Deterministic scene detector + audio-spike events choose at most `max_visual_samples` candidate timestamps.
2. Only those frames are passed to the optional `VisualUnderstandingProvider`, preserving `frame_pts_ms`, `provider`, and `confidence`.

---

## 6. Cost & Performance Envelope (Design Targets)

- **Deterministic core (Metadata + PCM Audio + Energy + Scene Cuts + Keyframe Plan):** Runs locally on CPU at **many times real-time** with **$0 API cost**. (See [BENCHMARKS.md](file:///d:/Aaditya/Aaditya/clip/docs/media-intelligence/BENCHMARKS.md) for real measured timings on this machine.)
- **Optional ML stages:** Track `duration_ms`, `model_name`, and `estimated_cost_usd` inside `StageProvenance` once enabled so every job carries exact cost telemetry.
