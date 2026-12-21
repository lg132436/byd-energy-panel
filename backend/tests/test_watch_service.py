"""数据源目录监控测试。

覆盖《总开发流程》7.3 / 7.4 的验收项：
  * 三个目录各自独立扫描，目录决定业务类型
  * 同一张图（同内容）不会被重复入账，换文件名也不重复
  * 文件没写完时不处理（下一轮再说）
  * 目录不存在 / 不可读 → 后台通知，且幂等不刷屏
  * 目录恢复后自动归档该通知
  * 容器重启后能从未完成状态恢复（状态全在库里）
  * 停用的目录不扫描

这些测试**不打桩 OCR**：走的是 `image_pipeline` 的真实分支，
OCR 引擎不可用时图片会停在 `ocr_failed`，这正是当前开发机的情况，
也是「装了不带 OCR 镜像」的真实表现 —— 必须能优雅退化而不是崩。
"""

import json
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models import FuelOrder, ImageRecord, Notification
from app.services import watch_service, watch_settings


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


@pytest.fixture()
def dirs(temp_env, work_dir):
    """三个业务目录（真实存在、真实可读），并写进监控配置。

    依赖 `temp_env`：那一步才会把数据库指到临时目录并建表。
    `session` 也依赖同一个 `temp_env`，所以两边看到的是同一个临时库。

    **默认关闭「忽略已存在文件」**：本文件里大量用例是"先放好文件再扫描"，
    开着这个开关它们会全被当成"接入前已存在"而跳过。
    专门验证该开关的用例会自己把它打开（见文件末尾那一节）。
    """
    from app.database import session_scope

    root = work_dir / "datasource"
    mapping = {}
    for kind in ("charge", "monthly", "fuel"):
        path = root / kind
        path.mkdir(parents=True)
        mapping[kind] = path

    with session_scope() as session:
        for kind, path in mapping.items():
            watch_settings.set_kind(session, kind, path=str(path), enabled=True)
        watch_settings.set_global_enabled(session, True)
        watch_settings.set_skip_existing(session, False)

    # 让每条测试都从「文件已静置」开始，不必真的等 20 秒
    watch_service._seen_unstable.clear()
    yield mapping
    watch_service._seen_unstable.clear()


def _write_image(path: Path, payload: bytes = b"\xff\xd8\xff\xd9") -> Path:
    path.write_bytes(payload)
    return path


def _make_ingested(session, record):
    """让台账上的图片真正「已入库」—— 写一条业务记录。

    ⚠⚠ 2026-12-12（测试修正）：

        旧测试只把 `record.status = "ingested"`，以为这就等于已入库。
        但 2026-11-23 修过一个真实 bug（图片 050208 石沉大海）：

            台账说 ingested，但**业务表里查不到这个哈希**（用户解除关联时
            只清了订单表，没回头改台账状态）
            → 旧代码判成「已入库」→ 每轮 skipped → 图片彻底消失。

        所以现在的判据是 `already_ingested()`（查**业务表**），
        台账 `status` 只作参考。只改状态是不够的，必须真造业务记录。

    这也更贴近现实：用户看到的「已入库」，就是订单表里真有那一条。
    """
    from app.models import FuelOrder

    order = FuelOrder(
        amount=100.0,
        image_name=record.file_name,
        image_hash=record.file_hash,
    )
    session.add(order)
    record.status = "ingested"
    session.commit()
    return order


def _pretend_stable(paths):
    """把文件标成「上一轮就已经看到过、大小没变」，骗过静置检查。

    正式实现靠时间窗口（STABLE_SECONDS）判断文件是否写完；
    测试里不能真 sleep 20 秒，所以直接写内部状态。
    只动这一处，被测逻辑本身仍是生产代码。
    """
    import time

    old = time.time() - watch_service.STABLE_SECONDS - 1
    for p in paths:
        watch_service._seen_unstable[str(p)] = (p.stat().st_size, old)


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

def test_defaults_are_off_but_paths_have_defaults(temp_env):
    """全新库：总开关关闭；但三个路径有**容器内默认值**（不再是空串）。

    用户 2026-11-17 要求「只保留一套参数」后，容器内路径改由代码给默认值，
    与 compose 挂载点必然一致 —— 所以这里断言的是"有默认值且关着开关"。
    """
    from app.database import session_scope

    with session_scope() as session:
        assert watch_settings.get_global_enabled(session) is False
        for kind in watch_settings.KINDS:
            path = watch_settings.get_path(session, kind)
            assert path == f"/photos/{kind}", f"{kind} 默认路径应为 /photos/{kind}，实际 {path}"
            assert path.startswith("/photos/")


def test_kind_to_image_type_mapping_is_fixed():
    """目录 ↔ 业务类型必须固定，且三个都覆盖到。"""
    assert watch_settings.IMAGE_TYPE_BY_KIND == {
        "charge": "charge", "monthly": "monthly", "fuel": "fuel",
    }
    assert set(watch_settings.KINDS) == {"charge", "monthly", "fuel"}


def test_settings_roundtrip(dirs):
    from app.database import session_scope

    with session_scope() as session:
        data = watch_settings.read_settings(session)
        assert data["enabled"] is True
        by_kind = {item["kind"]: item for item in data["items"]}
        assert by_kind["fuel"]["path"] == str(dirs["fuel"])
        assert by_kind["fuel"]["label"] == "加油机照片"
        assert by_kind["monthly"]["label"] == "APP月报告"
        assert by_kind["charge"]["label"] == "充电订单"


