# Moment Discovery contract compatibility report

**Review basis:** Agent 2 branch `agent2-moment-discovery-quality`, based on `a49f40baa02cda9892abeafd5d242a0abc7497b5`, against Agent 1 `media_timeline.v1`, Agent 3 `intelligence-assessment.v1` adapter/stage, and Agent 4 rendering/job implementation. Compatibility changes and this report are committed in `502079d`. No shared contracts or other agent files were changed.

## Recommendation

**NEEDS CHANGES before end-to-end integration.** The source timeline adapter and candidate shape are understandable, and Agent 3 has an explicit adapter for most fields. The discovery result has no first-class batch/run ID or persistence contract; response-level evidence availability is dropped by Agent 3's adapter; and a narrative `arc_id` is included in `seed_reference_ids`, which Agent 3 currently tries to resolve as if it were a stored evidence ID. These require integration decisions or adapter handling before the worker can reliably persist and assess discovery batches. This recommendation does not require a discovery algorithm change.

## Verification performed

From `services/ai`, ran:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_moment_discovery.py tests/test_moment_discovery_pipeline_integration.py -q -p no:cacheprovider --basetemp .tmp-integration-compat
```

The contract and timeline tests cover actual `MediaTimelineV1` objects built with Agent 1's schema, duration overflows, audio `signal_basis`, and repeatable candidate IDs under unrelated evidence and seed-order changes. Final focused result: **21 passed in 4.34s**. Ruff passed on discovery and both focused test files. Strict mypy passed on `app/discovery` (5 source files).

## Input requirements

The public adapter is `discover_from_timeline(MediaTimelineV1, ...)`. Its effective inputs from `media_timeline.v1` are:

| Timeline field | Use in Moment Discovery |
| --- | --- |
| `project_id`, `source_id`, `creator_id` | Project/source identity is copied into discovery output where applicable. `creator_id` is not on `DiscoveryResponse`; Agent 3's adapter reads it from the original timeline. |
| `metadata.duration_ms` | Defines source duration, converted to seconds for validation and candidate bounds. |
| `metadata.has_audio`, `metadata.has_video` | Used to distinguish unavailable media modalities from empty analysis results. |
| `transcript[].segment_id`, `start_ms`, `end_ms`, `text`, `speaker_id` | Non-empty, positive-duration transcript segments become spans; milliseconds are converted to source-relative seconds. Segment IDs and speaker IDs are retained. |
| `speakers` | Only list presence is inspected to report diarization availability; speaker-turn timing and confidence are not consumed. |
| `audio_events[].event_id`, `kind`, `start_ms`, `end_ms`, `confidence`, `provider`, `signal_basis` | `loudness_spike` is `surprise` only when `signal_basis=ml_classifier`; otherwise it is `audio_energy_spike`. Laughter/cheering/applause/shouting receive semantic event categories only for ML-classified events; non-ML events are retained as `audio_energy_spike`. Provider/version and signal basis are copied to candidate evidence. Unsupported kinds do not create event seeds. |
| `audio_summary`, `audio_energy`, `audio_events` | Presence is used to report audio analysis availability; summary/energy values are not candidate features. |
| `scene_boundaries[].scene_index`, `start_ms`, `end_ms`, `transition_score`, `detector` | Positive-duration scenes become visual event evidence. A derived reference ID `scene-{scene_index}` is generated. |
| `visual_observations[]` `pts_ms`, `summary`, `tags`, `on_screen_text`, `confidence`, `provider` | Each observation becomes point evidence. Recognized tags map to categories; otherwise it is `visual_event`. Summary and on-screen text are joined into evidence details. Reference IDs use the observation's list index and category. |
| `reliability.av_start_skew_ms`, `is_vfr`, `warnings`, `has_missing_transcript`, `has_missing_diarization`, `has_missing_visual_observations` | Used to expose availability and boundary/timestamp warnings. Missing evidence is represented as unknown/unavailable/partial status, not proof that an event did not occur. `has_missing_audio` is not directly read; audio presence uses metadata and stage/output presence. |
| `stages` | Reads status for `asr`, `audio_energy`, `audio_events_ml`, `diarization`, `scenes`, and `visual` when constructing availability. |

Not consumed as candidate content: `transcript[].words`, transcript language/confidence/source PTS, `speakers[]` details, audio intensity/signal basis/source PTS, sampled frame specs, and source PTS fields generally. Discovery uses normalized timeline timestamps (`start_ms`, `end_ms`, or observation `pts_ms`), not `source_pts_ms`.

## Output requirements

`moment-discovery.v1` returns a `DiscoveryResponse` with:

- `contract_version`, `source_id`, `generator_version`.
- `candidates[]` in chronological output order, each containing:
  - `candidate_id`, `proposal_index`, `source_id`.
  - `start_sec`, `end_sec` in source-relative seconds; conceptual interval convention is half-open `[start_sec, end_sec)`.
  - `candidate_type`, `event_categories`, nullable `discovery_confidence`.
  - `seed_reference_ids`, `transcript_span_ids`, `speaker_ids`.
  - `audio_evidence[]` and `visual_evidence[]`: evidence ID, modality, category, detector, detector version, nullable confidence, and optional details. These attached objects do not repeat evidence timestamps; resolve timestamps from the timeline/evidence store by reference ID.
  - `narrative_evidence[]`: arc ID/category, setup and payoff transcript IDs, provider/model, nullable confidence.
  - `context_requirements`: prior/following context flags, standalone hint, setup/payoff span IDs, and boundary warnings.
- Response-level `evidence_availability`, `timeline_warnings`, and nullable `semantic_provider` / `narrative_provider`.

## Exact Agent 3 candidate input schema

The committed Agent 3 `CandidateInput` consumed by `adapt_discovery` has these fields:

| Field | Type / meaning |
| --- | --- |
| `candidate_id`, `source_id` | Required non-empty strings. |
| `start_sec`, `end_sec` | Source-relative seconds; start is non-negative, end positive, and must be greater than start. |
| `candidate_type` | String describing the discovery proposal type. |
| `seed_reference_ids`, `event_categories`, `transcript_span_ids`, `speaker_ids` | String arrays; defaults are empty. |
| `narrative_evidence` | Array of `{arc_id, category, setup_span_ids, payoff_span_ids, provider, model, confidence?}`. Confidence is nullable in `[0,1]`. |
| `evidence_refs` | Array of `{evidence_id, modality}` where modality is `transcript`, `speaker`, `audio`, or `visual`. |
| `discovery_confidence` | Nullable float in `[0,1]`; not a rank. |
| `needs_prior_context`, `needs_following_context`, `standalone_likely` | Boolean context hints. |
| `setup_span_ids`, `payoff_span_ids`, `boundary_warnings` | String arrays. |
| `generator_version` | Required non-empty string. |

Agent 3 wraps these in `IntelligenceRequest`: `contract_version=intelligence-assessment.v1`, nullable `creator_id`, required `project_id` and `source_id`, `source_duration_ms`, and `candidates[]`. The adapter fills `evidence_refs` from candidate audio and visual evidence IDs plus transcript and speaker IDs. It passes narrative evidence separately and also passes seed references.

Discovery carries additional provenance in `CandidateEvidence`: evidence ID, modality, category, detector, detector version, `signal_basis`, nullable detector confidence, and details. Agent 3's `EvidenceReference` retains only evidence ID and modality at request adaptation time; ranking needs the scoped evidence repository to resolve the full timeline record. Agent 3's current `SupportingEvidence` output carries ID, modality, start/end milliseconds, and optional transcript excerpt, but no detector, detector version, signal basis, or detector confidence.

Fields potentially needed for ranking and explainability but absent from `CandidateInput` itself are per-evidence timestamps and provenance/confidence, response-level evidence availability and timeline warnings, semantic/narrative provider IDs, and a batch/timeline revision identifier. The existing adapter drops response-level availability/warnings/provider IDs. Retrieval can rehydrate some evidence details from the original timeline, but that requirement and provenance preservation are not expressed by `CandidateInput`.

`discovery_confidence` is not a quality score and may be null. `proposal_index` is only a response-local proposal ordering/index for recall-at-K evaluation; it is not a rank and is not an ID. `EvidenceAvailability` values are strings in the implementation rather than a closed enum, so consumers should preserve unknown values.

## Evidence and timestamp semantics

- Timeline times are milliseconds from the normalized source timeline. Discovery converts them to seconds. `source_pts_ms` remains available only on the original Agent 1 timeline and is not copied into candidate output.
- Transcript references identify `TranscriptSegment.segment_id`. Audio references use `AudioEvent.event_id`. Scene and visual point references are synthesized by the adapter (`scene-{scene_index}` and `visual-observation-{array-index}-{category}`), rather than supplied as stable IDs by Agent 1.
- Speaker references are speaker IDs, not time-bearing evidence records.
- A point visual observation has equal start/end internally and is attached to intervals inclusively at the endpoint in the current discovery implementation. Candidate intervals themselves are non-zero duration. The consumer should treat the candidate's interval as the proposed edit bounds, not reconstruct point evidence timing from the candidate bounds.
- Both direct `DiscoveryRequest` validation and the timeline adapter clamp end overflows up to 100 ms. The adapter emits `timestamp_clamped_rounding_overflow` warnings; direct request validation currently normalizes without a response warning.
- Missing/failed/partial modality status is response-level. It is important metadata for assessment and audit. Agent 3's current adapter drops `evidence_availability`, timeline warnings, and semantic/narrative provider IDs from `IntelligenceRequest`; they need to remain attached to the batch/job or be explicitly added to an agreed future envelope.

## Stable ID strategy

`candidate_id` is `cand_` plus the first 20 hexadecimal characters of SHA-256 over a string containing `source_id`, start and end rounded to two decimal places, sorted event categories, sorted seed reference IDs, and `GENERATOR_VERSION` (`moment-discovery/0.2.0`). For identical normalized source input and identical generator/provider outputs, a retry produces the same candidate ID. The hash is independent of `proposal_index` and candidate array position.

Focused tests execute the same request twice and then add an unrelated event before the target event. The target candidate ID remains equal while its response-local `proposal_index` changes, demonstrating that unrelated seed addition/order does not affect ID for this event-backed candidate.

Stability is conditional, not universal. A changed source ID, candidate boundary beyond the two-decimal normalization, category, seed/reference set, or generator version changes the ID. Provider-supplied narrative arcs also influence IDs through arc/span references. Reference IDs derived from visual-observation array indices can change when that array is reordered. The current ID does not include an explicit timeline revision/content hash, creator/project ID, model/provider version, or discovery batch ID. Two proposals with the same hashed fields collide intentionally into the same deterministic key even if their candidate types differ, because candidate type itself is not in the hash input. Consumers must not assume IDs identify a run or preserve an audit snapshot by themselves.

## Candidate batch identification and storage

Moment Discovery currently returns one in-memory response per source and has no `batch_id`, `job_id`, attempt, created-at, input timeline revision, or persisted candidate table/repository. Therefore it does **not** currently define how a candidate batch is identified or stored. `source_id` identifies the source only; `candidate_id` identifies a deterministic proposal only.

Agent 4's job foundation supplies a durable `job_id` and per-stage attempt records, which can identify workflow execution operationally. Agent 3's persistence stores candidate assessments keyed by creator/source/candidate/assessment version; it does not persist a discovery batch or the complete original discovery response. A contract owner must decide whether discovery output is stored as an immutable job-stage artifact keyed by `(creator_id, project_id, source_id, job_id, stage_attempt)` or in a dedicated candidate-batch record, how retries/upserts behave, and which timeline/provider versions are attached. Until decided, retry-safe candidate persistence and audit lineage are underspecified.

## Agent 3 consumption

Agent 3's `adapt_discovery(timeline, discovery)` maps candidate fields into `CandidateInput` as follows:

| Discovery output | Agent 3 field |
| --- | --- |
| `candidate_id`, `source_id`, bounds, `candidate_type`, `event_categories`, `discovery_confidence`, `generator_version` | Same-named `CandidateInput` fields |
| `seed_reference_ids`, `transcript_span_ids`, `speaker_ids` | Same-named arrays |
| `audio_evidence[].evidence_id`, `visual_evidence[].evidence_id` | `evidence_refs` with modality `audio` or `visual` |
| `transcript_span_ids`, `speaker_ids` | Additional `evidence_refs` with modality `transcript` or `speaker` |
| `narrative_evidence[]` | `CandidateNarrativeEvidence[]` |
| `context_requirements` flags, setup/payoff IDs, warnings | Flattened `needs_prior_context`, `needs_following_context`, `standalone_likely`, setup/payoff IDs, `boundary_warnings` |
| Timeline project/source/creator/duration | `IntelligenceRequest.project_id`, `source_id`, `creator_id`, `source_duration_ms` |

Agent 3 needs candidates plus an evidence repository able to resolve every supplied reference within creator/project/source scope, including transcript segments, speakers, audio events, and the discovery-generated visual/scene IDs. The `arc_id` issue is concrete: narrative candidates include the arc ID in `seed_reference_ids`; Agent 3 adds every seed reference to evidence resolution. An arc ID is provider provenance, not a `media_timeline.v1` evidence object, so it can cause `EvidenceResolutionError` unless repository resolution has an agreed narrative-arc record or the adapter/resolver treats it as metadata rather than evidence. The current adapter does not provide a distinct evidence-reference modality for narrative arcs.

Agent 3 also needs the response-level availability/warnings/provider metadata for uncertainty accounting, but its present adapter does not pass those fields. It needs an agreed batch envelope carrying them alongside `IntelligenceRequest`.

## Agent 4 downstream rendering input

Agent 4's renderer consumes `source_path`, `output_path`, and a `RenderSpec` with exact `start_ms`, `end_ms`, width, height, frame rate, background, captions (word text/start/end/speaker), words-per-line, and color look. It does not consume discovery candidates or intelligence scores directly.

Before rendering, downstream intelligence/orchestration must provide an explicit chosen/approved candidate identity and its final source-relative bounds, converted to integer milliseconds; the authorized staged source asset/path; output destination; render preset/style; and caption word timings (from the source timeline or a selected caption source). It should retain `candidate_id`, `source_id`, `job_id`, creator scope, the corresponding assessment/selection reason, and any edited final bounds for lineage. Agent 3 returns assessments with candidate/source IDs, millisecond bounds, dimension/overall/ranking scores, confidence, uncertainty and supporting evidence, selection/rejection reasons, and scorer/retrieval/profile versions. It does not return an explicit render request, source path, output path, render preset, captions, or an authoritative `selected` flag. A downstream selection/approval-to-render DTO and ownership point remain to be agreed; rendering must not treat a high `ranking_score` alone as implicit approval unless the product contract explicitly says so.

## Missing integration decisions

1. Define an immutable discovery batch ID and persistence/attempt/retry rules, including job and timeline revision linkage.
2. Preserve response-level evidence availability, warnings, and provider provenance through Agent 3 assessment and storage.
3. Define resolution semantics for `seed_reference_ids`, especially narrative arc IDs and generated visual/scene IDs; confirm IDs remain stable under timeline serialization/reordering.
4. Agree whether boundaries are rounded to milliseconds at the Agent 3/4 handoff and how source-relative normalized time maps to FFmpeg seek time for VFR media.
5. Define explicit downstream selection/approval and render-request fields, source asset authorization/path lookup, output destination, preset, and caption timing ownership.
6. State whether edited bounds create a new render revision linked to the original candidate and assessment.
7. For explainable ranking, agree whether Agent 3's evidence repository is the authoritative source for per-evidence start/end, category, detector/version, signal basis, and confidence, or whether an evidence-detail list must be included in an agreed candidate/request DTO. The current `CandidateInput.evidence_refs` carries only ID and modality, while `SupportingEvidence` does not include signal basis or detector provenance.
8. Agree how non-semantic `audio_energy_spike` evidence affects ranking dimensions so RMS and VAD signals cannot silently count as semantic surprise or reaction evidence.

Until these decisions are recorded and the reference resolver is checked against actual timeline evidence, recommendation remains **NEEDS CHANGES** for production integration.
