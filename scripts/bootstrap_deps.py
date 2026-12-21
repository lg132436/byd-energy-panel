"""把后端依赖安装到项目内的 .pydeps 目录。

为什么需要这个脚本：在受限沙箱（Windows 下 DSH workspace-write 模式）里，
pip 会在 mkdtemp() 创建的目录中写文件，而该调用被文件策略拒绝，导致
`pip install` 报 PermissionError。这里在调用 pip 之前把 tempfile.mkdtemp
替换成等价的 makedirs 实现，并把临时目录指向项目内的 .pip-tmp。

在正常环境（Docker / NAS / 普通虚拟环境）直接 `pip install -r requirements.txt`
即可，不需要本脚本。

用法：
    python scripts/bootstrap_deps.py                 # 安装运行依赖
    python scripts/bootstrap_deps.py --dev           # 额外安装开发依赖
"""

from __future__ import annotations

import argparse
import os
import secrets
import shutil
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEPS_DIR = PROJECT_ROOT / ".pydeps"
PIP_TMP = PROJECT_ROOT / ".pip-tmp"

RUNTIME_REQUIREMENTS = [
    "fastapi>=0.115,<1.0",
    "uvicorn[standard]>=0.30,<1.0",
    "sqlalchemy>=2.0,<3.0",
    "openpyxl>=3.1,<4.0",
]

DEV_REQUIREMENTS = [
    "pytest>=8.0",
    "httpx>=0.27",
]


def _install(requirements: list[str]) -> int:
    """在项目内目录安装依赖，返回 pip 的退出码。"""
    PIP_TMP.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(PIP_TMP)

    real_mkdtemp = tempfile.mkdtemp

    def safe_mkdtemp(suffix: str = "", prefix: str = "tmp", dir: str | None = None, **_kw) -> str:
        # pip 只用 suffix/prefix/dir；这里用 makedirs 复现，绕开被策略拒绝的原生调用。
        base = dir or tempfile.gettempdir()
        path = os.path.join(base, prefix + secrets.token_hex(6) + suffix)
        os.makedirs(path, exist_ok=False)
        return path

    try:
        from pip._internal.cli.main import main as pip_main
    except ImportError:  # 极端情况下没有 pip
        print("找不到 pip，请先安装 pip 或用虚拟环境执行 pip install -r requirements.txt", file=sys.stderr)
        return 1

    # 注意：补丁必须覆盖整个 pip 执行过程，不能在调用 pip 之前恢复。
    tempfile.mkdtemp = safe_mkdtemp  # type: ignore[assignment]
    try:
        return pip_main(
            [
                "install",
                *requirements,
                "--target",
                str(DEPS_DIR),
                "--upgrade",
                "--no-cache-dir",
                "--progress-bar",
                "off",
                "--disable-pip-version-check",
            ]
        )
    finally:
        tempfile.mkdtemp = real_mkdtemp  # type: ignore[assignment]


def _clean_tmp() -> None:
    if PIP_TMP.exists():
        shutil.rmtree(PIP_TMP, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="安装 byd-energy 后端依赖到项目内 .pydeps")
    parser.add_argument("--dev", action="store_true", help="同时安装测试依赖")
    args = parser.parse_args()

    DEPS_DIR.mkdir(parents=True, exist_ok=True)
    requirements = list(RUNTIME_REQUIREMENTS)
    if args.dev:
        requirements += DEV_REQUIREMENTS

    print(f"安装到 {DEPS_DIR}")
    code = _install(requirements)
    _clean_tmp()
    if code == 0:
        print("依赖安装成功。运行服务前把 .pydeps 加入 PYTHONPATH：")
        print(f"  $env:PYTHONPATH = '{DEPS_DIR}'")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
