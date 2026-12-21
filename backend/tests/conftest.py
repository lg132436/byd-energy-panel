"""pytest 公共夹具。

每个测试用独立的临时数据库，避免污染 data/byd_energy.db。

注意：这里不使用 pytest 的 tmp_path / tmpdir，因为它们会把路径规范成
`\\\\?\\D:\\...` 长路径形式并尝试递归删除，而在受限沙箱内该路径形式会被
文件策略拒绝。改用项目内 `.pytest-work/` 下的唯一目录，且不做删除。
"""

from __future__ import annotations

import itertools
import secrets
import sys
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

FIXTURES = Path(__file__).resolve().parent / "fixtures"
#: 测试种子数据（SQL 快照：充电 / 加油 / 月报 / 通知）。
MIGRATED_SEED_SQL = FIXTURES / "migrated_seed.sql"
WORK_ROOT = BACKEND_ROOT.parent / ".pytest-work"

_counter = itertools.count(1)


def make_work_dir(label: str) -> Path:
    """在 .pytest-work 下创建本次测试专用目录（不复用、不删除）。"""
    WORK_ROOT.mkdir(parents=True, exist_ok=True)
    path = WORK_ROOT / f"{next(_counter):03d}-{label}-{secrets.token_hex(4)}"
    path.mkdir()
    return path


@pytest.fixture()
def work_dir():
    return make_work_dir("case")


@pytest.fixture()
def tmp_path():
    """覆盖 pytest 内置的 `tmp_path`，改用项目内 `.pytest-work/` 下的唯一目录。"""
    return make_work_dir("tmp")


@pytest.fixture()
def temp_env(work_dir, monkeypatch):
    """把配置里的全部路径指向临时目录，并重建数据库。"""
    from app import config, database

    data_dir = work_dir / "data"
    data_dir.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", data_dir / "test.db")
    monkeypatch.setattr(config, "BACKUP_DIR", data_dir / "backups")
    monkeypatch.setattr(config, "LOG_DIR", data_dir / "logs")
    database.reset_global_engine()
    database.init_db()
    yield config
    database.reset_global_engine()


@pytest.fixture()
def migrated_env(temp_env):
    """在临时库中灌入测试种子数据，返回 (config, stats)。"""
    import sqlite3
    from types import SimpleNamespace

    sql = MIGRATED_SEED_SQL.read_text(encoding="utf-8")

    # 种子 SQL 使用旧列名 raw_data：灌入前把 ocr_data 临时改名为 raw_data，
    # 灌完后由 init_db() 的列改名逻辑自动迁回 ocr_data。
    conn = sqlite3.connect(temp_env.DB_PATH)
    try:
        for table in ("charging_orders", "fuel_orders", "monthly_reports"):
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            if "ocr_data" in cols and "raw_data" not in cols:
                conn.execute(
                    f"ALTER TABLE {table} RENAME COLUMN ocr_data TO raw_data"
                )
        conn.commit()

        conn.executescript(sql)
        conn.commit()
    finally:
        conn.close()

    # 再执行一次 init_db()，把 raw_data 的数据迁到 ocr_data。
    from app import database

    database.init_db()

    # 统计各表条数与合计，供断言与 API 测试使用
    conn = sqlite3.connect(temp_env.DB_PATH)
    try:
        charge_rows = conn.execute("SELECT COUNT(*) FROM charging_orders").fetchone()[0]
        fuel_rows = conn.execute("SELECT COUNT(*) FROM fuel_orders").fetchone()[0]
        monthly_rows = conn.execute("SELECT COUNT(*) FROM monthly_reports").fetchone()[0]

        charge_amount_sum = conn.execute(
            "SELECT COALESCE(SUM(total_amount),0) FROM charging_orders").fetchone()[0]
        charge_kwh_sum = conn.execute(
            "SELECT COALESCE(SUM(energy_kwh),0) FROM charging_orders").fetchone()[0]

        fuel_amount_sum = conn.execute(
            "SELECT COALESCE(SUM(amount),0) FROM fuel_orders").fetchone()[0]
        fuel_paid_sum = conn.execute(
            "SELECT COALESCE(SUM(paid_amount),0) FROM fuel_orders").fetchone()[0]
        fuel_liters_sum = conn.execute(
            "SELECT COALESCE(SUM(volume_liters),0) FROM fuel_orders").fetchone()[0]

        monthly_km_sum = conn.execute(
            "SELECT COALESCE(SUM(driving_mileage),0) FROM monthly_reports").fetchone()[0]
        monthly_charge_kwh_sum = conn.execute(
            "SELECT COALESCE(SUM(charging_energy_kwh),0) FROM monthly_reports").fetchone()[0]
        monthly_charge_amount_sum = conn.execute(
            "SELECT COALESCE(SUM(charging_amount),0) FROM monthly_reports").fetchone()[0]
        monthly_fuel_amount_sum = conn.execute(
            "SELECT COALESCE(SUM(fuel_amount),0) FROM monthly_reports").fetchone()[0]
        monthly_total_cost_sum = conn.execute(
            "SELECT COALESCE(SUM(total_energy_cost),0) FROM monthly_reports").fetchone()[0]
        monthly_app_ref_sum = conn.execute(
            "SELECT COALESCE(SUM(app_reference_cost),0) FROM monthly_reports").fetchone()[0]
    finally:
        conn.close()

    stats = SimpleNamespace(
        charge_rows=charge_rows,
        fuel_rows=fuel_rows,
        monthly_rows=monthly_rows,
        skipped_rows=0,
        charge_amount_sum=charge_amount_sum,
        charge_kwh_sum=charge_kwh_sum,
        fuel_amount_sum=fuel_amount_sum,
        fuel_paid_sum=fuel_paid_sum,
        fuel_liters_sum=fuel_liters_sum,
        monthly_km_sum=monthly_km_sum,
        monthly_charge_kwh_sum=monthly_charge_kwh_sum,
        monthly_charge_amount_sum=monthly_charge_amount_sum,
        monthly_fuel_amount_sum=monthly_fuel_amount_sum,
        monthly_total_cost_sum=monthly_total_cost_sum,
        monthly_app_ref_sum=monthly_app_ref_sum,
    )
    return temp_env, stats


