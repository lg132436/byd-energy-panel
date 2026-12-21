"""上传图片落到监控目录、用原文件名（用户 2026-11-22）。

用户要求：
    「把手动上传的也放到监控目录。方便管理 用原文件名保存。」

设计要点（都在本文件里守住）：
  1. 优先写进监控目录，用**原文件名**（保留中文）；
  2. 同名同内容 → 复用，不重复落盘；
  3. 同名不同内容 → 加 `-1`/`-2` 后缀，**绝不覆盖**用户已有的同名图；
  4. 监控目录不可写 → 自动回落到 `data/ocr-images/originals/`（SHA256 命名）；
  5. 文件名做安全清洗（去路径分隔符），不能写到目录之外。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app import config
from app.services import image_store


def _jpeg(tag: bytes) -> bytes:
    """造一张确定性的最小 JPEG（只要字节不同，SHA256 就不同）。"""
    return b"\xff\xd8\xff\xe0" + tag * 300 + b"\xff\xd9"


@pytest.fixture()
def dirs(tmp_path, monkeypatch):
    """准备「数据目录 + 监控目录」。"""
    data = tmp_path / "data"
    watch = tmp_path / "watch"
    data.mkdir()
    watch.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", data)
    return data, watch


# ---------------------------------------------------------------------------
# 原名保存
# ---------------------------------------------------------------------------


def test_saves_to_watch_dir_with_original_name(dirs):
    """★ 写进监控目录，文件名为原文件名（中文保留）。"""
    data, watch = dirs
    raw = _jpeg(b"A")

    _h, path, _suffix = image_store.save_original(
        raw, "image/jpeg", name="测试截图_20261122.jpg",
        image_type="charge", watch_dir=watch,
    )

    p = Path(path)
    assert p.parent == watch, f"应写进监控目录，实际 {p.parent}"
    assert p.name == "测试截图_20261122.jpg"
    assert p.is_file()
    assert p.read_bytes() == raw


def test_returns_absolute_path_when_in_watch_dir(dirs):
    """监控目录里的文件返回绝对路径（便于界面直接定位）。"""
    _data, watch = dirs
    _h, path, _ = image_store.save_original(
        _jpeg(b"B"), "image/jpeg", name="abs.jpg",
        image_type="charge", watch_dir=watch,
    )
    assert Path(path).is_absolute()


# ---------------------------------------------------------------------------
# 同名处理
# ---------------------------------------------------------------------------


def test_same_name_same_content_reuses(dirs):
    """同名同内容 → 复用同一个文件，不重复落盘。"""
    _data, watch = dirs
    raw = _jpeg(b"C")

    h1, p1, _ = image_store.save_original(
        raw, "image/jpeg", name="dup.jpg", image_type="charge", watch_dir=watch)
    h2, p2, _ = image_store.save_original(
        raw, "image/jpeg", name="dup.jpg", image_type="charge", watch_dir=watch)

    assert h1 == h2
    assert p1 == p2
    assert len(list(watch.glob("*.jpg"))) == 1


def test_same_name_different_content_adds_suffix(dirs):
    """★ 同名不同内容 → 加 -1 后缀，不覆盖原文件。"""
    _data, watch = dirs
    a = _jpeg(b"D")
    b = _jpeg(b"E")

    ha, pa, _ = image_store.save_original(
        a, "image/jpeg", name="same.jpg", image_type="charge", watch_dir=watch)
    hb, pb, _ = image_store.save_original(
        b, "image/jpeg", name="same.jpg", image_type="charge", watch_dir=watch)

    assert ha != hb
    assert Path(pa).name == "same.jpg"
    assert Path(pb).name == "same-1.jpg"
    # 原文件没被覆盖
    assert Path(pa).read_bytes() == a
    assert Path(pb).read_bytes() == b


def test_third_same_name_gets_dash_2(dirs):
    """第三次同名 → -2。"""
    _data, watch = dirs
    names = []
    for tag in (b"F", b"G", b"H"):
        _h, p, _ = image_store.save_original(
            _jpeg(tag), "image/jpeg", name="x.jpg",
            image_type="charge", watch_dir=watch)
        names.append(Path(p).name)
    assert names == ["x.jpg", "x-1.jpg", "x-2.jpg"]


# ---------------------------------------------------------------------------
# 回落
# ---------------------------------------------------------------------------


def test_falls_back_when_watch_dir_unwritable(dirs, tmp_path):
    """★ 监控目录不可写 → 回落到 originals（SHA256 命名），上传不报错。"""
    data, _watch = dirs
    blocker = tmp_path / "iam_a_file"
    blocker.write_bytes(b"x")
    unwritable = blocker / "sub"     # 父级是文件 → mkdir 必失败

    raw = _jpeg(b"I")
    h, path, _ = image_store.save_original(
        raw, "image/jpeg", name="fallback.jpg",
        image_type="charge", watch_dir=unwritable,
    )

    p = Path(path)
    assert not p.is_absolute(), "回落时是相对 DATA_DIR 的路径"
    assert p.stem == h, "回落时用 SHA256 命名"
    assert (data / p).is_file()


def test_no_watch_dir_uses_legacy_dir(dirs):
    """不传 watch_dir → 走旧逻辑（originals + SHA256）。"""
    data, _watch = dirs
    h, path, _ = image_store.save_original(_jpeg(b"J"), "image/jpeg")
    p = Path(path)
    assert not p.is_absolute()
    assert p.stem == h
    assert (data / p).is_file()


# ---------------------------------------------------------------------------
# 安全
# ---------------------------------------------------------------------------


def test_filename_cannot_escape_directory(dirs):
    """★ 文件名里的路径分隔符必须被剥掉，不能写到监控目录之外。"""
    _data, watch = dirs
    _h, path, _ = image_store.save_original(
        _jpeg(b"K"), "image/jpeg", name="../../evil.jpg",
        image_type="charge", watch_dir=watch,
    )
    p = Path(path)
    assert p.parent == watch, f"文件跑出监控目录了: {p}"
    assert ".." not in p.name


def test_unsupported_content_type_raises(dirs):
    """非 JPEG/PNG/WebP → ValueError。"""
    _data, watch = dirs
    with pytest.raises(ValueError):
        image_store.save_original(
            b"gif", "image/gif", name="a.gif",
            image_type="charge", watch_dir=watch)


def test_suffix_appended_when_missing(dirs):
    """原文件名没有扩展名 → 按 MIME 补上。"""
    _data, watch = dirs
    _h, path, _ = image_store.save_original(
        _jpeg(b"L"), "image/jpeg", name="无扩展名",
        image_type="charge", watch_dir=watch,
    )
    assert Path(path).name == "无扩展名.jpg"


# ---------------------------------------------------------------------------
# 上传不改图片修改时间（用户 2026-12-14）
#
# 用户原话：
#   「修改 编辑订单 新增充电记录 等所有后台图片上传逻辑。上传后不要动图片
#     修改时间（根本没有修改图片，只是从其他位置移动到NAS），比如
#     Screenshot_20251214_000000_... 上传过去时间全变了，
#     本来各种时间全都是 2025/12/14 13:57:00」
# ---------------------------------------------------------------------------


def test_mtime_is_preserved_in_watch_dir(dirs):
    """★ 传入 mtime → 落盘后文件的修改时间就是它，不是写入时刻。"""
    _data, watch = dirs
    want = 1765688220.0  # 2025-12-14 13:57:00 +08:00

    _h, path, _ = image_store.save_original(
        _jpeg(b"M"), "image/jpeg", name="Screenshot_20251214_000000.jpg",
        image_type="charge", watch_dir=watch, mtime=want,
    )

    got = Path(path).stat().st_mtime
    assert abs(got - want) < 1.0, f"mtime 应≈{want}，实际 {got}"


def test_mtime_is_preserved_in_fallback_dir(dirs):
    """回落路径（originals/）同样还原 mtime。"""
    data, _watch = dirs
    want = 1765688220.0

    _h, path, _ = image_store.save_original(
        _jpeg(b"N"), "image/jpeg", name="x.jpg", mtime=want
    )

    p = Path(path)
    assert not p.is_absolute()
    assert abs((data / p).stat().st_mtime - want) < 1.0


def test_mtime_none_keeps_write_time(dirs):
    """不传 mtime（老调用方）→ 保持写入时刻，不报错。"""
    import time as _time

    _data, watch = dirs
    before = _time.time()
    _h, path, _ = image_store.save_original(
        _jpeg(b"O"), "image/jpeg", name="nomtime.jpg",
        image_type="charge", watch_dir=watch,
    )
    assert Path(path).stat().st_mtime >= before - 5


def test_mtime_rejects_bogus_values(dirs):
    """非法 mtime（≤0 / 非数字 / 未来）→ 忽略，保持写入时刻。"""
    import time as _time

    _data, watch = dirs
    now = _time.time()

    for bogus in (0, -1, None, "abc"):
        _h, path, _ = image_store.save_original(
            _jpeg(b"P"), "image/jpeg", name=f"bogus-{bogus}.jpg",
            image_type="charge", watch_dir=watch, mtime=bogus,
        )
        got = Path(path).stat().st_mtime
        assert got > now - 10, f"mtime={bogus!r} 不该被写进文件系统，实际 {got}"

    # 未来时间也不写（避免文件时间穿越到 2099）
    _h, path, _ = image_store.save_original(
        _jpeg(b"Q"), "image/jpeg", name="future.jpg",
        image_type="charge", watch_dir=watch, mtime=now + 86400 * 365,
    )
    assert Path(path).stat().st_mtime < now + 3600


def test_api_upload_passes_mtime_header(admin_client, tmp_path, monkeypatch):
    """★ HTTP 上传：`x-file-mtime`（毫秒）要传到落盘文件的 mtime。

    这是用户报的场景：后台编辑订单 / 新增充电记录 上传图片。
    """
    from app import config as cfg
    from app.services import image_store as store
    from app.services import watch_settings

    # 把监控目录指到临时目录，避免污染真实数据
    watch = tmp_path / "watch"
    watch.mkdir()
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(cfg, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(
        watch_settings, "get_path", lambda db, kind: str(watch)
    )

    png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00"
        b"\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    want_s = 1765688220.0
    r = admin_client.post(
        "/api/ocr/images/upload", content=png,
        headers={
            "Content-Type": "image/png",
            "x-file-name": "Screenshot_20251214_000000.png",
            "x-image-type": "charge",
            # 前端传的是毫秒时间戳
            "x-file-mtime": str(int(want_s * 1000)),
        },
    )
    assert r.status_code == 200, r.text

    name = r.json()["file_name"]
    path = watch / name
    assert path.is_file(), f"没落到监控目录: {list(watch.glob('*'))}"
    assert abs(path.stat().st_mtime - want_s) < 1.0, (
        f"HTTP 上传后 mtime 应≈{want_s}，实际 {path.stat().st_mtime}"
    )
