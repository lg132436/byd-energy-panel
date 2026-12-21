"""加油记录入库服务测试（规则 F-06 / F-07 / F-08）。

重点验证四件用户明确要求过的事：
1. `paid_amount` **永远是 NULL**（加油机不显示实付，绝不推算）；
2. `unit_price` 由「金额 ÷ 升数」反算，**不取机显牌价**（M-08）；
3. `fuel_date` 按照片时间（EXIF → 文件名），取不到就不入库、发通知；
4. 判重必须带照片时间，且命中占位/偏差大的库内时间时要回填。
"""

import json
from datetime import datetime

import pytest
from sqlalchemy import select

from app.models import FuelOrder, ImageRecord, Notification
from app.services import fuel_ingest


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------

def _lines(amount="100.00", volume="13.56", price="7.38", grade="95"):
    """造一段合格的 OCR 行（版式同真实加油机：三行标签 + 右侧数字）。"""
    def ln(text, x0, y0, x1, y1, score=0.99):
        return {"text": text, "score": score,
                "x0": x0, "y0": y0, "x1": x1, "y1": y1,
                "cx": (x0 + x1) / 2, "cy": (y0 + y1) / 2}

    out = []
    if grade:
        out.append(ln(grade, 880, 460, 1674, 1116, 1.0))
    y = 1300
    for label, digits in (("金额", amount), ("油量", volume), ("单价", price)):
        out.append(ln(label, 633, y, 825, y + 150))
        if digits is not None:
            out.append(ln(digits, 988, y + 20, 1505, y + 220))
        y += 250
    out.append(ln("元升", 1521, 1399, 1630, 1440))
    out.append(ln("元／升", 1540, 1900, 1700, 1950))
    return out


def _make_image(session, file_name="IMG_20251125_112421.jpg", *, lines=None,
                image_type="fuel", status="ocr_done", captured_at=None):
    """登记一张已识别的加油机照片（不落真实文件，靠文件名取时间）。"""
    img = ImageRecord(
        file_path=str(session.info.get("watch_dir", ".")) + "/" + file_name,
        file_name=file_name,
        file_hash=f"hash-{file_name}",
        file_size=1000,
        image_type=image_type,
        source_dir="test",
        status=status,
        captured_at=captured_at,
    )
    session.add(img)
    session.flush()
    payload = lines if lines is not None else _lines()
    # 2026-11-22：代码改读 ocr_text_cache（键是文件名），测试同步写一份
    from app.services import ocr_cache as _oc
    _rec = session.get(ImageRecord, img.id)
    if _rec is not None:
        _oc.save(session, _rec.file_name, engine="test",
                  text="\n".join(ln["text"] for ln in payload), lines=payload)
    session.flush()
    return img


# ---------------------------------------------------------------------------
# 正常入库
# ---------------------------------------------------------------------------

def test_ingest_writes_four_fields_only(session):
    """写入 amount / volume_liters / fuel_grade / fuel_date 四个字段。"""
    img = _make_image(session)
    result = fuel_ingest.ingest_image(session, img.id)

    assert result.status == fuel_ingest.WRITTEN, result.message
    order = session.get(FuelOrder, result.record_id)
    assert order.amount == 100.0
    assert order.volume_liters == 13.56
    assert order.fuel_grade == "95"
    # 文件名 IMG_20251125_112421 → 2025-11-25 11:24:21（规则 F-07）
    assert order.fuel_date == datetime(2025, 11, 25, 11, 24, 21)


def test_paid_amount_is_always_null(session):
    """F-06：实付金额一律 NULL，绝不由机显金额推算（有优惠也不能猜）。"""
    img = _make_image(session)
    result = fuel_ingest.ingest_image(session, img.id)

    order = session.get(FuelOrder, result.record_id)
    assert order.paid_amount is None


def test_unit_price_is_derived_from_amount_not_displayed_price(session):
    """M-08：单价 = 金额 ÷ 升数，**不取机显牌价 7.38**。

    机显单价是优惠前牌价；库里的 unit_price 是「实付优先，否则金额 ÷ 升数」。
    100.00 / 13.56 = 7.37463，而机显是 7.38 —— 两者必须不同。
    """
    img = _make_image(session)
    result = fuel_ingest.ingest_image(session, img.id)

    order = session.get(FuelOrder, result.record_id)
    assert order.unit_price == pytest.approx(100.0 / 13.56, abs=1e-5)
    assert order.unit_price != pytest.approx(7.38)