def test_check_dir_reports_missing(temp_env, work_dir):
    check = watch_settings.check_dir("fuel", str(work_dir / "不存在"))
    assert check.configured is True
    assert check.exists is False
    assert check.ok is False
    assert "不存在" in check.error


def test_check_dir_relative_path_not_a_hard_error(temp_env):
    """相对路径不算"目录可用"，但报错要指向真实原因，不能误导。

    路径现在来自代码常量（`/photos/xxx`），正常不会出现相对路径；
    而在 **Windows 本机直接跑**时，`/photos/charge` 会被 Windows 判成
    "非绝对路径"——这是调试环境的假象，不是配置错误，文案要区分开。
    """
    check = watch_settings.check_dir("fuel", "photos/fuel")
    assert check.ok is False
    assert check.error
    # 不能出现旧的"请填写绝对路径"（那会让用户以为要在界面上填）
    assert "请填写" not in check.error


def test_check_dir_does_not_create_directory(temp_env, work_dir):
    """体检必须只读：填错路径时不能在错的地方凭空建目录。"""
    target = work_dir / "should_not_exist"
    watch_settings.check_dir("fuel", str(target))
    assert not target.exists()


def test_check_dir_counts_images(dirs):
    _write_image(dirs["fuel"] / "a.jpg")
    _write_image(dirs["fuel"] / "b.png")
    (dirs["fuel"] / "note.txt").write_text("不是图片", encoding="utf-8")

    check = watch_settings.check_dir("fuel", str(dirs["fuel"]))
    assert check.ok is True
    assert check.image_count == 2


def test_duplicate_paths_detected(dirs):
    from app.database import session_scope

    with session_scope() as session:
        watch_settings.set_kind(session, "monthly", path=str(dirs["fuel"]))
    with session_scope() as session:
        assert watch_settings.duplicate_paths(session)


# ---------------------------------------------------------------------------
# 扫描：登记 + 类型正确
# ---------------------------------------------------------------------------

def test_scan_registers_file_with_correct_type(dirs, session):
    img_path = _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg")
    _pretend_stable([img_path])

    outcome = watch_service.scan_directory(session, "fuel")

    assert outcome.discovered == 1
    assert outcome.processed == 1
    record = session.execute(
        select(ImageRecord).where(ImageRecord.file_name == "IMG_20251125_112421.jpg")
    ).scalars().first()
    assert record is not None
    assert record.image_type == "fuel"
    # 目录监控不复制原图：file_path 指向用户目录里的原件
    assert Path(record.file_path) == img_path
    assert record.source_dir == str(dirs["fuel"])


def test_scan_skips_unsupported_extensions(dirs, session):
    (dirs["charge"] / "readme.txt").write_text("x", encoding="utf-8")
    (dirs["charge"] / "data.json").write_text("{}", encoding="utf-8")

    outcome = watch_service.scan_directory(session, "charge")
    assert outcome.discovered == 0
    assert outcome.processed == 0


def test_disabled_kind_is_not_scanned(dirs, session):
    from app.database import session_scope

    _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg")
    with session_scope() as s:
        watch_settings.set_kind(s, "fuel", enabled=False)

    outcome = watch_service.scan_directory(session, "fuel")
    assert outcome.discovered == 0


def test_configured_but_missing_dir_does_not_raise(temp_env, work_dir, session):
    from app.database import session_scope

    with session_scope() as s:
        watch_settings.set_kind(s, "fuel", path=str(work_dir / "gone"), enabled=True)
        watch_settings.set_global_enabled(s, True)

    outcome = watch_service.scan_directory(session, "fuel")
    assert outcome.discovered == 0


# ---------------------------------------------------------------------------
# 文件是否写完
# ---------------------------------------------------------------------------

def test_unfinished_file_is_skipped_first_round(dirs, session):
    """第一次看到文件 → 认为还在写 → 不处理；静置后第二轮才处理。"""
    _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg")

    first = watch_service.scan_directory(session, "fuel")
    assert first.processed == 0, "第一次看到就处理了，可能读到半张图"

    outcome = watch_service.scan_directory(session, "fuel")
    # 第二轮：文件大小没变但还没静置够时间，仍然不处理
    assert outcome.processed == 0


def test_finished_file_is_processed_after_stable_window(dirs, session):
    img_path = _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg")
    _pretend_stable([img_path])

    outcome = watch_service.scan_directory(session, "fuel")
    assert outcome.processed == 1


def test_empty_file_never_processed(dirs, session):
    path = dirs["fuel"] / "IMG_20251125_112421.jpg"
    path.write_bytes(b"")
    _pretend_stable([path])

    outcome = watch_service.scan_directory(session, "fuel")
    assert outcome.processed == 0


# ---------------------------------------------------------------------------
# 不重复入账
# ---------------------------------------------------------------------------

def test_same_file_scanned_twice_registers_once(dirs, session):
    img_path = _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg")
    _pretend_stable([img_path])

    watch_service.scan_directory(session, "fuel")
    watch_service.scan_directory(session, "fuel")

    rows = session.execute(select(ImageRecord)).scalars().all()
    assert len(rows) == 1


