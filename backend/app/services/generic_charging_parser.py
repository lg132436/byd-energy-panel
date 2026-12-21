"""通用充电订单解析器：按「标签别名表 + 就近取值」抽取字段。

为什么需要它
-----------
`charging_parser.py`（石化易电）与 `echarge_parser.py`（E充电）是**两套硬编码版式**，
只能解析这两种平台。识别特征管理里已经有 12 条规则、能判断出十几种版式，
但「规则」和「解析器」之间没有联动，导致「认得出版式却抽不出字段」。

本模块承担**通用打底**：一张图只要是「标签 + 值」结构（十几种充电 App 都是），
就能抽出字段；结构特殊的平台用 `PLATFORM_TWEAKS` 做小幅特例，
而不是再写一整套解析器。

三条铁律（任务书 8.1 / 项目记忆 M-01 / M-29）
-------------------------------------------
* **不猜测**：识别不到就是 None。绝不用「当前年份」「按比例推算」之类兜底。
* **不自动修正**：只有已确认的系统性误读才处理（如「丨」被读成 `1`）。
* **paid_amount 恒为 None**：用户 2026-11-14 明确「paid_amount 字段不是给程序
  写入用的」。页面上的「实付金额 / 实际支付」只作勾稽校验，绝不写这个字段。

取值位置
-------
同一张截图里，「标签」与「值」的相对位置有三种，三种都要支持：

    A 值在下一行（最常见）        订单总额
                                  23.03元

    B 标签与值同一行              总充电度数：26.14度
                                  订单编号：20260406765654305001

    C 值在上一行（少见版式）      23.03元
                                  订单总额

靠 `value_parser`（金额 / 电量 / 时长 / 时间解析）做**类型校验**，
避免把相邻字段的值误取过来（例：`电费` 的下一行是 `服务费`，不是金额）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

# ---------------------------------------------------------------------------
# 正则
# ---------------------------------------------------------------------------

#: 金额：`￥12.73` / `12.73元` / `¥ 12.73` / `-￥3.00`
RE_MONEY = re.compile(r"-?\s*[￥¥]\s*(-?\d+(?:\.\d+)?)|(-?\d+(?:\.\d+)?)\s*元")

#: 纯数字行（金额行被 OCR 拆成「12.73」单独一行时）
RE_NUM_ONLY = re.compile(r"^-?\d+(?:\.\d+)?$")

#: 电量：`17.2900kW·h(度)` / `18.806度` / `32.839kWh（度）` / `20.6800度`
RE_KWH = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:kW\s*[·.．]?\s*h|kWh|kwh|KWH|度)",
)

#: 4 位年份的日期（`2026-01-01` / `2026/01/27` / `2026年01月01日`）
RE_DATE4 = re.compile(r"(20\d{2})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})\s*日?")

#: 2 位年份的点分隔日期（星星充电：`26.03.07 19:10:17`）
RE_DATE2 = re.compile(r"(?<![\d.])(\d{2})\s*\.\s*(\d{1,2})\s*\.\s*(\d{1,2})(?![\d.])")

#: 只有月日（石化易电 / 驴充充 / 特来电）
RE_DATE_MD = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日")

#: 只有「月-日 时:分:秒」（新电途 `05-17 10:10:33` / `05-1710:18:35`）。
#: 必须放在 RE_DATE4 之后判断（4 位年份的日期先匹配），否则会被误看成月日。
#: 日期与时刻被 OCR 挤在一起：`2026-05-3000:08`（日期后直接跟时间）
#:
#: ⚠ 2026-12-10（订单 #153）：原文是
#:       开始充电
#:       2026-05-2923:47 SOC19%     ← 日期与时间之间没有空格
#:       结束充电
#:       2026-05-3000:08SOC79%      ← 同上，且后面还紧跟 SOC
#:
#:   原来只认带空格的写法，于是时间只能从别处猜，
#:   结果 end 猜成了次日 00:00:00。
RE_DATE4_TIME_GLUED = re.compile(
    r"(\d{4})-(\d{1,2})-(\d{1,2})\s*(\d{1,2}):(\d{2})(?::(\d{2}))?(?!\d)"
)

RE_DATE_MD_DASH = re.compile(
    r"(?<![\d-])(\d{1,2})-(\d{1,2})\s*(\d{1,2}):(\d{2})(?::(\d{2}))?(?!\d)"
)

#: 时分秒
RE_TIME = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?::(\d{2}))?(?!\d)")

#: 时长：`35分钟` / `00时43分` / `1小时6分钟` / `5分5秒` / `22分钟4秒` / `26分`
RE_DURATION = re.compile(
    r"(?:(\d+)\s*(?:小时|时))?\s*(\d+)\s*(?:分钟|分)(?:\s*(\d+)\s*秒)?"
)

#: 时长写成 `HH:MM:SS` / `HH:MM`（理想 5C、部分新势力 APP 这种写法）
#:
#: ⚠ 2026-12-10：订单 #242 原文是
#:       充电时长
#:       00:25:22
#:   而 `RE_DURATION` 只认「X小时Y分钟」，`00:25:22` 一个都匹配不上 →
#:   时长退回按起止时间算。偏偏那张图的结束时间被 OCR 读错
#:   （`22:01:15` → `02:01:15`），于是算出 **-1174.63 分钟** 这种荒唐值。
#:
#:   所以必须支持「冒号分隔的时长」——它比起止时间更可靠：
#:   时长是页面直接写的数字，不依赖对起止时间的识别。
RE_DURATION_CLOCK = re.compile(r"(?<!\d)(\d{1,3}):(\d{2})(?::(\d{2}))?(?!\d)")

#: SOC 单值
RE_SOC = re.compile(r"(?:SOC|soc|SoC)\s*(\d{1,3})\s*%")

#: SOC 区间（带百分号）：`7% →95%` / `49%->100%` / `52%->100%`
RE_SOC_RANGE = re.compile(r"(\d{1,3})\s*%\s*(?:→|->|－|-|~|～|至)\s*(\d{1,3})\s*%")

#: SOC 区间（不带百分号，高德那种 `13到100`）
RE_SOC_RANGE_BARE = re.compile(r"(?<!\d)(\d{1,3})\s*到\s*(\d{1,3})(?!\d)")

#: 行内「标签：值」的分隔符
RE_LABEL_SEP = re.compile(r"[:：]")

#: 补丁 2（2026-11-27）：裸时间 + 起/止后缀。
#:
#: 石化易电等版式的时间行没有「充电开始时间」标签，只有：
#:     `10:50起`      → 开始时间
#:     `11:44 止`     → 结束时间
#: 允许「起/止」前后有空格，也允许行首有少量噪声（OCR 常把图标读成符号）。
RE_BARE_TIME_SUFFIX = re.compile(r"^[^\d]{0,3}(\d{1,2}):(\d{2})\s*([起止])")



# ---------------------------------------------------------------------------
# 标签别名表（顺序即优先级）
# ---------------------------------------------------------------------------

#: 订单总额。**按 M-29：OCR 识别的总金额永远写 total_amount。**
#:   * `订单总额 / 订单总金额` 最明确；
#:   * `实付总费用`（星星）= 电费 + 服务费，就是订单总额；
#:   * `应付金额`（高德）在 `实付金额` 之前 —— 高德有「红包抵扣」，
#:     与石化易电「订单总额 vs 实付金额」同构：取抵扣前的金额做总额；
#:   * `实付金额 / 实际支付 / 已支付金额` 靠后，只在没有更明确的总额标签时兜底。
TOTAL_ALIASES = (
    "订单总金额", "订单总额", "订单金额",
    "实付总费用", "总金额", "总费用",
    "充电金额", "充电费用",
    "应付金额", "消费金额", "总计", "合计",
    "实付金额", "实际支付", "已支付金额",
)

ELEC_ALIASES = ("电费",)
SERVICE_ALIASES = ("服务费",)

#: 电量。`合计充电电量`（石化易电/云快充2025）、`充电度数`、`总充电度数`（高德/新电途X）
KWH_ALIASES = (
    "合计充电电量", "充电总度数", "总充电度数", "充电电量", "充电度数",
    "充电量", "电量",
)

START_ALIASES = ("充电开始时间", "开始充电时间", "充电开始", "开始时间", "开始", "起")
END_ALIASES = ("充电结束时间", "结束充电时间", "充电结束", "结束时间", "结束", "止")

#: 时长的**强别名**：语义明确，后面跟的一定是时长值。
#:
#: ⚠ 2026-12-10（订单 #106 计算出 356.18 分钟）：
#:   原来还有 `"用时"` 这个弱别名，但它在一类版式里是**「起/止」的分隔词**，
#:   不是时长标签。原文长这样：
#:
#:       2026年04月13日
#:       ·10分钟23秒      ← 真正的时长（10.38 分）
#:       05:45:48        ← 开始时刻
#:       用时            ← 这个"用时"夹在两个时刻中间，是分隔词！
#:       05:56:11        ← 结束时刻
#:       起 / 止
#:
#:   `_pick` 找到「用时」后向下取邻行，拿到 `05:56:11`，
#:   而我新加的 `RE_DURATION_CLOCK` 把它当成 5 小时 56 分 11 秒 = **356.18 分钟**。
#:
#:   根因：**时刻和「HH:MM:SS 时长」在外观上完全一样**，无法只靠文本区分。
#:   所以只对语义明确的别名（一定跟时长值）才允许冒号格式；
#:   `用时` 这种歧义大的别名只认带中文单位的（`10分钟23秒`）。
DURATION_STRONG_ALIASES = ("充电时长", "充电用时", "时长")

#: 时长的**弱别名**：可能是时长也可能是别的（如「起/止」分隔词），
#: 只接受带中文单位的写法（`10分钟` / `1小时6分`），不接受裸冒号时刻。
DURATION_ALIASES = DURATION_STRONG_ALIASES + ("用时",)

#: 订单编号标签。注意「高德订单编号」这种**渠道前缀 + 编号**的写法
#: （高德车服版式，2026-12-06）。
ORDER_NO_ALIASES = (
    "订单编号", "充电单号", "订单号", "充电订单号",
    "场站订单号", "运营商订单编号",
    # 高德车服：标签原文是「高德订单编号」（也会被 OCR 拆成「高德订单」+「编号」）
    "高德订单编号", "高德订单", "高德单号",
)

STATION_ALIASES = (
    "充电场站", "充电站名称", "电站名称", "充电站", "站点名称", "场站名称", "电站",
    "充电桩名称",
)

CHARGER_ALIASES = (
    "电桩编号", "桩编号", "充电设备编号", "充电枪编号", "枪编号",
    "终端编号", "终端名称", "充电终端", "设备编码", "电桩号",
    # ⚠ 2026-11-30 补：特来电用「充电终端」这个标签
    #   （Screenshot_20260528_000000：`充电终端` / `006号交流（4206890567206）》`）
    #   原来别名表里没有它，`charger_id` 一直是 None。
    #
    # ⚠ 不要加光秃秃的「终端」：它会把「终端信息」这个区块标题
    #   也当成标签，匹配出「信息」这种垃圾值（实测）。
    #   别名必须足够具体。
)

SOC_START_ALIASES = ("充电开始SOC", "开始SOC", "起始SOC")
SOC_END_ALIASES = ("充电结束SOC", "结束SOC", "终止SOC")


#: 字段标签全集（判断「这一行是不是别的字段的标签」）
_ALL_LABELS: frozenset[str] = frozenset(
    set(TOTAL_ALIASES) | set(ELEC_ALIASES) | set(SERVICE_ALIASES) | set(KWH_ALIASES)
    | set(START_ALIASES) | set(END_ALIASES) | set(DURATION_ALIASES)
    | set(ORDER_NO_ALIASES) | set(STATION_ALIASES) | set(CHARGER_ALIASES)
    | set(SOC_START_ALIASES) | set(SOC_END_ALIASES)
    | {
        "费用信息", "支付信息", "消费信息", "站点信息", "订单信息", "充电信息",
        "电站信息", "终端信息", "信用付信息", "个人账户", "辅助电源", "品牌信息",
        "支付方式", "支付时间", "个人钱包", "更多", "联系客服", "申请开票",
        "开发票", "去反馈", "详细", "展开", "收起", "完成", "已完成", "已支付",
        "正常结算", "已结束", "复制", "详情", "分时段明细", "运营商", "运营商订",
        "单编号", "编号", "终端名称", "订单来源", "开票单位", "开票电话",
        "充电车辆", "充电枪名称", "充电桩名称", "充电类型", "充电方式",
        "充电平均功率", "额定功率", "电枪类型", "电站类型", "充电枪ID",
        "停止原因", "实付", "预付费", "高德红包", "总优惠", "优惠金额",
        "卡券抵扣", "自动扣款", "服务提供", "发票服务", "服务热线",
        "订单状态", "电池检测", "写评论", "平台客服", "联系场站", "附近好站",
        "分享站点", "占桩费说明", "交易明细", "充电百分比", "下单日期",
        "充电时间", "充电运营商", "打开", "分享", "删除", "查看",
    }
)
_NORM_LABELS = frozenset("".join(x.split()) for x in _ALL_LABELS)

#: 真正「带值」的字段标签（不含已支付/正常结算/去评价这类按钮与状态文案）。
#: 用于识别「多个标签连排、值按顺序列在下方」的版式。
_FIELD_VALUE_LABELS: frozenset[str] = frozenset(
    x
    for group in (
        TOTAL_ALIASES, ELEC_ALIASES, SERVICE_ALIASES, KWH_ALIASES,
        START_ALIASES, END_ALIASES, DURATION_ALIASES,
        ORDER_NO_ALIASES, STATION_ALIASES, CHARGER_ALIASES,
        SOC_START_ALIASES, SOC_END_ALIASES,
    )
    for x in group
)
_NORM_FIELD_LABELS = frozenset("".join(x.split()) for x in _FIELD_VALUE_LABELS)


# ---------------------------------------------------------------------------
# 平台微调
# ---------------------------------------------------------------------------

#: 每个平台的少量特例。键是识别规则名（与 `ocr_layout_rules.name` 一致）。
PLATFORM_TWEAKS: dict[str, dict] = {
    # 高德车服：标签被 OCR 拆成「充电开始」+「时间」两行，值在第三行；
    # 电量与 SOC 挤在同一行（`13到100，31.422度，58`）。
    "高德车服": {
        "split_label_tail": "时间",
        "bare_soc_range": True,
    },
    # 新电途X（高德聚合页一行式版式）：无标签金额行、时间写在「充电时间：a～b」里。
    "新电途X": {
        "one_line_layout": True,
    },
    # 卫莱电+：站名单独一行、没有任何标签。
    "卫莱电+": {
        "station_freeform": True,
    },
    # 特来电：**不要**开 `order_no_strip_tail`（2026-11-30 移除）
    #
    # 原来这里开着这条规则，假设「订单号末尾粘了 OCR 噪声」。
    # 但实测语料里特来电的订单号**全部是 18 位**，一条不差：
    #
    #     202605059254307650口    ← 「口」是复制按钮后的 UI 噪声，不是数字
    #     202605113070981489
    #     202605256763212139口
    #     202605257074503027
    #
    # `_extract_order_no` 的 strip_tail 逻辑是
    # 「len>16 且 len 为偶数 → 取前 16 位」，于是 18 位全被砍成 16 位：
    #
    #     202605256763212139  →  2026052567632121   ❌ 少了两位真实数字
    #
    # 用户 2026-11-30 报的正是这个：「006号交流（4206890567206）」
    # 那张图的订单号被截断了。
    #
    # 所以特来电不再登记任何 tweak，走默认取全串。
    "特来电": {},
}


def _auto_tweaks(text: str) -> dict:
    """按内容自动识别特殊版式，不依赖规则名。

    为什么需要：识别规则可能判成 UNKNOWN（实测 7 张新电途X 全被判 UNKNOWN），
    但解析器仍应能提取字段 —— 这是「规则管分类、解析器管抽字段」的解耦要求。
    """
    tweak: dict = {}

    # 高德聚合页「一行式」版式：下单日期 + 充电时间区间 + 充电总度数
    if "下单日期" in text and "充电总度数" in text:
        tweak["one_line_layout"] = True

    # 新电途自家页面也有「总计 / 订单号：/ 05-17 10:10:33」这种紧凑版式
    if re.search(r"总计\s*[￥¥]", text) and re.search(r"订单号\s*[:：]", text):
        tweak.setdefault("one_line_layout", True)

    return tweak


@dataclass
class ParsedGenericOrder:
    """通用解析结果。字段名与 `ChargingOrder` 对齐。"""

    order_no: str | None = None
    charge_date: date | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    total_amount: float | None = None
    electricity_fee: float | None = None
    service_fee: float | None = None
    #: ⚠ 恒为 None（用户 2026-11-14：paid_amount 只允许人工写）
    paid_amount: float | None = None

    #: 页面上显示的「实付金额」（用户 2026-12-11）。
    #:
    #: ⚠ 严格区分两个概念：
    #:   · `paid_amount`  = **业务字段**，只允许人工写入。
    #:     自动入库永远不填（项目红线）。
    #:   · `displayed_paid` = **照片上写着的数字**，只作为提示信息，
    #:     不进业务表。编辑弹窗据此显示「图片上识别到：11.12」
    #:     + 绿色向下箭头，用户点一下才填入 `paid_amount`。
    #:
    #: 用户原话（ID86，高德红包）：
    #:   「拖入图片 没有识别到 高德红包的优惠。
    #:     所以没有提供 实付的下拉填入按钮」
    #:   「之前有约束 实付金额是不能程序自动填写的，
    #:     但这是编辑订单 拖入操作 应该要有绿色向下箭头。
    #:     如果是自动入库的话应该给异常通知。」
    #:
    #: 为什么单独开一个字段而不直接用 `paid_amount`：
    #:   那会破坏红线 —— 一旦有人把 `paid_amount` 从解析结果直接
    #:   写进业务表，就变成了「程序自动填实付」。
    #:   两个字段名不同，谁想越界都得先改名。
    displayed_paid: float | None = None

    #: 页面上的「优惠 / 红包」金额（如高德红包 -1.24）。
    #:
    #: 也只是提示信息，不进业务表。
    #: 用于让用户看懂「应付 12.36 – 红包 1.24 = 实付 11.12」这段关系。
    displayed_discount: float | None = None
    energy_kwh: float | None = None
    unit_price: float | None = None
    duration_minutes: float | None = None
    start_soc: float | None = None
    end_soc: float | None = None
    soc_delta: float | None = None
    station_name: str | None = None
    charger_id: str | None = None

    #: 本次用的平台微调（None 表示纯通用）
    platform: str | None = None
    #: 每个字段从哪个标签取到，便于人工核对（不进业务表）
    sourced: dict = field(default_factory=dict)

    #: ⭐ 结束 SOC 被「充电结束方式」修正时的**原值**（None 表示未修正）
    #:
    #: 用户 2026-11-30：`结束充电，SOC达到100%` 说明实际是在 100% 停的，
    #: 而 `充电结束SOC` 显示 99 只是后台没刷新。
    #: 修正后原值记在这里，服务层据此发「已修正」通知留痕。
    #: 不进业务表 —— 业务表只存修正后的正确值。
    soc_corrected_from: float | None = None

    warnings: list[str] = field(default_factory=list)
    missing_fields: list[str] = field(default_factory=list)
    raw_text: str = ""

    def mapped_fields(self) -> dict:
        return {
            "order_no": self.order_no,
            "charge_date": self.charge_date,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "total_amount": self.total_amount,
            "electricity_fee": self.electricity_fee,
            "service_fee": self.service_fee,
            "paid_amount": self.paid_amount,
            "energy_kwh": self.energy_kwh,
            "unit_price": self.unit_price,
            "duration_minutes": self.duration_minutes,
            "start_soc": self.start_soc,
            "end_soc": self.end_soc,
            "soc_delta": self.soc_delta,
            "station_name": self.station_name,
            "charger_id": self.charger_id,
        }

    def to_extension(self) -> dict:
        """扩展字段（主表无对应列）。

        ⚠ 用户 2026-11-17（M-49）已明确：**不再写进 note**。
        保留这个方法只为兼容既有调用方，`charging_ingest` 不调用它。
        """
        return {"source": "generic_ocr", "platform": self.platform}


# ---------------------------------------------------------------------------
# 取值工具
# ---------------------------------------------------------------------------


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in (text or "").split("\n")]


def _norm(s: str) -> str:
    return "".join((s or "").split())


def _money_of(s: str | None) -> float | None:
    """把一段文本解析成金额；不是金额则返回 None。

    ⚠ 修补丁 3b（2026-11-27）：**拒绝单价**。

    特来电的版式是：
        `电费0.6782元/度`      ← 这是**单价**，不是电费
        `￥7.81`               ← 这才是电费
    旧逻辑会对 `电费0.6782元/度` 取到 0.6782，把单价当成电费写库
    （实测 220 张里 3 个字段精度超 2 位，全是这个原因）。

    规则：带「/度」或「元/度」字样的，一律视为单价，返回 None。
    """
    if not s:
        return None
    # 单价（xxx元/度、xxx元/kWh、xxx元每度）→ 不是金额
    if re.search(r"元\s*/\s*(?:度|kWh|kwh|kW·h)", s) or re.search(r"元每度", s):
        return None
    m = RE_MONEY.search(s)
    if m:
        return float(m.group(1) if m.group(1) is not None else m.group(2))
    t = s.strip()
    if RE_NUM_ONLY.match(t):
        return float(t)
    return None


def _kwh_of(s: str | None) -> float | None:
    """把一段文本解析成电量（度）；不是电量则返回 None。"""
    if not s:
        return None
    m = RE_KWH.search(s)
    return float(m.group(1)) if m else None


def _hm_of(s: str | None) -> tuple[int, int, int] | None:
    """把一段文本解析成 (时, 分, 秒)；不合法返回 None。"""
    if not s:
        return None
    m = RE_TIME.search(s)
    if not m:
        return None
    h, mi, sec = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    if not (0 <= h <= 23 and 0 <= mi <= 59 and 0 <= sec <= 59):
        return None
    return h, mi, sec


def _strip_label(line: str, labels: tuple[str, ...]) -> tuple[str, str] | None:
    """若这一行以某个别名开头，返回 (别名, 标签后面的剩余内容)。

    `总充电度数：26.14度` + `总充电度数` → (`总充电度数`, `26.14度`)
    整行等于别名时剩余内容为空串。
    """
    t = line.strip()
    for label in labels:
        if not t.startswith(label):
            continue
        rest = t[len(label):]
        rest = re.sub(r"^[\s:：·]+", "", rest)
        return label, rest
    return None


#: 「时段收费明细」段落的起始标签（高德车服 / 库仑充电）
_PERIOD_SECTION_START = ("时段收费明细", "时段明细", "分时计费明细", "分段计费明细")

#: 段落结束标志（出现这些就是下一个区块了）
_PERIOD_SECTION_END = (
    "收起全部", "收起", "订单信息", "订单编号", "运营商订", "充电开始",
    "高德订单", "费用信息",
)

#: 段内「总充电度数：12.33度」——注意这里是**每段各自的电量**，必须累加
_RE_PERIOD_KWH = re.compile(r"总充电度数\s*[：:]\s*(\d+(?:\.\d+)?)\s*(?:度|kWh|kwh|kW·h)")

#: 段内「充电时长：17分钟」
_RE_PERIOD_DUR = re.compile(r"充电时长\s*[：:]\s*(?:(\d+)\s*小时)?\s*(\d+)\s*分钟")

#: 段内「电费（￥0.43/度）：￥5.32」
#:
#: ⚠ 关键：括号里是**单价**，冒号后才是**该段电费**。
#:   正则必须跳过括号，只抓冒号后的金额 ——
#:   否则 `_money_of` 会先看到 `0.43`（实测 #6 的 electricity_fee=0.43）。
_RE_PERIOD_ELEC = re.compile(
    r"电费\s*(?:[（(][^）)]*[）)])?\s*[：:]\s*[￥¥]?\s*(\d+(?:\.\d+)?)"
)
_RE_PERIOD_SERVICE = re.compile(
    r"服务费\s*(?:[（(][^）)]*[）)])?\s*[：:]\s*[￥¥]?\s*(\d+(?:\.\d+)?)"
)


def _period_detail_segment(lines: list[str]) -> list[str]:
    """取出「时段收费明细」那一段的行（不含段外内容）。

    为什么必须限定范围（2026-12-06）：
      段外的「电费 ￥13.32」是**合计**，段内的「电费（￥0.43/度）：￥5.32」
      是**分时段**。混在一起会重复计算 —— 合计被当成一段再加一次。

    Returns:
        段内行列表；没有这个版式时返回空列表。
    """
    start = None
    for i, line in enumerate(lines):
        t = _norm(line)
        if any(t.startswith(s) for s in _PERIOD_SECTION_START):
            start = i + 1          # 从标签**下一行**开始
            break
    if start is None:
        return []

    seg: list[str] = []
    for line in lines[start:]:
        t = _norm(line)
        if any(t.startswith(e) for e in _PERIOD_SECTION_END):
            break
        seg.append(line)
    return seg


def _sum_period_details(
    seg: list[str],
) -> tuple[float | None, float | None, float | None, float | None]:
    """把「时段收费明细」段内的电量 / 时长 / 电费 / 服务费**分别累加**。

    用户 2026-12-06：
        「充电量和时长识别错误（没有累加）。电费和服务费识别正确（多组累加）。」

    ⚠ 电量与时长原来只取第一段（`_pick` 只返回第一个匹配），
      而电费/服务费因为每段都有独立标签，`_pick` 恰好逐段命中 ——
      但那样也不对：如果段数变了，取到的仍是第一个。

    这里统一按「段内全部相加」处理，四项口径一致。

    Returns:
        (电费合计, 服务费合计, 电量合计, 时长合计)；某项没有则 None。
    """
    if not seg:
        return None, None, None, None

    kwh_vals: list[float] = []
    dur_vals: list[float] = []
    elec_vals: list[float] = []
    service_vals: list[float] = []

    for line in seg:
        t = _norm(line)
        m = _RE_PERIOD_KWH.search(t)
        if m:
            kwh_vals.append(float(m.group(1)))
            continue
        m = _RE_PERIOD_DUR.search(t)
        if m:
            hours = float(m.group(1) or 0)
            mins = float(m.group(2) or 0)
            dur_vals.append(hours * 60 + mins)
            continue
        m = _RE_PERIOD_ELEC.search(t)
        if m:
            elec_vals.append(float(m.group(1)))
            continue
        m = _RE_PERIOD_SERVICE.search(t)
        if m:
            service_vals.append(float(m.group(1)))
            continue

    def total(vals: list[float], nd: int) -> float | None:
        return round(sum(vals), nd) if vals else None

    return (
        total(elec_vals, 2),
        total(service_vals, 2),
        total(kwh_vals, 5),
        total(dur_vals, 2),
    )


def _pick(
    lines: list[str],
    aliases: tuple[str, ...],
    value_parser,
    *,
    max_look: int = 2,
) -> tuple[object, str | None]:
    """按别名优先级取第一个「值能被 value_parser 解析」的结果。

    取值位置（三种都支持）：
        A 标签下一行      B 标签同行      C 标签上一行

    ⚠ 2026-12-02 补强：向下找值时**遇到别的标签就停**。
    案发（Screenshot_20261202_000000，石化易电）：

         6  16.22元         ← 真正的订单总额（在**上方**）
         7  订单总额         ← 标签
         8  电费            ← 另一个字段的标签
         9  12.04元         ← 电费的值
        10  服务费
        11  4.18元
        12  16.22元         ← 实付

    原来 `max_look=2` 会看到第 9 行的 `12.04元`，把**电费**当成订单总额
    （结果 total_amount=12.04，而真实是 16.22）。

    判据：向下第 1 步如果撞到另一个「已知标签」（电费/服务费/充电量…），
    说明本标签下面没有自己的值 → 立即停止向下，转去试「上一行」。

    Returns:
        (值, 命中的标签)；都没取到返回 (None, None)。
    """
    # 所有会「抢值」的标签集合（本模块里用到的字段标签）
    other_labels = (
        TOTAL_ALIASES + ELEC_ALIASES + SERVICE_ALIASES
        + CHARGER_ALIASES + STATION_ALIASES
        + ("充电时长", "时长", "订单编号", "充电单号", "充电开始时间",
           "充电结束时间", "开始SOC", "结束SOC", "充电开始SOC", "充电结束SOC",
           "合计充电电量", "充电电量", "充电度数", "实付金额", "实付",
           "支付方式", "终端名称", "电桩编号")
    )

    def is_other_label(text: str, exclude: str) -> bool:
        """这一行是不是**别的**字段的标签。"""
        t = (text or "").strip()
        if not t:
            return False
        for lb in other_labels:
            if lb == exclude:
                continue
            if t == lb or t.startswith(lb):
                return True
        return False

    for label in aliases:
        for i, line in enumerate(lines):
            hit = _strip_label(line, (label,))
            if hit is None:
                continue
            _label, rest = hit
            if rest:
                value = value_parser(rest)
                if value is not None:
                    return value, label
            for step in range(1, max_look + 1):
                j = i + step
                if j >= len(lines):
                    break
                # ⚠ 撞到别的标签就停：说明本标签下面没有值，
                #   继续往下会抢走别人的值（实测把「电费」当成「订单总额」）
                if is_other_label(lines[j], label):
                    break
                value = value_parser(lines[j])
                if value is not None:
                    return value, label
            j = i - 1
            if j >= 0:
                value = value_parser(lines[j])
                if value is not None:
                    return value, label
    return None, None


def _looks_like_other_label(s: str) -> bool:
    """这一行是不是别的字段标签（而不是值）。"""
    return _norm(s).rstrip(":：") in _NORM_LABELS


def _is_value_like(s: str) -> bool:
    """这一行像不像「值」而不是标签。"""
    if not s.strip():
        return False
    if _looks_like_other_label(s):
        return False
    if RE_MONEY.search(s) or RE_KWH.search(s):
        return False
    if len(s) > 60:
        return False
    return True


#: 订单号跨行拼接时，遇到这些行就停（它们是下一个业务标签）
_ORDER_JOIN_STOP = frozenset({
    "费用信息", "电费", "服务费", "桩编号", "电桩编号", "活动抵扣",
    "实际支付", "实付金额", "订单总额", "充电信息", "终端信息",
})

#: 跨行拼接时允许跳过的装饰字符（OCR 噪声）
_ORDER_JOIN_NOISE = frozenset({"D", "O", "o", "口", "|", "丨", "-", "—", "·"})


def _join_order_no_lines(lines: list[str], start: int) -> str | None:
    """把「订单编号」标签下方的多段数字拼成一个订单号。

    ⚠ 2026-11-27 补强（双跑对比发现通用解析器比专用差 22 处）：

    E充电的订单号在图上被拆成 2~3 段，中间还可能夹 OCR 噪声：

        订单编号
        42407212167670349226      ← 第一段
        D                          ← 装饰字符
        082430387630               ← 第二段
        桩编号

    专用解析器（`echarge_parser._parse_order_no`）会拼接成 32 位，
    通用解析器只取了第一段（21 位）—— **少了一半，是错的**。

    拼接规则（保守）：
      · 从标签下一行开始，最多看 5 行
      · 纯数字行 → 整段收下
      · 装饰字符 → 跳过
      · 遇到业务标签 → 立即停
      · 其他行 → 尝试抽出其中的数字；抽不出就停

    Returns:
        拼接后的数字串；不足 16 位返回 None（避免把碎片当订单号）。
    """
    parts: list[str] = []
    for j in range(start + 1, min(len(lines), start + 6)):
        cand = lines[j].strip()
        if not cand:
            continue
        if cand in _ORDER_JOIN_STOP or _looks_like_other_label(cand):
            break
        if cand.isdigit():
            parts.append(cand)
        elif cand in _ORDER_JOIN_NOISE:
            continue
        else:
            # ⚠⚠ 2026-12-13（用户 #2）：拼接前必须先剥掉「丨+复制」标记。
            #
            #   原来直接 `re.sub(r"\D", "", cand)` 把所有非数字删掉，
            #   于是 `25112247658107611复制` → `25112247658107611`（含误读的 1），
            #   拼到已有的 16 位后面变成 33 位 —— 比不拼还错。
            cand = _clean_copy_mark(cand)
            if not cand.strip():
                break
            digits = re.sub(r"\D", "", cand)
            if digits and len(digits) >= 6:
                parts.append(digits)
            else:
                break

    if not parts:
        return None
    joined = "".join(parts)
    return joined if len(joined) >= 16 else None


def _extract_order_no(
    lines: list[str], warnings: list[str], *, strip_tail: bool = False
) -> str | None:
    """订单编号：**只认「订单编号」等标签后的数字，绝不跨字段兜底**。

    ⚠ 补丁 1（2026-11-27）：删除「无标签就抓任意 `复制` 行」的兜底。

    为什么删（实测 220 张发现的事故）：
      石化易电有 17 张截图顶部被裁，只有「电桩编号」没有「订单编号」。
      旧逻辑找不到标签就退而取「含『复制』的行」→ 结果把**桩号**当成了订单号：

          order_no   = '4601709892369411'
          charger_id = '4601709892369411'   ← 完全相同

      这个错误极难被发现：值确实在原文里（「原文可回查」拦不住）、
      界面显示是个正常的 16 位数字，只有跟桩号对比才能看出。

      后果：订单号是假的 → 去重失效（多张图相同 order_no）→ 无法对账。

    新原则：**宁可留空，绝不填错**。取不到就返回 None，走「待补全」流程。
    这符合任务书 8.1「不猜测、不编造」。

    ⚠ 补丁 1b（2026-11-27）：支持「标签连排、值在下面」的版式。

    云快充2025 是这样（两个标签连续两行，值再往下）：
        订单编号
        电桩编号
        2512011672987251自      ← 这是订单号
        3201101218905001自      ← 这是桩号
    所以标签后第 1 行可能是**另一个字段的标签**，要跳过它继续往下找。

    ⚠ 补丁 3（2026-12-06）：支持「标签被 OCR 拆成两行」的版式。

    高德车服实测（订单 #4 / #6，用户报「订单号无法识别」）：

        高德订单                    ← 标签上半截
        163007892789614507676964复制  ← 值
        编号                        ← 标签下半截

        「高德订单」+「编号」拼起来才是完整标签；同理
        「运营商订」+「单编号」= 「运营商订单编号」。

    原实现只按**单行** `startswith` 匹配完整标签，
    这两半各自都不匹配任何别名 → 整条订单号丢了 → 留空转人工。

    修法：值取到后，**回看上一行 + 当前行前半段**，
    若拼起来能组成某个完整别名，就认为标签成立。
    """

    def _label_by_two_lines(lines: list[str], i: int) -> bool:
        """第 i 行是否是「被拆成两半的别名」的后半截。

        判据：`lines[i-1]` 与 `lines[i]`（或其前缀）拼起来能组成完整别名。
        """
        if i == 0:
            return False
        prev = _norm(lines[i - 1])
        cur = _norm(lines[i])
        if not prev or not cur:
            return False
        for alias in ORDER_NO_ALIASES:
            for cut in range(2, len(alias) - 1):
                head, tail = alias[:cut], alias[cut:]
                if prev.endswith(head) and cur.startswith(tail):
                    return True
        return False
    def clean(s: str) -> str:
        """剎掉行尾的「丨 + 复制」标记。

        ⚠⚠ 2026-12-13（用户 #2）：「订单号识别错误 图片：25112247658107611，
          实际是 2511224765810761|复制」

        根因：原来的字符类是 `[丨|I]?`，**漏了数字 `1`**。
          而实测语料（见 docs/数据库结构说明.md 第三节）里，
          「丨」被 OCR 读成数字 `1` 是**最常见**的情况：

              26022552723232541复制    ← 16 位真号 + 「丨」读成 1 + 「复制」
              → clean() 只删了「复制」，留下了那个 `1` → 多一位

        ⚠ 与验证层 `ocr_validation._COPY_MARK_RE` 对齐：
          它用的是 `[丨|I1l!¦]?`（含 `1`），所以验证层能发现这个错、
          但解析器自己没修，两处行为不一致。

        ⚠ 为什么这里可以安全地吃掉 `1`：
          正则要求它**紧跟「复制」**（`?复制` 的前一个字符）。
          真实订单号末位不会紧跟「复制」，所以不会误伤。
        """
        return _clean_copy_mark(s or "", warnings).strip()

    for i, line in enumerate(lines):
        hit = _strip_label(line, ORDER_NO_ALIASES)
        if hit is None:
            # ⚠ 补丁 3（2026-12-06）：「值在上、标签拆成两半在下」的版式。
            #
            #   高德车服实测：
            #       高德订单                        ← 标签上半截
            #       163007892789614507676964复制    ← 值（当前行 i-1）
            #       编号                            ← 标签下半截（当前行 i）
            #
            #   此时第 i 行本身不是完整别名 → `_strip_label` 返回 None，
            #   但 `_label_by_two_lines` 能识别出「上一行+这一行」构成完整标签，
            #   于是把**上一行**的数字当作订单号。
            if i >= 1 and _label_by_two_lines(lines, i):
                cand = clean(lines[i - 1])
                m_prev = re.search(r"\d{10,}", cand)
                if m_prev:
                    digits = m_prev.group(0)
                    warnings.append(
                        f"订单编号标签被 OCR 拆成两行"
                        f"（「{_norm(lines[i-1])}」+「{_norm(line)}」），"
                        f"按上一行的数字取值。"
                    )
                    return digits
            continue
        _label, rest = hit
        m = re.search(r"\d{10,}", clean(rest))
        if not m and i + 1 < len(lines):
            # 补丁 1b：跳过中间夹着的其他字段标签（最多 2 行）
            for j in range(i + 1, min(len(lines), i + 3)):
                cand = lines[j].strip()
                if _looks_like_other_label(cand):
                    continue
                m = re.search(r"\d{10,}", clean(cand))
                if m:
                    break
        if m:
            digits = m.group(0)

            # ⚠ 2026-11-27 补强：跨行拼接（E充电等平台）
            #
            # 只在「本行/本段不是完整订单号」时才尝试拼接：
            # 若当前段已经 >= 28 位，基本就是完整号了，不必再拼（避免多拼）。
            # 拼接结果比当前段更长才采用 —— 只增加信息，不会缩短。
            if len(digits) < 28:
                joined = _join_order_no_lines(lines, i)
                if joined and len(joined) > len(digits) and joined.startswith(digits):
                    warnings.append(
                        f"订单编号跨行拼接：{len(digits)} 位 → {len(joined)} 位"
                        f"（图上是分行显示，已合并）"
                    )
                    digits = joined

            if strip_tail:
                # 特来电：编号末尾常粘 OCR 噪声（被读成数字），偶数位取前 16 位
                if len(digits) > 16 and len(digits) % 2 == 0:
                    warnings.append(
                        f"订单编号识别到 {len(digits)} 位，末尾疑为 OCR 噪声，已取前 16 位。"
                    )
                    digits = digits[:16]
            return digits

    # 补丁 1：这里原本有一段「无标签时抓任意『复制』行」的兜底，已删除。
    # 该兜底会把桩号/终端编号误当订单号，见 docstring。
    warnings.append("未识别到订单编号（截图可能未包含顶部区域），留空待人工补全。")
    return None


#: 桩号的常见标准长度（实测分布）。
#: 石化易电/云快充 16 位、E充电 16 或 21 位、新电途 14 位等。
#: 只用来判断「多出来的 1 位是不是丨误读」，不作为强制校验。
#: 订单号的常见长度（实测分布，2026-12-13 统计 259 条）。
#:
#:     16 位 149 条  ← 石化易电 / 云快充（主流）
#:     20 位  12 条  ← E充电
#:     24 位  15 条  ← 高德车服
#:     32/38/42 条   ← 其他平台
#:
#: ⚠ 用途：判断「末位那个 1 是真数字还是『丨』误读」。
#:   只有「剥掉后长度仍说得通」时才剥。
_ORDER_NO_PLAUSIBLE_LENS = frozenset(
    {15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 28, 30, 32, 36, 38, 40, 42}
)

#: 「复制」字面量（OCR 可能把它和编号粘在同一行）
_COPY_MARK_PLAIN = "复制"


def _clean_copy_mark(text: str, warnings: list[str] | None = None) -> str:
    """删掉行尾的「丨 + 复制」标记，但**不误伤真实的末位数字**。

    ⚠⚠ 2026-12-13（用户 #2）：「订单号识别错误 图片：25112247658107611，
      实际是 2511224765810761|复制」

    根因：原来的正则是 ``[丨|I]?\\s*复制``，**漏了数字 `1`**。
      而实测「丨」被读成 `1` 是最常见的情况。

    ⚠ 但不能简单往字符类里加 `1`！实测数据：
      库里有 **30 个订单号本来就以 `1` 结尾**（如 `...263001` / `...267001`），
      那些 `1` 是**真实数字**，不是「丨」。
      无条件吃掉会把 16 位真号变成 15 位（实测已踩过）。

    判据（两者都满足才吃掉末位的 `1/l/I/|/丨/!/¦`）：
      ① 剥掉后的长度**仍在** `_ORDER_NO_PLAUSIBLE_LENS` 里
      ② 原长度**不在**合理集合里，或剥掉后才变成主流长度（16 位）

    举例：
        25112247658107611复制  (17位) → 剥后 16 位（主流）→ ✅ 剥
        2511224765810761复制   (16位) → 剥后 15 位、且 16 已是主流 → ❌ 不剥
        20260406765654305001   (20位) → 剥后 19 位、且 20 已是标准 → ❌ 不剥
    """
    s = text or ""
    if _COPY_MARK_PLAIN not in s:
        return s

    # 第一步：先剥「丨/|/I/l/!/¦ + 复制」——这些不可能是订单号真实字符，安全
    cleaned = re.sub(r"[丨|Il!¦]\s*" + _COPY_MARK_PLAIN + r"$", "", s)
    if cleaned != s:
        return cleaned

    # 第二步：再考虑「1复制」——只有长度说得通才剥
    m = re.search(r"(\d+)1\s*" + _COPY_MARK_PLAIN + r"$", s)
    if m:
        head = m.group(1)          # 剥掉末位 1 之后的数字串
        full_len = len(head) + 1   # 原长度
        after_len = len(head)
        if after_len in _ORDER_NO_PLAUSIBLE_LENS and (
            full_len not in _ORDER_NO_PLAUSIBLE_LENS or after_len == 16
        ):
            # ⚠ 2026-12-13：自动修正必须留痕（用户 2026-12-13 测试要求）。
            #   否则以后查数据时只看到一个 16 位号，
            #   不知道原文写的是 17 位、也不知道是程序改的。
            if warnings is not None:
                # ⚠ 必须带「改前」「改后」的具体值：
                #   只说「17 位 → 16 位」查不出到底改了什么。
                #   用户以后对账时要能看到原始识别值。
                # ⚠ 末尾带上验证层的错误码 `order_no_pipe_misread`：
                #   原来这个修正是验证层做的，日志里会带这个 code；
                #   现在解析器提前修了，也要保留同一个标识，
                #   否则以后搜日志「哪些订单号被丨误读过」就搜不到了。
                warnings.append(
                    f"订单号末尾的「1」来自复制按钮分隔符「丨」被 OCR 误读"
                    f"（{head}1 → {head}，{full_len} 位 → {after_len} 位，已自动修正）"
                    f"[order_no_pipe_misread]"
                )
            return head

    # 第三步兜底：没有任何分隔符，只有「复制」两字粘在尾部 → 只剥掉它。
    #
    # ⚠ 这一步不动数字，所以不可能误伤订单号。
    if s.endswith(_COPY_MARK_PLAIN):
        return s[: -len(_COPY_MARK_PLAIN)]
    return s


CHARGER_STD_LENS = frozenset({14, 15, 16, 18, 20, 21, 22})

#: 「丨」被 OCR 读成这些字符（与 ocr_validation 保持同一套）
_PIPE_CHARS = "1lI|丨!¦"


def _strip_pipe_tail(value: str | None, raw_line: str | None = None) -> str | None:
    """去掉桩号末尾被误读成数字的「丨」。

    2026-11-27：双跑对比发现通用解析器比专用差 47 处，全部是同一形态：

        原文：电桩编号  4601614725018709丨复制
        OCR ：电桩编号  46016147250187091复制     ← 「丨」读成了 1
        专用解析器：4601614725018709（16 位，有截断逻辑）
        通用解析器：46016147250187091（17 位，直接取全串）

    ⚠ 2026-11-30 修正一个**误截**（Screenshot_20261116_000000）：
        原文 `4601343478587178丨复制`，真实号码就是 16 位 `4601343478587178`。
        旧逻辑看到「末位是 1 + 原行有复制 + 去掉末位是 15 位（也在标准集合）」
        就截成了 `460134347858717` —— 少了真实的一位。

      数据依据（语料 220 张，带「复制」标记的数字）：
        16 位 112 个  ← 主流，是**完整号码**
        17 位  55 个  ← 全部末位都是 `1`，即「16 位 + 丨误读」

      所以判据要收紧：
        **长度已经在标准集合里（如 16 位）就绝不截断** ——
        那是完整号码，末位 `1` 是真实数字，不是「丨」。

    判据（四条全满足才截断）：
      1. 纯数字
      2. 原文该行确实有「复制」（有复制按钮才可能粘连分隔符）
      3. 末位 ∈ `1 l I | 丨 ! ¦`
      4. **当前长度不在** `CHARGER_STD_LENS` 里（已经在标准长度就不动）
         且去掉末位后**在** `CHARGER_STD_LENS` 里

    Args:
        value: 已提取出的编号。
        raw_line: 该编号在原文中的**原始行**（用来判断有没有「复制」）。
            为 None 时**不截断**（没有证据就不动，避免误伤）。
    """
    if not value:
        return value
    # 没有原文行 / 原文行里没有复制标记 → 没有粘连证据，不动
    if not raw_line or "复制" not in raw_line:
        return value
    s = str(value).strip()
    if not s.isdigit():
        return value
    # ⚠ 关键：长度已经是标准的，说明这就是完整号码，绝不截
    if len(s) in CHARGER_STD_LENS:
        return value
    if s[-1] not in _PIPE_CHARS:
        return value
    head = s[:-1]
    if len(head) not in CHARGER_STD_LENS:
        return value
    return head


def _continuation_digits(
    lines: list[str], start: int, max_look: int = 3
) -> str:
    """从 `start` 行往下找「同一编号被折到下一行」的剩余数字。

    ⚠ 2026-11-30 新增。案发 `Screenshot_20260505_000000`（E充电）：

        24 桩编号
        25 017098563676129896500      ← 取了这一行就返回
        26 口                        ← OCR 噪声（复制按钮图标），跳过
        27 935                        ← 真实编号的后半段，被丢掉

    结果 `charger_id = 017098563676129896500`，少了 `935`。

    判据（保守，避免把无关数字拼进来）：
      · 只跳过**纯噪声行**（长度很短且不含字母数字的，如 `口`、`》`、`|`）
      · 只接受**纯数字**短片段（长度 2~8）—— 实测后半段就是几个数字
      · 最多往下看 `max_look` 行
      · 一旦遇到正常文本行（有中文/较长）立刻停，不继续往下抓

    Args:
        lines: 全部行。
        start: 从哪一行的**下一行**开始看（0-based）。
        max_look: 最多往下看几行。

    Returns:
        要续接的数字串（可能为空字符串）。
    """
    extra = ""
    for j in range(start + 1, min(start + 1 + max_look, len(lines))):
        text = (lines[j] or "").strip()
        if not text:
            continue
        # 纯数字短片段 → 续接（必须先判，否则会被下面的噪声判断吃掉）
        if text.isdigit() and 2 <= len(text) <= 8:
            extra += text
            continue
        # 只有「噪声字符」组成、且不含数字的行 → 跳过，继续看下一行
        #
        # ⚠ 这里**不能**复用 `_is_noise_token`：
        #   那个函数是给站名用的，判据里含 `A-Za-z0-9`（数字也算噪声），
        #   于是 `935` 会被当成噪声跳过 —— 正是这次的 bug。
        if _is_punct_noise(text):
            continue
        # 其它情况（正常文本）→ 停止，不要抓远处的数字
        break
    return extra


#: 是否「只由符号组成」（不含数字、不含汉字、不含拉丁字母）。
#:
#: ⚠ 不能用 `\w` 判断中文：Python 的 `re` 在 Unicode 模式下
#:   `\w` **包含中日韩字符**，`[^\w一-鿿]` 里的汉字范围就白写了。
#:
#: ⚠ 还有一层坑：`口`（U+53E3）虽然是**部首**，但它落在
#:   CJK 统一汉字区（`\u4e00-\u9fff`）里，按「含汉字」判断会当成正文。
#:   而实测 `口` 是复制按钮图标被 OCR 读出来的**噪声**，
#:   出现在编号中间（`0170501…` / `口` / `935`）。
#:   所以额外把这类「单字符部首」也算符号。
_NON_SYMBOL_RE = re.compile(r"[0-9A-Za-z\u4e00-\u9fff]")

#: 出现在编号中间时应当当作 UI 噪声的单字符（OCR 把图标读成了字）。
#: `口` 最常见（复制按钮的方框），其余是同类形态。
_NOISE_GLYPHS = frozenset("口■□▪▫●○◆◇★☆")


def _is_punct_noise(text: str) -> bool:
    """这一行是否只是标点/符号噪声（如 `口`、`》`、`|`、`^`）。

    ⚠ 与 `_is_noise_token` 的区别：
      那个是给**站名**用的，把数字和字母也算噪声（因为站名里不该有）。
      这里判断的是「编号折行中间夹的 UI 噪声」，
      **数字和字母必须排除在外** —— 它们可能是编号的一部分。
    """
    t = (text or "").strip()
    if not t:
        return True
    # 单字符且是已知的「图标误读」字形 → 噪声
    if len(t) == 1 and t in _NOISE_GLYPHS:
        return True
    # 含数字、拉丁字母或汉字 → 不是纯符号噪声
    return not bool(_NON_SYMBOL_RE.search(t))


def _extract_charger_id(lines: list[str], warnings: list[str] | None = None) -> str | None:
    """电桩编号 / 枪编号 / 终端编号 / 设备编码。

    ⚠ 2026-11-27 补强：加「丨误读成 1」的尾部截断（见 `_strip_pipe_tail`）。
    专用解析器一直有这层逻辑，通用解析器漏了，实测导致 47 张的桩号多一位。

    ⚠ 2026-11-30 补强：标签和值**顺序可能颠倒**，要回看上一行。
       分段识别（`ocr_engine.SPLIT_HEIGHT_THRESHOLD`）会改变行的顺序：

           旧（整图）           新（分段）
           41 电桩编号          41 4601343478587178丨复制
           42 4601343478587…    42 电桩编号

       原来只向下找值，标签在末尾时取不到 → `charger_id = None`。
       现在 `rest` → 下一行 → **上一行** 依次尝试。

    ⚠ 2026-11-30 再补强：编号可能被**折行**，后半段在下面几行。
       见 `_continuation_digits` 的说明（少了 `935` 那次）。
    """
    for label in CHARGER_ALIASES:
        for i, line in enumerate(lines):
            hit = _strip_label(line, (label,))
            if hit is None:
                continue
            _l, rest = hit
            # 标签连排、值在下（云快充类版式）：
            #
            #     订单编号
            #     电桩编号
            #     2512011672987251     ← 订单号
            #     3201101218905001     ← 桩号
            #
            # 原来只看「标签下一行」，把订单号当成了桩号，
            # 验证层报 order_no_is_charger_id（用户 2026-12-16 的 56/66）。
            if not rest.strip():
                run_start = i
                while (
                    run_start > 0
                    and _norm(lines[run_start - 1]) in _NORM_FIELD_LABELS
                ):
                    run_start -= 1
                run_end = i
                while (
                    run_end + 1 < len(lines)
                    and _norm(lines[run_end + 1]) in _NORM_FIELD_LABELS
                ):
                    run_end += 1
                if run_end > run_start:
                    offset = i - run_start
                    value_idx = run_end + 1 + offset
                    if value_idx < len(lines):
                        raw = lines[value_idx]
                        cleaned = _clean_copy_mark(raw).strip()
                        m = re.search(r"[0-9A-Za-z][0-9A-Za-z\-]{7,}", cleaned)
                        if m:
                            value = _strip_pipe_tail(m.group(0), raw)
                            return value
            candidates = [rest]
            if i + 1 < len(lines):
                candidates.append(lines[i + 1])
            # 回看上一行：值在标签之前（分段识别导致顺序颠倒）
            if i > 0:
                candidates.append(lines[i - 1])
            for cand_i, cand in enumerate(candidates):
                raw = cand or ""
                cleaned = _clean_copy_mark(raw).strip()
                m = re.search(r"[0-9A-Za-z][0-9A-Za-z\-]{7,}", cleaned)
                if not m:
                    continue
                value = m.group(0)
                # 传原行进去：函数内部会自己判断有没有「复制」证据
                fixed = _strip_pipe_tail(value, raw)
                if fixed != value:
                    if warnings is not None:
                        warnings.append(
                            f"电桩编号识别到 {len(value)} 位，末位疑似「丨」"
                            f"被误读成数字，已取前 {len(fixed)} 位：{fixed}"
                        )
                    value = fixed

                # ⚠ 折行续接：只对「标签后第一行/第二行」尝试，
                #   且只在值是**纯数字**时做（带字母的编号通常不会折行）。
                if value.isdigit():
                    if cand_i == 0 and rest.strip():
                        # 值就在标签那一行的后半段（`桩编号 0170…`）→ 从本行往下找
                        probe_from = i
                    elif cand_i == 1 and i + 1 < len(lines):
                        probe_from = i + 1
                    else:
                        probe_from = None

                    if probe_from is not None:
                        extra = _continuation_digits(lines, probe_from)
                        if extra:
                            value += extra
                            if warnings is not None:
                                warnings.append(
                                    f"电桩编号被折行，已把第 {probe_from + 1} 行"
                                    f"之后的数字续接上，共 {len(value)} 位。"
                                )
                return value
    return None


#: 站名末尾常粘连的「平台字段」文字。
#: 实测（2026-11-27 双跑对比 19 处）：E充电等版式把站名和平台信息挤在同一行：
#:     亥壬高速癸庚丑服务己充电站 (示例方向）国网桩扫码充电
#:     ↑ 站名到此为止                        ↑ 这些是平台字段，不属于站名
#: 专用解析器会正确切掉，通用解析器原样吃进去了。
_STATION_TAIL_NOISE = (
    "国网桩", "社会桩", "扫码充电", "直流桩", "交流桩", "超级快充",
    "充电信息", "终端信息", "辅助电源", "收起", "展开", "更多",
)


def _trim_station_tail(value: str | None) -> str | None:
    """从右往左砍掉站名末尾粘连的平台字段文字。

    只砍「明确属于平台字段」的词，不动站名本身。
    反复砍直到稳定（可能连着好几个，如「国网桩扫码充电」）。
    None / 空串原样返回（不制造空字符串）。
    """
    if not value:
        return value
    s = str(value).strip()
    changed = True
    while changed and s:
        changed = False
        for tok in _STATION_TAIL_NOISE:
            if s.endswith(tok) and len(s) > len(tok):
                s = s[: -len(tok)].strip()
                changed = True
                break
    return s


#: 站名拼接时视为「噪声」的字符集（含全角）。
#: 2026-11-30：`＜＜` 这种全角符号原来漏了，导致噪声被当站名拼进去。
_STATION_NOISE_CHARS_RE = re.compile(
    r"[A-Za-z0-9|丨!¦<>＞＜«»\"'`~@#$%^&*()_+=\[\]{};:,.?/\\·—–]"
)


def _is_noise_token(s: str) -> bool:
    """这一行像不像 OCR 噪声（而不是站点名的一部分）。

    为什么要单独判断（2026-11-30 用户报 Screenshot_20261116_000000）：
      分段识别会在重叠区产生噪声行，实测出现过 `OpEC`（就是「站」被读歪）。

    为什么不能只看「含字母」：
      `E充电` 这种噪声含「充」字，会被 `looks_like_station` 判成站名，
      进而被拼成 `…停车场充电E充电`。
      所以判据要更严：**短行 + 含非中文字符**，且不以站名后缀结尾。

    真正的站名不会长这样：
      · 中文站点名（`未子酉戊丙丑申亥停车场充电站`）
      · 中英混排的品牌名（`E充电` 是**噪声**，正常不会出现在站名中间）
    """
    if not s:
        return False
    t = s.strip()
    # 已经以站名后缀结尾 → 是正常站名，不是噪声
    if t.endswith(("站", "点", "场", "区", "中心")):
        return False
    return bool(_STATION_NOISE_CHARS_RE.search(t))


def _extract_station(
    lines: list[str], tweak: dict, warnings: list[str]
) -> str | None:
    """站名。支持「标签拆行」（石化易电那种）与「无标签单行」（卫莱电+）。

    ⚠ 2026-11-27 补强：返回值统一过一遍 `_trim_station_tail`，
    砍掉粘连的平台字段（国网桩/扫码充电/直流桩…）。
    """

    def looks_like_station(s: str) -> bool:
        if not s or len(s) > 60 or _looks_like_other_label(s):
            return False
        # ⚠ 2026-11-27：正则里必须有**单个「充」字**。
        #   原来只写了「充电」，漏了「充」——
        #   而站名被 OCR 截断后，往往正好停在「充」上：
        #       癸申卯寅巳午酉辰己子癸午充    ← 只有「充」，不含「充电」
        #       申未高速申癸服务区…高速2号充
        #   于是 `looks_like_station` 返回 False，这些站名既进不了
        #   「标签下方」分支也进不了 `prev_ok` 分支，被彻底丢掉/截断。
        return bool(re.search(r"(站|充|停车场|服务区|广场|加油站)", s))

    # 高德聚合页一行式：站名在第一行，与「已完成」粘连
    if tweak.get("one_line_layout"):
        for line in lines[:3]:
            cut = re.split(r"(已完成|已结束|充电中)", line)[0].strip()
            cut = re.sub(r"[.．·<>＞]+\s*$", "", cut).strip()
            if looks_like_station(cut):
                return cut

    for label in STATION_ALIASES:
        for i, line in enumerate(lines):
            hit = _strip_label(line, (label,))
            if hit is None:
                continue
            _l, rest = hit
            if rest and looks_like_station(rest):
                return rest.strip()

            prev = lines[i - 1] if i > 0 else ""
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            nxt2 = lines[i + 2] if i + 2 < len(lines) else ""

            prev_ok = looks_like_station(prev)
            next_ok = looks_like_station(nxt)

            if prev_ok and next_ok and len(prev) + len(nxt) <= 60:
                # 站名被 OCR 从中间断成上下两行，标签夹在中间（石化易电 30/92 张）
                #
                # ⚠ 2026-11-30：先排除「nxt 其实是噪声」的情况。
                #   实测 `E充电` 这种噪声含「充」字，会被 looks_like_station
                #   判成站名（next_ok=True），于是被误拼成
                #   `未子酉戊丙丑申亥停车场充电E充电`。
                #   真尾字在 nxt2 时，应该跳过 nxt。
                if not _is_noise_token(nxt):
                    return f"{prev.strip()}{nxt.strip()}"
            if next_ok:
                # 站名在标签下方被断成两行：`湖北省…停车场` + `充电站`
                #
                # ⚠ 2026-11-30：`nxt` 是噪声时不能拿它当归上半段。
                #   实测 `E充电`（噪声）含「充」→ next_ok=True，
                #   若 nxt2 是 `站`，就会拼成 `E充电站` —— 完全错误的站名。
                #   真上半段在 prev 里，交给下面的 prev_ok 分支处理。
                tail = _norm(nxt2)
                if (
                    nxt2
                    and tail in ("站", "充电站", "充电场站")
                    and not _norm(nxt).endswith("站")
                    and not _is_noise_token(nxt)
                ):
                    return f"{nxt.strip()}{nxt2.strip()}"

                # ⚠ 2026-11-27 补强：高德车服的站名带括号，被换行从括号中间切断。
                #
                # 实测 11 张（`station_truncated` 里最多的模式）：
                #     电站名称
                #     新电途汽车充电站（【子卯】甲丁寅卯    ← 上半段，括号未闭合
                #     超充站）                            ← 下半段，闭合括号
                #     电站类型                            ← 下一个字段
                #
                # 判据（明确、不看词表）：
                #   · 当前行括号**未闭合**（开 > 闭）
                #   · 下一行能**补上闭合括号**（闭 > 开 或直接含右括号）
                #   · 拼起来不超过 60 字
                open_n = nxt.count("（") + nxt.count("(")
                close_n = nxt.count("）") + nxt.count(")")
                if nxt2 and open_n > close_n:
                    n2_open = nxt2.count("（") + nxt2.count("(")
                    n2_close = nxt2.count("）") + nxt2.count(")")
                    if n2_close > n2_open:
                        merged = f"{nxt.strip()}{nxt2.strip()}"
                        if len(merged) <= 60:
                            return merged

                # ⚠ 2026-11-30：`nxt` 是噪声时不在这里返回。
                #   否则 `E充电` 这种含「充」的噪声会被直接当站名返回
                #   （实测得到 `E充电`，完全错误）。
                #   落下去交给 `prev_ok` 分支，它会跨过噪声找真尾字。
                if not _is_noise_token(nxt):
                    return nxt.strip()
            if prev_ok:
                # ⚠ 2026-11-27 补强：站名最后一个字被 OCR 挤到了「标签行」里。
                #
                # 实测（E充电 Screenshot_20261029_000000）：
                #     申未高速申癸服务区（申未方向）高速2号充    ← 站名，缺「电站」
                #     电站                                    ← 这行被当成标签命中
                #
                # 因为 `电站` / `充电场站` 本身就在 STATION_ALIASES 里，
                # 所以走进了这个「带标签」分支，`prev_ok` 成立 → 直接返回 prev，
                # 结果拿到了 **被截断的** 站名（少了「电站」）。
                #
                # 判据（只在明确「上一行没写完」时才补，避免误合并）：
                #   · 上一行以「充」结尾（被截断的强信号）
                #   · 当前标签词本身是站名尾字（电站/充电场站/充电站…）
                #   · 拼起来不超过 60 字
                if prev.strip().endswith(("充", "电")):
                    # 石化易电那种「标签下面还有一行真尾字」的版式：
                    #     癸申卯寅巳午酉辰己子癸午充
                    #     充电场站        ← 标签
                    #     电站            ← 真正的尾字
                    # 优先用标签下方那行（如果它是短纯中文且以「站」结尾）
                    if nxt and len(nxt.strip()) <= 8 \
                            and re.fullmatch(r"[\u4e00-\u9fff]+", nxt.strip()) \
                            and nxt.strip().endswith("站"):
                        merged = f"{prev.strip()}{nxt.strip()}"
                        if len(merged) <= 60:
                            return merged

                    # ⚠ 2026-11-30 补强：标签下面夹了一行 OCR 噪声，真尾字在更下面。
                    #
                    # 案发（Screenshot_20261116_000000，石化易电）：
                    #     34  未子酉戊丙丑申亥停车场充电    ← 站名，缺「站」
                    #     35  充电场站                     ← 标签
                    #     36  OpEC                        ← OCR 噪声（「站」被读歪了）
                    #     37  站                          ← 真正缺的字在这
                    #
                    # 原来只看 `nxt`（第 36 行的 `OpEC`），不满足「纯中文+以站结尾」
                    # 就放弃了，站名停在「…停车场充电」。
                    #
                    # 判据（保守）：
                    #   · `nxt` 看起来是噪声（含拉丁字母/数字/符号，不是站点名）
                    #   · `nxt2` 是短纯中文且以「站」结尾
                    if nxt2:
                        nxt_noise = _is_noise_token(nxt)
                        t2 = nxt2.strip()
                        if (
                            nxt_noise
                            and t2
                            and len(t2) <= 8
                            and re.fullmatch(r"[\u4e00-\u9fff]+", t2)
                            and t2.endswith("站")
                        ):
                            merged = f"{prev.strip()}{t2}"
                            if len(merged) <= 60:
                                return merged

                    merged = f"{prev.strip()}{label}"
                    if len(merged) <= 60:
                        return merged
                return prev.strip()

            # 站名不含「站/充电」等关键词（如驴充充的 `文渠镇五里铺渠首大道路南>`）
            #
            # ⚠ 2026-12-02 补强：**必须先用掉「中间夹噪声」的版式，再走这里**。
            #
            #   案发（Screenshot_20261202_000000，石化易电）：
            #       37 戊未庚丑子癸庚亥子辛戌酉午      ← 站名上半段（无关键词！）
            #       38 充电场站                       ← 标签
            #       39 OPEC                          ← 噪声（「站」被读歪）
            #       40 己充电站                       ← 站名下半段
            #
            #   因为这个版式里 `prev` 是 `…合成前缀`（**不含「站/充」**），
            #   `looks_like_station(prev)` = False → `prev_ok` 不成立；
            #   `nxt` 是噪声也不成立。于是落到下面的 `_is_value_like(nxt)`
            #   分支，把噪声 `OPEC` 当成了站名。
            #
            #   判据（保守，三条同时成立才拼）：
            #     · `prev` 是**纯中文**且长度 ≥ 4（排除 `元`/`12/24V` 这类）
            #     · `nxt` 是噪声（含拉丁字母/数字/符号）
            #     · `nxt2` 看起来像站名（含「站/充」等关键词）
            #   拼法是 `prev + nxt2`（跳过噪声），不是 `prev + nxt`。
            if (
                prev
                and len(prev.strip()) >= 4
                and re.fullmatch(r"[\u4e00-\u9fff（）()·\-]+", prev.strip())
                and _is_noise_token(nxt)
                and looks_like_station(nxt2)
            ):
                merged = f"{prev.strip()}{nxt2.strip()}"
                if len(merged) <= 60:
                    return merged

            if _is_value_like(nxt) and len(nxt) >= 4:
                return re.sub(r"[<>＞]+\s*$", "", nxt).strip()
            if _is_value_like(prev) and len(prev) >= 4:
                return re.sub(r"[<>＞]+\s*$", "", prev).strip()

    if tweak.get("station_freeform"):
        # 卫莱电+：站名单独一行，没有任何标签（`霞光充电3站`）
        for line in lines:
            if looks_like_station(line):
                return line.strip()

    # ---- 补丁 3（2026-11-27）：无标签站名，含跨行拼接 ----
    #
    # E充电 16 张里 11 张的站名长这样（**没有任何标签**，在「充电信息」区块里）：
    #     `充电信息`
    #     `午酉子癸辰亥午癸寅酉丙己庚乙壬充电站`      ← 完整，单行
    #     `社会桩」扫码充电`
    #
    # 还有被 OCR 拆成两行的（`…停车场充电` + `点`）：
    #     `丁午酉戊己丙丁戌癸辰己午酉寅辛停车场充电`
    #     `点`
    #
    # 原来只有 `station_freeform`（仅卫莱电+ 开启）才走无标签分支，
    # 所以 E充电这 11 张的站名全丢了。这里改成通用兜底：
    #   在「充电信息 / 电站信息」区块内找像站名的行，单行或两行拼接。
    STATION_SECTION_HINTS = ("充电信息", "电站信息", "站点信息", "订单详情")
    for i, line in enumerate(lines):
        if not any(h in line for h in STATION_SECTION_HINTS):
            continue
        # 区块起点之后最多看 6 行
        for j in range(i + 1, min(len(lines), i + 7)):
            cand = lines[j].strip()
            if not looks_like_station(cand):
                continue
            # ⚠⚠ 2026-12-10（用户要求，订单 #105）：
            #   「第一行带（第二行带)就合并」。
            #
            #   下面那些拼接分支都要求「下一行是**纯中文**≤8字」，
            #   而 `向)` / `向）` 带括号 → 不是纯中文 → 被跳过，
            #   站名停在「亥壬高速癸庚丑服务区2号充电站（示例方」。
            #
            #   判据：当前行左括号未闭合 + 下一行很短（≤6）且含右括号。
            _open = cand.count("（") + cand.count("(")
            _close = cand.count("）") + cand.count(")")
            if _open > _close and j + 1 < len(lines):
                _tail = lines[j + 1].strip()
                if (
                    _tail
                    and len(_tail) <= 6
                    and ("）" in _tail or ")" in _tail)
                    and not _looks_like_other_label(_tail)
                ):
                    _merged = f"{cand}{_tail}"
                    if len(_merged) <= 60:
                        warnings.append(
                            f"站名跨行合并（括号未闭合）："
                            f"已接上下一行 {_tail!r}"
                        )
                        return _merged

            # 已完整（以「站/点/区」结尾）→ 直接用
            if re.search(r"(站|点|区|场|中心)$", cand):
                return cand

            # ⚠ 2026-11-27 补强：站名末尾被 OCR 吃掉一半，剩余部分在下一行。
            #
            # 实测 4 张（`station_truncated` 17 处里的一部分）：
            #     `申未高速申癸服务区（申未方向）高速2号充`  + 下一行 `电站`
            #     `癸申卯寅巳午酉辰己子癸午充`              + 下一行 `充电场站`
            #     `闪充（合成高速示例服务..比亚迪闪充`      + 下一行 `充电站地址`
            #
            # ⚠ 坑：`电站` / `充电场站` **本身就是 STATION_ALIASES 里的标签词**，
            #   所以 `_looks_like_other_label()` 会返回 True，旧逻辑直接跳过它们。
            #   但在这里它们是**站名的剩余部分**，不是另一个字段的标签。
            #
            # 判据（只在「当前行明显没写完」时才补）：
            #   · 当前行不以站名后缀结尾
            #   · 且当前行以「充」结尾（被截断的强信号）
            #   · 下一行是纯中文短词（≤8 字）
            #   · 拼起来不超过 60 字
            if j + 1 < len(lines) and cand.endswith("充"):
                tail = lines[j + 1].strip()
                if (
                    tail
                    and len(tail) <= 8
                    and re.fullmatch(r"[\u4e00-\u9fff]+", tail)
                ):
                    merged = f"{cand}{tail}"
                    if len(merged) <= 60:
                        return merged

            # 普通两行拼接（下一行不是标签词的情况）
            if j + 1 < len(lines):
                tail = lines[j + 1].strip()
                if (
                    tail
                    and len(tail) <= 8
                    and re.fullmatch(r"[\u4e00-\u9fff]+", tail)
                    and not _looks_like_other_label(tail)
                ):
                    merged = f"{cand}{tail}"
                    if len(merged) <= 60:
                        return merged
            if len(cand) >= 6:
                return cand



def _soc_of(s: str | None) -> float | None:
    """从一段文本里取 SOC 百分数。

    支持三种写法（实测都出现过）：
      · `86%`      —— 数字在前（常见）
      · `%66`      —— **百分号在前**（云快充 2026 的 OCR 会把 `99%` 读成 `%66`，
                      见 Screenshot_20260101_000000）
      · `SOC 86`   —— RE_SOC 的标签式写法

    ⚠ 2026-11-28：原实现只认「数字在前」，导致 `%66` 返回 None，
    进而把起始 SOC 的 86 重复当成结束 SOC（见 `_extract_soc` 的兜底）。
    """
    if not s:
        return None
    m = RE_SOC.search(s)
    if m:
        return float(m.group(1))
    # 数字在前：`86%` / `86 %`
    m = re.match(r"^\s*(\d{1,3})\s*%", s)
    if m:
        return float(m.group(1))
    # 百分号在前：`%66` / `% 66`
    m = re.match(r"^\s*%\s*(\d{1,3})", s)
    if m:
        return float(m.group(1))
    # 纯数字（有些版式把 % 整个丢了）
    m = re.match(r"^\s*(\d{1,3})\s*$", s)
    if m:
        v = int(m.group(1))
        if 0 <= v <= 100:
            return float(v)
    return None


def _extract_soc(
    lines: list[str], tweak: dict, warnings: list[str]
) -> tuple[float | None, float | None]:
    """起始 / 结束 SOC。"""
    start = _pick(lines, SOC_START_ALIASES, _soc_of)[0]
    end = _pick(lines, SOC_END_ALIASES, _soc_of)[0]
    if start is not None and end is not None:
        return float(start), float(end)

    # 区间写法（带百分号）：`7% →95%` / `49%->100%`
    for line in lines:
        m = RE_SOC_RANGE.search(line)
        if m:
            a, b = float(m.group(1)), float(m.group(2))
            return (float(start) if start is not None else a,
                    float(end) if end is not None else b)

    # 区间写法（不带百分号，高德 `13到100`）
    if tweak.get("bare_soc_range"):
        for line in lines:
            m = RE_SOC_RANGE_BARE.search(line)
            if m:
                a, b = float(m.group(1)), float(m.group(2))
                if 0 <= a <= 100 and 0 <= b <= 100:
                    return (float(start) if start is not None else a,
                            float(end) if end is not None else b)

    # 退路：按出现顺序，第一个=开始、最后一个=结束
    #
    # ⚠ 2026-11-28 修正：不能把**同一个值**同时当起始和结束。
    #
    # 案发（Screenshot_20260101_000000）：
    #   原文只有两个 SOC 数字：`86%`（开始）和 `%66`（结束，OCR 把 99% 读错）。
    #   `%66` 当时解析不出来 → singles 只有 [86] → len==1，
    #   但 `end` 是 None，最后一行兜底把 `singles[-1]`（还是 86）当成结束。
    #   结果 start=86 / end=86 / delta=0 —— 看起来像「没充电」，实际充了 13%。
    #
    # 现在的判据：只有在 singles 里存在**与 start 不同**的值时才拿来当 end。
    singles = [float(m.group(1)) for line in lines for m in [RE_SOC.search(line)] if m]
    if len(singles) >= 2:
        picked_start = float(start) if start is not None else singles[0]
        # 从后往前找第一个「不等于 start」的值
        candidates = [v for v in singles if v != picked_start]
        picked_end = float(end) if end is not None else (
            candidates[-1] if candidates else None
        )
        return picked_start, picked_end
    if len(singles) == 1 and start is None and end is None:
        warnings.append("只识别到 1 个 SOC，结束 SOC 留空。")
        return singles[0], None

    # 结束 SOC 缺失要明确告警 —— 别让 start/end 相等被误读成「没充电」
    resolved_start = float(start) if start is not None else None
    resolved_end = float(end) if end is not None else None
    if resolved_start is not None and resolved_end is None:
        warnings.append(
            "只识别到起始 SOC，结束 SOC 未能识别（留空，不猜测）。"
        )
    return resolved_start, resolved_end


# ---------------------------------------------------------------------------
# 日期时间
# ---------------------------------------------------------------------------


def _datetime_in_line(line: str) -> tuple[date | None, time | None]:
    """从一行里解析「日期（+ 可选时间）」。

    关键：OCR 会把日期与时间之间的空格吃掉（`2026-01-0100:54:52`、
    `2026/01/2712:00:54`）。做法是**先定位日期，再从日期结束处找时间**，
    这样 `01-0101:29:10` 会被切成 `2026-01-01` + `01:29:10`，不会切错。
    """
    for pattern, year_fix in ((RE_DATE4, None), (RE_DATE2, 2000)):
        m = pattern.search(line)
        if not m:
            continue
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if year_fix is not None:
            y += year_fix
        try:
            the_date = date(y, mo, d)
        except ValueError:
            return None, None
        rest = line[m.end():]
        t = RE_TIME.search(rest) if rest else None
        if t:
            h, mi, sec = int(t.group(1)), int(t.group(2)), int(t.group(3) or 0)
            if 0 <= h <= 23 and 0 <= mi <= 59 and 0 <= sec <= 59:
                return the_date, time(h, mi, sec)
        return the_date, None
    return None, None


def _md_and_time_in_line(line: str) -> tuple[tuple[int, int] | None, time | None]:
    """解析「月-日 时:分:秒」（无年份）。

    新电途两种写法都要认：
        `05-17 10:10:33`
        `05-1710:18:35`     ← OCR 把日期与时间之间的空格吃掉了

    返回 (月, 日), 时刻；不是这种格式返回 (None, None)。
    """
    m = RE_DATE_MD_DASH.search(line)
    if not m:
        return None, None
    mo, d = int(m.group(1)), int(m.group(2))
    h, mi, sec = int(m.group(3)), int(m.group(4)), int(m.group(5) or 0)
    if not (1 <= mo <= 12 and 1 <= d <= 31 and 0 <= h <= 23
            and 0 <= mi <= 59 and 0 <= sec <= 59):
        return None, None
    return (mo, d), time(h, mi, sec)


def _md_only_in_line(line: str) -> tuple[int, int] | None:
    """解析**整行只有「月-日」**的情况（无年份、无时刻）。

    用户 2026-12-08（畅逸慧充版式，OCR 异常 #27）：

        12-06              ← 只有月日
        20:41:33           ← 时刻在**下一行**
        21:06:09

    `_md_and_time_in_line()` 要求同一行同时有月日和时刻，这种写法它认不出。

    ⚠ 必须「整行匹配」，不能只搜子串：
      `12-06 20:41` 这种已经由 `_md_and_time_in_line` 处理；
      而 `35` / `82 %` 这类纯数字行不能被误认成日期。
      用 fullmatch 是最稳的判据。

    Returns:
        (月, 日)；不是这种格式返回 None。
    """
    t = (line or "").strip()
    m = re.fullmatch(r"(\d{1,2})-(\d{1,2})", t)
    if not m:
        # 也接受「12月06日」这种中文写法
        m2 = re.fullmatch(r"(\d{1,2})月(\d{1,2})日", t)
        if not m2:
            return None
        mo, d = int(m2.group(1)), int(m2.group(2))
    else:
        mo, d = int(m.group(1)), int(m.group(2))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return None
    return mo, d


def _md_date(text: str, reference_date: date | None, warnings: list[str]) -> date | None:
    """只有「X月Y日」时补年份。

    年份一律来自 `reference_date`（图片 EXIF / 文件名，由调用方传入），
    **绝不使用当前年份**（任务书 5.4 / 项目记忆 M-28）。
    """
    m = RE_DATE_MD.search(text)
    if not m:
        return None
    month, day = int(m.group(1)), int(m.group(2))
    if reference_date is None:
        warnings.append(
            f"截图只有「{month}月{day}日」没有年份，且未提供参考日期，日期留空待人工确认。"
        )
        return None
    try:
        return date(reference_date.year, month, day)
    except ValueError:
        warnings.append(f"日期 {month}月{day}日 非法，日期留空。")
        return None


def _looks_like_price_period(line: str) -> bool:
    """这一行是不是「分段计价区间」（而不是充电起止时间）。

    ⚠⚠ 2026-12-11（用户 #46）：

        电费
        ￥9.46
        13:22-13:29      ← 这行被当成了起止时间
        ¥7.06
        14:00-14:16
        ￥1.03

    它和 `充电时间：18:18:43～18:39:27` 长得很像（两个时刻夹一个分隔符），
    但语义完全不同。

    判据（都满足才算计价区间，保守）：
      ① 行内两个时刻**都不带秒**（`13:22` 而非 `13:22:14`）
         —— 真实起止时间实测都带秒，而计价区间只写到分；
      ② 分隔符是短横杠 / 波浪号 / 至（`-` `~` `～` `至`）
      ③ 行内**没有**「时间」「时长」「起止」「开始」「结束」这类说明词

    ⚠ 为什么要看「有没有说明词」：
      `充电时间：18:18:43～18:39:27` 虽然也是两个时刻夹波浪号，
      但它**带秒 + 有「时间」字**，不能误杀。
    """
    t = (line or "").strip()
    if not t:
        return False

    hits = list(RE_TIME.finditer(t))
    if len(hits) < 2:
        return False

    first, second = hits[0], hits[1]
    # 条件 ①：两个时刻都不带秒
    if first.group(3) or second.group(3):
        return False

    # 条件 ②：两者之间只有分隔符
    between = t[first.end():second.start()].strip()
    if between not in ("-", "~", "～", "—", "–", "至", "——"):
        # 也允许 `- ` 这种带空格的
        if not between or not all(ch in "-~～—–至 " for ch in between):
            return False

    # 条件 ③：行内没有说明词
    if re.search(r"(时间|时长|起止|开始|结束|用时)", t):
        return False

    return True


def _extract_start_end(
    lines: list[str],
    tweak: dict,
    reference_date: date | None,
    warnings: list[str],
) -> tuple[datetime | None, datetime | None, date | None]:
    """起止时间 + 日期。

    策略（按可靠性递降，取到就停）：
        1. 带标签的「完整日期+时间」，标签可能被拆成两行（高德 `充电开始` + `时间`）
        2. 同一行两个时刻的区间写法（新电途X `充电时间：18:18:43～18:39:27`）
        3. 全文按出现顺序的「完整日期+时间」：第 1 个=开始，其后第 1 个=结束
        4. 「月-日 时:分:秒」（无年份）→ 年份由 reference_date 补
        5. 只有「X月Y日」+ 独立时刻行 → 年份由 reference_date 补
    """
    split_tail = tweak.get("split_label_tail")

    # 每行能解析出的 (日期, 时刻)
    per_line: list[tuple[date | None, time | None]] = [
        _datetime_in_line(line) for line in lines
    ]
    # 「月-日 时:分:秒」的行（无年份，先存下来）
    md_lines: list[tuple[tuple[int, int], time]] = []
    for i, line in enumerate(lines):
        md, t = _md_and_time_in_line(line)
        if md is not None and t is not None:
            md_lines.append((md, t))

    # 独立时刻行（整行只有一个时刻）
    #
    # ⚠ 2026-11-27 补强：要排除**手机状态栏时间**。
    #   截图上往往有 `21:08`（右上角电池/时钟位置）被 OCR 单独认成一行，
    #   它排在真正的时间前面，会把「第 1 个=开始、第 2 个=结束」的配对全打乱
    #   （实测 E充电 16 张里 10 张受此影响）。
    #
    # 判据（都满足才算状态栏噪声，保守）：
    #   · 只有 `HH:MM`（没有秒）——真起止时间实测都带秒
    #   · 且出现在前 3 行（状态栏在最顶部）
    standalone: list[time] = []
    for i, line in enumerate(lines):
        # ⚠ 2026-12-10（订单 #239 / #158）：
        #   原文里有电价时段行：
        #       `[00:00:00-06:00:00￥0.31517/度]`
        #   这些行里也含「时刻」，但它们是计费区间，不是充电起止。
        #   不排除的话，`06:00:00` / `14:00:00` 会被当成结束时刻，
        #   算出 275.92 / 119.93 分钟这种荒唐时长。
        #
        #   判据：行里有方括号 + 价格单位（/度）→ 是计费行，跳过。
        if "度]" in line or ("[" in line and "／" not in line and "/度" in line):
            per_line[i] = (None, None)
            continue
        if "[" in line and "]" in line and re.search(r"\d{1,2}:\d{2}.*-.*\d{1,2}:\d{2}", line):
            # 时段区间形式的计费行
            per_line[i] = (None, None)
            continue

        if re.fullmatch(r"\s*\d{1,2}:\d{2}(?::\d{2})?\s*", line):
            hm = _hm_of(line)
            if hm is None or per_line[i][0] is not None:
                continue
            has_seconds = line.strip().count(":") >= 2
            if not has_seconds and i < 3:
                # 顶部无秒时刻 = 状态栏，跳过
                warnings.append(
                    f"已忽略顶部时间 {line.strip()!r}（疑为手机状态栏，无秒）"
                )
                continue
            standalone.append(time(*hm))
            per_line[i] = (None, time(*hm))

    full = [(d, t) for d, t in per_line if d is not None and t is not None]
    dates = [d for d, _t in per_line if d is not None]

    # ---- 1) 带标签 ----
    def labelled(aliases: tuple[str, ...]) -> tuple[date | None, time | None] | None:
        for label in aliases:
            for i, line in enumerate(lines):
                hit = _strip_label(line, (label,))
                if hit is None:
                    continue
                _l, rest = hit
                if rest:
                    # 标签同行就带日期+时间
                    d, t = _datetime_in_line(rest)
                    if d is not None and t is not None:
                        return d, t
                    # 标签同行只有时刻（`充电时间：18:18:43～18:39:27`）
                    if re.search(r"\d{1,2}:\d{2}", rest):
                        first = RE_TIME.finditer(rest)
                        hits = list(first)
                        if hits:
                            h = (int(hits[0].group(1)), int(hits[0].group(2)),
                                 int(hits[0].group(3) or 0))
                            if 0 <= h[0] <= 23:
                                return None, time(*h)
                probe = list(range(i + 1, min(i + 3, len(lines))))
                # 高德：标签被拆成「充电开始」+「时间」，值在第三行
                if (
                    split_tail
                    and not rest
                    and i + 1 < len(lines)
                    and lines[i + 1].strip() == split_tail
                ):
                    probe = list(range(i + 2, min(i + 4, len(lines))))
                for j in probe:
                    d, t = per_line[j]
                    if d is not None and t is not None:
                        return d, t
                    if t is not None and d is None:
                        return None, t
        return None

    s_hit = labelled(START_ALIASES)
    e_hit = labelled(END_ALIASES)

    # ---- 1c) 「无年份 MM-DD」独立行 + 紧随其后的独立时刻行（2026-12-08）----
    #
    # 用户报（畅逸慧充版式，OCR 异常 #27）：
    #   「充电订单解析 · 试跑 是可以读取一些信息的，
    #     但是在 OCR 异常管理 ID27 点处理后任何信息都没填入。所有编辑框全空白。」
    #
    # 原文结构是这个样子：
    #
    #       订单详情
    #       己戊丑午癸庚癸辰己午巳寅辛充电站>
    #       12-06              ← 只有「月-日」，没有年份、没有时刻
    #       20:41:33           ← 独立时刻行（开始）
    #       21:06:09           ← 独立时刻行（结束）
    #       35                 ← 开始 SOC
    #       82 %               ← 结束 SOC
    #       %
    #       开始               ← 标签在值的**后面**，隔了好几行
    #       结束
    #       充电时长：
    #       24分钟36秒
    #
    # 原来的逻辑为什么全拿不到：
    #   · `_md_and_time_in_line('12-06')` → (None, None)：它要求**同一行**同时有月日和时刻
    #   · `per_line['20:41:33']` → (None, time)：只有时刻、没有日期
    #   · 策略 3「第 1 个完整日期+时间=开始」需要 `d is not None`，这里 d 永远 None
    #   · 标签法找「开始/结束」时，标签**在值下方**，而 `probe` 只往**下**看两行
    #
    # 所以整条时间链断掉 → charge_date=None → 核心字段缺失 → 入库失败
    # → 通知 #27 的 parsed 是空 {}，前端表单全空白。
    #
    # 修法：识别「MM-DD 独立行」，用它给后面第一个/第二个独立时刻补上年月日。
    if s_hit is None or e_hit is None:
        md_only = None
        md_idx = -1
        for i, line in enumerate(lines):
            dm = _md_only_in_line(line)
            if dm is not None:
                md_only, md_idx = dm, i
                break
        if md_only is not None:
            month, day = md_only
            # 年份：优先 reference_date 的年份（图片 EXIF / 文件名），
            # 没有就留给外层策略（绝不猜当前年份，任务书 5.4）
            year = reference_date.year if reference_date is not None else None
            if year is not None:
                try:
                    the_date = date(year, month, day)
                except ValueError:
                    the_date = None
            else:
                the_date = None

            # 取 md_idx 之后的前两个独立时刻
            times_found: list[time] = []
            for j in range(md_idx + 1, len(lines)):
                tl = lines[j].strip()
                if not re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?", tl):
                    continue
                hm = _hm_of(tl)
                if hm is None:
                    continue
                hh, mi, ss = hm
                if not (0 <= hh <= 23 and 0 <= mi <= 59):
                    continue
                times_found.append(time(hh, mi, ss))
                if len(times_found) >= 2:
                    break

            if times_found:
                if s_hit is None:
                    s_hit = (the_date, times_found[0])
                if e_hit is None and len(times_found) >= 2:
                    e_hit = (the_date, times_found[1])
                if the_date is not None:
                    warnings.append(
                        f"起止时间来自「{month}月{day}日」+ 独立时刻行"
                        f"（该版式日期与时刻分行显示，已合并）"
                    )

    # ---- 1e) 「起/止 标签连续在上、两个时刻在下」版式（2026-12-10，订单 #238）----
    #
    # 方程豹（`订单详情 / 充电信息 / 4 27% / 用户手动停 / 84%`）这种版式：
    #
    #       2026-10-26
    #       起            ← 三个标签连续出现
    #       止
    #       止
    #       2026-10-26
    #       00:00:37      ← ① 开始时刻
    #       00:22:41      ← ② 结束时刻
    #       充电时长
    #       22分钟4秒
    #       ...
    #       交易时间
    #       2026-10-2600:22:44   ← 这个是交易时间，不是充电结束！
    #
    # 原来 start 取到了交易时间的 `00:22:44`，end 又兜底成次日 00:00:37，
    # 算出 1417 分钟（23.6 小时）这种荒唐值。
    #
    # 判据：连续 ≥2 个「起/止/用时」标签行，其后紧跟 ≥2 个独立时刻行。
    #   这时按顺序取前两个时刻 = 开始/结束，最可靠。
    if True:
        run_start = run_end = None
        for i, line in enumerate(lines):
            t = line.strip()
            if t in ("起", "止", "用时", "开始", "结束", "起：", "止："):
                if run_start is None:
                    run_start = i
                run_end = i
            elif run_start is not None:
                break
        # 标签连续段长度 ≥2，且后面紧跟着 ≥2 个独立时刻
        if (run_start is not None and run_end is not None
                and run_end > run_start):
            run = [lines[k].strip() for k in range(run_start, run_end + 1)]
            if all(r in ("起", "止", "用时", "开始", "结束", "起：", "止：")
                   for r in run):
                tcols: list[time] = []
                for k in range(run_end + 1, min(len(lines), run_end + 5)):
                    tl = lines[k].strip()
                    if not re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?", tl):
                        continue
                    hm = _hm_of(tl)
                    if hm is None:
                        continue
                    hh, mi, ss = hm
                    if 0 <= hh <= 23 and 0 <= mi <= 59:
                        tcols.append(time(hh, mi, ss))
                    if len(tcols) >= 2:
                        break
                if len(tcols) >= 2:
                    d_for = None
                    for dd, _tt in per_line:
                        if dd is not None:
                            d_for = dd
                            break
                    s_hit = (d_for, tcols[0])
                    e_hit = (d_for, tcols[1])
                    warnings.append(
                        f"起止时间来自「标签连续在上、时刻在下」版式"
                        f"（{len(run)} 个标签 + 2 个时刻，已按顺序配对）"
                    )

    # ---- 1d) 「时刻 → 起 → 用时 → 时刻」版式（2026-12-10，订单 #105）----
    #
    # 国网桩（`订单已完成 / 充电信息 / …`）这类版式是「值在前、标签在后」：
    #
    #       2026年04月13日
    #       ··8分钟1秒        ← 时长（8.02 分）
    #       05:33:26          ← ① 开始时刻
    #       起                ← 标签
    #       用时              ← 标签（分隔词，不是时长！）
    #       05:41:27          ← ② 结束时刻
    #       充电电量
    #
    # 标签法找「起」时会向**下**看邻行，结果拿到 05:41:27（其实是结束时刻）
    # → start/end 错位，算出 end = 次日 00:00:00（编造值）。
    #
    # 判据（三项都满足才采用）：
    #   ① 存在独立的 `起` 和 `用时`（或 `止`）行，且 `起` 在 `用时/止` 之前
    #   ② 这两个标签行**上方**紧邻处各有一个独立时刻
    #   ③ 上方时刻早于下方时刻
    # 满足则用「上=开始、下=结束」覆盖标签法的结果。
    # ⚠ 不用 `if s_hit is None` 守卫：标签法一定会先把 `起` 下方的
    #   05:41:27 当成开始时间，条件判断反而挡住了覆盖。
    #   这种版式的结构特征非常明确（起/用时 两个独立标签 + 上下各一个时刻），
    #   命中就直接覆盖。
    if True:
        idx_start_lbl = idx_end_lbl = None
        # ⚠ 2026-12-10（订单 #158）：标签会和时刻粘在同一行：
        #
        #       起12:00:04     ← 「起」+ 开始时刻（同行！）
        #       用时           ← 结束标签
        #       正12:06:27     ← 「正」是 OCR 把「止」认错了，+ 结束时刻
        #
        #   原来只认「整行恰好等于标签词」，这种写法匹配不到。
        #   改成：行首即使带标签也算，同行的时刻也一并取走。
        for i, line in enumerate(lines):
            t = line.strip()
            if t in ("起", "开始", "起：", "起:") or re.match(
                r"^起\d{1,2}:\d{2}", t
            ):
                idx_start_lbl = i
            # ⚠ 2026-12-10（#238）：不能把「充电时长」当结束标签——
            #   它是时长标签，在这类版式里位于两个时刻之后，
            #   若当成结束标签会把 end 配到错的时刻。
            elif t in ("止", "用时", "结束", "止：", "止:") or re.match(
                r"^[正止]　?\d{1,2}:\d{2}", t
            ):
                if idx_start_lbl is not None and i > idx_start_lbl:
                    idx_end_lbl = i
                    break

        if idx_start_lbl is not None and idx_end_lbl is not None:
            def _nearest_time_above(idx: int) -> time | None:
                """在 idx 上方找最近的时刻。

                ⚠ 2026-12-10（#158）：先看**标签行自身**——
                  原文可能写成 `起12:00:04`（标签+时刻同行），
                  这时往上找只会找到日期行，取不到时刻。
                """
                _self = _hm_of(lines[idx])
                if _self is not None:
                    hh, mi, ss = _self
                    if 0 <= hh <= 23 and 0 <= mi <= 59:
                        return time(hh, mi, ss)
                for j in range(idx - 1, max(-1, idx - 4), -1):
                    tl = lines[j].strip()
                    if not re.fullmatch(
                        r"[一-鿿]{0,2}\d{1,2}:\d{2}(?::\d{2})?", tl
                    ):
                        continue
                    hm = _hm_of(tl)
                    if hm is None:
                        continue
                    hh, mi, ss = hm
                    if 0 <= hh <= 23 and 0 <= mi <= 59:
                        return time(hh, mi, ss)
                return None

            # ⚠ 这个版式的配对规则是「开始向上、结束向下」：
            #
            #     05:33:26     ← 开始时刻（在「起」上方）
            #     起           ← 开始标签
            #     用时         ← 结束标签（仅标记语义）
            #     05:41:27     ← 结束时刻（在「用时」下方！）
            #
            #   一开始我让两端都「向上找」，结果 end 拿到的是 `起` 上方的
            #   05:33:26（等于开始时间），配不出有效范围。
            def _nearest_time_below(idx: int) -> time | None:
                """在 idx 下方找最近的独立时刻行（最多看 3 行）。

                ⚠ 2026-12-10（#158）：也要能从**标签同行**取到时刻，
                  因为原文写的是 `正12:06:27`（「正」= OCR 误读的「止」）。
                """
                # 先试标签行自身尾部的时刻
                _self = _hm_of(lines[idx])
                if _self is not None:
                    hh, mi, ss = _self
                    if 0 <= hh <= 23 and 0 <= mi <= 59:
                        return time(hh, mi, ss)
                for j in range(idx + 1, min(len(lines), idx + 4)):
                    tl = lines[j].strip()
                    # ⚠ 2026-12-10（#158）：允许行首有汉字噪声。
                    #   原文写的是 `正12:06:27`（「正」= OCR 把「止」认错），
                    #   严格 fullmatch 匹配不上 → 取不到结束时刻。
                    if not re.fullmatch(
                        r"[一-鿿]{0,2}\d{1,2}:\d{2}(?::\d{2})?", tl
                    ):
                        continue
                    hm = _hm_of(tl)
                    if hm is None:
                        continue
                    hh, mi, ss = hm
                    if 0 <= hh <= 23 and 0 <= mi <= 59:
                        return time(hh, mi, ss)
                return None

            t_up = _nearest_time_above(idx_start_lbl)
            t_dn = _nearest_time_below(idx_end_lbl)
            if t_up is not None and t_dn is not None and t_dn > t_up:
                # 日期：取上方第一个能解析出的日期（`2026年04月13日` 已由 per_line 得到）
                d_for = None
                for dd, _tt in per_line:
                    if dd is not None:
                        d_for = dd
                        break
                if d_for is None and reference_date is not None:
                    d_for = None  # 交给外层策略补年份
                s_hit = (d_for, t_up)
                e_hit = (d_for, t_dn)
                warnings.append(
                    f"起止时间来自「时刻→起→用时→时刻」版式"
                    f"（标签在值之后，已按上下位置配对）"
                )

    # ---- 补丁 2（2026-11-27）：裸时间 + 起/止后缀 ----
    #
    # 石化易电 92 张截图的时间是这种写法（**没有**「充电开始时间」标签）：
    #     `10:50起` / `11:44 止`
    # 通用解析器原来靠 START_ALIASES 按行首标签找，`10:50起` 匹配不上，
    # 导致实测 92 张里只有 8 张取到开始时间、0 张取到结束时间。
    #
    # 这里按「行尾的 起 / 止 汉字」判定，取到就补上。
    # 只在标签法没取到时才用，不覆盖已有结果。
    if s_hit is None or e_hit is None:
        for line in lines:
            m = RE_BARE_TIME_SUFFIX.match(line.strip())
            if not m:
                continue
            hh, mm, flag = int(m.group(1)), int(m.group(2)), m.group(3)
            if not (0 <= hh <= 23 and 0 <= mm <= 59):
                continue
            t = time(hh, mm)
            if flag == "起" and s_hit is None:
                s_hit = (None, t)
            elif flag == "止" and e_hit is None:
                e_hit = (None, t)

    # ---- 2) 同一行的时刻区间（`充电时间：18:18:43～18:39:27`）----
    if s_hit is None or e_hit is None:
        for line in lines:
            # ⚠⚠ 2026-12-10（订单 #239 / #158 / #153）：
            #
            #   原文里有这种电价时段行：
            #       `[00:00:00-06:00:00￥0.31517/度]`
            #       `[12:00:00-14:00:00￥0.43100/度]`
            #
            #   它们同样是「两个时刻夹一个波浪号」，长得和
            #   `充电时间：18:18:43～18:39:27` 一模一样，
            #   于是被这个策略当成起止区间——
            #   end 拿到 `06:00:00` / `14:00:00`，
            #   算出 275.92 / 119.93 分钟这种荒唐时长。
            #
            #   判据：含价格单位（`/度`）或以方括号包围的时段行 → 是计费行，跳过。
            if "/度" in line or "度]" in line:
                continue
            if "[" in line and "]" in line:
                continue

            # ⚠⚠ 2026-12-11（用户 #46）：分段计价区间也要排除。
            #
            #   原文长这样（新电途订单详情）：
            #       电费
            #       ￥9.46
            #       13:22-13:29      ← 分段计价区间！不是起止时间
            #       ¥7.06
            #       14:00-14:16      ← 另一段
            #       ￥2.40
            #       ...
            #       充电开始时间
            #       2026-01-24 13:22:14
            #       充电结束时间
            #       2026-01-24 14:1c     ← OCR 把「6」读成了「c」，时刻解析失败
            #
            #   后果：策略 2 把 `13:22-13:29` 当成起止 →
            #     end = 13:29:00（而真实是 14:16）、时长 6.77 分钟（而真实 54 分）。
            #
            #   判据：行内两个时刻之间的分隔符是**短横杠/波浪号**且两端都只有「时:分」（无秒）、
            #   且行里没有「时间/时长/起止」这类语言 → 大概率是分段计价区间，跳过。
            #
            #   ⚠ 不能一刀切排除所有「两个时刻夹短横条」：
            #     `充电时间：18:18:43～18:39:27`（有标签、带秒）是真起止，不能误杀。
            if _looks_like_price_period(line):
                continue

            hits = list(RE_TIME.finditer(line))
            if len(hits) < 2:
                continue
            a = (int(hits[0].group(1)), int(hits[0].group(2)), int(hits[0].group(3) or 0))
            b = (int(hits[1].group(1)), int(hits[1].group(2)), int(hits[1].group(3) or 0))
            if not (0 <= a[0] <= 23 and 0 <= b[0] <= 23):
                continue
            if s_hit is None:
                s_hit = (None, time(*a))
            if e_hit is None:
                e_hit = (None, time(*b))
            break

    # ---- 3/4) 兜底 ----
    #
    # ⚠ 2026-11-27 补强（双跑对比发现 end_time 11 处错）：
    #
    # E充电的时间版式是「独立时刻行 + 起/止 标签在别处」：
    #
    #     2026年05月14日
    #     13:37:38        ← 开始（standalone）
    #     用时
    #     13:59:33        ← 结束（standalone）
    #     起              ← 「起」被 OCR 挤到了结束时间后面
    #     ...
    #     2026年05月14日13:59:38   ← 支付时间（进 full）
    #
    # 旧逻辑先取 `full[0]`，拿到的是**支付时间**，于是：
    #   start = 13:59:38（支付时间，错）
    #   end   = 00:00:00（因为 full 只剩一条，e_hit 配对失败）
    #
    # 正确做法：**独立时刻行优先**（这种版式下它们才是真起止），
    # full 兜底放到后面。
    #
    # ⚠ 注意判据是 `e_hit is None`，不是 `s_hit is None`：
    #   `起` 这个 alias 已经让 s_hit 取到了开始时间（17:21:20），
    #   此时 s_hit 不为 None，若用 `s_hit is None` 判断会整段跳过，
    #   e_hit 就被下面的 full 循环填成了支付时间。
    if e_hit is None and len(standalone) >= 2:
        # standalone 前两个就是真起止（状态栏已过滤）
        if s_hit is None:
            s_hit = (None, standalone[0])
            e_hit = (None, standalone[1])
        elif s_hit[1] is None:
            s_hit = (None, standalone[0])
            e_hit = (None, standalone[1])
        else:
            # s_hit 已有时刻，挑一个「不是它」的作为结束
            rest = [t for t in standalone if t != s_hit[1]]
            if rest:
                e_hit = (None, rest[0])

    if s_hit is None and full:
        s_hit = full[0]
    if e_hit is None:
        for cand in full:
            if cand != s_hit:
                e_hit = cand
                break
    if s_hit is None and standalone:
        s_hit = (None, standalone[0])
    if e_hit is None and len(standalone) >= 2:
        e_hit = (None, standalone[1])

    # ---- 定日期 ----
    the_date: date | None = None
    if s_hit is not None and s_hit[0] is not None:
        the_date = s_hit[0]
    elif e_hit is not None and e_hit[0] is not None:
        the_date = e_hit[0]
    elif dates:
        the_date = dates[0]

    # 「月-日 时:分:秒」（新电途）：年份必须由参考日期补，没有就留空
    if the_date is None and md_lines:
        month, day = md_lines[0][0]
        if reference_date is not None:
            try:
                the_date = date(reference_date.year, month, day)
            except ValueError:
                warnings.append(f"日期 {month}-{day} 非法，日期留空。")
        else:
            warnings.append(
                f"截图只有「{month}-{day}」没有年份，且未提供参考日期，日期留空待人工确认。"
            )
        if the_date is not None:
            # 按出现顺序：第 1 个 = 开始，第 2 个 = 结束。
            # 只在对应槽位还是空的时候才填，避免覆盖前面已经取到的完整日期时间。
            if s_hit is None:
                s_hit = (the_date, md_lines[0][1])
            elif s_hit[1] is None:
                s_hit = (the_date, s_hit[1] or md_lines[0][1])
            if len(md_lines) >= 2:
                if e_hit is None:
                    e_hit = (the_date, md_lines[1][1])
                elif e_hit[1] is None:
                    e_hit = (the_date, md_lines[1][1])

    if the_date is None:
        the_date = _md_date("\n".join(lines), reference_date, warnings)

    if the_date is None:
        return None, None, None

    # ⚠⚠ 2026-12-11（用户 #46）：结束时间读坏时要说清楚。
    #
    #   #46 的原文是 `2026-01-24 14:1c` —— OCR 把「6」读成了「c」，
    #   时刻解析失败。现在我们不抿分段区间了，
    #   但用户不知道为什么突然就没有结束时间。
    #   所以给一条明确提示，而不是让他瞎猜。
    # ⚠ e_hit 最终可能是 **None**（不是 (date, None)）：
    #   标签法里那两个 return 分支都要求 t 有值，
    #   `2026-01-24 14:1c` 的 t 为 None → 整个标签法返回 None。
    #   所以要另外探一下：原文有「结束时间」标签、
    #   但它下面那行的时刻解析不出来 → 说明 OCR 读坏了。
    if e_hit is None:
        for _i, _line in enumerate(lines):
            if _strip_label(_line, END_ALIASES) is None:
                continue
            # 标签下方那行（最多看 2 行）
            for _j in range(_i + 1, min(len(lines), _i + 3)):
                _d, _t = _datetime_in_line(lines[_j])
                if _d is not None and _t is None:
                    warnings.append(
                        "「结束时间」下方的时刻被 OCR 读得不完整"
                        f"（{lines[_j].strip()!r}），无法解析 —— "
                        "请照原图手动填写结束时间。"
                    )
                    break
            else:
                continue
            break

    start_dt = datetime.combine(the_date, s_hit[1]) if s_hit and s_hit[1] else None

    # ⚠⚠⚠ 2026-12-10（跨夜订单 #153 / #238）：
    #
    #   原来这里用**同一个 the_date** 给 end 赋日期：
    #
    #       start_dt = datetime.combine(the_date, s_hit[1])
    #       end_dt   = datetime.combine(the_date, e_hit[1])   ← 同一天！
    #
    #   于是跨夜订单全部出错：
    #       #153  原文 23:47 → 次日 00:08
    #             被算成 23:47 → 同日 00:08 → 负数
    #             → 下游兜底成「次日 00:00:00」→ 时长 13 分钟（错，应 21）
    #       #238  同理
    #
    #   修法：若 end 时刻小于 start 时刻，说明**跨夜**，
    #   end 的日期要 +1 天。这是跨夜充电的标准处理。
    #
    #   ⚠ 前提：两个时刻都来自同一张截图（同一天的日期标签），
    #     所以「end 时刻 < start 时刻」几乎只能是跨夜。
    #     差值超过 25 小时的极端情况不做 +1 天（那大概率是录错）。
    if e_hit and e_hit[1]:
        end_date = the_date
        if s_hit and s_hit[1] and e_hit[1] < s_hit[1]:
            end_date = the_date + timedelta(days=1)
            warnings.append(
                f"结束时刻 {e_hit[1].strftime('%H:%M:%S')} 早于开始"
                f"{s_hit[1].strftime('%H:%M:%S')}，按跨夜处理"
                f"（结束日期取 {end_date.isoformat()}）"
            )
        end_dt = datetime.combine(end_date, e_hit[1])
    else:
        end_dt = None
    # 跨天：结束早于开始说明过了 0 点
    if start_dt and end_dt and end_dt < start_dt:
        end_dt = end_dt.fromordinal(end_dt.toordinal() + 1)
    return start_dt, end_dt, the_date


# ---------------------------------------------------------------------------
# 主解析函数
# ---------------------------------------------------------------------------


def parse_generic_order(
    text: str,
    reference_date: date | None = None,
    *,
    platform: str | None = None,
) -> ParsedGenericOrder:
    """解析一张充电订单截图（通用版式）。

    Args:
        text: OCR 原始文本（按行）。
        reference_date: 补年份用的参考日期（图片 EXIF / 文件名）。
            **绝不使用当前年份**（任务书 5.4）。
        platform: 识别规则名，用于少量平台微调；None 表示纯通用。

    Returns:
        ParsedGenericOrder。识别不到的一律 None，缺失项记在 missing_fields。
    """
    out = ParsedGenericOrder(raw_text=text, platform=platform)
    lines = _lines(text)
    warnings = out.warnings
    # 平台微调 + 内容自动识别（规则判 UNKNOWN 时也能落到正确版式）
    tweak: dict = dict(PLATFORM_TWEAKS.get(platform or "", {}))
    for key, value in _auto_tweaks(text).items():
        tweak.setdefault(key, value)

    # ---- 金额（M-29：OCR 的总金额永远写 total_amount）----
    out.total_amount, label = _pick(lines, TOTAL_ALIASES, _money_of)
    if label:
        out.sourced["total_amount"] = label
    if out.total_amount is None and tweak.get("one_line_layout"):
        # 高德聚合页 / 新电途紧凑页：总额是独立一行的裸金额
        #   高德聚合页：`¥17.08` + `充电总度数：14.66度`
        #   新电途紧凑页：`总计￥8.35`
        for line in lines[:12]:
            t = line.strip()
            if not RE_MONEY.fullmatch(t):
                continue
            value = _money_of(t)
            if value is not None and value > 0:
                out.total_amount = value
                out.sourced["total_amount"] = "裸金额行"
                break

    # ---- 时段收费明细（高德充电服务版式，2026-12-06）----
    #
    # 用户报：
    #   「充电订单ID 4和6，订单号无法识别，充电量和时长识别错误（没有累加）。
    #     电费和服务费识别正确（多组累加）。」
    #
    # 原文结构（高德车服 / 库仑充电）：
    #
    #     时段收费明细
    #     总充电度数：12.33度                    ← 时段 1
    #     充电时间：2026/12/0501:43-2026/12/0502:00
    #     充电时长：17分钟
    #     电费（￥0.43/度）：￥5.32
    #     服务费（￥0.15/度）：￥1.85
    #     总充电度数：17.31度                    ← 时段 2
    #     充电时间：...-...
    #     充电时长：30分钟
    #     电费（￥0.43/度）：￥7.46
    #     服务费（￥0.15/度）：￥2.60
    #     总充电度数：1.26度                     ← 时段 3
    #     ...
    #
    # ⚠ 三个坑（都实测踩到）：
    #   ① 电量/时长**必须累加**：`_pick` 只取第一个匹配 → 只拿到时段 1
    #      （实测 #4 得 16.75，真值 25.40；#6 得 12.33，真值 30.90）
    #   ② 电费/服务费里的括号含**单价** `（￥0.43/度）`：
    #      `_pick` 匹配到「电费」后会先取同行的 `0.43` ——
    #      实测 #6 的 electricity_fee=0.43（真值 13.32 是逐段相加）
    #   ③ 顶部的「电费 ￥13.32」和底部的「电费（￥0.43/度）：￥5.32」
    #      是**两个东西**：顶部是合计，底部是分时段
    #
    # 正解：
    #   · 识别「时段收费明细」段落范围
    #   · 段内 `总充电度数：X` 全部相加 → energy_kwh
    #   · 段内 `充电时长：X分钟` 全部相加 → duration_minutes
    #   · 段内 `电费（单价）：金额` 只取**冒号后半段**的金额相加
    #   · 段外的顶部合计优先（它已是合计，不该再加一次）
    seg = _period_detail_segment(lines)

    out.electricity_fee = _pick(lines, ELEC_ALIASES, _money_of)[0]
    out.service_fee = _pick(lines, SERVICE_ALIASES, _money_of)[0]

    # 段内分时累加（覆盖上面可能取错的「单价」）
    period_elec, period_service, period_kwh, period_dur = _sum_period_details(seg)
    if period_elec is not None:
        out.electricity_fee = period_elec
        out.sourced["electricity_fee"] = "时段明细累加"
    if period_service is not None:
        out.service_fee = period_service
        out.sourced["service_fee"] = "时段明细累加"

    # 页面上的「实付金额 / 实际支付」只做勾稽，**绝不写 paid_amount**
    page_paid = None
    for lbl in ("实付金额", "实际支付", "已支付金额", "实付"):
        value, hit_label = _pick(lines, (lbl,), _money_of)
        if value is not None:
            page_paid = value
            out.sourced["page_paid"] = hit_label
            break
    out.paid_amount = None

    # 页面上的优惠（高德红包等）—— 用户 2026-12-11（ID86）
    #
    # 用户原话：
    #   「拖入图片 没有识别到 高德红包的优惠。
    #     所以没有提供 实付的下拉填入按钮」
    #
    # 原文长这样：
    #       应付金额   12.36
    #       电费       9.88
    #       服务费     2.48
    #       高德红包   -1.24     ← 这行之前被完全忽略
    #       实付金额   11.12
    #
    # ⚠ 两个字段都只是**提示信息**，不进业务表：
    #   · displayed_paid     → 编辑弹窗显示「图片上识别到：11.12」+ 绿色箭头，
    #                          用户点了才写 paid_amount。
    #   · displayed_discount → 让用户看懂 12.36 - 1.24 = 11.12 这段关系。
    # ⚠⚠ 2026-12-11（用户，第二次反馈）：
    #
    #   用户原话：
    #     「编辑充电记录 #96 重新识别 就是2.7 没有优惠
    #       还是会有实付（元） 图片：2.7的绿色箭头。」
    #
    #   问题：原来只要页面上有「实付金额」就返回 `displayed_paid`，
    #   **不管有没有优惠**。于是「实付 = 应付 = 2.70」这种无优惠的订单
    #   也会冒出绿色箭头 —— 完全没信息量，反而干扰。
    #
    #   正确语义：`displayed_paid` 的价值在于「**有优惠，所以实付不等于应付**」。
    #   没有优惠时，实付 = 应付，直接用 total_amount 即可，
    #   不需要用户再点一次箭头。
    #
    #   判据：**两者相差 > 0.005**（有优惠）才返回；相等就不返回。
    #   ⚠ 保留小容差（0.005 元）：避免浮点/四舍五入差异造成误判。
    if (
        page_paid is not None
        and out.total_amount is not None
        and abs(page_paid - out.total_amount) > 0.005
    ):
        out.displayed_paid = page_paid
    else:
        # 实付与应付相同（无优惠）→ 不提供实付提示
        out.displayed_paid = None

    # 识别优惠行：标签含「红包 / 优惠 / 抵扣 / 减免」，且值带负号或明确是减项
    for i, line in enumerate(lines):
        t = _norm(line)
        if not re.search(r"(红包|优惠|抵扣|减免|便惠)", t):
            continue
        # 同行取值：「高德红包 -￥1.24」
        m = re.search(r"-\s*[￥￥]\s*(\d+(?:\.\d+)?)", line)
        if m:
            out.displayed_discount = float(m.group(1))
            out.sourced["discount"] = "红包/优惠行"
            break
        # 标签在上、值在下：「高德红包」+ 「-￥1.24」
        if i + 1 < len(lines):
            m2 = re.search(r"-\s*[￥￥]\s*(\d+(?:\.\d+)?)", lines[i + 1])
            if m2:
                out.displayed_discount = float(m2.group(1))
                out.sourced["discount"] = "红包/优惠行"
                break

    if (
        page_paid is not None
        and out.total_amount is not None
        and abs(page_paid - out.total_amount) > 0.02
    ):
        warnings.append(
            f"页面「实付」({page_paid}) 与取到的订单总额({out.total_amount}) 不一致；"
            f"按规则只把总额写入 total_amount，实付留给人工确认。"
        )

    if None not in (out.total_amount, out.electricity_fee, out.service_fee):
        expected = round(out.electricity_fee + out.service_fee, 2)
        if abs(expected - out.total_amount) > 0.02:
            warnings.append(
                f"电费({out.electricity_fee}) + 服务费({out.service_fee}) = {expected}，"
                f"与总额({out.total_amount}) 不一致，需人工核对。"
            )

    # ---- 电量 ----
    #
    # ⚠ 2026-12-06：**时段明细累加优先于 `_pick`**。
    #
    #   `_pick` 只取第一个匹配 → 多时段版式只拿到时段 1 的电量。
    #   实测 #4：16.75（真值 16.75+8.65=25.40）、
    #           #6：12.33（真值 12.33+17.31+1.26=30.90）。
    if period_kwh is not None:
        out.energy_kwh = period_kwh
        out.sourced["energy_kwh"] = "时段明细累加"
    else:
        out.energy_kwh = _pick(lines, KWH_ALIASES, _kwh_of)[0]
    if out.energy_kwh is None:
        m = RE_KWH.search(text)
        if m:
            out.energy_kwh = float(m.group(1))

    # 单价口径（用户 2026-11-14）：total_amount / energy_kwh
    if out.total_amount is not None and out.energy_kwh:
        out.unit_price = round(out.total_amount / out.energy_kwh, 5)

    # ---- 订单编号 / 桩号 ----
    out.order_no = _extract_order_no(
        lines, warnings, strip_tail=bool(tweak.get("order_no_strip_tail"))
    )
    out.charger_id = _extract_charger_id(lines, warnings)

    # ---- 站名 ----
    # ⚠ 2026-11-27 补强：站名末尾常粘连平台字段
    #   （`…充电站 (示例方向）国网桩扫码充电`），统一在出口处砍掉。
    #   放在调用点而不是函数内每处 return —— 函数里有 10 多个返回分支，
    #   逐个改容易漏；这里一个出口全覆盖。
    out.station_name = _trim_station_tail(
        _extract_station(lines, tweak, warnings)
    )

    # ---- 日期 / 起止时间 ----
    start_dt, end_dt, the_date = _extract_start_end(
        lines, tweak, reference_date, warnings
    )
    out.charge_date = the_date
    out.start_time = start_dt
    out.end_time = end_dt

    # ---- 时长 ----
    #
    # ⚠ 2026-12-06：时段明细累加优先。
    #   实测 #4：`_pick` 只得 24（时段 1），真值 24+29=53。
    # ⚠ 2026-12-10（用户定口径）：多时段订单**不优先用时段累加**。
    #
    #   原因：时段明细里每个时段只写整分钟（`25分钟` / `18分钟`），
    #   累加得到 43.0 —— 是整数，丢掉了秒级精度。
    #   而按起止时间相减能得到 42.83（含秒），与其他所有订单口径一致。
    #
    #   实测差异（都差不到 1 分钟，但精度不同）：
    #       #207  时段累加 43.0    起止时间 42.83
    #       #254  时段累加 53.0    起止时间 52.82
    #       #255  时段累加 57.0    起止时间 57.13
    #       #259  时段累加 1.0     起止时间 0.92
    #
    #   用户要求「时长全部保留 2 位小数」，所以统一走起止时间。
    #   时段累加值仍保留在 `_sum_period_details` 的返回值里（给电量/费用用），
    #   只是不再作为时长的第一优先来源。
    # 时长取值优先级（2026-12-10 用户定口径：全部保留 2 位小数）：
    #
    #   ① 明确的时长标签（充电时长 / 充电用时 / 时长）→ 允许冒号格式
    #   ② 歧义标签「用时」→ 只认带中文单位的写法（防把时刻当时长，#106）
    #   ③ 全文正则 → 兜底（`10分钟23秒`）
    #   ④ 起止时间相减 → 最终兜底（见下方）
    #
    #   ⚠ 时段明细累加**不作为时长来源**：它只有整分钟、丢秒级精度。
    #     实测 #207 累加 43.0 / 起止 42.83，#259 累加 1.0 / 起止 0.92。
    #     用户要求统一 2 位小数，所以时段累加值仅留作参考。
    if period_dur is not None:
        out.sourced["duration_period_sum"] = period_dur

    # ==================================================================
    # 时长口径（2026-12-10 用户最终确定）
    # ==================================================================
    #
    # 用户要求：「时长精度提高到 *.00」「全部保留 2 位小数」。
    #
    # **起止时间优先，标签 / 时段累加 / 全文正则只作兜底。**
    #
    # 为什么是这个顺序（三条都是实测教训）：
    #
    # ① 起止时间最准：是两个精确时刻相减，含秒。
    #    标签里的「47分钟」是页面四舍五入后的展示值，丢了秒。
    #       #103  起止 47.22   标签 47.0
    #       #156  起止 176.78  标签 177.0
    #       #233  起止 45.22   标签 46.0
    #
    # ② 时段明细的「充电时长」是**分段值**，不是总时长。
    #    用它会把总时长算小一半以上：
    #       #254  时段第一段 24 分钟 / 实际总时长 52.82
    #
    # ③ 时段累加值是整分钟求和，精度低于起止时间：
    #       #207  累加 43.0 / 起止 42.83
    #       #259  累加 1.0  / 起止 0.92
    #
    # 只在**起止时间拿不到**（缺失 / 相减为负）时才用后面的兜底。
    # ⚠ 负值一律不用 —— 充电时长不可能是负数（用户 2026-12-10 明确）。
    _dur_from_times = None
    if out.start_time and out.end_time:
        _raw_delta = round(
            (out.end_time - out.start_time).total_seconds() / 60, 2
        )
        if _raw_delta >= 0:
            _dur_from_times = _raw_delta

    if _dur_from_times is not None:
        out.duration_minutes = _dur_from_times
        out.sourced["duration"] = "起止时间"
    else:
        # ---- 兜底 1：显式时长标签（允许冒号格式，如 #242 的 00:25:22）
        dur, dur_label = _pick(lines, DURATION_STRONG_ALIASES, _duration_of)
        if dur is None:
            # 兜底 2：歧义别名「用时」，只认带中文单位（防把时刻当时长，#106）
            dur, dur_label = _pick(lines, ("用时",), _duration_unit_only)
        if dur is not None and dur >= 0:
            out.duration_minutes = dur
            out.sourced["duration"] = dur_label
        else:
            # 兜底 3：全文正则（`10分钟23秒`）
            m = RE_DURATION.search(text.replace("\n", " "))
            if m:
                out.duration_minutes = _duration_value(m)
                out.sourced["duration"] = "全文正则"
            elif period_dur is not None:
                # 兜底 4：时段累加（精度最低，但总比没有好）
                out.duration_minutes = period_dur
                out.sourced["duration"] = "时段明细累加"
    if out.duration_minutes is None and out.start_time and out.end_time:
        # ⚠ 2026-12-10：负值保护。
        #   原来这里直接相减写库，没有防 end < start。
        #   实测 #242 的结束时间被 OCR 读错（22:01:15 → 02:01:15），
        #   算出了 -1174.63 分钟。虽然现在优先用原文的「充电时长」，
        #   但这条兜底路径仍可能被别的版式走到，所以必须挡住。
        _delta_min = round(
            (out.end_time - out.start_time).total_seconds() / 60, 2
        )
        # ⚠ 2026-12-10（用户纠正「充电时间不可能是负数」）：
        #   任何负值都说明起止时间之一录错了，绝不写入。
        #   原来写的是 `>= -60`，会放过 -5 分钟这种小负值 —— 那也是错的。
        if _delta_min >= 0:
            out.duration_minutes = _delta_min
        else:
            warnings.append(
                f"结束时间早于开始时间 {-_delta_min:.2f} 分钟，"
                f"疑似起止时间录错，时长未自动计算，请人工核对。"
            )
        warnings.append("未识别到时长标签，已按起止时间推算。")

    # ---- SOC ----
    start_soc, end_soc = _extract_soc(lines, tweak, warnings)
    out.start_soc = start_soc
    out.end_soc = end_soc

    # ⚠ 2026-11-30（用户明确）：按「充电结束方式」修正结束 SOC
    #
    # 案发（云快充2026 Screenshot_20260101_000000）：
    #     `结束充电方式` → `结束充电，SOC达到100%`     ← 真实结束条件
    #     `充电结束SOC`  → `99%`                      ← 后台没刷新，停在 99
    #
    # 用户原话：
    #     「结束充电，SOC达到100% 这个是对的，充电结束SOC100时候就停了，
    #       充电后台系统没更新所以显示充电结束SOC99。
    #       再加一条件如果遇到结束充电，SOC达到100%
    #       就把识别到的充电结束SOC修正为100%，同时在OCR异常管理发一条通知」
    #
    # 判据（两条都满足才改，避免误改）：
    #   ① 原文有「结束充电方式」标签，且内容含「SOC达到100%」
    #   ② 识别到的 end_soc 确实不是 100（等于 100 就无需改）
    #
    # 修正要留痕：`soc_corrected_from` 记原值，服务层据此发通知。
    corrected = _correct_end_soc_by_stop_reason(out, lines, warnings)
    if corrected:
        out.soc_corrected_from = corrected

    if out.start_soc is not None and out.end_soc is not None:
        out.soc_delta = out.end_soc - out.start_soc

        # SOC 反向（结束 < 起始）说明识别错了。
        #
        # ⚠ 2026-11-30 更新：如果上面已经按「SOC达到100%」修正过，
        #   就不会再出现反向，这条告警自然不触发。
        #   只有「没有结束方式旁证」却仍反向时，才需要人工判断。
        if out.end_soc < out.start_soc:
            hint = ""
            for line in lines:
                if "SOC达到" in line or "SOC 达到" in line:
                    hint = f"（原文另有一行「{line}」）"
                    break
            warnings.append(
                f"SOC 反向：起始 {out.start_soc}% → 结束 {out.end_soc}%，"
                f"充电过程中电量不应下降，疑似 OCR 误读{hint}"
            )

    # ---- 缺失清单（paid_amount 是人工字段，不算解析缺失）----
    MANUAL_ONLY = {"paid_amount"}
    for name, value in out.mapped_fields().items():
        if name in MANUAL_ONLY:
            continue
        if value is None:
            out.missing_fields.append(name)

    return out


#: 「结束充电方式」的标签（不同平台写法）
STOP_REASON_LABELS = ("充电结束方式", "结束方式", "充电结束原因", "结束原因")

#: 表示「充到 100% 才停」的表述
STOP_SOC_FULL_RE = re.compile(
    r"SOC\s*达到\s*100\s*%|SOC\s*达\s*100\s*%|充满|电池充满"
)


def _correct_end_soc_by_stop_reason(
    out: "ParsedGenericOrder", lines: list[str], warnings: list[str]
) -> float | None:
    """按「充电结束方式」把结束 SOC 修正为 100。

    用户 2026-11-30 明确：
        「结束充电，SOC达到100% 这个是对的，充电结束SOC 100时候就停了，
          充电后台系统没更新所以显示充电结束SOC99。
          再加一条如果遇到 结束充电方式 / 结束充电，SOC达到100%
          就把识别到的充电结束SOC修正为100%，同时在OCR异常管理发一条通知」

    为什么这是「修正」而不是「猜」：
      · 图上有**两个独立信息源**：结束方式说 100%、SOC 数字说 99
      · 用户作为业务方明确解释了原因（后台未刷新）并授权修正
      · 修正方向唯一（只能是 100，不可能是别的值）

    判据（两条都满足才改）：
      ① 原文「结束充电方式」标签下的内容含 `SOC达到100%`
      ② 当前 end_soc 不是 None 且不等于 100（已经是 100 就不用改）

    Returns:
        被覆盖的原值（供调用方发通知）；没修正返回 None。
    """
    if out.end_soc is None:
        return None
    if abs(float(out.end_soc) - 100.0) < 0.01:
        return None            # 已经是 100，无需修正

    # 找「结束充电方式」标签，读它的值（同行或下一行）
    reason_text = ""
    for i, line in enumerate(lines):
        for label in STOP_REASON_LABELS:
            if not line.startswith(label):
                continue
            rest = line[len(label):].strip().lstrip("：:").strip()
            if rest:
                reason_text = rest
            elif i + 1 < len(lines):
                reason_text = lines[i + 1].strip()
            if reason_text:
                break
        if reason_text:
            break

    if not reason_text:
        return None
    if not STOP_SOC_FULL_RE.search(reason_text):
        return None

    original = float(out.end_soc)
    out.end_soc = 100.0
    warnings.append(
        f"结束 SOC 已按「{reason_text}」修正：{original:g}% → 100%"
        f"（平台后台未刷新，实际是充到 100% 才停）"
    )
    return original


def _duration_of(s: str | None) -> float | None:
    """解析时长文本 → 分钟数（2 位小数）。

    支持三种写法：
        `35分钟` / `1小时6分钟` / `5分5秒`   → 中文单位（RE_DURATION）
        `00:25:22` / `1:06:16`              → 冒号分隔（RE_DURATION_CLOCK）
        `25:22`                             → 分:秒（两位在前的冒号写法）

    ⚠ 2026-12-10（订单 #242）：原文写的是
           充电时长
           00:25:22
       `RE_DURATION` 认不出冒号写法，时长只好退回按起止时间算；
       而那张图的结束时间被 OCR 读错（22:01:15 → 02:01:15），
       于是算出 -1174.63 分钟这种荒唐值。

    ⚠ 为什么在这里加冒号支持是安全的：
       本函数只被 `_pick(lines, DURATION_ALIASES, _duration_of)` 调用，
       而 `_pick` 只在**「充电时长」标签的同行/邻行**取候选值 ——
       起止时间那几行根本不会进到这里。
       所以不会出现「把 21:35:53 当成长度 21 小时」的误判。
    """
    if not s:
        return None

    # 先按中文单位匹配（最明确，优先）
    m = RE_DURATION.search(s)
    if m:
        return _duration_value(m)

    # 再按冒号分隔匹配（HH:MM:SS / MM:SS）
    mc = RE_DURATION_CLOCK.search(s)
    if mc:
        return _duration_value_clock(mc)

    return None


def _duration_unit_only(s: str | None) -> float | None:
    """只认**带中文单位**的时长（`10分钟23秒` / `1小时6分`），不认裸冒号。

    ⚠ 2026-12-10（订单 #106）：

        2026年04月13日
        ·10分钟23秒      ← 真时长 10.38 分
        05:45:48
        用时            ← 「用时」在这里是起止时间的分隔词
        05:56:11        ← 结束时刻，不是长度！

    如果允许冒号格式，`05:56:11` 会被读成 5 小时 56 分 11 秒 = 356.18 分钟。

    判据：**只有带「分/分钟/小时/秒」这些字，才能确定那是时长**。
    纯数字加冒号的，外观上和时刻完全一样，一律不认。
    """
    if not s:
        return None
    m = RE_DURATION.search(s)
    if not m:
        return None
    return _duration_value(m)


def _duration_value(m: re.Match) -> float:
    hours = int(m.group(1) or 0)
    minutes = int(m.group(2) or 0)
    seconds = int(m.group(3) or 0)
    return round(hours * 60 + minutes + seconds / 60, 2)


def _duration_value_clock(m: re.Match) -> float | None:
    """`HH:MM:SS` 或 `MM:SS` → 分钟数。

    ⚠ 两种写法的歧义靠「有没有第三组」区分：
        `00:25:22` → 三组 = 时:分:秒 → 25.37 分钟
        `25:22`    → 两组 = 分:秒   → 25.37 分钟

    合理性校验（防把时刻误当长度）：
      · 分、秒都必须 < 60
      · 小时不超过 72（没有充电能超过 3 天）
    不满足就返回 None，宁可让调用方退回按起止时间算。
    """
    try:
        a = int(m.group(1))
        b = int(m.group(2))
        c_raw = m.group(3)
    except (TypeError, ValueError):
        return None

    if c_raw is None:
        # MM:SS
        if not (0 <= b < 60):
            return None
        if a >= 60:          # 分钟数 >= 60 更可能是「时:分」的时刻，不是长度
            return None
        return round(a + b / 60, 2)

    # HH:MM:SS
    c = int(c_raw)
    if not (0 <= b < 60 and 0 <= c < 60):
        return None
    if a > 72:
        return None
    return round(a * 60 + b + c / 60, 2)


#: 用于反查行号的字段（字段名 → 从 ParsedGenericOrder 取值的方式）
_EVIDENCE_FIELDS = (
    "order_no", "charge_date", "start_time", "end_time",
    "total_amount", "electricity_fee", "service_fee", "energy_kwh",
    "unit_price", "duration_minutes",
    "start_soc", "end_soc", "soc_delta",
    "station_name", "charger_id",
)


def _needles_of(field: str, value) -> list[str]:
    """把字段值转成「在 OCR 文本里找得到」的候选子串。

    为什么要多形态：解析器存的是规整值（`12.3`、`2026-05-25T11:03:29`），
    而 OCR 原文是各种写法（`¥12.30`、`11:03:29`）。直接拿值去搜索永远找不到。

    每种字段给几个候选，命中任一个即可定位行。
    """
    if value is None:
        return []

    import datetime as _dt

    if isinstance(value, _dt.datetime):
        # 时间：原文可能只有 `11:03:29`，也可能带日期
        return [value.strftime("%H:%M:%S"), value.strftime("%Y-%m-%d %H:%M:%S"),
                value.strftime("%m-%d %H:%M:%S")]
    if isinstance(value, _dt.date):
        return [value.strftime("%Y-%m-%d"), value.strftime("%m月%d日"),
                value.strftime("%m-%d")]
    if isinstance(value, float):
        # 金额/电量：原文位数可能不同（12.3 vs 12.30 vs 12.3000）
        out = []
        for digits in (1, 2, 3, 4, 5):
            s = f"{value:.{digits}f}"
            if s not in out:
                out.append(s)
        # 整数情形（如 100.0 → 100）
        if float(value).is_integer():
            out.insert(0, str(int(value)))
        return out

    return [str(value)]


def build_evidence(parsed: "ParsedGenericOrder", lines: list[dict]) -> dict:
    """按字段值反查它在 OCR 原文里的**行号与置信度**。

    用户 2026-11-30：「依据行号 / 置信度 全是 —。而且左边 OCR 结果也没标注出行号」

    本地解析器不记录行号（它是按「标签 + 就近取值」抽的，不是按行索引），
    所以这里在解析完之后做一次反查：

        对每个字段值，在 OCR 的 `lines` 里找包含它的行，
        取**第一个命中**的行号（0-based）+ 该行的 OCR 置信度。

    为什么取第一个命中而不是全部：
      一个值可能出现在多处（`12.30` 在「充电费用」和「实付」都出现）。
      界面上列一堆行号反而看不清；给第一个就能帮人快速定位。

    为什么置信度取 OCR 的 score：
      那是「这个字认得多准」的真实度量。解析器自己的可信度已经在
      `warnings` 里表达了，两者不同维度。

    Args:
        parsed: 解析结果。
        lines: OCR 行（每项含 `text` / `score`）。

    Returns:
        `{field: {"evidence_lines": [行号...], "confidence": "98.0%"}}`；
        找不到的字段不出现（前端显示 —）。

    ⚠ 2026-11-30 支持**跨行拼接**：
      用户报 `Screenshot_20260505_000000`（E充电）——

          21 订单编号
          22 017098563676129896500
          23 93504501892363860        ← 订单号跨 22、23 两行
          24 桩编号
          25 017098563676129896500
          26 935                       ← 桩号跨 25、26 两行

      解析器把两行拼成一个值（38 位 / 21 位），
      但**任何单独一行都不含这个完整值**，所以老的整串匹配：
        · 订单号完全找不到 → 依据全空（前端显示 —）
        · 桩号只匹配到第 25 行 → 漏掉第 26 行的 `935`

      现在：整串找不到时，从该字段所在**标签行**开始，
      依次试探「把接下来 N 行拼起来能否覆盖完整值」，
      能覆盖就把这些行都记进 `evidence_lines`。

      为什么从标签行开始：跨行拼接一定是「标签 + 值被拆成几行」这个形态，
      标签行是唯一可靠的起点（直接全文滑动会误匹配到别处的数字）。
    """
    if not lines:
        return {}

    out: dict = {}
    for field in _EVIDENCE_FIELDS:
        value = getattr(parsed, field, None)
        if value is None:
            continue
        needles = [n for n in _needles_of(field, value) if n]
        if not needles:
            continue

        # ⚠ 顺序：先试跨行，再退回单行。
        #
        #   为什么不能先单行：`charger_id = 017098563676129896500935`（21 位）
        #   的第 25 行 `017098563676129896500`（21 位里的前 21 位）**本身**就
        #   是 needle 之一（`_needles_of` 会给原值，也会给各种格式化版本），
        #   单行匹配会命中它然后直接返回，从而漏掉第 26 行的 `935`。
        #
        #   跨行匹配要求从标签行起、拼接若干行**完整覆盖** needle，
        #   条件更严；覆盖不了才退回单行。
        hit = _locate_across_lines(lines, needles, field)
        if hit is None:
            # ⚠ 必须传 field：`_locate_single_line` 靠它反查标签，
            #   不传就会退化成「全局第一个命中」——
            #   实测导致 `charger_id` 匹配到「终端名称」那一行。
            hit = _locate_single_line(lines, needles, field)
        if hit:
            out[field] = hit
    return out


def _locate_single_line(
    lines: list[dict], needles: list[str], field: str = ""
) -> dict | None:
    """最常见情况：完整值就在某一行里。

    ⚠ 2026-11-30：不能简单取「第一个命中」。

      实测 `Screenshot_20260505_000000`（E充电）：

          21 订单编号
          22 017098563676129896500     ← 订单号的前半段
          23 93504501892363860
          24 桩编号
          25 017098563676129896500     ← 桩号的前半段（与 22 行文本完全相同！）
          26 935

      `charger_id` 的值是 `017098563676129896500`，
      第 22 行和第 25 行的文本**一模一样**，第一个命中就落在 22 行 ——
      但那是订单号的位置，不是桩号的。

      所以：有标签信息时，优先找**紧跟在该字段标签行之后**的那次命中。
      没有标签（或标签后找不到）才退回全局第一个命中。
    """
    labels = _labels_of(field)

    # ① 有标签：按别名优先级找，先找到标签就用它的下方命中
    if labels:
        for label in labels:
            label_present = False
            for idx, line in enumerate(lines):
                text = str(line.get("text") or "").strip()
                if not text:
                    continue
                if not (text == label or text.startswith(label)):
                    continue
                label_present = True
                # 从标签行往下找（最多看几行，避免跑到很远处）
                for j in range(idx + 1, min(idx + 1 + _MAX_SPAN + 1, len(lines))):
                    cand = str(lines[j].get("text") or "")
                    if cand and any(n in cand for n in needles):
                        score = lines[j].get("score")
                        return {
                            "evidence_lines": [j],
                            "confidence": (
                                f"{float(score) * 100:.1f}%" if score else ""
                            ),
                            "source_text": cand.strip()[:60],
                        }
            # 高优先级标签存在就不再试低优先级的（口径与跨行匹配一致）
            if label_present:
                break

    # ② 没标签 / 标签后没找到：全局第一个命中
    for idx, line in enumerate(lines):
        text = str(line.get("text") or "")
        if text and any(n in text for n in needles):
            score = line.get("score")
            return {
                "evidence_lines": [idx],
                "confidence": f"{float(score) * 100:.1f}%" if score else "",
                "source_text": text.strip()[:60],
            }
    return None


#: 跨行拼接最多往下试几行。
#: 2 行够覆盖实测的所有情形（订单号/桩号被拆成两段）；
#: 给到 3 是留一点余量，再多就可能把无关行卷进来。
_MAX_SPAN = 3


def _locate_across_lines(
    lines: list[dict], needles: list[str], field: str
) -> dict | None:
    """值被拆到连续几行：从标签行起，试着拼接后续行覆盖完整值。

    ⚠ 2026-11-30 两个关键约束（都是踩出来的）：

    **① 必须按别名优先级遍历，不能按行顺序**

        石化易电那张图的标签行：

            idx35 「终端名称」      ← 也是 charger_id 的别名（排在后面）
            idx37 「电桩编号」      ← 更明确的标签（排在前面）

        按行顺序会先撞上「终端名称」，再从它往下拼 3 行，
        把「电桩编号」和真值都卷进来 → 报成 [37, 38, 39] 三行（含终端名称）。

        按别名优先级先找「电桩编号」，就是正确的单行。

    **② 拼接的第一行必须**自身**就是值，不能跨过中间行**

        跨行拼接的形态是「标签行 → 值的第 1 段 → 值的第 2 段」，
        值的第 1 段一定**紧邻**标签行。
        如果标签行的下一行不含值、要再往下才找到，
        说明这个标签跟值不是一对（像上面的「终端名称」），应当放弃。
    """
    labels = _labels_of(field)
    if not labels:
        return None

    clean_needles = [n.replace(" ", "") for n in needles if n.strip()]

    # ① 按别名优先级遍历该字段的所有标签
    for label in labels:
        #: 这个标签在本图中是否**存在**（不管值取没取到）
        label_present = False

        for idx, line in enumerate(lines):
            text = str(line.get("text") or "").strip()
            if not text:
                continue
            if not (text == label or text.startswith(label)):
                continue
            label_present = True

            # ② 从下一行开始拼接（span 至少 2：单行的情形让给 _locate_single_line）
            for span in range(2, _MAX_SPAN + 1):
                chunk = lines[idx + 1: idx + 1 + span]
                if len(chunk) < span:
                    break
                # ⚠ 拼接时要**跳过纯噪声行**（`口`/`》`/`|`）。
                #
                #   实测：`017098563676129896500` + `口` + `935` 三行拼起来是
                #   `017098563676129896500口935`，中间夹个「口」就匹配不到
                #   完整值 `017098563676129896500935`。
                #   而 `_extract_charger_id` 续接时是跳过噪声的 ——
                #   两边口径必须一致，否则「值取到了、依据却找不到」。
                meaningful = [
                    c for c in chunk if not _is_punct_noise(str(c.get("text") or ""))
                ]
                if not meaningful:
                    continue
                joined = "".join(
                    str(c.get("text") or "") for c in meaningful
                ).replace(" ", "")
                if not joined:
                    continue
                if not any(n in joined for n in clean_needles):
                    continue

                # ③ 第一行单独就能覆盖 → 不算跨行（交给单行匹配）
                first_text = str(chunk[0].get("text") or "").replace(" ", "")
                if any(n in first_text for n in clean_needles):
                    continue

                # ④ 第一行必须是**值的一部分**（纯数字/字母数字片段）。
                #    如果第一行是另一个标签（如「电桩编号」），说明这个标签
                #    跟值不是一对 → 放弃，交给更明确的那个标签。
                if _looks_like_label(first_text):
                    break

                scores = [
                    float(c["score"]) for c in meaningful
                    if c.get("score") is not None
                ]
                # 多行时置信度取**最低**那一行 ——
                # 拼接值只要有任一段认错就整体错了，报最差的那行更有意义
                conf = f"{min(scores) * 100:.1f}%" if scores else ""
                # 行号只报**有内容的行**的下标（跳过 `口` 这种纯噪声）。
                # 左侧高亮一个噪声字符没有意义，反而干扰阅读。
                line_idxs = [
                    idx + 1 + k for k, c in enumerate(chunk)
                    if not _is_punct_noise(str(c.get("text") or ""))
                ]
                return {
                    "evidence_lines": line_idxs,
                    "confidence": conf,
                    "source_text": joined[:60],
                }

        # ⑤ 高优先级标签**存在**时，不再尝试低优先级标签。
        #
        #    实测（石化易电 Screenshot_20251127_000000）：
        #       idx35 「终端名称」   ← 别名优先级 6
        #       idx37 「电桩编号」   ← 别名优先级 0
        #    图里两个标签都在。若不在此处停，「终端名称」会被继续尝试，
        #    然后从它往下拼 3 行把「电桩编号」和真值都卷进来 →
        #    报成 [37, 38, 39]。而正确答案就是「电桩编号」下面那两行。
        if label_present:
            break

    return None


def _looks_like_label(text: str) -> bool:
    """这段文字是不是某个「标签」（而不是编号的一部分）。

    跨行拼接时用来排除「跨过另一个标签」的情况：
    第一行如果是标签，说明当前标签跟值不是一对。
    """
    t = (text or "").strip()
    if not t:
        return False
    all_labels = set(CHARGER_ALIASES) | set(
        lb for v in _EVIDENCE_FIELD_LABELS.values() for lb in v
    )
    return any(t == lb or t in lb or lb in t for lb in all_labels if lb)


#: 字段 → 它的标签别名（用于跨行拼接时定位起点）
_EVIDENCE_FIELD_LABELS: dict[str, tuple[str, ...]] = {
    "order_no": (
        "订单编号", "订单号", "充电单号", "交易单号", "订单 ID", "订单ID",
    ),
    "charger_id": CHARGER_ALIASES,
}


def _labels_of(field: str) -> tuple[str, ...]:
    """取字段对应的标签别名；没有登记说明这个字段不跨行，返回空。"""
    return _EVIDENCE_FIELD_LABELS.get(field, ())


__all__ = [
    "ParsedGenericOrder",
    "parse_generic_order",
    "PLATFORM_TWEAKS",
    "build_evidence",
]
