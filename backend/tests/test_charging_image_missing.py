"""充电列表的 image_missing_ids：image_name 非空但源文件已丢失时前端不再把原图按钮当可用。

用户 2026-12-20：充电 #261 的图片打不开，原图按钮却是亮的；
根因是原图文件不在监控目录（数据库关联和 image_records 仍在）。这里锁定检测逻辑。
"""

from __future__ import annotations


def test_charging_list_reports_image_missing_ids(admin_client, session, tmp_path):
    from app.models import ChargingOrder
    from app.services import watch_settings

    listing = admin_client.get("/api/charging", params={"page_size": 2, "sort_by": "id", "sort_dir": "asc"})
    assert listing.status_code == 200, listing.text
    items = listing.json()["items"]
    assert len(items) >= 2
    exists_id, missing_id = items[0]["id"], items[1]["id"]

    charge_dir = tmp_path / "charge"
    charge_dir.mkdir()
    (charge_dir / "exists.jpg").write_bytes(b"\xff\xd8\xff\xe0ok")
    watch_settings.set_kind(session, "charge", path=str(charge_dir), enabled=True)

    a = session.get(ChargingOrder, exists_id)
    b = session.get(ChargingOrder, missing_id)
    a.image_name = "exists.jpg"
    b.image_name = "missing.jpg"
    session.commit()

    r = admin_client.get("/api/charging", params={"page_size": 200, "sort_by": "id", "sort_dir": "asc"})
    assert r.status_code == 200, r.text
    ids = r.json().get("image_missing_ids")
    assert isinstance(ids, list)
    assert exists_id not in ids
    assert missing_id in ids
