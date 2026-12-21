"""PaddleOCR 增强引擎（**可选功能**，依赖不在镜像里）。

为什么单独成一个包
------------------
加油机照片是七段数码管，通用引擎（RapidOCR）读不准：实测金额 2/7、油量 1/7。
PaddleOCR（PP-OCRv6_medium）能到 20/21，但代价很大：

* 依赖约 324 MB（Windows 轮子）+ 模型 **133 MB**（det 59 + rec 73）；
* 单张 6~12 秒（CPU）；
* paddle 的 C++ 推理层**不支持中文路径**，模型必须放在纯 ASCII 目录。

所以按用户 2026-11-15 的要求做成**可选**：
    默认不安装、不启用；用户在后台「数据源目录监控 → 加油机照片」卡片里
    自己点「下载依赖」，装好之后才启用。

结构约定
--------
* 依赖装到 `DATA_DIR/ocr-engines/paddle/site-packages`（跟着数据目录持久化，
  容器重建不丢，也不会撑大镜像）；
* 模型放 `DATA_DIR/ocr-engines/models/<ModelName>`（**路径里不能有中文**，
  这里用的是容器内的 /data，天然 ASCII）；
* 本模块**不 import paddle**，全部延迟导入：没装依赖时 `available()` 返回 False，
  上层照常运行（加油机照片退回 RapidOCR + 转人工）。

识别流程与 POC 一致（`.m2ocr/scripts/s43_paddle_run.py`，已在本机实测 20/21）：
    整图 → DB 检测出文本框 → 四点透视裁正 → CTC 识别 → 还原成带坐标的行

⚠ 这里刻意**不用** paddleocr 高层 API：POC 已定位 paddlex 3.7 的
`paddle.create_predictor` 之外的封装在 PIR 模型 + 中文路径下会崩，
直接走 `paddle.inference` 是唯一在 7 张样本上稳定跑通的路子。
"""

from __future__ import annotations

import logging
import sys
import threading
from pathlib import Path

import numpy as np

logger = logging.getLogger("byd-energy-panel.paddle")

ENGINE_NAME = "PaddleOCR"
VERSION_LABEL = "PP-OCRv6_medium"

#: 模型目录名（paddle 缓存里的官方名字）
DET_MODEL = "PP-OCRv6_medium_det"
REC_MODEL = "PP-OCRv6_medium_rec"

#: 依赖包的目录名（相对 DATA_DIR）
ENGINE_SUBDIR = Path("ocr-engines")
DEPS_SUBDIR = ENGINE_SUBDIR / "site-packages"
MODELS_SUBDIR = ENGINE_SUBDIR / "models"

_lock = threading.Lock()
_engine: "PaddleEngine | None" = None
_engine_error: str | None = None
_tried = False


# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------


def deps_dir(data_dir: Path) -> Path:
    return Path(data_dir) / DEPS_SUBDIR


def models_dir(data_dir: Path) -> Path:
    return Path(data_dir) / MODELS_SUBDIR


def det_model_dir(data_dir: Path) -> Path:
    return models_dir(data_dir) / DET_MODEL


def rec_model_dir(data_dir: Path) -> Path:
    return models_dir(data_dir) / REC_MODEL


#: 模型暂存到纯 ASCII 路径时用的目录名（在系统临时目录下）
ASCII_STAGE_NAME = "byd-paddle-models"


