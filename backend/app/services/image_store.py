"""图片原件的落盘与路径解析（上传与目录监控共用）。

两种来源，`image_records.file_path` 的写法不同
------------------------------------------------
1. **手工上传**（后台「上传图片」/ 编辑页换图）：
   用户 2026-11-22 要求「把手动上传的也放到监控目录，方便管理，用原文件名保存」，
   所以现在写到**被监控的目录**（默认 `WATCH_CHARGE_DIR`），
   用**原文件名**保存，`file_path` 存**绝对路径**。
   · 同名冲突：内容相同 → 直接复用；内容不同 → 追加 `-1`、`-2` 后缀。
   · 落盘后目录监控扫到它时，靠 `file_hash` 认出"已经入库过"，不会重复建记录。

2. **目录监控**：文件是用户自己的照片，就在被监控的目录里。
   系统**不复制、不移动**它们（避免 NAS 上出现第二份副本），
   `file_path` 存**绝对路径**，读取时直接打开原文件。

历史兼容：
  早期上传走 `data/ocr-images/originals/<sha256>.jpg`（相对路径）。
  `resolve_image_path` 仍然兼容那种写法，老记录不受影响。

`resolve_image_path` 同时兼容多种写法，调用方不需要关心来源。
"""

from __future__ import annotations

import hashlib
import os
import logging
from pathlib import Path

from .. import config
from ..models import ImageRecord

logger = logging.getLogger("byd-energy-panel.image_store")

#: 旧版上传目录（相对 `DATA_DIR`）—— 仅为兼容历史记录，新上传不再用它
ORIGINALS_SUBDIR = Path("ocr-images") / "originals"

#: 扩展名 ↔ MIME（上传接口与目录监控共用）
MIME_BY_SUFFIX: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}

#: 目录监控认哪些扩展名（其余文件直接忽略，不当成图片处理）
IMAGE_SUFFIXES: frozenset[str] = frozenset(MIME_BY_SUFFIX)

#: 业务类型 → 对应的监控目录配置名（用户 2026-11-22：上传落到监控目录）
WATCH_DIR_BY_TYPE: dict[str, str] = {
    "charge": "charge",
    "fuel": "fuel",
    "monthly": "monthly",
}


def originals_dir(data_dir: Path | None = None) -> Path:
    """旧版上传目录（历史记录用）。"""
    return Path(data_dir or config.DATA_DIR) / ORIGINALS_SUBDIR


def safe_subpath_under(base: str | Path, name: str | None) -> Path | None:
    """安全拼接并解析 base 下的相对路径；拒绝绝对路径、`..` 与任意符号链接。"""
    text = str(name or "")
    if not text or "\x00" in text or text.startswith(("/", "\\")):
        return None
    raw = Path(text)
    if raw.is_absolute():
        return None
    parts = [part for part in text.replace("\\", "/").split("/") if part]
    if not parts or any(part in {".", ".."} for part in parts):
        return None
    try:
        base_resolved = Path(base).resolve()
        current = base_resolved
        for part in parts:
            current = current / part
            if current.is_symlink():
                return None
        resolved = current.resolve()
        if base_resolved not in resolved.parents:
            return None
        return resolved
    except (OSError, ValueError):
        return None


def upload_dir(image_type: str = "charge", watch_dir: str | Path | None = None) -> Path | None:
    """上传该落到哪个监控目录。

    用户 2026-11-22：「把手动上传的也放到监控目录，方便管理」。

    监控目录存在**数据库的运行时配置**里（`watch_settings.get_path`），
    所以由调用方（router，拿得到 session）查好后传进来。
    没传或为空 → 返回 None，调用方回落到旧目录。
    """
    if watch_dir:
        return Path(watch_dir)
    return None


def _safe_name(name: str, suffix: str) -> str:
    """把用户给的文件名收拾成安全的文件名（保留中文）。"""
    base = (name or "").strip().replace("\\", "/").split("/")[-1]
    # 去掉路径分隔符与控制字符（Windows/NAS 都不允许）
    base = "".join(ch for ch in base if ch not in '\x00/\\:*?"<>|')
    if not base:
        base = "upload"
    # 没有扩展名就补上
    if Path(base).suffix.lower() not in IMAGE_SUFFIXES:
        base = f"{base}{suffix}"
    return base


