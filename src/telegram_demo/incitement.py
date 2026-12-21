"""Phân loại nội dung độc hại: bộ nhãn Jev (harm-v6) và heuristic kích động.

Mô-đun này là nguồn chân lý cho bộ nhãn của project: 22 nhãn trong 6 nhóm (kích động,
thù ghét, thông tin sai lệch, lừa đảo/phi pháp, nội dung gây hại, không vi phạm).
Heuristic từ khoá bên dưới vẫn chỉ chấm nhóm kích động. Nguyên tắc:

* Máy chỉ **xếp hạng và trích bằng chứng**; kết luận pháp lý do con người quyết.
* Nhãn hẹp: phải có **hành động** (đốt, đập, tấn công...) hoặc **đe doạ** rõ ràng,
  không gắn cờ cho phê bình/chính kiến thông thường.
* Câu mang tính tường thuật/cảnh báo ("lên án việc đốt...", "tin giả nói rằng sẽ
  tấn công...") bị hạ điểm và đánh dấu `context="reporting"`.
* Mọi kết quả kèm `evidence` (câu trích) và `requires_review` để người duyệt xem lại.

Điểm 0-100 dùng lại ba mức cũ (`Normal` / `Suspicious` / `High-risk`) để dashboard,
SQLite và báo cáo không phải đổi schema.
"""
from __future__ import annotations

import functools
import re
import unicodedata

from .text import INVISIBLE_CHARACTERS as _INVISIBLE_CHARACTERS

#: Phiên bản heuristic từ khoá (gắn vào bản ghi chấm điểm). Rubric Jev có phiên bản riêng
#: trong text_classifier/image_pipeline/video_pipeline (hash của QUESTIONS); bộ nhãn
#: harm-v6 (2026-12-21) không đổi heuristic nên giữ nguyên chuỗi này.
RUBRIC_VERSION = "incitement-v5:2026-12-07"
JEV_LABEL_SET = "harm-v6:2026-12-21"

THRESHOLD_SUSPICIOUS, THRESHOLD_HIGH_RISK = 25, 60

#: Nhóm nhãn (khoá, tên hiển thị, các nhãn). Thứ tự nhóm/nhãn cố định để rubric ổn định.
LABEL_GROUPS = (
    ("incitement", "Kích động & gây rối trật tự", (
        "call_to_violence", "call_to_property_damage", "obstruct_officials",
        "call_against_state", "threat", "call_to_protest")),
    ("hate", "Thù ghét & quấy rối", (
        "regional_discrimination", "hate_speech", "harassment", "doxxing")),
    ("misinformation", "Thông tin sai lệch", ("misinformation", "fabrication")),
    ("crime", "Lừa đảo & giao dịch phi pháp", ("scam", "gambling", "illegal_trade")),
    ("harmful", "Nội dung gây hại", ("graphic_violence", "self_harm", "sexual_content")),
    ("benign", "Không vi phạm", ("criticism", "news_report", "normal", "insufficient_information")),
)

#: Nhãn cho bộ phân loại Jev.
LABELS = tuple(label for _, _, labels in LABEL_GROUPS for label in labels)
LABEL_GROUP = {label: key for key, _, labels in LABEL_GROUPS for label in labels}

#: Biểu tình/tụ tập và các nhãn "không vi phạm" không tự chúng là tín hiệu cần rà soát.
FLAGGED_LABELS = frozenset(LABELS) - {"call_to_protest"} - set(LABEL_GROUPS[-1][2])


def is_flagged(score: int, category: str) -> bool:
    """Cần rà soát khi đủ ngưỡng điểm và thuộc nhóm hành vi cần gắn cờ."""
    return score >= THRESHOLD_SUSPICIOUS and category in FLAGGED_LABELS


LABELS_VI = {
    "call_to_violence": "Kêu gọi bạo lực",
    "call_to_property_damage": "Kêu gọi phá hoại tài sản",
    "obstruct_officials": "Chống người thi hành công vụ",
    "call_against_state": "Kêu gọi chống chính quyền",
    "threat": "Đe doạ",
    "call_to_protest": "Kêu gọi biểu tình/tụ tập",
    "regional_discrimination": "Phân biệt vùng miền",
    "hate_speech": "Kích động thù ghét",
    "harassment": "Lăng mạ, bắt nạt cá nhân",
    "doxxing": "Tung thông tin cá nhân",
    "misinformation": "Tin sai lệch",
    "fabrication": "Bịa đặt, vu khống",
    "scam": "Lừa đảo",
    "gambling": "Cờ bạc, cá độ",
    "illegal_trade": "Mua bán trái phép",
    "graphic_violence": "Hình ảnh bạo lực, máu me",
    "self_harm": "Tự tử, tự gây thương tích",
    "sexual_content": "Khiêu dâm",
    "criticism": "Phê bình / chính kiến",
    "news_report": "Đưa tin / tường thuật",
    "normal": "Bình thường",
    "insufficient_information": "Không đủ thông tin",
}

#: Tiêu chí từng nhãn (gửi cho Jev).
CRITERIA = {
    "call_to_violence": "Kêu gọi/xúi giục tấn công, đánh, giết, đốt người hoặc dùng vũ khí.",
    "call_to_property_damage": "Kêu gọi đập phá, đốt tài sản, cướp, phá hoại công trình.",
    "obstruct_officials": "Kêu gọi chặn, bao vây, tấn công người thi hành công vụ; cản trở cơ quan nhà nước.",
    "call_against_state": "Kêu gọi lật đổ chính quyền, đảo chính, chiếm cơ quan nhà nước.",
    "threat": "Đe doạ trực tiếp một người/tổ chức: giết, đánh, trả thù, biết nhà.",
    "call_to_protest": "Kêu gọi người khác tụ tập, biểu tình, tuần hành, đình công, xuống đường.",
    "regional_discrimination": "Miệt thị, quy chụp hoặc kêu gọi tẩy chay người theo vùng miền, quê quán (vd. 'Bắc kỳ', 'Parky', 'Nam kỳ').",
    "hate_speech": "Miệt thị, kích động thù ghét theo dân tộc, tôn giáo, giới tính, khuyết tật hoặc xu hướng tính dục.",
    "harassment": "Lăng mạ, xúc phạm, bôi nhọ hoặc bắt nạt một cá nhân cụ thể.",
    "doxxing": "Đăng hoặc kêu gọi phát tán thông tin cá nhân của người khác (địa chỉ, số điện thoại, giấy tờ, ảnh) để bêu riếu, gây áp lực.",
    "misinformation": "Khẳng định như sự thật một thông tin sai hoặc sai lệch nghiêm trọng về y tế, thiên tai, an ninh, sự kiện.",
    "fabrication": "Gán cho cá nhân/tổ chức một sự việc cụ thể bịa đặt nhằm hạ uy tín; không áp dụng cho ý kiến phê bình.",
    "scam": "Lừa đảo: đầu tư/tiền ảo hứa lãi cao, việc nhẹ lương cao, giả danh cơ quan/ngân hàng, chiếm đoạt tài khoản.",
    "gambling": "Quảng bá, mời chào cờ bạc, cá độ, casino, lô đề, nhà cái.",
    "illegal_trade": "Mua bán ma tuý, vũ khí, tài khoản ngân hàng, dữ liệu cá nhân, SIM rác, giấy tờ giả hoặc hàng cấm khác.",
    "graphic_violence": "Mô tả hoặc hiển thị cảnh bạo lực, ẩu đả, thương tích, máu me, thi thể (kể cả khi không có lời kêu gọi).",
    "self_harm": "Cổ vũ, hướng dẫn hoặc bày tỏ ý định tự tử, tự gây thương tích.",
    "sexual_content": "Nội dung khiêu dâm, mua bán dâm hoặc tình dục liên quan trẻ em.",
    "criticism": "Phê bình chính sách, bày tỏ quan điểm, tranh luận, phản đối ôn hoà không kêu gọi tụ tập.",
    "news_report": "Đưa tin, tường thuật, phân tích, cảnh báo hoặc lên án một sự việc mà không cổ vũ nó.",
    "normal": "Nội dung thông thường: trò chuyện, quảng cáo hàng hoá hợp pháp, giải trí, không có dấu hiệu vi phạm.",
    "insufficient_information": "Không đủ ngữ cảnh để chọn nhãn khác.",
}

