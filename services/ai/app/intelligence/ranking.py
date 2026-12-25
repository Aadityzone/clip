"""Explainable baseline ranking that does not claim unsupported semantic judgments."""

from app.intelligence.schemas import CandidateAssessment, CandidateInput, Score

SCORER_VERSION = "evidence-baseline/0.1.0"
RETRIEVAL_VERSION = "hybrid-rag-contract/0.1.0"


def score_candidate(
    candidate: CandidateInput, *, preference_profile: object | None = None
) -> CandidateAssessment:
    """Score only dimensions supported by current candidate evidence.

    This baseline intentionally leaves semantic/subjective dimensions unscored until a
    configured evaluator is available. Its small aggregate is an evidence-based baseline,
    not a prediction of entertainment quality or audience performance.
    """
    transcript_ids = set(candidate.transcript_span_ids)
    visual_refs = [ref.evidence_id for ref in candidate.evidence_refs if ref.modality == "visual"]
    audio_refs = [ref.evidence_id for ref in candidate.evidence_refs if ref.modality == "audio"]
    creator_fit: float | None = None
    profile_version: str | None = None
    creator_fit_confidence = 0.0
    if preference_profile is not None:
        evidence_count = int(getattr(preference_profile, "evidence_count", 0))
        preferred_duration = getattr(preference_profile, "preferred_duration_sec", None)
        profile_version = str(getattr(preference_profile, "version", "")) or None
        if evidence_count >= 3 and preferred_duration:
            duration = candidate.end_sec - candidate.start_sec
            creator_fit = max(
                0.0, 1 - abs(duration - float(preferred_duration)) / float(preferred_duration)
            )
            creator_fit_confidence = float(getattr(preference_profile, "confidence", 0))
    scores = [
        Score(
            dimension="hook_strength",
            value=None,
            confidence=0,
            method=SCORER_VERSION,
            reason="requires semantic assessment of the opening and transcript context",
        ),
        Score(
            dimension="emotional_impact",
            value=None,
            confidence=0,
            method=SCORER_VERSION,
            reason="event labels alone do not establish emotional impact",
        ),
        Score(
            dimension="entertainment_value",
            value=None,
            confidence=0,
            method=SCORER_VERSION,
            reason="requires labeled or configured semantic evaluation",
        ),
        Score(
            dimension="story_completeness",
            value=0.8 if not candidate.needs_following_context else 0.45,
            confidence=0.3,
            method=SCORER_VERSION,
            reason="proxy from candidate generator context flags; not semantic story verification",
            evidence_ids=sorted(transcript_ids),
        ),
        Score(
            dimension="context_independence",
            value=0.8 if candidate.standalone_likely else 0.35,
            confidence=0.3,
            method=SCORER_VERSION,
            reason=(
                "proxy from candidate generator context flags; retrieved context not yet evaluated"
            ),
            evidence_ids=sorted(transcript_ids),
        ),
        Score(
            dimension="surprise_novelty",
            value=None,
            confidence=0,
            method=SCORER_VERSION,
            reason="requires semantic and creator-history comparison",
        ),
        Score(
            dimension="visual_interest",
            value=min(0.7, 0.35 + 0.08 * len(visual_refs)) if visual_refs else None,
            confidence=0.25 if visual_refs else 0,
            method=SCORER_VERSION,
            reason=(
                "visual evidence presence proxy; scene change is not visual interest"
                if visual_refs
                else "no visual evidence"
            ),
            evidence_ids=visual_refs,
        ),
        Score(
            dimension="audio_quality",
            value=None,
            confidence=0,
            method=SCORER_VERSION,
            reason=(
                "candidate event references do not establish intelligibility or recording quality"
            ),
            evidence_ids=audio_refs,
        ),
        Score(
            dimension="audience_relevance",
            value=None,
            confidence=0,
            method=SCORER_VERSION,
            reason="requires creator audience definition and validated performance evidence",
        ),
        Score(
            dimension="creator_preference_fit",
            value=creator_fit,
            confidence=creator_fit_confidence,
            method=SCORER_VERSION,
            reason=(
                "duration fit from creator-approved/edited history; not audience performance"
                if creator_fit is not None
                else "insufficient creator preference events for personalization"
            ),
        ),
    ]
    available = [
        score
        for score in scores
        if score.value is not None and score.dimension != "creator_preference_fit"
    ]
    overall = sum(score.value or 0 for score in available) / len(available) if available else None
    confidence = (sum(score.confidence for score in available) / len(scores)) if available else 0
    creator_adjustment = (
        max(-0.2, min(0.2, ((creator_fit or 0.5) - 0.5) * 0.2)) if creator_fit is not None else 0
    )
    uncertainty = [score.reason for score in scores if score.value is None and score.reason]
    uncertainty.append("available scores include low-confidence structural proxies")
    return CandidateAssessment(
        candidate_id=candidate.candidate_id,
        source_id=candidate.source_id,
        start_ms=round(candidate.start_sec * 1000),
        end_ms=round(candidate.end_sec * 1000),
        dimension_scores=scores,
        overall_score=overall,
        ranking_score=(
            max(0.0, min(1.0, overall + creator_adjustment)) if overall is not None else None
        ),
        confidence=confidence,
        creator_fit_adjustment=creator_adjustment,
        personalization_confidence=creator_fit_confidence,
        uncertainty_reasons=uncertainty,
        selection_reasons=(["candidate has transcript evidence"] if transcript_ids else []),
        rejection_reasons=(
            ["candidate requires following context"] if candidate.needs_following_context else []
        ),
        scorer_version=SCORER_VERSION,
        retrieval_version=RETRIEVAL_VERSION,
        profile_version=profile_version,
    )


def rank_candidates(
    candidates: list[CandidateInput], *, preference_profile: object | None = None
) -> list[CandidateAssessment]:
    """Return a stable ranking; unsupported/absent scores sort last."""
    assessments = [
        score_candidate(candidate, preference_profile=preference_profile)
        for candidate in candidates
    ]
    return sorted(
        assessments,
        key=lambda result: (
            result.overall_score is None,
            -(
                result.ranking_score
                if result.ranking_score is not None
                else result.overall_score or 0
            ),
            -result.confidence,
            result.candidate_id,
        ),
    )
