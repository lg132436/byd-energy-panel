"""ds4.1f 审计修复的安全回归：匿名隐私、上传穿越、恢复/改密、AI SSRF 等。"""

from __future__ import annotations

import csv
import hashlib
import io
import tarfile
from pathlib import Path
from urllib.parse import quote

import pytest

from app.models import ImageRecord, MonthlyReport
from app.services import ai_parser, image_link, notify, paddle_installer


def test_public_stats_never_returns_private_note(client, admin_client):
    secret = "ds41f-private-note-should-not-leak"
    assert admin_client.patch("/api/charging/1", json={"note": secret}).status_code == 200
    res = client.get("/api/stats/overview")
    assert res.status_code == 200
    assert secret not in res.text
    for point in res.json()["charts"]["scatter"]["points"]:
        assert "note" not in point


def test_monthly_detail_strips_image_metadata_for_anonymous(client, admin_client, session):
    report = session.get(MonthlyReport, 1)
    report.image_name = "ds41f-secret-report.png"
    report.image_hash = "f" * 64
    session.commit()

    anon = client.get("/api/monthly/1")
    assert anon.status_code == 200
    assert "image_name" not in anon.json() and "image_hash" not in anon.json()
    assert "ds41f-secret-report.png" not in anon.text
    assert admin_client.get("/api/monthly/1").json()["image_name"] == "ds41f-secret-report.png"


def test_public_notifications_hide_content_that_may_contain_pii(client, admin_client, session):
    row = notify.create(
        session,
        category=notify.CATEGORY_INGEST_SUCCESS,
        title="自动入库成功：ds41f-secret-image.png",
        message="充电站 ds41f-secret-station，文件 /data/private/image.png",
        source_type="charging_order",
        source_id=1,
    )
    session.commit()
    nid = row.id

    anon = client.get("/api/notifications", params={"page_size": 500})
    assert anon.status_code == 200
    for token in ("ds41f-secret-image.png", "ds41f-secret-station", "/data/private/"):
        assert token not in anon.text
    assert all(item["id"] != nid for item in anon.json()["items"])
    # 管理员仍需要看到这类运维通知
    admin = admin_client.get(
        "/api/notifications", params={"audience": "all", "include_ocr": True, "page_size": 500}
    )
    assert any(item["id"] == nid for item in admin.json()["items"])


def test_admin_path_is_not_disclosed_anonymously_and_fixed_alias_is_gone(client, admin_client):
    public = client.get("/api/admin/config")
    assert public.status_code == 200
    assert "admin_path" not in public.json() and "url" not in public.json()
    assert client.get("/admin.html").status_code == 404

    private = admin_client.get("/api/admin/config").json()
    assert private["admin_path"] == "admin" and private["url"] == "/admin"
    assert "管理后台" in client.get("/admin").text


def test_upload_filename_is_sanitized_and_cannot_read_database(
    admin_client, session, tmp_path, monkeypatch
):
    from app import config
    from app.services import watch_settings

    watch = tmp_path / "watch"
    watch.mkdir()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(watch_settings, "get_path", lambda db, kind: str(watch))

    png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00"
        b"\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    evil = "../../data/byd-energy-panel.db"
    uploaded = admin_client.post(
        "/api/ocr/images/upload", content=png,
        headers={
            "Content-Type": "image/png",
            "X-File-Name": quote(evil, safe=""),
            "X-Image-Type": "charge",
        },
    )
    assert uploaded.status_code == 200, uploaded.text
    assert ".." not in uploaded.json()["file_name"]
    assert "/" not in uploaded.json()["file_name"]
    image_id = uploaded.json()["image_id"]
    session.expire_all()
    rec = session.get(ImageRecord, image_id)
    assert rec is not None and rec.file_name == uploaded.json()["file_name"]
    assert rec.file_name == Path(rec.file_path).name

    # 即使把它绑定到业务记录，原图接口也只能返回刚上传的图片，而不是数据库。
    bind = admin_client.post("/api/charging/1/image", json={"image_id": image_id})
    assert bind.status_code == 200, bind.text
    got = admin_client.get("/api/charging/1/image/file")
    assert got.status_code == 200
    assert got.content == png
    assert not got.content.startswith(b"SQLite format 3")


