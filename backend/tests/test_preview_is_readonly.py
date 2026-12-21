"""「试跑（不写库）」必须真的是只读的（2026-11-28 用户质疑）。

背景
====
用户看到 2 条入库通知，问：

    「充电订单解析 · 试跑（不写库）上传的图片会残留 而且自动入库？」

查明的真相：**界面试跑确实是只读的**。那 2 条入库是我写的 NAS 验证脚本
把测试图塞进监控目录、被监控自动扫到造成的。

但既然用户会这样怀疑，就说明「只读」这个承诺**需要被测试钉住** ——
否则哪天有人往 `/preview-image` 里加一句「顺手存一下缓存」，
就又会出现「试跑竟然入库了」的事故。

本文件守住三条：
  1. 试跑接口不写任何业务表
  2. 试跑接口不建 image_records
  3. 试跑不把图片留在文件系统里
"""

from __future__ import annotations

import inspect

import pytest


# ---------------------------------------------------------------------------
# 1. 源码层面：不许出现写库/落盘动作
# ---------------------------------------------------------------------------


def _preview_image_source() -> str:
    """取 `preview_image` 的源码，去掉注释行。"""
    from app.routers import ai

    src = inspect.getsource(ai.preview_image)
    return "\n".join(
        line for line in src.splitlines()
        if not line.strip().startswith("#")
    )


@pytest.mark.parametrize("forbidden,what", [
    ("db.add(", "往数据库加对象"),
    ("db.commit(", "提交事务"),
    ("ImageRecord(", "新建图片台账记录"),
    ("ocr_cache.save(", "写 OCR 缓存"),
    ("ChargingOrder(", "直接建充电订单"),
    ("ingest_image(", "调用入库流程"),
    ("shutil.copy", "复制文件到别处"),
])
def test_preview_image_does_not_write(forbidden, what):
    """试跑接口源码里不能有写库/落盘动作。"""
    code = _preview_image_source()
    assert forbidden not in code, (
        f"`/preview-image` 里出现了 {forbidden}（{what}）—— "
        "试跑必须只读，不能留下任何痕迹"
    )


def test_preview_image_documents_readonly():
    """docstring 要写明「不落盘、不建记录」，防止后来者误加副作用。"""
    from app.routers import ai

    doc = ai.preview_image.__doc__ or ""
    assert "不落盘" in doc or "只读" in doc, (
        "docstring 应明确写着「不落盘 / 只读」，"
        "这是给后来者看的护栏"
    )


# ---------------------------------------------------------------------------
# 2. 行为层面：跑一次，库里什么都没多
# ---------------------------------------------------------------------------


@pytest.fixture()
def snapshot(admin_client, migrated_env):
    """记录调用前后的行数。"""
    from app.database import session_scope
    from app.models import (
        ChargingOrder, ImageRecord, Notification, OcrTextCache,
    )

    def counts():
        with session_scope() as s:
            return {
                "orders": s.query(ChargingOrder).count(),
                "images": s.query(ImageRecord).count(),
                "notifications": s.query(Notification).count(),
                "cache": s.query(OcrTextCache).count(),
            }

    before = counts()
    yield before, counts


#: 一段真实 OCR 文本（不走真 OCR，避免测试依赖模型）
SAMPLE_TEXT = """历史订单详情
充电单号
26070712563854131复制
费用信息
订单总额
20.60元
电费
15.06元
服务费
5.54元
充电信息
07月07日
14:40起
40分钟
15:20止
合计充电电量
24.1290 度 kWh
充电场站
子酉庚丁子未庚乙戌巳充电站
"""


def test_text_preview_writes_nothing(admin_client, snapshot):
    """`/preview`（贴文本试跑）跑完，四张表行数都不变。"""
    before, counts = snapshot

    resp = admin_client.post("/api/ai/preview", json={
        "ocr_text": SAMPLE_TEXT,
        "reference_date": None,
        "force_local": True,
    })
    # 接口本身成功与否不是本测试重点，重点是「没写库」
    assert resp.status_code in (200, 422)

    after = counts()
    assert after == before, (
        f"试跑后行数变了：{before} → {after}。"
        "试跑绝不能写库。"
    )


def test_preview_does_not_create_image_record(admin_client, snapshot):
    """试跑不会往 image_records 里加记录（这是「残留」最可能的来源）。"""
    before, counts = snapshot

    admin_client.post("/api/ai/preview", json={
        "ocr_text": SAMPLE_TEXT,
        "force_local": True,
    })

    after = counts()
    assert after["images"] == before["images"], (
        "试跑不应该产生图片台账记录"
    )


def test_preview_does_not_touch_notifications(admin_client, snapshot):
    """试跑不会产生通知（用户看到的「入库通知」不该来自试跑）。"""
    before, counts = snapshot

    admin_client.post("/api/ai/preview", json={
        "ocr_text": SAMPLE_TEXT,
        "force_local": True,
    })

    after = counts()
    assert after["notifications"] == before["notifications"], (
        "试跑不应该产生通知"
    )


# ---------------------------------------------------------------------------
# 3. 上传图片的试跑也不行（这条最接近用户看到的现象）
# ---------------------------------------------------------------------------


def test_preview_image_writes_nothing(admin_client, snapshot):
    """`/preview-image`（上传图片试跑）同样只读。

    用 1×1 的极简 PNG，避免测试依赖真实截图；
    OCR 可能识别不出内容 → 接口返回 422，但**关键是不能写库**。
    """
    import base64

    before, counts = snapshot

    # 1×1 透明 PNG
    png_b64 = (
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
        "YPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
    )
    resp = admin_client.post("/api/ai/preview-image", json={
        "image_base64": png_b64,
        "file_name": "tiny.png",
        "force_local": True,
    })
    assert resp.status_code in (200, 422, 503), (
        f"不应是意料外的状态码：{resp.status_code} {resp.text[:200]}"
    )

    after = counts()
    assert after == before, (
        f"上传图片试跑后行数变了：{before} → {after}。"
        "试跑必须只读。"
    )
