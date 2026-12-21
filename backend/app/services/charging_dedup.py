"""充电订单去重检测。

依据
----
任务书第九章「重复检测与安全入库」+ 5.5「充电订单去重」：

  优先级 1：充电单号完全一致            → 强重复候选
  优先级 2：没有订单编号时，组合比较日期、订单金额、充电电量
  优先级 3：辅助比较开始时间、结束时间、充电时长、充电站、电桩编号

  约束（任务书原文）：
  * 没有订单编号的记录允许为空，不得因此判为异常。
  * 人工录入时间的记录不能只凭开始时间去重。
  * 金额和电量必须考虑数据库精度、OCR 小数点错误及合理容差。
  * 组合字段高度相似但无法确认时标记为**疑似重复**，进入人工审核。
  * **不得静默删除任何记录。**
  * 重复检测必须说明命中依据，便于人工比较原记录与新识别结果。

实测依据（73 张真实截图）
------------------------
* 存在同一订单的两张截图：
    mmexport1764221570836 与 Screenshot_20251127_000000
  解析后 order_no 相同（2511273234547651），14 个核心字段一致，
  只有 station_name / charger_id 一个缺失一个完整；两张图 SHA256 不同。
  这正是「图片不同、业务记录相同」的情况 —— 由本模块的优先级 1 命中。
* 19/73 张没有订单编号，用「金额+电量+日期」组合能唯一识别（实测 0 组误撞）。

设计原则
--------
* 只做「判定」，不做「删除」。返回判定结果 + 命中依据，由调用方/人工决定。
* 任何不确定的情况一律降级为 `suspect`（疑似），不给 `duplicate`（确认重复）。
* 每个判定都带 `reasons`，写明命中了哪几条规则、哪些字段相同/不同。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Iterable, Protocol

# --- 比较容差（实测校准）------------------------------------------------
# 金额：账本 MONEY_2 存 2 位；OCR 也是 2 位。留 0.02 覆盖四舍五入。
AMOUNT_TOL = 0.02
# 电量：账本 ENERGY_3(Numeric(16,6))；OCR 4 位小数。留 0.01 度。
ENERGY_TOL = 0.01
# 单价：账本 3~5 位。留 0.005。
PRICE_TOL = 0.005
# 时间：人工录入可能有几分钟误差，但**不能只凭时间判定**，仅作辅助。
TIME_TOL_MINUTES = 3

# 判定等级
CONFIRMED = "confirmed_duplicate"   # 强重复（订单编号一致）
SUSPECT = "suspect_duplicate"       # 疑似（组合字段高度相似）
NEW = "new"                         # 新记录
UNKNOWN = "unknown"                 # 信息不足，无法判定


@dataclass
class DedupCandidate:
    """一条命中记录及其依据。"""

    record_id: int | None          # 数据库里的充电记录 ID（None 表示只是候选池里的其他图）
    level: str                     # confirmed / suspect
    reasons: list[str] = field(default_factory=list)
    matched_fields: list[str] = field(default_factory=list)
    differing_fields: list[str] = field(default_factory=list)
    # 供人工对比用的双方快照
    left: dict[str, Any] = field(default_factory=dict)
    right: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "record_id": self.record_id,
            "level": self.level,
            "reasons": self.reasons,
            "matched_fields": self.matched_fields,
            "differing_fields": self.differing_fields,
            "left": {k: _jsonable(v) for k, v in self.left.items()},
            "right": {k: _jsonable(v) for k, v in self.right.items()},
        }


@dataclass
class DedupResult:
    """一张图（或一条待入库记录）的去重结论。"""

    verdict: str                                    # confirmed / suspect / new / unknown
    candidates: list[DedupCandidate] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    @property
    def should_require_review(self) -> bool:
        """是否必须进人工审核。

        任务书要求「疑似重复进入人工审核」，
        confirmed 也必须审核（不得静默删除/静默合并）。
        """
        return self.verdict in (CONFIRMED, SUSPECT, UNKNOWN)

    def as_dict(self) -> dict:
        return {
            "verdict": self.verdict,
            "should_require_review": self.should_require_review,
            "reasons": self.reasons,
            "candidates": [c.as_dict() for c in self.candidates],
        }


class _OrderLike(Protocol):
    """待比较对象的最小接口：既可以是 ORM 行，也可以是解析结果。"""

    order_no: Any
    charge_date: Any
    start_time: Any
    end_time: Any
    total_amount: Any
    energy_kwh: Any
    unit_price: Any
    duration_minutes: Any
    station_name: Any
    charger_id: Any


def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _get(obj: Any, name: str) -> Any:
    """兼容 ORM 对象 / dict / dataclass。"""
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _num_equal(a: Any, b: Any, tol: float) -> bool:
    if a is None or b is None:
        return False
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return False


def _same_day(a: Any, b: Any) -> bool:
    """只比日期部分（账本 charge_date 是 00:00:00，OCR 是纯日期）。"""
    if a is None or b is None:
        return False
    da = a.date() if isinstance(a, datetime) else a
    db = b.date() if isinstance(b, datetime) else b
    return da == db


def _minutes(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def compare_pair(left: Any, right: Any) -> tuple[str, list[str], list[str], list[str]]:
    """比较两条充电记录。

    Returns:
        (level, reasons, matched_fields, differing_fields)
        level ∈ {confirmed, suspect, "", ""}；空串表示不构成重复。

    判定逻辑严格按任务书 5.5 的三级优先级。
    """
    reasons: list[str] = []
    matched: list[str] = []
    differing: list[str] = []

    lno = (_get(left, "order_no") or "").strip() if _get(left, "order_no") else None
    rno = (_get(right, "order_no") or "").strip() if _get(right, "order_no") else None

    # ---------- 优先级 1：订单编号完全一致 → 强重复 ----------
    if lno and rno and lno == rno:
        matched.append("order_no")
        reasons.append(f"充电单号完全一致（{lno}）→ 强重复候选。")

        # 附带列出其它字段的异同，方便人工确认
        for name, label in (
            ("total_amount", "订单总额"), ("energy_kwh", "充电电量"),
            ("start_time", "开始时间"), ("station_name", "充电站"),
            ("charger_id", "电桩编号"),
        ):
            lv, rv = _get(left, name), _get(right, name)
            if name in ("total_amount", "energy_kwh"):
                if lv is None or rv is None:
                    # 一方缺失也要记下来：人工需要知道哪张图信息更全
                    differing.append(name)
                    reasons.append(
                        f"{label}一方缺失（{lv if lv is not None else rv}），"
                        f"可能是截图未包含该区域。"
                    )
                    continue
                if _num_equal(lv, rv, AMOUNT_TOL if name == "total_amount" else ENERGY_TOL):
                    matched.append(name)
                else:
                    differing.append(name)
                    reasons.append(f"{label}不同：{lv} vs {rv}（同为该单号，需人工确认是否录入错误）。")
            elif name in ("station_name", "charger_id"):
                if lv is not None and rv is not None and str(lv) == str(rv):
                    matched.append(name)
                else:
                    differing.append(name)
                    if lv is None or rv is None:
                        reasons.append(
                            f"{label}一方缺失（有值的一方：{lv if lv is not None else rv}），"
                            f"保留有值的一方即可，不算冲突。"
                        )
                    else:
                        reasons.append(f"{label}不同：{lv} vs {rv}。")
            else:
                # 开始时间：只做辅助展示
                if isinstance(lv, datetime) and isinstance(rv, datetime):
                    delta = abs((lv - rv).total_seconds()) / 60
                    if delta <= TIME_TOL_MINUTES:
                        matched.append(name)
                    else:
                        differing.append(name)
                        reasons.append(f"{label}不同：{lv} vs {rv}（相差 {delta:.0f} 分钟）。")

        if differing:
            reasons.append("单号一致但存在字段差异，按「不得静默合并」原则交人工确认。")
        return CONFIRMED, reasons, matched, differing

    # ---------- 优先级 2：组合比较（日期 + 金额 + 电量）----------
    # 历史记录没有订单编号是允许的，不能因此判异常。
    # 所以没有编号时继续用组合规则，而不是直接返回「不重复」。
    combo_hits = 0

    if _same_day(_get(left, "charge_date"), _get(right, "charge_date")):
        matched.append("charge_date")
        combo_hits += 1
    else:
        differing.append("charge_date")

    if _num_equal(_get(left, "total_amount"), _get(right, "total_amount"), AMOUNT_TOL):
        matched.append("total_amount")
        combo_hits += 1
    else:
        differing.append("total_amount")

    if _num_equal(_get(left, "energy_kwh"), _get(right, "energy_kwh"), ENERGY_TOL):
        matched.append("energy_kwh")
        combo_hits += 1
    else:
        differing.append("energy_kwh")

    # 任务书：金额和电量必须同时匹配才有资格谈「重复」；
    # 只有日期相同显然不够（同一天可能充多次）。
    amounts_both_match = (
        "total_amount" in matched and "energy_kwh" in matched
    )

    if not amounts_both_match:
        return "", [], matched, differing

    # ---------- 优先级 3：辅助字段（只能加强，不能单独定罪）----------
    aux_matched = 0
    aux_checked = 0

    for name, label, tol in (
        ("unit_price", "单价", PRICE_TOL),
    ):
        lv, rv = _get(left, name), _get(right, name)
        if lv is not None and rv is not None:
            aux_checked += 1
            if _num_equal(lv, rv, tol):
                matched.append(name)
                aux_matched += 1
            else:
                differing.append(name)

    for name, label in (("start_soc", "起始SOC"), ("end_soc", "结束SOC")):
        lv, rv = _get(left, name), _get(right, name)
        if lv is not None and rv is not None:
            aux_checked += 1
            if _num_equal(lv, rv, 0.5):
                matched.append(name)
                aux_matched += 1
            else:
                differing.append(name)

    for name, label in (("station_name", "充电站"), ("charger_id", "电桩编号")):
        lv, rv = _get(left, name), _get(right, name)
        if lv is not None and rv is not None:
            aux_checked += 1
            if str(lv) == str(rv):
                matched.append(name)
                aux_matched += 1
            else:
                differing.append(name)
        elif lv is not None or rv is not None:
            # 一方缺失：记录差异，但不算「冲突」，也不计入 aux_checked
            # （截图是否包含该区域属于信息完整度问题，不代表不是同一单）
            differing.append(name)

    # 开始时间只作辅助（任务书：不能只凭开始时间去重）
    ls, rs = _get(left, "start_time"), _get(right, "start_time")
    if isinstance(ls, datetime) and isinstance(rs, datetime):
        aux_checked += 1
        delta = abs((ls - rs).total_seconds()) / 60
        if delta <= TIME_TOL_MINUTES:
            matched.append("start_time")
            aux_matched += 1
        else:
            differing.append("start_time")

    reasons.append(
        f"日期 + 金额 + 电量 全部一致（金额 {_get(left, 'total_amount')}、"
        f"电量 {_get(left, 'energy_kwh')}）→ 组合去重命中。"
    )
    if aux_checked:
        reasons.append(f"辅助字段 {aux_matched}/{aux_checked} 项一致。")

    # 双方都有编号但不同：
    # 2026-12-16 用户要求：不能直接判「不同记录」——若日期 + 金额 + 电量 + 站点
    # 等核心字段全同（实测 #44 与 #261：订单号一为 36 位、一为 20 位，其余字段
    # 完全一致），必须降级为疑似重复转人工确认（可能是订单号被截取或录入不一致）。
    if lno and rno and lno != rno:
        lst, rst = _get(left, "station_name"), _get(right, "station_name")
        station_conflict = (
            lst is not None and rst is not None and str(lst) != str(rst)
        )
        if "charge_date" not in matched or station_conflict:
            reasons.append(
                f"双方都有订单编号且不同（{lno} vs {rno}），"
                "且核心字段（日期/充电站）存在差异，判定为不同记录。"
            )
            return "", reasons, matched, differing
        reasons.append(
            f"双方都有订单编号且不同（{lno} vs {rno}），但日期 + 金额 + 电量"
            "等核心字段全部一致 → 疑似重复（可能是同一订单的订单号被截取或"
            "录入不一致），转人工确认，不直接判为不同记录。"
        )
        return SUSPECT, reasons, matched, differing

    # 金额+电量+日期全同 → 至少是疑似重复；辅助字段也全同则更确信，但仍标 suspect
    # （因为同一天同金额同电量理论上可能重复充电，必须人工确认）
    if aux_checked and aux_matched == aux_checked:
        reasons.append("辅助字段也全部一致，高度疑似同一订单（仍需人工确认，不静默合并）。")
        return SUSPECT, reasons, matched, differing

    reasons.append("核心组合字段一致但辅助字段有差异，标记为疑似重复交人工审核。")
    return SUSPECT, reasons, matched, differing


def detect_duplicate(
    target: Any,
    pool: Iterable[Any],
    id_of: Any = None,
) -> DedupResult:
    """在一批已有记录里查 target 是否重复。

    Args:
        target: 待判定的解析结果或记录。
        pool: 已有记录集合（ORM 行 / dict / dataclass 均可）。
        id_of: 从 pool 元素取 ID 的函数，默认取 `.id`。

    Returns:
        DedupResult；verdict 为 confirmed / suspect / new / unknown。

    刻意不返回「删除建议」：任务书要求不得静默删除，只能标记 + 交人工。
    """
    if id_of is None:
        id_of = lambda obj: _get(obj, "id")  # noqa: E731

    candidates: list[DedupCandidate] = []
    general_reasons: list[str] = []

    t_amt = _get(target, "total_amount")
    t_kwh = _get(target, "energy_kwh")
    t_no = _get(target, "order_no")

    if t_amt is None and t_kwh is None and not t_no:
        return DedupResult(
            verdict=UNKNOWN,
            reasons=[
                "关键字段（订单编号 / 订单总额 / 充电电量）全部缺失，无法做重复检测，"
                "必须人工判断。",
            ],
        )

    for item in pool:
        level, reasons, matched, differing = compare_pair(target, item)
        if level not in (CONFIRMED, SUSPECT):
            continue
        candidates.append(
            DedupCandidate(
                record_id=id_of(item),
                level=level,
                reasons=reasons,
                matched_fields=matched,
                differing_fields=differing,
                left={
                    "order_no": _get(target, "order_no"),
                    "charge_date": _get(target, "charge_date"),
                    "start_time": _get(target, "start_time"),
                    "total_amount": t_amt,
                    "energy_kwh": t_kwh,
                    "station_name": _get(target, "station_name"),
                },
                right={
                    "order_no": _get(item, "order_no"),
                    "charge_date": _get(item, "charge_date"),
                    "start_time": _get(item, "start_time"),
                    "total_amount": _get(item, "total_amount"),
                    "energy_kwh": _get(item, "energy_kwh"),
                    "station_name": _get(item, "station_name"),
                },
            )
        )

    if not candidates:
        general_reasons.append("未命中任何重复规则，判定为新记录。")
        return DedupResult(verdict=NEW, reasons=general_reasons)

    has_confirmed = any(c.level == CONFIRMED for c in candidates)
    verdict = CONFIRMED if has_confirmed else SUSPECT
    general_reasons.append(
        f"命中 {len(candidates)} 条候选（{'强重复' if has_confirmed else '疑似重复'}），"
        f"按任务书要求保留全部依据、交人工确认，不自动删除或合并。"
    )
    return DedupResult(verdict=verdict, candidates=candidates, reasons=general_reasons)


def detect_duplicates_within(items: Iterable[Any], id_of: Any = None) -> list[DedupResult]:
    """在一批待入库结果**内部**检测互相重复。

    用途：一次提交多张图时，图 A 与图 B 可能是同一订单的两张截图
    （实测 mmexport1764221570836 与 Screenshot_20251127_000000 就是）。
    这时数据库里还没有任何一条，光跟库比对是查不出来的。
    """
    items = list(items)
    if id_of is None:
        id_of = lambda obj: _get(obj, "id") or _get(obj, "file_name")  # noqa: E731
    results: list[DedupResult] = []
    for i, target in enumerate(items):
        others = [x for j, x in enumerate(items) if j != i]
        results.append(detect_duplicate(target, others, id_of=id_of))
    return results


__all__ = [
    "CONFIRMED",
    "SUSPECT",
    "NEW",
    "UNKNOWN",
    "DedupCandidate",
    "DedupResult",
    "compare_pair",
    "detect_duplicate",
    "detect_duplicates_within",
]
