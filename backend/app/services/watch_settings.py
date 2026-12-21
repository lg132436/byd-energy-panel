"""数据源目录的配置与状态。

目录 ↔ 业务类型固定对应（《总开发流程》7.2）
--------------------------------------------
| 目录      | `image_type` | 处理流程           |
|-----------|--------------|--------------------|
| 充电订单  | charge       | 充电订单 OCR + 入库 |
| APP月报告 | monthly      | 月报 OCR + 入库     |
| 加油机照片| fuel         | 加油机 OCR + 入库   |

**目录决定业务类型**，不做图片分类；目录里的图内容不对也只报异常，
绝不改判到别的类型。

为什么配置存数据库（`app_settings`）而不是环境变量
--------------------------------------------------
用户要求「目录路径设置放在后台系统设置里」。路径是运行期可改的设置：
改完要立即生效、不需要重建容器，并且随数据库一起被备份 / 恢复。
环境变量只作为**首次初始化**的种子（容器里挂载点由 compose 决定），
一旦在后台改过，权威值就是数据库。

键名约定
--------
* `watch.<kind>.path`    —— 目录路径（Windows 或 Linux 绝对路径，**不要**用挂载点开头的相对路径）
* `watch.<kind>.enabled` —— 是否启用（"1"/"0"）
* `watch.enabled`        —— 全局开关（"1"/"0"）
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from . import settings_store

#: 监控项定义：(kind, image_type, 中文名, 说明, 容器内默认路径)
#:
#: 第 5 项是**容器内路径的默认值**，必须是 docker-compose.yml 里挂载点的右边那一段
#: （`/photos/charge` 等）。用户 2026-11-17 要求「只保留一套参数」，
#: 所以不再通过 environment 传容器内路径，改为代码里给默认值：
#:   * 用户什么都不配 → 直接用这个默认值（与挂载点必然一致，不会分叉）；
#:   * 想改路径 → 在后台「系统设置 → 数据源目录监控」里改，存进数据库。
#: 这样只有一处可配置（compose 的挂载源），彻底消除"两套参数对不上"的隐患。
WATCH_KINDS: tuple[tuple[str, str, str, str, str], ...] = (
    (
        "charge", "charge", "充电订单",
        "充电订单截图（每张对应一条充电订单）", "/photos/charge",
    ),
    (
        "monthly", "monthly", "APP月报告",
        "比亚迪 APP 月度统计长截图（每个月一张）", "/photos/monthly",
    ),
    (
        "fuel", "fuel", "加油机照片",
        "加油机显示屏照片（每张对应一次加油）", "/photos/fuel",
    ),
)

KINDS: tuple[str, ...] = tuple(item[0] for item in WATCH_KINDS)
IMAGE_TYPE_BY_KIND: dict[str, str] = {item[0]: item[1] for item in WATCH_KINDS}
KIND_BY_IMAGE_TYPE: dict[str, str] = {item[1]: item[0] for item in WATCH_KINDS}
LABEL_BY_KIND: dict[str, str] = {item[0]: item[2] for item in WATCH_KINDS}
DESC_BY_KIND: dict[str, str] = {item[0]: item[3] for item in WATCH_KINDS}
DEFAULT_PATH_BY_KIND: dict[str, str] = {item[0]: item[4] for item in WATCH_KINDS}

#: 兼容旧名字（早期版本用 ENV_BY_KIND 表示"环境变量兜底"）。
#: 现在兜底值不再是环境变量，而是上面的容器内默认路径。
ENV_BY_KIND: dict[str, str] = DEFAULT_PATH_BY_KIND

KEY_GLOBAL_ENABLED = "watch.enabled"

#: 「忽略首次发现时已存在的文件」开关（用户 2026-11-17 要求，默认**开启**）。
#:
#: 解决什么问题：把一个已经存了 300 张旧图的目录配进监控，
#: 默认会把 300 张全部处理一遍 —— 大部分是历史单据（库里早有记录），
#: 结果通知中心被"疑似重复"刷满，还可能覆盖已有数据的时间。
#:
#: 开启后的行为：**第一次见到某个目录时，把当下已有的文件登记为"已存在"**，
#: 只处理之后新进来的文件。关掉则回到"目录里有什么就处理什么"。
#:
#: 为什么默认开：绝大多数人接入监控是想「以后自动收」，而不是"把历史全部重跑一遍"。
#: 需要补录历史时，在后台关掉这个开关，或点「重新处理已存在文件」。
KEY_SKIP_EXISTING = "watch.skip_existing"

#: 每个目录「首次扫描时已存在的文件名」清单的存储键前缀。
#:
#: 为什么存**文件名清单**而不是时间戳：
#:   最初用「基线时刻 + 比较 mtime」，实测不可靠 —— 文件刚写完时 mtime 与
#:   基线几乎相等，毫秒级差异会让判断随机成立/不成立（测试里 4 个用例随机红）。
#:   而 SMB / Immich 拷进来的文件**可能保留原始 mtime**（几年前的），
#:   按时间判断会把这些"新来但很旧"的文件误判成"已存在"。
#:   直接记名字是唯一确定的做法：见过就是见过，没见过就是新的。
#:
#: 体积：只存文件名，1000 张图约 30 KB，跟着数据库走，可接受。
KEY_SEEN_PREFIX = "watch.seen."


def _path_key(kind: str) -> str:
    return f"watch.{kind}.path"


def _enabled_key(kind: str) -> str:
    return f"watch.{kind}.enabled"


def _seen_key(kind: str) -> str:
    return f"{KEY_SEEN_PREFIX}{kind}"


# ---------------------------------------------------------------------------
# 宿主路径探测（让界面能显示「宿主 X ⇄ 容器 Y」，避免用户填错）
# ---------------------------------------------------------------------------


def host_path_of(container_path: str) -> str | None:
    """查某个容器内路径对应哪个宿主机路径。

    为什么需要（用户 2026-11-17 提问）：
        后台显示 `/photos/charge`，而用户在 NAS 上看到的是
        `/volume1/photos/充电订单`，很容易以为"要填宿主路径"。
        界面把两边都显示出来，这个问题就不存在了。

    读 `/proc/self/mountinfo`，每行形如：
        `<id> <parent> <maj:min> <ROOT> <挂载点> <选项> - <fstype> <源设备> <超级块选项>`
    **宿主路径在 ROOT 字段**（`-` 之后是块设备名，那是磁盘不是目录）。

    群晖特例（`实测 2026-11-17`）：
        群晖的 btrfs 子卷把共享文件夹挂成 `/@syno/immich/充电订单`，
        而用户在 File Station 里看到的是 `/volume1/photos/充电订单`。
        所以要去掉 `/@syno/` 前缀并补上 `/volume1`。

    在**非容器**环境（本机开发）里查不到，返回 None —— 调用方按"无映射"处理。
    """
    target = str(container_path or "").strip()
    if not target.startswith("/"):
        return None
    try:
        content = Path("/proc/self/mountinfo").read_text(
            encoding="utf-8", errors="replace"
        )
    except (OSError, ValueError):
        return None

    for line in content.splitlines():
        fields = line.split()
        if len(fields) < 5:
            continue
        mount_point = fields[4]
        if mount_point != target:
            continue

        root = fields[3]           # 例如 /@syno/immich/充电订单
        if not root.startswith("/"):
            return None

        # 群晖 btrfs 子卷 → 用户看到的共享路径
        if root.startswith("/@syno/"):
            return "/volume1/" + root[len("/@syno/"):]
        # 普通 bind mount：root 本身就是宿主绝对路径
        if root not in ("/", ""):
            return root
        return None
    return None


# ---------------------------------------------------------------------------
# 读写
# ---------------------------------------------------------------------------


def get_global_enabled(session: Session) -> bool:
    """全局开关。默认**关闭**：没配目录之前不该有任何后台线程在跑。"""
    return settings_store.get(session, KEY_GLOBAL_ENABLED) == "1"


def set_global_enabled(session: Session, enabled: bool) -> None:
    settings_store.set(session, KEY_GLOBAL_ENABLED, "1" if enabled else "0")


def get_skip_existing(session: Session) -> bool:
    """是否忽略「首次接入时目录里已存在」的文件（默认开启）。

    用户 2026-11-17：「后台数据源目录监控里还要加个设置，忽略已存在文件，
    且这个设置还要默认开启。」
    """
    value = settings_store.get(session, KEY_SKIP_EXISTING)
    # 没设过 → 默认开（只有显式写成 "0" 才关）
    return value != "0"


def set_skip_existing(session: Session, enabled: bool) -> None:
    settings_store.set(session, KEY_SKIP_EXISTING, "1" if enabled else "0")


def get_baseline(session: Session, kind: str) -> float | None:
    """兼容旧接口：返回「已见清单」中最早记录存在的时刻；没有清单返回 None。

    ⚠ 内部实现已改为**文件名清单**（见 `KEY_SEEN_PREFIX` 的说明）。
    这个函数只为兼容旧调用方保留，新代码请用 `get_seen`。
    """
    seen = get_seen(session, kind)
    return seen.get("created_at") if seen else None


def get_seen(session: Session, kind: str) -> dict | None:
    """读取某目录「首次扫描时已存在的文件名清单」。

    Returns:
        {"files": [...], "created_at": float} 或 None（还没建立过）。
    """
    import json as _json

    raw = settings_store.get(session, _seen_key(kind))
    if not raw:
        return None
    try:
        data = _json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    data.setdefault("files", [])
    return data


def set_seen(session: Session, kind: str, files: list[str], created_at: float) -> None:
    """写入「已存在文件名清单」（首次扫描时调用一次）。"""
    import json as _json

    payload = {
        "files": sorted(set(files)),
        "created_at": created_at,
    }
    settings_store.set(session, _seen_key(kind), _json.dumps(payload, ensure_ascii=False))


def add_seen(session: Session, kind: str, file_name: str) -> None:
    """把新处理过的文件名补进清单（保持清单与实际目录同步）。"""
    seen = get_seen(session, kind)
    if seen is None:
        return
    if file_name in seen["files"]:
        return
    seen["files"].append(file_name)
    settings_store.set(
        session, _seen_key(kind),
        __import__("json").dumps(seen, ensure_ascii=False),
    )


def clear_baseline(session: Session, kind: str | None = None) -> None:
    """清掉清单。用于「把某目录下所有已有文件重新纳入处理」。"""
    kinds = (kind,) if kind else KINDS
    for item in kinds:
        settings_store.delete(session, _seen_key(item))


def get_path(session: Session, kind: str) -> str:
    """读取某个监控项的容器内路径。

    优先级：
        1. `app_settings` 里的 `watch.<kind>.path`（**仅供测试/运维脚本内部使用**）
        2. 代码常量 `/photos/xxx`（生产环境的正常路径，与 compose 挂载点一致）

    ⚠ 为什么还保留第 1 步（用户 2026-11-17 删除后台改路径功能后）：
        后台界面和 API 都不能改路径了，但**测试需要把扫描指向临时目录** ——
        否则 41 个与扫描相关的用例全部无法运行（实测）。
        这是"内部通道"：只有直接调 `set_kind(..., path=...)` 或改数据库才能写，
        没有任何 HTTP 入口能触达它。
    """
    stored = settings_store.get(session, _path_key(kind))
    if stored is not None and stored.strip():
        return stored.strip()
    return DEFAULT_PATH_BY_KIND.get(kind, "")


def get_host_env_name(kind: str) -> str:
    """该目录在 `.env` 里对应的宿主路径变量名（给界面显示用）。"""
    return f"WATCH_{kind.upper()}_DIR"


def get_enabled(session: Session, kind: str) -> bool:
    """某个监控项**用户开关**是否启用。默认启用——只要配了目录就该工作。

    ⚠ 这是「用户设置值」，不等于「实际生效值」。
    要判断目录到底会不会被扫描，用 `is_effective()`。
    """
    value = settings_store.get(session, _enabled_key(kind))
    return value != "0"


#: 依赖特定 OCR 引擎的目录类型。
#:
#: 加油机照片是七段数码管，通用引擎读不准，必须装 PaddleOCR 才能识别。
#: 引擎没装时即使开关是「开」也**不生效** —— 否则会把注定要人工处理的照片
#: 先扫进队列，白白产生一堆通知。
#:
#: 用户 2026-11-27：
#:   「加油机照片 el-switch__core 是禁用状态，但是开关显示是开的。
#:     此时加油机照片监控是否生效？正常来说依赖没下载，是不生效的，
#:     那么修正开关显示状态。」
ENGINE_DEPENDENT_KINDS: dict[str, str] = {
    "fuel": "paddle",
}


def engine_ready(kind: str) -> bool:
    """该目录类型所需的 OCR 引擎是否真的可用。

    Returns:
        True  = 无引擎依赖，或依赖的引擎已安装且能加载
        False = 依赖的引擎还没装好，该目录即使开关打开也不会生效
    """
    dep = ENGINE_DEPENDENT_KINDS.get(kind)
    if not dep:
        return True
    try:
        if dep == "paddle":
            from .. import config
            from . import paddle_engine

            return bool(paddle_engine.ready(config.DATA_DIR))
    except Exception:  # noqa: BLE001 - 引擎探测失败按「不可用」处理，不能阻塞设置页
        return False
    return True


def is_effective(session: Session, kind: str) -> bool:
    """该目录**会不会走完整自动入库**（识别 + 写入）。

    判据 = 用户开关 AND 引擎可用。

    ⚠⚠ 2026-12-11（用户质疑，已确认为逻辑矛盾）：
      用户原话：
        「系统设置 加油机照片 ⚠ 未安装时「加油机照片」开关不可用
          —— 避免把注定要人工处理的照片先扫进队列。
          上面说了 未安装引擎进异常管理人工经过处理按钮入库。
          这里开关不可用的功能和这条说明不对。」

      ✅ 用户说得对。原来的矛盾：
        · `is_effective` 为假时，`scan_dir()` 仍会**扫目录并登记照片**
          进「OCR 异常管理」（见 watch_service.py:1142-1144），
          也就是说**开关开着确实有作用**。
        · 但前端把开关显示为「关、灰」，用户以为没效果 → 不敢开。
        · 更糟的是：用户想开也点不了（disabled）。

      修法：
        把「开关是否可用 / 是否显示为开」与 `is_effective` **解耦**。
        开关只表达「用户愿不愿意扫这个目录」；
        `is_effective` 只表达「扫到后能不能自动入库」。
        两件事分开描述，不再互相影响。
    """
    return get_enabled(session, kind) and engine_ready(kind)


def should_scan(session: Session, kind: str) -> bool:
    """该目录**要不要扫**。

    与 `is_effective` 的区别（用户 2026-12-11）：
      · `should_scan`     = 用户开关。引擎没装也要扫 ——
        扫到后把照片登记进「OCR 异常管理」等人工处理。
      · `is_effective` = 开关 AND 引擎。只有真能自动入库时才为真。

    为什么要拆成两个：
      不拆的话「引擎没装 → 不扫目录」，
      那照片永远不会进异常管理，人工流程也就没入口了。
    """
    return get_enabled(session, kind)


def set_kind(session: Session, kind: str, *, path: str | None = None, enabled: bool | None = None) -> None:
    if path is not None:
        settings_store.set(session, _path_key(kind), path.strip())
    if enabled is not None:
        settings_store.set(session, _enabled_key(kind), "1" if enabled else "0")


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------


@dataclass
class DirCheck:
    """一个监控目录的体检结果。"""

    kind: str
    path: str
    configured: bool
    exists: bool
    readable: bool
    writable_note: str
    image_count: int
    error: str = ""
    #: 这个容器内路径对应的宿主机路径（自动探测，查不到为 None）
    host_path: str | None = None

    @property
    def ok(self) -> bool:
        return self.configured and self.exists and self.readable and not self.error

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "label": LABEL_BY_KIND.get(self.kind, self.kind),
            "image_type": IMAGE_TYPE_BY_KIND.get(self.kind, self.kind),
            "path": self.path,
            "host_path": self.host_path,
            "configured": self.configured,
            "exists": self.exists,
            "readable": self.readable,
            "image_count": self.image_count,
            "ok": self.ok,
            "error": self.error,
            "note": self.writable_note,
        }


def check_dir(kind: str, path: str, *, count_images: bool = True) -> DirCheck:
    """检查一个目录能否作为监控源使用（不抛异常，把结论放进返回值）。

    只读检查：**不创建目录**、不写文件。用户可能填错路径，
    自动 mkdir 会在错误的位置造出一堆空目录。
    """
    cleaned = (path or "").strip()
    if not cleaned:
        return DirCheck(
            kind=kind, path="", configured=False, exists=False, readable=False,
            writable_note="", image_count=0, error="未配置目录路径",
        )

    target = Path(cleaned)
    if not target.is_absolute():
        # 理论上不会发生：路径来自 DEFAULT_PATH_BY_KIND（都是 /photos/xxx）。
        # 但如果**在 Windows 上直接跑**（本机开发），
        # `/photos/charge` 会被 Windows 判成"非绝对路径"（缺盘符）——
        # 这是本机调试的假象，不是真问题。区分开，别用红色告警吓人。
        in_container = Path("/proc/self/mountinfo").is_file()
        if in_container:
            error = (
                f"监控路径必须是绝对路径（当前值 {cleaned!r}，"
                f"可能是代码里的常量被改坏了）"
            )
        else:
            error = (
                f"这是容器内路径（{cleaned}），只在 Docker 容器里有效；"
                f"本机直接运行时（Windows）目录不存在属正常现象"
            )
        return DirCheck(
            kind=kind, path=cleaned, configured=True, exists=False, readable=False,
            writable_note="", image_count=0, error=error,
        )

    if not target.exists():
        # 区分两种"不存在"，报错文案要能指向正确的修法：
        #   * 在容器里跑（NAS 部署）：说明挂载没成功 → 提示检查 compose 挂载
        #   * 不在容器里（本机开发/Windows 直接跑）：/photos/xxx 本来就不存在，
        #     这不是故障，只是没在容器里 —— 提示"仅在容器内有效"即可，
        #     否则会误导用户以为配置错了（之前就误报成"请填写绝对路径"）。
        in_container = Path("/proc/self/mountinfo").is_file()
        if in_container:
            error = (
                f"目录不存在：{cleaned}。"
                f"检查 docker-compose.yml 里该目录的挂载是否生效，"
                f"以及 .env 里对应的 WATCH_*_DIR 是否指向 NAS 上真实存在的目录。"
            )
        else:
            error = (
                f"目录不存在：{cleaned}（这是容器内路径，"
                f"只在 Docker 容器里有效；本机直接运行时属正常现象）"
            )
        return DirCheck(
            kind=kind, path=cleaned, configured=True, exists=False, readable=False,
            writable_note="", image_count=0, error=error,
        )
    if not target.is_dir():
        return DirCheck(
            kind=kind, path=cleaned, configured=True, exists=True, readable=False,
            writable_note="", image_count=0, error="这个路径不是目录",
        )

    readable = True
    error = ""
    count = 0
    try:
        with os.scandir(target) as entries:
            for entry in entries:
                if not count_images:
                    break
                try:
                    if entry.is_file() and Path(entry.name).suffix.lower() in _suffixes():
                        count += 1
                except OSError:
                    continue
    except PermissionError:
        readable = False
        error = "目录没有读取权限（检查 NAS 共享权限与容器用户 uid）"
    except OSError as exc:
        readable = False
        error = f"目录无法读取：{exc}"

    return DirCheck(
        kind=kind, path=cleaned, configured=True, exists=True, readable=readable,
        writable_note=_note_for(kind), image_count=count, error=error,
        host_path=host_path_of(cleaned),
    )


def _suffixes() -> frozenset[str]:
    from .image_store import IMAGE_SUFFIXES

    return IMAGE_SUFFIXES


def _note_for(kind: str) -> str:
    return {
        # ⚠⚠ 2026-12-13（用户）：「系统设置 重新检查 可用 发现 0 张图片，
        #   只读取，不移动、不删除原图。 这里是不是写错了？
        #   编辑订单页面是可以删除图片的。」
        #
        #   ✅ 用户说得对。原来写的是「不删除原图」，但实际上：
        #     · 监控扫描本身确实不会删图
        #     · 但「编辑订单→删除图片」会调 `DELETE /{id}/image/purge`，
        #       那个接口确实会 `unlink()` 真删 NAS 上的原图。
        #
        #   ⚠⚠ 2026-12-14（用户再次指出）：
        #     「它提示「✓ 可用 发现 260 张图片，扫描时只读不写：不移动、
        #       不改名、不删除照片」，不对，应为编辑订单可以删除图片。
        #       它写的「不删除图片」描述错误。」
        #
        #     ✅ 确实仍然不够。上一版写「扫描时只读不写…不删除照片」，
        #       虽然加了「扫描时」限定，但“不删除照片”这个短语仍会被误读成
        #       「系统不会删任何照片」。
        #
        #     现在彻底改写：**不再提“不删除”**，只说明扫描会做什么，
        #     并主动点明“删图要去编辑订单里手动操作”。
        "charge": "扫描只读取照片用于识别；要删除照片请在订单编辑页手动删除",
        "monthly": "扫描只读取照片用于识别；要删除照片请在订单编辑页手动删除",
        "fuel": "扫描只读取照片用于识别；要删除照片请在订单编辑页手动删除",
    }.get(kind, "扫描只读取照片用于识别")


def duplicate_paths(session: Session) -> list[str]:
    """找出被配给多个业务类型的目录（会造成同一张图被解析两次）。"""
    seen: dict[str, list[str]] = {}
    for kind in KINDS:
        path = get_path(session, kind).strip()
        if not path:
            continue
        key = os.path.normcase(os.path.normpath(path))
        seen.setdefault(key, []).append(kind)
    return [path for kinds in seen.values() if len(kinds) > 1 for path in [kinds[0]]]


def read_settings(session: Session) -> dict:
    """给接口用的完整配置快照（路径**只读**）。

    用户 2026-11-17：
        「系统设置里修改路径功能完全没有意义，把它删除掉。
          只显示出 ENV 设置的路径作为提示就行了。」
        「路径 ENV 变量：WATCH_CHARGE_DIR  当前路径：/volume1/photos/充电订单」

    所以每一项现在给出：
        env_var     环境变量名（如 WATCH_CHARGE_DIR）
        host_path   该变量指向的宿主路径（从挂载信息反查）
        path        容器内挂载点（只读，不可改）
    """
    items = []
    for kind, image_type, label, desc, _default in WATCH_KINDS:
        path = get_path(session, kind)
        seen = get_seen(session, kind)
        engine_ok = engine_ready(kind)
        requested = get_enabled(session, kind)
        items.append({
            "kind": kind,
            "image_type": image_type,
            "label": label,
            "desc": desc,
            # 容器内挂载点（只读）
            "path": path,
            # 对应的环境变量名与它指向的宿主路径
            "env_var": get_host_env_name(kind),
            "host_path": host_path_of(path),
            #: 用户设置值（库里存的）。前端开关显示用这个。
            "enabled": requested,
            #: ⚠ 2026-12-11 语义修正：「会不会**自动入库**」。
            #:
            #:   原来前端拿它当「开关是否可用 / 是否显示为开」，
            #:   于是引擎没装时开关被灰掉 —— 但实际扫描仍在跑
            #:   （扫到的照片会进 OCR 异常管理），功能与界面矛盾。
            #:
            #:   现在它只表示「能不能自动入库」，
            #:   开关是否可用看 `enabled`（用户意愿）。
            "auto_ingest": requested and engine_ok,
            #: 保留旧名以先一致（与 auto_ingest 同值）
            "effective": requested and engine_ok,
            #: 该目录是否依赖额外的 OCR 引擎，引擎是否就绪
            "requires_engine": ENGINE_DEPENDENT_KINDS.get(kind),
            "engine_ready": engine_ok,
            #: 引擎没装时的说明（不再是「不生效」，而是「不自动入库」）
            "ineffective_reason": (
                None if (requested and engine_ok) or not requested
                else ("未安装 PaddleOCR：扫到的照片会进入 OCR 异常管理，"
                      "需人工填写后入库"
                      if not engine_ok else None)
            ),
            "baseline": (seen or {}).get("created_at"),
            "seen_count": len((seen or {}).get("files") or []),
        })
    return {
        "enabled": get_global_enabled(session),
        "skip_existing": get_skip_existing(session),
        "items": items,
        # 明确告诉前端：路径不可改
        "path_editable": False,
        "path_note": (
            "监控目录由 docker-compose.yml 的挂载固定，"
            "改路径请编辑 .env 里的 WATCH_*_DIR 后重启容器。"
        ),
    }


__all__ = [
    "DESC_BY_KIND",
    "ENV_BY_KIND",
    "IMAGE_TYPE_BY_KIND",
    "KINDS",
    "KIND_BY_IMAGE_TYPE",
    "KEY_SKIP_EXISTING",
    "LABEL_BY_KIND",
    "DirCheck",
    "add_seen",
    "check_dir",
    "clear_baseline",
    "duplicate_paths",
    "get_baseline",
    "get_enabled",
    "get_global_enabled",
    "get_path",
    "get_seen",
    "get_skip_existing",
    "host_path_of",
    "read_settings",
    "set_global_enabled",
    "set_kind",
    "set_seen",
    "set_skip_existing",
]
