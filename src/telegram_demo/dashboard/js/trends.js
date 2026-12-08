import { esc, field, list, number, panel, selectOptions, state } from './common.js';
import { api } from './api.js';

const trendCount = value => Number.isFinite(Number(value)) ? Math.max(0, Math.floor(Number(value))) : 0;

export function trendsMarkup(data = {}) {
  const buckets = list(data.buckets), sources = list(data.rising_sources), terms = list(data.rising_terms);
  const maximum = Math.max(1, ...buckets.map(row => trendCount(row.collected)), ...buckets.map(row => trendCount(row.flagged)));
  const x = index => 56 + (index + .5) * 744 / Math.max(1, buckets.length);
  const y = count => 240 - trendCount(count) / maximum * 200;
  const points = key => buckets.map((row, index) => `${x(index)},${y(row[key])}`).join(' ');
  const ticks = [...new Set([0, Math.ceil(maximum / 2), maximum])].map(count => `<line x1="56" x2="800" y1="${y(count)}" y2="${y(count)}" class="overview-gridline"/><text x="46" y="${y(count) + 4}" text-anchor="end">${number(count)}</text>`).join('');
  const dots = buckets.map((row, index) => `<g><title>${esc(row.day)}: thu thập ${trendCount(row.collected)}, cần xem xét ${trendCount(row.flagged)}</title><circle cx="${x(index)}" cy="${y(row.collected)}" r="3" class="trends-collected"/><circle cx="${x(index)}" cy="${y(row.flagged)}" r="3" class="trends-flagged"/></g>`).join('');
  const labels = buckets.filter((_, index) => index === 0 || index === buckets.length - 1 || index % Math.max(1, Math.ceil(buckets.length / 6)) === 0)
    .map(row => `<text x="${x(buckets.indexOf(row))}" y="266" text-anchor="middle">${esc(String(row.day).slice(5))}</text>`).join('');
  const chart = buckets.length ? `<div class="overview-bar-scroll" tabindex="0" role="region" aria-label="Biểu đồ xu hướng, cuộn ngang để xem đủ kỳ"><svg class="trends-chart" viewBox="0 0 840 286" role="img" aria-labelledby="trends-title trends-desc"><title id="trends-title">Thu thập và cần xem xét theo thời gian</title><desc id="trends-desc">Hai đường biểu diễn số tin. Bảng số liệu đầy đủ nằm sau biểu đồ.</desc>${ticks}<polyline points="${points('collected')}" class="trends-collected"/><polyline points="${points('flagged')}" class="trends-flagged"/>${dots}${labels}</svg></div>` : '<p class="muted">Chưa có số liệu trong cửa sổ này.</p>';
  const table = `<details><summary>Xem số liệu theo kỳ</summary><div class="table-wrap"><table class="data-table"><thead><tr><th>Kỳ UTC</th><th>Thu thập</th><th>Cần xem xét</th></tr></thead><tbody>${buckets.map(row => `<tr><th scope="row">${esc(row.day)}</th><td>${number(row.collected)}</td><td>${number(row.flagged)}</td></tr>`).join('')}</tbody></table></div></details>`;
  const sourceTable = sources.length ? `<div class="table-wrap"><table class="data-table"><caption>Nguồn tăng số tin cần xem xét so với kỳ trước cùng độ dài</caption><thead><tr><th>Nguồn</th><th>Kỳ trước</th><th>Kỳ này</th><th>Tăng</th></tr></thead><tbody>${sources.map(row => `<tr><th scope="row">${esc(row.title || `Nguồn #${row.source}`)}</th><td>${number(row.previous_flagged)}</td><td>${number(row.flagged)}</td><td>+${number(row.growth)}</td></tr>`).join('')}</tbody></table></div>` : '<p class="muted">Chưa có nguồn tăng số tin cần xem xét.</p>';
  const chips = terms.length ? `<div class="trends-terms">${terms.map(row => `<a class="btn btn--secondary" href="#messages?query=${esc(encodeURIComponent(row.term))}" aria-label="${esc(`Tìm ${row.term}: ${row.current} tin, tăng ${row.growth}`)}">${esc(row.term)} <span class="badge">${number(row.current)} · +${number(row.growth)}</span></a>`).join('')}</div>` : '<p class="muted">Chưa có từ/cụm từ tăng đủ ngưỡng.</p>';
  return `<p class="muted">UTC · ${esc(String(data.since || '').slice(0, 10))} đến trước ${esc(String(data.until || '').slice(0, 10))}. Theo thời điểm thu thập, dự phòng thời điểm đăng.</p><p class="trends-legend"><span class="trends-key-collected">● Thu thập</span><span class="trends-key-flagged">● Cần xem xét</span></p>${chart}${table}${sourceTable}<h3>Từ/cụm từ tăng</h3><p class="muted">Tần suất theo tin cần xem xét, tối thiểu ${number(data.min_support || 3)} tin. Chọn cụm từ để tìm trong tin nhắn.</p>${chips}`;
}

export async function renderTrends(signal) {
  const days = ['7', '30', '90'].includes(state.params.get('days')) ? state.params.get('days') : '30';
  const bucket = state.params.get('bucket') === 'week' ? 'week' : 'day';
  const data = await api(`trends?days=${days}&bucket=${bucket}`, { signal });
  const controls = `<form data-form="trends-filter" class="toolbar">${field('trends-days', 'Cửa sổ', `<select id="trends-days" name="days">${selectOptions([['7', '7 ngày'], ['30', '30 ngày'], ['90', '90 ngày']], days)}</select>`)}${field('trends-bucket', 'Gộp theo', `<select id="trends-bucket" name="bucket">${selectOptions([['day', 'Ngày'], ['week', 'Tuần']], bucket)}</select>`)}<button class="btn btn--secondary" type="submit">Xem xu hướng</button></form>`;
  return panel('Xu hướng', '', controls + trendsMarkup(data));
}
