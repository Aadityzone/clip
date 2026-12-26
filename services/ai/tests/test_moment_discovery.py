"""Synthetic contract checks, distinct from the real-dataset benchmark."""

import json

import pytest

from app.discovery import DiscoveryRequest, discover_candidates, discover_from_timeline
from app.discovery.evaluation import evaluate_source
from app.discovery.schemas import NarrativeArc
from app.media_intel.schema import (
    MediaMetadata,
    MediaTimelineV1,
    ReliabilityReport,
    SceneBoundary,
    TranscriptSegment,
    VisualObservation,
)


def _spans() -> list[dict[str, object]]:
    return [
        {
            "span_id": "t1",
            "start_sec": 0,
            "end_sec": 5,
            "text": "We have been trying to solve this puzzle all morning.",
            "speaker_id": "speaker-a",
            "turn_id": "turn-1",
        },
        {
            "span_id": "t2",
            "start_sec": 5.2,
            "end_sec": 10,
            "text": "The last clue points to the old bridge.",
            "speaker_id": "speaker-a",
            "turn_id": "turn-2",
        },
        {
            "span_id": "t3",
            "start_sec": 10.2,
            "end_sec": 15,
            "text": "Wait, the bridge was never on the map?",
            "speaker_id": "speaker-b",
            "turn_id": "turn-3",
        },
        {
            "span_id": "t4",
            "start_sec": 15.1,
            "end_sec": 20,
            "text": "Exactly, that changes the whole story.",
            "speaker_id": "speaker-a",
            "turn_id": "turn-4",
        },
        {
            "span_id": "t5",
            "start_sec": 21,
            "end_sec": 25,
            "text": "Then we discovered a completely different route.",
            "speaker_id": "speaker-b",
            "turn_id": "turn-5",
        },
    ]


def test_evidence_candidate_preserves_provenance_and_speakers() -> None:
    request = DiscoveryRequest(
        source_id="source-a",
        duration_sec=25,
        transcript_spans=_spans(),
        evidence_spans=[
            {
                "evidence_id": "audio-1",
                "modality": "audio",
                "category": "strong_reaction",
                "start_sec": 11,
                "end_sec": 13,
                "detector": "reaction-detector",
                "detector_version": "1.2",
                "confidence": 0.73,
                "speaker_ids": ["speaker-b"],
            },
            {
                "evidence_id": "visual-1",
                "modality": "visual",
                "category": "visual_event",
                "start_sec": 12,
                "end_sec": 14,
                "detector": "scene-change",
                "detector_version": "0.4",
                "confidence": None,
            },
        ],
        min_clip_sec=5,
        max_clip_sec=12,
    )

    response = discover_candidates(request)
    candidate = next(
        c for c in response.candidates if "audio-1" in {e.evidence_id for e in c.audio_evidence}
    )

    assert candidate.start_sec <= 11
    assert candidate.end_sec >= 14
    assert candidate.transcript_span_ids
    assert "speaker-b" in candidate.speaker_ids
    assert candidate.audio_evidence[0].confidence == 0.73
    assert candidate.visual_evidence[0].confidence is None
    assert candidate.discovery_confidence is None


def test_empty_timeline_returns_empty_candidates() -> None:
    response = discover_candidates(DiscoveryRequest(source_id="source-empty", duration_sec=30))
    assert response.candidates == []


def test_distinct_nearby_evidence_events_are_not_suppressed() -> None:
    response = discover_candidates(
        DiscoveryRequest(
            source_id="source-dense",
            duration_sec=40,
            transcript_spans=_spans(),
            evidence_spans=[
                {
                    "evidence_id": "event-a",
                    "modality": "audio",
                    "category": "humor",
                    "start_sec": 7,
                    "end_sec": 8,
                    "detector": "audio-event",
                    "detector_version": "1",
                    "confidence": 0.4,
                },
                {
                    "evidence_id": "event-b",
                    "modality": "visual",
                    "category": "gaming_achievement",
                    "start_sec": 12,
                    "end_sec": 13,
                    "detector": "game-event",
                    "detector_version": "1",
                    "confidence": 0.2,
                },
            ],
            min_clip_sec=5,
            max_clip_sec=12,
        )
    )

    first = next(
        candidate for candidate in response.candidates if "event-a" in candidate.seed_reference_ids
    )
    second = next(
        candidate for candidate in response.candidates if "event-b" in candidate.seed_reference_ids
    )
    assert first.candidate_id != second.candidate_id
    assert first.start_sec < second.end_sec and second.start_sec < first.end_sec
    assert first.start_sec != second.start_sec


