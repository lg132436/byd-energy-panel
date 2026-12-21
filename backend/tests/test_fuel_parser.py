"""加油机照片解析器测试。

测试使用人工读图真值与 RapidOCR 原始识别输出，验证解析器：
* 读全时能正常解析；读不准时转人工，不猜测入库的值；
* 油量位数可疑、缺时间、金额自校验不通过等情况不会写脏数据。
"""

from datetime import datetime

import pytest

from app.services import fuel_parser
from app.services.fuel_parser import parse_fuel_photo


def line(text, x0, y0, x1, y1, score=0.99):
    return {
        "text": text, "score": score, "box": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
        "x0": x0, "y0": y0, "x1": x1, "y1": y1, "cx": (x0 + x1) / 2, "cy": (y0 + y1) / 2,
    }


def make_lines(*, grade="95", amount=None, volume=None, price=None, extra=()):
    """按真实版式造三行（标签在左、数字在右、单位词在最右）。

    版式依据 F-04 实测：三行固定自上而下 金额 → 油量 → 单价，
    单位词（元升 / 元／升）在数字右侧。
    """
    lines = []
    if grade:
        lines.append(line(grade, 880, 460, 1674, 1116, score=1.0))
    y = 1300
    for label, digits in (("金额", amount), ("油量", volume), ("单价", price)):
        lines.append(line(label, 633, y, 825, y + 150))
        if digits is not None:
            lines.append(line(digits, 988, y + 20, 1505, y + 220))
        y += 250
    # 单位词：夹在数字右边、且必须能被过滤掉，不能被当成数字行
    lines.append(line("元升", 1521, 1399, 1630, 1440))
    lines.append(line("元／升", 1540, 1900, 1700, 1950))
    lines.extend(line(t, 2000, 200, 2400, 260) for t in extra)
    return lines


# ---------------------------------------------------------------------------
# 正常读数：三行齐全且自洽 → 可自动入库
# ---------------------------------------------------------------------------

def test_parse_clean_photo_is_ready():
    lines = make_lines(grade="95", amount="100.00", volume="13.56", price="7.38")
    result = parse_fuel_photo(lines)

    assert result.amount == 100.0
    assert result.volume_liters == 13.56
    assert result.displayed_unit_price == 7.38
    assert result.fuel_grade == "95"
    assert result.missing == []
    assert result.warnings == []
    assert result.ready is True


def test_parse_records_source_boxes():
    """每个字段都要留下来源框（任务书要求可追溯）。"""
    lines = make_lines(amount="400.00", volume="47.23", price="8.47", grade="92")
    result = parse_fuel_photo(lines)

    assert set(result.source_boxes) >= {"amount", "volume_liters", "fuel_grade"}
    for name, box in result.source_boxes.items():
        assert len(box) == 4, f"{name} 的来源框格式不对：{box}"


def test_grade_without_nameplate_is_allowed():
    """没有标号牌的异形机（第 6 张样片）：标号留空**不算缺失**，不猜。"""
    lines = make_lines(grade=None, amount="200.00", volume="35.15", price="5.69")
    result = parse_fuel_photo(lines)

    assert result.fuel_grade is None
    assert "油品标号" not in result.missing
    assert result.ready is True


def test_grade_outside_valid_set_is_ignored():
    """标号不在 {92,95,98} 时不得当成标号（宁可留空）。"""
    lines = make_lines(grade="98", amount="100.00", volume="13.56", price="7.38")
    result = parse_fuel_photo(lines)
    assert result.fuel_grade == "98"

    lines = make_lines(grade="90", amount="100.00", volume="13.56", price="7.38")
    assert parse_fuel_photo(lines).fuel_grade is None


# ---------------------------------------------------------------------------
# 闸门 ①：三行缺任何一行 → 不可入库
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("missing_field", ["amount", "volume", "price"])
def test_missing_row_blocks_auto_ingest(missing_field):
    kwargs = {"amount": "100.00", "volume": "13.56", "price": "7.38"}
    kwargs[missing_field] = None
    result = parse_fuel_photo(make_lines(**kwargs))

    assert result.ready is False
    label = {"amount": "金额", "volume": "油量", "price": "单价"}[missing_field]
    assert label in result.missing


# ---------------------------------------------------------------------------
# 闸门 ②：金额 ≈ 单价 × 油量（容差 0.005×油量 + 0.02）
# ---------------------------------------------------------------------------

def test_amount_consistency_failure_blocks_ingest():
    """金额与「单价×油量」差太多 → 说明某个数字读错了，转人工。"""
    # 100.00 vs 7.38×13.56 = 100.07 → 差 0.07，容差 0.088 → 通过
    ok = parse_fuel_photo(make_lines(amount="100.00", volume="13.56", price="7.38"))
    assert ok.ready is True

    # 200.00 vs 7.38×13.56 = 100.07 → 差 99.9，远超容差 → 拦截
    bad = parse_fuel_photo(make_lines(amount="200.00", volume="13.56", price="7.38"))
    assert bad.ready is False
    assert any("金额校验失败" in w for w in bad.warnings)


