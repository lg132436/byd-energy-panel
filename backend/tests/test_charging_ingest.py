"""充电订单入库服务测试。

覆盖任务书 9.3（入库事务）与用户 2026-11-14 的入库规则：
  * 核心三字段齐全才入库，0 值算缺失
  * 缺失写「充电订单入库失败」通知，不写业务表
  * 疑似重复转人工，不写业务表
  * 幂等：重复调用不重复插入
  * 入库成功不发补全通知
"""

from datetime import date, datetime

import pytest
from sqlalchemy import select

from app.models import ChargingOrder, ImageRecord
from app.services import charging_ingest
from app.services.charging_ingest_rules import check_ingestable


# 真实 E充电APP OCR 文本（含三个核心字段）
ECHARGE_TEXT = """11:14
订单已完成
充电信息
合成示例市测试区湿地公园停车..>
国网桩|扫码充电|直流桩
2026年08月24日
·45分钟5秒··
2026年08月24日
起
00:21:11
用时
01:06:16
充电电量
28.606度
订单编号
42407212167670349226
D
082430387630
桩编号
4240721216767034
费用信息
电费
￥11.98
服务费
￥11.44
活动抵扣
￥-4.57
实际支付￥18.85"""

# 缺「实际支付」→ 解析不出 total_amount → 应被拒绝
ECHARGE_MISSING_AMOUNT = ECHARGE_TEXT.replace("实际支付￥18.85", "实际支付")

# 缺电费/服务费/实付，但有「实际支付」以外的金额来源也不成立，
# 这里直接把电量去掉，测「缺电量」
ECHARGE_MISSING_KWH = ECHARGE_TEXT.replace("充电电量\n28.606度", "充电电量")

# 石化易电文本
SHIHUA_TEXT = """订单编号
2511213634903818丨复制
26.91元
已支付
正常结算
费用信息
个人账户
订单总额
26.91元
电费
18.04元
服务费
8.87元
26.91元
实付金额
支付方式
微信小程序
充电信息
11月21日
10:50起
54分钟
11:44止
SOC 27%
SOC 100%
合计充电电量
27.7477度kWh
充电场站
辛申亥午丑戌癸寅充电站
电桩编号
4601614725018578丨复制"""


