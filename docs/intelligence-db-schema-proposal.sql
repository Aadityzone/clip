-- Agent 3 schema proposal only. Database/infrastructure owner must review, adapt,
-- version, and apply this through the shared migration system.
-- Requires `CREATE EXTENSION vector` to be provisioned by the database owner.

CREATE TABLE intelligence_chunks (
    creator_id text NOT NULL,
    project_id text NOT NULL,
    source_id text NOT NULL,
    chunk_id text NOT NULL,
    segment_ids text[] NOT NULL,
    start_ms bigint NOT NULL CHECK (start_ms >= 0),
    end_ms bigint NOT NULL CHECK (end_ms > start_ms),
    text text NOT NULL,
    speaker_ids text[] NOT NULL DEFAULT '{}',
    language text,
    search_vector tsvector NOT NULL,
    chunking_version text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (creator_id, source_id, chunk_id)
);

CREATE INDEX intelligence_chunks_creator_source_time_idx
    ON intelligence_chunks (creator_id, source_id, start_ms, end_ms);
CREATE INDEX intelligence_chunks_fts_idx
    ON intelligence_chunks USING gin (search_vector);

CREATE TABLE intelligence_chunk_embeddings (
    creator_id text NOT NULL,
    source_id text NOT NULL,
    chunk_id text NOT NULL,
    embedding_model text NOT NULL,
    embedding vector NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (creator_id, source_id, chunk_id, embedding_model),
    FOREIGN KEY (creator_id, source_id, chunk_id)
        REFERENCES intelligence_chunks (creator_id, source_id, chunk_id) ON DELETE CASCADE
);

CREATE INDEX intelligence_embeddings_creator_source_model_idx
    ON intelligence_chunk_embeddings (creator_id, source_id, embedding_model);
-- Do not create a vector ANN index until the provider/model dimension and index expression
-- are agreed. Exact vector search is the safe initial path; infra owner can add HNSW after
-- retrieval recall/latency and memory are measured for the chosen embedding model.

CREATE TABLE candidate_assessments (
    creator_id text NOT NULL,
    project_id text NOT NULL,
    source_id text NOT NULL,
    candidate_id text NOT NULL,
    assessment_version text NOT NULL,
    start_ms bigint NOT NULL CHECK (start_ms >= 0),
    end_ms bigint NOT NULL CHECK (end_ms > start_ms),
    overall_score double precision CHECK (overall_score BETWEEN 0 AND 1),
    ranking_score double precision CHECK (ranking_score BETWEEN 0 AND 1),
    confidence double precision NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    creator_fit_adjustment double precision NOT NULL DEFAULT 0
        CHECK (creator_fit_adjustment BETWEEN -0.2 AND 0.2),
    personalization_confidence double precision NOT NULL DEFAULT 0
        CHECK (personalization_confidence BETWEEN 0 AND 1),
    dimension_scores jsonb NOT NULL,
    supporting_evidence jsonb NOT NULL,
    uncertainty_reasons jsonb NOT NULL,
    selection_reasons jsonb NOT NULL,
    rejection_reasons jsonb NOT NULL,
    scorer_version text NOT NULL,
    retrieval_version text NOT NULL,
    profile_version text,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (creator_id, source_id, candidate_id, assessment_version)
);

CREATE TABLE creator_preference_events (
    creator_id text NOT NULL,
    event_id text NOT NULL,
    candidate_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('approved', 'rejected', 'edited')),
    occurred_at timestamptz NOT NULL,
    reason text,
    preferred_duration_sec double precision CHECK (preferred_duration_sec > 0),
    aspect_ratio text,
    source text NOT NULL,
    event_payload jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (creator_id, event_id)
);
CREATE INDEX creator_preference_events_candidate_idx
    ON creator_preference_events (creator_id, candidate_id, occurred_at);

CREATE TABLE creator_preference_profiles (
    creator_id text NOT NULL,
    profile_version text NOT NULL,
    evidence_count integer NOT NULL CHECK (evidence_count >= 0),
    confidence double precision NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    profile jsonb NOT NULL,
    source_event_watermark text,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (creator_id, profile_version)
);

CREATE TABLE clip_performance_observations (
    creator_id text NOT NULL,
    observation_id text NOT NULL,
    clip_id text NOT NULL,
    platform text NOT NULL,
    metric text NOT NULL CHECK (metric IN
        ('views', 'watch_time_sec', 'retention', 'shares', 'comments', 'engagement')),
    value double precision NOT NULL CHECK (value >= 0),
    observed_at timestamptz NOT NULL,
    published_at timestamptz,
    audience_size bigint CHECK (audience_size >= 0),
    impressions bigint CHECK (impressions >= 0),
    authorized_source text NOT NULL,
    observation_payload jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (creator_id, observation_id)
);
CREATE INDEX clip_performance_platform_age_idx
    ON clip_performance_observations (creator_id, platform, clip_id, observed_at);

-- RLS policies are intentionally not included here. The infrastructure owner must
-- bind tenant policies to the application's actual database roles before deployment.
