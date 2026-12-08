/** Offline UI contracts for retry consent, roles, saved errors, and history links. */
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';
const loaded = new Set();
async function bundle(url) {
  if (loaded.has(url.href)) return '';
  loaded.add(url.href);
  const source = await readFile(url, 'utf8');
  let dependencies = '';
  for (const match of source.matchAll(/^(?:import|export) \{[^\n]+\} from '([^']+)';$/gm)) dependencies += await bundle(new URL(match[1], url));
  return dependencies + source.replace(/^(?:import|export) \{[^\n]+\} from '[^']+';\n/gm, '') + '\n';
}
const nodes = new Map(), requests = [], confirmations = [];
const node = () => ({ textContent: '', innerHTML: '', hidden: false, classList: { add() {}, remove() {}, toggle() {} }, setAttribute() {}, querySelector() { return null; }, querySelectorAll() { return []; } });
const document = { readyState: 'loading', hidden: false, addEventListener() {}, querySelector(selector) { if (!nodes.has(selector)) nodes.set(selector, node()); return nodes.get(selector); }, querySelectorAll() { return []; } };
let confirm = true;
const analysis = { id: 38, status: 'error', error_code: 'rate_limited', source_url: '/api/media?path=original.png',
  ocr: { status: 'success', text: 'Saved OCR' }, vision: { status: 'error', reason: 'rate_limited', diagnostics: { attempts: 3, http_status: 429 } } };
const context = vm.createContext({ document, console, URL, URLSearchParams, AbortController, Intl,
  location: { origin: 'http://localhost', hash: '#image?tab=results' },
  window: { addEventListener() {}, confirm(text) { confirmations.push(text); return confirm; } },
  setTimeout() { return 1; }, clearTimeout() {},
  fetch: async (url, options = {}) => {
    requests.push({ url, ...options });
    const data = options.method === 'POST' ? { job: { id: 'new-job', status: 'queued' } } : { files: [], analyses: [analysis], classifications: [], failed_count: 2 };
    return { ok: true, status: 200, json: async () => data };
  },
});
const source = await bundle(new URL('../src/telegram_demo/dashboard/app.js', import.meta.url));
vm.runInContext(source.replace(/^export (?=(?:async )?function|const|let|class)/gm, '') + '\nglobalThis.test = { state, visionErrorText, renderImage, imageDetails, videoDetails, messagePartNotice, messagePartActions, actionAllowed, retryImageAnalysis, confirmJob };', context);
const ui = context.test;
ui.state.bootstrap = { token: 'csrf-token', config: { vision_remote: true, vision_configured: true } };
ui.state.db = 'fixture.sqlite3';
ui.state.view = 'image';
ui.state.params = new URLSearchParams('tab=results');
let html = await ui.renderImage();
assert(html.includes('Phân tích lại các ảnh lỗi') && html.includes('data-action="image-reanalyze"'));
assert(html.includes('HTTP 429') && html.includes('sau 3 lần thử') && html.includes('đợi vài phút rồi bấm Phân tích lại'));
for (const code of ['vision_timeout', 'network_error', 'provider_unavailable', 'http_error']) {
  assert(!ui.visionErrorText(code).includes('undefined'));
  assert(ui.visionErrorText(code).length > 10);
}
assert(ui.visionErrorText('http_error', { http_status: '<script>' }).includes('Lỗi HTTP'));
assert(!ui.visionErrorText('http_error', { http_status: '<script>' }).includes('<script>'));
assert(ui.videoDetails({ ...analysis, frames: [], transcript: {}, evidence: {} }, []).includes('HTTP 429'));
assert(ui.messagePartNotice({ kind: 'image', status: 'partial', error_code: 'rate_limited', diagnostics: { attempts: 3, http_status: 429 } }).includes('sau 3 lần thử'));
assert(ui.messagePartActions({ id: 1 }, { kind: 'image', status: 'partial', analysis_status: 'error', analysis_id: 38 }).includes('Phân tích lại'));
assert(ui.imageDetails({ ...analysis, newer_analysis_id: 44 }, []).includes('Đã có bản phân tích mới hơn'));
assert(!ui.imageDetails({ ...analysis, newer_analysis_id: 44 }, []).includes('data-action="image-reanalyze"'));
confirm = false;
const target = { dataset: { id: '38', count: '2' }, disabled: false };
requests.length = 0;
await ui.retryImageAnalysis(target);
assert.equal(requests.length, 0, 'cancelled paid consent never submits');
confirm = true;
await ui.retryImageAnalysis(target);
let body = JSON.parse(requests.at(-1).body);
assert.equal(body.kind, 'image_reanalyze');
assert.equal(body.params.image_id, 38);
assert.equal(body.params.allow_remote, true);
assert.equal(requests.at(-1).headers['X-Dashboard-Token'], 'csrf-token');
assert.equal(target.disabled, false);
await ui.retryImageAnalysis(target, true);
body = JSON.parse(requests.at(-1).body);
assert.equal(body.kind, 'image_reanalyze_failed');
assert.equal(body.params.limit, 2);
assert(confirmations.at(-1).includes('2 ảnh') && confirmations.at(-1).includes('chi phí'));
ui.state.bootstrap.accounts_enabled = true;
ui.state.bootstrap.user = { role: 'viewer' };
ui.state.me = { role: 'viewer' };
assert.equal(ui.actionAllowed('image-reanalyze'), false);
assert.equal(ui.actionAllowed('image-reanalyze-failed'), false);
html = await ui.renderImage();
assert(!html.includes('data-action="image-reanalyze"') && !html.includes('data-action="image-reanalyze-failed"'));
console.log('PASS vision retry messages, history links, image/message/video UI, admin roles, paid consent, CSRF and batch count');
