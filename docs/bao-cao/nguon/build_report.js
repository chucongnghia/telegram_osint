const fs = require('fs');
const path = require('path');
const {
  Document, Packer, Paragraph, TextRun, ImageRun, Table, TableRow, TableCell, HeadingLevel,
  AlignmentType, LevelFormat, WidthType, ShadingType, BorderStyle, PageBreak, Footer,
  PageNumber, NumberFormat, TableOfContents, StyleLevel, SectionType, VerticalAlign, TabStopType,
} = require('docx');
const { DEMO, groups, features } = require('./content');

const SHOTS = path.join(__dirname, 'shots');
const FONT = 'Times New Roman';
const MONO = 'Consolas';
const TEXT_W = 9071; // A4 21cm - 3cm - 2cm = 16cm
const LINE = 312;    // 1.3

// ───── helpers ─────
function runs(text, base = {}) {
  const out = [];
  for (const part of String(text).split(/(\*\*[^*]+\*\*|`[^`]+`)/)) {
    if (!part) continue;
    if (part.startsWith('**')) out.push(new TextRun({ ...base, text: part.slice(2, -2), bold: true }));
    else if (part.startsWith('`')) out.push(new TextRun({ ...base, text: part.slice(1, -1), font: MONO, size: 22 }));
    else out.push(new TextRun({ ...base, text: part }));
  }
  return out;
}
const P = (text, o = {}) => new Paragraph({
  children: runs(text, o.run || {}), alignment: o.align || AlignmentType.JUSTIFIED,
  indent: o.noIndent ? undefined : { firstLine: 567 }, spacing: { after: 120, line: LINE, ...(o.spacing || {}) },
  keepNext: o.keepNext,
});
const Lead = (text) => new Paragraph({ children: runs(text, { bold: true, italics: true }), spacing: { before: 120, after: 60, line: LINE }, keepNext: true });
const bullet = (text, level = 0) => new Paragraph({ children: runs(text), numbering: { reference: 'bullets', level }, alignment: AlignmentType.JUSTIFIED, spacing: { after: 60, line: LINE } });
let stepInstance = 0;
const steps = (items) => { stepInstance += 1; const inst = stepInstance; return items.map(t => new Paragraph({ children: runs(t), numbering: { reference: 'steps', level: 0, instance: inst }, alignment: AlignmentType.JUSTIFIED, spacing: { after: 60, line: LINE } })); };
const code = (lines) => lines.map((l, i) => new Paragraph({
  children: [new TextRun({ text: l, font: MONO, size: 19 })],
  shading: { type: ShadingType.CLEAR, color: 'auto', fill: 'F2F4F7' },
  indent: { left: 284, right: 113 }, spacing: { before: i === 0 ? 60 : 0, after: i === lines.length - 1 ? 120 : 0, line: 252 },
  keepNext: i < lines.length - 1,
}));
const callout = (text) => new Paragraph({
  children: runs(text), alignment: AlignmentType.JUSTIFIED,
  shading: { type: ShadingType.CLEAR, color: 'auto', fill: 'EAF2FB' },
  border: { left: { style: BorderStyle.SINGLE, size: 18, color: '2E6DB4', space: 8 } },
  indent: { left: 227, right: 113 }, spacing: { before: 120, after: 160, line: LINE },
});
const H1 = (text) => new Paragraph({ heading: HeadingLevel.HEADING_1, children: [new TextRun(text)], pageBreakBefore: true });
const H2 = (text) => new Paragraph({ heading: HeadingLevel.HEADING_2, children: [new TextRun(text)] });
const H3 = (text) => new Paragraph({ heading: HeadingLevel.HEADING_3, children: [new TextRun(text)] });
const plainTitle = (text, pageBreak = true) => new Paragraph({
  children: [new TextRun({ text, bold: true, size: 28 })], alignment: AlignmentType.CENTER,
  spacing: { before: 0, after: 240 }, pageBreakBefore: pageBreak,
});

// Figures — numbered per chapter, caption below
const figNo = {}; const figByFile = {};
function pngSize(file) { const b = fs.readFileSync(file); return [b.readUInt32BE(16), b.readUInt32BE(20)]; }
function figure(ch, file, caption, maxW = 600, demo = true) {
  figNo[ch] = (figNo[ch] || 0) + 1;
  const label = `Hình ${ch}.${figNo[ch]}`;
  figByFile[file] = figByFile[file] || label;
  const full = path.join(SHOTS, file);
  const [W, H] = pngSize(full);
  let w = Math.min(maxW, 600); let h = Math.round(w * H / W);
  const maxH = 780; if (h > maxH) { w = Math.round(w * maxH / h); h = maxH; }
  return [
    new Paragraph({ children: [new ImageRun({ type: 'png', data: fs.readFileSync(full), transformation: { width: w, height: h }, altText: { title: label, description: caption, name: file } })],
      alignment: AlignmentType.CENTER, spacing: { before: 120, after: 60 }, keepNext: true }),
    new Paragraph({ style: 'HinhCaption', children: [new TextRun({ text: `${label}. `, bold: true }), new TextRun(caption + (demo ? DEMO : ''))] }),
  ];
}
// Tables — caption above
const tblNo = {};
function tableCaption(ch, caption) {
  tblNo[ch] = (tblNo[ch] || 0) + 1;
  return new Paragraph({ style: 'BangCaption', children: [new TextRun({ text: `Bảng ${ch}.${tblNo[ch]}. `, bold: true }), new TextRun(caption)] });
}
const border = { style: BorderStyle.SINGLE, size: 4, color: '8C96A3' };
const borders = { top: border, bottom: border, left: border, right: border };
function table(widths, header, rows, o = {}) {
  const total = widths.reduce((a, b) => a + b, 0);
  const cell = (t, w, head, i) => new TableCell({
    width: { size: w, type: WidthType.DXA }, borders, verticalAlign: VerticalAlign.CENTER,
    shading: head ? { type: ShadingType.CLEAR, color: 'auto', fill: 'D9E2EE' } : (o.zebra && i % 2 ? { type: ShadingType.CLEAR, color: 'auto', fill: 'F6F8FA' } : undefined),
    margins: { top: 60, bottom: 60, left: 100, right: 100 },
    children: String(t).split('\n').map(line => new Paragraph({
      children: runs(line, { size: 23, bold: head || undefined }),
      alignment: head ? AlignmentType.CENTER : AlignmentType.LEFT, spacing: { after: 20, line: 264 },
    })),
  });
  return new Table({
    width: { size: total, type: WidthType.DXA }, columnWidths: widths,
    rows: [
      new TableRow({ tableHeader: true, cantSplit: true, children: header.map((h, j) => cell(h, widths[j], true, 0)) }),
      ...rows.map((r, i) => new TableRow({ cantSplit: true, children: r.map((t, j) => cell(t, widths[j], false, i)) })),
    ],
  });
}
const spacer = () => new Paragraph({ children: [], spacing: { after: 120 } });

// Resolve {fig:file} references after numbering — pre-pass to assign chapter-3 numbers
(function prenumber() {
  let n = 0; // ch.3 figures in order of features
  for (const g of groups) for (const f of features.filter(x => x.g === g.key)) for (const [file] of f.figs) { n += 1; figByFile[file] = figByFile[file] || `Hình 3.${n}`; }
})();
const resolve = (t) => String(t).replace(/\{fig:([^}]+)\}/g, (_, f) => figByFile[f] || '(hình)');

