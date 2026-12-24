"""版本号统一为 2.3；显示在 side-brand-sub；系统设置提供检查更新（用户 2026-12-21）。"""

from __future__ import annotations

import json
from pathlib import Path

FE = Path(__file__).resolve().parents[2] / "frontend" / "src"


def _read(rel: str) -> str:
    return (FE / rel).read_text(encoding="utf-8")


def test_health_and_admin_config_report_version_2_2(client):
    from app.version import APP_NAME

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["version"] == "2.3"

    config = client.get("/api/admin/config")
    assert config.status_code == 200
    assert config.json()["version"] == "2.3"
    assert config.json()["brand"]["title"] == APP_NAME
    assert APP_NAME == "BYD车辆能耗与费用面板"


def test_saved_brand_titles_are_not_rewritten(session):
    from app.services import brand, settings_store

    for title in ("车辆能耗与成本面板", "车辆能耗与费用面板", "我的能耗面板"):
        settings_store.set(session, brand.KEY_TITLE, title)
        session.flush()
        assert brand.read_settings(session)["title"] == title


def test_version_shown_in_brand_sub_and_update_panel_in_settings():
    app = _read("admin/AdminApp.vue")
    assert '<div class="side-brand-sub">' in app
    assert '管理后台 v{{ auth.config.version || "2.3" }}' in app
    assert 'v-if="updateAvailable"' in app
    assert 'class="side-update-badge"' in app
    assert '@click="goToUpdatePanel"' in app
    assert "top-version" not in app
    home = _read("admin/views/AdminHome.vue")
    assert "app-version-row" not in home
    assert "app-version-pill" not in home

    settings = _read("admin/views/AdminSettings.vue")
    for token in ("版本与更新", "检查更新", "checkingUpdate", "checkUpdate", "updateResult", "BYD_UPDATE_REPO"):
        assert token in settings, token
    api = _read("api/index.js")
    assert 'checkUpdate: () => http.get("/admin/update-check")' in api

    # npm 严格要求 3 段 semver；业务/接口/镜像统一显示 2.3（等价 2.3.0）
    pkg = json.loads((FE.parent / "package.json").read_text(encoding="utf-8"))
    assert pkg["version"] == "2.3.0"
    store = _read("admin/store.js")
    assert 'version: "2.3"' in store


def test_update_check_runs_automatically_and_prompt_scrolls_to_update_panel():
    app = _read("admin/AdminApp.vue")
    assert "updateState.lastGood?.has_update === true" in app
    assert 'router.push("/settings")' in app
    assert 'document.querySelector(".update-panel")' in app
    assert "scrollIntoView" in app
    # 登录、轮询、窗口重新聚焦都会触发自动检查。
    assert app.count("checkForUpdate().catch") >= 3

    store = _read("admin/store.js")
    for token in (
        "export const updateState",
        "export async function checkForUpdate",
        "UPDATE_TTL_MS",
        "adminApi.checkUpdate()",
        "localStorage.setItem",
        "if (!auth.authed) return null",
        "clearUpdateState()",
    ):
        assert token in store, token

    settings = _read("admin/views/AdminSettings.vue")
    assert "checkForUpdate({ force: true })" in settings
    assert "checkForUpdate().catch" in settings
    css = _read("styles/admin.css")
    assert ".side-update-badge" in css
    assert ".side-update-badge:focus-visible" in css


def test_brand_title_within_twelve_chars_uses_single_line_style():
    app = _read("admin/AdminApp.vue")
    assert ':class="{ \'is-single-line\': brandTitleFitsSingleLine }"' in app
    assert "Array.from(String(auth.config.brand?.title || \"\").trim()).length <= 12" in app
    assert ':style="{ fontSize: brandTitleFontSize }"' in app
    assert "brandTitleFontSize = computed" in app
    assert "Math.max(12, Math.min(16" in app
    css = _read("styles/admin.css")
    assert ".side-brand-title.is-single-line" in css
    single_line = css.split(".side-brand-title.is-single-line", 1)[1].split("}", 1)[0]
    assert "white-space: nowrap" in single_line
    assert "font-size: 12px" in single_line
    settings = _read("admin/views/AdminSettings.vue")
    assert 'ElMessage.success("页面品牌已保存，刷新后生效")' in settings
    assert "页面品牌已保存，前台刷新后生效" not in settings


def test_update_check_endpoint_requires_admin_and_reports_unconfigured(client, admin_client, monkeypatch):
    monkeypatch.delenv("BYD_UPDATE_REPO", raising=False)
    assert client.get("/api/admin/update-check").status_code in (401, 403)
    res = admin_client.get("/api/admin/update-check")
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["configured"] is False
    assert data["status"] == "unconfigured"
    assert data["current_version"] == "2.3"
