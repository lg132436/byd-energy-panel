"""充电订单入库规则测试。

规则来源（用户 2026-11-14 明确）
-------------------------------
「充电订单数据只要 日期（charge_date）、订单总额（total_amount）、
  充电电量(度)（energy_kwh）这 3 条核心数据有就可以入库，
  缺的字段在通知中心通知人工补全就可以了。
  在数据库和流程里修改一下规则，这 3 个数据必须要有。」
"""

from datetime import date, datetime

import pytest

from app.services.charging_ingest_rules import (
    CORE_FIELDS,
    MISSING_CORE,
    READY,
    backfill_notice_payload,
    check_ingestable,
    missing_core_notice_payload,
)


def mk(**kw):
    """构造一个最小订单对象。"""
    base = {
        "charge_date": date(2026, 8, 24),
        "total_amount": 18.85,
        "energy_kwh": 28.606,
        "order_no": "42407212167670349226082430387630",
        "start_time": datetime(2026, 8, 24, 0, 21, 11),
        "end_time": datetime(2026, 8, 24, 1, 6, 16),
        "electricity_fee": 11.98,
        "service_fee": 11.44,
        "paid_amount": 18.85,
        "unit_price": 0.65895,
        "duration_minutes": 45.08,
        "start_soc": None,
        "end_soc": None,
        "soc_delta": None,
        "station_name": "合成示例市测试区湿地公园停车",
        "charger_id": "4240721216767034",
    }
    base.update(kw)
    return type("Rec", (), base)()


# ---------------------------------------------------------------------------
# 核心三字段齐全 → 可入库
# ---------------------------------------------------------------------------

def test_core_fields_constant():
    """核心字段定义必须正好是这四项（用户 2026-11-17 由三项扩为四项）。"""
    names = [k for k, _ in CORE_FIELDS]
    assert names == ["charge_date", "total_amount", "energy_kwh", "duration_minutes"]


def test_all_fields_present_ready():
    """全字段齐全 → ready，且无需补全提醒。"""
    check = check_ingestable(mk(start_soc=30, end_soc=98, soc_delta=68))
    assert check.ready is True
    assert check.status == READY
    assert check.missing_core == []
    assert check.missing_optional == []
    assert check.needs_backfill_notice is False


def test_only_core_present_still_ready():
    """**只有核心四字段**，其它全缺 → 仍可入库（本次规则的核心）。"""
    check = check_ingestable(mk(
        order_no=None, start_time=None, end_time=None,
        electricity_fee=None, service_fee=None, paid_amount=None,
        unit_price=None,
        station_name=None, charger_id=None,
    ))
    assert check.ready is True
    assert check.status == READY
    # 缺失字段仍被列出（供返回值参考），但**不再发通知**
    assert "订单编号" in check.missing_optional
    assert "充电站" in check.missing_optional


def test_echarge_without_soc_still_ready():
    """E充电APP 没有 SOC 字段（实测 3/3）→ 不影响入库。"""
    check = check_ingestable(mk(start_soc=None, end_soc=None, soc_delta=None))
    assert check.ready is True
    assert "起始SOC" in check.missing_optional


# ---------------------------------------------------------------------------
# 用户 2026-11-14 补充：total_amount / energy_kwh 为 0 算缺失
# ---------------------------------------------------------------------------

def test_zero_total_amount_counts_as_missing():
    """订单总额为 0 → 算缺失，不可入库。"""
    check = check_ingestable(mk(total_amount=0))
    assert check.ready is False
    assert check.status == MISSING_CORE
    assert "total_amount" in check.missing_core_keys
    assert "订单总额" in check.missing_core


def test_zero_energy_kwh_counts_as_missing():
    """充电电量为 0 → 算缺失，不可入库。"""
    check = check_ingestable(mk(energy_kwh=0))
    assert check.ready is False
    assert "energy_kwh" in check.missing_core_keys
    assert "充电电量(度)" in check.missing_core


def test_zero_float_counts_as_missing():
    """0.0 也算缺失（浮点 0 不能绕过规则）。"""
    check = check_ingestable(mk(total_amount=0.0, energy_kwh=0.0))
    assert check.ready is False
    assert len(check.missing_core_keys) == 2