// ───── Cover ─────
const cover = [
  new Paragraph({ children: [new TextRun({ text: '[TÊN CƠ QUAN / TRƯỜNG]', bold: true, size: 28 })], alignment: AlignmentType.CENTER, spacing: { after: 60 } }),
  new Paragraph({ children: [new TextRun({ text: '[Đơn vị/Lớp]', size: 26 })], alignment: AlignmentType.CENTER, spacing: { after: 60 } }),
  new Paragraph({ children: [new TextRun({ text: '────────────', size: 26 })], alignment: AlignmentType.CENTER, spacing: { after: 1600 } }),
  new Paragraph({ children: [new TextRun({ text: 'BÁO CÁO ĐỀ TÀI', bold: true, size: 36 })], alignment: AlignmentType.CENTER, spacing: { after: 360 } }),
  new Paragraph({ children: [new TextRun({ text: '[Tên đề tài]', bold: true, size: 40 })], alignment: AlignmentType.CENTER, spacing: { after: 240 } }),
  new Paragraph({ children: [new TextRun({ text: 'Hệ thống hỗ trợ trinh sát nguồn mở trên Telegram:', italics: true, size: 28 })], alignment: AlignmentType.CENTER, spacing: { after: 40 } }),
  new Paragraph({ children: [new TextRun({ text: 'phát hiện, phân loại và lập hồ sơ nội dung độc hại đa định dạng', italics: true, size: 28 })], alignment: AlignmentType.CENTER, spacing: { after: 2000 } }),
  ...[['Người thực hiện', '[Người thực hiện]'], ['Người hướng dẫn', '[Người hướng dẫn]'], ['Đơn vị/Lớp', '[Đơn vị/Lớp]']].map(([k, v]) =>
    new Paragraph({ children: [new TextRun({ text: `${k}:`, bold: true }), new TextRun({ text: `\t${v}` })], tabStops: [{ type: TabStopType.LEFT, position: 4300 }], indent: { left: 1700 }, spacing: { after: 120 } })),
  new Paragraph({ children: [new TextRun({ text: '[Năm 2026]', bold: true })], alignment: AlignmentType.CENTER, spacing: { before: 2200 } }),
];

// ───── Front matter ─────
const abbrevs = [
  ['API', 'Application Programming Interface: giao diện lập trình ứng dụng'],
  ['CLI', 'Command-Line Interface: giao diện dòng lệnh'],
  ['CSDL', 'Cơ sở dữ liệu'],
  ['FFmpeg', 'Bộ công cụ xử lý âm thanh/video mã nguồn mở'],
  ['ID', 'Mã định danh số do Telegram cấp cho tài khoản/kênh/nhóm'],
  ['Jev', 'Dịch vụ mô hình phân loại nội dung được hệ thống sử dụng (22 nhãn, 6 nhóm)'],
  ['JSON / JSONL', 'Định dạng dữ liệu văn bản có cấu trúc / mỗi dòng một bản ghi JSON'],
  ['LAN', 'Local Area Network: mạng nội bộ'],
  ['OCR', 'Optical Character Recognition: nhận dạng chữ trong ảnh'],
  ['OSINT', 'Open-Source Intelligence: thu thập, phân tích thông tin từ nguồn mở'],
  ['P10 / P90', 'Phân vị thứ 10 / thứ 90 của một dãy số liệu'],
  ['SHA-256', 'Hàm băm mật mã dùng để kiểm chứng tính toàn vẹn tệp'],
  ['SimHash', 'Kỹ thuật băm giữ tương đồng, dùng phát hiện văn bản gần trùng'],
  ['SQLite', 'Hệ quản trị CSDL nhúng, lưu trong một tệp'],
  ['UI', 'User Interface: giao diện người dùng'],
  ['Whisper', 'Mô hình nhận dạng tiếng nói (phiên âm) mã nguồn mở'],
];
const front = [
  plainTitle('LỜI MỞ ĐẦU'),
  P('Mạng xã hội và ứng dụng nhắn tin đã trở thành kênh chính để thông tin lan truyền, cả thông tin hữu ích lẫn nội dung độc hại: lời kêu gọi gây rối trật tự, kích động bạo lực, phát ngôn thù ghét và phân biệt vùng miền, tin sai lệch, lừa đảo, cờ bạc hay hình ảnh bạo lực. Telegram, với kênh công khai quy mô lớn, nhóm thảo luận và khả năng chuyển tiếp nhanh, là môi trường nơi những nội dung này có thể lan rộng chỉ trong vài giờ.'),
  P('Báo cáo này trình bày một hệ thống phần mềm **hỗ trợ trinh sát nguồn mở** trên Telegram. Hệ thống thu thập nội dung công khai (hoặc trong phạm vi tài khoản được phép truy cập), phân tích văn bản, ảnh, video, lần theo đường lan truyền giữa các nguồn và tổ chức kết quả rà soát thành hồ sơ có thể kiểm chứng. Xuyên suốt thiết kế là một nguyên tắc: **hệ thống chỉ sàng lọc và sắp xếp ưu tiên, còn mọi kết luận do con người đưa ra**.'),
  P('Toàn bộ hình chụp màn hình trong báo cáo được tạo từ một CSDL **minh hoạ, giả lập**: 62 tin nhắn của 7 kênh/nhóm hư cấu (tên có đuôi “_demo” và ghi chú “minh hoạ”). Hình không chứa dữ liệu về người hay tổ chức có thật. Nhãn phân loại Jev trong dữ liệu minh hoạ là kết quả thật của mô hình trên các câu mẫu, được nhập qua quy trình chuẩn của hệ thống; 3 tin bổ sung cho nhóm cờ bạc, lừa đảo (tin #60–#62) chưa gửi Jev nên hiện “Chưa phân loại”.'),
  plainTitle('MỤC LỤC'),
  new TableOfContents('Mục lục', { hyperlink: true, headingStyleRange: '1-3' }),
  plainTitle('DANH MỤC HÌNH'),
  new TableOfContents('Danh mục hình', { hyperlink: true, stylesWithLevels: [new StyleLevel('HinhCaption', 1)] }),
  plainTitle('DANH MỤC BẢNG'),
  new TableOfContents('Danh mục bảng', { hyperlink: true, stylesWithLevels: [new StyleLevel('BangCaption', 1)] }),
  plainTitle('DANH MỤC TỪ VIẾT TẮT'),
  table([2200, 6871], ['Từ viết tắt', 'Ý nghĩa'], abbrevs.map(([a, b]) => [`**${a}**`, b]), { zebra: true }),
];

