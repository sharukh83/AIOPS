BEGIN;

CREATE TABLE IF NOT EXISTS investigations (
    investigation_id UUID PRIMARY KEY,

    deduplication_key TEXT NOT NULL UNIQUE,

    namespace TEXT NOT NULL,
    workload_kind TEXT NOT NULL,
    workload_name TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'warning',

    status TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN (
            'queued',
            'processing',
            'retrying',
            'completed',
            'failed',
            'dead_letter'
        )),

    payload JSONB NOT NULL DEFAULT '{}'::jsonb,

    retry_count INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 3,

    worker_id TEXT,
    error_message TEXT,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_investigations_status
ON investigations(status, created_at);

CREATE INDEX IF NOT EXISTS idx_investigations_workload
ON investigations(namespace, workload_name);

CREATE TABLE IF NOT EXISTS investigation_attempts (
    attempt_id BIGINT GENERATED ALWAYS AS IDENTITY
        PRIMARY KEY,

    investigation_id UUID NOT NULL
        REFERENCES investigations(investigation_id),

    attempt_number INTEGER NOT NULL,
    worker_id TEXT NOT NULL,

    status TEXT NOT NULL
        CHECK (status IN (
            'processing',
            'completed',
            'failed'
        )),

    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ,

    duration_seconds DOUBLE PRECISION,
    error_message TEXT,

    UNIQUE(investigation_id, attempt_number)
);

CREATE TABLE IF NOT EXISTS investigation_reports (
    investigation_id UUID PRIMARY KEY
        REFERENCES investigations(investigation_id),

    report_markdown TEXT NOT NULL,
    evidence TEXT,

    generated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS dead_letter_jobs (
    dead_letter_id BIGINT GENERATED ALWAYS AS IDENTITY
        PRIMARY KEY,

    investigation_id UUID NOT NULL UNIQUE
        REFERENCES investigations(investigation_id),

    failure_reason TEXT NOT NULL,
    retry_count INTEGER NOT NULL,

    failed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS investigation_outbox (
    outbox_id BIGINT GENERATED ALWAYS AS IDENTITY
        PRIMARY KEY,

    investigation_id UUID NOT NULL UNIQUE
        REFERENCES investigations(investigation_id),

    payload JSONB NOT NULL,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    published_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_outbox_unpublished
ON investigation_outbox(created_at)
WHERE published_at IS NULL;

COMMIT;
