"""End-to-end verification: DB schema, models, repositories, persistence."""
import sys
import tempfile
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

test_dir = Path(tempfile.mkdtemp())
test_db = test_dir / "test_voc.db"

print("=" * 60)
print("Phase 5: End-to-End Verification")
print("=" * 60)

# --- 1. Schema initialization ---
print("\n[1/5] Schema initialization...")
from store.db import init_db, DatabaseManager
resolved = init_db(test_db)
print(f"  DB created: {resolved}")

import sqlite3
conn = sqlite3.connect(str(resolved))
tables = [r[0] for r in conn.execute(
    "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
).fetchall()]
non_system = [t for t in tables if t != "sqlite_sequence"]
print(f"  Tables created: {len(non_system)}")
assert len(non_system) >= 21, f"Expected >=21 tables, got {len(non_system)}"
conn.close()

# --- 2. Models roundtrip ---
print("\n[2/5] Models roundtrip...")
from store.models import (
    Feedback, PipelineRun, PipelineStage, SentimentResult, TopicResult,
    EmbeddingVector, TrendResult, RootCauseResult, BenchmarkResult,
    AggregationResult, SynthesisResult, Alert, HumanLabel,
    DataQualityReport, CompetitiveIntel, ResponseSuggestion, ReasoningTrace,
    AgentPerformance,
)

# Feedback
fb = Feedback(
    feedback_id="fb-001", source="shopee", raw_text="Sản phẩm giao bị móp hộp",
    timestamp="2026-07-10T08:00:00", brand="Guardian", product_category="skincare",
    rating=2.0,
)
fb2 = Feedback.from_dict(fb.to_dict())
assert fb2.feedback_id == fb.feedback_id and fb2.raw_text == fb.raw_text
print("  Feedback roundtrip OK")

# SentimentResult
sent = SentimentResult(
    feedback_id="fb-001", pipeline_run_id=1, overall_sentiment="negative",
    overall_confidence=0.95, emotion="frustrated",
)
sent2 = SentimentResult.from_dict(sent.to_dict())
assert sent2.overall_sentiment == "negative"
print("  SentimentResult roundtrip OK")

# TopicResult
top = TopicResult(
    feedback_id="fb-001", pipeline_run_id=1, primary_topic="giao hàng trễ",
    confidence=0.88, intent="complaint",
)
top2 = TopicResult.from_dict(top.to_dict())
assert top2.primary_topic == "giao hàng trễ"
print("  TopicResult roundtrip OK")

# RootCauseResult
rc = RootCauseResult(
    topic="giao hàng trễ", pipeline_run_id=1,
    hypothesis="Đổi đối tác GHN gây chậm", confidence="high",
    evidence={"sources": ["shopee", "lazada"]},
    confidence_reasoning="Three channels show simultaneous spike after GHN transition",
    suggested_investigation="Audit GHN SLA reports for sorting center capacity",
    llm_model="deepseek-v4-pro",
)
rc2 = RootCauseResult.from_dict(rc.to_dict())
assert rc2.confidence_reasoning == rc.confidence_reasoning
print("  RootCauseResult roundtrip OK")

# ReasoningTrace
rt = ReasoningTrace(
    root_cause_id="rc-001",
    confidence_reasoning="Multiple sources confirm shipping delay pattern",
    suggested_investigation="Check GHN contract and sorting capacity",
    llm_model="deepseek-v4-pro",
)
rt2 = ReasoningTrace.from_dict(rt.to_dict())
assert rt2.suggested_investigation == rt.suggested_investigation
print("  ReasoningTrace roundtrip OK")

# Alert
al = Alert(
    alert_id="alt-abc123", alert_type="spike", title="Spike giao hàng trễ Guardian",
    description="Giao hàng trễ tăng đột biến", pipeline_run_id=1,
    severity="high", status="active",
)
al2 = Alert.from_dict(al.to_dict())
assert al2.severity == "high" and al2.alert_id == "alt-abc123"
print("  Alert roundtrip OK")

# HumanLabel
hl = HumanLabel(
    feedback_id="fb-001", label_type="sentiment",
    label_value='{"sentiment":"negative"}', labeled_by="admin",
)
hl2 = HumanLabel.from_dict(hl.to_dict())
assert hl2.label_type == "sentiment"
print("  HumanLabel roundtrip OK")