def test_candidate_id_is_repeatable_and_independent_of_unrelated_seed_order() -> None:
    target_event = {
        "evidence_id": "target-event",
        "modality": "audio",
        "category": "strong_reaction",
        "start_sec": 10,
        "end_sec": 11,
        "detector": "fixture-audio",
        "detector_version": "1",
        "signal_basis": "ml_classifier",
    }
    unrelated_event = {
        "evidence_id": "unrelated-event",
        "modality": "audio",
        "category": "humor",
        "start_sec": 80,
        "end_sec": 81,
        "detector": "fixture-audio",
        "detector_version": "1",
        "signal_basis": "ml_classifier",
    }

    def target_candidate(events: list[dict[str, object]]):
        response = discover_candidates(
            DiscoveryRequest(
                source_id="stable-id-source",
                duration_sec=100,
                evidence_spans=events,
                min_clip_sec=1,
                max_clip_sec=10,
            )
        )
        return next(
            candidate
            for candidate in response.candidates
            if candidate.seed_reference_ids == ["target-event"]
        )

    first_run = target_candidate([target_event])
    repeated_run = target_candidate([target_event])
    reordered_with_unrelated = target_candidate([unrelated_event, target_event])

    assert first_run.candidate_id == repeated_run.candidate_id
    assert first_run.candidate_id == reordered_with_unrelated.candidate_id
    assert first_run.proposal_index == 0
    assert reordered_with_unrelated.proposal_index == 1


def test_candidate_times_stay_inside_source_and_output_is_chronological() -> None:
    response = discover_candidates(
        DiscoveryRequest(
            source_id="source-a",
            duration_sec=25,
            transcript_spans=_spans(),
            min_clip_sec=8,
            max_clip_sec=12,
        )
    )

    assert response.candidates == sorted(
        response.candidates,
        key=lambda item: (item.start_sec, item.end_sec, item.candidate_id),
    )
    assert all(0 <= item.start_sec < item.end_sec <= 25 for item in response.candidates)


def test_timeline_spans_past_source_duration_are_rejected() -> None:
    spans = _spans()
    spans[-1]["end_sec"] = 26
    try:
        DiscoveryRequest(source_id="source-a", duration_sec=25, transcript_spans=spans)
    except ValueError as exc:
        assert "exceeds source duration" in str(exc)
    else:
        raise AssertionError("invalid source-relative interval was accepted")


@pytest.mark.parametrize("overflow_sec", [0.01, 0.1])
def test_discovery_request_clamps_minor_evidence_end_overflow(overflow_sec: float) -> None:
    request = DiscoveryRequest(
        source_id="rounded-evidence",
        duration_sec=4,
        evidence_spans=[
            {
                "evidence_id": f"rms-{overflow_sec}",
                "modality": "audio",
                "category": "audio_energy_spike",
                "start_sec": 3.5,
                "end_sec": 4 + overflow_sec,
                "detector": "rms",
                "detector_version": "1",
                "signal_basis": "energy_rms",
            }
        ],
    )

    assert request.evidence_spans[0].end_sec == 4


def test_discovery_request_rejects_evidence_beyond_rounding_tolerance() -> None:
    with pytest.raises(ValueError, match="exceeds rounding tolerance"):
        DiscoveryRequest(
            source_id="invalid-evidence",
            duration_sec=4,
            evidence_spans=[
                {
                    "evidence_id": "rms-out-of-range",
                    "modality": "audio",
                    "category": "audio_energy_spike",
                    "start_sec": 3.5,
                    "end_sec": 4.101,
                    "detector": "rms",
                    "detector_version": "1",
                    "signal_basis": "energy_rms",
                }
            ],
        )


