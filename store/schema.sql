-- =============================================================================
-- VoC Platform — Full Schema (22 tables, 6 layers)
-- SQLite-compatible with PostgreSQL migration path (Month 3)
-- =============================================================================

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- =============================================================================
-- Layer 1: Data Ingestion
-- =============================================================================

-- 1. feedback_sources — registry of feedback channels
CREATE TABLE IF NOT EXISTS feedback_sources (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source_name     TEXT    NOT NULL UNIQUE,          -- e.g. 'shopee', 'lazada', 'hasaki', 'facebook'
    display_name    TEXT    NOT NULL,                  -- e.g. 'Shopee', 'Lazada'
    channel_type    TEXT    NOT NULL DEFAULT 'review', -- 'review', 'social', 'chat', 'survey', 'call'
    is_active       INTEGER NOT NULL DEFAULT 1,       -- 0 = disabled
    config          TEXT,                              -- JSON: auth tokens, scrape settings
    created_at      TEXT    NOT NULL DEFAULT (datetime('now')),
    updated_at      TEXT    NOT NULL DEFAULT (datetime('now'))
);

-- 2. feedbacks — normalized feedback items (matches normalize_to_schema())
CREATE TABLE IF NOT EXISTS feedbacks (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    feedback_id         TEXT    NOT NULL UNIQUE,          -- original ID from source
    source              TEXT    NOT NULL,                  -- FK → feedback_sources.source_name
    channel_type        TEXT    NOT NULL DEFAULT 'review', -- 'review', 'social', 'chat', 'survey'
    brand               TEXT    NOT NULL DEFAULT 'Guardian',
    product_category    TEXT    NOT NULL DEFAULT 'unknown',
    product_name        TEXT,                              -- canonical product display name
    campaign            TEXT,                              -- canonical campaign/policy display name
    raw_text            TEXT    NOT NULL,
    rating              REAL,                              -- 1.0–5.0
    timestamp           TEXT    NOT NULL,                  -- ISO 8601
    is_spike_event      INTEGER NOT NULL DEFAULT 0,        -- 0/1
    data_origin         TEXT    NOT NULL DEFAULT 'unknown',
    is_escalated        INTEGER NOT NULL DEFAULT 0,        -- 0/1
    is_followup_of      TEXT,                              -- feedback_id of parent
    csat_score          REAL,                              -- customer satisfaction 1-5
    handling_time_minutes REAL,
    metadata            TEXT    NOT NULL DEFAULT '{}',     -- JSON: extra source-specific fields
    pipeline_run_id     INTEGER,                           -- FK → pipeline_runs
    ingested_at         TEXT    NOT NULL DEFAULT (datetime('now')),

    FOREIGN KEY (source) REFERENCES feedback_sources(source_name),
    FOREIGN KEY (pipeline_run_id) REFERENCES pipeline_runs(id)
);
CREATE INDEX IF NOT EXISTS idx_feedbacks_source        ON feedbacks(source, ingested_at);
CREATE INDEX IF NOT EXISTS idx_feedbacks_brand          ON feedbacks(brand, timestamp);
CREATE INDEX IF NOT EXISTS idx_feedbacks_category       ON feedbacks(product_category, timestamp);
CREATE INDEX IF NOT EXISTS idx_feedbacks_timestamp      ON feedbacks(timestamp);
CREATE INDEX IF NOT EXISTS idx_feedbacks_pipeline_run   ON feedbacks(pipeline_run_id);

-- =============================================================================
-- Layer 2: Pipeline Orchestration
-- =============================================================================

-- 3. pipeline_runs — one row per pipeline execution
CREATE TABLE IF NOT EXISTS pipeline_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id          TEXT    NOT NULL UNIQUE,              -- UUID
    status          TEXT    NOT NULL DEFAULT 'queued',    -- 'queued','running','completed','failed'
    pipeline_version TEXT   NOT NULL,
    total_feedbacks  INTEGER NOT NULL DEFAULT 0,
    clean_feedbacks  INTEGER NOT NULL DEFAULT 0,
    error_count     INTEGER NOT NULL DEFAULT 0,
    errors          TEXT,                                 -- JSON array of error dicts
    summary         TEXT,                                 -- JSON: high-level run summary
    started_at      TEXT,
    finished_at     TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_pipeline_runs_status     ON pipeline_runs(status, started_at);
