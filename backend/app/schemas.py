"""请求 / 响应模型（Pydantic v2）。

数值字段允许为 None，表示"该项没有数据"，与 0 严格区分。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MONTH_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"


class OrmModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --------------------------------------------------------------------------
# 充电订单
# --------------------------------------------------------------------------


class ChargingOrderOut(OrmModel):
    id: int
    order_no: str | None = None
    charge_date: datetime | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    total_amount: float | None = None
    electricity_fee: float | None = None
    service_fee: float | None = None
    paid_amount: float | None = None
    energy_kwh: float | None = None
    unit_price: float | None = None
    duration_minutes: float | None = None
    start_soc: float | None = None
    end_soc: float | None = None
    soc_delta: float | None = None
    station_name: str | None = None
    charger_id: str | None = None
    note: str | None = None
    ocr_data: str | None = None
    #: 关联图片（用户 2026-11-22）
    image_name: str | None = None
    image_hash: str | None = None
    # ⚠ 2026-12-02：`layout_rule` 已删除（识别规则随 1.0 清理，该字段恒为 NULL）
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ChargingOrderUpdate(BaseModel):
    """编辑充电订单。未提交的字段保持原值；显式传 null 表示清空。"""

    model_config = ConfigDict(extra="forbid")

    order_no: str | None = None
    charge_date: datetime | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    total_amount: float | None = Field(default=None, ge=0, le=1_000_000)
    electricity_fee: float | None = Field(default=None, ge=0, le=1_000_000)
    service_fee: float | None = Field(default=None, ge=0, le=1_000_000)
    paid_amount: float | None = Field(default=None, ge=0, le=1_000_000)
    energy_kwh: float | None = Field(default=None, ge=0, le=10_000)
    unit_price: float | None = Field(default=None, ge=0, le=1_000)
    duration_minutes: float | None = Field(default=None, ge=0, le=10_000)
    start_soc: float | None = Field(default=None, ge=0, le=100)
    end_soc: float | None = Field(default=None, ge=0, le=100)
    soc_delta: float | None = Field(default=None, ge=-100, le=100)
    station_name: str | None = None
    charger_id: str | None = None
    note: str | None = None


class ChargingOrderCreate(ChargingOrderUpdate):
    """新增充电订单：字段与编辑一致，但必须提供核心四字段。

    用户 2026-11-17 把「核心字段」由 3 项扩为 4 项：
        日期 / 订单总额 / 充电电量 / 充电时长

    为什么在 schema 层也校验一次（数据库已有 NOT NULL）：
        NOT NULL 只能挡住 NULL，挡不住 **漏传字段**（Pydantic 默认 None）
        和 **填 0**；在这里提前拦下能给出可读的 422 提示，
        而不是让用户看到数据库约束报错。
    """

    @model_validator(mode="after")
    def require_core_fields(self):
        if self.start_time is None and self.charge_date is None:
            raise ValueError("请至少填写充电时间或充电日期")

        # 与 backend/app/services/charging_ingest_rules.py 的 CORE_FIELDS 保持一致
        missing = []
        if self.total_amount is None or self.total_amount == 0:
            missing.append("订单总额")
        if self.energy_kwh is None or self.energy_kwh == 0:
            missing.append("充电电量")
        if self.duration_minutes is None or self.duration_minutes == 0:
            missing.append("充电时长")
        if missing:
            raise ValueError(
                "核心字段必须填写且不能为 0：" + "、".join(missing)
            )
        return self


# --------------------------------------------------------------------------
# 加油记录
# --------------------------------------------------------------------------


class FuelOrderOut(OrmModel):
    id: int
    fuel_date: datetime | None = None
    fuel_grade: str | None = None
    amount: float | None = None
    paid_amount: float | None = None
    volume_liters: float | None = None
    unit_price: float | None = None
    note: str | None = None
    ocr_data: str | None = None
    #: 关联图片（用户 2026-11-25：操作列「原图」按钮需要判断有没有图）
    image_name: str | None = None
    image_hash: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class FuelOrderUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fuel_date: datetime | None = None
    fuel_grade: str | None = None
    amount: float | None = Field(default=None, ge=0, le=1_000_000)
    paid_amount: float | None = Field(default=None, ge=0, le=1_000_000)
    volume_liters: float | None = Field(default=None, ge=0, le=10_000)
    unit_price: float | None = Field(default=None, ge=0, le=1_000)
    note: str | None = None


class FuelOrderCreate(FuelOrderUpdate):
    """新增加油记录：必须给出加油时间。"""

    @model_validator(mode="after")
    def require_date(self):
        if self.fuel_date is None:
            raise ValueError("请填写加油时间")
        return self


# --------------------------------------------------------------------------
# 月综合统计
# --------------------------------------------------------------------------


class MonthlyReportOut(OrmModel):
    id: int
    year: int
    month: int
    driving_mileage: float | None = None
    ev_mileage: float | None = None
    driving_energy_kwh: float | None = None
    avg_electric_consumption: float | None = None
    charging_energy_kwh: float | None = None
    sentinel_energy_kwh: float | None = None
    charging_amount: float | None = None
    hev_mileage: float | None = None
    fuel_consumption_l: float | None = None
    avg_fuel_consumption: float | None = None
    fuel_amount: float | None = None
    total_energy_cost: float | None = None
    app_reference_cost: float | None = None
    driving_duration_hours: float | None = None
    app_electricity_fee: float | None = None
    app_fuel_fee: float | None = None
    #: APP 月报「最长行驶里程」（用户 2026-11-15 新增；仅展示，不参与 KPI）
    max_trip_km: float | None = None
    #: 关联图片（用户 2026-11-25：操作列「原图」按钮需要判断有没有图）
    image_name: str | None = None
    image_hash: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class MonthlyReportUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    year: int | None = Field(default=None, ge=2000, le=2100)
    month: int | None = Field(default=None, ge=1, le=12)
    driving_mileage: float | None = Field(default=None, ge=0, le=1_000_000)
    ev_mileage: float | None = Field(default=None, ge=0, le=1_000_000)
    driving_energy_kwh: float | None = Field(default=None, ge=0, le=100_000)
    avg_electric_consumption: float | None = Field(default=None, ge=0, le=1_000)
    charging_energy_kwh: float | None = Field(default=None, ge=0, le=100_000)
    sentinel_energy_kwh: float | None = Field(default=None, ge=-100_000, le=100_000)
    charging_amount: float | None = Field(default=None, ge=0, le=1_000_000)
    hev_mileage: float | None = Field(default=None, ge=0, le=1_000_000)
    fuel_consumption_l: float | None = Field(default=None, ge=0, le=100_000)
    avg_fuel_consumption: float | None = Field(default=None, ge=0, le=1_000)
    fuel_amount: float | None = Field(default=None, ge=0, le=1_000_000)
    total_energy_cost: float | None = Field(default=None, ge=0, le=1_000_000)
    app_reference_cost: float | None = Field(default=None, ge=0, le=1_000_000)
    driving_duration_hours: float | None = Field(default=None, ge=0, le=10_000)
    app_electricity_fee: float | None = Field(default=None, ge=0, le=1_000_000)
    app_fuel_fee: float | None = Field(default=None, ge=0, le=1_000_000)
    #: APP 月报「最长行驶里程」km（用户 2026-11-15 新增；仅展示，不参与 KPI）
    max_trip_km: float | None = Field(default=None, ge=0, le=1_000_000)


class MonthlyReportCreate(MonthlyReportUpdate):
    """新增月综合记录：年月必填（两者唯一）。"""

    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)


# --------------------------------------------------------------------------
# 统一明细视图
# --------------------------------------------------------------------------


class TransactionOut(OrmModel):
    record_type: str
    source_id: int
    record_date: datetime | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    description: str | None = None
    amount: float | None = None
    paid_amount: float | None = None
    electricity_fee: float | None = None
    service_fee: float | None = None
    quantity: float | None = None
    quantity_unit: str | None = None
    unit_price: float | None = None
    duration_minutes: float | None = None
    start_soc: float | None = None
    end_soc: float | None = None
    soc_delta: float | None = None
    note: str | None = None


# --------------------------------------------------------------------------
# 通知
# --------------------------------------------------------------------------


class NotificationOut(OrmModel):
    id: int
    category: str
    severity: str
    title: str
    message: str | None = None
    source_type: str | None = None
    source_id: int | None = None
    status: str
    created_at: datetime | None = None
    resolved_at: datetime | None = None
    resolution_note: str | None = None


class NotificationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str | None = Field(default=None, pattern="^(pending|processing|resolved|ignored)$")
    resolution_note: str | None = None

    @field_validator("resolution_note")
    @classmethod
    def strip_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


# --------------------------------------------------------------------------
# 分页与统计
# --------------------------------------------------------------------------


class PageMeta(BaseModel):
    total: int
    # 不带筛选条件的全表条数（页面顶部横幅用，不随筛选变化）
    grand_total: int = 0
    page: int
    page_size: int
    pages: int


class ChargingPage(BaseModel):
    items: list[ChargingOrderOut]
    meta: PageMeta


class FuelPage(BaseModel):
    items: list[FuelOrderOut]
    meta: PageMeta


class MonthlyPage(BaseModel):
    items: list[MonthlyReportOut]
    meta: PageMeta


class TransactionPage(BaseModel):
    items: list[TransactionOut]
    meta: PageMeta


class NotificationPage(BaseModel):
    items: list[NotificationOut]
    meta: PageMeta


class MonthPointOut(BaseModel):
    key: str
    label: str
    year: int
    month: int
    km: float | None = None
    ev_km: float | None = None
    drive_kwh: float | None = None
    kwh100: float | None = None
    charge_kwh: float | None = None
    sentry_kwh: float | None = None
    charge_fee: float | None = None
    hev_km: float | None = None
    fuel_l: float | None = None
    l100: float | None = None
    fuel_fee: float | None = None
    total_fee: float | None = None
    app_fee: float | None = None
    drive_h: float | None = None


class StatsOverviewOut(BaseModel):
    months: list[MonthPointOut]
    all_months: list[str]
    selected: dict[str, str | None]
    kpis: dict
    charts: dict
    counters: dict[str, int]
    range: dict[str, str | None]
    latest_label: str
