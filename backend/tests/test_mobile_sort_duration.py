"""手机端排序 + 充电时长分秒显示（用户 2026-12-18 19:28）。

- 手机端「充电明细」「加油明细」卡片列表新增排序条（字段下拉 + 升降序按钮），
  排序值全部走后端数值字段（sort_by/sort_dir），不是按显示文本排序；
- 充电时长显示：带小数的分钟换算成「* 分 * 秒」（如 24.6 → 24 分 36 秒），
  整数分钟保留「N 分」；PC 前台、后台表格共用同一个 fmtDuration，纯粹是显示层改动。
"""

from __future__ import annotations

from pathlib import Path

FE = Path(__file__).resolve().parents[2] / "frontend" / "src"


def _read(rel: str) -> str:
    return (FE / rel).read_text(encoding="utf-8")


def test_fmt_duration_converts_decimal_minutes_to_minutes_and_seconds():
    src = _read("utils/format.js")
    # 先整体换算为秒（四舍五入），再拆成分/秒；避免 1475.9999 的浮点尾差
    assert "const totalSeconds = Math.round(Math.abs(value) * 60);" in src
    assert "const seconds = totalSeconds % 60;" in src
    assert "return `${neg}${totalMinutes} 分 ${seconds} 秒`;" in src
    # 旧的小数分钟显示分支不能留着
    assert "compact2(abs)" not in src


def test_mobile_charging_has_sort_bar_with_server_side_raw_fields():
    src = _read("mobile/MobileCharging.vue")
    assert 'class="m-sortbar"' in src
    for value in ("charge_date", "total_amount", "paid_amount", "energy_kwh", "unit_price", "duration_minutes", "soc_delta"):
        assert f'value: "{value}"' in src, f"充电排序缺少字段 {value}"
    # 发给后端的是原始字段 + 方向，不是显示文本
    assert "sort_by: sortBy.value" in src
    assert "sort_dir: sortDir.value" in src
    assert "function onSortChange()" in src and "function toggleSortDir()" in src


def test_mobile_fuel_has_sort_bar_with_server_side_raw_fields():
    src = _read("mobile/MobileFuel.vue")
    assert 'class="m-sortbar"' in src
    for value in ("fuel_date", "amount", "paid_amount", "volume_liters", "unit_price"):
        assert f'value: "{value}"' in src, f"加油排序缺少字段 {value}"
    assert "sort_by: sortBy.value" in src
    assert "sort_dir: sortDir.value" in src
    assert "function onSortChange()" in src and "function toggleSortDir()" in src


def test_duration_display_is_shared_everywhere():
    """PC 前台、后台充电表、手机充电/全部明细都复用 fmtDuration，避免只改一处。"""
    table_js = _read("utils/table.js")
    admin_js = _read("utils/tableAdmin.js")
    assert "fmtDuration" in table_js and "fmtDuration" in admin_js
    for rel in ("views/ChargingView.vue", "views/TransactionsView.vue", "admin/views/AdminCharging.vue"):
        src = _read(rel)
        assert "duration(row.duration_minutes)" in src, rel
    for rel in ("mobile/MobileCharging.vue", "mobile/MobileTransactions.vue"):
        src = _read(rel)
        assert "duration(row.duration_minutes)" in src, rel


def test_mobile_filter_controls_are_compact():
    """手机端所有筛选区：控件高度 36→32px、字号 14→13px（2026-12-18 用户要求）。"""
    css = _read("styles/mobile.css")
    assert ".m-filter .m-inp,\n.m-filter-inline .m-inp {" in css
    block = css.split(".m-filter .m-inp,\n.m-filter-inline .m-inp {", 1)[1].split("}", 1)[0]
    assert "height: 32px;" in block
    assert "font-size: 13px;" in block
    assert ".m-filter .m-btn,\n.m-filter .m-seg button {" in css


def test_mobile_charging_amount_row_is_above_keyword_row():
    """用户 2026-12-18 20:11：金额上下限行往上移动一行（到关键词/查询行之前）。"""
    src = _read("mobile/MobileCharging.vue")
    assert src.index('placeholder="金额下限"') < src.index('placeholder="搜索关键字"')
    assert src.index('placeholder="金额上限"') < src.index('placeholder="搜索关键字"')
