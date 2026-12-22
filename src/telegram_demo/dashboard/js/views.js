import { fxCharts, fxCountMarkup, fxPreferenceLevel } from './fx.js';
import { adminSection } from './accounts.js';
import { LEVEL_LABELS, VISION_MODEL_PLACEHOLDER, VISION_PROVIDER_LABELS, deepseekModelWarning, visionProvider } from './common.js';
import { $, $$, LABELS, SOURCE_KINDS, canAdmin, badge, button, check, empty, esc, field, formEnd, icon, info, list, number, panel, selectOptions, state, textInput } from './common.js';
import { api } from './api.js';
import { messageTable } from './messages.js';
import { renderTrends } from './trends.js';
import { workspaceTabs, workspaceTabPanel } from './workspace.js';
import { renderHealthPanels } from './health.js';

// The chart uses current Jev labels only. Missing, stale and failed results are not labels.
// One color per label in LABELS order: warm reds/oranges for incitement, purples for hate,
// golds for misinformation, teals for crime, browns for harmful content, greys/blues for benign.
const LABEL_COLORS = Object.freeze([
  '#c44e52', '#d97a36', '#b58a17', '#a94f70', '#31827c', '#487fa8',
  '#7b5ea7', '#9b4f96', '#b07cc6', '#5d4b8a',
  '#c9a227', '#a3842a',
  '#2a7f8f', '#4fa3a5', '#1f5f6b',
  '#8c564b', '#b5523b', '#6e3b3b',
  '#7a8793', '#5271a8', '#7fa77f', '#b9c1ca',
]);
const chartCount = (value) => Number.isFinite(Number(value)) ? Math.max(0, Math.floor(Number(value))) : 0;
function overviewLabelValues(labels) {
  const counts = new Map(list(labels).map((item) => [item.label, chartCount(item.count)]));
  const values = Object.entries(LABELS).map(([key, label], index) => ({ key, label, count: counts.get(key) || 0, color: LABEL_COLORS[index] }));
  // Preserve saved labels from earlier rubrics instead of silently dropping their messages.
  const savedLabels = { other: 'Nội dung khác', reporting_warning: 'Tường thuật / cảnh báo', scam_indicators: 'Nhãn cũ: lừa đảo' };
  const savedColors = { other: '#8c654e', reporting_warning: '#5271a8', scam_indicators: '#9c566a' };
  for (const [key, count] of counts) {
    if (count && !Object.hasOwn(LABELS, key)) values.push({ key, label: Object.hasOwn(savedLabels, key) ? savedLabels[key] : `Nhãn đã lưu: ${key}`, count, color: Object.hasOwn(savedColors, key) ? savedColors[key] : '#536271' });
  }
  return values;
}
function chartLabelLines(label, limit = 17) {
  return label.split(' ').reduce((lines, word) => {
    if (lines.length && `${lines.at(-1)} ${word}`.length <= limit) lines[lines.length - 1] += ` ${word}`;
    else lines.push(word);
    return lines;
  }, []);
}
// Both charts sit side by side, so they share sizing: few bars must not blow up.
const CHART_SIZE = Object.freeze({ minPlot: 420, minWidth: 320, maxScale: 1.2 });
const JEV_CHART = Object.freeze({ ...CHART_SIZE, id: 'label-chart', noun: 'nhãn Jev', axis: 'Nhãn phân loại', empty: 'Chưa có kết quả Jev hiện hành để vẽ biểu đồ tròn.' });
function labelBarChart(values, scope, chart = JEV_CHART) {
  // 22 labels need more room than the old 8: widen the plot and let the wrapper scroll.
  const plotWidth = Math.max(chart.minPlot || 756, values.length * 78), left = 62, top = 36, plotHeight = 246;
  const band = plotWidth / values.length, lineLimit = Math.min(17, Math.floor(band / 6.5));
  // Reserve only as many label rows as the longest wrapped label needs.
  const labelRows = Math.max(1, ...values.map((item) => chartLabelLines(item.label, lineLimit).length));
  const width = left + plotWidth + 22, height = top + plotHeight + 22 + labelRows * 16 + 34;
  const maximum = Math.max(1, ...values.map((item) => item.count));
  const unit = 10 ** Math.floor(Math.log10(maximum / 4));
  const step = Math.max(1, [1, 2, 5, 10].map((x) => x * unit).find((x) => x >= maximum / 4) || 1);
  const ceiling = Math.ceil(maximum / step) * step, base = top + plotHeight;
  const ticks = Array.from({ length: Math.round(ceiling / step) + 1 }, (_, index) => {
    const count = index * step, y = base - count / ceiling * plotHeight;
    return `<line x1="${left}" x2="${left + plotWidth}" y1="${y}" y2="${y}" class="overview-gridline"/><text x="${left - 10}" y="${y + 4}" text-anchor="end">${number(count)}</text>`;
  }).join('');
  const barWidth = Math.min(46, Math.round(band * .6));
  const bars = values.map((item, index) => {
    const x = left + band * (index + .5), barHeight = item.count / ceiling * plotHeight;
    const lines = chartLabelLines(item.label, lineLimit);
    return `<g data-label="${esc(item.key)}" data-count="${item.count}"><title>${esc(item.label)}: ${number(item.count)} tin nhắn</title><rect x="${x - barWidth / 2}" y="${base - barHeight}" width="${barWidth}" height="${barHeight}" rx="3" fill="${item.color}"/><text class="overview-bar-value" x="${x}" y="${base - barHeight - 9}" text-anchor="middle">${number(item.count)}</text><text x="${x}" y="${base + 22}" text-anchor="middle">${lines.map((line, row) => `<tspan x="${x}" dy="${row ? 16 : 0}">${esc(line)}</tspan>`).join('')}</text></g>`;
  }).join('');
  return `<div class="overview-bar-scroll" tabindex="0" role="region" aria-label="Biểu đồ cột, cuộn ngang để xem đủ nhãn"><svg class="overview-bar" viewBox="0 0 ${width} ${height}" style="min-width:${Math.max(chart.minWidth || 680, Math.round(width * .85))}px${chart.maxScale ? `;max-width:${Math.round(width * chart.maxScale)}px` : ''}" role="img" aria-labelledby="${chart.id}-title ${chart.id}-desc"><title id="${chart.id}-title">Số tin nhắn theo ${esc(chart.noun)} · ${esc(scope)}</title><desc id="${chart.id}-desc">${esc(values.map((item) => `${item.label}: ${item.count}`).join('; '))}</desc><text x="0" y="15" class="overview-axis-title">Số tin nhắn</text>${ticks}<line x1="${left}" x2="${left}" y1="${top}" y2="${base}" class="overview-axis"/><line x1="${left}" x2="${left + plotWidth}" y1="${base}" y2="${base}" class="overview-axis"/>${bars}<text x="${left + plotWidth / 2}" y="${height - 4}" text-anchor="middle" class="overview-axis-title">${esc(chart.axis)}</text></svg></div>`;
}
function labelPieChart(values, scope, chart = JEV_CHART) {
  const total = values.reduce((sum, item) => sum + item.count, 0);
  if (!total) return `<div class="overview-chart-empty" role="status">${esc(chart.empty)}</div>`;
  let angle = -Math.PI / 2;
  const slices = values.filter((item) => item.count).map((item) => {
    const next = angle + item.count / total * 2 * Math.PI;
    const start = [160 + 132 * Math.cos(angle), 160 + 132 * Math.sin(angle)];
    const end = [160 + 132 * Math.cos(next), 160 + 132 * Math.sin(next)];
    const shape = item.count === total ? '<circle cx="160" cy="160" r="132"/>' : `<path d="M160,160 L${start.join(',')} A132,132 0 ${next - angle > Math.PI ? 1 : 0},1 ${end.join(',')} Z"/>`;
    angle = next;
    return `<g fill="${item.color}" stroke="white" stroke-width="2" data-label="${esc(item.key)}" data-count="${item.count}"><title>${esc(item.label)}: ${number(item.count)} tin nhắn (${(item.count / total * 100).toLocaleString('vi-VN', { maximumFractionDigits: 1 })}%)</title>${shape}</g>`;
  }).join('');
  return `<svg class="overview-pie" viewBox="0 0 320 320" role="img" aria-labelledby="${chart.id}-title ${chart.id}-desc"><title id="${chart.id}-title">Tỷ lệ tin nhắn theo ${esc(chart.noun)} · ${esc(scope)}</title><desc id="${chart.id}-desc">${esc(values.map((item) => `${item.label}: ${item.count}`).join('; '))}</desc>${slices}</svg>`;
}
function overviewScope(data) {
  return list(data.sources).find((source) => String(source.id) === state.overviewSource) || null;
}
const overviewScopeTitle = (source) => source ? source.title || source.username || `Nguồn #${source.id}` : 'Tất cả nguồn';
const percent = (count, total) => (total ? count / total * 100 : 0).toLocaleString('vi-VN', { maximumFractionDigits: 1 });
function chartLegend(values, total, label) {
  return `<ul class="overview-label-legend" aria-label="${esc(label)}">${values.map((item) => `<li><span class="overview-label-swatch" style="background:${item.color}"></span><span>${esc(item.label)}</span><strong>${number(item.count)}</strong>${state.overviewChart === 'pie' ? `<span class="overview-percent">${percent(item.count, total)}%</span>` : ''}</li>`).join('')}</ul>`;
}
function overviewChartMarkup(data) {
  const source = overviewScope(data);
  const title = overviewScopeTitle(source);
  const values = overviewLabelValues(source ? source.labels : data.labels);
  const classified = values.reduce((sum, item) => sum + item.count, 0);
  const total = chartCount(source ? source.message_count : data.counts?.messages);
  return `<div class="overview-scope" role="status" aria-live="polite"><h3>${esc(title)}</h3><span>${number(classified)} / ${number(total)} tin đã phân loại</span></div><ul class="overview-level-chips" aria-label="Số tin theo trạng thái nhãn Jev"><li class="is-classified"><span>Có nhãn Jev</span><strong>${number(classified)}</strong></li><li class="is-unscored"><span>Chưa có nhãn hiện hành</span><strong>${number(Math.max(0, total - classified))}</strong></li></ul><div class="overview-chart-visual${state.overviewChart === 'pie' ? ' is-pie' : ''}">${state.overviewChart === 'pie' ? labelPieChart(values, title)
    : classified ? labelBarChart(values.filter((item) => item.count), title)
      : '<div class="overview-chart-empty" role="status">Chưa có kết quả Jev hiện hành; các nhãn đều có 0 tin.</div>'}</div>${chartLegend(values, classified, 'Số tin nhắn theo nhãn')}`;
}
// Heuristic chart: latest analysis per message. Only messages at or above the
// "Cần xem xét" threshold carry a category; zero-count groups are omitted because
// the heuristic never emits the benign labels and 22 empty bars hide the signal.
const HEURISTIC_CHART = Object.freeze({ ...CHART_SIZE, id: 'heuristic-chart', noun: 'nhóm heuristic', axis: 'Nhóm heuristic (điểm ≥ 25)', empty: 'Chưa có tin nào đạt ngưỡng heuristic để vẽ biểu đồ tròn.' });
const HEURISTIC_LEVELS = Object.freeze([['High-risk', 'is-high'], ['Suspicious', 'is-suspicious'], ['Normal', 'is-normal'], ['unscored', 'is-unscored']]);
function heuristicValues(heuristic) {
  return overviewLabelValues(heuristic?.categories).filter((item) => item.count > 0).sort((a, b) => b.count - a.count);
}
function heuristicChartMarkup(data) {
  const source = overviewScope(data);
  const heuristic = (source ? source.heuristic : data.heuristic) || {};
  const levels = heuristic.levels || {};
  const values = heuristicValues(heuristic);
  const signals = values.reduce((sum, item) => sum + item.count, 0);
  const total = chartCount(source ? source.message_count : data.counts?.messages);
  const chips = HEURISTIC_LEVELS.filter(([key]) => key !== 'unscored' || chartCount(levels[key])).map(([key, tone]) => `<li class="${tone}"><span>${esc(key === 'unscored' ? 'Chưa chấm' : LEVEL_LABELS[key])}</span><strong>${number(chartCount(levels[key]))}</strong></li>`).join('');
  const visual = !signals && state.overviewChart !== 'pie'
    ? '<div class="overview-chart-empty" role="status">Chưa có tin nào đạt ngưỡng heuristic (điểm ≥ 25) trong phạm vi này.</div>'
    : state.overviewChart === 'pie' ? labelPieChart(values, overviewScopeTitle(source), HEURISTIC_CHART) : labelBarChart(values, overviewScopeTitle(source), HEURISTIC_CHART);
  return `<div class="overview-scope" role="status" aria-live="polite"><h3>${esc(overviewScopeTitle(source))}</h3><span>${number(signals)} / ${number(total)} tin có tín hiệu (điểm ≥ 25)</span></div><ul class="overview-level-chips" aria-label="Số tin theo mức heuristic">${chips}</ul><div class="overview-chart-visual${state.overviewChart === 'pie' ? ' is-pie' : ''}">${visual}</div>${values.length ? chartLegend(values, signals, 'Số tin nhắn theo nhóm heuristic') : ''}`;
}
function overviewSourceTable(data) {
  const sources = list(data.sources).filter((source) => chartCount(source.message_count) > 0).slice(0, 8);
  if (!sources.length) return empty('Chưa có nguồn chứa tin nhắn', 'Thu thập dữ liệu để xem thống kê theo nguồn.');
  return `<div class="overview-source-scroll"><table class="data-table overview-source-table"><thead><tr><th scope="col">Nguồn</th><th scope="col">Số tin</th><th scope="col">Có nhãn Jev</th><th scope="col">Tín hiệu heuristic</th></tr></thead><tbody>${sources.map((source) => `<tr data-action="overview-source" data-source-id="${esc(source.id)}" data-overview-source="${esc(source.id)}"${String(source.id) === state.overviewSource ? ' class="is-selected"' : ''}><th scope="row"><button type="button" class="overview-source-button" data-action="overview-source" data-source-id="${esc(source.id)}" aria-pressed="${String(source.id) === state.overviewSource}">${esc(source.title || source.username || `Nguồn #${source.id}`)}</button><span class="overview-source-handle">${esc(source.username ? `@${String(source.username).replace(/^@/, '')}` : SOURCE_KINDS[source.kind] || 'Nguồn đã lưu')}${source.namespace === 'demo' ? ' · Dữ liệu thử' : ''}</span></th><td>${number(source.message_count)}</td><td>${number(source.classified_count)}</td><td>${number(chartCount(source.heuristic?.signals))}</td></tr>`).join('')}</tbody></table></div>`;
}
export function updateOverviewChart() {
  if (state.view !== 'overview' || state.overviewDb !== state.db || !state.overview) return;
  const slot = $('#overview-chart-content');
  if (slot) { slot.innerHTML = overviewChartMarkup(state.overview); fxCharts(slot); }
  const heuristicSlot = $('#overview-heuristic-content');
  if (heuristicSlot) { heuristicSlot.innerHTML = heuristicChartMarkup(state.overview); fxCharts(heuristicSlot); }
  $$('#overview-workspace [data-overview-source]').forEach((row) => row.classList.toggle('is-selected', row.dataset.overviewSource === state.overviewSource));
  $$('#overview-workspace button[data-action="overview-source"]').forEach((control) => control.setAttribute('aria-pressed', (control.dataset.sourceId || '') === state.overviewSource ? 'true' : 'false'));
  $$('#overview-workspace button[data-action="overview-chart"]').forEach((control) => control.setAttribute('aria-pressed', control.dataset.chart === state.overviewChart ? 'true' : 'false'));
}
function sourceDisplay(value) {
  const text = String(value || '');
  const pathLike = /^(?:\/|[A-Za-z]:[\\/]|\.{1,2}[\\/]|\\\\)/.test(text)
    || (!/^[A-Za-z][A-Za-z\d+.-]*:\/\//.test(text) && /^[^\s]+[\\/][^\s]+\.(?:db|sqlite3?|jsonl?|ndjson|csv|txt)$/i.test(text));
  return pathLike ? text.split(/[\\/]/).filter(Boolean).at(-1) || text : text;
}
export async function renderOverview(signal) {
  const revision = state.revision, db = state.db;
  const [data, trendsPanel] = await Promise.all([api('overview', { signal }), renderTrends(signal)]);
  if (signal?.aborted || revision !== state.revision || db !== state.db) return '';
  if (state.overviewDb !== db) state.overviewSource = '';
  state.overview = data; state.overviewDb = db;
  if (!overviewScope(data)) state.overviewSource = '';
  const counts = data.counts || {};
  const stats = [
    ['Tổng tin nhắn', counts.messages, 'Đã lưu trong SQLite', 'message'],
    ['Nguồn dữ liệu', counts.entities, 'Kênh, nhóm và hồ sơ đã lưu', 'sources'],
    ['Kết quả Jev', counts.classified, 'Kết quả phân loại đã ghi nhận', 'scan'],
    ['Cần xem xét', counts.flagged, `Heuristic: ${number(counts.flagged_heuristic)} · Jev mới nhất: ${number(counts.flagged_jev)} · có thể trùng nhau`, 'alert'],
  ].map(([label, value, meta, name]) => `<article class="stat-card"><div class="stat-label">${esc(label)}<span class="stat-icon">${icon(name)}</span></div><div class="stat-value">${fxCountMarkup(value, number)}</div><div class="stat-meta">${esc(meta)}</div></article>`).join('');
  // One switch drives both charts, so it sits with the source picker above them.
  const chartControls = `<div class="overview-chart-switch" role="group" aria-label="Dạng biểu đồ"><button type="button" data-action="overview-chart" data-chart="bar" aria-pressed="${state.overviewChart === 'bar'}">Biểu đồ cột</button><button type="button" data-action="overview-chart" data-chart="pie" aria-pressed="${state.overviewChart === 'pie'}">Biểu đồ tròn</button></div>`;
  const sourceActions = `<div class="overview-source-actions">${button('Tất cả nguồn', 'overview-source', `data-source-id="" aria-pressed="${!state.overviewSource}"`)}${chartControls}</div>`;
  const sourcePanel = panel('Nguồn nổi bật', '', `<div class="overview-table-note">8 nguồn có nhiều tin nhất · chọn một nguồn để hai biểu đồ bên dưới cùng đổi theo</div>${overviewSourceTable(data)}`, sourceActions).replace('<section class="panel">', '<section class="panel overview-source-panel">');
  const chartPanel = panel('Phân bố nhãn Jev', '', `<div id="overview-chart-content">${overviewChartMarkup(data)}</div>`).replace('<section class="panel">', '<section class="panel overview-chart-panel">');
  const heuristicPanel = panel('Phân bố theo heuristic', '', `<div id="overview-heuristic-content">${heuristicChartMarkup(data)}</div>`).replace('<section class="panel">', '<section class="panel overview-chart-panel overview-heuristic-panel">');
  return `<div class="section-stack overview-page"><div class="stats-grid">${stats}</div><div id="overview-workspace" class="overview-workspace">${sourcePanel}${chartPanel}${heuristicPanel}</div>${trendsPanel}${panel('Tin nhắn gần đây', 'Nhãn Jev và điểm heuristic được hiển thị độc lập.', messageTable((data.recent_messages || []).slice(0, 5)), button('Xem tin nhắn', 'messages'))}</div>`;
}
export async function renderProfiles(signal) {
  const query = state.params.get('query') || '';
  const data = await api(`profiles?query=${encodeURIComponent(query)}`, { signal });
  const authorPanel = panel('Tin nhắn công khai của người này', 'Quét các nhóm đã thu thập và nguồn công khai bổ sung qua Telegram API.', `<form data-form="author-messages"><div class="form-grid">${field('author-user', 'Username hoặc ID người cần tra', textInput('author-user', 'author_user', '', 'required maxlength="100" placeholder="@username hoặc 123456789"'))}${field('author-limit', 'Số tin mỗi nhóm', textInput('author-limit', 'author_limit', 100, 'type="number" min="1" max="500" required'))}${field('author-sources', 'Nguồn bổ sung (tuỳ chọn)', '<textarea id="author-sources" name="author_sources" maxlength="2000" placeholder="@kenh, @nhom — nguồn công khai, không cần tham gia"></textarea>')}</div>${formEnd('Tìm tin của người này', 'Kết quả lưu vào bảng Tin nhắn.')}</form>`);
  const wanted = String(state.params.get('highlight') || '').replace(/^@/, '').toLowerCase();
  const rows = list(data.items).map((item) => {
    const hit = wanted && [item.username, item.title].some((value) => String(value || '').replace(/^@/, '').toLowerCase() === wanted);
    return `<tr${hit ? ' class="row-highlight"' : ''}><td><div class="source-name">${esc(item.title || item.username || 'Hồ sơ không có tên')}</div><div class="source-meta">${esc(item.username ? `@${String(item.username).replace(/^@/, '')}` : '')}</div></td><td>${esc(item.kind || '—')}</td><td class="text-cell">${esc(item.bio || 'Chưa có giới thiệu')}</td><td>${number(item.participants_count)}</td><td>${esc(Array.isArray(item.common_groups) ? item.common_groups.map((group) => typeof group === 'string' ? group : group.title || group.username || '').join(', ') : item.common_groups || '—')}</td><td>${esc(item.phone || 'Không công khai')}</td></tr>`;
  }).join('');
  return `<div class="section-stack"><div class="split-grid">${panel('Tra cứu username hoặc ID', 'Chỉ dùng thông tin công khai qua Telegram API.', `<form data-form="lookup"><div class="form-grid">${field('lookup-users', 'Username hoặc ID cần tra cứu', textInput('lookup-users', 'username', '', 'required maxlength="100" placeholder="@username hoặc 123456789"'), 'ID số (ví dụ 123456789 hoặc -100...) chỉ tra được bằng Telegram API.', true)}</div>${formEnd('Tra cứu hồ sơ', 'Cần mạng; kết quả sẽ được ghi vào SQLite.')}</form>`)}${panel('Tìm hồ sơ theo từ khóa', 'Gửi tác vụ tìm kiếm, không suy đoán thông tin riêng tư.', `<form data-form="search"><div class="form-grid">${field('profile-search-query', 'Từ khóa tìm kiếm', textInput('profile-search-query', 'keyword', '', 'required maxlength="200"'))}${field('profile-search-limit', 'Giới hạn kết quả', textInput('profile-search-limit', 'limit', 20, 'type="number" min="1" max="100" required'))}</div>${formEnd('Tìm hồ sơ', 'Tác vụ có thể dùng mạng.', false)}</form>`)}${authorPanel}</div>${panel('Hồ sơ đã lưu', `${number(data.total)} hồ sơ phù hợp`, `<form data-form="profiles-filter" class="toolbar">${field('profiles-filter-query', 'Tìm trong hồ sơ đã lưu', textInput('profiles-filter-query', 'query', query, 'type="search" maxlength="256"'))}<button type="submit" class="btn btn--secondary">Lọc hồ sơ</button></form>${rows ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Hồ sơ</th><th>Loại</th><th>Giới thiệu công khai</th><th>Thành viên</th><th>Nhóm chung đã lưu</th><th>Điện thoại đã lưu</th></tr></thead><tbody>${rows}</tbody></table></div>` : empty('Chưa có hồ sơ phù hợp', 'Tra cứu một username/ID hoặc đổi từ khóa lọc.')}`)}</div>`;
}
function visionStatusMeta(config) {
  if (!config.vision_configured) return '<div class="source-meta">Chưa cấu hình. Nhập khóa và model bên dưới hoặc dùng biến môi trường máy chủ.</div>';
  const label = VISION_PROVIDER_LABELS[visionProvider(config.vision_provider)];
  const model = typeof config.vision_model === 'string' && config.vision_model ? config.vision_model : 'chưa có model';
  const scope = config.vision_remote ? 'gửi ảnh ra ngoài, có thể tính phí' : 'endpoint cục bộ, ảnh không rời máy này';
  return `<div class="source-meta">${esc(`${label} · ${model}`)} · ${esc(scope)}</div>`;
}
function visionSettingsPanel(config) {
  const provider = visionProvider(config.vision_provider);
  const model = typeof config.vision_model === 'string' ? config.vision_model : '';
  const urlAttrs = `maxlength="400" placeholder="http://127.0.0.1:11434/v1/chat/completions"${provider !== 'openai' ? ' disabled' : ''}`;
  const note = `<p class="muted" data-vision-model-note${deepseekModelWarning(provider, model) ? '' : ' hidden'}>Model này có thể không nhận ảnh; với DeepSeek hãy dùng deepseek-flash (deepseek-v4-pro chỉ nhận text).</p>`;
  return panel('Đặt khóa thị giác (Gemini / DeepSeek / OpenAI-compatible)', 'Khóa chỉ được gửi khi bạn xác nhận. Máy chủ lưu cấu hình vào file riêng trên máy (quyền 0600, không mã hoá).', `<form data-form="vision"><div class="form-grid">${field('vision-provider', 'Nhà cung cấp thị giác', `<select id="vision-provider" name="vision_provider">${selectOptions([['gemini', 'Gemini API'], ['deepseek', 'DeepSeek API'], ['openai', 'OpenAI-compatible / Qwen-VL cục bộ']], provider)}</select>`)}${field('vision-model', 'Tên model', textInput('vision-model', 'vision_model', model, `required maxlength="200" placeholder="${VISION_MODEL_PLACEHOLDER[provider]}"`))}${field('vision-key', 'Khóa API thị giác (lưu file cục bộ 0600)', '<input id="vision-key" name="vision_key" type="password" autocomplete="off" spellcheck="false" maxlength="512">', 'Lưu vào json_folder/dashboard_secrets.json (0600, không mã hoá), không hiển thị lại. Để trống nếu endpoint loopback không cần khóa.', true)}${field('vision-url', 'URL endpoint (OpenAI-compatible)', textInput('vision-url', 'vision_url', '', urlAttrs), 'Chỉ dùng HTTP cho loopback (127.0.0.1, localhost, ::1); endpoint từ xa phải dùng HTTPS và cần khóa.', true)}</div>${note}${formEnd('Lưu cấu hình thị giác', 'Lưu cấu hình không xác thực khóa; chỉ lần chạy thật mới cho biết khóa hợp lệ và có thể bị tính phí.')}</form><div class="divider"></div>${button('Xóa cấu hình thị giác', 'clear-vision')}`);
}
function telegramApiStatus(config) {
  if (!config.api_configured) return '<div class="source-meta">Chưa cấu hình — API cần api_id/api_hash.</div>';
  const shown = config.api_id === null || config.api_id === undefined || config.api_id === '' ? '—' : String(config.api_id);
  return `<div class="source-meta">api_id ${esc(shown)} · api_hash lưu trong json_folder/tg_api.json (0600, không mã hoá, văn bản thuần).</div>`;
}
function telegramApiPanel(config) {
  const configured = Boolean(config.api_configured);
  const apiId = configured && config.api_id !== null && config.api_id !== undefined ? String(config.api_id) : '';
  return panel('Cấu hình phiên Telegram', 'api_id/api_hash dùng chung với CLI qua json_folder/tg_api.json (0600, không mã hoá).', `<div class="activity-list"><div class="activity-row">${icon('key')}<div><div class="source-name">Telegram API</div>${telegramApiStatus(config)}</div>${badge(configured ? 'Đã cấu hình' : 'Chưa cấu hình', configured ? 'success' : 'warning')}</div></div><form data-form="telegram-api" id="telegram-api-form"><div class="form-grid">${field('telegram-api-id', 'api_id', textInput('telegram-api-id', 'api_id', apiId, 'type="number" min="1" max="2147483647" step="1" inputmode="numeric" required'), 'Số nguyên Telegram cấp cho ứng dụng.')}${field('telegram-api-hash', 'api_hash', '<input id="telegram-api-hash" name="api_hash" type="password" maxlength="32" pattern="[0-9a-fA-F]{32}" autocomplete="off" spellcheck="false" required>', 'Đúng 32 ký tự hex (0-9, a-f); không hiển thị lại sau khi lưu.', true)}</div>${formEnd('Lưu cấu hình API', 'Ghi file cục bộ; không kiểm chứng với Telegram.')}</form><p class="hint">Đăng nhập/OTP vẫn chỉ thực hiện qua CLI: .venv-api/bin/python main.py api --login.</p>`);
}
export function alertSettingsPanel(config) {
  if (!canAdmin()) return '';
  const c = config.alerts || {};
  const toggle = (key, label) => check(`alert-${key}`, key, label, Boolean(c[key]));
  const input = (key, label, value = '', attrs = '') => field(`alert-${key}`, label, textInput(`alert-${key}`, key, value, attrs));
  const secret = (key, label, set) => input(key, `${label}${set ? ' · đã lưu' : ''}`, '', 'type="password" autocomplete="off" maxlength="512"');
  return panel('Cảnh báo', 'Gửi dữ liệu tối thiểu tới Telegram/email. Nên dùng chat hoặc nhóm riêng tư. Chỉ gửi tin được thu thập sau mốc khởi tạo.', `<form data-form="alerts"><div class="form-grid">
    ${toggle('enabled', 'Bật cảnh báo')}${toggle('telegram_enabled', 'Gửi qua Telegram')}${toggle('email_enabled', 'Gửi qua email')}${toggle('include_snippet', 'Kèm tối đa 120 ký tự nội dung')}
    ${secret('bot_token', 'Bot token', c.bot_token_set)}${input('chat_ids', 'Chat ID (phân cách bằng dấu phẩy)', list(c.chat_ids).join(', '))}
    ${input('recipients', 'Email nhận (phân cách bằng dấu phẩy)', list(c.recipients).join(', '))}${input('source_ids', 'ID nguồn (để trống: tất cả)', list(c.source_ids).join(', '))}
    ${input('min_score', 'Điểm heuristic tối thiểu', c.min_score ?? 60, 'type="number" min="0" max="100" required')}
    ${input('cooldown_seconds', 'Thời gian gom theo nguồn (giây)', c.cooldown_seconds ?? 600, 'type="number" min="0" max="86400" required')}
    ${input('hourly_cap', 'Số cảnh báo tối đa mỗi giờ', c.hourly_cap ?? 30, 'type="number" min="1" max="10000" required')}
    ${input('smtp_host', 'SMTP host', c.smtp_host || '')}${input('smtp_port', 'SMTP port', c.smtp_port ?? 587, 'type="number" min="1" max="65535" required')}
    ${field('alert-smtp-security', 'Bảo mật SMTP', `<select id="alert-smtp-security" name="smtp_security">${selectOptions([['starttls', 'STARTTLS'], ['ssl', 'SSL']], c.smtp_security || 'starttls')}</select>`)}
    ${input('smtp_user', 'SMTP user', c.smtp_user || '')}${secret('smtp_password', 'SMTP password', c.smtp_password_set)}${input('smtp_from', 'Email gửi', c.smtp_from || '')}
    </div>${formEnd('Lưu cảnh báo', 'Bot token và mật khẩu lưu cục bộ 0600, không hiển thị lại. Để trống để giữ bí mật đã lưu. Nhãn Jev cần duyệt vẫn cảnh báo khi điểm thấp.')}</form><div class="divider"></div>${button('Gửi cảnh báo thử', 'alert-test')}`);
}
const FX_CHOICES = [
  ['full', 'Đầy đủ', 'Gợn sóng khi bấm, chuyển trang, số đếm và biểu đồ vẽ dần.'],
  ['minimal', 'Tối giản', 'Chỉ giữ chuyển cảnh ngắn: ngăn chi tiết, thanh chọn, thông báo.'],
  ['off', 'Tắt', 'Không chuyển động; mọi thứ hiện ngay.'],
];
export async function renderSettings(signal) {
  const accountsHtml = await adminSection();
  const config = state.bootstrap?.config || {};
  const systemHtml = canAdmin()
    ? await renderHealthPanels(signal)
    : info('Tài khoản không đủ quyền xem tình trạng hệ thống.');
  const generalHtml = `${panel('Hiệu ứng', 'Lựa chọn chỉ lưu trên trình duyệt này, áp dụng ngay cho mọi vai trò.', `<fieldset class="fx-settings"><legend>Mức hiệu ứng</legend><div class="fx-choices">${FX_CHOICES.map(([value, label, detail]) => `<label class="fx-choice" for="fx-${value}"><input id="fx-${value}" type="radio" name="dashboard-fx" value="${value}"${fxPreferenceLevel() === value ? ' checked' : ''}><span><strong>${label}</strong><small>${detail}</small></span></label>`).join('')}</div></fieldset><p class="muted">Cài đặt “giảm chuyển động” của hệ điều hành luôn tắt hiệu ứng.</p>`)}${panel('Dữ liệu và sao lưu', 'Bản sao lưu tạo bằng tác vụ backend, không sửa dữ liệu gốc.', `<dl class="meta-list"><dt>Cơ sở dữ liệu đang dùng</dt><dd>${esc(state.db || 'Chưa có')}</dd><dt>Phiên bản dashboard</dt><dd>${esc(state.bootstrap?.version || 'Chưa cung cấp')}</dd><dt>Phiên Telegram có sẵn</dt><dd>${number(list(config.sessions).length)}</dd></dl>${button('Tạo bản sao lưu', 'backup')}<p class="hint">Bạn sẽ xác nhận trước khi ghi một file sao lưu mới. Tên và kết quả thực tế được ghi trong nhật ký tác vụ.</p>`)}${info('Đăng nhập Telegram bằng CLI hiện có trước khi dùng tác vụ API. Dashboard không hỏi mã OTP, mật khẩu Telegram hay thông tin đăng nhập tương tác.')}`;
  const modelsHtml = `${panel('Kết nối mô hình', 'Dashboard chỉ hiển thị trạng thái; không đọc hoặc hiển thị lại khóa đã lưu.', `<div class="activity-list"><div class="activity-row">${icon('key')}<div><div class="source-name">Jev</div><div class="source-meta">Khóa lưu file cục bộ 0600 (json_folder/dashboard_secrets.json), không mã hoá.</div></div>${badge(config.jev_configured ? 'Đã cấu hình' : 'Chưa cấu hình', config.jev_configured ? 'success' : 'warning')}</div><div class="activity-row">${icon('scan')}<div><div class="source-name">Mô hình thị giác</div>${visionStatusMeta(config)}</div>${badge(config.vision_configured ? 'Đã cấu hình' : 'Chưa cấu hình', config.vision_configured ? 'success' : 'neutral')}</div><div class="activity-row">${icon('message')}<div><div class="source-name">Whisper cục bộ</div><div class="source-meta">Không tự động tải trọng số từ giao diện này.</div></div>${badge(config.whisper_available ? 'Sẵn sàng' : 'Chưa sẵn sàng', config.whisper_available ? 'success' : 'neutral')}</div></div>`)}<div class="split-grid">${panel('Đặt khóa Jev cho phiên này', 'Khóa chỉ được gửi khi bạn xác nhận; lưu file cục bộ 0600 để lần sau không phải nhập lại.', `<form data-form="settings"><div class="form-grid">${field('settings-jev-key', 'Khóa API Jev', '<input id="settings-jev-key" name="jev_key" type="password" autocomplete="off" spellcheck="false" required>', 'Trường khóa được xóa ngay sau khi gửi.', true)}</div>${formEnd('Đặt khóa Jev', 'Cấu hình không đồng nghĩa khóa đã được nhà cung cấp xác thực.')}</form><div class="divider"></div>${button('Xóa khóa phiên', 'clear-key')}`)}${visionSettingsPanel(config)}</div>${panel('Ngân sách Jev cho theo dõi dài hạn', '', `<p class="muted">Dùng chung cho mọi lượt theo dõi, đặt lại theo ngày UTC. Hôm nay: ${number(config.jev_usage?.classified || 0)}/${number(config.jev_daily_limit ?? 200)}. Mỗi lần thử gọi API đều tính vào ngân sách; đây là giới hạn số tin, không phải số tiền.</p><form data-form="watch-budget"><div class="form-grid">${field('watch-jev-daily-limit', 'Số tin Jev tối đa mỗi ngày', textInput('watch-jev-daily-limit', 'jev_daily_limit', config.jev_daily_limit ?? 200, 'type="number" min="0" max="1000000" required'))}</div>${formEnd('Lưu ngân sách Jev')}</form>`)}`;
  const telegramHtml = `${telegramApiPanel(config)}${alertSettingsPanel(config)}`;
  return `<div class="settings-workspace section-stack">${workspaceTabs('settings')}${workspaceTabPanel('settings', 'general', generalHtml)}${workspaceTabPanel('settings', 'models', modelsHtml)}${workspaceTabPanel('settings', 'telegram', telegramHtml)}${workspaceTabPanel('settings', 'accounts', accountsHtml, { admin: true })}${workspaceTabPanel('settings', 'system', systemHtml, { admin: true })}</div>`;
}
