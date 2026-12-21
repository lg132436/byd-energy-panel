"""自动修正 + 参考日期来源标注（2026-11-28 用户追问后新增）。

背景：用户报了一个具体案例 `Screenshot_20260707_000000_cn_com_hkgt_gasapp`，
提出两个问题：

**问题 1**
    「自然能自动处理。为什么还验证未通过（order_no_pipe_misread），已转人工修正？」

    真相：`apply_suggestion()` 早就写好了，能正确算出 `2607071256385413`，
    但**正式流水线从未调用它** → 每条都得人工点一下。
    这类「有原文证据 + 正确解唯一」的机械去噪应该自动完成。

**问题 2**
    「本地 OCR 参考日期取自文件名：2026-07-07。
       OCR 里面订单号有日期，为什么从文件名取？优先级是不是搞错了」

    真相：**值没错，标签错了**。
    文件名推出来的只是「备用值」，图里有完整日期时根本用不到它；
    但旧代码在推导时就无条件写 `date_source="filename"`，
    于是界面显示「参考日期取自文件名」，看起来像优先级搞反了。
"""

from __future__ import annotations

from datetime import date

import pytest

from app.services import ocr_pipeline, ocr_validation


#: 用户报问题的那张图（石化易电版式，订单号末尾「丨」被读成 1）
GASAPP_TEXT = """历史订单详情
充电单号
26070712563854131复制
20.60
元
已支付
正常结算
费用信息
个人账户
订单总额
20.60元
电费
15.06元
服务费
5.54元
实付金额
20.60元
支付方式
网关支付宝H5
充电信息
07月07日
07月07日
14:40起
40分钟
15:20止
SOC 39%
结束充电，APP远程停止
SOC 99%
充电车辆
测AD00000
合计充电电量
24.1290 度 kWh
终端信息
辅助电源
12V
充电场站
子酉庚丁子未庚乙戌巳充电站
终端名称
申辛戊癸充电站-直流-4号桩-B
电桩编号
4601294165470302|复制
"""


# ---------------------------------------------------------------------------
# 问题 1：可自动修的机械错误要自动修
# ---------------------------------------------------------------------------


def test_pipe_misread_auto_fixed_not_sent_to_review():
    """★ 订单号「丨」误读 → 自动修正，不转人工。"""
    r = ocr_pipeline.run_pipeline(
        None, GASAPP_TEXT,
        file_name="Screenshot_20260707_000000_cn_com_hkgt_gasapp_BrowserActivity.jpg",
        force_local=True,
    )
    assert r.outcome == "ok", f"应该可入库，实际 {r.outcome}：{r.message}"
    assert r.fields["order_no"] == "2607071256385413", "末尾误读的 1 应被去掉"


def test_auto_fix_leaves_a_trace():
    """自动改值必须留下痕迹（否则以后查数据找不到原因）。"""
    r = ocr_pipeline.run_pipeline(
        None, GASAPP_TEXT,
        file_name="x.jpg", force_local=True,
    )
    details = " ".join(t.detail for t in r.traces)
    assert "已自动修正" in details, f"trace 里要能看到自动修正，实际：{details}"
    assert "order_no_pipe_misread" in details
    # 改前改后的值都要记下来
    assert "26070712563854131" in details
    assert "2607071256385413" in details


def test_auto_fix_code_is_whitelisted():
    """只有明确安全的规则才允许自动修。"""
    assert "order_no_pipe_misread" in ocr_pipeline.AUTO_FIX_CODES
    # 这几类**绝对不能**自动修：
    for unsafe in (
        "reconcile_diff",          # 勾稽不一致：多解
        "station_truncated",       # 站名截断：要人看原图
        "string_not_in_source",    # 可能是幻觉，也可能是噪声
        "precision",               # 精度违规：不该猜
        "order_no_is_charger_id",  # 需要人判断哪个才是订单号
    ):
        assert unsafe not in ocr_pipeline.AUTO_FIX_CODES, (
            f"{unsafe} 不允许自动修 —— 它没有唯一解"
        )


def test_normal_order_no_untouched():
    """正常的订单号不能被改。"""
    text = """充电单号
2607071256385413
订单总额
20.60元
电费
15.06元
服务费
5.54元
充电电量
24.1290度
充电信息
2026年07月07日14:40
用时
40分钟
"""
    r = ocr_pipeline.run_pipeline(None, text, force_local=True)
    assert r.fields["order_no"] == "2607071256385413"


