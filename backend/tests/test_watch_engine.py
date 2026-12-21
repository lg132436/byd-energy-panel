"""可选识别引擎（PaddleOCR）与分钟制间隔的测试。

覆盖用户 2026-11-15 的四条要求：

| 要求 | 对应测试 |
|---|---|
| 加油机照片识别做成**可选功能，默认不带依赖、不开启** | `test_engine_not_installed_by_default` 等 |
| 在「加油机照片」卡片**控制是否启用** | `test_fuel_cannot_be_enabled_without_engine` |
| 卡片里加**依赖下载**、能看到**是否下载 / 进度多少** | `test_install_progress_shape` 等 |
| 扫描间隔**最低 60 秒、单位分钟、默认 5 分钟** | `test_interval_defaults_to_five_minutes` 等 |

⚠ 这里**不真的下载 460 MB**：网络相关全部打桩，
只验证「计划怎么算、进度怎么报、状态怎么串」这些真正的逻辑。
真实的下载安装由 `.e2e/m3_engine_install_probe.py` 手工验证（不进 CI）。
"""

from pathlib import Path

import pytest

from app.services import paddle_engine, paddle_installer, watch_service


# ---------------------------------------------------------------------------
# 分钟制间隔（Q3）
# ---------------------------------------------------------------------------


def test_interval_defaults_to_five_minutes(session):
    """用户要求：默认 5 分钟。"""
    assert watch_service.get_interval_minutes(session) == 5
    assert watch_service.get_interval(session) == 300


def test_interval_minimum_is_one_minute(session):
    """用户要求：最低 60 秒 —— 分钟制下就是 1 分钟，不能设成 0。"""
    assert watch_service.set_interval_minutes(session, 0) == 1
    assert watch_service.set_interval_minutes(session, -5) == 1
    assert watch_service.get_interval(session) == 60


def test_interval_maximum_is_one_hour(session):
    assert watch_service.set_interval_minutes(session, 999) == 60
    assert watch_service.get_interval(session) == 3600


def test_interval_roundtrip(session):
    assert watch_service.set_interval_minutes(session, 12) == 12
    assert watch_service.get_interval_minutes(session) == 12
    assert watch_service.get_interval(session) == 720


def test_seconds_api_still_works_and_converts(session):
    """内部还有按秒的旧调用：90 秒应存成 2 分钟（四舍五入），而不是 1.5。"""
    returned = watch_service.set_interval(session, 90)
    assert returned == 120
    assert watch_service.get_interval_minutes(session) == 2


def test_interval_range_in_status(session):
    data = watch_service.status(session)
    assert data["interval_minutes"] == 5
    assert data["interval_range"]["unit"] == "minute"
    assert data["interval_range"]["min"] == 1
    assert data["interval_range"]["max"] == 60


# ---------------------------------------------------------------------------
# 引擎可选：默认没装
# ---------------------------------------------------------------------------

def test_engine_not_installed_by_default(temp_env):
    """默认镜像不带 paddle 依赖：必须优雅报告「未安装」而不是崩。"""
    base = temp_env.DATA_DIR
    assert paddle_engine.deps_installed(base) is False
    assert paddle_engine.models_present(base) is False
    assert paddle_engine.ready(base) is False

    info = paddle_engine.engine_info(base)
    assert info["available"] is False
    assert info["deps_installed"] is False
    assert info["models_present"] is False


def test_engine_recognize_returns_none_without_deps(temp_env, work_dir):
    """没装依赖时识别返回 None（调用方据此跳过，不会写脏数据）。"""
    image = work_dir / "x.jpg"
    image.write_bytes(b"\xff\xd8\xff\xd9")
    assert paddle_engine.recognize_path(image, temp_env.DATA_DIR) is None


def test_engine_paths_are_under_data_dir(temp_env):
    """依赖与模型必须落在数据目录里：容器重建不丢、不撑大镜像。"""
    base = temp_env.DATA_DIR
    assert str(base) in str(paddle_engine.deps_dir(base))
    assert str(base) in str(paddle_engine.models_dir(base))
    assert paddle_engine.det_model_dir(base).name == "PP-OCRv6_medium_det"
    assert paddle_engine.rec_model_dir(base).name == "PP-OCRv6_medium_rec"


def test_ascii_stage_dir_is_ascii():
    """paddle C++ 层不支持中文路径，暂存目录必须是纯 ASCII。"""
    stage = paddle_engine.ascii_stage_dir()
    assert stage.is_dir()
    assert not any(ord(ch) > 127 for ch in str(stage)), f"暂存路径含非 ASCII：{stage}"


def test_stage_models_returns_none_when_missing(temp_env):
    assert paddle_engine.stage_models(temp_env.DATA_DIR) is None


