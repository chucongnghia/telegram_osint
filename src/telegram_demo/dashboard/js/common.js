import { fxAnimate, fxDone, fxEase, fxFlip, fxOn, fxTime } from './fx.js';
/* Local dashboard client. Only the review module remembers a reviewer name; credentials stay server-side. */
export const $ = (selector, scope = document) => scope.querySelector(selector);
export const $$ = (selector, scope = document) => [...scope.querySelectorAll(selector)];
export const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
export const number = (value) => Number.isFinite(Number(value)) ? new Intl.NumberFormat('vi-VN').format(Number(value)) : '—';
export const list = (value) => Array.isArray(value) ? value : [];
export const pretty = (value) => typeof value === 'string' ? value : JSON.stringify(value ?? null, null, 2);
export const date = (value) => {
  if (!value) return 'Chưa ghi nhận';
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleString('vi-VN');
};
export const LABELS = Object.freeze({
  call_to_violence: 'Kêu gọi bạo lực',
  call_to_property_damage: 'Kêu gọi phá hoại tài sản',
  obstruct_officials: 'Chống người thi hành công vụ',
  call_against_state: 'Kêu gọi chống chính quyền',
  threat: 'Đe doạ',
  call_to_protest: 'Kêu gọi biểu tình/tụ tập',
  regional_discrimination: 'Phân biệt vùng miền',
  hate_speech: 'Kích động thù ghét',
  harassment: 'Lăng mạ, bắt nạt cá nhân',
  doxxing: 'Tung thông tin cá nhân',
  misinformation: 'Tin sai lệch',
  fabrication: 'Bịa đặt, vu khống',
  scam: 'Lừa đảo',
  gambling: 'Cờ bạc, cá độ',
  illegal_trade: 'Mua bán trái phép',
  graphic_violence: 'Hình ảnh bạo lực, máu me',
  self_harm: 'Tự tử, tự gây thương tích',
  sexual_content: 'Khiêu dâm',
  criticism: 'Phê bình / chính kiến',
  news_report: 'Đưa tin / tường thuật',
  normal: 'Bình thường',
  insufficient_information: 'Không đủ thông tin',
});
// Same groups as incitement.LABEL_GROUPS; the message filter sends `group:<key>`.
export const LABEL_GROUPS = Object.freeze([
  ['incitement', 'Kích động & gây rối', ['call_to_violence', 'call_to_property_damage', 'obstruct_officials', 'call_against_state', 'threat', 'call_to_protest']],
  ['hate', 'Thù ghét & quấy rối', ['regional_discrimination', 'hate_speech', 'harassment', 'doxxing']],
  ['misinformation', 'Thông tin sai lệch', ['misinformation', 'fabrication']],
  ['crime', 'Lừa đảo & phi pháp', ['scam', 'gambling', 'illegal_trade']],
  ['harmful', 'Nội dung gây hại', ['graphic_violence', 'self_harm', 'sexual_content']],
  ['benign', 'Không vi phạm', ['criticism', 'news_report', 'normal', 'insufficient_information']],
]);
export function labelOptions(selected = '', extra = []) {
  const groups = LABEL_GROUPS.map(([key, name, labels]) => `<optgroup label="${esc(name)}"><option value="group:${esc(key)}"${selected === `group:${key}` ? ' selected' : ''}>${esc(`Cả nhóm: ${name}`)}</option>${selectOptions(labels.map((label) => [label, LABELS[label]]), selected)}</optgroup>`).join('');
  return `${selectOptions([['', 'Mọi nhãn']], selected)}${groups}${selectOptions(extra, selected)}`;
}
const LABEL_TONES = Object.freeze({
  call_to_violence: 'danger',
  call_to_property_damage: 'danger',
  obstruct_officials: 'warning',
  call_against_state: 'danger',
  threat: 'danger',
  call_to_protest: 'warning',
  regional_discrimination: 'warning',
  hate_speech: 'danger',
  harassment: 'warning',
  doxxing: 'danger',
  misinformation: 'warning',
  fabrication: 'warning',
  scam: 'danger',
  gambling: 'warning',
  illegal_trade: 'danger',
  graphic_violence: 'warning',
  self_harm: 'danger',
  sexual_content: 'danger',
  criticism: 'blue',
  news_report: 'blue',
  normal: 'success',
  insufficient_information: 'neutral',
});
export const LEVEL_LABELS = Object.freeze({ 'High-risk': 'Rủi ro cao', Suspicious: 'Cần xem xét', Normal: 'Thông thường' });
export const levelLabel = (level) => LEVEL_LABELS[level] || level || 'Chưa chấm';
export const VIEWS = Object.freeze({
  overview: ['Tổng quan', 'Dữ liệu Telegram, trong một góc nhìn.'],
  messages: ['Tin nhắn', 'Tìm nội dung kêu gọi/kích động hành vi phạm pháp và xem tín hiệu cần người duyệt.'],
  spread: ['Lan truyền', 'Nội dung tương tự và chuyển tiếp giữa kênh/nhóm.'],
  cases: ['Hồ sơ', 'Hồ sơ vụ việc và gói bằng chứng có thể kiểm chứng.'],
  reviews: ['Duyệt', 'Đối chiếu bằng chứng và lưu đánh giá của người duyệt.'],
  sources: ['Nguồn dữ liệu', 'Các kênh và nhóm đã có trong cơ sở dữ liệu.'],
  collection: ['Thu thập dữ liệu', 'Chọn nguồn công khai và giới hạn trước khi bắt đầu.'],
  image: ['Ảnh và OCR', 'Đọc chữ trong ảnh cục bộ, đối chiếu bằng chứng và giữ riêng đánh giá Jev.'],
  video: ['Phân tích video', 'Đối chiếu lời nói, khung hình và các khoảng trống bằng chứng.'],
  profiles: ['Hồ sơ công khai', 'Tra cứu hồ sơ đã lưu hoặc gửi một lần tra cứu mới.'],
  jobs: ['Tác vụ', 'Trạng thái thực thi và nhật ký từ tiến trình cục bộ.'],
  settings: ['Cài đặt', 'Mô hình, dữ liệu cục bộ và tình trạng hệ thống.'],
});
// Task groups in the sidebar; opening a view switches the whole interface to its group's theme.
// entrance.js repeats the non-default entries so the first paint already has the right colours.
export const VIEW_THEMES = Object.freeze({
  overview: 'foundation', collection: 'foundation', sources: 'foundation', jobs: 'foundation', settings: 'foundation',
  messages: 'investigation', reviews: 'investigation', profiles: 'investigation', cases: 'investigation',
  spread: 'advanced', image: 'advanced', video: 'advanced',
});
export const THEME_COLORS = Object.freeze({ foundation: '#071a20', investigation: '#1a1105', advanced: '#1d0906' });
export const JOB_NAMES = { image_translate: 'Dịch mô tả ảnh', video_translate: 'Dịch mô tả video', image_reanalyze: 'Phân tích lại ảnh', image_reanalyze_failed: 'Phân tích lại các ảnh lỗi',
  collect: 'Thu thập tin nhắn', watch: 'Theo dõi nguồn', classify: 'Phân loại tin nhắn',
  collect_analyze: 'Thu thập & phân tích',
  lookup: 'Tra cứu hồ sơ', search: 'Tìm hồ sơ', download: 'Tải media',
  similar_channels: 'Tìm kênh tương tự',
  author_messages: 'Tin của',
  content_search: 'Tìm nơi khác có cùng tin',
  forward_origins: 'Tìm thông tin nguồn gốc chuyển tiếp',
  message_extract: 'Trích xuất phần ảnh / video',
  image_analyze: 'Đọc ảnh và OCR', image_classify: 'Phân loại ảnh',
  video_analyze: 'Phân tích video', video_classify: 'Phân loại video', db_backup: 'Sao lưu dữ liệu',
};
export const STATUS_NAMES = {
  queued: 'Đang chờ', pending: 'Đang chờ', running: 'Đang chạy', success: 'Thành công',
  succeeded: 'Hoàn tất', completed: 'Hoàn tất', done: 'Hoàn tất', error: 'Lỗi', failed: 'Thất bại',
  cancelled: 'Đã hủy', canceled: 'Đã hủy', cancelling: 'Đang hủy', skipped: 'Đã bỏ qua', partial: 'Thiếu một phần',
  ready: 'Sẵn sàng', extracted: 'Đã lấy mẫu',
};
export const state = {
  bootstrap: null, db: '', view: 'overview', params: new URLSearchParams(),
  controller: null, revision: 0, jobs: [], pollTimer: null, polling: false,
  expandedJobs: new Map(), recentSearchesOpen: false, selectedVideo: '', videos: null, selectedImage: '', images: null, drawerTrigger: null, drawerRevision: 0,
  messageAnalysis: null, analysisTrigger: null, messageSelection: new Set(), messageSelecting: false,
  watches: null, watchesDb: '', watchTimer: null, watchPolling: false, watchError: '',
  watchCreate: null, watchTrigger: null, watchActions: new Set(),
  collectSources: [], collectRange: { since: '', until: '', sinceTime: '', untilTime: '' }, searchResults: [], searchJobId: '', linkedJobId: '', resultsLoaded: false,
  collectionDrafts: new Map(), mediaDrafts: new Map(), librarySources: new Map(),
  revealedSearches: new Set(), contentSearchPhaseTimer: null,
  overview: null, overviewDb: '', overviewSource: '', overviewChart: 'bar',
};
const COLLECTION_TABS = Object.freeze([
  ['search', 'Tìm nguồn theo từ khóa'],
  ['selected', 'Nguồn đã chọn'],
  ['watch', 'Thu thập và theo dõi dài hạn'],
]);
const SETTINGS_TABS = Object.freeze([
  ['general', 'Chung'],
  ['models', 'Mô hình & khóa'],
  ['telegram', 'Telegram & Cảnh báo'],
  ['accounts', 'Tài khoản', { admin: true }],
  ['system', 'Tình trạng hệ thống', { admin: true }],
]);
export const WORKSPACE_TABS = Object.freeze({
  collection: COLLECTION_TABS,
  image: [['library', 'Thư viện ảnh'], ['analyze', 'Phân tích ảnh'], ['results', 'Kết quả đã lưu']],
  video: [['library', 'Thư viện và tải media'], ['analyze', 'Phân tích video'], ['results', 'Kết quả đã lưu']],
  settings: SETTINGS_TABS,
  cases: [['info', 'Thông tin'], ['items', 'Các mục'], ['notes', 'Ghi chú']],
});
export const SOURCE_KINDS = Object.freeze({ user: 'Người dùng', chat: 'Nhóm', channel: 'Kênh', unknown: 'Không rõ' });
export const DEFAULT_COLLECT_LIMIT = 20;
export const MAX_COLLECT_LIMIT = 1000;
// The analyze tabs persist their last submitted configuration here; the batch
// dialog can reuse it or override it for one run without touching the pages.
export const MEDIA_DEFAULTS_KEY = 'telegram-dashboard-media-defaults-v1';
export const BASE_MEDIA_DEFAULTS = Object.freeze({
  image: Object.freeze({ ocr_language: 'vie+eng', vision: false }),
  video: Object.freeze({ language: 'vi', model: 'tiny', interval: 5, ocr: true, ocr_language: 'vie+eng', vision: true }),
});
const fxToastStacks = new WeakMap();

