import { connection, state, toast } from './common.js';

export class ApiError extends Error {
  constructor(message, status, code) { super(message); this.status = status; this.code = code; }
}
export async function api(path, { method = 'GET', body, signal, db = true } = {}) {
  const url = new URL(path === '/logout' ? path : `/api/${path}`, location.origin);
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
  if (response.status === 401) {
    location.href = '/login';
    throw new ApiError('Cần đăng nhập.', 401, 'unauthorized');
  }
  if (response.status === 403) {
    toast('Tài khoản không đủ quyền.', true);
    throw new ApiError('Tài khoản không đủ quyền.', 403, 'forbidden');
  }
  let data;
  try { data = await response.json(); } catch { throw new ApiError(`Máy chủ trả về dữ liệu không hợp lệ (HTTP ${response.status}).`, response.status, 'invalid_response'); }
  if (!response.ok) {
    // A dashboard started before an update serves new pages but lacks new API routes.
    if (response.status === 404 && (data.code === 'unknown_api' || data.error === 'Không tìm thấy API.')) {
      const message = 'Máy chủ dashboard đang chạy bản cũ, chưa có chức năng này. Hãy tắt dashboard rồi chạy lại: python main.py dashboard --open';
      throw new ApiError(message, 404, 'stale_server');
    }
    const prefix = response.status === 401 ? 'Không được xác thực. ' : response.status === 403 ? 'Yêu cầu bị từ chối. Hãy tải lại trang để lấy phiên mới. ' : response.status >= 500 ? 'Máy chủ gặp lỗi. ' : '';
    throw new ApiError(prefix + (typeof data.error === 'string' ? data.error : `HTTP ${response.status}`), response.status, data.code);
  }
  connection('Kết nối cục bộ');
  return data;
}
