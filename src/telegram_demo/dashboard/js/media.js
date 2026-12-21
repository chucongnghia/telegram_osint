import { fxOpenDialog, fxCloseDialog } from './fx.js';
import { canAdmin, visionErrorText, $, BASE_MEDIA_DEFAULTS, MEDIA_DEFAULTS_KEY, SOURCE_KINDS, STATUS_NAMES, check, date, empty, esc, field, formEnd, formError, info, keyWarning, labelBadge, list, mediaUrl, number, panel, safeMediaUrl, selectOptions, state, statusBadge, textInput, toast } from './common.js';
import { collectLimit, collectRangeLabel } from './collection.js';
import { closeDrawer, messagePartActive } from './messages.js';
import { confirmJob, postJob, schedulePoll } from './jobs.js';
import { loadView, navigate } from '../app.js';
import { mediaDraftKey, workspaceTabPanel, workspaceTabs } from './workspace.js';
import { api } from './api.js';

function ocrLanguageLabel(value) {
  return (OCR_LANGUAGES.find(([key]) => key === value) || OCR_LANGUAGES[0])[1];
}
export function mediaDefaults() {
  let saved = null;
  try { saved = JSON.parse(window.localStorage?.getItem(MEDIA_DEFAULTS_KEY) || 'null'); } catch { saved = null; }
  const merge = (kind) => {
    const merged = { ...BASE_MEDIA_DEFAULTS[kind] };
    const extra = saved && typeof saved === 'object' ? saved[kind] : null;
    if (extra && typeof extra === 'object') {
      for (const key of Object.keys(merged)) {
        if (Object.hasOwn(extra, key) && typeof extra[key] === typeof merged[key]) merged[key] = extra[key];
      }
    }
    if (!OCR_LANGUAGES.some(([key]) => key === merged.ocr_language)) merged.ocr_language = 'vie+eng';
    if (kind === 'video') {
      if (!['vi', 'en', 'auto'].includes(merged.language)) merged.language = 'vi';
      if (!['tiny', 'base'].includes(merged.model)) merged.model = 'tiny';
      const interval = Number(merged.interval);
      merged.interval = Number.isFinite(interval) && interval >= 0.5 && interval <= 60 ? interval : 5;
    }
    return merged;
  };
  return { image: merge('image'), video: merge('video') };
}
export function saveMediaDefaults(kind, params) {
  const current = mediaDefaults();
  if (kind === 'image_analyze') {
    current.image = { ocr_language: params.ocr_language, vision: params.vision === true };
  } else if (kind === 'video_analyze') {
    current.video = {
      language: params.language, model: params.model, interval: Number(params.interval) || 5,
      ocr: params.ocr !== false, ocr_language: params.ocr_language, vision: params.vision === true,
    };
  } else return;
  try { window.localStorage?.setItem(MEDIA_DEFAULTS_KEY, JSON.stringify(current)); } catch { /* storage blocked: defaults stay per page load */ }
}
function mediaDefaultsSummary(kind, defaults) {
  if (kind === 'image') return `OCR ${ocrLanguageLabel(defaults.ocr_language)} · thị giác ${defaults.vision ? 'bật' : 'tắt'}`;
  const model = defaults.model === 'base' ? 'Whisper base' : 'Whisper tiny';
  const language = { vi: 'tiếng Việt', en: 'tiếng Anh', auto: 'tự nhận diện' }[defaults.language] || 'tiếng Việt';
  return `${model} · ${language} · khung ${number(defaults.interval)} giây · OCR ${defaults.ocr ? ocrLanguageLabel(defaults.ocr_language) : 'tắt'} · thị giác ${defaults.vision ? 'bật' : 'tắt'}`;
}
function analyzeBatchConfig(type, defaults, config) {
  const visionHint = config.vision_configured ? '' : '<p class="hint">Chưa cấu hình mô hình thị giác; chỉ bật được OCR.</p>';
  const consent = config.vision_remote
    ? `<label class="toggle-row analyze-consent" data-consent="${type}"><input type="checkbox" name="${type}_allow_remote"> ${type === 'image' ? 'Đồng ý gửi ảnh tới model từ xa (có thể tính phí)' : 'Đồng ý gửi khung hình tới model từ xa (có thể tính phí)'}</label>`
    : '';
  const fields = type === 'image'
    ? `${field('batch-image-ocr', 'Ngôn ngữ OCR', `<select id="batch-image-ocr" name="image_ocr_language">${selectOptions(OCR_LANGUAGES, defaults.ocr_language)}</select>`)}${check('batch-image-vision', 'image_vision', 'Dùng mô hình thị giác', config.vision_configured ? defaults.vision : false, config.vision_configured ? '' : 'disabled')}`
    : `${field('batch-video-language', 'Ngôn ngữ lời nói', `<select id="batch-video-language" name="video_language">${selectOptions([['vi', 'Tiếng Việt'], ['en', 'Tiếng Anh'], ['auto', 'Tự nhận diện']], defaults.language)}</select>`)}${field('batch-video-model', 'Mô hình Whisper', `<select id="batch-video-model" name="video_model">${selectOptions([['tiny', 'Whisper tiny'], ['base', 'Whisper base']], defaults.model)}</select>`)}${field('batch-video-interval', 'Số giây mỗi khung hình', textInput('batch-video-interval', 'video_interval', defaults.interval, 'type="number" min="0.5" max="60" step="0.5"'))}${check('batch-video-ocr', 'video_ocr', 'Đọc chữ trong khung hình', defaults.ocr)}${field('batch-video-ocr-language', 'Ngôn ngữ OCR', `<select id="batch-video-ocr-language" name="video_ocr_language">${selectOptions(OCR_LANGUAGES, defaults.ocr_language)}</select>`)}${check('batch-video-vision', 'video_vision', 'Dùng mô hình thị giác', config.vision_configured ? defaults.vision : false, config.vision_configured ? '' : 'disabled')}`;
  return `<fieldset class="analyze-group" data-group="${type}"><legend>${type === 'image' ? 'Phần ảnh' : 'Phần video'}</legend><label class="toggle-row"><input type="checkbox" name="${type}" checked> ${type === 'image' ? 'Phân tích phần ảnh bằng OCR' : 'Phân tích phần video'}</label><label class="toggle-row analyze-keep"><input type="checkbox" name="${type}_keep" checked> Giữ cấu hình hiện tại <span class="source-meta">${esc(mediaDefaultsSummary(type, defaults))}</span></label>${consent}<div class="form-grid analyze-config" data-config="${type}" hidden>${fields}</div>${visionHint}</fieldset>`;
}
function analyzeBatchForm() {
  const sources = list(state.collectSources);
  const defaults = mediaDefaults();
  const config = state.bootstrap?.config || {};
  const largest = sources.length ? Math.max(...sources.map((source) => collectLimit(source.limit))) : 0;
  return `<form data-form="collect-analyze" id="collect-analyze-form"><h2 id="analyze-batch-title">Thu thập &amp; phân tích</h2><p class="hint">${number(sources.length)} nguồn đã chọn, tối đa ${number(largest)} tin mỗi nguồn. Tin đã có phân tích sẽ không chạy lại. Phân tích chạy sau khi mỗi nguồn thu thập xong.</p>${collectRangeLabel() ? `<p class="muted collect-range-note">Khoảng thời gian thu thập: ${esc(collectRangeLabel())}.</p>` : ''}${field('collect-analyze-limit', 'Số phần tối đa mỗi loại', `<input id="collect-analyze-limit" name="analyze_limit" type="number" min="1" max="200" step="1" value="20" inputmode="numeric" required>`, 'Giới hạn riêng cho phần ảnh và phần video trong lần chạy này; 1–200.')}${analyzeBatchConfig('image', defaults.image, config)}${analyzeBatchConfig('video', defaults.video, config)}<p class="hint">Bỏ tick “Giữ cấu hình hiện tại” để tự chỉnh cho riêng lần chạy này. Cấu hình trong hai trang phân tích vẫn là mặc định.</p><div class="form-actions"><button class="btn btn--primary" type="submit">Bắt đầu thu thập &amp; phân tích</button><button class="btn btn--secondary" type="button" data-action="analyze-batch-close">Hủy</button></div><p class="field-error" data-form-error role="alert" hidden></p></form>`;
}
function messageAnalysisForm(kind, id) {
  const config = state.bootstrap?.config || {}, defaults = mediaDefaults()[kind];
  const fields = kind === 'image'
    ? `${field('message-image-ocr', 'Ngôn ngữ OCR', `<select id="message-image-ocr" name="image_ocr_language">${selectOptions(OCR_LANGUAGES, defaults.ocr_language)}</select>`)}${check('message-image-vision', 'image_vision', 'Dùng mô hình thị giác', config.vision_configured && defaults.vision, config.vision_configured ? '' : 'disabled')}`
    : `${field('message-video-language', 'Ngôn ngữ lời nói', `<select id="message-video-language" name="video_language">${selectOptions([['vi', 'Tiếng Việt'], ['en', 'Tiếng Anh'], ['auto', 'Tự nhận diện']], defaults.language)}</select>`)}${field('message-video-model', 'Mô hình Whisper', `<select id="message-video-model" name="video_model">${selectOptions([['tiny', 'Whisper tiny'], ['base', 'Whisper base']], defaults.model)}</select>`)}${field('message-video-interval', 'Số giây mỗi khung hình', textInput('message-video-interval', 'video_interval', defaults.interval, 'type="number" min="0.5" max="60" step="0.5" required'))}${check('message-video-ocr', 'video_ocr', 'Đọc chữ trong khung hình', defaults.ocr)}${field('message-video-ocr-language', 'Ngôn ngữ OCR', `<select id="message-video-ocr-language" name="video_ocr_language">${selectOptions(OCR_LANGUAGES, defaults.ocr_language)}</select>`)}${check('message-video-vision', 'video_vision', 'Dùng mô hình thị giác', config.vision_configured && defaults.vision, config.vision_configured ? '' : 'disabled')}`;
  return `<form data-form="message-analyze" id="message-analyze-form"><h2 id="analyze-batch-title">Cấu hình phân tích ${kind === 'image' ? 'ảnh' : 'video'}</h2><fieldset class="analyze-group"><legend>${esc(id)}</legend><div class="form-grid analyze-config">${fields}</div>${!config.vision_configured ? '<p class="media-evidence-note">Chưa cấu hình mô hình thị giác.</p>' : ''}</fieldset><div class="form-actions"><button class="btn btn--primary" type="submit">Bắt đầu phân tích ${kind === 'image' ? 'ảnh' : 'video'}</button><button class="btn btn--secondary" type="button" data-action="analyze-batch-close">Hủy</button></div><p class="field-error" data-form-error role="alert" hidden></p></form>`;
}
function messageAnalysisLegend(ids) {
  if (ids.length === 1) return `Tin #${ids[0]}`;
  const shown = ids.slice(0, 6).map((id) => `#${id}`).join(', ');
  return `${ids.length} tin đã chọn: ${shown}${ids.length > 6 ? ', …' : ''}`;
}
export function openMessageAnalysis(ids, kind, trigger) {
  const wanted = (Array.isArray(ids) ? ids : [ids]).map(Number).filter((id) => Number.isSafeInteger(id) && id > 0);
  if (!wanted.length) { toast('Chưa chọn tin nhắn nào.', true); return; }
  if (wanted.length === 1 && messagePartActive({ id: wanted[0] }, { kind })) { toast('Phần này đang có tác vụ xử lý.', true); return; }
  const dialog = $('#analyze-batch'), content = $('#analyze-batch-content');
  if (!dialog || !content) { toast('Không mở được cửa sổ cấu hình phân tích.', true); return; }
  state.messageAnalysis = { ids: wanted, kind, db: state.db };
  state.analysisTrigger = trigger;
  content.innerHTML = messageAnalysisForm(kind, messageAnalysisLegend(wanted));
  fxOpenDialog(dialog);
}
export async function submitMessageAnalysis(form, raw) {
  const context = state.messageAnalysis;
  if (!context || context.db !== state.db || !$('#analyze-batch')?.open) { formError(form, 'Cấu hình đã hết hiệu lực. Đóng và mở lại từ tin nhắn.'); return; }
  const { ids, kind } = context;
  if (ids.length === 1 && messagePartActive({ id: ids[0] }, { kind })) { formError(form, 'Phần này đang có tác vụ xử lý.'); return; }
  // Selecting vision and submitting this dialog authorizes the configured endpoint.
  const allowRemote = raw[`${kind}_vision`] === true && state.bootstrap?.config?.vision_remote === true;
  const resolved = collectAnalyzeParams({ ...raw, [`${kind}_allow_remote`]: allowRemote, image: kind === 'image', video: kind === 'video', image_keep: false, video_keep: false, analyze_limit: 20 });
  if (resolved.error) { formError(form, resolved.error); return; }
  const config = resolved.params;
  const params = { part_type: kind, ocr_language: config[`${kind}_ocr_language`], vision: config[`${kind}_vision`], allow_remote: config[`${kind}_allow_remote`] };
  if (kind === 'video') Object.assign(params, { language: config.video_language, model: config.video_model, interval: config.video_interval, ocr: config.video_ocr });
  form.dataset.busy = 'true';
  const submit = $('button[type="submit"]', form);
  if (submit) submit.disabled = true;
  let sent = 0;
  try {
    for (const id of ids) {
      try { await postJob('message_extract', { ...params, message_id: id }); sent += 1; }
      catch (error) {
        formError(form, sent ? `Đã gửi ${sent}/${ids.length} tác vụ. ${error.message}` : error.message);
        return;
      }
    }
    state.messageSelection.clear();
    closeAnalyzeBatch(); closeDrawer();
    toast(`Đã tiếp nhận ${number(sent)} tác vụ phân tích ${kind === 'image' ? 'ảnh' : 'video'}.`);
    schedulePoll();
    await navigate('jobs');
  } finally { form.dataset.busy = 'false'; if (submit) submit.disabled = false; }
}
export function openAnalyzeBatch() {
  const dialog = $('#analyze-batch'), content = $('#analyze-batch-content');
  if (!list(state.collectSources).length) { toast('Chưa chọn nguồn nào để thu thập.', true); return; }
  if (!dialog || !content) { toast('Không mở được cửa sổ cấu hình phân tích.', true); return; }
  state.messageAnalysis = null;
  content.innerHTML = analyzeBatchForm();
  syncAnalyzeBatch();
  fxOpenDialog(dialog);
}
export function closeAnalyzeBatch() {
  const dialog = $('#analyze-batch');
  fxCloseDialog(dialog);
}
export function syncAnalyzeBatch() {
  const form = $('#collect-analyze-form');
  if (!form) return;
  const config = state.bootstrap?.config || {};
  for (const type of ['image', 'video']) {
    const enabled = $('[name="' + type + '"]', form)?.checked === true;
    const keep = $('[name="' + type + '_keep"]', form)?.checked === true;
    const panel = $('[data-config="' + type + '"]', form);
    if (panel) panel.hidden = !enabled || keep;
    const keepInput = $('[name="' + type + '_keep"]', form);
    if (keepInput) keepInput.disabled = !enabled;
    const vision = $('[name="' + type + '_vision"]', form)?.checked === true;
    const effectiveVision = enabled && (keep ? mediaDefaults()[type].vision && config.vision_configured : vision);
    const consent = $('[name="' + type + '_allow_remote"]', form);
    if (consent) consent.disabled = !config.vision_remote || !effectiveVision;
  }
}
export function collectAnalyzeParams(raw) {
  const defaults = mediaDefaults();
  const config = state.bootstrap?.config || {};
  const image = raw.image === true, video = raw.video === true;
  if (!image && !video) return { error: 'Chọn ít nhất một loại để phân tích: ảnh hoặc video.' };
  const limit = Math.floor(Number(raw.analyze_limit));
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > 200) return { error: 'Số phần phân tích mỗi loại phải là số nguyên trong khoảng 1–200.' };
  const params = { image, video, analyze_limit: limit };
  if (image) {
    const keep = raw.image_keep === true;
    params.image_ocr_language = keep ? defaults.image.ocr_language : String(raw.image_ocr_language || defaults.image.ocr_language);
    params.image_vision = keep ? defaults.image.vision : raw.image_vision === true;
    params.image_allow_remote = raw.image_allow_remote === true;
    if (params.image_vision && !config.vision_configured) return { error: 'Chưa cấu hình thị giác cho phần ảnh; hãy tắt thị giác hoặc cấu hình trước.' };
    if (params.image_vision && config.vision_remote && !params.image_allow_remote) return { error: 'Cần đồng ý gửi ảnh tới model từ xa cho phần ảnh.' };
    if (!params.image_vision) params.image_allow_remote = false;
  }
  if (video) {
    const keep = raw.video_keep === true;
    params.video_language = keep ? defaults.video.language : String(raw.video_language || defaults.video.language);
    params.video_model = keep ? defaults.video.model : String(raw.video_model || defaults.video.model);
    params.video_interval = keep ? defaults.video.interval : Number(raw.video_interval ?? defaults.video.interval);
    params.video_ocr = keep ? defaults.video.ocr : raw.video_ocr === true;
    params.video_ocr_language = keep ? defaults.video.ocr_language : String(raw.video_ocr_language || defaults.video.ocr_language);
    params.video_vision = keep ? defaults.video.vision : raw.video_vision === true;
    params.video_allow_remote = raw.video_allow_remote === true;
    if (params.video_vision && !config.vision_configured) return { error: 'Chưa cấu hình thị giác cho phần video; hãy tắt thị giác hoặc cấu hình trước.' };
    if (params.video_vision && config.vision_remote && !params.video_allow_remote) return { error: 'Cần đồng ý gửi khung hình tới model từ xa cho phần video.' };
    if (!params.video_vision) params.video_allow_remote = false;
    if (!(params.video_interval >= 0.5 && params.video_interval <= 60)) return { error: 'Số giây mỗi khung hình phải trong khoảng 0.5–60.' };
  }
  return { params };
}
const OCR_LANGUAGES = [['vie+eng', 'Tiếng Việt + Tiếng Anh'], ['vie', 'Tiếng Việt'], ['eng', 'Tiếng Anh']];
function ocrLanguageField(prefix, value = 'vie+eng') {
  return field(`${prefix}-ocr-language`, 'Ngôn ngữ chữ trong ảnh (OCR)', `<select id="${prefix}-ocr-language" name="ocr_language">${selectOptions(OCR_LANGUAGES, value)}</select>`);
}
function mediaSeconds(value) {
  if (typeof value !== 'number' && !(typeof value === 'string' && /^\d+(?:\.\d+)?$/.test(value))) return null;
  const time = Number(value);
  return Number.isFinite(time) && time >= 0 ? time : null;
}
function mediaTimestamp(value) {
  const time = mediaSeconds(value);
  if (time === null) return 'Chưa rõ thời điểm';
  const ticks = Math.round(time * 1000), seconds = Math.floor(ticks / 1000);
  const hours = Math.floor(seconds / 3600), minutes = Math.floor(seconds / 60) % 60;
  const fraction = ticks % 1000 ? `.${String(ticks % 1000).padStart(3, '0').replace(/0+$/, '')}` : '';
  return `${hours ? `${String(hours).padStart(2, '0')}:` : ''}${String(minutes).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}${fraction}`;
}
const mediaText = (value) => typeof value === 'string' ? value.trim() : '';
function mediaStageNote(stage, noun, hasText = false) {
  if (!stage || typeof stage !== 'object') return hasText ? '' : `Chưa có kết quả ${noun}.`;
  if (stage.status === 'error' && noun === 'thị giác') return `${visionErrorText(stage.reason || stage.error_code, stage.diagnostics)}${hasText ? ' Chỉ hiển thị phần đã lưu trước lỗi.' : ''}`;
  if (stage.status === 'error') return `${noun} gặp lỗi${stage.reason || stage.error_code ? ` (${stage.reason || stage.error_code})` : ''}.${hasText ? ' Chỉ hiển thị phần đã lưu trước lỗi.' : ' Chưa có nội dung cho phần này.'}`;
  if (stage.status === 'skipped') return `Chưa chạy ${noun} trong bản phân tích này.`;
  if (stage.status === 'no_audio') return 'Bản phân tích không ghi nhận luồng âm thanh.';
  if (hasText) return '';
  return stage.status === 'success' ? `Không có nội dung ${noun} được ghi nhận ở phần này.` : `Chưa có kết quả ${noun}.`;
}
function mediaDisclosure(label, content, stage, noun) {
  const note = mediaStageNote(stage, noun, Boolean(content));
  const state = stage?.status === 'error' ? 'Có lỗi' : stage?.status === 'skipped' ? 'Chưa chạy' : !content ? 'Chưa có nội dung' : '';
  return `<details class="media-disclosure"><summary><span>${esc(label)}</span>${state ? `<span class="media-disclosure-state">${esc(state)}</span>` : ''}</summary><div class="media-disclosure-body">${note ? `<p class="media-evidence-note${stage?.status === 'error' ? ' media-evidence-note--error' : ''}">${esc(note)}</p>` : ''}${content}</div></details>`;
}
function mediaParagraphs(texts) {
  return texts.filter(Boolean).map((text) => `<p class="media-evidence-text">${esc(text)}</p>`).join('');
}
function visionParagraphs(frames) {
  return frames.map((frame) => {
    const original = mediaText(typeof frame === 'string' ? frame : frame?.description), vi = mediaText(frame?.description_vi);
    return vi ? `<div class="vision-bilingual"><div><strong>Tiếng Việt</strong>${mediaParagraphs([vi])}</div><div><strong>Tiếng Anh (bản gốc)</strong>${mediaParagraphs([original])}</div></div>` : mediaParagraphs([original]);
  }).join('');
}
function translationButton(kind, analysis) {
  return canAdmin() && analysis.vision_translatable ? `<button type="button" class="btn btn--secondary" data-action="${kind}-translate" data-id="${esc(analysis.id)}">Dịch mô tả sang tiếng Việt</button>` : '';
}
function mediaAnalysisHeader(kind, analysis, classifications) {
  return `<header class="media-result-header"><div><h3>Bản phân tích #${esc(analysis.id)}</h3>${statusBadge(analysis.status)}</div><div class="media-result-verdicts">${mediaClassifications(kind, analysis, classifications)}</div></header>${analysis.error_code ? `<p class="media-evidence-note media-evidence-note--error">${esc(visionErrorText(analysis.error_code, analysis.vision?.diagnostics))} · Chỉ hiển thị nội dung đã lưu.</p>` : ''}${analysis.status === 'partial' ? '<p class="media-evidence-note">Bản phân tích thiếu một phần. Phần chưa xử lý không có nghĩa nội dung an toàn.</p>' : ''}`;
}
function imageDetails(analysis, classifications) {
  const url = safeMediaUrl(analysis.source_url);
  const visionText = visionParagraphs(list(analysis.vision?.frames));
  const retry = ['error', 'partial'].includes(analysis.status) && analysis.vision?.status === 'error'
    ? analysis.newer_analysis_id
      ? `<p class="muted">Đã có bản phân tích mới hơn <a href="#image?tab=results&amp;analysis=${esc(analysis.newer_analysis_id)}">#${esc(analysis.newer_analysis_id)}</a></p>`
      : canAdmin() ? `<button type="button" class="btn btn--primary" data-action="image-reanalyze" data-id="${esc(analysis.id)}">Phân tích lại</button>` : ''
    : '';
  return `${mediaAnalysisHeader('image', analysis, classifications)}${retry}${translationButton('image', analysis)}<figure class="media-evidence-card media-evidence-card--image">${url ? `<img class="media-evidence-image" src="${esc(url)}" alt="Ảnh của bản phân tích #${esc(analysis.id)}" loading="lazy">` : '<div class="media-evidence-missing">Ảnh gốc không còn khả dụng. Nội dung trích xuất vẫn được giữ bên dưới.</div>'}<figcaption class="media-evidence-caption">${mediaDisclosure('Văn bản OCR', mediaParagraphs([mediaText(analysis.ocr?.text)]), analysis.ocr, 'OCR')}${mediaDisclosure('Mô tả thị giác', visionText, analysis.vision, 'thị giác')}</figcaption></figure>`;
}
function videoEvidence(analysis) {
  const local = analysis.local_ocr, visual = analysis.vision, transcript = analysis.transcript;
  const times = [...list(analysis.frames).map((f) => f?.timestamp), ...list(analysis.evidence?.frames_sampled),
    ...list(local?.frames).map((f) => f?.timestamp), ...list(visual?.frames).map((f) => f?.timestamp)]
    .map(mediaSeconds).filter((time) => time !== null).sort((a, b) => a - b);
  const frames = [];
  for (const time of times) if (!frames.length || Math.abs(time - frames.at(-1).timestamp) > 0.001) frames.push({ timestamp: time, url: '', speech: [], ocr: [], vision: [] });
  const atTime = (time) => time === null ? null : frames.find((frame) => Math.abs(frame.timestamp - time) <= 0.001);
  for (const raw of list(analysis.frames)) {
    const url = safeMediaUrl(raw?.url), time = mediaSeconds(raw?.timestamp);
    if (!url) continue;
    const frame = atTime(time);
    if (frame) frame.url ||= url;
    else frames.push({ timestamp: null, url, speech: [], ocr: [], vision: [] });
  }
  const unassignedOcr = [], unassignedVision = [];
  for (const [raws, key, field, unassigned] of [[list(local?.frames), 'ocr', 'text', unassignedOcr], [list(visual?.frames), 'vision', 'description', unassignedVision]]) {
    for (const raw of raws) {
      const text = key === 'vision' && mediaText(raw?.description_vi) ? raw : mediaText(raw?.[field]);
      if (!text) continue;
      const frame = atTime(mediaSeconds(raw?.timestamp));
      if (frame) frame[key].push(text); else unassigned.push(text);
    }
  }
  const duration = mediaSeconds(analysis.sampling?.video_duration ?? analysis.evidence?.duration_seconds);
  // Sampling timestamps, including missing thumbnails, bound speech windows. Never join by array index.
  const timed = frames.filter((frame) => frame.timestamp !== null);
  timed.forEach((frame, index) => { frame.end = timed[index + 1]?.timestamp ?? (duration !== null && duration > frame.timestamp ? duration : Infinity); });
  const speechUnassigned = [];
  for (const raw of list(transcript?.segments)) {
    const text = mediaText(raw?.text), start = mediaSeconds(raw?.start), end = mediaSeconds(raw?.end);
    if (!text) continue;
    const segment = { text, start, end };
    if (start === null || end === null || end < start) { speechUnassigned.push(segment); continue; }
    const matching = timed.filter((frame) => end === start ? start >= frame.timestamp && start < frame.end : start < frame.end && end > frame.timestamp);
    matching.forEach((frame) => frame.speech.push(segment));
    // Keep segments outside sampled ranges available instead of assigning them to a nearby image.
    if (!matching.length || start < timed[0]?.timestamp || (duration !== null && end > duration)) speechUnassigned.push(segment);
  }
  const fullText = !list(transcript?.segments).some((s) => mediaText(s?.text)) ? mediaText(typeof transcript === 'string' ? transcript : transcript?.text) : '';
  const fullOcr = !list(local?.frames).some((f) => mediaText(f?.text)) ? mediaText(local?.text) : '';
  return { frames, speechUnassigned, fullText, unassignedOcr, unassignedVision, fullOcr };
}
function speechParagraphs(segments) {
  return segments.map((segment) => `<p class="media-evidence-text">${segment.start !== null && segment.end !== null && segment.end >= segment.start ? `<span class="media-segment-time">${esc(mediaTimestamp(segment.start))}–${esc(mediaTimestamp(segment.end))}</span>` : ''}${esc(segment.text)}</p>`).join('');
}
function mediaClassifications(kind, analysis, classifications) {
  const key = kind === 'image' ? 'image_analysis_id' : 'video_analysis_id';
  return list(classifications).filter((item) => String(item[key]) === String(analysis.id)).map((item) => `<div class="activity-row">${labelBadge(item.label, item.status)}${statusBadge(item.status)}<span class="source-meta">${esc(item.model || '')} ${esc(item.error_code || '')}</span></div>`).join('') || '<p class="muted">Chưa có kết quả phân loại Jev được lưu.</p>';
}
function mediaClassificationForm(kind, analyses) {
  const idField = kind === 'image' ? 'image_id' : 'analysis_id';
  const label = kind === 'image' ? 'ảnh' : 'video';
  return `<form data-form="${kind}_classify"><div class="form-grid">${field(`${kind}-classify-id`, 'Bản phân tích đã lưu', `<select id="${kind}-classify-id" name="${idField}" required>${selectOptions(analyses.length ? analyses.map((a) => [a.id, `#${a.id} · ${STATUS_NAMES[a.status] || a.status}`]) : [['', 'Chưa có phân tích']], state.params.get('analysis') || analyses[0]?.id)}</select>`)}</div>${formEnd(`Phân loại ${label} với Jev`, 'Một yêu cầu Jev cho bản phân tích được chọn; bản ghi thiếu một phần sẽ được đánh dấu khi gửi.')}</form>`;
}
export function mediaLibrary(view, data) {
  const allFiles = list(data?.files);
  const sources = new Map(list(data?.sources).filter((source) => source && /^[1-9]\d*$/.test(String(source.id))).map((source) => [String(source.id), source]));
  const sourceIds = (file) => list(file.source_ids).map(String).filter((id) => sources.has(id));
  const linkedIds = new Set(allFiles.flatMap(sourceIds));
  const options = [['', 'Tất cả nguồn']];
  for (const [id, source] of sources) {
    if (!linkedIds.has(id)) continue;
    const identity = source.username ? `@${String(source.username).replace(/^@/, '')}` : `${SOURCE_KINDS[source.kind] || 'Nguồn'} ${source.telegram_id || id}`;
    options.push([`source:${id}`, source.title ? `${source.title} · ${identity}` : identity]);
  }
  const labels = options.map(([, label]) => label);
  for (const option of options) {
    if (option[0] && labels.filter((label) => label === option[1]).length > 1) option[1] += ` · #${option[0].slice(7)}`;
  }
  if (allFiles.some((file) => !sourceIds(file).length)) options.push(['unlinked', 'Chưa gắn nguồn']);
  const key = mediaDraftKey(view), saved = state.librarySources.get(key) || '';
  const source = options.some(([value]) => value === saved) ? saved : '';
  state.librarySources.set(key, source);
  const files = allFiles.filter((file) => !source || (source === 'unlinked' ? !sourceIds(file).length : sourceIds(file).includes(source.slice(7))));
  return { files, options, source, analyses: list(data?.analyses) };
}
// One post link → its photo/video (optionally the whole album) into media/telegram_downloads.
export function mediaDownloadPanel(view) {
  const id = `${view}-download`;
  return panel('Tải ảnh/video từ Telegram', 'Dán liên kết bài đăng; dùng phiên Telegram đã đăng nhập.', `<form data-form="download"><input type="hidden" name="library" value="${view === 'image' ? 'image' : 'video'}"><div class="form-grid">${field(`${id}-url`, 'Liên kết bài đăng chứa ảnh hoặc video', textInput(`${id}-url`, 'url', '', 'type="url" required placeholder="https://t.me/kenh/123"'), 'Ảnh, ảnh gửi dạng file (JPG/PNG/WebP/GIF) hoặc video. Không tải tài liệu khác hay nội dung được bảo vệ.', true)}${check(`${id}-album`, 'album', 'Tải cả album của bài (tối đa 10 ảnh/video)', true)}</div>${formEnd('Tải media', 'Dùng mạng; video có thể nặng. File đã có sẽ không bị ghi đè.', false)}</form>`);
}
function mediaLibraryControls(view, library, selected) {
  const label = view === 'image' ? 'Ảnh' : 'Video';
  const thumbs = library.files.map((file) => {
    const url = mediaUrl(file.path), name = file.name || file.path;
    const caption = file.name || String(file.path).split(/[\\/]/).pop();
    const poster = view === 'video' && url ? list(library.analyses)
      .filter((analysis) => analysis.source_path === file.path)
      .map((analysis) => safeMediaUrl(analysis.frames?.[0]?.url)).find(Boolean) : '';
    const visual = !url ? '<span class="media-thumb-missing" aria-hidden="true"></span>'
      : view === 'image' || poster ? `<img src="${esc(poster || url)}" alt="" loading="lazy" decoding="async">`
        : `<video muted playsinline preload="none" data-thumb-src="${esc(url)}#t=0.5" aria-hidden="true"></video>`;
    return `<button type="button" class="media-thumb${file.path === selected ? ' is-selected' : ''}" role="option" aria-selected="${file.path === selected}" data-action="select-${view}-file" data-path="${esc(file.path)}" title="${esc(name)}"><span class="media-thumb-visual">${visual}${view === 'video' ? '<span class="media-thumb-play" aria-hidden="true"></span>' : ''}</span><span class="media-thumb-caption">${esc(caption)}</span></button>`;
  }).join('');
  return `<div class="media-library-filters">${field(`${view}-source-filter`, 'Nguồn thu thập', `<select id="${view}-source-filter">${selectOptions(library.options, library.source)}</select>`)}</div>${library.files.length ? `<div id="${view}-file-grid" class="media-thumb-grid" role="listbox" aria-label="Chọn ${label.toLowerCase()}">${thumbs}</div>` : `<p class="muted">Chưa có ${label.toLowerCase()}</p>`}`;
}
let mediaThumbObserver = null;
export function stopMediaThumbnails() {
  mediaThumbObserver?.disconnect();
  mediaThumbObserver = null;
}
export function mountMediaThumbnails(root) {
  stopMediaThumbnails();
  const grid = root.querySelector('#video-file-grid');
  if (!grid) return;
  const load = (video) => {
    if (!video.dataset.thumbSrc) return;
    video.preload = 'metadata';
    video.src = video.dataset.thumbSrc;
    delete video.dataset.thumbSrc;
  };
  const videos = grid.querySelectorAll('video[data-thumb-src]');
  if (typeof IntersectionObserver === 'undefined') { videos.forEach(load); return; }
  mediaThumbObserver = new IntersectionObserver((entries, observer) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      load(entry.target);
      observer.unobserve(entry.target);
    }
  }, { root: grid, rootMargin: '200px' });
  videos.forEach((video) => mediaThumbObserver.observe(video));
}
export async function changeMediaLibrarySource(view, value) {
  state.librarySources.set(mediaDraftKey(view), value);
  const { files } = mediaLibrary(view, view === 'image' ? state.images : state.videos);
  const property = view === 'image' ? 'selectedImage' : 'selectedVideo';
  if (!files.some((file) => file.path === state[property])) state[property] = files[0]?.path || '';
  const path = $(`#${view}-analysis-path`);
  if (path) path.value = state[property];
  const db = state.db, loading = loadView({ quiet: true }), revision = state.revision;
  await loading;
  if (state.db === db && state.view === view && state.revision === revision) $(`#${view}-source-filter`)?.focus();
}
export async function renderImage(signal) {
  const revision = state.revision, db = state.db;
  const requested = state.params.get('analysis');
  const data = await api(`images${/^[1-9][0-9]*$/.test(requested || '') ? `?analysis=${encodeURIComponent(requested)}` : ''}`, { signal });
  if (signal?.aborted || revision !== state.revision || db !== state.db) return '';
  state.images = data;
  const files = list(data.files), analyses = list(data.analyses), libraryData = mediaLibrary('image', data);
  if (!libraryData.files.some((file) => file.path === state.selectedImage)) state.selectedImage = libraryData.files[0]?.path || '';
  const selected = libraryData.files.find((file) => file.path === state.selectedImage);
  const selectedId = state.params.get('analysis') || analyses[0]?.id;
  const analysis = analyses.find((item) => String(item.id) === String(selectedId));
  const config = state.bootstrap?.config || {};
  const defaults = mediaDefaults();
  const preview = selected && mediaUrl(selected.path) ? `<img class="image-preview" src="${esc(mediaUrl(selected.path))}" alt="Ảnh cục bộ ${esc(selected.name)}">` : empty('Chưa có ảnh cục bộ', 'Đặt ảnh có quyền xử lý vào thư mục media rồi làm mới. Không nhận đường dẫn ngoài thư mục này.');
  const details = analysis ? `<div class="${String(state.params.get('analysis')) === String(analysis.id) ? 'card-highlight' : ''}" id="analysis-${esc(analysis.id)}">${imageDetails(analysis, data.classifications)}</div>` : empty('Chưa có phân tích ảnh', 'Chạy OCR cục bộ để lưu chữ nhận diện.');
  const library = `<div class="section-stack">${panel('Thư viện ảnh', '', `${mediaLibraryControls('image', libraryData, state.selectedImage)}${preview}`)}${mediaDownloadPanel('image')}</div>`;
  const analyze = `${keyWarning()}${info('OCR mặc định chỉ dùng Tesseract trên máy, không gọi mô hình. Bỏ qua thị giác ngữ nghĩa tạo kết quả thiếu một phần. Không có chữ nhận diện không có nghĩa ảnh an toàn.')}${!config.tesseract_available ? info('Chưa tìm thấy Tesseract trên PATH máy chủ. Nếu thiếu engine hoặc gói ngôn ngữ, tác vụ sẽ ghi lỗi rõ ràng; không tự tải gói.') : ''}${panel('Đọc ảnh bằng OCR', 'PNG, JPEG, WebP · Việt + Anh mặc định · OCR 30 giây.', `<form data-form="image_analyze"><div class="form-grid">${field('image-analysis-path', 'Ảnh cần phân tích', `<select id="image-analysis-path" name="path" required>${selectOptions(files.length ? files.map((f) => [f.path, f.path]) : [['', 'Chưa có ảnh']], state.selectedImage)}</select>`)}${ocrLanguageField('image', defaults.image.ocr_language)}${check('image-vision', 'vision', 'Bật thêm thị giác ngữ nghĩa · theo cấu hình thị giác đã lưu', config.vision_configured ? defaults.image.vision : false, config.vision_configured ? '' : 'disabled')}${config.vision_remote ? check('image-allow-remote', 'allow_remote', 'Tôi đồng ý gửi ảnh tới model từ xa (có thể tính phí)', false, 'disabled') : ''}</div>${!config.vision_configured ? '<p class="hint">Chưa cấu hình thị giác. Để tùy chọn tắt nếu chỉ đọc chữ.</p>' : ''}${config.vision_remote ? info('Mô hình thị giác đang ở xa: ảnh sẽ rời máy này và có thể phát sinh chi phí. Cần tự xác nhận đồng ý cho từng tác vụ.') : ''}${formEnd('Chạy OCR ảnh', 'Cấu hình gửi thành công được lưu làm mặc định cho lần sau. Không tự tải mô hình; quyền gửi ảnh tới endpoint từ xa phải xác nhận riêng.')}</form>`)}`;
  const results = `${keyWarning()}${panel('Phân tích ảnh đã lưu', `${number(analyses.length)} bản ghi gần đây`, `${canAdmin() && data.failed_count ? `<button type="button" class="btn btn--secondary" data-action="image-reanalyze-failed" data-count="${esc(data.failed_count)}">Phân tích lại các ảnh lỗi</button>` : ''}${analyses.length ? field('saved-image-analysis', 'Chọn bản phân tích', `<select id="saved-image-analysis">${selectOptions(analyses.map((a) => [a.id, `#${a.id} · ${a.source_path || 'Media không khả dụng'}`]), selectedId)}</select>`) : ''}${details}`)}${panel('Phân loại ảnh · hành động riêng', 'Jev nhận bằng chứng đã lưu; không tự gửi khi chạy OCR.', mediaClassificationForm('image', analyses))}`;
  return `<div class="image-workspace section-stack">${workspaceTabs('image')}${workspaceTabPanel('image', 'library', library)}${workspaceTabPanel('image', 'analyze', analyze)}${workspaceTabPanel('image', 'results', results)}</div>`;
}
function videoDetails(analysis, classifications) {
  const evidence = videoEvidence(analysis);
  const cards = evidence.frames.map((frame) => {
    const time = mediaTimestamp(frame.timestamp);
    const speech = speechParagraphs(frame.speech);
    const window = frame.timestamp === null ? '' : `Khoảng ${time}${Number.isFinite(frame.end) ? `–${mediaTimestamp(frame.end)}` : ' trở đi'}. Ghép theo thời gian, không gán lời nói cho cảnh.`;
    return `<figure class="media-evidence-card" data-frame-time="${esc(frame.timestamp ?? 'unknown')}">${frame.url ? `<img class="media-evidence-image" src="${esc(frame.url)}" alt="Khung hình tại ${esc(time)}" loading="lazy">` : '<div class="media-evidence-missing">Không còn ảnh khung hình tại mốc này.</div>'}<figcaption class="media-evidence-caption"><h4 class="media-frame-time">${esc(time)}</h4>${mediaDisclosure('Văn bản giọng nói', `${speech && window ? `<p class="media-evidence-note">${esc(window)}</p>` : ''}${speech}`, analysis.transcript, 'lời nói')}${mediaDisclosure('Văn bản OCR', mediaParagraphs(frame.ocr), analysis.local_ocr, 'OCR')}${mediaDisclosure('Mô tả thị giác', visionParagraphs(frame.vision), analysis.vision, 'thị giác')}</figcaption></figure>`;
  }).join('');
  const looseSpeech = speechParagraphs(evidence.speechUnassigned) + mediaParagraphs([evidence.fullText]);
  const looseOcr = mediaParagraphs([...evidence.unassignedOcr, evidence.fullOcr]);
  const looseVision = visionParagraphs(evidence.unassignedVision);
  const loose = looseSpeech || looseOcr || looseVision || !cards ? `<div class="media-unassigned">${looseSpeech || !cards ? mediaDisclosure('Giọng nói toàn video / chưa ghép thời điểm', looseSpeech, analysis.transcript, 'lời nói') : ''}${looseOcr || !cards ? mediaDisclosure('OCR chưa ghép khung hình', looseOcr, analysis.local_ocr, 'OCR') : ''}${looseVision || !cards ? mediaDisclosure('Mô tả chưa ghép khung hình', looseVision, analysis.vision, 'thị giác') : ''}</div>` : '';
  return `${mediaAnalysisHeader('video', analysis, classifications)}${translationButton('video', analysis)}${loose}${cards ? `<div class="media-evidence-grid">${cards}</div>` : '<p class="media-evidence-note">Chưa có khung hình có thể hiển thị.</p>'}`;
}
export async function renderVideo(signal) {
  const revision = state.revision, db = state.db;
  const data = await api('videos', { signal });
  if (signal?.aborted || revision !== state.revision || db !== state.db) return '';
  state.videos = data;
  const files = list(data.files), analyses = list(data.analyses), libraryData = mediaLibrary('video', data);
  if (!libraryData.files.some((file) => file.path === state.selectedVideo)) state.selectedVideo = libraryData.files[0]?.path || '';
  const selected = libraryData.files.find((file) => file.path === state.selectedVideo);
  const selectedAnalysisId = state.params.get('analysis') || analyses[0]?.id;
  const selectedAnalysis = analyses.find((analysis) => String(analysis.id) === String(selectedAnalysisId));
  const fileOptions = files.map((file) => [file.path, file.name || file.path]);
  const player = selected && mediaUrl(selected.path) ? `<video class="video-thumb" controls playsinline preload="metadata" src="${esc(mediaUrl(selected.path))}" aria-label="Xem video ${esc(selected.name)}"></video><div class="source-meta">${esc(selected.name)} · ${number(selected.size)} byte · ${esc(date(selected.modified))}</div>` : empty('Chưa có video cục bộ', 'Tải một video từ đường dẫn tin nhắn Telegram để bắt đầu.');
  const config = state.bootstrap?.config || {};
  const defaults = mediaDefaults();
  const library = `<div class="split-grid">${panel('Thư viện video', '', `${mediaLibraryControls('video', libraryData, state.selectedVideo)}<div id="video-player">${player}</div>`)}
${mediaDownloadPanel('video')}</div>`;
  const analyze = `${keyWarning()}${!config.whisper_available ? info('Whisper chưa sẵn sàng trong môi trường máy chủ. Phân tích giọng nói có thể báo lỗi hoặc thiếu bước.') : ''}${!config.vision_configured ? info('Chưa có cấu hình mô hình thị giác. Bạn có thể bỏ qua; kết quả phải ghi nhận khoảng trống này ngay cả khi OCR thành công.') : ''}${config.vision_remote ? info('Mô hình thị giác đang ở xa: khung hình sẽ rời máy này và có thể phát sinh chi phí. Cần tự xác nhận đồng ý cho từng tác vụ.') : ''}${panel('Phân tích lời nói và khung hình', 'Chọn file đã lưu. Lấy khung theo số giây, không tự tải model.', `<form data-form="video_analyze"><div class="form-grid">${field('video-analysis-path', 'File cần phân tích', `<select id="video-analysis-path" name="path" required>${selectOptions(fileOptions.length ? fileOptions : [['', 'Chưa có video']], state.selectedVideo)}</select>`)}${field('video-language', 'Ngôn ngữ lời nói', `<select id="video-language" name="language" required>${selectOptions([['vi', 'Tiếng Việt'], ['en', 'Tiếng Anh'], ['auto', 'Tự nhận diện']], defaults.video.language)}</select>`)}${field('video-whisper-model', 'Mô hình Whisper cục bộ', `<select id="video-whisper-model" name="model">${selectOptions([['tiny', 'Whisper tiny'], ['base', 'Whisper base']], defaults.video.model)}</select>`)}${field('video-interval', 'Số giây mỗi khung hình', textInput('video-interval', 'interval', defaults.video.interval, 'type="number" min="0.5" max="60" step="0.5" required'))}${check('video-ocr', 'ocr', 'Đọc chữ trong khung hình bằng Tesseract cục bộ', defaults.video.ocr)}${ocrLanguageField('video', defaults.video.ocr_language)}${check('video-vision', 'vision', 'Sử dụng mô hình thị giác', config.vision_configured ? defaults.video.vision : false, config.vision_configured ? '' : 'disabled')}</div>${formEnd('Phân tích video', 'Cấu hình gửi thành công được lưu làm mặc định cho lần sau. OCR không thay thế thị giác ngữ nghĩa.')}</form>`)}`;
  const results = `${keyWarning()}${panel('Bản phân tích đã lưu', `${number(analyses.length)} bản phân tích · ${number(list(data.classifications).length)} kết quả phân loại`, `${analyses.length ? field('saved-video-analysis', 'Xem bản phân tích', `<select id="saved-video-analysis" data-action="select-analysis">${selectOptions(analyses.map((analysis) => [analysis.id, `#${analysis.id} · ${analysis.source_path || ''} · ${STATUS_NAMES[analysis.status] || analysis.status}`]), selectedAnalysisId)}</select>`) : ''}${selectedAnalysis ? `<div class="${String(state.params.get('analysis')) === String(selectedAnalysis.id) ? 'card-highlight' : ''}" id="analysis-${esc(selectedAnalysis.id)}">${videoDetails(selectedAnalysis, data.classifications)}</div>` : empty('Chưa có phân tích video', 'Phân tích một file trong thư viện để xem bằng chứng và trạng thái tại đây.')}`)}${panel('Phân loại một bản phân tích', 'Chỉ dùng analysis ID đã lưu, không gán nhãn từ tên file.', mediaClassificationForm('video', analyses))}`;
  return `<div class="video-workspace section-stack">${workspaceTabs('video')}${workspaceTabPanel('video', 'library', library)}${workspaceTabPanel('video', 'analyze', analyze)}${workspaceTabPanel('video', 'results', results)}</div>`;
}


export async function retryImageAnalysis(target, batch = false, imageId = target.dataset.id) {
  const config = state.bootstrap?.config || {};
  if (!canAdmin() || !batch && (!Number.isSafeInteger(Number(imageId)) || Number(imageId) < 1)) return;
  const kind = batch ? 'image_reanalyze_failed' : 'image_reanalyze';
  const count = batch ? Math.min(20, Number(target.dataset.count) || 20) : 1;
  const params = { allow_remote: config.vision_remote === true, ...(batch ? { limit: count } : { image_id: Number(imageId) }) };
  if (!confirmJob(kind, params)) return;
  target.disabled = true;
  try {
    const job = await postJob(kind, params);
    toast(`Đã tiếp nhận tác vụ #${job.id}. Khi hoàn tất, làm mới và chọn bản phân tích mới nhất.`);
    schedulePoll();
  } finally { target.disabled = false; }
}

export async function translateAnalysis(target, kind) {
  const id = Number(target.dataset.id);
  if (!canAdmin() || !['image', 'video'].includes(kind) || !Number.isSafeInteger(id) || id < 1) return;
  const analysis = list((kind === 'image' ? state.images : state.videos)?.analyses).find((item) => Number(item.id) === id);
  if (!analysis?.vision_translatable) return;
  const count = list(analysis.vision?.frames).filter((frame) => mediaText(frame?.description) && !mediaText(frame?.description_vi)).length;
  const config = state.bootstrap?.config || {};
  if (!window.confirm(`Dịch mô tả sang tiếng Việt: chỉ gửi văn bản mô tả (không gửi ảnh) tới mô hình đã cấu hình. Có thể phát sinh chi phí. Tối đa ${Math.ceil(count / 20)} yêu cầu dịch (chưa kể thử lại khi lỗi). Tiếp tục?`)) return;
  target.disabled = true;
  try {
    const job = await postJob(`${kind}_translate`, { [`${kind}_id`]: id, allow_remote: config.vision_remote === true });
    toast(`Đã tiếp nhận tác vụ dịch #${job.id}.`);
    schedulePoll();
  } finally { target.disabled = false; }
}
