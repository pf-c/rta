CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS services (
    service_id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    tier TEXT NOT NULL,
    owner_team TEXT NOT NULL,
    oncall_channel TEXT NOT NULL,
    primary_db TEXT,
    repo_url TEXT NOT NULL,
    slo_target NUMERIC(5,2) NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS deployments (
    deployment_id TEXT PRIMARY KEY,
    service_id TEXT NOT NULL REFERENCES services(service_id),
    version TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    deployed_by TEXT NOT NULL,
    deployed_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL,
    change_summary TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alerts (
    alert_id TEXT PRIMARY KEY,
    service_id TEXT NOT NULL REFERENCES services(service_id),
    severity TEXT NOT NULL,
    title TEXT NOT NULL,
    raw_payload JSONB NOT NULL,
    status TEXT NOT NULL,
    fired_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS triage_runs (
    run_id UUID PRIMARY KEY,
    alert_text TEXT NOT NULL,
    service_hint TEXT,
    status TEXT NOT NULL,
    cache_hit BOOLEAN NOT NULL DEFAULT FALSE,
    tool_trace JSONB NOT NULL DEFAULT '[]'::jsonb,
    remediation_plan JSONB,
    operator_decision TEXT,
    operator_notes TEXT,
    latency_ms INTEGER,
    langsmith_url TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    decided_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS runbook_chunks (
    chunk_id TEXT PRIMARY KEY,
    runbook_id TEXT NOT NULL,
    title TEXT NOT NULL,
    section TEXT NOT NULL,
    service_tags TEXT[] NOT NULL DEFAULT '{}',
    severity_tags TEXT[] NOT NULL DEFAULT '{}',
    content TEXT NOT NULL,
    source_path TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    search_tsv TSVECTOR GENERATED ALWAYS AS (
        to_tsvector('english', coalesce(title, '') || ' ' || coalesce(section, '') || ' ' || content)
    ) STORED,
    embedding VECTOR(768) NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_runbook_chunks_tsv ON runbook_chunks USING GIN (search_tsv);
CREATE INDEX IF NOT EXISTS idx_runbook_chunks_hnsw ON runbook_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS idx_deployments_service_time ON deployments (service_id, deployed_at DESC);
CREATE INDEX IF NOT EXISTS idx_alerts_service_time ON alerts (service_id, fired_at DESC);
CREATE INDEX IF NOT EXISTS idx_triage_runs_created ON triage_runs (created_at DESC);
