from datetime import UTC, datetime

import pytest

from app.discovery.schemas import (
    ContextRequirements,
    DiscoveryResponse,
    MomentCandidate,
)
from app.intelligence.adapters import adapt_discovery
from app.intelligence.chunking import TranscriptChunk, chunk_transcript
from app.intelligence.evaluation import dimension_mae, ndcg_at_k, pairwise_preference_accuracy
from app.intelligence.memory import build_preference_profile, summarize_performance
from app.intelligence.ranking import rank_candidates, score_candidate
from app.intelligence.retrieval import ResolvedEvidence, RetrievalHit, reciprocal_rank_fusion
from app.intelligence.schemas import (
    CandidateInput,
    EvidenceReference,
    IntelligenceRequest,
    PerformanceObservation,
    PreferenceEvent,
)
from app.intelligence.stage import EvidenceResolutionError, assess_batch
from app.media_intel.schema import (
    MediaMetadata,
    MediaTimelineV1,
    ReliabilityReport,
    TranscriptSegment,
)


def _candidate(candidate_id: str = "candidate-a", *, standalone: bool = False) -> CandidateInput:
    return CandidateInput(
        candidate_id=candidate_id,
        source_id="source-a",
        start_sec=10,
        end_sec=30,
        candidate_type="conversation_window",
        event_categories=[],
        transcript_span_ids=["transcript-a"],
        speaker_ids=["speaker-a"],
        evidence_refs=[
            EvidenceReference(evidence_id="transcript-a", modality="transcript"),
            EvidenceReference(evidence_id="audio-a", modality="audio"),
        ],
        discovery_confidence=None,
        needs_prior_context=not standalone,
        needs_following_context=False,
        standalone_likely=standalone,
        boundary_warnings=[],
        generator_version="test-generator/1",
    )


def test_chunking_preserves_segment_ids_and_source_times() -> None:
    segments = [
        TranscriptSegment(
            segment_id=f"s{i}",
            start_ms=i * 10_000,
            end_ms=i * 10_000 + 5_000,
            source_pts_ms=i * 10_000,
            text=f"Line {i}",
            speaker_id="speaker-a",
        )
        for i in range(5)
    ]
    chunks = chunk_transcript(segments, target_ms=25_000, overlap_ms=10_000)
    assert chunks[0].segment_ids == ("s0", "s1", "s2")
    assert chunks[0].start_ms == 0
    assert chunks[0].end_ms == 25_000
    assert set(segment_id for chunk in chunks for segment_id in chunk.segment_ids) == {
        "s0",
        "s1",
        "s2",
        "s3",
        "s4",
    }


def test_ranker_keeps_unsupported_dimensions_unscored_and_sorts_stably() -> None:
    assessments = rank_candidates([_candidate("b"), _candidate("a", standalone=True)])
    assert assessments[0].candidate_id == "a"
    assert assessments[0].overall_score is not None
    assert assessments[0].confidence < 0.2
    hook = next(
        score for score in assessments[0].dimension_scores if score.dimension == "hook_strength"
    )
    assert hook.value is None
    assert hook.reason
    assert "proxy" in next(
        score.reason
        for score in assessments[0].dimension_scores
        if score.dimension == "context_independence"
    )


def test_rrf_fuses_lexical_and_vector_results_without_score_comparison() -> None:
    fused = reciprocal_rank_fusion(["a", "b"], ["b", "c"])
    assert fused[0][0] == "b"
    assert fused[0][2:] == (2, 1)


