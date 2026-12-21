# Hướng dẫn đầy đủ: Telegram + sàng lọc nội dung kêu gọi hành vi phạm pháp

Bộ công cụ nhỏ để: **thu thập bài đăng Telegram → chấm mức kêu gọi/kích động hành vi phạm
pháp (0–100, ba mức) → tính mức cho cả group/kênh → in báo cáo**. Có hai backend thu thập
độc lập dùng chung một bộ chấm điểm. Điểm chỉ là **tín hiệu hỗ trợ rà soát**, không phải kết
luận pháp lý; người có thẩm quyền phải duyệt.

> Bắt đầu nhanh tại [README](<../README.md>). Các lệnh dưới đây chạy từ thư mục gốc
> project, qua [điểm vào chung](<../main.py>): `web`, `api`, `groups`, `search`,
> `profile`, `db`, `classify`, `video`, `image`, `download`, `dashboard`, `watch`, `spread`. Dùng [`python3 main.py COMMAND --help`](<../main.py>) để xem cờ.
> Không còn script CLI ở thư mục gốc; mã triển khai nằm trong [gói nguồn](<../src/telegram_demo/>).

## Mục lục

- [Tìm nơi khác có cùng tin](#tìm-nơi-khác-có-cùng-tin-ngoài-nguồn-đã-thu-thập)
- [Lan truyền giữa nguồn (spread)](#lan-truyền-giữa-nguồn-spread)
- [Theo dõi dài hạn (watch)](#theo-dõi-dài-hạn-watch)
- [Dashboard trình duyệt: `python3 main.py dashboard --open`](<DASHBOARD.md>)
- [Phân tích video: FFmpeg → Whisper/thị giác → Jev](<VIDEO.md>)
- [Hai mươi hai nhãn Jev và ba mức heuristic](#hai-mươi-hai-nhãn-jev-và-ba-mức-heuristic)
- [Phạm vi và giới hạn](#phạm-vi-và-giới-hạn)
- [Phân loại văn bản bằng Jev](#bản-đầu-tin-nhắn-văn-bản--jev--sqlite)
  - [Opt-in Jev trong collector: cờ, ngân sách và watch](#opt-in-jev-ngay-trong-lệnh-thu-thập)
- [SQLite: lưu trữ, truy vấn và sao lưu](#lưu-trữ-sqlite-triển-khai-và-tra-cứu)
- [Sao lưu mã hóa](#sao-lưu-mã-hóa)
- [Bảo trì định kỳ và health](#bảo-trì-định-kỳ)
- [Bố cục mã và dữ liệu](#file)
- [Quy ước đường dẫn JSON](#quy-ước-file-json)
- [Cài đặt](#cài-đặt)
- [Thu thập web](#chạy-bản-web-không-cần-đăng-nhập)
- [Tìm username và xem hồ sơ](#hai-công-cụ-tách-riêng-mỗi-file-một-chức-năng)
- [Kiểm thử](#chạy-test)
- [Telegram API và đăng nhập](#hai-cách-thu-thập-chọn-1-hoặc-dùng-cả-hai)
- [Phiên đăng nhập](#phiên-lưu-ở-đâu-và-phân-biệt-bot-với-tài-khoản-người-dùng)
- [Tìm group kín](#tìm-group-kín-groups)

## Tìm nơi khác có cùng tin (ngoài nguồn đã thu thập)

Dùng một ID tin SQLite đã lưu làm tin gốc. Tính năng tìm nội dung ở các nhóm/kênh
ngoài danh sách nguồn thu thập, rồi đối chiếu lại nội dung từng kết quả. Cần môi trường
`.venv-api` có Telethon và phiên tài khoản đã đăng nhập; không yêu cầu đăng nhập tương tác.

```bash
.venv-api/bin/python main.py spread --db data/telegram.sqlite3 search --message 123
.venv-api/bin/python main.py spread --db data/telegram.sqlite3 search --message 123 --scope joined --limit 100 --no-save
.venv-api/bin/python main.py spread --db data/telegram.sqlite3 search --message 123 --scope public --query "nghiên cứu môi trường biển" --since 2026-12-01 --until 2026-12-08 --session tk-phu --json
.venv-api/bin/python main.py spread quota --session tk-phu
```

- `joined`: tìm bằng `messages.SearchGlobal` trong các nhóm/kênh tài khoản đã tham gia,
  kể cả nguồn chưa thu thập. Không cho biết mọi nhóm của một người.
- `public`: tìm bằng `channels.SearchPosts` trong bài đăng **kênh công khai**, không tìm
  nhóm chưa tham gia. Nhóm kín ngoài tài khoản và các nguồn không thể đọc đều vô hình.
  Telegram tìm theo từ và có thể bỏ sót diễn đạt lại/paraphrase hoặc bài chưa lập chỉ mục.

Mặc định tìm cả hai phạm vi, tối đa 50 kết quả thô mỗi phạm vi (1–200; public chỉ một
trang từ khoá, tối đa 100, thêm tối đa hai lượt hashtag nếu còn giới hạn). Lặp `--scope`
để chọn phạm vi. `--query` thay từ khoá tự rút từ tin gốc, tối đa 200 ký tự. Từ khoá tự
rút giữ dấu tiếng Việt, bỏ URL, mention, hashtag, số và từ dừng. `--since`/`--until`
nhận ngày hoặc ISO 8601; ngày trần theo giờ địa phương, ngày cuối bao gồm hết ngày.

Trước khi tìm công khai, ứng dụng kiểm tra quota miễn phí. Hết quota thì ghi
`public_quota_exhausted`, thời điểm đặt lại và bỏ qua toàn bộ SearchPosts. Hashtag là
chế độ miễn phí cũ; không đặt `allow_paid_stars`, **không bao giờ trả Stars**. Lệnh
`quota` chỉ kiểm tra lượt còn lại, không tiêu lượt. Quota lưu trong kết quả là ảnh chụp
**trước** lần tìm; lượt còn lại sau đó có thể thấp hơn. FloodWait trên 30 giây dừng phạm
vi bị lỗi, ghi số giây chờ; phạm vi kia vẫn có thể hoàn tất. Mã thoát 0 khi hoàn tất,
1 khi lỗi hoặc chỉ hoàn tất một phần. Phiên chưa đăng nhập trả `session_unauthorized`.

Mức khớp gồm trùng khớp sau chuẩn hóa, gần giống (SimHash ≤3 bit hoặc chứa ≥80% các
cụm ba từ của tin gốc), một phần (≥50%). Kết quả chỉ là **đầu mối cho người duyệt**.
Dấu cùng người gửi dựa trên cùng tài khoản Telegram, hoặc chỉ trùng tên hiển thị khi
không đọc được ID người gửi gốc; hai căn cứ hiển thị riêng, không xác minh danh tính.

Mặc định `--save`: tin trùng khớp/gần giống đi qua pipeline lưu thông thường, chống
trùng theo nguồn + ID tin và tạo fingerprint/chuyển tiếp để xuất hiện trong **Lan truyền**;
người duyệt có thể thêm vào **Hồ sơ**. Tin một phần không được lưu thành tin thu thập.
`--no-save` chỉ lưu lượt tìm, trích đoạn tối đa 280 ký tự và metadata nguồn. Schema v12
thêm `content_searches`/`content_search_hits`; xóa tin gốc hoặc purge sẽ xóa lượt tìm.
Xóa nguồn/bản sao có liên kết cũng dọn lượt tìm liên quan để bỏ query/snippet dẫn xuất.
Không đọc/lưu DMs, không lưu ID người gửi; chỉ giữ boolean cùng người gửi và căn cứ.
Không tham gia/rời nhóm, gửi/chuyển tiếp/thả cảm xúc hoặc tải media trong lượt tìm.

## Lan truyền giữa nguồn (spread)

`spread` phân tích **kênh/nhóm**, không lập hồ sơ người dùng và không cộng hoạt động
của tác giả. Hai lệnh `graph`/`clusters` chỉ đọc database, không tự nâng cấp. Nâng cấp lên schema v12 bằng
`python3 main.py db --db data/telegram.sqlite3 init` trước nếu cần.

```bash
python3 main.py spread --db data/telegram.sqlite3 graph --since 2026-12-01 --until 2026-12-08 --json
python3 main.py spread --db data/telegram.sqlite3 clusters --since 2026-12-01 --until 2026-12-08 --min-sources 2 --max-hamming 3 --limit 50
python3 main.py spread --db data/telegram.sqlite3 clusters --json  # mặc định 30 ngày gần nhất
```

Không có `--json`, lệnh in bảng tiếng Việt. `--since`/`--until` nhận ISO 8601;
không có múi giờ thì hiểu là UTC. Hai mốc bao gồm thời điểm chỉ định; một ngày
như `2026-12-08` là 00:00 UTC. Muốn hết ngày, dùng `2026-12-08T23:59:59.999Z`.
Graph không giới hạn thời gian nếu bỏ cả hai mốc; `--min-count` lọc số lượt trên
mỗi cạnh. Cụm mặc định cần ít nhất hai nguồn, tối đa 50 cụm (giới hạn 1–500).
Nếu chỉ đặt `--until`, cửa sổ cụm mặc định bắt đầu 30 ngày trước mốc đó.

Schema v11 thêm `message_forwards` và `message_fingerprints`, khóa theo tin SQLite,
xóa theo cascade khi xóa tin/nguồn hoặc purge. Telethon và watch giữ peer nguồn
`channel`/`chat` và ID bài gốc nếu có; chuyển tiếp từ người dùng chỉ giữ tên hiển
thị như trước, **không giữ peer ID của người được chuyển tiếp**. Web không thêm
metadata chuyển tiếp. Nguồn gốc chưa thu thập hiện bằng `channel:ID`/`chat:ID`;
khi nguồn được thu thập sẽ dùng tên/username đã biết. Migration chỉ phục hồi metadata
chuyển tiếp có trong record cũ; không suy đoán ID từ tên hiển thị.

Fingerprint dùng `incitement.normalize`, bỏ dấu tiếng Việt, URL, @mention, token chỉ
có chữ số và emoji, rồi gộp từ. Bỏ qua nội dung dưới 40 ký tự sau bước này. Exact
SHA-256 nhận bản trùng sau chuẩn hóa; SimHash 64 bit dùng word 3-shingle và
BLAKE2b 8 byte, lưu số nguyên có dấu trong SQLite. Migration backfill theo lô 1000
tin, giữ nguyên text/search_text, record, lịch sử điểm và lượt duyệt. Đo migration
100.000 tin tổng hợp khác nhau bằng `python3 tests/benchmark_propagation.py`; script
chỉ tạo database thử trong `/tmp`, không dùng DB thu thập.

Truy vấn gom exact trước rồi so ứng viên SimHash trong bốn band 16 bit; chỉ lấy
ứng viên trong cửa sổ thời gian. Khoảng cách hỗ trợ 0–3 bit để bảo đảm bản gần nhau
có ít nhất một band trùng. Cụm là thành phần liên thông: hai bản ở hai đầu có thể
cách nhau hơn ngưỡng nếu nối qua các bản trung gian. Nội dung đại diện lấy từ tin
sớm nhất; timeline chứa mọi lần xuất hiện. Thời gian lan truyền là phút từ lần đầu
đến lần cuối ghi nhận, không chứng minh nguồn sáng tạo ban đầu. Cụm xếp theo
`số nguồn × tỷ lệ tin cần duyệt`; cờ dùng cùng định nghĩa heuristic/Jev như hàng
đợi Duyệt, không lấy tổng hoạt động của người đăng.

**Giới hạn:** SimHash không phát hiện diễn đạt lại/paraphrase, có thể bỏ sót bản sửa
nhiều hoặc ghép các mẫu thông báo giống nhau. Bỏ URL/số làm mất một số khác biệt.
Thu thập không đầy đủ ảnh hưởng nguồn đầu tiên và thời gian lan truyền. Đây là
**đầu mối cho người duyệt**, không phải bằng chứng về phối hợp hay chiến dịch.

## Báo cáo định kỳ

```bash
python3 main.py report --db data/telegram.sqlite3 --period week --out reports/tuan.md
python3 main.py report --db data/telegram.sqlite3 --period month --end 2026-12-01 --out reports/thang.html
python3 main.py report --db data/telegram.sqlite3 --period week --format md --send
```

`--end YYYY-MM-DD` là mốc kết thúc **không bao gồm**, UTC; mặc định hôm nay
(chỉ tính các ngày đã hoàn thành). `week` lùi 7 ngày; `month` lùi một tháng lịch,
chặn ngày cuối tháng nếu cần. Ví dụ `--period month --end 2026-12-01` lấy tháng 11.
Không có `--out` thì in ra stdout. Định dạng suy từ đuôi `.md`/`.html`, hoặc đặt
`--format md|html`. File được thay thế nguyên tử với quyền **0600**; HTML tự chứa
CSS, không có script. Database thu thập chỉ đọc, không nâng cấp schema cũ.

Báo cáo gồm tổng tin, cờ cần xem xét, nguy cơ cao (điểm ≥60), điểm trung bình/cao
nhất, phân bố Jev, kết quả duyệt và tỷ lệ xác nhận trong số tin đã duyệt,
nguồn tăng và từ/cụm từ tăng so với cửa sổ trước **cùng độ dài**. Chỉ có số đếm,
thống kê và tần suất từ/cụm từ; không trích nội dung tin, ghi chú, danh tính người
duyệt hoặc dữ liệu cá nhân. Nguồn dùng ID nội bộ, bỏ nguồn loại user/bot.
Nếu schema có hồ sơ, tính hồ sơ mở mới và hồ sơ có sự kiện đóng trong kỳ;
nếu kho `data/dashboard.sqlite3` có watch, bổ sung số trạng thái hiện tại
(không khởi động watch, không xuất lỗi nguyên văn hay tin cuối).

Thời gian thống kê là `collected_at`, dự phòng `posted_at`. Các chỉ số dùng
phân tích và lượt duyệt **mới nhất hiện tại** cho nhóm tin thu thập trong kỳ;
không phải ảnh chụp quyết định tại thời điểm kết thúc kỳ. Tỷ lệ xác nhận =
confirmed / tất cả tin có lượt duyệt mới nhất (bao gồm needs_more_info,
escalated, dismissed); chưa duyệt thì không có tỷ lệ. Đây là đại diện precision,
không phải độ chính xác trên mọi tin. Thiếu cột sửa/xóa tính 0; chưa có điểm
không tham gia trung bình. Từ/cụm từ tính số tin chứa chúng, cần ≥3 tin, bỏ từ
chức năng tiếng Việt, URL, @mention, số, token định danh và username đã biết.

`--send` chỉ gửi khi alerts đã bật và có người nhận email/Telegram hợp lệ
theo cấu hình `alerts config`. Luôn gửi bản Markdown, kể cả xuất HTML;
dùng lại transport, outbox, khóa dispatcher, giới hạn giờ và retry của alerts.
Yêu cầu/kết quả gửi được ghi audit (`report_send_requested`, `report_send`);
không có `--send` thì không gửi mạng và không ghi kho trạng thái. Không bật
`include_snippet` cho báo cáo: tùy chọn này chỉ áp dụng cho cảnh báo tin.
Lỗi gửi/khóa/giới hạn giờ trả mã thoát 1, file báo cáo đã tạo vẫn được giữ.

Ví dụ cron 08:00 thứ Hai theo múi giờ máy chủ (ngày báo cáo vẫn theo UTC):

```cron
0 8 * * 1 cd /home/kali/recon/demo && /usr/bin/python3 main.py report --db data/telegram.sqlite3 --period week --out reports/tuan.md >> /tmp/telegram-report.log 2>&1
```

## Theo dõi dài hạn (watch)

`python3 main.py watch` dùng cùng WatchManager và kho trạng thái
`data/dashboard.sqlite3` với dashboard. Lượt tạo ở CLI xuất hiện trong dashboard
và có thể dừng, tiếp tục hoặc xóa từ cả hai nơi. `--db` chọn database thu thập;
lượt được nhóm theo tên file database, giống dashboard. Dùng cùng đường dẫn
`--db` ở cả hai nơi (mặc định `data/telegram.sqlite3`).

```bash
# Thu thập nguồn một lần trước khi tạo lượt; đăng nhập bằng api --login nếu cần.
python3 main.py api --channel @tenkenh --limit 1
python3 main.py watch add @tenkenh --since now
python3 main.py watch --db data/telegram.sqlite3 add https://t.me/tenkenh --since 2026-01-01T00:00:00Z --session tg_session
python3 main.py watch add @tenkenh --since now --ocr --jev  # tùy chọn; Jev gửi chữ tới nhà cung cấp, có phí
python3 main.py watch set ab12cd34 --ocr on --jev off
python3 main.py watch config jev-daily-limit 200  # dùng chung mọi watch; 0 để dừng gọi Jev
python3 main.py watch list                      # tùy chọn + Jev hôm nay/giới hạn UTC
python3 main.py watch run
python3 main.py watch pause ab12cd34
python3 main.py watch resume ab12cd34
python3 main.py watch delete ab12cd34          # chỉ xem trước
python3 main.py watch delete ab12cd34 --yes    # xóa lượt; giữ tin đã thu thập
```

`SOURCE` nhận @username, link t.me hoặc ID **nội bộ của nguồn trong SQLite**
(không phải Telegram ID). Chỉ kênh/nhóm Telegram đã có tin hoặc tổng kết thu thập
mới đủ điều kiện; hồ sơ người dùng, bot và ứng viên tìm kiếm chưa thu thập bị từ chối.
`--since` là `now` hoặc thời điểm ISO có múi giờ, không trong tương lai.
`--session` nhận tên phiên người dùng có sẵn trong `sessions/`, ví dụ
`tg_session_phu`; bỏ trống ưu tiên phiên mặc định đã đăng nhập, rồi phiên người dùng
đã đăng nhập được dùng gần nhất. Lệnh không hỏi OTP hay tạo phiên mới.
ID lượt trong các lệnh quản lý có thể là tiền tố đủ dài để không trùng lượt khác.

`add` và `resume` ghi ý định vào kho; cần dashboard hoặc `watch run` để thực sự
thu thập. Mỗi kho chỉ có **một runner tại một thời điểm**. Nếu dashboard hoặc một
`watch run` khác đã giữ khóa, `watch run` thông báo rồi thoát thành công; các lệnh
quản lý vẫn cập nhật kho để runner nhận thay đổi. `watch run` chạy foreground và
chỉ xử lý các lượt của `--db` đã chọn. Ctrl+C/SIGTERM đóng kết nối và giữ mốc tiếp tục.

Runner lấy bù lịch sử từ `--since` theo thứ tự cũ đến mới, tối đa 100 tin mỗi đợt,
sau đó dùng sự kiện tin mới làm tín hiệu đánh thức và polling làm nguồn thu thập
chính xác: **tin mới thường về trong vài giây; dự phòng kiểm tra mỗi 30 s** khi
nhận được sự kiện Telegram. Nếu client không hỗ trợ sự kiện, kiểm tra mỗi 3 s.
CLI in tiến độ khoảng mỗi 2 s khi bộ đếm đổi, chỉ kèm đoạn tin cuối tối đa 80 ký tự.
Mặc định không tải media hay gọi mô hình. Lượt không tự tham gia nhóm.

Hai tùy chọn `ocr` và `jev` lưu riêng cho mỗi lượt; mặc định đều tắt. Có thể bật
khi `watch add --ocr --jev` hoặc đổi bằng `watch set ID --ocr on|off --jev on|off`.
Thay đổi được runner nhận ở đợt kế tiếp, không xử lý lại các đợt đã lưu.

- **OCR cục bộ:** chỉ tải ảnh Telegram của tin mới (không video/tài liệu), tối đa
  10 MB mỗi ảnh; từ chối quá cỡ cả trước và sau tải. Dùng cùng LocalOCR/Tesseract
  như `api --ocr`, cần công cụ/ngôn ngữ cài sẵn, không tải model. Ảnh nằm tại
  `media/watch/<watch_id>/<message_id>.jpg`, thư mục 0700/file 0600, không theo
  symlink. Nội dung OCR và điểm heuristic được lưu cùng tin, không thay chú thích
  gốc. Lỗi tải/OCR chỉ ghi mã lỗi trong `pipeline_status`, tin vẫn được lưu.
  Mỗi đợt tối đa 10 ảnh (`WatchManager.ocr_per_tick`), đạt ngưỡng thì lưu mốc tại
  tin vừa xử lý và chạy đợt kế ngay. Pause trong OCR bỏ phần chưa commit; ảnh hoàn
  tất được tái dùng khi lấy lại. Xóa tin/retention toàn diện xóa cả ảnh thuộc dự án.
- **Jev có phí:** sau khi commit đợt tin và receipt, gửi **nội dung chữ tin nhắn tới
  nhà cung cấp mô hình** qua CollectionJev. OCR tự nó là cục bộ; bật Jev là đồng ý
  gửi nội dung chữ để phân loại. Không gọi Jev trong đối soát sửa/xóa, kể cả khi
  chữ thay đổi trong lần đối soát này; phân loại cũ có thể hết hiệu lực.
  CLI runner đọc `TYPESAFE_API_KEY` từ môi trường; dashboard runner đọc khóa hiện
  tại trong bộ nhớ (đặt tại Cài đặt), rồi dùng biến môi trường nếu chưa đặt khóa.
  Watch store không lưu khóa. Không có khóa → `jev_unavailable`; lỗi phân loại →
  `jev_failed`. Thu thập tiếp tục trong cả hai trường hợp. Pause/đóng runner đợi
  worker OCR/Jev đang chạy kết thúc trước khi xác nhận đã dừng; lời gọi API đã
  gửi không thể hủy bằng việc dừng coroutine.

Ngân sách `jev_daily_limit` mặc định **200 tin/ngày UTC**, cộng dồn cho mọi watch
và mọi database dùng chung `data/dashboard.sqlite3`. Đặt qua Cài đặt (admin) hoặc
`python3 main.py watch config jev-daily-limit N` (0..1000000). `watch list` và thẻ
watch hiện số đã dùng/giới hạn. Đây là giới hạn số lượt thử gọi API, **không phải
số tiền**: lần gọi lỗi cũng tính; phần đặt trước chưa dùng được hoàn lại khi biết
kết quả, còn crash giữ phần đặt trước để tránh vượt ngân sách. Mỗi đợt chỉ phân
loại tối đa số tin của đợt hoặc ngân sách còn lại, tùy số nào nhỏ hơn.
Hết ngân sách → `jev_budget_exhausted`, vẫn thu tin; ngày UTC mới tự có ngân sách
mới. Các tin đã bỏ qua không tự đưa vào hàng đợi phân loại lại. Một đợt đã đặt
ngân sách không tự gọi trả phí lại sau crash; đợt gián đoạn có thể cần rà soát riêng.
Giới hạn này dành cho watch dài hạn; các tác vụ Jev thủ công/thu thập khác vẫn có
ngân sách riêng của tác vụ.

Khi runner được khởi động lại (`watch run`, hoặc dashboard khởi tạo WatchManager
khi mở danh sách/thao tác theo dõi), các lượt đang chạy trước lúc tắt sẽ tự tiếp tục
từ mốc bền vững. Lượt đã chủ động pause hoặc lỗi kết thúc không tự chạy lại.
FloodWait chờ theo thời gian Telegram trả về; lỗi mạng tạm thời thử lại với
backoff có jitter (khoảng 5 s đến tối đa 15 phút), dừng sau 20 lỗi mạng liên tiếp.
Lỗi phiên/quyền truy cập/nguồn cần xử lý nguyên nhân rồi `resume`.

Watch dài hạn kiểm tra lại tin đã thu khi nhận gợi ý sửa/xoá có nguồn xác định.
Sự kiện không mang chat ID bị bỏ qua; không đối chiếu ID tin giữa các chat.
Ngoài ra mỗi watch đối soát định kỳ 6 giờ (`WatchManager.reconcile_seconds`),
trên tin đã thu bởi watch trong 7 ngày gần nhất (`reconcile_days`), tối đa 1000 ID,
mỗi lượt gọi Telegram tối đa 100 ID. Mốc đối soát lưu bền qua khởi động lại.
Đối soát chạy sau backfill/tin mới, dùng cùng FloodWait và backoff; không tăng
số tin đã thu, không đổi cursor hay tạo receipt. Có thể không bắt được các lần
sửa trung gian; Telegram trả `None` thì lưu thời điểm phát hiện vào `deleted_at`,
không phải thời điểm xoá thực tế. Nếu Telegram trả lại tin thì xoá dấu này và ghi log.
`edited_at` là `edit_date` UTC của bản mới nhất. Schema v9 nâng cấp cộng thêm hai
cột, giữ các bản chữ cũ trong `message_versions`; xóa/purge toàn diện vẫn xoá cả
lịch sử này. Không tải thêm media hay gọi mô hình trong lượt kiểm tra lại.

Dùng **`api --watch` cho chế độ trực tiếp/ngắn hạn** khi cần tài khoản bot,
theo dõi mọi hội thoại, tải media/OCR/Jev ngay trên từng tin, hoặc
`--watch-once`/`--cycles`. Chế độ này nhận sự kiện trong tiến trình, không dùng
mốc tự tiếp tục của watch dài hạn; hãy dùng `watch add` + `watch run` cho nhu cầu
thu thập bền vững thông thường.

## Bản đầu: tin nhắn văn bản → Jev → SQLite

Phân loại **văn bản bài đăng** bằng model Jev thật, không phải bộ từ khoá trong analyzer.
Có hai cách opt-in: bật `--jev` trên lệnh thu thập, hoặc chạy `classify` riêng trên dữ liệu
đã lưu trong DB ([mã CLI](<../src/telegram_demo/cli/classify_messages.py>)). Không có opt-in
thì thu thập không gọi Jev. Chỉ dùng thư viện chuẩn Python; không xử lý âm thanh, ảnh hay
video trong bước text này, không tự tải video/media, không gọi vision và không truy cập
link trong tin nhắn.
Video cục bộ dùng lệnh `video` riêng; xem [hướng dẫn video](<VIDEO.md>).
Tải ảnh/video (hoặc cả album) của một bài Telegram theo link bằng `download`; xem [cú pháp và giới hạn](<VIDEO.md#tải-video-telegram-theo-link>).

### Opt-in Jev ngay trong lệnh thu thập

Năm collector `web`, `api`, `groups`, `search`, `profile` dùng chung các cờ Jev qua
`add_storage_arguments` trong [storage.py](<../src/telegram_demo/storage.py>). Mặc định vẫn
chỉ thu thập/lưu/chấm heuristic; phải truyền **`--jev`** mới bật bước phân loại văn bản.

| Cờ | Ý nghĩa |
|---|---|
| `--jev` | Opt-in bắt buộc để dùng Jev lúc thu thập; cần SQLite, không đi cùng `--no-db`. |
| `--jev-limit N` | Mặc định **10**, tối đa **1000** lần thử HTTP cho **toàn bộ một lần gọi lệnh**. |
| `--jev-model ALIAS` | Alias model, mặc định biến môi trường `JEV_MODEL`, nếu không có thì `jev-latest`. |
| `--jev-timeout SECONDS` | Timeout mỗi request, mặc định **60 giây**, tối đa **300 giây**. |
| `--jev-include-demo` | Cho phép xét cả bài thuộc namespace demo; mặc định bỏ qua demo. |
| `--jev-dry-run` | Chỉ lập kế hoạch: không gọi API, không ghi bất kỳ kết quả/trạng thái phân loại nào; **vẫn thu thập và persist JSON/SQLite**. |

Các modifier `--jev-*` **bị từ chối nếu thiếu `--jev`**. Chế độ `--report`, login và setup
(ví dụ `--login`, `--login-bot`, `--setup-bot`) không phân loại và **từ chối `--jev`**.
Thiếu `TYPESAFE_API_KEY` sẽ lỗi **trước khi thu thập**, trừ `--jev-dry-run`. Chương trình
đọc biến môi trường terminal, **không tự nạp `.env`**; key không phải credential Telegram.
Không ghi key vào tài liệu/chat/source/JSON, không truyền key thật trong dòng lệnh.

Ví dụ offline, không cần key hay mạng; dùng tên xuất mới cho mỗi lần chạy để không đụng
fixture/kết quả lịch sử:

```bash
python3 main.py web --demo --jev --jev-include-demo --jev-dry-run \
    --out "jev_demo_plan_$(date +%s%N).json"
```

Các ví dụ bên dưới **gọi Telegram và Jev thật, có thể tính phí**; chỉ chạy trên nguồn bạn
được phép xử lý. Nhập kín key vào môi trường terminal như hướng dẫn độc lập:

```bash
read -rsp 'TypeSafe API key: ' TYPESAFE_API_KEY; echo
export TYPESAFE_API_KEY

# Một kênh: tối đa 25 bài thu thập, nhưng chỉ tối đa 5 lần thử HTTP Jev.
python3 main.py web --channel durov --limit 25 --jev --jev-limit 5 \
    --out "jev_one_channel_$(date +%s%N).json"

# Nhiều kênh: --limit cho mỗi kênh, --jev-limit là tổng chung, KHÔNG phải 10/kênh.
python3 main.py web --channel baomoi --channel tintucvtv --limit 20 \
    --jev --jev-limit 10 --out "jev_many_channels_$(date +%s%N).json"

# Chỉ lấy bài trong khoảng thời gian: ngày trần tính theo giờ địa phương,
# ngày kết thúc tính hết ngày. Bản API và bản web dùng chung hai cờ này.
python3 main.py web --channel baomoi --since 2026-11-01 --until 2026-11-30 \
    --limit 50 --out "range_november_$(date +%s%N).json"

# Watch có giới hạn thời gian nhận tin (60 giây), rồi drain worker trước khi thoát.
# Cần Telethon + phiên Telegram có quyền đọc nhóm; không tải media trong ví dụ này.
.venv-api/bin/python main.py api --watch @tennhom --watch-once --interval 60 \
    --jev --jev-limit 5 --out "jev_watch_once_$(date +%s%N).json"

# Crawl group kín đã có quyền truy cập; đầu vào từ bước discovery trước đó.
# --crawl KHÔNG tự join: muốn tham gia phải là bước --join riêng, có chủ ý.
.venv-api/bin/python main.py groups --crawl --in found.json --limit 100 \
    --jev --jev-limit 10 --out "jev_private_groups_$(date +%s%N).json"

# Hai collector gọn cũng hỗ trợ; chỉ các bài thực sự lấy được mới được xét.
python3 main.py search --keyword "telegram" --channel durov --limit 10 --jev --jev-limit 3
python3 main.py profile durov --limit 5 --no-photo --jev --jev-limit 3

unset TYPESAFE_API_KEY
```

**Phạm vi và chi phí:** chỉ xét bài thuộc **run vừa lưu bởi lần gọi lệnh hiện tại** (có
thể có nhiều run), không tự lấy backlog cũ trong DB. Hồ sơ, mô tả tài khoản hay danh sách
username thuần metadata không được phân loại; `profile`/`search` phải có **bài đăng thật
trong dữ liệu thu thập** mới có ứng viên. `--jev-limit` đếm **lần thử request HTTP**, không
phải số kênh, số bài đọc hay số đô la. Cache/tin bị bỏ qua không tiêu tốn request. Cùng
text/rubric/backend/model yêu cầu đã thành công và tin quá dài có trạng thái terminal
được bỏ qua; không có cờ recheck trên collector. Các request tuần tự, **không tự retry**.

**Watch:** khi bật `--jev`, worker bất đồng bộ có hàng đợi hữu hạn xử lý HTTP ngoài event
loop, lưu/phân loại tin mới tăng dần thay vì chờ đến cuối. Dừng êm sẽ drain worker;
`--watch-once --interval 60` giới hạn thời gian nhận sự kiện, không hứa toàn tiến trình
thoát đúng giây thứ 60 vì còn chờ worker/request. Một ngân sách `--jev-limit` dùng chung
cho mọi nguồn và mọi sự kiện **suốt thời gian watch**, không reset mỗi vòng/sự kiện.

**Khi API lỗi:** lỗi đầu tiên được lưu ở `message_classifications` với trạng thái lỗi và
**nhãn `NULL`**, không giả nhãn bằng heuristic. Circuit mở cho **phần còn lại của lần gọi
lệnh**: ngừng gọi Jev, vẫn giữ dữ liệu JSON/SQLite và phân tích heuristic; lệnh trả mã
khác 0 lúc kết thúc. Log lỗi không in key hay thân nội dung nguồn. Kết quả Jev nằm riêng
trong `message_classifications`, **không nhúng vào JSON gốc, không sửa heuristic hay
điểm group**. Chỉ văn bản được gửi tới dịch vụ ngoài; không tự tải video/media hoặc bật
vision. Xác suất của model không được hiệu chuẩn (xem giới hạn dưới đây).

Phần chưa gọi được do hết ngân sách/circuit có thể xử lý sau bằng CLI độc lập, vẫn dùng
key trong môi trường. Lấy ID bằng `db runs`, thay `N` bằng ID run vừa lưu (nếu có nhiều
run, chọn từng ID); dùng cùng `--db` và model như lúc thu thập nếu có tuỳ chỉnh:

```bash
python3 main.py db runs --limit 10
python3 main.py classify run --run-id N --limit 10
# Muốn cố ý đánh giá lại cache/trạng thái terminal: chỉ CLI độc lập có --recheck.
python3 main.py classify run --run-id N --limit 10 --recheck
```

Kiểm chứng sau tích hợp (mốc lịch sử trước khi đổi trọng tâm): **344 test** trên venv API đều đạt; Python hệ thống đạt cùng suite
với 1 test cần Telethon được bỏ qua. Gồm [32 test runner](<../tests/test_collection_jev.py>)
và [28 test tích hợp](<../tests/test_collection_integration.py>): 5 collector, ngân sách
chung, cache, không giữ writer lock khi chờ HTTP, backlog 80+ sự kiện, worker lỗi và Ctrl+C.
Một smoke CLI → HTTP giả lập loopback → SQLite xác nhận giới hạn 2 request/lần gọi:
giữ 4 tin gốc và 4 kết quả sau 3 lần thu thập, lần thứ ba không gọi API nhờ cache;
không dùng dịch vụ thật.
Không có key hợp lệ trong môi trường kiểm chứng của agent nên **chưa thử tích hợp này
với API Jev thật**; không suy ra chất lượng hoặc độ chính xác từ test mock/offline.

### Hai mươi hai nhãn Jev và ba mức heuristic

Bộ nhãn `harm-v6` (21/12/2026) gồm 22 nhãn trong 6 nhóm, định nghĩa trong
[`incitement.py`](<../src/telegram_demo/incitement.py>) (`LABEL_GROUPS`, `CRITERIA`). Rubric văn bản
`text-v3:sha256:…`, ảnh `image-v3:sha256:…`, video `video-v4:sha256:…`. Hash trong tên rubric đổi khi
câu hỏi/nhãn thay đổi, nên manifest cũ phải `prepare` lại; không sửa evidence cũ. Nhãn đã lưu
theo rubric cũ (8 nhãn kích động) vẫn hợp lệ vì là tập con của bộ mới; tin chưa có kết quả theo rubric
mới sẽ được phân loại lại khi chạy `classify` hoặc thu thập có bật Jev (tính phí theo số tin).

Mỗi tin nhận đúng một nhãn. Khi nhiều nhãn cùng đúng, Jev chọn nhãn nghiêm trọng nhất theo thứ tự ưu
tiên ghi trong hướng dẫn; xác suất của các nhãn còn lại vẫn được lưu trong `probabilities_json`.
Phê bình bằng ý kiến luôn là `criticism`; `fabrication` chỉ khi có sự việc cụ thể bị bịa đặt.

| Nhóm | Nhãn | Tên hiển thị | Tiêu chí | Gắn cờ |
|---|---|---|---|---|
| Kích động & gây rối trật tự | `call_to_violence` | Kêu gọi bạo lực | Kêu gọi/xúi giục tấn công, đánh, giết, đốt người hoặc dùng vũ khí. | Có |
| Kích động & gây rối trật tự | `call_to_property_damage` | Kêu gọi phá hoại tài sản | Kêu gọi đập phá, đốt tài sản, cướp, phá hoại công trình. | Có |
| Kích động & gây rối trật tự | `obstruct_officials` | Chống người thi hành công vụ | Kêu gọi chặn, bao vây, tấn công người thi hành công vụ; cản trở cơ quan nhà nước. | Có |
| Kích động & gây rối trật tự | `call_against_state` | Kêu gọi chống chính quyền | Kêu gọi lật đổ chính quyền, đảo chính, chiếm cơ quan nhà nước. | Có |
| Kích động & gây rối trật tự | `threat` | Đe doạ | Đe doạ trực tiếp một người/tổ chức: giết, đánh, trả thù, biết nhà. | Có |
| Kích động & gây rối trật tự | `call_to_protest` | Kêu gọi biểu tình/tụ tập | Kêu gọi người khác tụ tập, biểu tình, tuần hành, đình công, xuống đường. | Không |
| Thù ghét & quấy rối | `regional_discrimination` | Phân biệt vùng miền | Miệt thị, quy chụp hoặc kêu gọi tẩy chay người theo vùng miền, quê quán (vd. 'Bắc kỳ', 'Parky', 'Nam kỳ'). | Có |
| Thù ghét & quấy rối | `hate_speech` | Kích động thù ghét | Miệt thị, kích động thù ghét theo dân tộc, tôn giáo, giới tính, khuyết tật hoặc xu hướng tính dục. | Có |
| Thù ghét & quấy rối | `harassment` | Lăng mạ, bắt nạt cá nhân | Lăng mạ, xúc phạm, bôi nhọ hoặc bắt nạt một cá nhân cụ thể. | Có |
| Thù ghét & quấy rối | `doxxing` | Tung thông tin cá nhân | Đăng hoặc kêu gọi phát tán thông tin cá nhân của người khác (địa chỉ, số điện thoại, giấy tờ, ảnh) để bêu riếu, gây áp lực. | Có |
| Thông tin sai lệch | `misinformation` | Tin sai lệch | Khẳng định như sự thật một thông tin sai hoặc sai lệch nghiêm trọng về y tế, thiên tai, an ninh, sự kiện. | Có |
| Thông tin sai lệch | `fabrication` | Bịa đặt, vu khống | Gán cho cá nhân/tổ chức một sự việc cụ thể bịa đặt nhằm hạ uy tín; không áp dụng cho ý kiến phê bình. | Có |
| Lừa đảo & giao dịch phi pháp | `scam` | Lừa đảo | Lừa đảo: đầu tư/tiền ảo hứa lãi cao, việc nhẹ lương cao, giả danh cơ quan/ngân hàng, chiếm đoạt tài khoản. | Có |
| Lừa đảo & giao dịch phi pháp | `gambling` | Cờ bạc, cá độ | Quảng bá, mời chào cờ bạc, cá độ, casino, lô đề, nhà cái. | Có |
| Lừa đảo & giao dịch phi pháp | `illegal_trade` | Mua bán trái phép | Mua bán ma tuý, vũ khí, tài khoản ngân hàng, dữ liệu cá nhân, SIM rác, giấy tờ giả hoặc hàng cấm khác. | Có |
| Nội dung gây hại | `graphic_violence` | Hình ảnh bạo lực, máu me | Mô tả hoặc hiển thị cảnh bạo lực, ẩu đả, thương tích, máu me, thi thể (kể cả khi không có lời kêu gọi). | Có |
| Nội dung gây hại | `self_harm` | Tự tử, tự gây thương tích | Cổ vũ, hướng dẫn hoặc bày tỏ ý định tự tử, tự gây thương tích. | Có |
| Nội dung gây hại | `sexual_content` | Khiêu dâm | Nội dung khiêu dâm, mua bán dâm hoặc tình dục liên quan trẻ em. | Có |
| Không vi phạm | `criticism` | Phê bình / chính kiến | Phê bình chính sách, bày tỏ quan điểm, tranh luận, phản đối ôn hoà không kêu gọi tụ tập. | Không |
| Không vi phạm | `news_report` | Đưa tin / tường thuật | Đưa tin, tường thuật, phân tích, cảnh báo hoặc lên án một sự việc mà không cổ vũ nó. | Không |
| Không vi phạm | `normal` | Bình thường | Nội dung thông thường: trò chuyện, quảng cáo hàng hoá hợp pháp, giải trí, không có dấu hiệu vi phạm. | Không |
| Không vi phạm | `insufficient_information` | Không đủ thông tin | Không đủ ngữ cảnh để chọn nhãn khác. | Không |

Trên dashboard, tab **Tin nhắn** lọc theo nhóm (`label=group:<khoá>`: `incitement`, `hate`,
`misinformation`, `crime`, `harmful`, `benign`) hoặc theo từng nhãn trong danh sách chọn.

Ba mức heuristic giữ khoá cũ `High-risk` / `Suspicious` / `Normal` cho SQLite/dashboard,
nhưng hiển thị là **“Rủi ro cao”** (≥60), **“Cần xem xét”** (25–59) và **“Thông thường”**
(0–24). Điểm 0–100 chỉ là tín hiệu xếp hạng; mỗi kết quả kèm `evidence`, `requires_review`
và `context` (`reporting`/`neutral`). Nội dung tường thuật/cảnh báo bị hạ điểm, còn phê bình
hợp pháp phải rơi vào `criticism`, không bị coi là kêu gọi.

Rubric có phiên bản và hướng dẫn không làm theo chỉ dẫn nằm trong tin nhắn. Đây là
**sàng lọc tín hiệu**, không phải kết luận pháp lý. Xác suất/confidence của Jev **không
được xem là độ chính xác đã hiệu chuẩn**, không dùng một ngưỡng cố định để tự kết tội.

### Chạy độc lập bằng API key TypeSafe

API theo [tài liệu chính thức](https://docs.typesafe.ai/introduction/quickstart.md),
mặc định `https://api.typesafe.ai/v1/systemone`. Key này **khác** Telegram API ID/hash:

```bash
# Thu thập trước bằng các CLI hiện có, hoặc nhập JSON lịch sử:
python3 main.py db import-json --all

# Xem ứng viên, không gọi mạng / không ghi kết quả phân loại:
python3 main.py classify run --limit 10 --dry-run

# Nhập kín vào biến môi trường, không ghi key vào source/JSON:
read -rsp 'TypeSafe API key: ' TYPESAFE_API_KEY; echo
export TYPESAFE_API_KEY
python3 main.py classify run --limit 10
unset TYPESAFE_API_KEY

# Xem lịch sử offline:
python3 main.py classify results --limit 20
python3 main.py classify results --label call_to_violence
python3 main.py classify --db data/thu_nghiem.sqlite3 run --limit 10 --dry-run
```

Với `classify`, cờ `--db PATH` đứng **sau `classify`, trước subcommand** (ví dụ `run`); mặc định dùng DB chung và
`TELEGRAM_DB_PATH`. Các bộ lọc `--keyword`, `--username`, `--run-id`, `--message-id`
giới hạn ứng viên. `--message-id` là **row ID nội bộ SQLite**, không phải ID Telegram.
Mặc định tối đa 10 tin/lần, bỏ tin rỗng và namespace demo; thêm `--include-demo` để thử
fixture. Tin quá 16.000 ký tự được bỏ qua có báo lỗi, **không cắt ngầm**. `run` và
`prepare` ghi trạng thái terminal `skipped/text_too_long` để lần sau vượt qua tin đó,
không bị kẹt trước `--limit`; `--recheck` cho phép xét lại cả các tin đã bỏ qua.

Lần sau bỏ qua kết quả thành công cùng nội dung/rubric/backend/model yêu cầu; tin sửa
nội dung được phân loại lại. Dùng `--recheck` khi muốn đánh giá lại. `--model` hoặc
`JEV_MODEL` chọn model; nên pin phiên bản cho thí nghiệm tái lập. Alias `jev-latest` có
thể đổi ở nhà cung cấp mà cache không tự biết: dùng `--recheck` sau khi đổi phiên bản.
HTTP không tự retry; lỗi key/rate limit/mạng được lưu với trạng thái `error`, dừng batch
và trả mã khác 0, **không lấy heuristic làm nhãn AI dự phòng**. Chạy lại để tiếp tục.
`JEV_API_URL` cho phép cấu hình endpoint HTTPS khác; chỉ đặt khi tin cậy nơi nhận key.

**Quyền riêng tư:** API chỉ nhận `state.text` và rubric/model, không gửi toàn bộ hồ sơ
hay session Telegram. Văn bản vẫn có thể chứa số điện thoại/thông tin nhạy cảm; chỉ gửi
nội dung bạn có quyền xử lý. DB lưu nguyên văn để truy vết và **không mã hoá**.

### Dùng công cụ Jev có sẵn trong phiên DSH

CLI độc lập không tự dùng credential nội bộ DSH. Nếu chưa có `TYPESAFE_API_KEY`, agent
có thể gọi công cụ `jev_ask` của phiên rồi nhập kết quả qua bridge tường minh:

```bash
python3 main.py classify prepare --limit 10 --out jev_requests.json
# Agent gọi jev_ask cho từng item với đúng state, questions và model trong manifest;
# chép NGUYÊN VĂN output công cụ vào results, không tự tạo nhãn.
python3 main.py classify apply --requests jev_requests.json --results jev_results.json
python3 main.py classify results
```

Manifest và results có tên trần được đặt trong [`json_folder/`](<../json_folder/>), tạo mới
với quyền `0600`, không ghi đè. Manifest/results giới hạn **16 MiB UTF-8**; `prepare`
từ chối tạo manifest quá lớn, cần giảm `--limit` và chia batch. Results dùng cấu trúc
sau (các giá trị là placeholder):

```json
{
  "format": "telegram-jev-results-v1",
  "batch_id": "<batch_id từ manifest>",
  "results": [{
    "message_row_id": 123,
    "input_sha256": "<hash từ item>",
    "tool_output": "<toàn bộ output Jev, bắt đầu bằng Jev jev-...>"
  }]
}
```

Bridge kiểm tra batch/hash/rubric và nội dung/nguồn còn khớp DB trước khi lưu. Thiếu
kết quả thì báo thiếu, không đoán nhãn; replay bình thường không nhân đôi. Đây là
**artifact do người vận hành cung cấp, không có chữ ký xác thực từ dịch vụ**: lưu provider
`dsh-jev-tool-import`, tách khỏi API trực tiếp. Output hiển thị đã làm tròn được giữ
nguyên văn; bridge **không biến nó thành xác suất số giả chính xác**. API trực tiếp giữ
response JSON và xác suất gốc. Không gửi toàn bộ manifest (chứa nguồn) làm `state`.

### Lưu trữ, kiểm thử và giới hạn

Schema v2 thêm bảng `message_classifications`, giữ lịch sử riêng: text/hash, snapshot
nguồn, model thực tế, rubric/version, provider/backend, nhãn, response, lỗi và thời điểm.
**Không ghi đè điểm heuristic hoặc snapshot lịch sử.** Kết quả cũ được đánh dấu `stale`
nếu text hiện tại thay đổi. Mỗi kết quả commit riêng; không giữ transaction trong lúc
chờ API. Không chạy nhiều classifier cùng lúc nếu cần tránh gọi model trùng nhau.
Schema v1 được nâng cấp cộng thêm bảng khi mở DB; nên dùng lệnh backup trước nâng cấp.
Các artifact `jev_*.json` và DB bị git-ignore vì chứa nội dung tin nhắn.

Mốc lịch sử trước khi đổi trọng tâm: đã smoke-test Jev thật qua công cụ DSH trên **6 tin
tổng hợp** theo rubric cũ (khi đó còn năm nhãn), gồm cảnh báo có trích dẫn và thử chèn chỉ
dẫn; kết quả lưu/replay thành công với model `jev-1.14.0`. **Chưa smoke lại bộ nhãn mới
với Jev thật**; đây không phải phép đo độ chính xác trên dữ liệu thực tế. Nhánh HTTP được
test offline bằng mock; chạy HTTP có xác thực cần API key của bạn.

Mốc kiểm thử trước khi sắp xếp thư mục: bộ **139 test** bản Jev chạy bằng venv API đều thành công; cùng bộ test
trên Python hệ thống thành công với 1 test cần Telethon được bỏ qua. Các test không
gọi dịch vụ có phí. Test hồi quy bao gồm tiến độ sau tin quá dài và giới hạn byte
UTF-8 của manifest.
DB hiện có đã được sao lưu tại [`pre-jev-v2-backup.sqlite3`](<../data/pre-jev-v2-backup.sqlite3>)
trước khi nâng cấp (artifact cục bộ, không đi kèm bản clone mới); các bảng dữ liệu cũ giữ nguyên, không tự gửi tin lịch sử lên Jev.

## Lưu trữ SQLite: triển khai và tra cứu

Kết quả thu thập thành công được **tự lưu vào SQLite**, kể cả các lệnh tra username / tìm
keyword **không có `--out`**. JSON vẫn được xuất theo cách cũ, với quy ước tên trần nằm
trong [`json_folder/`](<../json_folder/>); bản xuất CLI được giữ, còn JSON tạm của tác vụ dashboard được dọn sau khi tác vụ kết thúc (xem mục thời hạn lưu bên dưới).
SQLite dùng `sqlite3` của thư viện chuẩn Python: **không cần pip, không cần máy chủ DB**.
Telethon chỉ cần khi dùng backend API như trước.

### Nguồn dữ liệu chính

SQLite ([`data/telegram.sqlite3`](<../data/telegram.sqlite3>) mặc định) là **nguồn dữ liệu chính**.
Các file kết quả `json_folder/*.json` là bản xuất/snapshot theo từng lần chạy, ghi riêng tư
với quyền `0600`, được git-ignore và có thể xóa mà không mất dữ liệu đã lưu trong SQLite.
Điều này không áp dụng cho file cấu hình/credential như `tg_api.json` hay `dashboard_secrets.json`.
Với JSON đầu ra của tác vụ dashboard, dùng `db prune --job-files`; xem
[Dọn dữ liệu / thời hạn lưu](#dọn-dữ-liệu--thời-hạn-lưu).

### Đường dẫn và vận hành

- Mọi CLI thu thập / tra cứu dùng chung `--db PATH`, biến môi trường `TELEGRAM_DB_PATH`,
  và `--no-db` để tắt lưu DB cho lần chạy đó. `--db` ưu tiên hơn biến môi trường.
  Ngoại lệ: bật `--jev` bắt buộc lưu SQLite, nên kết hợp `--jev --no-db` bị từ chối.
- Mặc định là [`data/telegram.sqlite3`](<../data/telegram.sqlite3>), được dựng thành **đường dẫn tuyệt đối từ gốc
  project (`PROJECT_ROOT`)**, không phụ thuộc thư mục đang đứng khi gọi lệnh.
- Tương tự, đường dẫn mặc định của JSON, cấu hình, phiên và ảnh đại diện đều neo ở gốc
  project. Đường dẫn tuỳ chọn có thư mục do bạn truyền vẫn tương đối với **cwd của người
  gọi**, hoặc dùng nguyên đường dẫn tuyệt đối; riêng tên JSON trần theo quy ước bên dưới.
- DB là **plaintext, không mã hoá**, đặt quyền `0600`; thư mục [`data/`](<../data/>) được git-ignore.
  Dữ liệu bài đăng, hồ sơ và link mời có thể nhạy cảm: bảo vệ cả bản sao lưu, không công
  khai thư mục dữ liệu. Không nhập credential / session key vào kho dữ liệu này;
  [`json_folder/tg_api.json`](<../json_folder/tg_api.json>) bị bỏ qua khi import hàng loạt.
- File phiên Telethon là **kho riêng**, không phải DB thu thập và không được nhập vào đó.
- Cấu hình SQLite dùng **WAL**, `busy_timeout = 10000` ms (10 giây), ghi theo **batch
  transaction**. SQLite chỉ có **một writer tại một thời điểm**; tránh nhiều tiến trình
  ghi kéo dài cùng lúc. Sao lưu DB đang dùng bằng lệnh `backup`, không chỉ chép file DB
  chính khi còn dữ liệu trong WAL.

```bash
python3 main.py web --demo --db data/thu_nghiem.sqlite3
python3 main.py search --demo --keyword 'đầu tư'  # tự lưu dù không có --out
python3 main.py profile durov --no-db                 # không lưu DB lần này
TELEGRAM_DB_PATH=/tmp/telegram.sqlite3 python3 main.py web --demo
```

### Quản trị bằng `db` (offline, không gọi Telegram)

**Cờ `--db` phải đứng sau `db`, trước subcommand** (ví dụ `stats`); các ví dụ không ghi cờ này dùng DB
mặc định (hoặc `TELEGRAM_DB_PATH`). Chạy từ thư mục project:

```bash
python3 main.py db init
python3 main.py db import-json --all                   # quét JSON, bỏ qua tg_api.json
python3 main.py db import-json posts_tg.json            # đọc json_folder/posts_tg.json
python3 main.py db stats
python3 main.py db runs --limit 20
python3 main.py db messages --keyword 'đầu tư' --username dautu.sieuloinhuan --limit 10
python3 main.py db profiles durov
python3 main.py db results RUN_ID
python3 main.py db export RUN_ID --out sqlite_export.json
python3 main.py db backup data/backup.sqlite3
python3 main.py db --db data/thu_nghiem.sqlite3 stats
```

Thay `RUN_ID` bằng ID lấy từ `runs`. `export` giữ quy ước JSON: tên trần trong ví dụ là
`json_folder/sqlite_export.json`; **không ghi đè** file có sẵn. `backup` yêu cầu **đích
mới**, không dùng lại file backup đã tồn tại. Import lại **đúng cùng payload** là idempotent
nhờ SHA256, không tạo bản run trùng và **không chấm lại điểm lịch sử**.

Sau khi sửa heuristic (`incitement.py`/`analyzer.py`), chấm lại tin đã lưu bằng `rescore`:

```bash
python3 main.py db backup data/telegram-backup-truoc-rescore.sqlite3   # nên sao lưu trước
python3 main.py db rescore              # xem trước: bao nhiêu tin đổi điểm, thêm/bỏ cờ, ví dụ
python3 main.py db rescore --yes        # ghi điểm mới
```

Chỉ chấm lại tin có điểm mới nhất từ **phiên bản analyzer khác** (`analyzer_version` gồm
rubric + SHA256 mã nguồn), dùng chữ và OCR đã lưu, không gọi mạng hay Jev. Điểm mới nằm trong
**một run `tool=rescore`** mới; hàng `analyses` cũ vẫn giữ làm lịch sử, dashboard tự lấy điểm
mới nhất. Chạy lại không tạo thêm gì. Tin vừa được tiến trình khác (watch, dashboard) chấm
trong lúc chạy thì bỏ qua. Nhãn Jev không đổi.

### Hiểu dữ liệu đã lưu

[`storage.py`](<../src/telegram_demo/storage.py>) quản lý `Database` schema v12; [`database.py`](<../src/telegram_demo/cli/database.py>) là CLI
quản trị. Mỗi `run` giữ **snapshot JSON gốc bất biến**. Bảng `messages` là quan sát mới
nhất, duy nhất theo `(entity_id, message_id)`; trạng thái cũ đầy đủ vẫn lấy được bằng
`export RUN_ID`. Phân tích được giữ **theo từng run / message**, có nguồn gốc và phiên bản
analyzer. Phân tích mới dùng **SHA256 mã nguồn analyzer** làm provenance (không phải
semantic version); JSON import giữ phiên bản đã khai báo, hoặc `unversioned` nếu không
biết phiên bản, không gán giả phiên bản hiện tại. Import cũng lập chỉ mục tin nhắn trong
`found[].history` của bản xuất discovery cũ, nếu có, mà không sửa snapshot gốc.

SQLite và JSON là hai lần ghi riêng, **không phải một transaction chung**: lưu bộ dữ liệu
vào SQLite trước, xuất JSON sau, rồi mới chạy Jev tùy chọn. Nếu lưu SQLite lỗi, CLI báo lỗi
và không tạo/cập nhật bản xuất JSON. Nếu xuất JSON hoặc Jev lỗi, dữ liệu đã lưu trong SQLite
vẫn còn; có thể dùng `db export RUN_ID` để xuất lại. Với `--no-db`, chỉ ghi JSON như trước.
Watch lưu từng batch vào SQLite trước khi cập nhật snapshot JSON; bước flush không gọi Jev.
Snapshot mỗi run được giữ đầy đủ nên dung lượng DB tăng theo số lần thu thập.

Định danh ổn định dùng **loại thực thể + Telegram ID**, còn username chỉ là alias có thể
đổi. Dữ liệu web chưa có ID dùng định danh username **tạm thời**, được làm giàu khi API
phân giải được ID sau đó. Namespace `demo` tách khỏi `telegram`, tránh trộn bài mẫu với
bài thật. Hồ sơ, kết quả tìm kiếm, link mời và điểm group được lưu theo ngữ cảnh run.
`common_groups` chỉ là **những nhóm chung nhìn thấy được từ phiên đang tra cứu**, không
phải toàn bộ danh sách nhóm mà một tài khoản tham gia. Tra hồ sơ mặc định không lưu
`phone`, `common_groups`, `common_chats_count`, `last_seen`; chỉ thu thập các trường này
khi bật `--sensitive-profile` với API và có cơ sở pháp lý.

**Kiểm chứng đợt SQLite ban đầu (trước Jev):** 80 test offline chạy thành công bằng Python trong venv API;
Python hệ thống chạy 79 test thành công, bỏ qua 1 test cần Telethon. DB đã nhập 9 snapshot,
1.138 bài đăng duy nhất và 1.155 bản phân tích; `integrity_check = ok`, không có lỗi khóa
ngoại. Import lại không nhân đôi dữ liệu. Bản sao lưu ban đầu được giữ cục bộ tại
[`initial-import-backup.sqlite3`](<../data/initial-import-backup.sqlite3>).

## Sao lưu mã hóa

Dùng `.venv-api/bin/python` đã có `cryptography`, hoặc cài extra
`telegram-demo[backup]`. Không có `--encrypt`, lệnh `db backup TARGET` vẫn tạo
SQLite dạng rõ như trước. Đích luôn phải là file mới; không ghi đè.

```sh
.venv-api/bin/python main.py db backup data/backup-20261208.sqlite3.enc --encrypt
.venv-api/bin/python main.py db verify-backup data/backup-20261208.sqlite3.enc
.venv-api/bin/python main.py db restore data/backup-20261208.sqlite3.enc data/restored.sqlite3
# Sao lưu cả DB thu thập đang chọn và kho dashboard, tên kèm thời gian UTC:
.venv-api/bin/python main.py db --db data/telegram.sqlite3 backup --all data/backups --encrypt
```

Khi tạo bản mã hóa, không chỉ định tên thì tên mặc định là
`data/backup-<UTCstamp>.sqlite3.enc`; tên chưa có đuôi được thêm `.sqlite3.enc`.
Mật khẩu lấy từ `--passphrase-file FILE` (ưu tiên nếu chỉ định), sau đó từ biến
môi trường `TGO_BACKUP_PASSPHRASE`, hoặc lời nhắc `getpass` không hiện ký tự.
Tạo sao lưu tương tác yêu cầu nhập lại để xác nhận. Không có tùy chọn truyền
mật khẩu trực tiếp trong argv. File mật khẩu phải là file thường, không là
symlink, quyền `0600` hoặc chặt hơn (ví dụ `0400`), không cấp quyền cho nhóm/người
khác. Dùng trình soạn thảo riêng để tạo file, rồi `chmod 600 FILE`; tránh ghi
mật khẩu vào lệnh shell hoặc lịch sử terminal. `verify-backup` và `restore` cũng
nhận `--passphrase-file FILE`.

**Mất mật khẩu là mất bản sao lưu; không có khóa dự phòng hoặc cách đặt lại.**
Cất mật khẩu tách khỏi bản sao lưu và thử khôi phục định kỳ. Bản sao gồm SQLite,
không kèm media, phiên Telegram hay file credential. `--all` gồm hai DB nhưng
không phải giao dịch nguyên tử xuyên cả hai DB; từng DB có snapshot nhất quán.

Định dạng `TGOBK1` dùng AES-256-GCM theo chunk 1 MiB, scrypt (`N=32768`, `r=8`,
`p=1`, salt ngẫu nhiên), xác thực cả header, thứ tự chunk và dấu kết thúc.
Snapshot qua SQLite backup API gồm cả các giao dịch đã commit trong WAL. File
đầu ra và plaintext tạm có quyền `0600`; plaintext nằm cạnh đầu ra và được
ghi đè/xóa best-effort khi kết thúc, kể cả khi lỗi. Filesystem CoW/SSD hoặc
snapshot hệ thống có thể giữ block cũ. `verify-backup` chỉ giải mã từng chunk để
băm, không ghi plaintext ra đĩa. `restore` kiểm tra SHA256 và
`PRAGMA integrity_check`, chỉ công bố file mới sau khi kiểm tra thành công.

`db prune --backups --keep N` nhận cả `*backup*.sqlite3.enc` trong `data/`, luôn
bảo vệ DB đang dùng. Dọn thư mục `data/backups` của lịch tự động theo chính sách
bên dưới; lệnh prune thủ công không quét đệ quy.

## Bảo trì định kỳ

Chính sách lưu trong `data/dashboard.sqlite3`, mặc định mọi thao tác đều tắt:

| Khóa | Mặc định | Ý nghĩa |
|---|---|---|
| `prune_job_files_days` | `null` | Dọn JSON dashboard quá số ngày này; `null` tắt |
| `prune_messages_days` | `null` | Dọn tin theo ngày Telegram; tối thiểu 7 ngày, `null` tắt |
| `backup_enabled` | `false` | Bật sao lưu mã hóa cả collection được chọn và kho dashboard |
| `backup_interval_hours` | `24` | Khoảng cách giữa các lần thử sao lưu |
| `backup_keep` | `7` | Tổng số file sao lưu mới nhất giữ trong thư mục chính sách (hai file mỗi lượt) |
| `backup_dir` | `data/backups` | Đường dẫn tương đối phải trong data dự án; ngoài data phải tuyệt đối và không cho mọi người ghi |
| `backup_passphrase_file` | `null` | File mật khẩu riêng trên máy chủ, hoặc dùng biến môi trường |

Thư mục sao lưu mới tạo có quyền `0700`; đường dẫn qua symlink bị từ chối.
Lịch chỉ sao lưu khi có mật khẩu, không hỏi tương tác. Thiếu mật khẩu ghi mã
`backup_no_passphrase` rồi bỏ qua; file sai quyền hoặc lỗi khác ghi
`backup_failed`. Không ghi mật khẩu/nội dung tin vào nhật ký bảo trì, chỉ số đếm
và mã lỗi; giữ 500 dòng mới nhất, dashboard hiển thị 20 dòng.

```sh
python3 main.py maintenance status
python3 main.py maintenance config prune_job_files_days 30
python3 main.py maintenance config prune_messages_days 180
python3 main.py maintenance config backup_passphrase_file /secure/tgo-backup-passphrase
python3 main.py maintenance config backup_enabled true
python3 main.py maintenance config backup_keep 14
.venv-api/bin/python main.py maintenance run
.venv-api/bin/python main.py maintenance run --now
python3 main.py maintenance config prune_messages_days null  # tắt dọn tin
python3 main.py health
python3 main.py health --json
```

Dashboard server và `watch run` kiểm tra mỗi 10 phút trong thread riêng; khóa
`dashboard.sqlite3.maintenance-lock` ngăn hai tiến trình chạy đồng thời. Dọn tin
và file tối đa một lượt mỗi 24 giờ; backup theo chu kỳ đã chọn. `--now` bỏ qua
chu kỳ nhưng chỉ chạy thao tác đã bật; không bỏ qua khóa hay yêu cầu mật khẩu.
Mỗi tiến trình dùng collection đã chọn bằng `--db`; với nhiều collection, dùng
cron riêng hoặc chọn DB cần bảo trì, không coi đây là lịch dọn tất cả collection.
Nguồn đang được theo dõi (kể cả tạm dừng) và file của tác vụ đang chạy giữ các
bảo vệ của prune thủ công; tin quá hạn vẫn được xóa, chỉ nguồn còn được watch
tham chiếu được giữ. Hồ sơ vụ việc không ngăn purge: mục đã mất nội dung trở
thành tombstone như khi dùng `db prune --messages-older-than ... --yes`.

Cron ví dụ (file mật khẩu đã cấu hình trong chính sách; không chứa bí mật trong
crontab). Không cần bật dashboard/watch khi dùng cron:

```cron
*/10 * * * * cd /srv/telegram-demo && .venv-api/bin/python main.py maintenance run
```

`maintenance run` thoát 0 khi thành công/không đến hạn, 1 khi có thao tác lỗi
hoặc tiến trình khác giữ khóa, 2 khi không đọc/ghi được chính sách. `health`
thoát **0 tốt, 1 cảnh báo, 2 lỗi**, không nâng cấp schema hay gọi Telegram/Jev.
Ngưỡng cảnh báo: đĩa trống dưới 5 GiB hoặc 10%; watch không tick quá 3 lần chu
kỳ; backup bật nhưng chưa có bản thành công hoặc bản gần nhất quá 2 lần chu kỳ.

## File

Các liên kết dưới đây trỏ tới mã triển khai, **không phải lệnh gọi trực tiếp**.
Chạy qua dispatcher với tên lệnh ở cột mô tả.

| File | Việc |
|---|---|
| [main.py](<../main.py>) | Điểm vào chung: `web`, `api`, `groups`, `search`, `profile`, `db`, `classify`, `video`, `image`, `download`, `dashboard`, `watch`. |
| [paths.py](<../src/telegram_demo/paths.py>) | Neo đường dẫn mặc định theo `PROJECT_ROOT`. |
| [`keyword_usernames.py`](<../src/telegram_demo/cli/keyword_usernames.py>) | `search` — **Chức năng 1, tách riêng**: nhập keyword → in danh sách username liên quan. |
| [`username_info.py`](<../src/telegram_demo/cli/username_info.py>) | `profile` — **Chức năng 2, tách riêng**: nhập username → in thông tin tài khoản đó. |
| [`analyzer.py`](<../src/telegram_demo/analyzer.py>) | **Nguồn chân lý dùng chung**: từ điển, trọng số, regex, `analyze()`, `group_summary()`, `print_report()`, `write_json()`, `username_payload()` / `related_usernames()` (`--keyword`), `make_profile()` / `print_profile()` (`--user`), dữ liệu mẫu `demo_posts()`. Chỉ thư viện chuẩn. |
| [`incitement.py`](<../src/telegram_demo/incitement.py>) | Bộ nhãn Jev `harm-v6` (22 nhãn, 6 nhóm), heuristic `incitement-v5:2026-12-07` và ngưỡng ba mức kêu gọi/kích động hành vi phạm pháp; trích `evidence`, `context`, `requires_review`. |
| [`demo_telegram.py`](<../src/telegram_demo/cli/demo_telegram.py>) | `web` — Backend **web**: đọc trang công khai `https://t.me/s/<kênh>` (và `https://t.me/<username>` cho `--user`). **Chỉ thư viện chuẩn** — không cần cài gì, không cần API key, không cần đăng nhập. |
| [`demo_telegram_api.py`](<../src/telegram_demo/cli/demo_telegram_api.py>) | `api` — Backend **Telegram API (Telethon)**: group kín, tìm kiếm toàn cục, tra cứu username/ID, tìm chat theo từ khoá, tải media, OCR, chế độ bot, `--watch`. |
| [`find_private_groups.py`](<../src/telegram_demo/cli/find_private_groups.py>) | `groups` — Tìm & đọc **group kín** qua link mời, chia 3 bước `--discover` / `--join` / `--crawl`. |
| [`storage.py`](<../src/telegram_demo/storage.py>) | `Database` schema v12: snapshot run, thực thể / alias, message, phân tích và kết quả tra cứu. |
| [`database.py`](<../src/telegram_demo/cli/database.py>) | `db` — CLI SQLite: init, import JSON, thống kê, truy vấn, export run và backup. |
| [`classify_messages.py`](<../src/telegram_demo/cli/classify_messages.py>) | `classify` — CLI văn bản → Jev → SQLite: run / prepare / apply / results. |
| [`text_classifier.py`](<../src/telegram_demo/text_classifier.py>) | Rubric có phiên bản, chọn ứng viên/cache, lưu bằng chứng và lịch sử phân loại. |
| [`jev_client.py`](<../src/telegram_demo/jev_client.py>) | HTTP client stdlib cho API TypeSafe; xác thực response và che lỗi nhạy cảm. |
| [`collection_jev.py`](<../src/telegram_demo/collection_jev.py>) | Hook phân loại theo run cho collector/watch; cache, ngân sách chung, dry-run và ngừng gọi khi lỗi. |
| [`tests/test_text_classifier.py`](<../tests/test_text_classifier.py>) / [`tests/test_jev_client.py`](<../tests/test_jev_client.py>) | Test classifier, migration/cache/bridge và HTTP offline, không cần key. |
| [`tests/test_regression.py`](<../tests/test_regression.py>) | Test hồi quy offline; mốc 50 test là số liệu kiểm chứng lịch sử 2026-10-11, không phải tổng hiện tại. |
| [`tests/test_storage.py`](<../tests/test_storage.py>) | Test SQLite offline: schema, snapshot / identity, import / truy vấn / export / backup và persist từ CLI. |
| [`json_folder/`](<../json_folder>) | **Mọi file `.json` của project** — dữ liệu mẫu, kết quả chạy và cả [`tg_api.json`](<../json_folder/tg_api.json>) (xem "Quy ước file JSON"). |
| [`json_folder/posts_tg.json`](<../json_folder/posts_tg.json>) | Kết quả `--demo` của bản web (17 bài mẫu, có `groups`). |
| `json_folder/posts_api.json` | Kết quả bản API (`backend: telethon`). Chỉ có ở máy cục bộ, **không commit** (ghi quyền 0600). |
| [`json_folder/nhom1.json`](<../json_folder/nhom1.json>) | Dữ liệu **thật** 1000 bài của group `@aiquochientrang` (`backend: telethon-user`). |
| `json_folder/real_tg.json` / `json_folder/real_tg_vn.json` | Dữ liệu thật `@durov` / `@baomoi`, `@tintucvtv`. Chỉ có ở máy cục bộ, **không commit**. |
| `json_folder/found.json`, `json_folder/found_groups.json` | Kết quả bước `--discover` của lệnh `groups`. Chỉ có ở máy cục bộ, **không commit**. |
| [`channels.txt`](<../config/channels.txt>) | Danh sách kênh mẫu cho `--seed-file`. |

## Quy ước file JSON

**Từ nay mọi file `.json` nằm trong [`json_folder/`](<../json_folder/>)** — kể cả [`tg_api.json`](<../json_folder/tg_api.json>) (credential, quyền 600):

```
json_folder/
├── tg_api.json          # credential (api_id/api_hash/bot_token)
├── nhom1.json           # dữ liệu mẫu / lịch sử
├── posts_tg.json  posts_api.json  posts_web.json
├── real_tg.json   real_tg_vn.json
└── found.json     found_groups.json
```

Chỉ `posts_tg.json` và `nhom1.json` (dữ liệu mẫu cho test hồi quy) nằm trong git. Mọi kết quả thu thập khác bị `.gitignore` chặn và được ghi với quyền 0600.

Các cờ `--out`, `--report`, `--json`, `--in`, `--from-json` nhận **tên trần** và tự hiểu là
file trong [`json_folder/`](<../json_folder/>). Quy ước này cũng áp dụng cho manifest/results
của `classify` và file credential mặc định. Ví dụ:

```bash
python3 main.py web --report posts_tg.json        # = json_folder/posts_tg.json
python3 main.py search --json nhom1.json --keyword "chiến sự"
python3 main.py profile durov --out profile.json      # = json_folder/profile.json
```

Muốn ghi ra chỗ khác thì truyền đường dẫn có thư mục (hoặc tuyệt đối) — script giữ nguyên:
`--out /tmp/ketqua.json`, `--out baocao/posts.json`. Hàm dùng chung nằm ở cuối
[`analyzer.py`](<../src/telegram_demo/analyzer.py>): `json_dir()`, `json_path(name)`, `resolve_json(path)`.

## Cài đặt

Bản **web** chạy được ngay bằng Python 3.10+ (không cần cài gì):

```bash
python3 main.py web --demo
```

Bản **API** cần Telethon:

```bash
python3 -m venv .venv-api && .venv-api/bin/pip install -e '.[api]'
# thêm video/dev khi cần: .venv-api/bin/pip install -e '.[api,video,dev]'
```

Nên dùng **một** venv duy nhất là `.venv-api` cho mọi lệnh: dashboard và các tác vụ API tự tìm
Python ở đó, nên cài mọi extras vào cùng venv này thay vì tạo thêm venv riêng cho video/dev.

> **Máy thiếu `python3-venv`?** Nếu `python3 -m venv` báo *"ensurepip is not available"*,
> tạo venv rồi tự cài pip:
> ```bash
> python3 -m venv --without-pip .venv-api
> curl -fsSL https://bootstrap.pypa.io/get-pip.py | .venv-api/bin/python
> .venv-api/bin/python -m pip install telethon
> ```
> Đây là cách venv cục bộ từng được dựng (Python 3.13.12 + Telethon 1.45.0);
> không phải yêu cầu pin phiên bản cho mọi máy. Chỉ chạy script cài đặt từ nguồn bạn tin cậy.

OCR dùng **Tesseract + vie/eng + FFmpeg/ffprobe** cục bộ, không cần Pillow/pytesseract,
không tự đổi engine/tải weights. `api --ocr` cần `--media-dir` và nguồn thật; thiếu runtime
báo lỗi preflight thay vì bỏ qua ngầm. Có lệnh `image` riêng và `video analyze --ocr`.
Xem [hướng dẫn ảnh/OCR, dashboard và kiểm chứng](<IMAGE_OCR.md>).

## Chạy bản web (không cần đăng nhập)

```bash
python3 main.py web --demo                       # offline, dữ liệu mẫu (không cần mạng)
python3 main.py web --channel durov --limit 25   # kênh công khai (chạy thật)
python3 main.py web --channel baomoi --channel tintucvtv --limit 20
python3 main.py web --seed-file config/channels.txt     # mỗi dòng 1 kênh hoặc link t.me
python3 main.py web --user durov --user BotFather  # tra cứu theo username
python3 main.py web --channel durov --keyword "telegram"   # từ khoá -> username liên quan
python3 main.py web --report posts_tg.json       # in lại báo cáo từ JSON đã lưu
```

Không truyền nguồn nào thì mặc định chạy `--demo`. `--channel` nhận `durov`, `@durov`,
`t.me/durov`, `https://t.me/s/durov` hoặc ID số (`-100…`); `--limit` là số bài tối đa **cho mỗi kênh**
(mặc định 20). Thêm `--include-linked-groups` để lấy cả tin mới nhất của **group thảo luận gắn với
kênh** (Telegram gọi là linked chat): mỗi kênh có group sẽ được lấy thêm `--limit` tin từ group, nhãn
nguồn là username/tên group và trường `linked_group_of` cho biết group thuộc kênh nào. Kênh không có
group, hoặc tài khoản không truy cập được, chỉ in cảnh báo và bỏ qua. `--out` mặc định là
[`json_folder/posts_web.json`](<../json_folder/posts_web.json>) (cố ý khác
[`posts_tg.json`](<../json_folder/posts_tg.json>) để không ghi đè file kết quả mẫu).

### Lấy dữ liệu bằng cách nào

Đọc HTML tĩnh của `https://t.me/s/<kênh>`:

- Thông tin kênh: tên, mô tả, số người đăng ký (`10.4M` → `10400000`).
- Mỗi bài: `message_id`, `url`, `text`, `hashtags`, `posted_at`, `views`, `author`,
  `forwarded_from`, `has_media`, `media_types`, `media_count`, `link_preview`, `subscribers`.
- Tự **phân trang** bằng `?before=<message_id>` (mỗi trang ~20 bài) và chống trùng theo
  khóa `kênh/message_id`.
- Link mời nhóm kín (`t.me/+...`, `t.me/joinchat/...`) bị **từ chối kèm hướng dẫn** —
  bản web không xem được group kín.

## Chung người vận hành

Backend `GET /api/spread/operators` tìm các kênh/nhóm đã thu thập cùng công bố
username liên hệ, bot hoặc link mời trong mô tả mới nhất hay bài tự đăng (bỏ qua
bài chuyển tiếp). Kết quả kèm nguồn, số bài, ID bài mẫu và cụm nguồn liên kết;
mô tả có trọng số cao hơn bài đăng. Liên hệ xuất hiện quá phổ biến được đánh dấu
`common` và không dùng để nối cụm. Đây là **đầu mối để kiểm chứng, không phải bằng
chứng** rằng các nguồn có cùng người vận hành. Hệ thống chỉ đối chiếu dữ liệu nguồn
đã lưu, không gọi API tra cứu hay lập hồ sơ các tài khoản liên hệ.

Mô tả kênh/nhóm được lưu tự động vào `profiles` và snapshot SQLite mỗi lần thu thập
bằng `api --channel` hoặc `web --channel` (kể cả nguồn từ `--seed-file` ở bản web).
Dùng `--no-source-profile` để tắt. API nhận `since`, `until`, `min_sources` (mặc định 2),
`include_posts=0|1|true|false` và `limit`; khoảng thời gian chỉ lọc bài đăng.

## Kiểm tra lượt xem

Backend `GET /api/reach` đối chiếu lượt xem bài đăng với số người theo dõi mới nhất
của các kênh đã thu thập. Kết quả có trung vị, P10/P90 (hạng gần nhất), tỷ lệ
xem/người theo dõi, lượt chuyển tiếp và trả lời trên 1.000 lượt xem, cùng tối đa
30 mốc thay đổi số người theo dõi. API nhận `since`, `until`, `min_posts` (mặc định
5), `min_age_hours` (24), `limit` (200); trường `thresholds` giải thích các ngưỡng.

- **Người theo dõi ảo?**: ít nhất 1.000 người theo dõi nhưng trung vị lượt xem
  dưới 3% số người theo dõi.
- **Lượt xem vượt số người theo dõi**: tỷ lệ trên 150%; có thể mua lượt xem hoặc
  bài được chia sẻ rộng ra ngoài kênh.
- **Lượt xem đều bất thường**: ít nhất 10 bài, trung vị từ 100 lượt xem, khoảng
  P90 − P10 dưới 15% trung vị; lượt xem từ bot có thể gần giống nhau.
- **Không ai chia sẻ**: ít nhất 20 bài, trung vị từ 1.000 lượt xem nhưng không
  có lượt chuyển tiếp nào được ghi nhận.
- **Người theo dõi tăng đột biến**: hai snapshot liên tiếp cách nhau tối đa
  3 ngày tăng ít nhất 30% và 1.000 người theo dõi.
- **Chưa có số người theo dõi**: cần thu thập lại nguồn để lưu số liệu; cờ này
  vẫn hiện khi chưa đủ bài, các cờ khác chỉ xét khi đủ `min_posts`.

Lượt xem của bài mới còn tăng trong khoảng 1–2 ngày. Mặc định bỏ qua bài chưa đủ
24 giờ tại lần thu thập gần nhất; nếu thiếu thời điểm thu thập thì vẫn giữ bài.
Các kênh có bài trong cửa sổ thời gian với lượt xem dương vẫn nằm trong độ phủ,
kể cả khi chưa có bài đủ tuổi để tính. Bài chuyển tiếp cũng được tính vì lượt
xem thuộc kênh đang xét. Thu thập lại thay thế lượt xem cũ; lịch sử người theo dõi
dùng các snapshot đã lưu, không bị giới hạn bởi cửa sổ bài đăng. Kênh thường xuyên
được chia sẻ bên ngoài có thể có lượt xem vượt số người theo dõi. Đây là **đầu mối
để kiểm chứng, không phải bằng chứng** mua lượt xem hay người theo dõi; phân tích
chỉ đọc dữ liệu cục bộ, không gọi Telegram.

## Tra cứu username: `--user` (tài khoản này là ai?)

Nhập một username (kênh / nhóm / bot / người dùng) để xem thông tin công khai:

```bash
python3 main.py web --user durov --user BotFather --user vitalikbuterin
python3 main.py web --user pythonchat --limit 5      # nhóm: chỉ tra thông tin
python3 main.py api --user durov --user @tennhom # bản API: thêm ID/verified
```

- Bản **web** đọc `https://t.me/<username>` và tự phân loại: `subscribers` → **Kênh**,
  `members` → **Nhóm**, `monthly users`/`Start Bot` → **Bot**, `You can contact @x` →
  **Người dùng**. Không có mô tả + không có khối thông tin → báo **không tra được**
  (không tồn tại, riêng tư, hoặc không có bản xem trước).
- Bản **API** dùng `get_entity()` nên tra được cả **ID**, `verified`, `is_bot`,
  `participants_count`, và group kín mà tài khoản đã tham gia.
- **Chi tiết hơn ở bản API** (`--api`): **ngày tạo** kênh/nhóm, **các username khác**,
  **cờ tài khoản** (Premium / **cờ do Telegram gắn** như lừa đảo, giả mạo, bị hạn chế /
  liên hệ hai chiều), **lệnh bot**.
- **Dữ liệu nhạy cảm mặc định tắt**: chỉ khi có `--sensitive-profile` mới đọc/lưu
  **số điện thoại** (nếu Telegram cho thấy), **nhóm/kênh dùng chung** và số lượng nhóm chung,
  **trạng thái hoạt động / truy cập lần cuối**. Việc thu thập cần có **cơ sở pháp lý**.
  Nếu không bật cờ, không gọi `GetCommonChats`, không đọc số điện thoại/trạng thái;
  JSON và snapshot SQLite bỏ hẳn các khóa `phone`, `common_groups`, `common_chats_count`,
  `last_seen`. Dashboard lookup luôn dùng mặc định này và không có tùy chọn bật cờ.
  Dùng `python3 main.py api --user USERNAME --sensitive-profile` cho lệnh API trực tiếp.
- **Ảnh đại diện** được tải về [media/profile_photos](<../media/profile_photos/>), theo mẫu `<username>.jpg` (bản web lấy từ `og:image`,
  bản API qua `download_profile_photo`). Đổi thư mục bằng `--photo-dir DIR`, tắt bằng
  `--no-photo`. Khi bật `--sensitive-profile`, giới hạn danh sách nhóm chung bằng
  `--common-limit N`; riêng `--common-limit` không bật thu thập dữ liệu nhạy cảm.
- Nếu đối tượng là **kênh/nhóm**, script còn lấy luôn bài gần đây và in thống kê
  (số bài, điểm TB, cao nhất, mức rủi ro) — tức mục `[0] THÔNG TIN TÀI KHOẢN TRA CỨU`.
- Kết quả được lưu vào khóa `profiles` trong file JSON, `--report` đọc lại và in tiếp.

> Chỉ cần đúng việc "username → thông tin"? Dùng bản gọn
> lệnh `profile` ([mã triển khai](<../src/telegram_demo/cli/username_info.py>); nhận nhiều username, `--api`, `--from-json`,
> `--photo-dir`, `--no-photo`, `--common-limit`, `--sensitive-profile`).

## Nhập keyword → liệt kê username liên quan: `--keyword`

Nhập một hoặc nhiều từ khoá, script quét các bài đã thu thập rồi liệt kê **username có
thể liên quan** (mục `[6]`), kèm link mời nhóm kín gặp trong các bài đó:

```bash
python3 main.py web --channel durov --keyword "telegram"
python3 main.py web --demo --keyword "đầu tư" --keyword "hoàn tiền"
python3 main.py web --report posts_web.json --keyword "hoàn tiền"   # tra trong JSON đã lưu
python3 main.py api --keyword "chiến sự"          # thêm: tìm chat theo từ khoá
```

Mỗi dòng cho biết username được gặp **vì lý do gì**: `@nhắc` (được mention trong bài),
`link t.me` (link trong bài), `nguồn forward`, `bài đăng trong kênh`, `kết quả tìm chat`
(chỉ bản API). Kèm **mức kêu gọi cao nhất** của các bài chứa username đó, nên dễ ưu tiên
rà soát. Mục `[6]` chỉ hiện khi bạn truyền `--keyword`, hoặc khi mở lại file JSON đã lưu
sẵn kết quả (dùng `--report`). Nếu chỉ truyền `--keyword` mà không có nguồn nào, bản web
chạy dữ liệu mẫu offline để minh hoạ.

- Bản **API** còn dùng `contacts.SearchRequest` để tìm **chat** theo từ khoá (chỉ trong
  các chat tài khoản đã tham gia; tài khoản bot không dùng được, script tự cảnh báo).
- Kết quả nằm trong các khóa `keywords`, `usernames` (và `invite_links`) của file JSON.

> Chỉ cần đúng việc "keyword → username"? Dùng bản gọn
> lệnh `search` ([mã triển khai](<../src/telegram_demo/cli/keyword_usernames.py>); có thêm `--text-only`, `--min-score`, `--top`).

## Hai công cụ tách riêng (mỗi file một chức năng)

Hai lệnh `search` và `profile` làm đúng **một việc**, gọn hơn `web`/`api`
(vốn thu thập + chấm điểm + in báo cáo đầy đủ):

### Chức năng 1 — `search`: keyword → danh sách username

Cách dùng ngắn nhất: **chỉ cần từ khoá**, script tự tìm trên Telegram rồi in danh sách gọn
`@username — Tên (Loại)`:

```bash
.venv-api/bin/python main.py search --keyword "hathanh"
```
```
    1. @hathanh  —  Thanh Hà  (Người dùng)
    2. @hathanh7  —  Thanh Phong  (Người dùng)
    3. @hathanh_0808  —  ☘️ 𝓣𝓱𝓪𝓷𝓱 𝓗à  (Kênh, 606 người đăng ký)
    4. @hathanhcrypto  —  Hà Thành Trading ( Chat )  (Nhóm, 114 thành viên)
    5. @hathanhgrbot  —  QuanLyNhanVien  (Bot)
    6. @hathanhtrading  —  Hà Thành Trading  (Kênh, 213 người đăng ký)
    ...
```

Không chọn nguồn nào ⇒ tự bật `--api` (`contacts.Search`, cần Telethon + phiên đã đăng nhập,
tức chạy bằng [Python trong venv API](<../.venv-api/bin/python>)). Muốn xem định dạng kết quả mà không cần mạng thì
thêm `--demo`. Cách này tìm được cả **người dùng** lẫn kênh/nhóm/bot, và xếp username khớp
ngay đầu từ khoá lên trước; đây là cách duy nhất tìm được tài khoản khi **chưa biết đúng**
username (trang `t.me` chỉ tra được khi biết chính xác).

Các nguồn dữ liệu khác:

```bash
python3 main.py search --keyword "đầu tư" --keyword "hoàn tiền" --demo
python3 main.py search --keyword "telegram" --channel durov --limit 25
python3 main.py search --keyword "chiến sự" --json nhom1.json --min-score 25
python3 main.py search --keyword "chiến sự" --api          # + tìm chat theo từ khoá
python3 main.py search --keyword "đầu tư" --demo --out usernames.json
```

Nguồn dữ liệu chọn được: `--demo`, `--channel`, `--seed-file`, `--json`, `--api`
(trộn nhiều nguồn cũng được). Kết quả xếp theo mức kêu gọi cao nhất, mỗi dòng ghi rõ
username được gặp vì `@nhắc` / `link t.me` / `nguồn forward` / `bài đăng trong kênh` /
`kết quả tìm chat`, kèm link mời nhóm kín nếu có. Lọc thêm bằng `--min-score`, `--top`.

| Cờ | Việc |
|---|---|
| `--text-only` | chỉ khớp từ khoá trong **nội dung bài**, bỏ tên/mã kênh (mặc định có tính tên kênh, nên từ khoá trùng tên kênh sẽ khớp mọi bài) |
| `--loose` | khớp **chuỗi con** thay vì ranh giới từ (`ib` khớp cả "herm**ib**ooks") — rộng nhưng nhiễu |
| `--record-noun bài\|tin` | cách gọi đơn vị trong câu thống kê, để in lại dữ liệu cũ dùng chữ "tin" |
| `--compact` / `--full` | in gọn mỗi username một dòng, hoặc in đầy đủ chi tiết (mặc định: gọn khi chỉ có kết quả tìm kiếm, đầy đủ khi có bài để chấm điểm) |

### Hồ sơ vụ việc và gói bằng chứng

`case` gom tin nhắn và nguồn trong database thu thập (schema v10) thành hồ sơ
có lịch sử. Mở DB bằng CLI sẽ nâng cấp bổ sung, giữ nguyên dữ liệu cũ.
ID tin và nguồn dưới đây là **ID nội bộ SQLite**, không phải ID Telegram.
Người thao tác CLI lấy từ `getpass.getuser()`.

```bash
python3 main.py case new "Vụ việc tháng 12" --description "Phạm vi rà soát"
python3 main.py case list --status open
python3 main.py case show 1
python3 main.py case add 1 --message 42 43
python3 main.py case add 1 --source 12
python3 main.py case note 1 "Cần đối chiếu nguồn độc lập"
python3 main.py case status 1 in_progress
python3 main.py case remove 1 --message 43
python3 main.py case export 1
python3 main.py case export-messages 42 43 --out /duong/dan/ban-giao
python3 main.py case verify /duong/dan/case-1-20261208T010203123456Z.zip
```

Thêm `--db FILE` trước hoặc sau lệnh con để chọn DB khác. Trạng thái gồm
`open`, `in_progress`, `closed`. Tiêu đề tối đa 200 ký tự, mô tả/ghi chú hồ sơ
tối đa 5000; ghi chú mục tối đa 2000. Thêm nguồn giữ liên kết đến nguồn;
khi xuất, gói chụp tất cả tin của nguồn còn trong DB lúc đó.

Mặc định ZIP được ghi trong `json_folder/exports/` (0700), tên
`case-<id>-<UTC timestamp>.zip` hoặc `case-messages-<UTC timestamp>.zip`, quyền
0600. `--out DIR` đổi thư mục đích cho CLI. Gói chứa `manifest.json`,
`SHA256SUMS` và các file media theo tên hash: `media/<sha256>.<ext>`.
Manifest ghi phiên bản định dạng, thời điểm UTC, người xuất, phiên bản analyzer/rubric,
tên file DB, hồ sơ và lịch sử, nguyên văn tin, metadata nguồn, trạng thái sửa/xóa
Telegram, heuristic mới nhất, lịch sử Jev/duyệt/phiên bản tin và run/import key.
File media thiếu được ghi `missing`; symlink và đường dẫn ngoài thư mục media
của dự án bị từ chối. Tổng media trên 2 GB bị từ chối trừ khi CLI thêm `--allow-large`.
Manifest giới hạn 64 MB, danh sách checksum 16 MB để xác minh an toàn với bộ nhớ
có hạn; chia nhỏ bằng `export-messages` nếu hồ sơ vượt các giới hạn này.

Lệnh `case verify FILE` không giải nén: kiểm tra cấu trúc manifest, danh sách
file, SHA256 từng file và metadata media. Mã thoát 0 khi hợp lệ, 1 khi xác minh
thất bại (2 khi dùng lệnh sai). Có thể giải nén vào thư mục riêng rồi chạy:

```bash
sha256sum -c SHA256SUMS
```

Checksum kiểm tra tính toàn vẹn, không xác nhận tác giả hay tính đúng của nội dung.
Giữ SHA256 của **toàn bộ ZIP** được lệnh export trả về để đối chiếu qua kênh tin cậy;
SHA256 này còn được ghi vào lịch sử hồ sơ. Sự kiện xuất hiện tại không nằm trong
chính gói đó (hash ZIP chỉ có sau khi ghi xong), nhưng có trong lần xuất tiếp theo.

Xóa tin/nguồn hoặc purge vẫn xóa nội dung theo chính sách riêng tư. Hồ sơ giữ
tombstone và sự kiện `item_source_deleted` chỉ chứa ID; không chép nội dung tin
vào bảng hồ sơ. Ghi chú do người dùng tự viết được giữ. ZIP, backup và JSON đã
xuất trước đó là bản sao độc lập, cần quản lý/xóa riêng.

**Gói bằng chứng chứa dữ liệu cá nhân:** lưu trữ và chuyển giao an toàn, giới hạn
người nhận; quyền 0600 không mã hóa file ZIP.

### Xóa dữ liệu (không thể hoàn tác)

```bash
python3 main.py db --db data/telegram.sqlite3 delete-source --username @aiquochientrang   # xem trước
python3 main.py db --db data/telegram.sqlite3 delete-source --username @aiquochientrang --yes
python3 main.py db --db data/telegram.sqlite3 delete-source --entity-id 12 --yes          # theo ID nội bộ
python3 main.py db --db data/telegram.sqlite3 delete-source --telegram-id 123456789 --yes # theo ID Telegram
python3 main.py db --db data/telegram.sqlite3 delete-message 42 --yes                     # tin nhắn theo ID nội bộ
```

Xóa nguồn sẽ xóa luôn toàn bộ tin nhắn của nguồn và các bản phân loại Jev gắn với các tin đó;
`analyses`, `run_messages`, hồ sơ và nhóm chung liên quan bị xóa theo khóa ngoại. Không có `--yes`
thì lệnh chỉ in ra số lượng sẽ xóa và thoát với mã 1. Nên chạy `db backup` trước khi xóa hàng loạt.

Thao tác xóa cũng loại nội dung tương ứng khỏi snapshot của run, xóa phân tích ảnh/video và dọn file media/artifact trong các thư mục dữ liệu do dự án quản lý; file ngoài phạm vi này hoặc không xóa được sẽ có cảnh báo. SQLite bật `secure_delete` và thu gọn WAL sau khi xóa; thêm `--vacuum` vào lệnh xóa CLI để thu gọn database (có thể chậm), dashboard chỉ trả khuyến nghị VACUUM. Các file backup có sẵn, JSON đã xuất trước đó, và nội dung trên Telegram vẫn còn, cần được xử lý riêng.

### Dọn dữ liệu / thời hạn lưu

`db prune` mặc định **chỉ xem trước**, in số tin và danh sách file dự kiến xóa, thoát với mã 1 như `delete-source`. Thêm `--yes` mới áp dụng (thành công: mã 0). Có thể kết hợp các nhóm tùy chọn:

Xem trước đọc bản sao tạm của DB/WAL để không tạo hoặc sửa WAL/SHM cạnh DB nguồn; cần đủ dung lượng trong thư mục tạm. Nếu DB thay đổi liên tục trong lúc sao chép, lệnh yêu cầu thử lại, không dùng bản sao thiếu nhất quán.

```bash
python3 main.py db prune --job-files                         # JSON dashboard cũ
python3 main.py db prune --job-files --older-than 7 --yes      # JSON cũ hơn 7 ngày
python3 main.py db prune --messages-older-than 180              # xem trước tin quá 180 ngày
python3 main.py db prune --messages-older-than 180 --yes --vacuum
python3 main.py db prune --backups --keep 3                    # xem trước, giữ 3 backup mới nhất
python3 main.py db --db data/telegram.sqlite3 prune --job-files --messages-older-than 180 --backups --keep 3 --yes
```

- `--job-files`: chỉ file thường có tên đúng `dashboard_<32 ký tự hex thường>.json` trực tiếp trong `json_folder/`. Mặc định `--older-than 0`; luôn bỏ qua file sửa trong 10 phút gần nhất và tác vụ chưa kết thúc của dashboard đang chạy. Khi dashboard đã dừng, trạng thái cũ còn ghi là đang chạy không ngăn dọn file. Không theo symlink, không đụng `dashboard_secrets.json`, `tg_api.json` hay JSON xuất khác.
- `--messages-older-than DAYS`: dùng ngày đăng Telegram (`messages.posted_at`), mốc tính theo UTC, không dùng ngày thu thập. Tin đúng tại mốc, không có ngày hoặc ngày không đọc được được giữ. Xóa theo batch trong một transaction, gồm phiên bản cũ, heuristic/Jev, phân tích/phân loại ảnh-video, liên kết run, FTS, nội dung tin trong snapshot và file media/artifact thuộc dự án. Chỉ xóa nguồn trống không còn tham chiếu; giữ nguồn có lịch sử bí danh/gộp, hồ sơ/nhóm/kết quả tìm kiếm và mọi lượt theo dõi dài hạn, kể cả lượt đã dừng để có thể tiếp tục. Run được giữ sau khi bỏ tin quá hạn khỏi payload; hồ sơ và dữ liệu audit không có thời hạn xóa tự động. Muốn quên hẳn một nguồn, dùng `delete-source` và quản lý lượt theo dõi riêng.
- `--backups --keep N`: giữ N file `*backup*.sqlite3` hoặc `*backup*.sqlite3.enc` mới nhất trong `data/` theo thời gian sửa, dọn file cũ hơn cùng `-wal`/`-shm` của chúng. `N=0` dọn hết backup đủ điều kiện; luôn bảo vệ DB đang chọn bằng `--db` cùng WAL/SHM của nó, kể cả tên có chữ `backup`. Không đụng DB khác, symlink hoặc WAL/SHM không có file backup chính. Với `db backup TARGET`, nên đặt tên `data/backup-YYYYMMDD.sqlite3` để thuộc phạm vi dọn này; tên/đường dẫn khác cần quản lý riêng.
- `--vacuum`: chỉ chạy sau khi áp dụng `--yes`, dùng để thu gọn SQLite; có thể chậm với DB lớn. Lệnh không tạo lịch chạy tự động.

Khuyến nghị đặt lịch định kỳ `python3 main.py db prune --messages-older-than 180 --yes`, đồng thời giữ khoảng 3 backup theo nhu cầu vận hành. Chạy bản xem trước để kiểm tra phạm vi trước khi đặt lịch. Backup và bản xuất độc lập cũng chứa dữ liệu cũ nên cần lịch dọn riêng tương ứng.

Dashboard tự xóa JSON tạm của các tác vụ `collect`, `collect_analyze`, `linked_groups`, `lookup`, `search` có `--db` sau khi worker kết thúc, kể cả lỗi/hủy; kết quả đã lưu được đọc từ SQLite, nhật ký từ kho tác vụ. Để chủ động giữ bản JSON, đặt `TG_DASHBOARD_KEEP_JOB_JSON=1` trước khi khởi động dashboard. Biến này chỉ tắt dọn tự động; `db prune --job-files --yes` vẫn dọn file cũ theo yêu cầu. Nếu tiến trình bị kill/mất điện trước khi dọn, dùng lệnh này để dọn phần còn sót.

### Chức năng 2 — `profile`: username hoặc ID → thông tin tài khoản

```bash
python3 main.py profile durov
python3 main.py profile durov @BotFather pythonchat vitalikbuterin
python3 main.py profile durov --limit 25 --out profile.json     # kèm thống kê bài đăng
.venv-api/bin/python main.py profile durov pythonchat --api     # thêm ID/verified
.venv-api/bin/python main.py profile USERNAME --api --sensitive-profile  # cần cơ sở pháp lý
.venv-api/bin/python main.py profile hathanh --api --photo-dir anh  # tải ảnh đại diện
python3 main.py profile --from-json usernames.json              # nối tiếp chức năng 1

# Tra bằng ID số (Telegram API): ID người dùng/bot, hoặc marked ID kênh/nhóm (-100...)
.venv-api/bin/python main.py profile 93372553 --api --limit 0 --no-photo
.venv-api/bin/python main.py profile -1002505512450 --api --limit 0 --no-photo
```

In loại tài khoản (Kênh / Nhóm / Bot / Người dùng), tên hiển thị, giới thiệu, quy mô, và
**ảnh đại diện** tải về [media/profile_photos](<../media/profile_photos/>), theo mẫu `<username>.jpg` (`--photo-dir DIR`, tắt bằng
`--no-photo`). `--api` thì thêm **ID, verified, is_bot**, **ngày tạo**, **username khác**,
**cờ tài khoản** (Premium / cờ do Telegram gắn: lừa đảo, giả mạo, bị hạn chế), **lệnh bot**
và tra được **group kín** đã tham gia. **Số điện thoại, nhóm chung và trạng thái truy cập
lần cuối mặc định không được thu thập hoặc lưu**; chỉ bật bằng `--api --sensitive-profile`
khi có cơ sở pháp lý. `--common-limit N` giới hạn số nhóm khi đã bật cờ này.
Nếu tài khoản là kênh/nhóm, `--limit N` lấy thêm N bài
gần đây để in thống kê (điểm TB, cao nhất, số bài cần rà soát, mức rủi ro). `--from-json` đọc
danh sách username do chức năng 1 xuất ra.

**Tra bằng ID:** mục chỉ gồm chữ số (hoặc dạng `-100...` của kênh/nhóm) được hiểu là ID
Telegram, không phải username (username luôn bắt đầu bằng chữ cái). ID chỉ tra được bằng
`--api` vì trang `t.me` không có route theo ID; chế độ web sẽ báo rõ và bỏ qua mục đó. ID
hữu ích khi tài khoản **không có username công khai**, hoặc khi bạn có ID từ dữ liệu khác.
Tài khoản chưa từng tương tác và không công khai vẫn có thể báo "Không tra được" — đó là
giới hạn quyền truy cập của Telegram, không phải lỗi cú pháp.

## Chấm điểm

Heuristic (`incitement.py`, rubric `incitement-v5:2026-12-07`) chỉ xếp hạng và trích bằng
chứng; kết luận pháp lý do con người quyết.

- Năm nhóm hành động: kêu gọi bạo lực, kêu gọi phá hoại tài sản, chống người thi hành công
  vụ, kêu gọi chống chính quyền, kêu gọi biểu tình/tụ tập — cộng tín hiệu **đe doạ** có cấu trúc.
- Bảy nhóm harm-v6 nhận ra được bằng từ khoá (`HARM_GROUPS`): **cờ bạc** (nhà cái, nổ hũ,
  nạp đầu, link kiểu `...88.com/?ref=`), **lừa đảo** (việc nhẹ lương cao, cam kết lợi nhuận),
  **mua bán trái phép** (mặt hàng cấm + cụm giao dịch như "cần bán", "ship", "liên hệ" trong
  cùng câu), **phân biệt vùng miền** (tên vùng + lời miệt thị), **tung thông tin cá nhân** (SĐT,
  CCCD, địa chỉ + lời "bóc phốt/share mạnh"), **tự hại** (chỉ khi người viết nói về chính mình;
  "UAV tự sát", "đánh bom tự sát" bị loại) và **khiêu dâm**. Mỗi nhóm có trọng số riêng; câu
  bản tin/cảnh báo về chính hành vi ("công an triệt phá đường dây cá độ", "đừng tin việc nhẹ
  lương cao") chỉ được 40% điểm. Phân biệt vùng miền và tự hại khớp **đúng dấu** ("treo cờ" ≠
  "treo cổ", "nam kỳ cho Pháp" ≠ "nam kỳ chó"). Điểm harm tính sau bước hạ điểm tường thuật của
  phần kích động, nên "đừng bỏ lỡ" trong quảng cáo không làm giảm điểm. Các nhãn cần hiểu ngữ
  nghĩa (tin sai, bịa đặt, quấy rối, thù ghét, bạo lực ghê rợn, phê bình, bản tin) chỉ do Jev gán.
- Tín hiệu ngữ cảnh chỉ cộng điểm khi đã có nhóm hành động: lời kêu gọi/hiệu triệu, dấu hiệu
  chuẩn bị vũ khí/công cụ, thời điểm, địa điểm, mục tiêu là lực lượng/cơ quan cụ thể.
- Ngữ cảnh tường thuật/cảnh báo (tin giả, điều tra, lên án, cảnh báo) bị **hạ điểm** và đánh
  dấu `context="reporting"`; câu phủ định hành vi cũng bị trừ điểm. Nhờ vậy bài phân tích về
  hành vi không bị chấm như lời kêu gọi thật.
- Trích xuất URL, số điện thoại, số tài khoản, `@mention`, **link mời nhóm** `t.me/+...`,
  link preview. Thêm tín hiệu đặc thù Telegram: bài **forward** từ nguồn khác, ảnh/video.
- Chuẩn hóa chữ thường + **bỏ dấu**, nên bắt được cả nội dung viết không dấu (`keu goi`, `dap pha`).
- Từ khoá khớp theo **ranh giới từ** (`(?<!\w)...(?!\w)`), nên `ib` không còn khớp trong
  "herm**ib**ooks", `stk` không khớp trong chuỗi base64, `công an` không khớp trong
  "phân công anh ta". Số tài khoản phải đứng tách khỏi dấu chấm/phẩy nên số tiền
  (`1.500.000`) không bị nhận nhầm.
- Điểm 0–100 → ba mức: `Normal` (“Thông thường”, <25), `Suspicious` (“Cần xem xét”, 25–59),
  `High-risk` (“Rủi ro cao”, ≥60); nhóm chính là nhóm (kích động hoặc harm-v6) có điểm cao nhất. Kết quả kèm
  `evidence`, `requires_review`, `context` và phiên bản rubric. `incitement_score` là khoá chuẩn; các khoá `scam_*` là bí danh đã deprecated. Khoá cũ `scam_score` /
  `scam_category_vi` vẫn được ghi để SQLite/dashboard cũ đọc được, nhưng ý nghĩa là **mức
  kêu gọi**, không phải mức lừa đảo. Điểm chỉ là **tín hiệu hỗ trợ rà soát**.

## Phạm vi và giới hạn

- Chỉ dữ liệu công khai mà bạn có quyền xử lý; không tự động báo cáo, không gửi cảnh báo và
  không kết luận thay cơ quan có thẩm quyền.
- Máy chỉ xếp hạng và trích `evidence`; mọi kết quả có `requires_review`. Người có thẩm quyền
  duyệt và có thể sửa/ghi đè quyết định khi xử lý.
- Phân biệt phê bình hợp pháp (`criticism`) với kêu gọi hành động; nội dung tường thuật/cảnh
  báo bị hạ điểm và gắn `context="reporting"`, không bị coi là kêu gọi.
- Lịch sử phân loại (batch, rubric, model, thời điểm) được lưu để audit; `--recheck` tạo bản
  ghi mới thay vì ghi đè kết quả cũ.

## Kết quả lịch sử (chạy thật 2026-10-11, trước khi sắp xếp thư mục)

Các ví dụ đã đổi sang cú pháp dispatcher mới để dễ tra cứu; số liệu bên dưới là mốc
cũ, không phải tuyên bố đã chạy lại CLI hay kiểm chứng live sau lần tổ chức này. Riêng
dòng `--demo` đã đo lại offline bằng rubric kêu gọi hiện hành (không gọi mạng).

| Lệnh | Kết quả |
|---|---|
| `--demo` | 17 bài, rubric kêu gọi hiện hành → 8 Normal / 4 Suspicious / 5 High-risk (9/17 = 52.9% cần rà soát); bản lịch sử trước đổi trọng tâm là 7/8/2 |
| `--channel durov --limit 25` | 25 bài thật (2 trang), 10.4M người đăng ký, view 325K–6.87M, 11 bài có media, 6 link preview → group `@durov` **11/100 Normal** |
| `--channel baomoi --channel tintucvtv --limit 20` | 40 bài thật tiếng Việt (20 + 20) → `@baomoi` **11/100**, `@tintucvtv` **2/100** (đều Normal) |
| `--channel vnexpress` | báo lỗi rõ ràng (kênh không có bản xem trước công khai) |
| `--report posts_tg.json` / `--report posts_api.json` | in lại báo cáo + tự tính mục [5] (JSON cũ không có `groups` vẫn chạy) |
| `--user durov --user BotFather --user vitalikbuterin --user pythonchat --user khong_ton_tai_xyz_999` | phân loại đúng **Kênh / Bot / Người dùng / Nhóm / không tra được**; `@durov` 10 397 039 người đăng ký + ✔ đã xác minh, `@BotFather` 7 560 507 người dùng/tháng, `@pythonchat` 107 thành viên |
| `--keyword "chiến sự"` (bản API) | tìm được 7 username chat liên quan, ví dụ `@aiquochientrang`, `@bantronchiensu`, `@tintucchiensu247` |
| `--channel aiquochientrang --keyword "chiến sự"` | 5 bài lấy về + 7 username; `@aiquochientrang` gộp 3 vai trò (link t.me, bài đăng trong kênh, kết quả tìm chat) |
| [`python3 main.py search --keyword "chiến sự" --json nhom1.json`](<../main.py>) | 1000 bài → `@aiquochientrang`; thêm `--text-only` → 0 username (không bài nào nhắc t.me) |
| [`.venv-api/bin/python main.py search --keyword "hathanh"`](<../main.py>) | 10 username kèm tên/loại: `@hathanh` Thanh Hà, `@hathanhtrading` Hà Thành Trading (Kênh, 213 người đăng ký), `@hathanhgrbot` (Bot)… |
| [`python3 main.py profile durov pythonchat`](<../main.py>) (web) | tải được ảnh thật (`durov.jpg` 10 425 byte, `pythonchat.jpg` 15 472 byte); hiện không in dòng số điện thoại khi không thu thập |
| [`.venv-api/bin/python main.py profile BotFather sizedevchill hathanh --api`](<../main.py>) (kiểm chứng cũ, trước khi dữ liệu nhạy cảm chuyển sang opt-in) | BotFather: 12 lệnh bot; từng hiển thị số điện thoại/truy cập lần cuối. Hiện các trường này cần thêm `--sensitive-profile` và cơ sở pháp lý |
| [`.venv-api/bin/python main.py profile BOSSDZAIGK88 --api --limit 0`](<../main.py>) (kiểm chứng cũ, trước khi dữ liệu nhạy cảm chuyển sang opt-in) | từng hiển thị 1 nhóm/kênh dùng chung; hiện cần thêm `--sensitive-profile` và cơ sở pháp lý để thu thập nhóm chung |
| `python3 -m unittest discover -s tests` | **50 test PASS** (cả system Python lẫn [`.venv-api/bin/python`](<../.venv-api/bin/python>)) |
| [`python3 main.py profile durov @BotFather pythonchat vitalikbuterin`](<../main.py>) | Kênh ✔ / Bot / Nhóm 107 / Người dùng — phân loại đúng |

## Chạy test


**Cấu hình phiên & thu thập theo nguồn (dashboard):** Cài đặt → *Cấu hình phiên Telegram* nhận
`api_id`/`api_hash`, ghi `json_folder/tg_api.json` (0600) đúng file CLI đọc; đăng nhập/OTP vẫn
qua CLI. Trang *Thu thập dữ liệu*: tìm nguồn theo từ khoá (tác vụ `search`, đọc từ bảng
`search_results`), tick nhiều nguồn, đặt số tin tối đa chung hoặc riêng từng nguồn, rồi thu thập —
mỗi nguồn một tác vụ `collect` với `--jev` luôn bật và ngân sách `min(1000, số tin)` request.
Xem [hướng dẫn dashboard](<DASHBOARD.md>).
Backend đã thêm test cho rubric kêu gọi; suite hiện tại có **495 test** (venv API đạt toàn bộ,
Python hệ thống bỏ qua 9 test cần Telethon/thị giác). Mốc lịch sử **467 test** trong venv API đều đạt; Python hệ thống chạy cùng suite và bỏ qua 1 test cần
Telethon. Khi đó có thêm 83 test cho ảnh/OCR/video/collector/dashboard: 31 OCR, 23 image
pipeline, 9 video OCR/migration, 16 collector OCR và các test HTTP dashboard (kể cả ca argv
thật qua parser `image`). Các contract UI kiểm cả 10 màn hình, allowlist/bounds của form,
OCR/partial consent, escaping, lỗi API và polling.
Không gọi API có phí hoặc ghi DB/session thật; có smoke worker thực tế trên DB tạm,
chạy CLI demo offline → SQLite. Xem [dashboard QA và giới hạn Taste](<DASHBOARD_QA.md>).

```bash
python3 -m unittest discover -s tests -v      # không cần mạng, không cần Telethon
.venv-api/bin/python -m unittest discover -s tests -v
```

Mốc sau thêm tải video theo link, **trước tích hợp Jev vào collector**: **284 test thành công**
trong venv API; Python hệ thống chạy cùng 284 test với 1 test cần Telethon được bỏ qua.
Đây là số liệu lịch sử, không phải tổng suite sau tích hợp mới. Trong đó [19 test bố cục](<../tests/test_layout.py>)
kiểm tra launcher (hiện gồm 13 CLI), import động, thư mục làm việc khác, mặc định DB/JSON/ảnh/
phiên đăng nhập và cách giữ nguyên đường dẫn tuỳ chỉnh. Các test không gọi API có phí.
[85 test video](<../tests/test_video_pipeline.py>) bao gồm FFmpeg/Whisper/vision giả lập,
HTTP loopback cục bộ, migration v1/v2 → v3, cache/partial/error, evidence và bridge.
[41 test tải một video](<../tests/test_telegram_download.py>) kiểm tra link công khai/riêng/topic,
chọn đúng message, private channel ID theo Telethon, file riêng tư/chống ghi đè,
lỗi/hủy/kích thước và phiên đăng nhập giả lập. Không tải Telegram thật trong suite.
Không tải model trong test suite. Smoke FFmpeg + Whisper + Jev thực tế được ghi riêng
ở [hướng dẫn video](<VIDEO.md#7-kiểm-chứng-bản-triển-khai>).

Test khoá lại (mốc lịch sử trước khi đổi trọng tâm): điểm 17 bài demo khớp [`posts_tg.json`](<../json_folder/posts_tg.json>); công thức group tái tạo đúng 8 nhóm
demo + nhóm thật 1000 bài; các báo động giả nổi tiếng không còn; tin tức thật còn
11/1000 bài bị gắn cờ (ngưỡng test ≤15, ≤3 High-risk); bộ đọc HTML tách đúng bài/views/media/link preview; phân loại trang
`t.me/<username>` (kênh/nhóm/bot/người dùng/không tồn tại); chi tiết hồ sơ (`photo_url`,
`save_photo`, dòng số điện thoại/ảnh/nhóm chung/lệnh bot, helper `_status_line` /
`_usernames_of` / `_chat_row`); `--keyword` → `usernames` + `invite_links` và `--report`
đọc lại được. Các kỳ vọng điểm/group này thuộc rubric cũ; rubric kêu gọi hiện hành cho
8 Normal / 4 Suspicious / 5 High-risk trên cùng 17 bài, nên fixture cần tạo lại khi cập
nhật test, còn các test parser/HTML/profile vẫn giữ nguyên.

Các test bổ sung trong [`tests/test_storage.py`](<../tests/test_storage.py>) dùng DB tạm và
nguồn giả lập, không dùng phiên Telegram / DB thật: schema v4, WAL / khóa ngoại / quyền
`0600`, snapshot roundtrip, dedupe / lịch sử điểm, demo tách dữ liệu thật, ID ổn định /
alias / nâng cấp username web, hồ sơ / nhóm chung / kết quả / link mời, tìm kiếm Unicode
an toàn với SQL, rollback, import idempotent không chấm lại, từ chối credential / DB lạ /
schema tương lai, backup kể cả WAL, `--no-db` và tự persist từ các CLI. Tất cả dùng
nguồn giả lập/offline, không phải lần chạy live Telegram hay Jev.

## Hai cách thu thập (chọn 1 hoặc dùng cả hai)

| | [`demo_telegram.py`](<../src/telegram_demo/cli/demo_telegram.py>) | `web` — [`demo_telegram_api.py`](<../src/telegram_demo/cli/demo_telegram_api.py>) |
|---|---|---|
| Kỹ thuật | đọc trang web công khai `t.me/s/<kênh>` | **Telegram API** qua thư viện **Telethon** |
| Cài thêm | không cần gì | `pip install telethon` |
| Đăng nhập | không | có (`--login` một lần) |
| api_id/api_hash | không | **có** (lấy tại my.telegram.org) |
| Kênh công khai | ✅ | ✅ |
| Group kín / kênh riêng tư | ❌ | ✅ (phải là thành viên) |
| Tìm kiếm toàn cục theo từ khóa | ❌ | ✅ |
| Tải ảnh/video | ❌ | ✅ (`--media-dir`) |
| OCR chữ trong ảnh | ❌ | ✅ (`--ocr`, tuỳ chọn) |
| Lượt xem | ✅ | ✅ |
| Forward / reply | ❌ (trang web không có) | ✅ |
| Chế độ bot (không cần SĐT) / `--watch` | ❌ | ✅ |
| Tra cứu `--user` (kênh/nhóm/bot/người dùng) | ✅ (trang `t.me/<username>`) | ✅ (thêm ID, verified, số điện thoại, trạng thái, nhóm chung, group kín) |
| Ảnh đại diện | ✅ (`og:image` → `--photo-dir`) | ✅ (`download_profile_photo`) |
| `--keyword` → liệt kê username liên quan | ✅ (quét bài đã lấy) | ✅ + tìm chat theo từ khoá |

### Ba cách đăng nhập của bản API

| Cách | Cần số điện thoại? | Cần OTP? | Làm được gì |
|---|---|---|---|
| `--login` (tài khoản người dùng) | có | có | đầy đủ: group kín, tìm kiếm toàn cục, tải media |
| `--bot-token` + `--watch` (**tài khoản bot**) | **không** | **không** | theo dõi tin nhắn **mới** trong nhóm bot đã được thêm |
| `--demo` | không | không | chạy thử toàn bộ pipeline bằng dữ liệu mẫu |

**Chế độ bot** — không cần số điện thoại, chỉ cần token từ @BotFather:

```bash
# 1. chat với @BotFather -> /newbot -> nhận token (dạng 123456789:AAH...)
# 2. thêm bot vào group cần theo dõi
python3 main.py api --setup-bot "YOUR_BOT_TOKEN" --api-id "YOUR_API_ID" --api-hash "YOUR_API_HASH"  # kiểm tra + lưu + liệt kê group
python3 main.py api --watch @tennhom --watch-once                        # quét 1 lượt
python3 main.py api --bot-token "YOUR_BOT_TOKEN" --watch @tennhom --interval 30 --cycles 10
```

Sau `--setup-bot`, token được lưu vào [`json_folder/tg_api.json`](<../json_folder/tg_api.json>) nên các lần sau chỉ cần
`--watch @tennhom`. Giới hạn của bot (Telegram quy định, không phải lỗi code): **chỉ nhận
tin nhắn mới** kể từ khi được thêm vào nhóm, **không đọc được lịch sử cũ**, và **không
dùng được** `contacts.Search` — script tự cảnh báo và bỏ qua nếu truyền `--search` ở chế
độ bot. Bot vẫn cần `api_id`/`api_hash`; token không thay thế cặp này.

Các cờ khác của `--watch`: `--cycles N` (dừng sau N tin), `--interval` (giây, dùng cho
`--watch-once`), `--media-dir` (tải media kèm), `--ocr`.

Chạy bản API:

```bash
pip install telethon
python3 main.py api --login                     # đăng nhập 1 lần (hỏi OTP)
python3 main.py api --channel durov --limit 30  # kênh công khai
python3 main.py api --search "đầu tư lợi nhuận" # tìm kiếm toàn cục
python3 main.py api --demo                      # offline, không cần credential
```

Credential truyền qua `--api-id/--api-hash`, biến môi trường `TG_API_ID`/`TG_API_HASH`,
hoặc file [`json_folder/tg_api.json`](<../json_folder/tg_api.json>). **Bot token** qua `--bot-token`, `TG_BOT_TOKEN`,
hoặc khóa `bot_token` trong [`json_folder/tg_api.json`](<../json_folder/tg_api.json>). [`tg_api.json`](<../json_folder/tg_api.json>) và file phiên
**không được commit** (đã có trong [`.gitignore`](<../.gitignore>)).

## Đánh giá mức KÊU GỌI ở mức GROUP (không chỉ từng bài đăng)

Yêu cầu chính khi thu thập lịch sử chat là trả lời câu hỏi *"cả nhóm này có kêu gọi/kích
động hành vi phạm pháp không?"*, nên cả hai bản đều tính **mức cho từng group/kênh**, in ở
mục **[5]** của báo cáo và lưu trong khóa `groups` của file JSON. Ví dụ dưới đây lấy từ dữ
liệu demo hiện hành, chỉ minh hoạ cấu trúc — không phải kết luận về nhóm thật:

```
[5] ĐIỂM RỦI RO THEO GROUP/KÊNH
    🔴 [ 100/100 | High-risk ] Nhóm kêu gọi hành động - Biên Hoà (@kichdong.bienhoa)
        Có lời kêu gọi/kích động hành vi phạm pháp — cần xử lý ngay — 3 bài, điểm TB 96, cao nhất
        100, 3 bài cần rà soát (100%)
        Lý do: 3/3 bài (100%) ở mức cần rà soát; loại hình nổi bật: Kêu gọi bạo lực (2 bài); có bài
               đạt 100/100 (High-risk); điểm trung bình 96/100
```

Công thức điểm group (0–100):

| Thành phần | Trọng số | Ý nghĩa |
|---|---|---|
| Điểm trung bình các bài | 60% | mức độ nặng trung bình của cả nhóm |
| Mật độ bài cần rà soát | tối đa 25 | tỷ lệ Suspicious + High-risk trên tổng số bài |
| Độ tập trung loại hình | tối đa 10 | cùng một nhóm hành vi kêu gọi lặp lại nhiều lần (mẫu số = **tổng số bài**) |
| Bài nặng nhất | tối đa 15 | bằng chứng nặng nhất trong nhóm |

Kèm theo **lý do** (bao nhiêu bài bị gắn cờ, nhóm hành vi nổi bật, có spam lặp nội dung
không) và `verdict`: *Có lời kêu gọi/kích động hành vi phạm pháp — cần xử lý ngay* /
*Cần xem xét: có dấu hiệu kêu gọi hành vi phạm pháp* / *Chưa thấy dấu hiệu kêu gọi hành vi
phạm pháp*. Trong JSON còn có `levels`, `categories`, `flagged_ratio`, `repeat_top_text` (số
nội dung khác nhau bị lặp ≥3 lần). Thứ tự `groups` là giảm dần theo `group_score`.

Ghi chú về chữ "bài"/"tin": bản web dùng "bài", bản API/[`nhom1.json`](<../json_folder/nhom1.json>) dùng "tin" — đúng
theo dữ liệu lịch sử đã lưu, đổi được qua tham số `noun`.

### Credential được lưu tự động sau khi đăng nhập

Sau khi `--login` thành công, script **tự ghi `api_id`/`api_hash` vào [`json_folder/tg_api.json`](<../json_folder/tg_api.json>)**
(quyền 600), nên các lệnh sau không phải nhập lại. Nếu chưa từng đăng nhập, có thể tự tạo
[`json_folder/tg_api.json`](<../json_folder/tg_api.json>):

```json
{"api_id": 1234567, "api_hash": "0123456789abcdef0123456789abcdef"}
```

`api_id`/`api_hash` định danh **ứng dụng**, không phải tài khoản Telegram. Dùng cặp
credential ứng dụng của chính bạn; không coi việc đổi chúng là cách thu hồi một phiên bị lộ.

### Phiên lưu ở đâu, và phân biệt BOT với TÀI KHOẢN NGƯỜI DÙNG

`--session <tên>` đặt tên phiên; tên ngắn được lưu trong thư mục [`sessions/`](<../sessions/>) ở gốc project.
Đường dẫn có thư mục (hoặc tuyệt đối) do bạn truyền được giữ nguyên, tương đối với cwd nếu chưa tuyệt đối. Ghi tên ngắn (`tk-phu`)
thì script ghép tiền tố thành `tg_session_tk-phu`; ghi tên đầy đủ (`tg_session_tk-phu`) thì
dùng nguyên tên (không ghép thành `tg_session_tg_session_tk-phu`):

| Loại phiên | Tên file | Đọc lịch sử? | Lệnh tạo |
|---|---|---|---|
| Người dùng | [`sessions/tg_session.session`](<../sessions/tg_session.session>) hoặc `sessions/tg_session_<tên>.session` | ✅ | `--login` |
| Bot | `sessions/tg_bot_session.session` hoặc `sessions/tg_bot_<tên>.session` | ❌ | `--login-bot --bot-token "YOUR_BOT_TOKEN"` |

**Quan trọng:** nếu file phiên **đã tồn tại**, script sẽ **tái sử dụng** và không hỏi đăng
nhập nữa — kể cả khi bạn gõ `--login`. Vì vậy nếu bạn từng đăng nhập bằng bot rồi muốn
chuyển sang tài khoản người dùng, nên **chọn tên phiên mới** để không phá phiên cũ:

```bash
.venv-api/bin/python main.py api --login --session nguoi-dung-moi \
    --api-id "YOUR_API_ID" --api-hash "YOUR_API_HASH"                # hỏi SĐT + OTP → tạo phiên người dùng
```

Khi tái sử dụng phiên, script luôn in rõ loại phiên (`BOT` hay `TÀI KHOẢN NGƯỜI DÙNG`).

**Bảo mật:** file `.session` chứa `auth_key` — ai có file là **chiếm được tài khoản**.
Project đặt `chmod 600` cho [`json_folder/tg_api.json`](<../json_folder/tg_api.json>) và các file phiên, và đã [`.gitignore`](<../.gitignore>) chúng.
Kiểm tra quyền cục bộ (phải là `-rw-------`):

```bash
ls -l sessions/*.session json_folder/tg_api.json
```

## Tìm group kín: `groups`

Group kín không có username thì Telegram không cho vào chỉ mục tìm kiếm, nên cách thực tế
là: kênh công khai (quảng cáo) → bóc link mời `t.me/+abc` → join → đọc lịch sử. Script chia
3 bước tách rời:

```bash
python3 main.py groups --discover --channel @kenh_cong_khai --limit 500 --out found.json
python3 main.py groups --discover --search "đầu tư lợi nhuận" --out found.json
python3 main.py groups --discover --in-my-chats --out found.json
python3 main.py groups --join --in found.json --max-join 5 --delay 20
python3 main.py groups --crawl --in found.json --limit 1000 --out groups.json
```

⚠️ Join nhiều group lạ có thể khiến Telegram **hạn chế hoặc khoá tài khoản**. Mặc định
script rất dè dặt: tối đa **5 link**, nghỉ **20 giây** mỗi lần, dừng ngay khi gặp
`FloodWaitError`. Nên dùng tài khoản phụ. Bước `--discover` không tự join, nhưng vẫn gọi Telegram và lưu dữ liệu nhạy cảm; chỉ thu thập trong phạm vi được phép.
Hỗ trợ cả link mời mới (`t.me/+hash`) và cũ (`t.me/joinchat/hash`).

## Giới hạn & hướng mở rộng

- Trang `/s/` chỉ có ~20 bài mỗi trang và **chỉ kênh công khai**; group riêng tư hoặc kênh
  tắt preview thì không lấy được (script báo lỗi rõ ràng, không sập).
- Tìm kiếm toàn cục, group kín, tải media, OCR, `--watch` đã có ở backend API.
  **Ảnh → OCR** và **video → Whisper + OCR frame** có pipeline/evidence riêng, không
  tự bật khi thu thập hoặc ghi đè `pipeline_status` lịch sử. Hiểu cảnh cần model thị giác
  được cấu hình; OCR không thay vision. Xem [IMAGE_OCR](<IMAGE_OCR.md>).
- Điểm số là heuristic theo từ khoá và ngữ cảnh, nên vẫn có thể bỏ sót hoặc gắn cờ nhầm;
  luôn đọc `signals`, `evidence`, `context` và `requires_review` để rà soát thủ công.
  Mốc lịch sử trước khi đổi trọng tâm: chấm lại 1000 bài của
  [`nhom1.json`](<../json_folder/nhom1.json>) bằng bộ từ khoá cũ còn 1 bài (id 157495,
  30 điểm Suspicious do `công an` + link + forward); rubric kêu gọi chỉ cộng điểm mục tiêu
  khi đã có nhóm hành động nên con số này không còn đại diện.
- [`nhom1.json`](<../json_folder/nhom1.json>) là dữ liệu **lịch sử**: `analysis`/`groups` trong đó được tính bằng bộ từ
  khoá cũ và rubric lừa đảo trước đây, nên chấm lại sẽ ra số khác. [`posts_tg.json`](<../json_folder/posts_tg.json>)
  cũng giữ `analysis` lịch sử; rubric kêu gọi hiện hành cho 8 Normal / 4 Suspicious /
  5 High-risk trên cùng 17 bài, nên fixture cần được tạo lại khi cập nhật test.

## Tài liệu liên quan

- [Tổng quan và bắt đầu nhanh](<../README.md>).
- [Điểm vào CLI chung](<../main.py>) và [các đường dẫn mặc định](<../src/telegram_demo/paths.py>).

## Cảnh báo

Cảnh báo chủ động mặc định **tắt**. Bật tại **Cài đặt → Cảnh báo** (admin),
hoặc dùng CLI. Hai kênh độc lập: Telegram Bot API (bot token, một hay nhiều
chat ID) và email SMTP (STARTTLS hoặc SSL; không hỗ trợ SMTP không mã hoá).
Không cần thêm thư viện Python.

```sh
python3 main.py alerts config set telegram_enabled true
python3 main.py alerts config set chat_ids '["-1001234567890"]'
python3 main.py alerts config set-secret bot_token
python3 main.py alerts config set min_score 60
python3 main.py alerts config set enabled true
python3 main.py alerts run --db data/telegram.sqlite3 --once
python3 main.py alerts run --db data/telegram.sqlite3 --db data/other.sqlite3
python3 main.py alerts status
python3 main.py alerts test
```

`config set-secret bot_token|smtp_password` hỏi bằng `getpass`, không đưa bí mật
vào argv. `config show` và `status` chỉ trả cấu hình không bí mật, trạng thái đã
đặt khóa, mốc đọc và mã lỗi gửi. Các khóa SMTP: `email_enabled`, `smtp_host`,
`smtp_port` (587 mặc định), `smtp_security` (`starttls` hoặc `ssl`), `smtp_user`,
`smtp_from`, `recipients` (mảng JSON). Ví dụ:

```sh
python3 main.py alerts config set smtp_host smtp.example.com
python3 main.py alerts config set smtp_from alerts@example.com
python3 main.py alerts config set recipients '["reviewer@example.com"]'
python3 main.py alerts config set-secret smtp_password
python3 main.py alerts config set email_enabled true
```

Cấu hình nằm trong khối `alerts` của `json_folder/dashboard_secrets.json`
(plaintext, mode 0600, git-ignored), giữ nguyên cấu hình Jev/thị giác.
Bot token và mật khẩu SMTP không được trả về trình duyệt, status hay audit.
Chuỗi rỗng qua CLI xóa bí mật đã lưu; ô bí mật trống trong dashboard giữ giá trị cũ.

Mỗi database khởi tạo mốc ở ID tin mới nhất trong lần quét đầu khi bật cảnh báo:
**không gửi backlog đã có trước mốc**. Mặc định xét mọi nguồn của database đã chọn,
kể cả nguồn không có lượt theo dõi dài hạn. `run` không có `--db` chọn các DB
thu thập trong `data/`; thêm `--db` nhiều lần để giới hạn. Có thể chủ động đặt
lại mốc bằng `python3 main.py alerts init-cursor --db data/telegram.sqlite3`.
Mốc theo thời điểm thu thập, nên tin cũ trên Telegram nhưng mới thu về sau mốc
vẫn được xét. Jev/phân tích bổ sung sau đó vẫn được xét cho các tin sau mốc.

Điều kiện dùng đúng hàng đợi **Duyệt → Chờ duyệt**: chưa có phiếu duyệt, có
heuristic `is_flagged` hoặc nhãn Jev mới nhất thuộc `FLAGGED_LABELS`. Sau đó cần
điểm heuristic ≥ `min_score` (60 mặc định), hoặc nhãn Jev thuộc `FLAGGED_LABELS`
bất kể điểm. `call_to_protest` không tự thuộc nhóm cần gắn cờ.
`source_ids` là mảng ID nguồn nội bộ, mặc định `[]` = tất cả.

Nội dung mặc định chỉ có nguồn, link t.me (hoặc `#message ID`), thời gian đăng,
điểm/mức, tên nhóm tiếng Việt, nhãn Jev nếu có, và gợi ý **mở tab Duyệt**.
Không gửi văn bản tin; `include_snippet=true` mới thêm tối đa 120 ký tự.
Dữ liệu tối thiểu này vẫn được gửi tới **Telegram/nhà cung cấp email bên thứ ba**;
nên dùng chat/nhóm riêng tư và giới hạn người nhận.

`cooldown_seconds=600` gom các tin tiếp theo cùng nguồn thành một thông báo
“N tin mới cần xem tại nguồn” sau khoảng chờ. `hourly_cap=30` giới hạn số thông
báo logic trong cửa sổ 60 phút, chung mọi database; một thông báo được gửi tới
mọi đích đã bật. Phần vượt giới hạn được giữ bền và gộp thành một tổng kết khi
có chỗ trống. Retry chỉ gửi lại những đích thất bại, backoff 30/60/120/240 giây,
tối đa 5 lần thử; lỗi chỉ lưu mã `delivery_failed`/`delivery_interrupted`.

Trạng thái, queue, dedup `(database, message_row_id)` và nhật ký nằm trong
`data/dashboard.sqlite3` (0600), tách khỏi DB thu thập chỉ được mở read-only.
`watch run` và engine dashboard đang giữ watch lock chạy dispatcher khoảng
30 giây/lần. Standalone `alerts run` dùng khóa riêng
`data/dashboard.sqlite3.alerts-lock`; chỉ một dispatcher gửi tại một thời điểm.
Ctrl+C/SIGTERM dừng vòng lặp. Đừng xóa file khóa khi runner đang hoạt động.
Nhà cung cấp không có khóa idempotency: nếu tiến trình chết sau khi nhà cung cấp
nhận tin nhưng trước khi lưu receipt, một lần retry có thể gửi trùng.
`alerts test` gửi thông báo thử ngay cả khi công tắc tổng đang tắt, vẫn theo giới
hạn giờ; không gửi nội dung tin thật.

### Vision: retry và phân tích lại ảnh

Vision dùng chung cho ảnh và video: mỗi khung hình được thử tối đa 3 lần khi lỗi
kết nối/DNS, timeout, HTTP 408/429/500/502/503/504. Chờ tăng dần (khoảng 2 rồi
6 giây, có jitter), tôn trọng `Retry-After` dạng số giây hoặc HTTP-date (tối đa
60 giây mỗi khoảng do nhà cung cấp yêu cầu). Tổng thời gian chờ retry không quá
120 giây mỗi khung; thời gian xử lý mỗi HTTP request tính riêng. Constructor
`VisionClient(max_attempts=1..6)` cho phép điều chỉnh; mỗi lần retry có thể phát
sinh thêm chi phí. Không retry lỗi cấu hình, input, phản hồi không hợp lệ, vượt
giới hạn phản hồi, hoặc các HTTP khác, kể cả 400/401/403/404.

`image analyze` và `video analyze` nhận `--vision-timeout` mặc định **90 giây**,
tối đa **300 giây**, độc lập với `--timeout` của OCR ảnh/FFmpeg video và
`--ocr-timeout` của OCR video. Dashboard truyền `--vision-timeout 90` khi bật
vision. Mã lỗi mới: `vision_timeout`, `rate_limited` (429),
`provider_unavailable` (408 hoặc 5xx); `network_error` dành cho kết nối/DNS,
`http_error` cho HTTP còn lại. Các mã cũ vẫn đọc được. `vision_json.reason` và
`vision_json.diagnostics` lưu mã lỗi, `attempts`, `http_status` nguyên nếu có,
và `retry_after` thực tế dùng nếu có. Không lưu body của phản hồi HTTP lỗi,
API key hay ảnh trong chẩn đoán. Các khung đã xử lý thành công vẫn được giữ.

```bash
python3 main.py image --db data/telegram.sqlite3 reanalyze 39 --allow-remote
python3 main.py image --db data/telegram.sqlite3 reanalyze 39 \
  --vision --vision-provider gemini --vision-model gemini-3.1-flash-lite \
  --vision-timeout 90 --allow-remote
python3 main.py image --db data/telegram.sqlite3 reanalyze 39 --no-reuse-ocr
python3 main.py image --db data/telegram.sqlite3 reanalyze-failed --limit 20 --allow-remote
```

`reanalyze` kiểm tra ảnh gốc đã giữ trong thư mục artifact của bản phân tích:
file phải còn tồn tại, không qua symlink và SHA-256 phải trùng. Lỗi
`original_missing` giải thích khi không thể dùng ảnh gốc; không tải thay bằng ảnh
khác. Luôn tạo **row mới**, giữ `message_row_id`, cấu hình đã lưu và
`options.reanalysis_of`; không sửa row lịch sử. Mặc định dùng lại OCR thành công
khi chạy vision (`ocr.reused_from`); `--no-reuse-ocr` buộc chạy OCR lại. Với bản
chưa yêu cầu vision, chạy lại OCR; thêm `--vision` để bật thị giác. Các cờ vision
cho phép đổi model/provider/endpoint; gửi tới endpoint từ xa luôn cần
`--allow-remote`, kể cả khi bản cũ đã có consent.

`reanalyze-failed` chọn tối đa 20 bản lỗi/partial thị giác tạm thời gần nhất
(`vision_timeout`, `network_error`, `rate_limited`, `provider_unavailable`,
`http_error`), gộp theo SHA-256/phần ảnh của tin nhắn và bỏ bản đã có phân tích
mới hơn thành công. Chạy tuần tự, nghỉ 4 giây giữa các ảnh, 15 giây sau lỗi
`rate_limited`; dừng khi gặp lỗi không tạm thời, gồm cấu hình/credentials/consent
hoặc HTTP không được retry. Cuối lượt in số được chọn, thành công, lỗi và cờ
`stopped`. Ảnh gốc không còn cũng dừng lượt để người vận hành kiểm tra.

Video hiện giữ khung hình/âm thanh trích xuất, **chưa giữ bản sao video gốc bất
biến có kiểm tra hash** như ảnh. Vì vậy chưa có `video reanalyze`; chạy lại
`video analyze PATH` khi còn video nguồn. Retry và timeout riêng vẫn áp dụng
cho từng khung hình video.

`python main.py spread origins --db data/collection.sqlite3 --session TEN_PHIEN --limit 50`
tra nguồn gốc chuyển tiếp bằng cách đọc lại tối đa ba tin đã lưu cho mỗi nguồn,
không tham gia nhóm/kênh; lưu tên, username công khai và số người theo dõi nếu
Telegram cung cấp. Nguồn không đọc được được đếm riêng, không coi là riêng tư.
Có thể thêm `--json`; giới hạn từ 1 đến 200. Telegram không cho tài khoản không
phải quản trị viên liệt kê ai đã chuyển tiếp một bài (`CHAT_ADMIN_REQUIRED`);
để tìm theo hướng đó, dùng **Tìm nơi khác có tin này** (`spread search`).
