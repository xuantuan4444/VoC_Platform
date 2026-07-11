# VoC Intelligence Platform — Production Architecture & Demo Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use compose:subagent or compose:execute to implement this plan task-by-task.

**Goal:** Thiết kế lại VoC Platform từ batch pipeline đơn giản thành nền tảng enterprise 4 lớp với 15 agent, trong đó 6 agent được implement cho demo hackathon.

**Architecture:** 4 lớp (Ingestion → Intelligence → Knowledge → Consumption), 3 pipeline latency (streaming/near-real-time/batch), stateful với historical context.

**Tech Stack:** Python 3.13, LangGraph, DeepSeek v4 (flash + pro), FastAPI, SQLite (demo) → PostgreSQL (production vision)

## Global Constraints

- DeepSeek v4 models: `deepseek-v4-flash` cho classification, `deepseek-v4-pro` cho reasoning
- Cần multimodal model (DeepSeek-VL hoặc GPT-4o) cho image analysis
- Mọi agent phải có fallback rule-based khi LLM không available
- Output tiếng Việt toàn bộ (trừ code)
- LangGraph Studio dùng cho demo trực quan

---

## 6 Agent chọn cho Demo Hackathon

| # | Agent | WOW Factor | Demo scenario |
|---|---|---|---|
| 1 | **Multimodal Analyzer** | Upload ảnh → phát hiện sản phẩm hết hạn/lỗi → alert | Giám khảo upload ảnh, system phân tích ngay |
| 2 | **Conversation Analyzer** | Phân tích emotion trajectory đa turn, resolution quality, agent performance | Upload transcript 10-turn chat → thấy khách từ tức giận → hài lòng |
| 3 | **Trend Detector** v2 | Statistical anomaly (Z-score), fix 999% bug, multi-window | Spike "giao hàng trễ" phát hiện đúng, không false positive |
| 4 | **Root Cause Investigator** v2 | Cross-source correlation, followup chain, historical lookup | Điều tra spike: giao hàng trễ trên 4 nguồn → root cause = đổi đối tác vận chuyển |
| 5 | **Alert Engine** | Detect → dedup → prioritize → dispatch qua Slack/webhook → track lifecycle | Spike phát hiện → alert đẩy về Slack channel mô phỏng → CS team nhận |
| 6 | **Competitive Intelligence** v2 | LLM-powered qualitative insights, multi-dimension scoring | "Guardian thắng về đa dạng sản phẩm, thua về tốc độ giao hàng so với Hasaki" |

---

## Kiến trúc 4 lớp (Production Vision)

### Lớp 1: Ingestion & Data Quality

```
┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐
│ Shopee   │  │ Lazada   │  │ TikTok   │  │ GrabMart │  │ CSKH API│  │ Social   │
│Connector │  │Connector │  │Connector │  │Connector │  │ Webhook │  │ Scraper  │
└────┬─────┘  └────┬─────┘  └────┬─────┘  └────┬─────┘  └────┬─────┘  └────┬─────┘
     └──────────────┴────────────┴────────────┴────────────┴────────────┘
                                      │
                           ┌──────────▼──────────┐
                           │   Message Queue      │  ← RabbitMQ / Redis Streams
                           │   (per-source topic) │
                           └──────────┬──────────┘
                                      │
                           ┌──────────▼──────────┐
                           │  Data Quality Gate   │
                           │  • Deduplication     │
                           │  • Spam/noise filter  │
                           │  • Language detect    │
                           │  • Schema validation  │
                           │  • Entity Resolution  │
                           └──────────────────────┘
```

Demo sẽ có 2 connectors: **File Watcher** (đọc JSON thư mục) và **Mock Streamer** (giả lập real-time).

### Lớp 2: Intelligence (3 pipeline)