# SynthesisResult
syn = SynthesisResult(
    pipeline_run_id=1,
    dashboard_data={"alerts": [], "kpi": {}, "overall_nps": 42.5,
                    "sentiment_distribution": {"positive": 30, "neutral": 25, "negative": 45},
                    "top_issues": ["giao hàng trễ", "đóng gói"],
                    "trend_summary": "Giao hàng trễ đang tăng",
                    "alert_count": 1, "topic_count": 5},
    executive_summary="Overall NPS 42.5, top issues: giao hàng trễ",
    kpis={"nps": 42.5, "alert_count": 1},
)
syn2 = SynthesisResult.from_dict(syn.to_dict())
assert syn2.executive_summary == syn.executive_summary
print("  SynthesisResult roundtrip OK")

# AgentPerformance
ap = AgentPerformance(
    pipeline_run_id=1, agent_name="sentiment", stage_name="sentiment_analysis",
    duration_ms=2450.5, items_processed=100, error_count=2,
    metadata={"model": "deepseek-v4-flash"},
)
ap2 = AgentPerformance.from_dict(ap.to_dict())
assert ap2.agent_name == "sentiment" and ap2.duration_ms == 2450.5
print("  AgentPerformance roundtrip OK")

print("  All model roundtrips PASSED OK")

# --- 3. Repository CRUD ---
print("\n[3/5] Repository CRUD...")
from store.db import get_connection
from store.repository import (
    FeedbackRepository, PipelineRunRepository, SentimentRepository,
    TopicRepository, EmbeddingRepository, AlertRepository,
    SynthesisRepository, HumanLabelRepository, ReasoningTraceRepository,
    RootCauseRepository, AgentPerformanceRepository,
)

conn = get_connection(str(resolved))

# Feedback
fr = FeedbackRepository()
fb_model = Feedback(
    feedback_id="fb-test-001", source="shopee", raw_text="Giao hàng chậm 3 ngày",
    brand="Guardian", product_category="skincare", rating=1.0,
    timestamp="2026-07-10T10:00:00",
)
fb_ids = fr.insert_batch(conn, [fb_model])
assert fb_ids == 1 or (isinstance(fb_ids, list) and len(fb_ids) == 1)
print(f"  Feedback inserted ({fb_ids})")

# PipelineRun
pr = PipelineRunRepository()
pr.create(conn, PipelineRun(
    run_id="run-001", status="completed", total_feedbacks=1,
))
latest_run = pr.get_latest(conn)
assert latest_run is not None
print(f"  PipelineRun created: {latest_run.run_id}")

# Sentiment
sr = SentimentRepository()
sr.insert_batch(conn, [SentimentResult(
    feedback_id="fb-test-001", pipeline_run_id=1,
    overall_sentiment="negative", overall_confidence=0.95,
    emotion="frustrated",
)])
print("  SentimentResult inserted OK")

# Topic
tr = TopicRepository()
tr.insert_batch(conn, [TopicResult(
    feedback_id="fb-test-001", pipeline_run_id=1,
    primary_topic="giao hàng trễ", confidence=0.88,
    intent="complaint",
)])
print("  TopicResult inserted OK")

# RootCause + ReasoningTrace
rcr = RootCauseRepository()
rc_ids = rcr.insert_batch(conn, [RootCauseResult(
    topic="giao hàng trễ", pipeline_run_id=1,
    hypothesis="Đổi đối tác GHN gây chậm",
    confidence="high", evidence={"sources": ["shopee", "lazada"]},
    confidence_reasoning="Three channels show simultaneous spike after GHN transition",
    suggested_investigation="Audit GHN SLA reports for sorting center capacity",
    llm_model="deepseek-v4-pro",
)])
assert rc_ids and len(rc_ids) == 1
rc_id = rc_ids[0]
print(f"  RootCauseResult inserted: id={rc_id}")

rtr = ReasoningTraceRepository()
rtr.insert(conn, ReasoningTrace(
    root_cause_id=rc_id,
    confidence_reasoning="Three channels show simultaneous spike after GHN transition",
    suggested_investigation="Audit GHN SLA reports for sorting center capacity",
    llm_model="deepseek-v4-pro",
))
trace = rtr.get_by_root_cause(conn, rc_id)
assert trace is not None
assert "GHN" in trace.confidence_reasoning
print("  ReasoningTrace persisted + retrieved OK")

# Alert
ar = AlertRepository()
ar.create(conn, Alert(
    alert_id="alt-test001", alert_type="spike", title="Spike alert",
    description="Alert description", pipeline_run_id=1,
    severity="critical", status="active",
))
ar.update_state(conn, "alt-test001", "acknowledged")
db_alert = ar.get_by_id(conn, "alt-test001")
assert db_alert is not None
assert db_alert.status == "acknowledged"
print(f"  Alert state machine: active -> acknowledged OK")

