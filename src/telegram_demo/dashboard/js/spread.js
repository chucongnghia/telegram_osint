import { fxOpenDialog } from './fx.js';
import { renderContentSearch } from './content_search.js';
import { $, badge, button, canReview, date, empty, esc, field, list, number, panel, selectOptions, state, textInput } from './common.js';
import { api } from './api.js';
import { navigate } from '../app.js';

// 295.4 → "4 giờ 55 phút"; dưới 1 phút → "dưới 1 phút".
function spreadDuration(minutes) {
  const total = Math.round(Number(minutes) || 0);
  if (total < 1) return 'dưới 1 phút';
  const days = Math.floor(total / 1440), hours = Math.floor((total % 1440) / 60), mins = total % 60;
  return [days && `${days} ngày`, hours && `${hours} giờ`, mins && `${mins} phút`].filter(Boolean).join(' ');
}

export function spreadFilters(view) {
  if (view === 'search') return `<form class="toolbar" data-form="spread-filter">${field('spread-view', 'Góc nhìn', `<select id="spread-view" name="view">${selectOptions([['clusters', 'Cụm nội dung'], ['graph', 'Chuyển tiếp'], ['search', 'Tìm ngoài nguồn đã thu thập']], view)}</select>`)}<button type="submit" class="btn btn--secondary">Đổi góc nhìn</button></form>`;
  const input = (name, label, value, attrs = '') => field(`spread-${name}`, label, textInput(`spread-${name}`, name, value, attrs));
  return `<form class="section-stack" data-form="spread-filter"><div class="form-grid">${field('spread-view', 'Góc nhìn', `<select id="spread-view" name="view">${selectOptions([['clusters', 'Cụm nội dung'], ['graph', 'Chuyển tiếp'], ['search', 'Tìm ngoài nguồn đã thu thập']], view)}</select>`)}${input('since', 'Từ ngày', (state.params.get('since') || '').slice(0, 10), 'type="date"')}${input('until', 'Đến ngày', (state.params.get('until') || '').slice(0, 10), 'type="date"')}${view === 'clusters' ? input('min_sources', 'Số nguồn tối thiểu', state.params.get('min_sources') || 2, 'type="number" min="2" max="1000000" required') + input('max_hamming', 'Khoảng cách SimHash', state.params.get('max_hamming') || 3, 'type="number" min="0" max="3" required') + input('limit', 'Số cụm tối đa', state.params.get('limit') || 50, 'type="number" min="1" max="500" required') : input('min_count', 'Số lần chuyển tiếp tối thiểu', state.params.get('min_count') || 1, 'type="number" min="1" max="1000000000" required')}</div><p class="muted">Cụm mặc định trong 30 ngày gần nhất. SimHash không phát hiện diễn đạt lại; các kết quả là đầu mối để người duyệt đối chiếu, chưa chứng minh phối hợp.</p><p data-form-error class="field-error" role="alert" hidden></p><button class="btn btn--secondary" type="submit">Xem lan truyền</button></form>`;
}
export function clusterMarkup(cluster) {
  const snippet = String(cluster.representative_text || '');
  return `<article class="spread-card"><div class="quick-actions">${badge(`${number(cluster.source_count)} nguồn`, 'blue')}${badge(`${number(cluster.flagged_count)} tin cần duyệt`, cluster.flagged_count ? 'warning' : 'neutral')}${badge(`Điểm tối đa ${number(cluster.max_heuristic_score)}`)}</div><p class="spread-text">${esc(snippet.slice(0, 320))}${snippet.length > 320 ? '…' : ''}</p><div class="quick-actions">${list(cluster.sources).map(source => badge(source.label)).join('')}</div><p class="muted">Đầu tiên: ${esc(cluster.first_appearance?.source?.label)} · ${esc(date(cluster.first_appearance?.posted_at))}<br>Thời gian lan truyền: ${esc(spreadDuration(cluster.time_to_spread_minutes))} · ${number(cluster.message_count)} tin</p>${button('Xem dòng thời gian', 'spread-cluster', `data-id="${esc(cluster.id)}"`)}${button('Tìm thêm ngoài nguồn', 'content-search-open', `data-id="${esc(cluster.timeline?.[0]?.message_row_id || cluster.id)}"`)}</article>`;
}
export function spreadTimeline(cluster) {
  return `<h2 id="spread-dialog-title">Dòng thời gian lan truyền</h2><p class="muted">Nội dung tương tự là đầu mối cần kiểm tra, chưa chứng minh phối hợp. Cụm có thể nối qua các bản sửa gần nhau.</p><pre class="detail-text">${esc(String(cluster.representative_text || '').slice(0, 16000))}</pre>${canReview() ? button('Thêm cả cụm vào hồ sơ', 'case-pick', `data-ids="${esc(list(cluster.timeline).map(item => item.message_row_id).join(','))}"`) : ''}<ol class="spread-timeline">${list(cluster.timeline).map(item => `<li><strong>${esc(item.source?.label)}</strong><p class="muted">${esc(date(item.posted_at))} · Telegram ${esc(item.message_id)}</p>${button('Mở chi tiết tin nhắn', 'message', `data-id="${esc(item.message_row_id)}"`)}</li>`).join('')}</ol>`;
}
export function graphMarkup(data, sort = 'count', descending = true) {
  const degree = new Map(list(data.nodes).map(node => [node.id, 0]));
  list(data.edges).forEach(edge => { for (const id of [edge.origin, edge.target]) degree.set(id, (degree.get(id) || 0) + edge.count); });
  const nodes = [...list(data.nodes)].sort((a, b) => (degree.get(b.id) - degree.get(a.id)) || String(a.id).localeCompare(String(b.id))).slice(0, 50);
  const labels = new Map(list(data.nodes).map(node => [node.id, node.label]));
  const positions = new Map(nodes.map((node, index) => {
    const angle = index * 2 * Math.PI / nodes.length - Math.PI / 2;
    return [node.id, { x: 500 + 355 * Math.cos(angle), y: 500 + 355 * Math.sin(angle) }];
  }));
  const edges = list(data.edges).filter(edge => positions.has(edge.origin) && positions.has(edge.target));
  const lines = edges.map(edge => {
    const a = positions.get(edge.origin), b = positions.get(edge.target);
    const dx = b.x-a.x, dy = b.y-a.y, distance = Math.hypot(dx, dy) || 1;
    const path = edge.origin === edge.target ? `M ${a.x-10} ${a.y-10} c -55 -65 65 -65 20 0` : `M ${a.x+dx*19/distance} ${a.y+dy*19/distance} Q ${(a.x+b.x)/2-dy*50/distance} ${(a.y+b.y)/2+dx*50/distance} ${b.x-dx*22/distance} ${b.y-dy*22/distance}`;
    return `<path d="${path}" stroke-width="${Math.min(9, 1 + Math.log2(1+edge.count))}" marker-end="url(#spread-arrow)"><title>${esc(labels.get(edge.origin))} → ${esc(labels.get(edge.target))}: ${number(edge.count)} tin; ${number(edge.flagged_share*100)}% cần duyệt</title></path>`;
  }).join('');
  const circles = nodes.map((node, index) => {
    const p = positions.get(node.id);
    return `<g><title>${esc(node.label)} · ${number(degree.get(node.id))} lượt</title><circle cx="${p.x}" cy="${p.y}" r="18"/><text x="${p.x}" y="${p.y+4}" text-anchor="middle" class="spread-node-index">${index+1}</text></g>`;
  }).join('');
  const legend = `<ol class="spread-legend" aria-label="Nguồn theo số trên sơ đồ">${nodes.map(node => `<li>${esc(node.label)}</li>`).join('')}</ol>`;
  const key = ['origin', 'target', 'count', 'flagged_share', 'first_at', 'last_at'].includes(sort) ? sort : 'count';
  const ordered = [...list(data.edges)].sort((a, b) => {
    const left = key === 'origin' || key === 'target' ? labels.get(a[key]) : a[key];
    const right = key === 'origin' || key === 'target' ? labels.get(b[key]) : b[key];
    return (typeof left === 'number' ? left-right : String(left || '').localeCompare(String(right || ''))) * (descending ? -1 : 1);
  });
  const headers = [['origin', 'Nguồn gốc'], ['target', 'Nguồn chuyển tiếp'], ['count', 'Số tin'], ['flagged_share', 'Tỷ lệ cần duyệt'], ['first_at', 'Đầu tiên'], ['last_at', 'Cuối cùng']].map(([name, label]) => `<th scope="col"${name === key ? ` aria-sort="${descending ? 'descending' : 'ascending'}"` : ''}>${button(label, 'spread-sort', `data-key="${name}"`)}</th>`).join('');
  return `${data.nodes.length > 50 ? `<p class="muted">Sơ đồ hiển thị 50/${number(data.nodes.length)} nguồn có tổng số lượt chuyển tiếp cao nhất. Bảng bên dưới chứa mọi cạnh.</p>` : ''}${edges.length ? `<div class="spread-graph-scroll" tabindex="0" aria-label="Sơ đồ chuyển tiếp; bảng dữ liệu đầy đủ bên dưới"><svg class="spread-graph" viewBox="80 80 840 840" role="img" aria-labelledby="spread-graph-title"><title id="spread-graph-title">Chuyển tiếp từ nguồn gốc đến nguồn đăng lại; mũi tên chỉ hướng</title><defs><marker id="spread-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z"/></marker></defs><g class="spread-edges">${lines}</g><g class="spread-nodes">${circles}</g></svg></div><p class="muted">Số trên nút tương ứng thứ tự nguồn bên dưới. Rê chuột để đọc tên đầy đủ và số lượt.</p>${legend}` : ''}<div class="table-scroll"><table class="spread-edge-table"><caption>Chuyển tiếp giữa nguồn — dùng tiêu đề cột để sắp xếp</caption><thead><tr>${headers}</tr></thead><tbody>${ordered.map(edge => `<tr><td>${esc(labels.get(edge.origin))}</td><td>${esc(labels.get(edge.target))}</td><td>${number(edge.count)}</td><td>${number(edge.flagged_share*100)}%</td><td>${esc(date(edge.first_at))}</td><td>${esc(date(edge.last_at))}</td></tr>`).join('')}</tbody></table></div>`;
}
export async function renderSpread(signal) {
  const db = state.db;
  const view = ['graph', 'search'].includes(state.params.get('view')) ? state.params.get('view') : 'clusters';
  if (view === 'search') return renderContentSearch(signal, spreadFilters(view));
  const params = new URLSearchParams();
  const keys = view === 'graph' ? ['since', 'until', 'min_count'] : ['since', 'until', 'min_sources', 'max_hamming', 'limit'];
  for (const key of keys) if (state.params.get(key)) params.set(key, state.params.get(key));
  const data = await api(`spread/${view}?${params}`, { signal });
  if (!signal?.aborted && db === state.db) state.spread = { db, view, data, sort: 'count', descending: true };
  const content = !data.supported ? '<p class="muted">Database chưa hỗ trợ lan truyền. Nâng cấp bằng CLI thu thập hoặc db stats trước khi xem.</p>' : view === 'clusters' ? list(data.clusters).map(clusterMarkup).join('') || empty('Chưa có cụm', 'Cần ít nhất hai nguồn trong khoảng thời gian đã chọn.') : list(data.edges).length ? graphMarkup(data) : empty('Chưa có chuyển tiếp', 'Chỉ thống kê nguồn gốc là kênh/nhóm đã ghi nhận.');
  return `<div class="section-stack">${panel('Phạm vi lan truyền', 'Chỉ phân tích nguồn kênh/nhóm; không tổng hợp theo tác giả.', spreadFilters(view))}${panel(view === 'graph' ? 'Đồ thị chuyển tiếp' : 'Cụm nội dung tương tự', '', `<div id="spread-results">${content}</div>`)}</div>`;
}
export async function spreadAction(action, target) {
  if (!action.startsWith('spread-')) return false;
  const current = state.spread;
  if (!current || current.db !== state.db || state.view !== 'spread') return true;
  if (action === 'spread-sort' && current.view === 'graph') {
    current.descending = current.sort === target.dataset.key ? !current.descending : false;
    current.sort = target.dataset.key;
    $('#spread-results').innerHTML = graphMarkup(current.data, current.sort, current.descending);
    $(`[data-key="${current.sort}"]`, $('#spread-results'))?.focus();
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
  // Date inputs express inclusive calendar days in UTC.
  if (params.until) params.until += 'T23:59:59.999Z';
  await navigate('spread', params);
  return true;
}