```
                         ┌────────────┐
                         │  Raw Events │
                         └──────┬─────┘
                                │
          ┌─────────────────────┼─────────────────────┐
          ▼                     ▼                     ▼
┌─────────────────┐   ┌─────────────────┐   ┌─────────────────┐
│ STREAMING PATH  │   │ NEAR-REAL-TIME  │   │   BATCH PATH    │
│ (< 2s latency)  │   │ (30s-5min batch)│   │ (hourly/daily)  │
├─────────────────┤   ├─────────────────┤   ├─────────────────┤
│ Agent 1:        │   │ Agent 3:        │   │ Agent 12:       │
│ Sentiment       │   │ Topic/Intent    │   │ Trend Detector  │
│ Classifier      │   │ Classifier      │   │                 │
│                 │   │                 │   │ Agent 13:       │
│ Agent 2:        │   │ Agent 4:        │   │ Pattern         │
│ Urgency Scorer  │   │ Multimodal      │   │ Recognizer      │
│                 │   │ Analyzer        │   │                 │
│                 │   │                 │   │ Agent 14:       │
│                 │   │ Agent 5:        │   │ Root Cause      │
│                 │   │ Conversation    │   │ Investigator     │
│                 │   │ Analyzer        │   │                 │
│                 │   │                 │   │ Agent 15:       │
│                 │   │ Agent 6:        │   │ Correlation     │
│                 │   │ Entity Linker   │   │ Analyzer        │
│                 │   │                 │   │                 │
│                 │   │ Agent 7:        │   │ Agent 16:       │
│                 │   │ Aggregator      │   │ Competitive     │
│                 │   │                 │   │ Intelligence    │
│                 │   │                 │   │                 │
│                 │   │                 │   │ Agent 17:       │
│                 │   │                 │   │ Insight         │
│                 │   │                 │   │ Synthesizer     │
└────────┬────────┘   └────────┬────────┘   └────────┬────────┘
         │                     │                     │
         ▼                     ▼                     ▼
┌─────────────────┐   ┌─────────────────┐   ┌─────────────────┐
│ ALERT ENGINE    │   │  REAL-TIME      │   │ REPORT ENGINE   │
│ • Detect spike  │   │  DASHBOARD      │   │ • Daily briefing│
│ • Deduplicate   │   │  • Live metrics │   │ • Weekly report │
│ • Prioritize    │   │  • Sentiment    │   │ • Executive     │
│ • Dispatch      │   │    trend chart  │   │   summary       │
│ • Track lifecy. │   │  • Topic cloud  │   │ • Benchmark PDF │
└─────────────────┘   └─────────────────┘   └─────────────────┘
```

### Lớp 3: Knowledge & Context

```
┌──────────────┐  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐
│ Product      │  │ Customer     │  │ Historical   │  │ Competitor   │
│ Catalog      │  │ 360 View     │  │ Incident DB  │  │ Intelligence │
│ • SKU → name │  │ • Order hist │  │ • Past spikes │  │ • Hasaki     │
│ • Category   │  │ • Complaint  │  │ • Resolutions │  │   reviews    │
│ • Store loc  │  │   history    │  │ • Root causes │  │ • Watsons    │
│ • Supplier   │  │ • Loyalty    │  │ • Timeline    │  │   reviews    │
│              │  │ • Segment    │  │               │  │ • Trend hist │
└──────────────┘  └──────────────┘  └──────────────┘  └──────────────┘
```

### Lớp 4: Consumption & Workflow

```
┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐
│ CUSTOMER        │  │ COMMERCIAL      │  │ MARKETING       │  │ LEADERSHIP      │
│ SERVICE          │  │                 │  │                 │  │                 │
│ • Action Queue  │  │ • Benchmark     │  │ • Trend Chart   │  │ • Executive     │
│   (SLA-ranked)  │  │   tableau       │  │ • Word Cloud    │  │   Summary       │
│ • Response      │  │ • Category      │  │ • Campaign      │  │ • KPI Cards     │
│   Suggester     │  │   comparison    │  │   Impact        │  │   (total, neg%, │
│ • Escalation    │  │ • Price         │  │ • Emerging      │  │    top issue,   │
│   Rules         │  │   perception    │  │   Topics        │  │    alerts)      │
│ • Customer      │  │   gap           │  │ • Competitor    │  │ • Benchmark     │
│   History       │  │                 │  │   Watch         │  │   Radar         │
└─────────────────┘  └─────────────────┘  └─────────────────┘  └─────────────────┘
```

