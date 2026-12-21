"""APP 月报入库测试（用户 2026-11-15：接通月报识别入库）。

覆盖：
  * 正常入库（只写截图能提供的字段）
  * 账本口径字段必须留 NULL（不擅自改变统计口径）
  * 年月缺失 → 拒绝 + 通知
  * 同月已存在 → 拒绝 + 通知，不覆盖（任务书 6.6）
  * 费用差额超阈值 → 通知，但**仍然入库**
  * 幂等
  * 无 OCR 文本
"""

import pytest
from sqlalchemy import select

from app.models import ImageRecord, MonthlyReport, Notification
from app.services import monthly_ingest

#: 2026-06 真实月报 OCR 文本（三项费用在容差内）
TEXT_202606 = """秦
2026-06
0:269
km
231.52元
驾驶时长
里程分析
总里程697.0kmHEV里程228.0km
能耗分析
总耗电100.4kW·h总耗油19.4L
费用分析
总费用231.52元
电费76.17元/燃油费155.20元
本月之最
134km/h
460.6km
39.5h
100.4kw·h+19.4L
"""

#: 费用差额超阈值（300 - 231.37 = 68.63）
TEXT_FEE_MISMATCH = TEXT_202606.replace("总费用231.52元", "总费用300.00元")

#: 没有年月的文本
TEXT_NO_MONTH = """总里程697.0kmHEV里程228.0km
总耗电100.4kW·h总耗油19.4L
总费用231.52元
电费76.17元/燃油费155.20元
39.5h
"""


def make_image(session, name="m.jpg", text=TEXT_202606, image_type="monthly"):
    img = ImageRecord(
        file_path=f"ocr-images/originals/{name}",
        file_name=name,
        file_hash=f"hash-{name}",
        file_size=1000,
        image_type=image_type,
        source_dir="upload",
        status="ocr_done",
    )
    session.add(img)
    session.flush()
    if text is not None:
        # 2026-11-22：代码改读 ocr_text_cache（键是文件名），测试同步写一份
        from app.services import ocr_cache as _oc
        _rec = session.get(ImageRecord, img.id)
        if _rec is not None:
            _oc.save(session, _rec.file_name, engine="test",
                      text=text, lines=[{"text": "x", "box": [], "score": 0.9}])
        session.flush()
    return img


# ---------------------------------------------------------------------------
# 正常入库
# ---------------------------------------------------------------------------

def test_ingest_success(session):
    img = make_image(session, "ok.jpg")
    res = monthly_ingest.ingest_monthly_image(session, img.id)

    assert res.status == monthly_ingest.WRITTEN
    assert res.ok is True
    assert res.year == 2026 and res.month == 6

    rep = session.get(MonthlyReport, res.record_id)
    assert rep is not None
    assert rep.year == 2026 and rep.month == 6
    assert rep.driving_mileage == pytest.approx(697.0)
    assert rep.hev_mileage == pytest.approx(228.0)
    assert rep.driving_duration_hours == pytest.approx(39.5)
    assert rep.driving_energy_kwh == pytest.approx(100.4)
    assert rep.fuel_consumption_l == pytest.approx(19.4)
    assert rep.app_reference_cost == pytest.approx(231.52)
    assert rep.app_electricity_fee == pytest.approx(76.17)
    assert rep.app_fuel_fee == pytest.approx(155.20)
    assert rep.max_trip_km == pytest.approx(460.6)


