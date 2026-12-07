/* Local dashboard client. No data, credentials, or synthetic metrics are persisted here. */
const $ = (selector, scope = document) => scope.querySelector(selector);
const $$ = (selector, scope = document) => [...scope.querySelectorAll(selector)];
const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const number = (value) => Number.isFinite(Number(value)) ? new Intl.NumberFormat('vi-VN').format(Number(value)) : '—';
const list = (value) => Array.isArray(value) ? value : [];
const pretty = (value) => typeof value === 'string' ? value : JSON.stringify(value ?? null, null, 2);
const date = (value) => {
  if (!value) return 'Chưa ghi nhận';
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleString('vi-VN');
};
const LABELS = Object.freeze({
  call_to_violence: 'Kêu gọi bạo lực',
  call_to_property_damage: 'Kêu gọi phá hoại tài sản',
  obstruct_officials: 'Chống người thi hành công vụ',
  call_against_state: 'Kêu gọi chống chính quyền',
  call_to_protest: 'Kêu gọi biểu tình/tụ tập',
  threat: 'Đe doạ',
  criticism: 'Phê bình / chính kiến (không phải kêu gọi)',
  insufficient_information: 'Không đủ thông tin',
});
const LABEL_TONES = Object.freeze({
  call_to_violence: 'danger',
  call_to_property_damage: 'danger',
  obstruct_officials: 'warning',
  call_against_state: 'danger',
  call_to_protest: 'warning',
  threat: 'danger',
  criticism: 'blue',
  insufficient_information: 'neutral',
});
const LEVEL_LABELS = Object.freeze({ 'High-risk': 'Rủi ro cao', Suspicious: 'Cần xem xét', Normal: 'Thông thường' });
const levelLabel = (level) => LEVEL_LABELS[level] || level || 'Chưa chấm';
const VIEWS = Object.freeze({
  overview: ['Tổng quan', 'Dữ liệu Telegram, trong một góc nhìn.'],
  messages: ['Tin nhắn', 'Tìm nội dung kêu gọi/kích động hành vi phạm pháp và xem tín hiệu cần người duyệt.'],
  sources: ['Nguồn dữ liệu', 'Các kênh và nhóm đã có trong cơ sở dữ liệu.'],
  collection: ['Thu thập dữ liệu', 'Chọn nguồn công khai và giới hạn trước khi bắt đầu.'],
  image: ['Ảnh và OCR', 'Đọc chữ trong ảnh cục bộ, đối chiếu bằng chứng và giữ riêng đánh giá Jev.'],
  video: ['Phân tích video', 'Đối chiếu lời nói, khung hình và các khoảng trống bằng chứng.'],
  profiles: ['Hồ sơ công khai', 'Tra cứu hồ sơ đã lưu hoặc gửi một lần tra cứu mới.'],
  jobs: ['Tác vụ', 'Trạng thái thực thi và nhật ký từ tiến trình cục bộ.'],
  settings: ['Cài đặt', 'Kết nối mô hình và quản lý dữ liệu cục bộ.'],
});
const JOB_NAMES = {
  collect: 'Thu thập tin nhắn', watch: 'Theo dõi nguồn', classify: 'Phân loại tin nhắn',
  collect_analyze: 'Thu thập & phân tích',
  lookup: 'Tra cứu hồ sơ', search: 'Tìm hồ sơ', download: 'Tải video',
  message_extract: 'Trích xuất phần ảnh / video',
  image_analyze: 'Đọc ảnh và OCR', image_classify: 'Phân loại ảnh',
  video_analyze: 'Phân tích video', video_classify: 'Phân loại video', db_backup: 'Sao lưu dữ liệu',
};
const STATUS_NAMES = {
  queued: 'Đang chờ', pending: 'Đang chờ', running: 'Đang chạy', success: 'Thành công',
  succeeded: 'Hoàn tất', completed: 'Hoàn tất', done: 'Hoàn tất', error: 'Lỗi', failed: 'Thất bại',
  cancelled: 'Đã hủy', canceled: 'Đã hủy', cancelling: 'Đang hủy', skipped: 'Đã bỏ qua', partial: 'Thiếu một phần',
  ready: 'Sẵn sàng', extracted: 'Đã lấy mẫu',
};
const state = {
  bootstrap: null, db: '', view: 'overview', params: new URLSearchParams(),
  controller: null, revision: 0, jobs: [], pollTimer: null, polling: false,
  expandedJobs: new Map(), selectedVideo: '', videos: null, selectedImage: '', images: null, drawerTrigger: null, drawerRevision: 0,
  messageAnalysis: null, analysisTrigger: null, messageSelection: new Set(), messageSelecting: false,
  watches: null, watchesDb: '', watchTimer: null, watchPolling: false, watchError: '',
  watchCreate: null, watchTrigger: null, watchActions: new Set(),
  collectSources: [], collectRange: { since: '', until: '', sinceTime: '', untilTime: '' }, searchResults: [], searchJobId: '', linkedJobId: '', resultsLoaded: false,
  collectionDrafts: new Map(), mediaDrafts: new Map(), librarySources: new Map(),
  overview: null, overviewDb: '', overviewSource: '', overviewChart: 'bar',
};
const COLLECTION_TABS = Object.freeze([
  ['search', 'Tìm nguồn theo từ khóa'],
  ['selected', 'Nguồn đã chọn'],
  ['watch', 'Thu thập và theo dõi dài hạn'],
]);
const WORKSPACE_TABS = Object.freeze({
  collection: COLLECTION_TABS,
  image: [['library', 'Thư viện ảnh'], ['analyze', 'Phân tích ảnh'], ['results', 'Kết quả đã lưu']],
  video: [['library', 'Thư viện và tải video'], ['analyze', 'Phân tích video'], ['results', 'Kết quả đã lưu']],
});
const SOURCE_KINDS = Object.freeze({ user: 'Người dùng', chat: 'Nhóm', channel: 'Kênh', unknown: 'Không rõ' });
const DEFAULT_COLLECT_LIMIT = 20;
const MAX_COLLECT_LIMIT = 1000;
// The analyze tabs persist their last submitted configuration here; the batch
// dialog can reuse it or override it for one run without touching the pages.
const MEDIA_DEFAULTS_KEY = 'telegram-dashboard-media-defaults-v1';
const BASE_MEDIA_DEFAULTS = Object.freeze({
  image: Object.freeze({ ocr_language: 'vie+eng', vision: false }),
  video: Object.freeze({ language: 'vi', model: 'tiny', interval: 5, ocr: true, ocr_language: 'vie+eng', vision: true }),
});
let toastTimer;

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
function badge(text, tone = 'neutral') {
  const safeTone = ['neutral', 'danger', 'warning', 'success', 'blue'].includes(tone) ? tone : 'neutral';
  return `<span class="badge ${safeTone}">${esc(text)}</span>`;
}
function statusBadge(status) {
  const tone = ['error', 'failed'].includes(status) ? 'danger' : ['success', 'succeeded', 'completed', 'done', 'ready'].includes(status) ? 'success' : ['queued', 'pending', 'running', 'partial', 'cancelling'].includes(status) ? 'warning' : 'neutral';
  return badge(STATUS_NAMES[status] || status || 'Chưa có trạng thái', tone);
}
function labelBadge(label, status) {
  if (['error', 'failed'].includes(status)) return badge('Lỗi phân loại', 'danger');
  if (status === 'stale') return badge('Kết quả cũ · cần phân loại lại', 'warning');
  if (!label || !Object.hasOwn(LABELS, label)) return badge(status === 'skipped' ? 'Đã bỏ qua' : 'Chưa phân loại');
  return badge(LABELS[label], LABEL_TONES[label] || 'neutral');
}
function demoBadge(namespace) { return namespace === 'demo' ? badge('Dữ liệu thử', 'blue') : ''; }
function panel(title, subtitle, content, action = '') {
  return `<section class="panel"><div class="panel-header"><div><h2 class="panel-title">${esc(title)}</h2>${subtitle ? `<p class="panel-subtitle">${esc(subtitle)}</p>` : ''}</div>${action}</div><div class="panel-body">${content}</div></section>`;
}
function button(label, action, extra = '', primary = false, variant = '', raw = false) {
  return `<button type="button" class="btn ${primary ? 'btn--primary' : 'btn--secondary'}${variant ? ` ${esc(variant)}` : ''}" data-action="${esc(action)}" ${extra}>${raw ? label : esc(label)}</button>`;
}
function iconAction(action, name, label, disabled = '', primary = false) {
  const text = name === 'collect' ? 'Thu thập' : 'Thu thập & phân tích';
  return `<button type="button" class="collect-icon-button${primary ? ' collect-icon-button--primary' : ''}" data-action="${esc(action)}" aria-label="${esc(label)}" title="${esc(label)}" ${disabled}><span class="collect-icon-button__icon">${icon(name, 30)}</span><span class="collect-icon-button__label">${esc(text)}</span></button>`;
}
function empty(title, description, action = '') {
  return `<div class="empty-state"><div class="empty-icon">${icon('inbox', 28)}</div><h3>${esc(title)}</h3><p>${esc(description)}</p>${action}</div>`;
}
function info(text, tone = '') { return `<div class="info-banner ${tone}" role="note">${icon('alert', 18)}<span>${esc(text)}</span></div>`; }
function externalUrl(value) {
  try { const url = new URL(String(value)); return ['https:', 'http:'].includes(url.protocol) ? url.href : ''; } catch { return ''; }
}
function mediaUrl(path) {
  if (typeof path !== 'string' || !path || /(^[\\/]|(^|[\\/])\.\.([\\/]|$))/.test(path)) return '';
  return `/api/media?path=${encodeURIComponent(path)}`;
}
function safeMediaUrl(value) {
  try {
    const url = new URL(String(value), location.origin);
    return url.origin === location.origin && url.pathname === '/api/media' ? url.href : '';
  } catch { return ''; }
}
function toast(message, error = false) {
  const target = $('#toast');
  if (!target) return;
  clearTimeout(toastTimer);
  target.textContent = message;
  target.classList.toggle('is-error', error);
  target.classList.add('visible');
  target.hidden = false;
  toastTimer = setTimeout(() => { target.classList.remove('visible'); target.hidden = true; }, error ? 9000 : 5000);
}
function connection(text, failed = false) {
  const target = $('#connection-status');
  if (target) { target.textContent = text; target.classList.toggle('is-error', failed); }
}
class ApiError extends Error {
  constructor(message, status, code) { super(message); this.status = status; this.code = code; }
}
async function api(path, { method = 'GET', body, signal, db = true } = {}) {
  const url = new URL(`/api/${path}`, location.origin);
  if (method === 'GET' && db && state.db) url.searchParams.set('db', state.db);
  const headers = { Accept: 'application/json' };
  if (method === 'POST') {
    if (!state.bootstrap?.token) throw new ApiError('Phiên dashboard chưa sẵn sàng. Hãy tải lại trang.', 403, 'missing_token');
    headers['X-Dashboard-Token'] = state.bootstrap.token;
    headers['Content-Type'] = 'application/json';
  }
  let response;
  try {
    response = await fetch(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), signal, credentials: 'same-origin', cache: 'no-store' });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    connection('Mất kết nối', true);
    throw new ApiError('Không kết nối được máy chủ cục bộ. Hãy kiểm tra tiến trình dashboard.', 0, 'network_error');
  }
  let data;
  try { data = await response.json(); } catch { throw new ApiError(`Máy chủ trả về dữ liệu không hợp lệ (HTTP ${response.status}).`, response.status, 'invalid_response'); }
  if (!response.ok) {
    const prefix = response.status === 401 ? 'Không được xác thực. ' : response.status === 403 ? 'Yêu cầu bị từ chối. Hãy tải lại trang để lấy phiên mới. ' : response.status >= 500 ? 'Máy chủ gặp lỗi. ' : '';
    throw new ApiError(prefix + (typeof data.error === 'string' ? data.error : `HTTP ${response.status}`), response.status, data.code);
  }
  connection('Kết nối cục bộ');
  return data;
}
function route() {
  const raw = location.hash.replace(/^#\/?/, '');
  const [name, query = ''] = raw.split('?');
  if (name === 'classify') {
    window.history.replaceState(null, '', '#messages?label=unclassified');
    return { view: 'messages', params: new URLSearchParams({ label: 'unclassified' }) };
  }
  return { view: Object.hasOwn(VIEWS, name) ? name : 'overview', params: new URLSearchParams(query) };
}
export async function navigate(view = 'overview', params = {}) {
  if (view === 'classify') { view = 'messages'; params = { label: 'unclassified' }; }
  if (!Object.hasOwn(VIEWS, view)) view = 'overview';
  const query = new URLSearchParams(params).toString();
  const hash = `#${view}${query ? `?${query}` : ''}`;
  if (location.hash === hash) return loadView();
  location.hash = hash;
}
function setHeader() {
  const [title, description] = VIEWS[state.view];
  if ($('#page-title')) $('#page-title').textContent = title;
  if ($('#page-description')) $('#page-description').textContent = description;
  document.title = `${title} · Telegram OSINT System`;
  $$('[data-view]').forEach((node) => {
    const active = node.dataset.view === state.view;
    node.classList.toggle('active', active);
    if (active) node.setAttribute('aria-current', 'page'); else node.removeAttribute('aria-current');
  });
  const action = $('#page-action');
  if (action) {
    action.hidden = state.view !== 'overview';
    action.textContent = 'Thu thập dữ liệu';
    action.dataset.action = 'collect';
  }
  document.body.classList.remove('nav-open');
  $('#mobile-menu')?.setAttribute('aria-expanded', 'false');
}
async function bootstrap() {
  const data = await api('bootstrap', { db: false });
  state.bootstrap = data;
  const databases = list(data.databases);
  if (!databases.some((item) => item.name === state.db)) state.db = data.active_database || databases[0]?.name || '';
  const select = $('#database-select');
  if (select) {
    select.innerHTML = databases.map((item) => `<option value="${esc(item.name)}"${item.name === state.db ? ' selected' : ''}>${esc(item.label || item.name)}</option>`).join('');
    select.disabled = !databases.length;
  }
  if (Array.isArray(data.jobs)) updateJobs(data.jobs);
}
export async function refresh() {
  $('#refresh-button')?.setAttribute('aria-busy', 'true');
  try { await bootstrap(); await loadView(); } catch (error) { showPageError(error); }
  finally { $('#refresh-button')?.removeAttribute('aria-busy'); }
}
function showPageError(error) {
  if (error.name === 'AbortError') return;
  const root = $('#view-root');
  if (root) root.innerHTML = panel('Không tải được dữ liệu', '', `<div role="alert">${info(error.message)}${error.code ? `<p class="hint">Mã lỗi: ${esc(error.code)}</p>` : ''}${button('Thử tải lại', 'retry')}</div>`);
  connection(error.status === 401 || error.status === 403 ? 'Phiên không hợp lệ' : 'Không tải được dữ liệu', true);
}
async function loadView({ quiet = false } = {}) {
  rememberCollectionDrafts();
  rememberMediaDrafts();
  stopWatchPoll();
  closeWatchCreate();
  state.controller?.abort();
  state.controller = new AbortController();
  const signal = state.controller.signal;
  const revision = ++state.revision;
  const current = route();
  state.view = current.view; state.params = current.params;
  setHeader();
  const root = $('#view-root');
  if (!root) return;
  root.setAttribute('aria-busy', 'true');
  if (!quiet) root.innerHTML = '<div class="section-stack" role="status" aria-label="Đang tải dữ liệu"><div class="skeleton" style="height:140px"></div><div class="skeleton" style="height:320px"></div></div>';
  try {
    if (!state.bootstrap) await bootstrap();
    const renderers = { overview: renderOverview, messages: renderMessages, sources: renderSources, collection: renderCollection, profiles: renderProfiles, video: renderVideo, image: renderImage, jobs: renderJobs, settings: renderSettings };
    const html = await renderers[state.view](signal);
    if (revision !== state.revision) return;
    // A quiet refresh keeps forms live while awaiting the API; keep edits made meanwhile.
    rememberMediaDrafts();
    root.innerHTML = html;
    root.dataset.view = state.view;
    root.dataset.db = state.db;
    root.dataset.analysis = state.params.get('analysis') || '';
    if (state.view === 'collection') restoreCollectionDrafts();
    if (['image', 'video'].includes(state.view)) restoreMediaDrafts();
    if (WORKSPACE_TABS[state.view]) activateWorkspaceTab(state.view, workspaceTab(state.view), { updateUrl: false });
    // Message parts show saved extraction only; opening this list never downloads media.
    if (state.highlightIds?.size) root.querySelector('.row-highlight, .card-highlight')?.scrollIntoView({ block: 'center', behavior: 'smooth' });
    syncFormOptions();
    syncVisionForm();
    schedulePoll();
  } catch (error) { if (revision === state.revision) showPageError(error); }
  finally { if (revision === state.revision) root.removeAttribute('aria-busy'); }
}
const MESSAGE_TYPES = Object.freeze({ text: 'Text', image: 'Ảnh', video: 'Video' });
function messageParts(message) {
  const saved = list(message.parts).filter((part) => part && Object.hasOwn(MESSAGE_TYPES, part.kind));
  if (saved.length) return saved;
  // Older servers/fixtures may lack parts. Never pretend a caption is OCR or vision output.
  const parts = [];
  if (String(message.text || '').trim() || (!message.has_photo && !message.has_video)) {
    parts.push({ ...message, id: `${message.id}:text`, kind: 'text', content: message.text || '', status: message.text ? 'ready' : 'empty' });
  }
  for (const [kind, present] of [['image', message.has_photo], ['video', message.has_video]]) {
    if (present) parts.push({ id: `${message.id}:${kind}`, kind, content: '', status: 'pending', analysis_id: null });
  }
  return parts;
}
function messagePartNotice(part) {
  if (part.kind === 'text') return part.content ? '' : 'Tin không có nội dung chữ.';
  const noun = part.kind === 'image' ? 'OCR ảnh' : 'trích xuất ngữ nghĩa video';
  if (part.status === 'error') return `Không hoàn tất ${noun}${part.error_code ? ` (${part.error_code})` : ''}. Có thể chạy lại.`;
  if (part.status === 'pending') return part.kind === 'image' ? 'Chưa đọc chữ trong ảnh.' : 'Chưa có nội dung từ mô hình thị giác.';
  if (part.status === 'empty') return part.kind === 'image' ? 'OCR hoàn tất, không nhận được chữ. Không đồng nghĩa ảnh an toàn.' : 'Mô hình chưa trả về mô tả cảnh. Không thay bằng caption hoặc OCR.';
  if (part.status === 'partial') return `Trích xuất thiếu một phần${part.error_code ? ` (${part.error_code})` : ''}.${part.analysis_status === 'error' ? ' Bản phân tích mới nhất bị lỗi; nội dung còn lại không phải kết quả hoàn chỉnh.' : ' Xem giới hạn trong bản phân tích.'}`;
  return '';
}
function messagePartActive(message, part) {
  return state.jobs.some((job) => activeJob(job) && job.kind === 'message_extract'
    && job.params?.db === state.db && Number(job.params?.message_id) === Number(message.id) && job.params?.part_type === part.kind);
}
function messagePartActions(message, part) {
  const id = esc(message.id), kind = esc(part.kind), aid = Number(part.analysis_id);
  let processing = '';
  if (part.kind === 'text') {
    if (String(part.content || '').trim() && needsClassification(part)) processing = `<button type="button" class="icon-button" data-action="classify-message" data-id="${id}" title="Phân loại phần text" aria-label="Phân loại phần text của tin ${id}">${icon('scan', 18)}</button>`;
  } else {
    const busy = messagePartActive(message, part);
    const title = busy ? 'Đang xử lý' : part.kind === 'image' ? 'Đọc OCR ảnh' : 'Trích xuất video';
    processing = `<button type="button" class="btn btn--secondary part-extract" data-action="extract-message-part" data-id="${id}" data-part-type="${kind}"${busy ? ' disabled' : ''}>${esc(title)}</button>`;
    if (Number.isSafeInteger(aid) && aid > 0 && ['ready', 'partial'].includes(part.analysis_status) && ['ready', 'partial'].includes(part.status) && String(part.content || '').trim() && needsClassification(part)) {
      processing += `<button type="button" class="icon-button" data-action="classify-message-part" data-id="${id}" data-part-type="${kind}" data-analysis-id="${aid}" data-analysis-status="${esc(part.analysis_status)}" title="Phân loại riêng phần ${MESSAGE_TYPES[part.kind]}" aria-label="Phân loại phần ${MESSAGE_TYPES[part.kind]} của tin ${id}">${icon('scan', 18)}</button>`;
    }
  }
  return `<div class="row-actions">${processing}<button type="button" class="icon-button icon-button--danger" data-action="delete-message" data-id="${id}" title="Xóa toàn bộ tin và các phần" aria-label="Xóa toàn bộ tin ${id}">${icon('trash', 18)}</button></div>`;
}
function messageSelected(id) { return state.messageSelection.has(Number(id)); }
function messageSelectBox(message) {
  const id = Number(message.id);
  return `<input type="checkbox" class="message-select" data-action="select-message" data-id="${esc(id)}"${messageSelected(id) ? ' checked' : ''} aria-label="Chọn tin ${esc(id)}">`;
}
function messageRows(items) {
  const only = state.params.get('kind') || '';
  return list(items).flatMap((message) => {
    const parts = messageParts(message).filter((part) => !only || part.kind === only);
    const selected = messageSelected(message.id);
    return parts.map((part, index) => {
      const content = String(part.content || ''), notice = messagePartNotice(part);
      const heuristic = part.kind === 'text' && parts.length === 1 ? `<span class="risk-score">${number(message.score)}</span><div class="source-meta">${esc(levelLabel(message.level))}</div>` : '<span class="muted" title="Điểm heuristic cũ thuộc toàn tin, không gán cho từng phần">—</span>';
      const classes = [state.highlightAll || state.highlightIds?.has(Number(message.id)) ? 'row-highlight' : '', selected ? 'row-selected' : ''].filter(Boolean).join(' ');
      const detail = content
        ? `<button type="button" class="row-button" data-action="message" data-id="${esc(message.id)}" data-part-type="${part.kind}">${esc(content.slice(0, 400))}${content.length > 400 || part.content_truncated ? '…' : ''}</button>`
        : `<button type="button" class="row-button row-button--empty" data-action="message" data-id="${esc(message.id)}" data-part-type="${part.kind}">Xem phần này</button>`;
      return `<tr data-message-id="${esc(message.id)}" data-part-type="${esc(part.kind)}"${classes ? ` class="${classes}"` : ''}${selected ? ' aria-selected="true"' : ''}>
        <td data-label="Chọn" class="select-cell">${index === 0 ? messageSelectBox(message) : ''}</td>
        <td data-label="Nguồn"><div class="source-name">${esc(message.channel || message.username || 'Không rõ nguồn')}</div><div class="source-meta">${esc(message.username ? `@${String(message.username).replace(/^@/, '')}` : '')} ${demoBadge(message.namespace)}</div><span class="message-origin">Tin #${esc(message.id)}${parts.length > 1 ? ` · ${parts.length} phần` : ''}</span></td>
        <td data-label="Người gửi" class="sender-cell">${message.sender ? `<span class="sender-name" title="${esc(message.sender)}">${esc(message.sender)}</span>` : '<span class="muted" title="Tin thu trước khi lưu người gửi; thu thập lại nguồn để điền.">Không rõ</span>'}</td>
        <td data-label="Loại"><span class="message-type message-type--${part.kind}">${MESSAGE_TYPES[part.kind]}</span></td>
        <td data-label="Nội dung" class="text-cell">${detail}${notice ? `<div class="part-notice${part.status === 'error' ? ' part-notice--error' : ''}" role="status">${esc(notice)}</div>` : ''}${part.provider ? `<span class="part-provider">${esc(part.provider)}</span>` : ''}</td>
        <td data-label="Jev">${labelBadge(part.label, part.classification_stale ? 'stale' : part.classification_status)}${part.classification_model ? `<div class="source-meta">${esc(part.classification_model)}</div>` : ''}</td>
        <td data-label="Heuristic">${heuristic}</td>
        <td data-label="Thời gian" class="source-meta">${esc(date(message.posted_at || message.collected_at))}</td>
      </tr>`;
    });
  }).join('');
}
function messageTable(items) {
  if (!list(items).length) return empty('Chưa có tin nhắn phù hợp', 'Thử bộ lọc khác hoặc thu thập một nguồn công khai.', button('Thu thập dữ liệu', 'collect'));
  return `<div class="table-wrap"><table class="data-table message-table"><thead><tr><th scope="col" class="select-cell"><span class="muted">Chọn</span></th><th scope="col">Nguồn</th><th scope="col">Người gửi</th><th scope="col">Loại</th><th scope="col">Nội dung tin nhắn</th><th scope="col">Kết quả Jev</th><th scope="col">Heuristic</th><th scope="col">Thời gian</th></tr></thead><tbody>${messageRows(items)}</tbody></table></div>`;
}
function messageSelectionPanel() {
  const count = state.messageSelection.size;
  if (!count) return '';
  return `<div class="message-selection-card"><div class="message-selection-head"><strong>Đã chọn ${number(count)} tin nhắn</strong><span class="muted">Áp dụng cho toàn bộ tin đang chọn, kể cả tin ở trang khác.</span></div><div class="quick-actions">${button('Phân tích ảnh', 'batch-analyze-image')}${button('Phân tích video', 'batch-analyze-video')}${button('Phân loại', 'batch-classify')}${button('Xóa', 'batch-delete', '', false, 'btn--danger')}${button('Bỏ chọn', 'batch-clear')}</div></div>`;
}
function updateMessageSelection() {
  const slot = $('#message-selection');
  if (slot) slot.innerHTML = messageSelectionPanel();
  $$('#view-root tr[data-message-id]').forEach((row) => {
    const on = state.messageSelection.has(Number(row.dataset.messageId));
    row.classList.toggle('row-selected', on);
    if (on) row.setAttribute('aria-selected', 'true'); else row.removeAttribute('aria-selected');
  });
  $$('#view-root .message-select').forEach((box) => { box.checked = state.messageSelection.has(Number(box.dataset.id)); });
}
function toggleMessageSelection(id, on) {
  const value = Number(id);
  if (!Number.isSafeInteger(value) || value < 1) return;
  if (on === undefined) on = !state.messageSelection.has(value);
  if (on) state.messageSelection.add(value); else state.messageSelection.delete(value);
  updateMessageSelection();
}
function selectedMessageIds() {
  return [...state.messageSelection].sort((a, b) => a - b);
}
async function selectAllMessages() {
  if (state.messageSelecting) return;
  const params = new URLSearchParams(state.params);
  params.delete('limit'); params.delete('offset'); params.delete('ids'); params.delete('highlight');
  params.set('ids_only', '1');
  state.messageSelecting = true;
  try {
    const data = await api(`messages?${params}`);
    state.messageSelection = new Set(list(data.ids).map(Number).filter((id) => Number.isSafeInteger(id) && id > 0));
    updateMessageSelection();
    toast(`Đã chọn ${number(state.messageSelection.size)} tin${data.truncated ? ' (tối đa 5000 tin đầu)' : ''}.`);
  } catch (error) {
    if (error.name !== 'AbortError') showPageError(error);
  } finally { state.messageSelecting = false; }
}
function clearMessageSelection() {
  state.messageSelection.clear();
  updateMessageSelection();
}
async function deleteSelectedMessages(trigger) {
  const ids = selectedMessageIds();
  if (!ids.length) return;
  if (!window.confirm(`Xóa ${number(ids.length)} tin nhắn đã chọn cùng phân loại Jev của chúng?\nKhông thể hoàn tác.`)) return;
  if (trigger) trigger.disabled = true;
  let removed = 0, failed = 0;
  try {
    for (const id of ids) {
      try { await api('delete-message', { method: 'POST', db: false, body: { db: state.db, id } }); removed += 1; }
      catch { failed += 1; }
    }
    state.messageSelection.clear();
    toast(`Đã xóa ${number(removed)} tin${failed ? `, ${number(failed)} tin lỗi` : ''}.`, failed > 0);
    await loadView();
  } finally { if (trigger) trigger.disabled = false; }
}
async function classifySelectedMessages(trigger) {
  const ids = selectedMessageIds();
  if (!ids.length) return;
  if (!window.confirm(`Gửi ${number(ids.length)} tin tới Jev để phân loại?\nCó thể phát sinh chi phí: tối đa ${number(ids.length)} yêu cầu.`)) return;
  if (trigger) trigger.disabled = true;
  try {
    await createJob('classify', { message_ids: ids, limit: ids.length });
    state.messageSelection.clear();
  } finally { if (trigger) trigger.disabled = false; }
}
function openSelectedMedia(kind, trigger) {
  const ids = selectedMessageIds();
  if (!ids.length) return;
  if (ids.length > 20 && !window.confirm(`Gửi ${ids.length} tác vụ phân tích ${kind === 'video' ? 'video' : 'ảnh'}?\nMỗi tin một tác vụ, có thể gọi mô hình và phát sinh chi phí.`)) return;
  openMessageAnalysis(ids, kind, trigger);
}
// The chart uses current Jev labels only. Missing, stale and failed results are not labels.
const LABEL_COLORS = Object.freeze(['#c44e52', '#d97a36', '#b58a17', '#a94f70', '#487fa8', '#31827c', '#7a8793']);
const chartCount = (value) => Number.isFinite(Number(value)) ? Math.max(0, Math.floor(Number(value))) : 0;
function overviewLabelValues(labels) {
  const counts = new Map(list(labels).map((item) => [item.label, chartCount(item.count)]));
  const values = Object.entries(LABELS).map(([key, label], index) => ({ key, label, count: counts.get(key) || 0, color: LABEL_COLORS[index] }));
  // Preserve saved labels from earlier rubrics instead of silently dropping their messages.
  const savedLabels = { other: 'Nội dung khác', reporting_warning: 'Tường thuật / cảnh báo', scam_indicators: 'Nhãn cũ: lừa đảo' };
  const savedColors = { other: '#8c654e', reporting_warning: '#5271a8', scam_indicators: '#9c566a' };
  for (const [key, count] of counts) {
    if (count && !Object.hasOwn(LABELS, key)) values.push({ key, label: Object.hasOwn(savedLabels, key) ? savedLabels[key] : `Nhãn đã lưu: ${key}`, count, color: Object.hasOwn(savedColors, key) ? savedColors[key] : '#536271' });
  }
  return values;
}
function chartLabelLines(label, limit = 17) {
  return label.split(' ').reduce((lines, word) => {
    if (lines.length && `${lines.at(-1)} ${word}`.length <= limit) lines[lines.length - 1] += ` ${word}`;
    else lines.push(word);
    return lines;
  }, []);
}
function labelBarChart(values, scope) {
  const width = 840, height = 440, left = 62, top = 36, plotWidth = 756, plotHeight = 246;
  const maximum = Math.max(1, ...values.map((item) => item.count));
  const unit = 10 ** Math.floor(Math.log10(maximum / 4));
  const step = Math.max(1, [1, 2, 5, 10].map((x) => x * unit).find((x) => x >= maximum / 4) || 1);
  const ceiling = Math.ceil(maximum / step) * step, base = top + plotHeight;
  const ticks = Array.from({ length: Math.round(ceiling / step) + 1 }, (_, index) => {
    const count = index * step, y = base - count / ceiling * plotHeight;
    return `<line x1="${left}" x2="${left + plotWidth}" y1="${y}" y2="${y}" class="overview-gridline"/><text x="${left - 10}" y="${y + 4}" text-anchor="end">${number(count)}</text>`;
  }).join('');
  const band = plotWidth / values.length;
  const bars = values.map((item, index) => {
    const x = left + band * (index + .5), barHeight = item.count / ceiling * plotHeight;
    const lines = chartLabelLines(item.label, Math.min(17, Math.floor(band / 6.5)));
    return `<g data-label="${esc(item.key)}" data-count="${item.count}"><title>${esc(item.label)}: ${number(item.count)} tin nhắn</title><rect x="${x - 23}" y="${base - barHeight}" width="46" height="${barHeight}" rx="3" fill="${item.color}"/><text class="overview-bar-value" x="${x}" y="${base - barHeight - 9}" text-anchor="middle">${number(item.count)}</text><text x="${x}" y="${base + 22}" text-anchor="middle">${lines.map((line, row) => `<tspan x="${x}" dy="${row ? 16 : 0}">${esc(line)}</tspan>`).join('')}</text></g>`;
  }).join('');
  return `<div class="overview-bar-scroll" tabindex="0" role="region" aria-label="Biểu đồ cột, cuộn ngang để xem đủ nhãn"><svg class="overview-bar" viewBox="0 0 ${width} ${height}" role="img" aria-labelledby="label-chart-title label-chart-desc"><title id="label-chart-title">Số tin nhắn theo nhãn Jev · ${esc(scope)}</title><desc id="label-chart-desc">${esc(values.map((item) => `${item.label}: ${item.count}`).join('; '))}</desc><text x="0" y="15" class="overview-axis-title">Số tin nhắn</text>${ticks}<line x1="${left}" x2="${left}" y1="${top}" y2="${base}" class="overview-axis"/><line x1="${left}" x2="${left + plotWidth}" y1="${base}" y2="${base}" class="overview-axis"/>${bars}<text x="${left + plotWidth / 2}" y="${height - 4}" text-anchor="middle" class="overview-axis-title">Nhãn phân loại</text></svg></div>`;
}
function labelPieChart(values, scope) {
  const total = values.reduce((sum, item) => sum + item.count, 0);
  if (!total) return '<div class="overview-chart-empty" role="status">Chưa có kết quả Jev hiện hành để vẽ biểu đồ tròn.</div>';
  let angle = -Math.PI / 2;
  const slices = values.filter((item) => item.count).map((item) => {
    const next = angle + item.count / total * 2 * Math.PI;
    const start = [160 + 132 * Math.cos(angle), 160 + 132 * Math.sin(angle)];
    const end = [160 + 132 * Math.cos(next), 160 + 132 * Math.sin(next)];
    const shape = item.count === total ? '<circle cx="160" cy="160" r="132"/>' : `<path d="M160,160 L${start.join(',')} A132,132 0 ${next - angle > Math.PI ? 1 : 0},1 ${end.join(',')} Z"/>`;
    angle = next;
    return `<g fill="${item.color}" stroke="white" stroke-width="2" data-label="${esc(item.key)}" data-count="${item.count}"><title>${esc(item.label)}: ${number(item.count)} tin nhắn (${(item.count / total * 100).toLocaleString('vi-VN', { maximumFractionDigits: 1 })}%)</title>${shape}</g>`;
  }).join('');
  return `<svg class="overview-pie" viewBox="0 0 320 320" role="img" aria-labelledby="label-chart-title label-chart-desc"><title id="label-chart-title">Tỷ lệ tin nhắn theo nhãn Jev · ${esc(scope)}</title><desc id="label-chart-desc">${esc(values.map((item) => `${item.label}: ${item.count}`).join('; '))}</desc>${slices}</svg>`;
}
function overviewScope(data) {
  return list(data.sources).find((source) => String(source.id) === state.overviewSource) || null;
}
function overviewChartMarkup(data) {
  const source = overviewScope(data);
  const title = source ? source.title || source.username || `Nguồn #${source.id}` : 'Tất cả nguồn';
  const values = overviewLabelValues(source ? source.labels : data.labels);
  const classified = values.reduce((sum, item) => sum + item.count, 0);
  const total = chartCount(source ? source.message_count : data.counts?.messages);
  const legend = values.map((item) => `<li><span class="overview-label-swatch" style="background:${item.color}"></span><span>${esc(item.label)}</span><strong>${number(item.count)}</strong>${state.overviewChart === 'pie' ? `<span class="overview-percent">${(classified ? item.count / classified * 100 : 0).toLocaleString('vi-VN', { maximumFractionDigits: 1 })}%</span>` : ''}</li>`).join('');
  return `<div class="overview-scope" role="status" aria-live="polite"><h3>${esc(title)}</h3><span>${number(classified)} / ${number(total)} tin đã phân loại</span><span>${number(Math.max(0, total - classified))} tin chưa có nhãn hiện hành</span></div><div class="overview-chart-visual${state.overviewChart === 'pie' ? ' is-pie' : ''}">${state.overviewChart === 'pie' ? labelPieChart(values, title) : labelBarChart(values, title)}</div>${!classified && state.overviewChart !== 'pie' ? '<div class="overview-zero-note">Chưa có kết quả Jev hiện hành; các nhãn đều có 0 tin.</div>' : ''}<ul class="overview-label-legend" aria-label="Số tin nhắn theo nhãn">${legend}</ul>`;
}
function overviewSourceTable(data) {
  const sources = list(data.sources).filter((source) => chartCount(source.message_count) > 0).slice(0, 8);
  if (!sources.length) return empty('Chưa có nguồn chứa tin nhắn', 'Thu thập dữ liệu để xem thống kê theo nguồn.');
  return `<div class="overview-source-scroll"><table class="data-table overview-source-table"><thead><tr><th scope="col">Nguồn</th><th scope="col">Số tin</th><th scope="col">Có nhãn Jev</th></tr></thead><tbody>${sources.map((source) => `<tr data-action="overview-source" data-source-id="${esc(source.id)}" data-overview-source="${esc(source.id)}"${String(source.id) === state.overviewSource ? ' class="is-selected"' : ''}><th scope="row"><button type="button" class="overview-source-button" data-action="overview-source" data-source-id="${esc(source.id)}" aria-pressed="${String(source.id) === state.overviewSource}">${esc(source.title || source.username || `Nguồn #${source.id}`)}</button><span class="overview-source-handle">${esc(source.username ? `@${String(source.username).replace(/^@/, '')}` : SOURCE_KINDS[source.kind] || 'Nguồn đã lưu')}${source.namespace === 'demo' ? ' · Dữ liệu thử' : ''}</span></th><td>${number(source.message_count)}</td><td>${number(source.classified_count)}</td></tr>`).join('')}</tbody></table></div>`;
}
function updateOverviewChart() {
  if (state.view !== 'overview' || state.overviewDb !== state.db || !state.overview) return;
  const slot = $('#overview-chart-content');
  if (slot) slot.innerHTML = overviewChartMarkup(state.overview);
  $$('#overview-workspace [data-overview-source]').forEach((row) => row.classList.toggle('is-selected', row.dataset.overviewSource === state.overviewSource));
  $$('#overview-workspace button[data-action="overview-source"]').forEach((control) => control.setAttribute('aria-pressed', (control.dataset.sourceId || '') === state.overviewSource ? 'true' : 'false'));
  $$('#overview-workspace button[data-action="overview-chart"]').forEach((control) => control.setAttribute('aria-pressed', control.dataset.chart === state.overviewChart ? 'true' : 'false'));
}
function sourceDisplay(value) {
  const text = String(value || '');
  const pathLike = /^(?:\/|[A-Za-z]:[\\/]|\.{1,2}[\\/]|\\\\)/.test(text)
    || (!/^[A-Za-z][A-Za-z\d+.-]*:\/\//.test(text) && /^[^\s]+[\\/][^\s]+\.(?:db|sqlite3?|jsonl?|ndjson|csv|txt)$/i.test(text));
  return pathLike ? text.split(/[\\/]/).filter(Boolean).at(-1) || text : text;
}
async function renderOverview(signal) {
  const revision = state.revision, db = state.db;
  const data = await api('overview', { signal });
  if (signal?.aborted || revision !== state.revision || db !== state.db) return '';
  if (state.overviewDb !== db) state.overviewSource = '';
  state.overview = data; state.overviewDb = db;
  if (!overviewScope(data)) state.overviewSource = '';
  const counts = data.counts || {};
  const stats = [
    ['Tổng tin nhắn', counts.messages, 'Đã lưu trong SQLite', 'message'],
    ['Nguồn dữ liệu', counts.entities, 'Kênh, nhóm và hồ sơ đã lưu', 'sources'],
    ['Kết quả Jev', counts.classified, 'Kết quả phân loại đã ghi nhận', 'scan'],
    ['Cần xem xét', counts.flagged, 'Tín hiệu cần người duyệt · không phải kết luận pháp lý', 'alert'],
  ].map(([label, value, meta, name]) => `<article class="stat-card"><div class="stat-label">${esc(label)}<span class="stat-icon">${icon(name)}</span></div><div class="stat-value">${number(value)}</div><div class="stat-meta">${esc(meta)}</div></article>`).join('');
  const sourcePanel = panel('Nguồn nổi bật', '', `<div class="overview-table-note">8 nguồn có nhiều tin nhất · chọn một nguồn để xem biểu đồ</div>${overviewSourceTable(data)}`, button('Tất cả nguồn', 'overview-source', `data-source-id="" aria-pressed="${!state.overviewSource}"`));
  const chartControls = `<div class="overview-chart-switch" role="group" aria-label="Dạng biểu đồ"><button type="button" data-action="overview-chart" data-chart="bar" aria-pressed="${state.overviewChart === 'bar'}">Biểu đồ cột</button><button type="button" data-action="overview-chart" data-chart="pie" aria-pressed="${state.overviewChart === 'pie'}">Biểu đồ tròn</button></div>`;
  const chartPanel = panel('Phân bố nhãn Jev', '', `<div id="overview-chart-content">${overviewChartMarkup(data)}</div>`, chartControls);
  return `<div class="section-stack overview-page"><div class="stats-grid">${stats}</div><div id="overview-workspace" class="overview-workspace">${sourcePanel}${chartPanel}</div>${panel('Tin nhắn gần đây', 'Nhãn Jev và điểm heuristic được hiển thị độc lập.', messageTable((data.recent_messages || []).slice(0, 5)), button('Xem tin nhắn', 'messages'))}</div>`;
}
function messageSourceLabel(source) {
  const title = String(source?.title || '').trim();
  const username = String(source?.username || '').trim().replace(/^@/, '');
  const handle = /^[A-Za-z0-9_]{1,32}$/.test(username);
  if (title) return handle && title.toLowerCase() !== username.toLowerCase() ? `${title} · @${username}` : title;
  return username ? (handle ? `@${username}` : username) : `Nguồn #${source?.id}`;
}
function messageSourceSelect(data) {
  const sources = list(data.sources).filter((source) => source && source.id);
  const labels = sources.map(messageSourceLabel);
  const counts = new Map();
  labels.forEach((label) => counts.set(label, (counts.get(label) || 0) + 1));
  const options = sources.map((source, index) => [String(source.id), counts.get(labels[index]) > 1 ? `${labels[index]} (#${source.id})` : labels[index]]);
  let selected = String(state.params.get('source') || '');
  if (!selected) {
    const legacy = String(state.params.get('username') || '').trim().replace(/^@/, '').toLowerCase();
    const match = legacy && sources.find((source) => String(source.username || '').toLowerCase() === legacy || String(source.title || '').toLowerCase() === legacy);
    if (match) selected = String(match.id);
  }
  if (selected && !options.some(([value]) => value === selected)) options.push([selected, `Nguồn #${selected}`]);
  return `<select id="messages-source" name="source">${selectOptions([['', 'Mọi nguồn'], ...options], selected)}</select>`;
}
function selectOptions(options, selected = '') {
  return options.map(([value, label]) => `<option value="${esc(value)}"${String(value) === String(selected) ? ' selected' : ''}>${esc(label)}</option>`).join('');
}
function field(id, label, input, hint = '', full = false) {
  return `<div class="field${full ? ' field--full' : ''}"><label for="${esc(id)}">${esc(label)}</label>${input}${hint ? `<p class="hint" id="${esc(id)}-hint">${esc(hint)}</p>` : ''}</div>`;
}
function textInput(id, name, value = '', attrs = '') { return `<input id="${esc(id)}" name="${esc(name)}" value="${esc(value)}" ${attrs}>`; }
function check(id, name, label, checked = false, extra = '') { return `<label class="toggle-row" for="${esc(id)}"><span>${esc(label)}</span><input class="check-input" type="checkbox" id="${esc(id)}" name="${esc(name)}"${checked ? ' checked' : ''}${extra ? ` ${extra}` : ''}></label>`; }
function formEnd(label, hint = '', primary = true) {
  return `<div class="form-actions"><button class="btn ${primary ? 'btn--primary' : 'btn--secondary'}" type="submit">${esc(label)}</button>${hint ? `<span class="hint">${esc(hint)}</span>` : ''}</div><p class="field-error" data-form-error role="alert" hidden></p><p class="inline-status" data-form-status role="status"></p>`;
}
function keyWarning() {
  return state.bootstrap?.config?.jev_configured ? '' : `<div class="info-banner">${icon('key', 18)}<span>Chưa cấu hình khóa Jev. Tác vụ gọi mô hình cần khóa hợp lệ.</span>${button('Mở cài đặt', 'settings')}</div>`;
}
async function renderMessages(signal) {
  const params = new URLSearchParams(state.params);
  params.set('limit', '20');
  if (!params.has('offset')) params.set('offset', '0');
  state.highlightIds = new Set(String(params.get('ids') || '').split(',').filter(Boolean).map(Number).filter((id) => Number.isFinite(id) && id > 0));
  state.highlightAll = params.get('highlight') === 'source';
  const data = await api(`messages?${params}`, { signal });
  const total = Number(data.total) || 0, offset = Number(data.offset ?? params.get('offset')) || 0;
  const currentLabel = state.params.get('label') || '';
  const tabs = [['', 'Tất cả'], ...Object.entries(LABELS)].map(([value, label]) => `<button type="button" class="filter-tab${currentLabel === value ? ' active' : ''}" data-action="label-filter" data-label="${value}" aria-pressed="${currentLabel === value}">${label}</button>`).join('');
  return `<div class="section-stack">${panel('Kho tin nhắn', `${number(total)} tin nhắn phù hợp`, `<form id="messages-filter" class="toolbar" data-form="messages-filter">${field('messages-query', 'Tìm nội dung', textInput('messages-query', 'query', state.params.get('query') || '', 'type="search" maxlength="256" placeholder="Nội dung hoặc từ khóa"'))}${field('messages-source', 'Tên nguồn', messageSourceSelect(data))}${field('messages-label', 'Nhãn Jev text', `<select id="messages-label" name="label">${selectOptions([['', 'Mọi nhãn'], ...Object.entries(LABELS), ['unclassified', 'Chưa phân loại'], ['error', 'Lỗi phân loại']], currentLabel)}</select>`)}${field('messages-level', 'Mức heuristic', `<select id="messages-level" name="level">${selectOptions([['', 'Mọi mức'], ...Object.entries(LEVEL_LABELS)], state.params.get('level') || '')}</select>`)}${field('messages-kind', 'Loại tin', `<select id="messages-kind" name="kind">${selectOptions([['', 'Mọi loại'], ['text', 'Văn bản'], ['image', 'Ảnh'], ['video', 'Video']], state.params.get('kind') || '')}</select>`)}<span class="toolbar-actions"><button type="submit" class="btn btn--secondary">${icon('search', 18)} Lọc tin nhắn</button><button type="button" class="btn btn--secondary" data-action="select-all-messages">Chọn toàn bộ tin nhắn</button></span></form><div class="filter-tabs" aria-label="Bộ lọc nhãn Jev">${tabs}</div><div id="message-selection" class="message-selection"></div>${messageTable(data.items)}<div class="pagination"><span class="muted">${total ? `${number(offset + 1)}–${number(Math.min(offset + list(data.items).length, total))}` : '0'} / ${number(total)} tin nhắn</span><div class="quick-actions">${button('Trang trước', 'page', `data-offset="${Math.max(0, offset - 20)}"${offset === 0 ? ' disabled' : ''}`)}${button('Trang sau', 'page', `data-offset="${offset + 20}"${offset + 20 >= total ? ' disabled' : ''}`)}</div></div>`)}${info('Heuristic là điểm theo quy tắc. Nhãn Jev là tín hiệu cần người duyệt, không phải kết luận pháp lý. Cả hai đều không xác nhận một cá nhân vi phạm pháp luật.')}</div>`;
}
function sourceCollectHandle(item) {
  const username = typeof item.username === 'string' ? item.username.trim() : '';
  if (username) return `@${username.replace(/^@/, '')}`;
  const id = Number(item.telegram_id);
  if (!Number.isFinite(id) || id <= 0) return '';
  if (item.kind === 'channel' || item.kind === 'group') return `-${1000000000000 + id}`;
  return String(id);
}
function sourceCollectLimit(raw) {
  const value = Number(String(raw ?? '').trim());
  if (!Number.isInteger(value) || value < 1 || value > 1000) return 0;
  return value;
}
function sourceCollectParams(handle, limit = 20) {
  const value = sourceCollectLimit(limit) || 20;
  return { channels: handle, limit: value, jev: true, jev_limit: value };
}
function sourceCollectForm() {
  const source = state.sourceCollect || {};
  const range = state.sourceCollectRange;
  return `<form data-form="collect-source" id="collect-source-form"><h2 id="collect-source-title">Thu thập thêm</h2><fieldset class="analyze-group"><legend>${esc(source.label || '')}</legend><p class="muted">${esc(source.handle || '')}</p><div class="form-grid">${field('source-collect-limit', 'Số tin tối đa', textInput('source-collect-limit', 'limit', DEFAULT_COLLECT_LIMIT, 'type="number" min="1" max="1000" step="1" inputmode="numeric" required'))}${check('source-collect-linked', 'linked_groups', 'Thu cả group thảo luận của kênh (nếu có)', true)}</div><div class="toolbar collect-range">${collectRangeField('source-collect-since', 'Từ ngày', 'since', 'sinceTime', '', range)}${collectRangeField('source-collect-until', 'Đến ngày', 'until', 'untilTime', '', range)}${button('Xóa khoảng thời gian', 'source-collect-clear-range', 'type="button"')}</div><p class="muted">Bỏ trống khoảng thời gian để lấy tin mới nhất. Giờ trống là từ 00:00, đến hết ngày; có giờ thì tính hết phút đã chọn.</p><p class="muted">Tác vụ dùng Telegram API, bật Jev (tối đa bằng số tin) và có thể phát sinh chi phí.</p></fieldset><div class="form-actions"><button class="btn btn--primary" type="submit">Bắt đầu thu thập</button><button class="btn btn--secondary" type="button" data-action="collect-source-close">Hủy</button></div><p class="field-error" data-form-error role="alert" hidden></p></form>`;
}
function openSourceCollect(handle, label, trigger) {
  const dialog = $('#collect-source'), content = $('#collect-source-content');
  if (!dialog || !content) { toast('Không mở được cửa sổ cấu hình thu thập.', true); return; }
  state.sourceCollect = { handle, label, db: state.db };
  state.sourceCollectTrigger = trigger;
  state.sourceCollectRange = { since: '', until: '', sinceTime: '', untilTime: '' };
  content.innerHTML = sourceCollectForm();
  if (!dialog.open) dialog.showModal();
  $('#source-collect-limit')?.focus();
}
function closeSourceCollect() {
  const dialog = $('#collect-source');
  if (dialog?.open) dialog.close();
}
function sourcesRows(items) {
  return list(items).map((item) => {
    const handle = sourceCollectHandle(item);
    const collect = handle
      ? button('Thu thập thêm', 'source-collect', `data-handle="${esc(handle)}" data-label="${esc(item.title || item.username || handle)}"`)
      : '<span class="muted">—</span>';
    return `<tr><td><span class="source-name">${esc(item.title || item.username || item.id)}</span><div class="source-meta">${esc(item.username ? `@${String(item.username).replace(/^@/, '')}` : '')}</div></td><td>${esc(item.kind || '—')}</td><td>${number(item.message_count)}</td><td>${number(item.flagged)}</td><td class="source-actions">${button('Xem tin nhắn', 'source-messages', `data-id="${esc(item.id)}"`)}${collect}${button('Xóa nguồn', 'delete-source', `data-id="${esc(item.id)}" data-label="${esc(item.username || item.title || item.id)}" data-count="${esc(item.message_count)}"`, false, 'btn--danger')}</td></tr>`;
  }).join('');
}
async function renderSources(signal) {
  const data = await api('sources', { signal });
  const items = list(data.items);
  return panel('Danh sách nguồn', `${number(data.total ?? items.length)} nguồn đã lưu · bộ đếm từ SQLite`, items.length ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Nguồn</th><th>Loại</th><th>Tin nhắn</th><th>Heuristic gắn cờ</th><th>Hành động</th></tr></thead><tbody>${sourcesRows(items)}</tbody></table></div>` : empty('Chưa có nguồn dữ liệu', 'Thu thập tin nhắn từ một kênh công khai.', button('Thu thập dữ liệu', 'collect')));
}
function collectFields(prefix, watch = false) {
  const channels = field(`${prefix}-channels`, 'Kênh / nhóm công khai',
    `<textarea id="${prefix}-channels" name="channels" rows="3" maxlength="2000" required placeholder="@kenh_cong_khai&#10;@kenh_khac"></textarea>`,
    'Tối đa 20 username, mỗi dòng một nguồn (không nhập URL). Chỉ thu thập nội dung bạn có quyền truy cập.', true);
  const limit = watch ? '' : field(`${prefix}-limit`, 'Số tin tối đa mỗi nguồn',
    textInput(`${prefix}-limit`, 'limit', 20, 'type="number" min="1" max="1000" required'));
  const windowFields = watch ? [
    field('watch-infinite', 'Thời gian theo dõi',
      check('watch-infinite', 'infinite', 'Chạy vô hạn (chỉ dừng khi huỷ hoặc đủ số tin mới)'),
      'Bỏ tick để giới hạn theo số phút.'),
    field('watch-minutes', 'Cửa sổ theo dõi (phút)',
      textInput('watch-minutes', 'minutes', 5, 'type="number" min="1" max="1440" required'),
      'Chỉ áp dụng khi không chạy vô hạn; tối đa 1440 phút (24 giờ).'),
    field('watch-cycles', 'Dừng khi đủ số tin mới',
      textInput('watch-cycles', 'cycles', 0, 'type="number" min="0" max="1000" required'),
      '0 = không giới hạn số tin; chỉ dừng theo thời gian hoặc khi huỷ.'),
  ].join('') : '';
  const budget = field(`${prefix}-budget`, 'Ngân sách yêu cầu Jev',
    textInput(`${prefix}-budget`, 'jev_limit', 10, 'type="number" min="1" max="1000" required'),
    'Số tin mới tối đa được gửi đến mô hình trong lần chạy này.');
  return `${channels}${limit}${windowFields}${check(`${prefix}-jev`, 'jev', 'Phân loại tin mới bằng Jev (tùy chọn)')}${budget}`;
}
function sourceHandle(item) {
  const username = String(item?.username || '').replace(/^@/, '').trim();
  if (username) return `@${username}`;
  const telegramId = item?.telegram_id;
  return telegramId === undefined || telegramId === null || telegramId === '' ? 'Không rõ nguồn' : `#${telegramId}`;
}
function sourceKindLabel(kind) { return Object.hasOwn(SOURCE_KINDS, kind) ? SOURCE_KINDS[kind] : 'Không rõ'; }
function collectLimit(value, fallback = DEFAULT_COLLECT_LIMIT) {
  const parsed = Math.floor(Number(value));
  if (!Number.isFinite(parsed)) return fallback;
  return Math.min(MAX_COLLECT_LIMIT, Math.max(1, parsed));
}
function addCollectSources(items, fallbackLimit = DEFAULT_COLLECT_LIMIT) {
  const limit = collectLimit(fallbackLimit);
  const known = new Set(state.collectSources.map((source) => source.username.toLowerCase()));
  let added = 0;
  for (const item of list(items)) {
    const username = String(item?.username || '').replace(/^@/, '').trim();
    if (!username || known.has(username.toLowerCase())) continue;
    known.add(username.toLowerCase());
    state.collectSources.push({ username, title: String(item?.title || ''), kind: String(item?.kind || 'unknown'), limit });
    added += 1;
  }
  return added;
}
function setCollectSourceLimit(username, value) {
  const source = state.collectSources.find((item) => item.username === username);
  if (source) source.limit = collectLimit(value, source.limit);
}
function applyCollectLimit(value) {
  const limit = collectLimit(value);
  for (const source of state.collectSources) source.limit = limit;
  return limit;
}
const COLLECT_RANGE_DAY = /^\d{4}-\d{2}-\d{2}$/;
const COLLECT_RANGE_TIME = /^([01]\d|2[0-3]):[0-5]\d$/;
function collectDay(value) {
  const [year, month, day] = String(value || '').split('-').map(Number);
  const date = new Date(year, month - 1, day, 0, 0, 0, 0);
  if (!year || !month || !day || date.getFullYear() !== year || date.getMonth() !== month - 1 || date.getDate() !== day) return null;
  return date;
}
function collectMoment(value, time = '', extraMinutes = 0) {
  const day = collectDay(value);
  if (!day) return null;
  const [hours, minutes] = (time || '00:00').split(':').map(Number);
  return new Date(day.getFullYear(), day.getMonth(), day.getDate(), hours, minutes + extraMinutes, 0, 0);
}
export function collectRangeParams(range = state.collectRange) {
  const since = String(range?.since || '').trim(), until = String(range?.until || '').trim();
  const sinceTime = String(range?.sinceTime || '').trim(), untilTime = String(range?.untilTime || '').trim();
  const params = {};
  if (since) {
    if (!COLLECT_RANGE_DAY.test(since)) return { error: 'Ngày bắt đầu phải ở dạng YYYY-MM-DD.' };
    if (sinceTime && !COLLECT_RANGE_TIME.test(sinceTime)) return { error: 'Giờ bắt đầu phải ở dạng HH:MM.' };
    const start = collectMoment(since, sinceTime);
    if (!start) return { error: 'Ngày bắt đầu không hợp lệ.' };
    params.since = start.toISOString();
  } else if (sinceTime) return { error: 'Chọn ngày bắt đầu trước khi đặt giờ bắt đầu.' };
  if (until) {
    if (!COLLECT_RANGE_DAY.test(until)) return { error: 'Ngày kết thúc phải ở dạng YYYY-MM-DD.' };
    if (untilTime && !COLLECT_RANGE_TIME.test(untilTime)) return { error: 'Giờ kết thúc phải ở dạng HH:MM.' };
    // Không đặt giờ: hết ngày. Có giờ: tính hết phút đã chọn.
    const end = collectMoment(until, untilTime, untilTime ? 1 : 24 * 60);
    if (!end) return { error: 'Ngày kết thúc không hợp lệ.' };
    params.until = end.toISOString();
  } else if (untilTime) return { error: 'Chọn ngày kết thúc trước khi đặt giờ kết thúc.' };
  if (params.since && params.until && params.since >= params.until) return { error: 'Mốc bắt đầu phải trước mốc kết thúc.' };
  return { params };
}
function collectRangeLabel(range = state.collectRange) {
  const day = (value) => String(value).split('-').reverse().join('/');
  const since = String(range?.since || '').trim(), until = String(range?.until || '').trim();
  const sinceTime = String(range?.sinceTime || '').trim(), untilTime = String(range?.untilTime || '').trim();
  const sinceText = since ? `từ ${day(since)}${sinceTime ? ` ${sinceTime}` : ''}` : '';
  const untilText = until ? (untilTime ? `đến ${day(until)} ${untilTime}` : `đến hết ${day(until)}`) : '';
  if (sinceText && untilText) return `${sinceText} ${untilText}`;
  return sinceText || untilText;
}
function collectRangeField(id, label, dateKey, timeKey, hint, range = state.collectRange) {
  return `<div class="field collect-range-field"><label for="${id}">${esc(label)}</label><div class="collect-range-inputs">${textInput(id, `collect_${dateKey}`, range[dateKey], `type="date" data-collect-range="${dateKey}"`)}${textInput(`${id}-time`, `collect_${timeKey}`, range[timeKey], `type="time" data-collect-range="${timeKey}" aria-label="Giờ ${esc(label.toLowerCase())}"`)}</div><p class="hint" id="${id}-hint">${esc(hint)}</p></div>`;
}
function ocrLanguageLabel(value) {
  return (OCR_LANGUAGES.find(([key]) => key === value) || OCR_LANGUAGES[0])[1];
}
export function mediaDefaults() {
  let saved = null;
  try { saved = JSON.parse(window.localStorage?.getItem(MEDIA_DEFAULTS_KEY) || 'null'); } catch { saved = null; }
  const merge = (kind) => {
    const merged = { ...BASE_MEDIA_DEFAULTS[kind] };
    const extra = saved && typeof saved === 'object' ? saved[kind] : null;
    if (extra && typeof extra === 'object') {
      for (const key of Object.keys(merged)) {
        if (Object.hasOwn(extra, key) && typeof extra[key] === typeof merged[key]) merged[key] = extra[key];
      }
    }
    if (!OCR_LANGUAGES.some(([key]) => key === merged.ocr_language)) merged.ocr_language = 'vie+eng';
    if (kind === 'video') {
      if (!['vi', 'en', 'auto'].includes(merged.language)) merged.language = 'vi';
      if (!['tiny', 'base'].includes(merged.model)) merged.model = 'tiny';
      const interval = Number(merged.interval);
      merged.interval = Number.isFinite(interval) && interval >= 0.5 && interval <= 60 ? interval : 5;
    }
    return merged;
  };
  return { image: merge('image'), video: merge('video') };
}
export function saveMediaDefaults(kind, params) {
  const current = mediaDefaults();
  if (kind === 'image_analyze') {
    current.image = { ocr_language: params.ocr_language, vision: params.vision === true };
  } else if (kind === 'video_analyze') {
    current.video = {
      language: params.language, model: params.model, interval: Number(params.interval) || 5,
      ocr: params.ocr !== false, ocr_language: params.ocr_language, vision: params.vision === true,
    };
  } else return;
  try { window.localStorage?.setItem(MEDIA_DEFAULTS_KEY, JSON.stringify(current)); } catch { /* storage blocked: defaults stay per page load */ }
}
function mediaDefaultsSummary(kind, defaults) {
  if (kind === 'image') return `OCR ${ocrLanguageLabel(defaults.ocr_language)} · thị giác ${defaults.vision ? 'bật' : 'tắt'}`;
  const model = defaults.model === 'base' ? 'Whisper base' : 'Whisper tiny';
  const language = { vi: 'tiếng Việt', en: 'tiếng Anh', auto: 'tự nhận diện' }[defaults.language] || 'tiếng Việt';
  return `${model} · ${language} · khung ${number(defaults.interval)} giây · OCR ${defaults.ocr ? ocrLanguageLabel(defaults.ocr_language) : 'tắt'} · thị giác ${defaults.vision ? 'bật' : 'tắt'}`;
}
function searchResultsTable() {
  const items = list(state.searchResults);
  if (!items.length) return empty('Không có nguồn mới phù hợp', 'Nguồn đã thu thập bị loại khỏi danh sách; thử từ khoá khác rồi tìm lại.');
  const rows = items.map((item, index) => {
    const keywords = Array.isArray(item.keywords) ? item.keywords.map((word) => String(word)).join(', ') : String(item.keywords || '');
    const wanted = String(state.params.get('highlight') || '').toLowerCase();
    const hit = wanted && keywords.toLowerCase().includes(wanted);
    return `<tr${hit ? ' class="row-highlight"' : ''}><td><input class="check-input" type="checkbox" name="source-pick" data-index="${index}" value="${esc(item.username || '')}" aria-label="Chọn ${esc(sourceHandle(item))}"></td><td><span class="source-name">${esc(sourceHandle(item))}</span></td><td>${esc(item.title || 'Không có tiêu đề')}</td><td>${esc(sourceKindLabel(item.kind))}</td><td class="text-cell">${esc(keywords || '—')}</td></tr>`;
  }).join('');
  return `<div class="table-wrap"><table class="data-table"><thead><tr><th scope="col">${check('collect-select-all', 'select_all', 'Chọn tất cả', false, 'data-action="collect-select-all"')}</th><th scope="col">Nguồn</th><th scope="col">Tiêu đề</th><th scope="col">Loại</th><th scope="col">Từ khóa</th></tr></thead><tbody>${rows}</tbody></table></div>`;
}
function collectSearchPanel(config) {
  const note = config.api_configured ? '' : info('Chưa cấu hình api_id/api_hash. Mở Cài đặt để nhập trước khi tìm nguồn bằng Telegram API.');
  const running = state.searchJobId ? info('Đang chạy tìm nguồn. Kết quả sẽ hiện khi tác vụ hoàn tất.') : '';
  const finding = state.linkedJobId ? info('Đang dò group thảo luận của các kênh đã chọn. Danh sách sẽ cập nhật khi xong.') : '';
  return panel('Tìm nguồn theo từ khóa', 'Tìm công khai bằng Telegram API; chỉ hiện nguồn mới (chưa có tin trong DB) từ lượt tìm gần nhất.', `<form data-form="collect-search" id="collect-search-form"><div class="field collect-search-field"><label for="collect-search-keyword">Từ khóa</label>${textInput('collect-search-keyword', 'keyword', '', 'required maxlength="200" placeholder="vd: rao ban"')}</div><div class="collect-search-actions"><button class="btn btn--secondary" type="submit">Tìm nguồn</button>${button('Thêm nguồn đã chọn', 'collect-add')}${button('Tìm group của kênh đã chọn', 'collect-find-groups')}</div><p class="field-error" data-form-error role="alert" hidden></p><p class="inline-status" data-form-status role="status"></p></form>${note}${running}${finding}${searchResultsTable()}`);
}
function collectSourcesPanel() {
  const sources = list(state.collectSources);
  const rows = sources.map((source, index) => `<tr><td><span class="source-name">${esc(sourceHandle(source))}</span><div class="source-meta">${esc(source.title || 'Không có tiêu đề')}</div></td><td><input id="collect-source-limit-${index}" class="collect-source-limit" type="number" min="1" max="${MAX_COLLECT_LIMIT}" step="1" inputmode="numeric" value="${esc(collectLimit(source.limit))}" data-collect-source="${esc(source.username)}" aria-label="Số tin tối đa cho ${esc(sourceHandle(source))}"></td><td><button type="button" class="icon-button" data-action="collect-remove" data-username="${esc(source.username)}" aria-label="Bỏ nguồn ${esc(sourceHandle(source))}">${icon('close', 18)}</button></td></tr>`).join('');
  const table = rows ? `<div class="table-wrap"><table class="data-table"><thead><tr><th scope="col">Nguồn</th><th scope="col">Số tin tối đa</th><th scope="col"><span class="muted">Bỏ</span></th></tr></thead><tbody>${rows}</tbody></table></div>` : empty('Chưa chọn nguồn nào — tìm theo từ khóa rồi thêm.', 'Nguồn đã chọn chỉ tồn tại trong bộ nhớ trang này.');
  const manual = `<div class="toolbar">${field('collect-manual-source', 'Thêm nguồn thủ công', textInput('collect-manual-source', 'manual_source', '', 'placeholder="@kênh, @group hoặc -100..." maxlength="200"'), 'Nhập username hoặc ID của kênh/nhóm đã tham gia.')}${button('Thêm nguồn', 'collect-add-manual', 'type="button"')}</div>`;
  return panel('Nguồn đã chọn', 'Giới hạn áp dụng riêng cho từng nguồn; không lưu vào tệp.', `${manual}<div class="toolbar">${field('collect-global-limit', 'Số tin tối đa mỗi nguồn', textInput('collect-global-limit', 'collect_global_limit', DEFAULT_COLLECT_LIMIT, 'type="number" min="1" max="1000" step="1" inputmode="numeric"'), 'Áp dụng cho mọi nguồn đã chọn; có thể sửa từng dòng.')}${button('Áp dụng cho tất cả', 'collect-apply-limit')}</div><div class="toolbar collect-range">${collectRangeField('collect-range-since', 'Từ ngày', 'since', 'sinceTime', 'Bỏ trống để lấy từ tin mới nhất. Giờ trống nghĩa là từ 00:00.')}${collectRangeField('collect-range-until', 'Đến ngày', 'until', 'untilTime', 'Giờ trống nghĩa là hết ngày. Có giờ thì tính hết phút đã chọn.')}${button('Xóa khoảng thời gian', 'collect-clear-range', 'type="button"')}</div><p class="hint">Khoảng thời gian chỉ áp dụng cho lần thu thập tiếp theo; số tin tối đa vẫn là giới hạn mỗi nguồn.</p>${table}`);
}
function collectRunPanel() {
  const sources = list(state.collectSources);
  const largest = sources.length ? Math.max(...sources.map((source) => collectLimit(source.limit))) : 0;
  const disabled = sources.length ? '' : 'disabled';
  return panel('Thu thập & phân loại', 'Mỗi nguồn một tác vụ; Jev luôn bật và giới hạn do CLI áp dụng.', `<div class="detail-grid"><div><strong class="stat-value">${number(sources.length)}</strong><span class="muted"> nguồn đã chọn</span></div>${badge(sources.length ? `Tối đa ${number(largest)} tin mỗi nguồn` : 'Chưa chọn nguồn', 'blue')}</div><p class="hint">Giới hạn Jev tối đa 1000 yêu cầu mỗi nguồn mỗi lần chạy — giới hạn của CLI. Nội dung gửi mô hình có thể phát sinh chi phí.</p>${check('collect-linked-groups', 'linked_groups', 'Thu cả group thảo luận của kênh (nếu có)', true)}<div class="form-actions collect-run-actions">${iconAction('collect-selected', 'collect', `Thu thập ${sources.length} nguồn đã chọn`, disabled, true)}${iconAction('collect-analyze', 'collect-analyze', `Thu thập & phân tích ${sources.length} nguồn đã chọn`, disabled)}</div><p class="hint">Nút thứ hai chạy thêm OCR ảnh và phân tích video cho tin mới, theo cấu hình mặc định trong hai trang phân tích hoặc tự chỉnh cho riêng lần chạy.</p>`);
}
async function startSelectedCollection() {
  const sources = list(state.collectSources).map((source) => ({ ...source, limit: collectLimit(source.limit) }));
  if (!sources.length) { toast('Chưa chọn nguồn nào để thu thập.', true); return; }
  const range = collectRangeParams();
  if (range.error) { toast(range.error, true); return; }
  const linkedGroups = $('input[name="linked_groups"]')?.checked ?? true;
  const rangeLabel = collectRangeLabel();
  if (!window.confirm(`Gửi ${sources.length} tác vụ thu thập?\n${rangeLabel ? `Khoảng thời gian: ${rangeLabel}.` : 'Lấy tin mới nhất của mỗi nguồn.'}\nJev luôn bật và có thể phát sinh chi phí.\nMỗi nguồn tối đa 1000 yêu cầu mỗi lần chạy — giới hạn của CLI.\nKết quả được ghi vào cơ sở dữ liệu đang chọn.`)) return;
  let sent = 0;
  try {
    for (const source of sources) {
      await postJob('collect', { channels: source.username, limit: source.limit, jev: true, jev_limit: Math.min(MAX_COLLECT_LIMIT, source.limit), linked_groups: linkedGroups, ...range.params });
      sent += 1;
    }
  } catch (error) {
    state.collectSources = state.collectSources.slice(sent);
    if (state.view === 'collection') await loadView({ quiet: true });
    schedulePoll();
    toast(`Đã gửi ${number(sent)}/${number(sources.length)} tác vụ. ${error.message}`, true);
    return;
  }
  state.collectSources = [];
  schedulePoll();
  toast(`Đã gửi ${number(sent)} tác vụ thu thập`);
  await navigate('jobs');
}
function analyzeBatchConfig(type, defaults, config) {
  const visionHint = config.vision_configured ? '' : '<p class="hint">Chưa cấu hình mô hình thị giác; chỉ bật được OCR.</p>';
  const consent = config.vision_remote
    ? `<label class="toggle-row analyze-consent" data-consent="${type}"><input type="checkbox" name="${type}_allow_remote"> ${type === 'image' ? 'Đồng ý gửi ảnh tới model từ xa (có thể tính phí)' : 'Đồng ý gửi khung hình tới model từ xa (có thể tính phí)'}</label>`
    : '';
  const fields = type === 'image'
    ? `${field('batch-image-ocr', 'Ngôn ngữ OCR', `<select id="batch-image-ocr" name="image_ocr_language">${selectOptions(OCR_LANGUAGES, defaults.ocr_language)}</select>`)}${check('batch-image-vision', 'image_vision', 'Dùng mô hình thị giác', config.vision_configured ? defaults.vision : false, config.vision_configured ? '' : 'disabled')}`
    : `${field('batch-video-language', 'Ngôn ngữ lời nói', `<select id="batch-video-language" name="video_language">${selectOptions([['vi', 'Tiếng Việt'], ['en', 'Tiếng Anh'], ['auto', 'Tự nhận diện']], defaults.language)}</select>`)}${field('batch-video-model', 'Mô hình Whisper', `<select id="batch-video-model" name="video_model">${selectOptions([['tiny', 'Whisper tiny'], ['base', 'Whisper base']], defaults.model)}</select>`)}${field('batch-video-interval', 'Số giây mỗi khung hình', textInput('batch-video-interval', 'video_interval', defaults.interval, 'type="number" min="0.5" max="60" step="0.5"'))}${check('batch-video-ocr', 'video_ocr', 'Đọc chữ trong khung hình', defaults.ocr)}${field('batch-video-ocr-language', 'Ngôn ngữ OCR', `<select id="batch-video-ocr-language" name="video_ocr_language">${selectOptions(OCR_LANGUAGES, defaults.ocr_language)}</select>`)}${check('batch-video-vision', 'video_vision', 'Dùng mô hình thị giác', config.vision_configured ? defaults.vision : false, config.vision_configured ? '' : 'disabled')}`;
  return `<fieldset class="analyze-group" data-group="${type}"><legend>${type === 'image' ? 'Phần ảnh' : 'Phần video'}</legend><label class="toggle-row"><input type="checkbox" name="${type}" checked> ${type === 'image' ? 'Phân tích phần ảnh bằng OCR' : 'Phân tích phần video'}</label><label class="toggle-row analyze-keep"><input type="checkbox" name="${type}_keep" checked> Giữ cấu hình hiện tại <span class="source-meta">${esc(mediaDefaultsSummary(type, defaults))}</span></label>${consent}<div class="form-grid analyze-config" data-config="${type}" hidden>${fields}</div>${visionHint}</fieldset>`;
}
function analyzeBatchForm() {
  const sources = list(state.collectSources);
  const defaults = mediaDefaults();
  const config = state.bootstrap?.config || {};
  const largest = sources.length ? Math.max(...sources.map((source) => collectLimit(source.limit))) : 0;
  return `<form data-form="collect-analyze" id="collect-analyze-form"><h2 id="analyze-batch-title">Thu thập &amp; phân tích</h2><p class="hint">${number(sources.length)} nguồn đã chọn, tối đa ${number(largest)} tin mỗi nguồn. Tin đã có phân tích sẽ không chạy lại. Phân tích chạy sau khi mỗi nguồn thu thập xong.</p>${collectRangeLabel() ? `<p class="muted collect-range-note">Khoảng thời gian thu thập: ${esc(collectRangeLabel())}.</p>` : ''}${field('collect-analyze-limit', 'Số phần tối đa mỗi loại', `<input id="collect-analyze-limit" name="analyze_limit" type="number" min="1" max="200" step="1" value="20" inputmode="numeric" required>`, 'Giới hạn riêng cho phần ảnh và phần video trong lần chạy này; 1–200.')}${analyzeBatchConfig('image', defaults.image, config)}${analyzeBatchConfig('video', defaults.video, config)}<p class="hint">Bỏ tick “Giữ cấu hình hiện tại” để tự chỉnh cho riêng lần chạy này. Cấu hình trong hai trang phân tích vẫn là mặc định.</p><div class="form-actions"><button class="btn btn--primary" type="submit">Bắt đầu thu thập &amp; phân tích</button><button class="btn btn--secondary" type="button" data-action="analyze-batch-close">Hủy</button></div><p class="field-error" data-form-error role="alert" hidden></p></form>`;
}
function messageAnalysisForm(kind, id) {
  const config = state.bootstrap?.config || {}, defaults = mediaDefaults()[kind];
  const fields = kind === 'image'
    ? `${field('message-image-ocr', 'Ngôn ngữ OCR', `<select id="message-image-ocr" name="image_ocr_language">${selectOptions(OCR_LANGUAGES, defaults.ocr_language)}</select>`)}${check('message-image-vision', 'image_vision', 'Dùng mô hình thị giác', config.vision_configured && defaults.vision, config.vision_configured ? '' : 'disabled')}`
    : `${field('message-video-language', 'Ngôn ngữ lời nói', `<select id="message-video-language" name="video_language">${selectOptions([['vi', 'Tiếng Việt'], ['en', 'Tiếng Anh'], ['auto', 'Tự nhận diện']], defaults.language)}</select>`)}${field('message-video-model', 'Mô hình Whisper', `<select id="message-video-model" name="video_model">${selectOptions([['tiny', 'Whisper tiny'], ['base', 'Whisper base']], defaults.model)}</select>`)}${field('message-video-interval', 'Số giây mỗi khung hình', textInput('message-video-interval', 'video_interval', defaults.interval, 'type="number" min="0.5" max="60" step="0.5" required'))}${check('message-video-ocr', 'video_ocr', 'Đọc chữ trong khung hình', defaults.ocr)}${field('message-video-ocr-language', 'Ngôn ngữ OCR', `<select id="message-video-ocr-language" name="video_ocr_language">${selectOptions(OCR_LANGUAGES, defaults.ocr_language)}</select>`)}${check('message-video-vision', 'video_vision', 'Dùng mô hình thị giác', config.vision_configured && defaults.vision, config.vision_configured ? '' : 'disabled')}`;
  return `<form data-form="message-analyze" id="message-analyze-form"><h2 id="analyze-batch-title">Cấu hình phân tích ${kind === 'image' ? 'ảnh' : 'video'}</h2><fieldset class="analyze-group"><legend>${esc(id)}</legend><div class="form-grid analyze-config">${fields}</div>${!config.vision_configured ? '<p class="media-evidence-note">Chưa cấu hình mô hình thị giác.</p>' : ''}</fieldset><div class="form-actions"><button class="btn btn--primary" type="submit">Bắt đầu phân tích ${kind === 'image' ? 'ảnh' : 'video'}</button><button class="btn btn--secondary" type="button" data-action="analyze-batch-close">Hủy</button></div><p class="field-error" data-form-error role="alert" hidden></p></form>`;
}
function messageAnalysisLegend(ids) {
  if (ids.length === 1) return `Tin #${ids[0]}`;
  const shown = ids.slice(0, 6).map((id) => `#${id}`).join(', ');
  return `${ids.length} tin đã chọn: ${shown}${ids.length > 6 ? ', …' : ''}`;
}
function openMessageAnalysis(ids, kind, trigger) {
  const wanted = (Array.isArray(ids) ? ids : [ids]).map(Number).filter((id) => Number.isSafeInteger(id) && id > 0);
  if (!wanted.length) { toast('Chưa chọn tin nhắn nào.', true); return; }
  if (wanted.length === 1 && messagePartActive({ id: wanted[0] }, { kind })) { toast('Phần này đang có tác vụ xử lý.', true); return; }
  const dialog = $('#analyze-batch'), content = $('#analyze-batch-content');
  if (!dialog || !content) { toast('Không mở được cửa sổ cấu hình phân tích.', true); return; }
  state.messageAnalysis = { ids: wanted, kind, db: state.db };
  state.analysisTrigger = trigger;
  content.innerHTML = messageAnalysisForm(kind, messageAnalysisLegend(wanted));
  if (!dialog.open) dialog.showModal();
}
async function submitMessageAnalysis(form, raw) {
  const context = state.messageAnalysis;
  if (!context || context.db !== state.db || !$('#analyze-batch')?.open) { formError(form, 'Cấu hình đã hết hiệu lực. Đóng và mở lại từ tin nhắn.'); return; }
  const { ids, kind } = context;
  if (ids.length === 1 && messagePartActive({ id: ids[0] }, { kind })) { formError(form, 'Phần này đang có tác vụ xử lý.'); return; }
  // Selecting vision and submitting this dialog authorizes the configured endpoint.
  const allowRemote = raw[`${kind}_vision`] === true && state.bootstrap?.config?.vision_remote === true;
  const resolved = collectAnalyzeParams({ ...raw, [`${kind}_allow_remote`]: allowRemote, image: kind === 'image', video: kind === 'video', image_keep: false, video_keep: false, analyze_limit: 20 });
  if (resolved.error) { formError(form, resolved.error); return; }
  const config = resolved.params;
  const params = { part_type: kind, ocr_language: config[`${kind}_ocr_language`], vision: config[`${kind}_vision`], allow_remote: config[`${kind}_allow_remote`] };
  if (kind === 'video') Object.assign(params, { language: config.video_language, model: config.video_model, interval: config.video_interval, ocr: config.video_ocr });
  form.dataset.busy = 'true';
  const submit = $('button[type="submit"]', form);
  if (submit) submit.disabled = true;
  let sent = 0;
  try {
    for (const id of ids) {
      try { await postJob('message_extract', { ...params, message_id: id }); sent += 1; }
      catch (error) {
        formError(form, sent ? `Đã gửi ${sent}/${ids.length} tác vụ. ${error.message}` : error.message);
        return;
      }
    }
    state.messageSelection.clear();
    closeAnalyzeBatch(); closeDrawer();
    toast(`Đã tiếp nhận ${number(sent)} tác vụ phân tích ${kind === 'image' ? 'ảnh' : 'video'}.`);
    schedulePoll();
    await navigate('jobs');
  } finally { form.dataset.busy = 'false'; if (submit) submit.disabled = false; }
}
function openAnalyzeBatch() {
  const dialog = $('#analyze-batch'), content = $('#analyze-batch-content');
  if (!list(state.collectSources).length) { toast('Chưa chọn nguồn nào để thu thập.', true); return; }
  if (!dialog || !content) { toast('Không mở được cửa sổ cấu hình phân tích.', true); return; }
  state.messageAnalysis = null;
  content.innerHTML = analyzeBatchForm();
  syncAnalyzeBatch();
  if (!dialog.open) dialog.showModal();
}
function closeAnalyzeBatch() {
  const dialog = $('#analyze-batch');
  if (dialog?.open) dialog.close();
}
function syncAnalyzeBatch() {
  const form = $('#collect-analyze-form');
  if (!form) return;
  const config = state.bootstrap?.config || {};
  for (const type of ['image', 'video']) {
    const enabled = $('[name="' + type + '"]', form)?.checked === true;
    const keep = $('[name="' + type + '_keep"]', form)?.checked === true;
    const panel = $('[data-config="' + type + '"]', form);
    if (panel) panel.hidden = !enabled || keep;
    const keepInput = $('[name="' + type + '_keep"]', form);
    if (keepInput) keepInput.disabled = !enabled;
    const vision = $('[name="' + type + '_vision"]', form)?.checked === true;
    const effectiveVision = enabled && (keep ? mediaDefaults()[type].vision && config.vision_configured : vision);
    const consent = $('[name="' + type + '_allow_remote"]', form);
    if (consent) consent.disabled = !config.vision_remote || !effectiveVision;
  }
}
function collectAnalyzeParams(raw) {
  const defaults = mediaDefaults();
  const config = state.bootstrap?.config || {};
  const image = raw.image === true, video = raw.video === true;
  if (!image && !video) return { error: 'Chọn ít nhất một loại để phân tích: ảnh hoặc video.' };
  const limit = Math.floor(Number(raw.analyze_limit));
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > 200) return { error: 'Số phần phân tích mỗi loại phải là số nguyên trong khoảng 1–200.' };
  const params = { image, video, analyze_limit: limit };
  if (image) {
    const keep = raw.image_keep === true;
    params.image_ocr_language = keep ? defaults.image.ocr_language : String(raw.image_ocr_language || defaults.image.ocr_language);
    params.image_vision = keep ? defaults.image.vision : raw.image_vision === true;
    params.image_allow_remote = raw.image_allow_remote === true;
    if (params.image_vision && !config.vision_configured) return { error: 'Chưa cấu hình thị giác cho phần ảnh; hãy tắt thị giác hoặc cấu hình trước.' };
    if (params.image_vision && config.vision_remote && !params.image_allow_remote) return { error: 'Cần đồng ý gửi ảnh tới model từ xa cho phần ảnh.' };
    if (!params.image_vision) params.image_allow_remote = false;
  }
  if (video) {
    const keep = raw.video_keep === true;
    params.video_language = keep ? defaults.video.language : String(raw.video_language || defaults.video.language);
    params.video_model = keep ? defaults.video.model : String(raw.video_model || defaults.video.model);
    params.video_interval = keep ? defaults.video.interval : Number(raw.video_interval ?? defaults.video.interval);
    params.video_ocr = keep ? defaults.video.ocr : raw.video_ocr === true;
    params.video_ocr_language = keep ? defaults.video.ocr_language : String(raw.video_ocr_language || defaults.video.ocr_language);
    params.video_vision = keep ? defaults.video.vision : raw.video_vision === true;
    params.video_allow_remote = raw.video_allow_remote === true;
    if (params.video_vision && !config.vision_configured) return { error: 'Chưa cấu hình thị giác cho phần video; hãy tắt thị giác hoặc cấu hình trước.' };
    if (params.video_vision && config.vision_remote && !params.video_allow_remote) return { error: 'Cần đồng ý gửi khung hình tới model từ xa cho phần video.' };
    if (!params.video_vision) params.video_allow_remote = false;
    if (!(params.video_interval >= 0.5 && params.video_interval <= 60)) return { error: 'Số giây mỗi khung hình phải trong khoảng 0.5–60.' };
  }
  return { params };
}
function workspaceTab(view, params = state.params) {
  const tabs = WORKSPACE_TABS[view] || [];
  const tab = params.get('tab');
  if (tabs.some(([id]) => id === tab)) return tab;
  return view !== 'collection' && params.has('analysis') && !params.has('tab') ? 'results' : tabs[0]?.[0];
}
function workspaceTabs(view) {
  const active = workspaceTab(view);
  return `<div class="collection-tabs" role="tablist" aria-label="${esc(VIEWS[view][0])}">${WORKSPACE_TABS[view].map(([id, label]) => `<button type="button" class="collection-tab" id="${view}-tab-${id}" role="tab" aria-controls="${view}-panel-${id}" aria-selected="${active === id}" tabindex="${active === id ? 0 : -1}" data-action="${view === 'collection' ? 'collection-tab' : 'workspace-tab'}" data-workspace="${view}" data-tab="${id}">${esc(label)}</button>`).join('')}</div>`;
}
function workspaceTabPanel(view, id, content) {
  return `<div class="collection-tab-panel" id="${view}-panel-${id}" role="tabpanel" aria-labelledby="${view}-tab-${id}" tabindex="0"${workspaceTab(view) === id ? '' : ' hidden'}><div class="section-stack">${content}</div></div>`;
}
function collectionTab() { return workspaceTab('collection'); }
function collectionTabs() { return workspaceTabs('collection'); }
function collectionTabPanel(id, content) { return workspaceTabPanel('collection', id, content); }
function activateWorkspaceTab(view, value, { focus = false, updateUrl = true } = {}) {
  const tabs = WORKSPACE_TABS[view];
  if (!tabs) return;
  const tab = tabs.some(([id]) => id === value) ? value : tabs[0][0];
  state.params.set('tab', tab);
  if (updateUrl) {
    const hash = `#${view}?${state.params.toString()}`;
    if (location.hash !== hash) window.history.pushState(null, '', hash);
  }
  for (const [id] of tabs) {
    const active = id === tab;
    const control = $(`#${view}-tab-${id}`);
    control?.setAttribute('aria-selected', String(active));
    control?.setAttribute('tabindex', active ? '0' : '-1');
    const pane = $(`#${view}-panel-${id}`);
    if (pane) pane.hidden = !active;
  }
  const control = $(`#${view}-tab-${tab}`);
  const strip = $('.collection-tabs');
  // Reveal a linked/keyboard-selected tab without moving the page vertically.
  if (strip && control) {
    if (control.offsetLeft < strip.scrollLeft) strip.scrollLeft = control.offsetLeft;
    else if (control.offsetLeft + control.offsetWidth > strip.scrollLeft + strip.clientWidth) {
      strip.scrollLeft = control.offsetLeft + control.offsetWidth - strip.clientWidth;
    }
  }
  if (focus) control?.focus({ preventScroll: true });
  scheduleWatchPoll();
}
function activateCollectionTab(value, options) { activateWorkspaceTab('collection', value, options); }
function handleWorkspaceTabKeydown(event) {
  const control = event.target.closest('[role="tab"][data-workspace]');
  if (!control || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
  const view = control.dataset.workspace || 'collection';
  const tabs = WORKSPACE_TABS[view];
  if (!tabs) return;
  const index = tabs.findIndex(([id]) => id === control.dataset.tab);
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1
    : (index + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
  event.preventDefault();
  activateWorkspaceTab(view, tabs[next][0], { focus: true });
}
function handleCollectionTabKeydown(event) { handleWorkspaceTabKeydown(event); }
function rememberCollectionDrafts() {
  const root = $('#view-root');
  if (root?.dataset.view !== 'collection') return;
  const fields = $$('#collect-search-form input, #watch-form input, #watch-form textarea, #watch-form select, #collect-manual-source, #collect-global-limit, #collect-linked-groups', root);
  for (const input of fields) {
    if (input.id) state.collectionDrafts.set(input.id, { value: input.value, checked: input.checked });
  }
}
function restoreCollectionDrafts() {
  for (const [id, draft] of state.collectionDrafts) {
    const input = $(`#${id}`);
    if (!input) continue;
    input.value = draft.value;
    if (typeof draft.checked === 'boolean') input.checked = draft.checked;
  }
}
function mediaDraftKey(view, db = state.db) { return `${db}:${view}`; }
function rememberMediaDrafts() {
  const root = $('#view-root');
  const view = root?.dataset.view;
  if (!['image', 'video'].includes(view)) return;
  const fields = new Map();
  for (const input of $$('form input, form textarea, form select', root)) {
    // Consent belongs to one submission, never to a restored form snapshot.
    if (input.id && input.name !== 'allow_remote') fields.set(input.id, { value: input.value, checked: input.checked });
  }
  if (!fields.size) return; // A loading skeleton must not erase the last real form snapshot.
  state.mediaDrafts.set(mediaDraftKey(view, root.dataset.db ?? state.db), { fields, analysis: root.dataset.analysis ?? (state.params.get('analysis') || '') });
}
function restoreMediaDrafts() {
  const draft = state.mediaDrafts.get(mediaDraftKey(state.view));
  if (!draft) return;
  for (const [id, saved] of draft.fields) {
    const input = $(`#${id}`);
    if (!input || input.name === 'allow_remote') continue;
    if (id === `${state.view}-classify-id` && draft.analysis !== (state.params.get('analysis') || '')) continue;
    // Do not resurrect a deleted file/result, or enable an unavailable provider.
    if (input.options && ![...input.options].some((option) => option.value === saved.value)) continue;
    input.value = saved.value;
    if (typeof saved.checked === 'boolean') input.checked = !input.disabled && saved.checked;
  }
}
function handleRouteChange() {
  closeDrawer();
  const next = route();
  const withoutTab = (params) => { const copy = new URLSearchParams(params); copy.delete('tab'); copy.sort(); return copy.toString(); };
  const tabs = WORKSPACE_TABS[next.view];
  if (tabs && state.view === next.view
      && $('#view-root')?.dataset.view === next.view && $(`#${next.view}-tab-${tabs[0][0]}`)
      && withoutTab(state.params) === withoutTab(next.params)) {
    state.params = next.params;
    activateWorkspaceTab(next.view, workspaceTab(next.view), { updateUrl: false });
    return;
  }
  return loadView();
}
const WATCH_STATES = Object.freeze({ queued: 'Đang chờ', backfill: 'Đang thu thập lịch sử', watching: 'Đang theo dõi tin mới', pausing: 'Đang dừng', paused: 'Đã dừng', error: 'Lỗi theo dõi' });
function watchTimeline(item, now) {
  const start = Date.parse(item.since), current = Date.parse(now), last = Date.parse(item.last_message_at);
  const percent = Number.isFinite(start) && Number.isFinite(current) && current > start && Number.isFinite(last)
    ? Math.max(0, Math.min(100, 100 * (last - start) / (current - start))) : 0;
  return `<div class="watch-timeline"><div class="watch-time-labels"><span>Từ ${esc(date(item.since))}</span><span>Hiện tại ${esc(date(now))}</span></div><progress max="100" value="${percent.toFixed(2)}" aria-label="Mốc thời gian của tin đã lưu" aria-valuetext="${esc(item.last_message_at ? date(item.last_message_at) : 'Chưa lưu tin nào')}"></progress><div class="watch-cursor">${item.last_message_at ? `Tin gần nhất: ${esc(date(item.last_message_at))}` : 'Chưa lưu tin nào trong khoảng theo dõi.'}</div></div>`;
}
function watchErrorMessage(item) {
  const messages = { interrupted: 'Máy chủ đã khởi động lại. Bấm Tiếp tục để theo dõi từ mốc đã lưu.', flood_wait: 'Telegram đang giới hạn tần suất.', source_identity_mismatch: 'Danh tính nguồn đã thay đổi. Lượt theo dõi đã dừng.', source_unavailable: 'Nguồn hoặc cơ sở dữ liệu không còn khả dụng.', watch_failed: 'Chưa thể tiếp tục theo dõi. Kiểm tra phiên Telegram rồi thử lại.' };
  return (messages[item.error] || 'Lượt theo dõi gặp lỗi. Kiểm tra phiên Telegram và nguồn thu thập.') + (item.retry_at ? ` Thử lại sau ${date(item.retry_at)}.` : '');
}
function watchCard(item, now) {
  const status = WATCH_STATES[item.status] || 'Chưa rõ trạng thái';
  const stopped = ['paused', 'error'].includes(item.status);
  const action = stopped ? 'watch-resume' : 'watch-pause';
  return `<article class="watch-card" data-watch-id="${esc(item.id)}"><div class="watch-card-header"><div><h3>${esc(item.source_title || item.source_username || `Nguồn #${item.source_id}`)}</h3><span class="muted">Lượt #${esc(String(item.id).slice(0, 8))}</span></div>${badge(status, item.status === 'error' ? 'danger' : stopped ? 'neutral' : 'blue')}</div>${watchTimeline(item, now)}<div class="watch-receipt"><div><span class="muted">Số tin đã lưu</span><strong>${number(item.collected_count)}</strong></div><div class="watch-last-message"><span class="muted">Tin vừa thu thập</span><p>${esc(item.last_text ? String(item.last_text).slice(0, 600) : item.last_message_at ? 'Tin không có nội dung chữ.' : 'Đang chờ tin đầu tiên.')}</p></div></div>${item.error ? `<p class="watch-error" role="status">${esc(watchErrorMessage(item))}</p>` : ''}<div class="watch-card-actions">${button(stopped ? 'Tiếp tục theo dõi' : item.status === 'pausing' ? 'Đang dừng…' : 'Dừng theo dõi', action, `data-id="${esc(item.id)}"${item.status === 'pausing' || state.watchActions.has(String(item.id)) ? ' disabled' : ''}`, stopped)}<button type="button" class="btn watch-delete-button" data-action="watch-delete" data-id="${esc(item.id)}"${state.watchActions.has(String(item.id)) ? ' disabled' : ''}>${icon('trash')}<span>Xóa lượt</span></button></div></article>`;
}
function watchListMarkup() {
  const data = state.watchesDb === state.db ? state.watches : null;
  return list(data?.items).map((item) => watchCard(item, data.now)).join('')
    || '<div class="watch-empty">Chưa có lượt theo dõi. Chọn nguồn và mốc bắt đầu để tạo lượt đầu tiên.</div>';
}
function watchPanel() {
  return panel('Thu thập và theo dõi dài hạn', '', `<div id="watch-error" class="watch-error" role="status"${state.watchError ? '' : ' hidden'}>${esc(state.watchError)}</div><div id="watch-list" class="watch-list" aria-live="off">${watchListMarkup()}</div><div class="watch-create-action"><button type="button" class="btn watch-add-button" data-action="watch-create">${icon('plus-circle')}<span>Tạo lượt theo dõi</span></button></div>`);
}
function watchViewVisible() { return state.view === 'collection' && collectionTab() === 'watch' && !document.hidden; }
function stopWatchPoll() { clearTimeout(state.watchTimer); state.watchTimer = null; }
function scheduleWatchPoll() {
  stopWatchPoll();
  if (watchViewVisible() && !state.watchPolling) state.watchTimer = setTimeout(pollWatches, 2000);
}
function updateWatchList() {
  const root = $('#watch-list');
  if (!root || state.view !== 'collection') return;
  const focused = document.activeElement?.closest('[data-action]');
  const action = focused?.dataset.action, id = focused?.dataset.id;
  root.innerHTML = watchListMarkup();
  const error = $('#watch-error');
  if (error) { error.textContent = state.watchError; error.hidden = !state.watchError; }
  if (id && action) {
    const controls = $$('[data-action]', root);
    (controls.find((node) => node.dataset.id === id && node.dataset.action === action)
      || controls.find((node) => node.dataset.id === id))?.focus({ preventScroll: true });
  }
}
async function pollWatches() {
  stopWatchPoll();
  if (!watchViewVisible() || state.watchPolling) return;
  state.watchPolling = true;
  const db = state.db, revision = state.revision;
  try {
    const data = await api('watches');
    if (db !== state.db || revision !== state.revision || state.view !== 'collection') return;
    state.watches = data; state.watchesDb = db; state.watchError = '';
    updateWatchList();
  } catch (error) {
    if (db === state.db && revision === state.revision) {
      state.watchError = `Chưa cập nhật được tiến trình: ${error.message}`;
      updateWatchList();
    }
  } finally { state.watchPolling = false; scheduleWatchPoll(); }
}
function watchCreateForm() {
  const data = state.watchesDb === state.db ? state.watches : null;
  const sources = list(data?.sources);
  const labels = sources.map(messageSourceLabel);
  const options = sources.map((source, index) => [String(source.id), labels.filter((label) => label === labels[index]).length > 1 ? `${labels[index]} (#${source.id})` : labels[index]]);
  const now = new Date(), pad = (value) => String(value).padStart(2, '0');
  const day = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  const time = `${pad(now.getHours())}:${pad(now.getMinutes())}`;
  return `<form data-form="watch-create" id="watch-create-form"><h2 id="watch-create-title">Tạo lượt theo dõi</h2><div class="form-grid">${field('watch-source', 'Tên nguồn', `<select id="watch-source" name="source_id" required>${selectOptions([['', 'Chọn nguồn'], ...options])}</select>`)}${field('watch-since-date', 'Từ ngày', textInput('watch-since-date', 'since_date', day, 'type="date" required'))}${field('watch-since-time', 'Từ giờ', textInput('watch-since-time', 'since_time', time, 'type="time" step="60" required'))}</div><p class="muted">Lấy tin từ mốc đã chọn, rồi tiếp tục theo dõi tin mới. Không chạy Jev hoặc mô hình thị giác.</p>${!sources.length ? '<p class="watch-error">Chưa có nguồn đã thu thập để chọn.</p>' : ''}<div class="form-actions"><button type="submit" class="btn btn--primary"${sources.length ? '' : ' disabled'}>Tạo lượt theo dõi</button>${button('Hủy', 'watch-create-close')}</div><p class="field-error" data-form-error role="alert" hidden></p></form>`;
}
function openWatchCreate(trigger) {
  if (state.watchesDb !== state.db || !state.watches) { toast('Danh sách nguồn chưa sẵn sàng. Hãy thử lại.', true); return; }
  state.watchCreate = { db: state.db }; state.watchTrigger = trigger;
  $('#watch-create-content').innerHTML = watchCreateForm();
  $('#watch-create').showModal(); $('#watch-source')?.focus();
}
function closeWatchCreate() { $('#watch-create')?.close(); state.watchCreate = null; }
async function submitWatchCreate(form, raw) {
  const context = state.watchCreate;
  if (!context || context.db !== state.db || !$('#watch-create')?.open) { formError(form, 'Cơ sở dữ liệu đã thay đổi. Hãy mở lại cửa sổ.'); return; }
  const source = list(state.watches?.sources).find((item) => String(item.id) === String(raw.source_id));
  const range = collectRangeParams({ since: raw.since_date, sinceTime: raw.since_time });
  if (!source) { formError(form, 'Chọn một nguồn trong danh sách.'); return; }
  if (!raw.since_date || !raw.since_time || range.error) { formError(form, range.error || 'Chọn đủ ngày và giờ bắt đầu.'); return; }
  if (Date.parse(range.params.since) > Date.now()) { formError(form, 'Mốc bắt đầu không được ở tương lai.'); return; }
  const submit = $('[type="submit"]', form);
  form.dataset.busy = 'true'; if (submit) submit.disabled = true;
  try {
    await api('watches', { method: 'POST', body: { db: context.db, source_id: Number(source.id), since: range.params.since } });
    closeWatchCreate();
    if (state.db === context.db) await pollWatches();
    toast('Đã tạo lượt theo dõi.');
  } catch (error) { formError(form, error.message); }
  finally { form.dataset.busy = 'false'; if (submit) submit.disabled = false; }
}
async function changeWatchState(id, action, trigger) {
  if (!/^[a-f0-9]{32}$/.test(String(id)) || !['pause', 'resume', 'delete'].includes(action)) return;
  if (state.watchActions.has(id)) return;
  const db = state.db;
  if (action === 'delete') {
    const item = state.watchesDb === db && list(state.watches?.items).find((watch) => watch.id === id);
    if (!item) { toast('Danh sách lượt đã thay đổi. Hãy thử lại.', true); return; }
    const name = item.source_title || item.source_username || `Nguồn #${item.source_id}`;
    if (!window.confirm(`Xóa lượt theo dõi của ${name}?\nLượt đang chạy sẽ dừng. Tin đã thu thập vẫn được giữ nguyên.\nKhông thể khôi phục lượt và mốc theo dõi sau khi xóa.`)) return;
    if (state.db !== db) return;
  }
  state.watchActions.add(id); trigger.disabled = true;
  try {
    const result = await api(`watches/${id}/${action}`, { method: 'POST', body: { db } });
    if (action === 'delete') {
      if (result?.deleted !== true || result.id !== id) throw new Error('Chưa xác nhận được lượt đã xóa. Hãy cập nhật danh sách rồi thử lại.');
      if (state.db === db && state.watchesDb === db) {
        state.watches = { ...state.watches, items: list(state.watches.items).filter((item) => item.id !== id) };
        const focused = document.activeElement?.closest('[data-action]');
        const restoreFocus = document.activeElement === document.body || document.activeElement === trigger || focused?.dataset.id === id;
        updateWatchList();
        if (restoreFocus && watchViewVisible() && !$('#watch-create')?.open) $('[data-action="watch-create"]')?.focus({ preventScroll: true });
        toast('Đã xóa lượt theo dõi. Tin đã thu thập vẫn được giữ nguyên.');
      }
    }
  } finally {
    state.watchActions.delete(id); trigger.disabled = false;
    if (state.db === db) await pollWatches();
  }
}
async function renderCollection(signal) {
  const config = state.bootstrap?.config || {};
  if (!state.resultsLoaded) {
    state.resultsLoaded = true;
    try {
      // Lượt gần nhất có thể là kết quả dò group; nếu không có thì quay lại nguồn mới từ khoá.
      await fetchSourceResults({ excludeCollected: false, onlyLinked: true });
      if (!state.searchResults.length) await fetchSourceResults();
    } catch (error) { state.resultsLoaded = false; }
  }
  const db = state.db;
  if (state.watchesDb !== db) { state.watches = null; state.watchError = ''; }
  try {
    const data = await api('watches', { signal });
    if (db === state.db) { state.watches = data; state.watchesDb = db; state.watchError = ''; }
  } catch (error) { if (error.name === 'AbortError') throw error; state.watchError = `Chưa tải được lượt theo dõi: ${error.message}`; }
  const watch = watchPanel();
  return `<div class="collection-workspace section-stack">${collectionTabs()}${keyWarning()}${info('Thu thập sử dụng mạng. Khi bật Jev, nội dung tin nhắn có thể được gửi tới nhà cung cấp mô hình và phát sinh chi phí. Bạn sẽ xác nhận trước khi gửi.')}${collectionTabPanel('search', collectSearchPanel(config))}${collectionTabPanel('selected', collectSourcesPanel() + collectRunPanel())}${collectionTabPanel('watch', watch)}</div>`;
}
function needsClassification(message) {
  return message.classification_status !== 'success' || Boolean(message.classification_stale);
}
function classifyMessageParams(id) {
  return { message_ids: [Number(id)], limit: 1 };
}
async function renderProfiles(signal) {
  const query = state.params.get('query') || '';
  const data = await api(`profiles?query=${encodeURIComponent(query)}`, { signal });
  const wanted = String(state.params.get('highlight') || '').replace(/^@/, '').toLowerCase();
  const rows = list(data.items).map((item) => {
    const hit = wanted && [item.username, item.title].some((value) => String(value || '').replace(/^@/, '').toLowerCase() === wanted);
    return `<tr${hit ? ' class="row-highlight"' : ''}><td><div class="source-name">${esc(item.title || item.username || 'Hồ sơ không có tên')}</div><div class="source-meta">${esc(item.username ? `@${String(item.username).replace(/^@/, '')}` : '')}</div></td><td>${esc(item.kind || '—')}</td><td class="text-cell">${esc(item.bio || 'Chưa có giới thiệu')}</td><td>${number(item.participants_count)}</td><td>${esc(Array.isArray(item.common_groups) ? item.common_groups.map((group) => typeof group === 'string' ? group : group.title || group.username || '').join(', ') : item.common_groups || '—')}</td><td>${esc(item.phone || 'Không công khai')}</td></tr>`;
  }).join('');
  return `<div class="section-stack"><div class="split-grid">${panel('Tra cứu username hoặc ID', 'Chỉ dùng thông tin công khai qua Telegram API.', `<form data-form="lookup"><div class="form-grid">${field('lookup-users', 'Username hoặc ID cần tra cứu', textInput('lookup-users', 'username', '', 'required maxlength="100" placeholder="@username hoặc 123456789"'), 'ID số (ví dụ 123456789 hoặc -100...) chỉ tra được bằng Telegram API.', true)}</div>${formEnd('Tra cứu hồ sơ', 'Cần mạng; kết quả sẽ được ghi vào SQLite.')}</form>`)}${panel('Tìm hồ sơ theo từ khóa', 'Gửi tác vụ tìm kiếm, không suy đoán thông tin riêng tư.', `<form data-form="search"><div class="form-grid">${field('profile-search-query', 'Từ khóa tìm kiếm', textInput('profile-search-query', 'keyword', '', 'required maxlength="200"'))}${field('profile-search-limit', 'Giới hạn kết quả', textInput('profile-search-limit', 'limit', 20, 'type="number" min="1" max="100" required'))}</div>${formEnd('Tìm hồ sơ', 'Tác vụ có thể dùng mạng.', false)}</form>`)}</div>${panel('Hồ sơ đã lưu', `${number(data.total)} hồ sơ phù hợp`, `<form data-form="profiles-filter" class="toolbar">${field('profiles-filter-query', 'Tìm trong hồ sơ đã lưu', textInput('profiles-filter-query', 'query', query, 'type="search" maxlength="256"'))}<button type="submit" class="btn btn--secondary">Lọc hồ sơ</button></form>${rows ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Hồ sơ</th><th>Loại</th><th>Giới thiệu công khai</th><th>Thành viên</th><th>Nhóm chung đã lưu</th><th>Điện thoại đã lưu</th></tr></thead><tbody>${rows}</tbody></table></div>` : empty('Chưa có hồ sơ phù hợp', 'Tra cứu một username/ID hoặc đổi từ khóa lọc.')}`)}</div>`;
}
const OCR_LANGUAGES = [['vie+eng', 'Tiếng Việt + Tiếng Anh'], ['vie', 'Tiếng Việt'], ['eng', 'Tiếng Anh']];
function ocrLanguageField(prefix, value = 'vie+eng') {
  return field(`${prefix}-ocr-language`, 'Ngôn ngữ chữ trong ảnh (OCR)', `<select id="${prefix}-ocr-language" name="ocr_language">${selectOptions(OCR_LANGUAGES, value)}</select>`);
}
function mediaSeconds(value) {
  if (typeof value !== 'number' && !(typeof value === 'string' && /^\d+(?:\.\d+)?$/.test(value))) return null;
  const time = Number(value);
  return Number.isFinite(time) && time >= 0 ? time : null;
}
function mediaTimestamp(value) {
  const time = mediaSeconds(value);
  if (time === null) return 'Chưa rõ thời điểm';
  const ticks = Math.round(time * 1000), seconds = Math.floor(ticks / 1000);
  const hours = Math.floor(seconds / 3600), minutes = Math.floor(seconds / 60) % 60;
  const fraction = ticks % 1000 ? `.${String(ticks % 1000).padStart(3, '0').replace(/0+$/, '')}` : '';
  return `${hours ? `${String(hours).padStart(2, '0')}:` : ''}${String(minutes).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}${fraction}`;
}
const mediaText = (value) => typeof value === 'string' ? value.trim() : '';
function mediaStageNote(stage, noun, hasText = false) {
  if (!stage || typeof stage !== 'object') return hasText ? '' : `Chưa có kết quả ${noun}.`;
  if (stage.status === 'error') return `${noun} gặp lỗi${stage.reason || stage.error_code ? ` (${stage.reason || stage.error_code})` : ''}.${hasText ? ' Chỉ hiển thị phần đã lưu trước lỗi.' : ' Chưa có nội dung cho phần này.'}`;
  if (stage.status === 'skipped') return `Chưa chạy ${noun} trong bản phân tích này.`;
  if (stage.status === 'no_audio') return 'Bản phân tích không ghi nhận luồng âm thanh.';
  if (hasText) return '';
  return stage.status === 'success' ? `Không có nội dung ${noun} được ghi nhận ở phần này.` : `Chưa có kết quả ${noun}.`;
}
function mediaDisclosure(label, content, stage, noun) {
  const note = mediaStageNote(stage, noun, Boolean(content));
  const state = stage?.status === 'error' ? 'Có lỗi' : stage?.status === 'skipped' ? 'Chưa chạy' : !content ? 'Chưa có nội dung' : '';
  return `<details class="media-disclosure"><summary><span>${esc(label)}</span>${state ? `<span class="media-disclosure-state">${esc(state)}</span>` : ''}</summary><div class="media-disclosure-body">${note ? `<p class="media-evidence-note${stage?.status === 'error' ? ' media-evidence-note--error' : ''}">${esc(note)}</p>` : ''}${content}</div></details>`;
}
function mediaParagraphs(texts) {
  return texts.filter(Boolean).map((text) => `<p class="media-evidence-text">${esc(text)}</p>`).join('');
}
function mediaAnalysisHeader(kind, analysis, classifications) {
  return `<header class="media-result-header"><div><h3>Bản phân tích #${esc(analysis.id)}</h3>${statusBadge(analysis.status)}</div><div class="media-result-verdicts">${mediaClassifications(kind, analysis, classifications)}</div></header>${analysis.error_code ? `<p class="media-evidence-note media-evidence-note--error">${esc(analysis.error_code)} · Chỉ hiển thị nội dung đã lưu.</p>` : ''}${analysis.status === 'partial' ? '<p class="media-evidence-note">Bản phân tích thiếu một phần. Phần chưa xử lý không có nghĩa nội dung an toàn.</p>' : ''}`;
}
function imageDetails(analysis, classifications) {
  const url = safeMediaUrl(analysis.source_url);
  const visionText = list(analysis.vision?.frames).map((frame) => mediaText(frame?.description));
  return `${mediaAnalysisHeader('image', analysis, classifications)}<figure class="media-evidence-card media-evidence-card--image">${url ? `<img class="media-evidence-image" src="${esc(url)}" alt="Ảnh của bản phân tích #${esc(analysis.id)}" loading="lazy">` : '<div class="media-evidence-missing">Ảnh gốc không còn khả dụng. Nội dung trích xuất vẫn được giữ bên dưới.</div>'}<figcaption class="media-evidence-caption">${mediaDisclosure('Văn bản OCR', mediaParagraphs([mediaText(analysis.ocr?.text)]), analysis.ocr, 'OCR')}${mediaDisclosure('Mô tả thị giác', mediaParagraphs(visionText), analysis.vision, 'thị giác')}</figcaption></figure>`;
}
function videoEvidence(analysis) {
  const local = analysis.local_ocr, visual = analysis.vision, transcript = analysis.transcript;
  const times = [...list(analysis.frames).map((f) => f?.timestamp), ...list(analysis.evidence?.frames_sampled),
    ...list(local?.frames).map((f) => f?.timestamp), ...list(visual?.frames).map((f) => f?.timestamp)]
    .map(mediaSeconds).filter((time) => time !== null).sort((a, b) => a - b);
  const frames = [];
  for (const time of times) if (!frames.length || Math.abs(time - frames.at(-1).timestamp) > 0.001) frames.push({ timestamp: time, url: '', speech: [], ocr: [], vision: [] });
  const atTime = (time) => time === null ? null : frames.find((frame) => Math.abs(frame.timestamp - time) <= 0.001);
  for (const raw of list(analysis.frames)) {
    const url = safeMediaUrl(raw?.url), time = mediaSeconds(raw?.timestamp);
    if (!url) continue;
    const frame = atTime(time);
    if (frame) frame.url ||= url;
    else frames.push({ timestamp: null, url, speech: [], ocr: [], vision: [] });
  }
  const unassignedOcr = [], unassignedVision = [];
  for (const [raws, key, field, unassigned] of [[list(local?.frames), 'ocr', 'text', unassignedOcr], [list(visual?.frames), 'vision', 'description', unassignedVision]]) {
    for (const raw of raws) {
      const text = mediaText(raw?.[field]);
      if (!text) continue;
      const frame = atTime(mediaSeconds(raw?.timestamp));
      if (frame) frame[key].push(text); else unassigned.push(text);
    }
  }
  const duration = mediaSeconds(analysis.sampling?.video_duration ?? analysis.evidence?.duration_seconds);
  // Sampling timestamps, including missing thumbnails, bound speech windows. Never join by array index.
  const timed = frames.filter((frame) => frame.timestamp !== null);
  timed.forEach((frame, index) => { frame.end = timed[index + 1]?.timestamp ?? (duration !== null && duration > frame.timestamp ? duration : Infinity); });
  const speechUnassigned = [];
  for (const raw of list(transcript?.segments)) {
    const text = mediaText(raw?.text), start = mediaSeconds(raw?.start), end = mediaSeconds(raw?.end);
    if (!text) continue;
    const segment = { text, start, end };
    if (start === null || end === null || end < start) { speechUnassigned.push(segment); continue; }
    const matching = timed.filter((frame) => end === start ? start >= frame.timestamp && start < frame.end : start < frame.end && end > frame.timestamp);
    matching.forEach((frame) => frame.speech.push(segment));
    // Keep segments outside sampled ranges available instead of assigning them to a nearby image.
    if (!matching.length || start < timed[0]?.timestamp || (duration !== null && end > duration)) speechUnassigned.push(segment);
  }
  const fullText = !list(transcript?.segments).some((s) => mediaText(s?.text)) ? mediaText(typeof transcript === 'string' ? transcript : transcript?.text) : '';
  const fullOcr = !list(local?.frames).some((f) => mediaText(f?.text)) ? mediaText(local?.text) : '';
  return { frames, speechUnassigned, fullText, unassignedOcr, unassignedVision, fullOcr };
}
function speechParagraphs(segments) {
  return segments.map((segment) => `<p class="media-evidence-text">${segment.start !== null && segment.end !== null && segment.end >= segment.start ? `<span class="media-segment-time">${esc(mediaTimestamp(segment.start))}–${esc(mediaTimestamp(segment.end))}</span>` : ''}${esc(segment.text)}</p>`).join('');
}
function mediaClassifications(kind, analysis, classifications) {
  const key = kind === 'image' ? 'image_analysis_id' : 'video_analysis_id';
  return list(classifications).filter((item) => String(item[key]) === String(analysis.id)).map((item) => `<div class="activity-row">${labelBadge(item.label, item.status)}${statusBadge(item.status)}<span class="source-meta">${esc(item.model || '')} ${esc(item.error_code || '')}</span></div>`).join('') || '<p class="muted">Chưa có kết quả phân loại Jev được lưu.</p>';
}
function mediaClassificationForm(kind, analyses) {
  const idField = kind === 'image' ? 'image_id' : 'analysis_id';
  const label = kind === 'image' ? 'ảnh' : 'video';
  return `<form data-form="${kind}_classify"><div class="form-grid">${field(`${kind}-classify-id`, 'Bản phân tích đã lưu', `<select id="${kind}-classify-id" name="${idField}" required>${selectOptions(analyses.length ? analyses.map((a) => [a.id, `#${a.id} · ${STATUS_NAMES[a.status] || a.status}`]) : [['', 'Chưa có phân tích']], state.params.get('analysis') || analyses[0]?.id)}</select>`)}</div>${formEnd(`Phân loại ${label} với Jev`, 'Một yêu cầu Jev cho bản phân tích được chọn; bản ghi thiếu một phần sẽ được đánh dấu khi gửi.')}</form>`;
}
function mediaLibrary(view, data) {
  const allFiles = list(data?.files);
  const sources = new Map(list(data?.sources).filter((source) => source && /^[1-9]\d*$/.test(String(source.id))).map((source) => [String(source.id), source]));
  const sourceIds = (file) => list(file.source_ids).map(String).filter((id) => sources.has(id));
  const linkedIds = new Set(allFiles.flatMap(sourceIds));
  const options = [['', 'Tất cả nguồn']];
  for (const [id, source] of sources) {
    if (!linkedIds.has(id)) continue;
    const identity = source.username ? `@${String(source.username).replace(/^@/, '')}` : `${SOURCE_KINDS[source.kind] || 'Nguồn'} ${source.telegram_id || id}`;
    options.push([`source:${id}`, source.title ? `${source.title} · ${identity}` : identity]);
  }
  const labels = options.map(([, label]) => label);
  for (const option of options) {
    if (option[0] && labels.filter((label) => label === option[1]).length > 1) option[1] += ` · #${option[0].slice(7)}`;
  }
  if (allFiles.some((file) => !sourceIds(file).length)) options.push(['unlinked', 'Chưa gắn nguồn']);
  const key = mediaDraftKey(view), saved = state.librarySources.get(key) || '';
  const source = options.some(([value]) => value === saved) ? saved : '';
  state.librarySources.set(key, source);
  const files = allFiles.filter((file) => !source || (source === 'unlinked' ? !sourceIds(file).length : sourceIds(file).includes(source.slice(7))));
  return { files, options, source };
}
function mediaLibraryControls(view, library, selected) {
  const label = view === 'image' ? 'Ảnh' : 'Video';
  return `<div class="media-library-filters">${field(`${view}-source-filter`, 'Nguồn thu thập', `<select id="${view}-source-filter">${selectOptions(library.options, library.source)}</select>`)}${field(`${view}-file-select`, label, `<select id="${view}-file-select" data-action="select-${view}"${library.files.length ? '' : ' disabled'}>${selectOptions(library.files.length ? library.files.map((file) => [file.path, view === 'image' ? file.path : (file.name || file.path)]) : [['', `Chưa có ${label.toLowerCase()}`]], selected)}</select>`)}</div>`;
}
async function changeMediaLibrarySource(view, value) {
  state.librarySources.set(mediaDraftKey(view), value);
  const { files } = mediaLibrary(view, view === 'image' ? state.images : state.videos);
  const property = view === 'image' ? 'selectedImage' : 'selectedVideo';
  if (!files.some((file) => file.path === state[property])) state[property] = files[0]?.path || '';
  const path = $(`#${view}-analysis-path`);
  if (path) path.value = state[property];
  const db = state.db, loading = loadView({ quiet: true }), revision = state.revision;
  await loading;
  if (state.db === db && state.view === view && state.revision === revision) $(`#${view}-source-filter`)?.focus();
}
async function renderImage(signal) {
  const revision = state.revision, db = state.db;
  const data = await api('images', { signal });
  if (signal?.aborted || revision !== state.revision || db !== state.db) return '';
  state.images = data;
  const files = list(data.files), analyses = list(data.analyses), libraryData = mediaLibrary('image', data);
  if (!libraryData.files.some((file) => file.path === state.selectedImage)) state.selectedImage = libraryData.files[0]?.path || '';
  const selected = libraryData.files.find((file) => file.path === state.selectedImage);
  const selectedId = state.params.get('analysis') || analyses[0]?.id;
  const analysis = analyses.find((item) => String(item.id) === String(selectedId));
  const config = state.bootstrap?.config || {};
  const defaults = mediaDefaults();
  const preview = selected && mediaUrl(selected.path) ? `<img class="image-preview" src="${esc(mediaUrl(selected.path))}" alt="Ảnh cục bộ ${esc(selected.name)}">` : empty('Chưa có ảnh cục bộ', 'Đặt ảnh có quyền xử lý vào thư mục media rồi làm mới. Không nhận đường dẫn ngoài thư mục này.');
  const details = analysis ? `<div class="${String(state.params.get('analysis')) === String(analysis.id) ? 'card-highlight' : ''}" id="analysis-${esc(analysis.id)}">${imageDetails(analysis, data.classifications)}</div>` : empty('Chưa có phân tích ảnh', 'Chạy OCR cục bộ để lưu chữ nhận diện.');
  const library = panel('Thư viện ảnh', '', `${mediaLibraryControls('image', libraryData, state.selectedImage)}${preview}`);
  const analyze = `${keyWarning()}${info('OCR mặc định chỉ dùng Tesseract trên máy, không gọi mô hình. Bỏ qua thị giác ngữ nghĩa tạo kết quả thiếu một phần. Không có chữ nhận diện không có nghĩa ảnh an toàn.')}${!config.tesseract_available ? info('Chưa tìm thấy Tesseract trên PATH máy chủ. Nếu thiếu engine hoặc gói ngôn ngữ, tác vụ sẽ ghi lỗi rõ ràng; không tự tải gói.') : ''}${panel('Đọc ảnh bằng OCR', 'PNG, JPEG, WebP · Việt + Anh mặc định · OCR 30 giây.', `<form data-form="image_analyze"><div class="form-grid">${field('image-analysis-path', 'Ảnh cần phân tích', `<select id="image-analysis-path" name="path" required>${selectOptions(files.length ? files.map((f) => [f.path, f.path]) : [['', 'Chưa có ảnh']], state.selectedImage)}</select>`)}${ocrLanguageField('image', defaults.image.ocr_language)}${check('image-vision', 'vision', 'Bật thêm thị giác ngữ nghĩa · theo cấu hình thị giác đã lưu', config.vision_configured ? defaults.image.vision : false, config.vision_configured ? '' : 'disabled')}${config.vision_remote ? check('image-allow-remote', 'allow_remote', 'Tôi đồng ý gửi ảnh tới model từ xa (có thể tính phí)', false, 'disabled') : ''}</div>${!config.vision_configured ? '<p class="hint">Chưa cấu hình thị giác. Để tùy chọn tắt nếu chỉ đọc chữ.</p>' : ''}${config.vision_remote ? info('Mô hình thị giác đang ở xa: ảnh sẽ rời máy này và có thể phát sinh chi phí. Cần tự xác nhận đồng ý cho từng tác vụ.') : ''}${formEnd('Chạy OCR ảnh', 'Cấu hình gửi thành công được lưu làm mặc định cho lần sau. Không tự tải mô hình; quyền gửi ảnh tới endpoint từ xa phải xác nhận riêng.')}</form>`)}`;
  const results = `${keyWarning()}${panel('Phân tích ảnh đã lưu', `${number(analyses.length)} bản ghi gần đây`, `${analyses.length ? field('saved-image-analysis', 'Chọn bản phân tích', `<select id="saved-image-analysis">${selectOptions(analyses.map((a) => [a.id, `#${a.id} · ${a.source_path || 'Media không khả dụng'}`]), selectedId)}</select>`) : ''}${details}`)}${panel('Phân loại ảnh · hành động riêng', 'Jev nhận bằng chứng đã lưu; không tự gửi khi chạy OCR.', mediaClassificationForm('image', analyses))}`;
  return `<div class="image-workspace section-stack">${workspaceTabs('image')}${workspaceTabPanel('image', 'library', library)}${workspaceTabPanel('image', 'analyze', analyze)}${workspaceTabPanel('image', 'results', results)}</div>`;
}
function videoDetails(analysis, classifications) {
  const evidence = videoEvidence(analysis);
  const cards = evidence.frames.map((frame) => {
    const time = mediaTimestamp(frame.timestamp);
    const speech = speechParagraphs(frame.speech);
    const window = frame.timestamp === null ? '' : `Khoảng ${time}${Number.isFinite(frame.end) ? `–${mediaTimestamp(frame.end)}` : ' trở đi'}. Ghép theo thời gian, không gán lời nói cho cảnh.`;
    return `<figure class="media-evidence-card" data-frame-time="${esc(frame.timestamp ?? 'unknown')}">${frame.url ? `<img class="media-evidence-image" src="${esc(frame.url)}" alt="Khung hình tại ${esc(time)}" loading="lazy">` : '<div class="media-evidence-missing">Không còn ảnh khung hình tại mốc này.</div>'}<figcaption class="media-evidence-caption"><h4 class="media-frame-time">${esc(time)}</h4>${mediaDisclosure('Văn bản giọng nói', `${speech && window ? `<p class="media-evidence-note">${esc(window)}</p>` : ''}${speech}`, analysis.transcript, 'lời nói')}${mediaDisclosure('Văn bản OCR', mediaParagraphs(frame.ocr), analysis.local_ocr, 'OCR')}${mediaDisclosure('Mô tả thị giác', mediaParagraphs(frame.vision), analysis.vision, 'thị giác')}</figcaption></figure>`;
  }).join('');
  const looseSpeech = speechParagraphs(evidence.speechUnassigned) + mediaParagraphs([evidence.fullText]);
  const looseOcr = mediaParagraphs([...evidence.unassignedOcr, evidence.fullOcr]);
  const looseVision = mediaParagraphs(evidence.unassignedVision);
  const loose = looseSpeech || looseOcr || looseVision || !cards ? `<div class="media-unassigned">${looseSpeech || !cards ? mediaDisclosure('Giọng nói toàn video / chưa ghép thời điểm', looseSpeech, analysis.transcript, 'lời nói') : ''}${looseOcr || !cards ? mediaDisclosure('OCR chưa ghép khung hình', looseOcr, analysis.local_ocr, 'OCR') : ''}${looseVision || !cards ? mediaDisclosure('Mô tả chưa ghép khung hình', looseVision, analysis.vision, 'thị giác') : ''}</div>` : '';
  return `${mediaAnalysisHeader('video', analysis, classifications)}${loose}${cards ? `<div class="media-evidence-grid">${cards}</div>` : '<p class="media-evidence-note">Chưa có khung hình có thể hiển thị.</p>'}`;
}
async function renderVideo(signal) {
  const revision = state.revision, db = state.db;
  const data = await api('videos', { signal });
  if (signal?.aborted || revision !== state.revision || db !== state.db) return '';
  state.videos = data;
  const files = list(data.files), analyses = list(data.analyses), libraryData = mediaLibrary('video', data);
  if (!libraryData.files.some((file) => file.path === state.selectedVideo)) state.selectedVideo = libraryData.files[0]?.path || '';
  const selected = libraryData.files.find((file) => file.path === state.selectedVideo);
  const selectedAnalysisId = state.params.get('analysis') || analyses[0]?.id;
  const selectedAnalysis = analyses.find((analysis) => String(analysis.id) === String(selectedAnalysisId));
  const fileOptions = files.map((file) => [file.path, file.name || file.path]);
  const player = selected && mediaUrl(selected.path) ? `<video class="video-thumb" controls playsinline preload="metadata" src="${esc(mediaUrl(selected.path))}" aria-label="Xem video ${esc(selected.name)}"></video><div class="source-meta">${esc(selected.name)} · ${number(selected.size)} byte · ${esc(date(selected.modified))}</div>` : empty('Chưa có video cục bộ', 'Tải một video từ đường dẫn tin nhắn Telegram để bắt đầu.');
  const config = state.bootstrap?.config || {};
  const defaults = mediaDefaults();
  const library = `<div class="split-grid">${panel('Thư viện video', '', `${mediaLibraryControls('video', libraryData, state.selectedVideo)}<div id="video-player">${player}</div>`)}
${panel('Tải video từ Telegram', 'Một liên kết tin nhắn, sử dụng phiên đã đăng nhập.', `<form data-form="download"><div class="form-grid">${field('video-download-url', 'Liên kết tin nhắn chứa video', textInput('video-download-url', 'url', '', 'type="url" required placeholder="https://t.me/kenh/123"'), 'Chỉ một video, không tải playlist.', true)}</div>${formEnd('Tải video', 'Dùng mạng; có thể tải file dung lượng lớn.', false)}</form>`)}</div>`;
  const analyze = `${keyWarning()}${!config.whisper_available ? info('Whisper chưa sẵn sàng trong môi trường máy chủ. Phân tích giọng nói có thể báo lỗi hoặc thiếu bước.') : ''}${!config.vision_configured ? info('Chưa có cấu hình mô hình thị giác. Bạn có thể bỏ qua; kết quả phải ghi nhận khoảng trống này ngay cả khi OCR thành công.') : ''}${config.vision_remote ? info('Mô hình thị giác đang ở xa: khung hình sẽ rời máy này và có thể phát sinh chi phí. Cần tự xác nhận đồng ý cho từng tác vụ.') : ''}${panel('Phân tích lời nói và khung hình', 'Chọn file đã lưu. Lấy khung theo số giây, không tự tải model.', `<form data-form="video_analyze"><div class="form-grid">${field('video-analysis-path', 'File cần phân tích', `<select id="video-analysis-path" name="path" required>${selectOptions(fileOptions.length ? fileOptions : [['', 'Chưa có video']], state.selectedVideo)}</select>`)}${field('video-language', 'Ngôn ngữ lời nói', `<select id="video-language" name="language" required>${selectOptions([['vi', 'Tiếng Việt'], ['en', 'Tiếng Anh'], ['auto', 'Tự nhận diện']], defaults.video.language)}</select>`)}${field('video-whisper-model', 'Mô hình Whisper cục bộ', `<select id="video-whisper-model" name="model">${selectOptions([['tiny', 'Whisper tiny'], ['base', 'Whisper base']], defaults.video.model)}</select>`)}${field('video-interval', 'Số giây mỗi khung hình', textInput('video-interval', 'interval', defaults.video.interval, 'type="number" min="0.5" max="60" step="0.5" required'))}${check('video-ocr', 'ocr', 'Đọc chữ trong khung hình bằng Tesseract cục bộ', defaults.video.ocr)}${ocrLanguageField('video', defaults.video.ocr_language)}${check('video-vision', 'vision', 'Sử dụng mô hình thị giác', config.vision_configured ? defaults.video.vision : false, config.vision_configured ? '' : 'disabled')}</div>${formEnd('Phân tích video', 'Cấu hình gửi thành công được lưu làm mặc định cho lần sau. OCR không thay thế thị giác ngữ nghĩa.')}</form>`)}`;
  const results = `${keyWarning()}${panel('Bản phân tích đã lưu', `${number(analyses.length)} bản phân tích · ${number(list(data.classifications).length)} kết quả phân loại`, `${analyses.length ? field('saved-video-analysis', 'Xem bản phân tích', `<select id="saved-video-analysis" data-action="select-analysis">${selectOptions(analyses.map((analysis) => [analysis.id, `#${analysis.id} · ${analysis.source_path || ''} · ${STATUS_NAMES[analysis.status] || analysis.status}`]), selectedAnalysisId)}</select>`) : ''}${selectedAnalysis ? `<div class="${String(state.params.get('analysis')) === String(selectedAnalysis.id) ? 'card-highlight' : ''}" id="analysis-${esc(selectedAnalysis.id)}">${videoDetails(selectedAnalysis, data.classifications)}</div>` : empty('Chưa có phân tích video', 'Phân tích một file trong thư viện để xem bằng chứng và trạng thái tại đây.')}`)}${panel('Phân loại một bản phân tích', 'Chỉ dùng analysis ID đã lưu, không gán nhãn từ tên file.', mediaClassificationForm('video', analyses))}`;
  return `<div class="video-workspace section-stack">${workspaceTabs('video')}${workspaceTabPanel('video', 'library', library)}${workspaceTabPanel('video', 'analyze', analyze)}${workspaceTabPanel('video', 'results', results)}</div>`;
}
function activeJob(job) { return ['queued', 'pending', 'running', 'cancelling'].includes(job.status); }
function firstChannel(raw) {
  return String(raw || '').split(/[,\n]/).map((item) => item.trim().replace(/^@/, '')).filter(Boolean)[0] || '';
}
export function jobResultTarget(job) {
  const params = job?.params || {};
  switch (job?.kind) {
    case 'collect':
    case 'collect_analyze':
    case 'watch': {
      const username = firstChannel(params.channels);
      return { view: 'messages', params: username ? { username, highlight: 'source' } : {}, label: 'Xem tin đã thu thập' };
    }
    case 'classify': {
      const ids = Array.isArray(params.message_ids) ? params.message_ids.filter((id) => Number.isInteger(id) && id > 0) : [];
      if (ids.length) return { view: 'messages', params: { ids: ids.join(',') }, label: 'Xem tin đã phân loại' };
      const filters = {};
      if (params.username) filters.username = params.username;
      if (params.query) filters.query = params.query;
      return { view: 'messages', params: filters, label: 'Xem kết quả phân loại' };
    }
    case 'search': {
      const keyword = String(params.keyword || '').trim();
      return { view: 'collection', params: keyword ? { highlight: keyword } : {}, label: 'Xem nguồn tìm được' };
    }
    case 'lookup': {
      const query = firstChannel(params.username);
      return { view: 'profiles', params: query ? { query, highlight: query } : {}, label: 'Xem hồ sơ đã tra' };
    }
    case 'download':
      return { view: 'video', params: { tab: 'library' }, label: 'Xem video đã tải' };
    case 'message_extract':
      return { view: 'messages', params: { ids: params.message_id }, label: 'Xem các phần của tin' };
    case 'image_analyze':
    case 'image_classify': {
      const analysis = params.image_id ? { analysis: params.image_id } : {};
      return { view: 'image', params: { ...analysis, tab: 'results' }, label: 'Xem kết quả ảnh' };
    }
    case 'video_analyze':
    case 'video_classify': {
      const analysis = params.analysis_id ? { analysis: params.analysis_id } : {};
      return { view: 'video', params: { ...analysis, tab: 'results' }, label: 'Xem kết quả video' };
    }
    case 'db_backup':
      return { view: 'settings', params: {}, label: 'Xem dữ liệu và sao lưu' };
    default:
      return null;
  }
}
function jobParamsShort(job) {
  const params = job.params && typeof job.params === 'object' ? job.params : {};
  const skip = new Set(['db']);
  const parts = [];
  const add = (label, value) => parts.push(`${label}: ${value}`);
  if (typeof params.channels === 'string' && params.channels.trim()) {
    add('nguồn', String(params.channels).split(/[,\n]/).map((item) => item.trim()).filter(Boolean).slice(0, 3).join(', '));
  }
  if (typeof params.username === 'string' && params.username.trim()) add('username', params.username.trim());
  if (typeof params.keyword === 'string' && params.keyword.trim()) add('từ khoá', params.keyword.trim());
  if (typeof params.path === 'string' && params.path.trim()) add('file', String(params.path).split('/').pop());
  if (typeof params.url === 'string' && params.url.trim()) add('link', String(params.url).split('/').pop());
  for (const [key, label] of [['limit', 'tối đa'], ['since', 'từ'], ['until', 'đến'], ['cycles', 'số tin'], ['minutes', 'phút'], ['analysis_id', 'bản phân tích'], ['image_id', 'bản phân tích'], ['message_id', 'tin'], ['run_id', 'lượt chạy']]) {
    if (params[key] !== undefined && params[key] !== null && params[key] !== '') add(label, params[key]);
  }
  if (params.jev) add('Jev', params.jev_limit ? `tối đa ${params.jev_limit}` : 'bật');
  if (params.ocr) add('OCR', 'bật');
  if (params.vision) add('thị giác', 'bật');
  for (const [key, value] of Object.entries(params)) {
    if (skip.has(key) || parts.length >= 4) break;
    if (['channels', 'username', 'keyword', 'path', 'url', 'limit', 'since', 'until', 'cycles', 'minutes', 'analysis_id', 'image_id', 'message_id', 'run_id', 'jev', 'jev_limit', 'ocr', 'vision'].includes(key)) continue;
    const text = typeof value === 'object' && value !== null ? JSON.stringify(value) : String(value);
    if (text && text !== 'false') parts.push(`${key}: ${text}`);
  }
  const joined = parts.join(' · ') || '—';
  return joined.length > 120 ? `${joined.slice(0, 117)}…` : joined;
}
function jobDetail(job) {
  const detail = state.expandedJobs.get(String(job.id)) || {};
  const logs = detail.logs;
  const logText = Array.isArray(logs) ? logs.map((line) => typeof line === 'string' ? line : pretty(line)).join('\n') : (logs || 'Chưa có nhật ký được ghi nhận.');
  return `<article class="job-card" data-job-id="${esc(job.id)}"><div class="panel-header"><div><h2 class="panel-title">${esc(JOB_NAMES[job.kind] || job.kind || 'Tác vụ')} <span class="source-meta">#${esc(job.id)}</span></h2><p class="panel-subtitle">${esc(date(job.created_at))}${job.params?.db ? ` · ${esc(job.params.db)}` : ''}</p></div>${statusBadge(job.status)}</div><div class="panel-body"><div class="meta-list"><span>Bắt đầu: ${esc(date(job.started_at))}</span><span>Kết thúc: ${esc(date(job.ended_at))}</span><span>Mã thoát: ${job.exit_code === undefined || job.exit_code === null ? '—' : esc(job.exit_code)}</span></div><div class="quick-actions">${jobResultTarget(job) ? button(jobResultTarget(job).label, 'job-result', `data-id="${esc(job.id)}"`) : ''}${button('Ẩn chi tiết', 'job-log', `data-id="${esc(job.id)}" aria-expanded="true" aria-controls="job-log-${esc(job.id)}"`)}${activeJob(job) ? button('Dừng tác vụ', 'cancel-job', `data-id="${esc(job.id)}"`) : ''}</div><div id="job-log-${esc(job.id)}" class="job-log-panel"><h3 class="section-heading">Tham số</h3><pre class="detail-text">${esc(pretty(detail.params || job.params || {}))}</pre><h3 class="section-heading">Nhật ký tiến trình</h3><pre class="job-log" tabindex="0">${esc(logText)}</pre></div></div></article>`;
}
async function renderJobs(signal) {
  const data = await api('jobs', { signal, db: false });
  updateJobs(list(data.items));
  return jobsMarkup();
}
function jobsMarkup() {
  const running = state.jobs.filter(activeJob).length;
  if (!state.jobs.length) {
    return `<div class="section-stack">${info(running ? `${running} tác vụ đang chờ hoặc đang chạy.` : 'Không có tác vụ đang chạy.')}${panel('Lịch sử tác vụ', '', empty('Chưa có tác vụ', 'Bắt đầu một lần thu thập hoặc phân loại để xem tiến trình tại đây.', button('Thu thập dữ liệu', 'collect')))}</div>`;
  }
  const rows = state.jobs.map((job) => {
    const target = jobResultTarget(job);
    const opened = state.expandedJobs.has(String(job.id));
    return `<tr>
      <td data-label="Tác vụ"><div class="source-name">${esc(JOB_NAMES[job.kind] || job.kind || 'Tác vụ')}</div><div class="source-meta">#${esc(String(job.id).slice(0, 8))}</div></td>
      <td data-label="Thời gian"><div>${esc(date(job.created_at))}</div><div class="source-meta">${statusBadge(job.status)}</div></td>
      <td data-label="Tham số" class="job-params">${esc(jobParamsShort(job))}</td>
      <td data-label="Chi tiết">${button(opened ? 'Ẩn chi tiết' : 'Xem chi tiết', 'job-log', `data-id="${esc(job.id)}" aria-expanded="${opened}" aria-controls="job-log-${esc(job.id)}"`)}</td>
      <td data-label="Điều hướng">${target ? button('Điều hướng', 'job-result', `data-id="${esc(job.id)}"`) : '<span class="muted">—</span>'}</td>
    </tr>`;
  }).join('');
  const openedJobs = state.jobs.filter((job) => state.expandedJobs.has(String(job.id)));
  return `<div class="section-stack">${info(running ? `${running} tác vụ đang chờ hoặc đang chạy. Cập nhật mỗi 2 giây khi tab đang hiển thị.` : 'Không có tác vụ đang chạy. Trạng thái và mã thoát dưới đây là kết quả từ máy chủ.')}${panel('Lịch sử tác vụ', `${number(state.jobs.length)} tác vụ gần đây`, `<div class="table-wrap"><table class="data-table jobs-table"><thead><tr><th scope="col">Tác vụ</th><th scope="col">Thời gian</th><th scope="col">Tham số</th><th scope="col">Chi tiết</th><th scope="col">Điều hướng</th></tr></thead><tbody>${rows}</tbody></table></div>`)}${openedJobs.map(jobDetail).join('')}</div>`;
}
function visionStatusMeta(config) {
  if (!config.vision_configured) return '<div class="source-meta">Chưa cấu hình. Nhập khóa và model bên dưới hoặc dùng biến môi trường máy chủ.</div>';
  const label = config.vision_provider === 'openai' ? 'OpenAI-compatible' : 'Gemini';
  const model = typeof config.vision_model === 'string' && config.vision_model ? config.vision_model : 'chưa có model';
  const scope = config.vision_remote ? 'gửi ảnh ra ngoài, có thể tính phí' : 'endpoint cục bộ, ảnh không rời máy này';
  return `<div class="source-meta">${esc(`${label} · ${model}`)} · ${esc(scope)}</div>`;
}
function visionSettingsPanel(config) {
  const provider = config.vision_provider === 'openai' ? 'openai' : 'gemini';
  const model = typeof config.vision_model === 'string' ? config.vision_model : '';
  const urlAttrs = `maxlength="400" placeholder="http://127.0.0.1:11434/v1/chat/completions"${provider === 'gemini' ? ' disabled' : ''}`;
  return panel('Đặt khóa thị giác (Gemini / OpenAI-compatible)', 'Khóa chỉ được gửi khi bạn xác nhận. Máy chủ lưu cấu hình vào file riêng trên máy (quyền 0600, không mã hoá).', `<form data-form="vision"><div class="form-grid">${field('vision-provider', 'Nhà cung cấp thị giác', `<select id="vision-provider" name="vision_provider">${selectOptions([['gemini', 'Gemini API'], ['openai', 'OpenAI-compatible / Qwen-VL cục bộ']], provider)}</select>`)}${field('vision-model', 'Tên model', textInput('vision-model', 'vision_model', model, 'required maxlength="200" placeholder="vd: gemini-2.5-flash"'))}${field('vision-key', 'Khóa API thị giác (lưu file cục bộ 0600)', '<input id="vision-key" name="vision_key" type="password" autocomplete="off" spellcheck="false" maxlength="512">', 'Lưu vào json_folder/dashboard_secrets.json (0600, không mã hoá), không hiển thị lại. Để trống nếu endpoint loopback không cần khóa.', true)}${field('vision-url', 'URL endpoint (OpenAI-compatible)', textInput('vision-url', 'vision_url', '', urlAttrs), 'Chỉ dùng HTTP cho loopback (127.0.0.1, localhost, ::1); endpoint từ xa phải dùng HTTPS và cần khóa.', true)}</div>${formEnd('Lưu cấu hình thị giác', 'Lưu cấu hình không xác thực khóa; chỉ lần chạy thật mới cho biết khóa hợp lệ và có thể bị tính phí.')}</form><div class="divider"></div>${button('Xóa cấu hình thị giác', 'clear-vision')}`);
}
function telegramApiStatus(config) {
  if (!config.api_configured) return '<div class="source-meta">Chưa cấu hình — API cần api_id/api_hash.</div>';
  const shown = config.api_id === null || config.api_id === undefined || config.api_id === '' ? '—' : String(config.api_id);
  return `<div class="source-meta">api_id ${esc(shown)} · api_hash lưu trong json_folder/tg_api.json (0600, không mã hoá, văn bản thuần).</div>`;
}
function telegramApiPanel(config) {
  const configured = Boolean(config.api_configured);
  const apiId = configured && config.api_id !== null && config.api_id !== undefined ? String(config.api_id) : '';
  return panel('Cấu hình phiên Telegram', 'api_id/api_hash dùng chung với CLI qua json_folder/tg_api.json (0600, không mã hoá).', `<div class="activity-list"><div class="activity-row">${icon('key')}<div><div class="source-name">Telegram API</div>${telegramApiStatus(config)}</div>${badge(configured ? 'Đã cấu hình' : 'Chưa cấu hình', configured ? 'success' : 'warning')}</div></div><form data-form="telegram-api" id="telegram-api-form"><div class="form-grid">${field('telegram-api-id', 'api_id', textInput('telegram-api-id', 'api_id', apiId, 'type="number" min="1" max="2147483647" step="1" inputmode="numeric" required'), 'Số nguyên Telegram cấp cho ứng dụng.')}${field('telegram-api-hash', 'api_hash', '<input id="telegram-api-hash" name="api_hash" type="password" maxlength="32" pattern="[0-9a-fA-F]{32}" autocomplete="off" spellcheck="false" required>', 'Đúng 32 ký tự hex (0-9, a-f); không hiển thị lại sau khi lưu.', true)}</div>${formEnd('Lưu cấu hình API', 'Ghi file cục bộ; không kiểm chứng với Telegram.')}</form><p class="hint">Đăng nhập/OTP vẫn chỉ thực hiện qua CLI: .venv-api/bin/python main.py api --login.</p>`);
}
async function renderSettings() {
  const config = state.bootstrap?.config || {};
  return `<div class="section-stack">${panel('Kết nối mô hình', 'Dashboard chỉ hiển thị trạng thái; không đọc hoặc hiển thị lại khóa đã lưu.', `<div class="activity-list"><div class="activity-row">${icon('key')}<div><div class="source-name">Jev</div><div class="source-meta">Khóa lưu file cục bộ 0600 (json_folder/dashboard_secrets.json), không mã hoá.</div></div>${badge(config.jev_configured ? 'Đã cấu hình' : 'Chưa cấu hình', config.jev_configured ? 'success' : 'warning')}</div><div class="activity-row">${icon('scan')}<div><div class="source-name">Mô hình thị giác</div>${visionStatusMeta(config)}</div>${badge(config.vision_configured ? 'Đã cấu hình' : 'Chưa cấu hình', config.vision_configured ? 'success' : 'neutral')}</div><div class="activity-row">${icon('message')}<div><div class="source-name">Whisper cục bộ</div><div class="source-meta">Không tự động tải trọng số từ giao diện này.</div></div>${badge(config.whisper_available ? 'Sẵn sàng' : 'Chưa sẵn sàng', config.whisper_available ? 'success' : 'neutral')}</div></div>`)}<div class="split-grid">${panel('Đặt khóa Jev cho phiên này', 'Khóa chỉ được gửi khi bạn xác nhận; lưu file cục bộ 0600 để lần sau không phải nhập lại.', `<form data-form="settings"><div class="form-grid">${field('settings-jev-key', 'Khóa API Jev', '<input id="settings-jev-key" name="jev_key" type="password" autocomplete="off" spellcheck="false" required>', 'Trường khóa được xóa ngay sau khi gửi.', true)}</div>${formEnd('Đặt khóa Jev', 'Cấu hình không đồng nghĩa khóa đã được nhà cung cấp xác thực.')}</form><div class="divider"></div>${button('Xóa khóa phiên', 'clear-key')}`)}${visionSettingsPanel(config)}</div>${telegramApiPanel(config)}${panel('Dữ liệu và sao lưu', 'Bản sao lưu tạo bằng tác vụ backend, không sửa dữ liệu gốc.', `<dl class="meta-list"><dt>Cơ sở dữ liệu đang dùng</dt><dd>${esc(state.db || 'Chưa có')}</dd><dt>Phiên bản dashboard</dt><dd>${esc(state.bootstrap?.version || 'Chưa cung cấp')}</dd><dt>Phiên Telegram có sẵn</dt><dd>${number(list(config.sessions).length)}</dd></dl>${button('Tạo bản sao lưu', 'backup')}<p class="hint">Bạn sẽ xác nhận trước khi ghi một file sao lưu mới. Tên và kết quả thực tế được ghi trong nhật ký tác vụ.</p>`)}${info('Đăng nhập Telegram bằng CLI hiện có trước khi dùng tác vụ API. Dashboard không hỏi mã OTP, mật khẩu Telegram hay thông tin đăng nhập tương tác.')}</div>`;
}
function updateJobs(jobs) {
  const previous = new Map(state.jobs.map((job) => [String(job.id), job.status]));
  state.jobs = jobs;
  const finished = jobs.filter((job) => previous.has(String(job.id)) && ['queued', 'pending', 'running', 'cancelling'].includes(previous.get(String(job.id))) && !activeJob(job));
  for (const job of finished) toast(`${JOB_NAMES[job.kind] || 'Tác vụ'} #${job.id}: ${STATUS_NAMES[job.status] || job.status}`, ['failed', 'error'].includes(job.status));
  return finished.length > 0;
}
function stopPoll() { clearTimeout(state.pollTimer); state.pollTimer = null; }
function schedulePoll() {
  stopPoll();
  if (document.hidden || !state.jobs.some(activeJob) || state.polling) return;
  state.pollTimer = setTimeout(pollJobs, 2000);
}
async function pollJobs() {
  state.pollTimer = null;
  if (document.hidden || state.polling) return;
  state.polling = true;
  const revision = state.revision;
  try {
    const data = await api('jobs', { db: false });
    const finished = updateJobs(list(data.items));
    if (state.linkedJobId) {
      const linkedJob = state.jobs.find((job) => String(job.id) === String(state.linkedJobId));
      if (linkedJob && !activeJob(linkedJob)) {
        state.linkedJobId = '';
        if (['success', 'succeeded', 'completed', 'done'].includes(linkedJob.status)) {
          await loadLinkedGroupResults();
        } else {
          toast(`Dò group không hoàn tất: ${STATUS_NAMES[linkedJob.status] || linkedJob.status}`, true);
          if (state.view === 'collection') await loadView({ quiet: true });
        }
      }
    }
    if (state.searchJobId) {
      const searchJob = state.jobs.find((job) => String(job.id) === String(state.searchJobId));
      if (searchJob && !activeJob(searchJob)) {
        state.searchJobId = '';
        if (['success', 'succeeded', 'completed', 'done'].includes(searchJob.status)) await loadSourceResults();
        else {
          toast(`Tìm nguồn không hoàn tất: ${STATUS_NAMES[searchJob.status] || searchJob.status}`, true);
          if (state.view === 'collection') await loadView({ quiet: true });
        }
      }
    }
    for (const [id] of state.expandedJobs) {
      const job = state.jobs.find((item) => String(item.id) === id);
      if (job && (activeJob(job) || finished)) {
        const detail = await api(`jobs/${encodeURIComponent(id)}`, { db: false });
        state.expandedJobs.set(id, detail.job || detail);
      }
    }
    if (revision === state.revision && state.view === 'jobs') {
      const focused = document.activeElement?.closest('[data-action]');
      const focusAction = focused?.dataset.action, focusId = focused?.dataset.id;
      $('#view-root').innerHTML = jobsMarkup();
      if (focusAction) $$('[data-action]', $('#view-root')).find((node) => node.dataset.action === focusAction && node.dataset.id === focusId)?.focus({ preventScroll: true });
    } else if (finished && revision === state.revision && ['overview', 'messages', 'sources', 'video', 'image', 'profiles'].includes(state.view)) {
      await loadView({ quiet: true });
    }
  } catch (error) { toast(`Không cập nhật được tác vụ: ${error.message}`, true); }
  finally { state.polling = false; schedulePoll(); }
}
async function fetchSourceResults({ excludeCollected = true, onlyLinked = false } = {}) {
  const data = await api(`search-results?limit=100&exclude_collected=${excludeCollected ? 1 : 0}`);
  const items = list(data.items);
  state.searchResults = onlyLinked
    ? items.filter((item) => list(item.keywords).some((word) => String(word).startsWith('group của ')))
    : items;
  return state.searchResults.length;
}
async function loadLinkedGroupResults() {
  const count = await fetchSourceResults({ excludeCollected: false, onlyLinked: true });
  if (state.view === 'collection') await loadView({ quiet: true });
  toast(count
    ? `Đã dò được ${number(count)} group thảo luận; tick group cần thu thập.`
    : 'Không dò được group công khai nào từ các kênh đã chọn.');
}
async function loadSourceResults() {
  const count = await fetchSourceResults();
  if (state.view === 'collection') await loadView({ quiet: true });
  toast(count
    ? `Đã nhận ${number(count)} nguồn mới từ tìm kiếm.`
    : 'Không có nguồn mới: kết quả đã thu thập hoặc từ khoá không khớp.');
}
function closeDrawer() {
  ++state.drawerRevision;
  const drawer = $('#drawer');
  if (drawer?.open) drawer.close();
  state.drawerTrigger?.focus({ preventScroll: true });
}
const HEURISTIC_CONTEXT = Object.freeze({
  neutral: 'Câu trung tính, không nghiêng về tường thuật hay kêu gọi',
  reporting: 'Bài tường thuật/cảnh báo, đã trừ điểm',
});
const heuristicTone = (score) => Number(score) >= 60 ? 'danger' : Number(score) >= 25 ? 'warning' : 'success';
function heuristicPoints(value) {
  const points = Number(value);
  if (!Number.isFinite(points)) return '—';
  const text = new Intl.NumberFormat('vi-VN', { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(Math.abs(points));
  return `${points < 0 ? '−' : '+'}${text}`;
}
function heuristicSignals(signals) {
  const rows = list(signals);
  if (!rows.length) return '<p class="muted">Không có tín hiệu nào khớp.</p>';
  return `<ul class="heuristic-signals">${rows.map((signal) => {
    const terms = list(signal.matched);
    return `<li><span class="heuristic-signal-label">${esc(signal.label || 'Tín hiệu')}</span><span class="heuristic-signal-points${Number(signal.points) < 0 ? ' is-negative' : ''}">${heuristicPoints(signal.points)}</span>${terms.length ? `<span class="heuristic-signal-terms muted">khớp: ${terms.map((term) => `“${esc(term)}”`).join(', ')}</span>` : ''}</li>`;
  }).join('')}</ul>`;
}
function heuristicVersion(latest) {
  const analyzer = latest.analyzer_version || '';
  const match = /^(?:(.+)\+)?sha256:([a-f0-9]+)$/i.exec(analyzer);
  const rubric = latest.rubric_version || match?.[1];
  return [rubric ? `Rubric ${rubric}` : '',
    analyzer ? `bộ chấm ${match ? match[2].slice(0, 12) : analyzer}` : ''].filter(Boolean).join(' · ');
}
function heuristicPanel(analyses) {
  const rows = list(analyses);
  const subtitle = 'Điểm theo quy tắc, tách khỏi Jev; không phải kết luận pháp lý.';
  if (!rows.length) return panel('Phân tích heuristic', subtitle, '<p class="muted">Tin này chưa có phân tích heuristic.</p>');
  const latest = rows[0];
  const older = rows.slice(1);
  const score = Number(latest.score) || 0;
  const category = latest.category_vi || latest.category || 'Chưa xếp nhóm';
  const history = older.length
    ? `<details class="heuristic-history"><summary>${number(older.length)} lần phân tích trước</summary>${older.map((row) => `<p class="muted">Lần #${esc(row.run_id)} · ${number(row.score)} điểm · ${esc(levelLabel(row.level))} · ${esc(row.category_vi || row.category || '—')}</p>`).join('')}</details>`
    : '';
  const version = heuristicVersion(latest);
  return panel('Phân tích heuristic', subtitle, `<div class="heuristic-summary"><div class="heuristic-score"><strong>${number(score)}</strong><span>điểm</span></div><div class="quick-actions">${badge(levelLabel(latest.level), heuristicTone(score))}${badge(category, 'blue')}${latest.requires_review ? badge('Cần người duyệt', 'warning') : ''}</div></div>${latest.summary ? `<p class="heuristic-summary-text">${esc(latest.summary)}</p>` : ''}${heuristicSignals(latest.signals)}<p class="heuristic-note">Cách tính: nhóm mạnh nhất cộng đủ điểm, mỗi nhóm phụ cộng 40%; sau đó cộng tín hiệu ngữ cảnh (lời kêu gọi, vũ khí, thời điểm, địa điểm, mục tiêu) và trừ điểm khi câu mang tính tường thuật/cảnh báo. Điểm được làm tròn và chặn ở 100. Mức: dưới 25 thông thường, 25–59 cần xem xét, từ 60 rủi ro cao.</p>${latest.context ? `<p class="muted heuristic-context">Ngữ cảnh: ${esc(HEURISTIC_CONTEXT[latest.context] || latest.context)}.</p>` : ''}${history}${version ? `<p class="muted heuristic-version">${esc(version)}</p>` : ''}`);
}
function messagePartsDetail(message, selectedKind = '') {
  return messageParts(message).map((part) => `<section class="message-part-detail${part.kind === selectedKind ? ' is-selected' : ''}"><h3>${MESSAGE_TYPES[part.kind]}</h3><div class="quick-actions">${labelBadge(part.label, part.classification_stale ? 'stale' : part.classification_status)}${part.provider ? `<span class="part-provider">${esc(part.provider)}</span>` : ''}</div>${part.content ? `<pre class="detail-text">${esc(part.content)}</pre>` : ''}${messagePartNotice(part) ? `<p class="part-notice${part.status === 'error' ? ' part-notice--error' : ''}">${esc(messagePartNotice(part))}</p>` : ''}${part.content_truncated ? `<p class="part-notice">Nội dung hiển thị đã rút gọn.${part.analysis_id ? ' Mở bản phân tích để xem đầy đủ.' : ''}</p>` : ''}${part.analysis_id ? button('Mở bản phân tích', 'message-part-result', `data-part-type="${part.kind}" data-analysis-id="${esc(part.analysis_id)}"`) : ''}${messagePartActions(message, part)}</section>`).join('');
}
async function openMessage(id, trigger, selectedKind = '') {
  const revision = ++state.drawerRevision;
  const db = state.db;
  state.drawerTrigger = trigger;
  const drawer = $('#drawer'), content = $('#drawer-content');
  if (!drawer || !content) return;
  drawer.removeAttribute('aria-labelledby');
  drawer.setAttribute('aria-label', 'Chi tiết tin nhắn');
  content.innerHTML = '<div class="empty-state" role="status">Đang tải chi tiết tin nhắn…</div>';
  if (!drawer.open) drawer.showModal();
  try {
    const data = await api(`messages/${encodeURIComponent(id)}`);
    if (revision !== state.drawerRevision || db !== state.db || !drawer.open) return;
    const message = data.message || {};
    const url = externalUrl(message.url);
    content.innerHTML = `<div class="section-stack"><div><p class="section-heading">Tin nhắn #${esc(message.id || id)}</p><h2 id="message-detail-title">${esc(message.channel || message.username || 'Chi tiết nội dung')}</h2><div class="quick-actions">${demoBadge(message.namespace)}<span class="message-origin">${messageParts(message).length} phần xử lý riêng</span></div></div>${messagePartsDetail(message, selectedKind)}<dl class="meta-list"><dt>Username</dt><dd>${esc(message.username || '—')}</dd><dt>Đăng lúc</dt><dd>${esc(date(message.posted_at))}</dd><dt>Thu thập lúc</dt><dd>${esc(date(message.collected_at))}</dd><dt>Telegram message ID</dt><dd>${esc(message.message_id ?? '—')}</dd><dt>Heuristic (không phải Jev)</dt><dd>${number(message.score)} · ${esc(levelLabel(message.level))} · ${esc(message.heuristic_category || '')}</dd><dt>Mô hình Jev</dt><dd>${esc(message.classification_model || 'Chưa có')}</dd></dl>${url ? `<a class="btn btn--secondary" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${icon('external', 16)} Mở tin nhắn gốc</a>` : ''}${panel('Lịch sử phân loại Jev', 'Bản ghi từ cơ sở dữ liệu; nhãn là tín hiệu cần người duyệt, không phải kết luận pháp lý.', list(data.classifications).length ? list(data.classifications).map((classification) => `<div class="detail-block">${statusBadge(classification.status)} ${labelBadge(classification.label, classification.status)}<pre class="detail-text">${esc(pretty(classification))}</pre></div>`).join('') : '<p class="muted">Chưa có lịch sử phân loại.</p>')}${heuristicPanel(data.analyses)}${data.entity ? panel('Nguồn đã lưu', '', `<pre class="detail-text">${esc(pretty(data.entity))}</pre>`) : ''}</div>`;
    drawer.setAttribute('aria-labelledby', 'message-detail-title');
  } catch (error) { if (revision === state.drawerRevision) content.innerHTML = `<div role="alert">${info(error.message)}</div>`; }
}
function values(form) {
  const result = Object.fromEntries(new FormData(form));
  $$('input[type="checkbox"][name]', form).forEach((input) => { result[input.name] = input.checked; });
  $$('input[type="number"][name]', form).forEach((input) => { result[input.name] = Number(input.value); });
  return result;
}
function lines(value) { return String(value || '').split(/[\n,]+/).map((item) => item.trim()).filter(Boolean); }
function formError(form, message) {
  const target = $('[data-form-error]', form);
  if (target) { target.hidden = false; target.textContent = message; }
}
function confirmJob(kind, params) {
  const costs = params.jev || ['classify', 'video_classify', 'image_classify'].includes(kind) || (kind === 'video_analyze' && params.vision) || (kind === 'image_analyze' && params.vision);
  let budget = '';
  if (params.jev) budget = `\nNgân sách Jev: tối đa ${params.jev_limit} yêu cầu.`;
  if (kind === 'classify') budget = `\nNgân sách: tối đa ${params.limit} yêu cầu Jev.`;
  if (['video_classify', 'image_classify'].includes(kind)) budget = '\nNgân sách: 1 yêu cầu Jev.';
  if (kind === 'video_analyze' && params.vision) budget = `\nLấy khung mỗi ${params.interval} giây; mỗi khung là một yêu cầu thị giác.`;
  if (kind === 'image_analyze' && params.vision) budget = '\nNgân sách thị giác: 1 ảnh.';
  const network = ['collect', 'watch', 'lookup', 'search', 'download'].includes(kind);
  if (!costs && !network && kind !== 'db_backup') return true;
  return window.confirm(`${JOB_NAMES[kind] || 'Bắt đầu tác vụ'}?\n${kind === 'db_backup' ? 'Máy chủ sẽ tạo một file sao lưu mới của cơ sở dữ liệu đang chọn.' : network ? 'Tác vụ sẽ truy cập mạng và ghi kết quả vào dữ liệu cục bộ.' : 'Nội dung đã lưu sẽ được gửi đến nhà cung cấp mô hình.'}${costs ? ['video_analyze', 'image_analyze'].includes(kind) ? '\nẢnh hoặc khung hình sẽ được gửi tới endpoint thị giác đã cấu hình (có thể ở xa) và có thể phát sinh chi phí.' : '\nNội dung có thể được gửi đến mô hình bên ngoài và có thể phát sinh chi phí.' : ''}${budget}\nChỉ tiếp tục nếu bạn có quyền xử lý dữ liệu này.`);
}
async function postJob(kind, params) {
  const response = await api('jobs', { method: 'POST', db: false, body: { kind, db: state.db, params } });
  if (!response.job?.id) throw new ApiError('Máy chủ chưa xác nhận mã tác vụ. Hãy kiểm tra danh sách tác vụ trước khi gửi lại.', 0, 'missing_job');
  state.jobs = [response.job, ...state.jobs.filter((job) => String(job.id) !== String(response.job.id))];
  return response.job;
}
async function createJob(kind, params) {
  const job = await postJob(kind, params);
  toast(`Đã tiếp nhận tác vụ #${job.id}. Kết quả chỉ có sau khi tiến trình hoàn tất.`);
  await navigate('jobs');
  schedulePoll();
}
async function submitForm(event) {
  const form = event.target.closest('form[data-form]');
  if (!form) return;
  event.preventDefault();
  if (form.dataset.busy === 'true' || !form.reportValidity()) return;
  const kind = form.dataset.form;
  const params = values(form);
  if (['collect', 'watch', 'lookup', 'search', 'collect-search', 'download'].includes(kind)) {
    // Ignore stale controls; Telegram connection choices belong to the server.
    delete params.backend; delete params.session;
  }
  if (kind === 'messages-filter' || kind === 'profiles-filter') {
    Object.keys(params).forEach((key) => { if (params[key] === '') delete params[key]; });
    await navigate(kind === 'messages-filter' ? 'messages' : 'profiles', params); return;
  }
  const errorNode = $('[data-form-error]', form);
  if (errorNode) { errorNode.hidden = true; errorNode.textContent = ''; }
  if (kind === 'message-analyze') { await submitMessageAnalysis(form, params); return; }
  if (kind === 'watch-create') { await submitWatchCreate(form, params); return; }
  const config = state.bootstrap?.config || {};
  let visionBody = null;
  let telegramBody = null;
  let searchParams = null;
  if (kind === 'settings') {
    const input = $('[name="jev_key"]', form);
    const key = String(params.jev_key || '').trim();
    if (!key) { formError(form, 'Nhập khóa API Jev.'); return; }
    input.value = '';
    if (!window.confirm('Gửi khóa Jev đến máy chủ dashboard cục bộ? Khóa được lưu vào file cục bộ 0600 (không mã hoá) để dùng cho các lần sau.')) return;
    params.jev_key = key;
  } else if (kind === 'vision') {
    const provider = String(params.vision_provider || '').trim() === 'openai' ? 'openai' : 'gemini';
    const model = String(params.vision_model || '').trim();
    const key = String(params.vision_key || '').trim();
    const url = String(params.vision_url || '').trim();
    const keyInput = $('[name="vision_key"]', form);
    if (keyInput) keyInput.value = '';
    if (!model) { formError(form, 'Nhập tên model thị giác.'); return; }
    if (provider === 'gemini' && !key) { formError(form, 'Gemini cần API key; khóa sẽ được lưu vào file cục bộ 0600.'); return; }
    if (provider === 'openai' && !url) { formError(form, 'Provider openai cần URL endpoint: loopback cho Qwen-VL cục bộ, hoặc HTTPS từ xa.'); return; }
    if (provider === 'openai') {
      let endpoint;
      try { endpoint = new URL(url); } catch { formError(form, 'URL endpoint không hợp lệ.'); return; }
      const host = endpoint.hostname.replace(/^\[|\]$/g, '');
      const loopback = host === '127.0.0.1' || host === 'localhost' || host === '::1' || host.startsWith('127.');
      if (!['http:', 'https:'].includes(endpoint.protocol) || endpoint.username || endpoint.password || endpoint.search || endpoint.hash) {
        formError(form, 'Endpoint phải là http(s)://host/đường-dẫn, không kèm thông tin đăng nhập, query hay fragment.'); return;
      }
      if (endpoint.protocol === 'http:' && !loopback) { formError(form, 'Chỉ dùng HTTP cho loopback (127.0.0.1, localhost, ::1); endpoint từ xa phải dùng HTTPS.'); return; }
    }
    if (!window.confirm('Gửi cấu hình thị giác đến máy chủ dashboard cục bộ? Khóa được lưu vào file cục bộ 0600 (không mã hoá) để lần sau không phải nhập lại. Lưu cấu hình chưa xác thực khóa với nhà cung cấp.')) return;
    visionBody = { vision_provider: provider, vision_model: model };
    if (key) visionBody.vision_key = key;
    if (provider === 'openai' && url) visionBody.vision_url = url;
  } else if (kind === 'telegram-api') {
    const hashInput = $('[name="api_hash"]', form);
    const apiId = Number(params.api_id);
    const hash = String(params.api_hash || '').trim();
    if (hashInput) hashInput.value = '';
    if (!Number.isInteger(apiId) || apiId < 1 || apiId > 2147483647) { formError(form, 'api_id phải là số nguyên trong khoảng 1..2147483647.'); return; }
    if (!/^[0-9a-fA-F]{32}$/.test(hash)) { formError(form, 'api_hash phải đúng 32 ký tự hex (0-9, a-f).'); return; }
    if (!window.confirm('Lưu api_id/api_hash vào json_folder/tg_api.json (quyền 0600, không mã hoá)? CLI đọc file này để đăng nhập Telegram; dashboard không đăng nhập thay.')) return;
    telegramBody = { api_id: apiId, api_hash: hash };
  } else if (kind === 'collect-source') {
    const context = state.sourceCollect;
    if (!context || context.db !== state.db || !$('#collect-source')?.open) { formError(form, 'Cấu hình đã hết hiệu lực. Đóng và mở lại từ nguồn dữ liệu.'); return; }
    const limit = sourceCollectLimit(params.limit);
    if (!limit) { formError(form, 'Số tin phải là số nguyên từ 1 đến 1000.'); return; }
    const range = collectRangeParams(state.sourceCollectRange);
    if (range.error) { formError(form, range.error); return; }
    const rangeLabel = collectRangeLabel(state.sourceCollectRange);
    const linkedGroups = params.linked_groups === true;
    if (!window.confirm(`Thu thập thêm tối đa ${limit} tin từ ${context.label}?\n${rangeLabel ? `Khoảng thời gian: ${rangeLabel}.` : 'Lấy tin mới nhất của nguồn.'}\nTác vụ dùng Telegram API, bật Jev (tối đa ${limit} yêu cầu) và có thể phát sinh chi phí.`)) return;
    form.dataset.busy = 'true';
    const submit = $('button[type="submit"]', form);
    if (submit) submit.disabled = true;
    try {
      const job = await postJob('collect', { ...sourceCollectParams(context.handle, limit), linked_groups: linkedGroups, ...range.params });
      closeSourceCollect();
      toast(`Đã tiếp nhận tác vụ #${job.id}.`);
      schedulePoll();
      await navigate('jobs');
    } catch (error) { formError(form, error.message); }
    finally { form.dataset.busy = 'false'; if (submit) submit.disabled = false; }
    return;
  } else if (kind === 'collect-analyze') {
    const result = collectAnalyzeParams(params);
    if (result.error) { formError(form, result.error); return; }
    const sources = list(state.collectSources).map((source) => ({ ...source, limit: collectLimit(source.limit) }));
    if (!sources.length) { formError(form, 'Chưa chọn nguồn nào để thu thập.'); return; }
    const range = collectRangeParams();
    if (range.error) { formError(form, range.error); return; }
    const linkedGroups = $('input[name="linked_groups"]')?.checked ?? true;
    const types = [result.params.image ? 'ảnh' : '', result.params.video ? 'video' : ''].filter(Boolean).join(' và ');
    const rangeLabel = collectRangeLabel();
    if (!window.confirm(`Gửi ${sources.length} tác vụ vừa thu thập vừa phân tích ${types}?\n${rangeLabel ? `Khoảng thời gian: ${rangeLabel}.` : 'Lấy tin mới nhất của mỗi nguồn.'}\nMỗi nguồn tối đa 1000 yêu cầu Jev mỗi lần chạy.\nPhân tích ảnh/video có thể gọi mô hình và phát sinh chi phí.\nKết quả được ghi vào cơ sở dữ liệu đang chọn.`)) return;
    let sent = 0;
    try {
      for (const source of sources) {
        await postJob('collect_analyze', { channels: source.username, limit: source.limit, jev: true, jev_limit: Math.min(MAX_COLLECT_LIMIT, source.limit), linked_groups: linkedGroups, ...result.params, ...range.params });
        sent += 1;
      }
    } catch (error) {
      state.collectSources = state.collectSources.slice(sent);
      closeAnalyzeBatch();
      if (state.view === 'collection') await loadView({ quiet: true });
      schedulePoll();
      toast(`Đã gửi ${number(sent)}/${number(sources.length)} tác vụ. ${error.message}`, true);
      return;
    }
    state.collectSources = [];
    closeAnalyzeBatch();
    schedulePoll();
    toast(`Đã gửi ${number(sent)} tác vụ thu thập và phân tích.`);
    await navigate('jobs');
    return;
  } else if (kind === 'collect-search') {
    const keyword = String(params.keyword || '').trim();
    const limit = 20; // Keep the existing search default without exposing another control.
    if (!keyword) { formError(form, 'Nhập từ khóa cần tìm nguồn.'); return; }
    if (!config.api_configured) { formError(form, 'Chưa cấu hình api_id/api_hash. Mở Cài đặt để nhập trước khi tìm nguồn bằng Telegram API.'); return; }
    if (!window.confirm('Tìm nguồn bằng Telegram API?\nTác vụ dùng mạng và phiên CLI đã đăng nhập; kết quả được lưu vào cơ sở dữ liệu đang chọn.')) return;
    searchParams = { keyword, limit };
  } else {
    if (['collect', 'watch'].includes(kind)) {
      params.channels = String(params.channels || '').trim();
      if (!lines(params.channels).length) { formError(form, 'Nhập ít nhất một kênh hoặc nhóm công khai.'); return; }
      if (kind === 'watch') {
        delete params.limit; delete params.backend;
        const infinite = $('[name="infinite"]', form)?.checked === true;
        delete params.infinite; // UI-only checkbox; the API accepts once instead.
        params.once = !infinite;
        params.cycles = Number(params.cycles);
        if (!Number.isInteger(params.cycles) || params.cycles < 0 || params.cycles > 1000) { formError(form, 'Số tin mới phải là 0..1000 (0 = không giới hạn).'); return; }
        if (infinite) { delete params.minutes; }
        else {
          params.minutes = Number(params.minutes);
          if (!Number.isInteger(params.minutes) || params.minutes < 1 || params.minutes > 1440) { formError(form, 'Cửa sổ theo dõi phải là 1..1440 phút.'); return; }
        }
      }
    }
    if (kind === 'download') {
      let url;
      try { url = new URL(params.url); } catch { formError(form, 'Nhập một liên kết HTTPS Telegram hợp lệ.'); return; }
      if (url.protocol !== 'https:' || !['t.me', 'telegram.me'].includes(url.hostname) || url.username || url.password) { formError(form, 'Chỉ chấp nhận liên kết HTTPS từ t.me hoặc telegram.me.'); return; }
    }
    if (['video_classify', 'image_classify'].includes(kind)) {
      const image = kind === 'image_classify';
      const key = image ? 'image_id' : 'analysis_id';
      params[key] = Number(params[key]);
      if (!state.bootstrap?.config?.jev_configured) { formError(form, 'Cần đặt khóa Jev trong cài đặt trước khi phân loại. Khóa chỉ được kiểm tra hiệu lực khi gọi nhà cung cấp.'); return; }
      const analysis = list((image ? state.images : state.videos)?.analyses).find((item) => Number(item.id) === params[key]);
      if (!analysis) { formError(form, 'Chọn một bản phân tích đã lưu.'); return; }
      // The analysis list is the explicit choice; partial evidence is flagged automatically.
      if (!['ready', 'success'].includes(analysis.status)) params.allow_partial = true;
      else delete params.allow_partial;
      delete params.recheck;
    }
    if (kind === 'image_analyze') {
      params.vision = params.vision === true;
      if (params.vision && !config.vision_configured) { formError(form, 'Chưa cấu hình thị giác. Mở Cài đặt để đặt khóa và model, hoặc tắt tùy chọn.'); return; }
      if (params.vision && config.vision_remote && params.allow_remote !== true) { formError(form, 'Cần tự xác nhận đồng ý gửi ảnh tới model từ xa; tác vụ có thể bị tính phí.'); return; }
      params.allow_remote = Boolean(params.allow_remote);
      if (!params.vision || !config.vision_remote) delete params.allow_remote;
    }
    if (kind === 'video_analyze') {
      params.vision = params.vision === true;
      params.interval = Number(params.interval) || 5;
      if (params.vision && !config.vision_configured) { formError(form, 'Chưa cấu hình thị giác. Mở Cài đặt để đặt khóa và model, hoặc tắt tùy chọn.'); return; }
      if (params.vision && config.vision_remote && !window.confirm('Khung hình sẽ được gửi tới model từ xa và có thể phát sinh chi phí. Tiếp tục?')) return;
    }
    if (!confirmJob(kind, params)) return;
  }
  form.dataset.busy = 'true';
  const submit = $('button[type="submit"]', form);
  if (submit) { submit.disabled = true; submit.setAttribute('aria-busy', 'true'); }
  const status = $('[data-form-status]', form);
  if (status) status.textContent = 'Đang gửi yêu cầu…';
  try {
    if (kind === 'settings') {
      await api('settings', { method: 'POST', db: false, body: { jev_key: params.jev_key } });
      params.jev_key = '';
      await bootstrap();
      toast('Máy chủ đã tiếp nhận cấu hình khóa cho phiên này. Chưa kiểm tra hiệu lực với nhà cung cấp.');
      await loadView();
    } else if (kind === 'vision') {
      await api('settings', { method: 'POST', db: false, body: visionBody });
      await bootstrap();
      toast('Máy chủ đã tiếp nhận cấu hình thị giác. Khóa chưa được xác thực với nhà cung cấp; chỉ lần chạy thật mới cho biết hợp lệ và có thể bị tính phí.');
      await loadView();
    } else if (kind === 'telegram-api') {
      await api('settings', { method: 'POST', db: false, body: telegramBody });
      await bootstrap();
      toast('Đã lưu api_id/api_hash; chưa kiểm chứng với Telegram');
      await loadView();
    } else if (kind === 'collect-search') {
      const job = await postJob('search', searchParams);
      state.searchJobId = String(job.id);
      state.searchResults = [];
      await loadView({ quiet: true });
      toast('Đã gửi tác vụ tìm nguồn. Kết quả hiện khi hoàn tất.');
      schedulePoll();
    } else {
      await createJob(kind, params);
      if (['image_analyze', 'video_analyze'].includes(kind)) saveMediaDefaults(kind, params);
      if (kind === 'image_analyze') {
        const consent = $('[name="allow_remote"]', form);
        if (consent) consent.checked = false;
      }
    }
  } catch (error) {
    params.jev_key = '';
    const visionKeyInput = $('[name="vision_key"]', form);
    if (visionKeyInput) visionKeyInput.value = '';
    const hashInput = $('[name="api_hash"]', form);
    if (hashInput) hashInput.value = '';
    formError(form, error.message); if (status) status.textContent = ''; toast(error.message, true);
  }
  finally { delete form.dataset.busy; if (submit) { submit.disabled = false; submit.removeAttribute('aria-busy'); } }
}
function syncFormOptions() {
  for (const prefix of ['collect', 'watch']) {
    const form = $(`form[data-form="${prefix}"]`);
    if (!form) continue;
    const enabled = $('[name="jev"]', form)?.checked;
    const budgetInput = $('[name="jev_limit"]', form);
    if (budgetInput) budgetInput.disabled = !enabled;
    if (prefix === 'watch') {
      const infinite = $('[name="infinite"]', form)?.checked === true;
      const minutes = $('[name="minutes"]', form);
      if (minutes) minutes.disabled = infinite;
    }
    const budget = $('[name="jev_limit"]', form)?.value || 10;
    const note = $(`[data-budget="${prefix}"]`, form);
    if (note) note.textContent = enabled ? `Ngân sách Jev: tối đa ${number(budget)} yêu cầu trong lần chạy này. Có thể phát sinh chi phí.` : 'Jev đang tắt. Không gửi yêu cầu phân loại mô hình trong tác vụ này.';
  }
  const imageForm = $('form[data-form="image_analyze"]');
  if (imageForm) {
    const consent = $('[name="allow_remote"]', imageForm);
    if (consent) consent.disabled = !$('[name="vision"]', imageForm)?.checked;
  }
  const videoForm = $('form[data-form="video_analyze"]');
  if (videoForm) {
    const consent = $('[name="allow_remote"]', videoForm);
    if (consent) consent.disabled = $('[name="skip_vision"]', videoForm)?.checked !== false;
  }
}
function syncVisionForm(form = $('form[data-form="vision"]')) {
  if (!form) return;
  const provider = $('[name="vision_provider"]', form)?.value === 'openai' ? 'openai' : 'gemini';
  const urlInput = $('[name="vision_url"]', form);
  if (!urlInput) return;
  urlInput.disabled = provider === 'gemini';
  if (provider === 'gemini') urlInput.value = '';
}
async function handleAction(event) {
  const nav = event.target.closest('[data-view]');
  if (nav && !nav.closest('#view-root')) { event.preventDefault(); await navigate(nav.dataset.view); return; }
  const target = event.target.closest('[data-action]');
  if (!target || target.disabled || target.tagName === 'SELECT') return;
  const action = target.dataset.action;
  try {
    if (Object.hasOwn(VIEWS, action)) { await navigate(action); return; }
    if (action === 'collect') { await navigate('collection'); return; }
    if (action === 'watch-create') { openWatchCreate(target); return; }
    if (action === 'watch-create-close') { closeWatchCreate(); return; }
    if (['watch-pause', 'watch-resume', 'watch-delete'].includes(action)) { await changeWatchState(target.dataset.id, action.slice('watch-'.length), target); return; }
    if (action === 'overview-source' || action === 'overview-chart') {
      if (state.view !== 'overview' || state.overviewDb !== state.db || !state.overview) return;
      if (action === 'overview-source') {
        const id = target.dataset.sourceId || '';
        if (id && !list(state.overview.sources).some((source) => String(source.id) === id)) return;
        state.overviewSource = id;
      } else {
        if (!['bar', 'pie'].includes(target.dataset.chart)) return;
        state.overviewChart = target.dataset.chart;
      }
      updateOverviewChart();
      return;
    }
    if (action === 'collection-tab') { activateCollectionTab(target.dataset.tab); return; }
    if (action === 'collect-analyze') { openAnalyzeBatch(); return; }
    if (action === 'analyze-batch-close') { closeAnalyzeBatch(); return; }
    if (action === 'workspace-tab' && target.dataset.workspace === state.view) { activateWorkspaceTab(state.view, target.dataset.tab); return; }
    if (action === 'collect-find-groups') {
      const picked = $$('#view-root input[name="source-pick"]:checked')
        .map((node) => state.searchResults[Number(node.dataset.index)]).filter(Boolean)
        .filter((item) => String(item.kind || '').toLowerCase() === 'channel');
      if (!picked.length) { toast('Chọn ít nhất một nguồn loại Kênh trong kết quả tìm kiếm.', true); return; }
      const channels = picked.map((item) => item.username
        || (item.telegram_id ? `-${1000000000000 + Number(item.telegram_id)}` : '')).filter(Boolean);
      if (!channels.length) { toast('Các kênh đã chọn chưa có username/ID để dò group.', true); return; }
      try {
        const job = await postJob('linked_groups', { channels: channels.join(',') });
        state.linkedJobId = job?.id || '';
        schedulePoll();
        if (state.view === 'collection') await loadView({ quiet: true });
        toast(`Đang dò group của ${number(channels.length)} kênh; danh sách cập nhật khi tác vụ xong.`);
      } catch (error) { toast(error.message, true); }
      return;
    }
    if (action === 'collect-add-manual') {
      const raw = $('#collect-manual-source')?.value || '';
      const names = raw.split(/[,\n]/).map((item) => item.trim().replace(/^@/, '')).filter(Boolean);
      if (!names.length) { toast('Nhập username hoặc ID của kênh/nhóm cần thêm.', true); return; }
      const added = addCollectSources(names.map((username) => ({ username })), $('#collect-global-limit')?.value);
      const input = $('#collect-manual-source');
      if (input) input.value = '';
      await loadView({ quiet: true });
      toast(added ? `Đã thêm ${number(added)} nguồn vào danh sách chọn.` : 'Nguồn đã có trong danh sách chọn.');
      return;
    }
    if (action === 'collect-add') {
      const picked = $$('#view-root input[name="source-pick"]:checked').map((node) => state.searchResults[Number(node.dataset.index)]).filter(Boolean);
      if (!picked.length) { toast('Chưa chọn nguồn nào trong kết quả tìm kiếm.', true); return; }
      const added = addCollectSources(picked, $('#collect-global-limit')?.value);
      const pickedNames = new Set(picked.map((item) => String(item?.username || '').replace(/^@/, '').trim().toLowerCase()));
      state.searchResults = state.searchResults.filter((item) => !pickedNames.has(String(item?.username || '').replace(/^@/, '').trim().toLowerCase()));
      $$('#view-root input[name="source-pick"]').forEach((node) => { node.checked = false; });
      const selectAll = $('#collect-select-all');
      if (selectAll) selectAll.checked = false;
      activateCollectionTab('selected');
      await loadView({ quiet: true });
      toast(`Đã thêm ${number(added)} nguồn vào danh sách chọn.`);
      return;
    }
    if (action === 'collect-select-all') {
      $$('#view-root input[name="source-pick"]').forEach((node) => { node.checked = target.checked === true; });
      return;
    }
    if (action === 'collect-clear-range') {
      state.collectRange = { since: '', until: '', sinceTime: '', untilTime: '' };
      await loadView({ quiet: true });
      toast('Đã xóa khoảng thời gian; lần thu thập sau lấy tin mới nhất.');
      return;
    }
    if (action === 'collect-apply-limit') {
      const limit = applyCollectLimit($('#collect-global-limit')?.value);
      await loadView({ quiet: true });
      toast(`Đã áp dụng ${number(limit)} tin tối đa cho mỗi nguồn đã chọn.`);
      return;
    }
    if (action === 'collect-remove') {
      state.collectSources = state.collectSources.filter((source) => source.username !== target.dataset.username);
      await loadView({ quiet: true });
      toast('Đã bỏ nguồn khỏi danh sách chọn.');
      return;
    }
    if (action === 'collect-selected') { await startSelectedCollection(); return; }
    if (action === 'retry') { await refresh(); return; }
    if (action === 'select-message') { toggleMessageSelection(target.dataset.id, target.checked); return; }
    if (action === 'select-all-messages') { await selectAllMessages(); return; }
    if (action === 'batch-clear') { clearMessageSelection(); return; }
    if (action === 'batch-delete') { await deleteSelectedMessages(target); return; }
    if (action === 'batch-classify') { await classifySelectedMessages(target); return; }
    if (action === 'batch-analyze-image') { openSelectedMedia('image', target); return; }
    if (action === 'batch-analyze-video') { openSelectedMedia('video', target); return; }
    if (action === 'message') { await openMessage(target.dataset.id, target, target.dataset.partType); return; }
    if (action === 'message-part-result') {
      const kind = target.dataset.partType, id = Number(target.dataset.analysisId);
      if (!['image', 'video'].includes(kind) || !Number.isSafeInteger(id) || id < 1) return;
      closeDrawer();
      await navigate(kind, { tab: 'results', analysis: id });
      return;
    }
    if (action === 'extract-message-part' || action === 'classify-message-part') {
      const id = Number(target.dataset.id), kind = target.dataset.partType;
      if (!Number.isSafeInteger(id) || id < 1 || !['image', 'video'].includes(kind)) return;
      const config = state.bootstrap?.config || {};
      let jobKind, params;
      if (action === 'extract-message-part') {
        openMessageAnalysis(id, kind, target);
        return;
      } else {
        const aid = Number(target.dataset.analysisId), partial = target.dataset.analysisStatus === 'partial';
        if (!Number.isSafeInteger(aid) || aid < 1 || !['ready', 'partial'].includes(target.dataset.analysisStatus)) return;
        if (!config.jev_configured) { toast('Cấu hình Jev trong Cài đặt trước khi phân loại.', true); return; }
        if (!window.confirm(`Phân loại riêng bằng chứng ${kind === 'image' ? 'ảnh' : 'video'} này bằng Jev?\nKhông gửi caption của dòng Text. Có thể phát sinh chi phí: tối đa 1 yêu cầu.${partial ? '\nBằng chứng thiếu một phần; tiếp tục là chấp nhận các giới hạn đã ghi.' : ''}`)) return;
        jobKind = kind === 'image' ? 'image_classify' : 'video_classify';
        params = kind === 'image' ? { image_id: aid, allow_partial: partial } : { analysis_id: aid, allow_partial: partial };
      }
      target.disabled = true;
      try { await createJob(jobKind, params); closeDrawer(); }
      finally { target.disabled = false; }
      return;
    }
    if (action === 'classify-message') {
      const id = Number(target.dataset.id);
      if (!window.confirm('Gửi tin này tới Jev để phân loại?\nCó thể phát sinh chi phí; nhãn trả về là tín hiệu cần người duyệt.')) return;
      await createJob('classify', classifyMessageParams(id));
      return;
    }
    if (action === 'source-messages') { await navigate('messages', { source: target.dataset.id }); return; }
    if (action === 'delete-source') {
      const id = Number(target.dataset.id);
      const label = target.dataset.label || `#${id}`;
      const count = target.dataset.count || '0';
      if (!window.confirm(`Xóa nguồn "${label}" cùng ${count} tin nhắn và toàn bộ phân loại Jev của các tin đó?\nKhông thể hoàn tác.`)) return;
      try {
        const result = await api('delete-source', { method: 'POST', db: false, body: { db: state.db, entity_id: id } });
        toast(`Đã xóa nguồn ${label}: ${result.deleted.messages} tin, ${result.deleted.classifications} phân loại.`);
        await loadView();
      } catch (error) { showPageError(error); }
      return;
    }
    if (action === 'delete-message') {
      const id = Number(target.dataset.id);
      if (!window.confirm(`Xóa tin nhắn #${id} và phân loại Jev của nó?\nKhông thể hoàn tác.`)) return;
      try {
        const result = await api('delete-message', { method: 'POST', db: false, body: { db: state.db, id } });
        toast(`Đã xóa tin #${result.deleted.message_id}.`);
        await loadView();
      } catch (error) { showPageError(error); }
      return;
    }
    if (action === 'source-collect') {
      openSourceCollect(target.dataset.handle, target.dataset.label || target.dataset.handle, target);
      return;
    }
    if (action === 'collect-source-close') { closeSourceCollect(); return; }
    if (action === 'source-collect-clear-range') {
      state.sourceCollectRange = { since: '', until: '', sinceTime: '', untilTime: '' };
      const content = $('#collect-source-content');
      if (content) content.innerHTML = sourceCollectForm();
      return;
    }
    if (action === 'label-filter' || action === 'page') {
      const params = Object.fromEntries(state.params);
      if (action === 'label-filter') { if (target.dataset.label) params.label = target.dataset.label; else delete params.label; params.offset = 0; }
      else params.offset = target.dataset.offset;
      await navigate('messages', params); return;
    }
    if (action === 'job-result') {
      const job = state.jobs.find((item) => item.id === target.dataset.id);
      const destination = job && jobResultTarget(job);
      if (!destination) { toast('Tác vụ này không có trang kết quả riêng.', true); return; }
      await navigate(destination.view, destination.params);
      return;
    }
    if (action === 'job-log') {
      const id = target.dataset.id;
      const opening = !state.expandedJobs.has(id);
      if (opening) { const data = await api(`jobs/${encodeURIComponent(id)}`, { db: false }); state.expandedJobs.set(id, data.job || data); }
      else state.expandedJobs.delete(id);
      if (state.view === 'jobs') {
        $('#view-root').innerHTML = jobsMarkup();
        const button = $$('[data-action="job-log"]').find((node) => node.dataset.id === id);
        button?.focus({ preventScroll: true });
        if (opening) {
          const safeId = String(id).replace(/["\\]/g, '');
          const detail = $(`[id="job-log-${safeId}"]`);
          if (detail) detail.scrollIntoView({ behavior: window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' });
        }
      }
      return;
    }
    if (action === 'cancel-job') {
      if (!window.confirm(`Yêu cầu dừng tác vụ #${target.dataset.id}? Kết quả đã ghi trước khi dừng vẫn được giữ lại.`)) return;
      target.disabled = true;
      await api(`jobs/${encodeURIComponent(target.dataset.id)}/cancel`, { method: 'POST', db: false, body: {} });
      toast('Máy chủ đã tiếp nhận yêu cầu dừng. Đang kiểm tra trạng thái tiến trình.');
      await loadView({ quiet: true }); schedulePoll(); return;
    }
    if (action === 'clear-key') {
      if (!window.confirm('Xóa khóa Jev của phiên dashboard hiện tại? Cấu hình môi trường máy chủ, nếu có, do máy chủ quyết định.')) return;
      await api('settings', { method: 'POST', db: false, body: { clear_jev: true } });
      await bootstrap(); await loadView(); toast('Máy chủ đã xử lý yêu cầu xóa khóa phiên.'); return;
    }
    if (action === 'clear-vision') {
      if (!window.confirm('Xóa cấu hình thị giác của phiên dashboard hiện tại? Biến môi trường máy chủ, nếu có, vẫn do máy chủ quyết định.')) return;
      await api('settings', { method: 'POST', db: false, body: { clear_vision: true } });
      await bootstrap(); await loadView(); toast('Máy chủ đã xóa cấu hình thị giác của phiên.'); return;
    }
    if (action === 'backup' && confirmJob('db_backup', {})) { await createJob('db_backup', {}); }
  } catch (error) { target.disabled = false; toast(error.message, true); }
}
function bindShell() {
  if ($('#global-query')) $('#global-query').maxLength = 256;
  document.addEventListener('click', (event) => {
    // Ctrl/Cmd+click anywhere on a message row toggles it instead of opening the part.
    if (!(event.ctrlKey || event.metaKey) || state.view !== 'messages') return;
    const row = event.target.closest('tr[data-message-id]');
    if (!row || event.target.closest('input, select, textarea, a')) return;
    event.preventDefault();
    event.stopPropagation();
    toggleMessageSelection(row.dataset.messageId);
  }, true);
  document.addEventListener('click', handleAction);
  document.addEventListener('keydown', handleWorkspaceTabKeydown);
  document.addEventListener('submit', submitForm);
  document.addEventListener('input', (event) => {
    if (event.target.closest('form[data-form="collect"],form[data-form="watch"]')) syncFormOptions();
    const source = event.target.dataset?.collectSource;
    if (source) setCollectSourceLimit(source, event.target.value);
  });
  document.addEventListener('change', (event) => {
    const target = event.target;
    if (target.closest('form[data-form="collect"],form[data-form="watch"]')) syncFormOptions();
    if (target.closest('form[data-form="image_analyze"],form[data-form="video_analyze"]')) syncFormOptions();
    if (target.closest('form[data-form="vision"]')) syncVisionForm(target.closest('form[data-form="vision"]'));
    if (target.dataset?.collectRange) {
      const key = target.dataset.collectRange;
      if (target.closest?.('form[data-form="collect-source"]')) state.sourceCollectRange[key] = target.value;
      else state.collectRange[key] = target.value;
    }
    if (target.id === 'image-source-filter') changeMediaLibrarySource('image', target.value);
    if (target.id === 'video-source-filter') changeMediaLibrarySource('video', target.value);
    if (target.id === 'image-file-select') { state.selectedImage = target.value; const path = $('#image-analysis-path'); if (path) path.value = target.value; loadView({ quiet: true }); }
    if (target.id === 'saved-image-analysis') navigate('image', { analysis: target.value, tab: 'results' });
    if (target.id === 'video-file-select') { state.selectedVideo = target.value; const path = $('#video-analysis-path'); if (path) path.value = target.value; loadView({ quiet: true }); }
    if (target.id === 'saved-video-analysis') navigate('video', { analysis: target.value, tab: 'results' });
  });
  $('#brand-home')?.addEventListener('click', (event) => { event.preventDefault(); navigate('overview'); });
  $('#refresh-button')?.addEventListener('click', refresh);
  $('#database-select')?.addEventListener('change', async (event) => {
    state.db = event.target.value;
    closeDrawer();
    await loadView();
  });
  $('#global-search')?.addEventListener('submit', (event) => {
    event.preventDefault();
    const query = $('#global-query')?.value.trim() || '';
    navigate('messages', query ? { query } : {});
  });
  $('#mobile-menu')?.addEventListener('click', () => {
    const open = document.body.classList.toggle('nav-open');
    $('#mobile-menu').setAttribute('aria-expanded', String(open));
  });
  $('#watch-create-close')?.addEventListener('click', closeWatchCreate);
  $('#watch-create')?.addEventListener('click', (event) => { if (event.target === $('#watch-create')) closeWatchCreate(); });
  $('#watch-create')?.addEventListener('close', () => {
    state.watchCreate = null;
    state.watchTrigger?.focus?.({ preventScroll: true }); state.watchTrigger = null;
  });
  $('#collect-source-close')?.addEventListener('click', closeSourceCollect);
  $('#collect-source')?.addEventListener('click', (event) => { if (event.target === $('#collect-source')) closeSourceCollect(); });
  $('#collect-source')?.addEventListener('close', () => {
    const trigger = state.sourceCollectTrigger;
    state.sourceCollect = null;
    state.sourceCollectTrigger = null;
    trigger?.focus?.();
  });
  $('#analyze-batch-close')?.addEventListener('click', closeAnalyzeBatch);
  $('#analyze-batch')?.addEventListener('click', (event) => { if (event.target === $('#analyze-batch')) closeAnalyzeBatch(); });
  $('#analyze-batch')?.addEventListener('change', syncAnalyzeBatch);
  $('#analyze-batch')?.addEventListener('close', () => {
    state.messageAnalysis = null;
    state.analysisTrigger?.focus({ preventScroll: true });
    state.analysisTrigger = null;
  });
  $('#drawer-close')?.addEventListener('click', closeDrawer);
  $('#drawer')?.addEventListener('click', (event) => { if (event.target === $('#drawer')) { const bounds = $('#drawer').getBoundingClientRect(); if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) closeDrawer(); } });
  $('#drawer')?.addEventListener('close', () => { ++state.drawerRevision; state.drawerTrigger?.focus({ preventScroll: true }); });
  window.addEventListener('hashchange', handleRouteChange);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) { stopPoll(); stopWatchPoll(); }
    else { if (state.jobs.some(activeJob)) pollJobs(); if (watchViewVisible()) pollWatches(); }
  });
  window.addEventListener('pagehide', () => { stopPoll(); stopWatchPoll(); state.controller?.abort(); });
}
async function start() {
  bindShell();
  window.dashboard = Object.freeze({ navigate, refresh });
  await loadView();
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, { once: true });
else start();