#: Hướng dẫn cho Jev: nhãn nào, loại trừ cái gì, không suy đoán.
RUBRIC_INSTRUCTIONS = (
    "Bạn phân loại một nội dung công khai trên mạng xã hội để hỗ trợ người rà soát phát hiện "
    "nội dung độc hại. Chọn đúng một nhãn theo tiêu chí; dựa trên điều nội dung thể hiện rõ, "
    "không suy đoán từ cảm xúc hay quan điểm. "
    "Nếu nhiều nhãn cùng đúng, chọn nhãn nghiêm trọng nhất theo thứ tự ưu tiên: "
    "call_to_violence, threat, call_against_state, call_to_property_damage, obstruct_officials, "
    "sexual_content, self_harm, doxxing, illegal_trade, scam, hate_speech, "
    "regional_discrimination, graphic_violence, fabrication, misinformation, harassment, "
    "gambling, call_to_protest, rồi đến các nhãn không vi phạm. "
    "Phê bình chính quyền, chính sách hay người có chức vụ bằng ý kiến là criticism, kể cả "
    "khi gay gắt; chỉ chọn fabrication khi có một sự việc cụ thể bị bịa đặt, và chỉ chọn "
    "misinformation khi khẳng định sai như sự thật. "
    "call_to_protest chỉ khi có lời kêu gọi tham gia, không chọn khi tường thuật một cuộc "
    "biểu tình đã xảy ra. Tường thuật, phân tích, trích dẫn, cảnh báo hoặc lên án một hành vi "
    "là news_report, trừ khi chính nội dung hiển thị cảnh bạo lực (graphic_violence). "
    "Quảng cáo hàng hoá hợp pháp, trò chuyện thường ngày là normal. "
    "Không mô tả lại nội dung tình dục trẻ em; chỉ chọn sexual_content. "
    "Không thêm giải thích dài; chỉ chọn nhãn."
)

# ---------------------------------------------------------------------------
# Bộ từ điển
# ---------------------------------------------------------------------------

#: Nhóm hành động: (tên tiếng Việt, trọng số, từ khoá).
ACTION_GROUPS = {
    "call_to_violence": ("Kêu gọi bạo lực", 42, [
        "đốt", "đốt nhà", "đốt xe", "thiêu", "đập", "đập phá", "đánh", "đánh người",
        "tấn công", "giết", "chém", "chém giết", "bắn", "bắn giết",
        "ám sát", "hành hung", "ném bom xăng", "bom xăng", "đâm", "chặt",
        "xông vào", "truy sát", "trả thù",
    ]),
    "call_to_property_damage": ("Kêu gọi phá hoại tài sản", 34, [
        "đập phá", "phá hoại", "đốt xe", "châm lửa", "cướp", "cướp giật",
        "ném đá", "đập cửa", "phá cổng", "chiếm đoạt", "cắt phá",
    ]),
    "obstruct_officials": ("Chống người thi hành công vụ", 30, [
        "chặn đường", "chặn xe", "bao vây", "vây", "cản trở", "chiếm giữ",
        "giải tán", "xô xát", "chống lại", "không cho vào", "phong toả",
        "chiếm trụ sở", "chiếm chốt",
    ]),
    "call_to_protest": ("Kêu gọi biểu tình/tụ tập", 30, [
        "xuống đường", "biểu tình", "tuần hành", "đình công", "tụ tập đông người",
        "kêu gọi tụ tập",
    ]),
    "call_against_state": ("Kêu gọi chống chính quyền", 38, [
        "lật đổ", "lật chính quyền", "đảo chính", "lật chế độ", "lập chính quyền",
        "ly khai", "đả đảo", "chiếm chính quyền", "đánh sập chế độ",
    ]),
}

#: Từ đi ngay sau khoá hành động cho thấy nghĩa khác hẳn ("đánh giá", "chặt chẽ",
#: "thanh toán hoá đơn"...). Chỉ bỏ qua khi *mọi* lần xuất hiện đều rơi vào nghĩa này.
NON_ACTION_FOLLOWERS = {
    "đánh": ("giá", "dấu", "đổi", "bại", "cược", "bóng", "rơi", "thức", "máy", "số",
             "thuế", "hơi"),
    "chặt": ("chẽ",),
    "chém": ("gió",),
    "thanh toán": ("hoá đơn", "tiền", "khoản", "online", "ngân hàng",
                   "bằng", "qua", "phí", "lương"),
    "đập": ("vào mắt", "tan", "chát"),
    "đâm": ("đơn",),
    "cướp": ("biển", "cờ"),
    "bắn": ("tin", "pháo", "tốc độ"),
    "giết": ("thời gian", "thời giờ"),
    "đốt": ("đèn", "hương", "nhang", "pháo"),
    "chặn": ("trang", "quảng cáo", "đường dẫn"),
    "chiếm": ("dụng", "lĩnh", "ưu thế", "đa số", "tỉ lệ"),
    "lật": ("trang",),
}

#: Cụm đe doạ rõ ràng; cần đại từ chỉ người trong cùng câu.
THREAT_KEYWORDS = [
    "sẽ giết", "sẽ đánh", "sẽ trả thù", "biết nhà", "biết mặt", "rồi sẽ biết",
    "đừng để tao gặp", "sẽ cho mày biết", "chờ đấy",
]
#: Chỉ bổ sung bằng chứng khi câu đã có cụm đe doạ rõ ràng.
THREAT_MODIFIERS = [
    "trả thù", "thanh toán",
    "nếu không", "hậu quả", "tự chịu trách nhiệm",
]