# ---------------------------------------------------------------------------
# 引擎选择
# ---------------------------------------------------------------------------

def test_choose_engine_falls_back_to_rapidocr(temp_env):
    """没装 PaddleOCR：加油机照片也只能用通用引擎（结果会差，但有闸门兜着）。"""
    from app.services import image_pipeline

    name, _module = image_pipeline.choose_engine("fuel")
    assert name == "RapidOCR"


def test_choose_engine_ignores_engine_for_non_fuel(temp_env):
    """充电订单 / 月报始终用通用引擎（只有加油机照片需要增强引擎）。"""
    from app.services import image_pipeline

    for image_type in ("charge", "monthly"):
        name, _ = image_pipeline.choose_engine(image_type)
        assert name == "RapidOCR"


# ---------------------------------------------------------------------------
# 未装引擎时禁止启用加油机照片
# ---------------------------------------------------------------------------

@pytest.fixture()
def dirs(temp_env, work_dir):
    from app.database import session_scope

    root = work_dir / "datasource"
    mapping = {}
    for kind in ("charge", "monthly", "fuel"):
        path = root / kind
        path.mkdir(parents=True)
        mapping[kind] = path
    with session_scope() as session:
        for kind, path in mapping.items():
            watch_settings_set_path(session, kind, path)
        watch_settings_global_enabled(session, True)
    watch_service._seen_unstable.clear()
    yield mapping
    watch_service._seen_unstable.clear()


def watch_settings_set_path(session, kind, path):
    from app.services import watch_settings

    watch_settings.set_kind(session, kind, path=str(path), enabled=True)


def watch_settings_global_enabled(session, enabled):
    from app.services import watch_settings

    watch_settings.set_global_enabled(session, enabled)


def test_fuel_cannot_be_enabled_without_engine(admin_client, dirs):
    """引擎没装时启用加油机照片 → 409，并说明为什么要先装。"""
    response = admin_client.put(
        "/api/watch/settings",
        json={"items": [{"kind": "fuel", "enabled": True}]},
    )
    assert response.status_code == 409, response.text
    assert "PaddleOCR" in response.text
    assert "下载依赖" in response.text


def test_charge_and_monthly_can_be_enabled_without_engine(admin_client, dirs):
    """只有加油机照片需要引擎；充电订单与月报不装也能用。"""
    response = admin_client.put(
        "/api/watch/settings",
        json={"items": [
            {"kind": "charge", "enabled": True},
            {"kind": "monthly", "enabled": True},
        ]},
    )
    assert response.status_code == 200, response.text
    by_kind = {item["kind"]: item for item in response.json()["items"]}
    assert by_kind["charge"]["enabled"] is True
    assert by_kind["monthly"]["enabled"] is True


# ---------------------------------------------------------------------------
# 安装进度（Q1 的「能看到是否下载、进度多少」）
# ---------------------------------------------------------------------------

def test_install_status_shape(admin_client, temp_env):
    response = admin_client.get("/api/watch/engine")
    assert response.status_code == 200, response.text
    data = response.json()

    assert data["installed"] is False
    assert data["deps_installed"] is False
    assert data["models_present"] is False
    assert data["engine"]["name"] == "PaddleOCR"
    assert data["engine"]["available"] is False

    progress = data["progress"]
    for key in ("phase", "percent", "running", "message", "bytes_done",
                "bytes_total", "log", "error"):
        assert key in progress, f"进度缺少字段 {key}"
    assert progress["phase"] == "idle"
    assert progress["running"] is False
    assert progress["percent"] == 0

    # 清单要能告诉用户「要下什么、多大」
    assert data["packages"]
    assert data["models"] == ["PP-OCRv6_medium_det", "PP-OCRv6_medium_rec"]


def test_files_present_but_unloadable_is_not_reported_installed(admin_client, temp_env, monkeypatch):
    """依赖文件都在、但引擎加载失败时，`installed` 必须是 False。

    用户 2026-11-18 实际遇到：装完 350 MB 依赖后 `import paddle` 报
    `ImportError: libgomp.so.1`，但界面仍显示「已启用 PaddleOCR」——
    因为原来的 `installed` 只看文件是否存在（`paddle_engine.ready()`）。

    现在 `installed` 表示"真能加载"，另外给 `files_installed` 表示"文件齐了"，
    两者分开，前端才能显示"依赖已下载，但无法加载"。
    """
    from app.services import paddle_engine, paddle_installer  # noqa: F401

    # 文件"都在"
    monkeypatch.setattr(paddle_engine, "deps_installed", lambda base: True)
    monkeypatch.setattr(paddle_engine, "models_present", lambda base: True)
    # 但加载失败（模拟 libgomp 缺失）
    monkeypatch.setattr(
        paddle_engine,
        "engine_info",
        lambda base=None: {
            "name": "PaddleOCR",
            "version": "PP-OCRv6_medium",
            "available": False,
            "deps_installed": True,
            "models_present": True,
            "error": "ImportError: libgomp.so.1: cannot open shared object file",
        },
    )

    response = admin_client.get("/api/watch/engine")
    assert response.status_code == 200
    data = response.json()

    assert data["installed"] is False, "加载失败不该报告为已启用"
    assert data["files_installed"] is True, "文件确实都在"
    assert "libgomp" in data["load_error"], "要把真实原因透出来给前端显示"


