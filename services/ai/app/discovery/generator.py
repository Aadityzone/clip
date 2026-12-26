"""High-recall Moment Discovery generators; deliberately does not rank candidates."""

import hashlib
import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.discovery.schemas import (
    DURATION_ROUNDING_TOLERANCE_SEC,
    CandidateEvidence,
    CandidateType,
    ContextRequirements,
    DiscoveryRequest,
    DiscoveryResponse,
    EventCategory,
    EvidenceAvailability,
    EvidenceSpan,
    MomentCandidate,
    NarrativeArc,
    NarrativeEvidence,
    TranscriptSpan,
)
from app.discovery.semantic import NarrativeArcProvider, TranscriptEmbeddingProvider
from app.media_intel.schema import MediaTimelineV1

GENERATOR_VERSION = "moment-discovery/0.2.0"
# Container duration rounding can put a final media timestamp a few frames past metadata.
# Allow at most 100 ms (10–100 ms is the expected rounding range); clamp and warn only
# this small end overflow. Larger values are rejected as genuinely invalid timestamps.
DURATION_ROUNDING_TOLERANCE_MS = round(DURATION_ROUNDING_TOLERANCE_SEC * 1_000)
TOKEN_RE = re.compile(r"[\w']+", re.UNICODE)
CONTRAST_MARKERS = {"but", "however", "except", "instead", "although", "yet"}


@dataclass
class _Seed:
    start: float
    end: float
    kind: CandidateType
    categories: set[EventCategory] = field(default_factory=set)
    evidence_ids: set[str] = field(default_factory=set)
    reference_ids: set[str] = field(default_factory=set)
    narrative_arc: NarrativeArc | None = None
    needs_prior: bool = False
    needs_following: bool = False


def _tokens(text: str) -> Counter[str]:
    return Counter(token.casefold() for token in TOKEN_RE.findall(text) if len(token) > 1)


def _cosine(left: Counter[str], right: Counter[str]) -> float:
    if not left or not right:
        return 0.0
    dot = sum(value * right.get(term, 0) for term, value in left.items())
    norm = math.sqrt(sum(value * value for value in left.values())) * math.sqrt(
        sum(value * value for value in right.values())
    )
    return dot / norm if norm else 0.0


def _topic_shift_seeds(
    spans: list[TranscriptSpan],
    embedding_provider: TranscriptEmbeddingProvider | None = None,
) -> list[_Seed]:
    """Find topic changes with semantic embeddings when configured, lexical fallback otherwise."""
    ordered = sorted(spans, key=lambda item: (item.start_sec, item.end_sec, item.span_id))
    if len(ordered) < 4:
        return []
    comparisons: list[tuple[int, str, str]] = []
    for index in range(2, len(ordered) - 1):
        left_text = " ".join(span.text for span in ordered[max(0, index - 2) : index])
        right_text = " ".join(span.text for span in ordered[index : min(len(ordered), index + 2)])
        comparisons.append((index, left_text, right_text))

    if embedding_provider is not None:
        texts = [text for _, left, right in comparisons for text in (left, right)]
        vectors = embedding_provider.encode(texts)
        if len(vectors) != len(texts) or any(not vector for vector in vectors):
            raise ValueError("embedding provider returned an invalid vector batch")
        similarities = [
            _vector_cosine(vectors[offset], vectors[offset + 1])
            for offset in range(0, len(vectors), 2)
        ]
        novelty = [1.0 - similarity for similarity in similarities]
        mean = sum(novelty) / len(novelty)
        variance = sum((score - mean) ** 2 for score in novelty) / len(novelty)
        threshold = mean + (math.sqrt(variance) * 0.5)
        selected = [score > threshold for score in novelty]
    else:
        similarities = [_cosine(_tokens(left), _tokens(right)) for _, left, right in comparisons]
        selected = [similarity <= 0.12 for similarity in similarities]

    seeds: list[_Seed] = []
    for (index, _, _), is_transition in zip(comparisons, selected, strict=True):
        if is_transition:
            prior = ordered[index - 1]
            following = ordered[index]
            seeds.append(
                _Seed(
                    start=prior.start_sec,
                    end=following.end_sec,
                    kind="topic_transition",
                    categories={"topic_transition"},
                    reference_ids={prior.span_id, following.span_id},
                    needs_prior=True,
                    needs_following=True,
                )
            )
    return seeds


