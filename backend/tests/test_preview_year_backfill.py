"""两段式补年份的回归测试（试跑路径）。

背景（用户 2026-11-27 报的问题）
================================
在后台「AI 解析 → 试跑」里贴一段石化易电 OCR 原文，结果报：

    charge_date  core_missing
    核心字段「charge_date」缺失或为 0，按规则不可入库

样本文件：
    `.m2a/ocr_dump/石化易电__Screenshot_20261108_000000_...txt`

原文里只有「11月08日」，**没有年份**（交接文档坑 2）：
    20: 11月08日
    21: 11月08日
    22: 01:53起
    24: 02:37 止

但订单号 `2611082907094553` 前 6 位就是 `261108` → 2026-11-08。
**信息是够的，只是试跑路径没利用。**

根因
----
`ingest_image`（正式入库）里有「两段式补年份」：
    先解析 → 拿 order_no → 若 charge_date 仍空，用订单号解码出的日期再解析一遍。

我在 `ocr_pipeline.run_pipeline` 里重新实现解析流程时**漏了这一步**，
所以试跑比正式入库更容易报 core_missing。这是两个入口行为不一致的 bug。

修法
----
在 `run_pipeline` 里补上同样的两段式逻辑，且**只在第二遍确实补出日期时才采用**，
避免把第一遍已经正确的其它字段覆盖掉。
"""

from __future__ import annotations

from datetime import date

import pytest

from app.services import ocr_pipeline

#: 用户报的那条真实样本（原文逐行照抄，含「丨复制」和 17 位桩号）
SHIHUA_NO_YEAR = """历史订单详情
充电单号
2611082907094553丨复制
15.54元
已支付
正常结算
费用信息
个人账户
订单总额
15.54元
电费
10.26元
服务费
5.28元
实付金额
15.54元
支付方式
支付宝小程序
充电信息
11月08日
11月08日
01:53起
44分钟
02:37 止
SOC 30%
结束充电，APP远程停止
SOC 98%
充电车辆
测AD00000
合计充电电量
24.0490 度 kWh
终端信息
辅助电源
12/24V
充电场站
巳子未庚卯戌充电站
终端名称
东升充电站-直流-3号桩-B
电桩编号
46017858529672921复制
"""


def test_preview_fills_year_from_order_no():
    """试跑不给参考日期时，必须能从订单号补出年份（用户报的那条）。"""
    res = ocr_pipeline.run_pipeline(None, SHIHUA_NO_YEAR, force_local=True)

    assert res.fields.get("charge_date") == date(2026, 11, 8), (
        f"没从订单号补出年份：{res.fields.get('charge_date')}"
    )
    assert res.outcome == ocr_pipeline.STATUS_OK, (
        f"应该能入库，实际 {res.outcome}：{res.message}"
    )
    # 补出日期后，起止时间也应带上完整年份
    assert str(res.fields.get("start_time")).startswith("2026-11-08")


def test_preview_sample_parses_all_key_fields():
    """这条样本的 15 个字段都应解析出来，金额/电量准确。"""
    res = ocr_pipeline.run_pipeline(None, SHIHUA_NO_YEAR, force_local=True)
    f = res.fields

    assert f["order_no"] == "2611082907094553"
    assert f["total_amount"] == 15.54
    assert f["electricity_fee"] == 10.26
    assert f["service_fee"] == 5.28
    assert f["energy_kwh"] == 24.049
    assert f["duration_minutes"] == 44.0
    assert f["station_name"] == "巳子未庚卯戌充电站"
    assert f["start_soc"] == 30.0
    assert f["end_soc"] == 98.0


def test_explicit_reference_date_wins():
    """调用方显式给了参考日期时，不该被订单号解码覆盖。"""
    res = ocr_pipeline.run_pipeline(
        None, SHIHUA_NO_YEAR, reference_date=date(2026, 11, 8), force_local=True
    )
    assert res.fields.get("charge_date") == date(2026, 11, 8)
    assert res.outcome == ocr_pipeline.STATUS_OK


def test_no_reference_and_no_order_no_still_reports_missing():
    """既没参考日期、订单号也解不出日期时，仍应如实报 core_missing（不猜）。"""
    text = """历史订单详情
订单总额
15.54元
电费
10.26元
服务费
5.28元
11月08日
01:53起
44分钟
02:37 止
合计充电电量
24.0490 度 kWh
"""
    res = ocr_pipeline.run_pipeline(None, text, force_local=True)
    # 没有订单号 → 无法补年份 → 必须如实报缺失，绝不能用当前年份
    errs = {e["code"] for e in (res.validation or {}).get("errors", [])}
    assert "core_missing" in errs
    assert res.fields.get("charge_date") is None, "绝不能猜年份（任务书 5.4）"


def test_second_pass_does_not_clobber_good_fields():
    """第二遍解析只用来补日期，不能把第一遍已正确的字段改差。"""
    res = ocr_pipeline.run_pipeline(None, SHIHUA_NO_YEAR, force_local=True)
    # 金额、电量、站名这些第一遍就对的，补完日期后必须还一样
    assert res.fields["total_amount"] == 15.54
    assert res.fields["energy_kwh"] == 24.049
    assert res.fields["station_name"] == "巳子未庚卯戌充电站"


@pytest.mark.parametrize("fname_date,expected", [
    ("Screenshot_20251122_000001.jpg", date(2025, 11, 22)),
    ("Screenshot_20261108_000000.jpg", date(2026, 11, 8)),
])
def test_filename_date_helper_still_works(fname_date, expected):
    """文件名日期提取（补年份的最后一个来源）不能退化。"""
    from app.services import image_dates

    assert image_dates.date_from_filename(fname_date) == expected
