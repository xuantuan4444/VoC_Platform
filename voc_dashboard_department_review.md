# Nhận xét và đề xuất cải tiến dashboard VoC theo từng phòng ban

## Tổng quan

Dashboard hiện tại đã đạt mức MVP tốt vì đã có các thành phần cốt lõi: role-based tabs, KPI cards, executive summary, alerts, trend analysis, sentiment distribution, benchmark comparison và CS response templates. Tuy nhiên, để thuyết phục hơn trong bối cảnh hackathon, dashboard nên được cải tiến theo hướng **role-based decision support system**, tức là mỗi phòng ban không chỉ xem số liệu, mà nhìn vào là biết ngay:

- Vấn đề gì đang xảy ra?
- Mức độ nghiêm trọng ra sao?
- Ảnh hưởng đến kênh/sản phẩm/danh mục nào?
- Nguyên nhân khả dĩ là gì?
- Team nào cần xử lý?
- Hành động tiếp theo là gì?

Hiện tại các tab phòng ban vẫn còn khá giống nhau, cùng hiển thị các KPI tổng quát như total feedback, negative sentiment, top issue và open alerts. Đây là nền tảng tốt, nhưng cần cá nhân hóa sâu hơn theo nhu cầu vận hành của từng team.

---

## Vấn đề cần kiểm tra trước

### 1. Số lượng feedback đang load chưa đúng

Dashboard hiện đang hiển thị khoảng **651 feedbacks**. Tuy nhiên, nếu 6 file CSV đã được tạo theo kế hoạch thì tổng số mẫu kỳ vọng sẽ là khoảng:

| Nguồn dữ liệu | Số mẫu dự kiến |
|---|---:|
| Guardian Shopee feedback | 500 |
| Guardian TikTok Shop feedback | 500 |
| Guardian official website feedback | 500 |
| Guardian Threads social feedback | 500 |
| Guardian live chat & call center | 90 |
| Hasaki + Watsons competitor reviews | 500 |
| **Tổng kỳ vọng** | **2,590** |

Vì vậy, cần kiểm tra lại ingestion pipeline để đảm bảo hệ thống đang đọc đầy đủ cả 6 file CSV, không chỉ load data cũ hoặc một phần dữ liệu.

### 2. Top issue chưa nhất quán

Một điểm cần sửa là KPI card đang hiển thị **Top Issue = “chất lượng sản phẩm”**, trong khi executive summary lại nói vấn đề nổi bật nhất là **“giao hàng trễ”**. Điều này có thể khiến giám khảo thấy dashboard chưa nhất quán.

Cần chuẩn hóa logic để các phần sau nói cùng một câu chuyện:

- KPI cards
- Executive summary
- Alerts
- Trend analysis
- Top topics

---

# 1. Leadership Dashboard

## Nhận xét hiện tại

Leadership tab hiện đã có các KPI quan trọng như total feedback, negative sentiment, top issue và open alerts. Tuy nhiên, góc nhìn leadership không nên chỉ dừng ở mức thống kê. Ban lãnh đạo cần một màn hình giúp họ **ra quyết định nhanh**.

## Nên cải tiến

### KPI nên tập trung vào business impact

Các KPI nên gồm:

| KPI | Ý nghĩa |
|---|---|
| Total VoC | Tổng lượng phản hồi khách hàng trong kỳ |
| Negative Sentiment | Tỷ lệ phản hồi tiêu cực |
| Critical Issues | Số vấn đề nghiêm trọng cần xử lý |
| Emerging Spike | Vấn đề tăng nhanh nhất trong 7 ngày gần nhất |
| Competitor Risk | Điểm Guardian đang yếu hơn Hasaki/Watsons |

### Executive Summary nên có cấu trúc rõ

Nên đổi executive summary thành dạng ngắn, dễ đọc:

```text
Top issue: Giao hàng trễ tăng mạnh trong 7 ngày gần nhất.
Business impact: Ảnh hưởng nhiều nhất đến Shopee, TikTok Shop và Guardian Website.
Likely root cause: Campaign overload / fulfillment capacity issue.
Recommended action: E-commerce + Operations cần tăng năng lực xử lý đơn và cập nhật thông báo giao hàng.
```

### Thêm Decision Panel

Leadership nên có bảng hành động ưu tiên:

