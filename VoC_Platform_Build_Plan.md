# VoC Intelligence Platform — Build Plan
### Guardian Retail & Hospitality Track (P2) — Agentic AI Build Week, GenAI Fund

> **Mục đích file này**: đây là bản đặc tả kỹ thuật đầy đủ, dùng để giao cho một AI coding agent (Claude Code hoặc tương đương) thực thi từng bước. Mỗi task có "Definition of Done" (DoD) rõ ràng để agent tự xác nhận đã hoàn thành trước khi sang task tiếp theo. Không cần hỏi lại người dùng về các quyết định đã chốt trong phần 1 — chỉ hỏi khi thực sự bế tắc về kỹ thuật.

---

## 0. Bối cảnh bài toán (không đổi, giữ nguyên để agent hiểu context)

Guardian (chuỗi bán lẻ dược mỹ phẩm) cần một nền tảng AI hợp nhất feedback khách hàng từ nhiều nguồn phân mảnh, tự động phân tích sentiment/topic/root cause, cảnh báo chủ động, và benchmark với Hasaki/Watsons. Báo cáo hiện tại thủ công, phản ứng chậm. 5 team tiêu thụ output: Customer Service, Commercial, Marketing, E-commerce, Business Leadership.

**Ràng buộc quan trọng**: đây là bản demo cho hackathon 1 tuần, KHÔNG có quyền truy cập data thật của Guardian hay API key seller thật. Toàn bộ data là synthetic/thu thập tay, nhưng kiến trúc phải phản ánh đúng cách hệ thống production sẽ vận hành (xem mục 9).

---

## 1. Quyết định kiến trúc đã chốt — KHÔNG cần bàn lại

| Hạng mục | Quyết định | Lý do (tóm tắt) |
|---|---|---|
| Orchestration framework | **LangGraph** (không dùng CrewAI) | Cần checkpoint, xử lý lỗi từng nguồn độc lập, có Studio để demo trực quan |
| LLM provider | **DeepSeek** qua `langchain-deepseek` | Đã có API key, chi phí thấp |
| Model cho task phân loại (Sentiment, Topic/Intent) | `deepseek-v4-flash` | Nhanh, rẻ, đủ cho phân loại |
| Model cho task suy luận sâu (Root cause) | `deepseek-v4-pro` | Cần reasoning tốt hơn |
| ⚠️ Lưu ý deadline | Alias `deepseek-chat`/`deepseek-reasoner` retire sau 24/7/2026 — LUÔN dùng tên model mới ở trên, không dùng tên cũ | Tránh code gãy giữa demo |
| Backend server | LangGraph dev server (`langgraph dev`) + FastAPI cho ingest endpoint | Đơn giản, đủ cho hackathon |
| Frontend dashboard | React + Recharts, có role-based tab | Xem mục 5 |
| Data cho demo | Synthetic (LLM-generated, có kiểm soát kịch bản) + review thật thu thập tay (Shopee/Lazada) + review thật đối thủ (Google Places API) | Xem mục 3 |
| Observability | LangGraph Studio (dev) + LangSmith tracing (`LANGSMITH_API_KEY`) | Free tier đủ dùng |
| Hệ điều hành | Linux (server), truy cập từ Windows qua LAN (`--host 0.0.0.0`) | Đã setup xong |

---

## 2. Kiến trúc hệ thống (DAG multi-agent đã chốt)

```
[Mock Data Simulator] --(giả lập, thay bằng Open Platform API khi production)-->
[Ingestion API (FastAPI)] --(chuẩn hoá theo Unified Schema + Taxonomy)-->
[LangGraph Orchestrator]
    ├── Sentiment Agent --------------┐
    └── Topic/Intent Agent -----------┴--> [Aggregation Layer]
                                            └── Trend Analysis step
                                                (Python/statistics, KHÔNG dùng LLM)

[Trend Analysis + Sentiment Evidence] --> [Root Cause Agent]

[Sentiment + Topic + Trend theo brand]
    ├── Guardian
    ├── Hasaki
    └── Watsons
        --> [Benchmark Agent]

[Sentiment Summary + Topic Summary + Guardian Trend + Root Cause + Benchmark]
--> [Insight Synthesis Agent] --(2 output riêng biệt)-->
    ├── dashboard_data (JSON đầy đủ, cho Dashboard)
    └── executive_summary (text ngắn 3-5 câu, cho Leadership)
--> [Dashboard React] (role-based view: CS / Commercial / Marketing / E-com / Leadership)
--> [Alert mechanism] (khi phát hiện spike bất thường)
```