def test_shared_media_timeline_adapter_converts_milliseconds_and_evidence() -> None:
    timeline = MediaTimelineV1(
        project_id="project-a",
        source_id="source-a",
        created_at_iso="2026-01-01T00:00:00Z",
        metadata=MediaMetadata(
            filename="source.mp4",
            size_bytes=1,
            duration_ms=30_000,
            has_video=True,
            has_audio=True,
        ),
        transcript=[
            TranscriptSegment(
                segment_id="transcript-1",
                start_ms=2_000,
                end_ms=8_000,
                source_pts_ms=2_000,
                text="That result surprised everyone.",
                speaker_id="speaker-a",
            )
        ],
        scene_boundaries=[
            SceneBoundary(
                scene_index=0,
                start_ms=0,
                end_ms=10_000,
                source_pts_ms=0,
                transition_score=0.8,
                detector="scene-cut-v1",
            )
        ],
        visual_observations=[
            VisualObservation(
                pts_ms=5_000,
                source_pts_ms=5_000,
                summary="A player raises both hands after the final move.",
                tags=["gaming_achievement"],
                on_screen_text=["VICTORY"],
                confidence=0.9,
                provider="visual-captioner",
            )
        ],
        reliability=ReliabilityReport(),
    )

    response = discover_from_timeline(timeline, min_clip_sec=5, max_clip_sec=12)

    assert response.source_id == "source-a"
    assert any(
        evidence.evidence_id == "scene-0"
        for candidate in response.candidates
        for evidence in candidate.visual_evidence
    )
    assert any(
        evidence.category == "gaming_achievement" and "VICTORY" in (evidence.details or "")
        for candidate in response.candidates
        for evidence in candidate.visual_evidence
    )
    assert all(candidate.end_sec <= 30 for candidate in response.candidates)


def test_evaluation_reports_recall_boundary_and_context_metrics() -> None:
    metrics = evaluate_source(
        [
            {
                "start_sec": 9,
                "end_sec": 22,
                "seed_reference_ids": ["same-seed"],
                "event_categories": ["humor"],
                "proposal_index": 0,
            },
            {
                "start_sec": 9.1,
                "end_sec": 21.9,
                "seed_reference_ids": ["same-seed"],
                "event_categories": ["humor"],
                "proposal_index": 1,
            },
        ],
        [
            {
                "start_sec": 10,
                "end_sec": 20,
                "context_start_sec": 8,
                "context_end_sec": 22,
                "event_categories": ["humor"],
            }
        ],
    )

    assert metrics["recall_tiou_0.7"] == 1.0
    assert abs(float(metrics["median_start_error_sec"]) - 0.9) < 1e-9
    assert abs(float(metrics["median_end_error_sec"]) - 1.9) < 1e-9
    assert metrics["context_complete_rate"] == 0.0
    assert metrics["recall_at_5"] == 1.0
    assert metrics["duplicate_candidate_pair_count"] == 1
    assert metrics["duplicate_candidate_rate"] == 1.0
    assert metrics["category_recall_tiou_0.5"] == {"humor": 1.0}


def test_semantic_embeddings_find_a_transition_across_paraphrase() -> None:
    class FixtureEmbeddings:
        provider_id = "synthetic-semantic-fixture"

        def encode(self, texts: list[str]) -> list[list[float]]:
            assert len(texts) == 4
            return [[1, 0], [1, 0], [1, 0], [0, 1]]

    spans = [
        {**item, "span_id": f"semantic-{index}"}
        for index, item in enumerate(
            [
                {"start_sec": 0, "end_sec": 4, "text": "The mechanic repaired the engine."},
                {"start_sec": 4, "end_sec": 8, "text": "She replaced the damaged motor."},
                {"start_sec": 8, "end_sec": 12, "text": "The car finally started again."},
                {"start_sec": 12, "end_sec": 16, "text": "The recipe needs flour and water."},
                {"start_sec": 16, "end_sec": 20, "text": "Mix the dough before baking."},
            ]
        )
    ]
    response = discover_candidates(
        DiscoveryRequest(
            source_id="semantic-source",
            duration_sec=20,
            transcript_spans=spans,
            min_clip_sec=4,
            max_clip_sec=10,
        ),
        embedding_provider=FixtureEmbeddings(),
    )

    assert response.semantic_provider == "synthetic-semantic-fixture"
    assert any(candidate.candidate_type == "topic_transition" for candidate in response.candidates)


