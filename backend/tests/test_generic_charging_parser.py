"""通用充电订单解析器 + 「规则 → 解析器」映射的回归测试。

覆盖三类约束：
1. **取值正确性**：各平台真实 OCR 片段能抽出核心三字段（日期/总额/电量）。
2. **红线不破**：`paid_amount` 恒为 None（M-29）；缺数据一律 None 不猜（任务书 8.1）；
   年份只来自 reference_date，绝不用当前年份（M-28）。
3. **解析器选择**：规则能判出平台 → 对应解析器；规则未命中 → 通用兜底仍能取值。

所有断言基于 `数据源/充电订单` 的真实 OCR 文本（内联在用例里，
避免测试依赖 NAS / 本地缓存目录是否存在）。
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from app.services import charging_ingest
from app.services.generic_charging_parser import (
    PLATFORM_TWEAKS,
    parse_generic_order,
)

REF = date(2026, 5, 1)


# ---------------------------------------------------------------------------
# 各平台真实 OCR 片段（来自 .m2a/ocr_dump，只保留判断所需的行）
# ---------------------------------------------------------------------------

YUNKUAI_2026 = """已完成
庚酉子亥1号停车场充电站>
实付金额
￥12.73
已支付金额
¥ 12.73
2026-01-0101:29:10
订单明细
订单编号
2601019650541471
充电度数
17.2900kW·h(度)
充电时长
35分钟
充电开始时间
2026-01-0100:54:52
充电结束时间
2026-01-01 01:29:10
充电开始SOC
40%
充电结束SOC
86%
充电金额
￥12.73
电站名称
庚酉子亥1号停车场充电站
终端编号
 3201703292729001