def test_ingest_writes_image_hash_and_marks_image(session):
    """★ 2026-11-22 改造：入库不再写 processing_tasks，
    改为把图片名/哈希写进 fuel_orders，并把图片状态标为 ingested。

    用户原话：「订单表已有哈希」——哈希就是业务记录的指针，
    比维护一张任务表更直接。
    """
    img = _make_image(session)
    result = fuel_ingest.ingest_image(session, img.id)

    order = session.get(FuelOrder, result.record_id)
    assert order is not None
    assert order.image_hash == img.file_hash
    assert order.image_name == img.file_name

    session.refresh(img)
    assert img.status == "ingested"


def test_ingest_is_idempotent(session):
    img = _make_image(session)
    first = fuel_ingest.ingest_image(session, img.id)
    second = fuel_ingest.ingest_image(session, img.id)

    assert first.status == fuel_ingest.WRITTEN
    assert second.status == fuel_ingest.ALREADY_DONE
    assert second.record_id == first.record_id
    assert len(session.execute(select(FuelOrder)).scalars().all()) == 1


# ---------------------------------------------------------------------------
# 闸门：读不准就不入库，进通知
# ---------------------------------------------------------------------------

def test_incomplete_rows_rejected_with_notice(session):
    """缺油量 → 不入库 → 写 fuel_ingest_failed 通知（规则 F-08 ①）。"""
    img = _make_image(session, lines=_lines(volume=None))
    result = fuel_ingest.ingest_image(session, img.id)

    assert result.status == fuel_ingest.REJECTED_FIELDS
    assert session.execute(select(FuelOrder)).scalars().all() == []

    notif = session.execute(
        select(Notification).where(Notification.category == "fuel_ingest_failed")
    ).scalars().first()
    assert notif is not None
    assert notif.source_id == img.id
    assert "油量" in notif.message


def test_inconsistent_amount_rejected(session):
    """金额与单价×油量对不上 → 不入库（规则 F-08 ②）。"""
    img = _make_image(session, lines=_lines(amount="200.00", volume="13.56", price="7.38"))
    result = fuel_ingest.ingest_image(session, img.id)

    assert result.status == fuel_ingest.REJECTED_FIELDS
    assert any("金额校验失败" in w for w in result.warnings)
    assert session.execute(select(FuelOrder)).scalars().all() == []


def test_no_ocr_lines_rejected(session):
    """没有 OCR 结果时拒绝并通知，不静默跳过。"""
    img = ImageRecord(
        file_path="/tmp/IMG_20251125_112421.jpg", file_name="IMG_20251125_112421.jpg",
        file_hash="h-x", file_size=10, image_type="fuel", source_dir="test",
        status="pending_ocr",
    )
    session.add(img)
    session.flush()

    result = fuel_ingest.ingest_image(session, img.id)
    assert result.status == fuel_ingest.REJECTED_PARSE
    assert result.notification_id is not None


def test_unknown_image_returns_error(session):
    result = fuel_ingest.ingest_image(session, 999999)
    assert result.status == fuel_ingest.ERROR


# ---------------------------------------------------------------------------
# 照片时间（规则 F-07）
# ---------------------------------------------------------------------------

def test_missing_photo_time_rejected_with_notice(session):
    """`mmexport<时间戳>` 这类图：EXIF 被剥掉、文件名不合约定 → 不入库、发通知。

    用户 2026-11-14 明确「不用考虑 mmexport 如何获取日期时间，这是个意外」，
    所以这里**不做特例适配**，而是按 F-07 第 ③ 条走人工。
    """
    img = _make_image(session, file_name="mmexport1777623279720.jpg")
    result = fuel_ingest.ingest_image(session, img.id)

    assert result.status == fuel_ingest.REJECTED_TIME
    assert session.execute(select(FuelOrder)).scalars().all() == []

    notif = session.execute(
        select(Notification).where(Notification.category == "fuel_time_missing")
    ).scalars().first()
    assert notif is not None
    assert notif.source_id == img.id