| Priority | Issue | Owner | Recommended Action | Deadline |
|---|---|---|---|---|
| Critical | Giao hàng trễ | E-commerce / Operations | Tăng năng lực xử lý đơn, cập nhật SLA giao hàng | 24h |
| High | Voucher lỗi | Marketing / E-commerce | Rà lại điều kiện mã giảm giá và hiển thị rõ trên app/web | 48h |
| Medium | Staff attitude | Store Operations / CS | Kiểm tra chi nhánh liên quan và coaching nhân viên | 72h |

## Mục tiêu của tab Leadership

Leadership tab cần trả lời được:

> Vấn đề nào nghiêm trọng nhất, ảnh hưởng đến business ra sao, ai cần xử lý và hành động ưu tiên là gì?

---

# 2. Customer Service Dashboard

## Nhận xét hiện tại

Customer Service tab hiện đã có phần CS response templates, đây là điểm rất tốt. Tuy nhiên, tab này cần được tổ chức thành một **workflow xử lý khiếu nại**, thay vì chỉ xem alert và template.

## Nên cải tiến

### Thêm Ticket Priority Queue

CS team cần biết case nào phải xử lý trước:

| Priority | Case Type | Source | Example | SLA |
|---|---|---|---|---|
| Critical | Payment deducted but no order | Guardian Website | “Tiền trừ rồi nhưng chưa có đơn” | 2h |
| High | Expired product | Shopee | “HSD còn 1 tháng” | 4h |
| High | Staff attitude | Threads / Call Center | “Nhân viên giải thích khó chịu” | 24h |
| Medium | Voucher confusion | Threads / Website | “Voucher sinh nhật không dùng được” | 48h |

### Thêm Complaint Type Breakdown

Nên có chart riêng cho CS với các nhóm:

- Return / Refund
- Late Delivery
- Missing Gift
- Expiry Date
- Staff Service
- App / Website Issue
- Voucher Issue
- Product Irritation

### Response template theo issue

Khi chọn một issue, dashboard nên gợi ý phản hồi phù hợp.

Ví dụ với **birthday voucher complaint**:

```text
Guardian xin lỗi vì trải nghiệm chưa thuận tiện của anh/chị. Về voucher sinh nhật, Guardian sẽ kiểm tra điều kiện áp dụng và hỗ trợ anh/chị sử dụng voucher trong thời gian sớm nhất. Anh/chị vui lòng cung cấp mã thành viên hoặc mã đơn hàng để Guardian kiểm tra nhanh hơn.
```

### Thêm Escalation Routing

| Issue | Route to |
|---|---|
| Payment issue | E-commerce / Tech |
| Staff attitude | Store Operations |
| Missing gift | E-commerce / Fulfillment |
| Product irritation | QA / Customer Service |
| Voucher confusion | Marketing / Loyalty |
| Delivery delay | Operations / Logistics |

## Mục tiêu của tab Customer Service

Customer Service tab cần trả lời được:

> Hôm nay CS cần xử lý case nào trước, trả lời khách như thế nào, và case nào cần chuyển cho team khác?

---

# 3. Commercial Dashboard

## Nhận xét hiện tại

Commercial tab có phần benchmark radar chart, đây là điểm mạnh. Tuy nhiên, Commercial team cần nhiều hơn một biểu đồ so sánh. Họ cần biết **danh mục nào đang yếu, sản phẩm nào đang rủi ro, và đối thủ đang mạnh ở đâu**.

## Nên cải tiến

### Thêm Category Benchmark Table

| Category | Guardian Score | Hasaki Score | Watsons Score | Guardian Weakness |
|---|---:|---:|---:|---|
| Chăm sóc da mặt | 2.8 | 3.7 | 3.3 | Product quality, expiry |
| Chăm sóc cá nhân | 2.9 | 2.5 | 3.7 | Staff attitude, expiry |
| Chăm sóc tóc | 2.6 | 2.6 | 3.0 | Delivery, packaging |
| Chăm sóc sức khỏe | 3.1 | 2.6 | 3.8 | Expiry concern, product availability |

### Thêm Product Risk List

| Product | Category | Issue | Negative Count | Suggested Action |
|---|---|---|---:|---|
| Kem chống nắng | Chăm sóc da mặt | Kích ứng / HSD ngắn | 32 | Check batch / supplier |
| Sữa tắm | Chăm sóc cơ thể | Chảy đổ / móp méo | 28 | Review packaging |
| Vitamin C | Chăm sóc sức khỏe | Expiry concern | 25 | Check inventory rotation |
| Dầu gội | Chăm sóc tóc | Packaging / leakage | 21 | Improve packing standard |

