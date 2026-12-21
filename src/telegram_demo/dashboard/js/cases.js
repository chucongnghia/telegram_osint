import { fxOpenDialog } from './fx.js';
import { $, badge, button, canAdmin, canReview, date, empty, esc, field, formError, info, list, panel, selectOptions, state, textInput, toast } from './common.js';
import { workspaceTabPanel, workspaceTabs } from './workspace.js';
import { api } from './api.js';
import { loadView, navigate } from '../app.js';
import { closeDrawer } from './messages.js';

export const CASE_STATUSES = { open: 'Đang mở', in_progress: 'Đang xử lý', closed: 'Đã đóng' };
const post = (id, action, body) => api(id ? `cases/${id}/${action}` : 'cases', { method: 'POST', db: false, body: { db: state.db, ...body } });
function textArea(id, name, value, max) { return `<textarea id="${id}" name="${name}" maxlength="${max}" rows="4">${esc(value)}</textarea>`; }
function formErrorSlot() { return '<p data-form-error class="field-error" role="alert" hidden></p>'; }
export function caseItemMarkup(item) {
  const removed = item.removed_message_id != null;
  const title = removed ? `Mục đã xóa · ${item.removed_message_id}` : item.message_row_id ? `Tin #${item.message_row_id} · Telegram ${item.message_id}` : item.entity_id ? `Nguồn #${item.entity_id}` : `Mục đã xóa · ${item.removed_message_id || ''}`;
  return `<article class="detail-block"><div class="quick-actions"><strong>${esc(title)}</strong>${removed ? badge('Dữ liệu gốc đã xóa', 'danger') : ''}${item.deleted_at ? badge('Đã bị xóa trên Telegram', 'danger') : ''}${item.edited_at ? badge('Đã chỉnh sửa', 'warning') : ''}</div><p>${esc(item.source_title || item.source_username || '')}</p>${item.note ? `<pre class="detail-text">${esc(item.note)}</pre>` : ''}<div class="quick-actions">${item.message_row_id ? button('Mở tin nhắn', 'message', `data-id="${esc(item.message_row_id)}"`) : ''}${canReview() ? button('Gỡ khỏi hồ sơ', 'case-remove', `data-item-id="${esc(item.id)}" data-db="${esc(state.db)}"`) : ''}</div></article>`;
}
function deleteButton(row, label) {
  const count = row.item_count ?? list(row.items).length;
  return button(label, 'case-delete', `data-id="${esc(row.id)}" data-title="${esc(row.title)}" data-count="${esc(count)}" data-db="${esc(state.db)}" aria-label="Xóa hồ sơ ${esc(row.title)}"`, false, 'btn--danger');
}
export async function renderCases(signal) {
  const id = state.params.get('id');
  if (id) {
    if (!/^[1-9][0-9]*$/.test(id)) throw new Error('ID hồ sơ không hợp lệ.');
    const data = await api(`cases/${id}`, { signal });
    const infoHtml = panel(data.title, `Hồ sơ #${data.id} · ${CASE_STATUSES[data.status]}`, `<pre class="detail-text">${esc(data.description)}</pre><p class="source-meta">${esc(data.created_by)} · ${esc(date(data.created_at))}</p>${canReview() ? `<form class="section-stack" data-form="case-update" data-db="${esc(state.db)}" data-id="${esc(id)}">${field('case-title', 'Tiêu đề', textInput('case-title', 'title', data.title, 'required maxlength="200"'))}${field('case-description', 'Mô tả', textArea('case-description', 'description', data.description, 5000))}${formErrorSlot()}<button class="btn btn--secondary" type="submit">Lưu thông tin</button></form><form class="toolbar" data-form="case-status" data-db="${esc(state.db)}" data-id="${esc(id)}">${field('case-status', 'Trạng thái', `<select id="case-status" name="status">${selectOptions(Object.entries(CASE_STATUSES), data.status)}</select>`)}<button type="submit" class="btn btn--secondary">Lưu trạng thái</button>${formErrorSlot()}</form>${button('Xuất gói bằng chứng', 'case-export', `data-id="${esc(id)}" data-db="${esc(state.db)}"`)}<div id="case-export-result" role="status"></div>` : ''}${deleteButton(data, 'Xóa hồ sơ')}`);
    const itemsHtml = panel('Các mục trong hồ sơ', `${list(data.items).length} mục`, list(data.items).map(caseItemMarkup).join('') || empty('Chưa có mục', 'Mở chi tiết tin nhắn hoặc bảng duyệt để thêm vào hồ sơ.'));
    const notesHtml = canReview() ? panel('Thêm ghi chú', 'Ghi chú được lưu kèm hồ sơ và xuất ra trong gói bằng chứng.', `<form class="section-stack" data-form="case-note" data-db="${esc(state.db)}" data-id="${esc(id)}">${field('case-note', 'Nội dung ghi chú', textArea('case-note', 'body', '', 5000))}${formErrorSlot()}<button class="btn btn--primary" type="submit">Lưu ghi chú</button></form>`) : info('Chỉ người duyệt mới thêm được ghi chú.');
    return `<div class="section-stack" data-case-id="${esc(id)}">${button('Danh sách hồ sơ', 'cases')}<div class="cases-workspace section-stack">${workspaceTabs('cases')}${workspaceTabPanel('cases', 'info', infoHtml)}${workspaceTabPanel('cases', 'items', itemsHtml)}${workspaceTabPanel('cases', 'notes', notesHtml)}</div></div>`;
  }
  const status = state.params.get('status') || '';
  const data = await api(`cases${status ? `?status=${encodeURIComponent(status)}` : ''}`, { signal });
  const rows = list(data.items).map(row => `<article class="detail-block case-card"><div class="quick-actions">${button(row.title, 'case-open', `data-id="${esc(row.id)}"`)}${badge(CASE_STATUSES[row.status] || row.status)}<span class="case-card-actions">${deleteButton(row, 'Xóa')}</span></div><p>${esc(row.description)}</p><span class="source-meta">${row.item_count} mục · ${esc(date(row.updated_at))}</span></article>`).join('');
  return `<div class="section-stack">${panel('Hồ sơ vụ việc', 'Gom tin nhắn, nguồn và ghi chú để rà soát và xuất bằng chứng.', `<form class="toolbar" data-form="cases-filter">${field('cases-status', 'Trạng thái', `<select id="cases-status" name="status">${selectOptions([['', 'Tất cả'], ...Object.entries(CASE_STATUSES)], status)}</select>`)}<button class="btn btn--secondary" type="submit">Lọc hồ sơ</button></form>${rows || empty('Chưa có hồ sơ', 'Tạo hồ sơ để bắt đầu.')}`, canReview() ? button('Tạo hồ sơ', 'case-new', '', true) : '')}</div>`;
}
function openCaseDrawer(html, trigger) {
  ++state.drawerRevision; state.reviewPanel = null; state.drawerTrigger = trigger;
  const drawer = $('#drawer');
  drawer.setAttribute('aria-labelledby', 'case-dialog-title');
  $('#drawer-content').innerHTML = html;
  fxOpenDialog(drawer);
}
export async function caseAction(action, target) {
  if (!action.startsWith('case-')) return false;
  if (action === 'case-open') { await navigate('cases', { id: target.dataset.id }); return true; }
  if (!canReview()) { toast('Tài khoản không đủ quyền.', true); return true; }
  if (action === 'case-delete') { await deleteCase(target); return true; }
  if (target.dataset.db && target.dataset.db !== state.db) return true;
  if (action === 'case-new') {
    openCaseDrawer(`<h2 id="case-dialog-title">Tạo hồ sơ vụ việc</h2><form class="section-stack" data-form="case-new" data-db="${esc(state.db)}">${field('case-new-title', 'Tiêu đề', textInput('case-new-title', 'title', '', 'required maxlength="200"'))}${field('case-new-description', 'Mô tả', textArea('case-new-description', 'description', '', 5000))}${formErrorSlot()}<button type="submit" class="btn btn--primary">Tạo hồ sơ</button></form>`, target);
  } else if (action === 'case-pick') {
    const db = state.db, revision = state.drawerRevision;
    const data = await api('cases');
    if (db !== state.db || revision !== state.drawerRevision) return true;
    openCaseDrawer(`<h2 id="case-dialog-title">Thêm vào hồ sơ</h2><form class="section-stack" data-form="case-pick" data-db="${esc(db)}" data-message-id="${esc(target.dataset.id)}" data-message-ids="${esc(target.dataset.ids || '')}">${field('case-existing', 'Hồ sơ hiện có', `<select name="case_id" id="case-existing">${selectOptions([['', 'Tạo hồ sơ mới'], ...list(data.items).map(row => [row.id, row.title])], '')}</select>`)}${field('case-pick-title', 'Tiêu đề hồ sơ mới (khi tạo mới)', textInput('case-pick-title', 'title', '', 'maxlength="200"'))}${field('case-item-note', 'Ghi chú mục', textArea('case-item-note', 'note', '', 2000))}${formErrorSlot()}<button class="btn btn--primary" type="submit">Thêm vào hồ sơ</button></form>`, target);
  } else if (action === 'case-remove') {
    const db = state.db, id = state.params.get('id');
    await post(id, 'remove-item', { item_id: Number(target.dataset.itemId) });
    if (db === state.db) await loadView({ quiet: true });
  } else if (action === 'case-export') {
    const db = state.db, id = String(target.dataset.id);
    if (state.view !== 'cases' || id !== state.params.get('id')) return true;
    target.disabled = true;
    try {
      const result = await post(target.dataset.id, 'export', {});
      if (db === state.db && id === state.params.get('id') && state.view === 'cases') {
        const node = $('#case-export-result');
        if (node && /^[a-f0-9]{64}$/.test(result.sha256) && /^\/api\/cases\/download\/case-[1-9][0-9]*-[0-9]{8}T[0-9]{12}Z\.zip$/.test(result.download_url)) node.innerHTML = `<p>Gói chứa dữ liệu cá nhân; lưu trữ và chuyển giao an toàn.</p><pre class="detail-text">SHA256: ${esc(result.sha256)}</pre><a class="btn btn--secondary" href="${esc(result.download_url)}" download>Tải gói bằng chứng</a>`;
      }
    } finally { target.disabled = false; }
  }
  return true;
}
async function deleteCase(target) {
  if (!canAdmin()) { toast('Chỉ quản trị viên được xóa hồ sơ.', true); return; }
  const id = String(target.dataset.id || ''), db = state.db;
  if (!/^[1-9][0-9]*$/.test(id) || (target.dataset.db && target.dataset.db !== db)) return;
  const count = Number(target.dataset.count) || 0;
  if (!window.confirm(`Xóa vĩnh viễn hồ sơ "${target.dataset.title || `#${id}`}"?\n\nSẽ xóa ${count} mục, toàn bộ ghi chú và lịch sử của hồ sơ. Tin nhắn và nguồn gốc vẫn được giữ. Không thể hoàn tác.`)) return;
  target.disabled = true;
  try {
    const result = await post(id, 'delete', {});
    toast(`Đã xóa hồ sơ "${result.title}".`);
    if (db !== state.db || state.view !== 'cases') return;
    if (state.params.get('id') === id) await navigate('cases', {}); else await loadView({ quiet: true });
  } finally { target.disabled = false; }
}
export async function caseForm(form, values) {
  const kind = form.dataset.form;
  if (kind === 'cases-filter') { await navigate('cases', values.status ? { status: values.status } : {}); return true; }
  if (!kind.startsWith('case-')) return false;
  if (!canReview() || form.dataset.busy === 'true' || (form.dataset.db && form.dataset.db !== state.db)) return true;
  form.dataset.busy = 'true';
  const db = state.db;
  try {
    let id = form.dataset.id;
    if (kind === 'case-new') {
      const result = await post(null, 'create', { title: values.title, description: values.description || '' });
      id = result.id;
    } else if (kind === 'case-pick') {
      id = values.case_id;
      if (!id) {
        const result = await post(null, 'create', { title: values.title });
        id = result.id;
        // A retry after add failure must reuse the new case.
        const select = $('#case-existing', form);
        if (select) { select.innerHTML += `<option value="${esc(id)}">${esc(values.title)}</option>`; select.value = String(id); }
      }
      if (db !== state.db) return true;
      const ids = form.dataset.messageIds ? form.dataset.messageIds.split(',').map(Number) : null;
      await post(id, 'add-item', { ...(ids ? { message_row_ids: ids } : { message_row_id: Number(form.dataset.messageId) }), note: values.note || '' });
    } else {
      const action = kind.slice(5);
      await post(id, action, action === 'update' ? { title: values.title, description: values.description } : action === 'status' ? { status: values.status } : { body: values.body });
    }
    if (db !== state.db) return true;
    closeDrawer(); toast('Đã lưu hồ sơ.');
    await navigate('cases', { id });
  } catch (error) { formError(form, error.message); }
  finally { form.dataset.busy = 'false'; }
  return true;
}
