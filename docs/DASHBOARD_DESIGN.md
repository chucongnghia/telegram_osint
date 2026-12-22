# Theme theo nhóm chức năng (2026-12-22)

- **Logo chính** (`logo.svg`, bản có chuyển động nằm inline trong `index.html`): mắt + tâm ngắm kết hợp máy bay giấy trong vòng tròn làm con ngươi. Màu con ngươi theo theme.
- **Ba nhóm, ba màu** (`assets/brand/*.webp`, cắt từ ảnh người dùng cung cấp): Nền tảng = xanh ngọc (Tổng quan, Thu thập, Nguồn, Nhật ký, Cài đặt); Điều tra = vàng (Tin nhắn, Duyệt, Tra cứu hồ sơ, Hồ sơ); Chuyên sâu = đỏ cam (Lan truyền, Ảnh và OCR, Video).
- Mở chức năng nào thì `html[data-theme]` đổi theo nhóm đó: `VIEW_THEMES` trong `js/common.js`, `entrance.js` lặp lại để lần vẽ đầu không nháy màu (có test đối chiếu).
- Màu dữ liệu không theo theme (`--md-data`, `.badge.blue`): nhãn lành tính không được trông như cảnh báo.
- Chuyển động logo chạy ở mức hiệu ứng "đầy đủ"; mức tối giản chỉ còn máy bay bay qua khi đổi theme; tắt hẳn khi chọn Tắt hoặc hệ điều hành yêu cầu giảm chuyển động.

# Giao diện hiện tại (2026-12-08): Material skin

Lớp CSS cuối `style.css` (khối "Material skin") phủ lên các skin cũ theo phong cách biểu mẫu Google / Material Design 3: nền tím nhạt `#f0ebf8`, màu chính `#673ab7`, card trắng bo 8px đổ bóng mức 1, thẻ tiêu đề trang có dải màu 10px phía trên, panel đang thao tác có vạch xanh `#4285f4` bên trái, ô nhập nền xám nhạt gạch chân (focus = gạch chân tím 2px), nút viên thuốc, menu bên dạng viên thuốc, tab gạch chân tím, chip bo 8px, snackbar tối góc dưới trái, hộp thoại bo 28px. Font vẫn là Inter (tự lưu trữ, CSP font-src 'self'). Xoá khối "Material skin" để quay về skin trước.

software
Deal: centred hero; blue-black-cornflower / Geist; pinned-chapters. Adaptation: this deliverable is the working application, not a marketing landing page. Use the client's Telegram-blue reference through Taste's brand generator (#f6f8fb / #ffffff / #192638 / #147bb7, muted corrected to #5e6d84), Geist + Geist Mono, soft radius. The actual workspace replaces the promotional centred hero; persistent sidebar, operational tables, forms and detail dialog are necessary application controls. No shaders, decorative scenes or scroll-pinned chapters: they obstruct the requested restrained dashboard.

# Dashboard design brief

- Product name: **Telegram OSINT System** (đổi tên từ "TínTrạm" ngày 2026-11-19; giữ nguyên logo và bảng màu).
  A project-specific working name, not a claim of affiliation with Telegram. The original mark combines an origami plane and an inspection fold, not a redraw of the Telegram logo.
- Audience: the operator of this local Telegram collection and content-classification project.
- Main action: Thu thập dữ liệu.
- Existing material: real SQLite messages, entities, heuristic analyses, Jev judgments, runs, profiles, local videos and extracted frames. Never seed production to decorate the interface.
- Fact: data counts and charts come from the selected SQLite database. Blank/error/partial states remain explicit. Jev findings indicate content signals (seven call/incitement labels, three display levels), not a legal determination or a calibrated probability of unlawful conduct; every result needs review by an authorized person.
- Enemy: switching between CLI commands and raw SQLite tables without knowing which table holds a result.
- Voice: technical-dry, Vietnamese; precise rather than accusatory; short labels; explain what gets sent to Jev. The product uses 'tin nhắn', 'nguồn', 'nhãn Jev', 'điểm từ khoá' and 'tác vụ' consistently.

# Workspace composition

One application shell, equal content edges, a 232px navigation rail, a 76px top bar, and one active route at a time. At tablet the rail narrows; on mobile it becomes an explicit full-height navigation sheet. The data table's own overflow is bounded, never page-level sideways overflow. Content is readable at rest and with reduced motion.

- overview: four live summary cards; recorded-volume chart and source list; latest messages; evidence coverage and actual task activity. No invented trends or claims of safety.
- messages: paginated text search, Jev and heuristic filters; a detail dialog separates original content, keyword score and Jev history.
- sources: collected sources and their real message counts; direct filtering into messages.
- collection: web/API forms and a separate finite watch configuration; opt-in Jev budget, session selection and task confirmation.
- classify: explicit batch classification, key state and limits; no inferred success on submission.
- video: existing files and real playback, exact-link download, analysis and separate Jev classification; visual/audio gaps remain visible.
- profiles: saved permission-visible profiles, lookup and keyword search forms.
- jobs: queue state, bounded logs, cancellation and real completion/error statuses.
- settings: database information, ephemeral Jev key state and backup action. Never expose session auth keys or persist submitted API keys.

# Interaction and finish checks

Use the unchanged Taste motion layer for button hover/press, focus and the single workspace entrance. No card animation on scroll, no fake live data, no indefinite decorative loops. Functional polling only reflects task state. Keyboard names, visible labels, native dialog focus, error messages and contrast are checked at 1440, 1024, 820, 768 and 390; overflow also checked at 320.

Taste's marketing-only checks (centred sales hero, one promotional section per viewport, footer close and pinned storytelling moment) do not describe an operational dashboard. Record any resulting gate findings honestly; never hide controls from the checker or modify the kit to clear a check.

# Runtime

A separate project dashboard listens only on http://127.0.0.1:8765. It is not a replacement for the DeepSeek Harness GUI at port 3080. Python stdlib backend and local static assets keep the existing CLI dependency-light. Model/network jobs require an explicit action; browsing data does not classify or download anything.

# Scope (Phạm vi và giới hạn)

Public data only; the dashboard never reports or concludes automatically. Call/incitement findings are review signals (`requires_review`) that need an authorized human decision; lawful criticism (`criticism`) stays distinct from calls to action, and narrative/warning content is score-reduced. Classification and audit history are retained so a reviewer can override a result.


## Giao diện theo kafka-ui (2026-11-27)

Giao diện bám ngôn ngữ thiết kế của [provectus/kafka-ui](https://github.com/provectus/kafka-ui):
thang neutral `#f9fafa → #171a1c`, viền `#e3e6e8`, accent chàm `#4c4cff`, trạng thái
xanh `#29a352` / đỏ `#b81414` / vàng `#ffdd57`, font **Inter** (tự host, có subset tiếng Việt),
control cao **32px**, card phẳng bán kính **4px**, menu trái 32px với vạch accent khi active,
tab gạch chân, bảng 13px. Màu/typography gom trong khối "Kafka UI skin" ở cuối `style.css`;
giữ nguyên bố cục sidebar + topbar và toàn bộ ID/hành vi hiện có.
