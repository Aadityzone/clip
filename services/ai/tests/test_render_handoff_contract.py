from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.intelligence.render_contract import (
    CaptionPreferences,
    EvidenceRef,
    FramingPreferences,
    RenderHandoffV1,
    RenderSpec,
    SelectionDecision,
)


def accepted_decision() -> SelectionDecision:
    return SelectionDecision(
        candidate_id="cand-1",
        state="accepted",
        decision_basis="creator_approval",
        actor_id="creator-1",
        decided_at=datetime(2026, 12, 26, tzinfo=timezone.utc),
        reason_codes=["creator_selected"],
    )


def spec(*, decision: SelectionDecision | None = None) -> RenderSpec:
    return RenderSpec(
        candidate_id="cand-1",
        source_id="source-1",
        selected_start_ms=1000,
        selected_end_ms=6000,
        evidence_refs=[
            EvidenceRef(
                evidence_id="segment-1",
                modality="transcript",
                artifact_ref="artifact:timeline-1",
            )
        ],
        selection=decision or accepted_decision(),
        framing=FramingPreferences(
            aspect_ratio="9:16", fit_mode="blur", width=1080, height=1920, frame_rate=30
        ),
        captions=CaptionPreferences(enabled=False),
        time_map_ref="artifact:time-map-1",
    )


def test_render_spec_requires_explicit_accepted_decision() -> None:
    for state in ("review", "rejected"):
        decision = SelectionDecision(candidate_id="cand-1", state=state, reason_codes=["pending"])
        with pytest.raises(ValidationError, match="requires accepted selection"):
            spec(decision=decision)


def test_rank_score_cannot_substitute_for_approval() -> None:
    with pytest.raises(ValidationError, match="accepted decision requires basis and timestamp"):
        SelectionDecision(candidate_id="cand-1", state="accepted")


def test_accepted_selection_requires_authenticated_actor_or_policy() -> None:
    with pytest.raises(ValidationError, match="requires actor_id"):
        SelectionDecision(
            candidate_id="cand-1",
            state="accepted",
            decision_basis="operator_approval",
            decided_at=datetime(2026, 12, 26, tzinfo=timezone.utc),
            reason_codes=["approved"],
        )
    with pytest.raises(ValidationError, match="requires policy_id"):
        SelectionDecision(
            candidate_id="cand-1",
            state="accepted",
            decision_basis="approved_policy",
            decided_at=datetime(2026, 12, 26, tzinfo=timezone.utc),
            reason_codes=["policy_approved"],
        )


def test_invalid_or_empty_render_bounds_fail() -> None:
    payload = spec().model_dump()
    payload["selected_end_ms"] = 1000
    with pytest.raises(ValidationError, match="selected_end_ms must be greater"):
        RenderSpec.model_validate(payload)


def test_handoff_checks_scope_and_duplicate_candidates() -> None:
    payload = {
        "schema_version": "render-handoff.v1",
        "selection_ref": "artifact:selection-1",
        "ranking_ref": "artifact:ranking-1",
        "candidate_batch_ref": "artifact:discovery-1",
        "creator_id": "creator-1",
        "project_id": "project-1",
        "source_id": "source-1",
        "render_specs": [spec().model_dump()],
    }
    RenderHandoffV1.model_validate(payload)
    mismatch = {**payload, "render_specs": [{**spec().model_dump(), "source_id": "other"}]}
    with pytest.raises(ValidationError, match="source_id must match"):
        RenderHandoffV1.model_validate(mismatch)
    duplicate = {**payload, "render_specs": [spec().model_dump(), spec().model_dump()]}
    with pytest.raises(ValidationError, match="at most one spec"):
        RenderHandoffV1.model_validate(duplicate)


def test_enabled_captions_require_timed_evidence() -> None:
    with pytest.raises(ValidationError, match="enabled captions require"):
        CaptionPreferences(enabled=True)


def test_review_and_rejection_states_cannot_carry_authorization_basis() -> None:
    with pytest.raises(ValidationError, match="cannot carry authorization basis"):
        SelectionDecision(
            candidate_id="cand-1",
            state="review",
            decision_basis="creator_approval",
            actor_id="creator-1",
            reason_codes=["needs_review"],
        )