def test_renamed_file_migrates_record_and_archives_old_notice(dirs, session):
    """改名后要**迁移旧记录 + 归档旧通知**，不能留下指向失效路径的孤立记录。

    用户 2026-11-18 原话：
        「既然你知道图片是一样的 就该做出处理。
          比如删除旧通知，生成新通知。」

    背景：改名后早期实现是"当成新图另开一条"，结果旧记录 #19 的
    file_path 指向已经不存在的文件，它的通知 #9 还挂在待处理列表里 ——
    用户点开只能看到一个破图，既看不到原图也没法处理。

    正确行为：
        1. 记录 id 不变（业务关联不丢），file_path / file_name 更新为新值
        2. 状态重置为 pending_ocr，会重新识别
        3. 旧的未处理通知被标记 resolved（附「文件已改名」说明）
        4. 不产生"两条记录指向同一内容"的重复
    """
    from app.models import Notification

    payload = b"\xff\xd8same-content-rename\xff\xd9"
    old_path = _write_image(dirs["fuel"] / "mmexport1777623279720.jpg", payload)
    _pretend_stable([old_path])

    record, created = watch_service.register_file(session, "fuel", old_path)
    assert created is True
    old_id = record.id
    record.status = "ocr_failed"
    session.add(Notification(
        category="fuel_time_missing", severity="warning",
        title="加油记录缺拍摄时间，未入库", message="x",
        source_type="image_record", source_id=old_id, status="pending",
    ))
    session.commit()

    # 用户改名（内容完全不变）
    renamed = dirs["fuel"] / "IMG_20260501_000000.jpg"
    old_path.rename(renamed)
    _pretend_stable([renamed])

    migrated, needs_work = watch_service.register_file(session, "fuel", renamed)

    # 1) 记录被复用并更新，而不是新建
    assert migrated.id == old_id, "应该迁移旧记录，而不是新建一条"
    assert migrated.file_name == "IMG_20260501_000000.jpg"
    assert migrated.file_path == str(renamed)
    assert migrated.status == "pending_ocr", "改名后应重新识别"

    # 2) 不能出现两条记录指向同一内容
    rows = session.execute(select(ImageRecord)).scalars().all()
    assert len(rows) == 1, f"改名产生了重复记录：{[r.file_name for r in rows]}"

    # 3) 旧通知被归档（不再是 pending）
    notices = session.execute(select(Notification)).scalars().all()
    assert len(notices) == 1
    assert notices[0].status == "resolved", "旧通知应被归档，否则用户会看到破图"
    assert notices[0].resolved_at is not None
    assert "改名" in (notices[0].resolution_note or "")

    # 4) 返回 True 表示"需要重新处理"（否则会被当成已存在而跳过）
    assert needs_work is True, "改名必须触发重新识别"


def test_same_name_moved_elsewhere_is_not_registered_twice(dirs, session):
    """同名文件换了目录（目录迁移）仍算同一张图，不重复登记、不重跑。"""
    payload = b"\xff\xd8moved\xff\xd9"
    original = _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg", payload)
    _pretend_stable([original])
    record, created = watch_service.register_file(session, "fuel", original)
    assert created is True
    record.status = "ingested"
    session.commit()

    # 挪到同级的另一个目录（模拟目录迁移），名字不变
    moved = dirs["charge"] / "IMG_20251125_112421.jpg"
    moved.write_bytes(payload)
    original.unlink()
    _pretend_stable([moved])

    same, needs_work = watch_service.register_file(session, "charge", moved)
    assert same.id == record.id
    assert needs_work is False, "同名搬家不该重新识别"
    assert same.file_path == str(moved), "路径应更新为新位置"
    assert same.status == "ingested", "状态不该被重置"

    rows = session.execute(select(ImageRecord)).scalars().all()
    assert len(rows) == 1


def test_ingested_image_is_skipped_on_later_rounds(dirs, session):
    """已入账的图不能每轮都重新处理（否则每 30 秒白跑一次 OCR）。"""
    img_path = _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg")
    _pretend_stable([img_path])

    record, created = watch_service.register_file(session, "fuel", img_path)
    assert created is True
    _make_ingested(session, record)

    outcome = watch_service.scan_directory(session, "fuel")

    # ⚠ 2026-12-12（测试修正）：旧断言是
    #     `outcome.processed == 1` + `items[0]["status"] == "skipped"`，
    #   但实际行为是 **压根没进 process_file**：
    #     discovered=1, processed=0, skipped=1, items=[]，ignored_existing=1
    #
    #   因为扫描前就用哈希查到已入库 → 直接计入 skipped，
    #   **连 OCR 都不跑**。这比「进去再跳过」更省资源，是更好的行为。
    #
    #   真正要保证的事：**不重复 OCR / 不重复入库**。
    assert outcome.discovered == 1, "应发现这张图"
    assert outcome.processed == 0, "已入库的图不应被处理"
    assert outcome.skipped == 1, "应计入跳过"
    assert outcome.written == 0, "不能重复入库"


# ---------------------------------------------------------------------------
# 目录异常通知
# ---------------------------------------------------------------------------

def test_missing_dir_creates_backend_notice(temp_env, work_dir, session):
    from app.database import session_scope

    with session_scope() as s:
        watch_settings.set_kind(s, "fuel", path=str(work_dir / "no-such-dir"), enabled=True)
        watch_settings.set_global_enabled(s, True)

    watch_service.scan_directory(session, "fuel")

    notif = session.execute(
        select(Notification).where(Notification.category == "watch_dir_problem")
    ).scalars().first()
    assert notif is not None
    assert "加油机照片" in notif.title
    assert "不存在" in notif.message