def test_other_zero_fields_not_missing():
    """电费/服务费为 0 仍算有值（活动抵扣后可能为 0）。"""
    check = check_ingestable(mk(electricity_fee=0, service_fee=0, paid_amount=0))
    assert check.ready is True
    assert "电费" not in check.missing_optional
    assert "服务费" not in check.missing_optional


# ---------------------------------------------------------------------------
# 用户 2026-11-14：取消「入库成功但缺可选字段」的通知
# ---------------------------------------------------------------------------

def test_no_backfill_notice_anymore():
    """即使可选字段全缺，也不再需要补全通知。"""
    order = mk(
        order_no=None, start_time=None, end_time=None,
        electricity_fee=None, service_fee=None, paid_amount=None,
        unit_price=None,
        station_name=None, charger_id=None,
        start_soc=None, end_soc=None, soc_delta=None,
    )
    check = check_ingestable(order)
    assert check.ready is True
    assert len(check.missing_optional) > 5      # 确实缺很多
    assert check.needs_backfill_notice is False  # 但不再发通知


def test_backfill_payload_returns_none():
    """backfill_notice_payload 已停用，必须返回 None。"""
    order = mk(start_soc=None)
    check = check_ingestable(order)
    assert backfill_notice_payload(order, check, record_id=247) is None


# ---------------------------------------------------------------------------
# 缺任一核心字段 → 拒绝入库
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("field,label", [
    ("charge_date", "日期"),
    ("total_amount", "订单总额"),
    ("energy_kwh", "充电电量(度)"),
])
def test_missing_each_core_field_blocks_ingest(field, label):
    """缺任一核心字段都必须拒绝入库。"""
    check = check_ingestable(mk(**{field: None}))
    assert check.ready is False
    assert check.status == MISSING_CORE
    assert label in check.missing_core
    assert field in check.missing_core_keys
    assert any("不可入库" in r for r in check.reasons)


def test_missing_all_core_fields():
    """三个核心字段全缺 → 明确列出三项。"""
    check = check_ingestable(mk(
        charge_date=None, total_amount=None, energy_kwh=None
    ))
    assert check.ready is False
    assert len(check.missing_core) == 3
    assert set(check.missing_core) == {"日期", "订单总额", "充电电量(度)"}


def test_empty_string_counts_as_missing():
    """空字符串也算缺失（OCR 常产出空串）。"""
    check = check_ingestable(mk(station_name="", order_no="   "))
    assert "充电站" in check.missing_optional
    assert "订单编号" in check.missing_optional


def test_zero_value_is_not_missing():
    """数字 0 是合法值，不算缺失（不把真实 0 误判成没有）。"""
    check = check_ingestable(mk(electricity_fee=0, service_fee=0))
    assert "电费" not in check.missing_optional
    assert "服务费" not in check.missing_optional


def test_dict_input_supported():
    """支持 dict 输入（便于 API 层直接传解析结果）。"""
    check = check_ingestable({
        "charge_date": date(2026, 9, 7),
        "total_amount": 19.6,
        "energy_kwh": 22.62,
        "duration_minutes": 45.0,
    })
    assert check.ready is True
    # 已取消补全通知（用户 2026-11-14）
    assert check.needs_backfill_notice is False


# ---------------------------------------------------------------------------
# 通知内容
# ---------------------------------------------------------------------------

def test_backfill_notice_disabled():
    """用户 2026-11-14 取消「入库成功但缺可选字段」通知 → 返回 None。"""
    order = mk(start_soc=None, end_soc=None, soc_delta=None)
    check = check_ingestable(order)
    assert backfill_notice_payload(order, check, record_id=247) is None


