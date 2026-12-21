"""数据源目录监控接口测试。

覆盖：
  * 全部接口都要后台登录（未登录 401/403）
  * GET/PUT /settings 的读写与校验
  * 相对路径 / 未知 kind → 422
  * POST /check 只读体检
  * POST /scan 的开关保护与返回结构
 """

import pytest

from app.services import watch_service, watch_settings


@pytest.fixture()
def dirs(temp_env, work_dir):
    """三个真实目录，并预置为「已配置 + 已启用」的默认状态。"""
    from app.database import session_scope

    root = work_dir / "datasource"
    mapping = {}
    for kind in ("charge", "monthly", "fuel"):
        path = root / kind
        path.mkdir(parents=True)
        mapping[kind] = path

    with session_scope() as session:
        for kind, path in mapping.items():
            watch_settings.set_kind(session, kind, path=str(path), enabled=True)
        watch_settings.set_global_enabled(session, True)
    watch_service._seen_unstable.clear()
    yield mapping
    watch_service._seen_unstable.clear()


# ---------------------------------------------------------------------------
# 鉴权
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("method,path", [
    ("get", "/api/watch/status"),
    ("get", "/api/watch/settings"),
    ("put", "/api/watch/settings"),
    ("post", "/api/watch/check"),
    ("post", "/api/watch/scan"),
])
def test_all_endpoints_require_admin(client, method, path):
    response = getattr(client, method)(path, **({"json": {}} if method in ("put", "post") else {}))
    assert response.status_code in (401, 403), f"{method.upper()} {path} 没有鉴权"


def test_browse_endpoint_is_gone(client):
    """`/api/watch/browse` 已删除（路径不可改，挑路径没有意义）。"""
    response = client.get("/api/watch/browse")
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# settings
# ---------------------------------------------------------------------------

def test_get_settings_has_three_items(admin_client, dirs):
    response = admin_client.get("/api/watch/settings")
    assert response.status_code == 200, response.text
    data = response.json()

    assert data["enabled"] is True
    assert [item["kind"] for item in data["items"]] == ["charge", "monthly", "fuel"]
    labels = {item["kind"]: item["label"] for item in data["items"]}
    assert labels == {"charge": "充电订单", "monthly": "APP月报告", "fuel": "加油机照片"}
    # 间隔单位是分钟：用户 2026-11-15 要求「最低 60 秒，单位改成分钟，默认 5 分钟」
    assert data["interval_range"]["min"] == 1
    assert data["interval_minutes"] == 5
    assert data["notes"], "页面需要说明文字"


def test_put_settings_saves_switches_only(admin_client, dirs, session):
    """路径不可改之后，PUT 只能保存开关与间隔。"""
    payload = {
        "enabled": True,
        "interval_minutes": 10,
        "items": [
            {"kind": "fuel", "enabled": False},
            {"kind": "monthly", "enabled": False},
        ],
    }
    response = admin_client.put("/api/watch/settings", json=payload)
    assert response.status_code == 200, response.text
    data = response.json()

    by_kind = {item["kind"]: item for item in data["items"]}
    assert by_kind["fuel"]["enabled"] is False
    assert by_kind["monthly"]["enabled"] is False
    assert data["interval_minutes"] == 10
    assert data["running"] is True


def test_put_settings_rejects_unknown_kind(admin_client, dirs):
    response = admin_client.put(
        "/api/watch/settings",
        json={"items": [{"kind": "video"}]},
    )
    assert response.status_code == 422
    assert "未知的监控类型" in response.text


def test_put_settings_rejects_interval_out_of_range(admin_client, dirs):
    response = admin_client.put("/api/watch/settings", json={"interval_seconds": 1})
    assert response.status_code == 422


def test_put_settings_can_turn_everything_off(admin_client, dirs):
    response = admin_client.put("/api/watch/settings", json={"enabled": False})
    assert response.status_code == 200
    assert response.json()["enabled"] is False
    # 关掉后后台线程不应再跑
    assert watch_service.get_service().running is False




def test_put_settings_rejects_path_field(admin_client, dirs):
    """路径不可改（用户 2026-11-17）：传 path 应被拒绝，而不是静默忽略。

    为什么用 422 而不是忽略：静默忽略会让前端以为改成功了，
    用户改完发现没生效、还找不到原因 —— 必须明确报错。
    """
    response = admin_client.put(
        "/api/watch/settings",
        json={"items": [{"kind": "charge", "path": str(dirs["fuel"])}]},
    )
    assert response.status_code == 422, response.text
    assert "path" in response.text


def test_settings_declare_path_not_editable(admin_client, dirs):
    response = admin_client.get("/api/watch/settings")
    data = response.json()
    assert data["path_editable"] is False
    assert data["path_note"]
    for item in data["items"]:
        assert item["env_var"].startswith("WATCH_")
        assert "host_path" in item


# ---------------------------------------------------------------------------
# check（改为不接收路径，只重查当前挂载）
# ---------------------------------------------------------------------------