def test_verify_import_recognizes_missing_system_library(monkeypatch):
    """`_verify_import` 遇到 libgomp 缺失时，要给"换镜像"的建议而不是"缺 Python 包"。"""
    import subprocess

    from app.services import paddle_installer

    class FakeCompleted:
        returncode = 1
        stdout = ""
        stderr = (
            "  File \"paddle/base/core.py\", line 267, in <module>\n"
            "    from . import libpaddle\n"
            "ImportError: libgomp.so.1: cannot open shared object file: "
            "No such file or directory\n"
        )

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeCompleted())

    result = paddle_installer._verify_import(__import__("pathlib").Path("."), __import__("pathlib").Path("."))

    assert result["ok"] is False
    assert result.get("system_lib") is True, "应识别为系统库缺失"
    assert "libgomp" in result["error"]
    # 关键：不能误导成"缺 Python 依赖，点重试补装"
    assert "libgomp1" in result["error"] or "镜像" in result["error"]


def test_install_state_percent_uses_bytes():
    """进度按字节算：一个 100 MB 的包和一个 1 KB 的包不能各算「一半」。"""
    state = paddle_installer.InstallState(bytes_done=0, bytes_total=1_000_000)
    assert state.percent == 0
    state.bytes_done = 250_000
    assert state.percent == 25
    state.bytes_done = 1_000_000
    assert state.percent == 100
    # 超过总量也别超过 100%
    state.bytes_done = 2_000_000
    assert state.percent == 100
    # 总量未知时不能除零
    empty = paddle_installer.InstallState(bytes_done=10, bytes_total=0)
    assert empty.percent == 0


def test_install_state_log_is_capped():
    state = paddle_installer.InstallState()
    for index in range(500):
        state.add_log(f"line {index}")
    assert len(state.log) <= 200
    assert "line 499" in state.log[-1]


def test_install_state_as_dict_has_speed():
    state = paddle_installer.InstallState(
        phase=paddle_installer.PHASE_DOWNLOADING,
        bytes_done=1024 * 1024,
        bytes_total=10 * 1024 * 1024,
        started_at=0,
        finished_at=None,
    )
    payload = state.as_dict()
    assert payload["running"] is True
    assert payload["percent"] == 10
    assert "bytes_per_second" in payload


# ---------------------------------------------------------------------------
# 依赖清单与解析
# ---------------------------------------------------------------------------

def test_manifest_exists_and_pinned():
    """内置清单必须存在、版本已钉死、且含曾经漏过的关键包。"""
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "app" / "services" / "paddle_manifest.json"
    assert path.is_file(), "缺少 paddle_manifest.json（用 .e2e/m3_gen_manifest_from_log.py 生成）"
    manifest = json.loads(path.read_text(encoding="utf-8"))

    packages = {p["package"].lower().replace("_", "-"): p for p in manifest["packages"]}
    assert len(packages) >= 50, f"清单太小（{len(packages)}），像是解析不完整"

    # 这三个都是"静态手写清单会漏掉、真 import 才发现"的包，必须有
    for must in ("setuptools", "opt-einsum", "safetensors"):
        assert must in packages, f"清单缺少 {must}（paddle 导入时会用到）"
    assert "paddlepaddle" in packages
    assert packages["paddlepaddle"]["version"] == "3.3.1"

    for entry in manifest["packages"]:
        assert entry["version"], f"{entry['package']} 没有钉版本"
    assert manifest.get("model_bytes", 0) > 0


def test_manifest_used_for_resolution(monkeypatch, temp_env):
    """有清单时应走「清单 + 单版本元数据」的快路径，而不是动态递归。"""
    calls = {"manifest": 0, "recursive": 0}

    def fake_manifest():
        calls["manifest"] += 1
        return {"packages": [{"package": "six", "version": "1.17.0", "size": 11050}],
                "model_bytes": 1000}

    def fake_from_manifest(manifest):
        return [{"package": "six==1.17.0", "filename": "six-1.17.0-py2.py3-none-any.whl",
                 "url": "u", "size": 11050}]

    def fake_recursive():
        calls["recursive"] += 1
        return []

    monkeypatch.setattr(paddle_installer, "_load_manifest", fake_manifest)
    monkeypatch.setattr(paddle_installer, "_resolve_from_manifest", fake_from_manifest)
    monkeypatch.setattr(paddle_installer, "_resolve_dependencies", fake_recursive)
    monkeypatch.setattr(paddle_installer, "_head_size", lambda url: 500)

    plan = paddle_installer.resolve_plan(temp_env.DATA_DIR, refresh=True)
    assert calls["manifest"] == 1
    assert calls["recursive"] == 0, "有清单时不该走慢速递归解析"
    assert len(plan["wheels"]) == 1
    assert plan["total_bytes"] == 11050 + 500 * 2


