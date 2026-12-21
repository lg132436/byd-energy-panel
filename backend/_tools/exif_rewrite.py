"""不重新编码图片，原地把拍摄时间写入 JPEG 的 EXIF。

用户 2026-12-14：
  「把创建时间 修改时间 数字化时间 全改为拍摄时间」

⚠⚠ 为什么不能用 PIL 的 `im.save(exif=...)`：
   实测（310585 字节样本）：
     · 文件从 310585 → 336986 字节（+26KB）
     · **像素最大差 22**（有损重编码）
   等于把用户的原始凭证图重新压了一遍。绝对不行。

✅ 本模块的做法：**只操作 JPEG 的 APP1(EXIF) 段**
   · 解码现有 EXIF → 修改/新增三个时间标签 → 重新编码 EXIF 段
   · 把新的 APP1 段**插入/替换**到文件头
   · **像素数据（SOI 之后的扫描数据）一个字节都不动**

支持的标签：
   0x0132 DateTime             （IFD0）
   0x9003 DateTimeOriginal     （Exif 子 IFD）
   0x9004 DateTimeDigitized    （Exif 子 IFD）

纯 Python 实现，不依赖 piexif（容器里没有）。
"""

from __future__ import annotations

import struct
from datetime import datetime

#: EXIF 标签
TAG_DATETIME = 0x0132
TAG_EXIF_IFD = 0x8769
TAG_DATETIME_ORIGINAL = 0x9003
TAG_DATETIME_DIGITIZED = 0x9004

#: EXIF 时间格式
EXIF_DT_FMT = "%Y:%m:%d %H:%M:%S"

#: ASCII 类型
_TYPE_ASCII = 2
#: LONG 类型（IFD 指针）
_TYPE_LONG = 4


def format_exif_dt(ts: float) -> str:
    """时间戳 → EXIF 时间字符串（本地时间，不含时区）。"""
    return datetime.fromtimestamp(ts).strftime(EXIF_DT_FMT)


# ---------------------------------------------------------------------------
# 读取
# ---------------------------------------------------------------------------


def read_exif_tags(jpeg: bytes) -> dict[str, str | None]:
    """从 JPEG 字节里读出三个时间标签（只读，不解码图像）。"""
    result = {
        "DateTime": None,
        "DateTimeOriginal": None,
        "DateTimeDigitized": None,
    }
    tiff = _extract_app1_tiff(jpeg)
    if tiff is None:
        return result
    try:
        parsed = _parse_tiff(tiff)
    except Exception:
        return result
    result["DateTime"] = parsed.get(TAG_DATETIME)
    result["DateTimeOriginal"] = parsed.get(TAG_DATETIME_ORIGINAL)
    result["DateTimeDigitized"] = parsed.get(TAG_DATETIME_DIGITIZED)
    return result


def _extract_app1_tiff(jpeg: bytes) -> bytes | None:
    """从 JPEG 里抽出 APP1 段中的 TIFF 数据（跳过 'Exif\\0\\0'）。"""
    if not jpeg.startswith(b"\xff\xd8"):
        return None
    pos = 2
    while pos + 4 <= len(jpeg):
        if jpeg[pos] != 0xFF:
            break
        marker = jpeg[pos + 1]
        # 无长度字段的标记
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        if marker == 0xDA:  # 扫描数据开始 → 后面没有 EXIF 了
            break
        seglen = struct.unpack(">H", jpeg[pos + 2 : pos + 4])[0]
        if seglen < 2:
            break
        seg_start = pos + 4
        seg_end = pos + 2 + seglen
        if marker == 0xE1 and jpeg[seg_start : seg_start + 6] == b"Exif\x00\x00":
            return jpeg[seg_start + 6 : seg_end]
        pos = seg_end
    return None


def _parse_tiff(tiff: bytes) -> dict[int, str]:
    """解析 TIFF，返回 {tag: 时间字符串}（只取需要的几个标签）。"""
    if len(tiff) < 8:
        return {}
    if tiff[:2] == b"II":
        endian = "<"
    elif tiff[:2] == b"MM":
        endian = ">"
    else:
        return {}
    (ifd0_off,) = struct.unpack(endian + "I", tiff[4:8])
    out: dict[int, str] = {}
    if ifd0_off <= 0 or ifd0_off + 2 > len(tiff):
        return {}

    exif_ifd_off = None
    (count0,) = struct.unpack(endian + "H", tiff[ifd0_off : ifd0_off + 2])
    pos = ifd0_off + 2
    for _ in range(count0):
        if pos + 12 > len(tiff):
            break
        tag, dtype, cnt, voff = struct.unpack(endian + "HHII", tiff[pos : pos + 12])
        pos += 12
        if tag == TAG_EXIF_IFD:
            exif_ifd_off = voff
        elif tag == TAG_DATETIME and dtype == _TYPE_ASCII:
            v = _read_ascii(tiff, pos, cnt, voff, endian)
            if v is not None:
                out[tag] = v

    if exif_ifd_off and exif_ifd_off + 2 <= len(tiff):
        (count1,) = struct.unpack(endian + "H", tiff[exif_ifd_off : exif_ifd_off + 2])
        pos = exif_ifd_off + 2
        for _ in range(count1):
            if pos + 12 > len(tiff):
                break
            tag, dtype, cnt, voff = struct.unpack(endian + "HHII", tiff[pos : pos + 12])
            pos += 12
            if tag in (TAG_DATETIME_ORIGINAL, TAG_DATETIME_DIGITIZED) and dtype == _TYPE_ASCII:
                v = _read_ascii(tiff, pos, cnt, voff, endian)
                if v is not None:
                    out[tag] = v
    return out


