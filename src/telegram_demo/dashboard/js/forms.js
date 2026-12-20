import { submitContentSearch } from './content_search.js';
import { spreadForm } from './spread.js';
import { maintenanceForm } from './health.js';
import { caseForm } from './cases.js';
import { accountForm } from './accounts.js';
import { VISION_MODEL_PLACEHOLDER, VISION_PROVIDER_LABELS, deepseekModelWarning, formAllowed, visionProvider } from './common.js';
import { saveReview } from './reviews.js';
import { $, MAX_COLLECT_LIMIT, formError, lines, list, number, state, toast, values } from './common.js';
import { bootstrap, loadView, navigate } from '../app.js';
import { closeAnalyzeBatch, collectAnalyzeParams, saveMediaDefaults, submitMessageAnalysis } from './media.js';
import { submitWatchCreate, submitWatchOptions } from './watches.js';
import { closeSourceCollect, collectLimit, collectRangeLabel, collectRangeParams, sourceCollectLimit, sourceCollectParams } from './collection.js';
import { confirmJob, createJob, postJob, schedulePoll } from './jobs.js';
import { api } from './api.js';

// Kiểm tra hợp lệ không bật bong bóng của trình duyệt: đánh dấu ô lỗi và đưa con trỏ tới ô đầu tiên.
function quietlyValid(form) {
  if (typeof form.checkValidity !== 'function') return form.reportValidity();
  if (form.checkValidity()) return true;
  form.querySelector(':invalid:not(fieldset)')?.focus();
  return false;
}

