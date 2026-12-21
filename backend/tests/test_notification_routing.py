"""通知归类 + 幂等 + 关联流水清理（2026-12-02 用户报 4 点）。

用户原话：
    「我放了一个新图片 测试自动入库的。
      1、为什么没有自动入库。
      2、就算有异常也应该在 OCR 异常管理里通过处理按钮人工修正，不该在通知与异常。
      3、关联流水 识别图片 #16 .../ocr-issues?notification=11。这个也是错误的。
      4、不该有2、这个通知，把3、这个无效功能相关残留代码清除。」
    （选「只删「识别图片」那一条分支」）

四个问题
========
1. **没自动入库** —— `station_truncated` 验证失败。根因是解析器把站名取成
   `OPEC`（噪声），见 `test_station_noise_merge.py` 里的修复。

2. **通知发到了「通知与异常」** —— `charge_validation_failed` 这个类别
   既不在 `OCR_ISSUE_CATEGORIES` 也不在 `OCR_ONLY_CATEGORIES`，
   是 `charging_ingest.py` 里写死的裸字符串。现已登记到两边。

3. **「关联流水 → 识别图片」无效** —— `AdminNotifications.recordRoute()`
   里的 `image_record` 分支是死代码（该类通知已不在这个页面），已删。

4. **同一张图产生 4 条重复通知** —— `charging_ingest._notify_from_payload()`
   没传 `dedupe_key`。补上后发现更严重的问题：
   `notify.create()` 的幂等判据是「category + title」，**没看来源**，
   于是不同图片的通知会互相吞掉（3 张图只留 1 条）。
   已改成「来源 + 类别 + 标题」三者都匹配才算同一件事。
"""

from __future__ import annotations

import pytest

from app.models import Notification
from app.services import notify


# ---------------------------------------------------------------------------
# 问题 2：验证失败必须归入「OCR 异常管理」
# ---------------------------------------------------------------------------


def test_validation_failed_in_ocr_issue_categories():
    """★ 验证未通过属于「需要人工改数据」→ 必须进 OCR 异常管理。"""
    from app.routers import ocr

    assert "charge_validation_failed" in ocr.OCR_ISSUE_CATEGORIES


def test_validation_failed_not_in_general_notifications():
    """★ 且不能出现在「通知与异常」（前台/后台通用列表）。"""
    assert "charge_validation_failed" in notify.OCR_ONLY_CATEGORIES


def test_category_lists_are_consistent():
    """两个清单必须一致 —— 否则会出现「这边有那边没有」的漏网通知。"""
    from app.routers import ocr

    a = set(ocr.OCR_ISSUE_CATEGORIES)
    b = set(notify.OCR_ONLY_CATEGORIES)
    assert a == b, (
        f"OCR_ISSUE_COATEGORIES 与 OCR_ONLY_CATEGORIES 不一致：\n"
        f"  只在 OCR_ISSUE: {a - b}\n"
        f"  只在 OCR_ONLY:  {b - a}"
    )


def test_category_constant_defined():
    """用常量而不是裸字符串，避免下次又漏登记。"""
    assert notify.CATEGORY_CHARGE_VALIDATION_FAILED == "charge_validation_failed"


def test_ocr_issue_filter_includes_validation_failed():
    """`ocr_only_filter()` 生成的 SQL 条件要包含这个类别。

    ⚠ 不能 `str(cond)`：SQLAlchemy 的 IN 参数是绑定的，
      `str()` 只会渲染成 `category NOT IN (?, ?, ...)`，看不到具体值。
      正确做法是编译成 SQL + 读出参数。
    """
    cond = notify.ocr_only_filter()
    compiled = cond.compile()
    # 参数里应该有类别名
    params = list(compiled.params.values())
    found = False
    for p in params:
        # IN 的参数可能是一个 list/tuple，也可能是展开的多个标量
        if isinstance(p, (list, tuple, set)):
            if "charge_validation_failed" in p:
                found = True
        elif p == "charge_validation_failed":
            found = True
    assert found, f"参数里没找到类别名：{params}"


# ---------------------------------------------------------------------------
# 问题 4：幂等 —— 同一来源去重，不同来源互不干扰
# ---------------------------------------------------------------------------


