"""Versioned, internal intelligence-stage contracts.

These schemas adapt existing media_timeline.v1 and moment-discovery.v1 contracts. They
do not replace either upstream contract and are not exposed as public HTTP endpoints.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ScoreDimension = Literal[
    "hook_strength",
    "emotional_impact",
    "entertainment_value",
    "story_completeness",
    "context_independence",
    "surprise_novelty",
    "visual_interest",
    "audio_quality",
    "audience_relevance",
    "creator_preference_fit",
]
EvidenceModality = Literal["transcript", "speaker", "audio", "visual"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EvidenceReference(StrictModel):
    evidence_id: str = Field(min_length=1)
    modality: EvidenceModality


class CandidateNarrativeEvidence(StrictModel):
    arc_id: str
    category: str
    setup_span_ids: list[str]
    payoff_span_ids: list[str]
    provider: str
    model: str
    confidence: float | None = Field(default=None, ge=0, le=1)


class CandidateInput(StrictModel):
    candidate_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    start_sec: float = Field(ge=0)
    end_sec: float = Field(gt=0)
    candidate_type: str
    seed_reference_ids: list[str] = Field(default_factory=list)
    event_categories: list[str] = Field(default_factory=list)
    narrative_evidence: list[CandidateNarrativeEvidence] = Field(default_factory=list)
    transcript_span_ids: list[str] = Field(default_factory=list)
    speaker_ids: list[str] = Field(default_factory=list)
    evidence_refs: list[EvidenceReference] = Field(default_factory=list)
    discovery_confidence: float | None = Field(default=None, ge=0, le=1)
    needs_prior_context: bool = False
    needs_following_context: bool = False
    standalone_likely: bool = False
    setup_span_ids: list[str] = Field(default_factory=list)
    payoff_span_ids: list[str] = Field(default_factory=list)
    boundary_warnings: list[str] = Field(default_factory=list)
    generator_version: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_interval(self) -> "CandidateInput":
        if self.end_sec <= self.start_sec:
            raise ValueError("end_sec must be greater than start_sec")
        return self


class IntelligenceRequest(StrictModel):
    contract_version: Literal["intelligence-assessment.v1"] = "intelligence-assessment.v1"
    creator_id: str | None = None
    project_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    source_duration_ms: int = Field(gt=0)
    candidates: list[CandidateInput]

    @model_validator(mode="after")
    def validate_candidates(self) -> "IntelligenceRequest":
        for candidate in self.candidates:
            if candidate.source_id != self.source_id:
                raise ValueError("candidate source_id must match request source_id")
            if candidate.end_sec * 1000 > self.source_duration_ms + 1:
                raise ValueError("candidate exceeds source duration")
        return self


class Score(StrictModel):
    dimension: ScoreDimension
    value: float | None = Field(default=None, ge=0, le=1)
    confidence: float = Field(ge=0, le=1)
    method: str = Field(min_length=1)
    reason: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def explain_missing(self) -> "Score":
        if self.value is None and not self.reason:
            raise ValueError("unscored dimensions require a reason")
        return self


class SupportingEvidence(StrictModel):
    evidence_id: str = Field(min_length=1)
    modality: EvidenceModality
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    excerpt: str | None = None


class CandidateAssessment(StrictModel):
    candidate_id: str
    source_id: str
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    dimension_scores: list[Score]
    overall_score: float | None = Field(default=None, ge=0, le=1)
    ranking_score: float | None = Field(default=None, ge=0, le=1)
    creator_fit_adjustment: float = Field(default=0, ge=-0.2, le=0.2)
    personalization_confidence: float = Field(default=0, ge=0, le=1)
    confidence: float = Field(ge=0, le=1)
    uncertainty_reasons: list[str] = Field(default_factory=list)
    supporting_evidence: list[SupportingEvidence] = Field(default_factory=list)
    selection_reasons: list[str] = Field(default_factory=list)
    rejection_reasons: list[str] = Field(default_factory=list)
    scorer_version: str
    retrieval_version: str
    profile_version: str | None = None


class IntelligenceResult(StrictModel):
    contract_version: Literal["intelligence-assessment.v1"] = "intelligence-assessment.v1"
    creator_id: str | None = None
    project_id: str
    source_id: str
    assessments: list[CandidateAssessment]


class PreferenceEvent(StrictModel):
    event_id: str = Field(min_length=1)
    creator_id: str = Field(min_length=1)
    candidate_id: str = Field(min_length=1)
    kind: Literal["approved", "rejected", "edited"]
    occurred_at: str = Field(min_length=1)
    reason: str | None = None
    preferred_duration_sec: float | None = Field(default=None, gt=0)
    aspect_ratio: str | None = None
    source: str = Field(min_length=1)


class PerformanceObservation(StrictModel):
    observation_id: str = Field(min_length=1)
    creator_id: str = Field(min_length=1)
    clip_id: str = Field(min_length=1)
    platform: str = Field(min_length=1)
    metric: Literal["views", "watch_time_sec", "retention", "shares", "comments", "engagement"]
    value: float = Field(ge=0)
    observed_at: str = Field(min_length=1)
    published_at: str | None = None
    audience_size: int | None = Field(default=None, ge=0)
    impressions: int | None = Field(default=None, ge=0)
    distribution_context: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    authorized_source: str = Field(min_length=1)
