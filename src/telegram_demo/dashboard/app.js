import { installPalette } from './js/palette.js';
import { fxCharts, fxCounts, fxTabs, fxAnimate, fxDone, fxEase, fxEnter, fxInstall, fxNavPill, fxSetLevel, fxSkeleton, fxTime } from './js/fx.js';
import { contentSearchAction, mountContentSearchEffects, stopContentSearchEffects } from './js/content_search.js';
import { mountSpreadGraph, renderSpread, spreadAction, stopSpreadGraph } from './js/spread.js';
import { healthAction } from './js/health.js';
import { caseAction, renderCases } from './js/cases.js';
import { accountAction, renderIdentity } from './js/accounts.js';
import { actionAllowed, applyPermissions } from './js/common.js';
import { handleReviewKeydown, openReview, refreshReviewBadge, rememberReviewer, renderReviews, reviewFilter } from './js/reviews.js';
import { $, $$, VIEWS, WORKSPACE_TABS, button, connection, esc, info, list, number, panel, state, toast } from './js/common.js';
import { api } from './js/api.js';
import { fxJobEffects, activeJob, confirmJob, createJob, jobResultTarget, jobsMarkup, pollJobs, postJob, renderJobs, schedulePoll, stopPoll, updateJobs } from './js/jobs.js';
import { activateCollectionTab, activateWorkspaceTab, handleWorkspaceTabKeydown, rememberCollectionDrafts, rememberMediaDrafts, restoreCollectionDrafts, restoreMediaDrafts, workspaceTab } from './js/workspace.js';
import { changeWatchState, closeWatchCreate, openWatchCreate, pollWatches, stopWatchPoll, watchViewVisible } from './js/watches.js';
import { renderOverview, renderProfiles, renderSettings, updateOverviewChart } from './js/views.js';
import { classifyMessageParams, classifySelectedMessages, clearMessageSelection, closeDrawer, deleteSelectedMessages, openMessage, openSelectedMedia, renderMessages, selectAllMessages, toggleMessageSelection } from './js/messages.js';
import { addCollectSources, applyCollectLimit, closeSourceCollect, openSourceCollect, renderCollection, renderSources, setCollectSourceLimit, sourceCollectForm, startSelectedCollection, EXTERNAL_SEARCH } from './js/collection.js';
import { translateAnalysis, retryImageAnalysis, changeMediaLibrarySource, mediaLibrary, mountMediaThumbnails, stopMediaThumbnails, closeAnalyzeBatch, openAnalyzeBatch, openMessageAnalysis, renderImage, renderVideo, syncAnalyzeBatch } from './js/media.js';
import { submitForm, syncFormOptions, syncVisionForm } from './js/forms.js';
export { icon } from './js/common.js';
export { collectRangeParams } from './js/collection.js';
export { mediaDefaults, saveMediaDefaults } from './js/media.js';
export { jobResultTarget } from './js/jobs.js';