// Bộ nhãn harm-v6, sinh từ src/telegram_demo/incitement.py (LABEL_GROUPS, LABELS_VI, FLAGGED_LABELS).
const JEV_LABELS = [["Kích động & gây rối trật tự", "call_to_violence", "Kêu gọi bạo lực", "Có"], ["", "call_to_property_damage", "Kêu gọi phá hoại tài sản", "Có"], ["", "obstruct_officials", "Chống người thi hành công vụ", "Có"], ["", "call_against_state", "Kêu gọi chống chính quyền", "Có"], ["", "threat", "Đe doạ", "Có"], ["", "call_to_protest", "Kêu gọi biểu tình/tụ tập", "Không tự gắn cờ"], ["Thù ghét & quấy rối", "regional_discrimination", "Phân biệt vùng miền", "Có"], ["", "hate_speech", "Kích động thù ghét", "Có"], ["", "harassment", "Lăng mạ, bắt nạt cá nhân", "Có"], ["", "doxxing", "Tung thông tin cá nhân", "Có"], ["Thông tin sai lệch", "misinformation", "Tin sai lệch", "Có"], ["", "fabrication", "Bịa đặt, vu khống", "Có"], ["Lừa đảo & giao dịch phi pháp", "scam", "Lừa đảo", "Có"], ["", "gambling", "Cờ bạc, cá độ", "Có"], ["", "illegal_trade", "Mua bán trái phép", "Có"], ["Nội dung gây hại", "graphic_violence", "Hình ảnh bạo lực, máu me", "Có"], ["", "self_harm", "Tự tử, tự gây thương tích", "Có"], ["", "sexual_content", "Khiêu dâm", "Có"], ["Không vi phạm", "criticism", "Phê bình / chính kiến", "Không"], ["", "news_report", "Đưa tin / tường thuật", "Không"], ["", "normal", "Bình thường", "Không"], ["", "insufficient_information", "Không đủ thông tin", "Không"]];

// ───── Chapter 1 ─────
const ch1 = [
  H1('CHƯƠNG 1. ĐẶT VẤN ĐỀ'),
  H2('1.1. Bối cảnh'),
  P('Telegram là một trong những nền tảng nhắn tin phổ biến nhất hiện nay, với hàng trăm triệu người dùng hoạt động mỗi tháng. Khác với ứng dụng nhắn tin thuần tuý, Telegram có **kênh công khai** (một người đăng, không giới hạn người theo dõi), **nhóm** lên tới hàng trăm nghìn thành viên, **nhóm thảo luận** gắn với kênh và tính năng **chuyển tiếp** giữ nguyên nguồn gốc bài đăng. Những đặc điểm đó biến Telegram thành một kênh phát tán thông tin rất hiệu quả.'),
  P('Cùng với thông tin hữu ích, môi trường này cũng bị lợi dụng để đăng tải **nội dung độc hại**: lời kêu gọi tụ tập gây rối, kích động bạo lực, chống người thi hành công vụ; phát ngôn thù ghét, phân biệt vùng miền, bêu riếu cá nhân; tin sai lệch, bịa đặt; lừa đảo, cờ bạc, mua bán hàng cấm; hình ảnh bạo lực, nội dung khiêu dâm hay cổ vũ tự hại. Một số đặc điểm khiến việc theo dõi thủ công trở nên khó khăn:'),
  bullet('**Tốc độ**: một bài đăng có thể được chuyển tiếp qua hàng chục kênh trong vài giờ. Khi phát hiện thủ công, nội dung thường đã lan rộng.'),
  bullet('**Khối lượng**: số kênh, nhóm và bài đăng vượt xa khả năng đọc của một nhóm nhỏ cán bộ.'),
  bullet('**Đa định dạng**: lời kêu gọi được đưa vào ảnh poster, video ngắn, chữ chạy trên hình, hoặc viết không dấu để né bộ lọc.'),
  bullet('**Mạng lưới ẩn**: nhiều kênh trông độc lập nhưng thực tế do cùng một nhóm vận hành, hoặc được thổi phồng số người theo dõi để tạo vẻ có ảnh hưởng.'),
  bullet('**Yêu cầu bằng chứng**: kết quả rà soát phải được lưu vết, có thể kiểm chứng và bàn giao, không chỉ là ảnh chụp màn hình rời rạc.'),
  H2('1.2. Lý do chọn đề tài'),
  P('Từ bối cảnh trên, nhu cầu thực tế là một công cụ giúp người làm nghiệp vụ **thu thập có hệ thống**, **sàng lọc và xếp ưu tiên** nội dung cần đọc, **lần theo đường lan truyền** và **ghi nhận kết quả rà soát** một cách minh bạch. Các công cụ phổ thông (đọc thủ công, tìm kiếm trong ứng dụng, chụp màn hình) không đáp ứng được yêu cầu về khối lượng, khả năng tái lập và lưu vết.'),
  P('Đề tài được chọn vì kết hợp được nhiều kỹ thuật (thu thập dữ liệu, xử lý ngôn ngữ tiếng Việt, OCR, xử lý video, phân tích mạng lưới, quản lý bằng chứng) để giải quyết một bài toán thực tế. Đồng thời đề tài đặt ra yêu cầu thiết kế quan trọng: công cụ phải **hỗ trợ con người** chứ không thay con người ra quyết định, tôn trọng giới hạn pháp lý về truy cập và dữ liệu cá nhân.'),
  H2('1.3. Mục tiêu và phạm vi'),
  Lead('Mục tiêu'),
  bullet('Xây dựng bộ thu thập bài đăng từ kênh/nhóm Telegram theo nguồn, từ khoá và khoảng thời gian, lưu vào CSDL cục bộ có lịch sử lượt chạy.'),
  bullet('Phân tích nội dung văn bản, ảnh và video để chấm điểm, phân loại, xếp ưu tiên nội dung độc hại theo 6 nhóm: kích động, thù ghét, thông tin sai lệch, lừa đảo/phi pháp, nội dung gây hại và không vi phạm.'),
  bullet('Phân tích lan truyền: cụm nội dung gần trùng, đồ thị chuyển tiếp, nguồn chung người vận hành, kiểm tra lượt xem bất thường.'),
  bullet('Cung cấp quy trình duyệt có phân quyền, hồ sơ vụ việc và gói bằng chứng kiểm chứng được.'),
  bullet('Cung cấp dashboard web cục bộ dễ dùng cho người không chuyên kỹ thuật, kèm giao diện dòng lệnh cho tự động hoá.'),
  Lead('Phạm vi'),
  bullet('Nguồn dữ liệu: kênh, nhóm Telegram **công khai**, hoặc nhóm mà tài khoản vận hành đã tham gia một cách hợp lệ.'),
  bullet('Ngôn ngữ: tập trung vào tiếng Việt (có dấu và không dấu).'),
  bullet('Triển khai: chạy trên máy của đơn vị, dữ liệu lưu cục bộ trong SQLite. Dashboard mặc định chỉ truy cập từ chính máy đó.'),
  H2('1.4. Những gì hệ thống không làm'),
  P('Để tránh hiểu sai về năng lực và vai trò của công cụ, cần nêu rõ các giới hạn có chủ đích trong thiết kế:'),
  bullet('**Không tự kết luận vi phạm.** Điểm số, nhãn mô hình và dấu hiệu lan truyền chỉ là tín hiệu sàng lọc. Mọi kết luận được ghi bởi người duyệt có tên, có thời điểm.'),
  bullet('**Không định danh người thật** đằng sau tài khoản, và không thu thập dữ liệu ngoài những gì Telegram công bố cho tài khoản vận hành.'),
  bullet('**Không vượt quyền truy cập**: không bẻ khoá, không khai thác lỗ hổng, không truy cập nhóm khi không được mời.'),
  bullet('**Không tự động hành động** lên nền tảng (báo cáo, chặn, đăng bài, nhắn tin cho người dùng).'),
  bullet('**Không mặc định thu thập dữ liệu nhạy cảm.** Các tuỳ chọn như số điện thoại, nhóm chung (`--sensitive-profile`) phải được bật rõ ràng khi có cơ sở pháp lý.'),
  bullet('**Không gửi dữ liệu ra ngoài khi chưa bật.** Phân loại Jev và mô hình thị giác từ xa là tuỳ chọn, có giới hạn lượt gọi.'),
  callout('**Nguyên tắc xuyên suốt:** hệ thống là công cụ hỗ trợ rà soát. Nó giúp con người đọc đúng thứ cần đọc, nhanh hơn và có lưu vết. Quyết định cuối cùng luôn thuộc về con người.'),
  H2('1.5. Công nghệ sử dụng'),
  tableCaption(1, 'Các công nghệ chính của hệ thống'),
  table([2500, 6571], ['Thành phần', 'Công nghệ và vai trò'], [
    ['Ngôn ngữ', 'Python 3.11 cho toàn bộ phần xử lý, thu thập và máy chủ dashboard'],
    ['Thu thập', 'Đọc trang công khai t.me/s (không đăng nhập); Telethon cho Telegram API (phiên đăng nhập)'],
    ['Lưu trữ', 'SQLite: tin nhắn, nguồn, lượt chạy, kết quả phân tích, duyệt, hồ sơ, nhật ký kiểm toán'],
    ['Phân tích văn bản', 'Bộ quy tắc heuristic tiếng Việt (0–100 điểm); mô hình phân loại Jev (22 nhãn nội dung độc hại, tuỳ chọn)'],
    ['Ảnh, video', 'Tesseract OCR (tiếng Việt); FFmpeg tách khung hình/âm thanh; Whisper phiên âm; mô hình thị giác (tuỳ chọn)'],
    ['Lan truyền', 'SimHash phát hiện nội dung gần trùng; đồ thị chuyển tiếp; trích liên hệ từ mô tả kênh'],
    ['Giao diện', 'Dashboard web cục bộ viết bằng HTML/CSS/JavaScript thuần, không phụ thuộc framework'],
    ['Bảo mật', 'Tài khoản 3 vai trò, nhật ký kiểm toán, sao lưu mã hoá, gói bằng chứng băm SHA-256'],
  ], { zebra: true }),
];

