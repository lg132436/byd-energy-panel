"""从图片本身推断「拍摄日期」——用于补齐截图里缺失的年份。

用户 2026-11-14 明确的三级优先级
--------------------------------
> 「石化易电截图只有「11月21日」，没有年份。如果截图 OCR 获取不到年份
>   就按照优先级 **EXIF → 文件名** 获取，不过还没有就说明满足缺少
>   3 条核心数据的条件，走通知。」

所以：
    1. **OCR 文本里的完整日期**（如 `2026年08月24日`）——最先，由各解析器处理
    2. **EXIF DateTimeOriginal** —— 图片自带的拍摄时间
    3. **文件名里的日期** —— 形如 `Screenshot_20251122_000000.jpg`、
       `mmexport1764221570836.jpg`、`com.tencent.mm_20251122000000.jpg`
    4. 都没有 → 返回 None，让上层判定「缺 charge_date」并发入库失败通知

**绝不使用「当前年份」兜底**（任务书 5.4 明令禁止）。

订单号解码年份（用户 2026-11-17 新增，优先级高于 EXIF / 文件名）
--------------------------------------------------------------
> 用户原文：「年份优先看订单号有没有，剩下只来自 EXIF 或文件名。」
> 追问适用范围：「10位以上的，20开头的都可以试试」

因此 `infer_reference_date` 的实际优先级变成：

    1. OCR 文本里的完整日期      （由各解析器自己处理，本模块不管）
    2. **订单号解码**            ← 新增，需调用方传入 `order_no`
    3. EXIF
    4. 文件名
    5. 都没有 → None（绝不补当前年份）

解码规则（M-05 实测）：**≥10 位纯数字**，前 6 位按 `YYMMDD` 解，
`YY` 取 20~99（即 20xx 年）。解出的月/日必须是真实日期，否则丢弃。

> 这样比亚迪APP（含小写字母）、国网桩（32 位）这类
> 前 6 位解出非法月日的订单号会被自动挡掉，不会误判。

纯 Python 实现 EXIF 读取
-----------------------
项目运行时只有 opencv + numpy（`.ocrdeps`），没有 Pillow/ExifRead。
所以这里手写一个最小 JPEG APP1(Exif) 解析器，只取 `DateTimeOriginal(0x9003)`
与 `DateTime(0x0132)` 两个标签。代码量不大，也避免了新增依赖。

已知限制（写清楚，不假装支持）
----------------------------
* 只解析 EXIF 的 IFD0 与 Exif 子 IFD，不处理 GPS/缩略图。
* 只支持 little/big endian 两种字节序的 TIFF 头。
* 不是 JPEG（PNG/WebP）时直接跳过 EXIF 分支（这些格式的 EXIF 更少见）。
"""

from __future__ import annotations

import re
import struct
from datetime import date, datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# 文件名里的日期
# ---------------------------------------------------------------------------

#: 常见截图文件名形态（实测覆盖项目中全部 73+3 张图）：
#:   Screenshot_20251122_000000_com_tencent_mm_AppBrandUI00.jpg
#:   Screenshot_20251122_000000.jpg
#:   com.tencent.mm_20251122000000.jpg
#:   mmexport1764221570836.jpg            ← 微信导出的 Unix 毫秒时间戳
#:   IMG_20251122_000000.jpg
_FILENAME_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # 优先：8 位日期（前面必须是非数字，避免从长串中间截取）
    #
    # ⚠ 不能用 `(?!\d)` 做后向限制：`com.tencent.mm_20251122000000`
    # 这类文件名里，8 位日期后面还紧跟 6 位时间（135132），
    # 加了 (?!\d) 就整体匹配不上（实测踩过）。
    # 只要求「前面不是数字」即可，后面允许是数字（那是时间部分）。
    ("ymd", re.compile(r"(?<!\d)(20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])")),
    # 微信导出：mmexport<13位毫秒时间戳>
    ("unix_ms", re.compile(r"mmexport(\d{13})(?!\d)")),
    # Unix 秒级（10 位）：前后都不能是数字
    ("unix_s", re.compile(r"(?<![\d])(1[6-9]\d{8})(?!\d)")),
)


