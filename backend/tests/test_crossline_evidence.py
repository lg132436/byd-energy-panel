"""跨行值：依据行号要覆盖全部行 + 桩号不能丢后半段（2026-11-30 用户报）。

用户原话：
    「Screenshot_20260505_000000_com_eg_android_AlipayGphone_XRiverActivity$App01.jpg
      订单编号在22 23行，无法高亮2行。
      顺便修一下电桩编号25 26行，只取到25行」

原文（E充电）::

    21 订单编号
    22 017098563676129896500
    23 93504501892363860        ← 订单号跨 22、23 两行
    24 桩编号
    25 017098563676129896500
    26 935                       ← 桩号跨 25、26 两行（中间还夹了个「口」）

三个 bug
========
**① 订单号完全高亮不了**（`evidence = None`）
   解析值是两行拼起来的 38 位，**任何单独一行都不含完整值**，
   而原实现只做「整串在某一行里」匹配 → 匹配不到。

**② 桩号只高亮第 25 行**
   值是 21 位（前 20 位 + `935`），第 25 行只含前半段 → 只报一行。

**③ 桩号的值本身丢了 `935`**
   `_extract_charger_id` 在第 25 行取到 8+ 位就返回，不再看后面。

另外还踩到两个连带问题（都在 `build_evidence` 里）：

**④ `终端名称` 抢了 `电桩编号`**
   石化易电图里两个标签并存，按行顺序会先撞上「终端名称」，
   然后往下拼 3 行把「电桩编号」和真值都卷进来 → 报 `[37, 38, 39]`。

**⑤ `_is_noise_token` 把 `935` 当噪声**
   那个函数是给**站名**用的，判据含 `A-Za-z0-9`（数字也算噪声），
   于是 `935` 被跳过，续接失效。
"""

from __future__ import annotations

from datetime import date

import pytest

from app.services import generic_charging_parser as gcp

#: 用户报的那张图的真实 OCR 行（含 score，因为置信度要用）
ECHARGE_LINES = [
    "09:1700", "8 5 5 99", "订单已完成（·", "充电信息",
    "丙巳高速辰巳寅服务区2号充电站（示例方", "向)", "国网桩", "扫码充电",
    "直流桩", "2026年05月05日", "··54分钟14秒·", "2026年05月05日",
    "起", "08:22:08", "用时", "09:16:22", "止",
    "充电电量", "37.026度",
    "订单编号",
    "017098563676129896500",       # 20
    "93504501892363860",           # 21  ← 订单号后半段
    "桩编号",
    "017098563676129896500",       # 23
    "口",                          # 24  噪声
    "935",                         # 25  ← 桩号后半段
    "收起^", "费用信息", "电费", "￥25.73", "服务费", "￥24.07",
    "实际支付￥49.80", "收起^", "芝麻先享", "￥49.8",
    "支付时间", "2026年05月05日09:16:30",
]

ECHARGE_TEXT = "\n".join(ECHARGE_LINES)


def _lines(items=None) -> list[dict]:
    return [{"text": t, "score": 0.99} for t in (items or ECHARGE_LINES)]


# ---------------------------------------------------------------------------
# ① 桩号的值要包含后半段
# ---------------------------------------------------------------------------


def test_charger_id_includes_continuation():
    """★ 桩号 = 第 25 行 + 第 26 行，不能丢 `935`。"""
    out = gcp.parse_generic_order(ECHARGE_TEXT, reference_date=date(2026, 5, 5))
    assert out.charger_id == "017098563676129896500935", (
        f"桩号应续接第 26 行的 935，实际 {out.charger_id!r}"
    )


def test_charger_id_continuation_skips_noise():
    """续接要能跳过中间的 `口`（UI 噪声）。"""
    lines = ["桩编号", "017098563676129896500", "口", "935", "收起^"]
    out = gcp.parse_generic_order("\n".join(lines), reference_date=None)
    assert out.charger_id == "017098563676129896500935"


def test_charger_id_no_continuation_when_next_is_text():
    """下一行是正常文本时不能乱拼。"""
    lines = ["桩编号", "4601343478587178", "合计充电电量", "28.6度"]
    out = gcp.parse_generic_order("\n".join(lines), reference_date=None)
    assert out.charger_id == "4601343478587178"


def test_charger_id_single_line_unchanged():
    """单行完整的桩号不受影响。"""
    lines = ["电桩编号", "4601343478587178丨复制"]
    out = gcp.parse_generic_order("\n".join(lines), reference_date=None)
    assert out.charger_id == "4601343478587178"


def test_is_punct_noise_does_not_eat_digits():
    """★ `_is_punct_noise` 不能把纯数字当噪声。

    这里踩过：复用 `_is_noise_token` 时 `935` 被判成噪声，
    导致续接失效、桩号丢后半段。
    """
    assert gcp._is_punct_noise("口") is True
    assert gcp._is_punct_noise("》") is True
    assert gcp._is_punct_noise("|") is True
    # 数字绝不能被当噪声
    assert gcp._is_punct_noise("935") is False
    assert gcp._is_punct_noise("1") is False


# ---------------------------------------------------------------------------
# ② 依据行号要覆盖跨行的全部行
# ---------------------------------------------------------------------------


def test_order_no_evidence_spans_two_lines():
    """★ 订单号跨两行 → 依据行号要报两行。"""
    out = gcp.parse_generic_order(ECHARGE_TEXT, reference_date=date(2026, 5, 5))
    ev = gcp.build_evidence(out, _lines())

    assert "order_no" in ev, "跨行订单号必须能定位到行（原来完全为空）"
    # 0-based：第 20、21 行
    assert ev["order_no"]["evidence_lines"] == [20, 21]


