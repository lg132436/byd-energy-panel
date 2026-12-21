"""OCR 异常详情「所有编辑框全空白」+ 验证提示要带中文名（2026-12-08 用户报）。

用户原话：
    「充电订单解析 · 试跑（不写库） 是可以读取一些信息的，
      但是在 OCR 异常管理 ID27 点处理后任何信息都没填入。所有编辑框全空白。」
    「本地验证 未通过 提示：核心字段「charge_date」缺失或为 0，按规则不可入库，
      把说明修改为带字段中文名的，比如：核心字段「日期（charge_date）」…」

## 问题 1：处理页全空白，但试跑页有值

**根因**：`get_ocr_issue()` 里调的是 **1.0 已删除的函数**：

    pick = charging_ingest.choose_parser(ocr_text)   ← 属性不存在

每次执行必抛 `AttributeError`，被下面这句吞掉：

    except Exception:
        parsed = {}

于是详情接口**永远**返回 `parsed = {}` → 前端所有编辑框空白。

而「试跑」走的是 `ocr_pipeline`（另一条代码路径），所以它能解出字段。
这就是「试跑有值、处理页全空」这种怪现象的来源。

**修复**：改用 2.0 唯一的分词路径 `parse_generic_order`，
并给 except 加日志（这个静默吞异常掩盖了整整一个版本）。

## 问题 2：验证提示只有英文字段名

**修复**：`FIELD_LABELS_ZH` + `field_with_label()`，
把 `charge_date` 渲染成 `日期（charge_date）`，
对照关系与「充电订单详情」弹窗完全一致（用户明确要求）。

## 附带发现：畅逸慧充版式的日期识别

ID27 的原文是这样：

    12-06              ← 只有月日
    20:41:33           ← 时刻在下一行
    21:06:09
    35 / 82 %          ← SOC
    开始 / 结束         ← 标签在值的**后面**

原来 `_md_and_time_in_line` 要求同一行有「月日+时刻」，
这种分行写法认不出 → `charge_date=None` → 核心字段缺失 → 入库失败。
新增 `_md_only_in_line()` + 策略 1c 处理这种版式。
"""

from __future__ import annotations

from datetime import date

import pytest

from app.services import ocr_validation
from app.services.generic_charging_parser import (
    _md_only_in_line,
    parse_generic_order,
)


# ---------------------------------------------------------------------------
# 1. 验证提示必须带中文名（用户明确要求）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name,want", [
    ("charge_date", "日期（charge_date）"),
    ("total_amount", "订单总额（total_amount）"),
    ("energy_kwh", "充电电量（energy_kwh）"),
    ("duration_minutes", "充电时长（duration_minutes）"),
    ("start_soc", "开始 SOC（start_soc）"),
    ("soc_delta", "SOC 增量（soc_delta）"),
])
def test_field_with_label(name, want):
    """★ 字段名要渲染成「中文（英文）」形式。"""
    assert ocr_validation.field_with_label(name) == want


def test_unknown_field_falls_back_to_name():
    """没有对照的字段原样返回，不能变成「（xxx）」这种怪样子。"""
    assert ocr_validation.field_with_label("some_new_field") == "some_new_field"


def test_core_missing_message_has_chinese_label():
    """★ 核心字段缺失的提示必须带中文名。

    用户原话要的就是这句：
        核心字段「日期（charge_date）」缺失或为 0，按规则不可入库
    """
    fields = {
        "charge_date": None,
        "total_amount": 17.58,
        "energy_kwh": 16.739,
        "duration_minutes": 24.6,
    }
    report = ocr_validation.validate_order(fields, "订单总额\n17.580元")
    msgs = [i.message for i in report.errors if i.code == "core_missing"]

    assert msgs, "应该报核心字段缺失"
    assert any("日期（charge_date）" in m for m in msgs), (
        f"提示应带中文名，实际：{msgs}"
    )


def test_valve_message_format_exact():
    """整句格式与用户要求逐字一致。"""
    fields = {"charge_date": None, "total_amount": 1.0,
              "energy_kwh": 1.0, "duration_minutes": 1.0}
    report = ocr_validation.validate_order(fields, "x")
    msgs = [i.message for i in report.errors if i.code == "core_missing"]
    assert msgs[0] == "核心字段「日期（charge_date）」缺失或为 0，按规则不可入库"


# ---------------------------------------------------------------------------
# 2. 详情接口必须真的解析出字段（不能再是 {}）
# ---------------------------------------------------------------------------