CREATE INDEX IF NOT EXISTS idx_pipeline_runs_created    ON pipeline_runs(created_at);

-- 4. pipeline_stages — individual stage timing/status within a run
CREATE TABLE IF NOT EXISTS pipeline_stages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    pipeline_run_id INTEGER NOT NULL,
    stage_name      TEXT    NOT NULL,                     -- e.g. 'data_quality', 'sentiment', 'synthesis'
    agent_name      TEXT,                                 -- e.g. 'sentiment_classifier', 'topic_intent'
    status          TEXT    NOT NULL DEFAULT 'pending',   -- 'pending','running','completed','failed','skipped'
    duration_ms     REAL,                                 -- wall-clock in milliseconds
    items_processed  INTEGER NOT NULL DEFAULT 0,
    error_message   TEXT,
    metadata        TEXT,                                 -- JSON: extra diagnostics
    started_at      TEXT,
    finished_at     TEXT,

    FOREIGN KEY (pipeline_run_id) REFERENCES pipeline_runs(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_pipeline_stages_run      ON pipeline_stages(pipeline_run_id);
CREATE INDEX IF NOT EXISTS idx_pipeline_stages_name     ON pipeline_stages(stage_name, pipeline_run_id);

-- =============================================================================
-- Layer 3: Agent Results
-- =============================================================================

-- 5. sentiment_results — per-feedback sentiment classification (matches classify_sentiment())
CREATE TABLE IF NOT EXISTS sentiment_results (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    feedback_id         TEXT    NOT NULL,
    overall_sentiment   TEXT    NOT NULL,                  -- 'positive', 'neutral', 'negative'
    overall_confidence  REAL    NOT NULL DEFAULT 0.0,      -- 0.0–1.0
    aspects             TEXT    NOT NULL DEFAULT '[]',     -- JSON: [{aspect, sentiment, confidence, evidence}]
    emotion             TEXT,                              -- dominant emotion label
    urgency             TEXT    NOT NULL DEFAULT '{}',     -- JSON: {is_urgent, urgency_score, reasons[]}
    competitor_mention  TEXT,                              -- JSON: {competitor_name, aspect, direction}
    sentiment_shift     TEXT,                              -- JSON: previous → current
    method              TEXT    NOT NULL DEFAULT 'llm',    -- 'llm' or 'heuristic'
    pipeline_run_id     INTEGER NOT NULL,

    FOREIGN KEY (feedback_id) REFERENCES feedbacks(feedback_id),
    FOREIGN KEY (pipeline_run_id) REFERENCES pipeline_runs(id)
);
CREATE INDEX IF NOT EXISTS idx_sentiment_feedback      ON sentiment_results(feedback_id);
CREATE INDEX IF NOT EXISTS idx_sentiment_overall        ON sentiment_results(overall_sentiment, pipeline_run_id);
CREATE INDEX IF NOT EXISTS idx_sentiment_pipeline_run   ON sentiment_results(pipeline_run_id);

-- 6. topic_results — per-feedback topic/intent classification
CREATE TABLE IF NOT EXISTS topic_results (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    feedback_id     TEXT    NOT NULL,
    primary_topic   TEXT    NOT NULL,
    topics          TEXT    NOT NULL DEFAULT '[]',         -- JSON: [{topic, confidence, keywords}]
    intent          TEXT,                                  -- 'complaint', 'inquiry', 'praise', 'suggestion'
    confidence      REAL    NOT NULL DEFAULT 0.0,
    method          TEXT    NOT NULL DEFAULT 'llm',
    pipeline_run_id INTEGER NOT NULL,

    FOREIGN KEY (feedback_id) REFERENCES feedbacks(feedback_id),
    FOREIGN KEY (pipeline_run_id) REFERENCES pipeline_runs(id)
);
CREATE INDEX IF NOT EXISTS idx_topic_feedback          ON topic_results(feedback_id);
CREATE INDEX IF NOT EXISTS idx_topic_primary           ON topic_results(primary_topic, pipeline_run_id);
CREATE INDEX IF NOT EXISTS idx_topic_pipeline_run      ON topic_results(pipeline_run_id);

-- 7. embedding_vectors — per-feedback vector embeddings (MiniLM-L12-v2, 384-dim)
CREATE TABLE IF NOT EXISTS embedding_vectors (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    feedback_id     TEXT    NOT NULL,
    vector          TEXT    NOT NULL,                      -- JSON float array [0.12, -0.34, ...]
    dimension       INTEGER NOT NULL DEFAULT 384,
    model_name      TEXT    NOT NULL DEFAULT 'paraphrase-multilingual-MiniLM-L12-v2',
    pipeline_run_id INTEGER NOT NULL,

    FOREIGN KEY (feedback_id) REFERENCES feedbacks(feedback_id),
    FOREIGN KEY (pipeline_run_id) REFERENCES pipeline_runs(id)
);
CREATE INDEX IF NOT EXISTS idx_embedding_feedback      ON embedding_vectors(feedback_id);
CREATE INDEX IF NOT EXISTS idx_embedding_pipeline_run  ON embedding_vectors(pipeline_run_id);

-- 8. trend_results — trend analysis (z_score-based, not change_pct)
CREATE TABLE IF NOT EXISTS trend_results (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    topic           TEXT    NOT NULL,
    period          TEXT    NOT NULL,                      -- '7d', '30d', 'quarter'
    z_score         REAL,
    direction       TEXT,                                  -- 'rising', 'falling', 'stable'
    magnitude       REAL    NOT NULL DEFAULT 0.0,
    is_emerging     INTEGER NOT NULL DEFAULT 0,            -- 0/1
    details         TEXT    NOT NULL DEFAULT '{}',         -- JSON: full trend data
    pipeline_run_id INTEGER NOT NULL,

    FOREIGN KEY (pipeline_run_id) REFERENCES pipeline_runs(id)
);
CREATE INDEX IF NOT EXISTS idx_trend_topic            ON trend_results(topic);
CREATE INDEX IF NOT EXISTS idx_trend_emerging         ON trend_results(is_emerging, pipeline_run_id);
CREATE INDEX IF NOT EXISTS idx_trend_pipeline_run     ON trend_results(pipeline_run_id);

-- 9. root_cause_results — root cause analysis with LLM reasoning
CREATE TABLE IF NOT EXISTS root_cause_results (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    topic               TEXT    NOT NULL,
    hypothesis          TEXT    NOT NULL,
    confidence          TEXT    NOT NULL DEFAULT 'medium', -- 'high', 'medium', 'low'
    evidence            TEXT    NOT NULL DEFAULT '{}',     -- JSON: temporal, multisource, keyword, sample_quotes
    causal_chain        TEXT,                              -- JSON: [{cause, effect, likelihood}]
    resolution          TEXT,                              -- JSON: {recommended_actions, expected_recovery_time, similar_case}
    impact_estimation   TEXT,                              -- JSON: {affected_feedback_pct, severity, reach}
    source_distribution TEXT,                              -- JSON: {source: count}
    category_distribution TEXT,                            -- JSON: {category: count}
    confidence_reasoning        TEXT,                      -- LLM's own reasoning about confidence
    suggested_investigation     TEXT,                      -- LLM's suggested next steps for investigation
    llm_model                   TEXT,                      -- which model produced this (e.g. 'deepseek-v4-pro')
    supporting_evidence_ids     TEXT,                      -- JSON array of feedback_ids
    pipeline_run_id     INTEGER NOT NULL,

    FOREIGN KEY (pipeline_run_id) REFERENCES pipeline_runs(id)
);
CREATE INDEX IF NOT EXISTS idx_root_cause_topic       ON root_cause_results(topic);
CREATE INDEX IF NOT EXISTS idx_root_cause_pipeline_run ON root_cause_results(pipeline_run_id);

-- 10. benchmark_results — competitive benchmarking
CREATE TABLE IF NOT EXISTS benchmark_results (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    category        TEXT    NOT NULL,                      -- e.g. 'delivery', 'product_quality', 'price'
    guardian_score  REAL,
    competitor_scores TEXT  NOT NULL DEFAULT '{}',         -- JSON: {hasaki: 3.2, watsons: 3.8}
    significance    TEXT,                                  -- JSON: {competitor_vs_guardian: {mean_diff, p_value, is_significant}}
    period          TEXT    NOT NULL DEFAULT '30d',
    pipeline_run_id INTEGER NOT NULL,

    FOREIGN KEY (pipeline_run_id) REFERENCES pipeline_runs(id)
);
CREATE INDEX IF NOT EXISTS idx_benchmark_category     ON benchmark_results(category, pipeline_run_id);
CREATE INDEX IF NOT EXISTS idx_benchmark_pipeline_run  ON benchmark_results(pipeline_run_id);

-- 11. aggregation_results — cross-source aggregation output
CREATE TABLE IF NOT EXISTS aggregation_results (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    summary         TEXT    NOT NULL DEFAULT '{}',         -- JSON: {total, by_topic, by_source, by_sentiment}
    by_topic        TEXT    NOT NULL DEFAULT '[]',         -- JSON array
    by_source       TEXT    NOT NULL DEFAULT '[]',         -- JSON array
    by_channel      TEXT    NOT NULL DEFAULT '[]',         -- JSON array
    cross_source    TEXT,                                  -- JSON: {entity, source_clusters}
    pipeline_run_id INTEGER NOT NULL UNIQUE,               -- one aggregation per run

    FOREIGN KEY (pipeline_run_id) REFERENCES pipeline_runs(id)
);
CREATE INDEX IF NOT EXISTS idx_aggregation_pipeline_run ON aggregation_results(pipeline_run_id);

-- =============================================================================
-- Layer 4: Synthesis & Dashboard
-- =============================================================================

-- 12. synthesis_results — unified dashboard-ready view (matches synthesize_insights())
CREATE TABLE IF NOT EXISTS synthesis_results (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    dashboard_data  TEXT    NOT NULL DEFAULT '{}',         -- JSON: full dashboard_data dict
    executive_summary TEXT,                                -- plain text summary for C-level
    kpis            TEXT    NOT NULL DEFAULT '{}',         -- JSON: {total_feedback, negative_pct, top_issue, open_alerts}
    pipeline_run_id INTEGER NOT NULL UNIQUE,               -- one synthesis per run

    FOREIGN KEY (pipeline_run_id) REFERENCES pipeline_runs(id)
);
CREATE INDEX IF NOT EXISTS idx_synthesis_pipeline_run ON synthesis_results(pipeline_run_id);

-- 13. executive_summaries — historical executive briefs (for trend tracking)
CREATE TABLE IF NOT EXISTS executive_summaries (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    summary_text    TEXT    NOT NULL,
    period_start    TEXT,
    period_end      TEXT,
    key_findings    TEXT,                                  -- JSON array of key bullets
    pipeline_run_id INTEGER NOT NULL,

    FOREIGN KEY (pipeline_run_id) REFERENCES pipeline_runs(id)
);
CREATE INDEX IF NOT EXISTS idx_exec_summary_pipeline ON executive_summaries(pipeline_run_id);

-- 14. role_views — per-department action views (matches _role_views())
CREATE TABLE IF NOT EXISTS role_views (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    role_name       TEXT    NOT NULL,                      -- 'customer_service', 'marketing', 'product', 'operations', 'executive'
    view_data       TEXT    NOT NULL DEFAULT '{}',         -- JSON: {action_queue, root_causes, alerts, benchmark, trends}
    pipeline_run_id INTEGER NOT NULL,

    FOREIGN KEY (pipeline_run_id) REFERENCES pipeline_runs(id)
);
CREATE INDEX IF NOT EXISTS idx_role_views_role         ON role_views(role_name, pipeline_run_id);
CREATE INDEX IF NOT EXISTS idx_role_views_pipeline     ON role_views(pipeline_run_id);

-- =============================================================================
-- Layer 5: Alerts & Notifications
-- =============================================================================

-- 15. alerts — alert state machine (CREATED→DEDUPED→ACTIVE→ACK→IN_PROGRESS→RESOLVED)
CREATE TABLE IF NOT EXISTS alerts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id        TEXT    NOT NULL UNIQUE,               -- UUID
    alert_type      TEXT    NOT NULL,                      -- 'sentiment_spike', 'emerging_topic', 'benchmark_threat', 'quality_drop'
    severity        TEXT    NOT NULL DEFAULT 'medium',     -- 'critical', 'high', 'medium', 'low'
    title           TEXT    NOT NULL,
    description     TEXT    NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'active',     -- 'active', 'acknowledged', 'in_progress', 'resolved', 'false_positive'
    source_data     TEXT    NOT NULL DEFAULT '{}',         -- JSON: original trend/root_cause/benchmark data
    acknowledged_by TEXT,
    acknowledged_at TEXT,
    resolved_by     TEXT,
    resolved_at     TEXT,
    resolution_note TEXT,
    is_false_positive INTEGER NOT NULL DEFAULT 0,
    pipeline_run_id INTEGER NOT NULL,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now')),

    FOREIGN KEY (pipeline_run_id) REFERENCES pipeline_runs(id)
);
CREATE INDEX IF NOT EXISTS idx_alerts_status          ON alerts(status, severity);
CREATE INDEX IF NOT EXISTS idx_alerts_type            ON alerts(alert_type, created_at);
CREATE INDEX IF NOT EXISTS idx_alerts_pipeline_run    ON alerts(pipeline_run_id);

