"""图片日期推断测试（EXIF → 文件名）。

用户 2026-11-14 规则：
> 「石化易电截图只有「11月21日」，没有年份。如果截图 OCR 获取不到年份
>   就按照优先级 EXIF 文件名 获取，不过还没有就说明满足缺少
>   3 条核心数据的条件，走通知。」
"""

import struct
from datetime import date, datetime
from pathlib import Path

import pytest

from app.services.image_dates import (
    date_from_exif,
    date_from_filename,
    infer_reference_date,
)


# ---------------------------------------------------------------------------
# 文件名
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name,expected", [
    # 项目里真实出现过的文件名形态
    ("Screenshot_20251122_000000_com_tencent_mm_AppBrandUI00.jpg", date(2025, 11, 22)),
    ("Screenshot_20251122_000000.jpg", date(2025, 11, 22)),
    ("com.tencent.mm_20251122000000.jpg", date(2025, 11, 22)),
    ("Screenshot_20251225_000000_cn_com_hkgt_gasapp_BrowserActivity.jpg", date(2025, 12, 25)),
    ("IMG_20260401_000000.jpg", date(2026, 4, 1)),
    # 微信导出：13 位毫秒时间戳
    ("mmexport1764221570836.jpg", None),  # 具体日期下面单独断言
])
def test_date_from_filename_known_patterns(name, expected):
    got = date_from_filename(name)
    if expected is not None:
        assert got == expected
    else:
        assert got is not None  # 毫秒时间戳应能解析出某个日期


def test_date_from_filename_unix_ms():
    """mmexport 的 13 位毫秒时间戳。"""
    got = date_from_filename("mmexport1764221570836.jpg")
    assert got is not None
    assert 2025 <= got.year <= 2026


def test_date_from_filename_no_date():
    """没有日期的文件名 → None，不瞎猜。"""
    for name in ("photo.jpg", "image_001.jpg", "abc.png", "", None):
        assert date_from_filename(name) is None


def test_date_from_filename_rejects_invalid_date():
    """20251332 这种非法日期不能被当成日期。"""
    assert date_from_filename("Screenshot_20251332_000000.jpg") is None


def test_date_from_filename_ignores_short_digits():
    """短数字串不算日期。"""
    assert date_from_filename("2025.jpg") is None
    assert date_from_filename("202511.jpg") is None


def test_date_from_filename_with_path():
    """带路径时只看 basename。"""
    got = date_from_filename("/some/dir/Screenshot_20251122_000000.jpg")
    assert got == date(2025, 11, 22)


# ---------------------------------------------------------------------------
# EXIF
# ---------------------------------------------------------------------------

def _build_minimal_jpeg_with_exif(dt_text: str, *, endian: str = "<") -> bytes:
    """构造一个带最小 EXIF（只含 DateTimeOriginal）的 JPEG。

    结构：SOI + APP1(Exif) + EOI
    """
    # TIFF 头
    bo = b"II" if endian == "<" else b"MM"
    tiff_header = bo + struct.pack(endian + "H", 42) + struct.pack(endian + "I", 8)

    # IFD0：1 个条目（Exif 子 IFD 指针）
    ifd0_entries = 1
    ifd0_offset = 8
    exif_ifd_offset = ifd0_offset + 2 + ifd0_entries * 12 + 4  # 8+2+12+4 = 26

    ifd0 = struct.pack(endian + "H", ifd0_entries)
    ifd0 += struct.pack(
        endian + "HHII", 0x8769, 4, 1, exif_ifd_offset
    )
    ifd0 += struct.pack(endian + "I", 0)  # next IFD = 0

    # Exif 子 IFD：1 个条目（DateTimeOriginal），值长 20 字节，需存偏移
    value_bytes = dt_text.encode("ascii") + b"\x00"
    value_len = len(value_bytes)
    exif_entries = 1
    value_offset = exif_ifd_offset + 2 + exif_entries * 12 + 4

    sub_ifd = struct.pack(endian + "H", exif_entries)
    sub_ifd += struct.pack(
        endian + "HHII", 0x9003, 2, value_len, value_offset
    )
    sub_ifd += struct.pack(endian + "I", 0)
    sub_ifd += value_bytes

    tiff = tiff_header + ifd0 + sub_ifd

    # APP1 段
    payload = b"Exif\x00\x00" + tiff
    app1 = b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload

    return b"\xff\xd8" + app1 + b"\xff\xd9"