def test_ingest_does_not_take_ledger_fields_from_ocr(session):
    """账本口径字段**不来自 OCR**，而是入库后按明细汇总。

    用户 2026-11-22 改了口径：这些字段要随明细自动算（原来是留 NULL）。
    但「OCR 不许伪造这些值」这条不变 —— 所以：
      · 截图解析结果里不应该包含它们；
      · 入库后的值必须等于「按明细汇总的结果」（本例没有明细 → 0）。
    """
    img = make_image(session, "ledger.jpg")
    res = monthly_ingest.ingest_monthly_image(session, img.id)
    rep = session.get(MonthlyReport, res.record_id)

    # ① OCR 解析结果里绝不含账本字段
    for f in monthly_ingest.LEDGER_FIELDS:
        assert f not in res.fields, f"{f} 不应该由 OCR 解析出来"

    # ② 入库后的值是「明细汇总」：没有明细 → 全部留空
    #
    # ⚠ 2026-11-27 口径统一（用户）：
    #   「截图/明细里有 0 → 记 0；压根没有数据 → NULL（显示空白）」。
    #   电量与金额一视同仁，不再有「金额记 0」的例外。
    assert rep.charging_energy_kwh is None
    assert rep.charging_amount is None
    assert rep.fuel_amount is None


def test_ingest_writes_ocr_data(session):
    """★ 2026-11-27 用户明确：入库后要把 OCR 原文写进 `monthly_reports.ocr_data`。

    用户原话：
        「ocr_text_cache 是 OCR 文本缓存，入库后一个写入 monthly_reports.ocr_data
          这里才是正式内容」

    为什么必须落进业务表：
      · 缓存可清理、可被同月重扫覆盖；
      · 业务记录要自带凭证，人工复核 / 追责 / few-shot 都读它。
    """
    from app.services import ocr_cache

    img = make_image(session, "rawdata.jpg")
    ocr_cache.save(session, img.file_name, engine="RapidOCR",
                   text="2026-06\n总里程697.0kmHEV里程228.0km\n总耗电100.4kW·h")
    session.commit()

    res = monthly_ingest.ingest_monthly_image(session, img.id)
    report = session.get(MonthlyReport, res.record_id)

    assert report is not None
    assert report.ocr_data, "入库时必须写入 ocr_data"
    assert "总里程" in report.ocr_data
    assert report.ocr_data == "2026-06\n总里程697.0kmHEV里程228.0km\n总耗电100.4kW·h"


def test_ingest_writes_image_hash_to_report(session):
    """★ 2026-11-22 改造：月报入库把图片名/哈希写进 monthly_reports。

    不再依赖 processing_tasks（那张表要移除）。
    """
    img = make_image(session, "task.jpg")
    res = monthly_ingest.ingest_monthly_image(session, img.id)

    report = session.get(MonthlyReport, res.record_id)
    assert report is not None
    assert report.image_hash == img.file_hash
    assert report.image_name == img.file_name


def test_ingest_sets_image_status(session):
    img = make_image(session, "status.jpg")
    monthly_ingest.ingest_monthly_image(session, img.id)
    assert session.get(ImageRecord, img.id).status == "ingested"


# ---------------------------------------------------------------------------
# 年月缺失
# ---------------------------------------------------------------------------

def test_ingest_no_month_rejected(session):
    """年月识别不到 → 拒绝入库 + 发通知（任务书 6.4 不得推断）。"""
    img = make_image(session, "nomonth.jpg", TEXT_NO_MONTH)
    res = monthly_ingest.ingest_monthly_image(session, img.id)

    assert res.status == monthly_ingest.REJECTED_MONTH
    assert res.ok is False
    assert res.record_id is None
    # 没有任何月报被创建
    assert session.execute(select(MonthlyReport)).scalars().all() == []

    n = session.execute(
        select(Notification).where(
            Notification.category == "monthly_month_missing"
        )
    ).scalars().first()
    assert n is not None
    assert "未识别到" in n.message


# ---------------------------------------------------------------------------
# 同月已存在（任务书 6.6：不自动覆盖）
# ---------------------------------------------------------------------------

def test_ingest_existing_month_not_overwritten(session):
    """同一年月已有月报 → 拒绝覆盖 + 发通知。"""
    existing = MonthlyReport(
        year=2026, month=6,
        driving_mileage=999.0,          # 故意与截图不同
        app_reference_cost=231.52,
    )
    session.add(existing)
    session.flush()

    img = make_image(session, "dup.jpg")
    res = monthly_ingest.ingest_monthly_image(session, img.id)

    assert res.status == monthly_ingest.REJECTED_EXISTS
    assert res.record_id is None
    assert "不自动覆盖" in res.message

    # 原记录未被改动
    session.refresh(existing)
    assert existing.driving_mileage == pytest.approx(999.0)

    # 只有一条月报
    assert len(session.execute(select(MonthlyReport)).scalars().all()) == 1

    n = session.execute(
        select(Notification).where(Notification.category == "monthly_exists")
    ).scalars().first()
    assert n is not None
    assert "2026-06" in n.title