def _vector_cosine(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right):
        raise ValueError("embedding provider returned vectors with inconsistent dimensions")
    numerator = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    denominator = left_norm * right_norm
    return numerator / denominator if denominator else 0.0


def _conversation_seeds(spans: list[TranscriptSpan], max_clip_sec: float) -> list[_Seed]:
    ordered = sorted(spans, key=lambda item: (item.start_sec, item.end_sec, item.span_id))
    if not ordered:
        return []
    window = min(45.0, max_clip_sec)
    stride = max(8.0, window / 2)
    first = ordered[0].start_sec
    last = ordered[-1].end_sec
    seeds: list[_Seed] = []
    start = first
    while start < last:
        end = min(last, start + window)
        contained = [span for span in ordered if span.end_sec > start and span.start_sec < end]
        if contained:
            seeds.append(
                _Seed(
                    start=contained[0].start_sec,
                    end=contained[-1].end_sec,
                    kind="conversation_window",
                    reference_ids={span.span_id for span in contained},
                    needs_prior=contained[0].start_sec > first,
                    needs_following=contained[-1].end_sec < last,
                )
            )
        if end >= last:
            break
        start += stride
    return seeds


def _story_seeds(spans: list[TranscriptSpan]) -> list[_Seed]:
    seeds: list[_Seed] = []
    for span in spans:
        words = _tokens(span.text)
        if "?" in span.text or words.keys() & CONTRAST_MARKERS:
            categories: set[EventCategory] = set()
            if "?" in span.text:
                categories.add("question_hook")
            if words.keys() & CONTRAST_MARKERS:
                categories.add("contrast")
            seeds.append(
                _Seed(
                    start=span.start_sec,
                    end=span.end_sec,
                    kind="story_or_statement",
                    categories=categories,
                    reference_ids={span.span_id},
                    needs_prior=True,
                    needs_following=True,
                )
            )
    return seeds


def _event_seeds(evidence: list[EvidenceSpan]) -> list[_Seed]:
    return [
        _Seed(
            start=span.start_sec,
            end=span.end_sec,
            kind="event_evidence",
            categories={span.category},
            evidence_ids={span.evidence_id},
            reference_ids={span.evidence_id},
            needs_prior=True,
            needs_following=True,
        )
        for span in evidence
    ]


def _narrative_seeds(arcs: Sequence[NarrativeArc], spans: list[TranscriptSpan]) -> list[_Seed]:
    by_id = {span.span_id: span for span in spans}
    seeds: list[_Seed] = []
    for arc in arcs:
        linked = [by_id[span_id] for span_id in arc.setup_span_ids + arc.payoff_span_ids]
        seeds.append(
            _Seed(
                start=min(span.start_sec for span in linked),
                end=max(span.end_sec for span in linked),
                kind="narrative_arc",
                categories={arc.category},
                reference_ids={arc.arc_id, *arc.setup_span_ids, *arc.payoff_span_ids},
                narrative_arc=arc,
            )
        )
    return seeds


def _expand(
    seed: _Seed, spans: list[TranscriptSpan], request: DiscoveryRequest
) -> tuple[float, float, list[str]]:
    ordered = sorted(spans, key=lambda item: (item.start_sec, item.end_sec, item.span_id))
    if not ordered:
        return (
            max(0.0, seed.start),
            min(request.duration_sec, seed.end),
            ["no_transcript_boundary_available"],
        )

    start = max(0.0, seed.start)
    end = min(request.duration_sec, seed.end)
    overlapping = [s for s in ordered if s.end_sec > start and s.start_sec < end]
    if overlapping:
        start = min(start, overlapping[0].start_sec)
        end = max(end, overlapping[-1].end_sec)
        if seed.needs_prior:
            previous = next((s for s in reversed(ordered) if s.end_sec <= start), None)
            if previous and start - previous.end_sec <= 3.0:
                start = previous.start_sec
        if seed.needs_following:
            following = next((s for s in ordered if s.start_sec >= end), None)
            if following and following.start_sec - end <= 3.0:
                end = following.end_sec

    warnings: list[str] = []
    if end - start < request.min_clip_sec:
        while end - start < request.min_clip_sec:
            previous = next((s for s in reversed(ordered) if s.end_sec <= start), None)
            following = next((s for s in ordered if s.start_sec >= end), None)
            choices = [s for s in (previous, following) if s is not None]
            if not choices:
                break
            closest = min(
                choices, key=lambda s: min(abs(s.end_sec - start), abs(s.start_sec - end))
            )
            if closest.end_sec <= start:
                start = closest.start_sec
            else:
                end = closest.end_sec
    if end - start > request.max_clip_sec:
        warnings.append("context_exceeds_requested_max_duration")
    if end - start < request.min_clip_sec:
        warnings.append("could_not_reach_requested_min_duration")
    if start <= 0 and seed.needs_prior:
        warnings.append("prior_context_unavailable_at_source_start")
    if end >= request.duration_sec and seed.needs_following:
        warnings.append("following_context_unavailable_at_source_end")
    return start, min(end, request.duration_sec), warnings


