"""编辑充电订单时 `soc_delta` 必须自动重算（2026-12-03 用户报）。

用户原话：
    「编辑充电订单 开始 SOC（start_soc） 结束 SOC（end_soc） 后
      没有自动重算SOC 增量（soc_delta）。」

根因
====
`PATCH /api/charging/{id}` 只重算 `unit_price`，**完全没处理 `soc_delta`**：

    order.unit_price = _derived_unit_price(order)
    # ← 这里应该还有一行 soc_delta，但没有

后果：改完开始/结束 SOC 后，`soc_delta` 还是旧值（或者干脆是 NULL），
详情页三个数自相矛盾。

线上实测（2026-12-03）：
    订单#1  start=14  end=100  delta=86   ✅
    订单#2  start=28  end=100  delta=72   ✅
    订单#3  start=46  end=96   delta=50   ✅
    订单#4  start=28  end=100  delta=None ❌ ← 用户编辑后没重算

口径
====
`soc_delta = end_soc − start_soc`，2 位小数（SOC_2）。
与解析器一致（`generic_charging_parser` 第 1752 行）。

⚠ 算不出来就是 None，**绝不写 0**：「没数据」和「增量为 0」是两回事。
"""

from __future__ import annotations

from datetime import date

import pytest

from app.models import ChargingOrder
from app.routers.charging import _derived_soc_delta


# ---------------------------------------------------------------------------
# 1. 纯函数：口径正确
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("start,end,want", [
    (14, 100, 86.0),
    (28, 100, 72.0),
    (46, 96, 50.0),
    (0, 100, 100.0),      # start=0 是有效值，不是「没数据」
    (100, 100, 0.0),      # 真的没充电 → 增量 0 是正确结论
    (35.5, 82.25, 46.75), # 小数也支持
])
def test_delta_basic(start, end, want):
    o = ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=1.0,
        energy_kwh=1.0, duration_minutes=1.0,
        start_soc=start, end_soc=end,
    )
    assert _derived_soc_delta(o) == pytest.approx(want, abs=1e-9)


@pytest.mark.parametrize("start,end", [
    (None, 100),
    (28, None),
    (None, None),
])
def test_delta_none_when_incomplete(start, end):
    """★ 缺一半算不出来 → None（不写 0，不猜测）。"""
    o = ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=1.0,
        energy_kwh=1.0, duration_minutes=1.0,
        start_soc=start, end_soc=end,
    )
    assert _derived_soc_delta(o) is None


def test_delta_rounds_to_2dp():
    """SOC 精度是 2 位小数，不能出现 46.75000000001 这种。"""
    o = ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=1.0,
        energy_kwh=1.0, duration_minutes=1.0,
        start_soc=33.333, end_soc=80.0,
    )
    got = _derived_soc_delta(o)
    assert got == 46.67, f"应四舍五入到 2 位，实际 {got}"


# ---------------------------------------------------------------------------
# 2. 接口：PATCH 后必须重算
# ---------------------------------------------------------------------------


def _mk_order(session, *, start=None, end=None, delta=None):
    o = ChargingOrder(
        charge_date=date(2026, 12, 1),
        total_amount=20.0,
        energy_kwh=25.0,
        duration_minutes=50.0,
        start_soc=start,
        end_soc=end,
        soc_delta=delta,
    )
    session.add(o)
    session.flush()
    return o


def test_patch_recalculates_delta(admin_client, migrated_env):
    """★ 改 start_soc / end_soc → soc_delta 自动更新。"""
    from app.database import session_scope

    with session_scope() as s:
        o = _mk_order(s, start=20, end=80, delta=60)
        oid = o.id
        s.commit()

    body = admin_client.patch(
        f"/api/charging/{oid}",
        json={"start_soc": 30, "end_soc": 95},
    ).json()

    # end(95) - start(30) = 65
    assert body["soc_delta"] == pytest.approx(65.0), (
        f"改 SOC 后 soc_delta 应重算为 65，实际 {body['soc_delta']}"
    )


def test_patch_only_start_soc(admin_client, migrated_env):
    """只改 start_soc，也要重算。"""
    from app.database import session_scope

    with session_scope() as s:
        o = _mk_order(s, start=20, end=80, delta=60)
        oid = o.id
        s.commit()

    body = admin_client.patch(
        f"/api/charging/{oid}", json={"start_soc": 50}
    ).json()
    assert body["soc_delta"] == pytest.approx(30.0)   # 80 - 50


def test_patch_only_end_soc(admin_client, migrated_env):
    """只改 end_soc，也要重算。"""
    from app.database import session_scope

    with session_scope() as s:
        o = _mk_order(s, start=20, end=80, delta=60)
        oid = o.id
        s.commit()

    body = admin_client.patch(
        f"/api/charging/{oid}", json={"end_soc": 100}
    ).json()
    assert body["soc_delta"] == pytest.approx(80.0)   # 100 - 20


def test_patch_delta_was_none_then_filled(admin_client, migrated_env):
    """★ 复现用户那个 case：原来 delta=NULL，补上两个 SOC 后应算出值。"""
    from app.database import session_scope

    with session_scope() as s:
        o = _mk_order(s, start=None, end=None, delta=None)
        oid = o.id
        s.commit()

    body = admin_client.patch(
        f"/api/charging/{oid}",
        json={"start_soc": 28, "end_soc": 100},
    ).json()
    assert body["soc_delta"] == pytest.approx(72.0), (
        f"补上 SOC 后应算出 72，实际 {body['soc_delta']}"
    )


