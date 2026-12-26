"""Proposed v1 intelligence-to-render contract models.

These are isolated handoff schemas. They do not change upstream or renderer schemas.
"""

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from app.intelligence.schemas import Score, StrictModel

SelectionState = Literal["accepted", "rejected", "review"]
DecisionBasis = Literal["creator_approval", "operator_approval", "approved_policy"]
EvidenceModality = Literal["transcript", "speaker", "audio", "visual"]


class EvidenceRef(StrictModel):
    evidence_id: str = Field(min_length=1)
    modality: EvidenceModality
    artifact_ref: str = Field(min_length=1)


class RankedAssessment(StrictModel):
    candidate_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    rank: int = Field(ge=1)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    overall_score: float | None = Field(default=None, ge=0, le=1)
    ranking_score: float | None = Field(default=None, ge=0, le=1)
    confidence: float = Field(ge=0, le=1)
    dimension_scores: list[Score]
    uncertainty_reasons: list[str] = Field(default_factory=list)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    scorer_version: str = Field(min_length=1)
    retrieval_version: str = Field(min_length=1)
    profile_version: str | None = None

    @model_validator(mode="after")
    def valid_interval(self) -> "RankedAssessment":
        if self.end_ms <= self.start_ms:
            raise ValueError("end_ms must be greater than start_ms")
        return self


class IntelligenceRankingV1(StrictModel):
    schema_version: Literal["intelligence-ranking.v1"]
    ranking_id: str = Field(min_length=1)
    creator_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    candidate_batch_ref: str = Field(min_length=1)
    timeline_ref: str = Field(min_length=1)
    assessed_at: datetime
    assessments: list[RankedAssessment]

    @model_validator(mode="after")
    def validate_order_and_scope(self) -> "IntelligenceRankingV1":
        ranks = [item.rank for item in self.assessments]
        if ranks != list(range(1, len(ranks) + 1)):
            raise ValueError("ranks must be unique, contiguous, and ordered from one")
        if any(item.source_id != self.source_id for item in self.assessments):
            raise ValueError("assessment source_id must match ranking source_id")
        return self


class SelectionDecision(StrictModel):
    candidate_id: str = Field(min_length=1)
    state: SelectionState
    decision_basis: DecisionBasis | None = None
    actor_id: str | None = None
    policy_id: str | None = None
    decided_at: datetime | None = None
    reason_codes: list[str] = Field(default_factory=list)
    feedback_event_id: str | None = None

    @model_validator(mode="after")
    def validate_authorization(self) -> "SelectionDecision":
        if self.state == "accepted":
            if self.decision_basis is None or self.decided_at is None:
                raise ValueError("accepted decision requires basis and timestamp")
            if self.decision_basis == "approved_policy" and not self.policy_id:
                raise ValueError("approved_policy acceptance requires policy_id")
            if self.decision_basis != "approved_policy" and not self.actor_id:
                raise ValueError("creator/operator approval requires actor_id")
            if not self.reason_codes:
                raise ValueError("accepted decision requires a reason code")
        if self.state == "rejected" and not self.reason_codes:
            raise ValueError("rejected decision requires a reason code")
        if self.state != "accepted" and (self.actor_id or self.policy_id):
            # Non-accepted states may still record a reviewer actor, but that actor
            # is not an authorization basis. This proposal keeps the field explicit.
            if self.decision_basis is not None:
                raise ValueError("non-accepted decision cannot carry authorization basis")
        return self


class RenderSelectionV1(StrictModel):
    schema_version: Literal["render-selection.v1"]
    selection_id: str = Field(min_length=1)
    ranking_ref: str = Field(min_length=1)
    candidate_batch_ref: str = Field(min_length=1)
    creator_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    decisions: list[SelectionDecision]

    @model_validator(mode="after")
    def unique_candidates(self) -> "RenderSelectionV1":
        ids = [item.candidate_id for item in self.decisions]
        if len(ids) != len(set(ids)):
            raise ValueError("selection must have at most one decision per candidate")
        return self


class FramingPreferences(StrictModel):
    aspect_ratio: str = Field(min_length=1)
    fit_mode: Literal["blur", "crop"]
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    frame_rate: int = Field(gt=0)


class CaptionWord(StrictModel):
    text: str = Field(min_length=1)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    speaker_id: str | None = None

    @model_validator(mode="after")
    def valid_interval(self) -> "CaptionWord":
        if self.end_ms <= self.start_ms:
            raise ValueError("caption end_ms must be greater than start_ms")
        return self


class CaptionPreferences(StrictModel):
    enabled: bool
    style: str | None = None
    words_per_line: int = Field(default=4, gt=0)
    evidence_refs: list[str] = Field(default_factory=list)
    words: list[CaptionWord] = Field(default_factory=list)

    @model_validator(mode="after")
    def enabled_requires_source(self) -> "CaptionPreferences":
        if self.enabled and (not self.evidence_refs or not self.words):
            raise ValueError("enabled captions require evidence refs and timed words")
        return self


class RenderSpec(StrictModel):
    candidate_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    selected_start_ms: int = Field(ge=0)
    selected_end_ms: int = Field(gt=0)
    evidence_refs: list[EvidenceRef] = Field(min_length=1)
    selection: SelectionDecision
    framing: FramingPreferences
    captions: CaptionPreferences
    time_map_ref: str | None = None

    @model_validator(mode="after")
    def renderable(self) -> "RenderSpec":
        if self.selected_end_ms <= self.selected_start_ms:
            raise ValueError("selected_end_ms must be greater than selected_start_ms")
        if self.selection.state != "accepted":
            raise ValueError("render spec requires accepted selection")
        return self


class RenderHandoffV1(StrictModel):
    schema_version: Literal["render-handoff.v1"]
    selection_ref: str = Field(min_length=1)
    ranking_ref: str = Field(min_length=1)
    candidate_batch_ref: str = Field(min_length=1)
    creator_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    render_specs: list[RenderSpec]

    @model_validator(mode="after")
    def validate_scope(self) -> "RenderHandoffV1":
        if any(spec.source_id != self.source_id for spec in self.render_specs):
            raise ValueError("render spec source_id must match handoff source_id")
        ids = [spec.candidate_id for spec in self.render_specs]
        if len(ids) != len(set(ids)):
            raise ValueError("handoff must contain at most one spec per candidate")
        return self