def test_dir_notice_is_not_duplicated_across_rounds(temp_env, work_dir, session):
    """每 30 秒扫一轮，目录一直坏着也不能每轮加一条通知。"""
    from app.database import session_scope

    with session_scope() as s:
        watch_settings.set_kind(s, "fuel", path=str(work_dir / "gone"), enabled=True)
        watch_settings.set_global_enabled(s, True)

    for _ in range(4):
        watch_service.scan_directory(session, "fuel")

    rows = session.execute(
        select(Notification).where(Notification.category == "watch_dir_problem")
    ).scalars().all()
    assert len(rows) == 1


def test_dir_notice_auto_resolved_when_dir_recovers(temp_env, work_dir, session):
    """目录修好后，那条告警要自动归档，不留给用户手工关。"""
    from app.database import session_scope

    target = work_dir / "later"
    with session_scope() as s:
        watch_settings.set_kind(s, "fuel", path=str(target), enabled=True)
        watch_settings.set_global_enabled(s, True)

    watch_service.scan_directory(session, "fuel")
    assert session.execute(
        select(Notification).where(Notification.status == "pending")
    ).scalars().all()

    target.mkdir()
    watch_service.scan_directory(session, "fuel")

    pending = session.execute(
        select(Notification).where(
            Notification.category == "watch_dir_problem",
            Notification.status == "pending",
        )
    ).scalars().all()
    assert pending == []

    resolved = session.execute(
        select(Notification).where(
            Notification.category == "watch_dir_problem",
            Notification.status == "resolved",
        )
    ).scalars().all()
    assert len(resolved) == 1


def test_watch_dir_notice_is_admin_only():
    """目录配错只有管理员能修，前台通知中心不该显示。"""
    from app.services import notify

    assert notify.CATEGORY_WATCH_DIR in notify.ADMIN_ONLY_CATEGORIES
    assert notify.CATEGORY_FUEL_INGEST_FAILED not in notify.ADMIN_ONLY_CATEGORIES


# ---------------------------------------------------------------------------
# 扫描编排
# ---------------------------------------------------------------------------

def test_scan_all_covers_three_kinds(dirs, session):
    # 三张图内容必须不同：内容相同会被判为「同一张图」只登记一次（这是设计要求）
    charge = _write_image(dirs["charge"] / "Screenshot_20251122_000000.jpg", b"\xff\xd8charge\xff\xd9")
    monthly = _write_image(dirs["monthly"] / "IMG_20261108_000000.jpg", b"\xff\xd8monthly\xff\xd9")
    fuel = _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg", b"\xff\xd8fuel\xff\xd9")
    _pretend_stable([charge, monthly, fuel])

    outcomes = watch_service.scan_all(session)

    assert {o.kind for o in outcomes} == {"charge", "monthly", "fuel"}
    assert sum(o.discovered for o in outcomes) == 3

    types = {
        row.file_name: row.image_type
        for row in session.execute(select(ImageRecord)).scalars().all()
    }
    assert types["Screenshot_20251122_000000.jpg"] == "charge"
    assert types["IMG_20261108_000000.jpg"] == "monthly"
    assert types["IMG_20251125_112421.jpg"] == "fuel"


def test_run_once_respects_global_switch(dirs):
    """总开关关闭时，即使线程在跑也不该处理任何目录。"""
    from app.database import session_scope

    _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg")
    with session_scope() as s:
        watch_settings.set_global_enabled(s, False)

    service = watch_service.WatchService()
    assert service.run_once() == []


def test_round_limit_prevents_flood(dirs, session, monkeypatch):
    """一次导入几百张图时，每轮只处理上限数量，别把服务卡死。"""
    monkeypatch.setattr(watch_service, "MAX_PER_ROUND", 2)
    paths = [
        _write_image(dirs["fuel"] / f"IMG_2025112{i}_102421.jpg")
        for i in range(5)
    ]
    _pretend_stable(paths)

    outcome = watch_service.scan_directory(session, "fuel", limit=2)
    assert outcome.processed == 2
    assert outcome.discovered == 2


# ---------------------------------------------------------------------------
# 恢复与状态
# ---------------------------------------------------------------------------

def test_status_reports_three_dirs(dirs, session):
    data = watch_service.status(session)
    assert data["enabled"] is True
    assert data["interval_seconds"] == watch_service.DEFAULT_INTERVAL
    assert len(data["items"]) == 3
    kinds = {item["kind"] for item in data["items"]}
    assert kinds == {"charge", "monthly", "fuel"}
    for item in data["items"]:
        assert item["ok"] is True, item


def test_interval_is_clamped(session):
    assert watch_service.set_interval(session, 1) == watch_service.MIN_INTERVAL
    assert watch_service.set_interval(session, 999999) == watch_service.MAX_INTERVAL
    assert watch_service.set_interval(session, 60) == 60


