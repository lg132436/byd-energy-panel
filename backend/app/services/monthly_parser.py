"""比亚迪 APP 月综合统计截图解析器。

依据
----
* 任务书第六章（六、APP 月度统计解析器）
* 阶段 A 验证脚本 `.m2a/parse_verify.py::parse_monthly()` 的实测结论
  （真实 3 张长图：命中 24 / 缺失 6 / 冲突 0）

设计原则（严格遵守任务书 8.1「禁止猜测和自动修正」）
----------------------------------------------------
1. 识别不到就留 None，**绝不**用当前年份/当前时间/推算值填充。
2. `EV里程 = 总里程 - HEV里程` 这类派生值：任务书 6.4 要求「只有确认口径一致才可计算」。
   本解析器**不自动计算**，只在两个值都识别到时记录「可勾稽」提示，
   由上层决定是否采用。
3. `max_speed` 等 APP 独有字段不属于 18 个正式业务字段，
   放扩展数据（`note` 或调用方决定），不进统计。
4. 金额单独标记为「APP 估算值」，与账本费用严格区分（任务书 6.5）。

字段来源（实测截图版式）
------------------------
```
2026-06                    ← 月份
0:269                      ← 总驾驶时长（脏数据，见下）
km
231.52元                   ← 总费用
里程分析
总里程697.0kmHEV里程228.0km  ← 同一行
能耗分析
总耗电100.4kW·h总耗油19.4L   ← 同一行
费用分析
总费用231.52元
电费76.17元/燃油费155.20元   ← 同一行，用 / 分隔
本月之最
134km/h                    ← 最高时速
460.6km                    ← 最长行驶里程
```

已知 OCR 问题（都有应对）
------------------------
* **千分位逗号**：`1,986.9km` → 必须去掉逗号
* **全角逗号**：`1，986.9` → 同样处理
* **O/0、l/1 混淆**：`0:269` 这类 → 驾驶时长在正文里另有 `h` 单位行，
  顶部这个是脏数据，不采信
* **中文混排**：`总里程697.0kmHEV里程228.0km` 挤在一行 → 用非贪婪分割
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any

# ---------------------------------------------------------------------------
# 输出结构
# ---------------------------------------------------------------------------


@dataclass
class ParsedMonthlyReport:
    """一张 APP 月报截图解析出的字段。

    所有字段默认 None —— 识别不到就是 None，绝不猜。
    """

    # ---- MonthlyReport 正式字段（18 个业务字段中可由截图提供的部分）----
    year: int | None = None
    month: int | None = None
    driving_mileage: float | None = None       # 总里程 km
    hev_mileage: float | None = None           # HEV 里程 km
    driving_duration_hours: float | None = None  # 驾驶时长 h
    driving_energy_kwh: float | None = None    # 总耗电 kW·h
    fuel_consumption_l: float | None = None    # 总耗油 L
    app_reference_cost: float | None = None    # APP 总费用（估算值）
    app_electricity_fee: float | None = None   # APP 电费
    app_fuel_fee: float | None = None          # APP 燃油费

    # ---- 派生字段（都由截图上的数字算出来，算一次即可）----
    #
    # ⚠ 2026-11-27（用户）：
    #   「ev_mileage、avg_electric_consumption、avg_fuel_consumption
    #     都只需要解析器算一次就够了」
    #
    # 它们只依赖截图里的数字（总里程/HEV/行驶耗电/耗油），
    # 与充电、加油明细**完全无关**，所以：
    #   · 在解析阶段算一次；
    #   · 入库时写进业务表；
    #   · `monthly_recalc` **不再覆盖**它们（明细变了不该动这些值）。
    #
    #: EV 里程（km）= 总里程 − HEV里程
    ev_mileage: float | None = None
    #: 百公里电耗（kW·h/100km）= 行驶耗电 ÷ EV里程 × 100
    avg_electric_consumption: float | None = None
    #: 百公里油耗（L/100km）= 耗油量 ÷ HEV里程 × 100
    avg_fuel_consumption: float | None = None

    # ---- APP 独有字段（不属于 18 个正式业务字段，放扩展）----
    max_speed_kmh: float | None = None         # 最高行驶车速
    max_trip_km: float | None = None           # 最长行驶里程
    rapid_accel: int | None = None             # 急加速次数
    rapid_decel: int | None = None             # 急减速次数
    rapid_turn: int | None = None              # 急转弯次数
    frequent_lane_change: int | None = None    # 频繁变道次数
    fatigue_driving: int | None = None         # 疲劳驾驶次数/程度
    night_driving: int | None = None           # 夜间驾驶次数
    data_cutoff: str | None = None             # 数据截止日（截图自带的说明）

    # ---- 解析元信息 ----
    data_end_date: str | None = None           # 「数据截止于：07-14」
    warnings: list[str] = field(default_factory=list)
    missing_fields: list[str] = field(default_factory=list)
    #: 费用勾稽校验结果（用户 2026-11-15）。只检测不修正。
    fee_check: dict = field(default_factory=dict)
    #: 是否需要发「费用差额超阈值」通知（fee_check.status == "mismatch"）
    needs_fee_notice: bool = False
    raw_text: str = ""

    def mapped_fields(self) -> dict[str, Any]:
        """MonthlyReport 正式字段部分（用于与数据库比对）。"""
        return {
            "year": self.year,
            "month": self.month,
            "driving_mileage": self.driving_mileage,
            "hev_mileage": self.hev_mileage,
            "ev_mileage": self.ev_mileage,
            "driving_duration_hours": self.driving_duration_hours,
            "driving_energy_kwh": self.driving_energy_kwh,
            "fuel_consumption_l": self.fuel_consumption_l,
            "app_reference_cost": self.app_reference_cost,
            "app_electricity_fee": self.app_electricity_fee,
            "app_fuel_fee": self.app_fuel_fee,
        }

    def extension_fields(self) -> dict[str, Any]:
        """APP 独有字段（不进正式统计，放扩展 JSON）。"""
        return {
            "max_speed_kmh": self.max_speed_kmh,
            "max_trip_km": self.max_trip_km,
            "rapid_accel": self.rapid_accel,
            "rapid_decel": self.rapid_decel,
            "rapid_turn": self.rapid_turn,
            "frequent_lane_change": self.frequent_lane_change,
            "fatigue_driving": self.fatigue_driving,
            "night_driving": self.night_driving,
            "data_end_date": self.data_end_date,
        }

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# 数字解析
# ---------------------------------------------------------------------------

#: OCR 常见误读：O/o、Q、〇 → 0；l/I/丨 → 1
_OCR_DIGIT_MAP = str.maketrans({
    "O": "0", "o": "0", "Q": "0", "〇": "0",
    "l": "1", "I": "1", "丨": "1", "|": "1",
    "，": ",", "．": ".", "。": ".", "·": ".",
})


def norm_digits(s: str) -> str:
    """归一化 OCR 里的数字噪声（只用于数字字段，不改原文）。"""
    return s.translate(_OCR_DIGIT_MAP)


def _repair_thousands_dots(num: str) -> str:
    """修复「OCR 把千分位逗号读成点」的数字串。

    实测案例（2026-11-27，用户丢进 `APP月报告-2` 的 IMG_202610.jpg）::

        真实显示：总里程 1,493.5 km
        OCR 读成：总里程 1.493.5 km     ← 千分位逗号被读成句点

    这类串有**两个及以上**的点，而正常小数只有一个。
    判定规则（按可靠性）：
      * 有 2 个以上点，且**最后一个点后面 1~2 位**，其余点后都是 3 位
        → 最后那个是小数点，前面的都是千分位 → 全部去掉
        例 `1.493.5` → `1493.5`
      * 否则（形态可疑）原样返回，由 float() 自行失败 → 返回 None（不猜）

    Args:
        num: 已去掉单位、只含数字与点的串。

    Returns:
        修复后的串；无法判断时原样返回。
    """
    if num.count(".") <= 1:
        return num
    if num.startswith("-"):
        sign, body = "-", num[1:]
    else:
        sign, body = "", num
    parts = body.split(".")
    if any(not p for p in parts):
        return num                      # 有空段（如 `1..2`），不猜
    # 最后一段必须是 1~2 位（小数部分）
    if not (1 <= len(parts[-1]) <= 2):
        return num
    # 前面的「千分位组」：**第一组 1~3 位**（如 `1.493.5` 的 `1`），
    # 其余每组必须正好 3 位（如 `493`）。这是千分位写法的不变量。
    heads, tail_group = parts[:-1], parts[-1]
    if not heads:
        return num
    if not (1 <= len(heads[0]) <= 3):
        return num
    if not all(len(p) == 3 for p in heads[1:]):
        return num
    return sign + "".join(heads) + "." + tail_group


def to_float(raw: str | None) -> float | None:
    """把 OCR 数字串转 float。

    处理：千分位逗号、全角字符、末尾单位、
    **以及「千分位逗号被读成点」的情况**（见 `_repair_thousands_dots`）。

    解析失败返回 None（不猜 0）。
    """
    if raw is None:
        return None
    s = norm_digits(str(raw)).strip()
    if not s:
        return None
    # 去掉单位和空格，只留数字、点、负号
    m = re.search(r"-?\d[\d,.]*\.?\d*", s)
    if not m:
        return None
    num = m.group(0).replace(",", "")
    num = _repair_thousands_dots(num)
    try:
        v = float(num)
    except ValueError:
        return None
    return v


def to_int(raw: str | None) -> int | None:
    v = to_float(raw)
    return int(v) if v is not None else None


# ---------------------------------------------------------------------------
# 正则
# ---------------------------------------------------------------------------

#: 通用「数字」片段。必须同时容纳三种形态（都在实测样本里出现过）：
#:   `1493.5`    普通小数
#:   `1,493.5`   带千分位逗号
#:   `1.493.5`   **OCR 把千分位逗号读成了点**（用户 2026-11-27 的 IMG_202610.jpg）
#:
#: 旧写法 `[\d,]+\.?\d*` 只能有一个点，遇到 `1.493.5` 会在第二个点前停住，
#: 后面接 `km` 就匹配失败 → 总里程整条取不到。
#: 现在允许多个点，交给 `to_float` 的 `_repair_thousands_dots` 还原。
NUM = r"-?\d[\d,.]*\d|\d"


def num_re(*, suffix: str) -> "re.Pattern[str]":
    """构造「标签 + 数字 + 单位」的正则（数字部分用统一的 NUM 片段）。"""
    return re.compile(rf"{suffix}\s*({NUM})\s*$", re.I)


#: 月份：`2026-06` / `2026年6月` / `2026-6`
RE_YEAR_MONTH = re.compile(r"(20\d{2})\s*[-年/.]\s*(\d{1,2})")

#: 一行里同时出现总里程与 HEV 里程（实测格式）
#: `总里程697.0kmHEV里程228.0km`
RE_TOTAL_HEV = re.compile(
    rf"总里程\s*({NUM})\s*km\s*HEV\s*里程\s*({NUM})\s*km",
    re.I,
)
#: 备用：分两行
RE_TOTAL_ONLY = re.compile(rf"总里程\s*({NUM})\s*km", re.I)
RE_HEV_ONLY = re.compile(rf"HEV\s*里程\s*({NUM})\s*km", re.I)

#: 能耗：`总耗电100.4kW·h总耗油19.4L`
RE_ENERGY_FUEL = re.compile(
    r"总耗电\s*([\d,]+\.?\d*)\s*kW", re.I
)
RE_FUEL_ONLY = re.compile(r"总耗油\s*([\d,]+\.?\d*)\s*L", re.I)

#: 费用：`电费76.17元/燃油费155.20元`
RE_ELEC_FEE = re.compile(r"电费\s*([\d,]+\.?\d*)\s*元")
RE_FUEL_FEE = re.compile(r"燃油费\s*([\d,]+\.?\d*)\s*元")
#: 总费用：`总费用231.52元`
RE_TOTAL_FEE = re.compile(r"总费用\s*([\d,]+\.?\d*)\s*元")

#: 驾驶时长。
#
# ⚠ 实测踩过的坑：截图顶部是「39.5h / 驾驶时长」这种**数值在标签上方**的紧凑版式，
#   且 h 与数字贴得很近。RapidOCR 会把它识别成 `0:269`、`13.24` 这类怪值。
#
# 因此策略改为：**在「驾驶时长」标签的上一行找时长**，而不是全文找 `Nh`。
# 这样既避开顶部脏数据，也不受 h 位置影响。
RE_HOURS_TIGHT = re.compile(r"^(\d{1,3}\.?\d{0,2})\s*h?$", re.I)

#: 顶部区域常见误读：「39.5h」→「0:269」「13.24」
#: 特征是含冒号或纯小数，回落时用它做二次判断
RE_HOURS_LOOSE = re.compile(r"^(\d{1,3})\s*[.:]\s*(\d{1,3})$")

#: 能耗紧凑行：`100.4kW·h+19.4L`
RE_ELEC_FUEL_TIGHT = re.compile(
    r"([\d,]+\.?\d*)\s*kW[·\s]*h?\s*\+\s*([\d,]+\.?\d*)\s*L",
    re.I,
)

#: 最高时速：`134km/h`
RE_MAX_SPEED = re.compile(r"([\d,]+\.?\d*)\s*km/h", re.I)
#: 最长行驶里程：`460.6km`（要排除总里程那一行）
RE_MAX_TRIP = re.compile(r"^([\d,]+\.?\d*)\s*km$", re.I)

#: 急减速 N 次 / 频繁变道 N 次 / 疲劳驾驶
RE_TIMES = re.compile(r"^(\d+)\s*次$")
RE_FATIGUE = re.compile(r"(\d+)\s*次\s*(轻度|中度|重度)?")

#: 数据截止
RE_CUTOFF = re.compile(r"数据截止于[：:]\s*(\d{1,2}-\d{1,2})")


# ---------------------------------------------------------------------------
# 费用勾稽校验（用户 2026-11-15 决定）
# ---------------------------------------------------------------------------

#: 勾稽差额告警阈值（元）。
#:
#: 用户 2026-11-15 明确要求从 0.15 改为 **0.5**。
#:
#: 历史背景（为什么最初是 0.15）：
#:   实测 6 个月真实数据，APP 自身存在舍入差 —— 2026-06 的
#:   「76.17 + 155.20 = 231.37」但总费用显示 231.52，差 0.15。
#:   当时把阈值钉在 0.15，既避开这个 APP 舍入、又能抓到 0.20 的误读。
#:
#: 改为 0.5 后的效果（务必知晓）：
#:   * 0.15~0.49 的识别误差**会被放过**，不再告警；
#:   * 0.50 及以上的误差仍能抓到，例如数字换位 246.19→246.91（+0.72）。
#:   这是「少打扰」与「少漏报」之间的取舍，按用户要求偏向少打扰。
FEE_MISMATCH_TOLERANCE = 0.5

#: 勾稽关系：APP 电费 + APP 燃油费 = APP 总费用
FEE_CHECK_FIELDS = ("app_electricity_fee", "app_fuel_fee", "app_reference_cost")


def check_fee_balance(
    electricity: float | None,
    fuel: float | None,
    total: float | None,
    *,
    tolerance: float = FEE_MISMATCH_TOLERANCE,
) -> dict:
    """校验「APP 电费 + APP 燃油费 = APP 总费用」。

    ⚠ 只检测，**绝不修正**。原因（实测验证）：
      1. 三个数里任一出错都能让等式失衡，但**无法反推是哪个错了**
         （实测：电费多 0.72 和 燃油费少 0.72 都能让等式重新成立，多解）。
      2. 用减法补缺失值会「编造」数据：2026-06 真实案例中
         推导 fuel = 231.52 - 76.17 = 155.35，而真值是 155.20，误差 +0.15。
         这违反任务书 8.1「不得根据金额推算未确认字段」。

    Args:
        electricity: APP 电费。
        fuel: APP 燃油费。
        total: APP 总费用。
        tolerance: 允许的最大差额。

    Returns:
        {
          "status": "ok" | "empty" | "mismatch",
          "diff": 差额（三者齐全时）,
          "tolerance": 阈值,
          "message": 说明文字,
        }
    """
    if electricity is None or fuel is None or total is None:
        return {
            "status": "empty",
            "diff": None,
            "tolerance": tolerance,
            "message": "三项费用不齐全，跳过勾稽校验。",
        }

    s = round(electricity + fuel, 2)
    diff = round(s - total, 2)

    if abs(diff) <= tolerance:
        return {
            "status": "ok",
            "diff": diff,
            "tolerance": tolerance,
            "message": (
                f"APP 电费({electricity}) + 燃油费({fuel}) = {s}，"
                f"与总费用({total}) 差 {diff:+.2f}，在容差 {tolerance} 内。"
            ),
        }

    return {
        "status": "mismatch",
        "diff": diff,
        "tolerance": tolerance,
        "message": (
            f"APP 电费({electricity}) + 燃油费({fuel}) = {s}，"
            f"与总费用({total}) 相差 {diff:+.2f}，超过容差 {tolerance} 元。"
            f"可能是 OCR 识别错误，请人工核对原图。"
        ),
    }


# ---------------------------------------------------------------------------
# 驾驶时长定位
# ---------------------------------------------------------------------------


def _find_hours(lines: list[str], warnings: list[str]) -> float | None:
    """定位「驾驶时长」的数值。

    实测版式（数值在标签**上方**）：
        ```
        39.5h                 ← 值
        驾驶时长              ← 标签
        ```
    OCR 对此处识别不稳定，常见误读：
        * `39.5h`  → `0:269`（h 被吞、小数变冒号）
        * `115.9h` → `13.24`（小数点和 h 都被误读）

    策略（从严到宽，命中即止）：
        1. 找「驾驶时长」标签 → 取**紧邻上一行**
        2. 上一行若形如 `Nh` 或纯数字 → 采信
        3. 若形如 `a:b`（OCR 把小数当冒号）→ 拼接为 `a.b` 再判断
        4. 全文兜底：整行只匹配 `Nh` 且值在合理范围（0 < v < 1000）

    绝不猜：都对不上就返回 None 并记警告。
    """
    # 1) 标签上方取值
    for i, ln in enumerate(lines):
        if "驾驶时长" not in ln:
            continue
        # 上一行（可能是纯值，也可能值+其他文字）
        for back in (1, 2):
            if i - back < 0:
                continue
            prev = lines[i - back].strip()
            if not prev:
                continue
            # 2) 形如 39.5h / 39.5 / 115.9
            m = RE_HOURS_TIGHT.match(prev)
            if m:
                v = to_float(m.group(1))
                if v is not None and 0 < v < 1000:
                    return v
            # 3) 形如 0:269 / 13.24 —— OCR 把「39.5h」误读
            #
            # 实测：`39.5h` → `0:269`
            #   「3」读成「0:2」，「9.5」读成「69」——
            #   这种误读**无法可靠还原成正确数值**，绝不能猜。
            # 但有一种情况可用：形如 `NN.N` 的纯小数（如 `13.24`），
            #   若「驾驶时长」标签上方就是它，且值在合理范围，则采信。
            m = re.fullmatch(r"(\d{1,3}\.\d{1,2})", prev)
            if m:
                v = to_float(m.group(1))
                if v is not None and 0 < v < 1000:
                    return v
            if RE_HOURS_LOOSE.match(prev):
                warnings.append(
                    f"「驾驶时长」上方识别为 {prev!r}（疑似「N.Nh」被误读成含冒号的形式），"
                    f"无法可靠还原，时长留空待人工确认。"
                )
                break

    # 4) 全文兜底：整行形如 Nh
    for ln in lines:
        m = RE_HOURS_TIGHT.match(ln.strip())
        if m and "h" in ln.lower():
            v = to_float(m.group(1))
            if v is not None and 0 < v < 1000:
                return v

    warnings.append("未识别到驾驶时长。")
    return None


# ---------------------------------------------------------------------------
# 主解析函数
# ---------------------------------------------------------------------------


def parse_monthly_report(text: str) -> ParsedMonthlyReport:
    """解析一张 APP 月报截图的 OCR 文本。

    Args:
        text: OCR 识别出的全文（按行分隔）。

    Returns:
        ParsedMonthlyReport；识别不到的字段为 None。
    """
    out = ParsedMonthlyReport(raw_text=text)
    warnings = out.warnings

    if not text or not text.strip():
        warnings.append("OCR 文本为空，全部字段留空。")
        out.missing_fields = list(out.mapped_fields())
        return out

    # 用 NFKC 归一化（全角数字 → 半角），但保留原文
    norm_text = unicodedata.normalize("NFKC", text)
    lines = [ln.strip() for ln in norm_text.splitlines() if ln.strip()]

    # ---------- 月份 ----------
    # 只在开头几行找，避免把「数据截止于 07-14」误判成月份
    head = "\n".join(lines[:6])
    m = RE_YEAR_MONTH.search(head)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        if 2000 <= y <= 2100 and 1 <= mo <= 12:
            out.year, out.month = y, mo
        else:
            warnings.append(f"月份「{m.group(0)}」超范围，留空。")
    if out.month is None:
        # 全文再找一次（有些截图月份在中间）
        for ln in lines:
            mm = RE_YEAR_MONTH.search(ln)
            if mm:
                y, mo = int(mm.group(1)), int(mm.group(2))
                if 2000 <= y <= 2100 and 1 <= mo <= 12:
                    out.year, out.month = y, mo
                    break
    if out.month is None:
        warnings.append("未识别到月份（年-月），需人工确认。任务书 6.4：不得用文件名或当前时间代替。")

    # ---------- 里程 ----------
    joined = "\n".join(lines)
    m = RE_TOTAL_HEV.search(joined)
    if m:
        out.driving_mileage = to_float(m.group(1))
        out.hev_mileage = to_float(m.group(2))
    else:
        m1 = RE_TOTAL_ONLY.search(joined)
        if m1:
            out.driving_mileage = to_float(m1.group(1))
        m2 = RE_HEV_ONLY.search(joined)
        if m2:
            out.hev_mileage = to_float(m2.group(1))
        if out.driving_mileage is None:
            warnings.append("未识别到总里程。")

    # ---------- 能耗 ----------
    # 优先匹配紧凑行 `100.4kW·h+19.4L`（顶部汇总卡片）
    m = RE_ELEC_FUEL_TIGHT.search(joined)
    if m:
        out.driving_energy_kwh = to_float(m.group(1))
        out.fuel_consumption_l = to_float(m.group(2))
    else:
        m = RE_ENERGY_FUEL.search(joined)
        if m:
            out.driving_energy_kwh = to_float(m.group(1))
        m = RE_FUEL_ONLY.search(joined)
        if m:
            out.fuel_consumption_l = to_float(m.group(1))

    # ---------- 费用 ----------
    m = RE_TOTAL_FEE.search(joined)
    if m:
        out.app_reference_cost = to_float(m.group(1))
    m = RE_ELEC_FEE.search(joined)
    if m:
        out.app_electricity_fee = to_float(m.group(1))
    m = RE_FUEL_FEE.search(joined)
    if m:
        out.app_fuel_fee = to_float(m.group(1))

    # ---------- 驾驶时长 ----------
    # 版式是「数值在标签上方」： 39.5h / 驾驶时长
    # 所以先定位「驾驶时长」标签，再取它上一行/同一行前部
    out.driving_duration_hours = _find_hours(lines, warnings)

    # ---------- 本月之最 ----------
    m = RE_MAX_SPEED.search(joined)
    if m:
        out.max_speed_kmh = to_float(m.group(1))
    for ln in lines:
        mt = RE_MAX_TRIP.match(ln)
        if mt:
            v = to_float(mt.group(1))
            # 排除与总里程相同的值（那是里程分析里的刻度）
            if v is not None and (out.driving_mileage is None or abs(v - out.driving_mileage) > 0.01):
                out.max_trip_km = v
                break

    # ---------- 驾驶行为次数 ----------
    # 版式：先一行「N次」，下一行是行为名称（急减速/频繁变道/疲劳驾驶）
    for i, ln in enumerate(lines):
        mt = RE_TIMES.match(ln)
        if not mt:
            continue
        n = int(mt.group(1))
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if "急减速" in nxt and out.rapid_decel is None:
            out.rapid_decel = n
        elif "急加速" in nxt and out.rapid_accel is None:
            out.rapid_accel = n
        elif "急转弯" in nxt and out.rapid_turn is None:
            out.rapid_turn = n
        elif "变道" in nxt and out.frequent_lane_change is None:
            out.frequent_lane_change = n
        elif "疲劳" in nxt and out.fatigue_driving is None:
            out.fatigue_driving = n
    # 疲劳驾驶可能是「1次中度」这种合在一行的
    for ln in lines:
        if "疲劳驾驶" in ln:
            mf = RE_FATIGUE.search(ln)
            if mf and out.fatigue_driving is None:
                out.fatigue_driving = int(mf.group(1))

    # ---------- 数据截止 ----------
    m = RE_CUTOFF.search(joined)
    if m:
        out.data_end_date = m.group(1)

    # ---------- 派生字段：EV 里程 与 百公里电耗 ----------
    #
    # 用户 2026-11-27 确认口径成立，改为**自动计算**（原来只告警不填）。
    #
    # 口径（与 monthly_recalc 的 DERIVED_FIELDS 完全一致，两处必须同源）：
    #   ev_mileage               = 总里程 − HEV里程
    #   avg_electric_consumption = 行驶耗电 ÷ EV里程 × 100
    #
    # 实测案例（IMG_202610.jpg）：
    #   总里程 1493.5、HEV 322.0 → EV = 1171.5
    #   行驶耗电 279.7 ÷ 1171.5 × 100 = 23.87603
    #
    # ⚠ 只在**两个输入都有值**时才算：
    #   · 缺总里程或 HEV → 算不出 EV，保持 None（不猜）
    #   · EV 为 0 → 除零，保持 None
    #   · 图里若直接给了 ev_mileage，以图为准，不覆盖
    #   · 所有结果 round(…, 5)，与 ENERGY_3 精度一致（坑 7：浮点必须有尾巴处理）
    if out.ev_mileage is None and out.driving_mileage is not None \
            and out.hev_mileage is not None:
        ev = round(float(out.driving_mileage) - float(out.hev_mileage), 5)
        if ev > 0:
            out.ev_mileage = ev

    if out.avg_electric_consumption is None and out.driving_energy_kwh is not None \
            and out.ev_mileage not in (None, 0):
        out.avg_electric_consumption = round(
            float(out.driving_energy_kwh) / float(out.ev_mileage) * 100, 5
        )

    # 百公里油耗 = 耗油量 ÷ HEV里程 × 100（2026-11-27 补上）
    #
    # 用户：「avg_fuel_consumption 也不用覆盖，因为也是 OCR 来的数据」
    # 之前这个字段只有 monthly_recalc 在算，解析器没算 —— 现在移过来了，
    # 与 avg_electric_consumption 保持对称（都只算一次）。
    #
    # ⚠ 判据同电耗：两个输入都有值、HEV 不为 0 才算；round(…,5)。
    #   2026-09 那种 HEV=0 的月份（纯电行驶）→ 保持 None（除零无意义）。
    if out.avg_fuel_consumption is None and out.fuel_consumption_l is not None \
            and out.hev_mileage not in (None, 0):
        out.avg_fuel_consumption = round(
            float(out.fuel_consumption_l) / float(out.hev_mileage) * 100, 5
        )

    # ---------- 缺失清单 ----------
    for name, value in out.mapped_fields().items():
        if value is None:
            out.missing_fields.append(name)

    # ---------- 费用勾稽校验（用户 2026-11-15 决定：加 warning + 超阈值发通知）----------
    out.fee_check = check_fee_balance(
        out.app_electricity_fee, out.app_fuel_fee, out.app_reference_cost
    )
    if out.fee_check["status"] == "mismatch":
        # 只记 warning，不改任何值（实测：多解，无法反推是哪个数错了）
        warnings.append(out.fee_check["message"])
    out.needs_fee_notice = out.fee_check["status"] == "mismatch"

    if out.driving_mileage is not None and out.hev_mileage is not None:
        # 2026-11-27：口径已确认，改为自动计算（见上方「派生字段」段）。
        # 这里只留一条 info 级说明，让后台能看出这两个值是算出来的、不是图里读的。
        warnings.append(
            f"EV 里程按「总里程({out.driving_mileage}) - HEV里程({out.hev_mileage})」"
            f"自动计算为 {out.ev_mileage}；百公里电耗按「行驶耗电 ÷ EV里程 × 100」"
            f"计算为 {out.avg_electric_consumption}。"
        )

    return out


def fee_mismatch_notice_payload(
    report: ParsedMonthlyReport,
    *,
    source_id: int | None = None,
) -> dict | None:
    """生成「APP 三项费用差额超阈值」的通知 payload。

    用户 2026-11-15 决定：差额超阈值时发通知中心，转人工核对原图。

    只在 `needs_fee_notice` 为真时返回内容，否则返回 None。
    通知里**不给出任何"推测的正确值"** —— 实测证明无法反推是哪个数错了。
    """
    if not report.needs_fee_notice:
        return None

    fc = report.fee_check or {}
    el = report.app_electricity_fee
    fu = report.app_fuel_fee
    tot = report.app_reference_cost
    s = round((el or 0) + (fu or 0), 2)
    diff = fc.get("diff")
    month_label = (
        f"{report.year}-{report.month:02d}"
        if report.year and report.month
        else "（月份未识别）"
    )

    return {
        "category": "monthly_fee_mismatch",
        "severity": "warning",
        "title": f"{month_label} APP 三项费用差额超阈值",
        # 明确说明「只提示、不自动修正」，避免用户误以为系统改了数
        "message": (
            f"APP 电费({el}) + 燃油费({fu}) = {s}，"
            f"与 APP 总费用({tot}) 相差 {diff:+.2f} 元，"
            f"超过容差 {fc.get('tolerance')} 元。"
            f"可能是 OCR 识别错误（如数字换位、形近字混淆），请人工核对原图后修正。"
            f"系统未自动修改任何数据。"
        ),
        "source_type": "monthly_report",
        "source_id": source_id,
        "detail": {
            "month": month_label,
            "app_electricity_fee": el,
            "app_fuel_fee": fu,
            "app_reference_cost": tot,
            "sum_of_two": s,
            "diff": diff,
            "tolerance": fc.get("tolerance"),
            "note": (
                "仅检测不修正：三个数里任一出错都能让等式失衡，"
                "但无法反推是哪个数错了（多解）。"
            ),
        },
    }


__all__ = [
    "ParsedMonthlyReport",
    "parse_monthly_report",
    "check_fee_balance",
    "fee_mismatch_notice_payload",
    "FEE_MISMATCH_TOLERANCE",
    "to_float",
    "to_int",
    "norm_digits",
]
