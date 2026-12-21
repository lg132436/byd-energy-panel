"""充电订单的备注自动标注（用户 2026-11-17 定稿）。

背景
----
`note` 字段是**人工备注**，程序只允许在两种情况下追加内容，且**只能追加、不能覆盖**：

1. `7kw` —— 靠「充电度数 + 时长」计算出的平均功率落在 7kW 慢充窗口内
2. `闪充` —— OCR 文本里存在一行整行等于 `比亚迪闪充`

⚠ 除此之外，程序**不得向 note 写入任何东西**。
   原来把扩展字段（终端名/支付方式/车牌…）序列化成 JSON 塞进 note 的做法，
   用户 2026-11-17 明确要求**去掉**（方案 C：直接丢弃这些扩展字段）。

判定公式（用户定的，经 247 条真实数据校准）
-------------------------------------------
    门槛（两条都要满足，否则不标 7kw）
        energy_kwh       >= 5     低于 5 度平均功率不可信
        duration_minutes >= 20    20 分钟内必是快充，走不到慢充判定

    平均功率
        power = energy_kwh / (duration_minutes / 60)

    判定窗口
        4.00 <= power <= 8.24 kW
        等价于 ratio = 7 / power 落在 0.85 ~ 1.75

窗口为什么这么宽：边充电边开空调（分流 1~2 kW）、电池温控、SOC 末端降速
都会让充进电池的度数变少、耗时变长；桩输出偏高或计量误差又可能略快。
实测 15 条人工标注的 7kw 记录，功率 6.62~7.19 kW、时长 90~319 分钟，
全部落在窗口内。

实测依据（用生产库 247 条验证）
-------------------------------
    度数>=5 时长>=20 功率4.0~8.24 -> 命中 15 条，与人工标注 15/15 完全一致，零误判。
    短时记录（<60 分钟）共 224 条，功率 2.38~78.8 kW，只有 1 条落在窗口附近
    （#140 0.37 度/1 分钟/22.2 kW，被窗口挡住），说明短时都是快充。
"""

from __future__ import annotations

#: 标 7kw 的最小充电度数（度）
MIN_KWH = 5.0
#: 标 7kw 的最小时长（分钟）
MIN_MINUTES = 20.0
#: 平均功率窗口下限（kW）
POWER_LO = 4.00
#: 平均功率窗口上限（kW）
POWER_HI = 8.24
#: 浮点比较容差。
#: ⚠ 必须有：`4.0 度 / 60 分钟` 算出来是 4.0000000000000009 这类值，
#: 严格比较会把边界点判到窗口外。用户给的边界是「4.00 ~ 8.24 含端点」，
#: 用 1e-9 的容差既包含端点又不影响实际判定（功率相差 1e-9 kW 无意义）。
POWER_EPS = 1e-9

#: 备注里代表「7kW 慢充」的词
TAG_7KW = "7kw"
#: 备注里代表「闪充订单」的词
TAG_FLASH = "闪充"
#: OCR 文本里判定「闪充」的整行字面量
FLASH_LINE = "比亚迪闪充"
#: 多个标签之间的分隔符
NOTE_SEP = "，"


def is_7kw(
    energy_kwh: float | None,
    duration_minutes: float | None,
) -> bool:
    """按「度数 + 时长」判断是否属于 7kW 慢充。

    两个门槛都满足、且平均功率落在 4.00~8.24 kW 才算。

    Args:
        energy_kwh: 充电度数；None / 0 / 负数 → 直接 False
        duration_minutes: 充电时长（分钟）；None / <=0 → 直接 False

    Returns:
        True 表示应标注 ``7kw``。
    """
    if energy_kwh is None or duration_minutes is None:
        return False
    try:
        kwh = float(energy_kwh)
        minutes = float(duration_minutes)
    except (TypeError, ValueError):
        return False

    # 门槛：度数、时长都要够，否则功率不可信
    if kwh < MIN_KWH or minutes < MIN_MINUTES:
        return False

    hours = minutes / 60.0
    if hours <= 0:
        return False

    power = kwh / hours
    return (POWER_LO - POWER_EPS) <= power <= (POWER_HI + POWER_EPS)


def has_flash_line(raw_text: str | None) -> bool:
    """OCR 文本里是否存在一行**整行等于** `比亚迪闪充`。

    用整行全等（与 M-45 的特征词匹配口径一致），不做子串搜索：
    子串会把「比亚迪闪充站」之类的场景也命中，语义过宽。

    Args:
        raw_text: OCR 原始文本（保留换行）。

    Returns:
        True 表示应标注 ``闪充``。
    """
    if not raw_text:
        return False
    target = FLASH_LINE
    for raw in str(raw_text).splitlines():
        # 与 layout_rules._normalize 一致：去掉所有空白再比
        if "".join(raw.split()) == target:
            return True
    return False


def build_note(
    *,
    base_note: str | None,
    energy_kwh: float | None,
    duration_minutes: float | None,
    raw_text: str | None,
) -> str | None:
    """算出最终要写进 `note` 的值。

    **只追加、不覆盖**（用户红线：程序不得删除或改写已有备注）：

        base=None     + 7kw     -> "7kw"
        base="7kw"    + 闪充    -> "7kw，闪充"
        base="闪充"   + 7kw     -> "闪充，7kw"
        base="人工备注" + 7kw   -> "人工备注，7kw"
        base="7kw"    + 7kw     -> "7kw"          （去重，不重复追加）

    Args:
        base_note: 已有备注（OCR 新建订单时通常是 None）
        energy_kwh: 充电度数
        duration_minutes: 充电时长
        raw_text: OCR 原始文本

    Returns:
        最终 note 字符串；没有任何标签且原备注为空时返回 None。
    """
    tags: list[str] = []

    if has_flash_line(raw_text):
        tags.append(TAG_FLASH)
    if is_7kw(energy_kwh, duration_minutes):
        tags.append(TAG_7KW)

    existing = (base_note or "").strip()

    # 已存在的标签不重复追加
    def _already(word: str, text: str) -> bool:
        return any(part.strip() == word for part in text.replace(",", NOTE_SEP).split(NOTE_SEP))

    to_add = [t for t in tags if not _already(t, existing)]

    if not existing:
        return NOTE_SEP.join(to_add) if to_add else None
    if not to_add:
        return existing
    return f"{existing}{NOTE_SEP}{NOTE_SEP.join(to_add)}"