def test_narrative_setup_payoff_can_span_long_transcript_windows() -> None:
    spans = [
        {
            "span_id": f"arc-{index}",
            "start_sec": index * 10,
            "end_sec": index * 10 + 8,
            "text": f"Turn {index} continues the conversation.",
            "speaker_id": "speaker-a" if index % 2 == 0 else "speaker-b",
        }
        for index in range(14)
    ]
    response = discover_candidates(
        DiscoveryRequest(
            source_id="long-story",
            duration_sec=140,
            transcript_spans=spans,
            narrative_arcs=[
                NarrativeArc(
                    arc_id="arc-model-1",
                    category="suspense_payoff",
                    setup_span_ids=["arc-0", "arc-1"],
                    payoff_span_ids=["arc-11", "arc-12"],
                    provider="fixture-narrative-provider",
                    model="fixture-model",
                    confidence=0.64,
                )
            ],
            min_clip_sec=15,
            max_clip_sec=60,
        )
    )

    arc_candidate = next(c for c in response.candidates if c.narrative_evidence)
    assert arc_candidate.start_sec == 0
    assert arc_candidate.end_sec >= 128
    assert arc_candidate.context_requirements.setup_span_ids == ["arc-0", "arc-1"]
    assert arc_candidate.context_requirements.payoff_span_ids == ["arc-11", "arc-12"]
    assert arc_candidate.narrative_evidence[0].confidence == 0.64
    assert (
        "context_exceeds_requested_max_duration"
        in arc_candidate.context_requirements.boundary_warnings
    )


def test_long_transcript_keeps_late_cross_window_event_candidates() -> None:
    spans = [
        {
            "span_id": f"long-{index}",
            "start_sec": index * 5,
            "end_sec": index * 5 + 4,
            "text": (
                "The host explains the next step in the process."
                if index % 3
                else "A surprising result changes the plan completely."
            ),
            "speaker_id": f"speaker-{index % 2}",
        }
        for index in range(1_000)
    ]
    late_event = {
        "evidence_id": "late-event",
        "modality": "audio",
        "category": "strong_reaction",
        "start_sec": 4_970,
        "end_sec": 4_980,
        "detector": "fixture-audio-event",
        "detector_version": "1",
        "confidence": None,
    }

    response = discover_candidates(
        DiscoveryRequest(
            source_id="long-transcript",
            duration_sec=5_000,
            transcript_spans=spans,
            evidence_spans=[late_event],
            min_clip_sec=15,
            max_clip_sec=60,
        )
    )

    candidate = next(
        item for item in response.candidates if "late-event" in item.seed_reference_ids
    )
    assert candidate.start_sec <= 4_970
    assert candidate.end_sec >= 4_980
    assert candidate.end_sec <= 5_000
    assert "long-994" in candidate.transcript_span_ids