// ───── Chapter 2 ─────
const ch2 = [
  H1('CHƯƠNG 2. TỔNG QUAN HỆ THỐNG'),
  H2('2.1. Kiến trúc tổng thể'),
  P('Hệ thống được tổ chức thành các lớp nối tiếp nhau, từ nguồn dữ liệu đến đầu ra nghiệp vụ (Hình 2.1):'),
  ...figure(2, 'diagram_arch.png', 'Sơ đồ kiến trúc tổng thể của hệ thống', 600, false),
  bullet('**Nguồn dữ liệu**: kênh/nhóm công khai, nhóm tài khoản đã tham gia, gợi ý kênh tương tự và nhóm thảo luận do Telegram cung cấp.'),
  bullet('**Bộ thu thập**: hai bộ thu thập (web và API), chế độ theo dõi dài hạn, bộ lọc khoảng thời gian và giới hạn số tin.'),
  bullet('**Lưu trữ SQLite**: một tệp CSDL chứa tin nhắn, nguồn, hồ sơ nguồn, lịch sử lượt chạy, kết quả phân tích và nhật ký.'),
  bullet('**Phân tích nội dung** (văn bản, ảnh, video) và **trinh sát mạng lưới** (cụm, đồ thị, người vận hành, lượt xem) đọc từ CSDL và ghi kết quả trở lại.'),
  bullet('**Con người duyệt**: xác nhận, bác bỏ, chuyển cấp, ghi chú. Đây là điểm duy nhất tạo ra kết luận.'),
  bullet('**Khai thác**: dashboard web cho người dùng, và các đầu ra nghiệp vụ như hồ sơ vụ việc, gói bằng chứng, cảnh báo, báo cáo định kỳ, sao lưu mã hoá.'),
  P('Mọi chức năng đều dùng được qua **giao diện dòng lệnh** (lệnh `python3 main.py <lệnh>`, xem Phụ lục) để tự động hoá. Phần lớn chức năng cũng có trên **dashboard**, giúp người không chuyên kỹ thuật sử dụng được.'),
  H2('2.2. Các nhóm chức năng'),
  P(`Hệ thống gồm ${features.length} chức năng, chia thành năm nhóm A–E theo thứ tự của quy trình nghiệp vụ (Bảng 2.1). Mỗi chức năng được trình bày chi tiết ở Chương 3.`),
  tableCaption(2, 'Danh sách chức năng theo nhóm'),
  (() => {
    const rows = []; let n = 0;
    for (const g of groups) {
      features.filter(f => f.g === g.key).forEach((f, i) => { n += 1; rows.push([String(n), i === 0 ? `**${g.key}. ${g.name}**` : '', `${g.key}${i + 1}. ${f.title}`, f.where]); });
    }
    return table([600, 2300, 3271, 2900], ['STT', 'Nhóm', 'Chức năng', 'Vị trí (trang / lệnh)'], rows);
  })(),
  H2('2.3. Giao diện dashboard'),
  P('Dashboard chạy trên máy cục bộ (mặc định `http://127.0.0.1:8765`), gồm 12 trang trên thanh điều hướng: **Tổng quan, Tin nhắn, Duyệt, Lan truyền, Nguồn thu thập, Tra cứu hồ sơ, Hồ sơ, Thu thập dữ liệu, Ảnh và OCR, Phân tích video, Nhật ký tác vụ, Cài đặt**. Tình trạng hệ thống (chỉ admin) là một tab trong trang Cài đặt. Phím tắt **Ctrl+K** mở bảng lệnh nhanh để chuyển trang. Giao diện có chế độ sáng/tối; các hình trong báo cáo dùng chế độ sáng.'),
  H2('2.4. Phân quyền người dùng'),
  P('Hệ thống phân ba vai trò theo nguyên tắc **quyền tối thiểu**. Vai trò cao hơn có toàn bộ quyền của vai trò thấp hơn (Bảng 2.2). Mọi thao tác thay đổi dữ liệu đều được ghi vào **nhật ký kiểm toán** kèm tài khoản thực hiện.'),
  tableCaption(2, 'Phân quyền theo vai trò'),
  table([1700, 3686, 3685], ['Vai trò', 'Được phép', 'Đối tượng sử dụng điển hình'], [
    ['**viewer**', 'Xem tổng quan, tin nhắn, lan truyền, nguồn, hồ sơ username, kết quả ảnh/video, nhật ký tác vụ', 'Lãnh đạo, người cần nắm tình hình'],
    ['**reviewer**', 'Như viewer, thêm: ghi kết quả duyệt tin; tạo, sửa, đổi trạng thái hồ sơ vụ việc; xuất và tải gói bằng chứng', 'Cán bộ rà soát nội dung'],
    ['**admin**', 'Như reviewer, thêm: tạo tác vụ thu thập/phân tích, quản lý theo dõi, xoá nguồn/tin, cài đặt, tài khoản, nhật ký kiểm toán, tình trạng hệ thống, bảo trì', 'Quản trị hệ thống'],
  ]),
  spacer(),
  P('Ở dòng lệnh, người vận hành có quyền trên tệp CSDL tương đương admin. Do đó máy chạy hệ thống cũng phải được bảo vệ như dữ liệu mà nó chứa.'),
];

