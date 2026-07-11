# Raw source CSV files

Đặt sáu file CSV thô vào thư mục này. Tên mặc định:

- `shopee.csv`
- `tiktok.csv`
- `website.csv`
- `chat.csv` *(thêm sau)*
- `competitor.csv` *(thêm sau)*
- `threads.csv` *(thêm sau)*

Ba file hiện đã được map sẵn theo header thực tế:

| File | Source | ID | Timestamp |
|---|---|---|---|
| `shopee.csv` | `shopee` | `feedback_id` | `timestamp` |
| `tiktok.csv` | `tiktokshop` | `feedback_id` | `timestamp` |
| `website.csv` | `guardian_ecom` | `feedback_id` | `timestamp` |

Nếu tên nguồn, tên file, cột ID hoặc cột timestamp khác, chỉnh `simulation/sources.json`.
Producer không sửa CSV gốc. Nếu chưa có file, producer báo `waiting_for_file` và tự kiểm tra lại.
  Chạy hệ thống:

  .\scripts\start_simulation.ps1

  Mở:

  http://127.0.0.1:8090

  Dừng:

  .\scripts\stop_simulation.ps1