def ascii_stage_dir() -> Path:
    """返回一个**保证纯 ASCII** 的模型暂存目录。

    为什么必须有这一层（`代码实测 2026-11-15`）：
        paddle 的 C++ 推理层读 `inference.json` 时走 std::ifstream，
        Windows 下把非 ASCII 路径当本地代码页处理 → 读到空内容 →
        报 `json.exception.parse_error.101 ... empty input`。
        本项目的 `DATA_DIR` 在开发机上是中文路径（`默认工作区/充电统计…`），
        不处理就完全起不来。

    容器里 `/data` 本来就是 ASCII，这层只是**原样复用**（拷贝成本可忽略）。
    """
    import tempfile

    base = Path(tempfile.gettempdir())
    stage = base / ASCII_STAGE_NAME
    stage.mkdir(parents=True, exist_ok=True)
    # 临时目录本身也可能含中文（开发机 TMP 指在工作区内），再兜一层
    if any(ord(ch) > 127 for ch in str(stage)):
        for fallback in (Path("/tmp"), Path("C:/Windows/Temp")):
            try:
                if fallback.is_dir():
                    candidate = fallback / ASCII_STAGE_NAME
                    candidate.mkdir(parents=True, exist_ok=True)
                    if not any(ord(ch) > 127 for ch in str(candidate)):
                        return candidate
            except OSError:
                continue
    return stage


def stage_models(data_dir: Path) -> tuple[Path, Path] | None:
    """把模型拷到 ASCII 暂存目录，返回 (det_dir, rec_dir)。

    已经拷过且完整就跳过（模型 133 MB，别每次启动都拷一遍）。
    """
    import shutil

    src_det, src_rec = det_model_dir(data_dir), rec_model_dir(data_dir)
    if not (_model_ready(src_det) and _model_ready(src_rec)):
        return None

    stage = ascii_stage_dir()
    dst_det, dst_rec = stage / DET_MODEL, stage / REC_MODEL
    for src, dst in ((src_det, dst_det), (src_rec, dst_rec)):
        if _model_ready(dst):
            continue
        try:
            if dst.exists():
                shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(src, dst)
        except OSError as exc:
            logger.warning("模型暂存到 ASCII 目录失败：%s", exc)
            return None
    return dst_det, dst_rec


def _model_ready(path: Path) -> bool:
    """模型目录是否完整（paddle 3.x PIR 模型必须有 inference.json + pdiparams）。"""
    return (
        (path / "inference.json").is_file()
        and (path / "inference.pdiparams").is_file()
    )


def deps_installed(data_dir: Path) -> bool:
    """依赖是否已装（只看 paddle 这个包在不在）。"""
    return (deps_dir(data_dir) / "paddle" / "__init__.py").is_file()


def models_present(data_dir: Path) -> bool:
    return _model_ready(det_model_dir(data_dir)) and _model_ready(rec_model_dir(data_dir))


def ready(data_dir: Path) -> bool:
    """依赖 + 模型都齐了才算可用。"""
    return deps_installed(data_dir) and models_present(data_dir)


# ---------------------------------------------------------------------------
# 引擎实现
# ---------------------------------------------------------------------------


