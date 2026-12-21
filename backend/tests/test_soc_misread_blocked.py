"""SOC 修正与 OCR 分段识别（2026-11-30 用户定稿规则）。

用户两次反馈
============
第一次（2026-11-28）：
    「起始SOC 86正确，终止SOC 86，实际终止应该是99。」

第二次（2026-11-30，定稿）：
    「1、OCR识别出%66就是不对，先把这个修了，先让他识别成99%。
      2、至于 结束充电，SOC达到100% 这个是对的，充电结束SOC100时候就停了，
        充电后台系统没更新所以显示充电结束SOC99。
        再加一条如果遇到 结束充电方式 / 结束充电，SOC达到100%
        就把识别到的充电结束SOC修正为100%，同时在OCR异常管理发一条通知」

所以分两层：
  **第一层（OCR）**：长图分段识别，让 `99%` 能被正确读出来 ——
      整图 2800px 会被缩放糊掉（读成 `%66`），切两段就对了。
  **第二层（业务规则）**：读到 99 后，按「SOC达到100%」修正为 100 并发通知。

本文件守住这两层。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services import generic_charging_parser as gcp
from app.services import ocr_engine

FRONT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# 第一层：OCR 长图分段识别
# ---------------------------------------------------------------------------


def test_split_threshold_defined():
    """必须有分段阈值（长图会触发分段）。"""
    assert hasattr(ocr_engine, "SPLIT_HEIGHT_THRESHOLD")
    assert ocr_engine.SPLIT_HEIGHT_THRESHOLD > 0


def test_should_split_short_image():
    """普通高度的图不分段（不增加耗时）。"""
    assert ocr_engine._should_split(1080, 1200) == 1
    assert ocr_engine._should_split(1280, 2000) == 1


def test_should_split_tall_image():
    """手机长截图要分段。"""
    # 2800 高 → 2 段（实测这张就是被读成 %66 的那张）
    assert ocr_engine._should_split(1280, 2800) == 2
    # 3600 高 → 2 段
    assert ocr_engine._should_split(1280, 3600) == 2
    # 极长图封顶 4 段（再多耗时翻倍、收益递减）
    assert ocr_engine._should_split(1280, 20000) == 4


def test_split_constants_reasonable():
    """分段参数要在合理范围，防止有人乱改。"""
    # 重叠必须存在，否则切缝上的文字会被切断
    assert ocr_engine.SPLIT_OVERLAP > 0
    # 重叠不该大到把整段都覆盖
    assert ocr_engine.SPLIT_OVERLAP < ocr_engine.SPLIT_HEIGHT_THRESHOLD / 4


def test_dedup_lines_removes_overlap_duplicates():
    """分段重叠区产生的重复行要去掉。"""
    lines = [
        {"text": "86%", "cy": 1000},
        {"text": "99%", "cy": 1100},
        {"text": "86%", "cy": 1010},   # 与第一条重复（位置接近）
        {"text": "99%", "cy": 2100},   # 不同位置，两个 99% 都要保留
    ]
    out = ocr_engine._dedup_lines(lines)
    text_list = [ln["text"] for ln in out]
    assert text_list.count("86%") == 1, "位置接近的重复要去掉"
    assert text_list.count("99%") == 2, "位置不同的同文本要保留"


def test_recognize_path_returns_split_parts():
    """识别结果要带 split_parts，便于排查「这张图分了几段」。"""
    import inspect

    src = inspect.getsource(ocr_engine.recognize_path)
    assert "split_parts" in src


# ---------------------------------------------------------------------------
# 第二层：按「充电结束方式」修正 SOC
# ---------------------------------------------------------------------------


FULL_CHARGE_TEXT = """订单编号
2601011432581245
充电开始时间
2026-01-01 01:34:26
充电结束时间
2026-01-01 01:59:49
充电时长
25分钟
充电度数
5.9800kW·h（度）
充电结束方式
结束充电，SOC达到100%
充电开始SOC
86%
充电结束SOC
99%
充电金额
￥4.40
电站名称
庚酉子亥1号停车场充电站
"""


def test_end_soc_corrected_to_100():
    """★ 结束方式说「SOC达到100%」→ 结束 SOC 修正为 100。"""
    from datetime import date

    out = gcp.parse_generic_order(
        FULL_CHARGE_TEXT, reference_date=date(2026, 1, 1), platform="云快充2026"
    )
    assert out.start_soc == 86.0
    assert out.end_soc == 100.0
    assert out.soc_delta == 14.0


def test_correction_records_original():
    """★ 修正要记原值（服务层据此发通知）。"""
    from datetime import date

    out = gcp.parse_generic_order(
        FULL_CHARGE_TEXT, reference_date=date(2026, 1, 1), platform="云快充2026"
    )
    assert out.soc_corrected_from == 99.0


def test_correction_warning_readable():
    """修正要留可读说明。"""
    from datetime import date

    out = gcp.parse_generic_order(
        FULL_CHARGE_TEXT, reference_date=date(2026, 1, 1), platform="云快充2026"
    )
    warns = " ".join(out.warnings)
    assert "修正" in warns and "100" in warns


def test_no_correction_without_evidence():
    """没有「充满」旁证时不能改值。"""
    from datetime import date

    text = FULL_CHARGE_TEXT.replace(
        "结束充电，SOC达到100%", "结束充电，APP远程停止"
    )
    out = gcp.parse_generic_order(
        text, reference_date=date(2026, 1, 1), platform="云快充2026"
    )
    assert out.end_soc == 99.0, "没有旁证要保持原值"
    assert out.soc_corrected_from is None


def test_stop_reason_labels_cover_variants():
    """不同平台的「结束方式」标签都要认。"""
    for label in ("充电结束方式", "结束方式", "充电结束原因", "结束原因"):
        assert label in gcp.STOP_REASON_LABELS


def test_notification_category_exists():
    """必须有专门的「SOC 已修正」通知类别。"""
    from app.services import notify

    assert hasattr(notify, "CATEGORY_SOC_CORRECTED")
    assert notify.CATEGORY_SOC_CORRECTED == "soc_corrected"


def test_ingest_sends_correction_notification():
    """入库成功后发现 SOC 被修正过 → 要发通知。"""
    import inspect

    from app.services import charging_ingest

    src = inspect.getsource(charging_ingest.ingest_image)
    assert "_notify_soc_corrected" in src, "入库流程要调用修正通知"
    assert "soc_corrected_from" in src, "要读解析器记下的原值"


def test_notify_function_documented_as_only_auto_rewrite():
    """这个通知是全项目唯一的「程序改写识别值」痕迹，注释要说清。"""
    import inspect

    from app.services import charging_ingest

    doc = inspect.getdoc(charging_ingest._notify_soc_corrected) or ""
    assert "唯一" in doc or "留痕" in doc, (
        "要说明这是自动改值的留痕通知，否则以后没人知道为什么值变了"
    )