def _mk(session, *, source_id: int, category: str | None = None,
        title: str = "验证未通过", message: str = "x"):
    """建一条通知并 flush（拿到 id）。"""
    n = notify.create(
        session,
        category=category or notify.CATEGORY_CHARGE_VALIDATION_FAILED,
        title=title,
        message=message,
        source_type="image_record",
        source_id=source_id,
        dedupe_key=f"image_record:{source_id}",
    )
    session.flush()   # ⚠ 必须 flush，否则 .id 还是 None
    return n


def test_same_source_deduped(session):
    """★ 同一张图重复发 → 只有 1 条。"""
    ids = [_mk(session, source_id=16).id for _ in range(4)]
    session.commit()

    assert all(i is not None for i in ids), f"id 不该为 None：{ids}"
    assert len(set(ids)) == 1, f"返回了多个 id：{ids}"
    assert session.query(Notification).count() == 1


def test_different_sources_not_swallowed(session):
    """★ 不同图片各自的验证失败**不能互相吞掉**。

    这是补 dedupe_key 后暴露的更严重问题：
    原来判据是 category+title，三张图只留一条，另外两张的异常凭空消失。
    """
    a = _mk(session, source_id=16).id
    b = _mk(session, source_id=17).id
    c = _mk(session, source_id=18).id
    session.commit()

    assert len({a, b, c}) == 3, f"三条应该各自独立，实际 id={[a, b, c]}"
    assert session.query(Notification).count() == 3


def test_different_categories_not_swallowed(session):
    """同一张图、不同类别 → 各自一条。"""
    _mk(session, source_id=20)
    _mk(session, source_id=20, category="charge_duplicate", title="疑似重复")
    session.commit()
    assert session.query(Notification).count() == 2


def test_resolved_allows_new_one(session):
    """处理掉之后，同样的问题再次发生 → 允许再发一条。"""
    n = _mk(session, source_id=21)
    session.commit()
    n.status = notify.STATUS_RESOLVED
    session.commit()

    n2 = _mk(session, source_id=21)
    session.commit()

    assert n2.id != n.id, "已处理的通知不该被复用"
    assert session.query(Notification).count() == 2


def test_message_updated_on_duplicate(session):
    """重复命中时更新正文（例如目录仍然不可读的新错误信息）。"""
    first = _mk(session, source_id=22, message="旧的错误")
    session.commit()
    again = _mk(session, source_id=22, message="新的错误")
    session.commit()

    assert again.id == first.id
    session.refresh(first)
    assert first.message == "新的错误"


def test_no_source_still_global_deduped(session):
    """没有来源的通知（目录告警）保持「全局唯一一条」的旧行为。"""
    for _ in range(3):
        notify.create(
            session,
            category=notify.CATEGORY_WATCH_DIR,
            title="监控目录异常",
            message="x",
            dedupe_key="watch_dir:fuel",
        )
    session.commit()
    assert session.query(Notification).count() == 1


# ---------------------------------------------------------------------------
# 问题 4 的入口：_notify_from_payload 要传 dedupe_key
# ---------------------------------------------------------------------------


def test_notify_from_payload_passes_dedupe(session):
    """`_notify_from_payload` 必须按来源去重（原来完全没传 dedupe_key）。"""
    from app.services import charging_ingest

    payload = {
        "category": notify.CATEGORY_CHARGE_VALIDATION_FAILED,
        "severity": "error",
        "title": "充电订单验证未通过，待人工修正",
        "message": "测试",
        "source_type": "image_record",
        "source_id": 30,
    }
    ids = [charging_ingest._notify_from_payload(session, payload) for _ in range(4)]
    session.commit()

    assert len(set(ids)) == 1, f"同一来源应返回同一个 id，实际 {ids}"
    assert session.query(Notification).count() == 1


def test_notify_from_payload_distinguishes_images(session):
    """不同 image_id 各自独立（不能因为有 dedupe 就合并）。"""
    from app.services import charging_ingest

    ids = []
    for sid in (31, 32, 33):
        payload = {
            "category": notify.CATEGORY_CHARGE_VALIDATION_FAILED,
            "severity": "error",
            "title": "充电订单验证未通过，待人工修正",
            "message": "测试",
            "source_type": "image_record",
            "source_id": sid,
        }
        ids.append(charging_ingest._notify_from_payload(session, payload))
    session.commit()

    assert len(set(ids)) == 3, f"三张图应各有一条，实际 {ids}"
    assert session.query(Notification).count() == 3