export async function submitForm(event) {
  const form = event.target.closest('form[data-form]');
  if (!form) return;
  event.preventDefault();
  if (form.dataset.busy === 'true' || !quietlyValid(form)) return;
  const kind = form.dataset.form;
  if (!formAllowed(kind)) { toast('Tài khoản không đủ quyền.', true); return; }
  const params = values(form);
  if (await maintenanceForm(form, params)) return;
  if (kind === 'trends-filter') {
    await navigate('overview', { days: params.days, bucket: params.bucket }); return;
  }
  if (await accountForm(form, params)) return;
  if (await caseForm(form, params)) return;
  if (await spreadForm(form, params)) return;
  if (await submitContentSearch(form, params)) return;
  if (['collect', 'lookup', 'search', 'collect-search', 'download'].includes(kind)) {
    // Ignore stale controls; Telegram connection choices belong to the server.
    delete params.backend; delete params.session;
  }
  if (kind === 'review-save') { await saveReview(form, params); return; }
  if (kind === 'reviews-filter') {
    params.status = state.params.get('status') || 'pending';
    Object.keys(params).forEach(key => { if (params[key] === '') delete params[key]; });
    await navigate('reviews', params); return;
  }
  if (kind === 'messages-filter' || kind === 'profiles-filter') {
    Object.keys(params).forEach((key) => { if (params[key] === '') delete params[key]; });
    await navigate(kind === 'messages-filter' ? 'messages' : 'profiles', params); return;
  }
  const errorNode = $('[data-form-error]', form);
  if (errorNode) { errorNode.hidden = true; errorNode.textContent = ''; }
  if (kind === 'message-analyze') { await submitMessageAnalysis(form, params); return; }
  if (kind === 'watch') { formError(form, 'Dùng Tạo lượt theo dõi để theo dõi dài hạn.'); return; }
  if (kind === 'watch-options') { await submitWatchOptions(form, params); return; }
  if (kind === 'watch-create') { await submitWatchCreate(form, params); return; }
  const config = state.bootstrap?.config || {};
  let visionBody = null;
  let telegramBody = null;
  let searchParams = null;
  if (kind === 'author-messages') {
    const author_user = String(params.author_user || '').trim().replace(/^@/, '');
    const author_limit = Number(params.author_limit);
    const author_sources = String(params.author_sources || '').trim();
    if (!author_user) { formError(form, 'Nhập username hoặc ID người cần tra.'); return; }
    if (!Number.isInteger(author_limit) || author_limit < 1 || author_limit > 500) { formError(form, 'Số tin mỗi nhóm cần từ 1 đến 500.'); return; }
    if (author_sources.length > 2000) { formError(form, 'Nguồn bổ sung tối đa 2000 ký tự.'); return; }
    form.dataset.busy = 'true';
    try {
      await postJob('author_messages', { author_user, author_limit, ...(author_sources ? { author_sources } : {}) });
      schedulePoll();
      await navigate('jobs');
    } catch (error) { formError(form, error.message); }
    finally { delete form.dataset.busy; }
    return;
  }
  if (kind === 'settings') {
    const input = $('[name="jev_key"]', form);
    const key = String(params.jev_key || '').trim();
    if (!key) { formError(form, 'Nhập khóa API Jev.'); return; }
    input.value = '';
    if (!window.confirm('Gửi khóa Jev đến máy chủ dashboard cục bộ? Khóa được lưu vào file cục bộ 0600 (không mã hoá) để dùng cho các lần sau.')) return;
    params.jev_key = key;
  } else if (kind === 'vision') {
    const provider = visionProvider(String(params.vision_provider || '').trim());
    const model = String(params.vision_model || '').trim();
    const key = String(params.vision_key || '').trim();
    const url = String(params.vision_url || '').trim();
    const keyInput = $('[name="vision_key"]', form);
    if (keyInput) keyInput.value = '';
    if (!model) { formError(form, 'Nhập tên model thị giác.'); return; }
    if (provider !== 'openai' && !key) { formError(form, `${VISION_PROVIDER_LABELS[provider]} cần API key; khóa sẽ được lưu vào file cục bộ 0600.`); return; }
    if (provider === 'openai' && !url) { formError(form, 'Provider openai cần URL endpoint: loopback cho Qwen-VL cục bộ, hoặc HTTPS từ xa.'); return; }
    if (provider === 'openai') {
      let endpoint;
      try { endpoint = new URL(url); } catch { formError(form, 'URL endpoint không hợp lệ.'); return; }
      const host = endpoint.hostname.replace(/^\[|\]$/g, '');
      const loopback = host === '127.0.0.1' || host === 'localhost' || host === '::1' || host.startsWith('127.');
      if (!['http:', 'https:'].includes(endpoint.protocol) || endpoint.username || endpoint.password || endpoint.search || endpoint.hash) {
        formError(form, 'Endpoint phải là http(s)://host/đường-dẫn, không kèm thông tin đăng nhập, query hay fragment.'); return;
      }
      if (endpoint.protocol === 'http:' && !loopback) { formError(form, 'Chỉ dùng HTTP cho loopback (127.0.0.1, localhost, ::1); endpoint từ xa phải dùng HTTPS.'); return; }
    }
    if (!window.confirm('Gửi cấu hình thị giác đến máy chủ dashboard cục bộ? Khóa được lưu vào file cục bộ 0600 (không mã hoá) để lần sau không phải nhập lại. Lưu cấu hình chưa xác thực khóa với nhà cung cấp.')) return;
    visionBody = { vision_provider: provider, vision_model: model };
    if (key) visionBody.vision_key = key;
    if (provider === 'openai' && url) visionBody.vision_url = url;
  } else if (kind === 'telegram-api') {
    const hashInput = $('[name="api_hash"]', form);
    const apiId = Number(params.api_id);
    const hash = String(params.api_hash || '').trim();
    if (hashInput) hashInput.value = '';
    if (!Number.isInteger(apiId) || apiId < 1 || apiId > 2147483647) { formError(form, 'api_id phải là số nguyên trong khoảng 1..2147483647.'); return; }
    if (!/^[0-9a-fA-F]{32}$/.test(hash)) { formError(form, 'api_hash phải đúng 32 ký tự hex (0-9, a-f).'); return; }
    if (!window.confirm('Lưu api_id/api_hash vào json_folder/tg_api.json (quyền 0600, không mã hoá)? CLI đọc file này để đăng nhập Telegram; dashboard không đăng nhập thay.')) return;
    telegramBody = { api_id: apiId, api_hash: hash };
  } else if (kind === 'collect-source') {
    const context = state.sourceCollect;
    if (!context || context.db !== state.db || !$('#collect-source')?.open) { formError(form, 'Cấu hình đã hết hiệu lực. Đóng và mở lại từ nguồn dữ liệu.'); return; }
    const limit = sourceCollectLimit(params.limit);
    if (!limit) { formError(form, 'Số tin phải là số nguyên từ 1 đến 1000.'); return; }
    const range = collectRangeParams(state.sourceCollectRange);
    if (range.error) { formError(form, range.error); return; }
    const rangeLabel = collectRangeLabel(state.sourceCollectRange);
    const linkedGroups = params.linked_groups === true;
    if (!window.confirm(`Thu thập thêm tối đa ${limit} tin từ ${context.label}?\n${rangeLabel ? `Khoảng thời gian: ${rangeLabel}.` : 'Lấy tin mới nhất của nguồn.'}\nTác vụ dùng Telegram API, bật Jev (tối đa ${limit} yêu cầu) và có thể phát sinh chi phí.`)) return;
    form.dataset.busy = 'true';
    const submit = $('button[type="submit"]', form);
    if (submit) submit.disabled = true;
    try {
      const job = await postJob('collect', { ...sourceCollectParams(context.handle, limit), linked_groups: linkedGroups, ...range.params });
      closeSourceCollect();
      toast(`Đã tiếp nhận tác vụ #${job.id}.`);
      schedulePoll();
      await navigate('jobs');
    } catch (error) { formError(form, error.message); }
    finally { form.dataset.busy = 'false'; if (submit) submit.disabled = false; }
    return;
  } else if (kind === 'collect-analyze') {
    const result = collectAnalyzeParams(params);
    if (result.error) { formError(form, result.error); return; }
    const sources = list(state.collectSources).map((source) => ({ ...source, limit: collectLimit(source.limit) }));
    if (!sources.length) { formError(form, 'Chưa chọn nguồn nào để thu thập.'); return; }
    const range = collectRangeParams();
    if (range.error) { formError(form, range.error); return; }
    const linkedGroups = $('input[name="linked_groups"]')?.checked ?? true;
    const types = [result.params.image ? 'ảnh' : '', result.params.video ? 'video' : ''].filter(Boolean).join(' và ');
    const rangeLabel = collectRangeLabel();
    if (!window.confirm(`Gửi ${sources.length} tác vụ vừa thu thập vừa phân tích ${types}?\n${rangeLabel ? `Khoảng thời gian: ${rangeLabel}.` : 'Lấy tin mới nhất của mỗi nguồn.'}\nMỗi nguồn tối đa 1000 yêu cầu Jev mỗi lần chạy.\nPhân tích ảnh/video có thể gọi mô hình và phát sinh chi phí.\nKết quả được ghi vào cơ sở dữ liệu đang chọn.`)) return;
    let sent = 0;
    try {
      for (const source of sources) {
        await postJob('collect_analyze', { channels: source.username, limit: source.limit, jev: true, jev_limit: Math.min(MAX_COLLECT_LIMIT, source.limit), linked_groups: linkedGroups, ...result.params, ...range.params });
        sent += 1;
      }
    } catch (error) {
      state.collectSources = state.collectSources.slice(sent);
      closeAnalyzeBatch();
      if (state.view === 'collection') await loadView({ quiet: true });
      schedulePoll();
      toast(`Đã gửi ${number(sent)}/${number(sources.length)} tác vụ. ${error.message}`, true);
      return;
    }
    state.collectSources = [];
    closeAnalyzeBatch();
    schedulePoll();
    toast(`Đã gửi ${number(sent)} tác vụ thu thập và phân tích.`);
    await navigate('jobs');
    return;
  } else if (kind === 'collect-search') {
    const keyword = String(params.keyword || '').trim();
    const limit = 20; // Keep the existing search default without exposing another control.
    if (!keyword) { formError(form, 'Nhập từ khóa cần tìm nguồn.'); return; }
    if (!config.api_configured) { formError(form, 'Chưa cấu hình api_id/api_hash. Mở Cài đặt để nhập trước khi tìm nguồn bằng Telegram API.'); return; }
    if (!window.confirm('Tìm nguồn bằng Telegram API?\nTác vụ dùng mạng và phiên CLI đã đăng nhập; kết quả được lưu vào cơ sở dữ liệu đang chọn.')) return;
    searchParams = { keyword, limit };
  } else {
    if (kind === 'collect') {
      params.channels = String(params.channels || '').trim();
      if (!lines(params.channels).length) { formError(form, 'Nhập ít nhất một kênh hoặc nhóm công khai.'); return; }
    }
    if (kind === 'download') {
      let url;
      try { url = new URL(params.url); } catch { formError(form, 'Nhập một liên kết HTTPS Telegram hợp lệ.'); return; }
      if (url.protocol !== 'https:' || !['t.me', 'telegram.me'].includes(url.hostname) || url.username || url.password) { formError(form, 'Chỉ chấp nhận liên kết HTTPS từ t.me hoặc telegram.me.'); return; }
    }
    if (['video_classify', 'image_classify'].includes(kind)) {
      const image = kind === 'image_classify';
      const key = image ? 'image_id' : 'analysis_id';
      params[key] = Number(params[key]);
      if (!state.bootstrap?.config?.jev_configured) { formError(form, 'Cần đặt khóa Jev trong cài đặt trước khi phân loại. Khóa chỉ được kiểm tra hiệu lực khi gọi nhà cung cấp.'); return; }
      const analysis = list((image ? state.images : state.videos)?.analyses).find((item) => Number(item.id) === params[key]);
      if (!analysis) { formError(form, 'Chọn một bản phân tích đã lưu.'); return; }
      // The analysis list is the explicit choice; partial evidence is flagged automatically.
      if (!['ready', 'success'].includes(analysis.status)) params.allow_partial = true;
      else delete params.allow_partial;
      delete params.recheck;
    }
    if (kind === 'image_analyze') {
      params.vision = params.vision === true;
      if (params.vision && !config.vision_configured) { formError(form, 'Chưa cấu hình thị giác. Mở Cài đặt để đặt khóa và model, hoặc tắt tùy chọn.'); return; }
      if (params.vision && config.vision_remote && params.allow_remote !== true) { formError(form, 'Cần tự xác nhận đồng ý gửi ảnh tới model từ xa; tác vụ có thể bị tính phí.'); return; }
      params.allow_remote = Boolean(params.allow_remote);
      if (!params.vision || !config.vision_remote) delete params.allow_remote;
    }
    if (kind === 'video_analyze') {
      params.vision = params.vision === true;
      params.interval = Number(params.interval) || 5;
      if (params.vision && !config.vision_configured) { formError(form, 'Chưa cấu hình thị giác. Mở Cài đặt để đặt khóa và model, hoặc tắt tùy chọn.'); return; }
      if (params.vision && config.vision_remote && !window.confirm('Khung hình sẽ được gửi tới model từ xa và có thể phát sinh chi phí. Tiếp tục?')) return;
    }
    if (!confirmJob(kind, params)) return;
  }
  form.dataset.busy = 'true';
  const submit = $('button[type="submit"]', form);
  if (submit) { submit.disabled = true; submit.setAttribute('aria-busy', 'true'); }
  const status = $('[data-form-status]', form);
  if (status) status.textContent = 'Đang gửi yêu cầu…';
  try {
    if (kind === 'watch-budget') {
      const limit = Number(params.jev_daily_limit);
      if (!Number.isInteger(limit) || limit < 0 || limit > 1000000) { formError(form, 'Ngân sách cần là số nguyên từ 0 đến 1000000.'); return; }
      await api('settings', { method: 'POST', db: false, body: { jev_daily_limit: limit } });
      await bootstrap(); await loadView(); toast('Đã lưu ngân sách Jev.');
    } else if (kind === 'alerts') {
      const body = { ...params };
      for (const key of ['enabled', 'telegram_enabled', 'email_enabled', 'include_snippet']) body[key] = params[key] === true;
      for (const key of ['min_score', 'cooldown_seconds', 'hourly_cap', 'smtp_port']) body[key] = Number(params[key]);
      for (const key of ['chat_ids', 'recipients']) body[key] = String(params[key] || '').split(',').map(x => x.trim()).filter(Boolean);
      body.source_ids = String(params.source_ids || '').split(',').map(x => x.trim()).filter(Boolean).map(Number);
      for (const key of ['bot_token', 'smtp_password']) {
        const input = $(`[name="${key}"]`, form);
        if (input) input.value = '';
        if (!body[key]) delete body[key];
        delete params[key];
      }
      await api('settings', { method: 'POST', db: false, body: { alerts: body } });
      await bootstrap(); await loadView(); toast('Đã lưu cấu hình cảnh báo.');
    } else if (kind === 'settings') {
      await api('settings', { method: 'POST', db: false, body: { jev_key: params.jev_key } });
      params.jev_key = '';
      await bootstrap();
      toast('Máy chủ đã tiếp nhận cấu hình khóa cho phiên này. Chưa kiểm tra hiệu lực với nhà cung cấp.');
      await loadView();
    } else if (kind === 'vision') {
      await api('settings', { method: 'POST', db: false, body: visionBody });
      await bootstrap();
      toast('Máy chủ đã tiếp nhận cấu hình thị giác. Khóa chưa được xác thực với nhà cung cấp; chỉ lần chạy thật mới cho biết hợp lệ và có thể bị tính phí.');
      await loadView();
    } else if (kind === 'telegram-api') {
      await api('settings', { method: 'POST', db: false, body: telegramBody });
      await bootstrap();
      toast('Đã lưu api_id/api_hash; chưa kiểm chứng với Telegram');
      await loadView();
    } else if (kind === 'collect-search') {
      const job = await postJob('search', searchParams);
      state.searchJobId = String(job.id);
      state.searchResults = [];
      await loadView({ quiet: true });
      toast('Đã gửi tác vụ tìm nguồn. Kết quả hiện khi hoàn tất.');
      schedulePoll();
    } else {
      await createJob(kind, params);
      if (['image_analyze', 'video_analyze'].includes(kind)) saveMediaDefaults(kind, params);
      if (kind === 'image_analyze') {
        const consent = $('[name="allow_remote"]', form);
        if (consent) consent.checked = false;
      }
    }
  } catch (error) {
    params.jev_key = '';
    const visionKeyInput = $('[name="vision_key"]', form);
    if (visionKeyInput) visionKeyInput.value = '';
    const hashInput = $('[name="api_hash"]', form);
    if (hashInput) hashInput.value = '';
    formError(form, error.message); if (status) status.textContent = ''; toast(error.message, true);
  }
  finally { delete form.dataset.busy; if (submit) { submit.disabled = false; submit.removeAttribute('aria-busy'); } }
}
export function syncFormOptions() {
  for (const prefix of ['collect']) {
    const form = $(`form[data-form="${prefix}"]`);
    if (!form) continue;
    const enabled = $('[name="jev"]', form)?.checked;
    const budgetInput = $('[name="jev_limit"]', form);
    if (budgetInput) budgetInput.disabled = !enabled;
    const budget = $('[name="jev_limit"]', form)?.value || 10;
    const note = $(`[data-budget="${prefix}"]`, form);
    if (note) note.textContent = enabled ? `Ngân sách Jev: tối đa ${number(budget)} yêu cầu trong lần chạy này. Có thể phát sinh chi phí.` : 'Jev đang tắt. Không gửi yêu cầu phân loại mô hình trong tác vụ này.';
  }
  const imageForm = $('form[data-form="image_analyze"]');
  if (imageForm) {
    const consent = $('[name="allow_remote"]', imageForm);
    if (consent) consent.disabled = !$('[name="vision"]', imageForm)?.checked;
  }
  const videoForm = $('form[data-form="video_analyze"]');
  if (videoForm) {
    const consent = $('[name="allow_remote"]', videoForm);
    if (consent) consent.disabled = $('[name="skip_vision"]', videoForm)?.checked !== false;
  }
}
export function syncVisionForm(form = $('form[data-form="vision"]')) {
  if (!form) return;
  const provider = visionProvider($('[name="vision_provider"]', form)?.value);
  const modelInput = $('[name="vision_model"]', form);
  if (modelInput) {
    modelInput.placeholder = VISION_MODEL_PLACEHOLDER[provider];
    // Chọn DeepSeek khi ô model trống hoặc đang là model Gemini: điền sẵn model nhận ảnh.
    if (provider === 'deepseek' && (!modelInput.value.trim() || /^gemini/i.test(modelInput.value.trim()))) modelInput.value = 'deepseek-flash';
  }
  const note = $('[data-vision-model-note]', form);
  if (note) note.hidden = !deepseekModelWarning(provider, modelInput?.value);
  const urlInput = $('[name="vision_url"]', form);
  if (!urlInput) return;
  urlInput.disabled = provider !== 'openai';
  if (provider !== 'openai') urlInput.value = '';
}