---

## Full 15-Agent Registry (Production)

### Nhóm A: Per-Item Analysis (chạy khi feedback vừa ingest)

| # | Agent Name | Model | Input | Output | Latency |
|---|---|---|---|---|---|
| A1 | **Sentiment Classifier** | v4-flash | raw_text + rating | `{sentiment, confidence, sarcasm_flag, sentiment_evidence}` | <1s |
| A2 | **Urgency Scorer** | Rule-based + v4-flash | sentiment + topic_prelim + metadata | `{urgency: 1-5, sla_deadline, escalation_needed}` | <0.5s |
| A3 | **Topic Classifier** | v4-flash | raw_text + sentiment | `{topics[], intent, emerging_topic_flag}` | <1s |
| A4 | **Multimodal Analyzer** | DeepSeek-VL / GPT-4o | image + raw_text | `{image_contents: [], defect_detected, expiry_date, package_condition}` | 2-5s |
| A5 | **Conversation Analyzer** | v4-flash | multi-turn transcript[] | `{emotion_trajectory, resolution_quality, agent_score, turn_count_to_resolve, escalation_point}` | 3-5s |
| A6 | **Entity Linker** | Rule-based + DB lookup | feedback metadata | `{customer_id, order_id, product_skus[], store_branch, linked_incident_id}` | <1s |

### Nhóm B: Aggregate Analysis (chạy định kỳ)

| # | Agent Name | Model | Input | Output | Frequency |
|---|---|---|---|---|---|
| B1 | **Aggregator** | Python (no LLM) | annotated items[] | `{by_brand, by_source, by_topic, by_intent, by_category}` | Per-batch |
| B2 | **Trend Detector** | Statistical (EMA+Z-score) | aggregated + timestamps | `{topic, z_score, trend_direction, change_magnitude, p_value}` | Every 5min |
| B3 | **Pattern Recognizer** | Statistical + v4-flash | aggregated across 30 days | `{recurring_issues[], cycle_period, seasonal_effect}` | Every 30min |
| B4 | **Root Cause Investigator** | v4-pro | rising topics + sentiment evidence + conversation context + historical incidents | `{root_cause_hypothesis, confidence, correlated_sources[], timeline, recommended_action}` | On spike |
| B5 | **Correlation Analyzer** | v4-flash | cross-source aggregates | `{correlation_pairs[], lag_days, lead_source}` | Every 30min |
| B6 | **Competitive Intelligence** | v4-flash | guardian + competitor annotated data | `{per_category_comparison, qualitative_insights, share_of_voice, advantage_gap[]}` | Daily |

### Nhóm C: Synthesis & Action

| # | Agent Name | Model | Input | Output | Trigger |
|---|---|---|---|---|---|
| C1 | **Alert Engine** | Rule-based + v4-flash | trends + urgency + thresholds | `{alerts[], dispatch_channel, lifecycle}` | On threshold breach |
| C2 | **Response Suggester** | v4-flash | feedback + customer history + similar_resolved_cases | `{suggested_response, tone, resolution_steps[]}` | On CS queue item |
| C3 | **Insight Synthesizer** | v4-flash | all aggregate outputs | `{role_views{}, executive_summary, dashboard_payload}` | Every 15min |

### Nhóm D: Learning & Evolution (cross-cutting)

| # | Mechanism | Description |
|---|---|---|
| D1 | **Human Feedback Loop** | Each insight has confirm/reject → stored as correction → active learning dataset |
| D2 | **Model Drift Monitor** | Track classification confidence over time → alert when accuracy drops → trigger retrain |
| D3 | **Taxonomy Evolution** | Agent đề xuất topic mới (với evidence) → admin queue → approve/reject → auto-update |
| D4 | **Knowledge Accumulation** | Resolved incidents → stored with root cause + resolution → used by Root Cause Investigator |

---

