"""充电备注自动标注规则测试（用户 2026-11-17 定稿）。

覆盖：
  * 7kw 判定公式（门槛 + 功率窗口）
  * 用真实历史数据校准的结果（15 条人工标注，必须 15/15 命中）
  * 闪充判定（整行全等）
  * note 只追加不覆盖、去重
  * OCR 入库不再写 JSON 扩展字段
"""

import pytest

from app.services import charging_note as cn


# ---------------------------------------------------------------------------
# 7kw 判定：门槛
# ---------------------------------------------------------------------------

def test_7kw_basic_hit():
    """典型 7kW：14 度 / 120 分钟，功率正好 7。"""
    assert cn.is_7kw(14.0, 120) is True


def test_7kw_kwh_below_threshold():
    """度数 < 5 不标（功率不可信）。"""
    assert cn.is_7kw(4.99, 120) is False


def test_7kw_minutes_below_threshold():
    """时长 < 20 分钟不标（必是快充）。"""
    assert cn.is_7kw(10.0, 19) is False


def test_7kw_missing_values():
    assert cn.is_7kw(None, 120) is False
    assert cn.is_7kw(14.0, None) is False
    assert cn.is_7kw(None, None) is False


def test_7kw_zero_or_negative():
    assert cn.is_7kw(0, 120) is False
    assert cn.is_7kw(14.0, 0) is False
    assert cn.is_7kw(-1, 120) is False
    assert cn.is_7kw(14.0, -5) is False


# ---------------------------------------------------------------------------
# 7kw 判定：功率窗口边界
# ---------------------------------------------------------------------------

def test_7kw_power_lower_bound():
    """功率 4.00 kW 是下界（含）。

    ⚠ 必须同时满足度数 >= 5 的门槛，所以用「5 度 / 75 分钟」= 4.00 kW。
    """
    # 5 度 / 75 分钟 = 4.00 kW，正好下界
    assert cn.is_7kw(5.0, 75) is True
    # 略低于下界：4.9 度 / 75 分钟 = 3.92 kW（但度数也 <5，双重不满足）
    assert cn.is_7kw(4.9, 75) is False
    # 度数够但功率低于下界：5 度 / 80 分钟 = 3.75 kW
    assert cn.is_7kw(5.0, 80) is False


def test_7kw_power_upper_bound():
    """功率 8.24 kW 是上界（含）。"""
    # 8.24 kW：8.24 度 / 60 分钟
    assert cn.is_7kw(8.24, 60) is True
    # 略高于上界：8.5 度 / 60 分钟 = 8.5 kW
    assert cn.is_7kw(8.5, 60) is False


def test_7kw_fast_charger_rejected():
    """快充（20~80 kW）必须被排除。"""
    # 30 kW：30 度 / 60 分钟
    assert cn.is_7kw(30.0, 60) is False
    # 60 kW：60 度 / 60 分钟
    assert cn.is_7kw(60.0, 60) is False


def test_7kw_very_slow_rejected():
    """极慢（<4 kW）也排除：可能是慢充故障或车端限流。"""
    # 2 kW：4 度 / 120 分钟 -> 度数不够，先被门槛挡
    assert cn.is_7kw(4.0, 120) is False
    # 3 kW：6 度 / 120 分钟 -> 度数够，但功率低于下界
    assert cn.is_7kw(6.0, 120) is False


# ---------------------------------------------------------------------------
# 用真实历史数据校准（回归保护）
# ---------------------------------------------------------------------------

#: 生产库里用户手工标注为 7kw 的 15 条记录（度数, 时长分钟）
REAL_7KW = [
    (18.969, 167), (36.493, 319), (20.778, 183), (19.727, 173), (21.127, 185),
    (23.817, 208), (21.778, 191), (15.627, 137), (9.960, 90), (18.751, 170),
    (21.210, 177), (31.673, 277), (11.519, 102), (25.799, 230), (24.813, 221),
]