**Nguyên tắc quan trọng**:
- Sentiment Agent và Topic/Intent Agent là lớp phân loại nền, chạy trước trên từng feedback item hoặc batch nhỏ.
- Aggregation Layer gom kết quả phân loại thành các nhóm theo `brand/source`, `product_category`, `topic`, `intent`, `sentiment`, `timestamp`; tránh đưa nguyên toàn bộ 100+ raw feedback vào các agent downstream.
- Trend Analysis chạy sau Topic/Intent, trên dữ liệu đã được gán topic; đây là thống kê thuần, không gọi LLM.
- Root Cause Agent là downstream agent, chỉ chạy cho các topic đang rising hoặc có alert candidate.
- Benchmark Agent là downstream agent, chỉ chạy sau khi Guardian/Hasaki/Watsons đã được phân loại sentiment/topic/trend theo cùng taxonomy.
- Insight Synthesis Agent chỉ tổng hợp và diễn giải kết quả cuối; KPI, trend, alert threshold phải tính deterministic bên ngoài LLM.

---

## 3. Data Layer

### 3.1 Checklist đầy đủ nguồn dữ liệu (đối chiếu đúng đề bài — KHÔNG được thiếu mục nào)

- [ ] Shopee (review + rating)
- [ ] Lazada (review + rating)
- [ ] TikTok Shop (review + rating, có thể toàn synthetic nếu không thu thập tay được)
- [ ] **GrabMart** (review + rating) — *dễ bị quên, PHẢI có ít nhất 30-50 dòng synthetic*
- [ ] Guardian e-commerce (owned site, review + rating)
- [ ] Customer service tickets (structured, có SLA/resolution field)
- [ ] Live chat interactions (conversational, multi-turn)
- [ ] Call center interactions (conversational, multi-turn, có duration/escalation)
- [ ] Social media posts/comments (Facebook page, phẳng, không thread)
- [ ] Online communities (Webtretho, group, forum — dạng thread có reply lồng nhau)
- [ ] Competitor reviews — Hasaki (thật, qua Google Places API)
- [ ] Competitor reviews — Watsons (thật, qua Google Places API)

### 3.2 Unified Schema (mọi nguồn review/post đơn phải chuẩn hoá về format này sau ingestion)

```json
{
  "feedback_id": "fb_00001",
  "source": "shopee | lazada | tiktokshop | grabmart | guardian_ecom | social_facebook | community_webtretho | competitor_hasaki | competitor_watsons",
  "channel_type": "review | social_post | community_thread",
  "raw_text": "string",
  "rating": "1-5 hoặc null",
  "has_image": "boolean",
  "image_caption": "string hoặc null — mô tả giả lập nội dung ảnh nếu has_image=true",
  "product_category": "string — PHẢI khớp với taxonomy ở mục 3.3, không tự bịa nhãn mới",
  "timestamp": "ISO 8601, timezone +07:00",
  "is_spike_event": "boolean — đánh dấu nếu thuộc kịch bản spike cố ý (xem mục 3.5)",
  "metadata": {
    "product_name": "string",
    "order_id": "string hoặc null (chỉ có ở guardian_ecom, có is_verified_purchase)",
    "engagement": "number hoặc null (likes/shares, chỉ social/community)",
    "total_replies": "number hoặc null (chỉ community_thread)",
    "competitor_name": "string hoặc null (chỉ competitor_*)"
  }
}
```

### 3.3 Taxonomy tham chiếu — TẠO TRƯỚC TIÊN, mọi agent phải dùng chung danh sách này

File: `data/taxonomy.json`

