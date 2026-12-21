"""本地验证层：拦 AI 幻觉 + 校验精度 + 业务勾稽。

设计依据
========

交接文档 6.2「本地验证层」+ `_pgr/校验规则从哪来-核查与纠错.md`（下简称「纠错文档」）。

**纠错文档的核心结论**：规则分两层，只有第一层跨平台通用。

  第一层「通用契约」（本模块 `LAYER_CONTRACT`）—— 忠实于 DDL 与业务约束，跨平台成立：
    * 字段精度（金额 2 位、电量 5 位、SOC 2 位）
    * 核心字段必填（对齐 `charging_ingest_rules.CORE_FIELDS`）
    * 金额必须能在 OCR 原文里按数值复现（拦凭空编造）
    * 业务勾稽：电费 + 服务费 − 抵扣 = 实付（容差 0.02，仅告警）
    * `paid_amount` 永不写入（红线 M-08）

  第二层「平台格式」（本模块 `LAYER_PLATFORM`）—— 必须按 `layout_rule` 隔离：
    * 订单号位数
    * 桩号与订单号是否允许同前缀（E充电允许！见「坑 1」）
    * 站名形态

  纠错文档明确警告：**第二层不要凭「看一眼」为每个平台写死配置**，
  只有实测样本 ≥ 10 条的平台才启用平台规则，其余走通用契约。

关键坑位（全部有实测依据）
==========================

1. **桩号当订单号**（交接文档坑 1，最危险）
   `order_no == charger_id` 必须判错；但 E充电的 `order_no[:16] == charger_id`
   是**正常的**（图里本来就相同），所以只能比「完全相同」，不能比前缀。

2. **单价当电费**（坑 4）
   含「元/度」「元/kWh」「元每度」的金额不是费用，是单价。

3. **验证「来源标签附近」而不是「原文里有没有」**（6.2 关键）
   桩号也在原文里，光查子串拦不住错位。必须查「值是否出现在对应标签附近」。

4. **勾稽只告警，绝不自动改值**（红线 8.2.5）

用法
====

    from app.services.ocr_validation import validate_order, Severity

    report = validate_order(fields, ocr_text, layout_rule="石化易电")
    if not report.passed:      # 有 error 级问题
        ...                    # 转人工修正
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable

# ---------------------------------------------------------------------------
# 严重级别
# ---------------------------------------------------------------------------

#: 致命：必须拦下，不许入库（幻觉、精度违规、红线违反）
ERROR = "error"
#: 告警：只记录，不改值，允许入库（勾稽差异、站名形态可疑）
WARNING = "warning"
#: 提示：信息性，用于人工复核时参考
INFO = "info"

_SEVERITY_ORDER = {ERROR: 0, WARNING: 1, INFO: 2}

# ---------------------------------------------------------------------------
# 规则分层
# ---------------------------------------------------------------------------

#: 第一层：通用契约（跨平台成立，来自 DDL 与业务约束）
LAYER_CONTRACT = "contract"
#: 第二层：平台格式（按 layout_rule 隔离）
LAYER_PLATFORM = "platform"

#: 字段精度契约，直接对齐 `models.py` 的 DDL。
#: 纠错文档「来源 1：DDL 约束是最硬的」——这类规则永不过时。
#:
#: ⚠ 与交接文档 8.1 的出入（已核对 `models.py` 源码，以源码为准）：
#:   · `unit_price` 是 `PRICE_5 = Numeric(16,5)`，即 **5 位**，不是 4 位。
#:     注释写明「用户 2026-11-14 定：入库是几位就几位，但总限制 5 位」，
#:     原 Numeric(12,4) 会悄悄截断「实付÷升数」这类除不尽的值。
#:   · `energy_kwh` 是 `ENERGY_3 = Numeric(16,5)`，5 位（交接文档写的是 5 位，一致）。
FIELD_PRECISION: dict[str, int] = {
    "total_amount": 2,        # MONEY_2  = Numeric(12,2)
    "electricity_fee": 2,     # MONEY_2
    "service_fee": 2,         # MONEY_2
    "paid_amount": 2,         # MONEY_2
    "unit_price": 5,          # PRICE_5  = Numeric(16,5)  ← 不是 4 位
    "energy_kwh": 5,          # ENERGY_3 = Numeric(16,5)
    "duration_minutes": 2,    # Numeric(12,2)
    "start_soc": 2,           # SOC_2    = Numeric(6,2)
    "end_soc": 2,             # SOC_2
    "soc_delta": 2,           # SOC_2
}

#: 核心字段（与 `charging_ingest_rules.CORE_FIELDS` 保持一致：
#: 2026-11-17 起 `duration_minutes` 已升级为核心字段，共 4 项）
CORE_FIELDS: tuple[str, ...] = (
    "charge_date",
    "total_amount",
    "energy_kwh",
    "duration_minutes",
)

#: 勾稽容差（交接文档 6.1 / 6.2：|总额 − (电费+服务费)| ≤ 0.02）
RECONCILE_TOLERANCE = 0.02

#: 金额在原文里按数值比对时的容差（6.2 表：容差 0.005）
AMOUNT_TEXT_TOLERANCE = 0.005

#: `total_amount` 的合法来源标签（交接文档 6.1「取抵扣前」）
TOTAL_ALIASES: tuple[str, ...] = (
    "订单总额", "订单总金额", "应付金额", "总金额", "充电费用",
)

#: 明确禁止用作 `total_amount` 的标签（那是 paid，且 paid 永远留空）
PAID_ALIASES: tuple[str, ...] = (
    "实付金额", "实际支付", "实付",
)

#: 订单号来源标签（验证层用来判断"值是否出现在正确标签附近"）
ORDER_NO_LABELS: tuple[str, ...] = ("订单编号", "充电单号", "订单号")

#: 桩号来源标签
CHARGER_LABELS: tuple[str, ...] = ("桩编号", "电桩编号", "充电桩编号", "桩号")

#: 站名来源标签
STATION_LABELS: tuple[str, ...] = ("充电站", "充电站名称", "场站名称")

#: 「元/度」这类单价单位，出现即说明不是费用（坑 4）
_UNIT_PRICE_PATTERN = re.compile(r"元\s*/\s*(?:度|kWh|kwh|千瓦时)|元每度|元/度")

#: 数值提取（带可选负号与千分位）
_NUMBER_PATTERN = re.compile(r"-?\d+(?:,\d{3})*(?:\.\d+)?")

#: 裸时间（坑 5）：`10:50起` / `11:44 止`
_BARE_TIME_PATTERN = re.compile(r"^[^\d]{0,3}(\d{1,2}):(\d{2})\s*([起止])")


# ---------------------------------------------------------------------------
# 问题与报告
# ---------------------------------------------------------------------------


@dataclass
class Issue:
    """一条校验问题。"""

    field: str
    severity: str
    code: str
    message: str
    layer: str = LAYER_CONTRACT
    #: 证据（原文片段 / 期望值 / 实际值），便于人工核对
    evidence: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "field": self.field,
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "layer": self.layer,
            "evidence": self.evidence,
        }


@dataclass
class ValidationReport:
    """一份验证报告。"""

    issues: list[Issue] = field(default_factory=list)
    #: 通过验证的字段（便于前端/日志展示）
    checked_fields: list[str] = field(default_factory=list)
    #: 本次用到的平台规则名（None 表示只跑了通用契约）
    layout_rule: str | None = None

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == ERROR]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == WARNING]

    @property
    def passed(self) -> bool:
        """没有任何 error 级问题才算通过。告警不阻塞入库。"""
        return not self.errors

    @property
    def ok(self) -> bool:
        return self.passed

    def add(self, issue: Issue) -> None:
        self.issues.append(issue)

    def sorted_issues(self) -> list[Issue]:
        return sorted(self.issues, key=lambda i: _SEVERITY_ORDER.get(i.severity, 9))

    def summary(self) -> str:
        if not self.issues:
            return "全部通过"
        parts = []
        for sev, label in ((ERROR, "错误"), (WARNING, "告警"), (INFO, "提示")):
            n = len([i for i in self.issues if i.severity == sev])
            if n:
                parts.append(f"{label} {n}")
        return "，".join(parts)

    def as_dict(self) -> dict:
        return {
            "passed": self.passed,
            "summary": self.summary(),
            "layout_rule": self.layout_rule,
            "checked_fields": self.checked_fields,
            "errors": [i.as_dict() for i in self.errors],
            "warnings": [i.as_dict() for i in self.warnings],
            "issues": [i.as_dict() for i in self.sorted_issues()],
        }


# ---------------------------------------------------------------------------
# 取值与文本工具
# ---------------------------------------------------------------------------


def _get(obj: Any, name: str) -> Any:
    """兼容 dataclass / dict / ORM 对象。"""
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return False


def _norm_text(text: str) -> str:
    """原文归一化，便于跨行比对。"""
    return re.sub(r"\s+", "", text or "")


def _decimals(value: Any) -> int | None:
    """数值的小数位数（按字符串形态判断，避免浮点误差）。"""
    if value is None:
        return None
    try:
        d = Decimal(str(value))
    except Exception:
        return None
    exp = -d.as_tuple().exponent
    return max(0, exp)


def _round_to(value: Any, places: int) -> float | None:
    if value is None:
        return None
    try:
        return round(float(value), places)
    except (TypeError, ValueError):
        return None


def _numbers_in(text: str) -> list[float]:
    """把原文里所有数值抽出来（去千分位）。"""
    out = []
    for m in _NUMBER_PATTERN.finditer(text or ""):
        raw = m.group(0).replace(",", "")
        try:
            out.append(float(raw))
        except ValueError:
            continue
    return out


def value_in_text(value: Any, text: str, tolerance: float = AMOUNT_TEXT_TOLERANCE) -> bool:
    """数值是否在原文出现过（按数值比对，不按字符串）。

    交接文档 6.2：金额必须在原文出现（按数值比对，容差 0.005）。
    按数值比而不是字符串比，是因为原文可能写成 `¥26.07` / `26.07元` / `1,234.56`。
    """
    try:
        target = float(value)
    except (TypeError, ValueError):
        return False
    for n in _numbers_in(text):
        if abs(n - target) <= tolerance:
            return True
    return False


def _line_index(text: str) -> list[str]:
    return [ln.strip() for ln in (text or "").splitlines()]


def appears_near_label(
    value: Any,
    text: str,
    labels: Iterable[str],
    window: int = 5,
    *,
    numeric: bool = False,
    tolerance: float = AMOUNT_TEXT_TOLERANCE,
) -> bool:
    """值是否出现在这些标签的 ±window 行内。

    交接文档 6.2「关键：验证来源标签而不是原文里有没有」：
        ❌ if value in ocr_text: pass          ← 桩号也在原文里，拦不住错位
        ✅ if appears_near_label(...): pass    ← 必须查标签附近

    Args:
        value: 待查的值（字符串按子串、数值按数值比对）
        text: OCR 原文
        labels: 标签候选
        window: 上下文行数
        numeric: True 表示按数值比对（金额类）
        tolerance: 数值比对容差

    Returns:
        命中任一标签邻近区域即为 True。
    """
    lines = _line_index(text)
    targets = [ln for ln in labels if ln]
    if not targets:
        return False

    key = str(value).strip().rstrip("元") if value is not None else ""
    if numeric:
        try:
            target_num = float(value)
        except (TypeError, ValueError):
            return False

    for idx, line in enumerate(lines):
        if not any(t in line for t in targets):
            continue
        lo = max(0, idx - window)
        hi = min(len(lines), idx + window + 1)
        block = "\n".join(lines[lo:hi])
        # 标签所在行本身也算（有的值跟标签同一行）
        if numeric:
            if value_in_text(target_num, block, tolerance):
                return True
        else:
            if key and key in block:
                return True
    return False


# ---------------------------------------------------------------------------
# 第一层：通用契约
# ---------------------------------------------------------------------------


def _check_core_presence(fields: Any, report: ValidationReport) -> None:
    """核心字段必填（对齐 `charging_ingest_rules.CORE_FIELDS`）。

    注意 `_is_blank` 的口径来自 `charging_ingest_rules`：
    核心数值字段为 0 算缺失（0 元/0 度/0 分钟不可能是真实业务）。
    """
    for name in CORE_FIELDS:
        value = _get(fields, name)
        blank = _is_blank(value)
        zero = False
        if not blank and name in ("total_amount", "energy_kwh", "duration_minutes"):
            try:
                zero = float(value) == 0.0
            except (TypeError, ValueError):
                zero = True
        if blank or zero:
            report.add(Issue(
                field=name,
                severity=ERROR,
                code="core_missing",
                # ⚠ 2026-12-08（用户要求）：
                #   「把说明修改为带字段中文名的，比如：
                #     核心字段「日期（charge_date）」缺失或为 0，按规则不可入库」
                #   中文对照与「充电订单详情」弹窗一致，见 FIELD_LABELS_ZH。
                message=(
                    f"核心字段「{field_with_label(name)}」缺失或为 0，"
                    f"按规则不可入库"
                ),
                evidence={"value": value},
            ))


#: 字段名 → 中文名（用户 2026-12-08 要求）。
#:
#: 用户原话：
#:   「本地验证 未通过 提示：核心字段「charge_date」缺失或为 0，按规则不可入库，
#:     把说明修改为带字段中文名的，比如：核心字段「日期（charge_date）」缺失或为 0，
#:     按规则不可入库。具体中文对照参考 充电订单详情 ID（id）列」
#:
#: 所以中文名必须与**「充电订单详情」弹窗里显示的字段标签一致** ——
#: 那边是「日期（charge_date）」「订单总额（total_amount）」这种格式。
#: 这里的表就是那个对照关系，改一处两边都会一致。
FIELD_LABELS_ZH: dict[str, str] = {
    "id": "ID",
    "order_no": "订单编号",
    "charge_date": "日期",
    "start_time": "开始时间",
    "end_time": "结束时间",
    "total_amount": "订单总额",
    "electricity_fee": "电费",
    "service_fee": "服务费",
    "paid_amount": "实付金额",
    "energy_kwh": "充电电量",
    "unit_price": "充电单价",
    "duration_minutes": "充电时长",
    "start_soc": "开始 SOC",
    "end_soc": "结束 SOC",
    "soc_delta": "SOC 增量",
    "station_name": "充电站",
    "charger_id": "电桩编号",
    "note": "备注",
    "ocr_data": "OCR 原文",
    "image_name": "关联图片",
    "image_hash": "图片哈希",
    "created_at": "创建时间",
    "updated_at": "最后修改",
}


def field_label_zh(name: str) -> str:
    """取字段的中文名；没有对照时原样返回字段名。

    用于把机器可读的字段名翻译成人能看懂的中文，
    统一成 `中文（英文）` 形式给前端/通知用。
    """
    return FIELD_LABELS_ZH.get(name, name)


def field_with_label(name: str) -> str:
    """`charge_date` → `日期（charge_date）`。

    ⚠ 中文名和英文名都保留：
      中文给用户看，英文给开发者对照 DDL / 日志。
      和「充电订单详情」弹窗里的写法保持一致（用户明确要求）。
    """
    zh = field_label_zh(name)
    return f"{zh}（{name}）" if zh != name else name

def _check_precision(fields: Any, report: ValidationReport) -> None:
    """字段精度必须符合 DDL。超出即致命（库会截断，导致账不平）。

    ⚠ 关键取舍：浮点数经过运算后会带上二进制尾巴，
    所以判断精度前先**按 DDL 精度 round 一次**，只有「round 后仍超出」才算违规。
    这样既拦住真正的 3 位金额，又不会误杀 38.86000000000001 这种运算残留。

    另外：如果该值等于「电费 + 服务费」的和，说明是从别的字段算出来的中间值，
    不算独立精度问题（交接文档 6.1 的勾稽关系），跳过精度判定。
    """
    total = _get(fields, "total_amount")
    elec = _get(fields, "electricity_fee")
    serv = _get(fields, "service_fee")

    for name, places in FIELD_PRECISION.items():
        value = _get(fields, name)
        if value is None:
            continue
        dp = _decimals(value)
        if dp is None:
            report.add(Issue(
                field=name,
                severity=ERROR,
                code="not_numeric",
                message=f"字段「{name}」不是合法数值：{value!r}",
                evidence={"value": str(value)},
            ))
            continue

        # 浮点尾巴：按 DDL 精度 round 后若值几乎不变，视为「本来就合规」
        try:
            fval = float(value)
            rounded = round(fval, places)
            if abs(fval - rounded) < 1e-9:
                continue          # 只是二进制表示尾巴，不是真超精度
        except (TypeError, ValueError):
            continue

        # 从电费/服务费推导出的总额：不是独立取的字段，不判精度
        if name == "total_amount" and elec is not None and serv is not None:
            try:
                if abs(float(value) - (float(elec) + float(serv))) < 1e-9:
                    continue
            except (TypeError, ValueError):
                pass

        if dp > places:
            report.add(Issue(
                field=name,
                severity=ERROR,
                code="precision",
                message=f"字段「{name}」小数位 {dp} 超过 DDL 允许的 {places} 位",
                evidence={"value": str(value), "decimals": dp, "allowed": places},
            ))


def _check_paid_amount_red_line(fields: Any, report: ValidationReport) -> None:
    """红线 M-08：`paid_amount` 永远留空，程序绝不写入。"""
    value = _get(fields, "paid_amount")
    if not _is_blank(value):
        report.add(Issue(
            field="paid_amount",
            severity=ERROR,
            code="red_line_paid_amount",
            message="paid_amount 只允许人工填写，程序绝不能写入（红线 M-08）",
            evidence={"value": value},
        ))


def _check_amounts_in_text(fields: Any, text: str, report: ValidationReport) -> None:
    """金额必须能在原文按数值复现（拦凭空编造）。

    只检查「有标签可依」的字段；对没有明确标签的字段退化为全文查。
    """
    text = text or ""
    if not text.strip():
        return
    for name in ("total_amount", "electricity_fee", "service_fee"):
        value = _get(fields, name)
        if value is None:
            continue
        if not value_in_text(value, text):
            report.add(Issue(
                field=name,
                severity=ERROR,
                code="not_in_source",
                message=f"字段「{name}」的值 {value} 在 OCR 原文中找不到（疑似幻觉）",
                evidence={"value": str(value)},
            ))


def _check_order_no_not_charger(fields: Any, report: ValidationReport) -> None:
    """坑 1：订单号不能等于桩号。

    ⚠ E充电特例：它的订单号前 21 位就等于桩号（图里本来就相同），
    所以判定只能用「完全相同」，绝不能用「前缀相同」。
    """
    order_no = _get(fields, "order_no")
    charger_id = _get(fields, "charger_id")
    if _is_blank(order_no) or _is_blank(charger_id):
        return
    if str(order_no).strip() == str(charger_id).strip():
        report.add(Issue(
            field="order_no",
            severity=ERROR,
            code="order_no_is_charger_id",
            message="订单号与桩号完全相同，几乎可以确定是把桩号当成了订单号（坑 1）",
            evidence={"order_no": order_no, "charger_id": charger_id},
        ))


def _digits_reconstructable(value: str, text: str) -> bool:
    """纯数字字段能否由原文的**数字序列**依次拼接得到。

    解决什么问题（实测 E充电 5 个用例误杀）::

        原文：订单编号
              42407212167670349226
              D                    ← OCR 把分隔符/噪声读成了字母 D
              082430387630
        解析：42407212167670349226082430387630   （32 位，跳过 D 拼接）

    值本身**不是**原文的连续子串（中间隔着 D），但它是原文里
    「按顺序取出所有数字、去掉噪声字符」后能拼出来的 —— 这不是幻觉。

    实现：把原文压成纯数字串（丢掉所有非数字），检查值是否是它的子串。
    这个判据偏宽松，所以只用于**数字型**字段，且不用于「位置正确性」校验；
    位置是否对仍由 `appears_near_label` / 标签邻近逻辑判断。
    """
    if not value or not value.isdigit():
        return False
    digits = re.sub(r"\D", "", text or "")
    return value in digits


def _check_order_no_near_label(fields: Any, text: str, report: ValidationReport) -> None:
    """订单号必须能在原文复现，且最好在「订单编号」标签附近（防桩号错位）。

    ⚠ 必须容忍「跨行拼接」（实测 E充电，5 个用例误杀）：
        E充电的订单号在版式里被拆成两段，中间还可能夹 OCR 噪声字符：
            订单编号
            42407212167670349226      ← 第一段
            D                         ← OCR 噪声
            082430387630              ← 第二段
        专用解析器把两段**拼接**成 32 位（`echarge_parser.ORDER_NO_LEN = 32`）。
        拼接结果不是原文连续子串，但确实是原文里的数字依次拼出来的。

    判定分三档（严 → 宽）：
        ① 标签 ±5 行内找到完整值            → 通过（最可信）
        ② 标签之后 8 行内的数字能拼出该值    → 通过（跨行拼接）
        ③ 全文数字能拼出该值                → 告警（位置可疑，但不判错）
        都不满足                            → 判错（幻觉）
    """
    value = _get(fields, "order_no")
    if _is_blank(value) or not (text or "").strip():
        return

    key = str(value).strip()

    # ① 标签邻近行
    if appears_near_label(value, text, ORDER_NO_LABELS, window=5):
        return

    lines = _line_index(text)

    # ② 标签之后 8 行内，用数字重建
    for idx, line in enumerate(lines):
        if not any(lb in line for lb in ORDER_NO_LABELS):
            continue
        block = "\n".join(lines[idx:min(len(lines), idx + 8)])
        if _digits_reconstructable(key, block):
            return

    # ③ 全文数字能重建 → 位置可疑，只告警
    if _digits_reconstructable(key, text):
        report.add(Issue(
            field="order_no",
            severity=WARNING,
            code="order_no_wrong_label",
            message=(
                "订单号能由原文数字拼出，但不在「订单编号」标签附近，疑似取错位置"
            ),
            evidence={"value": key, "labels": list(ORDER_NO_LABELS)},
        ))
        return

    report.add(Issue(
        field="order_no",
        severity=ERROR,
        code="order_no_not_in_source",
        message="订单号在 OCR 原文中完全找不到（疑似幻觉）",
        evidence={"value": key},
    ))


def value_in_text_any(value: Any, text: str) -> bool:
    """字符串值是否出现在原文任意位置。"""
    key = str(value).strip()
    if not key:
        return False
    return key in _norm_text(text) or key in (text or "")


def _check_reconcile(fields: Any, report: ValidationReport) -> None:
    """业务勾稽：电费 + 服务费 − 抵扣 = 实付。

    交接文档 8.2.5 红线：**勾稽不一致只告警，不自动改值**。
    所以这里最多给 WARNING，绝不修改字段。

    实测 86.4% 可用（220 张），剩余是「有抵扣」等正常情况。
    """
    total = _get(fields, "total_amount")
    elec = _get(fields, "electricity_fee")
    serv = _get(fields, "service_fee")
    if total is None or elec is None or serv is None:
        return
    try:
        diff = float(total) - (float(elec) + float(serv))
    except (TypeError, ValueError):
        return
    if abs(diff) > RECONCILE_TOLERANCE:
        report.add(Issue(
            field="total_amount",
            severity=WARNING,
            code="reconcile_diff",
            message=(
                f"勾稽不一致：总额 {total} ≠ 电费 {elec} + 服务费 {serv}"
                f"（差 {round(diff, 2)}，容差 {RECONCILE_TOLERANCE}）。"
                "可能因活动抵扣，仅告警，不改值。"
            ),
            evidence={"total": total, "electricity_fee": elec,
                      "service_fee": serv, "diff": round(diff, 4)},
        ))


def _check_total_uses_paid_label(fields: Any, text: str, report: ValidationReport) -> None:
    """口径一致性（交接文档 6.1）：total_amount 必须取「抵扣前」。

    如果总额的值只能从「实付金额/实际支付」标签附近找到，
    而找不到任何「订单总额/应付金额」类标签，说明取错了口径。
    """
    total = _get(fields, "total_amount")
    if total is None or not (text or "").strip():
        return
    near_total_label = appears_near_label(total, text, TOTAL_ALIASES, window=5, numeric=True)
    near_paid_label = appears_near_label(total, text, PAID_ALIASES, window=5, numeric=True)
    if near_paid_label and not near_total_label:
        report.add(Issue(
            field="total_amount",
            severity=WARNING,
            code="total_amount_paid_label",
            message=(
                "total_amount 只出现在「实付/实际支付」标签附近，"
                "未找到「订单总额/应付金额」类标签。口径可能取错（应取抵扣前）。"
            ),
            evidence={"value": total, "paid_labels": list(PAID_ALIASES)},
        ))


#: 站名/桩号这类字符串回查时，允许出现在原文中的「标签噪声」。
#: 截图里长站名被标签行打断是常态，例如：
#:     甲辛子巳子巳丙丑申亥停车场充电
#:     充电场站                    ← 这就是标签行，插在站名中间
#:     站                          ← 站名的最后一个字
#:     丙丑申亥停车场充电站-直流-1号
#: 解析器跳过标签行拼出完整站名是正确的；回查时必须容忍这种穿插。
_STRING_NOISE_TOKENS: tuple[str, ...] = (
    "充电场站", "充电站名称", "场站名称", "终端信息", "终端名称",
    "电桩编号", "桩编号", "订单编号", "订单号", "充电信息", "费用信息",
)


def _strip_noise(text: str) -> str:
    """去掉空白与标签噪声，得到一个「可复现」的紧凑字符串。"""
    s = re.sub(r"\s+", "", (text or "").replace("\u3000", ""))
    for tok in _STRING_NOISE_TOKENS:
        s = s.replace(tok, "")
    return s


def _string_reproducible(value: str, text: str) -> bool:
    """判断一个字符串能否从原文复现（容忍换行与标签行穿插）。

    依次尝试四种严格度，任一命中即算可复现：
      1. 原样紧凑串里能找到（最常见）
      2. 去掉标签噪声后能找到（站名被「充电场站」等标签打断）
      3. 按块前缀匹配：值的每 4~6 字连续片段都能在原文找到（长串被多处打断）
      4. **跨行拼接**：把原文相邻若干行直接拼起来再找
         （2026-12-02 新增，见下）

    ⚠ 第 4 种为什么必须有（2026-12-02 用户报
      `Screenshot_20261202_000000` 明明解析对了却被判「编造」）：

        原文：

            37  戊未庚丑子癸庚亥子辛戌酉午      ← 站名上半段
            38  充电场站                       ← 标签
            39  OPEC                          ← 噪声（「站」被读歪）
            40  己充电站                       ← 站名下半段

        解析器正确拼出 `戊未庚丑子癸庚亥子辛戌酉午己充电站`，
        但原文里**没有任何一行**包含这个完整串，而且中间还夹着标签和噪声。

        前三招都失败：
          · 整串不在原文
          · 去标签后仍是两段分离
          · 4 字切块「院区充电」跨越了第 37/40 行，拼不出来

        于是验证层判「疑似编造」，把一条完全正确的记录拦下来转人工。

      修法：把原文**相邻行拼接**成候选串再匹配。
        只看「连续若干行」的拼接（最多 4 行），不做全文随意组合 ——
      否则任何乱序拼出来的串都能命中，等于放弃校验。
    """
    norm = _strip_noise(text)
    key = _strip_noise(value)
    if not key:
        return True
    if key in norm:
        return True

    # 宽松：把值切成若干连续片段，要求全都能在原文找到
    # （用于站名被拆成 3 段以上、中间夹了无法枚举的噪声）
    size = 4
    pieces = [key[i:i + size] for i in range(0, len(key), size) if len(key[i:i + size]) >= 2]
    if pieces and all(p in norm for p in pieces):
        return True

    # 跨行拼接：把相邻 2~4 行直接连起来再找
    #
    # ⚠ 必须用**原始行**（不过 `_strip_noise`）拼接：
    #   `_strip_noise` 会删掉部分字符，拼出来的串和解析器的拼接结果对不上。
    #   解析器拼的是「行原文首尾相连」，这里必须同一口径。
    raw_lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    for span in range(2, 5):
        for i in range(len(raw_lines) - span + 1):
            joined = "".join(ln.strip() for ln in raw_lines[i:i + span])
            if key in joined:
                return True
            # 拼接串里也可能夹噪声（如 `OPEC`），去掉后再试
            if key in _strip_noise(joined):
                return True

    # 跨行 + 中间夹标签/噪声：按「值的前缀」逐段吃原文
    #
    # ⚠ 上面两种都失败时的最后一招（2026-12-02 实测场景）：
    #
    #     原文相邻行拼接：戊未庚丑子癸庚亥子辛戌酉午 + 充电场站 + OPEC + 己充电站
    #     目标值：        戊未庚丑子癸庚亥子辛戌酉午          + 己充电站
    #                                        ↑「充电场站OPEC」夹在中间
    #
    #   拼出来的串里插了标签和噪声，整串匹配永远失败。
    #
    #   做法：从目标值头部开始，在「连续 N 行拼接串」里**贪心吃掉最长的匹配前缀**；
    #         吃完一段就跳过原文里夹着的那几个字，继续吃下一段；
    #         能吃完整个值 → 可复现。
    #
    #   ⚠ 必须要求「段与段之间有原文衔接」，不能跳着乱找 ——
    #     否则任何乱序拼凑都能命中，等于放弃校验。
    for span in range(2, 5):
        for start_i in range(len(raw_lines) - span + 1):
            blob = "".join(ln.strip() for ln in raw_lines[start_i:start_i + span])
            if _greedy_prefix_consume(key, blob):
                return True

    return False


def _greedy_prefix_consume(key: str, blob: str) -> bool:
    """`key` 能否被 `blob` **按顺序**「吃掉」（允许中间跳过少量无关字符）。

    逐字符推进：`key` 的每个字在 `blob` 里都能按顺序找到。
    同时约束「跳过」的总长度不超过 key 本身的一半 ——
    防止把「随便几个字」误判成可复现。

    例：
        key  = 戊未庚丑子癸庚亥子辛戌酉午己充电站
        blob = 戌己甲卯午卯庚亥寅酉寅乙丙充电场站OPEC己充电站
        推进：前 13 字直接命中「…合成前缀」，然后跳过「充电场站OPEC」，
              接着「己充电站」继续命中 → True
    """
    if not key or not blob:
        return False
    ki = 0
    skipped = 0
    #: 允许跳过的字符上限（超过就认为不是同一段文字）
    max_skip = max(4, len(key) // 2)
    for ch in blob:
        if ki < len(key) and ch == key[ki]:
            ki += 1
            if ki == len(key):
                return True
        elif ki > 0:
            # 已经开始匹配了，中间不匹配的字符算「跳过」
            skipped += 1
            if skipped > max_skip:
                return False
    return False


def _check_strings_in_text(fields: Any, text: str, report: ValidationReport) -> None:
    """字符串字段必须能在原文复现（交接文档 6.2 表最后一行）。

    「所有字符串字段必须能在原文复现 —— 正确值 100% 可回查」。

    ⚠ 这条是拦「站名编造」的唯一手段：
      站名是自由文本，没有位数/前缀可依，只能查原文。

    ⚠ **三个必须容忍的形态**（都是实测踩出来的，不容忍就会误杀）：
      1. 换行断开：`...停车场充电` + `站`
      2. 标签行穿插：`...停车场充电` + `充电场站`(标签) + `站`
      3. 终端名干扰：后面紧跟 `丙丑申亥停车场充电站-直流-1号`

    注意：`order_no` 不在这里检查 —— 它有专门的
    `_check_order_no_near_label`（要容忍 E充电那种跨行拼接并校验位置）。
    """
    text = text or ""
    if not text.strip():
        return
    for name in ("station_name", "charger_id"):
        value = _get(fields, name)
        if _is_blank(value):
            continue
        # 纯数字字段（桩号）允许「跨行拼接 + 跳过噪声字符」的形态
        if name == "charger_id" and str(value).strip().isdigit():
            if _digits_reconstructable(str(value).strip(), text):
                continue
        if not _string_reproducible(str(value), text):
            report.add(Issue(
                field=name,
                severity=ERROR,
                code="string_not_in_source",
                message=(
                    f"字段「{name}」的值「{value}」在 OCR 原文中复现不出来（疑似编造）"
                ),
                evidence={"value": str(value)},
            ))


#: 合法站名结尾字。实测 220 条里，完整站名一定以其中之一收尾。
#: 注意：这是**结尾**判断，不是「包含」判断——「合成样例宾馆」这类
#: 合法例外见纠错文档，所以只用它来**辅助判定截断**，不直接判错。
_STATION_ENDINGS: tuple[str, ...] = ("站", "场", "园", "区", "馆", "楼", "中心", "馆")

#: 明显是「地名中段」的结尾字——出现即说明被截断了
_TRUNCATED_TAILS: tuple[str, ...] = (
    "北街", "南街", "东街", "西街", "路", "道", "大街", "巷", "号",
    "村", "镇", "乡", "路东", "路西", "路南", "路北",
)


def _check_station_truncation(fields: Any, text: str, report: ValidationReport) -> None:
    """站名截断检测。

    这是「坑 1 的同族问题」——只查「原文里有没有」永远拦不住截断：

        原文：甲辛子巳子巳丙丑申亥停车场充电站
        截断：合成样例城内北街          ← 是子串，可回查，但明显不完整

    ⚠ 判据演进史（两次误判换来的）：
      第一版「后面还有字就算截断」→ 误杀 22 张（E充电站名分行是正常的）
      第二版「后面紧跟『充电站』才算」→ 漏掉真截断（后面跟的是「停车场充电」）

      最终判据：**看截断点后面是否提供了原值缺的内容**。
        若原值以「地名中段」收尾（北街/路/道/村…），
        且原文后面确有站点名延续 → 判为截断。
    """
    value = _get(fields, "station_name")
    if _is_blank(value):
        return
    text = text or ""
    if not text.strip():
        return

    key = re.sub(r"\s+", "", str(value).replace("\u3000", ""))
    if not key:
        return
    norm = re.sub(r"\s+", "", text.replace("\u3000", ""))

    pos = norm.find(key)
    if pos < 0:
        return          # 找不到 → 交给 string_not_in_source 处理

    tail = norm[pos + len(key):]
    if not tail:
        return

    # 若原值本身已以合法站名结尾字收尾，通常不算截断
    ends_ok = key.endswith(_STATION_ENDINGS)

    # 明显的地名中段结尾 → 强信号，说明缺了后半截
    truncation_hint = any(key.endswith(t) for t in _TRUNCATED_TAILS)

    # 原文紧随其后仍然是站点名内容（含「站」「停车场」「充电场」等）
    continuation = any(
        tok in tail[:10] for tok in ("站", "停车场", "充电场", "充电站", "园区", "广场")
    )

    if not truncation_hint and ends_ok:
        return
    if not continuation:
        return
    # E充电式分行：原值以「停车场」收尾，紧跟「充电站」是标签 → 正常
    if key.endswith(("停车场", "车场")) and tail.startswith(("充电站", "国网桩", "社会桩")):
        return

    # ⚠ 2026-11-27 修误判：紧跟的是**平台字段标签**时不算截断。
    #
    # 实测误判（高德车服 2 张）：
    #     站名：云快充汽车充电站(庚巳申巳充电站）    ← 括号已闭合，站名完整
    #     紧跟：电站类型充电站充电枪ID               ← 「电站类型」是个标签
    #   `continuation` 因为 tail 里有「站」而成立 → 误判成截断。
    #
    # 判据：tail 以这些标签开头 → 站名已经完整，后面是别的字段。
    _FOLLOWING_LABELS = (
        "电站类型", "充电站类型", "电站地址", "充电站地址",
        "充电终端", "终端名称", "电桩编号", "桩编号",
        "订单编号", "充电枪", "枪编号", "运营",
    )
    if any(tail.startswith(t) for t in _FOLLOWING_LABELS):
        return

    # 站名括号未闭合 → 强信号，一定是截断（高德 13 张这种）
    open_paren = key.count("（") + key.count("(")
    close_paren = key.count("）") + key.count(")")
    unbalanced = open_paren > close_paren

    # 括号平衡、也不在「地名中段」结尾 → 大概率是完整站名，不拦
    if not unbalanced and not truncation_hint and ends_ok:
        return

    report.add(Issue(
        field="station_name",
        severity=ERROR,
        code="station_truncated",
        message=(
            f"站名「{value}」疑似被截断：其后原文仍有「{tail[:8]}」"
        ),
        evidence={
            "value": str(value),
            "following": tail[:12],
            "unbalanced_paren": unbalanced,
        },
    ))


def _check_unit_price_as_fee(fields: Any, text: str, report: ValidationReport) -> None:
    """坑 4：单价当电费。含「元/度」的金额不是费用。"""
    text = text or ""
    if not text.strip():
        return
    for name in ("electricity_fee", "service_fee", "total_amount"):
        value = _get(fields, name)
        if value is None:
            continue
        # 若该值只在与「元/度」同行的位置出现，说明它可能是单价
        lines = _line_index(text)
        near_unit = False
        near_normal = False
        for ln in lines:
            if not value_in_text(value, ln):
                continue
            if _UNIT_PRICE_PATTERN.search(ln):
                near_unit = True
            else:
                near_normal = True
        if near_unit and not near_normal:
            report.add(Issue(
                field=name,
                severity=ERROR,
                code="unit_price_as_fee",
                message=(
                    f"字段「{name}」的值 {value} 只出现在含「元/度」的行里，"
                    "这是单价不是费用（坑 4）"
                ),
                evidence={"value": str(value)},
            ))


def _check_dates(fields: Any, report: ValidationReport) -> None:
    """日期基本合理性 + 时间顺序。"""
    charge_date = _get(fields, "charge_date")
    start = _get(fields, "start_time")
    end = _get(fields, "end_time")

    for name, value in (("charge_date", charge_date),
                        ("start_time", start), ("end_time", end)):
        if value is None:
            continue
        if not isinstance(value, (date, datetime)):
            report.add(Issue(
                field=name,
                severity=ERROR,
                code="bad_date_type",
                message=f"字段「{name}」不是日期类型：{value!r}",
                evidence={"value": str(value)},
            ))

    if isinstance(start, (date, datetime)) and isinstance(end, (date, datetime)):
        if end < start:
            report.add(Issue(
                field="end_time",
                severity=ERROR,
                code="end_before_start",
                message=f"结束时间 {end} 早于开始时间 {start}",
                evidence={"start": str(start), "end": str(end)},
            ))


def _check_duration_consistency(fields: Any, report: ValidationReport) -> None:
    """时长与起止时间应一致（不一致只告警，不改值）。"""
    start = _get(fields, "start_time")
    end = _get(fields, "end_time")
    duration = _get(fields, "duration_minutes")
    if not isinstance(start, datetime) or not isinstance(end, datetime) or duration is None:
        return
    try:
        actual = (end - start).total_seconds() / 60.0
        given = float(duration)
    except (TypeError, ValueError):
        return
    if abs(actual - given) > 1.0:
        report.add(Issue(
            field="duration_minutes",
            severity=WARNING,
            code="duration_mismatch",
            message=(
                f"时长 {given} 分钟与起止时间推算的 {round(actual, 1)} 分钟不一致，"
                "仅告警，不改值。"
            ),
            evidence={"given": given, "computed": round(actual, 2)},
        ))


def _check_soc(fields: Any, report: ValidationReport, text: str = "") -> None:
    """SOC 合理性 + 增量勾稽 + **反向检测**。

    ⚠ 2026-11-30 升级（用户报：图上明明是 99%，解析成 %66）：

        原文（RapidOCR 实测输出）：
            充电开始SOC
            86%
            充电结束SOC
            %66        ← 图上其实是 99%，OCR 把「99」读成「66」、% 也跑到前面

        旧实现只报了一条 warning `soc_out_of_range`（delta = -20 超范围），
        验证照样 `passed=True` 直接入库 —— 错误数据就这么进库了。

    现在加两条**必须拦**的检查：

      **① SOC 反向（error）**
         充电过程中电量只能升（或持平），`结束 < 起始` 一定是错的。
         这不是「有点异常」，是物理上不可能。

      **② 百分号位置异常（error）**
         正常的 SOC 写法是「数字在前」`99%`。
         原文里出现「% 在数字前」（`%66`）说明 OCR 把这个符号的顺序读错了，
         那么同一个数字本身也极可能读错 —— 连同这条记录一起转人工。

    为什么这两条能升级为 error：
      它们不是「口径争议」，而是**自相矛盾的硬错误**。
      放着不管会污染月度统计（哨兵耗电、KPI 都依赖 SOC）。
    """
    start_soc = _get(fields, "start_soc")
    end_soc = _get(fields, "end_soc")
    delta = _get(fields, "soc_delta")

    for name, value in (("start_soc", start_soc), ("end_soc", end_soc),
                        ("soc_delta", delta)):
        if value is None:
            continue
        try:
            f = float(value)
        except (TypeError, ValueError):
            continue
        if f < 0 or f > 100:
            report.add(Issue(
                field=name,
                severity=WARNING,
                code="soc_out_of_range",
                message=f"SOC「{name}」= {f} 超出 0~100 合理范围",
                evidence={"value": f},
            ))

    # ---- ① SOC 反向：充电时电量不可能下降 ----
    if start_soc is not None and end_soc is not None:
        try:
            s, e = float(start_soc), float(end_soc)
        except (TypeError, ValueError):
            s = e = None
        if s is not None and e is not None and e < s:
            # 从原文里找旁证（很多平台会写「SOC达到100%」）
            hint = ""
            for line in (text or "").splitlines():
                if "SOC达到" in line or "SOC 达到" in line:
                    hint = f"；原文另有「{line.strip()}」"
                    break
            report.add(Issue(
                field="end_soc",
                severity=ERROR,
                code="soc_reversed",
                message=(
                    f"SOC 反向：起始 {s:g}% → 结束 {e:g}%，"
                    f"充电过程中电量不应下降，疑似 OCR 误读{hint}。"
                    "已转人工核对图片。"
                ),
                evidence={
                    "start_soc": s,
                    "end_soc": e,
                    "delta": e - s,
                    "hint_line": hint.lstrip("；") or None,
                },
            ))

    # ---- ② 原文里出现「% 在数字前」→ OCR 把顺序读错了 ----
    #
    # 实测（Screenshot_20260101_000000）：图上是 `99%`，OCR 出来 `%66`。
    # 正常截图不会有 `%66` 这种写法，一旦出现就是识别错误。
    if text:
        bad_lines = _percent_before_digit_lines(text)
        if bad_lines:
            report.add(Issue(
                field="end_soc",
                severity=ERROR,
                code="soc_percent_misread",
                message=(
                    "原文出现「百分号在前」的写法（如 `%66`），"
                    "正常截图应为「99%」。这通常意味着 OCR 把数字和符号的"
                    f"顺序都读错了：{'、'.join(bad_lines[:3])}"
                ),
                evidence={"lines": bad_lines[:5]},
            ))

    if start_soc is not None and end_soc is not None and delta is not None:
        try:
            computed = float(end_soc) - float(start_soc)
            if abs(computed - float(delta)) > 1.0:
                report.add(Issue(
                    field="soc_delta",
                    severity=WARNING,
                    code="soc_delta_mismatch",
                    message=(
                        f"SOC 增量 {delta} 与「终止 − 起始」= {round(computed, 2)} 不一致，"
                        "仅告警。"
                    ),
                    evidence={"given": delta, "computed": round(computed, 2)},
                ))
        except (TypeError, ValueError):
            pass


#: 「百分号在数字前」的行，如 `%66` / `% 66`
_PERCENT_FIRST_RE = re.compile(r"(?<![\d%])%\s*(\d{1,3})(?![\d%])")


def _percent_before_digit_lines(text: str) -> list[str]:
    """找出原文里「百分号在前」的行（OCR 顺序错乱的强信号）。

    只在**整行基本就是这么一个 token** 时才认，避免误伤
    「满电 100% → %80」这类正常描述里的符号。
    """
    out: list[str] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or len(line) > 8:
            continue
        if _PERCENT_FIRST_RE.fullmatch(line):
            out.append(line)
    return out


def _check_energy_positive(fields: Any, report: ValidationReport) -> None:
    """电量必须为正（负数无业务含义）。"""
    value = _get(fields, "energy_kwh")
    if value is None:
        return
    try:
        if float(value) < 0:
            report.add(Issue(
                field="energy_kwh",
                severity=ERROR,
                code="negative_energy",
                message=f"充电电量为负数：{value}",
                evidence={"value": float(value)},
            ))
    except (TypeError, ValueError):
        pass


# ---------------------------------------------------------------------------
# 第二层：平台格式（⚠ 2.0 架构下基本走不到，见下方说明）
# ---------------------------------------------------------------------------

#: 平台格式规则。
#:
#: ⚠⚠ 2.0 架构警告（2026-11-27 修正）
#: ------------------------------------------------------------------------
#: 2.0 的核心改造是**取消识别规则和专用解析器**：`ocr_layout_rules` 表、
#: `PARSER_SIGNATURES`、`RULE_PARSERS` 全部要删（交接文档第七章）。
#: 也就是说运行时**拿不到「这是哪个平台」**，`layout_rule` 基本恒为 None。
#:
#: 所以这张表是**遗留扩展点**，不是主路径。铁律：
#:   ❌ 任何「必须拦住」的规则，绝不能只写在这里 —— 否则规则表一删就静默失效。
#:   ✅ 必须拦的规则写进第一层（通用契约），靠「原文证据」判定，不靠平台名。
#:     例如「丨误读」就是靠原文行末的「复制」标记判定，与平台无关。
#:
#: 这张表只在调用方**显式**传入平台名时才生效（测试、或将来若恢复规则识别）。
#: 它提供的都是 warning 级的信息性检查，用于人工复核时多一条提示。
#:
#: 实测数据（2026-11-27，220 条 `all_ocr.json`）：
#:   石化易电   92 条   订单号 16 位 ×66、17 位 ×8（全是丨误读）、无 ×18
#:   E充电      16 条   订单号 21 位 ×15、20 位 ×1；桩号 16 位 ×13、21 位 ×3
#:   云快充2026 54 条   订单号 16 位 ×54
PLATFORM_RULES: dict[str, dict] = {
    # 石化易电：真实订单号 16 位。17 位由第一层的「丨误读」规则负责拦。
    "石化易电": {
        "order_no_len_min": 16,
        "order_no_len_max": 16,
        "order_no_len_severity": WARNING,
        "order_no_short_severity": WARNING,
        "allow_order_prefix_charger": False,
        "station_suffixes": ("站", "场", "园", "区", "馆"),
    },
    # E充电：实测 16 条，20~21 位。订单号前 N 位 = 桩号是正常的（坑 1 特例）
    "E充电": {
        "order_no_len_min": 20,
        "order_no_len_max": 21,
        "order_no_len_severity": WARNING,
        "order_no_short_severity": WARNING,
        "allow_order_prefix_charger": True,
        "station_suffixes": ("站", "场", "园", "区", "馆"),
    },
    # 云快充2026：实测 54 条全部 16 位
    "云快充2026": {
        "order_no_len_min": 16,
        "order_no_len_max": 16,
        "order_no_len_severity": WARNING,
        "order_no_short_severity": WARNING,
        "allow_order_prefix_charger": False,
        "station_suffixes": ("站", "场", "园", "区", "馆"),
    },
}

#: 站名最短长度（防截断）。交接文档 6.2：长度 ≥ 6。
STATION_MIN_LEN = 6


def _platform_rule(name: str | None) -> dict | None:
    if not name:
        return None
    return PLATFORM_RULES.get(name)


#: 「丨」这个分隔符在 OCR 里会被读成不同字符。实测同一张图里：
#:     订单编号  26022552723232541复制    ← 「丨」被读成数字 1（粘在编号尾部）
#:     电桩编号  4601343478587179|复制    ← 同一张图的「丨」被正确读成竖线
#:
#: 判据**不看平台，只看原文证据**：该行末尾有没有「复制」。
#: 有「复制」= 这是复制按钮前粘连的编号，末位那一个字符就是分隔符「丨」。
_PIPE_MISREAD_CHARS: tuple[str, ...] = ("1", "l", "I", "|", "丨", "!", "¦")

#: 对外暴露的可读名字（测试与调用方用这个）
PIPE_MISREAD_CHARS = _PIPE_MISREAD_CHARS

#: 「复制」按钮文案。OCR 可能把它和编号粘在同一行，也可能被空格隔开。
_COPY_MARK = "复制"

#: 从「末尾带复制标记」的原文行里，正则剥掉分隔符与文案。
#:
#: 统一用同一条正则处理两种 OCR 形态（实测同一张图里两者并存）：
#:     '4601343478587179|复制'   → 去掉 '|复制'      → 4601343478587179
#:     '26022552723232541复制'   → 去掉 '1复制'      → 2602255272323254
#:
#: 关键点：字符类 `[丨|I1l]` 必须包含数字 `1`（订单号那行「丨」被读成了 `1`），
#: 但**只在「复制」紧邻时才允许吃掉它**——见 _strip_copy_mark。
_COPY_MARK_RE = re.compile(r"[丨|I1l!¦]?\s*" + _COPY_MARK + r"$")


def _strip_copy_mark(text: str) -> str:
    """剥掉一行末尾的「丨 + 复制」标记，返回清理后的文本。

    只在**行尾**匹配（`$` 锚定），不会误吃中间的字符。

    Examples:
        >>> _strip_copy_mark("4601343478587179|复制")
        '4601343478587179'
        >>> _strip_copy_mark("26022552723232541复制")
        '2602255272323254'
        >>> _strip_copy_mark("2602255272323254")      # 没有复制标记，原样返回
        '2602255272323254'
    """
    return _COPY_MARK_RE.sub("", (text or "").strip()).strip()


def _line_with_copy_mark(text: str, value: str) -> str | None:
    """在原文里找到「包含该值且末尾带复制标记」的那一行。

    Returns:
        命中的原始行；找不到返回 None。

    这是本规则的**证据来源**——只有原文确实带「复制」标记，
    才说明末位那个字符是被误读的分隔符，而不是真实数字。
    """
    if not text or not value:
        return None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or _COPY_MARK not in line:
            continue
        # 该行去掉复制标记后，是否就是这个值（或值是其前缀）
        stripped = _strip_copy_mark(line)
        if stripped == value or line.startswith(value):
            return line
    return None


def _check_pipe_misread(fields: Any, report: ValidationReport, text: str = "") -> None:
    """「丨」被 OCR 读成数字 1，导致订单号多一位。

    **判据不依赖平台、不依赖识别规则**——2.0 已经删掉了 `ocr_layout_rules`
    和专用解析器，拿不到平台名。唯一可靠的是原文里的「复制」标记。

    案发现场（`Screenshot_20260225_000000_..._BrowserActivity.jpg`）::

        订单编号
        26022552723232541复制        ← 16 位真号 + 「丨」读成 `1` + 「复制」
        电桩编号
        4601343478587179|复制        ← 同一张图，「丨」被正确读成 `|`

    判定条件（全部满足才判错）：
      1. 原文中存在包含该订单号、且**行尾带「复制」**的行     ← 证据
      2. 该行剥掉「丨+复制」后得到的数字，比原值短 1 位
      3. 原值末位 ∈ `_PIPE_MISREAD_CHARS`（`1 l I | 丨 ! ¦`）

    三条都不需要知道「这是哪个平台」。位数差 1 位是这一行**自己算出来的**，
    不是从平台配置查出来的，所以不存在「猜平台」的问题。

    其他平台、其他位数：由各自的实际证据单独处理，本函数不做全局假设。
    """
    value = _get(fields, "order_no")
    if _is_blank(value):
        return
    s = str(value).strip()
    if not s or s[-1] not in _PIPE_MISREAD_CHARS:
        return

    text = text or _get(fields, "raw_text") or ""
    if not text.strip():
        return

    # 证据：原文里那行确实带「复制」，且剥掉标记后刚好少一位
    line = _line_with_copy_mark(text, s)
    if line is None:
        return
    stripped = _strip_copy_mark(line)
    if len(stripped) != len(s) - 1 or not stripped:
        return
    if not stripped.isdigit():
        return
    if not s.startswith(stripped):
        return

    report.add(Issue(
        field="order_no",
        severity=ERROR,
        code="order_no_pipe_misread",
        message=(
            f"订单号 {s} 末尾的「{s[-1]}」来自复制按钮分隔符「丨」被 OCR 误读"
            f"（原文该行为「{line}」）。去掉后应为 {stripped}"
        ),
        layer=LAYER_CONTRACT,
        evidence={
            "value": s,
            "length": len(s),
            "suspected_real": stripped,
            "expected_len": len(stripped),
            "trailing_char": s[-1],
            "source_line": line,
        },
    ))


def strip_pipe_misread(order_no: Any, source_line: str = "") -> str | None:
    """剥掉误读的「丨」分隔符，返回**建议值**。

    ⚠ 这是**建议值**，不是自动修正。调用方（人工修正界面 / 解析器）决定是否采用。
    本函数纯计算，不写库、不改传入对象——遵守红线「勾稽不一致只告警，不自动改值」。

    参数是**原文行**而不是「平台真位数」——因为 2.0 没有平台配置了。
    证据来自原文本身：那行末尾有「复制」，剥掉后少一位，就是误读。

    Examples:
        >>> strip_pipe_misread("26022552723232541", "26022552723232541复制")
        '2602255272323254'
        >>> strip_pipe_misread("2602255272323254", "2602255272323254")   # 无证据
        '2602255272323254'
    """
    if order_no is None:
        return order_no
    s = str(order_no).strip()
    if not s or s[-1] not in _PIPE_MISREAD_CHARS:
        return order_no
    if not source_line or _COPY_MARK not in source_line:
        return order_no
    stripped = _strip_copy_mark(source_line)
    if len(stripped) == len(s) - 1 and stripped and stripped.isdigit() and s.startswith(stripped):
        return stripped
    return order_no


def _check_order_no_truncated_by_source(fields: Any, text: str,
                                        report: ValidationReport) -> None:
    """订单号被截断：原文里「订单编号」紧邻行有更长的数字串，且以当前值为前缀。

    **不依赖平台、不依赖位数配置**——证据来自原文本身。

    Args:
        与 `_check_pipe_misread` 的区别：
          · 丨误读：解析值**比原文长**（多一个被误读的字符）
          · 截断：  解析值**比原文短**（少了字符）

    案发场景::

        订单编号
        2602178105692592        ← 原文 16 位
        解析结果：260217810569259   ← 少了 1 位，仍是原文子串，普通「原文可回查」拦不住

    ⚠ 必须排除「解析器主动截断 OCR 噪声」这个合法行为（实测特来电 4/4）：
        原文：202605059254307650口      18 位纯数字 + 「口」
        解析：2026050592543076          主动取前 16 位
        这是 `generic_charging_parser._extract_order_no` 的 `strip_tail` 分支，
        有明确注释「末尾疑为 OCR 噪声，已取前 16 位」，**是正确行为，不是缺陷**。
        若不当心，会把 4 条正确数据误判成截断。

      区分办法：真截断时原文候选串就是完整订单号；
      主动截噪时原文候选串**明显更长**（>= 2 位），且差值落在「噪声字符」范围内。
      因此要求：候选串比解析值**只长 1 位**才算真截断。
      （实测真截断案例都是少 1 位；长 2 位以上属于解析器有意截噪声。）

    判据（全部满足才判错）：
      1. 原文「订单编号」标签的**紧邻下一行**（不跨行拼接）存在纯数字串
      2. 该串比解析值长，且**恰好长 1 位**
      3. 该串以解析值为前缀
      4. 该串长度 >= 10（像订单号）
    """
    value = _get(fields, "order_no")
    if _is_blank(value) or not (text or "").strip():
        return
    s = str(value).strip()
    if not s.isdigit() or len(s) < 8:
        return

    lines = _line_index(text)
    for idx, line in enumerate(lines):
        if not any(lb in line for lb in ORDER_NO_LABELS):
            continue
        # 只看标签之后的紧邻 1~2 行，且**逐行**匹配，不跨行拼接
        for j in range(idx + 1, min(len(lines), idx + 3)):
            raw = _strip_copy_mark(lines[j])
            if not raw or not raw.isdigit():
                continue
            if len(raw) < 10:
                continue
            if raw == s:
                break
            if raw.startswith(s) and len(raw) == len(s) + 1:
                report.add(Issue(
                    field="order_no",
                    severity=ERROR,
                    code="order_no_truncated_by_source",
                    message=(
                        f"订单号 {s}（{len(s)} 位）疑似被截断："
                        f"原文为 {raw}（{len(raw)} 位）"
                    ),
                    layer=LAYER_CONTRACT,
                    evidence={
                        "value": s,
                        "length": len(s),
                        "source_candidate": raw,
                        "candidate_len": len(raw),
                    },
                ))
                return
            break


def _check_platform_order_no(fields: Any, rule: dict, rule_name: str,
                             report: ValidationReport) -> None:
    value = _get(fields, "order_no")
    if _is_blank(value):
        return
    s = str(value).strip()
    lo = rule.get("order_no_len_min")
    hi = rule.get("order_no_len_max")

    expected_text = (
        f"{lo}~{hi} 位" if (lo is not None and hi is not None and lo != hi)
        else f"{lo if lo is not None else hi} 位"
    )

    short = lo is not None and len(s) < lo
    long_ = hi is not None and len(s) > hi

    if short:
        # 短于下限 = 明确截断，用更严的级别
        severity = rule.get("order_no_short_severity",
                            rule.get("order_no_len_severity", WARNING))
        report.add(Issue(
            field="order_no",
            severity=severity,
            code="order_no_truncated",
            message=(
                f"平台「{rule_name}」的订单号实测为 {expected_text}，"
                f"本次仅 {len(s)} 位，疑似被截断"
            ),
            layer=LAYER_PLATFORM,
            evidence={"value": s, "length": len(s), "expected": [lo, hi]},
        ))
    elif long_:
        severity = rule.get("order_no_len_severity", WARNING)
        report.add(Issue(
            field="order_no",
            severity=severity,
            code="order_no_len",
            message=(
                f"平台「{rule_name}」的订单号实测为 {expected_text}，"
                f"本次 {len(s)} 位（超长常见于「丨」被 OCR 读成数字）"
            ),
            layer=LAYER_PLATFORM,
            evidence={"value": s, "length": len(s), "expected": [lo, hi]},
        ))


def _check_platform_station(fields: Any, rule: dict, rule_name: str,
                            report: ValidationReport) -> None:
    """站名形态。只告警——纠错文档实测「以站结尾」只有 98.9% 成立，会误杀。"""
    value = _get(fields, "station_name")
    if _is_blank(value):
        return
    s = str(value).strip()
    suffixes = rule.get("station_suffixes") or ()
    if len(s) < STATION_MIN_LEN:
        report.add(Issue(
            field="station_name",
            severity=WARNING,
            code="station_too_short",
            message=f"站名「{s}」长度 {len(s)} < {STATION_MIN_LEN}，可能被截断",
            layer=LAYER_PLATFORM,
            evidence={"value": s, "length": len(s)},
        ))
    elif suffixes and not s.endswith(tuple(suffixes)):
        report.add(Issue(
            field="station_name",
            severity=WARNING,
            code="station_suffix",
            message=(
                f"站名「{s}」不以 {'/'.join(suffixes)} 结尾。"
                "实测有合法例外（如「合成样例宾馆」），仅告警。"
            ),
            layer=LAYER_PLATFORM,
            evidence={"value": s},
        ))


# ---------------------------------------------------------------------------
# 对外主入口
# ---------------------------------------------------------------------------


def validate_order(
    fields: Any,
    ocr_text: str = "",
    *,
    layout_rule: str | None = None,
    platform: str | None = None,
) -> ValidationReport:
    """验证一条已解析的订单。

    Args:
        fields: 解析结果（dataclass / dict），字段名与 `ChargingOrder` 对齐
        ocr_text: 该图片的 OCR 原文（用于幻觉与错位检查）
        layout_rule: 识别规则名（平台）。有对应平台规则时启用第二层校验
        platform: 兼容参数，`layout_rule` 未给时用这个

    Returns:
        ValidationReport。`report.passed` 为 True 表示可以入库。
    """
    name = layout_rule or platform
    report = ValidationReport(layout_rule=name)

    # ---- 第一层：通用契约（永远执行）----
    _check_core_presence(fields, report)
    _check_precision(fields, report)
    _check_paid_amount_red_line(fields, report)
    _check_order_no_not_charger(fields, report)
    _check_amounts_in_text(fields, ocr_text, report)
    _check_strings_in_text(fields, ocr_text, report)
    _check_station_truncation(fields, ocr_text, report)
    _check_order_no_near_label(fields, ocr_text, report)
    _check_reconcile(fields, report)
    _check_total_uses_paid_label(fields, ocr_text, report)
    _check_unit_price_as_fee(fields, ocr_text, report)
    _check_dates(fields, report)
    _check_duration_consistency(fields, report)
    _check_soc(fields, report, ocr_text)
    _check_energy_positive(fields, report)

    # ---- 通用契约：不需要平台，只看原文证据 ----
    # 「丨」误读：判据是原文那行末尾有「复制」，与平台无关。
    # 「订单号截断」：判据是原文该标签附近有更长的、以解析值为前缀的数字串。
    # 2.0 已删除识别规则与专用解析器，拿不到平台名，所以这两条必须在第一层。
    _check_pipe_misread(fields, report, ocr_text)
    _check_order_no_truncated_by_source(fields, ocr_text, report)

    # ---- 第二层：平台格式（仅当调用方显式给了平台名才执行）----
    # ⚠ 2.0 架构下这个分支**通常是空的**（layout_rule 基本为 None）。
    #   保留它只为兼容测试与将来若恢复规则识别时的扩展点；
    #   任何「必须拦」的规则都不能只写在这里，否则会静默失效。
    rule = _platform_rule(name)
    if rule:
        _check_platform_order_no(fields, rule, name, report)
        _check_platform_station(fields, rule, name, report)

    report.checked_fields = [
        f for f in FIELD_PRECISION
        if not _is_blank(_get(fields, f))
    ]
    return report


def normalize_fields(fields: Any) -> dict:
    """把解析结果规整成「已按 DDL 精度 round 过」的字典。

    交接文档坑 7：所有浮点运算结果必须 round。
    这里只做**精度对齐**，不补零、不猜值（红线 8.2.3）。
    """
    out = {}
    for name, places in FIELD_PRECISION.items():
        value = _get(fields, name)
        if value is None:
            continue
        rounded = _round_to(value, places)
        out[name] = rounded if rounded is not None else value
    return out


__all__ = [
    "ERROR", "WARNING", "INFO",
    "LAYER_CONTRACT", "LAYER_PLATFORM",
    "FIELD_PRECISION", "CORE_FIELDS", "RECONCILE_TOLERANCE",
    "TOTAL_ALIASES", "PAID_ALIASES",
    "PLATFORM_RULES", "STATION_MIN_LEN",
    "PIPE_MISREAD_CHARS",
    "Issue", "ValidationReport",
    "validate_order", "normalize_fields",
    "value_in_text", "appears_near_label",
    "strip_pipe_misread",
]
