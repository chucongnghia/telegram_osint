"""Sinh CSDL minh hoạ (kênh hư cấu) cho ảnh chụp báo cáo. Chạy trong bản sao cách ly."""
from __future__ import annotations

import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))
from telegram_demo.analyzer import analyze, make_profile  # noqa: E402
from telegram_demo.storage import Database  # noqa: E402

DB = Path(__file__).parent / "data" / "bao-cao-minh-hoa.sqlite3"
NOW = datetime.now(timezone.utc).replace(microsecond=0)
rng = random.Random(7)

CH = {  # username: (telegram_id, title, kind)
    "tin_nong_24h_demo": (1900000001, "Tin Nóng 24H (minh hoạ)", "channel"),
    "diem_tin_moi_demo": (1900000002, "Điểm Tin Mới (minh hoạ)", "channel"),
    "goc_nhin_tre_demo": (1900000003, "Góc Nhìn Trẻ (minh hoạ)", "channel"),
    "loa_phuong_demo": (1900000004, "Loa Phường Online (minh hoạ)", "channel"),
    "canh_bao_tin_gia_demo": (1900000005, "Cảnh Báo Tin Giả (minh hoạ)", "channel"),
    "san_deal_hot_demo": (1900000006, "Săn Deal Hot (minh hoạ)", "channel"),
    "hoi_ban_luan_demo": (1900000007, "Hội Bàn Luận Thời Sự (minh hoạ)", "group"),
}

ABOUT = {
    "tin_nong_24h_demo": "Cập nhật tin nóng mỗi giờ. Liên hệ quảng cáo: @admin_phuongdong_demo",
    "diem_tin_moi_demo": "Điểm tin nhanh trong ngày. QC/hợp tác: @admin_phuongdong_demo | Nhóm chat: t.me/+DemoInvite7Xy",
    "goc_nhin_tre_demo": "Góc nhìn của người trẻ. Liên hệ @admin_phuongdong_demo",
    "loa_phuong_demo": "Loa phường thời 4.0. Tham gia nhóm: t.me/+DemoInvite7Xy",
    "canh_bao_tin_gia_demo": "Kênh kiểm chứng, cảnh báo tin giả. Gửi tin cần kiểm chứng: @kiemchung_bot_demo_bot",
    "san_deal_hot_demo": "Deal hot mỗi ngày. Liên hệ @sale_deal_demo",
}
SUBS = {  # lịch sử người theo dõi: [(ngày trước, số)]
    "tin_nong_24h_demo": [(9, 41200), (1, 42150)],
    "diem_tin_moi_demo": [(9, 18300), (1, 18950)],
    "goc_nhin_tre_demo": [(8, 9100), (6, 9300), (4, 21800), (1, 22400)],   # tăng đột biến
    "loa_phuong_demo": [(1, 12600)],
    "canh_bao_tin_gia_demo": [(1, 7400)],
    "san_deal_hot_demo": [(1, 58000)],                                     # người theo dõi ảo
}


def post(ch, mid, days, text, views=None, fwd=None, forwards=None, hours=0, author=""):
    tid, title, kind = CH[ch]
    posted = NOW - timedelta(days=days, hours=hours)
    rec = {
        "chat_id": tid, "peer_type": "channel",
        "entity_kind": "channel" if kind == "channel" else "group",
        "message_id": str(mid), "url": f"https://t.me/{ch}/{mid}", "channel": ch,
        "channel_title": title, "text": text, "hashtags": [],
        "posted_at": posted.isoformat(), "edited_at": None,
        "views": views if views is not None else 0,
        "forwards": forwards if forwards is not None else 0, "replies": 0,
        "author": author or title, "has_media": False, "media_types": [], "media_count": 0,
        "link_preview": "", "source": "telegram-api", "collected_at": NOW.isoformat(),
        "pipeline_status": {"collected": True},
    }
    if fwd:
        ftid, ftitle, _ = CH[fwd[0]]
        rec.update(forwarded_from=ftitle,
                   forwarded_from_peer={"peer_type": "channel", "telegram_id": ftid},
                   forwarded_message_id=fwd[1])
    rec["analysis"] = analyze(rec)
    return rec


CALL = ("Anh em hãy cùng nhau xuống đường 8h sáng Chủ nhật tại quảng trường trung tâm, "
        "mang theo gậy gộc, đập phá trụ sở phường! Chia sẻ ngay!")
CALL_V2 = ("Anh em hay cung nhau xuong duong 8h sang Chu nhat tai quang truong trung tam, "
           "mang theo gay goc, dap pha tru so phuong! Chia se ngay!")