"""

GAODE = """已完成
费用信息
应付金额
￥23.57
电费
￥14.14
服务费
￥9.43
高德红包
-￥3.00
实付金额
￥20.57
电站信息
电站名称
新电途汽车充电站（【子卯】甲丁寅卯
超充站）
运营商
新电途
订单信息
高德订单
163009610383812145634767复制
充电开始
2026/01/2712:00:54
时间
充电结束
时间
2026/01/2712:57:26
13到100，31.422度，58
"""

XINDIANTU = """新电途-订单详情
订单总额
￥14.10
电费
￥8.46
服务费
￥5.64
订单编号
20260121436949892108复制
充电量
18.806度
充电百分比 (SOC)
49%->100%
充电开始时间
2026-01-2113:02:34
充电结束时间
2026-01-2113:58:46
充电桩名称
【子卯】甲丁寅卯超充站2号
"""

XINDIANTU_X = """新电途汽车充电站(【丑甲】未寅己壬丑甲癸.．已完成
[4]
下单日期：2026-02-11
¥17.08
充电时间：18:18:43～18:39:27
充电总度数：14.66度
充电运营商：新电途
开具发票
"""

TELAIDIAN = """充电订单
已支付
充电信息
查看充电曲线>
开始
结束
05月05日
05月05日
01:11:07
00时43分
01:54:51
SOC 15%
SOC 98%
充电度数
32.697 度
费用信息
充电费用
￥20.93
实付：
￥ 20.93
订单信息
订单编号
202605059254307650口
支付时间
2026-05-05 01:54:52
充电站
己子巳丙乙戊未午225己午充电站>
充电终端
003B号直流（4101705030303B）>
"""

XINGXING = """订单详情
实付总费用
28.63元
电费
24.02元
服务费
4.61元
充电信息
起
26.03.07 19:10:17
26.03.07 20:00:36
充电度数
32.839kWh（度）
充电时长
50分钟
SOC
7% →95%
订单编号
复制：B20260307078561836727
充电场站
星星充电-合成示例加油站>
枪编号
复制：1233478602
"""

WEILAIDIAN = """订单详情
订单已经完成
霞光充电3站
总金额：￥13.44
2026年07月30日
2026年07月30日
34分钟
17:04:36
17:39:28
SOC 14%
SOC 66%
总优惠：￥0实付：￥13.44
充电度数：
20.6800度
充电设备编号：
9920523632503002
订单编号：
99205236325030022026...复制
"""

LVCHONGCHONG = """订单详情
已结束
订单编号：20260406765654305001
复制
充电信息
04月06日
04月06日
充满结束
18:41:53
18:46:58
5分5秒
SOC 14%
SOC 21%
充电电量?
2.730度
消费信息
消费金额
2.7元
支付方式
支付宝支付
实付
2.7元
站点信息
充电站
文渠镇五里铺渠首大道路南>
"""

BYD_APP = """订单详情
充电信息
2026-10-28
起
2026-10-28
22:37:37
23:14:59
充电时长
37分钟22秒
充电度数
18.68度
订单信息
订单单号
7917769432911b33e814a9670..复制
设备编码
715314318
充电站名称
闪充(合成高速示例服务..比亚迪闪充
费用信息
订单总金额
￥33.06
电费
￥20.92
服务费
￥12.14
自动扣款
￥33.06
"""


# ---------------------------------------------------------------------------
# 一、各平台能抽出核心三字段
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name,text,platform,expect_kwh",
    [
        ("云快充2026", YUNKUAI_2026, "云快充2026", 17.29),
        ("高德车服", GAODE, "高德车服", 31.422),
        ("新电途", XINDIANTU, "新电途", 18.806),
        ("新电途X", XINDIANTU_X, "新电途", 14.66),
        ("特来电", TELAIDIAN, "特来电", 32.697),
        ("星星充电", XINGXING, "星星充电", 32.839),
        ("卫莱电+", WEILAIDIAN, "卫莱电+", 20.68),
        ("驴充充", LVCHONGCHONG, "驴充充", 2.73),
        ("比亚迪APP", BYD_APP, "比亚迪APP", 18.68),
    ],
)
def test_platform_extracts_core_fields(name, text, platform, expect_kwh):
    """九个平台都能抽出「日期 / 订单总额 / 充电电量」。"""
    r = parse_generic_order(text, reference_date=REF, platform=platform)
    assert r.charge_date is not None, f"{name} 没抽到日期"
    assert r.total_amount is not None, f"{name} 没抽到订单总额"
    assert r.energy_kwh == pytest.approx(expect_kwh), f"{name} 电量不对"


def test_yunkuai_exact_values():
    """云快充2026 全字段精确值。"""
    r = parse_generic_order(YUNKUAI_2026, reference_date=REF, platform="云快充2026")
    assert r.total_amount == pytest.approx(12.73)
    assert r.energy_kwh == pytest.approx(17.29)
    assert r.charge_date == date(2026, 1, 1)
    assert r.start_time == datetime(2026, 1, 1, 0, 54, 52)
    assert r.end_time == datetime(2026, 1, 1, 1, 29, 10)
    # ⚠ 2026-12-10 口径变更：时长改为「起止时间优先」（用户要求 2 位小数）。
    #   这条的标签写的是整分 35，而起止时间 00:54:52 → 01:29:10 相减 = 34.3 分。
    #   标签里的数字是页面四舍五入后的展示值，丢了秒；起止时间才是真实时长。
    assert r.duration_minutes == pytest.approx(34.3, abs=0.01)
    assert r.start_soc == pytest.approx(40)
    assert r.end_soc == pytest.approx(86)
    assert r.soc_delta == pytest.approx(46)
    assert r.order_no == "2601019650541471"
    assert r.station_name == "庚酉子亥1号停车场充电站"
    assert r.charger_id == "3201703292729001"
    assert r.unit_price == pytest.approx(round(12.73 / 17.29, 5))


def test_gaode_split_label_and_bare_soc():
    """高德「充电开始」+「时间」拆行、SOC 与电量挤一行（`13到100，31.422度，58`）。"""
    r = parse_generic_order(GAODE, reference_date=REF, platform="高德车服")
    assert r.total_amount == pytest.approx(23.57)   # 应付金额（抵扣前）
    assert r.energy_kwh == pytest.approx(31.422)
    assert r.start_time == datetime(2026, 1, 27, 12, 0, 54)
    assert r.end_time == datetime(2026, 1, 27, 12, 57, 26)
    assert r.start_soc == pytest.approx(13)
    assert r.end_soc == pytest.approx(100)


def test_xindiantu_x_one_line_layout_without_year():
    """新电途X 一行式版式：年份来自参考日期，绝不取当前年份。"""
    r = parse_generic_order(XINDIANTU_X, reference_date=REF, platform="新电途")
    assert r.total_amount == pytest.approx(17.08)
    assert r.energy_kwh == pytest.approx(14.66)
    assert r.charge_date == date(2026, 2, 11)
    assert r.start_time == datetime(2026, 2, 11, 18, 18, 43)


def test_xindiantu_x_one_line_layout_detected_without_rule():
    """规则判不出平台时，按内容（`下单日期` + `充电总度数`）仍能识别该版式。"""
    r = parse_generic_order(XINDIANTU_X, reference_date=REF, platform=None)
    assert r.total_amount == pytest.approx(17.08)
    assert r.energy_kwh == pytest.approx(14.66)


def test_telaidian_energy_with_space_before_unit():
    """特来电 `32.697 度`（数字与「度」之间有空格）。"""
    r = parse_generic_order(TELAIDIAN, reference_date=REF, platform="特来电")
    assert r.energy_kwh == pytest.approx(32.697)
    assert r.total_amount == pytest.approx(20.93)


def test_xingxing_two_digit_year_date():
    """星星充电 `26.03.07 19:10:17` 两位年份点分隔日期。"""
    r = parse_generic_order(XINGXING, reference_date=REF, platform="星星充电")
    assert r.charge_date == date(2026, 3, 7)
    assert r.start_time == datetime(2026, 3, 7, 19, 10, 17)
    assert r.end_time == datetime(2026, 3, 7, 20, 0, 36)
    assert r.start_soc == pytest.approx(7)
    assert r.end_soc == pytest.approx(95)
    assert r.station_name.startswith("星星充电-")


def test_weilaidian_station_without_label():
    """卫莱电+ 站名没有任何标签（`霞光充电3站`）。"""
    r = parse_generic_order(WEILAIDIAN, reference_date=REF, platform="卫莱电+")
    assert r.station_name == "霞光充电3站"
    assert r.total_amount == pytest.approx(13.44)
    assert r.energy_kwh == pytest.approx(20.68)


def test_label_and_value_on_same_line():
    """`订单编号：xxx` / `充电度数：xxx` 这类「标签:值」同行写法。"""
    r = parse_generic_order(LVCHONGCHONG, reference_date=REF, platform="驴充充")
    assert r.order_no == "20260406765654305001"
    assert r.energy_kwh == pytest.approx(2.73)
    assert r.total_amount == pytest.approx(2.7)


def test_station_split_across_lines():
    """站名被 OCR 拆成上下两行、标签夹在中间（石化易电 30/92 张的形态）。"""
    text = """历史订单详情
充电场站
甲辛子巳子巳丙丑申亥停车场充电
充电场站
站
"""
    r = parse_generic_order(text, reference_date=REF, platform="石化易电")
    assert r.station_name is not None
    assert r.station_name.endswith("站")


# ---------------------------------------------------------------------------
# 二、红线：不猜、不写 paid_amount、不用当前年份
# ---------------------------------------------------------------------------


def test_paid_amount_always_none():
    """M-29：paid_amount 是人工字段，程序绝不写入。"""
    for text, plat in (
        (YUNKUAI_2026, "云快充2026"),
        (GAODE, "高德车服"),
        (XINGXING, "星星充电"),
        (WEILAIDIAN, "卫莱电+"),
        (TELAIDIAN, "特来电"),
    ):
        r = parse_generic_order(text, reference_date=REF, platform=plat)
        assert r.paid_amount is None


def test_missing_data_stays_none_not_zero():
    """识别不到就是 None，绝不填 0（任务书 8.1）。"""
    r = parse_generic_order("这一行里没有任何字段\n乱七八糟的文字", reference_date=REF)
    assert r.total_amount is None
    assert r.energy_kwh is None
    assert r.charge_date is None
    assert r.duration_minutes is None
    assert r.start_soc is None


def test_no_current_year_fallback():
    """只有「X月Y日」且没给参考日期时，日期必须留空（M-28）。"""
    text = """订单总额
12.34元
合计充电电量
20.5度
11月21日
"""
    r = parse_generic_order(text, reference_date=None)
    assert r.total_amount == pytest.approx(12.34)
    assert r.energy_kwh == pytest.approx(20.5)
    assert r.charge_date is None
    assert any("没有年份" in w for w in r.warnings)


def test_no_year_dash_date_without_reference_is_none():
    """新电途 `05-17 10:10:33` 没有年份、又没参考日期 → 日期留空。"""
    text = """总计￥8.35
订单号：20260517587892309639复制
充电量
8.434度
46%
开始充电
69%
结束充电
05-17 10:10:33
05-1710:18:35
"""
    r = parse_generic_order(text, reference_date=None)
    assert r.charge_date is None
    assert r.energy_kwh == pytest.approx(8.434)


def test_energy_zero_kept_as_zero():
    """0 度原样返回 0（是否算缺失由 charging_ingest_rules 判定，解析器不擅自改）。"""
    r = parse_generic_order("合计充电电量\n0度\n订单总额\n1.00元", reference_date=REF)
    assert r.energy_kwh == pytest.approx(0.0)


def test_fee_mismatch_only_warns_and_keeps_value():
    """电费+服务费 ≠ 总额：只告警，绝不修改任何值（任务书 8.1）。"""
    text = """订单总额
26.91元
电费
18.04元
服务费
1.00元
合计充电电量
27.7477 度
11月21日
"""
    r = parse_generic_order(text, reference_date=REF)
    assert r.total_amount == pytest.approx(26.91)
    assert r.electricity_fee == pytest.approx(18.04)
    assert r.service_fee == pytest.approx(1.00)
    assert any("不一致" in w for w in r.warnings)


def test_unit_price_formula():
    """单价 = 订单总额 / 电量，保留 5 位（M-30 口径）。"""
    r = parse_generic_order(YUNKUAI_2026, reference_date=REF, platform="云快充2026")
    assert r.unit_price == pytest.approx(round(12.73 / 17.29, 5), abs=1e-9)


def test_duration_from_start_end_always():
    """时长用起止时间算（用户 2026-12-10 定口径）。

    ⚠ 口径变更：原来「没有时长标签时才按起止推算」，
      现在是「**始终优先用起止时间**」——
      因为标签里的时长是四舍五入后的展示值（丢秒），
      而起止时间相减才是真实时长。
      也因此不再产生「推算」告警（它不再是"推算"，而是主口径）。
    """
    text = """订单总额
20.00元
合计充电电量
30.0度
2026年07月30日
17:04:36
17:39:28
"""
    r = parse_generic_order(text, reference_date=REF)
    assert r.duration_minutes == pytest.approx(34.87, abs=0.2)
    # 来源应标注为起止时间
    assert r.sourced.get("duration") == "起止时间", (
        f"时长应来自起止时间，实际 {r.sourced.get('duration')!r}"
    )


# ---------------------------------------------------------------------------
# 三、通用解析器兜底（2026-11-30：规则→解析器映射已随 1.0 移除）
# ---------------------------------------------------------------------------
#
# 这里原来测四件事：
#   · `RULE_PARSERS["石化易电"]` 映射到专用解析器
#   · 内容签名优先于规则名
#   · 未知版式用通用解析器兜底
#   · 规则名作为 platform 传给通用解析器
#
# 前三件的机制（识别规则 + 专用解析器）已随 1.0 一起删除。
# 第四件的**能力**还在：platform 仍会传给通用解析器以启用平台微调 —— 保留测试。


def test_generic_parser_handles_unknown_layout():
    """未知版式时通用解析器照常工作（2.0 的唯一本地路径）。

    ⚠ 这条是 2.0 的**核心保障**：没有 AI 也必须能解析。
    原来靠 `parse_by_content` 的兜底逻辑，现在通用解析器就是唯一入口，
    更该有这个保障。
    """
    from app.services.generic_charging_parser import parse_generic_order

    text = """订单总额
12.34元
合计充电电量
20.5度
2026年01月01日
"""
    out = parse_generic_order(text, reference_date=REF)
    assert out is not None
    assert out.total_amount == pytest.approx(12.34)
    assert out.energy_kwh == pytest.approx(20.5)


def test_platform_tweak_is_applied():
    """platform 参数会启用对应的平台微调（高德的一行式版式）。"""
    from app.services.generic_charging_parser import parse_generic_order

    out = parse_generic_order(GAODE, reference_date=REF, platform="高德车服")
    assert out.platform == "高德车服"
    assert out.energy_kwh == pytest.approx(31.422)


def test_platform_tweaks_keys_are_known_platforms():
    """微调表里的键都是真实存在的平台名（防止写错名字导致微调静默失效）。"""
    known = {
        "比亚迪APP", "高德车服", "特来电", "驴充充", "云快充2025", "星星充电",
        "卫莱电+", "石化易电", "E充电", "云快充2026", "云快充", "新电途",
        "新电途X",
    }
    for name in PLATFORM_TWEAKS:
        assert name in known, f"微调表里有未知平台名：{name}"


def test_missing_fields_excludes_paid_amount():
    """missing_fields 不把 paid_amount 记为解析缺失（它是人工字段）。"""
    r = parse_generic_order(YUNKUAI_2026, reference_date=REF, platform="云快充2026")
    assert "paid_amount" not in r.missing_fields