function route() {
  const raw = location.hash.replace(/^#\/?/, '');
  const [name, query = ''] = raw.split('?');
  if (name === 'classify') {
    window.history.replaceState(null, '', '#messages?label=unclassified');
    return { view: 'messages', params: new URLSearchParams({ label: 'unclassified' }) };
  }
  return { view: Object.hasOwn(VIEWS, name) ? name : 'overview', params: new URLSearchParams(query) };
}
export async function navigate(view = 'overview', params = {}) {
  if (view === 'classify') { view = 'messages'; params = { label: 'unclassified' }; }
  if (!Object.hasOwn(VIEWS, view)) view = 'overview';
  const query = new URLSearchParams(params).toString();
  const hash = `#${view}${query ? `?${query}` : ''}`;
  if (location.hash === hash) return loadView();
  location.hash = hash;
}
function setHeader(instant = false) {
  const [title, description] = VIEWS[state.view];
  if ($('#page-title')) $('#page-title').textContent = title;
  if ($('#page-description')) $('#page-description').textContent = description;
  document.title = `${title} · Telegram OSINT System`;
  $$('[data-view]').forEach((node) => {
    const active = node.dataset.view === state.view;
    node.classList.toggle('active', active);
    if (active) node.setAttribute('aria-current', 'page'); else node.removeAttribute('aria-current');
  });
  fxNavPill(instant);
  const action = $('#page-action');
  if (action) {
    action.hidden = state.view !== 'overview';
    action.textContent = 'Thu thập dữ liệu';
    action.dataset.action = 'collect';
  }
  document.body.classList.remove('nav-open');
  $('#mobile-menu')?.setAttribute('aria-expanded', 'false');
}
export async function bootstrap() {
  const data = await api('bootstrap', { db: false });
  state.bootstrap = data;
  const stale = $('#stale-server');
  if (stale) {
    stale.hidden = data.server_stale !== true;
    stale.textContent = stale.hidden ? '' : 'Mã nguồn đã được cập nhật nhưng máy chủ dashboard vẫn chạy bản cũ, nên một số bộ lọc hoặc chức năng mới có thể trả kết quả sai hoặc rỗng. Hãy tắt dashboard rồi chạy lại: python main.py dashboard --open';
  }
  state.me = data.accounts_enabled ? await api('me', { db: false }) : null;
  renderIdentity();
  applyPermissions();
  const databases = list(data.databases);
  if (!databases.some((item) => item.name === state.db)) state.db = data.active_database || databases[0]?.name || '';
  const select = $('#database-select');
  if (select) {
    select.innerHTML = databases.map((item) => `<option value="${esc(item.name)}"${item.name === state.db ? ' selected' : ''}>${esc(item.label || item.name)}</option>`).join('');
    select.disabled = !databases.length;
  }
  if (Array.isArray(data.jobs)) updateJobs(data.jobs);
}
export async function refresh() {
  $('#refresh-button')?.setAttribute('aria-busy', 'true');
  try { await bootstrap(); await loadView(); } catch (error) { showPageError(error); }
  finally { $('#refresh-button')?.removeAttribute('aria-busy'); }
}
export function showPageError(error) {
  if (error.name === 'AbortError') return;
  const root = $('#view-root');
  if (root) root.innerHTML = panel('Không tải được dữ liệu', '', `<div role="alert">${info(error.message)}${error.code ? `<p class="hint">Mã lỗi: ${esc(error.code)}</p>` : ''}${button('Thử tải lại', 'retry')}</div>`);
  connection(error.status === 401 || error.status === 403 ? 'Phiên không hợp lệ' : 'Không tải được dữ liệu', true);
}
export async function loadView({ quiet = false } = {}) {
  stopMediaThumbnails();
  stopContentSearchEffects();
  stopSpreadGraph();
  rememberCollectionDrafts();
  rememberMediaDrafts();
  stopWatchPoll();
  closeWatchCreate({ instant: quiet });
  state.controller?.abort();
  state.controller = new AbortController();
  const signal = state.controller.signal;
  const revision = ++state.revision;
  const current = route();
  state.view = current.view; state.params = current.params;
  setHeader(quiet);
  const root = $('#view-root');
  if (!root) return;
  const fxSameView = root.dataset.view === state.view;
  root.setAttribute('aria-busy', 'true');
  if (!quiet) {
    if (!root.querySelector?.('.initial-loading, .skeleton') && root.innerHTML) {
      const exit = fxAnimate(root, [{ opacity: 1, transform: 'translateY(0)' }, { opacity: 0, transform: 'translateY(-6px)' }], { duration: fxTime('page-exit', 130), easing: fxEase('accel'), fill: 'forwards' }, 'minimal');
      if (exit) await fxDone(exit);
      exit?.cancel?.();
      if (revision !== state.revision) return;
    }
    root.innerHTML = fxSkeleton(state.view);
  }
  try {
    if (!state.bootstrap) await bootstrap();
    const renderers = { overview: renderOverview, spread: renderSpread, cases: renderCases, reviews: renderReviews, messages: renderMessages, sources: renderSources, collection: renderCollection, profiles: renderProfiles, video: renderVideo, image: renderImage, jobs: renderJobs, settings: renderSettings };
    const html = await renderers[state.view](signal);
    if (state.view !== 'reviews') await refreshReviewBadge(signal);
    if (revision !== state.revision) return;
    // A quiet refresh keeps forms live while awaiting the API; keep edits made meanwhile.
    rememberMediaDrafts();
    root.innerHTML = html;
    if (!quiet) { fxEnter(root); fxCounts(root, number); fxCharts(root); }
    mountContentSearchEffects(root, { quiet });
    mountSpreadGraph(root, { quiet });
    applyPermissions(root);
    root.dataset.view = state.view;
    root.dataset.db = state.db;
    root.dataset.analysis = state.params.get('analysis') || '';
    if (state.view === 'collection') {
      restoreCollectionDrafts();
      const sourceInput = $('#collect-manual-source');
      if (sourceInput && state.params.get('source')) {
        sourceInput.value = state.params.get('source');
        sourceInput.focus();
      }
    }
    if (['image', 'video'].includes(state.view)) restoreMediaDrafts();
    if (WORKSPACE_TABS[state.view] && $('.collection-tabs', root)) activateWorkspaceTab(state.view, workspaceTab(state.view), { updateUrl: false, instant: true });
    mountMediaThumbnails(root);
    // Message parts show saved extraction only; opening this list never downloads media.
    if (state.highlightIds?.size) root.querySelector('.row-highlight, .card-highlight')?.scrollIntoView({ block: 'center', behavior: 'smooth' });
    fxTabs(root, quiet || !fxSameView);
    fxJobEffects(root);
    syncFormOptions();
    syncVisionForm();
    schedulePoll();
  } catch (error) { if (revision === state.revision) showPageError(error); }
  finally { if (revision === state.revision) root.removeAttribute('aria-busy'); }
}
function handleRouteChange() {
  closeDrawer();
  const next = route();
  const withoutTab = (params) => { const copy = new URLSearchParams(params); copy.delete('tab'); copy.sort(); return copy.toString(); };
  const tabs = WORKSPACE_TABS[next.view];
  if (tabs && state.view === next.view
      && $('#view-root')?.dataset.view === next.view && $(`#${next.view}-tab-${tabs[0][0]}`)
      && withoutTab(state.params) === withoutTab(next.params)) {
    state.params = next.params;
    activateWorkspaceTab(next.view, workspaceTab(next.view), { updateUrl: false });
    return;
  }
  return loadView();
}
async function handleAction(event) {
  const nav = event.target.closest('[data-view]');
  if (nav && !nav.closest('#view-root')) { event.preventDefault(); await navigate(nav.dataset.view); return; }
  const target = event.target.closest('[data-action]');
  if (!target || target.disabled || target.tagName === 'SELECT') return;
  const action = target.dataset.action;
  try {
    if (!actionAllowed(action)) { toast('Tài khoản không đủ quyền.', true); return; }
    if (action === 'select-image-file' || action === 'select-video-file') {
      const view = action === 'select-image-file' ? 'image' : 'video';
      const path = target.dataset.path;
      if (state.view !== view || !mediaLibrary(view, view === 'image' ? state.images : state.videos).files.some((file) => file.path === path)) return;
      state[view === 'image' ? 'selectedImage' : 'selectedVideo'] = path;
      const analysisPath = $(`#${view}-analysis-path`);
      if (analysisPath) analysisPath.value = path;
      const db = state.db, loading = loadView({ quiet: true }), revision = state.revision;
      await loading;
      if (state.db === db && state.view === view && state.revision === revision) {
        const thumb = [...($(`#${view}-file-grid`)?.querySelectorAll('[data-path]') || [])].find((node) => node.dataset.path === path);
        thumb?.focus({ preventScroll: true });
        thumb?.scrollIntoView({ block: 'nearest' });
      }
      return;
    }
    if (await healthAction(action, target)) return;
    if (await accountAction(action, target)) return;
    if (await caseAction(action, target)) return;
    if (await contentSearchAction(action, target)) return;
    if (await spreadAction(action, target)) return;
    if (Object.hasOwn(VIEWS, action)) { await navigate(action); return; }
    if (action === 'review-open') { await openReview(target.dataset.id, target); return; }
    if (action === 'review-status') { await reviewFilter(target.dataset.status); return; }
    if (action === 'review-page') { await reviewFilter(null, target.dataset.offset); return; }
    if (action === 'collect') { await navigate('collection'); return; }
    if (action === 'watch-create') { openWatchCreate(target); return; }
    if (action === 'watch-create-close') { closeWatchCreate(); return; }
    if (['watch-pause', 'watch-resume', 'watch-delete'].includes(action)) { await changeWatchState(target.dataset.id, action.slice('watch-'.length), target); return; }
    if (action === 'overview-source' || action === 'overview-chart') {
      if (state.view !== 'overview' || state.overviewDb !== state.db || !state.overview) return;
      if (action === 'overview-source') {
        const id = target.dataset.sourceId || '';
        if (id && !list(state.overview.sources).some((source) => String(source.id) === id)) return;
        state.overviewSource = id;
      } else {
        if (!['bar', 'pie'].includes(target.dataset.chart)) return;
        state.overviewChart = target.dataset.chart;
      }
      updateOverviewChart();
      return;
    }
    if (action === 'collection-tab') { activateCollectionTab(target.dataset.tab); return; }
    if (action === 'collect-analyze') { openAnalyzeBatch(); return; }
    if (action === 'analyze-batch-close') { closeAnalyzeBatch(); return; }
    if (action === 'workspace-tab' && target.dataset.workspace === state.view) { activateWorkspaceTab(state.view, target.dataset.tab); return; }
    if (action === 'collect-find-groups') {
      const picked = $$('#view-root input[name="source-pick"]:checked')
        .map((node) => state.searchResults[Number(node.dataset.index)]).filter(Boolean)
        .filter((item) => String(item.kind || '').toLowerCase() === 'channel');
      if (!picked.length) { toast('Chọn ít nhất một nguồn loại Kênh trong kết quả tìm kiếm.', true); return; }
      const channels = picked.map((item) => item.username
        || (item.telegram_id ? `-${1000000000000 + Number(item.telegram_id)}` : '')).filter(Boolean);
      if (!channels.length) { toast('Các kênh đã chọn chưa có username/ID để dò group.', true); return; }
      try {
        const job = await postJob('linked_groups', { channels: channels.join(',') });
        state.linkedJobId = job?.id || '';
        schedulePoll();
        if (state.view === 'collection') await loadView({ quiet: true });
        toast(`Đang dò group của ${number(channels.length)} kênh; danh sách cập nhật khi tác vụ xong.`);
      } catch (error) { toast(error.message, true); }
      return;
    }
    if (EXTERNAL_SEARCH[action]) {
      // Telegago (Google's index of t.me) and Lyzem only open in the browser; results
      // are not imported and nothing is sent from the dashboard. Pick sources there,
      // then add them as usual.
      const engine = EXTERNAL_SEARCH[action];
      const keyword = ($('#collect-search-keyword')?.value || '').trim();
      if (!keyword) { toast(`Nhập từ khóa trước khi tìm trên ${engine.name}.`, true); return; }
      window.open(engine.url(keyword), '_blank', 'noopener,noreferrer');
      return;
    }
    if (action === 'collect-find-similar') {
      const picked = $$('#view-root input[name="source-pick"]:checked')
        .map((node) => state.searchResults[Number(node.dataset.index)]).filter(Boolean)
        .filter((item) => String(item.kind || '').toLowerCase() === 'channel');
      const sources = picked.length ? picked : list(state.collectSources)
        .filter((item) => ['channel', 'unknown', ''].includes(String(item.kind || '').toLowerCase()));
      const channels = sources.map((item) => item.username
        || (item.telegram_id ? `-${1000000000000 + Number(item.telegram_id)}` : '')).filter(Boolean);
      if (!channels.length) { toast('Chọn kênh trong kết quả tìm kiếm hoặc thêm kênh vào danh sách nguồn đã chọn để tìm kênh tương tự.', true); return; }
      const truncated = channels.length > 20;
      try {
        const job = await postJob('similar_channels', { channels: channels.slice(0, 20).join(',') });
        state.similarJobId = job?.id || '';
        schedulePoll();
        if (state.view === 'collection') await loadView({ quiet: true });
        toast(`${truncated ? 'Chỉ dùng 20 kênh đầu tiên theo giới hạn Telegram. ' : ''}Đang hỏi Telegram các kênh tương tự của ${number(Math.min(channels.length, 20))} kênh; danh sách cập nhật khi tác vụ xong.`);
      } catch (error) { toast(error.message, true); }
      return;
    }
    if (action === 'collect-add-manual') {
      const raw = $('#collect-manual-source')?.value || '';
      const names = raw.split(/[,\n]/).map((item) => item.trim().replace(/^@/, '')).filter(Boolean);
      if (!names.length) { toast('Nhập username hoặc ID của kênh/nhóm cần thêm.', true); return; }
      const added = addCollectSources(names.map((username) => ({ username })), $('#collect-global-limit')?.value);
      const input = $('#collect-manual-source');
      if (input) input.value = '';
      await loadView({ quiet: true });
      toast(added ? `Đã thêm ${number(added)} nguồn vào danh sách chọn.` : 'Nguồn đã có trong danh sách chọn.');
      return;
    }
    if (action === 'collect-add') {
      const picked = $$('#view-root input[name="source-pick"]:checked').map((node) => state.searchResults[Number(node.dataset.index)]).filter(Boolean);
      if (!picked.length) { toast('Chưa chọn nguồn nào trong kết quả tìm kiếm.', true); return; }
      const added = addCollectSources(picked, $('#collect-global-limit')?.value);
      const pickedNames = new Set(picked.map((item) => String(item?.username || '').replace(/^@/, '').trim().toLowerCase()));
      state.searchResults = state.searchResults.filter((item) => !pickedNames.has(String(item?.username || '').replace(/^@/, '').trim().toLowerCase()));
      $$('#view-root input[name="source-pick"]').forEach((node) => { node.checked = false; });
      const selectAll = $('#collect-select-all');
      if (selectAll) selectAll.checked = false;
      activateCollectionTab('selected');
      await loadView({ quiet: true });
      toast(`Đã thêm ${number(added)} nguồn vào danh sách chọn.`);
      return;
    }
    if (action === 'collect-select-all') {
      $$('#view-root input[name="source-pick"]').forEach((node) => { node.checked = target.checked === true; });
      return;
    }
    if (action === 'collect-clear-range') {
      state.collectRange = { since: '', until: '', sinceTime: '', untilTime: '' };
      await loadView({ quiet: true });
      toast('Đã xóa khoảng thời gian; lần thu thập sau lấy tin mới nhất.');
      return;
    }
    if (action === 'collect-apply-limit') {
      const limit = applyCollectLimit($('#collect-global-limit')?.value);
      await loadView({ quiet: true });
      toast(`Đã áp dụng ${number(limit)} tin tối đa cho mỗi nguồn đã chọn.`);
      return;
    }
    if (action === 'collect-remove') {
      state.collectSources = state.collectSources.filter((source) => source.username !== target.dataset.username);
      await loadView({ quiet: true });
      toast('Đã bỏ nguồn khỏi danh sách chọn.');
      return;
    }
    if (action === 'collect-selected') { await startSelectedCollection(); return; }
    if (action === 'retry') { await refresh(); return; }
    if (action === 'select-message') { toggleMessageSelection(target.dataset.id, target.checked); return; }
    if (action === 'select-all-messages') { await selectAllMessages(); return; }
    if (action === 'batch-clear') { clearMessageSelection(); return; }
    if (action === 'batch-delete') { await deleteSelectedMessages(target); return; }
    if (action === 'batch-classify') { await classifySelectedMessages(target); return; }
    if (action === 'batch-analyze-image') { openSelectedMedia('image', target); return; }
    if (action === 'batch-analyze-video') { openSelectedMedia('video', target); return; }
    if (action === 'message') { await openMessage(target.dataset.id, target, target.dataset.partType); return; }
    if (action === 'message-part-result') {
      const kind = target.dataset.partType, id = Number(target.dataset.analysisId);
      if (!['image', 'video'].includes(kind) || !Number.isSafeInteger(id) || id < 1) return;
      closeDrawer();
      await navigate(kind, { tab: 'results', analysis: id });
      return;
    }
    if (action === 'image-translate' || action === 'video-translate') { await translateAnalysis(target, action.split('-')[0]); return; }
    if (action === 'image-reanalyze' || action === 'image-reanalyze-failed') { await retryImageAnalysis(target, action === 'image-reanalyze-failed'); return; }
    if (action === 'extract-message-part' || action === 'classify-message-part') {
      const id = Number(target.dataset.id), kind = target.dataset.partType;
      if (!Number.isSafeInteger(id) || id < 1 || !['image', 'video'].includes(kind)) return;
      const config = state.bootstrap?.config || {};
      let jobKind, params;
      if (action === 'extract-message-part') {
        if (kind === 'image' && target.dataset.retryId) { await retryImageAnalysis(target, false, target.dataset.retryId); return; }
        openMessageAnalysis(id, kind, target);
        return;
      } else {
        const aid = Number(target.dataset.analysisId), partial = target.dataset.analysisStatus === 'partial';
        if (!Number.isSafeInteger(aid) || aid < 1 || !['ready', 'partial'].includes(target.dataset.analysisStatus)) return;
        if (!config.jev_configured) { toast('Cấu hình Jev trong Cài đặt trước khi phân loại.', true); return; }
        if (!window.confirm(`Phân loại riêng bằng chứng ${kind === 'image' ? 'ảnh' : 'video'} này bằng Jev?\nKhông gửi caption của dòng Text. Có thể phát sinh chi phí: tối đa 1 yêu cầu.${partial ? '\nBằng chứng thiếu một phần; tiếp tục là chấp nhận các giới hạn đã ghi.' : ''}`)) return;
        jobKind = kind === 'image' ? 'image_classify' : 'video_classify';
        params = kind === 'image' ? { image_id: aid, allow_partial: partial } : { analysis_id: aid, allow_partial: partial };
      }
      target.disabled = true;
      try { await createJob(jobKind, params); closeDrawer(); }
      finally { target.disabled = false; }
      return;
    }
    if (action === 'classify-message') {
      const id = Number(target.dataset.id);
      if (!window.confirm('Gửi tin này tới Jev để phân loại?\nCó thể phát sinh chi phí; nhãn trả về là tín hiệu cần người duyệt.')) return;
      await createJob('classify', classifyMessageParams(id));
      return;
    }
    if (action === 'source-messages') { await navigate('messages', { source: target.dataset.id }); return; }
    if (action === 'delete-source') {
      const id = Number(target.dataset.id);
      const label = target.dataset.label || `#${id}`;
      const count = target.dataset.count || '0';
      if (!window.confirm(`Xóa nguồn "${label}" cùng ${count} tin nhắn và toàn bộ phân loại Jev của các tin đó?\nKhông thể hoàn tác.`)) return;
      try {
        const result = await api('delete-source', { method: 'POST', db: false, body: { db: state.db, entity_id: id } });
        toast(`Đã xóa nguồn ${label}: ${result.deleted.messages} tin, ${result.deleted.classifications} phân loại.`);
        await loadView();
      } catch (error) { showPageError(error); }
      return;
    }
    if (action === 'delete-message') {
      const id = Number(target.dataset.id);
      if (!window.confirm(`Xóa tin nhắn #${id} và phân loại Jev của nó?\nKhông thể hoàn tác.`)) return;
      try {
        const result = await api('delete-message', { method: 'POST', db: false, body: { db: state.db, id } });
        toast(`Đã xóa tin #${result.deleted.message_id}.`);
        await loadView();
      } catch (error) { showPageError(error); }
      return;
    }
    if (action === 'source-collect') {
      openSourceCollect(target.dataset.handle, target.dataset.label || target.dataset.handle, target);
      return;
    }
    if (action === 'collect-source-close') { closeSourceCollect(); return; }
    if (action === 'source-collect-clear-range') {
      state.sourceCollectRange = { since: '', until: '', sinceTime: '', untilTime: '' };
      const content = $('#collect-source-content');
      if (content) content.innerHTML = sourceCollectForm();
      return;
    }
    if (action === 'label-filter' || action === 'page') {
      const params = Object.fromEntries(state.params);
      if (action === 'label-filter') { if (target.dataset.label) params.label = target.dataset.label; else delete params.label; params.offset = 0; }
      else params.offset = target.dataset.offset;
      await navigate('messages', params); return;
    }
    if (action === 'job-result') {
      const job = state.jobs.find((item) => item.id === target.dataset.id);
      const destination = job && jobResultTarget(job);
      if (!destination) { toast('Tác vụ này không có trang kết quả riêng.', true); return; }
      await navigate(destination.view, destination.params);
      return;
    }
    if (action === 'job-log') {
      const id = target.dataset.id;
      const opening = !state.expandedJobs.has(id);
      if (opening) { const data = await api(`jobs/${encodeURIComponent(id)}`, { db: false }); state.expandedJobs.set(id, data.job || data); }
      else state.expandedJobs.delete(id);
      if (state.view === 'jobs') {
        $('#view-root').innerHTML = jobsMarkup();
        const button = $$('[data-action="job-log"]').find((node) => node.dataset.id === id);
        button?.focus({ preventScroll: true });
        if (opening) {
          const safeId = String(id).replace(/["\\]/g, '');
          const detail = $(`[id="job-log-${safeId}"]`);
          if (detail) detail.scrollIntoView({ behavior: window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' });
        }
      }
      return;
    }
    if (action === 'cancel-job') {
      if (!window.confirm(`Yêu cầu dừng tác vụ #${target.dataset.id}? Kết quả đã ghi trước khi dừng vẫn được giữ lại.`)) return;
      target.disabled = true;
      await api(`jobs/${encodeURIComponent(target.dataset.id)}/cancel`, { method: 'POST', db: false, body: {} });
      toast('Máy chủ đã tiếp nhận yêu cầu dừng. Đang kiểm tra trạng thái tiến trình.');
      await loadView({ quiet: true }); schedulePoll(); return;
    }
    if (action === 'alert-test') {
      target.disabled = true;
      const result = await api('alerts/test', { method: 'POST', db: false, body: {} });
      target.disabled = false;
      toast(result.sent ? 'Đã gửi cảnh báo thử.' : result.failed ? 'Gửi thất bại; xem alerts status để biết mã lỗi.' : 'Chưa gửi: kiểm tra cấu hình, giới hạn hoặc dispatcher đang chạy.', Boolean(result.failed));
      return;
    }
    if (action === 'clear-key') {
      if (!window.confirm('Xóa khóa Jev của phiên dashboard hiện tại? Cấu hình môi trường máy chủ, nếu có, do máy chủ quyết định.')) return;
      await api('settings', { method: 'POST', db: false, body: { clear_jev: true } });
      await bootstrap(); await loadView(); toast('Máy chủ đã xử lý yêu cầu xóa khóa phiên.'); return;
    }
    if (action === 'clear-vision') {
      if (!window.confirm('Xóa cấu hình thị giác của phiên dashboard hiện tại? Biến môi trường máy chủ, nếu có, vẫn do máy chủ quyết định.')) return;
      await api('settings', { method: 'POST', db: false, body: { clear_vision: true } });
      await bootstrap(); await loadView(); toast('Máy chủ đã xóa cấu hình thị giác của phiên.'); return;
    }
    if (action === 'backup' && confirmJob('db_backup', {})) { await createJob('db_backup', {}); }
  } catch (error) { target.disabled = false; toast(error.message, true); }
}
function bindShell() {
  fxInstall();
  installPalette();
  if (typeof MutationObserver !== 'undefined') new MutationObserver(() => applyPermissions()).observe(document.body, { childList: true, subtree: true });
  if ($('#global-query')) $('#global-query').maxLength = 256;
  // <details> toggle does not bubble; remember the recent-searches fold across re-renders.
  document.addEventListener('toggle', (event) => { if (event.target?.matches?.('[data-recent-searches]')) state.recentSearchesOpen = event.target.open; }, true);
  document.addEventListener('click', (event) => {
    // Ctrl/Cmd+click anywhere on a message row toggles it instead of opening the part.
    if (!(event.ctrlKey || event.metaKey) || state.view !== 'messages') return;
    const row = event.target.closest('tr[data-message-id]');
    if (!row || event.target.closest('input, select, textarea, a')) return;
    event.preventDefault();
    event.stopPropagation();
    toggleMessageSelection(row.dataset.messageId);
  }, true);
  document.addEventListener('click', handleAction);
  document.addEventListener('keydown', handleWorkspaceTabKeydown);
  document.addEventListener('keydown', handleReviewKeydown);
  document.addEventListener('submit', submitForm);
  // Không hiện bong bóng kiểm tra của trình duyệt; ô thiếu/sai chỉ được tô gạch chân đỏ.
  document.addEventListener('invalid', (event) => {
    event.preventDefault();
    event.target.setAttribute?.('aria-invalid', 'true');
  }, true);
  document.addEventListener('input', (event) => {
    if (event.target.getAttribute?.('aria-invalid') === 'true' && event.target.checkValidity?.()) event.target.removeAttribute('aria-invalid');
    if (['reviewer-name', 'review-panel-reviewer'].includes(event.target.id)) {
      rememberReviewer(event.target.value);
      const other = $(event.target.id === 'reviewer-name' ? '#review-panel-reviewer' : '#reviewer-name');
      if (other) other.value = event.target.value;
    }
    if (event.target.id === 'review-note') $('#review-note-count').textContent = `${event.target.value.length} / 2000`;
    if (event.target.closest('form[data-form="collect"],form[data-form="watch"]')) syncFormOptions();
    const source = event.target.dataset?.collectSource;
    if (source) setCollectSourceLimit(source, event.target.value);
  });
  document.addEventListener('change', (event) => {
    const target = event.target;
    if (target.name === 'dashboard-fx') { fxSetLevel(target.value); return; }
    if (target.closest('form[data-form="collect"],form[data-form="watch"]')) syncFormOptions();
    if (target.closest('form[data-form="image_analyze"],form[data-form="video_analyze"]')) syncFormOptions();
    if (target.closest('form[data-form="vision"]')) syncVisionForm(target.closest('form[data-form="vision"]'));
    if (target.dataset?.collectRange) {
      const key = target.dataset.collectRange;
      if (target.closest?.('form[data-form="collect-source"]')) state.sourceCollectRange[key] = target.value;
      else state.collectRange[key] = target.value;
    }
    if (target.id === 'image-source-filter') changeMediaLibrarySource('image', target.value);
    if (target.id === 'video-source-filter') changeMediaLibrarySource('video', target.value);
    if (target.id === 'saved-image-analysis') navigate('image', { analysis: target.value, tab: 'results' });
    if (target.id === 'saved-video-analysis') navigate('video', { analysis: target.value, tab: 'results' });
  });
  $('#brand-home')?.addEventListener('click', (event) => { event.preventDefault(); navigate('overview'); });
  $('#refresh-button')?.addEventListener('click', refresh);
  $('#database-select')?.addEventListener('change', async (event) => {
    state.db = event.target.value;
    closeDrawer();
    await loadView();
  });
  $('#global-search')?.addEventListener('submit', (event) => {
    event.preventDefault();
    const query = $('#global-query')?.value.trim() || '';
    navigate('messages', query ? { query } : {});
  });
  $('#mobile-menu')?.addEventListener('click', () => {
    const open = document.body.classList.toggle('nav-open');
    $('#mobile-menu').setAttribute('aria-expanded', String(open));
  });
  $('#account-password')?.addEventListener('close', () => { $('#account-password').innerHTML = ''; });
  $('#watch-create-close')?.addEventListener('click', closeWatchCreate);
  $('#watch-create')?.addEventListener('click', (event) => { if (event.target === $('#watch-create')) closeWatchCreate(); });
  $('#watch-create')?.addEventListener('close', () => {
    state.watchCreate = null;
    state.watchTrigger?.focus?.({ preventScroll: true }); state.watchTrigger = null;
  });
  $('#collect-source-close')?.addEventListener('click', closeSourceCollect);
  $('#collect-source')?.addEventListener('click', (event) => { if (event.target === $('#collect-source')) closeSourceCollect(); });
  $('#collect-source')?.addEventListener('close', () => {
    const trigger = state.sourceCollectTrigger;
    state.sourceCollect = null;
    state.sourceCollectTrigger = null;
    trigger?.focus?.();
  });
  $('#analyze-batch-close')?.addEventListener('click', closeAnalyzeBatch);
  $('#analyze-batch')?.addEventListener('click', (event) => { if (event.target === $('#analyze-batch')) closeAnalyzeBatch(); });
  $('#analyze-batch')?.addEventListener('change', syncAnalyzeBatch);
  $('#analyze-batch')?.addEventListener('close', () => {
    state.messageAnalysis = null;
    state.analysisTrigger?.focus({ preventScroll: true });
    state.analysisTrigger = null;
  });
  $('#drawer-close')?.addEventListener('click', closeDrawer);
  $('#drawer')?.addEventListener('click', (event) => { if (event.target === $('#drawer')) { const bounds = $('#drawer').getBoundingClientRect(); if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) closeDrawer(); } });
  $('#drawer')?.addEventListener('close', () => { state.reviewPanel = null; ++state.drawerRevision; state.drawerTrigger?.focus({ preventScroll: true }); });
  window.addEventListener('hashchange', handleRouteChange);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) { stopPoll(); stopWatchPoll(); }
    else { if (state.jobs.some(activeJob)) pollJobs(); if (watchViewVisible()) pollWatches(); }
  });
  window.addEventListener('pagehide', () => { stopPoll(); stopWatchPoll(); stopContentSearchEffects(); state.controller?.abort(); });
}
async function start() {
  bindShell();
  window.dashboard = Object.freeze({ navigate, refresh });
  await loadView();
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, { once: true });
else start();