def test_ingest_existing_month_reports_diff(session):
    """通知里要列出截图与原记录的差异，方便人工判断。"""
    session.add(MonthlyReport(year=2026, month=6, driving_mileage=999.0))
    session.flush()

    img = make_image(session, "diff.jpg")
    res = monthly_ingest.ingest_monthly_image(session, img.id)

    n = session.execute(
        select(Notification).where(Notification.category == "monthly_exists")
    ).scalars().first()
    assert "driving_mileage" in n.message
    assert "999" in n.message and "697" in n.message


# ---------------------------------------------------------------------------
# 费用差额超阈值
# ---------------------------------------------------------------------------

def test_ingest_fee_mismatch_notifies_but_still_writes(session):
    """费用差额超阈值 → 发通知，但**仍然入库**（只提示不阻断）。"""
    img = make_image(session, "fee.jpg", TEXT_FEE_MISMATCH)
    res = monthly_ingest.ingest_monthly_image(session, img.id)

    assert res.status == monthly_ingest.WRITTEN
    assert res.fee_check["status"] == "mismatch"
    assert len(res.notification_ids) == 1

    rep = session.get(MonthlyReport, res.record_id)
    assert rep.app_reference_cost == pytest.approx(300.00)  # 原值写入，未修正
    assert rep.app_electricity_fee == pytest.approx(76.17)
    assert rep.app_fuel_fee == pytest.approx(155.20)

    n = session.execute(
        select(Notification).where(
            Notification.category == "monthly_fee_mismatch"
        )
    ).scalars().first()
    assert n is not None
    assert "未自动修改任何数据" in n.message


def test_ingest_fee_ok_no_notification(session):
    """差额在容差内 → 不发费用通知。"""
    img = make_image(session, "feeok.jpg")
    res = monthly_ingest.ingest_monthly_image(session, img.id)

    assert res.status == monthly_ingest.WRITTEN
    assert res.fee_check["status"] == "ok"
    assert res.notification_ids == []
    assert session.execute(
        select(Notification).where(
            Notification.category == "monthly_fee_mismatch"
        )
    ).scalars().first() is None


# ---------------------------------------------------------------------------
# 幂等 / 异常
# ---------------------------------------------------------------------------

def test_ingest_twice_idempotent(session):
    img = make_image(session, "twice.jpg")
    first = monthly_ingest.ingest_monthly_image(session, img.id)
    assert first.status == monthly_ingest.WRITTEN

    second = monthly_ingest.ingest_monthly_image(session, img.id)
    assert second.status == monthly_ingest.ALREADY_DONE
    assert second.record_id == first.record_id

    # 只有一条月报
    assert len(session.execute(select(MonthlyReport)).scalars().all()) == 1


def test_ingest_no_ocr_text(session):
    img = make_image(session, "notext.jpg", None)
    res = monthly_ingest.ingest_monthly_image(session, img.id)
    assert res.status == monthly_ingest.REJECTED_PARSE
    assert "没有 OCR 文本" in res.message


def test_ingest_missing_image(session):
    res = monthly_ingest.ingest_monthly_image(session, 999999)
    assert res.status == monthly_ingest.ERROR
    assert "不存在" in res.message


def test_result_as_dict_serializable(session):
    img = make_image(session, "dict.jpg")
    d = monthly_ingest.ingest_monthly_image(session, img.id).as_dict()
    assert d["status"] == "written"
    assert d["ok"] is True
    assert d["year"] == 2026 and d["month"] == 6
    assert isinstance(d["fields"], dict)
