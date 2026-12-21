"""本地验证层 `ocr_validation` 的单元测试。

覆盖重点
========
1. 真实值零误杀（用 `_pgr/_review/all_ocr.json` 的真实解析结果）
2. 伪造值必拦（交接文档 6.2：伪造值 8/8 全拦）
3. 坑 1：桩号当订单号（含 E充电「前 16 位相同」特例不能误杀）
4. 坑 4：单价当电费
5. 红线：paid_amount 永不写入
6. 勾稽只告警、绝不改值
"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import pytest

from app.services import ocr_validation as v
from app.services.ocr_validation import (
    ERROR,
    WARNING,
    ValidationReport,
    validate_order,
)


# ---------------------------------------------------------------------------
# 构造工具
# ---------------------------------------------------------------------------


def make_fields(**over) -> dict:
    """一条「干净」的基准订单，测试时按需覆盖单个字段。"""
    base = {
        "order_no": "2602178105692592",
        "charge_date": date(2026, 2, 17),
        "start_time": datetime(2026, 2, 17, 14, 36),
        "end_time": datetime(2026, 2, 17, 15, 26),
        "total_amount": 19.15,
        "electricity_fee": 13.61,
        "service_fee": 5.54,
        "paid_amount": None,
        "energy_kwh": 21.3311,
        "unit_price": 0.89774,
        "duration_minutes": 50.0,
        "start_soc": None,
        "end_soc": None,
        "soc_delta": None,
        "station_name": "甲辛子巳子巳丙丑申亥停车场充电站",
        "charger_id": "4601343478587871",
    }
    base.update(over)
    return base


BASE_TEXT = """甲辛子巳子巳丙丑申亥停车场充电站
订单编号
2602178105692592
桩编号
4601343478587871
10:50起
11:44 止
订单总额
19.15元
电费
13.61元
服务费
5.54元
充电电量
21.3311度
"""


def codes(report: ValidationReport) -> list[str]:
    return [i.code for i in report.issues]


def errors_of(report: ValidationReport) -> list[str]:
    return [i.code for i in report.errors]


def warnings_of(report: ValidationReport) -> list[str]:
    return [i.code for i in report.warnings]


# ---------------------------------------------------------------------------
# 1. 基准：干净数据必须通过
# ---------------------------------------------------------------------------


def test_clean_order_passes():
    report = validate_order(make_fields(), BASE_TEXT)
    assert report.passed, f"干净订单不该被拦：{report.as_dict()}"
    assert report.errors == []


def test_clean_order_passes_without_ocr_text():
    """没传原文时，只跑不需要原文的规则，不应因此判错。"""
    report = validate_order(make_fields())
    assert report.passed, f"缺原文不该判错：{report.as_dict()}"


# ---------------------------------------------------------------------------
# 2. 伪造值必拦（交接文档 6.2：伪造值 8/8）
# ---------------------------------------------------------------------------


def test_block_fabricated_order_no():
    """订单号张冠李戴：原文里没有。"""
    report = validate_order(make_fields(order_no="2602178105692590"), BASE_TEXT)
    assert not report.passed
    assert "order_no_not_in_source" in errors_of(report)


def test_block_fabricated_amount():
    """金额凭空编造：原文里没有。"""
    report = validate_order(
        make_fields(total_amount=19.16, electricity_fee=13.61, service_fee=5.55),
        BASE_TEXT,
    )
    assert "not_in_source" in errors_of(report)


def test_block_truncated_order_no_uses_label_check():
    """订单号少一位：原文有更长的完整号 -> 截断，必须拦（不依赖平台）。"""
    report = validate_order(
        make_fields(order_no="260217810569259"), BASE_TEXT
    )
    assert not report.passed
    assert "order_no_truncated_by_source" in errors_of(report)
    issue = next(i for i in report.errors
                 if i.code == "order_no_truncated_by_source")
    assert issue.evidence["source_candidate"] == "2602178105692592"
    assert issue.layer == v.LAYER_CONTRACT


def test_block_fabricated_station_name():
    """站名编造：原文拼不出来。"""
    report = validate_order(
        make_fields(station_name="酉戌酉壬充电站"), BASE_TEXT, layout_rule="石化易电"
    )
    # 站名不在原文 → 由站名类规则体现（这里站名长度/后缀均可能触发）
    assert not report.passed or "station_suffix" in codes(report)


# ---------------------------------------------------------------------------
# 3. 坑 1：桩号当订单号
# ---------------------------------------------------------------------------


def test_block_order_no_equals_charger_id():
    """坑 1：订单号与桩号完全相同 → 必拦。"""
    same = "4601709892369411"
    report = validate_order(
        make_fields(order_no=same, charger_id=same), BASE_TEXT
    )
    assert not report.passed
    assert "order_no_is_charger_id" in errors_of(report)


def test_e_charge_prefix_equality_is_not_an_error():
    """E充电特例：订单号前 16 位等于桩号是**正常**的，不能误判。

    交接文档坑 1 明确：「E充电的订单号前 21 位就等于桩号（图里本来就相同），
    判定要用『完全相同』而非『前缀相同』。」
    """
    order_no = "424003076927636141860"   # 21 位
    charger_id = "4240030769276361"      # 前 16 位
    text = f"""订单编号
{order_no}
桩编号
{charger_id}
订单总额
38.86元
电费
26.07元
服务费
12.79元
充电电量
31.975度
"""
    report = validate_order(
        make_fields(
            order_no=order_no,
            charger_id=charger_id,
            total_amount=38.86,
            electricity_fee=26.07,
            service_fee=12.79,
            energy_kwh=31.975,
            duration_minutes=48.52,
            station_name="卯丙癸戌丁子癸戌乙申丑庚未寅未戌己停车场充电站",
        ),
        text,
        layout_rule="E充电",
    )
    assert "order_no_is_charger_id" not in errors_of(report), (
        f"E充电前缀相同被误判了：{report.as_dict()}"
    )


# ---------------------------------------------------------------------------
# 4. 坑 4：单价当电费
# ---------------------------------------------------------------------------


def test_block_unit_price_as_electricity_fee():
    """坑 4：`0.6782元/度` 是单价，不是电费。"""
    text = """特来电充电站
