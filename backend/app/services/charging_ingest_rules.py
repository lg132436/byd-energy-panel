"""充电订单入库规则：核心三字段校验 + 缺失字段提醒。

用户 2026-11-14 明确的入库规则
------------------------------
> 「充电订单数据只要 日期（charge_date） 订单总额（total_amount）
>   充电电量(度)（energy_kwh）这 3 条核心数据有就可以入库，
>   缺的字段在通知中心通知人工补全就可以了。
>   在数据库和流程里修改一下规则，这 3 个数据必须要有。」

规则要点
--------
1. **可以入库**的条件：只有这三项非空
     * charge_date   日期
     * total_amount  订单总额
     * energy_kwh    充电电量（度）
   其余字段（订单号、电费、服务费、实付、场站、桩号、SOC、时长…）
   **缺失不影响入库**。

2. **不可入库**的条件：上述三项任一为空。
   此时不写业务表，进通知中心等人工补全。

3. **入库后仍要提醒**：即使成功入库，只要有其它字段缺失，
   也要在通知中心生成「待补全」提醒（severity=info，不阻塞业务）。

4. 数据库层同步加 `nullable=False` 约束（见 models.py）。

为什么这三项是硬性的
------------------
* `charge_date`：所有月度/年度统计的分组依据，没有日期无法归属任何月份。
* `total_amount`：所有费用统计的基础，没有金额该记录对费用合计无贡献。
* `energy_kwh`：所有电量统计与单价计算的依据，没有电量就算不出单价。
  三者缺任何一个，这条记录都无法参与任何一项统计，入库只会污染数据。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: 核心字段（入库硬性要求，顺序即提示文案顺序）
CORE_FIELDS: tuple[tuple[str, str], ...] = (
    ("charge_date", "日期"),
    ("total_amount", "订单总额"),
    ("energy_kwh", "充电电量(度)"),
    ("duration_minutes", "充电时长"),
)

#: 通知文案里用的中文名（用户 2026-11-14 指定，不带单位后缀）
#: 用户原文：「因缺少charge_date（日期）/total_amount（订单总额）/
#:          energy_kwh（充电电量）字段入库失败」
NOTICE_FIELD_LABELS: dict[str, str] = {
    "charge_date": "日期",
    "total_amount": "订单总额",
    "energy_kwh": "充电电量",
    "duration_minutes": "充电时长",
}

#: 建议补全字段（缺失只提醒，不阻塞入库）
#: key = 字段名, value = 中文名
#: ⚠ duration_minutes 已升级为核心字段（2026-11-17），从本表移除
OPTIONAL_FIELDS: dict[str, str] = {
    "order_no": "订单编号",
    "start_time": "开始时间",
    "end_time": "结束时间",
    "electricity_fee": "电费",
    "service_fee": "服务费",
    "paid_amount": "实付金额",
    "unit_price": "单价",
    "start_soc": "起始SOC",
    "end_soc": "结束SOC",
    "soc_delta": "SOC增量",
    "station_name": "充电站",
    "charger_id": "电桩编号",
}

#: 判定可入库 / 需补全
READY = "ready"                 # 三核心字段齐全 → 可入库
MISSING_CORE = "missing_core"   # 缺核心字段 → 拒绝入库，进通知


@dataclass
class IngestCheck:
    """一条充电订单的入库前检查结果。"""

    ready: bool
    status: str                                    # ready / missing_core
    missing_core: list[str] = field(default_factory=list)      # 缺失的核心字段（中文名）
    missing_core_keys: list[str] = field(default_factory=list)  # 缺失的核心字段（英文字段名）
    missing_optional: list[str] = field(default_factory=list)   # 缺失的可选字段（中文名）
    missing_optional_keys: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    @property
    def needs_backfill_notice(self) -> bool:
        """入库后是否还需要发「待补全」通知。

        **已停用**（用户 2026-11-14）：「取消掉入库成功但缺可选字段的通知提示。」
        恒定返回 False，保留属性只为兼容旧调用方。
        """
        return False

    def as_dict(self) -> dict:
        return {
            "ready": self.ready,
            "status": self.status,
            "missing_core": self.missing_core,
            "missing_core_keys": self.missing_core_keys,
            "missing_optional": self.missing_optional,
            "missing_optional_keys": self.missing_optional_keys,
            "needs_backfill_notice": self.needs_backfill_notice,
            "reasons": self.reasons,
        }


def _get(obj: Any, name: str) -> Any:
    """兼容 ORM 对象 / dataclass / dict。"""
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _is_blank(value: Any, key: str | None = None) -> bool:
    """判断是否算「没有值」。

    用户 2026-11-14 补充：「total_amount 、energy_kwh 为 0 算缺失」。

    规则：
      * None / 空字符串 / 纯空白  → 缺失
      * total_amount == 0        → **缺失**（0 元充电订单不可能是真实业务）
      * energy_kwh == 0          → **缺失**（0 度充电不可能是真实业务）
      * duration_minutes == 0    → **缺失**（0 分钟充电不可能是真实业务，
                                    且会算出除零的平均功率）
      * 其余数值为 0（如电费 0、服务费 0）→ 仍视为有值
        （活动抵扣后电费/服务费为 0 是可能的）

    charge_date 为 0 无意义（日期不是数值），走 None 判断。
    """
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    # 核心数值字段为 0 → 算缺失
    if key in ("total_amount", "energy_kwh", "duration_minutes"):
        try:
            return float(value) == 0.0
        except (TypeError, ValueError):
            return True
    return False


def check_ingestable(order: Any) -> IngestCheck:
    """检查一条充电订单能否入库。

    Args:
        order: 解析结果（`ParsedChargingOrder` / `ParsedEChargeOrder`）或 dict。

    Returns:
        IngestCheck。

    规则（用户 2026-11-14）：
        三核心字段齐全 → ready（可入库，缺其它字段只提醒）
        任一核心缺失   → missing_core（拒绝入库，进通知中心）
    """
    missing_core_keys: list[str] = []
    missing_core: list[str] = []
    reasons: list[str] = []

    for key, label in CORE_FIELDS:
        if _is_blank(_get(order, key), key):
            missing_core_keys.append(key)
            missing_core.append(label)

    missing_optional_keys: list[str] = []
    missing_optional: list[str] = []
    for key, label in OPTIONAL_FIELDS.items():
        if _is_blank(_get(order, key), key):
            missing_optional_keys.append(key)
            missing_optional.append(label)

    if missing_core:
        reasons.append(
            "缺少核心字段：" + "、".join(missing_core) + "。"
            "按规则（日期 / 订单总额 / 充电电量 三项必须有）不可入库，"
            "已转人工补全。"
        )
        return IngestCheck(
            ready=False,
            status=MISSING_CORE,
            missing_core=missing_core,
            missing_core_keys=missing_core_keys,
            missing_optional=missing_optional,
            missing_optional_keys=missing_optional_keys,
            reasons=reasons,
        )

    reasons.append("核心三字段（日期 / 订单总额 / 充电电量）齐全，可入库。")
    if missing_optional:
        # 仅作为返回信息，不再生成通知（用户 2026-11-14 取消该提醒）
        reasons.append(
            "另有 " + str(len(missing_optional)) + " 个字段缺失（"
            + "、".join(missing_optional) + "），不影响入库，也不再发通知。"
        )
    return IngestCheck(
        ready=True,
        status=READY,
        missing_core=[],
        missing_core_keys=[],
        missing_optional=missing_optional,
        missing_optional_keys=missing_optional_keys,
        reasons=reasons,
    )


def backfill_notice_payload(order: Any, check: IngestCheck, record_id: int) -> dict | None:
    """**已停用**（用户 2026-11-14 要求取消）。

    用户原文：「取消掉入库成功但缺可选字段的通知提示。」

    保留函数只为兼容旧调用方，统一返回 None。

    Returns:
        恒定返回 None。
    """
    return None


def missing_core_notice_payload(
    order: Any,
    check: IngestCheck,
    image_id: int | None = None,
    db: Any = None,
) -> dict:
    """生成「充电订单入库失败」的通知内容。

    用户 2026-11-14 指定格式：
        类别：入库失败
        标题：充电订单入库失败
        异常原因：发现新充电订单图片，因缺少 charge_date（日期）/
                 total_amount（订单总额）/ energy_kwh（充电电量）字段入库失败。

    说明：
    * 异常原因里只列出**实际缺失**的字段，用「/」连接，
      每项写成「英文字段名（中文名）」。
    * 若三个都缺，则三项全列出。
    """
    if not check.missing_core_keys:
        # 理论上不会走到这里（调用方只在 ready=False 时调用）
        missing_text = " / ".join(
            f"{k}（{v}）" for k, v in NOTICE_FIELD_LABELS.items()
        )
    else:
        missing_text = " / ".join(
            f"{key}（{NOTICE_FIELD_LABELS.get(key, key)}）"
            for key in check.missing_core_keys
        )

    return {
        "category": "charge_ingest_failed",
        "severity": "error",
        "title": "充电订单入库失败",
        "message": f"发现新充电订单图片，因缺少{missing_text}字段入库失败。",
        "source_type": "image_record" if image_id is not None else None,
        "source_id": image_id,
        # ⚠ 2026-12-08（用户报「OCR异常管理 ID27 点处理和原图都不能显示图片」）：
        #
        #   这里原来**没有图片快照**，通知的 `image_name` / `file_path` /
        #   `image_hash` 全是 None。
        #
        #   后果：`/api/ocr/issues/{id}/file` 读图时两条兜底路都要 `image_name`，
        #   None 直接 404 → 前端「点处理和原图都不能显示图片」。
        #   而图片其实好好躺在 `image_records#21` 里（实测 614906 字节）。
        #
        #   同模块 `charging_ingest._notify_validation_failed()` 是带快照的
        #   （`**_image_snapshot(db, image_id)`），唯独这条漏了 —— 实现遗漏。
        **_image_snapshot_safe(image_id, db),
        "detail": {
            "missing_core": check.missing_core,
            "missing_core_keys": check.missing_core_keys,
            "missing_optional": check.missing_optional,
            "note": "未写入 charging_orders，避免污染统计。",
        },
    }


def _image_snapshot_safe(image_id: int | None, db: Any = None) -> dict:
    """取图片快照字段（image_hash / image_name / file_path / ocr_text）。

    ⚠ 延迟导入 `charging_ingest`：本模块被它 import，顶层导入会循环依赖。
      那里已有现成的 `_image_snapshot(db, image_id)`，复用它 ——
      保证「缺字段」和「验证未通过」两类通知的快照口径完全一致。

    Args:
        image_id: `image_records` 主键。
        db: SQLAlchemy Session。**必须传** —— `_image_snapshot` 第一个参数
            就是 session，不传会抛 AttributeError（踩过：传了 None，
            异常被本函数的 except 吞掉，静默返回 {}，看起来"没快照"）。

    Returns:
        可直接展开进 payload 的 dict；取不到时返回空 dict。
    """
    if not image_id or db is None:
        return {}
    try:
        from .charging_ingest import _image_snapshot

        return _image_snapshot(db, image_id)
    except Exception:  # noqa: BLE001 - 取不到快照不该让入库流程崩
        return {}


__all__ = [
    "CORE_FIELDS",
    "OPTIONAL_FIELDS",
    "READY",
    "MISSING_CORE",
    "IngestCheck",
    "check_ingestable",
    "backfill_notice_payload",
    "missing_core_notice_payload",
]
