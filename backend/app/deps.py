"""通用依赖与查询辅助。"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime, time

from fastapi import HTTPException, Query
from sqlalchemy.orm import Session

from .database import get_session_factory


def get_db() -> Iterator[Session]:
    """请求级数据库会话。"""
    factory = get_session_factory()
    session = factory()
    try:
        yield session
    finally:
        session.close()


class Pagination:
    """分页参数容器。"""

    def __init__(self, page: int = 1, page_size: int = 20) -> None:
        self.page = max(1, page)
        self.page_size = max(1, min(page_size, 500))

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size

    def meta(self, total: int, grand_total: int | None = None) -> dict:
        """分页元信息。

        total       当前筛选条件下的总条数（会随筛选变化）
        grand_total 不带任何筛选条件时的全表条数（**永远不变**）

        为什么要区分：页面顶部的横幅「共 189 条充电订单」必须始终显示全量，
        分页条那行才显示「当前筛选 X 条、共 Y 条」。两者混用会导致
        筛选后横幅数字跟着变，用户 2026-11-14 报过这个 bug。
        """
        pages = (total + self.page_size - 1) // self.page_size if total else 0
        return {
            "total": total,
            "grand_total": total if grand_total is None else grand_total,
            "page": self.page,
            "page_size": self.page_size,
            "pages": pages,
        }


def pagination(
    page: int = Query(1, ge=1, description="页码，从 1 开始"),
    page_size: int = Query(20, ge=1, le=500, description="每页条数"),
) -> Pagination:
    return Pagination(page=page, page_size=page_size)


def parse_date_start(value: str | None) -> datetime | None:
    """把 YYYY-MM-DD 解析为当天 00:00:00。"""
    if not value:
        return None
    try:
        return datetime.combine(date.fromisoformat(value), time.min)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="日期格式应为 YYYY-MM-DD") from exc


def parse_date_end(value: str | None) -> datetime | None:
    """把 YYYY-MM-DD 解析为当天 23:59:59，保证区间包含当天全部记录。"""
    if not value:
        return None
    try:
        return datetime.combine(date.fromisoformat(value), time(23, 59, 59, 999999))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="日期格式应为 YYYY-MM-DD") from exc
