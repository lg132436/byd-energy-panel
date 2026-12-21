"""孤立图片检测 / 判重：两处必须用**同一套判据**（2026-12-14 用户要求）。

用户原话：
    「把孤立图片检测逻辑同步为 判重逻辑一样」

背景事故
========
2026-12-14 修图片 EXIF 时间（像素零改动，但文件字节变了）
→ 266/274 张的 SHA256 变化。

当时两处的判据不一致：

    目录监控判重（3 层）        孤立图片检测（1 层）
    ─────────────────────      ─────────────────────
    ① 业务表 image_name         只查业务表 image_hash
    ② 业务表 image_hash
    ③ 通知表 image_hash

结果：同一张图，监控说「已入库，跳过」，孤立检测说「没人用，是孤儿」。
实测孤立检测报出 **266 张假孤儿** —— 用户若点「清理孤立图片」，
会整批误删有效凭证图（文件被删，不可恢复）。

修复后
======
判据集中到 `services/image_ownership.py`：

    OwnedSet.owns(name, hash) → 名字命中 **或** 哈希命中 → 已归属

`watch_service` 与 `backup_service` 都调它，两处答案必然一致。

本文件守住的边界：
  1. 名字命中即算被引用（哪怕 hash 变了）
  2. 哈希命中即算被引用（哪怕改名了）
  3. 两者都不命中、且文件不存在 → 才算可清理的孤儿
  4. 任何"被引用"的情况都**绝不删除记录**
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from pathlib import Path

import pytest

from app.models import ChargingOrder, FuelOrder, ImageRecord, MonthlyReport
from app.services import backup_service, image_ownership, watch_service


def _hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _mk_image(
    session,
    tmp_path,
    *,
    name: str,
    content: bytes = b"JPEGDATA",
    create_file: bool = True,
    file_hash: str | None = None,
) -> ImageRecord:
    p = tmp_path / name
    if create_file:
        p.write_bytes(content)
    rec = ImageRecord(
        file_path=str(p),
        file_name=name,
        file_hash=file_hash if file_hash is not None else _hash(content),
        file_size=len(content),
        image_type="charge",
        status="failed",
        created_at=datetime(2026, 12, 1, 10, 0),
    )
    session.add(rec)
    session.flush()
    return rec


# ===========================================================================
# 1. OwnedSet 基本语义
# ===========================================================================


def test_owned_set_name_or_hash():
    """名字 **或** 哈希任一命中 → 已归属。"""
    owned = image_ownership.OwnedSet(
        names={"a.jpg"}, hashes={"deadbeef"}
    )
    # 名字命中
    assert owned.owns("a.jpg", None) is True
    assert owned.owns("a.jpg", "other") is True
    # 哈希命中（改名场景：名字对不上，但内容相同）
    assert owned.owns("renamed.jpg", "deadbeef") is True
    # 都不命中
    assert owned.owns("b.jpg", "cafe") is False
    # 空值不误判
    assert owned.owns(None, None) is False
    assert owned.owns("", "") is False


def test_owned_set_reports_which_rule_matched():
    """要能说清「靠名字还是靠哈希」认定被引用 —— 便于排查。"""
    owned = image_ownership.OwnedSet(names={"x.jpg"}, hashes=set())
    assert owned.owns_name("x.jpg") is True
    assert owned.owns_hash("anything") is False


# ===========================================================================
# 2. compute_owned 收集三张业务表
# ===========================================================================


def test_compute_owned_collects_all_three_tables(session):
    """三类业务记录的名字与哈希都要进集合。"""
    session.add(ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=1.0, energy_kwh=1.0,
        duration_minutes=1.0, image_name="c.jpg", image_hash="hc",
    ))
    session.add(FuelOrder(
        fuel_date=datetime(2026, 12, 1), amount=1.0,
        image_name="f.jpg", image_hash="hf",
    ))
    session.add(MonthlyReport(
        year=2026, month=12, image_name="m.jpg", image_hash="hm",
    ))
    session.commit()

    owned = image_ownership.compute_owned(session)
    assert owned.names == {"c.jpg", "f.jpg", "m.jpg"}
    assert owned.hashes == {"hc", "hf", "hm"}


def test_compute_owned_filters_by_kind(session):
    """指定 kind 时只收该类的引用。"""
    session.add(ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=1.0, energy_kwh=1.0,
        duration_minutes=1.0, image_name="c.jpg", image_hash="hc",
    ))
    session.add(FuelOrder(
        fuel_date=datetime(2026, 12, 1), amount=1.0,
        image_name="f.jpg", image_hash="hf",
    ))
    session.commit()

    only_charge = image_ownership.compute_owned(session, "charge")
    assert only_charge.names == {"c.jpg"}
    assert only_charge.hashes == {"hc"}


def test_compute_owned_ignores_null(session):
    """没有 image_name / image_hash 的记录不进集合（不能让空值误判）。"""
    session.add(ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=1.0, energy_kwh=1.0,
        duration_minutes=1.0, image_name=None, image_hash=None,
    ))
    session.commit()

    owned = image_ownership.compute_owned(session)
    assert owned.empty
    assert "" not in owned.names


# ===========================================================================
# 3. ★ 核心：两处判据必须一致
# ===========================================================================


def test_orphan_detection_matches_dedup_when_hash_changed(session, tmp_path):
    """★★ 哈希变了但文件名没变 → 孤立检测**不能**报孤儿。

    这正是 2026-12-14 的事故场景：
      改 EXIF 后 hash 变了，业务表还记着旧 hash，
      但 image_name 没变 —— 按判重逻辑它是「已入库」，就该被认出。
    """
    # 业务表：名字对，hash 是「旧值」
    session.add(ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=1.0, energy_kwh=1.0,
        duration_minutes=1.0, image_name="shot.jpg", image_hash="OLDHASH",
    ))
    # 台账：同一个名字，但 hash 已是「新值」（模拟改 EXIF 后重算）
    rec = _mk_image(
        session, tmp_path, name="shot.jpg",
        content=b"NEWCONTENT", file_hash="NEWHASH",
    )
    session.commit()

    items = backup_service.list_orphan_images()
    assert not [x for x in items if x["id"] == rec.id], (
        "文件名已被业务表引用 → 不应出现在孤儿列表（判重逻辑认名字）"
    )


def test_orphan_detection_matches_dedup_when_renamed(session, tmp_path):
    """★★ 改了名但内容没变 → 孤立检测**不能**报孤儿（靠哈希认出）。"""
    content = b"SAMECONTENT"
    session.add(ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=1.0, energy_kwh=1.0,
        duration_minutes=1.0, image_name="old-name.jpg", image_hash=_hash(content),
    ))
    rec = _mk_image(session, tmp_path, name="renamed.jpg", content=content)
    session.commit()

    items = backup_service.list_orphan_images()
    assert not [x for x in items if x["id"] == rec.id], (
        "内容相同（hash 命中）→ 不应算孤儿"
    )


def test_orphan_detection_flags_truly_unreferenced(session, tmp_path):
    """名字和哈希都不命中 → 才算孤儿。"""
    session.add(ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=1.0, energy_kwh=1.0,
        duration_minutes=1.0, image_name="used.jpg", image_hash="USEDHASH",
    ))
    rec = _mk_image(session, tmp_path, name="nobody.jpg", content=b"NOBODY")
    session.commit()

    items = backup_service.list_orphan_images()
    assert [x for x in items if x["id"] == rec.id], "确实是孤儿，应列出"


def test_orphan_list_exposes_ownership_flags(session, tmp_path):
    """列表要带 `owned_by_name` / `owned_by_hash`，便于排查为何被判定归属。"""
    rec = _mk_image(session, tmp_path, name="probe.jpg", content=b"PROBE")
    session.commit()

    items = backup_service.list_orphan_images()
    hit = [x for x in items if x["id"] == rec.id]
    assert hit
    assert hit[0]["owned_by_name"] is False
    assert hit[0]["owned_by_hash"] is False


# ===========================================================================
# 4. purge 的判据也必须同步（破坏性操作，最重要）
# ===========================================================================


def test_purge_keeps_record_when_only_name_matches(session, tmp_path):
    """★★ purge 绝不能在「名字命中」时删除记录。

    事故场景：hash 变了、文件又恰好丢了，
    只看 hash 会删掉一条业务表还在引用的记录 → 悬空引用。
    """
    session.add(ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=1.0, energy_kwh=1.0,
        duration_minutes=1.0, image_name="gone.jpg", image_hash="OLDHASH",
    ))
    rec = _mk_image(
        session, tmp_path, name="gone.jpg",
        create_file=False, file_hash="NEWHASH",
    )
    session.commit()
    rid = rec.id

    res = backup_service.purge_missing_image_records()
    assert res["removed"] == 0, "名字被引用 → 不能删"
    session.expire_all()
    assert session.get(ImageRecord, rid) is not None


def test_purge_keeps_record_when_only_hash_matches(session, tmp_path):
    """同理：内容命中（改名场景）+ 文件丢失 → 也不能删。"""
    content = b"KEEPME"
    session.add(ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=1.0, energy_kwh=1.0,
        duration_minutes=1.0, image_name="old.jpg", image_hash=_hash(content),
    ))
    rec = _mk_image(
        session, tmp_path, name="new-name.jpg",
        create_file=False, content=content,
    )
    session.commit()
    rid = rec.id

    res = backup_service.purge_missing_image_records()
    assert res["removed"] == 0, "hash 被引用 → 不能删"
    session.expire_all()
    assert session.get(ImageRecord, rid) is not None


def test_purge_removes_only_true_orphan(session, tmp_path):
    """名字和哈希都不命中 + 文件不存在 → 才删。"""
    rec = _mk_image(session, tmp_path, name="orphan.jpg", create_file=False)
    session.commit()
    rid = rec.id

    res = backup_service.purge_missing_image_records()
    assert res["removed"] == 1
    session.expire_all()
    assert session.get(ImageRecord, rid) is None


# ===========================================================================
# 5. watch_service 的判重函数与 image_ownership 同源
# ===========================================================================


def test_watch_dedup_helpers_delegate_to_ownership(session):
    """watch_service 的两个判重函数返回的集合，应与 compute_owned 完全一致。"""
    session.add(ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=1.0, energy_kwh=1.0,
        duration_minutes=1.0, image_name="w.jpg", image_hash="WHASH",
    ))
    session.commit()

    owned = image_ownership.compute_owned(session, "charge")
    assert watch_service._ingested_filenames(session, "charge") == owned.names
    assert watch_service._ingested_hashes(session, "charge") == owned.hashes


def test_watch_and_orphan_agree_on_same_image(session, tmp_path):
    """★ 同一张图，判重说「已入库」时，孤立检测必须说「不是孤儿」。"""
    session.add(ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=1.0, energy_kwh=1.0,
        duration_minutes=1.0, image_name="agree.jpg", image_hash="ANYCASE",
    ))
    rec = _mk_image(session, tmp_path, name="agree.jpg", content=b"AGREE")
    session.commit()

    ingested = watch_service._ingested_filenames(session, "charge")
    is_deduped = rec.file_name in ingested
    orphan_ids = {x["id"] for x in backup_service.list_orphan_images()}

    assert is_deduped is True
    assert (rec.id in orphan_ids) is False
    # 两个判断必须方向一致
    assert is_deduped == (rec.id not in orphan_ids)


# ===========================================================================
# 6. 概览统计也要用同一判据
# ===========================================================================


def test_overview_orphan_count_uses_same_rule(session, tmp_path):
    """数据管理概览里的 orphan_images 要与列表长度一致（同判据）。"""
    session.add(ChargingOrder(
        charge_date=date(2026, 12, 1), total_amount=1.0, energy_kwh=1.0,
        duration_minutes=1.0, image_name="ov.jpg", image_hash="OLDOV",
    ))
    # 名字命中但 hash 不同 → 不是孤儿
    _mk_image(session, tmp_path, name="ov.jpg", content=b"OV", file_hash="NEWOV")
    # 真正的孤儿
    _mk_image(session, tmp_path, name="real-orphan.jpg", content=b"RO")
    session.commit()

    items = backup_service.list_orphan_images()
    overview = backup_service.database_overview()

    assert len(items) == overview["orphan_images"], (
        f"列表 {len(items)} 条 vs 概览 {overview['orphan_images']} 条，判据不一致"
    )