// ───── Chapter 3 ─────
const ch3 = [
  H1('CHƯƠNG 3. CHI TIẾT TỪNG CHỨC NĂNG'),
  P('Mỗi chức năng được trình bày theo cùng một khuôn: **(1) hình minh hoạ**, **(2) ý nghĩa nghiệp vụ**, **(3) công dụng và đầu ra**, **(4) cách sử dụng** từng bước kèm lệnh tương ứng, **(5) lưu ý và giới hạn**. Một số chức năng chỉ có ở dòng lệnh nên không kèm hình.'),
  callout('Hình chụp được tạo từ CSDL minh hoạ gồm 62 tin nhắn của 7 nguồn hư cấu (đuôi “_demo”): Tin Nóng 24H, Điểm Tin Mới, Góc Nhìn Trẻ, Loa Phường Online, Cảnh Báo Tin Giả, Săn Deal Hot và nhóm Hội Bàn Luận. Hệ thống chạy trên một bản sao cô lập, không có phiên Telegram, không gọi mạng. Tên `tk-phu` trong ví dụ lệnh là tên phiên giả định.'),
];
let gi = 0;
for (const g of groups) {
  gi += 1;
  ch3.push(H2(`3.${gi}. Nhóm ${g.key}: ${g.name}`));
  features.filter(f => f.g === g.key).forEach((f, i) => {
    ch3.push(H3(`3.${gi}.${i + 1}. ${g.key}${i + 1}. ${f.title}`));
    if (f.figs.length) for (const [file, cap, w] of f.figs) ch3.push(...figure(3, file, cap, w || 600));
    ch3.push(Lead('Ý nghĩa nghiệp vụ'));
    f.meaning.forEach(t => ch3.push(P(resolve(t))));
    ch3.push(Lead('Công dụng và đầu ra'));
    f.use.forEach(t => ch3.push(bullet(resolve(t))));
    if (f.table === 'jev') {
      ch3.push(tableCaption(3, 'Bộ 22 nhãn phân loại Jev (harm-v6)'));
      ch3.push(table([2100, 2750, 2771, 1450], ['Nhóm', 'Nhãn', 'Ý nghĩa', 'Gắn cờ rà soát'], JEV_LABELS.map(r => [r[0], `\`${r[1]}\``, r[2], r[3]]), { zebra: true }));
      ch3.push(spacer());
    }
    ch3.push(Lead('Cách sử dụng'));
    ch3.push(...steps(f.steps.map(resolve)));
    ch3.push(P('Lệnh tương ứng:', { noIndent: true, keepNext: true, spacing: { before: 60, after: 0 } }));
    ch3.push(...code(f.cli));
    ch3.push(Lead('Lưu ý và giới hạn'));
    f.notes.forEach(t => ch3.push(bullet(resolve(t))));
  });
}

// ───── Chapter 4 ─────
const pipeline = [
  ['B1. Xác định mục tiêu', 'Xác định chủ đề, từ khoá, khoảng thời gian và căn cứ nghiệp vụ, pháp lý của đợt rà soát.', 'Chủ đề “kêu gọi tụ tập gây rối tại trụ sở phường”. Từ khoá: “xuống đường”, “trụ sở phường”, “tin nóng”. Khoảng thời gian 01–14/12/2026.'],
  ['B2. Khám phá nguồn', 'Tìm nguồn theo từ khoá (A1), mở rộng bằng kênh tương tự và nhóm thảo luận (A2), khám phá nhóm kín nếu có căn cứ (A4).', 'Tìm “tin nóng” ra kênh Tin Nóng 24H. Gợi ý tương tự thêm Điểm Tin Mới, Góc Nhìn Trẻ… Nhóm thảo luận Hội Bàn Luận được ghi danh.'],
  ['B3. Thu thập', 'Thu thập bài đăng và hồ sơ nguồn (A3); bật theo dõi dài hạn (A5) cho các nguồn đáng chú ý; tải ảnh/video liên quan.', 'Thu về 62 tin từ 7 nguồn, kèm mô tả kênh, lịch sử người theo dõi, 2 ảnh poster và 1 video.'],
  ['B4. Phân tích nội dung', 'Chấm điểm heuristic (B3), phân loại Jev (B4), OCR ảnh (B5), phân tích video (B6).', 'Heuristic: 7 tin Rủi ro cao, 3 Cần xem xét (trong đó có một quảng cáo cờ bạc và một tin tuyển cộng tác viên “cam kết lợi nhuận”), 52 Thông thường. Tin cảnh báo thủ đoạn lừa đảo chỉ được 12 điểm, không bị gắn cờ. Jev gán nhãn 23 tin. OCR đọc được lời kêu gọi trên poster và gắn với tin 510.'],
  ['B5. Sàng lọc, ưu tiên', 'Lọc tin theo mức độ, nhãn, nguồn (B2); đọc từ tin điểm cao nhất xuống.', 'Lọc “Rủi ro cao” ra tin 510 của Tin Nóng 24H (100 điểm, nhãn Kêu gọi phá hoại tài sản 0,81).'],
  ['B6. Trinh sát mạng lưới', 'Xem cụm nội dung và dòng thời gian (C1, C2), đồ thị chuyển tiếp (C3), tìm nơi khác (C4), người vận hành chung (C5), lượt xem (C6).', 'Câu kêu gọi thuộc cụm 7: 5 nguồn, lan trong 360 phút. 4 kênh chung liên hệ @admin_phuongdong_demo / t.me/+DemoInvite7Xy. Góc Nhìn Trẻ tăng 9.300 → 21.800 người theo dõi trong 2 ngày.'],
  ['B7. Con người duyệt', 'Người duyệt đọc nội dung gốc và ngữ cảnh rồi ghi quyết định (D1). Đây là bước duy nhất tạo kết luận.', 'Tin 510 được xác nhận; tin 312 (Góc Nhìn Trẻ) chuyển cấp; tin 311 cần thêm thông tin.'],
  ['B8. Hồ sơ và báo cáo', 'Gom kết quả vào hồ sơ vụ việc, xuất gói bằng chứng (D2), cảnh báo/báo cáo định kỳ (D3); tiếp tục theo dõi.', 'Hồ sơ “Kêu gọi đập phá trụ sở phường (minh hoạ)” gồm 4 mục và ghi chú, trạng thái in_progress, xuất gói ZIP có manifest SHA-256.'],
];
const ch4 = [
  H1('CHƯƠNG 4. QUY TRÌNH TRINH SÁT (PIPELINE B1→B8)'),
  P('Các chức năng ở Chương 3 được ghép thành một quy trình tám bước, chia ba giai đoạn: **thu thập** (B1–B3), **phân tích** (B4–B6) và **kết luận** (B7–B8). Quy trình có tính lặp: kết quả của B6 (nguồn mới, kênh chung người vận hành) thường dẫn trở lại B2–B3 để mở rộng phạm vi.'),
  ...figure(4, 'diagram_pipeline.png', 'Quy trình trinh sát tám bước: thu thập → phân tích → con người kết luận', 600, false),
  H2('4.1. Mô tả các bước'),
  tableCaption(4, 'Các bước của quy trình và chức năng tương ứng'),
  table([2300, 6771], ['Bước', 'Nội dung và chức năng sử dụng'], pipeline.map(r => [`**${r[0]}**`, r[1]]), { zebra: true }),
  H2('4.2. Ví dụ xuyên suốt trên dữ liệu minh hoạ'),
  P('Để minh hoạ cách quy trình vận hành, phần này đi qua tám bước trên bộ dữ liệu giả lập dùng trong toàn báo cáo. Mọi tên kênh, liên hệ và số liệu đều **hư cấu**.'),
  ...pipeline.flatMap(r => [Lead(r[0]), P(r[2])]),
  callout('**Nhận xét:** trong ví dụ, các tín hiệu tự động (điểm 100, nhãn Jev, cụm 5 nguồn, liên hệ chung, người theo dõi tăng đột biến) chỉ giúp người duyệt tìm nhanh đúng tin cần đọc. Kết luận về tin 510 được ghi bởi tài khoản người duyệt `can_bo_ra_soat`, sau khi đọc nội dung gốc và dòng thời gian lan truyền.'),
  H2('4.3. Nguyên tắc khi áp dụng quy trình'),
  bullet('Ghi rõ căn cứ của đợt rà soát ở B1. Không mở rộng phạm vi ra ngoài căn cứ đó.'),
  bullet('Ưu tiên nguồn công khai. Chỉ dùng nhóm kín (A4) khi có cơ sở pháp lý.'),
  bullet('Ở B5–B6, xem mọi tín hiệu tự động là **gợi ý để đọc**, không phải bằng chứng.'),
  bullet('Ở B7, đọc nội dung gốc và ngữ cảnh trước khi ghi quyết định; ghi căn cứ vào ghi chú.'),
  bullet('Ở B8, chỉ bàn giao gói bằng chứng đã `verify`; lưu trữ và huỷ dữ liệu theo chính sách.'),
];