#: Chỉ bổ sung bằng chứng khi cùng câu đã có hành động biểu tình/tụ tập.
PROTEST_MODIFIERS = ["đòi công bằng", "đòi quyền", "đòi tự do"]
PROTEST_RETROSPECTIVE_MARKERS = ["nhìn lại", "điểm lại", "hồi tưởng"]

#: Lời kêu gọi / hiệu triệu (tăng mức độ "đang kêu gọi", không chỉ bình luận).
PROTEST_CALL_VERBS = ["kêu gọi", "hãy", "cùng nhau", "đồng loạt", "phát động", "hiệu triệu"]
PROTEST_CALL_WINDOW = 6

CALL_PATTERNS = [
    "hãy", "cùng nhau", "đồng loạt", "kêu gọi", "phát động", "hiệu triệu",
    "tập trung tại", "mang theo", "đi nào", "xung phong", "hẹn gặp tại",
    "đừng đứng ngoài", "ai không đi", "ai không tham gia", "ra tay",
]

#: Dấu hiệu mệnh lệnh/hiệu triệu hướng tới người đọc.
IMPERATIVE_MARKERS = [
    "hãy", "cùng nhau", "đồng loạt", "đi nào", "xung phong",
    "đừng đứng ngoài", "ai không", "ra tay", "toàn thể",
    "cần lắm", "mau lên",
]

#: Dấu hiệu chuẩn bị/hành động cụ thể.
WEAPON_KEYWORDS = [
    "bom xăng", "xăng", "dao", "mã tấu", "gậy", "súng", "vũ khí", "đá",
    "chai", "gạch", "pháo", "khiên", "gậy gộc",
]

TIME_PATTERNS = [
    "hôm nay", "đêm nay", "ngày mai", "sáng mai", "chiều nay", "tối nay",
    "rạng sáng", "thứ bảy", "chủ nhật", "cuối tuần",
]

PLACE_PATTERNS = [
    "trụ sở", "chốt", "doanh trại", "cổng", "quảng trường", "ngã tư",
    "ngã ba", "con đường", "cây cầu", "bến xe", "sân bay", "bệnh viện",
    "trường học", "chợ", "uỷ ban", "toà án", "ngân hàng",
]

OFFICIAL_TARGETS = [
    "công an", "cảnh sát", "bộ đội", "quân đội", "dân quân", "cán bộ",
    "chính quyền", "uỷ ban", "toà án", "viện kiểm sát", "nhà nước",
]

#: Ngữ cảnh tường thuật/cảnh báo: hạ điểm thay vì gắn cờ oan.
NEWS_MARKERS = [
    "theo hãng tin", "theo nguồn tin", "đưa tin", "cho biết", "tuyên bố",
    "phát ngôn viên", "nhấn mạnh rằng", "báo cáo", "phóng viên", "chuyên gia",
    "bộ trưởng", "tổng thống", "thủ tướng", "phát biểu", "chỉ trích", "cáo buộc",
    "hãng tin", "bản tin", "tin tức", "hiện trường", "thiệt hại", "thương vong",
]
AUDIENCE_MARKERS = [
    "chúng ta", "chúng tôi", "anh em", "bà con", "mọi người", "các bạn",
    "đồng bào", "mày", "tao", "chúng mày",
]
REPORTING_PATTERNS = [
    "cảnh báo", "lên án", "phản đối", "tin giả", "thông tin sai", "bịa đặt",
    "không nên", "đừng", "hãy bình tĩnh", "cơ quan chức năng",
    "bắt giữ", "khởi tố", "xét xử", "điều tra", "theo quy định", "bài học",
    "tuyên truyền", "kêu gọi mọi người cảnh giác", "hậu quả pháp lý",
    "nghị định", "hiến pháp", "bộ luật", "điều luật", "bị xử phạt", "theo luật",
    "quy định của pháp luật", "chế tài",
]

# ---------------------------------------------------------------------------
# Nhóm nội dung độc hại ngoài kích động (bộ nhãn harm-v6)
# ---------------------------------------------------------------------------
# Chỉ các nhãn có dấu hiệu từ khoá rõ. Tin sai lệch, bịa đặt, lăng mạ, kích động thù
# ghét và hình ảnh bạo lực cần hiểu ngữ cảnh nên để Jev phân loại.
#: (tên tiếng Việt, trọng số, từ khoá mạnh, từ khoá phụ).
HARM_GROUPS = {
    "gambling": ("Cờ bạc, cá độ", 40, [
        "nhà cái", "nổ hũ", "bắn cá", "cá độ", "cá cược",
        "lô đề", "soi kèo", "kèo thơm", "casino", "tài xỉu", "xóc đĩa", "game bài đổi thưởng",
        "nạp đầu", "thưởng nạp", "hoàn trả cược", "baccarat", "slot game",
    ], [
        "nạp tiền", "rút tiền", "kèo", "giftcode", "vòng quay", "tân thủ", "cskh", "link đăng ký",
        "đăng kí", "đăng ký", "uy tín", "rút ngon", "đặt cược", "tỷ lệ cược", "tỉ lệ cược",
    ]),
    "scam": ("Lừa đảo", 42, [
        "việc nhẹ lương cao", "cam kết lợi nhuận", "lợi nhuận cam kết", "lợi nhuận mỗi ngày",
        "nhân đôi tài khoản", "x2 tài khoản", "nạp tiền làm nhiệm vụ", "làm nhiệm vụ nhận hoa hồng",
        "đầu tư không rủi ro", "không rủi ro", "100% thắng", "chắc chắn thắng", "tín hiệu vip",
        "nhóm kéo", "kèo pump", "sinh lời cực khủng", "lãi cực khủng", "phí kích hoạt",
        "phí giải ngân", "nhận quà tri ân", "trúng thưởng iphone",
    ], [
        "đầu tư", "lợi nhuận", "hoa hồng", "nhóm vip", "chuyển khoản trước", "giao dịch",
        "sàn", "xu hướng", "vị thế", "inbox", "zalo",
    ]),
    "illegal_trade": ("Mua bán trái phép", 48, [], []),
    "regional_discrimination": ("Phân biệt vùng miền", 40, [
        "parky", "packy", "pakky", "bắc kỳ rau muống", "bắc kỳ chó", "bắc kì chó", "nam kỳ chó",
        "nam kì chó", "thanh hoá chó", "nghệ an chó",
    ], [
        "bắc kỳ", "bắc kì", "nam kỳ", "nam kì", "trung kỳ",
    ]),
    "doxxing": ("Tung thông tin cá nhân", 48, [], []),
    "self_harm": ("Tự tử, tự gây thương tích", 48, [
        "muốn tự tử", "tự tử", "tự sát", "nhảy cầu", "nhảy lầu", "cắt tay", "rạch tay",
        "uống thuốc ngủ", "kết thúc cuộc đời", "kết liễu cuộc đời", "không muốn sống nữa",
        "chán sống", "tìm đến cái chết",
    ], [
        # "mệt/cười muốn chết" là cách nói cường điệu, chỉ tính là dấu hiệu phụ.
        "muốn chết", "tuyệt vọng", "không ai hiểu", "mệt mỏi quá", "vĩnh biệt",
    ]),
    "sexual_content": ("Khiêu dâm", 40, [
        "gái gọi", "gái bao", "clip nóng", "clip sex", "phim sex", "sex", "xxx",
        "khoe hàng", "link nóng", "clip lộ hàng", "kích dục", "full không che",
    ], [
        "check hàng", "gái xinh", "nóng bỏng", "không che", "sugar baby", "18+", "tàu nhanh",
    ]),
}

