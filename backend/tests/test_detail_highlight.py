"""详情弹窗的「悬停字段行 → 高亮 OCR 行」（用户 2026-12-01）。

用户原话：
    「不要 依据行号/置信度 ，只做悬停/点击行 → 高亮 OCR 行」

实现：后端 `services/ocr_text.evidence_lines()` 反查「字段 → 原文行号」，
前端 `RecordDetailDialog` 悬停/点击字段行时高亮那几行。

为什么需要「整词匹配」这一层
============================
字段值来自**业务表**（已解析的规整值），原文是 OCR 快照，
两者写法不同，只能靠「候选写法 + 在原文里找」。

但**子串匹配会张冠李戴**，实测两例：

    start_soc = 14.0   子串命中订单号 `2611293456169600` 里的 `14`
    soc_delta = 86.0   子串命中电费 `15.86元` 里的 `86`

界面上表现为「悬停 SOC 行，左侧高亮到订单号」——完全无关的行，
比「不高亮」更误导。所以数值字段必须整词匹配，找不到就不给行号。
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from app.models import ChargingOrder, FuelOrder

#: 一份贴近真实的充电截图原文
CHARGE_TEXT = """历史订单详情
充电单号
2611293456169600丨复制
21.80
元
已支付
订单总额
21.80元
电费
15.86元
服务费
5.94元
充电站
巳子未庚卯戌充电站
合计充电电量
27.048度
充电时长
50分钟
2026年11月29日
开始 SOC
14%
结束 SOC
100%
电桩编号
4601763270907401丨复制
"""


def _make_charge(session):
    o = ChargingOrder(
        order_no="2611293456169600",
        charge_date=date(2026, 11, 29),
        start_time=datetime(2026, 11, 29, 11, 32),
        end_time=datetime(2026, 11, 29, 12, 22),
        total_amount=21.80,
        electricity_fee=15.86,
        service_fee=5.94,
        energy_kwh=27.048,
        duration_minutes=50.0,
        start_soc=14.0,
        end_soc=100.0,
        soc_delta=86.0,
        station_name="巳子未庚卯戌充电站",
        charger_id="4601763270907401",
        ocr_data=CHARGE_TEXT,
    )
    session.add(o)
    session.flush()
    return o


# ---------------------------------------------------------------------------
# 1. 定位正确性
# ---------------------------------------------------------------------------


def test_evidence_locate_basic_fields(session):
    """常见字段都能定位到正确行（0-based，与前端 `split("\\n")` 严格对齐）。"""
    from app.services.ocr_text import evidence_lines

    o = _make_charge(session)
    ev = evidence_lines(session, "charge_order", o.id)
    lines = CHARGE_TEXT.split("\n")

    # idx 2 = 第 3 行「2611293456169600丨复制」
    assert ev["order_no"] == [2]
    assert "2611293456169600" in lines[2]

    # idx 3 = 第 4 行「21.80」
    assert ev["total_amount"] == [3]
    assert lines[3] == "21.80"

    # idx 15 = 第 16 行「27.048度」
    assert ev["energy_kwh"] == [15]
    assert "27.048" in lines[15]

    # idx 13 = 第 14 行站名
    assert ev["station_name"] == [13]
    assert "巳子未庚卯戌充电站" in lines[13]

    # idx 24 = 第 25 行桩号
    assert ev["charger_id"] == [24]
    assert "4601763270907401" in lines[24]


def test_evidence_start_soc_not_in_order_no(session):
    """★ `start_soc = 14` 不能命中订单号里的 `14`。

    踩过：子串匹配让 `2611293456169600` 里的 `14` 被当成 SOC，
    悬停 SOC 行时高亮到订单号 —— 张冠李戴。
    """
    from app.services.ocr_text import evidence_lines

    o = _make_charge(session)
    ev = evidence_lines(session, "charge_order", o.id)
    lines = CHARGE_TEXT.split("\n")

    assert "start_soc" in ev
    idx = ev["start_soc"][0]
    assert lines[idx] == "14%", (
        f"start_soc 定位到 {lines[idx]!r}，应为 '14%' "
        f"（不能是订单号里的 14）"
    )

def test_evidence_soc_delta_absent_returns_no_line(session):
    """★ `soc_delta = 86` 原文里没有 → 不给行号。

    踩过：子串匹配命中电费 `15.86元` 里的 `86`，
    悬停 SOC 增量时高亮到电费行 —— 张冠李戴。
    """
    from app.services.ocr_text import evidence_lines

    o = _make_charge(session)
    ev = evidence_lines(session, "charge_order", o.id)

    assert "soc_delta" not in ev, (
        f"soc_delta 在原文里不存在，不该给行号；"
        f"实际给了 {[n + 1 for n in ev.get('soc_delta', [])]}"
    )


@pytest.mark.parametrize("text,want_header", [
    ("15.86元", False),   # 86 是小数的一部分
    ("86%", True),        # 整词
    ("8.86", False),      # 小数一部分
    ("1086", False),      # 更长数字的一部分
    ("合计86度", True),    # 整词
])
def test_numeric_whole_word(text, want_header):
    """数值整词匹配的边界：`86` 只该在独立出现时命中。"""
    import re

    from app.services.ocr_text import _NUM_LEFT_GUARD, _NUM_RIGHT_GUARD

    pat = re.compile(_NUM_LEFT_GUARD + re.escape("86") + _NUM_RIGHT_GUARD)
    assert bool(pat.search(text)) is want_header


# ---------------------------------------------------------------------------
# 2. 没有原文时返回空（不是报错）
# ---------------------------------------------------------------------------


def test_evidence_empty_without_ocr_data(session):
    """没有 `ocr_data` 时返回 `{}`，前端表现为「所有字段不可悬停」。"""
    from app.services.ocr_text import evidence_lines

    o = ChargingOrder(
        charge_date=date(2026, 3, 3), total_amount=1.0,
        energy_kwh=1.0, duration_minutes=1.0, ocr_data=None,
    )
    session.add(o)
    session.flush()

    assert evidence_lines(session, "charge_order", o.id) == {}


def test_evidence_missing_record_returns_empty(session):
    """记录不存在 → 空 dict（接口层负责 404）。"""
    from app.services.ocr_text import evidence_lines

    assert evidence_lines(session, "charge_order", 999999) == {}


# ---------------------------------------------------------------------------
# 3. 加油 / 月报也能反查
# ---------------------------------------------------------------------------


def test_evidence_for_fuel(session):
    """加油记录：金额、油量、单价能定位。"""
    from app.services.ocr_text import evidence_lines

    raw = """95号汽油