def _make_image(session, file_name="test.jpg", text=ECHARGE_TEXT, status="ocr_done"):
    """建一张图片记录 + 可选的 OCR 结果。"""
    img = ImageRecord(
        file_path=f"originals/{file_name}",
        file_name=file_name,
        file_hash=f"hash-{file_name}",
        file_size=1234,
        image_type="charge",
        source_dir="test",
        status=status,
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
# 解析器选择（2026-11-30 已随 1.0 移除）
# ---------------------------------------------------------------------------
#
# 这里原来测 `choose_parser` / `parse_by_content`：
#   · 内容签名 → 专用解析器（PARSER_SIGNATURES）
#   · 识别规则名 → 专用解析器（RULE_PARSERS）
# 两套机制都已删除。现在解析统一走 `ocr_pipeline.run_pipeline()`，
# 由 `test_ingest_pure_2_0.py` 守着「不许退回旧路径」。

# ---------------------------------------------------------------------------
# 正常入库
# ---------------------------------------------------------------------------

def test_ingest_echarge_success(session):
    img = _make_image(session, "e1.jpg", ECHARGE_TEXT)
    res = charging_ingest.ingest_image(session, img.id)

    assert res.status == charging_ingest.WRITTEN
    assert res.ok is True
    assert res.record_id is not None
    # ⚠ 2026-11-27 切换纯 2.0 流程后，`parser` 记录的是**解析后端**：
    #   `local`（通用解析器）或 `ai`（AI 解析）。
    #   原来是 `echarge`（专用解析器名），那套机制已停用。
    assert res.parser in ("local", "ai")

    order = session.get(ChargingOrder, res.record_id)
    assert order is not None
    # charge_date 列类型是 DateTime，存入 date 会变成当天 00:00 的 datetime
    assert order.charge_date.date() == date(2026, 8, 24)
    assert order.total_amount == 18.85
    assert order.energy_kwh == 28.606
    assert order.unit_price == pytest.approx(18.85 / 28.606, rel=1e-4)

    # 2026-11-22：processing_tasks 已移除，「入到哪条」改由订单表的 image_hash 表达
    order = session.get(ChargingOrder, res.record_id)
    assert order is not None
    assert order.image_hash == img.file_hash
    session.refresh(img)
    assert img.status == "ingested"


def test_ingest_shihua_with_reference_date_success(session):
    """石化易电截图只有「11月21日」没有年份。

    年份来源优先级（用户 2026-11-17 修订）：
        订单号 → EXIF → 文件名 → 都没有则拒绝入库

    SHIHUA_TEXT 的订单号 `2511213634903818` 前 6 位是 `251121`，
    能解出 2025-11-21，所以**情况 A 现在也能入库**（以前只认 EXIF/文件名，
    会判「缺 charge_date」拒绝）。这是「订单号优先」这条新规则的直接体现。

    真正无法确定年份的情况见
    `tests/test_image_dates.py::test_shihua_no_year_no_any_source_rejected_with_hint`。
    """
    # 情况 A：没有 EXIF / 文件名日期，但订单号能解出年份 → 可入库，日期来自订单号
    img_a = _make_image(session, "s1a.jpg", SHIHUA_TEXT)
    res_a = charging_ingest.ingest_image(session, img_a.id)
    assert res_a.status == charging_ingest.WRITTEN
    order_a = session.get(ChargingOrder, res_a.record_id)
    assert order_a.charge_date.date() == date(2025, 11, 21)
    assert any("order_no" in w for w in res_a.warnings)

    # 情况 B：同一订单号再次入库 → 业务去重拦下（预期行为，M-26/去重规则）
    img_b = _make_image(session, "s1b.jpg", SHIHUA_TEXT)
    img_b.captured_at = datetime(2025, 11, 21, 12, 0)
    session.flush()

    res_b = charging_ingest.ingest_image(session, img_b.id)
    assert res_b.status == charging_ingest.REJECTED_DUPLICATE
    assert res_b.record_id is None

    # 业务表里只有 1 条（没有因为重复入库多写一行）
    same = [
        o for o in session.execute(select(ChargingOrder)).scalars().all()
        if o.total_amount == 26.91
    ]
    assert len(same) == 1
    assert same[0].energy_kwh == 27.7477
    assert same[0].duration_minutes == pytest.approx(54.0)


def test_ingest_no_backfill_notice(session):
    """入库成功后不应产生任何「字段待补全」通知。"""
    from app.models import Notification

    img = _make_image(session, "e2.jpg", ECHARGE_TEXT)
    res = charging_ingest.ingest_image(session, img.id)
    assert res.status == charging_ingest.WRITTEN

    notifs = session.execute(select(Notification)).scalars().all()
    assert not any(n.category == "charge_field_backfill" for n in notifs)
    assert not any(n.category == "charge_ingest_failed" for n in notifs)


# ---------------------------------------------------------------------------
# 幂等
# ---------------------------------------------------------------------------

def test_ingest_twice_is_idempotent(session):
    img = _make_image(session, "e3.jpg", ECHARGE_TEXT)
    first = charging_ingest.ingest_image(session, img.id)
    assert first.status == charging_ingest.WRITTEN

    second = charging_ingest.ingest_image(session, img.id)
    assert second.status == charging_ingest.ALREADY_DONE
    assert second.record_id == first.record_id

    count = session.execute(
        select(ChargingOrder).where(ChargingOrder.order_no == first.record_id)
    ).scalars().all()
    # 总数应该只多一条
    total = session.execute(select(ChargingOrder)).scalars().all()
    assert len([o for o in total if o.total_amount == 18.85]) == 1


# ---------------------------------------------------------------------------
# 核心字段缺失 → 拒绝 + 通知
# ---------------------------------------------------------------------------

def test_ingest_missing_energy_rejected(session):
    from app.models import Notification

    img = _make_image(session, "e4.jpg", ECHARGE_MISSING_KWH)
    before = len(session.execute(select(ChargingOrder)).scalars().all())

    res = charging_ingest.ingest_image(session, img.id)
    assert res.status == charging_ingest.REJECTED_CORE
    assert res.ok is False
    assert res.check["ready"] is False
    assert "energy_kwh" in res.check["missing_core_keys"]

    after = len(session.execute(select(ChargingOrder)).scalars().all())
    assert after == before, "拒绝入库时不得写入业务表"

    # 通知内容
    notif = session.execute(
        select(Notification).where(Notification.category == "charge_ingest_failed")
    ).scalars().first()
    assert notif is not None
    assert notif.title == "充电订单入库失败"
    assert "energy_kwh（充电电量）" in notif.message
    assert "发现新充电订单图片" in notif.message


def test_ingest_zero_amount_rejected(session):
    """total_amount=0 应被当作缺失。"""
    from app.models import Notification

    # 把实际支付改成 0
    text = ECHARGE_TEXT.replace("实际支付￥18.85", "实际支付￥0")
    img = _make_image(session, "e5.jpg", text)

    res = charging_ingest.ingest_image(session, img.id)
    assert res.status == charging_ingest.REJECTED_CORE
    assert "total_amount" in res.check["missing_core_keys"]


def test_ingest_no_ocr_text_rejected(session):
    img = _make_image(session, "e6.jpg", None, status="ocr_done")
    res = charging_ingest.ingest_image(session, img.id)
    assert res.status == charging_ingest.REJECTED_PARSE
    assert "没有 OCR 文本" in res.message


def test_ingest_unknown_layout_rejected(session):
    """完全无关的文本：抽不到核心三字段 → 入库失败 + 通知（M-26）。

    行为变更说明（用户 2026-11-17 补全解析器之后）：
        改前：未知版式直接判 `rejected_parse`（「内容特征不匹配任何已知版式」）。
        改后：通用解析器会试一遍，但因为文本里没有任何可识别字段，
              最终结局是 `rejected_core`（缺核心三字段）—— **终态仍是拒绝入库 + 发通知**，
              不会写业务表。这里断言的是「拒绝 + 通知」这个业务结果，
              不再绑死具体 status（`rejected_parse` 还是 `rejected_core`）。
    """
    from app.models import Notification

    img = _make_image(session, "e7.jpg", "完全无关的文本内容\n没有任何特征")
    res = charging_ingest.ingest_image(session, img.id)

    assert res.ok is False, "不得入库"
    assert res.status in (
        charging_ingest.REJECTED_PARSE, charging_ingest.REJECTED_CORE,
    ), f"应拒绝入库，实际 {res.status}"
    assert res.notification_id is not None, "必须发通知"

    notif = session.get(Notification, res.notification_id)
    assert notif is not None
    assert notif.category == "charge_ingest_failed"
    assert notif.severity == "error"

    # 业务表不得被写入
    assert session.execute(select(ChargingOrder)).scalars().all() == []


# ---------------------------------------------------------------------------
# 去重
# ---------------------------------------------------------------------------

def test_ingest_duplicate_order_no_rejected(session):
    """同一订单号第二次入库 → 疑似重复，不写业务表。"""
    from app.models import Notification

    img1 = _make_image(session, "d1.jpg", ECHARGE_TEXT)
    r1 = charging_ingest.ingest_image(session, img1.id)
    assert r1.status == charging_ingest.WRITTEN

    # 关键：第二次必须是**另一张图**（不同 image_id），但内容相同
    img2 = _make_image(session, "d2.jpg", ECHARGE_TEXT)
    assert img2.id != img1.id
    r2 = charging_ingest.ingest_image(session, img2.id)

    assert r2.status == charging_ingest.REJECTED_DUPLICATE, (
        f"应为疑似重复，实际 {r2.status}；"
        f"dedup={r2.dedup and r2.dedup.get('verdict')}；message={r2.message}"
    )
    assert r2.dedup["verdict"] in ("confirmed_duplicate", "suspect_duplicate")
    assert r2.record_id is None

    # 只有一条业务记录
    same = [
        o for o in session.execute(select(ChargingOrder)).scalars().all()
        if o.total_amount == 18.85
    ]
    assert len(same) == 1

    notif = session.execute(
        select(Notification).where(Notification.category == "charge_duplicate")
    ).scalars().first()
    assert notif is not None
    assert "疑似重复" in notif.title


def test_ingest_allow_duplicate_override(session):
    """显式 allow_duplicate=True 时允许写入。"""
    img1 = _make_image(session, "d3.jpg", ECHARGE_TEXT)
    charging_ingest.ingest_image(session, img1.id)

    img2 = _make_image(session, "d4.jpg", ECHARGE_TEXT)
    r2 = charging_ingest.ingest_image(session, img2.id, allow_duplicate=True)
    assert r2.status == charging_ingest.WRITTEN


def test_ingest_duplicate_wins_over_missing_core_field(session):
    """订单号已存在时，即使缺核心字段也先报「疑似重复」。

    用户 2026-12-16：OCR 异常 56/66/78/83/92 对应的订单其实库里都有，
    但因为解析缺字段/验证失败，流程先停在前面，从未走到去重。
    现在去重提前到核心字段校验之前。
    """
    from app.models import Notification

    img1 = _make_image(session, "dup1.jpg", ECHARGE_TEXT)
    r1 = charging_ingest.ingest_image(session, img1.id)
    assert r1.status == charging_ingest.WRITTEN

    # 订单号相同，但去掉电量 → 缺核心字段
    img2 = _make_image(session, "dup2.jpg", ECHARGE_MISSING_KWH)
    r2 = charging_ingest.ingest_image(session, img2.id)
    assert r2.status == charging_ingest.REJECTED_DUPLICATE, (
        f"应优先报重复，实际 {r2.status}：{r2.message}"
    )
    notif = session.get(Notification, r2.notification_id)
    assert notif is not None
    assert notif.category == "charge_duplicate"


# ---------------------------------------------------------------------------
# 图片不存在
# ---------------------------------------------------------------------------

def test_ingest_missing_image_returns_error(session):
    res = charging_ingest.ingest_image(session, 999999)
    assert res.status == charging_ingest.ERROR
    assert "不存在" in res.message