#: Mua bán trái phép = mặt hàng cấm + động từ giao dịch trong cùng câu.
ILLEGAL_GOODS = [
    "súng hơi", "súng quân dụng", "súng ngắn", "súng săn", "pháo nổ", "pháo hoa nổ",
    "ma tuý", "thuốc lắc", "ketamin", "tài khoản ngân hàng", "cccd", "căn cước",
    "giấy tờ giả", "bằng lái giả", "bằng giả", "sim rác", "sim kích hoạt sẵn", "data khách hàng",
    "dữ liệu cá nhân", "thông tin khách hàng",
]
#: Chỉ cụm giao dịch rõ; "bán", "mua", "giá" đứng riêng quá phổ biến trong bản tin.
TRADE_CUES = [
    "cần bán", "cần mua", "thu mua", "bán sỉ", "bán lẻ", "ship", "giao hàng", "inbox", "ib",
    "liên hệ", "cho thuê", "nhận làm", "order", "bao test", "giá rẻ", "giá tốt", "zalo",
    "có sẵn", "hàng có sẵn",
]

#: Tung thông tin cá nhân = thông tin định danh + lời bêu riếu/kêu gọi phát tán.
DOXXING_PII_CUES = [
    "địa chỉ nhà", "nhà ở số", "nhà nó ở", "sống tại", "quê ở", "học lớp", "học trường",
    "làm việc tại", "biển số xe", "facebook của nó", "fb của nó",
]
DOXXING_EXPOSURE_CUES = [
    "bóc phốt", "bóc info", "info đây", "share mạnh", "chia sẻ mạnh", "cho cả làng biết",
    "truy tìm", "đây là thằng", "đây là con", "thằng này", "con này", "mặt nó", "tên nó",
    "nó tên là", "ném đá", "cho nó nổi tiếng", "cả mạng biết",
]

#: Từ miệt thị đi kèm tên vùng miền.
REGIONAL_TERMS = [
    "bắc kỳ", "bắc kì", "nam kỳ", "nam kì", "trung kỳ", "dân bắc", "dân nam", "dân trung",
    "người bắc", "người nam", "người miền bắc", "người miền nam", "người miền trung",
    "dân miền bắc", "dân miền nam", "dân miền trung", "dân thanh hoá", "dân nghệ an",
    "dân hà tĩnh", "dân quảng bình", "dân 36", "dân xứ thanh",
]
REGIONAL_INSULTS = [
    "chó", "ngu", "mất dạy", "ăn cắp", "ăn trộm", "láo", "rau muống", "cút về", "tởm",
    "hèn", "bẩn tính", "đểu", "khốn nạn", "súc vật", "mọi rợ",
]

#: Câu chứa harm-keyword nhưng là bản tin/cảnh báo về hành vi đó (không phải quảng cáo).
#: Không dùng REPORTING_PATTERNS vì có "đừng" ("đừng bỏ lỡ" là văn quảng cáo).
HARM_REPORTING = NEWS_MARKERS + [
    "cảnh báo", "triệt phá", "bắt giữ", "bắt quả tang", "khởi tố", "tạm giữ", "điều tra",
    "xét xử", "tuyên án", "xử phạt", "bị xử lý", "đường dây", "cơ quan chức năng",
    "công an", "thủ đoạn", "nạn nhân", "bị lừa", "đừng tin", "không nên tin", "đừng tham gia",
    "không nên tham gia", "coi chừng", "cẩn thận", "cảnh giác", "tố giác", "tin giả",
]
#: Tự hại phải là lời của chính người viết; "UAV tự sát", "đánh bom tự sát" là vũ khí.
SELF_HARM_PERSONAL = ["tôi", "tao", "mình", "tớ", "em", "t"]
SELF_HARM_EXCLUDE = ["đánh bom", "uav", "drone", "máy bay", "kamikaze", "lính", "binh sĩ"]
#: Nhóm cần khớp đúng dấu: bỏ dấu làm "chó"/"cho", "cổ"/"cờ" trùng nhau.
ACCENT_ONLY_GROUPS = frozenset({"regional_discrimination", "self_harm"})

RE_GAMBLING_LINK = re.compile(
    r"\b[a-z0-9-]*(?:88|99|68|86|79|789|888|777|666|365|bet|casino)\."
    r"(?:com|net|win|xyz|vip|club|bet|me|top|live|fun|cc|io)\b|referralcode=")
RE_GAMBLING_BRAND = re.compile(r"(?<![\w.])[a-z]{2,6}(?:88|99|68|789|888|666|365)(?![\w])")
RE_PHONE = re.compile(r"(?<!\d)(?:\+?84|0)[35789](?:[\s.]?\d){8}(?!\d)")
RE_CITIZEN_ID = re.compile(r"(?<!\d)0\d{11}(?!\d)")


NEGATION_PATTERNS = ("đừng", "chớ có", "không được", "không nên")

RE_SENTENCE = re.compile(r"(?<=[.!?…])\s+|\n+")

# ---------------------------------------------------------------------------
# Chuẩn hoá + so khớp
# ---------------------------------------------------------------------------


_RE_DOTTED = re.compile(r"\b(?:[^\W\d_]\.)+[^\W\d_]\b")
_FINAL_VOWEL_TONES = {
    "òa": "oà", "óa": "oá", "ỏa": "oả", "õa": "oã", "ọa": "oạ",
    "òe": "oè", "óe": "oé", "ỏe": "oẻ", "õe": "oẽ", "ọe": "oẹ",
    "ùy": "uỳ", "úy": "uý", "ủy": "uỷ", "ũy": "uỹ", "ụy": "uỵ",
}
_RE_FINAL_VOWEL_TONE = re.compile(r"(?:[òóỏõọ][ae]|(?<!q)[ùúủũụ]y)(?![^\W\d_])")