class _Det:
    """DB 文本检测。参数与 POC 完全一致（实测 20/21 的那一套）。"""

    LIMIT = 960

    def __init__(self, model_dir: Path, paddle_modules):
        inference = paddle_modules["inference"]
        cfg = inference.Config(
            str(model_dir / "inference.json"),
            str(model_dir / "inference.pdiparams"),
        )
        cfg.disable_gpu()
        cfg.disable_glog_info()
        # oneDNN(MKLDNN) 在 PIR 模型上会抛
        # "ConvertPirAttribute2RuntimeAttribute not support"，必须关掉。
        try:
            cfg.disable_mkldnn()
        except Exception:  # noqa: BLE001 - 老版本没有这个方法
            pass
        cfg.switch_ir_optim(True)
        cfg.set_cpu_math_library_num_threads(4)

        import cv2

        self.cv2 = cv2
        self.pred = inference.create_predictor(cfg)
        self.in_names = self.pred.get_input_names()
        self.out_names = self.pred.get_output_names()
        self.mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
        self.std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
        self.thresh = 0.3
        self.box_thresh = 0.6
        self.unclip = 1.5

    def _resize(self, img):
        cv2 = self.cv2
        h, w = img.shape[:2]
        ratio = min(self.LIMIT / max(h, w), 1.0)
        nh = max(32, int(round(h * ratio / 32) * 32))
        nw = max(32, int(round(w * ratio / 32) * 32))
        return cv2.resize(img, (nw, nh)), (h, w)

    def run(self, bgr):
        cv2 = self.cv2
        img, orig = self._resize(bgr)
        x = img.astype(np.float32)[:, :, ::-1] / 255.0
        x = (x - self.mean) / self.std
        x = x.transpose(2, 0, 1)[None]

        handle = self.pred.get_input_handle(self.in_names[0])
        handle.reshape(x.shape)
        handle.copy_from_cpu(np.ascontiguousarray(x, dtype=np.float32))
        self.pred.run()
        prob = self.pred.get_output_handle(self.out_names[0]).copy_to_cpu()[0][0]

        mask = (prob > self.thresh).astype(np.uint8)
        contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        nh, nw = img.shape[:2]
        sy, sx = orig[0] / nh, orig[1] / nw
        quads = []
        for contour in contours:
            if len(contour) < 4 or cv2.contourArea(contour) < 8:
                continue
            (cx, cy), (bw, bh), angle = cv2.minAreaRect(contour)
            if min(bw, bh) < 3:
                continue
            # unclip：按框大小的 1.5 倍向外扩，与 POC 一致
            dw = bw * self.unclip / 2.0
            dh = bh * self.unclip / 2.0
            pts = cv2.boxPoints(((cx, cy), (bw + dw, bh + dh), angle))
            pts[:, 0] = np.clip(pts[:, 0], 0, nw - 1)
            pts[:, 1] = np.clip(pts[:, 1], 0, nh - 1)
            score = float(prob[int(np.clip(cy, 0, nh - 1)), int(np.clip(cx, 0, nw - 1))])
            pts[:, 0] *= sx
            pts[:, 1] *= sy
            quads.append((pts, score))
        return quads


class _Rec:
    """CTC 文本识别。"""

    HEIGHT = 48
    WIDTH = 320

    def __init__(self, model_dir: Path, paddle_modules):
        import cv2
        import yaml

        self.cv2 = cv2
        inference = paddle_modules["inference"]
        cfg = inference.Config(
            str(model_dir / "inference.json"),
            str(model_dir / "inference.pdiparams"),
        )
        cfg.disable_gpu()
        cfg.disable_glog_info()
        try:
            cfg.disable_mkldnn()
        except Exception:  # noqa: BLE001
            pass
        cfg.switch_ir_optim(True)
        cfg.set_cpu_math_library_num_threads(4)
        self.pred = inference.create_predictor(cfg)
        self.in_names = self.pred.get_input_names()
        self.out_names = self.pred.get_output_names()

        with (model_dir / "inference.yml").open(encoding="utf-8") as fh:
            meta = yaml.safe_load(fh) or {}
        post = meta.get("PostProcess") or {}
        chars = post.get("character_dict") or post.get("CharacterDict") or []
        # CTC：第 0 类是 blank
        self.chars = ["blank"] + list(chars)
        self.mean = np.array([0.5, 0.5, 0.5], dtype=np.float32)
        self.std = np.array([0.5, 0.5, 0.5], dtype=np.float32)

    def run(self, crops):
        if not crops:
            return []
        cv2 = self.cv2
        batch, ratios = [], []
        for crop in crops:
            h, w = crop.shape[:2]
            if h < 2 or w < 2:
                continue
            ratio = w / float(h)
            nw = int(np.clip(round(self.HEIGHT * ratio), 16, self.WIDTH))
            img = cv2.resize(crop, (nw, self.HEIGHT)).astype(np.float32)[:, :, ::-1] / 255.0
            img = (img - self.mean) / self.std
            pad = np.zeros((self.HEIGHT, self.WIDTH, 3), dtype=np.float32)
            pad[:, :nw] = img
            batch.append(pad.transpose(2, 0, 1))
            ratios.append(nw / float(self.WIDTH))
        if not batch:
            return []

        x = np.stack(batch)
        handle = self.pred.get_input_handle(self.in_names[0])
        handle.reshape(x.shape)
        handle.copy_from_cpu(np.ascontiguousarray(x, dtype=np.float32))
        self.pred.run()
        out = self.pred.get_output_handle(self.out_names[0]).copy_to_cpu()

        results = []
        for i in range(out.shape[0]):
            seq = out[i]
            idxs = seq.argmax(axis=-1)
            confs = seq.max(axis=-1)
            text, scores, prev = "", [], -1
            for k, conf in zip(idxs, confs):
                k = int(k)
                if k != 0 and k != prev and k < len(self.chars):
                    text += self.chars[k]
                    scores.append(float(conf))
                prev = k
            results.append((text, float(np.mean(scores)) if scores else 0.0))
        return results


