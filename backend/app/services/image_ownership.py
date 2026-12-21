"""「这张图片是否已经归属于某条业务记录」的**唯一判据**（2026-12-14）。

为什么要有这个模块
==================
项目里有**两处**需要回答「这张图还有人用吗」，原来各写了一份，
判据不一致，产生了真实的危险：

    目录监控判重（watch_service）用 **3 层**：
        ① 业务表 image_name（文件名）→ 已入库，跳过
        ② 业务表 image_hash（内容）  → 已入库（改名后的图），跳过
        ③ 通知表 image_hash          → 处理过（失败/忽略/删除），跳过

    孤立图片检测（backup_service）只有 **1 层**：
        只查业务表 image_hash

2026-12-14 的实测事故：
    修图片 EXIF 时间后，文件字节变了 → SHA256 全变（266/274 张）。
    孤立检测按「新 hash 不在业务表旧 hash 集合里」判断 → **266 张有效图
    全部被标成孤儿**。如果用户当时点了「清理孤立图片」，会整批误删凭证。

根因不是哈希变了，而是**两处判据不同步**：
    · 判重认「文件名」也算已归属 → 不会重跑
    · 孤立检测只认「哈希」        → 全算孤儿
    同一张图，一处说"有人用"，另一处说"没人用"。

现在的做法
==========
把判据集中到本模块，两处都调它：

    compute_owned(db, kind=None)
        → OwnedSet(names=..., hashes=...)

    OwnedSet.owns(filename=..., file_hash=...)
        → 名字命中 **或** 哈希命中 即算「已归属」
        → 两处对同一张图给出**同一个答案**

⚠ 「或」而不是「且」：
    · 只有哈希没有名字（改名后的图、老数据无 image_name）→ 靠哈希认出来
    · 只有名字没有哈希（早期数据 image_hash 为空）→ 靠名字认出来
    任一命中就是已归属，宁可少删不可错删（删除是不可恢复的）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ChargingOrder, FuelOrder, MonthlyReport
from . import watch_settings

#: 业务类型（kind）→ ORM 模型。集中一处，避免各模块各写一份映射。
MODEL_BY_KIND: dict[str, type] = {
    "charge": ChargingOrder,
    "fuel": FuelOrder,
    "monthly": MonthlyReport,
}

#: 业务类型 → 中文标签（报错/日志用）
LABEL_BY_KIND: dict[str, str] = {
    "charge": "充电订单",
    "fuel": "加油订单",
    "monthly": "月报",
}


@dataclass
class OwnedSet:
    """已归属图片的集合（文件名 + 内容哈希）。

    两个集合任一命中即视为「已归属」。空字符串 / None 不入集合 ——
    那是没记哈希或没记名字的旧数据，不能拿来误判。
    """

    names: set[str] = field(default_factory=set)
    hashes: set[str] = field(default_factory=set)
    #: 名字 → 引用它的业务记录 (标签, id)，用于给用户解释"被谁用了"
    name_owner: dict[str, tuple[str, int]] = field(default_factory=dict)
    hash_owner: dict[str, tuple[str, int]] = field(default_factory=dict)

    def owns_name(self, filename: str | None) -> bool:
        return bool(filename) and filename in self.names

    def owns_hash(self, file_hash: str | None) -> bool:
        return bool(file_hash) and file_hash in self.hashes

    def owns(self, filename: str | None, file_hash: str | None) -> bool:
        """名字或哈希任一命中 → 已归属。"""
        return self.owns_name(filename) or self.owns_hash(file_hash)

    def owner_of(
        self, filename: str | None, file_hash: str | None
    ) -> tuple[str, int] | None:
        """返回引用这张图的业务记录 (标签, id)；名字优先（更可读）。"""
        if filename and filename in self.name_owner:
            return self.name_owner[filename]
        if file_hash and file_hash in self.hash_owner:
            return self.hash_owner[file_hash]
        return None

    @property
    def empty(self) -> bool:
        return not self.names and not self.hashes


def compute_owned(db: Session, kind: str | None = None) -> OwnedSet:
    """统计「已被业务记录引用」的图片（文件名 + 哈希两套索引）。

    Args:
        db: 数据库会话。
        kind: 只统计某一类（charge / fuel / monthly）；
              None 表示三类全查（孤立检测用这个，因为 image_records
              不区分"这条记录本来属于哪类业务"，任何一类引用都算有人用）。

    Returns:
        OwnedSet：名字集合 + 哈希集合 + 各自的所有者。
    """
    if kind is None:
        models = list(MODEL_BY_KIND.items())
    else:
        model = MODEL_BY_KIND.get(kind)
        models = [(kind, model)] if model is not None else []

    owned = OwnedSet()
    for key, model in models:
        label = LABEL_BY_KIND.get(key, key)
        rows = db.execute(
            select(model.id, model.image_name, model.image_hash)
        ).all()
        for rid, name, digest in rows:
            if name:
                owned.names.add(name)
                # 同一张图被多条记录引用时，记第一条即可
                owned.name_owner.setdefault(name, (label, rid))
            if digest:
                owned.hashes.add(digest)
                owned.hash_owner.setdefault(digest, (label, rid))
    return owned


def image_type_by_kind(kind: str) -> str:
    """kind → image_records.image_type（两者目前同名，集中一处便于将来分化）。"""
    return watch_settings.IMAGE_TYPE_BY_KIND.get(kind, kind)


__all__ = [
    "LABEL_BY_KIND",
    "MODEL_BY_KIND",
    "OwnedSet",
    "compute_owned",
    "image_type_by_kind",
]