def test_resolution_is_cached(monkeypatch, temp_env):
    """解析结果要落缓存：第二次不再查网络（用户重试时不用再等几分钟）。"""
    monkeypatch.setattr(
        paddle_installer, "_load_manifest",
        lambda: {"packages": [{"package": "six", "version": "1.17.0", "size": 1}],
                 "model_bytes": 1},
    )
    monkeypatch.setattr(
        paddle_installer, "_resolve_from_manifest",
        lambda m: [{"package": "six==1.17.0", "filename": "six.whl", "url": "u", "size": 1}],
    )
    monkeypatch.setattr(paddle_installer, "_head_size", lambda url: 1)

    first = paddle_installer.resolve_plan(temp_env.DATA_DIR, refresh=True)
    assert paddle_installer._cache_path(temp_env.DATA_DIR).is_file()

    # 第二次：把网络相关全部打桩成失败，若还去查就会炸；能返回说明走了缓存
    monkeypatch.setattr(
        paddle_installer, "_resolve_from_manifest",
        lambda m: (_ for _ in ()).throw(AssertionError("不该再解析")),
    )
    second = paddle_installer.resolve_plan(temp_env.DATA_DIR)
    assert second["total_bytes"] == first["total_bytes"]


def test_resolve_plan_reports_incompatible_package(monkeypatch, temp_env):
    """某个依赖找不到兼容 wheel 时要明确标出来，而不是静默跳过。"""
    monkeypatch.setattr(
        paddle_installer, "_load_manifest",
        lambda: {"packages": [{"package": "paddlepaddle", "version": "3.3.1", "size": 1}],
                 "model_bytes": 1},
    )

    def fake_from_manifest(manifest):
        return [{"package": "paddlepaddle==3.3.1", "error": "找不到兼容当前平台的 wheel"}]

    monkeypatch.setattr(paddle_installer, "_resolve_from_manifest", fake_from_manifest)
    monkeypatch.setattr(paddle_installer, "_head_size", lambda url: 1)

    plan = paddle_installer.resolve_plan(temp_env.DATA_DIR, refresh=True)
    errors = [w for w in plan["wheels"] if w.get("error")]
    assert len(errors) == 1
    assert errors[0]["package"].startswith("paddlepaddle")


def test_install_reports_error_when_plan_has_incompatible(monkeypatch, temp_env):
    """有依赖装不了时，install_blocking 必须给出明确错误，而不是假装成功。"""
    monkeypatch.setattr(
        paddle_installer, "_load_manifest",
        lambda: {"packages": [{"package": "paddlex", "version": "3.7.2", "size": 1}],
                 "model_bytes": 1},
    )
    monkeypatch.setattr(
        paddle_installer, "_resolve_from_manifest",
        lambda m: [{"package": "paddlex==3.7.2", "error": "找不到兼容当前平台的 wheel"}],
    )
    monkeypatch.setattr(paddle_installer, "_head_size", lambda url: 1)

    result = paddle_installer.install_blocking(temp_env.DATA_DIR)
    assert result["progress"]["phase"] == paddle_installer.PHASE_ERROR
    assert "paddlex" in result["progress"]["error"]
    assert result["progress"]["running"] is False


def test_install_download_failure_keeps_state(monkeypatch, temp_env):
    """下载失败要留下「可重试」的状态，而不是把已下载的部分扔掉。"""
    monkeypatch.setattr(
        paddle_installer, "_load_manifest",
        lambda: {"packages": [{"package": "six", "version": "1.17.0", "size": 10}],
                 "model_bytes": 1},
    )
    monkeypatch.setattr(
        paddle_installer, "_resolve_from_manifest",
        lambda m: [{"package": "six==1.17.0", "filename": "six.whl", "url": "u", "size": 10}],
    )
    monkeypatch.setattr(paddle_installer, "_head_size", lambda url: 10)
    monkeypatch.setattr(paddle_installer, "_fetch", lambda url, dest, cb=None: False)

    result = paddle_installer.install_blocking(temp_env.DATA_DIR)
    assert result["progress"]["phase"] == paddle_installer.PHASE_ERROR
    assert "下载失败" in result["progress"]["error"]
    # 提示要告诉用户可以重试、已下载部分会保留
    assert "重试" in result["progress"]["error"]


