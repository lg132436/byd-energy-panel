"""CSV 导出。

统一带 UTF-8 BOM，常见电子表格软件直接打开不乱码。
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Iterator

CHUNK_SIZE = 500


def _escape(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        # 去掉浮点噪声，保留有效小数
        text = f"{value:.6f}".rstrip("0").rstrip(".")
        return text or "0"
    text = str(value)
    # CSV 引号只保证语法，不阻止 Excel/WPS 把 = + - @ 开头内容当公式执行。
    stripped = text.lstrip(" \t\r\n")
    if text.startswith(("\t", "\r")) or stripped.startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def format_datetime(value: object) -> str:
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def build_csv(header: list[str], rows: Iterable[Iterable[object]]) -> Iterator[str]:
    """流式生成 CSV 文本：先吐 BOM 与表头，再逐行输出。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(header)
    yield "\ufeff" + buffer.getvalue()
    buffer.seek(0)
    buffer.truncate(0)

    for row in rows:
        writer.writerow([_escape(cell) for cell in row])
        yield buffer.getvalue()
        buffer.seek(0)
        buffer.truncate(0)


CHARGING_HEADER = [
    "ID",
    "订单编号",
    "充电日期",
    "开始时间",
    "结束时间",
    "充电站",
    "电桩编号",
    "订单总额",
    "电费",
    "服务费",
    "实付金额",
    "充电电量(度)",
    "充电单价(元/度)",
    "充电时长(分)",
    "开始SOC(%)",
    "结束SOC(%)",
    "SOC增量(%)",
    "备注",
]

FUEL_HEADER = [
    "ID",
    "加油时间",
    "油品标号",
    "金额",
    "实付金额",
    "加油升数(L)",
    "油价(元/L)",
    "备注",
]

TRANSACTION_HEADER = [
    "类型",
    "日期时间",
    "说明",
    "金额",
    "实付金额",
    "电费",
    "服务费",
    "数量",
    "单位",
    "单价",
    "时长(分)",
    "备注",
]

MONTHLY_HEADER = [
    "年",
    "月",
    "行驶里程(km)",
    "EV里程(km)",
    "行驶耗电(度)",
    "百公里电耗",
    "充电量(度)",
    "哨兵耗电(度)",
    "充电金额",
    "HEV里程(km)",
    "耗油量(L)",
    "百公里油耗",
    "加油金额",
    "油电总费用",
    "APP参考费用",
    "驾驶时长(h)",
    "APP月度电费",
    "APP月度燃油费",
]


def charging_row(order) -> list[object]:
    return [
        order.id,
        order.order_no,
        format_datetime(order.charge_date).split(" ")[0] if order.charge_date else "",
        format_datetime(order.start_time),
        format_datetime(order.end_time),
        order.station_name,
        order.charger_id,
        order.total_amount,
        order.electricity_fee,
        order.service_fee,
        order.paid_amount,
        order.energy_kwh,
        order.unit_price,
        order.duration_minutes,
        order.start_soc,
        order.end_soc,
        order.soc_delta,
        order.note,
    ]


def fuel_row(order) -> list[object]:
    return [
        order.id,
        format_datetime(order.fuel_date),
        order.fuel_grade,
        order.amount,
        order.paid_amount,
        order.volume_liters,
        order.unit_price,
        order.note,
    ]


def transaction_row(row: dict) -> list[object]:
    return [
        "充电" if row["record_type"] == "charge" else "加油",
        format_datetime(row["record_date"]),
        row["description"],
        row["amount"],
        row["paid_amount"],
        row["electricity_fee"],
        row["service_fee"],
        row["quantity"],
        row["quantity_unit"],
        row["unit_price"],
        row["duration_minutes"],
        row["note"],
    ]


def monthly_row(report) -> list[object]:
    return [
        report.year,
        report.month,
        report.driving_mileage,
        report.ev_mileage,
        report.driving_energy_kwh,
        report.avg_electric_consumption,
        report.charging_energy_kwh,
        report.sentinel_energy_kwh,
        report.charging_amount,
        report.hev_mileage,
        report.fuel_consumption_l,
        report.avg_fuel_consumption,
        report.fuel_amount,
        report.total_energy_cost,
        report.app_reference_cost,
        report.driving_duration_hours,
        report.app_electricity_fee,
        report.app_fuel_fee,
    ]