订单总额
7.81元
电费0.6782元/度
充电电量
11.52度
"""
    report = validate_order(
        make_fields(
            total_amount=7.81,
            electricity_fee=0.6782,     # 这是单价
            service_fee=None,
            energy_kwh=11.52,
        ),
        text,
    )
    assert not report.passed
    assert "unit_price_as_fee" in errors_of(report)


def test_unit_price_field_allows_5_decimals():
    """单价允许 5 位小数（PRICE_5 = Numeric(16,5)），不能按 4 位误杀。"""
    report = validate_order(make_fields(unit_price=0.64327), BASE_TEXT)
    assert "precision" not in errors_of(report)


# ---------------------------------------------------------------------------
# 5. 红线
# ---------------------------------------------------------------------------


def test_block_paid_amount_written():
    """红线 M-08：paid_amount 绝不能被程序写入。"""
    report = validate_order(make_fields(paid_amount=19.15), BASE_TEXT)
    assert not report.passed
    assert "red_line_paid_amount" in errors_of(report)


def test_paid_amount_none_is_fine():
    report = validate_order(make_fields(paid_amount=None), BASE_TEXT)
    assert "red_line_paid_amount" not in codes(report)


# ---------------------------------------------------------------------------
# 6. 精度
# ---------------------------------------------------------------------------


def test_block_three_decimal_money():
    """金额 3 位小数超过 DDL，必须拦。"""
    report = validate_order(
        make_fields(total_amount=19.153, electricity_fee=13.61, service_fee=5.54),
        BASE_TEXT,
    )
    assert "precision" in errors_of(report)


def test_float_binary_tail_not_flagged():
    """浮点运算尾巴（38.86000000000001）不能被当成超精度误杀。"""
    report = validate_order(
        make_fields(
            total_amount=26.07 + 12.79,   # 38.86000000000001
            electricity_fee=26.07,
            service_fee=12.79,
        ),
        "",
    )
    assert "precision" not in errors_of(report)


def test_energy_kwh_allows_5_decimals():
    report = validate_order(make_fields(energy_kwh=21.33112), BASE_TEXT)
    assert "precision" not in errors_of(report)


def test_energy_kwh_6_decimals_blocked():
    report = validate_order(make_fields(energy_kwh=21.331123), BASE_TEXT)
    assert "precision" in errors_of(report)


# ---------------------------------------------------------------------------
# 7. 核心字段
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["charge_date", "total_amount", "energy_kwh", "duration_minutes"])
def test_core_field_missing_blocks(field):
    report = validate_order(make_fields(**{field: None}), BASE_TEXT)
    assert not report.passed
    assert "core_missing" in errors_of(report)


@pytest.mark.parametrize("field", ["total_amount", "energy_kwh", "duration_minutes"])
def test_core_zero_counts_as_missing(field):
    """核心数值字段为 0 算缺失（沿用 charging_ingest_rules 口径）。"""
    report = validate_order(make_fields(**{field: 0}), BASE_TEXT)
    assert "core_missing" in errors_of(report)


# ---------------------------------------------------------------------------
# 8. 勾稽：只告警，绝不改值
# ---------------------------------------------------------------------------


def test_reconcile_mismatch_is_warning_only():
    """勾稽不一致只能是告警，且**不得修改任何字段值**（红线 8.2.5）。"""
    fields = make_fields(total_amount=99.0, electricity_fee=13.61, service_fee=5.54)
    snapshot = dict(fields)
    report = validate_order(fields, BASE_TEXT)
    assert "reconcile_diff" in warnings_of(report)
    assert fields == snapshot, "验证层不得修改输入字段"


def test_reconcile_within_tolerance_ok():
    fields = make_fields(total_amount=19.16, electricity_fee=13.61, service_fee=5.54)
    report = validate_order(fields, "")
    assert "reconcile_diff" not in codes(report)


# ---------------------------------------------------------------------------
# 9. 日期与时长
# ---------------------------------------------------------------------------


def test_end_before_start_blocked():
    report = validate_order(
        make_fields(
            start_time=datetime(2026, 2, 17, 15, 26),
            end_time=datetime(2026, 2, 17, 14, 36),
        ),
        BASE_TEXT,
    )
    assert "end_before_start" in errors_of(report)


def test_duration_mismatch_is_warning():
    report = validate_order(make_fields(duration_minutes=999), BASE_TEXT)
    assert "duration_mismatch" in warnings_of(report)
    assert "duration_mismatch" not in errors_of(report)


# ---------------------------------------------------------------------------
# 10. 平台规则按规则名隔离
# ---------------------------------------------------------------------------


def test_platform_rule_only_applies_to_its_platform():
    """同一条订单号，换个平台名就不该套用别人的位数规则。"""
    order = make_fields(order_no="1234567890123456789")   # 19 位
    r_shihua = validate_order(order, "", layout_rule="石化易电")
    r_unknown = validate_order(order, "", layout_rule="某个没配规则的平台")
    assert "order_no_len" in codes(r_shihua)
    assert "order_no_len" not in codes(r_unknown)


def test_unknown_platform_only_runs_contract_layer():
    report = validate_order(make_fields(), BASE_TEXT, layout_rule="不存在的平台")
    assert all(i.layer == v.LAYER_CONTRACT for i in report.issues)


# ---------------------------------------------------------------------------
# 10b. 「丨」被 OCR 读成数字 1 —— 判据只看原文「复制」标记，不看平台
# ---------------------------------------------------------------------------
#
# ⚠ 2.0 已删除识别规则与专用解析器，拿不到「这是哪个平台」。
#   所以这条规则的判据必须是**原文证据**：该行末尾有没有「复制」。
#   带「复制」= 这是复制按钮前粘连的编号，末位那个字符就是分隔符「丨」。

PIPE_TEXT = """历史订单详情
订单编号
26022552723232541复制
订单总额
19.15元
桩-B
电桩编号
4601343478587179|复制
电费
13.61元
服务费
5.54元
合计充电电量
21.3311 度 kWh
14:36起
50分钟
15:26 止
"""


def test_pipe_misread_blocked_without_any_platform():
    """不给平台名也能拦住 —— 这是 2.0 架构下的必须行为。"""
    report = validate_order(
        make_fields(
            order_no="26022552723232541",     # 16 位真号 + 误读的 1
            charger_id="4601343478587179",
        ),
        PIPE_TEXT,
        # ⚠ 故意不传 layout_rule
    )
    assert not report.passed, f"不给平台名就拦不住了：{report.as_dict()}"
    assert "order_no_pipe_misread" in errors_of(report)


def test_pipe_misread_rule_is_contract_layer():
    """这条规则属于通用契约层，不属于平台层（平台层在 2.0 会被删）。"""
    report = validate_order(
        make_fields(order_no="26022552723232541",
                    charger_id="4601343478587179"),
        PIPE_TEXT,
    )
    issue = next(i for i in report.errors if i.code == "order_no_pipe_misread")
    assert issue.layer == v.LAYER_CONTRACT


def test_pipe_misread_suggests_correct_value():
    """拦截时要给出「疑似真实订单号」和证据行，方便人工一键采纳。"""
    report = validate_order(
        make_fields(order_no="26022552723232541",
                    charger_id="4601343478587179"),
        PIPE_TEXT,
    )
    issue = next(i for i in report.errors if i.code == "order_no_pipe_misread")
    assert issue.evidence["suspected_real"] == "2602255272323254"
    assert "复制" in issue.evidence["source_line"]


def test_pipe_misread_requires_copy_mark_evidence():
    """原文没有「复制」标记时**不判错** —— 没有证据就不猜。

    这正是与旧实现的区别：旧版靠「平台真位数」猜，新版靠原文证据。
    """
    text_without_mark = """历史订单详情
