# Agent 3 intelligence to render handoff proposal

**Status:** Proposed contract for review. It does not change Agent 1, Agent 2, or Agent 4 contracts. No shared migration or pipeline wiring is included.

## 1. Contract versions and ownership

This proposal adds three internal artifacts:

| Contract | Owner | Purpose |
| --- | --- | --- |
| `intelligence-ranking.v1` | Agent 3 | Exact ranked assessment batch, with stable order and score provenance. |
| `render-selection.v1` | Agent 3 / authorized decision actor | One explicit `accepted`, `rejected`, or `review` decision per candidate. |
| `render-handoff.v1` | Agent 3 adapter / orchestrator | A render spec for accepted candidates only, with identity, evidence, decision, bounds, and creator settings. |

Agent 2's immutable `moment-discovery.v1` remains the candidate source. Agent 3 references it and does not rewrite it. Agent 4 validates the handoff and remains responsible for render execution. Opaque IDs and ranking scores are not authorization.

## 2. Ranking output consumed downstream

`intelligence-ranking.v1` is the exact Agent 3 ranking output. It contains all assessments, in deterministic rank order. `rank` is one-based and unique within this artifact. A null `ranking_score` sorts after scored candidates; ties use descending confidence then ascending candidate ID. It is a recommendation ordering only.

Each assessment contains the candidate ID and source ID; exact source-relative millisecond bounds copied from the candidate; nullable overall and ranking scores; confidence; dimension scores; uncertainty reasons; evidence references; and scorer, retrieval, and preference-profile versions. Ranking batch provenance includes refs to the immutable discovery and timeline artifacts and the assessment timestamp.

No downstream consumer should infer an accepted selection from rank, score, rank position, or absence of rejection. Scores may be null when evidence or a provider is unavailable.

## 3. Selection states and authorization

Each candidate receives one state:

- `accepted`: authorized for rendering only when `decision_basis` is `creator_approval`, `operator_approval`, or `approved_policy`, and the decision has an actor or policy identity, timestamp, and reason. An `approved_policy` must name an owner-approved, versioned policy; until one is approved, that basis is invalid.
- `rejected`: explicitly declined. It is never renderable. Preserve the reason and feedback event when applicable.
- `review`: unresolved, uncertain, or awaiting a human decision. It is never renderable.

The state describes the final selection decision, not model confidence. A candidate without explicit accepted authorization defaults to `review`, regardless of score. A creator's explicit rejection cannot be overridden by ranking. If a creator explicitly approves a candidate, missing evidence still blocks automatic handoff where that evidence is a render safety prerequisite; the decision remains recorded, and handoff status is blocked pending resolution.

## 4. Render handoff shape

The handoff contains only candidates with an `accepted` selection. It carries these required fields:

* candidate ID, source ID, and immutable candidate batch reference;
* selected `start_ms` and `end_ms` in normalized source-relative time, half-open `[start_ms, end_ms)`;
* relevant evidence references, each preserving ID, modality, and evidence artifact reference where available;
* the selection decision and its actor/policy provenance;
* assessment/ranking references for audit;
* creator-authorized framing and caption preferences, plus caption evidence refs/timings when captions are enabled.

Selected bounds must equal the candidate bounds in v1. Edited bounds require a separately versioned, explicit edit decision and are out of scope for this proposal. Agent 4 must confirm it can map normalized timestamps to source seeks. VFR or nonzero offset sources stay blocked until a verified time-map reference is supplied and supported by the renderer.

## 5. Example JSON

This example shows all three artifacts. The accepted decision is illustrative and only constitutes authorization if the actor approval is real and recorded by the trusted orchestration boundary.