def test_captured_at_wins_when_present(session):
    """`captured_at` 已经填好时以它为准（人工处理后可重跑入库）。"""
    img = _make_image(session, file_name="mmexport1777623279720.jpg",
                      captured_at=datetime(2026, 5, 1, 16, 14, 0))
    result = fuel_ingest.ingest_image(session, img.id)

    assert result.status == fuel_ingest.WRITTEN
    order = session.get(FuelOrder, result.record_id)
    assert order.fuel_date == datetime(2026, 5, 1, 16, 14, 0)


# ---------------------------------------------------------------------------
# 判重（规则 F-08 ⑤）
# ---------------------------------------------------------------------------

def test_existing_record_is_detected_as_duplicate(session):
    """同日 + 同金额 + 同升数 → 判为已存在，不重复写入。"""
    session.add(FuelOrder(
        fuel_date=datetime(2025, 11, 25, 11, 24, 21),
        fuel_grade="95", amount=100.0, paid_amount=95.93,
        volume_liters=13.56, unit_price=7.074,
    ))
    session.flush()

    img = _make_image(session)
    result = fuel_ingest.ingest_image(session, img.id)

    assert result.status == fuel_ingest.DUPLICATE
    assert len(session.execute(select(FuelOrder)).scalars().all()) == 1


def test_duplicate_leaves_a_notification(session):
    """判重命中也要留痕（用户 2026-11-19）。

    用户原话：「不能因为哈希相同就跳过 完全让用户什么都不知道」。

    场景：他把加油机照片改名后重跑，系统判定与已有记录 #N 是同一次加油，
    于是没新建。但界面上**什么提示都没有** —— 他以为操作失败了。

    现在要写一条通知（状态 resolved，因为不需要人工处理，
    但要能在「全部」视图里查到"它被匹配到哪一条"）。
    """
    from app.models import Notification

    session.add(FuelOrder(
        fuel_date=datetime(2025, 11, 25, 11, 24, 21),
        fuel_grade="95", amount=100.0, paid_amount=95.93,
        volume_liters=13.56, unit_price=7.074,
    ))
    session.flush()

    img = _make_image(session)
    result = fuel_ingest.ingest_image(session, img.id)
    assert result.status == fuel_ingest.DUPLICATE

    notices = session.execute(
        select(Notification).where(
            Notification.category == "fuel_duplicate",
            Notification.source_id == img.id,
        )
    ).scalars().all()
    assert notices, "判重命中必须留一条通知，否则用户完全不知道发生了什么"

    note = notices[0]
    assert note.status == "resolved", "不需要人工处理，不应占着待处理列表"
    assert "已匹配" in note.title or "重复" in note.title
    # 正文要说明匹配到哪条记录，用户才能核对
    assert f"#{result.record_id}" in (note.message or "")


def test_already_ingested_leaves_a_notification(session):
    """"该图此前已入库"也要留痕（用户 2026-11-19）。

    这是用户第二个场景：把文件名改成 `1IMG_...`（读不到时间）后重跑，
    期望看到「缺拍摄时间」通知；但因为在**时间检查之前**就命中了
    `_existing_ingest`（这张图曾入库为 #N），直接返回 ALREADY_DONE，
    界面一片空白。

    现在的处理：仍然幂等（不重复写库），但写一条 ignored 状态的通知说明原因。
    """
    from app.models import Notification
# 造一条"已入库"的任务记录
    session.add(FuelOrder(
        fuel_date=datetime(2025, 11, 25, 11, 24, 21),
        fuel_grade="95", amount=100.0, paid_amount=95.93,
        volume_liters=13.56, unit_price=7.074,
    ))
    session.flush()
    order = session.execute(select(FuelOrder)).scalars().first()

    img = _make_image(session)
    img.captured_at = None
    # 2026-11-22：用订单表 image_hash 表达"已入库"（processing_tasks 已移除）
    order.image_name = img.file_name
    order.image_hash = img.file_hash
    img.status = "ingested"
    session.commit()

    result = fuel_ingest.ingest_image(session, img.id)
    assert result.status == fuel_ingest.ALREADY_DONE

    notices = session.execute(
        select(Notification).where(Notification.source_id == img.id)
    ).scalars().all()
    assert notices, "命中已入库也必须留痕，否则用户完全不知道发生了什么"
    assert notices[0].status == "ignored", "这条不需要处理，不该占待处理列表"
    assert "改文件名" in (notices[0].message or ""), (
        "要提示用户：改文件名不会改变已入库记录，应直接去改那条记录"
    )


