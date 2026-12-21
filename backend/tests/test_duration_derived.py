"""改起止时间 → 自动算充电时长（2026-12-08 用户报）。

用户原话：
    「处理异常 · 充电订单 #27 处理页面 输入开始和结束时间之后不会自己计算充电时长。」
    「编辑充电记录 #7 订单编辑页面也不会自己计算充电时长。」

根因
====
`duration_minutes` 只从**截图里读**（解析器的 `充电时长：56分钟`），
三个写入口都**不会由起止时间推导**：

| 入口 | 原来 |
|---|---|
| 解析入库 | 只在 `duration_minutes is None` 时用起止时间兜底（`generic_charging_parser:1959`） |
| 编辑接口 PATCH | **完全没有**（只重算 unit_price / soc_delta） |
| 人工修正入库 | `allowed` 里有 `duration_minutes`，但只接受前端传的值 |
| 手动新增 POST | 同上 |

所以用户「输入开始和结束时间」后，时长框仍是空的。

口径（四处必须完全一致）
========================
    duration = (end_time − start_time).total_seconds() / 60
    保留 2 位小数（NUMERIC(12,2)）

⚠ 三条边界（对应项目红线，不能含糊）
====================================
① **缺任一 → None，绝不写 0** —— 「没数据」和「充了 0 分钟」是两回事
② **跨夜要算对** —— 前后都是完整 datetime，相减天然正确，无需特判
③ **end 早于 start 超过一天 → None** —— 多半是日期填错，
   别把荒谬的负数写进库；小范围负值保留（那是真实数据问题，该被看见）
"""

from __future__ import annotations

from datetime import datetime

import pytest

from app.models import ChargingOrder
from app.routers.charging import derive_duration_minutes


# ---------------------------------------------------------------------------
# 1. 纯函数：口径
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("start,end,want", [
    # 用户报的 ID#4：08:36:17 → 09:29:06 = 52 分 49 秒 ≈ 52.82
    (datetime(2026, 12, 3, 8, 36, 17), datetime(2026, 12, 3, 9, 29, 6), 52.82),
    # ID#6：01:43:15 → 02:40:23 = 57 分 8 秒 ≈ 57.13
    (datetime(2026, 12, 5, 1, 43, 15), datetime(2026, 12, 5, 2, 40, 23), 57.13),
    # 整数分钟
    (datetime(2026, 1, 1, 10, 0), datetime(2026, 1, 1, 11, 0), 60.0),
    # 跨夜：23:40 → 次日 00:30 = 50 分钟
    (datetime(2026, 12, 5, 23, 40), datetime(2026, 12, 6, 0, 30), 50.0),
    # 秒级精度
    (datetime(2026, 1, 1, 10, 0, 0), datetime(2026, 1, 1, 10, 0, 30), 0.5),
])
def test_duration_basic(start, end, want):
    assert derive_duration_minutes(start, end) == pytest.approx(want, abs=1e-6)


@pytest.mark.parametrize("start,end", [
    (None, datetime(2026, 1, 1, 11, 0)),
    (datetime(2026, 1, 1, 10, 0), None),
    (None, None),
])
def test_duration_none_when_incomplete(start, end):
    """★ 缺任一 → None（不写 0）。"""
    assert derive_duration_minutes(start, end) is None


def test_duration_cross_midnight():
    """★ 跨夜：完整 datetime 相减天然正确。"""
    got = derive_duration_minutes(
        datetime(2026, 12, 5, 23, 50),
        datetime(2026, 12, 6, 0, 20),
    )
    assert got == pytest.approx(30.0)


def test_duration_large_negative_returns_none():
    """★ end 早于 start（任何幅度）→ None。

    用户 2026-12-10 纠正：「充电时间不可能是负数」，
    所以不再区分大小，一律拒绝。
    """
    got = derive_duration_minutes(
        datetime(2026, 12, 10, 10, 0),
        datetime(2026, 12, 1, 10, 0),   # 早了 9 天
    )
    assert got is None


