"""站名跨噪声拼接（2026-11-30 用户报）。

案发（Screenshot_20261116_000000，石化易电）：:

    34  未子酉戊丙丑申亥停车场充电    ← 站名，缺「站」
    35  充电场站                     ← 标签
    36  OpEC                        ← OCR 噪声（「站」被读歪成这个）
    37  站                          ← 真正缺的字在这

用户报的是验证层的告警：
    「站名『未子酉戊丙丑申亥停车场充电』疑似被截断：
      其后原文仍有『充电场站OpEC』」
    「能不能修？测试修后对其他图片的影响」

## 为什么会出现 `OpEC`

不是旧问题，是 2026-11-30 引入**长图分段识别**后新出现的：
分段会让同一块区域被识别两次（重叠区），噪声行就会冒出来。

先确认过：旧 OCR（整图）里 `nxt` 直接是 `站`，没有 `OpEC`；
新 OCR（分段 2 段）里 `nxt` 变成 `OpEC`、`nxt2` 才是 `站`。

## 修法

`_extract_station` 的 `prev_ok` 分支里加一层「跳过噪声行」：
  · 上一行以「充」或「电」结尾（明显没写完）
  · `nxt` 含拉丁字母/数字/符号（不是站点名，是噪声）
  · `nxt2` 是短纯中文且以「站」结尾
三条都满足才把 `nxt2` 拼回 `prev`。
"""

from __future__ import annotations

import pytest

from app.services import generic_charging_parser as gcp


#: 真实形态：噪声夹在标签和尾字之间
NOISE_LAYOUT = """历史订单详情
充电单号
2611164949014304
充电信息
未子酉戊丙丑申亥停车场充电
充电场站
OpEC
站
终端名称
丙丑申亥停车场充电站-直流-2号
合计充电电量
28.6060 度 kWh
"""


def test_station_skips_noise_line():
    """★ 跨过噪声行，把真尾字拼回站名。"""
    out = gcp.parse_generic_order(NOISE_LAYOUT, reference_date=None)
    assert out.station_name == "未子酉戊丙丑申亥停车场充电站", (
        f"应跳过 OpEC 拼上「站」，实际 {out.station_name!r}"
    )


def test_station_without_noise_still_works():
    """没有噪声行时（旧 OCR 形态）也要正常拼。"""
    text = NOISE_LAYOUT.replace("充电场站\nOpEC\n站", "充电场站\n站")
    out = gcp.parse_generic_order(text, reference_date=None)
    assert out.station_name == "未子酉戊丙丑申亥停车场充电站"


@pytest.mark.parametrize("noise", [
    "OpEC", "OOPS", "abc", "123", "|", "＜＜", "E充电",
])
def test_various_noise_tokens(noise):
    """各种噪声形态都要能跳过。"""
    text = NOISE_LAYOUT.replace("OpEC", noise)
    out = gcp.parse_generic_order(text, reference_date=None)
    assert out.station_name == "未子酉戊丙丑申亥停车场充电站", (
        f"噪声 {noise!r} 没被跳过"
    )


# ---------------------------------------------------------------------------
# 不能误拼：这些情况必须保持原样
# ---------------------------------------------------------------------------


def test_no_merge_when_prev_complete():
    """上一行已经以「站」结尾，不该再拼。"""
    text = """充电信息
未子酉戊丙丑申亥停车场充电站
充电场站
OpEC
站
充电电量
10度
"""
    out = gcp.parse_generic_order(text, reference_date=None)
    assert out.station_name == "未子酉戊丙丑申亥停车场充电站"
    # 不能变成「…充电站站」
    assert not out.station_name.endswith("站站")


def test_no_merge_when_next_is_real_value():
    """下一行本身是正常站点名时，不该跳过它去拼 nxt2。"""
    text = """充电信息
合成石化某站充
充电场站
合成石化另一个完整充电站
站
充电电量
10度
"""
    out = gcp.parse_generic_order(text, reference_date=None)
    # nxt 是完整站名，应当直接用，不该拼成奇怪的东西
    assert "合成石化另一个完整充电站" in out.station_name or \
           out.station_name.startswith("合成石化某站"), (
        f"拼接结果不合理：{out.station_name!r}"
    )


def test_no_merge_when_nxt2_not_station_tail():
    """nxt2 不以「站」结尾时不能乱拼。"""
    text = """充电信息
未子酉戊丙丑申亥停车场充电
充电场站
OpEC
某某某
充电电量
10度
"""
    out = gcp.parse_generic_order(text, reference_date=None)
    assert "OpEC" not in (out.station_name or "")
    assert "某某某" not in (out.station_name or "")


def test_no_merge_when_prev_tail_unfinished_but_nxt2_too_long():
    """nxt2 太长（不像尾字）时不能拼。"""
    text = """充电信息
未子酉戊丙丑申亥停车场充电
充电场站
OpEC
这是一个非常长的描述文字不是尾字
充电电量
10度
"""
    out = gcp.parse_generic_order(text, reference_date=None)
    assert "这是一个非常长的描述文字不是尾字" not in (out.station_name or "")


def test_merged_station_length_capped():
    """拼接结果不能超过 60 字（防拼出超长垃圾）。"""
    long_prev = "很长的站名" * 12     # 60 字
    text = f"""充电信息
{long_prev}电
充电场站
OpEC
站
充电电量
10度
"""
    out = gcp.parse_generic_order(text, reference_date=None)
    assert len(out.station_name or "") <= 60


# ---------------------------------------------------------------------------
# 验证层：修好后不该再报 station_truncated
# ---------------------------------------------------------------------------


def test_no_truncated_error_after_fix():
    """修复后验证层不该再报站名截断。"""
    from app.services import ocr_validation as v

    out = gcp.parse_generic_order(NOISE_LAYOUT, reference_date=None)
    report = v.validate_order(out, NOISE_LAYOUT)
    codes = [i.code for i in report.errors]
    assert "station_truncated" not in codes, (
        f"站名已完整，不该再报截断：{[i.message for i in report.errors]}"
    )