def _iou(a: MomentCandidate, b: MomentCandidate) -> float:
    intersection = max(0.0, min(a.end_sec, b.end_sec) - max(a.start_sec, b.start_sec))
    union = max(a.end_sec, b.end_sec) - min(a.start_sec, b.start_sec)
    return intersection / union if union else 0.0


def _candidate_id(
    source_id: str,
    start: float,
    end: float,
    categories: set[EventCategory],
    reference_ids: set[str],
) -> str:
    raw = (
        f"{source_id}|{start:.2f}|{end:.2f}|{','.join(sorted(categories))}|"
        f"{','.join(sorted(reference_ids))}|{GENERATOR_VERSION}"
    )
    return "cand_" + hashlib.sha256(raw.encode()).hexdigest()[:20]


def discover_candidates(
    request: DiscoveryRequest,
    *,
    evidence_availability: EvidenceAvailability | None = None,
    timeline_warnings: list[str] | None = None,
    embedding_provider: TranscriptEmbeddingProvider | None = None,
    narrative_provider: NarrativeArcProvider | None = None,
) -> DiscoveryResponse:
    """Return a chronological, unranked candidate set backed by supplied timeline data."""
    spans = sorted(
        request.transcript_spans, key=lambda item: (item.start_sec, item.end_sec, item.span_id)
    )
    detected_arcs = list(narrative_provider.detect(spans)) if narrative_provider is not None else []
    narrative_arcs = [*request.narrative_arcs, *detected_arcs]
    span_ids = {span.span_id for span in spans}
    for arc in narrative_arcs:
        missing_span_ids = (set(arc.setup_span_ids) | set(arc.payoff_span_ids)) - span_ids
        if missing_span_ids:
            raise ValueError(
                f"narrative arc {arc.arc_id} references missing transcript spans: "
                f"{', '.join(sorted(missing_span_ids))}"
            )
    seeds = [
        *_event_seeds(request.evidence_spans),
        *_topic_shift_seeds(spans, embedding_provider),
        *_narrative_seeds(narrative_arcs, spans),
    ]
    seeds.extend(_conversation_seeds(spans, request.max_clip_sec))
    seeds.extend(_story_seeds(spans))

    candidates: list[MomentCandidate] = []
    for proposal_index, seed in enumerate(seeds):
        start, end, warnings = _expand(seed, spans, request)
        if end <= start:
            continue
        linked_spans = [s for s in spans if s.end_sec > start and s.start_sec < end]
        linked_evidence = [
            e
            for e in request.evidence_spans
            if (e.end_sec > start and e.start_sec < end)
            or (e.is_point_observation and start <= e.start_sec <= end)
        ]
        categories = set(seed.categories) | {e.category for e in linked_evidence}
        if len(linked_evidence) > 1:
            candidate_type: CandidateType = "multi_evidence"
        else:
            candidate_type = seed.kind
        audio = [
            CandidateEvidence(
                evidence_id=e.evidence_id,
                modality=e.modality,
                category=e.category,
                detector=e.detector,
                detector_version=e.detector_version,
                signal_basis=e.signal_basis,
                confidence=e.confidence,
                details=e.details,
            )
            for e in linked_evidence
            if e.modality == "audio"
        ]
        visual = [
            CandidateEvidence(
                evidence_id=e.evidence_id,
                modality=e.modality,
                category=e.category,
                detector=e.detector,
                detector_version=e.detector_version,
                signal_basis=e.signal_basis,
                confidence=e.confidence,
                details=e.details,
            )
            for e in linked_evidence
            if e.modality == "visual"
        ]
        speakers = {s.speaker_id for s in linked_spans if s.speaker_id}
        speakers.update(speaker for e in linked_evidence for speaker in e.speaker_ids)
        if timeline_warnings:
            warnings.extend(
                warning for warning in timeline_warnings if warning.startswith("timestamp_")
            )
        candidate = MomentCandidate(
            candidate_id=_candidate_id(
                request.source_id, start, end, categories, seed.reference_ids
            ),
            proposal_index=proposal_index,
            source_id=request.source_id,
            start_sec=round(start, 3),
            end_sec=round(end, 3),
            candidate_type=candidate_type,
            seed_reference_ids=sorted(seed.reference_ids),
            event_categories=sorted(categories),
            transcript_span_ids=[s.span_id for s in linked_spans],
            speaker_ids=sorted(speakers),
            audio_evidence=audio,
            visual_evidence=visual,
            narrative_evidence=(
                [
                    NarrativeEvidence(
                        arc_id=seed.narrative_arc.arc_id,
                        category=seed.narrative_arc.category,
                        setup_span_ids=seed.narrative_arc.setup_span_ids,
                        payoff_span_ids=seed.narrative_arc.payoff_span_ids,
                        provider=seed.narrative_arc.provider,
                        model=seed.narrative_arc.model,
                        confidence=seed.narrative_arc.confidence,
                    )
                ]
                if seed.narrative_arc
                else []
            ),
            discovery_confidence=None,
            context_requirements=ContextRequirements(
                needs_prior_context=seed.needs_prior,
                needs_following_context=seed.needs_following,
                standalone_likely=(not seed.needs_prior and not seed.needs_following),
                setup_span_ids=(seed.narrative_arc.setup_span_ids if seed.narrative_arc else []),
                payoff_span_ids=(seed.narrative_arc.payoff_span_ids if seed.narrative_arc else []),
                boundary_warnings=warnings,
            ),
            generator_version=GENERATOR_VERSION,
        )
        candidates.append(candidate)

    # Remove only near-identical proposals of the same generator kind with matching evidence.
    deduplicated: list[MomentCandidate] = []
    for candidate in sorted(
        candidates, key=lambda item: (item.start_sec, item.end_sec, item.candidate_id)
    ):
        candidate_evidence = {
            item.evidence_id for item in candidate.audio_evidence + candidate.visual_evidence
        }
        duplicate_index = next(
            (
                index
                for index, prior in enumerate(deduplicated)
                if prior.candidate_type == candidate.candidate_type
                and _iou(prior, candidate) >= 0.88
                and prior.seed_reference_ids == candidate.seed_reference_ids
                and candidate_evidence
                == {item.evidence_id for item in prior.audio_evidence + prior.visual_evidence}
            ),
            None,
        )
        if duplicate_index is None:
            deduplicated.append(candidate)
        elif len(candidate.transcript_span_ids) > len(
            deduplicated[duplicate_index].transcript_span_ids
        ):
            deduplicated[duplicate_index] = candidate

    return DiscoveryResponse(
        source_id=request.source_id,
        candidates=sorted(
            deduplicated, key=lambda item: (item.start_sec, item.end_sec, item.candidate_id)
        ),
        generator_version=GENERATOR_VERSION,
        evidence_availability=evidence_availability or EvidenceAvailability(),
        timeline_warnings=timeline_warnings or [],
        semantic_provider=(embedding_provider.provider_id if embedding_provider else None),
        narrative_provider=(narrative_provider.provider_id if narrative_provider else None),
    )