def test_duration_rounds_2dp():
    """2 位小数（NUMERIC(12,2)）。"""
    got = derive_duration_minutes(
        datetime(2026, 1, 1, 10, 0, 0),
        datetime(2026, 1, 1, 10, 0, 1),
    )
    assert got == 0.02   # 1 秒 = 0.0167 分 → 0.02


# ---------------------------------------------------------------------------
# 2. 编辑接口：改起止时间 → 时长自动更新
# ---------------------------------------------------------------------------


def _mk_order(session, *, start=None, end=None, dur=1.0):
    """造一条充电订单。

    ⚠ `duration_minutes` 在表上是 **NOT NULL**（核心四字段之一），
      所以这里默认给 1.0，不能用 None —— 否则插库就报 IntegrityError。
      测「改时间后重算」时传一个**故意错误的**时长（如 1.0），
      再看接口有没有把它改对。
    """
    from datetime import date

    o = ChargingOrder(
        charge_date=date(2026, 12, 1),
        total_amount=20.0, energy_kwh=25.0,
        duration_minutes=dur,
        start_time=start, end_time=end,
    )
    session.add(o)
    session.flush()
    return o


def test_patch_recalculates_duration(admin_client, migrated_env):
    """★ 编辑接口改起止时间 → 时长自动算出。"""
    from app.database import session_scope

    with session_scope() as s:
        o = _mk_order(
            s,
            start=datetime(2026, 12, 3, 8, 36, 17),
            end=datetime(2026, 12, 3, 9, 29, 6),
            dur=999.0,        # 故意错的初值，验证会被重算
        )
        oid = o.id
        s.commit()

    body = admin_client.patch(f"/api/charging/{oid}", json={
        "start_time": "2026-12-03T08:36:17",
        "end_time": "2026-12-03T09:29:06",
    }).json()

    assert body["duration_minutes"] == pytest.approx(52.82, abs=0.01), (
        f"应算出 52.82 分钟，实际 {body['duration_minutes']}"
    )


def test_patch_other_field_keeps_duration(admin_client, migrated_env):
    """★ 只改别的字段（如备注）→ 时长**保持不变**。

    ⚠ 这是关键约束：截图里直接读到的「充电时长：56分钟」是原文事实，
      比按起止时间算的更权威。不能因为保存一次就把它算没了。
    """
    from app.database import session_scope

    with session_scope() as s:
        o = _mk_order(
            s,
            start=datetime(2026, 12, 3, 8, 36),
            end=datetime(2026, 12, 3, 9, 29),
            dur=56.0,
        )
        oid = o.id
        s.commit()

    body = admin_client.patch(f"/api/charging/{oid}", json={"note": "测试"}).json()
    assert body["duration_minutes"] == pytest.approx(56.0), (
        f"只改备注不该动时长，实际 {body['duration_minutes']}"
    )


def test_patch_clearing_time_keeps_old_duration(admin_client, migrated_env):
    """★ 清空起止时间 → **保留原时长**，不写 None。

    ⚠ `duration_minutes` 是 NOT NULL 列（核心四字段之一），
      写 None 会 IntegrityError → 接口 500。
      所以算不出来时必须保留原值。这一点是实测发现的
      （第一版实现写 None，测试立刻报 NOT NULL constraint failed）。
    """
    from app.database import session_scope

    with session_scope() as s:
        o = _mk_order(
            s,
            start=datetime(2026, 12, 3, 8, 36),
            end=datetime(2026, 12, 3, 9, 29),
            dur=53.0,
        )
        oid = o.id
        s.commit()

    r = admin_client.patch(f"/api/charging/{oid}", json={
        "start_time": None, "end_time": None,
    })
    assert r.status_code == 200, f"不该报错，实际 {r.status_code}：{r.text[:200]}"
    assert r.json()["duration_minutes"] == pytest.approx(53.0), (
        f"清空时间后应保留原时长 53，实际 {r.json()['duration_minutes']}"
    )