### Thêm Competitor Opportunity Panel

Ví dụ:

```text
Where Hasaki is stronger:
- Promotion clarity
- Skincare product variety
- Delivery experience

Where Watsons is stronger:
- Packaging
- Store experience
- Product authenticity

Where Guardian can win:
- Exclusive products
- Loyalty ecosystem
- Official authenticity
- Integrated online/offline experience
```

## Mục tiêu của tab Commercial

Commercial tab cần trả lời được:

> Danh mục/sản phẩm nào đang ảnh hưởng đến doanh thu và Guardian đang thua/thắng đối thủ ở điểm nào?

---

# 4. Marketing Dashboard

## Nhận xét hiện tại

Marketing tab hiện vẫn đang nhìn nhiều vào trend và topic chung. Với dữ liệu Threads đã tạo, tab này có thể trở thành một social listening dashboard rất mạnh, đặc biệt cho campaign, voucher, membership và brand sentiment.

## Nên cải tiến

### Thêm Campaign Sentiment Table

| Campaign / Policy | Positive | Neutral | Negative | Main Complaint |
|---|---:|---:|---:|---|
| Birthday Voucher | 12% | 20% | 68% | Điều kiện voucher khó hiểu |
| 7.7 Sale | 30% | 25% | 45% | Voucher không áp dụng |
| No Plastic Bag Policy | 25% | 35% | 40% | Nhân viên giải thích chưa tốt |
| Member Day | 35% | 30% | 35% | App/member code khó dùng |

### Thêm Social Listening Feed

Hiển thị các bài Threads tiêu biểu:

```text
“Voucher sinh nhật mà bắt hóa đơn trên 200k thì hơi vô lý...”
Topic: Membership / Promotion
Sentiment: Negative
Suggested action: Clarify birthday voucher conditions in app banner and social post.
```

### Thêm Message Improvement Recommendations

| Problem | Marketing Action |
|---|---|
| Birthday voucher confusion | Làm post giải thích điều kiện bằng infographic |
| App registration complaint | Tạo video hướng dẫn dùng voucher / tích điểm |
| No-bag policy backlash | Truyền thông trước tại cửa hàng và social |
| Missing livestream gift | Cập nhật thông điệp rõ về số lượng quà tặng |
| Promotion complexity | Viết lại điều kiện khuyến mãi ngắn và dễ hiểu hơn |

## Mục tiêu của tab Marketing

Marketing tab cần trả lời được:

> Khách đang hiểu sai điều gì, campaign nào đang gây phản ứng tiêu cực, và thông điệp nào cần điều chỉnh?

---

# 5. E-commerce Dashboard

## Nhận xét hiện tại

E-commerce tab cần khác rõ nhất với các tab khác vì team này quản lý nhiều kênh online như Shopee, TikTok Shop và Guardian Website. Hiện dashboard vẫn chưa tách rõ vấn đề theo kênh và theo funnel mua hàng.

## Nên cải tiến

### Thêm Channel Comparison

| Channel | Feedback Count | Negative % | Top Issue |
|---|---:|---:|---|
| Shopee | 500 | 45% | Delivery / Packaging |
| TikTok Shop | 500 | 50% | Livestream gift / Voucher |
| Guardian Website | 500 | 48% | Checkout / Payment |
| Threads | 500 | 55% | Voucher / App / Store policy |

### Thêm Funnel Issue Map

Nên có funnel:

```text
Product Search → Add to Cart → Voucher → Payment → Order Confirmation → Delivery
```

Sau đó highlight lỗi theo từng bước:

| Funnel Step | Main Issue |
|---|---|
| Product Search | Filter/category khó dùng |
| Add to Cart | Giỏ hàng bị lỗi |
| Voucher | Mã không áp dụng |
| Payment | Trừ tiền nhưng chưa có đơn |
| Order Confirmation | Không nhận email xác nhận |
| Delivery | Giao trễ sau campaign |

### Thêm Marketplace Operations Table

| Issue | Channel | Count | Recommended Action |
|---|---|---:|---|
| Missing livestream gift | TikTok Shop | 42 | Check campaign fulfillment |
| Late delivery | Shopee / TikTok Shop | 82 | Update delivery SLA and logistics capacity |
| Packaging damage | Shopee | 31 | Review packing standard |
| Payment error | Guardian Website | 25 | Check payment gateway logs |
| Store pickup issue | Guardian Website | 18 | Sync store inventory and order status |

