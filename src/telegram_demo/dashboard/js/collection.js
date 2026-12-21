import { fxOpenDialog, fxCloseDialog } from './fx.js';
import { $, DEFAULT_COLLECT_LIMIT, MAX_COLLECT_LIMIT, SOURCE_KINDS, badge, button, check, empty, esc, field, icon, iconAction, info, keyWarning, list, number, panel, state, textInput, toast } from './common.js';
import { api } from './api.js';
import { postJob, schedulePoll } from './jobs.js';
import { loadView, navigate } from '../app.js';
import { watchPanel } from './watches.js';
import { collectionTabPanel, collectionTabs } from './workspace.js';

function sourceCollectHandle(item) {
  const username = typeof item.username === 'string' ? item.username.trim() : '';
  if (username) return `@${username.replace(/^@/, '')}`;
  const id = Number(item.telegram_id);
  if (!Number.isFinite(id) || id <= 0) return '';
  if (item.kind === 'channel' || item.kind === 'group') return `-${1000000000000 + id}`;
  return String(id);
}
const TELEGAGO_CX = '006368593537057042503:efxu7xprihg';
export function telegagoUrl(keyword) {
  return `https://cse.google.com/cse?cx=${encodeURIComponent(TELEGAGO_CX)}#gsc.tab=0&gsc.sort=date&gsc.q=${encodeURIComponent(String(keyword).trim())}`;
}
// Lyzem: công cụ tìm kênh, nhóm, bài đăng Telegram và bài telegra.ph của bên thứ ba.
export function lyzemUrl(keyword) {
  return `https://lyzem.com/search?q=${encodeURIComponent(String(keyword).trim())}`;
}
// Công cụ tìm ngoài: chỉ mở tab mới với từ khóa đang nhập, không nhập kết quả.
export const EXTERNAL_SEARCH = {
  'collect-telegago': { name: 'Telegago', url: telegagoUrl },
  'collect-lyzem': { name: 'Lyzem', url: lyzemUrl },
};
export function sourceCollectLimit(raw) {
  const value = Number(String(raw ?? '').trim());
  if (!Number.isInteger(value) || value < 1 || value > 1000) return 0;
  return value;
}
export function sourceCollectParams(handle, limit = 20) {
  const value = sourceCollectLimit(limit) || 20;
  return { channels: handle, limit: value, jev: true, jev_limit: value };
}
export function sourceCollectForm() {
  const source = state.sourceCollect || {};
  const range = state.sourceCollectRange;
  return `<form data-form="collect-source" id="collect-source-form"><h2 id="collect-source-title">Thu thập thêm</h2><fieldset class="analyze-group"><legend>${esc(source.label || '')}</legend><p class="muted">${esc(source.handle || '')}</p><div class="form-grid">${field('source-collect-limit', 'Số tin tối đa', textInput('source-collect-limit', 'limit', DEFAULT_COLLECT_LIMIT, 'type="number" min="1" max="1000" step="1" inputmode="numeric" required'))}${check('source-collect-linked', 'linked_groups', 'Thu cả group thảo luận của kênh (nếu có)', true)}</div><div class="toolbar collect-range">${collectRangeField('source-collect-since', 'Từ ngày', 'since', 'sinceTime', '', range)}${collectRangeField('source-collect-until', 'Đến ngày', 'until', 'untilTime', '', range)}${button('Xóa khoảng thời gian', 'source-collect-clear-range', 'type="button"')}</div><p class="muted">Bỏ trống khoảng thời gian để lấy tin mới nhất. Giờ trống là từ 00:00, đến hết ngày; có giờ thì tính hết phút đã chọn.</p><p class="muted">Tác vụ dùng Telegram API, bật Jev (tối đa bằng số tin) và có thể phát sinh chi phí.</p></fieldset><div class="form-actions"><button class="btn btn--primary" type="submit">Bắt đầu thu thập</button><button class="btn btn--secondary" type="button" data-action="collect-source-close">Hủy</button></div><p class="field-error" data-form-error role="alert" hidden></p></form>`;
}
export function openSourceCollect(handle, label, trigger) {
  const dialog = $('#collect-source'), content = $('#collect-source-content');
  if (!dialog || !content) { toast('Không mở được cửa sổ cấu hình thu thập.', true); return; }
  state.sourceCollect = { handle, label, db: state.db };
  state.sourceCollectTrigger = trigger;
  state.sourceCollectRange = { since: '', until: '', sinceTime: '', untilTime: '' };
  content.innerHTML = sourceCollectForm();
  fxOpenDialog(dialog);
  $('#source-collect-limit')?.focus();
}
export function closeSourceCollect() {
  const dialog = $('#collect-source');
  fxCloseDialog(dialog);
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
function reachDecimal(value, percent = false) {
  if (value == null) return '—';
  return esc(new Intl.NumberFormat('vi-VN', { minimumFractionDigits: 1, maximumFractionDigits: 1, ...(percent ? { style: 'percent' } : {}) }).format(value));
}
function subscriberSparkline(history) {
  const values = list(history).map(point => point.subscribers).filter(value => typeof value === 'number' && Number.isFinite(value));
  if (values.length < 2) return '';
  const low = Math.min(...values), high = Math.max(...values);
  const points = values.map((value, index) => `${(1 + index * 78 / (values.length - 1)).toFixed(2)},${(high === low ? 10 : 19 - (value - low) * 18 / (high - low)).toFixed(2)}`).join(' ');
  return `<svg class="reach-sparkline" width="80" height="20" viewBox="0 0 80 20" aria-hidden="true"><polyline points="${esc(points)}" fill="none" stroke="currentColor" stroke-width="1.5"/></svg>`;
}
function reachGuide(thresholds = {}) {
  const ghost = thresholds.ghost_audience || {}, over = thresholds.over_reach || {}, flat = thresholds.flat_views || {};
  const sharing = thresholds.no_forwards || {}, jump = thresholds.subscriber_jump || {};
  const lines = [
    `Người theo dõi ảo?: ít nhất ${number(ghost.min_subscribers)} người theo dõi nhưng tỉ lệ xem dưới ${reachDecimal(ghost.max_reach_ratio, true)}.`,
    `Lượt xem vượt số người theo dõi: tỉ lệ xem trên ${reachDecimal(over.min_reach_ratio, true)}; có thể do chia sẻ rộng.`,
    `Lượt xem đều bất thường: ít nhất ${number(flat.min_posts)} bài, trung vị ít nhất ${number(flat.min_median_views)} lượt xem và (p90 − p10) / trung vị dưới ${reachDecimal(flat.max_spread_ratio, true)}.`,
    `Không ai chia sẻ: ít nhất ${number(sharing.min_posts)} bài, trung vị ít nhất ${number(sharing.min_median_views)} lượt xem nhưng tổng lượt chuyển tiếp bằng ${number(sharing.max_forwards)}.`,
    `Người theo dõi tăng đột biến: tăng ít nhất ${reachDecimal(jump.min_growth_ratio, true)} và ${number(jump.min_growth)} người trong tối đa ${number(jump.max_days)} ngày.`,
    'Chưa có số người theo dõi: thu thập lại nguồn để lưu số người theo dõi.',
    `Bỏ qua bài trẻ hơn ${number(thresholds.min_age_hours)} giờ vì lượt xem vẫn đang tăng.`,
  ];
  return `<details class="ocr-diagnostics"><summary>Cách đọc</summary><ul class="muted">${lines.map(line => `<li>${esc(line)}</li>`).join('')}</ul></details>`;
}
function reachPanel(data, error) {
  const title = 'Kiểm tra lượt xem';
  const subtitle = 'So lượt xem với số người theo dõi để tìm dấu hiệu mua lượt xem hoặc người theo dõi ảo. Chỉ là đầu mối, chưa phải bằng chứng.';
  if (error) return panel(title, subtitle, `<p class="muted"><small>Không tải được kiểm tra lượt xem: ${esc(error.message)}</small></p>`);
  const items = list(data.items), coverage = data.coverage || {}, thresholds = data.thresholds || {};
  const rows = items.map(item => {
    const source = item.source || {}, flags = list(item.flags);
    const badges = flags.map(flag => `<span class="badge ${flag.severity === 'warning' ? 'warning' : 'neutral'}" title="${esc(flag.detail)}">${esc(flag.label)}</span>`).join(' ');
    const insufficient = item.insufficient ? `<span class="badge neutral" title="${esc(`Cần ít nhất ${thresholds.min_posts ?? '—'} bài đủ tuổi`)}">Ít bài</span>` : '';
    const details = flags.length ? `<ul class="source-meta">${flags.map(flag => `<li>${esc(flag.detail)}</li>`).join('')}</ul>` : '';
    return `<tr${item.score >= 2 ? ' class="row-highlight"' : ''}><td><span class="source-name">${esc(source.label)}</span><div class="source-meta">${esc(source.username ? `@${String(source.username).replace(/^@/, '')}` : '')}</div></td><td>${item.subscribers == null ? '<span class="muted">chưa có</span>' : esc(number(item.subscribers))}${subscriberSparkline(item.subscriber_history)}</td><td>${item.median_views == null ? '—' : esc(number(item.median_views))}<div class="source-meta">p10–p90: ${item.p10_views == null ? '—' : esc(number(item.p10_views))}–${item.p90_views == null ? '—' : esc(number(item.p90_views))}</div></td><td>${reachDecimal(item.reach_ratio, true)}</td><td>${reachDecimal(item.forwards_per_1k)}</td><td>${esc(number(item.posts))}</td><td>${badges} ${insufficient}${details}</td><td>${button('Mở tin của nguồn', 'source-messages', `data-id="${esc(source.id)}"`)}</td></tr>`;
  }).join('');
  const coverageLine = `${number(coverage.channels)} kênh có lượt xem · ${number(coverage.with_subscribers)} kênh có số người theo dõi.${coverage.with_subscribers < coverage.channels ? ' Thu thập lại nguồn để lưu số người theo dõi.' : ''}`;
  const content = items.length ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Kênh</th><th>Người theo dõi</th><th>Trung vị lượt xem</th><th>Tỉ lệ xem</th><th>Chia sẻ /1000 lượt xem</th><th>Bài</th><th>Dấu hiệu</th><th>Hành động</th></tr></thead><tbody>${rows}</tbody></table></div>` : empty('Chưa có kênh nào có lượt xem', 'Lượt xem chỉ có với kênh (không phải nhóm) thu thập qua Telegram API hoặc bản web.');
  return panel(title, subtitle, `<p class="muted">${esc(coverageLine)}</p>${content}${reachGuide(thresholds)}`);
}
export async function renderSources(signal) {
  const [data, reach] = await Promise.all([
    api('sources', { signal }),
    api('reach', { signal }).then(data => ({ data }), error => ({ error })),
  ]);
  const items = list(data.items);
  return `<div class="section-stack">${panel('Danh sách nguồn', `${number(data.total ?? items.length)} nguồn đã lưu · bộ đếm từ SQLite`, items.length ? `<div class="table-wrap"><table class="data-table sources-table"><thead><tr><th>Nguồn</th><th>Loại</th><th>Tin nhắn</th><th>Heuristic gắn cờ</th><th>Hành động</th></tr></thead><tbody>${sourcesRows(items)}</tbody></table></div>` : empty('Chưa có nguồn dữ liệu', 'Thu thập tin nhắn từ một kênh công khai.', button('Thu thập dữ liệu', 'collect')))}${reachPanel(reach.data, reach.error)}</div>`;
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
export function collectLimit(value, fallback = DEFAULT_COLLECT_LIMIT) {
  const parsed = Math.floor(Number(value));
  if (!Number.isFinite(parsed)) return fallback;
  return Math.min(MAX_COLLECT_LIMIT, Math.max(1, parsed));
}
export function addCollectSources(items, fallbackLimit = DEFAULT_COLLECT_LIMIT) {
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
export function setCollectSourceLimit(username, value) {
  const source = state.collectSources.find((item) => item.username === username);
  if (source) source.limit = collectLimit(value, source.limit);
}
export function applyCollectLimit(value) {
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
export function collectRangeLabel(range = state.collectRange) {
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
function searchResultsTable() {
  const items = list(state.searchResults);
  if (!items.length) return empty('Không có nguồn mới phù hợp', 'Nguồn đã thu thập bị loại khỏi danh sách; thử từ khoá khác rồi tìm lại.');
  const rows = items.map((item, index) => {
    const keywords = Array.isArray(item.keywords) ? item.keywords.map((word) => String(word)).join(', ') : String(item.keywords || '');
    const wanted = String(state.params.get('highlight') || '').toLowerCase();
    const hit = wanted && keywords.toLowerCase().includes(wanted);
    return `<tr${hit ? ' class="row-highlight"' : ''}><td><input class="check-input" type="checkbox" name="source-pick" data-index="${index}" value="${esc(item.username || '')}" aria-label="Chọn ${esc(sourceHandle(item))}"></td><td><span class="source-name">${esc(sourceHandle(item))}</span></td><td>${esc(item.title || 'Không có tiêu đề')}</td><td>${esc(sourceKindLabel(item.kind))}${item.subscribers != null ? ` · ${number(item.subscribers)} người theo dõi` : ''}</td><td class="text-cell">${esc(keywords || '—')}</td></tr>`;
  }).join('');
  return `<div class="table-wrap"><table class="data-table"><thead><tr><th scope="col">${check('collect-select-all', 'select_all', 'Chọn tất cả', false, 'data-action="collect-select-all"')}</th><th scope="col">Nguồn</th><th scope="col">Tiêu đề</th><th scope="col">Loại</th><th scope="col">Từ khóa</th></tr></thead><tbody>${rows}</tbody></table></div>`;
}
function collectSearchPanel(config) {
  const note = config.api_configured ? '' : info('Chưa cấu hình api_id/api_hash. Mở Cài đặt để nhập trước khi tìm nguồn bằng Telegram API.');
  const running = state.searchJobId ? info('Đang chạy tìm nguồn. Kết quả sẽ hiện khi tác vụ hoàn tất.') : '';
  const finding = state.linkedJobId ? info('Đang dò group thảo luận của các kênh đã chọn. Danh sách sẽ cập nhật khi xong.') : '';
  const similar = state.similarJobId ? info('Đang hỏi Telegram các kênh tương tự…') : '';
  return panel('Tìm nguồn theo từ khóa', 'Tìm công khai bằng Telegram API; chỉ hiện nguồn mới (chưa có tin trong DB) từ lượt tìm gần nhất.', `<form data-form="collect-search" id="collect-search-form"><div class="field collect-search-field"><label for="collect-search-keyword">Từ khóa</label>${textInput('collect-search-keyword', 'keyword', '', 'required maxlength="200" placeholder="vd: rao ban"')}</div><div class="collect-search-actions"><button class="btn btn--secondary" type="submit">Tìm nguồn</button>${button('Thêm nguồn đã chọn', 'collect-add')}${button('Tìm group của kênh đã chọn', 'collect-find-groups')}${button('Tìm kênh tương tự', 'collect-find-similar')}<span class="collect-external">${button('Tìm thêm trên Telegago', 'collect-telegago', 'title="Mở Telegago (Google) ở tab mới với từ khóa đang nhập"')}${button('Tìm thêm trên Lyzem', 'collect-lyzem', 'title="Mở Lyzem (công cụ tìm Telegram) ở tab mới với từ khóa đang nhập"')}</span></div><p class="field-error" data-form-error role="alert" hidden></p><p class="inline-status" data-form-status role="status"></p></form>${note}${running}${finding}${similar}${searchResultsTable()}`);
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
export async function startSelectedCollection() {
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
export async function renderCollection(signal) {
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
async function fetchSourceResults({ excludeCollected = true, onlyLinked = false, onlySimilar = false } = {}) {
  const data = await api(`search-results?limit=100&exclude_collected=${excludeCollected ? 1 : 0}`);
  const items = list(data.items);
  state.searchResults = onlySimilar
    ? items.filter((item) => list(item.keywords).some((word) => String(word).startsWith('tương tự ')))
    : onlyLinked
    ? items.filter((item) => list(item.keywords).some((word) => String(word).startsWith('group của ')))
    : items;
  return state.searchResults.length;
}
export async function loadLinkedGroupResults() {
  const count = await fetchSourceResults({ excludeCollected: false, onlyLinked: true });
  if (state.view === 'collection') await loadView({ quiet: true });
  toast(count
    ? `Đã dò được ${number(count)} group thảo luận; tick group cần thu thập.`
    : 'Không dò được group công khai nào từ các kênh đã chọn.');
}
export async function loadSimilarResults() {
  const count = await fetchSourceResults({ excludeCollected: true, onlySimilar: true });
  if (state.view === 'collection') await loadView({ quiet: true });
  toast(count
    ? `Telegram gợi ý ${number(count)} kênh mới; tick kênh cần thu thập.`
    : 'Telegram không gợi ý kênh mới nào (hoặc đều đã thu thập).');
}
export async function loadSourceResults() {
  const count = await fetchSourceResults();
  if (state.view === 'collection') await loadView({ quiet: true });
  toast(count
    ? `Đã nhận ${number(count)} nguồn mới từ tìm kiếm.`
    : 'Không có nguồn mới: kết quả đã thu thập hoặc từ khoá không khớp.');
}
