import { fxAnimate, fxBadge, fxDone, fxOn } from './fx.js';
import { $, $$, JOB_NAMES, STATUS_NAMES, button, date, empty, esc, info, list, number, panel, pretty, state, statusBadge, toast } from './common.js';
import { ApiError, api } from './api.js';
import { loadLinkedGroupResults, loadSourceResults } from './collection.js';
import { loadView, navigate } from '../app.js';

export function activeJob(job) { return ['queued', 'pending', 'running', 'cancelling'].includes(job.status); }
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
    case 'content_search':
      return { view: 'spread', params: { view: 'search', message: params.message_id }, label: 'Xem nơi có cùng tin' };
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
    case 'image_reanalyze_failed':
    case 'image_reanalyze':
    case 'image_analyze':
    case 'image_classify': {
      const analysis = job.kind === 'image_reanalyze' ? {} : params.image_id ? { analysis: params.image_id } : {};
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
  return `<article class="job-card" data-job-id="${esc(job.id)}">${fxJobStrip(job)}<div class="panel-header"><div><h2 class="panel-title">${esc(JOB_NAMES[job.kind] || job.kind || 'Tác vụ')} <span class="source-meta">#${esc(job.id)}</span></h2><p class="panel-subtitle">${esc(date(job.created_at))}${job.params?.db ? ` · ${esc(job.params.db)}` : ''}</p></div>${fxJobStatus(job)}</div><div class="panel-body"><div class="meta-list"><span>Bắt đầu: ${esc(date(job.started_at))}</span><span>Kết thúc: ${esc(date(job.ended_at))}</span><span>Mã thoát: ${job.exit_code === undefined || job.exit_code === null ? '—' : esc(job.exit_code)}</span></div><div class="quick-actions">${jobResultTarget(job) ? button(jobResultTarget(job).label, 'job-result', `data-id="${esc(job.id)}"`) : ''}${button('Ẩn chi tiết', 'job-log', `data-id="${esc(job.id)}" aria-expanded="true" aria-controls="job-log-${esc(job.id)}"`)}${activeJob(job) ? button('Dừng tác vụ', 'cancel-job', `data-id="${esc(job.id)}"`) : ''}</div><div id="job-log-${esc(job.id)}" class="job-log-panel"><h3 class="section-heading">Tham số</h3><pre class="detail-text">${esc(pretty(detail.params || job.params || {}))}</pre><h3 class="section-heading">Nhật ký tiến trình</h3><pre class="job-log" tabindex="0">${esc(logText)}</pre></div></div></article>`;
}
export async function renderJobs(signal) {
  const data = await api('jobs', { signal, db: false });
  updateJobs(list(data.items));
  return jobsMarkup();
}
export function jobsMarkup() {
  const running = state.jobs.filter(activeJob).length;
  if (!state.jobs.length) {
    return `<div class="section-stack">${info(running ? `${running} tác vụ đang chờ hoặc đang chạy.` : 'Không có tác vụ đang chạy.')}${panel('Lịch sử tác vụ', '', empty('Chưa có tác vụ', 'Bắt đầu một lần thu thập hoặc phân loại để xem tiến trình tại đây.', button('Thu thập dữ liệu', 'collect')))}</div>`;
  }
  const rows = state.jobs.map((job) => {
    const target = jobResultTarget(job);
    const opened = state.expandedJobs.has(String(job.id));
    return `<tr data-job-id="${esc(job.id)}">
      <td data-label="Tác vụ" class="fx-job-cell">${fxJobStrip(job)}<div class="source-name">${esc(JOB_NAMES[job.kind] || job.kind || 'Tác vụ')}</div><div class="source-meta">#${esc(String(job.id).slice(0, 8))}</div></td>
      <td data-label="Thời gian"><div>${esc(date(job.created_at))}</div><div class="source-meta">${fxJobStatus(job)}</div></td>
      <td data-label="Tham số" class="job-params">${esc(jobParamsShort(job))}</td>
      <td data-label="Chi tiết">${button(opened ? 'Ẩn chi tiết' : 'Xem chi tiết', 'job-log', `data-id="${esc(job.id)}" aria-expanded="${opened}" aria-controls="job-log-${esc(job.id)}"`)}</td>
      <td data-label="Điều hướng">${target ? button('Điều hướng', 'job-result', `data-id="${esc(job.id)}"`) : '<span class="muted">—</span>'}</td>
    </tr>`;
  }).join('');
  const openedJobs = state.jobs.filter((job) => state.expandedJobs.has(String(job.id)));
  return `<div class="section-stack">${info(running ? `${running} tác vụ đang chờ hoặc đang chạy. Cập nhật mỗi 2 giây khi tab đang hiển thị.` : 'Không có tác vụ đang chạy. Trạng thái và mã thoát dưới đây là kết quả từ máy chủ.')}${panel('Lịch sử tác vụ', `${number(state.jobs.length)} tác vụ gần đây`, `<div class="table-wrap"><table class="data-table jobs-table"><thead><tr><th scope="col">Tác vụ</th><th scope="col">Thời gian</th><th scope="col">Tham số</th><th scope="col">Chi tiết</th><th scope="col">Điều hướng</th></tr></thead><tbody>${rows}</tbody></table></div>`)}${openedJobs.map(jobDetail).join('')}</div>`;
}
export function updateJobs(jobs) {
  const previous = new Map(state.jobs.map((job) => [String(job.id), job.status]));
  const fxTransitions = fxJobTransitions(previous, jobs);
  state.fxJobFlashed ||= new Set();
  state.fxJobPending ||= new Map();
  for (const job of fxTransitions) {
    const fxId = String(job.id);
    if (!state.fxJobFlashed.has(fxId) && state.view === 'jobs') state.fxJobPending.set(fxId, job.status);
    state.fxJobFlashed.add(fxId);
  }
  state.jobs = jobs;
  const fxCounter = $('#job-count');
  if (fxCounter) {
    const fxRunning = jobs.filter(activeJob).length;
    fxCounter.textContent = number(fxRunning); fxCounter.hidden = !fxRunning;
    fxBadge(fxCounter, fxRunning);
  }
  const finished = jobs.filter((job) => previous.has(String(job.id)) && ['queued', 'pending', 'running', 'cancelling'].includes(previous.get(String(job.id))) && !activeJob(job));
  for (const job of finished) {
    if (job.kind !== 'content_search') {
      toast(`${JOB_NAMES[job.kind] || 'Tác vụ'} #${job.id}: ${STATUS_NAMES[job.status] || job.status}`, ['failed', 'error'].includes(job.status));
    }
  }
  return finished.length > 0;
}
async function contentSearchFinishedToast(job) {
  // Jobs do not carry the saved search ID. Resolve it once at completion so a
  // later click still opens this result, even after another search has run.
  let search;
  try {
    const params = new URLSearchParams({ db: job.params?.db || state.db, message_id: String(job.params?.message_id), limit: '20' });
    const data = await api(`spread/searches?${params}`, { db: false });
    const started = Date.parse(job.started_at || job.created_at);
    const ended = Date.parse(job.ended_at);
    search = list(data.searches).find(item => {
      const created = Date.parse(item.created_at);
      return (!Number.isFinite(started) || created >= started - 1000) && (!Number.isFinite(ended) || created <= ended + 1000);
    });
  } catch { /* Completion still gets a status toast if saved results are unavailable. */ }
  const searchId = search?.id;
  const looking = state.db === job.params?.db && state.view === 'spread' && state.params.get('view') === 'search'
    && (state.params.get('search') ? String(state.params.get('search')) === String(searchId) :
      String(state.params.get('message') || state.contentSearch?.detail?.search?.message_row_id) === String(job.params?.message_id));
  const destination = jobResultTarget(job);
  const options = looking ? {} : { action: 'Xem kết quả', onAction: async () => {
    state.db = job.params?.db || state.db;
    await navigate(destination.view, { ...destination.params, ...(searchId ? { search: searchId } : {}) });
  } };
  const summary = search ? `${number(search.exact_count)} trùng khớp · ${number(search.near_count)} gần giống · ${number(search.partial_count)} một phần` : `${STATUS_NAMES[job.status] || job.status} · tin #${job.params?.message_id || ''}`;
  toast(`Tìm xong: ${summary}`, ['failed', 'error'].includes(job.status), options);
}
export function stopPoll() { clearTimeout(state.pollTimer); state.pollTimer = null; }
export function schedulePoll() {
  stopPoll();
  if (document.hidden || !state.jobs.some(activeJob) || state.polling) return;
  state.pollTimer = setTimeout(pollJobs, 2000);
}
export async function pollJobs() {
  state.pollTimer = null;
  if (document.hidden || state.polling) return;
  state.polling = true;
  const revision = state.revision;
  try {
    const data = await api('jobs', { db: false });
    const previousSearchJobs = new Set(state.jobs.filter(job => job.kind === 'content_search' && activeJob(job)).map(job => String(job.id)));
    const finished = updateJobs(list(data.items));
    for (const job of state.jobs.filter(job => previousSearchJobs.has(String(job.id)) && !activeJob(job))) await contentSearchFinishedToast(job);
    if (state.contentSearchJob) {
      const context = state.contentSearchJob;
      const contentJob = state.jobs.find(job => String(job.id) === String(context.id));
      if (contentJob && !activeJob(contentJob)) {
        state.contentSearchJob = null;
        if (state.db === context.db && state.view === 'spread' && state.params.get('view') === 'search' && String(state.params.get('message')) === String(context.message)) {
          state.params.delete('search');
          window.history.replaceState(null, '', `#spread?${state.params}`);
          await loadView({ quiet: true });
        }
      }
    }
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
      fxJobEffects($('#view-root'));
      if (focusAction) $$('[data-action]', $('#view-root')).find((node) => node.dataset.action === focusAction && node.dataset.id === focusId)?.focus({ preventScroll: true });
    } else if (finished && revision === state.revision && ['overview', 'messages', 'sources', 'video', 'image', 'profiles', 'spread'].includes(state.view)) {
      await loadView({ quiet: true });
    }
  } catch (error) { toast(`Không cập nhật được tác vụ: ${error.message}`, true); }
  finally { state.polling = false; schedulePoll(); }
}
export function confirmJob(kind, params) {
  const retry = ['image_reanalyze', 'image_reanalyze_failed'].includes(kind);
  const costs = retry || params.jev || ['classify', 'video_classify', 'image_classify'].includes(kind) || (kind === 'video_analyze' && params.vision) || (kind === 'image_analyze' && params.vision);
  let budget = '';
  if (params.jev) budget = `\nNgân sách Jev: tối đa ${params.jev_limit} yêu cầu.`;
  if (kind === 'classify') budget = `\nNgân sách: tối đa ${params.limit} yêu cầu Jev.`;
  if (['video_classify', 'image_classify'].includes(kind)) budget = '\nNgân sách: 1 yêu cầu Jev.';
  if (kind === 'video_analyze' && params.vision) budget = `\nLấy khung mỗi ${params.interval} giây; mỗi khung là một yêu cầu thị giác.`;
  if (kind === 'image_analyze' && params.vision) budget = '\nNgân sách thị giác: 1 ảnh.';
  if (retry) budget = `\nGửi tối đa ${params.limit || 1} ảnh tới nhà cung cấp thị giác; mỗi ảnh có thể thử tối đa 3 lần và phát sinh chi phí.`;
  const network = ['collect', 'watch', 'lookup', 'search', 'download'].includes(kind);
  if (!costs && !network && kind !== 'db_backup') return true;
  return window.confirm(`${JOB_NAMES[kind] || 'Bắt đầu tác vụ'}?\n${kind === 'db_backup' ? 'Máy chủ sẽ tạo một file sao lưu mới của cơ sở dữ liệu đang chọn.' : network ? 'Tác vụ sẽ truy cập mạng và ghi kết quả vào dữ liệu cục bộ.' : 'Nội dung đã lưu sẽ được gửi đến nhà cung cấp mô hình.'}${costs ? ['video_analyze', 'image_analyze'].includes(kind) ? '\nẢnh hoặc khung hình sẽ được gửi tới endpoint thị giác đã cấu hình (có thể ở xa) và có thể phát sinh chi phí.' : '\nNội dung có thể được gửi đến mô hình bên ngoài và có thể phát sinh chi phí.' : ''}${budget}\nChỉ tiếp tục nếu bạn có quyền xử lý dữ liệu này.`);
}
export async function postJob(kind, params) {
  const response = await api('jobs', { method: 'POST', db: false, body: { kind, db: state.db, params } });
  if (!response.job?.id) throw new ApiError('Máy chủ chưa xác nhận mã tác vụ. Hãy kiểm tra danh sách tác vụ trước khi gửi lại.', 0, 'missing_job');
  updateJobs([response.job, ...state.jobs.filter((job) => String(job.id) !== String(response.job.id))]);
  return response.job;
}
export async function createJob(kind, params) {
  const job = await postJob(kind, params);
  toast(`Đã tiếp nhận tác vụ #${job.id}. Kết quả chỉ có sau khi tiến trình hoàn tất.`, false, { action: 'Xem tác vụ', onAction: () => navigate('jobs') });
  await navigate('jobs');
  schedulePoll();
}

