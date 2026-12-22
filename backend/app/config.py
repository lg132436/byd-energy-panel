"""运行配置。

所有路径都相对项目根目录解析；容器内通过环境变量覆盖。
"""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent  # byd-energy/
APP_ROOT = Path(__file__).resolve().parent
# ⚠ 2026-11-27（2.0）：`BACKEND_ROOT` 原本只用于定位 migration 目录，
#   迁移代码删除后已无用，一并去掉。恢复时加回：
#   BACKEND_ROOT = PROJECT_ROOT / "backend"

# 数据目录：容器内由 compose 挂载到 /data
DATA_DIR = Path(os.environ.get("BYD_DATA_DIR", PROJECT_ROOT / "data")).resolve()
DB_PATH = Path(os.environ.get("BYD_DB_PATH", DATA_DIR / "byd-energy-panel.db")).resolve()
BACKUP_DIR = Path(os.environ.get("BYD_BACKUP_DIR", DATA_DIR / "backups")).resolve()
LOG_DIR = Path(os.environ.get("BYD_LOG_DIR", DATA_DIR / "logs")).resolve()

STATIC_DIR = Path(os.environ.get("BYD_STATIC_DIR", APP_ROOT / "static")).resolve()
UPLOAD_DIR = Path(os.environ.get("BYD_UPLOAD_DIR", DATA_DIR / "uploads")).resolve()

BUSINESS_TZ = "Asia/Shanghai"

# 前端构建产物缺失时，根路径返回的提示
SPA_FALLBACK_HINT = "前端尚未构建：请在 frontend/ 执行构建，或使用 docker 镜像内的构建产物。"

# 数据里标识充电 / 加油的分类值
CATEGORY_CHARGE = "充电金额"
CATEGORY_FUEL = "加油"


def admin_password() -> str | None:
    """后台管理密码的**首次初始化种子**。

    只在数据库里还没有密码哈希时被使用（见 `services.admin_auth.ensure_bootstrap`）。
    一旦在后台「系统设置」里改过密码，权威值就变成数据库里的哈希，
    再改这个环境变量不会覆盖它 —— 否则容器重启后密码会"变回去"。

    未配置时返回 None：此时后台入口对所有人关闭，
    避免公网分享后因为"忘了配密码"而裸奔。
    """
    value = os.environ.get("BYD_ADMIN_PASSWORD", "").strip()
    return value or None


def admin_password_enabled() -> bool:
    """环境变量里是否配置了密码种子。"""
    return admin_password() is not None


def admin_path_default() -> str:
    """后台默认访问路径（仅当数据库里没有覆盖值时生效）。"""
    value = os.environ.get("BYD_ADMIN_PATH", "").strip().strip("/")
    return value or "admin"


def is_production() -> bool:
    """生产模式关闭交互式 API 文档；开发默认保留 /docs 便于调试。"""
    return os.environ.get("BYD_ENV", "development").strip().lower() in {
        "production", "prod",
    }


def trust_proxy_headers() -> bool:
    """仅当服务无法绕过反向代理直连时，才信任其 X-Forwarded-For。"""
    return os.environ.get("BYD_TRUST_PROXY_HEADERS", "0").strip().lower() in {"1", "true", "yes"}


def ai_allowed_hosts() -> frozenset[str]:
    """允许 AI 请求访问的 HTTPS 主机名白名单（逗号分隔）。"""
    raw = os.environ.get("BYD_AI_ALLOWED_HOSTS", "api.deepseek.com")
    return frozenset(
        item.strip().lower().rstrip(".") for item in raw.split(",") if item.strip()
    )


def brand_icon_max_bytes() -> int:
    """自定义品牌图标的体积上限（字节）。"""
    return 512 * 1024


def ensure_dirs() -> None:
    for path in (DATA_DIR, BACKUP_DIR, LOG_DIR, UPLOAD_DIR):
        path.mkdir(parents=True, exist_ok=True)
    try:
        BACKUP_DIR.chmod(0o700)
    except OSError:
        pass