def _clamp_end_ms(
    item_id: str,
    start_ms: int,
    end_ms: int,
    duration_ms: int,
    warnings: list[str],
    *,
    is_point: bool = False,
) -> tuple[int, int] | None:
    """Clamp minor container-rounding overflows within DURATION_ROUNDING_TOLERANCE_MS.

    Returns (start_ms, end_ms) on success, None if clamping collapses a non-point interval,
    or raises ValueError when the overflow exceeds tolerance (genuinely invalid timestamp).
    """
    if end_ms <= duration_ms:
        return (start_ms, end_ms)

    overflow_ms = end_ms - duration_ms
    if overflow_ms > DURATION_ROUNDING_TOLERANCE_MS:
        raise ValueError(
            f"{item_id} exceeds source duration ({end_ms}ms > {duration_ms}ms; "
            f"overflow {overflow_ms}ms exceeds {DURATION_ROUNDING_TOLERANCE_MS}ms tolerance)"
        )

    warnings.append(f"timestamp_clamped_rounding_overflow:{item_id}:{overflow_ms}ms")
    if is_point:
        return (duration_ms, duration_ms)
    if start_ms >= duration_ms:
        return None
    return (start_ms, duration_ms)


def discover_from_timeline(
    timeline: MediaTimelineV1,
    *,
    min_clip_sec: float = 15,
    max_clip_sec: float = 60,
    embedding_provider: TranscriptEmbeddingProvider | None = None,
    narrative_provider: NarrativeArcProvider | None = None,
) -> DiscoveryResponse:
    """Adapt the shared media_timeline.v1 (milliseconds) into the local discovery contract."""
    seconds = 1_000.0
    duration_ms = timeline.metadata.duration_ms
    boundary_clamp_warnings: list[str] = []

    transcript: list[TranscriptSpan] = []
    for segment in timeline.transcript:
        if not segment.text.strip() or segment.end_ms <= segment.start_ms:
            continue
        clamped = _clamp_end_ms(
            f"transcript:{segment.segment_id}",
            segment.start_ms,
            segment.end_ms,
            duration_ms,
            boundary_clamp_warnings,
        )
        if clamped is None:
            continue
        start_ms, end_ms = clamped
        transcript.append(
            TranscriptSpan(
                span_id=segment.segment_id,
                start_sec=start_ms / seconds,
                end_sec=end_ms / seconds,
                text=segment.text,
                speaker_id=segment.speaker_id,
            )
        )

    semantic_audio_category: dict[str, EventCategory] = {
        "laughter": "humor",
        "cheering": "strong_reaction",
        "applause": "strong_reaction",
        "shouting": "strong_reaction",
        "loudness_spike": "surprise",
    }
    evidence: list[EvidenceSpan] = []
    category_lookup: dict[str, EventCategory] = {
        category: category
        for category in (
            "humor",
            "unexpected_statement",
            "argument_debate",
            "surprise",
            "emotional_story",
            "strong_reaction",
            "explanation",
            "gaming_achievement",
            "gaming_failure",
            "suspense_payoff",
            "question_hook",
            "contrast",
        )
    }
    for event in timeline.audio_events:
        if event.end_ms <= event.start_ms:
            continue
        is_ml_classified = event.signal_basis == "ml_classifier"
        mapped_category: EventCategory | None = None
        details: str | None = None

        if event.kind == "loudness_spike":
            if is_ml_classified:
                mapped_category = "surprise"
                details = "ml_classifier loudness_spike"
            else:
                # Preserve deterministic RMS / unspecified spikes without claiming surprise.
                mapped_category = "audio_energy_spike"
                details = (
                    f"{event.signal_basis} loudness_spike "
                    "(non-ML audio signal; not confirmed surprise)"
                )
        elif event.kind in semantic_audio_category:
            if is_ml_classified:
                mapped_category = semantic_audio_category[event.kind]
                details = f"ml_classifier {event.kind}"
            else:
                # Do not promote non-ML signals to confirmed semantic reactions.
                mapped_category = "audio_energy_spike"
                details = (
                    f"{event.signal_basis} {event.kind} "
                    "(not ml_classifier; not confirmed semantic event)"
                )

        if mapped_category is None:
            continue
        clamped = _clamp_end_ms(
            f"audio_event:{event.event_id}",
            event.start_ms,
            event.end_ms,
            duration_ms,
            boundary_clamp_warnings,
        )
        if clamped is None:
            continue
        start_ms, end_ms = clamped
        evidence.append(
            EvidenceSpan(
                evidence_id=event.event_id,
                modality="audio",
                category=mapped_category,
                start_sec=start_ms / seconds,
                end_sec=end_ms / seconds,
                detector=event.provider,
                detector_version="media_timeline.v1",
                signal_basis=event.signal_basis,
                confidence=event.confidence,
                speaker_ids=[],
                details=details,
            )
        )

    for scene in timeline.scene_boundaries:
        if scene.end_ms <= scene.start_ms:
            continue
        clamped = _clamp_end_ms(
            f"scene:{scene.scene_index}",
            scene.start_ms,
            scene.end_ms,
            duration_ms,
            boundary_clamp_warnings,
        )
        if clamped is None:
            continue
        start_ms, end_ms = clamped
        evidence.append(
            EvidenceSpan(
                evidence_id=f"scene-{scene.scene_index}",
                modality="visual",
                category="visual_event",
                start_sec=start_ms / seconds,
                end_sec=end_ms / seconds,
                detector=scene.detector,
                detector_version="media_timeline.v1",
                confidence=scene.transition_score,
            )
        )

    for index, observation in enumerate(timeline.visual_observations):
        clamped = _clamp_end_ms(
            f"visual_observation:{index}",
            observation.pts_ms,
            observation.pts_ms,
            duration_ms,
            boundary_clamp_warnings,
            is_point=True,
        )
        if clamped is None:
            continue
        obs_pts_ms, _ = clamped
        observation_categories = [
            category_lookup[tag] for tag in observation.tags if tag in category_lookup
        ]
        if not observation_categories:
            observation_categories.append("visual_event")
        for category in observation_categories:
            evidence.append(
                EvidenceSpan(
                    evidence_id=f"visual-observation-{index}-{category}",
                    modality="visual",
                    category=category,
                    start_sec=obs_pts_ms / seconds,
                    end_sec=obs_pts_ms / seconds,
                    detector=observation.provider,
                    detector_version="media_timeline.v1",
                    confidence=observation.confidence,
                    details="; ".join([observation.summary, *observation.on_screen_text]),
                    is_point_observation=True,
                )
            )

    def stage_state(name: str) -> str:
        stage = timeline.stages.get(name)
        return stage.status if stage else "unknown"

    transcript_state = (
        "partial"
        if timeline.transcript and timeline.reliability.has_missing_transcript
        else "available"
        if timeline.transcript
        else "unavailable"
        if stage_state("asr") in {"unavailable", "skipped", "failed"}
        else "unknown"
    )
    audio_state = (
        "unavailable"
        if not timeline.metadata.has_audio
        else "failed"
        if stage_state("audio_energy") == "failed"
        else "available"
        if timeline.audio_summary is not None or timeline.audio_energy or timeline.audio_events
        else stage_state("audio_energy")
    )
    diarization_state = "available" if timeline.speakers else stage_state("diarization")
    visual_scene_state = (
        "available"
        if timeline.scene_boundaries
        else "unavailable"
        if not timeline.metadata.has_video
        else stage_state("scenes")
    )
    visual_understanding_state = (
        "partial"
        if timeline.visual_observations and timeline.reliability.has_missing_visual_observations
        else "available"
        if timeline.visual_observations
        else "unavailable"
        if stage_state("visual") in {"unavailable", "skipped"}
        else stage_state("visual")
    )
    audio_model_state = stage_state("audio_events_ml")
    alignment_state = (
        "warning"
        if timeline.reliability.av_start_skew_ms != 0 or timeline.reliability.warnings
        else "unknown"
    )
    timeline_warnings = [*timeline.reliability.warnings, *boundary_clamp_warnings]
    if timeline.reliability.av_start_skew_ms != 0:
        timeline_warnings.append(
            f"timestamp_av_start_skew_ms:{timeline.reliability.av_start_skew_ms}"
        )
    if timeline.reliability.is_vfr:
        timeline_warnings.append("source_video_is_vfr; normalized timeline timestamps are retained")

    return discover_candidates(
        DiscoveryRequest(
            source_id=timeline.source_id,
            duration_sec=timeline.metadata.duration_ms / seconds,
            transcript_spans=transcript,
            evidence_spans=evidence,
            min_clip_sec=min_clip_sec,
            max_clip_sec=max_clip_sec,
        ),
        evidence_availability=EvidenceAvailability(
            semantic_segmentation=(
                "available" if embedding_provider is not None else "lexical_fallback"
            ),
            transcript=transcript_state,
            audio_analysis=audio_state,
            audio_event_model=audio_model_state,
            diarization=diarization_state,
            visual_scene_analysis=visual_scene_state,
            visual_understanding=visual_understanding_state,
            timestamp_alignment=alignment_state,
        ),
        timeline_warnings=timeline_warnings,
        embedding_provider=embedding_provider,
        narrative_provider=narrative_provider,
    )
