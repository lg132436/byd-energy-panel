"""OCR 异常「点处理和原图都显示不出图片」（2026-12-08 用户报）。

用户原话：
    「1、看OCR异常管理 ID27。 点处理和原图都不能显示图片 。」

现象
====
    /api/ocr/issues/27/file  → 404「图片文件不存在」
    /api/ocr/images/21/file   → 200，614906 字节 ✅

图片**没丢**，是通知没记图片快照。

根因
====
通知 #27 的 `image_name` / `file_path` / `image_hash` **全是 None**。

`charge_ingest_failed`（缺核心字段）这条通知由
`charging_ingest_rules.missing_core_notice_payload()` 构造，
它**没有** `**_image_snapshot(...)`：

    return {
        "category": "charge_ingest_failed",
        ...
        "source_type": "image_record",
        "source_id": image_id,
        # ← 缺 image_name / file_path / image_hash
    }

而同模块的 `_notify_validation_failed()` 是带的：
    **_image_snapshot(db, image_id),

于是 `/issues/{id}/file` 的两条兜底路都需要 `image_name`，
None 直接 404。

修复（两处，缺一不可）
======================
**① 治本**：`missing_core_notice_payload()` 补上图片快照
**② 治标（还要管老数据）**：`get_issue_image_file()` 增加两条兜底：
   · 通知缺 file_path/image_name 时，用 `source_id` 查 `image_records` 的路径
   · 文件名也拿不到时，用 `image_records.file_name` + 该类型监控目录重新拼

只做 ① 的话，已经产生的 #27 还是打不开；只做 ② 的话，新通知继续缺字段。
"""

from __future__ import annotations

import pytest

from app.models import ImageRecord, Notification
from app.services import charging_ingest_rules
from app.services.charging_ingest_rules import IngestCheck


def _mk_image(session, tmp_path, name="shot.jpg", *, create=True) -> ImageRecord:
    import hashlib

    p = tmp_path / name
    if create:
        p.write_bytes(b"\xff\xd8\xff\xe0" + b"x" * 100)
    rec = ImageRecord(
        file_path=str(p), file_name=name,
        file_hash=hashlib.sha256(b"abc").hexdigest(),
        file_size=110, image_type="charge", status="failed",
    )
    session.add(rec)
    session.flush()
    return rec


def _mk_order():
    """造一个「缺核心字段」的解析结果对象（payload 生成器需要它）。"""
    from types import SimpleNamespace

    return SimpleNamespace(
        order_no=None, charge_date=None, total_amount=None,
        energy_kwh=None, duration_minutes=None,
    )


def _mk_check(missing=("charge_date",)) -> IngestCheck:
    """造一个「缺核心字段」的检查结果。

    ⚠ 字段都是 **list[str]**（不是 dict）—— 实测 dataclass 定义：
        missing_core: list[str]       中文名列表
        missing_core_keys: list[str]  英文字段名列表
    """
    return IngestCheck(
        ready=False,
        status="failed",
        missing_core=[charging_ingest_rules.NOTICE_FIELD_LABELS.get(k, k) for k in missing],
        missing_core_keys=list(missing),
        missing_optional=[],
        missing_optional_keys=[],
        reasons=[],
    )


# ---------------------------------------------------------------------------
# 1. 治本：新通知必须带图片快照
# ---------------------------------------------------------------------------


def test_payload_has_image_snapshot(session, tmp_path):
    """★ `charge_ingest_failed` 的 payload 必须带 image_name / file_path。

    原来完全没有 → 前端取不到图。
    """
    rec = _mk_image(session, tmp_path)
    session.commit()

    payload = charging_ingest_rules.missing_core_notice_payload(
        _mk_order(), _mk_check(), image_id=rec.id, db=session
    )

    assert payload.get("image_name"), (
        f"payload 缺 image_name，实际 keys={sorted(payload)}"
    )
    assert payload.get("file_path"), "payload 缺 file_path"
    assert payload.get("image_hash"), "payload 缺 image_hash"
    assert payload["image_name"] == rec.file_name
    assert payload["file_path"] == rec.file_path