## Mục tiêu của tab E-commerce

E-commerce tab cần trả lời được:

> Kênh online nào đang có vấn đề, lỗi nằm ở bước nào trong hành trình mua hàng, và cần sửa gì trước?

---

# Cải tiến chung cho toàn bộ dashboard

## 1. Thêm filter ở đầu trang

Nên có filter global:

```text
Date range | Source | Brand | Category | Sentiment | Topic | Severity
```

Ví dụ:

- Source = TikTok Shop
- Topic = Promotion
- Date = Last 7 days

Khi đó dashboard sẽ show rõ spike campaign TikTok Shop hơn.

## 2. Thêm Evidence Drawer cho từng alert

Mỗi alert nên click được để mở evidence:

```text
Alert: Giao hàng trễ tăng mạnh

Evidence:
- 82 feedback trong 7 ngày
- 58% đến từ Shopee
- 27% đến từ TikTok Shop
- 15% đến từ Guardian Website

Sample comments:
1. “Đặt 5 ngày chưa giao...”
2. “Mua qua live mà chưa thấy đơn...”
3. “Web báo giao hôm qua nhưng chưa nhận...”

Suggested owner: E-commerce / Operations
Recommended action: Tăng năng lực xử lý đơn và cập nhật SLA giao hàng.
```

Điều này rất quan trọng vì giám khảo có thể hỏi:

> AI dựa vào đâu để kết luận?

## 3. Chuẩn hóa topic labels

Hiện topic đang có thể bị trùng hoặc không thống nhất. Nên dùng 2 lớp:

| topic_code | topic_label_vi |
|---|---|
| delivery_delay | Giao hàng trễ |
| product_quality | Chất lượng sản phẩm |
| expiry_date | Sản phẩm lỗi / Hạn sử dụng |
| website_app_issue | Website/App lỗi |
| promotion_issue | Chương trình khuyến mãi |
| packaging_issue | Đóng gói |
| return_refund | Quy trình đổi trả |
| staff_service | Thái độ nhân viên |
| membership_loyalty | Membership / Loyalty |
| payment_issue | Lỗi thanh toán |
| livestream_experience | Trải nghiệm livestream |

## 4. Thêm “So what?” cho mỗi chart

Mỗi biểu đồ nên có một câu insight tự động bên dưới.

Ví dụ:

```text
Insight: Giao hàng trễ tăng 3.8x so với baseline, chủ yếu đến từ Shopee và TikTok Shop trong 7 ngày cuối.
```

Dashboard không nên chỉ hiển thị biểu đồ, mà phải diễn giải được ý nghĩa kinh doanh.

## 5. Thêm “Owner” và “Action” cho alert

Mỗi alert nên có:

| Field | Ví dụ |
|---|---|
| Issue | Giao hàng trễ |
| Severity | Critical |
| Owner | E-commerce / Operations |
| Suggested action | Tăng capacity xử lý đơn |
| SLA | 24h |
| Evidence | 82 feedback / 7 ngày |
| Sample feedback | 3–5 comments tiêu biểu |

---

# Kết luận

Dashboard hiện tại đã chứng minh được phần kỹ thuật: hệ thống có thể gom feedback, phân tích sentiment/topic, tạo alert, trend, benchmark và response templates. Tuy nhiên, để mạnh hơn trong cuộc thi, cần chuyển từ:

> **Dashboard phân tích feedback**

sang:

> **Role-based decision support system**

Điều này có nghĩa là mỗi phòng ban phải có màn hình riêng, insight riêng và hành động riêng:

| Phòng ban | Câu hỏi dashboard cần trả lời |
|---|---|
| Leadership | Vấn đề nào nghiêm trọng nhất và ai cần xử lý? |
| Customer Service | Case nào cần xử lý trước và phản hồi khách thế nào? |
| Commercial | Danh mục/sản phẩm nào đang yếu hơn đối thủ? |
| Marketing | Campaign/thông điệp nào đang gây phản ứng tiêu cực? |
| E-commerce | Kênh online nào đang lỗi và lỗi nằm ở bước nào trong funnel? |

Nếu cải tiến theo hướng này, demo sẽ không chỉ là một dashboard phân tích dữ liệu, mà trở thành một công cụ hỗ trợ ra quyết định thực sự cho doanh nghiệp.