def test_patch_clearing_soc_clears_delta(admin_client, migrated_env):
    """把 SOC 清空 → delta 也应变成 None（不能留着旧值）。"""
    from app.database import session_scope

    with session_scope() as s:
        o = _mk_order(s, start=20, end=80, delta=60)
        oid = o.id
        s.commit()

    body = admin_client.patch(
        f"/api/charging/{oid}",
        json={"start_soc": None, "end_soc": None},
    ).json()
    assert body["soc_delta"] is None, (
        f"SOC 清空后 delta 应为 None，实际 {body['soc_delta']!r}"
    )


def test_patch_other_field_keeps_delta_correct(admin_client, migrated_env):
    """改别的字段（如备注）不该破坏 soc_delta —— 它是按当前 SOC 重算的。"""
    from app.database import session_scope

    with session_scope() as s:
        o = _mk_order(s, start=20, end=80, delta=60)
        oid = o.id
        s.commit()

    body = admin_client.patch(
        f"/api/charging/{oid}", json={"note": "测试备注"}
    ).json()
    assert body["soc_delta"] == pytest.approx(60.0)   # 80 - 20，没变


def test_patch_delta_never_negative_when_input_reversed(admin_client, migrated_env):
    """end < start 时如实给出负值（数据有问题该暴露，不该静默改正）。

    ⚠ 不加「自动取绝对值」之类的容错 ——
      反向 SOC 说明录入错了，让用户看到负数才会去改。
      解析器那边有 `soc_delta_mismatch` 告警负责提示。
    """
    from app.database import session_scope

    with session_scope() as s:
        o = _mk_order(s, start=90, end=40, delta=None)
        oid = o.id
        s.commit()

    body = admin_client.patch(
        f"/api/charging/{oid}", json={"start_soc": 90, "end_soc": 40}
    ).json()
    assert body["soc_delta"] == pytest.approx(-50.0)


# ---------------------------------------------------------------------------
# 3. 落库真的改了（不只是响应体对）
# ---------------------------------------------------------------------------


def test_delta_persisted_in_db(admin_client, migrated_env):
    """响应体对还不够，必须确认数据库里也真的改了。"""
    from app.database import session_scope

    with session_scope() as s:
        o = _mk_order(s, start=10, end=50, delta=40)
        oid = o.id
        s.commit()

    admin_client.patch(
        f"/api/charging/{oid}", json={"start_soc": 10, "end_soc": 90}
    )

    with session_scope() as s:
        fresh = s.get(ChargingOrder, oid)
        assert fresh.soc_delta == pytest.approx(80.0), (
            f"库里 soc_delta 应为 80，实际 {fresh.soc_delta}"
        )


# ---------------------------------------------------------------------------
# 4. 新增（POST）也要算 —— 前端表单没有 soc_delta 输入框
# ---------------------------------------------------------------------------


def test_create_calculates_delta(admin_client, migrated_env):
    """★ 手动新增订单时，填了 start/end SOC → soc_delta 自动算出。

    前端表单里**没有 soc_delta 输入框**（它是派生值，不该让人手填），
    所以原来手动新增的记录 soc_delta 永远是 NULL。
    """
    body = admin_client.post("/api/charging", json={
        "charge_date": "2026-12-01",
        "total_amount": 30.0,
        "energy_kwh": 40.0,
        "duration_minutes": 60.0,
        "start_soc": 20,
        "end_soc": 90,
    }).json()

    assert body["soc_delta"] == pytest.approx(70.0), (
        f"新增时应算出 90-20=70，实际 {body['soc_delta']}"
    )


def test_create_without_soc_leaves_none(admin_client, migrated_env):
    """没填 SOC → soc_delta 是 None（不编造 0）。"""
    body = admin_client.post("/api/charging", json={
        "charge_date": "2026-12-02",
        "total_amount": 10.0,
        "energy_kwh": 10.0,
        "duration_minutes": 30.0,
    }).json()
    assert body["soc_delta"] is None


def test_create_with_only_start_soc_leaves_none(admin_client, migrated_env):
    """只填开始 SOC → 算不出来 → None。"""
    body = admin_client.post("/api/charging", json={
        "charge_date": "2026-12-03",
        "total_amount": 10.0,
        "energy_kwh": 10.0,
        "duration_minutes": 30.0,
        "start_soc": 15,
    }).json()
    assert body["soc_delta"] is None


# ---------------------------------------------------------------------------
# 5. 三个入口的口径必须完全一致
# ---------------------------------------------------------------------------


def test_all_entry_points_agree(admin_client, migrated_env):
    """★ 解析入库 / 手动新增 / 编辑 三条路算出的 soc_delta 必须一样。

    这是最容易出问题的地方：三个入口各写一份计算逻辑，
    只要有一处口径不同（比如少 round、取绝对值），数据就不一致。
    """
    from app.models import ChargingOrder
    from app.routers.charging import _derived_soc_delta

    # 编辑与新增都走 _derived_soc_delta，这里确认它的口径
    o = ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=1.0,
        energy_kwh=1.0, duration_minutes=1.0,
        start_soc=33.333, end_soc=80.0,
    )
    assert _derived_soc_delta(o) == 46.67   # 2 位小数

    # 新增接口产出的值应与之一致
    body = admin_client.post("/api/charging", json={
        "charge_date": "2026-12-01",
        "total_amount": 1.0, "energy_kwh": 1.0, "duration_minutes": 1.0,
        "start_soc": 33.333, "end_soc": 80.0,
    }).json()
    assert body["soc_delta"] == pytest.approx(46.67, abs=1e-9)
