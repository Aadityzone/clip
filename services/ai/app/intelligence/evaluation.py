"""Offline, label-driven ranking metrics. Empty data returns null metrics."""

from collections.abc import Mapping, Sequence
from math import log2

from app.intelligence.schemas import CandidateAssessment


def ndcg_at_k(
    assessments: Sequence[CandidateAssessment], relevance: Mapping[str, int], *, k: int = 10
) -> float | None:
    if k <= 0:
        raise ValueError("k must be positive")
    if not relevance:
        return None
    ranked = sorted(
        assessments,
        key=lambda item: (
            -(item.ranking_score if item.ranking_score is not None else -1),
            item.candidate_id,
        ),
    )[:k]
    ideal = sorted(relevance.values(), reverse=True)[:k]
    ideal_dcg = sum((2**grade - 1) / log2(index + 2) for index, grade in enumerate(ideal))
    if ideal_dcg == 0:
        return None
    observed_dcg = sum(
        (2 ** relevance.get(item.candidate_id, 0) - 1) / log2(index + 2)
        for index, item in enumerate(ranked)
    )
    return observed_dcg / ideal_dcg


def pairwise_preference_accuracy(
    assessments: Sequence[CandidateAssessment], preference_pairs: Sequence[tuple[str, str]]
) -> float | None:
    """Measure how often a higher-relevance candidate ranks above its paired alternative."""
    if not preference_pairs:
        return None
    ranks = {item.candidate_id: index for index, item in enumerate(assessments)}
    valid = [
        (better, worse) for better, worse in preference_pairs if better in ranks and worse in ranks
    ]
    if not valid:
        return None
    return sum(ranks[better] < ranks[worse] for better, worse in valid) / len(valid)


def dimension_mae(
    assessments: Sequence[CandidateAssessment],
    labels: Mapping[str, Mapping[str, float]],
) -> dict[str, float | int | None]:
    errors: list[float] = []
    count = 0
    for assessment in assessments:
        candidate_labels = labels.get(assessment.candidate_id, {})
        for score in assessment.dimension_scores:
            target = candidate_labels.get(score.dimension)
            if score.value is not None and target is not None:
                errors.append(abs(score.value - target))
                count += 1
    return {"sample_count": count, "mae": sum(errors) / count if count else None}