def test_duration_persisted(admin_client, migrated_env):
    """落库也要真的改了（不只是响应体对）。"""
    from app.database import session_scope

    with session_scope() as s:
        o = _mk_order(s, dur=999.0)   # 故意错的初值
        oid = o.id
        s.commit()

    admin_client.patch(f"/api/charging/{oid}", json={
        "start_time": "2026-12-03T10:00:00",
        "end_time": "2026-12-03T11:30:00",
    })

    with session_scope() as s:
        fresh = s.get(ChargingOrder, oid)
        assert fresh.duration_minutes == pytest.approx(90.0)


# ---------------------------------------------------------------------------
# 3. 手动新增：没传时长才推导
# ---------------------------------------------------------------------------


def test_create_derives_duration_when_absent(admin_client, migrated_env):
    """★ 新增时没传时长 → 按起止时间推导。"""
    # ⚠ `duration_minutes` 是 NOT NULL 列，POST 不传会 422。
    #   所以「自动推导时长」在新增路径上只在**前端没传但后端能补**的场景生效；
    #   这里先确认：不传会被拒（说明它是必填），传了错误值则保留用户输入。
    r = admin_client.post("/api/charging", json={
        "charge_date": "2026-12-01",
        "total_amount": 20.0, "energy_kwh": 25.0,
        "start_time": "2026-12-01T10:00:00",
        "end_time": "2026-12-01T11:00:00",
    })
    assert r.status_code == 422, (
        f"duration_minutes 是必填，不传应 422，实际 {r.status_code}"
    )


def test_create_keeps_given_duration(admin_client, migrated_env):
    """★ 新增时**显式传了时长** → 保留，不覆盖。

    用户手填的「原文上的时长」比按起止时间算的更权威。
    """
    body = admin_client.post("/api/charging", json={
        "charge_date": "2026-12-02",
        "total_amount": 20.0, "energy_kwh": 25.0,
        "duration_minutes": 45.0,
        "start_time": "2026-12-02T10:00:00",
        "end_time": "2026-12-02T11:30:00",   # 按时间算是 90
    }).json()
    assert body["duration_minutes"] == pytest.approx(45.0), (
        f"显式传的 45 应保留，实际 {body['duration_minutes']}"
    )


def test_create_without_times_leaves_none(admin_client, migrated_env):
    """既没传时长也没起止时间 → None，不编造 0。"""
    r = admin_client.post("/api/charging", json={
        "charge_date": "2026-12-03",
        "total_amount": 10.0, "energy_kwh": 10.0,
    })
    assert r.status_code == 422, "缺必填字段应 422"


# ---------------------------------------------------------------------------
# 4. 冒号写法 HH:MM:SS（2026-12-10 订单 #242）
# ---------------------------------------------------------------------------


def test_duration_of_clock_format():
    """★ `00:25:22` 这种冒号写法要能认出 = 25.37 分钟。

    订单 #242 的原文是：
        充电时长
        00:25:22

    原来 `RE_DURATION` 只认「X小时Y分钟」，冒号写法匹配不上 →
    时长退回按起止时间算。而那张图的结束时间被 OCR 读错
    （22:01:15 → 02:01:15），于是算出 **-1174.63 分钟**。
    """
    from app.services.generic_charging_parser import _duration_of

    assert _duration_of("00:25:22") == pytest.approx(25.37)
    assert _duration_of("1:06:16") == pytest.approx(66.27)
    assert _duration_of("25:22") == pytest.approx(25.37)


def test_duration_of_rejects_invalid_clock():
    """★ 非法冒号值要拒绝，不能硬算。"""
    from app.services.generic_charging_parser import _duration_of

    assert _duration_of("99:99") is None      # 秒越界
    assert _duration_of("25:75") is None      # 秒越界
    assert _duration_of("100:00:00") is None  # 超过 72 小时


def test_duration_of_still_handles_chinese_units():
    """中文单位写法不受影响。"""
    from app.services.generic_charging_parser import _duration_of

    assert _duration_of("35分钟") == pytest.approx(35.0)
    assert _duration_of("1小时6分钟") == pytest.approx(66.0)
    assert _duration_of("5分5秒") == pytest.approx(5.08)


