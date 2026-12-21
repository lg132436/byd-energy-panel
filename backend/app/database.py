"""数据库连接、建表与视图创建。

统一使用同步 SQLAlchemy（SQLite 单文件，无需异步驱动）。
读取全部流水的视图 v_all_transactions 用原生 SQL 创建，避免 ORM 表达式与
UNION ALL 的类型推断差异。
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from . import config
from .models import Base

logger = logging.getLogger("byd-energy-panel")

_engine: Engine | None = None
_SessionFactory: sessionmaker[Session] | None = None


#: ⚠⚠ 2026-12-14：视图定义变更后，**必须先 DROP 再 CREATE**。
#:
#: `CREATE VIEW IF NOT EXISTS` 的语义是「已有就什么都不做」——
#: 已部署的数据库里旧视图一直存在，改了定义也不会生效，
#: 会出现「代码已改、线上还是旧行为」的隐形 bug。
ALL_TRANSACTIONS_VIEW_DROP = "DROP VIEW IF EXISTS v_all_transactions"

ALL_TRANSACTIONS_VIEW = """
CREATE VIEW v_all_transactions AS
SELECT
    'charge'                AS record_type,
    c.id                    AS source_id,
    -- ⚠⚠ 2026-12-14（用户）：「全部明细 日期时间 时间全是 2026-12-12 00:00，
    --   少了时分显示。」
    --
    --   根因：原来取 `c.charge_date`，这个字段**只存日期**（时分恒为 00:00）。
    --   `start_time` 才是带时分的完整时间。
    --
    --   为什么用 COALESCE：已有数据可能只有 charge_date 没有 start_time，
    --     那时回退到 charge_date（至少日期是对的）。
    COALESCE(c.start_time, c.charge_date) AS record_date,
    -- 全部明细的充电记录需要时间轴与详情使用原始起止时间。
    -- 这两个字段本来就是充电订单的公开字段（见 privacy.CHARGING_PUBLIC_FIELDS），
    -- 这里只是让统一视图带上它们，不新增业务字段。
    c.start_time            AS start_time,
    c.end_time              AS end_time,
    -- ⚠⚠ 2026-12-14（用户）：「前台 全部明细 流水详情 会显示 油品标号
    --   巳子未庚卯戌充电站。充电站的名字也是隐私数据。
    --   充电订单直接不要返回充电站（station_name）。」
    --
    --   原来是 `COALESCE(c.station_name, c.order_no)`，把充电站名（或订单号）
    --   当成「油品标号」展示 —— 前台全部明细的「油品标号」列就显示成了充电站名。
    --
    --   ⚠ 为什么直接置 NULL 而不是去掉这一列：
    --     UNION ALL 两侧字段数必须一致；而且加油记录仍需要这一列显示真实油品标号。
    --     充电行本来就没有「油品标号」这个概念，留空才对。
    NULL                    AS description,
    c.total_amount          AS amount,
    c.paid_amount           AS paid_amount,
    c.electricity_fee       AS electricity_fee,
    c.service_fee           AS service_fee,
    c.energy_kwh            AS quantity,
    'kWh'                   AS quantity_unit,
    c.unit_price            AS unit_price,
    c.duration_minutes      AS duration_minutes,
    c.note                  AS note,
    -- ⚠ 2026-12-14（用户）：「全部明细 要加上充电订单的开始和结束 SOC 列。」
    c.start_soc             AS start_soc,
    c.end_soc               AS end_soc,
    c.soc_delta             AS soc_delta
FROM charging_orders AS c
UNION ALL
SELECT
    'fuel'                  AS record_type,
    f.id                    AS source_id,
    f.fuel_date             AS record_date,
    -- 加油没有充电起止时间的概念，保持 NULL（UNION ALL 字段数必须一致）
    NULL                    AS start_time,
    NULL                    AS end_time,
    f.fuel_grade            AS description,
    f.amount                AS amount,
    f.paid_amount           AS paid_amount,
    NULL                    AS electricity_fee,
    NULL                    AS service_fee,
    f.volume_liters         AS quantity,
    'L'                     AS quantity_unit,
    f.unit_price            AS unit_price,
    NULL                    AS duration_minutes,
    f.note                  AS note,
    -- 加油没有 SOC 概念，保持 NULL（UNION ALL 字段数必须一致）
    NULL                    AS start_soc,
    NULL                    AS end_soc,
    NULL                    AS soc_delta
