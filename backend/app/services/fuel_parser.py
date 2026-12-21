"""加油机照片解析器。

输入：`ocr_engine.recognize_path()` 返回的 OCR 行（`{text, score, box}`）。
输出：`ParsedFuel`——只含照片上**真的读到**的字段，读不到就留 None。

业务规则（F-01 / F-04 / F-06 / F-08）由用户逐条确认过口径，权威出处就是本模块下面的清单
和 `services/fuel_ingest.py`；人工读图真值与引擎成绩基线见单元测试。
--------------------------------------------------
* **F-01** 机显金额是**优惠前**挂牌金额 → 写 `amount`，不是实付。
* **F-04** 三个中文标签「金额 / 油量 / 单价」识别极准（实测 21/21），
  是以它们为锚点定位右侧数字的唯一依据。
* **F-06** 只写 4 个字段：`amount` / `volume_liters` / `fuel_grade` / `fuel_date`。
  `paid_amount` 恒为 NULL（机显不出实付，**绝不推算**）；
  `unit_price` 不取机显牌价，由 `services.fuel_pricing` 按 M-08 反算。
* **F-08** 闸门：三行数字都要读到；`金额 ≈ 单价 × 油量`，
  容差 `0.005 × 油量 + 0.02`（固定 ±0.02 实测会 6/7 误报）；
  标号读不到可以入库（留 NULL），读到了就必须 ∈ {92,95,98}。

⚠ 引擎能力边界（`.m2ocr/out/最终技术选型建议.md`）
-------------------------------------------------
项目当前装的是 RapidOCR，三行数字的识别率只有 4/21；
PaddleOCR 能到 20/21，但尚未进镜像。所以本模块的定位是：
**能读全且自校验通过 → 自动入库；任何一项不达标 → 转人工复核**，
绝不降低门槛去凑一个「能入库」的结果（宁可让人看一眼，绝不写错）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation

#: 三行标签（照片上固定自上而下：金额 → 油量 → 单价）
LABEL_AMOUNT = "金额"
LABEL_VOLUME = "油量"
LABEL_PRICE = "单价"
LABELS: tuple[str, ...] = (LABEL_AMOUNT, LABEL_VOLUME, LABEL_PRICE)

#: 单位词（用于确定数字区的右边界，实测 F-09「已验证有效」）
UNIT_WORDS: tuple[str, ...] = ("元/升", "元／升", "元升", "元", "升")

#: 合法的油品标号（规则 F-08 ③：读到了就必须在这个集合里）
VALID_GRADES: frozenset[str] = frozenset({"92", "95", "98"})

_NUM_RE = re.compile(r"\d+(?:[.,']\d+)*")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _to_decimal(value) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


@dataclass
class ParsedFuel:
    """一张加油机照片的解析结果。"""

    #: 加油机显示金额（元，优惠前）
    amount: float | None = None
    #: 加油升数（L）
    volume_liters: float | None = None
    #: 机显单价（元/L，**牌价，只用于自校验，绝不写库**）
    displayed_unit_price: float | None = None
    #: 油品标号 92 / 95 / 98
    fuel_grade: str | None = None
    #: 加油时间（来自照片 EXIF / 文件名，不在本模块内取）
    fuel_date: datetime | None = None

    #: 未能读到的字段（中文名），写通知用
    missing: list[str] = field(default_factory=list)
    #: 自校验告警：非空即表示「不可自动入库」
    warnings: list[str] = field(default_factory=list)
    #: 各字段来源框（可追溯，任务书要求）
    source_boxes: dict[str, list[float]] = field(default_factory=dict)
    #: 原始 OCR 文本（写入 fuel_orders.ocr_data）
    raw_text: str = ""

    @property
    def ready(self) -> bool:
        """是否满足「自动入库」闸门（规则 F-08）。"""
        return not self.missing and not self.warnings

    def as_dict(self) -> dict:
        return {
            "amount": self.amount,
            "volume_liters": self.volume_liters,
            "displayed_unit_price": self.displayed_unit_price,
            "fuel_grade": self.fuel_grade,
            "fuel_date": self.fuel_date.isoformat() if self.fuel_date else None,
            "missing": self.missing,
            "warnings": self.warnings,
            "source_boxes": self.source_boxes,
            "ready": self.ready,
        }


# ---------------------------------------------------------------------------
# 锚点定位
# ---------------------------------------------------------------------------


def _cy(line: dict) -> float:
    if "cy" in line:
        return float(line["cy"])
    return (float(line["y0"]) + float(line["y1"])) / 2


def _cx(line: dict) -> float:
    if "cx" in line:
        return float(line["cx"])
    return (float(line["x0"]) + float(line["x1"])) / 2


def _height(line: dict) -> float:
    return max(1.0, float(line["y1"]) - float(line["y0"]))


def _pick_anchor(lines: list[dict], key: str) -> dict | None:
    """在 OCR 行里找某个标签的锚点框。

    同一张图上可能有**多处**含该词的行（贴纸、说明文字、广告屏），
    优先选「三行簇」里的那个——即与另外两个标签 y 最近的那个（F-04）。
    """
    candidates = [ln for ln in lines if key in (ln.get("text") or "")]
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]

    others: list[float] = []
    for other in LABELS:
        if other == key:
            continue
        others += [_cy(ln) for ln in lines if other in (ln.get("text") or "")]
    if not others:
        return max(candidates, key=lambda ln: float(ln.get("score") or 0))

    def cost(line: dict) -> float:
        return min(abs(_cy(line) - y) for y in others) - 0.5 * float(line.get("score") or 0)

    return min(candidates, key=cost)


def _number_of(line: dict) -> str | None:
    """从一行文本里取数字串（允许尾部带单位词）。"""
    text = (line.get("text") or "").strip()
    if not text:
        return None
    for unit in UNIT_WORDS:
        if text.endswith(unit):
            text = text[: -len(unit)].strip()
            break
    if not text or _CJK_RE.search(text):
        return None
    if not all(ch.isdigit() or ch in ".,'" for ch in text):
        return None
    found = _NUM_RE.search(text.replace("，", ".").replace("。", "."))
    return found.group(0) if found else None


def _resolve_rows(lines: list[dict]) -> tuple[dict[str, str], dict[str, list[float]]]:
    """把 OCR 行还原成「金额 / 油量 / 单价 → 数字串」。

    做法：以三个标签为锚点建 y 窗口，把右侧、单位词左边的纯数字行
    按 y 排序后与标签行**单调对齐**（不允许交叉）。
    单调对齐是关键修正——三行标签的 y 间距只有 1~1.5 倍标签高，
    各行独立贪心匹配必然出现「后一行抢走前一行的数字」。
    """
    anchors = {name: _pick_anchor(lines, name) for name in LABELS}
    known = {name: a for name, a in anchors.items() if a is not None}

    units = [ln for ln in lines if (ln.get("text") or "").strip() in UNIT_WORDS]
    unit_left = min((float(ln["x0"]) for ln in units), default=None)
    # 数字区左界：已知标签的最大右缘（一个标签都没有时退化为 0）
    left_bound = max((float(a["x1"]) for a in known.values()), default=0.0)

    numbers: list[tuple[dict, str]] = []
    for line in lines:
        digits = _number_of(line)
        if not digits:
            continue
        if known:
            width = float(line["x1"]) - float(line["x0"])
            if float(line["x0"]) < left_bound - 0.5 * width:
                continue
        if unit_left is not None and float(line["x0"]) >= unit_left:
            continue
        # 位数下限：金额/油量至少 4 位（100.00 / 13.56），单价 3 位（7.38）
        if len(digits.replace(".", "")) < 3:
            continue
        numbers.append((line, digits))

    resolved: dict[str, str] = {}
    boxes: dict[str, list[float]] = {}

    if known:
        order = [name for name in LABELS if name in known]
        ordered_numbers = sorted(numbers, key=lambda item: _cy(item[0]))
        cursor = 0
        for name in order:
            anchor = known[name]
            height = _height(anchor)
            center = _cy(anchor)
            low, high = center - 1.1 * height, center + 1.1 * height
            for index in range(cursor, len(ordered_numbers)):
                line, digits = ordered_numbers[index]
                y = _cy(line)
                if y < low:
                    continue
                if y > high:
                    break
                resolved[name] = digits
                boxes[name] = [
                    float(line["x0"]), float(line["y0"]),
                    float(line["x1"]), float(line["y1"]),
                ]
                cursor = index + 1
                break

    # 兜底：有标签却在该窗口没找到数字时，按「上下相邻标签」之间取
    missing_rows = [name for name in LABELS if name not in resolved]
    if missing_rows:
        taken = set(resolved.values())
        rest = sorted(
            [(line, digits) for line, digits in numbers if digits not in taken],
            key=lambda item: _cy(item[0]),
        )
        anchor_y = {name: _cy(known[name]) for name in known}
        for name in missing_rows:
            index = LABELS.index(name)
            low = anchor_y.get(LABELS[index - 1]) if index > 0 else None
            high = anchor_y.get(LABELS[index + 1]) if index < len(LABELS) - 1 else None
            for line, digits in rest:
                y = _cy(line)
                if low is not None and y < low:
                    continue
                if high is not None and y > high:
                    continue
                resolved[name] = digits
                boxes[name] = [
                    float(line["x0"]), float(line["y0"]),
                    float(line["x1"]), float(line["y1"]),
                ]
                rest = [item for item in rest if item[1] != digits]
                break

    return resolved, boxes


def _pick_grade(lines: list[dict]) -> tuple[str | None, list[float] | None]:
    """取油品标号：纯 2 位数字且 ∈ {92,95,98}，多个取**面积最大**的（标号牌最大）。"""
    candidates = [
        ln for ln in lines
        if (ln.get("text") or "").strip() in VALID_GRADES
    ]
    if not candidates:
        return None, None
    best = max(
        candidates,
        key=lambda ln: (float(ln["x1"]) - float(ln["x0"])) * (float(ln["y1"]) - float(ln["y0"])),
    )
    box = [float(best["x0"]), float(best["y0"]), float(best["x1"]), float(best["y1"])]
    return (best["text"] or "").strip(), box


# ---------------------------------------------------------------------------
# 业务校验（规则 F-08 ②③）
# ---------------------------------------------------------------------------


def _check_consistency(amount: Decimal, volume: Decimal, price: Decimal) -> list[str]:
    """三项数字互相印证。

    容差必须是 `0.005 × 油量 + 0.02`：机显单价只显示 2 位小数，
    真实单价有第 3 位（如 7.38 实为 7.3746），固定 ±0.02 实测 6/7 会误报。
    """
    warnings: list[str] = []
    calculated = price * volume
    tolerance = Decimal("0.005") * volume + Decimal("0.02")
    diff = abs(calculated - amount)
    if diff > tolerance:
        warnings.append(
            f"金额校验失败：单价 {price} × 油量 {volume} = "
            f"{calculated.quantize(Decimal('0.01'))}，与机显金额 {amount} 相差 "
            f"{diff.quantize(Decimal('0.001'))}，超出容差 "
            f"{tolerance.quantize(Decimal('0.001'))}。"
        )
    return warnings


def _decimal_places(value: Decimal) -> int:
    exponent = value.as_tuple().exponent
    return -exponent if isinstance(exponent, int) and exponent < 0 else 0


def parse_fuel_photo(lines: list[dict], *, fuel_date: datetime | None = None) -> ParsedFuel:
    """解析一张加油机照片的 OCR 行。

    Args:
        lines: `[{text, score, box}]` 或带 `x0/y0/x1/y1` 的扁平行（`ocr_engine` 两种都有）。
        fuel_date: 已由 EXIF / 文件名推出的加油时间（本模块不自己取）。

    Returns:
        ParsedFuel（`ready` 为 True 才可自动入库）。
    """
    result = ParsedFuel(fuel_date=fuel_date)
    result.raw_text = "\n".join((ln.get("text") or "") for ln in lines)

    rows, boxes = _resolve_rows(lines)
    # 来源框的键统一用**业务字段名**（不是照片上的中文标签），
    # 这样前端 / 接口拿到就能直接和表单字段对上。
    box_key = {
        LABEL_AMOUNT: "amount",
        LABEL_VOLUME: "volume_liters",
        LABEL_PRICE: "displayed_unit_price",
    }
    result.source_boxes = {
        box_key[key]: box for key, box in boxes.items() if key in box_key
    }

    labels = {
        "amount": LABEL_AMOUNT,
        "volume_liters": LABEL_VOLUME,
        "displayed_unit_price": LABEL_PRICE,
    }
    #: 各字段的合法小数位区间（含上下限）。
    #:
    #: 为什么油量是**恰好 2 位**（而不是 1~3 位）：加油机油量固定显示两位小数，
    #: 这是机显的物理分辨率（0.01 L）；人工读图答案也全部是两位。而"位数可疑"正是最危险的一类误读——
    #: 实测 `IMG_20260119` 把 `13.91` 读成 `13.9`，置信度 1.000，
    #: 且 `7.19 × 13.9 = 99.94` 与金额只差 0.06，金额自校验**查不出来**
    #: （正常读数 `7.38 × 13.56 = 100.07` 的差反而更大）。
    #: 所以只能靠"位数"这一条独立规则把它拦下来转人工（Q7「位数可疑必须人工」）。
    decimals = {
        "amount": (0, 2),
        "volume_liters": (2, 2),
        "displayed_unit_price": (2, 3),
    }
    raw_values: dict[str, Decimal] = {}
    for key, label in labels.items():
        digits = rows.get(label)
        if not digits:
            result.missing.append(label)
            continue
        value = _to_decimal(digits)
        if value is None:
            result.missing.append(label)
            continue
        raw_values[key] = value
        allowed = decimals[key]
        places = _decimal_places(value)
        if not (allowed[0] <= places <= allowed[1]):
            if allowed[0] == allowed[1]:
                expect = f"应为 {allowed[0]} 位"
            else:
                expect = f"应为 {allowed[0]}~{allowed[1]} 位"
            result.warnings.append(
                f"{label}小数位可疑：读到 {digits}（{expect}），可能漏读或蹿位，需人工核对。"
            )

    if "amount" in raw_values:
        result.amount = float(raw_values["amount"])
    if "volume_liters" in raw_values:
        result.volume_liters = float(raw_values["volume_liters"])
    if "displayed_unit_price" in raw_values:
        result.displayed_unit_price = float(raw_values["displayed_unit_price"])

    grade, grade_box = _pick_grade(lines)
    if grade:
        result.fuel_grade = grade
        result.source_boxes["fuel_grade"] = grade_box

    if all(key in raw_values for key in ("amount", "volume_liters", "displayed_unit_price")):
        result.warnings.extend(
            _check_consistency(
                raw_values["amount"],
                raw_values["volume_liters"],
                raw_values["displayed_unit_price"],
            )
        )
    if result.fuel_grade is None:
        # 标号读不到**不算缺失**（规则 F-06：留 NULL，不猜）；
        # 第 6 张样片本身就是无标号牌的异形机。
        result.source_boxes.pop("fuel_grade", None)

    return result


__all__ = [
    "LABELS",
    "VALID_GRADES",
    "ParsedFuel",
    "parse_fuel_photo",
]