class PaddleEngine:
    """一次装载，反复使用（模型加载要几秒，不能每张图重建）。"""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        staged = stage_models(self.data_dir)
        if staged is None:
            raise RuntimeError("模型文件不完整（缺 inference.json 或 .pdiparams）")
        det_dir, rec_dir = staged
        paddle_modules = _load_paddle_modules(self.data_dir)
        self.det = _Det(det_dir, paddle_modules)
        self.rec = _Rec(rec_dir, paddle_modules)

    def recognize(self, path: Path) -> dict | None:
        """识别一张图，返回与 `ocr_engine.recognize_path` 相同的结构。

        这样上层（加油机解析器 / 充电订单解析器）不需要区分引擎。
        """
        img = _imread_unicode(path)
        if img is None:
            return None

        quads = self.det.run(img)
        crops = []
        kept = []
        for pts, score in quads:
            crop = _crop_quad(img, pts)
            if crop is None:
                continue
            crops.append(crop)
            kept.append((pts, score))
        texts = self.rec.run(crops)

        lines = []
        for (pts, det_score), (text, conf) in zip(kept, texts):
            x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
            x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())
            lines.append({
                "text": text,
                "score": round(conf, 4),
                "det_score": round(det_score, 3),
                "box": [[float(px), float(py)] for px, py in pts],
                "x0": round(x0, 1), "y0": round(y0, 1),
                "x1": round(x1, 1), "y1": round(y1, 1),
                "cx": round((x0 + x1) / 2, 1), "cy": round((y0 + y1) / 2, 1),
            })
        return {
            "text": "\n".join(ln["text"] for ln in lines),
            "lines": lines,
            "engine": ENGINE_NAME,
        }


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------


def _load_paddle_modules(data_dir: Path) -> dict:
    """把依赖目录放到 sys.path 最前面，再导入 paddle。

    ⚠ 必须是 `insert(0)` 而**不能**是 `append`（`代码实测 2026-11-16`）：
        开发机上 `sys.path` 里同时存在 POC 的 `.paddledeps`（paddle 3.3.1 及其
        一堆依赖）和这里安装的那一份。用 `append` 时 Python 会先命中 `.paddledeps`
        里的 paddle，两套 paddle 的 C 扩展混用，报
        `partially initialized module 'paddle' has no attribute 'tensor'
         (most likely due to a circular import)`。
        生产容器里不会有 `.paddledeps`，但**开发/排障环境一定有**，
        所以这里统一用"安装目录优先"，保证两种环境下行为一致。
    """
    target = str(deps_dir(data_dir))
    if target in sys.path:
        sys.path.remove(target)
    sys.path.insert(0, target)

    # 清掉可能已经被别处导入的 paddle 系模块，避免和旧版本混用
    for name in [m for m in list(sys.modules) if m == "paddle" or m.startswith("paddle.")]:
        sys.modules.pop(name, None)

    try:
        from paddle import inference  # noqa: PLC0415 - 延迟导入
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"paddle 导入失败：{type(exc).__name__}: {exc}") from exc
    return {"inference": inference}


