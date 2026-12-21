"""系统设置「检查更新」服务：GitHub latest release 与当前 APP_VERSION 比较。"""

from __future__ import annotations

import json

from app.services import update_check


class _Response:
    def __init__(self, payload):
        self._data = json.dumps(payload).encode()
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True
        return False

    def read(self):
        return self._data


def test_update_check_unconfigured_when_repo_env_missing(monkeypatch):
    monkeypatch.delenv("BYD_UPDATE_REPO", raising=False)
    result = update_check.check_for_update()
    assert result["configured"] is False
    assert result["status"] == "unconfigured"
    assert result["current_version"] == "2.1"
    assert result["has_update"] is False


def test_update_check_detects_newer_github_release(monkeypatch):
    monkeypatch.setenv("BYD_UPDATE_REPO", "owner/repo")
    seen = {}

    def fake_urlopen(req, timeout=8):
        seen["url"] = req.full_url
        return _Response({
            "tag_name": "v2.2.0",
            "name": "2.2.0",
            "html_url": "https://github.com/owner/repo/releases/tag/v2.2.0",
            "published_at": "2026-12-30T10:00:00Z",
        })

    monkeypatch.setattr(update_check.urllib.request, "urlopen", fake_urlopen)
    result = update_check.check_for_update()
    assert seen["url"] == "https://api.github.com/repos/owner/repo/releases/latest"
    assert result["ok"] is True
    assert result["status"] == "update_available"
    assert result["latest_version"] == "2.2.0"
    assert result["has_update"] is True
    assert result["release_url"].endswith("/v2.2.0")


def test_update_check_same_or_older_release_is_up_to_date(monkeypatch):
    monkeypatch.setenv("BYD_UPDATE_REPO", "owner/repo")
    for tag in ("2.1", "v2.1.0", "2.0.9", "1.9.9"):
        monkeypatch.setattr(
            update_check.urllib.request,
            "urlopen",
            lambda req, timeout=8, tag=tag: _Response({"tag_name": tag, "html_url": "u"}),
        )
        result = update_check.check_for_update()
        assert result["status"] == "up_to_date", tag
        assert result["has_update"] is False, tag


def test_update_check_reports_no_release_on_404(monkeypatch):
    import urllib.error

    monkeypatch.setenv("BYD_UPDATE_REPO", "owner/repo")

    def fake_urlopen(req, timeout=8):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)

    monkeypatch.setattr(update_check.urllib.request, "urlopen", fake_urlopen)
    result = update_check.check_for_update()
    assert result["ok"] is True
    assert result["status"] == "no_release"
    assert result["latest_version"] is None
    assert result["has_update"] is False