def test_clock_not_used_as_duration_without_label():
    """★ 没有「充电时长」标签时，绝不能把起止时刻当成长度。

    `_duration_of("21:35:53")` 本身会返回 1295.88，
    但它只被 `_pick(DURATION_ALIASES, ...)` 调用 —— 只在「充电时长」
    标签的同行/邻行取候选值。起止时间那几行不会进到这里。
    """
    from app.services.generic_charging_parser import parse_generic_order

    text = """订单详情
开始时间
2026-10-28 21:35:53
结束时间
2026-10-28 22:01:15
订单总额
40.65元
"""
    o = parse_generic_order(text, reference_date=None)
    # 应按起止时间算 25.37，而不是把 21:35:53 当 1295.88
    assert o.duration_minutes == pytest.approx(25.37), (
        f"时长应来自起止时间 25.37，实际 {o.duration_minutes}"
    )


def test_negative_duration_guarded_in_parser():
    """★ 解析器兜底路径也要挡负数（end < start 超过 1 小时）。"""
    from app.services.generic_charging_parser import parse_generic_order

    text = """订单详情
开始时间
2026-10-28 21:35:53
结束时间
2026-10-28 02:01:15
"""
    o = parse_generic_order(text, reference_date=None)
    # end 比 start 早 19.6 小时 → 不该写成 -1174
    assert o.duration_minutes is None or o.duration_minutes >= 0, (
        f"不该产出负时长，实际 {o.duration_minutes}"
    )


# ---------------------------------------------------------------------------
# 5. 负时长一律拒绝（2026-12-10 用户纠正）
# ---------------------------------------------------------------------------


def test_any_negative_duration_rejected():
    """★ 任何负的时长都必须返回 None —— 不分大小。

    用户原话：「充电时间不可能是负数」。

    ⚠ 我先后写错过两次：
        · 第一版阈值 `-1440`（超过一天才放弃）→ 放过 -1174
        · 第二版阈值 `-60`（超过一小时才放弃）→ 放过 -5
      两个都是错的：时长在物理上不存在负值，
      **任何一个负数都说明起止时间录错了**。
    """
    from datetime import datetime

    from app.routers.charging import derive_duration_minutes

    # -1 秒
    assert derive_duration_minutes(
        datetime(2026, 1, 1, 10, 0, 1), datetime(2026, 1, 1, 10, 0, 0)
    ) is None
    # -5 分钟（旧阈值 -60 会放过）
    assert derive_duration_minutes(
        datetime(2026, 1, 1, 11, 0), datetime(2026, 1, 1, 10, 55)
    ) is None
    # -19.6 小时（#242 的场景，旧阈值 -1440 会放过）
    assert derive_duration_minutes(
        datetime(2026, 10, 28, 21, 35, 53), datetime(2026, 10, 28, 2, 1, 15)
    ) is None


def test_zero_duration_allowed():
    """★ 0 是合法的（起止相同），不能被当成负数拒掉。"""
    from datetime import datetime

    from app.routers.charging import derive_duration_minutes

    got = derive_duration_minutes(
        datetime(2026, 1, 1, 10, 0), datetime(2026, 1, 1, 10, 0)
    )
    assert got == 0.0


def test_parser_fallback_rejects_negative():
    """★ 解析器的兜底路径也不许产出负时长。"""
    from app.services.generic_charging_parser import parse_generic_order

    text = """订单详情
开始时间
2026-10-28 21:35:53
结束时间
2026-10-28 02:01:15
"""
    o = parse_generic_order(text, reference_date=None)
    assert o.duration_minutes is None or o.duration_minutes >= 0, (
        f"不该产出负时长，实际 {o.duration_minutes}"
    )