export function icon(name, size = 20) {
  const paths = {
    arrow: '<path d="M5 12h14m-6-6 6 6-6 6"/>',
    message: '<path d="M21 11.5a8.5 8.5 0 0 1-8.5 8.5H4l-2 2v-10A8.5 8.5 0 0 1 10.5 3h2A8.5 8.5 0 0 1 21 11.5Z"/><path d="M7 9h9M7 13h6"/>',
    sources: '<rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><path d="M14 17.5h7m-3.5-3.5v7"/>',
    scan: '<path d="M8 3H3v5m13-5h5v5M3 16v5h5m13-5v5h-5M8 12l3 3 5-6"/>',
    collect: '<path d="M12 3v9m0 0 3.5-3.5M12 12 8.5 8.5"/><path d="M4 12.5 6 9h12l2 3.5V17a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3v-4.5Z"/>',
    'collect-analyze': '<path d="M13.5 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h3"/><path d="M13.5 3v5H19"/><path d="M8 8.5h3.5M8 12h2.5"/><circle cx="15.5" cy="15" r="3.5"/><path d="m18.2 17.7 2.3 2.3"/>',
    alert: '<path d="m12 3 10 18H2L12 3Z"/><path d="M12 9v5m0 3h.01"/>',
    search: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',
    inbox: '<path d="m4 4-2 12v4h20v-4L20 4H4Z"/><path d="M2 15h6l2 3h4l2-3h6"/>',
    check: '<path d="m5 12 4 4L19 6"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    play: '<path d="m9 5 11 7-11 7V5Z"/>',
    key: '<circle cx="8" cy="8" r="5"/><path d="m12 12 9 9m-5-5 3-3m-6 0 3-3"/>',
    trash: '<path d="M4 7h16M9 7V5h6v2m-8 0 1 13h8l1-13M10 11v6M14 11v6"/>',
    'plus-circle': '<circle cx="12" cy="12" r="9"/><path d="M8 12h8m-4-4v8"/>',
    close: '<path d="m6 6 12 12M6 18 18 6"/>',
    external: '<path d="M14 3h7v7m0-7L10 14m0-11H3v18h18v-7"/>',
    refresh: '<path d="M20 7v5h-5M4 17v-5h5"/><path d="M6 7a7 7 0 0 1 12-2l2 3M4 16l2 3a7 7 0 0 0 12-2"/>',
  };
  return `<svg width="${Number(size) || 20}" height="${Number(size) || 20}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name] || paths.inbox}</svg>`;
}
export function badge(text, tone = 'neutral') {
  const safeTone = ['neutral', 'danger', 'warning', 'success', 'blue'].includes(tone) ? tone : 'neutral';
  return `<span class="badge ${safeTone}">${esc(text)}</span>`;
}
export function statusBadge(status) {
  const tone = ['error', 'failed'].includes(status) ? 'danger' : ['success', 'succeeded', 'completed', 'done', 'ready'].includes(status) ? 'success' : ['queued', 'pending', 'running', 'partial', 'cancelling'].includes(status) ? 'warning' : 'neutral';
  return badge(STATUS_NAMES[status] || status || 'Chưa có trạng thái', tone);
}
export function labelBadge(label, status) {
  if (['error', 'failed'].includes(status)) return badge('Lỗi phân loại', 'danger');
  if (status === 'stale') return badge('Kết quả cũ · cần phân loại lại', 'warning');
  if (!label || !Object.hasOwn(LABELS, label)) return badge(status === 'skipped' ? 'Đã bỏ qua' : 'Chưa phân loại');
  return badge(LABELS[label], LABEL_TONES[label] || 'neutral');
}
export function demoBadge(namespace) { return namespace === 'demo' ? badge('Dữ liệu thử', 'blue') : ''; }
export function panel(title, subtitle, content, action = '') {
  return `<section class="panel"><div class="panel-header"><div><h2 class="panel-title">${esc(title)}</h2>${subtitle ? `<p class="panel-subtitle">${esc(subtitle)}</p>` : ''}</div>${action}</div><div class="panel-body">${content}</div></section>`;
}
export function accountsEnabled() { return state.bootstrap?.accounts_enabled === true; }
export function canAdmin() { return !accountsEnabled() || state.me?.role === 'admin'; }
export function canReview() { return !accountsEnabled() || ['admin', 'reviewer'].includes(state.me?.role); }
const ADMIN_ACTIONS = new Set(['image-translate', 'video-translate', 'spread-resolve-origins', 'content-search-open', 'content-search-collect', 'image-reanalyze', 'image-reanalyze-failed', 'alert-test', 'collect', 'watch-create', 'watch-pause', 'watch-resume', 'watch-delete', 'collect-analyze', 'collect-find-groups', 'collect-add-manual', 'collect-add', 'collect-selected', 'source-collect', 'delete-source', 'delete-message', 'batch-delete', 'batch-classify', 'batch-analyze-image', 'batch-analyze-video', 'classify-message', 'extract-message-part', 'classify-message-part', 'cancel-job', 'clear-key', 'clear-vision', 'backup']);
export function actionAllowed(action) { if (['health', 'health-refresh', 'maintenance-run'].includes(action)) return canAdmin(); if (action === 'case-delete') return canAdmin(); if (action?.startsWith('case-') && action !== 'case-open') return canReview(); return !ADMIN_ACTIONS.has(action) || canAdmin(); }
export function formAllowed(kind) {
  if (kind?.startsWith('case-')) return canReview();
  if (kind === 'review-save') return canReview();
  return ['trends-filter', 'spread-filter', 'cases-filter', 'reviews-filter', 'messages-filter', 'profiles-filter', 'audit-filter'].includes(kind) || canAdmin();
}
export function applyPermissions(root = document) {
  root.querySelectorAll('[data-admin-only]').forEach(node => {
    // Tab activation owns panel visibility, including during permission reapplication.
    if (canAdmin() && node.getAttribute?.('role') === 'tabpanel') return;
    node.hidden = !canAdmin();
  });
  root.querySelectorAll('[data-action]').forEach(node => { if (!actionAllowed(node.dataset.action)) { node.hidden = true; node.disabled = true; } });
  root.querySelectorAll('form[data-form]').forEach(form => {
    if (!formAllowed(form.dataset.form)) form.querySelectorAll('input, select, textarea, button').forEach(node => { node.disabled = true; });
  });
}
export function button(label, action, extra = '', primary = false, variant = '', raw = false) {
  if (!actionAllowed(action)) return '';
  return `<button type="button" class="btn ${primary ? 'btn--primary' : 'btn--secondary'}${variant ? ` ${esc(variant)}` : ''}" data-action="${esc(action)}" ${extra}>${raw ? label : esc(label)}</button>`;
}
export function iconAction(action, name, label, disabled = '', primary = false) {
  const text = name === 'collect' ? 'Thu thập' : 'Thu thập & phân tích';
  return `<button type="button" class="collect-icon-button${primary ? ' collect-icon-button--primary' : ''}" data-action="${esc(action)}" aria-label="${esc(label)}" title="${esc(label)}" ${disabled}><span class="collect-icon-button__icon">${icon(name, 30)}</span><span class="collect-icon-button__label">${esc(text)}</span></button>`;
}
export function empty(title, description, action = '') {
  return `<div class="empty-state"><div class="empty-icon">${icon('inbox', 28)}</div><h3>${esc(title)}</h3><p>${esc(description)}</p>${action}</div>`;
}
export function info(text, tone = '') { return `<div class="info-banner ${tone}" role="note">${icon('alert', 18)}<span>${esc(text)}</span></div>`; }
export function externalUrl(value) {
  try { const url = new URL(String(value)); return ['https:', 'http:'].includes(url.protocol) ? url.href : ''; } catch { return ''; }
}
export function mediaUrl(path) {
  if (typeof path !== 'string' || !path || /(^[\\/]|(^|[\\/])\.\.([\\/]|$))/.test(path)) return '';
  return `/api/media?path=${encodeURIComponent(path)}`;
}
export function safeMediaUrl(value) {
  try {
    const url = new URL(String(value), location.origin);
    return url.origin === location.origin && url.pathname === '/api/media' ? url.href : '';
  } catch { return ''; }
}
export function toast(message, error = false, options = {}) {
  const host = $('#toast');
  if (!host || typeof document.createElement !== 'function' || !host.appendChild) return null;
  let stack = fxToastStacks.get(host);
  if (!stack) { stack = []; fxToastStacks.set(host, stack); }
  const node = document.createElement('div');
  node.className = `toast${error ? ' is-error' : ''}`;
  const symbol = document.createElement('span'); symbol.className = 'fx-toast-icon'; symbol.setAttribute('aria-hidden', 'true'); symbol.innerHTML = icon(error ? 'alert' : 'check');
  const text = document.createElement('span'); text.className = 'fx-toast-message'; text.textContent = String(message);
  node.appendChild(symbol); node.appendChild(text);
  const bar = document.createElement('span'); bar.className = 'fx-toast-countdown'; bar.setAttribute('aria-hidden', 'true');
  bar.hidden = !fxOn(); node.appendChild(bar);
  const duration = Number.isFinite(options.duration) && options.duration >= 0 ? options.duration : error ? 9000 : 5000;
  const entry = { node, remaining: duration, timer: null, started: 0, gone: false, hover: false, focus: false };
  const elements = () => stack.filter(item => !item.gone).map(item => item.node);
  const dismiss = (immediate = false) => {
    if (entry.gone) return;
    entry.gone = true; clearTimeout(entry.timer); entry.barAnimation?.cancel?.();
    const remove = () => {
      if (entry.removed) return;
      entry.removed = true;
      fxFlip(elements, () => {
        node.remove();
        const index = stack.indexOf(entry);
        if (index >= 0) stack.splice(index, 1);
        host.hidden = !host.children.length;
      });
    };
    entry.remove = remove;
    const exit = immediate ? null : fxAnimate(node, [{ opacity: 1, transform: 'translateX(0)' }, { opacity: 0, transform: 'translateX(-24px)' }], { duration: fxTime('toast-exit', 180), easing: fxEase('accel'), fill: 'forwards' }, 'minimal');
    if (exit) fxDone(exit).then(remove); else remove();
  };
  entry.dismiss = dismiss;
  if (options.action) {
    const action = document.createElement('button'); action.type = 'button'; action.className = 'fx-toast-action'; action.textContent = String(options.action);
    action.addEventListener('click', () => { try { options.onAction?.(); } finally { dismiss(); } }); node.appendChild(action);
  }
  // Finish an older exit before inserting, so even rapid actions keep three visible snacks.
  stack.filter(item => item.gone).forEach(item => item.remove());
  if (stack.length >= 3) stack[0].dismiss(true);
  fxFlip(elements, () => { host.hidden = false; host.appendChild(node); });
  stack.push(entry);
  fxAnimate(node, [{ opacity: 0, transform: 'translateY(18px)' }, { opacity: 1, transform: 'translateY(0)' }], { duration: fxTime('toast-enter', 300), easing: fxEase('decel') }, 'minimal');
  entry.barAnimation = fxAnimate(bar, [{ transform: 'scaleX(1)' }, { transform: 'scaleX(0)' }], { duration, easing: 'linear', fill: 'forwards' });
  const resume = () => {
    if (entry.gone || entry.hover || entry.focus || entry.timer !== null) return;
    entry.started = Date.now(); entry.timer = setTimeout(() => dismiss(), entry.remaining); entry.barAnimation?.play?.();
  };
  const pause = () => {
    if (entry.timer === null) return;
    clearTimeout(entry.timer); entry.timer = null;
    entry.remaining = Math.max(0, entry.remaining - (Date.now() - entry.started)); entry.barAnimation?.pause?.();
  };
  node.addEventListener('pointerenter', () => { entry.hover = true; pause(); });
  node.addEventListener('pointerleave', () => { entry.hover = false; resume(); });
  node.addEventListener('focusin', () => { entry.focus = true; pause(); });
  node.addEventListener('focusout', event => { if (!node.contains?.(event.relatedTarget)) { entry.focus = false; resume(); } });
  resume();
  return node;
}
export function connection(text, failed = false) {
  const target = $('#connection-status');
  if (target) { target.textContent = text; target.classList.toggle('is-error', failed); }
}
export function selectOptions(options, selected = '') {
  return options.map(([value, label]) => `<option value="${esc(value)}"${String(value) === String(selected) ? ' selected' : ''}>${esc(label)}</option>`).join('');
}
export function field(id, label, input, hint = '', full = false) {
  return `<div class="field${full ? ' field--full' : ''}"><label for="${esc(id)}">${esc(label)}</label>${input}${hint ? `<p class="hint" id="${esc(id)}-hint">${esc(hint)}</p>` : ''}</div>`;
}
export function textInput(id, name, value = '', attrs = '') { return `<input id="${esc(id)}" name="${esc(name)}" value="${esc(value)}" ${attrs}>`; }
export function check(id, name, label, checked = false, extra = '') { return `<label class="toggle-row" for="${esc(id)}"><span>${esc(label)}</span><input class="check-input" type="checkbox" id="${esc(id)}" name="${esc(name)}"${checked ? ' checked' : ''}${extra ? ` ${extra}` : ''}></label>`; }
export function formEnd(label, hint = '', primary = true) {
  return `<div class="form-actions"><button class="btn ${primary ? 'btn--primary' : 'btn--secondary'}" type="submit">${esc(label)}</button>${hint ? `<span class="hint">${esc(hint)}</span>` : ''}</div><p class="field-error" data-form-error role="alert" hidden></p><p class="inline-status" data-form-status role="status"></p>`;
}
export function keyWarning() {
  return state.bootstrap?.config?.jev_configured ? '' : `<div class="info-banner">${icon('key', 18)}<span>Chưa cấu hình khóa Jev. Tác vụ gọi mô hình cần khóa hợp lệ.</span>${button('Mở cài đặt', 'settings')}</div>`;
}
export function values(form) {
  const result = Object.fromEntries(new FormData(form));
  $$('input[type="checkbox"][name]', form).forEach((input) => { result[input.name] = input.checked; });
  $$('input[type="number"][name]', form).forEach((input) => { result[input.name] = Number(input.value); });
  return result;
}
export function lines(value) { return String(value || '').split(/[\n,]+/).map((item) => item.trim()).filter(Boolean); }
export function formError(form, message) {
  const target = $('[data-form-error]', form);
  if (target) { target.hidden = false; target.textContent = message; }
}