## Demo Hackathon: 6 Agent Implement

### Tổng quan logic demo

```
[Giám khảo upload data qua UI]
           │
           ▼
┌──────────────────────┐
│   STREAMING PATH     │  ← < 2s
│   A1: Sentiment      │  ← "negative, confidence 0.93"
│   A2: Urgency        │  ← "high, SLA 2h"
└───────┬──────────────┘
        │
        ▼
┌──────────────────────┐
│   NEAR-REAL-TIME     │  ← 30s batch
│   A3: Topic/Intent   │  ← "giao hàng trễ + sản phẩm lỗi"
│   A4: Multimodal     │  ← "ảnh chụp hạn dùng: 02/2026 (đã hết hạn)"
│   A5: Conversation   │  ← "emotion: angry→frustrated→satisfied, resolved at turn 5"
└───────┬──────────────┘
        │
        ▼
┌──────────────────────┐
│   BATCH PATH         │  ← on-demand or scheduled
│   B1: Aggregator     │
│   B2: Trend Detector │  ← "giao hàng trễ: Z=3.8, ↑575%, p<0.01"
│   B4: Root Cause     │  ← "đổi đối tác vận chuyển, ảnh hưởng 4 nguồn"
│   B6: Competitive    │  ← "Guardian yếu hơn Hasaki về giao hàng, mạnh hơn về đa dạng SP"
└───────┬──────────────┘
        │
        ▼
┌──────────────────────┐
│   C1: Alert Engine   │  ← dedup → prioritize HIGH → dispatch Slack
│   C3: Synthesizer    │  ← role views + executive summary
└──────────────────────┘
```

### Demo flow (kịch bản trình diễn 5 phút)

```
Phút 1: Upload 10 feedbacks (cả text + ảnh) từ file
         → Sentiment + Topic real-time, hiện trên dashboard

Phút 2: Upload 1 ảnh sản phẩm hết hạn
         → Multimodal Analyzer: "Phát hiện hạn dùng 02/2026, sản phẩm đã hết hạn 5 tháng"

Phút 3: Upload 1 transcript chat 10-turn
         → Conversation Analyzer: emotion chart từ turn 1→10

Phút 4: Chạy batch với dữ liệu spike "giao hàng trễ" (25 feedbacks, 4 nguồn)
         → Trend Detector: Z-score 3.8, p<0.01
         → Root Cause: "Nguyên nhân: đổi đối tác vận chuyển. Bằng chứng: 4 nguồn, 18/25 feedback nhắc đến
            giao chậm. Timeline: bắt đầu từ 07/07 khi đối tác mới tiếp quản."
         → Alert Engine: "CRITICAL: Giao hàng trễ tăng 575% - đã dispatch Slack #cs-alerts"

Phút 5: Competitive Intelligence
         → "Guardian score 3.2/5, Hasaki 3.8/5, Watsons 3.5/5
            Guardian mạnh: đa dạng sản phẩm (4.1), chất lượng (3.9)
            Guardian yếu: tốc độ giao hàng (2.1), đóng gói (2.4)
            Khuyến nghị: ưu tiên cải thiện fulfillment, benchmark Hasaki logistics model"
```

---

## Task List

### Phase 0: Foundation (refactor existing)

- [ ] **Task 0.1:** Tách pipeline thành 3 path (streaming/near-real-time/batch) — mỗi path có latency target riêng
- [ ] **Task 0.2:** Refactor `DeepSeekClient` thành lớp có retry + exponential backoff + timeout configurable per agent
- [ ] **Task 0.3:** Thêm DB schema cho feedback ingest (bảng `feedbacks`, `conversation_turns`, `images`)

### Phase 1: 6 Demo Agents

