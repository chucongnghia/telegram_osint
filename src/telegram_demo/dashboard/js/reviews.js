import { fxAnimate, fxBadge, fxDone, fxEase, fxOpenDialog, fxReviewPositions, fxReviewFlip } from './fx.js';
import { accountsEnabled, canReview } from './common.js';
import { $, $$, LABELS, REVIEW_STATUSES, badge, button, date, empty, esc, field, formError, info, labelBadge, levelLabel, list, number, panel, reviewChip, telegramBadges, messageVersions, selectOptions, state, textInput, toast } from './common.js';
import { api } from './api.js';
import { loadView, navigate } from '../app.js';
import { closeDrawer, heuristicPanel, messageSourceSelect } from './messages.js';

const REVIEWER_KEY = 'telegram-dashboard-reviewer-v1';
const REVIEW_CHOICES = Object.entries(REVIEW_STATUSES).filter(([key]) => !['pending', 'all'].includes(key));
const UPGRADE_REVIEW = 'Database cần nâng cấp lên v8 để lưu lượt duyệt — chạy python3 main.py db init';
export function reviewerName() {
  if (accountsEnabled()) return state.me?.username || '';
  if (state.reviewer !== undefined) return state.reviewer;
  try { state.reviewer = localStorage.getItem(REVIEWER_KEY) || ''; } catch { state.reviewer = ''; }
  return state.reviewer;
}
export function rememberReviewer(value) {
  state.reviewer = String(value).slice(0, 64);
  try { localStorage.setItem(REVIEWER_KEY, state.reviewer); } catch { /* Storage can be disabled. */ }
}
export function updateReviewBadge(data) {
  const badgeNode = $('#review-pending-count');
  if (!badgeNode) return;
  const count = Number(data?.review_stats?.pending) || 0;
  badgeNode.textContent = number(count);
  badgeNode.hidden = !data?.reviews_supported || count === 0;
  badgeNode.setAttribute('aria-label', `${number(count)} tin chờ duyệt`);
  fxBadge(badgeNode, count);
}
export async function refreshReviewBadge(signal) {
  try {
    const data = await api('reviews?limit=1', { signal });
    updateReviewBadge(data);
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    updateReviewBadge(null); toast(error.message, true);
  }
}
function reviewParams() {
  const params = new URLSearchParams();
  for (const key of ['status', 'source', 'min_score', 'order', 'offset']) {
    if (state.params.has(key)) params.set(key, state.params.get(key));
  }
  if (!params.has('status')) params.set('status', 'pending');
  params.set('limit', '20');
  return params;
}
export function reviewCards(items) {
  if (!list(items).length) return empty('Không có tin cần duyệt', 'Không còn tin chờ duyệt hoặc không có tin phù hợp với bộ lọc.');
  return `<div class="review-list">${items.map((item) => `<article class="review-card${Number(state.reviewSelected) === Number(item.id) ? ' is-selected' : ''}" data-review-card="${esc(item.id)}"><div class="review-card-heading"><strong>${esc(item.channel || item.username || 'Không rõ nguồn')}</strong><time>${esc(date(item.posted_at || item.collected_at))}</time></div><div class="quick-actions">${badge(`${number(item.score)} điểm · ${levelLabel(item.level)}`, item.level === 'High-risk' ? 'danger' : item.level === 'Suspicious' ? 'warning' : 'neutral')}${badge(item.heuristic_category || 'Chưa xếp nhóm')}${item.label ? labelBadge(item.label, item.classification_stale ? 'stale' : item.classification_status) : ''}${item.has_photo ? badge('Ảnh') : ''}${item.has_video ? badge('Video') : ''}</div><button type="button" class="row-button review-card-text" data-action="review-open" data-id="${esc(item.id)}">${esc(String(item.text || '').slice(0, 400))}${String(item.text || '').length > 400 ? '…' : ''}<span class="source-meta">Mở duyệt tin #${esc(item.id)}</span></button>${telegramBadges(item)}${reviewChip(item.review)}</article>`).join('')}</div>`;
}
export async function renderReviews(signal) {
  const params = reviewParams();
  const [data, sources] = await Promise.all([api(`reviews?${params}`, { signal }), api('sources', { signal })]);
  state.reviewQueue = data; state.reviewQueueDb = state.db;
  if (!list(data.items).some(item => Number(item.id) === Number(state.reviewSelected))) state.reviewSelected = data.items?.[0]?.id;
  updateReviewBadge(data);
  const stats = data.review_stats || {};
  const tabs = Object.entries(REVIEW_STATUSES).map(([key, label]) => `<button type="button" class="filter-tab${params.get('status') === key ? ' active' : ''}" data-action="review-status" data-status="${key}" aria-pressed="${params.get('status') === key}">${esc(label)} <span>${number(key === 'all' ? data.all_total : stats[key] || 0)}</span></button>`).join('');
  return `<div class="section-stack">${panel('Duyệt tin', 'Đánh giá được lưu cùng lịch sử, tách khỏi nhãn Jev.', `${reviewerField('reviewer-name')}<details class="review-shortcuts"><summary>Phím tắt</summary><div>j / k: tin sau / trước · Enter: mở tin · 1–5: Xác nhận / Báo nhầm / Cần thêm thông tin / Chuyển cấp trên / Bỏ qua · f / n: có / không gắn cờ · s: lưu · Esc: đóng. Phím tắt hoạt động ngoài ô nhập liệu.</div></details><div class="filter-tabs" aria-label="Trạng thái duyệt">${tabs}</div><form class="toolbar" data-form="reviews-filter">${field('reviews-source', 'Nguồn', messageSourceSelect({ sources: sources.items }, 'reviews-source'))}${field('reviews-score', 'Điểm tối thiểu', textInput('reviews-score', 'min_score', params.get('min_score') || '', 'type="number" min="0" max="100" step="1"'))}${field('reviews-order', 'Thứ tự', `<select id="reviews-order" name="order">${selectOptions([['score', 'Điểm cao trước'], ['recent', 'Mới nhất']], params.get('order') || 'score')}</select>`)}<button class="btn btn--secondary" type="submit">Lọc tin</button></form>${data.reviews_supported ? '' : info(UPGRADE_REVIEW)}${reviewCards(data.items)}<div class="pagination"><span>${number(data.total)} tin phù hợp</span><div class="quick-actions">${button('Trang trước', 'review-page', `data-offset="${Math.max(0, Number(data.offset || 0) - 20)}"${!data.offset ? ' disabled' : ''}`)}${button('Trang sau', 'review-page', `data-offset="${Number(data.offset || 0) + 20}"${Number(data.offset || 0) + 20 >= data.total ? ' disabled' : ''}`)}</div></div>`)}</div>`;
}
export function reviewerField(id) {
  return accountsEnabled() ? `<p class="hint">Người duyệt: <strong>${esc(reviewerName())}</strong></p>` : field(id, 'Người duyệt', textInput(id, 'reviewer', reviewerName(), 'maxlength="64" required autocomplete="name"'));
}
export function reviewForm(data) {
  if (!canReview()) return info('Tài khoản Người xem chỉ được đọc lịch sử duyệt.');
  const current = list(data.reviews)[0] || {};
  return `<form id="review-form" data-form="review-save"><fieldset class="review-status-options"><legend>Trạng thái duyệt</legend>${REVIEW_CHOICES.map(([key, label]) => `<label><input type="radio" name="status" value="${key}"${(current.status || 'confirmed') === key ? ' checked' : ''} required> ${esc(label)}</label>`).join('')}</fieldset>${field('review-label', 'Nhãn duyệt', `<select id="review-label" name="label">${selectOptions([['', 'Chưa chọn nhãn'], ...Object.entries(state.bootstrap?.labels_vi || LABELS)], current.label || '')}</select>`)}${field('review-flag', 'Đáng gắn cờ', `<select id="review-flag" name="flag">${selectOptions([['', 'Chưa quyết định'], ['1', 'Có đáng gắn cờ'], ['0', 'Không đáng gắn cờ']], current.flag == null ? '' : Number(current.flag))}</select>`)}${reviewerField('review-panel-reviewer')}${field('review-note', 'Ghi chú', '<textarea id="review-note" name="note" maxlength="2000" rows="4" aria-describedby="review-note-count"></textarea>')}<p id="review-note-count" class="hint" aria-live="polite">0 / 2000</p><p data-form-error class="field-error" role="alert" hidden></p><button type="submit" class="btn btn--primary">Lưu lượt duyệt</button></form>`;
}
export async function openReview(id, trigger) {
  if (!Number.isSafeInteger(Number(id)) || Number(id) < 1) return;
  const revision = ++state.drawerRevision, db = state.db;
  state.reviewPanel = null; state.drawerTrigger = trigger || state.drawerTrigger;
  state.reviewSelected = Number(id); selectReviewCard(Number(id));
  const drawer = $('#drawer'), content = $('#drawer-content');
  drawer.removeAttribute('aria-labelledby'); drawer.setAttribute('aria-label', 'Duyệt tin');
  content.innerHTML = '<p role="status">Đang tải bằng chứng…</p>';
  fxOpenDialog(drawer);
  try {
    const data = await api(`messages/${encodeURIComponent(id)}`);
    if (revision !== state.drawerRevision || db !== state.db || !drawer.open) return;
    const message = data.message || {};
    state.reviewPanel = { id: Number(id), db, supported: data.reviews_supported, revision };
    const history = list(data.reviews).map(review => `<div class="detail-block">${reviewChip(review)}${review.label ? labelBadge(review.label) : ''}${review.flag == null ? '' : badge(review.flag ? 'Có đáng gắn cờ' : 'Không đáng gắn cờ')}<pre class="detail-text">${esc(review.note)}</pre></div>`).join('');
    content.innerHTML = `<div class="section-stack"><h2 id="review-detail-title">Duyệt tin #${esc(id)} · ${esc(message.channel || message.username || '')}</h2>${button('Thêm vào hồ sơ', 'case-pick', `data-id="${esc(id)}"`)}${telegramBadges(message, true)}${messageVersions(data)}<pre class="detail-text">${esc(message.text)}</pre>${heuristicPanel(data.analyses)}${panel('Kết quả Jev', '', list(data.classifications).map(row => `<div class="detail-block">${labelBadge(row.label, row.stale ? 'stale' : row.status)}<span class="source-meta">${esc(date(row.created_at))}</span></div>`).join('') || '<p>Chưa có phân loại.</p>')}${panel('Lịch sử duyệt', '', history || '<p>Chưa có lượt duyệt.</p>')}${data.reviews_supported ? reviewForm(data) : info(UPGRADE_REVIEW)}</div>`;
    drawer.setAttribute('aria-labelledby', 'review-detail-title');
  } catch (error) { if (revision === state.drawerRevision) { content.innerHTML = info(error.message); toast(error.message, true); } }
}
function selectReviewCard(id) {
  state.reviewSelected = id;
  $$('[data-review-card]').forEach(node => node.classList.toggle('is-selected', Number(node.dataset.reviewCard) === Number(id)));
  $$('[data-review-card]').find(node => Number(node.dataset.reviewCard) === Number(id))?.scrollIntoView({ block: 'nearest' });
}
export async function saveReview(form, values) {
  if (!canReview()) { toast('Tài khoản không đủ quyền.', true); return; }
  const selected = state.reviewPanel;
  if (!selected?.supported || selected.db !== state.db || form.dataset.busy === 'true') return;
  const reviewer = String(accountsEnabled() ? reviewerName() : values.reviewer || '').trim();
  if (!reviewer) { formError(form, 'Nhập tên Người duyệt trước khi lưu.'); return; }
  if (reviewer.length > 64 || !REVIEW_CHOICES.some(([key]) => key === values.status) || String(values.note || '').length > 2000) { formError(form, 'Kiểm tra trạng thái, tên người duyệt và ghi chú (tối đa 2000 ký tự).'); return; }
  form.dataset.busy = 'true';
  const submit = $('button[type="submit"]', form); if (submit) submit.disabled = true;
  let fxReviewExit = null, fxReviewUndo = false;
  try {
    const result = await api('review', { method: 'POST', db: false, body: { db: selected.db, message_id: selected.id, status: values.status, label: values.label || null, flag: values.flag === '1' ? true : values.flag === '0' ? false : null, note: values.note || '', ...(accountsEnabled() ? {} : { reviewer }) } });
    if (!accountsEnabled()) rememberReviewer(reviewer);
    if (state.db !== selected.db) return;
    updateReviewBadge(result); toast('Đã lưu lượt duyệt.', false, { action: 'Sửa lại', onAction: () => { if (state.db === selected.db) { fxReviewUndo = true; return openReview(selected.id); } } });
    if (state.reviewPanel !== selected) return;
    const previousItems = list(state.reviewQueue?.items);
    const previousIndex = previousItems.findIndex(item => Number(item.id) === selected.id);
    const preferredNext = previousItems.slice(previousIndex + 1).find(item => !item.review);
    closeDrawer();
    if (state.view === 'reviews') {
      const fxPositions = fxReviewPositions($('#view-root'));
      const fxCard = $$('[data-review-card]').find(el => Number(el.dataset.reviewCard) === Number(selected.id));
      fxReviewExit = fxAnimate(fxCard, [{ transform: 'translateX(0)', opacity: 1 }, { transform: 'translateX(48px)', opacity: 0 }], { duration: 220, easing: fxEase('accel'), fill: 'forwards' });
      await fxDone(fxReviewExit);
      if (state.db !== selected.db || state.view !== 'reviews') return;
      const params = reviewParams(); params.set('status', 'pending'); params.set('offset', '0');
      const pending = await api(`reviews?${params}`);
      if (state.db !== selected.db || state.view !== 'reviews') return;
      // Save can empty the last page; return to the first page so it remains reachable.
      if (Number(state.params.get('offset'))) { state.params.delete('offset'); window.history.replaceState(null, '', `#reviews?${state.params}`); }
      await loadView({ quiet: true });
      if (state.db !== selected.db || state.view !== 'reviews') return;
      fxReviewFlip($('#view-root'), fxPositions);
      const next = list(pending.items).find(item => Number(item.id) === Number(preferredNext?.id)) || list(pending.items).find(item => Number(item.id) !== selected.id);
      if (next && !fxReviewUndo) await openReview(next.id);
    } else await loadView({ quiet: true });
  } catch (error) { formError(form, error.message); toast(error.message, true); }
  finally { fxReviewExit?.cancel?.(); form.dataset.busy = 'false'; if (submit) submit.disabled = false; }
}
export async function handleReviewKeydown(event) {
  if (state.view !== 'reviews' || event.ctrlKey || event.metaKey || event.altKey || event.repeat || event.isComposing) return;
  if (event.target?.closest?.('textarea, select, input:not([type="radio"]):not([type="checkbox"]), [contenteditable]:not([contenteditable="false"]), [role="textbox"]')) return;
  const key = event.key.toLowerCase(), form = state.reviewPanel && $('#drawer').open ? $('#review-form') : null;
  if (key === 'escape') { event.preventDefault(); closeDrawer(); return; }
  if (key === 'j' || key === 'k') {
    if (state.reviewQueueDb !== state.db) return;
    const items = list(state.reviewQueue?.items); if (!items.length) return;
    event.preventDefault();
    const index = items.findIndex(item => Number(item.id) === Number(state.reviewSelected));
    const next = items[Math.max(0, Math.min(items.length - 1, index + (key === 'j' ? 1 : -1)))];
    selectReviewCard(next.id); if ($('#drawer').open) await openReview(next.id); return;
  }
  if (key === 'enter' && !$('#drawer').open && state.reviewSelected) { event.preventDefault(); await openReview(state.reviewSelected); return; }
  if (!form || !state.reviewPanel?.supported || form.dataset.busy === 'true') return;
  if (/^[1-5]$/.test(key)) { event.preventDefault(); const radio = $(`input[name="status"][value="${REVIEW_CHOICES[Number(key) - 1][0]}"]`, form); if (radio) radio.checked = true; }
  if (key === 'f' || key === 'n') { event.preventDefault(); $('#review-flag').value = key === 'f' ? '1' : '0'; }
  if (key === 's') { event.preventDefault(); form.requestSubmit(); }
}
export async function reviewFilter(status, offset) {
  const params = Object.fromEntries(reviewParams()); delete params.limit;
  if (status) params.status = status;
  params.offset = offset || 0;
  await navigate('reviews', params);
}
