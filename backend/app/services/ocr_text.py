"""业务记录的「OCR 原文」查询（三个编辑弹窗共用）。

用户 2026-12-01：
    「充电订单详情 弹窗 原始数据（ocr_data） 显示空白。」
    「改造充电 加油 月报 弹窗 参照 充电订单解析 · 试跑，
      左边显示原文，右边显示字段」

背景
====
月报早就有 `/api/monthly/{id}/ocr-text`（用户 2026-11-27 要求），
但**充电和加油一直没有**，前端还被写死成「只有 monthly 才显示原文」，
于是充电弹窗的原文永远是空白。

本模块把三个业务类型的原文查询抽成一处，避免三份重复代码。

⚠ 数据来源唯一：业务表自己的 `ocr_data`
======================================
`ocr_data` 是入库那一刻的**快照**，属于这条业务记录自带的凭证。

**刻意不回退读 `ocr_text_cache`**（月报接口的原注释就强调过）：
  缓存是可清理、可被重扫覆盖的中间产物。把它当数据源会导致
  「同一张图今天读到 A、明天读到 B」。原文只有一个出处，
  读不到就如实说读不到（空串 + note），不拿别的来源冒充。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import ChargingOrder, FuelOrder, MonthlyReport

#: 业务类型 → (模型, 中文名)
_KINDS = {
    "charge_order": (ChargingOrder, "充电订单"),
    "fuel_order": (FuelOrder, "加油记录"),
    "monthly_report": (MonthlyReport, "月综合记录"),
}


def ocr_text_payload(session: Session, biz: str, record_id: int) -> dict | None:
    """取某条业务记录的 OCR 原文。

    Args:
        biz: `charge_order` / `fuel_order` / `monthly_report`
        record_id: 业务记录 id

    Returns:
        `{record_id, image_name, has_image, ocr_text, note}`；
        记录不存在返回 None（调用方转 404）。
    """
    entry = _KINDS.get(biz)
    if entry is None:
        raise ValueError(f"未知业务类型：{biz}")
    model, label = entry

    record = session.get(model, record_id)
    if record is None:
        return None

    text = (getattr(record, "ocr_data", None) or "").strip()
    name = getattr(record, "image_name", None)

    if text:
        note = None
    elif not name:
        note = f"这张{label}没有 OCR 原文（手工新增的记录，没有对应截图）"
    else:
        note = (
            f"这条{label}入库时没有写下 OCR 原文（图片：{name}）。"
            "可能是这张图片没有经过 OCR 识别，或入库时未保存原文。"
        )

    return {
        # ⚠ 两个 id 字段都返回：
        #   `record_id` 是通用名（充电/加油/月报一致）；
        #   `report_id` 是月报接口从 2026-11-27 起就有的字段名，
        #   删掉会破坏既有调用方与测试（实测 `test_ai_routes` 会挂）。
        #   保留两者，语义相同。
        "record_id": record.id,
        "report_id": record.id,
        "image_name": name,
        "has_image": bool(name),
        "ocr_text": text,
        "note": note,
    }


#: 字段 → 该字段在业务记录上的取值方式。
#:
#: 只登记「截图里能看到的值」——像 `paid_amount`（恒为人工填）、
#: `layout_rule`（内部标记）不参与反查，反查也找不到。
_EVIDENCE_FIELD_MAP = {
    "order_no": "order_no",
    "charge_date": "charge_date",
    "start_time": "start_time",
    "end_time": "end_time",
    "total_amount": "total_amount",
    "electricity_fee": "electricity_fee",
    "service_fee": "service_fee",
    "energy_kwh": "energy_kwh",
    "unit_price": "unit_price",
    "duration_minutes": "duration_minutes",
    "start_soc": "start_soc",
    "end_soc": "end_soc",
    "soc_delta": "soc_delta",
    "station_name": "station_name",
    "charger_id": "charger_id",
    # 加油特有
    "fuel_grade": "fuel_grade",
    "amount": "amount",
    "volume_liters": "volume_liters",
    # 月报特有（月报截图里这些是明文数字）
    "driving_mileage": "driving_mileage",
    "ev_mileage": "ev_mileage",
    "driving_energy_kwh": "driving_energy_kwh",
    "hev_mileage": "hev_mileage",
    "fuel_consumption_l": "fuel_consumption_l",
    "app_reference_cost": "app_reference_cost",
    "app_electricity_fee": "app_electricity_fee",
    "app_fuel_fee": "app_fuel_fee",
    "max_trip_km": "max_trip_km",
    "driving_duration_hours": "driving_duration_hours",
}


def evidence_lines(session: Session, biz: str, record_id: int) -> dict:
    """反查「字段 → 它在 OCR 原文的第几行」。

    用户 2026-12-01：
        「不要 依据行号/置信度 ，只做悬停/点击行 → 高亮 OCR 行」

    实现思路
    --------
    详情弹窗的字段值来自**业务表**（已经解析好的规整值），
    而原文是 `ocr_data`（入库时的 OCR 快照）。两者写法不同：

        业务表 `total_amount = 12.3`  原文 `¥12.30`
        业务表 `start_time = 2026-05-25T11:03:29`  原文 `11:03:29`

    所以不能直接字符串比，要按类型生成几种候选写法
    （复用 `generic_charging_parser.build_evidence` 里那套 `_needles_of`）。

    ⚠ 为什么不把结果存进数据库：
      原文变了（比如回填/重扫）行号就失效了，
      存下来会变成「高亮到错误的行」。现算只花几毫秒，永远和原文一致。

    Returns:
        `{字段名: [行号(0-based), ...]}`；找不到的字段不出现。
    """
    from .generic_charging_parser import (
        ParsedGenericOrder,
        _needles_of,
        _locate_across_lines,
        _locate_single_line,
    )

    entry = _KINDS.get(biz)
    if entry is None:
        raise ValueError(f"未知业务类型：{biz}")
    model, _label = entry

    record = session.get(model, record_id)
    if record is None:
        return {}

    text = (getattr(record, "ocr_data", None) or "").strip()
    if not text:
        return {}

    # 原文按行拆开（与前端渲染的行号严格对齐：前端是 `text.split("\\n")`）
    lines = [{"text": ln, "score": None} for ln in text.split("\n")]

    out: dict = {}
    for field, attr in _EVIDENCE_FIELD_MAP.items():
        value = getattr(record, attr, None)
        if value is None:
            continue
        needles = [n for n in _needles_of(field, value) if n]
        if not needles:
            continue
        hit = _locate_field(lines, needles, field, value)
        if hit and hit.get("evidence_lines"):
            out[field] = hit["evidence_lines"]
    return out


#: 数值字段：这些必须**整词匹配**，不能子串命中。
#:
#: 实测误匹配（2026-12-01）：
#:     `start_soc = 14.0` 子串命中订单号 `2611292585456500` 里的 `14`
#:     `soc_delta = 86.0` 子串命中 `15.86元` 里的 `86`
#: 详情弹窗上表现为「悬停 SOC 行，左侧高亮到订单号」—— 完全无关的行。
_NUMERIC_FIELDS = frozenset({
    "start_soc", "end_soc", "soc_delta",
    "total_amount", "electricity_fee", "service_fee",
    "energy_kwh", "unit_price", "duration_minutes",
    "amount", "paid_amount", "volume_liters",
    "driving_mileage", "ev_mileage", "driving_energy_kwh",
    "hev_mileage", "fuel_consumption_l",
    "app_reference_cost", "app_electricity_fee", "app_fuel_fee",
    "max_trip_km", "driving_duration_hours",
})

#: 「数字前后不能紧接着这些字符」—— 否则就是更长数字的一部分。
#: 注意不能排除 `%` `度` `元` 这些**单位**，它们是合法结尾。
_NUM_LEFT_GUARD = r"(?<![0-9.])"
_NUM_RIGHT_GUARD = r"(?![0-9])"


def _locate_field(
    lines: list[dict], needles: list[str], field: str, value
) -> dict | None:
    """定位某字段所在的原文行（数值字段用整词匹配，其余用子串）。

    Args:
        lines: 原文行（每项含 `text`）。
        needles: 候选写法（`_needles_of` 的产物）。
        field: 字段名。
        value: 字段原值（判断是否数值型）。
    """
    import re as _re

    # 局部导入：`generic_charging_parser` 会反过来 import 本模块所在包的其他东西，
    # 放模块顶层会循环导入。
    from .generic_charging_parser import (
        _locate_across_lines,
        _locate_single_line,
    )

    if field not in _NUMERIC_FIELDS:
        hit = _locate_across_lines(lines, needles, field)
        return hit or _locate_single_line(lines, needles, field)

    # 数值字段：逐个 needle 做「整词」正则匹配
    for needle in needles:
        # needle 可能是 `12.3` / `12.30` / `100`，转义后加边界
        pat = _re.compile(
            _NUM_LEFT_GUARD + _re.escape(needle) + _NUM_RIGHT_GUARD
        )
        for idx, line in enumerate(lines):
            text = str(line.get("text") or "")
            if text and pat.search(text):
                return {"evidence_lines": [idx]}

    # ⚠ 整词都找不到 → 返回 None，**不回退到模糊匹配**。
    #
    #   踩过的坑（2026-12-01）：`soc_delta = 86`（业务表算出来的差值）
    #   在原文里根本不存在（原文只有 `14%` 和 `100%`）。回退模糊匹配后
    #   子串命中了 `15.86元` 里的 `86`，详情弹窗上表现为
    #   「悬停 SOC 增量，左侧高亮到电费行」—— 张冠李戴。
    #
    #   数值字段的整词匹配是可信的：找不到就说明原文里没有这个数，
    #   那就不该给行号（前端表现：该行不可悬停）。
    return None


__all__ = ["ocr_text_payload", "evidence_lines"]