- [ ] **Task 1: Multimodal Analyzer (A4)** — input: image + text, output: nội dung ảnh, phát hiện khuyết tật/hạn dùng/tình trạng đóng gói
- [ ] **Task 2: Conversation Analyzer (A5)** — input: multi-turn transcript, output: emotion trajectory, resolution quality, agent score
- [ ] **Task 3: Trend Detector (B2) v2** — thay ratio thô bằng EMA + Z-score, multi-window (3d/7d/14d), fix sentinel 999%
- [ ] **Task 4: Root Cause Investigator (B4) v2** — cross-source correlation, followup chain analysis, historical incident lookup
- [ ] **Task 5: Alert Engine (C1)** — detect (threshold breach) → dedup (content hash + time window) → prioritize (severity + audience) → dispatch (webhook/console) → track lifecycle
- [ ] **Task 6: Competitive Intelligence (B6) v2** — LLM-powered qualitative insights, multi-dimension scoring (sentiment + delivery + price + quality), share of voice

### Phase 2: Demo Scenario Builder

- [ ] **Task 7: Demo Data Pack** — curated dataset 50 items cho kịch bản demo 5 phút, bao gồm: ảnh sản phẩm hết hạn, transcript 10-turn, spike 25 feedbacks giao hàng trễ, competitor data đủ 3 brand
- [ ] **Task 8: Demo Runner Script** — `scripts/demo.py` chạy toàn bộ 5-phút demo flow, in output từng agent ra console với timing

### Phase 3: Presentation Architecture

- [ ] **Task 9: Architecture Diagram** — vẽ 4-layer architecture diagram + 15-agent registry table
- [ ] **Task 10: Production Roadmap** — timeline: Phase 1 (demo) → Phase 2 (MVP) → Phase 3 (Enterprise)

#### Phase 0: Foundation — Refactor existing

<details>
<summary>Click to expand Task 0.1-0.3</summary>

### Task 0.1: Three-Latency Pipeline Architecture

**Files:**
- Create: `graph/pipeline.py` — Pipeline coordinator with 3 latency tiers
- Modify: `graph/insight_graph.py` — Add `run_streaming()`, `run_near_realtime()`, `run_batch()` entry points

**Interfaces:**
- Produces: `PipelineCoordinator.run_streaming(feedback)`, `run_near_realtime(feedbacks[])`, `run_batch(aggregated, trends)`

```python
# graph/pipeline.py
from typing import Any, Protocol

class Agent(Protocol):
    def invoke(self, state: dict[str, Any]) -> dict[str, Any]: ...

STREAMING_AGENTS: list[Agent] = [sentiment_agent, urgency_agent]
NEAR_REALTIME_AGENTS: list[Agent] = [topic_agent, multimodal_agent, conversation_agent, aggregation_agent]
BATCH_AGENTS: list[Agent] = [trend_agent, root_cause_agent, correlation_agent, competitive_agent, synthesis_agent]
```

</details>

---

### Task 1: Multimodal Analyzer (A4)

**WOW Factor:** Upload ảnh → system "nhìn thấy" sản phẩm hết hạn / lỗi / đóng gói kém

**Files:**
- Create: `agents/multimodal.py`
- Modify: `agents/common.py` — thêm `MultimodalClient` (OpenAI-compatible vision API)
- Test: data mẫu — ảnh sản phẩm mô tả bằng text (simulate do không có ảnh thật)

**Dependencies:** DeepSeek-VL API hoặc GPT-4o (multimodal endpoint)

**Interfaces:**
- Input: `{"feedback_id": str, "image_url": str | None, "image_description": str, "raw_text": str}`
- Output: `{"feedback_id": str, "image_analysis": {"contents": str, "defect_detected": bool, "expiry_concern": bool, "package_condition": str, "confidence": float}}`

**Prompt Design:**

```
System: Bạn là Multimodal Analyzer cho Guardian. Phân tích ảnh sản phẩm trong
feedback khách hàng. Tập trung vào:
1. Hạn sử dụng trên bao bì (nếu nhìn thấy)
2. Tình trạng sản phẩm (hỏng, vỡ, rò rỉ, móp méo)
3. Chất lượng đóng gói (hộp, seal, chống sốc)
4. Sự khác biệt giữa ảnh quảng cáo và ảnh thực tế

Trả JSON: {"contents": mô tả ngắn, "defect_detected": bool, "expiry_concern": bool,
"expiry_date": str|null, "package_condition": "good|damaged|poor", "confidence": 0-1}
```