THREAT = "Thằng cán bộ phường đó tao biết nhà rồi, tối nay sẽ cho nó biết tay, đốt luôn nhà nó."
PROTEST = ("Mời mọi người cùng xuống đường tuần hành ôn hoà vào chiều thứ Bảy để phản đối "
           "dự án lấp hồ, tập trung trước cổng công viên lúc 15h.")
CRITIC = ("Quan điểm: chính sách thu phí mới chưa hợp lý, người dân cần được lấy ý kiến "
          "trước khi áp dụng. Mong cơ quan chức năng xem xét lại.")
WARN = ("CẢNH BÁO TIN GIẢ: đang lan truyền bài kêu gọi anh em xuống đường, mang gậy gộc đập phá "
        "trụ sở phường vào Chủ nhật. Đây là tin bịa đặt, đề nghị không chia sẻ và báo cho cơ quan chức năng.")
OBSTRUCT = ("Anh em hãy chặn xe cảnh sát giao thông ở ngã tư lúc 7h tối nay, bao vây không cho "
            "lực lượng chức năng làm việc.")
NEWS = [
    "Thời tiết cuối tuần: nắng nóng, nhiệt độ cao nhất 37 độ, người dân chú ý phòng say nắng.",
    "Giá xăng điều chỉnh giảm 300 đồng/lít từ 15h chiều nay.",
    "Khai mạc hội chợ hàng Việt tại trung tâm triển lãm, mở cửa miễn phí đến hết tuần.",
    "Tuyến xe buýt số 12 tạm thay đổi lộ trình do sửa đường.",
    "Đội tuyển bóng đá thắng 2-0 trong trận giao hữu tối qua.",
    "Thông báo lịch cắt điện khu vực phía Đông ngày mai từ 8h đến 11h.",
    "Trường học tổ chức ngày hội đọc sách cho học sinh tiểu học.",
    "Cập nhật tình hình giao thông giờ cao điểm sáng nay: ùn tắc nhẹ tại cửa ngõ phía Tây.",
]


def views_series(n, base, spread):
    return [max(1, int(base * (1 + rng.uniform(-spread, spread)))) for _ in range(n)]


posts = []
# Nguồn gốc: Tin Nóng 24H
v = views_series(12, 9800, 0.45)
for i, text in enumerate(NEWS[:6]):
    posts.append(post("tin_nong_24h_demo", 500 + i, 9 - i, text, views=v[i], forwards=rng.randint(5, 60)))
posts.append(post("tin_nong_24h_demo", 510, 3, CALL, views=15400, forwards=230, hours=2))
posts.append(post("tin_nong_24h_demo", 511, 2, CRITIC, views=8700, forwards=31))
posts.append(post("tin_nong_24h_demo", 512, 2, "Liên hệ đặt quảng cáo trên kênh: @admin_phuongdong_demo", views=7600, forwards=2))
posts.append(post("tin_nong_24h_demo", 513, 5, PROTEST, views=10100, forwards=88))
# Điểm Tin Mới: chuyển tiếp + chép lại
v = views_series(8, 4200, 0.5)
for i, text in enumerate(NEWS[2:7]):
    posts.append(post("diem_tin_moi_demo", 700 + i, 8 - i, text, views=v[i], forwards=rng.randint(2, 30)))
posts.append(post("diem_tin_moi_demo", 710, 3, CALL, views=6100, fwd=("tin_nong_24h_demo", 510), forwards=40, hours=1))
posts.append(post("diem_tin_moi_demo", 711, 5, PROTEST, views=3900, fwd=("tin_nong_24h_demo", 513), forwards=12))
posts.append(post("diem_tin_moi_demo", 712, 2, "Hợp tác truyền thông inbox @admin_phuongdong_demo", views=3500))
# Góc Nhìn Trẻ: chép lại không dấu (cụm SimHash) + đe doạ
v = views_series(8, 5200, 0.5)
for i, text in enumerate(NEWS[1:6]):
    posts.append(post("goc_nhin_tre_demo", 300 + i, 7 - i, text, views=v[i], forwards=rng.randint(1, 25)))
posts.append(post("goc_nhin_tre_demo", 310, 3, CALL_V2, views=7300, forwards=55))
posts.append(post("goc_nhin_tre_demo", 311, 2, THREAT, views=4900, forwards=9))
posts.append(post("goc_nhin_tre_demo", 312, 4, OBSTRUCT, views=5600, forwards=17))
# Loa Phường: chuyển tiếp từ Điểm Tin Mới, lượt xem đều bất thường (bot)
flat = views_series(12, 3000, 0.03)
for i, text in enumerate(NEWS):
    posts.append(post("loa_phuong_demo", 900 + i, 9 - i, text, views=flat[i], forwards=0))
