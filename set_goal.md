# Goal kế tiếp — hoàn thiện VoC thành vertical slice real-time, đáng tin cậy cho demo

> **Trạng thái triển khai 11/07/2026: HOÀN THÀNH vertical slice.** Event store, cumulative analysis,
> calibrated alert, root-cause gating, API v1, dashboard 5 vai trò, automated tests và demo runbook
> đã được hiện thực. Các hạng mục production connector/RBAC/PII phía dưới vẫn là roadmap ngoài phạm vi hackathon.

### Artifact đã triển khai

| Milestone | Artifact/evidence |
|---|---|
| Contract + validation | `api/schemas.py`, OpenAPI examples, taxonomy/source/timestamp validation |
| Persistent ingestion | `store/schema.sql`, `store/db.py`, `api/service.py`, idempotent event store + immutable snapshots |
| Calibrated intelligence | `agents/trend.py`, `agents/alert_policy.py`, root cause chỉ chạy trên alert candidate |
| API v1 | `api/ingest.py`: feedback, demo load, latest dashboard, feedback history, alert lifecycle |
| Role-based dashboard | `dashboard/`: React + TypeScript + Recharts, 5 role tabs, polling 5 giây |
| Quality gate | `tests/`: contract, trend/false-positive, cumulative/replay, migration và alert lifecycle |
| Demo operations | `README.md`, `scripts/run_demo.ps1`, simulator đã cập nhật cumulative metrics |

## 1. Kết luận đánh giá hiện trạng

Codebase không còn ở trạng thái khởi tạo: data mẫu, taxonomy, các agent, graph, FastAPI ingest, simulator và API trả dashboard data đều đã tồn tại. Pipeline local chạy hết dữ liệu mà không phát sinh lỗi runtime và toàn bộ Python package compile thành công.

Tuy nhiên, sản phẩm hiện là **batch insight prototype**, chưa phải real-time VoC platform theo đúng expected outcomes. Nếu ưu tiên làm thêm agent hoặc prompt trước, demo vẫn có rủi ro lớn vì số liệu dashboard và alert không phản ánh toàn bộ lịch sử feedback đã ingest.

### Bằng chứng kiểm tra ngày 11/07/2026

| Hạng mục | Hiện trạng đã xác minh | Đánh giá |
|---|---|---|
| Demo data | 728 review/post, 53 hội thoại, 100 review đối thủ; 751 item được loader chọn sau deduplicate competitor | Đạt quy mô demo và có 3 follow-up hợp lệ, 7 nguồn trong spike, category khớp taxonomy |
| Classification/insight | Có sentiment, topic/intent, aggregation, trend, root cause, benchmark, synthesis | Có khung end-to-end, cần đánh giá chất lượng nhãn và chuẩn hoá contract |
| LangGraph | `graph/insight_graph.py` có DAG fan-out sentiment/topic → aggregate → trend → root cause/benchmark → synthesis | Graph đúng ý tưởng, nhưng API chưa thực thi bằng `graph.invoke()` |
| API/simulator | Có `/api/ingest`, `/api/dashboard`, simulator stream/batch | Chưa tích luỹ state; mỗi request tạo phân tích độc lập và ghi đè `LATEST_RESULT` |
| Persistence | Có SQLite helper và bảng `insight_runs` | Chưa được API gọi; không lưu feedback, classification, alert hay trạng thái xử lý |
| Alert | Full dataset sinh 3 alert: giao hàng trễ, quy trình đổi trả, chương trình khuyến mãi | Chưa đạt DoD “1 spike lớn → đúng 1 alert”; có false positive |
| Dashboard | Thư mục `dashboard/` trống | Chưa có React/Recharts role-based UI |
| Kiểm thử | Không có test suite hay fixture assertion | Chưa đủ tự tin để thay đổi demo pipeline |

## 2. Các điểm cần cải thiện, theo thứ tự ưu tiên

### P0 — sửa luồng dữ liệu và độ tin cậy insight

1. **Chuyển từ request-local batch sang event store tích luỹ.** `POST /api/ingest` hiện chỉ truyền batch vừa nhận vào `run_insight_pipeline()` và gán kết quả vào global `LATEST_RESULT`. Khi simulator gửi chunk tiếp theo, insight cũ biến mất. Cần lưu canonical feedback trước, chạy analysis trên cửa sổ lịch sử có kiểm soát, rồi lưu snapshot kết quả theo `run_id`.
2. **Hiệu chuẩn trend và alert bằng một global watermark.** `agents/trend.py` đang chọn ngày cuối riêng cho từng cặp `(brand, topic)`. Một topic đã ngừng xuất hiện vẫn có thể được coi là “hiện tại”. Cần dùng `analysis_as_of` duy nhất cho toàn bộ run, rolling window hiện tại/so sánh nhất quán, sample-size guard và ngưỡng tuyệt đối.
3. **Làm alert có vòng đời.** Alert phải có fingerprint (brand + topic + window), severity, evidence, `open/acknowledged/resolved`, `first_seen_at`, `last_seen_at`; không tạo alert mới lặp lại sau mỗi chunk.
4. **Ràng buộc root cause vào alert candidate đã được hiệu chuẩn.** Hiện root cause chạy cho mọi trend rising, nên cùng dataset tạo 5 root cause dù chỉ có một vấn đề cấp demo cần ưu tiên. Root cause cần trình bày là *hypothesis*, kèm bằng chứng/source coverage/confidence và không được diễn đạt như nguyên nhân đã được chứng minh.