def test_install_async_refuses_when_running(temp_env, monkeypatch):
    """已在安装时再点一次 → 返回 started=False，不启动第二个线程。"""
    paddle_installer.reset_state()
    state = paddle_installer.current_state()
    state.phase = paddle_installer.PHASE_DOWNLOADING
    try:
        result = paddle_installer.install_async(temp_env.DATA_DIR)
        assert result["started"] is False
        assert "在跑" in result["message"] or "任务" in result["message"]
    finally:
        paddle_installer.reset_state()


def test_uninstall_removes_engine_dir(admin_client, temp_env):
    """卸载要真的删掉依赖目录（用户可能只是想腾空间）。"""
    root = paddle_installer.install_root(temp_env.DATA_DIR)
    (root / "site-packages" / "paddle").mkdir(parents=True)
    (root / "site-packages" / "paddle" / "__init__.py").write_text("", encoding="utf-8")

    response = admin_client.post("/api/watch/engine/uninstall")
    assert response.status_code == 200, response.text
    assert response.json()["removed"] is True
    assert not root.exists()


def test_uninstall_when_nothing_installed(admin_client, temp_env):
    response = admin_client.post("/api/watch/engine/uninstall")
    assert response.status_code == 200
    assert response.json()["removed"] is False


def test_cleanup_downloads_frees_space_but_keeps_runtime(temp_env):
    """装好后要能清掉下载缓存（350 MB），但不能动解压后的运行依赖。

    `实测 2026-11-16`：wheels 211 MB + 模型 tar 139 MB 只在安装时用一次，
    留着纯占空间；而 site-packages / models 是运行必需的，绝不能删。
    """
    root = paddle_installer.install_root(temp_env.DATA_DIR)
    wheels = root / "wheels"
    downloads = root / "downloads"
    site = root / "site-packages" / "paddle"
    models = root / "models" / "PP-OCRv6_medium_det"
    for path in (wheels, downloads, site, models):
        path.mkdir(parents=True, exist_ok=True)
    (wheels / "a.whl").write_bytes(b"x" * 1024)
    (downloads / "m.tar").write_bytes(b"y" * 2048)
    (site / "__init__.py").write_text("", encoding="utf-8")
    (models / "inference.json").write_text("{}", encoding="utf-8")

    freed = paddle_installer.cleanup_downloads(temp_env.DATA_DIR)

    assert freed == 3072
    assert not wheels.exists()
    assert not downloads.exists()
    # 运行时依赖必须还在
    assert (site / "__init__.py").is_file()
    assert (models / "inference.json").is_file()


def test_cleanup_downloads_is_safe_when_missing(temp_env):
    """没有下载缓存时不能抛异常（重复点、或从没装过）。"""
    assert paddle_installer.cleanup_downloads(temp_env.DATA_DIR) == 0


# ---------------------------------------------------------------------------
# 平台判定（ARM / x86）：装错架构的 wheel 比装不上更糟
# ---------------------------------------------------------------------------

def test_platform_key_matrix():
    """平台判定矩阵：覆盖群晖/飞牛常见形态（x86 与 ARM）到未知架构。

    用纯函数验证，不打桩 `sys.platform`：
    把 sys.platform 改成 linux 会让 numpy 在 import 时调 `os.uname()` 而崩（实测踩过）。
    """
    cases = [
        # (system, machine) → (平台键, 是否支持)
        (("linux", "x86_64"), ("linux-x86_64", True)),
        (("linux", "aarch64"), ("linux-aarch64", True)),
        (("linux", "arm64"), ("linux-aarch64", True)),     # arm64 与 aarch64 同义
        (("linux", "armv7l"), ("linux-armv7", False)),     # 32 位 ARM 确实没有
        (("win32", "AMD64"), ("win-amd64", True)),
        (("darwin", "arm64"), ("darwin-arm64", True)),
        (("darwin", "x86_64"), ("darwin-x86_64", True)),
        (("linux", "mips"), ("unknown", False)),
    ]
    for (system, machine), (want_key, want_supported) in cases:
        key = paddle_installer.platform_key(system, machine)
        assert key == want_key, f"{system}/{machine} 判定成 {key}，应为 {want_key}"
        meta = paddle_installer.PLATFORM_NOTES[key]
        assert meta["supported"] is want_supported, f"{key} 的支持标记不对"


def test_platform_tags_linux_x86_64():
    """x86_64 Linux：只能拿 x86 的 wheel，绝不能拿 aarch64 的。"""
    tags = paddle_installer.platform_tags("linux", "x86_64")
    assert "manylinux1_x86_64" in tags
    assert not any("aarch64" in t for t in tags), f"x86 机器不该接受 aarch64：{tags}"