```json
{
  "product_categories": [
    "chăm sóc da", "chăm sóc tóc", "mẹ và bé",
    "thực phẩm chức năng", "chăm sóc cá nhân", "dược phẩm không kê đơn"
  ],
  "issue_topics": [
    "giao hàng trễ", "sản phẩm lỗi/hết hạn", "thái độ nhân viên",
    "giá cả", "đóng gói", "chương trình khuyến mãi", "chất lượng sản phẩm",
    "quy trình đổi trả", "website/app lỗi"
  ],
  "intents": [
    "khiếu nại", "khen ngợi", "hỏi đáp", "yêu cầu đổi trả", "so sánh đối thủ"
  ],
  "store_branches": [
    "Guardian Vincom Đồng Khởi", "Guardian Aeon Tân Phú",
    "Guardian Vincom Landmark 81", "Guardian Crescent Mall"
  ]
}
```

### 3.4 Schema riêng cho conversational data (CSKH ticket + Live chat + Call center)

File: `data/synthetic_conversations.json` — KHÔNG dùng chung schema 3.2 vì đây là multi-turn.

```json
{
  "feedback_id": "chat_00087",
  "source": "live_chat | call_center | cskh_ticket",
  "channel_type": "chat_transcript | ticket",
  "duration_sec": "number (null nếu là ticket dạng email)",
  "resolved": "boolean",
  "escalated": "boolean",
  "csat_score": "1-5 hoặc null",
  "handling_time_minutes": "number",
  "is_followup_of": "feedback_id hoặc null — LIÊN KẾT tới cuộc gọi trước nếu là follow-up chưa xử lý xong",
  "transcript": [
    {"turn": 1, "role": "customer", "text": "string", "timestamp_offset_sec": 0},
    {"turn": 2, "role": "agent", "text": "string", "timestamp_offset_sec": 15}
  ],
  "product_category": "string — khớp taxonomy",
  "is_spike_event": "boolean",
  "timestamp": "ISO 8601"
}
```

### 3.5 Yêu cầu khi sinh synthetic data (kịch bản bắt buộc phải có, không sinh ngẫu nhiên vô hướng)

1. **Timeline**: trải đều 45 ngày (từ 26/05/2026 đến 09/07/2026).
2. **Tổng khối lượng**: 500-800 items cho review/post đơn (mục 3.2) + 40-60 items cho conversational (mục 3.4).
3. **Phân bổ nguồn** (review/post đơn): marketplace 40% (chia đều Shopee/Lazada/TikTok Shop/GrabMart), owned e-com 15%, social 15%, community 10%, competitor 20%.
4. **Sentiment overall**: 35% tiêu cực, 30% trung tính, 35% tích cực — KHÔNG chia đều 33/33/33.
5. **1 spike lớn bắt buộc**: chủ đề "giao hàng trễ do đổi đối tác vận chuyển" — xuất hiện đồng thời ở ÍT NHẤT 4 nguồn khác nhau (marketplace + social + CSKH ticket + call center) trong cùng khung 2-3 ngày cuối timeline, tăng đột biến từ baseline 3-5 feedback/ngày lên 25-30 feedback/ngày. Đánh dấu toàn bộ các item này `is_spike_event: true`.
6. **2-3 vấn đề nhỏ lặp lại đều đặn** (không phải spike) trải suốt timeline — để test khả năng phát hiện "recurring issue" khác với "emerging issue".
7. **Edge cases bắt buộc có** (để chứng minh agent thông minh thật):
   - Ít nhất 5 review mỉa mai (sentiment thực chất ngược với từ ngữ bề mặt).
   - Ít nhất 5 review đa chủ đề trong 1 câu (vừa khen sản phẩm vừa chê nhân viên).
   - Ít nhất 3 cuộc hội thoại có `is_followup_of` trỏ về 1 cuộc gọi trước đó chưa giải quyết xong.
8. **Community thread**: ít nhất 3 thread có nội dung tự so sánh Guardian với Hasaki/Watsons trong phần reply.

### 3.6 Nguồn KHÔNG sinh synthetic — lấy thật

- Review Shopee + Lazada của Guardian: thu thập tay 20-30 dòng/nền tảng (copy-paste từ trang sản phẩm công khai). Lưu vào `data/manual_collected_reviews.csv`, sau đó script chuẩn hoá đưa vào format 3.2.
- Review Hasaki + Watsons: lấy qua Google Places API (free tier), lưu vào `data/competitor_reviews_real.json`.

