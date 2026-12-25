# Clip Finder intelligence architecture proposal

Status: implementation draft; upstream adoption still needs Group 1 and Group 2 agreement  
Owner: Agent 3 — AI intelligence, ranking, RAG, and creator memory

## Agreed architecture decisions

1. Intelligence is an **internal worker stage** in the main processing pipeline. It is not a separate public API and does not redefine `POST /api/v1/ai/analyze`.
2. Group 1 and Group 2 pass opaque evidence IDs. Agent 3 resolves those IDs through an internal evidence repository. Evidence resolution is creator/project/source scoped and returns timestamped records with provenance.
3. Agent 3 owns the intelligence schema proposal. The designated database/infrastructure owner owns shared PostgreSQL migrations, extension enablement, credentials, and deployment/RLS policy. Agent 3 must submit migrations for review rather than apply shared migrations independently.

The repository now includes `media_timeline.v1` (Group 1) and `moment-discovery.v1` (Group 2) contracts. The contracts below are written to align with those names and fields. They remain a proposal for the respective owners to accept; implementation will use adapters and will not edit their contracts.

## Scope and boundary

The intelligence subsystem consumes transcript, speaker, audio, and visual evidence plus candidate intervals produced by upstream systems. It returns context-enriched, scored and ranked candidates. It does not ingest raw media, discover candidate intervals, or render video.

The repository now contains Group 1's `media_timeline.v1` and Group 2's `moment-discovery.v1` source contracts and candidate generator. It does not yet contain an internal job consumer or evidence/candidate resolver. `POST /api/v1/ai/analyze` remains a 501 placeholder; this proposal does not replace or redefine it.

## Proposed data flow

1. Upstream media/transcript systems persist immutable evidence records with source-relative timestamps and provenance.
2. Intelligence chunks transcript into overlapping, timestamp-preserving passages. Chunk boundaries follow sentence/turn boundaries where possible, with a configurable token cap.
3. An embedding adapter writes vectors tagged with provider, model, dimensions, and model revision. PostgreSQL stores source text, metadata, full-text search vectors, and embeddings through pgvector.
4. For each candidate, retrieval searches the same source for setup, explanation, callback, and payoff passages, and separately searches only the same creator's permitted history for preference evidence. Every retrieved passage carries its source IDs and timestamps.
5. A context evaluator decides whether the candidate is independently understandable and whether a wider interval is suggested. It can only cite retrieved evidence; uncertainty or absent evidence is explicit.
6. A calibrated dimension scorer emits separate quality dimensions and evidence. A ranking policy combines dimensions, confidence, and creator preference only when preference evidence is sufficient. Audience performance remains a separate outcome signal.
7. Human review outcomes and authorized performance observations are stored as distinct events. Periodic offline evaluation determines whether they justify changing a creator profile or ranking model.

## Exact upstream contracts required from Groups 1 and 2

### Group 1 — Media Intelligence / evidence publication

Group 1 emits the existing `MediaTimelineV1` (`schema_version = "media_timeline.v1"`) and publishes it behind an internal resolver. Agent 3 requires the timeline's `creator_id`, `project_id`, `source_id`, `metadata.duration_ms`, `transcript`, `speakers`, `audio_events`, `audio_energy`, `scene_boundaries`, `visual_observations`, `reliability`, and `stages` fields. Canonical time stays as Group 1 defines it: integer milliseconds on the normalized zero-based timeline; `source_pts_ms` remains provenance for media seeking. Agent 3 converts to seconds only in the Group 2 candidate adapter and returns supporting evidence in milliseconds.

Required resolver interface:

```python
class EvidenceRepository(Protocol):
    def get_timeline(
        self, *, creator_id: str, project_id: str, source_id: str
    ) -> MediaTimelineV1: ...

    def resolve_evidence(
        self, *, creator_id: str, project_id: str, source_id: str,
        evidence_refs: Sequence[str]
    ) -> Sequence[ResolvedEvidence]: ...
```

`ResolvedEvidence` has `evidence_id`, `modality` (`transcript`, `speaker`, `audio`, or `visual`), `start_ms`, `end_ms`, `payload` (the typed Group 1 record or safe text projection), `confidence`, and `provenance` (provider/model/version). A not-found, wrong-scope, or unsupported ID is a typed contract error, never an empty successful result. The resolver MUST enforce creator/project/source scope in the repository query, not after fetching unrestricted data. Agent 3 needs Group 1 to confirm the `creator_id` non-null requirement for personalized jobs and whether the resolver can address specific transcript/evidence IDs or only whole timelines.

### Group 2 — Moment Discovery / candidate publication