def test_pending_records_survive_restart(dirs, session):
    """容器重启后能恢复：状态全在 image_records，不靠内存队列。

    这里不假设具体的 status 取值：装了 OCR 时假图片会走到 `ocr_failed`，
    没装时停在 `pending_ocr`，两种都是"还没完成"的合法状态。
    要验的是**这条记录和它的状态确实落在库里**，重启后还能读到。
    """
    img_path = _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg")
    _pretend_stable([img_path])

    watch_service.scan_directory(session, "fuel")
    assert watch_service.get_service() is not None
    scanned = session.execute(
        select(ImageRecord).where(ImageRecord.file_name == "IMG_20251125_112421.jpg")
    ).scalars().first()
    assert scanned is not None, "扫描后没有登记图片记录"
    assert scanned.status not in (None, "ingested"), f"状态异常：{scanned.status}"

    # 模拟重启：全新会话（等价于进程重起后重新连库）
    from app.database import get_session_factory

    fresh = get_session_factory()()
    try:
        again = fresh.execute(
            select(ImageRecord).where(ImageRecord.image_type == "fuel")
        ).scalars().all()
        assert len(again) == 1
        # 状态也必须在库里（不是只存在内存变量里）
        assert again[0].status == scanned.status
    finally:
        fresh.close()


# ---------------------------------------------------------------------------
# 通知风暴 / 并发：两个真实踩过的问题
# ---------------------------------------------------------------------------

def test_image_waiting_for_review_is_not_reprocessed(dirs, session):
    """已转人工的图不能每轮都重跑 —— 否则每 30 秒刷一条通知。

    实测踩过：7 张图跑两轮就变成 14 条「入库失败」通知，
    跑一整晚会刷出上千条，通知中心直接不可用。
    """
    img_path = _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg")
    _pretend_stable([img_path])

    record, _ = watch_service.register_file(session, "fuel", img_path)
    from app.models import Notification

    # 模拟「上一轮已判过：转人工」
    session.add(Notification(
        category="fuel_ingest_failed", severity="error",
        title="加油记录入库失败", message="读不全",
        source_type="image_record", source_id=record.id, status="pending",
    ))
    session.commit()

    first = watch_service.scan_directory(session, "fuel")
    second = watch_service.scan_directory(session, "fuel")

    # ⚠ 2026-12-12（测试修正）：
    #
    #   旧断言要求这张图出现在 `outcome.items` 里（status=waiting_review）。
    #   但 2026-11-26 修过一个真实 bug：这类图**应该在扫描前就被跳过**。
    #
    #   原因（watch_service.scan_directory 注释写得很清楚）：
    #     它们若进了 process_file → 返回 waiting_review，
    #     但那时 `outcome.processed` 已经 +1 了。
    #     于是每轮「处理 8 张」全被这些老面孔占满，
    #     排在后面的新图永远轮不到 —— 实测 15 张新图两轮后只动了 8 张。
    #
    #   所以现在它们在扫描阶段就 `continue`，
    #   **不计入 processed、也不进 items**（只计 skipped）。
    #
    #   真正要保证的事：**不重复 OCR、不重复发通知。**
    # 第一轮：还没跑过，`_pending_review_filenames()` 当时看不到这张图→
    #   会真进 process_file，返回 waiting_review（processed=1）。
    #   这是正常的：第一次判定就是在这里发生的。
    assert first.processed == 1, "首轮应处理一次（在此判定转人工）"
    assert first.items and first.items[0]["status"] == "waiting_review", (
        f"首轮应标记为 waiting_review，实际 {first.items}"
    )

    # 第二轮：通知已存在 → `pending_names` 命中 → 扫描前就跳过，
    #   **不占用处理配额**、不重跑 OCR、不重发通知。
    assert second.processed == 0, (
        f"第二轮不该再处理（会占用配额、刷通知），实际 {second.processed}"
    )
    assert second.skipped >= 1, "第二轮应计入跳过"

    rows = session.execute(
        select(Notification).where(Notification.source_id == record.id)
    ).scalars().all()
    assert len(rows) == 1, f"通知被重复生成了：{len(rows)} 条"


def test_resolved_issue_allows_reprocessing(dirs, session):
    """人工处理掉通知之后，自动重试要恢复（不能永久卡住）。"""
    from app.models import Notification

    img_path = _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg")
    _pretend_stable([img_path])
    record, _ = watch_service.register_file(session, "fuel", img_path)

    notif = Notification(
        category="fuel_ingest_failed", severity="error",
        title="加油记录入库失败", message="读不全",
        source_type="image_record", source_id=record.id, status="pending",
    )
    session.add(notif)
    session.commit()
    assert watch_service.pending_issue(session, record.id) is not None

    notif.status = "resolved"
    session.commit()
    assert watch_service.pending_issue(session, record.id) is None


def test_concurrent_scan_is_refused(dirs):
    """后台线程和「立即扫描」不能同时跑（否则同一张图生成两条通知）。"""
    service = watch_service.WatchService()
    # 手动占住扫描锁，模拟「后台线程正在跑」
    assert service._run_lock.acquire(blocking=False)
    try:
        assert service.run_once() == []
        assert "还没结束" in (service.last_error or "")
    finally:
        service._run_lock.release()


def test_retry_bypasses_waiting_guard(dirs, session):
    """强制重跑要能绕过「等人工」拦截（换识别引擎后靠它把存量照片捞回来）。"""
    from app.models import Notification

    img_path = _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg")
    _pretend_stable([img_path])
    record, _ = watch_service.register_file(session, "fuel", img_path)
    session.add(Notification(
        category="fuel_ingest_failed", severity="error",
        title="加油记录入库失败", message="读不全",
        source_type="image_record", source_id=record.id, status="pending",
    ))
    session.commit()

    # 普通扫描：被拦
    outcome = watch_service.scan_directory(session, "fuel")
    assert outcome.items[0]["status"] == "waiting_review"

    # 强制重跑：真的跑了一遍（本机无 OCR 引擎，结果是 ocr_failed 一类，不是 waiting_review）
    result = watch_service.retry_file(session, record)
    assert result["status"] != "waiting_review"