-- 16. alert_feedback — join table: feedback items linked to alerts
CREATE TABLE IF NOT EXISTS alert_feedback (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id    TEXT    NOT NULL,
    feedback_id TEXT    NOT NULL,
    relevance   REAL    NOT NULL DEFAULT 1.0,              -- how relevant this feedback is to the alert

    FOREIGN KEY (alert_id) REFERENCES alerts(alert_id) ON DELETE CASCADE,
    FOREIGN KEY (feedback_id) REFERENCES feedbacks(feedback_id)
);
CREATE INDEX IF NOT EXISTS idx_alert_feedback_alert   ON alert_feedback(alert_id);
CREATE INDEX IF NOT EXISTS idx_alert_feedback_item    ON alert_feedback(feedback_id);

-- =============================================================================
-- Layer 6: Governance & History
-- =============================================================================

-- 17. human_labels — human review/override labels for supervised improvement
CREATE TABLE IF NOT EXISTS human_labels (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    feedback_id     TEXT    NOT NULL,
    label_type      TEXT    NOT NULL,                      -- 'sentiment', 'topic', 'spam', 'urgency', 'escalation'
    label_value     TEXT    NOT NULL,                      -- e.g. 'negative', 'delivery_issue', 'is_spam'
    labeled_by      TEXT    NOT NULL DEFAULT 'unknown',
    notes           TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now')),

    FOREIGN KEY (feedback_id) REFERENCES feedbacks(feedback_id)
);
CREATE INDEX IF NOT EXISTS idx_human_labels_feedback  ON human_labels(feedback_id);
CREATE INDEX IF NOT EXISTS idx_human_labels_type      ON human_labels(label_type, created_at);