@pytest.fixture()
def tmp_jpeg(tmp_path):
    def _make(dt_text: str, endian: str = "<") -> Path:
        p = tmp_path / f"exif_{dt_text.replace(':', '').replace(' ', '_')}.jpg"
        p.write_bytes(_build_minimal_jpeg_with_exif(dt_text, endian=endian))
        return p
    return _make


def test_exif_datetime_original_little_endian(tmp_jpeg):
    p = tmp_jpeg("2025:11:21 10:50:03")
    assert date_from_exif(p) == date(2025, 11, 21)


def test_exif_datetime_original_big_endian(tmp_jpeg):
    p = tmp_jpeg("2026:08:24 00:21:11", endian=">")
    assert date_from_exif(p) == date(2026, 8, 24)


def test_exif_missing_file():
    assert date_from_exif("/nonexistent/path.jpg") is None


def test_exif_not_a_jpeg(tmp_path):
    p = tmp_path / "not.jpg"
    p.write_bytes(b"this is not a jpeg at all, just text" * 10)
    assert date_from_exif(p) is None


def test_exif_jpeg_without_exif_segment(tmp_path):
    """普通 JPEG（无 APP1）：返回 None，不报错。"""
    p = tmp_path / "plain.jpg"
    p.write_bytes(b"\xff\xd8" + b"\xff\xfe\x00\x04ab" + b"\xff\xd9")
    assert date_from_exif(p) is None


# ---------------------------------------------------------------------------
# 优先级：EXIF > 文件名
# ---------------------------------------------------------------------------

def test_exif_takes_priority_over_filename(tmp_jpeg):
    """EXIF 有日期时，即使文件名也有日期，也用 EXIF。"""
    p = tmp_jpeg("2025:11:21 10:50:03")
    # 文件名故意写另一个日期
    renamed = p.with_name("Screenshot_20200101_000000.jpg")
    p.rename(renamed)

    got, source = infer_reference_date(file_path=renamed, file_name=renamed.name)
    assert source == "exif"
    assert got == date(2025, 11, 21)   # 用 EXIF，不是文件名


def test_filename_used_when_no_exif(tmp_path):
    p = tmp_path / "Screenshot_20251122_000000.jpg"
    p.write_bytes(b"\xff\xd8\xff\xd9")  # 无 EXIF
    got, source = infer_reference_date(file_path=p, file_name=p.name)
    assert source == "filename"
    assert got == date(2025, 11, 22)


def test_none_when_nothing_available(tmp_path):
    """EXIF 和文件名都没有日期 → (None, 'none')。"""
    p = tmp_path / "photo.jpg"
    p.write_bytes(b"\xff\xd8\xff\xd9")
    got, source = infer_reference_date(file_path=p, file_name=p.name)
    assert got is None
    assert source == "none"


def test_none_when_only_name_given_and_no_date():
    got, source = infer_reference_date(file_name="random_name.jpg")
    assert got is None
    assert source == "none"


# ---------------------------------------------------------------------------
# 与入库流程的集成：石化易电缺年份场景
# ---------------------------------------------------------------------------

SHIHUA_NO_YEAR = """订单编号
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
27.7477度kWh"""


