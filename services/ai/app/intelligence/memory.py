"""Creator-isolated preference and performance summaries."""

from dataclasses import dataclass

from app.intelligence.schemas import PerformanceObservation, PreferenceEvent


@dataclass(frozen=True)
class CreatorPreferenceProfile:
    creator_id: str
    version: str
    evidence_count: int
    confidence: float
    approval_rate: float | None
    preferred_duration_sec: float | None
    preferred_aspect_ratio: str | None
    event_watermark: str | None


@dataclass(frozen=True)
class PerformanceSummary:
    creator_id: str
    platform: str
    observation_count: int
    mean_supplied_retention_or_engagement: float | None
    mean_publication_age_sec: float | None
    audience_size_coverage: int
    impression_coverage: int
    latest_observation_at: str | None
    metrics_present: tuple[str, ...]


def build_preference_profile(
    creator_id: str, events: list[PreferenceEvent], *, minimum_events: int = 3
) -> CreatorPreferenceProfile:
    if minimum_events < 1:
        raise ValueError("minimum_events must be positive")
    own_events = sorted(
        (event for event in events if event.creator_id == creator_id),
        key=lambda event: (event.occurred_at, event.event_id),
    )
    labeled = [event for event in own_events if event.kind in {"approved", "rejected"}]
    approvals = sum(event.kind == "approved" for event in labeled)
    approval_rate = approvals / len(labeled) if labeled else None
    explicit_positive = [event for event in own_events if event.kind in {"approved", "edited"}]
    durations = [
        event.preferred_duration_sec for event in explicit_positive if event.preferred_duration_sec
    ]
    aspects = [event.aspect_ratio for event in explicit_positive if event.aspect_ratio]
    evidence_count = len(own_events)
    confidence = min(1.0, evidence_count / minimum_events) if evidence_count else 0.0
    event_suffix = own_events[-1].event_id if own_events else "cold-start"
    return CreatorPreferenceProfile(
        creator_id=creator_id,
        version=f"preference-profile/0.1.0:{event_suffix}",
        evidence_count=evidence_count,
        confidence=confidence,
        approval_rate=approval_rate if len(labeled) >= minimum_events else None,
        preferred_duration_sec=(sum(durations) / len(durations)) if durations else None,
        preferred_aspect_ratio=(max(set(aspects), key=aspects.count) if aspects else None),
        event_watermark=own_events[-1].event_id if own_events else None,
    )


def summarize_performance(
    creator_id: str,
    platform: str,
    observations: list[PerformanceObservation],
) -> PerformanceSummary:
    own = [
        item for item in observations if item.creator_id == creator_id and item.platform == platform
    ]
    by_metric: dict[str, list[float]] = {}
    for observation in own:
        by_metric.setdefault(observation.metric, []).append(observation.value)
    # Views are deliberately excluded from quality. The summary stays platform scoped;
    # it reports raw supplied ratios and publication age instead of claiming adjustment.
    ratios = [value for name in ("retention", "engagement") for value in by_metric.get(name, [])]
    ages: list[float] = []
    for item in own:
        if item.published_at:
            try:
                from datetime import datetime

                age = (
                    datetime.fromisoformat(item.observed_at)
                    - datetime.fromisoformat(item.published_at)
                ).total_seconds()
                if age >= 0:
                    ages.append(age)
            except ValueError:
                continue
    return PerformanceSummary(
        creator_id=creator_id,
        platform=platform,
        observation_count=len(own),
        mean_supplied_retention_or_engagement=(sum(ratios) / len(ratios) if ratios else None),
        mean_publication_age_sec=(sum(ages) / len(ages) if ages else None),
        audience_size_coverage=sum(item.audience_size is not None for item in own),
        impression_coverage=sum(item.impressions is not None for item in own),
        latest_observation_at=max((item.observed_at for item in own), default=None),
        metrics_present=tuple(sorted(by_metric)),
    )
