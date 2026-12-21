"""公开仓库安装文档 / Compose：默认拉 GHCR 镜像，源码构建走 build 叠加文件。"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_default_compose_pulls_official_ghcr_image_without_build():
    compose = _read("docker-compose.yml")
    assert "image: ghcr.io/lg132436/byd-energy-panel:latest" in compose
    assert "pull_policy: missing" in compose
    # 默认给普通用户：不能带 build:，否则 docker compose up 可能本地构建而不是拉镜像
    assert "\n    build:" not in compose
    assert "container_name: byd-energy-panel" in compose
    assert "${WEB_PORT:-25678}:8000" in compose


def test_source_build_is_a_separate_override_file():
    build = _read("docker-compose.build.yml")
    assert "build:" in build
    assert "context: ." in build
    assert "dockerfile: Dockerfile" in build
    assert "image: byd-energy-panel:2.1" in build


def test_readme_install_uses_pull_and_keeps_build_for_developers():
    readme = _read("README.md")
    assert "docker compose pull" in readme
    assert "docker compose up -d" in readme
    assert "mkdir -p byd-energy-panel/data" in readme
    assert "Bind mount failed" in readme
    assert "ghcr.io/lg132436/byd-energy-panel:latest" in readme
    assert "docker-compose.build.yml" in readme
    assert "docker compose -f docker-compose.yml -f docker-compose.build.yml -p byd-energy-panel up -d --build" in readme
    # 旧的普通安装方式（上传整目录 + up --build）不能再出现在 README
    assert "把整个 byd-energy 目录上传" not in readme
    assert "docker compose -p byd-energy-panel up -d --build" not in readme


def test_env_example_is_public_safe_and_has_ghcr_project_defaults():
    env = _read(".env.example")
    assert "BYD_UPDATE_REPO=lg132436/byd-energy-panel" in env
    assert "WATCH_CHARGE_DIR=/volume1/photos/byd-energy/charge" in env
    for private in ("192.168.99.99", "NASUSER01", "/volume1/homes/NASUSER01"):
        assert private not in env, private


def test_public_docs_contain_no_stale_history_or_old_ports():
    for rel in ("README.md", "docs/NAS部署手册.md", ".env.example", "docker-compose.yml"):
        text = _read(rel)
        for stale in (
            "18888", "28888", "Excel", "旧看板", "旧项目", "充电数据看板",
            "统计口径对照", "首次公开发布", "已知的数据事实", "默认只删数据库",
            "一套配置", "M1", "M2", "M3",
        ):
            assert stale not in text, f"{rel} 仍含过时内容：{stale}"
    readme = _read("README.md")
    compose = _read("docker-compose.yml").rstrip("\n")
    env = _read(".env.example").rstrip("\n")
    assert f"```yaml\n{compose}\n```" in readme
    assert f"```dotenv\n{env}\n```" in readme
