import { fxOpenDialog, fxCloseDialog } from './fx.js';
import { $, $$, badge, canAdmin, check, button, date, esc, field, formError, icon, list, number, panel, selectOptions, state, textInput, toast } from './common.js';
import { collectionTab } from './workspace.js';
import { api } from './api.js';
import { messageSourceLabel } from './messages.js';
import { collectRangeParams } from './collection.js';

const WATCH_STATES = Object.freeze({ queued: 'Đang chờ', backfill: 'Đang thu thập lịch sử', watching: 'Đang theo dõi tin mới', pausing: 'Đang dừng', paused: 'Đã dừng', error: 'Lỗi theo dõi' });
function watchTimeline(item, now) {
  const start = Date.parse(item.since), current = Date.parse(now), last = Date.parse(item.last_message_at);
  const percent = Number.isFinite(start) && Number.isFinite(current) && current > start && Number.isFinite(last)
    ? Math.max(0, Math.min(100, 100 * (last - start) / (current - start))) : 0;
  return `<div class="watch-timeline"><div class="watch-time-labels"><span>Từ ${esc(date(item.since))}</span><span>Hiện tại ${esc(date(now))}</span></div><progress max="100" value="${percent.toFixed(2)}" aria-label="Mốc thời gian của tin đã lưu" aria-valuetext="${esc(item.last_message_at ? date(item.last_message_at) : 'Chưa lưu tin nào')}"></progress><div class="watch-cursor">${item.last_message_at ? `Tin gần nhất: ${esc(date(item.last_message_at))}` : 'Chưa lưu tin nào trong khoảng theo dõi.'}</div></div>`;
}
function watchErrorMessage(item) {
  const messages = { interrupted: 'Máy chủ đã khởi động lại. Bấm Tiếp tục để theo dõi từ mốc đã lưu.', flood_wait: 'Telegram đang giới hạn tần suất.', source_identity_mismatch: 'Danh tính nguồn đã thay đổi. Lượt theo dõi đã dừng.', source_unavailable: 'Nguồn hoặc cơ sở dữ liệu không còn khả dụng.', jev_unavailable: 'Chưa có khóa Jev. Việc thu thập vẫn tiếp tục.', jev_failed: 'Phân loại Jev gặp lỗi. Việc thu thập vẫn tiếp tục.', jev_budget_exhausted: 'Đã hết ngân sách Jev hôm nay (UTC). Việc thu thập vẫn tiếp tục.', watch_failed: 'Chưa thể tiếp tục theo dõi. Kiểm tra phiên Telegram rồi thử lại.' };
  return (messages[item.error] || 'Lượt theo dõi gặp lỗi. Kiểm tra phiên Telegram và nguồn thu thập.') + (item.retry_at ? ` Thử lại sau ${date(item.retry_at)}.` : '');
}
function watchOptionFields(prefix, options = {}) {
  return `${field(`${prefix}-ocr`, 'OCR', check(`${prefix}-ocr`, 'ocr', 'Tải ảnh và OCR cục bộ', options.ocr === true))}${field(`${prefix}-jev`, 'Jev', check(`${prefix}-jev`, 'jev', 'Phân loại Jev (có phí; gửi nội dung tin tới nhà cung cấp mô hình)', options.jev === true))}`;
}
function confirmWatchJev() {
  return window.confirm('Bật phân loại Jev cho lượt theo dõi? Nội dung tin nhắn sẽ được gửi tới nhà cung cấp mô hình và có thể phát sinh chi phí. Ngân sách ngày (UTC) dùng chung cho mọi lượt; lượt theo dõi tiếp tục thu tin khi hết ngân sách.');
}
function watchOptions(item) {
  const usage = item.jev_usage || state.watches?.jev_usage;
  const summary = `<p class="muted">OCR: ${item.options?.ocr ? 'Bật' : 'Tắt'} · Jev: ${item.options?.jev ? 'Bật' : 'Tắt'}${usage ? ` · Jev hôm nay (UTC): ${number(usage.classified)}/${number(usage.limit)}` : ''}</p>`;
  return summary + (canAdmin() ? `<form data-form="watch-options" data-id="${esc(item.id)}" data-db="${esc(state.db)}" data-ocr="${item.options?.ocr === true}" data-jev="${item.options?.jev === true}"><div class="form-grid">${watchOptionFields(`watch-${item.id}`, item.options)}</div><div class="form-actions"><button type="submit" class="btn"${state.watchActions.has(String(item.id)) ? ' disabled' : ''}>Lưu tùy chọn</button></div><p class="field-error" data-form-error role="alert" hidden></p></form>` : '');
}
function watchCard(item, now) {
  const status = WATCH_STATES[item.status] || 'Chưa rõ trạng thái';
  const stopped = ['paused', 'error'].includes(item.status);
  const action = stopped ? 'watch-resume' : 'watch-pause';
  return `<article class="watch-card" data-watch-id="${esc(item.id)}"><div class="watch-card-header"><div><h3>${esc(item.source_title || item.source_username || `Nguồn #${item.source_id}`)}</h3><span class="muted">Lượt #${esc(String(item.id).slice(0, 8))}</span></div>${badge(status, item.status === 'error' ? 'danger' : stopped ? 'neutral' : 'blue')}</div>${watchTimeline(item, now)}${watchOptions(item)}<div class="watch-receipt"><div><span class="muted">Số tin đã lưu</span><strong>${number(item.collected_count)}</strong></div><div class="watch-last-message"><span class="muted">Tin vừa thu thập</span><p>${esc(item.last_text ? String(item.last_text).slice(0, 600) : item.last_message_at ? 'Tin không có nội dung chữ.' : 'Đang chờ tin đầu tiên.')}</p></div></div>${item.error ? `<p class="watch-error" role="status">${esc(watchErrorMessage(item))}</p>` : ''}<div class="watch-card-actions">${button(stopped ? 'Tiếp tục theo dõi' : item.status === 'pausing' ? 'Đang dừng…' : 'Dừng theo dõi', action, `data-id="${esc(item.id)}"${item.status === 'pausing' || state.watchActions.has(String(item.id)) ? ' disabled' : ''}`, stopped)}<button type="button" class="btn watch-delete-button" data-action="watch-delete" data-id="${esc(item.id)}"${state.watchActions.has(String(item.id)) ? ' disabled' : ''}>${icon('trash')}<span>Xóa lượt</span></button></div></article>`;
}
function watchListMarkup() {
  const data = state.watchesDb === state.db ? state.watches : null;
  return list(data?.items).map((item) => watchCard(item, data.now)).join('')
    || '<div class="watch-empty">Chưa có lượt theo dõi. Chọn nguồn và mốc bắt đầu để tạo lượt đầu tiên.</div>';
}
export function watchPanel() {
  return panel('Thu thập và theo dõi dài hạn', '', `<div id="watch-error" class="watch-error" role="status"${state.watchError ? '' : ' hidden'}>${esc(state.watchError)}</div><div id="watch-list" class="watch-list" aria-live="off">${watchListMarkup()}</div><div class="watch-create-action"><button type="button" class="btn watch-add-button" data-action="watch-create">${icon('plus-circle')}<span>Tạo lượt theo dõi</span></button></div>`);
}
export function watchViewVisible() { return state.view === 'collection' && collectionTab() === 'watch' && !document.hidden; }
export function stopWatchPoll() { clearTimeout(state.watchTimer); state.watchTimer = null; }
export function scheduleWatchPoll() {
  stopWatchPoll();
  if (watchViewVisible() && !state.watchPolling) state.watchTimer = setTimeout(pollWatches, 2000);
}
function updateWatchList() {
  const root = $('#watch-list');
  if (!root || state.view !== 'collection') return;
  const focused = document.activeElement?.closest('[data-action]');
  const action = focused?.dataset.action, id = focused?.dataset.id;
  const focusedOption = document.activeElement?.closest('form[data-form="watch-options"]');
  const focusedName = focusedOption ? document.activeElement.name || 'submit' : null;
  const focusedWatch = focusedOption?.dataset.id;
  const drafts = new Map();
  $$('form[data-form="watch-options"]', root).forEach(form => {
    const ocr = $('[name="ocr"]', form)?.checked, jev = $('[name="jev"]', form)?.checked;
    const error = $('[data-form-error]', form)?.textContent || '';
    if (ocr !== (form.dataset.ocr === 'true') || jev !== (form.dataset.jev === 'true') || error || state.watchActions.has(form.dataset.id)) {
      drafts.set(form.dataset.id, { ocr, jev, error });
    }
  });
  root.innerHTML = watchListMarkup();
  $$('form[data-form="watch-options"]', root).forEach(form => {
    const draft = drafts.get(form.dataset.id);
    if (!draft) return;
    for (const key of ['ocr', 'jev']) { const input = $(`[name="${key}"]`, form); if (input && draft[key] !== undefined) input.checked = draft[key]; }
    if (draft.error) formError(form, draft.error);
  });
  if (focusedWatch) {
    const form = $$('form[data-form="watch-options"]', root).find(node => node.dataset.id === focusedWatch);
    if (form) (focusedName === 'submit' ? $('[type="submit"]', form) : $(`[name="${focusedName}"]`, form))?.focus({ preventScroll: true });
  }
  const error = $('#watch-error');
  if (error) { error.textContent = state.watchError; error.hidden = !state.watchError; }
  if (id && action) {
    const controls = $$('[data-action]', root);
    (controls.find((node) => node.dataset.id === id && node.dataset.action === action)
      || controls.find((node) => node.dataset.id === id))?.focus({ preventScroll: true });
  }
}
export async function pollWatches() {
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
  return `<form data-form="watch-create" id="watch-create-form"><h2 id="watch-create-title">Tạo lượt theo dõi</h2><div class="form-grid">${field('watch-source', 'Tên nguồn', `<select id="watch-source" name="source_id" required>${selectOptions([['', 'Chọn nguồn'], ...options])}</select>`)}${field('watch-since-date', 'Từ ngày', textInput('watch-since-date', 'since_date', day, 'type="date" required'))}${field('watch-since-time', 'Từ giờ', textInput('watch-since-time', 'since_time', time, 'type="time" step="60" required'))}${watchOptionFields('watch-create')}</div><p class="muted">Lấy tin từ mốc đã chọn, rồi tiếp tục theo dõi tin mới. OCR chạy cục bộ; mỗi ảnh tối đa 10 MB. Jev dùng ngân sách chung mỗi ngày UTC.</p>${!sources.length ? '<p class="watch-error">Chưa có nguồn đã thu thập để chọn.</p>' : ''}<div class="form-actions"><button type="submit" class="btn btn--primary"${sources.length ? '' : ' disabled'}>Tạo lượt theo dõi</button>${button('Hủy', 'watch-create-close')}</div><p class="field-error" data-form-error role="alert" hidden></p></form>`;
}
export function openWatchCreate(trigger) {
  if (state.watchesDb !== state.db || !state.watches) { toast('Danh sách nguồn chưa sẵn sàng. Hãy thử lại.', true); return; }
  state.watchCreate = { db: state.db }; state.watchTrigger = trigger;
  $('#watch-create-content').innerHTML = watchCreateForm();
  fxOpenDialog($('#watch-create')); $('#watch-source')?.focus();
}
export function closeWatchCreate({ instant = false } = {}) { fxCloseDialog($('#watch-create'), { instant }); state.watchCreate = null; }
export async function submitWatchCreate(form, raw) {
  const context = state.watchCreate;
  if (!context || context.db !== state.db || !$('#watch-create')?.open) { formError(form, 'Cơ sở dữ liệu đã thay đổi. Hãy mở lại cửa sổ.'); return; }
  const source = list(state.watches?.sources).find((item) => String(item.id) === String(raw.source_id));
  const range = collectRangeParams({ since: raw.since_date, sinceTime: raw.since_time });
  if (!source) { formError(form, 'Chọn một nguồn trong danh sách.'); return; }
  if (!raw.since_date || !raw.since_time || range.error) { formError(form, range.error || 'Chọn đủ ngày và giờ bắt đầu.'); return; }
  if (Date.parse(range.params.since) > Date.now()) { formError(form, 'Mốc bắt đầu không được ở tương lai.'); return; }
  const options = { ocr: raw.ocr === true, jev: raw.jev === true };
  if (options.jev && !confirmWatchJev()) return;
  if (context.db !== state.db) return;
  const submit = $('[type="submit"]', form);
  form.dataset.busy = 'true'; if (submit) submit.disabled = true;
  try {
    await api('watches', { method: 'POST', body: { db: context.db, source_id: Number(source.id), since: range.params.since, options } });
    closeWatchCreate();
    if (state.db === context.db) await pollWatches();
    toast('Đã tạo lượt theo dõi.');
  } catch (error) { formError(form, error.message); }
  finally { form.dataset.busy = 'false'; if (submit) submit.disabled = false; }
}
export async function changeWatchState(id, action, trigger) {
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

export async function submitWatchOptions(form, raw) {
  if (!canAdmin()) { formError(form, 'Tài khoản không đủ quyền.'); return; }
  const db = state.db, id = form.dataset.id;
  const item = state.watchesDb === db && form.dataset.db === db && list(state.watches?.items).find(item => item.id === id);
  if (!item || state.watchActions.has(id)) { formError(form, 'Danh sách lượt đã thay đổi. Hãy thử lại.'); return; }
  const options = { ocr: raw.ocr === true, jev: raw.jev === true };
  if (options.jev && !item.options?.jev && !confirmWatchJev()) return;
  if (state.db !== db) return;
  state.watchActions.add(id); form.dataset.busy = 'true';
  try {
    await api(`watches/${id}/options`, { method: 'POST', body: { db, options } });
    form.dataset.ocr = String(options.ocr); form.dataset.jev = String(options.jev);
    const error = $('[data-form-error]', form); if (error) { error.textContent = ''; error.hidden = true; }
    toast('Đã lưu tùy chọn theo dõi.');
  } catch (error) { formError(form, error.message); }
  finally {
    state.watchActions.delete(id); form.dataset.busy = 'false';
    if (state.db === db) await pollWatches();
  }
}
