"""前台公开接口的隐私字段过滤。

用户 2026-12-14：
    「上面这些修改都因为可能暴露隐私，充电站名称暴露地理位置，备注暴露私人信息。
      修改完再检查前台所有页面还也没有其他暴露隐私的问题？」

为什么要在**后端**过滤，而不是只在前端隐藏列：
    前端不显示 ≠ 数据不暴露。只要接口把字段返回给浏览器，
    任何人按 F12 打开「网络」面板都能看到完整内容，甚至直接 curl 拿全量数据。
    真正的隐私保护必须在数据离开服务端之前就完成。

设计：
    · 前台（公开接口、无 token）    → 只返回白名单字段
    · 后台（带 X-Admin-Token 登录） → 返回完整字段（编辑功能需要）

    同一套 `GET /api/charging` 被前台和后台共用，所以按「是否带有效 token」区分。
"""

from __future__ import annotations

from typing import Any

from fastapi import Header

from . import admin_auth

#: 前台公开可见的充电订单字段。
#:
#: ⚠ 刻意**不含**：
#:     station_name  充电站名 → 暴露地理位置
#:     charger_id    电桩编号 → 可定位到具体地点
#:     order_no      订单编号 → 可追溯
#:     note          备注     → 私人信息
#:     ocr_data      OCR 原文 → 整张截图的文字，含上述全部信息，最危险
#:     image_name / image_hash  原图文件名与内容哈希 → 可反查截图
CHARGING_PUBLIC_FIELDS = frozenset(
    {
        "id",
        "charge_date",
        "start_time",
        "end_time",
        "total_amount",
        "electricity_fee",
        "service_fee",
        "paid_amount",
        "energy_kwh",
        "unit_price",
        "duration_minutes",
        "start_soc",
        "end_soc",
        "soc_delta",
        "created_at",
        "updated_at",
    }
)

#: 前台公开可见的加油记录字段。刻意不含 note / ocr_data / 文件相关。
FUEL_PUBLIC_FIELDS = frozenset(
    {
        "id",
        "fuel_date",
        "fuel_grade",
        "amount",
        "paid_amount",
        "volume_liters",
        "unit_price",
        "created_at",
        "updated_at",
    }
)

#: 前台公开可见的月报告字段。
#:
#: ⚠ 字段名必须与 `monthly_reports` 表实际列一致（拿真实接口响应核对过）。
#:   写错一个字段名 → 该字段被静默剔除 → 前台接收到 None，很难查。
#:
#: 剔除了 `image_name` / `image_hash`：原图文件名与内容哈希，
#: 可用来反查屏幕截图。
MONTHLY_PUBLIC_FIELDS = frozenset(
    {
        "id",
        "year",
        "month",
        # 行驶与能耗
        "driving_mileage",
        "driving_duration_hours",
        "driving_energy_kwh",
        "ev_mileage",
        "hev_mileage",
        "avg_electric_consumption",
        "avg_fuel_consumption",
        # 充电
        "charging_energy_kwh",
        "charging_amount",
        "sentinel_energy_kwh",
        # 加油
        "fuel_consumption_l",
        "fuel_amount",
        # 费用
        "total_energy_cost",
        "app_reference_cost",
        "app_electricity_fee",
        "app_fuel_fee",
        # 其他
        "max_trip_km",
        "created_at",
        "updated_at",
    }
)

#: 前台公开可见的「全部明细」字段。
TRANSACTION_PUBLIC_FIELDS = frozenset(
    {
        "record_type",
        "source_id",
        "record_date",
        "start_time",
        "end_time",
        "description",
        "amount",
        "paid_amount",
        "electricity_fee",
        "service_fee",
        "quantity",
        "quantity_unit",
        "unit_price",
        "duration_minutes",
        # ⚠ 2026-12-14（用户）：全部明细需要 SOC 列
        "start_soc",
        "end_soc",
        "soc_delta",
    }
)


def is_admin_request(x_admin_token: str | None) -> bool:
    """判断请求是否来自已登录的后台。

    ⚠ 这里只做「是否应该返回完整字段」的判断，**不抛异常** ——
       前台本来就不带 token，不能因此拒绝服务。
    """
    if not x_admin_token:
        return False
    return admin_auth.verify(x_admin_token)


def public_view(data: Any, allowed: frozenset[str]) -> Any:
    """按白名单裁剪一个 dict / ORM 对象 / dict 列表。

    Returns:
        与输入同构的裁剪结果；`None` 原样返回。
    """
    if data is None:
        return None
    if isinstance(data, list):
        return [public_view(item, allowed) for item in data]
    if isinstance(data, dict):
        return {k: v for k, v in data.items() if k in allowed}
    # ORM 对象 / Pydantic 模型：转为 dict 后裁剪
    if hasattr(data, "model_dump"):
        raw = data.model_dump()
    elif hasattr(data, "__dict__"):
        raw = {k: v for k, v in vars(data).items() if not k.startswith("_")}
    else:
        return data
    return {k: v for k, v in raw.items() if k in allowed}


def admin_token_header(x_admin_token: str | None = Header(default=None, alias="X-Admin-Token")) -> str | None:
    """可选的 admin token 依赖（缺失时不报错）。"""
    return x_admin_token