def test_payload_without_image_id_has_no_snapshot(session):
    """没有 image_id 时不该崩，也不该塞空快照。"""
    payload = charging_ingest_rules.missing_core_notice_payload(
        _mk_order(), _mk_check(), image_id=None, db=session
    )
    assert payload["source_type"] is None
    assert "image_name" not in payload or not payload.get("image_name")


def test_snapshot_matches_validation_path(session, tmp_path):
    """★ 与 `_notify_validation_failed` 的快照口径一致。

    两条通知都该带同样四个字段，否则前端要写两套判断。
    """
    rec = _mk_image(session, tmp_path)
    session.commit()

    payload = charging_ingest_rules.missing_core_notice_payload(
        _mk_order(), _mk_check(), image_id=rec.id, db=session
    )
    for key in ("image_hash", "image_name", "file_path"):
        assert key in payload, f"缺少 {key}，与 validation 通知不一致"


# ---------------------------------------------------------------------------
# 2. 治标：老通知（已产生的 #27）也要能取到图
# ---------------------------------------------------------------------------


def test_issue_file_falls_back_to_image_record(admin_client, migrated_env):
    """★ 通知缺 file_path/image_name，但 image_records 有 → 仍能取到图。

    这就是 #27 的形态：三个字段全 None，但图片记录好好的。
    """
    from app.database import session_scope

    with session_scope() as s:
        # 建一条真实可读的图片文件
        import hashlib
        from pathlib import Path
        from app import config

        upload = Path(config.DATA_DIR) / "uploads"
        upload.mkdir(parents=True, exist_ok=True)
        fp = upload / "_test_issue_fallback.jpg"
        fp.write_bytes(b"\xff\xd8\xff\xe0" + b"z" * 500)

        rec = ImageRecord(
            file_path=str(fp), file_name=fp.name,
            file_hash=hashlib.sha256(b"fallback").hexdigest(),
            file_size=504, image_type="charge", status="failed",
        )
        s.add(rec)
        s.flush()
        rid = rec.id

        # 通知：image_name / file_path / image_hash 全 None（复现 #27）
        n = Notification(
            category="charge_ingest_failed",
            severity="error",
            title="充电订单入库失败",
            message="缺少 charge_date",
            status="pending",
            source_type="image_record",
            source_id=rid,
        )
        s.add(n)
        s.flush()
        nid = n.id
        s.commit()

    r = admin_client.get(f"/api/ocr/issues/{nid}/file")
    assert r.status_code == 200, (
        f"应回退到 image_records 取图，实际 {r.status_code}：{r.text[:200]}"
    )
    assert r.content[:2] == b"\xff\xd8", "应返回 JPEG"


def test_issue_file_404_when_truly_missing(admin_client, migrated_env):
    """图片确实不存在时仍要 404（不能假装成功）。"""
    from app.database import session_scope

    with session_scope() as s:
        rec = ImageRecord(
            file_path="/photos/charge/__not_exist__.jpg",
            file_name="__not_exist__.jpg",
            file_hash="deadbeef", file_size=1,
            image_type="charge", status="failed",
        )
        s.add(rec)
        s.flush()
        rid = rec.id
        n = Notification(
            category="charge_ingest_failed", severity="error",
            title="x", message="y", status="pending",
            source_type="image_record", source_id=rid,
        )
        s.add(n)
        s.flush()
        nid = n.id
        s.commit()

    r = admin_client.get(f"/api/ocr/issues/{nid}/file")
    assert r.status_code == 404


def test_issue_file_404_when_notification_missing(admin_client, migrated_env):
    """通知不存在 → 404。"""
    assert admin_client.get("/api/ocr/issues/999999/file").status_code == 404