def test_retry_waiting_batch(dirs, session):
    from app.models import Notification

    for name in ("IMG_20251125_112421.jpg", "IMG_20251202_000000.jpg"):
        path = _write_image(dirs["fuel"] / name, name.encode())
        record, _ = watch_service.register_file(session, "fuel", path)
        session.add(Notification(
            category="fuel_ingest_failed", severity="error",
            title="加油记录入库失败", message="读不全",
            source_type="image_record", source_id=record.id, status="pending",
        ))
    session.commit()

    result = watch_service.retry_waiting("fuel")
    # 现在「重跑」会先扫一遍目录，所以 processed 可能多于 2（含扫描发现的）
    assert result["processed"] >= 2
    retried_names = {r["file_name"] for r in (result.get("retried") or [])}
    assert "IMG_20251125_112421.jpg" in retried_names
    assert "IMG_20251202_000000.jpg" in retried_names
    assert result["message"]


def test_already_ingested_skip_leaves_notification(dirs, session):
    """「此前已入库 → 跳过」必须留痕（用户 2026-11-19）。

    用户原话：「不能因为哈希相同就跳过 完全让用户什么都不知道」。

    场景 A（他的实际遭遇）：
        加油机照片改名后点「重跑」，这张图此前已入库 → `process_file` 直接
        skipped → 「OCR 异常管理」里什么都没有 → 他以为操作失败了。

    现在要求：写一条 ignored 通知，说明匹配到哪条记录、以及
    "改名不会改变已入库记录"。
    """
    from app.models import Notification

    img = _write_image(dirs["fuel"] / "IMG_20260201_000000.jpg", b"\xff\xd8ingested\xff\xd9")
    _pretend_stable([img])

    record, created = watch_service.register_file(session, "fuel", img)
    assert created is True
    _make_ingested(session, record)

    before = len(session.execute(select(Notification)).scalars().all())

    outcome = watch_service.process_file(session, "fuel", img)
    assert outcome["status"] == "skipped"

    notices = session.execute(select(Notification)).scalars().all()
    assert len(notices) > before, "跳过时必须留痕，否则用户什么都不知道"

    note = notices[-1]
    assert note.status == "ignored", "不需要处理，不该占待处理列表"
    assert "改文件名" in (note.message or ""), (
        "要明确告诉用户：改文件名不会改变已入库记录"
    )


def test_already_ingested_skip_is_idempotent(dirs, session):
    """重复跳过不刷屏：同一张图只留一条痕。"""
    from app.models import Notification

    img = _write_image(dirs["fuel"] / "IMG_20260202_000000.jpg", b"\xff\xd8idem\xff\xd9")
    _pretend_stable([img])

    record, _ = watch_service.register_file(session, "fuel", img)
    _make_ingested(session, record)

    for _ in range(3):
        watch_service.process_file(session, "fuel", img)

    notices = session.execute(
        select(Notification).where(Notification.source_id == record.id)
    ).scalars().all()
    assert len(notices) == 1, f"跳过了 3 次却留了 {len(notices)} 条痕，会刷屏"


def test_retry_waiting_scans_directory_for_renamed_files(dirs, session):
    """「重跑」必须同时扫描目录，才能发现用户改名后的文件。

    用户 2026-11-19：
        「我把加油机照片 缺拍摄时间的文件改了名字，点击重跑
          提示 没有等待人工处理的图片。OCR异常管理也没有任何通知。」

    原缺陷：`retry_waiting` 只查「有 pending 通知的图」，
    而改名后旧通知已归档、新文件还没登记 —— 两头都查不到，
    于是用户的改名操作**完全没效果**。

    改名是加油机照片修正时间的唯一自动手段（时间只能来自 EXIF 或
    IMG_ 格式文件名），所以「重跑」必须带一遍目录扫描。
    """
    payload = b"\xff\xd8rename-retry\xff\xd9"
    old = _write_image(dirs["fuel"] / "mmexport1777623279720.jpg", payload)
    _pretend_stable([old])
    record, _ = watch_service.register_file(session, "fuel", old)
    record.status = "ocr_failed"
    session.commit()

    # 用户改名（内容不变）
    renamed = dirs["fuel"] / "IMG_20260501_000001.jpg"
    old.rename(renamed)
    _pretend_stable([renamed])
    watch_service._seen_unstable.clear()

    # 没有 pending 通知的情况下调用「重跑」
    result = watch_service.retry_waiting("fuel")

    # 必须靠扫描发现这张改名后的图
    assert result["processed"] >= 1, (
        f"重跑没有扫描目录，改名被完全忽略：{result.get('message')}"
    )
    names = {item.get("file") for item in (result.get("items") or [])}
    assert "IMG_20260501_000001.jpg" in names, (
        f"改名后的文件没被扫到：{names}"
    )


