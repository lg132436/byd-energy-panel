"""业务记录 ↔ 图片 的关联（用户 2026-11-22）。

用户需求：
    「给 充电数据管理 加油数据管理 月综合统计 每条记录增加图片关联功能，
      就放在编辑页面 el-dialog is-align-center edit-record-dialog，
      打开编辑页面的时候自动显示图片，需要有更换图片功能。」

图片信息**全部存在业务表自己的两列上**：
    image_name  —— 文件名（含扩展名）
    image_hash  —— SHA256（判重、改名校验）

文件路径**不存数据库**，而是「监控目录 + 文件名」现场拼出来
（用户 2026-11-22：「定订单表有image_name了 不需要image_path啊」）。
实测现有 11 条记录的拼路径全部命中，和当初 image_records 存的绝对路径一模一样。

为什么这样更好：
  · 查一条订单就知道配了哪张图，不用 JOIN 任何图片表；
  · 删掉异常管理的坏图不会让订单的图片框变空白（订单自带文件名）；
  · 少一张表和一次 JOIN，也不会出现"图片表有记录、文件却不在"的脏状态。

历史说明：
  2026-11-22 之前，关联关系存在 `processing_tasks`（image_id + business_*），
  路径存在 `image_records.file_path`。这两张表都已移除。

⚠ 不删除图片本身：解绑只把两列置空，原图仍留在 NAS 上。
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..models import ChargingOrder, FuelOrder, ImageRecord, MonthlyReport
from . import watch_settings
from .image_store import originals_dir, safe_subpath_under
from .timeutil import now_local

#: 业务类型 → 中文名（错误提示用）
BIZ_LABELS: dict[str, str] = {
    "charge_order": "充电记录",
    "fuel_order": "加油记录",
    "monthly_report": "月度记录",
}

#: 允许关联的业务类型（白名单，防止乱传）
ALLOWED_BIZ = frozenset(BIZ_LABELS)

#: 业务类型 → 模型类
MODEL_BY_BIZ: dict[str, type] = {
    "charge_order": ChargingOrder,
    "fuel_order": FuelOrder,
    "monthly_report": MonthlyReport,
}

#: 业务类型 → 目录监控里的 kind（用来查监控目录）
KIND_BY_BIZ: dict[str, str] = {
    "charge_order": "charge",
    "fuel_order": "fuel",
    "monthly_report": "monthly",
}


def _biz_row(session: Session, biz: str, biz_id: int):
    """取业务记录本身（图片信息就存在它身上）。"""
    model = MODEL_BY_BIZ.get(biz)
    if model is None:
        raise ValueError(f"未知业务类型：{biz}")
    return session.get(model, biz_id)


def resolve_path(session: Session, biz: str, image_name: str | None) -> Path | None:
    """由「监控目录 + 文件名」拼出图片的绝对路径（用户 2026-11-22）。

    用户原话：「定订单表有image_name了 不需要image_path啊」

    这也是为什么不存 file_path：文件就在监控目录里，
    只要目录配置不变、文件名不变，路径永远能算出来 —— 没必要存一份副本。

    Args:
        session: 用来读监控目录配置（目录存在 `app_settings` 里）。
        biz: charge_order / fuel_order / monthly_report
        image_name: 业务表里的 image_name

    Returns:
        拼出来的路径（即使文件不存在也返回），无法拼接时返回 None。
    """
    if not image_name:
        return None
    kind = KIND_BY_BIZ.get(biz)
    if kind is None:
        return None
    try:
        base = watch_settings.get_path(session, kind)
    except Exception:  # noqa: BLE001 - 配置读不到就不给路径
        return None
    bases: list[Path] = []
    if base:
        bases.append(Path(base))
    bases.append(originals_dir())
    first: Path | None = None
    for root in bases:
        candidate = safe_subpath_under(root, image_name)
        if candidate is None:
            continue
        if first is None:
            first = candidate
        if candidate.is_file():
            return candidate
    return first


def image_exists(session: Session, biz: str, image_name: str | None) -> bool:
    """业务表里的 image_name 对应的源文件现在是否真的存在。

    仅用于让列表/按钮如实显示「原图缺失」：不能只看 image_name 非空就当作可打开。
    源文件被外部删除/移走时返回 False；可让用户在编辑弹窗中更换图片重新上传。
    """
    path = resolve_path(session, biz, image_name)
    try:
        return bool(path and path.is_file())
    except OSError:
        return False


def linked_image(session: Session, biz: str, biz_id: int) -> ImageRecord | None:
    """取某条业务记录当前关联的图片（没有返回 None）。

    **2026-11-22 改造**：图片信息只存在业务表上，这里**不再查 image_records**。

    Returns:
        一个"临时" ImageRecord —— 只用它的 file_name / file_hash / file_path
        字段给前端用，**不是数据库里的行**，不能拿它的 id 去做别的事。

    Note:
        返回假对象而不是直接返回 dict，是为了让调用方（routers/image_routes）
        不用改类型签名。所有下游都只读 `.file_name` / `.file_hash` 等属性。
    """
    row = _biz_row(session, biz, biz_id)
    if row is None or not row.image_name:
        return None

    path = resolve_path(session, biz, row.image_name)
    if path is None:
        return None

    stub = ImageRecord()
    stub.file_name = row.image_name
    stub.file_hash = row.image_hash
    stub.file_path = str(path)
    stub.image_type = {
        "charge_order": "charge",
        "fuel_order": "fuel",
        "monthly_report": "monthly",
    }.get(biz)
    stub.status = "ingested"
    stub.file_size = None
    stub.created_at = getattr(row, "updated_at", None)
    return stub


def image_payload(image: ImageRecord | None) -> dict | None:
    """给前端的图片信息（不含文件路径，避免泄露 NAS 结构）。"""
    if image is None:
        return None
    return {
        # 2026-11-22：不再有 image_records.id，前端只用文件名 + 哈希取图
        "image_id": None,
        "file_name": image.file_name,
        "file_hash": image.file_hash,
        "file_size": image.file_size,
        "image_type": image.image_type,
        "status": image.status,
        "created_at": image.created_at.isoformat() if image.created_at else None,
    }


def bind_image(
    session: Session, biz: str, biz_id: int, image_id: int
) -> ImageRecord:
    """把图片挂到业务记录上（用户 2026-11-22「更换图片」）。

    行为：把业务表的 image_name / image_hash 覆盖成新图的值
    （业务表只有一组图片列，结构上天然满足「最多一张」）。

    Args:
        biz: charge_order / fuel_order / monthly_report
        biz_id: 业务记录 id
        image_id: 仍接受 image_records.id（前端上传/选择流程还在用），
            但只取它的 file_name / file_hash 写进业务表。

    Raises:
        ValueError: 业务类型不合法 / 图片不存在 / 业务记录不存在

    ⚠⚠ 2026-12-10（用户报「编辑充电记录 添加图片后不会自动记录 OCR 原文」）：

        原文：
            「我添加了图片 保存 后再次点开订单详情或者编辑，显示没有 OCR 原文」

        实测订单 #259（18:53 新建）：
            ocr_data = 0 字          ← 订单表里没有原文
            ocr_text_cache = 922 字  ← 原文其实在缓存里！

        根因：这个函数只写 `image_name` / `image_hash` 两列，**完全不碰 `ocr_data`**。
        而「编辑页拖入图片 → 保存」走的就是这条绑定路径 ——
        它不像「自动入库」那样经过 `charging_ingest._build_order()`，
        所以 `ocr_data` 一直是 NULL。

        后果：详情弹窗 / 编辑页的「OCR 原文」区块永久空白
        （`ocr_text.py` 只读业务表的 `ocr_data`，不回退读缓存 —— 这是 2026-11-27
          定下的口径，目的是让原文成为记录的一部分、不被缓存清理影响）。

        ✅ 修法：绑定时把该图在 `ocr_text_cache` 里的原文**快照**进 `ocr_data`。
          和自动入库写的是同一个来源（缓存里的原始 OCR 文本），口径一致。

        ⚠ 只在「业务表当前没有原文」时写入：
          用户可能已经手工编辑过这条记录，`ocr_data` 是他核对过的快照；
          换一张图片不应该把旧记录的原文冲掉（虽然是不同图片，
          但覆盖会让人误以为新图识别出了旧内容）。
          —— 严格说「换图后原文该跟着换」，但那属于数据归属问题，
             当前实现保守处理：**只补空，不覆盖**。

        ⚠ 字段名是 `ocr_data`（2026-12-10 由 `raw_data` 改名，见
          `database.py::RENAME_COLUMNS`）。老库里两列并存，程序只读写新列。
    """
    if biz not in ALLOWED_BIZ:
        raise ValueError(f"未知业务类型：{biz}")

    image = session.get(ImageRecord, image_id)
    if image is None:
        raise ValueError(f"图片 #{image_id} 不存在")

    row = _biz_row(session, biz, biz_id)
    if row is None:
        raise ValueError(f"{BIZ_LABELS.get(biz, biz)} #{biz_id} 不存在")

    row.image_name = image.file_name
    row.image_hash = image.file_hash

    # 同步 OCR 原文快照（用户 2026-12-10，见 docstring）
    #
    # ⚠ 列名用 `ocr_data`（改名后的正式名称）。
    #   取不到缓存就跳过 —— 不猜测、不编造原文。
    if not (getattr(row, "ocr_data", None) or "").strip():
        try:
            from . import ocr_cache

            text = ocr_cache.get_text(session, image.file_name)
            if text and text.strip():
                # 与自动入库一致：截断到 4000 字（该列的长度约定）
                row.ocr_data = text[:4000]
        except Exception:  # noqa: BLE001 - 取不到原文不该让绑定失败
            pass

    try:
        row.updated_at = now_local()
    except (AttributeError, TypeError):
        pass
    session.flush()
    return image


def unbind_image(session: Session, biz: str, biz_id: int) -> int:
    """解除关联（不删图片）。返回被解除的条数（0 或 1）。"""
    if biz not in ALLOWED_BIZ:
        raise ValueError(f"未知业务类型：{biz}")
    row = _biz_row(session, biz, biz_id)
    if row is None or not row.image_name:
        return 0
    row.image_name = None
    row.image_hash = None
    try:
        row.updated_at = now_local()
    except (AttributeError, TypeError):
        pass
    session.flush()
    return 1


def hash_used_by(session: Session, image_hash: str | None) -> list[tuple[str, int]]:
    """这个哈希还被哪些业务记录引用？返回 [(中文名, 记录id), ...]。

    用户 2026-11-26：编辑页的「删除图片」要**解绑 + 删 NAS 文件**。
    删文件前必须先查这个 —— 万一同一张图挂到了多条记录上
    （手工挂图、或历史遗留），删掉文件会让其它记录的图片一起打不开。

    没有任何引用时返回空列表，调用方可以安全删除文件。
    """
    if not image_hash:
        return []
    from ..models import ChargingOrder, FuelOrder, MonthlyReport

    labels = {
        ChargingOrder: "充电记录",
        FuelOrder: "加油记录",
        MonthlyReport: "月报",
    }
    out: list[tuple[str, int]] = []
    for model, label in labels.items():
        rows = session.execute(
            select(model.id).where(model.image_hash == image_hash)
        ).scalars().all()
        for rid in rows:
            out.append((label, rid))
    return out


def records_referencing(
    session: Session, image_name: str | None, image_hash: str | None
) -> list[tuple[str, int]]:
    """返回仍引用该图片的记录；文件名或内容哈希任一命中都算引用。"""
    from ..models import ChargingOrder, FuelOrder, MonthlyReport

    labels = {
        ChargingOrder: "充电记录",
        FuelOrder: "加油记录",
        MonthlyReport: "月报",
    }
    out: list[tuple[str, int]] = []
    for model, label in labels.items():
        cond = []
        if image_name:
            cond.append(model.image_name == image_name)
        if image_hash:
            cond.append(model.image_hash == image_hash)
        if not cond:
            continue
        for rid in session.execute(select(model.id).where(or_(*cond))).scalars().all():
            out.append((label, rid))
    return out


__all__ = [
    "BIZ_LABELS",
    "ALLOWED_BIZ",
    "KIND_BY_BIZ",
    "MODEL_BY_BIZ",
    "bind_image",
    "image_payload",
    "linked_image",
    "resolve_path",
    "image_exists",
    "unbind_image",
]