def test_group_contract_adapter_preserves_identity_and_converts_duration() -> None:
    timeline = MediaTimelineV1(
        project_id="project-a",
        source_id="source-a",
        creator_id="creator-a",
        created_at_iso=datetime.now(UTC).isoformat(),
        metadata=MediaMetadata(
            filename="source.mp4",
            size_bytes=100,
            duration_ms=60_000,
            has_video=True,
            has_audio=True,
        ),
        reliability=ReliabilityReport(),
    )
    discovery = DiscoveryResponse(
        source_id="source-a",
        generator_version="moment-discovery-baseline/test",
        candidates=[
            MomentCandidate(
                candidate_id="candidate-a",
                source_id="source-a",
                start_sec=5,
                end_sec=25,
                candidate_type="conversation_window",
                seed_reference_ids=["transcript-a"],
                event_categories=[],
                transcript_span_ids=["transcript-a"],
                speaker_ids=[],
                audio_evidence=[],
                visual_evidence=[],
                discovery_confidence=None,
                context_requirements=ContextRequirements(
                    needs_prior_context=True,
                    needs_following_context=False,
                    standalone_likely=False,
                    setup_span_ids=["transcript-a"],
                    payoff_span_ids=["transcript-a"],
                ),
                narrative_evidence=[],
                generator_version="moment-discovery-baseline/test",
            )
        ],
    )
    adapted = adapt_discovery(timeline, discovery)
    assert adapted.creator_id == "creator-a"
    assert adapted.project_id == "project-a"
    assert adapted.candidates[0].start_sec == 5
    assert adapted.candidates[0].evidence_refs[0].evidence_id == "transcript-a"


class _EvidenceRepo:
    def __init__(self, *, missing: bool = False) -> None:
        self.missing = missing

    def resolve_evidence(self, **kwargs: object) -> list[ResolvedEvidence]:
        if self.missing:
            return []
        return [
            ResolvedEvidence(
                evidence_id="transcript-a",
                modality="transcript",
                start_ms=10_000,
                end_ms=20_000,
                payload=type("Segment", (), {"text": "A verified transcript line."})(),
                confidence=0.9,
                provenance="asr/test",
            ),
            ResolvedEvidence(
                evidence_id="audio-a",
                modality="audio",
                start_ms=15_000,
                end_ms=16_000,
                payload={"kind": "laughter"},
                confidence=0.7,
                provenance="audio/test",
            ),
        ]

    def get_timeline(self, **kwargs: object) -> MediaTimelineV1:
        return MediaTimelineV1(
            project_id="project-a",
            source_id="source-a",
            creator_id="creator-a",
            created_at_iso=datetime.now(UTC).isoformat(),
            metadata=MediaMetadata(
                filename="source.mp4",
                size_bytes=100,
                duration_ms=60_000,
                has_video=True,
                has_audio=True,
            ),
            transcript=[
                TranscriptSegment(
                    segment_id="setup-span",
                    start_ms=0,
                    end_ms=5_000,
                    source_pts_ms=0,
                    text="The earlier setup statement.",
                ),
                TranscriptSegment(
                    segment_id="transcript-a",
                    start_ms=15_000,
                    end_ms=20_000,
                    source_pts_ms=15_000,
                    text="The candidate statement.",
                ),
            ],
            reliability=ReliabilityReport(),
        )


class _RetrievalRepo:
    def __init__(self) -> None:
        self.indexed_chunks: list[TranscriptChunk] = []
        self.excluded: tuple[int, int] | None = None

    def index_chunks(self, **kwargs: object) -> None:
        self.indexed_chunks = list(kwargs["chunks"])

    def search(self, **kwargs: object) -> list[RetrievalHit]:
        self.excluded = kwargs["exclude_interval_ms"]
        chunk = TranscriptChunk(
            chunk_id="setup-chunk",
            segment_ids=("setup-span",),
            start_ms=0,
            end_ms=5_000,
            text="The earlier setup statement.",
            speaker_ids=(),
            language=None,
        )
        return [RetrievalHit(chunk=chunk, score=0.02, vector_rank=None, lexical_rank=1)]


def test_stage_resolves_only_referenced_evidence_and_cites_real_records() -> None:
    request = IntelligenceRequest(
        creator_id="creator-a",
        project_id="project-a",
        source_id="source-a",
        source_duration_ms=60_000,
        candidates=[_candidate()],
    )
    result = assess_batch(request, evidence_repository=_EvidenceRepo())
    assert len(result.assessments[0].supporting_evidence) == 2
    assert result.assessments[0].supporting_evidence[0].excerpt == "A verified transcript line."


