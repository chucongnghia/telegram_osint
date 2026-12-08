import { $, badge, button, canAdmin, check, date, esc, field, formEnd, formError, info, list, panel, textInput, toast } from './common.js';
import { api } from './api.js';
import { loadView } from '../app.js';

const HEALTH_LABELS = { sizes: 'Dung lượng file', disk: 'Dung lượng trống', schema: 'Schema SQLite', counts: 'Dữ liệu', database: 'Cơ sở dữ liệu', watches: 'Theo dõi dài hạn', jobs: 'Tác vụ', alerts: 'Cảnh báo', jev: 'Kết nối Jev', backup: 'Sao lưu', maintenance: 'Bảo trì', lock_watch: 'Khóa runner', lock_alerts: 'Khóa cảnh báo', lock_maintenance: 'Khóa bảo trì', versions: 'Phiên bản' };
const healthBadge = status => badge(({ ok: 'Tốt', warn: 'Cảnh báo', error: 'Lỗi' })[status] || status, ({ ok: 'success', warn: 'warning', error: 'danger' })[status] || 'neutral');

export async function renderHealth(signal) {
  if (!canAdmin()) return info('Tài khoản không đủ quyền xem tình trạng hệ thống.');
  const [health, maintenance] = await Promise.all([
    api('health', { signal, db: false }), api('maintenance', { signal, db: false }),
  ]);
  const policy = maintenance.policy || {};
  const input = (key, label, attrs = '') => field(`maintenance-${key}`, label, textInput(`maintenance-${key}`, key, policy[key] ?? '', attrs));
  const rows = list(health.checks).map(item => `<div class="health-check"><div><div class="source-name">${esc(HEALTH_LABELS[item.name] || item.name)}</div><p class="muted">${esc(item.message)}</p><details><summary>Số liệu kiểm tra</summary><pre class="health-detail">${esc(JSON.stringify(item.detail || {}, null, 2))}</pre></details></div>${healthBadge(item.status)}</div>`).join('');
  const log = list(maintenance.log).map(row => `<tr><td>${esc(date(row.at))}</td><td>${esc(row.action)}</td><td>${healthBadge(row.ok ? 'ok' : 'warn')}</td><td><code>${esc(JSON.stringify(row.detail || {}))}</code></td></tr>`).join('');
  return `<div class="section-stack health-page">${panel('Tình trạng hệ thống', '', `<p class="muted">Kiểm tra lúc ${esc(date(health.at))} · ${healthBadge(health.status)}</p><div class="health-checks">${rows}</div>`, button('Làm mới', 'health-refresh'))}
    ${panel('Bảo trì định kỳ', '', `<p class="muted">Để trống số ngày để tắt dọn dữ liệu. Dọn tin tối thiểu 7 ngày; hồ sơ giữ tombstone như lệnh prune thủ công. Các tác vụ đã bật được kiểm tra mỗi 10 phút, dọn dữ liệu mỗi 24 giờ. Chạy ngay sẽ thực hiện các tác vụ đã bật và có thể xóa dữ liệu.</p>
    <form data-form="maintenance-policy" novalidate><div class="form-grid">
    ${input('prune_job_files_days', 'Dọn JSON cũ hơn (ngày)', 'type="number" min="0" max="36500"')}
    ${input('prune_messages_days', 'Dọn tin cũ hơn (ngày)', 'type="number" min="7" max="36500"')}
    ${check('maintenance-backup-enabled', 'backup_enabled', 'Bật sao lưu mã hóa', policy.backup_enabled === true)}
    ${input('backup_interval_hours', 'Chu kỳ sao lưu (giờ)', 'type="number" min="1" max="8760" required')}
    ${input('backup_keep', 'Số bản sao lưu giữ lại', 'type="number" min="1" max="1000" required')}
    ${input('backup_dir', 'Thư mục sao lưu', 'required maxlength="4096"')}
    ${input('backup_passphrase_file', 'Đường dẫn file mật khẩu', 'maxlength="4096"')}
    </div><p class="muted">Mật khẩu lấy từ môi trường TGO_BACKUP_PASSPHRASE hoặc file riêng quyền 0600. Chỉ nhập đường dẫn file trên máy chủ; không nhập mật khẩu vào giao diện. Thiếu mật khẩu sẽ bỏ qua sao lưu (backup_no_passphrase). Mất mật khẩu là mất bản sao lưu.</p>
    ${formEnd('Lưu chính sách')}</form><div class="divider"></div>${button('Chạy ngay', 'maintenance-run')}<p class="muted">Lần chạy gần nhất: ${esc(maintenance.state?.last_run_at || 'Chưa chạy')} · ${esc(maintenance.state?.last_result || '—')}</p>`)}
    ${panel('Nhật ký bảo trì', '20 lượt gần nhất · chỉ số đếm và mã lỗi', log ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Thời gian UTC</th><th>Thao tác</th><th>Kết quả</th><th>Số liệu</th></tr></thead><tbody>${log}</tbody></table></div>` : '<p class="muted">Chưa có nhật ký bảo trì.</p>')}</div>`;
}

export async function maintenanceForm(form, params) {
  if (form.dataset.form !== 'maintenance-policy') return false;
  if (!canAdmin()) { formError(form, 'Tài khoản không đủ quyền.'); return true; }
  const body = { ...params, backup_enabled: params.backup_enabled === true, backup_passphrase_file: params.backup_passphrase_file || null };
  for (const key of ['prune_job_files_days', 'prune_messages_days', 'backup_interval_hours', 'backup_keep']) {
    body[key] = params[key] === '' ? null : Number(params[key]);
  }
  form.dataset.busy = 'true';
  const submit = $('button[type="submit"]', form);
  if (submit) submit.disabled = true;
  try {
    await api('maintenance/policy', { method: 'POST', db: false, body });
    await loadView(); toast('Đã lưu chính sách bảo trì.');
  } catch (error) { formError(form, error.message); }
  finally { form.dataset.busy = 'false'; if (submit) submit.disabled = false; }
  return true;
}

export async function healthAction(action, target) {
  if (!['health-refresh', 'maintenance-run'].includes(action)) return false;
  if (!canAdmin()) return true;
  if (action === 'health-refresh') { await loadView(); return true; }
  if (!window.confirm('Chạy ngay các tác vụ bảo trì đã bật? Dữ liệu quá hạn có thể bị xóa, không thể hoàn tác.')) return true;
  target.disabled = true;
  try {
    const result = await api('maintenance/run', { method: 'POST', db: false, body: {} });
    toast(result.locked ? 'Tiến trình khác đang bảo trì.' : list(result.actions).some(x => !x.ok) ? 'Bảo trì có thao tác chưa thành công; xem nhật ký.' : 'Đã chạy bảo trì.');
    await loadView();
  } finally { target.disabled = false; }
  return true;
}
