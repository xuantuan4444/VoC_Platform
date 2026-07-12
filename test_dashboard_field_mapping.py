"""Regression tests for source-field lineage into dashboard decision support.

Run with:
    python test_dashboard_field_mapping.py
or:
    python -m pytest test_dashboard_field_mapping.py
"""

from __future__ import annotations

import json

from agents.synthesis import _decision_support
from simulation.normalizer import normalize


def _dash(items):
    aggregated = {
        "annotated_feedbacks": items,
        "summary": {"by_topic": [], "by_category": [], "by_source": []},
        "action_queue": [],
    }
    decision_support, schema_report, _alerts = _decision_support(
        aggregated=aggregated,
        alerts=[],
        trends=[],
        benchmarks=[],
        root_causes=[],
        executive_summary="summary",
        kpis={"total_feedback": len(items), "top_issue": None},
        competitive_intel=None,
        response_suggestions=[],
    )
    return decision_support, schema_report


def _feedback(**overrides):
    row = {
        "feedback_id": "fb_test",
        "source": "guardian_ecom",
        "brand": "Guardian",
        "timestamp": "2026-07-12T00:00:00+07:00",
        "text": "sample text",
        "sentiment": "negative",
        "topics": ["quality"],
        "primary_topic": "quality",
        "product_category": "skin care",
        "metadata": {},
    }
    row.update(overrides)
    return row


def _with_analysis(row, sentiment="negative", topic="quality"):
    row = dict(row)
    row.update({
        "sentiment": sentiment,
        "topics": [topic],
        "primary_topic": topic,
    })
    return row


def test_top_level_promotion_name_creates_campaign_sentiment():
    row = normalize("tiktokshop", {
        "feedback_id": "tk_1",
        "raw_text": "Deal livestream t?t",
        "timestamp": "2026-07-12T00:00:00+07:00",
        "main_category": "hair care",
        "product_name": "D?u g?i A",
        "promotion_name": "Livestream Deal",
        "rating": "5",
    })
    ds, _schema = _dash([_with_analysis(row, sentiment="positive", topic="promotion")])
    assert ds["marketing"]["campaign_sentiment"]
    assert ds["marketing"]["campaign_sentiment"][0]["campaign"] == "Livestream Deal"


def test_metadata_campaign_groups_correct_campaign():
    row = normalize("shopee", {
        "feedback_id": "sp_1",
        "raw_text": "?n",
        "timestamp": "2026-07-12T00:00:00+07:00",
        "main_category": "personal care",
        "product_name": "S?a t?m B",
        "metadata_json": json.dumps({"campaign": "Member Day"}, ensure_ascii=False),
        "rating": "4",
    })
    ds, _schema = _dash([_with_analysis(row, sentiment="neutral", topic="service")])
    rows = ds["marketing"]["campaign_sentiment"]
    assert len(rows) == 1
    assert rows[0]["campaign"] == "Member Day"
    assert rows[0]["total"] == 1


def test_top_level_product_name_creates_product_risk():
    ds, _schema = _dash([_feedback(product_name="Kem d??ng C")])
    risks = ds["commercial"]["product_risks"]
    assert len(risks) == 1
    assert risks[0]["product"] == "Kem d??ng C"


def test_metadata_product_name_kept_in_product_risk_sample_evidence():
    ds, _schema = _dash([_feedback(metadata={"product_name": "Serum D"})])
    risks = ds["commercial"]["product_risks"]
    assert len(risks) == 1
    assert risks[0]["product"] == "Serum D"
    assert risks[0]["sample_feedback"][0]["product_name"] == "Serum D"


def test_metadata_json_string_parses_product_name_and_campaign():
    row = normalize("guardian_ecom", {
        "feedback_id": "web_1",
        "raw_text": "S?n ph?m b? l?i",
        "timestamp": "2026-07-12T00:00:00+07:00",
        "main_category": "makeup",
        "metadata_json": json.dumps({"product_name": "Son E", "campaign": "7.7 Website Sale"}, ensure_ascii=False),
        "rating": "1",
    })
    ds, _schema = _dash([_with_analysis(row, sentiment="negative", topic="defect")])
    assert ds["commercial"]["product_risks"][0]["product"] == "Son E"
    assert ds["marketing"]["campaign_sentiment"][0]["campaign"] == "7.7 Website Sale"


def test_product_category_alone_does_not_create_fake_product_risk():
    ds, _schema = _dash([_feedback(product_name=None, product_category="skin care")])
    assert ds["commercial"]["product_risks"] == []


def test_no_campaign_returns_empty_campaign_sentiment_without_crash():
    ds, _schema = _dash([_feedback(product_name="Kem F", campaign=None)])
    assert ds["marketing"]["campaign_sentiment"] == []
    assert "decision_support" not in ds


def test_same_product_name_different_categories_are_separate_risks():
    ds, _schema = _dash([
        _feedback(feedback_id="fb_1", product_name="S?n ph?m G", product_category="skin care"),
        _feedback(feedback_id="fb_2", product_name="S?n ph?m G", product_category="makeup"),
    ])
    risks = ds["commercial"]["product_risks"]
    assert len(risks) == 2
    assert {risk["category"] for risk in risks} == {"skin care", "makeup"}


if __name__ == "__main__":
    tests = [name for name in globals() if name.startswith("test_")]
    for name in tests:
        globals()[name]()
    print(f"{len(tests)} tests passed")
