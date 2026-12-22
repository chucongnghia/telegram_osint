/** Isolated client contract tests: built-in Node APIs only; no browser or network. */
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';

// Follow static dependencies once, including the function-only navigation cycles.
// Keep every declaration in the same VM scope so the contract tests can still
// exercise internal functions without exposing them on the production window.
const modules = new Map();
async function loadModule(url) {
  if (modules.has(url.href)) return '';
  modules.set(url.href, null);
  const text = await readFile(url, 'utf8');
  let dependencies = '';
  for (const match of text.matchAll(/^(?:import|export) \{[^\n]+\} from '([^']+)';$/gm)) {
    dependencies += await loadModule(new URL(match[1], url));
  }
  modules.set(url.href, text);
  return dependencies + text.replace(/^(?:import|export) \{[^\n]+\} from '[^']+';\n/gm, '') + '\n';
}
const source = await loadModule(new URL('../src/telegram_demo/dashboard/app.js', import.meta.url));
const shell = await readFile(new URL('../src/telegram_demo/dashboard/index.html', import.meta.url), 'utf8');
const styles = await readFile(new URL('../src/telegram_demo/dashboard/style.css', import.meta.url), 'utf8');
const sharedFieldRule = styles.match(/^\.field \{([^}]+)\}/m)?.[1] || '';
assert(sharedFieldRule.includes('display: grid') && sharedFieldRule.includes('grid-template-columns: min(40%,160px) minmax(0,1fr)'), 'all shared fields keep labels beside their controls');
assert(sharedFieldRule.includes('--control-width: 280px') && sharedFieldRule.includes('max-width: 532px'), 'text fields stay compact rather than stretching across a panel');
assert(styles.includes('.field:has(> input[type=number]) { --control-width: 112px; }'), 'numeric inputs use a short width');
assert(styles.includes('.field { grid-template-columns: 112px minmax(0,1fr); gap: 10px; }'), 'phone layouts retain side-by-side labels without a fixed desktop width');
assert(!styles.includes('.field { display: flex; flex-direction: column'), 'shared fields no longer stack labels above inputs');
assert(styles.includes('.message-table { table-layout: fixed; min-width: 1080px; }'), 'message columns reserve space for selection, sender and content');
assert(styles.includes('.message-table th:nth-child(1) { width: 7%; }') && styles.includes('.message-table th:nth-child(2) { width: 12%; }') && styles.includes('.message-table th:nth-child(3) { width: 10%; }') && styles.includes('.message-table th:nth-child(5) { width: 29%; }'), 'selection, source and sender stay narrow so message content gets the widest share');
assert(styles.includes('background-position: 19px center') && styles.includes('width: 40px; height: 24px'), 'checkboxes render as DSH-style switches');
assert(styles.includes('.message-table th:nth-child(7) { width: 7%; }'), 'heuristic column keeps its full header readable');
assert(!styles.includes('th:nth-child(7) { width: 16%; }') || !styles.includes('Thao tác'), 'the actions column is gone');
assert(styles.includes('.message-table { table-layout: auto; min-width: 0; }'), 'mobile message cards do not retain the desktop table width');
console.log('PASS compact horizontal fields and bounded multipart table/mobile layout');
const removedControls = new Set(['#global-search', '#global-query', '#database-select', '#refresh-button']);
assert(!shell.includes('class="topbar"'), 'empty topbar is removed so content starts at the top');
for (const selector of removedControls) {
  assert(!shell.includes(`id="${selector.slice(1)}"`), `${selector} is removed from the shell`);
}
assert(!shell.includes('account-button') && !shell.includes('topbar-actions'), 'removed shortcuts leave no empty wrapper');
const sidebar = shell.match(/<aside\b[^>]*id="sidebar"[^>]*>([\s\S]*?)<\/aside>/)?.[1];
const sidebarHeader = sidebar?.match(/<div class="sidebar-header">([\s\S]*?)<\/div>/)?.[1];
assert(sidebarHeader?.includes('id="brand-home"') && sidebarHeader.includes('id="sidebar-toggle"'), 'collapse button sits beside the brand inside the sidebar');
assert.equal((shell.match(/id="sidebar-toggle"/g) || []).length, 1, 'collapse button is not duplicated');
assert(/<div class="workspace-shell">\s*<main/.test(shell), 'no header occupies space above the workspace');
assert(/<div class="page-heading hero"[^>]*>\s*<button[^>]*id="mobile-menu"/.test(shell), 'mobile navigation is inline with the page heading');
console.log('PASS content starts at the top and sidebar owns the collapse button');
// Task themes: sidebar groups, app mapping and the first-paint script must agree.
{
  const common = await readFile(new URL('../src/telegram_demo/dashboard/js/common.js', import.meta.url), 'utf8');
  const entrance = await readFile(new URL('../src/telegram_demo/dashboard/entrance.js', import.meta.url), 'utf8');
  const literal = common.match(/VIEW_THEMES = Object\.freeze\((\{[\s\S]*?\})\)/)[1];
  const themes = vm.runInNewContext(`(${literal})`);
  const views = [...common.match(/VIEWS = Object\.freeze\(\{([\s\S]*?)\n\}\)/)[1].matchAll(/^  (\w+):/gm)].map((m) => m[1]);
  assert.deepEqual(Object.keys(themes).sort(), views.sort(), 'every view belongs to exactly one task theme');
  for (const [, theme, links] of shell.matchAll(/<nav class="side-nav" data-theme-group="(\w+)"[^>]*>([\s\S]*?)<\/nav>/g)) {
    for (const [, view] of links.matchAll(/data-view="(\w+)"/g)) assert.equal(themes[view], theme, `${view} sits under the emblem whose colour it applies`);
  }
  for (const view of [...views, 'unknown', '']) {
    let applied = '';
    const root = { setAttribute: (name, value) => { if (name === 'data-theme') applied = value; }, classList: { add() {} } };
    vm.runInNewContext(entrance, { document: { documentElement: root }, localStorage: { getItem: () => null }, setTimeout() {}, window: { location: { hash: `#${view}?q=1` } } });
    assert.equal(applied, themes[view] || 'foundation', `first paint of ${view || 'the start page'} uses its theme`);
  }
  for (const theme of ['foundation', 'investigation', 'advanced']) assert(styles.includes(`/assets/brand/${theme}.webp`), `${theme} emblem is styled`);
  assert(/\.badge\.blue \{ background: var\(--md-info-container\)/.test(styles), 'benign labels keep a neutral blue in every theme');
  assert(styles.includes('prefers-reduced-motion: reduce) { html .brand-symbol'), 'logo motion stops for reduced motion');
  console.log('PASS task themes match navigation, first paint and semantic colours');
}
const nodes = new Map();
const requests = [];
const timers = new Map();
let nextTimer = 0;
let responseStatus = 200;
let responseError = 'Fixture failure';
let confirmed = true;
let confirmations = 0;

function element() {
  const attrs = new Map();
  const listeners = new Map();
  return {
    innerHTML: '', textContent: '', value: '', dataset: {}, hidden: false, style: {}, children: [],
    appendChild(child) { child.remove?.(); this.children.push(child); child.parentNode = this; return child; },
    prepend(child) { child.remove?.(); this.children.unshift(child); child.parentNode = this; },
    remove() { if (this.parentNode) { const children = this.parentNode.children; children.splice(children.indexOf(this), 1); this.parentNode = null; } },
    contains(child) { return child === this || this.children.some(node => node.contains?.(child)); },
    dispatchEvent(event) { for (const fn of listeners.get(event.type) || []) fn(event); return true; },
    classList: { toggle() {}, add() {}, remove() {} },
    setAttribute(name, value) { attrs.set(name, value); },
    removeAttribute(name) { attrs.delete(name); },
    getAttribute(name) { return attrs.get(name); },
    focus() { document.activeElement = this; }, scrollIntoView() {},
    showModal() { this.open = true; }, close() { this.open = false; },
    addEventListener(type, callback) { if (!listeners.has(type)) listeners.set(type, []); listeners.get(type).push(callback); }, closest() { return null; }, querySelector() { return null; }, querySelectorAll() { return []; },
    removeEventListener(type, callback) { listeners.set(type, (listeners.get(type) || []).filter(fn => fn !== callback)); },
  };
}
const document = {
  readyState: 'loading', hidden: false, body: element(), addEventListener() {}, createElement() { return element(); },
  querySelector(selector) {
    assert(!/\[name="(?:backend|session)"\]/.test(selector), 'client never queries obsolete Telegram controls');
    if (removedControls.has(selector)) return null;
    if (!nodes.has(selector)) nodes.set(selector, element());
    return nodes.get(selector);
  },
  querySelectorAll() { return []; },
};
const hostile = '\"><script id=pwn>alert(1)</script><img src=x onerror=alert(1)>';
const message = {
  id: 1, channel: hostile, username: 'fixture', text: hostile, namespace: 'demo',
  label: 'criticism', classification_status: 'success', classification_stale: true,
  classification_model: hostile, score: 29, level: 'High-risk', url: 'javascript:alert(1)',
};
const fixtures = {
  health: { checks: [] },
  maintenance: { policy: {}, log: [] },
  trends: { since: '2026-11-01', until: '2026-12-01', buckets: [], rising_sources: [], rising_terms: [], min_support: 3 },
  reviews: { items: [], total: 0, all_total: 3, offset: 0, review_stats: { pending: 0 }, reviews_supported: true },
  bootstrap: {
    token: 'fixture-dashboard-token', databases: [{ name: 'fixture.db', label: hostile }],
    active_database: 'fixture.db', config: { jev_configured: false, sessions: [] }, jobs: [],
  },
  overview: {
    counts: { messages: 1, entities: 1, classified: 0, flagged: 0 },
    daily: [{ day: '2026-11-17', count: 1 }],
    labels: [],
    sources: [{ id: 1, title: hostile, username: 'fixture', message_count: 1, classified_count: 0, labels: [] }],
    recent_messages: [message], recent_runs: [{ source: hostile, backend: 'web' }],
  },
  messages: { items: [message], total: 1, offset: 0, sources: [
    { id: 1, title: hostile, username: 'fixture', kind: 'channel' },
    { id: 7, title: 'Trùng tên', username: '', kind: 'chat' },
    { id: 8, title: 'Trùng tên', username: '', kind: 'chat' },
  ] },
  sources: { items: [{ title: hostile, username: 'fixture', kind: hostile, message_count: 1 }], total: 1 },
  reach: {
    coverage: { channels: 3, with_subscribers: 2 },
    thresholds: {
      min_posts: 7, min_age_hours: 36,
      ghost_audience: { min_subscribers: 2000, max_reach_ratio: 0.04 },
      over_reach: { min_reach_ratio: 1.6 },
      flat_views: { min_posts: 11, min_median_views: 120, max_spread_ratio: 0.17 },
      no_forwards: { min_posts: 21, min_median_views: 1200, max_forwards: 0 },
      subscriber_jump: { max_days: 4, min_growth_ratio: 0.4, min_growth: 2000 },
    },
    items: [
      { source: { id: 41, label: hostile, username: hostile }, subscribers: 1000,
        median_views: 123, p10_views: 100, p90_views: 150, reach_ratio: 0.123, forwards_per_1k: 1.25,
        posts: 10, score: 2, insufficient: false,
        subscriber_history: [{ subscribers: 500 }, { subscribers: 1000 }],
        flags: [{ label: hostile, detail: hostile, severity: 'warning' }] },
      { source: { id: 42, label: 'Ít dữ liệu' }, subscribers: null,
        median_views: null, p10_views: null, p90_views: null, reach_ratio: null, forwards_per_1k: null,
        posts: 0, score: 1, insufficient: true, subscriber_history: [],
        flags: [{ label: 'Chưa có số người theo dõi', detail: 'Thu thập lại nguồn.', severity: 'info' }] },
      { source: { id: 43, label: 'Một mốc' }, subscribers: 100, median_views: 50,
        p10_views: 50, p90_views: 50, reach_ratio: 0.5, forwards_per_1k: 0,
        posts: 7, score: 0, insufficient: false, subscriber_history: [{ subscribers: 100 }], flags: [] },
    ],
  },
  profiles: { items: [{ title: hostile, bio: hostile, common_groups: [hostile], phone: hostile }], total: 1 },
  images: {
    files: [{ path: 'poster.png', name: hostile, size: 10 }],
    analyses: [{ id: 1, status: 'partial', source_path: hostile, source_sha256: hostile,
      source_url: 'https://evil.invalid/api/media?path=x',
      ocr: { status: 'success', provider: 'tesseract', version: hostile, languages: ['vie', 'eng'], text: hostile,
        words: [{ text: hostile, confidence: 91.2, bbox: { left: 2, top: 3, width: 4, height: 5 } }], limitations: [hostile] },
      vision: { status: 'skipped' }, evidence: { gaps: ['vision_skipped', hostile] } }],
    classifications: [{ id: 2, image_analysis_id: 1, status: 'error', error_code: hostile }],
  },
  videos: {
    files: [{ path: 'clip.mp4', name: hostile, size: 1 }],
    analyses: [{ id: 1, status: 'partial', source_path: hostile, transcript: null, vision: null,
      local_ocr: { status: 'success', provider: 'tesseract', text: hostile, frames: [{ timestamp: 1.2, text: hostile, words: [{ text: hostile }] }] },
      evidence: hostile, frames: [{ url: 'https://evil.invalid/api/media?path=x', timestamp: hostile }] }],
    classifications: [{ id: 2, video_analysis_id: 1, status: 'error', error_code: hostile }],
  },
  jobs: { items: [{ id: 'saved', kind: 'collect', status: 'failed', logs: [hostile], params: { channels: hostile } }] },
  watches: { now: '2026-12-02T12:00:00Z', sources: [{ id: 1, title: hostile, username: 'fixture', kind: 'channel' }], items: [] },
  'search-results': { items: [{ run_id: 9, username: 'from-search', title: 'Từ khóa', kind: 'channel', telegram_id: 900, keywords: ['k'] }], total: 1 },
};
const location = { origin: 'http://127.0.0.1:9999', hash: '#overview' };
const context = vm.createContext({
  document, location, URL, URLSearchParams, AbortController, Intl, console,
  window: {
    addEventListener() {}, confirm() { confirmations += 1; return confirmed; },
    history: {
      pushState(_data, _unused, hash) { location.hash = hash; },
      replaceState(_data, _unused, hash) { location.hash = hash; },
    },
  },
  FormData: class { constructor(form) { return form.entries; } },
  setTimeout(callback, delay) { const id = ++nextTimer; timers.set(id, { callback, delay }); return id; },
  clearTimeout(id) { timers.delete(id); },
  fetch: async (url, options) => {
    requests.push({ url: new URL(url), options });
    const pathname = new URL(url).pathname;
    const key = pathname.split('/')[2];
    const deleteWatch = pathname.match(/^\/api\/watches\/([a-f0-9]{32})\/delete$/);
    if (deleteWatch && options.method === 'POST' && responseStatus === 200) {
      fixtures.watches = { ...fixtures.watches, items: fixtures.watches.items.filter(item => item.id !== deleteWatch[1]) };
    }
    const selectAll = pathname === '/api/messages' && options.method !== 'POST' && new URL(url).searchParams.get('ids_only') === '1';
    const payload = options.method === 'POST'
      ? (deleteWatch ? { deleted: true, id: deleteWatch[1] } : key === 'delete-source'
        ? { deleted: { entity: { username: 'alpha' }, messages: 3, classifications: 2 }, stats: {} }
        : key === 'delete-message'
          ? { deleted: { message_id: 9, entity_id: 1, messages: 1, classifications: 1 }, stats: {} }
          : { job: { id: 'new-job', status: 'queued', kind: 'collect' } })
      : selectAll ? { ids: [1, 7, 8], total: 3, truncated: false } : key === 'spread' && pathname.includes('/searches') ? (pathname.endsWith('/searches') ? fixtures.contentSearches : fixtures.contentSearchDetail) : fixtures[key];
    return {
      ok: responseStatus === 200, status: responseStatus,
      json: async () => responseStatus === 200 ? payload : { error: responseError, code: 'fixture_error' },
    };
  },
});
// Remove module declaration keywords only in the isolated copy. Production source is unchanged.
vm.runInContext(source.replace(/^export (?=(?:async )?function|const|let|class)/gm, '') + `
  globalThis.clientTest = {
    contentGraphModel, contentGraphSvg, contentGraphPanel, jobPhase, jobDuration,
    contentSearchFinishedToast, paletteCommands, paletteNormalize, paletteSelection, contentSearchReveal, contentSearchPhases, contentSearchBusy, mountContentSearchEffects, stopContentSearchEffects,
    fxCountMarkup, fxCounts, fxCharts, fxBadge, fxTabInk, fxTabs, fxJobTransitions, fxJobEffects, updateJobs, fxReviewPositions, fxReviewFlip,
    fxLevel, fxSetLevel, fxOn, fxAnimate, fxDone, fxRipple, fxFlip, fxEnter, fxNavPill, fxOpenDialog, fxCloseDialog, fxInstall, fxSkeleton, toast,
    maintenanceForm, healthAction,
    pollJobs, openMessage, contentSearchForm, contentSearchHits, contentSearchError, contentSearchQuota, recentSearchList, RECENT_SEARCHES_VISIBLE, renderContentSearch, submitContentSearch, contentSearchAction,
    spreadTelegramLink, spreadOriginMarkup, spreadEdgeActions, spreadOriginsBusy, spreadOriginsNotice,
    renderSpread, spreadFilters, clusterMarkup, spreadTimeline, graphMarkup, spreadAction, spreadForm, spreadGraphLayout, spreadGraphSvg, spreadGraphRows, spreadTableMarkup, mountSpreadGraph, stopSpreadGraph, spreadGraphHighlight,
    renderCases, caseItemMarkup, caseAction, caseForm,
    renderReviews, reviewCards, reviewForm, openReview, saveReview, handleReviewKeydown, rememberReviewer, reviewerName,
    accountsEnabled, canAdmin, canReview, actionAllowed, formAllowed, applyPermissions, adminSection, renderIdentity, logout, openPasswordDialog, accountForm,
    state, api, showPageError, telegramBadges, messageVersions, reviewChip, renderOverview, renderMessages, renderSources,
    renderCollection, renderProfiles, renderVideo, renderImage, mediaSeconds, mediaTimestamp, mediaStageNote, imageDetails, videoDetails, videoEvidence, confirmJob, renderJobs,
    renderSettings, alertSettingsPanel, externalUrl, mediaUrl, safeMediaUrl, labelBadge, messageRows, messageParts, messagePartsDetail, messageTable,
    jobDetail, jobParamsShort, jobsMarkup, submitForm, schedulePoll, stopPoll, sourceDisplay, messageSourceSelect,
    syncFormOptions, syncVisionForm, handleAction, sourceCollectHandle, sourceCollectLimit, sourceCollectParams, sourcesRows, telegagoUrl, lyzemUrl,
    needsClassification, classifyMessageParams,
    overviewLabelValues, labelBarChart, labelPieChart, overviewChartMarkup, heuristicChartMarkup, overviewSourceTable, updateOverviewChart, trendsMarkup, renderTrends,
    addCollectSources, applyCollectLimit, collectFields, collectLimit, sourceKindLabel, startSelectedCollection,
    collectRangeParams, collectRangeLabel, collectSourcesPanel, collectSearchPanel,
    telegramApiPanel, telegramApiStatus, loadSourceResults, jobResultTarget, firstChannel,
    collectionTab, activateCollectionTab, handleCollectionTabKeydown, handleRouteChange,
    rememberCollectionDrafts, restoreCollectionDrafts,
    workspaceTab, activateWorkspaceTab, handleWorkspaceTabKeydown, rememberMediaDrafts, restoreMediaDrafts, route, loadView, bindShell,
    mediaDefaults, saveMediaDefaults, mediaDefaultsSummary, analyzeBatchForm, collectAnalyzeParams,
    collectRunPanel, openAnalyzeBatch, closeAnalyzeBatch, syncAnalyzeBatch,
    messageAnalysisForm, openMessageAnalysis, messageAnalysisLegend,
    toggleMessageSelection, selectedMessageIds, selectAllMessages, clearMessageSelection,
    deleteSelectedMessages, classifySelectedMessages, openSelectedMedia, updateMessageSelection, messageSelectionPanel,
    mediaLibrary, mediaLibraryControls, mediaDownloadPanel, changeMediaLibrarySource, mountMediaThumbnails, stopMediaThumbnails, heuristicPanel,
    watchCard, watchTimeline, watchPanel, watchCreateForm, openWatchCreate, closeWatchCreate,
    submitWatchCreate, submitWatchOptions, updateWatchList, changeWatchState, pollWatches, scheduleWatchPoll, stopWatchPoll,
  };`, context, { filename: 'dashboard/app.js' });
const client = context.clientTest;
await vm.runInContext('bootstrap()', context);
assert.equal(client.state.db, 'fixture.db', 'bootstrap selects the active database without a database control');
assert.equal(client.state.bootstrap, fixtures.bootstrap, 'bootstrap loads normally without topbar controls');
console.log('PASS bootstrap works without removed topbar controls');
{
  const banner = { hidden: true, textContent: '' };
  const previousQS = document.querySelector;
  document.querySelector = selector => selector === '#stale-server' ? banner : previousQS(selector);
  fixtures.bootstrap.server_stale = true;
  await vm.runInContext('bootstrap()', context);
  assert(!banner.hidden && banner.textContent.includes('python main.py dashboard --open'), 'stale server shows a persistent restart banner');
  fixtures.bootstrap.server_stale = false;
  await vm.runInContext('bootstrap()', context);
  assert(banner.hidden && banner.textContent === '', 'current server hides the banner');
  delete fixtures.bootstrap.server_stale;
  document.querySelector = previousQS;
  console.log('PASS stale server banner follows bootstrap.server_stale');
}
client.state.bootstrap = fixtures.bootstrap;
client.state.db = 'fixture.db';

const rendered = {};
for (const name of ['Overview', 'Messages', 'Sources', 'Collection', 'Profiles', 'Video', 'Image', 'Jobs', 'Settings']) {
  const html = await client[`render${name}`]();
  rendered[name] = html;
  assert.equal(typeof html, 'string', `${name} renders HTML`);
  assert(!html.includes('<script id=pwn>'), `${name} escapes malicious markup`);
  const attributeNamesOnly = html.replace(/"[^"]*"|'[^']*'/g, '""');
  assert(!/<[^>]*\son(?:click|error)\s*=/i.test(attributeNamesOnly), `${name} has no inline event attributes`);
  assert(!html.includes('https://evil.invalid'), `${name} rejects external media`);
  assert(!html.includes('scam_indicators'), `${name} does not expose the legacy scam label key`);
  console.log(`PASS render ${name}`);
}
assert(rendered.Messages.includes('class="data-table message-table"'), 'message table exposes mobile-specific class');
assert(rendered.Profiles.includes('Tin nhắn công khai của người này'));
assert(rendered.Profiles.includes('data-form="author-messages"'));
assert(rendered.Profiles.includes('id="author-user"') && rendered.Profiles.includes('id="author-limit"'));
assert(rendered.Profiles.includes('id="author-sources" name="author_sources" maxlength="2000"'));
assert(rendered.Profiles.includes('Nguồn bổ sung (tuỳ chọn)'));
assert(rendered.Profiles.includes('placeholder="@kenh, @nhom — nguồn công khai, không cần tham gia"'));
assert(rendered.Messages.includes('Người gửi') && rendered.Messages.includes('name="author"'));
{
  await client.submitForm({ target: form('author-messages', [['author_user', '@alice'], ['author_limit', '100']]), preventDefault() {} });
  const sent = JSON.parse(requests.findLast(r => r.options?.method === 'POST' && r.options.body.includes('"kind":"author_messages"')).options.body);
  assert.deepEqual(sent.params, { author_user: 'alice', author_limit: 100 });
  for (const [sources, expected] of [[' @a, b\n@c ', '@a, b\n@c'], [' \n ', '']]) {
    await client.submitForm({ target: form('author-messages', [['author_user', '@alice'], ['author_limit', '100'], ['author_sources', sources]]), preventDefault() {} });
    const job = JSON.parse(requests.findLast(r => r.options?.method === 'POST' && r.options.body.includes('"kind":"author_messages"')).options.body);
    assert.deepEqual(job.params, { author_user: 'alice', author_limit: 100, ...(expected ? { author_sources: expected } : {}) });
  }
  assert.equal(location.hash, '#jobs');
  assert.deepEqual(JSON.parse(JSON.stringify(client.jobResultTarget({ kind: 'author_messages', params: sent.params }))),
    { view: 'messages', params: { author: 'alice' }, label: 'Xem tin đã tìm' });
  const previousParams = client.state.params;
  client.state.params = new URLSearchParams('author=alice');
  const html = await client.renderMessages();
  assert(html.includes('name="author" value="alice"'));
  assert.equal(requests.findLast(r => r.url.pathname === '/api/messages').url.searchParams.get('author'), 'alice');
  client.state.params = previousParams;
}
{
  const html = rendered.Sources;
  assert(html.startsWith('<div class="section-stack">') && html.endsWith('</section></div>'), 'sources and reach panels share the section stack');
  assert(html.indexOf('Danh sách nguồn') < html.indexOf('Kiểm tra lượt xem'), 'reach follows the sources panel');
  assert(html.includes('3 kênh có lượt xem · 2 kênh có số người theo dõi. Thu thập lại nguồn để lưu số người theo dõi.'));
  assert(html.includes('class="badge warning" title="&quot;&gt;&lt;script') && !html.includes(hostile), 'warning badges, labels, usernames and details are escaped');
  assert(html.includes('<ul class="source-meta"><li>&quot;&gt;&lt;script'), 'flag details remain visible on touch');
  assert(html.includes('class="badge neutral" title="Thu thập lại nguồn."'), 'info flags use neutral tone');
  assert(html.includes('12,3%') && html.includes('<td>1,3</td>'), 'ratios and shares use Vietnamese one-decimal formatting');
  assert(html.includes('p10–p90: 100–150'));
  assert(html.includes('title="Cần ít nhất 7 bài đủ tuổi">Ít bài'));
  assert(html.includes('<span class="muted">chưa có</span>') && html.includes('<td>—</td><td>—</td>'), 'missing counters are not displayed as zero');
  assert.equal((html.match(/class="reach-sparkline"/g) || []).length, 1, 'only histories with at least two points get a sparkline');
  assert(html.includes('width="80" height="20"') && html.includes('aria-hidden="true"><polyline') && html.includes('stroke="currentColor"'));
  assert.equal((html.match(/class="row-highlight"/g) || []).length, 1, 'only score at least two is highlighted');
  assert(html.includes('data-action="source-messages" data-id="41"') && html.includes('Mở tin của nguồn'), 'reach opens source messages with the existing action');
  for (const threshold of ['2.000 người theo dõi', '4,0%', '160,0%', '11 bài', '120 lượt xem', '17,0%', '21 bài', '1.200 lượt xem', '40,0%', '4 ngày', '36 giờ']) {
    assert(html.includes(threshold), `guide uses API threshold ${threshold}`);
  }
  const previous = fixtures.reach;
  fixtures.reach = { ...previous, items: [], coverage: { channels: 0, with_subscribers: 0 } };
  const emptyHtml = await client.renderSources();
  assert(emptyHtml.includes('Chưa có kênh nào có lượt xem') && emptyHtml.includes('Lượt xem chỉ có với kênh (không phải nhóm) thu thập qua Telegram API hoặc bản web.'));
  assert(!emptyHtml.includes('Thu thập lại nguồn để lưu số người theo dõi.</p>'), 'full coverage needs no collection reminder');
  fixtures.reach = previous;
  const oldFetch = context.fetch, calls = [], controller = new AbortController();
  let releaseSources;
  context.fetch = async (url, options) => {
    calls.push({ path: new URL(url).pathname, signal: options.signal });
    if (new URL(url).pathname === '/api/sources') await new Promise(resolve => { releaseSources = resolve; });
    if (new URL(url).pathname === '/api/reach') return { ok: false, status: 500, json: async () => ({ error: hostile }) };
    return oldFetch(url, options);
  };
  const pending = client.renderSources(controller.signal);
  assert.deepEqual(calls.map(call => call.path), ['/api/sources', '/api/reach'], 'both requests start before sources resolve');
  assert(calls.every(call => call.signal === controller.signal), 'requests share the supplied signal');
  releaseSources();
  const failureHtml = await pending;
  assert(failureHtml.includes('data-table sources-table') && failureHtml.includes('Xem tin nhắn'), 'reach failure preserves the sources list');
  assert(failureHtml.includes('<p class="muted"><small>Không tải được kiểm tra lượt xem:') && failureHtml.includes('&lt;script') && !failureHtml.includes(hostile), 'reach failure stays muted and escaped');
  context.fetch = oldFetch;
  console.log('PASS reach audit table, thresholds, escaping, sparklines, empty state and independent failure');
}
const newLabels = [
  'Kêu gọi bạo lực', 'Kêu gọi phá hoại tài sản', 'Chống người thi hành công vụ', 'Kêu gọi chống chính quyền',
  'Đe doạ', 'Kêu gọi biểu tình/tụ tập', 'Phân biệt vùng miền', 'Kích động thù ghét', 'Lăng mạ, bắt nạt cá nhân',
  'Tung thông tin cá nhân', 'Tin sai lệch', 'Bịa đặt, vu khống', 'Lừa đảo', 'Cờ bạc, cá độ', 'Mua bán trái phép',
  'Hình ảnh bạo lực, máu me', 'Tự tử, tự gây thương tích', 'Khiêu dâm', 'Phê bình / chính kiến',
  'Đưa tin / tường thuật', 'Bình thường', 'Không đủ thông tin',
];
const labelGroups = ['Kích động &amp; gây rối', 'Thù ghét &amp; quấy rối', 'Thông tin sai lệch', 'Lừa đảo &amp; phi pháp', 'Nội dung gây hại', 'Không vi phạm'];
const labelSelectHtml = rendered.Messages.match(/<select id="messages-label"[^>]*>([\s\S]*?)<\/select>/)?.[1] || '';
const labelTabsHtml = rendered.Messages.match(/<div class="filter-tabs" aria-label="Bộ lọc nhãn Jev">([\s\S]*?)<\/div>/)?.[1] || '';
assert(labelSelectHtml && labelTabsHtml, 'Jev label filter controls render');
for (const label of newLabels) assert(labelSelectHtml.includes(`>${label}</option>`), `Jev label select contains ${label}`);
for (const group of labelGroups) {
  assert(labelSelectHtml.includes(`<optgroup label="${group}">`), `Jev label select groups ${group}`);
  assert(labelTabsHtml.includes(`>${group}</button>`), `Jev label tabs contain group ${group}`);
}
assert(labelTabsHtml.includes('data-label="group:hate"') && labelSelectHtml.includes('value="group:crime"'), 'group filters use group:<key>');
assert(labelSelectHtml.includes('value="unclassified"') && labelSelectHtml.includes('value="error"'), 'status filters stay available');
assert(!labelSelectHtml.includes('scam_indicators') && !labelTabsHtml.includes('scam_indicators'),
  'legacy scam label is absent from the Jev label filters');
const sourceSelectHtml = rendered.Messages.match(/<select id="messages-source"[^>]*>([\s\S]*?)<\/select>/)?.[1] || '';
assert(sourceSelectHtml, 'source filter renders as a native list');
assert(sourceSelectHtml.includes('Mọi nguồn'), 'the list starts with all sources');
assert.deepEqual([...sourceSelectHtml.matchAll(/<option value="([^"]*)"/g)].map((match) => match[1]), ['', '1', '7', '8'],
  'the list offers every collected source by id');
assert(!sourceSelectHtml.includes('<script id=pwn>') && sourceSelectHtml.includes('&lt;script id=pwn&gt;'),
  'source labels are escaped');
assert(sourceSelectHtml.includes('(#7)') && sourceSelectHtml.includes('(#8)'), 'duplicate source labels keep their ids');
assert(!rendered.Messages.includes('name="username"'), 'the free-text source field is gone');
assert(rendered.Overview.includes('Kết quả Jev') && rendered.Overview.includes('Cần xem xét'),
  'overview uses the new Jev card labels');
assert(!rendered.Overview.includes('Dấu hiệu lừa đảo'), 'overview no longer shows the old scam card');
client.state.params = new URLSearchParams('source=7');
assert(/<option value="7" selected/.test(client.messageSourceSelect(fixtures.messages)), 'the chosen source stays selected');
client.state.params = new URLSearchParams('username=fixture');
assert(/<option value="1" selected/.test(client.messageSourceSelect(fixtures.messages)), 'a legacy username link preselects its source');
client.state.params = new URLSearchParams();
assert.equal((client.messageSourceSelect({ sources: [] }).match(/<option/g) || []).length, 1,
  'without stored sources only the all-sources choice remains');
const filterForm = form('messages-filter', [['query', 'canh bao'], ['source', '7'], ['author', 'an nguy'], ['label', '']]);
location.hash = '#overview';
await client.submitForm({ target: filterForm, preventDefault() {} });
assert.equal(location.hash, '#messages?query=canh+bao&source=7&author=an+nguy', 'the filter sends source and author and drops empty fields');
const kindSelectHtml = rendered.Messages.match(/<select id="messages-kind"[\s\S]*?<\/select>/)?.[0] || '';
assert(kindSelectHtml, 'messages offer a native type list');
for (const value of ['Mọi loại', 'value="text"', 'value="image"', 'value="video"']) {
  assert(kindSelectHtml.includes(value), `type list includes ${value}`);
}
const kindForm = form('messages-filter', [['query', ''], ['source', ''], ['label', ''], ['level', ''], ['kind', 'image']]);
location.hash = '#overview';
await client.submitForm({ target: kindForm, preventDefault() {} });
assert.equal(location.hash, '#messages?kind=image', 'the type filter is sent as kind and empty fields are dropped');
client.state.params = new URLSearchParams('kind=image');
const mixedRow = client.messageRows([{ id: 5, channel: 'kenh', text: 'caption chỉ ở phần chữ', has_photo: 1 }]);
assert(!mixedRow.includes('caption chỉ ở phần chữ'), 'the image filter hides the caption part');
assert(mixedRow.includes('message-type--image'), 'the image filter keeps the image part');
client.state.params = new URLSearchParams('kind=video');
const videoOnly = client.messageRows([{ id: 6, channel: 'kenh', text: 'caption', has_video: 1 }]);
assert(!videoOnly.includes('message-type--text'), 'the video filter hides non-video parts');
client.state.params = new URLSearchParams();
client.state.params = new URLSearchParams();
console.log('PASS Jev label filters expose all seven incitement labels');
assert.deepEqual([...client.messageRows([message]).matchAll(/<td\b[^>]*data-label="([^"]+)"/g)].map(match => match[1]),
  ['Chọn', 'Nguồn', 'Người gửi', 'Loại', 'Nội dung', 'Jev', 'Heuristic', 'Thời gian']);
assert(!client.messageRows([message]).includes('data-action="delete-message"'), 'row-level actions are gone');
assert(client.messageRows([message]).includes('data-action="select-message"'), 'every message keeps a selection checkbox');
const senderRow = client.messageRows([{ id: 31, channel: 'kenh', sender: '<script id=pwn>', text: 'x' }]);
assert(senderRow.includes('data-label="Người gửi"') && senderRow.includes('&lt;script id=pwn&gt;') && !senderRow.includes('<script id=pwn>'), 'sender is escaped in its own column');
const unknownSender = client.messageRows([{ id: 32, channel: 'kenh', text: 'x' }]);
assert(unknownSender.includes('Không rõ'), 'missing sender falls back to a clear label');
for (const [value, expected] of [
  ['/home/kali/recon/demo/data/telegram.sqlite', 'telegram.sqlite'],
  ['C:\\Users\\local\\runs.json', 'runs.json'],
  ['./data/runs.json', 'runs.json'],
  ['data/runs.json', 'runs.json'],
  ['Tin tức / cảnh báo', 'Tin tức / cảnh báo'],
  ['https://t.me/example/1', 'https://t.me/example/1'],
  ['web', 'web'],
]) assert.equal(client.sourceDisplay(value), expected);
const originalRuns = fixtures.overview.recent_runs;
fixtures.overview.recent_runs = [{ source: '/home/kali/private/runs.sqlite', backend: 'web' }, { source: 'Tin tức / cảnh báo' }];
const compactRuns = await client.renderOverview();
assert(!compactRuns.includes('/home/kali/private/'));
assert(!compactRuns.includes('Nhịp thu thập'), 'overview replaces the old timeline with classification distributions');
assert(compactRuns.includes('overview-source-table') && compactRuns.includes('overview-chart-content'));
fixtures.overview.recent_runs = originalRuns;
console.log('PASS mobile message cell labels and compact filesystem source names');

// Overview selection and chart toggles use the same cached dataset, never jobs or models.
{
  const previous = fixtures.overview;
  const data = {
    counts: { messages: 12, entities: 3, classified: 6, flagged: 2 },
    labels: [{ label: 'criticism', count: 4 }, { label: 'threat', count: 2 }],
    sources: [
      { id: 91, title: hostile, username: 'same', namespace: 'demo', message_count: 8, classified_count: 4, labels: [{ label: 'criticism', count: 4 }] },
      { id: 92, title: hostile, username: 'same', message_count: 3, classified_count: 2, labels: [{ label: 'threat', count: 2 }] },
      { id: 93, title: 'Chưa có nhãn', message_count: 1, classified_count: 0, labels: [] },
    ], recent_messages: [{ id: 301, has_photo: true, text: '' }],
  };
  fixtures.overview = data;
  client.state.view = 'overview'; client.state.overviewSource = ''; client.state.overviewChart = 'bar';
  const html = await client.renderOverview();
  assert(html.includes('Số tin nhắn') && html.includes('Nhãn phân loại'), 'bar chart axes show message counts by classification label');
  assert(html.includes('aria-label="Dạng biểu đồ"') && html.includes('data-chart="pie"'));
  assert(html.includes('data-source-id="91"') && html.includes('data-source-id="92"'), 'same-named sources retain independent IDs');
  assert(!html.includes('<script id=pwn>'));
  assert(!html.includes('Đang tải ảnh') && html.includes('Chưa đọc chữ trong ảnh.'), 'overview uses explicit pending extraction, never an unresolved media loader');
  for (const label of newLabels) assert(html.includes(label), `chart legend retains ${label}, including zero counts`);
  const root = document.querySelector('#view-root'); root.innerHTML = 'preserve full page';
  const chart = document.querySelector('#overview-chart-content');
  const event = (dataset) => ({ target: { closest: (selector) => selector === '[data-action]' ? { dataset, tagName: 'BUTTON' } : null } });
  const allLabelValues = client.overviewLabelValues([]);
  assert(allLabelValues.every(item => /^#[0-9a-f]{6}$/.test(item.color)), 'every Jev label (incl. Không đủ thông tin) has its own chart colour');
  assert.equal(new Set(allLabelValues.map(item => item.color)).size, allLabelValues.length, 'chart colours stay distinct');
  const savedValues = client.overviewLabelValues([{ label: 'other', count: 16 }, { label: 'reporting_warning', count: 2 }, { label: hostile, count: 1 }]);
  assert.equal(savedValues.reduce((sum, item) => sum + item.count, 0), 19, 'saved labels outside the new rubric must not disappear from totals');
  const savedChart = client.labelBarChart(savedValues, hostile);
  assert(savedChart.includes('Nội dung khác') && savedChart.includes('Tường thuật'));
  assert(!savedChart.includes('<script id=pwn>'), 'historical label keys and source names are escaped');
  const before = requests.length, beforeConfirmations = confirmations;
  await client.handleAction(event({ action: 'overview-source', sourceId: '92' }));
  assert.equal(client.state.overviewSource, '92');
  assert(chart.innerHTML.includes('2 / 3 tin đã phân loại'));
  assert(chart.innerHTML.includes('data-label="threat" data-count="2"'));
  assert(!chart.innerHTML.includes('data-label="criticism" data-count'), 'source distribution never leaks counts from another source; empty labels draw no bar');
  assert(/Phê bình[^<]*<\/span><strong>0<\/strong>/.test(chart.innerHTML), 'legend keeps zero-count labels');
  assert(!chart.innerHTML.includes('<script id=pwn>'), 'selected source heading and descriptions are escaped');
  const sourceValues = JSON.stringify(client.overviewLabelValues(data.sources[1].labels));
  await client.handleAction(event({ action: 'overview-chart', chart: 'pie' }));
  assert.equal(client.state.overviewChart, 'pie'); assert.equal(client.state.overviewSource, '92');
  assert(chart.innerHTML.includes('overview-pie') && chart.innerHTML.includes('<circle cx="160"'), 'single-label pie renders a complete circle');
  assert.equal(JSON.stringify(client.overviewLabelValues(data.sources[1].labels)), sourceValues, 'chart mode preserves all category counts');
  await client.handleAction(event({ action: 'overview-source', sourceId: '' }));
  assert(chart.innerHTML.includes('Tất cả nguồn') && chart.innerHTML.includes('6 / 12 tin đã phân loại'));
  assert(chart.innerHTML.includes('<path d="M160,160'), 'multiple-label pie uses wedges');
  await client.handleAction(event({ action: 'overview-source', sourceId: '93' }));
  assert(chart.innerHTML.includes('Chưa có kết quả Jev hiện hành để vẽ biểu đồ tròn.'));
  assert(!chart.innerHTML.includes('NaN') && !chart.innerHTML.includes('Infinity'));
  await client.handleAction(event({ action: 'overview-chart', chart: 'bar' }));
  assert(chart.innerHTML.includes('các nhãn đều có 0 tin') && chart.innerHTML.includes('Chưa có nhãn hiện hành</span><strong>1</strong>'));
  await client.handleAction(event({ action: 'overview-source', sourceId: '9999' }));
  await client.handleAction(event({ action: 'overview-chart', chart: 'invalid' }));
  assert.equal(client.state.overviewSource, '93'); assert.equal(client.state.overviewChart, 'bar');
  assert.equal(requests.length, before, 'source selection and chart toggles do not call APIs');
  assert.equal(confirmations, beforeConfirmations, 'read-only chart interactions do not create model jobs');
  assert.equal(root.innerHTML, 'preserve full page', 'chart-only updates preserve the source controls and keyboard focus');
  await client.renderOverview(); assert.equal(client.state.overviewSource, '93', 'quiet reload keeps an existing source selection');
  fixtures.overview = { ...data, sources: data.sources.slice(0, 2) };
  await client.renderOverview(); assert.equal(client.state.overviewSource, '', 'removed sources reset to aggregate instead of stale data');
  client.state.overviewSource = '91'; client.state.db = 'other.db';
  await client.renderOverview(); assert.equal(client.state.overviewSource, '', 'database changes reset source identity');
  client.state.db = 'fixture.db';
  fixtures.overview = { counts: { messages: 0 }, sources: [], labels: [] };
  const blank = await client.renderOverview();
  assert(blank.includes('Chưa có nguồn chứa tin nhắn') && blank.includes('0 / 0 tin đã phân loại'));
  const limited = client.overviewSourceTable({ sources: Array.from({ length: 12 }, (_, index) => ({ id: index + 1, message_count: 1, classified_count: 0 })) });
  assert.equal((limited.match(/data-overview-source=/g) || []).length, 8, 'prominent source table is bounded to eight sources');
  // Heuristic panel follows the same source and chart mode; only categories with signals are drawn.
  fixtures.overview = { ...data,
    heuristic: { levels: { 'High-risk': 1, Suspicious: 2, Normal: 9, unscored: 0 }, signals: 3, categories: [{ label: 'scam', count: 1 }, { label: 'gambling', count: 2 }] },
    sources: data.sources.map((source) => source.id === 92 ? { ...source, heuristic: { levels: { 'High-risk': 0, Suspicious: 1, Normal: 2, unscored: 0 }, signals: 1, categories: [{ label: 'scam', count: 1 }] } } : source) };
  client.state.overviewSource = ''; client.state.overviewChart = 'bar';
  const heuristicHtml = await client.renderOverview();
  assert(heuristicHtml.includes('Phân bố theo heuristic') && heuristicHtml.includes('overview-heuristic-content'));
  assert(heuristicHtml.includes('3 / 12 tin có tín hiệu (điểm ≥ 25)') && heuristicHtml.includes('Rủi ro cao'));
  assert(!heuristicHtml.includes('Chưa chấm'), 'the unscored chip only appears when some messages lack a heuristic score');
  assert(heuristicHtml.includes('Tín hiệu heuristic') && heuristicHtml.indexOf('overview-source-panel') < heuristicHtml.indexOf('overview-chart-panel'), 'source picker sits above the side-by-side charts');
  assert.equal((heuristicHtml.match(/aria-label="Dạng biểu đồ"/g) || []).length, 1, 'one chart switch drives both charts');
  assert(heuristicHtml.includes('id="heuristic-chart-title"') && heuristicHtml.includes('id="label-chart-title"'), 'two charts keep unique accessible ids');
  const heuristicBars = client.heuristicChartMarkup(fixtures.overview);
  assert(heuristicBars.indexOf('data-label="gambling"') < heuristicBars.indexOf('data-label="scam"'), 'heuristic groups are sorted by count');
  assert(!heuristicBars.includes('data-label="criticism"'), 'zero-count heuristic groups are not drawn');
  client.state.overviewSource = '92';
  assert(client.heuristicChartMarkup(fixtures.overview).includes('1 / 3 tin có tín hiệu'), 'heuristic panel follows the selected source');
  client.state.overviewSource = '93';
  assert(client.heuristicChartMarkup(fixtures.overview).includes('Chưa có tin nào đạt ngưỡng heuristic'), 'sources without heuristic data render an empty state');
  client.state.overviewSource = '';
  assert(client.heuristicChartMarkup({ ...fixtures.overview, heuristic: { levels: { unscored: 4 }, categories: [] } }).includes('Chưa chấm'), 'unscored messages are shown when present');
  client.state.overviewChart = 'pie'; client.state.overviewSource = '';
  assert(client.heuristicChartMarkup(fixtures.overview).includes('overview-pie') && client.heuristicChartMarkup(fixtures.overview).includes('66,7%'));
  fixtures.overview = previous;
  client.state.overviewSource = ''; client.state.overviewChart = 'bar';
  await client.renderOverview();
  console.log('PASS overview aggregate/source counts, bar/pie parity, empty states and read-only interactions');
}
const allowedJobFields = {
  collect: ['channels', 'limit', 'jev', 'jev_limit', 'demo'],
  watch: ['channels', 'jev', 'jev_limit', 'minutes', 'cycles', 'once'],
  lookup: ['username', 'limit'],
  search: ['keyword', 'limit'],
  'collect-search': ['keyword'],
  download: ['url', 'album', 'library'],
  video_analyze: ['path', 'vision', 'language', 'model', 'interval', 'ocr', 'ocr_language'],
  image_analyze: ['path', 'ocr_language', 'vision', 'allow_remote'],
  image_classify: ['image_id', 'allow_partial', 'recheck'],
  video_classify: ['analysis_id', 'allow_partial', 'recheck'],
};
for (const [view, html] of [...Object.entries(rendered), ['CollectFields', client.collectFields('collect')]]) {
  assert(!/<(?:input|select|textarea)\b[^>]*\bname="(?:backend|session)"/.test(html), `${view} has no Telegram backend/session fields`);
  assert(!/\bid="[^"]*-(?:backend|session)"/.test(html), `${view} has no obsolete Telegram control IDs`);
  for (const [, kind, contents] of html.matchAll(/<form\b[^>]*data-form="([^"]+)"[^>]*>([\s\S]*?)<\/form>/g)) {
    if (!allowedJobFields[kind]) continue;
    for (const [, name] of contents.matchAll(/<(?:input|select|textarea)\b[^>]*\bname="([^"]+)"/g)) {
      const uiOnly = kind === 'watch' && name === 'infinite'; // Converted to once before POST.
      assert(uiOnly || allowedJobFields[kind].includes(name), `${kind} renders only supported API or explicitly UI-only field ${name}`);
    }
  }
}
function control(html, id) {
  const match = html.match(new RegExp(`<(?:input|select|textarea)\\b[^>]*\\bid="${id}"[^>]*>`));
  assert(match, `rendered control ${id} exists`);
  return match[0];
}
assert(!rendered.Collection.includes('id="watch-limit"'), 'watch has no history limit control');
assert(!rendered.Collection.includes('id="watch-form"'), 'legacy continuous watch form is removed');
assert(!rendered.Collection.includes('Theo dõi liên tục'), 'longterm watch replaces the old label');
assert(rendered.Collection.includes('Thu thập và theo dõi dài hạn'));
assert(rendered.Collection.includes('data-action="watch-create"'), 'creation remains below the list');
assert(control(rendered.Collection, 'collect-global-limit').includes('max="1000"'));
assert(control(rendered.Video, 'video-interval').includes('max="60"'));
assert(control(rendered.Video, 'video-interval').includes('min="0.5"'));
assert(rendered.Video.includes('Số giây mỗi khung hình'));
assert(rendered.Video.includes('Sử dụng mô hình thị giác'));
assert(!rendered.Video.includes('video-skip-vision'), 'the skip-vision checkbox is gone');
assert(!rendered.Collection.includes('https://t.me/kenh_khac'));
for (const [view, id] of [['Messages', 'messages-query'], ['Profiles', 'profiles-filter-query']]) {
  assert(control(rendered[view], id).includes('maxlength="256"'), `${id} respects backend text cap`);
}
const language = rendered.Video.match(/<select id="video-language"[^>]*>([\s\S]*?)<\/select>/);
assert(language, 'language uses constrained native select');
assert.deepEqual([...language[1].matchAll(/<option value="([^"]+)"/g)].map(match => match[1]), ['vi', 'en', 'auto']);
for (const [view, prefix] of [['Image', 'image'], ['Video', 'video']]) {
  const ocrLanguage = rendered[view].match(new RegExp(`<select id="${prefix}-ocr-language"[^>]*>([\\s\\S]*?)<\\/select>`));
  assert(ocrLanguage, `${view} has an OCR language select`);
  assert.deepEqual([...ocrLanguage[1].matchAll(/<option value="([^"]+)"/g)].map(match => match[1]), ['vie+eng', 'vie', 'eng']);
  assert(ocrLanguage[1].includes('value="vie+eng" selected'), 'bilingual OCR is default');
}
assert(control(rendered.Video, 'video-ocr').includes('checked'), 'new dashboard video jobs default OCR ON');
assert(!control(rendered.Image, 'image-vision').includes('checked'), 'semantic image vision remains explicit opt-in');
assert(rendered.Image.includes('class="image-preview"'));
assert(!rendered.Image.includes('Vị trí pixel') && !rendered.Image.includes('"left"'),
  'raw word boxes with pixel coordinates are not rendered');
assert(!rendered.Image.includes('OCR chỉ nhận diện chữ'), 'redundant image result note is gone');
assert(!rendered.Image.includes('đồng nghĩa ảnh an toàn'), 'image note does not duplicate the safety caveat');
assert(rendered.Image.includes('Chưa chạy thị giác'));
assert(rendered.Video.includes('00:01.2'));
assert(client.mediaStageNote(null, 'OCR').includes('Chưa có kết quả'));
assert(client.mediaStageNote({ status: 'success', text: '' }, 'OCR').includes('Không có nội dung'));
console.log('PASS compact image/video disclosures, partial gaps, defaults, field allowlists, and constrained languages');
assert(client.messageRows([message]).includes('&lt;script id=pwn&gt;'));
assert(client.messageRows([message]).includes('Kết quả cũ'));
assert(client.messageRows([message]).includes('Rủi ro cao'), 'heuristic level is translated for display');
assert(!client.messageRows([message]).includes('scam_indicators'));
assert(!client.labelBadge('scam_indicators', 'success').includes('scam_indicators'), 'legacy label keys do not leak');
assert(client.labelBadge('criticism', 'success').includes('Phê bình / chính kiến'),
  'criticism label renders with its Vietnamese name');
assert(client.messageRows([{ ...message, classification_stale: false }]).includes('Phê bình / chính kiến'),
  'criticism badge appears in message rows');
assert(client.labelBadge(null, 'error').includes('Lỗi phân loại'));
assert(client.labelBadge(null).includes('Chưa phân loại'));
assert(!client.labelBadge(null).includes('an toàn'));
client.state.expandedJobs.set('saved', fixtures.jobs.items[0]);
const hostileJob = fixtures.jobs.items[0];
client.state.expandedJobs.set(String(hostileJob.id), { logs: Array.isArray(hostileJob.logs) ? hostileJob.logs : ['[!] <script id=pwn>'] });
assert(client.jobDetail(hostileJob).includes('&lt;script id=pwn&gt;'));
assert(!client.jobDetail(hostileJob).includes('<script id=pwn>'));
client.state.expandedJobs.clear();
assert.equal(client.externalUrl('javascript:alert(1)'), '');
assert.equal(client.externalUrl('data:text/html,hello'), '');
assert.equal(client.externalUrl('https://t.me/example/1'), 'https://t.me/example/1');
assert.equal(client.safeMediaUrl('https://evil.invalid/api/media?path=x'), '');
assert.equal(client.safeMediaUrl('/other?path=x'), '');
assert.equal(client.mediaUrl('../private'), '');
assert.equal(client.mediaUrl('/etc/passwd'), '');
assert(client.safeMediaUrl('/api/media?path=clip.mp4').startsWith(location.origin));
assert.equal(client.mediaUrl('clip "&.mp4'), '/api/media?path=clip%20%22%26.mp4');
console.log('PASS malicious DB fields, stale labels, job logs, and external/media URL restrictions');

for (const path of ['jobs', 'settings', 'jobs/fixture/cancel']) {
  await client.api(path, { method: 'POST', body: {} });
  assert.equal(requests.at(-1).options.headers['X-Dashboard-Token'], 'fixture-dashboard-token');
  assert.equal(requests.at(-1).url.search, '', 'POST endpoints reject every query parameter');
}
await client.api('messages?query=fixture');
assert.equal(requests.at(-1).url.searchParams.get('db'), 'fixture.db', 'GET data endpoints use selected database');
assert.equal(requests.at(-1).url.searchParams.get('query'), 'fixture');
const savedBootstrap = client.state.bootstrap;
client.state.bootstrap = null;
await assert.rejects(() => client.api('jobs', { method: 'POST', body: {} }), error => error.status === 403);
client.state.bootstrap = savedBootstrap;
for (const status of [401, 403, 500]) {
  responseStatus = status;
  responseError = hostile;
  await assert.rejects(() => client.api('overview'), error => {
    assert.equal(error.status, status);
    assert.equal(error.message, status === 401 ? 'Cần đăng nhập.' : status === 403 ? 'Tài khoản không đủ quyền.' : 'Máy chủ gặp lỗi. ' + hostile);
    if (status === 401) assert.equal(location.href, '/login');
    if (status === 403) assert.equal(document.querySelector('#toast').children.at(-1).children.find(child => child.className === 'fx-toast-message').textContent, 'Tài khoản không đủ quyền.');
    client.showPageError(error);
    const html = document.querySelector('#view-root').innerHTML;
    assert(html.includes('role="alert"'));
    assert(!html.includes('<script id=pwn>'));
    return true;
  });
  console.log(`PASS visible escaped API error ${status}`);
}
// A dashboard started before an update lacks new routes: say so instead of a bare 404.
responseStatus = 404;
for (const error of ['Không tìm thấy API.', hostile]) {
  responseError = error;
  await assert.rejects(() => client.api('cases/1/delete', { method: 'POST', body: {} }), (thrown) => {
    if (error === hostile) return thrown.code === 'fixture_error' && thrown.message === hostile;
    return thrown.code === 'stale_server' && thrown.message.includes('python main.py dashboard --open');
  });
}
console.log('PASS unknown API routes explain that the running dashboard must be restarted');
responseStatus = 200;
console.log('PASS POST token enforcement and selected database');

function form(kind, entries, extra = {}) {
  const error = element(), status = element(), submit = element();
  return {
    entries, dataset: { form: kind }, reportValidity() { return true; },
    closest() { return this; },
    querySelector(selector) {
      assert(!/\[name="(?:backend|session)"\]/.test(selector), 'forms never query obsolete Telegram controls');
      if (selector === '[data-form-error]') return error;
      if (selector === '[data-form-status]') return status;
      if (selector === 'button[type="submit"]') return submit;
      return extra[selector] || null;
    },
    querySelectorAll() { return []; },
  };
}
const staleWatch = form('watch', [['channels', '@fixture'], ['cycles', 3], ['minutes', 5]]);
const beforeStaleWatch = requests.length;
await client.submitForm({ target: staleWatch, preventDefault() {} });
assert.equal(requests.length, beforeStaleWatch, 'stale watch form cannot submit subprocess jobs');
const historicWatch = { id: 'historic-watch', kind: 'watch', status: 'succeeded', params: { channels: '@fixture', once: true, minutes: 5, cycles: 3 } };
assert(client.jobParamsShort(historicWatch).includes('@fixture'));
assert(client.jobParamsShort(historicWatch).includes('phút: 5'));
client.state.jobs = [historicWatch];
assert(client.jobsMarkup().includes('historic-watch'), 'historic watch records still render');
assert(client.jobsMarkup().includes('Theo dõi'), 'historic watch label remains available');
assert.equal(client.jobResultTarget(historicWatch).params.username, 'fixture');
{
  for (const kind of ['image', 'video']) {
    const html = client.mediaDownloadPanel(kind);
    assert(html.includes('data-form="download"') && html.includes(`id="${kind}-download-url"`));
    assert(html.includes(`name="library" value="${kind}"`), 'the panel records which library to open afterwards');
    assert(/id="[a-z]+-download-album"[^>]*name="album" checked/.test(html), 'album download is on by default');
  }
  const imageTarget = client.jobResultTarget({ kind: 'download', params: { library: 'image' } });
  assert.equal(imageTarget.view, 'image');
  assert.equal(client.jobResultTarget({ kind: 'download', params: {} }).view, 'video', 'older jobs keep opening the video library');
  console.log('PASS media download panel offers photos/videos/albums in both libraries');
}
const mediaPosts = () => requests.filter((request) => request.options.method === 'POST' && /"kind":"(?:image|video)_/.test(request.options.body));
const submit = (item) => client.submitForm({ target: item, preventDefault() {} });
for (const [kind, entries, expected] of [
  ['collect', [['channels', '@fixture'], ['limit', 12]], { channels: '@fixture', limit: 12 }],
  ['lookup', [['username', '123456789']], { username: '123456789' }],
  ['search', [['keyword', 'fixture'], ['limit', 12]], { keyword: 'fixture', limit: 12 }],
  ['download', [['url', 'https://t.me/fixture/12']], { url: 'https://t.me/fixture/12' }],
]) {
  const before = requests.length;
  await submit(form(kind, [...entries, ['backend', 'web'], ['session', 'obsolete-session']]));
  const post = requests.slice(before).find((request) => request.options.method === 'POST' && JSON.parse(request.options.body).kind === kind);
  assert(post, `${kind} submits a job with stale controls present`);
  assert.deepEqual(JSON.parse(post.options.body).params, expected, `${kind} strips obsolete backend/session values`);
}
console.log('PASS Telegram forms omit backend/session despite stale form entries');
let mediaCount = mediaPosts().length;
const localOcr = form('image_analyze', [['path', 'poster.png'], ['ocr_language', 'vie+eng'], ['vision', false]]);
const confirmsBeforeOcr = confirmations;
await submit(localOcr);
assert.equal(mediaPosts().length, ++mediaCount);
assert.equal(confirmations, confirmsBeforeOcr, 'local OCR does not trigger remote-model confirmation');
assert.deepEqual(JSON.parse(mediaPosts().at(-1).options.body).params, { path: 'poster.png', ocr_language: 'vie+eng', vision: false });
await submit(form('image_classify', [['image_id', '1'], ['allow_partial', true], ['recheck', false]]));
assert.equal(mediaPosts().length, mediaCount, 'missing Jev key blocks classification before send');
client.state.bootstrap.config.jev_configured = true;
confirmed = false;
await submit(form('image_classify', [['image_id', '1']]));
assert.equal(mediaPosts().length, mediaCount, 'cancelled model confirmation sends no classification');
confirmed = true;
await submit(form('image_classify', [['image_id', '1']]));
assert.equal(mediaPosts().length, ++mediaCount);
assert.deepEqual(JSON.parse(mediaPosts().at(-1).options.body).params, { image_id: 1, allow_partial: true },
  'partial evidence is flagged automatically, with no consent or recheck field');
await submit(form('video_analyze', [['path', 'clip.mp4'], ['language', 'auto'], ['model', 'tiny'], ['interval', 2], ['vision', false], ['ocr', true], ['ocr_language', 'eng']]));
assert.equal(mediaPosts().length, ++mediaCount);
assert.equal(JSON.parse(mediaPosts().at(-1).options.body).params.ocr, true);
assert.equal(JSON.parse(mediaPosts().at(-1).options.body).params.language, 'auto');
assert.equal(JSON.parse(mediaPosts().at(-1).options.body).params.interval, 2);
fixtures.images.analyses[0].status = 'ready';
await submit(form('image_classify', [['image_id', '1']]));
assert.equal(mediaPosts().length, ++mediaCount, 'complete ready evidence sends no partial flag');
assert.deepEqual(JSON.parse(mediaPosts().at(-1).options.body).params, { image_id: 1 });
fixtures.images.analyses[0].status = 'partial';
client.state.bootstrap.config.jev_configured = false;
console.log('PASS local image OCR payload and separate keyed/consented/confirmed Jev and video OCR jobs');
const password = element();
password.value = 'fixture-secret';
const keyForm = form('settings', [['jev_key', 'fixture-secret']], { '[name="jev_key"]': password });
confirmed = false;
const requestCount = requests.length;
await client.submitForm({ target: keyForm, preventDefault() {} });
assert.equal(password.value, '', 'password is cleared even when confirmation is cancelled');
assert.equal(requests.length, requestCount, 'cancelled confirmation sends no key');
for (const [url, module] of modules) {
  if (!url.endsWith('/reviews.js')) assert(!/\blocalStorage\s*(?:\.\s*(?:setItem|getItem|removeItem|clear)\b|\[)/.test(module), 'only review module stores the reviewer name');
}
assert(source.includes('localStorage.setItem(REVIEWER_KEY, state.reviewer)'), 'only reviewer name is persisted');
console.log('PASS obsolete watch form rejection, historic watch rendering, and cleared password');

// Vision settings: fields, labels, placement, status rows, and provider behavior.
const visionSettings = rendered.Settings;
assert(visionSettings.includes('<form data-form="vision">'), 'settings renders a vision form');
assert(visionSettings.indexOf('Xóa khóa phiên') < visionSettings.indexOf('data-form="vision"'), 'vision panel sits below the Jev key panel');
assert(visionSettings.indexOf('Dữ liệu và sao lưu') < visionSettings.indexOf('data-form="vision"'), 'general backups precede the models tab');
assert(control(rendered.Image, 'image-vision').includes('disabled'), 'unconfigured vision checkbox is disabled');
const visionProviderSelect = visionSettings.match(/<select id="vision-provider"[^>]*>([\s\S]*?)<\/select>/);
assert(visionProviderSelect, 'vision provider select exists');
assert.deepEqual([...visionProviderSelect[1].matchAll(/<option value="([^"]+)"/g)].map((match) => match[1]), ['gemini', 'deepseek', 'openai']);
assert(visionProviderSelect[1].includes('DeepSeek API'), 'deepseek is offered as a vision provider');
assert(visionProviderSelect[1].includes('value="gemini" selected'), 'gemini is the default provider');
assert(visionSettings.includes('Gemini API') && visionSettings.includes('OpenAI-compatible / Qwen-VL cục bộ'));
const visionModelTag = control(visionSettings, 'vision-model');
assert(visionModelTag.includes('name="vision_model"') && visionModelTag.includes('required'), 'model is required');
assert(visionModelTag.includes('placeholder="vd: gemini-2.5-flash"'));
const visionKeyTag = control(visionSettings, 'vision-key');
assert(visionKeyTag.includes('name="vision_key"') && visionKeyTag.includes('type="password"'));
assert(visionKeyTag.includes('autocomplete="off"') && visionKeyTag.includes('spellcheck="false"'));
assert(!visionKeyTag.includes('value='), 'vision key is never prefilled');
assert(visionSettings.includes('file cục bộ 0600') && visionSettings.includes('dashboard_secrets.json'));
const visionUrlTag = control(visionSettings, 'vision-url');
assert(visionUrlTag.includes('name="vision_url"'), 'vision url field exists');
assert(visionUrlTag.includes('placeholder="http://127.0.0.1:11434/v1/chat/completions"'));
assert(visionUrlTag.includes('disabled'), 'gemini disables the endpoint field');
assert(visionSettings.includes('loopback') && visionSettings.includes('HTTPS'));
assert(visionSettings.includes('Lưu cấu hình thị giác'));
const visionFormHtml = visionSettings.match(/<form data-form="vision">([\s\S]*?)<\/form>/)[1];
assert.deepEqual([...visionFormHtml.matchAll(/<(?:input|select|textarea)\b[^>]*\bname="([^"]+)"/g)].map((match) => match[1]).sort(),
  ['vision_key', 'vision_model', 'vision_provider', 'vision_url'], 'vision form sends only settings fields');
assert(visionSettings.includes('data-action="clear-vision"') && visionSettings.includes('Xóa cấu hình thị giác'));
assert(visionSettings.includes('không xác thực khóa'), 'panel warns that saving does not validate the key');
assert(visionSettings.includes('Chưa cấu hình'));
const baseVisionConfig = client.state.bootstrap.config;
client.state.bootstrap.config = { ...baseVisionConfig, vision_configured: true, vision_provider: 'gemini', vision_model: 'gemini-2.5-flash', vision_remote: true, vision_key_set: true };
const remoteGeminiSettings = await client.renderSettings();
assert(remoteGeminiSettings.includes('Gemini · gemini-2.5-flash'), 'gemini status names the model');
assert(remoteGeminiSettings.includes('gửi ảnh ra ngoài, có thể tính phí'), 'remote status warns about upload cost');
assert(remoteGeminiSettings.includes('Đã cấu hình'));
client.state.bootstrap.config = { ...baseVisionConfig, vision_configured: true, vision_provider: 'openai', vision_model: 'qwen2.5-vl', vision_remote: false, vision_key_set: true, vision_endpoint_set: true };
const localOpenaiSettings = await client.renderSettings();
assert(localOpenaiSettings.includes('OpenAI-compatible · qwen2.5-vl'), 'openai status names the model');
assert(!localOpenaiSettings.includes('gửi ảnh ra ngoài'));
assert(!control(localOpenaiSettings, 'vision-url').includes('disabled'), 'openai keeps the endpoint field editable');
client.state.bootstrap.config = { ...baseVisionConfig, vision_configured: true, vision_provider: 'deepseek', vision_model: 'deepseek-flash', vision_remote: true, vision_key_set: true };
const deepseekSettings = await client.renderSettings();
assert(deepseekSettings.includes('DeepSeek · deepseek-flash'), 'deepseek status names the model');
assert(control(deepseekSettings, 'vision-url').includes('disabled'), 'deepseek uses the official endpoint only');
assert(control(deepseekSettings, 'vision-model').includes('placeholder="deepseek-flash"'));
assert(/data-vision-model-note hidden/.test(deepseekSettings), 'deepseek-flash hides the text-only model warning');
client.state.bootstrap.config = { ...baseVisionConfig, vision_configured: true, vision_provider: 'deepseek', vision_model: 'deepseek-v4-pro', vision_remote: true, vision_key_set: true };
const deepseekTextOnly = await client.renderSettings();
assert(/data-vision-model-note>/.test(deepseekTextOnly) && deepseekTextOnly.includes('deepseek-v4-pro chỉ nhận text'), 'text-only deepseek model shows a warning');
client.state.bootstrap.config = baseVisionConfig;
const providerField = element();
providerField.value = 'gemini';
const urlField = element();
urlField.value = 'http://127.0.0.1:11434/v1/chat/completions';
urlField.disabled = false;
const syncableVisionForm = form('vision', [], { '[name="vision_provider"]': providerField, '[name="vision_url"]': urlField });
client.syncVisionForm(syncableVisionForm);
assert.equal(urlField.disabled, true, 'gemini disables the url input');
assert.equal(urlField.value, '', 'gemini clears the url input');
providerField.value = 'openai';
client.syncVisionForm(syncableVisionForm);
assert.equal(urlField.disabled, false, 'openai enables the url input');
const modelField = element();
modelField.value = 'gemini-2.5-flash';
const noteField = element();
noteField.hidden = true;
const deepseekSyncForm = form('vision', [], { '[name="vision_provider"]': providerField, '[name="vision_url"]': urlField, '[name="vision_model"]': modelField, '[data-vision-model-note]': noteField });
providerField.value = 'deepseek';
urlField.value = 'https://example.invalid/v1';
client.syncVisionForm(deepseekSyncForm);
assert.equal(urlField.disabled, true, 'deepseek disables the url input');
assert.equal(urlField.value, '', 'deepseek clears the url input');
assert.equal(modelField.value, 'deepseek-flash', 'switching to deepseek replaces a gemini model with deepseek-flash');
assert.equal(noteField.hidden, true);
modelField.value = 'deepseek-v4-pro';
client.syncVisionForm(deepseekSyncForm);
assert.equal(noteField.hidden, false, 'text-only deepseek model reveals the warning');
const imageFormNode = document.querySelector('form[data-form="image_analyze"]');
const imageConsentNode = element();
const imageVisionNode = { checked: false };
imageFormNode.querySelector = (selector) => selector === '[name="vision"]' ? imageVisionNode : selector === '[name="allow_remote"]' ? imageConsentNode : null;
client.syncFormOptions();
assert.equal(imageConsentNode.disabled, true, 'image consent starts disabled while vision is off');
imageVisionNode.checked = true;
client.syncFormOptions();
assert.equal(imageConsentNode.disabled, false, 'image consent enables with the vision checkbox');
const videoFormNode = document.querySelector('form[data-form="video_analyze"]');
assert(videoFormNode, 'video analysis form exists');
imageFormNode.querySelector = () => null;
videoFormNode.querySelector = () => null;
console.log('PASS vision settings fields, labels, provider behavior, and status rows');

// Vision settings POST bodies: gemini and openai variants omit empty fields.
const lastSettingsPost = () => requests.findLast((request) => request.options.method === 'POST' && request.url.pathname === '/api/settings');
const geminiKeyValue = 'AIza-fixture-key-0123456789';
const geminiKeyInput = element();
geminiKeyInput.value = geminiKeyValue;
const geminiVision = form('vision', [
  ['vision_provider', 'gemini'], ['vision_model', ' gemini-2.5-flash '], ['vision_key', ` ${geminiKeyValue} `], ['vision_url', ''],
], { '[name="vision_key"]': geminiKeyInput });
confirmed = true;
const postsBeforeGemini = requests.length;
await submit(geminiVision);
const geminiVisionPost = requests.slice(postsBeforeGemini).find((request) => request.options.method === 'POST' && request.url.pathname === '/api/settings');
assert(geminiVisionPost, 'gemini vision settings are posted');
assert.equal(geminiKeyInput.value, '', 'vision key input is cleared immediately');
assert.deepEqual(JSON.parse(geminiVisionPost.options.body), { vision_provider: 'gemini', vision_model: 'gemini-2.5-flash', vision_key: geminiKeyValue });
assert(!Object.hasOwn(JSON.parse(geminiVisionPost.options.body), 'vision_url'), 'gemini omits the empty url');
await submit(form('vision', [['vision_provider', 'openai'], ['vision_model', 'qwen2.5-vl'], ['vision_key', ''], ['vision_url', ' http://127.0.0.1:11434/v1/chat/completions ']]));
const loopbackVisionBody = JSON.parse(lastSettingsPost().options.body);
assert.deepEqual(loopbackVisionBody, { vision_provider: 'openai', vision_model: 'qwen2.5-vl', vision_url: 'http://127.0.0.1:11434/v1/chat/completions' });
assert(!Object.hasOwn(loopbackVisionBody, 'vision_key'), 'loopback openai may omit the key');
await submit(form('vision', [['vision_provider', 'openai'], ['vision_model', 'qwen2.5-vl'], ['vision_key', 'sk-fixture'], ['vision_url', 'https://vision.example.test/v1/chat/completions']]));
const remoteVisionBody = JSON.parse(lastSettingsPost().options.body);
assert.equal(remoteVisionBody.vision_key, 'sk-fixture');
assert.equal(remoteVisionBody.vision_url, 'https://vision.example.test/v1/chat/completions');
const postsBeforeInvalid = requests.length;
const geminiNoKey = form('vision', [['vision_provider', 'gemini'], ['vision_model', 'gemini-2.5-flash']]);
await submit(geminiNoKey);
assert.equal(requests.length, postsBeforeInvalid, 'gemini without a key is blocked client-side');
assert(geminiNoKey.querySelector('[data-form-error]').textContent.includes('API key'));
const openaiNoUrl = form('vision', [['vision_provider', 'openai'], ['vision_model', 'qwen2.5-vl']]);
await submit(openaiNoUrl);
assert.equal(requests.length, postsBeforeInvalid, 'openai without a url is blocked client-side');
assert(openaiNoUrl.querySelector('[data-form-error]').textContent.includes('URL endpoint'));
const insecureRemote = form('vision', [['vision_provider', 'openai'], ['vision_model', 'qwen2.5-vl'], ['vision_url', 'http://vision.example.test/v1/chat/completions']]);
await submit(insecureRemote);
assert.equal(requests.length, postsBeforeInvalid, 'remote HTTP is blocked client-side');
assert(insecureRemote.querySelector('[data-form-error]').textContent.includes('HTTPS'));
const cancelKeyInput = element();
cancelKeyInput.value = 'cancel-secret';
const cancelVision = form('vision', [['vision_provider', 'gemini'], ['vision_model', 'gemini-2.5-flash'], ['vision_key', 'cancel-secret']], { '[name="vision_key"]': cancelKeyInput });
confirmed = false;
const postsBeforeCancel = requests.length;
await submit(cancelVision);
assert.equal(cancelKeyInput.value, '', 'vision key is cleared even when confirmation is cancelled');
assert.equal(requests.length, postsBeforeCancel, 'cancelled vision confirmation sends nothing');
confirmed = true;
const rejectedKeyInput = element();
rejectedKeyInput.value = 'invalid-secret';
const rejectedVision = form('vision', [['vision_provider', 'gemini'], ['vision_model', 'gemini-2.5-flash'], ['vision_key', 'invalid-secret']], { '[name="vision_key"]': rejectedKeyInput });
responseStatus = 400;
responseError = 'Khóa thị giác không hợp lệ.';
await submit(rejectedVision);
assert.equal(rejectedKeyInput.value, '', 'vision key is cleared after a server rejection');
assert(rejectedVision.querySelector('[data-form-error]').textContent.includes('Khóa thị giác không hợp lệ.'));
responseStatus = 200;
console.log('PASS vision settings POST groups, trimming, validation, and cleared password');

client.state.bootstrap.config = { ...baseVisionConfig, vision_configured: true, vision_provider: 'gemini', vision_model: 'gemini-2.5-flash', vision_remote: true, vision_key_set: true };
const configuredSettings = await client.renderSettings();
assert(!configuredSettings.includes(geminiKeyValue), 'vision key is never rendered');
assert(!configuredSettings.includes('sk-fixture'), 'remote vision key is never rendered');
assert(!requests.some((request) => request.url.href.includes(geminiKeyValue)), 'vision key never appears in a URL');
const remoteImageHtml = await client.renderImage();
assert(remoteImageHtml.includes('name="allow_remote"'), 'remote image form renders consent');
assert(remoteImageHtml.includes('Tôi đồng ý gửi ảnh tới model từ xa (có thể tính phí)'));
assert(control(remoteImageHtml, 'image-allow-remote').includes('disabled'), 'image consent starts disabled');
const remoteVideoHtml = await client.renderVideo();
assert(remoteVideoHtml.includes('name="vision"'), 'video form exposes the vision toggle');
assert(!control(remoteVideoHtml, 'video-vision').includes('disabled'), 'vision toggle is enabled when configured');
assert(!remoteVideoHtml.includes('video-allow-remote'), 'video form no longer asks for separate remote consent');
assert(!remoteImageHtml.includes(geminiKeyValue));
console.log('PASS vision key never rendered and consent controls render for remote models');

mediaCount = mediaPosts().length;
const imageNeedsConsent = form('image_analyze', [['path', 'poster.png'], ['ocr_language', 'vie+eng'], ['vision', true]]);
await submit(imageNeedsConsent);
assert.equal(mediaPosts().length, mediaCount, 'remote image vision requires consent');
assert(imageNeedsConsent.querySelector('[data-form-error]').textContent.includes('xác nhận'));
await submit(form('image_analyze', [['path', 'poster.png'], ['ocr_language', 'vie+eng'], ['vision', true], ['allow_remote', true]]));
assert.equal(mediaPosts().length, ++mediaCount);
assert.deepEqual(JSON.parse(mediaPosts().at(-1).options.body).params, { path: 'poster.png', ocr_language: 'vie+eng', vision: true, allow_remote: true });
const imageRemoteParams = JSON.parse(mediaPosts().at(-1).options.body).params;
assert(!JSON.stringify(imageRemoteParams).includes(geminiKeyValue), 'vision key never enters job params');
await submit(form('image_analyze', [['path', 'poster.png'], ['ocr_language', 'vie+eng'], ['vision', false], ['allow_remote', true]]));
assert.equal(mediaPosts().length, ++mediaCount);
const localImageParams = JSON.parse(mediaPosts().at(-1).options.body).params;
assert.equal(localImageParams.vision, false);
assert(!Object.hasOwn(localImageParams, 'allow_remote'), 'consent is dropped when image vision is off');
await submit(form('video_analyze', [['path', 'clip.mp4'], ['vision', true], ['interval', 2.5], ['language', 'auto'], ['model', 'tiny'], ['ocr', true], ['ocr_language', 'eng']]));
assert.equal(mediaPosts().length, ++mediaCount);
assert.deepEqual(JSON.parse(mediaPosts().at(-1).options.body).params,
  { path: 'clip.mp4', vision: true, interval: 2.5, language: 'auto', model: 'tiny', ocr: true, ocr_language: 'eng' });
await submit(form('video_analyze', [['path', 'clip.mp4'], ['vision', false], ['interval', 5], ['language', 'vi'], ['model', 'tiny'], ['ocr', true], ['ocr_language', 'vie+eng']]));
assert.equal(mediaPosts().length, ++mediaCount);
const skippedVisionParams = JSON.parse(mediaPosts().at(-1).options.body).params;
assert.equal(skippedVisionParams.vision, false);
assert(!Object.hasOwn(skippedVisionParams, 'allow_remote'), 'no remote consent parameter is sent any more');
assert(!Object.hasOwn(skippedVisionParams, 'max_frames'), 'frame budget is replaced by interval');
console.log('PASS remote consent gating for image and video jobs');

client.state.view = 'settings';
const clearVisionTarget = { dataset: { action: 'clear-vision' }, disabled: false, tagName: 'BUTTON' };
clearVisionTarget.closest = (selector) => selector === '[data-action]' ? clearVisionTarget : null;
const postsBeforeClear = requests.length;
confirmed = false;
await client.handleAction({ target: clearVisionTarget });
assert.equal(requests.length, postsBeforeClear, 'cancelled clear-vision sends nothing');
confirmed = true;
await client.handleAction({ target: clearVisionTarget });
const clearVisionPost = requests.slice(postsBeforeClear).find((request) => request.options.method === 'POST' && request.options.body.includes('clear_vision'));
assert(clearVisionPost, 'clear-vision posts to settings');
assert.deepEqual(JSON.parse(clearVisionPost.options.body), { clear_vision: true });
assert(requests.slice(requests.indexOf(clearVisionPost)).some((request) => request.options.method === 'GET' && request.url.pathname === '/api/bootstrap'), 'clear-vision refreshes bootstrap');
client.state.bootstrap.config = baseVisionConfig;
console.log('PASS clear-vision action posts only clear_vision and refreshes state');

// Telegram API settings: status, fields, validation, exact POST body, cleared hash.
const telegramConfig = { ...baseVisionConfig, api_configured: true, api_id: 123456789 };
client.state.bootstrap.config = telegramConfig;
const telegramSettings = await client.renderSettings();
assert(telegramSettings.includes('<form data-form="telegram-api"'), 'settings renders the Telegram API form');
assert(telegramSettings.includes('Cấu hình phiên Telegram'));
assert(telegramSettings.indexOf('data-form="vision"') < telegramSettings.indexOf('data-form="telegram-api"'), 'telegram panel follows the vision panel');
assert(telegramSettings.indexOf('Dữ liệu và sao lưu') < telegramSettings.indexOf('data-form="telegram-api"'), 'general backups precede the Telegram tab');
const apiIdTag = control(telegramSettings, 'telegram-api-id');
assert(apiIdTag.includes('name="api_id"') && apiIdTag.includes('type="number"'));
assert(apiIdTag.includes('min="1"') && apiIdTag.includes('max="2147483647"') && apiIdTag.includes('step="1"'));
assert(apiIdTag.includes('inputmode="numeric"') && apiIdTag.includes('required'));
assert(apiIdTag.includes('value="123456789"'), 'configured api_id is prefilled');
assert(telegramSettings.includes('api_id 123456789'));
assert(telegramSettings.includes('json_folder/tg_api.json') && telegramSettings.includes('0600'));
assert(telegramSettings.includes('không mã hoá'));
const apiHashTag = control(telegramSettings, 'telegram-api-hash');
assert(apiHashTag.includes('type="password"') && apiHashTag.includes('maxlength="32"'));
assert(apiHashTag.includes('pattern="[0-9a-fA-F]{32}"'));
assert(apiHashTag.includes('autocomplete="off"') && apiHashTag.includes('required'));
assert(!apiHashTag.includes('value='), 'api_hash is never prefilled');
assert(telegramSettings.includes('.venv-api/bin/python main.py api --login'), 'login remains CLI-only');
const telegramFormHtml = telegramSettings.match(/<form data-form="telegram-api"[^>]*>([\s\S]*?)<\/form>/)[1];
assert.deepEqual([...telegramFormHtml.matchAll(/<(?:input|select|textarea)\b[^>]*\bname="([^"]+)"/g)].map((match) => match[1]).sort(), ['api_hash', 'api_id']);
client.state.bootstrap.config = { ...baseVisionConfig };
const unconfiguredTelegram = await client.renderSettings();
assert(unconfiguredTelegram.includes('Chưa cấu hình — API cần api_id/api_hash.'));
assert(control(unconfiguredTelegram, 'telegram-api-id').includes('value=""'), 'unconfigured api_id is blank');
console.log('PASS telegram api settings form, configured api_id, status, and CLI-only login hint');

const telegramHashInput = element();
telegramHashInput.value = 'abcdef0123456789abcdef0123456789';
const telegramForm = form('telegram-api', [['api_id', ' 123456789 '], ['api_hash', ' ABCDEF0123456789ABCDEF0123456789 ']], { '[name="api_hash"]': telegramHashInput });
client.state.bootstrap.config = telegramConfig;
confirmed = true;
const postsBeforeTelegram = requests.length;
const confirmationsBeforeTelegram = confirmations;
await submit(telegramForm);
const telegramPost = requests.slice(postsBeforeTelegram).find((request) => request.options.method === 'POST' && request.url.pathname === '/api/settings');
assert(telegramPost, 'telegram settings are posted');
assert.equal(telegramPost.url.search, '', 'settings POST has no query parameters');
assert.equal(telegramHashInput.value, '', 'api_hash input is cleared immediately');
assert.equal(confirmations, confirmationsBeforeTelegram + 1, 'plaintext file write is confirmed');
const telegramPostedBody = JSON.parse(telegramPost.options.body);
assert.deepEqual(telegramPostedBody, { api_id: 123456789, api_hash: 'ABCDEF0123456789ABCDEF0123456789' });
assert.equal(typeof telegramPostedBody.api_id, 'number');
assert(requests.slice(postsBeforeTelegram).some((request) => request.options.method === 'GET' && request.url.pathname === '/api/bootstrap'), 'saving api credentials refreshes bootstrap');
const postsBeforeTelegramInvalid = requests.length;
const badIdForm = form('telegram-api', [['api_id', '0'], ['api_hash', 'abcdef0123456789abcdef0123456789']], { '[name="api_hash"]': element() });
await submit(badIdForm);
assert.equal(requests.length, postsBeforeTelegramInvalid, 'api_id range is blocked client-side');
assert(badIdForm.querySelector('[data-form-error]').textContent.includes('1..2147483647'));
const badHashForm = form('telegram-api', [['api_id', '123'], ['api_hash', 'not-hex']], { '[name="api_hash"]': element() });
await submit(badHashForm);
assert.equal(requests.length, postsBeforeTelegramInvalid, 'api_hash format is blocked client-side');
assert(badHashForm.querySelector('[data-form-error]').textContent.includes('32 ký tự hex'));
const cancelHashInput = element();
const cancelledTelegram = form('telegram-api', [['api_id', '123'], ['api_hash', 'abcdef0123456789abcdef0123456789']], { '[name="api_hash"]': cancelHashInput });
confirmed = false;
await submit(cancelledTelegram);
assert.equal(requests.length, postsBeforeTelegramInvalid, 'cancelled telegram save sends nothing');
assert.equal(cancelHashInput.value, '', 'api_hash is cleared even when confirmation is cancelled');
confirmed = true;
console.log('PASS telegram api settings POST body, validation, confirmation, and cleared password');

// Alert settings: exact typed body, no job submission, secrets cleared, test POST.
const alertTokenInput = element(), alertPasswordInput = element();
alertTokenInput.value = '123:CLIENT_SECRET'; alertPasswordInput.value = 'SMTP_CLIENT_SECRET';
const alertForm = form('alerts', [
  ['chat_ids', '1, -1002'], ['recipients', 'a@example.com, b@example.com'], ['source_ids', '2, 3'],
  ['min_score', '60'], ['cooldown_seconds', '600'], ['hourly_cap', '30'],
  ['smtp_host', 'smtp.example.com'], ['smtp_port', '587'], ['smtp_user', 'alice'], ['smtp_from', 'a@example.com'],
  ['smtp_security', 'starttls'], ['bot_token', alertTokenInput.value], ['smtp_password', alertPasswordInput.value],
], { '[name="bot_token"]': alertTokenInput, '[name="smtp_password"]': alertPasswordInput });
const beforeAlertPosts = requests.length;
await submit(alertForm);
const alertPosts = requests.slice(beforeAlertPosts).filter(r => r.options.method === 'POST');
assert.equal(alertPosts.length, 1);
assert.equal(alertPosts[0].url.pathname, '/api/settings');
const alertBody = JSON.parse(alertPosts[0].options.body).alerts;
assert.equal(alertBody.min_score, 60); assert.equal(alertBody.cooldown_seconds, 600);
assert.equal(alertBody.hourly_cap, 30); assert.equal(alertBody.smtp_port, 587);
assert.deepEqual(alertBody.chat_ids, ['1', '-1002']);
assert.deepEqual(alertBody.recipients, ['a@example.com', 'b@example.com']);
assert.deepEqual(alertBody.source_ids, [2, 3]);
assert.equal(alertBody.include_snippet, false); assert.equal(alertBody.enabled, false);
assert.equal(alertTokenInput.value, ''); assert.equal(alertPasswordInput.value, '');
const alertTestTarget = { dataset: { action: 'alert-test' }, disabled: false, tagName: 'BUTTON' };
alertTestTarget.closest = selector => selector === '[data-action]' ? alertTestTarget : null;
await client.handleAction({ target: alertTestTarget });
const alertTestPost = requests.findLast(r => r.options.method === 'POST' && r.url.pathname === '/api/alerts/test');
assert(alertTestPost); assert.deepEqual(JSON.parse(alertTestPost.options.body), {});
console.log('PASS alert settings typed POST, default content minimization, cleared secrets and test action');

// Collection flow: search sources by keyword, select them, then collect each source.
client.state.bootstrap.config = { ...baseVisionConfig, api_configured: true, api_id: 123456789 };
location.hash = '#collection';
client.state.view = 'collection';
client.state.searchResults = [];
client.state.searchJobId = '';
client.state.collectSources = [];
client.state.params = new URLSearchParams();
const collectionHtml = await client.renderCollection();
const collectionTabIds = ['search', 'selected', 'watch'];
function assertCollectionTabs(html, expected) {
  assert(html.includes('role="tablist" aria-label="Thu thập dữ liệu"'));
  assert.equal((html.match(/role="tab"/g) || []).length, 3);
  assert.equal((html.match(/role="tabpanel"/g) || []).length, 3);
  for (const id of collectionTabIds) {
    const control = html.match(new RegExp(`<button[^>]*id="collection-tab-${id}"[^>]*>`))?.[0];
    const pane = html.match(new RegExp(`<div[^>]*id="collection-panel-${id}"[^>]*>`))?.[0];
    assert(control && pane, `${id} has a tab and panel`);
    assert(control.includes(`aria-controls="collection-panel-${id}"`));
    assert(control.includes(`aria-selected="${id === expected}"`));
    assert(control.includes(`tabindex="${id === expected ? 0 : -1}"`));
    assert(pane.includes(`aria-labelledby="collection-tab-${id}"`));
    assert.equal(/\shidden(?:\s|>)/.test(pane), id !== expected, `only ${expected} content is visible`);
  }
}
assertCollectionTabs(collectionHtml, 'search');
for (const tab of ['selected', 'watch']) {
  client.state.params = new URLSearchParams({ tab });
  assertCollectionTabs(await client.renderCollection(), tab);
}
client.state.params = new URLSearchParams({ tab: '<invalid>' });
assertCollectionTabs(await client.renderCollection(), 'search');
client.state.params = new URLSearchParams();
const requestsBeforeTabs = requests.length;
const rootBeforeTabs = document.querySelector('#view-root');
rootBeforeTabs.dataset.view = 'collection';
rootBeforeTabs.innerHTML = 'existing collection DOM';
const watchDraft = document.querySelector('#watch-channels');
watchDraft.id = 'watch-channels'; watchDraft.value = '@saved-draft';
const selectedBeforeTabs = client.state.collectSources;
const searchBeforeTabs = client.state.searchResults;
const mobileTabs = document.querySelector('.collection-tabs');
mobileTabs.clientWidth = 342; mobileTabs.scrollLeft = 0;
Object.assign(document.querySelector('#collection-tab-search'), { offsetLeft: 0, offsetWidth: 179 });
Object.assign(document.querySelector('#collection-tab-watch'), { offsetLeft: 322, offsetWidth: 135 });
const tabClick = { dataset: { action: 'collection-tab', tab: 'watch' }, tagName: 'BUTTON' };
tabClick.closest = (selector) => selector === '[data-action]' ? tabClick : null;
await client.handleAction({ target: tabClick });
assert.equal(location.hash, '#collection?tab=watch', 'tab URL can be refreshed or shared');
assert.equal(client.collectionTab(), 'watch');
assert.equal(mobileTabs.scrollLeft, 115, 'active tab is revealed within the narrow strip');
assert.equal(document.querySelector('#collection-panel-watch').hidden, false);
assert.equal(document.querySelector('#collection-panel-search').hidden, true);
assert.equal(document.querySelector('#collection-tab-watch').getAttribute('aria-selected'), 'true');
assert.equal(document.querySelector('#collection-tab-watch').getAttribute('tabindex'), '0');
assert.equal(document.querySelector('#collection-tab-search').getAttribute('tabindex'), '-1');
assert.equal(watchDraft.value, '@saved-draft', 'switching tabs preserves typed watch input');
assert.equal(client.state.collectSources, selectedBeforeTabs, 'switching tabs retains selected sources');
assert.equal(client.state.searchResults, searchBeforeTabs, 'switching tabs retains search results');
assert.equal(rootBeforeTabs.innerHTML, 'existing collection DOM', 'tab click does not rebuild forms');
function tabKey(tab, key, expected) {
  let prevented = false;
  const target = { dataset: { tab }, closest() { return this; } };
  client.handleCollectionTabKeydown({ target, key, preventDefault() { prevented = true; } });
  assert(prevented);
  assert.equal(client.collectionTab(), expected);
  assert.equal(document.activeElement, document.querySelector(`#collection-tab-${expected}`));
}
tabKey('watch', 'ArrowRight', 'search');
assert.equal(mobileTabs.scrollLeft, 0, 'first tab scrolls back into view without scrolling the page');
tabKey('search', 'ArrowLeft', 'watch');
tabKey('watch', 'Home', 'search');
tabKey('search', 'End', 'watch');
location.hash = '#collection?tab=selected';
client.handleRouteChange();
assert.equal(client.collectionTab(), 'selected', 'browser back/forward restores the requested tab');
assert.equal(document.querySelector('#collection-panel-selected').hidden, false);
assert.equal(rootBeforeTabs.innerHTML, 'existing collection DOM', 'history navigation keeps drafts in place');
rootBeforeTabs.querySelectorAll = () => [watchDraft];
client.rememberCollectionDrafts();
watchDraft.value = '';
client.restoreCollectionDrafts();
assert.equal(watchDraft.value, '@saved-draft', 'quiet redraw after job updates restores form drafts');
rootBeforeTabs.querySelectorAll = () => [];
client.state.collectionDrafts.clear();
assert.equal(requests.length, requestsBeforeTabs, 'tab navigation sends no network or paid requests');
client.state.params = new URLSearchParams();
location.hash = '#collection';
console.log('PASS collection tabs: visibility, keyboard, URL/history, preserved drafts, and no requests');
assert(collectionHtml.includes('Tìm nguồn theo từ khóa'));
assert(collectionHtml.includes('Nguồn đã chọn'));
assert(collectionHtml.includes('Thu thập &amp; phân loại'));
assert(collectionHtml.includes('<form data-form="collect-search"'));
assert(collectionHtml.includes('id="watch-list"'), 'durable watch list replaces the legacy form');
assert(control(collectionHtml, 'collect-search-keyword').includes('maxlength="200"'));
assert(control(collectionHtml, 'collect-search-keyword').includes('required'));
assert(!collectionHtml.includes('collect-search-limit'), 'source search has no result limit control');
const compactSearchForm = collectionHtml.match(/<form\b[^>]*data-form="collect-search"[^>]*>([\s\S]*?)<\/form>/)?.[1];
assert(compactSearchForm);
assert(!compactSearchForm.includes('name="limit"'), 'result limit is not a hidden field either');
assert(compactSearchForm.includes('<div class="field collect-search-field"><label for="collect-search-keyword">Từ khóa</label><input'), 'keyword label and input share the inline field');
const searchActions = compactSearchForm.match(/<div class="collect-search-actions">([\s\S]*?)<\/div>/)?.[1];
assert.equal((searchActions?.match(/<button\b/g) || []).length, 5, 'all five search actions share one row');
assert(searchActions.includes('type="submit">Tìm nguồn</button>'));
assert(searchActions.includes('data-action="collect-add"'));
assert(searchActions.includes('data-action="collect-find-groups"'));
assert(!searchActions.includes('collect-find-similar') && !searchActions.includes('Tìm kênh tương tự'), 'similar-channel search was removed');
assert(searchActions.includes('data-action="collect-telegago"') && searchActions.includes('Tìm thêm trên Telegago'));
assert(searchActions.includes('data-action="collect-lyzem"') && searchActions.includes('Tìm thêm trên Lyzem'));
assert.equal((searchActions.match(/type="button"/g) || []).length, 4, 'source actions never submit the search form');
assert(!collectionHtml.includes('collect-search-backend'), 'source search has no method selector');
assert(!collectionHtml.includes('name="session"'), 'collection and watch have no session selectors');
assert(control(collectionHtml, 'collect-global-limit').includes('max="1000"'));
assert(collectionHtml.includes('Không có nguồn mới phù hợp'));
assert(collectionHtml.includes('chỉ hiện nguồn mới'));
assert(collectionHtml.includes('Chưa chọn nguồn nào — tìm theo từ khóa rồi thêm.'));
assert(/data-action="collect-selected"[^>]*disabled/.test(collectionHtml), 'empty selection disables the collect icon button');
assert(!collectionHtml.includes('Chưa cấu hình api_id/api_hash'), 'configured API hides the settings note');
const searchForm = form('collect-search', [['keyword', ' tin tức '], ['limit', '25'], ['backend', 'web'], ['session', 'obsolete-session']]);
const requestsBeforeSearch = requests.length;
const confirmationsBeforeSearch = confirmations;
await submit(searchForm);
const searchPost = requests.slice(requestsBeforeSearch).find((request) => request.options.method === 'POST' && request.options.body.includes('"kind":"search"'));
assert(searchPost, 'search form creates a search job');
const searchPayload = JSON.parse(searchPost.options.body);
assert.equal(searchPayload.kind, 'search');
assert.equal(searchPayload.db, 'fixture.db');
assert.deepEqual(searchPayload.params, { keyword: 'tin tức', limit: 20 }, 'source search keeps the default and ignores obsolete limit/backend/session entries');
assert.equal(confirmations, confirmationsBeforeSearch + 1, 'search requires confirmation before network use');
assert.equal(client.state.searchJobId, 'new-job');
client.state.searchJobId = '';
client.state.jobs = [];
client.stopPoll();
const beforeKeywordOnly = requests.length;
await submit(form('collect-search', [['keyword', 'nguồn mới']]));
const keywordOnlyPost = requests.slice(beforeKeywordOnly).find((request) => request.options.method === 'POST' && request.options.body.includes('"kind":"search"'));
assert(keywordOnlyPost, 'keyword-only search submits without a limit field');
assert.deepEqual(JSON.parse(keywordOnlyPost.options.body).params, { keyword: 'nguồn mới', limit: 20 });
client.state.searchJobId = '';
client.state.jobs = [];
client.stopPoll();

// The search-success path replaces the table from the persisted result store.
location.hash = '#collection';
client.state.view = 'collection';
const requestsBeforeResults = requests.length;
await client.loadSourceResults();
const resultsRequest = requests.slice(requestsBeforeResults).find((request) => request.options.method === 'GET' && request.url.pathname === '/api/search-results');
assert(resultsRequest, 'completed search fetches stored results');
assert.equal(resultsRequest.url.searchParams.get('limit'), '100');
assert.equal(resultsRequest.url.searchParams.get('db'), 'fixture.db');
assert.equal(client.state.searchResults.length, 1, 'fetched results replace the result table');
assert.equal(client.state.searchResults[0].username, 'from-search');
client.state.searchResults = [];

client.state.collectSources = [{ username: 'alpha', title: 'Alpha', kind: 'user', limit: 5 }, { username: 'beta', title: 'Beta', kind: 'channel', limit: 9 }];
const globalLimitInput = document.querySelector('#collect-global-limit');
globalLimitInput.value = '777';
const applyLimitTarget = { dataset: { action: 'collect-apply-limit' }, disabled: false, tagName: 'BUTTON' };
applyLimitTarget.closest = (selector) => selector === '[data-action]' ? applyLimitTarget : null;
await client.handleAction({ target: applyLimitTarget });
assert.deepEqual([...client.state.collectSources.map((source) => source.limit)], [777, 777], 'global limit overwrites every source');
const sourcesHtml = await client.renderCollection();
assert(sourcesHtml.includes('class="collect-source-limit"'));
assert(sourcesHtml.includes('data-collect-source="alpha"') && sourcesHtml.includes('data-collect-source="beta"'));
assert(control(sourcesHtml, 'collect-source-limit-0').includes('value="777"'));
assert(control(sourcesHtml, 'collect-source-limit-1').includes('value="777"'));
assert(sourcesHtml.includes('aria-label="Thu thập 2 nguồn đã chọn"') && sourcesHtml.includes('data-action="collect-selected"'));
assert(!sourcesHtml.includes('data-action="collect-selected" disabled'));
assert(sourcesHtml.includes('data-action="collect-remove"') && sourcesHtml.includes('data-username="alpha"'));
assert(control(sourcesHtml, 'collect-range-since').includes('type="date"') && control(sourcesHtml, 'collect-range-since').includes('data-collect-range="since"'), 'collection range offers a from-date');
assert(control(sourcesHtml, 'collect-range-until').includes('data-collect-range="until"'), 'collection range offers a to-date');
assert(control(sourcesHtml, 'collect-range-since-time').includes('type="time"') && control(sourcesHtml, 'collect-range-since-time').includes('data-collect-range="sinceTime"'), 'collection range offers an optional from-time');
assert(control(sourcesHtml, 'collect-range-until-time').includes('data-collect-range="untilTime"'), 'collection range offers an optional to-time');
assert(sourcesHtml.includes('data-action="collect-clear-range"'), 'collection range can be cleared');
assert(sourcesHtml.includes('id="collect-manual-source"'), 'manual source field is available');
assert(sourcesHtml.includes('data-action="collect-add-manual"'), 'manual add button is available');
assert(sourcesHtml.includes('id="collect-linked-groups"') && sourcesHtml.includes('name="linked_groups" checked'), 'linked groups are collected by default');
const sourceRowHtml = client.sourcesRows([{ id: 7, username: 'alpha', title: 'Alpha', kind: 'channel', message_count: 12, flagged: 1 }]);
assert(sourceRowHtml.includes('data-action="delete-source"'), 'sources offer a delete action');
assert(sourceRowHtml.includes('data-id="7"') && sourceRowHtml.includes('data-count="12"'), 'delete action carries the entity id and message count');
assert(sourceRowHtml.includes('Xóa nguồn'));
const messageRowHtml = client.messageRows([{ id: 9, channel: 'alpha', text: 'x', has_photo: 0 }]);
assert(messageRowHtml.includes('data-action="select-message"') && messageRowHtml.includes('data-id="9"'), 'messages offer a selection checkbox');
assert(!messageRowHtml.includes('data-action="delete-message"'), 'row delete moved into the selection actions');
client.state.db = 'fixture.db';
const requestsBeforeDelete = requests.length;
const deleteSourceTarget = { dataset: { action: 'delete-source', id: '7', label: 'alpha', count: '12' }, disabled: false, tagName: 'BUTTON' };
deleteSourceTarget.closest = (selector) => selector === '[data-action]' ? deleteSourceTarget : null;
await client.handleAction({ target: deleteSourceTarget });
const deleteSourceRequest = requests.slice(requestsBeforeDelete).find((request) => request.options.method === 'POST' && request.url.pathname === '/api/delete-source');
assert(deleteSourceRequest, 'deleting a source posts to the delete endpoint');
assert.deepEqual(JSON.parse(deleteSourceRequest.options.body), { db: 'fixture.db', entity_id: 7 });
client.state.messageSelection = new Set([9]);
const requestsBeforeMessageDelete = requests.length;
const previousConfirm = context.window.confirm;
context.window.confirm = () => true;
await client.deleteSelectedMessages({ disabled: false });
context.window.confirm = previousConfirm;
const deleteMessageRequest = requests.slice(requestsBeforeMessageDelete).find((request) => request.options.method === 'POST' && request.url.pathname === '/api/delete-message');
assert(deleteMessageRequest, 'the batch delete posts to the delete endpoint');
assert.deepEqual(JSON.parse(deleteMessageRequest.options.body), { db: 'fixture.db', id: 9 });
assert.equal(client.state.messageSelection.size, 0, 'a finished batch clears the selection');

// Selection: select-all follows the active filters, then batch actions post once per batch.
client.state.params = new URLSearchParams('source=7');
let requestsBeforeSelectAll = requests.length;
await client.selectAllMessages();
const selectAllRequest = requests.slice(requestsBeforeSelectAll).find((request) => request.url.pathname === '/api/messages' && request.url.searchParams.get('ids_only') === '1');
assert(selectAllRequest, 'select-all asks the server for every matching id');
assert.equal(selectAllRequest.url.searchParams.get('source'), '7', 'select-all keeps the active filters');
assert.equal(selectAllRequest.url.searchParams.get('offset'), null, 'select-all ignores pagination');
assert.deepEqual([...client.state.messageSelection], [1, 7, 8]);
const selectionPanelHtml = client.messageSelectionPanel();
assert(selectionPanelHtml.includes('Đã chọn 3 tin nhắn'));
for (const action of ['batch-analyze-image', 'batch-analyze-video', 'batch-classify', 'batch-delete', 'batch-clear']) {
  assert(selectionPanelHtml.includes(`data-action="${action}"`), `selection panel offers ${action}`);
}
client.state.messageSelection = new Set([1, 7, 8]);
requestsBeforeSelectAll = requests.length;
context.window.confirm = () => true;
await client.classifySelectedMessages({ disabled: false });
const classifyJob = requests.slice(requestsBeforeSelectAll).find((request) => request.options.method === 'POST' && request.url.pathname === '/api/jobs');
assert(classifyJob, 'batch classification posts one job');
assert.deepEqual(JSON.parse(classifyJob.options.body).params, { message_ids: [1, 7, 8], limit: 3 });
assert.equal(client.state.messageSelection.size, 0, 'batch classification clears the selection');
client.state.messageSelection = new Set(Array.from({ length: 101 }, (_, index) => index + 1));
requestsBeforeSelectAll = requests.length;
await client.classifySelectedMessages({ disabled: false });
const bigClassify = requests.slice(requestsBeforeSelectAll).find((request) => request.options.method === 'POST' && request.url.pathname === '/api/jobs');
assert(bigClassify, 'more than 100 messages still posts one classification job');
assert.equal(JSON.parse(bigClassify.options.body).params.message_ids.length, 101, 'every selected id is sent');
assert.deepEqual([...client.messageSelectionPanel().matchAll(/disabled/g)], [], 'the selection panel offers unlimited analysis and classification');
client.state.messageSelection = new Set([4, 5]);
client.openMessageAnalysis([4, 5], 'video', null);
assert.deepEqual(client.state.messageAnalysis.ids, [4, 5]);
assert(client.messageAnalysisLegend([4, 5]).includes('2 tin đã chọn'));
client.state.messageSelection.clear();
client.state.params = new URLSearchParams();
context.window.confirm = previousConfirm;
const heuristicHtml = client.heuristicPanel([{
  run_id: 630, score: 35, level: 'Suspicious', category: 'threat', category_vi: 'Đe doạ',
  summary: 'Nhóm chính: Đe doạ | Tín hiệu: Đe doạ', context: 'reporting', requires_review: true,
  rubric_version: 'incitement-v1:2026-11-21', analyzer_version: 'sha256:20b03572b030c85f01e09c92cd62ecd721a56c',
  signals: [{ label: 'Đe doạ', points: 32.0, matched: ['thanh toán'] },
            { label: 'Kêu gọi bạo lực', points: 8.4, matched: ['đánh'] },
            { label: '<script id=pwn>', points: -5.4, matched: ['nguồn tin'] }],
}, { run_id: 600, score: 0, level: 'Normal', category: null }]);
assert(heuristicHtml.includes('35') && heuristicHtml.includes('điểm'), 'heuristic shows the score');
assert(heuristicHtml.includes('Cần xem xét') && heuristicHtml.includes('Đe doạ'), 'heuristic shows level and category');
assert(heuristicHtml.includes('+32,0') && heuristicHtml.includes('khớp: “thanh toán”'), 'heuristic explains points and matched terms');
assert(heuristicHtml.includes('−5,4'), 'negative penalties are shown as deductions');
assert(heuristicHtml.includes('Cách tính:'), 'heuristic explains how the score is computed');
assert(heuristicHtml.includes('1 lần phân tích trước'), 'older analyses stay available as a short history');
assert(!heuristicHtml.includes('<pre'), 'heuristic does not dump raw JSON');
assert(!heuristicHtml.includes('"risk_score"') && !heuristicHtml.includes('analyzer_version":'), 'no JSON keys in the panel');
assert(!heuristicHtml.includes('<script id=pwn>'), 'signal labels are escaped');
assert(heuristicHtml.includes('bộ chấm 20b03572b030</p>'), 'legacy analyzer hashes are shortened to 12 hex characters');
const readableAnalyzerVersion = 'incitement-v5:2026-12-07+sha256:0123456789abcdef';
assert(client.heuristicPanel([{ rubric_version: 'incitement-v5:2026-12-07', analyzer_version: readableAnalyzerVersion }]).includes('Rubric incitement-v5:2026-12-07 · bộ chấm 0123456789ab</p>'), 'combined analyzer versions show the rubric once and a short hash');
for (const analyzerVersion of ['unversioned', 'test-v2']) {
  assert(client.heuristicPanel([{ analyzer_version: analyzerVersion }]).includes(`bộ chấm ${analyzerVersion}</p>`), 'other analyzer versions are shown as is');
}
assert(client.heuristicPanel([{ analyzer_version: readableAnalyzerVersion }]).includes('Rubric incitement-v5:2026-12-07 · bộ chấm 0123456789ab</p>'), 'missing rubric falls back to the rubric in the analyzer version');
assert(client.heuristicPanel([]).includes('chưa có phân tích heuristic'), 'missing analysis has a clear message');
console.log('PASS delete source and message actions post the expected payloads');

console.log('PASS collection panels, search job payload, and global per-source limits');

client.state.collectSources = [{ username: 'alpha', title: 'Alpha', kind: 'user', limit: 999 }, { username: 'beta', title: 'Beta', kind: 'channel', limit: 1000 }];
client.state.view = 'collection';
const requestsBeforeCollect = requests.length;
const collectTarget = { dataset: { action: 'collect-selected' }, disabled: false, tagName: 'BUTTON' };
collectTarget.closest = (selector) => selector === '[data-action]' ? collectTarget : null;
await client.handleAction({ target: collectTarget });
const collectPosts = requests.slice(requestsBeforeCollect).filter((request) => request.options.method === 'POST' && request.options.body.includes('"kind":"collect"'));
assert.equal(collectPosts.length, 2, 'one collect job per selected source');
const collectBodies = collectPosts.map((request) => JSON.parse(request.options.body));
assert.deepEqual(collectBodies.map((body) => body.params.channels), ['alpha', 'beta']);
assert.deepEqual(collectBodies.map((body) => body.params.limit), [999, 1000]);
for (const collectBody of collectBodies) {
  assert.equal(collectBody.db, 'fixture.db');
  assert(!Object.hasOwn(collectBody.params, 'backend'), 'selected collection uses the server default backend');
  assert(!Object.hasOwn(collectBody.params, 'session'), 'selected collection uses the server-selected session');
  assert.equal(collectBody.params.jev, true);
  assert.equal(collectBody.params.jev_limit, Math.min(1000, collectBody.params.limit));
  assert.equal(collectBody.params.linked_groups, true, 'discussion groups are collected by default');
  assert(!Object.hasOwn(collectBody.params, 'demo'));
}
assert.equal(client.state.collectSources.length, 0, 'selection clears after all jobs are accepted');
assert.equal(location.hash, '#jobs', 'successful submission navigates to jobs');
console.log('PASS two selected sources submit two collect jobs with capped Jev budgets');

client.state.collectSources = [{ username: 'alpha', title: 'Alpha', kind: 'user', limit: 30 }];
client.state.collectRange = { since: '2026-12-01', until: '2026-12-02' };
client.state.view = 'collection';
const rangedBefore = requests.length;
await client.handleAction({ target: collectTarget });
const rangedPosts = requests.slice(rangedBefore).filter((request) => request.options.method === 'POST' && JSON.parse(request.options.body).kind === 'collect');
assert.equal(rangedPosts.length, 1, 'a ranged collection still submits one job');
const rangedParams = JSON.parse(rangedPosts[0].options.body).params;
assert.equal(rangedParams.since, new Date(2026, 11, 1).toISOString(), 'start date becomes the local midnight instant');
assert.equal(rangedParams.until, new Date(2026, 11, 3).toISOString(), 'end date covers the whole chosen day');
assert.equal(client.state.collectRange.since, '2026-12-01', 'the chosen range stays in the tab');
assert.deepEqual(JSON.parse(JSON.stringify(client.collectRangeParams({ since: '', until: '' }).params)), {}, 'an empty range sends no bounds');
assert.match(client.collectRangeParams({ since: '2026-12-05', until: '2026-12-02' }).error, /trước mốc kết thúc/);
assert.match(client.collectRangeParams({ since: '2026-02-31', until: '' }).error, /không hợp lệ/);
assert.deepEqual(
  JSON.parse(JSON.stringify(client.collectRangeParams({ since: '2026-12-01', sinceTime: '09:00', until: '2026-12-02', untilTime: '17:30' }).params)),
  { since: new Date(2026, 11, 1, 9, 0).toISOString(), until: new Date(2026, 11, 2, 17, 31).toISOString() },
  'times narrow the range and the end time includes its whole minute',
);
assert.match(client.collectRangeParams({ sinceTime: '09:00', until: '' }).error, /Chọn ngày bắt đầu/);
assert.match(client.collectRangeParams({ since: '2026-12-01', until: '2026-12-02', untilTime: '25:00' }).error, /HH:MM/);
client.state.collectSources = [{ username: 'alpha', title: 'Alpha', kind: 'user', limit: 30 }];
client.state.collectRange = { since: '2026-12-05', until: '2026-12-02' };
const invalidRangeBefore = requests.length;
await client.handleAction({ target: collectTarget });
assert.equal(requests.slice(invalidRangeBefore).filter((request) => request.options.method === 'POST').length, 0, 'an inverted range is rejected before sending');
assert.equal(client.state.collectSources.length, 1, 'a rejected range keeps the selection');
client.state.collectSources = [];
client.state.collectRange = { since: '', until: '' };
assert.equal(client.collectRangeLabel(), '');
assert.equal(client.collectRangeLabel({ since: '2026-12-01', until: '2026-12-02' }), 'từ 01/12/2026 đến hết 02/12/2026');
assert.equal(client.collectRangeLabel({ since: '2026-12-01', sinceTime: '09:00', until: '2026-12-02', untilTime: '17:30' }), 'từ 01/12/2026 09:00 đến 02/12/2026 17:30');
console.log('PASS collection time range validates, sends local-day instants and keeps the selection on error');

client.state.collectSources = [];
client.state.searchResults = [
  { run_id: 1, username: 'evil', title: hostile, kind: 'channel', telegram_id: 111, keywords: [hostile, 'kích động'] },
  { run_id: 1, username: '', title: 'ID only', kind: 'chat', telegram_id: 222, keywords: [] },
  { run_id: 1, username: 'unknown-kind', title: 'Other', kind: 'mystery', telegram_id: 333, keywords: ['a'] },
  { run_id: 1, username: 'EVIL', title: 'Bản trùng', kind: 'channel', telegram_id: 444, keywords: [] },
];
client.state.searchJobId = '';
const hostileResults = await client.renderCollection();
assert(hostileResults.includes('&lt;script id=pwn&gt;'), 'hostile title and keywords are escaped');
assert(!hostileResults.includes('<script id=pwn>'));
assert(!hostileResults.includes('<img src=x'), 'hostile image markup never becomes markup');
assert(hostileResults.includes('Chọn tất cả'));
assert(hostileResults.includes('name="source-pick"'));
assert(hostileResults.includes('@evil'));
assert(hostileResults.includes('#222'), 'missing username falls back to the telegram id');
assert(hostileResults.includes('Kênh') && hostileResults.includes('Nhóm') && hostileResults.includes('Không rõ'));
assert(hostileResults.includes('kích động'), 'keywords are joined for display');
assert(hostileResults.includes('data-action="collect-add"'));
const dedupeAdded = client.addCollectSources([{ username: '@Same', title: 'first' }, { username: 'same', title: 'second' }, { username: 'other', title: 'third' }], 42);
assert.equal(dedupeAdded, 2, 'username dedupe keeps the first occurrence');
assert.deepEqual([...client.state.collectSources.map((source) => source.username)], ['Same', 'other']);
assert.equal(client.state.collectSources[0].title, 'first');
assert.deepEqual([...client.state.collectSources.map((source) => source.limit)], [42, 42]);
client.state.collectSources = [];
const manualInput = document.querySelector('#collect-manual-source');
const manualGlobalLimit = document.querySelector('#collect-global-limit');
manualGlobalLimit.value = '15';
const addManualTarget = { dataset: { action: 'collect-add-manual' }, disabled: false, tagName: 'BUTTON' };
addManualTarget.closest = (selector) => selector === '[data-action]' ? addManualTarget : null;
manualInput.value = '@newgroup, -1001234567890';
const requestsBeforeManual = requests.length;
await client.handleAction({ target: addManualTarget });
assert.equal(client.state.collectSources.length, 2, 'manual add accepts username and numeric id');
assert.deepEqual([...client.state.collectSources.map((source) => source.username)], ['newgroup', '-1001234567890']);
assert.deepEqual([...client.state.collectSources.map((source) => source.limit)], [15, 15]);
assert.equal(manualInput.value, '', 'manual input is cleared after adding');
assert.equal(requests.slice(requestsBeforeManual).filter((request) => request.options?.method === 'POST').length, 0, 'manual add does not start a job');
client.state.collectSources = [];
const pickedNodes = [{ dataset: { index: '0' }, checked: true }, { dataset: { index: '3' }, checked: true }];
const originalQuerySelectorAll = document.querySelectorAll;
document.querySelectorAll = (selector) => selector.startsWith('#view-root input[name="source-pick"]') ? pickedNodes : [];
location.hash = '#collection';
client.state.view = 'collection';
client.state.params = new URLSearchParams();
const addTarget = { dataset: { action: 'collect-add' }, disabled: false, tagName: 'BUTTON' };
addTarget.closest = (selector) => selector === '[data-action]' ? addTarget : null;
const requestsBeforeSelection = requests.length;
await client.handleAction({ target: addTarget });
assert.equal(requests.slice(requestsBeforeSelection).filter((request) => request.options?.method === 'POST').length, 0, 'selecting candidates stays a draft; only collection submits a persisted-source job');
document.querySelectorAll = originalQuerySelectorAll;
assert.equal(client.state.collectSources.length, 1, 'collect-add dedupes checked usernames');
assert.equal(client.state.collectSources[0].username, 'evil');
assert.equal(location.hash, '#collection?tab=selected', 'adding search results opens the selected-source subpage');
assert.equal(client.collectionTab(), 'selected');
assert(pickedNodes.every((node) => node.checked === false), 'checked result rows are cleared after adding');
client.state.collectSources = [];
client.state.searchResults = [];
location.hash = '#overview';
console.log('PASS hostile search result escaping and username dedupe');

client.state.searchResults = [
  { run_id: 1, username: 'chanA', title: 'A', kind: 'channel', telegram_id: 111, keywords: [] },
  { run_id: 1, username: 'userB', title: 'B', kind: 'user', telegram_id: 222, keywords: [] },
  { run_id: 1, username: '', title: 'NoName', kind: 'channel', telegram_id: 333, keywords: [] },
];
const findPicks = [{ dataset: { index: '0' }, checked: true }, { dataset: { index: '1' }, checked: true }, { dataset: { index: '2' }, checked: true }];
const oldFindQSA = document.querySelectorAll;
document.querySelectorAll = (selector) => selector.startsWith('#view-root input[name="source-pick"]') ? findPicks : [];
const requestsBeforeFind = requests.length;
const findTarget = { dataset: { action: 'collect-find-groups' }, disabled: false, tagName: 'BUTTON' };
findTarget.closest = (selector) => selector === '[data-action]' ? findTarget : null;
await client.handleAction({ target: findTarget });
document.querySelectorAll = oldFindQSA;
const findPosts = requests.slice(requestsBeforeFind).filter((request) => request.options?.method === 'POST' && request.options.body.includes('"kind":"linked_groups"'));
assert.equal(findPosts.length, 1, 'one discovery job is posted');
const findBody = JSON.parse(findPosts[0].options.body);
assert.equal(findBody.params.channels, 'chanA,-1000000000333', 'only channel rows are used, with marked ids as fallback');
assert.deepEqual(findBody.params, { channels: 'chanA,-1000000000333' }, 'linked-group discovery omits backend/session');
assert.equal(client.state.linkedJobId, 'new-job', 'the client tracks the discovery job');
client.state.linkedJobId = '';
client.state.searchResults = [];
console.log('PASS find discussion groups for selected channels');

// Telegago only opens Google's index of t.me pages in a new tab; nothing is imported or posted.
{
  assert.equal(client.telegagoUrl('  rao bán & "đồ cũ" #x '),
    'https://cse.google.com/cse?cx=006368593537057042503%3Aefxu7xprihg#gsc.tab=0&gsc.sort=date&gsc.q=rao%20b%C3%A1n%20%26%20%22%C4%91%E1%BB%93%20c%C5%A9%22%20%23x');
  const target = { dataset: { action: 'collect-telegago' }, disabled: false, tagName: 'BUTTON' };
  target.closest = selector => selector === '[data-action]' ? target : null;
  const previousOpen = context.window.open, previousQS = document.querySelector;
  const opened = [], before = requests.length;
  context.window.open = (...args) => { opened.push(args); return null; };
  let keyword = { value: '   ' };
  document.querySelector = selector => selector === '#collect-search-keyword' ? keyword : previousQS(selector);
  await client.handleAction({ target });
  assert.equal(opened.length, 0, 'empty keyword never opens Telegago');
  keyword = { value: ' tin tuc ' };
  await client.handleAction({ target });
  assert.deepEqual(opened, [[client.telegagoUrl('tin tuc'), '_blank', 'noopener,noreferrer']]);
  assert.equal(requests.length, before, 'Telegago never calls the dashboard API');
  context.window.open = previousOpen; document.querySelector = previousQS;
}
console.log('PASS Telegago button opens a prefilled search in a new tab only');

// Lyzem behaves like Telegago: a prefilled search in a new tab, no import, no API call.
{
  assert.equal(client.lyzemUrl('  rao bán & "đồ cũ" #x '),
    'https://lyzem.com/search?q=rao%20b%C3%A1n%20%26%20%22%C4%91%E1%BB%93%20c%C5%A9%22%20%23x');
  const target = { dataset: { action: 'collect-lyzem' }, disabled: false, tagName: 'BUTTON' };
  target.closest = selector => selector === '[data-action]' ? target : null;
  const previousOpen = context.window.open, previousQS = document.querySelector;
  const opened = [], before = requests.length;
  context.window.open = (...args) => { opened.push(args); return null; };
  let keyword = { value: '' };
  document.querySelector = selector => selector === '#collect-search-keyword' ? keyword : previousQS(selector);
  await client.handleAction({ target });
  assert.equal(opened.length, 0, 'empty keyword never opens Lyzem');
  keyword = { value: ' tin tuc ' };
  await client.handleAction({ target });
  assert.deepEqual(opened, [['https://lyzem.com/search?q=tin%20tuc', '_blank', 'noopener,noreferrer']]);
  assert.equal(requests.length, before, 'Lyzem never calls the dashboard API');
  context.window.open = previousOpen; document.querySelector = previousQS;
}
console.log('PASS Lyzem button opens a prefilled search in a new tab only');

// Similar-channel search was removed from the dashboard: no button, no job, but
// old similar_channels jobs and earlier "tương tự" result rows still display.
{
  const target = { dataset: { action: 'collect-find-similar' }, disabled: false, tagName: 'BUTTON' };
  target.closest = selector => selector === '[data-action]' ? target : null;
  client.state.collectSources = [{ username: 'fallback', kind: 'channel' }];
  const before = requests.length;
  await client.handleAction({ target });
  assert.equal(requests.length, before, 'a stale similar-channel action posts nothing');
  assert(!requests.some(r => r.options?.body?.includes?.('"kind":"similar_channels"')), 'no similar_channels job is ever created');
  client.state.collectSources = [];
  assert.equal(client.jobResultTarget({ kind: 'similar_channels' }).view, 'collection', 'old jobs keep their result link');
  assert.equal(client.jobResultTarget({ kind: 'linked_groups' }).view, 'collection');
  client.state.searchResults = [{ username: 'suggested', kind: 'channel', subscribers: 12345, keywords: ['tương tự picked'] }];
  assert(client.collectSearchPanel({ api_configured: true }).includes('12.345 người theo dõi'), 'earlier suggestions still render');
  assert(!client.collectSearchPanel({ api_configured: true }).includes('Đang hỏi Telegram các kênh tương tự'));
  client.state.searchResults = [];
}
console.log('PASS similar-channel search removed; old jobs and rows still display');



client.state.jobs = [{ id: 'active', status: 'running' }];
client.schedulePoll();
assert.equal(timers.get(client.state.pollTimer).delay, 2000);
document.hidden = true;
client.schedulePoll();
assert.equal(client.state.pollTimer, null, 'hidden document has no polling timer');
document.hidden = false;
client.state.jobs = [];
client.schedulePoll();
assert.equal(client.state.pollTimer, null, 'no active jobs means no polling timer');
client.stopPoll();
assert.equal(JSON.stringify(client.jobResultTarget({ kind: 'collect', params: { channels: '@alpha, beta' } })),
  JSON.stringify({ view: 'messages', params: { username: 'alpha', highlight: 'source' }, label: 'Xem tin đã thu thập' }));
assert.equal(client.jobResultTarget({ kind: 'watch', params: { channels: '' } }).params.username, undefined);
assert.equal(client.jobResultTarget({ kind: 'classify', params: {} }).view, 'messages');
assert.equal(JSON.stringify(client.jobResultTarget({ kind: 'classify', params: { message_ids: [31, 32] } }).params),
  JSON.stringify({ ids: '31,32' }), 'single-message classification targets those message ids');
assert.equal(client.jobResultTarget({ kind: 'classify', params: { username: '@kenh', query: 'tin' } }).params.username, '@kenh');
const highlightedRow = client.messageRows([{ id: 31, channel: 'kenh', text: 'Tin A', score: 0, level: 'Normal' }]);
client.state.highlightIds = new Set([31]);
assert(client.messageRows([{ id: 31, channel: 'kenh', text: 'Tin A', score: 0, level: 'Normal' }]).includes('class="row-highlight"'),
  'targeted message row is highlighted');
client.state.highlightIds = new Set();
assert.equal(client.jobResultTarget({ kind: 'search', params: {} }).view, 'collection');
assert.equal(JSON.stringify(client.jobResultTarget({ kind: 'lookup', params: { username: '@durov' } }).params), JSON.stringify({ query: 'durov', highlight: 'durov' }));
assert.equal(client.jobResultTarget({ kind: 'search', params: { keyword: 'binh' } }).params.highlight, 'binh');
assert.equal(client.jobResultTarget({ kind: 'collect', params: { channels: '@alpha' } }).params.highlight, 'source');
assert.equal(client.jobResultTarget({ kind: 'download', params: {} }).view, 'video');
assert.equal(JSON.stringify(client.jobResultTarget({ kind: 'image_classify', params: { image_id: 5 } }).params), JSON.stringify({ analysis: 5, tab: 'results' }));
assert.equal(JSON.stringify(client.jobResultTarget({ kind: 'video_analyze', params: { analysis_id: 7 } }).params), JSON.stringify({ analysis: 7, tab: 'results' }));
assert.equal(client.jobResultTarget({ kind: 'db_backup', params: {} }).view, 'settings');
assert.equal(client.jobResultTarget({ kind: 'unknown', params: {} }), null);
const jobsHtml = await client.renderJobs();
assert(jobsHtml.includes('data-action="job-result"'), 'job cards offer result navigation');
client.state.expandedJobs.set('saved', { logs: [] });
assert(client.jobsMarkup().includes('Xem tin đã thu thập'), 'collect detail names the messages view');
client.state.expandedJobs.clear();
const resultTarget = { dataset: { action: 'job-result', id: 'saved' }, disabled: false, tagName: 'BUTTON' };
resultTarget.closest = (selector) => selector === '[data-action]' ? resultTarget : null;
location.hash = '#jobs';
await client.handleAction({ target: resultTarget });
assert(location.hash.startsWith('#messages'), 'result link navigates to the messages view');
location.hash = '#overview';
console.log('PASS job cards link to the result view of each task');
console.log('PASS opening job details scrolls the detail panel into view');
client.state.jobs = [{ id: 'job-scroll1', kind: 'collect', status: 'succeeded', created_at: '2026-11-20T14:05:00Z', params: { channels: '@x' } }];
client.state.expandedJobs.clear();
client.state.view = 'jobs';
let scrollArgs = null;
const detailNode = document.querySelector('[id="job-log-job-scroll1"]');
detailNode.scrollIntoView = (options) => { scrollArgs = options; };
const logTarget = { dataset: { action: 'job-log', id: 'job-scroll1' }, disabled: false, tagName: 'BUTTON' };
logTarget.closest = (selector) => selector === '[data-action]' ? logTarget : null;
await client.handleAction({ target: logTarget });
assert.equal(scrollArgs?.block, 'start', 'detail panel is scrolled into view when opened');
assert.equal(scrollArgs?.behavior, 'smooth', 'scroll animates unless reduced motion is requested');
assert(client.state.expandedJobs.has('job-scroll1'), 'detail stays open after scrolling');
scrollArgs = null;
await client.handleAction({ target: logTarget });
assert.equal(scrollArgs, null, 'closing the detail does not scroll');
client.state.expandedJobs.clear();
client.state.jobs = [];
client.state.view = 'overview';
const photoRow = client.messageRows([{ id: 77, channel: 'x', text: '', has_photo: 1, url: 'https://t.me/x/77' }]);
assert(photoRow.includes('data-part-type="image"') && photoRow.includes('Chưa đọc chữ trong ảnh.'), 'photo messages have an OCR-only pending part');
assert(!photoRow.includes('data-media-id') && !photoRow.includes('<img'), 'message browsing does not load previews');
const videoRow = client.messageRows([{ id: 78, channel: 'x', text: 'mô tả ngắn', has_video: 1, url: 'https://t.me/x/78' }]);
assert.equal((videoRow.match(/<tr /g) || []).length, 2, 'caption plus video become separate rows');
assert(videoRow.includes('Chưa có nội dung từ mô hình thị giác.') && videoRow.includes('mô tả ngắn'));
assert.equal((videoRow.match(/mô tả ngắn/g) || []).length, 1, 'caption appears only in text part');
assert(client.messageRows([{ id: 79, channel: 'x', text: 'chữ thôi' }]).includes('chữ thôi'));
assert(!source.includes('hydrateMessageMedia'), 'no preview network requests are triggered by opening messages');
console.log('PASS message rows split captions from image/video extraction');

console.log('PASS job cards list tasks with result navigation and a raw detail log');
// Job cards: phase drives colour, the bar is decorative, notes stay readable.
assert.equal(['running', 'cancelling', 'queued', 'pending', 'succeeded', 'failed', 'cancelled'].map(status => client.jobPhase({ status })).join(), 'run,run,queued,queued,done,failed,stopped');
assert.equal(client.jobDuration({ started_at: '2026-01-01T00:00:00Z', ended_at: '2026-01-01T00:01:05Z' }), '1 phút 5 giây');
assert.equal(client.jobDuration({ started_at: '2026-01-01T00:00:00Z', ended_at: '2026-01-01T02:03:00Z' }), '2 giờ 3 phút');
assert.equal(client.jobDuration({ started_at: null, ended_at: '2026-01-01T00:00:00Z' }), '', 'unknown start has no duration');
client.state.jobs = [{ id: 'run-1', kind: 'content_search', status: 'running', created_at: '2026-01-01T00:00:00Z', started_at: new Date(Date.now() - 5000).toISOString(), params: { message_id: 7, scopes: ['joined'] } },
  { id: 'cls-1', kind: 'classify', status: 'queued', created_at: '2026-01-01T00:00:00Z', params: { message_ids: [3, 4, 5] } }];
const runningCards = client.jobsMarkup();
assert(runningCards.includes('class="job-item is-run"') && runningCards.includes('class="job-item is-queued"'));
assert(/Tìm nơi khác có cùng tin #7</.test(runningCards), 'message subject is not doubled with the job name');
assert(/<i style="animation-delay:-\d+ms,-\d+ms"><\/i>/.test(runningCards), 'stripes and slide keep their phase across polls');
assert(runningCards.includes('Đang chạy 5 giây') || runningCards.includes('Đang chạy 4 giây') || runningCards.includes('Đang chạy 6 giây'), 'running note shows elapsed time');
assert(runningCards.includes('tin: 3 tin') && !runningCards.includes('message_ids'), 'message id lists are counted, not dumped');
assert(runningCards.includes('data-action="cancel-job"'), 'active jobs can be stopped from their card');
client.state.jobs = [];
console.log('PASS job cards show phase, elapsed time and continuous stripes');

client.state.jobs = [{ id: 'job-abc12345', kind: 'collect', status: 'failed', created_at: '2026-11-20T14:05:00Z',
  started_at: '2026-11-20T14:05:01Z', ended_at: '2026-11-20T14:05:19Z', exit_code: 1,
  params: { channels: '@alpha, @beta', limit: 5, jev: true, jev_limit: 5 } }];
client.state.expandedJobs.clear();
const jobsTable = client.jobsMarkup();
assert(jobsTable.includes('class="job-item is-failed"'), 'each job is a card coloured by its phase');
assert(jobsTable.includes('#job-abc1</span> · Thu thập tin nhắn @alpha'), 'card title names the job and its first source');
assert(jobsTable.includes('<div class="job-item-bar" aria-hidden="true">'), 'progress bar is decorative; the state text carries meaning');
assert(jobsTable.includes('mã thoát 1'), 'failed jobs show the exit code in the note');
assert(jobsTable.includes('@alpha, @beta'), 'channels are summarised in the note');
assert(jobsTable.includes('tối đa: 5'), 'limit is summarised in the note');
assert(jobsTable.includes('data-action="job-result"'), 'card offers result navigation');
assert(jobsTable.includes('Xem chi tiết'), 'row offers a detail button');
assert(!jobsTable.includes('<pre class="job-log"'), 'log stays closed until details are requested');
client.state.expandedJobs.set('job-abc12345', { logs: ['[i] Dòng 1', '[!] lỗi <script id=pwn>'] });
const jobsDetail = client.jobsMarkup();
assert(jobsDetail.includes('<pre class="job-log"'), 'details keep the original raw log block');
assert(jobsDetail.includes('Tham số') && jobsDetail.includes('Nhật ký tiến trình'));
assert(jobsDetail.includes('&lt;script id=pwn&gt;') && !jobsDetail.includes('<script id=pwn>'), 'detail log is escaped');
assert(jobsDetail.includes('Ẩn chi tiết'));
client.state.expandedJobs.clear();
client.state.jobs = [];
console.log('PASS sources page offers per-source collection');
const sourceRows = client.sourcesRows([
  { id: 1, title: 'Kênh A', username: 'kenh_a', kind: 'channel', message_count: 5, flagged: 2 },
  { id: 2, title: 'Nhóm B', kind: 'group', telegram_id: 42 },
  { id: 3, title: 'Không ID' },
]);
assert(sourceRows.includes('data-action="source-collect"'), 'row has a collect button');
assert(sourceRows.includes('Thu thập thêm'));
assert(sourceRows.includes('data-handle="@kenh_a"'));
assert(sourceRows.includes('data-handle="-1000000000042"'), 'channel without username uses a marked id');
assert(JSON.stringify(client.sourceCollectParams('@kenh_a')) === JSON.stringify({ channels: '@kenh_a', limit: 20, jev: true, jev_limit: 20 }));
assert(JSON.stringify(client.sourceCollectParams('@kenh_a', 150)) === JSON.stringify({ channels: '@kenh_a', limit: 150, jev: true, jev_limit: 150 }), 'custom limit is honoured');
assert(client.sourceCollectLimit('7') === 7 && client.sourceCollectLimit('1000') === 1000);
assert(client.sourceCollectLimit('0') === 0 && client.sourceCollectLimit('1001') === 0 && client.sourceCollectLimit('abc') === 0, 'invalid limits are rejected');
assert(client.sourceCollectHandle({ kind: 'user', telegram_id: 7 }) === '7');
assert(client.sourceCollectHandle({}) === '');
assert(!/data-handle=""/.test(sourceRows), 'no empty handle button');
const sourceCollectTarget = { dataset: { action: 'source-collect', handle: '@kenh_a', label: 'Kênh A' }, disabled: false, tagName: 'BUTTON' };
sourceCollectTarget.closest = (selector) => selector === '[data-action]' ? sourceCollectTarget : null;
context.window.prompt = () => { throw new Error('per-source collection must not use a prompt'); };
const beforeSourceCollect = requests.length;
const confirmationsBeforeDialog = confirmations;
await client.handleAction({ target: sourceCollectTarget });
assert.equal(requests.length, beforeSourceCollect, 'opening the collection dialog sends nothing');
assert.equal(confirmations, confirmationsBeforeDialog, 'opening the collection dialog asks for no confirmation');
assert(nodes.get('#collect-source').open, 'the collection dialog opens');
const collectSourceHtml = nodes.get('#collect-source-content').innerHTML;
assert(collectSourceHtml.includes('data-form="collect-source"'), 'the collection dialog renders its own form');
assert(collectSourceHtml.includes('name="limit"') && collectSourceHtml.includes('value="20"'), 'the dialog defaults to 20 messages');
assert(collectSourceHtml.includes('name="linked_groups"') && /name="linked_groups"[^>]*checked/.test(collectSourceHtml), 'linked groups stay on by default');
assert(collectSourceHtml.includes('data-collect-range="since"') && collectSourceHtml.includes('data-collect-range="until"'),
  'the dialog offers the time range');
assert(collectSourceHtml.includes('>Bắt đầu thu thập<') && collectSourceHtml.includes('>Hủy<'), 'the dialog has start and cancel actions');
delete context.window.prompt;
client.state.sourceCollectRange = { since: '2026-12-01', until: '2026-12-02', sinceTime: '09:00', untilTime: '17:30' };
const beforeSourceSubmit = requests.length;
await submit(form('collect-source', [['limit', '150'], ['linked_groups', true]]));
const sourceCollectPost = requests.slice(beforeSourceSubmit).find((request) => request.options.method === 'POST' && JSON.parse(request.options.body).kind === 'collect');
assert(sourceCollectPost, 'per-source collection sends a job from the dialog');
assert.deepEqual(JSON.parse(sourceCollectPost.options.body).params, {
  channels: '@kenh_a', limit: 150, jev: true, jev_limit: 150, linked_groups: true,
  since: new Date(2026, 11, 1, 9, 0).toISOString(), until: new Date(2026, 11, 2, 17, 31).toISOString(),
}, 'per-source collection sends the configured range and omits backend/session');
assert.equal(client.state.collectRange.since, '' , 'the per-source dialog leaves the collection tab start date alone');
assert.equal(client.state.collectRange.until, '', 'the per-source dialog leaves the collection tab end date alone');
await client.handleAction({ target: sourceCollectTarget });
client.state.sourceCollectRange = { since: '', until: '', sinceTime: '', untilTime: '' };
const beforeBadLimit = requests.length;
await submit(form('collect-source', [['limit', '0'], ['linked_groups', true]]));
assert.equal(requests.length, beforeBadLimit, 'an invalid limit is rejected before sending');
client.state.sourceCollectRange = { since: '2026-12-05', until: '2026-12-01', sinceTime: '', untilTime: '' };
const beforeBadRange = requests.length;
await submit(form('collect-source', [['limit', '20'], ['linked_groups', false]]));
assert.equal(requests.length, beforeBadRange, 'a reversed range is rejected before sending');
client.state.sourceCollectRange = { since: '', until: '', sinceTime: '', untilTime: '' };
const beforeUnlinked = requests.length;
await submit(form('collect-source', [['limit', '20'], ['linked_groups', false]]));
const unlinkedPost = requests.slice(beforeUnlinked).find((request) => request.options.method === 'POST' && JSON.parse(request.options.body).kind === 'collect');
assert(unlinkedPost && JSON.parse(unlinkedPost.options.body).params.linked_groups === false,
  'unchecking linked groups is sent for this source only');
const dialogAction = (action) => {
  const target = { dataset: { action }, disabled: false, tagName: 'BUTTON' };
  target.closest = (selector) => selector === '[data-action]' ? target : null;
  return target;
};
await client.handleAction({ target: dialogAction('source-collect-clear-range') });
assert.equal(JSON.stringify(client.state.sourceCollectRange), JSON.stringify({ since: '', until: '', sinceTime: '', untilTime: '' }),
  'the clear action resets the dialog range');
await client.handleAction({ target: dialogAction('collect-source-close') });
assert(!nodes.get('#collect-source').open, 'the cancel action closes the dialog');

console.log('PASS message classification stays available without a standalone classify page');
assert(client.needsClassification({ classification_status: 'error' }));
assert(client.needsClassification({ classification_status: 'success', classification_stale: true }));
assert(!client.needsClassification({ classification_status: 'success' }));
const unlabelledRow = client.messageRows([{ id: 9, channel: 'kenh', text: 'Tin A', score: 0, level: 'Normal' }]);
assert(client.needsClassification({ id: 9, text: 'Tin A' }), 'unlabelled text still needs classification');
assert(!unlabelledRow.includes('data-action="classify-message"'), 'classification moved into the selection actions');
assert(JSON.stringify(client.classifyMessageParams(11)) === JSON.stringify({ message_ids: [11], limit: 1 }));

// Media workspaces reuse the accessible collection tab contract without rebuilding forms.
const mediaTabs = ['library', 'analyze', 'results'];
function assertMediaTabs(html, kind, expected) {
  assert.equal((html.match(/class="collection-tabs"/g) || []).length, 1);
  assert.equal((html.match(/role="tab"/g) || []).length, 3);
  assert.equal((html.match(/role="tabpanel"/g) || []).length, 3);
  for (const id of mediaTabs) {
    const tab = html.match(new RegExp(`<button[^>]*id="${kind}-tab-${id}"[^>]*>`))?.[0];
    const pane = html.match(new RegExp(`<div[^>]*id="${kind}-panel-${id}"[^>]*>`))?.[0];
    assert(tab && pane, `${kind}/${id} exposes paired tab and panel`);
    assert(tab.includes('class="collection-tab"') && pane.includes('class="collection-tab-panel"'));
    assert(tab.includes(`aria-controls="${kind}-panel-${id}"`));
    assert(tab.includes(`aria-selected="${id === expected}"`));
    assert(tab.includes(`tabindex="${id === expected ? 0 : -1}"`));
    assert(pane.includes(`aria-labelledby="${kind}-tab-${id}"`));
    assert.equal(/\shidden(?:\s|>)/.test(pane), id !== expected, `${kind} shows only ${expected}`);
  }
}
function mediaPane(html, kind, tab) {
  const start = html.indexOf(`<div class="collection-tab-panel" id="${kind}-panel-${tab}"`);
  const end = html.indexOf('<div class="collection-tab-panel"', start + 1);
  assert(start >= 0);
  return html.slice(start, end < 0 ? html.length : end);
}
for (const [kind, render, labels] of [
  ['image', client.renderImage, ['Thư viện ảnh', 'Phân tích ảnh', 'Kết quả đã lưu']],
  ['video', client.renderVideo, ['Thư viện và tải media', 'Phân tích video', 'Kết quả đã lưu']],
]) {
  client.state.view = kind;
  for (const [params, expected] of [
    [{}, 'library'], [{ tab: 'analyze' }, 'analyze'], [{ tab: 'results' }, 'results'],
    [{ analysis: '1' }, 'results'], [{ analysis: '1', tab: 'library' }, 'library'],
    [{ tab: 'invalid' }, 'library'],
  ]) {
    client.state.params = new URLSearchParams(params);
    const html = await render();
    assertMediaTabs(html, kind, expected);
    for (const label of labels) assert(html.includes(`>${label}</button>`));
    const library = mediaPane(html, kind, 'library');
    const analyze = mediaPane(html, kind, 'analyze');
    const results = mediaPane(html, kind, 'results');
    assert(library.includes(`id="${kind}-file-grid"`));
    assert(!library.includes(`data-form="${kind}_analyze"`) && !library.includes(`data-form="${kind}_classify"`));
    assert(!library.includes('id="analysis-1"'), 'saved analysis is not in the library pane');
    assert(analyze.includes(`data-form="${kind}_analyze"`));
    assert(!analyze.includes(`data-form="${kind}_classify"`) && !analyze.includes('id="analysis-1"'));
    assert(results.includes('id="analysis-1"') && results.includes(`data-form="${kind}_classify"`));
    assert(results.includes('media-disclosure') && !results.includes('Bằng chứng và khoảng trống'), 'saved results show readable text, not raw evidence JSON');
    assert(!results.includes(`data-form="${kind}_analyze"`) && !results.includes(`id="${kind}-file-grid"`));
    if (kind === 'video') {
      assert(library.includes('data-form="download"') && library.includes('<video'));
      assert(!analyze.includes('data-form="download"') && !results.includes('data-form="download"'));
    } else assert(library.includes('class="image-preview"'));
  }
  const root = document.querySelector('#view-root');
  root.dataset.view = kind;
  root.dataset.db = client.state.db;
  root.dataset.analysis = '1';
  root.innerHTML = `existing ${kind} DOM`;
  client.state.params = new URLSearchParams({ analysis: '1', tab: 'library' });
  location.hash = `#${kind}?analysis=1&tab=library`;
  const before = requests.length;
  const beforeRevision = client.state.revision;
  const beforeConfirms = confirmations;
  const selected = client.state[kind === 'image' ? 'selectedImage' : 'selectedVideo'];
  const draftInput = document.querySelector(`#${kind}-ocr-language`);
  draftInput.value = 'eng';
  const click = { dataset: { action: 'workspace-tab', workspace: kind, tab: 'analyze' }, tagName: 'BUTTON' };
  click.closest = (selector) => selector === '[data-action]' ? click : null;
  await client.handleAction({ target: click });
  assert.equal(location.hash, `#${kind}?analysis=1&tab=analyze`);
  assert.equal(document.querySelector(`#${kind}-panel-analyze`).hidden, false);
  assert.equal(document.querySelector(`#${kind}-panel-results`).hidden, true);
  for (const [tab, key, expected] of [
    ['analyze', 'ArrowRight', 'results'], ['results', 'ArrowRight', 'library'],
    ['library', 'ArrowLeft', 'results'], ['results', 'Home', 'library'], ['library', 'End', 'results'],
  ]) {
    let prevented = false;
    const target = { dataset: { workspace: kind, tab }, closest() { return this; } };
    client.handleWorkspaceTabKeydown({ target, key, preventDefault() { prevented = true; } });
    assert(prevented);
    assert.equal(client.workspaceTab(kind), expected);
    assert.equal(document.activeElement, document.querySelector(`#${kind}-tab-${expected}`));
  }
  location.hash = `#${kind}?tab=library&analysis=1`;
  await client.handleRouteChange();
  assert.equal(client.workspaceTab(kind), 'library', 'history restores media tab with reordered params');
  location.hash = `#${kind}?analysis=1`;
  await client.handleRouteChange();
  assert.equal(client.workspaceTab(kind), 'results', 'legacy deep link opens saved results without another fetch');
  assert.equal(root.innerHTML, `existing ${kind} DOM`, 'click, keyboard, and history never rebuild media controls');
  assert.equal(draftInput.value, 'eng');
  assert.equal(client.state[kind === 'image' ? 'selectedImage' : 'selectedVideo'], selected);
  assert.equal(client.state.params.get('analysis'), '1');
  assert.equal(client.state.revision, beforeRevision, 'tab navigation does not abort or restart API requests');
  assert.equal(requests.length, before, 'tab navigation never calls local/Telegram/model APIs');
  assert.equal(confirmations, beforeConfirms, 'tabs never start classification or prompt for a model call');
}
console.log('PASS media panes: exclusive visibility, roles, no API/rebuild, keyboard, history, and analysis deep links');

// Simulate replacement of actual form nodes on quiet polling/full-history redraws.
const mediaRoot = document.querySelector('#view-root');
let rootHtml = mediaRoot.innerHTML;
const originalRootQuery = mediaRoot.querySelectorAll;
for (const kind of ['image', 'video']) {
  const property = kind === 'image' ? 'images' : 'videos';
  const oldFixture = fixtures[property];
  const extension = kind === 'image' ? 'png' : 'mp4';
  const first = kind === 'image' ? 'poster.png' : 'clip.mp4';
  const second = `second.${extension}`;
  fixtures[property] = { ...oldFixture,
    files: [...oldFixture.files, { path: second, name: second }],
    analyses: [...oldFixture.analyses, { ...oldFixture.analyses[0], id: 2 }],
  };
  const fields = new Map();
  function mediaField(id, name, value, options, checked) {
    const input = element();
    Object.assign(input, { id, name, value });
    if (options) input.options = options.map((value) => ({ value }));
    if (checked !== undefined) input.checked = checked;
    fields.set(id, input); nodes.set(`#${id}`, input);
    return input;
  }
  const path = mediaField(`${kind}-analysis-path`, 'path', second, [first, second]);
  const ocrLanguage = mediaField(`${kind}-ocr-language`, 'ocr_language', 'eng', ['vie+eng', 'vie', 'eng']);
  const vision = mediaField(`${kind}-vision`, 'vision', '', null, true);
  const classification = mediaField(`${kind}-classify-id`, kind === 'image' ? 'image_id' : 'analysis_id', '2', ['1', '2']);
  const consent = mediaField(`${kind}-allow-remote`, 'allow_remote', '', null, true);
  const extra = kind === 'video' ? [
    mediaField('video-download-url', 'url', 'https://t.me/draft/99'),
    mediaField('video-language', 'language', 'auto', ['vi', 'en', 'auto']),
    mediaField('video-whisper-model', 'model', 'base', ['tiny', 'base']),
    mediaField('video-interval', 'interval', '2.5'),
    mediaField('video-ocr', 'ocr', '', null, false),
  ] : [];
  Object.defineProperty(mediaRoot, 'innerHTML', { configurable: true,
    get() { return rootHtml; },
    set(html) {
      rootHtml = html;
      if (!html.includes(`id="${kind}-tab-library"`)) return;
      path.value = first; ocrLanguage.value = 'vie+eng'; vision.checked = false;
      classification.value = client.state.params.get('analysis') || '1'; consent.checked = false;
      for (const input of extra) { input.value = ''; if (input.checked !== undefined) input.checked = true; }
    },
  });
  mediaRoot.querySelectorAll = () => [...fields.values()];
  mediaRoot.dataset.view = kind; mediaRoot.dataset.db = 'fixture.db'; mediaRoot.dataset.analysis = '1';
  client.state.view = kind;
  client.state.params = new URLSearchParams({ analysis: '1', tab: 'analyze' });
  location.hash = `#${kind}?analysis=1&tab=analyze`;
  client.state.bootstrap.config = { ...baseVisionConfig, vision_configured: true, vision_remote: true };
  await client.loadView({ quiet: true });
  assert.equal(path.value, second, 'analysis file selection survives quiet job/poll rerender');
  assert.equal(ocrLanguage.value, 'eng');
  assert.equal(vision.checked, true, 'explicit vision draft survives only when provider remains enabled');
  assert.equal(consent.checked, false, 'remote upload consent is never restored or auto-enabled');
  assert.equal(classification.value, '2', 'chosen Jev result ID survives polling');
  if (kind === 'video') {
    assert.equal(extra[0].value, 'https://t.me/draft/99');
    assert.equal(extra[1].value, 'auto'); assert.equal(extra[2].value, 'base');
    assert.equal(extra[3].value, '2.5'); assert.equal(extra[4].checked, false);
  }
  location.hash = '#overview'; await client.handleRouteChange();
  path.value = first; ocrLanguage.value = 'vie';
  location.hash = `#${kind}?analysis=1&tab=analyze`; await client.handleRouteChange();
  assert.equal(path.value, second, 'history leaving/re-entering media restores the form draft');
  assert.equal(ocrLanguage.value, 'eng');
  location.hash = `#${kind}?analysis=2`; await client.handleRouteChange();
  assert.equal(client.workspaceTab(kind), 'results');
  assert.equal(classification.value, '2', 'new deep link wins over the old result selection draft');
  classification.value = '1'; client.rememberMediaDrafts();
  location.hash = `#${kind}?analysis=1&tab=results`; await client.handleRouteChange();
  assert.equal(classification.value, '1');
  // Deleted choices and changed providers must not be revived by a stale snapshot.
  path.value = second; vision.checked = true; client.rememberMediaDrafts();
  path.options = [{ value: first }]; path.value = first; vision.disabled = true;
  client.restoreMediaDrafts();
  assert.equal(path.value, first, 'deleted media cannot be restored into a select');
  assert.equal(vision.checked, false, 'draft restoration never enables unavailable vision');
  path.value = first; client.state.db = 'other.db'; client.restoreMediaDrafts();
  assert.equal(path.value, first, 'media drafts are isolated by database');
  client.state.db = 'fixture.db';
  fixtures[property] = oldFixture;
  client.state[property] = oldFixture;
  client.state.mediaDrafts.clear();
  Object.defineProperty(mediaRoot, 'innerHTML', { configurable: true, writable: true, value: rootHtml });
}
mediaRoot.querySelectorAll = originalRootQuery;
client.state.bootstrap.config = baseVisionConfig;
console.log('PASS media drafts survive polling/history while remote consent, deleted choices, provider gates, and DB isolation stay safe');

// A late media response must not mutate cached analyses or selected files after navigation.
const originalFetch = context.fetch;
for (const [kind, render, property, selection] of [
  ['image', client.renderImage, 'images', 'selectedImage'], ['video', client.renderVideo, 'videos', 'selectedVideo'],
]) {
  for (const staleReason of ['revision', 'database', 'aborted']) {
    let resolveResponse;
    const controller = new AbortController();
    const cached = client.state[property];
    const selected = client.state[selection];
    const oldDb = client.state.db;
    let responseReady;
    const ready = new Promise((resolve) => { responseReady = resolve; });
    context.fetch = async () => ({ ok: true, status: 200, json: () => new Promise((resolve) => { resolveResponse = resolve; responseReady(); }) });
    const pending = render(controller.signal);
    await ready;
    assert(resolveResponse, 'test controls a pending media response without network');
    if (staleReason === 'revision') client.state.revision += 1;
    if (staleReason === 'database') client.state.db = 'changed.db';
    if (staleReason === 'aborted') controller.abort();
    resolveResponse({ files: [{ path: 'stale-only' }], analyses: [{ id: 999 }] });
    assert.equal(await pending, '', `${kind} rejects ${staleReason} stale response`);
    assert.equal(client.state[property], cached);
    assert.equal(client.state[selection], selected);
    client.state.db = oldDb;
  }
}
context.fetch = originalFetch;
console.log('PASS stale media responses cannot replace selected files or analysis caches');

// Result navigation preserves saved IDs, library targets, and the active results pane.
for (const kind of ['image', 'video']) {
  const idField = kind === 'image' ? 'image_id' : 'analysis_id';
  for (const action of ['analyze', 'classify']) {
    assert.deepEqual(JSON.parse(JSON.stringify(client.jobResultTarget({ kind: `${kind}_${action}`, params: { [idField]: 77 } }).params)),
      { analysis: 77, tab: 'results' });
    assert.equal(client.jobResultTarget({ kind: `${kind}_${action}`, params: {} }).params.tab, 'results');
  }
}
assert.equal(client.jobResultTarget({ kind: 'download' }).params.tab, 'library');
const listeners = new Map();
const originalAddEvent = document.addEventListener;
document.addEventListener = (name, fn) => listeners.set(name, fn);
client.bindShell(); document.addEventListener = originalAddEvent;
assert.equal(typeof listeners.get('keydown'), 'function', 'generic workspace keyboard handler is wired');
for (const kind of ['image', 'video']) {
  listeners.get('change')({ target: { id: `saved-${kind}-analysis`, value: '2', closest() { return null; } } });
  assert.equal(location.hash, `#${kind}?analysis=2&tab=results`, 'saved-result selection preserves results tab');
}
console.log('PASS media job/result selection links target the correct pane and retain analysis IDs');

// The old route safely canonicalizes; standalone renderer/filter/bulk handlers no longer exist.
assert(!shell.includes('data-view="classify"'), 'standalone classify navigation is removed');
for (const removed of ['renderClassify', 'classifyFiltersParams', 'classifyTable', 'classify-filter', 'classify-page', 'classify-unclassified']) {
  assert(!source.includes(removed), `${removed} standalone GUI code is removed`);
}
assert(!source.includes('Phân loại với Jev'), 'the obsolete standalone GUI title is gone');
location.hash = '#classify?query=ignored&tab=watch';
const legacy = client.route();
assert.equal(legacy.view, 'messages');
assert.equal(legacy.params.get('label'), 'unclassified');
assert.equal(location.hash, '#messages?label=unclassified', 'legacy route replaces history with the safe message filter');
await client.loadView({ quiet: true });
assert.equal(client.state.view, 'messages');
assert(!document.querySelector('#view-root').innerHTML.includes('data-form="classify-filter"'));
console.log('PASS removed classify GUI and legacy route canonicalization');

// Actual Jev actions, budgets, partial-evidence gates and explicit confirmations remain operational.
const classifyTarget = { dataset: { action: 'classify-message', id: '11' }, tagName: 'BUTTON' };
classifyTarget.closest = (selector) => selector === '[data-action]' ? classifyTarget : null;
const beforeMessageJev = requests.length;
confirmed = false; await client.handleAction({ target: classifyTarget });
assert.equal(requests.length, beforeMessageJev, 'cancelled message Jev confirmation sends no job');
confirmed = true; await client.handleAction({ target: classifyTarget });
const classifyPost = requests.slice(beforeMessageJev).find((request) => request.options.method === 'POST');
assert.deepEqual(JSON.parse(classifyPost.options.body), { kind: 'classify', db: 'fixture.db', params: { message_ids: [11], limit: 1 } });
client.state.bootstrap.config = { ...baseVisionConfig, jev_configured: true };
client.state.videos = fixtures.videos;
for (const status of ['partial', 'ready']) {
  fixtures.videos.analyses[0].status = status;
  await submit(form('video_classify', [['analysis_id', '1']]));
  const payload = JSON.parse(mediaPosts().at(-1).options.body);
  assert.equal(payload.kind, 'video_classify');
  assert.deepEqual(payload.params, status === 'partial' ? { analysis_id: 1, allow_partial: true } : { analysis_id: 1 });
}
fixtures.videos.analyses[0].status = 'partial';
const beforeInvalidJev = mediaPosts().length;
await submit(form('video_classify', [['analysis_id', '9999']]));
assert.equal(mediaPosts().length, beforeInvalidJev, 'invalid result IDs cannot invoke Jev');
let promptText = '';
const oldConfirm = context.window.confirm;
context.window.confirm = (text) => { promptText = text; return true; };
client.confirmJob('classify', { limit: 1 }); assert(promptText.includes('tối đa 1 yêu cầu Jev'));
client.confirmJob('video_classify', { analysis_id: 1 }); assert(promptText.includes('Ngân sách: 1 yêu cầu Jev'));
client.state.bootstrap.config = { ...baseVisionConfig, vision_configured: true, vision_remote: true };
const oneShotConsent = { checked: true };
await submit(form('image_analyze', [['path', 'poster.png'], ['ocr_language', 'eng'], ['vision', true], ['allow_remote', true]],
  { '[name="allow_remote"]': oneShotConsent }));
assert.equal(oneShotConsent.checked, false, 'successful remote analysis clears consent for the next submission');
context.window.confirm = oldConfirm;
client.state.bootstrap.config = baseVisionConfig;
client.stopPoll();
console.log('PASS message/video Jev actions, explicit confirmation, budgets, result validation, partial evidence, and one-shot consent');

// Multipart presentation and processing never reuse the caption label for OCR or video.
{
  const mixed = { id: 501, channel: hostile, text: 'CAPTION_ONLY', score: 98, level: 'High-risk', parts: [
    { id: '501:text', kind: 'text', content: 'CAPTION_ONLY', status: 'ready', label: 'threat', classification_status: 'success' },
    { id: '501:image', kind: 'image', content: `OCR_ONLY ${hostile}`, status: 'ready', analysis_id: 601, analysis_status: 'partial', provider: 'tesseract' },
    { id: '501:video', kind: 'video', content: '[5s] VISION_ONLY', status: 'ready', analysis_id: 701, analysis_status: 'partial', provider: 'gemini' },
  ] };
  const html = client.messageRows([mixed]);
  const rows = html.match(/<tr\b[\s\S]*?<\/tr>/g);
  assert.equal(rows.length, 3);
  for (const [index, kind, ownContent] of [[0, 'text', 'CAPTION_ONLY'], [1, 'image', 'OCR_ONLY'], [2, 'video', 'VISION_ONLY']]) {
    assert(rows[index].includes(`data-part-type="${kind}"`) && rows[index].includes(ownContent));
    assert.equal((rows[index].match(/data-label=/g) || []).length, 8);
    if (index > 0) {
      assert(!rows[index].includes('CAPTION_ONLY') && !rows[index].includes('Đe doạ'), 'media rows do not inherit caption or text Jev label');
      assert(!rows[index].includes('98'), 'whole-message heuristic is not assigned to a part');
    }
  }
  assert(!html.includes('<script id=pwn>'));
  for (const status of ['pending', 'empty', 'error']) {
    const noEvidence = client.messageRows([{ ...mixed, parts: [{ kind: 'video', status, analysis_id: 701, analysis_status: 'partial', content: '' }] }]);
    assert(!noEvidence.includes('data-action="classify-message-part"'), 'missing semantic extraction cannot be classified using unrelated modalities');
  }
  const failedStage = client.messagePartsDetail({ ...mixed, parts: [{ kind: 'image', status: 'partial', analysis_status: 'error', error_code: 'stage_failed', content: 'saved OCR' }] });
  assert(failedStage.includes('stage_failed') && failedStage.includes('bị lỗi'));
  const truncatedText = client.messagePartsDetail({ ...mixed, parts: [{ kind: 'text', status: 'ready', content: 'long text', content_truncated: true }] });
  assert(truncatedText.includes('đã rút gọn') && !truncatedText.includes('Mở bản phân tích'));
  assert(client.messagePartsDetail(mixed, 'video').includes('VISION_ONLY'));
  assert(client.messageTable([mixed]).includes('<th scope="col">Loại</th>'));
  for (const [status, expected] of [['pending', 'Chưa đọc chữ'], ['error', 'Không hoàn tất OCR'], ['empty', 'không đồng nghĩa'], ['partial', 'thiếu một phần']]) {
    const row = client.messageRows([{ ...mixed, parts: [{ kind: 'image', status, content: '', error_code: hostile }] }]);
    assert(row.toLowerCase().includes(expected.toLowerCase()));
    assert(!row.includes('CAPTION_ONLY') && !row.includes('<script id=pwn>'));
  }
  const target = (dataset) => { const node = { dataset, tagName: 'BUTTON', disabled: false }; node.closest = (selector) => selector === '[data-action]' ? node : null; return node; };
  const posts = () => requests.filter((request) => request.options.method === 'POST' && request.url.pathname === '/api/jobs');
  client.state.jobs = []; client.state.db = 'fixture.db';
  client.state.bootstrap.config = { jev_configured: true, vision_configured: true, vision_remote: true };
  const extract = target({ action: 'extract-message-part', id: '501', partType: 'video' });
  let before = posts().length;
  const previousConfirmations = confirmations;
  await client.handleAction({ target: extract });
  assert.equal(posts().length, before, 'opening video configuration never starts a job');
  assert.equal(confirmations, previousConfirmations, 'configuration replaces the old native confirmation');
  assert.equal(document.querySelector('#analyze-batch').open, true);
  assert.match(document.querySelector('#analyze-batch-content').innerHTML, /Cấu hình phân tích video/);
  const videoEntries = [['video_language', 'en'], ['video_model', 'base'], ['video_interval', 10], ['video_ocr', false], ['video_ocr_language', 'eng'], ['video_vision', true]];
  assert(!document.querySelector('#analyze-batch-content').innerHTML.includes('name="video_allow_remote"'), 'video dialog has no separate permission checkbox');
  const invalidInterval = form('message-analyze', [...videoEntries.filter(([key]) => key !== 'video_interval'), ['video_interval', 0]]);
  await submit(invalidInterval);
  assert.equal(posts().length, before, 'zero cannot silently fall back to a valid interval');
  await client.handleAction({ target: target({ action: 'analyze-batch-close' }) });
  assert.equal(document.querySelector('#analyze-batch').open, false);
  assert.equal(posts().length, before, 'canceling sends no request');
  await client.handleAction({ target: extract });
  assert(!document.querySelector('#analyze-batch-content').innerHTML.includes('name="video_allow_remote"'), 'reopening keeps the simplified dialog');
  await submit(form('message-analyze', videoEntries));
  assert.deepEqual(JSON.parse(posts().at(-1).options.body), { kind: 'message_extract', db: 'fixture.db', params: { message_id: 501, part_type: 'video', ocr_language: 'eng', vision: true, allow_remote: true, language: 'en', model: 'base', interval: 10, ocr: false } });
  assert.equal(document.querySelector('#analyze-batch').open, false, 'success closes configuration');
  assert.equal(extract.disabled, false);
  before = posts().length;
  await client.handleAction({ target: target({ action: 'extract-message-part', id: '501', partType: 'image' }) });
  assert.equal(posts().length, before, 'opening image configuration also sends nothing');
  assert.match(document.querySelector('#analyze-batch-content').innerHTML, /Cấu hình phân tích ảnh/);
  assert(!document.querySelector('#analyze-batch-content').innerHTML.includes('name="video_model"'));
  await submit(form('message-analyze', [['image_ocr_language', 'vie'], ['image_vision', true]]));
  assert.equal(posts().length, before + 1, 'choosing image vision and submitting authorizes the remote endpoint');
  assert.deepEqual(JSON.parse(posts().at(-1).options.body), { kind: 'message_extract', db: 'fixture.db', params: { message_id: 501, part_type: 'image', ocr_language: 'vie', vision: true, allow_remote: true } });
  assert.equal(document.querySelector('#analyze-batch').open, false);
  await client.handleAction({ target: target({ action: 'extract-message-part', id: '501', partType: 'image' }) });
  await submit(form('message-analyze', [['image_ocr_language', 'vie'], ['image_vision', false], ['image_allow_remote', true]]));
  assert.deepEqual(JSON.parse(posts().at(-1).options.body), { kind: 'message_extract', db: 'fixture.db', params: { message_id: 501, part_type: 'image', ocr_language: 'vie', vision: false, allow_remote: false } });
  client.state.bootstrap.config.vision_remote = false;
  await client.handleAction({ target: target({ action: 'extract-message-part', id: '501', partType: 'image' }) });
  await submit(form('message-analyze', [['image_ocr_language', 'vie'], ['image_vision', true], ['image_allow_remote', true]]));
  assert.equal(JSON.parse(posts().at(-1).options.body).params.allow_remote, false, 'local vision never inherits a remote permission flag');
  client.state.bootstrap.config.vision_remote = true;
  client.state.jobs = [{ kind: 'message_extract', status: 'running', params: { db: 'fixture.db', message_id: 501, part_type: 'video' } }];
  before = posts().length;
  await client.handleAction({ target: extract });
  assert.equal(posts().length, before, 'an active part extraction cannot open a new config');
  assert.equal(document.querySelector('#analyze-batch').open, false);
  client.state.jobs = [];
  client.state.bootstrap.config.vision_configured = false;
  await client.handleAction({ target: extract });
  assert.equal(posts().length, before, 'unconfigured vision can open offline configuration without a job');
  assert.equal(document.querySelector('#analyze-batch').open, true);
  assert.match(document.querySelector('#analyze-batch-content').innerHTML, /name="video_vision" disabled/);
  const unavailable = form('message-analyze', videoEntries);
  await submit(unavailable);
  assert.equal(posts().length, before, 'choosing vision cannot bypass a missing provider');
  assert.match(unavailable.querySelector('[data-form-error]').textContent, /Chưa cấu hình/);
  const stale = form('message-analyze', [...videoEntries.filter(([key]) => key !== 'video_vision'), ['video_vision', false]]);
  client.state.db = 'other.db';
  await submit(stale);
  assert.match(stale.querySelector('[data-form-error]').textContent, /hết hiệu lực/);
  assert.equal(posts().length, before);
  client.state.db = 'fixture.db';
  const offline = form('message-analyze', [...videoEntries.filter(([key]) => key !== 'video_vision'), ['video_vision', false]]);
  responseStatus = 400;
  await submit(offline);
  assert.equal(document.querySelector('#analyze-batch').open, true, 'backend rejection retains the configuration for correction');
  assert.equal(offline.dataset.busy, 'false');
  assert.equal(offline.querySelector('button[type="submit"]').disabled, false);
  assert.equal(offline.querySelector('[data-form-error]').hidden, false);
  responseStatus = 200;
  await submit(offline);
  assert.equal(JSON.parse(posts().at(-1).options.body).params.vision, false, 'offline ASR/OCR can run without a vision model');
  before = posts().length;
  const classify = target({ action: 'classify-message-part', id: '501', partType: 'image', analysisId: '601', analysisStatus: 'partial' });
  confirmed = false; await client.handleAction({ target: classify });
  assert.equal(posts().length, before);
  confirmed = true; await client.handleAction({ target: classify });
  assert.deepEqual(JSON.parse(posts().at(-1).options.body), { kind: 'image_classify', db: 'fixture.db', params: { image_id: 601, allow_partial: true } });
  before = posts().length;
  await client.handleAction({ target: target({ ...classify.dataset, analysisId: '-1' }) });
  assert.equal(posts().length, before, 'invalid media analysis cannot send Jev');
  assert.deepEqual(JSON.parse(JSON.stringify(client.jobResultTarget({ kind: 'message_extract', params: { message_id: 501 } }))), { view: 'messages', params: { ids: 501 }, label: 'Xem các phần của tin' });
  client.state.bootstrap.config = baseVisionConfig;
  client.state.jobs = []; client.stopPoll();
  console.log('PASS multipart isolation, vision selection authorizes only submitted message extraction, offline/provider gates and dedicated Jev jobs');
}

for (const request of requests.filter((item) => item.options.method === 'POST' && item.url.pathname === '/api/jobs')) {
  const payload = JSON.parse(request.options.body);
  if (!['collect', 'watch', 'lookup', 'search', 'download', 'linked_groups'].includes(payload.kind)) continue;
  assert(!Object.hasOwn(payload.params, 'backend'), `${payload.kind} never sends a backend`);
  assert(!Object.hasOwn(payload.params, 'session'), `${payload.kind} never sends a session`);
}
// Combined collect + analyze: saved analysis defaults, dialog overrides, and the
// untouched collect-only button.
{
  let stored = '';
  context.window.localStorage = { getItem: () => stored || null, setItem: (_key, value) => { stored = value; } };
  assert.deepEqual(JSON.parse(JSON.stringify(client.mediaDefaults().image)), { ocr_language: 'vie+eng', vision: false });
  assert.deepEqual(JSON.parse(JSON.stringify(client.mediaDefaults().video)), { language: 'vi', model: 'tiny', interval: 5, ocr: true, ocr_language: 'vie+eng', vision: true });
  client.saveMediaDefaults('image_analyze', { ocr_language: 'eng', vision: true });
  client.saveMediaDefaults('video_analyze', { language: 'en', model: 'base', interval: 7.5, ocr: false, ocr_language: 'eng', vision: false });
  assert.equal(JSON.parse(stored).image.vision, true);
  assert.equal(JSON.parse(stored).video.interval, 7.5);
  assert.equal(client.mediaDefaults().video.ocr, false);
  stored = JSON.stringify({ image: { ocr_language: 'xx', vision: 'yes' }, video: { language: 'zz', model: 'huge', interval: 900, ocr: 'no' } });
  const guarded = client.mediaDefaults();
  assert.equal(guarded.image.ocr_language, 'vie+eng', 'unknown OCR language falls back');
  assert.equal(guarded.image.vision, false, 'non-boolean vision flag falls back');
  assert.equal(guarded.video.language, 'vi');
  assert.equal(guarded.video.model, 'tiny');
  assert.equal(guarded.video.interval, 5, 'out-of-range interval falls back');
  assert.equal(guarded.video.ocr, true);

  stored = JSON.stringify({ image: { ocr_language: 'vie', vision: false }, video: { language: 'en', model: 'base', interval: 10, ocr: true, ocr_language: 'eng', vision: false } });
  const imageForm = await client.renderImage();
  const videoForm = await client.renderVideo();
  assert(imageForm.includes('<option value="vie" selected>'), 'image OCR select reuses the saved default');
  assert(videoForm.includes('<option value="en" selected>') && videoForm.includes('<option value="base" selected>'), 'video form reuses saved language and model');
  assert(videoForm.includes('name="interval" value="10"'), 'video form reuses the saved frame interval');
  assert(imageForm.includes('name="ocr_language"'), 'image form still submits the saved OCR language');
  const savedBeforeDialog = stored;
  const singleImage = client.messageAnalysisForm('image', 501), singleVideo = client.messageAnalysisForm('video', 501);
  assert.match(singleImage, /<option value="vie" selected>/, 'message image config starts with saved OCR language');
  assert(singleVideo.includes('<option value="en" selected>') && singleVideo.includes('<option value="base" selected>'), 'message video config starts with saved language/model');
  assert(singleVideo.includes('name="video_interval" value="10"'), 'message video config starts with saved interval');
  assert(!singleVideo.includes('name="video_keep"'), 'single-message settings are directly editable');
  assert.equal(stored, savedBeforeDialog, 'opening a dialog never rewrites the global defaults');
  console.log('PASS saved analysis configuration becomes the default for both analyze pages');

  const baseConfig = client.state.bootstrap.config;
  client.state.bootstrap.config = { ...baseConfig, jev_configured: true, vision_configured: true, vision_remote: true };
  client.state.collectSources = [{ username: 'alpha', title: 'Alpha', kind: 'channel', limit: 40 }, { username: 'beta', title: 'Beta', kind: 'user', limit: 5 }];
  const panel = client.collectRunPanel();
  assert(panel.includes('data-action="collect-selected"'), 'collect-only button stays available');
  assert(panel.includes('data-action="collect-analyze"'), 'combined button is offered next to it');
  assert(panel.includes('Thu thập &amp; phân tích 2 nguồn đã chọn'), 'combined icon button names the source count for screen readers');

  client.openAnalyzeBatch();
  const dialogHtml = document.querySelector('#analyze-batch-content').innerHTML;
  assert.equal((dialogHtml.match(/name="image_keep"/g) || []).length, 1, 'image config can be kept');
  assert.equal((dialogHtml.match(/name="video_keep"/g) || []).length, 1, 'video config can be kept');
  assert(dialogHtml.includes('checked> Giữ cấu hình hiện tại'), 'keep options start checked');
  assert(dialogHtml.includes('data-config="image" hidden'), 'override fields stay hidden while keeping current config');
  assert(dialogHtml.includes('name="image_allow_remote"') && dialogHtml.includes('name="video_allow_remote"'), 'remote vision consent is explicit per media type');
  console.log('PASS the combined action opens a keep-or-configure dialog');

  const before = requests.length;
  await submit(form('collect-analyze', [
    ['image', true], ['image_keep', true], ['analyze_limit', 30],
    ['video', true], ['video_keep', false], ['video_language', 'en'], ['video_model', 'base'],
    ['video_interval', 10], ['video_ocr', true], ['video_ocr_language', 'eng'], ['video_vision', false],
  ]));
  const combined = requests.slice(before).filter((request) => request.options.method === 'POST' && JSON.parse(request.options.body).kind === 'collect_analyze');
  assert.equal(combined.length, 2, 'one combined job per selected source');
  const bodies = combined.map((request) => JSON.parse(request.options.body));
  assert.deepEqual(bodies.map((body) => body.params.channels), ['alpha', 'beta']);
  for (const body of bodies) {
    assert.equal(body.params.image, true);
    assert.equal(body.params.image_ocr_language, 'vie', 'kept image config comes from the analyze page defaults');
    assert.equal(body.params.image_vision, false);
    assert.equal(body.params.image_allow_remote, false);
    assert.equal(body.params.video_vision, false);
    assert.equal(body.params.video_language, 'en', 'dialog override replaces the saved default for this run');
    assert.equal(body.params.video_interval, 10);
    assert.equal(body.params.analyze_limit, 30, 'the per-run cap travels with the job');
    assert.equal(body.params.jev, true);
    assert.equal(body.params.linked_groups, true);
    assert(!Object.hasOwn(body.params, 'backend') && !Object.hasOwn(body.params, 'session'));
  }
  assert.equal(client.state.collectSources.length, 0, 'selection clears after the combined jobs are accepted');
  console.log('PASS combined jobs keep one media configuration and override the other');

  client.state.collectSources = [{ username: 'alpha', title: 'Alpha', kind: 'channel', limit: 5 }];
  client.state.collectRange = { since: '2026-11-30', until: '2026-11-30' };
  const rangedCombinedBefore = requests.length;
  await submit(form('collect-analyze', [['image', true], ['image_keep', true], ['analyze_limit', 20], ['video', false], ['video_keep', true]]));
  const rangedCombined = requests.slice(rangedCombinedBefore).filter((request) => request.options.method === 'POST' && JSON.parse(request.options.body).kind === 'collect_analyze');
  assert.equal(rangedCombined.length, 1, 'combined collection accepts a time range');
  const rangedCombinedParams = JSON.parse(rangedCombined[0].options.body).params;
  assert.equal(rangedCombinedParams.since, new Date(2026, 10, 30).toISOString());
  assert.equal(rangedCombinedParams.until, new Date(2026, 11, 1).toISOString(), 'combined collection covers the whole end day too');
  client.state.collectRange = { since: '', until: '' };

  const rejected = requests.length;
  await submit(form('collect-analyze', [['image', false], ['image_keep', true], ['video', false], ['video_keep', true], ['analyze_limit', 20]]));
  assert.equal(requests.slice(rejected).filter((request) => request.options.method === 'POST' && JSON.parse(request.options.body).kind === 'collect_analyze').length, 0,
    'a job with no media type is rejected before sending');

  stored = JSON.stringify({ image: { ocr_language: 'vie+eng', vision: true }, video: { language: 'vi', model: 'tiny', interval: 5, ocr: true, ocr_language: 'vie+eng', vision: false } });
  client.state.collectSources = [{ username: 'alpha', title: 'Alpha', kind: 'channel', limit: 5 }];
  assert.match(client.collectAnalyzeParams({ image: true, image_keep: true, video: false, video_keep: true }).error, /1–200/, 'the cap is required and bounded');
  assert.match(client.collectAnalyzeParams({ image: true, image_keep: true, video: false, video_keep: true, analyze_limit: 500 }).error, /1–200/);
  const consent = client.collectAnalyzeParams({ image: true, image_keep: true, video: false, video_keep: true, analyze_limit: 20 });
  assert.match(consent.error, /đồng ý gửi ảnh/i, 'remote vision needs explicit consent even for the kept image config');
  const consented = client.collectAnalyzeParams({ image: true, image_keep: true, image_allow_remote: true, video: false, video_keep: true, analyze_limit: 20 });
  assert.equal(consented.params.image_allow_remote, true);
  assert.match(client.collectAnalyzeParams({ image: true, image_keep: false, image_ocr_language: 'eng', image_vision: false, video: false, video_keep: true, analyze_limit: 20 }).error || '', /Chọn ít nhất một loại|/);
  console.log('PASS combined jobs require a media type and explicit remote consent');

  client.state.bootstrap.config = baseConfig;
  client.state.collectSources = [];
  context.window.localStorage = undefined;
}
// Saved results match modalities by timestamp, never by thumbnail-array index.
{
  assert.equal(client.mediaTimestamp(45.799999999999997), '00:45.8');
  assert.equal(client.mediaTimestamp(3661.125), '01:01:01.125');
  assert.equal(client.mediaTimestamp(0), '00:00');
  for (const value of [null, undefined, '', -1, Infinity, NaN, false, hostile]) {
    assert.equal(client.mediaSeconds(value), null);
    assert.equal(client.mediaTimestamp(value), 'Chưa rõ thời điểm');
  }
  const fixture = {
    id: 77, status: 'error', error_code: 'vision_failed', source_sha256: 'HIDDEN_HASH',
    frames: [{ timestamp: 20, url: '/api/media?path=twenty.jpg' }, { timestamp: 0, url: '/api/media?path=zero.jpg' }],
    sampling: { video_duration: 30 }, evidence: { frames_sampled: [0, 10, 20] },
    transcript: { status: 'success', text: 'FULL_TEXT_MUST_NOT_REPEAT', segments: [
      { start: 2, end: 5, text: 'SPEECH_ZERO' }, { start: 9, end: 11, text: 'SPEECH_CROSSING' },
      { start: 20, end: 20, text: 'POINT_AT_TWENTY' }, { start: 29, end: 35, text: 'AUDIO_TAIL' },
      { start: null, end: null, text: 'UNTIMED_SPEECH' },
    ] },
    local_ocr: { status: 'success', text: 'COMBINED_OCR_NOT_FRAME_TEXT', frames: [
      { timestamp: 20, text: 'OCR_TWENTY' }, { timestamp: 0, text: 'OCR_ZERO' },
      { timestamp: null, text: 'UNTIMED_OCR' },
    ] },
    vision: { status: 'error', reason: 'vision_failed', responses: ['RAW_PROVIDER_RESPONSE'], frames: [
      { timestamp: 10.00000000001, description: 'VISION_TEN', ocr_text: 'VISION_OCR_NOT_LOCAL_OCR' },
      { timestamp: 0, description: hostile }, { timestamp: null, description: 'UNTIMED_VISION' },
    ] },
  };
  const before = JSON.stringify(fixture);
  const projected = client.videoEvidence(fixture);
  assert.equal(JSON.stringify(fixture), before, 'projection never mutates stored results');
  assert.deepEqual(JSON.parse(JSON.stringify(projected.frames.map(f => f.timestamp))), [0, 10, 20]);
  const [zero, ten, twenty] = projected.frames;
  assert(zero.url.endsWith('zero.jpg') && twenty.url.endsWith('twenty.jpg'));
  assert.equal(ten.url, '', 'a missing image keeps its own time window');
  assert.equal(ten.end, 20);
  assert.equal(twenty.end, 30);
  assert.equal(zero.ocr.join(), 'OCR_ZERO');
  assert.equal(twenty.ocr.join(), 'OCR_TWENTY');
  assert.equal(ten.vision.join(), 'VISION_TEN', 'tiny floating point drift is tolerated');
  assert.equal(twenty.vision.length, 0, 'vision is not copied to the nearest unrelated frame');
  assert.deepEqual(JSON.parse(JSON.stringify(zero.speech.map(s => s.text))), ['SPEECH_ZERO', 'SPEECH_CROSSING']);
  assert.equal(ten.speech.map(s => s.text).join(), 'SPEECH_CROSSING');
  assert(twenty.speech.some(s => s.text === 'POINT_AT_TWENTY'));
  assert.equal(projected.fullText, '');
  assert.equal(projected.fullOcr, '');
  assert(projected.speechUnassigned.some(s => s.text === 'UNTIMED_SPEECH'));
  assert(projected.speechUnassigned.some(s => s.text === 'AUDIO_TAIL'));
  const html = client.videoDetails(fixture, []);
  assert.equal((html.match(/<figure /g) || []).length, 3);
  assert.equal((html.match(/<details class="media-disclosure"/g) || []).length, 12);
  assert(!html.includes('<details class="media-disclosure" open'), 'all text is collapsed initially');
  for (const word of ['Văn bản giọng nói', 'Văn bản OCR', 'Mô tả thị giác', 'UNTIMED_OCR', 'UNTIMED_VISION', 'vision_failed']) assert(html.includes(word));
  for (const word of ['RAW_PROVIDER_RESPONSE', 'VISION_OCR_NOT_LOCAL_OCR', 'COMBINED_OCR_NOT_FRAME_TEXT', 'FULL_TEXT_MUST_NOT_REPEAT', 'HIDDEN_HASH']) assert(!html.includes(word));
  assert(html.includes('&lt;script id=pwn&gt;') && !html.includes('<script id=pwn>'));
  assert(html.includes('Không còn ảnh khung hình') && html.includes('Chỉ hiển thị phần đã lưu trước lỗi'));

  const legacy = client.videoDetails({ id: 2, transcript: { status: 'success', text: 'WHOLE_AUDIO' }, local_ocr: { status: 'success', text: 'WHOLE_OCR' }, vision: null, frames: [] }, []);
  assert.equal((legacy.match(/WHOLE_AUDIO/g) || []).length, 1);
  assert.equal((legacy.match(/WHOLE_OCR/g) || []).length, 1);
  assert(legacy.includes('chưa ghép thời điểm') && legacy.includes('Chưa có kết quả thị giác'));
  assert(client.mediaStageNote({ status: 'no_audio' }, 'lời nói').includes('không ghi nhận luồng âm thanh'));
  assert(client.mediaStageNote({ status: 'skipped' }, 'OCR').includes('Chưa chạy OCR'));

  const image = client.imageDetails({ id: 3, source_url: 'https://evil.invalid/image.png', ocr: { status: 'success', text: hostile }, vision: { status: 'success', frames: [{ timestamp: 0, description: 'IMAGE_SCENE', ocr_text: 'VISION_OCR' }] } }, []);
  assert(!image.includes('<img') && image.includes('Ảnh gốc không còn khả dụng'));
  assert(image.includes('IMAGE_SCENE') && image.includes('&lt;script id=pwn&gt;'));
  assert(!image.includes('VISION_OCR') && !image.includes('Văn bản giọng nói'), 'still images have OCR and vision, not invented speech');
  assert.equal((image.match(/<details class="media-disclosure"/g) || []).length, 2);
  console.log('PASS per-visual disclosures: timestamp joins, speech windows, missing thumbnails, untimed fallback, failure visibility, escaping, no raw JSON');
}
console.log('PASS every Telegram form and programmatic action uses server-selected connection defaults');
console.log('PASS visible-only 2-second job polling lifecycle');
// Thumbnail pickers keep paths inert, select only visible files, and load video previews on demand.
{
  const saved = { db: client.state.db, view: client.state.view, params: client.state.params, hash: location.hash,
    selectedImage: client.state.selectedImage, selectedVideo: client.state.selectedVideo };
  const path = 'previews/a"<&.jpg';
  for (const kind of ['image', 'video']) {
    const html = client.mediaLibraryControls(kind, {
      options: [['', 'Tất cả nguồn']], source: '',
      files: [{ path, name: hostile }, { path: '../x' }, { path: '/etc/x' }],
    }, path);
    assert(html.includes(`id="${kind}-file-grid"`) && html.includes('role="listbox"'));
    assert(html.includes(`aria-label="Chọn ${kind === 'image' ? 'ảnh' : 'video'}"`));
    const thumbs = [...html.matchAll(/<button\b[^>]*class="media-thumb[\s\S]*?<\/button>/g)].map(match => match[0]);
    assert.equal(thumbs.length, 3);
    assert(thumbs[0].includes('class="media-thumb is-selected"') && thumbs[0].includes('aria-selected="true"'));
    assert(thumbs[0].includes('data-path="previews/a&quot;&lt;&amp;.jpg"'));
    assert(thumbs[0].includes(client.mediaUrl(path)) && !html.includes(hostile), 'URL encoding and HTML escaping protect thumbnails and captions');
    assert(thumbs[0].includes(kind === 'image' ? 'loading="lazy" decoding="async"' : 'preload="none" data-thumb-src='));
    for (const thumb of thumbs.slice(1)) {
      assert(thumb.includes('aria-selected="false"'));
      assert(!/\bsrc=|data-thumb-src=/.test(thumb), 'absolute and parent paths never become media sources');
    }
  }
  const posterData = {
    files: [{ path: 'clip.mp4' }], options: [], source: '',
    analyses: [{ source_path: 'other.mp4', frames: [{ url: '/api/media?path=wrong.jpg' }] },
      { source_path: 'clip.mp4', frames: [{ url: '/api/media?path=frame.jpg' }] }],
  };
  let html = client.mediaLibraryControls('video', posterData, 'clip.mp4');
  assert(html.includes(`src="${client.safeMediaUrl('/api/media?path=frame.jpg')}"`) && html.includes('loading="lazy"'));
  assert(!html.includes('<video') && !html.includes('wrong.jpg'), 'matching saved first frame replaces the video preview');
  posterData.analyses[1].frames[0].url = 'https://evil.invalid/api/media?path=frame.jpg';
  html = client.mediaLibraryControls('video', posterData, 'clip.mp4');
  assert(html.includes('data-thumb-src="/api/media?path=clip.mp4#t=0.5"') && !html.includes('evil.invalid'));

  const lazyVideo = element(), grid = element(), root = element();
  lazyVideo.dataset.thumbSrc = '/api/media?path=clip.mp4#t=0.5';
  lazyVideo.preload = 'none';
  grid.querySelectorAll = () => [lazyVideo]; root.querySelector = () => grid;
  const observers = [];
  context.IntersectionObserver = class {
    constructor(callback, options) { this.callback = callback; this.options = options; this.observed = []; this.unobserved = []; observers.push(this); }
    observe(node) { this.observed.push(node); }
    unobserve(node) { this.unobserved.push(node); }
    disconnect() { this.disconnected = true; }
  };
  client.mountMediaThumbnails(root);
  assert.equal(observers[0].options.root, grid);
  assert.equal(observers[0].options.rootMargin, '200px');
  assert.equal(observers[0].observed[0], lazyVideo);
  assert.equal(lazyVideo.src, undefined, 'unseen videos do not fetch metadata');
  observers[0].callback([{ target: lazyVideo, isIntersecting: false }], observers[0]);
  assert.equal(lazyVideo.preload, 'none');
  observers[0].callback([{ target: lazyVideo, isIntersecting: true }], observers[0]);
  assert.equal(lazyVideo.src, '/api/media?path=clip.mp4#t=0.5');
  assert.equal(lazyVideo.preload, 'metadata');
  assert.equal(lazyVideo.dataset.thumbSrc, undefined);
  assert.equal(observers[0].unobserved[0], lazyVideo);
  client.mountMediaThumbnails(root);
  assert(observers[0].disconnected, 'rerender disconnects the previous observer');
  client.stopMediaThumbnails();
  assert(observers[1].disconnected);
  delete context.IntersectionObserver;
  lazyVideo.src = ''; lazyVideo.dataset.thumbSrc = '/api/media?path=fallback.mp4#t=0.5';
  client.mountMediaThumbnails(root);
  assert.equal(lazyVideo.src, '/api/media?path=fallback.mp4#t=0.5', 'browsers without observers load immediately');

  const before = requests.length;
  for (const [kind, property, selection] of [['image', 'images', 'selectedImage'], ['video', 'videos', 'selectedVideo']]) {
    const old = fixtures[property], oldData = client.state[property];
    const data = { ...old, sources: [{ id: 71, title: 'Visible' }, { id: 72, title: 'Hidden' }], files: [
      { path: 'first.jpg', source_ids: [71] }, { path: 'second.jpg', source_ids: [71] }, { path: 'hidden.jpg', source_ids: [72] },
    ] };
    fixtures[property] = data; client.state[property] = data;
    client.state.db = 'thumb-fixture.db'; client.state.view = kind;
    client.state.params = new URLSearchParams(); location.hash = `#${kind}`;
    client.state.librarySources.set(`thumb-fixture.db:${kind}`, 'source:71');
    client.state[selection] = 'first.jpg';
    const mountedRoot = document.querySelector('#view-root');
    mountedRoot.dataset.view = kind; mountedRoot.dataset.db = client.state.db;
    const analysisPath = document.querySelector(`#${kind}-analysis-path`);
    analysisPath.value = 'first.jpg';
    const thumbGrid = document.querySelector(`#${kind}-file-grid`), originalQuery = thumbGrid.querySelectorAll;
    const thumb = element(); thumb.dataset.path = 'second.jpg';
    let scrolled = false;
    thumb.scrollIntoView = (options) => { assert.equal(options.block, 'nearest'); scrolled = true; };
    thumbGrid.querySelectorAll = () => [thumb];
    const click = async (pickedPath) => {
      const target = element(); target.dataset = { action: `select-${kind}-file`, path: pickedPath };
      target.closest = selector => selector === '[data-action]' ? target : null;
      await client.handleAction({ target });
    };
    const requestsBeforeInvalid = requests.length;
    await click('hidden.jpg'); await click('unknown.jpg');
    assert.equal(client.state[selection], 'first.jpg');
    assert.equal(requests.length, requestsBeforeInvalid, 'unlisted and filtered-out paths are ignored');
    await click('second.jpg');
    assert.equal(client.state[selection], 'second.jpg');
    assert.equal(analysisPath.value, 'second.jpg');
    assert.equal(document.activeElement, thumb); assert(scrolled, 'selection restores keyboard focus and scrolls the thumb into view');
    const markup = mountedRoot.innerHTML.match(/<button[^>]*class="media-thumb is-selected"[^>]*aria-selected="true"[^>]*>/)?.[0];
    assert(markup?.includes('data-path="second.jpg"'), 'rerender marks the new selection');
    thumbGrid.querySelectorAll = originalQuery;
    fixtures[property] = old; client.state[property] = oldData;
    client.state.librarySources.delete(`thumb-fixture.db:${kind}`);
    client.state.mediaDrafts.delete(`thumb-fixture.db:${kind}`);
  }
  assert(requests.slice(before).every(request => request.options.method === 'GET'), 'thumbnail clicks never POST or write API state');
  client.stopPoll(); client.stopMediaThumbnails();
  Object.assign(client.state, { db: saved.db, view: saved.view, params: saved.params, selectedImage: saved.selectedImage, selectedVideo: saved.selectedVideo });
  location.hash = saved.hash;
  console.log('PASS media thumbnails: escaped safe URLs, selected ARIA, filtered read-only clicks, focus, saved video frames, lazy loading and observer cleanup');
}
// Library sources affect only the library selection, never launch processing or filter saved results.
{
  const oldDb = client.state.db, oldView = client.state.view, oldParams = client.state.params, oldHash = location.hash;
  const oldConfig = client.state.bootstrap.config;
  client.state.bootstrap.config = { ...oldConfig, vision_remote: true, vision_configured: true };
  for (const kind of ['image', 'video']) {
    const configHtml = client.messageAnalysisForm(kind, 501);
    assert(!configHtml.includes('Tải riêng') && !configHtml.includes('quyền xử lý') && !configHtml.includes('Điền sẵn'), 'message dialog drops the redundant prose');
    assert(configHtml.includes(`name="${kind}_vision"`), 'the vision choice remains available');
    assert(!configHtml.includes('Cho phép gửi') && !configHtml.includes(`name="${kind}_allow_remote"`), 'no redundant permission choice remains');
  }
  client.state.bootstrap.config = oldConfig;
  const before = requests.length;
  for (const [kind, property, selection, render] of [
    ['image', 'images', 'selectedImage', client.renderImage], ['video', 'videos', 'selectedVideo', client.renderVideo],
  ]) {
    const old = fixtures[property];
    const ext = kind === 'image' ? 'jpg' : 'mp4';
    const paths = [`source-a/item.${ext}`, `source-b/item.${ext}`, `shared.${ext}`, `local.${ext}`];
    const data = { ...old, sources: [
      { id: 41, title: hostile, username: 'alpha', kind: 'channel', telegram_id: 100 },
      { id: 42, title: 'Nguồn thứ hai', username: '', kind: 'chat', telegram_id: 100 },
      { id: 43, title: 'Không có file', username: 'empty' },
    ], files: paths.map((path, index) => ({ path, name: path, source_ids: [[41], [42], [41, 42], []][index] })) };
    fixtures[property] = data;
    client.state.db = 'library-fixture.db'; client.state.view = kind; client.state.params = new URLSearchParams(); location.hash = `#${kind}`;
    const key = `library-fixture.db:${kind}`;
    client.state.librarySources.delete(key);
    let projection = client.mediaLibrary(kind, data);
    assert.equal(projection.files.length, 4);
    assert.equal(projection.options.length, 4, 'all + two linked sources + unlinked; no irrelevant source');
    assert(!projection.options.some(([value]) => value === 'source:43'));
    const duplicated = client.mediaLibrary(kind, { ...data, sources: data.sources.map(source => source.id === 42 ? { ...source, title: hostile, username: 'alpha' } : source) }).options;
    assert(duplicated.find(([value]) => value === 'source:41')[1].endsWith('#41') && duplicated.find(([value]) => value === 'source:42')[1].endsWith('#42'), 'same title/handle still exposes distinct source identities');
    client.state.librarySources.set(key, 'source:41');
    projection = client.mediaLibrary(kind, data);
    assert.equal(projection.files.map(file => file.path).join(','), [paths[0], paths[2]].join(','), 'shared media can belong to either exact source');
    client.state[selection] = paths[1];
    const html = await render();
    const libraryHtml = mediaPane(html, kind, 'library');
    const thumbs = [...libraryHtml.matchAll(/<button[^>]*data-path="([^"]*)"/g)].map(match => match[1]);
    assert(thumbs.includes(paths[0]) && !thumbs.includes(paths[1]) && !thumbs.includes(paths[3]));
    assert.equal(client.state[selection], paths[0], 'a hidden selection is replaced with a matching file');
    assert(libraryHtml.includes(`id="${kind}-source-filter"`) && libraryHtml.includes('&lt;script id=pwn&gt;') && !libraryHtml.includes('<script id=pwn>'), 'source labels are escaped');
    assert(mediaPane(html, kind, 'analyze').includes(paths[1]), 'analysis forms keep their independent file list');
    assert(mediaPane(html, kind, 'results').includes('id="analysis-1"'), 'saved results remain untouched');
    client.state[selection] = paths[2];
    await render();
    assert.equal(client.state[selection], paths[2], 'refresh retains a still-matching selection');
    client.state[property] = data;
    await client.changeMediaLibrarySource(kind, 'source:42');
    assert.equal(client.state[selection], paths[2], 'switching sources retains a shared selected file');
    await client.changeMediaLibrarySource(kind, 'unlinked');
    assert.equal(document.activeElement, document.querySelector(`#${kind}-source-filter`), 'keyboard focus returns to the source filter');
    assert.equal(client.state[selection], paths[3]);
    assert.equal(document.querySelector(`#${kind}-analysis-path`).value, paths[3], 'the next analysis starts with the selected library file');
    client.state.db = 'other-library.db';
    assert.equal(client.mediaLibrary(kind, data).source, '', 'source filter is isolated by database');
    client.state.db = 'library-fixture.db';
    assert.equal(client.mediaLibrary(kind, data).source, 'unlinked', 'returning restores the previous database filter');
    client.state.librarySources.set(key, 'source:41');
    assert.equal(client.mediaLibrary(kind, { ...data, sources: data.sources.slice(1) }).source, '', 'deleted sources fall back to all rather than trapping an empty list');
    const legacy = client.mediaLibrary(kind, { files: [{ path: paths[3] }] });
    assert(legacy.options.some(([value]) => value === 'unlinked'), 'old API/DB without source metadata remains usable');
    fixtures[property] = { ...data, files: [], sources: [] };
    const emptyHtml = mediaPane(await render(), kind, 'library');
    assert(emptyHtml.includes(`Chưa có ${kind === 'image' ? 'ảnh' : 'video'}`));
    assert(!emptyHtml.includes(`id="${kind}-file-grid"`));
    assert(!emptyHtml.includes('<video ') && !emptyHtml.includes('<img '), 'empty library has no stale preview');
    fixtures[property] = old;
    client.state.librarySources.delete(key);
  }
  assert(requests.slice(before).every(request => request.options.method === 'GET'), 'library source interactions are read-only');
  client.stopPoll();
  client.state.db = oldDb; client.state.view = oldView; client.state.params = oldParams; location.hash = oldHash;
  console.log('PASS compact message dialogs and source-filtered media libraries: shared files, identity, escaping, stale choices, DB isolation, no writes');
}
{
  const oldDb = client.state.db, oldView = client.state.view, oldParams = client.state.params;
  client.state.db = 'fixture.db'; client.state.view = 'collection'; client.state.params = new URLSearchParams('tab=watch');
  client.state.watches = fixtures.watches; client.state.watchesDb = 'fixture.db';
  const watch = { id: 'a'.repeat(32), status: 'backfill', source_id: 1, source_title: hostile, since: '2026-12-02T08:00:00Z', last_message_at: '2026-12-02T10:00:00Z', last_text: hostile, collected_count: 23 };
  let html = client.watchCard(watch, '2026-12-02T12:00:00Z');
  assert(html.includes('value="50.00"'), 'timeline follows the stored message timestamp');
  assert(html.includes('23') && html.includes('Số tin đã lưu'));
  assert(html.includes('data-action="watch-pause"'));
  assert(html.includes('data-action="watch-delete"') && html.includes('watch-delete-button') && html.includes('Xóa lượt'), 'each card offers a trash-icon delete action');
  client.state.watchActions.add(watch.id);
  const busyCard = client.watchCard(watch, fixtures.watches.now);
  assert(/data-action="watch-delete"[^>]* disabled/.test(busyCard), 'poll refresh cannot enable delete during an in-flight action');
  assert(/data-action="watch-pause"[^>]* disabled/.test(busyCard), 'pause and delete share the same per-watch action lock');
  client.state.watchActions.delete(watch.id);
  const addMarkup = client.watchPanel();
  assert(addMarkup.includes('watch-add-button') && addMarkup.includes('<circle cx="12" cy="12" r="9"/>'), 'create uses a neutral outlined button with a plus-circle icon');
  assert(!addMarkup.includes('>+ Tạo lượt theo dõi<'), 'the old text plus and primary fill are gone');
  assert(styles.includes('.watch-card-actions .watch-delete-button') && styles.includes('color: #c43030'), 'delete is red and scoped to watch cards');
  assert(!html.includes('<script id=pwn>') && html.includes('&lt;script id=pwn&gt;'));
  assert(client.watchCard({ ...watch, status: 'paused' }, fixtures.watches.now).includes('Tiếp tục theo dõi'));
  assert(client.watchCard({ ...watch, status: 'pausing' }, fixtures.watches.now).includes(' disabled'));
  assert(client.watchTimeline({ ...watch, last_message_at: null }, fixtures.watches.now).includes('value="0.00"'), 'no invented progress without a saved message');
  const beforeOpen = requests.length;
  client.openWatchCreate(element());
  assert.equal(requests.length, beforeOpen, 'opening the dialog starts no network work');
  const markup = document.querySelector('#watch-create-content').innerHTML;
  assert(markup.includes('name="source_id"') && markup.includes('type="date"') && markup.includes('type="time"'));
  assert(!markup.includes('name="channels"'));
  assert(markup.includes('name="ocr"') && markup.includes('name="jev"'));
  assert(markup.includes('gửi nội dung tin tới nhà cung cấp mô hình'));
  assert(markup.includes('class="muted"'));
  assert(!markup.includes('<script id=pwn>'));
  const form = element(); form.reportValidity = () => true;
  const raw = { source_id: '1', since_date: '2020-12-01', since_time: '08:30' };
  await client.submitWatchCreate(form, { ...raw, source_id: '999' });
  assert.equal(requests.length, beforeOpen, 'unknown source cannot create a watch');
  await client.submitWatchCreate(form, { ...raw, since_date: '2999-01-01' });
  assert.equal(requests.length, beforeOpen, 'future start is rejected');
  client.state.db = 'other.db';
  await client.submitWatchCreate(form, raw);
  assert.equal(requests.length, beforeOpen, 'stale database dialog cannot create');
  client.state.db = 'fixture.db';
  responseStatus = 400;
  await client.submitWatchCreate(form, raw);
  assert.equal(document.querySelector('#watch-create').open, true, 'failed creation keeps editable dialog');
  assert.equal(form.dataset.busy, 'false');
  responseStatus = 200;
  const beforeCreate = requests.length;
  const confirms = confirmations;
  await client.submitWatchCreate(form, raw);
  const posted = requests.slice(beforeCreate).filter(request => request.options.method === 'POST');
  assert.equal(posted.length, 1);
  assert.equal(posted[0].url.pathname, '/api/watches');
  assert.deepEqual(JSON.parse(posted[0].options.body), { db: 'fixture.db', source_id: 1, since: new Date(2020, 11, 1, 8, 30).toISOString(), options: { ocr: false, jev: false } });
  assert.equal(confirmations, confirms, 'explicit Create is the only start action, with no model consent');
  assert.equal(document.querySelector('#watch-create').open, false);
  const control = element();
  await client.changeWatchState(watch.id, 'pause', control);
  assert(requests.some(request => request.url.pathname === `/api/watches/${watch.id}/pause`));
  await client.changeWatchState(watch.id, 'resume', control);
  assert(requests.some(request => request.url.pathname === `/api/watches/${watch.id}/resume`));
  const beforeInvalid = requests.length;
  await client.changeWatchState('../jobs', 'pause', control);
  assert.equal(requests.length, beforeInvalid);
  // Paid calls require consent both when creating and when enabling a watch.
  client.openWatchCreate(element());
  confirmed = false;
  const beforePaidCreate = requests.length;
  await client.submitWatchCreate(form, { ...raw, ocr: true, jev: true });
  assert.equal(requests.length, beforePaidCreate, 'declined Jev consent sends no create request');
  confirmed = true;
  await client.submitWatchCreate(form, { ...raw, ocr: true, jev: true });
  const paidCreate = requests.slice(beforePaidCreate).find(request => request.options.method === 'POST');
  assert.deepEqual(JSON.parse(paidCreate.options.body).options, { ocr: true, jev: true });
  const savedOptionItems = fixtures.watches.items;
  const configurable = { ...watch, options: { ocr: false, jev: false }, jev_usage: { classified: 5, limit: 10 } };
  fixtures.watches.items = [configurable]; client.state.watches = fixtures.watches;
  const optionForm = element(); optionForm.dataset = { id: watch.id, db: client.state.db };
  confirmed = false;
  const beforeOption = requests.length;
  await client.submitWatchOptions(optionForm, { ocr: true, jev: true });
  assert.equal(requests.length, beforeOption, 'declining enable consent sends no options request');
  confirmed = true;
  await client.submitWatchOptions(optionForm, { ocr: true, jev: true });
  const optionWrite = requests.slice(beforeOption).find(request => request.options.method === 'POST');
  assert.equal(optionWrite.url.pathname, `/api/watches/${watch.id}/options`);
  assert.deepEqual(JSON.parse(optionWrite.options.body), { db: 'fixture.db', options: { ocr: true, jev: true } });
  configurable.options.jev = true;
  const beforeDisable = confirmations;
  await client.submitWatchOptions(optionForm, { ocr: false, jev: false });
  assert.equal(confirmations, beforeDisable, 'disabling paid calls needs no paid-call confirmation');
  optionForm.dataset.db = 'other.db';
  const beforeStaleOptions = requests.length;
  await client.submitWatchOptions(optionForm, { ocr: true, jev: false });
  assert.equal(requests.length, beforeStaleOptions, 'stale DB cannot change options');
  const optionCard = client.watchCard(configurable, fixtures.watches.now);
  assert(optionCard.includes('name="ocr"') && optionCard.includes('name="jev"'));
  assert(optionCard.includes('5/10') && optionCard.includes('Jev hôm nay (UTC)'));
  const savedOptionBootstrap = client.state.bootstrap, savedOptionMe = client.state.me;
  client.state.bootstrap = { ...savedOptionBootstrap, accounts_enabled: true };
  for (const role of ['viewer', 'reviewer']) {
    client.state.me = { role };
    assert(!client.watchCard(configurable, fixtures.watches.now).includes('data-form="watch-options"'));
    assert.equal(client.formAllowed('watch-options'), false);
    assert.equal(client.formAllowed('watch-budget'), false);
  }
  client.state.bootstrap = savedOptionBootstrap; client.state.me = savedOptionMe;
  fixtures.watches.items = savedOptionItems; client.state.watches = fixtures.watches;
  const savedWatches = fixtures.watches;
  fixtures.watches = { ...savedWatches, items: [watch, { ...watch, id: 'b'.repeat(32), status: 'paused' }] };
  client.state.watches = fixtures.watches;
  let deletePrompt = '';
  const originalConfirm = context.window.confirm;
  context.window.confirm = text => { deletePrompt = text; confirmations += 1; return confirmed; };
  const deleteRequests = () => requests.filter(request => request.options.method === 'POST' && request.url.pathname.endsWith('/delete'));
  const beforeDelete = deleteRequests().length;
  confirmed = false;
  await client.changeWatchState(watch.id, 'delete', control);
  assert.equal(deleteRequests().length, beforeDelete, 'cancelling deletion sends nothing');
  assert(deletePrompt.includes('Tin đã thu thập vẫn được giữ nguyên') && deletePrompt.includes('Không thể khôi phục'), 'confirmation distinguishes watch checkpoints from collected messages');
  confirmed = true;
  client.state.watchActions.add(watch.id);
  await client.changeWatchState(watch.id, 'delete', control);
  assert.equal(deleteRequests().length, beforeDelete, 'busy watch cannot be deleted twice');
  client.state.watchActions.delete(watch.id);
  client.state.watchesDb = 'other.db';
  await client.changeWatchState(watch.id, 'delete', control);
  assert.equal(deleteRequests().length, beforeDelete, 'stale database cache cannot delete a watch');
  client.state.watchesDb = client.state.db;
  const previousError = responseError;
  responseStatus = 409; responseError = 'Lượt đang dừng, hãy thử lại.';
  await assert.rejects(client.changeWatchState(watch.id, 'delete', control), /Lượt đang dừng/);
  assert(client.state.watches.items.some(item => item.id === watch.id), 'failed deletion retains the card for retry');
  assert.equal(control.disabled, false);
  assert(!client.state.watchActions.has(watch.id), 'error releases the action lock');
  responseStatus = 200;
  await client.changeWatchState(watch.id, 'delete', control);
  assert.equal(deleteRequests().at(-1).url.pathname, `/api/watches/${watch.id}/delete`);
  assert.deepEqual(JSON.parse(deleteRequests().at(-1).options.body), { db: 'fixture.db' });
  assert(!client.state.watches.items.some(item => item.id === watch.id), 'success removes only the deleted card');
  assert.equal(client.state.watches.items[0].id, 'b'.repeat(32), 'other watch remains');
  const afterDelete = deleteRequests().length;
  await client.changeWatchState(watch.id, 'delete', control);
  await client.changeWatchState('../jobs', 'delete', control);
  assert.equal(deleteRequests().length, afterDelete, 'missing and malformed watch ids send no delete request');
  context.window.confirm = originalConfirm; responseError = previousError;
  fixtures.watches = savedWatches; client.state.watches = savedWatches;
  client.scheduleWatchPoll();
  assert.equal(timers.get(client.state.watchTimer).delay, 2000);
  document.hidden = true; client.scheduleWatchPoll();
  assert.equal(client.state.watchTimer, null);
  document.hidden = false; client.state.view = 'messages'; client.scheduleWatchPoll();
  assert.equal(client.state.watchTimer, null, 'leaving the tab stops its refresh timer');
  client.stopWatchPoll(); client.state.db = oldDb; client.state.view = oldView; client.state.params = oldParams;
  console.log('PASS longterm watches: saved progress, source/time dialog, create/pause/resume, errors, DB isolation and polling');
}


// Review queue: real render/save/router functions with a deterministic API transport.
{
  const oldFetch = context.fetch, oldView = client.state.view, oldParams = client.state.params;
  const oldHash = location.hash, oldQueue = fixtures.reviews;
  client.state.view = 'reviews'; client.state.db = 'fixture.db';
  client.state.params = new URLSearchParams(); location.hash = '#reviews';
  const review = { status: 'confirmed', reviewer: hostile, created_at: '2026-12-01', note: hostile, label: 'threat', flag: 1 };
  const items = [{ ...message, id: 101, text: hostile + 'x'.repeat(450), has_photo: true }, { ...message, id: 102, review: null }];
  fixtures.reviews = { items, total: 2, offset: 0, all_total: 7, reviews_supported: true, review_stats: { pending: 2, confirmed: 1 } };
  let saved = null;
  context.fetch = async (url, options) => {
    const parsed = new URL(url);
    if (parsed.pathname === '/api/review') {
      saved = JSON.parse(options.body);
      assert.equal(options.headers['X-Dashboard-Token'], 'fixture-dashboard-token');
      fixtures.reviews = { ...fixtures.reviews, items: items.slice(1), total: 1, review_stats: { pending: 1, confirmed: 2 } };
      return { ok: true, status: 200, json: async () => ({ review, review_stats: fixtures.reviews.review_stats, reviews_supported: true }) };
    }
    if (/^\/api\/messages\/\d+$/.test(parsed.pathname)) {
      const id = Number(parsed.pathname.split('/').at(-1));
      return { ok: true, status: 200, json: async () => ({ message: items.find(item => item.id === id), reviews: [review], analyses: [{ score: 80, signals: [{ label: hostile, matched: [hostile] }] }], reviews_supported: fixtures.reviews.reviews_supported }) };
    }
    return oldFetch(url, options);
  };
  client.rememberReviewer('Mai'); assert.equal(client.reviewerName(), 'Mai', 'disabled localStorage is harmless');
  let html = await client.renderReviews();
  for (const text of ['Chờ duyệt', 'Báo nhầm', 'Cần thêm thông tin', 'Chuyển cấp trên', 'Phím tắt', 'Mai', 'Ảnh', '…']) assert(html.includes(text));
  assert(html.includes('data-status="all" aria-pressed="false">Tất cả <span>7</span>'));
  assert(html.includes('&lt;script id=pwn&gt;') && !html.includes('<script id=pwn>'));
  assert.equal(document.querySelector('#review-pending-count').hidden, false);
  assert(client.messageTable([{ ...message, review }]).includes('Xác nhận'));
  fixtures.reviews = { ...fixtures.reviews, items: [], total: 0, review_stats: { pending: 0 } };
  assert((await client.renderReviews()).includes('Không có tin cần duyệt'));
  assert.equal(document.querySelector('#review-pending-count').hidden, true);
  fixtures.reviews = { ...fixtures.reviews, items, reviews_supported: false };
  assert((await client.renderReviews()).includes('Database cần nâng cấp lên v8'));
  await client.openReview(101);
  assert(!document.querySelector('#drawer-content').innerHTML.includes('data-form="review-save"'));
  fixtures.reviews = { ...fixtures.reviews, items, reviews_supported: true, total: 2 };
  await client.renderReviews(); await client.openReview(101);
  html = document.querySelector('#drawer-content').innerHTML;
  assert(html.includes('Lịch sử duyệt') && html.includes('maxlength="2000"') && html.includes('&lt;script id=pwn&gt;') && !html.includes('<script id=pwn>'));
  assert.equal((html.match(/type="radio"/g) || []).length, 5);
  const reviewError = element(), saveButton = element(), reviewFormNode = element();
  reviewFormNode.querySelector = selector => selector === '[data-form-error]' ? reviewError : selector === 'button[type="submit"]' ? saveButton : null;
  const raw = { status: 'confirmed', label: 'threat', flag: '0', note: 'Đã đối chiếu', reviewer: '' };
  await client.saveReview(reviewFormNode, raw);
  assert.equal(saved, null); assert(reviewError.textContent.includes('Người duyệt'));
  const radio = element();
  reviewFormNode.querySelector = selector => selector.startsWith('input[name="status"]') ? radio : selector === '[data-form-error]' ? reviewError : saveButton;
  nodes.set('#review-form', reviewFormNode);
  let submitRequests = 0; reviewFormNode.requestSubmit = () => { submitRequests += 1; };
  // Dispatch through the handler actually registered by bindShell.
  document.dispatchEvent = async event => listeners.get(event.type)?.(event);
  const dispatchKeydown = async (key, target = element(), extra = {}) => {
    let prevented = false;
    await document.dispatchEvent({ type: 'keydown', key, target, preventDefault() { prevented = true; }, ...extra });
    return prevented;
  };
  await dispatchKeydown('2'); assert.equal(radio.checked, true);
  await dispatchKeydown('f'); assert.equal(document.querySelector('#review-flag').value, '1');
  await dispatchKeydown('n'); assert.equal(document.querySelector('#review-flag').value, '0');
  await dispatchKeydown('s'); assert.equal(submitRequests, 1);
  const input = element(); input.closest = () => input;
  await dispatchKeydown('s', input); await dispatchKeydown('s', element(), { ctrlKey: true });
  assert.equal(submitRequests, 1, 'typing and modified shortcuts are ignored');
  await dispatchKeydown('Escape'); assert.equal(document.querySelector('#drawer').open, false);
  client.state.reviewSelected = 101;
  await dispatchKeydown('j'); assert.equal(client.state.reviewSelected, 102);
  await dispatchKeydown('k'); assert.equal(client.state.reviewSelected, 101);
  await dispatchKeydown('Enter'); assert.equal(client.state.reviewPanel.id, 101);
  await client.saveReview(reviewFormNode, { ...raw, reviewer: ' Mai ' });
  assert.deepEqual(saved, { db: 'fixture.db', message_id: 101, status: 'confirmed', label: 'threat', flag: false, note: 'Đã đối chiếu', reviewer: 'Mai' });
  assert.equal(client.state.reviewPanel.id, 102, 'save opens the next pending message');
  assert.equal(document.querySelector('#review-pending-count').textContent, '1');
  assert.equal(saveButton.disabled, false);
  const fxSavedToast = nodes.get('#toast').children.find(node => node.children.some(child => child.className === 'fx-toast-message' && child.textContent === 'Đã lưu lượt duyệt.'));
  const fxUndo = fxSavedToast.children.find(child => child.className === 'fx-toast-action');
  assert.equal(fxUndo.textContent, 'Sửa lại');
  fxUndo.dispatchEvent({ type: 'click' });
  assert.equal(client.state.reviewSelected, 101, 'toast calls openReview with the saved message ID');
  for (let fxTick = 0; fxTick < 20; fxTick++) await Promise.resolve();
  assert.equal(client.state.reviewPanel.id, 101, 'toast reopens the saved review form');
  context.fetch = oldFetch; fixtures.reviews = oldQueue; client.state.view = oldView; client.state.params = oldParams; location.hash = oldHash;
  console.log('PASS review queue: populated/empty/unsupported, escaping, reviewer validation, registered keydown dispatch, CSRF/body, counts and auto-advance');
}


// Account UI contracts: every role, DOM permissions, identity, administration and logout.
const beforeAccounts = client.state.bootstrap;
client.state.bootstrap = { ...beforeAccounts, accounts_enabled: true };
for (const role of ['viewer', 'reviewer', 'admin']) {
  client.state.me = { username: hostile, role };
  assert.equal(client.canAdmin(), role === 'admin');
  assert.equal(client.canReview(), role !== 'viewer');
  assert.equal(client.alertSettingsPanel({}).includes('data-form="alerts"'), role === 'admin');
  for (const action of ['alert-test', 'delete-message', 'delete-source', 'watch-create', 'watch-pause', 'watch-resume', 'watch-delete', 'backup', 'batch-classify', 'collect', 'cancel-job']) assert.equal(client.actionAllowed(action), role === 'admin', action);
  for (const kind of ['alerts', 'settings', 'vision', 'telegram-api', 'collect', 'image_analyze', 'lookup', 'watch-create']) assert.equal(client.formAllowed(kind), role === 'admin', kind);
  assert.equal(client.formAllowed('review-save'), role !== 'viewer');
  assert(client.formAllowed('messages-filter'));
  const actionNode = { dataset: { action: 'delete-message' } };
  const input = {};
  const form = { dataset: { form: 'settings' }, querySelectorAll: () => [input] };
  client.applyPermissions({ querySelectorAll: selector => selector === '[data-action]' ? [actionNode] : [form] });
  assert.equal(Boolean(actionNode.hidden), role !== 'admin');
  assert.equal(Boolean(input.disabled), role !== 'admin');
  const review = client.reviewForm({ message: {}, reviews_supported: true });
  assert(!review.includes('name="reviewer"'));
  assert(!review.includes('<script id=pwn>'));
  if (role !== 'viewer') assert(review.includes('&lt;script'));
  client.renderIdentity();
  const footer = document.querySelector('#account-footer');
  assert.equal(footer.hidden, false);
  assert(footer.innerHTML.includes('Đăng xuất'));
  assert(!footer.innerHTML.includes('<script id=pwn>'));
  if (role !== 'admin') assert.equal(await client.adminSection(), '');
}
fixtures.users = { items: [{ id: 1, username: hostile, role: 'admin', disabled: 0 }, { id: 2, username: 'disabled', role: 'viewer', disabled: 1 }] };
fixtures.audit = { items: Array.from({ length: 21 }, (_, id) => ({ id, at: '2026-12-08T00:00:00Z', username: hostile, role: 'admin', action: hostile, target: hostile, client: hostile })) };
client.state.me = { username: 'admin', role: 'admin' };
client.state.auditFilter = { username: 'admin', action: 'login_ok', offset: 20 };
const adminHtml = await client.adminSection();
assert(adminHtml.includes('Quản trị tài khoản') && adminHtml.includes('Nhật ký kiểm toán'));
assert(adminHtml.includes('data-form="user-role"') && adminHtml.includes('data-form="user-add"'));
assert(adminHtml.includes('data-operation="disable"') && adminHtml.includes('data-operation="enable"'));
assert(!adminHtml.includes('<script id=pwn>'));
assert.equal((adminHtml.match(/<tr>/g) || []).length, 24, 'audit shows only 20 events plus two users and the table headers');
const auditRequest = requests.findLast(req => req.url.pathname === '/api/audit');
assert.equal(auditRequest.url.searchParams.get('username'), 'admin');
assert.equal(auditRequest.url.searchParams.get('action'), 'login_ok');
assert.equal(auditRequest.url.searchParams.get('offset'), '20');
assert.equal(auditRequest.url.searchParams.has('db'), false);
client.openPasswordDialog('1');
const passwordDialog = document.querySelector('#account-password');
assert(passwordDialog.open);
assert.equal((passwordDialog.innerHTML.match(/minlength="10"/g) || []).length, 2);
assert(!passwordDialog.innerHTML.includes('onclick'));
const passwordForm = element(); passwordForm.dataset = { form: 'user-password', id: '1' };
const beforeInvalidPassword = requests.length;
await client.accountForm(passwordForm, { password: 'short', confirm: 'short' });
await client.accountForm(passwordForm, { password: 'long-password', confirm: 'different-password' });
assert.equal(requests.length, beforeInvalidPassword);
let reloaded = false; location.reload = () => { reloaded = true; };
await client.logout();
const logoutRequest = requests.at(-1);
assert.equal(logoutRequest.url.pathname, '/logout');
assert.equal(logoutRequest.options.method, 'POST');
assert.equal(logoutRequest.options.headers['X-Dashboard-Token'], client.state.bootstrap.token);
assert(reloaded);
// The authenticated review ignores a forged free-text reviewer and sends no reviewer key.
const accountFetch = context.fetch;
let authenticatedReview = null;
context.fetch = async (url, options) => {
  if (new URL(url).pathname === '/api/review') {
    authenticatedReview = JSON.parse(options.body);
    client.state.reviewPanel = null;
    return { ok: true, status: 200, json: async () => ({}) };
  }
  return accountFetch(url, options);
};
client.state.me = { username: 'reviewer', role: 'reviewer' };
client.state.reviewPanel = { id: 101, db: client.state.db, supported: true };
await client.saveReview(element(), { status: 'confirmed', reviewer: 'forged', note: '', label: '', flag: '' });
assert(authenticatedReview);
assert.equal(Object.hasOwn(authenticatedReview, 'reviewer'), false);
client.state.me = { username: 'viewer', role: 'viewer' };
authenticatedReview = null;
client.state.reviewPanel = { id: 101, db: client.state.db, supported: true };
await client.saveReview(element(), { status: 'confirmed', reviewer: 'forged' });
assert.equal(authenticatedReview, null, 'viewer cannot save from a stale review form');
context.fetch = accountFetch;
client.state.bootstrap = beforeAccounts;
assert((await client.adminSection()).includes('python3 main.py users add admin --role admin'));
client.renderIdentity(); assert(document.querySelector('#account-footer').hidden);
console.log('PASS account roles, login identity, admin users/audit, password validation and CSRF logout');

console.log('All dashboard client contract tests passed.');

// Telegram state is shared by list, review cards and detail; history stays escaped.
{
  const saved = fixtures.messages;
  const params = client.state.params;
  const edited = { ...message, edited_at: '2026-12-08T01:00:00Z', deleted_at: '2026-12-08T02:00:00Z', versions_count: 2,
    review: { status: 'confirmed', reviewer: hostile, stale: true } };
  const badges = client.telegramBadges(edited);
  assert(badges.includes('Đã bị xoá trên Telegram') && badges.includes('badge danger'));
  assert(badges.includes('Đã sửa · 2 bản trước') && badges.includes('data-action="message"'));
  assert(!client.telegramBadges({ id: 1 }));
  assert(client.messageTable([edited]).includes('Nội dung đã thay đổi sau khi duyệt'));
  const versions = client.messageVersions({ message: edited, versions: [{ captured_at: '2026-12-08', text: hostile }] });
  assert(versions.includes('message-versions') && versions.includes(' open'));
  assert(versions.includes('&lt;') && !versions.includes('<script>'));
  const cards = client.reviewCards([edited]);
  assert(cards.includes('Đã bị xoá trên Telegram') && cards.includes('Đã sửa'));
  assert(cards.includes('Nội dung đã thay đổi sau khi duyệt'));
  fixtures.messages = { ...saved, items: [edited] };
  client.state.params = new URLSearchParams('telegram_status=deleted');
  const html = await client.renderMessages();
  assert(html.includes('Trạng thái trên Telegram'));
  assert(html.includes('value="deleted" selected'));
  const before = requests.length;
  await client.selectAllMessages();
  assert(requests.slice(before).some(request => request.url.searchParams.get('telegram_status') === 'deleted'));
  fixtures.messages = saved;
  client.state.params = params;
}
console.log('PASS Telegram edit/delete badges, escaped versions, stale reviews and status-filter selection');

// Cases use the existing drawers and permission system; every private field is escaped.
{
  const savedFetch = context.fetch;
  const savedBootstrap = client.state.bootstrap;
  const savedView = client.state.view, savedParams = client.state.params;
  const detail = { id: 1, title: hostile, description: hostile, status: 'in_progress', created_by: hostile,
    created_at: '2026-12-08T01:00:00Z', items: [
      { id: 5, message_row_id: 101, message_id: '17', source_title: hostile, note: hostile,
        edited_at: '2026-12-08', deleted_at: '2026-12-08' },
      { id: 6, removed_message_id: hostile, message_row_id: null, entity_id: null },
    ], events: [{ action: 'note_added', actor: hostile, at: '2026-12-08', detail: { body: hostile } },
      { action: 'item_source_deleted', actor: 'system', at: '2026-12-08', detail: { item_id: 6 } }] };
  const caseRequests = [];
  const digest = 'a'.repeat(64), download = '/api/cases/download/case-1-20261208T010203123456Z.zip';
  context.fetch = async (url, options) => {
    const path = new URL(url).pathname;
    if (!path.startsWith('/api/cases')) return savedFetch(url, options);
    caseRequests.push({ url: new URL(url), options, body: options.body ? JSON.parse(options.body) : null });
    const payload = options.method === 'POST' ? path.endsWith('/export') ? { sha256: digest, download_url: download } : { id: 2 }
      : path === '/api/cases' ? { items: [{ ...detail, item_count: 2 }] } : detail;
    return { ok: true, status: 200, json: async () => payload };
  };
  client.state.bootstrap = { ...savedBootstrap, accounts_enabled: true };
  client.state.me = { username: 'reviewer', role: 'reviewer' };
  client.state.view = 'cases'; client.state.params = new URLSearchParams('status=in_progress');
  const casesList = await client.renderCases();
  assert(casesList.includes('Hồ sơ vụ việc') && casesList.includes('Tạo hồ sơ'));
  assert(casesList.includes('value="in_progress" selected'));
  assert(!casesList.includes(hostile) && casesList.includes('&lt;'));
  assert.equal(caseRequests.at(-1).url.searchParams.get('status'), 'in_progress');
  client.state.params = new URLSearchParams('id=1');
  const casesDetail = await client.renderCases();
  assert(casesDetail.includes('Xuất gói bằng chứng') && !casesDetail.includes('Lịch sử hồ sơ'));
  assert(casesDetail.includes('id="cases-tab-info"') && casesDetail.includes('id="cases-tab-items"') && casesDetail.includes('id="cases-tab-notes"'));
  assert(casesDetail.includes('Đã chỉnh sửa') && casesDetail.includes('Đã bị xóa trên Telegram'));
  assert(casesDetail.includes('Dữ liệu gốc đã xóa'));
  assert(!casesDetail.includes(hostile));
  client.state.me = { username: 'viewer', role: 'viewer' };
  const viewerDetail = await client.renderCases();
  assert(!viewerDetail.includes('data-form="case-note"'));
  assert(!viewerDetail.includes('data-action="case-export"'));
  assert(!client.actionAllowed('case-pick') && !client.formAllowed('case-new'));
  assert(client.actionAllowed('case-open') && client.formAllowed('cases-filter'));
  const beforeViewer = caseRequests.length;
  await client.caseAction('case-export', { dataset: { id: '1' } });
  assert.equal(caseRequests.length, beforeViewer);
  client.state.me = { username: 'reviewer', role: 'reviewer' };
  const target = element(); target.dataset.id = '1';
  await client.caseAction('case-export', target);
  assert(document.querySelector('#case-export-result').innerHTML.includes(digest));
  assert(document.querySelector('#case-export-result').innerHTML.includes(download));
  assert.equal(caseRequests.at(-1).options.headers['X-Dashboard-Token'], client.state.bootstrap.token);
  assert.equal(caseRequests.at(-1).body.db, client.state.db);
  const picker = element(); picker.dataset = { id: '101' };
  await client.caseAction('case-pick', picker);
  assert(document.querySelector('#drawer').open);
  assert(document.querySelector('#drawer-content').innerHTML.includes('Tạo hồ sơ mới'));
  assert(!document.querySelector('#drawer-content').innerHTML.includes(hostile));
  const form = element(); form.dataset = { form: 'case-pick', messageId: '101', db: client.state.db };
  await client.caseForm(form, { title: 'new case', case_id: '', note: hostile });
  const writes = caseRequests.filter(request => request.options.method === 'POST');
  assert.equal(writes.at(-2).url.pathname, '/api/cases');
  assert.equal(writes.at(-1).url.pathname, '/api/cases/2/add-item');
  assert.equal(writes.at(-1).body.message_row_id, 101);
  assert.equal(writes.at(-1).body.note, hostile);
  assert.equal(Object.hasOwn(writes.at(-1).body, 'actor'), false);
  assert.equal(location.hash, '#cases?id=2');
  const stale = element(); stale.dataset = { form: 'case-new', db: 'other.sqlite3' };
  const beforeStale = caseRequests.length;
  await client.caseForm(stale, { title: 'stale' });
  assert.equal(caseRequests.length, beforeStale);
  // Delete: admin only, confirmed, scoped to the current DB; reviewers never see or send it.
  client.state.params = new URLSearchParams('');
  assert(!(await client.renderCases()).includes('data-action="case-delete"'));
  assert(!client.actionAllowed('case-delete'));
  const reviewerDelete = element(); reviewerDelete.dataset = { id: '1', title: 'x', count: '2', db: client.state.db };
  const beforeReviewerDelete = caseRequests.length;
  await client.caseAction('case-delete', reviewerDelete);
  assert.equal(caseRequests.length, beforeReviewerDelete);
  client.state.me = { username: 'admin', role: 'admin' };
  const adminList = await client.renderCases();
  assert(adminList.includes('data-action="case-delete"') && adminList.includes('btn--danger') && adminList.includes('data-count="2"'));
  assert(!adminList.includes(hostile));
  client.state.params = new URLSearchParams('id=1');
  assert((await client.renderCases()).includes('Xóa hồ sơ'));
  client.state.params = new URLSearchParams('');
  const del = element(); del.dataset = { id: '1', title: hostile, count: '2', db: client.state.db };
  confirmed = false;
  const beforeCancel = caseRequests.length, beforeAsk = confirmations;
  await client.caseAction('case-delete', del);
  assert.equal(confirmations, beforeAsk + 1);
  assert.equal(caseRequests.length, beforeCancel, 'cancelled confirm sends nothing');
  confirmed = true;
  const otherDb = element(); otherDb.dataset = { id: '1', title: 'x', count: '0', db: 'other.sqlite3' };
  await client.caseAction('case-delete', otherDb);
  assert.equal(caseRequests.length, beforeCancel, 'stale DB target sends nothing');
  await client.caseAction('case-delete', del);
  const deleteWrite = caseRequests.at(-2);
  assert.equal(deleteWrite.options.method, 'POST');
  assert.equal(deleteWrite.url.pathname, '/api/cases/1/delete');
  assert.deepEqual(Object.keys(deleteWrite.body), ['db']);
  console.log('PASS case delete is admin-only, confirmed, DB-scoped and escaped');
  context.fetch = savedFetch;
  client.state.bootstrap = savedBootstrap; client.state.view = savedView; client.state.params = savedParams;
}
console.log('PASS cases list/detail, escaped notes/tombstones, status filters, reviewer roles, export SHA256/download, picker creation and stale database forms');


// Source propagation: both views, hostile evidence, viewer access, and batch case adds.
client.state.bootstrap = { ...fixtures.bootstrap, accounts_enabled: true };
client.state.me = { role: 'viewer', username: 'reader' };
client.state.db = 'fixture.db';
client.state.view = 'spread';
client.state.params = new URLSearchParams({ since: '2026-12-01', until: '2026-12-03T23:59:59.999Z' });
const cluster = {
  id: 1, representative_text: hostile + ' content '.repeat(100), source_count: 2, message_count: 2,
  sources: [{ id: 1, label: hostile }, { id: 2, label: 'Second source' }],
  first_appearance: { source: { id: 1, label: hostile }, posted_at: '2026-12-01T00:00:00Z' },
  time_to_spread_minutes: 90, flagged_count: 1, max_heuristic_score: 80,
  timeline: [{ source: { id: 1, label: hostile }, posted_at: '2026-12-01T00:00:00Z', message_id: '11', message_row_id: 1 },
    { source: { id: 2, label: 'Second source' }, posted_at: '2026-12-01T01:30:00Z', message_id: '12', message_row_id: 2 }],
};
const spreadGraph = { supported: true, nodes: [{ id: 'a', label: hostile }, { id: 'b', label: 'Second source' }], edges: [
  { origin: 'a', target: 'b', count: 2, flagged_share: .5, first_at: '2026-12-01', last_at: '2026-12-02' },
  { origin: 'b', target: 'a', count: 7, flagged_share: 0, first_at: '2026-12-01', last_at: '2026-12-02' },
] };
fixtures.spread = { ...spreadGraph, clusters: [cluster] };
fixtures.cases = { items: [{ id: 1, title: 'Existing case' }] };
let spreadHtml = await client.renderSpread();
assert(spreadHtml.includes('data-action="spread-cluster"') && spreadHtml.includes('2 nguồn'), 'cluster cards expose timelines and source counts');
assert(spreadHtml.includes('value="2026-12-03"'), 'inclusive end date remains valid in the date input');
assert(!spreadHtml.includes(hostile) && spreadHtml.includes('&lt;script'), 'cluster evidence and chips are escaped');
assert(!spreadHtml.includes(' content '.repeat(100)), 'representative card text is truncated');
assert(spreadHtml.includes('class="muted"') && spreadHtml.includes('chưa chứng minh phối hợp'), 'essential limitations remain visible');
assert(client.formAllowed('spread-filter'), 'viewer can use propagation filters');
assert(shell.includes('data-view="spread"') && shell.includes('Lan truyền'), 'propagation navigation is registered');
assert(!client.spreadTimeline(cluster).includes('data-action="case-pick"'), 'viewer has message details but no batch case action');
await client.spreadAction('spread-cluster', { dataset: { id: '1' } });
assert(nodes.get('#drawer-content').innerHTML.includes('data-action="message"'), 'timeline links open each saved message detail');
assert(!nodes.get('#drawer-content').innerHTML.includes(hostile), 'timeline evidence is escaped');
client.state.params.set('view', 'graph');
spreadHtml = await client.renderSpread();
assert(spreadHtml.includes('<svg') && spreadHtml.includes('marker-end="url(#spread-arrow)"'), 'graph renders directed SVG without external dependencies');
assert(spreadHtml.includes('<caption>') && spreadHtml.includes('data-action="spread-sort"'), 'graph has a sortable accessible table');
assert(!spreadHtml.includes(hostile), 'graph titles and fallback labels are escaped');
await client.spreadAction('spread-sort', { dataset: { key: 'count' } });
const ascendingGraph = nodes.get('#spread-table-results').innerHTML;
assert(ascendingGraph.includes('aria-sort="ascending"') && ascendingGraph.indexOf('<td>2</td>') < ascendingGraph.indexOf('<td>7</td>'), 'edge table sorts by count');
const manyNodes = Array.from({ length: 55 }, (_, i) => ({ id: String(i), label: `Source ${i}` }));
const largeGraph = client.graphMarkup({ nodes: manyNodes, edges: manyNodes.slice(1).map(n => ({ origin: '0', target: n.id, count: 1, flagged_share: 0 })) });
assert.equal((largeGraph.match(/<circle /g) || []).length, 41, 'SVG contains only the nodes on the 40 heaviest edges');
assert(largeGraph.includes('Hiển thị 40/54 cạnh nhiều nhất; bảng bên dưới có đủ.') && (largeGraph.match(/<tr>/g) || []).length === 55, 'edge cap note accompanies the complete table');

// Shared operator leads remain plain text and open only local sample messages.
{
  const previousSpread = fixtures.spread;
  const source = { id: 1, label: hostile, username: 'one', in_about: true, posts: 3, sample_message_ids: [42, 43] };
  fixtures.spread = {
    supported: true, coverage: { sources: 3, with_about: 2 },
    clusters: [{ sources: [source, { id: 2, label: 'Hai' }], contacts: [hostile, '@helperbot'] }],
    contacts: [
      { kind: 'bot', display: hostile, strength: hostile, common: true, target_source: source, sources: [source, { label: 'Hai', posts: 1 }] },
      { kind: 'invite', display: 't.me/+TOKEN', strength: 2, sources: [source] },
      { kind: 'phone', display: 't.me/+12345', strength: 2, sources: [source] },
    ],
  };
  client.state.params = new URLSearchParams({ view: 'operators', since: '2026-12-01', until: '2026-12-03T23:59:59.999Z', min_sources: '3', limit: '70' });
  let html = await client.renderSpread();
  assert(html.includes('Chung người vận hành') && html.includes('Nhóm nguồn có thể chung người vận hành') && html.includes('2 nguồn'));
  assert(html.includes('Liên hệ dùng chung') && html.includes('class="data-table"') && html.includes('Qua: '));
  assert(!html.includes(hostile) && html.includes('&lt;script'), 'all source, contact and strength evidence is escaped');
  assert(html.includes('Đã có giới thiệu của 2/3 nguồn. Thu thập lại nguồn để lấy giới thiệu còn thiếu.'));
  assert(html.includes('Phổ biến') && html.includes('Xuất hiện ở nhiều nguồn — có thể chỉ là kênh/bot lớn'));
  assert(html.includes('Bot') && html.includes('Link mời') && html.includes('Số điện thoại'));
  assert(html.includes('cũng là nguồn đã thu thập') && html.includes('· giới thiệu') && html.includes('· 3 bài'));
  assert(html.includes('data-action="message" data-id="42"') && !html.includes('data-id="43"'));
  assert(!/<a[^>]+href="[^" ]*(?:t\.me|helperbot)/.test(html), 'contact handles are never links');
  assert(/name="include_posts"[^>]*checked/.test(html), 'post contacts are checked by default');
  assert(client.spreadFilters('search').includes('value="operators"'), 'the search-only filter also offers operators');
  const form = element(); form.dataset.form = 'spread-filter';
  form.querySelector = selector => selector === '[name="include_posts"]' ? { checked: false } : null;
  await client.spreadForm(form, { view: 'operators', since: '2026-12-01', until: '2026-12-03', min_sources: '3', limit: '70' });
  await client.loadView(); // Simulate the browser's hashchange event.
  assert.equal(client.state.params.get('include_posts'), '0');
  const request = requests.findLast(r => r.url.pathname === '/api/spread/operators');
  assert.equal(request.url.searchParams.get('include_posts'), '0', 'unchecked explicitly sends zero to API');
  assert.equal(request.url.searchParams.get('since'), '2026-12-01');
  assert.equal(request.url.searchParams.get('until'), '2026-12-03T23:59:59.999Z');
  assert.equal(request.url.searchParams.get('min_sources'), '3');
  assert.equal(request.url.searchParams.get('limit'), '70');
  html = await client.renderSpread();
  assert(!/name="include_posts"[^>]*checked/.test(html), 'unchecked survives navigation');
  form.querySelector = () => ({ checked: true });
  await client.spreadForm(form, { view: 'operators' });
  await client.loadView();
  assert.equal(requests.findLast(r => r.url.pathname === '/api/spread/operators').url.searchParams.get('include_posts'), '1');
  fixtures.spread = { supported: true, coverage: { sources: 2, with_about: 2 }, contacts: [], clusters: [] };
  html = await client.renderSpread();
  assert(html.includes('Chưa thấy liên hệ dùng chung') && html.includes('Cần phần giới thiệu hoặc bài tự đăng của ít nhất hai nguồn có cùng liên hệ.'));
  assert(!html.includes('Thu thập lại nguồn để lấy giới thiệu còn thiếu.'));
  fixtures.spread = { supported: false };
  assert((await client.renderSpread()).includes('Database chưa hỗ trợ lan truyền'));
  fixtures.spread = previousSpread;
  client.state.params = new URLSearchParams({ view: 'graph' });
  await client.renderSpread();
}
console.log('PASS operators clusters, contacts, hostile text, post checkbox and empty state');

// FX4: pure layout, real dimensions, interaction and cleanup without browser-only APIs.
const layoutFixture = {
  nodes: ['root', 'a', 'z', 'm', 'n', 'end'].map(id => ({ id, label: id + ' nhãn rất dài để rút gọn' })),
  edges: [['root', 'a'], ['root', 'z'], ['a', 'n'], ['z', 'm'], ['root', 'end'], ['m', 'end']].map(([origin, target], i) => ({ origin, target, count: i + 1 })),
};
const layoutBefore = JSON.stringify(layoutFixture);
const layered = client.spreadGraphLayout(layoutFixture, 390, 330);
assert.equal(JSON.stringify(layoutFixture), layoutBefore, 'layout does not mutate API data');
assert.equal(JSON.stringify(layered), JSON.stringify(client.spreadGraphLayout(layoutFixture, 390, 330)), 'layout is deterministic');
assert.equal(JSON.stringify(layered.layers), JSON.stringify([['root'], ['a', 'z'], ['n', 'm'], ['end']]), 'longest paths determine layers and predecessor barycentres reduce crossings');
for (const node of layered.nodes) {
  assert(node.radius >= 6 && node.radius <= 16 && node.x - node.radius >= 0 && node.x + node.radius <= layered.width && node.y - node.radius >= 0 && node.y + node.radius <= layered.height, 'nodes fit the scrollable graph box');
  assert(Array.from(node.shortLabel).length === Math.floor(node.labelWidth / 6.6) && node.shortLabel.endsWith('…'), 'long labels truncate to their column width, including the ellipsis');
}
assert.equal(client.spreadGraphLayout(layoutFixture, 800, 50).height, 320, 'height has a 320px minimum');
assert.equal(client.spreadGraphLayout(layoutFixture, 800, 900).height, 420, 'height has a 420px maximum');

// FX5: real-size columns, labels underneath, and crowded layers split without losing ranks.
const starTargets = Array.from({ length: 30 }, (_, i) => `target-${String(i).padStart(2, '0')}`);
const starData = {
  nodes: ['root', ...starTargets].map(id => ({ id, label: id + ' long source name '.repeat(8) })),
  edges: starTargets.map(target => ({ origin: 'root', target, count: 1 })),
};
const chainData = {
  nodes: Array.from({ length: 8 }, (_, i) => ({ id: String(i), label: 'Long chain label '.repeat(8) })),
  edges: Array.from({ length: 7 }, (_, i) => ({ origin: String(i), target: String(i + 1), count: 1 })),
};
const loopData = {
  nodes: starData.nodes,
  edges: starData.nodes.map(node => ({ origin: node.id, target: node.id, count: 1 })),
};
for (const data of [layoutFixture, starData, chainData, loopData]) {
  for (const width of [390, 800, 1600]) {
    for (const height of [320, 360, 420]) {
      const layout = client.spreadGraphLayout(data, width, height);
      const columnXs = [...new Set(layout.nodes.map(node => node.x))].sort((a, b) => a - b);
      const gap = columnXs.length > 1 ? columnXs[1] - columnXs[0] : 232;
      const svg = client.spreadGraphSvg(layout);
      assert(gap >= 120, 'columns keep at least 120px between centres');
      assert.equal(layout.width, Math.max(width, (columnXs.length - 1) * 120 + 140), 'layout grows with the physical column count');
      assert.equal(JSON.stringify(layout), JSON.stringify(client.spreadGraphLayout(data, width, height)), 'split-column layouts stay deterministic');
      for (const [i, node] of layout.nodes.entries()) {
        assert(node.labelWidth <= gap - 12 + 1e-9 && node.labelWidth <= 220, 'label width reserves the gap between adjacent columns');
        assert(Math.abs(node.labelWidth - Math.min(220, gap - 12)) < 1e-9, 'labels use the full permitted column width');
        assert(node.x - node.labelWidth / 2 >= 6 - 1e-9 && node.x + node.labelWidth / 2 <= layout.width - 6 + 1e-9, 'centred labels in the outer columns stay inside the SVG');
        assert(node.y - node.radius >= 0 && node.y + node.radius + 13 <= height, 'nodes and label baselines stay inside the SVG');
        assert(svg.includes(`<text x="${node.x}" y="${node.y + node.radius + 13}" text-anchor="middle" data-label-width="${node.labelWidth}">`), 'labels sit centred below their nodes');
        for (const other of layout.nodes.slice(i + 1)) assert(Math.hypot(node.x - other.x, node.y - other.y) >= 2 * 16 + 4, 'node centres have at least 36px clearance');
        const column = layout.nodes.filter(item => item.x === node.x).sort((a, b) => a.y - b.y);
        const row = column.indexOf(node);
        assert.equal(node.y, 24 + (row + .5) * (height - 58) / column.length, 'rows are centred between the top and bottom label padding');
      }
      if (data === starData) {
        const targets = layout.nodes.filter(node => node.layer === 1);
        const targetXs = [...new Set(targets.map(node => node.x))];
        const perColumn = Math.max(1, Math.floor((height - 58) / 46));
        assert(targetXs.length >= 2, 'a 30-target star has multiple target sub-columns');
        assert.equal(targetXs.length, Math.ceil(30 / perColumn), 'crowded layers split into the required number of sub-columns');
        assert.equal(JSON.stringify(targets.map(node => node.x)), JSON.stringify(targets.map((_, i) => targetXs[Math.floor(i / perColumn)])), 'sorted layer order maps consecutively into sub-columns');
      }
      if (data === loopData) {
        for (const path of svg.matchAll(/d="M (-?[\d.]+) (-?[\d.]+) C (-?[\d.]+) (-?[\d.]+) (-?[\d.]+) (-?[\d.]+) (-?[\d.]+) (-?[\d.]+)"/g)) {
          const points = path.slice(1).map(Number);
          assert(points.every((value, i) => value >= 0 && value <= (i % 2 ? height : layout.width)), 'self-loop endpoints and controls stay inside the SVG');
        }
        assert.equal((svg.match(/ C /g) || []).length, loopData.edges.length, 'each self-loop keeps its arc above the node');
      }
    }
  }
}
const chainLayout = client.spreadGraphLayout(chainData, 390);
assert(chainLayout.width >= 7 * 120 + 140, 'an eight-layer phone graph scrolls across at least 980px');
assert(client.spreadGraphSvg(chainLayout).includes(`width="${chainLayout.width}"`), 'SVG markup retains the scrollable layout width');
assert(client.graphMarkup(chainData).includes('id="spread-network" class="spread-network"'), 'markup wraps the graph in its own scroll container');
const networkRule = styles.match(/^\.spread-network \{([^}]+)\}/m)?.[1] || '';
assert(networkRule.includes('overflow-x: auto') && networkRule.includes('overflow-y: hidden') && networkRule.includes('max-width: 100%') && networkRule.includes('min-width: 0'), 'horizontal overflow stays within the graph container');
const graphRule = styles.match(/^\.spread-graph \{([^}]+)\}/m)?.[1] || '';
assert(graphRule.includes('max-width: none') && !graphRule.includes('width: 100%'), 'CSS preserves SVG pixel width instead of shrinking columns');
assert(networkRule.includes('clamp(320px, 42vw, 420px)'), 'visible graph height remains bounded');
assert(/\.spread-network-edge \{[^}]*opacity: \.8;/.test(styles) && styles.includes('.spread-network-edge.is-hot { opacity: 1; }'), 'edges have the required baseline and highlighted opacity');
assert(styles.includes('.spread-network.is-dimmed :is(.spread-network-edge, .spread-network-node):not(.is-hot) { opacity: .15; }'), 'highlighting retains the existing dimming rule');
const rankedStar = client.spreadGraphLayout({
  nodes: [...starData.nodes, { id: 'a-child', label: 'A' }, { id: 'z-child', label: 'Z' }],
  edges: [...starData.edges, { origin: 'target-05', target: 'z-child', count: 1 }, { origin: 'target-06', target: 'a-child', count: 1 }],
});
assert.equal(JSON.stringify(rankedStar.layers[2]), JSON.stringify(['z-child', 'a-child']), 'next-layer barycentres use whole-layer ranks across a sub-column boundary');
const singleColumn = client.spreadGraphLayout({ nodes: [{ id: 'solo', label: 'Wide label '.repeat(30) }], edges: [{ origin: 'solo', target: 'solo', count: 1 }] });
assert.equal(singleColumn.nodes[0].labelWidth, 220, 'single-column labels use a 220px maximum');
assert.equal(Array.from(singleColumn.nodes[0].shortLabel).length, Math.floor(220 / 6.6), 'single-column truncation uses the same character estimate');
const pairLayout = client.spreadGraphLayout({ nodes: ['a', 'b'].map(id => ({ id, label: 'Kênh có tên rất dài '.repeat(6) })), edges: [{ origin: 'a', target: 'b', count: 3 }] }, 1064, 420);
assert.equal(JSON.stringify([...new Set(pairLayout.nodes.map(node => node.x))].sort((a, b) => a - b)), JSON.stringify([116, 948]), 'a wide two-column graph keeps half a 220px label inside each edge');
console.log('PASS FX5 column spacing, centred labels, star sub-columns, bounded loops and horizontal scrolling');
const cycleData = { nodes: ['a', 'b', 'c', 'd'].map(id => ({ id, label: id })), edges: [
  { origin: 'a', target: 'b', count: 1 }, { origin: 'b', target: 'c', count: 1 }, { origin: 'c', target: 'a', count: 1 }, { origin: 'd', target: 'd', count: 1 },
] };
const cycleLayout = client.spreadGraphLayout(cycleData);
assert.equal(JSON.stringify(cycleLayout.layers), JSON.stringify([['a', 'd'], ['b'], ['c']]), 'cycle back edges are broken by lexical visit order; self loops terminate');
assert.equal(cycleLayout.edges.length, 4, 'cycle breaking only affects layout, all cycle edges are still drawn');
assert(!client.spreadGraphSvg(cycleLayout).includes('NaN'), 'cycle and self-loop geometry is finite');
assert.equal(JSON.stringify(cycleLayout), JSON.stringify(client.spreadGraphLayout({ nodes: [...cycleData.nodes].reverse(), edges: [...cycleData.edges].reverse() })), 'input ordering does not change cycle handling');
const cappedData = { nodes: manyNodes, edges: manyNodes.slice(1).map((node, i) => ({ origin: '0', target: node.id, count: i + 1 })) };
const cappedLayout = client.spreadGraphLayout(cappedData);
assert.equal(cappedLayout.edges.length, 40, 'only 40 edges enter the layout');
assert.equal(Math.min(...cappedLayout.edges.map(edge => edge.count)), 15, 'cap keeps the heaviest counts');
assert.equal(cappedLayout.note, 'Hiển thị 40/54 cạnh nhiều nhất; bảng bên dưới có đủ.');
assert.equal(client.spreadGraphLayout(layoutFixture).note, '', 'no truncation note below the cap');
assert.equal(cappedLayout.nodes.find(node => node.id === '0').outgoing, 1485, 'accessible counts include edges outside the drawn cap');
const unsafeGraph = { nodes: [{ id: hostile, label: hostile }, { id: 'safe', label: 'Safe' }], edges: [{ origin: hostile, target: 'safe', count: 2, flagged_share: .5, first_at: hostile, last_at: hostile }] };
const safeSvg = client.spreadGraphSvg(client.spreadGraphLayout(unsafeGraph));
assert(!safeSvg.includes(hostile) && safeSvg.includes('&lt;script') && safeSvg.includes('tabindex="0"') && safeSvg.includes('2 tin chuyển tiếp đi, 0 tin nhận'), 'SVG labels, ids, dates and accessible names are escaped');
const escapedHostileGraphName = '&quot;&gt;&lt;script id=pwn&gt;alert(1)&lt;/script&gt;&lt;img src=x onerror=alert(1)&gt;';
assert(safeSvg.includes(`<title>${escapedHostileGraphName}</title>`) && safeSvg.includes(`aria-label="${escapedHostileGraphName}:`), 'full hostile names remain escaped in titles and accessible labels after truncation');
assert(safeSvg.includes('đầu tiên:') && safeSvg.includes('cuối cùng:') && safeSvg.includes('--spread-flagged:50%'), 'edge titles contain dates and warning share controls colour');
const filterFixture = { nodes: [{ id: 'a', label: hostile }, { id: 'b', label: 'B' }, { id: 'c', label: 'C' }], edges: [
  { origin: 'a', target: 'b', count: 2 }, { origin: 'b', target: 'a', count: 7 }, { origin: 'b', target: 'c', count: 20 },
] };
assert.equal(client.spreadGraphRows(filterFixture, 'a').length, 2, 'filter matches incoming and outgoing edges');
assert.equal(client.spreadGraphRows(filterFixture, null).length, 3, 'clear includes every edge');
client.state.spread = { db: client.state.db, view: 'graph', data: filterFixture, sort: 'count', descending: true, selectedNode: null };
const graphHost = element();
let graphWrites = 0, graphValue = '';
Object.defineProperty(graphHost, 'innerHTML', { get() { return graphValue; }, set(value) { graphWrites++; graphValue = value; } });
const graphRoot = { querySelector(selector) { return selector === '#spread-network' ? graphHost : null; } };
client.mountSpreadGraph(graphRoot);
assert.equal(graphWrites, 1, 'without ResizeObserver the graph draws once');
assert(graphValue.includes('width="800" height="360"') && graphValue.includes('viewBox="0 0 800 360"'), 'missing DOM dimensions use a visible static fallback');
await client.spreadAction('spread-node', { dataset: { node: 'a' } });
let filteredTable = nodes.get('#spread-table-results').innerHTML;
assert(filteredTable.includes('Bỏ lọc') && !filteredTable.includes('<td>20</td>') && !filteredTable.includes(hostile), 'click filters the complete table and escapes the filter label');
await client.spreadAction('spread-sort', { dataset: { key: 'count' } });
filteredTable = nodes.get('#spread-table-results').innerHTML;
assert(filteredTable.includes('aria-sort="ascending"') && filteredTable.indexOf('<td>2</td>') < filteredTable.indexOf('<td>7</td>'), 'sort preserves the active node filter');
assert.equal(graphWrites, 1, 'sorting and node filtering never redraw the graph');
await client.spreadAction('spread-node', { dataset: { node: 'unknown' } });
assert.equal(client.state.spread.selectedNode, 'a', 'unknown nodes cannot change the filter');
const savedGraphFilterData = client.state.spread.data;
client.state.spread.data = { edges: cappedData.edges, get nodes() { throw new Error('Node validation must not rebuild the layout'); } };
await client.spreadAction('spread-node', { dataset: { node: '1' } });
assert.equal(client.state.spread.selectedNode, 'a', 'nodes outside the top-40 edges cannot change the filter');
client.state.spread.data = savedGraphFilterData;
await client.spreadAction('spread-clear-filter', { dataset: {} });
assert(nodes.get('#spread-table-results').innerHTML.includes('<td>20</td>') && !nodes.get('#spread-table-results').innerHTML.includes('Bỏ lọc'), 'clear restores the complete sorted table');
client.stopSpreadGraph();

let resizeCallback, disconnected = 0, observed = null;
context.window.ResizeObserver = class {
  constructor(callback) { resizeCallback = callback; }
  observe(host) { observed = host; }
  disconnect() { disconnected++; }
};
graphHost.clientWidth = 390; graphHost.clientHeight = 340;
client.mountSpreadGraph(graphRoot);
assert.equal(observed, graphHost, 'observer watches the real graph container');
assert(graphValue.includes('width="390" height="340"'), 'graph uses container pixel dimensions');
let resizeWrites = graphWrites;
resizeCallback();
assert.equal(graphWrites, resizeWrites, 'unchanged observer notifications do not replay entrances');
graphHost.clientWidth = 700;
resizeCallback();
assert.equal(graphWrites, resizeWrites + 1, 'a changed container size redraws the graph');
client.state.params.set('view', 'search');
client.mountSpreadGraph(graphRoot);
assert.equal(disconnected, 1, 'switching to content search disconnects the graph observer');
resizeWrites = graphWrites;
resizeCallback();
assert.equal(graphWrites, resizeWrites, 'a queued observer callback cannot redraw an old route');
delete context.window.ResizeObserver;
client.state.params.set('view', 'graph');

{
  const oldHtml = document.documentElement;
  document.documentElement = element();
  const graphClasses = node => {
    const classes = new Set();
    node.classList = {
      toggle(name, enabled) { if (enabled) classes.add(name); else classes.delete(name); },
      contains(name) { return classes.has(name); },
    };
    return node;
  };
  const interactiveHost = graphClasses(element());
  const graphNodes = ['a', 'b', 'c', 'd'].map((id, layer) => {
    const node = graphClasses(element()); node.dataset = { node: id, layer: String(layer) };
    node.closest = selector => selector === '.spread-network-node' ? node : null;
    return node;
  });
  const graphEdges = [['a', 'b'], ['b', 'c'], ['c', 'd']].map(([origin, target]) => {
    const edge = graphClasses(element()); edge.dataset = { origin, target }; return edge;
  });
  const measuredGraphLabels = [180, 80].map(measuredWidth => {
    const label = element();
    label.dataset.labelWidth = '108';
    label.getComputedTextLength = () => measuredWidth;
    return label;
  });
  graphNodes.slice(0, 2).forEach((node, i) => { node.querySelector = () => measuredGraphLabels[i]; });
  interactiveHost.querySelectorAll = selector => selector === '.spread-network-node' ? graphNodes : selector === '.spread-network-edge' ? graphEdges : [];
  const interactiveRoot = { querySelector() { return interactiveHost; } };
  const calls = [];
  let cancels = 0;
  for (const item of [...graphNodes, ...graphEdges]) item.animate = (frames, options) => {
    calls.push({ frames, options });
    return { finished: new Promise(() => {}), cancel() { cancels++; } };
  };
  document.documentElement.setAttribute('data-fx', 'full');
  client.mountSpreadGraph(interactiveRoot);
  assert.equal(measuredGraphLabels[0].getAttribute('textLength'), '108', 'wide glyphs are constrained to the column label width');
  assert.equal(measuredGraphLabels[0].getAttribute('lengthAdjust'), 'spacingAndGlyphs', 'measured overflow uses the SVG text safety net');
  assert.equal(measuredGraphLabels[1].getAttribute('textLength'), undefined, 'labels that fit keep their natural width');
  assert.equal(calls.length, 7, 'full motion pops nodes and fades edges');
  assert.equal(calls[1].options.delay - calls[0].options.delay, 60, 'nodes enter with a 60ms layer stagger');
  assert.equal(calls[0].frames[0].transform, 'scale(0)');
  interactiveHost.dispatchEvent({ type: 'pointerover', target: graphNodes[0] });
  assert(interactiveHost.classList.contains('is-dimmed') && graphNodes[0].classList.contains('is-hot') && graphNodes[1].classList.contains('is-hot') && !graphNodes[2].classList.contains('is-hot'), 'hover highlights only the chosen node and its neighbours');
  assert(graphEdges[0].classList.contains('is-hot') && !graphEdges[1].classList.contains('is-hot'), 'hover highlights incident edges');
  interactiveHost.dispatchEvent({ type: 'keydown', target: graphNodes[0], key: 'Escape' });
  assert(!interactiveHost.classList.contains('is-dimmed'), 'Escape clears hover');
  interactiveHost.dispatchEvent({ type: 'focusin', target: graphNodes[1] });
  assert(graphNodes[0].classList.contains('is-hot') && graphNodes[2].classList.contains('is-hot') && !graphNodes[3].classList.contains('is-hot'), 'keyboard focus highlights incoming and outgoing neighbours');
  interactiveHost.dispatchEvent({ type: 'focusout', target: graphNodes[1] });
  assert(!interactiveHost.classList.contains('is-dimmed'), 'focusout clears highlight');
  interactiveHost.dispatchEvent({ type: 'pointerover', target: graphNodes[0] });
  interactiveHost.dispatchEvent({ type: 'pointerleave' });
  assert(!interactiveHost.classList.contains('is-dimmed'), 'leaving clears hover');
  for (const level of ['minimal', 'off']) {
    document.documentElement.setAttribute('data-fx', level);
    client.mountSpreadGraph(interactiveRoot);
    assert.equal(calls.length, 7, `${level} starts no animations`);
    interactiveHost.dispatchEvent({ type: 'pointerover', target: graphNodes[0] });
    assert(graphNodes[1].classList.contains('is-hot'), `${level} retains static hover highlights`);
    interactiveHost.dispatchEvent({ type: 'keydown', target: graphNodes[0], key: 'Enter', preventDefault() {} });
    assert.equal(client.state.spread.selectedNode, 'a', `${level} retains keyboard filtering`);
    assert.equal(graphNodes[0].getAttribute('aria-pressed'), 'true', 'selected filter is exposed on the node');
    await client.spreadAction('spread-clear-filter', { dataset: {} });
    assert.equal(document.activeElement, graphNodes[0], 'clear filter returns focus to the selected node');
  }
  assert.equal(cancels, 7, 'remount cancels the previous entrances');
  interactiveHost.dispatchEvent({ type: 'pointerover', target: graphNodes[0] });
  client.stopSpreadGraph();
  assert(!interactiveHost.classList.contains('is-dimmed'), 'route cleanup drops hover state');
  interactiveHost.dispatchEvent({ type: 'pointerover', target: graphNodes[0] });
  assert(!interactiveHost.classList.contains('is-dimmed'), 'route cleanup removes old event handlers');
  if (oldHtml) document.documentElement = oldHtml; else delete document.documentElement;
}
console.log('PASS FX4 deterministic layered graph, escaping, filtering and resize lifecycle');
fixtures.spread = { supported: false, clusters: [], nodes: [], edges: [] };
assert((await client.renderSpread()).includes('chưa hỗ trợ'), 'old schema is explained without a write');
fixtures.spread = { supported: true, clusters: [], nodes: [], edges: [] };
assert((await client.renderSpread()).includes('Chưa có chuyển tiếp'), 'empty forward graph renders clearly');
client.state.params = new URLSearchParams();
assert((await client.renderSpread()).includes('Chưa có cụm'), 'empty cluster results render clearly');
client.state.me = { role: 'reviewer', username: 'analyst' };
assert(client.spreadTimeline(cluster).includes('data-ids="1,2"'), 'reviewer can add all timeline messages');
await client.caseAction('case-pick', { dataset: { ids: '1,2' } });
assert(nodes.get('#drawer-content').innerHTML.includes('data-message-ids="1,2"'), 'existing case picker retains multiple message IDs');
const clusterCaseForm = element();
clusterCaseForm.dataset = { form: 'case-pick', db: 'fixture.db', messageIds: '1,2' };
await client.caseForm(clusterCaseForm, { case_id: '1', note: '' });
const clusterAdd = requests.findLast(request => request.url.pathname === '/api/cases/1/add-item');
assert.deepEqual(JSON.parse(clusterAdd.options.body).message_row_ids, [1, 2], 'one case API request adds the cluster atomically');
client.state.db = 'other.db';
const beforeStaleSpread = nodes.get('#drawer-content').innerHTML;
await client.spreadAction('spread-cluster', { dataset: { id: '1' } });
assert.equal(nodes.get('#drawer-content').innerHTML, beforeStaleSpread, 'stale database actions do not reuse cluster evidence');
console.log('PASS source propagation clusters/graph, escaped text, timeline links, sortable SVG fallback, top-40 edges, viewer filters, old schema and atomic case batch');

// Overview trends: viewer filters, CSP-safe SVG, accessible figures and search links.
{
  const saved = { trends: fixtures.trends, view: client.state.view, params: client.state.params, db: client.state.db, me: client.state.me };
  client.state.view = 'overview'; client.state.db = 'fixture.db';
  client.state.me = { role: 'viewer', username: 'reader' };
  client.state.params = new URLSearchParams('days=90&bucket=week');
  fixtures.trends = { since: '2026-09-10', until: '2026-12-09', min_support: 3,
    buckets: [{ day: '2026-12-07', collected: 10, flagged: 4 }, { day: '2026-12-08', collected: 0, flagged: 0 }],
    rising_sources: [{ source: 1, title: hostile, previous_flagged: 1, flagged: 4, growth: 3 }],
    rising_terms: [{ term: hostile, current: 3, previous: 0, growth: 3 }, { term: 'tấn công', current: 4, previous: 1, growth: 3 }] };
  const html = await client.renderOverview();
  assert(html.includes('Xu hướng') && html.includes('data-form="trends-filter"'));
  assert(html.includes('value="90" selected') && html.includes('value="week" selected'));
  assert(html.includes('trends-chart') && html.includes('<polyline') && html.includes('Xem số liệu theo kỳ'));
  assert(!html.includes(hostile) && html.includes('&lt;script'), 'terms, source titles and tooltips escape hostile data');
  const markup = client.trendsMarkup(fixtures.trends);
  assert(!/on(?:click|load)=|style=|<script/.test(markup), 'new charts require no inline handlers, CSS or script');
  assert(markup.includes('#messages?query=' + encodeURIComponent('tấn công')), 'terms link to message search');
  assert(markup.includes('trends-desc') && markup.includes('<caption>') && markup.includes('<th scope="row">2026-12-07'));
  assert(requests.some(req => req.url.pathname === '/api/trends' && req.url.searchParams.get('days') === '90' && req.url.searchParams.get('bucket') === 'week'));
  assert(client.formAllowed('trends-filter'), 'viewer can select trend windows');
  const trendForm = form('trends-filter', [['days', '7'], ['bucket', 'day']]);
  await client.submitForm({ target: trendForm, preventDefault() {} });
  assert.equal(location.hash, '#overview?days=7&bucket=day');
  const emptyTrends = client.trendsMarkup({ buckets: [{ day: '2026-12-08', collected: 0, flagged: 0 }] });
  assert(!/NaN|Infinity/.test(emptyTrends) && emptyTrends.includes('Chưa có nguồn tăng'));
  assert(emptyTrends.includes('Chưa có từ/cụm từ tăng'));
  fixtures.trends = saved.trends; client.state.view = saved.view; client.state.params = saved.params;
  client.state.db = saved.db; client.state.me = saved.me;
}
console.log('PASS trends SVG, zero states, accessible tables, escaping, search chips and viewer window/bucket submission');

// Settings reuse workspace tabs; system data and maintenance remain admin-only.
{
  const saved = { fetch: context.fetch, me: client.state.me, view: client.state.view, params: client.state.params, bootstrap: client.state.bootstrap, hash: location.hash };
  client.state.bootstrap = { ...client.state.bootstrap, accounts_enabled: true };
  client.state.me = { role: 'admin', username: 'admin' };
  client.state.view = 'settings'; location.hash = '#settings?tab=system';
  client.state.params = new URLSearchParams({ tab: 'system' });
  const health = { at: '2026-12-08T12:00:00Z', status: 'warn', checks: [
    { name: 'disk', status: 'warn', message: hostile, detail: { free_bytes: 100 } },
    { name: 'watches', status: 'error', message: 'Lượt theo dõi có lỗi', detail: { error_code: hostile } },
  ] };
  const policy = { prune_job_files_days: null, prune_messages_days: 30, backup_enabled: true, backup_interval_hours: 24, backup_keep: 7, backup_dir: '/data/backups', backup_passphrase_file: '/data/secret' };
  const maintenance = { policy, state: { last_run_at: '2026-12-08T11:00:00Z', last_result: 'backup_no_passphrase' }, log: [{ at: 'now', action: hostile, ok: false, detail: { code: hostile } }] };
  const healthRequests = [];
  context.fetch = async (url, options = {}) => {
    const path = new URL(url).pathname;
    if (!path.startsWith('/api/maintenance') && path !== '/api/health') return saved.fetch(url, options);
    healthRequests.push({ url: new URL(url), options });
    const payload = path === '/api/health' ? health : path === '/api/maintenance' ? maintenance
      : path === '/api/maintenance/run' ? { locked: false, actions: [] } : {};
    return { ok: true, status: 200, json: async () => payload };
  };
  const signal = new AbortController().signal;
  let html = await client.renderSettings(signal);
  assert(!shell.includes('data-view="health"') && shell.includes('data-view="settings"'), 'settings replaces the standalone health navigation');
  for (const id of ['accounts', 'system']) {
    assert(html.match(new RegExp(`<button[^>]*id="settings-tab-${id}"[^>]*data-admin-only`)), `${id} tab is admin-only`);
    assert(html.match(new RegExp(`<div[^>]*id="settings-panel-${id}"[^>]*data-admin-only`)), `${id} panel is admin-only`);
  }
  const settingsTabs = ['general', 'models', 'telegram', 'accounts', 'system'];
  assert.deepEqual([...html.matchAll(/<button[^>]*id="settings-tab-([^"]+)"/g)].map(match => match[1]), settingsTabs);
  for (const label of ['Chung', 'Mô hình &amp; khóa', 'Telegram &amp; Cảnh báo', 'Tài khoản', 'Tình trạng hệ thống']) assert(html.includes(`>${label}</button>`));
  for (const [id, content] of [
    ['general', ['Hiệu ứng', 'Dữ liệu và sao lưu', 'Đăng nhập Telegram bằng CLI']],
    ['models', ['Kết nối mô hình', 'class="split-grid"', 'Đặt khóa Jev cho phiên này', 'data-form="vision"', 'Ngân sách Jev cho theo dõi dài hạn']],
    ['telegram', ['data-form="telegram-api"', 'data-form="alerts"']],
    ['accounts', ['Quản trị tài khoản', 'Nhật ký kiểm toán']],
    ['system', ['Tình trạng hệ thống', 'Bảo trì định kỳ', 'Nhật ký bảo trì']],
  ]) {
    const pane = mediaPane(html, 'settings', id);
    for (const text of content) assert(pane.includes(text), `${text} belongs to ${id}`);
    const header = pane.slice(0, pane.indexOf('>') + 1);
    assert.equal(/\shidden(?:\s|>)/.test(header), id !== 'system');
    assert.equal(header.includes('data-admin-only'), ['accounts', 'system'].includes(id));
  }
  assert(!mediaPane(html, 'settings', 'general').includes('data-form="vision"'));
  assert(!mediaPane(html, 'settings', 'models').includes('data-form="telegram-api"'));
  assert.equal((mediaPane(html, 'settings', 'system').match(/<section class="panel">/g) || []).length, 3);
  assert(healthRequests.filter(req => ['/api/health', '/api/maintenance'].includes(req.url.pathname)).every(req => req.options.signal === signal), 'settings forwards cancellation to both system requests');

  // Real DOM hidden flags, rather than layout geometry, determine keyboard targets.
  for (const id of settingsTabs) {
    document.querySelector(`#settings-panel-${id}`).setAttribute('role', 'tabpanel');
    document.querySelector(`#settings-tab-${id}`).hidden = false;
  }
  const adminNodes = ['accounts', 'system'].flatMap(id => [document.querySelector(`#settings-tab-${id}`), document.querySelector(`#settings-panel-${id}`)]);
  const permissionRoot = { querySelectorAll: selector => selector === '[data-admin-only]' ? adminNodes : [] };
  function settingsKey(tab, key, expected) {
    let prevented = false;
    const target = { dataset: { workspace: 'settings', tab }, closest() { return this; } };
    client.handleWorkspaceTabKeydown({ target, key, preventDefault() { prevented = true; } });
    assert(prevented);
    assert.equal(client.workspaceTab('settings'), expected);
    assert.equal(document.activeElement, document.querySelector(`#settings-tab-${expected}`));
  }
  const beforeTabs = healthRequests.length;
  const beforeTabRevision = client.state.revision;
  client.activateWorkspaceTab('settings', 'general');
  client.applyPermissions(permissionRoot);
  assert(adminNodes.filter(node => node.getAttribute('role') === 'tabpanel').every(node => node.hidden), 'reapplying admin permissions keeps inactive panels hidden');
  settingsKey('general', 'ArrowLeft', 'system');
  client.applyPermissions(permissionRoot);
  assert.equal(document.querySelector('#settings-panel-system').hidden, false);
  assert.equal(document.querySelector('#settings-panel-accounts').hidden, true);
  settingsKey('system', 'Home', 'general');
  settingsKey('general', 'End', 'system');
  assert.equal(healthRequests.length, beforeTabs, 'settings tabs never fetch data or run maintenance');
  assert.equal(client.state.revision, beforeTabRevision, 'settings tabs preserve the current render');
  assert(html.includes('Tình trạng hệ thống') && html.includes('Bảo trì định kỳ') && html.includes('Nhật ký bảo trì'));
  assert(!html.includes(hostile) && html.includes('&lt;script'), 'health messages, codes and logs escape hostile text');
  assert(html.includes('name="backup_enabled" checked'), 'backup checkbox retains its configured state');
  assert(html.includes('name="prune_messages_days" value="30"') && html.includes('min="7"'));
  assert(html.includes('backup_no_passphrase') && html.includes('Mất mật khẩu'));
  const systemPanel = mediaPane(html, 'settings', 'system');
  assert(!/on(?:click|submit)=|<script/.test(html), 'settings and health remain CSP-safe');
  assert(!systemPanel.includes('class="hint"'), 'essential maintenance instructions remain visible');
  assert(healthRequests.every(req => !req.url.searchParams.has('db')), 'health/policy do not accept a browser-selected DB path');
  const policyForm = form('maintenance-policy', [
    ['prune_job_files_days', ''], ['prune_messages_days', '30'], ['backup_interval_hours', '48'],
    ['backup_keep', '7'], ['backup_dir', '/data/backups'], ['backup_passphrase_file', ''],
  ]);
  await client.submitForm({ target: policyForm, preventDefault() {} });
  const save = healthRequests.find(req => req.url.pathname === '/api/maintenance/policy');
  assert(save && save.options.headers['X-Dashboard-Token'], 'policy submission uses shared CSRF authentication');
  assert.deepEqual(JSON.parse(save.options.body), { prune_job_files_days: null, prune_messages_days: 30, backup_enabled: false, backup_interval_hours: 48, backup_keep: 7, backup_dir: '/data/backups', backup_passphrase_file: null });
  const runButton = element();
  const previousConfirmed = confirmed; confirmed = true;
  await client.healthAction('maintenance-run', runButton);
  confirmed = previousConfirmed;
  assert(healthRequests.some(req => req.url.pathname === '/api/maintenance/run' && req.options.body === '{}'));
  assert.equal(runButton.disabled, false);
  const beforeRefresh = healthRequests.filter(req => req.url.pathname === '/api/health').length;
  await client.healthAction('health-refresh', element());
  assert.equal(healthRequests.filter(req => req.url.pathname === '/api/health').length, beforeRefresh + 1);
  assert.equal(client.state.view, 'settings');
  assert.equal(client.workspaceTab('settings'), 'system', 'maintenance actions and refresh preserve the system tab');
  assert(healthRequests.every(req => !req.url.searchParams.has('db')), 'health, policy and maintenance actions never send a browser-selected DB');
  client.state.me = { role: 'viewer', username: 'reader' };
  const before = healthRequests.length;
  html = await client.renderSettings();
  assert(html.includes('không đủ quyền') && healthRequests.length === before, 'viewer never requests private health data');
  assert(!html.includes('data-form="alerts"') && !html.includes('data-form="maintenance-policy"'));
  assert.equal(client.workspaceTab('settings', new URLSearchParams({ tab: 'system' })), 'general', 'viewer system deep links fall back to a public tab');
  assert.equal(client.workspaceTab('settings', new URLSearchParams({ analysis: '1' })), 'general', 'settings ignores legacy media analysis parameters');
  client.applyPermissions(permissionRoot);
  assert(adminNodes.every(node => node.hidden), 'viewer hides both admin controls and panels');
  client.activateWorkspaceTab('settings', 'system');
  assert.equal(client.workspaceTab('settings'), 'general');
  settingsKey('general', 'ArrowLeft', 'telegram');
  settingsKey('telegram', 'ArrowRight', 'general');
  settingsKey('general', 'End', 'telegram');
  settingsKey('telegram', 'Home', 'general');
  for (const id of settingsTabs) removedControls.add(`#settings-tab-${id}`);
  client.handleWorkspaceTabKeydown({ target: { dataset: { workspace: 'settings', tab: 'general' }, closest() { return this; } }, key: 'End', preventDefault() { assert.fail('missing tab controls leave keyboard handling unchanged'); } });
  for (const id of settingsTabs) removedControls.delete(`#settings-tab-${id}`);
  assert.equal(healthRequests.length, before, 'viewer tab navigation never requests private data');
  assert(!client.actionAllowed('health') && !client.actionAllowed('maintenance-run') && !client.formAllowed('maintenance-policy'));
  context.fetch = saved.fetch; client.state.me = saved.me; client.state.view = saved.view; client.state.params = saved.params;
  client.state.bootstrap = saved.bootstrap; location.hash = saved.hash;
}
console.log('PASS settings tabs, admin visibility, keyboard, health checks, escaped logs, typed shared forms, CSRF and maintenance actions');


// Content discovery uses explicit public-quota consent, typed jobs and escaped source leads.
{
  const saved = { view: client.state.view, params: client.state.params, db: client.state.db, me: client.state.me, message: fixtures.messages, jobs: client.state.jobs };
  client.state.me = { role: 'admin' }; client.state.db = 'fixture.db'; client.state.view = 'spread';
  client.state.params = new URLSearchParams({ view: 'search', message: '9' });
  fixtures.messages = { message: { id: 9, text: hostile } };
  const hit = { id: 6, peer_type: 'channel', telegram_id: 20, title: hostile, username: 'copy',
    similarity: 'exact', containment: 1, is_broadcast: true, scopes: ['joined', 'public'], posted_at: '2026-12-01T00:00:00Z',
    same_sender: true, same_sender_basis: 'telegram_id', is_forward: true, snippet: hostile + ' text '.repeat(100),
    url: 'https://t.me/copy/2', saved: true, saved_message_row_id: 12, entity_id: 2, collected_source: false };
  const search = { id: 5, message_row_id: 9, status: 'partial', created_at: '2026-12-01T00:00:00Z',
    exact_count: 1, near_count: 0, partial_count: 0, queries: [hostile], public_quota: { remains: 0, total_daily: 10, wait_till: '2026-12-02T00:00:00Z' },
    error_code: 'public_quota_exhausted', stats: { errors: { public: { code: 'public_quota_exhausted' } } } };
  fixtures.contentSearches = { supported: true, searches: [search] };
  fixtures.contentSearchDetail = { supported: true, search, hits: [hit] };
  let html = await client.renderSpread();
  assert(html.includes('Tìm ngoài nguồn đã thu thập') && html.includes('data-form="content-search"'), 'search view exposes the admin form');
  assert(html.includes('name="save" checked') && html.includes('name="joined" checked'), 'saving and joined scope default on');
  assert(html.includes('name="public"') && !html.includes('name="public" checked'), 'public quota starts unchecked');
  assert(html.includes('maxlength="200"') && html.includes('max="200"'), 'form bounds custom query and raw results');
  assert(!html.includes(hostile) && html.includes('&lt;script'), 'original excerpt, queries, titles and snippets are escaped');
  assert(!html.includes(' text '.repeat(100)) && !html.includes('class="hint"'), 'bounded snippets and visible muted guidance');
  {
    const items = Array.from({ length: 7 }, (_, i) => `<li>item-${i}</li>`);
    assert.equal(client.recentSearchList([]), '');
    assert(!client.recentSearchList(items.slice(0, 3)).includes('<details'), 'three or fewer searches need no fold');
    client.state.recentSearchesOpen = false;
    const folded = client.recentSearchList(items);
    const [visible, rest] = folded.split('<details');
    assert(visible.includes('item-0') && visible.includes('item-2') && !visible.includes('item-3'), 'newest searches stay visible');
    assert(rest.includes('item-3') && rest.includes('item-6') && rest.includes('Xem thêm 4 lượt cũ hơn') && rest.includes('Thu gọn'));
    assert(!/<details[^>]*\sopen/.test(folded), 'older searches start folded');
    assert(/<details[^>]*\sopen/.test(client.recentSearchList(items, 5)), 'the selected search is never hidden');
    client.state.recentSearchesOpen = true;
    assert(/<details[^>]*\sopen/.test(client.recentSearchList(items)), 'the fold remembers being opened');
    client.state.recentSearchesOpen = false;
    console.log('PASS recent content searches fold older runs and keep the selected run visible');
  }
  for (const label of ['Trùng khớp', 'Chưa thu thập', 'Kênh công khai', 'Đã tham gia', 'Cùng người gửi', 'cùng tài khoản', 'Chuyển tiếp', 'Mở trên Telegram', 'Xem tin đã lưu', 'Thu thập nguồn này', '0/10', 'Đã hết lượt']) assert(html.includes(label), label);
  assert(client.contentSearchHits([{ ...hit, similarity: 'partial', containment: .62, same_sender_basis: 'display_name', collected_source: true }]).includes('Một phần 62%'), 'partial badge carries coverage');
  assert(client.contentSearchHits([{ ...hit, same_sender_basis: 'display_name' }]).includes('trùng tên hiển thị'), 'name matches are distinct from account matches');
  {
    const graphHits = [
      { peer_type: 'channel', telegram_id: 10, title: 'Nguồn gốc', similarity: 'exact' },
      { peer_type: 'channel', telegram_id: 20, title: 'Kênh <b>B</b>', similarity: 'partial' },
      { peer_type: 'channel', telegram_id: 20, title: 'Kênh <b>B</b>', similarity: 'near' },
      { peer_type: 'chat', telegram_id: 30, title: 'Nhóm C', similarity: 'partial', is_forward: 1 },
      ...Array.from({ length: 12 }, (_, i) => ({ peer_type: 'channel', telegram_id: 100 + i, title: `Kênh phụ ${i} có tên rất dài để rút gọn`, similarity: 'partial' })),
    ];
    const model = client.contentGraphModel({ id: 5, channel: 'Kênh gốc' }, { peer_type: 'channel', telegram_id: 10 }, graphHits);
    assert.equal(model.origin.label, 'Kênh gốc');
    assert(!model.targets.some(target => target.id === 'channel:10'), 'the origin source is not drawn as its own copy');
    assert.equal(JSON.stringify(model.targets.slice(0, 2).map(target => [target.id, target.forward, target.rank, target.count])), JSON.stringify([['chat:30', true, 2, 1], ['channel:20', false, 1, 2]]), 'forwards first, then the best match; one node per source');
    assert.equal(model.targets.length, 10); assert.equal(model.hidden, 4, 'at most ten sources are drawn; the rest are counted');
    for (const width of [300, 520, 900]) {
      const svg = client.contentGraphSvg(model, width);
      assert(svg.includes(`width="${width}"`) && svg.includes('Kênh &lt;b&gt;B&lt;/b&gt;') && !svg.includes('<b>B</b>'), 'labels are escaped');
      for (const [, x, text] of svg.matchAll(/<text x="([\d.]+)" y="[\d.]+">([^<]*)<\/text>/g)) {
        if (Number(x) > 40) assert(Number(x) + Array.from(text.replace(/&[a-z#0-9]+;/g, "x")).length * 7 <= width + 1, `label fits inside a ${width}px graph`);
      }
      assert.equal((svg.match(/class="content-graph-edge is-forward"/g) || []).length, 1);
      assert.equal((svg.match(/is-found is-partial/g) || []).length / 2, 8, 'partial-only sources are drawn lighter (edge + node)');
      assert.equal((svg.match(/data-action="content-search-node"/g) || []).length, 10, 'every copy node opens its result row');
    }
    assert(!client.contentGraphSvg(model, 520).includes('content-graph-ring'));
    assert(client.contentGraphSvg({ ...model, busy: true }, 520).includes('content-graph-ring'), 'a running search pulses the origin');
    const lonely = client.contentGraphModel({ id: 5, channel: 'Kênh gốc' }, {}, []);
    assert(client.contentGraphPanel(lonely).includes('Bấm “Tìm nơi khác có tin này”'));
    assert(client.contentGraphPanel(lonely, true).includes('chưa thấy nơi nào khác'));
    assert(client.contentGraphPanel(model).includes('+4 nguồn khác'));
    assert(client.contentSearchHits([hit]).includes(`data-hit-source="${hit.peer_type || ''}:${hit.telegram_id}"`), 'result rows carry their source key for graph clicks');
    console.log('PASS content search graph groups copies per source and keeps labels inside');
  }

  assert(!client.contentSearchHits([{ ...hit, saved: false, url: 'javascript:bad' }]).includes('Mở trên Telegram'), 'unsafe source links have no action');
  assert(client.contentSearchError({ code: 'flood_wait', seconds: 91 }).includes('91 giây'), 'flood waits explain retry time');
  assert(client.contentSearchError('session_unauthorized').includes('chưa đăng nhập'), 'session failures have useful copy');
  assert(client.contentSearchError({ code: 'telegram_error', rpc: 'PREMIUM_ACCOUNT_REQUIRED' }).includes('Premium'), 'premium-only public search is explained');
  assert(client.contentSearchError({ code: 'telegram_error', rpc: 'CHANNEL_PRIVATE' }).includes('(CHANNEL_PRIVATE)'), 'Telegram error names stay visible');
  assert(!client.contentSearchError({ code: 'telegram_error', rpc: '<img src=x>' }).includes('<img'), 'only RPC-shaped names are shown');
  assert(client.clusterMarkup({ ...cluster, timeline: [{ message_row_id: 3 }] }).includes('data-action="content-search-open" data-id="3"'), 'cluster search uses earliest timeline message');
  await client.openMessage(9, element());
  assert(nodes.get('#drawer-content').innerHTML.includes('Tìm nơi khác có tin này'), 'message detail opens discovery');
  client.state.view = 'spread';
  await client.contentSearchAction('content-search-collect', { dataset: { id: '6' } });
  assert.equal(client.state.sourceCollect.handle, '@copy', 'known entity uses source collection dialog');
  client.state.contentSearch.detail.hits = [{ ...hit, entity_id: null, username: '', peer_type: 'chat', telegram_id: 30 }];
  await client.contentSearchAction('content-search-collect', { dataset: { id: '6' } });
  assert.equal(location.hash, '#collection?tab=selected&source=-30', 'unknown basic chat prefills selected-source form with marked ID');
  client.state.params = new URLSearchParams({ view: 'search', message: '9', search: '5' });
  location.hash = '#spread?view=search&message=9&search=5';
  client.state.view = 'spread';
  const form = element(); form.dataset = { form: 'content-search', db: 'fixture.db' };
  confirmed = false;
  const before = requests.length;
  await client.submitContentSearch(form, { message_id: 9, joined: false, public: true, save: true, limit: 50 });
  assert.equal(requests.length, before, 'declining public consent submits no job');
  confirmed = true;
  await client.submitContentSearch(form, { message_id: 9, joined: true, public: true, save: true, limit: 50, query: ' nghiên cứu ' });
  const sent = JSON.parse(requests.findLast(r => r.options.method === 'POST' && r.url.pathname === '/api/jobs').options.body);
  assert.equal(sent.kind, 'content_search');
  assert.deepEqual(sent.params, { message_id: 9, scopes: ['joined', 'public'], limit: 50, save: true, query: 'nghiên cứu', public_consent: true });
  client.state.params = new URLSearchParams({ view: 'search', message: '9', search: '5' });
  location.hash = '#spread?view=search&message=9&search=5';
  client.state.view = 'spread';
  client.state.jobs = [{ id: 'new-job', status: 'queued', kind: 'content_search', params: { db: 'fixture.db', message_id: 9 } }];
  const previousJobsFixture = fixtures.jobs;
  fixtures.jobs = { items: [{ ...client.state.jobs[0], status: 'failed' }] };
  await client.pollJobs();
  assert(!location.hash.includes('search=5') && client.state.contentSearchJob === null, 'finished search reloads latest result instead of the selected old search');
  fixtures.jobs = previousJobsFixture;
  client.state.me = { role: 'viewer' };
  assert(!client.formAllowed('content-search') && !client.actionAllowed('content-search-open'), 'Telegram use is admin only');
  assert(!client.contentSearchForm().includes('<form') && !client.contentSearchHits([hit]).includes('content-search-collect'), 'viewer can read hits without admin controls');
  fixtures.contentSearches = { supported: false };
  client.state.params = new URLSearchParams({ view: 'search' });
  const legacyViewer = await client.renderSpread();
  assert(legacyViewer.includes('trước v12') && legacyViewer.includes('Quản trị viên chạy lượt tìm đầu tiên') && !legacyViewer.includes('data-form="content-search"'), 'older schema is explained to viewers');
  client.state.me = { role: 'admin' };
  const legacyAdmin = await client.renderSpread();
  assert(legacyAdmin.includes('Lượt tìm đầu tiên sẽ tự nâng cấp') && legacyAdmin.includes('data-form="content-search"'), 'admins can start the first search, which upgrades an older schema');
  client.state.view = saved.view; client.state.params = saved.params; client.state.db = saved.db; client.state.me = saved.me; client.state.jobs = saved.jobs; fixtures.messages = saved.message;
  client.state.contentSearchJob = null;
  client.stopPoll();
}
console.log('PASS content search forms, quota consent, escaped hits, badges, source actions, message/cluster entry points and roles');

// FX1 stays safe in the deliberately tiny DOM, with browser APIs absent.
{
  assert.equal(client.fxLevel(), 'full');
  assert.equal(client.fxAnimate(element(), [{ opacity: 0 }]), null);
  assert.equal(client.fxRipple(element(), 0, 0), null);
  await client.fxDone(null);
  await client.fxDone({ finished: Promise.reject(new Error('cancelled')) });
  client.fxEnter(element()); client.fxNavPill();
  let mutated = 0; client.fxFlip(() => [element()], () => mutated++);
  assert.equal(mutated, 1, 'FLIP always applies its mutation without geometry APIs');
  const dialog = element();
  client.fxOpenDialog(dialog); assert.equal(dialog.open, true);
  client.fxCloseDialog(dialog); assert.equal(dialog.open, false, 'dialog fallback closes synchronously');
  const html = element(); document.documentElement = html;
  const events = [];
  context.window.CustomEvent = class { constructor(type, options) { this.type = type; this.detail = options.detail; } };
  context.window.dispatchEvent = event => events.push(event);
  client.fxSetLevel('minimal');
  assert.equal(html.getAttribute('data-fx'), 'minimal');
  assert.equal(html.getAttribute('data-motion'), '');
  assert.equal(events.at(-1).detail, 'minimal');
  assert.equal(client.fxOn(), false); assert.equal(client.fxOn('minimal'), true);
  client.fxSetLevel('off');
  assert.equal(html.getAttribute('data-motion'), 'off');
  assert.equal(client.fxOn('minimal'), false);
  context.window.matchMedia = () => ({ matches: true });
  assert.equal(client.fxSetLevel('full'), 'off');
  assert.equal(client.fxLevel(), 'off');
  assert.equal(events.at(-1).detail, 'full', 'persist user preference separately from OS override');
  context.window.matchMedia = () => ({ matches: false });
  client.fxSetLevel('full'); assert.equal(client.fxLevel(), 'full');
  delete context.window.matchMedia;
  client.fxSetLevel('invalid'); assert.equal(client.fxLevel(), 'full');
  const savedMe = client.state.me;
  client.state.me = { role: 'viewer' };
  client.fxSetLevel('minimal');
  const settings = await client.renderSettings();
  for (const copy of ['Hiệu ứng', 'Đầy đủ', 'Tối giản', 'Tắt', 'giảm chuyển động']) assert(settings.includes(copy));
  assert(settings.includes('value="minimal" checked'));
  assert(!/data-form="dashboard-fx"|data-admin-only/.test(settings.match(/<fieldset class="fx-settings">[\s\S]*?<\/fieldset>/)[0]), 'motion controls remain available to viewers');
  client.state.me = savedMe;
  const host = nodes.get('#toast');
  let acted = 0;
  const first = client.toast('<img src=x>', false, { action: 'Xem tác vụ', onAction: () => acted++, duration: 1234 });
  assert.equal(first.children.find(child => child.className === 'fx-toast-message').textContent, '<img src=x>');
  assert.equal(first.children.find(child => child.className === 'fx-toast-countdown').hidden, true);
  const timer = [...timers.entries()].find(([, value]) => value.delay === 1234);
  assert(timer);
  first.dispatchEvent({ type: 'pointerenter' }); assert(!timers.has(timer[0]), 'hover pauses dismissal');
  first.dispatchEvent({ type: 'focusin' }); first.dispatchEvent({ type: 'pointerleave' });
  assert(![...timers.values()].some(value => value.delay === 1234), 'focus retains pause after hover ends');
  first.dispatchEvent({ type: 'focusout', relatedTarget: null });
  first.children.find(child => child.className === 'fx-toast-action').dispatchEvent({ type: 'click' });
  assert.equal(acted, 1); assert(!host.children.includes(first));
  const oldest = client.toast('oldest'); client.toast('second'); client.toast('third'); const newest = client.toast('newest', true);
  assert.equal(host.children.length, 3); assert(!host.children.includes(oldest));
  assert.equal(host.children.at(-1), newest);
  assert(newest.className.includes('is-error'));
  assert([...timers.values()].some(value => value.delay === 9000));
  for (const view of ['overview', 'messages', 'reviews', 'jobs', 'settings']) assert(client.fxSkeleton(view).includes('role="status"'));
  assert.equal((client.fxSkeleton('messages').match(/fx-skeleton-row/g) || []).length, 8);
  client.fxSetLevel('off');
  client.fxEnter(element()); client.fxRipple(element(), 1, 1); client.fxNavPill();
  delete document.documentElement;
  delete context.window.CustomEvent; delete context.window.dispatchEvent;
}
console.log('PASS FX1 levels, OS override, attributes/event, viewer settings, safe helpers, toast actions, pause and stack limit');

// Native close is delayed exactly once; cancel/reopen invalidates an older exit.
{
  const dialog = element();
  const animations = [];
  dialog.animate = (frames, options) => {
    let resolve;
    const finished = new Promise(done => { resolve = done; });
    const animation = { finished, frames, options, cancel() { resolve(); }, finish() { resolve(); } };
    animations.push(animation); return animation;
  };
  let closes = 0;
  dialog.close = function () { this.open = false; closes++; this.dispatchEvent({ type: 'close' }); };
  client.fxOpenDialog(dialog);
  let prevented = false;
  dialog.dispatchEvent({ type: 'cancel', preventDefault() { prevented = true; } });
  assert(prevented && dialog.open, 'Escape retains the modal during its exit');
  const exit = animations.at(-2);
  const pending = client.fxCloseDialog(dialog);
  assert.equal(animations.at(-2), exit, 'repeated close reuses its exit');
  exit.finish(); await pending;
  assert.equal(closes, 1); assert.equal(dialog.open, false);
  client.fxOpenDialog(dialog);
  const interrupted = client.fxCloseDialog(dialog);
  client.fxOpenDialog(dialog);
  await interrupted;
  assert(dialog.open); assert.equal(closes, 1, 'reopen cancels the pending native close');
  const finalClose = client.fxCloseDialog(dialog); animations.at(-2).finish(); await finalClose;
  assert.equal(closes, 2);
}

// Quiet refresh and stale navigation must never add motion or overwrite a newer route.
{
  const root = nodes.get('#view-root');
  const saved = { hash: location.hash, view: client.state.view, params: client.state.params };
  let calls = 0, resolveExit;
  root.animate = () => {
    calls++;
    return { finished: new Promise(done => { resolveExit = done; }), cancel() { resolveExit(); } };
  };
  const watch = nodes.get('#watch-create');
  let watchCalls = 0;
  watch.open = true;
  watch.animate = () => { watchCalls++; throw new Error('quiet refresh must not animate dialogs'); };
  location.hash = '#messages';
  await client.loadView({ quiet: true });
  assert.equal(calls, 0, 'quiet refresh never animates the root');
  assert.equal(watchCalls, 0, 'quiet refresh closes an open watch dialog without animation');
  assert.equal(watch.open, false);
  delete watch.animate;
  location.hash = '#jobs';
  const stale = client.loadView();
  assert.equal(calls, 1);
  location.hash = '#messages';
  await client.loadView({ quiet: true });
  const latest = root.innerHTML;
  resolveExit(); await stale;
  assert.equal(root.innerHTML, latest, 'an interrupted exit cannot install an old skeleton');
  assert.equal(root.dataset.view, 'messages');
  delete root.animate;
  location.hash = saved.hash; client.state.view = saved.view; client.state.params = saved.params;
  client.stopPoll(); client.stopWatchPoll();
}
console.log('PASS FX1 animated Escape, single close, interrupted reopen, quiet refresh and stale navigation');


// FX2: accessible counts, pure transitions and safe tiny-DOM fallbacks.
{
  document.documentElement = element();
  client.fxSetLevel('full');
  const fxFormat = value => Number(value).toLocaleString('vi-VN');
  const fxMarkup = client.fxCountMarkup(123456, fxFormat);
  assert(fxMarkup.includes('<span class="fx-count-final">123.456</span>'));
  assert(fxMarkup.includes('<span class="fx-count-twin" aria-hidden="true">123.456</span>'));
  assert(styles.includes('font-variant-numeric: tabular-nums') && styles.includes('.fx-count-twin { position: absolute;'), 'final cell reserves the number width');
  const fxCountNode = element(), fxTwin = element(), fxFinal = element();
  fxCountNode.dataset.fxCount = '1000'; fxFinal.textContent = '1.000';
  fxCountNode.querySelector = selector => selector === '.fx-count-twin' ? fxTwin : fxFinal;
  fxCountNode.animate = () => ({ finished: Promise.resolve() });
  const fxCountRoot = element(); fxCountRoot.querySelectorAll = () => [fxCountNode];
  const fxFrames = [];
  context.window.requestAnimationFrame = frame => fxFrames.push(frame);
  client.fxCounts(fxCountRoot, fxFormat);
  fxFrames.shift()(0); assert.equal(fxTwin.textContent, '0');
  fxFrames.shift()(450); assert.equal(fxTwin.textContent, '875');
  assert.equal(fxFinal.textContent, '1.000', 'intermediate frames leave accessible final text unchanged');
  fxFrames.shift()(900); assert.equal(fxTwin.textContent, '1.000');
  assert.equal(fxFrames.length, 0);
  delete context.window.requestAnimationFrame;

  const fxListRoot = element(), fxPanel = element(), fxRows = Array.from({ length: 12 }, element);
  const fxList = element(), fxEnters = [];
  fxRows.forEach(row => { row.parentNode = fxList; row.animate = (frames, options) => { fxEnters.push({ frames, options }); return { finished: Promise.resolve() }; }; });
  fxPanel.contains = node => fxRows.includes(node);
  let fxPanelFrames;
  fxPanel.animate = frames => { fxPanelFrames = frames; return { finished: Promise.resolve() }; };
  fxListRoot.querySelectorAll = selector => selector.includes('.source-row') ? fxRows : [fxPanel];
  client.fxEnter(fxListRoot);
  assert.equal(fxEnters.length, 10, 'only the first ten list items stagger');
  assert.equal(fxEnters[9].options.delay, 405);
  assert.equal(fxEnters[0].frames[0].transform, 'translateY(8px)');
  assert(!('transform' in fxPanelFrames[0]), 'parent panel only fades when children move');
  fxListRoot.children = fxRows; fxEnters.length = 0;
  client.fxEnter(fxListRoot, { children: true });
  assert.equal(fxEnters.length, 10, 'direct child cards enter once even in drawer mode');

  const fxBadgeNode = element();
  client.fxBadge(fxBadgeNode, 2);
  assert.equal(client.fxBadge(fxBadgeNode, 3), null, 'no animate means no pop or ring');
  assert.equal(fxBadgeNode.dataset.fxCount, '3');
  assert.equal(client.fxTabInk(element()), null, 'no geometry means original tab styling');
  client.fxTabs(element()); client.fxCounts(element(), fxFormat); client.fxCharts(element());
  client.fxReviewFlip(element(), client.fxReviewPositions(element()));
  const fxPrevious = new Map([['1', 'running'], ['2', 'queued'], ['3', 'succeeded'], ['4', 'cancelling'], ['5', 'pending']]);
  const fxJobs = [{ id: 1, status: 'succeeded' }, { id: 2, status: 'failed' }, { id: 3, status: 'succeeded' }, { id: 4, status: 'cancelled' }, { id: 5, status: 'running' }, { id: 6, status: 'succeeded' }];
  assert.deepEqual(JSON.parse(JSON.stringify(client.fxJobTransitions(fxPrevious, fxJobs))), fxJobs.slice(0, 2));
  assert.equal(fxPrevious.get('1'), 'running', 'transition detector leaves inputs untouched');
  assert.equal(client.fxJobTransitions(new Map(fxJobs.map(job => [String(job.id), job.status])), fxJobs).length, 0);
  const fxOldJobs = client.state.jobs, fxOldView = client.state.view;
  client.state.view = 'jobs'; client.state.jobs = [{ id: 'fx-test', status: 'running' }];
  client.updateJobs([{ id: 'fx-test', status: 'succeeded' }]);
  assert.equal(client.state.fxJobPending.get('fx-test'), 'succeeded');
  client.fxJobEffects(element());
  client.state.jobs = [{ id: 'fx-test', status: 'running' }];
  client.updateJobs([{ id: 'fx-test', status: 'succeeded' }]);
  assert(!client.state.fxJobPending.has('fx-test'), 'completion never replays for the same job');
  client.state.jobs = fxOldJobs; client.state.view = fxOldView;

  const fxOldCard = element(), fxNewCard = element(), fxReviewRoot = element();
  fxOldCard.dataset.reviewCard = fxNewCard.dataset.reviewCard = '42';
  fxOldCard.animate = () => ({ finished: Promise.resolve() });
  fxOldCard.getBoundingClientRect = () => ({ left: 10, top: 100 });
  fxReviewRoot.querySelectorAll = () => [fxOldCard];
  const fxPositions = client.fxReviewPositions(fxReviewRoot);
  fxReviewRoot.querySelectorAll = () => [fxNewCard];
  fxNewCard.getBoundingClientRect = () => ({ left: 20, top: 50 });
  let fxFlipCall;
  fxNewCard.animate = (frames, options) => { fxFlipCall = { frames, options }; return { finished: Promise.resolve() }; };
  client.fxReviewFlip(fxReviewRoot, fxPositions);
  assert.equal(fxFlipCall.frames[0].transform, 'translate(-10px, 50px)', 'FLIP matches new DOM nodes by review ID');
  assert.equal(fxFlipCall.options.duration, 300);

  const fxHost = element(), fxActive = element();
  fxHost.getBoundingClientRect = () => ({ left: 100, top: 200 });
  let fxRect = { left: 125, top: 240, bottom: 280, width: 80, height: 40 };
  fxActive.getBoundingClientRect = () => fxRect;
  fxHost.querySelector = () => fxActive;
  const fxInk = client.fxTabInk(fxHost);
  assert.equal(fxInk.getAttribute('aria-hidden'), 'true');
  assert.equal(fxInk.style.transform, 'translate(25px, 78px) scaleX(80)');
  assert.equal(fxHost.children.length, 1);
  const fxCalls = [];
  fxInk.animate = (frames, options) => { fxCalls.push({ frames, options }); return { finished: Promise.resolve(), cancel() {} }; };
  fxRect = { left: 110, top: 200, bottom: 240, width: 120, height: 40 };
  client.fxTabInk(fxHost);
  assert.equal(fxCalls[0].frames[0].transform, 'translate(25px, 78px) scaleX(80)', 'ink starts on the previous wrapped row');
  assert.equal(fxCalls[0].frames[1].transform, 'translate(10px, 38px) scaleX(120)');
  assert.equal(fxCalls[0].options.duration, 300);
  client.fxTabInk(fxHost, true);
  assert.equal(fxCalls.length, 1, 'resize positions instantly');
  client.fxSetLevel('off');
  assert.equal(client.fxTabInk(fxHost), null); assert.equal(fxHost.children.length, 0);
  assert.equal(client.fxCountMarkup(123456, fxFormat), '123.456');
  client.fxSetLevel('minimal');
  assert.equal(client.fxCountMarkup(123456, fxFormat), '123.456');
  client.fxSetLevel('full');
}
delete document.documentElement;
console.log('PASS FX2 accessible final counts, pure job transitions, once-only completion, badge fallback and wrapped tab ink');

// Toasts stay reachable while a drawer is modal: the stack moves into the settled drawer and back out first.
{
  const host = nodes.get('#toast');
  const home = host.parentNode;
  const drawer = element();
  drawer.classList = { toggle() {}, add() {}, remove() {}, contains: name => name === 'detail-drawer' };
  const dialog = element();
  dialog.classList = { toggle() {}, add() {}, remove() {}, contains: name => name === 'account-dialog' };
  client.fxOpenDialog(dialog);
  assert.notEqual(host.parentNode, dialog, 'account dialogs replace their own markup, so toasts never move into them');
  client.fxCloseDialog(dialog);
  client.fxOpenDialog(drawer);
  await Promise.resolve();
  assert.equal(host.parentNode, drawer, 'toast actions stay clickable above an open modal drawer');
  const shown = client.toast('Đã lưu lượt duyệt.', false, { action: 'Sửa lại' });
  assert(host.children.includes(shown));
  client.fxCloseDialog(drawer);
  assert.equal(host.parentNode, document.body, 'the stack leaves before the drawer closes');
  shown.remove?.();
  if (home && home !== document.body) home.appendChild(host);
}
console.log('PASS toast stack follows the open modal drawer and returns before it closes');


// FX3: pure palette commands and search reveal state work without browser animation APIs.
{
  assert(shell.includes('id="command-palette" class="command-palette"'));
  assert(shell.includes('id="palette-launch"') && !/class="[^"\n]*nav-link[^"\n]*"[^>]*id="palette-launch"/.test(shell));
  const views = [{ id: 'messages', label: 'Tin nhắn' }, { id: 'health', label: 'Tình trạng hệ thống', admin: true }];
  const viewer = client.paletteCommands('', views, false);
  assert(!viewer.some(item => item.view === 'health' || item.label === 'Thu thập dữ liệu'));
  assert(client.paletteCommands('', views, true).some(item => item.view === 'health'));
  assert(client.paletteCommands('', views, true).some(item => item.label === 'Thu thập dữ liệu' && item.view === 'collection'));
  assert.equal(client.paletteCommands('#123', views)[0].message, 123);
  assert.equal(client.paletteCommands('123', views)[0].message, 123);
  assert.equal(client.paletteCommands('nội dung', views)[0].params.query, 'nội dung');
  assert.equal(client.paletteNormalize('ĐI TỚI Tin nhắn'), 'di toi tin nhan');
  assert(client.paletteCommands('tin nhan', views).some(item => item.label === 'Đi tới Tin nhắn'));
  const fxDuyet = client.paletteCommands('duyet', [...views, { id: 'reviews', label: 'Duyệt' }]);
  assert.equal(fxDuyet[0].label, 'Đi tới Duyệt', 'matching commands rank above the full-text fallback');
  assert.equal(fxDuyet.at(-1).params.query, 'duyet', 'full-text search stays available as the last option');
  assert.equal(client.paletteSelection(0, 'ArrowUp', 3), 2);
  assert.equal(client.paletteSelection(2, 'ArrowDown', 3), 0);
  assert.equal(client.paletteSelection(-1, 'ArrowDown', 3), 0);
  assert.equal(client.paletteSelection(-1, 'ArrowUp', 3), 2);
  assert.equal(client.paletteSelection(1, 'End', 3), 2);
  assert.equal(client.paletteSelection(2, 'Home', 3), 0);
  assert.equal(client.paletteSelection(0, 'ArrowDown', 0), -1);
  const oldHtml = document.documentElement;
  document.documentElement = element();
  client.fxSetLevel('full');
  const seen = client.state.revealedSearches;
  client.state.revealedSearches = new Set();
  assert.equal(client.contentSearchReveal({ id: 1 }, 'a', []), false);
  assert.equal(client.contentSearchReveal({ id: 1 }, 'a', [{}]), true);
  assert.equal(client.contentSearchReveal({ id: 1 }, 'a', [{}]), false);
  assert.equal(client.contentSearchReveal({ id: 1 }, 'b', [{}]), true, 'database isolates IDs');
  assert.equal(client.contentSearchReveal({ id: 2 }, 'a', [{}], true), false, 'quiet refresh is static');
  assert.equal(client.contentSearchReveal({ id: 2 }, 'a', [{}]), false, 'quiet reveal remains remembered');
  assert.equal(client.contentSearchBusy(null), '');
  assert.equal(client.contentSearchBusy({ status: 'succeeded' }), '');
  const joined = { status: 'running', params: { scopes: ['joined'] } };
  const publicJob = { status: 'queued', params: { scopes: ['joined', 'public'] } };
  assert.equal(client.contentSearchPhases(joined).length, 2);
  assert.equal(client.contentSearchPhases(publicJob).length, 3);
  assert(client.contentSearchBusy(joined).includes('content-search-rings'));
  assert(!client.contentSearchBusy(joined).includes('kênh công khai'));
  assert(client.contentSearchBusy(publicJob).includes('kênh công khai'));
  const fxRadar = client.contentSearchBusy(publicJob);
  assert(/<p class="muted" aria-hidden="true" data-search-phase>/.test(fxRadar), 'cycling phases are visual only, never re-announced');
  assert.equal((fxRadar.match(/role="status"/g) || []).length, 1, 'one static status line for screen readers');
  for (const level of ['minimal', 'off']) {
    client.fxSetLevel(level);
    assert(!client.contentSearchBusy(publicJob).includes('content-search-rings'));
    assert(client.contentSearchBusy(publicJob).includes('Đang tìm trên Telegram.'));
    assert.equal(client.contentSearchReveal({ id: level }, 'a', [{}]), false);
    assert(client.contentSearchHits([{ similarity: 'near', containment: .72 }]).includes('aria-valuenow="72"'));
  }
  client.fxSetLevel('full');
  const radar = element(), status = element(), root = element();
  radar.dataset.searchPhases = JSON.stringify(['joined', 'public', 'match']);
  radar.querySelector = () => status;
  root.querySelector = selector => selector === '[data-search-phases]' ? radar : null;
  client.mountContentSearchEffects(root);
  assert(['joined', 'public', 'match'].includes(status.textContent));
  assert(client.state.contentSearchPhaseTimer !== null);
  const timer = client.state.contentSearchPhaseTimer;
  client.stopContentSearchEffects();
  assert(!timers.has(timer) && client.state.contentSearchPhaseTimer === null);
  const originalContext = client.state.contentSearch, originalView = client.state.view, originalParams = client.state.params;
  const rows = Array.from({ length: 12 }, () => element());
  const animations = [];
  rows.forEach((row, i) => {
    row.dataset.searchExact = String(i === 0);
    row.animate = (frames, options) => { animations.push({ frames, options }); return { finished: Promise.resolve() }; };
    const fill = element();
    fill.animate = row.animate;
    row.querySelector = () => fill;
  });
  const hitRoot = element();
  hitRoot.querySelector = selector => selector === '.content-search-table' ? element() : null;
  hitRoot.querySelectorAll = selector => selector === '.content-search-table tbody tr' ? rows : [];
  client.state.view = 'spread'; client.state.params = new URLSearchParams('view=search');
  client.state.contentSearch = { db: client.state.db, detail: { search: { id: 'mount' }, hits: [{}] } };
  client.mountContentSearchEffects(hitRoot);
  assert.equal(animations.filter(item => item.options.duration === 320).length, 10);
  assert.equal(animations.filter(item => item.options.duration === 320)[9].options.delay, 540);
  assert.equal(animations.filter(item => item.options.duration === 700).length, 12);
  assert.equal(animations.filter(item => item.options.duration === 900).length, 1);
  const animationCount = animations.length;
  client.mountContentSearchEffects(hitRoot);
  assert.equal(animations.length, animationCount, 'polling cannot replay a revealed search');
  const savedSearches = fixtures.contentSearches;
  fixtures.contentSearches = { supported: true, searches: [{ id: 731, exact_count: 3, near_count: 2, partial_count: 1 }] };
  const completion = { kind: 'content_search', status: 'succeeded', params: { db: client.state.db, message_id: 99 } };
  const toastHost = nodes.get('#toast');
  client.state.params = new URLSearchParams('view=search&message=99&search=731');
  await client.contentSearchFinishedToast(completion);
  assert(!toastHost.children.at(-1).children.some(node => node.tagName === 'BUTTON' || node.textContent === 'Xem kết quả'), 'current search has no redundant action');
  client.state.view = 'messages';
  await client.contentSearchFinishedToast(completion);
  assert(toastHost.children.at(-1).children.some(node => node.textContent === 'Xem kết quả'), 'elsewhere gets a result action');
  fixtures.contentSearches = savedSearches;
  client.state.contentSearch = originalContext; client.state.view = originalView; client.state.params = originalParams;
  const palette = element();
  palette.classList.contains = name => name === 'command-palette';
  const calls = [];
  palette.animate = (frames, options) => { calls.push({ frames, options }); return { finished: Promise.resolve(), cancel() {} }; };
  client.fxOpenDialog(palette);
  assert.equal(calls[0].frames[0].transform, 'translateY(-10px) scale(.96)');
  assert.equal(calls[0].options.duration, 320);
  client.fxCloseDialog(palette, { instant: true });
  client.state.revealedSearches = seen;
  if (oldHtml) document.documentElement = oldHtml; else delete document.documentElement;
}
console.log('PASS FX3 palette commands/roles/keyboard, radar scopes/levels/cleanup, reveal bookkeeping and spring dialog');

// Forward origins: metadata is read-only until an admin explicitly submits a job.
{
  const saved = { view: client.state.view, params: client.state.params, db: client.state.db,
    spread: client.state.spread, jobs: client.state.jobs, me: client.state.me,
    accounts: client.state.bootstrap.accounts_enabled, hash: location.hash,
    jobsFixture: fixtures.jobs, spreadFixture: fixtures.spread, fetch: context.fetch };
  client.state.bootstrap.accounts_enabled = true;
  client.state.me = { role: 'admin' };
  client.state.jobs = [];
  const publicOrigin = { id: 'public', entity_id: null, label: hostile, username: 'new_origin',
    collected: false, needs_lookup: false, visibility: 'public', subscribers: 3137, url: 'https://t.me/new_origin' };
  const unknownOrigin = { id: 'unknown', label: 'Chưa rõ', collected: false, needs_lookup: true, visibility: 'unknown' };
  const privateOrigin = { id: 'private', label: 'Riêng tư', collected: false, visibility: 'private', subscribers: 0 };
  const collectedOrigin = { ...publicOrigin, id: 'collected', label: 'Đã lưu', collected: true };
  const target = { id: 'target', label: 'Nơi đăng lại', collected: true };
  const graph = { supported: true, nodes: [publicOrigin, unknownOrigin, privateOrigin, collectedOrigin, target],
    edges: [publicOrigin, unknownOrigin, privateOrigin, collectedOrigin].map((node, i) => ({
      origin: node.id, target: target.id, count: 4 - i, flagged_share: 0, sample_message_id: i === 0 ? 71 : null,
      origin_post_url: i === 0 ? 'https://t.me/new_origin/9' : null,
    })) };
  const edge = graph.edges[0];
  const originHtml = client.spreadOriginMarkup(publicOrigin, edge);
  assert(!originHtml.includes(hostile) && originHtml.includes('&lt;script'));
  assert(originHtml.includes('href="https://t.me/new_origin" target="_blank" rel="noopener noreferrer">@new_origin</a>'));
  assert(originHtml.includes('3.137 người theo dõi') && originHtml.includes('Chưa thu thập'));
  const actionsHtml = client.spreadEdgeActions(publicOrigin, edge);
  assert(actionsHtml.includes('data-handle="@new_origin"') && actionsHtml.includes('data-label="&quot;&gt;&lt;script'));
  assert(originHtml.includes('>Bài gốc</a>') && actionsHtml.includes('Thu thập nguồn gốc'));
  for (const node of [privateOrigin, unknownOrigin, collectedOrigin]) assert.equal(client.spreadEdgeActions(node, {}), '<span class="muted">—</span>');
  for (const url of ['javascript:alert(1)', 'http://t.me/new_origin', 'https://t.me.evil/new_origin', '//t.me/new_origin', 'https://t.me@evil/new_origin']) {
    assert.equal(client.spreadTelegramLink(url, hostile), '', `reject ${url}`);
    const unsafe = client.spreadOriginMarkup({ ...publicOrigin, url }, { ...edge, origin_post_url: url });
    assert(!unsafe.includes('<a '), 'unsafe source and post URLs never become links');
  }
  const escapedLink = client.spreadTelegramLink('https://t.me/new_origin/9?x="<evil>', hostile);
  assert(!escapedLink.includes('<evil>') && !escapedLink.includes(hostile) && escapedLink.includes('&quot;'));
  const privateHtml = client.spreadOriginMarkup(privateOrigin, {});
  assert(privateHtml.includes('Không có username công khai') && privateHtml.includes('0 người theo dõi'));
  assert(!privateHtml.includes('source-collect') && !privateHtml.includes('<a '));
  const unknownHtml = client.spreadOriginMarkup(unknownOrigin, {});
  assert(unknownHtml.includes('Chưa thu thập') && !unknownHtml.includes('Không có username công khai') && !unknownHtml.includes('source-collect'));
  const collectedHtml = client.spreadOriginMarkup(collectedOrigin, {});
  assert(collectedHtml.includes('@new_origin') && !collectedHtml.includes('Chưa thu thập') && !collectedHtml.includes('source-collect'));
  assert.equal(client.spreadOriginMarkup({ label: 'Cũ', username: 'legacy' }, {}), 'Cũ', 'legacy nodes retain their label-only cell');
  assert.equal(client.spreadOriginsNotice({ nodes: [{ id: 'old', label: 'Cũ' }], edges: [{ origin: 'old', target: 'old' }] }), '');
  const table = client.spreadTableMarkup(graph);
  assert(table.includes('<th scope="col">Thao tác</th>') && !table.includes('data-key="actions"'));
  assert(table.includes('data-action="content-search-open" data-id="71"') && table.includes('Tìm nơi khác có tin này'));
  assert(table.includes('<td><span class="muted">—</span></td>'));
  const svg = client.spreadGraphSvg(client.spreadGraphLayout(graph, 390));
  assert.equal((svg.match(/spread-network-uncollected/g) || []).length, 3);
  assert(svg.includes('chưa thu thập</title>') && /aria-label="[^"]*chưa thu thập/.test(svg));
  assert(styles.includes('.spread-network-uncollected circle { stroke-dasharray: 4 3; fill: var(--md-surface); }'));
  const notice = client.spreadOriginsNotice(graph);
  assert(notice.includes('1 nguồn gốc chưa thu thập, chưa rõ có công khai hay không.'));
  assert(notice.includes('Tìm thông tin nguồn gốc') && notice.includes('Chỉ đọc thông tin, không tham gia kênh nào.'));
  for (const role of ['viewer', 'reviewer']) {
    client.state.me = { role };
    assert(!client.actionAllowed('spread-resolve-origins'));
    const html = client.graphMarkup(graph);
    for (const action of ['spread-resolve-origins', 'source-collect', 'content-search-open']) assert(!html.includes(`data-action="${action}"`));
    assert(html.includes('Chưa thu thập') && html.includes('1 nguồn gốc'));
  }
  client.state.me = { role: 'admin' };
  for (const status of ['queued', 'running', 'cancelling']) {
    client.state.jobs = [{ id: 'busy', kind: 'forward_origins', status, params: { db: client.state.db } }];
    assert(client.spreadOriginsBusy());
    assert(client.spreadOriginsNotice(graph).includes('Đang tìm thông tin nguồn gốc…'));
    assert(!client.spreadOriginsNotice(graph).includes('data-action="spread-resolve-origins"'));
  }
  for (const job of [{ kind: 'forward_origins', status: 'succeeded', params: { db: client.state.db } },
    { kind: 'forward_origins', status: 'running', params: { db: 'another.db' } },
    { kind: 'content_search', status: 'running', params: { db: client.state.db } }]) {
    client.state.jobs = [job];
    assert(!client.spreadOriginsBusy());
  }
  client.state.view = 'spread'; client.state.params = new URLSearchParams('view=graph&min_count=2');
  fixtures.spread = graph;
  await client.renderSpread();
  client.state.jobs = [];
  context.fetch = async (url, options = {}) => {
    const response = await saved.fetch(url, options);
    if (options.method === 'POST' && JSON.parse(options.body).kind === 'forward_origins') {
      return { ...response, json: async () => ({ job: { id: 'origins-job', kind: 'forward_origins', status: 'queued', params: { db: client.state.db } } }) };
    }
    return response;
  };
  const start = requests.length;
  await client.spreadAction('spread-resolve-origins', { dataset: {} });
  const post = requests.slice(start).find(request => request.options.method === 'POST');
  assert.deepEqual(JSON.parse(post.options.body), { kind: 'forward_origins', db: client.state.db, params: {} });
  assert(nodes.get('#spread-origins-notice').innerHTML.includes('Đang tìm thông tin nguồn gốc…'));
  const busyStart = requests.length;
  await client.spreadAction('spread-resolve-origins', { dataset: {} });
  assert.equal(requests.length, busyStart, 'busy origin lookup cannot submit again');
  client.state.jobs = []; client.state.me = { role: 'viewer' };
  await client.spreadAction('spread-resolve-origins', { dataset: {} });
  assert.equal(requests.length, busyStart, 'non-admin cannot post lookup programmatically');
  client.state.me = { role: 'admin' };
  context.fetch = saved.fetch;

  // Exercise the actual existing source dialog and submit flow with no entity ID.
  const collect = { dataset: { action: 'source-collect', handle: '@new_origin', label: publicOrigin.label }, tagName: 'BUTTON' };
  collect.closest = selector => selector === '[data-action]' ? collect : null;
  await client.handleAction({ target: collect });
  const collectStart = requests.length;
  await submit(form('collect-source', [['limit', '20']]));
  const collectPost = requests.slice(collectStart).find(request => request.options.method === 'POST');
  assert.equal(JSON.parse(collectPost.options.body).params.channels, '@new_origin', 'uncollected source handle reaches collection without an entity lookup');
  assert.equal(JSON.parse(collectPost.options.body).kind, 'collect');

  client.state.expandedJobs.clear();
  for (const [view, params, db, status, expected] of [
    ['spread', 'view=graph&min_count=2', saved.db, 'succeeded', 1],
    ['spread', 'view=graph&min_count=2', saved.db, 'failed', 1],
    ['spread', 'view=search', saved.db, 'succeeded', 0],
    ['spread', 'view=clusters', saved.db, 'succeeded', 0],
    ['messages', '', saved.db, 'succeeded', 0],
    ['spread', 'view=graph', 'another.db', 'succeeded', 0],
  ]) {
    client.state.db = db; client.state.view = view; client.state.params = new URLSearchParams(params);
    location.hash = `#${view}?${params}`;
    if (view === 'spread' && params.includes('graph')) {
      await client.renderSpread();
      client.state.spread.sort = 'origin'; client.state.spread.descending = false; client.state.spread.selectedNode = 'public';
    }
    const job = { id: 'completion', kind: 'forward_origins', status: 'running', params: { db: saved.db } };
    client.state.jobs = [job]; fixtures.jobs = { items: [{ ...job, status }] };
    const before = requests.length;
    const revision = client.state.revision;
    await client.pollJobs();
    const reads = requests.slice(before).filter(request => request.url.pathname === '/api/spread/graph');
    assert.equal(reads.length, expected, `completion refresh for ${view}/${params}/${db}/${status}`);
    assert.equal(client.state.revision, revision + expected, 'lookup completion never renders another view');
    if (expected) {
      assert.equal(reads[0].url.searchParams.get('min_count'), '2');
      assert.equal(client.state.spread.sort, 'origin');
      assert.equal(client.state.spread.descending, false);
      assert.equal(client.state.spread.selectedNode, 'public');
      const toast = nodes.get('#toast').children.at(-1);
      assert(toast.children.some(child => child.textContent.includes('Tìm thông tin nguồn gốc chuyển tiếp')));
    }
    const after = requests.length;
    await client.pollJobs();
    assert.equal(requests.slice(after).filter(request => request.url.pathname === '/api/spread/graph').length, 0, 'completion refresh happens once');
  }
  client.state.db = saved.db; client.state.view = 'spread'; client.state.params = new URLSearchParams('view=graph&min_count=2');
  await client.renderSpread();
  client.state.spread.selectedNode = 'telegram:channel:1';
  assert(!(await client.renderSpread()).includes('Đang lọc:'), 'a filter on a node id that no longer exists is dropped');
  assert.equal(client.state.spread.selectedNode, null);
  assert.deepEqual(JSON.parse(JSON.stringify(client.jobResultTarget({ kind: 'forward_origins' }))), {
    view: 'spread', params: { view: 'graph' }, label: 'Xem đồ thị chuyển tiếp',
  });
  client.stopPoll();
  Object.assign(client.state, { view: saved.view, params: saved.params, db: saved.db, spread: saved.spread, jobs: saved.jobs, me: saved.me });
  client.state.bootstrap.accounts_enabled = saved.accounts;
  location.hash = saved.hash;
  fixtures.jobs = saved.jobsFixture; fixtures.spread = saved.spreadFixture;
}
console.log('PASS forward origins metadata, safe links, roles, collection, job posting/busy and graph-only completion refresh');

// Bilingual model text remains escaped; translation is an explicit admin job.
{
  const saved = { bootstrap: client.state.bootstrap, me: client.state.me, images: client.state.images, videos: client.state.videos, db: client.state.db };
  client.state.bootstrap = { ...saved.bootstrap, accounts_enabled: true, config: { vision_remote: true } };
  client.state.me = { role: 'admin' };
  client.state.db = 'fixture.db';
  const analysis = { id: 77, status: 'ready', vision_translatable: true, frames: [{ timestamp: 0, url: '/api/media?path=frame.jpg' }],
    vision: { status: 'success', frames: [{ timestamp: 0, description: 'Original scene', description_vi: hostile },
      ...Array.from({ length: 21 }, (_, i) => ({ timestamp: i + 1, description: 'Untranslated scene' }))] } };
  let prompt = '';
  const oldConfirm = context.window.confirm;
  context.window.confirm = text => { prompt = text; return confirmed; };
  for (const kind of ['image', 'video']) {
    client.state.bootstrap.config.vision_remote = kind === 'image';
    const details = kind === 'image' ? client.imageDetails : client.videoDetails;
    const html = details(analysis, []);
    assert(html.includes('vision-bilingual') && html.indexOf('Tiếng Việt') < html.indexOf('Tiếng Anh (bản gốc)'));
    assert(html.includes('Original scene') && !html.includes('<script id=pwn>') && html.includes('&lt;script'));
    assert(html.includes(`data-action="${kind}-translate"`));
    assert(!details({ ...analysis, vision_translatable: false }, []).includes(`data-action="${kind}-translate"`));
    client.state[kind === 'image' ? 'images' : 'videos'] = { analyses: [analysis] };
    const target = { dataset: { action: `${kind}-translate`, id: '77' }, tagName: 'BUTTON' };
    target.closest = selector => selector === '[data-action]' ? target : null;
    client.state.me = { role: 'viewer' };
    assert(!details(analysis, []).includes(`data-action="${kind}-translate"`));
    const beforeViewer = requests.length;
    await client.handleAction({ target });
    assert.equal(requests.length, beforeViewer, 'viewer cannot submit translation');
    client.state.me = { role: 'admin' };
    confirmed = false;
    const beforeCancel = requests.length;
    await client.handleAction({ target });
    assert.equal(requests.length, beforeCancel, 'cancel sends no request');
    assert(prompt.includes('không gửi ảnh') && prompt.includes('chi phí') && prompt.includes('2 yêu cầu'));
    confirmed = true;
    await client.handleAction({ target });
    const post = requests.slice(beforeCancel).find(r => r.url.pathname === '/api/jobs' && r.options.method === 'POST');
    assert(post, 'confirmed translation submits a job');
    assert.deepEqual(JSON.parse(post.options.body), { db: 'fixture.db', kind: `${kind}_translate`, params: { [`${kind}_id`]: 77, allow_remote: kind === 'image' } });
    const result = client.jobResultTarget({ kind: `${kind}_translate`, params: { [`${kind}_id`]: 77 } });
    assert.equal(result.view, kind);
    assert.equal(result.params.analysis, 77);
    assert.equal(result.params.tab, 'results');
    assert.equal(target.disabled, false);
  }
  assert(styles.includes('.vision-bilingual { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr))'));
  assert(styles.includes('@media (max-width: 899px) { .vision-bilingual { grid-template-columns: 1fr; } }'));
  client.stopPoll();
  context.window.confirm = oldConfirm;
  Object.assign(client.state, saved);
}
console.log('PASS bilingual image/video escaping, admin translation buttons, consent, batching budget and posted parameters');