def test_real_labeled_records_all_hit():
    """15 条人工标注的 7kw 记录，公式必须全部命中。"""
    missed = [(k, m) for k, m in REAL_7KW if not cn.is_7kw(k, m)]
    assert missed == [], f"漏判: {missed}"


def test_real_records_power_range():
    """这 15 条的功率确实落在 6.62~7.19 之间（验证窗口合理）。"""
    powers = [k / (m / 60) for k, m in REAL_7KW]
    assert 6.6 <= min(powers) <= 6.7
    assert 7.1 <= max(powers) <= 7.3


#: 短时快充记录（度数, 时长分钟），必须全部排除
REAL_FAST = [
    (5.267, 5), (6.798, 6), (6.810, 6), (8.470, 7), (10.507, 8),
    (8.525, 8), (8.434, 8), (9.981, 8), (8.093, 9),
]


def test_real_fast_chargers_all_rejected():
    """短时快充必须全部排除。"""
    false_positive = [(k, m) for k, m in REAL_FAST if cn.is_7kw(k, m)]
    assert false_positive == [], f"误判: {false_positive}"


# ---------------------------------------------------------------------------
# 闪充判定（整行全等）
# ---------------------------------------------------------------------------

def test_flash_exact_line():
    text = "充电信息\n比亚迪闪充\n订单总额\n15.54元"
    assert cn.has_flash_line(text) is True


def test_flash_with_spaces():
    """OCR 可能输出带空格的字符，归一化后仍要命中。"""
    text = "充电信息\n比 亚 迪 闪 充\n订单总额"
    assert cn.has_flash_line(text) is True


def test_flash_substring_rejected():
    """子串不算 —— 必须整行等于「比亚迪闪充」。"""
    text = "充电信息\n比亚迪闪充站订单\n订单总额"
    assert cn.has_flash_line(text) is False


def test_flash_missing():
    assert cn.has_flash_line("充电信息\n订单总额") is False
    assert cn.has_flash_line("") is False
    assert cn.has_flash_line(None) is False


# ---------------------------------------------------------------------------
# note 组装：只追加、不覆盖、去重
# ---------------------------------------------------------------------------

def test_build_note_empty_base_no_tags():
    """无标签、无原备注 -> None。"""
    assert cn.build_note(base_note=None, energy_kwh=30.0,
                         duration_minutes=20, raw_text="普通文本") is None


def test_build_note_only_7kw():
    assert cn.build_note(base_note=None, energy_kwh=14.0,
                         duration_minutes=120, raw_text="") == "7kw"


def test_build_note_only_flash():
    got = cn.build_note(base_note=None, energy_kwh=30.0,
                        duration_minutes=20, raw_text="比亚迪闪充")
    assert got == "闪充"


def test_build_note_both_tags():
    got = cn.build_note(base_note=None, energy_kwh=14.0,
                        duration_minutes=120, raw_text="比亚迪闪充")
    assert got == "闪充，7kw"


def test_build_note_preserves_manual_note():
    """已有备注必须原样保留，只追加。"""
    got = cn.build_note(base_note="客户说空调没开", energy_kwh=14.0,
                        duration_minutes=120, raw_text="")
    assert got == "客户说空调没开，7kw"


def test_build_note_no_duplicate():
    """已经标过 7kw 的不再追加。"""
    got = cn.build_note(base_note="7kw", energy_kwh=14.0,
                        duration_minutes=120, raw_text="")
    assert got == "7kw"


def test_build_note_no_duplicate_flash():
    got = cn.build_note(base_note="闪充", energy_kwh=30.0,
                        duration_minutes=20, raw_text="比亚迪闪充")
    assert got == "闪充"


def test_build_note_append_to_existing_flash():
    got = cn.build_note(base_note="闪充", energy_kwh=14.0,
                        duration_minutes=120, raw_text="")
    assert got == "闪充，7kw"


