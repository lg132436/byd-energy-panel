"""手机端图表可读性回归（2026-12-17 用户反馈）。

1. 「月度行驶里程构成 / 月度费用构成 / 百公里能耗 /
   充电量 / 行驶耗电 / 哨兵耗电」：年月标签在手机端拥挤 → 与「单次充电分布」一样斜 30°。
   电脑端保持水平。
2. 「充电度数 × 时长（颜色映射单价）」：手机端左边大量空白 → 手机端 grid 不再沿用
   电脑端的 left:56，改成和其它图一致的 left:6；右侧为 visualMap 色条留 56px。
"""

from __future__ import annotations

from pathlib import Path

FE = Path(__file__).resolve().parents[2] / "frontend" / "src"


def _read(rel: str) -> str:
    return (FE / rel).read_text(encoding="utf-8")


def test_category_axis_rotates_on_mobile_only():
    src = _read("utils/chart.js")
    # axisCategory 里：手机端 30°，非手机端 0°
    assert "rotate: isMobile ? 30 : 0" in src


def test_monthly_charts_use_shared_category_axis():
    for name in ("MileageChart.vue", "CostChart.vue", "ConsumptionChart.vue", "EnergyBalanceChart.vue"):
        src = _read(f"components/charts/{name}")
        assert "axisCategory(p, props.labels, mobile)" in src, f"{name} 没走共享 axisCategory"


def test_scatter_grid_mobile_left_is_small_and_reserves_visualmap():
    src = _read("components/charts/ScatterChart.vue")
    # 手机端分支：left 6（不再是电脑端的 56），right 56 给色条
    assert "{ left: 6, right: 56, top: 20, bottom: 44, containLabel: true }" in src
    # 电脑端保留原值
    assert "{ left: 56, right: 76, top: 20, bottom: 44, containLabel: true }" in src
