"""特来电的两个字段问题（2026-11-30 用户报）。

用户原话：
    「Screenshot_20260528_000000_com_eg_android_AlipayGphone_XRiverActivity$App03
      试跑没读到
      充电终端
      006号交流（4206890567206）」

原文相关行::

    订单编号
    202605256763212139口          ← 「口」是复制按钮后的 UI 噪声
    ...
    充电终端
    006号交流（4206890567206）》   ← 编号在括号里

两个问题
========
**① `充电终端` 不在别名表 → `charger_id` 恒为 None**

  原来的 `CHARGER_ALIASES` 只有「终端编号」「充电枪编号」等，
  没有特来电用的「充电终端」。

**② `order_no_strip_tail` 误伤真实号码 → 18 位砍成 16 位**

  特来电这条 tweak 的假设是「订单号末尾粘了 OCR 噪声」，
  实现是「len>16 且为偶数 → 取前 16 位」。

  实测语料里特来电订单号**全部是 18 位**（4/4，一条不差），
  `口` 是 UI 字符不是数字，本来就不会被 `\\d{10,}` 吃进去。
  所以这条规则纯粹是在砍真实数字。
"""

from __future__ import annotations

from datetime import date

import pytest

from app.services import generic_charging_parser as gcp

#: 用户报的那张图的原文
TELADIAN = """充电订单
已支付
充电信息
查看充电曲线>
开始
用户主动终止
结束
05月25日
05月25日
11:03:29
01时41分
12:44:40
充电度数
11.519度
费用信息
预付费
充电费用
¥12.30^
00:00-24:00充电11.519度
电费0.6782元/度
￥7.81
服务费0.3900元/度
￥4.49
实付：
￥12.30
预付费50.00元，剩余37.70元已退款>
订单信息
订单编号
202605256763212139口
订单来源
小程序-支付宝小程序-扫码
支付时间
2026-05-25 12:44:41
充电站
丁庚丑午癸园己充电站>
充电终端
006号交流（4206890567206）》
充电车辆
无>
开票单位
特来电新能源股份有限公司
开票电话
4001-300-001
"""


# ---------------------------------------------------------------------------
# ① charger_id 能取到
# ---------------------------------------------------------------------------


def test_charger_id_from_charging_terminal():
    """★ 「充电终端」标签要能提取出括号里的编号。"""
    out = gcp.parse_generic_order(
        TELADIAN, reference_date=date(2026, 5, 25), platform="特来电"
    )
    assert out.charger_id == "4206890567206", (
        f"应从「006号交流（4206890567206）」提取编号，实际 {out.charger_id!r}"
    )


def test_charging_terminal_in_aliases():
    """「充电终端」必须在别名表里。"""
    assert "充电终端" in gcp.CHARGER_ALIASES


def test_bare_terminal_not_in_aliases():
    """⚠ 不能加光秃秃的「终端」。

    它会把「终端信息」这个区块标题当成标签，匹配出「信息」这种垃圾值。
    实测：`_strip_label("终端信息", ("终端",))` → `("终端", "信息")`
    """
    assert "终端" not in gcp.CHARGER_ALIASES, (
        "「终端」太宽泛，会误匹配「终端信息」等区块标题"
    )


def test_existing_aliases_still_work():
    """原有别名不能因为新增而失效。"""
    cases = [
        ("电桩编号\n4601343478587178", "4601343478587178"),
        ("桩编号\n4601343478587178", "4601343478587178"),
        ("终端编号\n3201703292729001", "3201703292729001"),
        ("设备编码\n4601343478587178", "4601343478587178"),
    ]
    for text, want in cases:
        out = gcp.parse_generic_order(text, reference_date=None)
        assert out.charger_id == want, f"{text!r} → {out.charger_id!r}"


def test_charger_id_priority_order():
    """同时存在多个标签时，「电桩编号」优先于「终端名称」。"""
    text = """终端名称
庚酉子亥1号停车场充电站01-A
电桩编号
3201703292729001
"""
    out = gcp.parse_generic_order(text, reference_date=None)
    assert out.charger_id == "3201703292729001", (
        "「电桩编号」是更明确的标签，应优先"
    )


# ---------------------------------------------------------------------------
# ② order_no 不能被截断
# ---------------------------------------------------------------------------


def test_order_no_full_18_digits():
    """★ 特来电订单号是 18 位，不能被截成 16 位。"""
    out = gcp.parse_generic_order(
        TELADIAN, reference_date=date(2026, 5, 25), platform="特来电"
    )
    assert out.order_no == "202605256763212139"
    assert len(out.order_no) == 18


def test_teladian_has_no_strip_tail():
    """特来电不该登记 `order_no_strip_tail`。"""
    tweak = gcp.PLATFORM_TWEAKS.get("特来电") or {}
    assert not tweak.get("order_no_strip_tail"), (
        "这条规则会把 18 位真实号码砍成 16 位"
    )


@pytest.mark.parametrize("raw,want", [
    ("202605059254307650口", "202605059254307650"),
    ("202605113070981489", "202605113070981489"),
    ("202605256763212139口", "202605256763212139"),
    ("202605257074503027", "202605257074503027"),
])
def test_all_teladian_order_numbers(raw, want):
    """语料里的 4 个特来电订单号全部 18 位、完整提取。"""
    text = f"订单编号\n{raw}\n充电站\n某充电站\n"
    out = gcp.parse_generic_order(
        text, reference_date=date(2026, 5, 25), platform="特来电"
    )
    assert out.order_no == want
    assert len(out.order_no) == 18


def test_ui_noise_not_included():
    """UI 噪声字符（口/》等）不能被算进订单号。"""
    out = gcp.parse_generic_order(
        TELADIAN, reference_date=date(2026, 5, 25), platform="特来电"
    )
    for noise in ("口", "》", ">"):
        assert noise not in out.order_no


def test_other_platforms_unaffected():
    """别的平台订单号长度不能被这次改动影响。"""
    text = """订单编号
2601011432581245
充电开始SOC
20%
充电结束SOC
95%
"""
    out = gcp.parse_generic_order(text, reference_date=date(2026, 1, 1))
    assert out.order_no == "2601011432581245"


# ---------------------------------------------------------------------------
# 完整字段核对
# ---------------------------------------------------------------------------


def test_all_fields_for_reported_image():
    """用户报的那张图：所有字段都要正确。"""
    out = gcp.parse_generic_order(
        TELADIAN, reference_date=date(2026, 5, 25), platform="特来电"
    )
    assert out.order_no == "202605256763212139"
    assert out.charger_id == "4206890567206"
    assert out.station_name == "丁庚丑午癸园己充电站"
    assert out.total_amount == pytest.approx(12.30)
    assert out.energy_kwh == pytest.approx(11.519)
    # ⚠ 2026-12-10 口径变更：时长改为「起止时间优先」（用户要求 2 位小数）。
    #   标签写的 `01时41分` = 101 整分；起止时间相减 = 101.18 分（含秒）。
    assert out.duration_minutes == pytest.approx(101.18, abs=0.01)
