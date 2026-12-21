"""AI 解析路由的接口测试。

覆盖：
1. 未登录必须 401（配置与试跑都受保护）
2. 配置读写：key 永远不明文返回
3. 试跑接口不写库
4. 流水线说明接口
"""

from __future__ import annotations

import pytest

SAMPLE = """甲辛子巳子巳丙丑申亥停车场充电
充电场站
站
订单编号
2602178105692592
电桩编号
4601343478587871
2026年02月17日
14:36起
50分钟
15:26 止
合计充电电量
21.3311 度 kWh
订单总额
19.15元
电费
13.61元
服务费
5.54元
"""


# ---------------------------------------------------------------------------
# 鉴权
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("method,path", [
    ("get", "/api/ai/config"),
    ("put", "/api/ai/config"),
    ("post", "/api/ai/test"),
    ("post", "/api/ai/preview"),
])
def test_requires_admin(client, method, path):
    """未带令牌必须 401 —— 这些接口都涉及密钥或写配置。"""
    resp = getattr(client, method)(path, json={}) if method != "get" \
        else client.get(path)
    assert resp.status_code == 401


def test_pipeline_doc_is_public(client):
    """流水线说明是纯文档，不需要登录（前端未登录也能画流程图）。"""
    resp = client.get("/api/ai/pipeline")
    assert resp.status_code == 200
    body = resp.json()
    assert [s["key"] for s in body["stages"]] == ["ocr", "parse", "validate", "ingest"]
    assert "switch_note" in body


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------


def test_config_default_is_disabled(admin_client):
    resp = admin_client.get("/api/ai/config")
    assert resp.status_code == 200
    body = resp.json()
    assert body["enabled"] is False
    assert body["has_key"] is False
    assert body["active"] is False