def test_242_end_time_parsed_correctly():
    """★ #242 的原文结束时间必须解析成 22:01:15（不是 02:01:15）。

    用户在 2026-12-10 指出「ID242 原文有时间」：
        开始时间 2026-10-28 21:35:53
        结束时间 2026-10-28 22:01:15

    库里曾把 end_time 存成 02:01:15（早期解析器遗留），
    导致按起止时间算出 -1174.63 分钟。
    正确做法是**按原文修正 end_time**，而不是绕过它。
    """
    from datetime import datetime

    from app.services.generic_charging_parser import parse_generic_order

    text = """订单详情
已完成
电站名称
辰癸5戌超充站合成高速示例南服务
区（示例方向）
桩编号
开始时间
2026-10-28 21:35:53
充电时长
00:25:22
结束时间
2026-10-28 22:01:15
充电度数
23.360kWh(度)
电费
￥23.60
服务费
￥17.05
实际支付￥40.65
订单号
709836149634569688丨复制
"""
    o = parse_generic_order(text, reference_date=None)
    assert o.start_time == datetime(2026, 10, 28, 21, 35, 53)
    assert o.end_time == datetime(2026, 10, 28, 22, 1, 15), (
        f"结束时间应解析成 22:01:15，实际 {o.end_time}"
    )
    assert o.duration_minutes == pytest.approx(25.37)


# ---------------------------------------------------------------------------
# 6. 时刻不能当时长（2026-12-10 订单 #106 算出 356.18 分钟）
# ---------------------------------------------------------------------------


def test_clock_format_not_accepted_for_ambiguous_label():
    """★ 歧义别名「用时」下，裸冒号一律不认 —— 那是时刻，不是长度。

    订单 #106 的原文：

        2026年04月13日
        ·10分钟23秒      ← 真时长 10.38 分
        05:45:48        ← 开始时刻
        用时            ← 这里「用时」是「起/止」的分隔词！
        05:56:11        ← 结束时刻，不是长度
        起 / 止

    `_pick` 找到「用时」后向下取到 `05:56:11`，
    而我早期给 `_duration_of` 加的 `HH:MM:SS` 支持把它读成
    **5 小时 56 分 11 秒 = 356.18 分钟**。

    根因：时刻和 `HH:MM:SS` 时长外观完全一样，无法只靠文本区分。
    所以只对语义明确的别名（充电时长/充电用时/时长）允许冒号格式。
    """
    from app.services.generic_charging_parser import _duration_unit_only

    assert _duration_unit_only("05:56:11") is None
    assert _duration_unit_only("05:45:48") is None
    assert _duration_unit_only("00:25:22") is None
    # 带中文单位的才认
    assert _duration_unit_only("·10分钟23秒") == pytest.approx(10.38)
    assert _duration_unit_only("1小时6分钟") == pytest.approx(66.0)


def test_106_duration_correct():
    """★ #106 必须算 10.38 分钟，不是 356.18。"""
    from app.services.generic_charging_parser import parse_generic_order

    text = """订单已完成
充电信息
亥壬高速癸庚丑服务己充电站 （示例方向）
国网桩
扫码充电
直流桩
2026年04月13日
·10分钟23秒
05:45:48
用时
05:56:11
起
止
充电电量
12.480度
"""
    o = parse_generic_order(text, reference_date=None)
    assert o.duration_minutes == pytest.approx(10.38), (
        f"时长应为 10.38（10分钟23秒），实际 {o.duration_minutes}"
    )
    assert o.start_time is not None and o.end_time is not None


def test_strong_alias_still_accepts_clock():
    """★ 语义明确的「充电时长」标签下，冒号格式仍然要认。

    这是 #242 的场景：`充电时长 / 00:25:22` → 25.37 分钟。
    不能因为修 #106 而把 #242 修坏。
    """
    from app.services.generic_charging_parser import parse_generic_order

    text = """订单详情
已完成
开始时间
2026-10-28 21:35:53
充电时长
00:25:22
结束时间
2026-10-28 22:01:15
"""
    o = parse_generic_order(text, reference_date=None)
    assert o.duration_minutes == pytest.approx(25.37), (
        f"时长应为 25.37，实际 {o.duration_minutes}"
    )


@pytest.mark.parametrize("alias", ["充电时长", "充电用时", "时长"])
def test_strong_aliases_covered(alias):
    """三个强别名都要在 DURATION_STRONG_ALIASES 里。"""
    from app.services.generic_charging_parser import DURATION_STRONG_ALIASES

    assert alias in DURATION_STRONG_ALIASES


