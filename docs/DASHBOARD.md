# Telegram OSINT System — dashboard cục bộ

Giao diện của project Telegram, không phải sản phẩm chính thức của Telegram. Mở dữ liệu thật trong SQLite; không tạo tin nhắn hay số liệu mẫu để trang trí.

## Mở dashboard

Từ thư mục gốc project:

```bash
python3 main.py dashboard --open
# Hoặc tự mở http://127.0.0.1:8765
```

Mở dữ liệu đã lưu không cần cài Node/React/pip. Theo dõi dài hạn cần Telethon trong Python chạy máy chủ. Nếu Python hiện tại thiếu Telethon, lệnh khởi động tự chọn môi trường API có sẵn trong project khi kiểm tra được thư viện này. Không tự cài gói, không kết nối Telegram khi kiểm tra; nếu không có môi trường phù hợp, dashboard vẫn mở để xem dữ liệu. Chọn DB khác hoặc cổng khác:

```bash
python3 main.py dashboard --db data/jev-demo.sqlite3 --port 8766
```

Server mặc định chỉ lắng nghe `127.0.0.1`. Đây là ứng dụng riêng ở cổng 8765, không thay thế giao diện DeepSeek Harness ở cổng 3080. Dừng server bằng Ctrl+C; các tác vụ con do server tạo cũng được dừng. Đóng tab trình duyệt **không** dừng server.

Trang **Nguồn** có bảng **Kiểm tra lượt xem** so lượt xem với số người theo dõi, lịch sử người theo dõi và các dấu hiệu cần đối chiếu; đây chỉ là đầu mối, chưa phải bằng chứng.
Mở **Cách đọc** trong bảng để xem ngưỡng từng dấu hiệu và tuổi tối thiểu của bài được tính.

## Xu hướng

Tổng quan có mục **Xu hướng** cho cả viewer: hai đường SVG biểu diễn số tin
thu thập và số tin cần xem xét. Mặc định 30 ngày gồm hôm nay (UTC); chọn 7/30/90
ngày và gộp ngày/tuần, bấm **Xem xu hướng**. Tuần bắt đầu thứ Hai, hai đầu cửa
sổ có thể là tuần chưa đủ. Mục **Xem số liệu theo kỳ** chứa bảng tương đương
biểu đồ. Bảng nguồn xếp theo mức tăng tuyệt đối số tin cần xem xét so với kỳ
trước cùng độ dài; không hiển thị nguồn không tăng. Chip từ/cụm từ hiển thị số
tin và mức tăng; chọn để mở tìm kiếm tin nhắn với cụm đó.

Thẻ **Cần xem xét** và biểu đồ dùng cùng định nghĩa với hàng đợi **Duyệt**:
heuristic ≥25 và thuộc nhóm cờ, **HOẶC** nhãn Jev mới nhất thuộc nhóm cờ.
Thẻ tính cả tin đã duyệt; hai số thành phần heuristic/Jev có thể trùng nhau.
Theo quy tắc hàng đợi, nhãn Jev mới nhất vẫn tham gia cờ khi văn bản đã sửa;
biểu đồ phân bố Jev riêng chỉ tính lần thành công khớp văn bản hiện tại.
Tín hiệu máy cần người rà soát, không phải kết luận pháp lý.

`GET /api/trends?days=30&bucket=day` là route viewer chỉ đọc. Tham số:
`days` 1–366 (mặc định 30), `since`/`until` ngày hoặc ISO 8601 (UTC nếu thiếu
múi giờ), `bucket=day|week`, `source` ID nguồn dương, `min_support` 2–10000
(mặc định 3), `limit` 1–50 (mặc định 10). Cửa sổ `[since, until)` tối đa 366 ngày;
`until` mặc định 00:00 UTC ngày mai, thiếu `since` thì lùi `days`.
Tham số lạ/sai trả 400. JSON chứa `totals`, `buckets`, `sources`,
`rising_sources`, `rising_terms`; các thống kê có collected, flagged,
flagged_heuristic/flagged_jev, high_risk, mean_score/max_score, jev_labels,
review_outcomes, reviewed/confirmed_rate, deleted/edited. Không trả nội dung tin.

Trục thời gian dùng thời điểm thu thập, dự phòng thời điểm đăng. Điểm, nhãn,
lượt duyệt là kết quả mới nhất hiện tại trong nhóm tin của kỳ, không tái dựng
lịch sử quyết định; tỷ lệ confirmed / tất cả tin đã duyệt là đại diện precision.
Các ngày không có tin được điền 0. Schema cũ thiếu cột sửa/xóa thì tính 0.
Từ/cụm từ tăng dùng số tin chứa token/bigram (không đếm lặp trong một tin),
chuẩn hóa Unicode/chữ thường, loại URL, mention, số, username đã biết, token
chứa chữ số/gạch dưới và từ chức năng tiếng Việt. Chỉ lấy mức tăng dương đủ
ngưỡng support. Dữ liệu thu thập không đầy đủ có thể làm thay đổi thứ hạng.

## Tài khoản và phân quyền

Tạo admin đầu tiên bằng CLI (nhập mật khẩu hai lần, tối thiểu 10 ký tự):

```bash
python3 main.py users add admin --role admin
python3 main.py users add analyst --role reviewer
python3 main.py users add reader --role viewer
python3 main.py users list
```

Khi có ít nhất một admin không bị vô hiệu hóa, **mọi kết nối, kể cả loopback,
phải đăng nhập bằng tên tài khoản và mật khẩu** qua form POST `/login`.
`--share`/`--share-key` vẫn được chấp nhận để mở địa chỉ LAN, nhưng tài khoản
thay thế khóa chia sẻ và máy chủ thông báo điều này, không in khóa.
Khi chưa có tài khoản, hành vi cũ giữ nguyên: loopback mở, LAN dùng khóa;
`/api/bootstrap` trả `accounts_enabled:false` để giao diện có thể gợi ý tạo admin.
Chế độ tài khoản được kiểm tra từ kho ở mỗi yêu cầu nên thay đổi bằng CLI có
hiệu lực khi dashboard đang chạy. CLI từ chối hạ quyền hoặc vô hiệu hóa admin
hoạt động cuối cùng.

| Vai trò | Quyền |
| --- | --- |
| `viewer` | Xem dữ liệu qua GET và xem media; không thay đổi dữ liệu. |
| `reviewer` | Quyền viewer, POST `/api/review`, tạo/sửa hồ sơ và xuất/tải gói bằng chứng; danh tính lấy từ tài khoản đăng nhập. |
| `admin` | Toàn bộ quyền: tác vụ, cấu hình/khóa, xóa dữ liệu, theo dõi, sao lưu và quản lý tài khoản/audit. |

Mật khẩu lưu bằng scrypt với salt ngẫu nhiên, không lưu mật khẩu gốc.
Cookie `dashboard_session` có HttpOnly, SameSite=Strict, Path=/; DB chỉ lưu
SHA-256 của token phiên. Phiên hết hạn sau **12 giờ không hoạt động** hoặc tối đa
**7 ngày** từ lúc đăng nhập. POST `/logout` xóa phiên; vô hiệu hóa tài khoản hoặc
đặt lại mật khẩu xóa tất cả phiên của tài khoản đó. Đăng nhập giới hạn 10 lần sai
trong 600 giây cho mỗi IP và mỗi tên tài khoản, không phân biệt hoa thường;
thông báo lỗi chung không xác nhận tên có tồn tại. POST thay đổi dữ liệu vẫn cần
`X-Dashboard-Token` lấy từ bootstrap, kể cả `/logout`; kiểm tra Host/Origin vẫn áp dụng.

```bash
python3 main.py users set-role analyst viewer
python3 main.py users disable reader
python3 main.py users enable reader
python3 main.py users reset-password analyst
# Cho script: truyền một dòng mật khẩu qua stdin, không đưa vào argv:
python3 main.py users add robot --role viewer --password-stdin < /path/to/private-password-file
python3 main.py users audit --limit 50 --user analyst --action review
```

Tài khoản, phiên và audit cùng nằm trong `data/dashboard.sqlite3` (0600), dùng
WAL và giao dịch ngắn; CLI không giữ hay thay đổi lease flock của kho job.
Audit chỉ thêm dòng, không bị dọn theo lịch sử job. Nhật ký ghi đăng nhập
thành công/thất bại, đăng xuất, duyệt/xóa tin hoặc nguồn, tác vụ, cấu hình
(tên trường, không có giá trị), theo dõi, xem chi tiết/media, sao lưu và quản lý
tài khoản. Không ghi nội dung tin nhắn, ghi chú duyệt, mật khẩu, khóa hay token phiên.

API cho bước tích hợp giao diện: GET `/api/me` trả `{username, role, accounts_enabled}`;
GET `/api/users` liệt kê tài khoản không có hash mật khẩu. Admin tạo tài khoản bằng
POST `/api/users` với `{username,password,role}` và thay đổi bằng
POST `/api/users/ID/set-role` (`{role}`), `/disable` (`{}`), `/enable` (`{}`),
`/reset-password` (`{password}`). GET `/api/audit?limit=100&offset=0&username=analyst&action=review`
chỉ dành cho admin, trả `{items:[...]}` mới nhất trước; limit từ 1 đến 1000.
Các route chưa có trong bảng quyền mặc định yêu cầu admin.

