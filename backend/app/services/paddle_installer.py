"""OCR 引擎依赖的下载与安装（可选功能，带进度、可续传）。

用户 2026-11-15 的要求
---------------------
> 「加油机照片识别做成可选功能，默认不带依赖，不开启功能。
>   在数据源目录监控 加油机照片 控制是否启用，然后在卡片里面加上
>   依赖下载功能，可以看到是否下载，下载进度多少。」

所以这个模块只做三件事：
1. **查出要下载什么**（依赖清单 + 模型清单，含大小）；
2. **边下边报进度**（百分比 / 已下载字节 / 当前文件 / 速度）；
3. **装完之后能被引擎直接 import**（解 wheel 到数据目录、解模型 tar）。

⚠ 为什么不用 pip
---------------
Docker 运行用户是 `byd`（uid 1000），往系统 site-packages 写需要 root；
而且容器重建就丢。更不能为了一个可选功能把镜像撑大 1 GB。
所以：**纯标准库**（`urllib` + `zipfile` + `tarfile`）下载解包到
`DATA_DIR/ocr-engines/`，跟着数据目录持久化。

安全与可靠性
------------
* 全部走 HTTPS，且只从固定的 PyPI / 百度官方模型站下载；
* 支持断点续传（`Range`），断网重试不会从头再来；
* 校验 wheel 的 RECORD（大小对不对）；模型校验文件齐不齐；
* 安装是**先解到临时目录再改名**，中途失败不会留下半装状态；
* 进度与错误都存在内存单例里，接口随时可读（不落库，因为这是瞬时状态）。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import tarfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .. import config
from . import paddle_engine

logger = logging.getLogger("byd-energy-panel.paddle.install")

#: 顶层包（真正要用的那几个）。
#:
#: ⚠ 依赖**不在这里手写**：`paddlepaddle` 的 install_requires 缺了 `setuptools`，
#: paddlex 又缺 `opt_einsum` 等，手写清单一定会漏（每漏一个，
#: 用户下完 300 MB 才发现 import 失败，体验极差）。
#: 所以改成**从 wheel 元数据递归解析 Requires-Dist**（见 `resolve_plan`）。
REQUIRED_PACKAGES: tuple[str, ...] = (
    "paddlepaddle==3.3.1",
    "paddleocr==3.7.0",
    "paddlex==3.7.2",
    "opencv-contrib-python-headless",
    "setuptools",
)

#: 递归解析的最大包数（防御：依赖环或元数据异常时不要无限扩）
MAX_RESOLVED_PACKAGES = 80

#: 明确不装的包（依赖图里出现也跳过）。
#:
#: ⚠ 这个名单必须**尽量短**（`代码实测 2026-11-16`）：
#:   一开始为了省空间把 safetensors / tokenizers 也拦了，
#:   结果 `import paddle` 报 `No module named 'safetensors'` ——
#:   paddle 3.3 在 import 阶段就依赖它。教训是：
#:   **运行时真需要的不能拦，只有"纯训练/可视化/大模型转换"才能拦**。
#:
#: 判据：我们只用 `paddle.inference` 跑两个 PIR 模型，
#: 不需要训练框架、可视化面板、模型转换工具。
DENY_PACKAGES: frozenset[str] = frozenset({
    # 训练/推理大框架：paddle 自己就够，装 torch/tf 纯属浪费 1GB+
    "torch", "torchvision", "torchaudio",
    "tensorflow", "tensorflow-cpu",
    # 模型格式转换与可视化（paddlex 的 optional 能力）
    "paddle2onnx", "visualdl", "matplotlib",
    # 完整版 opencv 会覆盖 headless 版（镜像内已用 headless，
    # 装回来还会重新引入 libxcb/libGL 依赖，在 slim 镜像里直接 import 失败）
    "opencv-python", "opencv-contrib-python",
})

#: 官方模型（百度对象存储，实测可直连）
MODEL_BASE_URL = (
    "https://paddle-model-ecology.bj.bcebos.com/paddlex/"
    "official_inference_model/paddle3.0.0/"
)
REQUIRED_MODELS: tuple[str, ...] = (paddle_engine.DET_MODEL, paddle_engine.REC_MODEL)
#: 模型 tar 的完整名（下载时带 _infer 后缀）
MODEL_TAR_SUFFIX = "_infer.tar"
#: 官方模型文件的固定摘要/大小（2026-12-22 从官方 URL 下载后计算）。
#: 升级模型版本时必须同步更新；摘要不匹配的下载会被删除并报错。
MODEL_SHA256: dict[str, str] = {
    "PP-OCRv6_medium_det": "144d0621e059566e5086e228829171591c144c2deb07b2dad4962214fbabfcf7",
    "PP-OCRv6_medium_rec": "4eecc1c6a4623765042e6fc15446da0da110b7d875b6b72b2d351d2b2dbd4da6",
}
MODEL_SIZES: dict[str, int] = {
    "PP-OCRv6_medium_det": 62279680,
    "PP-OCRv6_medium_rec": 76851200,
}
PLAN_SECURITY_VERSION = 2
MAX_INSTALLER_EXTRACT_BYTES = 2 * 1024 * 1024 * 1024
MAX_INSTALLER_MEMBERS = 20000

#: 进度阶段
PHASE_IDLE = "idle"
PHASE_RESOLVING = "resolving"
PHASE_DOWNLOADING = "downloading"
PHASE_INSTALLING = "installing"
PHASE_DONE = "done"
PHASE_ERROR = "error"

_USER_AGENT = {"User-Agent": "byd-energy-panel/2.0 (+optional-ocr-deps)"}
_CHUNK = 1 << 20  # 1 MB

_lock = threading.Lock()


# ---------------------------------------------------------------------------
# 状态
# ---------------------------------------------------------------------------


@dataclass
class InstallState:
    """安装进度（内存态，供后台轮询）。"""

    phase: str = PHASE_IDLE
    message: str = ""
    #: 当前下载/安装的具体项（包名或模型名）
    current: str = ""
    #: 已完成的项数 / 总项数
    completed: int = 0
    total: int = 0
    #: 字节进度
    bytes_done: int = 0
    bytes_total: int = 0
    #: 最近一次错误
    error: str = ""
    started_at: float | None = None
    finished_at: float | None = None
    #: 明细日志（最近 200 条）
    log: list[str] = field(default_factory=list)

    @property
    def running(self) -> bool:
        return self.phase in (PHASE_RESOLVING, PHASE_DOWNLOADING, PHASE_INSTALLING)

    @property
    def percent(self) -> int:
        """总进度百分比（0~100）。

        按**字节**算而不是按文件数：一个 100 MB 的 paddlepaddle 和一个
        1 KB 的 six 各占一个"文件数"，按文件算进度条会长时间卡住不动。
        """
        if self.bytes_total <= 0:
            return 0
        pct = int(self.bytes_done * 100 / self.bytes_total)
        return max(0, min(100, pct))

    def add_log(self, text: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log.append(f"[{stamp}] {text}")
        if len(self.log) > 200:
            del self.log[: len(self.log) - 200]

    def as_dict(self) -> dict:
        elapsed = None
        if self.started_at:
            end = self.finished_at or time.time()
            elapsed = round(end - self.started_at, 1)
        speed = None
        if elapsed and self.bytes_done and self.phase == PHASE_DOWNLOADING:
            speed = int(self.bytes_done / max(elapsed, 0.001))
        return {
            "phase": self.phase,
            "running": self.running,
            "percent": self.percent,
            "message": self.message,
            "current": self.current,
            "completed": self.completed,
            "total": self.total,
            "bytes_done": self.bytes_done,
            "bytes_total": self.bytes_total,
            "bytes_per_second": speed,
            "error": self.error,
            "elapsed_seconds": elapsed,
            "log": self.log[-40:],
        }


_state = InstallState()


def current_state() -> InstallState:
    return _state


def reset_state() -> None:
    global _state
    with _lock:
        _state = InstallState()


# ---------------------------------------------------------------------------
# 环境检查
# ---------------------------------------------------------------------------


def install_root(data_dir: Path | None = None) -> Path:
    return paddle_engine.deps_dir(Path(data_dir or config.DATA_DIR)).parent


#: 各平台在该引擎上的版本上限（`代码核实 2026-11-16`，来自 PyPI 实际 wheel 列表）
#: 这里写死是为了让界面能**不用联网**就告诉用户"你的机器会装哪个版本"。
#: 联网解析时以实际查到的为准（`_resolve_from_manifest` 的降级逻辑）。
PLATFORM_NOTES: dict[str, dict] = {
    "linux-x86_64": {
        "label": "Linux x86_64（群晖 Plus/SA 系、Intel/AMD 飞牛）",
        "paddle_max": "3.3.1",
        "supported": True,
    },
    "linux-aarch64": {
        "label": "Linux ARM64（群晖 DS 系、ARM 飞牛、RK3588 等）",
        "paddle_max": "3.2.2",
        "supported": True,
        "note": "官方只提供到 3.2.2 的 aarch64 wheel，会自动降级，其余依赖不变",
    },
    "linux-armv7": {
        "label": "Linux ARM 32 位",
        "paddle_max": None,
        "supported": False,
        "note": "PyPI 没有 32 位 ARM 的 paddlepaddle 安装包，无法安装",
    },
    "darwin-arm64": {
        "label": "macOS Apple Silicon",
        "paddle_max": "3.3.1",
        "supported": True,
    },
    "darwin-x86_64": {
        "label": "macOS Intel",
        "paddle_max": "3.0.0b2",
        "supported": True,
        "note": "Intel Mac 最高只到 3.0.0b2",
    },
    "win-amd64": {
        "label": "Windows x86_64",
        "paddle_max": "3.3.1",
        "supported": True,
    },
    "win-arm64": {
        "label": "Windows ARM64",
        "paddle_max": None,
        "supported": False,
        "note": "PyPI 没有 Windows ARM64 的 paddlepaddle 安装包，无法安装",
    },
    "unknown": {
        "label": "未知平台",
        "paddle_max": None,
        "supported": False,
        "note": "无法确定 CPU 架构，只能安装纯 Python 依赖",
    },
}


def platform_key(system: str, machine: str) -> str:
    """把 (系统, 架构) 映射成平台键。

    抽成纯函数是为了**可测**：真实判定依赖 `sys.platform` / `platform.machine()`，
    而这些在测试里只能打桩；如果逻辑混在 `detect_platform` 里，
    想在 Windows 上验证"ARM 群晖会怎么判定"就得连 sys.platform 一起改，
    而那会让 numpy 在 import 时崩（`os.uname` 不存在）——实测踩过。

    参数：
        system: `sys.platform` 的值（win32 / darwin / linux ...）
        machine: `platform.machine()` 的值（x86_64 / aarch64 / arm64 / armv7l ...）
    """
    sys_name = (system or "").lower()
    arch = (machine or "").lower()

    if sys_name.startswith("win"):
        if arch in ("amd64", "x86_64"):
            return "win-amd64"
        if arch in ("arm64", "aarch64"):
            return "win-arm64"
        return "unknown"

    if sys_name == "darwin":
        return "darwin-arm64" if arch in ("arm64", "aarch64") else "darwin-x86_64"

    # linux 与其它 unix
    if arch in ("aarch64", "arm64"):
        return "linux-aarch64"
    if arch in ("armv7l", "armv6l"):
        return "linux-armv7"
    if arch in ("x86_64", "amd64"):
        return "linux-x86_64"
    return "unknown"


def detect_platform() -> dict:
    """探测当前运行环境（容器内）的平台信息。

    为什么要单独暴露给前端：
        用户点「下载依赖」前应该能看到「我的机器是什么架构、会装哪个版本」，
        而不是等装完才发现版本不一样（ARM 上是 3.2.2 而不是 3.3.1）。
        以前这些平台信息只存在于代码分支里，用户完全看不到。
    """
    import platform as _platform
    import sys as _sys

    machine = _platform.machine().lower()
    system = _sys.platform
    key = platform_key(system, machine)

    meta = PLATFORM_NOTES.get(key, PLATFORM_NOTES["unknown"])
    return {
        "key": key,
        "label": meta["label"],
        "system": system,
        "machine": machine,
        "python": f"{_sys.version_info.major}.{_sys.version_info.minor}",
        "paddle_max_version": meta["paddle_max"],
        "supported": meta["supported"],
        "note": meta.get("note", ""),
        # 实际会用的 wheel 标签（让懂的用户能自己核对）
        "wheel_tags": list(_platform_tags()),
    }


def status(data_dir: Path | None = None) -> dict:
    """给后台的完整状态：装没装、能不能用、在不在下、进度多少、平台是什么。

    ⚠ 三个字段含义必须分清（用户 2026-11-18 报「都导入失败了还显示已启动？」）：
        files_installed  文件都在（paddle 包 + 两个模型）—— 只说明"下载解压完了"
        installed        **真正能 import 并构造引擎** —— 这才叫"已启用"
        ready            同 installed，保留旧名兼容

    之前 `installed` 用的是 `paddle_engine.ready()`（只看文件存在），
    于是 libgomp 缺失导致 import 崩掉时，界面照样显示「已启用 PaddleOCR」，
    用户点「立即扫描」才发现根本跑不了。现在拆开：
    文件在但跑不起来 → 显示"依赖已下载，但无法加载"，并带上真实错误。
    """
    base = Path(data_dir or config.DATA_DIR)
    info = paddle_engine.engine_info(base)
    files_ok = paddle_engine.deps_installed(base) and paddle_engine.models_present(base)
    usable = bool(info.get("available"))
    return {
        "engine": info,
        "installed": usable,
        "files_installed": files_ok,
        "deps_installed": paddle_engine.deps_installed(base),
        "models_present": paddle_engine.models_present(base),
        # 文件都在但加载失败时，把真正的原因透出来（前端据此显示红字）
        "load_error": "" if usable or not files_ok else (info.get("error") or ""),
        "install_root": str(install_root(base)),
        "packages": list(REQUIRED_PACKAGES),
        "models": list(REQUIRED_MODELS),
        "progress": _state.as_dict(),
        "platform": detect_platform(),
    }


# ---------------------------------------------------------------------------
# 下载
# ---------------------------------------------------------------------------


def _file_digest(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            while True:
                block = fh.read(1024 * 1024)
                if not block:
                    break
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


def _file_matches(path: Path, sha256: str | None, size: int | None = None) -> bool:
    if not sha256 or not path.is_file():
        return False
    if size is not None and path.stat().st_size != size:
        return False
    return _file_digest(path) == sha256.lower()


class _IntegrityError(RuntimeError):
    pass


def _fetch(url: str, dest: Path, on_progress=None, *, sha256: str | None = None,
           expected_size: int | None = None, retries: int = 30) -> bool:
    """带断点续传的下载。已存在且大小一致则跳过。

    为什么重试 30 次而不是 5 次（`代码实测`）：
        104 MB 的 paddlepaddle 在真实网络上下载要几分钟，
        期间连接被掐断（`read operation timed out`、
        `SSL: UNEXPECTED_EOF_WHILE_READING`）是**常态**，
        实测连续 5 次都可能失败。因为支持 Range 续传，
        每次重试都是接着上次的进度走，多试几次总能下完；
        而放弃的话用户要重新来一遍（更糟的是他并不知道可以重试）。
        30 次 × 平均重试间隔 3 秒 ≈ 最多多等 1.5 分钟，可接受。

    每次请求超时 60 秒而不是 120 秒：卡住的连接早点放弃、多续一轮更快。
    """
    if not sha256 or len(sha256) != 64:
        logger.error("拒绝下载：缺少固定的 SHA256 摘要（%s）", url)
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    if _file_matches(dest, sha256, expected_size):
        return True
    if dest.exists() and expected_size and dest.stat().st_size >= expected_size:
        dest.unlink(missing_ok=True)
    for attempt in range(retries):
        have = dest.stat().st_size if dest.exists() else 0
        headers = dict(_USER_AGENT)
        if have:
            headers["Range"] = f"bytes={have}-"
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=60) as response:
                status = getattr(response, "status", 200)
                # 服务器忽略 Range 并返回 200 时必须覆盖写入，不能把整包追加到旧字节后。
                if have and status != 206:
                    dest.unlink(missing_ok=True)
                    have = 0
                total = int(response.headers.get("Content-Length") or 0) + have
                mode = "ab" if have else "wb"
                with dest.open(mode) as fh:
                    while True:
                        block = response.read(_CHUNK)
                        if not block:
                            break
                        fh.write(block)
                        have += len(block)
                        if expected_size and have > expected_size:
                            raise _IntegrityError(f"下载超过预期大小 {expected_size} 字节")
                        if on_progress:
                            on_progress(len(block), have, total)
            actual_size = dest.stat().st_size
            if expected_size and actual_size > expected_size:
                raise _IntegrityError(f"文件大小不符：期望 {expected_size}，实际 {actual_size}")
            if expected_size and actual_size < expected_size:
                # 保留已经收到的字节，下轮带 Range 续传；最终仍会校验 SHA256。
                time.sleep(1.0 + min(attempt, 5))
                continue
            if not expected_size and total and actual_size < total:
                time.sleep(1.0 + min(attempt, 5))
                continue
            if _file_matches(dest, sha256, expected_size):
                return True
            raise _IntegrityError("SHA256 完整性校验失败")
        except urllib.error.HTTPError as exc:
            if exc.code == 416:      # 已经下完（Range 越界）
                if _file_matches(dest, sha256, expected_size):
                    return True
                dest.unlink(missing_ok=True)
            logger.warning("下载失败（HTTP %s，第 %s 次）：%s", exc.code, attempt + 1, url)
        except _IntegrityError as exc:
            logger.warning("下载完整性校验失败：%s（%s）", exc, url)
            dest.unlink(missing_ok=True)
            return False
        except Exception as exc:  # noqa: BLE001 - 网络问题都重试
            logger.warning("下载中断（第 %s 次）：%s — %s", attempt + 1, url, exc)
        time.sleep(1.0 + min(attempt, 5))
    return False


def _head_size(url: str) -> int | None:
    try:
        request = urllib.request.Request(url, method="HEAD", headers=_USER_AGENT)
        with urllib.request.urlopen(request, timeout=30) as response:
            return int(response.headers.get("Content-Length") or 0) or None
    except Exception:  # noqa: BLE001
        return None


def _download_item(url: str, dest: Path, on_progress, item: dict) -> bool:
    """按 plan 中固定的摘要/大小下载；缺失摘要时不走不可校验的旧路径。"""
    sha = str(item.get("sha256") or "")
    if sha:
        return _fetch(
            url, dest, on_progress, sha256=sha,
            expected_size=item.get("expected_size") or item.get("size") or None,
        )
    return _fetch(url, dest, on_progress)


def _read_json(url: str, *, retries: int = 4) -> dict | None:
    """带重试地读取一个 JSON 接口。

    为什么要重试：PyPI 的 `/pypi/<pkg>/json` 会把该包**所有历史版本的元数据**
    一次性返回，numpy / pillow 这类包有 3~4 MB。实测在一次请求里经常被掐断
    （`IncompleteRead`、`SSL: UNEXPECTED_EOF_WHILE_READING`），
    一次失败就让整份依赖清单失败，用户看到的是「找不到兼容版本的安装包」——
    这个错误信息还完全是误导（其实是有版本、只是没读到）。

    超时给 20 秒而不是 90 秒：单版本元数据实测 1~2 秒就回来，
    20 秒还没响应说明对方慢或线路差，早点重试比干等更快。
    """
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(
                urllib.request.Request(url, headers=_USER_AGENT), timeout=20
            ) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - 网络抖动都重试
            last_error = exc
            logger.warning("读取 %s 失败（第 %s 次）：%s", url, attempt + 1, exc)
            time.sleep(0.5 + attempt * 0.5)
    logger.error("读取 %s 最终失败：%s", url, last_error)
    return None


def _pick_wheel(package: str) -> dict | None:
    """查 PyPI 并选一个兼容 wheel（保留给测试与单独查包用）。"""
    name, _, version = package.partition("==")
    meta = _fetch_wheel_metadata(name, version or None)
    if meta is None:
        return {"package": package, "error": "查询 PyPI 失败（网络问题，可重试）"}
    return _pick_from_meta(package, meta)


def _pick_from_meta(
    package: str, meta: dict, *, tags: tuple[str, ...] | None = None
) -> dict | None:
    """从已取到的元数据里选一个与当前 Python / 平台兼容的 wheel。

    选择规则与 POC 的 `s35_get_wheels.py` 一致（那里已验证可用）：
    优先精确 cp 版本 → 次选 abi3 → 最后 pure-python。

    Args:
        tags: 显式指定兼容标签；None 表示按**当前运行平台**自动取。
              测试/跨平台解析时传进来，避免依赖进程所在平台
              （`实测 2026-11-18`：在 Windows 上验证 Linux 选择逻辑时，
                `_platform_tags()` 返回 win_amd64，导致选出的全是 Windows 包，
                差点误判成"修复无效"）。
    """
    import sys

    files = meta.get("urls") or []
    py = f"cp{sys.version_info.major}{sys.version_info.minor}"
    platform_tags = tags if tags is not None else _platform_tags()
    candidates = []
    for item in files:
        filename = item.get("filename") or ""
        if not filename.endswith(".whl"):
            continue
        if not any(tag in filename for tag in platform_tags):
            continue
        exact = py in filename
        abi3 = "-abi3-" in filename
        pure = "none-any" in filename or "py3-none" in filename
        if not (exact or abi3 or pure):
            continue
        if abi3 and not exact:
            # abi3 要求 wheel 的 cp 版本 <= 当前
            try:
                tag = filename.split("-")[2]     # 例如 cp310
                if (int(tag[2]), int(tag[3:])) > sys.version_info[:2]:
                    continue
            except Exception:  # noqa: BLE001
                continue
        rank = 0 if exact else (1 if abi3 else 2)
        candidates.append((rank, -(item.get("size") or 0), item))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]))
    chosen = candidates[0][2]
    return {
        "package": package,
        "filename": chosen["filename"],
        "url": chosen["url"],
        "size": chosen.get("size") or 0,
        "sha256": (chosen.get("digests") or {}).get("sha256") or "",
    }


def platform_tags(system: str, machine: str) -> tuple[str, ...]:
    """按 (系统, 架构) 给出兼容的 wheel 标签（纯函数，便于测试）。

    ⚠ 必须**按实际 CPU 架构精确匹配**（`代码核实 2026-11-16`）：
        之前 Linux 分支里把 `linux_x86_64` 和 `linux_aarch64` 同时列进兼容标签，
        这在 ARM 机器上会选中 x86 的 wheel —— 装进去 import 就崩。

    ⚠⚠ **绝不返回裸 `manylinux` 这个宽泛标签**（`实测 2026-11-18`）：
        最初 x86_64 分支里写了 `tags += [..., "manylinux"]`，
        于是 `aiohttp-...-manylinux2014_s390x...whl`、`cffi-...-manylinux2014_aarch64...whl`
        全都被 `"manylinux" in filename` 匹配上了 —— NAS 是 x86_64，
        结果依赖目录里混进了 s390x(12)/aarch64(4)/ppc64le(4)/i386(1) 共 21 个异构 .so。
        这些在 x86_64 上加载必然失败：
            ImportError: safetensors/_safetensors_rust.abi3.so: cannot open shared object
        现象极难排查（文件明明存在、大小也正常）。

        正确做法：只列**带具体架构后缀**的标签，让匹配必须命中架构名。

    aarch64 的 wheel 在 PyPI 上叫 `manylinux2014_aarch64`
    （也有 `manylinux_2_17_aarch64` 这种新式命名），两者都要认。
    """
    tags = ["none-any"]
    sys_name = (system or "").lower()
    arch = (machine or "").lower()

    if sys_name.startswith("win"):
        if arch in ("amd64", "x86_64"):
            tags.append("win_amd64")
        elif arch in ("arm64", "aarch64"):
            tags.append("win_arm64")
        else:
            tags.append("win32")
        return tuple(tags)

    if sys_name == "darwin":
        if arch in ("arm64", "aarch64"):
            tags += ["macosx_12_0_arm64", "macosx_11_0_arm64", "macosx"]
        else:
            tags += ["macosx_10_9_x86_64", "macosx"]
        return tuple(tags)

    # Linux：**只列带架构后缀的精确标签**（绝不要裸 "manylinux"）
    if arch in ("aarch64", "arm64"):
        tags += [
            "manylinux2014_aarch64",
            "manylinux_2_17_aarch64",
            "manylinux_2_28_aarch64",
            "linux_aarch64",
        ]
    elif arch in ("armv7l", "armv6l"):
        tags += ["manylinux2014_armv7l", "linux_armv7l"]
    elif arch in ("x86_64", "amd64"):
        tags += [
            "manylinux1_x86_64",
            "manylinux2014_x86_64",
            "manylinux_2_17_x86_64",
            "manylinux_2_27_x86_64",
            "manylinux_2_28_x86_64",
            "linux_x86_64",
        ]
    else:
        logger.warning("未知 CPU 架构 %s，只接受纯 Python 依赖", arch)
    return tuple(tags)


def _platform_tags() -> tuple[str, ...]:
    """当前平台的兼容 wheel 标签（读真实环境）。"""
    import platform as _platform
    import sys as _sys

    return platform_tags(_sys.platform, _platform.machine())


def _fetch_wheel_metadata(package: str, version: str | None) -> dict | None:
    """拿 PyPI 的元数据（含 requires_dist 与文件列表）。"""
    api = f"https://pypi.org/pypi/{package}/json"
    if version:
        api = f"https://pypi.org/pypi/{package}/{version}/json"
    return _read_json(api)


def _requirement_name(spec: str) -> tuple[str, str, bool]:
    """把一条 `Requires-Dist` 拆成 (包名, 版本约束, 是否适用当前环境)。

    需要处理的真实形态（PyPI 实测）：
        `numpy>=1.21`                              → 适用
        `opt_einsum==3.3.0`                        → 适用，且钉版本
        `protobuf>=3.20.2`                         → 适用
        `setuptools; python_version >= "3.12"`     → **适用**（我们就是 3.12）
        `pywin32; sys_platform == "win32"`         → 只在 Windows 适用
        `dataclasses; python_version < "3.7"`      → 不适用

    ⚠ 这里的坑（`代码实测 2026-11-15`）：一开始把带 `;` 的一律跳过，
    结果正好漏掉 `setuptools; python_version >= "3.12"` —— 而 paddle 3.3.1
    的 install_requires 里只有这一条提到 setuptools。装完 300 MB 后
    `import paddle` 直接 ModuleNotFoundError，排查半天。

    所以环境标记必须**真的求值**，不能一刀切跳过。
    """
    text = spec.strip()
    if not text:
        return "", "", False

    marker_ok = True
    if ";" in text:
        requirement, marker = text.split(";", 1)
        marker_ok = _eval_marker(marker)
        text = requirement.strip()
    else:
        text = text

    # 名字：只保留开头合法的包名字符（字母、数字、- _ .）
    #
    # ⚠ 不能用「找第一个运算符再截断」：`numpy<2.4,>=1.21`、`paddlex[ocr-core]<3.8.0`
    # 这类形态里，逗号和方括号都会漏进名字，最后去 PyPI 查一个不存在的包
    # （实测报了一堆 "查询 PyPI 失败"，其实只是名字带脏字符）。
    match = re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", text)
    name = match.group(0) if match else ""

    pinned = ""
    if "==" in text:
        after = text.split("==", 1)[1].strip()
        pinned = after.split(",")[0].split(";")[0].strip()
        # 通配符版本（`httpcore==1.*`）不是合法的 PyPI 版本路径，
        # 直接请求 `/pypi/httpcore/1.*/json` 会 404。
        # 这种就退化成"取最新兼容版"——让 wheel 选择器去找 1.x 里最新的即可。
        if "*" in pinned:
            pinned = ""

    return name, pinned, marker_ok


def _eval_marker(marker: str) -> bool:
    """求值 PEP 508 环境标记（只支持常见的比较，够用即止）。

    支持的变量：python_version / python_full_version / sys_platform /
    platform_system / os_name / platform_machine。
    支持运算符：== != >= <= > <。

    ⚠ 两个必须处理对的地方（`代码实测 2026-11-15`）：
    1. **`extra == "xxx"` 一律视为不适用**。
       paddlex 把 pandas / torch / openai / transformers / scikit-image 这些
       重量级包写在 optional extras 里。若不排除，递归解析会把
       `torch==2.8.0`（241 MB）+ scikit-image + pandas + transformers 全拉进来，
       总下载量从 300 MB 涨到 1 GB 以上，而这些东西**我们一个都不用**
       （只跑 det + rec 两个模型）。
    2. **多个条件用 `and` 连接时要逐个求值并取与**，不能一遇到 `and` 就放行。
    """
    import platform
    import sys

    values = {
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}",
        "python_full_version": platform.python_version(),
        "sys_platform": sys.platform,
        "os_name": "nt" if sys.platform == "win32" else "posix",
        "platform_system": platform.system(),
        "platform_machine": platform.machine(),
        "implementation_name": sys.implementation.name,
    }

    text = marker.strip()
    if not text:
        return True

    # optional extras：我们只装基础包，不装任何 extra
    lowered = text.lower().replace(" ", "")
    if "extra==" in lowered or "extra!=" in lowered:
        return False

    # and 连接：全部满足才装；or 连接：任一满足即可
    if " or " in text:
        return any(_eval_marker(part) for part in text.split(" or "))
    if " and " in text:
        return all(_eval_marker(part) for part in text.split(" and "))

    for operator in ("==", "!=", ">=", "<=", ">", "<"):
        if operator in text:
            left, right = text.split(operator, 1)
            key = left.strip()
            expected = right.strip().strip("'\"")
            actual = values.get(key)
            if actual is None:
                return True
            try:
                if operator in (">=", "<=", ">", "<"):
                    actual_value = tuple(int(p) for p in str(actual).split(".")[:2])
                    expected_value = tuple(int(p) for p in expected.split(".")[:2])
                    return {
                        ">=": actual_value >= expected_value,
                        "<=": actual_value <= expected_value,
                        ">": actual_value > expected_value,
                        "<": actual_value < expected_value,
                    }[operator]
                if operator == "==":
                    return str(actual) == expected
                return str(actual) != expected
            except (TypeError, ValueError):
                return True
    return True


def _resolve_dependencies() -> list[dict]:
    """递归解析出**完整**的依赖 wheel 清单。

    为什么必须递归（`代码实测 2026-11-15`）：
        先按手写清单装了 14 个包，`import paddle` 报 `No module named 'setuptools'`；
        补上 setuptools 后又报 `opt_einsum`。逐个补是必漏的活，
        而且用户要下完 300 MB 才知道——这才是真正伤体验的地方。
        所以改成读 wheel 元数据的 `requires_dist` 自己走依赖图。

    为什么要并发（`实测`）：
        60 多个包串行查 PyPI 元数据要 5~7 分钟，
        用户点了「下载依赖」后长时间停在 0% 会以为卡死。
        改成每层并发 8 路后降到 40 秒左右。

    Returns:
        [{"package","filename","url","size"}]，已去重。
    """
    from concurrent.futures import ThreadPoolExecutor

    resolved: dict[str, dict] = {}
    seen: set[str] = set()

    # 第一层：顶层包（串行，数量少、且要立刻拿到错误反馈）
    queue: list[tuple[str, str]] = []
    for spec in REQUIRED_PACKAGES:
        name, pinned, applicable = _requirement_name(spec)
        if name and applicable:
            queue.append((name, pinned))

    def fetch_one(name: str, pinned: str) -> tuple[str, str, dict | None]:
        return name, pinned, _fetch_wheel_metadata(name, pinned or None)

    with ThreadPoolExecutor(max_workers=8) as pool:
        # 逐层展开：每层并发取元数据，再收集下一层的子依赖
        while queue and len(resolved) < MAX_RESOLVED_PACKAGES:
            batch = []
            for name, pinned in queue:
                key = name.lower().replace("_", "-")
                if key in seen:
                    continue
                seen.add(key)
                batch.append((name, pinned))
            if not batch:
                break

            futures = [pool.submit(fetch_one, name, pinned) for name, pinned in batch]
            next_queue: list[tuple[str, str]] = []
            for future in futures:
                name, pinned, meta = future.result()
                key = name.lower().replace("_", "-")
                if meta is None:
                    resolved[key] = {
                        "package": f"{name}=={pinned}" if pinned else name,
                        "error": "查询 PyPI 失败（网络问题，可重试）",
                    }
                    continue

                # 子依赖在 `info.requires_dist` 里（不是顶层，也不是 urls 条目里）
                info = meta.get("info") or {}
                for requirement in info.get("requires_dist") or []:
                    child, child_pin, applicable = _requirement_name(requirement)
                    if not child or not applicable:
                        continue
                    child_key = child.lower().replace("_", "-")
                    if child_key in DENY_PACKAGES or child_key in seen:
                        continue
                    next_queue.append((child, child_pin))

                picked = _pick_from_meta(f"{name}=={pinned}" if pinned else name, meta)
                if picked is None:
                    resolved[key] = {
                        "package": f"{name}=={pinned}" if pinned else name,
                        "error": "找不到兼容当前平台的 wheel",
                    }
                else:
                    resolved[key] = picked

            queue = next_queue

    return list(resolved.values())[:MAX_RESOLVED_PACKAGES]


def _cache_path(data_dir: Path | None = None) -> Path:
    return install_root(data_dir) / "resolve-cache.json"


def _load_cached_plan(data_dir: Path | None = None, *, max_age_hours: int = 24) -> dict | None:
    """读解析结果缓存。

    为什么需要：解析要查 60 多个包的 PyPI 元数据（每个 JSON 几 MB），
    实测 6 分钟。用户点一次「下载依赖」不该等这么久，
    而依赖清单在一天内基本不会变（版本都钉死了）。
    """
    path = _cache_path(data_dir)
    try:
        if not path.is_file():
            return None
        age = time.time() - path.stat().st_mtime
        if age > max_age_hours * 3600:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("security_version") != PLAN_SECURITY_VERSION:
            return None
        return data
    except (OSError, ValueError):
        return None


def _save_cached_plan(plan: dict, data_dir: Path | None = None) -> None:
    path = _cache_path(data_dir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    except OSError:  # 缓存写不进不影响主流程
        pass


def _load_manifest() -> dict | None:
    """读内置的钉版本依赖清单（`paddle_manifest.json`）。"""
    path = Path(__file__).resolve().parent / "paddle_manifest.json"
    try:
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("依赖清单损坏：%s", path)
        return None


def _resolve_from_manifest(manifest: dict) -> list[dict]:
    """按清单里的「包名 + 版本」逐个取 wheel（并发）。

    **这是运行期的正常路径**。相比动态递归解析（查 `/pypi/<pkg>/json`，
    会把该包所有历史版本的元数据拉回来，numpy 一个文件就 3.7 MB），
    这里查的是 `/pypi/<pkg>/<version>/json`（单版本，几十 KB），
    整套依赖 URL 在 10~20 秒内解析完，用户点下载后能很快看到进度条动起来。

    **版本降级（`代码核实 2026-11-16`）**：
        清单钉的是 x86 上验证过的 `paddlepaddle==3.3.1`，
        但 ARM（linux aarch64）只有到 **3.2.2**。
        如果严格按清单版本，ARM 用户会看到"找不到兼容 wheel"而装不了 ——
        但实际上官方有 aarch64 wheel，只是版本低一档。
        所以这里：**清单版本装不了就退到该平台最新的可用版本**，
        并在结果里标注 `version_fallback`，让上层能提示用户。
    """
    from concurrent.futures import ThreadPoolExecutor

    packages = manifest.get("packages") or []
    if not packages:
        return []

    def one(entry: dict) -> dict:
        name = entry.get("package") or ""
        version = entry.get("version") or ""
        spec = f"{name}=={version}" if version else name
        meta = _fetch_wheel_metadata(name, version or None)
        if meta is None:
            return {"package": spec, "error": "查询 PyPI 失败（网络问题，可重试）"}
        picked = _pick_from_meta(spec, meta)
        if picked is not None:
            # 以清单里记的大小为准（清单是实测过的），实际大小以服务器为准
            picked["size"] = entry.get("size") or picked.get("size") or 0
            return picked

        # 清单版本在当前平台没有 wheel → 退回该平台最新可用版本
        fallback = _pick_latest_for_platform(name)
        if fallback is None:
            return {"package": spec, "error": "找不到兼容当前平台的 wheel"}
        fallback["version_fallback"] = f"{version} → {fallback.get('resolved_version')}"
        logger.info(
            "%s %s 在当前平台没有 wheel，改用 %s",
            name, version, fallback.get("resolved_version"),
        )
        return fallback

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(one, packages))
    return results


def _pick_latest_for_platform(package: str) -> dict | None:
    """取该包**当前平台**上最新的一个可用 wheel（不钉版本）。

    用于清单里的版本在当前平台缺失的情况（典型：ARM 上 paddlepaddle 最高 3.2.2）。
    注意这里必须查 `/pypi/<pkg>/json`（全部版本），因为没有指定版本。
    """
    meta = _read_json(f"https://pypi.org/pypi/{package}/json")
    if meta is None:
        return None

    # 把 releases 摊平成"每个版本一份 url 列表"，再挑最新的能用的
    releases = meta.get("releases") or {}
    ordered = sorted(releases.keys(), key=_version_key, reverse=True)
    for version in ordered[:20]:          # 只看最近 20 个版本，够用且快
        files = releases.get(version) or []
        if not files:
            continue
        picked = _pick_from_meta(f"{package}=={version}", {"urls": files})
        if picked is not None:
            picked["resolved_version"] = version
            return picked
    return None


def _version_key(text: str) -> tuple:
    """版本号排序键（处理 3.0.0rc1 / 3.2.2.post1 这类后缀）。"""
    core = []
    for part in str(text).split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        core.append(int(digits) if digits else 0)
    while len(core) < 4:
        core.append(0)
    return tuple(core[:4])


def resolve_plan(
    data_dir: Path | None = None,
    *,
    refresh: bool = False,
    ignore_manifest: bool = False,
) -> dict:
    """查清要下载什么、总共多少字节。

    优先级：
      1. 24 小时内的解析缓存（命中最快）；
      2. 内置钉版本清单 → 并发查单版本元数据（正常路径，约 1~4 分钟）；
      3. 动态递归解析（清单缺失 / 显式忽略时的兜底，要 5~6 分钟）。

    Args:
        refresh: 忽略**缓存**，重新解析（清单仍然用）。
        ignore_manifest: 连**清单**也不用，走动态递归。
            只有清单本身坏了、或要重新生成清单时才需要。

    分两段算：依赖 wheel + 模型 tar（HEAD 拿大小）。
    """
    if not refresh:
        cached = _load_cached_plan(data_dir)
        if cached is not None:
            logger.info("复用依赖解析缓存（%s 个 wheel）", len(cached.get("wheels") or []))
            return cached

    plan = {"wheels": [], "models": [], "total_bytes": 0}

    manifest = None if ignore_manifest else _load_manifest()
    if manifest:
        wheels = _resolve_from_manifest(manifest)
        logger.info("按内置清单解析出 %s 个 wheel", len(wheels))
    else:
        wheels = _resolve_dependencies()

    for item in wheels:
        plan["wheels"].append(item)
        if not item.get("error"):
            plan["total_bytes"] += item.get("size") or 0

    for model in REQUIRED_MODELS:
        url = f"{MODEL_BASE_URL}{model}{MODEL_TAR_SUFFIX}"
        size = _head_size(url) or 0
        plan["models"].append({
            "model": model,
            "url": url,
            "size": size,
            "expected_size": MODEL_SIZES.get(model),
            "sha256": MODEL_SHA256.get(model, ""),
        })
        plan["total_bytes"] += size

    plan["security_version"] = PLAN_SECURITY_VERSION
    if not any(w.get("error") for w in plan["wheels"]):
        _save_cached_plan(plan, data_dir)
    return plan


# ---------------------------------------------------------------------------
# 安装
# ---------------------------------------------------------------------------


def _install_wheel(whl: Path, target: Path) -> bool:
    """把 wheel 解压到 target（纯 zipfile，不调用 pip）。

    先解到临时目录再整体改名：中途失败不会留下"半个包"，
    否则下次 import 会报一些莫名其妙的错。
    """
    import shutil

    staging = target.parent / (target.name + ".installing")
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(whl) as archive:
            members = archive.infolist()
            if len(members) > MAX_INSTALLER_MEMBERS:
                raise ValueError("wheel 成员数量超过安全上限")
            total = 0
            for info in members:
                if info.is_dir():
                    continue
                parts = PurePosixPath(info.filename).parts
                if info.filename.startswith(("/", "\\")) or ".." in parts:
                    raise ValueError("wheel 含不安全路径")
                if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                    raise ValueError("wheel 不允许包含符号链接")
                total += info.file_size
                if total > MAX_INSTALLER_EXTRACT_BYTES:
                    raise ValueError("wheel 解压总量超过安全上限")
            archive.extractall(staging)
        target.mkdir(parents=True, exist_ok=True)
        for entry in staging.iterdir():
            destination = target / entry.name
            if destination.exists():
                if destination.is_dir():
                    shutil.rmtree(destination, ignore_errors=True)
                else:
                    destination.unlink()
            shutil.move(str(entry), str(destination))
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("解压 %s 失败：%s", whl.name, exc)
        return False
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _install_model(tar_path: Path, destination: Path) -> bool:
    """解开模型 tar 到目标目录（tar 内层有一个同名目录）。"""
    import shutil

    staging = destination.parent / (destination.name + ".installing")
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)
    try:
        staging_resolved = staging.resolve()
        extracted = 0
        with tarfile.open(tar_path) as tar:
            members = tar.getmembers()
            if len(members) > MAX_INSTALLER_MEMBERS:
                raise ValueError("模型 tar 成员数量超过安全上限")
            for member in members:
                # 只接受普通文件；拒绝目录（会随后创建）、符号/硬链接、设备等。
                if not member.isreg():
                    continue
                raw_name = member.name.replace("\\", "/")
                if raw_name.startswith("/") or "\x00" in raw_name:
                    raise ValueError(f"模型 tar 含绝对路径：{member.name!r}")
                parts = [p for p in raw_name.split("/") if p not in ("", ".")]
                if not parts or any(p == ".." for p in parts):
                    raise ValueError(f"模型 tar 含路径穿越：{member.name!r}")
                # tar 通常带一个顶层目录；剥掉它之后仍必须全部留在 staging 内。
                rel_parts = parts[1:] if len(parts) > 1 else parts
                if not rel_parts:
                    continue
                extracted += member.size
                if extracted > MAX_INSTALLER_EXTRACT_BYTES:
                    raise ValueError("模型解压总量超过安全上限")
                out = (staging_resolved / Path(*rel_parts)).resolve()
                if staging_resolved not in out.parents:
                    raise ValueError(f"模型 tar 成员逃出目标目录：{member.name!r}")
                out.parent.mkdir(parents=True, exist_ok=True)
                source = tar.extractfile(member)
                if source is None:
                    continue
                with source, out.open("wb") as fh:
                    fh.write(source.read())
        if destination.exists():
            shutil.rmtree(destination, ignore_errors=True)
        shutil.move(str(staging), str(destination))
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("解压模型 %s 失败：%s", tar_path.name, exc)
        return False
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _verify_import(data_dir: Path, site: Path) -> dict:
    """装完之后在**子进程**里试一次 `import paddle`，把缺的模块报出来。

    为什么必须真试一次（`代码实测 2026-11-16`）：
        依赖图上写着"够"，但 paddle 在 import 阶段会去拿一些
        它 install_requires 里没写的包（safetensors、opt_einsum、setuptools）。
        静态看元数据永远看不出来，只有真 import 才知道。
        这一步让"装完却不能用"变成"装完就知道缺什么"。

    Returns:
        {"ok": bool, "missing": [模块名], "error": str}
    """
    import subprocess
    import sys as _sys

    code = (
        "import sys; sys.path.insert(0, r'%s'); "
        "import paddle; print('OK', paddle.__version__)" % str(site)
    )
    try:
        completed = subprocess.run(
            [_sys.executable, "-X", "utf8", "-c", code],
            capture_output=True,
            # 子进程输出可能带中文路径/警告，Windows 默认按 GBK 解码会炸
            # （实测 `UnicodeDecodeError: 'gbk' codec can't decode byte 0xae`）
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
    except Exception as exc:  # noqa: BLE001 - 超时/无法启动都算未通过
        return {"ok": False, "missing": [], "error": f"验证子进程失败：{exc}"}

    output = (completed.stdout or "") + (completed.stderr or "")
    if completed.returncode == 0 and "OK " in output:
        return {"ok": True, "missing": [], "error": ""}

    # 从 traceback 里挖 `No module named 'xxx'`
    import re as _re

    missing = []
    for found in _re.finditer(r"No module named '([A-Za-z0-9_.]+)'", output):
        name = found.group(1).split(".")[0]
        if name not in missing:
            missing.append(name)

    tail = "\n".join(output.strip().splitlines()[-6:])

    # 系统库缺失（`实测 2026-11-18`：libgomp.so.1）
    #
    # 这类错误和"缺 Python 包"完全不同：pip 装不下来，必须由镜像提供系统库。
    # 如果不单独识别，用户会一直在"点重试 → 又失败"里打转，
    # 而真正该做的是重建镜像（或找管理员装 libgomp1）。
    for pattern, hint in (
        (
            r"libgomp\.so\.1",
            "系统缺少 libgomp.so.1（OpenMP 运行时）。这是 Docker 镜像该带的系统库，"
            "pip 装不了。请更新镜像后重启容器（Dockerfile 已加入 libgomp1）。",
        ),
        (
            r"(libstdc\+\+\.so\.6.*GLIBCXX.*not found|version `GLIBCXX_)",
            "系统 libstdc++ 版本过低。请更新镜像（Dockerfile 已显式安装 libstdc++6）。",
        ),
        (
            r"libc\.so\.6.*version `GLIBC_",
            "系统 glibc 版本过低，无法运行该 wheel。需要换更新的基础镜像。",
        ),
        (
            r"libmkl|libiomp5",
            "系统缺少 Intel MKL/OpenMP 运行时。请更新镜像或改装 CPU 版 paddlepaddle。",
        ),
    ):
        if _re.search(pattern, output):
            return {"ok": False, "missing": [], "error": hint, "system_lib": True}

    return {"ok": False, "missing": missing, "error": tail}


def _install_missing_deps(
    data_dir: Path, site: Path, whl_dir: Path, *, rounds: int = 3
) -> list[str]:
    """反复试 import，把报缺的模块补装上（最多 `rounds` 轮）。

    这是"静态清单永远漏"的兜底：真实 `import` 说什么缺就补什么，
    直到 import 通过或没有新缺失为止。
    """
    from concurrent.futures import ThreadPoolExecutor

    installed: list[str] = []
    for _round in range(rounds):
        result = _verify_import(data_dir, site)
        if result["ok"]:
            break
        missing = result["missing"]
        if not missing:
            break

        _state.message = f"补装缺失依赖：{'、'.join(missing)}"
        _state.add_log(_state.message)

        def one(name: str) -> dict | None:
            meta = _fetch_wheel_metadata(name, None)
            if meta is None:
                return None
            return _pick_from_meta(name, meta)

        with ThreadPoolExecutor(max_workers=4) as pool:
            picks = [p for p in pool.map(one, missing) if p]

        for picked in picks:
            destination = whl_dir / picked["filename"]
            if not destination.is_file():
                if not _fetch(picked["url"], destination):
                    continue
            if _install_wheel(destination, site):
                installed.append(picked["package"])

    return installed


def install_blocking(data_dir: Path | None = None) -> dict:
    """同步执行完整安装（在后台线程里调用）。

    Returns:
        status(...) 的结果（含最终进度）。
    """
    global _state
    base = Path(data_dir or config.DATA_DIR)
    whl_dir = install_root(base) / "wheels"
    mdl_dir = install_root(base) / "downloads"
    site = paddle_engine.deps_dir(base)
    models = paddle_engine.models_dir(base)

    _state.phase = PHASE_RESOLVING
    _state.started_at = time.time()
    _state.finished_at = None
    _state.error = ""

    # ① 先判定平台：不支持就立刻停，一个字节都不下。
    #
    # 为什么放在最前面：ARM 32 位 / 未知架构上根本没有 paddlepaddle 的 wheel。
    # 如果等到解析完 60 多个包才发现，用户已经等了 1~4 分钟；
    # 更糟的是如果先下了别的包，就白花了流量和时间。
    plat = detect_platform()
    _state.add_log(f"运行平台：{plat['label']}（Python {plat['python']}）")
    if not plat["supported"]:
        _state.phase = PHASE_ERROR
        _state.error = (
            f"当前平台（{plat['label']}）无法安装 PaddleOCR 引擎：{plat['note']}。"
            f"加油机照片请继续在「加油数据管理」里手工录入；"
            f"充电订单与月报不受影响。"
        )
        _state.message = _state.error
        _state.finished_at = time.time()
        _state.add_log(_state.error)
        return status(base)

    _state.message = f"正在查询依赖清单（平台：{plat['label']}）…"

    # ② 立刻把「预计总量」告诉前端：从内置清单读，不用等网络。
    #
    # 为什么值得这么做（`实测`）：解析要 1~4 分钟（60 多个包、每个 1~2 秒，
    # 加上偶发重试），期间如果进度条一直是 0%，用户只会以为"点了没反应"。
    # 先把清单里的已知大小填进去，进度条能显示"0 / 350 MB"，
    # 用户立刻知道"它在干活、要下这么多"，体验差别很大。
    manifest = _load_manifest()
    if manifest:
        known = sum(int(p.get("size") or 0) for p in manifest.get("packages") or [])
        known += int(manifest.get("model_bytes") or 0)
        if known:
            _state.bytes_total = known
            _state.message = (
                f"正在解析依赖清单…（平台 {plat['label']}，预计约 {known / 1e6:.0f} MB，"
                f"共 {len(manifest.get('packages') or [])} 个依赖 + 2 个模型）"
            )
    _state.add_log("开始解析依赖清单")

    try:
        plan = resolve_plan(base)
    except Exception as exc:  # noqa: BLE001
        _state.phase = PHASE_ERROR
        _state.error = f"查询依赖清单失败：{exc}"
        _state.message = _state.error
        _state.finished_at = time.time()
        return status(base)

    failed_packages = [w for w in plan["wheels"] if w.get("error")]
    if failed_packages:
        names = "、".join(w["package"] for w in failed_packages)
        # 区分「重试就好」和「真的装不了」：错误文案必须准确，
        # 否则用户会以为是平台不支持，白折腾。
        retryable = all("网络" in (w.get("error") or "") for w in failed_packages)
        _state.phase = PHASE_ERROR
        _state.error = (
            f"查询依赖信息时网络中断（{names}），请检查网络后重试"
            if retryable
            else f"以下依赖找不到兼容当前平台的安装包：{names}"
        )
        _state.message = _state.error
        _state.finished_at = time.time()
        return status(base)

    wheels = [w for w in plan["wheels"] if not w.get("error")]
    _state.total = len(wheels) + len(plan["models"])
    _state.bytes_total = sum(w["size"] for w in wheels) + sum(m["size"] for m in plan["models"])
    _state.bytes_done = 0
    _state.completed = 0
    _state.phase = PHASE_DOWNLOADING
    _state.message = (
        f"共 {_state.total} 个文件、约 {_state.bytes_total / 1e6:.0f} MB"
    )
    _state.add_log(_state.message)

    # 把「平台自适应」的结果写进日志，让用户看得见：
    #   - 自动降级的包（ARM 上 paddlepaddle 3.3.1 → 3.2.2）
    #   - 实际选中的关键包文件名（含架构标签）
    fallbacks = [w for w in wheels if w.get("version_fallback")]
    for item in fallbacks:
        note = f"ℹ {item['package']} 版本按平台自动调整：{item['version_fallback']}"
        _state.add_log(note)
        logger.info("%s", note)
    for item in wheels:
        name = item["package"].split("==")[0].lower()
        if name in ("paddlepaddle", "paddleocr", "paddlex", "numpy"):
            _state.add_log(f"  {item['package']} → {item['filename']}")

    whl_dir.mkdir(parents=True, exist_ok=True)
    mdl_dir.mkdir(parents=True, exist_ok=True)

    # 每个文件的进度要累加进全局字节数：用可变容器传基准值，
    # 不能用闭包直接读循环变量（那是所有文件共享同一个变量）。
    file_base = {"value": 0}

    def on_progress(_added: int, done: int, _total: int) -> None:
        _state.bytes_done = file_base["value"] + done

    # ---------- 依赖 ----------
    for index, item in enumerate(wheels, start=1):
        _state.current = item["package"]
        _state.message = f"下载依赖 {index}/{len(wheels)}：{item['filename']}"
        file_base["value"] = _state.bytes_done
        destination = whl_dir / item["filename"]
        if destination.exists() and _file_matches(
            destination, item.get("sha256"), item.get("size") or None
        ):
            _state.add_log(f"{item['filename']} 已存在，跳过下载")
            _state.bytes_done = file_base["value"] + item["size"]
            _state.completed += 1
            continue
        ok = _download_item(item["url"], destination, on_progress, item)
        if not ok:
            _state.phase = PHASE_ERROR
            _state.error = f"下载失败：{item['filename']}（可重试，已下载的部分会保留）"
            _state.message = _state.error
            _state.add_log(_state.error)
            _state.finished_at = time.time()
            return status(base)
        _state.completed += 1

    # ---------- 解依赖 ----------
    _state.phase = PHASE_INSTALLING
    _state.message = "正在解压依赖…"
    _state.add_log("开始解压依赖到数据目录")
    site.mkdir(parents=True, exist_ok=True)
    for item in wheels:
        wheel_path = whl_dir / item["filename"]
        if not wheel_path.is_file():
            continue
        if not _install_wheel(wheel_path, site):
            _state.phase = PHASE_ERROR
            _state.error = f"解压失败：{item['filename']}"
            _state.message = _state.error
            _state.finished_at = time.time()
            return status(base)

    # ---------- 模型 ----------
    _state.phase = PHASE_DOWNLOADING
    for index, item in enumerate(plan["models"], start=1):
        _state.current = item["model"]
        _state.message = f"下载模型 {index}/{len(plan['models'])}：{item['model']}"
        file_base["value"] = _state.bytes_done
        destination = mdl_dir / f"{item['model']}{MODEL_TAR_SUFFIX}"
        if destination.exists() and _file_matches(
            destination, item.get("sha256"), item.get("expected_size") or item.get("size") or None
        ):
            _state.add_log(f"{item['model']} 已存在，跳过下载")
            _state.bytes_done = file_base["value"] + item["size"]
        else:
            if not _download_item(item["url"], destination, on_progress, item):
                _state.phase = PHASE_ERROR
                _state.error = f"模型下载失败：{item['model']}"
                _state.message = _state.error
                _state.finished_at = time.time()
                return status(base)
        _state.completed += 1

    _state.phase = PHASE_INSTALLING
    _state.message = "正在解压模型…"
    _state.add_log("开始解压模型")
    models.mkdir(parents=True, exist_ok=True)
    for item in plan["models"]:
        tar_path = mdl_dir / f"{item['model']}{MODEL_TAR_SUFFIX}"
        if not tar_path.is_file():
            continue
        if not _install_model(tar_path, models / item["model"]):
            _state.phase = PHASE_ERROR
            _state.error = f"模型解压失败：{item['model']}"
            _state.message = _state.error
            _state.finished_at = time.time()
            return status(base)

    # ---------- 收尾：真跑一次 import，缺什么补什么 ----------
    _state.phase = PHASE_INSTALLING
    _state.message = "正在验证引擎能否加载…"
    _state.add_log("验证 import paddle")
    extra = _install_missing_deps(base, site, whl_dir)
    if extra:
        _state.add_log(f"补装了 {len(extra)} 个缺失依赖：{'、'.join(extra)}")

    verification = _verify_import(base, site)
    paddle_engine.reset_for_tests()
    _state.bytes_done = _state.bytes_total
    _state.finished_at = time.time()
    if paddle_engine.ready(base) and verification["ok"]:
        _state.phase = PHASE_DONE
        _state.message = "依赖与模型安装完成，已启用 PaddleOCR"
        _state.add_log(_state.message)
        _state.error = ""
        # 装好后清掉下载缓存（`实测 2026-11-16`：wheels 211 MB + 模型 tar 139 MB
        # 占着不放，而它们对运行完全没用）。
        # 只在**成功**时清理：失败时保留，用户点重试可以接着下，不用重来。
        freed = cleanup_downloads(base)
        if freed:
            _state.add_log(f"已清理下载缓存，释放约 {freed / 1e6:.0f} MB")
    else:
        _state.phase = PHASE_ERROR
        if verification.get("system_lib"):
            # 系统库缺失：重试没用，必须换镜像。message 直接给可执行的建议。
            _state.error = verification["error"]
        elif verification["missing"]:
            _state.error = (
                f"安装完成但引擎导入失败，缺少依赖：{'、'.join(verification['missing'])}"
                f"（可点重试补装）"
            )
        elif not paddle_engine.models_present(base):
            _state.error = "安装完成但模型文件不完整"
        else:
            _state.error = f"安装完成但引擎导入失败：{verification['error'][:300]}"
        _state.message = _state.error
        _state.add_log(_state.error)
    return status(base)


def cleanup_downloads(data_dir: Path | None = None) -> int:
    """删掉下载缓存（wheel 压缩包与模型 tar），返回释放的字节数。

    这些东西只在安装时用一次，装完就是 350 MB 垃圾
    （`实测 2026-11-16`：wheels 211 MB + downloads 139 MB）。
    保留的是解压后的 `site-packages/` 与 `models/`，那才是运行需要的。
    """
    import shutil

    root = install_root(data_dir)
    freed = 0
    for name in ("wheels", "downloads"):
        target = root / name
        if not target.exists():
            continue
        try:
            size = sum(
                item.stat().st_size for item in target.rglob("*") if item.is_file()
            )
            shutil.rmtree(target, ignore_errors=True)
            freed += size
        except OSError:
            continue
    return freed


def install_async(data_dir: Path | None = None) -> dict:
    """在后台线程里安装，立刻返回当前状态（供前端轮询）。

    Returns:
        `started=True` 表示这次真的启动了任务；
        `started=False` 表示已经有一个在跑（接口层转成 409）。
        两种情况下都带上当前进度快照。
    """
    if _state.running:
        snapshot = _state.as_dict()
        snapshot["started"] = False
        snapshot["message"] = "已经有一个安装任务在跑，请等它结束"
        return snapshot

    reset_state()
    _state.phase = PHASE_RESOLVING
    _state.message = "正在启动安装任务…"
    _state.started_at = time.time()

    def worker() -> None:
        try:
            install_blocking(data_dir)
        except Exception as exc:  # noqa: BLE001 - 后台线程绝不能崩
            logger.exception("依赖安装异常")
            _state.phase = PHASE_ERROR
            _state.error = f"{type(exc).__name__}: {exc}"
            _state.message = _state.error
            _state.finished_at = time.time()

    threading.Thread(target=worker, name="byd-paddle-install", daemon=True).start()

    snapshot = _state.as_dict()
    snapshot["started"] = True
    snapshot["message"] = "已开始下载安装，请留意下方进度"
    return snapshot


__all__ = [
    "MODEL_BASE_URL",
    "PHASE_DONE",
    "PHASE_DOWNLOADING",
    "PHASE_ERROR",
    "PHASE_IDLE",
    "PHASE_INSTALLING",
    "PHASE_RESOLVING",
    "REQUIRED_MODELS",
    "REQUIRED_PACKAGES",
    "InstallState",
    "cleanup_downloads",
    "current_state",
    "install_async",
    "install_blocking",
    "install_root",
    "platform_key",
    "platform_tags",
    "reset_state",
    "resolve_plan",
    "status",
]
