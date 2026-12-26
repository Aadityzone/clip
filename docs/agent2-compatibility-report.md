# Agent 2 candidate schema compatibility report

**Review target:** proposed Agent 3 intelligence/render handoff against Agent 2 `moment-discovery.v1` (`DiscoveryResponse`, `MomentCandidate`, `CandidateEvidence`, `NarrativeEvidence`, `EvidenceAvailability`).

**Disposition:** consumable with a scoped adapter and immutable artifact references; not yet a production-ready end-to-end handoff. This is a report only. It proposes no Agent 2 schema edits.

## Compatible fields

| Agent 2 field | Agent 3 use |
| --- | --- |
| `contract_version`, response `source_id` | Validate supported input and source identity. |
| `candidate_id`, candidate `source_id`, `start_sec`, `end_sec` | Candidate key and source-relative interval; convert seconds to integer milliseconds under an agreed rounding rule. |
| `candidate_type`, `event_categories`, `discovery_confidence` | Preserve as discovery metadata. `discovery_confidence` is not the Agent 3 ranking score. |
| `transcript_span_ids`, `speaker_ids` | Candidate context refs, subject to source-scoped resolution. |
| `audio_evidence[*].evidence_id`, `visual_evidence[*].evidence_id` | Map to typed audio/visual evidence refs; resolve against the matching Agent 1 timeline. |
| `context_requirements` | Preserve as discovery hypotheses and uncertainty inputs, not authorization. |
| `narrative_evidence` | Preserve provider and arc metadata; resolve its setup/payoff transcript refs. |
| response `evidence_availability`, `timeline_warnings`, provider IDs | Preserve with the immutable discovery artifact; Agent 3's current adapter does not pass them through today. |

## Incompatibilities and risks

1. **Unscoped seed IDs:** `seed_reference_ids` has no declared modality or namespace. The current Agent 3 adapter forwards these strings for evidence resolution. A narrative `arc_id` can therefore be mistaken for an Agent 1 evidence ID. Until typed seeds are agreed, retain seeds as discovery provenance and resolve only explicitly typed transcript/audio/visual refs and narrative setup/payoff span IDs.
2. **Evidence objects lack timestamps:** `CandidateEvidence` carries ID, modality, category, detector metadata, confidence, and details, but not the evidence interval. Resolution must use Agent 1's exact immutable timeline artifact or a scoped evidence store.
3. **Speaker IDs are ambiguous as citations:** candidate `speaker_ids` may identify a speaker entity and not a particular turn. Do not treat them as uniquely timed evidence records.
4. **Visual IDs depend on position:** synthesized visual observation IDs include array position/category. Reordering the timeline array can invalidate or misresolve them. Bind them to the immutable timeline artifact checksum; stable IDs need coordinated versioning.
5. **No batch lineage:** the response has no discovery batch ID, job/attempt ID, timeline revision/checksum, or creation time. The orchestrator must wrap it in an immutable artifact reference with checksum and job lineage.
6. **Time mapping is incomplete:** candidates use source-relative seconds, but the schema does not declare half-open interval semantics, normalized clock origin, rounding tolerance, or normalized-to-PTS seek mapping. VFR and nonzero-offset sources cannot safely enter rendering until Agent 1/4 agree on mapping support.
7. **Numbers need stricter adapter checks:** `start_sec` and `end_sec` should be checked for finiteness and bounds before conversion. Candidate validators check positive ordering but do not establish an explicit source clock contract.
8. **Availability metadata is currently dropped:** without preserving response-level availability and warnings, Agent 3 can confuse absent, unavailable, skipped, and failed evidence. Keep those states explicit through assessment and selection.

## Handoff mapping

Agent 3's ranking output retains candidate ID, source ID, converted bounds, dimension assessments, nullable score/confidence, uncertainty, evidence refs, and scorer/retrieval/profile versions. Selection is a separate artifact. Agent 4 receives a `render-handoff.v1` spec only after an explicit accepted decision. Agent 2's candidate schema does not need selection or render fields for this proposal.

## Owner decisions needed

- Define typed seed references or document that `seed_reference_ids` are never evidence resolver inputs.
- Confirm candidate clock and `[start,end)` semantics plus seconds-to-milliseconds rounding policy.
- Confirm candidate ID stability and immutable discovery artifact/checksum handling across retries.
- Confirm visual evidence ID stability and speaker ID semantics.
- Define availability status values and preservation requirements.
- Specify normalized-to-PTS mapping for Agent 4, especially VFR and nonzero offsets.