def test_shihua_year_from_filename_enables_ingest(session):
    """真实场景：石化易电截图无年份，但文件名带日期 → 可入库。"""
    from app.models import ChargingOrder, ImageRecord
    from app.services import charging_ingest

    img = ImageRecord(
        file_path="originals/Screenshot_20251121_000001.jpg",
        file_name="Screenshot_20251121_000001.jpg",
        file_hash="h-shihua-1",
        file_size=100,
        image_type="charge",
        source_dir="test",
        status="ocr_done",
    )
    session.add(img)
    session.flush()
    # 2026-11-22：代码改读 ocr_text_cache（键是文件名），测试同步写一份
    from app.services import ocr_cache as _oc
    _rec = session.get(ImageRecord, img.id)
    if _rec is not None:
        _oc.save(session, _rec.file_name, engine="test",
                  text=SHIHUA_NO_YEAR, lines=[{"text": "x", "box": [], "score": 0.9}])
    session.flush()

    res = charging_ingest.ingest_image(session, img.id)
    assert res.status == charging_ingest.WRITTEN
    order = session.get(ChargingOrder, res.record_id)
    assert order.charge_date.date() == date(2025, 11, 21)


def test_shihua_no_year_order_no_decodes_date(session):
    """文件名没日期，但**订单号能解出年份** → 用订单号，正常入库。

    用户 2026-11-17：「年份优先看订单号有没有，剩下只来自 EXIF 或文件名。」

    SHIHUA_NO_YEAR 的订单号 `2511213634903818`：
        前 6 位 `251121` → 25年11月21日 → 与截图里的「11月21日」完全吻合。
    所以这条以前（只认 EXIF/文件名）会被拒绝，现在应当入库。
    """
    from app.models import ChargingOrder, ImageRecord
    from app.services import charging_ingest

    img = ImageRecord(
        file_path="originals/photo.jpg",
        file_name="photo.jpg",
        file_hash="h-shihua-2",
        file_size=100,
        image_type="charge",
        source_dir="test",
        status="ocr_done",
    )
    session.add(img)
    session.flush()
    # 2026-11-22：代码改读 ocr_text_cache（键是文件名），测试同步写一份
    from app.services import ocr_cache as _oc
    _rec = session.get(ImageRecord, img.id)
    if _rec is not None:
        _oc.save(session, _rec.file_name, engine="test",
                  text=SHIHUA_NO_YEAR, lines=[{"text": "x", "box": [], "score": 0.9}])
    session.flush()

    res = charging_ingest.ingest_image(session, img.id)
    assert res.status == charging_ingest.WRITTEN
    order = session.get(ChargingOrder, res.record_id)
    assert order.charge_date.date() == date(2025, 11, 21)
    # 来源标记：订单号
    assert any("order_no" in w for w in res.warnings)


def test_shihua_no_year_no_any_source_rejected_with_hint(session):
    """订单号也解不出、EXIF/文件名也没有 → 拒绝入库，通知里说明无法确定年份。"""
    from app.models import ImageRecord, Notification
    from app.services import charging_ingest

    # 把订单号换成一段解不出合法月日的数字（前 6 位 88-40-19 非法）
    text = SHIHUA_NO_YEAR.replace("2511213634903818", "8840349472965016")

    img = ImageRecord(
        file_path="originals/photo.jpg",
        file_name="photo.jpg",
        file_hash="h-shihua-3",
        file_size=100,
        image_type="charge",
        source_dir="test",
        status="ocr_done",
    )
    session.add(img)
    session.flush()
    # 2026-11-22：代码改读 ocr_text_cache（键是文件名），测试同步写一份
    from app.services import ocr_cache as _oc
    _rec = session.get(ImageRecord, img.id)
    if _rec is not None:
        _oc.save(session, _rec.file_name, engine="test",
                  text=text, lines=[{"text": "x", "box": [], "score": 0.9}])
    session.flush()

    res = charging_ingest.ingest_image(session, img.id)
    assert res.status == charging_ingest.REJECTED_CORE
    assert "charge_date" in res.check["missing_core_keys"]

    notif = session.execute(
        __import__("sqlalchemy").select(Notification).where(
            Notification.category == "charge_ingest_failed"
        )
    ).scalars().first()
    assert notif is not None
    assert "无法确定年份" in notif.message