Group 2 emits the existing `DiscoveryResponse` (`contract_version = "moment-discovery.v1"`). Agent 3 consumes `source_id`, `candidates[*].candidate_id`, `start_sec`, `end_sec`, `candidate_type`, `seed_reference_ids`, `event_categories`, `transcript_span_ids`, `speaker_ids`, `audio_evidence[*].evidence_id`, `visual_evidence[*].evidence_id`, `narrative_evidence` arc IDs and setup/payoff span IDs, `discovery_confidence`, `context_requirements` including setup/payoff span IDs, and `generator_version`. Group 2's seconds are source-relative float seconds; Agent 3 validates candidate bounds against Group 1's duration and converts to integer milliseconds for persisted assessments.

The existing Group 2 request carries transcript/evidence content into candidate generation, but the response carries opaque IDs. At the worker boundary, Group 2 must publish an immutable candidate batch and its `DiscoveryResponse` under creator/project/source scope, and provide a repository lookup for candidate IDs. This can be implemented by the pipeline orchestrator plus a candidate store; Group 2 remains owner of the `moment-discovery.v1` shape. Agent 3 must not reconstruct missing candidate text from IDs. For candidate assessment, Agent 3 resolves `seed_reference_ids`, setup/payoff span IDs, transcript IDs, audio/visual IDs, and speaker IDs plus a bounded context retrieval window from the same source.

### Agent 3 output to the worker orchestrator and Group 4

Agent 3 returns an internal `intelligence-assessment.v1` batch. Each candidate item includes candidate/source IDs, bounds, per-dimension scores (nullable with reason), a general quality score, an optional creator-fit adjustment kept separate, confidence/uncertainty, evidence references with exact intervals, selection/rejection reasons, and scorer/retrieval/profile versions. Group 4 may use the accepted clip interval and evidence-backed edit hints, but must ignore unsupported score semantics and owns render-specific settings. The orchestrator persists the assessment and exposes it through the existing job result contract; Agent 3 adds no public endpoint.

All intelligence boundaries use stable errors `{code, message, retryable, request_id}`. Internal scope comes from authenticated worker/job context, not user-controlled IDs. IDs are opaque. Intervals are half-open. Missing modalities and stage statuses from Group 1 remain explicit.

### Contract agreement state

Repository inspection found Group 1's `MediaTimelineV1` and Group 2's `DiscoveryResponse` source files, but no owner sign-off mechanism or connected group threads are available here. This implementation keeps contracts in adapters and tests and does not modify either upstream schema. Group 1 must agree to the resolver and tenant identity requirements; Group 2/orchestrator must agree to immutable candidate publication/resolution and batch identity. These are integration blockers for end-to-end worker wiring, not blockers for building and testing the isolated intelligence package.

## Draft candidate contract (mapping to existing Group 2 schema)

Candidate generation owns interval discovery and supplies the existing `DiscoveryResponse` contract. The minimal mapping is:

```json
{
  "contract_version": "moment-discovery.v1",
  "source_id": "opaque-id",
  "candidates": [
    {
      "candidate_id": "opaque-id",
      "start_sec": 121.4,
      "end_sec": 164.8,
      "transcript_span_ids": ["opaque-id"],
      "audio_evidence": [{"evidence_id": "opaque-id"}],
      "visual_evidence": [{"evidence_id": "opaque-id"}]
    }
  ]
}
```

Evidence is referenced by opaque IDs through the Group 1 repository interface above. Transcript segments need text, source-relative interval (Group 1 milliseconds), speaker ID when known, and confidence/provenance. Speaker turns, audio events, and visual observations need typed intervals and provenance. Missing modalities are represented as absent, never inferred. Candidate and evidence resolution is tenant-scoped by creator, project, and source.

The intelligence response returns `contract_version`, candidate ID, `dimension_scores`, `overall_score`, `confidence`, `uncertainty_reasons`, `supporting_evidence` (evidence IDs and time spans), `selection_reasons`, and `rejection_reasons`. Scores are normalized to [0,1] with calibration/version metadata. No score is a claim of audience success.

Timestamp convention: floating-point seconds relative to source start, half-open intervals `[start_sec, end_sec)`. IDs are opaque strings. Errors should use a stable envelope `{code, message, retryable, request_id}`. Tenant identity is derived from authenticated job context, not trusted from arbitrary request data.

## Retrieval and storage design

PostgreSQL is the system of record. Proposed tables:

- `transcript_chunks`: creator/project/source IDs, source interval, text, speaker, language, provenance, confidence, `tsvector`, chunking version.
- `chunk_embeddings`: chunk ID, embedding provider/model/revision, dimension, vector, created time. Keep model identity explicit; never compare vectors across incompatible models.
- `candidate_assessments`: candidate ID and assessment version, each dimension, aggregate, confidence, evidence references, reasons, scorer version.
- `creator_preference_events`: creator ID, candidate ID, approval/rejection/edit event, event source, timestamp, optional reason; immutable event log.
- `creator_preference_profiles`: creator ID, profile version, explicitly derived preferences, evidence count, confidence, and source event watermark.
- `clip_performance_observations`: creator/clip/platform IDs, metric name/value, observation time, publication age, platform, source and authorization metadata. Do not mix these with preference events.

Every tenant-owned table includes `creator_id`; queries always filter by creator and project/source scope. Add database row-level security when application database roles support it. Embeddings are partitioned or indexed with tenant metadata only after measurement. Start with exact nearest-neighbor search for small corpora and retrieval evaluation; add pgvector HNSW when scale and latency measurements warrant its memory/build cost. Combine PostgreSQL full-text search (lexical identifiers, names, exact phrases) and vector retrieval with reciprocal-rank fusion, then optionally rerank a bounded candidate set. Retrieval quality is measured on labeled queries before enabling approximate search.

Chunking preserves original segment IDs and timestamps. Prefer 20–60 second conversational windows with overlap and sentence/turn boundaries; this is a starting hypothesis for evaluation, not a quality claim. Store both source segments and chunk text so retrieved context can be reconstructed exactly. Metadata filters (creator, source, language, speaker, time range, evidence type) apply before returning content to the evaluator.

## Model and algorithm options

| Role | Option | Strengths | Costs/limitations | Proposed evaluation path |
|---|---|---|---|---|
| Embeddings | Existing Group 2 `sentence-transformers/all-MiniLM-L6-v2` | Apache-2.0 model card; 384 dimensions; small local sentence/short-paragraph encoder already behind Group 2's optional adapter. No per-token API fee. | Model card says inputs beyond 256 word pieces are truncated; English model; local runtime and model weights required. Candidate-topic segmentation use does not prove long-context RAG quality. | Reuse only as a baseline adapter, chunk inputs accordingly, and compare retrieval recall/nDCG against BGE-M3 and hosted embeddings. |
| Embeddings | BAAI BGE-M3, self-hosted | MIT model card; dense, sparse, and multi-vector modes; 100+ languages; up to 8,192 tokens. No per-token API fee, but requires compute, hosting, and license/model operations. | Must benchmark retrieval on conversational transcripts and manage serving capacity. Model-card benchmark claims are not Clip Finder evidence. | Compare dense and hybrid retrieval recall@k, nDCG@k, latency, and cost on the labeled corpus. |
| Embeddings | OpenAI `text-embedding-3-small` | Hosted, simple adapter; documented $0.02 per 1M input tokens; 1,536 default dimensions and 8,192 max input. | External provider/data processing, rate limits, recurring API cost; text only. | Use as hosted baseline; redact or avoid sensitive text where creator policy requires. |
| Embeddings | OpenAI `text-embedding-3-large` | Higher published MTEB result than small in provider docs; configurable dimensions. | Published cost $0.13 per 1M tokens; more dimensions and larger storage; MTEB result does not establish clip-context quality. | Test only if small/local baseline misses retrieval targets. |
| Reranking | Cohere Rerank v5 Fast/Pro | Hosted text reranker; documented 32k context and multilingual support; plugs into existing retrieval. | Proprietary external API, usage-priced searches, text-only and provider dependency. Current public pricing should be checked before launch. | Compare against no-rerank baseline and local cross-encoder on context retrieval nDCG and cost. |
| Candidate assessment | Deterministic feature scorer plus optional provider-neutral structured evaluator | Explainable dimension scores, evidence requirements, replaceable provider. | Heuristic weights need labeled data; LLM judgments can be inconsistent and must not invent evidence. | Human-labeled calibration set, inter-rater agreement, reliability, and ablations. |

No provider is selected in this proposal. Keep protocols such as `EmbeddingProvider` and `Reranker` behind adapters, persist model/version tags, and allow local-only operation. Model choice requires representative tests and privacy review.

## Ranking methodology

Keep these dimensions independently visible: hook strength, emotional impact, entertainment value, story completeness, context independence, surprise/novelty, visual interest, audio quality, audience relevance, and creator preference fit. Each dimension is scored 0–1 with a rubric, evidence references, confidence, and missing-evidence state. Unsupported dimensions are `null` with a reason, rather than assigned a neutral-looking value.