def test_ingest_failed_notice_format():
    """入库失败通知的格式（用户 2026-11-14 指定的文案）。

    类别：入库失败
    标题：充电订单入库失败
    异常原因：发现新充电订单图片，因缺少 xxx 字段入库失败。
    """
    order = mk(total_amount=None)
    check = check_ingestable(order)
    payload = missing_core_notice_payload(order, check, image_id=15)

    assert payload["category"] == "charge_ingest_failed"
    assert payload["severity"] == "error"
    assert payload["title"] == "充电订单入库失败"
    # 异常原因里要有「英文字段名（中文名）」
    assert "发现新充电订单图片" in payload["message"]
    assert "total_amount（订单总额）" in payload["message"]
    assert "入库失败" in payload["message"]
    # 只列缺失的那个，不列没缺的
    assert "charge_date" not in payload["message"]
    assert "energy_kwh" not in payload["message"]


def test_ingest_failed_notice_lists_all_missing():
    """三个核心字段全缺时，三项都要列出来，用 / 连接。"""
    order = mk(charge_date=None, total_amount=None, energy_kwh=None)
    check = check_ingestable(order)
    payload = missing_core_notice_payload(order, check, image_id=15)

    msg = payload["message"]
    assert "charge_date（日期）" in msg
    assert "total_amount（订单总额）" in msg
    assert "energy_kwh（充电电量）" in msg
    assert " / " in msg


def test_ingest_failed_notice_two_missing():
    """缺两项时只列两项。"""
    order = mk(total_amount=0, energy_kwh=None)
    check = check_ingestable(order)
    payload = missing_core_notice_payload(order, check, image_id=16)

    msg = payload["message"]
    assert "total_amount（订单总额）" in msg
    assert "energy_kwh（充电电量）" in msg
    assert "charge_date" not in msg


def test_as_dict_serializable():
    """检查结果可序列化（供 API 返回）。"""
    import json

    check = check_ingestable(mk(order_no=None))
    d = check.as_dict()
    json.dumps(d, ensure_ascii=False)  # 不抛异常即可
    assert d["ready"] is True
    # 已取消补全通知
    assert d["needs_backfill_notice"] is False


# ---------------------------------------------------------------------------
# 真实解析器集成
# ---------------------------------------------------------------------------

def test_real_echarge_parse_then_check():
    """真实 E充电APP 文本：解析 → 检查 → 应可入库。"""
    # ⚠ 2026-12-02：专用解析器 `echarge_parser` 已删除（1.0 遗留）。
    #   通用解析器能覆盖同一批真实样本（见 通用充电解析器测试），
    #   本测试的目的是「解析结果能通过入库检查」，与用哪个解析器无关。
    from app.services.generic_charging_parser import (
        parse_generic_order as parse_e_charge_order,
    )

    text = """11:14
订单已完成
充电信息
合成示例市测试区湿地公园停车..>
国网桩|扫码充电|直流桩
2026年08月24日
·45分钟5秒··
2026年08月24日
起
00:21:11
用时
01:06:16
充电电量
28.606度
订单编号
42407212167670349226
D
082430387630
桩编号
4240721216767034
费用信息
电费
￥11.98
服务费
￥11.44
活动抵扣
￥-4.57
实际支付￥18.85"""
    parsed = parse_e_charge_order(text)
    check = check_ingestable(parsed)
    assert check.ready is True
    assert parsed.charge_date is not None
    assert parsed.total_amount == 18.85
    assert parsed.energy_kwh == 28.606
    # E充电无 SOC，但不再发补全通知（用户 2026-11-14）
    assert check.needs_backfill_notice is False


def test_real_shihua_parse_then_check():
    """真实石化易电文本：解析 → 检查 → 应可入库。"""
    # ⚠ 2026-12-02：专用解析器 `charging_parser` 已删除（1.0 遗留）
    from app.services.generic_charging_parser import (
        parse_generic_order as parse_charging_order,
    )

    text = """订单编号
2511213634903818丨复制
26.91元
已支付
正常结算
费用信息
个人账户
订单总额
26.91元
电费
18.04元
服务费
8.87元
26.91元
实付金额
支付方式
微信小程序
充电信息
11月21日
10:50起
54分钟
11:44止
SOC 27%
SOC 100%
合计充电电量
27.7477度kWh"""
    parsed = parse_charging_order(text, reference_date=date(2025, 11, 21))
    check = check_ingestable(parsed)
    assert check.ready is True
