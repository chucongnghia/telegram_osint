// Nội dung báo cáo (tách khỏi phần dựng docx). Cú pháp nội dòng: **đậm**, `mã`.
const DEMO = ' (dữ liệu minh hoạ, giả lập)';

const groups = [
  { key: 'A', name: 'Thu thập và khám phá nguồn' },
  { key: 'B', name: 'Phân tích nội dung' },
  { key: 'C', name: 'Trinh sát mạng lưới lan truyền' },
  { key: 'D', name: 'Rà soát, hồ sơ và đầu ra nghiệp vụ' },
  { key: 'E', name: 'Tra cứu, vận hành và quản trị' },
];

const features = [
  // ───────────── NHÓM A ─────────────
  {
    g: 'A', title: 'Tìm nguồn theo từ khoá', where: 'Thu thập dữ liệu › Tìm nguồn; lệnh search',
    figs: [['collection.png', 'Trang Thu thập dữ liệu: tìm nguồn theo từ khoá (kèm nút tìm thêm trên Telegago, Lyzem) và danh sách kết quả, gồm cả các hàng gợi ý “tương tự”']],
    meaning: [
      'Khi bắt đầu một chủ đề rà soát, người làm nghiệp vụ thường chưa biết những kênh, nhóm nào đang đăng nội dung liên quan. Chức năng này là điểm vào của quy trình: từ một vài từ khoá mô tả chủ đề, hệ thống liệt kê các username (kênh, nhóm, bot, tài khoản) có khả năng liên quan để người dùng chọn đưa vào danh sách thu thập.',
    ],
    use: [
      'Danh sách nguồn ứng viên (username, tên hiển thị, loại kênh/nhóm/bot/người dùng), xếp theo mức liên quan với từ khoá.',
      'Kết quả mỗi lượt tìm được lưu thành một **lượt chạy** trong SQLite, có thể xem lại hoặc xuất JSON.',
      'Trên dashboard chỉ hiện các nguồn **mới** (chưa có tin trong CSDL), giúp tập trung vào phần chưa được thu thập.',
      'Hai nút **Tìm thêm trên Telegago** và **Tìm thêm trên Lyzem** mở công cụ tìm kiếm Telegram của bên thứ ba với cùng từ khoá trong một thẻ mới, để mở rộng tìm kiếm ra ngoài phạm vi Telegram API. Telegago tìm trong chỉ mục Google của các trang t.me; Lyzem có chỉ mục riêng gồm kênh, nhóm, bài đăng và bài telegra.ph. Kết quả không được nhập tự động; người dùng tự chọn nguồn để thêm.',
    ],
    steps: [
      'Mở trang **Thu thập dữ liệu**, khung **Tìm nguồn theo từ khóa**.',
      'Nhập từ khoá (ví dụ “tin nóng”) rồi bấm **Tìm nguồn**; hệ thống tạo một tác vụ nền và hiển thị kết quả khi xong.',
      'Đánh dấu các nguồn phù hợp rồi bấm **Thêm nguồn đã chọn** để đưa vào danh sách thu thập.',
    ],
    cli: [
      'python3 main.py search --keyword "tin nóng" --channel tin_nong_24h_demo --top 20',
      'python3 main.py search --api --keyword "tin nóng" --session tk-phu --text-only',
    ],
    notes: [
      'Khớp từ khoá dễ cho kết quả “trùng oan”. Có thể dùng `--text-only` để chỉ xét nội dung bài, hoặc mặc định khớp theo ranh giới từ (không dùng `--loose`).',
      'Tìm kiếm qua Telegram API bị giới hạn số lượt và chỉ thấy nội dung mà phiên đăng nhập được phép thấy.',
      'Kết quả chỉ là **gợi ý nguồn** và không nói lên điều gì về tính chất của nguồn đó.',
      'Telegago và Lyzem là dịch vụ bên ngoài: từ khoá được gửi tới họ khi mở trang, độ phủ và độ mới của chỉ mục do họ quyết định.',
    ],
  },
  {
    g: 'A', title: 'Tìm kênh tương tự và nhóm thảo luận liên kết', where: 'Thu thập dữ liệu › Tìm group của kênh đã chọn; lệnh api',
    figs: [],
        meaning: [
      'Các nguồn đăng nội dung giống nhau thường không đứng riêng lẻ. Từ một kênh “hạt giống”, hệ thống mở rộng theo hai hướng: (1) các kênh mà chính Telegram gợi ý là **tương tự**, (2) **nhóm thảo luận** (linked group) gắn với kênh, nơi người theo dõi bình luận và thường xuất hiện lời kêu gọi cụ thể hơn.',
    ],
    use: [
      'Tìm kênh tương tự chỉ chạy bằng dòng lệnh (`--similar-channels-only`); nút tương ứng đã được bỏ khỏi dashboard. Danh sách lưu như một lượt tìm kiếm có nhãn “tương tự <kênh gốc>”, các hàng này vẫn hiện trong bảng kết quả tìm nguồn ({fig:collection.png}).',
      'Nhóm thảo luận của kênh được ghi danh để thu thập cùng kênh, hoặc thu thập luôn với `--include-linked-groups`.',
    ],
    steps: [
      'Trong bảng kết quả ở trang **Thu thập dữ liệu**, chọn một hoặc nhiều kênh đã có.',
      'Bấm **Tìm group của kênh đã chọn**. Hệ thống tạo tác vụ nền `linked_groups`, theo dõi được ở **Nhật ký tác vụ**.',
      'Khi tác vụ xong, các nhóm thảo luận hiện trong bảng kết quả. Chọn nhóm cần thiết rồi **Thêm nguồn đã chọn**. Muốn tìm kênh tương tự, chạy lệnh ở dưới.',
    ],
    cli: [
      'python3 main.py api --channel @tin_nong_24h_demo --similar-channels-only --session tk-phu',
      'python3 main.py api --channel @tin_nong_24h_demo --linked-groups-only --session tk-phu',
    ],
    notes: [
      'Cần phiên Telegram API đã đăng nhập. Số gợi ý trả về có thể bị Telegram giới hạn tuỳ loại tài khoản.',
      'Gợi ý “tương tự” do Telegram tính dựa trên hành vi người dùng chung. Đây **không phải bằng chứng** hai kênh có liên hệ về tổ chức.',
    ],
  },
  {
    g: 'A', title: 'Thu thập bài đăng (web không đăng nhập và Telegram API)', where: 'Thu thập dữ liệu › Nguồn đã chọn; lệnh web, api, download',
    figs: [['collection_selected.png', 'Danh sách nguồn đã chọn, sẵn sàng thu thập theo khoảng thời gian và giới hạn số bài']],
    meaning: [
      'Đây là chức năng nền tảng: lấy bài đăng từ các nguồn đã chọn về CSDL cục bộ để mọi phân tích sau đó làm việc trên một bản lưu ổn định, có thời điểm thu thập rõ ràng. Hệ thống có hai bộ thu thập. Bộ **web** đọc trang công khai t.me/s/<kênh> và không cần tài khoản. Bộ **API** dùng Telethon với một phiên đăng nhập hợp lệ, đọc được cả nhóm mà tài khoản đã tham gia.',
    ],
    use: [
      'Bản ghi tin nhắn gồm nội dung, thời điểm, lượt xem, thông tin chuyển tiếp và liên kết media, cùng **lượt chạy** ghi lại tham số thu thập.',
      'Hồ sơ nguồn: mô tả (“about”) và số người theo dõi, lưu theo thời gian để phục vụ chức năng C5, C6. Có thể tắt bằng `--no-source-profile`.',
      'Tuỳ chọn tải ảnh/video về thư mục media (`--media-dir`) và OCR ngay (`--ocr`). Lệnh `download` (và khung **Tải ảnh/video từ Telegram** ở trang Ảnh và OCR và trang Phân tích video) tải ảnh hoặc video theo link bài đăng; tuỳ chọn tải cả **album** của bài (tối đa 10 ảnh/video).',
    ],
    steps: [
      'Chọn nguồn trong danh sách nguồn đã chọn ({fig:collection_selected.png}).',
      'Đặt khoảng thời gian **Từ ngày/Đến ngày** và số bài tối đa mỗi nguồn.',
      'Chọn bộ thu thập (web hoặc API kèm phiên) rồi bấm thu thập. Tiến độ hiện ở **Nhật ký tác vụ**, kết quả xuất hiện ở trang **Tin nhắn**.',
    ],
    cli: [
      'python3 main.py web --channel tin_nong_24h_demo --since 2026-12-01 --until 2026-12-14 --limit 200',
      'python3 main.py api --channel @goc_nhin_tre_demo --session tk-phu --limit 100 \\',
      '    --media-dir media/telegram_downloads --ocr',
      'python3 main.py download https://t.me/loa_phuong_demo/910 --session tk-phu',
      'python3 main.py download https://t.me/loa_phuong_demo/910 --album --session tk-phu   # cả album',
    ],
    notes: [
      'Bộ web chỉ đọc được kênh công khai có trang xem trước; nhóm và kênh bị tắt xem trước phải dùng API.',
      'Phân loại Jev khi thu thập là **tuỳ chọn, có phí** (`--jev`). Nên chạy `--jev-dry-run` trước để xem số lượng sẽ gửi.',
      'Hệ thống chỉ thu thập những gì tài khoản được phép xem, không vượt quyền truy cập.',
    ],
  },
  {
    g: 'A', title: 'Khám phá và đọc nhóm kín', where: 'lệnh groups (chỉ có ở dòng lệnh)',
    figs: [],
    meaning: [
      'Một phần nội dung chỉ lưu hành trong nhóm cần link mời. Link mời thường được chia sẻ công khai trong các kênh. Chức năng này chia việc làm ba bước tách rời, để người vận hành kiểm soát và cân nhắc từng bước.',
    ],
    use: [
      '**B1** (`--discover`): quét link mời (t.me/+…, t.me/joinchat/…) trong kênh công khai, kết quả tìm kiếm hoặc chat đã tham gia.',
      '**B2** (`--join`): tham gia các link đã tìm, có giới hạn số lượng (`--max-join`, mặc định 5) và khoảng nghỉ (`--delay`, mặc định 20 giây).',
      '**B3** (`--crawl`): đọc lịch sử các nhóm đã tham gia và lưu vào SQLite như nguồn thông thường.',
    ],
    steps: [
      'Chạy B1 và ghi kết quả ra JSON, rồi rà danh sách link mời.',
      'Chỉ chạy B2 với những nhóm có cơ sở nghiệp vụ và pháp lý rõ ràng.',
      'Chạy B3 để đọc lịch sử. Từ đây nhóm được phân tích như mọi nguồn khác.',
    ],
    cli: [
      'python3 main.py groups --discover --channel @tin_nong_24h_demo --out invites.json',
      'python3 main.py groups --join --in invites.json --max-join 3 --delay 30 --session tk-phu',
      'python3 main.py groups --crawl --in invites.json --session tk-phu',
    ],
    notes: [
      'Việc tham gia nhóm kín **phải có cơ sở pháp lý** và tuân thủ nội quy nhóm. Hệ thống in cảnh báo này ở phần trợ giúp của lệnh.',
      'Tham gia nhiều nhóm lạ trong thời gian ngắn có thể khiến Telegram hạn chế tài khoản; vì vậy mặc định được giữ ở mức thấp.',
      'Chức năng không có giao diện trên dashboard nên báo cáo không kèm hình.',
    ],
  },
  {
    g: 'A', title: 'Theo dõi dài hạn nguồn', where: 'Thu thập dữ liệu › Theo dõi dài hạn; lệnh watch',
    figs: [['collection_watch.png', 'Thẻ “Thu thập và theo dõi dài hạn”: dữ liệu minh hoạ chưa có lượt theo dõi nào; nút “Tạo lượt theo dõi” để bắt đầu']],
    meaning: [
      'Một lần thu thập chỉ cho biết tình trạng tại một thời điểm. Những diễn biến như lời kêu gọi tụ tập thường được đăng, chia sẻ và sửa đổi trong vài giờ hoặc vài ngày. Theo dõi dài hạn giúp nguồn đã chọn được cập nhật đều đặn mà không cần thao tác lại.',
    ],
    use: [
      'Một tiến trình chạy nền lấy tin **mới** từ mốc đã đặt. Trạng thái dùng chung giữa dòng lệnh và dashboard.',
      'Mỗi lượt cập nhật lưu cả **lượt xem, lượt chuyển tiếp, lượt trả lời** của bài. Đây là dữ liệu đầu vào cho chức năng kiểm tra lượt xem (C6).',
      'Tuỳ chọn OCR ảnh mới và phân loại Jev, trong giới hạn một **ngân sách Jev dùng chung** cho mọi lượt theo dõi.',
    ],
    steps: [
      'Ở trang **Thu thập dữ liệu**, mở thẻ **Thu thập và theo dõi dài hạn**, bấm **Tạo lượt theo dõi**, chọn nguồn đã thu thập và mốc bắt đầu.',
      'Bật/tắt OCR, Jev theo nhu cầu rồi lưu. Có thể tạm dừng, tiếp tục hoặc xoá từng lượt (quyền admin).',
      'Tin mới xuất hiện ở **Tin nhắn**. Nếu đã cấu hình, tin cần duyệt được gửi cảnh báo (D4).',
    ],
    cli: [
      'python3 main.py watch add @loa_phuong_demo --since now --session tk-phu --ocr',
      'python3 main.py watch list',
      'python3 main.py watch config      # ngân sách Jev dùng chung',
      'python3 main.py watch run         # chạy runner ở foreground',
    ],
    notes: [
      'Runner cần phiên API hợp lệ và chạy liên tục. Khi phiên hết hạn, lượt theo dõi báo lỗi ở **Nhật ký tác vụ** và tab **Tình trạng hệ thống** của trang Cài đặt.',
      'Khi lượt theo dõi đang chạy, file phiên Telegram bị runner giữ. Tác vụ thu thập khác dùng **cùng phiên** sẽ báo “Phiên Telegram đang bận”: cần tạm dừng các lượt theo dõi dùng phiên đó, hoặc chọn một phiên đăng nhập khác. Hệ thống không tự chép phiên để chạy song song, vì Telegram có thể coi đó là trùng khoá đăng nhập và đăng xuất tài khoản.',
      'Jev tính phí theo lượt gọi, nên ngân sách dùng chung là giới hạn cứng để tránh phát sinh chi phí ngoài dự kiến.',
    ],
  },
  {
    g: 'A', title: 'Quản lý nguồn thu thập', where: 'trang Nguồn thu thập',
    figs: [['sources.png', 'Trang Nguồn thu thập: số tin, số tin bị heuristic gắn cờ và các thao tác cho từng nguồn']],
    meaning: [
      'Trang này là “sổ nguồn” của hệ thống. Nó cho biết đang có những nguồn nào, mỗi nguồn đóng góp bao nhiêu tin và bao nhiêu tin bị heuristic gắn cờ. Nhờ đó người dùng ưu tiên được nguồn cần cập nhật hoặc cần rà soát kỹ.',
    ],
    use: [
      'Bảng nguồn: tên, username, loại (kênh/nhóm), số tin, số tin bị heuristic gắn cờ.',
      'Thao tác nhanh cho từng nguồn: **Xem tin nhắn** (mở trang Tin nhắn đã lọc), **Thu thập thêm**, **Xoá nguồn** (admin).',
      'Khung **Kiểm tra lượt xem** (chức năng C6) nằm ngay trên trang này.',
    ],
    steps: [
      'Mở **Nguồn thu thập**, xem cột **Heuristic gắn cờ** để biết nguồn nào cần chú ý.',
      'Bấm **Xem tin nhắn** để đọc tin của nguồn đó, hoặc **Thu thập thêm** để cập nhật.',
      'Admin có thể xoá nguồn không còn cần thiết. Thao tác được ghi vào nhật ký kiểm toán.',
    ],
    cli: [
      'python3 main.py db stats',
      'python3 main.py db runs',
      'python3 main.py db merges     # lịch sử gộp nguồn khi đổi username',
    ],
    notes: [
      'Một kênh có thể đổi username. Hệ thống theo dõi cặp username ↔ Telegram ID để gộp đúng nguồn (lệnh `db aliases`, `db merges`).',
    ],
  },

  // ───────────── NHÓM B ─────────────
  {
    g: 'B', title: 'Tổng quan và xu hướng', where: 'trang Tổng quan',
    figs: [
      ['overview.png', 'Trang Tổng quan: thẻ số liệu, bảng nguồn nổi bật và biểu đồ phân bố nhãn Jev'],
      ['trends.png', 'Khung Xu hướng: số tin thu thập và số tin cần xem xét theo ngày, nguồn và từ khoá tăng so với kỳ trước'],
    ],
    meaning: [
      'Cho người dùng (kể cả lãnh đạo, quyền viewer) một bức tranh nhanh: hệ thống đang có bao nhiêu dữ liệu, tỷ lệ nội dung cần chú ý, xu hướng tăng hay giảm. Từ đó quyết định có cần đi sâu vào trang Tin nhắn hay Lan truyền không.',
    ],
    use: [
      'Các thẻ số liệu: tổng tin nhắn, số nguồn dữ liệu, số tin đã có kết quả Jev, số tin cần xem xét (dữ liệu minh hoạ: 62 / 7 / 23 / 10).',
      'Bảng **Nguồn nổi bật** (số tin, số tin có nhãn Jev) và biểu đồ **Phân bố nhãn Jev** dạng cột hoặc tròn cho đủ 22 nhãn, xem cho tất cả nguồn hoặc từng nguồn.',
      'Khung **Xu hướng**: số tin thu thập và số tin cần xem xét theo ngày; bảng nguồn có số tin cần xem xét tăng so với kỳ trước; các từ/cụm từ tăng tần suất.',
    ],
    steps: [
      'Đăng nhập dashboard, trang mặc định là **Tổng quan**.',
      'Chọn một nguồn trong bảng **Nguồn nổi bật** để xem phân bố nhãn riêng của nguồn đó.',
      'Ở khung **Xu hướng**, chọn cửa sổ thời gian (ví dụ 30 ngày) và cách gộp (theo ngày) rồi bấm **Xem xu hướng**.',
    ],
    cli: [
      'python3 main.py dashboard --open                 # http://127.0.0.1:8765',
      'python3 main.py report --period week --format md # số liệu tổng hợp dạng văn bản',
    ],
    notes: [
      'Dữ liệu minh hoạ được thu thập trong cùng một ngày nên biểu đồ xu hướng ở {fig:trends.png} có một đỉnh nhọn. Đây là đặc điểm của bộ dữ liệu minh hoạ, không phải lỗi phân tích.',
    ],
  },
  {
    g: 'B', title: 'Danh sách tin nhắn và bộ lọc', where: 'trang Tin nhắn; lệnh db messages',
    figs: [['messages.png', 'Trang Tin nhắn: bộ lọc, sáu thẻ lọc theo nhóm nhãn Jev và bảng tin kèm kết quả Jev, điểm heuristic']],
    meaning: [
      'Đây là nơi làm việc chính với dữ liệu đã thu thập. Bộ lọc giúp thu hẹp từ hàng nghìn tin xuống một nhóm nhỏ cần đọc kỹ, theo đúng tiêu chí của đợt rà soát.',
    ],
    use: [
      'Bảng tin: nguồn, người gửi, loại tin, nội dung, kết quả Jev (nhãn và phiên bản mô hình), điểm và mức heuristic, thời gian.',
      'Bộ lọc: tìm nội dung, tên nguồn, người gửi, nhãn Jev, mức heuristic, loại tin, trạng thái trên Telegram.',
      'Sáu **thẻ lọc theo nhóm nhãn**: Kích động & gây rối, Thù ghét & quấy rối, Thông tin sai lệch, Lừa đảo & phi pháp, Nội dung gây hại, Không vi phạm. Bấm một thẻ để xem mọi tin có nhãn Jev thuộc nhóm đó; ô **Nhãn Jev** liệt kê đủ 22 nhãn, xếp theo nhóm, để lọc từng nhãn.',
      'Chọn nhiều tin cùng lúc để thao tác hàng loạt (ví dụ thêm vào hồ sơ).',
      'Bấm một hàng để mở ngăn chi tiết (chức năng B3).',
    ],
    steps: [
      'Mở **Tin nhắn**, ở ô **Mức heuristic** chọn **Rủi ro cao** hoặc **Cần xem xét** để bắt đầu từ nhóm ưu tiên.',
      'Thêm từ khoá, nguồn hoặc nhãn Jev rồi bấm **Lọc tin nhắn**; hoặc bấm một thẻ nhóm nhãn, ví dụ **Lừa đảo & phi pháp**.',
      'Mở từng tin, đọc nội dung gốc và chuyển sang duyệt (D1) khi cần.',
    ],
    cli: [
      'python3 main.py db messages --help   # tra bài đã lưu, không cần mạng',
    ],
    notes: [
      'Bộ lọc không thay thế việc đọc nội dung. Nhiều tin “Thông thường” vẫn cần xem trong ngữ cảnh, ví dụ câu hỏi ngắn trong nhóm thảo luận.',
    ],
  },
  {
    g: 'B', title: 'Chấm điểm heuristic và xem chi tiết tin', where: 'ngăn chi tiết tin ở trang Tin nhắn',
    figs: [
      ['message_detail.png', 'Ngăn chi tiết tin #7: kết quả duyệt, nhãn Jev, nội dung gốc, điểm heuristic 100 · Rủi ro cao và các thao tác', 420],
      ['message_detail_harm.png', 'Ngăn chi tiết tin #60 (quảng cáo cờ bạc hư cấu): chưa có nhãn Jev, heuristic chấm 52 · Cần xem xét · Cờ bạc, cá độ', 420],
    ],
    meaning: [
      'Mỗi tin được chấm một điểm **0–100** bằng bộ quy tắc heuristic tiếng Việt, chạy hoàn toàn cục bộ, không tốn chi phí. Mục đích là **xếp thứ tự ưu tiên** để người duyệt đọc trước những tin có nhiều dấu hiệu nhất, không phải để kết luận.',
    ],
    use: [
      'Ba mức: **Thông thường** (< 25), **Cần xem xét** (25–59), **Rủi ro cao** (≥ 60).',
      'Nhóm **kích động**: dấu hiệu như động từ kêu gọi, công cụ gây hại, thời gian/địa điểm cụ thể, lời thúc giục chia sẻ.',
      'Bảy nhóm **nội dung độc hại nhận ra được bằng từ khoá**, mỗi nhóm có trọng số và ngoại lệ riêng: cờ bạc (nhà cái, nổ hũ, nạp đầu, link giới thiệu nhà cái), lừa đảo (việc nhẹ lương cao, cam kết lợi nhuận), mua bán trái phép (mặt hàng cấm đi cùng cụm giao dịch như “cần bán”, “ship”, “liên hệ”), phân biệt vùng miền (tên vùng đi cùng lời miệt thị), tung thông tin cá nhân (số điện thoại, CCCD, địa chỉ đi cùng lời “bóc phốt”, “share mạnh”), tự hại (chỉ khi người viết nói về chính mình) và khiêu dâm.',
      'Các nhãn cần hiểu ngữ nghĩa (tin sai, bịa đặt, quấy rối, thù ghét, bạo lực ghê rợn, phê bình, đưa tin) **chỉ do Jev gán**; heuristic không đoán các nhãn này.',
      'Kết quả hiển thị gồm điểm, mức và nhóm khớp nhất (ví dụ “100 · Rủi ro cao · Kêu gọi bạo lực”, “52 · Cần xem xét · Cờ bạc, cá độ”).',
      'Tin chỉ được **gắn cờ** khi vừa đủ ngưỡng điểm vừa thuộc nhóm cần rà soát. Phê bình, chính kiến hay lời mời tụ tập ôn hoà **tự chúng không bị coi là tín hiệu**.',
      'Bài đưa tin hoặc cảnh báo về chính hành vi đó (“công an triệt phá đường dây cá độ”, “đừng tin việc nhẹ lương cao”) chỉ được 40% điểm nên thường không bị gắn cờ. Nhóm vùng miền và tự hại **khớp đúng dấu** để tránh nhầm như “treo cờ” với “treo cổ”; “UAV tự sát”, “đánh bom tự sát” không bị tính là tự hại.',
      'Khi bộ quy tắc thay đổi, lệnh `db rescore` chấm lại toàn bộ tin đã lưu. Điểm mới được ghi vào một lượt chạy riêng; điểm cũ vẫn giữ làm lịch sử.',
      'Ngăn chi tiết còn hiển thị nhãn Jev và phiên bản mô hình, kết quả duyệt gần nhất (người duyệt, thời điểm), lịch sử phiên bản tin và các nút **Thêm vào hồ sơ**, **Duyệt tin này**, **Tìm nơi khác có tin này**, **Mở tin nhắn gốc**.',
    ],
    steps: [
      'Ở trang **Tin nhắn**, bấm vào tin cần xem.',
      'Đọc nội dung gốc trước, sau đó mới xem điểm heuristic và nhãn Jev.',
      'Đối chiếu với bằng chứng media (nếu có), rồi bấm **Duyệt tin này** để ghi kết quả.',
    ],
    cli: [
      'python3 main.py eval run --from-db data/telegram.sqlite3   # đo chất lượng heuristic',
      'python3 main.py db rescore          # xem trước: bao nhiêu tin đổi điểm, thêm/bỏ cờ',
      'python3 main.py db rescore --yes    # ghi điểm mới, không sửa điểm cũ',
    ],
    notes: [
      'Ví dụ trong dữ liệu minh hoạ: câu kêu gọi “xuống đường… mang theo gậy gộc, đập phá trụ sở phường” đạt 100 điểm. Cùng câu đó viết **không dấu** thì heuristic và mô hình đều đánh giá thấp hơn, cho thấy giới hạn của khớp mẫu.',
      'Thử trên **4.806 tin Telegram thật** (21/12/2026): bộ quy tắc mới gắn cờ thêm 38 tin, gồm 36 quảng cáo nhà cái (đọc lại từng tin, đều đúng) và 2 tin “cam kết lợi nhuận 300%” của một nhóm gọi vốn đầu tư vàng. Không tin nào bị bỏ cờ. So với nhãn Jev đã có, heuristic bắt được 8/9 tin Jev gắn “Cờ bạc”, và bắt thêm nhiều tin chỉ gồm một link nhà cái mà Jev xếp “Không đủ thông tin”. Trên 1.000 bài tin chiến sự, số bài bị gắn nhầm giữ nguyên (7 bài, 2 Rủi ro cao).',
      'Dữ liệu thật chưa có mẫu cho mua bán trái phép, vùng miền, tung thông tin cá nhân, tự hại và khiêu dâm; các nhóm này mới được kiểm bằng kiểm thử tự động (có cả ca đúng và ca không được gắn cờ).',
      'Heuristic không hiểu mỉa mai, trích dẫn để phản bác hay ngữ cảnh hội thoại. Điểm cao chỉ nghĩa là **nên đọc trước**.',
    ],
  },
  {
    g: 'B', title: 'Phân loại nội dung bằng mô hình Jev', where: 'lệnh classify; tuỳ chọn --jev khi thu thập',
    figs: [],
    meaning: [
      'Heuristic chỉ nhận diện mẫu câu. Để có thêm một góc nhìn ngữ nghĩa, hệ thống gửi văn bản tới mô hình phân loại Jev với bộ **22 nhãn** chia 6 nhóm (Bảng 3.1): kích động và gây rối, thù ghét và quấy rối, thông tin sai lệch, lừa đảo và giao dịch phi pháp, nội dung gây hại, không vi phạm. Hướng dẫn yêu cầu chọn nhãn nghiêm trọng nhất khi nhiều nhãn cùng đúng, coi phê bình bằng ý kiến là phê bình (kể cả khi gay gắt), chỉ gắn **bịa đặt** khi có sự việc cụ thể bị dựng lên, và không suy đoán khi thiếu thông tin.',
    ],
    use: [
      'Mỗi tin nhận một nhãn kèm **độ tin cậy** 0–1 và lý do ngắn, lưu kèm định danh mô hình để biết kết quả do phiên bản nào tạo ra (Bảng 3.1).',
      'Ba cách chạy: `classify run` gọi API trực tiếp (có phí, có giới hạn lượt); `classify prepare` → công cụ Jev → `classify apply` (nhập kết quả, không gọi API); `classify results` đọc lại lịch sử.',
    ],
    table: 'jev',
    steps: [
      'Chọn phạm vi tin cần phân loại (theo từ khoá, nguồn, lượt chạy hoặc mã tin).',
      'Chạy thử `--jev-dry-run` hoặc `classify prepare` để xem số lượng và nội dung sẽ gửi.',
      'Chạy phân loại, sau đó xem nhãn ở cột Jev của trang **Tin nhắn**.',
    ],
    cli: [
      'python3 main.py classify prepare --keyword "xuống đường" --limit 50 --out json_folder/jev_req.json',
      'python3 main.py classify apply --requests json_folder/jev_req.json --results json_folder/jev_res.json',
      'python3 main.py classify results',
    ],
    notes: [
      'Kết quả thực tế trên dữ liệu minh hoạ: câu kêu gọi đập phá → **Kêu gọi phá hoại tài sản** (0,81). Câu chặn xe cảnh sát → **Chống người thi hành công vụ** (1,0). Lời mời tuần hành ôn hoà → **Kêu gọi biểu tình/tụ tập** (1,0). “Chủ nhật này đi không ae?” → **Không đủ thông tin** (0,94).',
      'Cùng câu kêu gọi viết không dấu chỉ được xếp **Kêu gọi biểu tình/tụ tập** (0,62). Mô hình cũng có thể sai, nên nhãn chỉ là gợi ý cho người duyệt.',
      'Hai ví dụ trên chạy với bộ 8 nhãn trước ngày 21/12/2026. Với bộ 22 nhãn, câu trò chuyện thông thường như vậy được xếp **Bình thường** thay vì “Không đủ thông tin”.',
      'Chạy thử bộ 22 nhãn trên 50 tin thật (21/12/2026): 6/6 tin quảng cáo nhà cái được xếp **Cờ bạc, cá độ** (0,78–0,98); tin “vitamin D chữa khỏi 90% ung thư” xếp **Tin sai lệch** (0,92); 3 tin tường thuật lời đe doạ của quan chức nước ngoài, trước bị xếp “Đe doạ”, nay xếp **Đưa tin / tường thuật**; 5/5 tin kêu gọi biểu tình giữ nguyên nhãn. Một số tin tường thuật có lời lẽ mạnh vẫn bị xếp “Kêu gọi bạo lực”, nên vẫn cần người duyệt.',
      'Văn bản được gửi tới dịch vụ bên ngoài. Cần cân nhắc quy định về dữ liệu trước khi bật.',
    ],
  },
  {
    g: 'B', title: 'Phân tích ảnh (OCR và mô tả)', where: 'trang Ảnh và OCR; lệnh image',
    figs: [
      ['image_results.png', 'Trang Ảnh và OCR, thẻ Kết quả đã lưu: ảnh poster minh hoạ và văn bản OCR đọc được'],
      ['image_analyze.png', 'Thẻ Phân tích ảnh: chọn ảnh, ngôn ngữ OCR, tuỳ chọn thị giác và xác nhận gửi ảnh tới mô hình từ xa'],
    ],
    meaning: [
      'Lời kêu gọi thường được đăng dưới dạng **ảnh poster** để tránh bộ lọc văn bản. Nếu không đọc được chữ trong ảnh, hệ thống bỏ sót đúng loại nội dung cần chú ý nhất.',
    ],
    use: [
      'OCR cục bộ bằng Tesseract (tiếng Việt, `vie`), không gửi ảnh ra ngoài.',
      'Tuỳ chọn mô tả nội dung ảnh bằng mô hình thị giác (`--vision`). Dùng mô hình từ xa phải bật rõ `--allow-remote`. Bản mô tả gốc giữ nguyên làm bằng chứng; nút **Dịch mô tả sang tiếng Việt** (quyền admin) tạo thêm bản dịch đặt cạnh bản gốc, lưu riêng.',
      'Thẻ **Thư viện ảnh** và ô chọn ảnh hiển thị **ảnh thu nhỏ** thay cho tên tệp, giúp chọn đúng ảnh nhanh hơn.',
      'Văn bản OCR được liên kết với tin nhắn gốc, có thể chấm điểm và phân loại Jev như văn bản thường.',
    ],
    steps: [
      'Mở **Ảnh và OCR**, thẻ **Phân tích ảnh**, chọn ảnh cần phân tích trong lưới ảnh thu nhỏ (ảnh đã tải nằm ở thẻ **Thư viện ảnh**).',
      'Chọn ngôn ngữ OCR (ví dụ Tiếng Việt + Tiếng Anh). Bật thị giác nếu cần, và chỉ bật “đồng ý gửi ảnh tới model từ xa” khi được phép. Bấm **Chạy OCR ảnh**.',
      'Xem văn bản trích được ở thẻ **Kết quả đã lưu**; có thể bấm **Phân loại ảnh với Jev**.',
    ],
    cli: [
      'python3 main.py image analyze media/previews/poster_keu_goi.png --ocr-language vie --message-id 7',
      'python3 main.py image results',
    ],
    notes: [
      'OCR kém chính xác với chữ viết tay, phông cách điệu, ảnh mờ hoặc chữ chồng lên hình. Người duyệt cần xem ảnh gốc.',
      'Mô tả của mô hình thị giác chỉ là hỗ trợ đọc, không phải nhận định.',
    ],
  },
  {
    g: 'B', title: 'Phân tích video (khung hình, lời nói, chữ)', where: 'trang Phân tích video; lệnh video',
    figs: [
      ['video_results.png', 'Trang Phân tích video: khung hình trích xuất và chữ đọc được từ video minh hoạ'],
      ['video_analyze.png', 'Thẻ Phân tích video: chọn tệp, ngôn ngữ lời nói, mô hình Whisper, chu kỳ lấy khung hình, OCR và thị giác'],
    ],
    meaning: [
      'Video ngắn là định dạng lan truyền mạnh. Nội dung cần chú ý có thể nằm trong **lời nói** hoặc **chữ chạy trên hình** chứ không ở chú thích bài đăng.',
    ],
    use: [
      'FFmpeg tách âm thanh và khung hình theo chu kỳ (`--interval`, `--max-frames`, `--max-duration`).',
      'Whisper phiên âm lời nói (có thể bỏ qua bằng `--skip-transcript`), Tesseract đọc chữ trên khung (`--ocr`), mô hình thị giác mô tả khung (tuỳ chọn).',
      'Toàn bộ bằng chứng lưu vào SQLite, liên kết với tin nhắn, có thể phân loại Jev sau đó. Mô tả thị giác của khung hình có thể dịch sang tiếng Việt như với ảnh.',
      'Thẻ **Thư viện và tải media** hiển thị ảnh thu nhỏ của video và có khung **Tải ảnh/video từ Telegram** theo link bài đăng (một tệp hoặc cả album).',
    ],
    steps: [
      'Tải video ở thẻ **Thư viện và tải media** (dán link bài đăng), bằng lệnh `download`, hoặc khi thu thập với `--media-dir`.',
      'Mở **Phân tích video**, thẻ **Phân tích video**: chọn tệp, ngôn ngữ lời nói, mô hình Whisper, số giây mỗi khung hình, bật OCR nếu cần, rồi bấm **Phân tích video** (chạy nền).',
      'Xem khung hình, văn bản giọng nói, văn bản OCR ở thẻ **Kết quả đã lưu**; có thể bấm **Phân loại video với Jev**.',
    ],
    cli: [
      'python3 main.py video inspect media/telegram_downloads/video_minh_hoa.mp4',
      'python3 main.py video analyze media/telegram_downloads/video_minh_hoa.mp4 --ocr --skip-vision',
      'python3 main.py video results',
    ],
    notes: [
      'Phân tích video tốn tài nguyên. Nên giới hạn thời lượng và số khung, và tải mô hình Whisper trước (`--allow-model-download` chỉ khi cần).',
      'Phiên âm có thể sai với giọng địa phương, nhạc nền hoặc nhiều người nói cùng lúc.',
    ],
  },

  // ───────────── NHÓM C ─────────────
  {
    g: 'C', title: 'Cụm nội dung tương tự', where: 'Lan truyền › Cụm nội dung; lệnh spread clusters',
    figs: [['spread_clusters.png', 'Trang Lan truyền: các cụm tin gần trùng nhau, số nguồn, số tin cần duyệt và thời gian lan truyền']],
    meaning: [
      'Một lời kêu gọi thường được đăng lại ở nhiều nơi, đôi khi sửa vài chữ hoặc bỏ dấu. Gom các bản gần giống nhau thành **cụm** giúp thấy được quy mô thật của một nội dung, thay vì đọc từng tin rời rạc.',
    ],
    use: [
      'Mỗi tin được tính dấu vân tay **SimHash**. Hai tin có khoảng cách Hamming nhỏ hơn ngưỡng được xếp cùng cụm.',
      'Mỗi cụm cho biết: số nguồn, số tin cần duyệt, khoảng thời gian lan truyền (phút) và nội dung đại diện.',
      'Ví dụ minh hoạ: cụm câu kêu gọi đập phá xuất hiện ở **5 nguồn**, lan trong **360 phút**.',
    ],
    steps: [
      'Mở **Lan truyền**, xem bảng cụm (mặc định sắp xếp theo số nguồn và số tin cần duyệt).',
      'Điều chỉnh ngưỡng số nguồn tối thiểu hoặc khoảng thời gian nếu cần.',
      'Bấm một cụm để xem dòng thời gian (C2).',
    ],
    cli: [
      'python3 main.py spread clusters --min-sources 2 --since 2026-12-01',
      'python3 main.py spread clusters --max-hamming 3 --limit 50',
    ],
    notes: [
      'Tin thông báo chung (thời tiết, giá xăng) cũng tạo cụm lớn. Cần nhìn cột “Tin cần duyệt” để ưu tiên.',
      'SimHash nhạy với thay đổi lớn về câu chữ. Bản viết lại hoàn toàn sẽ không được gom.',
    ],
  },
  {
    g: 'C', title: 'Dòng thời gian lan truyền của một cụm', where: 'ngăn chi tiết cụm ở trang Lan truyền',
    figs: [['spread_timeline.png', 'Ngăn chi tiết cụm: thứ tự xuất hiện ở từng nguồn theo thời gian', 420]],
    meaning: [
      'Biết **ai đăng trước** và nội dung đi qua những nơi nào, theo thứ tự nào, là câu hỏi trung tâm khi đánh giá một đợt lan truyền.',
    ],
    use: [
      'Danh sách các tin trong cụm sắp theo thời gian, ghi rõ nguồn, thời điểm và khoảng cách với bản đầu tiên.',
      'Đánh dấu bản xuất hiện sớm nhất **trong dữ liệu đã thu thập**.',
    ],
    steps: [
      'Ở trang **Lan truyền**, bấm vào một cụm.',
      'Đọc dòng thời gian từ trên xuống, mở từng tin để so sánh câu chữ.',
      'Thêm các tin quan trọng vào hồ sơ vụ việc (D2).',
    ],
    cli: ['python3 main.py spread clusters --min-count 2'],
    notes: [
      'Bản “sớm nhất” chỉ là sớm nhất trong phạm vi hệ thống đã thu thập. Nguồn gốc thật có thể nằm ngoài phạm vi đó.',
    ],
  },
  {
    g: 'C', title: 'Đồ thị chuyển tiếp giữa các nguồn', where: 'Lan truyền › Đồ thị; lệnh spread graph',
    figs: [['spread_graph.png', 'Đồ thị chuyển tiếp: mỗi nút là một nguồn, mỗi cạnh là quan hệ chuyển tiếp (forward) kèm số tin']],
    meaning: [
      'Khác với cụm nội dung (dựa trên câu chữ), đồ thị chuyển tiếp dựa trên **thông tin forward** do Telegram ghi kèm tin. Nó cho thấy nguồn nào thường lấy lại nội dung của nguồn nào, tức là cấu trúc mạng lưới phát tán.',
    ],
    use: [
      'Cạnh “Nguồn gốc → Nguồn chuyển tiếp” với số tin, tỷ lệ tin cần duyệt, thời điểm đầu/cuối.',
      'Ví dụ minh hoạ: Tin Nóng 24H → Điểm Tin Mới (2 tin, 50% cần duyệt); Điểm Tin Mới → Loa Phường Online (1 tin, 100% cần duyệt).',
    ],
    steps: [
      'Mở **Lan truyền**, chọn góc nhìn **Đồ thị**.',
      'Lọc theo số tin tối thiểu trên cạnh để làm gọn đồ thị.',
      'Bấm vào cạnh hoặc nút để xem các tin tương ứng.',
    ],
    cli: ['python3 main.py spread graph --min-count 1 --since 2026-12-01'],
    notes: [
      'Bài sao chép thủ công (không dùng nút chuyển tiếp) không tạo cạnh. Khi đó cần đối chiếu thêm với cụm nội dung.',
      'Một cạnh chuyển tiếp không đồng nghĩa với việc hai nguồn có cùng người vận hành.',
    ],
  },
  {
    g: 'C', title: 'Tìm nơi khác có cùng tin', where: 'nút tìm lan truyền trên tin; lệnh spread search',
    figs: [['spread_search.png', 'Biểu mẫu “Tìm ngoài nguồn đã thu thập” cho tin gốc #7: phạm vi tìm, số kết quả và tuỳ chọn lưu vào CSDL']],
    meaning: [
      'Từ một tin đáng chú ý, người dùng cần biết nội dung đó còn xuất hiện ở đâu ngoài các nguồn đang theo dõi. Đây là cách mở rộng phạm vi theo **nội dung** thay vì theo nguồn.',
    ],
    use: [
      'Tạo truy vấn từ nội dung tin rồi tìm trong các chat đã tham gia (`joined`) hoặc trong kênh công khai (`public`).',
      'Kết quả có thể lưu lại (`--save`) để đưa vào phân tích cụm và đồ thị.',
      '`spread quota` cho biết còn bao nhiêu lượt tìm kênh công khai miễn phí.',
      'Danh sách **Các lượt tìm gần đây** được thu gọn mặc định, bấm để mở khi cần xem lại.',
    ],
    steps: [
      'Mở chi tiết tin, bấm **Tìm nơi khác có tin này** (hoặc **Tìm thêm ngoài nguồn** trên một cụm).',
      'Chọn phạm vi (nhóm/kênh tài khoản đã tham gia, hoặc kênh công khai), số kết quả mỗi phạm vi, từ khoá tự chọn nếu cần.',
      'Xem danh sách, lưu các kết quả liên quan và thêm nguồn mới vào danh sách thu thập nếu cần.',
    ],
    cli: [
      'python3 main.py spread search --message 7 --scope joined --session tk-phu',
      'python3 main.py spread quota',
    ],
    notes: [
      'Tìm kiếm công khai của Telegram có hạn mức. Nên ưu tiên phạm vi `joined` và chỉ dùng `public` khi cần.',
    ],
  },
  {
    g: 'C', title: 'Nguồn chung người vận hành', where: 'Lan truyền › Chung người vận hành',
    figs: [['spread_operators.png', 'Góc nhìn “Chung người vận hành”: liên hệ xuất hiện ở mô tả của nhiều nguồn']],
    meaning: [
      'Nhiều kênh trông như độc lập nhưng thực ra do cùng một nhóm vận hành. Dấu vết hay gặp là cùng một **liên hệ quảng cáo/quản trị** hoặc cùng một **link mời** trong phần mô tả kênh. Phát hiện điểm chung này giúp đánh giá đúng quy mô một mạng lưới.',
    ],
    use: [
      'Trích liên hệ từ mô tả và bài đăng của từng nguồn: username (@…), link mời (t.me/+…), số điện thoại, email.',
      'Gom các nguồn cùng chia sẻ liên hệ thành cụm, có điểm “độ mạnh” và tin mẫu làm bằng chứng.',
      'Ví dụ minh hoạ: **@admin_phuongdong_demo** xuất hiện ở mô tả 3 kênh, link mời **t.me/+DemoInvite7Xy** ở 2 kênh. Bốn kênh được gom thành một cụm.',
    ],
    steps: [
      'Mở **Lan truyền**, chọn góc nhìn **Chung người vận hành**.',
      'Xem từng liên hệ, các nguồn chứa liên hệ đó và tin mẫu.',
      'Kiểm tra thủ công mô tả kênh trước khi ghi nhận vào hồ sơ.',
    ],
    cli: ['GET /api/spread/operators?db=<tên CSDL>   # API của dashboard'],
    notes: [
      'Liên hệ chung chỉ là **dấu hiệu**. Nhiều kênh có thể dùng chung một dịch vụ quảng cáo, và mô tả kênh có thể bị giả mạo.',
      'Cần thu thập hồ sơ nguồn (mặc định bật) để có mô tả kênh.',
    ],
  },
  {
    g: 'C', title: 'Kiểm tra lượt xem so với người theo dõi', where: 'Nguồn thu thập › Kiểm tra lượt xem',
    figs: [['reach.png', 'Khung Kiểm tra lượt xem: tỷ lệ tiếp cận và các dấu hiệu bất thường của từng nguồn']],
    meaning: [
      'Số người theo dõi và lượt xem có thể bị **thổi phồng** bằng tài khoản ảo hoặc bot để một kênh trông có ảnh hưởng. Nếu không kiểm tra, người phân tích có thể đánh giá sai tầm ảnh hưởng thật của nội dung.',
    ],
    use: [
      'Với mỗi nguồn: số người theo dõi, trung vị lượt xem, P10/P90, tỷ lệ tiếp cận, lượt chuyển tiếp và trả lời trên 1.000 lượt xem.',
      'Ba dấu hiệu: **Người theo dõi ảo?** (≥ 1.000 người theo dõi nhưng tỷ lệ tiếp cận < 3%); **Lượt xem đều bất thường** (≥ 10 bài, P10–P90 chênh nhau < 15% trung vị); **Người theo dõi tăng đột biến** (tăng ≥ 1.000 và ≥ 30% trong ≤ 3 ngày).',
      'Ví dụ minh hoạ: Săn Deal Hot có 58.000 người theo dõi nhưng trung vị chỉ 356,5 lượt xem (0,6%). Loa Phường Online có lượt xem đều 2.942–3.050. Góc Nhìn Trẻ tăng 9.300 → 21.800 người theo dõi trong 2 ngày.',
    ],
    steps: [
      'Mở **Nguồn thu thập**, cuộn tới khung **Kiểm tra lượt xem**.',
      'Sắp xếp theo số dấu hiệu, đọc phần chi tiết của từng dấu hiệu.',
      'Ghi nhận vào hồ sơ vụ việc nếu dấu hiệu ảnh hưởng tới đánh giá tầm lan toả.',
    ],
    cli: ['GET /api/reach?db=<tên CSDL>   # API của dashboard'],
    notes: [
      'Cần đủ dữ liệu: nhiều bài có lượt xem và lịch sử số người theo dõi (theo dõi dài hạn giúp có lịch sử này). Nguồn thiếu dữ liệu được đánh dấu “không đủ”.',
      'Một kênh mới quảng cáo cũng có thể tăng người theo dõi đột biến. Dấu hiệu chỉ là gợi ý để kiểm tra thêm.',
      'Hạn chế giao diện ghi nhận khi chụp hình: cột “Hành động” bị khuất khi bảng rộng; chi tiết “tăng đột biến” còn hiển thị ngày dạng ISO.',
    ],
  },

  // ───────────── NHÓM D ─────────────
  {
    g: 'D', title: 'Duyệt tin (con người quyết định)', where: 'trang Duyệt; ngăn chi tiết tin',
    figs: [['reviews.png', 'Trang Duyệt: thẻ trạng thái, bộ lọc và hàng đợi tin chờ duyệt xếp theo điểm']],
    meaning: [
      'Đây là chức năng thể hiện nguyên tắc cốt lõi của hệ thống: **mọi kết luận do con người đưa ra**. Điểm heuristic, nhãn Jev hay dấu hiệu lan truyền chỉ giúp sắp xếp hàng đợi. Người duyệt đọc nội dung gốc và ghi quyết định của mình, có tên người và thời điểm.',
    ],
    use: [
      'Năm trạng thái duyệt: **Xác nhận** (confirmed), **Báo nhầm** (false_positive), **Cần thêm thông tin** (needs_more_info), **Chuyển cấp trên** (escalated), **Bỏ qua** (dismissed). Các thẻ trên trang cho biết số tin ở từng trạng thái.',
      'Kèm nhãn do người duyệt chọn, cờ và ghi chú. Mọi lần duyệt được lưu thành lịch sử, không ghi đè.',
      'Hàng đợi lọc được theo nguồn, điểm tối thiểu, thứ tự (điểm cao trước).',
    ],
    steps: [
      'Mở **Duyệt**, chọn hàng đợi “chờ duyệt” (mặc định ưu tiên điểm cao).',
      'Mở từng tin, đọc nội dung gốc, ngữ cảnh nguồn và bằng chứng media.',
      'Chọn trạng thái, nhãn, ghi chú rồi lưu. Tin cần xử lý tiếp được thêm vào hồ sơ vụ việc.',
    ],
    cli: ['(chỉ thao tác trên dashboard; yêu cầu quyền reviewer hoặc admin)'],
    notes: [
      'Người duyệt nên ghi rõ căn cứ trong ghi chú, nhất là khi chọn “Xác nhận” hoặc “Chuyển cấp trên”.',
      'Dữ liệu minh hoạ: tin 510 của Tin Nóng 24H được xác nhận, tin 312 của Góc Nhìn Trẻ được chuyển cấp, tin 311 cần thêm thông tin.',
    ],
  },
  {
    g: 'D', title: 'Hồ sơ vụ việc và gói bằng chứng', where: 'trang Hồ sơ; lệnh case',
    figs: [
      ['cases.png', 'Trang Hồ sơ: danh sách hồ sơ vụ việc, trạng thái và nút Xóa (chỉ admin)'],
      ['case_detail.png', 'Chi tiết hồ sơ “Kêu gọi đập phá trụ sở phường (minh hoạ)”: thông tin, trạng thái, các mục, ô ghi chú và lịch sử hồ sơ', 470],
    ],
    meaning: [
      'Kết quả rà soát cần được **gom lại theo vụ việc** để bàn giao, báo cáo hoặc lưu trữ. Gói bằng chứng phải **kiểm chứng được**, tức là người nhận xác minh được rằng nội dung không bị sửa sau khi xuất.',
    ],
    use: [
      'Hồ sơ gồm tiêu đề, mô tả, các mục (tin nhắn hoặc nguồn), ghi chú theo thời gian và trạng thái **open / in_progress / closed**.',
      'Xuất gói ZIP có `manifest.json` liệt kê từng mục và tệp media kèm mã băm **SHA-256**. Lệnh `case verify` kiểm tra lại toàn bộ gói.',
      '`case export-messages` xuất gói bằng chứng cho một danh sách tin bất kỳ, không cần tạo hồ sơ.',
      'Admin có thể **xoá hồ sơ** (nút **Xóa** trên danh sách, có hộp xác nhận). Thao tác chỉ xoá hồ sơ và các mục, ghi chú của nó, không xoá tin nhắn hay nguồn; việc xoá được ghi nhật ký kiểm toán.',
    ],
    steps: [
      'Ở **Hồ sơ**, bấm tạo hồ sơ mới, đặt tiêu đề và mô tả.',
      'Từ trang **Tin nhắn**, **Duyệt** hoặc **Lan truyền**, thêm tin/nguồn vào hồ sơ.',
      'Ghi chú diễn biến, cập nhật trạng thái. Khi cần bàn giao thì xuất gói bằng chứng và gửi kèm kết quả `verify`.',
    ],
    cli: [
      'python3 main.py case new "Kêu gọi đập phá trụ sở phường" --description "Theo dõi cụm 7"',
      'python3 main.py case add 1 --message 7 25',
      'python3 main.py case note 1 "Đã đối chiếu dòng thời gian cụm 7"',
      'python3 main.py case export 1 --out exports/',
      'python3 main.py case verify exports/case-1-<thời điểm>.zip',
    ],
    notes: [
      'Tạo/sửa hồ sơ và tải gói bằng chứng cần quyền reviewer trở lên. Mọi thao tác được ghi nhật ký kiểm toán.',
      'Gói bằng chứng chứa dữ liệu đã thu thập, nên phải được bảo quản và chuyển giao theo quy định.',
    ],
  },
  {
    g: 'D', title: 'Cảnh báo và báo cáo định kỳ', where: 'lệnh alerts, report',
    figs: [],
    meaning: [
      'Người duyệt không thể mở dashboard liên tục. Cảnh báo giúp tin mới cần duyệt đến được người phụ trách sớm. Báo cáo định kỳ cho cấp quản lý bức tranh tổng hợp mà không cần truy cập dữ liệu chi tiết.',
    ],
    use: [
      '**Cảnh báo**: gửi thông báo tin mới cần duyệt qua Telegram (bot) hoặc email. Con trỏ ghi nhớ tin đã báo để không gửi lặp.',
      '**Báo cáo**: tổng hợp theo tuần/tháng dưới dạng Markdown hoặc HTML, **chỉ chứa số liệu tổng hợp**. Có thể gửi tới người nhận đã cấu hình (`--send`).',
    ],
    steps: [
      'Cấu hình kênh nhận: `alerts config set` và `alerts config set-secret` (token, mật khẩu được lưu riêng).',
      'Chạy `alerts test` để kiểm tra, `alerts init-cursor` để bắt đầu từ thời điểm hiện tại, rồi lên lịch `alerts run`.',
      'Tạo báo cáo bằng `report --period week|month`, xem trước rồi mới gửi.',
    ],
    cli: [
      'python3 main.py alerts status',
      'python3 main.py alerts run',
      'python3 main.py report --period month --format html --out bao-cao-thang.html',
    ],
    notes: [
      'Cảnh báo chỉ báo “có tin cần duyệt”, không chứa kết luận.',
      'Chức năng không có giao diện riêng trên dashboard nên báo cáo không kèm hình.',
    ],
  },

  // ───────────── NHÓM E ─────────────
  {
    g: 'E', title: 'Tra cứu hồ sơ username', where: 'trang Tra cứu hồ sơ; lệnh profile',
    figs: [['profiles.png', 'Trang Tra cứu hồ sơ, khung Hồ sơ đã lưu: loại, giới thiệu công khai, số thành viên và liên hệ trích được']],
    meaning: [
      'Khi một username xuất hiện trong tin (người đăng, liên hệ quản trị, kênh được nhắc tới), người dùng cần biết nhanh đó là kênh, nhóm, bot hay người dùng, có bao nhiêu thành viên và mô tả gì. Họ cũng cần theo dõi xem username đó có đổi chủ hay đổi tên theo thời gian không.',
    ],
    use: [
      'Hồ sơ công khai: loại tài khoản, tên, mô tả, số thành viên/người theo dõi, ảnh đại diện (tuỳ chọn).',
      'Qua API: thêm Telegram ID, trạng thái xác minh, is_bot. Lịch sử username ↔ ID được lưu để phát hiện đổi tên.',
      'Chế độ `--sensitive-profile` (số điện thoại, nhóm chung) **chỉ bật khi có cơ sở pháp lý rõ ràng**.',
    ],
    steps: [
      'Mở **Tra cứu hồ sơ**, nhập username hoặc ID rồi bấm **Tra cứu hồ sơ**; hoặc tìm hồ sơ theo từ khoá.',
      'Xem kết quả trong bảng **Hồ sơ đã lưu**: loại, giới thiệu công khai, số thành viên, liên hệ trích được.',
      'Chuyển nguồn liên quan sang thu thập nếu cần.',
    ],
    cli: [
      'python3 main.py profile --user admin_phuongdong_demo --limit 10',
      'python3 main.py profile --api --user @goc_nhin_tre_demo --session tk-phu',
      'python3 main.py db profiles; python3 main.py db aliases',
    ],
    notes: [
      'Hệ thống **không định danh người thật** đằng sau tài khoản. Hồ sơ chỉ phản ánh thông tin Telegram công bố.',
    ],
  },
  {
    g: 'E', title: 'Nhật ký tác vụ và bảng lệnh nhanh', where: 'trang Nhật ký tác vụ; phím Ctrl+K',
    figs: [
      ['jobs.png', 'Trang Nhật ký tác vụ: tác vụ “Sao lưu dữ liệu” đã hoàn tất, kèm thời gian chạy và nút xem chi tiết'],
      ['palette.png', 'Bảng lệnh nhanh (Ctrl+K): gõ “lan” để chuyển nhanh tới trang Lan truyền'],
    ],
    meaning: [
      'Các thao tác tốn thời gian như thu thập, tìm kênh tương tự, phân tích video hay sao lưu đều chạy dưới dạng **tác vụ nền**. Nhờ vậy giao diện không bị treo, và mọi lần chạy đều có dấu vết: ai chạy, khi nào, kết quả ra sao.',
    ],
    use: [
      'Danh sách tác vụ: loại, tham số, người tạo, thời điểm, trạng thái (đang chạy / thành công / lỗi / đã huỷ), nhật ký đầu ra.',
      'Admin có thể huỷ tác vụ đang chạy.',
      'Bảng lệnh nhanh: gõ vài chữ để chuyển trang hoặc thực hiện thao tác thường dùng.',
    ],
    steps: [
      'Sau khi bấm một thao tác nền, mở **Nhật ký tác vụ** để theo dõi tiến độ.',
      'Mở một tác vụ để xem nhật ký chi tiết khi có lỗi.',
      'Nhấn **Ctrl+K** ở bất kỳ trang nào để mở bảng lệnh.',
    ],
    cli: ['POST /api/jobs  {"kind": "...", "db": "...", "params": {...}}   # quyền admin'],
    notes: [
      'Tác vụ chạy với quyền của máy chủ dashboard. Chỉ admin được tạo tác vụ thu thập, theo dõi, sao lưu.',
    ],
  },
  {
    g: 'E', title: 'Cài đặt, tài khoản và phân quyền', where: 'trang Cài đặt; lệnh users',
    figs: [['settings.png', 'Trang Cài đặt, tab Chung: hiệu ứng giao diện và dữ liệu, sao lưu; các tab khác là Mô hình & khóa, Telegram & Cảnh báo, Tài khoản, Tình trạng hệ thống']],
    meaning: [
      'Hệ thống xử lý dữ liệu nhạy cảm, nên **ai được làm gì** phải được kiểm soát và ghi lại. Ba vai trò tách bạch người chỉ xem, người duyệt và người quản trị.',
    ],
    use: [
      'Quản lý tài khoản: tạo (mật khẩu ≥ 10 ký tự), vô hiệu hoá/kích hoạt, đổi vai trò, đặt lại mật khẩu. Hệ thống không cho phép vô hiệu hoá admin cuối cùng.',
      'Nhật ký kiểm toán: mọi thao tác thay đổi dữ liệu đều được ghi lại kèm người thực hiện.',
      'Trang **Cài đặt** chia thành năm tab: **Chung** (hiệu ứng giao diện, dữ liệu và sao lưu), **Mô hình & khóa** (trạng thái kết nối Jev, thị giác, Whisper cục bộ; khoá Jev và khoá mô hình thị giác), **Telegram & Cảnh báo**, **Tài khoản** và **Tình trạng hệ thống** (E4).',
      'Nếu máy chủ dashboard đang chạy mã cũ hơn mã nguồn trên đĩa (đã cập nhật nhưng chưa khởi động lại), giao diện hiện một dải cảnh báo nhắc khởi động lại, tránh trường hợp tính năng mới “ấn vào không thấy gì”.',
    ],
    steps: [
      'Tạo admin đầu tiên bằng dòng lệnh, sau đó đăng nhập dashboard.',
      'Tạo tài khoản cho từng người với vai trò phù hợp (Bảng 2.2).',
      'Định kỳ xem nhật ký kiểm toán và vô hiệu hoá tài khoản không còn dùng.',
    ],
    cli: [
      'python3 main.py users add can_bo_ra_soat --role reviewer --password-stdin',
      'python3 main.py users list',
      'python3 main.py users disable ten_tai_khoan',
      'python3 main.py users audit',
    ],
    notes: [
      'Dashboard mặc định chỉ lắng nghe 127.0.0.1. Chế độ chia sẻ LAN (`--share`) phải đi kèm khoá truy cập hoặc tài khoản.',
    ],
  },
  {
    g: 'E', title: 'Tình trạng hệ thống, sao lưu và bảo trì', where: 'Cài đặt › Tình trạng hệ thống; lệnh health, db, maintenance',
    figs: [['health.png', 'Tab Tình trạng hệ thống trong trang Cài đặt: dung lượng tệp, dung lượng trống, schema SQLite, dữ liệu, theo dõi dài hạn']],
    meaning: [
      'Một hệ thống thu thập chạy dài ngày cần được giám sát: phiên Telegram còn hiệu lực không, ổ đĩa còn chỗ không, bản sao lưu gần nhất là khi nào, dữ liệu cũ có được dọn theo chính sách lưu giữ không.',
    ],
    use: [
      '`health` trả mã thoát **0/1/2** (ổn/cảnh báo/lỗi) để tích hợp với công cụ giám sát. Tuỳ chọn `--json`.',
      '`db backup` sao lưu nhất quán bằng SQLite backup API, có thể **mã hoá** (`--encrypt`). `db restore` khôi phục ra tệp mới.',
      '`db prune` và `maintenance` dọn dữ liệu quá hạn theo chính sách, **mặc định chỉ xem trước**.',
      '`db rescore` chấm lại heuristic cho tin đã lưu sau khi bộ quy tắc thay đổi; mặc định chỉ xem trước, thêm `--yes` để ghi.',
    ],
    steps: [
      'Admin mở **Cài đặt**, tab **Tình trạng hệ thống**, xem các mục cảnh báo màu vàng/đỏ.',
      'Đặt lịch `health` và `db backup --encrypt` bằng cron hoặc công cụ lập lịch.',
      'Định kỳ chạy `db prune` ở chế độ xem trước, kiểm tra rồi mới áp dụng.',
    ],
    cli: [
      'python3 main.py health --json',
      'python3 main.py db backup --encrypt --passphrase-file ~/.backup-pass',
      'python3 main.py db prune --help',
      'python3 main.py maintenance --help',
    ],
    notes: [
      'Bản sao lưu chứa toàn bộ dữ liệu thu thập. Cần lưu khoá mã hoá tách biệt với bản sao lưu.',
    ],
  },
  {
    g: 'E', title: 'Đánh giá heuristic ngoại tuyến', where: 'lệnh eval',
    figs: [],
    meaning: [
      'Ngưỡng 25/60 và bộ dấu hiệu cần được **đo** trên dữ liệu đã gán nhãn, không đặt theo cảm tính. Chức năng này cho phép đơn vị sử dụng tự kiểm tra chất lượng sàng lọc trên dữ liệu của mình.',
    ],
    use: [
      '`eval template` tạo tệp JSONL chưa gán nhãn (quyền 0600) để người duyệt điền nhãn.',
      '`eval run` tính **precision, recall**, mức đồng thuận giữa heuristic, Jev và người duyệt, và quét ngưỡng để thấy đánh đổi giữa bỏ sót và báo động giả.',
      'Có thể dùng trực tiếp kết quả duyệt trong CSDL (`--from-db`).',
    ],
    steps: [
      'Tạo mẫu, gán nhãn một tập tin đại diện (ưu tiên có cả tin bình thường và tin khó).',
      'Chạy đánh giá, đọc bảng quét ngưỡng.',
      'Chỉ điều chỉnh ngưỡng khi có đủ dữ liệu và ghi lại lý do.',
    ],
    cli: [
      'python3 main.py eval template --out nhan.jsonl --from-db data/telegram.sqlite3 --limit 200',
      'python3 main.py eval run --from-db data/telegram.sqlite3 --out eval.json',
    ],
    notes: [
      'Kết quả đánh giá chỉ có giá trị với phân bố dữ liệu đã dùng. Dữ liệu minh hoạ của báo cáo này quá nhỏ để rút ra số đo có ý nghĩa.',
    ],
  },
];

module.exports = { DEMO, groups, features };