def test_restore_requires_current_password_preserves_new_password_and_revokes_tokens(admin_client):
    original = "test-admin-pass-2026"
    newer = "ds41f-new-admin-pass-2026"
    backup = admin_client.post("/api/data/backup")
    assert backup.status_code == 200
    name = backup.json()["name"]

    assert admin_client.post(f"/api/data/restore/{name}").status_code == 403
    assert admin_client.post(
        f"/api/data/restore/{name}", headers={"X-Admin-Password": "wrong-password"}
    ).status_code == 403

    changed = admin_client.put(
        "/api/admin/password", json={"old_password": original, "new_password": newer}
    )
    assert changed.status_code == 200, changed.text
    login = admin_client.post("/api/admin/login", json={"password": newer})
    assert login.status_code == 200
    token_before_restore = login.json()["token"]
    admin_client.headers["X-Admin-Token"] = token_before_restore

    restored = admin_client.post(
        f"/api/data/restore/{name}", headers={"X-Admin-Password": newer}
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["verified"]["integrity"] == "ok"
    # 恢复成功后旧会话被撤销，但不能被旧备份里的旧口令哈希接管。
    status = admin_client.get(
        "/api/admin/status", headers={"X-Admin-Token": token_before_restore}
    )
    assert status.status_code == 200 and status.json()["authenticated"] is False
    assert admin_client.post("/api/admin/login", json={"password": original}).status_code == 401
    assert admin_client.post("/api/admin/login", json={"password": newer}).status_code == 200


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://api.deepseek.com/v1",
        "https://127.0.0.1/v1",
        "https://localhost/v1",
        "https://evil.example/v1",
        "https://api.deepseek.com:8443/v1",
        "https://user:pass@api.deepseek.com/v1",
    ],
)
def test_ai_base_url_policy_rejects_ssrf_targets(admin_client, bad_url):
    res = admin_client.put("/api/ai/config", json={"base_url": bad_url})
    assert res.status_code == 400, (bad_url, res.status_code, res.text)


def test_ai_base_url_policy_accepts_only_allowlisted_https(admin_client, monkeypatch):
    good = admin_client.put("/api/ai/config", json={"base_url": "https://api.deepseek.com/v1/"})
    assert good.status_code == 200, good.text
    assert good.json()["base_url"] == "https://api.deepseek.com/v1"
    monkeypatch.setenv("BYD_AI_ALLOWED_HOSTS", "api.deepseek.com,api.example.com")
    assert ai_parser.validate_base_url("https://api.example.com/v1") == "https://api.example.com/v1"
    with pytest.raises(ValueError):
        ai_parser.validate_base_url("https://api.attacker.example/v1")


def test_body_limit_rejects_oversized_login_before_auth(client):
    body = b'{"password":"' + b"x" * 70_000 + b'"}'
    res = client.post("/api/admin/login", content=body, headers={"Content-Type": "application/json"})
    assert res.status_code == 413
    assert "请求体过大" in res.text


def test_health_and_status_do_not_disclose_internal_details(client):
    health = client.get("/api/health")
    assert "database" not in health.json()
    assert health.json()["database_exists"] is True
    status = client.get("/api/admin/status").json()
    assert "locked_seconds" not in status and "token_ttl" not in status


@pytest.mark.parametrize("path", [
    "/api/charging?date_from=not-a-date",
    "/api/fuel?date_from=not-a-date",
    "/api/notifications?date_from=not-a-date",
    "/api/notifications?date_to=2026-99-99",
])
def test_invalid_dates_are_client_errors_not_500(client, path):
    res = client.get(path)
    assert res.status_code == 422, (path, res.status_code, res.text)


def test_csv_formula_cells_are_prefixed(admin_client):
    assert admin_client.patch("/api/charging/1", json={"note": "=1+1"}).status_code == 200
    res = admin_client.get("/api/charging/export.csv")
    assert res.status_code == 200
    rows = list(csv.reader(io.StringIO(res.content.decode("utf-8-sig"))))
    header = rows[0]
    note_index = header.index("备注")
    id_index = header.index("ID")
    row = next(r for r in rows[1:] if r[id_index] == "1")
    assert row[note_index] == "'=1+1"


def test_model_tar_traversal_is_rejected(tmp_path):
    archive_path = tmp_path / "evil.tar"
    payload = b"not allowed"
    with tarfile.open(archive_path, "w") as tar:
        info = tarfile.TarInfo("top/../../escaped.txt")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))
    destination = tmp_path / "models" / "model"
    assert paddle_installer._install_model(archive_path, destination) is False
    assert not (tmp_path / "escaped.txt").exists()
    assert not (tmp_path / "models" / "escaped.txt").exists()


def test_download_requires_matching_sha256(tmp_path):
    source = tmp_path / "source.bin"
    source.write_bytes(b"ds41f-content")
    good = hashlib.sha256(b"ds41f-content").hexdigest()
    dest = tmp_path / "download.bin"
    assert paddle_installer._fetch(
        source.as_uri(), dest, sha256="0" * 64, expected_size=13, retries=1
    ) is False
    assert not dest.exists()
    assert paddle_installer._fetch(
        source.as_uri(), dest, sha256=good, expected_size=13, retries=1
    ) is True
    assert dest.read_bytes() == b"ds41f-content"

