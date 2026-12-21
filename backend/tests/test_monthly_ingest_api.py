"""月报入库 API 端点测试。

覆盖：
  * 上传时 x-image-type: monthly 能正确标记图片类型
  * 非法 image_type 返回 422
  * /ingest-monthly 鉴权、404、正常返回结构
  * /ingest-monthly-pending 批量接口
"""

import pytest

from app.models import ImageRecord, MonthlyReport
TEXT_2026_11 = """2026-11
总里程666.8kmHEV里程135.0km
总耗电127.2kW·h总耗油9.8L
总费用183.97元
电费100.00元/燃油费83.97元
59.7h
400.0km
"""


def _make_monthly_image(session, name, text):
    img = ImageRecord(
        file_path=f"ocr-images/originals/{name}",
        file_name=name,
        file_hash=f"h-{name}",
        file_size=500,
        image_type="monthly",
        source_dir="upload",
        status="ocr_done",
    )
    session.add(img)
    session.flush()
    # 2026-11-22：代码改读 ocr_text_cache（键是文件名），测试同步写一份
    from app.services import ocr_cache as _oc
    _rec = session.get(ImageRecord, img.id)
    if _rec is not None:
        _oc.save(session, _rec.file_name, engine="test",
                  text=text, lines=[{"text": "x", "box": [], "score": 0.9}])
    session.flush()
    return img


# ---------------------------------------------------------------------------
# 上传：图片业务类型
# ---------------------------------------------------------------------------

def test_upload_marks_monthly_type(admin_client):
    """x-image-type: monthly 应写入 image_records.image_type。"""
    png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00"
        b"\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    r = admin_client.post(
        "/api/ocr/images/upload", content=png,
        headers={"Content-Type": "image/png",
                 "x-file-name": "monthly_test.png",
                 "x-image-type": "monthly"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["image_type"] == "monthly"


def test_upload_rejects_bad_type(admin_client):
    """非法 x-image-type → 422。"""
    png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06"
    r = admin_client.post(
        "/api/ocr/images/upload", content=png,
        headers={"Content-Type": "image/png", "x-image-type": "weird"},
    )
    assert r.status_code == 422, r.text
    assert "x-image-type" in r.text


def test_upload_defaults_to_charge(admin_client):
    """不传 x-image-type 时默认 charge（保持原行为）。"""
    png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x02\x00\x00\x00\x02"
        b"\x08\x06\x00\x00\x00r\xb6\r$\x00\x00\x00\x0bIDATx\x9cc\xf8\x0f"
        b"\x00\x01\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    r = admin_client.post(
        "/api/ocr/images/upload", content=png,
        headers={"Content-Type": "image/png", "x-file-name": "charge_test.png"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["image_type"] == "charge"


# ---------------------------------------------------------------------------
# /ingest-monthly
# ---------------------------------------------------------------------------

def test_ingest_monthly_requires_admin(client):
    """未登录不能入库。"""
    assert client.post("/api/ocr/images/1/ingest-monthly").status_code in (401, 403)


def test_ingest_monthly_not_found(admin_client):
    r = admin_client.post("/api/ocr/images/999999/ingest-monthly")
    assert r.status_code == 200
    assert r.json()["status"] == "error"


def test_ingest_monthly_endpoint_writes(admin_client, session):
    """真实调用端点：2026-11 库里没有，应写入成功。"""
    img = _make_monthly_image(session, "api_m11.jpg", TEXT_2026_11)
    session.commit()

    r = admin_client.post(f"/api/ocr/images/{img.id}/ingest-monthly")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "written", d["message"]
    assert d["year"] == 2026 and d["month"] == 11
    assert d["ok"] is True

    rep = session.get(MonthlyReport, d["record_id"])
    session.refresh(rep)
    assert rep.driving_mileage == pytest.approx(666.8)
    assert rep.app_reference_cost == pytest.approx(183.97)


def test_ingest_monthly_endpoint_rejects_existing(admin_client, session):
    """库里已有 2026-01，端点应拒绝覆盖。"""
    img = _make_monthly_image(session, "api_m01.jpg", "2026-01\n总费用444.99元\n电费246.19元/燃油费198.80元")
    session.commit()

    r = admin_client.post(f"/api/ocr/images/{img.id}/ingest-monthly")
    assert r.status_code == 200
    assert r.json()["status"] == "rejected_exists"


# ---------------------------------------------------------------------------
# /ingest-monthly-pending
# ---------------------------------------------------------------------------

def test_ingest_monthly_pending(admin_client, session):
    """批量接口只处理 image_type=monthly 且已识别的图片。"""
    _make_monthly_image(session, "pend_a.jpg", "2026-11\n总费用1.0元\n电费0.5元/燃油费0.5元")
    # 一张充电订单图不应被月报批量接口处理
    charge = ImageRecord(
        file_path="x/c.jpg", file_name="c.jpg", file_hash="hc",
        file_size=10, image_type="charge", source_dir="upload", status="ocr_done",
    )
    session.add(charge)
    session.flush()
    # 2026-11-22：代码改读 ocr_text_cache（键是文件名），测试同步写一份
    from app.services import ocr_cache as _oc
    _rec = session.get(ImageRecord, charge.id)
    if _rec is not None:
        _oc.save(session, _rec.file_name, engine="test",
                  text="随便", lines=[{"text": "x", "box": [], "score": 0.9}])
    session.commit()

    r = admin_client.post("/api/ocr/ingest-monthly-pending")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["processed"] >= 1
    ids = [x["image_id"] for x in d["items"]]
    assert charge.id not in ids, "充电订单图片不应被月报批量入库"
    assert "written" in d and "rejected_exists" in d
