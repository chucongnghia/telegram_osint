<!-- eval_seed.jsonl chỉ tái sử dụng câu và kỳ vọng trong test để chạy thử harness;
     không phải benchmark thực, không dùng kết quả seed để chọn ngưỡng triển khai. -->
# Đánh giá heuristic ngoại tuyến

Harness dùng thư viện chuẩn Python, gọi `incitement.assess(text)` trực tiếp, không
gọi Telegram/Jev và không sửa SQLite. Nó đo điểm **từng tin nhắn**; chưa đánh giá
công thức `group_score` vì chưa có nhãn và đơn vị lấy mẫu ở cấp nhóm. Không suy ra
chất lượng điểm nhóm từ kết quả tin nhắn.

## Tạo tập dữ liệu thật

1. Lấy tối thiểu **300 tin nhắn**, gồm nhiều nguồn, thời gian, thể loại và các ca
   khó: câu phủ định, trích dẫn, bản tin, tiếng Việt không dấu, từ đa nghĩa.
   Tách tập hiệu chỉnh và tập kiểm tra giữ kín theo nguồn/thời gian; tránh các
   bản sao hoặc cùng một sự kiện rơi vào cả hai tập.
2. Tạo mẫu trong `json_folder/`:

   ```sh
   python3 main.py eval template --out json_folder/eval_template.jsonl \
     --from-db data/telegram.sqlite3 --limit 300 --random-seed 42
   ```

   Mẫu lấy từ `messages.text`, chấm lại với heuristic hiện tại và ngưỡng
   `THRESHOLD_SUSPICIOUS`, lấy khoảng nửa có cờ và nửa không có cờ. N lẻ ưu tiên
   thêm một tin có cờ. Thiếu một tầng thì bù từ tầng kia; thiếu tổng số thì xuất
   tất cả tin có văn bản không rỗng. Lấy mẫu ngẫu nhiên không lặp ID, tái lập
   được theo seed và snapshot DB; thứ tự được trộn, không đưa điểm vào mẫu để
   tránh định hướng người duyệt. Hai tin có ID khác nhau vẫn có thể trùng text:
   cần rà soát bản sao trước khi chia tập. Không có `--from-db` thì ghi tệp rỗng.
3. Hai người **gán nhãn độc lập** trên cùng các ID/text, không xem điểm máy hoặc
   đáp án của nhau. Lưu riêng `json_folder/eval_annotator_a.jsonl` và
   `json_folder/eval_annotator_b.jsonl`. ID mẫu là khóa `messages.id` dạng chuỗi;
   khi gộp nhiều DB, thêm tiền tố nguồn giống nhau cho cả hai người để tránh
   trùng ID. Giữ nguyên text giữa các bản gán nhãn.
4. So sánh bất đồng, ghi lý do và nhờ người thứ ba phân xử theo hướng dẫn đã thống
   nhất. Giữ hai tệp độc lập để đo đồng thuận **trước** phân xử. Tạo tệp
   `eval_adjudicated.jsonl` riêng, mỗi ID một quyết định cuối và annotator là người
   phân xử. Chạy metric trên tệp này riêng; không trộn quyết định cuối vào hai
   phiếu gốc vì sẽ thay đổi cả đa số và đo đồng thuận. Nếu sửa hướng dẫn, cho hai
   người gán nhãn lại độc lập các ca bị ảnh hưởng.
5. **Không commit văn bản tin nhắn thật**, kể cả báo cáo chứa lỗi mẫu. Tệp mẫu và
   nhãn phải ở `json_folder/eval_*.jsonl` (đã gitignore); báo cáo có thể lưu ở
   `json_folder/eval_report.json` (cũng đã gitignore). Mọi tệp đầu ra của CLI đều
   ghi nguyên tử, quyền `0600`.
   Không sao chép dữ liệu thật sang fixture test hoặc tài liệu.

Mẫu phân tầng 50/50 hữu ích để tìm lỗi nhưng làm thay đổi tỷ lệ nền, nên precision
đo được không đại diện trực tiếp cho luồng thật. Dùng thêm tập ngẫu nhiên đại diện
cho lưu lượng triển khai để xác nhận ngưỡng; harness hiện không hiệu chỉnh trọng số
lấy mẫu. Ghi lại nguồn, thời điểm, phiên bản hướng dẫn và quy trình lấy mẫu riêng.

