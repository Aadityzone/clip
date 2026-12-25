"""Hybrid retrieval primitives and repository protocols for timestamped evidence."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from app.intelligence.chunking import TranscriptChunk
from app.intelligence.memory import CreatorPreferenceProfile
from app.intelligence.schemas import EvidenceModality, PerformanceObservation, PreferenceEvent
from app.media_intel.schema import MediaTimelineV1


@dataclass(frozen=True)
class ResolvedEvidence:
    evidence_id: str
    modality: EvidenceModality
    start_ms: int
    end_ms: int
    payload: object
    confidence: float | None
    provenance: str


@dataclass(frozen=True)
class RetrievalHit:
    chunk: TranscriptChunk
    score: float
    vector_rank: int | None
    lexical_rank: int | None


class EvidenceRepository(Protocol):
    """Internal, tenant-scoped resolver implemented by the pipeline/storage owner."""

    def get_timeline(
        self, *, creator_id: str, project_id: str, source_id: str
    ) -> MediaTimelineV1: ...

    def resolve_evidence(
        self,
        *,
        creator_id: str,
        project_id: str,
        source_id: str,
        evidence_refs: Sequence[str],
    ) -> Sequence[ResolvedEvidence]: ...


class RetrievalRepository(Protocol):
    def index_chunks(
        self,
        *,
        creator_id: str,
        project_id: str,
        source_id: str,
        chunks: Sequence[TranscriptChunk],
        embeddings: Sequence[Sequence[float]] | None,
        embedding_model: str,
    ) -> None: ...

    def search(
        self,
        *,
        creator_id: str,
        query: str,
        query_embedding: Sequence[float] | None,
        embedding_model: str | None = None,
        source_id: str | None = None,
        exclude_interval_ms: tuple[int, int] | None = None,
        limit: int = 8,
    ) -> list[RetrievalHit]: ...


class CreatorMemoryRepository(Protocol):
    def append_preference_event(self, event: PreferenceEvent) -> None: ...

    def append_performance_observation(self, observation: PerformanceObservation) -> None: ...

    def get_preference_profile(self, *, creator_id: str) -> CreatorPreferenceProfile: ...


def reciprocal_rank_fusion(
    vector_ids: Sequence[str], lexical_ids: Sequence[str], *, k: int = 60
) -> list[tuple[str, float, int | None, int | None]]:
    """Combine independent ranked lists without comparing incompatible score scales."""
    if k <= 0:
        raise ValueError("k must be positive")
    vector_rank = {item: rank for rank, item in enumerate(vector_ids, 1)}
    lexical_rank = {item: rank for rank, item in enumerate(lexical_ids, 1)}
    scores: defaultdict[str, float] = defaultdict(float)
    for item, rank in vector_rank.items():
        scores[item] += 1 / (k + rank)
    for item, rank in lexical_rank.items():
        scores[item] += 1 / (k + rank)
    return [
        (item, score, vector_rank.get(item), lexical_rank.get(item))
        for item, score in sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))
    ]
