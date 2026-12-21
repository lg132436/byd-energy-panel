"""一条提示只能显示一次（2026-12-11 用户报）。

用户原话：
    「编辑充电记录 点重新识别 提示 已选择新图片：点「保存」后才上传并替换关联...
      这段文字，之前从 er-hint-inline warn 改到 er-dialog-hint-t 显示。
      现在 er-hint-inline warn 依旧还有显示」

根因：**两处绑了同一个 `imageHint`**

| 位置 | 条件 | 效果 |
|---|---|---|
| 弹窗标题（`.er-dialog-hint-t`） | `headerHint` → 只在 warn/err 返回内容 | 正确 |
| 图片标题栏（`.er-hint-inline`） | `v-if="imageHint"` → **不分级别** | 重复显示 |

所以 warn 级别时同一条消息同时出现在两处。

修复：新增 `inlineHint` 计算属性，与 `headerHint` **严格互斥**：
  · warn / err → `headerHint` 有值、`inlineHint` 为空
  · ok / 空    → `inlineHint` 有值、`headerHint` 为空

⚠ 为什么不只在一处加 `v-if`：
  那样两个条件各写一份判据，将来新增级别（如 info）时容易又出现
  「两边都显示」或「两边都不显示」。互斥写法共用同一个判据，永远互补。
"""

from __future__ import annotations

import re
from pathlib import Path

DIALOG = (
    Path(__file__).resolve().parents[2]
    / "frontend" / "src" / "components" / "EditDialog.vue"
)


def _src() -> str:
    assert DIALOG.is_file(), f"找不到 {DIALOG}"
    return DIALOG.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. 两个计算属性必须存在且互斥
# ---------------------------------------------------------------------------


def test_header_hint_only_warn_err():
    """`headerHint` 只对 warn / err 返回内容。"""
    src = _src()
    m = re.search(r"const headerHint = computed\(\(\) => \{(.*?)\}\);", src, re.S)
    assert m, "找不到 headerHint"
    body = m.group(1)
    assert '"warn"' in body and '"err"' in body
    assert '"ok"' not in body, "headerHint 不该包含 ok 级别"


def test_inline_hint_only_ok_and_empty():
    """★ `inlineHint` 只在**非 warn/err** 时返回内容 —— 与 headerHint 互斥。"""
    src = _src()
    m = re.search(r"const inlineHint = computed\(\(\) => \{(.*?)\}\);", src, re.S)
    assert m, (
        "找不到 inlineHint —— 缺少它就会像修之前那样一条消息显示两次"
    )
    body = m.group(1)
    # 必须显式排除 warn / err
    assert '"warn"' in body and '"err"' in body, (
        "inlineHint 必须显式排除 warn/err"
    )
    assert "return \"\"" in body or "return ''" in body, (
        "warn/err 时应返回空串"
    )


def test_two_hints_mutually_exclusive():
    """★ 两个计算属性用**同一个判据**切分，不能各写一套。"""
    src = _src()
    h = re.search(r"const headerHint = computed\(\(\) => \{(.*?)\}\);", src, re.S)
    i = re.search(r"const inlineHint = computed\(\(\) => \{(.*?)\}\);", src, re.S)
    assert h and i, "两个计算属性都必须存在"

    # 两个都读 imageHintClass
    assert "imageHintClass.value" in h.group(1)
    assert "imageHintClass.value" in i.group(1)
    # 两个都读 imageHint
    assert "imageHint.value" in h.group(1)
    assert "imageHint.value" in i.group(1)


# ---------------------------------------------------------------------------
# 2. 模板必须分别绑定，不能都用 imageHint
# ---------------------------------------------------------------------------


def test_image_area_uses_inline_hint_not_image_hint():
    """★ 图片标题栏必须绑 `inlineHint`，不能直接 `v-if="imageHint"`。

    这是重复显示的**直接原因**：`v-if="imageHint"` 不分级别，
    warn 时也照样显示，和标题那条撞在一起。
    """
    src = _src()
    # 找 er-hint-inline 那个元素
    m = re.search(
        r'<span\s+v-if="([^"]+)"\s+class="er-hint-inline"', src
    )
    assert m, "找不到 .er-hint-inline 元素"
    cond = m.group(1)
    assert cond == "inlineHint", (
        f"图片标题栏应绑 inlineHint（与标题互斥），实际绑的是 {cond!r}\n"
        f"绑 imageHint 会让 warn 级别同时显示两处"
    )


def test_title_uses_header_hint():
    """弹窗标题那处绑 `headerHint`。"""
    src = _src()
    m = re.search(r'<span\s+v-if="([^"]+)"\s+class="er-dialog-hint"', src)
    assert m, "找不到 .er-dialog-hint 元素"
    assert m.group(1) == "headerHint"


def test_no_duplicate_image_hint_binding():
    """★ 全文件不许再有 `v-if="imageHint"` 这种不分级别的绑法。"""
    src = _src()
    # 排除注释
    no_comment = re.sub(r"<!--.*?-->", "", src, flags=re.S)
    live = [
        ln for ln in no_comment.splitlines()
        if 'v-if="imageHint"' in ln
    ]
    assert not live, (
        f"仍有不分级别的 imageHint 绑定（会重复显示）：{live}"
    )


# ---------------------------------------------------------------------------
# 3. 长警告仍然要能换行（不能被修回去截断）
# ---------------------------------------------------------------------------


def test_dialog_hint_still_wraps():
    """`.er-dialog-hint-t` 仍然允许换行（上次修好的不能退化）。"""
    src = _src()
    m = re.search(r"\.er-dialog-hint-t\s*\{(.*?)\}", src, re.S)
    assert m
    assert "white-space: normal" in m.group(1)
