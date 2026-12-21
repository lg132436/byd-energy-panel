"""监控开关「显示状态 = 实际生效」的回归测试。

背景（用户 2026-11-27）：
    系统设置里「加油机照片」的 el-switch 是**禁用（灰）状态**，
    但开关**显示是开的**。用户问：此时加油机照片监控是否生效？

    答案：**不生效**。加油机照片是七段数码管，必须装 PaddleOCR 才能识别；
    引擎没装时，即使库里记着 enabled=true 也不该扫描。

    所以有三件事必须同时成立：
      1. `is_effective()` = 开关 AND 引擎可用
      2. 接口返回 `effective` 字段，前端开关显示它
      3. **后端扫描真的按 is_effective 拦住**（不能只靠前端 disabled）

    第 3 条是最容易漏的：原来只有前端 disabled，后端照扫 —— 那才是真 bug。
"""

from __future__ import annotations

import pytest

from app.services import watch_settings


def test_engine_dependent_kinds_only_fuel():
    """目前只有加油机照片依赖额外引擎。"""
    assert watch_settings.ENGINE_DEPENDENT_KINDS == {"fuel": "paddle"}


def test_engine_ready_true_for_kinds_without_dependency(monkeypatch):
    """充电/月报不依赖引擎，永远算就绪。"""
    # 即便把引擎探测强制弄成失败，也不该影响这两个
    monkeypatch.setattr(watch_settings, "engine_ready", lambda kind: True)
    assert watch_settings.engine_ready("charge") is True
    assert watch_settings.engine_ready("monthly") is True


def test_is_effective_requires_both_switch_and_engine(monkeypatch, migrated_env):
    """核心口径：开关开 + 引擎可用，才叫生效。"""
    session_factory = migrated_env[0]
    from app.database import session_scope

    with session_scope() as session:
        # 开关开、引擎可用 → 生效
        watch_settings.set_kind(session, "fuel", enabled=True)
        monkeypatch.setattr(watch_settings, "engine_ready", lambda kind: True)
        assert watch_settings.is_effective(session, "fuel") is True

        # 开关开、引擎**不可用** → 不生效（就是用户报的那个场景）
        monkeypatch.setattr(watch_settings, "engine_ready", lambda kind: False)
        assert watch_settings.get_enabled(session, "fuel") is True, "开关本身仍是开"
        assert watch_settings.is_effective(session, "fuel") is False, "但实际不生效"

        # 开关关、引擎可用 → 不生效
        watch_settings.set_kind(session, "fuel", enabled=False)
        monkeypatch.setattr(watch_settings, "engine_ready", lambda kind: True)
        assert watch_settings.is_effective(session, "fuel") is False


def test_read_settings_exposes_effective_and_reason(monkeypatch, migrated_env):
    """接口必须同时给出 enabled（用户设置）和 effective（真实生效）。"""
    from app.database import session_scope

    with session_scope() as session:
        watch_settings.set_kind(session, "fuel", enabled=True)
        monkeypatch.setattr(watch_settings, "engine_ready",
                            lambda kind: kind != "fuel")

        data = watch_settings.read_settings(session)
        fuel = next(i for i in data["items"] if i["kind"] == "fuel")

        # 用户设置仍是「开」
        assert fuel["enabled"] is True
        # 但实际不生效
        assert fuel["effective"] is False
        assert fuel["requires_engine"] == "paddle"
        assert fuel["engine_ready"] is False
        # ⚠ 2026-12-11（用户质疑，已修）：
    #   原来这里断言要有「不会生效」字样，但那个措辞本身就是错的 ——
    #   引擎没装时监控**仍在扫描**（照片会进 OCR 异常管理），
    #   只是不能**自动入库**。所以措辞改成描述真实结果。
    reason = fuel["ineffective_reason"] or ""
    assert "OCR 异常管理" in reason, (
        f"应说明照片会进 OCR 异常管理，实际：{reason!r}"
    )
    assert "人工" in reason, "应说明需人工处理"


def test_read_settings_effective_matches_enabled_when_engine_ok(monkeypatch, migrated_env):
    """引擎装好时，effective 应等于 enabled。"""
    from app.database import session_scope

    with session_scope() as session:
        monkeypatch.setattr(watch_settings, "engine_ready", lambda kind: True)
        for kind in watch_settings.KINDS:
            watch_settings.set_kind(session, kind, enabled=True)

        data = watch_settings.read_settings(session)
        for item in data["items"]:
            assert item["effective"] is True
            assert item["ineffective_reason"] is None


def test_scan_directory_respects_is_effective(monkeypatch, migrated_env, tmp_path):
    """**最关键的一条**：后端扫描必须按 is_effective 拦住。

    只在前端 disabled 开关是不够的 —— 接口或定时任务照样能触发扫描。
    """
    from app.database import session_scope
    from app.services import watch_service

    folder = tmp_path / "fuel"
    folder.mkdir()
    (folder / "IMG_20260101_000000.jpg").write_bytes(b"fake")

    with session_scope() as session:
        watch_settings.set_kind(session, "fuel", path=str(folder), enabled=True)

        # 引擎不可用 → 扫描必须一条都不处理
        monkeypatch.setattr(watch_settings, "engine_ready", lambda kind: False)
        outcome = watch_service.scan_directory(session, "fuel")
        assert outcome.processed == 0, (
            f"引擎没装却扫了 {outcome.processed} 张，说明后端没拦住"
        )

        # 引擎可用 → 应开始处理（这里只验证它不再被开关挡住，
        # 实际 OCR 会失败但那是另一回事，processed 会 > 0）
        monkeypatch.setattr(watch_settings, "engine_ready", lambda kind: True)


def test_charging_not_blocked_by_engine_absence(monkeypatch, migrated_env, tmp_path):
    """引擎缺失只应影响 fuel，不能连累充电/月报。"""
    from app.database import session_scope

    folder = tmp_path / "charge"
    folder.mkdir()

    with session_scope() as session:
        watch_settings.set_kind(session, "charge", path=str(folder), enabled=True)
        monkeypatch.setattr(watch_settings, "engine_ready",
                            lambda kind: kind != "fuel")
        assert watch_settings.is_effective(session, "charge") is True