## Duyệt trong dashboard → xuất/chạy đánh giá

Backend dashboard có hàng đợi `GET /api/reviews?status=pending`: tin có cờ từ
heuristic mới nhất (đủ điểm **và** thuộc `FLAGGED_LABELS`) hoặc nhãn Jev mới nhất
thuộc `FLAGGED_LABELS`, chưa có phiếu duyệt nào. Kêu gọi biểu tình đơn thuần không
tự vào hàng đợi. Có thể lọc `source` (ID nguồn), `min_score` (0–100), đổi
`order=score|recent`, `limit` (1–100), `offset`, hoặc chọn `status=all`/trạng thái.
Kết quả gồm tóm tắt tin, `review` hiện tại và `review_stats` theo **tin nhắn**;
`GET /api/message?id=...` trả lịch sử `reviews`, mới nhất trước.

Khi duyệt trong dashboard, gửi `POST /api/review` với `db`, `message_id`,
`status`, `reviewer`; thêm `label`, `flag`, `note` khi có kết luận. API dùng cùng
token/kiểm tra origin với các POST khác. Phần giao diện duyệt được triển khai
riêng; các endpoint này là hợp đồng backend cho giao diện.

| Trạng thái | Khi không nhập `flag` |
| --- | --- |
| `confirmed`, `escalated` | Xuất `flag:true`. |
| `false_positive`, `dismissed` | Xuất `flag:false`. |
| `needs_more_info` | Bỏ qua khi xuất; chỉ xuất nếu có `flag` rõ ràng. |

Chọn `label` trong 22 nhãn bên dưới; label và flag là hai phán đoán độc lập.
`reviewer` bắt buộc, 1–64 ký tự, hiện do client cung cấp (chưa xác thực tài khoản);
`note` tối đa 2000 ký tự. Mỗi lần gửi thêm một phiếu bền vững, giữ tác giả,
thời điểm, điểm/nhóm/phiên bản heuristic, nhãn Jev và SHA-256 của văn bản lúc duyệt.
Thu thập lại cùng tin giữ lịch sử. Xóa tin/nguồn hoặc dọn dữ liệu cũ xóa cả phiếu.
DB schema v8 hỗ trợ duyệt; GET trên DB cũ chỉ đọc, trả
`reviews_supported:false`, `review:null`, không tự nâng cấp. Thao tác ghi qua
storage (bao gồm POST duyệt) sẽ nâng cấp cộng thêm bảng.

```sh
python3 main.py eval export-reviews --db data/telegram.sqlite3 \
  --out json_folder/eval_reviews.jsonl
python3 main.py eval export-reviews --db data/telegram.sqlite3 \
  --since 2026-12-01T00:00:00Z --reviewer reviewer_a \
  --out json_folder/eval_reviewer_a.jsonl
python3 main.py eval run --from-db data/telegram.sqlite3 \
  --out json_folder/eval_report.json
# Hoặc chạy cùng dữ liệu đã xuất:
python3 main.py eval run --labels json_folder/eval_reviews.jsonl
```

Export và `run --from-db` dùng cùng bộ lọc trong bộ nhớ, mở SQLite chỉ đọc, không
nâng cấp. Chọn phiếu mới nhất của **từng (tin, reviewer)**, rồi mới lọc
`--since` (bao gồm mốc thời gian) / `--reviewer`; thời gian ISO không có múi giờ
được hiểu là UTC. Không quay lại phiếu cũ nếu phiếu mới thiếu nhãn. Mỗi dòng đúng
định dạng `load_labels`: `id="db:<messages.id>"`, `text`, `label`, boolean `flag`,
`annotator=reviewer`, `notes=note`. Tệp ghi nguyên tử với quyền `0600`.

CLI in `exported`, `skipped_text_changed`, `skipped_no_label`, `skipped_no_flag`;
mỗi phiếu bị loại được đếm ở lý do đầu tiên theo thứ tự trên. Nếu SHA-256 không
khớp văn bản hiện tại, bỏ phiếu đó và in cảnh báo, không gán kết luận cũ cho bản
đã sửa. Cần duyệt lại bản mới. Tiền tố `db:` chỉ phân biệt kiểu ID; khi gộp nhiều
DB phải đổi thành tiền tố riêng cho từng DB để tránh trùng ID.

