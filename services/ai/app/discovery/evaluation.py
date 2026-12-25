"""Transparent, ranking-free interval and context metrics for labeled discovery sets."""

from statistics import median
from typing import NotRequired, Required, TypedDict


class Interval(TypedDict, total=False):
    start_sec: Required[float]
    end_sec: Required[float]
    seed_reference_ids: list[str]
    event_categories: list[str]
    context_start_sec: NotRequired[float]
    context_end_sec: NotRequired[float]


def temporal_iou(left: Interval, right: Interval) -> float:
    intersection = max(
        0.0, min(left["end_sec"], right["end_sec"]) - max(left["start_sec"], right["start_sec"])
    )
    union = max(left["end_sec"], right["end_sec"]) - min(left["start_sec"], right["start_sec"])
    return intersection / union if union > 0 else 0.0


def evaluate_source(
    candidates: list[Interval],
    references: list[Interval],
    *,
    thresholds: tuple[float, ...] = (0.3, 0.5, 0.7),
) -> dict[str, object]:
    """Compute candidate recall and boundary errors using one-to-one best-IoU matches."""
    pairs: list[tuple[Interval, Interval, float]] = []
    available = set(range(len(candidates)))
    for reference in references:
        best = max(available, key=lambda i: temporal_iou(candidates[i], reference), default=None)
        if best is not None:
            overlap = temporal_iou(candidates[best], reference)
            if overlap > 0:
                pairs.append((candidates[best], reference, overlap))
                available.remove(best)

    recall = {
        f"recall_tiou_{threshold:.1f}": (
            sum(overlap >= threshold for _, _, overlap in pairs) / len(references)
            if references
            else None
        )
        for threshold in thresholds
    }
    recall_at_k = {
        f"recall_at_{k}": (
            sum(
                any(temporal_iou(candidate, reference) >= 0.5 for candidate in candidates[:k])
                for reference in references
            )
            / len(references)
            if references
            else None
        )
        for k in (5, 10, 20)
    }
    duplicate_pairs = 0
    duplicate_candidate_indices: set[int] = set()
    for index, left in enumerate(candidates):
        left_seeds = set(left.get("seed_reference_ids", []))
        for right_index, right in enumerate(candidates[index + 1 :], start=index + 1):
            right_seeds = set(right.get("seed_reference_ids", []))
            if left_seeds and left_seeds == right_seeds and temporal_iou(left, right) >= 0.88:
                duplicate_pairs += 1
                duplicate_candidate_indices.update((index, right_index))

    categories = sorted(
        {category for reference in references for category in reference.get("event_categories", [])}
    )
    category_recall = {
        category: (
            sum(
                any(
                    category in candidate.get("event_categories", [])
                    and temporal_iou(candidate, reference) >= 0.5
                    for candidate in candidates
                )
                for reference in references
                if category in reference.get("event_categories", [])
            )
            / sum(category in reference.get("event_categories", []) for reference in references)
        )
        for category in categories
    }
    start_errors = [
        abs(candidate["start_sec"] - reference["start_sec"]) for candidate, reference, _ in pairs
    ]
    end_errors = [
        abs(candidate["end_sec"] - reference["end_sec"]) for candidate, reference, _ in pairs
    ]
    context_pairs = [
        (candidate, reference)
        for candidate, reference, overlap in pairs
        if overlap >= 0.3 and "context_start_sec" in reference and "context_end_sec" in reference
    ]
    return {
        "reference_count": len(references),
        "candidate_count": len(candidates),
        "matched_count": len(pairs),
        **recall,
        **recall_at_k,
        "category_recall_tiou_0.5": category_recall,
        "duplicate_candidate_pair_count": duplicate_pairs,
        "duplicate_candidate_rate": (
            len(duplicate_candidate_indices) / len(candidates) if candidates else 0.0
        ),
        "mean_matched_tiou": (sum(iou for _, _, iou in pairs) / len(pairs)) if pairs else None,
        "median_start_error_sec": median(start_errors) if start_errors else None,
        "median_end_error_sec": median(end_errors) if end_errors else None,
        "p90_start_error_sec": _percentile(start_errors, 0.9),
        "p90_end_error_sec": _percentile(end_errors, 0.9),
        "context_annotation_count": len(context_pairs),
        "context_complete_rate": (
            sum(
                candidate["start_sec"] <= reference["context_start_sec"]
                and candidate["end_sec"] >= reference["context_end_sec"]
                for candidate, reference in context_pairs
            )
            / len(context_pairs)
            if context_pairs
            else None
        ),
    }


def _percentile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int((len(ordered) - 1) * quantile + 0.5)))
    return ordered[index]
