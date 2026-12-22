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
  const id = state.params.get('message') || origin.id || '';
  return `<form class="section-stack" data-form="content-search" data-db="${esc(state.db)}"><div class="form-grid">${field('content-search-message', 'Tin gốc #ID', textInput('content-search-message', 'message_id', id, 'type="number" min="1" step="1" required'))}${field('content-search-limit', 'Số kết quả mỗi phạm vi', textInput('content-search-limit', 'limit', 50, 'type="number" min="1" max="200" required'))}${field('content-search-query', 'Từ khoá tự chọn', textInput('content-search-query', 'query', '', 'maxlength="200"'))}</div>${origin.text ? `<div class="content-origin"><small>Tin gốc #${esc(origin.id)}${origin.channel ? ` · ${esc(origin.channel)}` : ''}${origin.posted_at ? ` · ${esc(date(origin.posted_at))}` : ''}</small><p class="spread-text">${esc(String(origin.text).slice(0, 240))}</p></div>` : ''}<fieldset class="analyze-group"><legend>Phạm vi tìm</legend>${check('content-search-joined', 'joined', 'Nhóm/kênh tài khoản đã tham gia', true)}${check('content-search-public', 'public', 'Bài đăng kênh công khai (dùng lượt tìm miễn phí mỗi ngày, không trả Stars)', false)}</fieldset>${check('content-search-save', 'save', 'Lưu các tin khớp vào CSDL', true)}<p class="muted">Telegram tìm theo từ; có thể bỏ sót diễn đạt lại. Nhóm chưa tham gia và nhóm kín ngoài tài khoản không hiển thị. Không đọc tin nhắn riêng, không lưu ID người gửi. Kết quả là đầu mối cần người duyệt. Tin trùng khớp/gần giống được lưu vào Lan truyền và có thể thêm vào Hồ sơ; tin một phần chỉ để đối chiếu.</p><p data-form-error class="field-error" role="alert" hidden></p><button class="btn btn--primary" type="submit">Tìm nơi khác có tin này</button></form>`;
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
  const reveal = Boolean(root?.querySelector?.('.content-search-table') && context && context.db === state.db && state.view === 'spread' && state.params.get('view') === 'search'
    && contentSearchReveal(context.detail?.search, context.db, context.detail?.hits, quiet));
  const graphHost = root?.querySelector?.('[data-content-graph]');
  if (graphHost) { drawContentGraph(graphHost, reveal); watchContentGraphSize(); }
  if (!reveal) return;
  root.querySelectorAll?.('.content-search-table tbody tr').forEach((row, index) => {
    const delay = Math.min(index, 9) * 60;
    if (index < 10) fxAnimate(row, [{ opacity: 0, transform: 'translateY(8px)' }, { opacity: 1, transform: 'translateY(0)' }], { duration: 320, delay, easing: fxEase('decel') });
    fxAnimate(row.querySelector?.('.content-match-fill'), [{ transform: 'scaleX(0)' }, { transform: 'scaleX(1)' }], { duration: 700, delay, easing: fxEase('decel') });
    if (row.dataset.searchExact === 'true') fxAnimate(row, [{ boxShadow: '0 0 0 0 rgba(47,111,163,0)' }, { boxShadow: '0 0 0 3px rgba(47,111,163,.4)' }, { boxShadow: '0 0 0 8px rgba(47,111,163,0)' }], { duration: 900, delay: delay + 320 });
  });
  root.querySelectorAll?.('[data-search-counts]').forEach(line => {
    if (line.dataset.searchCounts !== String(context.detail.search.id)) return;
    line.querySelectorAll?.('[data-search-count]').forEach(node => { node.innerHTML = fxCountMarkup(Number(node.dataset.searchCount), number); });
    fxCounts(line, number);
  });
}
// "Đường lan truyền": the origin source and every other place this search found, one node per source.
export function contentGraphModel(origin = {}, entity = {}, hits = [], busy = false) {
  const originKey = entity?.telegram_id ? `${entity.peer_type || ''}:${entity.telegram_id}` : '';
  const byKey = new Map();
  for (const hit of list(hits)) {
    const key = `${hit.peer_type || ''}:${hit.telegram_id}`;
    if (key === originKey) continue;
    const rank = { exact: 0, near: 1 }[hit.similarity] ?? 2;
    const item = byKey.get(key) || { id: key, label: String(hit.title || (hit.username ? `@${hit.username}` : hit.telegram_id)), forward: false, rank, count: 0 };
    item.forward ||= Boolean(hit.is_forward);
    item.rank = Math.min(item.rank, rank);
    item.count += 1;
    byKey.set(key, item);
  }
  const all = [...byKey.values()].sort((a, b) => b.forward - a.forward || a.rank - b.rank || b.count - a.count || a.label.localeCompare(b.label));
  return { origin: { id: 'origin', label: String(origin?.channel || entity?.title || entity?.username || 'Nguồn gốc'), message: origin?.id || '' }, targets: all.slice(0, 10), hidden: Math.max(0, all.length - 10), busy: Boolean(busy) };
}
const contentGraphClip = (text, room) => {
  const chars = Array.from(String(text)), limit = Math.max(4, Math.floor(room / 7));
  return chars.length > limit ? `${chars.slice(0, limit - 1).join('')}…` : chars.join('');
};
const CONTENT_GRAPH_RANK = ['trùng khớp', 'gần giống', 'một phần'];
export function contentGraphSvg(model, width) {
  const w = Math.max(280, Math.round(Number(width) || 520)), n = model.targets.length;
  const h = Math.max(220, Math.min(360, 48 + n * 34));
  const ox = 34, oy = n ? h / 2 : h / 2 - 12;
  const labelRoom = Math.min(180, Math.max(100, w * .34));
  const reach = Math.max(90, w - labelRoom - ox - 20);
  const spread = n > 1 ? (h - 60) / 2 : 0;
  const points = model.targets.map((target, i) => {
    const t = n > 1 ? i / (n - 1) * 2 - 1 : 0;
    return { ...target, x: ox + reach * (.8 + .2 * (1 - t * t)), y: oy + t * spread };
  });
  const kind = target => target.forward ? 'is-forward' : target.rank < 2 ? 'is-found' : 'is-found is-partial';
  const edges = points.map(target => `<line class="content-graph-edge ${kind(target)}" data-a="origin" data-b="${esc(target.id)}" x1="${ox}" y1="${oy.toFixed(1)}" x2="${target.x.toFixed(1)}" y2="${target.y.toFixed(1)}"/>`).join('');
  const nodes = points.map(target => `<g class="content-graph-node ${kind(target)}" data-node="${esc(target.id)}" data-action="content-search-node" data-id="${esc(target.id)}" tabindex="0" role="button" aria-label="${esc(`${target.label}: ${target.forward ? 'bản chuyển tiếp' : CONTENT_GRAPH_RANK[target.rank]}, ${target.count} bản. Bấm để xem dòng kết quả`)}"><title>${esc(target.label)}</title><circle cx="${target.x.toFixed(1)}" cy="${target.y.toFixed(1)}" r="8"/><text x="${(target.x + 14).toFixed(1)}" y="${(target.y + 4).toFixed(1)}">${esc(contentGraphClip(target.label, w - target.x - 22))}</text></g>`).join('');
  const ring = model.busy ? `<circle class="content-graph-ring" cx="${ox}" cy="${oy.toFixed(1)}" r="11" style="animation-delay:-${Date.now() % 1600}ms"/>` : '';
  const origin = `<g class="content-graph-node is-origin" data-node="origin" tabindex="0" aria-label="${esc(`Nguồn gốc: ${model.origin.label}`)}"><title>${esc(model.origin.label)}</title>${ring}<circle cx="${ox}" cy="${oy.toFixed(1)}" r="11"/><text x="${ox - 10}" y="${(oy + 28).toFixed(1)}">${esc(contentGraphClip(model.origin.label, Math.max(120, reach * .55)))}</text></g>`;
  return `<svg class="content-graph-svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" role="group" aria-label="Đường lan truyền${model.origin.message ? ` của tin #${esc(model.origin.message)}` : ''}">${edges}${origin}${nodes}</svg>`;
}
export function contentGraphPanel(model, searched = false) {
  const caption = model.targets.length
    ? 'Nét gạch dài là bản chuyển tiếp, nét chấm là nơi có cùng nội dung (đậm: trùng khớp hoặc gần giống, nhạt: một phần). Rê chuột hoặc Tab tới một nút để làm nổi nhánh; bấm để xem dòng kết quả.'
    : model.busy ? 'Đang tìm trên Telegram; các nơi tìm thấy sẽ hiện ở đây.'
      : searched ? 'Lượt tìm này chưa thấy nơi nào khác có tin.' : 'Bấm “Tìm nơi khác có tin này” để vẽ đường lan truyền.';
  return panel('Đường lan truyền', '', `<div class="content-graph" data-content-graph></div>${model.hidden ? `<p class="muted">+${number(model.hidden)} nguồn khác trong bảng kết quả.</p>` : ''}<p class="content-graph-cap">${caption}</p>`);
}
function contentGraphHighlight(svg, id) {
  svg.classList.toggle('is-dimmed', Boolean(id));
  svg.querySelectorAll('.is-hot').forEach(node => node.classList.remove('is-hot'));
  if (!id) return;
  svg.querySelectorAll('.content-graph-edge').forEach(edge => {
    if (id !== 'origin' && edge.dataset.b !== id) return;
    edge.classList.add('is-hot');
    svg.querySelector(`[data-node="${CSS.escape(edge.dataset.b)}"]`)?.classList.add('is-hot');
  });
  svg.querySelector(`[data-node="${CSS.escape(id)}"]`)?.classList.add('is-hot');
  svg.querySelector('[data-node="origin"]')?.classList.add('is-hot');
}
function drawContentGraph(host, reveal) {
  const model = state.contentGraph;
  if (!model || !host) return;
  host.innerHTML = contentGraphSvg(model, host.clientWidth);
  host.dataset.width = String(host.clientWidth);
  const svg = host.querySelector('svg');
  if (!svg || host.dataset.bound) return reveal && contentGraphReveal(svg);
  host.dataset.bound = 'true';
  const over = event => { const node = event.target.closest?.('.content-graph-node'); const current = host.querySelector('svg'); if (node && current) contentGraphHighlight(current, node.dataset.node); };
  const out = event => { const node = event.target.closest?.('.content-graph-node'); const current = host.querySelector('svg'); if (node && current && !node.contains(event.relatedTarget)) contentGraphHighlight(current, null); };
  host.addEventListener('pointerover', over); host.addEventListener('focusin', over);
  host.addEventListener('pointerout', out); host.addEventListener('focusout', out);
  host.addEventListener('keydown', event => {
    const node = event.target.closest?.('.content-graph-node[data-action]');
    if (node && ['Enter', ' '].includes(event.key)) { event.preventDefault(); contentSearchNode(node.dataset.id); }
  });
  if (reveal) contentGraphReveal(svg);
}
function contentGraphReveal(svg) {
  svg.querySelectorAll('.content-graph-node:not(.is-origin)').forEach((node, i) => fxAnimate(node, [{ transform: 'scale(0)', opacity: 0 }, { transform: 'scale(1)', opacity: 1 }], { duration: 480, delay: 200 + i * 120, easing: fxEase('spring') }));
  svg.querySelectorAll('.content-graph-edge').forEach((edge, i) => fxAnimate(edge, [{ opacity: 0 }, { opacity: 1 }], { duration: 420, delay: 120 + i * 120 }));
}
let contentGraphResize = null;
function watchContentGraphSize() {
  if (contentGraphResize || typeof window === 'undefined' || !window.addEventListener) return;
  contentGraphResize = () => {
    clearTimeout(contentGraphResize.timer);
    contentGraphResize.timer = setTimeout(() => {
      const host = document.querySelector?.('[data-content-graph]');
      if (host && host.dataset.width !== String(host.clientWidth)) drawContentGraph(host, false);
    }, 120);
  };
  window.addEventListener('resize', contentGraphResize);
}
export function contentSearchNode(id) {
  const rows = [...document.querySelectorAll('.content-search-table tbody tr')].filter(row => row.dataset.hitSource === id);
  if (!rows.length) return;
  rows[0].scrollIntoView?.({ behavior: fxOn() ? 'smooth' : 'auto', block: 'center' });
  rows.forEach(row => fxAnimate(row, [{ backgroundColor: 'rgba(47,111,163,.16)' }, { backgroundColor: 'rgba(47,111,163,0)' }], { duration: 1200, delay: 250 }, 'minimal'));
}
export function contentSearchHits(hits) {
  if (!list(hits).length) return empty('Chưa có bản sao phù hợp', 'Telegram có thể chưa lập chỉ mục hoặc dùng từ khác. Thử từ khoá tự chọn.');
  return `<div class="table-wrap"><table class="data-table content-search-table"><caption>Các bản sao cần đối chiếu</caption><thead><tr>${['Mức khớp', 'Nguồn', 'Phạm vi', 'Thời gian', 'Người gửi / Chuyển tiếp', 'Nội dung', 'Thao tác'].map(label => `<th scope="col">${label}</th>`).join('')}</tr></thead><tbody>${hits.map(hit => {
    const label = hit.similarity === 'exact' ? 'Trùng khớp' : hit.similarity === 'near' ? 'Gần giống' : `Một phần ${number(Math.round(hit.containment * 100))}%`;
    const percent = hit.similarity === 'exact' ? 100 : Math.round(Math.max(0, Math.min(1, Number(hit.containment) || 0)) * 100);
    const url = externalUrl(hit.url);
    return `<tr data-search-exact="${hit.similarity === 'exact'}" data-hit-source="${esc(`${hit.peer_type || ''}:${hit.telegram_id}`)}"><td data-label="Mức khớp">${badge(label, hit.similarity === 'partial' ? 'warning' : 'blue')}<div class="content-match" role="meter" aria-label="Mức khớp" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}"><span class="content-match-track"><span class="content-match-fill" style="width:${percent}%"></span></span><span>${percent}%</span></div></td><td data-label="Nguồn"><strong>${esc(hit.title)}</strong>${hit.username ? `<div>@${esc(hit.username)}</div>` : ''}<div class="source-meta">${hit.is_broadcast ? 'Kênh' : 'Nhóm'} · ${esc(hit.telegram_id)}</div>${badge(hit.collected_source ? 'Đã thu thập' : 'Chưa thu thập', hit.collected_source ? 'neutral' : 'warning')}</td><td data-label="Phạm vi">${list(hit.scopes).map(scope => scope === 'joined' ? 'Đã tham gia' : 'Kênh công khai').join(' · ')}</td><td data-label="Thời gian">${esc(date(hit.posted_at))}</td><td data-label="Người gửi / Chuyển tiếp">${hit.same_sender ? `${badge('Cùng người gửi', 'blue')}<span class="source-meta">${hit.same_sender_basis === 'telegram_id' ? 'cùng tài khoản' : 'trùng tên hiển thị'}</span>` : ''}${hit.is_forward ? badge('Chuyển tiếp') : ''}</td><td data-label="Nội dung">${esc(String(hit.snippet || '').slice(0, 280))}</td><td data-label="Thao tác"><div class="section-stack">${url ? `<a class="btn btn--secondary" href="${esc(url)}" target="_blank" rel="noopener noreferrer">Mở trên Telegram</a>` : ''}${hit.saved ? button('Xem tin đã lưu', 'message', `data-id="${esc(hit.saved_message_row_id)}"`) : ''}${button('Thu thập nguồn này', 'content-search-collect', `data-id="${esc(hit.id)}"`)}</div></td></tr>`;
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
  let entity = {};
  const selected = legacy ? '' : state.params.get('search') || data.searches?.[0]?.id;
  const detail = selected ? await api(`spread/searches/${encodeURIComponent(selected)}`, { signal }) : { hits: [] };
  const originId = /^[1-9][0-9]*$/.test(message) ? message : detail.search?.message_row_id;
  if (originId) {
    try { ({ message: origin = {}, entity = {} } = await api(`messages/${originId}`, { signal })); }
    catch (error) { if (originId === message || signal?.aborted) throw error; } // a purged origin only loses its label
  }
  if (!signal?.aborted && db === state.db) state.contentSearch = { db, data, detail };
  const latestPublic = list(data.searches).find(item => item.public_quota);
  const recentItems = list(data.searches).map(item => `<li>${button(`#${item.id} · ${CONTENT_SEARCH_STATUS[item.status] || item.status} · ${date(item.created_at)}`, 'content-search-select', `data-id="${esc(item.id)}" data-message="${esc(item.message_row_id)}"`)}<span class="muted" data-search-counts="${esc(item.id)}"> <span data-search-count="${Number(item.exact_count) || 0}">${number(item.exact_count)}</span> trùng khớp · <span data-search-count="${Number(item.near_count) || 0}">${number(item.near_count)}</span> gần giống · <span data-search-count="${Number(item.partial_count) || 0}">${number(item.partial_count)}</span> một phần</span>${item.error_code ? `<p class="muted">${esc(contentSearchError(item.error_code))}</p>` : ''}</li>`);
  const recent = recentSearchList(recentItems, list(data.searches).findIndex(item => String(item.id) === String(selected)));
  const search = detail.search;
  const errors = search ? Object.values(search.stats?.errors || {}).map(error => `<p class="muted">${esc(contentSearchError(error))}</p>`).join('') : '';
  const busy = state.jobs.find(job => job.kind === 'content_search' && job.params?.db === db && ['queued', 'running', 'cancelling'].includes(job.status) && (!message || String(job.params?.message_id) === message));
  const graph = contentGraphModel(origin, entity, detail.hits, Boolean(busy));
  if (!signal?.aborted && db === state.db) state.contentGraph = graph;
  return `<div class="section-stack"><div class="content-search-top">${panel('Tìm ngoài nguồn đã thu thập', '', filters + upgrade + contentSearchForm(origin))}${contentGraphPanel(graph, Boolean(search))}</div>${panel('Các lượt tìm gần đây', '', `${contentSearchBusy(busy)}${contentSearchQuota(latestPublic?.public_quota)}${recent || '<p class="muted">Chưa có lượt tìm.</p>'}`)}${panel(search ? `Kết quả lượt #${search.id} · ${CONTENT_SEARCH_STATUS[search.status] || search.status}` : 'Kết quả', '', `${errors}${search?.queries ? `<p class="muted">Từ khoá: ${esc(search.queries.join(' · '))}</p>` : ''}${contentSearchQuota(search?.public_quota)}${contentSearchHits(detail.hits)}`)}</div>`;
}
export const RECENT_SEARCHES_VISIBLE = 3;
// Newest searches stay visible; older ones collapse. The selected search is never hidden.
export function recentSearchList(items, selectedIndex = -1) {
  if (!items.length) return '';
  const shown = items.slice(0, RECENT_SEARCHES_VISIBLE), hidden = items.slice(RECENT_SEARCHES_VISIBLE);
  const head = `<ul class="section-stack">${shown.join('')}</ul>`;
  if (!hidden.length) return head;
  const open = state.recentSearchesOpen === true || selectedIndex >= RECENT_SEARCHES_VISIBLE;
  return `${head}<details class="recent-searches-more" data-recent-searches${open ? ' open' : ''}><summary><span class="recent-searches-more-closed">Xem thêm ${hidden.length} lượt cũ hơn</span><span class="recent-searches-more-open">Thu gọn</span></summary><ul class="section-stack">${hidden.join('')}</ul></details>`;
}
export async function contentSearchAction(action, target) {
  if (!action.startsWith('content-search-')) return false;
  if (action === 'content-search-open') {
    if (!canAdmin()) return true;
    ++state.drawerRevision;
    fxCloseDialog($('#drawer'));
    await navigate('spread', { view: 'search', message: target.dataset.id });
  } else if (action === 'content-search-node') {
    contentSearchNode(target.dataset.id);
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
