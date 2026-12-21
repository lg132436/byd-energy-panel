"""公网发布前的匿名只读边界、安全响应头与登录来源限速回归。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize("category", ["charging", "fuel", "monthly", "transactions"])
def test_exports_are_admin_only(client, category, admin_password):
    response = client.get(f"/api/{category}/export.csv")
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"


def test_valid_admin_token_in_query_does_not_authorize_files(client, admin_client):
    token = admin_client.post("/api/admin/login", json={"password": "test-admin-pass-2026"}).json()["token"]
    # Downloads must use the header. Query-string tokens are rejected, not accepted as fallback.
    assert client.get("/api/charging/export.csv", params={"token": token}).status_code == 401
    assert client.get("/api/charging/1/image/file", params={"token": token}).status_code == 401
    assert client.get("/api/admin/status", params={"token": token}).json()["authenticated"] is False
    assert client.get("/api/charging/export.csv", headers={"X-Admin-Token": token}).status_code == 200
    created = admin_client.post("/api/data/backup").json()
    assert client.get(
        f"/api/data/backups/{created['name']}/download", params={"token": token},
    ).status_code == 401
    with_header = client.get(
        f"/api/data/backups/{created['name']}/download",
        headers={"X-Admin-Token": token},
    )
    assert with_header.status_code == 200


@pytest.mark.parametrize("scope", [
    {"audience": "all"},
    {"include_ocr": "true"},
    {"audience": "front", "include_ocr": "true"},
])
def test_public_notification_scope_cannot_be_widened(client, scope):
    for path in ("/api/notifications", "/api/notifications/categories"):
        assert client.get(path, params=scope).status_code == 401
    # summary 接口不接收 include_ocr；即使传入额外参数也仍只返回前台白名单。
    if scope.get("audience") == "all":
        assert client.get("/api/notifications/summary", params=scope).status_code == 401
    else:
        response = client.get("/api/notifications/summary", params=scope)
        assert response.status_code == 200
        assert set(response.json()["by_category"]) <= {"history_migration", "ingest_success", "soc_corrected", "system"}


def test_notification_detail_is_admin_only(client, admin_client):
    assert client.get("/api/notifications/1").status_code == 401
    assert client.get("/api/notifications/1", headers={"X-Admin-Token": "forged"}).status_code == 401
    assert admin_client.get("/api/notifications/1").status_code == 200
    assert admin_client.get("/api/notifications", params={"audience": "all", "include_ocr": True}).status_code == 200


def test_public_transaction_detail_strips_note_for_charge_and_fuel(admin_client):
    private_note = "private-publish-regression-note"
    ok = admin_client.patch("/api/charging/1", json={"note": private_note})
    assert ok.status_code == 200, ok.text
    ok = admin_client.patch("/api/fuel/1", json={"note": private_note})
    assert ok.status_code == 200, ok.text
    with TestClient(admin_client.app) as public:
        for kind in ("charge", "fuel"):
            anon = public.get(f"/api/transactions/{kind}/1")
            assert anon.status_code == 200
            tx = anon.json()["transaction"]
            assert "note" not in tx
            assert private_note not in anon.text
            admin = admin_client.get(f"/api/transactions/{kind}/1").json()
            assert admin["transaction"]["note"] == private_note


@pytest.mark.parametrize("path", [
    "/api/charging/1/image", "/api/fuel/1/image", "/api/monthly/1/image",
])
def test_public_image_metadata_is_admin_only(client, path):
    assert client.get(path).status_code == 401


def test_production_mode_keeps_docs_and_security_headers(client, admin_password, monkeypatch):
    from app.main import create_app

    monkeypatch.setenv("BYD_ENV", "production")
    admin_auth = __import__("app.services.admin_auth", fromlist=["reset_for_tests"])
    app = TestClient(create_app())
    with app:
        for path in ("/docs", "/docs/", "/redoc", "/openapi.json", "/docs/oauth2-redirect"):
            response = app.get(path)
            assert response.status_code == 404, (path, response.status_code)
            assert response.headers["content-type"].startswith("application/json")
        for path in ("/", "/admin/", "/api/health", "/api/admin/config"):
            response = app.get(path)
            assert response.status_code == 200
            assert response.headers["strict-transport-security"] == "max-age=31536000"
            assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.headers["x-frame-options"] == "DENY"
            assert response.headers["referrer-policy"] == "no-referrer"
            assert "permissions-policy" in response.headers
    # Development defaults still expose local OpenAPI.
    assert client.get("/openapi.json").status_code == 200


def test_login_failure_lockout_is_per_origin_when_proxy_is_trusted(client, admin_password, monkeypatch):
    from app.services import admin_auth

    admin_auth.reset_for_tests()
    monkeypatch.setattr(admin_auth.config, "trust_proxy_headers", lambda: True)
    bad = {"X-Forwarded-For": "198.51.100.10"}
    good = {"X-Forwarded-For": "198.51.100.11"}
    for _ in range(admin_auth.MAX_FAILURES):
        assert client.post("/api/admin/login", json={"password": "wrong"}, headers=bad).status_code == 401
    still_blocked = client.post("/api/admin/login", json={"password": admin_password}, headers=bad)
    assert still_blocked.status_code == 401
    assert "次数过多" in still_blocked.json()["detail"]
    other = client.post("/api/admin/login", json={"password": admin_password}, headers=good)
    assert other.status_code == 200
    # Default trust_proxy_headers=False ignores spoofed source headers.
    monkeypatch.setattr(admin_auth.config, "trust_proxy_headers", lambda: False)
    assert admin_auth.client_key(type("Req", (), {
        "headers": {"x-forwarded-for": "198.51.100.10"},
        "client": type("Peer", (), {"host": "127.0.0.1"})(),
    })()) == admin_auth.client_key(type("Req", (), {
        "headers": {"x-forwarded-for": "203.0.113.99"},
        "client": type("Peer", (), {"host": "127.0.0.1"})(),
    })())


def test_global_bruteforce_guard_is_bounded(client, admin_password, monkeypatch):
    from app.services import admin_auth

    admin_auth.reset_for_tests()
    monkeypatch.setattr(admin_auth.config, "trust_proxy_headers", lambda: True)
    monkeypatch.setattr(admin_auth, "GLOBAL_MAX_FAILURES", 3)
    monkeypatch.setattr(admin_auth, "password_matches", lambda session, password: False)
    for index in range(3):
        result = client.post(
            "/api/admin/login", json={"password": "wrong"},
            headers={"X-Forwarded-For": f"198.51.100.{index}"},
        )
        assert result.status_code == 401
    blocked = client.post(
        "/api/admin/login", json={"password": "wrong"},
        headers={"X-Forwarded-For": "198.51.100.90"},
    )
    assert blocked.status_code == 401
    assert blocked.headers["x-retry-after"] != "0"
    assert admin_auth.locked_seconds_left() > 0