def test_time_backfilled_when_db_time_is_placeholder(session):
    """库内是 `00:00:00` 占位 → 按照片时间回填（F-08 表格第 1 行）。"""
    session.add(FuelOrder(
        fuel_date=datetime(2025, 11, 25, 0, 0, 0),
        fuel_grade="95", amount=100.0, paid_amount=95.93,
        volume_liters=13.56, unit_price=7.074,
    ))
    session.flush()

    img = _make_image(session)
    result = fuel_ingest.ingest_image(session, img.id)

    assert result.status == fuel_ingest.DUPLICATE
    assert result.time_backfilled is True
    order = session.get(FuelOrder, result.record_id)
    assert order.fuel_date == datetime(2025, 11, 25, 11, 24, 21)


def test_time_backfilled_when_db_time_off_by_hours(session):
    """库内时间与照片相差 > 3 小时 → 按照片回填（实测 id=18 差 8.8 小时）。"""
    session.add(FuelOrder(
        fuel_date=datetime(2025, 11, 25, 19, 0, 0),   # 与 10:24 差 8.6 小时
        fuel_grade="95", amount=100.0, paid_amount=95.93,
        volume_liters=13.56, unit_price=7.074,
    ))
    session.flush()

    img = _make_image(session)
    result = fuel_ingest.ingest_image(session, img.id)

    assert result.status == fuel_ingest.DUPLICATE
    assert result.time_backfilled is True


def test_close_time_is_not_overwritten(session):
    """库内时间与照片接近（< 3 小时）→ 只关联，不改任何值。"""
    original = datetime(2025, 11, 25, 10, 30, 0)
    session.add(FuelOrder(
        fuel_date=original, fuel_grade="95", amount=100.0, paid_amount=95.93,
        volume_liters=13.56, unit_price=7.074,
    ))
    session.flush()

    img = _make_image(session)
    result = fuel_ingest.ingest_image(session, img.id)

    assert result.status == fuel_ingest.DUPLICATE
    assert result.time_backfilled is False
    assert session.get(FuelOrder, result.record_id).fuel_date == original


def test_same_day_different_volume_is_new_record(session):
    """同一天同金额但升数不同 → 是两次不同的加油，必须各自入库。

    用户 2026-11-14 反馈过：「一天多次加油很正常」。
    实测库里 2026-04-15 就有两笔 100 元（15.65L / 11.22L）。
    """
    session.add(FuelOrder(
        fuel_date=datetime(2025, 11, 25, 1, 38, 1),
        fuel_grade="95", amount=100.0, volume_liters=15.65, unit_price=6.39,
    ))
    session.flush()

    img = _make_image(session)
    result = fuel_ingest.ingest_image(session, img.id)

    assert result.status == fuel_ingest.WRITTEN
    assert len(session.execute(select(FuelOrder)).scalars().all()) == 2


def test_multiple_candidates_with_paid_go_to_manual(session):
    """多条同金额同升数候选且已有实付 → 无法自动区分，转人工（宁可不写）。"""
    for day, paid in ((datetime(2025, 11, 25, 0, 0, 0), 95.93),
                      (datetime(2025, 11, 25, 12, 0, 0), 96.0)):
        session.add(FuelOrder(
            fuel_date=day, fuel_grade="95", amount=100.0, paid_amount=paid,
            volume_liters=13.56, unit_price=7.0,
        ))
    session.flush()

    img = _make_image(session)
    result = fuel_ingest.ingest_image(session, img.id)

    assert result.status == fuel_ingest.NEEDS_REVIEW
    assert len(session.execute(select(FuelOrder)).scalars().all()) == 2
    notif = session.execute(
        select(Notification).where(Notification.category == "fuel_duplicate")
    ).scalars().first()
    assert notif is not None


def test_find_duplicate_ignores_other_amounts(session):
    session.add(FuelOrder(
        fuel_date=datetime(2025, 11, 25, 10, 0, 0),
        fuel_grade="95", amount=200.0, volume_liters=13.56, unit_price=14.75,
    ))
    session.flush()

    found = fuel_ingest.find_duplicate(
        session, datetime(2025, 11, 25, 11, 24, 21), 100.0, 13.56
    )
    assert found == []
