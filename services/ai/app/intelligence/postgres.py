"""PostgreSQL/pgvector retrieval adapter for the Agent 3 schema proposal.

The infra owner must apply the reviewed SQL proposal before this adapter is enabled.
This module is intentionally not invoked by HTTP routes.
"""

import json
from collections.abc import Sequence
from dataclasses import asdict
from typing import Any

from psycopg import Connection

from app.intelligence.chunking import TranscriptChunk
from app.intelligence.memory import build_preference_profile, summarize_performance
from app.intelligence.retrieval import RetrievalHit, reciprocal_rank_fusion
from app.intelligence.schemas import PerformanceObservation, PreferenceEvent


def _vector_literal(values: Sequence[float]) -> str:
    if not values or any(not isinstance(value, (int, float)) for value in values):
        raise ValueError("embedding must contain numeric dimensions")
    return "[" + ",".join(format(float(value), ".9g") for value in values) + "]"


class PostgresRagRepository:
    """Creator-scoped chunk/embedding persistence and lexical+vector retrieval."""

    def __init__(self, connection: Connection[Any]) -> None:
        self.connection = connection

    def index_chunks(
        self,
        *,
        creator_id: str,
        project_id: str,
        source_id: str,
        chunks: Sequence[TranscriptChunk],
        embeddings: Sequence[Sequence[float]] | None,
        embedding_model: str,
    ) -> None:
        if embeddings is not None and len(chunks) != len(embeddings):
            raise ValueError("one embedding is required per transcript chunk")
        if not creator_id:
            raise ValueError("creator_id is required for creator-scoped indexing")
        with self.connection.transaction():
            with self.connection.cursor() as cursor:
                for index, chunk in enumerate(chunks):
                    cursor.execute(
                        """
                        INSERT INTO intelligence_chunks
                          (creator_id, project_id, source_id, chunk_id, segment_ids,
                           start_ms, end_ms, text, speaker_ids, language, search_vector,
                           chunking_version)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                to_tsvector('simple', %s), 'transcript-window/0.1.0')
                        ON CONFLICT (creator_id, source_id, chunk_id) DO UPDATE SET
                          project_id = EXCLUDED.project_id,
                          segment_ids = EXCLUDED.segment_ids,
                          start_ms = EXCLUDED.start_ms,
                          end_ms = EXCLUDED.end_ms,
                          text = EXCLUDED.text,
                          speaker_ids = EXCLUDED.speaker_ids,
                          language = EXCLUDED.language,
                          search_vector = EXCLUDED.search_vector,
                          updated_at = now()
                        """,
                        (
                            creator_id,
                            project_id,
                            source_id,
                            chunk.chunk_id,
                            list(chunk.segment_ids),
                            chunk.start_ms,
                            chunk.end_ms,
                            chunk.text,
                            list(chunk.speaker_ids),
                            chunk.language,
                            chunk.text,
                        ),
                    )
                    if embeddings is not None:
                        cursor.execute(
                            """
                            INSERT INTO intelligence_chunk_embeddings
                              (creator_id, source_id, chunk_id, embedding_model, embedding)
                            VALUES (%s, %s, %s, %s, %s::vector)
                            ON CONFLICT (creator_id, source_id, chunk_id, embedding_model)
                            DO UPDATE SET embedding = EXCLUDED.embedding, created_at = now()
                            """,
                            (
                                creator_id,
                                source_id,
                                chunk.chunk_id,
                                embedding_model,
                                _vector_literal(embeddings[index]),
                            ),
                        )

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
    ) -> list[RetrievalHit]:
        if not creator_id:
            raise ValueError("creator_id is required for retrieval")
        if limit < 1 or limit > 100:
            raise ValueError("limit must be between 1 and 100")
        scope_sql = " AND c.source_id = %s" if source_id is not None else ""
        scope_args: tuple[object, ...] = (source_id,) if source_id is not None else ()
        with self.connection.transaction():
            with self.connection.cursor() as cursor:
                exclusion_sql = ""
                exclusion_args: tuple[object, ...] = ()
                if exclude_interval_ms is not None:
                    exclusion_sql = " AND (c.end_ms <= %s OR c.start_ms >= %s)"
                    exclusion_args = exclude_interval_ms
                cursor.execute(
                    """
                    SELECT c.chunk_id FROM intelligence_chunks c
                    WHERE c.creator_id = %s"""
                    + scope_sql
                    + exclusion_sql
                    + """ AND c.search_vector @@ websearch_to_tsquery('simple', %s)
                    ORDER BY ts_rank_cd(c.search_vector, websearch_to_tsquery('simple', %s)) DESC,
                             c.chunk_id ASC LIMIT %s""",
                    (creator_id, *scope_args, *exclusion_args, query, query, limit),
                )
                lexical_ids = [row[0] for row in cursor.fetchall()]
                vector_ids: list[str] = []
                if query_embedding is not None and embedding_model is not None:
                    cursor.execute(
                        """
                        SELECT e.chunk_id FROM intelligence_chunk_embeddings e
                        JOIN intelligence_chunks c
                          ON c.creator_id = e.creator_id AND c.source_id = e.source_id
                         AND c.chunk_id = e.chunk_id
                        WHERE e.creator_id = %s AND e.embedding_model = %s"""
                        + scope_sql.replace("c.source_id", "e.source_id")
                        + exclusion_sql.replace("c.", "c.")
                        + " ORDER BY e.embedding <=> %s::vector LIMIT %s",
                        (
                            creator_id,
                            embedding_model,
                            *scope_args,
                            *exclusion_args,
                            _vector_literal(query_embedding),
                            limit,
                        ),
                    )
                    vector_ids = [row[0] for row in cursor.fetchall()]
                fused = reciprocal_rank_fusion(vector_ids, lexical_ids)[:limit]
                ids = [item[0] for item in fused]
                if not ids:
                    return []
                cursor.execute(
                    """
                    SELECT chunk_id, segment_ids, start_ms, end_ms, text, speaker_ids, language
                    FROM intelligence_chunks c
                    WHERE c.creator_id = %s AND c.chunk_id = ANY(%s)"""
                    + scope_sql,
                    (creator_id, ids, *scope_args),
                )
                rows = {row[0]: row for row in cursor.fetchall()}
        result: list[RetrievalHit] = []
        for chunk_id, score, vector_rank, lexical_rank in fused:
            row = rows.get(chunk_id)
            if row is None:
                continue
            result.append(
                RetrievalHit(
                    chunk=TranscriptChunk(
                        chunk_id=row[0],
                        segment_ids=tuple(row[1]),
                        start_ms=row[2],
                        end_ms=row[3],
                        text=row[4],
                        speaker_ids=tuple(row[5]),
                        language=row[6],
                    ),
                    score=score,
                    vector_rank=vector_rank,
                    lexical_rank=lexical_rank,
                )
            )
        return result


