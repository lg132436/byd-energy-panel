"""系统设置「检查更新」后端（用户 2026-12-21）。

更新源：GitHub Releases。
- 配置 `BYD_UPDATE_REPO=owner/repo`（必填才检查），可选 `BYD_UPDATE_TOKEN`
  用于私有仓库（GitHub PAT 只需 read 权限即可，或者 Actions 自动 token 不适用本接口）。
- 请求 GitHub `GET /repos/{owner}/{repo}/releases/latest`；
  `releases/latest` 不会返回 draft / prerelease，只有正式 Release 才会被当成新版本。
- 当前版本来自 `app.version.APP_VERSION`（当前 2.3），按数字段比较：
  2.0 < 2.0.1 < 2.1 < 2.2 < 2.3 < 3.0。
- 不做自动安装，只返回是否有更新，由管理员决定怎么升级 Docker。
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime

from ..version import APP_VERSION

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_VER_RE = re.compile(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[-+].*)?$")


def _clean_version(value: object) -> str:
    return str(value or "").strip().lstrip("vV")


def _version_key(value: object) -> tuple[int, int, int] | None:
    match = _VER_RE.match(str(value or "").strip())
    if not match:
        return None
    # 2.0 → (2,0,0)，2.0.1 → (2,0,1)，2.1 → (2,1,0)，2.2 → (2,2,0)，2.3 → (2,3,0)
    return tuple(int(x or 0) for x in match.groups()[:3])  # type: ignore[return-value]


def compare_versions(a: object, b: object) -> int:
    """返回 -1 / 0 / 1；无法解析的版本返回 0（不误报更新）。"""
    ka, kb = _version_key(a), _version_key(b)
    if ka is None or kb is None:
        return 0
    return (ka > kb) - (ka < kb)


def _result(status: str, message: str, *, ok: bool, repo: str, **extra) -> dict:
    return {
        "ok": ok,
        "status": status,
        "configured": bool(repo),
        "repo": repo or None,
        "current_version": APP_VERSION,
        "latest_version": None,
        "has_update": False,
        "message": message,
        "release_name": None,
        "release_url": None,
        "published_at": None,
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        **extra,
    }


def check_for_update(repo: str | None = None) -> dict:
    """查询 GitHub 最新正式 Release 并和 APP_VERSION 比较。"""
    repo_value = (repo if repo is not None else os.environ.get("BYD_UPDATE_REPO", "")).strip().strip("/")
    if not repo_value:
        return _result(
            "unconfigured",
            "未配置更新源（请设置环境变量 BYD_UPDATE_REPO=owner/repo）",
            ok=True,
            repo="",
        )
    if not _REPO_RE.match(repo_value):
        return _result(
            "error",
            "更新源格式不正确（BYD_UPDATE_REPO 应为 owner/repo）",
            ok=False,
            repo=repo_value,
        )

    url = f"https://api.github.com/repos/{repo_value}/releases/latest"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"byd-energy-panel/{APP_VERSION}",
    }
    token = os.environ.get("BYD_UPDATE_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:  # noqa: S310 - 固定 GitHub HTTPS 地址
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return _result(
                "no_release",
                "仓库还没有发布正式 Release（请先在 GitHub 创建 Release）",
                ok=True,
                repo=repo_value,
            )
        return _result(
            "error",
            f"检查更新失败：GitHub 返回 HTTP {exc.code}",
            ok=False,
            repo=repo_value,
        )
    except Exception as exc:  # noqa: BLE001 - 网络/JSON 错误统一返回可读信息
        return _result(
            "error",
            f"检查更新失败：{exc}",
            ok=False,
            repo=repo_value,
        )

    latest = _clean_version(payload.get("tag_name") or payload.get("name"))
    if not latest or _version_key(latest) is None:
        return _result(
            "error",
            "GitHub Release 没有可识别的版本号",
            ok=False,
            repo=repo_value,
        )

    has_update = compare_versions(latest, APP_VERSION) > 0
    result = _result(
        "update_available" if has_update else "up_to_date",
        f"发现新版本 v{latest}" if has_update else f"当前已是最新版本 v{APP_VERSION}",
        ok=True,
        repo=repo_value,
        latest_version=latest,
        has_update=has_update,
        release_name=payload.get("name") or None,
        release_url=payload.get("html_url") or None,
        published_at=payload.get("published_at") or None,
    )
    return result