```json
{
  "ranking": {
    "schema_version": "intelligence-ranking.v1",
    "ranking_id": "rank-batch-82",
    "creator_id": "creator-12",
    "project_id": "project-7",
    "source_id": "source-41",
    "candidate_batch_ref": "artifact:discovery-88",
    "timeline_ref": "artifact:timeline-53",
    "assessed_at": "2026-12-26T08:30:00Z",
    "assessments": [{
      "candidate_id": "cand-a1",
      "source_id": "source-41",
      "rank": 1,
      "start_ms": 12000,
      "end_ms": 42000,
      "overall_score": 0.74,
      "ranking_score": 0.77,
      "confidence": 0.68,
      "dimension_scores": [{
        "dimension": "context_independence",
        "value": 0.8,
        "confidence": 0.3,
        "method": "evidence-baseline/0.1.0",
        "reason": "Discovery context proxy",
        "evidence_ids": ["segment-4"]
      }],
      "uncertainty_reasons": ["Visual understanding unavailable"],
      "evidence_refs": [
        {"evidence_id": "segment-4", "modality": "transcript", "artifact_ref": "artifact:timeline-53"},
        {"evidence_id": "audio-9", "modality": "audio", "artifact_ref": "artifact:timeline-53"}
      ],
      "scorer_version": "evidence-baseline/0.1.0",
      "retrieval_version": "hybrid-rag-contract/0.1.0",
      "profile_version": "preference-profile/0.1.0:event-73"
    }]
  },
  "selection": {
    "schema_version": "render-selection.v1",
    "selection_id": "selection-19",
    "ranking_ref": "artifact:rank-batch-82",
    "candidate_batch_ref": "artifact:discovery-88",
    "creator_id": "creator-12",
    "project_id": "project-7",
    "source_id": "source-41",
    "decisions": [{
      "candidate_id": "cand-a1",
      "state": "accepted",
      "decision_basis": "creator_approval",
      "actor_id": "creator-12",
      "decided_at": "2026-12-26T08:45:00Z",
      "reason_codes": ["creator_selected"],
      "feedback_event_id": "event-73"
    }]
  },
  "handoff": {
    "schema_version": "render-handoff.v1",
    "selection_ref": "artifact:selection-19",
    "ranking_ref": "artifact:rank-batch-82",
    "candidate_batch_ref": "artifact:discovery-88",
    "creator_id": "creator-12",
    "project_id": "project-7",
    "source_id": "source-41",
    "render_specs": [{
      "candidate_id": "cand-a1",
      "source_id": "source-41",
      "selected_start_ms": 12000,
      "selected_end_ms": 42000,
      "evidence_refs": [
        {"evidence_id": "segment-4", "modality": "transcript", "artifact_ref": "artifact:timeline-53"},
        {"evidence_id": "audio-9", "modality": "audio", "artifact_ref": "artifact:timeline-53"}
      ],
      "selection": {
        "state": "accepted",
        "decision_basis": "creator_approval",
        "actor_id": "creator-12",
        "decided_at": "2026-12-26T08:45:00Z",
        "reason_codes": ["creator_selected"],
        "feedback_event_id": "event-73"
      },
      "framing": {"aspect_ratio": "9:16", "fit_mode": "blur", "width": 1080, "height": 1920, "frame_rate": 30},
      "captions": {"enabled": true, "style": "creator-default", "words_per_line": 4, "evidence_refs": ["segment-4"], "words": [{"text": "Example", "start_ms": 12100, "end_ms": 12400, "speaker_id": null}]},
      "time_map_ref": "artifact:time-map-22"
    }]
  }
}
```

## 6. Evidence and failure behavior

| Condition | Agent 3 behavior | Handoff result |
| --- | --- | --- |
| Evidence resolves in matching creator/project/source scope | Preserve exact refs, modality, time, and provenance. | Eligible for selection, subject to explicit authorization and render prerequisites. |
| Optional modality is absent or stage is `skipped` because stream is absent | Mark unavailable/absent distinctly; leave unsupported score dimensions null with reason. | `review` by default unless accepted via explicit decision and required safety inputs are present. |
| Evidence provider or stage is `unavailable` | Preserve status and uncertainty; do not treat as a negative event finding. | `review` by default. |
| Evidence stage is `failed` | Preserve typed failure and retry/transient metadata. Do not reinterpret as no evidence. | No handoff until resolved; explicit approval alone does not repair failed source facts. |
| Referenced evidence is missing, ambiguous, or out of scope | Record resolution error; never substitute another record. | Block handoff; state `review`. |
| Required identity, candidate interval, source artifact, or time mapping is invalid/missing | Fail closed with contract error. | No render spec emitted. |
| No candidates | Emit empty ranking and selection arrays. | Empty render spec list. |