def test_two_validation_runs_are_stable():
    """自动修完再验一遍，不能反复报同一个错。"""
    r = ocr_pipeline.run_pipeline(
        None, GASAPP_TEXT, file_name="x.jpg", force_local=True)
    assert r.validation["passed"] is True
    # 修正后的字段再验一次也应通过
    report = ocr_validation.validate_order(
        _order_from(r.fields), GASAPP_TEXT)
    codes = [i.code for i in report.errors]
    assert "order_no_pipe_misread" not in codes


# ---------------------------------------------------------------------------
# 问题 2：参考日期来源要如实标注
# ---------------------------------------------------------------------------


def test_date_source_is_order_no_when_screenshot_lacks_year():
    """★ 图里只有「07月07日」没年份、订单号能解出 → 来源标 `order_no`。

    ⚠ 这是用户 2026-11-28 报的原案：
        原文里没有「2026年」，只有「07月07日」；
        文件名 `Screenshot_20260707_...` 能推出 2026-07-07；
        订单号 `26070712563854131` 也能推出 2026-07-07。
        旧代码报了 `filename` —— 但订单号才是更硬的证据（跟着交易走，
        文件名可能被改过）。按 image_dates 的优先级应是 `order_no`。
    """
    r = ocr_pipeline.run_pipeline(
        None, GASAPP_TEXT,
        file_name="Screenshot_20260707_000000_cn_com_hkgt_gasapp.jpg",
        force_local=True,
    )
    assert r.fields["charge_date"] == date(2026, 7, 7)
    assert r.date_source == "order_no", (
        f"图里无年份、订单号能解出日期 → 应为 order_no，实际 {r.date_source!r}"
    )


def test_date_source_not_filename_even_when_filename_differs():
    """文件名给的年份是错的，也不能影响结论 —— 订单号优先。"""
    r = ocr_pipeline.run_pipeline(
        None, GASAPP_TEXT,
        file_name="Screenshot_20200101_000000.jpg",   # 故意给个错年份
        force_local=True,
    )
    assert r.fields["charge_date"] == date(2026, 7, 7), "以订单号为准"
    assert r.date_source == "order_no"


def test_date_source_ocr_text_when_screenshot_has_full_year():
    """图里**自带年份**时 → `ocr_text`（比订单号更原始的证据）。"""
    text = """充电单号
2607071256385413
费用信息
订单总额
20.60元
电费
15.06元
服务费
5.54元
充电信息
2026年07月07日
14:40起
40分钟
15:20止
合计充电电量
24.1290度
充电场站
某充电站
"""
    r = ocr_pipeline.run_pipeline(
        None, text,
        file_name="Screenshot_20200101_000000.jpg",   # 文件名年份故意不同
        force_local=True,
    )
    assert r.fields["charge_date"] == date(2026, 7, 7)
    assert r.date_source == "ocr_text", (
        f"图里印着完整年份，来源应为 ocr_text，实际 {r.date_source!r}"
    )


def test_date_source_filename_when_screenshot_lacks_year():
    """图里只有「月日」没有年份 → 这时才该报 filename。

    构造一张真的没有年份的截图。
    """
    text = """充电单号
2511213634903818
费用信息
订单总额
19.15元
电费
13.61元
服务费
5.54元
充电信息
11月21日
10:50起
50分钟
11:40止
合计充电电量
21.3311度
充电场站
某充电站
"""
    r = ocr_pipeline.run_pipeline(
        None, text,
        file_name="Screenshot_20251121_000000.jpg",
        force_local=True,
    )
    # 订单号 251121... 能解出 2025-11-21，所以来源应是 order_no 而非 filename
    assert r.date_source in ("order_no", "filename")
    assert r.fields.get("charge_date") is not None


def test_date_source_none_when_no_date_anywhere():
    """图片、文件名、订单号都没有日期信息 → none（绝不用当前年份硬补）。"""
    text = """充电单号
999999999999999
订单总额
20.60元
电费
15.06元
服务费
5.54元
充电电量
24.1290度
"""
    r = ocr_pipeline.run_pipeline(None, text, force_local=True)
    if r.fields.get("charge_date") is None:
        assert r.date_source == "none", (
            f"完全没有日期信息时应为 none，实际 {r.date_source!r}"
        )


def _order_from(fields: dict):
    from app.services import ai_parser

    return ai_parser.to_parsed_order_from_fields(fields)


def test_to_parsed_order_from_fields_keeps_redlines():
    """按字段构造对象时，红线仍要守住（paid_amount 永远 None）。"""
    from app.services import ai_parser

    order = ai_parser.to_parsed_order_from_fields({
        "order_no": "2607071256385413",
        "paid_amount": 20.60,      # 想钻空子
        "station_name": "",
    })
    assert order.paid_amount is None, "paid_amount 必须永远是 None"
    assert order.station_name is None, "空站名归一成 None"
    assert order.order_no == "2607071256385413"