For initial ranking, use a versioned weighted sum over available general-quality dimensions, with explicit coverage normalization and a penalty for low context independence/completeness. Creator fit is a separate bounded adjustment that is disabled below an evidence threshold. Never use performance as a hidden quality feature. The report exposes each component and weight. Weights are provisional until annotated evaluation; no target quality number is asserted here.

The evaluator should not infer that similar text is entertaining. Semantic retrieval supplies context, not quality. Evidence claims must point to transcript or event IDs and time ranges. If context cannot be retrieved, lower confidence and flag the candidate for review.

## Creator memory and performance learning

Preference learning uses explicit approvals/rejections, edits, preferred durations, and framing/edit settings as labeled preference events. It uses an event log and versioned derived profile so updates are reproducible and reversible. Approval is preference evidence, not audience-success evidence. Rejection without a reason is weak preference evidence; an edited interval can inform duration/framing preferences only after validating the edit source.

Performance observations are separate, platform-specific and time-indexed. Store views, watch time, retention, shares, comments, and engagement only when supplied by authorized integrations. Normalize against platform, creator baseline, audience size where available, publication age, and distribution exposure. Prefer mature/cohort-normalized outcomes and multiple metrics; downweight sparse/noisy observations. Do not synthesize missing metrics.

Cold-start behavior uses the general ranking policy and makes personalization confidence zero/low until enough creator evidence exists. Start adaptive ranking with offline learning-to-rank (e.g. pairwise logistic/gradient-boosted ranking) on creator-scoped preference labels, creator-disjoint validation, and calibration checks. Do not automatically update production weights from raw feedback. Require minimum evidence, drift checks, offline acceptance, versioned rollout, and rollback. Controlled experiments can compare ranking variants only after the product can capture impressions and outcomes without selection bias.

Cross-creator learning is a later phase. It may use aggregated, de-identified statistics or models trained only with an explicit privacy policy and leakage tests. Raw transcripts, embeddings, candidate evidence, and profile events never cross creator scope. No cross-creator feature is part of the initial design.

## Failure, privacy, and performance

- Retrieval/provider failures are stage-scoped and retryable only for transient errors. Keep the candidate and evidence IDs so reruns are idempotent.
- Model timeouts or malformed outputs produce an explicit assessment failure/uncertainty, not fabricated scores.
- Database writes use transaction boundaries; derived profiles can be rebuilt from event logs.
- Store only data required for retrieval and learning, enforce retention/deletion propagation for source text, vectors, and derived profiles, encrypt service/database traffic and storage, and audit profile/performance access.
- Apply creator filters inside SQL transactions and test cross-tenant isolation. Do not let retrieved data from one creator enter another creator's model prompt.
- Latency and cost estimates are intentionally deferred until corpus scale, provider choice, and target job throughput are known. Measure embedding tokens, retrieval latency/recall, rerank calls, assessment tokens, memory, and GPU/CPU time per source.

## Evaluation plan

Create a licensed, consented, representative benchmark spanning gaming/live, podcasts/interviews, reactions/IRL, educational, and other conversational content. Annotate candidate intervals and context needs with multiple reviewers; record disagreement rather than collapsing it. Maintain source-level splits so clips from one video do not leak across train/test. Include a creator-disjoint test split for personalization.

Measure:

- Retrieval: Recall@k, MRR, nDCG@k for setup/payoff/context evidence; exact lexical recall for names and phrases.
- Context: independent-understandability and missing-context labels, with reviewer agreement and calibration.
- Ranking: pairwise preference accuracy, NDCG@k, dimension-wise calibration, coverage, and subgroup results by content category.
- Personalization: creator-disjoint offline ranking lift over the unpersonalized baseline; cold-start quality; ablations separating preference and performance features.
- Performance learning: outcome prediction/calibration by platform and post age, plus controlled online lift only after valid exposure logging exists.
- Operations: cost and processing time per source minute, failure/retry rates, retrieval p50/p95, and model/provider usage.

The current repository contains no representative videos, labels, analytics, database migrations, or model integration. Therefore this proposal makes no quality, cost-per-video, or performance-improvement claim.

## Research references