class PostgresCreatorMemoryRepository:
    """Immutable creator events plus rebuildable, versioned preference snapshots."""

    def __init__(self, connection: Connection[Any]) -> None:
        self.connection = connection

    def append_preference_event(self, event: PreferenceEvent) -> None:
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO creator_preference_events
                  (creator_id, event_id, candidate_id, kind, occurred_at, reason,
                   preferred_duration_sec, aspect_ratio, source, event_payload)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (creator_id, event_id) DO NOTHING
                """,
                (
                    event.creator_id,
                    event.event_id,
                    event.candidate_id,
                    event.kind,
                    event.occurred_at,
                    event.reason,
                    event.preferred_duration_sec,
                    event.aspect_ratio,
                    event.source,
                    json.dumps(event.model_dump(mode="json")),
                ),
            )

    def append_performance_observation(self, observation: PerformanceObservation) -> None:
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO clip_performance_observations
                  (creator_id, observation_id, clip_id, platform, metric, value,
                   observed_at, published_at, audience_size, impressions,
                   authorized_source, observation_payload)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (creator_id, observation_id) DO NOTHING
                """,
                (
                    observation.creator_id,
                    observation.observation_id,
                    observation.clip_id,
                    observation.platform,
                    observation.metric,
                    observation.value,
                    observation.observed_at,
                    observation.published_at,
                    observation.audience_size,
                    observation.impressions,
                    observation.authorized_source,
                    json.dumps(observation.model_dump(mode="json")),
                ),
            )

    def get_preference_profile(self, *, creator_id: str):
        if not creator_id:
            raise ValueError("creator_id is required for memory lookup")
        with self.connection.transaction():
            with self.connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT event_id, candidate_id, kind, occurred_at, reason,
                           preferred_duration_sec, aspect_ratio, source
                    FROM creator_preference_events
                    WHERE creator_id = %s ORDER BY occurred_at, event_id
                    """,
                    (creator_id,),
                )
                events = [
                    PreferenceEvent(
                        event_id=row[0],
                        creator_id=creator_id,
                        candidate_id=row[1],
                        kind=row[2],
                        occurred_at=row[3].isoformat(),
                        reason=row[4],
                        preferred_duration_sec=row[5],
                        aspect_ratio=row[6],
                        source=row[7],
                    )
                    for row in cursor.fetchall()
                ]
                profile = build_preference_profile(creator_id, events)
                cursor.execute(
                    """
                    INSERT INTO creator_preference_profiles
                      (creator_id, profile_version, evidence_count, confidence,
                       profile, source_event_watermark)
                    VALUES (%s, %s, %s, %s, %s::jsonb, %s)
                    ON CONFLICT (creator_id, profile_version) DO NOTHING
                    """,
                    (
                        creator_id,
                        profile.version,
                        profile.evidence_count,
                        profile.confidence,
                        json.dumps(asdict(profile)),
                        profile.event_watermark,
                    ),
                )
        return profile

    def summarize_performance(self, *, creator_id: str, platform: str):
        if not creator_id:
            raise ValueError("creator_id is required for performance lookup")
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT observation_id, clip_id, platform, metric, value, observed_at,
                       published_at, authorized_source
                FROM clip_performance_observations
                WHERE creator_id = %s AND platform = %s
                ORDER BY observed_at
                """,
                (creator_id, platform),
            )
            observations = [
                PerformanceObservation(
                    observation_id=row[0],
                    creator_id=creator_id,
                    clip_id=row[1],
                    platform=row[2],
                    metric=row[3],
                    value=row[4],
                    observed_at=row[5].isoformat(),
                    published_at=row[6].isoformat() if row[6] else None,
                    authorized_source=row[7],
                )
                for row in cursor.fetchall()
            ]
        return summarize_performance(creator_id, platform, observations)

    def save_assessments(self, result) -> None:
        if not result.creator_id:
            raise ValueError("creator_id is required for assessment persistence")
        with self.connection.transaction():
            with self.connection.cursor() as cursor:
                for item in result.assessments:
                    version = f"{item.scorer_version}+{item.retrieval_version}"
                    cursor.execute(
                        """
                        INSERT INTO candidate_assessments
                          (creator_id, project_id, source_id, candidate_id,
                           assessment_version, start_ms, end_ms, overall_score, confidence,
                           ranking_score, creator_fit_adjustment, personalization_confidence,
                           dimension_scores, supporting_evidence,
                           uncertainty_reasons, selection_reasons, rejection_reasons,
                           scorer_version, retrieval_version, profile_version)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb,
                                %s, %s, %s)
                        ON CONFLICT (creator_id, source_id, candidate_id, assessment_version)
                        DO UPDATE SET dimension_scores = EXCLUDED.dimension_scores,
                          overall_score = EXCLUDED.overall_score,
                          ranking_score = EXCLUDED.ranking_score,
                          confidence = EXCLUDED.confidence,
                          creator_fit_adjustment = EXCLUDED.creator_fit_adjustment,
                          personalization_confidence = EXCLUDED.personalization_confidence,
                          supporting_evidence = EXCLUDED.supporting_evidence,
                          uncertainty_reasons = EXCLUDED.uncertainty_reasons,
                          selection_reasons = EXCLUDED.selection_reasons,
                          rejection_reasons = EXCLUDED.rejection_reasons,
                          profile_version = EXCLUDED.profile_version,
                          created_at = now()
                        """,
                        (
                            result.creator_id,
                            result.project_id,
                            result.source_id,
                            item.candidate_id,
                            version,
                            item.start_ms,
                            item.end_ms,
                            item.overall_score,
                            item.confidence,
                            item.ranking_score,
                            item.creator_fit_adjustment,
                            item.personalization_confidence,
                            json.dumps(
                                [score.model_dump(mode="json") for score in item.dimension_scores]
                            ),
                            json.dumps(
                                [
                                    evidence.model_dump(mode="json")
                                    for evidence in item.supporting_evidence
                                ]
                            ),
                            json.dumps(item.uncertainty_reasons),
                            json.dumps(item.selection_reasons),
                            json.dumps(item.rejection_reasons),
                            item.scorer_version,
                            item.retrieval_version,
                            item.profile_version,
                        ),
                    )
