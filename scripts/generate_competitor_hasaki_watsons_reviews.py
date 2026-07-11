#!/usr/bin/env python3
"""Generate the sixth synthetic VoC database for Hasaki and Watsons.

The generator is deterministic, uses competitor_reviews_real.json as its main
seed source when available, enriches every row with a product catalog, and only
writes data/competitor_hasaki_watsons_website_reviews.csv.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


SEED = 20260711
TZ = timezone(timedelta(hours=7))
START = datetime(2026, 4, 11, 8, 0, tzinfo=TZ)
END = datetime(2026, 7, 11, 22, 0, tzinfo=TZ)

FIELDS = [
    "feedback_id", "competitor_name", "brand", "source", "platform",
    "channel_type", "rating", "raw_text", "review_text_present", "sentiment",
    "topic", "intent", "severity", "has_image", "image_caption", "media_count",
    "has_video", "buyer_username_masked", "official_response_present",
    "official_response", "helpful_count", "timestamp", "product_id", "product_name",
    "main_category", "category_group", "sub_category", "product_line",
    "benchmark_dimension", "competitor_strength_flag", "competitor_weakness_flag",
    "is_spike_event", "data_origin", "metadata_json",
]

RATING_TARGETS = {
    "Hasaki": {5: 95, 4: 65, 3: 35, 2: 35, 1: 20},
    "Watsons": {5: 85, 4: 60, 3: 40, 2: 40, 1: 25},
}

TAXONOMY = {
    "Chăm sóc da mặt": [
        "Tẩy trang", "Sữa rửa mặt", "Toner - Nước hoa hồng", "Serum - Tinh chất",
        "Mặt Nạ", "Kem - Gel - Xịt dưỡng ẩm", "Kem dưỡng sáng - Mờ thâm",
        "Kem ngăn ngừa lão hóa", "Chống nắng", "Chăm sóc da vùng mắt",
        "Chăm sóc da dầu mụn",
    ],
    "Trang điểm": [
        "Kem nền - BB Cream", "Cushion - Phấn nước", "Phấn nền - Phấn phủ",
        "Che khuyết điểm", "Má hồng", "Kem lót", "Chì kẻ mày", "Mascara",
        "Kẻ mắt - Eyeliner", "Phấn mắt", "Son môi", "Son dưỡng",
        "Bông mút trang điểm", "Cọ trang điểm",
    ],
    "Chăm sóc cơ thể": [
        "Sữa tắm", "Xà phòng tắm", "Nước rửa tay", "Tẩy tế bào chết cơ thể",
        "Khử Mùi Dành Cho Nữ", "Khử Mùi Dành Cho Nam",
        "Dưỡng ẩm - Dưỡng trắng cơ thể", "Dầu dưỡng thể", "Băng vệ sinh - Tampon",
        "Dung dịch vệ sinh", "Chăm sóc da tay & móng", "Chăm sóc da chân",
    ],
    "Chăm sóc sức khỏe": [
        "Nhóm Vitamin & Khoáng Chất", "Nhóm Omega", "Hỗ trợ xương khớp",
        "Hỗ trợ não - giấc ngủ", "Hỗ trợ mắt", "Hỗ trợ tiêu hóa", "Hỗ trợ hô hấp",
        "Hỗ trợ làm đẹp da", "Hỗ trợ giảm cân", "Bao Cao Su", "Gel Bôi Trơn",
        "Que - Bút Thử Thai", "Chăm sóc Mắt - Mũi - Họng",
        "Cao - Dầu - Miếng dán", "Thực phẩm dinh dưỡng",
    ],
    "Chăm sóc cá nhân": [
        "Kem đánh răng", "Nước súc miệng", "Bàn chải đánh răng", "Khẩu trang",
        "Khăn giấy", "Vật dụng cá nhân khác",
    ],
    "Chăm sóc tóc": [
        "Dầu gội", "Dầu xả", "Dưỡng tóc", "Nhuộm tóc", "Tạo kiểu tóc", "Phụ kiện tóc",
    ],
    "Mẹ Và Bé": [
        "Vitamins & Thực phẩm bổ sung cho mẹ", "Chăm sóc da cho mẹ",
        "Chăm sóc cơ thể cho mẹ", "Vitamins & Thực phẩm bổ sung cho bé",
        "Tã & Khăn ướt", "Tắm gội cho bé", "Chăm sóc da & Chống nắng cho bé",
        "Chăm sóc răng miệng cho bé",
    ],
}

EXAMPLE_PRODUCTS = {
    "Hasaki": [
        ("Sữa Rửa Mặt CeraVe Foaming Cleanser 236ml", "Chăm sóc da mặt", "Sữa rửa mặt", "CeraVe Foaming"),
        ("Kem Chống Nắng La Roche-Posay Anthelios SPF50+ 50ml", "Chăm sóc da mặt", "Chống nắng", "La Roche-Posay Anthelios"),
        ("Nước Tẩy Trang Bioderma Sensibio H2O 500ml", "Chăm sóc da mặt", "Tẩy trang", "Bioderma Sensibio"),
        ("Serum The Ordinary Niacinamide 10% + Zinc 1% 30ml", "Chăm sóc da mặt", "Serum - Tinh chất", "The Ordinary Niacinamide"),
        ("Mặt Nạ Mediheal N.M.F Aquaring Ampoule Mask", "Chăm sóc da mặt", "Mặt Nạ", "Mediheal N.M.F"),
        ("Dầu Gội Tsubaki Premium Repair 490ml", "Chăm sóc tóc", "Dầu gội", "Tsubaki Premium Repair"),
        ("Son Dưỡng DHC Lip Cream 1.5g", "Trang điểm", "Son dưỡng", "DHC Lip Cream"),
        ("Vitamin C DHC 60 Ngày", "Chăm sóc sức khỏe", "Nhóm Vitamin & Khoáng Chất", "DHC Vitamin C"),
    ],
    "Watsons": [
        ("Watsons Collagen Body Wash 1L", "Chăm sóc cơ thể", "Sữa tắm", "Watsons Collagen"),
        ("Watsons Ultra Bright Body Lotion 330ml", "Chăm sóc cơ thể", "Dưỡng ẩm - Dưỡng trắng cơ thể", "Watsons Ultra Bright"),
        ("Sữa Rửa Mặt Senka Perfect Whip 120g", "Chăm sóc da mặt", "Sữa rửa mặt", "Senka Perfect Whip"),
        ("Kem Chống Nắng Anessa Perfect UV Sunscreen 60ml", "Chăm sóc da mặt", "Chống nắng", "Anessa Perfect UV"),
        ("Nước Tẩy Trang L'Oréal Micellar Water 400ml", "Chăm sóc da mặt", "Tẩy trang", "L'Oréal Micellar"),
        ("Dầu Gội Pantene Pro-V 650ml", "Chăm sóc tóc", "Dầu gội", "Pantene Pro-V"),
        ("Kem Đánh Răng Sensodyne Repair & Protect 100g", "Chăm sóc cá nhân", "Kem đánh răng", "Sensodyne Repair & Protect"),
        ("Mặt Nạ Watsons Bird Nest Essence Mask", "Chăm sóc da mặt", "Mặt Nạ", "Watsons Bird Nest"),
    ],
}

BRANDS = {
    "Hasaki": ["CeraVe", "Bioderma", "La Roche-Posay", "Eucerin", "Vichy", "DHC", "Mediheal", "Tsubaki", "Maybelline", "L'Oréal", "Cetaphil", "Anessa"],
    "Watsons": ["Watsons", "Senka", "Anessa", "Pantene", "Sensodyne", "L'Oréal", "Nivea", "Dove", "Hada Labo", "Colgate", "Kundal", "Garnier"],
}

VARIANTS = [
    "Dịu Nhẹ", "Fresh Care", "Moisture Plus", "Bright Complete", "Sensitive",
    "Daily Defense", "Aqua Balance", "Repair Expert", "Natural Glow", "Premium Care",
]
SIZES = ["30ml", "50ml", "100ml", "120ml", "200ml", "250ml", "330ml", "400ml", "500ml", "60 viên"]

DIMENSION_TOPIC = {
    "Delivery Experience": "Delivery",
    "Promotion Clarity": "Promotion",
    "Website Experience": "App or Website Issue",
    "Product Authenticity": "Product Authenticity",
    "Product Quality": "Product Quality",
    "Pricing": "Price",
    "Return and Refund": "Return or Refund",
    "Customer Service": "Customer Service",
    "Product Availability": "Product Availability",
    "Store Experience": "Staff Service",
    "Loyalty Program": "Membership or Loyalty",
    "Packaging": "Packaging",
}

STRENGTHS = {
    "Hasaki": ["Promotion Clarity", "Product Availability", "Delivery Experience", "Product Quality"],
    "Watsons": ["Product Authenticity", "Store Experience", "Packaging", "Product Quality"],
}
WEAKNESSES = {
    "Hasaki": ["Website Experience", "Customer Service", "Packaging"],
    "Watsons": ["Pricing", "Return and Refund", "Promotion Clarity", "Delivery Experience"],
}
NEUTRAL_DIMS = ["Loyalty Program", "Product Authenticity", "Pricing", "Customer Service", "Store Experience"]

TEXT = {
    "Hasaki": {
        "Delivery Experience": {
            "pos": ["Hasaki giao nhanh hơn dự kiến, đơn đủ hàng và theo dõi trạng thái rõ.", "Đặt hôm trước hôm sau nhận, ship nhanh, sản phẩm còn nguyên seal."],
            "neg": ["Đơn cập nhật đã giao nhưng mình nhận trễ, phải nhắn hỗ trợ mới kiểm tra.", "Giao chậm hơn lịch hẹn hai ngày, trạng thái đơn đứng yên khá lâu."],
        },
        "Promotion Clarity": {
            "pos": ["Giá sale và điều kiện voucher ghi rõ nên checkout không bị rối.", "Khuyến mãi dễ hiểu, quà tặng hiển thị ngay trong giỏ và nhận đủ."],
            "neg": ["Banner ghi giảm sâu nhưng đến bước thanh toán mới thấy điều kiện khác.", "Mã ưu đãi báo còn lượt mà áp vào giỏ không được, giải thích chưa rõ."],
        },
        "Website Experience": {
            "pos": ["Website lọc theo loại da khá tiện, tìm sản phẩm nhanh.", "Trang sản phẩm có thông tin rõ, đặt hàng trên web mượt."],
            "neg": ["Hasaki app bị lag lúc sale, thanh toán xong nhưng đơn chưa xác nhận.", "Web quay vòng liên tục trong khung giờ sale, thêm vào giỏ mấy lần mới được.", "Đợt sale đông quá, app báo lỗi thanh toán rồi tự thoát, khá mất thời gian."],
        },
        "Product Authenticity": {
            "pos": ["Hàng có tem, seal và thông tin lô rõ, mua ở Hasaki thấy yên tâm.", "Sản phẩm chính hãng, kiểm tra bao bì và mã lô đều ổn."],
            "neg": ["Tem phụ dán hơi lệch nên mình phải hỏi lại nguồn gốc sản phẩm.", "Bao bì khác lần mua trước, mong shop xác nhận giúp hàng chính hãng."],
        },
        "Product Quality": {
            "pos": ["Kết cấu thấm nhanh, không bí da, dùng vài hôm thấy hợp.", "Sản phẩm đúng mô tả, mùi nhẹ và hạn dùng còn xa."],
            "neg": ["Chất kem hơi tách lớp, dùng không giống lần mua trước.", "Mùi khá nồng và kết cấu bết hơn mình kỳ vọng."],
        },
        "Pricing": {
            "pos": ["Giá sau voucher tốt, so với vài nơi mình xem thì khá cạnh tranh.", "Mức giá ổn và có hiển thị phần tiết kiệm rõ ràng."],
            "neg": ["Giá niêm yết ổn nhưng phí giao hàng làm tổng đơn cao hơn dự tính.", "Món này chưa sale nhiều, giá vẫn nhỉnh hơn chỗ khác."],
        },
        "Return and Refund": {
            "pos": ["Yêu cầu đổi sản phẩm được hướng dẫn đủ bước và xử lý gọn.", "Hoàn tiền đúng thời gian đã báo, nhân viên cập nhật rõ."],
            "neg": ["Gửi yêu cầu đổi trả rồi nhưng chờ phản hồi hơi lâu.", "Quy trình hoàn tiền cần bổ sung nhiều ảnh, mất khá nhiều thời gian."],
        },
        "Customer Service": {
            "pos": ["Bạn tư vấn trả lời đúng trọng tâm, hướng dẫn chọn loại phù hợp.", "CSKH kiểm tra đơn nhanh và giải thích khá rõ."],
            "neg": ["Chờ tổng đài khá lâu mới gặp được tư vấn viên.", "Nhắn hỗ trợ từ sáng đến chiều mới có phản hồi, hơi chậm."],
        },
        "Product Availability": {
            "pos": ["Nhiều lựa chọn skincare, màu và dung tích mình cần đều còn hàng.", "Tìm serum khá dễ, web có nhiều hãng và bộ lọc hữu ích."],
            "neg": ["Sản phẩm báo còn hàng nhưng vào thanh toán lại hết.", "Màu mình cần hết khá lâu mà chưa thấy ngày về hàng."],
        },
        "Store Experience": {
            "pos": ["Nhận tại cửa hàng nhanh, nhân viên chuẩn bị đơn sẵn.", "Cửa hàng sạch, bạn nhân viên kiểm tra hàng kỹ trước khi giao."],
            "neg": ["Đến nhận hàng vẫn phải chờ tìm đơn khá lâu.", "Khu lấy hàng online hơi khó tìm, cần biển hướng dẫn rõ hơn."],
        },
        "Loyalty Program": {
            "pos": ["Điểm thành viên cập nhật ngay sau đơn và dễ kiểm tra.", "Đổi điểm khá tiện, quyền lợi hiển thị rõ trong tài khoản."],
            "neg": ["Điểm của đơn này chưa cộng dù đã nhận hàng.", "Hạng thành viên và điều kiện đổi điểm hơi khó theo dõi."],
        },
        "Packaging": {
            "pos": ["Đóng gói kỹ, có chống sốc và hộp sản phẩm không bị móp.", "Kiện hàng gọn chắc, chai có dán chống tràn cẩn thận."],
            "neg": ["Hasaki đóng gói lần này hơi sơ sài, hộp serum bị móp.", "Chai không có lớp chống tràn nên nắp bị lem một ít."],
        },
    },
    "Watsons": {},
}

# Watsons shares the same retail topics but uses competitor-specific wording.
TEXT["Watsons"] = {
    "Delivery Experience": {"pos": ["Watsons giao đúng hẹn, kiện hàng nguyên vẹn và đủ quà.", "Đơn online đến khá nhanh, tracking cập nhật đều."], "neg": ["Watsons giao hàng trễ hơn dự kiến 3 ngày, phải gọi CSKH mới kiểm tra.", "Đơn online chậm và trạng thái vận chuyển cập nhật chưa sát."]},
    "Promotion Clarity": {"pos": ["Chương trình mua kèm và quà tặng hiển thị rõ trong giỏ.", "Voucher áp được ngay, hóa đơn thể hiện mức giảm dễ hiểu."], "neg": ["Voucher có nhiều điều kiện, đến bước cuối mới biết chưa đủ giá trị đơn.", "Khuyến mãi chồng nhiều tầng nên mình không rõ ưu đãi nào được áp."]},
    "Website Experience": {"pos": ["Website Watsons dễ tìm nhóm chăm sóc cá nhân, checkout ổn.", "Trang web tải nhanh và phần tồn kho cửa hàng khá tiện."], "neg": ["Web đôi lúc tự đăng xuất khi đang thanh toán.", "Bộ lọc trên điện thoại hơi chậm và hay nhảy về đầu trang."]},
    "Product Authenticity": {"pos": ["Hàng chính hãng, seal kỹ và thông tin nhà phân phối đầy đủ.", "Mua tại Watsons yên tâm về nguồn gốc, mã lô và hạn dùng rõ."], "neg": ["Hộp ngoài trầy nên mình phải kiểm tra lại seal và mã lô.", "Tem phụ hơi mờ, mong Watsons kiểm tra giúp thông tin xuất xứ."]},
    "Product Quality": {"pos": ["Sữa tắm mùi dễ chịu, làm sạch ổn và không khô da.", "Sản phẩm chăm sóc cá nhân dùng ổn định, đúng mô tả."], "neg": ["Mùi sản phẩm nồng hơn mô tả, dùng chưa hợp lắm.", "Kết cấu hơi lỏng và nắp chai dùng không chắc tay."]},
    "Pricing": {"pos": ["Giá sau khi cộng điểm thành viên khá ổn.", "Combo có giá hợp lý và nhận đủ sản phẩm."], "neg": ["Watsons giá cao hơn chỗ khác, voucher điều kiện hơi nhiều.", "Chất lượng ổn nhưng giá niêm yết hơi cao so với cùng loại."]},
    "Return and Refund": {"pos": ["Nhân viên nhận đổi hàng đúng chính sách và kiểm tra nhanh.", "Tiền hoàn về đúng lịch, có email cập nhật từng bước."], "neg": ["Watsons đổi trả hơi khó, gửi yêu cầu mấy ngày chưa thấy phản hồi.", "Yêu cầu hoàn tiền phải bổ sung giấy tờ nhiều lần, xử lý chậm."]},
    "Customer Service": {"pos": ["CSKH lịch sự, kiểm tra tình trạng đơn và gọi lại đúng hẹn.", "Bạn hỗ trợ giải thích rõ cách dùng voucher."], "neg": ["Tổng đài chuyển bộ phận vài lần mà chưa xử lý xong.", "Phản hồi qua form khá chậm, mình phải liên hệ lại."]},
    "Product Availability": {"pos": ["Các món chăm sóc cơ thể phổ biến đều còn hàng và có nhiều dung tích.", "Tồn kho cửa hàng hiển thị khá chính xác."], "neg": ["Web báo còn nhưng cửa hàng xác nhận đã hết.", "Một số màu son hết hàng lâu chưa có lịch nhập."]},
    "Store Experience": {"pos": ["Nhận tại cửa hàng tiện, nhân viên thân thiện và kiểm tra đủ quà.", "Không gian cửa hàng dễ tìm sản phẩm, quầy thanh toán nhanh."], "neg": ["Giờ đông nên quầy thanh toán xếp hàng hơi lâu.", "Kệ khuyến mãi thiếu bảng giá nên phải hỏi nhân viên."]},
    "Loyalty Program": {"pos": ["Điểm Watsons Club cộng nhanh và dùng được ngay cho đơn sau.", "Ưu đãi thành viên khá hữu ích, lịch sử điểm dễ xem."], "neg": ["Điểm thành viên chưa đồng bộ giữa web và cửa hàng.", "Điều kiện dùng điểm cho đơn online chưa thật dễ hiểu."]},
    "Packaging": {"pos": ["Watsons đóng gói chắc chắn, hàng chính hãng, nhận đủ quà tặng.", "Chai được dán chống tràn và bọc riêng nên nhận hàng rất sạch."], "neg": ["Thùng ngoài chắc nhưng hộp sản phẩm bên trong vẫn bị xô lệch.", "Đơn có chai dung tích lớn nhưng lớp chống sốc hơi ít."]},
}

POSITIVE_RESPONSE = {
    "Hasaki": "Hasaki cảm ơn bạn đã tin tưởng và đánh giá sản phẩm/dịch vụ. Hasaki rất vui khi bạn hài lòng và mong tiếp tục được phục vụ bạn trong những lần mua sắm tiếp theo.",
    "Watsons": "Watsons xin cảm ơn bạn đã mua sắm và để lại đánh giá. Watsons rất vui khi sản phẩm/dịch vụ mang lại trải nghiệm tốt cho bạn.",
}
NEGATIVE_RESPONSE = {
    "Hasaki": "Hasaki rất tiếc vì trải nghiệm chưa tốt của bạn. Bạn vui lòng cung cấp mã đơn hàng để Hasaki kiểm tra và hỗ trợ trong thời gian sớm nhất.",
    "Watsons": "Watsons rất tiếc vì sự bất tiện này. Bạn vui lòng liên hệ bộ phận CSKH hoặc cung cấp mã đơn hàng để Watsons hỗ trợ kiểm tra.",
}


def make_catalog(competitor: str) -> list[dict[str, str]]:
    catalog: list[dict[str, str]] = []
    prefix = "HSK" if competitor == "Hasaki" else "WTS"
    used_subcategories = {(m, s) for _, m, s, _ in EXAMPLE_PRODUCTS[competitor]}
    for name, main, sub, line in EXAMPLE_PRODUCTS[competitor]:
        catalog.append({"product_name": name, "main_category": main, "sub_category": sub, "product_line": line})
    # Round-robin the taxonomy so a 60-product catalog covers all seven main
    # categories instead of exhausting the early categories first.
    queues = {
        main: [sub for sub in subs if (main, sub) not in used_subcategories]
        for main, subs in TAXONOMY.items()
    }
    remaining: list[tuple[str, str]] = []
    while len(remaining) < 52:
        for main in TAXONOMY:
            if queues[main] and len(remaining) < 52:
                remaining.append((main, queues[main].pop(0)))
    for idx, (main, sub) in enumerate(remaining[:52], start=len(catalog)):
        brand = BRANDS[competitor][idx % len(BRANDS[competitor])]
        variant = VARIANTS[idx % len(VARIANTS)]
        size = SIZES[(idx * 3) % len(SIZES)]
        catalog.append({
            "product_name": f"{brand} {sub} {variant} {size}",
            "main_category": main,
            "sub_category": sub,
            "product_line": f"{brand} {variant}",
        })
    for i, product in enumerate(catalog, 1):
        product["product_id"] = f"{prefix}-P{i:03d}"
        product["category_group"] = product["main_category"]
    assert len(catalog) == 60
    return catalog


def load_seed_records(path: Path) -> dict[str, dict[int, list[dict[str, Any]]]]:
    grouped: dict[str, dict[int, list[dict[str, Any]]]] = {
        "Hasaki": defaultdict(list), "Watsons": defaultdict(list)
    }
    if not path.exists():
        return grouped
    with path.open("r", encoding="utf-8-sig") as handle:
        payload = json.load(handle)
    if isinstance(payload, dict):
        payload = payload.get("reviews", payload.get("data", []))
    for item in payload:
        metadata = item.get("metadata") or {}
        source = item.get("source")
        competitor = metadata.get("competitor_name")
        if source == "competitor_hasaki" and competitor == "Hasaki":
            grouped["Hasaki"][int(item.get("rating", 0))].append(item)
        elif source == "competitor_watsons" and competitor == "Watsons":
            grouped["Watsons"][int(item.get("rating", 0))].append(item)
    return grouped


def infer_dimension(text: str) -> str:
    value = text.casefold()
    rules = [
        (("app", "web", "lag", "thanh toán"), "Website Experience"),
        (("giao", "ship", "đơn"), "Delivery Experience"),
        (("đóng gói", "móp", "chống sốc", "thùng"), "Packaging"),
        (("khuyến mãi", "voucher", "sale", "quà tặng"), "Promotion Clarity"),
        (("chính hãng", "seal", "tem", "nguồn gốc"), "Product Authenticity"),
        (("đổi", "trả", "hoàn tiền"), "Return and Refund"),
        (("giá", "đắt", "rẻ"), "Pricing"),
        (("nhân viên", "cửa hàng", "pickup"), "Store Experience"),
        (("hết hàng", "còn hàng"), "Product Availability"),
        (("cskh", "hỗ trợ", "tổng đài"), "Customer Service"),
        (("điểm", "thành viên"), "Loyalty Program"),
    ]
    for keywords, dimension in rules:
        if any(keyword in value for keyword in keywords):
            return dimension
    return "Product Quality"


def rating_schedule(competitor: str, rng: random.Random) -> list[int]:
    values = [rating for rating, count in RATING_TARGETS[competitor].items() for _ in range(count)]
    rng.shuffle(values)
    return values


def normal_timestamp(index: int, rng: random.Random) -> datetime:
    total_minutes = int((END - START).total_seconds() // 60)
    # Stratified spread prevents unrealistic empty periods.
    segment = total_minutes / 250
    minute = min(total_minutes, int(index * segment + rng.random() * segment))
    return START + timedelta(minutes=minute)


def spike_timestamp(index: int, competitor: str, rng: random.Random) -> datetime:
    cluster_start = datetime(2026, 6, 29 if competitor == "Hasaki" else 30, 9, 0, tzinfo=TZ)
    return cluster_start + timedelta(hours=(index * 7) % (9 * 24), minutes=rng.randrange(60))


def select_dimension(competitor: str, rating: int, index: int) -> str:
    if rating >= 4:
        preferred = STRENGTHS[competitor]
        return preferred[index % len(preferred)] if index % 5 != 0 else NEUTRAL_DIMS[index % len(NEUTRAL_DIMS)]
    if rating <= 2:
        weak = WEAKNESSES[competitor]
        return weak[index % len(weak)] if index % 5 != 0 else NEUTRAL_DIMS[index % len(NEUTRAL_DIMS)]
    mixed = STRENGTHS[competitor] + WEAKNESSES[competitor] + NEUTRAL_DIMS
    return mixed[index % len(mixed)]


def choose_intent(rating: int, dimension: str, index: int) -> str:
    if dimension == "Return and Refund" and rating <= 2:
        return "Return Request"
    if rating >= 4:
        return ["Praise", "Purchase Intent", "Competitor Comparison"][index % 3]
    if rating <= 2:
        return ["Complaint", "Question", "Suggestion"][index % 3]
    return ["Suggestion", "Question", "Competitor Comparison"][index % 3]


def synthetic_text(competitor: str, dimension: str, rating: int, index: int, product: dict[str, str]) -> str:
    polarity = "pos" if rating >= 4 else "neg" if rating <= 2 else ("pos" if index % 2 == 0 else "neg")
    base = TEXT[competitor][dimension][polarity][index % len(TEXT[competitor][dimension][polarity])]
    extras = [
        "", f" Mình mua {product['product_name']} và thấy thông tin trên trang khá đầy đủ.",
        " Hạn dùng còn xa nên yên tâm.", " Quà tặng trong đơn cũng đúng như hiển thị.",
        " Mong bên bán cải thiện ở lần tới.", " Nhìn chung trải nghiệm đúng với mức sao mình đánh giá.",
    ]
    return base + extras[index % len(extras)]


def build_records(competitor: str, seed_groups: dict[int, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    rng = random.Random(SEED + (1 if competitor == "Hasaki" else 2))
    catalog = make_catalog(competitor)
    ratings = rating_schedule(competitor, rng)
    # Choose the 25 lowest-rating positions as small, issue-focused spike clusters.
    spike_indices = set(sorted(range(250), key=lambda i: (ratings[i], i))[:25])
    source = "competitor_hasaki" if competitor == "Hasaki" else "competitor_watsons"
    prefix = "COMP-HSK" if competitor == "Hasaki" else "COMP-WTS"
    seed_cursor = Counter()
    rows = []
    for index, rating in enumerate(ratings):
        product = catalog[index % len(catalog)]
        is_spike = index in spike_indices
        if is_spike and competitor == "Hasaki":
            dimension = "Website Experience"
        elif is_spike and competitor == "Watsons":
            dimension = "Return and Refund" if index % 2 == 0 else "Promotion Clarity"
        else:
            dimension = select_dimension(competitor, rating, index)

        reusable = seed_groups.get(rating, [])
        use_seed = bool(reusable) and not is_spike and index % 5 == 0
        seed_item: dict[str, Any] | None = None
        if use_seed:
            cursor = seed_cursor[rating] % len(reusable)
            seed_item = reusable[cursor]
            seed_cursor[rating] += 1
            raw_text = str(seed_item.get("raw_text") or "").strip()
            if raw_text:
                dimension = infer_dimension(raw_text)
        else:
            raw_text = synthetic_text(competitor, dimension, rating, index, product)

        # Written reviews may be empty only for a deterministic subset of 4/5 stars.
        if rating in (4, 5) and not is_spike and index % 7 == 0:
            raw_text = ""
            seed_item = None
        elif not raw_text:
            raw_text = synthetic_text(competitor, dimension, rating, index, product)

        if is_spike:
            raw_text = synthetic_text(competitor, dimension, rating, index, product)
        sentiment = "Positive" if rating >= 4 else "Negative" if rating <= 2 else "Neutral"
        if raw_text and rating >= 4 and any(word in raw_text.casefold() for word in ("lag", "lỗi", "chậm", "móp", "khó")):
            sentiment = "Neutral"
        severity = "High" if rating == 1 else "Medium" if rating in (2, 3) else "Low"
        strength = rating >= 4 and dimension in STRENGTHS[competitor]
        weakness = rating <= 2 and dimension in WEAKNESSES[competitor]
        if is_spike:
            strength, weakness = False, True
            severity = "High" if rating == 1 else "Medium"
        # A small number of clearly mixed 4-star seed reviews can carry both flags.
        if sentiment == "Neutral" and rating == 4 and dimension in WEAKNESSES[competitor]:
            weakness = True

        timestamp = spike_timestamp(index, competitor, rng) if is_spike else normal_timestamp(index, rng)
        has_image = bool(seed_item.get("has_image")) if seed_item else (raw_text != "" and index % 9 == 0)
        has_video = raw_text != "" and index % 61 == 0
        media_count = int(has_image) + int(has_video)
        image_caption = "Ảnh sản phẩm và bao bì khi nhận hàng" if has_image else ""
        response_present = raw_text != "" and (rating <= 2 or index % 8 == 0)
        response = (POSITIVE_RESPONSE[competitor] if sentiment == "Positive" else NEGATIVE_RESPONSE[competitor]) if response_present else ""
        metadata = {
            "competitor_name": competitor,
            "seed_source_file": "competitor_reviews_real.json" if seed_item else None,
            "seed_feedback_id": seed_item.get("feedback_id") if seed_item else None,
            "seed_product_category": seed_item.get("product_category") if seed_item else None,
            "catalog_version": "competitor_catalog_v1",
            "generation_seed": SEED,
            "benchmark_profile": "Guardian competitor benchmark",
            "spike_cluster": (
                "sale_website_overload" if is_spike and competitor == "Hasaki" else
                "return_refund_promotion_complexity" if is_spike else None
            ),
        }
        rows.append({
            "feedback_id": f"{prefix}-{index + 1:04d}",
            "competitor_name": competitor,
            "brand": competitor,
            "source": source,
            "platform": "Competitor Official Website",
            "channel_type": "website_review",
            "rating": rating,
            "raw_text": raw_text,
            "review_text_present": bool(raw_text),
            "sentiment": sentiment,
            "topic": DIMENSION_TOPIC[dimension],
            "intent": choose_intent(rating, dimension, index),
            "severity": severity,
            "has_image": has_image,
            "image_caption": image_caption,
            "media_count": media_count,
            "has_video": has_video,
            "buyer_username_masked": f"khach_{hashlib.sha1(f'{competitor}-{index}'.encode()).hexdigest()[:6]}***",
            "official_response_present": response_present,
            "official_response": response,
            "helpful_count": rng.choices(range(0, 25), weights=[35, 20, 12, 8, 6, 4, 3, 2, 2, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1])[0],
            "timestamp": timestamp.isoformat(timespec="seconds"),
            **product,
            "benchmark_dimension": dimension,
            "competitor_strength_flag": strength,
            "competitor_weakness_flag": weakness,
            "is_spike_event": is_spike,
            "data_origin": "Synthetic / Seed-Expanded",
            "metadata_json": json.dumps(metadata, ensure_ascii=False, separators=(",", ":")),
        })
    return rows


def validate(rows: list[dict[str, Any]]) -> None:
    assert len(rows) == 500, f"Expected 500 rows, got {len(rows)}"
    counts = Counter(row["competitor_name"] for row in rows)
    assert counts == {"Hasaki": 250, "Watsons": 250}, counts
    assert len({row["feedback_id"] for row in rows}) == 500
    allowed_categories = set(TAXONOMY)
    required_product = ["product_id", "product_name", "main_category", "category_group", "sub_category", "product_line"]
    required_base = ["competitor_name", "brand", "source", "platform", "channel_type", "rating", "timestamp", "product_id"]
    for row in rows:
        assert all(row[field] not in (None, "") for field in required_base), row["feedback_id"]
        assert all(row[field] not in (None, "") for field in required_product), row["feedback_id"]
        assert row["main_category"] in allowed_categories
        assert row["sub_category"] in TAXONOMY[row["main_category"]]
        assert START <= datetime.fromisoformat(row["timestamp"]) <= END
        assert row["raw_text"] is not None
        if row["rating"] <= 3:
            assert row["raw_text"].strip(), row["feedback_id"]
        if not row["raw_text"]:
            assert row["rating"] in (4, 5)
            assert row["review_text_present"] is False
        json.loads(row["metadata_json"])
    for competitor, targets in RATING_TARGETS.items():
        subset = [row for row in rows if row["competitor_name"] == competitor]
        assert Counter(row["rating"] for row in subset) == targets
        assert len({row["product_id"] for row in subset}) >= 50
        assert {row["rating"] for row in subset} == {1, 2, 3, 4, 5}
        spikes = [row for row in subset if row["is_spike_event"]]
        assert 20 <= len(spikes) <= 30
    assert sum(bool(row["is_spike_event"]) for row in rows) >= 40
    assert sum(bool(row["competitor_strength_flag"]) for row in rows) >= 80
    assert sum(bool(row["competitor_weakness_flag"]) for row in rows) >= 80
    key_dimensions = {"Product Authenticity", "Delivery Experience", "Promotion Clarity", "Return and Refund"}
    assert sum(row["benchmark_dimension"] in key_dimensions for row in rows) >= 100


def display_counter(title: str, counter: Counter[Any]) -> None:
    print(f"\n{title}")
    for key, value in sorted(counter.items(), key=lambda item: str(item[0])):
        print(f"  {key}: {value}")


def print_summary(rows: list[dict[str, Any]], output_path: Path, seed_path: Path) -> None:
    print("=" * 72)
    print("VALIDATION PASSED - COMPETITOR WEBSITE REVIEWS")
    print(f"Output: {output_path}")
    print(f"Seed source: {seed_path} ({'loaded' if seed_path.exists() else 'not available; synthetic fallback used'})")
    print(f"Total rows: {len(rows)}")
    display_counter("Rows by competitor", Counter(row["competitor_name"] for row in rows))
    for competitor in ("Hasaki", "Watsons"):
        subset = [row for row in rows if row["competitor_name"] == competitor]
        display_counter(f"Rating distribution - {competitor}", Counter(row["rating"] for row in subset))
        display_counter(f"Sentiment distribution - {competitor}", Counter(row["sentiment"] for row in subset))
        display_counter(f"Topic distribution - {competitor}", Counter(row["topic"] for row in subset))
        display_counter(f"Category distribution - {competitor}", Counter(row["main_category"] for row in subset))
    display_counter("Benchmark dimension distribution", Counter(row["benchmark_dimension"] for row in rows))
    print(f"\nCompetitor strength records: {sum(bool(row['competitor_strength_flag']) for row in rows)}")
    print(f"Competitor weakness records: {sum(bool(row['competitor_weakness_flag']) for row in rows)}")
    display_counter("Spike records by competitor", Counter(row["competitor_name"] for row in rows if row["is_spike_event"]))
    print(f"Rows with official response: {sum(bool(row['official_response_present']) for row in rows)}")
    print(f"Rows with empty raw_text: {sum(not row['raw_text'] for row in rows)}")
    unique_products = {name: len({row['product_id'] for row in rows if row['competitor_name'] == name}) for name in ("Hasaki", "Watsons")}
    display_counter("Unique product_id values by competitor", Counter(unique_products))
    reused = sum(json.loads(row["metadata_json"])["seed_feedback_id"] is not None for row in rows)
    print(f"Seed records reused/enriched: {reused}")
    print("=" * 72)


def parse_args() -> argparse.Namespace:
    repo_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=Path, default=repo_root / "data" / "competitor_reviews_real.json")
    parser.add_argument("--output", type=Path, default=repo_root / "data" / "competitor_hasaki_watsons_website_reviews.csv")
    return parser.parse_args()


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()
    seed_groups = load_seed_records(args.seed)
    rows = build_records("Hasaki", seed_groups["Hasaki"]) + build_records("Watsons", seed_groups["Watsons"])
    validate(rows)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction="raise", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print_summary(rows, args.output, args.seed)


if __name__ == "__main__":
    main()
