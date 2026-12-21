# Kịch bản demo trên dashboard (dữ liệu Telegram thật)

Kịch bản trình diễn trọn quy trình: **tìm nguồn → thu thập & phân loại → lọc tin → phân tích ảnh
→ tìm lan truyền → lập hồ sơ và xuất gói bằng chứng**. Mọi bước làm trên web dashboard
(`python main.py dashboard --open`), dữ liệu lấy trực tiếp từ Telegram bằng phiên đã đăng nhập.

Đã chạy thử đầy đủ ngày 21/12/2026 trên dashboard thật; số liệu thực tế ở cột "Kết quả chạy thử".
Thời lượng trình diễn khoảng 15 phút (thu thập ~2 phút, phân tích ảnh có thị giác ~30 giây).

## Chuẩn bị

- Dashboard đang chạy bản mới nhất (tắt và chạy lại sau khi cập nhật mã).
- Cài đặt → Mô hình & khóa: đã có khóa Jev và cấu hình thị giác (deepseek-flash).
- Cài đặt → Telegram: phiên `tg_session` đã đăng nhập. Tạm dừng các lượt theo dõi dài hạn khi demo để
  không có hai tiến trình cùng dùng phiên.
- Chi phí: Jev tính theo số tin phân loại (lần chạy thử: 49 yêu cầu), thị giác tính theo ảnh (1 ảnh).
  Tìm nguồn, thu thập và OCR không tốn phí mô hình.

## Các bước

| # | Màn hình | Thao tác | Kết quả chạy thử 21/12 |
|---|---|---|---|
| 1 | **Tổng quan** | Giới thiệu số liệu kho: tổng tin, nguồn, số tin có nhãn Jev, biểu đồ phân bố nhãn. | 4.783 tin · 10 nguồn · 1.227 kết quả Jev |
| 2 | **Thu thập dữ liệu → Tìm nguồn theo từ khóa** | Nhập `biểu tình` → *Tìm nguồn* → xác nhận. Bảng chỉ hiện nguồn **mới** (chưa có tin trong kho). | Tìm thấy kênh công khai `@bieutinhchongvacxin` ("BIỂU TÍNH CHỐNG VẮC XIN") |
| 3 | Cùng trang | Bật công tắc chọn nguồn → *Thêm nguồn đã chọn*. Sang tab **Nguồn đã chọn**, thêm thủ công `@gocnhinchinhtri`, đặt *Số tin tối đa mỗi nguồn* = 30 → *Áp dụng cho tất cả*. | 2 nguồn, 30 tin mỗi nguồn |
| 4 | Cùng trang | *Thu thập & phân tích* → *Số phần tối đa mỗi loại* = 6, giữ OCR ảnh, tắt phần video → *Bắt đầu*. Mở **Nhật ký tác vụ** để theo dõi. | 2 tác vụ hoàn tất: lấy 84 bài (24 + 60, có cả group thảo luận), **28 tin mới** (kho lên 4.811), **49 tin được Jev phân loại**, OCR 9 ảnh |
| 5 | **Tin nhắn** | Lọc *Tên nguồn* = BIỂU TÍNH CHỐNG VẮC XIN. Chỉ ra cột nhãn Jev, loại tin (Text/Ảnh), số phần của mỗi tin. | 14 tin "Phê bình / chính kiến", 5 "Không đủ thông tin" |
| 6 | **Tin nhắn**, tab nhãn | Bấm tab *Kêu gọi biểu tình/tụ tập* và *Kêu gọi bạo lực* để xem các tin đáng chú ý đã có trong kho. | 5 tin mỗi nhãn (vd. tin #1234: tin Beirut "Hezbollah kêu gọi mọi người tham gia biểu tình") |
| 7 | **Chi tiết tin #4894** | Mở tin có ảnh chụp bài Facebook "THÔNG BÁO KHẨN… CẦN CÁCH LY NGƯỜI ĐÃ TIÊM". Phần Text đã có nhãn; phần Ảnh chỉ có OCR. Bấm *Đọc OCR ảnh* → tick **Dùng mô hình thị giác** → *Bắt đầu phân tích ảnh*. | Phân tích ảnh #62 "Sẵn sàng", có mô tả thị giác tiếng Anh + tiếng Việt |
| 8 | Cùng chi tiết tin | Bấm biểu tượng *Phân loại riêng phần Ảnh* → xác nhận (tối đa 1 yêu cầu Jev). | Ảnh: **Phê bình 74%** · không đủ thông tin 17% · kêu gọi bạo lực 8% · kêu gọi biểu tình 1% |
| 9 | **Ảnh và OCR → Kết quả đã lưu** | Chọn bản #62: xem ảnh gốc, văn bản OCR, mô tả thị giác, nhãn Jev; nút dịch mô tả. | — |
| 10 | **Chi tiết tin → Tìm nơi khác có tin này** (trang Lan truyền) | Số kết quả 30, bật cả *Bài đăng kênh công khai* → *Tìm*. | 0 bản sao. Phạm vi "nhóm đã tham gia" chạy xong; phạm vi **công khai bị Telegram từ chối (FORBIDDEN)** với tài khoản hiện tại, nên khi demo chỉ nên dùng phạm vi đã tham gia |
| 11 | **Lan truyền → Cụm nội dung** | Thay cho bước 10 nếu cần minh họa: các cụm tin giống nhau giữa các nguồn đã thu thập → *Xem dòng thời gian*. | Cụm "Vụ mất tích của một bé gái trên đường R-280" xuất hiện ở 3 nguồn, lan trong 6 ngày 16 giờ |
| 12 | **Chi tiết tin → Thêm vào hồ sơ** | Chọn *Tạo hồ sơ mới*, nhập tiêu đề và ghi chú mục → *Thêm vào hồ sơ*. Lặp lại với tin #1234, chọn hồ sơ vừa tạo. | Hồ sơ #1 "Demo 21/12 – Tin sai lệch về vắc-xin…", 2 mục |
| 13 | **Hồ sơ → Ghi chú / Thông tin** | Thêm ghi chú tổng kết → *Xuất gói bằng chứng* → *Tải gói bằng chứng* (ZIP kèm SHA256). | Gói xuất thành công, có mã SHA256 |

## Lưu ý khi trình bày

- Nhãn Jev là **tín hiệu cần người duyệt**, không phải kết luận. Lần chạy thử cho thấy kênh tin sai lệch
  về vắc-xin chủ yếu được gắn "Phê bình / chính kiến": nội dung sai lệch nhưng không *kêu gọi* hành động.
  Rubric hiện tại không có nhãn riêng cho "tin sai lệch" hay "cảnh bạo lực".
- Ảnh tải về và gói bằng chứng chứa dữ liệu cá nhân (tên, ảnh đại diện trong ảnh chụp màn hình).
  Không chia sẻ ra ngoài.
- Chỉ đọc kênh/nhóm công khai; kịch bản không tự tham gia nhóm nào.
- Hồ sơ demo có thể xoá sau buổi trình diễn: **Hồ sơ → Xóa** (quản trị viên).
