"""SQLAlchemy 2.x 数据模型。

三张业务表、通知表、图片台账与辅助表。
数值列在 SQLite 中使用 NUMERIC 亲和类型；asdecimal=False 让 Python 侧拿到 float，
避免 JSON 序列化时出现 Decimal。
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .services.timeutil import now_local


class Base(DeclarativeBase):
    pass


MONEY_2 = Numeric(12, 2, asdecimal=False)  # 金额
# 单价：用户 2026-11-14 定「入库是几位就几位，但总限制 5 位小数」。
# 原来是 Numeric(12,4)，改成 5 位小数上限，避免「实付÷升数」这类
# 除不尽的值（如 289.37/35.42=8.16968…）在入库时被悄悄截到 4 位。
PRICE_5 = Numeric(16, 5, asdecimal=False)
# 兼容旧名字：历史代码/迁移脚本里仍有 MONEY_4 引用
MONEY_4 = PRICE_5
# 电量 / 油量：用户 2026-11-26 决定「统一 5 位小数」，与前端的输入精度、
# 后台表格的显示精度保持一致。
#
# 历史：原来声明 Numeric(16,6)。SQLite 的 NUMERIC(p,s) **不强制小数位**
# （已实测：插 18.968912345 会原样存下），所以改声明不会截断任何存量数据；
# 实测生产库最大只有 4 位（充电量/加油量），5 位够用。
#
# ⚠ 月报的几个派生字段也用这个类型：
#   · 百公里电耗/油耗 —— 重算时 round(...,5)
#   · 哨兵耗电 —— 原来是「充电量 − 行驶耗电」的浮点减法，
#     会留下 -9.251400000000004 这种二进制尾巴，重算时同样 round(...,5)
ENERGY_3 = Numeric(16, 5, asdecimal=False)
SOC_2 = Numeric(6, 2, asdecimal=False)  # SOC 百分比


class TimestampMixin:
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=now_local)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=now_local, onupdate=now_local
    )


class ChargingOrder(TimestampMixin, Base):
    """充电订单明细。

    **核心四字段（不可为空）** —— 用户 2026-11-14 明确三项、2026-11-17 扩为四项：
        「充电订单数据只要 日期（charge_date）订单总额（total_amount）
         充电电量(度)（energy_kwh）这 3 条核心数据有就可以入库，
         缺的字段在通知中心通知人工补全就可以了。
         在数据库和流程里修改一下规则，这 3 个数据必须要有。」
        → 2026-11-17：「把核心字段修改为4个 应该是「日期/总额/电量/充电时长」，
          入库和通用解析器都要有这4个」

    所以这四个列加 `nullable=False`。缺其余字段不影响入库。

    **加约束前的存量核对（2026-11-17，生产库 247 条）**：
        日期 0 NULL / 总额 0 NULL / 电量 0 NULL / 时长 0 NULL
        → 四项全部有值，加约束不会阻塞迁移，也不会被迫填 0 或猜数据。
    """

    __tablename__ = "charging_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_no: Mapped[str | None] = mapped_column(Text)
    # ★ 核心字段 1：日期
    charge_date: Mapped[date] = mapped_column(DateTime, nullable=False)  # 日期（含 00:00 时分秒为历史原值）
    start_time: Mapped[datetime | None] = mapped_column(DateTime)
    end_time: Mapped[datetime | None] = mapped_column(DateTime)
    # ★ 核心字段 2：订单总额
    total_amount: Mapped[float] = mapped_column(MONEY_2, nullable=False)
    electricity_fee: Mapped[float | None] = mapped_column(MONEY_2)
    service_fee: Mapped[float | None] = mapped_column(MONEY_2)
    paid_amount: Mapped[float | None] = mapped_column(MONEY_2)
    # ★ 核心字段 3：充电电量（度）
    energy_kwh: Mapped[float] = mapped_column(ENERGY_3, nullable=False)
    unit_price: Mapped[float | None] = mapped_column(MONEY_4)
    # ★ 核心字段 4：充电时长（分钟）—— 2026-11-17 新增为核心字段
    duration_minutes: Mapped[float] = mapped_column(
        Numeric(12, 2, asdecimal=False), nullable=False
    )
    start_soc: Mapped[float | None] = mapped_column(SOC_2)
    end_soc: Mapped[float | None] = mapped_column(SOC_2)
    soc_delta: Mapped[float | None] = mapped_column(SOC_2)
    station_name: Mapped[str | None] = mapped_column(Text)
    charger_id: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    ocr_data: Mapped[str | None] = mapped_column(Text)
    #: 关联图片（用户 2026-11-22）。
    #:
    #: 用户原话：
    #:   「在订单表加 图片名 图片哈希，有新图片查询订单表是否重复」
    #:   「修正并入库 的图片和自动入库的同样处理，图片信息写入订单表」
    #:
    #: 有了这两列，「这条记录的原始截图是哪张」**直接查业务表就有**，
    #: 不用再靠 processing_tasks 反查；新图判重也能先查哈希、不跑 OCR。
    #: 文件名与哈希都存：文件名给人看，哈希给程序判重（改名不影响判重）。
    image_name: Mapped[str | None] = mapped_column(Text)
    image_hash: Mapped[str | None] = mapped_column(Text)

    # ⚠ 2026-12-02（用户）：
    #   「识别规则（layout_rule）字段 当时清理规则功能的时候这个为什么没删？清理掉」
    #
    #   这个列原本存「这条记录命中了哪条识别规则」（1.0 的 `ocr_layout_rules`）。
    #   2.0 取消识别规则后入库恒写 NULL，留着只会让人以为规则还在生效。
    #
    #   当时没删的原因（如实记录）：清 1.0 时只处理了**服务层和路由**，
    #   数据库列被当成"兼容旧数据"保留了下来 —— 但没有任何代码再读它，
    #   前端那一列也永远是空。属于漏删，不是有意保留。
    #
    #   现在列已从模型移除；旧库里的物理列由 `database.py` 的迁移逻辑删除
    #   （见 `_DROP_COLUMNS`）。

    #: 核心四字段（入库前必须全部有值）
    CORE_FIELDS = ("charge_date", "total_amount", "energy_kwh", "duration_minutes")

    __table_args__ = (
        Index("ix_charging_orders_charge_date", "charge_date"),
        Index("ix_charging_orders_order_no", "order_no"),
    )


class FuelOrder(TimestampMixin, Base):
    """加油记录明细。"""

    __tablename__ = "fuel_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fuel_date: Mapped[datetime | None] = mapped_column(DateTime)
    fuel_grade: Mapped[str | None] = mapped_column(Text)
    amount: Mapped[float | None] = mapped_column(MONEY_2)
    paid_amount: Mapped[float | None] = mapped_column(MONEY_2)
    volume_liters: Mapped[float | None] = mapped_column(ENERGY_3)
    unit_price: Mapped[float | None] = mapped_column(MONEY_4)
    note: Mapped[str | None] = mapped_column(Text)
    ocr_data: Mapped[str | None] = mapped_column(Text)
    #: 关联图片（用户 2026-11-22）。
    #:
    #: 用户原话：
    #:   「在订单表加 图片名 图片哈希，有新图片查询订单表是否重复」
    #:   「修正并入库 的图片和自动入库的同样处理，图片信息写入订单表」
    #:
    #: 有了这两列，「这条记录的原始截图是哪张」**直接查业务表就有**，
    #: 不用再靠 processing_tasks 反查；新图判重也能先查哈希、不跑 OCR。
    #: 文件名与哈希都存：文件名给人看，哈希给程序判重（改名不影响判重）。
    image_name: Mapped[str | None] = mapped_column(Text)
    image_hash: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (Index("ix_fuel_orders_fuel_date", "fuel_date"),)


class MonthlyReport(TimestampMixin, Base):
    """APP 月度综合统计：原 16 个字段 + APP 月度电费 / 燃油费。"""

    __tablename__ = "monthly_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)

    driving_mileage: Mapped[float | None] = mapped_column(Numeric(12, 2, asdecimal=False))
    ev_mileage: Mapped[float | None] = mapped_column(Numeric(12, 2, asdecimal=False))
    driving_energy_kwh: Mapped[float | None] = mapped_column(ENERGY_3)
    avg_electric_consumption: Mapped[float | None] = mapped_column(ENERGY_3)
    charging_energy_kwh: Mapped[float | None] = mapped_column(ENERGY_3)
    sentinel_energy_kwh: Mapped[float | None] = mapped_column(ENERGY_3)
    charging_amount: Mapped[float | None] = mapped_column(MONEY_2)
    hev_mileage: Mapped[float | None] = mapped_column(Numeric(12, 2, asdecimal=False))
    fuel_consumption_l: Mapped[float | None] = mapped_column(ENERGY_3)
    avg_fuel_consumption: Mapped[float | None] = mapped_column(ENERGY_3)
    fuel_amount: Mapped[float | None] = mapped_column(MONEY_2)
    total_energy_cost: Mapped[float | None] = mapped_column(MONEY_2)
    app_reference_cost: Mapped[float | None] = mapped_column(MONEY_2)
    driving_duration_hours: Mapped[float | None] = mapped_column(Numeric(12, 2, asdecimal=False))
    app_electricity_fee: Mapped[float | None] = mapped_column(MONEY_2)
    app_fuel_fee: Mapped[float | None] = mapped_column(MONEY_2)

    #: APP 月报「本月之最 → 最长行驶里程」（km）。
    #: 只做展示字段，不参与任何 KPI 计算，不改变现有统计口径。
    max_trip_km: Mapped[float | None] = mapped_column(Numeric(12, 2, asdecimal=False))

    #: APP 月报截图全文（原来只有充电/加油有 ocr_data，月报没有）。
    #: 用户 2026-11-22 要求把图片信息写进业务表，顺手把 OCR 全文也补上，
    #: 这样「原始数据」在编辑页三张表都能看到。
    ocr_data: Mapped[str | None] = mapped_column(Text)
    #: 关联图片（用户 2026-11-22）。
    #:
    #: 用户原话：
    #:   「在订单表加 图片名 图片哈希，有新图片查询订单表是否重复」
    #:   「修正并入库 的图片和自动入库的同样处理，图片信息写入订单表」
    #:
    #: 有了这两列，「这条记录的原始截图是哪张」**直接查业务表就有**，
    #: 不用再靠 processing_tasks 反查；新图判重也能先查哈希、不跑 OCR。
    #: 文件名与哈希都存：文件名给人看，哈希给程序判重（改名不影响判重）。
    image_name: Mapped[str | None] = mapped_column(Text)
    image_hash: Mapped[str | None] = mapped_column(Text)


    __table_args__ = (
        UniqueConstraint("year", "month", name="uq_monthly_reports_year_month"),
        CheckConstraint("month >= 1 AND month <= 12", name="ck_monthly_reports_month_range"),
        Index("ix_monthly_reports_year_month", "year", "month"),
    )


class Notification(Base):
    """异常通知与人工处理状态。"""

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    category: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(Text, nullable=False, default="warning")
    title: Mapped[str] = mapped_column(Text, nullable=False)
    message: Mapped[str | None] = mapped_column(Text)
    source_type: Mapped[str | None] = mapped_column(Text)
    source_id: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=now_local)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_note: Mapped[str | None] = mapped_column(Text)

    # ---- 异常图片的快照（用户 2026-11-22） ----
    #
    # 用户原话：
    #   「给OCR 异常管理通知表加入OCR 文本 哈希 存处理状态 存文件路径 字段」
    #   「新图片先查订单表 解决重复入库，有异常再查通知表 解决重复通知」
    #
    # 为什么要存这些：
    #   · image_hash —— 判重。新图扫进来先查订单表哈希，再查这张表，
    #     两处都没有才 OCR。**不管通知是什么状态都要查**
    #     （用户明确「忽略 删除 都算已经处理过」）。
    #   · ocr_text   —— 异常图的识别全文。人工处理时必须看得见原文，
    #     而这类图没进订单表，没别的地方存。
    #   · file_path  —— 原图位置，处理时要点开对照。
    #   · image_name —— 给人看的文件名。
    #
    # 注意：只有**图片类**异常（source_type='image_record'）才填这几个字段，
    # 其它通知（如月度待结算）留空。
    image_hash: Mapped[str | None] = mapped_column(Text)
    image_name: Mapped[str | None] = mapped_column(Text)
    file_path: Mapped[str | None] = mapped_column(Text)
    ocr_text: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        Index("ix_notifications_status_created", "status", "created_at"),
        Index("ix_notifications_image_hash", "image_hash"),
    )


# --------------------------------------------------------------------------
# 图片台账与 OCR 辅助结构
# --------------------------------------------------------------------------


class ImageRecord(Base):
    """原始图片记录（目录监控使用）。"""

    __tablename__ = "image_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    file_path: Mapped[str | None] = mapped_column(Text)
    file_name: Mapped[str | None] = mapped_column(Text)
    file_hash: Mapped[str | None] = mapped_column(Text)
    file_size: Mapped[int | None] = mapped_column(Integer)
    image_type: Mapped[str | None] = mapped_column(Text)  # charge / monthly / fuel
    source_dir: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(Text)
    captured_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=now_local)

    __table_args__ = (Index("ix_image_records_file_hash", "file_hash"),)



class OcrTextCache(Base):
    """OCR 文本缓存（用户 2026-11-22 新建）。

    为什么需要这张表：
        OCR 跑完到「判定入库 / 判定异常」之间有一个中间态，
        这时候还没有业务记录、也还没有异常通知，OCR 文本得有地方放。

    为什么用 **file_name** 作键而不是 image_id：
        用户已经把图片关系统一改成「文件名 + 哈希」，
        `image_id` 和 `image_records` 正在移除。
        用文件名对齐，跟订单表 / 通知表的口径完全一致。

    语义：**只保留每张图最新一次的识别结果**。
        同一张图重跑 OCR 时覆盖（不累积），否则特征词命中数会虚高。

    可以随时清空：清掉只会让下次重试重跑一次 OCR，不会丢业务数据。
    """

    __tablename__ = "ocr_text_cache"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    #: 图片文件名（含扩展名），与业务表 / 通知表的 image_name 同口径
    file_name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    #: OCR 引擎名（RapidOCR / …）
    engine: Mapped[str | None] = mapped_column(Text)
    #: 识别出的完整文本
    raw_text: Mapped[str | None] = mapped_column(Text)
    #: 逐行结果（含坐标与置信度）—— 加油机照片解析要按位置找数字行
    parsed_json: Mapped[str | None] = mapped_column(Text)
    #: 平均置信度
    confidence: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=now_local
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=now_local, onupdate=now_local
    )



class AppSetting(Base):
    """键值配置表：目前用于保存页面标题与品牌图标等可在 Web 上调整的设置。

    为什么放数据库而不是环境变量：这些是"界面偏好"需要用户随时在页面上改，
    改完立即生效、无需重建容器；而密码这类安全凭据仍然只放环境变量。
    """

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=now_local, onupdate=now_local
    )


