"""`app_settings` 键值表的读写封装。

标题、图标、后台路径、管理员密码哈希都存在这张表里：
改完立即生效、不需要重建容器，并且随数据库一起被备份 / 恢复。

为什么这些配置不放在环境变量里：它们是"运行期可改"的设置。
环境变量只负责**首次初始化**（见 `admin_auth.ensure_bootstrap`
和 `admin_path.get_path`），之后的权威值在数据库。
"""

from __future__ import annotations

from sqlalchemy import select

from sqlalchemy.orm import Session

from ..models import AppSetting


def get(session: Session, key: str) -> str | None:
    """读取一个配置项；不存在时返回 None。"""
    row = session.get(AppSetting, key)
    return row.value if row else None


def set(session: Session, key: str, value: str | None) -> None:
    """写入一个配置项（不存在则插入）。"""
    row = session.get(AppSetting, key)
    if row is None:
        session.add(AppSetting(key=key, value=value))
    else:
        row.value = value


def delete(session: Session, key: str) -> None:
    row = session.get(AppSetting, key)
    if row is not None:
        session.delete(row)


def as_dict(session: Session, prefix: str | None = None) -> dict[str, str | None]:
    stmt = select(AppSetting)
    if prefix:
        stmt = stmt.where(AppSetting.key.like(f"{prefix}%"))
    return {row.key: row.value for row in session.execute(stmt).scalars().all()}