def test_stage_fails_when_a_referenced_evidence_id_cannot_be_resolved() -> None:
    request = IntelligenceRequest(
        creator_id="creator-a",
        project_id="project-a",
        source_id="source-a",
        source_duration_ms=60_000,
        candidates=[_candidate()],
    )
    with pytest.raises(EvidenceResolutionError):
        assess_batch(request, evidence_repository=_EvidenceRepo(missing=True))


def test_stage_retrieves_same_source_context_and_preserves_exact_timestamps() -> None:
    request = IntelligenceRequest(
        creator_id="creator-a",
        project_id="project-a",
        source_id="source-a",
        source_duration_ms=60_000,
        candidates=[_candidate()],
    )
    retrieval = _RetrievalRepo()
    result = assess_batch(
        request,
        evidence_repository=_EvidenceRepo(),
        retrieval_repository=retrieval,
    )
    assert retrieval.excluded == (10_000, 30_000)
    context = next(
        evidence
        for evidence in result.assessments[0].supporting_evidence
        if evidence.evidence_id == "setup-span"
    )
    assert (context.start_ms, context.end_ms) == (0, 5_000)
    assert context.excerpt == "The earlier setup statement."


def test_preference_profile_is_creator_scoped_and_cold_start_safe() -> None:
    now = datetime.now(UTC).isoformat()
    events = [
        PreferenceEvent(
            event_id=f"event-{i}",
            creator_id="creator-a",
            candidate_id=f"candidate-{i}",
            kind="approved" if i < 2 else "rejected",
            occurred_at=now,
            preferred_duration_sec=30,
            aspect_ratio="9:16",
            source="human_review",
        )
        for i in range(3)
    ] + [
        PreferenceEvent(
            event_id="other-event",
            creator_id="creator-b",
            candidate_id="other-candidate",
            kind="rejected",
            occurred_at=now,
            source="human_review",
        )
    ]
    profile = build_preference_profile("creator-a", events)
    assert profile.evidence_count == 3
    assert profile.approval_rate == pytest.approx(2 / 3)
    assert profile.preferred_duration_sec == 30
    cold = build_preference_profile("new-creator", events)
    assert cold.approval_rate is None
    assert cold.confidence == 0


def test_performance_summary_does_not_treat_views_as_quality() -> None:
    observation = PerformanceObservation(
        observation_id="obs-views",
        creator_id="creator-a",
        clip_id="clip-a",
        platform="platform-a",
        metric="views",
        value=1_000_000,
        observed_at=datetime.now(UTC).isoformat(),
        authorized_source="connected_analytics",
    )
    summary = summarize_performance("creator-a", "platform-a", [observation])
    assert summary.observation_count == 1
    assert summary.mean_supplied_retention_or_engagement is None
    assert summary.metrics_present == ("views",)
    assert summary.audience_size_coverage == 0
    assert summary.impression_coverage == 0


def test_personalization_is_separate_from_quality_score() -> None:
    now = datetime.now(UTC).isoformat()
    events = [
        PreferenceEvent(
            event_id=f"event-{i}",
            creator_id="creator-a",
            candidate_id=f"old-{i}",
            kind="approved",
            occurred_at=now,
            preferred_duration_sec=20,
            source="human_review",
        )
        for i in range(3)
    ]
    profile = build_preference_profile("creator-a", events)
    candidate = _candidate("duration-20", standalone=True)
    baseline = score_candidate(candidate)
    personalized = score_candidate(candidate, preference_profile=profile)
    assert baseline.overall_score == personalized.overall_score
    assert personalized.ranking_score is not None
    assert personalized.personalization_confidence == 1
    assert personalized.profile_version == profile.version


def test_ranking_evaluation_uses_labels_and_returns_empty_metrics_as_none() -> None:
    assessments = rank_candidates([_candidate("b"), _candidate("a", standalone=True)])
    labels = {"a": 3, "b": 1}
    assert ndcg_at_k(assessments, labels, k=2) == pytest.approx(1.0)
    assert pairwise_preference_accuracy(assessments, [("a", "b")]) == 1.0
    assert ndcg_at_k(assessments, {}, k=2) is None
    assert pairwise_preference_accuracy(assessments, []) is None
    assert dimension_mae(assessments, {}) == {"sample_count": 0, "mae": None}