### P1 — hoàn thiện trải nghiệm demo và contract API

5. **Xây React dashboard thật.** Một frontend duy nhất, role-based tabs, polling hoặc SSE; đọc snapshot API thay vì hard-code JSON. Leadership phải thấy executive summary và alert; CS thấy action queue; Commercial thấy benchmark; Marketing thấy trend; E-commerce thấy breakdown theo nguồn.
6. **Version hoá API và schema.** Tạo Pydantic model cho input/output, trả `analysis_as_of`, `run_id`, số item trong cửa sổ, data-origin và trạng thái node. Điều này giúp UI không hiểu sai số liệu và làm demo dễ giải thích.
7. **Làm rõ nguồn/lineage.** Lưu `data_origin`, URL/reference nếu có, ingest timestamp, hash idempotency. File competitor có định dạng “real” nhưng chưa có provenance có thể kiểm chứng; UI phải hiển thị `synthetic/real/manual` để không overclaim với giám khảo.

### P2 — hardening AI và production-readiness

8. **Chuẩn hoá output LLM.** Dùng schema validation, retry/backoff, timeout, model name theo node và lưu `classification_method`/model version. Biến môi trường `DEEPSEEK_MODEL` hiện có thể ghi đè model riêng của mọi node, làm mất chủ đích flash/pro.
9. **Đo chất lượng thay vì chỉ chạy được.** Tạo golden set tiếng Việt gồm sarcasm, teencode, multi-topic, transcript và competitor comparison; đo accuracy/F1 topic, sentiment và false-positive rate của alert. LLM fallback heuristic vẫn cần được gắn nhãn rõ trong output.
10. **Bảo mật trước production.** Tách PII khỏi transcript, mã hoá/retention policy, RBAC thật, secrets manager, rate limit và audit log. Đây là out-of-scope cho demo tuần này, nhưng phải được nêu trong kiến trúc production.

## 3. Goal được chọn

> **Trong bước triển khai tiếp theo, hoàn thành “Persistent Real-time Demo Slice”: mọi feedback ingest được lưu và deduplicate; insight/dashboard luôn tính trên lịch sử tích luỹ; chỉ spike giao hàng trễ kích hoạt một alert high-severity trong kịch bản chuẩn; và một React dashboard role-based hiển thị snapshot mới nhất.**

### Vì sao chọn goal này

Đây là khoảng cách lớn nhất giữa code hiện có và problem statement: “single, real-time view”, proactive alert và dashboard. Goal cũng tận dụng được toàn bộ agent/data đã xây thay vì mở rộng bề ngang bằng thêm connector hoặc agent mới. Nó tạo demo narrative mạch lạc: simulator đẩy feedback → volume tích luỹ → spike xuất hiện trên nhiều nguồn → một alert có evidence → đội phù hợp nhận action.

### Phạm vi bao gồm

- SQLite event store và migration an toàn cho demo.
- Ingestion idempotent, batch-safe và có validation schema.
- Re-analysis trên historical window; snapshot insight được lưu.
- Trend/alert policy deterministic, có global watermark và lifecycle alert tối thiểu.
- API đọc snapshot và stream/polling-ready.
- React + Recharts dashboard role-based theo yêu cầu build plan.
- Tests tự động cho data contract, ingest cumulative, alert spike và API/dashboard payload.

### Không thuộc goal này

- Kết nối API marketplace/social thật, OAuth seller, social-listening vendor.
- Auth enterprise/RBAC hoàn chỉnh, data warehouse, queue/Kafka, multi-tenant.
- Fine-tune model hoặc đạt production accuracy trên dữ liệu Guardian chưa được cấp.

## 4. Thiết kế mục tiêu

### 4.1 Luồng dữ liệu mục tiêu

```text
Simulator / source connector
  -> POST /api/v1/feedbacks: validate + normalize + deduplicate
  -> feedback_events (SQLite)
  -> analysis service (global analysis_as_of, 45-day lookback)
       -> LangGraph invoke
       -> classifications / insight_runs / alerts
  -> GET /api/v1/dashboard/latest  -> React role-based dashboard
```

