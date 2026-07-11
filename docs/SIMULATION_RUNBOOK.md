# Multi-platform ingestion simulation

Subsystem này mô phỏng luồng dữ liệu trước pipeline VoC:

```text
6 CSV → 6 producer process → 6 platform API + DB → polling crawler → raw landing DB
                                                        ↓
                                               monitoring API + web
```

## 1. Chuẩn bị sáu CSV

Đặt file vào `data/raw_sources/`. Tên mặc định được liệt kê trong `data/raw_sources/README.md`.

Mở `simulation/sources.json` và khai báo cho từng nguồn:

- `csv_path`: đường dẫn file.
- `id_column`: cột ID gốc; để rỗng thì hệ thống tạo ID deterministic.
- `timestamp_column`: cột thời gian nghiệp vụ; để rỗng thì dùng thời điểm producer phát record.
- `producer_interval_seconds`: nhịp dữ liệu xuất hiện trên nền tảng.
- `crawler_poll_seconds`: chu kỳ Guardian polling API.

Cadence mặc định hiện tại:

| Nguồn | CSV → platform server | Crawler polling |
|---|---:|---:|
| Shopee | 5 giây | 60 giây |
| TikTok Shop | 5 giây | 60 giây |
| Guardian E-commerce | 5 giây | 60 giây |
| Customer Chat | 5 giây | 60 giây |
| Competitor Reviews | 5 giây | 60 giây |
| Community Threads | 5 giây | 60 giây |

CSV của sáu nguồn được giữ nguyên schema. Mỗi row được đặt trong `raw_payload`; chuẩn hóa VoC sẽ thực hiện ở giai đoạn sau.

## 2. Khởi động

```powershell
python -m pip install -r requirements.txt
.\scripts\start_simulation.ps1
```

Mở `http://127.0.0.1:8090`.

Platform APIs và OpenAPI docs:

| Nguồn | API | Docs |
|---|---|---|
| Shopee | `http://127.0.0.1:8101` | `/docs` |
| TikTok Shop | `http://127.0.0.1:8102` | `/docs` |
| Guardian E-commerce | `http://127.0.0.1:8103` | `/docs` |
| Customer Chat | `http://127.0.0.1:8104` | `/docs` |
| Competitor Reviews | `http://127.0.0.1:8105` | `/docs` |
| Community Threads | `http://127.0.0.1:8106` | `/docs` |

Nếu CSV chưa tồn tại, server và crawler vẫn chạy; producer hiển thị `waiting_for_file` và tự đọc khi file xuất hiện.

## 3. Demo các tình huống

- `Pause all`: producer ngừng tạo dữ liệu, platform/crawler vẫn hoạt động.
- Pause riêng một nguồn: chỉ nguồn đó ngừng phát.
- `Speed 5×/10×`: tăng tốc tất cả producer.
- `Trigger cross-source burst`: mỗi producer phát nhanh thêm 25 record để mô phỏng spike.
- `CSV → server` và `Crawler poll`: chỉnh cadence cho tất cả nguồn hoặc riêng từng source ngay trên web; giá trị được lưu trong SQLite và không cần restart.
- Dừng crawler PID: platform tiếp tục tích lũy và backlog tăng.
- Khởi động crawler lại: crawler đọc từ checkpoint và lấy bù backlog.

Không xóa record khỏi platform sau khi crawler lấy. Cursor crawler là nguồn xác định record nào chưa được thu thập.

## 4. Dừng

```powershell
.\scripts\stop_simulation.ps1
```

PID chỉ được đọc từ `data/simulation/processes.json`, tránh dừng nhầm process ngoài subsystem.

## 5. Storage

```text
data/simulation/
├── platforms/<source>.db   # Sáu database nền tảng độc lập
├── simulation_state.db     # Producer checkpoint, controls, live event log
├── landing.db              # Raw events, crawler checkpoints, polling history
├── processes.json          # PID do start script quản lý
└── logs/                   # stdout/stderr từng process
```

## 6. API contract

Producer dùng API nội bộ:

```http
POST /internal/simulator/events
```

Crawler chỉ dùng API giống external integration:

```http
GET /api/v1/events?after_cursor=120&limit=100
```

Monitoring:

```http
GET  /api/v1/simulation/status
GET  /api/v1/simulation/stream
POST /api/v1/simulation/control
```

Luồng xử lý sentiment/topic/trend chưa được nối vào raw landing trong phạm vi này.