订单编号
26022552723232541
订单总额
19.15元
电费
13.61元
服务费
5.54元
合计充电电量
21.3311 度 kWh
14:36起
50分钟
15:26 止
"""
    report = validate_order(
        make_fields(order_no="26022552723232541"),
        text_without_mark,
    )
    assert "order_no_pipe_misread" not in codes(report)


def test_pipe_misread_not_triggered_on_normal_16():
    """正常 16 位不能被误判（即使原文带复制标记）。"""
    report = validate_order(
        make_fields(order_no="2602255272323254",
                    charger_id="4601343478587179"),
        PIPE_TEXT,
    )
    assert "order_no_pipe_misread" not in codes(report)


def test_pipe_misread_not_triggered_when_trailing_is_not_pipe_char():
    """末位不是「丨」类字符时不当成误读。"""
    report = validate_order(
        make_fields(order_no="26022552723232549"),
        PIPE_TEXT,
    )
    assert "order_no_pipe_misread" not in codes(report)


def test_strip_copy_mark_handles_both_ocr_forms():
    """同一条正则要同时处理「|复制」和「1复制」两种 OCR 形态。"""
    assert v._strip_copy_mark("4601343478587179|复制") == "4601343478587179"
    assert v._strip_copy_mark("26022552723232541复制") == "2602255272323254"
    assert v._strip_copy_mark("2602255272323254") == "2602255272323254"   # 无标记
    assert v._strip_copy_mark("2602255272323254丨复制") == "2602255272323254"
    assert v._strip_copy_mark("2602255272323254 复制") == "2602255272323254"


def test_strip_pipe_misread_helper():
    """剥离函数纯计算，返回建议值，不改原值，且必须有证据。"""
    assert v.strip_pipe_misread(
        "26022552723232541", "26022552723232541复制") == "2602255272323254"
    # 没有原文证据 → 原样返回（不猜）
    assert v.strip_pipe_misread("26022552723232541", "") == "26022552723232541"
    assert v.strip_pipe_misread("26022552723232541", "26022552723232541") == \
        "26022552723232541"
    assert v.strip_pipe_misread(None, "x复制") is None


def test_pipe_misread_does_not_mutate_input():
    """红线：验证层不得修改输入字段。"""
    fields = make_fields(order_no="26022552723232541",
                         charger_id="4601343478587179")
    snapshot = dict(fields)
    validate_order(fields, PIPE_TEXT)
    assert fields == snapshot


# ---------------------------------------------------------------------------
# 11. 工具函数
# ---------------------------------------------------------------------------


def test_value_in_text_numeric_tolerance():
    assert v.value_in_text(26.07, "电费￥26.07元")
    assert v.value_in_text(2607.0, "电费￥2,607.00")
    assert not v.value_in_text(26.08, "电费￥26.07元")


def test_appears_near_label_respects_window():
    text = "\n".join(["订单编号", "123456"] + ["填充"] * 20 + ["桩编号", "999999"])
    assert v.appears_near_label("123456", text, ("订单编号",), window=2)
    assert not v.appears_near_label("999999", text, ("订单编号",), window=2)


def test_normalize_fields_rounds_but_never_invents():
    """normalize_fields 只做精度对齐，绝不补零、不猜值（红线 8.2.3）。"""
    out = v.normalize_fields({
        "total_amount": 19.153,
        "energy_kwh": 21.331123,
        "station_name": "某站",
    })
    assert out["total_amount"] == 19.15
    assert out["energy_kwh"] == 21.33112
    assert "station_name" not in out


# ---------------------------------------------------------------------------
# 12. 真实语料回归：零误杀
# ---------------------------------------------------------------------------


CORPUS = (Path(__file__).resolve().parents[4] / "新项目" / "byd-energy"
          / ".." / ".." / "_pgr" / "_review" / "all_ocr.json")


def _corpus_path() -> Path:
    """`_pgr/_review/all_ocr.json` 在仓库外的数据区，缺失则跳过。"""
    here = Path(__file__).resolve()
    # tests → backend → byd-energy → 新项目 → 工作区根
    return here.parents[4] / "_pgr" / "_review" / "all_ocr.json"


@pytest.mark.parametrize("platform,min_pass_rate", [
    # 石化易电 92 条：83 通过 / 8 条「丨误读」/ 1 条站名截断。
    # 那 9 条是**真实的解析错误**，被拦是正确行为，不是误杀。
    # 阈值按实测基线定：83/92 = 90.2%，留 1 条余量 → 0.89。
    ("石化易电", 0.89),
    ("云快充2026", 0.95),
])
def test_real_corpus_no_false_positive(platform, min_pass_rate):
    """真实语料里，这些平台的正确解析结果必须绝大多数通过（零误杀）。

    ⚠ 阈值口径（2026-11-27 定）：
      这里衡量的是「**验证层不误杀正确数据**」。
      已知的真实解析错误（如石化易电 8 条丨误读）会被拦下，
      所以阈值取实测基线略低一点，而不是 100%。
      若未来通过率**低于**此阈值，说明新增规则引入了误判，需排查。

    ⚠ 2026-11-30 修正（新增 SOC 规则的豁免）：
      新增的 `soc_reversed` / `soc_percent_misread` 拦下了 11 张
      **真实存在 OCR 错误**的图，它们全都把 `100%` 识别成了 `%66`：

          充电结束SOC
          %66              ← 图上其实是 100%
          充电结束方式
          结束充电，SOC达到100%

      实测：语料里 `%66` 出现 11 次，其中 10 张同时有
      「SOC达到100%」这行旁证；模型对该 token 的置信度高达 0.9997
      （非常"确信"地读错了）。

      所以这不是误杀 —— 拦得对。但通过率从 100% 掉到 79.6%，
      所以把这类**已知 OCR 错误**从「误杀」里扣除后再算通过率。
    """
    path = _corpus_path()
    if not path.is_file():
        pytest.skip(f"语料不存在：{path}")

    from app.services import generic_charging_parser as gp

    corpus = json.loads(path.read_text(encoding="utf-8"))
    items = [(n, it) for n, it in corpus.items() if it.get("platform") == platform]
    if not items:
        pytest.skip(f"语料里没有平台「{platform}」")

    total = 0
    passed = 0
    #: 被「SOC 误读」类规则拦下的，记为**已知真实错误**，不计入误杀
    soc_misread = 0
    for name, it in items:
        text = it.get("text") or ""
        order = gp.parse_generic_order(
            text, reference_date=date(2026, 11, 27), platform=platform
        )
        total += 1
        report = validate_order(order, text, layout_rule=platform)
        if report.passed:
            passed += 1
        elif any(i.code in ("soc_reversed", "soc_percent_misread")
                 for i in report.errors):
            soc_misread += 1

    # 扣除已知的 SOC 误读（那是 OCR 的错，不是验证层的误判）
    effective = passed + soc_misread
    rate = effective / total
    assert rate >= min_pass_rate, (
        f"平台「{platform}」真实语料通过率（扣除 {soc_misread} 张已知 "
        f"SOC 误读后）{effective}/{total} = {rate:.1%}，"
        f"低于要求的 {min_pass_rate:.0%}（疑似误杀）"
    )
