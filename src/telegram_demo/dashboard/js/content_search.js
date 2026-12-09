import { fxAnimate, fxCloseDialog, fxCountMarkup, fxCounts, fxEase, fxOn } from './fx.js';
import { $, badge, button, canAdmin, check, date, empty, esc, externalUrl, field, formError, list, number, panel, state, textInput, toast } from './common.js';
import { api } from './api.js';
import { postJob, schedulePoll } from './jobs.js';
import { openSourceCollect } from './collection.js';
import { navigate } from '../app.js';

const CONTENT_SEARCH_STATUS = { running: 'Đang tìm', done: 'Hoàn tất', partial: 'Hoàn tất một phần', error: 'Lỗi' };
export function contentSearchError(error) {
  const code = error?.code || error;
  const messages = {
    public_quota_exhausted: 'Đã hết lượt tìm kênh công khai miễn phí. Không trả Stars.',
    session_unauthorized: 'Phiên chưa đăng nhập. Đăng nhập Telegram bằng CLI trước khi tìm lại.',
    session_unavailable: 'Không tìm thấy phiên Telegram. Cấu hình phiên bằng CLI trước.',
    credentials_unavailable: 'Chưa cấu hình Telegram api_id / api_hash.',
    client_unavailable: 'Thiếu Telethon trong môi trường .venv-api.',
    telegram_error: 'Telegram không hoàn tất yêu cầu. Kiểm tra phiên và quyền đọc nguồn.',
    interrupted: 'Lượt tìm bị gián đoạn. Có thể tạo lượt tìm mới.',
  };
  const rpc = typeof error?.rpc === 'string' && /^[A-Z][A-Z0-9_]{2,63}$/.test(error.rpc) ? error.rpc : '';
  const rpcHints = { PREMIUM_ACCOUNT_REQUIRED: 'Tìm bài đăng kênh công khai cần tài khoản Telegram Premium.' };
  if (code === 'telegram_error' && rpc) return `${rpcHints[rpc] || messages.telegram_error} (${rpc})`;
  return code === 'flood_wait' ? `Telegram yêu cầu chờ ${number(error?.seconds || 0)} giây (flood_wait).` : messages[code] || String(code || '');
}
export function contentSearchQuota(quota) {
  if (!quota) return '';
  return `<p class="muted">Quota công khai: còn ${number(quota.remains)}/${number(quota.total_daily)} lượt hôm nay (tại lúc kiểm tra trước tìm)${quota.wait_till ? `, đặt lại lúc ${esc(date(quota.wait_till))}` : ''}. Không trả Stars.</p>`;
}
export function contentSearchForm(origin = {}) {
  if (!canAdmin()) return '<p class="muted">Chỉ quản trị viên có thể dùng tài khoản Telegram để tìm. Bạn có thể xem các kết quả đã lưu bên dưới.</p>';
  const id = state.params.get('message') || '';
  return `<form class="section-stack" data-form="content-search" data-db="${esc(state.db)}"><div class="form-grid">${field('content-search-message', 'Tin gốc #ID', textInput('content-search-message', 'message_id', id, 'type="number" min="1" step="1" required'))}${field('content-search-limit', 'Số kết quả mỗi phạm vi', textInput('content-search-limit', 'limit', 50, 'type="number" min="1" max="200" required'))}${field('content-search-query', 'Từ khoá tự chọn', textInput('content-search-query', 'query', '', 'maxlength="200"'))}</div>${origin.text ? `<p class="spread-text">${esc(String(origin.text).slice(0, 240))}</p>` : ''}<fieldset class="analyze-group"><legend>Phạm vi tìm</legend>${check('content-search-joined', 'joined', 'Nhóm/kênh tài khoản đã tham gia', true)}${check('content-search-public', 'public', 'Bài đăng kênh công khai (dùng lượt tìm miễn phí mỗi ngày, không trả Stars)', false)}</fieldset>${check('content-search-save', 'save', 'Lưu các tin khớp vào CSDL', true)}<p class="muted">Telegram tìm theo từ; có thể bỏ sót diễn đạt lại. Nhóm chưa tham gia và nhóm kín ngoài tài khoản không hiển thị. Không đọc tin nhắn riêng, không lưu ID người gửi. Kết quả là đầu mối cần người duyệt. Tin trùng khớp/gần giống được lưu vào Lan truyền và có thể thêm vào Hồ sơ; tin một phần chỉ để đối chiếu.</p><p data-form-error class="field-error" role="alert" hidden></p><button class="btn btn--primary" type="submit">Tìm nơi khác có tin này</button></form>`;
}
export function contentSearchReveal(search, db, hits, quiet = false) {
  if (!search?.id || !list(hits).length) return false;
  const key = `${db}:${search.id}`;
  if (state.revealedSearches.has(key)) return false;
  state.revealedSearches.add(key);
  return !quiet && fxOn();
}
export function contentSearchPhases(job) {
  return ['Tìm trong các nhóm/kênh tài khoản đã tham gia…', ...(list(job?.params?.scopes).includes('public') ? ['Tìm bài đăng kênh công khai…'] : []), 'So khớp nội dung với tin gốc…'];
}
export function contentSearchBusy(job) {
  if (!job || !['queued', 'running', 'cancelling'].includes(job.status)) return '';
  if (!fxOn()) return '<p class="muted" role="status">Đang tìm trên Telegram. Kết quả tự cập nhật khi tác vụ kết thúc.</p>';
  const phases = contentSearchPhases(job);
  const phase = Math.floor(Date.now() / 1400) % phases.length;
  return `<div class="content-search-radar" data-search-phases="${esc(JSON.stringify(phases))}"><div class="content-search-rings" aria-hidden="true">${[0, 600, 1200].map(offset => `<i style="animation-delay:-${(Date.now() + offset) % 1800}ms"></i>`).join('')}<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/></svg></div><p class="muted" aria-hidden="true" data-search-phase>${esc(phases[phase])}</p><p class="sr-only" role="status">Đang tìm trên Telegram. Kết quả tự cập nhật khi tác vụ kết thúc.</p></div>`;
}
export function stopContentSearchEffects() {
  clearTimeout(state.contentSearchPhaseTimer); state.contentSearchPhaseTimer = null;
}
export function mountContentSearchEffects(root, { quiet = false } = {}) {
  stopContentSearchEffects();
  const radar = root?.querySelector?.('[data-search-phases]');
  const status = radar?.querySelector?.('[data-search-phase]');
  if (status && fxOn()) {
    const phases = JSON.parse(radar.dataset.searchPhases);
    const tick = () => {
      if (radar.isConnected === false || !fxOn()) { stopContentSearchEffects(); return; }
      const text = phases[Math.floor(Date.now() / 1400) % phases.length];
      if (status.textContent !== text) status.textContent = text;
      state.contentSearchPhaseTimer = setTimeout(tick, 1400 - Date.now() % 1400);
    };
    tick();
  }
  const context = state.contentSearch;
  if (!root?.querySelector?.('.content-search-table') || !context || context.db !== state.db || state.view !== 'spread' || state.params.get('view') !== 'search') return;
  if (!contentSearchReveal(context.detail?.search, context.db, context.detail?.hits, quiet)) return;
  root.querySelectorAll?.('.content-search-table tbody tr').forEach((row, index) => {
    const delay = Math.min(index, 9) * 60;
    if (index < 10) fxAnimate(row, [{ opacity: 0, transform: 'translateY(8px)' }, { opacity: 1, transform: 'translateY(0)' }], { duration: 320, delay, easing: fxEase('decel') });
    fxAnimate(row.querySelector?.('.content-match-fill'), [{ transform: 'scaleX(0)' }, { transform: 'scaleX(1)' }], { duration: 700, delay, easing: fxEase('decel') });
    if (row.dataset.searchExact === 'true') fxAnimate(row, [{ boxShadow: '0 0 0 0 rgba(103,58,183,0)' }, { boxShadow: '0 0 0 3px rgba(103,58,183,.4)' }, { boxShadow: '0 0 0 8px rgba(103,58,183,0)' }], { duration: 900, delay: delay + 320 });
  });
  root.querySelectorAll?.('[data-search-counts]').forEach(line => {
    if (line.dataset.searchCounts !== String(context.detail.search.id)) return;
    line.querySelectorAll?.('[data-search-count]').forEach(node => { node.innerHTML = fxCountMarkup(Number(node.dataset.searchCount), number); });
    fxCounts(line, number);
  });
}
export function contentSearchHits(hits) {
  if (!list(hits).length) return empty('Chưa có bản sao phù hợp', 'Telegram có thể chưa lập chỉ mục hoặc dùng từ khác. Thử từ khoá tự chọn.');
  return `<div class="table-wrap"><table class="data-table content-search-table"><caption>Các bản sao cần đối chiếu</caption><thead><tr>${['Mức khớp', 'Nguồn', 'Phạm vi', 'Thời gian', 'Người gửi / Chuyển tiếp', 'Nội dung', 'Thao tác'].map(label => `<th scope="col">${label}</th>`).join('')}</tr></thead><tbody>${hits.map(hit => {
    const label = hit.similarity === 'exact' ? 'Trùng khớp' : hit.similarity === 'near' ? 'Gần giống' : `Một phần ${number(Math.round(hit.containment * 100))}%`;
    const percent = hit.similarity === 'exact' ? 100 : Math.round(Math.max(0, Math.min(1, Number(hit.containment) || 0)) * 100);
    const url = externalUrl(hit.url);
    return `<tr data-search-exact="${hit.similarity === 'exact'}"><td data-label="Mức khớp">${badge(label, hit.similarity === 'partial' ? 'warning' : 'blue')}<div class="content-match" role="meter" aria-label="Mức khớp" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}"><span class="content-match-track"><span class="content-match-fill" style="width:${percent}%"></span></span><span>${percent}%</span></div></td><td data-label="Nguồn"><strong>${esc(hit.title)}</strong>${hit.username ? `<div>@${esc(hit.username)}</div>` : ''}<div class="source-meta">${hit.is_broadcast ? 'Kênh' : 'Nhóm'} · ${esc(hit.telegram_id)}</div>${badge(hit.collected_source ? 'Đã thu thập' : 'Chưa thu thập', hit.collected_source ? 'neutral' : 'warning')}</td><td data-label="Phạm vi">${list(hit.scopes).map(scope => scope === 'joined' ? 'Đã tham gia' : 'Kênh công khai').join(' · ')}</td><td data-label="Thời gian">${esc(date(hit.posted_at))}</td><td data-label="Người gửi / Chuyển tiếp">${hit.same_sender ? `${badge('Cùng người gửi', 'blue')}<span class="source-meta">${hit.same_sender_basis === 'telegram_id' ? 'cùng tài khoản' : 'trùng tên hiển thị'}</span>` : ''}${hit.is_forward ? badge('Chuyển tiếp') : ''}</td><td data-label="Nội dung">${esc(String(hit.snippet || '').slice(0, 280))}</td><td data-label="Thao tác"><div class="section-stack">${url ? `<a class="btn btn--secondary" href="${esc(url)}" target="_blank" rel="noopener noreferrer">Mở trên Telegram</a>` : ''}${hit.saved ? button('Xem tin đã lưu', 'message', `data-id="${esc(hit.saved_message_row_id)}"`) : ''}${button('Thu thập nguồn này', 'content-search-collect', `data-id="${esc(hit.id)}"`)}</div></td></tr>`;
  }).join('')}</tbody></table></div>`;
}
export async function renderContentSearch(signal, filters) {
  const db = state.db;
  const message = state.params.get('message') || '';
  const data = await api(`spread/searches?${new URLSearchParams(message ? { message_id: message, limit: '20' } : { limit: '20' })}`, { signal });
  // A pre-v12 database has no search tables yet; the first search job upgrades it.
  const legacy = !data.supported;
  const upgrade = legacy ? `<p class="muted">Database chưa có bảng kết quả tìm nội dung (trước v12). ${canAdmin() ? 'Lượt tìm đầu tiên sẽ tự nâng cấp database.' : 'Quản trị viên chạy lượt tìm đầu tiên hoặc CLI db stats để nâng cấp.'}</p>` : '';
  let origin = {};
  if (/^[1-9][0-9]*$/.test(message)) origin = (await api(`messages/${message}`, { signal })).message || {};
  const selected = legacy ? '' : state.params.get('search') || data.searches?.[0]?.id;
  const detail = selected ? await api(`spread/searches/${encodeURIComponent(selected)}`, { signal }) : { hits: [] };
  if (!signal?.aborted && db === state.db) state.contentSearch = { db, data, detail };
  const latestPublic = list(data.searches).find(item => item.public_quota);
  const recent = list(data.searches).map(item => `<li>${button(`#${item.id} · ${CONTENT_SEARCH_STATUS[item.status] || item.status} · ${date(item.created_at)}`, 'content-search-select', `data-id="${esc(item.id)}" data-message="${esc(item.message_row_id)}"`)}<span class="muted" data-search-counts="${esc(item.id)}"> <span data-search-count="${Number(item.exact_count) || 0}">${number(item.exact_count)}</span> trùng khớp · <span data-search-count="${Number(item.near_count) || 0}">${number(item.near_count)}</span> gần giống · <span data-search-count="${Number(item.partial_count) || 0}">${number(item.partial_count)}</span> một phần</span>${item.error_code ? `<p class="muted">${esc(contentSearchError(item.error_code))}</p>` : ''}</li>`).join('');
  const search = detail.search;
  const errors = search ? Object.values(search.stats?.errors || {}).map(error => `<p class="muted">${esc(contentSearchError(error))}</p>`).join('') : '';
  const busy = state.jobs.find(job => job.kind === 'content_search' && job.params?.db === db && ['queued', 'running', 'cancelling'].includes(job.status) && (!message || String(job.params?.message_id) === message));
  return `<div class="section-stack">${panel('Tìm ngoài nguồn đã thu thập', '', filters + upgrade + contentSearchForm(origin))}${panel('Các lượt tìm gần đây', '', `${contentSearchBusy(busy)}${contentSearchQuota(latestPublic?.public_quota)}${recent ? `<ul class="section-stack">${recent}</ul>` : '<p class="muted">Chưa có lượt tìm.</p>'}`)}${panel(search ? `Kết quả lượt #${search.id} · ${CONTENT_SEARCH_STATUS[search.status] || search.status}` : 'Kết quả', '', `${errors}${search?.queries ? `<p class="muted">Từ khoá: ${esc(search.queries.join(' · '))}</p>` : ''}${contentSearchQuota(search?.public_quota)}${contentSearchHits(detail.hits)}`)}</div>`;
}
export async function contentSearchAction(action, target) {
  if (!action.startsWith('content-search-')) return false;
  if (action === 'content-search-open') {
    if (!canAdmin()) return true;
    ++state.drawerRevision;
    fxCloseDialog($('#drawer'));
    await navigate('spread', { view: 'search', message: target.dataset.id });
  } else if (action === 'content-search-select') {
    await navigate('spread', { view: 'search', message: target.dataset.message, search: target.dataset.id });
  } else if (action === 'content-search-collect' && canAdmin()) {
    const context = state.contentSearch;
    if (!context || context.db !== state.db || state.view !== 'spread') return true;
    const hit = list(context.detail?.hits).find(item => String(item.id) === target.dataset.id);
    if (!hit) return true;
    const handle = hit.username ? `@${hit.username}` : hit.peer_type === 'channel' ? String(-1000000000000 - Number(hit.telegram_id)) : String(-Number(hit.telegram_id));
    if (hit.entity_id) openSourceCollect(handle, hit.title || handle, target);
    else {
      await navigate('collection', { tab: 'selected', source: handle });
    }
  }
  return true;
}
export async function submitContentSearch(form, values) {
  if (form.dataset.form !== 'content-search') return false;
  if (!canAdmin()) return true;
  if (form.dataset.db !== state.db) { formError(form, 'Database đã thay đổi. Mở lại tin gốc.'); return true; }
  const scopes = ['joined', 'public'].filter(scope => values[scope] === true);
  if (!scopes.length) { formError(form, 'Chọn ít nhất một phạm vi tìm.'); return true; }
  const params = { message_id: Number(values.message_id), scopes, limit: Number(values.limit), save: values.save === true };
  if (!Number.isSafeInteger(params.message_id) || params.message_id < 1 || !Number.isInteger(params.limit) || params.limit < 1 || params.limit > 200) { formError(form, 'Nhập ID tin hợp lệ và số kết quả từ 1 đến 200.'); return true; }
  if (String(values.query || '').trim()) params.query = String(values.query).trim();
  if (params.query?.length > 200) { formError(form, 'Từ khoá tối đa 200 ký tự.'); return true; }
  if (scopes.includes('public')) {
    if (!window.confirm('Tìm bài đăng kênh công khai sẽ dùng lượt tìm miễn phí mỗi ngày của tài khoản Telegram. Không trả Stars. Đồng ý dùng lượt tìm?')) return true;
    params.public_consent = true;
  }
  form.dataset.busy = 'true';
  const submit = $('button[type="submit"]', form);
  if (submit) submit.disabled = true;
  try {
    const job = await postJob('content_search', params);
    state.contentSearchJob = { id: job.id, db: state.db, message: params.message_id };
    toast('Đã tiếp nhận tìm kiếm. Kết quả tự cập nhật khi hoàn tất.');
    await navigate('spread', { view: 'search', message: params.message_id });
    schedulePoll();
  } catch (error) { formError(form, error.message); }
  finally { delete form.dataset.busy; if (submit) submit.disabled = false; }
  return true;
}