def _unique_dest(directory: Path, filename: str, raw: bytes) -> Path:
    """在 directory 下找一个不冲突的目标路径。

    同名且内容相同 → 直接复用（不重复落盘）。
    同名但内容不同 → 依次尝试 `-1`、`-2`…（用户 2026-11-22：
    用原文件名，但不能覆盖掉用户的另一张同名图）。
    """
    dest = directory / filename
    if dest.is_symlink():
        pass
    elif not dest.exists():
        return dest

    if not dest.is_symlink():
        try:
            if dest.read_bytes() == raw:
                return dest        # 完全一样，复用
        except OSError:
            pass

    stem = Path(filename).stem
    suffix = Path(filename).suffix
    for i in range(1, 1000):
        cand = directory / f"{stem}-{i}{suffix}"
        if cand.is_symlink():
            continue
        if not cand.exists():
            return cand
        try:
            if cand.read_bytes() == raw:
                return cand
        except OSError:
            pass
    raise ValueError(f"{filename} 同名文件过多，无法保存")


def _write_new_exclusive(dest: Path, raw: bytes) -> None:
    """排他创建新文件，避免跟随悬空符号链接或覆盖已存在内容。"""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(dest, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        raise


def apply_mtime(path: Path, mtime: float | None) -> None:
    """把文件的修改时间还原成「原文件的时间」（用户 2026-12-14）。

    ⚠⚠ 用户原话：
      「修改 编辑订单 新增充电记录 等所有后台图片上传逻辑。上传后不要动图片
       修改时间（根本没有修改图片，只是从其他位置移动到NAS），比如
       Screenshot_20251214_000000_... 上传过去时间全变了，
       本来各种时间全都是 2025/12/14 13:57:00」

    根因：上传走的是 HTTP 二进制体，**只带文件内容，不携带 mtime**。
    后端 `dest.write_bytes()` 写新文件 → 文件修改时间变成「写入那一刻」，
    于是 NAS 上所有图片的时间都成了上传时间。

    修法：前端把 `File.lastModified`（浏览器给的原始修改时间，毫秒时间戳）
    一起传上来，后端写完文件后用 `os.utime` 设回去。

    ⚠ mtime 非法（None / ≤0 / 未来时间）时**不动**，保持写入时刻：
      宁可时间不对，也不要写入一个荒谬的时间（比如 1970 或 2099）。
    """
    if mtime is None:
        return
    try:
        value = float(mtime)
    except (TypeError, ValueError):
        return
    if not (value > 0):
        return
    # 未来时间（时钟错乱 / 前端传错）→ 忽略，不写进文件系统
    import time as _time

    if value > _time.time() + 86400:
        return
    try:
        os.utime(path, (value, value))
    except OSError:
        # 某些只读挂载可能不允许改时间；不影响上传本身
        logger.warning("无法还原图片修改时间：%s", path)


def save_original(
    raw: bytes,
    content_type: str | None = None,
    *,
    name: str | None = None,
    image_type: str = "charge",
    watch_dir: str | Path | None = None,
    mtime: float | None = None,
) -> tuple[str, str, str]:
    """把上传的图片原件落盘。

    落盘位置（用户 2026-11-22 要求）：
      优先写进**被监控的目录**（如 `/photos/charge`），用**原文件名**，
      这样在 NAS 上浏览时能直接看到、也方便管理。
      监控目录不可写（如挂载是 ro）时回落到 `data/ocr-images/originals/`。

    Args:
        raw: 原始字节。
        content_type: HTTP Content-Type，用于决定扩展名。
        name: 用户原始文件名（保留中文与原名）。
        image_type: charge / fuel / monthly（仅用于回落时的日志）。
        watch_dir: 目标监控目录（由调用方从 watch_settings 查好后传入）。

    Returns:
        (file_hash, file_path, 扩展名)。file_path 是绝对路径（监控目录）
        或相对 `DATA_DIR` 的路径（回落时）。

    Raises:
        ValueError: 不支持的图片类型，或同名文件过多。
    """
    suffix = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
    }.get((content_type or "").split(";")[0].strip().lower())
    if suffix is None:
        raise ValueError(
            f"只接受 JPEG / PNG / WebP，收到 {content_type or '未知'}"
        )

    file_hash = hashlib.sha256(raw).hexdigest()

    # ---- 优先：写到被监控的目录，保留原文件名 ----
    target = upload_dir(image_type, watch_dir)
    if target is not None:
        try:
            target.mkdir(parents=True, exist_ok=True)
            filename = _safe_name(name or f"{file_hash}{suffix}", suffix)
            dest = _unique_dest(target, filename, raw)
            if not dest.exists():
                _write_new_exclusive(dest, raw)
                # ⚠ 2026-12-14（用户）：上传不改图片修改时间
                apply_mtime(dest, mtime)
                try:
                    dest.chmod(0o444)   # 原件只读，防误改
                except OSError:
                    pass
                logger.info("上传图片已存入监控目录：%s", dest)
            return file_hash, str(dest), suffix
        except (OSError, ValueError) as exc:
            # 监控目录不可写（例如挂载是 ro）→ 回落旧目录，不让上传失败
            logger.warning(
                "监控目录 %s 不可写（%s），回落到 originals/ 保存", target, exc
            )

    # ---- 回落：旧目录（SHA256 命名） ----
    target_dir = originals_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = target_dir / f"{file_hash}{suffix}"
    if not dest.exists():
        _write_new_exclusive(dest, raw)
        # ⚠ 2026-12-14（用户）：上传不改图片修改时间（回落路径同样还原）
        apply_mtime(dest, mtime)
        try:
            dest.chmod(0o444)  # 原件只读
        except OSError:
            pass
    return file_hash, str(ORIGINALS_SUBDIR / f"{file_hash}{suffix}"), suffix


