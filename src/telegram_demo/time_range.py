"""Khoảng thời gian thu thập, dùng chung cho CLI Telegram API và bản web.

Người dùng nhập ngày (YYYY-MM-DD) hoặc mốc ISO 8601. Ngày trần được hiểu theo
giờ địa phương: `since` là đầu ngày, `until` là hết ngày (mốc loại trừ bằng
đầu ngày kế tiếp). Mốc ISO có múi giờ thì dùng đúng mốc đó và cũng là mốc loại
trừ. Mọi so sánh quy về UTC để `posted_at` của Telegram (UTC) khớp.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone


def parse_boundary(value, *, end_of_day: bool = False) -> datetime | None:
    """Đổi một mốc người dùng nhập thành datetime UTC; rỗng trả None.

    `end_of_day` chỉ ảnh hưởng tới ngày trần: cộng thêm một ngày để mốc cuối
    thành giới hạn loại trừ (tin đúng nửa đêm hôm sau không bị lấy).
    """
    text = str(value or "").strip()
    if not text:
        return None
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        try:
            day = date.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(f"Ngày không hợp lệ: {text}") from exc
        moment = datetime.combine(day, time.min).astimezone()
        if end_of_day:
            moment += timedelta(days=1)
        return moment.astimezone(timezone.utc)
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Mốc thời gian không hợp lệ: {text}") from exc
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return moment.astimezone(timezone.utc)


def parse_range(since_value, until_value) -> tuple[datetime | None, datetime | None]:
    """Đổi cả hai mốc và kiểm tra thứ tự; lỗi thứ tự cũng là ValueError."""
    since = parse_boundary(since_value)
    until = parse_boundary(until_value, end_of_day=True)
    if since and until and since >= until:
        raise ValueError("Mốc bắt đầu phải trước mốc kết thúc.")
    return since, until


def as_utc(value) -> datetime | None:
    """Đổi datetime hoặc chuỗi ISO (thường UTC) sang datetime UTC; hỏng thì None."""
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def in_range(posted_at, since: datetime | None, until: datetime | None) -> bool:
    """Tin có nằm trong khoảng không; thiếu thời gian thì loại khi có giới hạn."""
    if since is None and until is None:
        return True
    moment = as_utc(posted_at)
    if moment is None:
        return False
    if since is not None and moment < since:
        return False
    if until is not None and moment >= until:
        return False
    return True


def older_than(posted_at, since: datetime | None) -> bool:
    """Tin cũ hơn mốc bắt đầu — dùng để dừng phân trang lịch sử."""
    if since is None:
        return False
    moment = as_utc(posted_at)
    return moment is not None and moment < since


def trim_range(records: list[dict], since: datetime | None, until: datetime | None) -> list[dict]:
    """Giữ các bản ghi trong khoảng; không đặt giới hạn thì trả nguyên danh sách."""
    if since is None and until is None:
        return records
    return [rec for rec in records if in_range(rec.get("posted_at"), since, until)]