`analysis_as_of` là timestamp mới nhất của toàn bộ feedback trong cửa sổ, không phải timestamp cuối của từng topic. Mỗi snapshot phải nêu rõ `window_start`, `analysis_as_of`, `feedback_count`, `run_id`, `data_origin_breakdown` để người xem biết số liệu đang nói về dữ liệu nào.

### 4.2 Data model tối thiểu

| Bảng | Field trọng tâm | Mục đích |
|---|---|---|
| `feedback_events` | `feedback_id` unique, normalized payload JSON, source, brand, event_timestamp, ingested_at, data_origin, content_hash | Canonical event store và idempotency |
| `analysis_runs` | `run_id`, `analysis_as_of`, `window_start`, `feedback_count`, graph status, dashboard payload, executive summary | Snapshot bất biến cho dashboard/audit |
| `alerts` | fingerprint unique, topic, brand, severity, status, first/last seen, evidence IDs, run_id | Dedupe và lifecycle alert |

Có thể giữ payload JSON để nhanh trong hackathon, nhưng index bắt buộc trên `feedback_id`, `event_timestamp`, `brand`, `source` và `status` để query không phụ thuộc file JSON.

### 4.3 Chính sách trend/alert đề xuất cho demo chuẩn

1. Lấy feedback Guardian trong rolling **3 ngày gần nhất** so với `analysis_as_of`, so với 3 ngày liền trước.
2. Topic được coi là candidate khi `current_count >= 10`, `previous_count >= 3`, `change_pct > 200`, và negative share tối thiểu 60%. Với `previous_count = 0`, chỉ coi là candidate nếu current count vượt ngưỡng tuyệt đối cao hơn (ví dụ 15) và xuất hiện từ ít nhất 3 nguồn.
3. `high`: candidate có `current_count >= 20` và source coverage >= 4. `medium`: candidate đạt điều kiện cơ bản và coverage >= 2. Nếu chưa đạt, chỉ hiển thị trend, không alert.
4. Alert fingerprint không đổi khi cùng `(Guardian, topic, analysis window)`; update `last_seen_at` và evidence thay vì tạo bản ghi mới. Đóng alert khi hai cửa sổ liên tiếp không còn candidate.
5. Root Cause Agent chỉ nhận high/medium open alerts; trả hypothesis + evidence IDs + `confidence` + `limitations`.

Các số trên là **tham số cấu hình**, không hard-code rải rác. Sau khi có test snapshot, điều chỉnh để synthetic scenario cho đúng một high alert “giao hàng trễ” và các recurring issues vẫn xuất hiện trong chart nhưng không alert.

## 5. Kế hoạch thực hiện chi tiết

### Milestone 0 — baseline và contract (0.5 ngày)

- [ ] Tạo `tests/` và fixture dữ liệu nhỏ, deterministic: baseline, recurring issue, spike đa nguồn, follow-up, competitor.
- [ ] Viết Pydantic models cho `FeedbackIn`, normalized feedback, `DashboardSnapshot`, `Alert` và error response.
- [ ] Ghi rõ OpenAPI examples cho single item và batch request.
- [ ] Bổ sung `README` với lệnh chạy một server/API/dashboard/simulator duy nhất.

**DoD:** `pytest` chạy được; input sai source/category/timestamp trả 422 có thông điệp rõ; contract dashboard có version và timestamp.

### Milestone 1 — persistent, cumulative ingestion (1 ngày)

- [ ] Mở rộng `store/schema.sql` và `store/db.py` thành migration/idempotent repository; không xoá `voc.db` đang có.
- [ ] Refactor `api/ingest.py` thành `/api/v1/feedbacks`; normalize và upsert feedback theo `feedback_id` (hoặc content hash với source + timestamp nếu ID vắng mặt).
- [ ] Sau ingest, load canonical historical window từ DB, chạy graph trên toàn bộ window và lưu `analysis_runs` snapshot.
- [ ] Dùng `graph.invoke()` nếu LangGraph available; fallback sequential vẫn trả cùng contract và gắn `execution_engine`.
- [ ] Bỏ phụ thuộc `LATEST_RESULT` cho dữ liệu chính; `/api/v1/dashboard/latest` đọc snapshot persisted.

**DoD:** gửi 3 chunk khác nhau thì `feedback_count` của snapshot tăng tích luỹ; gửi lại cùng chunk không tăng count; restart API vẫn đọc đúng dashboard mới nhất.

### Milestone 2 — trend, alert và root-cause calibration (0.75 ngày)

- [ ] Refactor `agents/trend.py` nhận `analysis_as_of` global, `current_window_days`, `comparison_window_days` và trả cả count, negative count/share, source coverage.
- [ ] Tách `alert_policy.py` thuần Python: candidate/severity/fingerprint/lifecycle; synthesis chỉ diễn giải kết quả deterministic.
- [ ] Đổi root-cause input thành open alert candidates và bổ sung `limitations` (ví dụ sample nhỏ, data synthetic, no causal proof).
- [ ] Lưu alert lifecycle trong DB và expose API `GET /api/v1/alerts?status=open`.
- [ ] Kiểm tra data synthetic full: chỉ “giao hàng trễ” tạo high alert; recurring issue không alert; replay không sinh duplicate.