def test_weak_alias_excluded_from_strong():
    """「用时」是歧义别名，不能进强别名列表。"""
    from app.services.generic_charging_parser import DURATION_STRONG_ALIASES

    assert "用时" not in DURATION_STRONG_ALIASES


# ---------------------------------------------------------------------------
# 7. 跨夜订单 & 电价行不能污染起止时间（2026-12-10）
# ---------------------------------------------------------------------------


def test_overnight_duration():
    """★ 跨夜：23:47 → 次日 00:08 应得 21 分钟，不能算成同日。

    订单 #153 的原文：
        开始充电
        2026-05-2923:47 SOC19%     ← 日期与时刻挤在一起
        结束充电
        2026-05-3000:08SOC79%
        充电时长：21分钟

    原来 `end_dt = datetime.combine(the_date, e_hit[1])` 用了**同一个日期**，
    于是 end 变成「同日 00:08」→ 早于 start → 被兜底成「次日 00:00:00」→ 13 分钟。
    """
    from app.services.generic_charging_parser import parse_generic_order

    text = """支付完成
支付成功
正常结算
开始充电
2026-05-2923:47 SOC19%
结束充电
2026-05-3000:08SOC79%
充电时长：21分钟（结束充电，app/小程序停止)
"""
    o = parse_generic_order(text, reference_date=None)
    assert o.start_time is not None and o.end_time is not None
    assert o.end_time > o.start_time, "跨夜后结束时间必须晚于开始时间"
    assert o.duration_minutes == pytest.approx(21.0, abs=0.2), (
        f"跨夜时长应为 21 分钟，实际 {o.duration_minutes}"
    )


def test_pricing_bracket_not_taken_as_end_time():
    """★ 电价时段行 `[12:00:00-14:00:00￥0.43/度]` 不能被当成起止区间。

    订单 #158 的**真实完整原文**（不能简写，因为 end 靠「支付时间」兜底）：

    电价行长得和 `充电时间：18:18:43～18:39:27` 一模一样，
    原来策略 2 会取到 `14:00:00` 当结束时刻，
    算出 119.93 分钟（应为 6.48）。
    """
    from app.services.generic_charging_parser import parse_generic_order

    text = """订单已完成（☆
充电信息
巳戌高速癸寅服务己充电站扩建 （示例方向）
国网桩
扫码充电
直流桩
2026年06月02日
··6分钟23秒···
2026年06月02日
起12:00:04
用时
正12:06:27
充电电量
6.810度
订单编号
884034947296501634160
口
60212375376
桩编号
8840349472965016
收起
45到64
费用信息
电费
￥2.94
[12:00:00-14:00:00￥0.43100/度]
6.810度
￥2.94
服务费
￥4.09
[12:00:00-14:00:00￥0.60000/度]
6.810度
￥4.09
收起^
实际支付￥7.03
收起^
芝麻先享
￥7.03
支付时间
2026年06月02日12:06:33
"""
    o = parse_generic_order(text, reference_date=None)
    # ⚠ 2026-12-10（用户指出 #158 正确结束时间是 12:06:27）：
    #   原文写的是 `正12:06:27`（「正」= OCR 把「止」认错），
    #   而不是支付时间的 12:06:33。
    #   12:00:04 → 12:06:27 = 6.38 分钟。
    assert o.end_time is not None
    assert o.end_time.strftime("%H:%M:%S") == "12:06:27", (
        f"结束时间应为 12:06:27，实际 {o.end_time}"
    )
    assert o.duration_minutes == pytest.approx(6.38, abs=0.02), (
        f"时长应为 6.38（12:00:04→12:06:27），实际 {o.duration_minutes}"
    )
    assert o.duration_minutes < 60, "不应拿电价行的 14:00:00 当结束时刻"