金额
200.00
油量
21.6684
单价
9.23003
元／升
"""
    o = FuelOrder(
        fuel_date=datetime(2026, 10, 25, 20, 4, 56),
        fuel_grade="95",
        amount=200.0,
        volume_liters=21.6684,
        unit_price=9.23003,
        ocr_data=raw,
    )
    session.add(o)
    session.flush()

    ev = evidence_lines(session, "fuel_order", o.id)
    lines = raw.split("\n")
    assert "amount" in ev
    assert lines[ev["amount"][0]] == "200.00"
    assert "volume_liters" in ev
    assert "21.6684" in lines[ev["volume_liters"][0]]


# ---------------------------------------------------------------------------
# 4. 接口返回 evidence_lines
# ---------------------------------------------------------------------------


def test_api_returns_evidence_lines(admin_client, migrated_env):
    """三条 ocr-text 接口都要带 `evidence_lines`（前端高亮靠它）。"""
    import json as _json

    from app.database import session_scope

    text = "充电单号\n2601011432581245\n订单总额\n12.34元"
    with session_scope() as s:
        o = ChargingOrder(
            charge_date=date(2026, 9, 9), total_amount=12.34,
            energy_kwh=1.0, duration_minutes=1.0,
            order_no="2601011432581245", ocr_data=text,
        )
        s.add(o)
        s.flush()
        oid = o.id
        s.commit()

    body = admin_client.get(f"/api/charging/{oid}/ocr-text").json()
    assert "evidence_lines" in body, "接口必须返回 evidence_lines"
    ev = body["evidence_lines"]
    assert isinstance(ev, dict)
    assert ev.get("order_no") == [1], f"订单号应在第 2 行（idx 1），实际 {ev}"


def test_api_evidence_empty_when_no_raw(admin_client, migrated_env):
    """没有原文时 `evidence_lines` 是空 dict，不是 null（前端要直接 .xxx）。"""
    from app.database import session_scope

    with session_scope() as s:
        o = ChargingOrder(
            charge_date=date(2026, 9, 10), total_amount=2.0,
            energy_kwh=1.0, duration_minutes=1.0, ocr_data=None,
        )
        s.add(o)
        s.flush()
        oid = o.id
        s.commit()

    body = admin_client.get(f"/api/charging/{oid}/ocr-text").json()
    assert body["evidence_lines"] == {}