ADMIN_PASSWORD = "test-admin-pass-2026"


@pytest.fixture()
def admin_password(monkeypatch):
    """测试用数据管理密码：走环境变量，与生产一致。"""
    monkeypatch.setenv("BYD_ADMIN_PASSWORD", ADMIN_PASSWORD)
    from app.services import admin_auth

    admin_auth.reset_for_tests()
    yield ADMIN_PASSWORD
    admin_auth.reset_for_tests()


@pytest.fixture()
def client(migrated_env, admin_password):
    """带完整历史数据的 TestClient（数据管理入口已配置密码）。"""
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def admin_client(client):
    """独立的管理员 TestClient；不把令牌写进用于匿名断言的 client。"""
    response = client.post("/api/admin/login", json={"password": ADMIN_PASSWORD})
    assert response.status_code == 200, response.text
    token = response.json()["token"]
    # client 已进入 lifespan；这里复用其已启动的 app，不再重复 bootstrap 或清空令牌。
    from fastapi.testclient import TestClient

    admin = TestClient(client.app)
    admin.headers.update({"X-Admin-Token": token})
    try:
        yield admin
    finally:
        admin.close()


@pytest.fixture()
def no_admin_client(migrated_env):
    """未配置数据管理密码的 TestClient（用于验证入口被关闭）。"""
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.services import admin_auth

    admin_auth.reset_for_tests()
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def session(temp_env):
    """独立临时库的 SQLAlchemy 会话（每个用例独立，不污染 data/byd_energy.db）。"""
    from app.database import get_session_factory

    factory = get_session_factory()
    s = factory()
    try:
        yield s
    finally:
        s.rollback()
        s.close()


# ---------------------------------------------------------------------------
# pytest 标记注册（2026-12-11）
# ---------------------------------------------------------------------------


def pytest_configure(config):
    """注册自定义 marker。

    为什么需要：
      之前那些「依赖 OCR 引擎 / NAS」的测试是在命令行用 `--ignore`
      **静默排除**掉的，跑完只看到「1426 passed」，
      根本不知道还有 122 个用例从未跑过 —— 问题被藏起来了。

    现在改成显式标记，跑完会显示「N deselected」，看得见有多少没跑：
        pytest tests -q -m "not needs_ocr and not needs_nas"   # 本机（推荐）
        pytest tests -q                                         # 全跑（在容器里）
    """
    config.addinivalue_line(
        "markers",
        "needs_ocr: 依赖真实 OCR 引擎（RapidOCR / PaddleOCR），本机可能不可用",
    )
    config.addinivalue_line(
        "markers",
        "needs_nas: 依赖 NAS 目录或容器环境",
    )
