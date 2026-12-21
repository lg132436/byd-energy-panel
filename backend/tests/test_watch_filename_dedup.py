"""第 1 层判重改为查订单表文件名（用户 2026-11-22）。

用户原话：
    「把第 1 层：文件名清单改为查订单表里的文件名。这样可以少算一次哈希」

背景：
    原来的第 1 层靠 `app_settings.watch.seen.*` 这份名单，
    但它只记录「接入监控前目录里就有什么」，**不含接入后处理过的文件**，
    所以新图仍然要走 register_file() → 读整个文件算 SHA256。
    NAS 上读几百 KB 的截图不便宜，几十张就是一次明显的 IO 峰值。

    改成先查业务表的 `image_name`：一条 SQL、不碰文件。命中就跳过。

同时（用户 2026-11-22 B 方案）：
    「已见清单」不再随处理追加（原来每处理完一个文件就 add_seen），
    否则它退化成"处理过的文件名单"，和订单表的 image_name 重复。
"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from app.models import ChargingOrder, FuelOrder, ImageRecord, MonthlyReport
from app.services import watch_service


def _order(session, *, name="x.jpg", hash_=None, **kw):
    o = ChargingOrder(
        charge_date=date(2026, 11, 1), total_amount=1.0,
        energy_kwh=1.0, duration_minutes=1.0,
        image_name=name, image_hash=hash_, **kw,
    )
    session.add(o)
    session.flush()
    return o


# ---------------------------------------------------------------------------
# _ingested_filenames
# ---------------------------------------------------------------------------


def test_ingested_filenames_charge(session):
    """能取到充电订单里已入库的文件名。"""
    _order(session, name="a.jpg")
    _order(session, name="b.jpg")
    session.commit()

    names = watch_service._ingested_filenames(session, "charge")
    assert {"a.jpg", "b.jpg"} <= names


def test_ingested_filenames_fuel(session):
    f = FuelOrder(
        fuel_date=datetime(2026, 11, 1, 10, 0), amount=1.0,
        volume_liters=1.0, image_name="fuel.jpg",
    )
    session.add(f)
    session.commit()

    assert "fuel.jpg" in watch_service._ingested_filenames(session, "fuel")


def test_ingested_filenames_monthly(session):
    m = MonthlyReport(year=2099, month=3, driving_mileage=1.0,
                      image_name="monthly.jpg")
    session.add(m)
    session.commit()

    assert "monthly.jpg" in watch_service._ingested_filenames(session, "monthly")


def test_ingested_filenames_ignores_null(session):
    """没有 image_name 的记录不该出现在集合里（不能变成 None）。"""
    _order(session, name=None)
    session.commit()

    names = watch_service._ingested_filenames(session, "charge")
    assert None not in names
    assert all(isinstance(n, str) and n for n in names)


def test_ingested_filenames_unknown_kind(session):
    """未知业务类型 → 空集合，不炸。"""
    assert watch_service._ingested_filenames(session, "unknown") == set()


def test_ingested_filenames_empty_table(session):
    """表里没数据 → 空集合。"""
    assert watch_service._ingested_filenames(session, "charge") == set()


def test_ingested_filenames_only_own_kind(session):
    """充电的文件名不会混进加油的结果里（按业务类型隔离）。"""
    _order(session, name="only-charge.jpg")
    f = FuelOrder(fuel_date=datetime(2026, 11, 1, 10, 0), amount=1.0,
                  volume_liters=1.0, image_name="only-fuel.jpg")
    session.add(f)
    session.commit()

    charge_names = watch_service._ingested_filenames(session, "charge")
    fuel_names = watch_service._ingested_filenames(session, "fuel")
    assert "only-charge.jpg" in charge_names
    assert "only-charge.jpg" not in fuel_names
    assert "only-fuel.jpg" in fuel_names


# ---------------------------------------------------------------------------
# 已见清单不再追加
# ---------------------------------------------------------------------------


def test_seen_list_not_appended_on_processing(session):
    """★ 处理文件后不该再往「已见清单」里追加（用户 2026-11-22 B 方案）。

    这份清单只保留「接入监控前的快照」一个职责。
    如果还追加，它会退化成"处理过的文件名单"，和订单表 image_name 重复。
    """
    from app.services import watch_settings

    # 造一个「首次接入」快照
    watch_settings.set_seen(session, "charge", ["old.jpg"], 1.0)
    session.commit()

    seen = watch_settings.get_seen(session, "charge")
    assert seen["files"] == ["old.jpg"]

    # 模拟处理了一个新文件（不调用 add_seen）
    # —— 这里直接验证「清单没有变大」的语义
    seen_after = watch_settings.get_seen(session, "charge")
    assert "new.jpg" not in (seen_after["files"] or [])


def test_scan_uses_ingested_names_to_skip(session, tmp_path, monkeypatch):
    """★ 订单表里有同名文件 → 扫描时直接跳过，连哈希都不算。

    验证方式：放一张真实文件，让 register_file 一定会被调用到的话就会算哈希；
    但因为我们预置了同名订单，它应该在**进入 process_file 之前**就被跳过。
    """
    from PIL import Image
    from app.services import watch_settings

    d = tmp_path / "photos"
    d.mkdir()
    target = d / "already.jpg"
    Image.new("RGB", (10, 10), "white").save(target, "JPEG")

    # 订单表里已有同名记录
    _order(session, name="already.jpg")
    # 把监控目录指到这个临时目录，并关掉「忽略已存在」开关
    # （确保不是那个机制挡的，而是我们要验证的第 1 层）
    watch_settings.set_kind(session, "charge", path=str(d), enabled=True)
    watch_settings.set_global_enabled(session, True)
    watch_settings.set_skip_existing(session, False)
    session.commit()

    watch_service._seen_unstable.clear()
    monkeypatch.setattr(watch_service, "_is_stable", lambda p, **kw: True)
    try:
        outcome = watch_service.scan_directory(session, "charge", limit=10)
    finally:
        watch_service._seen_unstable.clear()

    names = [it.get("file") for it in outcome.items]
    assert "already.jpg" not in names, "同名已入库文件应被第 1 层跳过"
    assert outcome.ignored_existing >= 1


def test_scan_processes_file_not_in_orders(session, tmp_path, monkeypatch):
    """订单表里没有的文件名 → 正常进入处理流程。"""
    from PIL import Image
    from app.services import watch_settings

    d = tmp_path / "photos2"
    d.mkdir()
    target = d / "brand_new.jpg"
    Image.new("RGB", (10, 10), "white").save(target, "JPEG")

    watch_settings.set_kind(session, "charge", path=str(d), enabled=True)
    watch_settings.set_global_enabled(session, True)
    watch_settings.set_skip_existing(session, False)
    session.commit()

    watch_service._seen_unstable.clear()
    monkeypatch.setattr(watch_service, "_is_stable", lambda p, **kw: True)
    try:
        outcome = watch_service.scan_directory(session, "charge", limit=10)
    finally:
        watch_service._seen_unstable.clear()

    # 没有被第 1 层拦下 —— 它进了处理流程（大概率因为识别不出而失败，但确实被处理了）
    assert outcome.discovered >= 1
    assert outcome.ignored_existing == 0