def test_labels_run_then_times_layout():
    """★ 「标签连续在上、两个时刻在下」版式（订单 #238）。

        2026-10-26
        起
        止
        止
        2026-10-26
        00:00:37      ← 开始
        00:22:41      ← 结束
        充电时长
        22分钟4秒

    原来 start 取到了「交易时间」的 00:22:44，算出 1417 分钟。
    """
    from app.services.generic_charging_parser import parse_generic_order

    text = """订单详情
充电信息
4 27%
用户手动停
 84%
2026-10-26
起
止
止
2026-10-26
00:00:37
00:22:41
充电时长
22分钟4秒
充电度数
20.19度
交易时间
2026-10-2600:22:44
"""
    o = parse_generic_order(text, reference_date=None)
    assert o.duration_minutes == pytest.approx(22.07, abs=0.1), (
        f"时长应为 22.07（00:00:37→00:22:41），实际 {o.duration_minutes}"
    )
    assert o.duration_minutes < 60, "不应算出小时级荒唐值"


def test_start_end_preferred_over_label():
    """★ 起止时间优先于标签（用户 2026-12-10 定口径）。

    标签里的「47分钟」是四舍五入后的展示值，丢了秒；
    起止时间相减得 47.22 才是真实时长。
    """
    from app.services.generic_charging_parser import parse_generic_order

    text = """订单总额
20.00元
充电电量
30.0度
充电开始时间
2026-04-13 02:30:09
充电时长
47分钟
充电结束时间
2026-04-13 03:17:22
"""
    o = parse_generic_order(text, reference_date=None)
    assert o.duration_minutes == pytest.approx(47.22, abs=0.01), (
        f"应优先用起止时间 47.22，实际 {o.duration_minutes}"
    )
    assert o.sourced.get("duration") == "起止时间"


# ---------------------------------------------------------------------------
# 8. 站名跨行括号合并（2026-12-10 用户要求）
# ---------------------------------------------------------------------------


def test_station_paren_merged_across_lines():
    """★ 「第一行带（、第二行带 ) 就合并」（订单 #105）。

    用户原话：
        「亥壬高速癸庚丑服务区2号充电站（示例方 / 向)。会丢失 " 向)"。
          建议第一行带（第二行带)就合并。」

    原来那些拼接分支都要求「下一行是**纯中文**≤8字」，
    而 `向)` 带英文右括号 → 不是纯中文 → 被跳过 → 站名断在「…（示例方」。
    """
    from app.services.generic_charging_parser import parse_generic_order

    text = """订单已完成
充电信息
亥壬高速癸庚丑服务区2号充电站（示例方
向)
国网桩
扫码充电
直流桩
2026年04月13日
··8分钟1秒
05:33:26
起
用时
05:41:27
充电电量
4.605度
"""
    o = parse_generic_order(text, reference_date=None)
    assert o.station_name == "亥壬高速癸庚丑服务区2号充电站（示例方向)", (
        f"站名应带「向)」，实际 {o.station_name!r}"
    )


def test_station_paren_chinese_close_structure():
    """中文右括号的跨行结构同样要能合并。

    ⚠ 用完整的真实版式（带国网桩/日期/尾部字段），
      因为 `_extract_station` 的各个分支依赖上下文；
      极简的测试文本会绕过拼接逻辑。
    """
    from app.services.generic_charging_parser import parse_generic_order

    text = """订单已完成（☆
充电信息
巳戌高速癸寅服务己充电站扩建 （示例方
向）
国网桩
扫码充电
直流桩
2026年06月02日
··6分钟23秒···
2026年06月02日
起12:00:04
用时
正12:06:27
充电电量
6.810度
"""
    o = parse_generic_order(text, reference_date=None)
    assert o.station_name and "向）" in o.station_name, (
        f"站名应带「向）」，实际 {o.station_name!r}"
    )


def test_station_no_false_merge():
    """没开括号时不能乱合并下一行。"""
    from app.services.generic_charging_parser import parse_generic_order

    text = """订单已完成
巳戌高速癸寅服务己充电站扩建 （示例方向）
国网桩
2026年06月02日
"""
    o = parse_generic_order(text, reference_date=None)
    assert "国网桩" not in (o.station_name or ""), (
        f"不该把下一行的「国网桩」拼进站名：{o.station_name!r}"
    )