def test_retry_waiting_ignores_other_kinds(dirs, session):
    from app.models import Notification

    fuel_path = _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg", b"fuel")
    fuel_record, _ = watch_service.register_file(session, "fuel", fuel_path)
    charge_path = _write_image(dirs["charge"] / "Screenshot_20251122_000000.jpg", b"charge")
    charge_record, _ = watch_service.register_file(session, "charge", charge_path)
    for record in (fuel_record, charge_record):
        session.add(Notification(
            category="fuel_ingest_failed", severity="error",
            title="x", message="y",
            source_type="image_record", source_id=record.id, status="pending",
        ))
    session.commit()

    result = watch_service.retry_waiting("fuel")
    ids = {item["image_id"] for item in result["items"]}
    assert fuel_record.id in ids
    assert charge_record.id not in ids


# ---------------------------------------------------------------------------
# 忽略已存在文件（用户 2026-11-17 要求，默认开启）
# ---------------------------------------------------------------------------

def test_skip_existing_defaults_to_on(temp_env):
    """默认必须是「开」——用户明确要求。"""
    from app.database import session_scope

    with session_scope() as s:
        assert watch_settings.get_skip_existing(s) is True


def test_skip_existing_can_be_turned_off(temp_env):
    from app.database import session_scope

    with session_scope() as s:
        watch_settings.set_skip_existing(s, False)
    with session_scope() as s:
        assert watch_settings.get_skip_existing(s) is False
    with session_scope() as s:
        watch_settings.set_skip_existing(s, True)
    with session_scope() as s:
        assert watch_settings.get_skip_existing(s) is True


def test_first_scan_ignores_existing_files(dirs, session):
    """首次扫描：目录里已存在的文件应被忽略，只记录清单。

    这是核心行为：把一个存了历史图的目录接进监控，
    不能把历史图全灌进通知中心。
    """
    # 打开开关（dirs 夹具默认关着，方便其它用例）
    watch_settings.set_skip_existing(session, True)
    session.commit()

    for name in ("old1.jpg", "old2.jpg", "old3.jpg"):
        _write_image(dirs["fuel"] / name, name.encode())
    _pretend_stable(list(dirs["fuel"].glob("*.jpg")))

    outcome = watch_service.scan_directory(session, "fuel")

    assert outcome.baseline_created is not None, "首次扫描应记录现有文件清单"
    assert outcome.ignored_existing == 3, f"应忽略 3 个已存在文件，实际 {outcome.ignored_existing}"
    assert outcome.processed == 0, "不该处理任何已存在文件"
    assert session.execute(select(ImageRecord)).scalars().all() == []


def test_new_file_after_snapshot_is_processed(dirs, session):
    """记录清单之后新进来的文件要正常处理。"""
    watch_settings.set_skip_existing(session, True)
    session.commit()

    old_path = _write_image(dirs["fuel"] / "old.jpg", b"old")
    _pretend_stable([old_path])

    first = watch_service.scan_directory(session, "fuel")
    assert first.baseline_created is not None
    assert first.ignored_existing == 1

    # 之后放进来的新文件（文件名不在清单里）
    new_path = _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg", b"new")
    _pretend_stable([new_path])

    second = watch_service.scan_directory(session, "fuel")
    assert second.ignored_existing == 1, "旧文件应继续被忽略"
    assert second.processed == 1, "新文件要被处理"
    names = {
        row.file_name for row in session.execute(select(ImageRecord)).scalars().all()
    }
    assert "IMG_20251125_112421.jpg" in names
    assert "old.jpg" not in names


def test_snapshot_persists_across_scans(dirs, session):
    """清单必须持久化：不能每轮都重建（否则每轮都会"吃掉"当前所有文件）。"""
    watch_settings.set_skip_existing(session, True)
    session.commit()

    path = _write_image(dirs["fuel"] / "old.jpg", b"old")
    _pretend_stable([path])

    first = watch_service.scan_directory(session, "fuel")
    assert first.baseline_created is not None

    second = watch_service.scan_directory(session, "fuel")
    assert second.baseline_created is None, "第二轮不该再建清单"
    assert watch_settings.get_seen(session, "fuel") is not None


def test_old_mtime_file_still_processed_when_not_in_snapshot(dirs, session):
    """mtime 很旧、但文件名不在清单里 → 仍要处理。

    这是改用文件名清单的**核心理由**：SMB / Immich 拷进来的文件
    可能保留几年前的 mtime，按时间判断会永远跳过它们。
    """
    import os
    import time as _time

    watch_settings.set_skip_existing(session, True)
    session.commit()

    # 先用一个文件建立清单
    first_path = _write_image(dirs["fuel"] / "first.jpg", b"first")
    _pretend_stable([first_path])
    watch_service.scan_directory(session, "fuel")

    # 再放一个 mtime 是 3 年前的"新"文件
    old_mtime = _time.time() - 3 * 365 * 86400
    new_path = _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg", b"ancient-mtime")
    os.utime(new_path, (old_mtime, old_mtime))
    _pretend_stable([new_path])

    outcome = watch_service.scan_directory(session, "fuel")
    assert outcome.processed == 1, "不在清单里的文件必须处理，不能因 mtime 旧而跳过"
    names = {
        row.file_name for row in session.execute(select(ImageRecord)).scalars().all()
    }
    assert "IMG_20251125_112421.jpg" in names


def test_skip_existing_off_processes_everything(dirs, session):
    """关掉开关后：目录里有什么就处理什么（含旧文件）。"""
    watch_settings.set_skip_existing(session, False)
    session.commit()

    path = _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg", b"old")
    _pretend_stable([path])

    outcome = watch_service.scan_directory(session, "fuel")
    assert outcome.baseline_created is None, "关掉后不该记录清单"
    assert outcome.ignored_existing == 0
    assert outcome.processed == 1


