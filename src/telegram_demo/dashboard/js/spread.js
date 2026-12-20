import { fxAnimate, fxDone, fxEase, fxOn, fxOpenDialog } from './fx.js';
import { renderContentSearch } from './content_search.js';
import { $, badge, button, canAdmin, canReview, check, date, empty, esc, field, list, number, panel, selectOptions, state, textInput, toast } from './common.js';
import { api } from './api.js';
import { postJob, schedulePoll } from './jobs.js';
import { navigate } from '../app.js';

// 295.4 → "4 giờ 55 phút"; dưới 1 phút → "dưới 1 phút".
function spreadDuration(minutes) {
  const total = Math.round(Number(minutes) || 0);
  if (total < 1) return 'dưới 1 phút';
  const days = Math.floor(total / 1440), hours = Math.floor((total % 1440) / 60), mins = total % 60;
  return [days && `${days} ngày`, hours && `${hours} giờ`, mins && `${mins} phút`].filter(Boolean).join(' ');
}

export function spreadFilters(view) {
  const views = [['clusters', 'Cụm nội dung'], ['graph', 'Chuyển tiếp'], ['operators', 'Chung người vận hành'], ['search', 'Tìm ngoài nguồn đã thu thập']];
  const selector = field('spread-view', 'Góc nhìn', `<select id="spread-view" name="view">${selectOptions(views, view)}</select>`);
  if (view === 'search') return `<form class="toolbar" data-form="spread-filter">${selector}<button type="submit" class="btn btn--secondary">Đổi góc nhìn</button></form>`;
  const input = (name, label, value, attrs = '') => field(`spread-${name}`, label, textInput(`spread-${name}`, name, value, attrs));
  const minimum = input('min_sources', 'Số nguồn tối thiểu', state.params.get('min_sources') || 2, `type="number" min="2" max="${view === 'operators' ? 1000 : 1000000}" required`);
  const extra = view === 'operators'
    ? minimum + check('spread-include-posts', 'include_posts', 'Tính cả liên hệ trong bài đăng', state.params.get('include_posts') !== '0') + input('limit', 'Số liên hệ tối đa', state.params.get('limit') || 100, 'type="number" min="1" max="500" required')
    : view === 'clusters'
      ? minimum + input('max_hamming', 'Khoảng cách SimHash', state.params.get('max_hamming') || 3, 'type="number" min="0" max="3" required') + input('limit', 'Số cụm tối đa', state.params.get('limit') || 50, 'type="number" min="1" max="500" required')
      : input('min_count', 'Số lần chuyển tiếp tối thiểu', state.params.get('min_count') || 1, 'type="number" min="1" max="1000000000" required');
  const note = view === 'operators'
    ? 'Đầu mối: các nguồn công bố cùng một liên hệ (username, bot, link mời) trong phần giới thiệu hoặc bài tự đăng — có thể cùng người vận hành, chưa phải bằng chứng. Bài chuyển tiếp không được tính.'
    : 'Cụm mặc định trong 30 ngày gần nhất. SimHash không phát hiện diễn đạt lại; các kết quả là đầu mối để người duyệt đối chiếu, chưa chứng minh phối hợp.';
  return `<form class="section-stack" data-form="spread-filter"><div class="form-grid">${selector}${input('since', 'Từ ngày', (state.params.get('since') || '').slice(0, 10), 'type="date"')}${input('until', 'Đến ngày', (state.params.get('until') || '').slice(0, 10), 'type="date"')}${extra}</div><p class="muted">${esc(note)}</p><p data-form-error class="field-error" role="alert" hidden></p><button class="btn btn--secondary" type="submit">Xem lan truyền</button></form>`;
}
export function operatorsMarkup(data) {
  const coverage = data.coverage || {};
  const coverageLine = `<p class="muted">Đã có giới thiệu của ${number(coverage.with_about)}/${number(coverage.sources)} nguồn.${Number(coverage.with_about) < Number(coverage.sources) ? ' Thu thập lại nguồn để lấy giới thiệu còn thiếu.' : ''}</p>`;
  if (!list(data.contacts).length) return coverageLine + empty('Chưa thấy liên hệ dùng chung', 'Cần phần giới thiệu hoặc bài tự đăng của ít nhất hai nguồn có cùng liên hệ.');
  const clusters = list(data.clusters).map(cluster => `<article class="spread-card"><div class="quick-actions">${badge(`${number(list(cluster.sources).length)} nguồn`, 'blue')}</div><div class="quick-actions">${list(cluster.sources).map(source => badge(source.label)).join('')}</div><p class="muted">Qua: ${esc(list(cluster.contacts).join(', '))}</p></article>`).join('');
  const rows = list(data.contacts).map(contact => {
    const kind = { bot: 'Bot', invite: 'Link mời', phone: 'Số điện thoại' }[contact.kind];
    const common = contact.common ? '<span class="badge neutral" title="Xuất hiện ở nhiều nguồn — có thể chỉ là kênh/bot lớn">Phổ biến</span>' : '';
    const sources = list(contact.sources).map(source => `<div>${esc(source.label)}${source.in_about ? ' · giới thiệu' : ''}${source.posts ? ` · ${number(source.posts)} bài` : ''}${list(source.sample_message_ids).length ? button('Mở chi tiết tin nhắn', 'message', `data-id="${esc(source.sample_message_ids[0])}"`) : ''}</div>`).join('');
    return `<tr><td class="text-cell">${esc(contact.display)} ${kind ? badge(kind) : ''} ${common}${contact.target_source ? '<div class="muted">cũng là nguồn đã thu thập</div>' : ''}</td><td>${number(list(contact.sources).length)}</td><td>${esc(contact.strength)}</td><td class="text-cell">${sources}</td></tr>`;
  }).join('');
  return `${coverageLine}<h3>Nhóm nguồn có thể chung người vận hành</h3>${clusters}<h3>Liên hệ dùng chung</h3><div class="table-wrap"><table class="data-table"><thead><tr><th scope="col">Liên hệ</th><th scope="col">Số nguồn</th><th scope="col">Độ mạnh</th><th scope="col">Nguồn</th></tr></thead><tbody>${rows}</tbody></table></div>`;
}
export function clusterMarkup(cluster) {
  const snippet = String(cluster.representative_text || '');
  return `<article class="spread-card"><div class="quick-actions">${badge(`${number(cluster.source_count)} nguồn`, 'blue')}${badge(`${number(cluster.flagged_count)} tin cần duyệt`, cluster.flagged_count ? 'warning' : 'neutral')}${badge(`Điểm tối đa ${number(cluster.max_heuristic_score)}`)}</div><p class="spread-text">${esc(snippet.slice(0, 320))}${snippet.length > 320 ? '…' : ''}</p><div class="quick-actions">${list(cluster.sources).map(source => badge(source.label)).join('')}</div><p class="muted">Đầu tiên: ${esc(cluster.first_appearance?.source?.label)} · ${esc(date(cluster.first_appearance?.posted_at))}<br>Thời gian lan truyền: ${esc(spreadDuration(cluster.time_to_spread_minutes))} · ${number(cluster.message_count)} tin</p>${button('Xem dòng thời gian', 'spread-cluster', `data-id="${esc(cluster.id)}"`)}${button('Tìm thêm ngoài nguồn', 'content-search-open', `data-id="${esc(cluster.timeline?.[0]?.message_row_id || cluster.id)}"`)}</article>`;
}
export function spreadTimeline(cluster) {
  return `<h2 id="spread-dialog-title">Dòng thời gian lan truyền</h2><p class="muted">Nội dung tương tự là đầu mối cần kiểm tra, chưa chứng minh phối hợp. Cụm có thể nối qua các bản sửa gần nhau.</p><pre class="detail-text">${esc(String(cluster.representative_text || '').slice(0, 16000))}</pre>${canReview() ? button('Thêm cả cụm vào hồ sơ', 'case-pick', `data-ids="${esc(list(cluster.timeline).map(item => item.message_row_id).join(','))}"`) : ''}<ol class="spread-timeline">${list(cluster.timeline).map(item => `<li><strong>${esc(item.source?.label)}</strong><p class="muted">${esc(date(item.posted_at))} · Telegram ${esc(item.message_id)}</p>${button('Mở chi tiết tin nhắn', 'message', `data-id="${esc(item.message_row_id)}"`)}</li>`).join('')}</ol>`;
}
function spreadGraphShownEdges(data) {
  const compare = (a, b) => String(a) < String(b) ? -1 : String(a) > String(b) ? 1 : 0;
  return [...list(data.edges)].sort((a, b) => (Number(b.count) - Number(a.count)) || compare(a.origin, b.origin) || compare(a.target, b.target)).slice(0, 40);
}
// Pure layout: remove DFS back edges for layering only; still draw every shown edge.
// Roots are visited first, then remaining ids in lexical order to break cycles consistently.
export function spreadGraphLayout(data, width = 800, height = 360) {
  const containerWidth = Math.max(1, Number(width) || 800), h = Math.max(320, Math.min(420, Number(height) || 360));
  const compare = (a, b) => String(a) < String(b) ? -1 : String(a) > String(b) ? 1 : 0;
  const allEdges = list(data.edges);
  const edges = spreadGraphShownEdges(data);
  const shownIds = new Set(edges.flatMap(edge => [String(edge.origin), String(edge.target)]));
  const metadata = new Map(list(data.nodes).map(node => [String(node.id), node]));
  const nodes = [...shownIds].sort(compare).map(id => ({ id, collected: metadata.get(id)?.collected, label: String(metadata.get(id)?.label ?? id), incoming: 0, outgoing: 0, layer: 0 }));
  const byId = new Map(nodes.map(node => [node.id, node]));
  allEdges.forEach(edge => {
    const count = Math.max(0, Number(edge.count) || 0);
    if (byId.has(String(edge.origin))) byId.get(String(edge.origin)).outgoing += count;
    if (byId.has(String(edge.target))) byId.get(String(edge.target)).incoming += count;
  });
  const outgoing = new Map(nodes.map(node => [node.id, []]));
  const incoming = new Map(nodes.map(node => [node.id, []]));
  edges.forEach(edge => { outgoing.get(String(edge.origin)).push(String(edge.target)); incoming.get(String(edge.target)).push(String(edge.origin)); });
  outgoing.forEach(ids => ids.sort(compare));
  const visited = new Map(), dag = new Map(nodes.map(node => [node.id, []]));
  const visit = id => {
    visited.set(id, 1);
    outgoing.get(id).forEach(next => {
      if (visited.get(next) === 1) return;
      dag.get(id).push(next);
      if (!visited.has(next)) visit(next);
    });
    visited.set(id, 2);
  };
  nodes.filter(node => !incoming.get(node.id).length).forEach(node => { if (!visited.has(node.id)) visit(node.id); });
  nodes.forEach(node => { if (!visited.has(node.id)) visit(node.id); });
  const parents = new Map(nodes.map(node => [node.id, []]));
  dag.forEach((ids, id) => ids.forEach(next => parents.get(next).push(id)));
  const pending = new Map(nodes.map(node => [node.id, parents.get(node.id).length]));
  const ready = nodes.filter(node => !pending.get(node.id));
  for (let i = 0; i < ready.length; i++) {
    const node = ready[i];
    dag.get(node.id).forEach(id => {
      const next = byId.get(id);
      next.layer = Math.max(next.layer, node.layer + 1);
      pending.set(id, pending.get(id) - 1);
      if (!pending.get(id)) ready.push(next);
    });
  }
  const layers = [];
  nodes.forEach(node => { (layers[node.layer] ||= []).push(node); });
  const rank = new Map();
  layers.forEach(layer => {
    const barycentre = node => {
      const ids = parents.get(node.id);
      return ids.length ? ids.reduce((sum, id) => sum + rank.get(id), 0) / ids.length : .5;
    };
    layer.sort((a, b) => barycentre(a) - barycentre(b) || compare(a.id, b.id));
    layer.forEach((node, index) => rank.set(node.id, (index + .5) / layer.length));
  });
  const maxTotal = Math.max(1, ...nodes.map(node => node.incoming + node.outgoing));
  const perColumn = Math.max(1, Math.floor((h - 58) / 46)), columns = [];
  // Split only after ranking the whole layer, so the next layer keeps its barycentre order.
  layers.forEach(layer => {
    for (let index = 0; index < layer.length; index += perColumn) columns.push(layer.slice(index, index + perColumn));
  });
  const count = columns.length;
  const w = Math.max(containerWidth, count > 1 ? (count - 1) * 120 + 2 * 70 : 232);
  // Labels are centred under their nodes, so the outer margin must hold half a label (plus 6px):
  // full 220px labels need 116px; mid widths give every column an equal cell; tight graphs keep 70px.
  let margin = 70, columnGap = count > 1 ? (w - 2 * 70) / (count - 1) : 0;
  if (count > 1 && w / count >= 232) { margin = 116; columnGap = (w - 2 * 116) / (count - 1); }
  else if (count > 1 && w / count > 140) { columnGap = w / count; margin = columnGap / 2; }
  const labelWidth = count > 1 ? Math.min(220, columnGap - 12) : 220;
  columns.forEach((column, columnIndex) => column.forEach((node, row) => {
    node.x = count === 1 ? w / 2 : margin + columnIndex * columnGap;
    node.y = 24 + (row + .5) * (h - 34 - 24) / column.length;
    node.radius = 6 + 10 * Math.sqrt((node.incoming + node.outgoing) / maxTotal);
    node.origin = node.outgoing > 0 && node.incoming === 0;
    node.labelWidth = labelWidth;
    const limit = Math.floor(labelWidth / 6.6);
    const chars = Array.from(node.label);
    node.shortLabel = chars.length > limit ? chars.slice(0, limit - 1).join('') + '…' : node.label;
  }));
  return { width: w, height: h, nodes, edges, layers: layers.map(layer => layer.map(node => node.id)), note: allEdges.length > 40 ? `Hiển thị 40/${allEdges.length} cạnh nhiều nhất; bảng bên dưới có đủ.` : '' };
}
export function spreadGraphSvg(layout) {
  const byId = new Map(layout.nodes.map(node => [node.id, node]));
  const maxCount = Math.max(1, ...layout.edges.map(edge => Number(edge.count) || 0));
  const lines = layout.edges.map(edge => {
    const a = byId.get(String(edge.origin)), b = byId.get(String(edge.target));
    let path;
    if (a === b) path = `M ${a.x - a.radius * .7} ${a.y - a.radius * .7} C ${a.x - 32} ${a.y - 34} ${a.x + 32} ${a.y - 34} ${a.x + a.radius * .7} ${a.y - a.radius * .7}`;
    else {
      const dx = b.x - a.x, dy = b.y - a.y;
      const cx = Math.max(8, Math.min(layout.width - 8, (a.x + b.x) / 2 - Math.max(-26, Math.min(26, dy * .12))));
      const cy = Math.max(8, Math.min(layout.height - 8, (a.y + b.y) / 2 + Math.max(-26, Math.min(26, dx * .12))));
      const start = Math.hypot(cx - a.x, cy - a.y) || 1, end = Math.hypot(b.x - cx, b.y - cy) || 1;
      const ra = Math.min(a.radius + 2, start * .65), rb = Math.min(b.radius + 7, end * .65);
      path = `M ${a.x + (cx - a.x) * ra / start} ${a.y + (cy - a.y) * ra / start} Q ${cx} ${cy} ${b.x - (b.x - cx) * rb / end} ${b.y - (b.y - cy) * rb / end}`;
    }
    const share = Math.max(0, Math.min(1, Number(edge.flagged_share) || 0));
    return `<path class="spread-network-edge" data-origin="${esc(a.id)}" data-target="${esc(b.id)}" d="${path}" stroke-width="${1 + 4 * Math.sqrt(Math.max(0, Number(edge.count) || 0) / maxCount)}" style="--spread-flagged:${share * 100}%" marker-end="url(#spread-arrow)"><title>${esc(a.label)} → ${esc(b.label)}: ${number(edge.count)} tin; ${number(share * 100)}% cần duyệt; đầu tiên: ${esc(date(edge.first_at))}; cuối cùng: ${esc(date(edge.last_at))}</title></path>`;
  }).join('');
  const circles = layout.nodes.map(node => {
    const uncollected = node.collected === false;
    const label = node.label + (uncollected ? ' · chưa thu thập' : '');
    return `<g class="spread-network-node${node.origin ? ' spread-network-origin' : ''}${uncollected ? ' spread-network-uncollected' : ''}" data-action="spread-node" data-node="${esc(node.id)}" data-layer="${node.layer}" tabindex="0" role="button" aria-pressed="false" aria-label="${esc(label)}: ${number(node.outgoing)} tin chuyển tiếp đi, ${number(node.incoming)} tin nhận"><title>${esc(label)}</title><circle cx="${node.x}" cy="${node.y}" r="${node.radius}"/><text x="${node.x}" y="${node.y + node.radius + 13}" text-anchor="middle" data-label-width="${node.labelWidth}">${esc(node.shortLabel)}</text></g>`;
  }).join('');
  return `<svg class="spread-graph" width="${layout.width}" height="${layout.height}" viewBox="0 0 ${layout.width} ${layout.height}" role="group" aria-labelledby="spread-graph-title"><title id="spread-graph-title">Chuyển tiếp từ nguồn gốc đến nguồn đăng lại; mũi tên chỉ hướng. Chọn một nguồn để lọc bảng.</title><defs><marker id="spread-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" markerUnits="userSpaceOnUse" orient="auto"><path d="M 0 0 L 10 5 L 0 10 z"/></marker></defs><g class="spread-edges">${lines}</g><g class="spread-nodes">${circles}</g></svg>`;
}
export function spreadGraphRows(data, selectedNode = null) {
  return list(data.edges).filter(edge => selectedNode === null || String(edge.origin) === selectedNode || String(edge.target) === selectedNode);
}
// Only Telegram HTTPS links from graph metadata may become external links.
export function spreadTelegramLink(url, label) {
  return typeof url === 'string' && /^https:\/\/t\.me\/[^\s]*$/u.test(url)
    ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>` : '';
}
export function spreadOriginMarkup(node, edge) {
  if (!node) return esc(node?.label);
  const details = [];
  const username = String(node.username || '').replace(/^@/, '');
  if (node.visibility === 'public' && username) {
    details.push(spreadTelegramLink(node.url, `@${username}`) || esc(`@${username}`));
  }
  if (node.subscribers !== undefined && node.subscribers !== null) details.push(`${number(node.subscribers)} người theo dõi`);
  if (node.collected === false) details.push(badge('Chưa thu thập'));
  if (node.visibility === 'private') details.push('<span class="muted">Không có username công khai</span>');
  const post = spreadTelegramLink(edge.origin_post_url, 'Bài gốc');
  if (post) details.push(post);
  return esc(node.label) + (details.length ? `<div class="spread-origin-details">${details.join('')}</div>` : '');
}
export function spreadEdgeActions(node, edge) {
  const username = String(node?.username || '').replace(/^@/, '');
  const actions = [
    node?.collected === false && node.visibility === 'public' && username
      ? button('Thu thập nguồn gốc', 'source-collect', `data-handle="${esc('@' + username)}" data-label="${esc(node.label)}"`) : '',
    edge.sample_message_id != null ? button('Tìm nơi khác có tin này', 'content-search-open', `data-id="${esc(edge.sample_message_id)}"`) : '',
  ].join('');
  return actions ? `<div class="spread-edge-actions">${actions}</div>` : '<span class="muted">—</span>';
}
export function spreadOriginsBusy() {
  return state.jobs.find(job => job.kind === 'forward_origins' && job.params?.db === state.db && ['queued', 'running', 'cancelling'].includes(job.status));
}
export function spreadOriginsNotice(data) {
  const origins = new Set(spreadGraphShownEdges(data).map(edge => String(edge.origin)));
  const count = list(data.nodes).filter(node => origins.has(String(node.id)) && node.needs_lookup).length;
  if (!count) return '';
  const action = spreadOriginsBusy() ? '<p class="muted" role="status">Đang tìm thông tin nguồn gốc…</p>' : button('Tìm thông tin nguồn gốc', 'spread-resolve-origins');
  return `<p>${number(count)} nguồn gốc chưa thu thập, chưa rõ có công khai hay không.</p>${action}<p class="muted">Chỉ đọc thông tin, không tham gia kênh nào.</p>`;
}
export function spreadTableMarkup(data, sort = 'count', descending = true, selectedNode = null) {
  const nodes = new Map(list(data.nodes).map(node => [node.id, node]));
  const labels = new Map(list(data.nodes).map(node => [node.id, node.label]));
  const key = ['origin', 'target', 'count', 'flagged_share', 'first_at', 'last_at'].includes(sort) ? sort : 'count';
  const ordered = spreadGraphRows(data, selectedNode).sort((a, b) => {
    const left = key === 'origin' || key === 'target' ? labels.get(a[key]) : a[key];
    const right = key === 'origin' || key === 'target' ? labels.get(b[key]) : b[key];
    return (typeof left === 'number' ? left-right : String(left || '').localeCompare(String(right || ''))) * (descending ? -1 : 1);
  });
  const headers = [['origin', 'Nguồn gốc'], ['target', 'Nguồn chuyển tiếp'], ['count', 'Số tin'], ['flagged_share', 'Tỷ lệ cần duyệt'], ['first_at', 'Đầu tiên'], ['last_at', 'Cuối cùng']].map(([name, label]) => `<th scope="col"${name === key ? ` aria-sort="${descending ? 'descending' : 'ascending'}"` : ''}>${button(label, 'spread-sort', `data-key="${name}"`)}</th>`).join('');
  const filter = selectedNode === null ? '' : `<div class="quick-actions spread-network-filter"><span role="status">Đang lọc: ${esc(list(data.nodes).find(node => String(node.id) === selectedNode)?.label ?? selectedNode)}</span>${button('Bỏ lọc', 'spread-clear-filter')}</div>`;
  return `${filter}<div class="table-scroll"><table class="spread-edge-table"><caption>Chuyển tiếp giữa nguồn — dùng tiêu đề cột để sắp xếp</caption><thead><tr>${headers}<th scope="col">Thao tác</th></tr></thead><tbody>${ordered.map(edge => `<tr><td>${spreadOriginMarkup(nodes.get(edge.origin), edge)}</td><td>${esc(labels.get(edge.target))}</td><td>${number(edge.count)}</td><td>${number(edge.flagged_share*100)}%</td><td>${esc(date(edge.first_at))}</td><td>${esc(date(edge.last_at))}</td><td>${spreadEdgeActions(nodes.get(edge.origin), edge)}</td></tr>`).join('')}</tbody></table></div>`;
}
export function graphMarkup(data, sort = 'count', descending = true, selectedNode = null) {
  const layout = spreadGraphLayout(data);
  return `<div id="spread-origins-notice">${spreadOriginsNotice(data)}</div>${layout.note ? `<p class="muted">${esc(layout.note)}</p>` : ''}<div id="spread-network" class="spread-network">${spreadGraphSvg(layout)}</div><div id="spread-table-results">${spreadTableMarkup(data, sort, descending, selectedNode)}</div>`;
}

let spreadGraphMount = null;
export function spreadGraphHighlight(host, id = null) {
  const neighbours = new Set(id === null ? [] : [id]);
  const edges = [...(host?.querySelectorAll?.('.spread-network-edge') || [])];
  edges.forEach(edge => {
    const hot = id !== null && (edge.dataset.origin === id || edge.dataset.target === id);
    edge.classList.toggle('is-hot', hot);
    if (hot) { neighbours.add(edge.dataset.origin); neighbours.add(edge.dataset.target); }
  });
  host?.classList?.toggle('is-dimmed', id !== null);
  host?.querySelectorAll?.('.spread-network-node').forEach(node => node.classList.toggle('is-hot', neighbours.has(node.dataset.node)));
}
export function stopSpreadGraph() {
  const mount = spreadGraphMount;
  if (!mount) return;
  spreadGraphMount = null;
  mount.observer?.disconnect();
  mount.animations.forEach(animation => animation.cancel?.());
  mount.handlers.forEach(([event, handler]) => mount.host.removeEventListener?.(event, handler));
  spreadGraphHighlight(mount.host);
}
export function mountSpreadGraph(root, { quiet = false } = {}) {
  stopSpreadGraph();
  const current = state.spread;
  const host = root?.querySelector?.('#spread-network');
  if (!host || state.view !== 'spread' || state.params.get('view') !== 'graph' || current?.view !== 'graph' || current.db !== state.db) return;
  const mount = { host, handlers: [], animations: new Set(), observer: null, size: '', hovered: null, focused: null };
  spreadGraphMount = mount;
  const track = animation => {
    if (!animation) return;
    mount.animations.add(animation);
    fxDone(animation).then(() => mount.animations.delete(animation));
  };
  const draw = (entrance = false) => {
    if (spreadGraphMount !== mount || host.isConnected === false) return;
    const layout = spreadGraphLayout(current.data, host.clientWidth, host.clientHeight);
    const size = `${layout.width}:${layout.height}`;
    if (size === mount.size) return;
    mount.size = size;
    mount.animations.forEach(animation => animation.cancel?.());
    mount.animations.clear();
    host.innerHTML = spreadGraphSvg(layout);
    spreadGraphHighlight(host, mount.hovered ?? mount.focused);
    host.querySelectorAll?.('.spread-network-node').forEach(node => {
      node.setAttribute('aria-pressed', String(node.dataset.node === current.selectedNode));
      const label = node.querySelector?.('text');
      // Wide glyphs can exceed the pure layout estimate; constrain them without measuring boxes.
      if (typeof label?.getComputedTextLength === 'function' && label.getComputedTextLength() > Number(label.dataset.labelWidth)) {
        label.setAttribute('textLength', label.dataset.labelWidth);
        label.setAttribute('lengthAdjust', 'spacingAndGlyphs');
      }
      if (!entrance && node.dataset.node === mount.focused) node.focus?.({ preventScroll: true });
      if (entrance && !quiet && fxOn()) track(fxAnimate(node, [{ transform: 'scale(0)' }, { transform: 'scale(1)' }], { duration: 480, delay: Number(node.dataset.layer) * 60, easing: fxEase('spring') }));
    });
    if (entrance && !quiet && fxOn()) host.querySelectorAll?.('.spread-network-edge').forEach(edge => track(fxAnimate(edge, [{ opacity: 0 }, { opacity: 1 }], { duration: 380 })));
  };
  const bind = (event, handler) => { host.addEventListener?.(event, handler); mount.handlers.push([event, handler]); };
  const nodeAt = target => target?.closest?.('.spread-network-node');
  const highlight = () => spreadGraphHighlight(host, mount.hovered ?? mount.focused);
  bind('pointerover', event => { const node = nodeAt(event.target); if (node) { mount.hovered = node.dataset.node; highlight(); } });
  bind('pointerout', event => { const node = nodeAt(event.target); if (node && !node.contains?.(event.relatedTarget)) { mount.hovered = null; highlight(); } });
  bind('pointerleave', () => { mount.hovered = null; mount.focused = null; highlight(); });
  bind('focusin', event => { const node = nodeAt(event.target); if (node) { mount.focused = node.dataset.node; highlight(); } });
  bind('focusout', event => { if (nodeAt(event.target)) { mount.focused = null; highlight(); } });
  bind('keydown', event => {
    if (event.key === 'Escape') { mount.hovered = null; mount.focused = null; highlight(); }
    const node = nodeAt(event.target);
    if (node && ['Enter', ' '].includes(event.key)) { event.preventDefault(); spreadAction('spread-node', node); }
  });
  draw(true);
  if (typeof window !== 'undefined' && typeof window.ResizeObserver === 'function') {
    mount.observer = new window.ResizeObserver(() => draw());
    mount.observer.observe(host);
  }
}
export async function renderSpread(signal) {
  stopSpreadGraph();
  const db = state.db;
  const view = ['graph', 'search', 'operators'].includes(state.params.get('view')) ? state.params.get('view') : 'clusters';
  if (view === 'search') return renderContentSearch(signal, spreadFilters(view));
  const params = new URLSearchParams();
  const keys = view === 'operators' ? ['since', 'until', 'min_sources', 'include_posts', 'limit'] : view === 'graph' ? ['since', 'until', 'min_count'] : ['since', 'until', 'min_sources', 'max_hamming', 'limit'];
  for (const key of keys) if (state.params.get(key)) params.set(key, state.params.get(key));
  const data = await api(`spread/${view}?${params}`, { signal });
  const previous = state.spread;
  const kept = previous?.db === db && previous.view === view && previous.filters === String(params) ? previous : {};
  // A resolved origin gets a new node id; a filter on the old id would show an empty table.
  const selectedNode = kept.selectedNode != null && spreadGraphRows(data, kept.selectedNode).length ? kept.selectedNode : null;
  const current = { db, view, data, filters: String(params), sort: kept.sort ?? 'count', descending: kept.descending ?? true, selectedNode };
  if (!signal?.aborted && db === state.db) state.spread = current;
  const content = !data.supported ? '<p class="muted">Database chưa hỗ trợ lan truyền. Nâng cấp bằng CLI thu thập hoặc db stats trước khi xem.</p>' : view === 'operators' ? operatorsMarkup(data) : view === 'clusters' ? list(data.clusters).map(clusterMarkup).join('') || empty('Chưa có cụm', 'Cần ít nhất hai nguồn trong khoảng thời gian đã chọn.') : list(data.edges).length ? graphMarkup(data, current.sort, current.descending, current.selectedNode) : empty('Chưa có chuyển tiếp', 'Chỉ thống kê nguồn gốc là kênh/nhóm đã ghi nhận.');
  return `<div class="section-stack">${panel('Phạm vi lan truyền', 'Chỉ phân tích nguồn kênh/nhóm; không tổng hợp theo tác giả.', spreadFilters(view))}${panel(view === 'operators' ? 'Chung người vận hành' : view === 'graph' ? 'Đồ thị chuyển tiếp' : 'Cụm nội dung tương tự', '', `<div id="spread-results">${content}</div>`)}</div>`;
}
export async function spreadAction(action, target) {
  if (!action.startsWith('spread-')) return false;
  const current = state.spread;
  if (!current || current.db !== state.db || state.view !== 'spread') return true;
  if (action === 'spread-resolve-origins' && current.view === 'graph' && state.params.get('view') === 'graph') {
    if (!canAdmin() || spreadOriginsBusy()) return true;
    await postJob('forward_origins', {});
    toast('Đã tiếp nhận tác vụ tìm thông tin nguồn gốc.');
    schedulePoll();
    if (state.spread === current && state.db === current.db && state.view === 'spread' && state.params.get('view') === 'graph') {
      const notice = $('#spread-origins-notice');
      if (notice) notice.innerHTML = spreadOriginsNotice(current.data);
    }
  } else if (action === 'spread-sort' && current.view === 'graph') {
    current.descending = current.sort === target.dataset.key ? !current.descending : false;
    current.sort = target.dataset.key;
    const table = $('#spread-table-results');
    if (table) {
      table.innerHTML = spreadTableMarkup(current.data, current.sort, current.descending, current.selectedNode);
      $(`[data-key="${current.sort}"]`, table)?.focus();
    }
  } else if (['spread-node', 'spread-clear-filter'].includes(action) && current.view === 'graph') {
    const selected = action === 'spread-node' ? target.dataset.node : null;
    if (selected !== null && !spreadGraphShownEdges(current.data).some(edge => String(edge.origin) === selected || String(edge.target) === selected)) return true;
    const previous = current.selectedNode;
    current.selectedNode = selected;
    const table = $('#spread-table-results');
    if (table) table.innerHTML = spreadTableMarkup(current.data, current.sort, current.descending, selected);
    spreadGraphMount?.host.querySelectorAll?.('.spread-network-node').forEach(node => {
      node.setAttribute('aria-pressed', String(node.dataset.node === selected));
      if (selected === null && node.dataset.node === previous) node.focus?.();
    });
  } else if (action === 'spread-cluster' && current.view === 'clusters') {
    const cluster = list(current.data.clusters).find(item => String(item.id) === target.dataset.id);
    if (!cluster) return true;
    ++state.drawerRevision; state.reviewPanel = null; state.drawerTrigger = target;
    const drawer = $('#drawer');
    drawer.setAttribute('aria-labelledby', 'spread-dialog-title');
    $('#drawer-content').innerHTML = spreadTimeline(cluster);
    fxOpenDialog(drawer);
  }
  return true;
}
export async function spreadForm(form, values) {
  if (form.dataset.form !== 'spread-filter') return false;
  const params = {};
  for (const [key, value] of Object.entries(values)) if (value !== '') params[key] = value;
  const includePosts = form.querySelector('[name="include_posts"]');
  if (params.view === 'operators' && includePosts) params.include_posts = includePosts.checked ? '1' : '0';
  // Date inputs express inclusive calendar days in UTC.
  if (params.until) params.until += 'T23:59:59.999Z';
  await navigate('spread', params);
  return true;
}