def _read_ascii(tiff: bytes, pos_after_entry: int, cnt: int, voff: int, endian: str) -> str | None:
    """读 ASCII 值。cnt<=4 时内联在 entry 里，否则在 voff 指向的位置。"""
    if cnt == 0 or cnt > 64:
        return None
    if cnt <= 4:
        chunk = tiff[pos_after_entry - 4 : pos_after_entry - 4 + cnt]
    else:
        if voff + cnt > len(tiff):
            return None
        chunk = tiff[voff : voff + cnt]
    return chunk.split(b"\x00")[0].decode("ascii", "ignore").strip() or None


# ---------------------------------------------------------------------------
# 写入（原地，不动像素）
# ---------------------------------------------------------------------------


def rewrite_exif_times(jpeg: bytes, dt_text: str) -> bytes:
    """把三个时间标签都改成 `dt_text`，返回新的 JPEG 字节。

    ⚠ 只替换 APP1(EXIF) 段，SOI 与之后的所有段/扫描数据**原样保留**。
      如果原图没有 EXIF 段，则在 SOI 后插入一个最小的 EXIF 段。

    Args:
        jpeg: 原 JPEG 字节。
        dt_text: EXIF 时间字符串，`"YYYY:MM:DD HH:MM:SS"`。

    Raises:
        ValueError: 不是 JPEG，或 EXIF 结构异常到无法安全重建。
    """
    if not jpeg.startswith(b"\xff\xd8"):
        raise ValueError("不是 JPEG（缺少 SOI）")
    if len(dt_text) != 19:
        raise ValueError(f"时间格式应为 'YYYY:MM:DD HH:MM:SS'，收到 {dt_text!r}")

    payload = dt_text.encode("ascii") + b"\x00"  # 含结尾 \0，长度 20

    old_tiff = _extract_app1_tiff(jpeg)
    if old_tiff is not None:
        try:
            new_tiff = _rebuild_tiff(old_tiff, payload)
        except Exception as exc:  # noqa: BLE001 - 结构太怪就重建一个干净的
            new_tiff = _build_fresh_tiff(payload)
            del exc
    else:
        new_tiff = _build_fresh_tiff(payload)

    new_app1 = b"Exif\x00\x00" + new_tiff
    seglen = len(new_app1) + 2
    if seglen > 0xFFFF:
        raise ValueError("EXIF 段超过 64KB，无法写入")
    app1_segment = b"\xff\xe1" + struct.pack(">H", seglen) + new_app1

    return _splice_app1(jpeg, app1_segment)


def _splice_app1(jpeg: bytes, app1_segment: bytes) -> bytes:
    """把 APP1 段插入/替换到 JPEG 里，其余字节原样保留。

    规则（顺序敏感）：
      · 跳过 SOI
      · 若第一个段是 APP0(JFIF)，保留它，把 APP1 插在它后面
      · 若已有 APP1(Exif)，替换掉
      · 否则插在 SOI（或 APP0）之后
    """
    out = bytearray(jpeg[:2])  # SOI
    pos = 2
    inserted = False

    # 先处理 APP0（JFIF）——它应按规范在 APP1 之前
    if pos + 4 <= len(jpeg) and jpeg[pos] == 0xFF and jpeg[pos + 1] == 0xE0:
        seglen = struct.unpack(">H", jpeg[pos + 2 : pos + 4])[0]
        end = pos + 2 + seglen
        if end <= len(jpeg):
            out += jpeg[pos:end]
            pos = end
            out += app1_segment
            inserted = True

    while pos < len(jpeg):
        if jpeg[pos] != 0xFF:
            # 已经到图像数据，剩下的整块照搬
            out += jpeg[pos:]
            break
        marker = jpeg[pos + 1] if pos + 1 < len(jpeg) else None
        if marker is None:
            out += jpeg[pos:]
            break
        # 无长度字段
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            out += jpeg[pos : pos + 2]
            pos += 2
            continue
        if marker == 0xDA:  # 扫描数据，后面全部原样照搬
            if not inserted:
                out += app1_segment
                inserted = True
            out += jpeg[pos:]
            break
        if pos + 4 > len(jpeg):
            out += jpeg[pos:]
            break
        seglen = struct.unpack(">H", jpeg[pos + 2 : pos + 4])[0]
        end = pos + 2 + seglen
        if end > len(jpeg):
            out += jpeg[pos:]
            break

        is_exif_app1 = (
            marker == 0xE1
            and jpeg[pos + 4 : pos + 10] == b"Exif\x00\x00"
        )
        if is_exif_app1:
            # 替换旧的 EXIF 段
            out += app1_segment
            inserted = True
        else:
            out += jpeg[pos:end]
        pos = end

    if not inserted:
        # 兜底：没有 APP1 也没遇到 SOS（极罕见），插在末尾前的 SOI 后
        out = bytearray(jpeg[:2]) + app1_segment + bytearray(jpeg[2:])
    return bytes(out)