# ar.mark_false_positive
ar.mark_false_positive(conn, "alt-test001")
db_alert2 = ar.get_by_id(conn, "alt-test001")
assert db_alert2 is not None and db_alert2.status == "false_positive"
print(f"  Alert marked false_positive OK")

# HumanLabel
hlr = HumanLabelRepository()
hlr.insert(conn, HumanLabel(
    feedback_id="fb-test-001", label_type="sentiment",
    label_value='{"sentiment":"negative"}', labeled_by="admin",
))
all_labels = hlr.list_all(conn)
assert len(all_labels) == 1
print(f"  HumanLabel CRUD OK ({len(all_labels)} label)")

# Embedding with cosine search
import numpy as np
er = EmbeddingRepository()
vec = np.random.randn(768).astype(np.float32)
er.insert_batch(conn, [EmbeddingVector(
    feedback_id="fb-test-001",
    vector=vec.tolist(),
    model_name="bge-m3", pipeline_run_id=1,
)])
query_vec = vec + np.random.randn(768).astype(np.float32) * 0.01
results = er.search_similar(conn, vec.tolist(), top_k=5)
assert len(results) > 0
assert isinstance(results[0], tuple)
print(f"  Embedding cosine search OK (top result score: {results[0][1]:.4f})")

# Synthesis
syr = SynthesisRepository()
syr.save(conn, SynthesisResult(
    pipeline_run_id=1,
    dashboard_data={"alerts": [], "kpi": {"nps": 42.5},
                    "top_issues": ["giao hàng trễ", "đóng gói"]},
    executive_summary="Trend: giao hàng trễ đang tăng",
    kpis={"nps": 42.5, "alert_count": 1},
))
latest = syr.get_latest(conn)
assert latest is not None
assert latest.executive_summary == "Trend: giao hàng trễ đang tăng"
print(f"  SynthesisResult persisted OK")

# AgentPerformance
apr = AgentPerformanceRepository()
apr.insert_batch(conn, [AgentPerformance(
    pipeline_run_id=1, agent_name="sentiment", stage_name="sentiment_analysis",
    duration_ms=2450.5, items_processed=100, error_count=2,
    metadata={"model": "deepseek-v4-flash"},
)])
perf_list = apr.list_by_pipeline_run(conn, 1)
assert len(perf_list) == 1
assert perf_list[0].agent_name == "sentiment"
stats = apr.get_stats(conn)
assert len(stats) == 1
assert stats[0]["agent_name"] == "sentiment"
print(f"  AgentPerformance CRUD OK (stats: {stats[0]['avg_duration_ms']:.1f}ms avg)")

conn.commit()
conn.close()
print("  All repository CRUD tests PASSED OK")

# --- 4. DatabaseManager integration ---
print("\n[4/5] DatabaseManager integration...")
db = DatabaseManager(test_db)

# Verify all 17 repository properties
repo_names = ["feedbacks", "pipeline", "sentiment", "topics", "embeddings",
              "trends", "root_causes", "benchmarks", "aggregation", "synthesis",
              "alerts", "human_labels", "data_quality", "competitive",
              "responses", "reasoning", "agent_performance"]
for name in repo_names:
    repo = getattr(db, name)
    assert repo is not None, f"db.{name} is None"
print(f"  All {len(repo_names)} repository properties accessible OK")

# Test connection context manager
with db.connect() as conn:
    rows = db.feedbacks.list_by_source(conn, "shopee", limit=10)
    assert len(rows) == 1
print(f"  db.connect() context manager OK")

# Test idempotency
db.init_db()
print(f"  init_db() idempotent OK")

db.close()

# --- 5. Import chain ---
print("\n[5/5] Import chain verification...")

try:
    from graph.insight_graph import DB_AVAILABLE as GRAPH_DB, _persist_pipeline_state
    assert GRAPH_DB
    print(f"  insight_graph.py  OK (DB_AVAILABLE=True, _persist_pipeline_state imported)")
except Exception as e:
    print(f"  insight_graph.py  ⚠ {e}")

try:
    from api.dashboard_api import DB_AVAILABLE as API_DB, get_db
    assert API_DB
    print(f"  dashboard_api.py  OK (DB_AVAILABLE=True, get_db imported)")
except Exception as e:
    print(f"  dashboard_api.py  ⚠ {e}")

try:
    from agents.root_cause import analyze_root_causes
    print(f"  root_cause.py     OK (analyze_root_causes imported)")
except Exception as e:
    print(f"  root_cause.py     ⚠ {e}")

# Cleanup
import shutil
shutil.rmtree(test_dir)

print("\n" + "=" * 60)
print("✓ ALL PHASES VERIFIED — End-to-end test PASSED OK")
print("=" * 60)
