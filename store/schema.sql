PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS feedback_events (
    feedback_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    brand TEXT NOT NULL,
    event_timestamp TEXT NOT NULL,
    ingested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    data_origin TEXT NOT NULL DEFAULT 'ingested',
    content_hash TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_feedback_events_timestamp
    ON feedback_events(event_timestamp);
CREATE INDEX IF NOT EXISTS idx_feedback_events_brand_source
    ON feedback_events(brand, source);
CREATE UNIQUE INDEX IF NOT EXISTS idx_feedback_events_content_hash
    ON feedback_events(content_hash);

CREATE TABLE IF NOT EXISTS analysis_runs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    analysis_as_of TEXT NOT NULL,
    window_start TEXT NOT NULL,
    feedback_count INTEGER NOT NULL,
    execution_engine TEXT NOT NULL,
    node_errors TEXT NOT NULL DEFAULT '[]',
    dashboard_payload TEXT NOT NULL,
    executive_summary TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_analysis_runs_as_of
    ON analysis_runs(analysis_as_of DESC, created_at DESC);

CREATE TABLE IF NOT EXISTS alerts (
    fingerprint TEXT PRIMARY KEY,
    brand TEXT NOT NULL,
    topic TEXT NOT NULL,
    severity TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    inactive_runs INTEGER NOT NULL DEFAULT 0,
    evidence_ids TEXT NOT NULL DEFAULT '[]',
    details TEXT NOT NULL DEFAULT '{}',
    last_run_id TEXT,
    FOREIGN KEY(last_run_id) REFERENCES analysis_runs(run_id)
);

CREATE INDEX IF NOT EXISTS idx_alerts_status ON alerts(status, severity);