def test_tolerance_scales_with_volume():
    """容差必须随油量放大：固定 ±0.02 会把 6/7 张正常照片误判为失败。"""
    # 400.00 vs 8.47×47.23 = 400.04 → 差 0.04
    # 固定 ±0.02 会误报；正确容差 0.005×47.23+0.02 = 0.256 → 通过
    result = parse_fuel_photo(make_lines(amount="400.00", volume="47.23", price="8.47"))
    assert result.ready is True, f"容差算错了：{result.warnings}"


# ---------------------------------------------------------------------------
# 闸门 ③：小数位可疑 → 转人工（这是金额校验查不出来的那一类错误）
# ---------------------------------------------------------------------------

def test_volume_with_one_decimal_is_flagged():
    """实测 `IMG_20260119` 把 `13.91` 读成 `13.9`，置信度 1.000。

    `7.19 × 13.9 = 99.94`，与金额 100.00 只差 0.06 —— 金额校验**查不出来**。
    只能靠「油量必须两位小数」这条独立规则把它拦下来（Q7：位数可疑必须人工）。
    """
    result = parse_fuel_photo(make_lines(amount="100.00", volume="13.9", price="7.19"))

    assert result.ready is False
    assert any("油量小数位可疑" in w for w in result.warnings)


def test_amount_three_decimals_is_flagged():
    result = parse_fuel_photo(make_lines(amount="100.007", volume="13.56", price="7.38"))
    assert result.ready is False
    assert any("金额小数位可疑" in w for w in result.warnings)


# ---------------------------------------------------------------------------
# 真实 OCR 输出回归（用项目里实测的原始结果，不用造的数据）
# ---------------------------------------------------------------------------

#: 人工读图真值
TRUTH = {
    "IMG_20251125_112421.jpg": ("95", 100.00, 13.56, 7.38),
    "IMG_20251202_000000.jpg": ("95", 200.00, 27.11, 7.38),
    "IMG_20260119_000000.jpg": ("95", 100.00, 13.91, 7.19),
    "IMG_20260201_000000.jpg": ("95", 100.00, 13.78, 7.26),
    "IMG_20260309_000000.jpg": ("95", 100.00, 12.23, 8.18),
    "IMG_20260602_000000.jpg": (None, 200.00, 35.15, 5.69),
    "mmexport1777623279720.jpg": ("92", 400.00, 47.23, 8.47),
}

RAW_DIR = ".."


def _load_raw(name):
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / ".m2ocr" / "out" / name
    if not path.is_file():
        pytest.skip(f"缺少历史 OCR 基线数据：{path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    return {k: v.get("lines") or [] for k, v in data.items()}


def test_paddle_baseline_auto_ingests_6_of_7():
    """PaddleOCR 级别的输出：6/7 可自动入库，唯一失败的是位数可疑那张。

    这条断言是**验收基线**：将来换引擎 / 调参后如果掉到 6 以下，
    说明自动入库能力退化了（用户会立刻感受到「怎么又要手工填」）。
    """
    raw = _load_raw("paddleocr_raw.json")

    auto, reviewed = [], []
    for file_name, (grade, amount, volume, price) in TRUTH.items():
        result = parse_fuel_photo(raw[file_name])
        if result.ready:
            auto.append(file_name)
            assert result.amount == amount, f"{file_name} 金额读错"
            assert result.volume_liters == volume, f"{file_name} 油量读错"
            assert result.displayed_unit_price == price, f"{file_name} 单价读错"
            assert result.fuel_grade == grade, f"{file_name} 标号读错"
        else:
            reviewed.append(file_name)

    assert len(auto) == 6, f"可自动入库数量不对：{auto}"
    assert reviewed == ["IMG_20260119_000000.jpg"], f"转人工的应是位数可疑那张：{reviewed}"


def test_rapidocr_baseline_rejects_everything():
    """RapidOCR 级别的差输出：**一张都不能自动入库**（绝不写脏数据）。

    项目当前镜像里装的就是 RapidOCR（三行数字只有 4/21 正确）。
    这条测试确认：在引擎升级到 PaddleOCR 之前，
    目录监控对加油机照片只会产出「待人工核对」的通知，
    不会有任何一条错误的加油记录被悄悄写进账本。
    """
    raw = _load_raw("rapidocr_raw.json")

    for file_name in TRUTH:
        result = parse_fuel_photo(raw[file_name])
        assert result.ready is False, (
            f"{file_name} 在 RapidOCR 输出下竟然通过了闸门，可能误判：{result.as_dict()}"
        )
