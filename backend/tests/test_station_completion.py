"""站名补全的两种真实版式（2026-11-27）。

背景
====
充电订单切到 2.0 流程后跑 220 张语料，发现 `station_truncated` 拦截 17 条。
逐条核对后分两类：

**A. 真截断（13 条），解析器该补全：**

    版式 1（高德车服，11 张）—— 站名带括号，被换行从括号中间切断：
        电站名称
        新电途汽车充电站（【子卯】甲丁寅卯     ← 上半段，括号未闭合
        超充站）                             ← 下半段，闭合括号
        电站类型                             ← 下一个字段

    版式 2（E充电/比亚迪，2 张）—— 站名末尾缺字：
        申未高速申癸服务区（申未方向）高速2号充   ← 缺「电站」
        电站                                  ← 这行被当成标签命中

    版式 3（石化易电，1 张）—— 缺的字在标签下一行：
        癸申卯寅巳午酉辰己子癸午充
        充电场站      ← 标签
        电站          ← 真正的尾字

**B. 误判（3 条），验证层规则该修：**

    站名 = 云快充汽车充电站(庚巳申巳充电站）   ← 括号已闭合，站名完整
    紧跟 = 电站类型充电站充电枪ID             ← 「电站类型」是标签
    `continuation` 因为 tail 里有「站」而成立 → 误判成截断
"""

from __future__ import annotations

from datetime import date

import pytest

from app.services import generic_charging_parser as gcp
from app.services import ocr_validation as v


# ---------------------------------------------------------------------------
# A1. 高德车服：括号被换行切断
# ---------------------------------------------------------------------------


GAODE_PAREN = """电站名称
新电途汽车充电站（【子卯】甲丁寅卯
超充站）
电站类型
充电站
电站地址
合成省示例市测试区
充电枪
1号
充电电量
25.1度
订单金额
23.45元
充电时间
2026年01月27日13:02:21
"""


def test_station_paren_split_across_lines():
    """括号未闭合时，要把下一行拼上来补齐。"""
    out = gcp.parse_generic_order(GAODE_PAREN, reference_date=date(2026, 1, 27))
    assert out.station_name == "新电途汽车充电站（【子卯】甲丁寅卯超充站）"


def test_station_paren_half_width():
    """半角括号同样要能补齐。"""
    text = GAODE_PAREN.replace("（【子卯】甲丁寅卯", "(【丑甲】未寅己壬丑甲癸") \
                        .replace("超充站）", "超充站)")
    out = gcp.parse_generic_order(text, reference_date=date(2026, 1, 27))
    assert out.station_name == "新电途汽车充电站(【丑甲】未寅己壬丑甲癸超充站)"


# ---------------------------------------------------------------------------
# A2. 站名末尾缺字（E充电 / 比亚迪）
# ---------------------------------------------------------------------------


ECHARGE_MISSING_TAIL = """订单已完成
充电信息
申未高速申癸服务区（申未方向）高速2号充
电站
国网桩
扫码充电
充电电量
19.685度
"""


def test_station_missing_tail_merged_from_label_line():
    """`…高速2号充` + `电站` → 拼成完整站名。

    ⚠ 难点：「电站」本身是 STATION_ALIASES 里的标签词，
    会走进「带标签」分支并取 prev（被截断的那行）。
    修复后要识别「prev 以『充』结尾」表示没写完。
    """
    out = gcp.parse_generic_order(ECHARGE_MISSING_TAIL,
                                  reference_date=date(2026, 10, 29))
    assert out.station_name == "申未高速申癸服务区（申未方向）高速2号充电站"


SHIHUA_MISSING_TAIL = """历史订单详情
充电信息
癸申卯寅巳午酉辰己子癸午充
充电场站
电站
终端名称
癸丙癸辰充电站-直流-2号桩-B
合计充电电量
11.4060 度kWh
"""


def test_station_missing_tail_in_next_next_line():
    """缺的字在**标签的下一行**（石化易电版式）。"""
    out = gcp.parse_generic_order(SHIHUA_MISSING_TAIL,
                                  reference_date=date(2026, 7, 1))
    assert out.station_name == "癸申卯寅巳午酉辰己子癸午充电站"


# ---------------------------------------------------------------------------
# B. 验证层误判修复
# ---------------------------------------------------------------------------


def test_complete_station_with_following_label_not_flagged():
    """站名括号已闭合、后面紧跟「电站类型」标签 → 不该判截断。

    这是 2026-11-27 修掉的误判：`continuation` 只查 tail 里有没有「站」，
    而「电站类型」含「站」，于是把完整站名误判成截断。
    """
    fields = {
        "station_name": "云快充汽车充电站(庚巳申巳充电站）",
        "charge_date": date(2026, 1, 15),
        "total_amount": 20.0,
        "energy_kwh": 35.3,
        "duration_minutes": 40.0,
        "electricity_fee": 12.0,
        "service_fee": 8.0,
    }
    text = """电站名称
云快充汽车充电站(庚巳申巳充电站）
电站类型
充电站
充电枪ID
1
订单金额
20.00元
电费
12.00元
服务费
8.00元
充电电量
35.3度
充电时间
2026年01月15日10:00:00
用时
40分钟
"""
    report = v.validate_order(fields, text)
    codes = [i.code for i in report.errors]
    assert "station_truncated" not in codes, f"误判了：{[i.message for i in report.errors]}"


def test_truly_truncated_station_still_flagged():
    """真截断（括号未闭合）仍要拦住。"""
    fields = {
        "station_name": "新电途汽车充电站（【子卯】甲丁寅卯",
        "charge_date": date(2026, 1, 27),
        "total_amount": 23.45,
        "energy_kwh": 25.1,
        "duration_minutes": 30.0,
    }
    text = """电站名称
新电途汽车充电站（【子卯】甲丁寅卯
超充站）
电站类型
充电站
"""
    report = v.validate_order(fields, text)
    codes = [i.code for i in report.errors]
    assert "station_truncated" in codes, "真截断没拦住"


def test_unbalanced_paren_evidence_recorded():
    """拦截时要在证据里说明「括号未闭合」，便于人工判断。"""
    fields = {
        "station_name": "新电途汽车充电站（【子卯】甲丁寅卯",
        "charge_date": date(2026, 1, 27),
        "total_amount": 23.45,
        "energy_kwh": 25.1,
        "duration_minutes": 30.0,
    }
    text = "电站名称\n新电途汽车充电站（【子卯】甲丁寅卯\n超充站）\n电站类型\n"
    report = v.validate_order(fields, text)
    issue = next(i for i in report.errors if i.code == "station_truncated")
    assert issue.evidence.get("unbalanced_paren") is True
