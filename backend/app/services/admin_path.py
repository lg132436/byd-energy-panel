"""后台访问路径：默认 `/admin`，可在后台「系统设置」里改成任意合法路径。

取值优先级（从高到低）：

1. 数据库 `app_settings` 里的 `admin.path` —— 后台改过就用它，立即生效；
2. 环境变量 `BYD_ADMIN_PATH` —— 首次部署时的默认入口，方便用 .env 指定；
3. 内置默认值 `admin`。

"改完立即生效"是怎么做到的：FastAPI 的 SPA 兜底路由**每次请求**都会调用
`get_path()` 重新读数据库，而不是在启动时固化到路由里。所以旧路径立刻
不再返回后台页面（会回落到前台 index.html），新路径立刻可用。
"""

from __future__ import annotations

import re

from sqlalchemy.orm import Session

from .. import config
from . import settings_store

KEY = "admin.path"
BUILTIN_DEFAULT = "admin"

# 只允许小写字母开头的 slug：简单、可放 URL、不区分大小写也不会歧义
PATH_PATTERN = re.compile(r"^[a-z][a-z0-9-]{1,31}$")
MIN_LEN = 2
MAX_LEN = 32

RESERVED: frozenset[str] = frozenset(
    {
        # 接口与框架
        "api",
        "docs",
        "redoc",
        "openapi.json",
        # 静态资源
        "assets",
        "static",
        "index.html",
        "admin.html",
        "favicon.ico",
        # 现有前台页面路由（hash 路由下这些路径由前台接管）
        "charging",
        "fuel",
        "transactions",
        "monthly",
        "notifications",
        "data",
    }
)

MESSAGE_HINT = "路径只能包含小写字母、数字和连字符，需小写字母开头，长度 2–32 位。"


class AdminPathError(RuntimeError):
    """后台路径相关的可预期错误。"""


def normalize(value: str | None) -> str | None:
    """把用户输入规范成合法路径；不合法时返回 None。"""
    if value is None:
        return None
    cleaned = value.strip().strip("/").lower()
    if not PATH_PATTERN.fullmatch(cleaned):
        return None
    return cleaned


def validate(value: str | None) -> str:
    """校验路径，不合法时抛 `AdminPathError`（带可直接展示的原因）。"""
    cleaned = normalize(value)
    if cleaned is None:
        raise AdminPathError(MESSAGE_HINT)
    if cleaned in RESERVED:
        raise AdminPathError(f"「{cleaned}」与现有页面或接口冲突，请换一个路径")
    return cleaned


def get_path(session: Session) -> str:
    """当前生效的后台路径（不含前后斜杠）。"""
    stored = normalize(settings_store.get(session, KEY))
    if stored and stored not in RESERVED:
        return stored
    from_env = normalize(config.admin_path_default())
    if from_env and from_env not in RESERVED:
        return from_env
    return BUILTIN_DEFAULT


def set_path(session: Session, value: str | None) -> dict:
    """修改后台路径并立即生效（提交事务由调用方负责）。"""
    cleaned = validate(value)
    settings_store.set(session, KEY, cleaned)
    session.flush()
    return {"admin_path": cleaned, "url": f"/{cleaned}"}


def reset_path(session: Session) -> dict:
    """清掉数据库里的覆盖值，回到环境变量 / 内置默认。"""
    settings_store.delete(session, KEY)
    session.flush()
    return {"admin_path": get_path(session), "url": f"/{get_path(session)}"}


def is_admin_url(path: str, session: Session) -> bool:
    """请求路径是否落在后台入口下（`/admin` 或 `/admin/...`）。"""
    base = get_path(session)
    clean = path.strip("/")
    return clean == base or clean.startswith(f"{base}/")