### 3.7 Quy ước nguồn competitor để tránh double-count

Trong repo hiện có thể tồn tại cả review đối thủ synthetic trong `data/synthetic_reviews.json` và review đối thủ thật/thu thập tay trong `data/competitor_reviews_real.json`. Khi benchmark:

- Chỉ dùng **một nguồn chuẩn** cho mỗi lần chạy demo, ưu tiên `data/competitor_reviews_real.json` nếu file có dữ liệu hợp lệ.
- Nếu cần merge cả hai nguồn, PHẢI thêm field `data_origin: "synthetic" | "real"` khi load vào pipeline và không được đếm trùng cùng một review.
- Benchmark Agent không được đọc thẳng cả hai file một cách mù quáng; lớp data loader phải chuẩn hoá và deduplicate trước.

---

## 4. Multi-agent Design (LangGraph nodes)

### 4.1 Orchestrator
- Input: 1 feedback item từ Ingestion API hoặc 1 batch feedback đã chuẩn hoá.
- Nhiệm vụ chính: điều phối DAG theo đúng dependency:
  1. fan-out song song tới Sentiment Agent và Topic/Intent Agent;
  2. merge output classification vào Aggregation Layer;
  3. chạy Trend Analysis trên batch đã có topic;
  4. chạy Root Cause Agent với input từ `trend_analysis + sentiment evidence`;
  5. chạy Benchmark Agent với input từ `sentiment + topic + trend` của Guardian/Hasaki/Watsons;
  6. gọi Insight Synthesis Agent cuối cùng.
- Xử lý lỗi: nếu 1 node lỗi/timeout, KHÔNG chặn toàn bộ batch — log lỗi, để field tương ứng = null hoặc `status: "failed"`, tiếp tục các node còn đủ input tối thiểu.
- Không gọi Root Cause hoặc Benchmark trực tiếp từ raw input khi chưa có sentiment/topic/trend.

### 4.2 Sentiment Agent
- Model: `deepseek-v4-flash`.
- Input: `raw_text` (hoặc toàn bộ `transcript` nếu là conversational — phân tích theo từng turn của customer).
- Output per item: `{"feedback_id": "...", "sentiment": "positive|negative|neutral", "confidence": 0-1, "sentiment_shift": "improved|worsened|stable|null"}`.
- Output aggregated: breakdown theo `brand/source`, `product_category`, `topic` nếu topic đã có, ví dụ:
  ```json
  {
    "topic": "giao hàng trễ",
    "sentiment_breakdown": {"negative": 42, "neutral": 8, "positive": 3},
    "representative_feedback_ids": ["fb_001", "fb_017", "chat_003"],
    "count": 53
  }
  ```
- Prompt phải xử lý được: mỉa mai, tiếng Việt có teencode/viết tắt.

### 4.3 Topic/Intent Agent
- Model: `deepseek-v4-flash`.
- Output per item: `{"feedback_id": "...", "topics": ["giao hàng trễ", ...] (khớp taxonomy 3.3, có thể nhiều topic/item), "intent": "khiếu nại|khen ngợi|..." (khớp taxonomy)}`.
- Output aggregated: count theo `topic`, `intent`, `source`, `product_category`, `brand`, kèm `representative_feedback_ids`.
- Ràng buộc quan trọng: PHẢI validate output topic nằm trong danh sách taxonomy — nếu model trả về nhãn lạ, map về topic gần nhất hoặc gắn `"khác"`, không để taxonomy phình to không kiểm soát.

### 4.4 Aggregation Layer — không phải LLM agent

- Đây là lớp Python thuần dùng để gom output của Sentiment Agent và Topic/Intent Agent.
- Input: feedback đã chuẩn hoá + sentiment per item + topic/intent per item.
- Output: các summary group nhỏ gọn để downstream agent dùng, không truyền toàn bộ raw feedback nếu không cần.
- Grouping tối thiểu:
  - theo `brand`: Guardian / Hasaki / Watsons;
  - theo `source`;
  - theo `product_category`;
  - theo `topic`;
  - theo `intent`;
  - theo ngày hoặc rolling window.
- Mỗi group phải giữ `representative_feedback_ids` và một số `sample_quotes` ngắn để Root Cause/Synthesis có bằng chứng.