// ───── Chapter 5 ─────
const ch5 = [
  H1('CHƯƠNG 5. ĐÁNH GIÁ VÀ KẾT LUẬN'),
  H2('5.1. Kết quả đạt được'),
  P(`Hệ thống đã hiện thực đầy đủ ${features.length} chức năng thuộc năm nhóm, cả trên dòng lệnh lẫn dashboard web, và chạy được toàn bộ quy trình B1→B8 trên một máy cục bộ.`),
  tableCaption(5, 'Kết quả kiểm thử tự động'),
  table([3500, 2000, 3571], ['Bộ kiểm thử', 'Kết quả', 'Phạm vi'], [
    ['Kiểm thử Python (unittest)', '1.221 kiểm thử đạt', 'Thu thập, lưu trữ, phân tích, lan truyền, duyệt, hồ sơ, bằng chứng, phân quyền, API dashboard'],
    ['Kiểm thử JavaScript (dashboard)', 'Toàn bộ đạt', 'Hiển thị, bộ lọc, biểu mẫu, tác vụ, bảng lệnh'],
    ['Kiểm thử thủ công trên dữ liệu minh hoạ', 'Đạt', 'Toàn bộ 12 trang dashboard; các hình trong Chương 3'],
  ]),
  spacer(),
  P('**Thử nghiệm bộ quy tắc heuristic trên dữ liệu thật** (21/12/2026, 4.806 tin Telegram đã thu thập, chạy cục bộ, không tốn phí Jev):'),
  bullet('Bộ quy tắc mở rộng cho 22 nhãn gắn cờ thêm 38 tin: 36 quảng cáo nhà cái (đọc lại từng tin, đều đúng) và 2 tin “cam kết lợi nhuận 300%” của một nhóm gọi vốn đầu tư vàng. Không tin nào bị bỏ cờ.'),
  bullet('Đối chiếu với nhãn Jev đã có trên 1.957 tin: heuristic bắt được 8/9 tin Jev gắn “Cờ bạc, cá độ”; ngược lại, nhiều tin chỉ gồm một link nhà cái bị Jev xếp “Không đủ thông tin” nhưng heuristic vẫn bắt được. Hai cách bổ sung cho nhau.'),
  bullet('Trên 1.000 bài tin chiến sự thật, số bài bị gắn nhầm không đổi (7 bài, 2 Rủi ro cao), trong ngưỡng cho phép của bộ kiểm thử hồi quy (≤ 15).'),
  bullet('Lệnh `db rescore` đã chấm lại toàn bộ tin cũ; điểm mới ghi vào một lượt chạy riêng, điểm cũ giữ làm lịch sử.'),
  P('Một số điểm nổi bật về thiết kế:'),
  bullet('**Con người ở trung tâm**: mọi kết luận đi qua bước duyệt có tên và thời điểm; tín hiệu tự động chỉ dùng để xếp ưu tiên.'),
  bullet('**Chi phí kiểm soát được**: heuristic, OCR, SimHash chạy cục bộ, miễn phí. Các dịch vụ có phí (Jev, mô hình từ xa) là tuỳ chọn, có giới hạn lượt và chạy thử trước.'),
  bullet('**Lưu vết và kiểm chứng**: lịch sử lượt chạy, nhật ký kiểm toán, gói bằng chứng SHA-256, sao lưu mã hoá.'),
  bullet('**Dễ dùng**: dashboard tiếng Việt cho người không chuyên; dòng lệnh cho tự động hoá.'),
  H2('5.2. Hạn chế'),
  bullet('**Heuristic dựa trên mẫu câu**: dễ bỏ sót cách diễn đạt mới, tiếng lóng, viết không dấu; không hiểu mỉa mai hay trích dẫn để phản bác. Chỉ 13 trong 22 nhãn có quy tắc; các nhãn cần hiểu ngữ nghĩa (tin sai, bịa đặt, quấy rối, thù ghét, bạo lực ghê rợn) chỉ do Jev gán.'),
  bullet('**Chưa có mẫu thật cho một số nhóm**: mua bán trái phép, phân biệt vùng miền, tung thông tin cá nhân, tự hại, khiêu dâm mới được kiểm bằng kiểm thử tự động, chưa đo trên dữ liệu thật.'),
  bullet('**Một phiên Telegram, một tiến trình**: khi lượt theo dõi dài hạn đang dùng một phiên, tác vụ thu thập khác phải dùng phiên khác hoặc chờ tạm dừng theo dõi.'),
  bullet('**Mô hình có thể sai**: ví dụ câu kêu gọi đập phá viết không dấu chỉ được xếp “Kêu gọi biểu tình/tụ tập” (0,62).'),
  bullet('**Phụ thuộc nền tảng**: giới hạn tốc độ, hạn mức tìm kiếm, số gợi ý kênh tương tự do Telegram quyết định và có thể thay đổi.'),
  bullet('**Phạm vi quan sát**: “bản sớm nhất” hay “nguồn gốc” chỉ đúng trong phạm vi dữ liệu đã thu thập.'),
  bullet('**OCR và phiên âm** kém với ảnh mờ, chữ cách điệu, giọng địa phương, nhạc nền.'),
  bullet('**Dấu hiệu lượt xem/người vận hành** có thể có giải thích hợp lệ (quảng cáo, dịch vụ quản trị chung).'),
  bullet('**Giao diện**: còn vài điểm cần hoàn thiện, như cột “Hành động” của bảng kiểm tra lượt xem bị khuất khi bảng rộng và ngày tháng dạng ISO ở chi tiết dấu hiệu.'),
  H2('5.3. Vấn đề pháp lý và đạo đức'),
  P('Việc thu thập, xử lý dữ liệu trên mạng xã hội phải tuân thủ quy định pháp luật về an ninh mạng và bảo vệ dữ liệu cá nhân, cũng như điều khoản sử dụng của nền tảng. Hệ thống được thiết kế để hỗ trợ việc tuân thủ:'),
  bullet('Chỉ thu thập nguồn công khai hoặc nhóm tài khoản đã tham gia hợp lệ. Tham gia nhóm kín có cảnh báo và giới hạn mặc định.'),
  bullet('Không thu thập dữ liệu nhạy cảm theo mặc định. Không định danh người thật. Không tự động hành động lên nền tảng.'),
  bullet('Phân quyền, nhật ký kiểm toán, sao lưu mã hoá, chính sách lưu giữ và dọn dữ liệu quá hạn.'),
  bullet('Người dùng hệ thống chịu trách nhiệm về **căn cứ pháp lý** của từng đợt rà soát và về kết luận mình ghi nhận.'),
  callout('Phê bình, chính kiến và lời mời tụ tập ôn hoà **không** bị hệ thống coi là tín hiệu cần gắn cờ. Thiết kế này nhằm tránh việc công cụ bị dùng để theo dõi ý kiến hợp pháp.'),
  H2('5.4. Hướng phát triển'),
  bullet('**Mở rộng nguồn liên kết**: thu thập và phân tích bài viết telegra.ph mà kênh dẫn tới, nơi thường chứa nội dung dài.'),
  bullet('**Ngày tạo kênh**: ước lượng tuổi kênh để kết hợp với dấu hiệu người theo dõi tăng đột biến.'),
  bullet('Cải thiện heuristic cho văn bản không dấu và tiếng lóng, dựa trên kết quả đánh giá ngoại tuyến (E5).'),
  bullet('Cho tác vụ thu thập dùng chung kết nối của bộ theo dõi dài hạn, để thu thập và theo dõi chạy song song trên cùng một tài khoản.'),
  bullet('Thu thập mẫu thật để đo các nhóm nhãn chưa có dữ liệu (mục 5.2).'),
  bullet('Hoàn thiện các điểm giao diện nêu ở mục 5.2.'),
  H2('5.5. Kết luận'),
  P(`Đề tài đã xây dựng một hệ thống hỗ trợ trinh sát nguồn mở trên Telegram, bao trùm toàn bộ quy trình từ khám phá nguồn, thu thập, phân tích nội dung đa định dạng, phân tích mạng lưới lan truyền đến rà soát và lập hồ sơ bằng chứng. Với ${features.length} chức năng và hơn một nghìn kiểm thử tự động, hệ thống giúp người làm nghiệp vụ xử lý khối lượng nội dung lớn hơn, nhanh hơn và có lưu vết.`),
  P('Điều quan trọng nhất là hệ thống được thiết kế như một **công cụ hỗ trợ**: nó sàng lọc, xếp ưu tiên và tổ chức thông tin, còn việc đánh giá và kết luận luôn thuộc về con người, trong khuôn khổ pháp luật.'),
];

