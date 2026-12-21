"""加油单价（`unit_price`）的唯一定价口径。

为什么要抽成独立模块
--------------------
后台编辑与目录监控都会写入加油记录，单价统一在这里计算，避免两份口径漂移。

口径
----
1. **有实付就用实付**：`unit_price = paid_amount / volume_liters`
2. 实付为空才回落到金额：`unit_price = amount / volume_liters`
3. **加油机显示的单价绝不写入 `unit_price`**：
   机显是优惠前牌价，而库里的 `unit_price` 是实付单价。

精度（用户 2026-11-14 定）
-------------------------
「入库是几位就几位，但总限制 5 位」。用 `Decimal` 做除法，避免二进制浮点误差；
界面显示再统一取 2 位，那是展示层的事。
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

#: 入库保留的最大小数位（用户 2026-11-14）
PRICE_DECIMALS = 5


def _to_decimal(value: float | int | str | None) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def derive_unit_price(
    paid_amount: float | None,
    amount: float | None,
    volume_liters: float | None,
) -> float | None:
    """按口径推导加油单价（元/L）。

    Args:
        paid_amount: 实付金额（人工填写，OCR 永远不写）。
        amount: 加油机显示金额（优惠前）。
        volume_liters: 加油升数。

    Returns:
        单价（最多 5 位小数）；升数缺失或为 0 时返回 None
        （不做猜测，也不产生除零）。
    """
    volume = _to_decimal(volume_liters)
    if volume is None or volume == 0:
        return None

    paid = _to_decimal(paid_amount)
    base = paid if paid is not None else _to_decimal(amount)
    if base is None:
        return None

    try:
        value = (base / volume).quantize(
            Decimal(1).scaleb(-PRICE_DECIMALS), rounding=ROUND_HALF_UP
        )
    except (InvalidOperation, DivisionByZero, ZeroDivisionError):
        return None
    return float(value)


__all__ = ["PRICE_DECIMALS", "derive_unit_price"]