def date_from_filename(name: str | None) -> date | None:
    """从文件名里提取日期。

    Args:
        name: 文件名（可含路径，只取 basename）。

    Returns:
        解析出的日期；解析不到返回 None。

    匹配顺序（实测校准）：
        1. 8 位 YYYYMMDD（最常见，Screenshot_20251122_000000）
        2. mmexport + 13 位毫秒时间戳
        3. 10 位 Unix 秒时间戳

    ⚠ 顺序不能反：`com.tencent.mm_20251122000000` 里既有 8 位日期，
    整串又像 14 位数字；若先匹配 Unix 秒会误取 `2025112213`。
    另外 Unix 秒模式要求前后都不是数字，避免从长串中间截取。
    """
    if not name:
        return None
    base = Path(name).name

    for kind, pattern in _FILENAME_PATTERNS:
        for m in pattern.finditer(base):
            if kind == "ymd":
                y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
                try:
                    return date(y, mo, d)
                except ValueError:
                    continue
            if kind == "unix_ms":
                try:
                    dt = datetime.fromtimestamp(int(m.group(1)) / 1000.0)
                except (ValueError, OSError, OverflowError):
                    continue
                if 1970 <= dt.year <= 2100:
                    return dt.date()
            if kind == "unix_s":
                try:
                    dt = datetime.fromtimestamp(int(m.group(1)))
                except (ValueError, OSError, OverflowError):
                    continue
                if 1970 <= dt.year <= 2100:
                    return dt.date()
    return None


# ---------------------------------------------------------------------------
# 订单号里的日期（用户 2026-11-17：优先级高于 EXIF / 文件名）
# ---------------------------------------------------------------------------

#: 订单号最短长度：用户要求「10 位以上」才尝试解码
_ORDER_NO_MIN_LEN = 10

#: 纯数字（允许订单号里带「丨复制」之类的尾巴，但先剥掉再判断）
_ORDER_NO_DIGITS = re.compile(r"^\d+$")


#: 订单号最短长度。原来按「10 位 YYMMDDHHMM + 6 位随机」定 10 位；
#: 现在多了 8 位 YYYYMMDD 形态（见 `_date_from_yyyy_`），
#: 最短也要 8 位日期 + 至少 2 位后续，故仍取 10。
_ORDER_NO_MIN_LEN = 10


def _date_from_yy_embedded(yy: str, mm: str, dd: str) -> date | None:
    """按 `YYMMDD` 解日期（YY 取 20~99 → 2020~2099）。"""
    try:
        year_num = int(yy)
        month = int(mm)
        day = int(dd)
    except ValueError:
        return None
    if not (20 <= year_num <= 99):
        return None
    try:
        return date(2000 + year_num, month, day)
    except ValueError:
        return None


def _date_from_yyyy_embedded(yyyy: str, mm: str, dd: str) -> date | None:
    """按 `YYYYMMDD` 解日期（YYYY 取 2000~2099）。"""
    try:
        year_num = int(yyyy)
        month = int(mm)
        day = int(dd)
    except ValueError:
        return None
    if not (2000 <= year_num <= 2099):
        return None
    try:
        return date(year_num, month, day)
    except ValueError:
        return None


