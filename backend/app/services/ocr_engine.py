"""OCR 引擎封装（RapidOCR / onnxruntime）。

设计要点：
1. **懒加载 + 单例**：RapidOCR 初始化要加载 3 个模型（约 1~2 秒），
   不能每次请求都建，否则一张图多花 2 秒。
2. **可缺省**：本机开发环境可能没装 rapidocr，此时 available() 返回 False，
   上层逻辑照常运行，只是不做识别——不能让整个服务因为缺依赖而起不来。
3. 只做「图片 → 文本」，不解析字段。字段解析由各版式的解析器负责（阶段 B 后续）。
"""

from __future__ import annotations

import io
import threading
from pathlib import Path

_lock = threading.Lock()
_engine = None
_engine_error: str | None = None
_tried = False

ENGINE_NAME = "RapidOCR"
ENGINE_VERSION_FALLBACK = "unknown"


def _ensure_engine():
    """首次调用时初始化引擎；失败则记录原因并一直返回 None。"""
    global _engine, _engine_error, _tried
    if _tried:
        return _engine
    with _lock:
        if _tried:
            return _engine
        _tried = True
        try:
            from rapidocr_onnxruntime import RapidOCR  # noqa: PLC0415 - 延迟导入

            _engine = RapidOCR()
        except Exception as exc:  # noqa: BLE001 - 缺依赖/模型加载失败都归到这里
            _engine = None
            _engine_error = f"{type(exc).__name__}: {exc}"
    return _engine


def available() -> bool:
    """当前环境能否做 OCR。"""
    return _ensure_engine() is not None


def engine_info(data_dir: Path | None = None) -> dict:
    """给接口/日志用的引擎信息。

    Args:
        data_dir: **仅为与 `paddle_engine.engine_info` 保持同一签名**。
            通用引擎的依赖在镜像里，不需要这个参数。
    """
    engine = _ensure_engine()
    info = {
        "name": ENGINE_NAME,
        "available": engine is not None,
        "error": _engine_error,
    }
    if engine is not None:
        try:
            import onnxruntime  # noqa: PLC0415

            info["onnxruntime"] = onnxruntime.__version__
        except Exception:  # noqa: BLE001
            info["onnxruntime"] = ENGINE_VERSION_FALLBACK
    return info


#: 超过这个高度就分段识别（像素）。
#:
#: 为什么需要（2026-11-30 用户报：图上明明是 `99%`，OCR 出来 `%66`）：
#:
#:   RapidOCR 内部会把长图等比缩放到检测模型的输入尺寸。
#:   图越高、缩放越狠，小字号就被压糊了：
#:
#:     整图 1280×2800  →  `充电结束SOC` 下面的 `99%` 被读成 `%66`
#:     裁出那一块 170×100（不缩放）→ 正确读出 `99%`
#:     原图切成上下两半（各约 1400 高）→ 正确读出 `99%`
#:
#:   实测（Screenshot_20260101_000000）：
#:     2 段 / 3 段 / 4 段 / 6 段 都能修正，2 段就够。
#:
#: 为什么阈值取 2000：
#:   手机截图常见高度 2400~3600，都会触发分段；
#:   普通横图（1200 高以内）不触发，保持原有单次识别、不增加耗时。
SPLIT_HEIGHT_THRESHOLD = 2000

#: 分段时相邻段之间的重叠像素。
#:
#: 必须重叠：否则正好落在切缝上的那一行会被切成两半、两段都认不出。
#: 实测取 60px（约为一行 12px 文字的 5 倍高）足够，且不会引入重复行
#: （重复行会被后续的去重逻辑处理，见 `_dedup_lines`）。
SPLIT_OVERLAP = 60


def _should_split(width: int, height: int) -> int:
    """判断是否要把图片切成多段识别，返回段数（1 表示不分段）。

    段数按高度算：每段不超过阈值，最多 4 段
    （再高就是异常长图，切太多会让单张耗时翻倍而收益递减）。
    """
    if height <= SPLIT_HEIGHT_THRESHOLD:
        return 1
    n = (height + SPLIT_HEIGHT_THRESHOLD - 1) // SPLIT_HEIGHT_THRESHOLD
    return max(1, min(n, 4))


def _dedup_lines(lines: list[dict]) -> list[dict]:
    """去掉分段重叠区产生的重复行。

    判据：文本相同 **且** 垂直位置接近（相距 < SPLIT_OVERLAP*2）。
    只按文本去重是不行的 —— 同一张图里可能有多个 `￥4.40`。
    注意分段后每段的 y 坐标是**段内坐标**，调用方会先把它们换算成全图坐标。
    """
    if not lines:
        return lines
    seen: list[dict] = []
    for ln in lines:
        dup = False
        for prev in seen:
            if prev["text"] != ln["text"]:
                continue
            py, y = prev.get("cy"), ln.get("cy")
            if py is None or y is None or abs(py - y) <= SPLIT_OVERLAP * 2:
                dup = True
                break
        if not dup:
            seen.append(ln)
    return seen


