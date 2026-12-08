"""Vietnamese aggregate-only periodic summaries; collection DBs stay read-only."""
from __future__ import annotations

from contextlib import closing
from datetime import date, timedelta
import calendar
from html import escape
from pathlib import Path
import sqlite3

from . import incitement, trends


def period_window(period, end=None):
    if period not in ('week', 'month'):
        raise ValueError('Kỳ báo cáo phải là week hoặc month.')
    if end is None:
        from datetime import datetime, timezone
        finish = datetime.now(timezone.utc).date()
    else:
        if not isinstance(end, str) or len(end) != 10:
            raise ValueError('--end cần ngày YYYY-MM-DD (mốc kết thúc không bao gồm).')
        finish = date.fromisoformat(end)
    if period == 'week':
        start = finish - timedelta(days=7)
    else:
        year, month = (finish.year, finish.month - 1) if finish.month > 1 else (finish.year - 1, 12)
        start = date(year, month, min(finish.day, calendar.monthrange(year, month)[1]))
    return start.isoformat(), finish.isoformat()


def case_counts(conn, since, until):
    cols = trends.columns(conn, 'cases')
    result = {'available': bool(cols), 'opened': 0, 'closed': 0}
    if 'created_at' in cols:
        result['opened'] = conn.execute('SELECT COUNT(*) FROM cases WHERE julianday(created_at)>=julianday(?) AND julianday(created_at)<julianday(?)', (since, until)).fetchone()[0]
    event_cols = trends.columns(conn, 'case_events')
    if {'action', 'detail_json', 'at', 'case_id'} <= event_cols:
        result['closed'] = conn.execute("""SELECT COUNT(DISTINCT case_id) FROM case_events
            WHERE action='status_changed' AND CASE WHEN json_valid(detail_json)
            THEN json_extract(detail_json,'$.to') END='closed'
            AND julianday(at)>=julianday(?) AND julianday(at)<julianday(?)""", (since, until)).fetchone()[0]
    elif 'closed_at' in cols:
        result['closed'] = conn.execute('SELECT COUNT(*) FROM cases WHERE julianday(closed_at)>=julianday(?) AND julianday(closed_at)<julianday(?)', (since, until)).fetchone()[0]
    return result


