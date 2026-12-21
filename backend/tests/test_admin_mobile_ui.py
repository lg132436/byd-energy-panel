"""后台手机版 + 手机端翻页弹窗（用户 2026-12-18 晚）。

用户原话：
1. 这两张手机截图，翻页组件的弹窗太大了，占据了整个屏幕，而且字号也很大 根本没必要。修一下。
2. 参考前台手机版，给后台做手机界面，主要是以下带表格和弹窗的板块：
   充电数据管理 / 加油数据管理 / 月综合统计 / 通知 / OCR 异常管理 / 充电订单解析。
   /admin/logs 日志页面的 log-box 显示也有问题。
   其他页面手机适配问题你再检查一下。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FE = ROOT / "frontend" / "src"
ADMIN_VIEWS = FE / "admin" / "views"


def _read(rel: str) -> str:
    return (FE / rel).read_text(encoding="utf-8")


def test_mobile_pager_no_longer_uses_native_select_picker():
    """Android 原生 select 会弹全屏大字选项；改成自绘小弹窗。"""
    pager = _read("mobile/MobilePager.vue")
    assert "<select" not in pager
    assert 'class="m-pager-panel"' in pager
    assert 'class="m-pager-grid"' in pager
    assert 'class="m-pager-jump-input"' in pager
    assert "applyJump" in pager and "closePicker" in pager
    css = _read("styles/mobile.css")
    assert ".m-pager-panel {" in css
    assert "width: min(300px, 100%);" in css
    assert "max-height: min(60vh, 420px);" in css
    assert ".m-pager-grid button {" in css


def test_admin_shell_provides_mobile_flag_and_mobile_styles():
    app = _read("admin/AdminApp.vue")
    assert "useMobileLayout" in app
    assert 'provide("adminIsMobile", isMobile)' in app
    main = _read("admin/main.js")
    assert '"../styles/mobile.css"' in main
    assert '"../styles/admin-mobile.css"' in main
    css = _read("styles/admin-mobile.css")
    assert ".admin-mobile.mobile-shell" in css
    assert "width: calc(100vw - 16px) !important;" in css
    assert ".review-dialog .split3" in css
    assert "height: auto !important;" in css


def test_five_admin_table_pages_have_dedicated_mobile_card_view():
    names = [
        "AdminCharging.vue",
        "AdminFuel.vue",
        "AdminMonthly.vue",
        "AdminNotifications.vue",
        "AdminOcrIssues.vue",
    ]
    for name in names:
        src = (ADMIN_VIEWS / name).read_text(encoding="utf-8")
        assert 'v-if="isMobile"' in src, name
        assert "admin-mobile mobile-shell" in src, name
        assert "MobilePager" in src, name
        assert "admin-m-actions" in src, name
        assert "adminIsMobile" in src, name


def test_admin_logs_mobile_logbox_has_usable_height_and_scroll():
    src = (ADMIN_VIEWS / "AdminLogs.vue").read_text(encoding="utf-8")
    assert "@media (max-width: 767px)" in src
    assert "height: 52vh;" in src
    assert "min-height: 260px;" in src
    assert "grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);" in src
    assert "white-space: pre-wrap;" in src


def test_admin_ai_has_narrow_screen_table_scroll():
    src = (ADMIN_VIEWS / "AdminAi.vue").read_text(encoding="utf-8")
    assert "@media (max-width: 767px)" in src
    assert ".field-table-wrap {" in src
    assert "overflow-x: auto;" in src
    assert "min-width: 560px;" in src


def test_admin_home_and_data_runtime_info_single_column_on_mobile():
    for name in ("AdminHome.vue", "AdminData.vue"):
        src = (ADMIN_VIEWS / name).read_text(encoding="utf-8")
        assert ':column="isMobile ? 1 : 2"' in src, name
        assert 'inject("adminIsMobile"' in src, name


def test_ocr_issue_api_exports_issue_image_blob():
    """AdminOcrIssues.openReview 调用的方法必须存在于 ocrIssueApi。"""
    api = _read("api/index.js")
    start = api.index("export const ocrIssueApi = {")
    section = api[start:]
    assert "issueImageBlob:" in section
    assert "/api/ocr/issues/${notificationId}/file" in section