Hàng đợi ưu tiên tin có cờ và người duyệt thấy kết quả máy, nên các phiếu này
hữu ích cho vận hành/tìm lỗi nhưng có thiên lệch chọn mẫu và định hướng.
Vẫn cần tập đại diện với gán nhãn độc lập để đo chất lượng triển khai.

## Định dạng và hướng dẫn gán nhãn

Mỗi dòng JSONL là một object; `notes` tùy chọn, các trường còn lại bắt buộc:

```json
{"id":"nguon_a:123","text":"văn bản cần duyệt","label":"insufficient_information","flag":false,"annotator":"a","notes":"Thiếu ngữ cảnh"}
```

Nhiều người có thể gán cùng ID, mỗi người một dòng. Không lặp cặp
`(id, annotator)`, kể cả giữa các tệp. Cùng ID phải có text giống hệt. Tệp chưa điền
(`label:""`, `flag:null`, `annotator:""`) bị từ chối khi `run`; hoàn tất gán nhãn
trước. Dòng trắng được bỏ qua, JSONL không hỗ trợ dòng comment.

Theo `LABEL_GROUPS`, `LABELS_VI`, `CRITERIA` và `RUBRIC_INSTRUCTIONS` trong
`src/telegram_demo/incitement.py`, chọn một trong đúng **22 nhãn** (bộ `harm-v6`):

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

Chỉ kết luận từ điều văn bản thể hiện rõ; không suy đoán từ cảm xúc,
quan điểm hay danh tính. Nếu nhiều nhãn có thể đúng, ghi các phương án trong
`notes` để phân xử, rồi chọn nhãn nghiêm trọng nhất theo thứ tự ưu tiên trong rubric.
Heuristic từ khoá chỉ chấm nhóm kích động, nên ma trận nhầm lẫn của heuristic với các nhãn
nhóm khác chủ yếu để đối chiếu, không phải mục tiêu của heuristic.

`flag` là câu hỏi độc lập: **người duyệt có cần xem lại tin này không?** Không lấy
ngưỡng điểm hoặc nhãn máy làm đáp án. Phê bình/chính kiến và tường thuật bình thường
không tự động cần gắn cờ; lời kêu gọi/đe dọa rõ hoặc thiếu ngữ cảnh cần xem lại phải
được xử lý nhất quán. `call_to_protest` tự nó không phải kết luận vi phạm pháp luật.
Máy chỉ xếp hạng; con người quyết định cuối cùng.

Danh sách hiện tại **không có `normal`**. `Normal` là mức điểm, không phải nhãn.
Scorer có thể trả `category=None`, giữ nguyên thành cột `__none__` trong báo cáo,
không ép thành một nhãn vàng. Với văn bản hoàn toàn vô hại mà rubric chưa có nhãn
phù hợp, thống nhất quy ước `insufficient_information`, `flag:false`, ghi rõ
“vô hại/ngoài phạm vi rubric” trong notes và tách ca này khi đọc metric nhãn. Đây
là hạn chế của ontology hiện có, không phải bằng chứng rằng tin đó đáng ngờ.

Fixture `tests/fixtures/eval_seed.jsonl` chỉ lấy nguyên văn từ
`tests/test_incitement.py`, với kỳ vọng cờ/nhóm đã được test kiểm tra. Notes trỏ về
test gốc; các câu Normal không có nhãn được mã hóa theo quy ước trên. Không có dữ
liệu thu thập mới hoặc câu mới. **Seed chỉ chạy thử harness, không phải benchmark
thực và không dùng để hiệu chỉnh ngưỡng.**

## Chạy và đọc báo cáo

```sh
python3 main.py eval run --labels tests/fixtures/eval_seed.jsonl
python3 main.py eval run \
  --labels json_folder/eval_annotator_a.jsonl \
  --labels json_folder/eval_annotator_b.jsonl \
  --out json_folder/eval_report.json
```

Stdout có bảng ngắn tiếng Việt. JSON đầy đủ gồm:

| Trường | Cách đọc |
| --- | --- |
| `rubric_version`, `methods` | Phiên bản scorer và quy tắc tính; ghi lại cùng dữ liệu mỗi lần chạy. |
| `votes` | Mỗi ID một mẫu; nhãn và flag lấy giá trị nhiều phiếu nhất độc lập. Giá trị đứng đầu duy nhất thắng (không yêu cầu quá 50% với nhãn nhiều lớp). Hòa ở một trong hai trường thì loại toàn ID khỏi mọi metric/sweep/lỗi; đếm riêng label/flag nên hai số này có thể chồng lấp. |
| `binary.suspicious`, `binary.high_risk` | Hai cách dự đoán cờ bằng `score >= 25` và `>= 60` (đọc hằng số hiện tại); cùng so với gold flag, không phải gold riêng cho High-risk. TP/FP/FN/TN là số tin duyệt đúng/duyệt nhầm/bỏ sót/loại đúng. |
| `precision`, `recall`, `f1` | Precision = TP/(TP+FP), recall = TP/(TP+FN), F1 = 2TP/(2TP+FP+FN). Giá trị 0..1. |
| `*_ci95` | Precision/recall: khoảng Wilson hai phía 95%. F1 không phải tỷ lệ nhị thức: dùng khoảng bao xấp xỉ bảo thủ từ trung bình điều hòa các cận Wilson P/R 97.5%, kết hợp Bonferroni cho mức ít nhất xấp xỉ 95%; không gọi đây là khoảng Wilson nhị thức trực tiếp của F1. |
| `categories.confusion` | Hàng = gold label, cột = dự đoán category, gồm `__none__`. Giữ đủ nhãn kể cả không có mẫu. |
| `categories.per_category` | Precision/recall một nhãn so với các nhãn còn lại, kèm số mẫu gold (`support`) và số dự đoán (`predicted`). |
| `agreement` | Trên phiếu độc lập trước khi loại hòa: mỗi cặp người tính percent agreement (0..100) và Cohen kappa trên ID chung; nhiều người lấy trung bình không trọng số của các cặp. Bảng 2×2: hàng người thứ nhất, cột người thứ hai, thứ tự false/true. |
| `threshold_sweep` | Các ngưỡng 0..100 bước 5, TP/FP/FN/TN, P/R/F1 và khoảng; F1 bằng nhau chọn ngưỡng thấp nhất. |
| `false_positives`, `false_negatives` | Trong từng mức binary: tối đa 10 lỗi mỗi loại; FP điểm cao nhất trước, FN điểm thấp nhất trước, text tối đa 200 ký tự. Có thể chứa thông tin cá nhân. |

`null` / dấu `—` nghĩa là không xác định vì mẫu số bằng 0, không phải chất lượng
hoàn hảo. F1 bằng 0 nếu còn FP/FN, và null nếu TP=FP=FN=0. F1 interval null nếu
không thể xác định một trong hai khoảng P/R. Kappa null nếu không có cặp hoặc
cả hai người chỉ chọn cùng một giá trị; bỏ các kappa không xác định khỏi trung
bình và xem `defined_kappa_pairs`. Kappa có thể âm; cần xem cả tỷ lệ nền và số ID
chung. Nhiều người có thể có tập ID chung khác nhau nên xem từng cặp trước khi
đọc trung bình. Không có dữ liệu vẫn xuất báo cáo rỗng với các metric null.

## Chọn ngưỡng

Trên tập hiệu chỉnh, xem `best_f1_threshold` nếu cần cân bằng precision/recall.
`lowest_precision_90_threshold` là ngưỡng thấp nhất có **ước lượng điểm** precision
≥0.9; không có thì null. Chỉ vài dự đoán đúng cũng có thể đạt 1.0, nên kiểm tra số
mẫu và cận dưới Wilson; đạt mục tiêu này không bảo đảm precision thật ≥0.9.

Nếu chi phí bỏ sót lớn, ưu tiên recall và cân đối sức xử lý của người duyệt. Nếu
chi phí báo động giả lớn, đặt mục tiêu precision cùng số dự đoán tối thiểu đủ tin
cậy. Xem các lỗi và ma trận nhãn để hiểu ngưỡng có che một lỗi rubric hay không.
Quét ngưỡng không sửa trọng số/công thức chấm hay các hằng số trong mã.

Chốt ngưỡng trên tập hiệu chỉnh rồi chỉ đo một lần trên tập kiểm tra giữ kín,
đại diện cho luồng thật. Báo cả hai ngưỡng hiện hành, ngưỡng đề xuất, độ phủ lớp,
khoảng tin cậy và đồng thuận người gán nhãn. Chỉ thay ngưỡng hoặc công thức sau
khi đánh giá trên dữ liệu thật; không dùng seed hay F1 tối ưu trên chính tập kiểm
tra để tuyên bố cải thiện.
