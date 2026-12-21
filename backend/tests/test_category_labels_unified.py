"""类别中文名必须**一处维护、处处生效**（2026-12-09 用户报）。

用户原话：
    「OCR异常管理 ID 32 36」（追问后确认：**类别还显示英文**）

现象
====
    #32  category = charge_validation_failed  → 界面显示 `charge_validation_failed`
    #36  category = monthly_mismatch          → 界面显示 `monthly_mismatch`

根因：**三个页面各自抄了一份类别中文表**，新增类别时只改一处

| 文件 | 实现 | 覆盖情况 |
|---|---|---|
| `utils/notificationLabels.js` | `CATEGORY_NAMES` + `categoryLabel()` | ✅ 全 21 类（共享表） |
| `admin/views/AdminNotifications.vue` | 引用共享表 | ✅ 正确 |
| `admin/views/AdminOcrIssues.vue` | **局部 `CATEGORY_LABELS`，只 8 项** | ❌ 缺 3 项 |
| `views/NotificationsView.vue`（前台） | **局部 `categoryNames`，只 5 项** | ❌ 缺 16 项 |

两个局部表都是 `表[c] || c` 兜底 —— 查不到就把**英文字段名原样显示**。

而且局部表与共享表**措辞还不一致**：
    局部：charge_ingest_failed → 「缺少核心字段」
    共享：charge_ingest_failed → 「入库失败」
同一类别在两个页面说法不同，更容易让人以为是两回事。

修复
====
删掉两个局部表，全部改为引用 `utils/notificationLabels.js`。
以后加类别只改那一个文件。

这份测试盯住两件事：
  ① 共享表必须覆盖后端定义的全部类别
  ② 前端源码里不许再出现「局部类别中文表」
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

#: 前端源码根目录
FE = Path(__file__).resolve().parents[2] / "frontend" / "src"

#: 后端权威定义：会进「OCR 异常管理」的类别
OCR_ISSUE_CATEGORIES = (
    "charge_ingest_failed",
    "charge_duplicate",
    "charge_validation_failed",
    "monthly_month_missing",
    "monthly_exists",
    "monthly_fee_mismatch",
    "monthly_mismatch",
    "ocr_recognition",
    "fuel_ingest_failed",
    "fuel_time_missing",
    "fuel_duplicate",
)

#: 全部 21 个通知类别（后端 `notify.CATEGORY_*` 全集）
ALL_CATEGORIES = OCR_ISSUE_CATEGORIES + (
    "ingest_success",
    "soc_corrected",
    "ocr_parse_failed",
    "data_validation",
    "duplicate",
    "system",
    "history_migration",
    "month_pending",
    "watch_dir_problem",
    "watch_engine_missing",
)


def _read_labels_js() -> str:
    p = FE / "utils" / "notificationLabels.js"
    assert p.is_file(), f"找不到共享标签表：{p}"
    return p.read_text(encoding="utf-8")


def _shared_labels() -> dict[str, str]:
    """从 `notificationLabels.js` 里解析出 category → 中文。"""
    src = _read_labels_js()
    m = re.search(r"export const CATEGORY_NAMES = \{(.*?)\};", src, re.S)
    assert m, "CATEGORY_NAMES 结构变了，测试需要更新"
    return dict(re.findall(r'(\w+):\s*"([^"]*)"', m.group(1)))


# ---------------------------------------------------------------------------
# 1. 共享表必须覆盖全部类别
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("cat", ALL_CATEGORIES)
def test_shared_table_covers_category(cat):
    """★ 每个后端类别都必须在共享表里有中文名。

    缺任何一个，前端 `?? value` 兜底就会显示英文字段名。
    """
    labels = _shared_labels()
    assert cat in labels, (
        f"{cat} 在 notificationLabels.js 里没有中文名 → 界面会显示英文。"
        f"当前已登记 {len(labels)} 个：{sorted(labels)}"
    )


def test_shared_table_all_chinese():
    """中文名必须真的是中文（不能是英文占位）。"""
    labels = _shared_labels()
    for cat, zh in labels.items():
        if cat in ALL_CATEGORIES:
            assert re.search(r"[\u4e00-\u9fff]", zh), (
                f"{cat} 的中文名 {zh!r} 里没有汉字"
            )


# ---------------------------------------------------------------------------
# 2. 不许再出现「局部类别中文表」
# ---------------------------------------------------------------------------


def test_ocr_issues_has_no_local_category_table():
    """★ `AdminOcrIssues.vue` 不许再自己维护 CATEGORY_LABELS。

    原来的局部表只 8 项，漏了 charge_validation_failed / monthly_mismatch /
    soc_corrected，就是用户看到的英文。
    """
    p = FE / "admin" / "views" / "AdminOcrIssues.vue"
    src = p.read_text(encoding="utf-8")
    # 只看非注释行
    live = [
        ln for ln in src.splitlines()
        if "CATEGORY_LABELS" in ln
        and not ln.strip().startswith(("*", "//", "/*"))
    ]
    assert not live, (
        f"AdminOcrIssues.vue 仍有局部类别表：{live}\n"
        f"应改用 utils/notificationLabels.js 的 categoryLabel()"
    )


def test_ocr_issues_imports_shared_label():
    """且必须真的 import 了共享函数。"""
    p = FE / "admin" / "views" / "AdminOcrIssues.vue"
    src = p.read_text(encoding="utf-8")
    assert "categoryLabel" in src, "应 import 并使用共享的 categoryLabel"
    assert "@/utils/notificationLabels" in src, "应从共享表导入"


def test_frontend_has_no_local_category_table():
    """★ 前台**任何页面**都不得自己维护 categoryNames。

    ⚠⚠ 2026-12-14（用户）：前台「通知中心」已删除（隐私考虑），
      `views/NotificationsView.vue` 不再存在 —— 原来针对它的两个测试失效了。

      但「前后台类别叫法必须一致」这条约束仍然有效 ——
      现在扫描**所有前台页面**，任何一个自建类别表都要报。
      这比只盯一个文件更强——未来新增页面也能管住。
    """
    offenders = []
    for path in sorted((FE / "views").glob("*.vue")):
        content = path.read_text(encoding="utf-8")
        live = [
            ln for ln in content.splitlines()
            if re.search(r"const categoryNames\s*=", ln)
            and not ln.strip().startswith(("*", "//"))
        ]
        if live:
            offenders.append((path.name, live))

    assert not offenders, (
        f"以下前台页面有局部类别表，应改用共享表：{offenders}"
    )
# ---------------------------------------------------------------------------
# 3. 两个页面的说法必须一致（同一类别不能两种叫法）
# ---------------------------------------------------------------------------


def test_same_wording_across_pages():
    """★ 同一类别在后台/前台必须是同一个中文名。

    之前：`charge_ingest_failed` 后台叫「缺少核心字段」、共享表叫「入库失败」。
    这种不一致会让人以为是两个不同的问题。
    """
    shared = _shared_labels()

    # 后台 OCR 异常管理：确认它的**代码**里没有旧措辞
    #
    # ⚠ 必须排除注释：这个文件的注释里解释了「原来叫缺少核心字段、改成入库失败」，
    #   直接全文搜索会把那段说明也判成违规（踩过）。
    p1 = FE / "admin" / "views" / "AdminOcrIssues.vue"
    s1 = p1.read_text(encoding="utf-8")
    live = [
        ln for ln in s1.splitlines()
        if "缺少核心字段" in ln
        and not ln.strip().startswith(("*", "//", "/*"))
    ]
    assert not live, (
        f"AdminOcrIssues.vue 代码里仍残留旧措辞「缺少核心字段」：{live}\n"
        f"应统一为共享表的说法"
    )

    # 共享表里 charge_ingest_failed 的定义应稳定为「入库失败」
    assert shared.get("charge_ingest_failed") == "入库失败"


# ---------------------------------------------------------------------------
# 4. 后端定义与前端下拉清单必须同步
# ---------------------------------------------------------------------------


def test_ocr_issue_categories_match_backend():
    """★ 前端下拉的类别清单必须与后端 `OCR_ISSUE_CATEGORIES` 完全一致。

    前端 `AdminOcrIssues.vue` 里写死了一份 `OCR_ISSUE_CATEGORY_VALUES`，
    用于「异常原因」筛选下拉。两边不同步会导致：
      · 后端有的类别在前端筛不到
      · 前端有的类别在库里根本不存在
    """
    from app.routers.ocr import OCR_ISSUE_CATEGORIES as BACKEND

    p = FE / "admin" / "views" / "AdminOcrIssues.vue"
    src = p.read_text(encoding="utf-8")
    m = re.search(r"const OCR_ISSUE_CATEGORY_VALUES = \[(.*?)\];", src, re.S)
    assert m, "前端应有 OCR_ISSUE_CATEGORY_VALUES 常量"
    front = tuple(re.findall(r'"([a-z_]+)"', m.group(1)))

    assert set(front) == set(BACKEND), (
        f"前后端类别清单不一致：\n"
        f"  前端多出: {sorted(set(front) - set(BACKEND))}\n"
        f"  后端多出: {sorted(set(BACKEND) - set(front))}"
    )