</details>

---

### Task 2: Conversation Analyzer (A5)

**WOW Factor:** Upload transcript 10-turn → system vẽ emotion trajectory, đánh giá agent performance

**Files:**
- Create: `agents/conversation.py`
- Modify: `agents/common.py` — thêm `conversation_text()` giữ nguyên cấu trúc turn

**Interfaces:**
- Input: `{"feedback_id": str, "transcript": [{"turn": int, "role": "customer|agent", "text": str, "timestamp_offset_sec": int}], "resolved": bool, "csat_score": int | null}`
- Output: `{"feedback_id": str, "emotion_trajectory": [{"turn": int, "emotion": str, "intensity": 0-1}], "resolution_quality": "good|partial|poor", "agent_score": 0-10, "escalation_point": int|null, "sentiment_shift": str}`

**Prompt Design:**

```
System: Bạn là Conversation Analyst cho Guardian CSKH. Phân tích transcript chat
đa turn giữa khách hàng và agent. Không phân tích turn của agent, chỉ phân tích
turn của customer.

Nhiệm vụ:
1. Với mỗi turn của customer, gán emotion (angry/frustrated/confused/neutral/satisfied/grateful) và intensity (0-1)
2. Xác định turn nào customer sentiment bắt đầu cải thiện (resolution point)
3. Đánh giá chất lượng giải quyết: good (vấn đề được giải quyết, KH hài lòng),
   partial (giải quyết 1 phần), poor (KH vẫn không hài lòng)
4. Đánh giá agent performance: tốc độ phản hồi, mức độ hiểu vấn đề, chất lượng giải pháp
5. Phát hiện escalation point (turn mà KH bắt đầu đe dọa escalation hoặc tức giận tăng)

Trả JSON theo format output.
```

**Fallback heuristic:**
```python
EMOTION_KEYWORDS = {
    "angry": ["tức", "bực", "cay", "điên", "không thể chấp nhận", "tệ quá"],
    "frustrated": ["chán", "thất vọng", "mệt mỏi", "lần thứ", "mãi không"],
    "confused": ["không hiểu", "sao lại", "là sao", "tại sao", "?","???"],
    "neutral": ["ok", "ừ", "vâng", "dạ"],
    "satisfied": ["cảm ơn", "được ạ", "ok rồi ạ", "hiểu rồi"],
    "grateful": ["cảm ơn nhiều", "rất tốt", "tuyệt", "hài lòng", "5 sao"],
}
```

</details>

---

### Task 3: Trend Detector (B2) v2

**WOW Factor:** Spike detected chính xác — không còn false positive khi previous=0

**Files:**
- Modify: `agents/trend.py` — rewrite toàn bộ

**Interfaces (giữ nguyên signature cho backward compat):**
- Input: `aggregated: dict` — từ Aggregation Layer
- Output: `list[{"brand", "topic", "current_count", "z_score", "trend", "change_pct", "is_significant", "evidence_ids"}]`

**Algorithm:**

```python
# Thay thế ratio thô bằng EMA + Z-score + min sample

class TrendDetector:
    def __init__(self, window_days: int = 3, min_samples: int = 3, z_threshold: float = 2.0):
        self.window_days = window_days
        self.min_samples = min_samples      # ← Fix: không báo trend khi < min_samples
        self.z_threshold = z_threshold       # ← Fix: dùng Z-score thay vì ratio

    def analyze(self, aggregated, historical_counts=None):
        for (brand, topic), items in grouped:
            current_count = len(items_in_window)
            baseline = historical_counts.get((brand, topic), {})

            if current_count < self.min_samples:
                continue  # ← Không báo trend khi quá ít mẫu

            # EMA smoothing
            ema_alpha = 0.3
            smoothed = ema_alpha * current_count + (1 - ema_alpha) * baseline.get("ema", current_count)
            baseline_mean = baseline.get("mean", 0)
            baseline_std = baseline.get("std", 1.0)

            z_score = (current_count - baseline_mean) / max(baseline_std, 0.01)

            change_pct = ((current_count - baseline_mean) / max(baseline_mean, 1)) * 100

            trend = "rising" if z_score > self.z_threshold else (
                "falling" if z_score < -self.z_threshold else "stable"
            )

            is_significant = abs(z_score) > self.z_threshold and current_count >= self.min_samples
```