- pgvector README: exact search is default; HNSW trades memory/build time for speed-recall behavior; IVFFlat is more compact/faster to build with a different speed-recall tradeoff. [pgvector](https://github.com/pgvector/pgvector)
- BGE-M3 model card: MIT license, dense/sparse/multi-vector retrieval, multilingual support and 8,192-token sequence length. These are model-card specifications, not independent validation for this use case. [BAAI/bge-m3](https://huggingface.co/BAAI/bge-m3)
- Existing Group 2 MiniLM model card: Apache-2.0, 384-dimensional embeddings, and its input truncation behavior. [all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)
- OpenAI embedding docs: model dimensions, maximum input, and current published prices for `text-embedding-3-small` and `text-embedding-3-large`. [Embedding model page](https://developers.openai.com/api/docs/models/text-embedding-3-small), [embedding guide](https://developers.openai.com/api/docs/guides/embeddings)
- Cohere Rerank docs: v5 Pro/Fast capabilities, 32k context, multilingual support, and proprietary architecture. [Cohere Rerank docs](https://docs.cohere.com/docs/rerank)

## Dependencies and integration risks

1. **Group 1 resolver and creator identity:** `MediaTimelineV1.creator_id` is optional today. Personalized memory requires trusted creator identity in worker context. Without it, run unpersonalized assessment only and persist no creator profile data.
2. **Group 2 candidate publication:** `DiscoveryResponse` is a value schema, not persistence/resolution. The orchestrator needs an immutable batch store and stable candidate IDs across retries. Until then the in-process adapter can consume the response but worker recovery cannot re-resolve candidate batches.
3. **Time units:** Group 1 uses integer ms; Group 2 uses float seconds. Conversion and bounds checks are required at the adapter. Avoid rounding until the final persisted representation.
4. **Evidence ID namespace:** Group 2 currently creates scene IDs as `scene-{index}` and timeline event IDs directly. The resolver must scope those IDs by source and reject collisions/foreign-source resolution.
5. **No Agent 3 model configured:** Group 2 has an optional SentenceTransformers adapter for topic segmentation, but it is not an Agent 3 RAG index or structured quality evaluator. No Agent 3 retrieval embedding or semantic assessment provider is selected/configured. Production semantic assessment must return explicit unavailable/failure status when no provider exists; deterministic audio, context, and completeness features remain separately labeled and cannot imply semantic understanding.
6. **PostgreSQL deployment:** pgvector extension availability, migration ownership, RLS roles, and connection pool settings require infra owner confirmation. Agent 3 will provide SQL proposal and repository code only.
7. **No representative labels or performance analytics:** Ranking weights and creator learning cannot be called validated until the benchmark and authorized metrics exist. Cold-start general ranking remains the fallback.

## Implementation boundary while agreement is pending

Agent 3 implemented its package, versioned internal schemas, adapters, provider protocols, database schema proposal, ranking logic, and tests using mocked resolver/provider boundaries. Do not modify Group 1/2 contracts, shared migrations, public routes, or orchestrator wiring until their owners accept the contracts above.

## Implementation delivered in the Agent 3 package

- `app/intelligence/adapters.py` maps existing Group 1/2 contracts to the internal `intelligence-assessment.v1` request without editing upstream models.
- `chunking.py`, `providers.py`, `retrieval.py`, and `postgres.py` provide timestamp-preserving transcript chunks, replaceable embeddings, tenant-scoped evidence/retrieval protocols, reciprocal-rank fusion, pgvector persistence, full-text retrieval, creator memory event storage, and assessment persistence.
- `ranking.py` only scores low-confidence structural proxies supported by current inputs. Hook, emotion, entertainment, novelty, audio quality, and audience relevance remain explicitly unscored until a configured evaluator and representative labels exist. Creator-fit is separate from the general quality score and only changes ranking after at least three creator preference events.
- `memory.py` keeps preference events/profile logic separate from authorized performance observations. Views are not used as a quality signal. Performance summaries are platform scoped and report supplied publication-age/exposure context rather than claiming cohort normalization.
- `evaluation.py` implements label-driven NDCG@k, pairwise preference accuracy, and dimension MAE. Empty benchmark input returns `null` metrics; no fixture is presented as representative performance data.
- `intelligence-db-schema-proposal.sql` is a proposal for the infrastructure owner; it is not a shared migration and has not been applied.
- Unit tests use mock evidence/retrieval boundaries. They do not fabricate production model outputs or analytics.

The stage can perform same-source lexical context retrieval without embeddings. Dense retrieval requires an explicitly injected embedding provider. No embedding or semantic assessment provider is enabled by default. This is a working internal subsystem baseline, not a validated entertainment-quality model.

No Group 1 or Group 2 owner sign-off is recorded yet. The current repo has queue submission/outbox code but no job consumer/worker pipeline to call this stage, and no shared evidence/candidate resolver implementation. Wiring into the worker therefore remains pending those integration dependencies. The Agent 3 package remains independently callable in-process and unit-tested against mock boundary implementations.