def test_build_note_append_to_existing_7kw():
    got = cn.build_note(base_note="7kw", energy_kwh=30.0,
                        duration_minutes=20, raw_text="比亚迪闪充")
    assert got == "7kw，闪充"


def test_build_note_strips_whitespace():
    got = cn.build_note(base_note="  已有备注  ", energy_kwh=14.0,
                        duration_minutes=120, raw_text="")
    assert got == "已有备注，7kw"


# ---------------------------------------------------------------------------
# 集成：OCR 入库不再写扩展字段 JSON
# ---------------------------------------------------------------------------

def test_ingest_does_not_write_extension_json(session):
    """OCR 自动入库的 note 里不能出现扩展字段 JSON。"""
    from datetime import datetime
    # ⚠ 2026-12-02：专用解析器 `charging_parser` 已删除（1.0 遗留）。
    #   这里只需要一个「有那些属性的解析结果对象」，用全项目共用的
    #   `ParsedGenericOrder` 即可 —— 本测试考的是 `_build_order` 的 note 逻辑。
    #
    #   注意：`ParsedGenericOrder` **本来就没有** `terminal_name` /
    #   `pay_method` / `vehicle` 这些扩展字段 —— 那正是 2.0 的决定
    #   （用户方案 C：扩展字段直接丢掉，不写 note）。
    #   所以这里不传它们；下面「note 里不该出现这些名字」的断言仍然有效，
    #   因为 `_build_order` 就是按这些名字去判断要不要拼 JSON 的。
    from app.services.generic_charging_parser import ParsedGenericOrder

    result = ParsedGenericOrder(
        order_no="TEST001",
        charge_date=datetime(2026, 11, 11),
        total_amount=9.59,
        energy_kwh=15.595,
        duration_minutes=140,
        station_name="测试站",
        raw_text="充电信息\n订单总额\n9.59元",
    )
    from app.services.charging_ingest import _build_order
    order = _build_order(result)

    # 不应出现 JSON 结构
    assert "terminal_name" not in (order.note or "")
    assert "{" not in (order.note or "")
    assert "pay_method" not in (order.note or "")
    # 15.595 度 / 140 分钟 = 6.68 kW -> 应标 7kw
    assert order.note == "7kw"


def test_ingest_flash_and_7kw(session):
    from datetime import datetime
    # ⚠ 2026-12-02：专用解析器 `charging_parser` 已删除（1.0 遗留）。
    #   这里只需要一个「有那些属性的解析结果对象」，用全项目共用的
    #   `ParsedGenericOrder` 即可 —— 本测试考的是 `_build_order` 的 note 逻辑。
    from app.services.generic_charging_parser import ParsedGenericOrder
    from app.services.charging_ingest import _build_order

    result = ParsedGenericOrder(
        order_no="TEST002",
        charge_date=datetime(2026, 11, 11),
        total_amount=9.59,
        energy_kwh=14.0,
        duration_minutes=120,
        station_name="测试站",
        raw_text="充电信息\n比亚迪闪充\n订单总额\n9.59元",
    )
    order = _build_order(result)
    assert order.note == "闪充，7kw"


def test_ingest_no_note_when_no_tag(session):
    from datetime import datetime
    # ⚠ 2026-12-02：专用解析器 `charging_parser` 已删除（1.0 遗留）。
    #   这里只需要一个「有那些属性的解析结果对象」，用全项目共用的
    #   `ParsedGenericOrder` 即可 —— 本测试考的是 `_build_order` 的 note 逻辑。
    from app.services.generic_charging_parser import ParsedGenericOrder
    from app.services.charging_ingest import _build_order

    result = ParsedGenericOrder(
        order_no="TEST003",
        charge_date=datetime(2026, 11, 11),
        total_amount=9.59,
        energy_kwh=40.0,
        duration_minutes=40,   # 60 kW 快充
        station_name="测试站",
        raw_text="充电信息\n订单总额\n9.59元",
    )
    order = _build_order(result)
    assert order.note is None