**Các window:**
- `WINDOW_7D`: 7-day rolling — phát hiện weekly pattern
- `WINDOW_3D`: 3-day rolling — phát hiện spike nhanh
- `WINDOW_24H`: 24-hour — real-time alert

</details>

---

### Task 4: Root Cause Investigator (B4) v2

**WOW Factor:** Spike 1 topic xuất hiện đồng thời trên 4 nguồn → agent tự suy luận nguyên nhân từ cross-source evidence

**Files:**
- Rewrite: `agents/root_cause.py`

**Interfaces:**
- Input: `aggregated`, `trends[]`, `conversation_analyses[]`, `historical_incidents[]`
- Output: `{"topic", "root_cause_hypothesis", "confidence", "cross_source_correlation": {source: count}, "followup_chain_depth", "timeline": [{date, count, source}], "recommended_action"}`

**Prompt Design:**

```
System: Bạn là Root Cause Investigator cho Guardian retail. Nhiệm vụ: với mỗi
topic đang rising, tìm nguyên nhân gốc bằng cách phân tích evidence từ nhiều
nguồn.

QUY TẮC:
1. KHÔNG suy đoán khi không có evidence
2. Ưu tiên cross-source signal: nếu cùng vấn đề xuất hiện trên ≥3 nguồn cùng
   lúc → confidence HIGH
3. Với conversational data, theo dõi followup chain: nếu nhiều ticket followup
   cùng 1 incident chưa resolved → tăng confidence
4. So sánh với historical incidents tương tự → nếu pattern trùng → reference
   resolution cũ
5. Timeline: xác định chính xác ngày bắt đầu spike → đối chiếu với sự kiện
   nội bộ (đổi đối tác, release app mới, thay đổi chính sách)

Input bạn nhận:
- topic đang rising
- sentiment breakdown (tỷ lệ negative theo nguồn)
- sample quotes từ representative feedbacks
- source distribution (feedback đến từ đâu)
- category distribution (ảnh hưởng đến sản phẩm nào)
- followup chain info (có ticket nào là followup của incident chưa xong?)
- conversation analyses (có transcript nào cho thấy timeline escalation?)

Trả JSON: {topic, root_cause_hypothesis, confidence (high|medium|low),
supporting_evidence: [{source, quote, reason}], cross_source_signals: [{source, count}],
timeline: [{date, count}], recommended_action, similar_past_incidents: [{id, resolution}]}
```

</details>

---

### Task 5: Alert Engine (C1)

**WOW Factor:** Spike detected → alert đẩy ra Slack channel giả lập → lifecycle tracking

**Files:**
- Create: `agents/alert_engine.py`
- Create: `api/alert_api.py` — webhook endpoint
- Modify: `store/db.py` — thêm `alerts` table

**Interfaces:**
- Input: `trends[]`, `threshold_config`
- Output: `{"alerts": [{"id", "topic", "severity", "status", "dispatched_at", "channel", "acknowledged_at"}]}`

**Core logic:**

```python
class AlertEngine:
    def __init__(self, db, dispatchers=None):
        self.db = db
        self.dispatchers = dispatchers or [ConsoleDispatcher(), WebhookDispatcher()]

    def process(self, trends, threshold_config):
        active_alerts = self.db.get_active_alerts()  # dedup
        new_alerts = []

        for trend in trends:
            if not self._should_alert(trend, threshold_config):
                continue
            if self._is_duplicate(trend, active_alerts):
                continue

            alert = self._create_alert(trend)
            self._dispatch(alert)
            new_alerts.append(alert)

        return new_alerts

    def _should_alert(self, trend, config):
        return (
            trend["brand"] == "Guardian"
            and trend["is_significant"]
            and trend["current_count"] >= config.get("min_count", 5)
            and trend["z_score"] >= config.get("z_threshold", 2.0)
        )

    def _is_duplicate(self, trend, active_alerts):
        for alert in active_alerts:
            if alert["topic"] == trend["topic"]:
                if (datetime.now() - alert["created_at"]).hours < 6:
                    return True  # Same topic already alerted within 6h
        return False
```

