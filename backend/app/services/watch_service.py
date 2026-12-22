"""数据源目录监控：新图片自动 OCR → 校验 → 入库，异常进通知中心。

设计要点（对齐《总开发流程》7.3 / 7.4 与用户 2026-11-15 的原文
「以后是自动监控目录，然后识别入库，异常进通知」）
--------------------------------------------------------------
1. **三个目录各自独立**，目录决定业务类型，不做图片分类。
2. **不复制、不移动、不删除用户的原图**：照片本来就在 NAS 自己的目录里，
   再复制一份只会让 NAS 出现两个真相源（删了原图，库里还挂着副本）。
   所以 `image_records.file_path` 存绝对路径。
3. **同一张图不重复入账**：
   * 第一层：按 **内容 SHA256** 判重 —— 同一张图换个文件名再放进来也不会重复处理；
   * 第二层：`image_records` / `processing_tasks` 已存在记录的直接跳过；
   * 第三层：业务层判重（充电订单 `charging_dedup`、加油按 F-08 ⑤、
     月报同日历月不覆盖）。
4. **文件是否写完**：Immich / SMB 拷贝大图时会出现「文件已在目录里但还没写完」。
   只处理「大小连续两轮不变且静置超过 `STABLE_SECONDS`」的文件，
   否则下一轮再看；不靠 `sleep` 死等，避免拖住整轮扫描。
5. **容器重启可恢复**：状态全在 SQLite 里，没有内存队列。
   重启后重扫目录，未处理的图自然被捡起来；已入账的被幂等逻辑挡住。
6. **不静默失败**：目录不存在 / 不可读 / 两个业务配了同一个目录，
   都会写一条后台通知（`watch_dir_problem`），目录恢复后自动归档该通知。
7. **单线程后台线程 + 可停止事件**：不引 watchdog 依赖，
   用可配置间隔的轮询（默认 30 秒）。群晖上目录变化不频繁，
   轮询的实现与排障成本远低于 inotify 事件队列；
   而且 `os.scandir` 一次几千个文件也只要毫秒级。
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from .. import config, database
from ..models import (
    ChargingOrder,
    FuelOrder,
    ImageRecord,
    MonthlyReport,
    Notification,
)
from . import image_ownership, image_pipeline, notify, watch_settings
from .image_meta import image_dimensions
from .image_store import IMAGE_SUFFIXES
from .timeutil import now_local

logger = logging.getLogger("byd-energy-panel.watch")

#: 文件静置多久才认为「写完了」（秒）。Immich / SMB 拷 15MB 大图要几秒。
STABLE_SECONDS = 20

#: 轮询间隔的单位是**分钟**（用户 2026-11-15 明确要求：
#: 「扫描间隔最低 60 秒，单位改成分钟，默认 5 分钟」）。
#:
#: 内部一律按秒计时（`_sleep_interval` 返回秒），
#: 存储与界面都用分钟，避免两套单位换算出错。
DEFAULT_INTERVAL_MIN = 5
MIN_INTERVAL_MIN = 1          # = 60 秒，用户指定的下限
MAX_INTERVAL_MIN = 60         # = 1 小时，再长就不如手动点了

SECONDS_PER_MINUTE = 60

#: 兼容旧代码 / 测试里对「秒」的引用
DEFAULT_INTERVAL = DEFAULT_INTERVAL_MIN * SECONDS_PER_MINUTE
MIN_INTERVAL = MIN_INTERVAL_MIN * SECONDS_PER_MINUTE
MAX_INTERVAL = MAX_INTERVAL_MIN * SECONDS_PER_MINUTE

#: 每轮每目录最多处理多少张新图，避免一次倒入几百张时把 CPU 占满、
#: 让 Web 请求（同一进程内的 OCR 是同步的）卡住。
MAX_PER_ROUND = 8
#: 外部图片目录的资源上限，与手工上传路径的 12MB 对齐。
MAX_MONITOR_IMAGE_BYTES = 12 * 1024 * 1024
MAX_MONITOR_IMAGE_PIXELS = 60_000_000

#: 单张图失败后的重试上限（之后不再自动重试，等人工在「OCR 异常管理」处理）
MAX_ATTEMPTS = 3

#: 存储键名保持 `interval_seconds` 不变：老库里已有这个键，
#: 改名会导致升级后用户配过的间隔被重置。读取时按「分钟」解释它的值。
KEY_INTERVAL = "watch.interval_seconds"

#: 「上一轮看到但还没稳定的文件」缓存：绝对路径 → (大小, 首次看到该大小的时刻)。
#:
#: ⚠ 2026-11-26 修 bug：这份缓存原来是**纯进程内**的模块级字典，
#:   要求"同一进程连续两轮看到同一文件且大小不变"才认为写完了。
#:   于是出现两个现实问题：
#:     ① 后台常驻线程没事，但**手动触发扫描**（脚本 / 接口点一下）每次
#:        都是新进程，缓存是空的 → 永远停在第一轮 → 全部判「未稳定」，
#:        一张都不处理。实测：15 张图手动扫了两轮，processed 全是 0。
#:     ② 容器重启后的第一轮也必然全跳过（本质同 ①）。
#:   现在改为**同时落库**（`app_settings.watch.stable.*`），进程内缓存只做
#:   快路径；进程没了也能从库里读到上次观察到的 size + 时刻。
#:
#: 只保留未被清理的条目：超过 `_STABLE_CACHE_TTL` 的旧记录视为过期，
#: 避免文件改名/删除后越积越多。
STABLE_CACHE_KEY_PREFIX = "watch.stable."

#: 缓存条目多久算过期（秒）。比静置窗口长得多，防止机器隔夜后才扫描时
#: 把"昨天看到的 0 字节文件"当成刚写一半。
_STABLE_CACHE_TTL = 24 * 3600

#: 进程内快路径缓存（不跨进程，但省掉每次 stat 后的 DB 往返）
_seen_unstable: dict[str, tuple[int, float]] = {}


@dataclass
class ScanOutcome:
    """一轮扫描的结果（给接口 / 日志用）。"""

    kind: str
    path: str
    discovered: int = 0
    processed: int = 0
    written: int = 0
    skipped: int = 0
    failed: int = 0
    #: 因「忽略已存在文件」而跳过的数量（接入前就在目录里的）
    ignored_existing: int = 0
    #: 本轮是否刚为这个目录建立了基线（界面提示用）
    baseline_created: float | None = None
    items: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "label": watch_settings.LABEL_BY_KIND.get(self.kind, self.kind),
            "path": self.path,
            "discovered": self.discovered,
            "processed": self.processed,
            "written": self.written,
            "skipped": self.skipped,
            "failed": self.failed,
            "ignored_existing": self.ignored_existing,
            "baseline_created": self.baseline_created,
            "items": self.items,
        }


# ---------------------------------------------------------------------------
# 配置：轮询间隔
# ---------------------------------------------------------------------------


def get_interval_minutes(session: Session) -> int:
    """读取轮询间隔（**分钟**，界面与存储都用这个单位）。"""
    from . import settings_store

    raw = settings_store.get(session, KEY_INTERVAL)
    try:
        value = int(raw) if raw is not None else DEFAULT_INTERVAL_MIN
    except (TypeError, ValueError):
        value = DEFAULT_INTERVAL_MIN
    return max(MIN_INTERVAL_MIN, min(MAX_INTERVAL_MIN, value))


def set_interval_minutes(session: Session, minutes: int) -> int:
    """保存轮询间隔（分钟），返回夹紧后的值。"""
    from . import settings_store

    value = max(MIN_INTERVAL_MIN, min(MAX_INTERVAL_MIN, int(minutes)))
    settings_store.set(session, KEY_INTERVAL, str(value))
    return value


def get_interval(session: Session) -> int:
    """轮询间隔（**秒**）——给 `Event.wait()` 用。"""
    return get_interval_minutes(session) * SECONDS_PER_MINUTE


def set_interval(session: Session, seconds: int) -> int:
    """按**秒**设置间隔（内部换算成分钟保存），返回夹紧后的秒数。

    保留这个函数是为了兼容测试与内部调用；后台接口用的是
    `set_interval_minutes`，避免把「分钟」和「秒」两套单位混在一起。
    """
    minutes = max(1, round(int(seconds) / SECONDS_PER_MINUTE))
    return set_interval_minutes(session, minutes) * SECONDS_PER_MINUTE


# ---------------------------------------------------------------------------
# 单张图片：登记 + 处理
# ---------------------------------------------------------------------------


def file_hash_of(path: Path, *, chunk: int = 1024 * 1024) -> str | None:
    """算文件内容 SHA256（分块读，避免把 15MB 大图整个读进内存）。"""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            while True:
                block = fh.read(chunk)
                if not block:
                    break
                digest.update(block)
    except OSError:
        return None
    return digest.hexdigest()


def _already_registered(db: Session, path: Path, digest: str) -> ImageRecord | None:
    """这张图是否已经登记过（按路径 / 同名 / 同内容三种情况）。

    这里的判定决定了「用户改名后会发生什么」，踩过两次坑，现在分三条：

        1. **绝对路径完全相同** → 同一张图，返回旧记录（正常轮询）
        2. **同名、同内容、路径不同** → 同一张图搬了目录，返回旧记录
        3. **同内容但文件名不同** → 用户有意改名，返回旧记录**并由调用方迁移**：
           把旧记录的 path/name 更新成新值，并归档旧通知，然后重新识别。

    ⚠ 为什么第 3 条不是"当成新图另开一条"（`实测 2026-11-18`）：
        最初的实现是"返回 None，让它重新登记"。结果：
            改名 → 新增 image_record #20 + 新通知 #10 ✅
            但旧记录 #19 和旧通知 #9 **原封不动留在库里**，
            而 #19 的 file_path 指向的文件已经不存在了 ——
            用户在「OCR 异常管理」里点开 #9，图片框是个破图，
            既看不到原图、也没法处理（补了字段也没用，文件都没了）。

        用户原话：「既然你知道图片是一样的 就该做出处理。
                  比如删除旧通知，生成新通知。」

        所以正确做法是**迁移**而不是**新建**：
            * 旧记录保留 id（业务关联不丢），更新 file_path / file_name / file_size
            * 旧通知标记为 resolved（附「文件已改名」说明），从待处理列表消失
            * 清掉「已见清单」里的旧名字，让新名字能被当成新文件处理
            * 状态重置为 pending_ocr，重新走一遍识别

    Returns:
        命中的旧记录；返回时调用方需要判断 `record.file_name != path.name`
        来触发迁移。全新的图返回 None。
    """
    by_path = db.execute(
        select(ImageRecord).where(ImageRecord.file_path == str(path))
    ).scalars().first()
    if by_path is not None:
        return by_path

    # 同名 + 同内容 → 目录搬家，仍算同一张（不迁移，只更新路径）
    same_name = db.execute(
        select(ImageRecord).where(
            ImageRecord.file_name == path.name,
            ImageRecord.file_hash == digest,
        )
    ).scalars().first()
    if same_name is not None:
        return same_name

    # 同内容但名字不同 → 用户改名，返回旧记录交给调用方迁移
    same_content = db.execute(
        select(ImageRecord).where(ImageRecord.file_hash == digest)
    ).scalars().first()
    return same_content


def _migrate_renamed_record(
    db: Session, record: ImageRecord, path: Path, *, new_size: int
) -> None:
    """把「同内容但改了名」的旧记录迁移到新文件名，并归档它的旧通知。

    为什么要归档旧通知（用户 2026-11-18）：
        旧通知指向的文件已经不存在了，留着它只会让用户在
        「OCR 异常管理」里点开一个破图 —— 看不到原图、也处理不了。
        改名本身就是一次"重试意图"，应该让旧的失败结论作废。

    ⚠ 不删除通知本身，而是标记 `resolved`（附说明）：
        保留审计痕迹，用户在「全部」视图里仍能查到"这条是因为改名而关闭的"。

    ⚠⚠ 2026-12-02（用户问「订单关联的图会不会自动更新？」）：

        **原来的实现只改 image_records，不动业务表**，导致图片打不开：

            改名后：image_records.file_name = new.jpg   ✅
                     fuel_orders.image_name  = old.jpg   ❌ 没跟着变
                              ↓
                    resolve_path() 拼出「目录/old.jpg」→ 文件不存在
                              ↓
                    详情弹窗「查看原图」404、编辑页图片框空白

        根因：业务表的 `image_name` 才是**图片关联的唯一依据**
        （用户 2026-11-22：「订单表有 image_name 了 不需要 image_path」），
        `image_records` 只是台账。改名必须两边一起改。

        现在补上「按旧文件名把所有业务表的 image_name 改成新名」。
        三张表的语义一致（都是「这条记录用的是哪张图」），所以一起处理。
    """
    from . import notify

    old_name = record.file_name
    old_path = record.file_path
    old_hash = record.file_hash

    record.file_path = str(path)
    record.file_name = path.name
    record.file_size = new_size
    # 重置状态：改名往往是为了修正时间等字段，必须重新识别一遍
    # （ImageRecord 没有独立的错误信息列，失败原因记在通知里）
    record.status = "pending_ocr"

    # ⚠ 关键修复：业务表的 image_name 必须跟着改，否则图片打不开
    updated = _rename_in_business_tables(db, old_name, path.name, old_hash=old_hash)

    # 归档这条图的所有未处理 OCR 异常
    archived = db.execute(
        select(notify.Notification).where(
            notify.Notification.source_type == "image_record",
            notify.Notification.source_id == record.id,
            notify.Notification.status.in_((notify.STATUS_PENDING, notify.STATUS_PROCESSING)),
        )
    ).scalars().all()
    for item in archived:
        item.status = notify.STATUS_RESOLVED
        item.resolved_at = now_local()
        item.resolution_note = (
            f"文件已改名：{old_name} → {path.name}，旧结论作废，将按新文件名重新识别"
        )

    # 通知表里记的图片名也一起改（前端列表显示用；不改会显示已不存在的旧名）
    for item in db.execute(
        select(notify.Notification).where(
            notify.Notification.image_name == old_name,
        )
    ).scalars().all():
        item.image_name = path.name

    db.commit()
    logger.info(
        "检测到图片改名，已迁移记录 #%s：%s → %s"
        "（归档 %s 条旧通知，同步 %s 条业务记录）",
        record.id, old_name, path.name, len(archived), updated,
    )


def _rename_in_business_tables(
    db: Session, old_name: str, new_name: str, *, old_hash: str | None = None
) -> int:
    """把三张业务表里指向 `old_name` 的 `image_name` 改成 `new_name`。

    为什么三张表都要改：
      图片关联的唯一依据是业务表自己的 `image_name`
      （用户 2026-11-22：「订单表有 image_name 了 不需要 image_path」）。
      改名的图属于哪个业务不确定（同一张图可能先后被不同流程引用），
      逐表更新最稳妥 —— 没命中的表更新 0 行，无副作用。

    ⚠ 用 `synchronize_session=False` 直接发 UPDATE：
      这里不需要把 ORM 对象刷进内存，只是批量改列，走 SQL 更快也不会
      因为对象状态不一致而漏改。

    Returns:
        实际更新的行数（三张表合计）。
    """
    from ..models import ChargingOrder, FuelOrder, MonthlyReport

    total = 0
    for model in (ChargingOrder, FuelOrder, MonthlyReport):
        stmt = update(model).where(model.image_name == old_name)
        if old_hash:
            stmt = stmt.where(or_(model.image_hash.is_(None), model.image_hash == old_hash))
        result = db.execute(
            stmt.values(image_name=new_name, updated_at=now_local())
            .execution_options(synchronize_session=False)
        )
        total += result.rowcount or 0
    return total


def register_file(db: Session, kind: str, path: Path) -> tuple[ImageRecord | None, bool]:
    """把目录里的一个文件登记进 `image_records`。

    Returns:
        (记录, 是否新建)。

        三种情况：
          * 全新图           → 新建记录，返回 (新记录, True)
          * 已登记、无变化   → 返回 (旧记录, False)
          * **同内容但改名** → **迁移旧记录**（更新路径/名字 + 归档旧通知），
                              返回 (旧记录, True) —— 当作"需要重新处理"，
                              这样调用方会重新跑识别，且不会留下指向失效路径的通知。

        ⚠ 改名返回 `True` 的原因（用户 2026-11-18）：
            改名是一次"重试意图"（加油机照片靠文件名提供时间），
            必须重新识别。返回 False 会被 `process_file` 当成
            "已存在的图、跳过"，那就又回到"改了名却没反应"的老问题。
    """
    try:
        if path.is_symlink():
            logger.warning("拒绝处理符号链接：%s", path)
            return None, False
        stat_size = path.stat().st_size
    except OSError:
        return None, False
    if stat_size <= 0 or stat_size > MAX_MONITOR_IMAGE_BYTES:
        logger.warning("拒绝处理超大/空文件：%s (%s bytes)", path, stat_size)
        return None, False
    dims = image_dimensions(path)
    if dims and dims[0] * dims[1] > MAX_MONITOR_IMAGE_PIXELS:
        logger.warning("拒绝处理超大像素图片：%s (%sx%s)", path, dims[0], dims[1])
        return None, False

    digest = file_hash_of(path)
    if digest is None:
        return None, False

    try:
        size = path.stat().st_size
    except OSError:
        return None, False

    existing = _already_registered(db, path, digest)
    if existing is not None:
        # 同内容但换了名字 → 迁移旧记录（用户 2026-11-18 的核心诉求：
        # 「既然你知道图片是一样的 就该做出处理」）
        if existing.file_name != path.name:
            _migrate_renamed_record(db, existing, path, new_size=size)
            return existing, True
        # 同名但路径变了（目录搬家）→ 只更新路径，不重跑
        if existing.file_path != str(path):
            existing.file_path = str(path)
            existing.source_dir = str(path.parent)
            db.commit()
        return existing, False

    record = ImageRecord(
        # 目录监控：保留原文件的绝对路径，系统不复制、不移动用户照片
        file_path=str(path),
        file_name=path.name,
        file_hash=digest,
        file_size=size,
        image_type=watch_settings.IMAGE_TYPE_BY_KIND.get(kind, kind),
        source_dir=str(path.parent),
        status="pending_ocr",
        captured_at=None,
        created_at=now_local(),
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record, True


def _ingested_hashes(db: Session, kind: str) -> set[str]:
    """业务表里已经入库过的**图片内容哈希**集合（内容级判重）。

    为什么需要它（用户 2026-12-02）：
        只按文件名判重，改名后必然误判 —— 同一张图换个名字就被当成新图。
        `_migrate_renamed_record()` 会把业务表的 image_name 同步成新名，
        但**扫描时拿到的还是新文件名**，`_ingested_filenames()` 里没有它。

        按 hash 判断才是唯一可靠的：「内容相同就是同一张图」，
        不管这次它叫什么名字。

    ⚠ 2026-12-14：判据统一到 `image_ownership`（孤立检测也调它），
      这里变成薄封装，保证两处永远一致。

    Returns:
        非空 hash 的集合。空/NULL 不参与（那是没记哈希的旧数据，
        按文件名判断即可）。
    """
    return image_ownership.compute_owned(db, kind).hashes


def _ingested_filenames(db: Session, kind: str) -> set[str]:
    """业务表里已经入库过的**图片文件名**集合（第 1 层判重，用户 2026-11-22）。

    用户原话：
        「把第 1 层：文件名清单改为查订单表里的文件名。这样可以少算一次哈希」

    为什么这样做更划算：
        原来的第 1 层靠 `app_settings.watch.seen.*` 这份名单，
        但它只记录"接入监控前就有什么"，**不含接入后处理过的文件**，
        所以新图仍然要走 `register_file()` → 读整个文件算 SHA256。
        NAS 上读一张几百 KB 的截图不便宜，几十张就是一次明显的 IO 峰值。

        改成先查业务表的 `image_name`：一条 SQL、走索引、不碰文件。
        命中就跳过，连文件都不用打开。

    ⚠ 2026-12-14：判据统一到 `image_ownership`（孤立检测也调它），
      这里变成薄封装，保证两处永远一致。

    Returns:
        该业务类型已入库的文件名集合（大写敏感，和 `Path.name` 一致）。
    """
    return image_ownership.compute_owned(db, kind).names


def _business_owner_of_hash(db: Session, image_hash: str | None) -> int | None:
    """这个哈希当前挂在哪条业务记录上？没有则 None。

    用来判断「这张图是不是真的已经入库了」。

    ⚠ 为什么不能只看 `image_records.status`（用户 2026-11-23 踩过）：
        用户在后台「解除关联」时，只清了订单表的 image_name/image_hash，
        **没有回头改图片台账的状态**，所以 `status` 仍然是 `ingested`。
        如果拿它当判据，这张图会被永久跳过 —— 既不入库、也不报异常。

        实测：把 050208 从订单 #220 解除关联并删掉订单后，
        三张图重新丢进监控目录，050105 / 014109 都自动入库，
        只有 050208 石沉大海。
    """
    if not image_hash:
        return None
    for model in (ChargingOrder, FuelOrder, MonthlyReport):
        hit = db.execute(
            select(model.id).where(model.image_hash == image_hash).limit(1)
        ).scalar_one_or_none()
        if hit is not None:
            return hit
    return None


def _hash_already_handled(db: Session, kind: str, record: ImageRecord) -> dict | None:
    """这张图（按哈希）是不是已经处理过了？是则返回「跳过」结果。

    用户 2026-11-22 定的两段判重：
      ① 先查**业务表**的 image_hash —— 已入库过就不必再跑（这是主判重）；
      ② 再查**通知表**的 image_hash —— 处理过但失败/被忽略/被删除的图，
         也算处理过，不该反复 OCR。

    Returns:
        跳过时返回 {file, image_id, status, message}；否则 None。
    """
    digest = record.file_hash
    if not digest:
        return None

    from . import notify as _notify

    # ① 业务表：已经成功入库
    biz_id = None
    if kind == "charge":
        biz_id = db.execute(
            select(ChargingOrder.id).where(ChargingOrder.image_hash == digest)
        ).scalar_one_or_none()
    elif kind == "fuel":
        biz_id = db.execute(
            select(FuelOrder.id).where(FuelOrder.image_hash == digest)
        ).scalar_one_or_none()
    elif kind == "monthly":
        biz_id = db.execute(
            select(MonthlyReport.id).where(MonthlyReport.image_hash == digest)
        ).scalar_one_or_none()

    if biz_id is not None:
        record.status = "ingested"
        db.commit()
        return {
            "file": record.file_name,
            "image_id": record.id,
            "status": "already_ingested",
            "message": f"该图片已入库为记录 #{biz_id}，未重复处理",
        }

    # ② 通知表：处理过（不论成功/失败/忽略/删除）
    if _notify.known_image_hash(db, digest):
        return {
            "file": record.file_name,
            "image_id": record.id,
            "status": "already_handled",
            "message": "该图片此前已处理过（可在「OCR 异常管理 → 全部」查看），未重复识别",
        }

    return None


def process_file(db: Session, kind: str, path: Path) -> dict:
    """处理目录里的一个文件：登记 → OCR → 入库。"""
    record, created = register_file(db, kind, path)
    if record is None:
        return {
            "file": path.name, "status": "unreadable",
            "message": "文件不可读，本轮跳过（下一轮重试）",
        }

    # 用户 2026-11-22：
    #   「新图片先查订单表 解决重复入库，有异常再查通知表 解决重复通知」
    #   「忽略 删除 都算已经处理过」
    #
    # 注意这里的顺序：先订单表、再通知表，两处都没有才 OCR。
    # 查通知表时**不看状态** —— 忽略/删除过的图也算处理过，
    # 否则用户删了异常通知之后，下一轮扫描会把它当新图重新 OCR 一遍。
    if created:
        hit = _hash_already_handled(db, kind, record)
        if hit is not None:
            return hit

    # 已入库的图（含「同一张图之前手工上传过」的情况）直接跳过，不重复入账。
    # 判重走各业务自己的幂等函数，不在这里重复实现。
    #
    # ⚠ 但**必须留一条通知**（用户 2026-11-19）：
    #   用户原话：「不能因为哈希相同就跳过 完全让用户什么都不知道」。
    #
    #   场景：他把加油机照片改名（想修正时间）后点「重跑」，
    #   这张图此前已作为加油记录 #N 入库 → 这里直接 skipped，
    #   结果「OCR 异常管理」里什么都没有，他以为操作失败了。
    #
    #   所以跳过时写一条 `ignored` 通知（不需要处理，但能在「全部」里查到），
    #   说明"它匹配到了哪条记录"以及"改名不会改变已入库记录"。
    # ⚠ 2026-11-23 修 bug：这里原来有个 `record.status == "ingested" or ...`，
    #   那个 `status` 分支就是 050208 石沉大海的真正元凶。
    #
    #   用户在后台「解除关联」时，只清了订单表的 image_name/image_hash，
    #   **没回头改图片台账的状态**，所以 `status` 仍是 `ingested`。
    #   于是这张图每轮扫描都在这里被判成"已入库"→ skipped，
    #   既不处理、也不报异常，彻底消失。
    #
    #   实测：050208 从订单 #220 解除关联并删掉订单后，
    #   三张图重新丢进监控目录，050105 / 014109 都自动入库，只有它没了。
    #
    #   正确判据：**看业务表里还有没有这个哈希**（`already_ingested` 已改成
    #   查业务表，是可靠的）。台账状态只作参考，不作判据。
    if not created:
        business_id = already_ingested(db, kind, record.id)
        if business_id is not None:
            _notify_already_ingested(db, kind, record, business_id)
            return {
                "file": path.name, "image_id": record.id,
                "status": "skipped",
                "message": (
                    f"该图片之前已入库（记录 #{business_id}），"
                    f"未重复写入（已在「OCR 异常管理 → 全部」留痕）"
                ),
            }
        # 台账说 ingested 但业务表查不到 → 状态过期，纠正后继续处理
        if record.status == "ingested":
            record.status = "ocr_done"
            db.commit()
            logger.info(
                "图片 #%s 台账状态为 ingested 但业务表无对应记录，已纠正为 ocr_done 并重新处理",
                record.id,
            )

    # 等人工处理的图**不再自动重跑**。
    #
    # 为什么必须挡这一条：图片识别失败后状态仍是「已识别」，
    # 若不挡，每 30 秒一轮就会重新解析一次、重新写一条通知，
    # 一晚上能刷出上千条告警（实测踩过：7 张图两轮就变成 14 条）。
    # 判定依据是「这张图是否已有未处理的 OCR 异常通知」——
    # 人工在「OCR 异常管理」里处理掉之后，通知不再是 pending，自动重试自然恢复。
    if pending_issue(db, record.id) is not None:
        return {
            "file": path.name, "image_id": record.id,
            "status": "waiting_review",
            "message": "已转为人工处理，等待在「OCR 异常管理」中核对（不会自动重试）",
        }

    # 说明（用户 2026-11-22 明确）：这里**故意不加**「复用旧记录时也查哈希」的拦截。
    #
    # 场景：用户删掉异常通知、但没勾选「同时删除图片」。
    #   → 通知没了、image_records 还在、文件还在 NAS 上。
    #   → 下一轮扫描会重新识别、再次弹出同样的异常提醒。
    #
    # 用户原话：
    #   「删通知但不删图片时，这张图会被重新处理一次，异常通知会再次出现。
    #     这样可以。因为废弃的图肯定要删除的，如果没删就是忘记勾选删除图片了，
    #     再次提醒没问题。」
    #
    # 也就是说：重复提醒在这里是**有意保留的功能**（提醒你图还占着空间），
    # 不是 bug。
    #
    outcome = image_pipeline.run_pipeline(db, record)
    ingest = outcome.get("ingest") or {}
    recognized = outcome.get("recognized") or {}
    status = ingest.get("status") or recognized.get("status") or "unknown"
    message = ingest.get("message") or recognized.get("message") or ""

    if status in ("written", "already_done", "duplicate"):
        return {
            "file": path.name, "image_id": record.id,
            "status": status, "written": True, "message": message,
        }
    if status == "error":
        return {
            "file": path.name, "image_id": record.id,
            "status": "error", "message": message,
        }
    return {
        "file": path.name, "image_id": record.id,
        "status": status, "written": False, "message": message,
    }


def _notify_already_ingested(
    db: Session, kind: str, record: ImageRecord, business_id: int | None
) -> None:
    """「这张图此前已入库，本次跳过」时留一条痕（用户 2026-11-19）。

    为什么需要（用户原话：「不能因为哈希相同就跳过 完全让用户什么都不知道」）：
        加油机照片的时间只能来自 EXIF 或 `IMG_YYYYMMDD_HHMMSS` 文件名。
        用户改文件名后重跑，期望看到"疑似重复"或"缺时间"这类提示，
        但因为这张图此前已入库，`process_file` 在进业务层之前就 skipped 了
        —— 界面一片空白，用户以为操作没生效。

    状态用 `ignored`：
        这不是需要人工处理的问题（数据已在库里），
        放待处理列表会变成噪音；但完全不留痕又违反"必须让用户知道"。
        归档态留痕是最合适的折中，用户能在「全部」视图里查到。

    幂等：同一张图重复跳过不刷屏 —— 已有同类未归档通知就不再新增。
    """
    from ..routers.ocr import OCR_ISSUE_CATEGORIES

    category = {
        "charge": "charge_ingest_failed",
        "monthly": "monthly_exists",
        "fuel": notify.CATEGORY_FUEL_DUPLICATE,
    }.get(kind, notify.CATEGORY_SYSTEM)
    if category not in OCR_ISSUE_CATEGORIES:
        category = notify.CATEGORY_SYSTEM

    title = "图片此前已入库，本次未重复处理"
    message = (
        f"这张图（{record.file_name}）此前已入库"
        + (f"为记录 #{business_id}" if business_id else "")
        + "，本次扫描未重复写入。\n"
        "如果你刚修改过文件名想纠正某个字段，请注意："
        "**改文件名不会改变已入库的记录**，请直接到对应的业务页面修改那条记录。"
    )

    try:
        # 幂等：已有同一来源的未归档通知就不再新增
        existing = db.execute(
            select(Notification).where(
                Notification.source_type == "image_record",
                Notification.source_id == record.id,
                Notification.title == title,
                Notification.status == notify.STATUS_IGNORED,
            )
        ).scalars().first()
        if existing is not None:
            return
        notify.create(
            db,
            category=category,
            severity="info",
            title=title,
            message=message,
            source_type="image_record",
            source_id=record.id,
            status=notify.STATUS_IGNORED,
        )
        db.commit()
    except Exception:  # noqa: BLE001 - 留痕失败不该影响主流程
        db.rollback()
        logger.debug("写「已入库跳过」通知失败（不影响处理）", exc_info=True)


def pending_issue(db: Session, image_id: int) -> Notification | None:
    """这张图是否还有「未处理的 OCR 异常」（有就说明在等人工，不要再自动跑）。"""
    from ..routers.ocr import OCR_ISSUE_CATEGORIES

    return db.execute(
        select(Notification).where(
            Notification.source_type == "image_record",
            Notification.source_id == image_id,
            Notification.category.in_(OCR_ISSUE_CATEGORIES),
            Notification.status == notify.STATUS_PENDING,
        ).order_by(Notification.id.desc())
    ).scalars().first()


def retry_file(db: Session, record: ImageRecord) -> dict:
    """忽略「等人工处理」的拦截，重新跑一张已登记的图片。

    典型场景：把 RapidOCR 换成 PaddleOCR 之后，存量「识别不全」的照片
    应该能自动入库了，不必先让用户把通知一条条处理掉。

    ⚠ 幂等照旧：已入库的图会被各业务的 `already_ingested` 挡住。
    """
    if already_ingested(db, watch_settings.KIND_BY_IMAGE_TYPE.get(record.image_type or "", ""), record.id):
        return {"status": "already_done", "message": "该图片已入库，未重复写入。"}

    outcome = image_pipeline.run_pipeline(db, record)
    ingest = outcome.get("ingest") or {}
    recognized = outcome.get("recognized") or {}
    return {
        "status": ingest.get("status") or recognized.get("status") or "unknown",
        "message": ingest.get("message") or recognized.get("message") or "",
    }


def retry_waiting(kind: str | None = None) -> dict:
    """重跑「等人工处理」的图片，**并扫描目录发现改名/新放进来的文件**。

    用户 2026-11-19 反馈：
        「我把加油机照片 缺拍摄时间的文件改了名字，点击重跑
          提示 没有等待人工处理的图片。OCR异常管理也没有任何通知。
          这对吗？我上一条都说了 要生成新通知。」

    ⚠ 原实现的缺陷：
        只查「有 pending 通知的图片」然后重跑它们。
        但用户的场景是：**把文件改名** —— 改名后：
          * 旧通知已被归档（不再是 pending）→ 查不到
          * 新文件名的新图还没被扫描登记 → 还没有记录
        于是它返回"没有等待人工处理的图片"，用户的改名操作**完全没有效果**。

        而改名恰恰是加油机照片修正时间的**唯一自动手段**
        （时间只能来自 EXIF 或 IMG_ 格式文件名），必须走一遍扫描。

    现在的行为（两段）：
        1. **先扫描目录**：发现新增/改名的文件并登记、识别
           （这一步会用上新实现的「改名 → 迁移记录 + 归档旧通知」逻辑）
        2. 再重跑仍然挂着 pending 通知的图片

    这样"改完名点重跑"要处理的那张图 —— 必定会被扫到。
    """
    from ..routers.ocr import OCR_ISSUE_CATEGORIES

    # ---------- 1. 先扫目录（发现改名/新增） ----------
    scan_summary: list[dict] = []
    kinds = (kind,) if kind else watch_settings.KINDS
    with database.session_scope() as session:
        for one in kinds:
            try:
                # `force=True`：用户主动点「重跑」说明文件已经就位，
                # 不该再等 20 秒静置窗口。
                #
                # 为什么必须跳过（`实测 2026-11-19`）：
                #   静置判断要求同一文件连续两轮被看到。一次「重跑」只扫一轮，
                #   改名后的文件永远停在第一轮 → 用户点了重跑却毫无反应。
                #   （2026-11-26 静置缓存已落库，跨进程可延续计时；
                #    但「重跑」= 立即处理，这个开关继续保留。）
                outcome = scan_directory(session, one, force=True)
                scan_summary.append(outcome.as_dict())
            except Exception as exc:  # noqa: BLE001 - 单个目录失败不中断
                session.rollback()
                logger.exception("重跑时扫描 %s 失败", one)
                scan_summary.append({
                    "kind": one,
                    "label": watch_settings.LABEL_BY_KIND.get(one, one),
                    "error": str(exc),
                })

    # ---------- 2. 再重跑仍挂着 pending 通知的图 ----------
    results: list[dict] = []
    with database.session_scope() as session:
        stmt = (
            select(ImageRecord)
            .join(
                Notification,
                (Notification.source_id == ImageRecord.id)
                & (Notification.source_type == "image_record"),
            )
            .where(
                Notification.category.in_(OCR_ISSUE_CATEGORIES),
                Notification.status == notify.STATUS_PENDING,
            )
            .distinct()
            .order_by(ImageRecord.id)
        )
        if kind:
            stmt = stmt.where(ImageRecord.image_type == watch_settings.IMAGE_TYPE_BY_KIND[kind])

        records = session.execute(stmt).scalars().all()
        for record in records:
            try:
                outcome = retry_file(session, record)
            except Exception as exc:  # noqa: BLE001 - 单张失败不中断批量
                session.rollback()
                outcome = {"status": "error", "message": str(exc)}
            results.append({
                "image_id": record.id,
                "file_name": record.file_name,
                "image_type": record.image_type,
                **outcome,
            })

    # 扫描里新处理的文件也算"这一轮的成果"
    scanned_items = [
        item
        for outcome in scan_summary
        for item in (outcome.get("items") or [])
    ]
    written_scan = sum(1 for item in scanned_items if item.get("written"))
    written_retry = sum(1 for r in results if r["status"] in ("written", "duplicate"))
    total_written = written_scan + written_retry

    processed = len(scanned_items) + len(results)
    if processed == 0:
        message = (
            "没有需要处理的图片：目录里没有新文件，也没有等待人工处理的记录。"
        )
    else:
        parts = []
        if scanned_items:
            parts.append(f"扫描目录处理 {len(scanned_items)} 张")
        if results:
            parts.append(f"重跑待处理 {len(results)} 张")
        message = (
            f"{'，'.join(parts)}；其中 {total_written} 张成功入库。"
        )

    return {
        "processed": processed,
        "written": total_written,
        "items": scanned_items + results,
        "scanned": scan_summary,
        "retried": results,
        "message": message,
    }


def already_ingested(db: Session, kind: str, image_id: int) -> int | None:
    """该图片是否已入库（返回业务记录 id）。按业务类型分派，不猜类型。"""
    from . import charging_ingest, fuel_ingest, monthly_ingest

    checkers = {
        "charge": charging_ingest.already_ingested,
        "monthly": monthly_ingest.already_ingested,
        "fuel": fuel_ingest.already_ingested,
    }
    fn = checkers.get(kind)
    return fn(db, image_id) if fn else None


# ---------------------------------------------------------------------------
# 目录扫描
# ---------------------------------------------------------------------------


def _iter_image_files(directory: Path) -> list[Path]:
    """列出目录里第一层的图片文件（不递归：Immich 的年份/月份子目录由用户自己配）。"""
    files: list[Path] = []
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                if Path(entry.name).suffix.lower() in IMAGE_SUFFIXES:
                    files.append(Path(entry.path))
    except (PermissionError, OSError):
        return []
    # 按修改时间升序：先处理的总是最早的照片
    try:
        files.sort(key=lambda p: p.stat().st_mtime)
    except OSError:
        files.sort(key=lambda p: p.name)
    return files


def _mtime_of(path: Path) -> float:
    """文件的修改时间（Unix 秒）；取不到返回 0。保留给旧逻辑/诊断用。"""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _stable_key(path: Path) -> str:
    """缓存键：用绝对路径（和 `_seen_unstable` 的键一致）。"""
    return str(path)


def _load_stable_seen(db: Session | None, path: Path) -> tuple[int, float] | None:
    """读「上次看到的 size + 时刻」。

    先查进程内缓存（快路径），查不到再读库（跨进程 / 重启后仍有效）。

    ⚠ 2026-11-26：这个函数就是修「每次新进程都判未稳定」的关键。
    见 `STABLE_CACHE_KEY_PREFIX` 处的说明。
    """
    key = _stable_key(path)

    cached = _seen_unstable.get(key)
    if cached is not None:
        return cached

    if db is None:
        return None

    from . import settings_store

    try:
        raw = settings_store.get(db, STABLE_CACHE_KEY_PREFIX + key)
    except Exception:  # noqa: BLE001 - 读缓存失败不该让扫描崩掉
        logger.debug("读静置缓存失败（%s）", key, exc_info=True)
        return None
    if not raw:
        return None
    try:
        size_s, moment_s = raw.split("|", 1)
        size, moment = int(size_s), float(moment_s)
    except (ValueError, TypeError):
        return None

    # 过期条目不用（隔太久再扫时，昨天的"还没写完"不代表今天的状态）
    if time.time() - moment > _STABLE_CACHE_TTL:
        _forget_stable(db, path)
        return None

    _seen_unstable[key] = (size, moment)
    return size, moment


def _save_stable_seen(db: Session | None, path: Path, size: int, moment: float) -> None:
    """写「这次看到的 size + 时刻」到进程内缓存，并尽量落库。"""
    key = _stable_key(path)
    _seen_unstable[key] = (size, moment)

    if db is None:
        return

    from . import settings_store

    try:
        settings_store.set(
            db, STABLE_CACHE_KEY_PREFIX + key, f"{size}|{moment:.3f}"
        )
        db.commit()
    except Exception:  # noqa: BLE001 - 落库失败不阻塞扫描
        db.rollback()
        logger.debug("写静置缓存失败（%s）", key, exc_info=True)


def _forget_stable(db: Session | None, path: Path) -> None:
    """忘掉某个文件的静置缓存（文件消失 / 大小变了 → 重新计时）。"""
    _seen_unstable.pop(_stable_key(path), None)
    if db is None:
        return
    from . import settings_store

    try:
        settings_store.delete(db, STABLE_CACHE_KEY_PREFIX + _stable_key(path))
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()


def _pending_review_filenames(db: Session, kind: str) -> set[str]:
    """状态为 `pending_review`（等人工确认）的**图片文件名**集合。

    ⚠ 2026-11-26 修 bug：这些文件此前会**反复占用每轮的处理配额**
    （`MAX_PER_ROUND`），导致真正的新图永远轮不到。

    为什么以前会这样：
        `process_file()` 对它们走到 `pending_issue()` 就返回 `waiting_review`
        （不做 OCR，很快），但 `scan_directory()` 照样把这一张算进
        `outcome.processed`。于是每轮「处理 8 张」，实际全是这 8 张老面孔，
        排在前面的永远占位，后面的新图一张都进不来。
        实测：15 张新图，两轮扫描后 processed 一直是 8、剩下的 7 张完全没动。

    修法：在扫描循环里**提前认出**这些文件并跳过，且**不计入 processed**。
    它们本来就该等人工，不动是对的；把它们放行去 OCR 反而会重复告警。
    """
    from ..models import ImageRecord as _ImageRecord

    rows = db.execute(
        select(_ImageRecord.file_name).where(
            _ImageRecord.status == "pending_review",
            _ImageRecord.image_type == kind,
            _ImageRecord.file_name.is_not(None),
        )
    ).scalars().all()
    return {name for name in rows if name}


def _is_stable(
    path: Path, *, now: float | None = None, db: Session | None = None
) -> bool:
    """文件是否已经写完（大小连续两轮不变，且静置超过 STABLE_SECONDS）。

    Args:
        db: 传入时静置缓存会落库，**跨进程**依然有效。
            2026-11-26 之前不传也行（纯内存判断），但那导致手动扫描
            每次都是"第一轮"，全部文件永远判未稳定 —— 见模块顶部注释。
    """
    moment = time.time() if now is None else now

    try:
        size = path.stat().st_size
    except OSError:
        _forget_stable(db, path)
        return False
    if size <= 0:
        return False

    previous = _load_stable_seen(db, path)
    if previous is None or previous[0] != size:
        # 第一次见，或大小变了（还在写）→ 重新计时
        _save_stable_seen(db, path, size, moment)
        return False

    # 大小与上次相同：够静置时长就算写完，顺手把缓存清掉
    if (moment - previous[1]) >= STABLE_SECONDS:
        _forget_stable(db, path)
        return True
    return False


def scan_directory(
    db: Session,
    kind: str,
    *,
    limit: int = MAX_PER_ROUND,
    force: bool = False,
) -> ScanOutcome:
    """扫描一个监控目录并处理新图片（同步执行，调用方负责线程）。

    Args:
        force: 跳过「静置窗口」检查。
            用户主动点「重跑待处理照片」时传 True —— 那个动作意味着
            "文件我已经放好了，现在就处理"，不该再等 20 秒。

            为什么必须有这个开关（`实测 2026-11-19`）：
                静置判断要求同一文件**连续两轮**被看到且大小不变。
                一次「重跑」只扫一轮，改名后的文件永远停在第一轮 →
                用户点了重跑毫无反应。

                ⚠ 2026-11-26：静置缓存已改为落库（见 `_is_stable`），
                跨进程也能延续计时，「重跑」的必要性降低了。
                但这个开关仍然保留：用户显式点「重跑」就是要**立即处理**，
                不该被 20 秒窗口挡住。语义没变，只是不再是唯一出路。
    """
    path_text = watch_settings.get_path(db, kind)
    outcome = ScanOutcome(kind=kind, path=path_text)

    # ⚠⚠ 2026-12-11（用户质疑，已修）：
    #
    #   用户原话：「未安装引擎进异常管理人工经过处理按钮入库。
    #     这里开关不可用的功能和这条说明不对。」
    #
    #   原来用 `is_effective`（= 开关 AND 引擎）做“要不要扫”的判据。
    #   但引擎没装时它恒为假 → 进入下面的分支 → 仍然**登记照片**。
    #   也就是说开关开着确实有用，但前端把它显示为「关、灰」，
    #   用户以为没效果、也点不了 —— 功能与说明矛盾。
    #
    #   现在拆成两个概念：
    #     · `should_scan`  = 用户开关。引擎没装也要扫 —— 扫到才能登记进异常管理。
    #     · `is_effective` = 开关 AND 引擎。只有它为真时才能**自动入库**。
    if not watch_settings.should_scan(db, kind):
        # ⚠ 2026-12-01（用户要求，改变了 11-27 的行为）：
        #
        #   原话：「加油直接停用 RapidOCR（效果太差），自动入库只能 Paddle，
        #          没装 Paddle，但是目录监控到新图片就进 OCR 异常管理通知，
        #          由 review-dialog 处理界面展示图片，人工填写信息，确认修正并入库。
        #          要不就手动添加记录。」
        #
        #   所以「引擎没装」不再等于「什么都不做」：
        #   加油目录仍要**扫到新图**，把它们送进 OCR 异常管理，
        #   让人工在 `review-dialog` 里看图填数、确认入库。
        #
        #   为什么这样更好：
        #     之前的做法（11-27）是「引擎没装就完全不扫」——
        #     照片堆在目录里，系统假装看不见，用户还得手动去相册翻。
        #     现在扫进来挂号，至少有一条待办提醒「这些照片还没录」。
        #
        #   ⚠ 但不能走完整 OCR 流程：RapidOCR 读七段数码管准确率太低
        #     （实测金额 2/7、油量 1/7），跑完只会产生错误字段，
        #     人工还得逐个改 —— 比不跑更麻烦。
        #     所以这里只做「登记 + 通知」，不解析。
        if kind in watch_settings.ENGINE_DEPENDENT_KINDS:
            _notify_engine_missing(db, kind)
        return outcome
    if not path_text.strip():
        return outcome

    target = Path(path_text)
    if not target.is_absolute() or not target.is_dir():
        # 目录配错：写一条后台通知（幂等，不会刷屏），本轮跳过
        _notify_dir_problem(db, kind, path_text)
        return outcome

    # 目录恢复正常：把之前那条「目录不可用」的告警自动归档
    _resolve_dir_problem(db, kind)
    # 引擎已就绪（能走到这里说明 is_effective 为真）→
    # 把之前那条「引擎未安装」的提醒自动归档（用户 2026-12-01）
    if kind in watch_settings.ENGINE_DEPENDENT_KINDS:
        _resolve_engine_missing(db, kind)

    # 「忽略已存在文件」：第一次扫到某个目录时，把当下已有的文件名**快照**下来。
    #
    # 为什么存文件名而不是时间戳（`实测 2026-11-17`）：
    #   最初用「基线时刻 + 比 mtime」，测试里 4 个用例随机失败 —— 文件刚写完时
    #   mtime 与基线几乎相等，毫秒级差异让判断随机成立。
    #   更严重的是 SMB / Immich 拷进来的文件**可能保留原始 mtime**（几年前的），
    #   按时间判断会把"新来但很旧"的文件误判成"已存在"而永远不处理。
    #   直接记名字是唯一确定的：见过就是见过，没见过就是新的。
    #
    # ⚠ 这份清单**只在首次接入时写一次，之后只读不写**（用户 2026-11-22）：
    #   原来每处理完一个文件就 `add_seen()` 追加进去，导致它退化成
    #   "处理过的文件名单"，和订单表的 image_name 完全重复。
    #   现在它只保留一个职责：记住「接入监控前目录里本来就有什么」，
    #   用来实现后台那个「忽略已存在文件」开关。
    files_now = [p.name for p in _iter_image_files(target)]
    seen = watch_settings.get_seen(db, kind)
    if seen is None and watch_settings.get_skip_existing(db):
        seen_at = time.time()
        watch_settings.set_seen(db, kind, files_now, seen_at)
        db.commit()
        seen = {"files": files_now, "created_at": seen_at}
        outcome.baseline_created = seen_at
        logger.info(
            "「%s」首次扫描：已记录 %s 个现有文件，只处理之后新增的",
            watch_settings.LABEL_BY_KIND.get(kind, kind),
            len(files_now),
        )

    ignored_names: set[str] = set(seen.get("files") or []) if seen else set()

    # 第 1 层判重改为「查**订单表里的文件名**」（用户 2026-11-22）。
    #
    # 用户原话：「把第 1 层：文件名清单改为查订单表里的文件名。这样可以少算一次哈希」
    #
    # 这么做省掉的是 process_file → register_file 里那次 SHA256 计算
    # （要读整份文件，NAS 上 IO 不便宜）。只对**已入库**的文件生效，
    # 命中的直接跳过，连文件都不读。
    #
    # 代价（已知且接受）：同名但内容不同的文件会被误跳过。
    #   手机截图文件名带时间戳，实际几乎不会撞名；
    #   真遇到时用「重跑」(force=True) 可以强制处理。
    ingested_names = _ingested_filenames(db, kind)

    # ⚠ 2026-11-26 修 bug：先认出「等人工确认」的图，直接跳过且**不占配额**。
    #   见 `_pending_review_filenames()` 的说明。
    pending_names = _pending_review_filenames(db, kind)
    waiting_review = 0

    for file_path in _iter_image_files(target):
        if outcome.processed >= limit:
            break
        outcome.discovered += 1

        # 在「首次快照」里 → 视为接入前就存在，直接跳过。
        #
        # ⚠ `force=True` 时**不看**这个清单（`实测 2026-11-19`）：
        #   用户改名后点「重跑」，新名字此前可能已经进过清单
        #   （比如他改过两次名，或之前那轮把它登记过），
        #   若仍按清单跳过，用户的动作就完全没有效果 ——
        #   而这正是他连续两次反馈的问题。
        #   「重跑」是显式的人工指令，优先级高于"忽略已存在"的自动策略。
        if not force and file_path.name in ignored_names:
            outcome.skipped += 1
            outcome.ignored_existing += 1
            continue

        # 第 1 层（用户 2026-11-22）：订单表里已有这个文件名 → 已入库，跳过。
        # 这一步**不读文件、不算哈希**，是整条链上最便宜的判断。
        if not force and file_path.name in ingested_names:
            outcome.skipped += 1
            outcome.ignored_existing += 1
            continue

        # ⚠ 2026-11-26 修 bug：`pending_review`（等人工确认）的图直接跳过，
        #   且**不计入 processed**。
        #
        #   原来它们会走到下面 process_file → waiting_review 再返回，
        #   但那时 outcome.processed 已经 +1 了。于是每轮「处理 8 张」
        #   全被这些老面孔占满，排在后面的新图永远轮不到 ——
        #   实测 15 张新图两轮后只动了 8 张。
        #
        #   `force=True`（人工点「重跑」）时不挡：那是显式指令，
        #   与「忽略已存在」的处理保持一致。
        if not force and file_path.name in pending_names:
            outcome.skipped += 1
            waiting_review += 1
            continue

        if not force and not _is_stable(file_path, db=db):
            outcome.skipped += 1
            continue

        try:
            item = process_file(db, kind, file_path)
        except Exception as exc:  # noqa: BLE001 - 单张失败不该中断整轮
            db.rollback()
            logger.exception("处理 %s 失败", file_path)
            item = {"file": file_path.name, "status": "error", "message": str(exc)}
            outcome.failed += 1
            _notify_file_failed(db, kind, file_path, str(exc))
        else:
            # ⚠ 这里原来会把处理过的文件名 `add_seen()` 追加进「已见清单」。
            #   用户 2026-11-22 决定去掉：清单只保留「首次接入快照」这一个职责，
            #   否则它会退化成"处理过的文件名单"，和订单表的 image_name 重复。
            #   「这个文件处理过没有」改由订单表 / 通知表的哈希与文件名判断。
            if item.get("written"):
                outcome.written += 1
            elif item.get("status") == "error":
                outcome.failed += 1
            else:
                outcome.skipped += 1

        outcome.processed += 1
        outcome.items.append(item)

    if waiting_review:
        logger.debug(
            "「%s」本轮跳过 %s 张「等人工确认」的图（不计入处理配额）",
            watch_settings.LABEL_BY_KIND.get(kind, kind), waiting_review,
        )

    return outcome


def scan_all(db: Session) -> list[ScanOutcome]:
    """扫描全部三个目录（按照片顺序：充电 → 月报 → 加油）。"""
    return [scan_directory(db, kind) for kind in watch_settings.KINDS]


# ---------------------------------------------------------------------------
# 目录级 / 文件级异常通知
# ---------------------------------------------------------------------------


def _dir_notice_title(kind: str) -> str:
    label = watch_settings.LABEL_BY_KIND.get(kind, kind)
    return f"监控目录不可用：{label}"


def _notify_dir_problem(db: Session, kind: str, path_text: str) -> None:
    check = watch_settings.check_dir(kind, path_text, count_images=False)
    label = watch_settings.LABEL_BY_KIND.get(kind, kind)
    message = (
        f"「{label}」的监控目录当前不可用：{path_text or '（空）'}。"
        f"原因：{check.error}。"
        f"目录恢复可读后，这条通知会自动归档；路径可在「系统设置 → 数据源目录监控」修改。"
    )
    try:
        notify.create(
            db,
            category=notify.CATEGORY_WATCH_DIR,
            severity="warning",
            title=_dir_notice_title(kind),
            message=message,
            source_type="watch_dir",
            source_id=None,
            dedupe_key=f"watch_dir:{kind}",
        )
        db.commit()
    except Exception:  # noqa: BLE001 - 通知失败不阻塞扫描
        db.rollback()
        logger.exception("写入目录异常通知失败（%s）", kind)


def _resolve_dir_problem(db: Session, kind: str) -> None:
    try:
        changed = notify.resolve_by_key(
            db,
            category=notify.CATEGORY_WATCH_DIR,
            title=_dir_notice_title(kind),
            note="监控目录已恢复正常，系统自动归档。",
        )
        if changed:
            db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()


def _engine_missing_notice_title(kind: str) -> str:
    label = watch_settings.LABEL_BY_KIND.get(kind, kind)
    return f"「{label}」未安装识别引擎，新照片需要人工处理"


def _engine_missing_file_title(kind: str, name: str) -> str:
    label = watch_settings.LABEL_BY_KIND.get(kind, kind)
    return f"「{label}」{name} 需人工填写后入库"


def _notify_engine_missing(db: Session, kind: str) -> None:
    """目录依赖的 OCR 引擎没装 → **逐张登记进「OCR 异常管理」**（用户 2026-12-02）。

    用户原话：
        「这条在 通知与异常，改为在 OCR 异常管理 提醒，
          然后通过处理界面 el-dialog is-align-center review-dialog
          人工填写然后入库」

    所以行为从「发一条笼统提醒」改成「每张照片一条待办」：

      ① 扫到目录里的图 → `register_file()` 建 `image_records`
         （status 置 `pending_review`，表示等待人工核对）
      ② 每张图发一条 `fuel_ingest_failed` 通知，
         `source_type="image_record"` + `source_id=图片id`
      ③ 「OCR 异常管理」列表就能看到它们，
         点开是 `review-dialog`：显示原图 + 字段表单 → 人工填写 → 确认入库

    为什么不再用之前那种「一条笼统通知」：
      那种只在「通知与异常」里发一句话，**照片本身没有登记**，
      「OCR 异常管理」里根本看不到图，自然也没法走 review 流程。
      用户要的是「能在处理界面看图填数入库」。

    ⚠ 幂等：靠 `image_records` 判重（同 hash 不重复登记）+
      通知按 `image_record:<id>` 去重 —— 同一张图不会产生第二条待办。

    ⚠ 为什么 category 用 `fuel_ingest_failed` 而不是新类别：
      它本来就在 `OCR_ISSUE_CATEGORIES` 里，review 接口对它有完整支持
      （能写 fuel_orders）。新类别得再去改 review 的字段映射，没必要。
    """
    label = watch_settings.LABEL_BY_KIND.get(kind, kind)
    dep = watch_settings.ENGINE_DEPENDENT_KINDS.get(kind) or "专用引擎"
    engine_name = "PaddleOCR" if dep == "paddle" else dep

    path_text = watch_settings.get_path(db, kind)
    if not path_text.strip():
        return
    target = Path(path_text)
    if not target.is_absolute() or not target.is_dir():
        return

    # 已经入库过的文件名（业务表里有 image_name）—— 这些不用再登记
    done_names = _ingested_filenames(db, kind)
    # 已经有待办的文件名 —— 避免重复登记
    pending_names = _pending_review_filenames(db, kind)

    # ⚠⚠ 2026-12-02（用户报：「改名后 OCR 异常管理新出了一个通知」）：
    #
    #   原来只按**文件名**判断「是否已入库」：
    #
    #       done_names = _ingested_filenames(db, kind)      # 文件名集合
    #       if path_obj.name in done_names: continue
    #
    #   于是改名后必然误判：
    #       旧名 mmexport...jpg   → 在 done_names 里   → 跳过 ✅
    #       新名 20260501mmexport...jpg → 不在里面      → 当成新图 → 登记 + 发通知 ❌
    #
    #   但这两个名字指向**同一张图**（同 sha256）。用户只是改了名，
    #   `_migrate_renamed_record()` 已经把业务表的 image_name 同步成新名了，
    #   这时再发一条「需人工填写后入库」的通知，是**重复待办**：
    #   那条记录早就入库了，`review` 弹窗点进去只会让人困惑。
    #
    #   修法：同时按 **image_hash** 判断。内容相同就是同一张图，
    #   不管它现在叫什么名字。
    done_hashes = _ingested_hashes(db, kind)

    registered = 0
    for path_obj in _iter_image_files(target):
        if path_obj.name in done_names or path_obj.name in pending_names:
            continue

        # 内容级判重：这张图（同 hash）已经入过库 → **不登记、不发通知**。
        #
        # ⚠ 但仍要让 `register_file()` 跑一遍：
        #   改名同步（`_migrate_renamed_record`）就在它内部 ——
        #   如果这里直接 `continue`，业务表的 image_name 就永远停在旧名，
        #   图片会打不开（2026-12-02 踩过：修了误发通知，反而把改名同步弄坏了）。
        #
        #   所以：**照常调 register_file，只是识别出「这是改名」时不发通知。**
        digest = file_hash_of(path_obj)
        is_rename = bool(digest and digest in done_hashes)

        record, _is_new = register_file(db, kind, path_obj)
        if record is None:
            continue

        if is_rename:
            # register_file 已经把记录和业务表都改成新名了。
            # 这里只把它恢复成「已入库」状态，不产生待办 ——
            # 用户的意图是改名，不是重新录一遍。
            logger.info(
                "「%s」%s 与已入库的图内容相同（hash 命中）→ 视为改名，"
                "已同步订单关联，不产生待办",
                watch_settings.LABEL_BY_KIND.get(kind, kind), path_obj.name,
            )
            continue

        # 状态改成「待人工核对」：它不是 OCR 失败，是「没跑 OCR」。
        # 用 pending_review 才能出现在 OCR 异常管理的待处理列表里。
        record.status = "pending_review"
        db.flush()

        try:
            notify.create(
                db,
                category=notify.CATEGORY_FUEL_INGEST_FAILED,
                severity="warning",
                title=_engine_missing_file_title(kind, path_obj.name),
                message=(
                    f"这张{label}没有自动识别：{engine_name} 未安装，"
                    f"RapidOCR 读七段数码管准确率太低（实测金额 2/7、油量 1/7），"
                    f"所以不跑自动识别，改由人工录入。\n\n"
                    f"处理方式：在下面的表单里照原图填写「金额 / 油量 / 日期」，"
                    f"确认后点「确认修正并入库」。\n\n"
                    f"想恢复自动识别：到「系统设置」安装 {engine_name}。"
                ),
                source_type="image_record",
                source_id=record.id,
                image_name=record.file_name,
                image_hash=record.file_hash,
                file_path=record.file_path,
                dedupe_key=f"image_record:{record.id}",
            )
            registered += 1
        except Exception:  # noqa: BLE001 - 单张失败不阻塞其它照片
            logger.exception("登记「%s」失败（%s）", path_obj.name, kind)

    if registered:
        try:
            db.commit()
            logger.info(
                "「%s」引擎未装：已登记 %s 张照片进 OCR 异常管理", label, registered
            )
        except Exception:  # noqa: BLE001
            db.rollback()
            logger.exception("提交「引擎未装」登记失败（%s）", kind)


def _resolve_engine_missing(db: Session, kind: str) -> None:
    """引擎装好了 → 把「未安装」的提醒自动归档。"""
    try:
        changed = notify.resolve_by_key(
            db,
            category=notify.CATEGORY_WATCH_ENGINE_MISSING,
            title=_engine_missing_notice_title(kind),
            note="识别引擎已就绪，自动归档。",
        )
        if changed:
            db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()


def _notify_file_failed(db: Session, kind: str, path: Path, reason: str) -> None:
    label = watch_settings.LABEL_BY_KIND.get(kind, kind)
    try:
        notify.create(
            db,
            category=notify.CATEGORY_OCR_PARSE_FAILED,
            severity="error",
            title=f"{label}处理失败：{path.name}",
            message=f"文件 {path} 在处理过程中出错：{reason}",
            source_type="watch_dir",
            source_id=None,
            dedupe_key=f"watch_file:{path}",
        )
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()


# ---------------------------------------------------------------------------
# 后台线程
# ---------------------------------------------------------------------------


class WatchService:
    """一个可停止的后台轮询线程。进程内只应存在一个实例。"""

    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        #: 扫描互斥：后台线程与「立即扫描」不能同时跑（见 run_once 的说明）
        self._run_lock = threading.Lock()
        self.last_run_at: datetime | None = None
        self.last_outcomes: list[dict] = []
        self.last_error: str | None = None
        self.rounds = 0
        #: 单张图 OCR 是 CPU 密集的，同一时刻只处理一个目录
        #: （SQLite 也不适合多线程同时写），所以线程数固定为 1。
        self._interval_override: int | None = None

    # -- 生命周期 ---------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        """启动轮询线程（已在跑就返回 False，不重复启动）。"""
        with self._lock:
            if self.running:
                return False
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop, name="byd-watch", daemon=True
            )
            self._thread.start()
            return True

    def stop(self, timeout: float = 5.0) -> bool:
        """请求停止并等待线程退出。"""
        with self._lock:
            thread = self._thread
            if thread is None:
                return False
            self._stop.set()
        thread.join(timeout=timeout)
        with self._lock:
            if self._thread is thread and not thread.is_alive():
                self._thread = None
        return True

    def restart(self, session: Session | None = None) -> dict:
        """配置变化后按新配置重启（改路径/开关后要立即生效）。"""
        self.stop()
        enabled = True
        if session is not None:
            enabled = watch_settings.get_global_enabled(session)
        started = False
        if enabled:
            started = self.start()
        return {"running": self.running, "started": started, "enabled": enabled}

    # -- 执行 -------------------------------------------------------------

    def run_once(self) -> list[dict]:
        """同步跑一轮（接口里「立即扫描一次」和线程都用它）。"""
        # 同一时刻只允许一轮扫描。
        #
        # 为什么必须加锁：后台线程每 30 秒跑一轮，用户在后台又可能点
        # 「立即扫描一次」，两条路径会同时处理同一张图 ——
        # 后果是同一张图生成两条「入库失败」通知，甚至并发写库。
        # 抢不到锁就直接返回空结果（调用方会告诉用户「正在扫描中」）。
        if not self._run_lock.acquire(blocking=False):
            self.last_error = "上一轮扫描还没结束（正在处理图片），本次跳过"
            return []

        started = time.time()
        try:
            with database.session_scope() as session:
                if not watch_settings.get_global_enabled(session):
                    self.last_outcomes = []
                    return []
                outcomes = scan_all(session)
                self.last_outcomes = [o.as_dict() for o in outcomes]
                self.last_error = None
        except Exception as exc:  # noqa: BLE001 - 后台线程绝不能因为异常退出
            self.last_error = f"{type(exc).__name__}: {exc}"
            logger.exception("目录扫描异常")
            return []
        finally:
            self._run_lock.release()
            self.last_run_at = now_local()
            self.rounds += 1
            logger.debug("目录扫描一轮耗时 %.2fs", time.time() - started)
        return self.last_outcomes

    def _sleep_interval(self) -> int:
        if self._interval_override:
            return self._interval_override
        try:
            with database.session_scope() as session:
                return get_interval(session)
        except Exception:  # noqa: BLE001
            return DEFAULT_INTERVAL

    def _loop(self) -> None:
        logger.info("数据源目录监控已启动")
        # 首轮立即跑一次，不等一个间隔
        while not self._stop.is_set():
            try:
                with database.session_scope() as session:
                    global_enabled = watch_settings.get_global_enabled(session)
                if global_enabled:
                    self.run_once()
            except Exception:  # noqa: BLE001
                logger.exception("目录监控循环异常")
            interval = self._sleep_interval()
            if self._stop.wait(interval):
                break
        logger.info("数据源目录监控已停止")


#: 进程内单例
_service = WatchService()


def get_service() -> WatchService:
    return _service


def status(session: Session) -> dict:
    """给后台接口用的运行状态。"""
    service = get_service()
    return {
        "enabled": watch_settings.get_global_enabled(session),
        "running": service.running,
        "interval_minutes": get_interval_minutes(session),
        "interval_seconds": get_interval(session),
        "interval_range": {
            "min": MIN_INTERVAL_MIN,
            "max": MAX_INTERVAL_MIN,
            "unit": "minute",
        },
        "last_run_at": service.last_run_at.isoformat() if service.last_run_at else None,
        "rounds": service.rounds,
        "last_error": service.last_error,
        "last_outcomes": service.last_outcomes,
        "items": [
            {
                **watch_settings.check_dir(kind, watch_settings.get_path(session, kind)).as_dict(),
                "enabled": watch_settings.get_enabled(session, kind),
            }
            for kind in watch_settings.KINDS
        ],
        "duplicate_paths": watch_settings.duplicate_paths(session),
    }


def unread_notice_count(session: Session) -> int:
    from sqlalchemy import func

    return session.execute(
        select(func.count(Notification.id)).where(
            Notification.category == notify.CATEGORY_WATCH_DIR,
            Notification.status == notify.STATUS_PENDING,
        )
    ).scalar_one()


__all__ = [
    "DEFAULT_INTERVAL",
    "DEFAULT_INTERVAL_MIN",
    "MAX_INTERVAL",
    "MAX_INTERVAL_MIN",
    "MAX_PER_ROUND",
    "MIN_INTERVAL",
    "MIN_INTERVAL_MIN",
    "SECONDS_PER_MINUTE",
    "STABLE_SECONDS",
    "ScanOutcome",
    "WatchService",
    "already_ingested",
    "file_hash_of",
    "get_interval",
    "get_interval_minutes",
    "get_service",
    "pending_issue",
    "process_file",
    "register_file",
    "retry_file",
    "retry_waiting",
    "scan_all",
    "scan_directory",
    "set_interval",
    "set_interval_minutes",
    "status",
    "unread_notice_count",
]