def _build_fresh_tiff(dt_payload: bytes) -> bytes:
    """原图没有 EXIF 时，构造一个最小的 TIFF（只含三个时间标签）。

    结构（little-endian）：
        TIFF header (8)
        IFD0: 2 个 entry  (DateTime + ExifIFD 指针)
        ExifIFD: 2 个 entry (DateTimeOriginal + DateTimeDigitized)
        数据区（三个时间字符串）
    """
    endian = b"II"
    magic = struct.pack("<H", 42)
    ifd0_off = 8

    # IFD0: DateTime(0x0132) + ExifIFD(0x8769)
    n0 = 2
    ifd0_size = 2 + n0 * 12 + 4
    exif_ifd_off = ifd0_off + ifd0_size
    # ExifIFD: 2 个
    n1 = 2
    exif_size = 2 + n1 * 12 + 4
    data_off = exif_ifd_off + exif_size

    # 三个字符串各 20 字节（19 + \0）
    dt_off0 = data_off
    dt_off1 = data_off + len(dt_payload)
    dt_off2 = data_off + 2 * len(dt_payload)

    out = bytearray()
    out += endian + magic + struct.pack("<I", ifd0_off)

    # ---- IFD0 ----
    out += struct.pack("<H", n0)
    out += struct.pack(
        "<HHII",
        TAG_DATETIME, _TYPE_ASCII, len(dt_payload), dt_off0,
    )
    out += struct.pack(
        "<HHII",
        TAG_EXIF_IFD, _TYPE_LONG, 1, exif_ifd_off,
    )
    out += struct.pack("<I", 0)  # next IFD = 0

    # ---- Exif IFD ----
    out += struct.pack("<H", n1)
    out += struct.pack(
        "<HHII",
        TAG_DATETIME_ORIGINAL, _TYPE_ASCII, len(dt_payload), dt_off1,
    )
    out += struct.pack(
        "<HHII",
        TAG_DATETIME_DIGITIZED, _TYPE_ASCII, len(dt_payload), dt_off2,
    )
    out += struct.pack("<I", 0)

    # ---- 数据区 ----
    out += dt_payload * 3
    return bytes(out)