def test_serialized_media_timeline_failures_remain_explicit_and_do_not_suppress_evidence() -> None:
    timeline = MediaTimelineV1(
        project_id="project-json",
        source_id="source-json",
        created_at_iso="2026-12-25T00:00:00Z",
        metadata=MediaMetadata(
            filename="generated-fixture.mp4",
            size_bytes=100,
            duration_ms=30_000,
            has_video=True,
            has_audio=True,
        ),
        transcript=[
            TranscriptSegment(
                segment_id="speech-1",
                start_ms=1_000,
                end_ms=7_000,
                source_pts_ms=1_000,
                text="We thought the plan had failed, but it worked.",
            )
        ],
        audio_events=[
            {
                "event_id": "laugh-1",
                "kind": "laughter",
                "start_ms": 5_000,
                "end_ms": 6_000,
                "source_pts_ms": 5_000,
                "confidence": 0.7,
                "provider": "fixture-audio-model",
                "signal_basis": "ml_classifier",
            }
        ],
        scene_boundaries=[
            {
                "scene_index": 0,
                "start_ms": 0,
                "end_ms": 10_000,
                "source_pts_ms": 0,
                "transition_score": 0.8,
                "detector": "fixture-scene-detector",
            }
        ],
        reliability=ReliabilityReport(),
        stages={
            "asr": {"stage": "asr", "status": "completed", "provider": "fixture-asr"},
            "audio_energy": {
                "stage": "audio_energy",
                "status": "completed",
                "provider": "fixture-energy",
            },
            "audio_events_ml": {
                "stage": "audio_events_ml",
                "status": "completed",
                "provider": "fixture-audio-model",
            },
            "diarization": {
                "stage": "diarization",
                "status": "unavailable",
                "provider": "none",
            },
            "scenes": {"stage": "scenes", "status": "completed", "provider": "ffmpeg"},
            "visual": {
                "stage": "visual",
                "status": "unavailable",
                "provider": "none",
            },
        },
    )
    payload = json.loads(timeline.model_dump_json())
    cases: list[tuple[dict[str, object], str, str]] = []

    no_transcript = json.loads(json.dumps(payload))
    no_transcript["transcript"] = []
    no_transcript["reliability"]["has_missing_transcript"] = True
    no_transcript["stages"]["asr"]["status"] = "unavailable"
    cases.append((no_transcript, "transcript", "unavailable"))

    missing_audio = json.loads(json.dumps(payload))
    missing_audio["metadata"]["has_audio"] = False
    missing_audio["audio_events"] = []
    missing_audio["audio_energy"] = []
    missing_audio["audio_summary"] = None
    missing_audio["stages"]["audio_energy"]["status"] = "skipped"
    missing_audio["stages"]["audio_events_ml"]["status"] = "skipped"
    cases.append((missing_audio, "audio_analysis", "unavailable"))

    no_diarization = json.loads(json.dumps(payload))
    no_diarization["stages"]["diarization"]["status"] = "unavailable"
    cases.append((no_diarization, "diarization", "unavailable"))

    visual_unavailable = json.loads(json.dumps(payload))
    visual_unavailable["visual_observations"] = []
    visual_unavailable["reliability"]["has_missing_visual_observations"] = True
    visual_unavailable["stages"]["visual"]["status"] = "unavailable"
    cases.append((visual_unavailable, "visual_understanding", "unavailable"))

    partial = json.loads(json.dumps(payload))
    partial["reliability"]["has_missing_diarization"] = True
    partial["stages"]["audio_events_ml"]["status"] = "failed"
    partial["visual_observations"] = []
    cases.append((partial, "audio_event_model", "failed"))

    unreliable_clock = json.loads(json.dumps(payload))
    unreliable_clock["reliability"]["av_start_skew_ms"] = 720
    unreliable_clock["reliability"]["warnings"] = ["A/V stream starts differ by 720ms."]
    cases.append((unreliable_clock, "timestamp_alignment", "warning"))

    for raw, status_field, expected in cases:
        from_json = MediaTimelineV1.model_validate_json(json.dumps(raw))
        result = discover_from_timeline(from_json, min_clip_sec=4, max_clip_sec=12)
        assert getattr(result.evidence_availability, status_field) == expected
        assert result.candidates, f"available evidence was suppressed for {status_field}={expected}"
        assert result.source_id == "source-json"
        if status_field == "timestamp_alignment":
            assert any(
                "timestamp_av_start_skew_ms:720" in c.context_requirements.boundary_warnings
                for c in result.candidates
            )