export const REVIEW_STATUSES = Object.freeze({ pending: 'Chờ duyệt', all: 'Tất cả', confirmed: 'Xác nhận', false_positive: 'Báo nhầm', needs_more_info: 'Cần thêm thông tin', escalated: 'Chuyển cấp trên', dismissed: 'Bỏ qua' });
export function reviewChip(review) {
  return review ? badge(`${REVIEW_STATUSES[review.status] || review.status} · ${review.reviewer || ''} · ${date(review.created_at)}`, 'blue') + (review.stale ? badge('Nội dung đã thay đổi sau khi duyệt', 'warning') : '') : '';
}

export function telegramBadges(message, detail = false) {
  const deleted = message.deleted_at ? badge(`Đã bị xoá trên Telegram · ${date(message.deleted_at)}`, 'danger') : '';
  const count = Number(message.versions_count) || 0;
  const edited = message.edited_at || count ? `<button type="button" class="badge warning" data-action="message" data-id="${esc(message.id)}"${detail ? ' data-versions="true"' : ''}>${esc(`Đã sửa · ${count} bản trước${message.edited_at ? ` · ${date(message.edited_at)}` : ''}`)}</button>` : '';
  return deleted + edited;
}
export function messageVersions(data) {
  const rows = list(data.versions);
  return `<details id="message-versions"${rows.length ? ' open' : ''}><summary>Lịch sử phiên bản (${number(data.message?.versions_count || 0)})</summary>${rows.map(row => `<div class="detail-block"><time>${esc(date(row.captured_at))}</time><pre class="detail-text">${esc(row.text)}</pre></div>`).join('') || '<p class="muted">Chưa có phiên bản trước.</p>'}</details>`;
}