Absence of a provider result must never be encoded as a confidence of zero for a factual claim. Null means not measured or unsupported. A genuine measured zero requires evidence and provenance.

## 7. Creator memory and explicit feedback

RAG and preference reads are scoped to trusted `creator_id`; source evidence retrieval is scoped to creator, project, and source. Every profile version and retrieval version used in an assessment is retained. Explicit approve/reject/edit feedback is stored as a preference event with actor, timestamp, event ID, candidate ID, and any reason or user-specified duration/aspect/caption changes. Those events can inform later personalization but never silently change a current selection state.

Performance observations remain separate from explicit preference events. Raw reach or views are not treated as creator preference or quality. Retrieval passages remain evidence pointers and cannot support claims absent from resolved evidence.

## 8. Agent 2 compatibility review

Reviewed schema: `moment-discovery.v1` in the Agent 2 worktree, including `MomentCandidate`, `CandidateEvidence`, `NarrativeEvidence`, and `EvidenceAvailability`.

| Agent 2 field/behavior | Compatibility |
| --- | --- |
| `candidate_id`, `source_id`, `start_sec`, `end_sec` | Usable. Agent 3 converts seconds to normalized integer milliseconds. Confirm finite-number and rounding policy; current schema checks order/range but does not explicitly reject NaN/infinity at model field level. |
| `candidate_type`, `event_categories`, `discovery_confidence` | Preservable. Discovery confidence is not a quality score and cannot authorize rendering. |
| `audio_evidence` / `visual_evidence` IDs | Can be mapped to typed evidence refs. Evidence objects omit timestamps, so resolution depends on Agent 1 timeline or scoped store. |
| `transcript_span_ids`, `speaker_ids` | Can be resolved, but speaker IDs may identify entities rather than individual timed turns. They are not sufficient as a unique turn citation. |
| `narrative_evidence.arc_id` and `seed_reference_ids` | Incompatible with current Agent 3 resolver input as untyped evidence IDs. Narrative arc IDs are not Agent 1 evidence records; seed refs have no declared type/namespace and may collide. Keep arcs as provenance, and only resolve setup/payoff transcript IDs as evidence until both owners agree on typed refs. |
| `evidence_availability` and `timeline_warnings` | Helpful but current Agent 3 adapter drops response-level metadata. The immutable discovery artifact must accompany the ranking request, or a future agreed envelope must carry these fields. |
| Candidate response and artifact identity | No batch ID, timeline checksum/revision, attempt ID, or timestamp in Agent 2 response. External immutable artifact ref/checksum is needed to disambiguate retries and establish lineage. |
| Visual observation IDs | Synthesized from list index/category, so reordering observations can change refs. Resolve only against the exact immutable timeline artifact; stable IDs require a future coordinated change. |
| Timestamp semantics | Seconds are documented source-relative, but the schema does not declare clock origin/half-open semantics or normalized-to-PTS mapping. Required for safe Agent 4 seek behavior, especially VFR/nonzero offsets. |

These are compatibility findings, not requested edits to Agent 2. The v1 adapters must validate identity and resolve references against the exact input artifacts.

## 9. Validation tests and unresolved decisions

The accompanying `services/ai/tests/test_render_handoff_contract.py` validates version tags, exact accepted-only handoff, bounds, scope identity, and that ranking scores never substitute for authorization. It does not exercise the complete ranking/RAG/render pipeline.

Decisions still needed from contract owners:

1. Does Agent 4 accept a nested `render-handoff.v1` spec or require a translation into its existing `RenderSpec`? Confirm field names for framing and captions.
2. What immutable artifact reference/checksum and job/attempt identity format does orchestration provide?
3. Who may issue `operator_approval`, how is that actor authenticated, and what policy registry approves automated selection?
4. What exact status enum and retry semantics are authoritative for Agent 1/2 evidence stages?
5. Who owns normalized-to-source PTS mapping for VFR/nonzero offsets, and can Agent 4 consume it?
6. What rounding tolerance applies when Agent 2 seconds become integer milliseconds?
7. Should empty caption evidence disable captions or block rendering when creator settings require captions?
8. How should explicit creator edits to candidate bounds create a separately versioned selection/render revision?