def test_charger_id_evidence_spans_two_lines():
    """★ 桩号跨两行 → 依据行号要报两行（原来只报一行）。"""
    out = gcp.parse_generic_order(ECHARGE_TEXT, reference_date=date(2026, 5, 5))
    ev = gcp.build_evidence(out, _lines())

    assert "charger_id" in ev
    assert ev["charger_id"]["evidence_lines"] == [23, 25], (
        f"应报第 24、26 行（即 idx 23、25），实际 "
        f"{[n + 1 for n in ev['charger_id']['evidence_lines']]}"
    )


def test_cross_line_source_text_is_joined():
    """跨行时 source_text 是拼接后的完整值。"""
    out = gcp.parse_generic_order(ECHARGE_TEXT, reference_date=date(2026, 5, 5))
    ev = gcp.build_evidence(out, _lines())
    assert ev["order_no"]["source_text"] == "01709856367612989650093504501892363860"


def test_cross_line_confidence_uses_min():
    """多行拼接的置信度取**最低**那行（任一段错则整体错）。"""
    items = ECHARGE_LINES
    lines = [
        {"text": t, "score": (0.80 if t == "93504501892363860" else 0.99)}
        for t in items
    ]
    out = gcp.parse_generic_order(ECHARGE_TEXT, reference_date=date(2026, 5, 5))
    ev = gcp.build_evidence(out, lines)
    assert ev["order_no"]["confidence"] == "80.0%"


# ---------------------------------------------------------------------------
# ③ 标签优先级：终端名称不能抢电桩编号
# ---------------------------------------------------------------------------


SHIHUA_LINES = [
    "充电场站", "未辰亥壬癸丙充电站",
    "终端名称",
    "桥头-直流-1号桩-A",          # idx 3
    "电桩编号",                    # idx 4
    "4601614725018578|复制",       # idx 5
    "合计充电电量", "28.6度",
]


def test_charger_label_priority_beats_terminal_name():
    """★ 同时有「终端名称」和「电桩编号」时，用后者。

    踩过：按行顺序先撞上「终端名称」，往下拼 3 行把「电桩编号」
    和真值都卷进来 → 报成 [3, 4, 5]（含终端名称）。
    """
    text = "\n".join(SHIHUA_LINES)
    out = gcp.parse_generic_order(text, reference_date=None)
    ev = gcp.build_evidence(out, _lines(SHIHUA_LINES))

    assert ev["charger_id"]["evidence_lines"] == [5], (
        f"应只报桩号那一行（idx 5），实际 "
        f"{[n + 1 for n in ev['charger_id']['evidence_lines']]}"
    )


def test_single_line_not_reported_as_cross_line():
    """单行就能覆盖的值，不能被报成跨行。"""
    lines = ["充电站", "丁庚丑午癸园己充电站>", "电费", "￥7.81"]
    out = gcp.parse_generic_order("\n".join(lines), reference_date=None)
    ev = gcp.build_evidence(out, _lines(lines))
    assert ev["station_name"]["evidence_lines"] == [1], "只该报站名那一行"


def test_looks_like_label_helper():
    """识别「这是标签还是值」。"""
    assert gcp._looks_like_label("电桩编号") is True
    assert gcp._looks_like_label("终端名称") is True
    assert gcp._looks_like_label("4601614725018578|复制") is False
    assert gcp._looks_like_label("桥头-直流-1号桩-A") is False


# ---------------------------------------------------------------------------
# ④ 不能把无关行卷进来
# ---------------------------------------------------------------------------


def test_cross_line_does_not_include_other_labels():
    """跨行匹配不能跨过另一个标签行。"""
    lines = [
        "终端名称",                    # 0
        "某站-直流-1号桩-A",            # 1
        "电桩编号",                    # 2
        "017098563676129896500",       # 3
        "935",                         # 4
    ]
    out = gcp.parse_generic_order("\n".join(lines), reference_date=None)
    ev = gcp.build_evidence(out, _lines(lines))
    got = ev.get("charger_id", {}).get("evidence_lines")
    # 桩号值可能是 017098563676129896500935（续接）或只有前半段；
    # 无论哪种，都不能把 idx 0/1（终端名称那两行）算进依据
    assert got is not None
    assert 0 not in got and 1 not in got, (
        f"依据里混进了终端名称行：{[n + 1 for n in got]}"
    )


def test_max_span_limit():
    """跨行最多看 _MAX_SPAN 行，不无限往下抓。"""
    assert gcp._MAX_SPAN == 3


# ---------------------------------------------------------------------------
# ⑤ 完整回归：那张图的所有字段
# ---------------------------------------------------------------------------


def test_all_fields_for_reported_image():
    """用户报的那张图：字段值与依据行都要对。"""
    out = gcp.parse_generic_order(
        ECHARGE_TEXT, reference_date=date(2026, 5, 5), platform="E充电"
    )
    ev = gcp.build_evidence(out, _lines())

    assert out.order_no == "01709856367612989650093504501892363860"
    assert out.charger_id == "017098563676129896500935"
    assert out.energy_kwh == pytest.approx(37.026)
    assert out.total_amount == pytest.approx(49.80)

    # 跨行字段必须有依据
    assert ev["order_no"]["evidence_lines"] == [20, 21]
    assert ev["charger_id"]["evidence_lines"] == [23, 25]


def test_evidence_lines_within_bounds():
    """所有行号都必须在 OCR 行数范围内。"""
    out = gcp.parse_generic_order(ECHARGE_TEXT, reference_date=date(2026, 5, 5))
    ev = gcp.build_evidence(out, _lines())
    n = len(ECHARGE_LINES)
    for field, meta in ev.items():
        for idx in meta["evidence_lines"]:
            assert 0 <= idx < n, f"{field} 行号 {idx} 越界（共 {n} 行）"