**Vẫn khuyến nghị SSH tunnel**: dashboard dùng HTTP thuần, nên cả mật khẩu và
cookie không được mã hóa khi truyền qua mạng. Tài khoản không thay thế việc
bảo vệ đường truyền; xem lệnh tunnel dưới đây. Phần UI quản lý tài khoản là công
việc tiếp theo; hiện quản trị đầy đủ bằng CLI/API.

### Chia sẻ trong mạng WiFi/LAN (khi chưa bật tài khoản)

Dashboard dùng **HTTP thuần**, nên khóa chia sẻ và cookie đi qua mạng **không được mã hóa**.
Khuyến nghị dùng SSH tunnel: giữ dashboard nghe trên loopback (chạy `python3 main.py dashboard`,
không bật `--share`, không cần khóa chia sẻ), rồi chạy trên máy truy cập:

```bash
ssh -L 8765:127.0.0.1:8765 user@host
```

Mở `http://127.0.0.1:8765/` trên máy truy cập. Một lựa chọn khác là mạng riêng như
Tailscale/WireGuard. Chỉ dùng chế độ chia sẻ LAN bằng khóa dưới đây trên mạng tin cậy.

```bash
# Khóa truy cập tự sinh, in riêng trên một dòng
python3 main.py dashboard --share

# Hoặc tự đặt khóa (≥8 ký tự)
python3 main.py dashboard --share --share-key "mat-khau-rieng"
```

Server nghe `0.0.0.0` và in địa chỉ `http://<ip-lan>:8765/`. Khóa tự sinh được in riêng một lần; nếu dùng `--share-key`, server chỉ thông báo đang dùng khóa tùy chỉnh, không in lại khóa. Mở từ **chính máy này** (`http://127.0.0.1:8765`) vẫn vào thẳng như bản cục bộ cũ, không cần khóa; máy khác trong LAN mới cần khóa. Trên điện thoại/máy khác **cùng mạng WiFi**, mở `http://<ip-lan>:8765/` rồi nhập khóa một lần vào form đăng nhập. Form gửi khóa bằng POST `/login`; các lần truy cập sau dùng cookie phiên (HttpOnly, `SameSite=Lax`, thời hạn 7 ngày).

Cơ chế bảo vệ: chưa có cookie hợp lệ thì mọi trang/API trả **401** kèm trang đăng nhập. Mỗi IP được thử sai tối đa **10 lần trong 10 phút**; sau đó POST `/login` trả **429** kể cả khi nhập đúng khóa, cho đến khi các lần sai hết hạn. Đăng nhập thành công xóa bộ đếm của IP đó và không tính vào giới hạn. Các POST API vẫn cần token CSRF; Host header phải là IP hợp lệ (chặn DNS-rebinding bằng tên miền). Tài nguyên tĩnh (`/style.css`, `/assets/…`) mở để trang đăng nhập hiển thị được.

Lưu ý: người có khóa dùng được **phiên Telegram của bạn** (thu thập, tra cứu, tải file) và có thể phát sinh chi phí Jev/thị giác; dữ liệu trong SQLite cũng hiển thị được. Chỉ chia sẻ với người tin cậy, dùng `--share-key` riêng và dừng server khi xong.

#### WSL2 (máy này)

WSL2 dùng IP NAT riêng, thiết bị trong LAN không vào thẳng được. Trên **PowerShell (Administrator)** của Windows:

```powershell
$wsl = (wsl hostname -I).Trim().Split(" ")[0]
netsh interface portproxy add v4tov4 listenport=8765 listenaddress=0.0.0.0 connectport=8765 connectaddress=$wsl
New-NetFirewallRule -DisplayName "Telegram OSINT 8765" -Direction Inbound -Protocol TCP -LocalPort 8765 -Action Allow
```

Sau đó mở `http://<IP-LAN-của-Windows>:8765/` và nhập khóa vào form đăng nhập. Gỡ khi không dùng nữa:

```powershell
netsh interface portproxy delete v4tov4 listenport=8765 listenaddress=0.0.0.0
Remove-NetFirewallRule -DisplayName "Telegram OSINT 8765"
```

Cách khác: bật `networkingMode=mirrored` trong `%UserProfile%\.wslconfig` rồi `wsl --shutdown`; khi đó IP LAN của Windows dùng trực tiếp, không cần portproxy.

## Các màn hình

| Mục | Dữ liệu và thao tác |
|---|---|
| Tổng quan | Số tin/nguồn, bảng 8 nguồn có nhiều tin nhất và biểu đồ phân bố nhãn Jev. Chọn nguồn để lọc biểu đồ; **Tất cả nguồn** quay về toàn bộ dữ liệu. Đổi giữa **Biểu đồ cột** (trục ngang là nhãn, trục dọc là số tin) và **Biểu đồ tròn** giữ nguyên phạm vi và số liệu. Mỗi tin chỉ tính nhãn Jev mới nhất còn khớp nội dung; kết quả lỗi/cũ không tính. Tin chưa có nhãn hiện hành được đếm riêng, không xem là an toàn. |
| Tin nhắn | Thêm cột **Loại**: Text, Ảnh, Video. Tin hỗn hợp tách thành các dòng riêng cùng ID tin gốc. Text giữ caption; ảnh chỉ hiện chữ OCR; video chỉ hiện mô tả ngữ nghĩa từ mô hình thị giác. Chưa có bằng chứng hiện trạng thái chờ, không thay bằng caption. Nhãn Jev của mỗi phần giữ riêng; bộ lọc nhãn hiện tại lọc theo text của tin gốc. Bộ lọc **Tên nguồn** là danh sách nguồn đã có tin nhắn, chọn theo ID nguồn nên hai nguồn trùng tên vẫn tách đúng. Phân trang và thống kê vẫn đếm tin gốc, không đếm số phần. Chọn tin bằng ô **Chọn** ở cột đầu hoặc giữ Ctrl (⌘ trên macOS) rồi bấm vào dòng; nút **Chọn toàn bộ tin nhắn** lấy hết tin khớp bộ lọc hiện tại. Khi có tin được chọn, khung thao tác hiện phía trên bảng với **Phân tích ảnh**, **Phân tích video**, **Phân loại**, **Xóa**, **Bỏ chọn**; phân tích, phân loại và xóa chạy cho toàn bộ tin đang chọn, không cắt ở 100 tin. **Phân loại** làm hai việc trong cùng một tác vụ: chấm điểm heuristic tại chỗ (miễn phí, vẫn chạy khi Jev lỗi) rồi xin nhãn Jev; tin đã có nhãn vẫn được chấm lại heuristic. Cột **Thao tác** trên bảng đã bỏ; thao tác từng phần còn trong ngăn chi tiết tin. Cột **Người gửi** lấy tên tác giả đã lưu cho tin; kênh đăng bài dưới tên kênh. Tin thu trước bản lưu người gửi hiện **Không rõ**; thu thập lại nguồn sẽ điền tên cho các tin còn thiếu. Bộ lọc **Loại tin** là danh sách Văn bản/Ảnh/Video; bảng chỉ hiện đúng phần khớp loại đã chọn, còn **Mọi loại** giữ đủ các phần. Ngăn chi tiết có mục **Phân tích heuristic** hiện điểm, mức, nhóm, từng tín hiệu kèm điểm và từ khóa khớp, cùng cách tính; không đổ JSON thô. |
| Nguồn thu thập | Chỉ hiện nguồn đã có dữ liệu thu thập: tin nhắn hoặc bản tổng kết thu thập. Kết quả tìm kiếm, hồ sơ tra cứu và nhóm liên quan chưa thu thập không tự vào đây. Nguồn mới chọn vẫn là bản nháp trong tab **Nguồn đã chọn**; chỉ sau khi thu thập và lưu dữ liệu mới vào danh sách. |
| Thu thập dữ liệu | Ba tab: **Tìm nguồn theo từ khóa**, **Nguồn đã chọn**, **Thu thập và theo dõi dài hạn**. Mỗi lần chỉ hiện nội dung tab đang mở. Danh sách chọn giữ giới hạn tin, khoảng thời gian và hai nút thu thập. Tab dài hạn có các lượt riêng, hiện tin vừa lưu, thời gian và số tin đã thu thập. Mỗi lượt có nút dừng hoặc tiếp tục; nút tạo lượt mới luôn nằm dưới danh sách. |
| Phân tích video | Ba tab: **Thư viện và tải video**, **Phân tích video**, **Kết quả đã lưu**. Dưới từng khung hình có ba phần mở/thu gọn: **Văn bản giọng nói**, **Văn bản OCR**, **Mô tả thị giác**. Lời nói ghép theo khoảng giữa các mốc lấy mẫu, giữ thời gian gốc của câu; OCR và thị giác ghép đúng mốc, không ghép theo thứ tự ảnh. Chữ chưa có mốc được giữ riêng, không lặp dưới mọi ảnh. Cấu hình gửi thành công được lưu làm mặc định; thao tác Jev giữ nguyên. |
| Phân tích ảnh | Ba tab: **Thư viện ảnh**, **Phân tích ảnh**, **Kết quả đã lưu**. Ảnh gốc nằm trên hai phần mở/thu gọn: **Văn bản OCR** và **Mô tả thị giác**. Không hiện JSON dài hay tọa độ từ; lỗi, phần chưa chạy và kết quả rỗng vẫn được phân biệt. Ảnh không có lời nói nên không tạo bản chép giả. Cấu hình gửi thành công được lưu làm mặc định; thao tác Jev giữ nguyên. |
| Tra cứu hồ sơ | Xem hồ sơ đã lưu, lookup hoặc tìm username bằng các CLI hiện có. |
| Nhật ký tác vụ | Mỗi tác vụ là một thẻ: tên + nguồn, trạng thái, thanh tiến trình (sọc chạy khi đang làm — không phải phần trăm thật vì máy chủ không báo tiến độ; xanh khi xong, đỏ khi lỗi), thời gian chạy và tham số rút gọn. Nút xem log, đến trang kết quả, dừng tác vụ. Một worker chạy tuần tự. |
| Cài đặt | **Hiệu ứng** (Đầy đủ / Tối giản / Tắt, lưu trên trình duyệt này), api_id/api_hash cho phiên Telegram, key Jev/thị giác lưu file cục bộ 0600 và sao lưu SQLite. |

