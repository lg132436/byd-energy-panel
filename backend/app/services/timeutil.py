"""时间与月份工具：统一使用 Asia/Shanghai 业务时区。"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

BUSINESS_TZ = ZoneInfo("Asia/Shanghai")


def now_local() -> datetime:
    """当前业务时间（带时区，精确到秒）。"""
    return datetime.now(BUSINESS_TZ).replace(microsecond=0)


def to_local(value: datetime | None) -> datetime | None:
    """把数据库中的时间规范为 Asia/Shanghai 时区的 aware datetime。"""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=BUSINESS_TZ)
    return value.astimezone(BUSINESS_TZ)


def month_key(value: datetime | date | None) -> str | None:
    """返回 YYYY-MM。"""
    if value is None:
        return None
    return f"{value.year:04d}-{value.month:02d}"


def parse_month(text: str | None) -> tuple[int, int] | None:
    """解析 YYYY-MM，非法返回 None。"""
    if not text:
        return None
    parts = text.strip().split("-")
    if len(parts) != 2:
        return None
    try:
        year, month = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if not 1 <= month <= 12:
        return None
    return year, month


def month_label(year: int, month: int) -> str:
    """月份标签格式：YY/MM。"""
    return f"{year % 100:02d}/{month:02d}"