**DoD:** test spike pass, test false-positive pass, root cause chỉ tồn tại cho alert candidate; dashboard có 1 open high alert trong scripted demo.

### Milestone 3 — React dashboard (1–1.5 ngày)

- [ ] Khởi tạo `dashboard/` bằng Vite React + TypeScript, Recharts, không tạo 5 ứng dụng riêng.
- [ ] Tạo API client typed, polling 3–5 giây (SSE chỉ thêm nếu thời gian cho phép), loading/error/empty state.
- [ ] Leadership: executive summary, 4 KPI, alert banner, “as of” timestamp và data origin.
- [ ] Customer Service: action queue, priority, escalated/resolved filter, evidence drawer.
- [ ] Commercial: Guardian/Hasaki/Watsons benchmark, sample count và warning khi sample thấp.
- [ ] Marketing: trend chart, topic/sentiment/source filter.
- [ ] E-commerce: marketplace/owned-channel breakdown, delivery/app/payment topics.

**DoD:** 5 tabs cùng dùng `/api/v1/dashboard/latest`; một simulator stream cho thấy count/trend/alert cập nhật; UI không hiển thị KPI thiếu timestamp hoặc denominator.

### Milestone 4 — demo quality gate (0.5 ngày)

- [ ] Tạo script `scripts/run_demo.ps1` hoặc hướng dẫn lệnh theo thứ tự: migrate → API → dashboard → simulator.
- [ ] E2E test gọi API với chunks của fixture, kiểm tra snapshot và alert lifecycle.
- [ ] Chạy full synthetic dataset, lưu screenshot/JSON evidence của dashboard và LangGraph trace (nếu có key).
- [ ] Kiểm tra narrative Demo vs Production trong build plan/slide: source thật chỉ là dữ liệu có provenance; không tuyên bố real-time connector nếu dùng simulator.

**DoD:** một người khác clone repo, đi theo README, chạy được demo trong 10 phút; toàn bộ test pass; không có hard-coded dashboard payload.

## 6. Thứ tự triển khai bắt buộc

`Milestone 0 → 1 → 2 → 3 → 4`.

Không bắt đầu UI trước Milestone 1, vì sẽ gắn UI vào state global không bền vững. Không thêm connector thật trước Milestone 2, vì sẽ che lấp lỗi alert/window bằng dữ liệu nhiều hơn. Chỉ bật LLM sau khi deterministic tests của data pipeline và alert policy pass.

## 7. Tiêu chí hoàn thành cuối cùng

- [ ] Một feedback mới xuất hiện chính xác một lần trong event store và có lineage.
- [ ] Snapshot dashboard sau mỗi ingest đại diện cho toàn bộ rolling window, không chỉ chunk cuối.
- [ ] `analysis_as_of`, feedback count, window và data origin được trả qua API và hiển thị UI.
- [ ] Kịch bản spike chuẩn sinh đúng một `high` alert cho `giao hàng trễ`, có evidence đa nguồn; issue lặp lại không sinh alert sai.
- [ ] Alert có trạng thái và không duplicate khi replay simulator.
- [ ] Root cause có evidence, confidence và limitation; không được diễn đạt như causal fact.
- [ ] 5 role-based tabs hoạt động từ cùng snapshot API.
- [ ] Unit/integration/E2E tests pass và `python -m compileall` pass.
- [ ] Có demo runbook và thông điệp minh bạch Demo vs Production.

## 8. Rủi ro và quyết định cần giữ nhất quán

| Rủi ro | Cách xử lý trong goal |
|---|---|
| LLM chậm/không có key | Heuristic fallback có `classification_method`; dashboard vẫn chạy, không giả vờ là LLM output |
| Synthetic distribution làm alert sai | Dùng fixture + policy configuration + full-data regression test trước demo |
| SQLite write contention | Một process API/demo, transaction ngắn; nêu Postgres + queue là đường production |
| Competitor sample lệch/nhỏ | Hiển thị sample count và data origin; không xếp hạng chắc chắn khi thiếu dữ liệu |
| Transcript chứa PII khi có data thật | Không log raw transcript vào UI/trace; thêm redaction trước connector production |

## 9. Bước hành động ngay sau khi chấp thuận goal

Thực hiện **Milestone 0 và Milestone 1** trước: đóng băng contract, tạo regression tests, rồi thay `LATEST_RESULT` bằng event store + snapshot tích luỹ. Đây là điểm mở khoá cho alert đáng tin và dashboard có ý nghĩa.
