"""统计总览「数据口径与注意事项」板块的文案。

标题、副标题、正文都存在数据库 `app_settings` 里，由管理后台「系统设置」修改，
前台刷新即生效 —— 这类说明文字会随统计口径的理解变化而调整，写死在模板里不合适。

正文按「一行一条」的约定存成纯文本，前台渲染成列表；支持几个占位符，
这样"覆盖哪几个月、明细到哪一天"这种动态信息不用手写死：

    {month_start} {month_end} {month_count} {detail_start} {detail_end}
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from . import settings_store

KEY_TITLE = "dashboard.notes_title"
KEY_SUBTITLE = "dashboard.notes_subtitle"
KEY_BODY = "dashboard.notes_body"

DEFAULT_TITLE = "四、数据口径与注意事项"
DEFAULT_SUBTITLE = "读图前请先确认"

# 一行一条，前台渲染成 <li>
DEFAULT_BODY = "\n".join(
    [
        "统计范围：月度汇总覆盖 {month_start} – {month_end}（{month_count} 个月），"
        "明细记录为 {detail_start} – {detail_end}；顶部月份筛选会同时作用于 KPI、图表和充电行为分析。",
        "数据来源：月报截图经 OCR 识别或后台手工录入，提供行驶里程、HEV 里程、驾驶时长、"
        "行驶耗电/耗油及 APP 参考费用；充电订单截图、加油机照片经 OCR 识别或手工录入，"
        "分别形成充电明细和加油明细。",
        "月报指标：月度行驶里程、HEV 里程、驾驶时长、行驶耗电、行驶耗油、APP 费用均取自月报；"
        "EV 里程 = 总里程 − HEV 里程；月度百公里电耗 = 行驶耗电 ÷ EV 里程 × 100，"
        "月度百公里油耗 = 行驶耗油 ÷ HEV 里程 × 100。",
        "月度充电量与费用：充电量 = 当月充电明细电量合计，充电金额 = 充电明细金额合计，"
        "加油金额 = 加油明细金额合计；油电总费用 = 充电金额 + 加油金额；"
        "没有对应明细时为空，不按 0 计算。",
        "哨兵耗电 = 充电量 − 行驶耗电，为推算值，不是实测值；结果可以为负数，"
        "表示当月充电量小于行驶耗电（如使用电池存量或存在未计入账本的充电）。",
        "累计指标：累计行驶里程、驾驶时长、EV/HEV 里程、行驶耗电、行驶耗油、充电量、油电总费用，"
        "分别对筛选范围内的月度汇总求和；驾驶时长月均为有值月份的平均值。",
        "里程占比：EV 占比 = EV 里程 ÷ 总里程 × 100，HEV 占比 = HEV 里程 ÷ 总里程 × 100；"
        "总里程为 0 时显示「—」。",
        "百公里电耗/油耗 KPI：按筛选范围内总量加权计算"
        "（行驶耗电 ÷ EV 里程 × 100、行驶耗油 ÷ HEV 里程 × 100），不是月度数值的算术平均；"
        "分母为 0 时显示「—」。",
        "每公里成本：EV 每公里成本 = 充电金额 ÷ EV 里程，混动每公里成本 = 加油金额 ÷ HEV 里程，"
        "平均每公里成本 = 油电总费用 ÷ 总行驶里程；均按里程口径分摊，仅作量级对照。",
        "APP 总费用：取自月报的 App 估算「总费用」，与账本「油电总费用」口径不同，"
        "仅作对照，不参与费用累加。",
        "充电 / 加油次数：按筛选月份内的充电、加油明细逐条计数；充电行为分析也基于这些明细，"
        "其中时段均价在样本少于 3 次时不显示，散点相关系数在样本少于 3 个时不计算。",
        "空值与颜色：没有数据的指标显示「—」，折线在空值处断开；蓝 = 电/纯电，橙 = 油/混动，"
        "紫 = 综合费用与占比，绿 = App 参考，青 = 行驶耗电，灰 = 哨兵/中性。",
    ]
)

TITLE_MAX_LEN = 40
SUBTITLE_MAX_LEN = 60
BODY_MAX_LEN = 6000

PLACEHOLDERS = (
    "month_start",
    "month_end",
    "month_count",
    "detail_start",
    "detail_end",
)


class NotesError(RuntimeError):
    """口径说明相关的可预期错误。"""


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    return cleaned or None


def read_notes(session: Session) -> dict:
    """读取当前文案（未设置时返回默认值）。"""
    return {
        "title": settings_store.get(session, KEY_TITLE) or DEFAULT_TITLE,
        "subtitle": settings_store.get(session, KEY_SUBTITLE) or DEFAULT_SUBTITLE,
        "body": settings_store.get(session, KEY_BODY) or DEFAULT_BODY,
        "default_title": DEFAULT_TITLE,
        "default_subtitle": DEFAULT_SUBTITLE,
        "default_body": DEFAULT_BODY,
        "placeholders": list(PLACEHOLDERS),
        "title_max_len": TITLE_MAX_LEN,
        "subtitle_max_len": SUBTITLE_MAX_LEN,
        "body_max_len": BODY_MAX_LEN,
    }


def update_notes(
    session: Session,
    *,
    title: str | None = None,
    subtitle: str | None = None,
    body: str | None = None,
) -> dict:
    """更新文案；不传的字段保持原值。"""
    if title is not None:
        cleaned = _clean(title)
        if not cleaned:
            raise NotesError("板块标题不能为空")
        if len(cleaned) > TITLE_MAX_LEN:
            raise NotesError(f"板块标题最长 {TITLE_MAX_LEN} 个字符")
        settings_store.set(session, KEY_TITLE, cleaned)

    if subtitle is not None:
        cleaned = _clean(subtitle) or ""
        if len(cleaned) > SUBTITLE_MAX_LEN:
            raise NotesError(f"副标题最长 {SUBTITLE_MAX_LEN} 个字符")
        settings_store.set(session, KEY_SUBTITLE, cleaned)

    if body is not None:
        cleaned = _clean(body) or ""
        if len(cleaned) > BODY_MAX_LEN:
            raise NotesError(f"正文最长 {BODY_MAX_LEN} 个字符")
        settings_store.set(session, KEY_BODY, cleaned)

    session.flush()
    return read_notes(session)


def reset_notes(session: Session) -> dict:
    """恢复默认文案。"""
    settings_store.delete(session, KEY_TITLE)
    settings_store.delete(session, KEY_SUBTITLE)
    settings_store.delete(session, KEY_BODY)
    session.flush()
    return read_notes(session)