def test_check_current_dirs(admin_client, dirs):
    """重新检查当前三个目录（路径来自挂载，不可指定）。"""
    (dirs["fuel"] / "IMG_20251125_112421.jpg").write_bytes(b"\xff\xd8x\xff\xd9")

    response = admin_client.post("/api/watch/check?kind=fuel")
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(data["items"]) == 1
    item = data["items"][0]
    assert item["kind"] == "fuel"
    assert item["image_count"] == 1
    assert item["label"] == "加油机照片"


def test_check_all_kinds(admin_client, dirs):
    response = admin_client.post("/api/watch/check")
    assert response.status_code == 200
    assert len(response.json()["items"]) == 3


def test_check_missing_dir_reports_clearly(admin_client, dirs, session):
    """目录不存在时，报错要指向"检查挂载/环境变量"，而不是让人去填路径。"""
    from app.services import watch_settings

    # 用平台绝对路径（Windows 下 "/tmp/x" 会被判成相对路径，测不到"不存在"分支）
    missing = str((dirs["fuel"].parent / "definitely-not-here").resolve())
    watch_settings.set_kind(session, "fuel", path=missing)
    session.commit()

    response = admin_client.post("/api/watch/check?kind=fuel")
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["ok"] is False
    assert item["exists"] is False
    # 文案要指向"挂载/环境变量/容器内"，而不是旧的"请填写绝对路径"
    assert (
        "WATCH_" in item["error"]
        or "挂载" in item["error"]
        or "容器内" in item["error"]
    ), item["error"]


def test_check_unknown_kind(admin_client):
    response = admin_client.post("/api/watch/check?kind=video")
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# scan
# ---------------------------------------------------------------------------

def test_scan_requires_global_switch(admin_client, dirs):
    admin_client.put("/api/watch/settings", json={"enabled": False})
    response = admin_client.post("/api/watch/scan")
    assert response.status_code == 409
    assert "总开关" in response.text


def test_scan_returns_per_dir_summary(admin_client, dirs):
    admin_client.put(
        "/api/watch/settings",
        json={
            "enabled": True,
            "items": [
                {"kind": "charge", "path": str(dirs["charge"])},
                {"kind": "monthly", "path": str(dirs["monthly"])},
                {"kind": "fuel", "path": str(dirs["fuel"])},
            ],
        },
    )
    # 保存后后台线程会开始轮询，可能正在扫这一轮；
    # 手动「立即扫描」抢不到锁会返回 409 —— 这是设计行为。
    # 测试里先停掉线程，保证手动扫描能拿到锁。
    watch_service.get_service().stop()
    # 刚写进去的文件「还在拷贝」，这一轮不处理 —— 这是设计行为，不是 bug
    (dirs["fuel"] / "IMG_20251125_112421.jpg").write_bytes(b"\xff\xd8x\xff\xd9")

    response = admin_client.post("/api/watch/scan")
    assert response.status_code == 200, response.text
    data = response.json()

    assert data["ok"] is True
    assert len(data["items"]) == 3
    kinds = {item["kind"] for item in data["items"]}
    assert kinds == {"charge", "monthly", "fuel"}
    for item in data["items"]:
        assert item["label"]
        assert "discovered" in item and "processed" in item


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------

def test_status_shape(admin_client, dirs):
    response = admin_client.get("/api/watch/status")
    assert response.status_code == 200, response.text
    data = response.json()

    assert data["enabled"] is True
    assert data["interval_seconds"] >= watch_service.MIN_INTERVAL
    assert len(data["items"]) == 3
    assert "last_outcomes" in data
    for item in data["items"]:
        assert item["ok"] is True
        assert item["image_type"] in ("charge", "monthly", "fuel")










# ---------------------------------------------------------------------------
# 与 OCR 异常管理打通
# ---------------------------------------------------------------------------

def test_fuel_issues_appear_in_ocr_issue_list(admin_client, session):
    """加油机照片的异常要能在「OCR 异常管理」里看到并处理。"""
    from app.models import ImageRecord, Notification

    img = ImageRecord(
        file_path="/tmp/IMG_20251125_112421.jpg",
        file_name="IMG_20251125_112421.jpg",
        file_hash="h-fuel-issue", file_size=1000,
        image_type="fuel", source_dir="/tmp", status="ocr_failed",
    )
    session.add(img)
    session.flush()
    notif = Notification(
        category="fuel_ingest_failed", severity="error",
        title="加油记录入库失败",
        message="加油机照片未能可靠读出「金额 / 油量 / 单价」三项数字，未自动入库。",
        source_type="image_record", source_id=img.id, status="pending",
    )
    session.add(notif)
    session.commit()

    response = admin_client.get("/api/ocr/issues")
    assert response.status_code == 200, response.text
    item = next(
        x for x in response.json()["items"] if x["notification_id"] == notif.id
    )
    assert item["image_type"] == "fuel"
    assert item["has_image"] is True
