"""Adapters from existing Group 1 and Group 2 contracts into Agent 3's internal schema."""

from app.discovery.schemas import DiscoveryResponse
from app.intelligence.schemas import (
    CandidateInput,
    CandidateNarrativeEvidence,
    EvidenceReference,
    IntelligenceRequest,
)
from app.media_intel.schema import MediaTimelineV1


def adapt_discovery(
    timeline: MediaTimelineV1,
    discovery: DiscoveryResponse,
) -> IntelligenceRequest:
    if timeline.source_id != discovery.source_id:
        raise ValueError("discovery source_id does not match media timeline")
    candidates: list[CandidateInput] = []
    for candidate in discovery.candidates:
        evidence_refs = [
            EvidenceReference(evidence_id=item.evidence_id, modality="audio")
            for item in candidate.audio_evidence
        ] + [
            EvidenceReference(evidence_id=item.evidence_id, modality="visual")
            for item in candidate.visual_evidence
        ]
        evidence_refs.extend(
            EvidenceReference(evidence_id=span_id, modality="transcript")
            for span_id in candidate.transcript_span_ids
        )
        evidence_refs.extend(
            EvidenceReference(evidence_id=speaker_id, modality="speaker")
            for speaker_id in candidate.speaker_ids
        )
        candidates.append(
            CandidateInput(
                candidate_id=candidate.candidate_id,
                source_id=candidate.source_id,
                start_sec=candidate.start_sec,
                end_sec=candidate.end_sec,
                candidate_type=candidate.candidate_type,
                seed_reference_ids=candidate.seed_reference_ids,
                event_categories=list(candidate.event_categories),
                narrative_evidence=[
                    CandidateNarrativeEvidence(
                        arc_id=arc.arc_id,
                        category=arc.category,
                        setup_span_ids=arc.setup_span_ids,
                        payoff_span_ids=arc.payoff_span_ids,
                        provider=arc.provider,
                        model=arc.model,
                        confidence=arc.confidence,
                    )
                    for arc in candidate.narrative_evidence
                ],
                transcript_span_ids=candidate.transcript_span_ids,
                speaker_ids=candidate.speaker_ids,
                evidence_refs=evidence_refs,
                discovery_confidence=candidate.discovery_confidence,
                needs_prior_context=candidate.context_requirements.needs_prior_context,
                needs_following_context=candidate.context_requirements.needs_following_context,
                standalone_likely=candidate.context_requirements.standalone_likely,
                setup_span_ids=candidate.context_requirements.setup_span_ids,
                payoff_span_ids=candidate.context_requirements.payoff_span_ids,
                boundary_warnings=candidate.context_requirements.boundary_warnings,
                generator_version=candidate.generator_version,
            )
        )
    return IntelligenceRequest(
        creator_id=timeline.creator_id,
        project_id=timeline.project_id,
        source_id=timeline.source_id,
        source_duration_ms=timeline.metadata.duration_ms,
        candidates=candidates,
    )