-- 18. agent_performance — per-agent timing & quality metrics
CREATE TABLE IF NOT EXISTS agent_performance (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    pipeline_run_id INTEGER NOT NULL,
    agent_name      TEXT    NOT NULL,                      -- e.g. 'sentiment', 'topic_intent', 'root_cause'
    stage_name      TEXT    NOT NULL,
    duration_ms     REAL,
    items_processed  INTEGER NOT NULL DEFAULT 0,
    error_count     INTEGER NOT NULL DEFAULT 0,
    metadata        TEXT    NOT NULL DEFAULT '{}',         -- JSON: model info, config, extra diag

    FOREIGN KEY (pipeline_run_id) REFERENCES pipeline_runs(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_agent_perf_run         ON agent_performance(pipeline_run_id);
CREATE INDEX IF NOT EXISTS idx_agent_perf_agent       ON agent_performance(agent_name, pipeline_run_id);

-- 19. data_quality_reports — Data Quality Pipeline 6-stage report (matches QualityReport.to_dict())
CREATE TABLE IF NOT EXISTS data_quality_reports (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    pipeline_run_id         INTEGER NOT NULL UNIQUE,
    input_count             INTEGER NOT NULL DEFAULT 0,
    output_count            INTEGER NOT NULL DEFAULT 0,
    duplicates_removed      INTEGER NOT NULL DEFAULT 0,
    near_duplicates_removed INTEGER NOT NULL DEFAULT 0,
    spam_flagged            INTEGER NOT NULL DEFAULT 0,
    spam_removed            INTEGER NOT NULL DEFAULT 0,
    pii_hits                INTEGER NOT NULL DEFAULT 0,
    teencode_replacements   INTEGER NOT NULL DEFAULT 0,
    normalization_errors    INTEGER NOT NULL DEFAULT 0,
    pipeline_latency_ms     REAL    NOT NULL DEFAULT 0.0,
    dedup_rate_pct          REAL    NOT NULL DEFAULT 0.0,
    spam_rate_pct           REAL    NOT NULL DEFAULT 0.0,
    stage_details           TEXT    NOT NULL DEFAULT '{}', -- JSON: per-stage timing & counts

    FOREIGN KEY (pipeline_run_id) REFERENCES pipeline_runs(id)
);
CREATE INDEX IF NOT EXISTS idx_dq_report_pipeline_run ON data_quality_reports(pipeline_run_id);

-- 20. competitive_intel — competitive intelligence (matches competitive.py output)
CREATE TABLE IF NOT EXISTS competitive_intel (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    pipeline_run_id     INTEGER NOT NULL UNIQUE,
    category_insights   TEXT    NOT NULL DEFAULT '[]',     -- JSON array
    strategic_recommendations TEXT NOT NULL DEFAULT '[]',  -- JSON array
    executive_narrative TEXT,                              -- plain text
    threats             TEXT    NOT NULL DEFAULT '[]',     -- JSON array
    source              TEXT    NOT NULL DEFAULT 'heuristic',

    FOREIGN KEY (pipeline_run_id) REFERENCES pipeline_runs(id)
);
CREATE INDEX IF NOT EXISTS idx_comp_intel_pipeline    ON competitive_intel(pipeline_run_id);

-- 21. response_suggestions — auto-generated response templates
CREATE TABLE IF NOT EXISTS response_suggestions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    pipeline_run_id INTEGER NOT NULL,
    topic           TEXT    NOT NULL,
    template_text   TEXT    NOT NULL,
    suggested_actions TEXT  NOT NULL DEFAULT '[]',         -- JSON array
    confidence      REAL    NOT NULL DEFAULT 0.0,
    target_role     TEXT    NOT NULL DEFAULT 'customer_service',

    FOREIGN KEY (pipeline_run_id) REFERENCES pipeline_runs(id)
);
CREATE INDEX IF NOT EXISTS idx_response_sugg_topic   ON response_suggestions(topic);
CREATE INDEX IF NOT EXISTS idx_response_sugg_run     ON response_suggestions(pipeline_run_id);

-- 22. reasoning_traces — LLM reasoning preserved for audit & dashboard
CREATE TABLE IF NOT EXISTS reasoning_traces (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    root_cause_id           INTEGER NOT NULL,
    confidence_reasoning    TEXT,                           -- LLM's chain-of-thought confidence justification
    suggested_investigation TEXT,                           -- LLM's recommended next steps
    llm_model               TEXT,                           -- which model generated this
    raw_llm_response        TEXT,                           -- full LLM response (for audit)
    generated_at            TEXT    NOT NULL DEFAULT (datetime('now')),

    FOREIGN KEY (root_cause_id) REFERENCES root_cause_results(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_reasoning_root_cause ON reasoning_traces(root_cause_id);

-- =============================================================================
-- Layer 23: Ingestion Watermarks — track simulation → VoC pipeline bridge
-- =============================================================================
CREATE TABLE IF NOT EXISTS ingestion_watermarks (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    source              TEXT    NOT NULL UNIQUE,              -- source name: 'shopee', 'tiktokshop', ...
    last_landing_id     INTEGER NOT NULL DEFAULT 0,           -- last raw_events.id processed from landing.db
    last_processed_at   TEXT    NOT NULL,                     -- when last bridge run completed
    total_processed     INTEGER NOT NULL DEFAULT 0,           -- cumulative count
    last_pipeline_run_id TEXT,                               -- FK → pipeline_runs.run_id
    created_at          TEXT    NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT    NOT NULL DEFAULT (datetime('now')),

    FOREIGN KEY (source) REFERENCES feedback_sources(source_name)
);
CREATE INDEX IF NOT EXISTS idx_watermark_source ON ingestion_watermarks(source);

-- =============================================================================
-- Verification: 23 tables
-- =============================================================================
-- SELECT name FROM sqlite_master WHERE type='table' ORDER BY name;
-- Expected: alert_feedback, agent_performance, aggregation_results, alerts,
--           benchmark_results, competitive_intel, data_quality_reports,
--           embedding_vectors, executive_summaries, feedback_sources,
--           feedbacks, human_labels, ingestion_watermarks, pipeline_runs,
--           pipeline_stages, reasoning_traces, response_suggestions,
--           role_views, root_cause_results, sentiment_results,
--           synthesis_results, topic_results, trend_results
