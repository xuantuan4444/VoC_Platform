# Guardian Voice of Customer Intelligence

Vertical slice cho hackathon: ingest feedback đa nguồn, lưu/deduplicate trong SQLite, chạy LangGraph trên rolling window, phát hiện spike deterministic, sinh root-cause hypothesis và hiển thị dashboard theo 5 vai trò.

## Chạy nhanh

Yêu cầu: Python 3.11+, Node 20+.

```powershell
python -m pip install -r requirements.txt
Set-Location dashboard
npm install
Set-Location ..
.\scripts\run_demo.ps1
```

Mở `http://127.0.0.1:5173`. OpenAPI ở `http://127.0.0.1:8000/docs`.
Script in ra PID của API và dashboard; kết thúc demo bằng `Stop-Process -Id <API_PID>,<DASHBOARD_PID>`.

Nếu muốn quan sát dữ liệu tăng theo timeline, chạy script với `-SkipDemoLoad`, rồi ở terminal khác:

```powershell
python scripts/simulator.py --mode stream --chunk-size 50 --delay 0.5 --spike-delay 0.1
```

Dashboard polling mỗi 5 giây. Mỗi chunk được deduplicate và insight được tính lại trên toàn bộ rolling window 45 ngày, không chỉ chunk cuối.

## API chính

- `POST /api/v1/feedbacks`: nhận một item, list, hoặc `{ "feedbacks": [...] }`.
- `POST /api/v1/demo/load`: nạp dataset demo chuẩn.
- `GET /api/v1/dashboard/latest`: snapshot có `run_id`, window, count, lineage và role views.
- `GET /api/v1/alerts`: alert lifecycle.
- `PATCH /api/v1/alerts/{fingerprint}`: `open`, `acknowledged`, hoặc `resolved`.

## Kiểm thử

```powershell
python -m unittest discover -s tests -v
python -m compileall -q agents api graph scripts store tests
Set-Location dashboard
npm run build
```

Regression test xác nhận ingest tích luỹ, replay idempotent, taxonomy/schema validation, và full demo chỉ tạo một high alert `giao hàng trễ`.

## LLM và tính minh bạch

Mặc định `VOC_USE_LLM=false`, pipeline dùng heuristic fallback nhanh và gắn `classification_method` vào kết quả. Khi có key, copy `.env.example` thành `.env`, bật `VOC_USE_LLM=true`. Mỗi node giữ model routing riêng; `DEEPSEEK_MODEL_OVERRIDE` chỉ dùng cho tình huống kiểm thử đặc biệt.

Dataset hackathon gồm synthetic/manual/public review. `data_origin_breakdown` được trả trong mọi snapshot; demo không tuyên bố đã kết nối real-time với marketplace Guardian. Trong production, simulator được thay bằng connector OAuth/API chính thức, event store chuyển sang Postgres/queue, và bổ sung PII redaction, RBAC, retention cùng audit log.