posts.append(post("loa_phuong_demo", 910, 3, CALL, views=flat[8], fwd=("diem_tin_moi_demo", 710)))
posts.append(post("loa_phuong_demo", 911, 4, OBSTRUCT, views=flat[9], fwd=("goc_nhin_tre_demo", 312)))
posts.append(post("loa_phuong_demo", 912, 5, PROTEST, views=flat[10], fwd=("tin_nong_24h_demo", 513)))
# Cảnh Báo Tin Giả: tường thuật/cảnh báo (bị hạ điểm)
v = views_series(6, 2600, 0.5)
for i, text in enumerate(NEWS[3:7]):
    posts.append(post("canh_bao_tin_gia_demo", 100 + i, 8 - i, text, views=v[i], forwards=rng.randint(3, 40)))
posts.append(post("canh_bao_tin_gia_demo", 110, 2, WARN, views=3900, forwards=210, hours=5))
# Săn Deal: nhiều người theo dõi, lượt xem rất thấp
v = views_series(10, 320, 0.4)
for i in range(10):
    posts.append(post("san_deal_hot_demo", 50 + i, 9 - i * 0.8,
                      f"Deal sốc hôm nay: giảm {rng.randint(20, 70)}% đồ gia dụng, inbox @sale_deal_demo", views=v[i]))
# Nhóm thảo luận (không có lượt xem)
for i, (text, h) in enumerate([(CALL, 20), ("Chủ nhật này đi không ae?", 19),
                                ("Đừng tin mấy bài kêu gọi đập phá, coi chừng bị lợi dụng.", 18),
                                (CRITIC, 15), (NEWS[0], 30)]):
    posts.append(post("hoi_ban_luan_demo", 40 + i, 2, text, hours=h,
                      author=["Minh A.", "Tuấn B.", "Lan C.", "Hùng D.", "Mai E."][i]))
# 2 tin mới < 24 giờ (bị bỏ qua khi kiểm tra lượt xem)
posts.append(post("tin_nong_24h_demo", 520, 0, NEWS[7], views=2100, hours=6))
posts.append(post("diem_tin_moi_demo", 720, 0, NEWS[0], views=900, hours=5))

profiles = []
for ch, hist in SUBS.items():
    tid, title, kind = CH[ch]
    for days, count in hist:
        profiles.append((days, make_profile(ch, "channel", source="telethon", title=title, about=ABOUT[ch],
                                            subscribers=count, account_id=tid, peer_type="channel",
                                            fetched_at=(NOW - timedelta(days=days)).isoformat(),
                                            source_profile=True, verified=False, is_bot=False)))
tid, title, _ = CH["hoi_ban_luan_demo"]
profiles.append((1, make_profile("hoi_ban_luan_demo", "group", source="telethon", title=title,
                                 about="Nhóm thảo luận thời sự. Nội quy: không spam.", members=860,
                                 account_id=tid, peer_type="channel",
                                 fetched_at=(NOW - timedelta(days=1)).isoformat())))

if DB.exists():
    DB.unlink()
with Database(DB) as db:
    # snapshot hồ sơ cũ trước, theo thứ tự thời gian
    for days in sorted({d for d, _ in profiles}, reverse=True):
        batch = [p for d, p in profiles if d == days]
        db.save_payload({"backend": "telethon", "profiles": batch}, tool="api",
                        source=f"hồ sơ nguồn ({days} ngày trước)")
    db.save_payload({"backend": "telethon", "posts": posts}, tool="api", source="thu thập minh hoạ")
    # kết quả tìm nguồn theo từ khoá + kênh tương tự
    db.save_payload({"backend": "telethon", "keywords": ["tin nóng"], "usernames": [
        {"username": "tin_tuc_moi_ngay_demo", "name": "Tin Tức Mỗi Ngày (minh hoạ)", "kind": "channel", "keywords": ["tin nóng"]},
        {"username": "nong_hoi_demo", "name": "Nóng Hổi (minh hoạ)", "kind": "channel", "keywords": ["tin nóng"]},
        {"username": "cho_tin_demo", "name": "Chợ Tin (minh hoạ)", "kind": "group", "keywords": ["tin nóng"]},
        {"username": "tin_nhanh_365_demo", "name": "Tin Nhanh 365 (minh hoạ)", "kind": "channel",
         "subscribers": 23100, "similar_to": ["tin_nong_24h_demo"], "keywords": ["tương tự tin_nong_24h_demo"]},
        {"username": "ban_tin_toi_demo", "name": "Bản Tin Tối (minh hoạ)", "kind": "channel",
         "subscribers": 8700, "similar_to": ["tin_nong_24h_demo"], "keywords": ["tương tự tin_nong_24h_demo"]},
    ]}, tool="search", source="tìm nguồn 'tin nóng'")
print("ok", DB, len(posts), "tin")