### 4.5 Trend Analysis step — không phải LLM agent
- Đây là hàm Python thuần (không gọi LLM) — tính tần suất mỗi `issue_topic` theo cửa sổ thời gian trượt (rolling window 3 ngày so với 3 ngày trước đó).
- Input: output đã aggregate từ Topic/Intent + timestamp.
- Output: `{"brand": "Guardian", "topic": "giao hàng trễ", "current_count": 27, "previous_count": 4, "change_pct": 575, "trend": "rising|falling|stable", "evidence_ids": ["fb_001", "..."]}`.
- Chạy sau khi Topic/Intent Agent đã gán nhãn cho toàn batch, không chạy trên từng item riêng lẻ.
- Trend cho Guardian dùng cho Root Cause và dashboard chính; trend của Hasaki/Watsons dùng cho Benchmark.
- Lý do tách riêng, không dùng LLM: đây là phép đếm thống kê đơn giản, dùng LLM sẽ tốn token/latency không cần thiết.

### 4.6 Root Cause Agent
- Model: `deepseek-v4-pro` (cần reasoning tốt hơn).
- Input: các topic Guardian đang `rising` hoặc có `change_pct > 200`, kèm sentiment breakdown, representative feedback, source distribution, sample quotes, metadata conversation liên quan.
- Output: `{"topic": "...", "root_cause_hypothesis": "string", "supporting_evidence_ids": ["fb_00123", ...], "confidence": "high|medium|low"}`.
- Đặc biệt: PHẢI xét `is_followup_of` trong conversational data — nếu nhiều item liên kết followup cùng 1 vấn đề, tăng độ tin cậy root cause.
- Không chạy Root Cause trên toàn bộ feedback; chỉ chạy trên nhóm đã được Trend Analysis đánh dấu có tín hiệu đáng chú ý.

### 4.7 Benchmark Agent
- Model: `deepseek-v4-flash`.
- Input: sentiment + topic + trend đã chuẩn hoá cùng taxonomy cho Guardian, Hasaki, Watsons theo `product_category`.
- Output: `{"category": "...", "guardian_score": 1-5, "hasaki_score": 1-5, "watsons_score": 1-5, "guardian_weaker_at": ["giao hàng"], "guardian_stronger_at": ["đa dạng sản phẩm"], "evidence_ids": ["fb_...", "hasaki_...", "watsons_..."]}`.
- Ràng buộc: KHÔNG để Guardian toàn thua hoặc toàn thắng ở mọi tiêu chí — phản ánh đúng thiết kế data ở mục 3.5.
- Không tự phân loại raw review đối thủ trong Benchmark Agent; review đối thủ phải đi qua Sentiment Agent và Topic/Intent Agent trước.

### 4.8 Insight Synthesis Agent — output KÉP (điểm bổ sung quan trọng)
- Model: `deepseek-v4-flash`.
- Input: sentiment summary + topic summary + Guardian trend + root cause output + benchmark output.
- Output BẮT BUỘC 2 phần tách biệt, không gộp chung:
  ```json
  {
    "dashboard_data": { "...toàn bộ chi tiết, số liệu, danh sách..." },
    "executive_summary": "Đoạn văn 3-5 câu, ngôn ngữ business, không thuật ngữ kỹ thuật, nêu: (1) vấn đề nổi bật nhất tuần này, (2) so với đối thủ ra sao, (3) khuyến nghị hành động ngắn gọn."
  }
  ```
- `alert` được sinh riêng: nếu bất kỳ topic nào có `change_pct > 200` từ Trend step → tự động tạo alert, KHÔNG cần LLM quyết định có alert hay không (rule-based trên số liệu, LLM chỉ viết nội dung mô tả alert).
- Executive summary không được nhắc thuật ngữ kỹ thuật như JSON, agent, LLM, LangGraph.

---

## 5. Role-based Dashboard — yêu cầu bắt buộc (điểm thiếu sót đã xác định)

KHÔNG build 5 dashboard riêng biệt. Build 1 dashboard, có tab/dropdown chọn role, cùng nguồn data nhưng filter field khác nhau:

| Tab | Field hiển thị chính | Field ẩn/không cần |
|---|---|---|
| Customer Service | Action queue: ticket/complaint chưa resolved, sort theo priority + escalated | Benchmark |
| Commercial | Benchmark table (Guardian vs Hasaki vs Watsons), sentiment theo category | Chi tiết từng ticket |
| Marketing | Trend chart (rising/falling topics), word cloud | Ticket resolution |
| E-commerce | Vấn đề liên quan platform/giao hàng/thanh toán, tách theo nguồn marketplace | Benchmark |
| Business Leadership | Executive summary + 3-4 KPI card tổng quan (tổng feedback, % negative, top issue, alert đang mở) | Toàn bộ chi tiết |

---

## 6. Task List cho Coding Agent (thứ tự bắt buộc, mỗi task có DoD)

- [ ] **Task 1**: Tạo `data/taxonomy.json` theo đúng nội dung mục 3.3.
  DoD: file tồn tại, JSON valid, đủ 4 key.
- [ ] **Task 2**: Viết script `scripts/generate_reviews.py` sinh synthetic review/post đơn theo Unified Schema (3.2) và toàn bộ yêu cầu kịch bản (3.5).
  DoD: chạy script ra `data/synthetic_reviews.json`, đếm đủ 500-800 dòng, có ít nhất 1 cụm `is_spike_event=true` ≥ 4 nguồn khác nhau, có đủ edge case mục 3.5.7.
- [ ] **Task 3**: Viết script `scripts/generate_conversations.py` sinh CSKH ticket + chat/call center theo schema 3.4.
  DoD: ra `data/synthetic_conversations.json`, có ≥3 item với `is_followup_of` hợp lệ trỏ đúng feedback_id đã tồn tại.
- [ ] **Task 4**: Chuẩn hoá `data/manual_collected_reviews.csv` (người dùng tự điền) → script `scripts/normalize_manual.py` đưa về Unified Schema, merge vào `synthetic_reviews.json`.
  DoD: script chạy không lỗi kể cả khi CSV rỗng (bỏ qua nếu chưa có file).
- [ ] **Task 5**: Viết script `scripts/fetch_competitor_reviews.py` dùng Google Places API lấy review Hasaki/Watsons.
  DoD: ra `data/competitor_reviews_real.json`, ít nhất 20 review/đối thủ.
- [ ] **Task 6**: Viết 4 agent node (`agents/sentiment.py`, `agents/topic_intent.py`, `agents/root_cause.py`, `agents/benchmark.py`) theo đặc tả mục 4.2-4.7, mỗi file có hàm test độc lập ở cuối (`if __name__ == "__main__":`).
  DoD: chạy riêng từng file, in ra output đúng format JSON đã đặc tả, không lỗi validation taxonomy.
- [ ] **Task 7**: Viết Aggregation Layer trong `agents/aggregation.py` (thuần Python, không LLM) theo mục 4.4.
  DoD: input feedback + sentiment result + topic/intent result, output được summary theo brand/source/category/topic/intent, có `representative_feedback_ids` và `sample_quotes`.
- [ ] **Task 8**: Viết `agents/trend.py` (thuần Python, không LLM) theo mục 4.5.
  DoD: input list/group feedback đã gán topic, output đúng list các dict `change_pct`, có trend riêng cho Guardian/Hasaki/Watsons.
- [ ] **Task 9**: Viết `agents/synthesis.py` theo mục 4.8 (output kép + alert rule-based).
  DoD: output có đủ 2 key `dashboard_data` và `executive_summary`, alert chỉ sinh khi `change_pct > 200`.
- [ ] **Task 10**: Ghép toàn bộ thành LangGraph trong `graph/insight_graph.py` theo DAG mới: `input -> sentiment/topic song song -> aggregation -> trend -> root_cause + benchmark -> synthesis`. Có xử lý lỗi từng node (mục 4.1).
  DoD: `langgraph dev` chạy được, Studio hiển thị đủ node và đúng dependency; test 1 batch mẫu qua Studio ra kết quả có sentiment/topic/trend/root_cause/benchmark/synthesis.
- [ ] **Task 11**: Viết `api/ingest.py` (FastAPI) — endpoint `POST /api/ingest` nhận 1 feedback item hoặc 1 batch, forward vào graph.
  DoD: `curl` test thành công, trả về response từ graph.