export const VISION_ERRORS = Object.freeze({
  vision_timeout: 'Quá thời gian chờ mô hình thị giác',
  network_error: 'Không kết nối được tới nhà cung cấp',
  rate_limited: 'Nhà cung cấp giới hạn tốc độ',
  provider_unavailable: 'Máy chủ mô hình đang quá tải/lỗi',
  http_error: 'Lỗi HTTP từ nhà cung cấp',
});
export function visionErrorText(code, diagnostics = {}) {
  const status = Number.isInteger(diagnostics?.http_status) ? diagnostics.http_status : null;
  const attempts = Number.isInteger(diagnostics?.attempts) ? diagnostics.attempts : null;
  const detail = `${status ? ` (HTTP ${status})` : ''}${attempts ? ` sau ${attempts} lần thử` : ''}`;
  const text = VISION_ERRORS[code] || `Không hoàn tất phân tích (${code || 'lỗi chưa rõ'})`;
  return `${text}${detail}.${['rate_limited', 'provider_unavailable', 'vision_timeout', 'network_error'].includes(code) ? ' Lỗi tạm thời: đợi vài phút rồi bấm Phân tích lại.' : ''}`;
}

// Nhà cung cấp thị giác dùng chung cho form Cài đặt và nhãn trạng thái.
export const VISION_PROVIDER_LABELS = { gemini: 'Gemini', deepseek: 'DeepSeek', openai: 'OpenAI-compatible' };
export const VISION_MODEL_PLACEHOLDER = { gemini: 'vd: gemini-2.5-flash', deepseek: 'deepseek-flash', openai: 'vd: qwen2.5-vl' };
// deepseek-flash nhận ảnh; deepseek-v4-pro chỉ nhận text (tài liệu API DeepSeek, 12/2026).
const DEEPSEEK_VISION_MODELS = new Set(['deepseek-flash', 'deepseek-v4-flash', 'deepseek-v4-flash-vision-exp']);
export const visionProvider = (value) => (['openai', 'deepseek'].includes(value) ? value : 'gemini');
export const deepseekModelWarning = (provider, model) => provider === 'deepseek' && Boolean(String(model || '').trim()) && !DEEPSEEK_VISION_MODELS.has(String(model).trim());