def test_platform_tags_never_returns_bare_manylinux():
    """**绝不能返回裸 `manylinux`**（用户 2026-11-18 实际踩到的坑）。

    裸 `manylinux` 会匹配 `manylinux2014_s390x`、`manylinux2014_aarch64`、
    `manylinux_2_28_ppc64le` 等所有架构的 wheel（只要文件名含这个子串）。
    实测后果：NAS（x86_64）的依赖目录里混进 21 个异构 .so，
    `import safetensors` 报
        ImportError: _safetensors_rust.abi3.so: cannot open shared object file
    —— 文件明明在、大小也对，极难排查。
    """
    for arch in ("x86_64", "aarch64", "armv7l", "amd64"):
        tags = paddle_installer.platform_tags("linux", arch)
        assert "manylinux" not in tags, (
            f"{arch} 的标签里出现了裸 'manylinux'，会误选其他架构的 wheel：{tags}"
        )


def test_pick_from_meta_rejects_foreign_arch_wheels():
    """真实回归：给出一堆异构 wheel，必须只选 x86_64 那个。"""
    meta = {
        "urls": [
            {
                "filename": "aiohttp-3.14.5-cp312-cp312-manylinux2014_s390x"
                            ".manylinux_2_17_s390x.manylinux_2_28_s390x.whl",
                "url": "https://example.invalid/aiohttp-s390x.whl",
                "size": 1000,
            },
            {
                "filename": "cffi-2.1.1-cp312-cp312-manylinux2014_aarch64"
                            ".manylinux_2_17_aarch64.whl",
                "url": "https://example.invalid/cffi-aarch64.whl",
                "size": 1000,
            },
            {
                "filename": "charset_normalizer-3.5.2-cp312-cp312-manylinux2014_ppc64le"
                            ".manylinux_2_17_ppc64le.manylinux_2_28_ppc64le.whl",
                "url": "https://example.invalid/cn-ppc64le.whl",
                "size": 1000,
            },
            {
                "filename": "aiohttp-3.14.5-cp312-cp312-manylinux2014_x86_64"
                            ".manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl",
                "url": "https://example.invalid/aiohttp-x86_64.whl",
                "size": 1000,
            },
        ]
    }
    import sys

    if sys.platform != "linux":  # 该函数用真实平台打桩，非 Linux 上跳过断言
        # 直接验证标签逻辑：x86_64 的标签不该匹配 s390x/aarch64/ppc64le 的文件名
        tags = paddle_installer.platform_tags("linux", "x86_64")
        for foreign in ("manylinux2014_s390x", "manylinux2014_aarch64",
                        "manylinux_2_17_ppc64le"):
            assert not any(t in foreign for t in tags if t != "none-any"), (
                f"x86_64 的标签 {tags} 匹配到了异构 wheel 标签 {foreign}"
            )
        return

    picked = paddle_installer._pick_from_meta("aiohttp", meta)
    assert picked is not None
    assert "x86_64" in picked["filename"], (
        f"选错了架构（会装进无法加载的 .so）：{picked['filename']}"
    )


def test_platform_tags_linux_aarch64():
    """ARM Linux（群晖 DS / 飞牛 ARM / 树莓派）：只拿 aarch64，不能拿 x86_64。"""
    tags = paddle_installer.platform_tags("linux", "aarch64")
    # manylinux2014_aarch64 是 PyPI 上 paddlepaddle ARM wheel 的真实标签
    assert "manylinux2014_aarch64" in tags
    assert "manylinux1_x86_64" not in tags, f"ARM 机器不该接受 x86_64：{tags}"
    assert "linux_x86_64" not in tags


def test_platform_tags_arm_aliases():
    """arm64 与 aarch64 是同一件事，不能只认一个。"""
    for alias in ("arm64", "aarch64"):
        tags = paddle_installer.platform_tags("linux", alias)
        assert "manylinux2014_aarch64" in tags, f"{alias} 没被识别成 ARM"


def test_platform_tags_windows_and_mac():
    assert "win_amd64" in paddle_installer.platform_tags("win32", "AMD64")
    mac = paddle_installer.platform_tags("darwin", "arm64")
    assert any("arm64" in t for t in mac), mac


def test_arm_paddle_version_ceiling_below_x86():
    """ARM 的 paddle 上限必须低于 x86（3.2.2 vs 3.3.1），这是 PyPI 的真实情况。"""
    arm = paddle_installer.PLATFORM_NOTES["linux-aarch64"]
    x86 = paddle_installer.PLATFORM_NOTES["linux-x86_64"]
    assert arm["paddle_max"] == "3.2.2"
    assert x86["paddle_max"] == "3.3.1"
    assert "3.2.2" in arm["note"], "界面要靠这句话解释为什么版本不同"