- [ ] **Task 12**: Viết `scripts/simulator.py` — đọc toàn bộ file data đã sinh (review + conversation), sort theo timestamp, đẩy lần lượt vào `/api/ingest` với delay cấu hình được, giảm delay riêng cho `is_spike_event=true`.
  DoD: chạy simulator, thấy log đẩy đúng thứ tự thời gian, đúng tốc độ tăng ở đoạn spike.
- [ ] **Task 13**: Build dashboard React theo mục 5 (role-based tabs).
  DoD: 5 tab hiển thị đúng field tương ứng, cùng đọc chung 1 nguồn data từ backend.
- [ ] **Task 14**: Cấu hình `LANGSMITH_API_KEY` + `LANGSMITH_TRACING=true` trong `.env`.
  DoD: chạy 1 lượt qua Studio, xác nhận trace xuất hiện trên smith.langchain.com.
- [ ] **Task 15**: Chạy end-to-end: `langgraph dev` + `simulator.py` + dashboard mở song song, xác nhận dữ liệu chảy xuyên suốt không lỗi.
  DoD: quan sát dashboard cập nhật real-time theo simulator, alert bật đúng lúc spike chạy qua.

---

## 7. Cấu trúc thư mục đề xuất

```
AABW/
├── .env
├── langgraph.json
├── data/
│   ├── taxonomy.json
│   ├── synthetic_reviews.json
│   ├── synthetic_conversations.json
│   ├── manual_collected_reviews.csv
│   └── competitor_reviews_real.json
├── scripts/
│   ├── generate_reviews.py
│   ├── generate_conversations.py
│   ├── normalize_manual.py
│   ├── fetch_competitor_reviews.py
│   └── simulator.py
├── agents/
│   ├── sentiment.py
│   ├── topic_intent.py
│   ├── aggregation.py
│   ├── trend.py
│   ├── root_cause.py
│   ├── benchmark.py
│   └── synthesis.py
├── graph/
│   └── insight_graph.py
├── api/
│   └── ingest.py
└── dashboard/            # React app
    └── src/...
```

---

## 8. Testing & Validation Checklist (trước khi demo)

- [ ] Mọi `product_category` và `issue_topics` trong output agent khớp taxonomy, không có nhãn lạ.
- [ ] Spike event kích hoạt đúng 1 alert, không kích hoạt nhầm ở baseline bình thường.
- [ ] Executive summary đọc được, không chứa thuật ngữ kỹ thuật (JSON, agent, LLM...).
- [ ] Dashboard 5 tab load được cùng lúc, không tab nào lỗi.
- [ ] Benchmark agent cho Guardian thắng ở ít nhất 1 tiêu chí, thua ít nhất 1 tiêu chí (không toàn thắng/toàn thua).
- [ ] Benchmark không double-count review đối thủ nếu đồng thời có dữ liệu synthetic và `competitor_reviews_real.json`.
- [ ] Root Cause chỉ chạy trên topic rising/alert candidate, không chạy trực tiếp trên toàn bộ raw feedback.
- [ ] Simulator chạy hết file data không crash giữa chừng.
- [ ] LangSmith trace xem lại được sau khi simulator chạy xong.

---

## 9. Ghi chú khi thuyết trình — phân biệt Demo vs Production (BẮT BUỘC nói rõ với giám khảo)

> *"Do giới hạn quyền truy cập data thật của Guardian trong thời gian hackathon, phần Mock Data Simulator mô phỏng luồng gọi API liên tục — trong production thật, khối này được thay bằng scheduler gọi Shopee/Lazada/TikTok Shop Open Platform API chính thức (OAuth, seller access token do Guardian cấp), và social/community qua dịch vụ social listening (Brandwatch/YouNet Media/Reputa). Toàn bộ pipeline phía sau (ingestion, multi-agent, dashboard) không thay đổi gì khi chuyển từ demo sang production — đây chính là điểm thiết kế cốt lõi giúp hệ thống production-ready ngay từ đầu."*

Không tự ý bỏ qua ghi chú này khi build slide/demo — đây là điểm phân biệt dự án "hiểu đúng bài toán enterprise" với dự án chỉ demo cho vui.