def _rebuild_tiff(old_tiff: bytes, dt_payload: bytes) -> bytes:
    """在**保留原有其它标签**的前提下，改掉三个时间标签。

    做法：
      1. 解析出所有 IFD0 / ExifIFD 的 entry（原样拷贝 tag/type/count/value）
      2. 时间标签的值改成新字符串（放进新数据区）
      3. 重新排版：header → IFD0 → ExifIFD → 数据区

    ⚠ 只支持 JPEG 里最常见的单 IFD + 单 ExifIFD 结构；
      结构异常时调用方会退回 `_build_fresh_tiff`（只写三个时间）。
    """
    if len(old_tiff) < 8:
        raise ValueError("TIFF 太短")
    if old_tiff[:2] == b"II":
        endian = "<"
    elif old_tiff[:2] == b"MM":
        endian = ">"
    else:
        raise ValueError("TIFF 字节序非法")

    (ifd0_off,) = struct.unpack(endian + "I", old_tiff[4:8])
    if ifd0_off + 2 > len(old_tiff):
        raise ValueError("IFD0 偏移越界")

    def read_entries(off: int):
        if off + 2 > len(old_tiff):
            return [], off
        (cnt,) = struct.unpack(endian + "H", old_tiff[off : off + 2])
        entries = []
        pos = off + 2
        for _ in range(cnt):
            if pos + 12 > len(old_tiff):
                break
            tag, dtype, count, voff = struct.unpack(
                endian + "HHII", old_tiff[pos : pos + 12]
            )
            entries.append((tag, dtype, count, voff))
            pos += 12
        next_off = 0
        if pos + 4 <= len(old_tiff):
            (next_off,) = struct.unpack(endian + "I", old_tiff[pos : pos + 4])
        return entries, next_off

    ifd0_entries, _ = read_entries(ifd0_off)

    # 找 ExifIFD 指针
    exif_off = 0
    for tag, _dt, _c, voff in ifd0_entries:
        if tag == TAG_EXIF_IFD:
            exif_off = voff
            break
    exif_entries = []
    if exif_off:
        exif_entries, _ = read_entries(exif_off)

    # ---- 收集要写回的值 ----
    # 非时间标签：原样保留（值长度 <=4 内联；否则重排数据区）
    keep0 = [(t, ty, c, v) for (t, ty, c, v) in ifd0_entries if t != TAG_DATETIME]
    keep1 = [
        (t, ty, c, v)
        for (t, ty, c, v) in exif_entries
        if t not in (TAG_DATETIME_ORIGINAL, TAG_DATETIME_DIGITIZED)
    ]

    # 确保 ExifIFD 指针存在
    has_ptr = any(t == TAG_EXIF_IFD for (t, _ty, _c, _v) in keep0)
    # 时间标签各 20 字节
    n_payload = len(dt_payload)

    n0 = len(keep0) + 1 + (0 if has_ptr else 1)
    n1 = len(keep1) + 2

    ifd0_off_new = 8
    ifd0_size = 2 + n0 * 12 + 4
    exif_off_new = ifd0_off_new + ifd0_size
    exif_size = 2 + n1 * 12 + 4
    data_off = exif_off_new + exif_size

    # 数据区：先收集需要外置的原有值（count*size > 4）
    _sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}
    ext_blobs: list[tuple[int, int, bytes]] = []  # (is_exif, index, blob)
    new_keep0 = []
    for (t, ty, c, v) in keep0:
        size = _sizes.get(ty, 1) * c
        if size <= 4:
            new_keep0.append((t, ty, c, v))
        else:
            blob = old_tiff[v : v + size] if v + size <= len(old_tiff) else b""
            ext_blobs.append((0, len(new_keep0), blob))
            new_keep0.append((t, ty, c, 0))  # 占位，稍后填偏移
    new_keep1 = []
    for (t, ty, c, v) in keep1:
        size = _sizes.get(ty, 1) * c
        if size <= 4:
            new_keep1.append((t, ty, c, v))
        else:
            blob = old_tiff[v : v + size] if v + size <= len(old_tiff) else b""
            ext_blobs.append((1, len(new_keep1), blob))
            new_keep1.append((t, ty, c, 0))

    # 数据区布局
    cursor = data_off
    dt0_off = cursor
    cursor += n_payload
    dt1_off = cursor
    cursor += n_payload
    dt2_off = cursor
    cursor += n_payload
    blob_offsets: dict[tuple[int, int], int] = {}
    for (which, idx, blob) in ext_blobs:
        blob_offsets[(which, idx)] = cursor
        cursor += len(blob)

    out = bytearray()
    out += old_tiff[:2] + struct.pack(endian + "H", 42) + struct.pack(
        endian + "I", ifd0_off_new
    )

    # ---- IFD0 ----
    out += struct.pack(endian + "H", n0)
    out += struct.pack(endian + "HHII", TAG_DATETIME, _TYPE_ASCII, n_payload, dt0_off)
    for i, (t, ty, c, v) in enumerate(new_keep0):
        if t == TAG_EXIF_IFD:
            v = exif_off_new
        elif v == 0 and (0, i) in blob_offsets:
            v = blob_offsets[(0, i)]
        out += struct.pack(endian + "HHII", t, ty, c, v)
    if not has_ptr:
        out += struct.pack(
            endian + "HHII", TAG_EXIF_IFD, _TYPE_LONG, 1, exif_off_new
        )
    out += struct.pack(endian + "I", 0)

    # ---- Exif IFD ----
    out += struct.pack(endian + "H", n1)
    out += struct.pack(
        endian + "HHII", TAG_DATETIME_ORIGINAL, _TYPE_ASCII, n_payload, dt1_off
    )
    out += struct.pack(
        endian + "HHII", TAG_DATETIME_DIGITIZED, _TYPE_ASCII, n_payload, dt2_off
    )
    for i, (t, ty, c, v) in enumerate(new_keep1):
        if v == 0 and (1, i) in blob_offsets:
            v = blob_offsets[(1, i)]
        out += struct.pack(endian + "HHII", t, ty, c, v)
    out += struct.pack(endian + "I", 0)

    # ---- 数据区 ----
    out += dt_payload * 3
    for (_which, _idx, blob) in ext_blobs:
        out += blob

    return bytes(out)


__all__ = [
    "EXIF_DT_FMT",
    "format_exif_dt",
    "read_exif_tags",
    "rewrite_exif_times",
]