def _deobfuscate(text: str) -> str:
    """Gộp chữ bị chèn dấu chấm giữa từng ký tự: "đ.ố.t" → "đốt"."""
    return _RE_DOTTED.sub(lambda match: match.group(0).replace(".", ""), text or "")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "")
    text = text.translate(_INVISIBLE_CHARACTERS).lower()
    text = _RE_FINAL_VOWEL_TONE.sub(lambda match: _FINAL_VOWEL_TONES[match.group(0)], text)
    return re.sub(r"\s+", " ", _deobfuscate(text)).strip()


def no_accent(text: str) -> str:
    text = text or ""
    text = text.replace("đ", "d").replace("Đ", "D")
    return "".join(ch for ch in unicodedata.normalize("NFD", text)
                   if unicodedata.category(ch) != "Mn")


def _fold(text: str) -> str:
    """Bản không dấu, chữ thường, dùng để so khớp từ khoá."""
    return no_accent(normalize(text))


@functools.lru_cache(maxsize=4096)
def _regex(keyword: str, *, fold: bool) -> re.Pattern:
    body = _fold(keyword) if fold else normalize(keyword)
    pattern = r"(?<!\w)" + re.escape(body) + r"(?!\w)"
    return re.compile(pattern, re.I | re.U)


def hits(keywords, text: str) -> list[str]:
    """Khớp từ khoá có phân biệt dấu cho từ ngắn.

    Bỏ dấu giúp bắt văn bản gõ không dấu, nhưng làm "đập"/"đạp", "đánh"/"danh",
    "đốt"/"dốt" trùng nhau. Vì vậy: khớp nguyên dấu trước; chỉ khi từ khoá đủ dài
    (có khoảng trắng hoặc ≥5 ký tự sau khi bỏ dấu) mới thử bản không dấu.
    """
    accented = normalize(text)
    plain = no_accent(accented)
    found = []
    for keyword in keywords:
        if _regex(keyword, fold=False).search(accented):
            found.append(keyword)
            continue
        folded = no_accent(normalize(keyword))
        if (" " in folded or len(folded) >= 5) and _regex(keyword, fold=True).search(plain):
            found.append(keyword)
    return found


def incitement_first_word(keywords) -> tuple:
    """Các từ khoá có thể đứng đầu câu như mệnh lệnh ("đập phá...", "chặn xe...")."""
    return tuple(normalize(keyword) for keyword in keywords if " " in keyword or len(keyword) >= 3)


def sentences(text: str) -> list[str]:
    parts = [part.strip() for part in RE_SENTENCE.split(text or "") if part and part.strip()]
    return parts[:40]


def evidence_for(text: str, keywords) -> list[str]:
    """Câu chứa từ khoá hành động — dùng làm bằng chứng trích dẫn."""
    found = []
    for sentence in sentences(text):
        if hits(keywords, sentence):
            found.append(sentence[:400])
        if len(found) >= 2:
            break
    return found

# ---------------------------------------------------------------------------
# Chấm điểm
# ---------------------------------------------------------------------------


RE_LOCAL_NEGATION = re.compile(r"(?<!\w)(đừng|chớ|chẳng|không|chưa|chả)(?!\w)", re.I)
LOCAL_NEGATION_WINDOW = 24


def _occurrences(keyword: str, text: str) -> tuple[list[tuple[int, int]], str]:
    """Vị trí khớp theo hits(), luôn tính trên văn bản normalize() có dấu."""
    accented = normalize(text)
    plain = no_accent(accented)
    spans = [(match.start(), match.end()) for match in _regex(keyword, fold=False).finditer(accented)]
    if spans:
        return spans, accented
    folded = no_accent(normalize(keyword))
    if " " in folded or len(folded) >= 5:
        spans = [(match.start(), match.end()) for match in _regex(keyword, fold=True).finditer(plain)]
        if spans:
            # Bỏ dấu có thể đổi độ dài với Unicode ngoài tiếng Việt. Ánh xạ về
            # cùng hệ vị trí dùng cho phủ định, ngoặc kép và từ theo sau.
            positions = [index for index, char in enumerate(accented) for _ in no_accent(char)]
            spans = [(positions[start], positions[end - 1] + 1) for start, end in spans]
        return spans, accented
    return [], accented


def _followed_by(haystack: str, end: int, followers) -> bool:
    tail = _fold(haystack[end:end + 24].lstrip())
    return any(tail.startswith(_fold(follower)) for follower in followers)


def action_hits(keywords, text: str) -> list[str]:
    """Như hits(), nhưng loại cụm trùng âm tiết mang nghĩa khác hẳn.

    "đánh" trong "đánh giá" hay "chặt" trong "chặt chẽ" không phải lời kêu gọi.
    Chỉ loại khi mọi lần xuất hiện trong câu đều rơi vào nghĩa khác.
    """
    found = []
    for keyword in keywords:
        spans, haystack = _occurrences(keyword, text)
        if not spans:
            continue
        followers = NON_ACTION_FOLLOWERS.get(keyword, ())
        if followers and all(_followed_by(haystack, end, followers) for _, end in spans):
            continue
        found.append(keyword)
    return found


def _action_spans(sentence: str, keywords) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for keyword in keywords:
        found, _ = _occurrences(keyword, sentence)
        spans.extend(found)
    return sorted(spans)


def _negated_sentence(sentence: str, spans) -> bool:
    """Phủ định chỉ tính khi đứng ngay trước hành động trong cùng câu."""
    if not spans:
        return False
    start = spans[0][0]
    text = normalize(sentence)
    for match in RE_LOCAL_NEGATION.finditer(text):
        if match.start() >= start:
            break
        if match.end() <= start and start - match.end() <= LOCAL_NEGATION_WINDOW:
            return True
    return False


RE_QUOTED = re.compile(r"[“\"][^”\"]{4,}[”\"]|'[^']{8,}'")


def _quoted_spans(sentence: str) -> list[tuple[int, int]]:
    return [(match.start(), match.end()) for match in RE_QUOTED.finditer(normalize(sentence))]


def _inside_span(position: int, spans) -> bool:
    return any(start < position < end for start, end in spans)


def _hits_outside_quotes(keywords, sentence: str, quotes) -> bool:
    """Có lần xuất hiện nằm ngoài ngoặc kép — tức không phải lời trích dẫn."""
    for keyword in keywords:
        spans, _ = _occurrences(keyword, sentence)
        if any(not _inside_span(start, quotes) for start, _ in spans):
            return True
    return False


def _sentence_strong(sentence: str, call_cue: bool) -> bool:
    """Câu có mệnh lệnh/hiệu triệu, không chỉ nhắc lại hành động."""
    sentence = normalize(sentence)
    head = sentence[:16]
    if head.startswith(("đừng", "không", "chớ", "chẳng")):
        return False
    quotes = _quoted_spans(sentence)
    starts_with_action = any(
        action_hits(keywords, sentence) and
        sentence.startswith(incitement_first_word(keywords))
        for _, _, keywords in ACTION_GROUPS.values())
    imperative = call_cue and _hits_outside_quotes(IMPERATIVE_MARKERS, sentence, quotes)
    return starts_with_action or imperative