def watch_health(store_path, database_path):
    """Current sidecar health only; never instantiate/recover the watch engine."""
    if not Path(store_path).is_file():
        return {'available': False}
    with closing(sqlite3.connect(Path(store_path).resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        cols = trends.columns(conn, 'longterm_watches')
        if not {'database_path', 'status'} <= cols:
            return {'available': False}
        result = {'available': True, 'total': 0, 'active': 0, 'paused': 0, 'failed': 0, 'other': 0}
        for status, count in conn.execute('SELECT status,COUNT(*) FROM longterm_watches WHERE database_path=? GROUP BY status', (str(Path(database_path).resolve()),)):
            result['total'] += count
            key = 'active' if status in ('queued', 'backfill', 'watching', 'pausing') else 'failed' if status == 'error' else 'paused' if status == 'paused' else 'other'
            result[key] += count
        if 'error' in cols:
            result['with_error'] = conn.execute("SELECT COUNT(*) FROM longterm_watches WHERE database_path=? AND error IS NOT NULL AND error<>''", (str(Path(database_path).resolve()),)).fetchone()[0]
        return result


def build(conn, *, period, end=None, health=None):
    since, until = period_window(period, end)
    data = trends.query(conn, since=since, until=until, bucket='day')
    data['period'] = period
    data['cases'] = case_counts(conn, since, until)
    data['watch_health'] = health or {'available': False}
    # Source identity in reports is an internal aggregate key, never a title,
    # username, author or contact. Personal-profile sources are omitted.
    if 'kind' in trends.columns(conn, 'entities'):
        personal = {row[0] for row in conn.execute("SELECT id FROM entities WHERE kind IN ('user','bot')")}
        data['sources'] = [row for row in data['sources'] if row['source'] not in personal]
    data['rising_sources'] = sorted((row for row in data['sources'] if row['growth'] > 0),
        key=lambda row: (-row['growth'], -row['flagged'], row['source']))[:10]
    return data


OUTCOMES = {'confirmed': 'Xác nhận', 'false_positive': 'Báo nhầm',
            'needs_more_info': 'Cần thêm thông tin', 'escalated': 'Chuyển cấp', 'dismissed': 'Bỏ qua'}


def _lines(data):
    totals = data['totals']
    rate = 'chưa có lượt duyệt' if totals['confirmed_rate'] is None else f"{totals['confirmed_rate']:.1%}"
    lines = [f"Báo cáo định kỳ — {'tuần' if data['period'] == 'week' else 'tháng'}",
             f"Kỳ UTC: {data['since'][:10]} đến trước {data['until'][:10]}.",
             f"Tổng tin thu thập: {totals['collected']}",
             f"Cần xem xét: {totals['flagged']}",
             f"Heuristic: {totals['flagged_heuristic']}; Jev mới nhất: {totals['flagged_jev']} (có thể trùng nhau).",
             f"Nguy cơ cao (High-risk): {totals['high_risk']}",
             f"Điểm heuristic trung bình: {totals['mean_score']:.2f}; cao nhất: {totals['max_score']}",
             f"Tin đã sửa: {totals['edited']}; đã xóa: {totals['deleted']}",
             'Kết quả duyệt: ' + '; '.join(f'{OUTCOMES[key]}: {value}' for key, value in totals['review_outcomes'].items()),
             f"Tỷ lệ xác nhận trong {totals['reviewed']} tin đã duyệt: {rate} (đại diện precision, không phải độ chính xác toàn bộ).",
             'Nhãn Jev hiện hành: ' + ('; '.join(f'{incitement.LABELS_VI[key]}: {value}' for key, value in sorted(totals['jev_labels'].items()) if key in incitement.LABELS_VI) or 'chưa có nhãn trong bộ quy tắc'),
             'Nguồn có nhiều tin cần xem xét:']
    lines += [f"Nguồn #{row['source']}: {row['flagged']} / {row['collected']} tin" for row in data['sources'][:5]] or ['Chưa có dữ liệu.']
    lines += ['Nguồn tăng nhiều nhất so với kỳ trước cùng độ dài:']
    lines += [f"Nguồn #{row['source']}: {row['previous_flagged']} → {row['flagged']} (+{row['growth']})" for row in data['rising_sources'][:5]] or ['Chưa có nguồn tăng.']
    lines += [f"Từ/cụm từ tăng (ít nhất {data['min_support']} tin; tần suất theo tin):"]
    lines += [f"{row['term']}: {row['previous']} → {row['current']} (+{row['growth']})" for row in data['rising_terms']] or ['Chưa có từ/cụm từ đủ ngưỡng.']
    cases = data['cases']
    lines += [f"Hồ sơ mở mới: {cases['opened']}; đóng trong kỳ: {cases['closed']}" if cases['available'] else 'Hồ sơ: schema chưa hỗ trợ.']
    health = data['watch_health']
    health_labels = {'total': 'Tổng', 'active': 'Đang chạy', 'paused': 'Tạm dừng',
                     'failed': 'Lỗi', 'other': 'Khác', 'with_error': 'Có thông báo lỗi'}
    lines += [('Sức khỏe theo dõi hiện tại: ' + '; '.join(f'{label}: {health.get(key, 0)}' for key, label in health_labels.items()))
              if health['available'] else 'Sức khỏe theo dõi: chưa có trạng thái.']
    lines += ['Cờ = heuristic đủ ngưỡng thuộc nhóm cần rà soát HOẶC nhãn Jev mới nhất thuộc nhóm này; không phải kết luận pháp lý.',
              'Thống kê theo thời điểm thu thập (dự phòng thời điểm đăng); điểm, nhãn và lượt duyệt là kết quả mới nhất hiện tại. Không có điểm thì không tham gia trung bình.',
              'Phân bố Jev chỉ tính kết quả thành công khớp văn bản hiện tại; trường sửa/xóa chưa có trong schema tính là 0.']
    return lines


def render(data, format='md'):
    if format not in ('md', 'html'):
        raise ValueError('Định dạng phải là md hoặc html.')
    lines = _lines(data)
    if format == 'html':
        return ('<!doctype html><html lang="vi"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
                '<title>Báo cáo định kỳ</title><style>body{font:16px/1.6 system-ui,sans-serif;max-width:880px;margin:40px auto;padding:0 24px;color:#18232f}h1{font-size:28px}p{margin:12px 0}@media print{body{margin:0;max-width:none}}</style>'
                '<body><h1>' + escape(lines[0]) + '</h1>' + ''.join('<p>' + escape(line) + '</p>' for line in lines[1:]) + '</body></html>\n')
    # Only aggregates and normalized terms enter Markdown; escape saved labels.
    return '# ' + re_escape(lines[0]) + '\n\n' + '\n\n'.join(re_escape(line) for line in lines[1:]) + '\n'


def re_escape(value):
    import re
    return re.sub(r'([\\`*_{}\[\]<>|])', r'\\\1', value)