def test_save_and_mask_key(admin_client):
    resp = admin_client.put("/api/ai/config", json={
        "enabled": True,
        "api_key": "sk-abcdefghijklmnop",
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["enabled"] is True
    assert body["has_key"] is True
    assert body["active"] is True
    # 明文绝不能被返回
    assert "sk-abcdefghijklmnop" not in str(body)


def test_reload_keeps_masked(admin_client):
    admin_client.put("/api/ai/config", json={"api_key": "sk-secret-key-123"})
    body = admin_client.get("/api/ai/config").json()
    assert "sk-secret-key-123" not in str(body)
    assert body["api_key_masked"]
    assert "*" in body["api_key_masked"]


def test_enabled_without_key_is_inactive(admin_client):
    """开关开了但没 key → active 必须是 false（界面要能看出来）。"""
    admin_client.put("/api/ai/config", json={"enabled": True, "api_key": ""})
    body = admin_client.get("/api/ai/config").json()
    assert body["enabled"] is True
    assert body["has_key"] is False
    assert body["active"] is False


def test_test_connection_without_key_400(admin_client):
    resp = admin_client.post("/api/ai/test")
    assert resp.status_code == 400
    assert "key" in resp.json()["detail"].lower()


# ---------------------------------------------------------------------------
# 试跑
# ---------------------------------------------------------------------------


def test_preview_runs_locally_and_writes_nothing(admin_client, migrated_env):
    """试跑必须只读：不新增任何业务记录。"""
    from app.database import session_scope
    from app.models import ChargingOrder

    with session_scope() as session:
        before = session.query(ChargingOrder).count()

    resp = admin_client.post("/api/ai/preview", json={
        "ocr_text": SAMPLE,
        "reference_date": "2026-02-17",
        "force_local": True,
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["parser_backend"] == "local"
    assert body["fields"]
    assert "traces" in body
    assert [t["stage"] for t in body["traces"]][:2] == ["ocr", "parse"]

    with session_scope() as session:
        after = session.query(ChargingOrder).count()
    assert after == before, "试跑不该写库"


def test_preview_rejects_empty_text(admin_client):
    """空文本改为 400 并提示「改用上传图片」（比 422 更有指导性）。"""
    resp = admin_client.post("/api/ai/preview", json={"ocr_text": ""})
    assert resp.status_code == 400
    assert "图片" in resp.json()["detail"]


def test_preview_returns_validation_report(admin_client):
    resp = admin_client.post("/api/ai/preview", json={
        "ocr_text": "订单编号\n1234567890\n",   # 缺核心字段
        "force_local": True,
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["validation"] is not None
    assert body["validation"]["passed"] is False
    assert body["outcome"] == "review"


def test_preview_text_mode_requires_text(admin_client):
    """只贴文本的模式：文本为空要明确报错，别静默失败。"""
    resp = admin_client.post("/api/ai/preview", json={"ocr_text": ""})
    assert resp.status_code == 400
    assert "上传图片" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# 图片试跑（主入口）
# ---------------------------------------------------------------------------


@pytest.fixture()
def tiny_png() -> str:
    """一张最小 PNG（1x1 白点）的 base64，用来验证接口链路。

    内容不重要——OCR 会识别不出文字，正好测「识别不出」的分支。
    """
    import base64

    raw = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
        "z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )
    return base64.b64encode(raw).decode()


def test_preview_image_requires_admin(client, tiny_png):
    resp = client.post("/api/ai/preview-image",
                       json={"image_base64": tiny_png})
    assert resp.status_code == 401


def test_preview_image_rejects_bad_base64(admin_client):
    resp = admin_client.post("/api/ai/preview-image",
                             json={"image_base64": "不是 base64 !!!"})
    assert resp.status_code == 400
    assert "base64" in resp.json()["detail"]


def test_preview_image_rejects_empty(admin_client):
    """空内容被 Pydantic 的 min_length 拦下（422），属于参数校验。"""
    resp = admin_client.post("/api/ai/preview-image",
                             json={"image_base64": "   "})
    assert resp.status_code == 422


def test_preview_image_writes_nothing_to_db(admin_client, tiny_png, migrated_env):
    """图片试跑必须完全不写库：不建 image_records，不建订单。"""
    from app.database import session_scope
    from app.models import ChargingOrder, ImageRecord

    with session_scope() as session:
        before_orders = session.query(ChargingOrder).count()
        before_images = session.query(ImageRecord).count()

    # 这张 1x1 图 OCR 不出文字 → 422，但**不能留下任何记录**
    resp = admin_client.post("/api/ai/preview-image",
                             json={"image_base64": tiny_png,
                                   "file_name": "test.png"})
    assert resp.status_code in (422, 200)

    with session_scope() as session:
        assert session.query(ChargingOrder).count() == before_orders
        assert session.query(ImageRecord).count() == before_images, (
            "图片试跑不该创建 image_records 记录"
        )


def test_does_not_need_python_multipart():
    """验证没引入 multipart 依赖（项目惯例：能不引就不引）。

    上传走 JSON + base64，与 routers/ocr.py 的样图上传一致。
    """
    from pathlib import Path

    req = Path(__file__).resolve().parents[2] / "requirements.txt"
    text = req.read_text(encoding="utf-8").lower()
    # 只要没把 multipart 写进依赖就说明传输方式不依赖它
    assert "python-multipart" not in text


# ---------------------------------------------------------------------------
# 月报 OCR 原文接口（用户 2026-11-27）
# ---------------------------------------------------------------------------


def test_monthly_ocr_text_reads_ocr_data_only(admin_client, migrated_env):
    """原文**只**读 `monthly_reports.ocr_data`，不回退读缓存。

    用户 2026-11-27：
        「入库时写入 ocr_data，接口读 monthly_reports.ocr_data
          没有 → 空串 + 说明。不要搞 ocr_text_cache.raw_text 那多余的动作」

    所以这里刻意造一份"缓存里有、ocr_data 里没有"的数据，
    验证接口**不会**去读缓存。
    """
    from app.database import session_scope
    from app.models import MonthlyReport
    from app.services import ocr_cache

    with session_scope() as session:
        report = session.query(MonthlyReport).first()
        assert report is not None, "种子数据里应该有月报"
        report.image_name = "IMG_seed_monthly.jpg"
        report.ocr_data = "2026-06\n总里程697.0kmHEV里程228.0km"
        rid = report.id
        session.commit()

        # 缓存里放一份**不同**的内容，接口不该采用
        ocr_cache.save(
            session, "IMG_seed_monthly.jpg",
            engine="RapidOCR", text="这是缓存里的旧内容，不该被读到",
        )
        session.commit()

    resp = admin_client.get(f"/api/monthly/{rid}/ocr-text")
    assert resp.status_code == 200
    body = resp.json()
    assert body["report_id"] == rid
    assert "总里程" in body["ocr_text"], "应返回 ocr_data 的内容"
    assert "缓存里的旧内容" not in body["ocr_text"], "绝不能读缓存"
    assert body["note"] is None
    # 不再返回 source 字段（用户要求去掉来源标识）
    assert "source" not in body


def test_monthly_ocr_text_empty_without_ocr_data(admin_client, migrated_env):
    """ocr_data 为空 → 空串 + 说明，**不许**回退读缓存。"""
    from app.database import session_scope
    from app.models import MonthlyReport
    from app.services import ocr_cache

    with session_scope() as session:
        report = session.query(MonthlyReport).first()
        report.image_name = "IMG_has_cache_only.jpg"
        report.ocr_data = None
        rid = report.id
        session.commit()

        # 缓存里明明有内容
        ocr_cache.save(
            session, "IMG_has_cache_only.jpg",
            engine="RapidOCR", text="缓存里有内容但接口不该读它",
        )
        session.commit()

    resp = admin_client.get(f"/api/monthly/{rid}/ocr-text")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ocr_text"] == "", "ocr_data 为空就必须返回空串"
    assert body["note"], "要给说明"
    assert "IMG_has_cache_only.jpg" in body["note"], "说明里要提到图片名"
    assert "缓存里有内容" not in body["ocr_text"], "绝不能回退读缓存"


def test_monthly_ocr_text_note_when_missing(admin_client, migrated_env):
    """有图片名但 ocr_data 为空 → 空串 + 可读说明（提到图片名）。"""
    from app.database import session_scope
    from app.models import MonthlyReport

    with session_scope() as session:
        report = session.query(MonthlyReport).first()
        report.image_name = "IMG_no_rawdata.jpg"
        report.ocr_data = None
        rid = report.id
        session.commit()

    resp = admin_client.get(f"/api/monthly/{rid}/ocr-text")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ocr_text"] == ""
    assert body["has_image"] is True
    assert body["note"], "缺原文时要给说明，不能留空让人以为坏了"
    assert "IMG_no_rawdata.jpg" in body["note"]


def test_monthly_ocr_text_note_when_no_image_name(admin_client, migrated_env):
    """连图片名都没有时（手工新增），说明文案要指明这一点。"""
    from app.database import session_scope
    from app.models import MonthlyReport

    with session_scope() as session:
        report = session.query(MonthlyReport).first()
        report.image_name = None
        report.ocr_data = None
        rid = report.id
        session.commit()

    resp = admin_client.get(f"/api/monthly/{rid}/ocr-text")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ocr_text"] == ""
    assert body["has_image"] is False
    assert "手工新增" in (body["note"] or ""), f"实际 note={body['note']!r}"


def test_monthly_ocr_text_404(admin_client):
    resp = admin_client.get("/api/monthly/999999/ocr-text")
    assert resp.status_code == 404


def test_frontend_does_not_double_unwrap_http_response():
    """防回归：axios 拦截器已 `return response.data`，前端不能再解构 `{ data }`。

    这是 2026-11-27 真实踩过的 bug：
        const { data } = await http.get(`/monthly/${id}/ocr-text`);
    → `data` 永远是 undefined → 界面显示「接口没有返回内容」，
      但后端其实返回得好好的（curl 能拿到 527 字）。

    这条测试直接扫源码，防止将来又有人这么写。
    """
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "frontend" / "src"
    if not root.is_dir():
        pytest.skip("前端源码不在仓库里")

    offenders = []
    for path in root.rglob("*.vue"):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for i, line in enumerate(text.splitlines(), 1):
            if "const { data } = await http" in line:
                offenders.append(f"{path.name}:{i}")
    assert not offenders, (
        "不要再解构 `{ data }`：api/index.js 的拦截器已经返回 response.data。\n"
        "问题行：" + ", ".join(offenders)
    )