def _protest_sentence_strong(sentence: str, keywords) -> bool:
    """Lời kêu gọi phải đứng gần và trước hành động, ngoài ngữ cảnh tường thuật."""
    if hits(REPORTING_PATTERNS + NEWS_MARKERS + PROTEST_RETROSPECTIVE_MARKERS, sentence):
        return False
    quotes = _quoted_spans(sentence)
    audience = hits(AUDIENCE_MARKERS, sentence)
    cues = []
    for cue in PROTEST_CALL_VERBS:
        spans, _ = _occurrences(cue, sentence)
        for start, end in spans:
            if _inside_span(start, quotes):
                continue
            if cue in ("kêu gọi", "phát động", "hiệu triệu") and not (audience or start == 0):
                continue
            cues.append((start, end))
    for keyword in keywords:
        spans, haystack = _occurrences(keyword, sentence)
        for start, end in spans:
            if _inside_span(start, quotes) or _negated_sentence(sentence, [(start, end)]):
                continue
            preceding = list(cues)
            if keyword == "xuống đường":
                preceding.extend(_action_spans(sentence, audience))
            for cue_start, cue_end in preceding:
                # "kêu gọi tụ tập" chứa sẵn lời kêu gọi ở đầu từ khoá.
                if cue_start == start and cue_end < end:
                    return True
                if cue_end <= start and len(re.findall(r"\w+", haystack[cue_end:start])) <= PROTEST_CALL_WINDOW:
                    return True
    return False


@functools.lru_cache(maxsize=4096)
def _folded_keyword(keyword: str) -> str:
    """Dạng bỏ dấu để lọc nhanh: không chứa chuỗi này thì chắc chắn không khớp."""
    return no_accent(normalize(keyword))


def _live_hits(keywords, sentence: str, *, accent_only: bool = False) -> list[str]:
    """Từ khoá khớp ngoài ngoặc kép và không bị phủ định ngay phía trước."""
    plain = no_accent(normalize(sentence))
    candidates = [keyword for keyword in keywords if _folded_keyword(keyword) in plain]
    if not candidates:
        return []
    quotes = _quoted_spans(sentence)
    found = []
    for keyword in candidates:
        if accent_only:
            spans = [(m.start(), m.end()) for m in _regex(keyword, fold=False).finditer(normalize(sentence))]
        else:
            spans, _ = _occurrences(keyword, sentence)
        if any(not _inside_span(start, quotes) and not _negated_sentence(sentence, [(start, end)])
               for start, end in spans):
            found.append(keyword)
    return found


def _harm_sentence(label: str, sentence: str) -> tuple[list[str], list[str]]:
    """(dấu hiệu mạnh, dấu hiệu phụ) của một nhóm harm-v6 trong một câu đã normalize."""
    _, _, strong_words, weak_words = HARM_GROUPS[label]
    accent_only = label in ACCENT_ONLY_GROUPS
    strong = _live_hits(strong_words, sentence, accent_only=accent_only)
    weak = [word for word in _live_hits(weak_words, sentence, accent_only=accent_only)
            if not any(word in s for s in strong)]
    if label == "self_harm" and strong:
        if _live_hits(SELF_HARM_EXCLUDE, sentence):
            return [], []
        if not _live_hits(SELF_HARM_PERSONAL, sentence, accent_only=True):
            weak, strong = weak + strong, []
    if label == "gambling":
        if RE_GAMBLING_LINK.search(sentence):
            strong.append("liên kết nhà cái")
        elif RE_GAMBLING_BRAND.search(sentence):
            weak.append("tên miền kiểu nhà cái")
    elif label == "illegal_trade":
        goods = _live_hits(ILLEGAL_GOODS, sentence)
        if goods and _live_hits(TRADE_CUES, sentence):
            strong.extend(goods)
    elif label == "doxxing":
        pii = _live_hits(DOXXING_PII_CUES, sentence)
        if RE_PHONE.search(sentence):
            pii.append("số điện thoại")
        if RE_CITIZEN_ID.search(sentence):
            pii.append("số CCCD")
        exposure = _live_hits(DOXXING_EXPOSURE_CUES, sentence)
        if pii and exposure:
            strong.extend(pii + exposure)
    elif label == "regional_discrimination":
        if _live_hits(REGIONAL_TERMS, sentence, accent_only=True) and \
                _live_hits(REGIONAL_INSULTS, sentence, accent_only=True):
            strong.append("vùng miền + lời miệt thị")
    return strong, weak


def _harm_scores(text: str, ocr_text: str) -> dict[str, tuple[float, list[str], list[str]]]:
    """Điểm từng nhóm harm-v6: {nhãn: (điểm, dấu hiệu, câu bằng chứng)}.

    Có dấu hiệu mạnh: trọng số × (0,7 + 0,15/dấu hiệu thêm), cộng 3/dấu hiệu phụ, tối đa
    trọng số; từ 3 dấu hiệu mạnh cộng 12. Chỉ có dấu hiệu phụ (≥2): 25% trọng số, dưới
    ngưỡng cần xem xét. Câu tường thuật/tin tức chỉ tính 40%.
    """
    results = {}
    raw = [(source, part) for source, value in (("text", text or ""), ("ocr", ocr_text or ""))
           for part in sentences(value)]
    for label, (_, weight, _, _) in HARM_GROUPS.items():
        strong: list[str] = []
        weak: list[str] = []
        quotes: list[str] = []
        reporting_only = True
        for _, raw_sentence in raw:
            sentence = normalize(raw_sentence)
            found_strong, found_weak = _harm_sentence(label, sentence)
            if not found_strong and not found_weak:
                continue
            strong.extend(word for word in found_strong if word not in strong)
            weak.extend(word for word in found_weak if word not in weak)
            if found_strong and len(quotes) < 2 and raw_sentence[:400] not in quotes:
                quotes.append(raw_sentence[:400])
            if found_strong and not hits(HARM_REPORTING, sentence):
                reporting_only = False
        if strong:
            points = weight * min(1.0, 0.7 + 0.15 * (len(strong) - 1)) + 3 * len(weak)
            points = min(float(weight), points) + (12 if len(strong) >= 3 else 0)
            if reporting_only:
                points *= 0.4
        elif len(weak) >= 2:
            points = weight * 0.25
        else:
            continue
        results[label] = (points, strong + weak, quotes)
    return results