DB picker liệt kê DB ứng dụng trong `data/`, bỏ qua bản backup và file không đúng định dạng. DB truyền bằng `--db` được cho phép riêng. Mở/chuyển trang chỉ đọc DB, không tự thu thập hay phân loại. Muốn xem ví dụ Jev văn bản, chọn `jev-demo.sqlite3` rồi mở **Tin nhắn**; bảng heuristic `analyses` không chứa nhãn Jev.

Hai thư viện ảnh/video có bộ lọc **Nguồn thu thập**, **Tất cả nguồn** và **Chưa gắn nguồn**. Bộ lọc chỉ đổi danh sách file và ảnh/video xem trước, không đổi kết quả phân tích đã lưu hay chạy mô hình. File dùng chung có thể hiện ở nhiều nguồn. Nguồn lấy từ liên kết tin gốc hoặc đường dẫn media đã thu thập; file chưa có liên kết rõ ràng nằm trong **Chưa gắn nguồn**. Bộ lọc nhớ riêng theo cơ sở dữ liệu và loại media. Mỗi lượt quét tối đa 200 mục, kể cả thư mục; ảnh/video gốc trong `previews` và `telegram_downloads` được ưu tiên trước các file dẫn xuất.

## Telegram, Jev và video

- **Telegram API:** tìm kiếm và thu thập tự dùng phiên đã đăng nhập, không cần chọn phương thức hay phiên. Dashboard ưu tiên `tg_session` có khoá đăng nhập; nếu thiếu, chọn phiên người dùng `tg_session_*` có khoá và được cập nhật gần nhất. Dashboard bỏ qua phiên bot, file lỗi và phiên chưa đăng nhập. Dashboard không hỏi OTP, không tạo phiên trắng, không tự tham gia nhóm. Phiên hết hạn cần đăng nhập lại trong terminal.
- **Nội dung từng phần:** mở bảng tin không tải ảnh/video và không gọi mô hình. Bấm **Đọc OCR ảnh** hoặc **Trích xuất video** để mở cửa sổ cấu hình, chưa chạy tác vụ. Cửa sổ điền sẵn mặc định đã lưu; thay đổi chỉ áp dụng cho tin này. Ảnh cho chọn ngôn ngữ OCR và bật/tắt thị giác. Video cho chọn ngôn ngữ lời nói, Whisper tiny/base, khoảng lấy khung, OCR và thị giác. Chỉ bấm **Bắt đầu phân tích** mới tải media công khai và chạy xử lý. Video giữ giới hạn 12 khung, 600 giây, không tự tải trọng số; có thể chạy lời nói/OCR khi chưa cấu hình thị giác. Trong cửa sổ này, bật **Dùng mô hình thị giác** rồi bấm **Bắt đầu phân tích** là chọn dùng endpoint đã cấu hình, kể cả endpoint từ xa; không có ô đồng ý riêng. Tắt thị giác thì không gửi ảnh/khung hình tới mô hình. Đóng hoặc hủy không gửi tác vụ. Caption vẫn riêng; dòng ảnh chỉ lấy chữ OCR, dòng video chỉ lấy mô tả thị giác, không trộn lời nói/OCR khung vào đó. Bản phân tích đầy đủ giữ các phần riêng trong **Kết quả đã lưu**. Kết quả liên kết đúng tin gốc; nút Jev phân loại bản phân tích đó, không dùng nhãn text. Media riêng tư hoặc không tải được báo lỗi, không bịa nội dung thay thế.
- **Jev:** nhập TypeSafe key tại Cài đặt, hoặc export `TYPESAFE_API_KEY` trong đúng terminal khởi động server. Key nhập qua form được lưu vào `json_folder/dashboard_secrets.json` (0600, plaintext, git-ignored), không vào DB/localStorage, không trả lại cho trình duyệt. Xoá key trong form chỉ xoá bản nhập này, không xoá biến môi trường của server. Có key không đồng nghĩa key đã được nhà cung cấp xác thực.
- **Thị giác:** cùng panel Cài đặt có provider (`gemini`, `deepseek` hoặc `openai`), model, key và URL. Gemini và DeepSeek chỉ dùng endpoint chính thức (ô URL bị khoá; DeepSeek dùng model `deepseek-flash`); mỗi provider chỉ dùng key của chính nó. Key lưu trong file cục bộ 0600; chọn model cục bộ thì dùng URL loopback và không cần key. Cửa sổ phân tích từng tin dùng lựa chọn **Dùng mô hình thị giác** và nút bắt đầu thay cho ô đồng ý riêng. Các form phân tích khác vẫn giữ ô xác nhận gửi từ xa; API/CLI vẫn yêu cầu `allow_remote` khi dùng endpoint từ xa, thiếu quyền này trả `consent_required`. Lưu cấu hình không xác thực key. Chi tiết: [hướng dẫn OCR](<IMAGE_OCR.md>).
- **Chi phí:** form xác nhận trước tác vụ mạng/mô hình. Jev mặc định tắt; giới hạn UI tối đa 100 lần thử request, không phải ngân sách tiền. Không tự retry lỗi key/rate limit. Dữ liệu text có thể được gửi ra nhà cung cấp khi bạn bật Jev.
- **Phiên Telegram (api_id/api_hash):** nhập ở Cài đặt; ghi vào `json_folder/tg_api.json` (0600, plaintext — cùng file CLI đọc) và giữ nguyên `bot_token` nếu đã có. `api_id` là số Telegram cấp cho ứng dụng, `api_hash` 32 ký tự hex. Lưu cấu hình **không** tạo phiên và **không** đăng nhập: bước nhập SĐT/OTP/mật khẩu vẫn phải chạy CLI, ví dụ `.venv-api/bin/python main.py api --login`. Dashboard chỉ dùng các phiên đã có trong `sessions/`.
- **Thu thập và theo dõi dài hạn:** bấm **Tạo lượt theo dõi**, chọn nguồn đã có dữ liệu trong danh sách, ngày và giờ bắt đầu. Nút tạo mới thực sự bắt đầu lấy lịch sử theo thứ tự cũ đến mới, rồi dùng sự kiện Telegram làm tín hiệu đánh thức và polling để thu thập: tin mới thường về trong vài giây; dự phòng kiểm tra mỗi 30 s khi có sự kiện (3 s nếu client không hỗ trợ sự kiện). Mỗi lượt hiện tin vừa lưu, thời gian gốc và tổng số tin đã lưu riêng cho lượt đó. Giao diện cập nhật khoảng mỗi 2 giây khi tab đang mở; thanh thời gian đánh dấu tin đã lưu, không giả lập phần trăm hoàn thành. **Dừng theo dõi** giữ lại lượt và mốc; **Tiếp tục theo dõi** lấy tiếp, không đếm trùng tin. Nút **Xóa lượt** màu đỏ hỏi xác nhận, dừng lượt đang chạy rồi xóa lượt cùng mốc và bộ đếm riêng. Tin đã thu thập vẫn giữ nguyên; không thể khôi phục lượt đã xóa. Nút **Tạo lượt theo dõi** dùng viền mảnh và biểu tượng dấu cộng trong vòng tròn. Mỗi đợt xử lý tối đa 100 tin, không giữ toàn bộ lịch sử trong RAM. Các lượt dùng chung một kết nối Telegram theo thứ tự. Mặc định không tải media hay chạy Jev. Form tạo lượt có **Tải ảnh và OCR cục bộ** và **Phân loại Jev (có phí; gửi nội dung tin tới nhà cung cấp mô hình)**; bật Jev cần xác nhận gửi chữ tới nhà cung cấp và chi phí trước khi tạo. Thẻ hiện hai tùy chọn, mức dùng Jev hôm nay/giới hạn chung (UTC); admin đổi các checkbox rồi **Lưu tùy chọn**, bật Jev lần đầu cũng hỏi xác nhận. Thay đổi được audit `watch_options_change`. OCR chỉ tải ảnh (không video/tài liệu), tối đa 10 MB, xử lý tối đa 10 ảnh mỗi đợt rồi chạy đợt kế ngay; dùng LocalOCR/Tesseract cài sẵn, không gửi ảnh cho dịch vụ OCR. OCR và điểm heuristic được lưu cùng tin. Ảnh tại `media/watch/<watch_id>/` có quyền riêng 0700/0600, không theo symlink; xóa tin/retention toàn diện xóa ảnh thuộc dự án. Jev chạy sau commit từng đợt trong worker thread, gửi chữ tin tới nhà cung cấp mô hình, có thể tính phí. Không tải media/gọi Jev trong đối soát sửa/xóa, kể cả bản chữ thay đổi. Không tự tham gia nhóm. Khi máy chủ khởi động lại và khởi tạo WatchManager (mở danh sách hoặc thao tác theo dõi), lượt đang chạy trước lúc tắt tự tiếp tục từ mốc đã lưu; lượt chủ động dừng hoặc lỗi kết thúc không tự chạy lại. Lỗi mạng tạm thời thử lại với backoff có jitter, tối đa 15 phút giữa các lần và dừng sau 20 lỗi liên tiếp; FloodWait hiện thời điểm thử lại theo Telegram. CLI `main.py watch add/set/config/list/pause/resume/delete/run` dùng chung kho và tên database với dashboard. Mỗi kho chỉ có một runner; nếu CLI đang chạy, dashboard vẫn quản lý lượt qua kho, và ngược lại. `watch run` chỉ chạy các lượt của `--db` đã chọn. Xem [Theo dõi dài hạn](USAGE.md#theo-dõi-dài-hạn-watch).
- **Thu thập & phân tích:** nút **Thu thập & phân tích** trong tab **Nguồn đã chọn** mở một cửa sổ cấu hình. Mỗi loại ảnh/video có ô bật/tắt, ô **Giữ cấu hình hiện tại** (bật sẵn, lấy đúng cấu hình đã lưu ở tab **Phân tích ảnh** hoặc **Phân tích video**) và phần tự cấu hình khi bỏ ô giữ. Cửa sổ gửi mỗi nguồn một tác vụ `collect_analyze`: thu thập như **Thu thập đã chọn**, rồi chỉ phân tích phần ảnh/video của tin vừa thu thập mà chưa có bản phân tích. Phần đã có kết quả hoặc bị lỗi không chạy lại để tránh phí; muốn chạy lại thì dùng nút riêng trên dòng tin. Cần chọn ít nhất một loại; giới hạn **Số phần tối đa mỗi loại** (1–200, mặc định 20) chặn số phần ảnh và số phần video phân tích trong một lần chạy, phần còn lại vẫn ở trạng thái chờ. Gửi tới mô hình từ xa vẫn phải tick đồng ý. Nút **Thu thập đã chọn** giữ nguyên hành vi cũ. Khoảng thời gian đang chọn trong tab **Nguồn đã chọn** áp dụng cho cả hai nút. Cấu hình đã lưu không gồm đồng ý gửi từ xa.
- **Thu thập thêm từ một nguồn:** mỗi dòng ở màn hình **Nguồn dữ liệu** có nút **Thu thập thêm**, mở cửa sổ cấu hình cho đúng nguồn đó: số tin tối đa (1–1000, mặc định 20), khoảng thời gian kèm ô giờ **HH:MM** (bỏ trống là lấy tin mới nhất), và tuỳ chọn thu cả group thảo luận của kênh. Bấm **Bắt đầu thu thập** mới gửi tác vụ `collect` qua Telegram API với Jev bật (ngân sách bằng đúng số tin đã chọn, tối đa 1000) sau hộp xác nhận chi phí; đóng hoặc hủy không gửi gì. Nguồn không có username dùng ID số (kênh/nhóm ở dạng `-100…`); nguồn không xác định được handle thì nút bị thay bằng dấu —.
- **Thu thập theo nguồn:** (1) nhập từ khoá, chạy **Tìm nguồn** — tác vụ `search` ghi kết quả vào `search_results`; danh sách chỉ hiện **nguồn mới**: lấy lượt tìm gần nhất và loại nguồn đã có tin nhắn hoặc bản tổng kết thu thập trong DB, nên không trộn kết quả cũ; (2) danh sách nguồn hiện ra với loại (Người dùng/Nhóm/Kênh) và từ khoá khớp, tick rồi **Thêm nguồn đã chọn** — hoặc dán trực tiếp `@kênh`/`@group`/ID `-100…` vào ô **Thêm nguồn thủ công**; (3) đặt **Số tin tối đa mỗi nguồn** chung, bấm **Áp dụng cho tất cả**, hoặc sửa từng dòng; (4) **Thu thập đã chọn** gửi mỗi nguồn một tác vụ `collect` với Jev bật sẵn. Ô **Từ ngày** / **Đến ngày** (tuỳ chọn) kèm ô giờ **HH:MM** giới hạn khoảng thời gian ngay khi lấy lịch sử: backend API bắt đầu từ mốc kết thúc rồi lùi về, backend web lọc từng trang và dừng khi đã cũ hơn mốc bắt đầu; mốc tính theo giờ địa phương. Giờ bắt đầu trống là 00:00; giờ kết thúc trống là hết ngày, còn có giờ thì tính hết phút đó. Tin không rõ thời gian bị bỏ khi có khoảng. Số tin tối đa mỗi nguồn vẫn là giới hạn trên. Nút **Xóa khoảng thời gian** bỏ giới hạn để lấy tin mới nhất; khoảng đang chọn cũng đi kèm tác vụ `collect_analyze`. Sau khi có kết quả tìm nguồn, tick các dòng loại **Kênh** rồi bấm **Tìm group của kênh đã chọn**: tác vụ `linked_groups` dò group thảo luận gắn với từng kênh và ghi kết quả thành một lượt nguồn mới; danh sách chuyển sang các group tìm được (kể cả group đã từng thu thập) để bạn tick và thêm vào nguồn.

- **Tìm kênh tương tự:** tại **Thu thập → Tìm nguồn**, tick các dòng loại Kênh rồi bấm **Tìm kênh tương tự**. Nếu chưa tick kênh, dùng các kênh hoặc nguồn chưa rõ loại trong danh sách đã chọn; tối đa 20 kênh mỗi lượt. Tác vụ `similar_channels` hỏi Telegram và chỉ gợi ý nguồn chưa thu thập, kèm nhãn “tương tự …” và số người theo dõi nếu có. Tick các kênh cần thu thập để thêm vào danh sách chọn.

Tùy chọn **Thu cả group thảo luận của kênh** (bật mặc định) khiến mỗi kênh được lấy thêm tin từ group thảo luận gắn với nó — nhãn nguồn của các tin đó là group, kèm trường `linked_group_of` cho biết group thuộc kênh nào. Ngân sách Jev của mỗi nguồn là `min(1000, số tin)` request — 1000 là mức trần CLI, không phải chi phí tiền tệ; mỗi tác vụ vẫn xác nhận trước khi chạy và có thể phát sinh chi phí.

- **Video:** cần FFmpeg và runtime Whisper riêng đã mô tả trong [VIDEO](<VIDEO.md>). Dashboard không tự tải model. Bản giao diện này hỗ trợ bỏ qua vision hoặc cấu hình vision cục bộ qua môi trường; không tự bật quyền gửi frame tới dịch vụ từ xa. Thiếu âm thanh/thị giác phải hiện rõ; `partial` không phải kết quả kiểm tra đầy đủ.
- Điểm từ khoá, nhãn Jev và trạng thái xử lý là ba khái niệm riêng. Tin chưa phân loại không đồng nghĩa an toàn; nhãn không phải kết luận pháp lý hay xác suất đã hiệu chuẩn về hành vi phạm pháp.

## Phạm vi và giới hạn

- Dashboard làm việc trên dữ liệu công khai đã thu thập hoặc tác vụ do bạn chủ động chạy; không tự báo cáo hay kết luận thay cơ quan có thẩm quyền; cảnh báo chỉ gửi khi admin chủ động cấu hình và bật.
- Mức “Rủi ro cao”/“Cần xem xét” chỉ là tín hiệu hỗ trợ rà soát; mọi kết quả có `requires_review` và cần người có thẩm quyền duyệt trước khi dùng.
- Phê bình hợp pháp (`criticism`) khác với kêu gọi hành động; nội dung tường thuật/cảnh báo bị hạ điểm và gắn `context="reporting"`, nên đọc `evidence`/`context` thay vì chỉ nhìn điểm.
- Lịch sử phân loại và nhật ký tác vụ được lưu để audit; chạy lại tạo bản ghi mới thay vì ghi đè kết quả cũ.

## Giới hạn bản đầu

- Không hỗ trợ đăng nhập Telegram/bot, tìm kiếm username bằng backend web, discover/join nhóm riêng hoặc cấu hình nâng cao ngay trên form. OCR ảnh/frame video cục bộ đã có; đọc [hướng dẫn OCR](<IMAGE_OCR.md>). Các chức năng CLI vẫn giữ nguyên; xem [USAGE](<USAGE.md>).
- Không upload video từ trình duyệt; chọn file đang có trong `media/` hoặc tải đúng link tin nhắn có video. Không nhận đường dẫn file tuỳ ý ngoài vùng cho phép.
- Chỉ dành cho một người dùng cục bộ, không có tài khoản đăng nhập/phân quyền nhiều người. Không dùng reverse proxy mở ứng dụng ra Internet.
- **Xóa dữ liệu:** mỗi nguồn có nút **Xóa nguồn** (xóa nguồn cùng toàn bộ tin nhắn và phân loại Jev của chúng). Tin nhắn xóa theo lô ở khung thao tác (mục chọn tin bên dưới); ở ngăn chi tiết vẫn còn nút thùng rác riêng cho từng tin. Mọi thao tác xóa đều hỏi xác nhận, không thể hoàn tác; lệnh CLI tương ứng là `db delete-source` và `db delete-message` (thêm `--yes` để xóa thật).
- **Danh sách tác vụ** hiển thị dạng bảng: tên tác vụ, thời gian + trạng thái, tham số rút gọn, nút **Xem chi tiết** (mở đúng khối chi tiết cũ: tham số đầy đủ và nhật ký tiến trình) và nút **Điều hướng** mở thẳng trang kết quả liên quan.
- **Thu gọn thanh bên:** nút nằm ngay trong đầu thanh điều hướng, cạnh logo, thu thanh còn 64px (chỉ icon, có tooltip); lựa chọn được nhớ trong `localStorage` của trình duyệt. Nội dung trang bắt đầu sát mép trên, không còn thanh tìm kiếm hay ô chọn cơ sở dữ liệu phía trên. Trên điện thoại vẫn dùng nút menu riêng.
- **Ảnh/video trong Tin nhắn:** dashboard tải bản xem trước công khai từ `t.me/.../?embed=1` và cache trong `media/previews` (0600). Ảnh hiện trực tiếp, video hiện trình phát mp4; tin không tải được thì ghi rõ và mở bài viết gốc.
- **Jev không còn trang công cụ riêng:** thu thập vẫn phân loại như trước. Trong **Tin nhắn**, mỗi tin chưa có nhãn (hoặc nhãn đã cũ) vẫn có nút phân loại. Ảnh và video giữ nút Jev trong tab **Kết quả đã lưu**. Các thao tác này vẫn hỏi xác nhận chi phí; backend và CLI không thay đổi.
- **Điều hướng tab:** bấm tên tab hoặc dùng phím mũi tên trái/phải, Home, End. Tab hiện tại có trong URL; nút quay lại và đi tới của trình duyệt vẫn hoạt động. Chuyển tab không gửi tác vụ hay gọi mô hình.
- **Điều hướng từ tác vụ kèm tô sáng:** phân loại một tin mở đúng tin trong **Tin nhắn** (lọc theo ID) và tô sáng dòng kết quả; thu thập/theo dõi mở Tin nhắn của nguồn và tô sáng các tin; tìm nguồn tô sáng dòng khớp từ khoá; tra cứu hồ sơ tô sáng hồ sơ vừa tra; phân tích ảnh/video mở đúng bản phân tích và khoanh khung kết quả.
- **Ngân sách Jev cho theo dõi dài hạn:** admin đặt tại Cài đặt (0..1000000, mặc định 200; 0 để ngừng gọi). Dùng chung cho mọi watch/database trong kho dashboard, tính ngày UTC, mỗi đợt lấy tối đa ngân sách còn lại. Đây là giới hạn lượt thử gọi API, không phải số tiền: lỗi API vẫn tính; phần đặt trước chưa dùng được hoàn khi biết kết quả, crash giữ phần đặt trước để bảo toàn giới hạn. Kho lưu ledger `jev_usage`, không lưu khóa Jev của runner. Dashboard truyền khóa trong bộ nhớ cho watch qua callable, có hiệu lực khi đổi khóa; CLI runner dùng `TYPESAFE_API_KEY`. Thiếu khóa (`jev_unavailable`), lỗi (`jev_failed`) hoặc hết ngân sách (`jev_budget_exhausted`) vẫn tiếp tục thu tin. Ngân sách tự mới mỗi ngày UTC; tin đã bỏ qua không tự phân loại lại. Các tác vụ Jev khác giữ ngân sách riêng. Sau crash, đợt đã đặt ngân sách không tự gọi trả phí lần nữa; có thể thiếu phân loại nếu lần gọi bị gián đoạn.

- **Nhật ký tác vụ được lưu bền** trong `data/dashboard.sqlite3` (mode 0600, tách khỏi DB phân tích): mỗi tác vụ gồm loại, trạng thái, thời gian, mã thoát, tham số và toàn bộ dòng log (dòng bí mật được ẩn trước khi ghi). Giữ 500 tác vụ gần nhất; giao diện nạp 40 tác vụ mới nhất kèm 200 dòng log gần nhất mỗi tác vụ, nên mở lại server vẫn xem được lịch sử và chi tiết. File này cũng giữ lượt theo dõi dài hạn và mốc tiếp tục. Xoá file sẽ mất lịch sử tác vụ và các lượt theo dõi, nhưng không xoá tin Telegram trong DB phân tích.
- Hàng đợi và tiến trình đang chạy vẫn ở RAM; khởi động lại server sẽ mất phần này, nhưng key đã lưu trong file cục bộ thì còn. Nội dung/kết quả đã được CLI ghi vào SQLite vẫn còn. Dừng một tác vụ không hoàn tác dữ liệu đã lưu hoặc request đã gửi.
- JSON tạm `json_folder/dashboard_<job_id>.json` của tác vụ ghi SQLite (`collect`, `collect_analyze`, `linked_groups`, `lookup`, `search`) được xóa sau khi worker kết thúc, kể cả lỗi/hủy. Trang kết quả đọc SQLite; API tác vụ và nhật ký không cần JSON này. Đặt `TG_DASHBOARD_KEEP_JOB_JSON=1` trước khi khởi động để giữ bản JSON. Dọn file cũ còn sót và đặt thời hạn lưu bằng `db prune`; xem [Dọn dữ liệu / thời hạn lưu](USAGE.md#dọn-dữ-liệu--thời-hạn-lưu).
- Log, hàng đợi, kích thước batch và tham số đều có giới hạn. Các bảng SQLite/JSON chứa dữ liệu cá nhân dạng rõ; không chia sẻ `sessions/`, credential hoặc DB ra ngoài.

## Mã nguồn và kiểm thử

- [HTTP service](<../src/telegram_demo/dashboard_service.py>) dùng Python stdlib, đọc SQLite riêng và tạo argv CLI cố định, không nhận lệnh shell.
- [UI](<../src/telegram_demo/dashboard/>) dùng HTML/CSS/JavaScript, logo riêng và Geist/Geist Mono tự host. Không có CDN/analytics khi chạy; license font ở [OFL](<../src/telegram_demo/dashboard/assets/fonts/OFL.txt>).
- Test HTTP, CSRF/Host/Origin, query/filter, job và media trên fixture tạm: [backend tests](<../tests/test_dashboard_service.py>).
- Test form contract và escaping bằng Node VM, không cần browser/npm: [client tests](<../tests/test_dashboard_client.mjs>).
- [Launcher](<../tests/test_dashboard_launcher.py>) và [Telegram không tương tác](<../tests/test_dashboard_noninteractive.py>) có regression riêng.

```bash
python3 -W error::ResourceWarning -m unittest discover -s tests
.venv-api/bin/python -W error::ResourceWarning -m unittest discover -s tests
node tests/test_dashboard_client.mjs
```

Suite không gọi Telegram hay API mô hình thật, không ghi DB/session thật. Đánh giá giao diện và giới hạn bộ kiểm tra Taste được ghi riêng trong [DASHBOARD_QA](<DASHBOARD_QA.md>).

## Tìm ngoài nguồn đã thu thập

Trong **Lan truyền → Góc nhìn → Tìm ngoài nguồn đã thu thập**, nhập ID tin gốc hoặc
bấm **Tìm nơi khác có tin này** trong chi tiết tin nhắn. Thẻ cụm có **Tìm thêm ngoài
nguồn**, dùng tin xuất hiện sớm nhất. Liên kết trực tiếp:
`#spread?view=search&message=123`.

Chỉ admin được tạo job `content_search` vì tác vụ dùng tài khoản Telegram đã cấu hình.
Viewer có thể xem các lượt tìm và kết quả. Phạm vi **Nhóm/kênh tài khoản đã tham gia**
được chọn sẵn; phạm vi **Bài đăng kênh công khai** yêu cầu xác nhận dùng lượt tìm miễn
phí mỗi ngày trước khi gửi. Backend cũng yêu cầu `public_consent: true` (thiếu trả
409 `consent_required`), chỉ cho một job hoạt động trên cùng database + tin gốc.
Ứng dụng không đặt `allow_paid_stars` và không bao giờ tiêu Stars. Quota hiển thị là
lúc kiểm tra trước lần tìm; `public_quota_exhausted` bỏ qua SearchPosts, không trả phí.
Phiên chưa đăng nhập, lỗi Telegram và FloodWait có thông báo riêng; tác vụ tự cập nhật
kết quả khi kết thúc. Có thể tự chọn từ khoá và giới hạn 1–200 tin thô/phạm vi.
Trong lúc tìm, khung **Các lượt tìm gần đây** hiện radar và pha đang làm (chỉ để nhìn,
không phải tiến độ thật). Cột **Mức khớp** có thanh phần trăm: trùng khớp là 100%, gần
giống và một phần là tỉ lệ nội dung tin gốc có trong bản tìm thấy.
Khung **Đường lan truyền** cạnh tin gốc vẽ nguồn gốc (chấm đặc) và mỗi nơi tìm thấy
(một nút cho mỗi nhóm/kênh, tối đa 10, phần còn lại đếm ở dưới): nét gạch dài là bản
chuyển tiếp, nét chấm cam là cùng nội dung (nhạt hơn nếu chỉ khớp một phần). Rê chuột
hoặc Tab tới một nút để làm nổi nhánh; bấm/Enter để cuộn tới dòng kết quả của nguồn đó.
Khi đang tìm, nút nguồn gốc có vòng sáng lan ra.

Tìm đã tham gia chỉ thấy nhóm/kênh tài khoản đọc được. Tìm công khai chỉ thấy bài đăng
**kênh**, không mở rộng sang nhóm chưa tham gia hay nhóm kín. Telegram tìm theo từ,
có thể bỏ sót paraphrase. Kết quả là đầu mối cần người duyệt đối chiếu, chưa chứng minh
phối hợp. Không đọc DMs, không lưu ID người gửi; dấu **Cùng người gửi** phân biệt
**cùng tài khoản** với **trùng tên hiển thị**. Dấu **Chuyển tiếp** dùng metadata Telegram.

Mặc định lưu tin trùng khớp/gần giống vào CSDL qua pipeline thông thường; bản sao
xuất hiện trong **Lan truyền** và có thể thêm vào **Hồ sơ**. Tin một phần chỉ có trích
đoạn để đối chiếu. Bảng có nhãn đã/chưa thu thập được tính lại từ CSDL (bản sao do lượt
tìm lưu không tính là đã thu thập nguồn), link Telegram,
nút xem tin đã lưu và thu thập nguồn. Nguồn đã có thực thể dùng hộp thoại thu thập
hiện có; nguồn mới điền sẵn username/ID vào form thêm nguồn.

API chỉ đọc (viewer): `GET /api/spread/searches?message_id=123&limit=20` và
`GET /api/spread/searches/ID`, kèm `db` như các endpoint khác. Trả trạng thái, số lượng
mỗi mức khớp, quota, lỗi và các hit; mỗi hit có `collected_source` và `saved`.
Database trước v12 trả `{supported:false}`, GET không nâng cấp schema. Trang tìm vẫn cho
quản trị viên chạy lượt tìm đầu tiên; tác vụ đó tự nâng cấp database. Cũng có thể chạy CLI
`db stats` hoặc `db init` để nâng cấp. Xóa tin gốc/purge xóa các lượt tìm; xóa nguồn
hoặc bản sao đã liên kết cũng dọn query/snippet liên quan.

## Hiệu ứng, thông báo và bảng lệnh

**Cài đặt → Hiệu ứng** chọn mức chuyển động cho trình duyệt đang dùng (mọi vai trò đều đổi
được; lựa chọn lưu cục bộ ở trình duyệt, không gửi lên server). Bật "giảm chuyển động"
trong hệ điều hành luôn tắt hiệu ứng.

| Mức | Gồm |
|---|---|
| Đầy đủ | Mọi hiệu ứng của Tối giản, cộng: gợn sóng tại điểm bấm; khung chờ lấp lánh có hình theo trang; nội dung, dòng bảng, thẻ hiện lần lượt; số liệu Tổng quan đếm lên; cột mọc từ đáy, biểu đồ tròn phóng từ tâm; huy hiệu **Duyệt** và bộ đếm tác vụ nảy khi tăng; thẻ duyệt trượt ra; dải sọc trên tác vụ đang chạy, vòng sáng và dấu tích khi xong; radar khi tìm nơi khác có tin này; nét chạy trên đồ thị chuyển tiếp. |
| Tối giản | Chỉ chuyển cảnh ngắn: ngăn chi tiết trượt vào/ra, thanh chọn và gạch chân tab trượt, thông báo trượt, nội dung mờ dần khi chuyển trang. Không có vòng lặp. |
| Tắt | Giao diện tĩnh như trước khi có hiệu ứng. |

Hiệu ứng không đổi dữ liệu hay luồng thao tác: số cuối luôn có trong trang cho trình đọc
màn hình (bản đếm chạy chỉ để nhìn), làm mới ngầm khi poll không tạo chuyển động.

**Thông báo** xếp chồng tối đa 3 ở góc dưới; thanh mảnh đếm ngược thời gian còn lại, rê
chuột hoặc focus để giữ lại. Một số thông báo có nút:

- **Xem tác vụ** — sau khi tạo tác vụ.
- **Sửa lại** — sau khi lưu lượt duyệt: mở lại form duyệt của tin đó. Lượt duyệt không bị
  xóa; lần lưu mới được ghi thêm vào lịch sử duyệt.
- **Xem kết quả** — khi một lượt "Tìm nơi khác có tin này" xong lúc bạn đang ở trang khác.

Khi ngăn chi tiết đang mở, thông báo hiện bên trong ngăn để vẫn bấm được và trình đọc màn
hình vẫn đọc.

**Bảng lệnh:** nhấn Ctrl + K (⌘ + K trên macOS) ở bất kỳ đâu, hoặc nút **Tìm nhanh** dưới
logo. Gõ để lọc (không cần dấu: "duyet" khớp "Duyệt"); ↑ ↓ chọn, Enter chạy, Esc đóng.

- **Đi tới …** mọi trang trên thanh bên mà vai trò của bạn được xem.
- `#123` hoặc `123` — **Mở tin #123**.
- Chữ bất kỳ — **Tìm tin có "…"** (mở Tin nhắn với ô tìm đã điền), xếp sau các lệnh khớp.
- Lối tắt: **Mở hàng chờ duyệt**, **Xem tác vụ đang chạy**, và **Thu thập dữ liệu** (admin).

Ctrl + K không kích hoạt phím tắt của trang Duyệt.

## Lan truyền giữa kênh/nhóm

Mở **Lan truyền** ở thanh bên (viewer trở lên). Chỉ tổng hợp theo nguồn kênh/nhóm,
không cộng hoạt động của người đăng hoặc lập hồ sơ cá nhân. Bộ lọc dùng chung
luồng kiểm tra trường yên lặng của dashboard; ngày được hiểu theo UTC, ngày kết
thúc bao gồm hết ngày. Mặc định cụm lấy 30 ngày gần nhất.

- **Cụm nội dung:** thẻ hiển thị trích đoạn đại diện, chip nguồn, lần đầu ghi nhận,
  phút từ lần đầu đến lần cuối, điểm heuristic cao nhất và số tin cần duyệt. Bấm
  **Xem dòng thời gian** để xem nguồn/thời gian từng tin và mở chi tiết tin đã lưu.
  Reviewer/admin có **Thêm cả cụm vào hồ sơ**, dùng picker hồ sơ hiện có hoặc tạo
  hồ sơ mới. Toàn bộ tin được thêm trong một giao dịch qua API add-item hiện có;
  thử lại bỏ qua tin đã có, lỗi ID làm rollback cả lượt thêm.
- **Chung người vận hành:** nhóm nguồn công bố cùng liên hệ trong giới thiệu hoặc bài tự đăng; bảng hiển thị liên hệ, số nguồn, độ mạnh và nút mở tin mẫu đã lưu. Có bộ lọc ngày, số nguồn tối thiểu, số liên hệ tối đa và tùy chọn **Tính cả liên hệ trong bài đăng** (bật mặc định); bài chuyển tiếp không được tính. Dòng độ phủ cho biết số nguồn đã có giới thiệu và nhắc thu thập lại khi còn thiếu. Liên hệ là văn bản, gồm username, bot, link mời hoặc số điện thoại; nhãn **Phổ biến** nhắc rằng đó có thể chỉ là kênh/bot lớn. Đây là đầu mối, chưa phải bằng chứng chung người vận hành.
- **Chuyển tiếp:** đồ thị mạng phân tầng trái→phải theo hướng chuyển tiếp: nguồn gốc
  (chỉ chuyển đi) tô đặc ở bên trái, nguồn đăng lại ở các tầng sau. Nút to theo số tin,
  cạnh dày theo số lượt và ngả màu cảnh báo khi tỷ lệ cần duyệt cao; tooltip của cạnh ghi
  số tin, tỷ lệ cần duyệt, ngày đầu/cuối. Chỉ vẽ **40 cạnh nặng nhất** (có dòng báo khi
  bị cắt); bảng bên dưới luôn chứa mọi cạnh. Rê chuột hoặc Tab tới một nút để làm nổi các
  cạnh và nguồn liên quan (Esc bỏ); bấm/Enter để lọc bảng theo nguồn đó, **Bỏ lọc** để
  xem lại tất cả. Sắp xếp bảng không vẽ lại đồ thị. Màn hình hẹp cuộn ngang trong khung đồ
  thị. Ở mức hiệu ứng **Đầy đủ**, nét đứt chạy dọc cạnh theo hướng chuyển tiếp. SVG chạy
  cục bộ, không cần thư viện ngoài, giữ CSP `script-src 'self'`.

Các endpoint chỉ đọc: `GET /api/spread/graph` (`since`, `until`, `min_count`),
`GET /api/spread/clusters` (`since`, `until`, `min_sources`, `max_hamming`, `limit`) và
`GET /api/spread/operators` (`since`, `until`, `min_sources`, `include_posts`, `limit`),
cùng tham số database `db`. Thời gian là ISO 8601; `min_sources` ít nhất 2,
`max_hamming` từ 0–3, `limit` từ 1–500. Tham số sai hoặc không biết trả 400.
Database chưa có bảng schema v11 trả danh sách rỗng và `supported:false`, không
nâng cấp qua GET. Chạy `python3 main.py db --db data/telegram.sqlite3 init`, rồi
mở lại trang; migration backfill fingerprint và giữ nguyên bằng chứng gốc.

SimHash tìm bản gần trùng theo từ, **không phát hiện diễn đạt lại/paraphrase**.
Các cụm nối qua bản sửa trung gian có thể có hai đầu khác nhau hơn ngưỡng; mẫu
thông báo giống nhau cũng có thể bị gom chung. Thứ tự xuất hiện phụ thuộc phạm vi
thu thập. Kết quả là **đầu mối để người duyệt đối chiếu, không phải bằng chứng về
phối hợp**. Xem [USAGE — spread](USAGE.md#lan-truyền-giữa-nguồn-spread) để biết
chuẩn hóa, banding và phạm vi dữ liệu chuyển tiếp.

## Duyệt tin

Mở **Duyệt** ở thanh bên; badge là số tin chờ duyệt của database hiện tại.
Hàng đợi mặc định ưu tiên điểm cao, chỉ gồm tin có tín hiệu cần duyệt chưa có
phiếu đánh giá. Dùng các tab trạng thái, nguồn, điểm tối thiểu và thứ tự để lọc.
Số trên các tab là tổng toàn database; danh sách áp dụng bộ lọc đang chọn.

Nhập **Người duyệt** (bắt buộc, tối đa 64 ký tự). Trình duyệt chỉ nhớ tên này
trong localStorage; nếu lưu trữ bị chặn vẫn có thể nhập và duyệt trong phiên.
Mở một thẻ để đọc toàn văn, tín hiệu heuristic, kết quả Jev và lịch sử duyệt.
Chọn trạng thái, nhãn, cờ Có/Không đáng gắn cờ và ghi chú tối đa 2000 ký tự,
rồi **Lưu lượt duyệt**. Nhãn và cờ có thể để chưa quyết định. Mỗi lần lưu thêm
một bản ghi lịch sử; trạng thái mới nhất hiển thị trên thẻ và trong kho tin nhắn.
Lưu thành công sẽ cập nhật số đếm và mở tin chờ duyệt tiếp theo trong bộ lọc.
Có thể mở cùng panel bằng **Duyệt tin này** trong chi tiết tin nhắn.

Khi trang Duyệt đang mở và con trỏ ở ngoài ô nhập liệu:

| Phím | Thao tác |
| --- | --- |
| j / k | Chọn tin sau / trước trên trang hiện tại |
| Enter | Mở tin đang chọn |
| 1–5 | Xác nhận / Báo nhầm / Cần thêm thông tin / Chuyển cấp trên / Bỏ qua |
| f / n | Có / Không đáng gắn cờ |
| s | Lưu lượt duyệt |
| Esc | Đóng panel |

Mục **Phím tắt** cũng hiển thị hướng dẫn này. Với database trước schema v8,
chỉ xem được hàng đợi; nâng cấp đúng database bằng
`python3 main.py db --db data/telegram.sqlite3 init`, rồi tải lại trang.
GET không tự nâng cấp database.

Phiếu có nhãn và cờ đầy đủ được dùng làm dữ liệu đánh giá:

```sh
python3 main.py eval run --from-db data/telegram.sqlite3 --out json_folder/eval_report.json
```

Lệnh lấy phiếu mới nhất của từng cặp (tin, người duyệt), bỏ phiếu thiếu nhãn,
thiếu cờ hoặc có văn bản đã thay đổi. Các phiếu trong hàng đợi có thiên lệch
chọn mẫu và người duyệt đã thấy kết quả máy; xem [EVALUATION.md](EVALUATION.md)
để biết bộ lọc và cách đọc kết quả.

## Tình trạng hệ thống

Admin mở **Công cụ → Tình trạng hệ thống** để xem các kiểm tra với badge
**Tốt / Cảnh báo / Lỗi** và nút **Làm mới**. Tổng trạng thái lấy mức nặng nhất.
Mỗi mục có số liệu kiểm tra: kích thước collection/WAL/kho dashboard/media,
dung lượng phân vùng, schema và migration đang chờ, số tin/nguồn/chờ duyệt,
watch đang chạy/tạm dừng/lỗi (mã lỗi, tuổi tick), cấu hình và lần gửi cảnh báo,
trạng thái có khóa Jev (chỉ có/không), tuổi và kết quả backup, bảo trì gần nhất,
tác vụ chưa kết thúc, khóa watch/alerts/maintenance với PID nếu đọc được,
phiên bản ứng dụng/Python/SQLite. Kiểm tra không nâng cấp database, không gọi
Telegram hoặc mô hình và không trả giá trị bí mật.

Bảng **Bảo trì định kỳ** cho admin xem/sửa chính sách; ô ngày để trống là tắt.
Mặc định tắt dọn dữ liệu và backup, chu kỳ backup 24 giờ, giữ 7 file. Dọn tin
tối thiểu 7 ngày. File mật khẩu là đường dẫn trên máy chủ, phải có quyền 0600
hoặc chặt hơn; có thể dùng `TGO_BACKUP_PASSPHRASE` của tiến trình thay thế.
Không nhập mật khẩu vào form. Thiếu mật khẩu bỏ qua backup với mã
`backup_no_passphrase`. **Mất mật khẩu là mất bản sao lưu.**

**Chạy ngay** hỏi xác nhận rồi chạy các thao tác đang bật; có thể xóa dữ liệu
quá hạn và không thể hoàn tác. Thao tác dùng chung mã retention với CLI, giữ
file của tác vụ đang chạy và nguồn được watch tham chiếu. Hồ sơ/tombstone xử lý
như prune thủ công. Phần dưới hiển thị 20 nhật ký bảo trì gần nhất, chỉ số đếm
và mã lỗi. Sửa chính sách ghi audit `maintenance_policy_change` (chỉ tên khóa);
chạy ngay ghi `maintenance_run`.

API admin: `GET /api/health`, `GET /api/maintenance`,
`POST /api/maintenance/policy` (các khóa chính sách được sửa),
`POST /api/maintenance/run` (body `{}`). POST cần token CSRF như các thao tác
khác. Viewer/reviewer không có mục nav và không được gọi các API này.
`GET /healthz` chỉ trả `{"ok":true}` hoặc `{"ok":false}` (false cho cảnh báo/lỗi),
không kèm số đếm. Khi server bind loopback (`127.0.0.1`, `::1`, `localhost`),
endpoint này không cần đăng nhập; khi bind LAN phải vượt qua xác thực và quyền
viewer. Chế độ cục bộ chưa bật tài khoản vẫn có quyền admin như dashboard cũ.

Xem [USAGE — Bảo trì định kỳ](USAGE.md#bảo-trì-định-kỳ) về chính sách, cron,
khóa phối hợp và mã thoát `health`; [Sao lưu mã hóa](USAGE.md#sao-lưu-mã-hóa)
về tạo/xác minh/khôi phục. Các bản sao lưu DB không bao gồm media hoặc credential.

## Cài đặt Cảnh báo

Admin mở **Cài đặt → Cảnh báo**, bật công tắc tổng và chọn Telegram/email.
Nhập chat ID hoặc email nhận (phân cách dấu phẩy), bot token hoặc thông số SMTP
(STARTTLS/SSL), điểm tối thiểu, thời gian gom theo nguồn, giới hạn mỗi giờ và
ID nguồn nếu cần lọc. Mặc định: 60 điểm, gom 600 giây, 30 thông báo/giờ, mọi
nguồn của các DB thu thập đang chọn, không kèm nội dung tin. Nhãn Jev cần duyệt
vẫn có thể cảnh báo khi điểm thấp. Nút **Lưu cảnh báo** dùng luồng lưu cài đặt
hiện có; **Gửi cảnh báo thử** gửi metadata thử tới các kênh đã cấu hình.
Viewer/reviewer không có quyền sửa hoặc gửi thử.

Bot token/mật khẩu lưu trong `json_folder/dashboard_secrets.json` (plaintext,
0600), không trả lại cho trình duyệt; ô trống giữ bí mật đã lưu. Audit chỉ ghi
`alert_config_change` với danh sách tên khóa và `alert_test`, không ghi giá trị.
Cấu hình bật cảnh báo khởi động engine ngay cả khi chưa có lượt theo dõi.
Engine giữ watch lock quét khoảng 30 giây/lần, dùng thêm sidecar alerts lock để
phối hợp với CLI standalone.

Lần quét đầu khởi tạo mốc hiện tại, không gửi lịch sử trước mốc. Chỉ xét tin
chờ duyệt và thỏa điều kiện cảnh báo; dedup, gom tin và retry giữ qua lần khởi
động lại trong `data/dashboard.sqlite3`. Các cảnh báo chỉ gửi nguồn, link,
thời gian, điểm/mức, nhóm và nhãn; bật **Kèm tối đa 120 ký tự nội dung** mới gửi
trích đoạn. Metadata vẫn rời máy tới Telegram/nhà cung cấp email bên thứ ba;
khuyến nghị chat/nhóm riêng tư và danh sách người nhận hạn chế.
Xem [Cảnh báo trong USAGE](USAGE.md#cảnh-báo) để dùng CLI, đặt lại mốc, kiểm tra
mã lỗi và các giới hạn giao nhận.


Tin nhắn có bộ lọc **Trạng thái trên Telegram**: tất cả, đã sửa, đã bị xoá.
Danh sách, chi tiết và thẻ duyệt hiển thị dấu xoá cùng thời điểm hệ thống phát hiện,
và dấu sửa cùng số bản trước đã lưu. Bấm **Đã sửa** mở chi tiết với lịch sử phiên
bản (thời điểm chụp bản trước và nội dung). Các lần sửa trước khi thu lần đầu hoặc
giữa hai lần đối soát có thể không có bản cũ. Khi SHA-256 của chữ hiện tại khác chữ
lúc duyệt, giao diện báo **Nội dung đã thay đổi sau khi duyệt**; lượt duyệt vẫn được giữ.
API list/detail/queue trả `deleted_at`, `edited_at`, `versions_count`; detail trả thêm
`versions` (`captured_at`, `text`). `GET /api/messages?telegram_status=edited|deleted`
hỗ trợ phân trang và `ids_only=1`. Dashboard vẫn đọc DB cũ ở chế độ chỉ đọc:
cột chưa có trả `null`, lịch sử chưa có trả danh sách rỗng. Nâng cấp ghi bằng
`python3 main.py db init`; không cần nâng cấp để xem DB cũ.

## Hồ sơ vụ việc và gói bằng chứng

Mở **Hồ sơ** ở thanh bên để lọc theo trạng thái, tạo hồ sơ hoặc xem chi tiết.
Reviewer/admin có thể sửa tiêu đề và mô tả, đổi trạng thái, thêm ghi chú,
gỡ mục và **Xuất gói bằng chứng**. Trong chi tiết tin nhắn và bảng **Duyệt**,
chọn **Thêm vào hồ sơ**, chọn hồ sơ hiện có hoặc nhập tiêu đề để tạo mới.
Mục đã sửa/xóa trên Telegram có badge; dữ liệu đã xóa khỏi DB còn tombstone
và sự kiện chỉ chứa ID. Hồ sơ không ngăn xóa dữ liệu riêng tư hoặc purge.

Sau khi xuất, màn hình hiện SHA256 toàn bộ ZIP và liên kết tải xuống.
ZIP nằm trong `json_folder/exports/` (thư mục 0700, file 0600). Dashboard
chỉ cho reviewer/admin xuất và tải, chỉ nhận tên file ZIP đúng mẫu trong
thư mục đó; không nhận thư mục đích hoặc `allow_large`. Dùng CLI
`case export ID --allow-large` nếu media vượt 2 GB. Gói chứa dữ liệu cá nhân:
lưu trữ/chuyển giao an toàn, giới hạn người nhận; ZIP không được mã hóa.

API đọc: GET `/api/cases?db=NAME&status=open` (status tùy chọn), GET
`/api/cases/ID?db=NAME`. Viewer được đọc hồ sơ và lịch sử.
API ghi (reviewer/admin, JSON và `X-Dashboard-Token`, luôn kèm `db`):

| Route POST | Các trường ngoài `db` |
|---|---|
| `/api/cases` | `title`, tùy chọn `description` |
| `/api/cases/ID/update` | `title` và/hoặc `description` |
| `/api/cases/ID/status` | `status`: `open`, `in_progress`, `closed` |
| `/api/cases/ID/add-item` | `message_row_id` hoặc `entity_id`, tùy chọn `note` |
| `/api/cases/ID/remove-item` | `message_row_id` hoặc `item_id` (gỡ cả tombstone/nguồn) |
| `/api/cases/ID/note` | `body` (tối đa 5000 ký tự) |
| `/api/cases/ID/export` | Không thêm trường; trả `sha256`, `download_url` |

GET/HEAD `/api/cases/download/case-ID-TIMESTAMP.zip` yêu cầu cùng quyền xuất,
trả `application/zip`, `Content-Disposition: attachment`. Danh tính ghi nhận
lấy từ tài khoản đăng nhập; chế độ cục bộ chưa bật tài khoản dùng tên OS user.
Mọi thay đổi và xuất có audit `case_*` chỉ chứa ID và SHA256 khi xuất,
không chứa tiêu đề, mô tả, văn bản hay ghi chú.
DB cũ được đọc mà không tự nâng cấp; nếu chưa có bảng hồ sơ, API báo cần
nâng cấp bằng CLI, ví dụ `python3 main.py case list --db data/telegram.sqlite3`.

Xác minh bằng `python3 main.py case verify FILE.zip`, hoặc sau khi giải nén
vào thư mục riêng chạy `sha256sum -c SHA256SUMS`. Đối chiếu thêm SHA256 toàn bộ
ZIP qua kênh tin cậy. Checksum không phải chữ ký xác nhận tác giả.
Xem [USAGE.md — Hồ sơ vụ việc và gói bằng chứng](USAGE.md#hồ-sơ-vụ-việc-và-gói-bằng-chứng)
để biết nội dung manifest, lịch sử và giới hạn media.

### Phân tích lại ảnh lỗi

Trong **Ảnh và OCR → Kết quả đã lưu → Phân tích ảnh đã lưu**, bản lỗi hoặc
thiếu một phần vì vision hiển thị nguyên nhân tiếng Việt, HTTP status và số lần
thử nếu có. Admin dùng **Phân tích lại** để chạy trên ảnh gốc đã giữ, dùng lại
OCR thành công và tạo bản phân tích mới; lịch sử cũ được giữ. Nếu đã có bản mới
hơn, giao diện đưa liên kết **Đã có bản phân tích mới hơn #N**. Sau khi tiếp
nhận job, toast nhắc làm mới/chọn bản mới nhất khi tác vụ hoàn tất.

Nút **Phân tích lại các ảnh lỗi** xử lý tối đa 20 ảnh lỗi vision tạm thời chưa
có kết quả mới hơn thành công. Xác nhận nêu số ảnh, việc gửi ảnh tới provider
và chi phí có thể phát sinh, kể cả retry. Job chạy tuần tự có khoảng nghỉ và
dừng khi gặp lỗi không tạm thời. Bảng tin nhắn cũng đổi nút phần ảnh lỗi thành
**Phân tích lại**, cùng thông báo nguyên nhân dễ đọc.

API `/api/jobs` (POST, admin + CSRF) nhận `image_reanalyze` với
`{image_id, allow_remote}` hoặc `image_reanalyze_failed` với
`{limit: 1..20, allow_remote}`. Provider từ xa yêu cầu `allow_remote: true` sau
xác nhận từng lần. Dùng cùng hàng đợi ảnh; chặn job trùng image ID hoặc cùng
phần ảnh của tin nhắn với `message_extract`. Batch giữ danh sách ID khi gửi,
kiểm tra lại điều kiện tại lúc chạy và không mở rộng sang ảnh lỗi mới phát
sinh trong khi chờ. Mọi lần gửi đều đi qua audit `job_submit` hiện có. Viewer
và reviewer chỉ đọc kết quả. Video có retry tự động nhưng chưa có nút phân
tích lại từ bản lưu vì chưa giữ bản sao video gốc bất biến.

Tại **Lan truyền → Chuyển tiếp**, nguồn gốc chưa thu thập có vòng tròn nét đứt và
nhãn “Chưa thu thập”. Bấm **Tìm thông tin nguồn gốc** để tra tên, @username, số
người theo dõi; nguồn công khai có link, link **Bài gốc** và nút **Thu thập nguồn gốc**.

Backend `/api/jobs` hỗ trợ `forward_origins` (admin + CSRF), chỉ nhận
`{session, limit}` với `limit` từ 1 đến 200, mặc định 50. Job đọc lại tin chuyển
tiếp đã lưu để tìm tên, username và số người theo dõi của nguồn gốc mà không
tham gia nhóm/kênh; dùng chung hàng đợi, nhật ký tiến trình và audit `job_submit`.
Nguồn xác nhận không có username công khai không xuất hiện trong danh sách
nguồn mới có thể thu thập; nguồn không đọc được vẫn có thể tra lại. Telegram
không cho tài khoản không phải quản trị viên liệt kê ai đã chuyển tiếp một bài
(`CHAT_ADMIN_REQUIRED`); theo hướng đó, dùng **Tìm nơi khác có tin này**.