def test_detail_parsed_not_empty(admin_client, migrated_env):
    """★ 详情接口的 `parsed` 不能是空 dict。

    原来因为调用了已删除的 `choose_parser`，每次都抛异常被吞，
    `parsed` 永远是 {}，前端全空白。
    """
    from app.database import session_scope
    from app.models import ImageRecord, Notification

    text = """订单详情
测试充电站>
12-06
20:41:33
21:06:09
35
82 %
%
开始
结束
充电时长：
24分钟36秒
充入电量：
16.739kW·h（度）
订单总额
17.580元
"""
    with session_scope() as s:
        rec = ImageRecord(
            file_path="/photos/charge/__test_detail__.jpg",
            file_name="__test_detail__.jpg",
            file_hash="testhash_detail", file_size=1,
            image_type="charge", status="failed",
        )
        s.add(rec)
        s.flush()
        from app.services import ocr_cache

        ocr_cache.save(s, rec.file_name, engine="RapidOCR", text=text)
        n = Notification(
            category="charge_ingest_failed", severity="error",
            title="充电订单入库失败", message="缺字段",
            status="pending", source_type="image_record", source_id=rec.id,
        )
        s.add(n)
        s.flush()
        nid = n.id
        s.commit()

    d = admin_client.get(f"/api/ocr/issues/{nid}").json()
    parsed = d.get("parsed") or {}
    assert parsed, f"parsed 不该为空！实际 {parsed}"
    # 至少总额要解出来
    assert parsed.get("total_amount") == pytest.approx(17.58), (
        f"应解出总额 17.58，实际 {parsed.get('total_amount')}"
    )


# ---------------------------------------------------------------------------
# 3. 畅逸慧充版式：月日与时刻分行
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("line,want", [
    ("12-06", (12, 6)),
    ("1-5", (1, 5)),
    ("12月06日", (12, 6)),
    ("1月5日", (1, 5)),
])
def test_md_only_in_line(line, want):
    """★ 只含「月-日」的整行要能识别。"""
    assert _md_only_in_line(line) == want


@pytest.mark.parametrize("line", [
    "35",           # 纯数字 → 不能当日期
    "82 %",
    "%",
    "订单详情",
    "20:41:33",     # 时刻行
    "13-45",        # 月份越界
    "12-06 20:41",  # 带时刻 → 由另一个函数处理
])
def test_md_only_rejects(line):
    """★ 不能把其它行误认成日期（否则 SOC 的 35 会变成「3月5日」）。"""
    assert _md_only_in_line(line) is None


def test_layout_md_and_time_on_separate_lines():
    """★ 畅逸慧充版式：12-06 + 独立时刻行 → 应能解出日期与起止时间。"""
    text = """订单详情
己戊丑午癸庚癸辰己午巳寅辛充电站>
12-06
20:41:33
21:06:09
35
82 %
%
开始
结束
充电时长：
24分钟36秒
充入电量：
16.739kW·h（度）
订单总额
17.580元
"""
    o = parse_generic_order(text, reference_date=date(2026, 12, 6))
    assert o.charge_date == date(2026, 12, 6), (
        f"应解出 2026-12-06，实际 {o.charge_date}"
    )
    assert o.start_time is not None and o.start_time.hour == 20
    assert o.end_time is not None and o.end_time.hour == 21
    assert o.total_amount == pytest.approx(17.58)
    assert o.energy_kwh == pytest.approx(16.739)


def test_no_reference_date_keeps_date_none():
    """★ 没有 reference_date 时**绝不猜当前年份**（任务书 5.4）。

    只能确认「不编造」这一条：日期保持 None。
    """
    text = "12-06\n20:41:33\n21:06:09\n"
    o = parse_generic_order(text, reference_date=None)
    assert o.charge_date is None, (
        f"没有参考日期时不该编造年份，实际 {o.charge_date}"
    )


def test_normal_layout_unaffected():
    """普通版式（同一天日期+时刻写在一行）不受影响。"""
    text = """订单编号
2611293456169600丨复制
订单总额
21.80元
合计充电电量
27.048度
充电时长
50分钟
充电开始时间
2026-11-29 11:32:29
充电结束时间
2026-11-29 12:22:29
"""
    o = parse_generic_order(text, reference_date=None)
    assert o.charge_date == date(2026, 11, 29)
    assert o.order_no == "2611293456169600"
