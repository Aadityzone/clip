"""Internal intelligence worker stage. No route or raw-media dependencies."""

from collections.abc import Sequence

from app.intelligence.chunking import chunk_transcript
from app.intelligence.memory import CreatorPreferenceProfile
from app.intelligence.providers import EmbeddingProvider
from app.intelligence.ranking import rank_candidates
from app.intelligence.retrieval import (
    CreatorMemoryRepository,
    EvidenceRepository,
    RetrievalRepository,
)
from app.intelligence.schemas import IntelligenceRequest, IntelligenceResult, SupportingEvidence


class EvidenceResolutionError(RuntimeError):
    """Raised when an upstream evidence reference is missing or out of scope."""


def assess_batch(
    request: IntelligenceRequest,
    *,
    evidence_repository: EvidenceRepository,
    retrieval_repository: RetrievalRepository | None = None,
    memory_repository: CreatorMemoryRepository | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    context_limit: int = 8,
) -> IntelligenceResult:
    """Resolve candidate evidence, retrieve same-source context, and rank candidates.

    Provider/repository boundaries are injected. No missing provider output is replaced
    with generated evidence or subjective scores.
    """
    creator_id = request.creator_id
    if not creator_id:
        # Source-only candidates can still be assessed from their refs, but never enter
        # creator memory or cross-source retrieval without a trusted tenant identity.
        resolved_by_candidate: dict[str, Sequence] = {}
    else:
        resolved_by_candidate = {}
        for candidate in request.candidates:
            refs = list(
                dict.fromkeys(
                    [ref.evidence_id for ref in candidate.evidence_refs]
                    + candidate.seed_reference_ids
                    + candidate.setup_span_ids
                    + candidate.payoff_span_ids
                )
            )
            resolved = evidence_repository.resolve_evidence(
                creator_id=creator_id,
                project_id=request.project_id,
                source_id=request.source_id,
                evidence_refs=refs,
            )
            by_id = {item.evidence_id: item for item in resolved}
            missing = set(refs) - by_id.keys()
            if missing:
                raise EvidenceResolutionError(
                    f"evidence references were not resolved in scope: {', '.join(sorted(missing))}"
                )
            resolved_by_candidate[candidate.candidate_id] = list(by_id.values())

    preference_profile: CreatorPreferenceProfile | None = None
    if creator_id and memory_repository is not None:
        preference_profile = memory_repository.get_preference_profile(creator_id=creator_id)
    assessments = rank_candidates(request.candidates, preference_profile=preference_profile)
    timeline = None
    if creator_id and retrieval_repository and request.candidates:
        timeline = evidence_repository.get_timeline(
            creator_id=creator_id,
            project_id=request.project_id,
            source_id=request.source_id,
        )
        chunks = chunk_transcript(timeline.transcript)
        if chunks:
            if embedding_provider is not None:
                vectors = embedding_provider.embed([chunk.text for chunk in chunks])
            else:
                vectors = []
            retrieval_repository.index_chunks(
                creator_id=creator_id,
                project_id=request.project_id,
                source_id=request.source_id,
                chunks=chunks,
                embeddings=vectors if vectors else None,
                embedding_model=embedding_provider.model if embedding_provider else "lexical-only",
            )
    enriched = []
    candidates_by_id = {candidate.candidate_id: candidate for candidate in request.candidates}
    for assessment in assessments:
        candidate = candidates_by_id[assessment.candidate_id]
        resolved = resolved_by_candidate.get(candidate.candidate_id, [])
        supporting = [
            SupportingEvidence(
                evidence_id=item.evidence_id,
                modality=item.modality,
                start_ms=item.start_ms,
                end_ms=item.end_ms,
                excerpt=(
                    str(getattr(item.payload, "text", ""))[:500] or None
                    if item.modality == "transcript"
                    else None
                ),
            )
            for item in resolved
        ]
        uncertainty = list(assessment.uncertainty_reasons)
        if creator_id and retrieval_repository and timeline is not None:
            transcript_text = " ".join(
                segment.text
                for segment in timeline.transcript
                if segment.end_ms > candidate.start_sec * 1000
                and segment.start_ms < candidate.end_sec * 1000
            )
            if transcript_text.strip():
                query_vector = (
                    embedding_provider.embed([transcript_text])[0]
                    if embedding_provider is not None
                    else None
                )
                hits = retrieval_repository.search(
                    creator_id=creator_id,
                    query=transcript_text,
                    query_embedding=query_vector,
                    embedding_model=(embedding_provider.model if embedding_provider else None),
                    source_id=request.source_id,
                    exclude_interval_ms=(
                        round(candidate.start_sec * 1000),
                        round(candidate.end_sec * 1000),
                    ),
                    limit=context_limit,
                )
                known_ids = {item.evidence_id for item in supporting}
                segment_by_id = {segment.segment_id: segment for segment in timeline.transcript}
                for hit in hits:
                    for segment_id in hit.chunk.segment_ids:
                        if segment_id not in known_ids:
                            segment = segment_by_id.get(segment_id)
                            if segment is None:
                                continue
                            supporting.append(
                                SupportingEvidence(
                                    evidence_id=segment_id,
                                    modality="transcript",
                                    start_ms=segment.start_ms,
                                    end_ms=segment.end_ms,
                                    excerpt=segment.text[:500],
                                )
                            )
                            known_ids.add(segment_id)
                uncertainty.append(
                    "retrieval returns related passages; no configured semantic evaluator "
                    "verified setup/payoff relevance"
                )
        elif not creator_id:
            uncertainty.append(
                "creator_id unavailable; creator-scoped retrieval and personalization skipped"
            )
        enriched.append(
            assessment.model_copy(
                update={
                    "supporting_evidence": supporting,
                    "uncertainty_reasons": list(dict.fromkeys(uncertainty)),
                }
            )
        )
    return IntelligenceResult(
        creator_id=request.creator_id,
        project_id=request.project_id,
        source_id=request.source_id,
        assessments=enriched,
    )
