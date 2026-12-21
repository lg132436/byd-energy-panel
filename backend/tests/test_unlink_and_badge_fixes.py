"""两个真实 bug 的回归（用户 2026-11-23）。

## Bug 1：解除关联后图片永久跳过

用户反馈：
    「我刚才放了 050208 050105 014109 3张图片进去，只有#250 #251 自动入库成功。
      050208 没有入库 也没有任何提示。一个是之前82订单关联过这个图，
      但是我已经解除关联 然后删除订单了。这张图还是不能自动入库这不正常」

根因：
    `image_records.status` 在「解除关联」后**不会回滚**（解除关联只清了
    订单表的 image_name/image_hash）。而扫描时的判据是
    `record.status == "ingested"` → 认为"已入库" → 永久跳过。
    既不处理、也不报异常，图片彻底消失。

修法：判据改成「业务表里还有没有这个哈希」。

## Bug 2：通知角标重复扣减

用户反馈：
    「通知与异常 的角标刷新后一闪就没了」

根因：
    `/notifications/summary?audience=all` 返回的 `pending` **已经排除**了
    OCR 异常类（后端 `ocr_only_filter`），前端又减了一次 `ocrPending`
    → 4 条待处理（2 OCR + 2 非 OCR）算成 2 - 2 = 0 → 角标消失。

修法：直接用后端算好的数，不再二次相减。
"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from app.models import ChargingOrder, ImageRecord
from app.services import watch_service


def _img(session, *, hash_="h-x", status="ingested", name="x.jpg"):
    img = ImageRecord(
        file_path=f"/photos/charge/{name}", file_name=name, file_hash=hash_,
        file_size=100, image_type="charge", source_dir="/photos/charge",
        status=status,
    )
    session.add(img)
    session.flush()
    return img


# ---------------------------------------------------------------------------
# Bug 1：解除关联后不该永久跳过
# ---------------------------------------------------------------------------


def test_business_owner_returns_none_when_unlinked(session):
    """★ 解除关联后，业务表里没有这个哈希 → _business_owner_of_hash 返回 None。

    这正是 Bug 1 的判据所在。
    """
    img = _img(session, hash_="orphan-hash")
    session.commit()

    assert watch_service._business_owner_of_hash(session, "orphan-hash") is None


def test_business_owner_finds_order(session):
    """挂了订单的哈希能查到。"""
    order = ChargingOrder(
        charge_date=date(2026, 6, 1), total_amount=1.0,
        energy_kwh=1.0, duration_minutes=1.0, image_hash="owned-hash",
    )
    session.add(order)
    session.flush()

    assert watch_service._business_owner_of_hash(session, "owned-hash") == order.id


def test_business_owner_empty_hash(session):
    """空哈希 → None，不炸。"""
    assert watch_service._business_owner_of_hash(session, None) is None
    assert watch_service._business_owner_of_hash(session, "") is None


def test_stale_ingested_status_gets_corrected(session, tmp_path, monkeypatch):
    """★ 关键回归：台账 status=ingested 但业务表没记录 → 应被纠正并继续处理。

    这是 050208 的实际处境：解除了订单关联，但 image_records.status
    还写着 ingested。
    """
    from PIL import Image
    from app.services import watch_settings

    d = tmp_path / "photos"
    d.mkdir()
    target = d / "orphan.jpg"
    Image.new("RGB", (10, 10), "white").save(target, "JPEG")

    # 造一条「状态说入库了，但业务表没有」的记录
    import hashlib
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    img = ImageRecord(
        file_path=str(target), file_name="orphan.jpg", file_hash=digest,
        file_size=target.stat().st_size, image_type="charge",
        source_dir=str(d), status="ingested",
    )
    session.add(img)

    watch_settings.set_kind(session, "charge", path=str(d), enabled=True)
    watch_settings.set_global_enabled(session, True)
    watch_settings.set_skip_existing(session, False)
    session.commit()
    iid = img.id

    watch_service._seen_unstable.clear()
    monkeypatch.setattr(watch_service, "_is_stable", lambda p, **kw: True)
    try:
        outcome = watch_service.scan_directory(session, "charge", limit=10)
    finally:
        watch_service._seen_unstable.clear()

    # 不该被判成 already_ingested 后静默跳过
    statuses = [it.get("status") for it in outcome.items]
    assert "already_ingested" not in statuses, (
        f"台账状态过期时不该判成已入库，实际 {statuses}"
    )
    # 至少进了处理流程
    assert outcome.processed >= 1, "应该尝试处理这张图"


def test_truly_ingested_image_still_skipped(session, tmp_path, monkeypatch):
    """★ 但真的入库过的图（业务表有哈希）仍然要跳过，别改出新问题。"""
    from PIL import Image
    from app.services import watch_settings
    import hashlib

    d = tmp_path / "photos2"
    d.mkdir()
    target = d / "real.jpg"
    Image.new("RGB", (10, 10), "white").save(target, "JPEG")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()

    order = ChargingOrder(
        charge_date=date(2026, 6, 1), total_amount=5.0,
        energy_kwh=2.0, duration_minutes=10.0,
        image_name="real.jpg", image_hash=digest,
    )
    session.add(order)
    session.flush()

    img = ImageRecord(
        file_path=str(target), file_name="real.jpg", file_hash=digest,
        file_size=target.stat().st_size, image_type="charge",
        source_dir=str(d), status="ingested",
    )
    session.add(img)

    watch_settings.set_kind(session, "charge", path=str(d), enabled=True)
    watch_settings.set_global_enabled(session, True)
    watch_settings.set_skip_existing(session, False)
    session.commit()

    watch_service._seen_unstable.clear()
    monkeypatch.setattr(watch_service, "_is_stable", lambda p, **kw: True)
    try:
        outcome = watch_service.scan_directory(session, "charge", limit=10)
    finally:
        watch_service._seen_unstable.clear()

    statuses = [it.get("status") for it in outcome.items]
    # 被第 1 层（订单表 image_name）拦掉，或者判成 already_ingested —— 两种都算"跳过"
    assert outcome.written == 0, f"不该重复入库，实际 {statuses}"


def test_process_file_does_not_skip_stale_ingested(session, tmp_path, monkeypatch):
    """★ 050208 的真正回归：process_file 不该因为台账 status=ingested 就 skipped。

    这是用户 2026-11-23 第二次反馈的问题：
        「修完BUG 050208 现在还是没自动入库」

    根因：`process_file` 里**第一个**判重分支就是
        `if not created and (record.status == "ingested" or ...):`
    这个 `status` 分支会把"台账说入库了、业务表其实没有"的图直接 skipped。
    第一次修的时候只改了后面那个分支，没动这个 —— 所以问题依旧。
    """
    from PIL import Image
    import hashlib

    d = tmp_path / "photos3"
    d.mkdir()
    target = d / "stale.jpg"
    Image.new("RGB", (10, 10), "white").save(target, "JPEG")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()

    # 台账：ingested；业务表：没有
    img = ImageRecord(
        file_path=str(target), file_name="stale.jpg", file_hash=digest,
        file_size=target.stat().st_size, image_type="charge",
        source_dir=str(d), status="ingested",
    )
    session.add(img)
    session.commit()
    iid = img.id

    result = watch_service.process_file(session, "charge", target)

    # 不该返回 "skipped"（那意味着被当成已入库）
    assert result.get("status") != "skipped", (
        f"台账状态过期时不该 skipped，实际: {result}"
    )
    # 状态应该被纠正
    session.expire_all()
    got = session.get(ImageRecord, iid)
    assert got is not None
    assert got.status != "ingested", "过期状态应被纠正"


def test_process_file_still_skips_real_ingested(session, tmp_path):
    """真的入库过的图仍然要 skipped（别改出新问题）。"""
    from PIL import Image
    import hashlib

    d = tmp_path / "photos4"
    d.mkdir()
    target = d / "real2.jpg"
    Image.new("RGB", (10, 10), "white").save(target, "JPEG")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()

    order = ChargingOrder(
        charge_date=date(2026, 6, 1), total_amount=5.0,
        energy_kwh=2.0, duration_minutes=10.0,
        image_name="real2.jpg", image_hash=digest,
    )
    session.add(order)
    session.flush()

    img = ImageRecord(
        file_path=str(target), file_name="real2.jpg", file_hash=digest,
        file_size=target.stat().st_size, image_type="charge",
        source_dir=str(d), status="ingested",
    )
    session.add(img)
    session.commit()

    result = watch_service.process_file(session, "charge", target)
    assert result.get("status") == "skipped", f"真已入库应 skipped，实际: {result}"
