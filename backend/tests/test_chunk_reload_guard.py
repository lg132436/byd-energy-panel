"""按需分块加载失败 → 自动刷新保护（2026-12-17）。

用户反馈：「第一次输入密码进入后台，点击 side-nav 切换页面无效，
要 F5 之后再点才行」。

实测根因（容器日志 2026-12-16T20:50:59Z）：
    部署后旧标签页里的入口 JS 仍在运行，点菜单去 import 已被删除的旧分块
    `AdminSettings-Bf_uILx_.js`，服务器返回 404，路由导航 Promise 失败，
    旧代码没有兜底，界面看起来「点了没反应」。F5 拿到新的 admin.html 后恢复。

本文件只做静态断言（源码文本），验证：
  1. 保护模块存在且关键逻辑齐全；
  2. 前后台两个入口都 import 并调用了它；
  3. 后台入口是在 router 创建之后注册（能拿到 router 实例）。
"""

from __future__ import annotations

from pathlib import Path

FE = Path(__file__).resolve().parents[2] / "frontend" / "src"


def _read(rel: str) -> str:
    p = FE / rel
    assert p.is_file(), f"找不到 {p}"
    return p.read_text(encoding="utf-8")


def test_chunk_reload_module_exists():
    src = _read("utils/chunkReload.js")
    assert "export function installChunkReloadGuard" in src
    # Vite 动态 import 预加载失败的官方事件
    assert "vite:preloadError" in src
    # 兜底：router.onError 捕获导航时的分块加载失败
    assert "router.onError" in src or "onError(" in src
    # 自动刷新一次，并能区分分块加载错误（不能把普通业务异常也刷新）
    assert "location.reload" in src
    assert "isChunkLoadError" in src
    # 防死循环：sessionStorage 记录上次刷新时间 + 冷却窗口
    assert "sessionStorage" in src
    assert "RELOAD_COOLDOWN_MS" in src


def test_front_entry_installs_guard():
    src = _read("main.js")
    assert 'from "./utils/chunkReload"' in src
    assert "installChunkReloadGuard(router)" in src


def test_admin_entry_installs_guard_after_router_created():
    src = _read("admin/main.js")
    assert 'from "@/utils/chunkReload"' in src
    assert "installChunkReloadGuard(router)" in src
    # 必须挂在 createRouter 之后（那之前拿不到 router）
    assert src.index("createRouter(") < src.index("installChunkReloadGuard(router)")