def test_processed_files_are_added_to_snapshot(dirs, session):
    """处理过的文件要补进清单，避免以后开关往返时重复处理。"""
    watch_settings.set_skip_existing(session, True)
    session.commit()

    path = _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg", b"x")
    _pretend_stable([path])
    watch_service.scan_directory(session, "fuel")  # 第一轮：进清单

    seen = watch_settings.get_seen(session, "fuel")
    assert seen is not None
    assert "IMG_20251125_112421.jpg" in seen["files"]


def test_clear_snapshot_brings_old_files_back(dirs, session):
    """清除清单后，目录里已有的文件会重新被当成新文件处理。"""
    watch_settings.set_skip_existing(session, True)
    session.commit()

    path = _write_image(dirs["fuel"] / "IMG_20251125_112421.jpg", b"old")
    _pretend_stable([path])

    first = watch_service.scan_directory(session, "fuel")
    assert first.ignored_existing == 1

    watch_settings.clear_baseline(session, "fuel")
    session.commit()
    assert watch_settings.get_seen(session, "fuel") is None

    second = watch_service.scan_directory(session, "fuel")
    # 清单被清掉 → 重建并把这一个文件记进去（本轮仍算"已存在"）
    assert second.baseline_created is not None
    # 再清一次并关掉开关，才能真的处理它 —— 这是"重新处理历史"的正确姿势
    watch_settings.clear_baseline(session, "fuel")
    watch_settings.set_skip_existing(session, False)
    session.commit()
    third = watch_service.scan_directory(session, "fuel")
    assert third.processed == 1


def test_read_settings_exposes_skip_existing(temp_env):
    from app.database import session_scope

    from app.services import watch_settings as ws

    with session_scope() as s:
        data = ws.read_settings(s)
        assert "skip_existing" in data
        for item in data["items"]:
            assert "baseline" in item
            assert "seen_count" in item

# ---------------------------------------------------------------------------
# 2026-11-26 修的兩個 bug（回歸測試）
# ---------------------------------------------------------------------------

def test_stable_cache_survives_new_process(dirs, session):
    """静置缓存必须**跨进程**有效（2026-11-26 修 bug）。

    修复前 `_seen_unstable` 是纯进程内字典，每次 `docker exec` 都是新进程
    → 缓存空 → 永远停在"第一轮" → 手动扫描一张图都处理不了。
    实测：15 张图连扫两轮，processed 一直是 0。

    修复后缓存落库（`app_settings.watch.stable.*`），清掉内存再判断
    应该能读到上次的 size + 时刻。
    """
    import time as _t

    path = _write_image(dirs["fuel"] / "IMG_20261126_000000.jpg", b"\xff\xd8stable\xff\xd9")

    # 第一轮：登记 size（判未稳定）
    assert watch_service._is_stable(path, db=session) is False

    # 模拟"进程重启"：只清内存缓存，库里的记录必须还在
    watch_service._seen_unstable.clear()

    # 把库里那条记录的时刻改到 21 秒前，模拟"隔了一段时间再扫"
    from app.services import settings_store

    key = watch_service.STABLE_CACHE_KEY_PREFIX + str(path)
    size = path.stat().st_size
    old = _t.time() - watch_service.STABLE_SECONDS - 1
    settings_store.set(session, key, f"{size}|{old:.3f}")
    session.commit()

    # 新"进程"应能读到并判稳定
    assert watch_service._is_stable(path, db=session) is True, (
        "清掉内存缓存后仍应能判稳定 —— 否则手动扫描永远处理不了任何文件"
    )


def test_pending_review_does_not_consume_quota(dirs, session):
    """等人工确认的图不能占用每轮处理配额（2026-11-26 修 bug）。

    修复前：`pending_review` 的图每轮都会被重新走一遍 process_file
    （返回 waiting_review），但那时 outcome.processed 已经 +1，
    于是「每轮 8 张」全被这些老面孔占满，后面的新图永远轮不到。

    构造：12 张图，前 8 张标 pending_review。
    期望：第二轮静置够了之后 processed 恰好 = 4（剩下 4 张），
          而不是 8（全是待审核的）。
    """
    names = []
    for i in range(12):
        n = "REG_%02d.jpg" % i
        _write_image(dirs["charge"] / n, b"\xff\xd8" + ("r%d" % i).encode() * 20 + b"\xff\xd9")
        names.append(n)

    # 前 8 张登记成 pending_review
    for n in names[:8]:
        rec = ImageRecord()
        rec.file_name = n
        rec.file_hash = "quota_" + n
        rec.file_size = (dirs["charge"] / n).stat().st_size
        rec.image_type = "charge"
        rec.status = "pending_review"
        rec.source_dir = str(dirs["charge"])
        session.add(rec)
    session.commit()

    # 确认辅助函数认得这 8 张
    pending = watch_service._pending_review_filenames(session, "charge")
    assert len(pending) == 8, f"应识别出 8 张待审核，实际 {len(pending)}"

    # 让 12 张都"已静置"
    _pretend_stable([dirs["charge"] / n for n in names])

    outcome = watch_service.scan_directory(session, "charge")

    # 关键断言：处理配额只被 4 张新图占用
    assert outcome.processed == 4, (
        f"pending_review 占用了处理配额：processed={outcome.processed}，"
        f"应为 4（12 张 - 8 张待审核）"
    )
    assert outcome.skipped == 12
