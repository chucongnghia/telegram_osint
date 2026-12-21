import { fxAnimate, fxBadge, fxOn } from './fx.js';
import { $, $$, JOB_NAMES, STATUS_NAMES, button, date, empty, esc, info, list, number, panel, pretty, state, toast } from './common.js';
import { ApiError, api } from './api.js';
import { loadLinkedGroupResults, loadSimilarResults, loadSourceResults } from './collection.js';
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
    case 'forward_origins':
      return { view: 'spread', params: { view: 'graph' }, label: 'Xem đồ thị chuyển tiếp' };
    case 'content_search':
      return { view: 'spread', params: { view: 'search', message: params.message_id }, label: 'Xem nơi có cùng tin' };
    case 'author_messages':
      return { view: 'messages', params: { author: params.author_user }, label: 'Xem tin đã tìm' };
    case 'linked_groups':
    case 'similar_channels':
      return { view: 'collection', params: {}, label: 'Xem nguồn tìm được' };
    case 'search': {
      const keyword = String(params.keyword || '').trim();
      return { view: 'collection', params: keyword ? { highlight: keyword } : {}, label: 'Xem nguồn tìm được' };
    }
    case 'lookup': {
      const query = firstChannel(params.username);
      return { view: 'profiles', params: query ? { query, highlight: query } : {}, label: 'Xem hồ sơ đã tra' };
    }
    case 'download':
      return params.library === 'image'
        ? { view: 'image', params: { tab: 'library' }, label: 'Xem ảnh đã tải' }
        : { view: 'video', params: { tab: 'library' }, label: 'Xem media đã tải' };
    case 'message_extract':
      return { view: 'messages', params: { ids: params.message_id }, label: 'Xem các phần của tin' };
    case 'image_reanalyze_failed':
    case 'image_reanalyze':
    case 'image_analyze':
    case 'image_translate':
    case 'image_classify': {
      const analysis = job.kind === 'image_reanalyze' ? {} : params.image_id ? { analysis: params.image_id } : {};
      return { view: 'image', params: { ...analysis, tab: 'results' }, label: 'Xem kết quả ảnh' };
    }
    case 'video_analyze':
    case 'video_translate':
    case 'video_classify': {
      const id = params.video_id || params.analysis_id;
      const analysis = id ? { analysis: id } : {};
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
  if (Array.isArray(params.message_ids) && params.message_ids.length) add('tin', params.message_ids.length === 1 ? `#${params.message_ids[0]}` : `${params.message_ids.length} tin`);
  if (params.jev) add('Jev', params.jev_limit ? `tối đa ${params.jev_limit}` : 'bật');
  if (params.ocr) add('OCR', 'bật');
  if (params.vision) add('thị giác', 'bật');
  for (const [key, value] of Object.entries(params)) {
    if (skip.has(key) || parts.length >= 4) break;
    if (['channels', 'username', 'keyword', 'path', 'url', 'limit', 'since', 'until', 'cycles', 'minutes', 'analysis_id', 'image_id', 'message_id', 'message_ids', 'run_id', 'jev', 'jev_limit', 'ocr', 'vision'].includes(key)) continue;
    const text = typeof value === 'object' && value !== null ? JSON.stringify(value) : String(value);
    if (text && text !== 'false') parts.push(`${key}: ${text}`);
  }
  const joined = parts.join(' · ') || '—';
  return joined.length > 120 ? `${joined.slice(0, 117)}…` : joined;
}
export function jobDetail(job) {
  const detail = state.expandedJobs.get(String(job.id)) || {};
  const logs = detail.logs;
  const logText = Array.isArray(logs) ? logs.map((line) => typeof line === 'string' ? line : pretty(line)).join('\n') : (logs || 'Chưa có nhật ký được ghi nhận.');
  return `<div id="job-log-${esc(job.id)}" class="job-log-panel"><div class="meta-list"><span>Tạo: ${esc(date(job.created_at))}</span><span>Bắt đầu: ${esc(date(job.started_at))}</span><span>Kết thúc: ${esc(date(job.ended_at))}</span><span>Mã thoát: ${job.exit_code === undefined || job.exit_code === null ? '—' : esc(job.exit_code)}</span>${job.params?.db ? `<span>CSDL: ${esc(job.params.db)}</span>` : ''}</div><h3 class="section-heading">Tham số</h3><pre class="detail-text">${esc(pretty(detail.params || job.params || {}))}</pre><h3 class="section-heading">Nhật ký tiến trình</h3><pre class="job-log" tabindex="0">${esc(logText)}</pre></div>`;
}
export function jobPhase(job) {
  if (['running', 'cancelling'].includes(job.status)) return 'run';
  if (activeJob(job)) return 'queued';
  if (['succeeded', 'success', 'completed', 'done'].includes(job.status)) return 'done';
  if (['failed', 'error'].includes(job.status)) return 'failed';
  return 'stopped';
}
function jobSubject(job) {
  const params = job.params && typeof job.params === 'object' ? job.params : {};
  if (job.kind === 'author_messages') return String(params.author_user || '').trim();
  const channel = firstChannel(params.channels) || String(params.username || '').trim().replace(/^@/, '');
  if (channel) return `@${channel}`;
  if (typeof params.keyword === 'string' && params.keyword.trim()) return `“${params.keyword.trim().slice(0, 40)}”`;
  if (params.message_id) return `#${params.message_id}`;
  return '';
}
export function jobDuration(job, now = Date.now()) {
  const start = Date.parse(job.started_at || ''), end = job.ended_at ? Date.parse(job.ended_at) : now;
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return '';
  const seconds = Math.round((end - start) / 1000);
  if (seconds < 60) return `${seconds} giây`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} phút ${seconds % 60} giây`;
  return `${Math.floor(seconds / 3600)} giờ ${Math.floor(seconds % 3600 / 60)} phút`;
}
function jobNote(job, phase) {
  const took = jobDuration(job);
  const status = STATUS_NAMES[job.status] || job.status || 'Không rõ';
  const head = phase === 'run' ? `${job.status === 'cancelling' ? 'Đang dừng' : 'Đang chạy'}${took ? ` ${took}` : ''}`
    : phase === 'queued' ? `Đang chờ · tạo ${date(job.created_at)}`
    : phase === 'done' ? `Xong ${date(job.ended_at)}${took ? ` · chạy ${took}` : ''}`
    : phase === 'failed' ? `${status}${job.exit_code === undefined || job.exit_code === null ? '' : ` · mã thoát ${job.exit_code}`} · ${date(job.ended_at || job.created_at)}`
    : `${status} · ${date(job.ended_at || job.created_at)}`;
  const params = jobParamsShort(job);
  return params === '—' ? head : `${head} · ${params}`;
}
const JOB_ICONS = {
  done: '<svg class="job-item-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="m4 12 5 5L20 6"/></svg>',
  failed: '<svg class="job-item-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg>',
};
function jobItem(job) {
  const id = String(job.id), phase = jobPhase(job), opened = state.expandedJobs.has(id), target = jobResultTarget(job);
  const name = JOB_NAMES[job.kind] || job.kind || 'Tác vụ', subject = jobSubject(job);
  // Rebuilt every poll: a negative delay keeps the stripes and dot moving continuously.
  const sync = (...periods) => `animation-delay:${periods.map(period => `-${Date.now() % period}ms`).join(',')}`;
  return `<article class="job-item is-${phase}" data-job-id="${esc(id)}">
    <div class="job-item-head"><span class="job-item-dot" aria-hidden="true" style="${sync(1200)}"></span><h2 class="job-item-title"><span class="job-item-id">#${esc(id.slice(0, 8))}</span> · ${esc(name)}${subject ? ` ${esc(subject)}` : ''}</h2><span class="job-item-state" data-fx-job-status>${JOB_ICONS[phase] || ''}${esc(STATUS_NAMES[job.status] || job.status || '—')}</span></div>
    <div class="job-item-bar" aria-hidden="true"><i style="${sync(1800, 700)}"></i></div>
    <p class="job-item-note">${esc(jobNote(job, phase))}</p>
    <div class="job-item-actions">${button(opened ? 'Ẩn chi tiết' : 'Xem chi tiết', 'job-log', `data-id="${esc(id)}" aria-expanded="${opened}" aria-controls="job-log-${esc(id)}"`)}${target ? button(target.label, 'job-result', `data-id="${esc(id)}"`) : ''}${activeJob(job) ? button('Dừng tác vụ', 'cancel-job', `data-id="${esc(id)}"`) : ''}</div>
    ${opened ? jobDetail(job) : ''}
  </article>`;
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
  return `<div class="section-stack">${info(running ? `${running} tác vụ đang chờ hoặc đang chạy. Cập nhật mỗi 2 giây khi tab đang hiển thị.` : 'Không có tác vụ đang chạy. Trạng thái và mã thoát dưới đây là kết quả từ máy chủ.')}<section class="job-list" aria-label="Lịch sử tác vụ · ${number(state.jobs.length)} tác vụ gần đây">${state.jobs.map(jobItem).join('')}</section></div>`;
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
    const previousActive = new Set(state.jobs.filter(activeJob).map(job => String(job.id)));
    const finished = updateJobs(list(data.items));
    // Origin metadata only affects the graph in its own database. The usual
    // refresh below handles completion once without navigating or clearing filters.
    const finishedJobs = state.jobs.filter(job => previousActive.has(String(job.id)) && !activeJob(job));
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
    if (state.similarJobId) {
      const similarJob = state.jobs.find((job) => String(job.id) === String(state.similarJobId));
      if (similarJob && !activeJob(similarJob)) {
        state.similarJobId = '';
        if (['success', 'succeeded', 'completed', 'done'].includes(similarJob.status)) {
          await loadSimilarResults();
        } else {
          toast(`Tìm kênh tương tự không hoàn tất: ${STATUS_NAMES[similarJob.status] || similarJob.status}`, true);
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
    } else if (revision === state.revision && finishedJobs.some(job => job.kind !== 'forward_origins'
      || (job.params?.db === state.db && state.view === 'spread' && state.params.get('view') === 'graph')) && ['overview', 'messages', 'sources', 'video', 'image', 'profiles', 'spread'].includes(state.view)) {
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
export function fxJobEffects(root) {
  if (!state.fxJobPending?.size) return;
  for (const [fxId, fxStatus] of state.fxJobPending) {
    state.fxJobPending.delete(fxId);
    if (!fxOn()) continue;
    const fxCard = [...(root?.querySelectorAll?.('[data-job-id]') || [])].find(el => String(el.dataset.jobId) === fxId);
    if (!fxCard?.animate) continue;
    const fxColor = fxStatus === 'succeeded' ? '24,128,56' : '217,48,37';
    // The card was just rebuilt already finished: grow the bar from where a run usually is, then draw the mark.
    fxAnimate(fxCard.querySelector?.('.job-item-bar i'), [{ transform: 'scaleX(.45)' }, { transform: 'scaleX(1)' }], { duration: 420, easing: 'cubic-bezier(.05,.7,.1,1)' });
    fxAnimate(fxCard, [{ boxShadow: `0 0 0 0 rgba(${fxColor},.45)` }, { boxShadow: `0 0 0 12px rgba(${fxColor},0)` }], { duration: 900, delay: 200, easing: 'ease-out' });
    const fxPath = fxCard.querySelector?.('[data-fx-job-status] path');
    if (fxPath) fxAnimate(fxPath, [{ strokeDashoffset: 30 }, { strokeDashoffset: 0 }], { duration: 450, delay: 260, easing: 'cubic-bezier(.05,.7,.1,1)' });
  }
}