// ───── References & appendix ─────
const refs = [
  'Telegram. Telegram API documentation. https://core.telegram.org/api',
  'Telethon. Telethon documentation (Pure Python 3 MTProto API Telegram client library). https://docs.telethon.dev',
  'SQLite. SQLite documentation, Online Backup API. https://www.sqlite.org/docs.html',
  'Tesseract OCR. Tesseract documentation. https://tesseract-ocr.github.io',
  'FFmpeg. FFmpeg documentation. https://ffmpeg.org/documentation.html',
  'Radford, A. et al. (2022). Robust Speech Recognition via Large-Scale Weak Supervision (Whisper). arXiv:2212.04356.',
  'Charikar, M. S. (2002). Similarity estimation techniques from rounding algorithms. Proceedings of STOC 2002.',
  'Manku, G. S., Jain, A., Das Sarma, A. (2007). Detecting near-duplicates for web crawling. Proceedings of WWW 2007.',
  'OHCHR & Human Rights Center, UC Berkeley (2022). Berkeley Protocol on Digital Open Source Investigations.',
  'Quốc hội (2018). Luật An ninh mạng, Luật số 24/2018/QH14.',
  'Chính phủ (2023). Nghị định 13/2023/NĐ-CP về bảo vệ dữ liệu cá nhân.',
  'Quốc hội (2025). Luật Bảo vệ dữ liệu cá nhân, Luật số 91/2025/QH15.',
];
const cliRows = [
  ['web', 'Thu thập kênh công khai, không cần đăng nhập', 'web --channel tin_nong_24h_demo --limit 200'],
  ['api', 'Đăng nhập, thu thập bằng Telegram API; kênh tương tự; nhóm liên kết', 'api --login --session tk-phu'],
  ['groups', 'Khám phá, tham gia, đọc nhóm kín (3 bước)', 'groups --discover --channel @kenh'],
  ['search', 'Tìm username theo từ khoá', 'search --keyword "tin nóng"'],
  ['profile', 'Tra hồ sơ username', 'profile --user ten_kenh'],
  ['watch', 'Theo dõi dài hạn (add, set, config, list, run)', 'watch add @kenh --since now'],
  ['download', 'Tải ảnh/video (tuỳ chọn cả album) theo link bài đăng', 'download https://t.me/kenh/123 --album'],
  ['classify', 'Phân loại Jev (run, prepare, apply, results)', 'classify results'],
  ['image', 'Phân tích ảnh: OCR, mô tả', 'image analyze anh.png --ocr-language vie'],
  ['video', 'Phân tích video: khung hình, Whisper, OCR', 'video analyze clip.mp4 --ocr'],
  ['spread', 'Lan truyền (graph, clusters, search, quota)', 'spread clusters --min-sources 2'],
  ['case', 'Hồ sơ vụ việc và gói bằng chứng', 'case export 1 --out exports/'],
  ['alerts', 'Cảnh báo tin mới cần duyệt', 'alerts run'],
  ['report', 'Báo cáo định kỳ tuần/tháng', 'report --period week --format md'],
  ['db', 'Quản lý SQLite: init, stats, runs, messages, backup, restore, prune, rescore…', 'db rescore --yes'],
  ['eval', 'Đánh giá heuristic ngoại tuyến', 'eval run --from-db data/telegram.sqlite3'],
  ['dashboard', 'Mở dashboard cục bộ', 'dashboard --open'],
  ['users', 'Tài khoản, phân quyền, nhật ký kiểm toán', 'users add ten --role reviewer'],
  ['health', 'Tình trạng hệ thống, mã thoát 0/1/2 (trên dashboard: Cài đặt › Tình trạng hệ thống)', 'health --json'],
  ['maintenance', 'Bảo trì định kỳ, chính sách lưu giữ', 'maintenance --help'],
];
const tail = [
  H1('TÀI LIỆU THAM KHẢO'),
  ...refs.map((r, i) => new Paragraph({ children: [new TextRun(`[${i + 1}] ${r}`)], indent: { left: 567, hanging: 567 }, spacing: { after: 100, line: LINE } })),
  H1('PHỤ LỤC. CÁC LỆNH DÒNG LỆNH'),
  P('Mọi lệnh chạy dưới dạng `python3 main.py <lệnh> [tuỳ chọn]`. Dùng `python3 main.py <lệnh> --help` để xem đầy đủ tuỳ chọn. Hầu hết lệnh nhận `--db FILE` để chọn CSDL (mặc định `data/telegram.sqlite3`).'),
  tableCaption('PL', 'Danh sách lệnh của hệ thống'),
  table([1600, 3700, 3771], ['Lệnh', 'Mục đích', 'Ví dụ (sau python3 main.py)'], cliRows.map(r => [`\`${r[0]}\``, r[1], `\`${r[2]}\``]), { zebra: true }),
  spacer(),
  Lead('Quy trình mẫu từ đầu đến cuối'),
  ...code([
    'python3 main.py users add quan_tri --role admin --password-stdin',
    'python3 main.py api --login --session tk-phu',
    'python3 main.py search --api --keyword "tin nóng" --session tk-phu',
    'python3 main.py api --channel @tin_nong_24h_demo --similar-channels-only --session tk-phu',
    'python3 main.py api --channel @tin_nong_24h_demo --session tk-phu --since 2026-12-01 \\',
    '    --media-dir media/telegram_downloads --ocr',
    'python3 main.py classify prepare --keyword "xuống đường" --out json_folder/jev_req.json',
    'python3 main.py spread clusters --min-sources 2',
    'python3 main.py dashboard --open      # duyệt tin, lập hồ sơ trên giao diện',
    'python3 main.py case export 1 --out exports/',
    'python3 main.py db backup --encrypt --passphrase-file ~/.backup-pass',
  ]),
];

