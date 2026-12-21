import { fxOpenDialog, fxCloseDialog } from './fx.js';
import { VISION_ERRORS, visionErrorText, $, $$, LABELS, LABEL_GROUPS, labelOptions, LEVEL_LABELS, badge, button, date, demoBadge, empty, esc, externalUrl, field, icon, info, labelBadge, levelLabel, list, number, panel, pretty, selectOptions, state, reviewChip, telegramBadges, messageVersions, statusBadge, textInput, toast } from './common.js';
import { activeJob, createJob } from './jobs.js';
import { api } from './api.js';
import { loadView, showPageError } from '../app.js';
import { openMessageAnalysis } from './media.js';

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
  if (['error', 'partial'].includes(part.status) && Object.hasOwn(VISION_ERRORS, part.error_code)) return visionErrorText(part.error_code, part.diagnostics);
  if (part.status === 'error') return `Không hoàn tất ${noun}${part.error_code ? ` (${part.error_code})` : ''}. Có thể chạy lại.`;
  if (part.status === 'pending') return part.kind === 'image' ? 'Chưa đọc chữ trong ảnh.' : 'Chưa có nội dung từ mô hình thị giác.';
  if (part.status === 'empty') return part.kind === 'image' ? 'OCR hoàn tất, không nhận được chữ. Không đồng nghĩa ảnh an toàn.' : 'Mô hình chưa trả về mô tả cảnh. Không thay bằng caption hoặc OCR.';
  if (part.status === 'partial') return `Trích xuất thiếu một phần${part.error_code ? ` (${part.error_code})` : ''}.${part.analysis_status === 'error' ? ' Bản phân tích mới nhất bị lỗi; nội dung còn lại không phải kết quả hoàn chỉnh.' : ' Xem giới hạn trong bản phân tích.'}`;
  return '';
}
export function messagePartActive(message, part) {
  return state.jobs.some((job) => activeJob(job) && ['message_extract', 'image_reanalyze', 'image_reanalyze_failed'].includes(job.kind)
    && job.params?.db === state.db && (Number(job.params?.message_id) === Number(message.id) || job.params?.message_ids?.includes(Number(message.id))) && (job.params?.part_type === part.kind || job.kind === 'image_reanalyze_failed' && part.kind === 'image'));
}
function messagePartActions(message, part) {
  const id = esc(message.id), kind = esc(part.kind), aid = Number(part.analysis_id);
  let processing = '';
  if (part.kind === 'text') {
    if (String(part.content || '').trim() && needsClassification(part)) processing = `<button type="button" class="icon-button" data-action="classify-message" data-id="${id}" title="Phân loại phần text" aria-label="Phân loại phần text của tin ${id}">${icon('scan', 18)}</button>`;
  } else {
    const busy = messagePartActive(message, part);
    const title = busy ? 'Đang xử lý' : part.kind === 'image' ? (part.analysis_status === 'error' || part.status === 'error' ? 'Phân tích lại' : 'Đọc OCR ảnh') : 'Trích xuất video';
    processing = `<button type="button" class="btn btn--secondary part-extract" data-action="extract-message-part" data-id="${id}" data-part-type="${kind}"${part.kind === 'image' && part.analysis_status === 'error' && aid > 0 ? ` data-retry-id="${aid}"` : ''}${busy ? ' disabled' : ''}>${esc(title)}</button>`;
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
        <td data-label="Nội dung" class="text-cell">${detail}${index === 0 ? telegramBadges(message) + reviewChip(message.review) : ''}${notice ? `<div class="part-notice${part.status === 'error' ? ' part-notice--error' : ''}" role="status">${esc(notice)}</div>` : ''}${part.provider ? `<span class="part-provider">${esc(part.provider)}</span>` : ''}</td>
        <td data-label="Jev">${labelBadge(part.label, part.classification_stale ? 'stale' : part.classification_status)}${part.classification_model ? `<div class="source-meta">${esc(part.classification_model)}</div>` : ''}</td>
        <td data-label="Heuristic">${heuristic}</td>
        <td data-label="Thời gian" class="source-meta">${esc(date(message.posted_at || message.collected_at))}</td>
      </tr>`;
    });
  }).join('');
}
export function messageTable(items) {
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
export function toggleMessageSelection(id, on) {
  const value = Number(id);
  if (!Number.isSafeInteger(value) || value < 1) return;
  if (on === undefined) on = !state.messageSelection.has(value);
  if (on) state.messageSelection.add(value); else state.messageSelection.delete(value);
  updateMessageSelection();
}
function selectedMessageIds() {
  return [...state.messageSelection].sort((a, b) => a - b);
}
export async function selectAllMessages() {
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
export function clearMessageSelection() {
  state.messageSelection.clear();
  updateMessageSelection();
}
export async function deleteSelectedMessages(trigger) {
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
export async function classifySelectedMessages(trigger) {
  const ids = selectedMessageIds();
  if (!ids.length) return;
  if (!window.confirm(`Gửi ${number(ids.length)} tin tới Jev để phân loại?\nCó thể phát sinh chi phí: tối đa ${number(ids.length)} yêu cầu.`)) return;
  if (trigger) trigger.disabled = true;
  try {
    await createJob('classify', { message_ids: ids, limit: ids.length });
    state.messageSelection.clear();
  } finally { if (trigger) trigger.disabled = false; }
}
export function openSelectedMedia(kind, trigger) {
  const ids = selectedMessageIds();
  if (!ids.length) return;
  if (ids.length > 20 && !window.confirm(`Gửi ${ids.length} tác vụ phân tích ${kind === 'video' ? 'video' : 'ảnh'}?\nMỗi tin một tác vụ, có thể gọi mô hình và phát sinh chi phí.`)) return;
  openMessageAnalysis(ids, kind, trigger);
}
export function messageSourceLabel(source) {
  const title = String(source?.title || '').trim();
  const username = String(source?.username || '').trim().replace(/^@/, '');
  const handle = /^[A-Za-z0-9_]{1,32}$/.test(username);
  if (title) return handle && title.toLowerCase() !== username.toLowerCase() ? `${title} · @${username}` : title;
  return username ? (handle ? `@${username}` : username) : `Nguồn #${source?.id}`;
}
export function messageSourceSelect(data, id = 'messages-source') {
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
  return `<select id="${esc(id)}" name="source">${selectOptions([['', 'Mọi nguồn'], ...options], selected)}</select>`;
}
export async function renderMessages(signal) {
  const params = new URLSearchParams(state.params);
  params.set('limit', '20');
  if (!params.has('offset')) params.set('offset', '0');
  state.highlightIds = new Set(String(params.get('ids') || '').split(',').filter(Boolean).map(Number).filter((id) => Number.isFinite(id) && id > 0));
  state.highlightAll = params.get('highlight') === 'source';
  const data = await api(`messages?${params}`, { signal });
  const total = Number(data.total) || 0, offset = Number(data.offset ?? params.get('offset')) || 0;
  const currentLabel = state.params.get('label') || '';
  // Tabs filter by label group; a single label chosen in the select still lights up its group.
  const activeGroup = LABEL_GROUPS.find(([, , labels]) => labels.includes(currentLabel))?.[0];
  const tabs = [['', 'Tất cả'], ...LABEL_GROUPS.map(([key, name]) => [`group:${key}`, name])].map(([value, label]) => {
    const active = currentLabel === value || (activeGroup && value === `group:${activeGroup}`);
    return `<button type="button" class="filter-tab${active ? ' active' : ''}" data-action="label-filter" data-label="${esc(value)}" aria-pressed="${Boolean(active)}">${esc(label)}</button>`;
  }).join('');
  return `<div class="section-stack">${panel('Kho tin nhắn', `${number(total)} tin nhắn phù hợp`, `<form id="messages-filter" class="toolbar" data-form="messages-filter">${field('messages-query', 'Tìm nội dung', textInput('messages-query', 'query', state.params.get('query') || '', 'type="search" maxlength="256" placeholder="Nội dung hoặc từ khóa"'))}${field('messages-source', 'Tên nguồn', messageSourceSelect(data))}${field('messages-author', 'Người gửi', textInput('messages-author', 'author', state.params.get('author') || '', 'maxlength="256" placeholder="tên hiển thị, khớp chuỗi con"'))}${field('messages-label', 'Nhãn Jev text', `<select id="messages-label" name="label">${labelOptions(currentLabel, [['unclassified', 'Chưa phân loại'], ['error', 'Lỗi phân loại']])}</select>`)}${field('messages-level', 'Mức heuristic', `<select id="messages-level" name="level">${selectOptions([['', 'Mọi mức'], ...Object.entries(LEVEL_LABELS)], state.params.get('level') || '')}</select>`)}${field('messages-kind', 'Loại tin', `<select id="messages-kind" name="kind">${selectOptions([['', 'Mọi loại'], ['text', 'Văn bản'], ['image', 'Ảnh'], ['video', 'Video']], state.params.get('kind') || '')}</select>`)}${field('messages-telegram-status', 'Trạng thái trên Telegram', `<select id="messages-telegram-status" name="telegram_status">${selectOptions([['', 'Tất cả'], ['edited', 'Đã sửa'], ['deleted', 'Đã bị xoá']], state.params.get('telegram_status') || '')}</select>`)}<span class="toolbar-actions"><button type="submit" class="btn btn--secondary">${icon('search', 18)} Lọc tin nhắn</button><button type="button" class="btn btn--secondary" data-action="select-all-messages">Chọn toàn bộ tin nhắn</button></span></form><div class="filter-tabs" aria-label="Bộ lọc nhãn Jev">${tabs}</div><div id="message-selection" class="message-selection"></div>${messageTable(data.items)}<div class="pagination"><span class="muted">${total ? `${number(offset + 1)}–${number(Math.min(offset + list(data.items).length, total))}` : '0'} / ${number(total)} tin nhắn</span><div class="quick-actions">${button('Trang trước', 'page', `data-offset="${Math.max(0, offset - 20)}"${offset === 0 ? ' disabled' : ''}`)}${button('Trang sau', 'page', `data-offset="${offset + 20}"${offset + 20 >= total ? ' disabled' : ''}`)}</div></div>`)}${info('Heuristic là điểm theo quy tắc. Nhãn Jev là tín hiệu cần người duyệt, không phải kết luận pháp lý. Cả hai đều không xác nhận một cá nhân vi phạm pháp luật.')}</div>`;
}
function needsClassification(message) {
  return message.classification_status !== 'success' || Boolean(message.classification_stale);
}
export function classifyMessageParams(id) {
  return { message_ids: [Number(id)], limit: 1 };
}
export function closeDrawer() {
  state.reviewPanel = null;
  ++state.drawerRevision;
  const drawer = $('#drawer');
  fxCloseDialog(drawer);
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
export function heuristicPanel(analyses) {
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
export async function openMessage(id, trigger, selectedKind = '') {
  state.reviewPanel = null;
  const revision = ++state.drawerRevision;
  const db = state.db;
  state.drawerTrigger = trigger;
  const drawer = $('#drawer'), content = $('#drawer-content');
  if (!drawer || !content) return;
  drawer.removeAttribute('aria-labelledby');
  drawer.setAttribute('aria-label', 'Chi tiết tin nhắn');
  content.innerHTML = '<div class="empty-state" role="status">Đang tải chi tiết tin nhắn…</div>';
  fxOpenDialog(drawer);
  try {
    const data = await api(`messages/${encodeURIComponent(id)}`);
    if (revision !== state.drawerRevision || db !== state.db || !drawer.open) return;
    const message = data.message || {};
    const url = externalUrl(message.url);
    content.innerHTML = `<div class="section-stack"><div><p class="section-heading">Tin nhắn #${esc(message.id || id)}</p><h2 id="message-detail-title">${esc(message.channel || message.username || 'Chi tiết nội dung')}</h2><div class="quick-actions">${demoBadge(message.namespace)}<span class="message-origin">${messageParts(message).length} phần xử lý riêng</span></div></div>${telegramBadges(message, true)}${messageVersions(data)}${reviewChip(message.review)}${button('Thêm vào hồ sơ', 'case-pick', `data-id="${esc(message.id || id)}"`)}${button('Duyệt tin này', 'review-open', `data-id="${esc(message.id || id)}"`)}${button('Tìm nơi khác có tin này', 'content-search-open', `data-id="${esc(message.id || id)}"`)}${messagePartsDetail(message, selectedKind)}<dl class="meta-list"><dt>Username</dt><dd>${esc(message.username || '—')}</dd><dt>Đăng lúc</dt><dd>${esc(date(message.posted_at))}</dd><dt>Thu thập lúc</dt><dd>${esc(date(message.collected_at))}</dd><dt>Telegram message ID</dt><dd>${esc(message.message_id ?? '—')}</dd><dt>Heuristic (không phải Jev)</dt><dd>${number(message.score)} · ${esc(levelLabel(message.level))} · ${esc(message.heuristic_category || '')}</dd><dt>Mô hình Jev</dt><dd>${esc(message.classification_model || 'Chưa có')}</dd></dl>${url ? `<a class="btn btn--secondary" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${icon('external', 16)} Mở tin nhắn gốc</a>` : ''}${panel('Lịch sử phân loại Jev', 'Bản ghi từ cơ sở dữ liệu; nhãn là tín hiệu cần người duyệt, không phải kết luận pháp lý.', list(data.classifications).length ? list(data.classifications).map((classification) => `<div class="detail-block">${statusBadge(classification.status)} ${labelBadge(classification.label, classification.status)}<pre class="detail-text">${esc(pretty(classification))}</pre></div>`).join('') : '<p class="muted">Chưa có lịch sử phân loại.</p>')}${heuristicPanel(data.analyses)}${data.entity ? panel('Nguồn đã lưu', '', `<pre class="detail-text">${esc(pretty(data.entity))}</pre>`) : ''}</div>`;
    drawer.setAttribute('aria-labelledby', 'message-detail-title');
  } catch (error) { if (revision === state.drawerRevision) content.innerHTML = `<div role="alert">${info(error.message)}</div>`; }
}