def test_pick_from_meta_rejects_wrong_arch(monkeypatch):
    """模拟 ARM 环境：清单里只有 x86 的 wheel 时不能选中它。"""
    monkeypatch.setattr(
        paddle_installer, "_platform_tags",
        lambda: paddle_installer.platform_tags("linux", "aarch64"),
    )

    meta = {
        "urls": [
            {"filename": "paddlepaddle-3.3.1-cp312-cp312-manylinux1_x86_64.whl",
             "url": "https://x/x86.whl", "size": 100},
            {"filename": "paddlepaddle-3.2.2-cp312-cp312-manylinux2014_aarch64.whl",
             "url": "https://x/arm.whl", "size": 88},
        ]
    }
    picked = paddle_installer._pick_from_meta("paddlepaddle", meta)
    assert picked is not None
    assert "aarch64" in picked["filename"], picked
    assert picked["url"] == "https://x/arm.whl"


def test_pick_latest_for_platform_falls_back_on_arm(monkeypatch):
    """ARM 上清单钉的 3.3.1 没有 aarch64 → 要退到能用的最高版本（3.2.2）。"""
    monkeypatch.setattr(
        paddle_installer, "_platform_tags",
        lambda: paddle_installer.platform_tags("linux", "aarch64"),
    )

    fake_meta = {
        "releases": {
            "3.3.1": [
                {"filename": "paddlepaddle-3.3.1-cp312-cp312-manylinux1_x86_64.whl",
                 "url": "https://x/331-x86.whl", "size": 104},
            ],
            "3.2.2": [
                {"filename": "paddlepaddle-3.2.2-cp312-cp312-manylinux2014_aarch64.whl",
                 "url": "https://x/322-arm.whl", "size": 88},
                {"filename": "paddlepaddle-3.2.2-cp312-cp312-manylinux1_x86_64.whl",
                 "url": "https://x/322-x86.whl", "size": 100},
            ],
        }
    }
    monkeypatch.setattr(paddle_installer, "_read_json", lambda url: fake_meta)

    picked = paddle_installer._pick_latest_for_platform("paddlepaddle")
    assert picked is not None
    assert picked["resolved_version"] == "3.2.2", picked
    assert "aarch64" in picked["filename"]


def test_resolve_from_manifest_records_version_fallback(monkeypatch):
    """清单版本装不了时，结果里要标注降级信息（让用户知道装的是低一档版本）。"""
    monkeypatch.setattr(
        paddle_installer, "_fetch_wheel_metadata",
        lambda name, version: {"urls": [], "info": {}},
    )
    monkeypatch.setattr(
        paddle_installer, "_pick_from_meta", lambda spec, meta: None,
    )
    monkeypatch.setattr(
        paddle_installer, "_pick_latest_for_platform",
        lambda name: {"package": name, "filename": f"{name}-3.2.2-aarch64.whl",
                      "url": "u", "size": 88, "resolved_version": "3.2.2"},
    )

    results = paddle_installer._resolve_from_manifest(
        {"packages": [{"package": "paddlepaddle", "version": "3.3.1", "size": 104}]}
    )
    assert results[0].get("version_fallback") == "3.3.1 → 3.2.2"


# ---------------------------------------------------------------------------
# 平台自动判断（用户 2026-11-16 要求「下载依赖加上自动判断架构」）
# ---------------------------------------------------------------------------

def test_detect_platform_reports_supported_and_version(monkeypatch):
    """平台探测要给出：能不能装、该平台 paddle 最高版本、实际 wheel 标签。"""
    import platform as _platform
    import sys as _sys

    monkeypatch.setattr(_sys, "platform", "linux")
    monkeypatch.setattr(_platform, "machine", lambda: "x86_64")
    info = paddle_installer.detect_platform()
    assert info["key"] == "linux-x86_64"
    assert info["supported"] is True
    assert info["paddle_max_version"] == "3.3.1"
    assert "manylinux1_x86_64" in info["wheel_tags"]
    assert info["python"]  # 形如 3.12


def test_detect_platform_arm_reports_lower_version(monkeypatch):
    """ARM 平台要如实报「最高 3.2.2」，并给出说明。"""
    import platform as _platform
    import sys as _sys

    monkeypatch.setattr(_sys, "platform", "linux")
    monkeypatch.setattr(_platform, "machine", lambda: "aarch64")
    info = paddle_installer.detect_platform()
    assert info["key"] == "linux-aarch64"
    assert info["supported"] is True
    assert info["paddle_max_version"] == "3.2.2"
    assert "3.2.2" in info["note"]
    assert "manylinux2014_aarch64" in info["wheel_tags"]