// ───── Document ─────
const footer = new Footer({ children: [new Paragraph({ alignment: AlignmentType.CENTER, children: [new TextRun({ children: [PageNumber.CURRENT], size: 24 })] })] });
const page = { size: { width: 11906, height: 16838 }, margin: { top: 1134, bottom: 1134, left: 1701, right: 1134, footer: 567 } };

const doc = new Document({
  creator: 'Telegram OSINT System', title: 'Báo cáo hệ thống hỗ trợ trinh sát nguồn mở trên Telegram',
  features: { updateFields: true },
  styles: {
    default: { document: { run: { font: FONT, size: 26 }, paragraph: { spacing: { line: LINE } } } },
    paragraphStyles: [
      { id: 'Heading1', name: 'Heading 1', basedOn: 'Normal', next: 'Normal', quickFormat: true,
        run: { font: FONT, size: 28, bold: true, color: '000000' }, paragraph: { alignment: AlignmentType.CENTER, spacing: { before: 0, after: 360 }, keepNext: true, outlineLevel: 0 } },
      { id: 'Heading2', name: 'Heading 2', basedOn: 'Normal', next: 'Normal', quickFormat: true,
        run: { font: FONT, size: 26, bold: true, color: '000000' }, paragraph: { spacing: { before: 280, after: 120 }, keepNext: true, outlineLevel: 1 } },
      { id: 'Heading3', name: 'Heading 3', basedOn: 'Normal', next: 'Normal', quickFormat: true,
        run: { font: FONT, size: 26, bold: true, italics: true, color: '000000' }, paragraph: { spacing: { before: 240, after: 100 }, keepNext: true, outlineLevel: 2 } },
      { id: 'HinhCaption', name: 'Chú thích hình', basedOn: 'Normal', next: 'Normal', quickFormat: true,
        run: { font: FONT, size: 24, italics: true }, paragraph: { alignment: AlignmentType.CENTER, spacing: { before: 60, after: 240, line: 276 } } },
      { id: 'BangCaption', name: 'Chú thích bảng', basedOn: 'Normal', next: 'Normal', quickFormat: true,
        run: { font: FONT, size: 24, italics: true }, paragraph: { alignment: AlignmentType.CENTER, spacing: { before: 200, after: 80, line: 276 }, keepNext: true } },
    ],
  },
  numbering: { config: [
    { reference: 'bullets', levels: [
      { level: 0, format: LevelFormat.BULLET, text: '•', alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 720, hanging: 360 } } } },
      { level: 1, format: LevelFormat.BULLET, text: '–', alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 1080, hanging: 360 } } } },
    ] },
    { reference: 'steps', levels: [
      { level: 0, format: LevelFormat.DECIMAL, text: 'Bước %1.', alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 1134, hanging: 851 } } } },
    ] },
  ] },
  sections: [
    { properties: { page }, children: cover },
    { properties: { page: { ...page, pageNumbers: { start: 1, formatType: NumberFormat.LOWER_ROMAN } }, type: SectionType.NEXT_PAGE },
      footers: { default: footer }, children: front },
    { properties: { page: { ...page, pageNumbers: { start: 1, formatType: NumberFormat.DECIMAL } }, type: SectionType.NEXT_PAGE },
      footers: { default: footer }, children: [...ch1, ...ch2, ...ch3, ...ch4, ...ch5, ...tail] },
  ],
});

const out = process.argv[2] || path.join(__dirname, 'Bao_cao_Telegram_OSINT.docx');
Packer.toBuffer(doc).then(buf => { fs.writeFileSync(out, buf); console.log('wrote', out, buf.length, 'bytes; figures', JSON.stringify(figNo), 'tables', JSON.stringify(tblNo)); });
