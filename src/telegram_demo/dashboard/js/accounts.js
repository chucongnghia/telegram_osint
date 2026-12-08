import { $, accountsEnabled, badge, button, canAdmin, date, esc, field, formError, panel, selectOptions, state, textInput, toast } from './common.js';
import { api } from './api.js';
import { bootstrap, loadView } from '../app.js';

export const ROLE_NAMES = { viewer: 'Người xem', reviewer: 'Người duyệt', admin: 'Quản trị' };
function roleSelect(id, role = 'viewer') {
  return `<select id="${esc(id)}" name="role">${selectOptions(Object.entries(ROLE_NAMES), role)}</select>`;
}
export function renderIdentity() {
  const node = $('#account-footer');
  if (!node) return;
  node.hidden = !accountsEnabled();
  node.innerHTML = accountsEnabled() ? `<div class="account-name">${esc(state.me?.username || '')}</div>${badge(ROLE_NAMES[state.me?.role] || '', 'neutral')}${button('Đăng xuất', 'logout')}` : '';
}
export async function logout() {
  await api('/logout', { method: 'POST', db: false, body: {} });
  location.reload();
}
export async function adminSection() {
  if (!accountsEnabled()) return '<p class="hint">Chưa bật tài khoản — tạo quản trị viên: <code>python3 main.py users add admin --role admin</code></p>';
  if (!canAdmin()) return '';
  const filter = state.auditFilter || { username: '', action: '', offset: 0 };
  const query = new URLSearchParams({ limit: '21', offset: String(filter.offset) });
  if (filter.username) query.set('username', filter.username);
  if (filter.action) query.set('action', filter.action);
  const [users, audit] = await Promise.all([api('users', { db: false }), api(`audit?${query}`, { db: false })]);
  const rows = users.items.map(user => `<tr><td>${esc(user.username)}</td><td><form data-form="user-role" data-id="${esc(user.id)}">${field(`user-role-${user.id}`, 'Vai trò', roleSelect(`user-role-${user.id}`, user.role))}<button class="btn btn--secondary" type="submit">Lưu vai trò</button><p data-form-error class="field-error" role="alert" hidden></p></form></td><td>${user.disabled ? 'Đã vô hiệu hóa' : 'Đang hoạt động'}</td><td>${button(user.disabled ? 'Bật tài khoản' : 'Vô hiệu hóa', 'user-toggle', `data-id="${esc(user.id)}" data-operation="${user.disabled ? 'enable' : 'disable'}"`)}${button('Đặt lại mật khẩu', 'user-password', `data-id="${esc(user.id)}"`)}</td></tr>`).join('');
  const log = audit.items.slice(0, 20).map(row => `<tr><td>${esc(date(row.at))}</td><td>${esc(row.username)}</td><td>${esc(ROLE_NAMES[row.role] || row.role)}</td><td>${esc(row.action)}</td><td>${esc(row.target)}</td><td>${esc(row.client)}</td></tr>`).join('');
  return panel('Quản trị tài khoản', 'Thay đổi quyền và mật khẩu được ghi vào nhật ký kiểm toán.', `<div class="table-wrap"><table class="data-table"><thead><tr><th>Tài khoản</th><th>Vai trò</th><th>Trạng thái</th><th>Thao tác</th></tr></thead><tbody>${rows}</tbody></table></div><h3>Thêm tài khoản</h3><form data-form="user-add">${field('user-name', 'Tên tài khoản', textInput('user-name', 'username', '', 'required maxlength="64" autocomplete="username"'))}${field('user-new-password', 'Mật khẩu', '<input id="user-new-password" name="password" type="password" minlength="10" required autocomplete="new-password">')}${field('user-new-role', 'Vai trò', roleSelect('user-new-role'))}<p data-form-error class="field-error" role="alert" hidden></p><button class="btn btn--primary" type="submit">Thêm tài khoản</button></form>`) + panel('Nhật ký kiểm toán', 'Mỗi trang tối đa 20 sự kiện, mới nhất trước.', `<form data-form="audit-filter" class="toolbar">${field('audit-user', 'Tài khoản', textInput('audit-user', 'username', filter.username, 'maxlength="64"'))}${field('audit-action', 'Hành động', textInput('audit-action', 'action', filter.action, 'maxlength="100"'))}<button class="btn btn--secondary" type="submit">Lọc nhật ký</button></form><div class="table-wrap"><table class="data-table"><thead><tr><th>Thời gian</th><th>Tài khoản</th><th>Vai trò</th><th>Hành động</th><th>Đối tượng</th><th>Máy khách</th></tr></thead><tbody>${log || '<tr><td colspan="6">Chưa có sự kiện phù hợp.</td></tr>'}</tbody></table></div><div class="pagination">${button('Trang trước', 'audit-page', `data-offset="${Math.max(0, filter.offset - 20)}"${!filter.offset ? ' disabled' : ''}`)}${button('Trang sau', 'audit-page', `data-offset="${filter.offset + 20}"${audit.items.length <= 20 ? ' disabled' : ''}`)}</div>`);
}
export function openPasswordDialog(id) {
  const dialog = $('#account-password');
  dialog.innerHTML = `<h2 id="account-password-title">Đặt lại mật khẩu</h2><form data-form="user-password" data-id="${esc(id)}">${field('reset-password', 'Mật khẩu mới', '<input id="reset-password" name="password" type="password" minlength="10" required autocomplete="new-password">')}${field('reset-confirm', 'Nhập lại mật khẩu', '<input id="reset-confirm" name="confirm" type="password" minlength="10" required autocomplete="new-password">')}<p data-form-error class="field-error" role="alert" hidden></p><div class="quick-actions"><button class="btn btn--primary" type="submit">Đặt lại mật khẩu</button>${button('Hủy', 'password-close')}</div></form>`;
  dialog.showModal();
}
export async function accountAction(action, target) {
  if (action === 'logout') { await logout(); return true; }
  if (!['user-toggle', 'user-password', 'password-close', 'audit-page'].includes(action)) return false;
  if (!canAdmin()) return true;
  if (action === 'user-password') openPasswordDialog(target.dataset.id);
  if (action === 'password-close') { $('#account-password').close(); $('#account-password').innerHTML = ''; }
  if (action === 'user-toggle') {
    await api(`users/${encodeURIComponent(target.dataset.id)}/${target.dataset.operation}`, { method: 'POST', db: false, body: {} });
    await bootstrap(); await loadView({ quiet: true }); toast('Đã cập nhật tài khoản.');
  }
  if (action === 'audit-page') { state.auditFilter = { ...state.auditFilter, offset: Number(target.dataset.offset) }; await loadView({ quiet: true }); }
  return true;
}
export async function accountForm(form, params) {
  const kind = form.dataset.form;
  if (!['user-add', 'user-role', 'user-password', 'audit-filter'].includes(kind)) return false;
  if (!canAdmin()) return true;
  if (kind === 'audit-filter') { state.auditFilter = { ...params, offset: 0 }; await loadView({ quiet: true }); return true; }
  if (kind === 'user-password' && (params.password.length < 10 || params.password !== params.confirm)) { formError(form, 'Mật khẩu phải có ít nhất 10 ký tự và hai lần nhập phải giống nhau.'); return true; }
  form.dataset.busy = 'true';
  try {
    const path = kind === 'user-add' ? 'users' : `users/${encodeURIComponent(form.dataset.id)}/${kind === 'user-role' ? 'set-role' : 'reset-password'}`;
    const body = kind === 'user-add' ? { username: params.username, password: params.password, role: params.role } : kind === 'user-role' ? { role: params.role } : { password: params.password };
    await api(path, { method: 'POST', db: false, body });
    form.reset();
    if (kind === 'user-password') { $('#account-password').close(); $('#account-password').innerHTML = ''; }
    await bootstrap(); await loadView({ quiet: true }); toast('Đã lưu tài khoản.');
  } catch (error) { formError(form, error.message); }
  finally { form.dataset.busy = 'false'; }
  return true;
}