def _imread_unicode(path: Path):
    """读图。cv2.imread 不支持中文路径，必须走 imdecode。"""
    import cv2

    try:
        data = np.fromfile(str(path), dtype=np.uint8)
    except OSError:
        return None
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def _crop_quad(bgr, pts):
    """四点透视裁正（与 POC 的 crop_quad 一致）。"""
    import cv2

    pts = np.array(pts, dtype=np.float32)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    box = np.array(
        [pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]],
        dtype=np.float32,
    )
    w = int(max(np.linalg.norm(box[0] - box[1]), np.linalg.norm(box[2] - box[3])))
    h = int(max(np.linalg.norm(box[0] - box[3]), np.linalg.norm(box[1] - box[2])))
    if w < 2 or h < 2:
        return None
    dst = np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float32)
    matrix = cv2.getPerspectiveTransform(box, dst)
    out = cv2.warpPerspective(bgr, matrix, (w, h), borderMode=cv2.BORDER_REPLICATE)
    if h > w * 1.5:
        out = cv2.rotate(out, cv2.ROTATE_90_CLOCKWISE)
    return out


# ---------------------------------------------------------------------------
# 对外接口（与 ocr_engine 同形）
# ---------------------------------------------------------------------------


def _ensure_engine(data_dir: Path | None = None):
    global _engine, _engine_error, _tried
    if _tried:
        return _engine
    with _lock:
        if _tried:
            return _engine
        _tried = True
        if data_dir is None:
            from .. import config

            data_dir = config.DATA_DIR
        if not ready(Path(data_dir)):
            _engine_error = "依赖或模型未安装"
            return None
        try:
            _engine = PaddleEngine(Path(data_dir))
        except Exception as exc:  # noqa: BLE001 - 缺库/模型损坏都归到这里
            _engine = None
            _engine_error = f"{type(exc).__name__}: {exc}"
        return _engine


def reset_for_tests() -> None:
    """测试用：清掉单例（换了依赖目录要重新加载）。"""
    global _engine, _engine_error, _tried
    with _lock:
        _engine = None
        _engine_error = None
        _tried = False


def available(data_dir: Path | None = None) -> bool:
    return _ensure_engine(data_dir) is not None


def engine_info(data_dir: Path | None = None) -> dict:
    from .. import config

    base = Path(data_dir or config.DATA_DIR)
    engine = _ensure_engine(base)
    info = {
        "name": ENGINE_NAME,
        "version": VERSION_LABEL,
        "available": engine is not None,
        "deps_installed": deps_installed(base),
        "models_present": models_present(base),
        "error": _engine_error,
    }
    if engine is not None:
        try:
            import paddle  # noqa: PLC0415

            info["paddle"] = getattr(paddle, "__version__", "unknown")
        except Exception:  # noqa: BLE001
            info["paddle"] = "unknown"
    return info


def recognize_path(path: str | Path, data_dir: Path | None = None) -> dict | None:
    engine = _ensure_engine(data_dir)
    if engine is None:
        return None
    p = Path(path)
    if not p.is_file():
        return None
    try:
        return engine.recognize(p)
    except Exception:  # noqa: BLE001 - 单张损坏不该让调用方 500
        logger.exception("PaddleOCR 识别失败：%s", p)
        return None


__all__ = [
    "DEPS_SUBDIR",
    "DET_MODEL",
    "ENGINE_NAME",
    "ENGINE_SUBDIR",
    "MODELS_SUBDIR",
    "REC_MODEL",
    "VERSION_LABEL",
    "available",
    "deps_dir",
    "deps_installed",
    "det_model_dir",
    "engine_info",
    "models_dir",
    "models_present",
    "ready",
    "rec_model_dir",
    "recognize_path",
    "reset_for_tests",
]