**Alert Severity Matrix:**

| z_score | current_count | change_pct | severity |
|---|---|---|---|
| ≥3.0 | ≥20 | ≥300% | CRITICAL |
| ≥2.5 | ≥10 | ≥200% | HIGH |
| ≥2.0 | ≥5 | ≥100% | MEDIUM |
| ≥1.5 | ≥3 | ≥50% | LOW |

</details>

---

### Task 6: Competitive Intelligence (B6) v2

**WOW Factor:** So sánh 3 brand với qualitative insights từ LLM — không chỉ số liệu thống kê

**Files:**
- Rewrite: `agents/benchmark.py` → `agents/competitive.py`

**Interfaces:**
- Input: `aggregated` (có Guardian + Hasaki + Watsons), `trends[]`
- Output: `{"per_category": [{category, scores, advantage_gap, insight}], "overall": {scores, share_of_voice, qualitative_summary}, "recommendations": [{action, impact, evidence}]}`

**Prompt Design:**

```
System: Bạn là Competitive Intelligence Analyst cho Guardian. Phân tích so sánh
Guardian, Hasaki, Watsons dựa trên dữ liệu feedback khách hàng đã được phân loại.

Nhiệm vụ cho mỗi product category:
1. Score tổng thể: tổng hợp sentiment + rating + topic trend từ 3 brand
2. Qualitative insight: Guardian mạnh/yếu hơn ở ĐIỂM CỤ THỂ nào? (vd: "Guardian's
   skincare products received 4.2/5 for quality vs Hasaki's 3.8, but customers
   complain delivery takes 5-7 days vs Hasaki's 2-3 days")
3. Share of voice: tỷ lệ review volume Guardian vs competitors
4. Emerging threat: topic nào đang rising ở competitor nhưng Guardian chưa có?

QUAN TRỌNG:
- Không để Guardian toàn thắng hoặc toàn thua
- Luôn kèm evidence (trích dẫn feedback thật)
- So sánh TREND DIRECTION, không chỉ snapshot: "Hasaki sentiment đang cải thiện
  trong khi Guardian đi ngang" có giá trị hơn "Hasaki 3.8 vs Guardian 3.2"

Trả JSON: {per_category: [{category, guardian_score, hasaki_score, watsons_score,
qualitative_insight, guardian_weaker_at: [], guardian_stronger_at: [],
evidence_quotes: []}], overall: {guardian_avg, hasaki_avg, watsons_avg,
share_of_voice: {guardian, hasaki, watsons}, executive_benchmark_summary,
strategic_recommendations: [{action, rationale, expected_impact}]}}
```

</details>

---

## Testing Strategy

Mỗi agent test với 3 loại input:
1. **Happy path:** input chuẩn, output đúng format
2. **Edge case:** input rỗng, input sai format, input không có text
3. **LLM vs Fallback:** so sánh output LLM và rule-based khi cả 2 available

## Verification

Sau mỗi task:
1. `python -m agents.<agent_name>` — chạy `__main__` test
2. `python -m graph.insight_graph --limit 20 --summary-only` — full pipeline
3. LangGraph Studio — trace từng node

## Production Roadmap

```
Week 1-2 (Demo):    6 core agents + foundation refactor
Week 3-4 (MVP):     9 remaining agents + dashboard + alert dispatch
Month 2 (Beta):     Real connectors (Shopee/Lazada API) + image ingestion
Month 3 (Launch):   PostgreSQL migration + auth + multi-tenancy
Month 4+ (Scale):   Model fine-tuning + active learning + A/B testing
```