def test_detect_platform_arm32_unsupported(monkeypatch):
    """32 位 ARM 确实没有 wheel，要明确标成不支持。"""
    import platform as _platform
    import sys as _sys

    monkeypatch.setattr(_sys, "platform", "linux")
    monkeypatch.setattr(_platform, "machine", lambda: "armv7l")
    info = paddle_installer.detect_platform()
    assert info["key"] == "linux-armv7"
    assert info["supported"] is False
    assert info["note"]


def test_status_includes_platform(admin_client, temp_env):
    """状态接口必须带 platform 字段，前端才能显示架构。"""
    response = admin_client.get("/api/watch/engine")
    assert response.status_code == 200, response.text
    data = response.json()
    plat = data["platform"]
    for key in ("key", "label", "machine", "python", "supported", "wheel_tags"):
        assert key in plat, f"platform 缺少 {key}"
    assert isinstance(plat["supported"], bool)


def test_install_refuses_unsupported_platform_before_download(monkeypatch, temp_env):
    """不支持的平台要**一个字节都不下**就报错（不是下完才失败）。"""
    monkeypatch.setattr(
        paddle_installer, "detect_platform",
        lambda: {"key": "linux-armv7", "label": "Linux ARM 32 位",
                 "system": "linux", "machine": "armv7l", "python": "3.12",
                 "paddle_max_version": None, "supported": False,
                 "note": "PyPI 没有 32 位 ARM 的 paddlepaddle",
                 "wheel_tags": ["none-any"]},
    )
    called = {"resolve": False}

    def boom(*args, **kwargs):
        called["resolve"] = True
        raise AssertionError("不支持平台不该走到解析")

    monkeypatch.setattr(paddle_installer, "resolve_plan", boom)

    result = paddle_installer.install_blocking(temp_env.DATA_DIR)
    assert result["progress"]["phase"] == paddle_installer.PHASE_ERROR
    assert "无法安装" in result["progress"]["error"]
    assert "手工录入" in result["progress"]["error"]
    assert called["resolve"] is False, "不支持的平台竟然还去解析依赖了"


def test_install_logs_version_fallback(monkeypatch, temp_env):
    """降级发生时，进度日志里要写清楚（用户能在「下载明细」看到）。"""
    monkeypatch.setattr(
        paddle_installer, "detect_platform",
        lambda: {"key": "linux-aarch64", "label": "Linux ARM64",
                 "system": "linux", "machine": "aarch64", "python": "3.12",
                 "paddle_max_version": "3.2.2", "supported": True, "note": "",
                 "wheel_tags": ["none-any", "manylinux2014_aarch64"]},
    )
    monkeypatch.setattr(
        paddle_installer, "resolve_plan",
        lambda base: {
            "wheels": [{
                "package": "paddlepaddle==3.3.1",
                "filename": "paddlepaddle-3.2.2-cp312-cp312-manylinux2014_aarch64.whl",
                "url": "u", "size": 88, "version_fallback": "3.3.1 → 3.2.2",
            }],
            "models": [],
            "total_bytes": 88,
        },
    )
    monkeypatch.setattr(paddle_installer, "_fetch", lambda url, dest, cb=None: False)

    paddle_installer.reset_state()
    result = paddle_installer.install_blocking(temp_env.DATA_DIR)
    log_text = "\n".join(result["progress"]["log"])
    assert "版本按平台自动调整" in log_text, log_text
    assert "3.3.1 → 3.2.2" in log_text
    assert "aarch64" in log_text


# ---------------------------------------------------------------------------
# 引擎装好之后：加油机照片可以启用
# ---------------------------------------------------------------------------

def _fake_installed(monkeypatch, temp_env):
    """把「引擎已就绪」打桩出来（不真装 460 MB）。"""
    monkeypatch.setattr(paddle_engine, "available", lambda data_dir=None: True)
    monkeypatch.setattr(paddle_engine, "ready", lambda data_dir: True)


def test_fuel_can_be_enabled_once_engine_ready(admin_client, dirs, monkeypatch, temp_env):
    _fake_installed(monkeypatch, temp_env)

    response = admin_client.put(
        "/api/watch/settings",
        json={"items": [{"kind": "fuel", "enabled": True}]},
    )
    assert response.status_code == 200, response.text
    by_kind = {item["kind"]: item for item in response.json()["items"]}
    assert by_kind["fuel"]["enabled"] is True


def test_choose_engine_uses_paddle_for_fuel_when_ready(monkeypatch, temp_env):
    _fake_installed(monkeypatch, temp_env)
    from app.services import image_pipeline

    name, module = image_pipeline.choose_engine("fuel")
    assert name == "PaddleOCR"
    assert module is paddle_engine

    # 充电订单不受影响
    assert image_pipeline.choose_engine("charge")[0] == "RapidOCR"