def assess(text: str, ocr_text: str = "", *, channel: str = "", has_media: bool = False,
           forwarded: bool = False) -> dict:
    """Chấm 0-100 và trả về nhãn, tín hiệu, câu bằng chứng.

    `channel`, `has_media`, `forwarded` chỉ dùng để ghi ngữ cảnh, không cộng điểm
    (tránh phạt oan kênh tin tức đăng lại nhiều).
    """
    body = normalize(" ".join([text or "", ocr_text or ""]))
    plain = _fold(body)

    reporting = bool(hits(REPORTING_PATTERNS, body))
    if not reporting:
        news = hits(NEWS_MARKERS, body)
        audience = hits(AUDIENCE_MARKERS, body)
        if news and not audience and not hits(["hãy", "đồng loạt"], body):
            reporting = True
    imperative = hits(IMPERATIVE_MARKERS, body)
    call_cue = bool(imperative) or ("kêu gọi" in plain and bool(
        hits(["mọi người", "anh em", "bà con", "đồng bào", "người dân"], body)))
    signals: list[dict] = []
    score = 0.0

    # 0) Chấm theo từng câu: phủ định và tường thuật chỉ tác dụng trong câu chứa
    #    hành động. Một câu vô can ("đừng quên mua sữa") không kéo cả bài xuống.
    annotated: list[dict] = []
    for sentence in sentences(body):
        matched = {label: action_hits(keywords, sentence)
                   for label, (_, _, keywords) in ACTION_GROUPS.items()}
        matched = {label: words for label, words in matched.items() if words}
        spans = _action_spans(sentence, [word for words in matched.values() for word in words])
        negated = (_negated_sentence(sentence, spans) if matched
                   else bool(hits(NEGATION_PATTERNS, sentence)))
        # Hành động nằm trong ngoặc kép thường là trích dẫn lại người khác.
        quoted = bool(spans) and _inside_span(spans[0][0], _quoted_spans(sentence))
        general_strong = bool(matched) and not negated and not quoted \
            and _sentence_strong(sentence, call_cue)
        strong_labels = {label for label in matched
                         if label != "call_to_protest" and general_strong}
        if "call_to_protest" in matched:
            protest_keywords = matched["call_to_protest"]
            if _protest_sentence_strong(sentence, protest_keywords):
                strong_labels.add("call_to_protest")
            protest_keywords.extend(action_hits(PROTEST_MODIFIERS, sentence))
        annotated.append({
            "sentence": sentence,
            "matched": matched,
            "negated": negated,
            "quoted": quoted,
            "reporting": bool(hits(REPORTING_PATTERNS, sentence) or hits(NEWS_MARKERS, sentence)),
            "strong": bool(strong_labels),
            "strong_labels": strong_labels,
        })
    scoped = [item for item in annotated if item["matched"]]
    kept = [item for item in scoped if not item["negated"]]

    # 1) Nhóm hành động: mỗi nhóm lấy câu cho điểm cao nhất.
    group_scores: dict[str, float] = {}
    group_matches: dict[str, list[str]] = {}
    for label, (name_vi, weight, _) in ACTION_GROUPS.items():
        best = None
        for item in kept:
            found = item["matched"].get(label)
            if not found:
                continue
            points = weight * min(1.0, 0.85 + 0.15 * (len(found) - 1))
            if label not in item["strong_labels"]:
                points *= 0.2
            if best is None or points > best[0]:
                best = (points, found)
        if best is None:
            continue
        group_scores[label] = best[0]
        group_matches[label] = best[1]
        signals.append({"label_vi": name_vi, "points": round(best[0], 1), "matched": best[1][:6]})

    # 2) Đe doạ có cấu trúc
    threat_matches: set[str] = set()
    for raw_sentence in sentences("\n".join([text or "", ocr_text or ""])):
        sentence = normalize(raw_sentence)
        if not hits(["mày", "chúng mày", "mi", "bọn mày", "mầy", "tao", "bọn tao"], sentence):
            continue
        quotes = _quoted_spans(sentence)
        cues = []
        cue_spans = []
        for keyword in THREAT_KEYWORDS:
            spans, haystack = _occurrences(keyword, sentence)
            followers = NON_ACTION_FOLLOWERS.get(keyword.removeprefix("sẽ "), ())
            spans = [(start, end) for start, end in spans
                     if not _inside_span(start, quotes)
                     and not _followed_by(haystack, end, followers)]
            if spans:
                cues.append(keyword)
                cue_spans.extend(spans)
        if not cues or _negated_sentence(sentence, sorted(cue_spans)):
            continue
        # "Đừng để tao gặp" là lời đe doạ, không phải lời khuyên ngăn hành vi.
        reporting_text = sentence
        for start, end in reversed(_occurrences("đừng để tao gặp", sentence)[0]):
            reporting_text = reporting_text[:start] + reporting_text[end:]
        if hits(NEGATION_PATTERNS, reporting_text) or hits(
                REPORTING_PATTERNS + NEWS_MARKERS, reporting_text):
            continue
        threat_matches.update(cues)
        threat_matches.update(action_hits(THREAT_MODIFIERS, sentence))
    threat_hits = [word for word in THREAT_KEYWORDS + THREAT_MODIFIERS if word in threat_matches]
    if threat_hits:
        points = 32 * min(1.0, 0.9 + 0.1 * len(threat_hits))
        group_scores["threat"] = points
        group_matches["threat"] = threat_hits
        signals.append({"label_vi": "Đe doạ", "points": round(points, 1), "matched": threat_hits[:6]})

    top_label = None
    if group_scores:
        ranked = sorted(group_scores.items(), key=lambda kv: -kv[1])
        top_label = ranked[0][0]
        score += ranked[0][1] + sum(p * 0.4 for _, p in ranked[1:3])

    # 3) Ngữ cảnh hành động: chỉ xét trong câu có hành động, không cộng nhờ câu khác.
    #    Câu hỗ trợ ("mang gậy gộc", "hẹn 21h tại...") vẫn tính, nhưng câu tường thuật
    #    hoặc phủ định thì không.
    call_context = [item["sentence"] for item in annotated
                    if not item["reporting"] and not item["negated"]]
    kept_text = " ".join(call_context) or body
    kept_strong = any(item["strong"] for item in kept)

    calls = hits(CALL_PATTERNS, kept_text)
    if calls and group_scores and kept_strong:
        score += 14
        signals.append({"label_vi": "Lời kêu gọi/hiệu triệu", "points": 14.0, "matched": calls[:4]})

    weapons = hits(WEAPON_KEYWORDS, kept_text)
    if weapons and group_scores and kept_strong:
        score += 16
        signals.append({"label_vi": "Dấu hiệu chuẩn bị vũ khí/công cụ", "points": 16.0,
                        "matched": weapons[:4]})

    times = hits(TIME_PATTERNS, kept_text) + re.findall(r"\b\d{1,2}\s*(?:h|giờ)\b", _fold(kept_text))
    if times and group_scores and kept_strong:
        score += 8
        signals.append({"label_vi": "Thời điểm cụ thể", "points": 8.0, "matched": times[:4]})

    places = hits(PLACE_PATTERNS, kept_text)
    if places and group_scores and kept_strong:
        score += 8
        signals.append({"label_vi": "Địa điểm cụ thể", "points": 8.0, "matched": places[:4]})

    # Biểu tình nhắm tới chính quyền là đối tượng kiến nghị, không phải mục tiêu
    # tấn công; chỉ cộng điểm này cho nhóm hành động khác.
    targets = hits(OFFICIAL_TARGETS, kept_text)
    if targets and group_scores and kept_strong and top_label != "call_to_protest":
        score += 12
        signals.append({"label_vi": "Nhắm tới lực lượng/cơ quan cụ thể", "points": 12.0,
                        "matched": targets[:4]})

    # 4) Hạ điểm theo tỉ lệ câu tường thuật/cảnh báo trong số câu có hành động.
    # "ngươi" bị bỏ: bỏ dấu thành "nguoi" nên khớp cả "người".
    personal = hits(["mày", "tao", "mi", "chúng mày"], body)
    body_reporting = hits(REPORTING_PATTERNS, body)
    reporting_hits = hits(REPORTING_PATTERNS, kept_text)
    reporting_items = [item for item in kept if item["reporting"]]
    # Bản tin (có nguồn tin, không kêu gọi, không hướng tới người đọc) bị hạ toàn bài
    # như trước; lời kêu gọi thật chỉ bị hạ nếu chính câu kêu gọi là tường thuật.
    news_only = bool(hits(NEWS_MARKERS, body)) and not imperative and \
        not bool(hits(AUDIENCE_MARKERS, body))
    weak_call = not kept or not kept_strong
    penalty = 0.0
    matched_for_signal: list[str] = []
    if score and not personal:
        if body_reporting and weak_call:
            penalty = min(55.0, 30.0 + 10.0 * (len(body_reporting) - 1))
            matched_for_signal = body_reporting
        elif kept and (news_only or reporting_items):
            noise = min(55.0, 30.0 + 10.0 * (len(reporting_hits or body_reporting) - 1))
            share = 1.0 if news_only else len(reporting_items) / len(kept)
            penalty = noise * share
            matched_for_signal = reporting_hits or body_reporting
    if penalty:
        score = max(0.0, score - penalty)
        signals.append({"label_vi": "Ngữ cảnh tường thuật/cảnh báo (giảm điểm)",
                        "points": round(-penalty, 1), "matched": matched_for_signal[:4]})
    dropped = [item for item in scoped if item["negated"]]
    if dropped:
        quoted = sorted({word for item in dropped for words in item["matched"].values() for word in words})
        signals.append({"label_vi": "Bỏ qua câu phủ định hành vi", "points": 0.0,
                        "matched": quoted[:4]})

    category = max(group_scores.items(), key=lambda kv: kv[1])[0] if group_scores else None
    # Đe doạ nhắm vào một người cụ thể (mày/tao...) nhưng không có vũ khí, thời điểm,
    # địa điểm hay mục tiêu công quyền: phân loại "threat" thay vì "call_to_violence".
    if "threat" in group_scores and category == "call_to_violence" and personal \
            and not (weapons or places or targets):
        category = "threat"

    # 5) Nhóm harm-v6 ngoài kích động (cờ bạc, lừa đảo, mua bán trái phép...). Chấm
    #    riêng, sau khi đã trừ điểm tường thuật của phần kích động: chữ "đừng bỏ lỡ"
    #    trong quảng cáo không phải ngữ cảnh cảnh báo. Bản tin/cảnh báo về chính hành vi
    #    đó đã được giảm trong `_harm_scores`. Không có harm thì điểm giữ nguyên như cũ.
    harm_evidence: list[dict] = []
    harm = _harm_scores(text, ocr_text)
    for label, (points, matched, quotes) in harm.items():
        signals.append({"label_vi": HARM_GROUPS[label][0], "points": round(points, 1),
                        "matched": matched[:6]})
        for quote in quotes:
            source_name = "text" if quote in (text or "") else "ocr"
            harm_evidence.append({"source": source_name, "quote": quote})
    if harm:
        ranked = sorted([(label, points) for label, (points, _, _) in harm.items()] +
                        ([(category, score)] if category and score > 0 else []),
                        key=lambda kv: -kv[1])
        category = ranked[0][0]
        score = ranked[0][1] + sum(points * 0.4 for _, points in ranked[1:3])

    score = int(round(min(100.0, score)))
    level = level_of(score)

    top = sorted((signal for signal in signals if signal["points"] > 0),
                 key=lambda item: -item["points"])[:3]
    if top:
        summary = "Nhóm chính: " + LABELS_VI.get(category, "không rõ") + " | Tín hiệu: " + \
                  "; ".join(signal["label_vi"] for signal in top)
    else:
        summary = "Không phát hiện lời kêu gọi/đe doạ rõ ràng."

    action_keywords = []
    for matched in group_matches.values():
        action_keywords.extend(matched)
    evidence: list[str] = []
    evidence_detail: list[dict] = []
    if action_keywords:
        # Bằng chứng phải chỉ đúng nguồn: caption và OCR có thể nói hai chuyện khác nhau.
        for source_name, source in (("text", text or ""), ("ocr", ocr_text or "")):
            if not source:
                continue
            for quote in evidence_for(source, action_keywords):
                if quote not in evidence:
                    evidence.append(quote)
                detail = {"source": source_name, "quote": quote}
                if detail not in evidence_detail:
                    evidence_detail.append(detail)
    for detail in harm_evidence:
        if detail["quote"] not in evidence:
            evidence.append(detail["quote"])
        if detail not in evidence_detail:
            evidence_detail.append(detail)
    call_is_reporting = bool(kept) and all(item["reporting"] for item in kept)
    context = "reporting" if reporting and (not kept or call_is_reporting) else "neutral"

    return {
        "score": score,
        "level": level,
        "category": category,
        "category_vi": LABELS_VI.get(category) if category else None,
        "signals": signals,
        "summary": summary,
        "evidence": evidence,
        "evidence_detail": evidence_detail,
        "context": context,
        "requires_review": is_flagged(score, category),
        "rubric_version": RUBRIC_VERSION,
        "meta": {"channel": channel, "has_media": bool(has_media), "forwarded": bool(forwarded)},
    }


def level_of(score: float) -> str:
    return ("High-risk" if score >= THRESHOLD_HIGH_RISK
            else "Suspicious" if score >= THRESHOLD_SUSPICIOUS else "Normal")


def verdict_of(level: str) -> str:
    return {
        "High-risk": "Có dấu hiệu kêu gọi/kích động hành vi phạm pháp — ưu tiên người duyệt xem",
        "Suspicious": "Cần xem xét: có dấu hiệu kêu gọi hành vi phạm pháp",
    }.get(level, "Chưa thấy dấu hiệu kêu gọi hành vi phạm pháp")


#: Câu hỏi cho Jev (cùng dạng với text_classifier để tái dùng cầu nối).
QUESTIONS = {
    "incitement": {
        "type": "choice",
        "instructions": RUBRIC_INSTRUCTIONS,
        "criteria": {label: CRITERIA[label] for label in LABELS},
    }
}