def resolve_image_path(
    record: ImageRecord | None,
    data_dir: Path | None = None,
) -> Path | None:
    """把 `image_records.file_path` 解析成磁盘上的真实路径。

    Returns:
        存在的文件路径；不存在返回 None（调用方按"文件缺失"处理，不猜）。
    """
    if record is None:
        return None
    base = Path(data_dir or config.DATA_DIR)

    candidates: list[Path | None] = []
    if record.file_path:
        raw = Path(record.file_path)
        if raw.is_absolute():
            parent = (
                Path(record.source_dir)
                if record.source_dir and Path(record.source_dir).is_absolute()
                else raw.parent
            )
            candidates.append(safe_subpath_under(parent, raw.name))
        else:
            candidates.append(safe_subpath_under(base, str(raw)))
    if record.file_name:
        # 兜底：早期记录只存了文件名，文件在 originals/ 下；
        # 文件名只能是一个纯文件名，且内容必须仍在允许目录内。
        candidates.append(safe_subpath_under(originals_dir(base), record.file_name))
        if record.source_dir and Path(record.source_dir).is_absolute():
            candidates.append(safe_subpath_under(Path(record.source_dir), record.file_name))

    for candidate in candidates:
        try:
            if candidate is not None and candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def mime_of(path: Path) -> str:
    return MIME_BY_SUFFIX.get(path.suffix.lower(), "application/octet-stream")


def is_monitored_path(record: ImageRecord, data_dir: Path | None = None) -> bool:
    """这条图片记录是不是「目录监控」进来的（文件在用户目录里，不是我们存的）。"""
    if not record.file_path:
        return False
    raw = Path(record.file_path)
    if not raw.is_absolute():
        return False
    base = Path(data_dir or config.DATA_DIR).resolve()
    try:
        raw.resolve().relative_to(base)
    except (ValueError, OSError):
        return True
    return False


__all__ = [
    "IMAGE_SUFFIXES",
    "MIME_BY_SUFFIX",
    "ORIGINALS_SUBDIR",
    "apply_mtime",
    "is_monitored_path",
    "mime_of",
    "originals_dir",
    "resolve_image_path",
    "save_original",
]