def date_from_order_no(order_no: str | None) -> date | None:
    """从充电订单号解码出日期。

    支持**两种**编码形态（实测 2026-11-27，220 条语料）：

    **形态 A：`YYMMDD…`（前 6 位）**

        充电单号 = 【10 位 YYMMDDHHMM】+【6 位随机】= 16 位
        例：2611082907094553
            2611080153 → 26年11月08日 01:53
            138253     → 随机数

    **形态 B：`YYYYMMDD…`（前 8 位）** ← 2026-11-27 新增

        例：20260517587892309639
            20260517 → 2026年05月17日
            587892309639 → 后续流水

        为什么之前漏了：原实现只按「前 6 位 YYMMDD」解，
        `202605…` 被读成 `YY=20, MM=26, DD=05` → 26 月，非法 → 直接丢弃。
        用户 2026-11-27 指出「这个明显 2026年05月17日为什么无法解析到」。

        实测依据（`_pgr/_review/check_order_no_date_forms.py`）：
          · 220 条语料里 20 条符合形态 B，跨 5 个平台：
            新电途 9/9、特来电 4/4、星星充电 3/3、驴充充 3/3、通达云 1/1
          · 这 20 条的「前 8 位解出的日期」与实际 charge_date
            **全部一致（20/20，0 处不一致）**
          · 与形态 A **完全不重叠**（两种规则都能解的样本 0 条），
            所以叠加不会互相干扰，也不存在谁优先的歧义。

    判定顺序：**先试 8 位，再试 6 位**。
    理由：`20xx` 开头的 YYYYMMDD 若按 6 位解必然非法（20 月），
    而 `26xx` 开头的 YYMMDD 若按 8 位解必然非法（年份 2611 越界）。
    两者天然互斥，顺序其实不影响结果，这样写只是让意图更清楚。

    Args:
        order_no: 订单号原文（可含「丨复制」「复制」等尾巴）。

    Returns:
        解出的日期；不满足任一形态时返回 None。

    ⚠ 只返回**日期**，不返回时刻。订单号里的 HHMM 只用于交叉校验，
      不作为 `start_time` 依据（M-05：以 OCR 为准，Q18 已定）。
    """
    if not order_no:
        return None
    # 剥掉常见的复制按钮尾巴与分隔符，只留数字部分
    cleaned = re.sub(r"[丨|I]?\s*复制", "", order_no).strip()
    digits = re.sub(r"\D", "", cleaned)
    if len(digits) < _ORDER_NO_MIN_LEN:
        return None

    # ---- 形态 B：YYYYMMDD（8 位）先试 ----
    if len(digits) >= 8:
        d = _date_from_yyyy_embedded(digits[0:4], digits[4:6], digits[6:8])
        if d is not None:
            return d

    # ---- 形态 A：YYMMDD（6 位）----
    return _date_from_yy_embedded(digits[0:2], digits[2:4], digits[4:6])


# ---------------------------------------------------------------------------
# EXIF（最小实现）
# ---------------------------------------------------------------------------

#: EXIF 标签
_TAG_DATETIME = 0x0132        # IFD0: DateTime
_TAG_EXIF_IFD = 0x8769        # IFD0 → Exif 子 IFD 指针
_TAG_DATETIME_ORIGINAL = 0x9003  # Exif 子 IFD: DateTimeOriginal
_TAG_DATETIME_DIGITIZED = 0x9004


def _parse_exif_datetime(raw: bytes) -> datetime | None:
    """EXIF 日期格式固定为 `YYYY:MM:DD HH:MM:SS`，末尾可能带 \\0。"""
    text = raw.split(b"\x00")[0].decode("ascii", "ignore").strip()
    if not text:
        return None
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _read_ifd(
    data: bytes,
    offset: int,
    endian: str,
    *,
    want: dict[int, str],
    collected: dict[str, datetime],
) -> int | None:
    """读一个 IFD，收集指定标签。

    Returns:
        下一个 IFD 的偏移（没有则 None）。
    """
    if offset <= 0 or offset + 2 > len(data):
        return None
    try:
        (count,) = struct.unpack(endian + "H", data[offset:offset + 2])
    except struct.error:
        return None

    pos = offset + 2
    for _ in range(count):
        if pos + 12 > len(data):
            break
        try:
            tag, dtype, _count, value_off = struct.unpack(
                endian + "HHII", data[pos:pos + 12]
            )
        except struct.error:
            break
        pos += 12

        if tag not in want:
            continue
        # 只处理 ASCII(2) 类型
        if dtype != 2 or _count == 0 or _count > 64:
            continue
        # 值长度 <= 4 时内联存放，否则存偏移
        if _count <= 4:
            chunk = data[pos - 12 + 8: pos - 12 + 8 + _count]
        else:
            if value_off + _count > len(data):
                continue
            chunk = data[value_off: value_off + _count]
        dt = _parse_exif_datetime(chunk)
        if dt is not None:
            collected[want[tag]] = dt

    # 下一个 IFD 偏移（IFD0 之后可能还有 IFD1）
    if pos + 4 <= len(data):
        try:
            (next_off,) = struct.unpack(endian + "I", data[pos:pos + 4])
            return next_off
        except struct.error:
            return None
    return None


def date_from_exif(path: str | Path) -> date | None:
    """从 JPEG 的 EXIF 里读拍摄日期。

    Returns:
        拍摄日期；没有 EXIF / 解析失败返回 None。

    优先 `DateTimeOriginal`（拍摄瞬间），其次 `DateTime`（文件修改时间）。
    """
    dt = datetime_from_exif(path)
    return dt.date() if dt is not None else None