FROM fuel_orders AS f
"""


def _apply_sqlite_pragmas(dbapi_connection, _record) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
    finally:
        cursor.close()


def get_engine() -> Engine:
    """惰性创建全局引擎。"""
    global _engine, _SessionFactory
    if _engine is None:
        config.ensure_dirs()
        _engine = create_engine(
            f"sqlite:///{config.DB_PATH.as_posix()}",
            future=True,
            connect_args={"check_same_thread": False, "timeout": 30},
        )
        event.listen(_engine, "connect", _apply_sqlite_pragmas)
        _SessionFactory = sessionmaker(bind=_engine, expire_on_commit=False, future=True)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    if _SessionFactory is None:
        get_engine()
    assert _SessionFactory is not None
    return _SessionFactory


@contextmanager
def session_scope() -> Iterator[Session]:
    """事务上下文：异常回滚，正常提交。"""
    factory = get_session_factory()
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_db(engine: Engine | None = None) -> None:
    """建表 + 建视图 + 补齐后加的列 + 列改名 + 强化核心字段约束（幂等）。"""
    eng = engine or get_engine()
    Base.metadata.create_all(eng)
    _ensure_columns(eng)
    # ⚠ 2026-12-10：raw_data → ocr_data（充电/加油/月报三张表）
    _rename_columns(eng)
    _enforce_charging_core_not_null(eng)
    # 清理已废弃的识别规则表与 layout_rule 列
    _drop_legacy_1_0(eng)
    with eng.begin() as conn:
        # ⚠ 2026-12-14：先 DROP 再 CREATE，保证视图定义跟代码一致
        #   （CREATE VIEW IF NOT EXISTS 对已存在的视图不生效）
        conn.execute(text(ALL_TRANSACTIONS_VIEW_DROP))
        conn.execute(text(ALL_TRANSACTIONS_VIEW))


#: 充电订单的「核心四字段」—— 用户 2026-11-14 明确前三项、2026-11-17 增加时长。
#: 缺任一都不可入库（见 services/charging_ingest_rules.py）。
#:
#: ⚠ 2026-11-17 新增 `duration_minutes`。加约束前已核对生产库 247 条：
#:   四项全部有值（0 NULL），迁移安全。
#: ⚠ `duration_minutes` 是后加的列（在 ADDITIVE_COLUMNS 里补的），
#:   老库上它可能是 `NULL` 允许状态，本函数会对它补 NOT NULL。
CHARGING_CORE_COLUMNS: tuple[str, ...] = (
    "charge_date", "total_amount", "energy_kwh", "duration_minutes",
)


def _enforce_charging_core_not_null(eng: Engine) -> None:
    """给 charging_orders 的核心四字段加 NOT NULL 约束（幂等）。

    为什么需要重建表
    ---------------
    SQLite **不支持** `ALTER TABLE ... ALTER COLUMN ... SET NOT NULL`。
    唯一办法是「建新表 → 拷数据 → 删旧表 → 改名」这一套（官方推荐流程）。

    安全措施
    --------
    1. 先检查这几列是否已经 NOT NULL，已满足就直接返回（幂等）。
    2. 再检查是否存在 NULL 行；**有 NULL 就不动**，只记警告，
       避免把已有数据静默改成 0 或空串（那是猜测数据）。
    3. 整个过程在**单个事务**里完成，失败自动回滚，原表不受影响。
    4. 复制时保留原有索引与视图（视图在 init_db 里重建）。
    """
    table = "charging_orders"
    with eng.begin() as conn:
        try:
            info = list(conn.execute(text(f"PRAGMA table_info({table})")))
        except Exception:  # noqa: BLE001 - 表不存在
            return
        if not info:
            return

        # {列名: (类型, notnull)}
        cols = {row[1]: (row[2], row[3]) for row in info}

        missing_cols = [c for c in CHARGING_CORE_COLUMNS if c not in cols]
        if missing_cols:
            return

        already = all(cols[c][1] == 1 for c in CHARGING_CORE_COLUMNS)
        if already:
            return  # 已满足，直接返回

        # 检查 NULL 行：有就不动（不猜测、不填充）
        null_counts = {}
        for c in CHARGING_CORE_COLUMNS:
            n = conn.execute(
                text(f"SELECT COUNT(*) FROM {table} WHERE {c} IS NULL")
            ).scalar_one()
            if n:
                null_counts[c] = n
        if null_counts:
            logger.warning(
                "charging_orders 存在核心字段为 NULL 的记录 %s，"
                "跳过 NOT NULL 约束迁移（需先人工补全，不会自动填值）。",
                null_counts,
            )
            return

        logger.info("开始为 charging_orders 核心四字段添加 NOT NULL 约束…")

        # ⚠ 关键：`v_all_transactions` 视图依赖 charging_orders 表。
        # SQLite 在 DROP/RENAME 时如果视图引用了该表会直接报错：
        #   "error in view v_all_transactions: no such table: main.charging_orders"
        # （实测踩过）。所以必须**先删视图，重建表后再建回来**。
        had_view = conn.execute(text(
            "SELECT COUNT(*) FROM sqlite_master "
            "WHERE type='view' AND name='v_all_transactions'"
        )).scalar_one()
        if had_view:
            conn.execute(text("DROP VIEW IF EXISTS v_all_transactions"))
            logger.info("已临时删除 v_all_transactions 视图（迁移后重建）")

        # 1) 建新表（结构与原表一致，但核心四字段 NOT NULL）
        col_defs = []
        for row in info:
            name = row[1]
            ctype = row[2] or ""
            notnull = row[3]
            default = row[4]
            pk = row[5]
            parts = [f'"{name}"', ctype]
            if pk:
                parts.append("PRIMARY KEY AUTOINCREMENT")
            else:
                if notnull or name in CHARGING_CORE_COLUMNS:
                    parts.append("NOT NULL")
                if default is not None:
                    parts.append(f"DEFAULT {default}")
            col_defs.append(" ".join(parts))

        conn.execute(text(
            f"CREATE TABLE {table}__new ({', '.join(col_defs)})"
        ))

        # 2) 拷数据
        names = ", ".join(f'"{row[1]}"' for row in info)
        conn.execute(text(
            f"INSERT INTO {table}__new ({names}) SELECT {names} FROM {table}"
        ))

        # 3) 删旧表、改名
        conn.execute(text(f"DROP TABLE {table}"))
        conn.execute(text(f"ALTER TABLE {table}__new RENAME TO {table}"))

        # 4) 重建索引
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_charging_orders_charge_date "
            "ON charging_orders (charge_date)"
        ))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_charging_orders_order_no "
            "ON charging_orders (order_no)"
        ))

        # 5) 重建视图（⚠ 2026-12-14：这里 DROP 已在上面做过，直接 CREATE）
        if had_view:
            conn.execute(text(ALL_TRANSACTIONS_VIEW))
            logger.info("已重建 v_all_transactions 视图")

        logger.info("charging_orders 核心四字段已设为 NOT NULL")


#: 后加的列：create_all 不会给已存在的表补列，这里手工补。
#: 只做「加列」，绝不改已有列，因此对正式库是安全的。
ADDITIVE_COLUMNS: tuple[tuple[str, str, str], ...] = (
    # APP 月报「最长行驶里程」（用户 2026-11-15 要求新增，覆盖任务书 6.3 的保守做法）。
    # 只做展示字段，不参与 KPI 计算；没有数据时保持 NULL（不猜测、不回填 0）。
    ("monthly_reports", "max_trip_km", "NUMERIC(12, 2)"),
    # ---- 图片信息写进业务表（用户 2026-11-22） ----
    # 「在订单表加 图片名 图片哈希」「修正并入库 的图片和自动入库的同样处理」
    # 加了之后：查一条记录就知道它的原始截图是哪张，新图判重也能先查哈希。
    ("charging_orders", "image_name", "TEXT"),
    ("charging_orders", "image_hash", "TEXT"),
    ("fuel_orders", "image_name", "TEXT"),
    ("fuel_orders", "image_hash", "TEXT"),
    ("monthly_reports", "image_name", "TEXT"),
    ("monthly_reports", "image_hash", "TEXT"),
    # 月报原来没有 OCR 全文列，顺手补上，三张表的编辑页都能看「原始数据」
    # ⚠ 2026-12-10：这一列已改名为 `ocr_data`，补列交给 `_rename_columns()`
    #   统一处理（它会 ADD COLUMN + 从旧列拷数据），这里不再重复登记。
    # ---- 异常图片快照（用户 2026-11-22） ----
    # 「给OCR 异常管理通知表加入OCR 文本 哈希 存处理状态 存文件路径 字段」
    # 用途：异常图靠哈希判重（不再反复 OCR）+ 人工处理时能看到原文和原图。
    ("notifications", "image_hash", "TEXT"),
    ("notifications", "image_name", "TEXT"),
    ("notifications", "file_path", "TEXT"),
    ("notifications", "ocr_text", "TEXT"),
)


#: 要**改名**的列（2026-12-10 用户要求）。
#:
#: 用户原话：
#:     「把raw_data字段改名为ocr_data。 充电 加油 月报 全改」
#:
#: 为什么改名：`raw_data` 这个名字读不出语义，容易让人以为存的是"原始订单数据"，
#: 而它实际存的是 **OCR 识别出的原文全文**（入库那一刻的快照）。
#: 改名后字段名自解释，也和 `ocr_text_cache` / `ocr_text` 接口的口径统一。
#:
#: 为什么不用 SQLite 的 `ALTER TABLE ... RENAME COLUMN`：
#:   群晖的 SQLite 版本虽然够（≥3.25），但 `ALTER TABLE ... RENAME COLUMN`
#:   在**表被视图引用**时会失败（`v_all_transactions` 就引用这三张表），
#:   而且改名后旧列名不再被写入，回退兼容成本高。
#:   这里改用「ADD COLUMN 新列 + UPDATE 拷数据 + 保留旧列」三步：
#:     · 幂等：新列已有数据就跳过，重启不会重复拷
#:     · 安全：旧列**不删**，万一要回退，数据还在
#:     · 无依赖：不碰视图，不需要 DROP/重建
#:   旧列会在后续版本确认稳定后再清理（见 `DROP_COLUMNS` 的说明）。
RENAME_COLUMNS: tuple[tuple[str, str, str, str], ...] = (
    # (表, 旧列, 新列, 类型)
    ("charging_orders", "raw_data", "ocr_data", "TEXT"),
    ("fuel_orders", "raw_data", "ocr_data", "TEXT"),
    ("monthly_reports", "raw_data", "ocr_data", "TEXT"),
)


def _rename_columns(eng: Engine) -> None:
    """把旧列名换成新列名（幂等）：ADD 新列 → UPDATE 拷数据 → 旧列保留。

    用户 2026-12-10：「把raw_data字段改名为ocr_data。 充电 加油 月报 全改」

    三步做法（为什么不用 `ALTER TABLE ... RENAME COLUMN` 见 `RENAME_COLUMNS` 的说明）：
      ① 新列不存在 → `ALTER TABLE ADD COLUMN` 加上
      ② 新列为空、旧列有值 → `UPDATE ... SET 新列 = 旧列` 拷过去
      ③ 旧列**不删** —— 数据还在，随时能回退

    ⚠ 幂等边界（重启不会重复拷，也不会覆盖人工改过的值）：
       只在新列为 NULL/空串时才拷。这样：
         · 首次升级：新列全空 → 全量拷一遍
         · 之后重启：新列已有值 → 跳过，不会拿旧列把新值覆盖回去
    """
    with eng.begin() as conn:
        for table, old_col, new_col, ddl in RENAME_COLUMNS:
            try:
                existing = {
                    row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))
                }
            except Exception:  # noqa: BLE001 - 表不存在时跳过
                continue
            if not existing:
                continue

            # ① 补新列
            if new_col not in existing:
                conn.execute(
                    text(f"ALTER TABLE {table} ADD COLUMN {new_col} {ddl}")
                )
                logger.info("数据库补列：%s.%s", table, new_col)

            # 旧列不存在（全新库）→ 无需拷
            if old_col not in existing:
                continue

            # ② 只拷新列为空的那些行
            result = conn.execute(text(
                f"UPDATE {table} SET {new_col} = {old_col} "
                f"WHERE ({new_col} IS NULL OR {new_col} = '') "
                f"  AND {old_col} IS NOT NULL AND {old_col} != ''"
            ))
            n = result.rowcount or 0
            if n:
                logger.info(
                    "数据库列改名：%s.%s → %s（拷贝 %s 行，旧列保留可回退）",
                    table, old_col, new_col, n,
                )


#: 要**删除**的废弃列。
#:
#: 用户原话：
#:     「识别规则（layout_rule）字段 当时清理规则功能的时候这个为什么没删？清理掉」
#:
#: 当时只清了服务层和路由，数据库列被当成"兼容旧数据"留下了 ——
#: 但没有任何代码再读它，前端那一列永远是空。属于漏删。
#:
#: SQLite 从 3.35 起支持 `ALTER TABLE ... DROP COLUMN`，
#: 群晖的 SQLite 版本满足；不支持时静默跳过（列留着不影响功能）。
DROP_COLUMNS: tuple[tuple[str, str], ...] = (
    ("charging_orders", "layout_rule"),
)


#: 要整表删除的废弃表。
#:
#: 这些表不再被任何业务逻辑读写。
#:   · `ocr_layout_rules`      识别规则（一个规则 = 一种版式）
#:   · `ocr_layout_keywords`   规则的特征词 / 排除词
#:   · `platform_parser_configs` 解析配置（从样图学出来的字段映射）
DROP_TABLES: tuple[str, ...] = (
    "ocr_layout_keywords",      # 先删子表（有外键）
    "platform_parser_configs",
    "ocr_layout_rules",         # 最后删主表
)


def _ensure_columns(eng: Engine) -> None:
    """给老库补上后加的列（幂等，列已存在就跳过）。"""
    with eng.begin() as conn:
        for table, column, ddl in ADDITIVE_COLUMNS:
            try:
                existing = {
                    row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))
                }
            except Exception:  # noqa: BLE001 - 表不存在时跳过
                continue
            if not existing or column in existing:
                continue
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
            logger.info("数据库补列：%s.%s", table, column)


def _drop_legacy_1_0(eng: Engine) -> None:
    """幂等清理已废弃的表与列（不存在则跳过）。"""
    with eng.begin() as conn:
        # ---- ① 清理废弃表 ----
        for table in DROP_TABLES:
            try:
                exists = conn.execute(
                    text(
                        "SELECT name FROM sqlite_master "
                        "WHERE type='table' AND name=:n"
                    ),
                    {"n": table},
                ).scalar()
                if not exists:
                    continue
                conn.execute(text(f"DROP TABLE IF EXISTS {table}"))
                logger.info("数据库清理：已删除废弃表 %s", table)
            except Exception as exc:  # noqa: BLE001 - 删表失败不阻塞启动
                logger.warning("数据库清理：删除表 %s 失败（%s）", table, exc)

        # ---- ② 清理废弃列 ----
        for table, column in DROP_COLUMNS:
            try:
                cols = {
                    row[1]
                    for row in conn.execute(text(f"PRAGMA table_info({table})"))
                }
                if not cols or column not in cols:
                    continue
                conn.execute(
                    text(f"ALTER TABLE {table} DROP COLUMN {column}")
                )
                logger.info("数据库清理：已删除废弃列 %s.%s", table, column)
            except Exception as exc:  # noqa: BLE001 - 旧 SQLite 不支持则跳过
                logger.warning(
                    "数据库清理：删除列 %s.%s 失败（%s）——"
                    "列留着不影响功能，可忽略",
                    table, column, exc,
                )


def reset_global_engine() -> None:
    """测试或多库场景下重置全局连接。"""
    global _engine, _SessionFactory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionFactory = None