// Pure: callers own both the previous snapshot and once-per-job flash bookkeeping.
export function fxJobTransitions(previous, jobs) {
  return jobs.filter(job => ['queued', 'pending', 'running', 'cancelling'].includes(previous.get(String(job.id))) && ['succeeded', 'failed'].includes(job.status));
}
function fxJobStrip(job) {
  if (!activeJob(job) || !fxOn('minimal')) return '';
  return `<span class="fx-job-strip" aria-hidden="true" style="animation-delay:-${Date.now() % 1200}ms"></span>`;
}
function fxJobStatus(job) {
  return `<span data-fx-job-status>${activeJob(job) && fxOn('minimal') ? `<span class="fx-job-dot" aria-hidden="true" style="animation-delay:-${Date.now() % 1600}ms"></span>` : ''}${statusBadge(job.status)}</span>`;
}
export function fxJobEffects(root) {
  if (!state.fxJobPending?.size) return;
  for (const [fxId, fxStatus] of state.fxJobPending) {
    state.fxJobPending.delete(fxId);
    if (!fxOn()) continue;
    const fxNodes = [...(root?.querySelectorAll?.('[data-job-id]') || [])].filter(el => String(el.dataset.jobId) === fxId);
    const fxCard = fxNodes.find(el => el.tagName === 'ARTICLE') || fxNodes[0]?.querySelector?.('.fx-job-cell');
    if (!fxCard?.animate) continue;
    const fxColor = fxStatus === 'succeeded' ? '24,128,56' : '197,34,31';
    fxAnimate(fxCard, [{ boxShadow: `0 0 0 0 rgba(${fxColor},0)` }, { boxShadow: `0 0 0 3px rgba(${fxColor},.65)` }, { boxShadow: `0 0 0 9px rgba(${fxColor},0)` }], { duration: 650 });
    if (fxStatus === 'succeeded') {
      const fxHost = (fxNodes.find(el => el.tagName === 'ARTICLE') || fxNodes[0])?.querySelector?.('[data-fx-job-status]');
      if (!fxHost || !document.createElement) continue;
      const fxCheck = document.createElement('span');
      fxCheck.className = 'fx-job-check'; fxCheck.setAttribute('aria-hidden', 'true');
      fxCheck.innerHTML = '<svg viewBox="0 0 24 24"><path d="m4 12 5 5L20 6"/></svg>';
      fxHost.appendChild(fxCheck);
      const fxPath = fxCheck.querySelector?.('path');
      if (fxPath?.animate) {
        const fxDraw = fxAnimate(fxPath, [{ strokeDashoffset: 30 }, { strokeDashoffset: 0 }], { duration: 500 });
        fxDone(fxDraw).then(() => fxCheck.remove());
      } else fxCheck.remove();
    }
  }
}