def _recognize_with_split(p: Path, engine, parts: int) -> list[dict]:
    """把图片按高度切成 `parts` 段，逐段识别并拼回**全图坐标**。

    ⚠ 坐标必须换算：分段后引擎返回的是段内坐标，
       而下游解析器（尤其加油机的「标签锚点 → 右侧数字」匹配）
       依赖全图坐标做位置判断，不换算会让它们全乱。
    """
    from PIL import Image  # noqa: PLC0415 - 只有分段路径才需要

    with Image.open(p) as im:
        width, height = im.size
        step = height // parts
        all_lines: list[dict] = []

        for i in range(parts):
            y0 = i * step
            y1 = height if i == parts - 1 else (i + 1) * step
            # 上下各留重叠，避免切缝切断文字
            crop_top = max(0, y0 - SPLIT_OVERLAP)
            crop_bottom = min(height, y1 + SPLIT_OVERLAP)

            crop = im.crop((0, crop_top, width, crop_bottom))
            tmp = None
            try:
                import tempfile  # noqa: PLC0415

                with tempfile.NamedTemporaryFile(
                    suffix=".png", delete=False
                ) as fh:
                    crop.save(fh.name)
                    tmp = fh.name
                result, _elapse = engine(tmp)
            except Exception:  # noqa: BLE001 - 单段失败不该让整张图失败
                continue
            finally:
                if tmp:
                    try:
                        Path(tmp).unlink()
                    except OSError:
                        pass

            for item in result or []:
                try:
                    box, text, score = item[0], item[1], item[2]
                except (IndexError, TypeError):
                    continue
                line = {"text": str(text), "score": float(score), "box": box}
                line.update(_flatten_box(box))
                # 段内坐标 → 全图坐标
                for key in ("y0", "y1", "cy"):
                    if key in line:
                        line[key] += crop_top
                all_lines.append(line)

    return _dedup_lines(all_lines)


def recognize_path(path: str | Path, data_dir: Path | None = None) -> dict | None:
    """识别一张本地图片。

    Args:
        path: 图片路径。
        data_dir: **仅为与 `paddle_engine.recognize_path` 保持同一签名**，
            通用引擎不需要它（依赖在镜像里，模型随包走）。

    Returns:
        {text, lines:[{text, score, box, x0/y0/x1/y1, cx, cy}], engine,
         split_parts}；
        引擎不可用或识别失败返回 None（调用方据此跳过，不写脏数据）。

    `box` 是引擎原样的四点多边形（左上/右上/右下/左下）。
    同时给出 `x0/y0/x1/y1/cx/cy` 这组扁平外接框坐标，
    是因为加油机照片的解析（`services/fuel_parser.py`）要按
    「标签锚点 → 右侧数字行」做位置匹配，每处都手写取最值太容易出错。

    ⚠ 长图会自动分段识别（见 `SPLIT_HEIGHT_THRESHOLD`）：
      整图识别时小字号会被缩放糊掉，导致 `99%` 读成 `%66`。
      分段后坐标已换算回全图坐标系，下游无需感知分段。
    """
    engine = _ensure_engine()
    if engine is None:
        return None
    p = Path(path)
    if not p.is_file():
        return None

    # ---- 先看尺寸，决定单次还是分段 ----
    parts = 1
    try:
        from PIL import Image  # noqa: PLC0415

        with Image.open(p) as im:
            width, height = im.size
        parts = _should_split(width, height)
    except Exception:  # noqa: BLE001 - 读不出尺寸就退回单次识别
        parts = 1

    if parts > 1:
        lines = _recognize_with_split(p, engine, parts)
        if lines:
            text = "\n".join(ln["text"] for ln in lines)
            return {
                "text": text,
                "lines": lines,
                "engine": ENGINE_NAME,
                "split_parts": parts,
            }
        # 分段失败（读图异常等）→ 回落到单次识别，别让整张图作废
        parts = 1

    try:
        result, _elapse = engine(str(p))
    except Exception:  # noqa: BLE001 - 单张图损坏不该让请求 500
        return None

    lines = []
    for item in result or []:
        # RapidOCR 返回 (box, text, score)
        try:
            box, text, score = item[0], item[1], item[2]
        except (IndexError, TypeError):
            continue
        line = {"text": str(text), "score": float(score), "box": box}
        line.update(_flatten_box(box))
        lines.append(line)
    text = "\n".join(ln["text"] for ln in lines)
    return {"text": text, "lines": lines, "engine": ENGINE_NAME,
            "split_parts": parts}


def _flatten_box(box) -> dict:
    """把四点框摊平成 x0/y0/x1/y1/cx/cy；取不到就返回空字典（不猜坐标）。"""
    xs: list[float] = []
    ys: list[float] = []
    try:
        for point in box or []:
            xs.append(float(point[0]))
            ys.append(float(point[1]))
    except (TypeError, ValueError, IndexError):
        return {}
    if not xs or not ys:
        return {}
    return {
        "x0": min(xs),
        "y0": min(ys),
        "x1": max(xs),
        "y1": max(ys),
        "cx": (min(xs) + max(xs)) / 2,
        "cy": (min(ys) + max(ys)) / 2,
    }


def recognize_bytes(data: bytes, suffix: str = ".jpg") -> dict | None:
    """识别内存中的图片字节（上传时还没落盘可用）。"""
    engine = _ensure_engine()
    if engine is None:
        return None
    import tempfile  # noqa: PLC0415

    tmp = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as fh:
            fh.write(data)
            tmp = fh.name
        return recognize_path(tmp)
    finally:
        if tmp:
            try:
                Path(tmp).unlink()
            except OSError:
                pass