def datetime_from_exif(path: str | Path) -> datetime | None:
    """从 JPEG 的 EXIF 里读拍摄**时刻**（含时分秒）。

    加油记录需要精确到分钟的 `fuel_date`，只取日期不够，
    所以把原 `date_from_exif` 的解析核心抽出来复用，不重复实现 EXIF 解析。
    """
    collected = _exif_datetimes(path)
    for key in ("DateTimeOriginal", "DateTimeDigitized", "DateTime"):
        if key in collected:
            return collected[key]
    return None


def _exif_datetimes(path: str | Path) -> dict[str, datetime]:
    """解析 JPEG 的 EXIF，返回 {DateTimeOriginal/DateTimeDigitized/DateTime: 时刻}。

    没有 EXIF / 不是 JPEG / 解析失败时返回空字典（调用方按"没有"处理，不猜测）。
    """
    p = Path(path)
    try:
        if not p.is_file() or p.stat().st_size < 64:
            return {}
        # 只读前 256 KB：EXIF 一定在文件头部，避免整张大图读进内存
        with p.open("rb") as fh:
            head = fh.read(256 * 1024)
    except OSError:
        return {}

    if not head.startswith(b"\xff\xd8"):  # 不是 JPEG
        return {}

    # 扫描 APP1(0xFFE1) 段找 "Exif\0\0"
    pos = 2
    exif_start = None
    while pos + 4 <= len(head):
        if head[pos] != 0xFF:
            break
        marker = head[pos + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        if pos + 4 > len(head):
            break
        try:
            (seglen,) = struct.unpack(">H", head[pos + 2:pos + 4])
        except struct.error:
            return {}
        if seglen < 2:
            return {}
        seg_start = pos + 4
        seg_end = pos + 2 + seglen
        if marker == 0xE1 and head[seg_start:seg_start + 6] == b"Exif\x00\x00":
            exif_start = seg_start + 6
            break
        if marker == 0xDA:  # 到了图像数据，停止
            break
        pos = seg_end

    if exif_start is None or exif_start + 8 > len(head):
        return {}

    tiff = head[exif_start:]
    if tiff[:2] == b"II":
        endian = "<"
    elif tiff[:2] == b"MM":
        endian = ">"
    else:
        return {}

    try:
        (_magic, ifd0_off) = struct.unpack(endian + "HI", tiff[2:8])
    except struct.error:
        return {}

    collected: dict[str, datetime] = {}

    # IFD0：取 DateTime，并记住 Exif 子 IFD 的指针
    exif_ifd_off = None
    if ifd0_off <= 0 or ifd0_off + 2 > len(tiff):
        return {}
    try:
        (count0,) = struct.unpack(endian + "H", tiff[ifd0_off:ifd0_off + 2])
    except struct.error:
        return {}
    pos0 = ifd0_off + 2
    for _ in range(count0):
        if pos0 + 12 > len(tiff):
            break
        try:
            tag, dtype, cnt, voff = struct.unpack(endian + "HHII", tiff[pos0:pos0 + 12])
        except struct.error:
            break
        pos0 += 12
        if tag == _TAG_EXIF_IFD:
            exif_ifd_off = voff
        elif tag == _TAG_DATETIME and dtype == 2 and 0 < cnt <= 64:
            if cnt <= 4:
                chunk = tiff[pos0 - 12 + 8: pos0 - 12 + 8 + cnt]
            else:
                chunk = tiff[voff:voff + cnt] if voff + cnt <= len(tiff) else b""
            dt = _parse_exif_datetime(chunk)
            if dt:
                collected["DateTime"] = dt

    # Exif 子 IFD：取 DateTimeOriginal / DateTimeDigitized
    if exif_ifd_off and exif_ifd_off + 2 <= len(tiff):
        try:
            (count1,) = struct.unpack(endian + "H", tiff[exif_ifd_off:exif_ifd_off + 2])
        except struct.error:
            count1 = 0
        pos1 = exif_ifd_off + 2
        for _ in range(count1):
            if pos1 + 12 > len(tiff):
                break
            try:
                tag, dtype, cnt, voff = struct.unpack(
                    endian + "HHII", tiff[pos1:pos1 + 12]
                )
            except struct.error:
                break
            pos1 += 12
            if tag not in (_TAG_DATETIME_ORIGINAL, _TAG_DATETIME_DIGITIZED):
                continue
            if dtype != 2 or cnt == 0 or cnt > 64:
                continue
            if cnt <= 4:
                chunk = tiff[pos1 - 12 + 8: pos1 - 12 + 8 + cnt]
            else:
                chunk = tiff[voff:voff + cnt] if voff + cnt <= len(tiff) else b""
            dt = _parse_exif_datetime(chunk)
            if dt:
                key = "DateTimeOriginal" if tag == _TAG_DATETIME_ORIGINAL else "DateTimeDigitized"
                collected[key] = dt

    return collected


#: 加油机照片的文件名时间格式（规则 F-07 第 ② 条，只认这一种）：
#:   IMG_20251125_112421.jpg  →  2025-11-25 11:24:21
#: 微信导出的 `mmexport<时间戳>.jpg` **不做特例适配**（用户 2026-11-14 明确），
#: 它的 EXIF 被剥掉、文件名也不合格式 → 按 F-07 第 ③ 条直接不入库、发通知。
_PHOTO_FILENAME_RE = re.compile(r"^(?:IMG|VID)_(\d{8})_(\d{6})$", re.IGNORECASE)


def datetime_from_photo_filename(name: str | None) -> datetime | None:
    """从 `IMG_/VID_YYYYMMDD_HHMMSS` 形式的文件名取拍摄时刻。

    只接受规则 F-07 明确约定的这一种格式；其它（含 mmexport 时间戳）
    一律返回 None，交给上层判定「时间无法确定 → 不入库、发通知」。
    """
    if not name:
        return None
    stem = Path(name).stem.strip()
    found = _PHOTO_FILENAME_RE.match(stem)
    if not found:
        return None
    try:
        return datetime.strptime(found.group(1) + found.group(2), "%Y%m%d%H%M%S")
    except ValueError:
        return None


def infer_photo_datetime(
    *,
    file_path: str | Path | None = None,
    file_name: str | None = None,
) -> tuple[datetime | None, str]:
    """按「EXIF → 文件名」推断照片拍摄时刻（**到秒**）。

    与 `infer_reference_date` 的区别：那个只给日期（用于给充电截图补齐年份），
    这个给完整时刻——加油记录的 `fuel_date` 必须精确到分钟（规则 F-07）。

    Returns:
        (datetime, source)；source ∈ {"exif", "filename", "none"}。
        两条路都取不到时返回 (None, "none")，**绝不退回文件修改时间或当前时间**。
    """
    if file_path:
        dt = datetime_from_exif(file_path)
        if dt is not None:
            return dt, "exif"

    dt = datetime_from_photo_filename(file_name or (str(file_path) if file_path else None))
    if dt is not None:
        return dt, "filename"

    return None, "none"


# ---------------------------------------------------------------------------
# 三级优先级汇总
# ---------------------------------------------------------------------------


def infer_reference_date(
    *,
    file_path: str | Path | None = None,
    file_name: str | None = None,
    order_no: str | None = None,
) -> tuple[date | None, str]:
    """按 **订单号 → EXIF → 文件名** 的顺序推断参考日期。

    用户 2026-11-17：「年份优先看订单号有没有，剩下只来自 EXIF 或文件名。」

    Args:
        file_path: 图片实际路径（读 EXIF 用）。
        file_name: 原始文件名（也从 file_path 取，两者可只给一个）。
        order_no: 充电订单号（OCR 已解析出的）。给了就先试它。

    Returns:
        (date, source)；source ∈ {"order_no", "exif", "filename", "none"}，
        用于日志与告警说明。

    注意：OCR 文本里的完整日期优先级更高，由各解析器自己处理，
    本函数只负责「订单号 / 图片本身能提供什么」。
    """
    name = file_name or (str(file_path) if file_path else None)

    # 1) 订单号（用户 2026-11-17 新增，优先级最高）
    d = date_from_order_no(order_no)
    if d is not None:
        return d, "order_no"

    # 2) EXIF
    if file_path:
        d = date_from_exif(file_path)
        if d is not None:
            return d, "exif"

    # 3) 文件名
    d = date_from_filename(name)
    if d is not None:
        return d, "filename"

    return None, "none"


__all__ = [
    "date_from_filename",
    "date_from_exif",
    "date_from_order_no",
    "datetime_from_exif",
    "datetime_from_photo_filename",
    "infer_photo_datetime",
    "infer_reference_date",
]
